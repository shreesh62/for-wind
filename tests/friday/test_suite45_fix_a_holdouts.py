"""Suite45 lane A holdouts: warmup dates-paste accounting.

Prod8-d (91429d82) intentionally added one long dates-paste
parse shape ("12/12/2026 " * 55) to friday/warmup.py so the
arithmetic lane and its consequential span gates, opened by
operator-adjacent digits, are pre-paid during warmup instead
of inside the first pasted-dates command.  The exact count
pins in the speed-lightweight and suite7 holdouts were not
updated with it (31 parse shapes, 73 warmed, not 30/72);
suite45 lane A updated those pins, it did not relax them.
Prod13-c (1cc570bd) then added two research-and-save
planner shapes (English + romanised Marathi) so the first
model-bound goal does not pay heuristic/desktop fall-through
compilation inline; the operator tuple inherits both, so
warmed rose 73 -> 77 (planner 11 -> 13, operator 14 -> 16).
Suite50 lane A updated this exact pin to match, it was not
relaxed.

These unseen probes guard the semantics behind the pins so a
future shape change has to stay honest: the dates-paste
shape must be present exactly once (not dropped, not
duplicated to pad the count), every parse shape must be
unique real work, and the warmup summary's warmed count must
equal the sum of the lane shape counts derived from the
module constants plus the fixed gate/key/scan lanes -- the
same accounting production performs in
_warm_deterministic_lanes.
"""


def _derived_total(warmup):
    # Production accounting in _warm_deterministic_lanes:
    # one _run per parse shape, per route shape on both the
    # fastpath and desktop-match lanes, per planner shape and
    # per operator shape, plus the three fixed lanes that run
    # three shapes each (executor-gate, memory-keys,
    # secret-scan).
    return (len(warmup._PARSE_SHAPES)
            + 2 * len(warmup._ROUTE_SHAPES)
            + len(warmup._PLANNER_SHAPES)
            + len(warmup._OPERATOR_SHAPES) + 3 + 3 + 3)


def test_dates_paste_shape_present_exactly_once():
    from friday import warmup

    dates = "12/12/2026 " * 55
    # Exactly once: dropping it re-opens the cold
    # arithmetic/span-gate derivation prod8-d pre-paid, and
    # duplicating it would pad the exact pins with no new
    # lane compiled.
    assert warmup._PARSE_SHAPES.count(dates) == 1
    # It is a paste-length shape, not a short date line: a
    # short shape never reaches the long-paste gates.
    assert len(dates) > 512
    # Ordering (run32 coldboot): first-command lanes compile
    # before long pastes, heavy messaging/planner shapes
    # last, so a first command landing mid-warmup is not
    # queued behind paste derivation.
    shapes = warmup._PARSE_SHAPES
    assert shapes.index(dates) > shapes.index("open chrome")
    assert shapes.index(dates) < shapes.index(
        "message hello to alex on instagram")


def test_parse_shapes_unique():
    from friday import warmup

    # No duplicate padding: every parse shape is distinct
    # work, so the exact pins count real lanes.
    assert len(set(warmup._PARSE_SHAPES)) == \
        len(warmup._PARSE_SHAPES)
    # Exact anchor for the prod8-d addition; a future shape
    # change must update this deliberately, with its reason.
    assert len(warmup._PARSE_SHAPES) == 31


def test_warmup_summary_accounting_matches_lane_counts():
    from friday import warmup

    shapes_before = (warmup._PARSE_SHAPES, warmup._ROUTE_SHAPES,
                     warmup._PLANNER_SHAPES,
                     warmup._OPERATOR_SHAPES)
    summary = warmup.warm_deterministic_lanes(
        sleep=lambda _s: None)
    assert summary["failed"] == []
    assert summary["state"] == "done"
    # Warmed equals the sum of the lane shape counts derived
    # from the module constants, not a hard-coded total: a
    # silently dropped or double-run lane breaks this even
    # if an exact pin elsewhere is edited to match.
    assert summary["warmed"] == _derived_total(warmup)
    # And the derived total is the exact pin (suite45: 73;
    # prod13-c research-save shapes: 77, see module docstring).
    assert summary["warmed"] == 77
    # Purity: warming leaves the shape tuples untouched.
    assert (warmup._PARSE_SHAPES, warmup._ROUTE_SHAPES,
            warmup._PLANNER_SHAPES,
            warmup._OPERATOR_SHAPES) == shapes_before
