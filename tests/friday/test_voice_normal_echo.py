"""Normal voice + echo-feedback regressions (PC 2026-12-20).

Heavy random voice: bm_george+hi mismatch AND Kokoro 24kHz PCM
played at 16kHz. Continuous speaking: mic heard own TTS, wake/
listen/transcribe loop with no cooldown or echo guard.
"""
import struct

import numpy as np
import pytest

from friday.profile.model import Profile
from friday.profile.registry import core_registry
from friday.voice.interfaces import (
    VOICE_CATALOG, KokoroTTS, build_voice_components,
    clean_spoken_text, normalize_pcm, resample_pcm16, resolve_voice)
from friday.voice.pipeline import COOLDOWN_FRAMES, VoicePipeline


class FakeEngine:
    def __init__(self, rate=24000, freq=220, seconds=1.0, amp=0.5):
        self.rate, self.freq, self.seconds, self.amp = rate, freq, seconds, amp
        self.calls = []

    def create(self, text, voice=None, speed=1.0, lang=None):
        self.calls.append({"text": text, "voice": voice,
                           "speed": speed, "lang": lang})
        n = int(self.rate * self.seconds)
        t = np.arange(n) / self.rate
        return (self.amp * np.sin(2 * np.pi * self.freq * t)).astype(
            np.float32), self.rate


def peak_freq(pcm, rate=16000):
    x = np.frombuffer(pcm, dtype=np.int16).astype(float)
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    return np.fft.rfftfreq(len(x), 1 / rate)[int(np.argmax(spec))]


# -- atomic pairing / defaults ---------------------------------------
@pytest.mark.parametrize("lang,voice,lang_code", [
    ("en", "af_heart", "en-us"), ("hinglish", "af_heart", "en-us"),
    ("", "af_heart", "en-us"), ("hi", "hf_alpha", "hi"),
    ("hindi", "hf_alpha", "hi"), ("mr", "hf_alpha", "hi"),
    ("marathi", "hf_alpha", "hi")])
def test_defaults_normal_clear(lang, voice, lang_code):
    r = resolve_voice(lang)
    assert (r["id"], r["lang"]) == (voice, lang_code)


@pytest.mark.parametrize("lang,selected,expected", [
    ("en", "hm_omega", "af_heart"),      # mismatch never cross-paired
    ("hinglish", "hf_alpha", "af_heart"),
    ("hi", "af_heart", "hf_alpha"),
    ("en", "bogus", "af_heart"), ("hi", "bogus", "hf_alpha"),
    ("en", "bm_george", "bm_george"),    # explicit picker honoured
    ("hi", "hm_omega", "hm_omega"),
    ("en", "am_michael", "am_michael")])
def test_selected_atomic(lang, selected, expected):
    assert resolve_voice(lang, selected)["id"] == expected


def test_devanagari_text_forces_hindi_voice():
    assert resolve_voice("hinglish", text="नमस्ते दोस्त")["id"] == "hf_alpha"
    assert resolve_voice("en", "af_bella", "नमस्ते")["id"] == "hf_alpha"


def test_catalog_atomic_and_defaults_present():
    assert [v["id"] for v in VOICE_CATALOG] == [
        "af_heart", "af_bella", "am_michael", "bf_emma",
        "bm_george", "hf_alpha", "hf_beta", "hm_omega"]
    assert [(v["family"], v["lang"]) for v in VOICE_CATALOG] == [
        ("en", "en-us"), ("en", "en-us"), ("en", "en-us"),
        ("en", "en-gb"), ("en", "en-gb"), ("hi", "hi"),
        ("hi", "hi"), ("hi", "hi")]


def test_registry_defaults():
    reg = core_registry().defaults()
    assert reg["voice.speed"] == 0.95 and reg["voice.voice"] == ""
    assert reg["voice.volume"] == 1.0


# -- synthesis: rate, speed, volume, cleanup --------------------------
def test_synthesize_24k_resampled_16k_pitch_preserved():
    eng = FakeEngine(rate=24000, freq=220, seconds=1.0)
    tts = KokoroTTS("hinglish", engine=eng)
    pcm = tts.synthesize("Hello there friend")
    assert eng.calls[0]["voice"] == "af_heart"
    assert eng.calls[0]["lang"] == "en-us"
    assert eng.calls[0]["speed"] == 0.95
    assert len(pcm) == 32000                        # duration preserved
    assert peak_freq(pcm) == 220.0                  # not pitched down


def test_synthesize_hindi_and_volume_and_clipping():
    eng = FakeEngine(amp=2.0)  # would clip without normalisation
    tts = KokoroTTS("hi", engine=eng, volume=0.5)
    pcm = tts.synthesize("नमस्ते")
    assert eng.calls[0]["voice"] == "hf_alpha"
    assert eng.calls[0]["lang"] == "hi"
    peak = max(abs(v) for v in struct.unpack("<%dh" % (len(pcm) // 2), pcm))
    assert len(pcm) == 32000
    assert peak == 14581


def test_resample_and_normalize_edges():
    assert resample_pcm16(b"", 24000) == b""
    same = struct.pack("<4h", 1, 2, 3, 4)
    assert resample_pcm16(same, 16000) == same
    assert normalize_pcm([], 1.0) == b""
    assert normalize_pcm([0.0, 0.0], 1.0) == b"\x00\x00\x00\x00"
    quiet = normalize_pcm([0.5, -0.5], 0.0)
    assert quiet == b"\x00\x00\x00\x00"


@pytest.mark.parametrize("raw,expected", [
    ("# Title\n**bold** text", "Title bold text"),
    ("see https://example.com/x pls", "see the link please"),
    ("run `pip install` btw", "run pip install by the way"),
    ("- one\n- two", "one two"),
    ("[click here](https://x.y) thx", "click here thanks"),
    ("```python\nprint(1)\n``` done", "done"),
    ("", ""), ("   ", "")])
def test_clean_spoken_text(raw, expected):
    assert clean_spoken_text(raw) == expected


def test_clean_spoken_caps_long():
    out = clean_spoken_text("word " * 400)
    assert len(out) <= 600
    # crazy89: truncated speech offers the rest, inside the cap
    assert out.endswith("Want the rest?")


def test_build_components_settings_persistence(tmp_path):
    for name in ("hey_jarvis.onnx", "silero_vad.onnx",
                 "kokoro-v1.0.onnx", "voices-v1.0.bin",
                 "en-ru-uk.tzf.gz", "hi-mr-ur.tzf.gz"):
        (tmp_path / name).write_bytes(b"x")
    (tmp_path / "tinyasr").mkdir()
    (tmp_path / "tinyasr" / "tinyasr-shim").write_bytes(b"x")
    (tmp_path / "tinyasr" / "tinyasr-shim").chmod(0o755)
    prof = Profile(language="hinglish", settings={
        "voice.voice": "am_michael", "voice.speed": 1.1,
        "voice.volume": 0.7})
    built = build_voice_components(prof, tmp_path)
    tts = built["components"]["tts"]
    assert (tts.voice, tts.speed, tts.volume) == ("am_michael", 1.1, 0.7)
    assert built["tts_settings"]["voice"] == "am_michael"
    assert [v["id"] for v in built["tts_settings"]["catalog"]] == [
        v["id"] for v in VOICE_CATALOG]


# -- echo feedback guard ----------------------------------------------
class FakeWake:
    def __init__(self):
        self.hits = 0

    def detect(self, frame):
        self.hits += 1
        return True


class FakeVAD:
    def __init__(self, prob=1.0):
        self.p = prob

    def probability(self, frame):
        return self.p

    def reset(self):
        pass


class FakeSTT:
    def __init__(self, text):
        self.text = text

    def transcribe(self, audio, language="en"):
        return self.text


class FakeTTS:
    def synthesize(self, text):
        return b"\x01\x00" * 1600


FRAME = struct.pack("<512h", *([8000] * 512))


def make_pipe(stt_text="hello jarvis what time is it", commands=None):
    prof = Profile(language="hinglish")
    prof.set_enabled("voice_listening", True)
    played = []
    pipe = VoicePipeline(
        prof, wake=FakeWake(), vad=FakeVAD(), stt=FakeSTT(stt_text),
        tts=FakeTTS(),
        on_command=lambda t: (commands.append(t) if commands is not None
                              else None) or "It is six in Thane.",
        play=played.append)
    return pipe, played


def test_cooldown_deaf_after_speaking_no_self_wake():
    pipe, _ = make_pipe()
    assert pipe.speak("It is six in Thane friend.") is True
    wake_hits = pipe.wake.hits
    for _ in range(COOLDOWN_FRAMES):
        assert pipe.feed_frame(FRAME) is None
    assert pipe.wake.hits == wake_hits  # own voice never re-wakes


def test_speaker_busy_gates_wake_and_barge_needs_sustained():
    pipe, _ = make_pipe()
    pipe.speaker_busy = lambda: True
    for _ in range(5):  # echo frames below barge count
        pipe.feed_frame(FRAME)
    assert pipe.state.value == "idle"
    pipe.feed_frame(FRAME)  # 6th sustained -> hard stop, fresh wake req
    assert pipe.state.value == "idle"


def test_echo_transcript_dropped_real_command_passes():
    commands = []
    pipe, _ = make_pipe(stt_text="it is six in thane", commands=commands)
    pipe.last_spoken = "It is six in Thane friend."
    pipe._begin_listening()
    pipe._speech_frames = 10
    pipe._buffer = [FRAME] * 20
    assert pipe._finish_utterance() is None
    assert commands == []
    pipe2, _ = make_pipe(commands=commands)
    pipe2.last_spoken = "It is six in Thane friend."
    pipe2._begin_listening()
    pipe2._speech_frames = 10
    pipe2._buffer = [FRAME] * 20
    assert pipe2._finish_utterance() == "hello jarvis what time is it"
    assert commands == ["hello jarvis what time is it"]


def test_is_echo_variations():
    pipe, _ = make_pipe()
    pipe.last_spoken = "The time in Thane is six thirty in the evening."
    assert pipe.is_echo_transcript(
        "time in thane is six thirty") is True
    assert pipe.is_echo_transcript(
        "the time in thane is six thirty evening") is True
    assert pipe.is_echo_transcript("open instagram please") is False
    assert pipe.is_echo_transcript("") is False
    pipe.last_spoken = ""
    assert pipe.is_echo_transcript("anything at all here") is False


def test_panel_voice_settings_preview_persist(tmp_path, monkeypatch):
    monkeypatch.setenv("FRIDAY_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    from fastapi.testclient import TestClient
    from friday.api.app import create_friday_api
    from friday.api.routes.panel import PanelState
    from friday.profile import (CredentialBroker, InMemoryBackend,
                                ProfileStore)
    profile = Profile(user_name="Voice User", language="hinglish")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(profile=profile, store=store,
                       broker=CredentialBroker(profile, InMemoryBackend()))
    with TestClient(create_friday_api(api_key="", panel=panel)) as c:
        v = c.get("/api/panel/voice").json()
        assert v["tts"]["voice"] == "af_heart"  # hinglish normal default
        assert v["tts"]["speed"] == 0.95
        assert [x["id"] for x in v["tts"]["catalog"]] == [
            "af_heart", "af_bella", "am_michael", "bf_emma",
            "bm_george", "hf_alpha", "hf_beta", "hm_omega"]
        r = c.post("/api/panel/voice/settings", json={
            "voice": "am_michael", "speed": 1.05, "volume": 0.8})
        assert r.status_code == 200 and r.json()["tts"]["voice"] == "am_michael"
        saved = store.load("Voice User").settings
        assert saved["voice.voice"] == "am_michael"
        assert saved["voice.speed"] == 1.05 and saved["voice.volume"] == 0.8
        assert c.post("/api/panel/voice/settings",
                      json={"voice": "bogus"}).status_code == 422
        # preview with fake engine injected
        tts = KokoroTTS("hinglish", engine=FakeEngine())
        panel.voice_components["components"]["tts"] = tts
        played = []
        panel.voice.play = lambda audio: played.append(audio) or True
        r = c.post("/api/panel/voice/preview", json={"voice": "af_bella"})
        assert r.status_code == 200
        assert r.json() == {"status": "playing",
                            "voice": "af_bella", "lang": "en-us",
                            "bytes": 32000, "seconds": 1.0}
        assert [len(x) for x in played] == [32000]
        # Preview must not mutate the live TTS voice selection.
        assert tts.voice == ""


def test_live_echo_garble_kjavas_dropped():
    # PC live ear 2026-12-20: answer spoken, echo tail re-woke,
    # STT garbled to "KJavas" and it ran as a second command.
    import time as _time
    commands = []
    pipe, _ = make_pipe(stt_text="KJavas", commands=commands)
    pipe.last_spoken = "The time in Thane is eight ten in the evening."
    pipe._last_spoken_at = _time.monotonic()
    assert pipe.is_echo_transcript("KJavas") is True
    assert pipe.is_echo_transcript("stop") is False
    assert pipe.is_echo_transcript(
        "open instagram please now") is False
    pipe._begin_listening(); pipe._speech_frames = 10
    pipe._buffer = [FRAME] * 20
    assert pipe._finish_utterance() is None and commands == []


def test_post_speech_wake_guard_blocks_echo_tail():
    import time as _time
    pipe, _ = make_pipe()
    assert pipe.speak("The time in Thane is eight ten.") is True
    for _ in range(COOLDOWN_FRAMES):
        pipe.feed_frame(FRAME)
    hits = pipe.wake.hits
    pipe.feed_frame(FRAME)  # echo tail within guard: no wake check
    assert pipe.wake.hits == hits and pipe.state.value == "idle"
    pipe._last_spoken_at = _time.monotonic() - 30  # guard expired
    pipe.feed_frame(FRAME)  # one hit is not confirmation
    assert pipe.state.value == "idle"
    pipe.feed_frame(FRAME)
    assert pipe.state.value == "listening"


def test_live_retest_echo_jarvis_variants_dropped():
    import time as _time
    pipe, _ = make_pipe()
    pipe.last_spoken = "The time in Thane is eight thirteen in the evening."
    pipe._last_spoken_at = _time.monotonic() - 10
    assert pipe.is_echo_transcript("A Jarvis, Hello") is True
    assert pipe.is_echo_transcript(
        "Pijavas, waters hello in Hindi.") is True
    assert pipe.is_echo_transcript(
        "open instagram please now") is False
    assert pipe.is_echo_transcript(
        "what is the weather tomorrow morning") is False


def test_single_wake_false_positive_ignored():
    pipe, _ = make_pipe()
    pipe.feed_frame(FRAME)
    assert pipe.state.value == "idle"
    pipe.feed_frame(FRAME)
    assert pipe.state.value == "listening"


def test_ambient_vad_does_not_hold_listening_20s():
    commands = []
    pipe, _ = make_pipe(stt_text="open the notes app", commands=commands)
    pipe._begin_listening()
    pipe.vad.p = 1.0
    for _ in range(10):
        pipe.feed_frame(FRAME)
    # Ambient murmur 0.4 interleaved with silence: endpoint must
    # still arrive in ~1-2s, not reset forever.
    done = None
    for i in range(120):
        pipe.vad.p = 0.4 if i % 3 == 0 else 0.1
        done = pipe.feed_frame(FRAME) or done
        if done:
            break
    assert done == "open the notes app" and commands == [done]



def test_onset_needs_sustained_speech():
    pipe, _ = make_pipe()
    pipe._begin_listening()
    pipe.vad.p = 0.9; pipe.feed_frame(FRAME)
    pipe.vad.p = 0.1; pipe.feed_frame(FRAME)
    assert pipe._speech_frames == 0
    pipe.vad.p = 0.9
    for _ in range(3):
        pipe.feed_frame(FRAME)
    assert pipe._speech_frames == 3


def test_silence_after_wake_times_out():
    pipe, _ = make_pipe()
    pipe._begin_listening(); pipe.vad.p = 0.0; pipe.wake = None
    for _ in range(200):
        pipe.feed_frame(FRAME)
    assert pipe.state.value == "idle"


def test_alternating_ambient_endpoints_bounded():
    commands = []
    pipe, _ = make_pipe(stt_text="open the notes app", commands=commands)
    pipe._begin_listening(); pipe.vad.p = 1.0
    for _ in range(10): pipe.feed_frame(FRAME)
    done = None
    for i in range(80):
        pipe.vad.p = 0.4 if i % 2 == 0 else 0.1
        done = pipe.feed_frame(FRAME) or done
        if done: break
    assert done == "open the notes app"


@pytest.mark.parametrize("raw,expected", [
    ("**Bold** #tag a/b c_d e-f @home 50% & more + plus = equals",
     "Bold tag a or b c d e f at home 50 percent and more "
     "plus plus equals equals"),
    ("see https://example.com/x_y and mail a@b.com",
     "see the link and mail the email address"),
    ("file_name-testCase.py at 8:30, cost ₹500/-",
     "file name test case dot py at 8 30, cost rupees 500"),
    ("## Heading\n- item one\n- item two 😀!!!",
     "Heading item one item two!"),
    ("range 10-20, fraction 3/4, ratio < 5 > 2",
     "range 10 20, fraction 3 out of 4, ratio 2"),
])
def test_speech_verbalizer_no_symbol_leak(raw, expected):
    from friday.voice.interfaces import verbalize_for_speech
    assert verbalize_for_speech(raw) == expected
