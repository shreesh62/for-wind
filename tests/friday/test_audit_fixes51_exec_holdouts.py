"""audit-fixes51 exec holdouts: residual defects beyond fixes48.

Classes: explicit-failure beside ok (compound/corrupt forms),
prohibition-only goals fabricating actions, duplicate/truncated
evidence reading complete, secret-key/label variants, contradictory
preferences resolving autonomously, mutated decision records.
Fakes/static only; no network/browser/PC.
"""
import time
from types import SimpleNamespace

SECRET = "sk-" + "A" * 40


# --- planner constraints ----------------------------------------------------

def test_explicit_failure_compound_and_corrupt_forms():
    from friday.planner._constraints import explicit_failure as ef
    for record in (
            {"ok": True, "status": "partial_failure"},
            {"ok": True, "status": "failed_to_send"},
            {"ok": True, "status": "send_failed"},
            {"ok": True, "status": "not_sent"},
            {"ok": True, "status": "undelivered"},
            {"ok": True, "status": "delivery_failed"},
            {"ok": True, "status": 123},
            {"ok": True, "done": "banana"},
            {"ok": True, "done": []},
            {"ok": True, "done": 2},
            {"ok": True, "verified": False},
            {"ok": True, "verified": "false"},
            {"ok": True, "partial": True},
            {"ok": True, "failed": True},
            {"ok": True, "captcha": True},
            {"ok": True, "error_code": 500},
            {"ok": True, "error_code": "E_TIMEOUT"},
            {"ok": True, "exit_code": 1},
    ):
        assert ef(record) is True, record
    for record in ({"ok": True, "status": "error_free"},
                   {"ok": True, "status": "completed"},
                   {"ok": True, "success": "yes"},
                   {"ok": True, "done": 1},
                   {"ok": True, "verified": True},
                   {"ok": True, "error_code": 0},
                   {"ok": True, "error_code": "0"},
                   {"ok": True, "exit_code": 0}):
        assert ef(record) is False, record


def test_query_extractor_drops_prohibition_clause():
    from friday.planner.query_extractor import extract_search_query
    q = extract_search_query("research laptops do not email anyone")
    assert q == "laptops"
    assert extract_search_query("do not email anyone") == ""
    assert extract_search_query(
        "search for laptops and email mom") == "laptops"


def test_operator_generic_fallback_never_invents_action():
    from friday.planner.operator_planner import OperatorPlanner
    from friday.tools.registry import ToolCapability
    for text in ("do not email anyone", "refrain from sending anything",
                 "flibberty gibbet", "pay for the laptop", "call mom"):
        plan = OperatorPlanner().plan(text)
        caps = [s.capability for s in plan.steps]
        assert ToolCapability.OPEN_APPLICATION not in caps, text
        assert plan.incomplete is True, text
    plan = OperatorPlanner().plan("delete the file report.txt")
    caps = [s.capability for s in plan.steps]
    assert ToolCapability.CREATE_FILE not in caps
    assert ToolCapability.GENERATE_TEXT not in caps
    # A genuine launch request still opens the app.
    plan = OperatorPlanner().plan("launch spotify")
    assert [s.capability for s in plan.steps] == [
        ToolCapability.OPEN_APPLICATION,
        ToolCapability.VERIFY_GOAL]


def test_goal_repr_and_requirement_set_redaction_and_duplicates():
    from friday.planner.goal_parser import Goal, GoalIntent, GoalParameter
    assert SECRET not in repr(Goal("key " + SECRET, GoalIntent.UNKNOWN))
    assert SECRET not in repr(GoalParameter("message", "key " + SECRET))
    from friday.planner.requirements import Requirement, RequirementSet
    req = Requirement("done thing", satisfied=True)
    rset = RequirementSet("key " + SECRET, [req, req],
                          reasoning="key " + SECRET)
    assert SECRET not in rset.goal and SECRET not in rset.reasoning
    assert rset.incomplete is True
    assert rset.all_satisfied is False


def test_repair_unknown_evidence_never_dispatches():
    from friday.planner.repair import RepairDiagnoser
    from friday.verification.evidence_law import ExecutionEvidence

    class Exploding:
        def has(self, kind):
            raise RuntimeError("evidence store down")

    class Corrupt:
        def has(self, kind):
            return "yes"

    for evidence in (Exploding(), Corrupt()):
        diag = RepairDiagnoser().diagnose(
            "Information must be gathered", evidence)
        assert diag.repairable is False
        assert diag.actions == []
    diag = RepairDiagnoser().diagnose(
        "Information must be gathered", ExecutionEvidence())
    assert diag.repairable is True  # known-empty still repairs


# --- deliberation -----------------------------------------------------------


def test_secret_key_variants_never_stored_plain():
    from friday.deliberation.candidate import CandidateAction
    cand = CandidateAction.build(
        "d", "cap", "g", ["b"], confidence=0.9,
        params={"auth": "plainvalue1", "bearer": "plainvalue2",
                "passphrase": "plainvalue3",
                "signing_key": "plainvalue4",
                "author": "shreesh"})
    stored = str(cand.params)
    for plain in ("plainvalue1", "plainvalue2", "plainvalue3",
                  "plainvalue4"):
        assert plain not in stored
    assert cand.params["author"] == "shreesh"


def _pref_resolver(items):
    from friday.deliberation import preference_resolver as pr
    resolver = pr.PreferenceResolver()
    resolver._preference_memory = SimpleNamespace(
        retrieve=lambda key, top_k=5: items, get=lambda key: None,
        record_preference=lambda **kw: None)
    return resolver


def _pref_item(value, **meta):
    merged = {"value": value, "confidence": 1.0}
    merged.update(meta)
    return SimpleNamespace(metadata=merged, timestamp=time.time())


def test_preference_explicit_failure_variants_never_applied():
    from friday.deliberation.decision_point import DecisionPoint
    dp = DecisionPoint(decision_id="browser",
                       options=["chrome", "firefox"],
                       risk=0.0, reversible=True)
    for meta in ({"status": "failed."}, {"status": "partial_failure"},
                 {"ok": "false"}, {"verified": False},
                 {"errors": ["boom"]}, {"truncated": True},
                 {"superseded": "true"}):
        result = _pref_resolver(
            [_pref_item("chrome", **meta)]).resolve_sync(dp)
        assert result["autonomous"] is False, meta
        assert result["chosen_option"] == "", meta


def test_preference_contradictory_near_tie_asks():
    from friday.deliberation.decision_point import DecisionPoint
    dp = DecisionPoint(decision_id="browser",
                       options=["chrome", "firefox"],
                       risk=0.0, reversible=True)
    result = _pref_resolver(
        [_pref_item("chrome"), _pref_item("firefox")]).resolve_sync(dp)
    assert result["autonomous"] is False
    assert result["chosen_option"] == ""
    # A clear winner still resolves.
    result = _pref_resolver(
        [_pref_item("chrome"),
         _pref_item("firefox", confidence=0.2)]).resolve_sync(dp)
    assert result["chosen_option"] == "chrome"


def test_preference_secret_labels_and_context_boundaries():
    from friday.deliberation import preference_resolver as pr
    from friday.deliberation.decision_point import DecisionPoint
    for text in ("passphrase is hunter2xyz", "pwd: hunter2xyz",
                 "signing key is abcdef123456",
                 "auth: abcdef123456"):
        assert pr.contains_secret_material(text) is True, text
    resolver = pr.PreferenceResolver()
    dp = DecisionPoint(decision_id="b", goal_context="work",
                       options=["chrome"])
    assert resolver._context_match_score(
        dp, {"context_scope": "work is excluded"}) == 0.1
    assert resolver._context_match_score(
        dp, {"context_scope": "for network"}) == 0.1
    assert resolver._context_match_score(
        dp, {"context_scope": "for work"}) == 0.4


# --- escalation -------------------------------------------------------------

def test_escalation_verify_artifact_explicit_failure_variants():
    from friday.escalation.core import (
        AdapterResult, EscalationRequest, verify_result)
    req = EscalationRequest(goal="img", kind="image_gen")
    for art in ({"name": "x.png", "size_bytes": 5000,
                 "status": "failed."},
                {"name": "x.png", "size_bytes": 5000, "ok": "false"},
                {"name": "x.png", "size_bytes": 5000,
                 "errors": ["boom"]},
                {"name": "x.png", "size_bytes": 5000,
                 "truncated": True},
                {"name": "x.png", "size_bytes": 5000,
                 "verified": False},
                {"name": "x.png", "size_bytes": 5000,
                 "error_code": 500}):
        result = verify_result(req, AdapterResult("ok", artifacts=[art]))
        assert result.ok is False, art


def test_escalation_verify_terms_corrupt_and_negated():
    from friday.escalation.core import (
        AdapterResult, EscalationRequest, verify_result)
    req = EscalationRequest(goal="g", kind="general",
                            verify_terms=[123, "alpha"])
    result = verify_result(
        req, AdapterResult("ok", text="alpha " + "x" * 100))
    assert result.ok is False
    req = EscalationRequest(goal="g", kind="general",
                            verify_terms=["alpha"])
    result = verify_result(
        req, AdapterResult("ok", text="not alpha " + "x" * 100))
    assert result.ok is False
    result = verify_result(
        req, AdapterResult("ok", text="alpha confirmed " + "x" * 100))
    assert result.ok is True


def test_escalation_packet_truncation_noted_and_context_deduped():
    from friday.escalation.core import (
        ContextItem, EscalationRequest, build_packet)
    packet = build_packet(EscalationRequest(
        goal="g" * 5000, expected_output="e" * 2000,
        context=[ContextItem("note", "same fact"),
                 ContextItem("note", "same fact")]), "claude")
    assert packet.prompt.count("same fact") == 1
    assert packet.dropped == [
        "note: duplicate context dropped",
        "goal over cap: truncated in packet",
        "expected_output over cap: truncated in packet"]


def test_escalation_import_sync_corrupt_never_fabricated(tmp_path):
    from friday.escalation.core import MemoryBridge
    bridge = MemoryBridge(tmp_path)
    bad = bridge.import_sync({"version": True, "facts": [
        {"subject": "s", "predicate": "p", "value": "v"}]})
    assert bad["added"] == 0
    bad = bridge.import_sync({"version": 1, "facts": "not-a-list"})
    assert bad["added"] == 0 and "rejected" in bad
    out = bridge.import_sync({"version": 1, "facts": [
        {"subject": 123, "predicate": "p", "value": "v"},
        {"subject": "s", "predicate": "p", "value": {"nested": 1}},
        "corrupt",
        {"subject": "real", "predicate": "p", "value": "v"}]})
    assert out["added"] == 1
    assert [f["subject"] for f in bridge.facts()] == ["real"]
