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

# Scan caps: a profile folder stuffed with files (or a hostile
# symlink farm) must not make boot/doctor materialise an
# unbounded directory listing or integrity-check hundreds of
# databases. Truncation is logged, never silent.
_MAX_SCAN_ENTRIES = 4096
_MAX_DB_CANDIDATES = 512
_MAX_ARTIFACT_DIRS = 256
_INTEGRITY_DEADLINE_S = 5.0


def _scandir_capped(path, cap: int = _MAX_SCAN_ENTRIES):
    """Yield at most ``cap`` DirEntries, closing the iterator.
    Materialising list(os.scandir(huge_dir)) at boot is the
    unbounded scan this replaces."""
    count = 0
    with os.scandir(path) as it:
        for entry in it:
            count += 1
            if count > cap:
                logger.warning(
                    "sqlite scan truncated at %d entries in %s; "
                    "later entries not checked", cap,
                    Path(path).name)
                return
            yield entry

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


def _is_locked(exc: BaseException) -> bool:
    text = str(exc).lower()
    return "locked" in text or "busy" in text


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
    from friday.atomic_io import file_signature
    sig = file_signature(path)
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
                # integrity_check(1) still walks the whole DB:
                # a huge store must not stall boot unboundedly.
                # Past the deadline the check aborts as
                # interrupted = inconclusive, never corrupt.
                deadline = time.monotonic() \
                    + _INTEGRITY_DEADLINE_S
                conn.set_progress_handler(
                    lambda: 1 if time.monotonic() > deadline
                    else 0, 1000)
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
    return quarantine_db_files(path, sig)


def quarantine_db_files(path, expected_signature=None) \
        -> Optional[str]:
    """Move a DB and its sidecars aside under a unique name.

    The caller must have closed every connection first: on
    Windows an open handle makes the rename fail, which is how
    a corrupt store used to crash its own recovery path.
    Returns the quarantine path, "unmovable", or None when
    ``expected_signature`` no longer matches: a peer
    instance already quarantined the corrupt DB and may
    have created a fresh store with new rows, and moving
    that fresh DB aside erased them (prod11-a). None
    means reload/open what stands there now. The check
    and moves hold the interprocess lock so a cooperating
    peer quarantine cannot interleave."""
    path = Path(path)
    if path.is_symlink() or (
            path.exists() and path.is_file()
            and path.stat().st_nlink > 1):
        # Moving the link strands the corrupt target and the
        # quarantine "copy" is just a pointer to it; moving
        # one hardlink name diverges the other alias.
        logger.warning(
            "sqlite quarantine refused for linked %s",
            path.name)
        return "unmovable"
    from friday.atomic_io import (
        file_signature, interprocess_lock)
    try:
        with interprocess_lock(path):
            if expected_signature is not None and \
                    file_signature(path) \
                    != expected_signature:
                return None
            return _quarantine_db_files_locked(path)
    except OSError as exc:
        logger.warning("sqlite quarantine lock failed (%s)",
                       type(exc).__name__)
        return "unmovable"


def _quarantine_db_files_locked(path) -> Optional[str]:
    path = Path(path)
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


_LEADING_NOISE = None  # compiled lazily in _first_keyword


def _first_keyword(sql) -> str:
    """First SQL keyword, skipping whitespace/comments/parens.
    Non-string input (a programming error sqlite will report)
    yields "" so the statement passes through untouched."""
    global _LEADING_NOISE
    if not isinstance(sql, str):
        return ""
    if _LEADING_NOISE is None:
        import re
        _LEADING_NOISE = re.compile(
            r"\A(?:\s+|--[^\n]*(?:\n|\Z)|/\*.*?\*/|\()+",
            re.DOTALL)
    text = _LEADING_NOISE.sub("", sql, count=1)
    word = []
    for ch in text:
        if ch.isalpha() or ch == "_":
            word.append(ch)
        else:
            break
    return "".join(word).upper()


def _split_script(script: str):
    """Split an executescript body into single statements.

    ``sqlite3.complete_statement`` knows about string literals
    and CREATE TRIGGER ... BEGIN ... END bodies, so checking it
    at every semicolon splits exactly where SQLite would."""
    out = []
    buf = ""
    for ch in script:
        buf += ch
        if ch == ";" and sqlite3.complete_statement(buf):
            if _first_keyword(buf):
                out.append(buf)
            buf = ""
    if _first_keyword(buf):
        out.append(buf)
    return out


class _InitConnection:
    """Connection proxy used only while a store's init runs.

    Fresh-profile startup was fsync-bound: under the legacy
    isolation level every CREATE TABLE/INDEX in an init script
    autocommits (one fsync per statement, ~10 stores), and
    ``executescript`` implicitly commits any open transaction
    before running, so callers could not batch schema creation
    themselves.  This proxy lazily opens ONE transaction at
    the first write/DDL statement and routes executescript
    statement-by-statement into it, so a whole schema lands in
    a single commit.  Durability is unchanged: synchronous
    stays whatever the init sets (FULL unless the store itself
    chose NORMAL, e.g. the quota ledger), and the single
    commit fsyncs exactly as the last autocommit did.  A crash
    or exception mid-init rolls the partial schema back
    instead of leaving a half-migrated store for the next boot
    to trip over; init is idempotent, so the next boot simply
    re-runs it.

    Statements that cannot run inside a transaction keep
    working: PRAGMA journal_mode/foreign_keys and VACUUM/
    ATTACH/DETACH first commit any open init transaction
    (journal_mode is otherwise a silent no-op inside one,
    which would quietly drop WAL).  Reads and table_info
    pragmas never open the transaction, so a corrupt file is
    still detected by the init's first read/write exactly as
    before.  Everything else delegates to the real connection,
    which is what open_resilient returns.
    """

    __slots__ = ("_conn",)

    def __init__(self, conn):
        object.__setattr__(self, "_conn", conn)

    def __getattr__(self, name):
        return getattr(object.__getattribute__(self, "_conn"),
                       name)

    def __setattr__(self, name, value):
        if name in ("row_factory", "text_factory",
                    "isolation_level"):
            setattr(object.__getattribute__(self, "_conn"),
                    name, value)
        else:
            object.__setattr__(self, name, value)

    def _begin(self):
        conn = object.__getattribute__(self, "_conn")
        if not conn.in_transaction:
            # IMMEDIATE takes the write lock up front (waiting
            # out busy_timeout): concurrent fresh inits then
            # serialise instead of both reading an empty schema
            # and one dying on the deferred-upgrade lock, which
            # open_resilient used to degrade to "unmovable".
            conn.execute("BEGIN IMMEDIATE")

    def _commit_open(self):
        conn = object.__getattribute__(self, "_conn")
        if conn.in_transaction:
            conn.commit()

    def execute(self, sql, parameters=()):
        conn = object.__getattribute__(self, "_conn")
        head = _first_keyword(sql)
        if head == "PRAGMA":
            # journal_mode/foreign_keys are no-ops inside a
            # transaction; commit first so they really apply.
            body = sql.upper() if isinstance(sql, str) else ""
            if conn.in_transaction and (
                    "JOURNAL_MODE" in body
                    or "FOREIGN_KEYS" in body):
                self._commit_open()
            return conn.execute(sql, parameters)
        if head in ("SELECT", "EXPLAIN", "VALUES", "BEGIN",
                    "COMMIT", "END", "ROLLBACK", "SAVEPOINT",
                    "RELEASE"):
            return conn.execute(sql, parameters)
        if head == "WITH":
            # WITH ... SELECT is a read; WITH ... INSERT/UPDATE/
            # DELETE is a write and must join the transaction.
            body = sql.upper() if isinstance(sql, str) else ""
            if not any(f" {kw} " in f" {body} " for kw in
                       ("INSERT", "UPDATE", "DELETE", "REPLACE")):
                return conn.execute(sql, parameters)
        if head in ("VACUUM", "ATTACH", "DETACH"):
            self._commit_open()
            return conn.execute(sql, parameters)
        if head:
            self._begin()
        return conn.execute(sql, parameters)

    def executemany(self, sql, seq_of_parameters):
        conn = object.__getattribute__(self, "_conn")
        if _first_keyword(sql) not in ("SELECT", "PRAGMA", ""):
            self._begin()
        return conn.executemany(sql, seq_of_parameters)

    def executescript(self, script):
        conn = object.__getattribute__(self, "_conn")
        cursor = None
        for statement in _split_script(script):
            cursor = self.execute(statement)
        return cursor if cursor is not None else conn.cursor()

    def commit(self):
        self._commit_open()

    def rollback(self):
        conn = object.__getattribute__(self, "_conn")
        if conn.in_transaction:
            conn.rollback()


def _run_init(conn, init):
    """Run a store init batched (see _InitConnection), then
    commit whatever it left open and restore the legacy
    isolation level the store's runtime code expects.  On any
    failure the partial init rolls back before propagating."""
    conn.isolation_level = None
    try:
        result = init(_InitConnection(conn))
        if _init_failed(result):
            if conn.in_transaction:
                conn.rollback()
            return result
        if conn.in_transaction:
            conn.commit()
        return result
    except BaseException:
        try:
            if conn.in_transaction:
                conn.rollback()
        except sqlite3.Error as rollback_exc:
            logger.warning("sqlite init rollback failed (%s)",
                           type(rollback_exc).__name__)
        raise
    finally:
        conn.isolation_level = ""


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
    from friday.atomic_io import file_signature
    open_sig = file_signature(path)
    lock_deadline = time.monotonic() + 30.0
    first_failure = True
    fallbacks = 0
    for candidate in candidates:
        conn = None
        try:
            conn = sqlite3.connect(str(candidate), timeout=30.0,
                                   check_same_thread=False)
            # Before init: several stores set journal_mode=WAL
            # before their own busy_timeout, and switching the
            # journal on a fresh file needs an exclusive lock.
            # Without this, concurrent first-openers on Windows
            # got "database is locked" and degraded to a
            # recovered sibling ("unmovable") over a healthy DB.
            conn.execute("PRAGMA busy_timeout=30000")
            if _init_failed(_run_init(conn, init)):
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
            if first_failure and _is_locked(exc) \
                    and time.monotonic() < lock_deadline:
                # Another opener is mid-init on the same fresh
                # file: wait and retry the real path instead of
                # degrading a healthy store to "unmovable".
                time.sleep(0.05)
                candidates.append(candidate)
            elif first_failure and _is_operational(exc):
                # Locked/read-only/full disk: the store may be
                # perfectly healthy. Preserve it untouched and
                # degrade to a recovered sibling / memory with
                # an honest degraded marker, never quarantine.
                logger.warning(
                    "sqlite open operational failure (%s); "
                    "original store preserved", type(exc).__name__)
                quarantined = "unmovable"
                first_failure = False
                candidates.append(path.with_name(
                    f"{path.stem}.recovered-"
                    f"{uuid.uuid4().hex[:8]}.db"))
            elif first_failure and candidate == path:
                moved = quarantine_db_files(path, open_sig)
                if moved is None:
                    # Peer already quarantined the corrupt
                    # DB; what stands there now is its fresh
                    # store. Open it, never move it aside.
                    quarantined = None
                    open_sig = file_signature(path)
                else:
                    quarantined = moved
                first_failure = False
                candidates.append(path)
            elif first_failure:
                # Recovered sibling (linked original): a
                # corrupt sibling never retries the linked
                # original path.
                first_failure = False
                candidates.append(path.with_name(
                    f"{path.stem}.recovered-"
                    f"{uuid.uuid4().hex[:8]}.db"))
            else:
                fallbacks += 1
                candidates.append(path.with_name(
                    f"{path.stem}.recovered-"
                    f"{uuid.uuid4().hex[:8]}.db"))
                if fallbacks > 2:
                    break
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    _run_init(conn, init)
    return conn, quarantined or "unmovable", Path(":memory:")


def _profile_db_candidates(root: Path) -> List[Path]:
    """Profile stores live at the profile root or one level down
    (memory/memory.db). Two bounded levels, never a recursive
    walk into model/worktree trees. Entry and candidate counts
    are capped: a stuffed profile dir cannot stall boot."""
    out: List[Path] = []
    try:
        entries = list(_scandir_capped(root))
    except OSError as exc:
        logger.warning("sqlite profile scan failed (%s); "
                       "corrupt stores may be missed",
                       type(exc).__name__)
        return out
    for entry in entries:
        if len(out) >= _MAX_DB_CANDIDATES:
            logger.warning(
                "sqlite profile scan truncated at %d candidate "
                "databases; later stores not checked",
                _MAX_DB_CANDIDATES)
            break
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
                for sub in _scandir_capped(entry.path):
                    if len(out) >= _MAX_DB_CANDIDATES:
                        break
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
        for entry in _scandir_capped(root):
            if entry.is_dir(follow_symlinks=False) and \
                    entry.name.lower() not in _SKIP_DIRS \
                    and not entry.name.startswith("."):
                if len(dirs) <= _MAX_ARTIFACT_DIRS:
                    dirs.append(Path(entry.path))
    except OSError as exc:
        logger.warning("sqlite artifact scan failed (%s)",
                       type(exc).__name__)
        return found
    for folder in dirs:
        try:
            entries = list(_scandir_capped(folder))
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


class StoreClosedError(OSError, ValueError):
    """A profile store was used after close (restart/shutdown
    racing an in-flight request or daemon tick).

    Both OSError and ValueError so existing route handlers map
    it to a typed refusal (503/422) instead of an unhandled
    AttributeError/ProgrammingError 500 with a traceback
    (prod3-a: closed panel memory/scheduler/cloud all raised
    'NoneType has no attribute execute')."""


class _ClosedConnection:
    """Stand-in left in a closed store's _conn slot.

    Every operation raises StoreClosedError naming the store
    state; close() stays a no-op so double-close and panel
    close-walks remain idempotent. Reopening a store replaces
    it with a real connection as before.
    """

    def close(self) -> None:
        return None

    def __getattr__(self, name):
        raise StoreClosedError(
            "profile store is closed (JARVIS is restarting "
            "or shutting down); retry after restart")

    def __setattr__(self, name, value):
        raise StoreClosedError(
            "profile store is closed (JARVIS is restarting "
            "or shutting down); retry after restart")


def close_store(obj) -> bool:
    """Close a store's SQLite connection if it holds one.

    Windows cannot rename/overwrite a DB file while a
    connection is open, so restart, upgrade and corrupt-DB
    quarantine all need handles released first; POSIX hides
    this by allowing unlink/rename of open files.  Idempotent;
    returns True when a connection was closed. The slot is
    left holding a _ClosedConnection, never None or a dead
    sqlite3.Connection, so use-after-close is a typed
    StoreClosedError on every store uniformly."""
    closed = False
    failed = False
    seen = set()
    # Every attribute actually holding a connection, not
    # just the conventional _conn/conn names (run50-fix-b2):
    # a store keeping its handle as _db/connection/_sqlite
    # (or in a __slots__ slot) survived the panel
    # close-walk and Windows teardown then failed
    # PermissionError/WinError 32 unlinking its DB
    # (router.db shape).  Scan the object's own storage
    # without invoking properties; the legacy names are
    # still probed below for property-backed stores.
    attrs = []
    try:
        attrs.extend(vars(obj))
    except TypeError:  # slots-only object
        pass
    for klass in type(obj).__mro__:
        slots = klass.__dict__.get("__slots__")
        if isinstance(slots, str):
            slots = (slots,)
        for slot in slots or ():
            if slot not in ("__dict__", "__weakref__") \
                    and slot not in attrs:
                attrs.append(slot)
    for attr in ("_conn", "conn"):
        if attr not in attrs:
            attrs.append(attr)
    for attr in attrs:
        try:
            conn = getattr(obj, attr, None)
        except StoreClosedError:
            # A `conn` property over an already-closed _conn
            # raises the typed closed error on lookup: that
            # is the idempotent double-close (panel walk
            # revisits shared stores), not a failure.
            closed = True
            continue
        except Exception as exc:  # noqa: BLE001
            failed = True
            logger.warning("sqlite close lookup failed (%s)",
                           type(exc).__name__)
            continue
        if isinstance(conn, _ClosedConnection):
            closed = True  # already closed: idempotent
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
            # Replace every alias, not just the first: a second
            # attribute still pointing at the closed
            # connection reads as a live store downstream, and
            # None crashes use-after-close untyped.
            try:
                setattr(obj, attr, _ClosedConnection())
            except Exception as exc:  # noqa: BLE001
                failed = True
                logger.warning("sqlite close clear failed (%s)",
                               type(exc).__name__)
    return closed and not failed
