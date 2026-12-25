"""audit-cognition38 holdouts: residual defects (VM fakes/static only)."""
from types import SimpleNamespace

SECRET = "hunter2secretvalue"


class FakeKernel:
    def __init__(self):
        self.events = []
        self.subs = {}

    def subscribe(self, topic, handler):
        self.subs.setdefault(topic, []).append(handler)

    def publish_event(self, event):
        self.events.append(event)
        for handler in self.subs.get(event.event_type, []):
            handler(event)

    def health(self):
        return {"tick": len(self.events)}


def test_evidence_law_placeholder_padding_and_homoglyph():
    from friday.verification.evidence_law import (
        EvidenceArtifact, EvidenceKind, EvidenceVerifier, ExecutionEvidence,
        classify_requirement, RequirementKind)
    padded = EvidenceArtifact(
        EvidenceKind.FILE_ARTIFACT, detail="<<path>>" + "x" * 300, value=10)
    assert padded.is_real is False
    ev = ExecutionEvidence()
    ev.add_gathered_info("x" * 10)
    # Cyrillic e in "send" must not downgrade DELIVER to GENERIC.
    assert classify_requirement("please s\u0435nd it") is RequirementKind.DELIVER
    assert EvidenceVerifier().verify_one(
        "please s\u0435nd it", ev).satisfied is False


def test_collect_evidence_redacts_text_and_flags_truncation():
    from friday.perception.types import BoundingBox, UIElement
    from friday.perception.world_state import WorldState
    from friday.verification.evidence import collect_evidence
    elem = lambda text: UIElement(
        text=text, control_type="Text", bbox=BoundingBox(x=0, y=0, width=10, height=10))
    before = WorldState(timestamp=1.0)
    after = WorldState(timestamp=1.0)
    # Mutated/legacy snapshots can exceed the constructor cap.
    before.ui_elements = [elem(f"item {i}") for i in range(6000)]
    after.ui_elements = [elem(f"item {i}") for i in range(6000)] \
        + [elem(f"password is {SECRET}")]
    ev = collect_evidence(before, after)
    assert SECRET not in (ev.text_appeared or "")
    assert ev.raw["before_elements_truncated"] is True
    assert ev.raw["after_elements_truncated"] is True


def test_recovery_contract_redacts_descriptors():
    from friday.deliberation.recovery_contract import RecoveryContract
    rc = RecoveryContract(True, rollback=f"use password {SECRET}")
    assert SECRET not in str(rc.to_dict())
    object.__setattr__(rc, "compensation", f"token {SECRET}")
    assert SECRET not in str(rc.to_dict())


def test_provenance_whitespace_and_long_ids():
    from friday.world.provenance import (
        VerificationStatus, build_derivation_chain,
        derive_verification_status)
    assert derive_verification_status(
        ["   "], [], VerificationStatus.UNVERIFIED) \
        is VerificationStatus.UNVERIFIED
    long_id = "a" * 600
    assert derive_verification_status(
        [long_id], [], VerificationStatus.UNVERIFIED) \
        is VerificationStatus.UNVERIFIED
    chain = build_derivation_chain([([], long_id), ([], "parent")], long_id)
    assert chain == ["parent"]


def test_generalizer_requires_signature_and_real_merge():
    from friday.learning.generalization import Generalizer
    from friday.learning.models import DiscoveredPattern
    no_sig = DiscoveredPattern("", "cap", "env", 5, 0.1)
    principle = Generalizer().generalize(no_sig)
    assert principle.applicability == () and principle.confidence == 0.0
    good = DiscoveredPattern("sig", "cap", "env", 5, 0.1)
    base = Generalizer().generalize(good)
    weak = DiscoveredPattern("sig2", "other", "env", 1, 0.1)
    merged = Generalizer().merge(base, weak)
    assert "other" not in merged.applicability
    assert merged.support == base.support
    assert Generalizer().merge(base, None).support == base.support


def test_agent_desktop_missing_disturbance_and_duplicates():
    from friday.benchmarks.agent_desktop import DesktopTask, run_benchmark
    task = DesktopTask("t1", "goal")
    out = run_benchmark([task, task], lambda t: {
        "ok": True, "evidence": "done", "steps": 1,
        "foreground_disturbed": False})
    assert out["passed"] == 1 and out["total"] == 2


def test_recovery_benchmark_truncation_and_placeholder():
    from friday.benchmarks.recovery import RecoveryBenchmark, RecoveryScenario
    bench = RecoveryBenchmark.__new__(RecoveryBenchmark)
    bench._proposals = []
    bench._capture(SimpleNamespace(payload={
        "failure_class": "x",
        "chosen": {"description": f"<<alternative>> {SECRET}"}}))
    assert SECRET not in str(bench._proposals)
    # Oversized / malformed suites are not scored over a subset.
    class Pub:
        def publish_verdict(self, **kw):
            bench._capture(SimpleNamespace(payload={
                "failure_class": "x",
                "chosen": {"description": "<<alternative>>"}}))
    bench._publisher = Pub()
    scenarios = tuple(
        RecoveryScenario(f"s{i}", "req", "adapter_failed")
        for i in range(1001))
    metrics = bench.run(scenarios)
    assert metrics.total_failures == 1001 and metrics.proposals == 0
    metrics = bench.run((RecoveryScenario("a", "r", "adapter_failed"),
                         "junk",
                         RecoveryScenario("a", "r", "adapter_failed")))
    assert metrics.total_failures == 3
    assert metrics.actionable == 0  # placeholder chosen is not actionable
    assert metrics.proposals == 1  # duplicate id not re-published


def test_competence_key_collision_and_corrupt_node():
    import pytest
    from friday.competence.model import CompetenceModel, CompetenceNode
    model = CompetenceModel()
    with pytest.raises(ValueError):
        model.record_outcome(("c" * 300, "e"), success=True)
    with pytest.raises(ValueError):
        model.record_outcome(("   ", "e"), success=True)
    node = CompetenceNode(key=("c", "e"), record=None)
    assert node.confidence == 0.0


def test_cognition_state_terminal_unknown_goal_keeps_focus():
    from friday.cognition.state import CognitiveStateManager
    manager = CognitiveStateManager()
    manager.set_focus("goal-1")
    manager._on_goal_state_changed(SimpleNamespace(
        payload={"state": "completed"}))
    assert manager.snapshot().focus == "goal-1"


def test_reflection_lossy_expected_and_event_path():
    from friday.cognition.reflection import ReflectionEngine, ReflectionScale
    from friday.deliberation.candidate import PredictedOutcome
    engine = ReflectionEngine()
    prediction = PredictedOutcome(
        expected_beliefs=tuple(f"b{i}" for i in range(600)),
        confidence=0.9, reversible=True)
    # PredictedOutcome itself is lossy-aware; mutate beliefs back to
    # simulate a corrupt/legacy prediction object.
    object.__setattr__(prediction, "expected_beliefs",
                       tuple(f"b{i}" for i in range(600)))
    object.__setattr__(prediction, "confidence", 0.9)
    record = engine.reflect(
        goal_id="g", scale=ReflectionScale.TASK, prediction=prediction,
        observed_beliefs=[f"b{i}" for i in range(512)], verified=True)
    assert record.prediction_error == 0.5
    # Event path must not pre-clean observed beliefs past the lossy check.
    kernel = FakeKernel()
    engine.attach(kernel)
    engine._on_verification(SimpleNamespace(payload={
        "goal_id": "g2", "satisfied": True, "capability": "c",
        "environment": "e",
        "prediction": {"expected_beliefs": [f"b{i}" for i in range(512)],
                       "confidence": 0.9, "reversible": True},
        "observed_beliefs": [f"b{i}" for i in range(600)]}))
    completed = [e for e in kernel.events
                 if e.event_type == "reflection.completed"]
    assert completed and completed[-1].payload["prediction_error"] >= 0.5
    # No calibrator: calibration unknown (1.0), never perfect 0.0.
    assert completed[-1].payload["calibration"] == 1.0
    # Prediction dict without expected_beliefs is malformed, not perfect.
    kernel2 = FakeKernel()
    engine2 = ReflectionEngine()
    engine2.attach(kernel2)
    engine2._on_verification(SimpleNamespace(payload={
        "goal_id": "g3", "satisfied": True, "capability": "c",
        "prediction": {"confidence": 0.9},
        "observed_beliefs": ["x"]}))
    assert not [e for e in kernel2.events
                if e.event_type == "memory.candidate"]


def test_reflection_layers_missing_calibration_and_thresholds():
    from friday.cognition.reflection_layers import (
        LongTermReflector, SkillReflector, _window_entries)
    longterm = LongTermReflector(min_samples=1, error_threshold=0)
    longterm._on_reflection(SimpleNamespace(payload={
        "capability": "c", "environment": "e", "prediction_error": 0.0}))
    assert longterm.trend("c", "e")["mean_calibration"] == 1.0
    skill = SkillReflector(min_samples=1, verified_threshold=0,
                           error_threshold=1.0)
    kernel = FakeKernel()
    skill.attach(kernel)
    skill._on_reflection(SimpleNamespace(payload={
        "capability": "c", "prediction_error": 0.0, "verified": False}))
    assert not kernel.events  # zero verified threshold is not maturity
    pulls = [0]

    def gen():
        while True:
            pulls[0] += 1
            yield (0.5, True)
    assert len(_window_entries(gen())) == 10000
    assert pulls[0] <= 10001


def test_candidate_build_lossy_and_secret_key_variants():
    from friday.deliberation.candidate import CandidateAction
    from friday.deliberation.decision_point import DecisionPoint
    from friday.deliberation.preference_resolver import contains_secret_material
    cand = CandidateAction.build(
        "d", "c", "g", [f"b{i}" for i in range(600)], confidence=0.9,
        params={"my_password_value": SECRET, "authToken": SECRET,
                "clientSecretValue": SECRET})
    assert cand.prediction.confidence == 0.0
    assert cand.prediction.reversible is False
    assert SECRET not in str(cand.params)
    dp = DecisionPoint(decision_id="d", options=("a",),
                       metadata={"authToken": SECRET})
    assert SECRET not in str(dp.to_dict())
    assert contains_secret_material({"authToken": SECRET}) is True
    assert contains_secret_material(f"vault://x?password={SECRET}") is True


def test_preference_missing_confidence_and_zero_gate():
    from friday.deliberation.decision_point import DecisionPoint
    from friday.deliberation.preference_resolver import PreferenceResolver
    resolver = PreferenceResolver(autonomous_threshold=0, ask_threshold=0)
    dp = DecisionPoint(decision_id="d", options=("a", "b"), risk=0.0,
                       reversible=True)
    item = SimpleNamespace(metadata={"value": "a"}, timestamp=9999999999)
    _best, confidence = resolver._evaluate_candidates(dp, [item])
    assert confidence == 0.0
    assert resolver._gate_decision(dp, 0.0) == "ask"
    big = DecisionPoint(decision_id="d", options=tuple(
        f"o{i}" for i in range(200)), risk=0.0, reversible=True)
    object.__setattr__(big, "options", tuple(f"o{i}" for i in range(200)))
    result = resolver.resolve_sync(big)
    assert result["autonomous"] is False


def test_learning_validator_and_pattern_duplicates():
    from friday.learning.models import Principle, ValidationStatus
    from friday.learning.patterns import PatternDiscovery
    from friday.learning.validation import LearningValidator
    fabricated = Principle("p", "", (), (), 0, 0.0)
    assert LearningValidator().validate(
        fabricated, baseline=0.0, observed=1.0,
        verified=True).status is ValidationStatus.REJECTED
    # Corrupt bucket state must not crash or fabricate support.
    discovery = PatternDiscovery(min_repetitions=3)
    discovery._buckets["x"] = ["junk", float("nan")]
    assert discovery.support("x") == 0


def test_skill_pipeline_requires_full_evidence():
    from friday.learning.skill_pipeline import SkillEvolutionPipeline
    pipe = SkillEvolutionPipeline()
    pipe._on_skill(SimpleNamespace(payload={
        "capability": "c", "candidate": True, "sample_count": 100}))
    assert pipe.skill("c")["candidate_flag"] is False


def test_verifier_url_and_strategy_and_result_upgrade():
    import pytest
    from friday.actions.result import ActionResult, ActionStatus
    from friday.perception.world_state import WorldState
    from friday.verification.verifier import (
        ActionVerifier, VerificationVerdict,
        _url_matches_target)
    assert _url_matches_target(
        "https://bank.example/account",
        "http://bank.example/account") is False
    assert _url_matches_target(
        "https://bank.example:8443/account",
        "https://bank.example/account") is False
    assert _url_matches_target(
        "https://bank.example/account",
        "https://bank.example/account-evil") is False
    verifier = ActionVerifier()
    with pytest.raises(ValueError):
        verifier.register_strategy("click", lambda *a: None)
    verifier.register_strategy("custom", lambda *a: _mutated_result())
    result = verifier.verify("custom", "t", WorldState(timestamp=1.0), WorldState(timestamp=2.0))
    assert result.verdict is VerificationVerdict.INCONCLUSIVE
    failed = ActionResult(action_type="click", target="t",
                          status=ActionStatus.FAILED)
    before = WorldState(timestamp=1.0, screenshot_hash="a")
    after = WorldState(timestamp=2.0, screenshot_hash="b")
    # Even if generic evidence changed, a FAILED result is not upgraded
    # by a click hash-change alone.
    out = verifier.verify_action_result(failed, before, after)
    assert out.status is not ActionStatus.SUCCESS


def _mutated_result():
    from friday.actions.result import ActionEvidence
    from friday.verification.verifier import (
        VerificationResult, VerificationVerdict)
    result = VerificationResult(
        VerificationVerdict.VERIFIED, ActionEvidence(), confidence=0.9)
    result.verdict = "verified"
    result.confidence = float("nan")
    return result


def test_screenshot_blocked_tail_and_is_real():
    from friday.verification.screenshot_evidence import (
        ScreenshotResult, blocked_reason)
    text = "x " * 15000 + "please complete the captcha verification"
    assert blocked_reason(text) == (
        "verification/captcha wall detected "
        "('complete the captcha')")
    assert blocked_reason(
        "", url="https://example.com/%2563aptcha") == (
        "verification/captcha wall detected ('/captcha')")
    fake = ScreenshotResult(path="", size=100, captured=True,
                            sha256="a" * 64, captured_at=0.0,
                            error="hash unreadable")
    assert fake.is_real is False


def test_escalation_leak_scan_and_verify_terms():
    from friday.escalation.core import (
        AdapterResult, ContextItem, EscalationRequest, build_packet,
        leak_scan, verify_result)
    assert leak_scan(f"client_secret={SECRET}")
    assert leak_scan(f"authToken: {SECRET}")
    assert leak_scan("the HUNTER2SECRETVALUE here",
                     forbidden=[SECRET])
    assert leak_scan("clean", forbidden=[123])
    terms = [f"term{i}" for i in range(60)]
    req = EscalationRequest(goal="g", kind="general", verify_terms=terms)
    text = " ".join(terms[:50]) + " padding" * 20
    assert verify_result(req, AdapterResult("ok", text=text)).ok is False
    req2 = EscalationRequest(
        goal="g", kind="general",
        context=[ContextItem(f"l{i}", "public text", "public", 0.5)
                 for i in range(250)])
    packet = build_packet(req2, "chatgpt")
    assert any("truncated" in d or "over" in d for d in packet.dropped)


