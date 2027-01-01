"""Run51 fix-a holdouts: Windows jarvis.lock second-instance.

Windows run51 failed
test_second_instance_promotes_and_concurrent_cli with
PermissionError errno 13 on the daemon lock file while the
promoted instance held it: the mandatory byte lock sat just
past the 4096-byte holder record, inside the read-ahead
range of any buffered whole-file read, and sharing/lock
violations at the open/write/release seams could surface as
raw PermissionError instead of the already-running /
promotion path.

These holdouts simulate Windows semantics on any host by
raising PermissionError(errno 13, winerror 32/33) at the
exact seams (holder read, guard/record open, flock, record
write, clear/unlock on release, CLI queue write, ipc
sidecar open) and assert production semantics: bounded
retry, AlreadyRunning/promotion, never delete a live
holder's lock, stale recovery, promotion after release.
"""
import errno
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _win_perm(winerror=32, name="daemon.lock"):
    """PermissionError as Windows raises it for a sharing
    (32) / lock (33) violation: errno 13 + winerror."""
    exc = PermissionError(
        errno.EACCES, "The process cannot access the file "
        "because it is being used by another process", name)
    exc.winerror = winerror
    return exc


def _record(path, **overrides):
    holder = {
        "pid": os.getpid(), "host": socket.gethostname(),
        "token": "other-token", "heartbeat": time.time(),
        "started_epoch": time.time(),
        "started": "2026-12-30T00:00:00"}
    holder.update(overrides)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(holder).ljust(4096),
                    encoding="utf-8")
    return holder


# ---------------------------------------------------------- classification
@pytest.mark.parametrize("winerror,expected", [
    (32, True), (33, True), (5, False), (2, False)])
def test_contention_classification_winerror(winerror, expected):
    from friday.daemon.lock import _is_contention
    assert _is_contention(_win_perm(winerror)) is expected


def test_contention_classification_errno_only():
    from friday.daemon.lock import _is_contention
    # Simulated Windows hold without a winerror attribute.
    assert _is_contention(
        PermissionError(errno.EACCES, "held")) is True
    assert _is_contention(
        OSError(errno.ENOENT, "gone")) is False
    assert _is_contention(ValueError("nope")) is False


# ---------------------------------------------------------- record readable
def test_record_whole_file_readable_while_held(tmp_path):
    """The run51 failure: buffered whole-file read of the
    lock record while the owner holds it must return the
    holder, not PermissionError. Arbitration is on the
    guard sidecar, never a byte of the record."""
    from friday.daemon.lock import AlreadyRunning, SingleInstanceLock
    path = tmp_path / "daemon" / "daemon.lock"
    owner = SingleInstanceLock(path)
    owner.acquire()
    try:
        assert owner.guard_path.exists()
        assert owner.guard_path != path
        # Exactly what the failing test does, plus a large
        # explicit read a status tool might issue.
        record = json.loads(path.read_text(
            encoding="utf-8").strip())
        assert record["pid"] == os.getpid()
        with open(path, "rb") as fh:
            assert json.loads(
                fh.read(1 << 20).decode("utf-8"))["pid"] \
                == os.getpid()
        waiter = SingleInstanceLock(path)
        with pytest.raises(AlreadyRunning) as exc:
            waiter.acquire()
        assert exc.value.holder["pid"] == os.getpid()
        assert "already running" in str(exc.value)
        # A non-holder release/cleanup deletes nothing.
        assert waiter.release() is True
        assert path.exists() and owner.guard_path.exists()
        assert json.loads(path.read_text(
            encoding="utf-8").strip())["pid"] == os.getpid()
    finally:
        assert owner.release() is True
    # Promotion after the first instance exits/releases.
    waiter.acquire()
    try:
        assert waiter.held
        assert json.loads(path.read_text(
            encoding="utf-8").strip())["token"] == waiter.token
    finally:
        waiter.release()


# ---------------------------------------------------------- read seam
def test_holder_read_sharing_violation_retries(tmp_path,
                                                monkeypatch):
    import friday.daemon.lock as lock_mod
    from friday.daemon.lock import SingleInstanceLock
    path = tmp_path / "daemon.lock"
    _record(path, heartbeat=time.time() - 9999,
            started_epoch=time.time() - 9999)  # stale
    real_open = open
    calls = {"n": 0}

    def flaky(file, *args, **kwargs):
        if str(file) == str(path) and calls["n"] < 2:
            calls["n"] += 1
            raise _win_perm(33)
        return real_open(file, *args, **kwargs)

    sleeps = []
    monkeypatch.setattr(lock_mod, "open", flaky, raising=False)
    monkeypatch.setattr(lock_mod, "_sleep", sleeps.append)
    lock = SingleInstanceLock(path)
    lock.acquire()  # transient read hold clears; stale wins
    try:
        assert lock.held
        assert calls["n"] == 2
        assert sleeps  # bounded retry actually waited
    finally:
        lock.release()


def test_holder_read_persistent_contention_already_running(
        tmp_path, monkeypatch):
    """Record unreadable due to a live holder's lock: the
    guard flock arbitrates and the waiter gets
    AlreadyRunning, never PermissionError, and the live
    record is untouched."""
    import friday.daemon.lock as lock_mod
    from friday.daemon.lock import AlreadyRunning, SingleInstanceLock
    path = tmp_path / "daemon.lock"
    owner = SingleInstanceLock(path)
    owner.acquire()
    before = path.read_bytes()
    try:
        def held(file, *args, **kwargs):
            raise _win_perm(33)

        monkeypatch.setattr(lock_mod, "open", held,
                            raising=False)
        monkeypatch.setattr(lock_mod, "_sleep",
                            lambda _s: None)
        waiter = SingleInstanceLock(path)
        with pytest.raises(AlreadyRunning):
            waiter.acquire()
        assert waiter.held is False
    finally:
        monkeypatch.undo()
        assert path.read_bytes() == before
        owner.release()


# ---------------------------------------------------------- open/create seam
def test_guard_open_sharing_violation_retries(tmp_path,
                                              monkeypatch):
    from friday.daemon.lock import SingleInstanceLock
    path = tmp_path / "daemon.lock"
    lock = SingleInstanceLock(path)
    real_open_guard = lock._open_guard_file
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] <= 2:
            raise _win_perm(32, "daemon.lock.guard")
        return real_open_guard()

    monkeypatch.setattr(lock, "_open_guard_file", flaky)
    lock.acquire()
    try:
        assert lock.held
        assert calls["n"] == 3
    finally:
        lock.release()


def test_guard_open_persistent_contention_already_running(
        tmp_path, monkeypatch):
    """Create/open held by another instance forever (within
    the grace): AlreadyRunning after bounded attempts, and
    neither the record nor the guard is deleted."""
    import friday.daemon.lock as lock_mod
    from friday.daemon.lock import AlreadyRunning, SingleInstanceLock
    path = tmp_path / "daemon.lock"
    holder = _record(path, heartbeat=time.time() - 9999,
                     started_epoch=time.time() - 9999)
    guard = path.with_name(path.name + ".guard")
    guard.write_bytes(b"\0")
    lock = SingleInstanceLock(path)
    calls = {"n": 0}

    def held():
        calls["n"] += 1
        raise _win_perm(32, "daemon.lock.guard")

    sleeps = []
    monkeypatch.setattr(lock, "_open_guard_file", held)
    monkeypatch.setattr(lock_mod, "_sleep", sleeps.append)
    with pytest.raises(AlreadyRunning) as exc:
        lock.acquire()
    assert exc.value.holder["pid"] == holder["pid"]
    assert calls["n"] == lock_mod._CONTENTION_ATTEMPTS + 2
    assert sum(sleeps) < 5.0  # bounded grace, not a hang
    assert path.exists() and guard.exists()
    assert json.loads(path.read_text(
        encoding="utf-8").strip())["token"] == "other-token"


def test_record_open_sharing_violation_retries(tmp_path,
                                               monkeypatch):
    from friday.daemon.lock import SingleInstanceLock
    path = tmp_path / "daemon.lock"
    lock = SingleInstanceLock(path)
    real_open_record = lock._open_lock_file
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise _win_perm(32)
        return real_open_record()

    monkeypatch.setattr(lock, "_open_lock_file", flaky)
    lock.acquire()
    try:
        assert lock.held
        assert calls["n"] == 2
    finally:
        lock.release()


def test_flock_lock_violation_is_already_running(tmp_path,
                                                 monkeypatch):
    from friday.daemon.lock import AlreadyRunning, SingleInstanceLock
    path = tmp_path / "daemon.lock"
    holder = _record(path, heartbeat=time.time() - 9999,
                     started_epoch=time.time() - 9999)
    lock = SingleInstanceLock(path)

    def held(_fh):
        raise _win_perm(33, "daemon.lock.guard")

    monkeypatch.setattr(lock, "_flock", held)
    with pytest.raises(AlreadyRunning) as exc:
        lock.acquire()
    assert exc.value.holder["pid"] == holder["pid"]
    assert lock.held is False


# ---------------------------------------------------------- write seam
class _FlakyWriter:
    """Delegating record handle whose write raises a
    Windows lock violation a bounded number of times."""

    def __init__(self, real, failures):
        self._real = real
        self._failures = failures
        self.closed = False

    def seek(self, *args):
        return self._real.seek(*args)

    def read(self, *args):
        return self._real.read(*args)

    def write(self, data):
        if self._failures > 0:
            self._failures -= 1
            raise _win_perm(33)
        return self._real.write(data)

    def flush(self):
        return self._real.flush()

    def fileno(self):
        return self._real.fileno()

    def close(self):
        self.closed = True
        return self._real.close()


def test_record_write_sharing_violation_retries(tmp_path,
                                                monkeypatch):
    import friday.daemon.lock as lock_mod
    from friday.daemon.lock import SingleInstanceLock
    lock = SingleInstanceLock(tmp_path / "daemon.lock")
    lock.acquire()
    monkeypatch.setattr(lock_mod, "_sleep", lambda _s: None)
    lock._fh = _FlakyWriter(lock._fh, failures=2)
    try:
        assert lock.heartbeat() is True
    finally:
        lock.release()


def test_record_write_persistent_contention_promotion_path(
        tmp_path, monkeypatch):
    """Write/create held during acquire: AlreadyRunning
    (promotion retries later), guard freed, record kept."""
    from friday.daemon.lock import AlreadyRunning, SingleInstanceLock
    path = tmp_path / "daemon.lock"
    lock = SingleInstanceLock(path)

    def held_write():
        raise _win_perm(32)

    monkeypatch.setattr(lock, "_write", held_write)
    with pytest.raises(AlreadyRunning):
        lock.acquire()
    assert lock.held is False
    monkeypatch.undo()
    # Guard was freed: a fresh instance can promote now.
    other = SingleInstanceLock(path)
    other.acquire()
    other.release()


# ---------------------------------------------------------- cleanup/release
def test_release_clear_sharing_violation_retries(tmp_path,
                                                 monkeypatch):
    import friday.daemon.lock as lock_mod
    from friday.daemon.lock import SingleInstanceLock
    path = tmp_path / "daemon.lock"
    lock = SingleInstanceLock(path)
    lock.acquire()
    monkeypatch.setattr(lock_mod, "_sleep", lambda _s: None)
    lock._fh = _FlakyWriter(lock._fh, failures=2)
    assert lock.release() is True
    assert path.read_text(encoding="utf-8").strip() == ""
    assert path.exists()  # cleared, never unlinked
    assert lock.guard_path.exists()


def test_release_persistent_contention_never_crashes(
        tmp_path, monkeypatch):
    import friday.daemon.lock as lock_mod
    from friday.daemon.lock import SingleInstanceLock
    path = tmp_path / "daemon.lock"
    lock = SingleInstanceLock(path)
    lock.acquire()
    monkeypatch.setattr(lock_mod, "_sleep", lambda _s: None)
    lock._fh = _FlakyWriter(lock._fh, failures=999)
    # Clear keeps hitting the lock violation: release
    # reports False honestly, does not raise, and still
    # frees the guard so promotion is possible once the
    # record goes stale.
    assert lock.release() is False
    assert lock.held is False
    assert "holder clear failed" in lock.last_error
    _record(path, heartbeat=time.time() - 9999,
            started_epoch=time.time() - 9999)
    other = SingleInstanceLock(path)
    other.acquire()
    other.release()


def test_release_unlock_sharing_violation_retries(tmp_path,
                                                  monkeypatch):
    import friday.daemon.lock as lock_mod
    from friday.daemon.lock import SingleInstanceLock
    lock = SingleInstanceLock(tmp_path / "daemon.lock")
    lock.acquire()
    real_funlock = lock._funlock
    calls = {"n": 0}

    def flaky(fh):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise _win_perm(33, "daemon.lock.guard")
        return real_funlock(fh)

    monkeypatch.setattr(lock_mod, "_sleep", lambda _s: None)
    monkeypatch.setattr(lock, "_funlock", flaky)
    assert lock.release() is True
    assert calls["n"] == 3


# ---------------------------------------------------------- stale / promotion
def test_stale_dead_pid_and_stale_heartbeat_recover(tmp_path):
    from friday.daemon.lock import SingleInstanceLock
    # Dead pid, fresh heartbeat (kill -9 shape).
    proc = subprocess.Popen(
        [sys.executable, "-c", "pass"])
    proc.wait(timeout=30)
    path = tmp_path / "daemon.lock"
    _record(path, pid=proc.pid)
    lock = SingleInstanceLock(path)
    lock.acquire()
    lock.release()
    # Live pid, heartbeat far past the stale window.
    _record(path, heartbeat=time.time() - 9999,
            started_epoch=time.time() - 9999)
    lock2 = SingleInstanceLock(path)
    lock2.acquire()
    lock2.release()


def test_promotion_after_owner_process_killed(tmp_path):
    """Real cross-process shape of the failing test: owner
    holds the lock, waiter is refused, owner is killed
    (no cleanup), waiter promotes and the record is its."""
    from friday.daemon.lock import AlreadyRunning, SingleInstanceLock
    path = tmp_path / "daemon" / "daemon.lock"
    path.parent.mkdir(parents=True)
    script = (
        "import sys, time\n"
        "from pathlib import Path\n"
        "from friday.daemon.lock import SingleInstanceLock\n"
        "lock = SingleInstanceLock(Path(sys.argv[1]))\n"
        "lock.acquire()\n"
        "print('ready', flush=True)\n"
        "time.sleep(120)\n")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT)
    owner = subprocess.Popen(
        [sys.executable, "-c", script, str(path)],
        cwd=str(ROOT), env=env, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True,
        encoding="utf-8", errors="replace")
    try:
        assert owner.stdout.readline().strip() == "ready"
        waiter = SingleInstanceLock(path)
        with pytest.raises(AlreadyRunning) as exc:
            waiter.acquire()
        assert exc.value.holder["pid"] == owner.pid
        # Whole-file read while the other process holds it.
        assert json.loads(path.read_text(
            encoding="utf-8").strip())["pid"] == owner.pid
        owner.kill()
        owner.wait(timeout=30)
        deadline = time.time() + 30
        while True:
            try:
                waiter.acquire()
                break
            except AlreadyRunning:
                if time.time() > deadline:
                    raise
                time.sleep(0.2)
        try:
            assert json.loads(path.read_text(
                encoding="utf-8").strip())["pid"] == os.getpid()
        finally:
            waiter.release()
    finally:
        if owner.poll() is None:
            owner.kill()
            owner.wait(timeout=30)


def test_guard_replaced_detected_on_heartbeat(tmp_path):
    from friday.daemon.lock import SingleInstanceLock
    lock = SingleInstanceLock(tmp_path / "daemon.lock")
    lock.acquire()
    try:
        lock.guard_path.unlink()
        lock.guard_path.write_bytes(b"\0")
        assert lock.heartbeat() is False
        assert lock.lost is True
    finally:
        lock.release()


# ---------------------------------------------------------- concurrent CLI
def test_concurrent_cli_while_lock_held(tmp_path):
    """CLI kill+pause queue while the owner holds the
    instance lock: both land, owner record untouched."""
    from friday.daemon.core import write_control_request
    from friday.daemon.lock import SingleInstanceLock
    state_dir = tmp_path / "profiles" / "default" / "daemon"
    owner = SingleInstanceLock(state_dir / "daemon.lock")
    owner.acquire()
    before = (state_dir / "daemon.lock").read_bytes()
    results, errors = {}, {}

    def queue(action):
        try:
            results[action] = write_control_request(
                state_dir, action, source="cli")
        except Exception as exc:  # noqa: BLE001
            errors[action] = exc

    try:
        threads = [threading.Thread(target=queue, args=(a,))
                   for a in ("kill", "pause")]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        assert not errors
        assert results["kill"] != results["pause"]
        for queued in results.values():
            assert queued.is_file()
        assert (state_dir / "daemon.lock").read_bytes() \
            == before
    finally:
        owner.release()


def test_cli_queue_sharing_violation_retries(tmp_path,
                                             monkeypatch):
    import friday.daemon.core as core
    state_dir = tmp_path / "daemon"
    real_write = core._atomic_write_json
    calls = {"n": 0}

    def flaky(path, data):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise _win_perm(32, path.name)
        return real_write(path, data)

    monkeypatch.setattr(core, "_atomic_write_json", flaky)
    monkeypatch.setattr(core.time, "sleep", lambda _s: None)
    queued = core.write_control_request(
        state_dir, "pause", source="cli")
    assert queued.is_file()
    # Exactly one command file: retries never duplicate.
    assert len(list((state_dir / "control.d").glob(
        "*.json"))) == 1


def test_cli_main_queues_while_owner_holds_lock(tmp_path):
    from friday.daemon.__main__ import main
    from friday.daemon.lock import SingleInstanceLock
    profile = tmp_path / "profiles" / "default"
    state_dir = profile / "daemon"
    owner = SingleInstanceLock(state_dir / "daemon.lock")
    owner.acquire()
    try:
        (state_dir / "heartbeat.json").write_text(json.dumps({
            "pid": os.getpid(), "state": "running",
            "heartbeat_at": time.time()}), encoding="utf-8")
        assert main(["kill", "--profile-dir",
                     str(profile)]) == 0
        assert main(["pause", "--profile-dir",
                     str(profile)]) == 0
        queued = list((state_dir / "control.d").glob("*.json"))
        assert len(queued) == 2
    finally:
        owner.release()


# ---------------------------------------------------------- ipc sidecar seam
def test_ipc_sidecar_open_sharing_violation_retries(
        tmp_path, monkeypatch):
    import friday.atomic_io as atomic
    target = tmp_path / "state.json"
    target.write_text("{}", encoding="utf-8")
    real_open = os.open
    calls = {"n": 0}

    def flaky(path, flags, mode=0o777, **kwargs):
        if str(path).endswith(".lock") and calls["n"] < 2:
            calls["n"] += 1
            raise _win_perm(32, Path(path).name)
        return real_open(path, flags, mode, **kwargs)

    monkeypatch.setattr(atomic.os, "open", flaky)
    monkeypatch.setattr(atomic, "_sleep", lambda _s: None)
    with atomic.interprocess_lock(target, timeout_s=5):
        pass
    assert calls["n"] == 2


def test_ipc_sidecar_open_persistent_contention_times_out(
        tmp_path, monkeypatch):
    """Held sidecar open: honest TimeoutError within the
    lock budget, never a raw PermissionError crash."""
    import friday.atomic_io as atomic
    target = tmp_path / "state.json"
    target.write_text("{}", encoding="utf-8")
    real_open = os.open

    def held(path, flags, mode=0o777, **kwargs):
        if str(path).endswith(".lock"):
            raise _win_perm(33, Path(path).name)
        return real_open(path, flags, mode, **kwargs)

    monkeypatch.setattr(atomic.os, "open", held)
    with pytest.raises(TimeoutError):
        with atomic.interprocess_lock(target, timeout_s=0.3):
            pass


# ---------------------------------------------------------- server seam
def test_server_lock_error_is_second_instance_path(
        tmp_path, monkeypatch):
    """Owner holds the profile lock: the server pre-guard
    reports already-running (degraded + promotion), and a
    lock IO failure likewise yields an error the caller
    treats as second-instance instead of double-attaching
    or crashing."""
    from friday.api.server import _acquire_instance_lock
    from friday.daemon.lock import SingleInstanceLock
    profile = tmp_path / "profiles" / "default"
    (profile / "daemon").mkdir(parents=True)
    (profile / "profile.toml").write_text(
        'name = "default"\n', encoding="utf-8")
    monkeypatch.setenv("JARVIS_PROFILE_DIR", str(profile))
    monkeypatch.delenv("JARVIS_DRY_RUN", raising=False)
    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    owner = SingleInstanceLock(
        profile / "daemon" / "daemon.lock")
    owner.acquire()
    try:
        lock, error, _notices = _acquire_instance_lock()
        assert lock is None
        assert "already running" in error
    finally:
        owner.release()
    lock, error, _notices = _acquire_instance_lock()
    try:
        assert error == ""
        assert lock is not None and lock.held
    finally:
        if lock is not None:
            lock.release()
