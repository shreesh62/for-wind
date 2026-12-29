"""Live Hey Jarvis miss: production must autostart voice loop."""
import logging

from friday.api.routes.panel import PanelState
from friday.profile import CredentialBroker, InMemoryBackend, Profile, ProfileStore
from friday.voice import VoicePipeline


def _panel(tmp_path, production=False):
    profile = Profile(user_name="Test User", autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(profile=profile, store=store,
                      broker=CredentialBroker(profile, InMemoryBackend()),
                      production=production)


def test_nonproduction_never_opens_mic(tmp_path):
    panel = _panel(tmp_path)
    assert panel.voice_autostart == {"status": "not_production"}
    assert panel.voice_loop.status()["running"] is False


def test_production_autostart_gates(tmp_path, monkeypatch):
    # Maintenance runs set JARVIS_DISABLE_VOICE_AUTOSTART=1 (voice
    # off/last); the gate must honour it, and this test must not
    # depend on the ambient environment either way.
    monkeypatch.delenv("JARVIS_DISABLE_VOICE_AUTOSTART", raising=False)
    panel = _panel(tmp_path, production=True)
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    assert panel._maybe_autostart_voice() == {"status": "env_disabled"}
    assert panel.voice_loop.status()["running"] is False
    monkeypatch.delenv("JARVIS_DISABLE_VOICE_AUTOSTART")
    # Fresh profile, voice listening OFF by default: the
    # construction-time autostart must have stopped at the
    # toggle gate. Accepting "started"/"already_running"
    # here would pass even if the mic had opened without
    # opt-in, which is exactly what this test guards.
    assert panel.voice_autostart == {"status": "toggle_off"}
    assert panel.voice_loop.status()["running"] is False
    # Fresh profile: voice listening OFF by default in every
    # preset; mic never opens before explicit opt-in.
    assert panel._maybe_autostart_voice() == {"status": "toggle_off"}
    panel.profile.set_enabled("voice_listening", True)
    # Ready + enabled + fake start proves wiring without mic.
    panel.voice_components = {"ready": True, "components": {}, "files": {}}
    monkeypatch.setattr(panel.voice_loop, "start",
                        lambda: {"status": "started"})
    assert panel._maybe_autostart_voice() == {"status": "started"}


def test_wake_and_transcript_logged(caplog):
    class Wake:
        def detect(self, frame):
            return True

    class Vad:
        def probability(self, frame):
            return 0.9

    class Stt:
        def transcribe(self, audio, language=None):
            return "what is the time in Thane"

    profile = Profile(user_name="Test User", autonomy_preset="limitless")
    profile.set_enabled("voice_listening", True)  # explicit opt-in
    pipe = VoicePipeline(profile, wake=Wake(), vad=Vad(), stt=Stt(),
                         on_command=lambda text: "It is evening.")
    frame = b"\x00\x10" * 512
    with caplog.at_level(logging.INFO, logger="jarvis.voice"):
        assert pipe.feed_frame(frame) is None  # wake
        out = None
        for _ in range(40):
            out = pipe.feed_frame(frame) or out
        # silence hangover finishes utterance
        class Quiet:
            def probability(self, frame):
                return 0.0
        pipe.vad = Quiet()
        for _ in range(30):
            out = pipe.feed_frame(b"\x00\x00" * 512) or out
    assert out == "what is the time in Thane"
    assert "voice wake detected" in caplog.text
    assert "voice transcript" in caplog.text
