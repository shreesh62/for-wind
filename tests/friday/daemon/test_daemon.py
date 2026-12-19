"""Background daemon: lock, heartbeat, loops, watchers, idle
budgets, supervisor crash restart, rotating redacted logs,
autostart generation, control file, tray/orb status."""
import json
import os
import time
from pathlib import Path

import pytest

from friday.api.routes.panel import PanelState
from friday.daemon.autostart import (
    AutostartManager, AutostartSpec, default_spec,
    install_script_ps1, schtasks_install_argv, task_xml,
    uninstall_script_ps1)
from friday.daemon.core import JarvisDaemon
from friday.daemon.lock import AlreadyRunning, SingleInstanceLock
from friday.daemon.logs import redact, setup_daemon_logging
from friday.daemon.supervisor import (
    LoopSupervisor, ProcessSupervisor, RestartPolicy)
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore)


@pytest.fixture(autouse=True)
def _dry(monkeypatch):
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")


def make_panel(tmp_path):
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


# --------------------------------------------------------------- lock
def test_single_instance_lock_contention(tmp_path):
    path = tmp_path / "daemon.lock"
    first = SingleInstanceLock(path)
    first.acquire()
    second = SingleInstanceLock(path)
    with pytest.raises(AlreadyRunning) as exc:
        second.acquire()
    assert exc.value.holder["pid"] == os.getpid()
    first.release()
    second.acquire()
    assert second.held
    second.release()


def test_stale_lock_dead_pid_taken_over(tmp_path):
    path = tmp_path / "daemon.lock"
    import socket
    path.write_text(json.dumps({
        "pid": 999999, "host": socket.gethostname(),
        "token": "old", "started_epoch": time.time() - 9999,
        "heartbeat": time.time() - 9999}))
    lock = SingleInstanceLock(path)
    lock.acquire()  # dead pid: stale, deliberate takeover
    assert lock.held
    lock.release()


def test_lock_context_manager(tmp_path):
    with SingleInstanceLock(tmp_path / "x.lock") as lock:
        assert lock.held
    assert not lock.held


# --------------------------------------------------------------- supervisor
def test_loop_supervisor_restarts_then_recovers():
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("boom")
    sup = LoopSupervisor()
    loop = sup.add("flaky", flaky, 0.01,
                   policy=RestartPolicy(initial_backoff_s=0.01,
                                        max_backoff_s=0.02,
                                        max_restarts=5,
                                        window_s=60))
    sup.start(first_tick_delay=False)
    deadline = time.time() + 5
    while time.time() < deadline and calls["n"] < 4:
        time.sleep(0.02)
    sup.stop()
    assert calls["n"] >= 4
    assert loop.restarts == 2
    assert loop.state == "stopped"


def test_loop_supervisor_circuit_breaker():
    def always_fail():
        raise RuntimeError("dead")
    sup = LoopSupervisor()
    loop = sup.add("dead", always_fail, 0.01,
                   policy=RestartPolicy(initial_backoff_s=0.01,
                                        max_backoff_s=0.01,
                                        max_restarts=2,
                                        window_s=60))
    sup.start(first_tick_delay=False)
    deadline = time.time() + 5
    while time.time() < deadline and loop.state != "tripped":
        time.sleep(0.02)
    sup.stop()
    assert loop.state == "tripped"
    assert "dead" in loop.last_error


class FakeProc:
    def __init__(self, codes, counter):
        self.codes = codes
        self.counter = counter
        self.pid = 4242
        self._code = None

    def wait(self, timeout=None):
        self._code = self.codes[min(self.counter["n"],
                                    len(self.codes) - 1)]
        self.counter["n"] += 1
        return self._code

    def poll(self):
        return self._code

    def terminate(self):
        self._code = -15

    def kill(self):
        self._code = -9


def test_process_supervisor_crash_restart_and_clean_exit():
    counter = {"n": 0}
    sup = ProcessSupervisor(
        ["jarvis-daemon", "run"],
        policy=RestartPolicy(initial_backoff_s=0.01,
                             max_backoff_s=0.01, max_restarts=5),
        popen_factory=lambda argv: FakeProc([1, 1, 0], counter),
        sleep=lambda s: None)
    assert sup.run_forever() == "exited_clean"
    assert sup.restarts == 2


def test_process_supervisor_circuit_breaker():
    counter = {"n": 0}
    sup = ProcessSupervisor(
        ["x"], policy=RestartPolicy(initial_backoff_s=0.01,
                                    max_backoff_s=0.01,
                                    max_restarts=2),
        popen_factory=lambda argv: FakeProc([1], counter),
        sleep=lambda s: None)
    assert sup.run_forever() == "tripped"


# --------------------------------------------------------------- daemon core
def test_daemon_start_heartbeat_status_stop(tmp_path):
    panel = make_panel(tmp_path)
    daemon = panel.daemon
    daemon.start(first_tick_delay=True)
    try:
        status = daemon.status()
        assert status["state"] == "running"
        assert status["loops"]["scheduler"]["state"] in (
            "running", "stopped")
        heartbeat = JarvisDaemon.read_heartbeat(daemon.state_dir)
        assert heartbeat["pid"] == os.getpid()
        assert heartbeat["state"] == "running"
        orb = daemon.orb_status()
        assert orb["label"] == "JARVIS running"
        assert "pause" in orb["actions"]
    finally:
        daemon.stop()
    assert JarvisDaemon.read_heartbeat(
        daemon.state_dir)["state"] == "stopped"


def test_daemon_pause_blocks_scheduler(tmp_path):
    panel = make_panel(tmp_path)
    from friday.brain.scheduler import Job
    panel.scheduler.create(Job(
        goal="check email", toggle="email", kind="once",
        run_at=time.time() - 10))
    panel.daemon.pause()
    panel.daemon._scheduler_tick()
    job = panel.scheduler.list()[0]
    assert job.last_status == ""  # held, not run, not lost
    panel.daemon.resume()
    panel.daemon._scheduler_tick()
    job = panel.scheduler.list(include_done=True)[0]
    assert job.last_status != ""


def test_daemon_kill_and_reset(tmp_path):
    panel = make_panel(tmp_path)
    panel.daemon.kill(source="test")
    assert panel.kill.tripped
    assert panel.daemon.state() == "killed"
    panel.daemon.reset_kill(source="test")
    assert not panel.kill.tripped


def test_daemon_control_file(tmp_path):
    panel = make_panel(tmp_path)
    daemon = panel.daemon
    daemon.request("pause", source="cli")
    daemon._control_tick()
    assert daemon.paused
    daemon.request("resume", source="cli")
    # Newer timestamp required.
    time.sleep(0.01)
    daemon.request("resume", source="cli")
    daemon._control_tick()
    assert not daemon.paused


def test_daemon_watcher_tick(tmp_path):
    panel = make_panel(tmp_path)
    watched = tmp_path / "watched.txt"
    watched.write_text("v1")
    from friday.brain.scheduler import Job
    panel.scheduler.create(Job(
        goal="check email", toggle="email", kind="watch_file",
        watch_path=str(watched)))
    panel.daemon._watcher_tick()  # no change: nothing
    watched.write_text("v2 changed")
    panel.daemon._watcher_tick()
    job = panel.scheduler.list(include_done=True)[0]
    assert job.last_status != ""


def test_maintenance_deferred_on_battery(tmp_path):
    panel = make_panel(tmp_path)
    from friday.router.buddy import Presence
    daemon = JarvisDaemon(
        panel, state_dir=tmp_path / "d2",
        presence_probe=lambda: Presence(
            on_battery=True, battery_percent=10,
            plugged_in=False))
    daemon._maintenance_tick()
    last = daemon.maintenance_state["last"]
    assert last["deferred"] and "battery" in last["reasons"][0]


def test_maintenance_runs_when_idle(tmp_path):
    panel = make_panel(tmp_path)
    from friday.router.buddy import Presence
    daemon = JarvisDaemon(
        panel, state_dir=tmp_path / "d3",
        presence_probe=lambda: Presence())
    daemon._maintenance_tick()
    assert daemon.maintenance_state["last"]["deferred"] is False


def test_daemon_lock_acquire_second_refused(tmp_path):
    panel = make_panel(tmp_path)
    panel.daemon.start(acquire_lock=True, first_tick_delay=True)
    try:
        other = JarvisDaemon(panel, state_dir=panel.daemon.state_dir)
        with pytest.raises(AlreadyRunning):
            other.start(acquire_lock=True)
    finally:
        panel.daemon.stop()


# --------------------------------------------------------------- logs
def test_log_redaction():
    assert "nvapi-" in redact("key nvapi-abcdef123456789")
    assert "abcdef" not in redact("key nvapi-abcdef123456789")
    assert "[redacted]" in redact("password=hunter2")
    assert "[email]" in redact("mail me at a@b.example.com")
    assert "Bearer [redacted]" in redact(
        "Authorization: Bearer abcdef123456")


def test_rotating_logs(tmp_path):
    logger = setup_daemon_logging(tmp_path, max_bytes=2000,
                                  backups=2)
    for i in range(100):
        logger.info("line %s %s", i, "x" * 80)
    for handler in logger.handlers:
        handler.flush()
    files = list(tmp_path.glob("daemon.log*"))
    assert len(files) >= 2
    total = sum(f.stat().st_size for f in files)
    assert total <= 2000 * 3 + 500


# --------------------------------------------------------------- autostart
def test_task_xml_shape():
    spec = AutostartSpec(command=r"C:\JARVIS\jarvis-daemon.exe",
                         arguments="run", working_dir=r"C:\JARVIS")
    xml = task_xml(spec)
    assert "LogonTrigger" in xml
    assert "InteractiveToken" in xml
    assert "LeastPrivilege" in xml
    assert "RestartOnFailure" in xml
    assert "IgnoreNew" in xml
    assert "WakeToRun>false" in xml
    assert "jarvis-daemon.exe" in xml


def test_autostart_install_uninstall_fake_runner(tmp_path):
    calls = []

    def runner(argv):
        calls.append(argv)
        return 0, "SUCCESS"
    manager = AutostartManager(runner=runner, platform_name="win32")
    spec = default_spec(tmp_path)
    result = manager.install(spec, tmp_path / "task.xml")
    assert result["installed"]
    assert (tmp_path / "task.xml").exists()
    assert calls[0][0] == "schtasks" and "/Create" in calls[0]
    assert manager.uninstall()["uninstalled"]
    assert "/Delete" in calls[-1]


def test_autostart_non_windows_honest(tmp_path):
    manager = AutostartManager(platform_name="linux")
    status = manager.status()
    assert status["installed"] is False
    assert "Windows-only" in status["detail"]
    with pytest.raises(RuntimeError):
        manager.install(default_spec(tmp_path),
                        tmp_path / "task.xml")


def test_install_scripts():
    spec = AutostartSpec(command="pythonw.exe",
                         arguments="-m friday.daemon run")
    script = install_script_ps1(spec)
    assert "schtasks /Create" in script
    assert "JARVIS Daemon" in script
    assert "schtasks /Delete" in uninstall_script_ps1()
    argv = schtasks_install_argv(spec, Path("t.xml"))
    assert argv[:2] == ["schtasks", "/Create"]
