"""Audit-hard holdouts (stream C): panel numeric XSS, config
NaN/str validation, unbounded queues + progress notify under lock,
unbounded reads, CDP local exposure. Unseen variations, general
fixes only."""
import json
import math
import re
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------- panel XSS
def test_panel_numeric_slots_coerced_not_raw():
    html = (ROOT / "friday/ui/panel.html").read_text(encoding="utf-8")
    assert "const num =" in html
    # Every formerly-raw numeric interpolation now goes via num().
    for raw in ("${m.percent}", "${t.queue_position}",
                "${st.attempts}", "${t.steps_total}",
                "${t.steps_done}", "h.locked_seconds +",
                'aria-checked="${t.enabled}"'):
        assert raw not in html, raw
    for coerced in ("num(m.percent)", "num(t.queue_position)",
                    "num(st.attempts)", "num(t.steps_total, null)",
                    "num(h.locked_seconds)"):
        assert coerced in html, coerced


# ---------------------------------------------------------- config
def test_registry_rejects_nan_inf_huge_and_wrong_types():
    from friday.profile.registry import SettingSpec, SettingsRegistry
    bounded = SettingSpec("x.speed", "float", 1.0, "d",
                          minimum=0.0, maximum=2.0)
    for bad in (math.nan, math.inf, -math.inf, "1.0", True, None):
        with pytest.raises(ValueError):
            bounded.validate(bad)
    unbounded = SettingSpec("x.ratio", "float", 1.0, "d")
    for bad in (math.nan, math.inf, 10 ** 400):
        with pytest.raises(ValueError):
            unbounded.validate(bad)
    assert unbounded.validate(3) == 3.0
    int_spec = SettingSpec("x.count", "int", 1, "d")
    for bad in (True, 1.5, "3", 10 ** 30):
        with pytest.raises(ValueError):
            int_spec.validate(bad)
    str_spec = SettingSpec("x.name", "str", "", "d")
    with pytest.raises(ValueError):
        str_spec.validate("a" * 100000)
    with pytest.raises(ValueError):
        str_spec.validate(42)
    choice = SettingSpec("x.mode", "choice", "a", "d",
                         choices=["a", True])
    with pytest.raises(ValueError):
        choice.validate(1)          # 1 == True must not satisfy
    assert choice.validate(True) is True
    # Malformed declarations fail at registration.
    reg = SettingsRegistry()
    with pytest.raises(ValueError):
        reg.register(SettingSpec("y.bad", "float", 1.0, "d",
                                 minimum=5.0, maximum=1.0))
    with pytest.raises(ValueError):
        reg.register(SettingSpec("y.nan", "float", 1.0, "d",
                                 minimum=math.nan))
    with pytest.raises(ValueError):
        reg.register(SettingSpec("y.choices", "choice", "a", "d"))


def test_profile_from_dict_strict_types():
    from friday.profile.model import Profile
    for bad in (
            {"autonomy": {"toggles": {"browser": 2.9}}},
            {"autonomy": {"toggles": {"browser": "2"}}},
            {"autonomy": {"toggles": {"browser": True}}},
            {"standing_rules": [{"toggle": "browser",
                                 "cap": "nan"}]},
            {"standing_rules": [{"toggle": "browser",
                                 "cap": math.inf}]},
            {"standing_rules": [{"toggle": "browser", "cap": True}]},
            {"schema_version": "1"},
            {"identity": {"user_name": {"nested": 1}}},
    ):
        with pytest.raises(ValueError):
            Profile.from_dict(bad)
    ok = Profile.from_dict({
        "autonomy": {"toggles": {"browser": 2}},
        "standing_rules": [{"toggle": "shopping_payments",
                            "cap": 50}]})
    assert ok.toggle_levels == {"browser": 2}
    assert ok.standing_rules[0].cap == 50.0


def test_overlay_settings_numeric_str_bool_fall_back():
    from friday.overlay.cursor import OverlaySettings
    s = OverlaySettings.from_dict(
        {"fps": "60", "idle_hide_s": True,
         "max_arrival_wait_ms": math.nan})
    assert s.fps == 60 and s.idle_hide_s == 2.5
    assert s.max_arrival_wait_ms == 650.0
    s = OverlaySettings.from_dict({"fps": 30, "idle_hide_s": 5})
    assert s.fps == 30 and s.idle_hide_s == 5.0


def test_panel_numeric_models_reject_nan_inf():
    from pydantic import ValidationError
    from friday.api.routes.panel import (
        JobCreate, OverlaySettingsUpdate, QueueCreate,
        TerminalRun, VoiceSettings)
    for model, kwargs in (
            (VoiceSettings, {"speed": math.nan}),
            (VoiceSettings, {"volume": math.inf}),
            (TerminalRun, {"command": "x", "timeout_s": math.nan}),
            (OverlaySettingsUpdate, {"fps": 0}),
            (OverlaySettingsUpdate, {"idle_hide_s": math.inf}),
            (JobCreate, {"goal": "g", "run_at": math.nan}),
            (JobCreate, {"goal": "g", "weekday": 9}),
            (QueueCreate, {"goal": "g", "ttl_seconds": math.nan}),
    ):
        with pytest.raises(ValidationError):
            model(**kwargs)


# ---------------------------------------------------------- queues
def test_progress_listener_not_under_lock_and_ordered():
    from friday.overlay.progress import ProgressTracker
    tracker = ProgressTracker()
    seen = []

    def listener(ev):
        # Needs the tracker from another thread: deadlocked when
        # listeners ran under the state lock.
        done = []
        th = threading.Thread(
            target=lambda: done.append(tracker.snapshot()))
        th.start()
        th.join(5)
        assert not th.is_alive(), "listener deadlocked tracker"
        seen.append(ev.seq)

    tracker.add_listener(listener)
    tid = tracker.create_task("goal")
    tracker.task_started(tid)
    tracker.task_done(tid)
    assert seen == sorted(seen) and len(seen) == 3


def test_progress_reentrant_listener_queues_in_order():
    from friday.overlay.progress import ProgressTracker
    tracker = ProgressTracker()
    order = []

    def listener(ev):
        order.append(ev.kind)
        if ev.kind == "task_queued":
            tracker.note("t1", "from listener")

    tracker.add_listener(listener)
    tracker.create_task("goal", task_id="t1")
    assert order == ["task_queued", "note"]


def test_progress_listener_and_task_caps():
    from friday.overlay.progress import ProgressTracker
    tracker = ProgressTracker()
    fn = lambda ev: None  # noqa: E731
    assert tracker.add_listener(fn)
    assert tracker.add_listener(fn)  # dedupe, not a second slot
    for _ in range(ProgressTracker.MAX_LISTENERS + 5):
        tracker.add_listener(lambda ev: None)
    assert len(tracker._listeners) == ProgressTracker.MAX_LISTENERS
    small = ProgressTracker()
    small.MAX_ACTIVE_TASKS = 3
    ids = [small.create_task(f"g{i}") for i in range(5)]
    assert ids.count("") == 2


def test_win32_overlay_wake_coalesces():
    from friday.overlay.win32_overlay import Win32OverlayService

    class Cursor:
        settings = None
    svc = Win32OverlayService(Cursor())
    for _ in range(100):
        svc.wake()
    assert svc._queue.qsize() <= 8
    svc.stop()  # stop still gets through a full queue
    kinds = []
    while not svc._queue.empty():
        kinds.append(svc._queue.get_nowait()[0])
    assert "stop" in kinds


def test_cloud_queue_ttl_and_caps(tmp_path):
    from friday.cloudqueue.core import (
        LocalQueue, QueueError, MAX_TERMINAL_KEPT)
    q = LocalQueue(tmp_path)
    for bad in (math.nan, math.inf, "60", True, 0, -1):
        with pytest.raises(QueueError):
            q.enqueue("goal", ttl_seconds=bad)
    task = q.enqueue("goal")
    q.fail(task.idempotency_key, "done")
    view = q.status_view()
    assert view["counts"] == {"failed": 1}
    assert len(q.list(limit=10 ** 9)) <= 1500
    # Terminal history prunes to the cap on status/enqueue.
    for i in range(MAX_TERMINAL_KEPT + 10):
        t = q.enqueue(f"g{i}")
        q.fail(t.idempotency_key, "x")
    q.status_view()
    assert len(q.list("failed")) <= MAX_TERMINAL_KEPT


# ---------------------------------------------------------- reads
def test_bounded_io_caps_and_tail(tmp_path):
    from friday.bounded_io import (
        OversizedFileError, iter_lines_capped, read_bytes_capped,
        read_prefix, tail_lines)
    p = tmp_path / "big.txt"
    p.write_bytes(b"x" * 100000)
    with pytest.raises(OversizedFileError):
        read_bytes_capped(p, 1000)
    data, truncated = read_prefix(p, 1000)
    assert len(data) == 1000 and truncated
    lines = tmp_path / "log.jsonl"
    lines.write_text("".join(
        json.dumps({"n": i}) + "\n" for i in range(5000)), encoding="utf-8")
    tail = tail_lines(lines, 3, max_bytes=4096)
    assert [json.loads(l)["n"] for l in tail] == [4997, 4998, 4999]
    long_line = tmp_path / "long.jsonl"
    long_line.write_text("y" * 5000 + "\n{\"ok\": 1}\n", encoding="utf-8")
    got = list(iter_lines_capped(long_line, max_line_bytes=100))
    assert len(got[0]) == 100 and json.loads(got[1]) == {"ok": 1}


def test_audit_logs_tail_read_and_stream_verify(tmp_path):
    from friday.mechanisms import TaskLedger
    from friday.repair.core import AuditTrail
    ledger = TaskLedger(tmp_path / "ledger.jsonl")
    for i in range(50):
        ledger.record(f"t{i}", "done")
    assert ledger.verify()
    assert [e["task"] for e in ledger.entries(2)] == ["t48", "t49"]
    trail = AuditTrail(tmp_path / "audit.jsonl")
    for i in range(50):
        trail.record("event", n=i)
    assert trail.verify()
    assert [e["n"] for e in trail.entries(2)] == [48, 49]
    # Tamper: streamed verify still catches it.
    rows = (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    row = json.loads(rows[10])
    row["n"] = 999
    rows[10] = json.dumps(row)
    (tmp_path / "audit.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
    assert not trail.verify()


def test_scheduler_fingerprint_prefix_only(tmp_path):
    from friday.brain.scheduler import _fingerprint
    p = tmp_path / "watched.log"
    with open(p, "wb") as fh:
        fh.seek(50 * 1024 * 1024)
        fh.write(b"tail")
    fp = _fingerprint(str(p))
    assert fp != "missing" and ":" in fp


# ---------------------------------------------------------- CDP
def test_cdp_launch_args_loopback_no_allow_origins():
    from friday.actions.chrome_profiles import (
        ChromeProfile, ChromeProfileSelection,
        real_chrome_launch_args)
    selection = ChromeProfileSelection(
        mode="selected",
        profile=ChromeProfile(directory="Profile 1",
                              display_name="P1",
                              user_data_dir="/tmp/User Data"),
        user_data_dir="/tmp/User Data")
    args = real_chrome_launch_args(
        "/opt/google/chrome/chrome", selection,
        debugging_port=45678)
    assert "--remote-debugging-address=127.0.0.1" in args
    assert "--remote-debugging-port=45678" in args
    assert "--profile-directory=Profile 1" in args
    assert not any("allow-origins" in a for a in args)
    lanes = (ROOT / "friday/human/lanes.py").read_text(encoding="utf-8")
    assert "remote-allow-origins" not in lanes


def test_cdp_endpoint_strict_shape():
    from friday.actions.chrome_profiles import (
        ChromeProfileError, verify_cdp_is_real_chrome)
    payload = {"Browser": "Chrome/130.0", "User-Agent": "Chrome"}
    ok = verify_cdp_is_real_chrome(
        "http://127.0.0.1:45678", opener=lambda u, t: payload)
    assert ok["is_real_chrome"]
    for bad in ("http://localhost:45678",
                "http://127.0.0.1:45678/json/version",
                "http://user@127.0.0.1:45678",
                "http://127.0.0.1:45678?x=1",
                "http://127.0.0.1:80",
                "https://127.0.0.1:45678",
                "http://192.168.1.5:45678"):
        with pytest.raises(ChromeProfileError):
            verify_cdp_is_real_chrome(
                bad, opener=lambda u, t: payload)


def test_cdp_default_port_ephemeral_not_9222():
    import inspect
    from friday.actions.browser_controller import BrowserController
    from friday.actions.chrome_launcher import (
        allocate_ephemeral_port, ensure_chrome_debug)
    assert inspect.signature(
        ensure_chrome_debug).parameters["port"].default is None
    assert inspect.signature(
        BrowserController.__init__).parameters[
            "remote_debug_port"].default is None
    port = allocate_ephemeral_port()
    assert 1024 <= port <= 65535 and port != 9222
    bridge = (ROOT / "friday/bridge.py").read_text(encoding="utf-8")
    assert 'CHROME_REMOTE_DEBUG_PORT", "9222"' not in bridge
