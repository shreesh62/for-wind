"""Audit fixes7 holdouts: NaN clamps, caps, frontend null progress.

Core disease: ``max(0.0, min(1.0, nan))`` is 1.0 in Python, so a
corrupt NaN score/confidence/volume clamped to perfect/full.
"""
import math
from pathlib import Path

NAN = float("nan")
INF = float("inf")


def test_cognition_state_nan_is_zero_not_full():
    from friday.cognition.state import CognitiveStateManager
    mgr = CognitiveStateManager()
    mgr.set_focus("g1", attention=NAN)
    snap = mgr.snapshot()
    assert snap.attention == 0.0
    assert snap.cognitive_load == 0.0


def test_reflection_record_nan_confidence_and_error():
    from friday.cognition.reflection import (
        FiveQuestions, ReflectionRecord, ReflectionScale)
    rec = ReflectionRecord(
        goal_id="g", scale=ReflectionScale.TASK, capability="c",
        environment="e", predicted_beliefs=(), observed_beliefs=(),
        predicted_confidence=NAN, prediction_error=NAN,
        questions=FiveQuestions(False, False, False, (), False),
        verified=False, calibration_delta=NAN)
    assert rec.predicted_confidence == 0.0
    assert rec.prediction_error == 1.0  # unknown error != perfect
    assert rec.calibration_delta == 0.0


def test_calibrator_nan_and_cap():
    from friday.cognition.reflection import ConfidenceCalibrator
    cal = ConfidenceCalibrator()
    cal.observe(NAN, True)
    assert cal.calibration_error == 1.0
    for _ in range(1500):
        cal.observe(0.5, True)
    assert len(cal._samples) == 1000


def test_reflection_layers_nan_error_and_key_cap():
    from friday.cognition.reflection_layers import (
        LongTermReflector, _as_float, _window_for)
    from collections import OrderedDict
    assert _as_float(NAN, 1.0) == 1.0
    assert _as_float(INF, 1.0) == 1.0
    samples = OrderedDict()
    for i in range(600):
        _window_for(samples, f"cap{i}", 5)
    assert len(samples) == 512
    assert "cap0" not in samples and "cap599" in samples
    ref = LongTermReflector(error_threshold=NAN)
    assert ref._error_threshold == 0.5


def test_competence_nan_never_permits_irreversible():
    from friday.competence.model import CompetenceModel, NEUTRAL_PRIOR
    model = CompetenceModel(decay_half_life_ticks=NAN)
    assert model._decay_half_life == 10_000.0
    model.record_outcome(("cap", "env"), success=True, tick=0)
    # Corrupt the STORED record (the returned node is a copy).
    model._nodes[("cap", "env")].record = \
        type("R", (), {"confidence": NAN})()
    assert model.confidence(("cap", "env")) == NEUTRAL_PRIOR
    assert model.effective_confidence(("cap", "env"), 10**9) == NEUTRAL_PRIOR
    assert not model.is_permitted(("cap", "env"), "irreversible")


def test_competence_node_cap():
    from friday.competence.model import CompetenceModel
    model = CompetenceModel()
    model._MAX_NODES = 10
    for i in range(25):
        model.record_outcome((f"c{i}", "e"), success=True)
    assert len(model._nodes) == 10


def test_voice_nan_threshold_volume_speed_ctx():
    from friday.voice.interfaces import (
        KokoroTTS, LiveKitWakeDetector, SileroVAD, WhisperCppSTT,
        normalize_pcm, stt_threads)
    assert LiveKitWakeDetector(threshold=NAN).threshold == 0.5
    assert SileroVAD(threshold=INF).threshold == 0.5
    tts = KokoroTTS(speed=NAN, volume=NAN)
    # Corrupt NaN volume falls back to silence, never full volume.
    assert tts.speed == 0.95 and tts.volume == 0.0
    assert WhisperCppSTT.audio_ctx(NAN) == 1500
    assert WhisperCppSTT.audio_ctx(INF) == 1500
    assert stt_threads({"cpus": INF}) == 4
    # NaN volume falls back, does not crash; samples sanitised.
    assert normalize_pcm([0.5, NAN], volume=NAN)


def test_memory_cosine_and_finite01():
    from friday.memory_brain.core import _finite01, cosine
    assert cosine([NAN, 1.0], [1.0, 1.0]) == 0.0
    assert cosine(["x"], [1.0]) == 0.0
    assert _finite01(NAN, 0.5) == 0.5
    assert _finite01(INF) == 0.0


def test_panel_frontend_null_progress():
    html = (Path(__file__).resolve().parents[2]
            / "friday" / "ui" / "panel.html").read_text(encoding="utf-8")
    # num(null) must be fallback, not Number(null) === 0.
    assert "v == null" in html
    assert "num(t.fraction, null)" in html
    assert "stepsTotal > 0" in html
    assert "num(job.percent, null)" in html
    # Unknown download percent omits aria-valuenow instead of 0
    # (a11y18 spells the unknown out in aria-valuetext instead).
    assert "pct == null" in html
    assert 'aria-valuetext="In progress, amount unknown"' in html
    assert math.isfinite(0.0)
