"""Single-instance lock: one JARVIS daemon per profile, ever.

File lock (fcntl/msvcrt where available) plus a holder record
(pid, host, started, token). A second instance gets a clear
AlreadyRunning with who holds it. Stale holders (dead pid on
this host, or heartbeat older than the stale window) can be
taken over deliberately -- never silently while alive.

The flock is the arbiter; the holder record is evidence. The
record is a fixed-size space-padded JSON blob written in one
write (no truncate-then-write window where a reader sees an
empty/corrupt record). Arbitration lives on a guard sidecar
(``<lock>.guard``, never unlinked, never read for content),
never on a byte of the record file itself: on Windows a
mandatory byte lock just past the record still sat inside
the read-ahead range of any buffered whole-file read, so
reading daemon.lock while the owner held it raised
PermissionError (errno 13, lock violation) instead of
returning the holder record (run51). With the guard split
out, the record is readable by any reader at any size while
held, and a sharing/lock violation at any seam (read, open,
write, release) is classified as contention -- bounded
retry, then AlreadyRunning/promotion -- never a raw
PermissionError crash and never a blind delete of another
live instance's lock. Unknown liveness fails closed; a
corrupt record never crashes acquire and never proves
"no holder" on its own.
"""
from __future__ import annotations

import errno
import json
import logging
import math
import os
import socket
import stat
import threading
import time
import uuid
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_RECORD_BYTES = 4096
_MAX_PID = 2 ** 31 - 1

# Seam so tests can observe bounded contention retries
# without real sleeps (same pattern as friday.atomic_io).
_sleep = time.sleep
# Sharing-violation retries are a brief grace for a holder
# mid-write / an AV scan / a delete-pending name, never a
# second promotion loop: the caller's promotion retry owns
# the long wait. Total added latency stays well under 1s.
_CONTENTION_ATTEMPTS = 4
_CONTENTION_DELAY_S = 0.02


def _is_contention(exc: BaseException) -> bool:
    """True when ``exc`` is a Windows sharing/lock violation
    (or its POSIX errno spelling): the file is held by
    someone else, which for a single-instance lock means
    "already running", not an IO crash.

    A present winerror decides: 32 (sharing) / 33 (lock
    violation) are contention; 5 (access denied) is a real
    permission failure and stays LockUnavailable. Without a
    winerror, errno EACCES/EPERM/EBUSY/EAGAIN/EDEADLK is how
    flock/msvcrt contention and simulated Windows holds
    surface, and failing closed as AlreadyRunning is the
    safe reading for an ownership lock."""
    if not isinstance(exc, OSError):
        return False
    winerror = getattr(exc, "winerror", None)
    if winerror is not None:
        return winerror in (32, 33)
    return exc.errno in (errno.EACCES, errno.EPERM,
                         errno.EBUSY, errno.EAGAIN,
                         errno.EWOULDBLOCK, errno.EDEADLK)


class LockUnavailable(RuntimeError):
    """The lock file itself could not be used (permission, disk,
    vanished directory) -- distinct from another live holder, so
    callers never report 'already running' for an IO failure.
    ``contention`` marks the sharing/lock-violation subset,
    which acquire converts to AlreadyRunning after bounded
    retries instead of surfacing as an IO failure."""

    def __init__(self, message: str, *,
                 contention: bool = False):
        super().__init__(message)
        self.contention = contention is True


class AlreadyRunning(RuntimeError):
    def __init__(self, holder: dict):
        # Copy without the lock token: the holder record is
        # evidence for status surfaces, the token is proof
        # of ownership and must not leak through it.
        def _is_token_key(k):
            # Any secret-labelled key, not just the lock
            # token: holder evidence reaches status surfaces.
            from friday.memory.interfaces import is_secret_key_name
            return is_secret_key_name(k)
        def _clean(v):
            if isinstance(v, str):
                try:
                    from friday.secrets_text import redact
                    return redact(v)[:200]
                except Exception:
                    return "[withheld]"
            return v if isinstance(v, (int, float, bool)) \
                or v is None else "[withheld]"
        self.holder = {
            k: _clean(v) for k, v in holder.items()
            if isinstance(k, str) and not _is_token_key(k)
        } if isinstance(holder, dict) else {}
        pid = self.holder.get("pid")
        pid = pid if isinstance(pid, int) and not isinstance(
            pid, bool) and 0 < pid <= _MAX_PID else "unknown"
        started = self.holder.get("started")
        started = started[:40] if isinstance(started, str) \
            else "unknown"
        super().__init__(
            f"JARVIS daemon already running (pid "
            f"{pid}, since {started})")


def _note(exc: BaseException) -> str:
    try:
        from friday.exc_note import exc_note
        return exc_note(exc)
    except Exception:  # noqa: BLE001
        return type(exc).__name__


def _pid_alive(pid: int) -> bool:
    if isinstance(pid, bool) or not isinstance(pid, int):
        return True  # unknown: assume alive, never steal
    if pid <= 0 or pid > _MAX_PID:
        return False  # cannot be a live pid on any platform
    if os.name == "nt":
        try:
            import ctypes
            kernel32 = ctypes.WinDLL("kernel32",
                                     use_last_error=True)
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.OpenProcess.argtypes = [
                ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
            kernel32.WaitForSingleObject.restype = \
                ctypes.c_ulong
            kernel32.WaitForSingleObject.argtypes = [
                ctypes.c_void_p, ctypes.c_ulong]
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION:
            # OpenProcess alone proves only that the process
            # OBJECT exists. A terminated daemon whose parent
            # (supervisor, test harness, shell) still holds a
            # handle to it keeps its pid openable long after
            # death, so the holder record read "live" and a
            # restart after a hard kill refused the lock as
            # AlreadyRunning until the heartbeat went stale
            # (run33 degraded restart). The wait state is the
            # proof: signalled = exited, timeout = running.
            handle = kernel32.OpenProcess(
                0x00100000 | 0x1000, False, pid)
            if handle:
                try:
                    waited = kernel32.WaitForSingleObject(
                        handle, 0)
                    if waited == 0:  # WAIT_OBJECT_0: exited
                        return False
                    # WAIT_TIMEOUT (0x102) is running; any
                    # other result is unknown = alive.
                    return True
                finally:
                    kernel32.CloseHandle(handle)
            # Access denied means the process exists but is
            # protected; only invalid-parameter proves the
            # pid is gone. Anything else is unknown = alive.
            return ctypes.get_last_error() != 87
        except Exception:
            return True  # unknown: assume alive, never steal
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (OverflowError, ValueError):
        return False  # pid outside the OS range cannot be live
    except OSError as exc:
        # Unknown is not dead: only ProcessLookupError proves
        # the pid is gone. Any other OS error must fail closed
        # (assume alive) or a transient probe failure lets a
        # second daemon steal a live holder's lock.
        logger.warning("pid liveness probe failed (%s); "
                       "assuming alive", type(exc).__name__)
        return True


def _pid_started_epoch(pid: int) -> Optional[float]:
    """Wall-clock epoch when ``pid`` started, or None when
    unknown. PID-reuse evidence: a live pid that started
    long after the holder record was written is provably
    not the holder (the holder process predates its own
    record), however fresh the heartbeat reads."""
    if os.name == "nt":
        try:
            import ctypes
            kernel32 = ctypes.WinDLL(
                "kernel32", use_last_error=True)
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.OpenProcess.argtypes = [
                ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
            kernel32.GetProcessTimes.argtypes = [
                ctypes.c_void_p] + [ctypes.c_void_p] * 4
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            handle = kernel32.OpenProcess(
                0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
            if not handle:
                return None
            try:
                creation = ctypes.c_ulonglong(0)
                rest = [ctypes.c_ulonglong(0) for _ in range(3)]
                ok = kernel32.GetProcessTimes(
                    handle, ctypes.byref(creation),
                    *[ctypes.byref(r) for r in rest])
                if not ok or not creation.value:
                    return None
                # FILETIME: 100ns ticks since 1601-01-01.
                return creation.value / 1e7 - 11644473600.0
            finally:
                kernel32.CloseHandle(handle)
        except (OSError, AttributeError, ValueError,
                OverflowError):
            return None  # unknown fails closed
    try:
        with open("/proc/stat", encoding="utf-8") as fh:
            boot = next(
                int(line.split()[1]) for line in fh
                if line.startswith("btime "))
        with open(f"/proc/{pid}/stat", encoding="utf-8") as fh:
            stat_text = fh.read()
        # comm may contain spaces/parens; fields after the
        # final ')' start at field 3, starttime is field 22.
        fields = stat_text.rsplit(")", 1)[1].split()
        start_ticks = int(fields[19])
        ticks_per_s = os.sysconf("SC_CLK_TCK")
        if ticks_per_s <= 0:
            return None
        return boot + start_ticks / ticks_per_s
    except (OSError, ValueError, IndexError, StopIteration,
            OverflowError):
        return None  # unknown fails closed


def _holder_pid(holder: dict) -> Optional[int]:
    pid = holder.get("pid")
    if isinstance(pid, bool):
        return None
    if isinstance(pid, float) and pid.is_integer():
        pid = int(pid)
    return pid if isinstance(pid, int) else None


def _holder_beat(holder: dict) -> Optional[float]:
    for key in ("heartbeat", "started_epoch"):
        value = holder.get(key)
        if isinstance(value, bool) or \
                not isinstance(value, (int, float)):
            continue
        try:
            beat = float(value)
        except (OverflowError, ValueError):
            continue  # huge-int beat is corrupt, not a crash
        if math.isfinite(beat) and beat > 0:
            return beat
    return None


def _same_host(holder: dict) -> bool:
    host = holder.get("host")
    if not isinstance(host, str) or not host:
        return False
    return host.rstrip(".").casefold() == \
        socket.gethostname().rstrip(".").casefold()


class SingleInstanceLock:
    def __init__(self, path: Path, *, stale_after_s: float = 120.0):
        self.path = Path(path)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise LockUnavailable(
                f"lock directory unusable: {_note(exc)}") from exc
        # Invalid stale windows must not disable takeover
        # (NaN) or make every live holder instantly "stale"
        # (zero/negative); both fall back to the default.
        from friday.polling import bounded_seconds
        self.stale_after_s = bounded_seconds(
            stale_after_s, default=120.0, maximum=86400.0) or 120.0
        self.token = uuid.uuid4().hex
        self._fh = None        # holder-record handle
        self._guard_fh = None  # arbitration (flock) handle
        self.holder: Optional[dict] = None
        self.last_error: str = ""
        self.lost = False
        self._mutex = threading.RLock()
        # Pid that acquired (prod12-a): a forked child
        # inherits the handles, holder record and token,
        # and read as the owner -- its release() cleared
        # the parent's record and unlocked its guard, so a
        # second instance acquired while the parent held
        # the lock. Ownership is per-process: in a child
        # the inherited state is forgotten (handles never
        # closed/unlocked -- they are the parent's flock)
        # and the token is re-minted, so the child
        # arbitrates as the second instance it is.
        self._owner_pid: Optional[int] = None
        # Context-manager nesting (prod13-a): `with lock:`
        # inside `with lock:` on the same object released
        # on the inner exit, letting a second instance in
        # while the outer context still held it. A stack
        # of per-context ownership (prod14-a): a direct
        # release() inside a context marks every open
        # context unowned instead of erasing them, so the
        # context exit cannot release a successor hold
        # acquired manually in between -- and re-entering
        # after that release acquires afresh instead of
        # counting as a nested hold on nothing. Entries
        # carry the entering thread (prod15-a): contexts
        # on one lock object from two threads exit in
        # whatever order the threads finish, and a bare
        # LIFO pop let the owner's exit consume the other
        # thread's unowned entry -- the hold leaked past
        # the owner context and the other thread's exit
        # then released a successor manual hold.
        self._ctx_stack: list = []  # [(thread_ident, owned)]

    def _forget_inherited(self) -> bool:
        """True when this object was acquired by another
        process (fork) and its inherited ownership has
        been forgotten without touching the parent's
        handles, record or guard."""
        if self._owner_pid is None \
                or self._owner_pid == os.getpid():
            return False
        self._owner_pid = None
        self._fh = None
        self._guard_fh = None
        self.holder = None
        self.lost = False
        self._ctx_stack = []
        self.token = uuid.uuid4().hex
        # The inherited mutex may have been locked at fork
        # time by a thread that does not exist here.
        self._mutex = threading.RLock()
        return True

    @property
    def guard_path(self) -> Path:
        """Arbitration sidecar: flocked, never unlinked,
        never read for content (see module docstring)."""
        return self.path.with_name(self.path.name + ".guard")

    # -- holder record ------------------------------------------------
    @staticmethod
    def _parse_record(raw: str) -> dict:
        # Trailing space/NUL padding (fixed-size record, and
        # the Windows lock byte past it) is not part of JSON.
        text = raw.split("\x00", 1)[0].strip()
        if not text:
            return {}
        def _no_dupes(pairs):
            obj = {}
            for k, v in pairs:
                if k in obj:
                    raise ValueError(
                        "duplicate JSON key in holder record")
                obj[k] = v
            return obj
        data = json.loads(text, object_pairs_hook=_no_dupes)
        if not isinstance(data, dict):
            raise ValueError("holder record is not an object")
        return data

    def _read_holder(self) -> dict:
        raw = None
        for attempt in range(_CONTENTION_ATTEMPTS):
            try:
                # Read only the record, unbuffered: a holder
                # from an older build byte-locked just past
                # the record, and even a buffered
                # read(_RECORD_BYTES) reads ahead (8192-byte
                # buffer) into that byte and fails with a
                # lock violation, hiding the holder entirely
                # (AlreadyRunning with no pid).
                with open(self.path, "rb", buffering=0) as fh:
                    raw = fh.read(_RECORD_BYTES).decode(
                        "utf-8", "replace")
                break
            except FileNotFoundError:
                return {}
            except Exception as exc:  # noqa: BLE001
                if _is_contention(exc):
                    # Held by a live instance (or briefly by
                    # a scanner): retry bounded, then report
                    # contention so acquire lets the guard
                    # flock arbitrate instead of treating an
                    # unreadable record as "no holder".
                    if attempt + 1 < _CONTENTION_ATTEMPTS:
                        _sleep(_CONTENTION_DELAY_S
                               * (attempt + 1))
                        continue
                # Corrupt/unreadable holder != no holder. The
                # flock is the real arbiter in acquire(), but
                # the failure is recorded so status never
                # claims a clean read.
                self.last_error = \
                    f"holder read failed: {_note(exc)}"
                logger.warning("daemon lock %s",
                               self.last_error)
                return {}
        if not raw.strip("\x00 \t\r\n"):
            self.last_error = ""
            return {}  # cleanly released / never written
        try:
            holder = self._parse_record(raw)
            self.last_error = ""
            return holder
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"holder read failed: {_note(exc)}"
            logger.warning("daemon lock %s", self.last_error)
            return {}

    def _read_own_record(self, fh=None) -> dict:
        """Read the record through our own handle: on Windows
        a separate open cannot read past our mandatory lock,
        and the record must be verified before clearing or
        heartbeating over someone else's."""
        if fh is None:
            fh = self._fh
        if fh is None:
            return {}
        fh.seek(0)
        raw = fh.read(_RECORD_BYTES)
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", "replace")
        return self._parse_record(raw or "")

    def _is_stale(self, holder: dict) -> bool:
        if not holder:
            return True
        if _same_host(holder):
            pid = _holder_pid(holder)
            if pid is not None and pid != os.getpid():
                if not _pid_alive(pid):
                    return True
                # PID reuse (prod9-a): the owner died, its
                # pid was recycled by an unrelated live
                # process, and the fresh heartbeat blocked
                # promotion for the whole stale window even
                # though the guard flock was free. A process
                # that started well after the holder record
                # cannot be the holder. The stale window is
                # the tolerance, so a holder whose clock ran
                # behind ours is not falsely declared reused;
                # and a live guard holder still refuses via
                # the flock regardless of this verdict.
                started = holder.get("started_epoch")
                if isinstance(started, (int, float)) \
                        and not isinstance(started, bool) \
                        and math.isfinite(float(started)):
                    proc_started = _pid_started_epoch(pid)
                    if proc_started is not None and \
                            proc_started > float(started) \
                            + self.stale_after_s:
                        return True
        beat = _holder_beat(holder)
        if beat is None:
            # No usable heartbeat: only the flock can arbitrate,
            # so let acquire attempt it rather than locking
            # out forever on a corrupt-but-unheld record. A
            # live holder still refuses via the flock.
            return True
        age = time.time() - beat
        # Stale heartbeat = hung holder, any host (C-C14). A
        # heartbeat far in the future (clock jump / corrupt)
        # would otherwise make the record never stale.
        return age > self.stale_after_s or \
            age < -self.stale_after_s

    # -- acquire --------------------------------------------------------
    def _open_lock_file(self):
        """Open the holder-record file (never byte-locked)."""
        return self._open_file(self.path)

    def _open_guard_file(self):
        """Open the arbitration guard sidecar."""
        return self._open_file(self.guard_path)

    def _open_file(self, path: Path):
        if path.is_symlink():
            # Following a symlink and truncating/writing the
            # target would destroy an unrelated file.
            raise LockUnavailable(
                "lock path is a symlink; refusing to follow it")
        flags = os.O_RDWR | os.O_CREAT
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        try:
            if os.name == "nt":
                fd = self._open_windows_share_delete(path)
            else:
                fd = os.open(path, flags, 0o600)
        except OSError as exc:
            self.last_error = f"lock open failed: {_note(exc)}"
            raise LockUnavailable(
                self.last_error,
                contention=_is_contention(exc)) from exc
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise LockUnavailable(
                    "lock path is not a regular file")
            if info.st_nlink > 1:
                # Hardlinked record/guard (prod10-a): the
                # other name derives a different guard
                # sidecar, so two instances can each flock
                # "the" guard; only the shared record's
                # freshness stood between them and dual
                # ownership. Refuse the alias outright.
                raise LockUnavailable(
                    "lock path is hardlinked; refusing to "
                    "arbitrate through an alias")
            if os.name != "nt":
                try:
                    os.fchmod(fd, 0o600)
                except OSError:
                    pass  # pre-existing perms; not fatal
            return os.fdopen(fd, "r+", encoding="utf-8")
        except BaseException:
            try:
                os.close(fd)
            except OSError:
                pass
            raise

    def _open_windows_share_delete(self, path: Path) -> int:
        """CreateFileW with FILE_SHARE_DELETE: like POSIX, the
        lock file can be unlinked/replaced under us, which is
        exactly what heartbeat's still-linked check detects.
        A plain os.open denies delete sharing, so replacement
        was impossible and the lost-lock lane untestable (and
        a stale lock file could never be cleared while held).
        """
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32",
                                 use_last_error=True)
        kernel32.CreateFileW.restype = wintypes.HANDLE
        kernel32.CreateFileW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
            ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
            wintypes.HANDLE]
        handle = kernel32.CreateFileW(
            str(path),
            0x80000000 | 0x40000000,          # GENERIC_READ|WRITE
            0x00000001 | 0x00000002 | 0x00000004,  # SHARE R|W|DELETE
            None, 4,                          # OPEN_ALWAYS
            0x80,                             # FILE_ATTRIBUTE_NORMAL
            None)
        if not handle or handle == wintypes.HANDLE(-1).value:
            err = ctypes.get_last_error()
            # Pass the Win32 code as winerror (4th arg), not
            # errno: OSError(32, ...) claimed errno EPIPE and
            # hid the sharing violation from every classifier
            # downstream. With winerror set, Python maps
            # errno to EACCES as a real sharing failure does.
            raise OSError(0, ctypes.FormatError(err),
                          str(path), err)
        import msvcrt
        return msvcrt.open_osfhandle(handle, os.O_RDWR)

    def _flock(self, fh) -> None:
        """Byte-lock the guard sidecar (never the record)."""
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _funlock(self, fh) -> None:
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)

    def _still_linked(self, fh, path: Optional[Path] = None) -> bool:
        """False when the file was unlinked/replaced under
        us: our flock then guards an orphan inode and a
        second instance can lock the new file, so holding
        it proves nothing."""
        try:
            mine = os.fstat(fh.fileno())
            theirs = os.stat(self.path if path is None else path)
        except OSError:
            return False
        return (mine.st_dev, mine.st_ino) == \
            (theirs.st_dev, theirs.st_ino)

    @staticmethod
    def _close_quietly(fh) -> None:
        if fh is not None:
            try:
                fh.close()
            except Exception as exc:  # noqa: BLE001
                logger.debug("daemon lock close ignored: %s",
                             type(exc).__name__)

    def acquire(self, *, force_stale: bool = True) -> dict:
        self._forget_inherited()
        with self._mutex:
            if self.held:
                return dict(self.holder or {})
            if self._fh is not None or \
                    self._guard_fh is not None:
                # A handle was closed behind our back (or a
                # prior release stopped partway): held is
                # False, but a surviving guard handle still
                # flocks the sidecar, so acquiring over the
                # residue would collide with ourselves.
                # Clean it up first; only a handle release()
                # could not close blocks re-acquisition.
                self.release()
                if self._fh is not None or \
                        self._guard_fh is not None:
                    raise LockUnavailable(
                        self.last_error or
                        "previous lock handles could not "
                        "be closed")
            holder = self._read_holder()
            if holder and holder.get("token") != self.token and \
                    not (force_stale is True
                         and self._is_stale(holder)):
                raise AlreadyRunning(holder)
            last_exc: Optional[BaseException] = None
            last_contention = False
            for attempt in range(_CONTENTION_ATTEMPTS + 2):
                guard_fh = None
                fh = None
                try:
                    guard_fh = self._open_guard_file()
                except LockUnavailable as exc:
                    # Open seam: a sharing violation means a
                    # live holder (or a delete-pending name)
                    # owns the guard. Bounded retry, then
                    # AlreadyRunning -- never a raw
                    # PermissionError, never delete the file
                    # out from under its holder.
                    if not exc.contention:
                        raise
                    last_exc, last_contention = exc, True
                    _sleep(_CONTENTION_DELAY_S * (attempt + 1))
                    continue
                except OSError as exc:
                    if _is_contention(exc):
                        last_exc, last_contention = exc, True
                        _sleep(_CONTENTION_DELAY_S
                               * (attempt + 1))
                        continue
                    self.last_error = \
                        f"lock open failed: {_note(exc)}"
                    raise LockUnavailable(self.last_error) from exc
                try:
                    self._flock(guard_fh)
                except OSError as exc:
                    self._close_quietly(guard_fh)
                    if _is_contention(exc):
                        raise AlreadyRunning(
                            self._read_holder() or holder) from exc
                    # Disk/IO failure is not a live holder.
                    self.last_error = \
                        f"lock acquire failed: {_note(exc)}"
                    raise LockUnavailable(self.last_error) from exc
                except BaseException as exc:
                    self._close_quietly(guard_fh)
                    self.last_error = \
                        f"lock acquire failed: {_note(exc)}"
                    raise LockUnavailable(self.last_error) from exc
                # Materialise the locked byte: Windows
                # byte-range locking wants a real byte at
                # offset 0 (same reason atomic_io's sidecar
                # writes one). Best effort through our own
                # handle; the flock already arbitrated.
                try:
                    if os.fstat(
                            guard_fh.fileno()).st_size == 0:
                        guard_fh.seek(0)
                        guard_fh.write("\0")
                        guard_fh.flush()
                except Exception as exc:  # noqa: BLE001
                    logger.debug(
                        "daemon lock guard byte ignored: %s",
                        type(exc).__name__)
                # Guard is ours. Re-read the record under it:
                # a holder that became fresh between the first
                # read and the flock (older build without a
                # guard, or a just-promoted peer that already
                # released) must not be stolen from while its
                # pid is live and heartbeat fresh.
                current = self._read_holder()
                if current and \
                        current.get("token") != self.token and \
                        not (force_stale is True
                             and self._is_stale(current)):
                    try:
                        self._funlock(guard_fh)
                    except Exception as exc:  # noqa: BLE001
                        # Close below frees the guard either
                        # way; unlock failure here is not the
                        # acquire verdict.
                        logger.debug(
                            "daemon lock unlock ignored: %s",
                            type(exc).__name__)
                    self._close_quietly(guard_fh)
                    raise AlreadyRunning(current)
                if current:
                    holder = current
                try:
                    fh = self._open_lock_file()
                except (LockUnavailable, OSError) as exc:
                    try:
                        self._funlock(guard_fh)
                    except Exception as exc:  # noqa: BLE001
                        # Close below frees the guard either
                        # way; unlock failure here is not the
                        # acquire verdict.
                        logger.debug(
                            "daemon lock unlock ignored: %s",
                            type(exc).__name__)
                    self._close_quietly(guard_fh)
                    contention = getattr(
                        exc, "contention", False) or \
                        _is_contention(exc)
                    if not contention:
                        if isinstance(exc, LockUnavailable):
                            raise
                        self.last_error = \
                            f"lock open failed: {_note(exc)}"
                        raise LockUnavailable(
                            self.last_error) from exc
                    last_exc, last_contention = exc, True
                    _sleep(_CONTENTION_DELAY_S * (attempt + 1))
                    continue
                if not self._still_linked(
                        guard_fh, self.guard_path) or \
                        not self._still_linked(fh):
                    # Replaced between open and flock: retry
                    # against the files now at the paths.
                    last_exc = LockUnavailable(
                        "lock file was replaced during acquire")
                    last_contention = False
                    try:
                        self._funlock(guard_fh)
                    except Exception:  # noqa: BLE001
                        pass  # close below frees it either way
                    self._close_quietly(guard_fh)
                    self._close_quietly(fh)
                    continue
                self._fh = fh
                self._guard_fh = guard_fh
                self._owner_pid = os.getpid()
                self.lost = False
                self.holder = {
                    "pid": os.getpid(),
                    "host": socket.gethostname()[:200],
                    "token": self.token, "started_epoch": time.time(),
                    "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    "heartbeat": time.time()}
                try:
                    self._write()
                except Exception as exc:  # noqa: BLE001
                    # Holding the guard but unable to publish
                    # the holder record: other instances
                    # cannot see who holds it. Fail closed
                    # instead of claiming a clean acquire. A
                    # sharing violation here is contention
                    # (promotion path), not an IO crash.
                    self.last_error = \
                        f"holder write failed: {_note(exc)}"
                    self.release()
                    if _is_contention(exc):
                        raise AlreadyRunning(
                            self._read_holder() or holder) from exc
                    raise LockUnavailable(self.last_error) from exc
                return dict(self.holder)
            if last_contention:
                # Still held after the bounded grace: that is
                # a live instance, by definition of the lock.
                raise AlreadyRunning(
                    self._read_holder() or holder)
            self.last_error = str(last_exc)
            raise LockUnavailable(self.last_error)

    def _write(self) -> None:
        if self._fh is None or self.holder is None:
            return
        payload = json.dumps(self.holder)
        if len(payload) > _RECORD_BYTES:
            raise ValueError("holder record exceeds fixed size")
        # One padded write, no truncate: concurrent readers
        # see the old record or the new one, never an empty
        # or half-truncated file. A sharing/lock violation
        # (a reader/scanner holding the record on Windows)
        # is retried bounded: rewriting the same payload at
        # offset 0 is idempotent, and a transient hold must
        # not fail acquire/heartbeat as a PermissionError.
        for attempt in range(_CONTENTION_ATTEMPTS):
            try:
                self._fh.seek(0)
                self._fh.write(payload.ljust(_RECORD_BYTES))
                # Normalise an oversized foreign/corrupt
                # record file (prod9-a): writing the fixed
                # record over the head left trailing junk
                # forever, so whole-file readers never
                # parsed the record again. Truncating after
                # the write (never before) keeps the
                # old-or-new reader guarantee.
                self._fh.flush()
                os.ftruncate(
                    self._fh.fileno(), _RECORD_BYTES)
                break
            except OSError as exc:
                if not _is_contention(exc) or \
                        attempt + 1 >= _CONTENTION_ATTEMPTS:
                    raise
                _sleep(_CONTENTION_DELAY_S * (attempt + 1))
        if self.last_error.startswith("holder fsync failed"):
            self.last_error = ""
        try:
            os.fsync(self._fh.fileno())
        except OSError as exc:
            # Record may not survive a crash; say so instead of
            # silently presenting a durable holder record.
            self.last_error = f"holder fsync failed: {_note(exc)}"
            logger.warning("daemon lock %s", self.last_error)

    def heartbeat(self) -> bool:
        """Refresh the holder heartbeat. True only when our
        own record at the lock path was actually updated;
        False (with last_error/lost) when not held, replaced,
        or taken over -- never clobber another holder and
        never raise into the heartbeat loop."""
        if self._forget_inherited():
            return False  # parent's lock, not ours to beat
        with self._mutex:
            if not self.held or self.holder is None:
                return False
            try:
                if not self._still_linked(self._fh) or \
                        not self._still_linked(
                            self._guard_fh, self.guard_path):
                    self.lost = True
                    self.last_error = (
                        "lock file replaced/unlinked; "
                        "single-instance lock lost")
                    logger.warning("daemon lock %s",
                                   self.last_error)
                    return False
                current = self._read_own_record()
                if current.get("token") != self.token:
                    self.lost = True
                    self.last_error = (
                        "holder record no longer ours; "
                        "single-instance lock lost")
                    logger.warning("daemon lock %s",
                                   self.last_error)
                    return False
                self.holder["heartbeat"] = time.time()
                self._write()
                return not self.last_error.startswith(
                    "holder fsync failed")
            except Exception as exc:  # noqa: BLE001
                self.last_error = \
                    f"heartbeat failed: {_note(exc)}"
                logger.warning("daemon lock %s", self.last_error)
                return False

    def release(self) -> bool:
        """Release; True only when clear+unlock+close all worked.

        Never unlinks the record or the guard: deleting a
        lock file another instance may already have open
        splits arbitration across inodes (and on Windows
        raises sharing violations while held). A sharing
        violation during clear/unlock is retried bounded,
        then recorded -- cleanup never raises, and the guard
        close still frees arbitration for promotion."""
        if self._forget_inherited():
            # Parent's lock: clearing/unlocking here would
            # steal it. Not a clean release of ours either.
            return False
        with self._mutex:
            # A direct release ends every open context's
            # ownership: a later context exit must not
            # release a successor hold acquired in
            # between (prod14-a: erasing the depth made
            # that exit read as a bare legacy exit and
            # release the successor). Inside the mutex
            # (prod15-a): converting the stack before
            # taking it raced a concurrent __enter__
            # appending an owned entry the release then
            # left standing over a hold it had ended.
            self._ctx_stack = [
                (ident, False)
                for ident, _owned in self._ctx_stack]
            if self._fh is None and self._guard_fh is None:
                # Not held because the lock was LOST is not a
                # clean release.
                return not self.lost
            ok = True
            if self._fh is not None:
                fh = self._fh
                # A record handle closed behind our back
                # cannot clear the record, and leaving our
                # fresh-heartbeat record behind would make
                # the next instance refuse a lock nobody
                # holds. Reopen the record to clear it: the
                # token check below still proves the record
                # is ours before anything is overwritten,
                # so a successor's record is never cleared.
                clear_fh = fh
                reopened = None
                try:
                    if getattr(fh, "closed", False):
                        reopened = self._open_lock_file()
                        clear_fh = reopened
                    # Only clear our own record, verified
                    # through our own handle.
                    if self._read_own_record(clear_fh).get(
                            "token") == self.token:
                        for attempt in range(
                                _CONTENTION_ATTEMPTS):
                            try:
                                clear_fh.seek(0)
                                clear_fh.write(
                                    " " * _RECORD_BYTES)
                                clear_fh.flush()
                                os.ftruncate(
                                    clear_fh.fileno(),
                                    _RECORD_BYTES)
                                break
                            except OSError as exc:
                                if not _is_contention(exc) or \
                                        attempt + 1 >= \
                                        _CONTENTION_ATTEMPTS:
                                    raise
                                _sleep(_CONTENTION_DELAY_S
                                       * (attempt + 1))
                except Exception as exc:  # noqa: BLE001
                    ok = False
                    self.last_error = \
                        f"holder clear failed: {_note(exc)}"
                    logger.warning("daemon lock %s",
                                   self.last_error)
                finally:
                    self._close_quietly(reopened)
                try:
                    fh.close()
                except Exception as exc:  # noqa: BLE001
                    self.last_error = \
                        f"lock close failed: {_note(exc)}"
                    logger.warning("daemon lock %s",
                                   self.last_error)
                    # Keep both handles (guard still locked):
                    # claiming "not held" while a handle may
                    # still hold the flock would let a
                    # re-acquire collide with ourselves. A
                    # retry of release() can finish the job.
                    return False
                self._fh = None
            if self._guard_fh is not None:
                guard_fh = self._guard_fh
                if getattr(guard_fh, "closed", False):
                    # Closed behind our back: the flock is
                    # already gone, so this was not a clean
                    # held-until-release. Cleanup below
                    # still runs; the verdict stays honest.
                    ok = False
                    self.last_error = (
                        "guard handle closed externally; "
                        "single-instance lock already lost")
                    logger.warning("daemon lock %s",
                                   self.last_error)
                for attempt in range(_CONTENTION_ATTEMPTS):
                    if getattr(guard_fh, "closed", False):
                        break  # unlock is moot once closed
                    try:
                        self._funlock(guard_fh)
                        break
                    except Exception as exc:  # noqa: BLE001
                        if not _is_contention(exc) or \
                                attempt + 1 >= \
                                _CONTENTION_ATTEMPTS:
                            ok = False
                            self.last_error = \
                                f"unlock failed: {_note(exc)}"
                            logger.warning(
                                "daemon lock %s",
                                self.last_error)
                            break
                        _sleep(_CONTENTION_DELAY_S
                               * (attempt + 1))
                try:
                    guard_fh.close()
                except Exception as exc:  # noqa: BLE001
                    self.last_error = \
                        f"lock close failed: {_note(exc)}"
                    logger.warning("daemon lock %s",
                                   self.last_error)
                    return False
                self._guard_fh = None
            self.holder = None
            self._owner_pid = None
            self.lost = False
            return ok

    def __enter__(self):
        self._forget_inherited()
        # Serialised with release/__exit__ (prod15-a):
        # checking held and appending ownership outside
        # the mutex let a concurrent release land between
        # them, leaving this context believing it was
        # protected by a hold that had already ended.
        with self._mutex:
            ident = threading.get_ident()
            if self.held:
                # Nested context, or a context over a
                # manual hold: this context did not
                # acquire, so its exit must not release.
                self._ctx_stack.append((ident, False))
                return self
            self.acquire()
            self._ctx_stack.append((ident, True))
            return self

    def __exit__(self, *exc):
        self._forget_inherited()
        with self._mutex:
            ident = threading.get_ident()
            # This thread's most recent context, wherever
            # it sits in the stack: contexts from other
            # threads are theirs to exit, in their order.
            for index in range(
                    len(self._ctx_stack) - 1, -1, -1):
                if self._ctx_stack[index][0] == ident:
                    _ident, owned = self._ctx_stack.pop(index)
                    if owned:
                        self.release()
                    return False
            if self._ctx_stack:
                # Other threads' contexts are open; this
                # thread never entered, so its exit
                # releases nothing.
                return False
        # Bare exit without a context (legacy manual
        # pairing): release as before.
        self.release()
        return False

    @property
    def held(self) -> bool:
        # Both handles are the holding proof since the
        # guard/record split: the guard flock arbitrates,
        # the record handle publishes/heartbeats the
        # holder. Either one missing or closed behind our
        # back means this instance no longer holds the
        # lock as a whole, whatever the survivor proves.
        # An inherited hold (fork) is the parent's, not
        # this process's (prod12-a).
        if self._owner_pid is not None \
                and self._owner_pid != os.getpid():
            return False
        return self._fh is not None and not getattr(
            self._fh, "closed", False) and \
            self._guard_fh is not None and not getattr(
                self._guard_fh, "closed", False)
