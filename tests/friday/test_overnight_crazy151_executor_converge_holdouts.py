"""crazy151 holdouts: legacy executor lane converged behind
executor_core. Fakes only; no browser/model/network."""
import pathlib
from types import SimpleNamespace

import pytest

from friday.executor import ExecutionResult, GoalExecutor
from friday.human.executor_core import (
    BYPASS_ATTRS, CALLER_BOUNDARIES, EvidenceVerdict, bypass_claim,
    validate_capability_steps, validate_plan)
from friday.human.routines import RoutineStep
from friday.planner.decomposer import TaskStatus
from friday.tools.registry import ToolCapability

ROOT = pathlib.Path(__file__).resolve().parents[2]
GEN = ToolCapability.GENERATE_TEXT


def step(cap=GEN, target="hello", **kw):
    s = SimpleNamespace(
        capability=cap, target=target, description="d",
        parameters={}, can_skip=False, skip_reason="",
        status=TaskStatus.PENDING, confidence=None)
    for k, v in kw.items():
        setattr(s, k, v)
    return s


def run(steps, goal="goal", **ex_kw):
    return GoalExecutor(**ex_kw).execute_plan(
        SimpleNamespace(steps=steps), goal)


@pytest.fixture(autouse=True)
def _dry(monkeypatch):
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")


# --- bypass fence: every claim refuses whole legacy plan ---
# crazy158: "confidence" excluded on this lane only -- it is the
# legacy permission gate's own input (executor authorize(...,
# confidence=step.confidence)), the gate decides; crazy155's
# blanket claim broke that feature. Step IR still refuses it
# and a parameters confidence key is still a claim (crazy158
# holdouts pin both).
@pytest.mark.parametrize(
    "attr", sorted(BYPASS_ATTRS - {"confidence"}))
def test_bypass_attr_refuses_whole_plan_nothing_runs(attr):
    good = step()
    bad = step(**{attr: True})
    r = run([good, bad])
    assert r.success is False and r.steps_executed == 0
    assert "only the executor" in r.summary
    assert good.status is TaskStatus.PENDING  # never dispatched


@pytest.mark.parametrize("key", ["approved", " Approved ", "SKIP_VERIFY",
                                 "verified", "evidence", "force",
                                 "trusted", "ok", "confirmed"])
def test_bypass_parameters_key_refused(key):
    s = step(ToolCapability.SEND_MESSAGE, "someone")
    s.parameters = {key: True, "recipient": "someone",
                    "body": "hi"}
    r = run([s], goal="send hi")
    assert r.success is False and r.steps_executed == 0


@pytest.mark.parametrize("params", [
    {"exact": True, "body": "verbatim draft"},
    {"recipient": "a", "body": "hi", "no_send": True},
    {7: "non-text key tolerated"}])
def test_legit_parameters_not_claims(params):
    s = step()
    s.parameters = params
    # step() carries confidence=None, the legacy gate input.
    assert bypass_claim(s, allow_confidence=True) is None
    assert validate_capability_steps([s])[1] == ""


def test_bypass_on_completed_step_still_refuses():
    s = step(status=TaskStatus.COMPLETED, approved=True)
    r = run([s, step()])
    assert r.steps_executed == 0 and r.success is False


def test_bypass_claim_spelling_and_human_lane_parity():
    s = RoutineStep(action="click", target="OK")
    s.parameters = {" Approved": True}
    assert validate_plan([s])[0] is None
    assert bypass_claim(step(force=False)) == "force"  # presence


# --- core validator shape/source/bound ---
@pytest.mark.parametrize("source", ["voice", "root", "", "PANEL",
                                    None, 7])
def test_unknown_source_refused(source):
    assert validate_capability_steps([step()],
                                     source=source)[0] is None


def test_known_sources_same_fence():
    for source in ("planner", "repair", "memory", "scheduler",
                   "panel", "brain", "routine", "conversation",
                   "test"):
        assert validate_capability_steps(
            [step()], source=source)[1] == ""
        assert validate_capability_steps(
            [step(approved=True)], source=source)[0] is None


@pytest.mark.parametrize("steps,max_steps", [
    ("click", 500), ({"a": 1}, 500), ([step()] * 3, 2),
    ([step()], True), ([step()], -1), ([step()], "5"),
    ([step()], 2.5)])
def test_shape_and_bound_refused(steps, max_steps):
    assert validate_capability_steps(
        steps, max_steps=max_steps)[0] is None


def test_none_and_empty_and_tuple():
    assert validate_capability_steps(None) == (None, "")
    assert validate_capability_steps([])[1] == ""
    assert validate_capability_steps(tuple([step()]))[1] == ""


# --- equivalence: legacy tolerance/features preserved ---
def test_unknown_capability_then_valid_still_runs():
    r = run([step("nonsense_cap"), step()])
    assert r.steps_executed == 2 and r.success is False
    assert "unknown capability" in r.step_log[0]


def test_nontext_target_tolerated_as_before():
    r = run([step(target=12345)])
    assert r.steps_executed == 1


def test_exact_draft_generate_feature_preserved():
    s = step()
    s.parameters = {"exact": True, "body": "verbatim draft"}
    r = run([s], goal="write a draft email")
    assert r.success is True
    assert r.final_content == "verbatim draft"


@pytest.mark.parametrize("can_skip,executed", [
    (True, 0), (False, 1), ("false", 1), (1, 1)])
def test_can_skip_semantics_unchanged(can_skip, executed):
    r = run([step(can_skip=can_skip)])
    assert r.steps_executed == executed


@pytest.mark.parametrize("status", [TaskStatus.COMPLETED,
                                    TaskStatus.SKIPPED,
                                    TaskStatus.FAILED])
def test_finished_or_failed_steps_not_rerun(status):
    r = run([step(status=status)])
    assert r.steps_executed == 0 and r.steps_skipped == 1


def test_duplicate_consequential_still_deduped():
    gen = step()
    gen.parameters = {"exact": True, "body": "content"}
    s1 = step(ToolCapability.CREATE_FILE, "a.txt")
    s2 = step(ToolCapability.CREATE_FILE, "a.txt")
    fake_tool = SimpleNamespace(create_file=lambda name, content:
        SimpleNamespace(is_success=True, target=name, error="",
                        evidence=SimpleNamespace(
                            raw={"path": name, "size": 7})))
    r = run([gen, s1, s2], goal="create file a.txt",
            file_tool=fake_tool)
    assert r.steps_skipped >= 1
    assert any("duplicate consequential" in x
               for x in r.step_log)


def test_prior_failure_withholds_consequential():
    bad = step("nonsense_cap")
    send = step(ToolCapability.SEND_MESSAGE, "someone")
    r = run([bad, send], goal="send hi")
    assert any("consequential" in x and "withheld" in x
               for x in r.step_log)
    assert r.success is False


def test_send_gate_unchanged_without_claim(monkeypatch):
    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    s = step(ToolCapability.SEND_MESSAGE, "someone")
    s.parameters = {"recipient": "someone", "body": "hi"}
    r = run([s], goal="send hi to someone")
    assert r.success is False
    assert "WITHHELD by permission gate" in r.step_log[0]


def test_confidence_claim_does_not_release_send(monkeypatch):
    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    s = step(ToolCapability.SEND_MESSAGE, "someone",
             confidence=1.0)
    s.parameters = {"recipient": "someone", "body": "hi"}
    r = run([s], goal="send hi")
    assert r.success is False
    assert "WITHHELD" in r.step_log[0]


def test_registry_dispatch_feature_preserved(monkeypatch):
    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    tool = SimpleNamespace(
        name="reader",
        handler=lambda p: SimpleNamespace(
            is_success=True, message="file body text",
            error="", metadata={"content": "file body text"}))
    registry = SimpleNamespace(find_tools=lambda cap: [tool])
    r = run([step(ToolCapability.READ_FILE, "a.txt")],
            goal="check a.txt", registry=registry)
    assert r.steps_executed == 1
    assert "reader" in r.step_log[0]


def test_oversize_and_malformed_plan_unchanged():
    r = run([step()] * 501)
    assert r.steps_executed == 0 and "too large" in r.summary
    r2 = GoalExecutor().execute_plan(
        SimpleNamespace(steps="nope"), "g")
    assert r2.steps_executed == 0 and r2.success is False


# --- repair lane ---
def _prior():
    return ExecutionResult(goal="g", success=False, summary="",
                           steps_executed=0, steps_skipped=0)


@pytest.mark.parametrize("attr", ["approved", "skip_verify",
                                  "verified", "force"])
def test_repair_bypass_refused(attr):
    prior = _prior()
    a = step(**{attr: True})
    assert GoalExecutor().execute_repair(
        [a], "g", prior) is False
    assert prior.step_log == []


def test_repair_normal_action_still_attempted():
    prior = _prior()
    s = step()
    s.parameters = {"exact": True, "body": "x"}
    # generate with no model fails honestly, but repair ran it
    GoalExecutor().execute_repair([s], "g", prior)
    assert any("[repair]" in x for x in prior.step_log)


# --- verdict exactness + feature surface pins ---
@pytest.mark.parametrize("kw,ok", [
    (dict(effect="confirmed", evidence="window focused"), True),
    (dict(effect="confirmed", evidence="save failed"), False),
    (dict(effect="unconfirmed", evidence="done"), False),
    (dict(effect="confirmed", evidence=""), False)])
def test_verdict_still_derived(kw, ok):
    assert EvidenceVerdict(action="click", **kw).ok is ok


def test_legacy_lane_pinned_in_boundary_map():
    assert "validate_capability_steps" in \
        CALLER_BOUNDARIES["legacy_operator"]


def test_both_lanes_route_through_core_source_pin():
    legacy = (ROOT / "friday/executor.py").read_text(encoding="utf-8")
    assert "from friday.human.executor_core import " \
        "validate_capability_steps" in legacy
    assert legacy.count("validate_capability_steps(") >= 2
    human = (ROOT / "friday/human/executor.py").read_text(encoding="utf-8")
    assert "executor_core import validate_plan" in human


@pytest.mark.parametrize("rel,needle", [
    ("friday/operator.py", "from friday.executor import "
     "GoalExecutor"),
    ("friday/brain/planner.py",
     "from friday.human.executor import ACTIONS")])
def test_feature_importers_unchanged(rel, needle):
    assert needle in (ROOT / rel).read_text(encoding="utf-8")


@pytest.mark.parametrize("rel", [
    "friday/memory/controller.py", "friday/brain/scheduler.py",
    "friday/api/routes/panel.py", "friday/brain/planner.py"])
def test_surrounding_subsystems_still_importable(rel):
    assert (ROOT / rel).exists()
    import importlib
    mod = rel[:-3].replace("/", ".")
    assert importlib.import_module(mod) is not None
