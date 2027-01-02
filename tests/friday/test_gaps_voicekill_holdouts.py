"""Gaps voicekill holdouts: preview TTS race + kill-route drift.

Unseen variations, fakes/TestClient only, voice OFF throughout
(preview is explicit panel action only; listening/autostart
never enabled), T21 untouched.

Preview: rapid A-then-B only B plays/reports, cancel/kill
mid-preview, synth/play failure honest, settings restored,
Kokoro preview never mutates live TTS settings.
Kill: every route (panel /kill, panel /daemon/kill, daemon
direct, conversation with/without daemon, CLI control file)
trips the same canonical state and blocks the same lanes;
every reset route clears it the same way; corrupt kill state
fails closed on every lane.
"""
from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.api.routes.panel import PanelState, PanelTask
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore)


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def make_panel(tmp_path):
    profile = Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def client_for(panel):
    return TestClient(create_jarvis_api(api_key="", panel=panel),
                      raise_server_exceptions=False)


class BlockingTTS:
    """First synth blocks until released; records settings seen."""

    def __init__(self):
        self.voice = "af_heart"
        self.speed = 0.95
        self.volume = 1.0
        self.calls = []
        self.entered = threading.Event()
        self.release = threading.Event()
        self._first = True

    def synthesize(self, text):
        self.calls.append((text, self.voice, self.speed))
        if self._first:
            self._first = False
            self.entered.set()
            assert self.release.wait(10)
        return (text.encode() * 200)[:3200].ljust(3200, b"\x00")

    def resolved(self, text):
        return {"id": self.voice or "af_heart", "lang": "en-us"}


def _preview_panel(tmp_path, tts, play):
    panel = make_panel(tmp_path)
    panel.voice_components["components"]["tts"] = tts
    panel.voice.play = play
    return panel


def _post_preview(panel, payload, out):
    with client_for(panel) as c:
        out.append(c.post("/api/panel/voice/preview", json=payload))


# ---------------------------------------------------------- preview race
def test_rapid_preview_a_then_b_only_b_plays(tmp_path):
    tts = BlockingTTS()
    played = []
    panel = _preview_panel(
        tmp_path, tts, lambda audio: played.append(audio) or True)
    out_a = []
    thread = threading.Thread(
        target=_post_preview,
        args=(panel, {"voice": "af_bella", "text": "alpha"}, out_a))
    thread.start()
    assert tts.entered.wait(10)
    token_a = panel._voice_preview_coordinator._generation
    out_b = []
    thread_b = threading.Thread(
        target=_post_preview,
        args=(panel, {"voice": "am_michael", "text": "bravo"},
              out_b))
    thread_b.start()
    # B must fence A before waiting for the synth lock.
    deadline = threading.Event()
    for _ in range(200):
        if not panel._voice_preview_coordinator.is_current(token_a):
            break
        deadline.wait(0.01)
    tts.release.set()
    thread.join(10)
    thread_b.join(10)
    assert not thread.is_alive() and not thread_b.is_alive()
    assert out_a[0].status_code == 409, out_a[0].text
    assert "superseded" in out_a[0].json()["detail"]
    assert out_b[0].status_code == 200, out_b[0].text
    assert out_b[0].json()["voice"] == "am_michael"
    # Only B's audio ever reached the speaker, synth saw each
    # request's own voice, live settings restored.
    assert len(played) == 1 and played[0].startswith(b"bravo")
    assert tts.calls == [("alpha", "af_bella", 0.95),
                         ("bravo", "am_michael", 0.95)]
    assert (tts.voice, tts.speed, tts.volume) == \
        ("af_heart", 0.95, 1.0)
    # Voice listening stayed off; preview enabled nothing.
    assert panel.voice.enabled is False
    assert panel.voice_loop.status()["running"] is False


def test_preview_cancel_mid_synth_never_plays(tmp_path):
    tts = BlockingTTS()
    played = []
    panel = _preview_panel(
        tmp_path, tts, lambda audio: played.append(audio) or True)
    out = []
    thread = threading.Thread(
        target=_post_preview,
        args=(panel, {"voice": "af_bella", "text": "alpha"}, out))
    thread.start()
    assert tts.entered.wait(10)
    with client_for(panel) as c:
        r = c.post("/api/panel/voice/preview/cancel")
    assert r.status_code == 200 and r.json()["cancelled"] is True
    tts.release.set()
    thread.join(10)
    assert out[0].status_code == 409, out[0].text
    assert played == []
    # Cancel with nothing active is honest, not a fake success.
    with client_for(panel) as c:
        r = c.post("/api/panel/voice/preview/cancel")
    assert r.json() == {"status": "not_playing",
                        "cancelled": False}


def test_preview_kill_mid_synth_never_plays(tmp_path):
    tts = BlockingTTS()
    played = []
    panel = _preview_panel(
        tmp_path, tts, lambda audio: played.append(audio) or True)
    out = []
    thread = threading.Thread(
        target=_post_preview,
        args=(panel, {"voice": "af_bella", "text": "alpha"}, out))
    thread.start()
    assert tts.entered.wait(10)
    with client_for(panel) as c:
        r = c.post("/api/panel/kill")
    assert r.status_code == 200 and r.json()["killed"] is True
    tts.release.set()
    thread.join(10)
    assert out[0].status_code == 409, out[0].text
    assert "kill" in out[0].json()["detail"]
    assert played == []
    assert panel.kill.tripped is True


def test_preview_synth_failure_honest_and_recovers(tmp_path):
    class FlakyTTS:
        voice, speed, volume = "af_heart", 0.95, 1.0
        fail = True

        def synthesize(self, text):
            if self.fail:
                raise RuntimeError("engine exploded")
            return b"\x00\x00" * 1600

        def resolved(self, text):
            return {"id": self.voice, "lang": "en-us"}

    tts = FlakyTTS()
    played = []
    panel = _preview_panel(
        tmp_path, tts, lambda audio: played.append(audio) or True)
    with client_for(panel) as c:
        r = c.post("/api/panel/voice/preview",
                   json={"voice": "af_bella"})
        assert r.status_code == 409, r.text
        assert "nothing is playing" in r.json()["detail"]
        assert played == []
        assert tts.voice == "af_heart"  # restored after failure
        tts.fail = False
        r = c.post("/api/panel/voice/preview",
                   json={"voice": "af_bella"})
    assert r.status_code == 200, r.text
    assert len(played) == 1


def test_preview_play_failure_interrupts_and_is_honest(tmp_path):
    tts = BlockingTTS()
    tts.release.set()
    panel = _preview_panel(tmp_path, tts, None)
    interrupted = []
    # Run70 selectivity: preview failure cuts only the
    # preview lane, never the whole speaker.
    panel.voice_loop.speaker.interrupt_tag = \
        lambda tag: interrupted.append(tag)

    def boom(audio):
        raise RuntimeError("speaker died")

    panel.voice.play = boom
    with client_for(panel) as c:
        r = c.post("/api/panel/voice/preview", json={})
        assert interrupted == ["preview"]
    assert r.status_code == 409, r.text
    assert "preview stopped" in r.json()["detail"]


def test_preview_oversize_audio_refused(tmp_path):
    tts = SimpleNamespace(
        voice="af_heart", speed=0.95, volume=1.0,
        synthesize=lambda text: b"\x00" * 2_000_002,
        resolved=lambda text: {"id": "af_heart", "lang": "en-us"})
    played = []
    panel = _preview_panel(
        tmp_path, tts, lambda audio: played.append(audio) or True)
    with client_for(panel) as c:
        r = c.post("/api/panel/voice/preview", json={})
    assert r.status_code == 409 and played == []


def test_kokoro_preview_never_mutates_live_settings():
    from friday.voice.interfaces import KokoroTTS

    class Engine:
        def __init__(self):
            self.calls = []

        def create(self, text, voice=None, speed=None, lang=None):
            self.calls.append((text, voice, speed, lang))
            return [0.0] * 16000, 16000

    engine = Engine()
    tts = KokoroTTS("en", engine=engine, voice="",
                    speed=0.95, volume=1.0)
    audio, resolved = tts.synthesize_preview(
        "hello", voice="af_bella", speed=1.2, volume=0.5)
    assert audio and resolved["id"] == "af_bella"
    assert engine.calls[0][1:3] == ("af_bella", 1.2)
    assert (tts.voice, tts.speed, tts.volume) == ("", 0.95, 1.0)


# ---------------------------------------------------------- kill matrix
def _arm_panel(panel):
    """Active work in every lane a kill must stop."""
    tasks = {}
    for status in ("queued", "running", "waiting_approval",
                   "paused", "blocked", "cancelling"):
        task = PanelTask(f"t-{status}", "goal", status=status)
        panel.tasks[task.id] = task
        tasks[status] = task
    panel.progress.create_task("card goal", task_id="card-1")
    panel.progress.task_started("card-1")
    seen = {"cursor": [], "voice_stop": [], "interrupt": []}
    panel.cursor.hide = lambda phase=None: \
        seen["cursor"].append(phase)
    real_stop = panel.voice_loop.stop
    panel.voice_loop.stop = lambda: (
        seen["voice_stop"].append(True), real_stop())[1]
    panel.voice_loop.speaker.interrupt = \
        lambda: seen["interrupt"].append(True)
    panel._voice_preview_coordinator.begin(
        interrupt=lambda: seen["interrupt"].append("preview"))
    return tasks, seen


def _assert_killed(panel, tasks, seen):
    assert panel.kill.tripped is True
    assert all(t.status == "killed" for t in tasks.values())
    snap = panel.progress.snapshot()
    cards = {t["id"]: t for t in snap["tasks"]}
    assert cards["card-1"]["state"] == "killed"
    assert seen["cursor"] and seen["voice_stop"]
    assert seen["interrupt"]  # preview fenced + audio cut
    assert panel._voice_preview_coordinator.active is False
    # Same lanes blocked whichever route tripped it.
    from friday.api.routes.panel import _execution_block_reason
    assert _execution_block_reason(panel) == \
        "kill switch is tripped"
    assert panel.daemon._governed() is False
    assert panel.daemon.state() == "killed"
    assert panel.voice._kill_blocked() is True
    assert panel.voice_loop._kill_tripped() is True
    assert panel.conversation._killed() is True
    from friday.api.singular import legacy_command_refusal
    assert "kill switch is tripped" in legacy_command_refusal(
        SimpleNamespace(panel=panel), "open x")
    with client_for(panel) as c:
        r = c.post("/api/panel/voice/preview", json={})
        assert r.status_code == 409
        assert c.get("/api/panel/orb").json()["state"] == "killed"


@pytest.mark.parametrize("route", [
    "panel_kill", "panel_daemon_kill", "daemon_direct",
    "conversation", "conversation_no_daemon", "control_file"])
def test_every_kill_route_trips_same_state(tmp_path, route):
    panel = make_panel(tmp_path)
    tasks, seen = _arm_panel(panel)
    if route == "panel_kill":
        with client_for(panel) as c:
            r = c.post("/api/panel/kill")
        assert r.status_code == 200 and r.json()["killed"] is True
    elif route == "panel_daemon_kill":
        with client_for(panel) as c:
            r = c.post("/api/panel/daemon/kill")
        assert r.status_code == 200
        assert r.json()["daemon"]["state"] == "killed"
    elif route == "daemon_direct":
        assert panel.daemon.kill(source="test")["state"] == "killed"
    elif route == "conversation":
        out = panel.conversation.handle("kill switch",
                                        session="s1")
        assert out["killed"] is True
    elif route == "conversation_no_daemon":
        daemon, panel.daemon = panel.daemon, None
        try:
            out = panel.conversation._do_kill(
                SimpleNamespace(slots={}), session="s1",
                original="kill switch")
        finally:
            panel.daemon = daemon
        assert out["killed"] is True
    elif route == "control_file":
        panel.daemon.request("kill", source="cli")
        panel.daemon._control_tick()
    _assert_killed(panel, tasks, seen)


@pytest.mark.parametrize("route", [
    "panel_reset", "panel_daemon_reset", "daemon_direct",
    "conversation", "control_file"])
def test_every_reset_route_clears_same_state(tmp_path, route):
    panel = make_panel(tmp_path)
    panel.kill.trip()
    assert panel.kill.tripped is True
    if route == "panel_reset":
        with client_for(panel) as c:
            r = c.post("/api/panel/kill/reset")
        assert r.status_code == 200
        assert r.json() == {"killed": False}
    elif route == "panel_daemon_reset":
        with client_for(panel) as c:
            r = c.post("/api/panel/daemon/reset-kill")
        assert r.status_code == 200
        assert r.json()["daemon"]["killed"] is False
    elif route == "daemon_direct":
        assert panel.daemon.reset_kill(
            source="test")["killed"] is False
    elif route == "conversation":
        out = panel.conversation.handle("reset kill switch",
                                        session="s1")
        assert out["status"] == "confirm"  # authorised-only
        assert panel.kill.tripped is True
        panel.conversation.handle("haan", session="s1")
    elif route == "control_file":
        panel.daemon.request("reset_kill", source="cli")
        panel.daemon._control_tick()
    assert panel.kill.tripped is False
    assert panel.orb_state.value == "idle"
    from friday.api.routes.panel import _execution_block_reason
    assert _execution_block_reason(panel) == ""


def test_reset_explicit_failure_never_clears(tmp_path):
    # Daemon reset used to ignore reset()==False when the
    # switch read clear; canonical reset refuses everywhere.
    panel = make_panel(tmp_path)
    panel.kill = SimpleNamespace(
        tripped=False, trip=lambda: True, reset=lambda: False)
    status = panel.daemon.reset_kill(source="test")
    assert panel.daemon.events[-1]["event"] == "kill_reset_failed"
    with client_for(panel) as c:
        r = c.post("/api/panel/kill/reset")
    assert r.status_code == 409
    assert status["state"] != "killed"  # unknown/clear, not reset


# ---------------------------------------------------------- corrupt state
def test_corrupt_kill_state_fails_closed_every_lane(tmp_path):
    panel = make_panel(tmp_path)
    panel.kill = SimpleNamespace(
        tripped="false", trip=lambda: True, reset=lambda: True)
    from friday.api.routes.panel import _execution_block_reason
    assert "unknown" in _execution_block_reason(panel)
    assert panel.daemon.state() == "unknown"
    assert panel.daemon._governed() is False
    assert panel.conversation._killed() is True
    from friday.api.singular import legacy_command_refusal
    assert "unknown" in legacy_command_refusal(
        SimpleNamespace(panel=panel), "open x")
    from friday.kill_control import kill_value_blocked
    assert kill_value_blocked(panel.kill) is True
    assert kill_value_blocked(
        SimpleNamespace(tripped=False, killed=True)) is True
    assert kill_value_blocked(None) is False  # unwired standalone
    with client_for(panel) as c:
        assert c.post("/api/panel/voice/preview",
                      json={}).status_code == 409
        assert c.get("/api/panel/orb").json()["state"] == "unknown"
    # Lifecycle catalogue egress + hardening status agree.
    from friday.wiring import LifecyclePoller
    poller = LifecyclePoller(
        SimpleNamespace(), kill=SimpleNamespace(tripped=0))
    assert poller.poll_once()["status"] == "killed"
    from friday.hardening import HardeningController
    hardening = HardeningController(
        tmp_path, kill=SimpleNamespace(tripped=None))
    assert hardening.status_view()["killed"] is True


def test_corrupt_kill_marker_fails_closed(tmp_path):
    from friday.human import KillSwitch
    target = tmp_path / "elsewhere.state"
    target.write_text("tripped\n", encoding="utf-8")
    marker = tmp_path / "kill-switch.state"
    marker.symlink_to(target)
    switch = KillSwitch(state_path=marker)
    assert switch.tripped is True
    # Reset must not follow/remove through the symlink.
    assert switch.reset() is False
    assert switch.tripped is True
    assert target.exists()
