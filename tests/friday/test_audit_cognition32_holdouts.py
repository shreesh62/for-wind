"""Audit cognition32 holdouts: residual defects in cognition/competence/
deliberation/learning/temporal/escalation/self-awareness/mechanisms.
Fakes only; no network/browser/PC."""
import math

import pytest

SECRET = "sk-" + "A" * 24


def test_validator_negative_thresholds_and_unknown_principle():
    from friday.learning.models import Principle, ValidationStatus
    from friday.learning.validation import LearningValidator
    p = Principle(id="p1", statement="s", applicability=("c",),
                  source_signatures=("sig",), support=3, confidence=0.5)
    v = LearningValidator(min_improvement=-1.0, retire_floor=-1.0)
    # Negative policy must not validate zero improvement / never retire.
    assert v.validate(p, baseline=0.5, observed=0.5,
                      verified=True).status is ValidationStatus.REJECTED
    assert v.should_unlearn(p, 0.1) is True
    assert LearningValidator().validate(
        None, baseline=0.0, observed=1.0,
        verified=True).status is ValidationStatus.REJECTED


def test_validation_result_validated_needs_positive_improvement():
    from friday.learning.models import ValidationResult, ValidationStatus
    for imp in (0.0, -0.5):
        r = ValidationResult(status=ValidationStatus.VALIDATED,
                             principle_id="p", improvement=imp, reason="x")
        assert r.status is ValidationStatus.REJECTED


def test_patterns_empty_identity_never_forms_pattern():
    from friday.learning.models import VerifiedExperience
    from friday.learning.patterns import PatternDiscovery
    d = PatternDiscovery(min_repetitions=2)
    for _ in range(3):
        exp = VerifiedExperience(
            goal_id="g", capability="  ", environment="",
            outcome_signature="", prediction_error=0.0, verified=True,
            competence_delta=0.1, logical_time=1, wall_time=1.0)
        assert d.observe(exp) is None


def test_generalizer_string_fields_and_weak_pattern():
    from friday.learning.generalization import Generalizer
    from friday.learning.models import DiscoveredPattern, Principle
    weak = DiscoveredPattern(signature="s", capability="", environment="e",
                             support=1, mean_prediction_error=0.0)
    principle = Generalizer().generalize(weak)
    assert principle.confidence == 0.0
    assert principle.applicability == ()
    base = Principle(id="p", statement="s", applicability="cap",
                     source_signatures="sig", support=3, confidence=0.5)
    merged = Generalizer().merge(base, DiscoveredPattern(
        signature="sig2", capability="cap2", environment="e", support=2,
        mean_prediction_error=0.1))
    assert "c" not in merged.applicability  # string is not char iterable
    assert merged.source_signatures == ("sig", "sig2")


def test_decision_point_to_dict_bounds_and_redacts_nested():
    from friday.deliberation.decision_point import DecisionPoint
    dp = DecisionPoint(
        decision_id="d", options=("a", "b"),
        candidates=({"value": SECRET, "blob": "x" * 5000},),
        metadata={"nested": {"token": SECRET}, "big": ["y" * 5000] * 50})
    out = dp.to_dict()
    blob = repr(out)
    assert SECRET not in blob
    assert len(blob) < 4000


def test_competence_future_evidence_and_mutated_gate():
    from friday.competence.model import CompetenceModel
    m = CompetenceModel()
    for tick in range(20):
        m.record_outcome(("cap", "env"), success=True, tick=10_000 + tick)
    # Evidence stamped far in the future is unknown age, not undelayed trust.
    assert m.effective_confidence(("cap", "env"), 0) == pytest.approx(0.5)
    old = CompetenceModel.RISK_CONFIDENCE_GATE["irreversible"]
    try:
        CompetenceModel.RISK_CONFIDENCE_GATE["irreversible"] = 0.0
        fresh = CompetenceModel()
        assert fresh.is_permitted(("new", "env"), "irreversible") is False
    finally:
        CompetenceModel.RISK_CONFIDENCE_GATE["irreversible"] = old


def test_skill_pipeline_malformed_evidence_and_empty_capability():
    from types import SimpleNamespace
    from friday.learning.skill_pipeline import SkillEvolutionPipeline
    pipe = SkillEvolutionPipeline()
    pipe._on_validated(SimpleNamespace(payload={
        "capability": "cap", "environment": ""}))
    pipe._on_skill(SimpleNamespace(payload={
        "capability": "cap", "candidate": True,
        "mean_error": math.nan, "verified_rate": "false",
        "sample_count": -3}))
    record = pipe.skill("cap")
    assert record["candidate_flag"] is False
    assert record["emitted"] is False
    pipe2 = SkillEvolutionPipeline()
    pipe2._on_validated(SimpleNamespace(payload={
        "capability": "", "environment": "env"}))
    pipe2._on_skill(SimpleNamespace(payload={
        "capability": "", "environment": "env", "candidate": True,
        "mean_error": 0.1, "verified_rate": 1.0, "sample_count": 5}))
    assert pipe2.skills() == {}


def test_learning_engine_out_of_range_competence_and_unlearn_redaction():
    from friday.learning.engine import LearningEngine
    from friday.learning.models import Principle
    eng = LearningEngine()
    eng._record_competence(("cap", "env"), -5.0)
    eng._record_competence(("cap", "env"), 5.0)
    assert eng.improvement(("cap", "env")) == 0.0
    principle = Principle(id="p1", statement="s", applicability=("c",),
                          source_signatures=("s",), support=3,
                          confidence=0.9)
    eng._principles["p1"] = principle
    with pytest.raises(ValueError) as caught:
        eng.unlearn("p1", f"reason {SECRET}")
    assert SECRET not in str(caught.value)


def test_reflection_candidate_redacts_secret_labels():
    from friday.cognition.reflection import (
        ConfidenceCalibrator, FiveQuestions, ReflectionRecord,
        ReflectionScale)
    record = ReflectionRecord(
        goal_id=SECRET, scale=ReflectionScale.TASK, capability=SECRET,
        environment="env", predicted_beliefs=("x",),
        observed_beliefs=("x",), predicted_confidence=0.9,
        prediction_error=0.0,
        questions=FiveQuestions(True, True, False, (), False),
        verified=True, id="i" * 5000)
    payload = record.to_candidate_payload()
    assert SECRET not in repr(payload)
    assert len(record.id) <= 512
    cal = ConfidenceCalibrator()
    assert cal.calibration_error == 1.0  # no samples: unknown, not perfect
    cal.observe(5.0, True)  # out-of-range confidence is not a sample
    assert cal.calibration_error == 1.0


def test_reflection_layers_empty_capability_and_bad_thresholds():
    from types import SimpleNamespace
    from friday.cognition.reflection_layers import SkillReflector
    events = []

    class Kernel:
        def subscribe(self, topic, handler):
            pass

        def health(self):
            return {"tick": 1}

        def publish_event(self, event):
            events.append(event)

    reflector = SkillReflector(min_samples=-5, window=-5)
    reflector.attach(Kernel())
    for _ in range(6):
        reflector._on_reflection(SimpleNamespace(payload={
            "capability": "", "prediction_error": 0.0, "verified": True}))
    assert events == []
    assert reflector.summaries() == {}
    # One sample must not mature a skill when min_samples was invalid.
    reflector._on_reflection(SimpleNamespace(payload={
        "capability": "cap", "prediction_error": 0.0, "verified": True}))
    assert events == []


def test_contains_secret_unscanned_remainder_fails_closed():
    from friday.deliberation.preference_resolver import (
        contains_secret_material)
    assert contains_secret_material(["ok"] * 200) is True
    assert contains_secret_material(
        {f"k{i}": "ok" for i in range(200)}) is True
    assert contains_secret_material("x" * 9000) is True
    assert contains_secret_material(SECRET.encode()) is True
    assert contains_secret_material("plain preference") is False


def test_preference_resolver_mutated_options_and_secret_key():
    from friday.deliberation.decision_point import DecisionPoint
    from friday.deliberation.preference_resolver import PreferenceResolver
    dp = DecisionPoint(decision_id="d", options=("profile1",),
                       risk=0.0, reversible=True)
    object.__setattr__(dp, "options", "profile1")  # substring trap
    result = PreferenceResolver().resolve_sync(dp)
    assert result["autonomous"] is False
    assert result["needs_user_input"] is True
    stored = []

    class Memory:
        def record_preference(self, **kwargs):
            stored.append(kwargs)

    resolver = PreferenceResolver()
    resolver._preference_memory = Memory()
    resolver.learn_preference(SECRET, "plain")
    # Suite37 m25 semantics: a secret-shaped id is an opaque
    # identity, stored only under its hashed form, never raw
    # (secret values stay rejected; see suite37 fix-a holdouts).
    assert len(stored) == 1
    assert stored[0]["key"].startswith("id-sha256:")
    assert stored[0]["value"] == "plain"
    assert SECRET not in repr(stored)


def test_escalation_leak_scan_unscanned_and_redact_new_formats():
    from friday.escalation.core import leak_scan, redact
    assert leak_scan("x" * 200001) != []
    assert leak_scan("clean", forbidden=["a"] * 101) != []
    assert leak_scan("clean", forbidden=123) != []
    for token in ("github_pat_" + "A" * 30, "AIza" + "B" * 35,
                  "xai-" + "C" * 24):
        assert token not in redact(f"key {token} end")
        assert leak_scan(f"key {token} end") != []


def test_escalation_build_packet_string_terms_and_bad_kind():
    from friday.escalation.core import EscalationRequest, build_packet
    req = EscalationRequest(goal="research topic", kind="general",
                            verify_terms="alpha beta")
    packet = build_packet(req, "claude")
    assert packet.verify_terms == ["alpha beta"]
    assert "a, l, p" not in packet.prompt
    bad = EscalationRequest(goal="x", kind=SECRET)
    with pytest.raises(ValueError) as caught:
        build_packet(bad, "claude")
    assert SECRET not in str(caught.value)


def test_escalation_service_order_dedupes_and_health_safe():
    from friday.escalation.core import service_order
    order = service_order("code", health={"claude": ["down"]},
                          preferred=["claude", "claude", "gemini"])
    assert len(order) == len(set(order))
    assert set(order) == {"chatgpt", "claude", "gemini"}


def test_escalation_verify_unique_sources_and_late_refusal():
    from friday.escalation.core import (
        AdapterResult, EscalationRequest, verify_result)
    req = EscalationRequest(kind="long_research", sources_needed=3,
                            goal="research")
    text = ("word " * 80) + "https://example.com/a " * 3
    assert verify_result(req, AdapterResult("ok", text=text)).ok is False
    req2 = EscalationRequest(kind="general", goal="q")
    text2 = ("word " * 100) + " I cannot help with that."
    assert verify_result(req2, AdapterResult("ok", text=text2)).ok is False


def test_escalator_adapter_exception_is_down_not_crash():
    from friday.escalation.core import (
        EscalationRequest, Escalator, OwnCapabilities)

    class Boom:
        def submit(self, packet, *, deadline_s, kill=None):
            raise RuntimeError(SECRET)

    outcome = Escalator(
        Boom(), own=OwnCapabilities(local_available=False,
                                    cloud_available=False)).run(
        EscalationRequest(goal="hard thing", kind="critical_reasoning",
                          difficulty=99, stakes="critical"))
    assert outcome.status == "all_unavailable"
    assert SECRET not in repr(outcome.to_dict())


def test_self_awareness_act_overrides_answer_phrase_and_registry():
    from friday.self_awareness import capability_registry, decide
    assert decide("thanks, open chrome").mode == "act"
    assert decide("who are you and check my gmail").mode == "act"
    assert decide("what can you do").mode == "answer"
    reg = capability_registry(wiring={"escalation_lane": SECRET,
                                      "voice_ready": math.nan})
    caps = {c["id"]: c["ready"] for c in reg["capabilities"]}
    assert caps["schedule"] is False
    assert caps["signin"] is False
    assert SECRET not in repr(reg)


def test_mechanisms_toolkit_unknown_toggles_hide_tools():
    from friday.mechanisms import toolkit_for
    assert "browser" not in toolkit_for("operator", toggles={})["tools"]
    assert "browser" not in toolkit_for(
        "operator", toggles="all-on")["tools"]
    assert toolkit_for(["operator"])["mode"] == "companion"
    assert "browser" in toolkit_for(
        "operator", toggles={"browser": True,
                             "system_control": True,
                             "voice_listening": True})["tools"]


def test_mechanisms_observe_cache_empty_and_executor_failure():
    from friday.mechanisms import ObserveCache
    cache = ObserveCache()
    cache.observe("", "", [{"action": "click"}])
    called = []
    result = cache.replay("", "", execute=lambda steps: called.append(steps)
                          or {"ok": True})
    assert result["ok"] is False
    assert called == []
    cache.observe("goal", "snapshot text", [{"action": "click"}])

    def boom(steps):
        raise RuntimeError(SECRET)

    result = cache.replay("goal", "snapshot text", execute=boom)
    assert result["ok"] is False
    assert SECRET not in repr(result)


def test_cognitive_state_negative_urgency_never_interrupts():
    from friday.cognition.state import CognitiveStateManager
    mgr = CognitiveStateManager()
    mgr.set_interruptible(True)
    assert mgr.should_interrupt(-1.0) is False
    assert mgr.should_interrupt(0.5) is True
