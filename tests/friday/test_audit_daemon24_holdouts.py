"""Daemon24 holdouts: lifecycle/control/status/logs/CLI honesty.

Fake panel only; voice loop is a stop-only stub (never started).
"""
import json
import logging
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace


os.environ.setdefault("JARVIS_DRY_RUN", "1")

from friday.daemon.core import JarvisDaemon  # noqa: E402
from friday.daemon.logs import redact, setup_daemon_logging  # noqa: E402


class Kill:
    def __init__(self):
        self.tripped = False

    def trip(self):
        self.tripped = True

    def reset(self):
        self.tripped = False


class Sched:
    def __init__(self):
        self.results = []
        self.notifications_list = []
        self.added = []

    def run_due(self):
        return self.results

    def active_summary(self):
        return {"count": 0, "next_run": None, "watchers": 0}

    def has_watchers(self):
        return False

    def list(self, include_done=False):
        return []

    def notifications(self, unread_only=False):
        return list(self.notifications_list)

    def add_notification(self, title, body=""):
        self.added.append((title, body))
        self.notifications_list.append(
            {"title": title, "body": body})
        return "n1"


def make_daemon(tmp_path, name="d", **panel_kw):
    panel = SimpleNamespace(
        profile_dir=tmp_path, paused=False, kill=Kill(),
        tasks={}, approvals={},
        orb_state=SimpleNamespace(value="idle"),
        scheduler=Sched(),
        heartbeat=SimpleNamespace(beat=lambda: None),
        voice_loop=SimpleNamespace(stop=lambda: {"status": "stopped"}),
        lifecycle_poller=SimpleNamespace(poll_once=lambda: {}),
        memory_brain=SimpleNamespace(
            sync_consent=lambda s: False,
            sleep_consolidate=lambda: {},
            due_prospective=lambda: [],
            revalidation_queue=lambda limit=20: [],
            reembed_batch=lambda limit=100: {},
            embedder=None, reranker=None),
        router_service=SimpleNamespace(budgets=None),
        profile=SimpleNamespace(settings={}),
        hardening=None, cloud_queue=None, cloud_client=None,
        agents=None, progress=None, local_models=None)
    for key, value in panel_kw.items():
        setattr(panel, key, value)
    daemon = JarvisDaemon(panel, state_dir=tmp_path / name,
                          scheduler_interval_s=60,
                          heartbeat_interval_s=60,
                          watcher_interval_s=60,
                          maintenance_interval_s=600,
                          control_interval_s=60)
    return panel, daemon


def write_control(daemon, payload):
    path = daemon.state_dir / "control.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


# ---------------------------------------------------------- lifecycle
def test_never_started_stop_does_not_clobber_owner_heartbeat(tmp_path):
    panel, daemon = make_daemon(tmp_path)
    hb = daemon.state_dir / "heartbeat.json"
    hb.write_text(json.dumps({"state": "running", "pid": 4242}),
                  encoding="utf-8")
    voice_stops = []
    panel.voice_loop = SimpleNamespace(
        stop=lambda: voice_stops.append(1))
    daemon.stop()  # e.g. lifespan finally after AlreadyRunning
    assert json.loads(hb.read_text(encoding="utf-8"))["pid"] == 4242
    assert voice_stops == []


def test_constructor_does_not_consume_owner_control_file(tmp_path):
    state = tmp_path / "shared"
    state.mkdir()
    control = state / "control.json"
    control.write_text(json.dumps(
        {"action": "pause", "ts": time.time(), "id": "owner-cmd"}),
        encoding="utf-8")
    _panel, daemon = make_daemon(tmp_path, name="shared")
    # Second instance merely constructing must not eat the
    # running owner's pending command...
    assert control.exists()
    # ...but a direct tick must not replay a pre-boot command.
    daemon._control_tick()
    assert not daemon.paused


def test_stop_with_hung_loop_is_stop_failed_and_keeps_lock(tmp_path):
    _panel, daemon = make_daemon(tmp_path)
    release = threading.Event()
    daemon.supervisor.loops["scheduler"].fn = (
        lambda: release.wait(10))
    daemon.start(acquire_lock=True, first_tick_delay=False)
    time.sleep(0.2)
    try:
        status = daemon.stop()
        assert status["state"] == "stop_failed"
        assert daemon.lock.held  # no second daemon beside hung loops
        hb = JarvisDaemon.read_heartbeat(daemon.state_dir)
        assert hb["state"] == "stop_failed"
        assert daemon.orb_status()["label"] != "JARVIS not running"
    finally:
        release.set()
        deadline = time.time() + 5
        while daemon.running and time.time() < deadline:
            time.sleep(0.05)
        daemon.stop()
    assert not daemon.lock.held


def test_second_clean_stop_does_not_clobber_new_owner(tmp_path):
    _panel, daemon = make_daemon(tmp_path)
    daemon.start(first_tick_delay=True)
    daemon.stop()
    hb = daemon.state_dir / "heartbeat.json"
    hb.write_text(json.dumps({"state": "running", "pid": 777}),
                  encoding="utf-8")
    daemon.stop()
    daemon.pause()
    assert json.loads(hb.read_text(encoding="utf-8"))["pid"] == 777


def test_start_is_idempotent_and_keeps_started_at(tmp_path):
    _panel, daemon = make_daemon(tmp_path)
    daemon.start(first_tick_delay=True)
    try:
        first = daemon.started_at
        time.sleep(0.02)
        daemon.start(first_tick_delay=True)
        assert daemon.started_at == first
    finally:
        daemon.stop()


def test_run_forever_exits_nonzero_when_all_loops_dead(tmp_path):
    _panel, daemon = make_daemon(tmp_path)
    orig_start = daemon.start

    def start_then_kill_loops(**kw):
        out = orig_start(**kw)
        daemon.supervisor.stop()
        return out
    daemon.start = start_then_kill_loops
    assert daemon.run_forever() == 1


def test_run_forever_start_failure_is_exit_code_not_traceback(
        tmp_path):
    _panel, daemon = make_daemon(tmp_path)
    _p2, other = make_daemon(tmp_path, name="d")
    daemon.lock.acquire()
    try:
        assert other.run_forever() == 1
    finally:
        daemon.lock.release()


# ---------------------------------------------------------- control
def test_control_bad_ts_types_do_not_trip_or_poison(tmp_path):
    _panel, daemon = make_daemon(tmp_path)
    for payload in (
            {"action": "pause", "ts": [1, 2], "id": "a"},
            {"action": "pause", "ts": float("nan"), "id": ""},
            {"action": "pause", "ts": float("inf"), "id": ""},
            {"action": "pause", "ts": "soon", "id": "b"},
            {"action": "explode", "ts": time.time(), "id": "c"},
            {"action": 42, "ts": time.time(), "id": "d"}):
        write_control(daemon, payload)
        daemon._control_tick()  # must not raise
        assert not daemon.paused
    assert daemon.errors  # recorded, not silent
    # A later valid command still works (watermark not poisoned).
    daemon.request("pause")
    daemon._control_tick()
    assert daemon.paused


def test_control_corrupt_file_consumed_once_not_spammed(tmp_path):
    _panel, daemon = make_daemon(tmp_path)
    path = daemon.state_dir / "control.json"
    path.write_text("{not json", encoding="utf-8")
    daemon._control_tick()
    assert not path.exists()
    n_errors = len(daemon.errors)
    daemon._control_tick()
    assert len(daemon.errors) == n_errors


def test_control_huge_file_bounded_and_consumed(tmp_path):
    _panel, daemon = make_daemon(tmp_path)
    path = daemon.state_dir / "control.json"
    path.write_text('{"action": "pause", "pad": "' + "x" * 300000
                    + '"}', encoding="utf-8")
    daemon._control_tick()
    assert not daemon.paused
    assert not path.exists()
    assert daemon.errors


def test_control_status_action_actually_heartbeats(tmp_path):
    _panel, daemon = make_daemon(tmp_path)
    daemon.start(first_tick_delay=True)
    try:
        (daemon.state_dir / "heartbeat.json").unlink()
        daemon.request("status")
        daemon._control_tick()
        assert (daemon.state_dir / "heartbeat.json").exists()
    finally:
        daemon.stop()


def test_control_stop_stops_loops_in_panel_mode(tmp_path):
    _panel, daemon = make_daemon(tmp_path)
    daemon.start(acquire_lock=True, first_tick_delay=True)
    daemon.request("stop")
    daemon._control_tick()
    deadline = time.time() + 10
    while time.time() < deadline and (
            daemon.running or daemon.lock.held):
        time.sleep(0.05)
    assert not daemon.running
    assert not daemon.lock.held
    assert JarvisDaemon.read_heartbeat(
        daemon.state_dir)["state"] == "stopped"


def test_control_dispatch_failure_isolated_and_recorded(tmp_path):
    panel, daemon = make_daemon(tmp_path)

    def boom():
        raise RuntimeError("kill-switch wiring down")
    panel.kill.trip = boom
    daemon.request("kill")
    daemon._control_tick()  # must not raise into supervisor
    assert any("kill" in e["error"] for e in daemon.errors)
    daemon.request("pause")
    daemon._control_tick()
    assert daemon.paused


# ---------------------------------------------------------- ticks
def test_scheduler_tick_failure_isolated_and_status_degraded(
        tmp_path):
    panel, daemon = make_daemon(tmp_path)

    def boom():
        raise RuntimeError("one bad job store")
    panel.scheduler.run_due = boom
    daemon._scheduler_tick()  # must not raise / trip the loop
    daemon._scheduler_tick()
    status = daemon.status()
    assert status["health"] == "degraded"
    assert any("scheduler" in r
               for r in status["degraded_reasons"])


def test_scheduler_tick_malformed_results_do_not_raise(tmp_path):
    panel, daemon = make_daemon(tmp_path)
    panel.scheduler.results = [None, "x", {"job": "j1",
                                           "status": "ok"}] * 50
    daemon._scheduler_tick()
    # Malformed rows are skipped, the ok row is clean: no
    # scheduler tick error is recorded.
    assert "scheduler" not in daemon._tick_errors
    panel.scheduler.results = None
    daemon._scheduler_tick()
    assert "scheduler" not in daemon._tick_errors
    # An explicit failure row does record, and the next clean
    # tick clears it (isolation is not silence).
    panel.scheduler.results = [{"job": "j2", "status": "failed"}]
    daemon._scheduler_tick()
    assert daemon._tick_errors["scheduler"]["count"] == 1
    panel.scheduler.results = []
    daemon._scheduler_tick()
    assert "scheduler" not in daemon._tick_errors


def test_watcher_tick_failure_isolated(tmp_path):
    panel, daemon = make_daemon(tmp_path)

    def boom():
        raise RuntimeError("watcher store down")
    panel.scheduler.has_watchers = boom
    daemon._watcher_tick()
    # Isolated, not silent: the failure is named in tick state.
    entry = daemon._tick_errors["watchers"]
    assert entry["count"] == 1
    assert "watcher store down" in entry["error"]
    panel.scheduler.has_watchers = lambda: False
    daemon._watcher_tick()
    assert "watchers" not in daemon._tick_errors


def test_heartbeat_tick_substep_failures_isolated(tmp_path):
    panel, daemon = make_daemon(tmp_path)
    daemon.start(first_tick_delay=True)
    try:
        def boom():
            raise OSError("lock write down")
        daemon.lock.heartbeat = boom
        panel.heartbeat = SimpleNamespace(beat=boom)
        daemon._heartbeat_tick()  # lock+panel failures recorded
        assert daemon.errors
        assert (daemon.state_dir / "heartbeat.json").exists()
    finally:
        daemon.stop()


def test_maintenance_idle_probe_failure_defers_not_trips(tmp_path):
    _panel, daemon = make_daemon(tmp_path)

    def boom():
        raise RuntimeError("presence down")
    daemon.presence_probe = boom
    daemon._maintenance_tick()
    assert daemon.maintenance_state["last"]["deferred"] is True


def test_maintenance_governance_rechecked_between_steps(tmp_path):
    panel, daemon = make_daemon(tmp_path)
    from friday.router.buddy import Presence
    daemon.presence_probe = lambda: Presence()
    ran = []

    def poll():
        panel.kill.tripped = True  # kill lands mid-maintenance
        return {}
    panel.lifecycle_poller = SimpleNamespace(poll_once=poll)
    panel.memory_brain.sleep_consolidate = lambda: ran.append(1)
    daemon._maintenance_tick()
    assert ran == []  # heavy steps after kill must not run
    last = daemon.maintenance_state["last"]
    assert last["done"]["consolidation"].get("skipped")


def test_notify_failure_does_not_lose_prospective_reminder(tmp_path):
    panel, daemon = make_daemon(tmp_path)
    from friday.router.buddy import Presence
    daemon.presence_probe = lambda: Presence()
    panel.memory_brain.due_prospective = lambda: [
        {"id": "p1", "text": "ring mum"}]
    attempts = {"n": 0}

    def flaky_add(title, body=""):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("notify store down")
        panel.scheduler.added.append((title, body))
        return "n"
    panel.scheduler.add_notification = flaky_add
    daemon._maintenance_tick()
    daemon._maintenance_tick()  # retry: reminder not marked seen
    assert attempts["n"] == 2
    assert panel.scheduler.added


def test_cloud_claim_per_task_isolation(tmp_path):
    panel, daemon = make_daemon(tmp_path)
    from friday.router.buddy import Presence
    daemon.presence_probe = lambda: Presence()
    tasks = [SimpleNamespace(goal=f"g{i}",
                             idempotency_key=f"k{i}")
             for i in range(3)]
    queue = SimpleNamespace(
        expire_due=lambda: 0,
        claim_ready_gui=lambda allow_local=False: list(tasks),
        fail=lambda k, why: None,
        complete=lambda k, result: (_ for _ in ()).throw(
            RuntimeError("complete down")))
    panel.cloud_queue = queue
    panel.cloud_client = SimpleNamespace(sync=lambda: {})
    submissions = []

    def submit(goal):
        submissions.append(goal)
        if goal == "g0":
            return "not-a-dict"
        return {"status": "queued", "id": goal}
    panel.conversation = SimpleNamespace(submit_task=submit)
    daemon._maintenance_tick()
    assert submissions == ["g0", "g1", "g2"]  # one bad != rest lost
    claimed = daemon.maintenance_state["last"]["done"]["cloud"][
        "claimed"]
    assert len(claimed) == 3


def test_memory_sync_consent_failure_does_not_block_rest(tmp_path):
    panel, daemon = make_daemon(tmp_path)

    def boom(settings):
        raise RuntimeError("consent store down")
    panel.memory_brain.sync_consent = boom
    out = daemon._sync_memory_state()
    assert "consent_error" in out
    assert "revalidation_pending" in out


# ---------------------------------------------------------- status
def test_status_unknowns_are_not_idle_or_zero(tmp_path):
    panel, daemon = make_daemon(tmp_path)

    def boom():
        raise RuntimeError("scheduler db down")
    panel.scheduler.active_summary = boom
    panel.tasks = None
    status = daemon.status()  # must not raise
    assert status["jobs"] is None
    assert status["active_tasks"] is None
    assert status["health"] in ("degraded", "unknown")
    json.dumps(status)  # heartbeat-safe


def test_status_and_heartbeat_bounded_redacted_serialisable(tmp_path):
    panel, daemon = make_daemon(tmp_path)
    daemon.start(first_tick_delay=True)
    try:
        secret = "nvapi-" + "z" * 24
        daemon._note_error("probe", RuntimeError(
            f"failed with {secret} " + "x" * 5000))
        daemon.maintenance_state["last"] = {
            "done": {"blob": {"nested": [secret] * 200,
                               "obj": object()}}}
        daemon._heartbeat_tick()
        raw = (daemon.state_dir / "heartbeat.json").read_text(encoding="utf-8")
        assert secret not in raw
        assert len(raw) < 60000
        json.loads(raw)
        assert secret not in json.dumps(daemon.status())
    finally:
        daemon.stop()


def test_tripped_loop_makes_health_degraded_not_running_clean(
        tmp_path):
    _panel, daemon = make_daemon(tmp_path)
    daemon.start(first_tick_delay=True)
    try:
        daemon.supervisor.loops["control"].state = "tripped"
        status = daemon.status()
        assert status["health"] == "degraded"
        assert any("control" in r
                   for r in status["degraded_reasons"])
    finally:
        daemon.stop()


def test_read_heartbeat_corrupt_and_huge_are_none(tmp_path):
    (tmp_path / "heartbeat.json").write_text("{bad", encoding="utf-8")
    assert JarvisDaemon.read_heartbeat(tmp_path) is None
    (tmp_path / "heartbeat.json").write_text(
        '{"state": "running", "pad": "' + "x" * 2000000 + '"}', encoding="utf-8")
    assert JarvisDaemon.read_heartbeat(tmp_path) is None


def test_kill_task_iteration_mutation_isolated(tmp_path):
    panel, daemon = make_daemon(tmp_path)
    tasks = {}
    for i in range(3):
        tasks[i] = SimpleNamespace(
            id=i, status="running", result="")
    panel.tasks = tasks

    def record(*_a):
        # A task finishing concurrently mutates the dict
        # while kill() is iterating it.
        tasks[len(tasks) + 100] = SimpleNamespace(
            id=99, status="running", result="")
    panel.task_ledger = SimpleNamespace(record=record)
    daemon.kill()  # must not raise RuntimeError
    assert panel.kill.tripped


# ---------------------------------------------------------- logs
def test_redact_jwt_and_url_userinfo():
    jwt = ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0."
           "signaturepart123")
    assert jwt not in redact(f"auth {jwt}")
    out = redact("fetch https://svc:hunter2pass@localhost:9/x")
    assert "hunter2pass" not in out


def test_log_exception_traceback_is_redacted(tmp_path):
    logger = setup_daemon_logging(tmp_path / "logs1")
    secret = "nvapi-" + "q" * 24
    try:
        raise RuntimeError(f"boom {secret}")
    except RuntimeError:
        logger.exception("tick failed")
    for handler in logger.handlers:
        handler.flush()
    text = (tmp_path / "logs1" / "daemon.log").read_text(encoding="utf-8")
    assert secret not in text
    assert "tick failed" in text


def test_log_setup_bounds_and_rewire(tmp_path):
    logger = setup_daemon_logging(tmp_path / "logs2", max_bytes=0,
                                  backups=999)
    handler = logger.handlers[0]
    assert handler.maxBytes == 1024
    assert handler.backupCount == 20
    # Re-setup to a new dir: old handler must leave the jarvis
    # parent too (no cross-profile duplicate writes).
    old_target = handler.baseFilename
    setup_daemon_logging(tmp_path / "logs3")
    parent = logging.getLogger("jarvis")
    assert all(getattr(h, "baseFilename", "") != old_target
               for h in parent.handlers)


def test_log_setup_failure_degrades_daemon_not_bricks(tmp_path,
                                                      monkeypatch):
    import friday.daemon.core as core

    def boom(_dir):
        raise PermissionError("log dir unwritable")
    monkeypatch.setattr(core, "setup_daemon_logging", boom)
    _panel, daemon = make_daemon(tmp_path)
    assert daemon.errors
    assert daemon.status()["log_error"]


# ---------------------------------------------------------- CLI
def test_cli_status_stale_heartbeat_not_running(tmp_path, capsys):
    from friday.daemon.__main__ import main
    profile = tmp_path / "profile"
    (profile / "daemon").mkdir(parents=True)
    (profile / "daemon" / "heartbeat.json").write_text(json.dumps(
        {"state": "running", "pid": 123,
         "heartbeat_at": time.time() - 3600}), encoding="utf-8")
    assert main(["status", "--profile-dir", str(profile)]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["state"] != "running"
    assert out["stale"] is True


def test_cli_status_corrupt_heartbeat_is_unknown(tmp_path, capsys):
    from friday.daemon.__main__ import main
    profile = tmp_path / "profile"
    (profile / "daemon").mkdir(parents=True)
    (profile / "daemon" / "heartbeat.json").write_text("{bad", encoding="utf-8")
    assert main(["status", "--profile-dir", str(profile)]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["state"] == "unknown"


def test_cli_control_writes_id_and_warns_when_no_daemon(
        tmp_path, capsys):
    from friday.daemon.__main__ import main
    profile = tmp_path / "profile"
    code = main(["pause", "--profile-dir", str(profile)])
    out = json.loads(capsys.readouterr().out)
    # prod5-a: commands queue as unique files under control.d/
    # (concurrent CLI invocations overwrote the single slot).
    control = json.loads(
        Path(out["control_file"]).read_text(encoding="utf-8"))
    assert control.get("id")
    assert code == 1  # requested, but no daemon heartbeat: not applied
    assert out.get("warning")


def test_cli_state_dir_picks_freshest_heartbeat_profile(
        tmp_path, monkeypatch):
    from friday.daemon.__main__ import _state_dir
    root = tmp_path / "profiles"
    for slug, age in (("alice", 3600), ("bob", 5)):
        d = root / slug / "daemon"
        d.mkdir(parents=True)
        hb = d / "heartbeat.json"
        hb.write_text(json.dumps({"state": "running"}), encoding="utf-8")
        old = time.time() - age
        os.utime(hb, (old, old))
    monkeypatch.setenv("JARVIS_PROFILES_ROOT", str(root))
    assert _state_dir() == root / "bob" / "daemon"


def test_cli_control_ambiguous_profiles_refuses(tmp_path, capsys,
                                                 monkeypatch):
    from friday.daemon.__main__ import main
    root = tmp_path / "profiles"
    for slug in ("alice", "bob"):
        (root / slug / "daemon").mkdir(parents=True)
    monkeypatch.setenv("JARVIS_PROFILES_ROOT", str(root))
    assert main(["kill"]) == 2
    assert not list(root.glob("*/daemon/control.json"))
    assert not list(root.glob("*/daemon/control.d/*.json"))
    json.loads(capsys.readouterr().out)


def test_cli_run_failure_is_json_exit_1(tmp_path, capsys,
                                        monkeypatch):
    import friday.api.server as server
    from friday.daemon.__main__ import main

    def boom(argv):
        raise RuntimeError("serve exploded nvapi-" + "s" * 20)
    monkeypatch.setattr(server, "main", boom)
    # --profile-dir names an existing profile (fixes24):
    # a dir without profile.toml is refused before serving.
    (tmp_path / "profile.toml").write_text(
        'user_name = "Test"\n', encoding="utf-8")
    assert main(["run", "--profile-dir", str(tmp_path)]) == 1
    out = json.loads(capsys.readouterr().out)
    assert "serve exploded" in out["error"]
    assert "nvapi-" + "s" * 20 not in out["error"]
    # Explicit profile dir wins over a stale inherited env value.
    assert os.environ["JARVIS_PROFILE_DIR"] == str(tmp_path)


def test_cli_autostart_failure_is_json_not_traceback(
        tmp_path, capsys, monkeypatch):
    import friday.daemon.autostart as autostart
    from friday.daemon.__main__ import main

    class BoomManager:
        def uninstall(self):
            raise RuntimeError("schtasks down")
    monkeypatch.setattr(autostart, "AutostartManager", BoomManager)
    assert main(["uninstall-autostart",
                 "--profile-dir", str(tmp_path)]) == 1
    assert "schtasks down" in json.loads(
        capsys.readouterr().out)["error"]


def test_status_secret_labelled_values_redacted(tmp_path):
    _panel, daemon = make_daemon(tmp_path)
    daemon.maintenance_state["last"] = {"done": {
        "password": "hunter2value", "api_key": "plainvalue123",
        "nested": {"session": "cookievalue123"}}}
    dumped = json.dumps(daemon.status())
    assert "hunter2value" not in dumped
    assert "plainvalue123" not in dumped
    assert "cookievalue123" not in dumped


def test_control_stale_id_replay_rejected(tmp_path):
    _panel, daemon = make_daemon(tmp_path)
    now = time.time()
    write_control(daemon, {"action": "resume", "ts": now,
                           "id": "fresh1"})
    daemon._control_tick()
    write_control(daemon, {"action": "pause", "ts": now - 3600,
                           "id": "old-replay"})
    daemon._control_tick()
    assert not daemon.paused


def test_maintenance_step_failure_degrades_health(tmp_path):
    panel, daemon = make_daemon(tmp_path)
    from friday.router.buddy import Presence
    daemon.presence_probe = lambda: Presence()

    def boom():
        raise RuntimeError("consolidation down")
    panel.memory_brain.sleep_consolidate = boom
    daemon._maintenance_tick()
    assert daemon.status()["health"] == "degraded"
