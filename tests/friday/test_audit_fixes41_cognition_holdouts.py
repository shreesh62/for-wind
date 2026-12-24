"""audit-fixes41 cognition holdouts: smallest residual defects.

Each test fails on base 8bdb54f: duplicate/truncated evidence must not
fabricate validation, perfect scores, freshness or clean state; secret
material must not ride in repr/to_dict; corrupt containers are unknown,
never empty-and-perfect.
"""
import time
from types import SimpleNamespace

SECRET = "sk-1234567890abcdefghij"


class FakeKernel:
    def __init__(self):
        self.events = []
        self.subs = []

    def subscribe(self, topic, handler):
        self.subs.append((topic, handler))

    def health(self):
        return {"tick": len(self.events)}

    def publish_event(self, event):
        self.events.append(event)


def test_generalizer_merge_identityless_pattern_not_counted():
    from friday.learning.generalization import Generalizer
    from friday.learning.models import DiscoveredPattern
    g = Generalizer()
    principle = g.generalize(DiscoveredPattern("sig-a", "cap", "env", 3, 0.1))
    merged = g.merge(
        principle, DiscoveredPattern("sig-b", "", "env", 50, 0.1))
    assert merged.support == principle.support
    assert merged.confidence == principle.confidence


def test_provenance_contradiction_beyond_invalid_prefix():
    from friday.world.provenance import (
        VerificationStatus, derive_verification_status)
    contradicting = ["   "] * 512 + ["obs-real"]
    assert derive_verification_status(
        [], contradicting, VerificationStatus.UNVERIFIED
    ) is VerificationStatus.CONTRADICTED


def test_belief_add_observation_duplicate_id_deduped():
    from friday.world.belief import Belief
    belief = Belief("desc", 0.9, "sensor")
    once = belief.add_supporting_observation("obs-1")
    twice = once.add_supporting_observation("obs-1")
    assert twice.provenance.supporting_observations == ["obs-1"]
    assert twice.supporting_evidence == ["obs-1"]
    contra = twice.add_contradicting_observation("obs-2") \
        .add_contradicting_observation("obs-2")
    assert contra.provenance.contradicting_observations == ["obs-2"]


def test_capability_benchmark_corrupt_required_evidence_unsatisfiable():
    from friday.benchmarks.capability.domains import CapabilityBenchmark
    from friday.benchmarks.capability.scoring import score_benchmark
    from friday.verification.evidence_law import ExecutionEvidence
    for required in ([123, ""], ["NAVIGATION", None]):
        bench = CapabilityBenchmark(
            id="b", domain="d", goal_text="g", required_evidence=required)
        assert bench.required_evidence != ()
        assert score_benchmark(bench, ExecutionEvidence()) is False


def test_score_domain_duplicate_benchmark_id_counted_once():
    from friday.benchmarks.capability.domains import CapabilityBenchmark
    from friday.benchmarks.capability.scoring import score_domain
    def bench(bid):
        return CapabilityBenchmark(
            id=bid, domain="d", goal_text="g",
            required_evidence=("NAVIGATION",), weight=1.0)
    # Same benchmark passed twice + a distinct failure is 1/2, not 2/3.
    assert score_domain(
        ((bench("a"), True), (bench("a"), True), (bench("b"), False))
    ) == 0.5
    # Conflicting verdicts for one id: the failure wins.
    assert score_domain(
        ((bench("a"), True), (bench("a"), False))) == 0.0


def test_ratchet_verdict_regression_beyond_empty_prefix():
    from friday.benchmarks.capability.ratchet import RatchetVerdict
    verdict = RatchetVerdict(
        passed=True, regressions=tuple([""] * 64 + ["browser"]))
    assert verdict.passed is False
    assert "browser" in verdict.regressions


def test_predicted_outcome_corrupt_container_not_confident():
    from friday.deliberation.candidate import PredictedOutcome
    for raw in (123, {"a": 1}, None):
        outcome = PredictedOutcome(raw, 1.0, True)
        assert outcome.confidence == 0.0
        assert outcome.reversible is False


def test_candidate_and_learning_text_redacted_in_repr():
    from friday.deliberation.candidate import CandidateAction
    from friday.learning.models import Principle, ValidationResult, ValidationStatus
    cand = CandidateAction.build(
        f"use {SECRET}", "cap", "goal", [f"belief {SECRET}"], 0.5)
    assert SECRET not in repr(cand)
    principle = Principle("p", f"statement {SECRET}", ("cap",), ("s",), 3, 0.5)
    assert SECRET not in repr(principle)
    result = ValidationResult(
        ValidationStatus.REJECTED, "p", 0.0, f"reason {SECRET}")
    assert SECRET not in repr(result)


def test_decision_point_candidates_and_to_dict_resanitised():
    from friday.deliberation.decision_point import DecisionPoint
    dp = DecisionPoint(
        decision_id="d", options=("a", "b"), risk=0.1, reversible=True,
        candidates=({"value": SECRET},))
    assert SECRET not in repr(dp)
    object.__setattr__(dp, "risk", float("nan"))
    object.__setattr__(dp, "reversible", "false")
    object.__setattr__(dp, "options", (SECRET,))
    projected = dp.to_dict()
    assert projected["risk"] == 1.0
    assert projected["reversible"] is False
    assert SECRET not in repr(projected)


def test_skill_pipeline_overlong_keys_do_not_merge_skills():
    from friday.learning.skill_pipeline import SkillEvolutionPipeline
    pipe = SkillEvolutionPipeline()
    prefix = "c" * 256
    pipe._on_validated(SimpleNamespace(payload={
        "capability": prefix + "-a", "environment": "e",
        "improvement": 0.2}))
    pipe._on_skill(SimpleNamespace(payload={
        "capability": prefix + "-b", "environment": "e", "candidate": True,
        "mean_error": 0.1, "verified_rate": 0.9, "sample_count": 5}))
    assert all(not rec["generalized"] or not rec["candidate_flag"]
               for rec in pipe.skills().values())


def test_learning_engine_missing_outcome_signature_not_derived():
    from friday.learning.engine import LearningEngine
    engine = LearningEngine()
    for i in range(3):
        engine._on_reflection_completed(SimpleNamespace(
            id=f"evt-{i}",
            payload={
                "goal_id": f"g{i}", "capability": "cap", "environment": "env",
                "scale": "task", "prediction_error": 0.1, "verified": True,
                "competence_delta": 0.2}))
    assert engine._principles == {}


def test_learning_engine_duplicate_event_counted_once():
    from friday.learning.engine import LearningEngine
    engine = LearningEngine()
    event = SimpleNamespace(id="evt-same", payload={
        "goal_id": "g", "capability": "cap", "environment": "env",
        "outcome_signature": "sig", "prediction_error": 0.1,
        "verified": True, "competence_delta": 0.2})
    for _ in range(3):
        engine._on_reflection_completed(event)
    assert engine._principles == {}


def test_reflection_layers_duplicate_event_counted_once():
    from friday.cognition.reflection_layers import SkillReflector
    kernel = FakeKernel()
    reflector = SkillReflector(min_samples=3)
    reflector.attach(kernel)
    event = SimpleNamespace(id="evt-same", payload={
        "goal_id": "g", "scale": "task", "capability": "cap",
        "prediction_error": 0.0, "calibration": 0.0, "verified": True})
    for _ in range(3):
        reflector._on_reflection(event)
    assert kernel.events == []
    assert reflector.summaries()["cap"]["sample_count"] == 1


def test_competence_duplicate_verification_event_counted_once():
    from friday.competence.model import CompetenceModel
    model = CompetenceModel()
    model.attach(FakeKernel())
    event = SimpleNamespace(id="evt-same", payload={
        "capability": "cap", "environment": "env", "satisfied": True})
    model._on_verification(event)
    model._on_verification(event)
    node = model.graph()[("cap", "env")]
    assert node.record.attempts == 1
    assert node.record.successes == 1


def test_belief_reinforce_whitespace_evidence_not_corroboration():
    from friday.world.belief import Belief
    belief = Belief("desc", 0.5, "sensor")
    reinforced = belief.reinforce(0.9, evidence_id="   ")
    assert reinforced.confidence == 0.5
    assert reinforced.supporting_evidence == []


def test_retrieval_metrics_empty_ranks_not_perfect_and_negative_k():
    from friday.benchmarks.retrieval import (
        MISSING_RANK, PlantedEntry, RetrievalMetrics, _SyntheticSource)
    metrics = RetrievalMetrics(total_scenarios=3, covered=0, ranks=[])
    assert metrics.mean_rank == float(MISSING_RANK)
    source = _SyntheticSource((PlantedEntry("a", "alpha beta", "semantic"),))
    assert source.retrieve("alpha", top_k=-1) == []


def test_recovery_benchmark_actionable_capped_per_failure():
    from friday.benchmarks.recovery import RecoveryBenchmark, RecoveryScenario
    bench = object.__new__(RecoveryBenchmark)
    bench._proposals = []

    class Publisher:
        def publish_verdict(self, **kwargs):
            bench._proposals.append(
                {"failure_class": "x", "chosen": {"description": "alt"}})
            bench._proposals.append(
                {"failure_class": "x", "chosen": {"description": "alt2"}})

    bench._publisher = Publisher()
    metrics = bench.run((RecoveryScenario(
        "s1", "req", category="adapter_failed"),))
    assert metrics.actionable == 1
    assert metrics.recovery_rate == 1.0


def test_preference_explain_context_redacted():
    from friday.deliberation.preference_resolver import PreferenceResolver
    resolver = PreferenceResolver()
    resolver._preference_memory = SimpleNamespace(
        get=lambda key: SimpleNamespace(
            provenance="explicit", timestamp=1.0,
            context_scope=f"ctx {SECRET}", confidence=0.9,
            reuse_count=1, corrections=0, last_verified=1.0))
    assert SECRET not in repr(resolver.explain("d"))


def test_preference_apply_reuse_count_not_caller_fabricated():
    from friday.deliberation.preference_resolver import PreferenceResolver
    resolver = PreferenceResolver()
    stored = {}

    class Memory:
        def get(self, key):
            return SimpleNamespace(
                context_scope="", preference_class="contextual",
                provenance="explicit", corrections=0, reuse_count=2)

        def record_preference(self, **kwargs):
            stored.update(kwargs)

    resolver._preference_memory = Memory()
    resolver.apply_preference("d", "chosen", reuse_count=999, confidence=0.9)
    assert stored["reuse_count"] == 3


def test_cognitive_state_overlong_focus_id_not_aliased():
    from friday.cognition.state import CognitiveStateManager
    manager = CognitiveStateManager()
    manager.set_focus("g" * 600)
    assert manager.snapshot().focus is None


def test_benchmark_cli_unknown_name_type_rejected_cleanly():
    from friday.benchmarks.__main__ import run
    try:
        run(name=["capability"])
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError")


def test_reflection_corrupt_beliefs_not_perfect():
    from friday.cognition.reflection import ReflectionEngine, ReflectionScale
    from friday.deliberation.candidate import PredictedOutcome
    record = ReflectionEngine().reflect(
        goal_id="g", scale=ReflectionScale.TASK,
        prediction=PredictedOutcome((), 0.9, True),
        observed_beliefs={"not": "a-list"}, verified=True,
        capability="cap", environment="env")
    assert record.prediction_error > 0.0
    assert record.questions.reality_changed_as_expected is False


