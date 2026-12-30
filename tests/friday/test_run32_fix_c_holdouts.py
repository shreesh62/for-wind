"""Run32 fix lane C holdouts: voice greeting, final output.

Production wiring throughout (no stubbed pipeline.play): the
panel preview greeting must sound with voice listening OFF
(explicit tap), must not enable listening/autostart, and must
still obey kill.  Pipeline speech stays toggle-gated.  Slow /
unavailable TTS and a missing audio device fail honestly and
never block the first command.  Greeting shapes in
Hinglish/Hindi/Marathi (roman + Devanagari) answer as
greetings; a greeting before a real task is address, and a
named recipient keeps its lane.  Voice OFF, T21 gated.
"""
from __future__ import annotations

import threading
import time

import pytest
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.api.routes.panel import PanelState
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore)


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


class FakeTTS:
    voice, speed, volume = "af_heart", 0.95, 1.0

    def __init__(self, delay=0.0, fail=False):
        self.delay, self.fail = delay, fail
        self.texts = []
        self.entered = threading.Event()

    def synthesize(self, text):
        self.texts.append(text)
        self.entered.set()
        if self.delay:
            time.sleep(self.delay)
        if self.fail:
            raise RuntimeError("no tts engine on this machine")
        return b"\x01\x00" * 8000

    def resolved(self, text):
        return {"id": "af_heart", "lang": "en-us"}


def make_panel(tmp_path, tts=None, play_factory=None):
    profile = Profile(user_name="Test User", language="hinglish")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    if tts is not None:
        panel.voice_components["components"]["tts"] = tts
        panel.voice.tts = tts
    if play_factory is not None:
        # Device seam only; enqueue/tag/gating stay production.
        panel.voice_loop._play_factory = play_factory
    return panel


def client_for(panel):
    return TestClient(create_jarvis_api(api_key="", panel=panel),
                      raise_server_exceptions=False)


def wait_played(played, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and not played:
        time.sleep(0.01)
    return played


# -- preview greeting: production wiring, voice off -------------
def test_preview_greeting_sounds_with_listening_off(tmp_path):
    played = []
    panel = make_panel(tmp_path, FakeTTS(),
                       lambda audio: played.append(len(audio)) or True)
    assert panel.voice.enabled is False
    with client_for(panel) as c:
        r = c.post("/api/panel/voice/preview", json={})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "playing"
    assert wait_played(played) == [16000]
    # Hearing the greeting enabled nothing.
    assert panel.voice.enabled is False
    assert panel.voice_loop.status()["running"] is False
    assert panel.voice_loop.speaker.errors == []


def test_pipeline_speech_still_refused_when_voice_off(tmp_path):
    played = []
    tts = FakeTTS()
    panel = make_panel(tmp_path, tts,
                       lambda audio: played.append(len(audio)) or True)
    # A spoken greeting reply (not the explicit preview) must
    # never sound while the toggle is off.
    assert panel.voice.speak("Hello! Aaj kya karna hai?") is False
    assert panel.voice_loop.play(b"\x01\x00" * 100) is False
    time.sleep(0.1)
    assert played == [] and tts.texts == []


def test_preview_kill_wins_at_enqueue_and_play(tmp_path):
    played = []
    panel = make_panel(tmp_path, FakeTTS(),
                       lambda audio: played.append(len(audio)) or True)
    with client_for(panel) as c:
        assert c.post("/api/panel/kill").status_code == 200
        r = c.post("/api/panel/voice/preview", json={})
    assert r.status_code == 409 and "kill" in r.json()["detail"]
    assert panel.voice_loop.play_preview(b"\x01\x00" * 100) is False
    time.sleep(0.1)
    assert played == []


def test_preview_no_audio_device_fails_honestly(tmp_path):
    def no_device(audio):
        raise RuntimeError("no output device")
    panel = make_panel(tmp_path, FakeTTS(), no_device)
    with client_for(panel) as c:
        r = c.post("/api/panel/voice/preview", json={})
    # Enqueue accepted; the device failure must surface in the
    # loop status the panel polls, never as heard speech.
    assert r.status_code == 200, r.text
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and \
            not panel.voice_loop.speaker.errors:
        time.sleep(0.01)
    status = panel.voice_loop.status()
    assert status["speaker_errors"], status
    assert "no output device" in status["speaker_errors"][0]
    assert status["speaker_speaking"] is False
    assert panel.voice_loop.speaker.heard_text == ""


def test_preview_tts_unavailable_honest_and_recovers(tmp_path):
    played = []
    tts = FakeTTS(fail=True)
    panel = make_panel(tmp_path, tts,
                       lambda audio: played.append(len(audio)) or True)
    with client_for(panel) as c:
        r = c.post("/api/panel/voice/preview", json={})
        assert r.status_code == 409
        assert "nothing is playing" in r.json()["detail"]
        tts.fail = False
        r = c.post("/api/panel/voice/preview", json={})
    assert r.status_code == 200, r.text
    assert wait_played(played) == [16000]


def test_slow_preview_synth_never_blocks_first_command(tmp_path):
    played = []
    tts = FakeTTS(delay=1.5)
    panel = make_panel(tmp_path, tts,
                       lambda audio: played.append(len(audio)) or True)
    out = []

    def preview():
        with client_for(panel) as c:
            out.append(c.post("/api/panel/voice/preview", json={}))

    # One long-lived client for the command lane, as in
    # production: the timed span is the request itself.
    # Timing a fresh TestClient/app construction measured
    # harness startup (~0.13s idle, >1s under 8-shard load)
    # and failed suite47 at 1.047s with no serialisation
    # present (during-synth == baseline; reused-client
    # request is ~0.01s idle, <0.1s under CPU load).  The
    # 1.0s budget is unchanged; the alive/not-played and
    # relative-to-synth assertions below are the direct
    # non-blocking evidence a loaded clock cannot fake.
    with client_for(panel) as c:  # warm lazy lanes first
        assert c.post("/api/panel/command",
                      json={"text": "hello jarvis"}).status_code == 200
        thread = threading.Thread(target=preview)
        thread.start()
        assert tts.entered.wait(5)
        started = time.monotonic()
        r = c.post("/api/panel/command",
                   json={"text": "shubh sandhya jarvis"})
        elapsed = time.monotonic() - started
        # Returned while synthesis is still running and
        # nothing has played: the command did not wait for
        # the preview lane, whatever the machine load.
        assert thread.is_alive()
        assert played == []
    assert r.status_code == 200, r.text
    assert "Shubh sandhya" in r.json()["answer"]
    assert elapsed < 1.0, f"first command blocked {elapsed:.2f}s"
    assert elapsed < tts.delay / 2, (
        f"first command took {elapsed:.2f}s of a "
        f"{tts.delay:.1f}s synth; serialised on preview")
    thread.join(10)
    assert out[0].status_code == 200
    assert wait_played(played) == [16000]


def test_preview_resume_keeps_preview_lane(tmp_path):
    played = []
    panel = make_panel(tmp_path, FakeTTS(),
                       lambda audio: played.append(len(audio)) or True)
    speaker = panel.voice_loop.speaker
    # Queue behind a blocked chunk, interrupt, resume: the
    # resumed preview chunk must still play with voice off.
    gate = threading.Event()
    def gated(audio):
        gate.wait(5)
        played.append(len(audio))
        return True
    panel.voice_loop._play_factory = gated
    assert panel.voice_loop.play_preview(b"\x01\x00" * 100) is True
    assert panel.voice_loop.play_preview(b"\x02\x00" * 100) is True
    time.sleep(0.2)
    speaker.interrupt()
    gate.set()
    assert speaker.maybe_resume() is True
    assert wait_played(played)
    assert panel.voice.enabled is False


def test_boot_with_voice_off_speaks_nothing(tmp_path):
    played = []
    panel = make_panel(tmp_path, FakeTTS(),
                       lambda audio: played.append(len(audio)) or True)
    assert panel.voice_autostart["status"] in (
        "toggle_off", "not_production", "env_disabled")
    time.sleep(0.1)
    assert played == []
    assert panel.voice_loop.status()["running"] is False


# -- greeting shapes: final shown/spoken text -------------------
@pytest.mark.parametrize("text,needle", [
    ("hey there jarvis", "Hello"),
    ("hello dost", "Hello"),
    ("namaskar dost", "Hello"),
    ("jai shree ram jarvis", "Hello"),
    ("good evening dost", "Good evening"),
    ("shubh sandhya jarvis", "Shubh sandhya"),
    ("shubh dupar", "Shubh dupar"),
    ("aap kaise hain jarvis", "Sab badia"),
    ("tumhi kase aahat", "Sab badia"),
    ("शुभ संध्या", "शुभ संध्या"),
    ("राम राम", "Hello"),
    ("कसे आहात", "Sab badia"),
])
def test_greeting_variants_answer_as_greeting(text, needle):
    from friday.conversation.parser import parse
    p = parse(text)
    assert p.intent == "answer", (text, p)
    assert p.slots.get("answer_intent") in ("greeting", "ack")
    assert needle in (p.slots.get("ack_text") or "")


@pytest.mark.parametrize("text,goal_needle", [
    ("shubh sakal notepad ughad", "notepad"),
    ("ram ram chrome kholo", "chrome"),
    ("good evening jarvis chrome kholo", "chrome"),
])
def test_greeting_before_task_is_address_not_goal(text, goal_needle):
    from friday.conversation.parser import parse
    p = parse(text)
    assert p.intent == "operator_task", (text, p)
    goal = (p.slots.get("goal") or "").lower()
    assert goal_needle in goal
    assert "sakal" not in goal and "ram ram" not in goal
    assert "good evening" not in goal


def test_greeting_to_named_recipient_keeps_its_lane():
    from friday.conversation.parser import parse
    for text in ("ram ram ko message karo",
                 "say good evening to mom",
                 "shubh sakal mummy la sang"):
        p = parse(text)
        assert p.slots.get("answer_intent") != "greeting", (text, p)


def test_spoken_greeting_form_is_clean():
    from friday.voice.interfaces import verbalize_for_speech
    spoken = verbalize_for_speech(
        "**Namaskar!** Aaj kay karaycha aahe? 😊 "
        "File `C:\\Users\\x\\notes.txt` madhe aahe, "
        "link https://example.com/a_b-c")
    for junk in ("*", "`", "\\", "http", "😊", "_"):
        assert junk not in spoken, spoken
    assert "Namaskar" in spoken
