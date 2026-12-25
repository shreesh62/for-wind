"""Audit safety29 holdouts: strict-bool, NaN, fabricated success,
bounds, redaction across safety/escalation/recovery/hardening/
verification/observability/mechanisms/self_awareness. Fakes only."""
import json
import math
import zipfile
from types import SimpleNamespace

import pytest

SECRET = "sk-liveSECRETVALUE123456"


# --------------------------------------------------------------- permission
def test_permission_reversible_string_false_is_irreversible():
    from friday.safety.permission import (Decision, PermissionLevel,
                                          PermissionManager, PermissionRequest,
                                          TrustZone)
    v = PermissionManager().evaluate(PermissionRequest(
        "x", PermissionLevel.MODIFICATION, TrustZone.RESTRICTED,
        reversible="false", confidence=0.1))
    assert v.decision is Decision.CONFIRM


def test_permission_nan_confidence_irreversible_confirms():
    from friday.safety.permission import (Decision, PermissionLevel,
                                          PermissionManager, PermissionRequest,
                                          TrustZone)
    for conf in (math.nan, math.inf, True, "0.99", None):
        v = PermissionManager().evaluate(PermissionRequest(
            "x", PermissionLevel.MODIFICATION, TrustZone.RESTRICTED,
            reversible=False, confidence=conf))
        assert v.decision is Decision.CONFIRM, conf


def test_permission_unknown_level_and_zone_fail_closed():
    from friday.safety.permission import (Decision, PermissionManager,
                                          PermissionRequest)
    v = PermissionManager().evaluate(PermissionRequest(
        "x", 0, "somewhere-unknown", reversible=True, confidence=1.0))
    assert v.decision in (Decision.CONFIRM, Decision.DENY)


def test_permission_policy_nan_floor_and_mutable_sets():
    from friday.safety.permission import (Decision, PermissionLevel,
                                          PermissionManager, PermissionRequest,
                                          TrustZone)
    from friday.safety.policy import SafetyPolicy
    pol = SafetyPolicy(confirm_levels={PermissionLevel.MODIFICATION},
                       forbidden_levels=set(),
                       irreversible_confidence_floor=math.nan)
    with pytest.raises(AttributeError):
        pol.confirm_levels.add(PermissionLevel.OBSERVATION)
    v = PermissionManager(policy=pol).evaluate(PermissionRequest(
        "x", PermissionLevel.OBSERVATION, TrustZone.TRUSTED,
        reversible=False, confidence=0.0))
    assert v.decision is Decision.CONFIRM  # sane floor, not NaN bypass


def test_permission_event_missing_level_never_grants():
    from friday.safety.permission import PermissionManager
    mgr = PermissionManager()
    emitted = []
    mgr._kernel = SimpleNamespace(
        subscribe=lambda *a: None,
        health=lambda: {"tick": 1},
        publish_event=lambda e: emitted.append(e))
    mgr._on_action_requested(SimpleNamespace(payload={"action": "do thing"}))
    assert emitted and emitted[0].event_type == "permission.denied"


def test_permission_event_string_false_reversible_and_nan():
    from friday.safety.permission import PermissionManager
    mgr = PermissionManager()
    emitted = []
    mgr._kernel = SimpleNamespace(
        subscribe=lambda *a: None, health=lambda: {"tick": -5},
        publish_event=lambda e: emitted.append(e))
    mgr._on_action_requested(SimpleNamespace(payload={
        "action": "mod", "level": 2, "trust_zone": "restricted",
        "reversible": "false", "confidence": "nan"}))
    assert emitted[0].event_type == "permission.denied"
    assert emitted[0].logical_time >= 1


# --------------------------------------------------------------- action gate
def test_action_gate_approval_string_false_and_one_not_approved():
    from friday.safety.action_gate import ActionGate
    for answer in ("false", 1, "yes", None):
        gate = ActionGate(approval_fn=lambda preview, a=answer: a)
        assert gate.authorize("delete_file", "x").allowed is False, answer


def test_action_gate_unknown_verdict_never_approved(monkeypatch):
    from friday.safety.action_gate import ActionGate
    gate = ActionGate(approval_fn=lambda preview: True)
    gate._manager = SimpleNamespace(evaluate=lambda req: SimpleNamespace(
        decision="weird", level=req.level, reason="???"))
    assert gate.authorize("delete_file", "x").allowed is False


def test_action_gate_nan_confidence_and_bad_capability_never_raise():
    from friday.safety.action_gate import ActionGate
    gate = ActionGate()
    assert gate.authorize("write_file", "x",
                          confidence=math.nan).allowed is False
    class Boom:
        @property
        def value(self):
            raise RuntimeError(SECRET)
    d = gate.authorize(Boom(), "x")
    assert d.allowed is False and SECRET not in d.reason


# --------------------------------------------------------------- vault
def test_vault_rejects_unbounded_and_nonstring(monkeypatch):
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    from friday.safety.vault import SecretVault
    v = SecretVault()
    with pytest.raises((ValueError, TypeError)):
        v.set("k" * 5000, "value")
    with pytest.raises((ValueError, TypeError)):
        v.set("ok", 12345)
    with pytest.raises((ValueError, TypeError)):
        v.set("", "value")
    for i in range(600):
        try:
            v.set(f"key{i}", "v")
        except (ValueError, TypeError):
            break
    assert len(v.keys()) <= 512


def test_vault_key_name_not_echoed_in_error(monkeypatch):
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    from friday.safety.vault import SecretVault
    v = SecretVault()
    v._backend = "keyring"
    v._keyring = SimpleNamespace(
        set_password=lambda *a: (_ for _ in ()).throw(
            RuntimeError(SECRET)),
        get_password=lambda *a: None)
    v.set(SECRET, "value")
    assert SECRET not in v.last_error and len(v.last_error) <= 300


# --------------------------------------------------------------- frozen gates
def test_frozen_scope_string_false_not_authorized():
    from friday.safety.frozen_gates import PlannedAction, Scope, classify_v13
    r = classify_v13(PlannedAction("select", "insurance addon"),
                     Scope(authorized_extras="false"))
    assert not r.allowed
    r = classify_v13(PlannedAction("click", "Pay now", kind="UI"))
    assert not r.allowed
    r = classify_v13(PlannedAction("click", "Pay now", kind="mystery"))
    assert not r.allowed


def test_frozen_scope_from_goal_negation():
    from friday.safety.frozen_gates import scope_from_goal
    s = scope_from_goal("do not use defaults and don't add extras")
    assert s.defaults_authorized is False
    assert s.authorized_extras is False


# --------------------------------------------------------------- web fetch
def test_web_fetch_allow_loopback_string_false_refused():
    from friday.safety.web_fetch import SSRFRefusal, resolve_validated
    for val in ("false", 1, "yes"):
        with pytest.raises(SSRFRefusal):
            resolve_validated("127.0.0.1", 80, allow_loopback=val)


def test_web_fetch_caps_sanitised():
    from friday.safety.web_fetch import pinned_fetch
    with pytest.raises((ValueError, TypeError)):
        pinned_fetch("GET", "https://example.com", max_bytes=10 ** 12,
                     resolver=lambda *a, **k: [])
    with pytest.raises((ValueError, TypeError)):
        pinned_fetch("GET", "https://example.com", timeout=math.inf,
                     resolver=lambda *a, **k: [])
    with pytest.raises((ValueError, TypeError)):
        pinned_fetch("GET", "https://example.com",
                     max_bytes=math.nan,
                     resolver=lambda *a, **k: [])


def test_web_fetch_capped_read_fake_stream_cannot_exceed_cap():
    # capped_read retired (suite68); read_capped_stream is
    # the live capped judge and slices greedy chunks.
    from friday.safety.web_fetch import read_capped_stream
    text, truncated = read_capped_stream(
        [b"x" * 100000], cap=100)
    assert len(text) <= 100 and truncated is True


def test_web_fetch_resolved_private_empty_answer_not_clean():
    from friday.safety.web_fetch import resolved_private_refusal
    refusal = resolved_private_refusal(
        "https://example.com", resolver=lambda *a, **k: [])
    assert refusal


def test_web_fetch_gzip_truncated_stream_not_complete():
    import zlib
    from friday.safety.web_fetch import FetchError, read_capped_stream
    comp = zlib.compressobj(9, zlib.DEFLATED, 31)
    data = comp.compress(b"hello world" * 100) + comp.flush()
    with pytest.raises(FetchError):
        read_capped_stream([data[:len(data) // 2]], encoding="gzip",
                           cap=100000)


def test_web_fetch_url_userinfo_empty_and_huge():
    from friday.safety.web_fetch import literal_ssrf_refusal
    assert literal_ssrf_refusal("https://@example.com/")
    assert literal_ssrf_refusal("https://example.com/" + "a" * 20000)


# --------------------------------------------------------------- escalation
def test_escalation_user_forced_string_false():
    from friday.escalation.core import EscalationRequest, assess
    a = assess(EscalationRequest(goal="hi", difficulty=10,
                                 user_forced="false"))
    assert a.escalate is False


def test_escalation_own_flags_string_false_and_nan_scores():
    from friday.escalation.core import (EscalationRequest, OwnCapabilities,
                                        assess)
    own = OwnCapabilities(image_gen="false", local_available="false",
                          cloud_available="false", reasoning_score=math.nan)
    a = assess(EscalationRequest(goal="draw", kind="image_gen",
                                 difficulty=50), own)
    assert a.escalate is True  # no own image gen
    with pytest.raises(ValueError):
        assess(EscalationRequest(goal="x", deadline_s=math.inf))


def test_escalation_allow_personal_string_false():
    from friday.escalation.core import (ContextItem, EscalationRequest,
                                        build_packet)
    req = EscalationRequest(goal="summarise", sensitivity="personal",
                            context=[ContextItem(
                                "note", "my private diary entry here",
                                sensitivity="personal")])
    packet = build_packet(req, "claude", allow_personal="false")
    assert "diary" not in packet.prompt


def test_escalation_redact_bearer_jwt_and_url_token():
    from friday.escalation.core import leak_scan, redact
    text = ("Authorization: Bearer abcdefghijklmnop "
            "https://x.test/?token=supersecretvalue "
            "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signaturepart")
    out = redact(text)
    assert "abcdefghijklmnop" not in out
    assert "supersecretvalue" not in out
    assert "eyJhbGciOiJIUzI1NiJ9" not in out
    assert leak_scan(text)


def test_escalation_verify_artifact_fake_size():
    from friday.escalation.core import (AdapterResult, EscalationRequest,
                                        verify_result)
    req = EscalationRequest(goal="draw", kind="image_gen")
    for size in ("99999", True, math.nan, None):
        v = verify_result(req, AdapterResult(
            "ok", artifacts=[{"name": "x.png", "size_bytes": size}]))
        assert v.ok is False, size
    v = verify_result(req, AdapterResult(
        "ok", artifacts=["not-a-dict", None]))
    assert v.ok is False


def test_escalation_memory_bridge_bounds_and_redaction(tmp_path):
    from friday.escalation.core import MemoryBridge
    bridge = MemoryBridge(tmp_path)
    bridge.record("claude", "code", "goal", "hash", "ok",
                  conversation_ref=SECRET, detail=f"password is {SECRET}")
    rows = bridge.ledger(limit=-1)
    assert len(rows) <= 200
    assert SECRET not in json.dumps(rows)
    bridge.add_fact(SECRET, "is", "value", source=SECRET,
                    provenance=SECRET)
    assert SECRET not in json.dumps(bridge.facts())
    assert len(bridge.shared_context(limit=-1)) == 0


def test_escalation_cli_detail_redacted():
    from friday.escalation.core import CliDelegationAdapter, PromptPacket
    adapter = CliDelegationAdapter(
        runner=lambda cmd, prompt, deadline: (f"failed {SECRET}", 1),
        which=lambda name: "/bin/true")
    packet = PromptPacket("claude", "hi", "hi", "general", "", [], [], [],
                          "hash")
    result = adapter.submit(packet, deadline_s=5)
    assert SECRET not in result.detail


# --------------------------------------------------------------- recovery
def test_recovery_reversible_string_false_and_nan_competence():
    from friday.recovery.engine import RecoveryEngine, RecoveryLevel
    from friday.verification.evidence_law import ExecutionEvidence
    plan = RecoveryEngine().recover(
        goal_id="g1", requirement="research sources",
        evidence=ExecutionEvidence(), reversible="false",
        competence=math.nan)
    assert plan.reversible is False
    assert plan.chosen is None
    assert plan.level is RecoveryLevel.HUMAN


def test_recovery_event_satisfied_string_false_recovers():
    from friday.recovery.engine import RecoveryEngine
    engine = RecoveryEngine()
    emitted = []
    engine._kernel = SimpleNamespace(
        subscribe=lambda *a: None, health=lambda: {"tick": -3},
        publish_event=lambda e: emitted.append(e))
    engine._on_verification(SimpleNamespace(payload={
        "satisfied": "false", "goal_id": "g", "requirement": "research",
        "reversible": "false", "competence": "nan"}))
    assert emitted and emitted[0].logical_time >= 1
    assert emitted[0].payload["reversible"] is False


# --------------------------------------------------------------- hardening
def test_hardening_latency_unknown_op_and_nan():
    from friday.hardening.core import LatencyBudgets
    budgets = LatencyBudgets(fastpath_ms=math.nan)
    assert budgets.check("nonexistent", 1.0)["ok"] is False
    assert budgets.check("fastpath", 1.0)["ok"] is False
    assert budgets.check("fastpath", -5.0)["ok"] is False
    assert budgets.check_idle(-1.0, 10.0)["ok"] is False


def test_hardening_offline_drill_string_false():
    from friday.hardening.core import offline_drill
    result = offline_drill(local_model="false", queue_available="false")
    works = {c["capability"]: c["works"] for c in result["checks"]}
    assert works["local model reasoning"] is False


def _make_zip(path, members):
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)


def test_hardening_doctor_string_false_facts():
    from friday.hardening.doctor import doctor_report
    report = doctor_report(
        bind_host="0.0.0.0", auth_enabled="false",
        telemetry_enabled=False, toggles={"browser": "false"},
        installer_signed="false", install={"kind": "installer"},
        kill_tripped=False, offline_drill_enabled=False,
        abilities={"rejected": {"x": "y"}}, background=[{"feasible": True}])
    checks = {c["name"]: c for c in report["checks"]}
    assert checks["bind"]["status"] == "fail"
    assert checks["auth"]["status"] == "fail"
    assert "browser" not in checks["toggles"]["detail"]
    assert checks["installer_signing"]["status"] != "ok"


def test_hardening_doctor_voice_hash_string_false():
    from friday.hardening.doctor import doctor_report
    report = doctor_report(
        toggles={}, offline_drill_enabled=False,
        voice_models=[{"id": "m", "status": "installed",
                       "hash_verified": "false"}],
        abilities={"rejected": {"x": 1}}, background=[{"feasible": True}])
    check = [c for c in report["checks"]
             if c["name"] == "voice_models"][0]
    assert "match their pinned checksums" not in check["detail"]


def test_hardening_import_health_bounds_and_redaction():
    from friday.hardening.import_health import check_import_health
    result = check_import_health(modules="os", workers=True,
                                 timeout_s=math.nan)
    # A bare string is one module name, not iterable chars.
    assert result["total"] == 1


# --------------------------------------------------------------- verification
def test_evidence_collect_string_false_diff():
    from friday.verification.evidence import collect_evidence
    def state():
        return SimpleNamespace(
            state_hash="a", active_window=None, browser_url="",
            ui_elements=[], ocr_regions=[], browser_elements=[],
            diff_from=lambda before: {"hash_changed": "false",
                                      "window_changed": 1})
    ev = collect_evidence(state(), state())
    assert ev.state_changed is False and ev.window_changed is False


def test_evidence_law_unknown_kind_and_bool_value_not_real():
    from friday.verification.evidence_law import EvidenceArtifact
    assert EvidenceArtifact(kind="mystery", detail="done").is_real is False
    from friday.verification.evidence_law import EvidenceKind
    assert EvidenceArtifact(kind=EvidenceKind.FILE_ARTIFACT,
                            value=True).is_real is False
    assert EvidenceArtifact(kind=EvidenceKind.FILE_ARTIFACT,
                            value=math.inf).is_real is False


def test_evidence_law_artifacts_capped():
    from friday.verification.evidence_law import ExecutionEvidence
    ev = ExecutionEvidence()
    for i in range(2000):
        ev.add_gathered_info(f"some gathered text {i}")
    assert len(ev.artifacts) <= 1000


def test_publisher_satisfied_string_false():
    from friday.verification.publisher import VerificationEventPublisher
    emitted = []
    kernel = SimpleNamespace(health=lambda: {"tick": -2},
                             publish_event=lambda e: emitted.append(e))
    pub = VerificationEventPublisher(kernel)
    assert pub.publish_verdict(goal_id="g", requirement="r",
                               satisfied="false", reversible="false",
                               competence=math.nan) is True
    payload = emitted[0].payload
    assert payload["satisfied"] is False
    assert payload["reversible"] is False
    assert payload["competence"] == 0.0
    assert emitted[0].logical_time >= 1


def test_failure_payload_sanitised_and_redacted():
    from friday.verification.failure import (FailureDomain, Severity,
                                             StructuredFailure)
    failure = StructuredFailure(
        domain=FailureDomain.EXECUTION, severity=Severity.HIGH,
        category="x", message=f"password is {SECRET}",
        confidence=math.nan, recoverable="false",
        evidence={"note": SECRET})
    payload = failure.to_payload()
    assert payload["recoverable"] is False
    assert payload["confidence"] == 0.0
    assert SECRET not in json.dumps(payload)


def test_verifier_wrong_url_not_verified_and_no_secret_echo():
    from friday.verification.verifier import ActionVerifier, VerificationVerdict
    evidence = SimpleNamespace(url_changed=True, window_changed=False)
    after = SimpleNamespace(
        browser_url=f"https://other.test/?token={SECRET}",
        active_window=None)
    result = ActionVerifier()._verify_navigate(
        "https://expected.test/page", SimpleNamespace(), after, evidence,
        {"url": "https://expected.test/page"})
    assert result.verdict is not VerificationVerdict.VERIFIED
    assert SECRET not in result.reason


def test_verifier_typed_secret_not_echoed_and_absent_not_verified():
    from friday.verification.verifier import ActionVerifier, VerificationVerdict
    evidence = SimpleNamespace(focus_changed=True, state_changed=True)
    after = SimpleNamespace(contains_text=lambda text: False)
    result = ActionVerifier()._verify_type(
        "password field", SimpleNamespace(), after, evidence,
        {"typed_text": SECRET})
    assert result.verdict is not VerificationVerdict.VERIFIED
    assert SECRET not in result.reason


def test_screenshot_result_string_false_not_real():
    from friday.verification.screenshot_evidence import ScreenshotResult
    assert ScreenshotResult(captured="false", size=100,
                            sha256="abc").is_real is False
    assert ScreenshotResult(captured=True, size=True,
                            sha256="x" * 64).is_real is False
    assert ScreenshotResult(captured=True, size=100, sha256="nothex",
                            stale_duplicate="false").is_real is False


def test_screenshot_sweep_dry_run_string_and_nan_now(tmp_path):
    from friday.verification.screenshot_evidence import sweep_evidence
    (tmp_path / ".jarvis-evidence").write_text("jarvis evidence\n", encoding="utf-8")
    old = tmp_path / "1000000000000_0123456789abcdef_screen.png"
    old.write_bytes(b"png")
    result = sweep_evidence(tmp_path, dry_run=False, now=math.inf)
    # Invalid now must not delete; string dry_run is not consent to delete.
    assert old.exists()
    assert result["deleted"] == 0


def test_blocked_page_huge_and_encoded():
    from friday.verification.screenshot_evidence import blocked_reason
    assert blocked_reason("x" * 100000, "https://e.test/%63aptcha")
    assert blocked_reason(None, None, None) == ""


# --------------------------------------------------------------- observability
def test_failure_log_satisfied_string_false_logged_and_redacted():
    from friday.observability.failure_log import FailureLogSubscriber
    records = []
    logger = SimpleNamespace(
        log=lambda level, msg, *a, **k: records.append((msg, a, k)))
    sub = FailureLogSubscriber(logger=logger)
    sub._on_event(SimpleNamespace(
        event_type="verification.completed", source="v",
        correlation_id="", logical_time=1,
        payload={"satisfied": "false",
                 "requirement": f"password is {SECRET}" + "x" * 5000,
                 "goal_id": "g"}))
    assert records
    assert SECRET not in json.dumps(records, default=str)
    assert len(json.dumps(records, default=str)) < 2000


# --------------------------------------------------------------- mechanisms
def test_mechanisms_replay_ok_string_false_and_status_override():
    from friday.mechanisms import ObserveCache
    cache = ObserveCache()
    cache.observe("goal", "snapshot text", [{"action": "click"}])
    result = cache.replay(
        "goal", "snapshot text",
        execute=lambda steps: {"ok": "false", "status": "done"})
    assert result["status"] == "replayed"
    routine = cache._cache["goal"]
    assert routine.successes == 0


def test_mechanisms_toolkit_unknown_mode_and_string_toggle():
    from friday.mechanisms import toolkit_for
    result = toolkit_for("mystery", toggles={"browser": "false"})
    assert result["mode"] != "operator" or "credentials" not in result["tools"]
    result = toolkit_for("operator", toggles={"browser": "false"})
    assert "browser" not in result["tools"]


def test_mechanisms_spoken_only_redacts_and_bounds():
    from friday.mechanisms import spoken_only
    out = spoken_only(f"the password is {SECRET} ok", max_chars=math.nan)
    assert SECRET not in out and len(out) <= 600


def test_mechanisms_security_audit_string_false():
    from friday.mechanisms import security_audit
    result = security_audit(
        settings={"payments.exact_approval": "false"},
        toggles={"shopping_payments": "true"},
        providers=[{"id": "nvidia", "privacy": "PUBLIC_ONLY"}])
    assert result["ok"] is False
    result = security_audit(settings={}, toggles={"shopping_payments": True},
                            providers=[])
    assert result["ok"] is False  # missing exact-approval is unknown


def test_mechanisms_ledger_redacts_task_and_verify_missing_hash(tmp_path):
    from friday.mechanisms import TaskLedger
    ledger = TaskLedger(tmp_path / "ledger.jsonl")
    entry = ledger.record(SECRET, "done", "ok")
    assert SECRET not in json.dumps(entry)
    (tmp_path / "ledger.jsonl").write_text(
        json.dumps({"prev": "", "task": "x"}) + "\n", encoding="utf-8")
    assert ledger.verify() is False
    assert ledger.entries(limit=math.nan) is not None


def test_mechanisms_exact_approval_binding_no_delimiter_collision():
    from friday.mechanisms import exact_approval_binding
    assert exact_approval_binding("a|1", 2, "") != \
        exact_approval_binding("a", 1, "2|")
    assert exact_approval_binding("pay", math.nan) != \
        exact_approval_binding("pay", None)


def test_mechanisms_heartbeat_tick_status_and_error_redacted():
    from friday.mechanisms import Heartbeat
    beat = Heartbeat(lambda: {"status": "done"})
    assert beat.beat()["status"] == "ok"
    def boom():
        raise RuntimeError(SECRET)
    beat2 = Heartbeat(boom)
    with pytest.raises(RuntimeError):
        beat2.beat()
    assert SECRET not in beat2.last_error


# --------------------------------------------------------------- self awareness
def test_self_awareness_string_false_not_ready():
    from friday.self_awareness import capability_registry
    reg = capability_registry(
        surface_attached="false",
        wiring={"voice_ready": "false", "cloud_configured": "false",
                "escalation_lane": False, "repair": "false"})
    ready = {c["id"]: c["ready"] for c in reg["capabilities"]}
    assert ready["browser"] is False and ready["voice"] is False
    assert ready["cloud_queue"] is False and ready["escalation"] is False
    assert reg["surface_attached"] is False


def test_self_awareness_now_sanity_and_memory_bounds():
    from friday.self_awareness import decide
    for now in (math.nan, math.inf, -10 ** 12, 0):
        d = decide("what time is it", now=now)
        assert d.mode == "answer" and d.answer
    memory = SimpleNamespace(list_items=lambda *a, **k: [
        {"text": SECRET + "x" * 5000}])
    d = decide("what do you remember about me", memory=memory)
    assert len(d.answer) < 2000
