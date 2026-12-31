"""Suite50 lane A holdouts: warmup accounting + dedupe.

Prod13-c (1cc570bd) intentionally added two research-and-save
planner shapes to friday/warmup.py (English + romanised
Marathi) so the first model-bound goal does not pay the
heuristic/desktop fall-through compilation inline.  The
operator tuple is built from the planner tuple, so it
inherited both shapes and the warmed total rose 73 -> 77.
Suite50 lane A updated the exact pins in the suite45,
suite7 and speed-lightweight holdouts; these unseen probes
guard the semantics behind the new pins so the bump cannot
be padding: each research shape is present exactly once in
both tuples, every planner/operator shape is unique real
work, the operator tuple really is planner-plus-extras, and
the summary count equals the lane accounting derived from
the module constants.

Also: prod13-b duplicated the Devanagari participle for
"received" in the executor negation-bridge set (already
present from prod9-b); removing the duplicate must not
change verifier behaviour, so unseen returned-money
negations still never false-ok and landed evidence still
passes.
"""

import pytest


_RESEARCH_SHAPES = (
    "open brave, compare three ways to stop bathroom "
    "mirror fogging and save a summary to mirror-fog.md",
    "firefox ughad, pavsalyat bhinti olepana kami "
    "karnyache teen upay shodha ani summary "
    "olepana-tips.md madhe jatan kara",
)


def test_research_shapes_exactly_once_in_planner_and_operator():
    from friday import warmup

    for shape in _RESEARCH_SHAPES:
        # Exactly once: dropping one re-opens the cold
        # model-bound fall-through prod13-c pre-paid, and
        # duplicating one would pad the 77 pin with no new
        # lane compiled.
        assert warmup._PLANNER_SHAPES.count(shape) == 1
        assert warmup._OPERATOR_SHAPES.count(shape) == 1


def test_planner_and_operator_shapes_unique_and_nested():
    from friday import warmup

    assert len(set(warmup._PLANNER_SHAPES)) == \
        len(warmup._PLANNER_SHAPES)
    assert len(set(warmup._OPERATOR_SHAPES)) == \
        len(warmup._OPERATOR_SHAPES)
    # Operator is planner-plus-extras by construction, so a
    # planner addition moves both counts together.
    planner = warmup._PLANNER_SHAPES
    assert warmup._OPERATOR_SHAPES[:len(planner)] == planner
    extras = warmup._OPERATOR_SHAPES[len(planner):]
    assert extras
    assert not set(extras) & set(planner)
    assert len(planner) == 13
    assert len(warmup._OPERATOR_SHAPES) == 16


def test_warmup_warmed_equals_derived_lane_accounting():
    from friday import warmup

    summary = warmup.warm_deterministic_lanes(
        sleep=lambda _s: None)
    assert summary["failed"] == []
    assert summary["state"] == "done"
    # Parse once, route on fastpath + desktop-match lanes,
    # planner, operator, plus three fixed lanes of three
    # (executor-gate, memory-keys, secret-scan).  Derived
    # from module constants, not the pin.
    derived = (len(warmup._PARSE_SHAPES)
               + 2 * len(warmup._ROUTE_SHAPES)
               + len(warmup._PLANNER_SHAPES)
               + len(warmup._OPERATOR_SHAPES) + 3 + 3 + 3)
    assert summary["warmed"] == derived
    assert summary["warmed"] == 77


@pytest.mark.parametrize("text,expect", [
    ("रक्कम परत मिळाले नाही", "रक्कम"),
    ("ठेव परत मिळाले नाही", "ठेव"),
    ("रक्कम मिळाले नाही", "रक्कम"),
])
def test_deduped_participle_still_bridges_negation(text, expect):
    from friday.human.executor import _expect_scan

    assert _expect_scan(text, expect) is False


@pytest.mark.parametrize("text,expect", [
    ("रक्कम परत मिळाले", "रक्कम"),
    ("ठेव मिळाले", "ठेव"),
])
def test_landed_received_evidence_still_ok(text, expect):
    from friday.human.executor import _expect_scan

    assert _expect_scan(text, expect) is True
