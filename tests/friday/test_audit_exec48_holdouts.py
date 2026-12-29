"""audit-fixes48 exec holdouts: residual defects beyond fixes44/47.

Classes: explicit-failure beside ok/done, corrupt/truncated/duplicate
plans and evidence, strict-bool consent/approval, secret
redact-before-truncate, fabricated success, negation/prohibition
gating, bounded caps with honest truncation, huge-int/NaN safety.
Fakes/static only; no network/browser/PC.
"""
import time
from types import SimpleNamespace


SECRET = "sk-" + "A" * 40


# --- planner constraints ----------------------------------------------------

def test_explicit_failure_unseen_forms():
    from friday.planner._constraints import explicit_failure as ef
    for record in (
            {"ok": True, "status": "failed."},
            {"ok": True, "status": "error: boom"},
            {"ok": True, "status": "unsuccessful"},
            {"ok": True, "status": "rejected"},
            {"ok": True, "status": "pending"},
            {"ok": True, "status": "not-done"},
            {"ok": 0.0},
            {"ok": "failed"},
            {"ok": True, "done": False},
            {"ok": True, "complete": "false"},
            {"ok": True, "errors": ["boom"]},
            {"ok": True, "error": {"message": "boom"}},
            {"ok": True, "error": 1},
            {"ok": True, "failure": "boom"},
            {"ok": True, "exception": "boom"},
    ):
        assert ef(record) is True, record
    for record in ({"ok": True, "status": "done"},
                   {"ok": True, "status": "error_free"},
                   {"ok": True, "error": ""},
                   {"ok": True, "errors": []},
                   {"status": "completed"}):
        assert ef(record) is False, record


def test_postfix_and_hyphenated_prohibitions():
    from friday.planner._constraints import (
        positive_text, prohibited_categories)
    expected = {
        "compare prices; sending email is forbidden":
            {"communicate"},
        "draft it but sending is not allowed": {"communicate"},
        "write the report, deleting files is prohibited":
            {"delete", "file"},
        "never-ever send that": {"communicate"},
        "do-not email anyone": {"communicate"},
    }
    for text, categories in expected.items():
        assert prohibited_categories(text) == categories, text
    assert positive_text("never-ever send that") == ""
    assert prohibited_categories("send the email") == set()
    assert positive_text("email is allowed, send it") == \
        "email is allowed send it"


# --- deliberation -----------------------------------------------------------


def test_decision_point_caps_duplicates_and_straddle():
    from friday.deliberation.decision_point import DecisionPoint
    # Over-cap sets keep a sentinel past 128 so gates ask instead
    # of resolving among silently truncated survivors.
    assert len(DecisionPoint(
        decision_id="d",
        options=[f"o{i}" for i in range(200)]).options) == 129
    assert len(DecisionPoint(
        decision_id="d", options=["a"],
        candidates=[{"v": i} for i in range(200)]).candidates) == 129
    assert DecisionPoint(
        decision_id="d", options=["a", "a", "b"]).options == ("a", "b")
    dp = DecisionPoint(decision_id="d", options=["a"], metadata={
        "note": "x" * 250 + " " + SECRET})
    assert "sk-" not in str(dp.to_dict()["metadata"])
    # Metadata keys colliding after cleaning: first wins.
    dp2 = DecisionPoint(decision_id="d", options=["a"], metadata={
        "k" * 200: "first", "k" * 200 + "x": "second"})
    assert list(dp2.metadata.values()) == ["first"]


def test_candidate_param_key_collision_first_wins():
    from friday.deliberation.candidate import CandidateAction
    c = CandidateAction.build(
        "d", "cap", "g", ["b"],
        params={"a" * 200: 1, "a" * 200 + "b": 2})
    assert list(c.params.values()) == [1]


def test_preference_failed_candidate_never_applied():
    from friday.deliberation import preference_resolver as pr
    from friday.deliberation.decision_point import DecisionPoint
    item = SimpleNamespace(
        metadata={"value": "chrome", "confidence": 1.0,
                  "status": "failed", "superseded": True},
        timestamp=time.time())
    dp = DecisionPoint(decision_id="browser", options=["chrome"],
                       risk=0.0, reversible=True)
    resolver = pr.PreferenceResolver()
    resolver._preference_memory = SimpleNamespace(
        retrieve=lambda key, top_k=5: [item],
        get=lambda key: None,
        record_preference=lambda **kw: None)
    result = resolver.resolve_sync(dp)
    assert result["autonomous"] is False
    assert result["chosen_option"] == ""
    # Negated context scope is not a match.
    dp2 = DecisionPoint(decision_id="browser", goal_context="work",
                        options=["chrome"], risk=0.0, reversible=True)
    assert resolver._context_match_score(
        dp2, {"context_scope": "never for work, only personal"}) == 0.1
    assert resolver._context_match_score(
        dp2, {"context_scope": "for work"}) > 0.1


def test_preference_clean_text_redacts_before_truncate():
    from friday.deliberation import preference_resolver as pr
    assert "sk-" not in pr._clean_text("x" * 506 + " " + SECRET)
    assert SECRET not in pr._clean_text("key " + SECRET)


# --- escalation -------------------------------------------------------------

def test_escalation_redact_straddle_and_to_dict_secrets():
    from friday.escalation.core import Assessment, Verification, redact
    assert "sk-" not in redact("x" * 199995 + " " + SECRET + " tail")
    assert SECRET not in Assessment(True, "key " + SECRET).to_dict()["reason"]
    assert SECRET not in str(
        Verification(True, 1.0, ["key " + SECRET]).to_dict())
    # Corrupt reasons container must not crash or iterate chars.
    v = Verification(True, 1.0, ["ok"])
    v.reasons = 123
    assert v.to_dict()["reasons"] == []


def test_escalation_packet_to_dict_cleaned_copy():
    from friday.escalation.core import EscalationRequest, build_packet
    packet = build_packet(
        EscalationRequest(goal="do thing", kind="general"), "claude")
    packet.prompt = "leak " + SECRET
    out = packet.to_dict()
    assert SECRET not in out["prompt"]
    out["dropped"].append("mutated")
    assert packet.dropped == []


def test_escalation_verify_explicit_failure_and_duplicates():
    from friday.escalation.core import (
        AdapterResult, EscalationRequest, verify_result)
    req = EscalationRequest(goal="img", kind="image_gen")
    failed = verify_result(req, AdapterResult("ok", artifacts=[
        {"name": "x.png", "size_bytes": 5000,
         "status": "failed", "error": "boom"}]))
    assert failed.ok is False
    dup = verify_result(req, AdapterResult("ok", artifacts=[
        {"name": "x.png", "size_bytes": 5000}] * 3))
    assert dup.ok is True
    assert dup.reasons == ["1 artifact(s) verified"]
    # Duplicate verify terms cannot inflate distinct coverage.
    req2 = EscalationRequest(goal="g", kind="general",
                             verify_terms=["alpha", "alpha", "beta"])
    result = verify_result(
        req2, AdapterResult("ok", text="alpha " + "x" * 100))
    assert result.ok is False


def test_escalation_packet_honest_drops_and_corrupt_item():
    from friday.escalation.core import (
        EscalationRequest, build_packet)
    packet = build_packet(EscalationRequest(
        goal="g", verify_terms=[f"term{i}" for i in range(20)]),
        "claude")
    assert len(packet.verify_terms) == 12
    assert any("verify term" in d for d in packet.dropped)
    packet2 = build_packet(EscalationRequest(
        goal="g", context=[object()]), "claude")
    assert any("corrupt" in d for d in packet2.dropped)


def test_escalation_sync_version_truncation_and_overlong_fact(tmp_path):
    from friday.escalation.core import MemoryBridge
    bridge = MemoryBridge(tmp_path)
    bad = bridge.import_sync({"version": 999, "facts": [
        {"subject": "s", "predicate": "p", "value": "v"}]})
    assert bad["added"] == 0 and "rejected" in bad
    many = bridge.import_sync({"version": 1, "facts": [
        {"subject": f"s{i}", "predicate": "p", "value": "v"}
        for i in range(505)]})
    assert many["added"] == 500
    assert many["truncated"] == 5
    assert bridge.export_sync()["truncated"] is False
    overlong = bridge.add_fact("s", "p", "v" * 1001, source="test")
    assert overlong["status"] == "rejected"
    assert bridge.ledger(service=["x"]) == []
    assert bridge.facts(subject=["x"]) == []


