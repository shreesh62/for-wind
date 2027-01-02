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
import logging
import os
import random
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Optional, Union

logger = logging.getLogger(__name__)

# Seams so tests can simulate a Windows host (sharing violations
# on replace) on any platform without patching stdlib globals.
_WINDOWS = sys.platform == "win32"
_os_replace = os.replace
_os_rename = os.rename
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


def _windows_change_time_ns(path):
    """NTFS ChangeTime in ns, or None when unavailable.

    Python's st_ctime on Windows is the creation time, so a
    same-size in-place rewrite with the mtime restored left
    every stat field identical and sig-gated stores kept
    the stale snapshot (run54). The NT basic-information
    ChangeTime moves on any write or timestamp restore,
    exactly like POSIX ctime; Win32 has no wrapper for it,
    so query ntdll directly. Any failure returns None and
    the caller falls back to a content digest."""
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        ntdll = ctypes.WinDLL("ntdll", use_last_error=True)

        class _Basic(ctypes.Structure):
            _fields_ = [("creation", ctypes.c_int64),
                        ("access", ctypes.c_int64),
                        ("write", ctypes.c_int64),
                        ("change", ctypes.c_int64),
                        ("attributes", wintypes.DWORD)]

        class _IoStatus(ctypes.Structure):
            _fields_ = [("status", ctypes.c_void_p),
                        ("information", ctypes.c_size_t)]

        kernel32.CreateFileW.restype = wintypes.HANDLE
        kernel32.CreateFileW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
            ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
            wintypes.HANDLE]
        handle = kernel32.CreateFileW(
            str(path), 0x0080,  # FILE_READ_ATTRIBUTES
            0x0007,  # share read/write/delete
            None, 3,  # OPEN_EXISTING
            0x02000000,  # FILE_FLAG_BACKUP_SEMANTICS
            None)
        if not handle or handle == wintypes.HANDLE(-1).value:
            return None
        try:
            basic = _Basic()
            io_status = _IoStatus()
            status = ntdll.NtQueryInformationFile(
                handle, ctypes.byref(io_status),
                ctypes.byref(basic), ctypes.sizeof(basic),
                4)  # FileBasicInformation
            if status != 0 or not basic.change:
                return None
            # FILETIME is 100ns ticks since 1601.
            return basic.change * 100
        finally:
            kernel32.CloseHandle(handle)
    except (OSError, AttributeError, TypeError, ValueError):
        return None  # digest fallback in the caller


class _FileSignature(tuple):
    """Signature tuple; equality is content identity.

    Index 4 (POSIX ctime / NT ChangeTime) moves on
    metadata-only events -- a relatime atime update from
    an ordinary read, a chmod -- while content is
    unchanged, so including it made unchanged files
    compare different and every sig-gated store reload
    spuriously (suite51). When both signatures carry a
    content digest, the digest decides and index 4 is
    ignored for equality/hash; it stays in the tuple so
    quarantine ``since`` derivation keeps a plausible
    timestamp. Without a digest (over the bound or
    unreadable) the full tuple compares, change field
    included, so a mtime-restored rewrite still moves
    the signature there."""
    __slots__ = ()

    def __eq__(self, other):
        if not isinstance(other, tuple) or len(other) != 6:
            return NotImplemented
        if self[5] is not None and other[5] is not None:
            return (self[:4] == other[:4]
                    and self[5] == other[5])
        return tuple(self) == tuple(other)

    def __hash__(self):
        if self[5] is not None:
            return hash((self[:4], self[5]))
        return tuple.__hash__(self)


def _bounded_digest(path, st):
    """blake2b-16 of a regular file up to 8 MiB, or None.

    O_NOATIME where available so our own read cannot move
    atime/ctime and manufacture the change we are
    measuring; EPERM (not owner) falls back to a plain
    open. Identity is re-checked after opening so a file
    swapped mid-read yields no digest rather than a
    digest of a different file under this stat."""
    import hashlib
    import stat as _stat
    if not _stat.S_ISREG(st.st_mode) or st.st_size > 8388608:
        return None
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
    fd = None
    for extra in (getattr(os, "O_NOATIME", 0), 0):
        try:
            fd = os.open(path, flags | extra)
            break
        except PermissionError:
            continue
        except (OSError, ValueError):
            return None
    if fd is None:
        return None
    try:
        fst = os.fstat(fd)
        if (fst.st_dev, fst.st_ino, fst.st_size,
                fst.st_mtime_ns) != (st.st_dev, st.st_ino,
                                     st.st_size,
                                     st.st_mtime_ns):
            return None
        h = hashlib.blake2b(digest_size=16)
        remaining = st.st_size
        while remaining > 0:
            chunk = os.read(fd, min(262144, remaining))
            if not chunk:
                return None
            h.update(chunk)
            remaining -= len(chunk)
        if os.read(fd, 1):
            return None  # grew during read
        return h.digest()
    except OSError:
        return None
    finally:
        os.close(fd)


def file_signature(path):
    """Change signature for one state file, or None absent.

    (ino, mtime_ns, size) alone missed a same-size in-place
    rewrite with the mtime restored (backup restore /
    utime): every sig-gated store kept its stale snapshot
    and the next whole-file save erased the rewrite
    (prod10-a). A bounded content digest (<=8 MiB, every
    platform) sees that rewrite directly: on Windows the
    NT ChangeTime ticks at coarse granularity so a
    rewrite inside one tick compared equal (run57), and
    on POSIX ctime also moves for metadata-only events
    (relatime reads) so it cannot be the equality field
    either (suite51). Index 4 keeps ctime / NT ChangeTime
    for quarantine timing; equality ignores it when a
    digest is present (see _FileSignature). Over the
    bound or unreadable, digest is None and the change
    field carries equality -- a relatime false refresh
    there is harmless, stale data is not. dev separates
    same-inode files on different volumes."""
    if path is None:
        return None
    try:
        st = Path(path).stat()
    except (OSError, ValueError):
        return None
    change_ns = st.st_ctime_ns
    if _WINDOWS:
        change_ns = _windows_change_time_ns(path)
    digest = _bounded_digest(path, st)
    return _FileSignature((st.st_dev, st.st_ino, st.st_size,
                           st.st_mtime_ns, change_ns, digest))

def quarantine_copy(path, max_bytes: int = 16777216):
    """Preserve a corrupt state file beside itself before
    a save may replace it; return the copy path or None.

    None means the original could not be preserved
    (linked, oversized, unreadable): the caller must not
    overwrite the only copy. Unique name, owner-only."""
    path = Path(path)
    try:
        # Wrong-type original (folder/FIFO/broken or
        # folder-pointing link, prod20-a): there are no
        # bytes to copy, and returning None wedged every
        # quarantine_copy caller (breaker/vault/cache/
        # cleanup/memory stores) refusing to persist
        # forever standalone. Moving the blocker aside
        # preserves it exactly; a link to a regular file
        # keeps the linked refusal below.
        dest = recover_wrong_type_state_file(path)
        if dest is not None:
            return dest
        if is_link_like(path) or not path.is_file() \
                or path.stat().st_nlink > 1:
            return None
        from friday.bounded_io import read_bytes_capped
        data = read_bytes_capped(path, max_bytes)
        import uuid as _uuid
        dest = path.with_name(
            f"{path.name}.corrupt-{int(time.time())}-"
            f"{_uuid.uuid4().hex[:8]}")
        # Exact bytes (prod11-a): the corrupt shapes this
        # preserves are often not UTF-8 at all (torn write,
        # binary overwrite, wrong-encoding restore), and
        # decode(surrogateescape) -> write_text_atomic
        # re-encodes strict UTF-8, so every non-UTF-8
        # original failed quarantine and wedged the store
        # refusing to overwrite it forever.
        write_bytes_atomic(dest, data, mode=0o600)
        return dest
    except (OSError, ValueError):
        # Preservation failed; caller refuses overwrite.
        return None


def _stripe_for(path: Path) -> threading.Lock:
    return _STRIPES[hash(_canonical_key(path)) % len(_STRIPES)]


def _is_sharing_violation(exc: BaseException) -> bool:
    """Windows sharing/lock violation (winerror 32/33), the
    held-by-another-process signal at open/replace seams."""
    return isinstance(exc, OSError) and \
        getattr(exc, "winerror", None) in (32, 33)


class _RetrySleep:
    """Backoff sleeps bounded by deadline AND total request.

    Capping each sleep to the monotonic remaining time is
    not enough on Windows (run53): a coarse monotonic tick
    or an early-waking sleep leaves ``remaining`` larger
    than the time actually waited, so the next request
    re-spends it and the summed requested sleep overshoots
    the timeout the caller granted. Track the cumulative
    requested budget too: total requested sleep never
    exceeds the timeout, and no single sleep crosses the
    deadline. ``wait`` returns False when either bound is
    spent; the caller then raises its honest error."""

    def __init__(self, deadline: float, total: float) -> None:
        self._deadline = deadline
        self._budget = max(0.0, total)

    def wait(self, delay: float) -> bool:
        remaining = self._deadline - time.monotonic()
        if remaining <= 0 or self._budget <= 0:
            return False
        amount = min(delay + random.uniform(0, delay),
                     remaining, self._budget)
        if amount <= 0:
            return False
        self._budget -= amount
        _sleep(amount)
        return True


def _is_transient(exc: OSError) -> bool:
    winerror = getattr(exc, "winerror", None)
    if winerror is not None:
        return winerror in _TRANSIENT_WINERRORS
    # No winerror: only a Windows host produces the transient
    # form without one (older runtimes); on POSIX a permission
    # error is real and must surface immediately.
    return _WINDOWS and exc.errno in (errno.EACCES, errno.EBUSY,
                                      errno.EPERM)


def _move_with_transient_retry(
        src: Union[str, Path], dst: Union[str, Path], mover, *,
        timeout_s: Optional[float] = None) -> Path:
    """One ``mover(src, dst)`` that survives Windows sharing
    violations: serialised per destination in-process, a
    transient external hold retried with bounded backoff.
    Shared by replace_atomic (clobbering mover, atomic
    writers) and rename_atomic (no-clobber mover, fresh
    destination); a non-transient error -- FileExists from
    the no-clobber mover included -- raises at once for the
    caller to judge."""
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
        retry_sleep = _RetrySleep(deadline, timeout_s)
        while True:
            try:
                mover(src, dst)
                return dst
            except OSError as exc:
                if not _is_transient(exc) or \
                        not retry_sleep.wait(delay):
                    raise
                delay = min(delay * 2, 0.1)


def replace_atomic(src: Union[str, Path],
                   dst: Union[str, Path], *,
                   timeout_s: Optional[float] = None) -> Path:
    """os.replace that survives Windows sharing violations.

    Serialised per destination in-process; transient external
    holds retried with backoff until ``timeout_s``. Works for
    files and for directories replacing an empty/absent target.
    Unchanged for the atomic writers, whose whole point is
    clobbering the previous state file; quarantine_move,
    whose destination is freshly generated and must never
    clobber, renames instead (see there).
    """
    return _move_with_transient_retry(
        src, dst, _os_replace, timeout_s=timeout_s)


def rename_atomic(src: Union[str, Path],
                  dst: Union[str, Path], *,
                  timeout_s: Optional[float] = None) -> Path:
    """No-clobber rename that survives Windows sharing
    violations: the quarantine mover (run66), named beside
    replace_atomic so the two failure lanes stay distinct
    (suite60). replace_atomic clobbers for the atomic
    writers; a quarantine destination is freshly generated
    and whatever stands at a collision name is somebody
    else's preserved state, so an existing destination --
    broken link included (lexists, not exists) -- raises
    FileExistsError for the caller to regenerate around,
    never to move onto. On Windows os.rename itself also
    refuses an existing destination and moves link-like
    entries (broken symlink, directory symlink, junction)
    that MoveFileEx/REPLACE_EXISTING refuses even onto an
    absent name. A genuine failure raises with the source
    still standing where it was: callers keep their
    quarantine-failed refusal (original preserved, no
    overwrite) for exactly that case, while a later save
    failure after a successful quarantine is a different
    lane -- the corrupt bytes stand preserved at the
    quarantine name, not lost."""
    if os.path.lexists(dst):
        raise FileExistsError(
            f"rename destination already exists: {dst}")
    return _move_with_transient_retry(
        src, dst, _os_rename, timeout_s=timeout_s)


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
    if not isinstance(text, str):
        raise TypeError(
            f"text is {type(text).__name__}, not str")
    return _write_atomic(path, text.encode("utf-8"), mode)


def write_bytes_atomic(path: Union[str, Path], data: bytes, *,
                       mode: Optional[int] = None) -> Path:
    """write_text_atomic for exact bytes (quarantine copies
    of corrupt state, which need not be UTF-8)."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError(
            f"data is {type(data).__name__}, not bytes")
    return _write_atomic(path, bytes(data), mode)


def _write_atomic(path: Union[str, Path], data: bytes,
                  mode: Optional[int]) -> Path:
    if mode is not None and (isinstance(mode, bool)
                             or not isinstance(mode, int)
                             or not 0 <= mode <= 0o777):
        raise ValueError(f"mode is not a permission mode: {mode!r}")
    path = Path(path)
    # A linked destination diverges silently under atomic
    # replace (prod10-a): replacing a symlink destroys the
    # link and leaves its target stale, replacing one
    # hardlink name leaves the other name holding the old
    # state a second instance then resurrects. State-file
    # writers refuse links everywhere else in this codebase;
    # the atomic writer is the last seam, so it refuses too
    # instead of reporting a save the alias never sees.
    def _refuse_linked() -> None:
        try:
            st = path.lstat()
        except OSError:
            return  # absent: first save creates it
        import stat as _stat
        if is_link_like(path, st):
            raise OSError(
                f"{path.name} is a symlink; refusing to "
                "replace the link instead of its target")
        if _stat.S_ISREG(st.st_mode) and st.st_nlink > 1:
            raise OSError(
                f"{path.name} is hardlinked; refusing to "
                "diverge its other names")
    _refuse_linked()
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
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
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
        _refuse_linked()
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
_IPC_LOCKS: dict = {}  # key -> [thread_id, count, fd, cached]
# Progress generations for in-process waiters (suite57):
# key -> [generation, waiter_count]. A waiter's timeout
# bounds one wedged hold, not a queue that keeps
# completing: 240 serialised profile saves under shard
# load queued a waiter past 30s while every holder
# finished and released, and the waiter failed with a
# stale-snapshot TimeoutError despite never having read
# a snapshot. Each final release bumps the generation;
# a waiter that sees it move re-arms its deadline. A
# holder that never releases moves nothing, so deadlock
# still times out exactly as before. Entries exist only
# while waiters are registered (or until the next final
# release after the last waiter claims), so the map
# cannot grow with every path ever locked.
_IPC_PROGRESS: dict = {}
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
_IPC_PID = os.getpid()


def _reset_ipc_after_fork() -> None:
    """Forget inherited lock state in a forked child.

    The registry keys reentrancy by thread ident, which a
    forked child shares with its parent: the child read
    the parent's held entry as its own nested hold and
    entered the critical section with no flock at all,
    merging/writing concurrently with the parent
    (prod11-a). Inherited fds are forgotten, never
    closed here: flock rides the shared open file
    description, so closing the child's duplicate would
    release the parent's lock. The child opens its own
    sidecar fd and arbitrates honestly."""
    global _IPC_LOCKS_GUARD, _IPC_PID
    _IPC_LOCKS.clear()
    _IPC_PROGRESS.clear()
    _IPC_FDS.clear()
    _IPC_LOCKS_GUARD = threading.Lock()
    _IPC_PID = os.getpid()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_ipc_after_fork)


def _ipc_note_progress_locked(key) -> None:
    """Record one completed hold; caller holds the guard
    and has just removed the registry entry. Waiters see
    the generation move and re-arm their deadline."""
    entry = _IPC_PROGRESS.get(key)
    if entry is None:
        return
    entry[0] += 1
    if entry[1] <= 0:
        del _IPC_PROGRESS[key]


def _ipc_lock_path(path: Path) -> Path:
    # Sidecar beside the RESOLVED state file (prod10-a):
    # a symlinked state file (link.json -> real/state.json)
    # keyed the registry canonically but flocked
    # link.json.lock, a different inode from
    # state.json.lock, so two processes each held "the"
    # lock and merged from the same stale snapshot.
    # realpath also folds relative/absolute and symlinked-
    # directory spellings onto the one sidecar.
    resolved = Path(os.path.realpath(str(path)))
    return resolved.with_name(resolved.name + ".lock")


# Reparse tags that do not redirect (cloud placeholder,
# dedup, WOF/WCI): the named object itself, as in
# packaging/first_run.  Any other reparse leaf is a
# link-like redirect setup must not lock through.
_NONLINK_REPARSE_TAGS = frozenset({
    0x9000001A, 0x9000101A, 0x9000201A, 0x9000301A,
    0x9000401A, 0x9000501A, 0x9000601A, 0x9000701A,
    0x9000801A, 0x9000901A, 0x9000A01A, 0x9000B01A,
    0x9000C01A, 0x9000D01A, 0x9000E01A, 0x9000F01A,
    0x80000013, 0x80000017, 0x80000018,
})


def is_link_like(path, result=None) -> bool:
    """True for a symlink or a redirect reparse point.

    Windows junctions and other redirect reparse leaves
    are not symlinks to ``Path.is_symlink()`` (a junction
    lstats as a directory), so every "refuse to follow /
    append through / trust a link" check that keyed on
    is_symlink alone silently followed the junction
    (run64 audit symlink/directory class).  Non-redirect
    reparse tags (cloud placeholder, dedup, WOF/WCI) name
    the object itself and are not links.  Absent or
    unstatable paths are not link-like: presence/type
    checks judge those separately."""
    import stat as _stat
    if result is None:
        try:
            result = os.lstat(str(path))
        except OSError:
            return False
    if _stat.S_ISLNK(getattr(result, "st_mode", 0)):
        return True
    attrs = getattr(result, "st_file_attributes", 0) or 0
    return bool(attrs & 0x400) and (
        getattr(result, "st_reparse_tag", 0) or 0) not in \
        _NONLINK_REPARSE_TAGS


def is_hardlinked_file(path) -> bool:
    """True for a regular file with another name.

    The invisible alias form (prod29-a): stores that
    refuse symlinks must refuse hardlinks too, or a
    foreign file's contents import as their own.
    Absent/unstatable is False; presence/type checks
    judge those separately.
    """
    import stat as _stat
    try:
        st = Path(path).lstat()
    except OSError:
        return False
    return _stat.S_ISREG(st.st_mode) and st.st_nlink > 1


def _ipc_leaf_refusal(lock_path, result=None):
    """Refusal reason for a pre-planted lock leaf, or None.

    The sidecar is opened RDWR and a lock byte written:
    a hardlinked leaf writes that byte into the victim
    file and locks its inode, a junction/reparse leaf
    redirects the open, and a folder/FIFO/device leaf
    is not a lock at all (prod10-d; first-run refused
    its own leaf in prod9-d, the generic store lock
    still opened through all three, the FIFO/dir forms
    as raw errnos).  A regular single-link file is the
    settled state and proceeds.  Absence proceeds: the
    open creates it."""
    import stat as _stat
    if result is None:
        try:
            result = os.lstat(str(lock_path))
        except FileNotFoundError:
            return None
        except OSError:
            return ("its identity could not be established")
    if _stat.S_ISLNK(getattr(result, "st_mode", 0)):
        return "a symlink"
    attrs = getattr(result, "st_file_attributes", 0) or 0
    if attrs & 0x400 and (getattr(
            result, "st_reparse_tag", 0) or 0) not in \
            _NONLINK_REPARSE_TAGS:
        return "a junction/reparse point"
    if not _stat.S_ISREG(getattr(result, "st_mode", 0)):
        return "not a regular file"
    if (getattr(result, "st_nlink", 1) or 1) > 1:
        return "hardlinked to another file"
    return None


def _ipc_refuse_leaf(lock_path, result=None) -> None:
    reason = _ipc_leaf_refusal(lock_path, result)
    if reason is not None:
        raise OSError(
            f"{lock_path} is {reason}; refusing to lock "
            "through it -- remove it, then try again")


def _ipc_leaf_recoverable(lock_path) -> bool:
    """Wrong-type lock leaf a recovery may move aside
    (prod20-a): a folder/FIFO/socket/device, or a link
    whose target is not a regular file (broken, folder,
    FIFO). No cooperating peer can be holding such a
    leaf -- acquisition refuses it before opening -- so
    quarantining it (contents/link preserved, target
    untouched) restores locking instead of demanding
    manual removal forever when a store is used without
    the panel boot sweep. A link to a regular file may
    alias a live lock inode and a hardlinked leaf is a
    victim file: both keep the refusal."""
    import stat as _stat
    try:
        result = os.lstat(str(lock_path))
    except OSError:
        return False
    if is_link_like(lock_path, result):
        try:
            target = os.stat(str(lock_path))
        except OSError:
            return True  # broken link
        return not _stat.S_ISREG(target.st_mode)
    return not _stat.S_ISREG(result.st_mode)


def _ipc_recover_leaf(lock_path, deadline=None) -> bool:
    """Quarantine a wrong-type lock leaf exactly once.

    Arbitration cannot use the leaf itself (that is the
    broken object), so recovery claims an exclusive
    sibling directory by mkdir: one recoverer moves the
    leaf, peers wait bounded and then re-judge whatever
    stands there, so a loser can never rename the
    winner's fresh lock file aside and split the lock.
    A claim abandoned by a crash goes stale and is
    stolen by rename (one winner) after a grace period
    far longer than a rename takes. Returns True when
    this call moved the leaf."""
    lock_path = Path(lock_path)
    if not _ipc_leaf_recoverable(lock_path):
        return False
    claim = lock_path.with_name(
        lock_path.name + ".recover-claim")
    wait_deadline = time.monotonic() + 10.0
    if deadline is not None:
        wait_deadline = min(wait_deadline, deadline)
    delay = 0.005
    while True:
        try:
            claim.mkdir()
            break
        except FileExistsError:
            if not _ipc_leaf_recoverable(lock_path):
                return False  # peer recovered it
            try:
                stale = time.time() - claim.stat().st_mtime \
                    > 15.0
            except OSError:
                stale = False
            if stale:
                import uuid as _uuid
                try:
                    os.rename(claim, claim.with_name(
                        claim.name + ".stale-"
                        + _uuid.uuid4().hex[:8]))
                except OSError:
                    pass  # another peer stole it first
                continue
            if time.monotonic() >= wait_deadline:
                _ipc_refuse_leaf(lock_path)
                return False
            _sleep(delay)
            delay = min(delay * 2, 0.05)
        except OSError:
            return False  # parent unusable: refusal below
    try:
        if not _ipc_leaf_recoverable(lock_path):
            return False
        import uuid as _uuid
        dest = lock_path.with_name(
            f"{lock_path.name}.corrupt-{int(time.time())}-"
            f"{_uuid.uuid4().hex[:8]}")
        os.rename(lock_path, dest)
        # Visible notice (suite57-a): the lock has no
        # caller-facing notice channel, so a quarantined
        # wrong-type leaf must not be silent -- the
        # quarantine artifact plus this warning are the
        # evidence; name only, never the full path.
        logger.warning(
            "lock leaf %s was not a regular file; "
            "quarantined to %s (contents preserved)",
            lock_path.name, dest.name)
        return True
    except OSError:
        return False
    finally:
        try:
            claim.rmdir()
        except OSError:
            pass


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
            if _ipc_leaf_refusal(lock_path, theirs) \
                    is not None:
                with _IPC_LOCKS_GUARD:
                    _IPC_FDS.pop(key, None)
                os.close(fd)
                # Wrong-type leaf swapped in while our fd
                # sat cached idle (prod20-a): quarantine
                # it and open fresh, like a first acquire.
                # Link-to-file/hardlink keeps the refusal.
                if _ipc_recover_leaf(lock_path):
                    return None
                _ipc_refuse_leaf(lock_path, theirs)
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
    instead of writing from a stale snapshot. In-process,
    the timeout bounds one wedged hold: a queue of holds
    that keep completing re-arms a waiter's deadline on
    each release (suite57), while a holder that never
    releases still times out."""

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
        # Per-object hold depth + owner (prod12-a): the
        # registry alone could not tell "this object entered
        # again" from "another object nested", so re-entering
        # the SAME object leaked the flock on the outer exit
        # (nested branch, never unlocked), and a forked child
        # exiting the parent's inherited context unlocked
        # the parent's flock. Depth counts this object's
        # enters; the owner pid makes an inherited context
        # a no-op in the child, never an unlock.
        self._depth = 0
        self._owner_pid: Optional[int] = None
        self._owner_ident: Optional[int] = None

    def __enter__(self) -> "interprocess_lock":
        if self._depth > 0:
            if self._owner_pid != os.getpid():
                # Inherited hold from the parent process:
                # forget it without closing/unlocking the
                # inherited fd, then arbitrate honestly.
                self._depth = 0
                self._fd = None
                self._nested = False
                self._cached = False
                self._owner_pid = None
                self._owner_ident = None
            elif self._owner_ident == threading.get_ident():
                self._depth += 1
                return self
        # Hardlinked state file: the other name is a
        # different path with a different sidecar, and an
        # atomic replace through either name diverges the
        # other (prod10-a). No sidecar naming can arbitrate
        # two names for one inode, so refuse honestly --
        # callers already surface lock failure as
        # in-memory-only / not-saved, never stale-merge.
        try:
            st = self._path.stat()
        except OSError:
            st = None
        import stat as _stat
        # Regular files only: a directory where the state
        # file belongs has st_nlink >= 2 on POSIX and read
        # as "hardlinked", masking the real IsADirectory
        # persist error (prod11-a).
        if st is not None and _stat.S_ISREG(st.st_mode) \
                and st.st_nlink > 1 \
                and not self._path.is_symlink():
            raise OSError(
                f"{self._path.name} is hardlinked; "
                "refusing to lock one alias of a state file")
        if _IPC_PID != os.getpid():
            _reset_ipc_after_fork()
        ident = threading.get_ident()
        deadline = time.monotonic() + self._timeout
        delay = 0.005
        retry_sleep = _RetrySleep(deadline, self._timeout)
        # Claim the in-process slot first: with a cached
        # shared fd, flock alone cannot serialise threads
        # of this process (same open file description).
        # The deadline bounds one wedged hold, not a queue
        # that keeps completing (suite57): each final
        # release bumps the progress generation, and a
        # waiter that sees it move re-arms. A holder that
        # never releases moves nothing and still times out.
        waiting = False
        seen_generation = None

        def _unregister_waiter() -> None:
            # Caller holds _IPC_LOCKS_GUARD.
            nonlocal waiting
            if waiting:
                waiting = False
                progress = _IPC_PROGRESS.get(self._key)
                if progress is not None and progress[1] > 0:
                    progress[1] -= 1

        while True:
            with _IPC_LOCKS_GUARD:
                held = _IPC_LOCKS.get(self._key)
                if held is not None and held[0] == ident:
                    _unregister_waiter()
                    held[1] += 1
                    self._nested = True
                    self._depth = 1
                    self._owner_pid = os.getpid()
                    self._owner_ident = ident
                    return self
                if held is None:
                    _unregister_waiter()
                    _IPC_LOCKS[self._key] = [ident, 1, None, False]
                    break
                progress = _IPC_PROGRESS.setdefault(
                    self._key, [0, 0])
                if not waiting:
                    waiting = True
                    progress[1] += 1
                    seen_generation = progress[0]
                elif progress[0] != seen_generation:
                    seen_generation = progress[0]
                    deadline = time.monotonic() + self._timeout
                    retry_sleep = _RetrySleep(
                        deadline, self._timeout)
                    delay = 0.005
            if not retry_sleep.wait(delay):
                with _IPC_LOCKS_GUARD:
                    progress = _IPC_PROGRESS.get(self._key)
                    if progress is not None and waiting and \
                            progress[0] != seen_generation:
                        # A hold completed during the last
                        # sleep: that is progress, not a
                        # wedged holder. Re-arm and retry.
                        seen_generation = progress[0]
                        deadline = time.monotonic() \
                            + self._timeout
                        retry_sleep = _RetrySleep(
                            deadline, self._timeout)
                        delay = 0.005
                        continue
                    _unregister_waiter()
                raise TimeoutError(
                    f"state lock for {self._path.name} held "
                    f"by another process for over "
                    f"{self._timeout:.0f}s; refusing to write "
                    "from a stale snapshot")
            delay = min(delay * 2, 0.05)
        try:
            fd = self._acquire_fd(deadline, retry_sleep)
        except BaseException:
            with _IPC_LOCKS_GUARD:
                held = _IPC_LOCKS.get(self._key)
                if held is not None and held[0] == ident:
                    del _IPC_LOCKS[self._key]
                    _ipc_note_progress_locked(self._key)
            raise
        self._fd = fd
        self._nested = False
        self._depth = 1
        self._owner_pid = os.getpid()
        self._owner_ident = ident
        with _IPC_LOCKS_GUARD:
            held = _IPC_LOCKS.get(self._key)
            if held is not None and held[0] == ident:
                held[2] = fd
                held[3] = self._cached
        return self

    def _acquire_fd(self, deadline, retry_sleep=None) -> int:
        if retry_sleep is None:
            retry_sleep = _RetrySleep(
                deadline,
                max(0.0, deadline - time.monotonic()))
        lock_path = _ipc_lock_path(self._path)
        fd = _ipc_cached_fd(self._key, lock_path)
        self._cached = fd is not None
        delay = 0.005
        while True:
            if fd is None:
                try:
                    # Wrong-type leaf (folder/FIFO/link to
                    # a non-file, prod20-a): quarantine it
                    # exactly once and create a real leaf,
                    # instead of refusing every save until
                    # manual removal. Link-to-file and
                    # hardlink leaves still refuse below.
                    _ipc_recover_leaf(lock_path, deadline)
                    _ipc_refuse_leaf(lock_path)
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
                    if not retry_sleep.wait(delay):
                        raise TimeoutError(
                            f"state lock for "
                            f"{self._path.name} held by "
                            f"another process for over "
                            f"{self._timeout:.0f}s; refusing "
                            "to write from a stale snapshot"
                        ) from exc
                    delay = min(delay * 2, 0.05)
                    continue
                try:
                    # Re-judge the opened inode: a leaf
                    # swapped for a hardlink/FIFO between
                    # the lstat and the open is the same
                    # refusal, before any lock byte lands.
                    # A wrong-type swap (FIFO/device) is
                    # recovered and retried like the
                    # pre-open shape (prod20-a); a
                    # hardlinked regular leaf still refuses.
                    import stat as _stat
                    _opened = os.fstat(fd)
                    if not _stat.S_ISREG(_opened.st_mode):
                        os.close(fd)
                        fd = None
                        _ipc_recover_leaf(
                            lock_path, deadline)
                        continue
                    _ipc_refuse_leaf(lock_path, _opened)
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
                    if fd is not None:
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
                    linked = _ipc_leaf_refusal(
                        lock_path, theirs) is None and \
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
            if not retry_sleep.wait(delay):
                if not self._cached and fd is not None:
                    os.close(fd)
                raise TimeoutError(
                    f"state lock for {self._path.name} held "
                    f"by another process for over "
                    f"{self._timeout:.0f}s; refusing to write "
                    "from a stale snapshot")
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
        if self._depth <= 0:
            return False  # never entered (or already exited)
        if self._owner_pid != os.getpid():
            # Forked child exiting the parent's inherited
            # context: unlocking/closing here releases the
            # PARENT's flock (prod12-a). Forget the hold;
            # the inherited fd is never touched.
            self._depth = 0
            self._fd = None
            self._nested = False
            self._cached = False
            self._owner_pid = None
            self._owner_ident = None
            return False
        if self._owner_ident != threading.get_ident():
            # A thread that never entered cannot release
            # the owner's hold by exiting its object
            # (prod13-a): the hold stands until the owner
            # itself exits.
            return False
        if self._depth > 1:
            self._depth -= 1
            return False
        self._depth = 0
        self._owner_pid = None
        self._owner_ident = None
        self._nested = False
        fd, self._fd = self._fd, None
        cached, self._cached = self._cached, False
        # Out-of-order exit (prod13-a): the fd-owning
        # outer object may exit while a nested holder is
        # still inside. The registry count is the hold:
        # decrement it and only the LAST exit unlocks,
        # whichever object that turns out to be. The fd
        # and its cached flag ride the registry entry so
        # a nested last-exiter can finish the release.
        with _IPC_LOCKS_GUARD:
            held = _IPC_LOCKS.get(self._key)
            if held is not None and held[1] > 1:
                held[1] -= 1
                return False
            if held is not None:
                del _IPC_LOCKS[self._key]
                _ipc_note_progress_locked(self._key)
                if fd is None:
                    fd = held[2]
                    cached = held[3] if len(held) > 3 \
                        else False
        if fd is not None:
            _ipc_unlock(fd)
            if not cached:
                os.close(fd)
        return False


# -- corrupt-state quarantine move --------------------------------------
_QUARANTINE_UNSET = object()


def _normalize_link_target(target):
    """Strip the Windows device prefix from a readlink
    target: ``\\\\?\\C:\\...`` and ``\\\\?\\UNC\\server\\...``
    name the same target as ``C:\\...`` / ``\\\\server\\...``.

    Windows readlink returns the ``\\\\?\\`` form for some
    link shapes / query spellings (junctions especially)
    and the plain form for others, so one unchanged entry
    captured through two spellings compared as two
    different blockers and wrong-type recovery returned
    None over the blocker still standing there (run66).
    Windows only: on POSIX a backslash target is a literal
    relative name and stripping would conflate distinct
    links."""
    if not _WINDOWS or not target:
        return target
    if isinstance(target, bytes):
        if target[:8].lower() == b"\\\\?\\unc\\":
            return b"\\\\" + target[8:]
        if target.startswith(b"\\\\?\\"):
            return target[4:]
        return target
    if target[:8].lower() == "\\\\?\\unc\\":
        return "\\\\" + target[8:]
    if target.startswith("\\\\?\\"):
        return target[4:]
    return target


def _lstat_identity(path, st=None):
    """Identity of the directory entry itself, not of
    whatever a link points at: (dev, ino, mode, size,
    mtime_ns, link target or None). Wrong-type recovery
    moves the entry, so this -- not the target's content
    signature -- is what a swap must preserve to be the
    same blocker (suite57). The target is device-prefix
    normalised so the same entry reads identically
    however Windows spells it (run66)."""
    if st is None:
        st = Path(path).lstat()
    target = None
    if is_link_like(path, st):
        try:
            target = _normalize_link_target(
                os.readlink(path))
        except OSError:
            target = ""
    return (st.st_dev, st.st_ino, st.st_mode, st.st_size,
            st.st_mtime_ns, target)


def quarantine_move(path, expected_signature=_QUARANTINE_UNSET,
                    *, allow_symlink: bool = False,
                    allow_hardlink: bool = False,
                    expected_identity=None):
    """Move a corrupt state file aside; return dest or None.

    ``expected_signature`` is the file_signature captured
    before the caller parsed the file. Two instances cold-
    booting on one corrupt file both parse it, but only
    the first quarantine may move it: the loser used to
    move whatever stood there by then -- the winner's
    fresh valid store, erasing the peer's first writes --
    or, finding it already gone, wedge itself
    quarantine-failed forever over an absent file
    (prod11-a). A signature mismatch (changed/absent)
    therefore returns None: the file the caller judged
    corrupt is no longer there, and the caller must
    reload what stands there now instead of moving it or
    refusing to ever save. The check and move hold the
    interprocess lock (reentrant for callers already in a
    merge cycle), so a cooperating peer cannot swap the
    file between them. Linked files raise OSError:
    moving a symlink strands its corrupt target and the
    next save silently diverges from the alias, the same
    refusal write_text_atomic makes. ``allow_symlink``
    is for callers that refuse to read through a link at
    all (panel inbox, pending clarify: a symlinked file
    is foreign state, moving the link aside is the
    recovery and the target stands untouched).
    ``expected_identity`` is the _lstat_identity of the
    entry itself, for wrong-type recovery: judging a
    link/dir/FIFO by file_signature judged its target's
    content (or nothing), and a transient digest failure
    under fd pressure made two captures of the same
    blocker compare different, so recovery silently
    returned None and the caller parsed through the link
    (suite57 credentials linkfile). A genuine move
    failure also raises; callers keep their
    quarantine-failed honesty for that case only.

    The move itself is a no-clobber os.rename, never
    os.replace (run66): the destination is freshly
    generated, so there is nothing to replace, and
    MoveFileEx with MOVEFILE_REPLACE_EXISTING fails on
    Windows for exactly the wrong-type shapes recovery
    exists for -- a broken symlink, a directory symlink
    or a junction -- even with the destination absent,
    wedging every such store in quarantine-failed.
    Rename moves the entry itself (link/junction target
    untouched). A generated name that already stands
    there (lexists, broken link included) or springs up
    in the race (FileExists) is regenerated, never
    clobbered: whatever stands at a collision name is
    somebody else's preserved state. Transient Windows
    sharing/lock holds still retry, via the core shared
    with replace_atomic."""
    path = Path(path)
    with interprocess_lock(path):
        try:
            st = path.lstat()
        except FileNotFoundError:
            return None
        import stat as _stat
        if is_link_like(path, st) and not allow_symlink:
            raise OSError(
                f"{path.name} is a symlink; refusing to "
                "quarantine the link instead of its target")
        if _stat.S_ISREG(st.st_mode) and st.st_nlink > 1 \
                and not allow_hardlink:
            raise OSError(
                f"{path.name} is hardlinked; refusing to "
                "quarantine one alias of a state file")
        if expected_identity is not None:
            if _lstat_identity(path, st) != expected_identity:
                return None
        elif expected_signature is not _QUARANTINE_UNSET \
                and file_signature(path) != expected_signature:
            return None
        return _quarantine_rename_no_clobber(path)


def _quarantine_rename_no_clobber(path: Path) -> Path:
    """Rename ``path`` to a fresh quarantine name beside
    itself; never clobber whatever stands at a generated
    name. Caller holds the interprocess lock and has
    judged the entry. Bounded: fresh uuid names colliding
    dozens of times is a planter/filesystem fault, and an
    honest raise beats spinning in a boot sweep."""
    import uuid as _uuid
    last_collision = None
    for _attempt in range(32):
        dest = path.with_name(
            f"{path.name}.corrupt-{int(time.time())}-"
            f"{_uuid.uuid4().hex[:8]}")
        if os.path.lexists(dest):
            continue  # sentinel stands there; regenerate
        try:
            return rename_atomic(path, dest)
        except FileExistsError as exc:
            # Sprang up between the lexists check and the
            # rename (or the platform reports the existing
            # destination this way): regenerate, the
            # sentinel is never the thing we move onto.
            last_collision = exc
            continue
        except OSError:
            # Windows reports an existing destination
            # directory as access denied (winerror 5),
            # which the shared core first retries as a
            # transient hold; if the name stands there
            # now and our entry still stands too, it was
            # a collision, not a hold -- regenerate. Any
            # other failure is genuine and raises.
            if os.path.lexists(dest) \
                    and os.path.lexists(path):
                continue
            raise
    if last_collision is not None:
        raise last_collision
    raise FileExistsError(
        f"no free quarantine name beside {path.name}")


def ensure_state_dir(path, *, create=True):
    """Make ``path`` a usable state directory; return the
    list of ``(blocker, quarantined_dest_or_None)`` moved
    aside to do it (empty when it already was one).

    A state folder that stands as a regular file / FIFO /
    broken or file-pointing symlink (torn backup restore,
    wrong-type copy, hand-created placeholder) used to
    brick every store under it with a raw FileExists /
    NotADirectory error at boot (prod19-a). The blocker
    is quarantined aside with its bytes preserved --
    never deleted -- under the interprocess lock, so two
    instances cold-booting on the same corrupt folder
    recover exactly once: the loser re-checks inside the
    lock and finds the winner's fresh directory instead
    of moving it. A hardlinked regular file is the one
    exception to the move: unlinking this name destroys
    nothing (the data lives on at its other name), so it
    is unlinked and reported with dest None. A symlink
    to a real directory is left alone (a deliberate
    relocation); callers that refuse linked state
    folders divert before calling. The nearest existing
    ancestor is recovered the same way when it is the
    blocker (profiles root restored as a file), but
    never the filesystem root or the home directory.
    Genuine failures (permission, lock timeout) raise:
    the caller degrades visibly instead of pretending
    state is durable somewhere it is not."""
    path = Path(path)
    if path.is_dir():
        return []
    if create:
        _mkdir_error = None
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            _mkdir_error = exc
        if path.is_dir():
            return []
        if _mkdir_error is not None and \
                not path.exists() and \
                not path.is_symlink() and \
                path.parent.is_dir():
            # Nothing stands at the path and its parent
            # is a folder, yet mkdir failed: permission,
            # not wrong type. Surface it, never move
            # unrelated entries aside chasing it.
            raise _mkdir_error
    # Nearest existing ancestor (path itself included):
    # that is the entry whose type blocks the mkdir.
    blocker = path
    while True:
        try:
            blocker.lstat()
            break
        except FileNotFoundError:
            if blocker.parent == blocker:
                raise OSError(
                    f"no existing ancestor for {path}")
            blocker = blocker.parent
        except OSError:
            # e.g. NotADirectory from a higher file: keep
            # walking up to the entry that does lstat.
            if blocker.parent == blocker:
                raise
            blocker = blocker.parent
    _home = os.path.expanduser("~")
    if blocker.parent == blocker or \
            (_home != "~" and blocker == Path(_home)):
        raise OSError(
            f"{blocker} is not a directory and must not "
            "be moved aside")
    if not create and blocker != path:
        # Absent folder: only the folder itself standing
        # as a non-directory is recovered here; a blocking
        # ancestor is the caller's designated root to
        # recover explicitly, never moved from below.
        return []
    recovered = []
    # Lock a sibling key, not the blocker itself: the
    # lock refuses hardlinked regular files, which is
    # one of the shapes being recovered here.
    _lock_key = blocker.with_name(
        blocker.name + ".ensure-dir") \
        if blocker.name else blocker
    with interprocess_lock(_lock_key):
        if path.is_dir():
            return []
        try:
            st = blocker.lstat()
        except FileNotFoundError:
            st = None
        if st is not None:
            import stat as _stat
            if _stat.S_ISDIR(st.st_mode) \
                    or blocker.is_dir():
                pass  # peer recovered it; mkdir below
            elif _stat.S_ISREG(st.st_mode) \
                    and st.st_nlink > 1 \
                    and not blocker.is_symlink():
                blocker.unlink()
                recovered.append((blocker, None))
            else:
                dest = quarantine_move(
                    blocker, allow_symlink=True)
                if dest is not None:
                    recovered.append((blocker, dest))
        path.mkdir(parents=True, exist_ok=True)
    if not path.is_dir():
        raise OSError(f"{path} is still not a directory")
    return recovered


def recover_wrong_type_state_file(
        path, *, recover_symlink_to_file: bool = False):
    """Quarantine a non-file standing where a state file
    belongs; return the quarantine dest or None.

    The mirror of ensure_state_dir for the file itself
    (prod20-a): a directory/FIFO/socket/device, or a
    link to one of those (or broken), restored over a
    state file read as "absent" in store after store
    when the store was constructed standalone -- the
    panel boot sweep was the only recovery, so a daemon/
    second instance/standalone store booted silent and
    every persist failed against the wrong type forever
    (a FIFO ledger even hung the append). The blocker
    is moved aside with contents/link preserved (a
    link's target is never touched) under the
    interprocess lock, re-judged inside it, so
    concurrent cold boots recover exactly once: the
    loser finds the winner's absent/fresh file and
    moves nothing. Absent and regular files (hardlinked
    included: writers refuse those honestly) return
    None. A link to a regular file is left alone by
    default -- some stores treat it as a deliberate
    relocation or a refusal -- and recovered only for
    callers that refuse to read through a link at all
    (inbox/toast/routines/credentials index), where
    moving the link is the established recovery.
    Genuine failures raise for the caller to surface."""
    path = Path(path)
    import stat as _stat

    def _needs_recovery() -> bool:
        try:
            st = path.lstat()
        except OSError:
            return False  # absent / parent unusable
        if is_link_like(path, st):
            if recover_symlink_to_file:
                return True
            try:
                target = path.stat()
            except OSError:
                return True  # broken link
            return not _stat.S_ISREG(target.st_mode)
        return not _stat.S_ISREG(st.st_mode)

    if not _needs_recovery():
        return None
    # Bounded re-judge (suite57): the entry identity is
    # captured inside the lock, so a fresh regular file
    # swapped in by a non-cooperating writer between the
    # re-judge and the move has a different identity and
    # is never moved -- but the old code then returned
    # None with a wrong-type entry possibly still
    # standing there, and callers parsed through it.
    # Re-judge what stands there now instead; only an
    # absent/regular entry returns None.
    for _attempt in range(3):
        with interprocess_lock(path):
            if not _needs_recovery():
                return None
            try:
                identity = _lstat_identity(path)
            except OSError:
                continue
            dest = quarantine_move(
                path, allow_symlink=True,
                expected_identity=identity)
            if dest is not None:
                return dest
    return None


def recover_linked_state_file(path):
    """Quarantine a link standing where a state file
    belongs; return the dest or None (prod29-a).

    For stores whose linked state heals (the task
    ledger chain; the audit trail and toast queue
    fail closed on a link to a regular file since
    suite66-b): a symlink/hardlink to a regular file
    used to wedge them forever -- quarantine refused
    to move the link, every append refused the alias,
    and the ledger never recorded again, with no boot
    notice. Moving the link itself aside is
    the recovery: a symlink's target is untouched, a
    hardlink's other name keeps the data (the moved
    name is one more alias of it, preserved), and the
    store restarts at its own path. Exactly once: the
    sibling lock key (the lock itself resolves through
    a symlink to a foreign sidecar, and refuses a
    hardlinked leaf) serialises cooperating instances,
    and the entry is re-judged inside it, so the loser
    finds the winner's absent/fresh file and moves
    nothing. Absent and single-link regular files
    return None; genuine failures raise.
    """
    path = Path(path)
    import stat as _stat

    def _linked() -> bool:
        try:
            st = path.lstat()
        except OSError:
            return False
        return is_link_like(path, st) or (
            _stat.S_ISREG(st.st_mode) and st.st_nlink > 1)

    if not _linked():
        return None
    lock_key = path.with_name(path.name + ".ensure-dir")
    with interprocess_lock(lock_key):
        if not _linked():
            return None
        return _quarantine_rename_no_clobber(path)


def recover_linked_or_wrong_type_state_file(path):
    """Quarantine a link or wrong-type entry standing
    where a state file belongs; dest or None (prod30-a).

    The union of the two recoveries above, for stores
    that refuse to read through any link: the symlink
    form was recovered store by store while the
    hardlink form -- the invisible alias -- imported a
    foreign file's rows and then wedged every persist
    against the lock/writer refusal forever (routines,
    approvals inbox, credentials index, pending
    clarify), and stores with no recovery at all
    (router health/provider status, unknown-UI cache)
    wedged on both link forms and on a FIFO/folder.
    Moving the entry itself aside is the recovery: a
    link's target/other name keeps its data untouched,
    a wrong-type entry's contents are preserved, and
    the store restarts at its own path. Exactly once
    via the shared recoveries (each re-judges under
    its lock, so a peer's fresh regular file is never
    moved). Absent and single-link regular files
    return None; genuine failures raise. Callers must
    run this BEFORE taking interprocess_lock(path):
    that lock itself refuses a hardlinked leaf and
    resolves through a symlink to a foreign sidecar.
    """
    dest = recover_linked_state_file(path)
    if dest is None:
        dest = recover_wrong_type_state_file(path)
    return dest


def recover_chain_pair(path, label, *,
                       heal_linked=True):
    """Heal a JSONL hash chain + head anchor pair.

    Returns the recovery notes (possibly empty). A
    wrong-type or linked chain is quarantined aside
    together with its anchor (the anchor names the
    lost chain; leaving it made every later append
    refuse as a fork forever), so the pair restarts
    clean with both copies kept and a link's target
    untouched. A wrong-type/linked anchor alone is
    quarantined aside and rewritten by the next
    append; the chain itself stands. A corrupt
    regular anchor still fails closed elsewhere.
    Exactly once via the shared recoveries.

    heal_linked=False (suite66-b, the audit trail):
    a link to a regular chain/anchor -- symlink or
    hardlink alias -- is evidence, not a wedge to
    heal past. Moving it aside and restarting empty
    silently broke chain continuity and defeated
    verify()/entries()/record()'s fail-closed link
    refusal; removing the alias must restore the very
    same chain. Only wrong-type entries (directory,
    FIFO, broken or non-file-pointing link) heal.
    """
    path = Path(path)
    notes = []
    dest = recover_linked_state_file(path) \
        if heal_linked else None
    if dest is None:
        dest = recover_wrong_type_state_file(path)
    if dest is not None:
        notes.append(
            f"{label} was not a regular file; "
            f"quarantined to {dest.name} (contents "
            "preserved; a link's target is untouched) "
            "and restarted empty")
        anchor = chain_anchor_path(path)
        if os.path.lexists(anchor):
            try:
                # Linked/wrong-type anchor heals via the
                # sibling-lock recovery, never a lock
                # sidecar resolved into a foreign folder.
                kept = recover_linked_state_file(anchor) \
                    if heal_linked else None
                if kept is None:
                    kept = recover_wrong_type_state_file(
                        anchor)
                if kept is None:
                    # The anchor names the lost chain and
                    # moves with it, link included; a
                    # hardlinked anchor still refuses.
                    kept = quarantine_move(
                        anchor, allow_symlink=True)
            except OSError as exc:
                notes.append(
                    "its head anchor could not be "
                    f"quarantined ({type(exc).__name__}); "
                    "appends refuse until storage is "
                    "repaired")
                kept = None
            if kept is not None:
                notes.append(
                    "its head anchor was quarantined "
                    f"to {kept.name} with it")
        return notes
    anchor = chain_anchor_path(path)
    adest = recover_linked_state_file(anchor) \
        if heal_linked else None
    if adest is None:
        adest = recover_wrong_type_state_file(anchor)
    if adest is not None:
        notes.append(
            f"{label} head anchor was not a "
            f"regular file; quarantined to "
            f"{adest.name} (contents preserved; a "
            "link's target is untouched) and "
            "rewritten on the next append")
    return notes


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
def normalize_state_text_file(path, max_bytes=67108864):
    """Rewrite a BOM/UTF-16/32 state file as UTF-8 in place.

    Append-only JSONL chains (task ledger, audit trail)
    cannot merely decode on read: the next UTF-8 append
    would concatenate onto UTF-16 bytes and corrupt the
    chain it meant to extend, and a UTF-8 BOM poisoned
    the first entry's hash check. A profile restored via
    a Windows editor therefore bricked every append with
    "tail is corrupt" while boot said nothing (prod21-a).
    The decoded text is preserved exactly (only the
    encoding changes), under the interprocess lock so
    concurrent instances normalise exactly once; linked,
    wrong-type, oversized or genuinely undecodable files
    are left untouched for their existing fail-closed
    paths. Returns True when the file was rewritten.
    """
    path = Path(path)
    import stat as _stat
    try:
        st = path.lstat()
    except OSError:
        return False
    if is_link_like(path, st) \
            or not _stat.S_ISREG(st.st_mode) \
            or st.st_nlink > 1 or st.st_size > max_bytes:
        return False
    with interprocess_lock(path):
        try:
            st = path.lstat()
            if is_link_like(path, st) \
                    or not _stat.S_ISREG(st.st_mode) \
                    or st.st_nlink > 1 \
                    or st.st_size > max_bytes:
                return False
            from friday.bounded_io import (
                decode_state_text, read_bytes_capped)
            raw = read_bytes_capped(path, max_bytes)
            text = decode_state_text(raw)
        except (OSError, ValueError):
            return False
        if raw == text.encode("utf-8"):
            return False
        write_text_atomic(path, text)
        return True


def chain_anchor_path(path) -> Path:
    path = Path(path)
    return path.with_name(path.name + ".head.json")


def read_chain_anchor(path):
    """(count, head) tuple, None when no anchor exists yet
    (legacy chain), or False when an anchor exists but is
    unreadable/corrupt/linked -- never read as "no anchor",
    which would silently re-bless a truncated chain."""
    anchor = chain_anchor_path(path)
    # Judge the type before reading (prod20-a): a FIFO
    # anchor blocked read_bytes forever (verify/record
    # hung), a folder anchor read as a raw error, and a
    # huge regular anchor was read whole before the size
    # check. Only a small single-link regular file is an
    # anchor; anything else present is corrupt evidence.
    import stat as _stat
    try:
        st = anchor.lstat()
    except FileNotFoundError:
        return None
    except OSError:
        return False
    if is_link_like(anchor, st) \
            or not _stat.S_ISREG(st.st_mode) \
            or st.st_nlink > 1 or st.st_size > 4096:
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
        from friday.bounded_io import decode_state_text

        def _no_dupes(pairs):
            # Duplicate keys last-wins (prod27-a): an
            # anchor carrying two count/head pairs read
            # as whichever pair came last, blessing a
            # chain length the first pair contradicted.
            obj = {}
            for key, value in pairs:
                if key in obj:
                    raise ValueError(
                        "duplicate JSON key in chain anchor")
                obj[key] = value
            return obj

        data = json.loads(
            decode_state_text(raw),
            object_pairs_hook=_no_dupes)
    except (ValueError, UnicodeDecodeError):
        return False
    if not isinstance(data, dict):
        return False
    count, head = data.get("count"), data.get("head")
    if isinstance(count, bool) or not isinstance(count, int) \
            or count < 0 or not isinstance(head, str) \
            or not head or len(head) > 128:
        return False
    # Count/head binding (prod10-a): an anchor whose count
    # alone was corrupted/restored from another point
    # (head still the chain head) passed the head check,
    # the next append minted count+1, and verify() then
    # failed forever on a chain record() claimed to
    # extend. New anchors carry a checksum over the pair;
    # a mismatch is a corrupt anchor, refused like any
    # other. Legacy anchors without one still read (the
    # next append rewrites with the binding).
    check = data.get("check")
    if check is not None and check != _anchor_check(count, head):
        return False
    return count, head


def _anchor_check(count: int, head: str) -> str:
    import hashlib
    return hashlib.sha256(
        f"{int(count)}:{head}".encode()).hexdigest()[:16]


def chain_health_note(path, label):
    """Cheap boot health note for a JSONL hash chain.

    A truncated anchor / torn committed tail / zeroed
    chain beside its anchor made verify() False and every
    append refuse, yet boot surfaced nothing: the first
    task silently lost its ledger record (prod21-a).
    Full verify is O(chain) and stays a doctor action;
    this checks only the anchor and the tail line.
    Returns "" when nothing cheaply detectable is wrong.
    """
    path = Path(path)
    anchor = read_chain_anchor(path)
    if anchor is False:
        return (f"{label} head anchor is corrupt; "
                "appends refuse until storage is repaired")
    try:
        size = path.stat().st_size if path.is_file() else None
    except OSError:
        size = None
    if anchor is not None and anchor[0] > 0 and not size:
        return (f"{label} is empty beside its head anchor "
                "(truncated or forked); appends refuse "
                "until storage is repaired")
    if size:
        try:
            from friday.bounded_io import tail_lines
            lines = [ln for ln in tail_lines(path, 20)
                     if ln.strip()]
        except OSError:
            lines = []
        if lines:
            import json
            entries = []
            for line in lines:
                try:
                    entries.append(json.loads(line))
                except ValueError:
                    entries.append(None)
            tail = entries[-1]
            if not isinstance(tail, dict) \
                    or not tail.get("hash"):
                return (f"{label} tail is corrupt; appends "
                        "refuse until storage is repaired")
            # Tail linkage (prod22-a): a duplicated or
            # swapped tail row (restore/merge artefact)
            # kept a parseable tail and a valid anchor,
            # so boot surfaced nothing while verify()
            # was False and every append refused. The
            # prev/hash links inside the tail window are
            # cheap proof: each entry must name the
            # previous entry's hash, and no hash may
            # repeat inside the window.
            seen = set()
            previous = None
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                digest = entry.get("hash")
                prev = entry.get("prev")
                if not isinstance(digest, str) or not digest \
                        or not isinstance(prev, str):
                    continue
                if digest in seen or (
                        previous is not None
                        and prev != previous):
                    return (
                        f"{label} chain is forked or "
                        "duplicated near its tail; appends "
                        "refuse until storage is repaired")
                seen.add(digest)
                previous = digest
    # Anchor/chain mismatch (prod29-a): an anchor naming
    # a count/head the chain does not contain (huge or
    # zero count, a foreign head beside a parseable
    # tail) made verify() False and every append refuse
    # as truncated/forked, yet boot surfaced nothing --
    # the cheap checks above only judged the anchor's
    # shape and the tail's linkage. Count the chain
    # (bounded, signature-cached: record() re-asks on
    # every append) and compare the hash at the
    # anchored count. An anchor naming a prefix (crash
    # before its update) still passes; a chain past the
    # scan bound keeps the cheap verdicts only, never a
    # guessed mismatch.
    if anchor is not None and size is not None \
            and size <= 8 * 1024 * 1024:
        note = _anchor_mismatch_note(path, label, anchor)
        if note:
            return note
    elif anchor is not None and anchor[0] == 0 and size:
        return (f"{label} head anchor does not match "
                "its chain (truncated or forked); "
                "appends refuse until storage is "
                "repaired")
    return ""


_CHAIN_HEALTH_CACHE: dict = {}


def _anchor_mismatch_note(path, label, anchor) -> str:
    sig = file_signature(path)
    key = (str(path), sig, anchor)
    cached = _CHAIN_HEALTH_CACHE.get(key)
    if cached is not None:
        return cached
    note = ""
    try:
        from friday.bounded_io import read_bytes_capped
        raw = read_bytes_capped(path, 8 * 1024 * 1024)
    except (OSError, ValueError):
        return ""
    count = 0
    anchored_hash = None
    for line in raw.splitlines():
        if not line.strip():
            continue
        count += 1
        if count == anchor[0]:
            try:
                import json
                entry = json.loads(
                    line.decode("utf-8", errors="replace"))
                anchored_hash = entry.get("hash") \
                    if isinstance(entry, dict) else None
            except ValueError:
                anchored_hash = None
    if anchor[0] == 0 or count < anchor[0] \
            or anchored_hash != anchor[1]:
        # An empty chain beside a positive anchor is
        # already reported above with its own wording;
        # here the chain stands but does not contain
        # the anchored head at the anchored count.
        if count or anchor[0] == 0:
            note = (f"{label} head anchor does not "
                    "match its chain (truncated or "
                    "forked); appends refuse until "
                    "storage is repaired")
    if len(_CHAIN_HEALTH_CACHE) > 128:
        _CHAIN_HEALTH_CACHE.clear()
    if sig is not None:
        _CHAIN_HEALTH_CACHE[key] = note
    return note


def write_chain_anchor(path, count: int, head: str) -> None:
    import json
    write_text_atomic(
        chain_anchor_path(path),
        json.dumps({"count": int(count), "head": str(head),
                    "check": _anchor_check(count, head)}),
        mode=0o600)
