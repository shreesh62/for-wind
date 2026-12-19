"""Single-instance lock: one JARVIS daemon per profile, ever.

File lock (fcntl/msvcrt where available) plus a holder record
(pid, host, started, token). A second instance gets a clear
AlreadyRunning with who holds it. Stale holders (dead pid on
this host, or heartbeat older than the stale window) can be
taken over deliberately -- never silently while alive.
"""
from __future__ import annotations

import json
import os
import socket
import time
import uuid
from pathlib import Path
from typing import Optional


class AlreadyRunning(RuntimeError):
    def __init__(self, holder: dict):
        self.holder = holder
        super().__init__(
            f"JARVIS daemon already running (pid "
            f"{holder.get('pid')}, since {holder.get('started')})")


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            handle = ctypes.windll.kernel32.OpenProcess(
                0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if handle:
                ctypes.windll.kernel32.CloseHandle(handle)
                return True
            return False
        except Exception:
            return True  # unknown: assume alive, never steal
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


class SingleInstanceLock:
    def __init__(self, path: Path, *, stale_after_s: float = 120.0):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.stale_after_s = stale_after_s
        self.token = uuid.uuid4().hex
        self._fh = None
        self.holder: Optional[dict] = None

    def _read_holder(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _is_stale(self, holder: dict) -> bool:
        if not holder:
            return True
        if holder.get("host") == socket.gethostname():
            pid = int(holder.get("pid") or 0)
            if pid and pid != os.getpid() and not _pid_alive(pid):
                return True
        beat = float(holder.get("heartbeat") or
                     holder.get("started_epoch") or 0)
        # Stale heartbeat = hung holder, any host (C-C14).
        return bool(beat and time.time() - beat > self.stale_after_s)

    def acquire(self, *, force_stale: bool = True) -> dict:
        if self.held:
            return self.holder or {}
        holder = self._read_holder()
        if holder and holder.get("token") != self.token and \
                not (force_stale and self._is_stale(holder)):
            raise AlreadyRunning(holder)
        fh = open(self.path, "a+", encoding="utf-8")
        try:
            if os.name == "nt":
                import msvcrt
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(),
                            fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            raise AlreadyRunning(self._read_holder() or holder)
        self._fh = fh
        self.holder = {
            "pid": os.getpid(), "host": socket.gethostname(),
            "token": self.token, "started_epoch": time.time(),
            "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "heartbeat": time.time()}
        self._write()
        return self.holder

    def _write(self) -> None:
        if self._fh is None or self.holder is None:
            return
        self._fh.seek(0)
        self._fh.truncate()
        self._fh.write(json.dumps(self.holder))
        self._fh.flush()
        try:
            os.fsync(self._fh.fileno())
        except OSError:
            pass

    def heartbeat(self) -> None:
        if self.holder is not None:
            self.holder["heartbeat"] = time.time()
            self._write()

    def release(self) -> None:
        if self._fh is None:
            return
        try:
            # Only clear our own record.
            if self._read_holder().get("token") == self.token:
                self._fh.seek(0)
                self._fh.truncate()
                self._fh.flush()
        except Exception:
            pass
        try:
            if os.name == "nt":
                import msvcrt
                self._fh.seek(0)
                msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
        except Exception:
            pass
        self._fh.close()
        self._fh = None
        self.holder = None

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()
        return False

    @property
    def held(self) -> bool:
        return self._fh is not None
