"""Voice latency fix regressions (PC evidence 2026-12-20).

Defects: slow STT decode, Silero prob ~0.03 on speech (missing
64-sample context); silence hallucinated 'you'. TinyASR is now
the only STT engine; these tests pin its wiring and gates.
"""
import gzip
import math
import struct

import pytest

from friday.onboarding import MANIFEST, default_download_specs
from friday.profile.model import Profile
from friday.voice.interfaces import (
    SileroVAD, audio_stats, build_voice_components,
    clean_transcript, is_silence, stt_threads)
from friday.voice.pipeline import OrbState, VoicePipeline
from friday.voice.tinyasr import TinyAsrSTT


def pcm(seconds, amp=8000, freq=220):
    n = int(16000 * seconds)
    return struct.pack("<%dh" % n, *[
        int(amp * math.sin(2 * math.pi * freq * i / 16000))
        for i in range(n)])


SILENCE = b"\x00\x00" * 16000
SPEECH = pcm(1.0)


@pytest.mark.parametrize("cpus,threads", [(2, 2), (4, 4), (8, 8),
                                          (12, 8), (16, 8), (64, 8)])
def test_threads_physical_clamped(cpus, threads):
    assert stt_threads({"cpus": cpus}) == threads


def test_manifest_stt_packs_pinned_hash_consent():
    by_id = {m.id: m for m in MANIFEST}
    for mid in ("tinyasr_en_ru_uk", "tinyasr_hi_mr_ur"):
        m = by_id[mid]
        assert m.hash_verified is True and m.pinned is True
        assert len(m.sha256) == 64
        assert all(c in "0123456789abcdef" for c in m.sha256)
        assert m.licence == "Apache-2.0"
        assert m.role == "stt_pack"
    # Only-engine manifest: no other STT model/binary role.
    assert {m.role for m in MANIFEST} <= {
        "wake", "vad", "stt_pack", "tts", "turn"}
    defaults = [m.id for m in default_download_specs(
        {"cpus": 8, "ram_gb": 15.3})]
    assert {"tinyasr_en_ru_uk", "tinyasr_hi_mr_ur"} <= set(defaults)
    assert "smart_turn_v3_2" not in defaults


def _fake_models(tmp_path):
    for name in ("hey_jarvis.onnx", "silero_vad.onnx",
                 "kokoro-v1.0.onnx", "voices-v1.0.bin"):
        (tmp_path / name).write_bytes(b"x")
    for name in ("en-ru-uk.tzf.gz", "hi-mr-ur.tzf.gz"):
        (tmp_path / name).write_bytes(gzip.compress(b"x"))
    (tmp_path / "tinyasr").mkdir()
    (tmp_path / "tinyasr" / "tinyasr-shim").write_bytes(b"x")
    (tmp_path / "tinyasr" / "tinyasr-shim").chmod(0o755)
    return tmp_path


def test_build_components_wires_only_stt_engine(tmp_path):
    built = build_voice_components(
        Profile(user_name="T"), _fake_models(tmp_path),
        specs={"cpus": 8, "ram_gb": 15.3})
    assert built["stt_engine"] == "tinyasr"
    assert isinstance(built["components"]["stt"], TinyAsrSTT)
    assert built["components"]["stt"].threads == 8
    assert built["stt_notice"] == ""
    assert built["ready"] is True


def test_stt_command_language_routing(tmp_path):
    _fake_models(tmp_path)
    stt = TinyAsrSTT(tmp_path, threads=4)
    cmd = stt.command()
    assert "--threads" in cmd
    assert cmd[cmd.index("--threads") + 1] == "4"
    assert any(a.startswith("en=") for a in cmd)
    assert any(a.startswith("hi=") for a in cmd)


def test_silence_never_reaches_decoder(tmp_path):
    called = []
    stt = TinyAsrSTT(tmp_path, shim="/bin/true",
                     runner=lambda c: called.append(c) or "you")
    assert stt.transcribe(SILENCE) == ""
    assert stt.transcribe(b"") == ""
    assert stt.transcribe(pcm(0.1)) == ""          # too short
    assert stt.transcribe(pcm(1.0, amp=50)) == ""  # near-silence
    assert called == []
    assert stt.transcribe(SPEECH, language="hi") == "you"
    assert len(called) == 1  # real energy does decode, exactly once
    assert called[0]["lang"] == "hi"


def test_hallucination_gate_low_energy_only():
    quiet = pcm(1.0, amp=500)
    assert is_silence(quiet) is False
    assert clean_transcript("you", quiet) == ""
    assert clean_transcript("Thank you for watching.", quiet) == ""
    assert clean_transcript("[BLANK_AUDIO]", quiet) == ""
    assert clean_transcript("you", SPEECH) == "you"
    assert clean_transcript("open gmail please", quiet) == \
        "open gmail please"
    assert audio_stats(SILENCE)["rms"] == 0


# -- Silero context ------------------------------------------------------
class FakeSession:
    """Records input shapes; prob high only for 576-wide input."""

    def __init__(self):
        self.shapes = []
        self.contexts = []

    def run(self, _none, inputs):
        import numpy as np
        x = inputs["input"]
        self.shapes.append(x.shape)
        self.contexts.append(x[0, :64].copy())
        prob = 0.9 if x.shape[1] == 576 else 0.03
        return [np.array([[prob]], dtype=np.float32),
                inputs["state"]]


def test_silero_prepends_64_context_and_carries_state():
    pytest.importorskip("numpy")
    sess = FakeSession()
    vad = SileroVAD(session=sess)
    frame = pcm(512 / 16000)
    assert vad.probability(frame) == pytest.approx(0.9)
    assert sess.shapes == [(1, 576)]
    assert (sess.contexts[0] == 0).all()  # first: zero context
    vad.probability(frame)
    import numpy as np
    tail = (np.frombuffer(frame, dtype=np.int16)
            .astype(np.float32) / 32768.0)[-64:]
    assert np.allclose(sess.contexts[1], tail)  # carried context
    vad.reset()
    vad.probability(frame)
    assert (sess.contexts[-1] == 0).all()


def test_silero_odd_lengths_and_empty():
    pytest.importorskip("numpy")
    sess = FakeSession()
    vad = SileroVAD(session=sess)
    assert vad.probability(b"") == 0.0
    assert vad.probability(pcm(0.1)) == pytest.approx(0.9)  # multi-window
    assert sess.shapes and all(s == (1, 576) for s in sess.shapes)
    assert vad.probability(pcm(0.01)) == pytest.approx(0.9)  # padded tail


# -- endpointing ---------------------------------------------------------
class ProbVAD:
    def __init__(self, probs):
        self.probs = list(probs)

    def probability(self, frame):
        return self.probs.pop(0) if self.probs else 0.0

    def reset(self):
        pass


class Wake:
    def detect(self, frame):
        return frame == b"wake"


class STT:
    def __init__(self):
        self.audio = None

    def transcribe(self, audio, *, language="en"):
        self.audio = audio
        return "kal subah saat baje uthana"


def make_pipe(probs, **kw):
    stt = STT()
    prof = Profile(user_name="T", language="hinglish")
    prof.set_enabled("voice_listening", True)  # explicit opt-in
    pipe = VoicePipeline(prof,
                         wake=Wake(), vad=ProbVAD(probs), stt=stt,
                         on_command=lambda t: "ok", **kw)
    pipe.feed_frame(b"wake"); pipe.feed_frame(b"wake")
    return pipe, stt


FRAME = pcm(512 / 16000)


def test_endpoint_hangover_not_single_silence():
    pipe, stt = make_pipe([0.9] * 20 + [0.1] * 30)
    out = None
    for i in range(49):
        out = pipe.feed_frame(FRAME) or out
        if i == 25:   # mid-pause: must not have finished yet
            assert out is None and pipe.state == OrbState.LISTENING
    assert out == "kal subah saat baje uthana"
    assert stt.audio and len(stt.audio) > len(FRAME) * 20


def test_endpoint_pause_mid_sentence_survives():
    # speech, 300ms pause, more speech, long silence -> one turn
    probs = [0.9] * 15 + [0.1] * 9 + [0.9] * 15 + [0.1] * 25
    pipe, _ = make_pipe(probs)
    outs = [pipe.feed_frame(FRAME) for _ in probs]
    assert [o for o in outs if o] == ["kal subah saat baje uthana"]


def test_cough_dropped_and_no_speech_timeout():
    pipe, stt = make_pipe([0.9] * 3 + [0.1] * 25)
    assert all(pipe.feed_frame(FRAME) is None for _ in range(28))
    assert stt.audio is None
    pipe2, _ = make_pipe([0.1] * 200)
    for _ in range(160):
        pipe2.feed_frame(FRAME)
    assert pipe2.state == OrbState.IDLE


def test_turn_detector_veto_extends_once():
    calls = []
    pipe, _ = make_pipe([0.9] * 20 + [0.1] * 40,
                        turn_detector=lambda a: calls.append(1)
                        or len(calls) > 1)
    outs = [pipe.feed_frame(FRAME) for _ in range(60)]
    assert [o for o in outs if o] == ["kal subah saat baje uthana"]
    assert len(calls) == 2


def test_barge_in_needs_consecutive_speech():
    pipe, _ = make_pipe([0.9, 0.1] + [0.9] * 6)  # 6 sustained = barge (echo guard)
    pipe._speaking = True
    pipe._set(OrbState.ACTING)
    pipe.feed_frame(FRAME)   # echo blip
    pipe.feed_frame(FRAME)
    assert pipe._speaking is True
    for _ in range(6):
        pipe.feed_frame(FRAME)
    assert pipe._speaking is False
    assert pipe.state == OrbState.IDLE  # hard stop, fresh wake required


def test_silence_utterance_gated_in_pipeline():
    pipe, stt = make_pipe([0.9] * 20 + [0.1] * 25)
    silent_frame = b"\x00\x00" * 512
    outs = [pipe.feed_frame(silent_frame) for _ in range(45)]
    assert all(o is None for o in outs)
    assert stt.audio is None
    assert pipe.state == OrbState.IDLE
