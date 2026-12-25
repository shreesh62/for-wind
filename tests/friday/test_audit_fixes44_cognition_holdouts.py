"""audit-fixes44 cognition holdouts: residual defect classes.

General mechanisms only: overlong-id aliasing, duplicate delivery with
overlong ids, fabricated perfect/verified records, duplicate-evidence
support inflation, secret leakage in repr, truncation-as-complete.
"""
from types import SimpleNamespace

import pytest

SECRET = "sk-" + "a1b2c3d4e5f6"
LONG = "x" * 600


class FakeKernel:
    def __init__(self):
        self.events = []
        self.subs = []

    def subscribe(self, topic, handler):
        self.subs.append((topic, handler))

    def health(self):
        return {"tick": 1}

    def publish_event(self, event):
        self.events.append(event)


# --- overlong ids must not truncate into aliases ---------------------------

def test_belief_overlong_id_and_evidence_not_aliased():
    from friday.world.belief import Belief
    a = Belief("d", 0.5, "s", id=LONG + "A",
               supporting_evidence=[LONG + "A"])
    b = Belief("d", 0.5, "s", id=LONG + "B",
               supporting_evidence=[LONG + "B"])
    assert a.id != b.id
    # Overlong ids are hashed, not truncated into aliases.
    assert a.id.startswith("id-sha256:") and len(a.id) == 42
    assert b.id.startswith("id-sha256:") and len(b.id) == 42
    assert a.supporting_evidence != b.supporting_evidence


def test_decision_point_overlong_id_and_option_not_aliased():
    from friday.deliberation.decision_point import DecisionPoint
    with pytest.raises(ValueError):
        DecisionPoint(decision_id=LONG + "A", options=("a",))
    with pytest.raises(ValueError):
        DecisionPoint(decision_id="d", options=(LONG + "A",))


def test_preference_supersede_and_explain_overlong_keys_rejected():
    from friday.deliberation.preference_resolver import PreferenceResolver

    class PM:
        def __init__(self):
            self.store = {}
            self.gets = []

        def get(self, key):
            self.gets.append(key)
            return self.store.get(key)

        def record_preference(self, key, value, **kw):
            self.store[key] = SimpleNamespace(value=value)

    pm = PM()
    resolver = PreferenceResolver()
    resolver._preference_memory = pm
    resolver.supersede_preference(LONG + "A", LONG + "B", "v")
    assert pm.store == {}
    assert resolver.explain(LONG + "A") == {}
    assert pm.gets == []


# --- duplicate delivery: overlong / missing dedupe -------------------------

def test_competence_overlong_event_id_duplicate_counted_once():
    from friday.competence.model import CompetenceModel
    model = CompetenceModel()
    event = SimpleNamespace(
        id="e" * 600,
        payload={"capability": "cap", "environment": "env",
                 "satisfied": True})
    model._on_verification(event)
    model._on_verification(event)
    assert model.graph()[("cap", "env")].record.attempts == 1


def test_learning_overlong_event_id_duplicate_counted_once():
    from friday.learning.engine import LearningEngine
    engine = LearningEngine(min_repetitions=2)
    event = SimpleNamespace(id="e" * 600, payload={
        "goal_id": "g", "prediction_error": 0.0, "capability": "cap",
        "environment": "env", "outcome_signature": "sig",
        "verified": True, "competence_delta": 0.2})
    engine._on_reflection_completed(event)
    engine._on_reflection_completed(event)
    # One delivery only: below the repetition threshold, no principle.
    assert engine._principles == {}


def test_reflection_layers_overlong_event_id_duplicate_counted_once():
    from friday.cognition.reflection_layers import SkillReflector
    reflector = SkillReflector(min_samples=5)
    event = SimpleNamespace(id="e" * 600, payload={
        "capability": "cap", "prediction_error": 0.0, "verified": True})
    reflector._on_reflection(event)
    reflector._on_reflection(event)
    assert reflector.summaries()["cap"]["sample_count"] == 1


def test_reflection_engine_duplicate_verification_emitted_once():
    from friday.cognition.reflection import ReflectionEngine
    kernel = FakeKernel()
    engine = ReflectionEngine()
    engine._kernel = kernel
    event = SimpleNamespace(id="ev-1", payload={
        "goal_id": "g", "observed_beliefs": ["x"],
        "prediction": {"expected_beliefs": ["x"], "confidence": 0.9,
                       "reversible": True},
        "satisfied": True, "capability": "cap"})
    engine._on_verification(event)
    engine._on_verification(event)
    assert len(kernel.events) == 2  # candidate + completed, once


def test_preference_duplicate_decision_event_resolved_once():
    from friday.deliberation.preference_resolver import PreferenceResolver
    kernel = FakeKernel()
    resolver = PreferenceResolver()
    resolver._kernel = kernel
    event = SimpleNamespace(id="ev-1", payload={
        "decision_id": "d", "options": ("a", "b"), "risk": 0.0,
        "reversible": True})
    resolver._on_decision_required(event)
    resolver._on_decision_required(event)
    resolved = [e for e in kernel.events
                if e.event_type == "decision.resolved"]
    assert len(resolved) == 1


def test_skill_pipeline_duplicate_events_and_rejection_stage():
    from friday.learning.skill_pipeline import SkillEvolutionPipeline
    kernel = FakeKernel()
    pipe = SkillEvolutionPipeline()
    pipe._kernel = kernel
    validated = SimpleNamespace(id="v1", payload={
        "capability": "cap", "improvement": 0.5})
    skill = SimpleNamespace(id="s1", payload={
        "capability": "cap", "candidate": True, "mean_error": 0.1,
        "verified_rate": 0.9, "sample_count": 5})
    pipe._on_validated(validated)
    pipe._on_skill(skill)
    assert len(kernel.events) == 1
    pipe._on_rejected(SimpleNamespace(
        id="r1", payload={"capability": "cap"}))
    record = pipe.skill("cap")
    # A rejected skill must not still read as registry-stage/emitted.
    assert record["stage"] == "observation"
    assert record["emitted"] is False
    assert record["candidate_flag"] is False


# --- fabricated perfect / verified records ---------------------------------

def test_principle_confidence_capped_by_support():
    from friday.learning.models import Principle
    assert Principle("p", "s", ("a",), ("sig",), 0, 1.0).confidence == 0.0
    assert Principle("p", "s", ("a",), ("sig",), 1, 1.0).confidence == 0.0


def test_discovered_pattern_single_support_not_perfect():
    from friday.learning.models import DiscoveredPattern
    assert DiscoveredPattern("sig", "cap", "env", 1, 0.0) \
        .mean_prediction_error == 1.0
    assert DiscoveredPattern("sig", "cap", "env", 0, 0.0) \
        .mean_prediction_error == 1.0


def test_validation_result_anonymous_validated_rejected():
    from friday.learning.models import ValidationResult, ValidationStatus
    result = ValidationResult(ValidationStatus.VALIDATED, "", 0.5, "r")
    assert result.status is ValidationStatus.REJECTED
    result = ValidationResult(ValidationStatus.VALIDATED, "   ", 0.5, "r")
    assert result.status is ValidationStatus.REJECTED


def test_provenance_verified_needs_support_without_contradiction():
    from friday.world.provenance import (
        BeliefProvenance, VerificationStatus)
    prov = BeliefProvenance(
        contradicting_observations=["o1"],
        verification_status=VerificationStatus.VERIFIED)
    assert prov.verification_status is VerificationStatus.CONTRADICTED
    prov = BeliefProvenance(verification_status=VerificationStatus.VERIFIED)
    assert prov.verification_status is VerificationStatus.UNVERIFIED


def test_domain_score_corrupt_score_not_measured():
    from friday.benchmarks.capability.ratchet import DomainScore
    assert DomainScore("browser", float("nan"), True).measured is False
    assert DomainScore("browser", 2.0, True).measured is False
    assert DomainScore("browser", "1", True).measured is False


def test_benchmark_result_ok_without_evidence_not_a_pass():
    from friday.benchmarks.agent_desktop import BenchmarkResult
    assert BenchmarkResult("t", True, "").to_dict()["ok"] is False
    assert BenchmarkResult("t", True, "   ").to_dict()["ok"] is False
    assert BenchmarkResult("", True, "evidence").to_dict()["ok"] is False


def test_agent_desktop_anonymous_and_unknown_disturbance_not_passes():
    from friday.benchmarks.agent_desktop import DesktopTask, run_benchmark
    outcome = {"ok": True, "evidence": "e", "steps": 1,
               "foreground_disturbed": False}
    result = run_benchmark(
        [DesktopTask("", "g"), DesktopTask("", "g")],
        lambda task: dict(outcome))
    assert result["passed"] == 0 and result["score"] == 0.0


# --- duplicate evidence / support inflation --------------------------------

def test_generalizer_merge_same_signature_not_double_counted():
    from friday.learning.generalization import Generalizer
    from friday.learning.models import DiscoveredPattern
    generalizer = Generalizer()
    pattern = DiscoveredPattern("sig", "cap", "env", 3, 0.0)
    principle = generalizer.generalize(pattern)
    merged = generalizer.merge(principle, pattern)
    # Frozen merge semantics (m9/fixes51): recurring support
    # accumulates, provenance signature recorded exactly once.
    assert merged.support == principle.support + pattern.support
    assert merged.source_signatures == principle.source_signatures
    assert principle.confidence == 0.75
    assert merged.confidence == 0.8571428571428572


def test_score_domain_anonymous_duplicate_benchmark_counted_once():
    from friday.benchmarks.capability.domains import CapabilityBenchmark
    from friday.benchmarks.capability.scoring import score_domain
    anon = CapabilityBenchmark("", "d", "g", ("NAVIGATION",))
    fail = CapabilityBenchmark("f", "d", "g", ("NAVIGATION",))
    assert score_domain(((anon, True), (anon, True), (anon, True),
                         (fail, False))) == 0.5


def test_belief_corrupt_reinforcement_does_not_refresh_timestamp():
    from friday.world.belief import Belief
    belief = Belief("x", 0.5, "s", observed_at=1000.0, last_updated=1000.0)
    reinforced = belief.reinforce(float("nan"), evidence_id="e1")
    assert reinforced.observed_at == 1000.0
    assert reinforced.confidence == 0.5
    contradicted = belief.contradict(0.0, evidence_id="e2")
    assert contradicted.last_updated == 1000.0
    assert contradicted.confidence == 0.5


# --- secret leakage in repr -------------------------------------------------

def test_belief_secret_not_in_repr():
    from friday.world.belief import Belief
    belief = Belief(SECRET, 0.5, SECRET, id=SECRET,
                    supporting_evidence=[SECRET])
    assert SECRET not in repr(belief)


def test_reflection_record_secret_not_in_repr():
    from friday.cognition.reflection import (
        FiveQuestions, ReflectionRecord, ReflectionScale)
    record = ReflectionRecord(
        SECRET, ReflectionScale.MICRO, SECRET, "env", (SECRET,), (),
        0.5, 0.0,
        FiveQuestions(True, True, False, (SECRET,), False), True,
        id=SECRET)
    assert SECRET not in repr(record)


def test_cognitive_state_secret_focus_not_in_dict_or_repr():
    from friday.cognition.state import CognitiveState
    state = CognitiveState(focus=SECRET, active_goal=SECRET)
    assert SECRET not in repr(state)
    assert SECRET not in str(state.to_dict())


def test_provenance_secret_observation_id_not_in_repr():
    from friday.world.provenance import BeliefProvenance
    prov = BeliefProvenance(supporting_observations=[SECRET],
                            derivation_chain=[SECRET])
    assert SECRET not in repr(prov)
