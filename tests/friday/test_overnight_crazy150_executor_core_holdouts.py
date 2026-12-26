"""crazy150 holdouts: executor-core contract (Step IR in, Verdict
out), caller boundaries, duplicate-layer pins. Fakes only."""
import math
import pathlib

import pytest

from friday.human.executor_core import (
    ACTIONS, BYPASS_ATTRS, CALLER_BOUNDARIES, MAX_STEPS,
    STEP_SOURCES, EvidenceVerdict, audit_boundary_source,
    validate_plan, verdict_timing_ok)
from friday.human.routines import RoutineStep

ROOT = pathlib.Path(__file__).resolve().parents[2]


def step(action="click", **kw):
    return RoutineStep(action=action, target=kw.pop("target", "OK"),
                       **kw)


# --- Step IR validation ---
@pytest.mark.parametrize("action", ACTIONS)
def test_every_action_in_vocabulary_validates(action):
    steps, err = validate_plan([step(action)])
    assert err == "" and len(steps) == 1


@pytest.mark.parametrize("bad", ["CLICK", " click", "exec", "shell",
                                 "", "click ", "delete", "send"])
def test_unknown_or_respelled_action_refused(bad):
    s = step(); s.action = bad
    assert validate_plan([s])[0] is None


@pytest.mark.parametrize("attr", sorted(BYPASS_ATTRS))
def test_caller_gate_or_verdict_claim_refused(attr):
    s = step(); setattr(s, attr, True)
    steps, err = validate_plan([s])
    assert steps is None and "only the executor" in err


@pytest.mark.parametrize("source", sorted(STEP_SOURCES))
def test_every_known_source_same_fences(source):
    s = step(); s.approved = True
    assert validate_plan([s], source=source)[0] is None
    assert validate_plan([step()], source=source)[1] == ""


@pytest.mark.parametrize("source", ["voice", "root", "", "PANEL",
                                    None, 7])
def test_unknown_source_refused_voice_never_steps(source):
    assert validate_plan([step()], source=source)[0] is None


@pytest.mark.parametrize("flag", ["exact", "preserve_draft",
                                  "selector_healed",
                                  "allow_submit_keys", "optional"])
@pytest.mark.parametrize("value", ["false", "true", 1, 0, None, []])
def test_mutated_bool_flag_refused(flag, value):
    s = step(); setattr(s, flag, value)
    assert validate_plan([s])[0] is None


@pytest.mark.parametrize("field,value", [
    ("target", None), ("target", 5), ("text", b"x"),
    ("expect", ["x"]), ("selector", {}), ("aria_label", 1.5),
    ("layout_hash", True), ("only_if_value", 9),
    ("target", "x" * 4001), ("expect", "x" * 4001),
    ("only_if_value", "x" * 20001)])
def test_field_type_and_caps_refused(field, value):
    s = step(); setattr(s, field, value)
    assert validate_plan([s])[0] is None


def test_plan_shape_bounds():
    assert validate_plan(None) == (None, "")
    assert validate_plan("click OK")[0] is None
    assert validate_plan({"action": "click"})[0] is None
    assert validate_plan([step()] * (MAX_STEPS + 1))[0] is None
    assert validate_plan(tuple([step()]))[1] == ""
    assert validate_plan([])[1] == ""


def test_executor_delegates_to_contract():
    from friday.human.executor import ACTIONS as EA, _validate_steps
    assert EA is ACTIONS
    s = step(); s.skip_verify = True
    assert _validate_steps([s])[0] is None
    assert _validate_steps([s], source="routine")[0] is None
    assert _validate_steps([step()], source="scheduler")[1] == ""


# --- Evidence verdict exactness ---
@pytest.mark.parametrize("kw,ok", [
    (dict(effect="confirmed", evidence="window 'Notes' focused"), True),
    (dict(effect="unconfirmed", evidence="clicked"), False),
    (dict(effect="none", evidence="clicked"), False),
    (dict(effect="", evidence="clicked"), False),
    (dict(effect="confirmed", evidence=""), False),
    (dict(effect="confirmed", evidence="   "), False),
    (dict(effect="confirmed", evidence="save failed"), False),
    (dict(effect="confirmed", evidence="Error: denied"), False),
    (dict(effect="confirmed", evidence="target not found"), False),
    (dict(effect="confirmed", evidence="done",
          escalation="foreground"), False),
    (dict(effect="confirmed", evidence="done",
          status="needs_approval"), False),
    (dict(effect="confirmed", evidence="done",
          status="needs_choice"), False),
    (dict(effect="confirmed", evidence="done", status="done"), True),
])
def test_verdict_ok_is_derived_not_asserted(kw, ok):
    assert EvidenceVerdict(action="click", **kw).ok is ok


def test_verdict_unknown_action_never_ok():
    v = EvidenceVerdict(action="shell", effect="confirmed",
                        evidence="ran")
    assert v.ok is False and v.to_dict()["ok"] is False


def test_verdict_from_step_result():
    from friday.human.executor import StepResult
    r = StepResult(step=step(), ok=True, evidence="button pressed",
                   effect="confirmed")
    assert EvidenceVerdict.from_step_result(r).ok is True
    r2 = StepResult(step=step(), ok=True, evidence="pressed",
                    effect="unconfirmed")
    assert EvidenceVerdict.from_step_result(r2).ok is False


@pytest.mark.parametrize("value,ok", [
    (0, True), (12.5, True), (3_600_000, True), (-1, False),
    (True, False), (math.nan, False), (math.inf, False),
    ("12", False), (None, False), (3_600_001, False)])
def test_verdict_timing_exactness(value, ok):
    assert verdict_timing_ok(value) is ok


# --- Interface boundaries on the real tree ---
@pytest.mark.parametrize("rel", [
    "friday/memory/controller.py", "friday/memory/stores.py",
    "friday/brain/scheduler.py", "friday/api/routes/panel.py"])
def test_callers_do_not_drive_surfaces_directly(rel):
    text = (ROOT / rel).read_text(encoding="utf-8", errors="ignore")
    assert audit_boundary_source(text) == []


@pytest.mark.parametrize("text", [
    "from friday.human.surfaces import Surface",
    "import pyautogui", "import uiautomation", "import pywinauto"])
def test_boundary_audit_catches_direct_access(text):
    assert audit_boundary_source(text)


def test_boundary_map_covers_all_subsystems():
    for name in ("planner", "brain", "memory", "scheduler",
                 "panel", "repair", "safety", "voice"):
        assert name in CALLER_BOUNDARIES
    assert "never" in CALLER_BOUNDARIES["voice"]


def test_duplicate_layer_pins_single_actions_source():
    executor_src = (ROOT / "friday/human/executor.py").read_text(encoding="utf-8")
    assert "from friday.human.executor_core import ACTIONS" \
        in executor_src
    assert 'ACTIONS = ("open"' not in executor_src
    planner_src = (ROOT / "friday/brain/planner.py").read_text(encoding="utf-8")
    assert "from friday.human.executor import ACTIONS" in planner_src
