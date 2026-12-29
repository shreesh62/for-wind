"""audit-cognition35 holdouts: residual defects (VM fakes/static only)."""
import json
from types import SimpleNamespace

H = 10 ** 400
SECRET = "hunter2plainvalue"


# --- huge-int OverflowError class -------------------------------------------


def test_huge_int_cognition_competence_learning():
    from friday.cognition.reflection import (
        ConfidenceCalibrator, FiveQuestions, ReflectionRecord,
        ReflectionScale)
    from friday.cognition.reflection_layers import LongTermReflector
    from friday.cognition.state import CognitiveState
    from friday.competence.model import CompetenceModel
    from friday.learning.models import Principle, ValidationResult, ValidationStatus
    from friday.learning.validation import LearningValidator
    assert CognitiveState(attention=H).attention == 0.0
    rec = ReflectionRecord(
        "g", ReflectionScale.MICRO, "c", "e", (), (), H, H,
        FiveQuestions(False, False, False, (), False), True,
        calibration_delta=H)
    assert rec.predicted_confidence == 0.0 and rec.prediction_error == 1.0
    cal = ConfidenceCalibrator()
    cal.observe(H, True)
    assert cal.calibration_error == 1.0
    LongTermReflector(error_threshold=H)
    cm = CompetenceModel(decay_half_life_ticks=H)
    cm.record_outcome(("c", "e"), success=True, tick=1)
    assert cm.effective_confidence(("c", "e"), H) == 0.5
    cm.RISK_CONFIDENCE_GATE = {"irreversible": H}
    # Huge gate: confidence can never reach it, never permitted.
    assert cm.is_permitted(("c", "e"), "irreversible") is False
    assert Principle("p", "s", (), (), 3, H).confidence == 0.0
    vr = ValidationResult(ValidationStatus.VALIDATED, "p", H, "r")
    assert vr.status is ValidationStatus.REJECTED
    LearningValidator(min_improvement=H, retire_floor=H)


# --- secret-key plain values / nested params ---------------------------------
def test_candidate_params_secret_and_bounds():
    from friday.deliberation.candidate import CandidateAction
    cand = CandidateAction.build(
        "d", "c", "g", ["x"],
        params={"api_key": SECRET, "nested": {"password": SECRET},
                "big": "x" * 5000, "obj": object(),
                "deep": {"a": {"b": {"c": {"d": {"e": SECRET}}}}}})
    blob = repr(cand.params)
    assert SECRET not in blob
    assert len(blob) < 4000
    json.dumps(cand.params)


def test_decision_point_metadata_secret_key():
    from friday.deliberation.decision_point import DecisionPoint
    dp = DecisionPoint(decision_id="d", options=("a",),
                       metadata={"api_key": SECRET,
                                 "nested": {"token": SECRET},
                                 "count": H})
    blob = json.dumps(dp.to_dict())
    assert SECRET not in blob
    assert str(H) not in blob


def test_structured_failure_evidence_secret_key():
    from friday.verification.failure import (
        FailureDomain, Severity, StructuredFailure)
    sf = StructuredFailure(
        FailureDomain.UNKNOWN, Severity.LOW, "c",
        evidence={"api_key": SECRET, "nested": {"x": SECRET}, "n": H})
    blob = json.dumps(sf.to_payload())
    assert SECRET not in blob and str(H) not in blob


def test_contains_secret_material_secret_key_dict():
    from friday.deliberation.preference_resolver import contains_secret_material
    assert contains_secret_material({"api_key": SECRET}) is True
    assert contains_secret_material({"nested": {"password": SECRET}}) is True
    assert contains_secret_material(b"x" * 100000) is True


def test_preference_learn_rejects_unbounded_or_secret_key():
    from friday.deliberation.preference_resolver import PreferenceResolver
    stored = []
    resolver = PreferenceResolver()
    resolver._preference_memory = SimpleNamespace(
        record_preference=lambda **kw: stored.append(kw))
    resolver.learn_preference("d1", {"api_key": SECRET})
    resolver.learn_preference("d2", "x" * 100000)
    resolver.learn_preference("d3", object())
    assert stored == []


# --- truncation / fabricated perfect -----------------------------------------
def test_predicted_beliefs_truncation_not_confident():
    from friday.deliberation.candidate import PredictedOutcome
    pred = PredictedOutcome([f"b{i}" for i in range(600)], 0.9, True)
    assert pred.confidence == 0.0
    assert pred.reversible is False


def test_reflection_observed_truncation_not_perfect():
    from friday.cognition.reflection import ReflectionEngine, ReflectionScale
    from friday.deliberation.candidate import PredictedOutcome
    beliefs = [f"b{i}" for i in range(512)]
    rec = ReflectionEngine().reflect(
        goal_id="g", scale=ReflectionScale.MICRO,
        prediction=PredictedOutcome(beliefs, 0.9, True),
        observed_beliefs=beliefs + ["extra-unseen"], verified=True)
    assert rec.prediction_error > 0.0
    assert rec.questions.reality_changed_as_expected is False


def test_pattern_signature_truncation_no_collision():
    from friday.learning.models import VerifiedExperience
    from friday.learning.patterns import PatternDiscovery
    def exp(outcome):
        return VerifiedExperience("g", "c" * 256, "e" * 256, outcome,
                                  0.0, True, 0.1, 1, 1.0)
    pd = PatternDiscovery(min_repetitions=3)
    assert pd.observe(exp("x" * 510 + "AAAA")) is None
    assert pd.observe(exp("x" * 510 + "BBBB")) is None
    assert pd.observe(exp("x" * 510 + "AAAA")) is None


def test_evidence_artifact_empty_detail_not_real():
    from friday.verification.evidence_law import EvidenceArtifact, EvidenceKind
    for kind in (EvidenceKind.GATHERED_INFO, EvidenceKind.GENERATED_CONTENT,
                 EvidenceKind.FILE_ARTIFACT, EvidenceKind.SCREENSHOT):
        assert EvidenceArtifact(kind, "", 100).is_real is False, kind
        assert EvidenceArtifact(kind, "   ", 100).is_real is False, kind
    assert EvidenceArtifact(
        EvidenceKind.GATHERED_INFO, "x", 1).is_real is False


def test_classify_requirement_keyword_beyond_truncation():
    from friday.verification.evidence_law import (
        RequirementKind, classify_requirement)
    assert classify_requirement(
        "x " * 2500 + "send email to recipient") is RequirementKind.DELIVER


def test_agent_desktop_truncation_and_unknown_fields():
    from friday.benchmarks.agent_desktop import DesktopTask, run_benchmark
    out = run_benchmark(
        [DesktopTask(f"t{i}", "g") for i in range(1001)],
        lambda task: {"ok": True, "evidence": "done", "steps": 1})
    assert out["score"] == 0.0 and out["total"] == 1001
    out2 = run_benchmark(
        [DesktopTask("t", "g")],
        lambda task: {"ok": True, "evidence": "done",
                      "foreground_disturbed": "false"})
    assert out2["passed"] == 0


def test_capability_benchmark_sanitised():
    from friday.benchmarks.capability.domains import CapabilityBenchmark
    bench = CapabilityBenchmark(
        f"id password: {SECRET}", "browser", "g", "NAVIGATION",
        weight=H, requires_live="false")
    assert SECRET not in bench.id
    assert bench.required_evidence == ()
    assert bench.weight == 0.0
    assert bench.requires_live is False


def test_retrieval_metrics_to_dict_bounded_consistent():
    from friday.benchmarks.retrieval import RetrievalMetrics
    metrics = RetrievalMetrics(
        total_scenarios=2, covered=99, correct_tier=99, dedup_clean=99,
        ranks=[1] * 20000, by_tier={f"tier{i}": 1 for i in range(500)})
    out = metrics.to_dict()
    assert out["covered"] == 2 and out["correct_tier"] == 2
    assert len(out["ranks"]) == 10000
    assert len(out["by_tier"]) == 64
    assert metrics.coverage == 0.0  # inconsistent counts fabricate none


def test_recovery_metrics_inconsistent_counts():
    from friday.benchmarks.recovery import RecoveryMetrics
    metrics = RecoveryMetrics(total_failures=2, proposals=99, actionable=99)
    out = metrics.to_payload()
    assert out["proposals"] == 2 and out["actionable"] == 2
    assert metrics.recovery_rate == 1.0


# --- fabricated validation / candidate signals --------------------------------
def test_validator_out_of_range_measurements():
    from friday.learning.models import Principle, ValidationStatus
    from friday.learning.validation import LearningValidator
    p = Principle("p", "s", (), (), 3, 0.5)
    v = LearningValidator()
    assert v.validate(p, baseline=0.0, observed=150.0,
                      verified=True).status is ValidationStatus.REJECTED
    assert v.validate(p, baseline=-5.0, observed=0.5,
                      verified=True).status is ValidationStatus.REJECTED
    assert v.should_unlearn(p, 150.0) is True
    assert v.should_unlearn(p, H) is True


def test_skill_pipeline_contradicting_evidence_not_candidate():
    from friday.learning.skill_pipeline import SkillEvolutionPipeline
    pipe = SkillEvolutionPipeline()
    pipe._on_skill(SimpleNamespace(payload={
        "capability": "cap", "candidate": True, "mean_error": 1.0,
        "verified_rate": 0.0, "sample_count": 0}))
    assert pipe.skill("cap")["candidate_flag"] is False
    pipe._on_validated(SimpleNamespace(payload={
        "capability": "cap2", "improvement": H}))
    assert pipe.skill("cap2")["generalized"] is False


def test_competence_huge_counters_capped():
    from friday.competence.model import CompetenceModel
    cm = CompetenceModel()
    cm.record_outcome(("c", "e"), success=True, tick=1)
    node = cm._nodes[("c", "e")]
    node.record.attempts = H
    node.record.successes = H
    out = cm.record_outcome(("c", "e"), success=True, tick=2)
    assert out.record.attempts == 10 ** 9
    assert out.record.successes == out.record.attempts


def test_belief_provenance_corrupt_string_not_chars():
    from friday.world.belief import Belief
    belief = Belief("d", 0.5, "s")
    belief.provenance.supporting_observations = "abc"
    belief.provenance.derivation_chain = "xyz"
    out = belief.add_supporting_observation("obs1")
    assert out.provenance.supporting_observations == ["obs1"]
    assert out.provenance.derivation_chain == []


def test_publisher_corrupt_competence_and_count_truncation():
    from friday.verification.publisher import VerificationEventPublisher
    kernel = SimpleNamespace(
        health=lambda: {"tick": 1}, published=[],
        publish_event=lambda e: kernel.published.append(e))
    pub = VerificationEventPublisher(kernel=kernel)
    # Corrupt/out-of-range competence is not perfect competence.
    pub.publish_verdict(goal_id="g", requirement="r", satisfied=True,
                        competence=H)
    assert kernel.published[0].payload["competence"] == 0.0
    fake = SimpleNamespace(artifacts=[
        SimpleNamespace(is_real=True, kind=SimpleNamespace(value="x"))
        for _ in range(1001)])
    pub.publish_verdict(goal_id="g", requirement="r", satisfied=True,
                        evidence=fake)
    summary = kernel.published[-1].payload["evidence_summary"]
    assert summary["artifact_count"] is None


# --- verifier / escalation -----------------------------------------------------
def test_verifier_navigate_host_spoof_and_malformed_expected():
    from friday.perception.world_state import WorldState
    from friday.verification.verifier import ActionVerifier, VerificationVerdict
    before = WorldState(timestamp=1.0)
    after = WorldState(timestamp=2.0)
    before.browser_url = "https://example.com/"
    after.browser_url = "https://bank.example.evil.com/"
    result = ActionVerifier().verify(
        "navigate", "bank.example", before, after, {"url": "bank.example"})
    assert result.verdict is not VerificationVerdict.VERIFIED
    result2 = ActionVerifier().verify("type", "x", before, after,
                                      expected="junk")
    assert result2.verdict is not VerificationVerdict.VERIFIED
    result3 = ActionVerifier().verify("click", "x", None, None)
    assert result3.verdict is VerificationVerdict.INCONCLUSIVE


def test_escalation_redact_url_userinfo():
    from friday.escalation.core import leak_scan, redact
    text = f"https://user:{SECRET}@localhost/x"
    assert SECRET not in redact(text)
    assert leak_scan(text) != []


def test_escalation_outcome_to_dict_redacts():
    from friday.escalation.core import Assessment, EscalationOutcome
    outcome = EscalationOutcome(
        "done", Assessment(True, "r"),
        result_text=f"password: {SECRET}",
        artifacts=[{"api_key": SECRET}],
        takeover={"continue_goal": f"password: {SECRET}"},
        detail=f"password: {SECRET}")
    blob = json.dumps(outcome.to_dict())
    assert SECRET not in blob


def test_screenshot_stale_duplicate_bounded():
    from friday.verification.screenshot_evidence import is_stale_duplicate
    consumed = []
    def gen():
        for i in range(100000):
            consumed.append(i)
            yield "a" * 64
    assert is_stale_duplicate("b" * 64, gen()) is False
    assert len(consumed) == 1000
    assert is_stale_duplicate("a", "abc") is False


# --- corrupt-state robustness ---------------------------------------------------
def test_reflection_record_corrupt_questions():
    from friday.cognition.reflection import ReflectionRecord, ReflectionScale
    rec = ReflectionRecord("g", ReflectionScale.MICRO, "c", "e", (), (),
                           0.5, 0.0, None, True)
    payload = rec.to_candidate_payload()
    assert payload["verified"] is True


