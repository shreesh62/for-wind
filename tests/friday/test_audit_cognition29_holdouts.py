"""Audit cognition29 holdouts: strict bool, finite, bounds, fail-closed.

Fakes only; no network, no PC, no real keys. Secret-looking strings below
are synthetic test markers, not credentials.
"""
from types import SimpleNamespace

import pytest

NAN = float("nan")
INF = float("inf")
SECRET = "sk-" + "x" * 24


class FakeKernel:
    def __init__(self, tick=10):
        self.tick = tick
        self.subs = {}
        self.events = []

    def subscribe(self, topic, handler):
        self.subs.setdefault(topic, []).append(handler)

    def publish_event(self, event):
        self.events.append(event)

    def health(self):
        return {"tick": self.tick}

    def query_world(self):
        return {"logical_time": self.tick}

    def fire(self, topic, payload):
        for handler in self.subs.get(topic, []):
            handler(SimpleNamespace(payload=payload, wall_time=1000.0))


# --- cognition/state -------------------------------------------------------

def test_state_strict_bool_and_invalid_numbers():
    from friday.cognition.state import CognitiveState, CognitiveStateManager

    mgr = CognitiveStateManager()
    mgr.set_interruptible("false")
    assert mgr.snapshot().interruptible is False
    mgr.set_interruptible(1)
    assert mgr.snapshot().interruptible is False
    mgr.consume_budget(-5.0)  # negative consume must not refill
    assert mgr.snapshot().reasoning_budget == 1.0
    mgr.consume_budget(0.4)
    mgr.consume_budget(NAN)
    assert mgr.snapshot().reasoning_budget == pytest.approx(0.6)
    mgr.set_load(0.5)
    mgr.adjust_load("bogus")
    assert mgr.snapshot().cognitive_load == 0.5
    state = CognitiveState(
        mode="bogus", attention=NAN, interruptible="false",
        background_active="false", reasoning_budget=INF)
    data = state.to_dict()
    assert data["mode"] == "idle"
    assert data["attention"] == 0.0
    assert data["interruptible"] is False
    assert data["background_active"] is False
    assert data["reasoning_budget"] == 0.0
    assert mgr.should_interrupt(NAN) is False


def test_state_bogus_mode_keeps_current_and_redacts_error():
    from friday.cognition.state import CognitiveMode, CognitiveStateManager

    mgr = CognitiveStateManager()
    mgr.enter_mode(CognitiveMode.EXECUTION)
    mgr.enter_mode("bogus")
    assert mgr.snapshot().mode is CognitiveMode.EXECUTION
    assert SECRET not in mgr.last_error


# --- competence ------------------------------------------------------------

def test_competence_strict_success_and_unknown_risk():
    from friday.competence.model import CompetenceModel

    model = CompetenceModel()
    node = model.record_outcome(("cap", "env"), success="false", tick=1)
    assert node.record.successes == 0
    model.record_outcome(("cap", "env"), success=1, tick=2)
    assert model.graph()[("cap", "env")].record.successes == 0
    # Mutating a returned node must not fabricate competence.
    node.record.successes = 999
    node.record.attempts = 999
    assert model.confidence(("cap", "env")) == 0.25
    for _ in range(50):
        model.record_outcome(("cap", "env"), success=True, tick=3)
    assert model.is_permitted(("cap", "env"), "unknown-risk") is False
    assert model.is_permitted(("cap", "env"), None) is False


def test_competence_event_string_false_and_secret_error():
    from friday.competence.model import CompetenceModel

    kernel = FakeKernel()
    model = CompetenceModel()
    model.attach(kernel)
    kernel.fire("verification.completed", {
        "capability": "cap", "environment": "env", "satisfied": "false"})
    assert model.graph()[("cap", "env")].record.successes == 0
    kernel.fire("verification.completed", {
        "capability": ["unhashable"], "satisfied": True})
    assert SECRET not in model.last_error
    assert model.effective_confidence(("cap", "env"), NAN) == 0.5


# --- cognition/reflection --------------------------------------------------

def test_reflection_record_strict_verified_and_bounds():
    from friday.cognition.reflection import (
        FiveQuestions, ReflectionRecord, ReflectionScale)

    record = ReflectionRecord(
        goal_id="g", scale=ReflectionScale.TASK, capability="c",
        environment="e", predicted_beliefs="one belief",
        observed_beliefs=["x"] * 5000, predicted_confidence=True,
        prediction_error=NAN,
        questions=FiveQuestions("false", 1, None, ["k"] * 500, "false"),
        verified="false", calibration_delta=True)
    assert record.verified is False
    assert record.predicted_beliefs == ("one belief",)
    assert len(record.observed_beliefs) == 512
    assert record.predicted_confidence == 0.0
    assert record.prediction_error == 1.0
    assert record.questions.reality_changed_as_expected is False
    assert len(record.questions.new_knowledge) == 32
    payload = record.to_candidate_payload()
    assert payload["verified"] is False
    assert payload["competence_delta"] == -0.05


def test_reflection_engine_string_false_not_verified():
    from friday.cognition.reflection import ConfidenceCalibrator, ReflectionEngine

    cal = ConfidenceCalibrator()
    cal.observe(0.9, "false")
    assert cal.calibration_error == pytest.approx(0.9)
    kernel = FakeKernel()
    engine = ReflectionEngine()
    engine.attach(kernel)
    kernel.fire("verification.completed", {
        "goal_id": "g", "observed_beliefs": ["done"],
        "capability": "cap", "environment": "env", "satisfied": "false",
        "prediction": {"expected_beliefs": ["done"], "confidence": 0.9,
                       "reversible": "false"}})
    candidates = [e for e in kernel.events
                  if e.event_type == "memory.candidate"]
    assert len(candidates) == 1
    assert candidates[0].payload["verified"] is False
    completed = [e for e in kernel.events
                 if e.event_type == "reflection.completed"]
    assert len(completed) == 1
    assert completed[0].payload["verified"] is False


def test_reflection_layers_absent_verified_is_not_fabricated():
    from friday.cognition.reflection_layers import SkillReflector

    kernel = FakeKernel()
    skill = SkillReflector(window=10, min_samples=3)
    skill.attach(kernel)
    for _ in range(5):  # low error, but no verified flag at all
        kernel.fire("reflection.completed", {
            "capability": "cap", "prediction_error": 0.0})
    assert skill.summaries()["cap"]["verified_rate"] == 0.0
    assert [e for e in kernel.events
            if e.event_type == "reflection.skill"] == []
    for _ in range(5):
        kernel.fire("reflection.completed", {
            "capability": "cap2", "prediction_error": 0.0,
            "verified": "false"})
    assert skill.summaries()["cap2"]["verified_rate"] == 0.0


def test_reflection_layers_bounded_window_config():
    from friday.cognition.reflection_layers import LongTermReflector

    layer = LongTermReflector(window=10 ** 12, min_samples=NAN)
    assert layer._window == 10000
    assert layer._min_samples == 5


# --- deliberation ----------------------------------------------------------

def test_candidate_sanitises_numbers_and_protected_flag():
    from friday.deliberation.candidate import CandidateAction, PredictedOutcome
    from friday.deliberation.recovery_contract import RecoveryContract

    outcome = PredictedOutcome(
        expected_beliefs="done", confidence=True, reversible="false")
    assert outcome.expected_beliefs == ("done",)
    assert outcome.confidence == 0.0
    assert outcome.reversible is False
    cand = CandidateAction(
        description="d", capability="c", prediction=outcome, goal_id="g",
        expected_value=INF, cost=-100.0, risk=NAN,
        information_gain=INF, time_cost=-100.0, touches_protected="false",
        recovery_contract=RecoveryContract(undoable="false", rollback="  "))
    assert cand.expected_value == 0.0
    assert cand.cost == 1.0
    assert cand.risk == 1.0
    assert cand.information_gain == 0.0
    assert cand.time_cost == 1.0
    assert cand.touches_protected is False
    assert cand.has_undo_path is False


def test_decision_point_strict_reversible_and_nan_risk():
    from friday.deliberation.decision_point import DecisionPoint

    dp = DecisionPoint(decision_id="d", options="only", risk=NAN,
                       reversible="false")
    assert dp.options == ("only",)
    assert dp.risk == 1.0
    assert dp.reversible is False
    restored = DecisionPoint.from_dict(
        {"decision_id": "d", "options": ["a"], "risk": "bogus"})
    assert restored.reversible is False
    assert restored.risk == 1.0


def test_preference_resolver_nan_thresholds_ask():
    from friday.deliberation.decision_point import DecisionPoint
    from friday.deliberation.preference_resolver import PreferenceResolver

    resolver = PreferenceResolver(
        autonomous_threshold=-1.0, ask_threshold=NAN)
    dp = DecisionPoint(decision_id="d", options=("a", "b"), risk=0.0,
                       reversible=True)
    assert resolver._gate_decision(dp, 0.0) == "ask"
    result = resolver.resolve_sync(dp)
    assert result["autonomous"] is False
    assert result["needs_user_input"] is True
    assert result["confidence"] == 0.0


def test_preference_apply_rejects_secret_and_get_failure_no_overwrite():
    from friday.deliberation.preference_resolver import PreferenceResolver

    class Memory:
        def __init__(self):
            self.stored = []
            self.fail_get = False

        def get(self, key):
            if self.fail_get:
                raise RuntimeError(SECRET)
            return None

        def record_preference(self, **kwargs):
            self.stored.append(kwargs)

    memory = Memory()
    kernel = FakeKernel()
    resolver = PreferenceResolver()
    resolver.attach(kernel, preference_memory=memory)
    resolver.apply_preference("k", SECRET)
    assert memory.stored == []
    memory.fail_get = True
    resolver.apply_preference("k", "clean")
    assert memory.stored == []  # unknown existing state: do not overwrite
    assert SECRET not in resolver.last_error


def test_preference_candidate_value_must_be_an_option():
    from friday.deliberation.decision_point import DecisionPoint
    from friday.deliberation.preference_resolver import PreferenceResolver

    class Router:
        def route(self, *args, **kwargs):
            return [SimpleNamespace(metadata={
                "value": "not-an-option", "confidence": 1.0,
                "last_verified": 9999999999.0, "context_scope": ""})]

    resolver = PreferenceResolver()
    resolver.attach(FakeKernel(), retrieval_router=Router())
    dp = DecisionPoint(decision_id="d", options=("a", "b"), risk=0.0,
                       reversible=True)
    result = resolver.resolve_sync(dp)
    assert result["autonomous"] is False
    assert result["chosen_option"] == ""


# --- learning --------------------------------------------------------------

def test_learning_models_sanitise():
    from friday.learning.models import (
        DiscoveredPattern, Principle, ValidationResult, ValidationStatus,
        VerifiedExperience)

    exp = VerifiedExperience(
        goal_id="g", capability="c", environment="e",
        outcome_signature="s", prediction_error=NAN, verified="false",
        competence_delta=INF, logical_time=-3, wall_time=NAN)
    assert exp.verified is False
    assert exp.prediction_error == 1.0
    assert exp.competence_delta == 0.0
    assert exp.logical_time == 0
    pattern = DiscoveredPattern("s", "c", "e", support=-5,
                                mean_prediction_error=-1.0)
    assert pattern.support == 0
    assert pattern.mean_prediction_error == 1.0  # negative error != perfect
    principle = Principle("p", "stmt", ("c",), ("s",), support=3,
                          confidence=True)
    assert principle.confidence == 0.0
    result = ValidationResult(ValidationStatus.VALIDATED, "p", NAN, "ok")
    assert result.status is ValidationStatus.REJECTED
    assert result.improvement == 0.0


def test_pattern_discovery_single_success_and_bounds():
    from friday.learning.models import VerifiedExperience
    from friday.learning.patterns import PatternDiscovery

    def exp(sig="s"):
        return VerifiedExperience("g", "c", "e", sig, 0.1, True, 0.1, 1, 1.0)

    discovery = PatternDiscovery(min_repetitions=0)
    assert discovery.observe(exp()) is None  # never a single success
    pattern = discovery.observe(exp())
    assert pattern.support == 2
    bounded = PatternDiscovery(min_repetitions=2)
    for i in range(5000):
        bounded.observe(exp(sig=f"s{i}"))
    assert len(bounded._buckets) == 4096


def test_validator_nan_measurement_rejected():
    from friday.learning.models import Principle, ValidationStatus
    from friday.learning.validation import LearningValidator

    principle = Principle("p", "s", ("c",), ("x",), 3, 0.75)
    validator = LearningValidator(min_improvement=NAN, retire_floor=NAN)
    result = validator.validate(
        principle, baseline=0.5, observed=NAN, verified=True)
    assert result.status is ValidationStatus.REJECTED
    result = validator.validate(
        principle, baseline=0.5, observed=0.4, verified=True)
    assert result.status is ValidationStatus.REJECTED
    assert validator.should_unlearn(principle, NAN) is True


def test_learning_engine_string_verified_and_competence_bounds():
    from friday.learning.engine import LearningEngine

    kernel = FakeKernel()
    engine = LearningEngine()
    engine.attach(kernel)
    for _ in range(5):
        kernel.fire("reflection.completed", {
            "goal_id": "g", "prediction_error": 0.0, "capability": "cap",
            "environment": "env", "verified": "false",
            "competence_delta": 1.0})
    assert [e for e in kernel.events
            if e.event_type in ("learning.validated",
                                "memory.candidate")] == []
    for i in range(5000):
        engine._on_competence_updated(SimpleNamespace(payload={
            "capability": f"c{i}", "environment": "e", "confidence": NAN}))
    # NaN-confidence updates store no history at all.
    assert len(engine._competence_history) == 0
    assert engine.improvement(("c0", "e")) == 0.0


def test_skill_pipeline_requires_explicit_candidate_true():
    from friday.learning.skill_pipeline import SkillEvolutionPipeline

    kernel = FakeKernel()
    pipe = SkillEvolutionPipeline(max_skills=10 ** 12)
    assert pipe._max_skills == 10000
    pipe.attach(kernel)
    kernel.fire("learning.validated", {"capability": "cap"})
    kernel.fire("reflection.skill", {
        "capability": "cap", "candidate": "false",
        "mean_error": -1.0, "verified_rate": 5.0, "sample_count": -3})
    assert pipe.skill("cap")["candidate_flag"] is False
    assert [e for e in kernel.events
            if e.event_type == "skill.candidate"] == []


# --- temporal --------------------------------------------------------------


# --- world -----------------------------------------------------------------

def test_belief_sanitises_and_empty_evidence_not_verified():
    from friday.world.belief import Belief
    from friday.world.provenance import VerificationStatus

    belief = Belief(
        "x", NAN, "s", observed_at=NAN, expires_at=NAN,
        half_life_seconds=INF, ttl_seconds=NAN, high_impact="false",
        supporting_evidence="e1")
    assert belief.confidence == 0.0
    assert belief.high_impact is False
    assert belief.supporting_evidence == ["e1"]
    assert belief.expired is True
    assert belief.is_stale(1000.0) is True
    fresh = Belief("x", 0.5, "s")
    same = fresh.add_supporting_observation("")
    assert same.provenance.verification_status is VerificationStatus.UNVERIFIED
    once = fresh.reinforce(0.5, evidence_id="e1")
    twice = once.reinforce(0.5, evidence_id="e1")
    assert twice.confidence == once.confidence


def test_provenance_string_evidence_not_verified():
    from friday.world.provenance import (
        VerificationStatus, build_derivation_chain, derive_verification_status)

    assert derive_verification_status(
        "support", [], VerificationStatus.UNVERIFIED
    ) is VerificationStatus.UNVERIFIED
    chain = build_derivation_chain(
        [(["a", ["unhashable"]], "b"), ("chars", "c")], own_id="me")
    assert chain == ["a", "b", "c"]


