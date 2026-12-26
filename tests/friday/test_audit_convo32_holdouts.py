"""Audit convo32 holdouts: strict-bool / overflow / fabricated-success
residuals in conversation+planner+kernel+events+capabilities+abilities.
Fakes only; no network/browser/PC."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

HUGE = 10 ** 400
SECRET = "sk-1234567890abcdefghij"


# --- planner/_constraints -------------------------------------------------
def test_has_word_bare_string_is_one_word_not_characters():
    from friday.planner._constraints import has_word
    assert has_word("please email me", "email") is True
    assert has_word("a b c e", "email") is False
    assert has_word("send it", ["send", 42, None]) is True
    assert has_word("send it", 42) is False


def test_as_finite_float_huge_int_is_none_not_overflow():
    from friday.planner._constraints import as_finite_float
    assert as_finite_float(HUGE) is None
    assert as_finite_float(-HUGE) is None
    assert as_finite_float("1e999") is None
    assert as_finite_float(2) == 2.0


def test_as_text_and_bounded_goal_reject_bad_limits():
    from friday.planner._constraints import as_text, bounded_goal
    assert as_text("abcdef", -1) == ""
    assert as_text("abcdef", True) == ""
    assert bounded_goal("abcdef", -2) == ""
    assert bounded_goal("abcdef", "x") == ""


# --- confidence overflow ----------------------------------------------------


def test_scheduler_and_execution_huge_int_timeout_no_overflow():
    from friday.kernel.scheduler import CognitiveScheduler
    sched = CognitiveScheduler(lambda: False, min_interval=HUGE,
                               max_interval=HUGE)
    assert sched._min_interval <= 60.0
    with pytest.raises(ValueError):
        sched.stop(timeout=HUGE)
    from friday.kernel.execution import GoalExecutionRuntime
    rt = GoalExecutionRuntime(lambda goal: None)
    rt._kernel = SimpleNamespace(is_goal_suspended=lambda gid: False)
    assert rt._await_resume("g1", timeout=HUGE) is False


# --- events -----------------------------------------------------------------
def _event_dict(**over):
    data = {"id": "e1", "logical_time": 1, "wall_time": 1.0,
            "event_type": "goal.created", "source": "test",
            "payload": {}, "correlation_id": "c1", "parent_id": None,
            "signature": ""}
    data.update(over)
    return data


def test_event_from_dict_corrupt_fields_raise_valueerror():
    from friday.events.event import Event
    for over in ({"payload": []}, {"payload": ""}, {"payload": 0},
                 {"wall_time": HUGE}, {"logical_time": -1},
                 {"logical_time": HUGE}, {"correlation_id": 42},
                 {"parent_id": 42}, {"id": "x" * 5000}):
        with pytest.raises((ValueError, TypeError)):
            Event.from_dict(_event_dict(**over))


def test_make_event_corrupt_fields_raise():
    from friday.events.event import make_event
    for kwargs in ({"logical_time": -1}, {"logical_time": HUGE},
                   {"wall_time": HUGE}, {"correlation_id": 42},
                   {"parent_id": 42}, {"event_type": "x" * 5000},
                   # Canonical payload bound: ints past 127 bits
                   # are refused at construction, never reach a
                   # handler (m17/m20/m22 property scope).
                   {"payload": {"junk": 2 ** 127}},
                   {"payload": {"junk": HUGE}}):
        base = {"event_type": "goal.created", "source": "t",
                "logical_time": 1}
        base.update(kwargs)
        with pytest.raises((ValueError, TypeError)):
            make_event(**base)


def test_checkpoint_logical_time_strict(tmp_path):
    from friday.events.store import EventStore
    store = EventStore(str(tmp_path / "events.jsonl"))
    for bad in ("5", 1.9, -1, True, HUGE):
        with pytest.raises((ValueError, TypeError)):
            store.checkpoint({"a": 1}, bad)
    path = tmp_path / "cp.json"
    path.write_text(json.dumps({"logical_time": "5", "state": {}}), encoding="utf-8")
    with pytest.raises((ValueError, TypeError)):
        store.load_checkpoint(str(path))
    path.write_text(json.dumps({"logical_time": -3, "state": {}}), encoding="utf-8")
    with pytest.raises((ValueError, TypeError)):
        store.load_checkpoint(str(path))


def test_checkpoint_oversize_state_refused_before_write(tmp_path):
    from friday.events.store import EventStore
    store = EventStore(str(tmp_path / "events.jsonl"))
    with pytest.raises(ValueError):
        store.checkpoint({"blob": "x" * (17 * 1024 * 1024)}, 1)


# --- Parsed / pending -------------------------------------------------------
def test_parsed_sanitises_corrupt_fields():
    from friday.conversation.parser import Parsed
    p = Parsed(intent=42, slots="goal", confidence=float("nan"),
               needs="goal", ambiguous=None, raw=42,
               consequential="false")
    assert p.intent == "" and p.slots == {} and p.confidence == 0.0
    assert p.needs == [] and p.ambiguous == "" and p.raw == ""
    assert p.consequential is False
    p2 = Parsed(intent="answer", confidence=HUGE, consequential=1)
    assert p2.confidence == 0.0 and p2.consequential is False


def _engine(operator=None, tmp_path=None):
    from friday.conversation.engine import ConversationEngine
    from friday.profile import Profile, ProfileGate
    profile = Profile(user_name="Test", autonomy_preset="limitless",
                      language="hinglish")
    panel = SimpleNamespace(
        profile=profile, gate=ProfileGate(profile), operator=operator,
        kill=SimpleNamespace(tripped=False), paused=False,
        profile_dir=tmp_path, surface_status="attached",
        memory=SimpleNamespace(add_event=lambda *a, **k: None))
    return ConversationEngine(panel)


def test_load_pending_skips_corrupt_and_keeps_good(tmp_path):
    now = time.time()
    data = {
        "bad-nan": {"kind": "clarify", "question": "q", "created": float("nan"),
                    "intent": "answer", "slots": {}, "needs": [],
                    "ambiguous": "", "raw": ""},
        "bad-future": {"kind": "clarify", "question": "q",
                       "created": now + 10 ** 9, "intent": "answer",
                       "slots": {}, "needs": [], "ambiguous": "", "raw": ""},
        "bad-shape": "not-a-dict",
        "good": {"kind": "clarify", "question": "q?", "created": now,
                 "intent": "answer", "slots": {}, "needs": ["goal"],
                 "ambiguous": "which?", "raw": "hi"},
    }
    (tmp_path / "pending-conversation.json").write_text(json.dumps(data), encoding="utf-8")
    engine = _engine(tmp_path=tmp_path)
    assert "good" in engine._pending
    assert "bad-nan" not in engine._pending
    assert "bad-future" not in engine._pending
    assert "bad-shape" not in engine._pending


# --- DM strict ok -----------------------------------------------------------
class _DMOperator:
    def __init__(self, draft_ok=True, send_ok=True, clear_ok=True):
        self.runs = []
        self._ok = {"draft": draft_ok, "send": send_ok, "clear": clear_ok}

    def run(self, goal, toggle, steps, *, preapproved=False):
        self.runs.append(goal)
        kind = goal.rsplit(":", 1)[-1]
        return SimpleNamespace(ok=self._ok.get(kind, True), detail="")


def _dm_engine(op):
    engine = _engine(operator=op)
    out = engine.handle("message jasleen on instagram saying hi")
    assert out["status"] == "confirm", out
    deadline = time.time() + 2
    while not op.runs and time.time() < deadline:
        time.sleep(0.01)
    return engine


def test_dm_draft_ok_false_string_never_sends():
    op = _DMOperator(draft_ok="false")
    engine = _dm_engine(op)
    out = engine.handle("yes")
    assert out["status"] == "failed", out
    assert all(not g.endswith(":send") for g in op.runs)


def test_dm_send_ok_false_string_is_unverified_not_done():
    op = _DMOperator(send_ok="false")
    engine = _dm_engine(op)
    out = engine.handle("yes")
    assert out["status"] == "unverified", out
    assert "Sent on" not in out["answer"]


def test_dm_cancel_clear_ok_false_string_not_claimed_cleared():
    op = _DMOperator(clear_ok=1)
    engine = _dm_engine(op)
    out = engine.handle("no")
    assert "Speculative draft cleared" not in out["answer"]


# --- bare exc redaction -----------------------------------------------------
def test_dispatch_error_redacts_secret_and_names_type():
    from friday.conversation.parser import Parsed
    engine = _engine()
    engine._do_boom = lambda parsed, **kw: (_ for _ in ()).throw(
        RuntimeError(f"failed api_key={SECRET}"))
    out = engine._dispatch(Parsed(intent="boom"), session="s",
                           source="chat", original="x")
    assert SECRET not in out["answer"]
    assert "RuntimeError" in out["answer"]
    assert out["status"] == "error"


def test_memory_record_error_redacts_secret():
    engine = _engine()

    def boom(*a, **k):
        raise RuntimeError("db failed password: hunter2secretvalue")
    engine.panel.memory.add_event = boom
    out = engine._remember("s", "hi", {"answer": "ok", "intent": "answer",
                                       "status": "done"})
    assert "hunter2secretvalue" not in str(out.get("memory_record_error"))
    assert "hunter2secretvalue" not in engine.last_error


def test_requirements_discover_error_redacts_secret(monkeypatch):
    from friday.planner.requirements import RequirementsDiscovery
    import friday.bounded_async as bounded

    def boom(*a, **k):
        raise RuntimeError(f"router api_key={SECRET}")
    monkeypatch.setattr(bounded, "run_async_bounded", boom)
    disc = RequirementsDiscovery(model_router=object())
    disc.discover("research laptops")
    assert SECRET not in disc.last_discover_error
    assert "RuntimeError" in disc.last_discover_error


# --- planner dataclasses ----------------------------------------------------
def test_operator_step_and_plan_strict():
    from friday.planner.operator_planner import OperatorPlan, OperatorStep
    from friday.planner.decomposer import TaskStatus
    from friday.tools.registry import ToolCapability
    step = OperatorStep(capability=ToolCapability.SEARCH_WEB,
                        tool_name="t", target="x", description="d",
                        can_skip="false", status="done", order=-5)
    assert step.can_skip is False
    assert step.status is TaskStatus.PENDING
    assert step.order == 0
    plan = OperatorPlan(goal_text="g", steps="abc", skipped_steps=-3)
    assert plan.steps == [] and plan.skipped_steps == 0
    assert plan.is_complete is False


def test_decomposed_and_requirement_set_strict():
    from friday.planner.llm_decomposer import (
        DecomposedStep, DecompositionResult)
    from friday.planner.requirements import Requirement, RequirementSet
    step = DecomposedStep(capability="search_web", target="x",
                          description="d", depends_on_previous="false")
    assert step.depends_on_previous is True  # only exact False disables
    result = DecompositionResult(goal="g", steps="abc", from_llm="false")
    assert result.steps == [] and result.from_llm is False
    req = Requirement("do x", evidence="y" * 5000)
    assert len(req.evidence) <= 1000
    rset = RequirementSet(goal="g", requirements="abc", from_llm=1)
    assert rset.requirements == [] and rset.from_llm is False
    assert rset.all_satisfied is False


def test_repair_evidence_has_false_string_not_proven():
    from friday.planner.repair import RepairDiagnoser

    class FakeEvidence:
        def has(self, kind):
            return "false"
    diag = RepairDiagnoser().diagnose(
        "save the report to a file", FakeEvidence())
    # Corrupt ("false") evidence is unknown, not proven-absent:
    # dispatching a repair could duplicate finished work.
    assert diag.repairable is False
    assert diag.actions == []


def test_operator_verify_verdict_false_string_not_satisfied(monkeypatch):
    import friday.verification.evidence_law as law
    from friday.operator import Operator
    from friday.planner.requirements import Requirement, RequirementSet

    class FakeVerifier:
        def verify_one(self, description, evidence):
            return SimpleNamespace(
                kind=law.RequirementKind.PRODUCE, satisfied="false",
                evidence_detail="claimed", reason="not really")
    monkeypatch.setattr(law, "EvidenceVerifier", FakeVerifier)
    op = Operator.__new__(Operator)
    published = {}
    op._verdict_publisher = SimpleNamespace(
        publish_verdict=lambda **kw: published.update(kw))
    req = Requirement("produce a report")
    rset = RequirementSet(goal="g", requirements=[req])
    op._verify_requirements(rset, SimpleNamespace(evidence=None,
                                                 blocked="false"))
    assert req.satisfied is False
    assert published["satisfied"] is False
    assert published["blocked"] is True  # unknown blocked stays blocked-side


def test_operator_outcome_strict():
    from friday.operator import OperatorOutcome
    out = OperatorOutcome(goal="g", completed="false", summary="s",
                          created_files="report.txt", trace="done")
    assert out.completed is False
    assert out.created_files == [] and out.trace == []


# --- result dataclasses -----------------------------------------------------
def test_result_dataclasses_strict_bool():
    from friday.bridge import BridgeResult
    from friday.router.classifier import ComplexityLevel, RequestMode
    from friday.capabilities.desktop_agent import DesktopAgentResult
    from friday.capabilities.web_agent import WebAgentResult
    from friday.kernel.execution import GoalExecutionRecord
    bridge = BridgeResult(response=42, mode=RequestMode.JARVIS,
                          complexity=ComplexityLevel.SIMPLE_ACTION,
                          handled="false", metadata="x")
    assert bridge.handled is False and bridge.response == ""
    assert bridge.metadata == {}
    assert DesktopAgentResult(goal="g", achieved="false").achieved is False
    assert WebAgentResult(goal="g", achieved=1).achieved is False
    rec = GoalExecutionRecord(goal_id="g", goal_text="t", completed="false")
    assert rec.completed is False


def test_reactive_attach_failure_string_refused():
    from friday.kernel.reactive_loop import attach_reactive_loop

    class Fake:
        def __init__(self, result=True):
            self._result = result

        def attach(self, kernel):
            return self._result
    kernel = SimpleNamespace()
    with pytest.raises(RuntimeError):
        attach_reactive_loop(
            kernel, recovery_engine=Fake(), competence_model=Fake(),
            reflection_engine=Fake(), learning_engine=Fake(),
            failure_memory=Fake(result="false"), enable_logging=False)
