"""Superv24 unseen holdouts: supervisor / lock / autostart.

General mechanisms only: fail-closed unknowns, bounded and
redacted diagnostics, verified end states, no duplicate or
orphaned children, holder-record integrity, and autostart
claims only after verification. Windows/macOS paths are
fake-tested only; no real scheduler is touched.
"""
import json
import os
import socket
import threading
import time
from unittest import mock

import pytest


def wait_for(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


# --------------------------------------------------------------- lock
def test_lock_corrupt_holder_field_types_never_crash(tmp_path):
    from friday.daemon.lock import SingleInstanceLock
    path = tmp_path / "d.lock"
    path.write_text(json.dumps({
        "pid": "not-a-pid", "host": 12345, "token": "old",
        "heartbeat": "soon", "started_epoch": [1, 2]}),
        encoding="utf-8")
    lock = SingleInstanceLock(path)
    lock.acquire()  # flock is free; corrupt evidence != crash
    assert lock.held
    lock.release()


def test_lock_future_heartbeat_is_not_never_stale(tmp_path):
    from friday.daemon.lock import SingleInstanceLock
    path = tmp_path / "d.lock"
    path.write_text(json.dumps({
        "pid": 1, "host": socket.gethostname(), "token": "old",
        "heartbeat": time.time() + 999999}), encoding="utf-8")
    lock = SingleInstanceLock(path)
    lock.acquire()  # attempt allowed; flock arbitrates
    assert lock.held
    lock.release()


@pytest.mark.parametrize("bad", [float("nan"), 0, -5, "x", True])
def test_lock_stale_window_sanitised(tmp_path, bad):
    from friday.daemon.lock import SingleInstanceLock
    lock = SingleInstanceLock(tmp_path / "d.lock",
                              stale_after_s=bad)
    assert lock.stale_after_s == 120.0


def test_lock_symlink_refused_target_untouched(tmp_path):
    from friday.daemon.lock import LockUnavailable, SingleInstanceLock
    target = tmp_path / "precious.txt"
    target.write_text("do not truncate", encoding="utf-8")
    path = tmp_path / "d.lock"
    path.symlink_to(target)
    with pytest.raises(LockUnavailable):
        SingleInstanceLock(path).acquire()
    assert target.read_text(encoding="utf-8") == "do not truncate"


def test_lock_parent_is_file_typed_error(tmp_path):
    from friday.daemon.lock import LockUnavailable, SingleInstanceLock
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(LockUnavailable):
        SingleInstanceLock(blocker / "d.lock")


def test_lock_clean_release_leaves_no_error(tmp_path):
    from friday.daemon.lock import SingleInstanceLock
    path = tmp_path / "d.lock"
    first = SingleInstanceLock(path)
    first.acquire()
    assert first.release()
    second = SingleInstanceLock(path)
    second.acquire()
    assert second.last_error == ""
    second.release()


def test_lock_record_fixed_size_and_private(tmp_path):
    from friday.daemon.lock import SingleInstanceLock
    path = tmp_path / "d.lock"
    lock = SingleInstanceLock(path)
    lock.acquire()
    try:
        assert path.stat().st_size >= 4096
        if os.name != "nt":
            assert path.stat().st_mode & 0o777 == 0o600
        # Record bytes only, unbuffered: the Windows
        # mandatory lock byte past the record makes a
        # whole-file read fail, and a buffered read(4096)
        # reads ahead into that byte and fails too.
        with open(path, "rb", buffering=0) as fh:
            holder = json.loads(fh.read(4096).decode("utf-8"))
        assert holder["token"] == lock.token
    finally:
        lock.release()


def test_lock_holder_read_is_unbuffered(tmp_path):
    # Simulated Windows mandatory-lock semantics on any host:
    # a buffered read of the 4096-byte record reads ahead
    # into the lock byte past it and fails, so the holder
    # read must be unbuffered or AlreadyRunning loses the pid.
    from friday.daemon.lock import AlreadyRunning, SingleInstanceLock
    path = tmp_path / "d.lock"
    first = SingleInstanceLock(path)
    first.acquire()
    try:
        real_open = open
        buffering = []

        def spy(file, *args, **kwargs):
            buffering.append(kwargs.get("buffering"))
            return real_open(file, *args, **kwargs)

        second = SingleInstanceLock(path)
        with mock.patch("builtins.open", spy):
            with pytest.raises(AlreadyRunning) as exc:
                second.acquire()
        assert exc.value.holder["pid"] == os.getpid()
        assert buffering == [0]
    finally:
        first.release()


def test_lock_heartbeat_truthful_and_never_clobbers(tmp_path):
    from friday.daemon.lock import SingleInstanceLock
    path = tmp_path / "d.lock"
    lock = SingleInstanceLock(path)
    assert lock.heartbeat() is False  # not held
    lock.acquire()
    assert lock.heartbeat() is True
    # Another holder's record appears at the path: heartbeat
    # must report the loss, not overwrite it.
    path.write_text(json.dumps({"token": "someone-else",
                                "pid": 4242}), encoding="utf-8")
    assert lock.heartbeat() is False
    assert lock.lost is True
    assert json.loads(path.read_text(
        encoding="utf-8"))["token"] == "someone-else"
    lock.release()
    assert lock.heartbeat() is False


def test_lock_replaced_file_detected_on_heartbeat(tmp_path):
    from friday.daemon.lock import SingleInstanceLock
    path = tmp_path / "d.lock"
    lock = SingleInstanceLock(path)
    lock.acquire()
    path.unlink()
    path.write_text("{}", encoding="utf-8")
    assert lock.heartbeat() is False
    assert lock.lost is True
    lock.release()


def test_lock_release_only_clears_own_record(tmp_path):
    from friday.daemon.lock import SingleInstanceLock
    path = tmp_path / "d.lock"
    lock = SingleInstanceLock(path)
    lock.acquire()
    path.write_text(json.dumps({"token": "other", "pid": 7}),
                    encoding="utf-8")
    lock.release()
    assert json.loads(path.read_text(
        encoding="utf-8"))["token"] == "other"


def test_pid_alive_unknowns_fail_closed():
    from friday.daemon.lock import _pid_alive
    assert _pid_alive(10 ** 30) is False   # cannot be live
    assert _pid_alive("1234") is True      # unknown != dead
    assert _pid_alive(None) is True
    assert _pid_alive(os.getpid()) is True


def test_lock_live_holder_fresh_heartbeat_refused(tmp_path):
    from friday.daemon.lock import AlreadyRunning, SingleInstanceLock
    path = tmp_path / "d.lock"
    path.write_text(json.dumps({
        "pid": os.getpid(), "host": socket.gethostname().upper(),
        "token": "other", "heartbeat": time.time()}),
        encoding="utf-8")
    with pytest.raises(AlreadyRunning):
        SingleInstanceLock(path).acquire()


# --------------------------------------------------------- loop supervisor
def test_loop_duplicate_add_while_running_refused():
    from friday.daemon.supervisor import LoopSupervisor
    sup = LoopSupervisor()
    sup.add("x", lambda: None, 60)
    sup.start(first_tick_delay=False)
    try:
        with pytest.raises(ValueError):
            sup.add("x", lambda: None, 60)
    finally:
        sup.stop()


def test_loop_added_to_running_supervisor_starts():
    from friday.daemon.supervisor import LoopSupervisor
    calls = []
    sup = LoopSupervisor()
    sup.add("first", lambda: None, 60)
    sup.start(first_tick_delay=False)
    try:
        sup.add("late", lambda: calls.append(1), 60)
        assert wait_for(lambda: calls)
    finally:
        sup.stop()


def test_loop_sleeper_is_honoured():
    from friday.daemon.supervisor import LoopSupervisor
    delays = []
    calls = []

    def fn():
        calls.append(1)
        if len(calls) >= 3:
            sup._stop.set()
    sup = LoopSupervisor(sleeper=delays.append)
    sup.add("x", fn, 30)
    sup.start(first_tick_delay=False)
    assert wait_for(lambda: len(calls) >= 3)
    sup.stop()
    assert delays and all(d == 30 for d in delays)


def test_loop_base_exception_marks_tripped_not_running():
    from friday.daemon.supervisor import LoopSupervisor

    def fn():
        raise SystemExit(3)
    sup = LoopSupervisor()
    loop = sup.add("x", fn, 60)
    sup.start(first_tick_delay=False)
    assert wait_for(lambda: loop.state == "tripped")
    assert "SystemExit" in loop.last_error
    sup.stop()


def test_loop_broken_sleeper_marks_tripped():
    from friday.daemon.supervisor import LoopSupervisor

    def bad_sleeper(_seconds):
        raise RuntimeError("clock broke")
    sup = LoopSupervisor(sleeper=bad_sleeper)
    loop = sup.add("x", lambda: (_ for _ in ()).throw(
        RuntimeError("fn broke")), 60)
    sup.start(first_tick_delay=False)
    assert wait_for(lambda: loop.state == "tripped")
    assert "clock broke" in loop.last_error
    sup.stop()


def test_loop_failure_after_stable_run_clears_window():
    from friday.daemon.supervisor import LoopSupervisor, RestartPolicy
    now = [1000.0]
    runs = [0]

    def fn():
        runs[0] += 1
        if runs[0] == 2:
            now[0] += 20  # ran healthy past stable_after
        raise RuntimeError("boom")
    sup = LoopSupervisor(clock=lambda: now[0],
                         sleeper=lambda s: None)
    loop = sup.add("x", fn, 60, policy=RestartPolicy(
        initial_backoff_s=0.01, max_backoff_s=0.01,
        max_restarts=1, window_s=600, stable_after_s=10))
    sup.start(first_tick_delay=False)
    # 1st failure counted, 2nd after stable run clears the
    # window, 3rd immediate failure trips: 3 runs total.
    assert wait_for(lambda: loop.state == "tripped")
    assert runs[0] == 3
    sup.stop()


def test_loop_failure_during_stop_is_not_a_restart():
    from friday.daemon.supervisor import LoopSupervisor, RestartPolicy
    sup = LoopSupervisor()

    def fn():
        sup._stop.set()
        raise RuntimeError("shutdown noise")
    loop = sup.add("x", fn, 60, policy=RestartPolicy(
        initial_backoff_s=0.01, max_restarts=0))
    sup.start(first_tick_delay=False)
    assert wait_for(lambda: loop.state == "stopped")
    assert loop.restarts == 0
    sup.stop()


def test_policy_copied_and_stable_floor():
    from friday.daemon.supervisor import LoopSupervisor, RestartPolicy
    policy = RestartPolicy(initial_backoff_s=0, stable_after_s=0)
    sup = LoopSupervisor()
    loop = sup.add("x", lambda: None, 60, policy=policy)
    assert policy.initial_backoff_s == 0      # caller untouched
    assert loop.policy is not policy
    assert loop.policy.stable_after_s == 120.0
    policy.max_restarts = 999                  # later edits inert
    assert loop.policy.max_restarts == 5


def test_loop_backoff_jitter_bounded_below_nominal():
    from friday.daemon.supervisor import LoopSupervisor, RestartPolicy
    delays = []
    sup = LoopSupervisor(sleeper=delays.append, rng=lambda: 0.0)
    loop = sup.add("x", lambda: (_ for _ in ()).throw(
        RuntimeError("boom")), 60, policy=RestartPolicy(
            initial_backoff_s=2, max_backoff_s=2, max_restarts=0))
    sup.start(first_tick_delay=False)
    assert wait_for(lambda: loop.state == "tripped")
    sup.stop()
    assert delays == [] or delays[0] <= 2  # tripped: no wait
    # Direct jitter contract via a restart that does wait:
    delays.clear()
    sup2 = LoopSupervisor(sleeper=delays.append, rng=lambda: 0.0)
    calls = [0]

    def flaky():
        calls[0] += 1
        if calls[0] == 1:
            raise RuntimeError("once")
        sup2._stop.set()
    sup2.add("y", flaky, 60, policy=RestartPolicy(
        initial_backoff_s=2, max_backoff_s=8, max_restarts=5))
    sup2.start(first_tick_delay=False)
    assert wait_for(lambda: calls[0] >= 2)
    sup2.stop()
    assert delays[0] == 1.0  # half of nominal at rng=0


def test_loop_error_redacted_and_bounded():
    from friday.daemon.supervisor import LoopSupervisor, RestartPolicy
    sup = LoopSupervisor(sleeper=lambda s: None)
    loop = sup.add("x", lambda: (_ for _ in ()).throw(
        RuntimeError("password=hunter2secret " + "x" * 5000)),
        60, policy=RestartPolicy(max_restarts=0))
    sup.start(first_tick_delay=False)
    assert wait_for(lambda: loop.state == "tripped")
    sup.stop()
    assert "hunter2secret" not in loop.last_error
    assert len(loop.last_error) <= 301
    assert loop.next_run is None


def test_loop_start_revives_tripped_with_cleared_window():
    from friday.daemon.supervisor import LoopSupervisor, RestartPolicy
    mode = {"fail": True}
    calls = [0]

    def fn():
        calls[0] += 1
        if mode["fail"]:
            raise RuntimeError("boom")
        sup._stop.set()
    sup = LoopSupervisor(sleeper=lambda s: None)
    loop = sup.add("x", fn, 60, policy=RestartPolicy(
        initial_backoff_s=0.01, max_backoff_s=0.01,
        max_restarts=1, window_s=600))
    sup.start(first_tick_delay=False)
    assert wait_for(lambda: loop.state == "tripped")
    sup.stop()
    # Revive: one failure must not instantly re-trip from the
    # stale window; the following success ends the loop.
    script = iter([True, False])
    mode["fail"] = True

    def fn2():
        if next(script):
            raise RuntimeError("once more")
        sup._stop.set()
    loop.fn = fn2
    sup.start(first_tick_delay=False)
    assert wait_for(lambda: loop.state == "stopped")
    sup.stop()
    assert loop.state == "stopped"


def test_loop_stop_reports_hung_truthfully():
    from friday.daemon.supervisor import LoopSupervisor
    release = threading.Event()
    sup = LoopSupervisor()
    loop = sup.add("x", lambda: release.wait(10), 60)
    sup.start(first_tick_delay=False)
    assert wait_for(lambda: loop.state == "running")
    assert sup.stop(timeout=0.2) is False
    assert loop.state == "hung"
    release.set()
    assert wait_for(lambda: not sup.running)


def test_loop_add_validation():
    from friday.daemon.supervisor import LoopSupervisor
    sup = LoopSupervisor()
    with pytest.raises(ValueError):
        sup.add("", lambda: None, 60)
    with pytest.raises(ValueError):
        sup.add("x", "not-callable", 60)


# ------------------------------------------------------ process supervisor
class FakeProc:
    def __init__(self, codes, counter=None):
        self.codes = list(codes)
        self.counter = counter if counter is not None else {"n": 0}
        self.pid = 4242
        self._code = None
        self.terminated = False

    def wait(self, timeout=None):
        idx = min(self.counter["n"], len(self.codes) - 1)
        self.counter["n"] += 1
        self._code = self.codes[idx]
        return self._code

    def poll(self):
        return self._code

    def terminate(self):
        self.terminated = True
        self._code = -15

    def kill(self):
        self._code = -9


# --------------------------------------------------------------- autostart
@pytest.mark.parametrize("kwargs", [
    {"wake_to_run": "false"},
    {"run_on_battery": 1},
    {"delay_s": 1.5},
    {"delay_s": True},
    {"command": None},
    {"command": 42},
    {"description": None},
    {"task_name": "folder/task"},
    {"task_name": "folder\\task"},
    {"task_name": " leading"},
    {"task_name": "trailing."},
    {"task_name": "-flag"},
    {"task_name": "bad\x01name"},
    {"command": 'C:\\"quoted"\\daemon.exe'},
    {"description": "lone surrogate \ud800"},
])
def test_autostart_spec_type_and_name_validation(kwargs):
    from friday.daemon.autostart import AutostartSpec, task_xml
    spec = AutostartSpec(command=kwargs.pop("command", "x"),
                         **kwargs)
    with pytest.raises(ValueError):
        task_xml(spec)


def test_autostart_install_unverified_is_not_installed(tmp_path):
    from friday.daemon.autostart import AutostartManager, default_spec

    def runner(argv):
        if "/Create" in argv:
            return 0, "SUCCESS"
        return 1, "ERROR: task not found"
    manager = AutostartManager(runner=runner, platform_name="win32")
    result = manager.install(default_spec(tmp_path),
                             tmp_path / "task.xml")
    assert result["installed"] is False
    assert "not verified" in result["detail"]


def test_autostart_install_runner_failure_is_result(tmp_path):
    from friday.daemon.autostart import AutostartManager, default_spec

    def runner(argv):
        raise TimeoutError("schtasks hung")
    manager = AutostartManager(runner=runner, platform_name="win32")
    result = manager.install(default_spec(tmp_path),
                             tmp_path / "task.xml")
    assert result["installed"] is False
    assert "TimeoutError" in result["detail"]


def test_autostart_runner_junk_result_fails_closed(tmp_path):
    from friday.daemon.autostart import AutostartManager, default_spec
    manager = AutostartManager(runner=lambda argv: None,
                               platform_name="win32")
    result = manager.install(default_spec(tmp_path),
                             tmp_path / "task.xml")
    assert result["installed"] is False
    assert manager.status()["installed"] is False


def test_autostart_non_windows_install_writes_nothing(tmp_path):
    from friday.daemon.autostart import AutostartManager, default_spec
    manager = AutostartManager(platform_name="linux")
    xml_path = tmp_path / "sub" / "task.xml"
    with pytest.raises(RuntimeError):
        manager.install(default_spec(tmp_path), xml_path)
    assert not xml_path.exists()
    assert not (tmp_path / "sub").exists()


def test_autostart_invalid_spec_creates_nothing(tmp_path):
    from friday.daemon.autostart import (
        AutostartManager, AutostartSpec)
    manager = AutostartManager(runner=lambda argv: (0, "ok"),
                               platform_name="win32")
    xml_path = tmp_path / "sub" / "task.xml"
    with pytest.raises(ValueError):
        manager.install(AutostartSpec(command="x", delay_s=-1),
                        xml_path)
    assert not (tmp_path / "sub").exists()


def test_autostart_uninstall_absent_is_idempotent():
    from friday.daemon.autostart import AutostartManager
    calls = []

    def runner(argv):
        calls.append(argv)
        return 1, "ERROR: The system cannot find the file specified."
    manager = AutostartManager(runner=runner, platform_name="win32")
    result = manager.uninstall()
    assert result["uninstalled"] is True
    assert "not present" in result["detail"]
    assert all("/Delete" not in argv for argv in calls)


def test_autostart_uninstall_non_windows_honest_dict():
    from friday.daemon.autostart import AutostartManager
    manager = AutostartManager(platform_name="darwin")
    result = manager.uninstall()
    assert result["uninstalled"] is False
    assert "Windows-only" in result["detail"]


def test_autostart_status_disabled_and_unknown():
    from friday.daemon.autostart import AutostartManager
    manager = AutostartManager(
        runner=lambda argv: (0, "TaskName: \\JARVIS Daemon\n"
                                "Status: Disabled\n"),
        platform_name="win32")
    status = manager.status()
    assert status["installed"] is True
    assert status["enabled"] is False
    assert status["state"] == "Disabled"

    def boom(argv):
        raise TimeoutError("query hung")
    manager = AutostartManager(runner=boom, platform_name="win32")
    status = manager.status()
    assert status["installed"] is False
    assert status["unknown"] is True


def test_autostart_install_symlink_xml_target_untouched(tmp_path):
    from friday.daemon.autostart import AutostartManager, default_spec
    target = tmp_path / "precious.txt"
    target.write_text("keep me", encoding="utf-8")
    xml_path = tmp_path / "task.xml"
    xml_path.symlink_to(target)
    # Fake schtasks must answer the verification query in
    # LIST shape; a bare "ok" verifies no task (strict
    # install verification is pinned elsewhere).
    def runner(argv):
        if "/Query" in argv:
            return 0, "TaskName: \\JARVIS Daemon\nStatus: Ready\n"
        return 0, "SUCCESS"
    manager = AutostartManager(runner=runner,
                               platform_name="win32")
    result = manager.install(default_spec(tmp_path), xml_path)
    assert result["installed"] is True
    assert target.read_text(encoding="utf-8") == "keep me"
    assert not xml_path.is_symlink()
    assert "LogonTrigger" in xml_path.read_text(encoding="utf-16")


def test_autostart_xml_unicode_and_spaces_round_trip():
    import xml.etree.ElementTree as ET
    from friday.daemon.autostart import AutostartSpec, task_xml
    spec = AutostartSpec(
        command="C:\\Users\\Shreesh K\\जर्विस daemon.exe",
        arguments="run", working_dir="C:\\Users\\Shreesh K",
        task_name="माझा Daemon Ü")
    root = ET.fromstring(task_xml(spec))
    ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
    assert root.find(".//t:Command", ns).text == spec.command
    assert root.find(".//t:URI", ns).text == "\\माझा Daemon Ü"


def test_autostart_install_unwritable_xml_path_is_result(tmp_path):
    from friday.daemon.autostart import AutostartManager, default_spec
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    manager = AutostartManager(runner=lambda argv: (0, "ok"),
                               platform_name="win32")
    result = manager.install(default_spec(tmp_path),
                             blocker / "task.xml")
    assert result["installed"] is False
    assert "XML write failed" in result["detail"]
