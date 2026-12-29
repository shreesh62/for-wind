"""Single-instance lock: one JARVIS daemon per profile, ever.

File lock (fcntl/msvcrt where available) plus a holder record
(pid, host, started, token). A second instance gets a clear
AlreadyRunning with who holds it. Stale holders (dead pid on
this host, or heartbeat older than the stale window) can be
taken over deliberately -- never silently while alive.

The flock is the arbiter; the holder record is evidence. The
record is a fixed-size space-padded JSON blob written in one
write (no truncate-then-write window where a reader sees an
empty/corrupt record), and on Windows the mandatory byte lock
sits just past the record so other instances can still read
who holds it (locking byte 0 made the record unreadable and
AlreadyRunning carried an empty holder). Unknown liveness
fails closed; a corrupt record never crashes acquire and
never proves "no holder" on its own.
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


class LockUnavailable(RuntimeError):
    """The lock file itself could not be used (permission, disk,
    vanished directory) -- distinct from another live holder, so
    callers never report 'already running' for an IO failure."""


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
        self._fh = None
        self.holder: Optional[dict] = None
        self.last_error: str = ""
        self.lost = False
        self._mutex = threading.RLock()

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
        try:
            # Read only the record, unbuffered: on Windows
            # the mandatory lock byte sits just past it, and
            # even a buffered read(_RECORD_BYTES) reads ahead
            # (8192-byte buffer) into that byte and fails
            # with a sharing violation, hiding the holder
            # entirely (AlreadyRunning with no pid).
            with open(self.path, "rb", buffering=0) as fh:
                raw = fh.read(_RECORD_BYTES).decode(
                    "utf-8", "replace")
        except FileNotFoundError:
            return {}
        except Exception as exc:  # noqa: BLE001
            # Corrupt/unreadable holder != no holder. The flock
            # is the real arbiter in acquire(), but the failure
            # is recorded so status never claims a clean read.
            self.last_error = f"holder read failed: {_note(exc)}"
            logger.warning("daemon lock %s", self.last_error)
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

    def _read_own_record(self) -> dict:
        """Read the record through our own handle: on Windows
        a separate open cannot read past our mandatory lock,
        and the record must be verified before clearing or
        heartbeating over someone else's."""
        if self._fh is None:
            return {}
        self._fh.seek(0)
        raw = self._fh.read(_RECORD_BYTES)
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", "replace")
        return self._parse_record(raw or "")

    def _is_stale(self, holder: dict) -> bool:
        if not holder:
            return True
        if _same_host(holder):
            pid = _holder_pid(holder)
            if pid is not None and pid != os.getpid() \
                    and not _pid_alive(pid):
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
        if self.path.is_symlink():
            # Following a symlink and truncating/writing the
            # target would destroy an unrelated file.
            raise LockUnavailable(
                "lock path is a symlink; refusing to follow it")
        flags = os.O_RDWR | os.O_CREAT
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        try:
            if os.name == "nt":
                fd = self._open_windows_share_delete()
            else:
                fd = os.open(self.path, flags, 0o600)
        except OSError as exc:
            self.last_error = f"lock open failed: {_note(exc)}"
            raise LockUnavailable(self.last_error) from exc
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise LockUnavailable(
                    "lock path is not a regular file")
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

    def _open_windows_share_delete(self) -> int:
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
            str(self.path),
            0x80000000 | 0x40000000,          # GENERIC_READ|WRITE
            0x00000001 | 0x00000002 | 0x00000004,  # SHARE R|W|DELETE
            None, 4,                          # OPEN_ALWAYS
            0x80,                             # FILE_ATTRIBUTE_NORMAL
            None)
        if not handle or handle == wintypes.HANDLE(-1).value:
            err = ctypes.get_last_error()
            raise OSError(err, ctypes.FormatError(err),
                          str(self.path))
        import msvcrt
        return msvcrt.open_osfhandle(handle, os.O_RDWR)

    def _flock(self, fh) -> None:
        if os.name == "nt":
            import msvcrt
            fh.seek(_RECORD_BYTES)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _funlock(self, fh) -> None:
        if os.name == "nt":
            import msvcrt
            fh.seek(_RECORD_BYTES)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)

    def _still_linked(self, fh) -> bool:
        """False when the lock file was unlinked/replaced
        under us: our flock then guards an orphan inode and
        a second instance can lock the new file, so holding
        it proves nothing."""
        try:
            mine = os.fstat(fh.fileno())
            theirs = os.stat(self.path)
        except OSError:
            return False
        return (mine.st_dev, mine.st_ino) == \
            (theirs.st_dev, theirs.st_ino)

    def acquire(self, *, force_stale: bool = True) -> dict:
        with self._mutex:
            if self.held:
                return dict(self.holder or {})
            holder = self._read_holder()
            if holder and holder.get("token") != self.token and \
                    not (force_stale is True
                         and self._is_stale(holder)):
                raise AlreadyRunning(holder)
            last_exc: Optional[BaseException] = None
            for _attempt in range(3):
                fh = self._open_lock_file()
                try:
                    self._flock(fh)
                except OSError as exc:
                    fh.close()
                    if exc.errno in (errno.EACCES, errno.EAGAIN,
                                     errno.EWOULDBLOCK,
                                     errno.EDEADLK):
                        raise AlreadyRunning(
                            self._read_holder() or holder) from exc
                    # Disk/IO failure is not a live holder.
                    self.last_error = \
                        f"lock acquire failed: {_note(exc)}"
                    raise LockUnavailable(self.last_error) from exc
                except BaseException as exc:
                    fh.close()
                    self.last_error = \
                        f"lock acquire failed: {_note(exc)}"
                    raise LockUnavailable(self.last_error) from exc
                if not self._still_linked(fh):
                    # Replaced between open and flock: retry
                    # against the file now at the path.
                    last_exc = LockUnavailable(
                        "lock file was replaced during acquire")
                    try:
                        self._funlock(fh)
                    except Exception:  # noqa: BLE001
                        pass
                    fh.close()
                    continue
                self._fh = fh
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
                    # Holding the flock but unable to publish
                    # the holder record: other instances
                    # cannot see who holds it. Fail closed
                    # instead of claiming a clean acquire.
                    self.last_error = \
                        f"holder write failed: {_note(exc)}"
                    self.release()
                    raise LockUnavailable(self.last_error) from exc
                return dict(self.holder)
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
        # or half-truncated file.
        self._fh.seek(0)
        self._fh.write(payload.ljust(_RECORD_BYTES))
        self._fh.flush()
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
        with self._mutex:
            if self._fh is None or self.holder is None:
                return False
            try:
                if not self._still_linked(self._fh):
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
        """Release; True only when clear+unlock+close all worked."""
        with self._mutex:
            if self._fh is None:
                # Not held because the lock was LOST is not a
                # clean release.
                return not self.lost
            fh = self._fh
            ok = True
            try:
                # Only clear our own record, verified through
                # our own handle (see _read_own_record).
                if self._read_own_record().get("token") == self.token:
                    fh.seek(0)
                    fh.write(" " * _RECORD_BYTES)
                    fh.flush()
            except Exception as exc:  # noqa: BLE001
                ok = False
                self.last_error = \
                    f"holder clear failed: {_note(exc)}"
                logger.warning("daemon lock %s", self.last_error)
            try:
                self._funlock(fh)
            except Exception as exc:  # noqa: BLE001
                ok = False
                self.last_error = f"unlock failed: {_note(exc)}"
                logger.warning("daemon lock %s", self.last_error)
            try:
                fh.close()
            except Exception as exc:  # noqa: BLE001
                ok = False
                self.last_error = \
                    f"lock close failed: {_note(exc)}"
                logger.warning("daemon lock %s", self.last_error)
                # Keep the handle: claiming "not held" while
                # the fd may still hold the flock would let a
                # re-acquire collide with ourselves. A retry
                # of release() can finish the job.
                return False
            self._fh = None
            self.holder = None
            self.lost = False
            return ok

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()
        return False

    @property
    def held(self) -> bool:
        # A handle closed behind our back holds no flock.
        return self._fh is not None and not getattr(
            self._fh, "closed", False)
