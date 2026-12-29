"""Audit voice28 holdouts: voice-off/kill enforcement, strict bool,
fabricated success, NaN/bounds, unbounded buffers, redaction.

VM-only: fakes/fixtures/synthetic frames. No mic, speaker, network.
"""
import logging
import math
import threading
import time

import pytest

from friday.profile import Profile
from friday.voice.interfaces import KokoroTTS, LiveKitWakeDetector, SileroVAD, WhisperCppSTT, audio_stats, build_voice_components, choose_stt_tier, clean_transcript, is_silence, normalize_pcm, resample_pcm16, sentence_chunks, stt_threads, verbalize_for_speech
from friday.voice.loop import VoiceLoop
from friday.voice.pipeline import OrbState, VoicePipeline
from friday.voice.smart_turn import SmartTurnDetector, log_mel
from friday.voice.streaming import (
    BargeInGate, InterruptibleSpeaker, SentenceStreamer, frame_energy)
from friday.windows.audio import AudioAdapter

LOUD = b"\xff\x7f" * 512
SECRET = "sk-liveSECRETvalue123456"


def prof(on=True):
    p = Profile(language="en")
    if on:
        p.set_enabled("voice_listening", True)
    return p


class Wake:
    threshold = 0.5

    def score(self, frame):
        return 0.99


class VadSeq:
    def __init__(self, speech=15):
        self.n = 0
        self.speech = speech

    def probability(self, frame):
        self.n += 1
        return 0.9 if self.n <= self.speech else 0.0

    def reset(self):
        pass


class Stt:
    def __init__(self, out):
        self.out = out

    def transcribe(self, audio, language="en"):
        return self.out


class Tts:
    def __init__(self, audio=b"xx"):
        self.audio = audio

    def synthesize(self, text):
        return self.audio


def drive(pipe, frames=90):
    pipe.feed_frame(LOUD)  # wake
    out = None
    for _ in range(frames):
        out = pipe.feed_frame(LOUD)
        if out is not None:
            break
    return out


# -- voice-off / corrupt opt-in / kill -------------------------------

@pytest.mark.parametrize("value", [True, "1", "false", 1.9, 4, -1,
                                   None, [2]])
def test_corrupt_toggle_never_enables(value):
    p = Profile(language="en")
    p.toggle_levels = {"voice_listening": value}
    pipe = VoicePipeline(p, wake=Wake(), vad=VadSeq(),
                         stt=Stt("hi"), tts=Tts())
    assert pipe.enabled is False
    assert pipe.feed_frame(LOUD) is None
    assert pipe.speak("hello there.") is False
    assert pipe.state is OrbState.IDLE


def test_preset_alone_never_enables_even_if_preset_cell_on(monkeypatch):
    # Explicit opt-in record required, not a preset cell.
    import friday.profile.model as model
    monkeypatch.setitem(model.PRESETS["balanced"], "voice_listening",
                        model.AutonomyLevel.FREE)
    pipe = VoicePipeline(Profile(language="en"))
    assert pipe.enabled is False


def test_feed_frames_blocked_when_toggle_off():
    pipe = VoicePipeline(prof(on=False), wake=Wake(), vad=VadSeq(),
                         stt=Stt("open gmail"))
    loop = VoiceLoop(pipe)
    assert loop.feed_frames([LOUD] * 40) == []
    assert loop.commands == []
    assert loop.frames_fed == 0


def test_feed_frames_stops_when_toggle_turned_off_midstream():
    p = prof()
    pipe = VoicePipeline(p, wake=Wake(), vad=VadSeq(),
                         stt=Stt("open gmail"))
    loop = VoiceLoop(pipe)
    seen = []

    def frames():
        yield LOUD
        p.set_enabled("voice_listening", False)
        for _ in range(40):
            seen.append(1)
            yield LOUD

    assert loop.feed_frames(frames()) == []
    assert loop.commands == []


class Kill:
    def __init__(self, tripped=True):
        self.tripped = tripped


def _loop_pipe():
    return VoicePipeline(prof(), wake=Wake(), vad=VadSeq(),
                         stt=Stt("hi"), tts=Tts())


def test_kill_blocks_loop_start_and_restart():
    loop = VoiceLoop(_loop_pipe(), stream_factory=lambda: [LOUD],
                     kill=Kill(True))
    assert loop.start()["status"] == "kill_tripped"
    assert loop.status()["running"] is False
    # Tripping after a clean stop also blocks the next start.
    kill = Kill(False)
    loop2 = VoiceLoop(_loop_pipe(), stream_factory=lambda: [],
                      kill=kill)
    assert loop2.start()["status"] == "started"
    loop2.stop()
    kill.tripped = True
    assert loop2.start()["status"] == "kill_tripped"


@pytest.mark.parametrize("tripped", ["false", 1, 0, None])
def test_kill_strict_bool(tripped):
    # Only a real True trips; corrupt values must not be read as
    # either state by truthiness. "false"/1 block (fail closed),
    # 0/None are not a trip record either: block too? No: a kill
    # object that cannot state a bool is untrusted -> fail closed.
    loop = VoiceLoop(_loop_pipe(), stream_factory=lambda: [],
                     kill=Kill(tripped))
    assert loop.start()["status"] == "kill_tripped"


def test_loop_stop_honest_when_thread_blocked():
    gate = threading.Event()

    def factory():
        gate.wait(5)
        yield LOUD

    loop = VoiceLoop(_loop_pipe(), stream_factory=factory)
    assert loop.start()["status"] == "started"
    result = loop.stop()
    assert result["status"] in ("stopping", "stopped")
    if loop._thread.is_alive():
        assert result["status"] == "stopping"
        assert result["running"] is True
    gate.set()
    loop._thread.join(2)
    assert loop.status()["running"] is False


def test_reset_transient_clears_speaking():
    pipe = _loop_pipe()
    pipe._speaking = True
    pipe.reset_transient()
    assert pipe._speaking is False
    assert pipe.status()["speaking"] is False


# -- fabricated success: speak / heard --------------------------------

@pytest.mark.parametrize("audio", [b"", None, "text", 123])
def test_speak_empty_or_bad_audio_is_failure(audio):
    pipe = VoicePipeline(prof(), tts=Tts(audio),
                         play=lambda a: True)
    assert pipe.speak("Hello there friend.") is False
    assert pipe.state is not OrbState.ACTING


def test_speak_play_refusal_is_failure():
    pipe = VoicePipeline(prof(), tts=Tts(b"xx"),
                         play=lambda a: False)
    assert pipe.speak("Hello there friend.") is False


def test_speak_stream_empty_audio_is_failure():
    pipe = VoicePipeline(prof(), tts=Tts(b""),
                         play=lambda a: True)
    assert pipe.speak_stream(["Hello there friend. "]) is False


@pytest.mark.parametrize("text", [None, 123, {"a": 1}, b"hi"])
def test_speak_nontext_refused_not_crash(text):
    pipe = VoicePipeline(prof(), tts=Tts())
    assert pipe.speak(text) is False


def _speaker(synthesize, play):
    sp = InterruptibleSpeaker(synthesize, play)
    assert sp.say("hello world")
    assert sp.wait_idle(3)
    return sp


def test_speaker_heard_only_on_real_playback():
    sp = _speaker(lambda t: b"", lambda a, s: None)
    assert sp.heard_text == ""
    assert sp.errors  # empty synthesis is an honest error
    sp.shutdown()

    def boom(audio, stop):
        raise RuntimeError(f"api_key={SECRET} " + "x" * 5000)

    sp = _speaker(lambda t: b"xx", boom)
    assert sp.heard_text == ""
    assert sp.errors and SECRET not in sp.errors[0]
    assert len(sp.errors[0]) <= 300
    sp.shutdown()

    sp = _speaker(lambda t: b"xx", lambda a, s: False)
    assert sp.heard_text == ""
    sp.shutdown()


def test_speaker_say_rejects_bad_types_and_huge():
    sp = InterruptibleSpeaker(lambda t: b"xx", lambda a, s: None)
    for bad in [123, None, {"a": 1}, True, "x" * 100000,
                b"x" * 5_000_000]:
        assert sp.say(bad) is False
    sp.shutdown()


def test_speaker_shutdown_is_final_and_worker_exits():
    sp = _speaker(lambda t: b"xx", lambda a, s: None)
    sp.shutdown()
    sp._thread.join(2)
    assert not sp._thread.is_alive()
    assert sp.say("again") is False
    assert sp.heard_text == "hello world"


def test_maybe_resume_nan_window_and_failed_resume_honest():
    now = [1000.0]
    sp = InterruptibleSpeaker(lambda t: b"xx", lambda a, s: None,
                              resume_window_s=float("nan"),
                              clock=lambda: now[0])
    sp.say("one sentence")
    sp.interrupt()
    now[0] += 3600
    assert sp.maybe_resume() is False
    sp.shutdown()
    # Resume window itself is clamped finite.
    assert math.isfinite(sp.resume_window_s)


# -- pipeline transcript / reply honesty ------------------------------

@pytest.mark.parametrize("out", ["   ", 123, b"hello", None, ""])
def test_bad_transcript_never_reaches_brain(out):
    cmds = []
    pipe = VoicePipeline(prof(), wake=Wake(), vad=VadSeq(),
                         stt=Stt(out),
                         on_command=lambda t: cmds.append(t) or "ok.")
    assert drive(pipe) is None
    assert cmds == []


def test_transcript_bounded_and_control_stripped():
    cmds = []
    pipe = VoicePipeline(
        prof(), wake=Wake(), vad=VadSeq(),
        stt=Stt("hello\x1b[31m\x00 " + " ".join(
                f"word{i}" for i in range(5000))),
        on_command=lambda t: cmds.append(t) or "ok.")
    out = drive(pipe)
    assert out is not None and len(out) <= 2000
    assert "\x1b" not in out and "\x00" not in out
    assert cmds == [out]


@pytest.mark.parametrize("reply", [{"a": 1}, 123, b"hi", True])
def test_bad_reply_never_crashes_or_speaks(reply):
    pipe = VoicePipeline(prof(), wake=Wake(), vad=VadSeq(),
                         stt=Stt("hello there"), tts=Tts(),
                         on_command=lambda t: reply,
                         play=lambda a: True)
    assert drive(pipe) == "hello there"
    assert pipe.state is OrbState.IDLE


def test_transcript_not_logged_unredacted(caplog):
    pipe = VoicePipeline(
        prof(), wake=Wake(), vad=VadSeq(),
        stt=Stt(f"my api key is {SECRET} please"),
        on_command=lambda t: "ok.")
    with caplog.at_level(logging.INFO, logger="jarvis.voice"):
        drive(pipe)
    assert SECRET not in caplog.text


def test_component_error_redacted_and_bounded():
    class BadVad:
        def probability(self, frame):
            raise RuntimeError(f"token={SECRET} " + "y" * 5000)

    pipe = VoicePipeline(prof(), wake=Wake(), vad=BadVad(),
                         stt=Stt("hi"))
    pipe.feed_frame(LOUD)
    pipe.feed_frame(LOUD)
    assert SECRET not in pipe.last_error
    assert len(pipe.last_error) <= 300


def test_speaker_busy_error_fails_closed():
    pipe = _loop_pipe()
    pipe.speaker_busy = lambda: (_ for _ in ()).throw(
        RuntimeError("boom"))
    pipe.feed_frame(LOUD)
    # Unknown speaker state must not wake on possible own echo.
    assert pipe.state is OrbState.IDLE


def test_interrupt_failure_no_pending_listen():
    pipe = _loop_pipe()
    pipe._speaking = True
    pipe.on_interrupt = lambda: (_ for _ in ()).throw(
        RuntimeError("nope"))
    for _ in range(6):
        pipe.feed_frame(LOUD)
    assert pipe._pending_listen is False
    for _ in range(60):
        pipe.feed_frame(LOUD)
    assert pipe.state is OrbState.IDLE


@pytest.mark.parametrize("detect_out", ["false", 1, None])
def test_wake_detect_strict_bool(detect_out):
    class W:
        def detect(self, frame):
            return detect_out

    pipe = VoicePipeline(prof(), wake=W(), vad=VadSeq())
    for _ in range(3):
        pipe.feed_frame(LOUD)
    assert pipe.state is OrbState.IDLE


def test_wake_score_inf_and_bool_never_wake():
    for bad_score in [float("inf"), float("nan"), True, "0.99"]:
        class W:
            threshold = 0.5

            def score(self, frame, _s=bad_score):
                return _s

        pipe = VoicePipeline(prof(), wake=W(), vad=VadSeq())
        pipe.feed_frame(LOUD)
        assert pipe.state is OrbState.IDLE, bad_score


def test_frame_types_and_huge_frame_bounded():
    pipe = VoicePipeline(prof(), wake=Wake(), vad=VadSeq(speech=100),
                         stt=Stt("hi"))
    pipe.feed_frame(LOUD)
    for frame in ["text", None, 123]:
        pipe.feed_frame(frame)
    for _ in range(10):
        pipe.feed_frame(b"\xff\x7f" * 1_000_000)
    total = sum(len(f) for f in pipe._buffer)
    assert total <= 1_100_000


# -- interfaces: wake/vad/smart-turn ----------------------------------

class _Model:
    def __init__(self, result):
        self.result = result

    def predict(self, audio):
        return self.result


def test_wake_other_model_never_triggers():
    det = LiveKitWakeDetector(model=_Model({"other_model": 0.99}))
    assert det.score(LOUD) == 0.0
    assert det.detect(LOUD) is False


@pytest.mark.parametrize("score", [999.0, -5.0, float("inf"),
                                   float("nan"), True, "0.9"])
def test_wake_score_clamped_or_zero(score):
    det = LiveKitWakeDetector(model=_Model({"hey_jarvis": score}))
    value = det.score(LOUD)
    assert 0.0 <= value <= 1.0
    if score in (True, "0.9") or not math.isfinite(
            score if isinstance(score, float) else 0):
        assert value == 0.0


def test_threshold_zero_never_detects_silence():
    det = LiveKitWakeDetector(threshold=0,
                              model=_Model({"hey_jarvis": 0.0}))
    assert det.detect(b"\x00\x00" * 512) is False
    vad = SileroVAD(threshold=0, session=object())
    assert vad.is_speech(b"") is False
    for bad in [float("nan"), float("inf"), "0.5", True, -1, 2]:
        assert 0.0 < LiveKitWakeDetector(
            threshold=bad, model=_Model({})).threshold < 1.0
        assert 0.0 < SileroVAD(threshold=bad).threshold < 1.0


def test_vad_bad_output_never_speech():
    import numpy as np

    class Sess:
        def __init__(self, out):
            self.out = out

        def run(self, _none, inputs):
            return [self.out,
                    np.zeros((2, 1, 128), dtype=np.float32)]

    for out in [np.array([[float("inf")]]),
                np.array([[float("nan")]]),
                np.array([[]]), np.array([[True]])]:
        vad = SileroVAD(session=Sess(out))
        assert vad.probability(LOUD) == 0.0
        assert vad.is_speech(LOUD) is False


def test_smart_turn_unknown_never_confident():
    import numpy as np

    class Sess:
        def get_inputs(self):
            return [type("I", (), {"name": "x"})()]

        def run(self, _none, inputs):
            return [np.array([[float("nan")]])]

    det = SmartTurnDetector("x", session=Sess())
    with pytest.raises(Exception):
        det.probability(LOUD * 100)
    assert det.last_probability is None
    # __call__ fallback stays True (VAD hysteresis), not a claim.
    assert det(LOUD * 100) is True
    empty = SmartTurnDetector("x", session=Sess())
    with pytest.raises(Exception):
        empty.probability(b"")
    for bad in [float("nan"), float("inf"), "0.5", True, 0, 2]:
        assert 0.0 < SmartTurnDetector(
            "x", threshold=bad).threshold < 1.0


def test_log_mel_bad_input():
    with pytest.raises((TypeError, ValueError)):
        log_mel("not audio")
    assert log_mel(b"\xff\x7f" * 500_000).shape == (80, 800)


# -- interfaces: STT/TTS bounds and honesty ---------------------------

def test_audio_stats_bad_input_and_silence():
    for bad in [None, "text", 123, {"a": 1}]:
        assert audio_stats(bad)["samples"] == 0
        assert is_silence(bad) is True
    assert clean_transcript(None, LOUD) == ""
    assert clean_transcript(123, LOUD) == ""
    out = clean_transcript(
        "hi\x1b[31m\x00 " + " ".join(f"w{i}" for i in range(5000)), LOUD)
    assert "\x1b" not in out and len(out) <= 2000


def test_whisper_runner_bad_output_never_fabricated(tmp_path):
    model = tmp_path / "m.bin"
    model.write_bytes(b"x")
    loud = b"\xff\x7f" * 8000
    for out in [None, b"hello", 123, ["hi"], {"t": "hi"}]:
        stt = WhisperCppSTT(str(model), runner=lambda c, o=out: o)
        with pytest.raises(Exception):
            stt.transcribe(loud)


def test_whisper_threads_and_audio_bounds(tmp_path):
    model = tmp_path / "m.bin"
    model.write_bytes(b"x")
    for threads in [10 ** 9, -5, True, "4", float("nan")]:
        stt = WhisperCppSTT(str(model), threads=threads,
                            runner=lambda c: "hi")
        cmd = stt.command("x.wav", "en")
        assert 1 <= int(cmd[cmd.index("-t") + 1]) <= 16
    calls = []
    stt = WhisperCppSTT(str(model),
                        runner=lambda c: calls.append(c) or "hi")
    with pytest.raises(Exception):
        stt.transcribe(b"\xff\x7f" * 16000 * 60)  # 60s > cap
    assert calls == []


def test_kokoro_bad_rate_never_huge_or_garbled():
    class Eng:
        def __init__(self, rate):
            self.rate = rate

        def create(self, text, voice, speed, lang):
            return [0.5] * 2400, self.rate

    for rate in [float("inf"), float("nan"), -24000, True, 1,
                 10 ** 9, "24000"]:
        audio = KokoroTTS(engine=Eng(rate)).synthesize("hello")
        assert audio == b"", rate


def test_resample_and_normalize_bounds():
    for src, dst in [(True, 16000), (-24000, 16000), (1, 16000),
                     (24000, 10 ** 9), (float("nan"), 16000),
                     ("24000", 16000)]:
        with pytest.raises((TypeError, ValueError)):
            resample_pcm16(LOUD, src, dst)
    # Bool volume mutes exactly: silence, not full volume.
    assert normalize_pcm([0.5] * 10, volume=True) == \
        b"\x00\x00" * 10
    # bool volume is corrupt: must not become full volume.
    assert normalize_pcm([0.5] * 100, volume=True) != \
        normalize_pcm([0.5] * 100, volume=1.0)


def test_choose_tier_and_threads_corrupt_specs():
    assert choose_stt_tier({"cpus": 4}, override=["x"])["tier"]
    assert choose_stt_tier({"cpus": True, "ram_gb": True},
                           language=123)["tier"]
    assert 2 <= stt_threads({"cpus": True}) <= 8
    assert stt_threads({"cpus": "8"}) >= 2


def test_build_components_corrupt_settings(tmp_path):
    p = prof()
    p.settings = {"voice.speed": float("nan"),
                  "voice.volume": float("inf"),
                  "voice.voice": 123}
    view = build_voice_components(p, tmp_path)["tts_settings"]
    assert math.isfinite(view["speed"])
    assert math.isfinite(view["volume"])
    assert 0.5 <= view["speed"] <= 2.0
    assert 0.0 <= view["volume"] <= 1.0
    p.settings = "corrupt"
    built = build_voice_components(p, tmp_path)
    assert built["ready"] is False


def test_sentence_chunks_bad_and_bounded():
    assert sentence_chunks(None) == []
    assert sentence_chunks(123) == []
    chunks = sentence_chunks("Hello world. " * 10000)
    assert len(chunks) <= 100


# -- spoken text -------------------------------------------------------

@pytest.mark.parametrize("text,leak", [
    (f"password is {SECRET}", SECRET),
    (f"api key {SECRET}", SECRET),
    ("card 4111 1111 1111 1111", "4111"),
    ("call +91 98765 43210", "98765"),
    (r"open \\server\share\secret.txt", "secret.txt"),
    ("see ~/private/notes.txt", "notes.txt"),
    ("see src/friday/voice.py now", "voice.py"),
    ("<b>hello</b> &amp; welcome", "<b>"),
    ("otp is 123456", "123456"),
])
def test_spoken_never_reads_secrets_paths_markup(text, leak):
    out = verbalize_for_speech(text)
    assert leak not in out
    assert "<" not in out and ">" not in out


def test_spoken_max_chars_strict():
    assert verbalize_for_speech("hello world", max_chars=0) == ""
    for bad in [-5, float("nan"), float("inf"), True, "10"]:
        out = verbalize_for_speech("hello world again friend",
                                   max_chars=bad)
        assert 0 < len(out) <= 600
        assert out != "."


# -- streaming bounds / strict bool -----------------------------------

def test_sentence_streamer_bounded_and_typed():
    streamer = SentenceStreamer()
    out = streamer.feed("word " * 50000)  # no sentence end
    assert sum(len(s) for s in out) <= 10000
    assert len(streamer._buf) <= 10000
    with pytest.raises((TypeError, ValueError)):
        SentenceStreamer().feed(123)
    with pytest.raises((TypeError, ValueError)):
        SentenceStreamer().feed(None)


def test_barge_gate_strict_and_clamped():
    gate = BargeInGate(frames_needed=2, energy_floor=-1)
    assert gate.feed(b"\x00\x00" * 512, True) is False
    assert gate.feed(b"\x00\x00" * 512, True) is False
    gate = BargeInGate(frames_needed=1, energy_floor=0.0)
    assert gate.feed(LOUD, "false") is False
    assert gate.feed(LOUD, 1) is False
    for bad in [float("nan"), float("inf"), True, "4", -3, 10 ** 9]:
        gate = BargeInGate(frames_needed=bad,
                           energy_floor=float("nan"))
        assert 1 <= gate.frames_needed <= 64
        assert 0.0 < gate.energy_floor <= 1.0
    assert frame_energy("text") == 0.0
    assert frame_energy(None) == 0.0


# -- windows audio ------------------------------------------------------


def test_audio_adapter_no_double_call_on_internal_typeerror():
    class Backend:
        calls = 0

        def media_control(self, action, prefer_app="", text=""):
            type(self).calls += 1
            raise TypeError("internal bug")

    with pytest.raises(TypeError):
        AudioAdapter(Backend()).media("play")
    assert Backend.calls == 1


def test_reset_transient_clears_waiting_offline():
    pipe = _loop_pipe()
    pipe.set_waiting()
    pipe.reset_transient()
    assert pipe.state is OrbState.IDLE
    pipe.set_offline()
    pipe.reset_transient()
    assert pipe.state is OrbState.IDLE


def test_bad_model_paths_typed_error():
    from friday.voice.interfaces import VoiceDependencyError
    with pytest.raises(VoiceDependencyError):
        LiveKitWakeDetector(model_path=123).score(LOUD)
    with pytest.raises((VoiceDependencyError, TypeError, ValueError)):
        SileroVAD(model_path=123).probability(LOUD)


def test_speaker_shutdown_reports_blocked_worker():
    gate = threading.Event()
    sp = InterruptibleSpeaker(
        lambda t: b"xx", lambda a, s: gate.wait(5))
    assert sp.say("hello")
    time.sleep(0.1)
    assert sp.shutdown() is False  # worker still blocked in play
    gate.set()
    sp._thread.join(2)
    assert not sp._thread.is_alive()


