"""Audit-fixes46 panelapi holdouts: smallest-residual defects.

Fakes/TestClient-free unit probes only; no network/browser/mic.
Approvals uncapped, voice gate semantics preserved.
"""
from types import SimpleNamespace as NS

import pytest

SECRET_KEYS = (
    "api-key", "access-key", "signingKey", "encryption_key",
    "masterKey", "verificationCode", "recovery_code",
    "resetCode", "securityCode", "mfaCode", "passkey",
    "seedPhrase", "mnemonic", "idToken", "token",
    "client_secret", "totpCode", "backupCode",
)
VALUE = "plainvalue123"


def test_json_safe_secret_key_variants_redacted():
    from friday.api.dependencies import json_safe_bounded
    out = json_safe_bounded({k: VALUE for k in SECRET_KEYS} | {
        "author": "someone", "pinned": True,
        "verification_status": "done", "token_count": 3})
    for key in SECRET_KEYS:
        assert out[key] == "[redacted]", key
    assert out["author"] == "someone"
    assert out["pinned"] is True
    assert out["verification_status"] == "done"


def test_memory_metadata_secret_key_variants_redacted():
    from friday.api.schemas.memory import MemoryEntrySchema
    entry = MemoryEntrySchema(
        content="x", tier="semantic", timestamp=1.0,
        metadata={k: VALUE for k in SECRET_KEYS} | {
            "author": "someone"})
    for key in SECRET_KEYS:
        assert entry.metadata[key] == "[redacted]", key
    assert entry.metadata["author"] == "someone"


def test_memory_metadata_truncation_is_honest():
    from friday.api.schemas.memory import MemoryEntrySchema
    entry = MemoryEntrySchema(
        content="x", tier="semantic", timestamp=1.0,
        metadata={f"k{i}": i for i in range(80)})
    assert entry.metadata["..."] == "16 more keys truncated"
    assert len(entry.metadata) == 65
    assert entry.metadata["k63"] == 63.0
    assert "k64" not in entry.metadata


def test_strip_secrets_secret_key_variants_dropped():
    from friday.profile.store import _strip_secrets
    out = _strip_secrets({k: VALUE for k in SECRET_KEYS} | {
        "author": "a", "nested": {"signing-key": VALUE,
                                  "keep": 3}})
    assert out == {"author": "a", "nested": {"keep": 3}}


def test_panel_task_evidence_secret_key_variants_redacted():
    from friday.api.routes.panel import PanelTask
    task = PanelTask("t1", "goal")
    task.evidence = {k: VALUE for k in SECRET_KEYS} | {
        "author": "someone", "ssn": "123", "iban": "DE00",
        "jwt": "abc", "apiKey": VALUE}
    out = task.to_dict()["evidence"]
    for key in SECRET_KEYS + ("ssn", "iban", "jwt", "apiKey"):
        assert out[key] == "[redacted]", key
    assert out["author"] == "someone"


def test_approval_and_task_to_dict_huge_int_mutation():
    from friday.api.routes.panel import Approval, PanelTask
    approval = Approval("a1", "browser", "open x")
    approval.amount = 10 ** 400
    approval.created_at = 10 ** 400
    approval.expires_at = -(10 ** 400)
    out = approval.to_dict()
    assert out["amount"] is None
    assert out["created_at"] == 0.0
    assert out["expires_at"] == 0.0
    task = PanelTask("t1", "goal")
    task.created_at = 10 ** 400
    assert task.to_dict()["created_at"] == 0.0


def test_approvals_snapshot_huge_expiry_expires_not_crashes():
    from friday.api.routes.panel import Approval, PanelState
    panel = NS(approvals={}, _inbox_lock=None)
    import threading
    panel._inbox_lock = threading.RLock()
    approval = Approval("a1", "browser", "open x")
    approval.expires_at = 10 ** 400
    panel.approvals = {"a1": approval}
    rows = PanelState._approvals_snapshot(panel)
    assert rows[0].status == "expired"


def test_begin_task_unknown_kill_or_paused_never_runs():
    from friday.api.routes.panel import PanelTask, _begin_task_execution
    for panel, expected in (
            (NS(kill=None, paused=False), "killed"),
            (NS(kill=NS(tripped="false"), paused=False),
             "killed"),
            (NS(kill=NS(tripped=False), paused="false"),
             "paused"),
            (NS(kill=NS(tripped=False), paused=None),
             "paused")):
        task = PanelTask("t1", "goal")
        assert _begin_task_execution(panel, task) == \
            expected, panel
        assert task.status == (
            "killed" if expected == "killed" else "queued")
    task = PanelTask("t1", "goal")
    assert _begin_task_execution(
        NS(kill=NS(tripped=False), paused=False), task) == "run"


def test_decide_unknown_kill_blocks_execute_not_deny(tmp_path):
    from fastapi import HTTPException
    from friday.api.routes.panel import (
        Approval, PanelState, _decide_approval)
    from friday.profile import Profile, ProfileStore
    panel = PanelState(profile=Profile(user_name="T"),
                       store=ProfileStore(tmp_path))
    approval = Approval("a1", "browser", "open x")
    panel.approvals = {"a1": approval}
    panel.kill = NS(tripped="false")
    with pytest.raises(HTTPException) as exc:
        _decide_approval(panel, NS(bridge=None), "a1", "once")
    assert exc.value.status_code == 409
    assert approval.status == "pending"
    out = _decide_approval(panel, NS(bridge=None), "a1", "deny")
    assert out["approval"]["status"] == "denied"


def test_legacy_refusal_corrupt_kill_pinned_preserved():
    # Canonical kill (gaps-voicekill): corrupt kill state
    # fails closed on every lane, including this bridge lane
    # (supersedes the fixes37 pin that let unknown state run
    # here).  Corrupt paused spellings still do not refuse.
    from friday.api.singular import legacy_command_refusal
    panel = NS(kill=NS(tripped="false"), paused="false",
               daemon=NS(paused=1))
    assert legacy_command_refusal(
        NS(panel=panel), "open x") == (
        "kill switch state is unknown; legacy "
        "command lane refused")
    panel = NS(kill=NS(tripped=True), paused=False, daemon=None)
    assert legacy_command_refusal(
        NS(panel=panel), "open x") == (
        "kill switch is tripped; legacy command lane "
        "refused (reset it in the panel/conversation)")


def test_bridge_non_done_status_and_false_forms_not_ok():
    from friday.api.singular import execute_text
    for extra in ({"status": "queued"}, {"status": "partial"},
                  {"status": "unknown"}, {"success": "false"},
                  {"ok": "false"}, {"ok": 0},
                  {"action_result": NS(ok=True,
                                       verified="false")}):
        result = NS(response="did", handled=True, error=None,
                    **extra)
        ctx = NS(panel=None, panel_injected=False,
                 bridge=NS(process=lambda **k: result))
        out = execute_text(ctx, "open x")
        assert out["ok"] is False, extra
    # No status at all + handled: legacy bridge, pinned ok.
    result = NS(response="did", handled=True, error=None)
    ctx = NS(panel=None, panel_injected=False,
             bridge=NS(process=lambda **k: result))
    assert execute_text(ctx, "open x")["ok"] is True


def test_conversation_done_verified_false_string_not_ok():
    from friday.api.singular import execute_text
    ctx = NS(panel=NS(conversation=NS(handle=lambda *a, **k: {
        "status": "done", "answer": "x", "verified": "false"})),
        panel_injected=True)
    assert execute_text(ctx, "hi")["ok"] is False


def test_store_refused_unknown_and_false_forms():
    from friday.api.routes.memory import _store_refused
    for ref in ({"status": "unknown"}, {"status": "partial"},
                {"status": "queued"}, {"stored": "false"},
                {"ok": 0}, {"success": "failed"},
                {"error": "boom"}):
        assert _store_refused(ref) is True, ref
    assert _store_refused({"status": "stored"}) is False
    assert _store_refused({"ok": True}) is False
    assert _store_refused(None) is False  # void backend, pinned


def test_fastpath_handler_partial_and_object_failure_shapes():
    from friday.profile.fastpath import _handler_failed
    for out in ({"status": "partial"}, {"status": "queued"},
                {"status": "pending"}, {"ok": 0},
                {"verified": "false"},
                NS(status="failed"), NS(error="boom"),
                NS(ok="false")):
        assert _handler_failed(out) is True, out
    assert _handler_failed({"status": "done"}) is False
    assert _handler_failed(None) is False


def test_panel_request_mutation_after_validation_refused():
    from pydantic import ValidationError
    from friday.api.routes.panel import (
        MemoryImportImport, ProfileImport, SignInRun,
        VoiceDownload)
    req = MemoryImportImport(consent=False)
    with pytest.raises(ValidationError):
        req.consent = "yes"
    assert req.consent is False
    req = VoiceDownload(consent=False)
    with pytest.raises(ValidationError):
        req.consent = 1
    req = SignInRun(service="svc", approved=False)
    with pytest.raises(ValidationError):
        req.approved = "yes"
    req = ProfileImport(content="x", overwrite=False)
    with pytest.raises(ValidationError):
        req.overwrite = "yes"


def test_schema_mutation_after_validation_refused():
    from pydantic import ValidationError
    from friday.api.schemas.commands import CommandRequest
    req = CommandRequest(text="hi", speak=False)
    with pytest.raises(ValidationError):
        req.speak = "yes"
    with pytest.raises(ValidationError):
        req.metadata = {"n": float("nan")}
    with pytest.raises(ValidationError):
        req.text = "x" * 5000
