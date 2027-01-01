"""Audit-fixes51 cognition holdouts: residual explicit-failure,
duplicate-evidence, aliasing, corrupt-numeric and truncation cases."""
import math

import pytest

SECRET = "sk-" + "A" * 40


# --- explicit failure beside success (boolean failure keys / variants) ---

def test_explicit_failure_boolean_keys_all_helpers():
    from friday.cognition.reflection import _explicit_failure as f1
    from friday.cognition.reflection_layers import _explicit_failure as f2
    from friday.competence.model import _explicit_failure as f3
    from friday.learning.engine import _explicit_failure as f4
    from friday.learning.skill_pipeline import SkillEvolutionPipeline
    for fn in (f1, f2, f3, f4, SkillEvolutionPipeline._explicit_failure):
        for key in ("failed", "failure", "blocked", "partial",
                    "truncated", "timed_out", "timeout", "cancelled",
                    "denied", "incomplete"):
            assert fn({"verified": True, "ok": True, key: True}), (fn, key)
        assert fn({"verified": True, "status": "timed-out"})
        assert fn({"verified": True, "state": "failed"})
        assert not fn({"verified": True, "failed": False,
                       "truncated": False, "status": "completed"})


def test_mechanisms_result_and_heartbeat_explicit_failure():
    from friday.mechanisms import Heartbeat, ObserveCache
    assert not ObserveCache._result_ok({"ok": True, "failed": True})
    assert not ObserveCache._result_ok({"ok": True, "status": "timed_out"})
    assert not ObserveCache._result_ok({"ok": True, "truncated": "true"})
    assert not ObserveCache._result_ok({"ok": True, "blocked": True})
    # prod23-c: bare ok beside only an absence flag is
    # not success; evidence is required.
    assert not ObserveCache._result_ok(
        {"ok": True, "failed": False})
    assert ObserveCache._result_ok(
        {"ok": True, "failed": False,
         "detail": "saved notes.md and read it back"})
    beat = Heartbeat(lambda: {"ok": True, "failed": True}).beat()
    assert beat["status"] == "error"
    beat = Heartbeat(lambda: {"ok": True, "truncated": True}).beat()
    assert beat["status"] == "error"


def test_state_active_with_failed_flag_not_focused():
    from friday.cognition.state import CognitiveStateManager
    mgr = CognitiveStateManager()

    class Ev:
        payload = {"state": "active", "goal_id": "g1", "failed": True}
    mgr._on_goal_state_changed(Ev())
    assert mgr.snapshot().focus is None


# --- duplicate evidence / overlong aliasing in generalization ---

def test_merge_same_overlong_signature_counted_once():
    from friday.learning.generalization import Generalizer
    from friday.learning.models import DiscoveredPattern, Principle
    g = Generalizer()
    principle = Principle(id="p", statement="s", applicability=("cap",),
                          source_signatures=("a" * 600,), support=3,
                          confidence=0.75)
    other = DiscoveredPattern(signature="b" * 600, capability="cap",
                              environment="e", support=3,
                              mean_prediction_error=0.1)
    merged = g.merge(principle, other)
    assert merged.support == 6
    again = g.merge(merged, other)
    # Frozen merge semantics accumulate recurring support, but the
    # same provenance signature is recorded exactly once.
    assert again.source_signatures == merged.source_signatures
    # Distinct overlong signatures sharing a prefix must not alias
    # into one provenance entry.
    other2 = DiscoveredPattern(signature="b" * 599 + "c", capability="cap",
                               environment="e", support=3,
                               mean_prediction_error=0.1)
    widened = g.merge(merged, other2)
    assert len(widened.source_signatures) == \
        len(merged.source_signatures) + 1


def test_generalize_secret_capability_not_leaked():
    from friday.learning.generalization import Generalizer
    from friday.learning.models import DiscoveredPattern
    pattern = DiscoveredPattern(signature="sig", capability="cap",
                                environment="e", support=3,
                                mean_prediction_error=0.1)
    object.__setattr__(pattern, "capability", SECRET)
    principle = Generalizer().generalize(pattern)
    assert SECRET not in principle.statement
    assert len(principle.applicability) == 2
    assert principle.applicability[1] == \
        principle.applicability[0] + "::*"
    assert principle.applicability[0].startswith("id-sha256:")


# --- corrupt numerics fail closed ---


def test_belief_corrupt_decay_and_reinforce():
    from friday.world.belief import Belief
    belief = Belief("cond", 0.5, "s")
    assert belief.decay(rate=math.nan).confidence == 0.0
    assert belief.decay(rate=-1.0).confidence == 0.0
    assert belief.decay(rate=10 ** 400).confidence == 0.0
    assert belief.decay(rate=0.0).confidence == 0.5
    # Out-of-range corroboration is corrupt, not perfect/zeroing proof.
    assert belief.reinforce(5.0, evidence_id="e1").confidence == 0.5
    assert belief.contradict(5.0, evidence_id="e2").confidence == 0.5
    assert belief.reinforce(-0.5, evidence_id="e3").confidence == 0.5


def test_validator_mutated_principle_corrupt_fields():
    from friday.learning.models import Principle, ValidationStatus
    from friday.learning.validation import LearningValidator
    validator = LearningValidator()
    principle = Principle(id="p", statement="s", applicability=("cap",),
                          source_signatures=("sig",), support=3,
                          confidence=0.75)
    object.__setattr__(principle, "support", 10 ** 400)
    result = validator.validate(principle, baseline=0.1, observed=0.9,
                                verified=True)
    assert result.status is ValidationStatus.REJECTED
    object.__setattr__(principle, "support", 3)
    object.__setattr__(principle, "confidence", 5.0)
    result = validator.validate(principle, baseline=0.1, observed=0.9,
                                verified=True)
    assert result.status is ValidationStatus.REJECTED


# --- mechanisms: duplicate frontmatter, ledger honesty/aliasing ---


def test_ledger_corrupt_tail_refuses_append(tmp_path):
    from friday.mechanisms import TaskLedger
    path = tmp_path / "ledger.jsonl"
    ledger = TaskLedger(path)
    ledger.record("t", "ok")
    path.write_text(path.read_text(encoding="utf-8") + "corrupt\n", encoding="utf-8")
    with pytest.raises(ValueError):
        ledger.record("t2", "ok")


def test_ledger_overlong_task_ids_do_not_alias(tmp_path):
    from friday.mechanisms import TaskLedger
    ledger = TaskLedger(tmp_path / "ledger.jsonl")
    first = ledger.record("x" * 300 + "A", "ok", "d" * 900)
    second = ledger.record("x" * 300 + "B", "ok")
    assert first["task"] != second["task"]
    assert len(first["task"]) <= 200
    assert "truncated" in first["detail"]
    assert ledger.verify() is True


# --- self-awareness duplicate providers / wiring key aliasing ---

def test_registry_duplicate_providers_counted_once():
    from friday.self_awareness import capability_registry
    row = {"id": "prov", "chat_available": True,
           "key": {"saved": True, "state": "ready"}}
    reg = capability_registry(router_providers=[row, dict(row)])
    assert reg["model_providers_ready"] == ["prov"]


def test_registry_wiring_overlong_keys_do_not_alias():
    from friday.self_awareness import capability_registry
    reg = capability_registry(wiring={"k" * 80 + "A": True,
                                      "k" * 80 + "B": False})
    assert len(reg["wiring"]) == 2
