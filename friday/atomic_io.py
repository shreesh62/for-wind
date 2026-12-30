"""Atomic text writes safe under concurrent writers, on Windows too.

Every writer gets its own unique temp file in the target
directory, so parallel saves (panel toggle flips, memory stores,
daemon state) can never rename each other's temp file away
(FileNotFoundError) or interleave partial content. The final
replace is atomic: readers see the old file or the new one,
never a torn write. Last writer wins, which is the correct
semantics for these state files.

Windows is stricter than POSIX here: MoveFileEx with
REPLACE_EXISTING fails with PermissionError (winerror 5 access
denied, 32 sharing violation, 33 lock violation) when the
destination is momentarily held open without delete sharing --
by another writer's replace in flight, a reader, an antivirus
scan or the search indexer. POSIX rename never fails that way,
which hid the bug until concurrent saves ran on a real Windows
host. Two general defences, neither test-specific:

- replaces to the same destination are serialised in-process
  (striped locks keyed by the normalised destination path), so
  our own writers never collide with each other;
- a transient sharing/lock violation is retried with bounded
  exponential backoff, so a brief external hold (AV, indexer,
  another process) clears instead of crashing the save. A real
  permission error still raises, just after the bounded window.
"""
from __future__ import annotations

import errno
import os
import random
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Optional, Union

# Seams so tests can simulate a Windows host (sharing violations
# on replace) on any platform without patching stdlib globals.
_WINDOWS = sys.platform == "win32"
_os_replace = os.replace
_sleep = time.sleep

# ERROR_ACCESS_DENIED / ERROR_SHARING_VIOLATION /
# ERROR_LOCK_VIOLATION: the transient holds a replace can hit.
_TRANSIENT_WINERRORS = frozenset({5, 32, 33})
_REPLACE_TIMEOUT_S = 2.0

_STRIPES = tuple(threading.Lock() for _ in range(64))


def _canonical_key(path) -> str:
    """Identity key for one state file across path aliases.

    abspath alone keyed the in-process registries by
    spelling: the same profile reached through a symlinked
    directory (or a Windows junction / 8.3 name) got a
    second registry slot for the same sidecar inode, so a
    nested acquisition through the alias missed the
    reentrancy check, flocked against its own process's
    open file description, and timed out claiming another
    process held the lock (prod9-a). realpath resolves the
    alias to the one file both spellings name."""
    return os.path.normcase(os.path.realpath(str(path)))


def _stripe_for(path: Path) -> threading.Lock:
    return _STRIPES[hash(_canonical_key(path)) % len(_STRIPES)]


def _is_sharing_violation(exc: BaseException) -> bool:
    """Windows sharing/lock violation (winerror 32/33), the
    held-by-another-process signal at open/replace seams."""
    return isinstance(exc, OSError) and \
        getattr(exc, "winerror", None) in (32, 33)


def _is_transient(exc: OSError) -> bool:
    winerror = getattr(exc, "winerror", None)
    if winerror is not None:
        return winerror in _TRANSIENT_WINERRORS
    # No winerror: only a Windows host produces the transient
    # form without one (older runtimes); on POSIX a permission
    # error is real and must surface immediately.
    return _WINDOWS and exc.errno in (errno.EACCES, errno.EBUSY,
                                      errno.EPERM)


def replace_atomic(src: Union[str, Path],
                   dst: Union[str, Path], *,
                   timeout_s: Optional[float] = None) -> Path:
    """os.replace that survives Windows sharing violations.

    Serialised per destination in-process; transient external
    holds retried with backoff until ``timeout_s``. Works for
    files and for directories replacing an empty/absent target.
    """
    src, dst = Path(src), Path(dst)
    with _stripe_for(dst):
        # Bounded (poll14): a non-finite timeout cannot retry
        # forever, and the backoff sleep never overshoots the
        # deadline it is supposed to respect.
        from friday.polling import bounded_seconds
        # A sharing-violation retry is a seconds-scale grace,
        # never an hour: inf/huge clamps to the same ceiling.
        timeout_s = bounded_seconds(
            _REPLACE_TIMEOUT_S if timeout_s is None else timeout_s,
            default=_REPLACE_TIMEOUT_S, maximum=30.0)
        deadline = time.monotonic() + timeout_s
        delay = 0.005
        while True:
            try:
                _os_replace(src, dst)
                return dst
            except OSError as exc:
                remaining = deadline - time.monotonic()
                if not _is_transient(exc) or remaining <= 0:
                    raise
                _sleep(min(delay + random.uniform(0, delay),
                           remaining))
                delay = min(delay * 2, 0.1)


def _fsync_dir(parent: Path) -> None:
    """Best-effort directory fsync so the rename itself is
    durable; unsupported on Windows, where it is skipped."""
    if _WINDOWS:
        return
    try:
        fd = os.open(str(parent), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def write_text_atomic(path: Union[str, Path], text: str, *,
                      mode: Optional[int] = None) -> Path:
    if mode is not None and (isinstance(mode, bool)
                             or not isinstance(mode, int)
                             or not 0 <= mode <= 0o777):
        raise ValueError(f"mode is not a permission mode: {mode!r}")
    if not isinstance(text, str):
        raise TypeError(
            f"text is {type(text).__name__}, not str")
    path = Path(path)
    # Bound the temp prefix: copying the full target name made
    # legal long filenames (and multibyte names under the byte
    # limit) fail with ENAMETOOLONG once mkstemp's random part
    # and suffix were appended.  A short recognisable head is
    # enough to identify stray temps.
    head = path.name.encode("utf-8", "surrogatepass")[:32]
    prefix = head.decode("utf-8", "ignore") + "."
    try:
        fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                                   prefix=prefix,
                                   suffix=".tmp")
    except (FileNotFoundError, NotADirectoryError):
        # Parent missing (first save): create it and retry
        # once.  The common case -- parent already exists --
        # skips the mkdir/stat round-trip on every save
        # (deep-gaps2-d); a parent that is a file still
        # raises from mkdir, as it did when mkdir ran first.
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                                   prefix=prefix,
                                   suffix=".tmp")
    try:
        # newline="" so the stored bytes are exactly the
        # given text on Windows too (no \n -> \r\n rewrite).
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
            fh.flush()
            # Durable before the rename: a crash must not leave
            # the new name pointing at unwritten pages.
            os.fsync(fh.fileno())
        if mode is not None:
            # A requested mode (e.g. 0o600 for credential index)
            # that cannot be applied must not ship wider
            # permissions claiming success; outer handler
            # removes the temp and the old file stands.
            os.chmod(tmp, mode)
        replace_atomic(tmp, path)
        _fsync_dir(path.parent)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


# -- inter-process state lock -------------------------------------------
# Atomic replace makes each write whole, but a read-merge-write
# cycle (memory store refresh+append+save, inbox merge-on-persist,
# profile merge+save) is only serialised in-process by the locks
# above. Two JARVIS processes on one profile (owner + degraded
# second instance, reload overlap) each merged from the same disk
# snapshot and the later whole-file write silently erased the
# other's rows / resurrected a decided approval (prod6-a,
# reproduced cross-process). This lock serialises the whole
# cycle across processes via flock/msvcrt on a sidecar file.
# The sidecar is never unlinked: unlinking a lock file another
# process holds (or is about to open) splits arbitration across
# two inodes, which is exactly the race it exists to prevent.
_IPC_LOCKS_GUARD = threading.Lock()
_IPC_LOCKS: dict = {}  # key -> [thread_id, count, fd]
# Open sidecar fds kept between acquisitions (run49-fix-c):
# every panel command takes this lock for the pending
# clarify save, and the old enter paid is_symlink + mkdir
# + open + fstat + stat + close (six-plus syscalls, worse
# on Windows) to re-open a sidecar that by contract is
# never unlinked.  A cached fd is revalidated with one
# lstat per acquisition (symlink refusal and
# replaced-inode detection preserved); threads serialise
# on the registry above because flock on a shared open
# file description would otherwise let a second thread
# straight through.  Bounded; evicted fds are closed.
#
# POSIX only (run50-fix-b2): a plain Windows open denies
# delete sharing, so a cached fd kept the sidecar
# undeletable between acquisitions -- TemporaryDirectory
# teardown, profile-dir cleanup and sidecar replacement
# all failed WinError 32/PermissionError while the lock
# was not even held (memory .json.lock x7, replaced /
# symlinked sidecar, second-instance profile cleanup).
# FILE_SHARE_DELETE does not fix it either: the unlinked
# name stays delete-pending and recreating it fails until
# the cached handle closes (Python 3.12 os.unlink has no
# POSIX delete semantics).  On Windows the fd therefore
# closes on exit, exactly as before the cache; the
# open/close cost is the price of a deletable sidecar.
_IPC_FDS: dict = {}  # key -> (pid, fd)
_IPC_FDS_MAX = 64


def _ipc_lock_path(path: Path) -> Path:
    return path.with_name(path.name + ".lock")


def _ipc_try_lock(fd: int) -> bool:
    """One non-blocking lock attempt; False when held elsewhere.

    The locking primitive follows the real platform, not
    the _WINDOWS seam: tests simulate Windows cache policy
    on POSIX, where msvcrt does not exist and flock is
    still the correct arbiter."""
    if os.name == "nt":
        import msvcrt
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError as exc:
            if getattr(exc, "winerror", None) in (32, 33) or \
                    exc.errno in (errno.EACCES, errno.EPERM,
                                  errno.EBUSY, errno.EAGAIN,
                                  errno.EDEADLK):
                return False
            raise
    import fcntl
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError as exc:
        if getattr(exc, "winerror", None) in (32, 33) or \
                exc.errno in (errno.EACCES, errno.EPERM,
                              errno.EBUSY, errno.EAGAIN,
                              errno.EWOULDBLOCK):
            return False
        raise


def _ipc_unlock(fd: int) -> None:
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass  # close releases it either way


def _ipc_cached_fd(key, lock_path):
    """Validated cached sidecar fd, or None to open fresh.

    Raises OSError on a symlinked sidecar, exactly as the
    uncached path always has."""
    import stat as _stat
    if _WINDOWS:
        # No cache on Windows (see _IPC_FDS): drop any fd
        # cached before the policy flipped so it cannot
        # keep the sidecar undeletable.
        with _IPC_LOCKS_GUARD:
            entry = _IPC_FDS.pop(key, None)
        if entry is not None:
            try:
                os.close(entry[1])
            except OSError:
                pass
        return None
    with _IPC_LOCKS_GUARD:
        entry = _IPC_FDS.get(key)
    if entry is None:
        return None
    pid, fd = entry
    stale = pid != os.getpid()
    if not stale:
        try:
            theirs = os.lstat(str(lock_path))
        except OSError:
            stale = True
        else:
            if _stat.S_ISLNK(theirs.st_mode):
                with _IPC_LOCKS_GUARD:
                    _IPC_FDS.pop(key, None)
                os.close(fd)
                raise OSError(
                    f"{lock_path} is a symlink; refusing "
                    "to lock through it")
            try:
                mine = os.fstat(fd)
                stale = (mine.st_dev, mine.st_ino) != \
                    (theirs.st_dev, theirs.st_ino)
            except OSError:
                stale = True
    if stale:
        with _IPC_LOCKS_GUARD:
            if _IPC_FDS.get(key) == entry:
                del _IPC_FDS[key]
        try:
            os.close(fd)
        except OSError:
            pass
        return None
    return fd


def _ipc_cache_fd(key, fd) -> bool:
    """Keep ``fd`` for the next acquisition; False when
    the cache is full of held locks and the caller must
    close it on exit as before.  Always False on Windows:
    a cached fd there blocks sidecar deletion between
    acquisitions (WinError 32 at teardown/replacement)."""
    if _WINDOWS:
        return False
    with _IPC_LOCKS_GUARD:
        if key in _IPC_FDS:
            _IPC_FDS[key] = (os.getpid(), fd)
            return True
        while len(_IPC_FDS) >= _IPC_FDS_MAX:
            evict = next(
                (k for k in _IPC_FDS if k not in _IPC_LOCKS),
                None)
            if evict is None:
                return False
            _pid, evict_fd = _IPC_FDS.pop(evict)
            try:
                os.close(evict_fd)
            except OSError:
                pass
        _IPC_FDS[key] = (os.getpid(), fd)
        return True


def close_cached_locks(prefix=None) -> int:
    """Close idle cached sidecar fds; return how many.

    A cached fd is only an optimisation: closing one
    whose lock is not currently claimed can never split
    arbitration, the next acquisition simply reopens the
    sidecar.  Owners shutting down (panel close, profile
    teardown, restart/upgrade) call this so no sidecar
    handle outlives them -- on Windows such a handle is
    exactly what blocks deleting/replacing the profile
    tree, and even on POSIX a leaked fd per state file
    is a lifetime bug.  ``prefix`` optionally scopes the
    release to state files under one directory; claimed
    (held or being acquired) locks are never touched,
    because their fd is in use by the claiming thread.
    """
    scope = None
    if prefix is not None:
        scope = _canonical_key(prefix)
        if not scope.endswith(os.sep):
            scope += os.sep
    with _IPC_LOCKS_GUARD:
        keys = [k for k in _IPC_FDS
                if k not in _IPC_LOCKS
                and (scope is None or k.startswith(scope)
                     or k == scope.rstrip(os.sep))]
        entries = [_IPC_FDS.pop(k) for k in keys]
    closed = 0
    for _pid, fd in entries:
        try:
            os.close(fd)
            closed += 1
        except OSError:
            pass
    return closed


class interprocess_lock:
    """Bounded cross-process lock for one state file's
    read-merge-write cycle. Reentrant for the holding thread
    (a matcher/callback storing back into the same file must
    not self-deadlock); other threads/processes wait up to
    ``timeout_s`` and then fail honestly with TimeoutError
    instead of writing from a stale snapshot."""

    def __init__(self, path: Union[str, Path], *,
                 timeout_s: float = 30.0) -> None:
        self._path = Path(path)
        from friday.polling import bounded_seconds
        self._timeout = bounded_seconds(
            timeout_s, default=30.0, maximum=120.0)
        self._key = _canonical_key(self._path)
        self._fd: Optional[int] = None
        self._nested = False
        self._cached = False

    def __enter__(self) -> "interprocess_lock":
        ident = threading.get_ident()
        deadline = time.monotonic() + self._timeout
        delay = 0.005
        # Claim the in-process slot first: with a cached
        # shared fd, flock alone cannot serialise threads
        # of this process (same open file description).
        while True:
            with _IPC_LOCKS_GUARD:
                held = _IPC_LOCKS.get(self._key)
                if held is not None and held[0] == ident:
                    held[1] += 1
                    self._nested = True
                    return self
                if held is None:
                    _IPC_LOCKS[self._key] = [ident, 1, None]
                    break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(
                    f"state lock for {self._path.name} held "
                    f"by another process for over "
                    f"{self._timeout:.0f}s; refusing to write "
                    "from a stale snapshot")
            _sleep(min(delay + random.uniform(0, delay),
                       remaining))
            delay = min(delay * 2, 0.05)
        try:
            fd = self._acquire_fd(deadline)
        except BaseException:
            with _IPC_LOCKS_GUARD:
                held = _IPC_LOCKS.get(self._key)
                if held is not None and held[0] == ident:
                    del _IPC_LOCKS[self._key]
            raise
        self._fd = fd
        with _IPC_LOCKS_GUARD:
            held = _IPC_LOCKS.get(self._key)
            if held is not None and held[0] == ident:
                held[2] = fd
        return self

    def _acquire_fd(self, deadline) -> int:
        lock_path = _ipc_lock_path(self._path)
        fd = _ipc_cached_fd(self._key, lock_path)
        self._cached = fd is not None
        delay = 0.005
        while True:
            if fd is None:
                try:
                    if lock_path.is_symlink():
                        raise OSError(
                            f"{lock_path} is a symlink; "
                            "refusing to lock through it")
                    lock_path.parent.mkdir(
                        parents=True, exist_ok=True)
                    flags = os.O_RDWR | os.O_CREAT
                    if hasattr(os, "O_NOFOLLOW"):
                        flags |= os.O_NOFOLLOW
                    fd = os.open(str(lock_path), flags, 0o600)
                except OSError as exc:
                    # Windows: opening a sidecar another
                    # process holds without share-write (or a
                    # delete-pending name) raises sharing
                    # violation instead of reaching the lock
                    # attempt. That is contention, not a
                    # crash: wait within the same deadline,
                    # then the honest TimeoutError.
                    if not _is_sharing_violation(exc):
                        raise
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError(
                            f"state lock for "
                            f"{self._path.name} held by "
                            f"another process for over "
                            f"{self._timeout:.0f}s; refusing "
                            "to write from a stale snapshot"
                        ) from exc
                    _sleep(min(
                        delay + random.uniform(0, delay),
                        remaining))
                    delay = min(delay * 2, 0.05)
                    continue
                try:
                    if os.fstat(fd).st_size == 0:
                        # Windows byte-range locking wants
                        # a real byte at offset 0. Best
                        # effort: a racing holder may
                        # refuse the write, in which case
                        # the byte already exists.
                        try:
                            os.write(fd, b"\0")
                        except OSError:
                            pass
                        os.lseek(fd, 0, os.SEEK_SET)
                except BaseException:
                    os.close(fd)
                    raise
                self._cached = _ipc_cache_fd(self._key, fd)
            try:
                locked = _ipc_try_lock(fd)
            except BaseException:
                if not self._cached:
                    os.close(fd)
                raise
            if locked:
                # Replaced between open and lock: our lock
                # guards an orphan inode and proves
                # nothing. Retry against the live file.
                try:
                    mine = os.fstat(fd)
                    theirs = os.lstat(str(lock_path))
                    import stat as _stat
                    linked = not _stat.S_ISLNK(
                        theirs.st_mode) and \
                        (mine.st_dev, mine.st_ino) == \
                        (theirs.st_dev, theirs.st_ino)
                except OSError:
                    linked = False
                if linked:
                    return fd
                _ipc_unlock(fd)
                with _IPC_LOCKS_GUARD:
                    entry = _IPC_FDS.get(self._key)
                    if entry is not None and entry[1] == fd:
                        del _IPC_FDS[self._key]
                os.close(fd)
                fd = None
                self._cached = False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if not self._cached and fd is not None:
                    os.close(fd)
                raise TimeoutError(
                    f"state lock for {self._path.name} held "
                    f"by another process for over "
                    f"{self._timeout:.0f}s; refusing to write "
                    "from a stale snapshot")
            _sleep(min(delay + random.uniform(0, delay),
                       remaining))
            delay = min(delay * 2, 0.05)
            if fd is not None:
                # Still the live sidecar while we waited?
                # A replaced file means retrying on this
                # fd would lock an orphan.
                fd = _ipc_cached_fd(self._key, lock_path) \
                    if self._cached else fd
                if fd is None:
                    self._cached = False

    def __exit__(self, *exc) -> bool:
        if self._nested:
            with _IPC_LOCKS_GUARD:
                held = _IPC_LOCKS.get(self._key)
                if held is not None and held[1] > 1:
                    held[1] -= 1
            return False
        fd, self._fd = self._fd, None
        with _IPC_LOCKS_GUARD:
            held = _IPC_LOCKS.get(self._key)
            if held is not None and held[2] == fd:
                del _IPC_LOCKS[self._key]
        if fd is not None:
            _ipc_unlock(fd)
            if not self._cached:
                os.close(fd)
        return False


# -- hash-chain head anchor ------------------------------------------
# A hash chain alone cannot detect truncation: any valid
# prefix verifies, and the next append forks silently from
# the truncated head (crash-truncated tail, stale-backup
# restore, partial copy). The anchor sidecar records the
# committed (count, head) after each append, under the same
# interprocess lock as the append. It is written AFTER the
# append fsync, so a crash can leave it one entry behind --
# readers accept an anchor that names a prefix of the chain
# -- but never ahead of or beside the chain: an anchor the
# chain does not contain at its recorded count is
# truncation/fork evidence and fails closed. Deleting both
# files together is outside this threat model (no external
# trust root); the anchor catches the realistic partial
# loss/restore shapes.
def chain_anchor_path(path) -> Path:
    path = Path(path)
    return path.with_name(path.name + ".head.json")


def read_chain_anchor(path):
    """(count, head) tuple, None when no anchor exists yet
    (legacy chain), or False when an anchor exists but is
    unreadable/corrupt/linked -- never read as "no anchor",
    which would silently re-bless a truncated chain."""
    anchor = chain_anchor_path(path)
    if anchor.is_symlink():
        return False
    try:
        raw = anchor.read_bytes()
    except FileNotFoundError:
        return None
    except OSError:
        return False
    if len(raw) > 4096:
        return False
    try:
        import json
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return False
    if not isinstance(data, dict):
        return False
    count, head = data.get("count"), data.get("head")
    if isinstance(count, bool) or not isinstance(count, int) \
            or count < 0 or not isinstance(head, str) \
            or not head or len(head) > 128:
        return False
    return count, head


def write_chain_anchor(path, count: int, head: str) -> None:
    import json
    write_text_atomic(
        chain_anchor_path(path),
        json.dumps({"count": int(count), "head": str(head)}),
        mode=0o600)
