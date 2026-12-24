"""Corrupt-SQLite guard: quarantine, never brick boot.

Every profile store opens its DB through here first. A file that is
not SQLite, or fails a bounded integrity check, is renamed aside
(with -wal/-shm sidecars) so the caller recreates a clean store and
the corrupt bytes remain available for recovery. Returns the
quarantine path, or None when the DB was healthy/absent.

Quarantine is data loss from the user's seat (that store starts
empty), so it must never be silent: panel boot turns every
quarantine into a degraded notice, and doctor reports leftover
``*.corrupt-*`` artifacts even on later boots when the in-memory
notice is gone.
"""
from __future__ import annotations

import logging
import os
import sqlite3
import time
import uuid
from pathlib import Path
from urllib.parse import quote
from typing import List, Optional, Tuple

# Subdirectories of a profile that never hold profile stores and
# can be huge (model downloads, repair worktree copies of the
# whole source tree): scanning them at boot/doctor time would
# cost more than the check is worth.
_SKIP_DIRS = {"models", "repair-work", "repair", "downloads",
              "__pycache__"}

logger = logging.getLogger(__name__)

# Operational failures (another process holds the DB, the
# folder is read-only, the disk is full) say nothing about
# corruption. Quarantining on them moves a healthy store out
# from under its owner: the classic false-positive data loss.
_OPERATIONAL_HINTS = (
    "locked", "readonly", "read-only", "disk full", "disk i/o",
    "unable to open", "permission", "no space", "i/o",
    "interrupted", "busy", "cannot open", "out of memory")
_CORRUPTION_HINTS = (
    "malformed", "not a database", "file is encrypted",
    "database disk image")


def _is_operational(exc: BaseException) -> bool:
    # Constraint/programming/interface errors are init bugs or
    # data conflicts, not corruption: quarantining on them
    # sidelines a healthy store (e.g. a UNIQUE violation in
    # init moved the whole DB aside).
    if isinstance(exc, (sqlite3.IntegrityError,
                        sqlite3.DataError,
                        sqlite3.ProgrammingError,
                        sqlite3.InterfaceError)):
        return True
    text = str(exc).lower()
    # "database disk image is malformed" contains "disk" but
    # is proven corruption, not an operational failure.
    if any(hint in text for hint in _CORRUPTION_HINTS):
        return False
    if isinstance(exc, sqlite3.OperationalError):
        return True
    return any(hint in text for hint in _OPERATIONAL_HINTS)


def _is_linked(path: Path) -> bool:
    try:
        return path.is_symlink() or (
            path.exists() and path.is_file()
            and path.stat().st_nlink > 1)
    except OSError:
        return False


def quarantine_if_corrupt(path) -> Optional[str]:
    path = Path(path)
    if _is_linked(path):
        # A linked DB aliases a file outside the profile:
        # checking/quarantining through it (or reporting it
        # healthy for the caller to write through) trusts
        # someone else's store. Degrade honestly instead.
        logger.warning(
            "sqlite corruption check refused for linked %s",
            path.name)
        return "unmovable"
    if not path.is_file() or path.stat().st_size == 0:
        return None
    bad = False
    try:
        with path.open("rb") as fh:
            head = fh.read(16)
        if head != b"SQLite format 3\x00":
            bad = True
        else:
            # Quote the path: unquoted, SQLite percent-decodes
            # %20 (and treats ?/# as URI syntax), opens a
            # different/missing file, and a healthy store
            # gets quarantined as corrupt.
            conn = sqlite3.connect(
                "file:" + quote(str(path)) + "?mode=ro",
                uri=True)
            try:
                row = conn.execute(
                    "PRAGMA integrity_check(1)").fetchone()
                bad = not row or row[0] != "ok"
            finally:
                conn.close()
    except sqlite3.DatabaseError as exc:
        if _is_operational(exc):
            # Locked/read-only is unknown, not proven corrupt
            # (see the generic handler below).
            logger.warning(
                "sqlite corruption check inconclusive for %s "
                "(%s); not quarantining",
                path.name, type(exc).__name__)
            return None
        bad = True
    except Exception as exc:  # noqa: BLE001
        # Permission/lock/transient IO is unknown, not proven
        # corruption: quarantining would sideline a possibly
        # healthy store. The caller's open fails honestly.
        logger.warning(
            "sqlite corruption check inconclusive for %s (%s); "
            "not quarantining", path.name, type(exc).__name__)
        return None
    if not bad:
        return None
    return quarantine_db_files(path)


def quarantine_db_files(path) -> Optional[str]:
    """Move a DB and its sidecars aside under a unique name.

    The caller must have closed every connection first: on
    Windows an open handle makes the rename fail, which is how
    a corrupt store used to crash its own recovery path.
    Returns the quarantine path, or "unmovable"."""
    path = Path(path)
    if path.is_symlink():
        # Moving the link strands the corrupt target and the
        # quarantine "copy" is just a pointer to it.
        logger.warning(
            "sqlite quarantine refused for symlinked %s",
            path.name)
        return "unmovable"
    stamp = int(time.time())
    dest = None
    for _ in range(100):
        cand = path.with_name(
            f"{path.stem}.corrupt-{stamp}-"
            f"{uuid.uuid4().hex[:8]}{path.suffix}")
        # Sidecars count too: replacing a previous quarantine's
        # -wal destroys the very recovery data quarantine keeps.
        if not cand.exists() and not any(
                Path(str(cand) + suf).exists()
                for suf in ("-wal", "-shm", "-journal")):
            dest = cand
            break
    if dest is None:
        logger.warning("sqlite quarantine found no free name")
        return "unmovable"
    moved_pairs = []
    try:
        # Sidecars first, main file last.
        for suffix in ("-wal", "-shm", "-journal", ""):
            src = Path(str(path) + suffix)
            if src.is_file():
                target = Path(str(dest) + suffix)
                src.replace(target)
                moved_pairs.append((src, target))
        return str(dest) if moved_pairs else None
    except OSError as exc:
        # Roll back: a WAL split from its main file is data
        # loss, not quarantine.
        for src, target in reversed(moved_pairs):
            try:
                target.replace(src)
            except OSError as rollback_exc:
                logger.warning(
                    "sqlite quarantine rollback failed (%s); "
                    "file left at %s",
                    type(rollback_exc).__name__, target)
        logger.warning("sqlite quarantine failed (%s)",
                       type(exc).__name__)
        return "unmovable"


def _init_failed(result) -> bool:
    """An init callback reporting failure (False / verdict
    dict) is not a healthy store: ignoring it returned the
    original path as clean over a half-initialised DB.
    Contradictory variants (ok=True beside status=fail, an
    error count, a timed_out flag, or a nested failing
    result) are failures exactly as on the event bus."""
    if result is False:
        return True
    from friday.events.bus import _result_failed
    return _result_failed(result)


def open_resilient(path, init):
    """Connect + init(path) a SQLite store, never raising
    DatabaseError for a corrupt/unmovable file.

    On failure the connection is closed BEFORE quarantining
    (Windows cannot rename an open file), sidecars move with
    the main file, and the store retries at the same path.
    If that still fails (file locked by another process,
    read-only folder, ...), it falls back to a fresh sibling
    ``<stem>.recovered-<id>.db`` and finally to ``:memory:``
    so boot is never bricked; the caller surfaces the
    quarantine as a degraded notice.
    Returns (conn, quarantined_or_None, effective_path)."""
    path = Path(path)
    try:
        # A missing profile subdir must not silently degrade
        # the store to :memory: (session-only data loss).
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.warning("sqlite parent mkdir failed (%s); "
                       "open may degrade", type(exc).__name__)
    quarantined = None
    if _is_linked(path):
        # Never connect/write through a symlinked or
        # hardlinked DB path; degrade to a recovered
        # sibling with the honest unmovable marker.
        logger.warning(
            "sqlite open refused for linked %s; original "
            "store preserved", path.name)
        quarantined = "unmovable"
        candidates = [path.with_name(
            f"{path.stem}.recovered-"
            f"{uuid.uuid4().hex[:8]}.db")]
    else:
        candidates = [path]
    for attempt, candidate in enumerate(candidates):
        conn = None
        try:
            conn = sqlite3.connect(str(candidate),
                                   check_same_thread=False)
            if _init_failed(init(conn)):
                # Unknown cause: operational handling preserves
                # the original store and degrades honestly.
                raise sqlite3.OperationalError(
                    "store init reported failure")
            return conn, quarantined, candidate
        except BaseException as exc:
            if not isinstance(exc, sqlite3.DatabaseError):
                # Init bug, not corruption: propagate, but do
                # not leak the open connection (Windows locks
                # the file against rename/overwrite).
                if conn is not None:
                    try:
                        conn.close()
                    except sqlite3.Error as close_exc:
                        logger.warning(
                            "sqlite close before raise failed (%s)",
                            type(close_exc).__name__)
                raise
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error as close_exc:
                    logger.warning(
                        "sqlite close before quarantine failed "
                        "(%s)", type(close_exc).__name__)
            if attempt == 0 and _is_operational(exc):
                # Locked/read-only/full disk: the store may be
                # perfectly healthy. Preserve it untouched and
                # degrade to a recovered sibling / memory with
                # an honest degraded marker, never quarantine.
                logger.warning(
                    "sqlite open operational failure (%s); "
                    "original store preserved", type(exc).__name__)
                quarantined = "unmovable"
                candidates.append(path.with_name(
                    f"{path.stem}.recovered-"
                    f"{uuid.uuid4().hex[:8]}.db"))
            elif attempt == 0 and candidate == path:
                quarantined = quarantine_db_files(path) \
                    or "unmovable"
                candidates.append(path)
            elif attempt == 0:
                # Recovered sibling (linked original): a
                # corrupt sibling never retries the linked
                # original path.
                candidates.append(path.with_name(
                    f"{path.stem}.recovered-"
                    f"{uuid.uuid4().hex[:8]}.db"))
            else:
                candidates.append(path.with_name(
                    f"{path.stem}.recovered-"
                    f"{uuid.uuid4().hex[:8]}.db"))
                if len(candidates) > 3:
                    break
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    init(conn)
    return conn, quarantined or "unmovable", Path(":memory:")


def _profile_db_candidates(root: Path) -> List[Path]:
    """Profile stores live at the profile root or one level down
    (memory/memory.db). Two bounded levels, never a recursive
    walk into model/worktree trees."""
    out: List[Path] = []
    try:
        entries = list(os.scandir(root))
    except OSError as exc:
        logger.warning("sqlite profile scan failed (%s); "
                       "corrupt stores may be missed",
                       type(exc).__name__)
        return out
    for entry in entries:
        try:
            # Never follow symlinks out of the profile: a linked
            # dir/file is not a profile store we may quarantine.
            if entry.is_file(follow_symlinks=False) and \
                    entry.name.lower().endswith(".db") \
                    and ".corrupt-" not in entry.name:
                out.append(Path(entry.path))
            elif entry.is_dir(follow_symlinks=False) and \
                    entry.name.lower() not in _SKIP_DIRS \
                    and not entry.name.startswith("."):
                for sub in os.scandir(entry.path):
                    if sub.is_file(follow_symlinks=False) and \
                            sub.name.lower().endswith(".db") \
                            and ".corrupt-" not in sub.name:
                        out.append(Path(sub.path))
        except OSError as exc:
            logger.warning("sqlite profile scan entry failed "
                           "(%s)", type(exc).__name__)
            continue
    return sorted(out)


def quarantine_corrupt_dbs(root) -> List[Tuple[str, str]]:
    """Quarantine every corrupt profile DB under ``root``.
    Returns [(db_name, quarantine_path_or_'unmovable'), ...] so
    the caller can surface a degraded notice per store instead
    of silently starting it empty."""
    root = Path(root)
    hits = []
    for path in _profile_db_candidates(root):
        dest = quarantine_if_corrupt(path)
        if dest:
            try:
                name = str(path.relative_to(root))
            except ValueError:
                name = path.name
            hits.append((name, dest))
    return hits


def quarantine_artifacts(root, *, limit: int = 20) -> List[str]:
    """Leftover ``*.corrupt-*`` files (relative names, sidecars
    folded into their main file). Doctor uses this so a store
    quarantined on an earlier boot still reports as degraded
    data loss until the user reviews/removes the corrupt copy,
    instead of looking healthy with silently-empty data."""
    root = Path(root)
    if isinstance(limit, bool) or not isinstance(limit, int) \
            or limit <= 0:
        return []
    limit = min(limit, 1000)
    found: List[str] = []
    dirs = [root]
    try:
        for entry in list(os.scandir(root))[:4096]:
            if entry.is_dir(follow_symlinks=False) and \
                    entry.name.lower() not in _SKIP_DIRS \
                    and not entry.name.startswith("."):
                dirs.append(Path(entry.path))
    except OSError as exc:
        logger.warning("sqlite artifact scan failed (%s)",
                       type(exc).__name__)
        return found
    for folder in dirs:
        try:
            entries = list(os.scandir(folder))
        except OSError as exc:
            logger.warning("sqlite artifact scan failed (%s)",
                           type(exc).__name__)
            continue
        for entry in entries:
            name = entry.name
            if ".corrupt-" not in name or name.endswith(
                    ("-wal", "-shm", "-journal")):
                continue
            try:
                if not entry.is_file(follow_symlinks=False):
                    continue
                found.append(str(
                    Path(entry.path).relative_to(root)))
            except (OSError, ValueError):
                continue
            if len(found) >= limit:
                return sorted(found)
    return sorted(found)


def close_store(obj) -> bool:
    """Close a store's SQLite connection if it holds one.

    Windows cannot rename/overwrite a DB file while a
    connection is open, so restart, upgrade and corrupt-DB
    quarantine all need handles released first; POSIX hides
    this by allowing unlink/rename of open files.  Idempotent;
    returns True when a connection was closed."""
    closed = False
    failed = False
    seen = set()
    for attr in ("_conn", "conn"):
        try:
            conn = getattr(obj, attr, None)
        except Exception as exc:  # noqa: BLE001
            failed = True
            logger.warning("sqlite close lookup failed (%s)",
                           type(exc).__name__)
            continue
        if isinstance(conn, sqlite3.Connection):
            if id(conn) not in seen:
                seen.add(id(conn))
                try:
                    conn.close()
                    closed = True
                except sqlite3.Error as exc:
                    failed = True
                    logger.warning("sqlite close failed (%s)",
                                   type(exc).__name__)
            # Clear every alias, not just the first: a second
            # attribute still pointing at the closed
            # connection reads as a live store downstream.
            try:
                setattr(obj, attr, None)
            except Exception as exc:  # noqa: BLE001
                failed = True
                logger.warning("sqlite close clear failed (%s)",
                               type(exc).__name__)
    return closed and not failed
