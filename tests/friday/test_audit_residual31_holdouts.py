"""Audit residual31 holdouts: documented caveats from fixes27/28/30.

(1) GET /router/local must be read-only; probing/attaching is a
    POST behind the origin+auth guard.
(2) Panel command/conversation concurrency is bounded by the
    shared legacy command slots with an honest busy/409.
(3) A killed/terminal task status wins over an executor or
    operator finishing afterwards.
(4) Profile.level() never crashes or consents on corrupt toggles.
(5) Voice preview never claims "playing" under kill or when
    playback refused the audio.

Synthetic state only; voice off; fakes/TestClient only.
"""
from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.api.routes.panel import PanelState, PanelTask, _execute_task
from friday.human import (
    HumanOperator, KillSwitch, Observation, RoutineStep, RoutineStore)
from friday.profile import (
    AutonomyLevel, CredentialBroker, InMemoryBackend, Profile,
    ProfileGate, ProfileStore)


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def make_panel(tmp_path, profile=None):
    profile = profile or Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def make_client(panel):
    app = create_jarvis_api(api_key="", panel=panel)
    return app, TestClient(app, raise_server_exceptions=False)


def wait_terminal(task, timeout=10.0):
    deadline = time.time() + timeout
    while task.status in ("queued", "running") \
            and time.time() < deadline:
        time.sleep(0.02)
    # Executor bookkeeping (ledger/persist) trails the status.
    time.sleep(0.2)
    return task


# ------------------------------------------- (1) router/local GET
def test_router_local_get_is_read_only_probe_is_post(
        tmp_path, monkeypatch):
    panel = make_panel(tmp_path)
    panel.local_models = {
        "status": "ready", "detected": {"local-ollama": ["m1"]},
        "memory_models": {"embedder": None, "reranker": None,
                          "detached": []}}
    calls = {"detect": 0, "attach": 0}

    def fake_detect(router_service, **kwargs):
        calls["detect"] += 1
        return {"detected": {"local-ollama": ["m2"]}, "errors": {},
                "available": True}

    def fake_attach(router_service, brain, local_models):
        calls["attach"] += 1
        return {"embedder": "m2@local", "reranker": None,
                "detached": []}

    monkeypatch.setattr(
        "friday.wiring.detect_local_models", fake_detect)
    monkeypatch.setattr(
        "friday.wiring.attach_memory_models", fake_attach)
    _app, client = make_client(panel)
    with client as c:
        body = c.get("/api/panel/router/local").json()
        assert body["local"]["detected"] == {
            "local-ollama": ["m1"]}
        assert calls == {"detect": 0, "attach": 0}
        # Cross-origin probe attempt: refused, nothing probed.
        r = c.post("/api/panel/router/local/probe",
                   headers={"Origin": "https://evil.example"})
        assert r.status_code == 403
        assert calls == {"detect": 0, "attach": 0}
        # Same-origin/no-origin POST probes and attaches.
        r = c.post("/api/panel/router/local/probe")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["local"]["detected"] == {
            "local-ollama": ["m2"]}
        assert body["memory_models"]["embedder"] == "m2@local"
        assert calls == {"detect": 1, "attach": 1}
        # GET now serves the probed snapshot, still read-only.
        body = c.get("/api/panel/router/local").json()
        assert body["local"]["detected"] == {
            "local-ollama": ["m2"]}
        assert calls == {"detect": 1, "attach": 1}


# ------------------------------------------- (2) command slots
def _drain_slots(app):
    slots = app.state.ctx.command_slots
    acquired = 0
    while slots.acquire(blocking=False):
        acquired += 1
    return slots, acquired


def test_panel_command_and_conversation_bounded_by_slots(tmp_path):
    panel = make_panel(tmp_path)
    handled = []
    panel.conversation.handle = lambda *a, **k: handled.append(a) or {
        "answer": "hi", "status": "answered", "routine": "",
        "task": None}
    app, client = make_client(panel)
    slots, acquired = _drain_slots(app)
    assert acquired == 8
    try:
        with client as c:
            r = c.post("/api/panel/command",
                       json={"text": "hello there friend"})
            assert r.status_code == 409, r.text
            assert r.json() == {
                "detail": "busy: too many commands in flight; "
                          "try again shortly"}
            r = c.post("/api/panel/conversation",
                       json={"text": "hello there friend"})
            assert r.status_code == 409, r.text
            assert handled == []
            # Safety controls are never slot-starved.
            r = c.post("/api/panel/command", json={"text": "kill"})
            assert r.status_code == 200, r.text
    finally:
        for _ in range(acquired):
            slots.release()


def test_panel_command_slot_released_after_run(tmp_path):
    panel = make_panel(tmp_path)
    panel.conversation.handle = lambda *a, **k: {
        "answer": "hi", "status": "answered", "routine": "",
        "task": None}
    app, client = make_client(panel)
    with client as c:
        r = c.post("/api/panel/command",
                   json={"text": "hello there friend"})
        assert r.status_code == 200, r.text
    slots, acquired = _drain_slots(app)
    try:
        assert acquired == 8
    finally:
        for _ in range(acquired):
            slots.release()


# ------------------------------------------- (3) killed wins
def test_executor_finish_after_kill_does_not_overwrite(tmp_path):
    panel = make_panel(tmp_path)
    panel.operator = SimpleNamespace()  # agent path

    async def run_goal(goal, task_id="", **_kw):
        # Kill cleanup lands while the executor is finishing.
        panel.kill.trip()
        task.status = "killed"
        task.result = "kill switch tripped"
        return {"status": "done", "verified": True,
                "detail": "all done", "state": {}}

    panel.agents.run_goal = run_goal
    task = PanelTask("t-kill", "research something obscure zzz")
    panel._add_task(task)
    panel.progress.create_task(task.goal, task_id=task.id)
    _execute_task(panel, SimpleNamespace(bridge=None), task)
    wait_terminal(task)
    assert task.status == "killed"
    assert task.result == "kill switch tripped"
    card = panel.progress.get(task.id)
    assert card["state"] == "killed"


def test_executor_exception_after_kill_stays_killed(tmp_path):
    panel = make_panel(tmp_path)
    panel.operator = SimpleNamespace()

    async def run_goal(goal, task_id="", **_kw):
        panel.kill.trip()
        task.status = "killed"
        task.result = "kill switch tripped"
        raise RuntimeError("late failure")

    panel.agents.run_goal = run_goal
    task = PanelTask("t-kill-exc", "research something obscure zzz")
    panel._add_task(task)
    _execute_task(panel, SimpleNamespace(bridge=None), task)
    wait_terminal(task)
    assert task.status == "killed"


@pytest.mark.parametrize("terminal", ["killed", "done", "denied"])
def test_executor_never_resurrects_terminal_task(tmp_path, terminal):
    panel = make_panel(tmp_path)
    panel.operator = SimpleNamespace()
    ran = []

    async def run_goal(goal, task_id="", **_kw):
        ran.append(goal)
        return {"status": "done", "verified": True,
                "detail": "done", "state": {}}

    panel.agents.run_goal = run_goal
    task = PanelTask("t-term", "research something obscure zzz")
    task.status = terminal
    task.result = "already terminal"
    panel._add_task(task)
    # Kill already reset: only the terminal status protects it.
    assert panel.kill.tripped is False
    _execute_task(panel, SimpleNamespace(bridge=None), task)
    time.sleep(0.5)
    assert ran == []
    assert task.status == terminal
    assert task.result == "already terminal"


class _KillOnOpenSurface:
    name = "browser"

    def __init__(self, kill):
        self.kill = kill
        self.url = "about:blank"

    def observe(self):
        return Observation("browser", "Ready", self.url, (),
                           "Ready", source="fake")

    def open(self, target):
        self.url = target
        self.kill.trip()  # kill lands during the final step


def test_operator_kill_during_final_step_is_not_done(tmp_path):
    # Kill lands after the final step verified (progress emit),
    # before the operator returns/records the routine: the
    # killed state must still win over the finished result.
    kill = KillSwitch()
    profile = Profile(user_name="Test", autonomy_preset="limitless")
    from friday.overlay import ProgressTracker
    tracker = ProgressTracker()
    real_step_done = tracker.step_done

    def step_done_then_kill(*args, **kwargs):
        real_step_done(*args, **kwargs)
        kill.trip()

    tracker.step_done = step_done_then_kill
    surface = _KillOnOpenSurface(KillSwitch())  # open itself clean
    op = HumanOperator(
        surface, ProfileGate(profile),
        routines=RoutineStore(tmp_path), kill=kill,
        pace_seconds=0, sleeper=lambda s: None, progress=tracker)
    result = op.run("open the page", "browser", [
        RoutineStep("open", "https://example.invalid",
                    expect="Ready")], task_id="op-kill")
    assert result.ok is False
    assert result.status == "killed"
    # A killed run is not learned as a successful routine.
    assert op.routines.get("open the page") is None


# ------------------------------------------- (4) Profile.level
@pytest.mark.parametrize("corrupt", [
    "false", "true", "2", 1.0, 2.9, True, False, None, -1, 4, 99,
    float("nan"), float("inf"), [], {}, object(),
])
def test_profile_level_corrupt_toggle_is_off_not_crash(corrupt):
    profile = Profile(user_name="Test")
    profile.toggle_levels = {"voice_listening": corrupt,
                             "browser": corrupt}
    assert profile.level("voice_listening") is AutonomyLevel.OFF
    assert profile.level("browser") is AutonomyLevel.OFF
    assert profile.is_enabled("voice_listening") is False
    assert profile.explicitly_enabled("voice_listening") is False


def test_profile_level_corrupt_containers_and_preset():
    profile = Profile(user_name="Test")
    profile.toggle_levels = "corrupt"  # not a dict at all
    assert profile.level("browser") is AutonomyLevel.FREE
    assert profile.explicitly_enabled("voice_listening") is False
    profile.toggle_levels = None
    assert profile.level("browser") is AutonomyLevel.FREE
    profile.toggle_levels = {}
    profile.autonomy_preset = ["unhashable"]
    assert profile.level("browser") is AutonomyLevel.FREE
    profile.autonomy_preset = None
    assert profile.level("voice_listening") is AutonomyLevel.OFF
    with pytest.raises(KeyError):
        profile.level(["unhashable"])
    with pytest.raises(KeyError):
        profile.level("nope")


def test_profile_level_valid_values_still_work():
    profile = Profile(user_name="Test")
    profile.toggle_levels = {"browser": 3,
                             "voice_listening": AutonomyLevel.NOTIFY}
    assert profile.level("browser") is AutonomyLevel.FREE
    assert profile.level("voice_listening") is AutonomyLevel.NOTIFY
    assert profile.explicitly_enabled("voice_listening") is True
    profile.set_enabled("voice_listening", False)
    assert profile.level("voice_listening") is AutonomyLevel.OFF
    profile.autonomy_preset = ["unhashable"]
    profile.set_enabled("browser", True)  # must not crash
    assert profile.level("browser") is AutonomyLevel.FREE


# ------------------------------------------- (5) voice preview
class _FakeTTS:
    def __init__(self, on_synth=None):
        self.voice = "af_heart"
        self.speed = 0.95
        self.volume = 1.0
        self.on_synth = on_synth
        self.synth_calls = 0

    def synthesize(self, text):
        self.synth_calls += 1
        if self.on_synth is not None:
            self.on_synth()
        return b"\x00\x00" * 1600

    def resolved(self, text):
        return {"id": self.voice or "af_heart", "lang": "en-us"}


def _preview_panel(tmp_path, tts, play):
    panel = make_panel(tmp_path)
    panel.voice_components["components"]["tts"] = tts
    panel.voice.play = play
    return panel


def test_voice_preview_under_kill_never_plays(tmp_path):
    tts = _FakeTTS()
    played = []
    panel = _preview_panel(tmp_path, tts, played.append)
    panel.kill.trip()
    _app, client = make_client(panel)
    with client as c:
        r = c.post("/api/panel/voice/preview",
                   json={"voice": "af_bella"})
    assert r.status_code == 409, r.text
    assert r.json() == {
        "detail": "kill switch is tripped"}
    assert tts.synth_calls == 0
    assert played == []


def test_voice_preview_kill_during_synth_not_playing(tmp_path):
    panel_holder = {}

    def trip():
        panel_holder["panel"].kill.trip()

    tts = _FakeTTS(on_synth=trip)
    played = []

    def play(audio):
        played.append(audio)
        return False  # speaker queue refuses under kill

    panel = _preview_panel(tmp_path, tts, play)
    panel_holder["panel"] = panel
    _app, client = make_client(panel)
    with client as c:
        r = c.post("/api/panel/voice/preview",
                   json={"voice": "af_bella"})
    assert r.status_code == 409, r.text
    assert r.json() == {"detail": "kill switch is tripped"}
    assert played == []


def test_voice_preview_play_refused_is_honest(tmp_path):
    tts = _FakeTTS()
    panel = _preview_panel(tmp_path, tts, lambda audio: False)
    _app, client = make_client(panel)
    with client as c:
        r = c.post("/api/panel/voice/preview",
                   json={"voice": "af_bella"})
    assert r.status_code == 409, r.text
    assert r.json() == {
        "detail": "speaker refused the preview audio; "
                  "nothing is playing"}


def test_voice_preview_still_plays_when_clear(tmp_path):
    tts = _FakeTTS()
    played = []
    panel = _preview_panel(
        tmp_path, tts, lambda audio: played.append(audio) or True)
    _app, client = make_client(panel)
    with client as c:
        r = c.post("/api/panel/voice/preview",
                   json={"voice": "af_bella"})
    assert r.status_code == 200, r.text
    assert r.json() == {
        "status": "playing", "voice": "af_bella",
        "lang": "en-us", "bytes": 3200, "seconds": 0.1}
    assert [len(x) for x in played] == [3200]
