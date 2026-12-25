"""Stream B production voice regressions (VM, 2026-12-20).

Defects found by synthetic/continuous/echo probing: ERROR wedge,
Smart Turn indefinite veto, Hindi echo undetected + no expiry,
spoken caps exceeded / stream drained after cap, linear-resample
aliasing, NaN PCM, sigmoid overflow, corrupt voice settings
crashing build, speaker generation race, mic opened with partial
components, interrupt spam while speaker drains.
Barge-in hard stop is preserved throughout.
"""
import struct
import threading
import time

import numpy as np
import pytest

from friday.profile.model import Profile
from friday.voice.interfaces import (
    KokoroTTS, WhisperCppSTT, build_voice_components,
    clean_spoken_text, clean_transcript, normalize_pcm,
    resample_pcm16, resolve_voice, sentence_chunks)
from friday.voice.loop import VoiceLoop
from friday.voice.pipeline import (
    COOLDOWN_FRAMES, MAX_FRAMES, OrbState, VoicePipeline)
from friday.voice.smart_turn import SmartTurnDetector, log_mel
from friday.voice.streaming import InterruptibleSpeaker, SentenceStreamer

FRAME = struct.pack("<512h", *([8000] * 512))
QUIET = b"\x00\x00" * 512


def prof():
    p = Profile(language="hinglish")
    p.set_enabled("voice_listening", True)
    return p


class Wake:
    def __init__(self):
        self.hits = 0

    def detect(self, frame):
        self.hits += 1
        return frame != QUIET  # real wake does not fire on silence


class VAD:
    def __init__(self, prob=1.0):
        self.p = prob

    def probability(self, frame):
        return self.p

    def reset(self):
        pass


class TTS:
    def __init__(self):
        self.texts = []

    def synthesize(self, text):
        self.texts.append(text)
        return b"\x01\x00" * 1600


class STT:
    def __init__(self, text="what is the time in Thane"):
        self.text = text

    def transcribe(self, audio, language="en"):
        return self.text


def make_pipe(**kw):
    kw.setdefault("wake", Wake())
    kw.setdefault("vad", VAD())
    kw.setdefault("stt", STT())
    kw.setdefault("tts", TTS())
    kw.setdefault("play", lambda a: None)
    return VoicePipeline(prof(), **kw)


def drive_utterance(pipe):
    pipe.feed_frame(FRAME)  # wake
    for _ in range(15):
        pipe.feed_frame(FRAME)
    pipe.vad = VAD(0.0)
    out = None
    for _ in range(25):
        out = pipe.feed_frame(QUIET) or out
    return out


# -- recovery: one failure must not deafen JARVIS -------------------
def test_stt_error_recovers_next_wake():
    class BadSTT:
        def transcribe(self, audio, language="en"):
            raise RuntimeError("boom")
    pipe = make_pipe(stt=BadSTT(), on_command=lambda t: "ok")
    assert drive_utterance(pipe) is None
    assert OrbState.ERROR in pipe.history
    assert pipe.state == OrbState.IDLE  # recovered, not wedged
    pipe.stt = STT()
    pipe.vad = VAD()
    assert drive_utterance(pipe) == "what is the time in Thane"


def test_brain_error_recovers_and_wake_vad_errors_guarded():
    pipe = make_pipe(
        on_command=lambda t: (_ for _ in ()).throw(RuntimeError("x")))
    assert drive_utterance(pipe) == "what is the time in Thane"
    assert OrbState.ERROR in pipe.history
    assert pipe.state == OrbState.IDLE  # recovered, not wedged

    class BadWake:
        def detect(self, frame):
            raise RuntimeError("wake boom")
    pipe2 = make_pipe(wake=BadWake())
    assert pipe2.feed_frame(FRAME) is None  # no crash, no wedge
    assert pipe2.state == OrbState.IDLE

    class BadVAD:
        def probability(self, frame):
            raise RuntimeError("vad boom")
        def reset(self):
            pass
    pipe3 = make_pipe(vad=BadVAD())
    pipe3._begin_listening()
    assert pipe3.feed_frame(FRAME) is None


def test_turn_veto_bounded_in_silence():
    calls = []
    pipe = make_pipe(turn_detector=lambda a: calls.append(1) or False,
                     on_command=lambda t: "done friend")
    out = drive_utterance(pipe)
    # extension happens once, recheck, then finish despite veto
    for _ in range(30):
        out = pipe.feed_frame(QUIET) or out
    assert out == "what is the time in Thane"
    assert len(calls) == 2


def test_continuous_speech_hard_cap_and_silence_no_command():
    commands = []
    pipe = make_pipe(on_command=lambda t: commands.append(t) or "ok")
    pipe.feed_frame(FRAME)
    out = None
    for _ in range(MAX_FRAMES + 50):  # never pauses
        out = pipe.feed_frame(FRAME) or out
        if out:
            break
    assert out == "what is the time in Thane"
    assert len(commands) == 1
    # silence after wake: no STT command, back to idle
    pipe2 = make_pipe(on_command=lambda t: commands.append(t))
    pipe2.vad = VAD(0.0)
    pipe2.feed_frame(FRAME)  # wake, then silence
    for _ in range(200):
        assert pipe2.feed_frame(QUIET) is None
    assert pipe2.state == OrbState.IDLE
    assert len(commands) == 1


# -- echo guard -------------------------------------------------------
def test_hindi_echo_detected_and_echo_expires():
    pipe = make_pipe()
    pipe._note_spoken("ठाणे में समय छह बजकर तीस मिनट है")
    assert pipe.is_echo_transcript("ठाणे में समय छह बजकर तीस मिनट है") is True
    pipe._last_spoken_at = time.monotonic() - 3600
    assert pipe.is_echo_transcript(
        "ठाणे में समय छह बजकर तीस मिनट है") is False


def test_echo_simulation_no_self_command_and_barge_latch():
    commands = []
    interrupts = []
    pipe = make_pipe(on_command=lambda t: commands.append(t))
    assert pipe.speak("It is six in Thane friend.") is True
    pipe.speaker_busy = lambda: True  # own TTS through speakers
    pipe.on_interrupt = lambda: interrupts.append(1)
    for _ in range(200):  # loud echo frames, prob 1.0
        assert pipe.feed_frame(FRAME) is None
    assert commands == []
    assert len(interrupts) == 1  # hard stop once, no spam
    assert pipe.state == OrbState.IDLE  # never listening to own TTS
    # speaker drains -> cooldown deaf -> pending listen (no wake)
    pipe.speaker_busy = lambda: False
    hits = pipe.wake.hits
    for _ in range(COOLDOWN_FRAMES):
        pipe.feed_frame(FRAME)
    assert pipe.wake.hits == hits
    assert pipe.state == OrbState.LISTENING


def test_cooldown_then_wake_works():
    pipe = make_pipe()
    assert pipe.speak("Hello friend, it is evening.") is True
    hits = pipe.wake.hits
    for _ in range(COOLDOWN_FRAMES):
        pipe.feed_frame(FRAME)
    assert pipe.wake.hits == hits  # deaf during echo tail
    import time as _t; pipe._last_spoken_at = _t.monotonic() - 30
    pipe.feed_frame(FRAME); pipe.feed_frame(FRAME)
    assert pipe.state == OrbState.LISTENING


# -- spoken caps ------------------------------------------------------
def test_speak_total_char_cap_hard():
    pipe = make_pipe()
    assert pipe.speak(
        " ".join(["word " * 100 + "."] * 3)) is True
    assert [len(t) for t in pipe.tts.texts] == [501, 94, 4]
    assert sum(len(t) for t in pipe.tts.texts) == 599


def test_speak_stream_stops_consuming_after_cap():
    consumed = [0]

    def gen():
        for i in range(1000):
            consumed[0] += 1
            yield f"Sentence {i} is here. "
    pipe = make_pipe()
    assert pipe.speak_stream(gen()) is True
    assert pipe.tts.texts == [
        f"Sentence {i} is here." for i in range(6)]
    assert consumed[0] == 7  # not drained forever


def test_speaker_cap_and_stream_count_accepted_only():
    gate = threading.Event()
    speaker = InterruptibleSpeaker(
        synthesize=lambda x: x,
        play=lambda a, s: gate.wait(2))
    accepted = [speaker.say(b"x" * 10) for _ in range(30)]
    assert InterruptibleSpeaker.MAX_PENDING == 8
    assert sum(1 for a in accepted if a is True) == 8
    assert accepted[:8] == [True] * 8
    assert accepted[8:] == [False] * 22
    speaker.interrupt()
    gate.set()
    speaker.shutdown()


def test_speaker_interrupted_item_never_plays():
    played = []
    gate = threading.Event()

    def synth(x):
        gate.wait(2)
        return x
    speaker = InterruptibleSpeaker(
        synthesize=synth, play=lambda a, s: played.append(a))
    speaker.say(b"same")
    speaker.say(b"same")
    time.sleep(0.05)
    speaker.interrupt()
    gate.set()
    assert speaker.wait_idle(2) is True
    assert played == []
    speaker.shutdown()


# -- TTS text / voice / resample --------------------------------------
def test_resample_antialias_pitch_duration():
    sr = 24000
    t = np.arange(sr) / sr
    alias = (0.8 * np.sin(2 * np.pi * 10000 * t) * 32767).astype(np.int16)
    y = np.frombuffer(resample_pcm16(alias.tobytes(), sr),
                      dtype=np.int16).astype(float)
    assert len(y) == 16000
    rms_ratio = np.sqrt((y ** 2).mean()) / (0.8 * 32767 / np.sqrt(2))
    assert rms_ratio < 0.01  # linear interp gave 0.62 at 6kHz
    tone = (0.5 * np.sin(2 * np.pi * 220 * t) * 32767).astype(np.int16)
    y = np.frombuffer(resample_pcm16(tone.tobytes(), sr),
                      dtype=np.int16).astype(float)
    spec = np.abs(np.fft.rfft(y * np.hanning(len(y))))
    peak = np.fft.rfftfreq(len(y), 1 / 16000)[int(np.argmax(spec))]
    assert peak == 220.0
    assert resample_pcm16(b"\x00", 24000) == b""  # odd byte safe


def test_normalize_nan_quiet_and_clipping():
    out = normalize_pcm([float("nan"), float("inf"), 0.5, -0.5])
    vals = struct.unpack("<4h", out)
    assert vals == (0, 0, 29162, -29162)
    quiet = struct.unpack("<2h", normalize_pcm([0.05, -0.05]))
    assert quiet == (29162, -29162)  # boosted, audible
    silence = struct.unpack("<2h", normalize_pcm([0.001, -0.001]))
    assert silence == (32, -32)  # noise not pumped


def test_voice_language_variants_and_sentence_chunks():
    assert resolve_voice("hi-IN", "hf_beta")["id"] == "hf_beta"
    assert resolve_voice("en", "AF_BELLA")["id"] == "af_bella"
    assert resolve_voice("hinglish")["id"] == "af_heart"
    assert sentence_chunks("Mr. Sharma is here. Hello friend.") == \
        ["Mr. Sharma is here.", "Hello friend."]
    assert sentence_chunks("नमस्ते दोस्त। आप कैसे हैं।") == [
        "नमस्ते दोस्त।", "आप कैसे हैं।"]
    streamer = SentenceStreamer()
    assert streamer.feed("Mr. Sharma is here. Next ") == \
        ["Mr. Sharma is here."]
    assert clean_spoken_text("Pay Rs. 500, 50% off") == \
        "Pay rupees 500, 50 percent off"


def test_kokoro_internal_typeerror_not_masked():
    class Eng:
        def __init__(self):
            self.calls = 0

        def create(self, text, voice=None, speed=1.0, lang=None):
            self.calls += 1
            raise TypeError("phonemizer bug")
    eng = Eng()
    with pytest.raises(TypeError, match="phonemizer bug"):
        KokoroTTS("en", engine=eng).synthesize("hello friend")
    assert eng.calls == 1

    class OldEng:
        def create(self, text, voice=None, lang=None):
            return np.zeros(2400, dtype=np.float32), 24000
    assert len(KokoroTTS("en", engine=OldEng()).synthesize(
        "hello")) == 3200


# -- STT language / tiers / transcript guard --------------------------
@pytest.mark.parametrize("lang,code", [
    ("en", "en"), ("en-US", "en"), ("hi", "hi"), ("Hindi", "hi"),
    ("hi-IN", "hi"), ("mr", "mr"), ("Marathi", "mr"),
    ("hinglish", "auto"), ("xx", "en")])
def test_stt_language_mapping(lang, code):
    assert WhisperCppSTT.stt_language(lang) == code


def test_repetition_loop_transcript_dropped():
    loud = struct.pack("<16000h", *([8000] * 16000))
    assert clean_transcript(" ".join(["तो"] * 60), loud) == ""
    assert clean_transcript("no no no please stop", loud) == \
        "no no no please stop"


def test_build_components_corrupt_settings_and_voices_gate(tmp_path):
    for name in ("hey_jarvis.onnx", "silero_vad.onnx",
                 "ggml-base-q5_1.bin", "kokoro-v1.0.onnx",
                 "whisper-cli"):
        (tmp_path / name).write_bytes(b"x")
    profile = Profile(language="hinglish", settings={
        "voice.speed": "fast", "voice.volume": None})
    built = build_voice_components(profile, tmp_path)
    # voices file missing -> TTS not ready, no crash on settings
    assert built["components"]["tts"] is None
    assert built["ready"] is False
    assert built["tts_settings"]["speed"] == 0.95
    assert built["tts_settings"]["voice"] == "af_heart"


# -- Smart Turn ---------------------------------------------------------
def test_smart_turn_sigmoid_overflow_and_odd_empty():
    class Sess:
        def get_inputs(self):
            return [type("I", (), {"name": "x"})()]

        def run(self, _, inp):
            return [np.array([[-1000.0]], dtype=np.float32)]
    detector = SmartTurnDetector("x", session=Sess())
    assert detector(b"\x00\x00" * 16000) is False
    assert detector(b"") is True
    assert log_mel(b"\x00" * 101).shape == (80, 800)
    empty_mel = log_mel(b"")
    assert empty_mel.shape == (80, 800)
    assert np.isfinite(empty_mel).all()
    assert float(np.abs(empty_mel).max()) == pytest.approx(1.5)


# -- loop autostart gating / logging status ----------------------------
def test_loop_real_mic_requires_full_chain():
    pipe = make_pipe(wake=None, vad=None, stt=None)
    loop = VoiceLoop(pipe)  # no stream factory = real mic path
    result = loop.start()
    assert result["status"] == "models_missing"
    assert set(result["missing"]) == {"wake", "vad", "stt"}
    status = loop.status()
    assert status["running"] is False
    assert status["overflows"] == 0


def test_loop_fake_frames_and_stop_resets_pending():
    pipe = make_pipe(on_command=lambda t: "It is six in Thane.")
    loop = VoiceLoop(pipe)
    pipe._pending_listen = True
    pipe._cooldown = 10
    loop.stop()
    assert pipe._pending_listen is False
    assert pipe._cooldown == 0
