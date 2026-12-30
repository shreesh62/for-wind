"""Suite44 planner-overhead holdouts (2026-12-30).

Failure B: planner_stub_overhead batch_p95 52.662ms vs the
50ms budget under suite load (isolated ~5ms).  Root cause:
_plan_settings_toggle rebuilt its static unsupported-concept
dict, ambiguous set and 1,295-key filter on every call and
_is_negated_clause ran that matcher twice per novel goal
even with no negation marker; FastPathRouter recompiled its
builtin patterns per construction.  Tables/patterns are now
built once, the negation marker is checked before the
toggle exemption, and builtin patterns are shared compiled.
Budget and batch shape unchanged.  Dry-run, voice off,
stub model only; nothing executes, nothing sent.
"""
import asyncio
import os

os.environ.setdefault("FRIDAY_DRY_RUN", "1")
os.environ.setdefault("JARVIS_DRY_RUN", "1")
os.environ.setdefault("JARVIS_DISABLE_VOICE_AUTOSTART", "1")

from friday.benchmarks.first_action import _StubModel
from friday.brain.planner import (
    GoalPlanner, _is_negated_clause, _plan_settings_toggle,
    _settings_toggle_tables)
from friday.profile.fastpath import FastPathRouter

# Unseen novel goals: no deterministic lane may claim them,
# so each must reach the stub model exactly as before.
NOVEL_GOALS = [
    "summarise the thermodynamics chapter into revision notes",
    "mere physics notes ko ek page mein samjhao",
    "compare two budget phones for camera quality",
    "draft a weekly study timetable for board exams",
    "माझ्या नोट्सचा सारांश तयार कर",
]


def test_novel_goals_still_reach_model():
    for goal in NOVEL_GOALS:
        stub = _StubModel(0.0)
        plan = asyncio.run(
            GoalPlanner(privacy_router=stub).plan(goal))
        assert stub.called_at is not None, goal
        assert plan.source == "model" and plan.steps, goal


def test_toggle_tables_built_once_and_shared():
    first = _settings_toggle_tables()
    second = _settings_toggle_tables()
    assert first is second
    unsup, pages, unsup_pattern, pm_pattern = first
    assert unsup["hotspot"] == "ms-settings:network-mobilehotspot"
    assert len(pages) > 1000
    assert "hotspot" in unsup_pattern
    assert pm_pattern.startswith("(")


def test_toggle_neighbours_unchanged():
    wifi = _plan_settings_toggle("wifi band karo")
    assert wifi[0] == "system_control"
    assert [(s.action, s.target, s.text) for s in wifi[1]] == [
        ("settings_toggle", "wifi", "off")]
    hotspot = _plan_settings_toggle("hotspot on karo")
    assert [(s.action, s.target) for s in hotspot[1]] == [
        ("open", "ms-settings:network-mobilehotspot")]
    assert _plan_settings_toggle(
        "summarise the thermodynamics chapter") is None
    assert _plan_settings_toggle("alt tab kara") is None


def test_negation_exemption_neighbours():
    # Toggle name, not a prohibition.
    assert _is_negated_clause("do not disturb on karo") is False
    assert _is_negated_clause("do not disturb band karo") is False
    # Real prohibitions stay negated.
    assert _is_negated_clause("do not delete the file") is True
    assert _is_negated_clause("never send that email") is True
    assert _is_negated_clause("form jama karu nako") is True
    # No marker: not negated (and no toggle matcher needed).
    assert _is_negated_clause(
        "summarise the thermodynamics chapter") is False
    assert _is_negated_clause("wifi band karo") is False


def test_fastpath_builtins_shared_but_rules_independent():
    one, two = FastPathRouter(), FastPathRouter()
    assert one.route("open gmail").handled is True
    assert two.route("open gmail").handled is True
    assert one._rules[0].pattern is two._rules[0].pattern
    one.add(r"^zebra launch$", "zebra")
    assert one.route("zebra launch").handled is True
    assert two.route("zebra launch").handled is False
