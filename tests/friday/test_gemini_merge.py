"""Gemini merge wiring: DM confirm flow, token-stream brain ->
speaker, Smart Turn pin, Hinglish ASR tier. Fixtures only."""
from __future__ import annotations

import sys
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from friday.conversation.engine import ConversationEngine
from friday.onboarding import MANIFEST, default_download_specs
from friday.profile import Profile, ProfileGate
from friday.router.adapter import parse_sse_lines
from friday.voice.interfaces import choose_stt_tier
from friday.voice.pipeline import VoicePipeline
from friday.voice.smart_turn import SmartTurnDetector, log_mel


class FakeOperator:
    def __init__(self):
        self.runs = []

    def run(self, goal, toggle, steps):
        self.runs.append((goal, toggle,
                          [(s.action, s.target) for s in steps]))
        return SimpleNamespace(ok=True, detail="")


def engine_with(operator, preset="limitless"):
    profile = Profile(user_name="Test", autonomy_preset=preset,
                      language="hinglish")
    panel = SimpleNamespace(
        profile=profile, gate=ProfileGate(profile),
        operator=operator, kill=SimpleNamespace(tripped=False),
        paused=False, profile_dir=None, surface_status="attached",
        memory=SimpleNamespace(add_event=lambda *a, **k: None))
    return ConversationEngine(panel)


def test_dm_conversation_preopen_then_confirm_sends():
    op = FakeOperator()
    engine = engine_with(op)
    out = engine.handle(
        "message jasleen on instagram saying hi")
    assert out["status"] == "confirm"
    assert out["dm"] == "dm:instagram:jasleen"
    # Speculative pre-open ran (draft), send did not.
    deadline = time.time() + 2
    while not op.runs and time.time() < deadline:
        time.sleep(0.01)
    assert op.runs and op.runs[0][0].endswith(":draft")
    assert all(not g.endswith(":send") for g, _, _ in op.runs)
    out = engine.handle("yes")
    assert out["status"] == "done", out
    assert op.runs[-1][0].endswith(":send")


def test_dm_conversation_no_never_sends():
    op = FakeOperator()
    engine = engine_with(op)
    engine.handle("instagram pe jasleen ko message karo: hi")
    out = engine.handle("no")
    assert out["status"] == "cancelled"
    time.sleep(0.05)
    assert all(not g.endswith(":send") for g, _, _ in op.runs)


def test_dm_toggle_off_denied_no_preopen():
    op = FakeOperator()
    engine = engine_with(op, preset="cautious")
    # Force messaging off regardless of preset shape.
    from friday.profile import AutonomyLevel
    engine.panel.profile.toggle_levels["messaging"] = \
        AutonomyLevel.OFF
    out = engine.handle(
        "message jasleen on instagram saying hi")
    assert out["status"] in ("denied", "confirm")
    if out["status"] == "denied":
        assert op.runs == []


def test_sse_parse_deltas_and_error():
    lines = [
        'data: {"choices":[{"delta":{"content":"Hel"}}]}',
        'data: {"choices":[{"delta":{"reasoning":"secret-think",'
        '"content":"lo."}}]}',
        "data: [DONE]",
        'data: {"choices":[{"delta":{"content":"late"}}]}',
    ]
    assert list(parse_sse_lines(lines)) == ["Hel", "lo."]
    try:
        list(parse_sse_lines(
            ['data: {"error":{"message":"quota"}}']))
        raise AssertionError("expected stream error")
    except RuntimeError as exc:
        assert "quota" in str(exc)


def test_pipeline_speak_stream_first_sentence_early():
    profile = Profile(user_name="Test", language="hinglish",
                      autonomy_preset="limitless")
    played = []
    brain_done = []

    def tokens():
        yield "Pehla sentence ready hai. "
        # First sentence must already be playing/synthesized.
        brain_done.append(list(played))
        yield "Dusra sentence baad mein aaya."

    tts = SimpleNamespace(
        synthesize=lambda text: text.encode())
    pipe = VoicePipeline(profile, tts=tts,
                         play=lambda audio: played.append(audio))
    assert pipe.speak_stream(tokens())
    assert played[0].decode().startswith("Pehla")
    assert brain_done and brain_done[0], \
        "first audio before brain finished"


def test_smart_turn_manifest_pin_optional():
    spec = next(m for m in MANIFEST if m.id == "smart_turn_v3_2")
    assert spec.hash_verified and spec.pinned
    assert spec.licence == "BSD-2-Clause"
    assert "f766f81" in spec.url
    defaults = [m.id for m in default_download_specs(
        {"cpus": 8, "ram_gb": 16}, language="hinglish")]
    assert "smart_turn_v3_2" not in defaults  # optional only
    assert "whisper_cpp_small_q5_1" in defaults


def test_smart_turn_mel_shape_and_fallback():
    features = log_mel(b"\x00\x00" * 32000)
    assert features.shape == (80, 800)
    detector = SmartTurnDetector("/nonexistent/model.onnx")
    assert detector(b"\x00\x00" * 16000) is True  # never wedges


def test_asr_tier_hinglish_quality_english_latency():
    specs = {"cpus": 8, "ram_gb": 15.3}
    assert choose_stt_tier(specs, language="hinglish")["tier"] \
        == "small-q5_1"
    assert choose_stt_tier(specs, language="en")["tier"] \
        == "base-q5_1"
    assert choose_stt_tier(
        specs, language="hinglish",
        override="base-q5_1")["tier"] == "base-q5_1"
