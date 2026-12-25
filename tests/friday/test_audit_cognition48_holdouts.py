"""Audit-fixes48 cognition holdouts: residual duplicate / explicit-failure /
fabricated-perfect / aliasing / secret defects in cognition scope."""
from types import SimpleNamespace as NS

SECRET = "sk-" + "A" * 32
LONG = "x" * 600


class FakeKernel:
    def __init__(self):
        self.pub = []
        self.subs = {}

    def subscribe(self, topic, handler):
        self.subs[topic] = handler

    def health(self):
        return {"tick": 1}

    def publish_event(self, event):
        self.pub.append(event)


# --- explicit failure beside success -------------------------------------
def test_competence_explicit_failure_not_success():
    from friday.competence.model import CompetenceModel
    cm = CompetenceModel(); cm.attach(FakeKernel())
    cm._on_verification(NS(id="e1", payload={
        "capability": "cap", "environment": "env", "satisfied": True,
        "status": "failed", "error": "boom", "verified": False}))
    rec = cm.graph()[("cap", "env")].record
    assert (rec.attempts, rec.successes) == (1, 0)


def test_competence_malformed_first_delivery_does_not_consume_id():
    from friday.competence.model import CompetenceModel
    cm = CompetenceModel(); cm.attach(FakeKernel())
    cm._on_verification(NS(id="e1", payload={"capability": "", "satisfied": True}))
    cm._on_verification(NS(id="e1", payload={"capability": "cap", "satisfied": True}))
    assert cm.graph()[("cap", "")].record.successes == 1
    # genuine duplicate still counted once
    cm._on_verification(NS(id="e1", payload={"capability": "cap", "satisfied": True}))
    assert cm.graph()[("cap", "")].record.attempts == 1


def test_competence_secret_capability_hashed_consistently():
    from friday.competence.model import CompetenceModel
    cm = CompetenceModel()
    cm.record_outcome((SECRET, "env"), success=True)
    assert SECRET not in repr(cm.graph())
    assert cm.confidence((SECRET, "env")) == 2 / 3


def test_reflection_explicit_failure_not_verified():
    from friday.cognition.reflection import ReflectionEngine
    k = FakeKernel(); eng = ReflectionEngine(); eng.attach(k)
    eng._on_verification(NS(id="e1", payload={
        "goal_id": "g", "observed_beliefs": ["a"], "capability": "cap",
        "prediction": {"expected_beliefs": ["a"], "confidence": 0.9},
        "satisfied": True, "status": "failed", "error": "boom"}))
    cand = [e for e in k.pub if e.event_type == "memory.candidate"]
    assert len(cand) == 1
    assert cand[0].payload["verified"] is False
    assert cand[0].payload["competence_delta"] == 0.0


def test_reflection_layers_explicit_failure_and_secret_label():
    from friday.cognition.reflection_layers import SkillReflector
    k = FakeKernel(); sr = SkillReflector(min_samples=2); sr.attach(k)
    for i in range(3):
        sr._on_reflection(NS(id=f"e{i}", payload={
            "capability": SECRET, "prediction_error": 0.0,
            "verified": True, "status": "failed", "error": "x"}))
    assert SECRET not in repr(sr.summaries())
    assert list(sr.summaries().values())[0]["verified_rate"] == 0.0
    assert list(sr.summaries().values())[0]["mean_error"] == 1.0
    assert k.pub == []


def test_learning_explicit_failure_not_validated():
    from friday.learning.engine import LearningEngine
    k = FakeKernel(); le = LearningEngine(min_repetitions=2); le.attach(k)
    for i in range(2):
        le._on_reflection_completed(NS(id=f"e{i}", payload={
            "goal_id": f"g{i}", "prediction_error": 0.0, "capability": "cap",
            "environment": "env", "outcome_signature": "sig",
            "verified": True, "competence_delta": 0.2,
            "status": "failed", "error": "x"}))
    assert [e.event_type for e in k.pub] == []


def test_cognition_active_with_error_and_terminal_case():
    from friday.cognition.state import CognitiveStateManager
    m = CognitiveStateManager()
    m._on_goal_state_changed(NS(payload={
        "state": "active", "goal_id": "g", "error": "boom"}))
    assert m.snapshot().focus is None
    m._on_goal_state_changed(NS(payload={"state": "active", "goal_id": "g"}))
    assert m.snapshot().focus == "g"
    m._on_goal_state_changed(NS(payload={"state": " Failed ", "goal_id": "g"}))
    assert m.snapshot().focus is None


# --- skill pipeline duplicate / explicit failure --------------------------
def _skill_events(pipe):
    pipe._on_validated(NS(id="v1", payload={
        "capability": "cap", "improvement": 0.5}))
    pipe._on_skill(NS(id="s1", payload={
        "capability": "cap", "candidate": True, "mean_error": 0.0,
        "verified_rate": 1.0, "sample_count": 10}))


def test_skill_pipeline_duplicate_replay_after_rejection():
    from friday.learning.skill_pipeline import SkillEvolutionPipeline
    k = FakeKernel(); pipe = SkillEvolutionPipeline(); pipe.attach(k)
    _skill_events(pipe)
    assert len(k.pub) == 1
    pipe._on_rejected(NS(id="r1", payload={"capability": "cap"}))
    _skill_events(pipe)  # same event ids redelivered
    assert len(k.pub) == 1
    assert pipe.skill("cap")["emitted"] is False


def test_skill_pipeline_explicit_failure_and_single_sample():
    from friday.learning.skill_pipeline import SkillEvolutionPipeline
    k = FakeKernel(); pipe = SkillEvolutionPipeline(); pipe.attach(k)
    pipe._on_validated(NS(id="v1", payload={
        "capability": "cap", "improvement": 0.5, "status": "failed"}))
    pipe._on_skill(NS(id="s1", payload={
        "capability": "cap", "candidate": True, "mean_error": 0.0,
        "verified_rate": 1.0, "sample_count": 1}))
    assert pipe.skill("cap")["generalized"] is False
    assert pipe.skill("cap")["candidate_flag"] is False
    assert k.pub == []


# --- learning duplicate / fabricated --------------------------------------
def test_pattern_same_experience_object_counted_once():
    from friday.learning.models import VerifiedExperience
    from friday.learning.patterns import PatternDiscovery
    exp = VerifiedExperience("goal1", "cap", "env", "sig", 0.0, True, 0.2, 1, 100.0)
    pd = PatternDiscovery(min_repetitions=3)
    assert [pd.observe(exp) for _ in range(3)] == [None, None, None]


def test_pattern_negative_error_not_perfect():
    from friday.learning.patterns import PatternDiscovery
    fake = NS(verified=True, capability="cap", environment="env",
              outcome_signature="sig", prediction_error=-5)
    fake2 = NS(verified=True, capability="cap", environment="env",
               outcome_signature="sig", prediction_error=-5)
    pd = PatternDiscovery(min_repetitions=2)
    pd.observe(fake)
    assert pd.observe(fake2).mean_prediction_error == 1.0


def test_generalizer_max_error_pattern_not_confident():
    from friday.learning.generalization import Generalizer
    from friday.learning.models import DiscoveredPattern, Principle
    p = Generalizer().generalize(DiscoveredPattern("sig", "cap", "env", 100, 1.0))
    assert p.confidence == 0.0
    bad = Principle("id1", "Insufficient verified evidence to generalize.",
                    (), (), 0, 0.0)
    merged = Generalizer().merge(
        bad, DiscoveredPattern("sig2", "cap", "env", 100, 0.0))
    assert merged.confidence == 0.0 and merged.support == 0


def test_learning_models_overlong_identity_not_aliased():
    from friday.learning.models import Principle, VerifiedExperience
    e1 = VerifiedExperience("g1", "c" * 300 + "A", "env", "s" * 600 + "A",
                            0, True, 0.2, 1, 1)
    e2 = VerifiedExperience("g2", "c" * 300 + "B", "env", "s" * 600 + "B",
                            0, True, 0.2, 2, 2)
    assert e1.capability != e2.capability
    assert len(e1.capability) == len(e2.capability) == 42
    assert e1.capability.startswith("id-sha256:")
    assert e2.capability.startswith("id-sha256:")
    assert e1.outcome_signature != e2.outcome_signature
    assert len(e1.outcome_signature) == \
        len(e2.outcome_signature) == 42
    p1 = Principle("p" * 600 + "A", "stmt", ("a" * 600 + "A",),
                   ("s" * 600 + "A", "s" * 600 + "A"), 5, 0.8)
    p2 = Principle("p" * 600 + "B", "stmt", ("a" * 600 + "B",),
                   ("s" * 600 + "B",), 5, 0.8)
    assert p1.id != p2.id
    assert p1.applicability != p2.applicability
    assert p1.source_signatures != p2.source_signatures
    assert len(p1.source_signatures) == 1  # duplicates counted once


def test_learning_engine_context_overlong_goal_not_aliased():
    from friday.learning.engine import LearningEngine
    le = LearningEngine()
    le._on_memory_integrated(NS(payload={
        "goal_id": "g" * 600 + "A", "capability": "capA", "environment": "env"}))
    le._on_memory_integrated(NS(payload={
        "goal_id": "g" * 600 + "B", "capability": "capB", "environment": "env"}))
    assert len(le._contexts) == 2
    le._on_competence_updated(NS(payload={
        "capability": SECRET, "environment": "env", "confidence": 0.9}))
    assert SECRET not in repr(list(le._competence_history))


# --- world -----------------------------------------------------------------
def test_provenance_same_id_contradiction_cancels_verification():
    from friday.world.provenance import (
        VerificationStatus, build_derivation_chain, derive_verification_status)
    assert derive_verification_status(
        ["a"], ["a"], VerificationStatus.VERIFIED) is \
        VerificationStatus.CONTRADICTED
    chain = build_derivation_chain([([], SECRET)], "own")
    assert SECRET not in repr(chain) and len(chain) == 1


# --- temporal ---------------------------------------------------------------


# --- mechanisms / self-awareness -------------------------------------------


def test_self_awareness_decision_sanitised():
    from friday.self_awareness import Decision
    d = Decision("bogus", SECRET, SECRET, SECRET)
    assert d.mode == "clarify"
    assert SECRET not in repr(d) and SECRET not in repr(d.to_dict())
