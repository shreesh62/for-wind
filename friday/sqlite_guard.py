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


# A metadata signature is not corrupt-file identity: merely
# reading a file can move its ctime (relatime atime update on
# btrfs/overlayfs, suite48), and chmod/utime/antivirus do the
# same, so a signature captured before the open that proved
# corruption routinely mismatches by quarantine time with the
# corrupt bytes untouched. Treating that mismatch as "a peer
# already recovered" left the corrupt DB in place, degraded
# the store to a recovered sibling, and reported
# quarantined=None. Identity for quarantine is therefore the
# content: a digest of the judged-corrupt bytes (when the
# header already proves corruption, so healthy DBs are never
# hashed on the boot path) plus, under the lock, a fresh
# corruption verdict on whatever stands at the path now.
_DIGEST_CAP_BYTES = 256 * 1024 * 1024


def _digest_file(path):
    """(blake2b-128 digest, size) streamed, or (None, size)
    when unreadable or past the cap."""
    import hashlib
    try:
        size = Path(path).stat().st_size
    except OSError:
        return None, None
    if size > _DIGEST_CAP_BYTES:
        return None, size
    hasher = hashlib.blake2b(digest_size=16)
    try:
        with Path(path).open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                hasher.update(chunk)
    except OSError:
        return None, size
    return hasher.digest(), size


def _corrupt_identity(path):
    """(digest, size) when the header alone proves the file
    is not SQLite; (None, size-or-None) otherwise. Healthy
    and integrity-only-corrupt DBs are not hashed here."""
    path = Path(path)
    try:
        size = path.stat().st_size
        if size == 0 or not path.is_file():
            return None, size
        with path.open("rb") as fh:
            head = fh.read(16)
    except OSError:
        return None, None
    if head == b"SQLite format 3\x00":
        return None, size
    return _digest_file(path)


def _db_state(path) -> str:
    """absent / empty / valid / corrupt_header /
    corrupt_integrity / inconclusive, for whatever stands
    at ``path`` right now. A peer's fresh store is empty or
    valid (header + integrity), never corrupt_header; an
    operational failure is inconclusive, never corrupt."""
    path = Path(path)
    try:
        if not path.exists():
            return "absent"
        if not path.is_file():
            return "inconclusive"
        if path.stat().st_size == 0:
            return "empty"
        with path.open("rb") as fh:
            head = fh.read(16)
    except OSError:
        return "inconclusive"
    if head != b"SQLite format 3\x00":
        return "corrupt_header"
    try:
        conn = sqlite3.connect(
            "file:" + quote(str(path)) + "?mode=ro", uri=True)
        try:
            deadline = time.monotonic() + _INTEGRITY_DEADLINE_S
            conn.set_progress_handler(
                lambda: 1 if time.monotonic() > deadline
                else 0, 1000)
            row = conn.execute(
                "PRAGMA integrity_check(1)").fetchone()
        finally:
            conn.close()
    except sqlite3.DatabaseError as exc:
        return "inconclusive" if _is_operational(exc) \
            else "corrupt_integrity"
    except (OSError, ValueError, sqlite3.Error):
        return "inconclusive"
    return "valid" if row and row[0] == "ok" \
        else "corrupt_integrity"


# file_signature's change field is POSIX ctime_ns on POSIX
# but NT ChangeTime on Windows: FILETIME-based ns since
# 1601, not unix ns (run56). Both spellings convert to the
# same unix instant here; treating the Windows value as
# out-of-range discarded ``since`` entirely, so a plain-
# signature caller (no digest riding along) could never
# identify the peer's evidence and reported None.
_FILETIME_EPOCH_OFFSET_S = 11644473600


def _signature_since(change_ns):
    """Unix seconds for a file_signature change field, or
    None when it names no plausible instant either way."""
    if not isinstance(change_ns, int) or change_ns <= 0:
        return None
    seconds = change_ns / 1e9
    if 0 < seconds < 4102444800:
        return seconds
    seconds -= _FILETIME_EPOCH_OFFSET_S
    if 0 < seconds < 4102444800:
        return seconds
    return None


def _rename_time(path, st) -> float:
    """When ``path`` was renamed into place, unix seconds.

    POSIX ctime moves on rename; Windows st_ctime is the
    creation time and does not, so the artifact of a store
    created long before it corrupted looked ancient and
    was never attributed to the peer (run56). The NT
    ChangeTime moves on rename exactly like POSIX ctime."""
    if os.name == "nt":
        from friday.atomic_io import _windows_change_time_ns
        converted = _signature_since(
            _windows_change_time_ns(path))
        if converted is not None:
            return converted
    return st.st_ctime


def _find_quarantine_evidence(path, expected_digest=None,
                              expected_size=None, since=None):
    """The peer's quarantine artifact for the corrupt bytes
    we judged, or None. The race loser must report the
    preserved copy, not quarantined=None over a store that
    did lose its data. Exact digest match wins; otherwise
    same size and renamed since we started looking (rename
    moves the change time, the corrupt bytes' mtime does
    not). An old unrelated artifact is never attributed."""
    path = Path(path)
    if expected_digest is None and expected_size is None:
        return None
    prefix = f"{path.stem}.corrupt-"
    candidates = []
    try:
        entries = list(_scandir_capped(path.parent))
    except OSError:
        return None
    for entry in entries:
        name = entry.name
        if not name.startswith(prefix) \
                or not name.endswith(path.suffix) \
                or name.endswith(
                    ("-wal", "-shm", "-journal")):
            continue
        try:
            if not entry.is_file(follow_symlinks=False):
                continue
            st = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        candidates.append((_rename_time(entry.path, st),
                           Path(entry.path), st.st_size))
    if expected_digest is not None:
        for _ctime, cand, size in candidates[:64]:
            if expected_size is not None \
                    and size != expected_size:
                continue
            digest, _size = _digest_file(cand)
            if digest is not None \
                    and digest == expected_digest:
                return str(cand)
    if expected_size is not None and since is not None:
        fresh = [(ctime, cand) for ctime, cand, size
                 in candidates
                 if size == expected_size
                 and ctime >= since - 2.0]
        if fresh:
            return str(max(fresh)[1])
    return None


class _QuarantineSignature(tuple):
    """A file_signature tuple carrying the judged-corrupt
    content identity, so quarantine_db_files keeps its
    (path, expected_signature) call shape: peer-race
    wrappers and other callers forwarding the signature
    forward the identity with it. Equality with the plain
    signature tuple is unchanged."""
    def __new__(cls, sig, digest=None, size=None,
                since=None):
        self = super().__new__(cls, sig or ())
        self.digest = digest
        self.size = size
        self.since = since
        return self


def _with_identity(sig, digest, size, since):
    if sig is None:
        # Absent at capture: no corrupt bytes were judged,
        # so the failure is about the file init itself
        # created; quarantine keeps its unconditional
        # move for that shape.
        return None
    return _QuarantineSignature(
        sig, digest=digest, size=size, since=since)


def _recover_wrong_type_db(path) -> Optional[str]:
    """Quarantine a folder/FIFO/link-to-non-file standing
    where the DB (or a -wal/-shm/-journal sidecar)
    belongs; return the main dest, else a sidecar dest,
    else None (prod20-a).

    Standalone, such a DB degraded to a fresh recovered
    sibling on every boot -- quota/scheduler state lost
    on every restart, sibling clutter growing -- and
    only the panel boot sweep ever moved the blocker.
    Contents/link are preserved, a link's target is
    untouched, and recovery is exactly once under the
    store lock. A link to a regular DB keeps the
    linked-store refusal; a linked sidecar is foreign
    state SQLite would write through, so its link is
    quarantined like the inbox/toast contract."""
    from friday.atomic_io import (
        recover_linked_or_wrong_type_state_file,
        recover_wrong_type_state_file)
    dest = recover_wrong_type_state_file(path)
    side_dest = None
    for suffix in ("-wal", "-shm", "-journal"):
        # Hardlinked sidecar too (prod30-a): SQLite
        # would write through the alias into another
        # store's WAL, or refuse and wedge the DB.
        kept = recover_linked_or_wrong_type_state_file(
            Path(str(path) + suffix))
        if kept is not None and side_dest is None:
            side_dest = kept
    chosen = dest or side_dest
    return str(chosen) if chosen is not None else None


def quarantine_if_corrupt(path) -> Optional[str]:
    path = Path(path)
    try:
        recovered = _recover_wrong_type_db(path)
    except OSError as exc:
        logger.warning(
            "sqlite wrong-type recovery failed for %s (%s)",
            path.name, type(exc).__name__)
        return "unmovable"
    if recovered is not None:
        return recovered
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
        # Orphan sidecars (prod12-a): main absent/empty
        # (crash, partial restore, torn copy) beside a
        # non-empty -wal/-journal is not "no store" --
        # opening a fresh DB there makes SQLite discard
        # the sidecar, destroying the only recovery copy
        # of committed rows. Quarantine the sidecars
        # aside instead. A zero-byte -wal is the normal
        # checkpointed state and stays clean; -shm holds
        # no data. The recheck and move hold the
        # interprocess lock so a cooperating peer creating
        # its fresh store cannot interleave.
        def _orphan_sidecar() -> bool:
            for suffix in ("-wal", "-journal"):
                side = Path(str(path) + suffix)
                try:
                    info = side.lstat()
                except OSError:
                    continue
                import stat as _stat
                if _stat.S_ISREG(info.st_mode) \
                        and info.st_size > 0:
                    return True
            return False

        if not _orphan_sidecar():
            return None
        from friday.atomic_io import interprocess_lock
        try:
            with interprocess_lock(path):
                if (not path.is_file()
                        or path.stat().st_size == 0) \
                        and _orphan_sidecar():
                    return quarantine_db_files(path)
                return None  # peer's fresh store stands
        except OSError as exc:
            logger.warning(
                "sqlite orphan-sidecar quarantine failed "
                "(%s)", type(exc).__name__)
            return "unmovable"
    from friday.atomic_io import file_signature
    sig = file_signature(path)
    since = time.time()
    digest, size = _corrupt_identity(path)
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
    if digest is None:
        # Integrity-proven corruption: digest the judged
        # bytes now so a peer race can still be told apart
        # from a metadata-only signature move.
        digest, size = _digest_file(path)
    return quarantine_db_files(
        path, _with_identity(sig, digest, size, since))


def quarantine_db_files(path, expected_signature=None,
                        expected_digest=None,
                        expected_size=None, since=None) \
        -> Optional[str]:
    """Move a DB and its sidecars aside under a unique name.

    The caller must have closed every connection first: on
    Windows an open handle makes the rename fail, which is how
    a corrupt store used to crash its own recovery path.
    Returns the quarantine path (byte-exact: a rename, never
    a re-encode), "unmovable", or None when what stands
    there now is a peer's fresh/absent store with no
    quarantine artifact to report. A signature mismatch
    alone proves neither: reading the corrupt file moves
    its ctime on relatime filesystems (suite48), so under
    the lock the current file is re-judged by content --
    still corrupt (bad header, or the exact judged bytes)
    moves aside; valid/empty/absent is the peer's recovery
    and is never moved (prod11-a), but the peer's preserved
    copy is returned as evidence when it can be identified
    by digest, or by size and rename time. The check and
    moves hold the interprocess lock so a cooperating peer
    quarantine cannot interleave."""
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
    if isinstance(expected_signature, tuple):
        if expected_digest is None:
            expected_digest = getattr(
                expected_signature, "digest", None)
        if expected_size is None:
            expected_size = getattr(
                expected_signature, "size", None)
        if since is None:
            since = getattr(expected_signature, "since",
                            None)
        if expected_size is None and \
                len(expected_signature) > 2:
            expected_size = expected_signature[2]
        if expected_digest is None and \
                len(expected_signature) > 5:
            expected_digest = expected_signature[5]
        if since is None and len(expected_signature) > 4:
            # Change time of the judged file: the peer's
            # rename cannot predate it. POSIX ctime_ns and
            # Windows FILETIME-based ChangeTime both
            # convert (run56: ignoring the Windows spelling
            # left since=None and the evidence unfindable).
            since = _signature_since(expected_signature[4])
    try:
        with interprocess_lock(path):
            if expected_signature is not None and \
                    file_signature(path) \
                    != expected_signature:
                state = _db_state(path)
                if state == "corrupt_header":
                    pass  # same corrupt store, metadata moved
                elif state == "corrupt_integrity" and \
                        expected_digest is not None and \
                        _digest_file(path)[0] \
                        == expected_digest:
                    pass  # exact judged bytes still stand
                elif state in ("valid", "empty", "absent"):
                    return _find_quarantine_evidence(
                        path, expected_digest,
                        expected_size, since)
                else:
                    # Inconclusive, or integrity-corrupt
                    # bytes we did not judge (a peer may be
                    # mid-write): never move it; the caller
                    # retries the open and re-judges.
                    return None
            moved = _quarantine_db_files_locked(path)
            if moved is None:
                return _find_quarantine_evidence(
                    path, expected_digest, expected_size,
                    since)
            return moved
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


def _recovered_sibling(path, index: int = 0) -> Path:
    """Deterministic recovered sibling (prod29-a).

    A linked/unopenable store degraded to a RANDOM
    ``<stem>.recovered-<id>.db`` on every boot: jobs
    written in one boot were lost on the next (a fresh
    empty sibling each time) and siblings accumulated
    forever. The recovered store is one named sibling
    reused across boots, so degraded state survives
    restart exactly like the real store would; only
    when that sibling itself is linked/corrupt does
    the sequence step to ``-2``, ``-3`` -- still
    deterministic, so the next boot retries the same
    sequence and lands on the same live sibling.
    """
    suffix = path.suffix or ".db"
    if index <= 0:
        return path.with_name(
            f"{path.stem}.recovered{suffix}")
    return path.with_name(
        f"{path.stem}.recovered-{index + 1}{suffix}")


def open_resilient(path, init):
    """Connect + init(path) a SQLite store, never raising
    DatabaseError for a corrupt/unmovable file.

    On failure the connection is closed BEFORE quarantining
    (Windows cannot rename an open file), sidecars move with
    the main file, and the store retries at the same path.
    If that still fails (file locked by another process,
    read-only folder, ...), it falls back to a fresh sibling
    the deterministic ``<stem>.recovered.db`` sibling
    (reused across boots) and finally to ``:memory:``
    so boot is never bricked; the caller surfaces the
    quarantine as a degraded notice.
    Returns (conn, quarantined_or_None, effective_path)."""
    path = Path(path)
    try:
        # A missing profile subdir must not silently degrade
        # the store to :memory: (session-only data loss);
        # a subdir restored as a file is quarantined and
        # recreated (prod20-a) instead of degrading every
        # standalone store under it to a sibling/memory.
        from friday.atomic_io import ensure_state_dir
        ensure_state_dir(path.parent)
    except OSError as exc:
        logger.warning("sqlite parent mkdir failed (%s); "
                       "open may degrade", type(exc).__name__)
    quarantined = None
    try:
        quarantined = _recover_wrong_type_db(path)
    except OSError as exc:
        logger.warning(
            "sqlite wrong-type recovery failed for %s (%s); "
            "open may degrade", path.name,
            type(exc).__name__)
        quarantined = "unmovable"
    if quarantined == "unmovable" or _is_linked(path):
        # Never connect/write through a symlinked or
        # hardlinked DB path; degrade to a recovered
        # sibling with the honest unmovable marker.
        logger.warning(
            "sqlite open refused for linked %s; original "
            "store preserved", path.name)
        quarantined = "unmovable"
        candidates = [_recovered_sibling(path)]
    else:
        candidates = [path]
    from friday.atomic_io import file_signature
    linked = quarantined == "unmovable"
    open_sig = file_signature(path)
    open_since = time.time()
    open_digest, open_size = (None, None) if linked \
        else _corrupt_identity(path)
    lock_deadline = time.monotonic() + 30.0
    # Bounded quarantine cycles, not one-shot: a signature
    # mismatch / inconclusive verdict on the first failure
    # used to spend the only quarantine attempt, so the
    # retry failed on the same corrupt file and degraded
    # to a recovered sibling with quarantined=None
    # (suite48). Each cycle re-judges what stands there;
    # a peer's fresh store simply opens on the retry.
    quarantine_cycles = 0
    degraded = False
    fallbacks = 0
    # Next recovered-sibling index to try: the linked
    # path already queued index 0; a main-path failure
    # must land on index 0, not skip to -2.
    _fallback_index = 0 if candidates[0] != path else -1
    for candidate in candidates:
        conn = None
        try:
            if candidate != path:
                try:
                    _recover_wrong_type_db(candidate)
                except OSError:
                    pass
                if _is_linked(candidate):
                    raise sqlite3.OperationalError(
                        "recovered sibling is linked")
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
            if not degraded and _is_locked(exc) \
                    and time.monotonic() < lock_deadline:
                # Another opener is mid-init on the same fresh
                # file: wait and retry the real path instead of
                # degrading a healthy store to "unmovable".
                time.sleep(0.05)
                candidates.append(candidate)
            elif not degraded and candidate == path \
                    and not linked \
                    and not _is_operational(exc) \
                    and quarantine_cycles < 3:
                quarantine_cycles += 1
                if open_size is None and isinstance(
                        open_sig, tuple) \
                        and len(open_sig) > 2:
                    open_size = open_sig[2]
                if open_digest is None:
                    # Integrity-proven corruption: digest
                    # the judged bytes, but only while the
                    # size still matches the file we
                    # opened -- a changed size is a peer
                    # swap, and digesting its fresh store
                    # would misidentify the evidence.
                    try:
                        current_size = path.stat().st_size
                    except OSError:
                        current_size = None
                    if current_size is not None and \
                            current_size == open_size:
                        open_digest, _size = \
                            _digest_file(path)
                moved = quarantine_db_files(
                    path, _with_identity(
                        open_sig, open_digest, open_size,
                        open_since))
                if moved is not None:
                    # Our move, or the peer's preserved
                    # copy: either way the corrupt bytes
                    # are accounted for, never None over
                    # a quarantined store.
                    quarantined = moved
                # Retry at the same path: fresh after our
                # move, the peer's store after theirs, or
                # a re-judgement of the same corrupt file
                # after an inconclusive verdict.
                open_sig = file_signature(path)
                open_since = time.time()
                open_digest, open_size = \
                    _corrupt_identity(path)
                candidates.append(path)
            elif not degraded and _is_operational(exc):
                # Locked/read-only/full disk: the store may be
                # perfectly healthy. Preserve it untouched and
                # degrade to a recovered sibling / memory with
                # an honest degraded marker, never quarantine.
                logger.warning(
                    "sqlite open operational failure (%s); "
                    "original store preserved", type(exc).__name__)
                if not quarantined:
                    quarantined = "unmovable"
                degraded = True
                _fallback_index += 1
                candidates.append(_recovered_sibling(
                    path, _fallback_index))
            elif not degraded:
                # Recovered sibling (linked original), or
                # quarantine cycles exhausted with the
                # corrupt file still standing: degrade
                # honestly, never quarantined=None.
                if not quarantined:
                    quarantined = "unmovable"
                degraded = True
                _fallback_index += 1
                candidates.append(_recovered_sibling(
                    path, _fallback_index))
            else:
                fallbacks += 1
                _fallback_index += 1
                candidates.append(_recovered_sibling(
                    path, _fallback_index))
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
