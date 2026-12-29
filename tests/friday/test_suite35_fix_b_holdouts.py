"""Suite35 cluster B holdouts: warmup accounting/purity.

Prod2-d (3efd8cf9) intentionally added one long money-paste
parse shape to warmup so the first pasted bill does not pay
the semantic-arithmetic / consequential span-gate derivation
inline; the exact count pins in the speed-lightweight and
suite7 holdouts were not updated with it (30 parse shapes,
72 warmed, not 29/71).  These unseen probes guard the
semantics behind the pins so a future shape change has to
stay honest: warmed must equal the sum of the lane tuples
plus the fixed gate/key/scan lanes, shapes must not be
duplicated to pad the count, the money-paste class must
actually reach the semantic lane, warmup must restore GC
state and leave the shape tuples untouched, and the
one-shot status must report the same accounting.
"""
import gc
import time


def _derived_total(warmup):
    # parse + fastpath(route) + desktop-match(route)
    # + planner + operator + executor-gate 3
    # + memory-keys 3 + secret-scan 3.
    return (len(warmup._PARSE_SHAPES)
            + 2 * len(warmup._ROUTE_SHAPES)
            + len(warmup._PLANNER_SHAPES)
            + len(warmup._OPERATOR_SHAPES) + 9)


def test_warmup_accounting_matches_lane_tuples():
    from friday import warmup

    shapes_before = (warmup._PARSE_SHAPES, warmup._ROUTE_SHAPES,
                     warmup._PLANNER_SHAPES,
                     warmup._OPERATOR_SHAPES)
    # No duplicate padding: every parse shape is distinct
    # work, so the exact pins count real lanes.
    assert len(set(warmup._PARSE_SHAPES)) == \
        len(warmup._PARSE_SHAPES)
    gc_before = gc.isenabled()
    summary = warmup.warm_deterministic_lanes(
        sleep=lambda _s: None)
    assert summary["failed"] == []
    assert summary["state"] == "done"
    assert summary["warmed"] == _derived_total(warmup)
    # Purity: GC state restored, shape tuples untouched.
    assert gc.isenabled() == gc_before
    assert (warmup._PARSE_SHAPES, warmup._ROUTE_SHAPES,
            warmup._PLANNER_SHAPES,
            warmup._OPERATOR_SHAPES) == shapes_before


def test_money_paste_shape_class_reaches_semantic_lane(
        monkeypatch):
    from friday import warmup
    import friday.human.arithmetic as arithmetic

    money = [s for s in warmup._PARSE_SHAPES
             if len(s) > 512 and "percent" in s
             and ("rs" in s or "$" in s or "lakh" in s)]
    assert money, "long money-paste warmup shape missing"
    # Ordering (run32 coldboot): first-command lanes compile
    # before long pastes, heavy messaging/planner shapes last.
    shapes = warmup._PARSE_SHAPES
    assert shapes[0] == "status"
    assert shapes.index(money[0]) > shapes.index("open chrome")
    assert shapes.index(money[0]) < shapes.index(
        "message hello to alex on instagram")

    # An unseen long money paste must reach the semantic
    # arithmetic lane the warmup shape pre-pays; a short
    # money line is not the class being warmed.
    calls = []
    original = arithmetic.semantic_arithmetic

    def counting(text, today=None):
        calls.append(len(text))
        return original(text, today=today)

    monkeypatch.setattr(
        arithmetic, "semantic_arithmetic", counting)
    from friday.conversation.parser import parse
    unseen = "bill total rs 2400 plus $15 with 18 percent gst " * 40
    assert len(unseen) > 512
    result = parse(unseen)
    assert result is not None
    assert calls and max(calls) > 512


def test_warmup_one_shot_status_accounting():
    from friday import warmup

    prior = warmup._reset_for_tests()
    try:
        assert warmup.start_warmup_once() is True
        assert warmup.start_warmup_once() is False
        deadline = time.time() + 60
        while warmup.warmup_status()["state"] == "running" \
                and time.time() < deadline:
            time.sleep(0.05)
        status = warmup.warmup_status()
        assert status["state"] == "done", status
        assert status["failed"] == []
        assert status["warmed"] == _derived_total(warmup)
    finally:
        warmup._reset_for_tests()
        if prior[0]:
            warmup.start_warmup_once()
