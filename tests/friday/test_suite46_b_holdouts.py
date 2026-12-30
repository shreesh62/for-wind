"""Suite46 lane B holdouts — cognitive-state clamp extremes (unseen values).

Deterministic companion to
``test_m22_cognitive_state.py::test_p1_load_clamped_snapshot_independent_json``,
whose Hypothesis strategy only generates finite values in [-5, 5]. These
holdouts drive a fixed sequence of values the property test never generates —
magnitudes far beyond the clamp, one-ulp steps past both boundaries, the
smallest subnormal, signed zero, and non-finite inputs — through
set_load / adjust_load / set_focus, asserting after every step that load and
attention stay clamped to [0, 1], that a snapshot is an independent copy, and
that to_dict() is strict-JSON safe (no NaN/Infinity tokens).
"""

from __future__ import annotations

import json
import math

from friday.cognition.state import CognitiveMode, CognitiveStateManager

# (kind, value, expected cognitive_load afterwards). Non-finite inputs are
# "unknown", never saturated: set/focus map them to 0.0 and adjust leaves the
# current load untouched (see _clamp01 / adjust_load in state.py).
_EXTREME_OPS = [
    ("set", 1e308, 1.0),
    ("adjust", -1e308, 0.0),
    ("adjust", 1e308, 1.0),
    ("set", math.nextafter(1.0, 2.0), 1.0),
    ("set", math.nextafter(0.0, -1.0), 0.0),
    ("set", 5e-324, 5e-324),  # smallest positive subnormal survives unclamped
    ("adjust", 5e-324, 1e-323),
    ("set", -0.0, 0.0),
    ("set", 0.9999999999999999, 0.9999999999999999),
    ("focus", 1e308, 1.0),
    ("focus", -1e308, 0.0),
    ("focus", math.nextafter(1.0, 2.0), 1.0),
    ("set", math.inf, 0.0),
    ("set", 0.375, 0.375),
    ("adjust", math.inf, 0.375),  # unknown delta must not zero/saturate
    ("adjust", math.nan, 0.375),
    ("adjust", -math.inf, 0.375),
    ("focus", math.nan, 0.0),
    ("focus", math.inf, 0.0),
    ("set", -1e308, 0.0),
]


def test_extreme_ops_stay_clamped_snapshot_independent_and_strict_json():
    mgr = CognitiveStateManager()
    for kind, value, expected in _EXTREME_OPS:
        if kind == "set":
            mgr.set_load(value)
        elif kind == "adjust":
            mgr.adjust_load(value)
        else:
            mgr.set_focus("holdout-goal", attention=value)
            snap = mgr.snapshot()
            assert snap.focus == "holdout-goal"
            assert snap.active_goal == "holdout-goal"
            assert 0.0 <= snap.attention <= 1.0
            assert snap.attention == expected

        snap = mgr.snapshot()
        assert snap.cognitive_load == expected, (kind, value)
        assert 0.0 <= snap.cognitive_load <= 1.0
        assert isinstance(snap.background_active, bool)

        # Strict JSON after every step: allow_nan=False raises if any
        # non-finite float leaked into the projection.
        projected = snap.to_dict()
        restored = json.loads(json.dumps(projected, allow_nan=False))
        assert restored == projected
        assert restored["cognitive_load"] == expected

    # Snapshot independence at an extreme end state: corrupting every
    # mutable field of a snapshot (including beyond-clamp / non-finite
    # values) must not move the manager, and the next snapshot re-clamps.
    mgr.set_focus("holdout-goal", attention=1e308)
    baseline = mgr.snapshot().to_dict()
    snap = mgr.snapshot()
    snap.cognitive_load = math.inf
    snap.attention = -1e308
    snap.reasoning_budget = math.nan
    snap.background_active = True
    snap.mode = CognitiveMode.EXECUTION
    snap.focus = "mutated"
    assert mgr.snapshot().to_dict() == baseline
    assert mgr.snapshot().cognitive_load == 1.0
    assert mgr.snapshot().focus == "holdout-goal"
    # Even the corrupted snapshot itself projects to strict JSON, clamped.
    corrupted = json.loads(json.dumps(snap.to_dict(), allow_nan=False))
    assert corrupted["cognitive_load"] == 0.0  # non-finite is unknown, not 1
    assert corrupted["attention"] == 0.0
    assert corrupted["reasoning_budget"] == 0.0
