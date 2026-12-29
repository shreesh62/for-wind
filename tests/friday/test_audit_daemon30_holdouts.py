"""daemon30 holdouts: strict-bool, fabricated success, bounds, redaction.

VM/fakes only. Each test fails on base cf5b2c3.
"""
import json
import threading
import time
from types import SimpleNamespace

import pytest

SECRET = "sk-or-v1-abcdefgh12345678"


# ---------------------------------------------------------------- daemon core
def _daemon(tmp_path):
    from friday.daemon.core import JarvisDaemon
    d = object.__new__(JarvisDaemon)
    d.panel = SimpleNamespace(
        paused=False,
        kill=SimpleNamespace(tripped=False),
        scheduler=SimpleNamespace(
            active_summary=lambda: {"count": 0, "next_run": None,
                                    "watchers": 0}),
        tasks={}, approvals={},
        orb_state=SimpleNamespace(value="idle"),
        progress=None, heartbeat=SimpleNamespace(beat=lambda: None))
    d.state_dir = tmp_path
    d.clock = time.time
    d.paused = False
    d.started_at = None
    d.events, d.errors = [], []
    d.maintenance_state = {}
    d._state_lock = threading.RLock()
    d._lifecycle_lock = threading.RLock()
    d._tick_errors = {}
    d._log_error = ""
    d._stop = threading.Event()
    d._started = d._ever_started = False
    d._stopped_clean = d._stop_failed = False
    d._heartbeat_owned = False
    d._stop_requested = d._stopper_started = False
    d.supervisor = SimpleNamespace(
        running=False, status=lambda: {},
        stop=lambda timeout=5.0: True,
        start=lambda first_tick_delay=True: None,
        reset_tripped=lambda: [])
    d.lock = SimpleNamespace(held=False, lost=False, last_error="",
                             heartbeat=lambda: True,
                             release=lambda: True)
    d.logger = SimpleNamespace(info=lambda *a: None,
                               warning=lambda *a: None)
    d.presence_probe = None
    d._control_seen = 0.0
    d._control_seen_id = ""
    d._control_seen_ids = []
    return d


@pytest.mark.parametrize("bad", ["false", 1, 0, None, "true"])
def test_kill_tripped_corrupt_is_unknown_not_off(tmp_path, bad):
    d = _daemon(tmp_path)
    d.panel.kill.tripped = bad
    assert d._kill_tripped() is None
    assert d.state() == "unknown"
    assert d._governed() is False
    assert d.status()["killed"] is None


@pytest.mark.parametrize("bad", ["false", 1, None])
def test_paused_corrupt_fails_closed(tmp_path, bad):
    d = _daemon(tmp_path)
    d.paused = bad
    assert d._governed() is False
    assert d.status()["paused"] is None


@pytest.mark.parametrize("bad", ["false", 1, None])
def test_running_corrupt_is_not_alive(tmp_path, bad):
    d = _daemon(tmp_path)
    d.supervisor.running = bad
    assert d.running is False


def test_safe_value_caps_huge_int_and_string_numbers(tmp_path):
    from friday.daemon.core import _finite_float, _safe_value
    assert abs(_safe_value(10 ** 5000)) <= 10 ** 18
    assert _finite_float("123") is None
    assert _finite_float(True) is None


def test_cloud_unknown_status_never_completes(tmp_path):
    d = _daemon(tmp_path)
    settled = []
    queue = SimpleNamespace(
        claim_ready_gui=lambda allow_local=False: [
            SimpleNamespace(goal="g", idempotency_key="k")],
        complete=lambda k, v: settled.append(("complete", k)),
        fail=lambda k, v: settled.append(("fail", k)))
    d.panel.conversation = SimpleNamespace(
        submit_task=lambda goal: {"id": "t", "status": "banana",
                                  "result": "?"})
    out = d._claim_cloud_tasks(queue)
    assert settled == [("fail", "k")]
    assert out[0]["status"] == "banana"


@pytest.mark.parametrize("bad", ["false", 1, None])
def test_watcher_corrupt_flag_does_not_run_due(tmp_path, bad):
    d = _daemon(tmp_path)
    ran = []
    d.panel.scheduler = SimpleNamespace(
        has_watchers=lambda: bad, run_due=lambda: ran.append(1))
    d._watcher_tick()
    assert ran == []


def test_heartbeat_lock_false_string_is_failure(tmp_path):
    d = _daemon(tmp_path)
    d.lock.held = True
    d.lock.heartbeat = lambda: "false"
    d._heartbeat_tick()
    assert "heartbeat" in d._tick_errors


def test_status_corrupt_counts_unknown(tmp_path):
    d = _daemon(tmp_path)
    d.panel.scheduler.active_summary = lambda: {
        "count": "3", "next_run": "soon", "watchers": -2}
    d.panel.progress = SimpleNamespace(snapshot=lambda **kw: {
        "active": "1", "queued": -1, "waiting_approval": None,
        "orb_state": "idle", "tasks": []})
    st = d.status()
    assert st["jobs"] is None and st["watchers"] is None
    assert st["progress"]["active"] is None
    assert st["health"] == "degraded"


def test_notify_body_redacted(tmp_path):
    d = _daemon(tmp_path)
    added = []
    d.panel.scheduler = SimpleNamespace(
        notifications=lambda unread_only=True: [],
        add_notification=lambda t, b: added.append((t, b)))
    assert d._notify_once("t", f"key {SECRET}") is True
    assert SECRET not in added[0][1]


def test_prospective_unhashable_id_no_crash(tmp_path):
    d = _daemon(tmp_path)
    d.panel.memory_brain = SimpleNamespace(
        due_prospective=lambda: [{"id": ["x"], "text": "hi"}])
    d.panel.scheduler = SimpleNamespace(
        notifications=lambda unread_only=True: [],
        add_notification=lambda t, b: None)
    out = d._prospective_step()
    assert out["prospective_due"] == 1


def test_voice_stop_timeout_bounded(tmp_path):
    d = _daemon(tmp_path)
    stopped = []
    d.panel.voice_loop = SimpleNamespace(
        stop=lambda: stopped.append(True))
    d._stop_voice_bounded(timeout_s=float("nan"))
    # NaN timeout falls back to the bounded default and the
    # stop still actually runs, with no error recorded.
    assert stopped == [True]
    assert not any("voice" in e for e in d.errors)


def test_request_source_returned_redacted(tmp_path):
    d = _daemon(tmp_path)
    out = d.request("pause", source=f"api {SECRET}")
    assert SECRET not in out["source"]


def test_write_heartbeat_cannot_fabricate_running(tmp_path):
    d = _daemon(tmp_path)
    d._heartbeat_owned = True
    assert d._write_heartbeat(state="running") is True
    data = json.loads((tmp_path / "heartbeat.json").read_text(encoding="utf-8"))
    assert data["state"] != "running"


def test_reset_kill_failure_not_reported_reset(tmp_path):
    d = _daemon(tmp_path)
    def boom():
        raise RuntimeError(SECRET)
    d.panel.kill = SimpleNamespace(tripped=True, reset=boom)
    d.panel.orb_state = SimpleNamespace(value="error")
    st = d.reset_kill()
    assert st["killed"] is True
    assert all(e.get("event") != "kill_reset" for e in d.events)
    assert SECRET not in json.dumps(st)


# ---------------------------------------------------------------- supervisor
def test_output_tail_limit_zero_and_negative():
    import io
    from friday.daemon.supervisor import _OutputTail
    tail = _OutputTail(io.BytesIO(b"0123456789"))
    tail.join(timeout=1)
    assert tail.tail_text(limit=0) == ""
    assert tail.tail_text(limit=-5) == ""
    # Corrupt limit type is unknown, not a default tail.
    assert tail.tail_text(limit="x") == ""
    assert len(tail.tail_text(limit=10 ** 9)) <= 65536


def test_loop_start_delay_string_false_is_no_delay():
    from friday.daemon.supervisor import LoopSupervisor
    ran = threading.Event()
    sup = LoopSupervisor()
    sup.add("x", lambda: ran.set(), 60)
    sup.start(first_tick_delay="false")
    try:
        assert ran.wait(2)
    finally:
        sup.stop(timeout=2)


def test_policy_string_restarts_not_accepted():
    from friday.daemon.supervisor import RestartPolicy, _sanitise_policy
    assert _sanitise_policy(
        RestartPolicy(max_restarts="2")).max_restarts == 5
    assert _sanitise_policy(
        RestartPolicy(max_restarts=2.9)).max_restarts == 5


def test_supervisor_clock_nan_trips_not_spins():
    from friday.daemon.supervisor import LoopSupervisor, RestartPolicy
    calls = {"n": 0}
    def fail():
        calls["n"] += 1
        raise RuntimeError("x")
    sup = LoopSupervisor(clock=lambda: float("nan"),
                         sleeper=lambda s: None)
    loop = sup.add("x", fail, 0.05, policy=RestartPolicy(
        initial_backoff_s=0.01, max_backoff_s=0.01, max_restarts=2))
    sup.start(first_tick_delay=False)
    deadline = time.time() + 3
    while time.time() < deadline and loop.state != "tripped":
        time.sleep(0.02)
    sup.stop(timeout=1)
    assert loop.state == "tripped"
    assert calls["n"] <= 5


# ---------------------------------------------------------------- lock/logs/main/autostart
@pytest.mark.parametrize("bad", ["false", 1, None])
def test_lock_force_stale_strict(tmp_path, bad):
    import socket
    from friday.daemon.lock import AlreadyRunning, SingleInstanceLock
    path = tmp_path / "l.lock"
    path.write_text(json.dumps({
        "pid": 999999, "host": socket.gethostname(), "token": "old",
        "heartbeat": time.time() - 9999}), encoding="utf-8")
    lock = SingleInstanceLock(path)
    with pytest.raises(AlreadyRunning):
        lock.acquire(force_stale=bad)


def test_logs_bounded_int_strict():
    from friday.daemon.logs import _bounded_int
    assert _bounded_int(True, default=5, low=0, high=20) == 5
    assert _bounded_int("7", default=5, low=0, high=20) == 5
    assert _bounded_int(7.9, default=5, low=0, high=20) == 5


def test_main_unknown_heartbeat_state_not_success(tmp_path):
    from friday.daemon.__main__ import _heartbeat_assessment
    (tmp_path / "heartbeat.json").write_text(json.dumps(
        {"state": "banana", "heartbeat_at": time.time()}), encoding="utf-8")
    _payload, code, _fresh = _heartbeat_assessment(tmp_path)
    assert code == 1


def test_autostart_unknown_state_not_enabled():
    from friday.daemon.autostart import AutostartManager
    mgr = AutostartManager(runner=lambda argv: (0, "Status: Banana"))
    assert mgr.status()["enabled"] is None


def test_autostart_query_error_not_uninstalled():
    from friday.daemon.autostart import AutostartManager
    mgr = AutostartManager(
        runner=lambda argv: (1, "ERROR: Access is denied"))
    assert mgr.uninstall()["uninstalled"] is False


def test_autostart_detail_redacted():
    from friday.daemon.autostart import AutostartManager
    mgr = AutostartManager(runner=lambda argv: (0, f"ok {SECRET}"))
    assert SECRET not in mgr.status()["detail"]


# ---------------------------------------------------------------- kernel
def _kernel(tmp_path):
    from friday.kernel.kernel import CognitiveKernel
    store = SimpleNamespace(
        append=lambda e: None, append_count=0,
        checkpoint=lambda s, t: str(tmp_path / "c.json"),
        load_checkpoint=lambda p: ({}, 0),
        replay=lambda from_logical_time=0: [])
    k = CognitiveKernel(event_store=store)
    return k


def test_kernel_corrupt_running_start_actually_starts(tmp_path):
    k = _kernel(tmp_path)
    k._running = "false"
    k.start()
    try:
        assert k._running is True
        assert k.health()["running"] is True
    finally:
        k.shutdown()


def test_kernel_start_scheduler_failure_not_zombie(tmp_path):
    k = _kernel(tmp_path)
    def boom():
        raise RuntimeError("no thread")
    k._scheduler.start = boom
    with pytest.raises(RuntimeError):
        k.start()
    assert k._running is False


def test_kernel_shutdown_scheduler_still_alive_honest(tmp_path):
    k = _kernel(tmp_path)
    k._running = True
    k._scheduler.stop = lambda timeout=2.0: False
    k.shutdown()
    assert k.health()["status"] == "degraded"
    assert any("scheduler" in r for r in k.health()["degraded_reasons"])


def test_kernel_unhashable_goal_id_no_crash(tmp_path):
    k = _kernel(tmp_path)
    assert k.interrupt_goal(["x"]) is False
    assert k.resume_goal(["x"]) is False
    assert k.is_goal_suspended(["x"]) is False


def test_kernel_terminal_state_not_overwritten(tmp_path):
    k = _kernel(tmp_path)
    gid = k.submit_goal("g")
    from friday.events.event import make_event
    for et in ("goal.completed", "goal.failed"):
        k._apply_event(make_event(event_type=et, source="t",
                                  logical_time=1,
                                  payload={"goal_id": gid}))
    assert k._goals[gid]["state"] == "completed"


def test_kernel_restore_bad_clock_no_partial_mutation(tmp_path):
    k = _kernel(tmp_path)
    gid = k.submit_goal("keep")
    k._store.load_checkpoint = lambda p: (
        {"goals": [], "clock": {"logical": "bad"}}, 0)
    with pytest.raises(ValueError):
        k.restore("x")
    assert gid in k._goals


def test_kernel_health_corrupt_runtime_and_store(tmp_path):
    k = _kernel(tmp_path)
    k._runtimes["bad"] = SimpleNamespace(
        health=lambda: f"ok {SECRET}", name="bad")
    k._store.append_count = "many"
    h = k.health()
    assert h["status"] == "degraded"
    assert isinstance(h["runtimes"]["bad"], dict)
    assert SECRET not in json.dumps(h, default=str)


def test_kernel_persist_checkpoint_failure_isolated(tmp_path):
    k = _kernel(tmp_path)
    def boom(t):
        raise RuntimeError("checkpoint disk")
    k._checkpoints.notify_event = boom
    gid = k.submit_goal("still works")  # must not raise
    assert gid in k._goals
    assert k.health()["status"] == "degraded"


def test_execution_summary_error_redacted():
    from friday.kernel.execution import GoalExecutionRuntime
    rt = GoalExecutionRuntime(lambda goal: SimpleNamespace(
        run=lambda g: SimpleNamespace(
            completed=True, summary=f"s {SECRET}",
            created_files=(), error="")))
    rec = rt.execute_goal("id", "goal")
    assert SECRET not in rec.summary
    rt2 = GoalExecutionRuntime(lambda goal: SimpleNamespace(
        run=lambda g: SimpleNamespace(
            completed=False, summary="", created_files=(),
            error=f"e {SECRET}")))
    assert SECRET not in rt2.execute_goal("id", "goal").error


def test_execution_restore_seen_bounded():
    from friday.kernel.execution import GoalExecutionRuntime
    rt = GoalExecutionRuntime(lambda goal: None)
    rt.restore({"seen_goal_ids": [f"g{i}" for i in range(50000)],
                "executed_count": 10 ** 30})
    assert len(rt._seen_goal_ids) <= 10000
    assert rt._executed_count <= 10 ** 12


@pytest.mark.parametrize("bad", ["false", 1, None, 0])
def test_execution_suspend_probe_strict(bad):
    from friday.kernel.execution import GoalExecutionRuntime
    rt = GoalExecutionRuntime(lambda goal: None)
    rt._kernel = SimpleNamespace(is_goal_suspended=lambda gid: bad)
    # corrupt probe: unknown -> degrade, do not wait, do not claim waited
    assert rt._await_resume("g", timeout=0.05) is False
    assert rt._degraded_reasons


def test_execution_sink_false_degrades():
    from friday.kernel.execution import (
        GoalExecutionRecord, GoalExecutionRuntime)
    rt = GoalExecutionRuntime(
        lambda goal: None,
        memory_sink=SimpleNamespace(record_episode=lambda e: "false"))
    rt._record_episode(GoalExecutionRecord("i", "g", True))
    assert rt._degraded_reasons


def test_execution_logical_time_monotonic():
    from friday.kernel.execution import GoalExecutionRuntime
    rt = GoalExecutionRuntime(lambda goal: None)
    ticks = iter([10, 3, "bad", True])
    rt._kernel = SimpleNamespace(
        health=lambda: {"tick": next(ticks)})
    vals = [rt._next_logical_time() for _ in range(4)]
    assert vals == sorted(vals) and len(set(vals)) == 4


@pytest.mark.parametrize("bad", ["false", 0, 1, "ok"])
def test_memory_sink_corrupt_result_not_success(bad):
    from friday.kernel.memory_sink import MemorySink
    sink = MemorySink(SimpleNamespace(record_episode=lambda e: bad))
    assert sink.record_episode({"x": 1}) is False


def test_scheduler_had_work_strict():
    from friday.kernel.scheduler import CognitiveScheduler
    sched = CognitiveScheduler(lambda: "false")
    sched._interval = 0.2
    sched._stop.set()  # loop body once via direct call below
    # simulate one iteration logic through _loop with stop after tick
    calls = {"n": 0}
    def tick():
        calls["n"] += 1
        sched._stop.set()
        return "false"
    sched._on_tick = tick
    sched._stop.clear()
    sched._loop()
    assert sched._interval > sched._min_interval


def test_checkpoint_notify_invalid_time_no_count():
    from friday.kernel.checkpoint import CheckpointManager
    store = SimpleNamespace(checkpoint=lambda s, t: "p")
    mgr = CheckpointManager(store, lambda: {}, auto_checkpoint_every=2)
    with pytest.raises(ValueError):
        mgr.notify_event("bad")
    assert mgr._events_since_checkpoint == 0


def test_reactive_attach_false_return_fails():
    from friday.kernel.reactive_loop import attach_reactive_loop
    kernel = SimpleNamespace()
    bad = SimpleNamespace(attach=lambda k: False)
    def good():
        return SimpleNamespace(attach=lambda k: None)
    with pytest.raises(RuntimeError):
        attach_reactive_loop(kernel, recovery_engine=bad,
                             competence_model=good(),
                             reflection_engine=good(),
                             learning_engine=good(),
                             enable_logging=False)


# ---------------------------------------------------------------- config
@pytest.mark.parametrize("bad", ["false", 1, None])
def test_browser_dedicated_optin_strict(tmp_path, bad):
    from friday.config.browser_config import resolve_browser_choice
    choice = resolve_browser_choice(
        use_dedicated_if_unset=bad, environ={},
        config_dir=tmp_path, home=tmp_path, platform="linux")
    assert choice.source != "dedicated"
    assert choice.is_dedicated_fallback is False


def test_browser_setters_validate(tmp_path):
    from friday.config.browser_config import (
        set_configured_profile, set_configured_user_data_dir)
    with pytest.raises((ValueError, TypeError)):
        set_configured_profile(123, environ={}, config_dir=tmp_path)
    with pytest.raises((ValueError, TypeError)):
        set_configured_user_data_dir("  ", environ={},
                                     config_dir=tmp_path)


def test_browser_env_nonstring_ignored(tmp_path):
    from friday.config.browser_config import get_configured_profile
    assert get_configured_profile(
        {"JARVIS_CHROME_PROFILE": 123}, config_dir=tmp_path) is None


# ---------------------------------------------------------------- onboarding
def _spec(**kw):
    from friday.onboarding.models import ModelSpec
    base = dict(id="m", role="tts", filename="m.bin",
                url="https://example.com/m.bin", licence="MIT",
                approx_bytes=4, exact_bytes=4, sha256="a" * 64,
                hash_verified=True, pinned=True)
    base.update(kw)
    return ModelSpec(**base)


@pytest.mark.parametrize("bad", ["false", 1, None])
def test_download_consent_strict(tmp_path, bad):
    from friday.onboarding.models import ModelDownloader
    called = []
    dl = ModelDownloader(tmp_path, opener=lambda u, h: called.append(u),
                         free_space=lambda p: 10 ** 12)
    assert dl.download(_spec(), consent=bad).status == "needs_consent"
    assert called == []


@pytest.mark.parametrize("bad", ["false", 1, None])
def test_download_allow_unverified_strict(tmp_path, bad):
    from friday.onboarding.models import ModelDownloader
    dl = ModelDownloader(tmp_path, free_space=lambda p: 10 ** 12)
    out = dl.download(_spec(hash_verified=False), consent=True,
                      allow_unverified=bad)
    assert out.status == "unverified_hash"


def test_download_hash_verified_string_false(tmp_path):
    from friday.onboarding.models import ModelDownloader
    dl = ModelDownloader(tmp_path, free_space=lambda p: 10 ** 12)
    out = dl.download(_spec(hash_verified="false",
                            sha256="a" * 64), consent=True)
    assert out.status == "unverified_hash"


def test_state_hash_verified_not_fabricated(tmp_path):
    from friday.onboarding.models import ModelDownloader
    (tmp_path / "m.bin").write_bytes(b"1234")
    dl = ModelDownloader(tmp_path)
    st = dl.state(_spec(hash_verified=False, sha256=None), verify=True)
    assert st["hash_verified"] is False


def test_state_verify_string_false_no_hash_claim(tmp_path):
    from friday.onboarding.models import ModelDownloader
    (tmp_path / "m.bin").write_bytes(b"1234")
    dl = ModelDownloader(tmp_path)
    assert dl.state(_spec(), verify="false")["hash_verified"] is False


def test_model_path_traversal_refused(tmp_path):
    from friday.onboarding.models import ModelDownloader
    dl = ModelDownloader(tmp_path, free_space=lambda p: 10 ** 12)
    for spec in (_spec(filename="../evil.bin"),
                 _spec(extract_to="../evil", required_member="x"),
                 _spec(required_member="../evil")):
        # Traversal spec is unknown, never missing/corrupt
        # (which would invite a download into the escape).
        assert dl.state(spec)["status"] == "unknown"
        assert dl.installed(spec) is False
        assert dl.download(spec, consent=True).status == "error"


def test_download_corrupt_opener_shapes(tmp_path):
    from friday.onboarding.models import ModelDownloader
    for opener in (
            lambda u, h: ("200", {}, [b"1234"]),
            lambda u, h: (200, "junk", [b"1234"]),
            lambda u, h: (200, {}, "1234"),
            lambda u, h: (200, {"content-length": "-5"}, [b"1234"]),
            lambda u, h: (206, {}, [b"1234"])):
        dl = ModelDownloader(tmp_path, opener=opener,
                             free_space=lambda p: 10 ** 12)
        out = dl.download(_spec(), consent=True)
        assert out.status != "installed", opener


def test_download_free_space_corrupt(tmp_path):
    from friday.onboarding.models import ModelDownloader
    for free in (lambda p: "lots", lambda p: float("nan"),
                 lambda p: -1):
        dl = ModelDownloader(tmp_path, free_space=free)
        out = dl.download(_spec(), consent=True)
        assert out.status == "error"
        assert "malformed free space" in out.detail


def test_download_cancel_corrupt_fails_closed(tmp_path):
    from friday.onboarding.models import ModelDownloader
    called = []
    dl = ModelDownloader(
        tmp_path, opener=lambda u, h: called.append(u),
        free_space=lambda p: 10 ** 12)
    out = dl.download(_spec(), consent=True, cancel=True)
    assert out.status == "cancelled"
    assert called == []


@pytest.mark.parametrize("bad", ["false", 1, None])
def test_jobs_consent_strict(tmp_path, bad):
    from friday.onboarding.jobs import DownloadManager
    ran = []
    fake = SimpleNamespace(
        state=lambda spec: {"status": "missing", "partial_bytes": 0},
        download=lambda *a, **k: ran.append(1))
    mgr = DownloadManager(tmp_path, downloader_factory=lambda: fake)
    snap = mgr.start([_spec()], consent=bad)
    assert snap["status"] == "needs_consent"
    assert ran == []


def test_jobs_wait_timeout_bounded(tmp_path):
    from friday.onboarding.jobs import DownloadManager
    mgr = DownloadManager(tmp_path)
    mgr._thread = threading.Thread(target=lambda: time.sleep(0.05),
                                   daemon=True)
    mgr._thread.start()
    snap = mgr.wait(timeout=float("nan"))  # must not raise/hang
    assert snap["status"] == "idle"


def test_jobs_corrupt_downloader_result(tmp_path):
    from friday.onboarding.jobs import DownloadManager
    from friday.onboarding.models import DownloadResult
    fake = SimpleNamespace(
        state=lambda spec: {"status": "missing",
                            "partial_bytes": "lots"},
        download=lambda spec, **k: DownloadResult(
            "banana", f"detail {SECRET}", bytes_downloaded=-5))
    mgr = DownloadManager(tmp_path, downloader_factory=lambda: fake)
    mgr.start([_spec()], consent=True)
    snap = mgr.wait(timeout=5)
    assert snap["status"] == "error"
    assert snap["bytes_downloaded"] == 0
    assert snap["total_bytes"] == 4
    assert SECRET not in json.dumps(snap)


def test_jobs_progress_corrupt_no_crash(tmp_path):
    from friday.onboarding.jobs import DownloadManager
    mgr = DownloadManager(tmp_path)
    mgr._job = {"id": "x", "status": "running", "attempt": 1,
                "detail": "", "started_at": 0, "finished_at": None,
                "models": [{"id": "m", "role": "tts",
                            "filename": "m.bin", "status": "downloading",
                            "detail": "", "path": "",
                            "bytes_downloaded": 0, "total_bytes": 4,
                            "percent": 0.0, "resumable": False}]}
    mgr._progress("m", float("nan"), -10)
    mgr._progress("m", "lots", "many")
    snap = mgr.snapshot()
    # Corrupt progress updates are ignored, not clamped
    # into invented progress.
    assert snap["percent"] == 0.0
    assert snap["bytes_downloaded"] == 0
    assert snap["total_bytes"] == 4


# ---------------------------------------------------------------- shell
def _conf():
    return {
        "app": {"windows": [
                    {"label": "orb", "alwaysOnTop": True,
                     "decorations": False, "transparent": True,
                     "skipTaskbar": True, "url": "orb.html"},
                    {"label": "panel", "visible": False,
                     "url": "panel.html"}],
                "withGlobalTauri": True,
                "security": {"csp": "default-src 'self'; "
                             "frame-src http://127.0.0.1:8765; "
                             "connect-src 'self' "
                             "http://127.0.0.1:8765"}},
        "bundle": {"createUpdaterArtifacts": True,
                   "targets": ["nsis"], "active": False,
                   "icon": ["icon.ico"],
                   "resources": {"../jarvis-daemon": "jarvis-daemon"},
                   "windows": {"nsis": {"installMode": "currentUser"}}},
        "plugins": {"updater": {
            "endpoints": ["https://example.org/releases/latest.json"],
            "pubkey": ""}},
        "identifier": "com.example.jarvis", "version": "1.2.3"}


def test_shell_corrupt_types_problems_not_crash():
    from friday.shell.validate import (
        validate_capabilities, validate_latest_json,
        validate_tauri_config)
    assert validate_tauri_config("junk")
    assert validate_tauri_config({"app": [], "bundle": "x",
                                  "plugins": [], "identifier": 3})
    assert validate_capabilities({"a": "junk"})
    assert validate_capabilities({"a": {"windows": "panel",
                                        "permissions": "fs:default"}})
    assert validate_latest_json({"version": 1, "platforms": []})
    assert validate_latest_json({"version": "1.2.3",
                                 "platforms": {"windows-x86_64": "x"}})


@pytest.mark.parametrize("field", ["alwaysOnTop", "transparent"])
def test_shell_orb_bool_strict(field):
    from friday.shell.validate import validate_tauri_config
    conf = _conf()
    conf["app"]["windows"][0][field] = "false"
    assert f"orb must be {field} (true)" in \
        validate_tauri_config(conf)


def test_shell_csp_duplicate_directive_and_bad_port():
    from friday.shell.validate import _validate_csp
    csp = ("default-src 'self'; script-src 'unsafe-inline'; "
           "script-src 'self'; frame-src http://127.0.0.1:99999")
    problems = _validate_csp(csp)
    assert any("unsafe-inline" in p for p in problems)
    assert any("frame-src" in p for p in problems)


def test_shell_version_and_endpoint_strict():
    from friday.shell.validate import validate_tauri_config
    conf = _conf()
    conf["version"] = "1.2.3evil"
    conf["plugins"]["updater"]["endpoints"] = [
        "https://user:pass@updates.example.org/latest.json"]
    problems = validate_tauri_config(conf)
    assert any("version" in p for p in problems)
    assert any("endpoint" in p for p in problems)
    assert "pass" not in " ".join(problems)


def test_shell_capability_case_and_type():
    from friday.shell.validate import validate_capabilities
    problems = validate_capabilities(
        {"a": {"windows": ["panel"],
               "permissions": ["FS:default", {"identifier": 3},
                               " updater:default"]}},
        {"panel", "orb"})
    assert any("forbidden broad permission" in p
               for p in problems)
    assert any("malformed permission entry" in p
               for p in problems)


def test_shell_targets_string_not_substring_pass():
    from friday.shell.validate import validate_tauri_config
    conf = _conf()
    conf["bundle"]["targets"] = "nsis-lookalike"
    assert any("targets" in p for p in validate_tauri_config(conf))
