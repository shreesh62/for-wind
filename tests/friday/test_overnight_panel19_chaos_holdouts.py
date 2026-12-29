"""Overnight panel19 chaos holdouts: panel/orb/API/daemon.

Fakes/TestClient only; voice off, no network/Windows/PC.
Each test pins a chaos shape found by probing base 52efb6f5:
seq-reset reconnect, restore cancel wedge, daemon-kill card
truth, control-char labels, corrupt-number settings brick,
and pause-all/resume re-drive.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace as NS


def test_events_since_future_seq_is_a_gap():
    # Daemon restart resets seq to 1; a reconnecting client
    # holding since=9999 must be told to resnapshot, not
    # silently starved until the new seq catches up.
    from friday.overlay.progress import ProgressTracker
    tracker = ProgressTracker()
    tid = tracker.create_task("job")
    tracker.task_started(tid)
    latest = tracker.snapshot()["latest_seq"]
    assert tracker.events_since(latest)["gap"] is False
    future = tracker.events_since(latest + 5000)
    assert future["gap"] is True
    assert future["latest_seq"] == latest
    assert future["events"] == []


def test_sse_stream_future_since_replays_live_events(tmp_path):
    # Same restart shape through the real SSE route: snapshot
    # first, then live events must still arrive (cursor must
    # reset to the snapshot seq, not spin on gap snapshots).
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.profile import Profile, ProfileStore
    panel = PanelState(profile=Profile(user_name="T"),
                       store=ProfileStore(tmp_path))
    client = TestClient(
        create_jarvis_api(panel=panel, api_key="testkey123"),
        raise_server_exceptions=False)
    headers = {"X-API-Key": "testkey123"}

    def emit_later():
        time.sleep(0.4)
        tid = panel.progress.create_task("live after restart")
        panel.progress.task_started(tid)

    threading.Thread(target=emit_later, daemon=True).start()
    with client.stream(
            "GET",
            "/api/panel/progress/stream?since=99999"
            "&max_seconds=3",
            headers=headers) as resp:
        assert resp.status_code == 200
        body = "".join(resp.iter_text())
    assert "live after restart" in body
    # Gap handling must not spam unbounded snapshots.
    assert body.count("event: snapshot") <= 3


def test_restore_cancel_requested_queued_and_waiting_terminal():
    # Restart between cancel request and executor confirm:
    # queued/waiting cards with cancel_requested wedged
    # non-terminal forever (request_cancel was a no-op True,
    # every affordance False, orb waiting/thinking forever).
    from friday.overlay.progress import ProgressTracker
    tracker = ProgressTracker()
    tracker.restore_state({"tasks": [
        {"id": "q1", "goal": "g", "state": "queued",
         "cancel_requested": True},
        {"id": "w1", "goal": "g", "state": "waiting_approval",
         "cancel_requested": True, "approval_id": "ap1"},
        {"id": "q2", "goal": "g", "state": "queued"},
    ]})
    for tid in ("q1", "w1"):
        card = tracker.get(tid)
        assert card["state"] == "killed", card
        assert card["can_cancel"] is False
    assert tracker.get("q2")["state"] == "queued"
    assert tracker.snapshot()["orb_state"] == "thinking"


def _daemon(tmp_path):
    from friday.daemon.core import JarvisDaemon
    from friday.overlay.progress import ProgressTracker
    d = object.__new__(JarvisDaemon)
    progress = ProgressTracker()
    tid = progress.create_task("running job")
    progress.task_started(tid)
    persisted = []
    d.panel = NS(
        paused=False,
        kill=NS(tripped=False,
                trip=lambda: setattr(d.panel.kill, "tripped", True)),
        scheduler=NS(active_summary=lambda: {
            "count": 0, "next_run": None, "watchers": 0}),
        tasks={tid: NS(id=tid, status="running", result="")},
        approvals={},
        orb_state=NS(value="acting"),
        progress=progress,
        task_ledger=NS(record=lambda *a: None),
        persist_inbox=lambda: persisted.append(True) or True,
        heartbeat=NS(beat=lambda: None))
    d.state_dir = Path(tmp_path)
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
    d.supervisor = NS(running=False, status=lambda: {},
                      stop=lambda timeout=5.0: True,
                      start=lambda first_tick_delay=True: None,
                      reset_tripped=lambda: [])
    d.lock = NS(held=False, lost=False, last_error="",
                heartbeat=lambda: True, release=lambda: True)
    d.logger = NS(info=lambda *a: None,
                  warning=lambda *a: None)
    d.presence_probe = None
    d._control_seen = 0.0
    d._control_seen_id = ""
    d._control_seen_ids = []
    return d, tid, persisted


def test_daemon_kill_terminalises_progress_card_and_persists(
        tmp_path):
    # Panel /kill terminalised progress cards; daemon kill
    # (conversation + /daemon/kill) left the card "running"
    # with cancel flag clear, and never persisted the inbox,
    # so a restart resurrected the task as queued work.
    d, tid, persisted = _daemon(tmp_path)
    status = d.kill()
    assert status["state"] == "killed"
    assert d.panel.tasks[tid].status == "killed"
    card = d.panel.progress.get(tid)
    assert card["state"] == "killed", card
    assert d.panel.progress.snapshot()["active"] == 0
    assert persisted, "kill must persist the inbox"


def test_daemon_status_orb_says_killed_not_error(tmp_path):
    # Panel orb aggregate says "killed"; daemon status /
    # orb_status / heartbeat said raw "error", masking the
    # kill switch as a generic failure on the tray surface.
    d, tid, _ = _daemon(tmp_path)
    d.kill()
    assert d.status()["orb"] == "killed"
    assert d.orb_status()["orb"] == "killed"
    d.panel.kill.tripped = "false"  # corrupt: unknown, not idle
    assert d.status()["orb"] == "unknown"


def test_safe_text_strips_control_and_surrogate_chars():
    # Null bytes / ANSI escapes / lone surrogates in a command
    # survived into progress goals, events and overlay labels
    # (log/terminal injection, unencodable JSON payloads).
    from friday.overlay.privacy import safe_goal, safe_text
    for raw in ("hi\x00there", "esc\x1b[31mred\x1b[0m",
                "bell\x07back\x08space", "del\x7fchar",
                "lone\ud800surrogate"):
        out = safe_text(raw)
        assert all(ord(c) >= 32 and ord(c) != 127
                   and not 0xD800 <= ord(c) <= 0xDFFF
                   for c in out), (raw, out)
        assert safe_goal(raw) == out or safe_goal(raw)
    assert safe_text("مرحبا 🎉 open") == "مرحبا 🎉 open"
    assert safe_text("tab\there") == "tab here"


def test_corrupt_number_setting_does_not_brick_profile(tmp_path):
    # TOML nan/inf (or a >64-bit int via import) loaded into
    # settings, then every save (toggle flip included) failed
    # validation forever. The corrupt value must drop to the
    # registry default on load, like corrupt toggles do.
    from friday.profile import ProfileStore
    root = tmp_path / "profiles"
    (root / "t").mkdir(parents=True)
    (root / "t" / "profile.toml").write_text(
        '[identity]\nuser_name = "T"\n[settings]\n'
        '"voice.speed" = nan\n"ui.orb_always_visible" = true\n'
        '"nested" = { "x" = inf, "y" = 2 }\n',
        encoding="utf-8")
    store = ProfileStore(root)
    profile = store.load("t")
    assert "voice.speed" not in profile.settings
    assert profile.settings["ui.orb_always_visible"] is True
    assert profile.settings["nested"] == {"y": 2}
    assert profile.validate() == []
    store.save(profile)  # must not raise
    from friday.profile import Profile
    imported = Profile.from_dict({
        "identity": {"user_name": "T"},
        "settings": {"big": 2 ** 70, "ok": 1,
                     "lst": [float("inf"), 3]}})
    assert imported.settings == {"ok": 1, "lst": [3]}
    assert imported.validate() == []


def test_pause_all_then_resume_redrives_queued_task(tmp_path):
    # A task submitted while paused claimed queued in
    # _begin_task_execution and its executor thread ended;
    # daemon resume flipped the flag but nothing ever
    # re-drove the task: queued forever, orb thinking.
    from friday.api.routes.panel import PanelState, PanelTask
    from friday.profile import Profile, ProfileStore
    panel = PanelState(profile=Profile(user_name="T"),
                       store=ProfileStore(tmp_path))
    ran = []

    async def run_goal(goal, task_id="", on_waiting=None):
        ran.append(goal)
        return {"status": "done", "verified": True,
                "detail": "verified done", "state": {}}

    panel.operator = object()  # surface present (fake)
    panel.agents = NS(run_goal=run_goal)
    panel.paused = True
    panel.daemon.paused = True
    task = PanelTask("pausedtask1", "summarise the report",
                     "queued")
    panel.tasks[task.id] = task
    panel.progress.create_task(task.goal, task_id=task.id)
    from friday.api.routes.panel import _execute_task
    _execute_task(panel, NS(bridge=None), task)
    deadline = time.time() + 5
    while time.time() < deadline and not task.result:
        time.sleep(0.05)
    assert task.status == "queued"
    assert "paused" in task.result
    assert ran == []
    panel.daemon.resume()
    deadline = time.time() + 5
    while time.time() < deadline and task.status != "done":
        time.sleep(0.05)
    assert ran == ["summarise the report"]
    assert task.status == "done", (task.status, task.result)
    assert panel.progress.get(task.id)["state"] == "done"
