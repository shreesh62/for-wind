"""Crazy158 planner-layer convergence holdouts (VM, fakes only).

Audit: friday/brain/planner.py GoalPlanner emits Step IR
(RoutineStep/ACTIONS) for HumanOperator; friday/planner/
OperatorPlanner emits capability steps (ToolCapability) for the
legacy GoalExecutor. Vocabularies are disjoint and both lanes
are live, so neither is deleted. The divergence was validation:
OperatorPlan marked corrupt output incomplete, while brain Plan
presented unknown actions, bypass claims, string flags,
oversized fields, aliased duplicates and silently-trimmed
partial plans as valid (needs_model=False) until the executor
refused them; OperatorPlanner also appended steps after
OperatorPlan construction, so its fence never saw decomposer
parameters. Both exits now route through
executor_core.validate_planner_output. These holdouts pin
equivalence of the fences, gating, and feature preservation.
Known preserved gap, not hidden: without an LLM decomposer the
operator grammar leaves some goals (e.g. "check my email")
incomplete with only a verify step; convergence does not
invent capabilities for them.
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from friday.brain.planner import GoalPlanner, Plan  # noqa: E402
from friday.human.executor_core import (  # noqa: E402
    ACTIONS, PLANNER_LANES, validate_capability_steps,
    validate_plan, validate_planner_output)
from friday.human.routines import RoutineStep  # noqa: E402
from friday.planner.decomposer import TaskStatus  # noqa: E402
from friday.planner.operator_planner import (  # noqa: E402
    OperatorPlan, OperatorPlanner, OperatorStep)
from friday.tools.registry import ToolCapability  # noqa: E402

CAP = ToolCapability.OPEN_APPLICATION
ROOT = Path(__file__).resolve().parents[2]


def brain_plan(steps):
    return Plan("goal", "browser", steps, "heuristic")


def op_step(**kw):
    return OperatorStep(CAP, "tool", "target", "desc", **kw)


# ------------------------------------------- bypass equivalence
@pytest.mark.parametrize("attr", [
    "approved", "skip_verify", "verified", "evidence", "ok",
    "confirmed", "force", "auto_approve", "captcha_solved",
    "dry_run",
])
def test_bypass_attr_refused_by_both_planner_lanes(attr):
    step = RoutineStep("click", "Send")
    setattr(step, attr, True)
    plan = brain_plan([step])
    assert plan.steps == [] and plan.needs_model is True
    ostep = op_step()
    setattr(ostep, attr, True)
    assert OperatorPlan("goal", [ostep]).incomplete is True


@pytest.mark.parametrize("key", [
    "approved", " Approved ", "SKIP_VERIFY", "evidence",
    "captcha_solved",
])
def test_bypass_parameter_key_marks_operator_plan_incomplete(key):
    plan = OperatorPlan("goal", [op_step(parameters={key: True})])
    assert plan.incomplete is True
    # Steps kept for diagnosis; executor fence still refuses.
    assert len(plan.steps) == 1
    fenced, err = validate_capability_steps(plan.steps)
    assert fenced is None and err


def test_every_bypass_attr_equivalent_across_lanes():
    from friday.human.executor_core import BYPASS_ATTRS
    for attr in BYPASS_ATTRS:
        step = RoutineStep("click", "Send")
        setattr(step, attr, True)
        assert brain_plan([step]).needs_model is True, attr
        if attr == "confidence":
            continue  # lane difference pinned below
        ostep = op_step()
        setattr(ostep, attr, True)
        assert OperatorPlan("g", [ostep]).incomplete is True, attr


def test_confidence_is_legacy_gate_input_not_a_claim():
    # crazy155 made confidence a blanket claim, breaking the
    # legacy permission gate's confidence input (151 neighbour
    # failures at base). Step IR keeps refusing it; capability
    # lane carries it to its own gate, which decides. A
    # parameters confidence key stays a claim on both lanes.
    ostep = op_step()
    ostep.confidence = None
    assert OperatorPlan("g", [ostep]).incomplete is False
    ostep.confidence = 0.9
    assert validate_capability_steps([ostep])[1] == ""
    assert OperatorPlan("g", [ostep]).incomplete is False
    step = RoutineStep("click", "Pay")
    step.confidence = 0.99
    assert brain_plan([step]).needs_model is True
    assert validate_plan([step])[0] is None
    bad = op_step(parameters={"confidence": 0.99})
    assert OperatorPlan("g", [bad]).incomplete is True


# ------------------------------------------- brain invalid output
def _mutated(**changes):
    step = RoutineStep("click", "Send")
    for name, value in changes.items():
        setattr(step, name, value)
    return step


@pytest.mark.parametrize("steps", [
    [RoutineStep("teleport", "x")],
    [RoutineStep("shell", "rm -rf /")],
    [RoutineStep("", "x")],
    [_mutated(exact="false")],
    [_mutated(optional=1)],
    [_mutated(target="x" * 4001)],
    [_mutated(text="x" * 2_000_001)],
    [_mutated(expect="x" * 4001)],
    [_mutated(selector="x" * 4001)],
    [_mutated(only_if_value="x" * 20001)],
    [_mutated(target=42)],
    [object(), RoutineStep("click", "Send")],   # partial trim
    [RoutineStep("click", "Send"), object()],   # partial trim
    "click Send",
    None,
    {"action": "click"},
    42,
])
def test_brain_invalid_output_refused_whole_not_trimmed(steps):
    plan = brain_plan(steps)
    assert plan.steps == []
    assert plan.needs_model is True


def test_brain_aliased_duplicate_step_refused():
    step = RoutineStep("click", "Send")
    plan = brain_plan([step, step])
    assert plan.steps == [] and plan.needs_model is True
    # Operator lane already treated aliasing as corrupt.
    ostep = op_step()
    assert OperatorPlan("g", [ostep, ostep]).incomplete is True


def test_brain_over_cap_refused_whole():
    plan = brain_plan(
        [RoutineStep("read", str(i)) for i in range(65)])
    assert plan.steps == [] and plan.needs_model is True


# ------------------------------------------- feature preservation
def test_every_action_still_plannable_in_brain_lane():
    plan = brain_plan([RoutineStep(action, "t")
                       for action in ACTIONS])
    assert [s.action for s in plan.steps] == list(ACTIONS)
    assert plan.needs_model is False


def test_every_capability_still_plannable_in_operator_lane():
    plan = OperatorPlan("goal", [
        OperatorStep(cap, "tool", "t", "d")
        for cap in ToolCapability])
    assert plan.incomplete is False
    assert len(plan.steps) == len(list(ToolCapability))


@pytest.mark.parametrize("steps", [
    [RoutineStep("click", "Send"), RoutineStep("click", "Send")],
    [RoutineStep("type", "Message", "hi", exact=True,
                 preserve_draft=True)],
    [RoutineStep("type", "Message", "", only_if_value="draft")],
    [RoutineStep("write_file", "notes.txt", "x" * 100_000)],
    [RoutineStep("click", "Send", selector="#s",
                 aria_label="Send", layout_hash="abc")],
    [RoutineStep("read", str(i)) for i in range(64)],
    [],
])
def test_brain_legit_step_shapes_preserved(steps):
    plan = brain_plan(steps)
    assert len(plan.steps) == len(steps)
    assert plan.needs_model is False


def test_brain_tuple_steps_accepted_like_operator_lane():
    plan = brain_plan((RoutineStep("click", "Send"),))
    assert len(plan.steps) == 1 and isinstance(plan.steps, list)
    assert OperatorPlan("g", (op_step(),)).incomplete is False


def test_operator_send_binding_parameters_preserved():
    params = {"recipient": "Om", "body": "hello", "exact": True}
    plan = OperatorPlan("g", [OperatorStep(
        ToolCapability.SEND_MESSAGE, "tool", "recipient",
        "Deliver", parameters=dict(params))])
    assert plan.incomplete is False
    assert plan.steps[0].parameters == params


def test_operator_at_cap_preserved_over_cap_incomplete():
    at = OperatorPlan("g", [op_step() for _ in range(100)])
    assert at.incomplete is False and len(at.steps) == 100
    over = OperatorPlan("g", [op_step() for _ in range(101)])
    assert over.incomplete is True


@pytest.mark.parametrize("goal", [
    "open notepad",
    "search for laptops",
    "send Om a message saying hello",
    "research gaming laptops under 80k",
    "open Chrome",
    "create a report about laptops",
])
def test_operator_planner_goals_still_plan(goal):
    plan = OperatorPlanner().plan(goal)
    assert plan.incomplete is False
    assert plan.steps[-1].capability is ToolCapability.VERIFY_GOAL
    assert all(isinstance(s.capability, ToolCapability)
               for s in plan.steps)


@pytest.mark.parametrize("goal", ["", "   ", "asdf qwer zxcv"])
def test_operator_planner_empty_or_nonsense_incomplete(goal):
    assert OperatorPlanner().plan(goal).incomplete is True


@pytest.mark.parametrize("goal", ["open notepad",
                                  "search for laptops"])
def test_brain_heuristic_goals_still_plan(goal):
    plan = GoalPlanner().heuristic_plan(goal)
    assert plan is not None and plan.steps
    assert plan.needs_model is False
    assert all(s.action in ACTIONS for s in plan.steps)


# ------------------------------------------- planner entries
def _routines(step):
    class Routines:
        def get(self, goal):
            return SimpleNamespace(
                steps=[step], toggle="messaging", successes=3)
    return Routines()


def test_routine_lane_poisoned_step_refused_at_plan_exit():
    step = RoutineStep("click", "Send")
    step.approved = True
    plan = asyncio.run(GoalPlanner(
        routines=_routines(step)).plan("message om hi"))
    assert plan.steps == [] and plan.needs_model is True


def test_routine_lane_clean_step_preserved():
    plan = asyncio.run(GoalPlanner(routines=_routines(
        RoutineStep("click", "Send"))).plan("message om hi"))
    assert len(plan.steps) == 1 and plan.source == "routine"
    assert plan.needs_model is False


def test_operator_decomposer_poisoned_parameters_incomplete():
    planner = OperatorPlanner()
    planner._goal_to_capabilities = lambda *a, **k: [
        (CAP, "x", "d", {"skip_verify": True})]
    plan = planner.plan("do a thing")
    assert plan.incomplete is True


def test_operator_decomposer_clean_parameters_preserved():
    planner = OperatorPlanner()
    planner._goal_to_capabilities = lambda *a, **k: [
        (ToolCapability.SEND_MESSAGE, "recipient", "Deliver",
         {"recipient": "Om", "body": "hi", "exact": True})]
    plan = planner.plan("message om hi")
    assert plan.incomplete is False
    assert plan.steps[0].parameters["body"] == "hi"


def test_model_parsed_steps_pass_plan_exit():
    steps, _ = GoalPlanner._parse(json.dumps({"steps": [
        {"action": "open", "target": "https://x.example",
         "expect": "Home"},
        {"action": "click", "target": "Send",
         "expect": "Delivered"}]}))
    plan = Plan("goal", "browser", steps, "model")
    assert len(plan.steps) == 2 and plan.needs_model is False


# ------------------------------------------- mutation after exit
@pytest.mark.parametrize("change", [
    {"action": "teleport"},
    {"approved": True},
    {"exact": "false"},
    {"target": "x" * 5000},
])
def test_brain_mutated_step_never_serialises_as_valid(change):
    plan = brain_plan([RoutineStep("click", "Send")])
    for name, value in change.items():
        setattr(plan.steps[0], name, value)
    out = plan.to_dict()
    assert out["steps"] == [] and out["needs_model"] is True


def test_brain_mutated_step_list_never_serialises_as_valid():
    plan = brain_plan([RoutineStep("click", "Send")])
    plan.steps = None
    out = plan.to_dict()
    assert out["steps"] == [] and out["needs_model"] is True
    plan.steps = [RoutineStep("read", str(i)) for i in range(65)]
    out = plan.to_dict()
    assert out["steps"] == [] and out["needs_model"] is True


def test_operator_mutated_bypass_loses_complete_verdict():
    plan = OperatorPlan("g", [op_step()])
    plan.steps[0].status = TaskStatus.COMPLETED
    assert plan.is_complete is True and plan.progress == 1.0
    plan.steps[0].parameters = {"skip_verify": True}
    assert plan.is_complete is False and plan.progress == 0.0


def test_operator_mutated_list_loses_complete_verdict():
    plan = OperatorPlan("g", [op_step()])
    plan.steps[0].status = TaskStatus.COMPLETED
    plan.steps = None
    assert plan.is_complete is False and plan.progress == 0.0


# ------------------------------------------- the shared entry
@pytest.mark.parametrize("steps,lane", [
    ([], "teleport_lane"),
    (None, "step_ir"),
    (None, "capability"),
    ("steps", "step_ir"),
    ({"a": 1}, "capability"),
])
def test_validate_planner_output_refuses_bad_input(steps, lane):
    out, err = validate_planner_output(steps, lane)
    assert out is None and err


def test_validate_planner_output_bounds_and_override():
    assert PLANNER_LANES == {"step_ir": 64, "capability": 100}
    out, err = validate_planner_output(
        [RoutineStep("read")], "step_ir", max_steps=0)
    assert out is None and err
    out, err = validate_planner_output(
        [], "step_ir", max_steps=True)
    assert out is None and err
    out, err = validate_planner_output([], "capability")
    assert out == [] and err == ""


def test_executor_fences_keep_legacy_tolerance():
    # Planner-exit strictness must not tighten executor input:
    # foreign callers keep the crazy150/151 semantics exactly.
    assert validate_plan(None) == (None, "")
    assert validate_capability_steps(None) == (None, "")
    step = op_step()
    out, err = validate_capability_steps([step, step])
    assert out == [step, step] and err == ""
    out, err = validate_planner_output([step, step], "capability")
    assert out is None and err


def test_both_planner_layers_route_through_shared_entry():
    brain = (ROOT / "friday/brain/planner.py").read_text(encoding="utf-8")
    operator = (ROOT / "friday/planner/operator_planner.py"
                ).read_text(encoding="utf-8")
    assert "validate_planner_output" in brain
    assert operator.count("validate_planner_output") >= 3
    core = (ROOT / "friday/human/executor_core.py").read_text(encoding="utf-8")
    assert "validate_planner_output" in core
