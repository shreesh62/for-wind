"""Audit-fixes53 panelapi holdouts: final residual sweep.

Fakes/TestClient only; no network/browser/mic/Windows.
Approvals uncapped, voice off semantics preserved, legacy
worldstate not revived, deny/display unaffected by unknown
governance.
"""
import json
from types import SimpleNamespace as NS

import pytest

VALUE = "plainvalue123"
H = {"X-API-Key": "testkey123"}


def _panel_client(tmp_path):
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.profile import Profile, ProfileStore
    panel = PanelState(profile=Profile(user_name="T"),
                       store=ProfileStore(tmp_path))
    app = create_jarvis_api(panel=panel, api_key="testkey123")
    return panel, TestClient(app, raise_server_exceptions=False)


def test_secret_key_uppercase_homoglyph_and_new_pairs():
    from friday.api.dependencies import json_safe_bounded, secret_key_name
    keys = ("PАSSWORD", "РАSSWORD", "PASSWΟRD",
            "decryption_key", "recovery_key", "security_key",
            "backup_key", "license_key", "ssh_key",
            "hmac_key", "restore_code", "confirmation_code",
            "activation_code", "decryptionKey", "recoveryKey")
    for key in keys:
        assert secret_key_name(key) is True, key
    out = json_safe_bounded({k: VALUE for k in keys} | {
        "author": "someone", "keyboard": "qwerty",
        "monkey": "see", "verification_status": "done"})
    for key in keys:
        assert out[key] == "[redacted]", key
    assert out["author"] == "someone"
    assert out["keyboard"] == "qwerty"
    assert out["monkey"] == "see"
    assert out["verification_status"] == "done"
    from friday.profile.store import _strip_secrets
    assert _strip_secrets({k: VALUE for k in keys} | {
        "author": "a"}) == {"author": "a"}


def test_glued_secret_masked_in_metadata_copies():
    from friday.api.dependencies import json_safe_bounded
    from friday.api.schemas.memory import _clean_metadata
    from friday.profile.fastpath import FastResult
    from friday.profile.store import _strip_secrets
    for glued in ("xxxxsk-liveabcdefghijklmnop",
                  "prefixghp_" + "abcdefghijklmnop",
                  "aAKIA" + "IOSFODNN7EXAMPLE"):
        assert "sk-live" not in json.dumps(
            json_safe_bounded({"v": glued}))
        assert "ghp_" not in json.dumps(
            _clean_metadata({"v": glued}))
        assert "AKIA" not in json.dumps(
            _strip_secrets({"v": glued}))
        assert "sk-live" not in json.dumps(
            FastResult(True, "x", {"v": glued}).args)


def test_fastpath_secret_arg_key_variants():
    from friday.profile.fastpath import FastResult
    out = FastResult(True, "x", {
        "sessionId": VALUE, "totp": VALUE,
        "signing_key": VALUE, "otp": VALUE,
        "private_key": VALUE, "author": "a"}).args
    for key in ("sessionId", "totp", "signing_key", "otp",
                "private_key"):
        assert out[key] == "[redacted]", key
    assert out["author"] == "a"


def test_result_contradictory_failure_shapes_not_ok():
    from friday.api.dependencies import result_is_ok
    for extra in ({"failed": True}, {"failure": True},
                  {"refused": True}, {"denied": True},
                  {"cancelled": True}, {"incomplete": True},
                  {"pending": True}, {"partial": "true"},
                  {"truncated": 1}, {"state": "failed"},
                  {"outcome": "failed"}, {"verdict": "denied"},
                  {"done": "no"}, {"success": "0"},
                  {"success": "off"}):
        assert result_is_ok(
            {"ok": True, "status": "done", **extra}) is False, extra
    assert result_is_ok(
        {"ok": True, "status": "done", "failed": False}) is True
    assert result_is_ok({"ok": True}) is True


def test_singular_fastpath_store_sink_contradictory_shapes():
    from friday.api.routes.memory import _store_refused
    from friday.api.singular import execute_text
    from friday.profile.fastpath import _handler_failed
    for extra in ({"failed": True}, {"partial": "true"},
                  {"state": "failed"}, {"done": "no"},
                  {"denied": True}):
        ctx = NS(panel=NS(conversation=NS(
            handle=lambda *a, _e=extra, **k: {
                "status": "done", "answer": "ok", **_e})),
            panel_injected=True, command_slots=None)
        assert execute_text(ctx, "hi")["ok"] is False, extra
        assert _handler_failed(
            {"status": "done", **extra}) is True, extra
        assert _store_refused(
            {"status": "stored", **extra}) is True, extra
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile)
    profile = Profile(user_name="T")
    profile.toggle_levels = {"browser": 3}
    broker = CredentialBroker(profile, InMemoryBackend())
    handle = broker.store("gmail", "u@example.com", VALUE,
                          origin="https://mail.google.com")
    for delivered in ({"failed": True}, {"partial": "true"},
                      {"state": "failed"}, {"done": "no"}):
        assert broker.inject(
            handle, toggle="browser",
            sink=lambda _s, _d=delivered: _d, approved=True,
            origin="https://mail.google.com") is False


def test_governance_property_raising_is_unknown_blocked():
    from friday.api.routes.panel import (
        _execution_block_reason, _kill_blocked, _kill_tripped)

    class Boom:
        @property
        def tripped(self):
            raise RuntimeError("boom")

    class Panel:
        kill = Boom()

        @property
        def paused(self):
            raise RuntimeError("boom2")

    assert _kill_tripped(Panel()) is False
    assert _kill_blocked(Panel()) is True
    assert _execution_block_reason(Panel()) == \
        "kill switch state is unknown; not executing"


def test_unknown_governance_blocks_remaining_execution(tmp_path):
    panel, client = _panel_client(tmp_path)
    panel.kill = NS(tripped="false")
    panel.paused = False
    calls = []
    panel.planner = NS(plan_sync=lambda *a, **k:
                       calls.append("plan") or
                       NS(to_dict=lambda: {"steps": []}))
    panel.recall_context = lambda *a, **k: ""
    panel.router_service.test_key = (
        lambda pid: calls.append("test") or {"ok": True})
    panel.progress.get = lambda i: {"id": i}
    panel.progress.request_resume = (
        lambda i: calls.append("resume") or True)
    panel.downloads.start = (
        lambda specs, consent=None, allow_unverified=None:
        calls.append("download") or {"results": []})
    panel.voice_components = {"files": {}}
    panel.hardening.run_offline_drill = (
        lambda: calls.append("drill") or {})
    posts = [
        ("/api/panel/brain/plan", {"text": "hi"}),
        ("/api/panel/router/providers/x/test", None),
        ("/api/panel/progress/t1/resume", None),
        ("/api/panel/voice/download", {"consent": True}),
        ("/api/panel/voice/download/retry", {"consent": True}),
        ("/api/panel/hardening/offline-drill", None),
        ("/api/panel/memory-import/candidates/f1/review",
         {"decision": "approve"}),
    ]
    for path, payload in posts:
        resp = client.post(path, headers=H, json=payload) \
            if payload is not None else \
            client.post(path, headers=H)
        assert resp.status_code == 409, (path, resp.status_code)
    assert calls == []
    # Reject is the deny lane: not governance-blocked (404/
    # 422 from the empty store, never 409).
    resp = client.post(
        "/api/panel/memory-import/candidates/f1/review",
        headers=H, json={"decision": "reject"})
    assert resp.status_code == 200
    assert resp.json() == {"status": "not_found"}
    # Display/deny unaffected.
    assert client.get("/api/panel/approvals",
                      headers=H).status_code == 200


def test_body_overflow_float_refused_any_content_type(tmp_path):
    _panel, client = _panel_client(tmp_path)
    for body in (b'{"x": 1e999}', b'{"x": -1e999}',
                 b'{"x": [1e400]}'):
        resp = client.post(
            "/api/panel/progress/nope/cancel",
            headers={**H, "Content-Type": "text/plain"},
            content=body)
        assert resp.status_code == 422, body
    resp = client.post("/api/panel/progress/nope/cancel",
                       headers=H)
    assert resp.status_code == 404


def test_profile_import_camel_and_nested_authority_stripped(tmp_path):
    from friday.profile import ProfileStore
    src = tmp_path / "imp.toml"
    src.write_text(
        '[identity]\nuser_name = "Imp"\n[settings]\n'
        '"routerAllowPersonalGemini" = true\n'
        '"cloudQueueEnabled" = true\n'
        '"brainPersonalProvider" = "evil"\n'
        '"voiceListening" = true\n'
        '"voice.speed" = 1.5\n'
        '[settings.router]\nallow_personal_gemini = true\n', encoding="utf-8")
    profile = ProfileStore(tmp_path / "root").import_profile(src)
    assert profile.settings == {"voice.speed": 1.5}
    assert profile.import_stripped


def test_onboarding_snapshot_over_total_and_percent_mismatch(tmp_path):
    from friday.onboarding.jobs import DownloadManager
    manager = DownloadManager(tmp_path)
    manager._job = {
        "id": "1", "status": "running", "attempt": 1,
        "detail": "", "models": [{
            "id": "m", "status": "downloading",
            "bytes_downloaded": 500, "total_bytes": 100,
            "percent": 100.0, "resumable": True, "detail": "",
            "role": "", "filename": "", "path": ""}]}
    snap = manager.snapshot()
    assert snap["models"][0]["percent"] is None
    assert snap["models"][0]["resumable"] is False
    assert snap["percent"] is None
    manager._job["models"][0].update(
        bytes_downloaded=0, percent=100.0)
    snap = manager.snapshot()
    assert snap["models"][0]["percent"] == 0.0
    assert snap["percent"] == 0.0


def test_task_status_pending_step_and_zero_total_not_complete():
    from friday.api.schemas.tasks import (
        TaskStatusSchema, TaskStepSchema)
    step = lambda st: TaskStepSchema(  # noqa: E731
        order=0, action_type="a", target="t",
        description="d", status=st)
    for status in ("pending", "running", "queued"):
        out = TaskStatusSchema(
            goal="g", is_complete=True, steps=[step(status)])
        assert out.is_complete is False, status
    out = TaskStatusSchema(
        goal="g", total_steps=0, completed_steps=0,
        progress=1.0, is_complete=True)
    assert out.progress is None
    assert out.is_complete is False
    out = TaskStatusSchema(
        goal="g", total_steps=2, completed_steps=2,
        progress=1.0, is_complete=True,
        steps=[step("completed")])
    assert out.is_complete is True


def test_autonomy_homoglyph_capability_and_possessive_account():
    from friday.profile.autonomy import hard_floor_kind
    for cap, kind in (("sеndMessage", "send"),
                      ("SЕND_MESSAGE", "send"),
                      ("dеleteFile", "delete"),
                      ("pаyInvoice", "payment")):
        assert hard_floor_kind(
            "browser", "open x", cap) == kind, cap
    for action, kind in (("close my account", "account"),
                         ("change my password", "account"),
                         ("delete your account", "account"),
                         ("wire money to him", "payment"),
                         ("refund the order", "payment"),
                         ("place the order", "payment"),
                         ("sign the contract", "account"),
                         ("format the drive", "delete")):
        assert hard_floor_kind(
            "browser", action) == kind, action
    assert hard_floor_kind("browser", "read my messages") is None
    assert hard_floor_kind("browser", "open the post") is None
    assert hard_floor_kind("browser", "sign in to gmail") is None
    assert hard_floor_kind("browser", "close the tab") is None


def test_host_label_bounds_and_cors_loopback_range():
    from friday.api.app import validate_cors_origins
    from friday.api.server import resolve_host_port
    with pytest.raises(ValueError):
        resolve_host_port("a" * 64 + ".example", 8801)
    with pytest.raises(ValueError):
        resolve_host_port("ｌｏｃａｌｈｏｓｔ", 8801)
    assert resolve_host_port("xn--nxasmqxa.example", 8801)[0]
    assert validate_cors_origins(
        "http://127.0.0.2:5173") == ["http://127.0.0.2:5173"]
    assert validate_cors_origins(
        "http://127.0.0.1.evil.example:5173") == []


def test_credential_origin_label_bound():
    from friday.profile.credentials import validate_origin
    with pytest.raises(ValueError):
        validate_origin("https://" + "a" * 64 + ".example.com")
    assert validate_origin(
        "https://mail.example.com") == "https://mail.example.com"


def test_approvals_list_uncapped(tmp_path):
    from friday.api.routes.panel import Approval
    panel, client = _panel_client(tmp_path)
    panel.approvals = {
        f"a{i}": Approval(f"a{i}", "browser", "open x")
        for i in range(300)}
    resp = client.get("/api/panel/approvals", headers=H)
    assert resp.status_code == 200
    assert len(resp.json()["approvals"]) == 300
