"""Audit-fixes50 panelapi holdouts: residual defects.

Fakes/TestClient only; no network/browser/mic/speaker/Windows.
Approvals uncapped, voice gate semantics preserved, legacy
worldstate not revived, legacy-lane corrupt-kill pin preserved.
"""
import json
from types import SimpleNamespace as NS

import pytest

SECRET_KEYS = (
    "totp", "cvc", "card_number", "cardNumber",
    "security_answer", "recovery_phrase", "two_factor_code",
    "2fa_code", "backup_codes", "verification_codes",
    "signing_keys", "access_keys", "master_keys",
    "ｐａｓｓｗｏｒｄ", "pаssword",
)
VALUE = "plainvalue123"


def test_secret_key_name_new_variants_author_pinned_readable():
    from friday.api.dependencies import json_safe_bounded, secret_key_name
    for key in SECRET_KEYS:
        assert secret_key_name(key) is True, key
    out = json_safe_bounded({k: VALUE for k in SECRET_KEYS} | {
        "author": "someone", "pinned": True,
        "keyboard": "qwerty", "verification_status": "done"})
    for key in SECRET_KEYS:
        assert out[key] == "[redacted]", key
    assert out["author"] == "someone"
    assert out["pinned"] is True
    assert out["keyboard"] == "qwerty"
    assert out["verification_status"] == "done"


def test_strip_secrets_new_variants_dropped():
    from friday.profile.store import _strip_secrets
    out = _strip_secrets({k: VALUE for k in SECRET_KEYS} | {
        "author": "a", "nested": {"totp": VALUE, "keep": 3}})
    assert out == {"author": "a", "nested": {"keep": 3}}


def test_memory_metadata_secret_key_name_and_truncation_honest():
    from friday.api.schemas.memory import MemoryEntrySchema
    entry = MemoryEntrySchema(
        content="x", tier="semantic", timestamp=1.0,
        metadata={"sk-live-abcdefghijklmnop": "v",
                  "long": "y" * 5000, "author": "a"})
    assert sorted(entry.metadata) == [
        "<redacted key>", "author", "long"]
    assert entry.metadata["<redacted key>"] == "v"
    assert len(entry.metadata["long"]) == 3999
    assert entry.metadata["long"].endswith("[truncated]")
    assert entry.metadata["author"] == "a"


def test_command_metadata_rejects_tuple_set_bytes_custom():
    from pydantic import ValidationError
    from friday.api.schemas.commands import CommandRequest
    for bad in ({"x": (1, 2)}, {"x": {1, 2}},
                {"x": b"bytes"}, {"x": object()},
                {"x": float("nan")}, {"x": 10 ** 400}):
        with pytest.raises(ValidationError):
            CommandRequest(text="hi", metadata=bad)
    assert CommandRequest(
        text="hi", metadata={"x": [1, "a", True, None]}
    ).metadata == {"x": [1, "a", True, None]}


def test_command_response_contradictory_not_ok():
    from friday.api.schemas.commands import CommandResponse
    for kwargs in ({"status": "queued"}, {"status": "partial"},
                   {"handled": False}, {"verified": False}):
        out = CommandResponse(ok=True, **kwargs)
        assert out.ok is False, kwargs
    # Speak-note pin: ok beside a non-fatal error note stays.
    out = CommandResponse(ok=True, status="done", handled=True)
    out.error = "speak requested; voice output not performed"
    assert out.ok is True


def test_task_status_over_total_and_mismatch_unknown():
    from friday.api.schemas.tasks import TaskStatusSchema
    out = TaskStatusSchema(goal="g", total_steps=2,
                           completed_steps=5, progress=1.0,
                           is_complete=True, current_step=5)
    assert out.completed_steps is None
    assert out.progress is None
    assert out.is_complete is False
    assert out.current_step is None
    out = TaskStatusSchema(goal="g", total_steps=4,
                           completed_steps=0, progress=1.0,
                           is_complete=True)
    assert out.progress is None
    assert out.is_complete is False
    out = TaskStatusSchema(goal="g", total_steps=2,
                           completed_steps=2, progress=1.0,
                           is_complete=True, current_step=2)
    assert out.is_complete is True
    assert out.current_step is None


def _panel_client(tmp_path):
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.profile import Profile, ProfileStore
    panel = PanelState(profile=Profile(user_name="T"),
                       store=ProfileStore(tmp_path))
    app = create_jarvis_api(panel=panel, api_key="testkey123")
    return panel, TestClient(app, raise_server_exceptions=False)


H = {"X-API-Key": "testkey123"}


def test_validation_errors_capped_and_loc_secret_not_echoed(tmp_path):
    _panel, client = _panel_client(tmp_path)
    payload = {f"extra{i}": 1 for i in range(300)}
    payload["text"] = "hi"
    resp = client.post("/api/command", headers=H, json=payload)
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert len(detail) == 21
    assert sum("truncated" in str(d.get("msg", ""))
               for d in detail) == 1
    resp = client.post("/api/command", headers=H, json={
        "text": "hi", "sk_liv" + "e_abcdefghijklmnop": 1,
        "password123": 2})
    assert resp.status_code == 422
    assert "sk_live" not in resp.text
    assert "password123" not in resp.text


def test_duplicate_json_keys_and_malformed_any_shape_refused(tmp_path):
    _panel, client = _panel_client(tmp_path)
    resp = client.post(
        "/api/panel/progress/nope/cancel",
        headers={**H, "Content-Type": "application/json"},
        content=b'{"x": 1, "x": 2}')
    assert resp.status_code == 422
    for body in (b"\xef\xbb\xbf{bad", b'"unterminated',
                 b"not json", b"{bad"):
        resp = client.post(
            "/api/panel/progress/nope/cancel",
            headers={**H, "Content-Type": "text/plain"},
            content=body)
        assert resp.status_code == 422, body
    # Empty body still reaches the no-body endpoint (404 task).
    resp = client.post("/api/panel/progress/nope/cancel",
                       headers=H)
    assert resp.status_code == 404


def test_unknown_kill_paused_blocks_execution_routes(tmp_path):
    panel, client = _panel_client(tmp_path)
    panel.kill = NS(tripped="false")
    panel.paused = False
    posts = [
        ("/api/panel/overlay/demo", None),
        ("/api/panel/windows/route", {"text": "open x"}),
        ("/api/panel/queue/sync", None),
        ("/api/panel/memory-import/import",
         {"content_text": "{}", "consent": True}),
        ("/api/panel/signin", {"service": "gmail"}),
        ("/api/panel/signout", {"service": "gmail"}),
        ("/api/panel/credentials/nope/inject", {}),
        ("/api/panel/escalation/run", {"goal": "x"}),
        ("/api/panel/repair/rollback/nope", None),
        ("/api/panel/abilities/nope/load", None),
        ("/api/panel/terminal", {"command": "echo hi"}),
        ("/api/panel/router/local/probe", None),
        ("/api/panel/memory-brain/extract", {"text": "x"}),
    ]
    for path, payload in posts:
        resp = client.post(path, headers=H, json=payload) \
            if payload is not None else \
            client.post(path, headers=H)
        assert resp.status_code == 409, (path, resp.status_code,
                                         resp.text[:200])
    resp = client.post("/api/panel/jobs/run-due", headers=H)
    assert resp.status_code == 200
    assert resp.json() == {
        "results": [],
        "detail": "kill switch state is unknown; not executing"}
    resp = client.post("/api/panel/observer/run-once", headers=H)
    assert resp.status_code == 200
    assert resp.json() == {
        "status": "unknown",
        "detail": "kill switch state is unknown; not executing"}
    # Display/deny unaffected: approvals list still readable.
    assert client.get("/api/panel/approvals",
                      headers=H).status_code == 200
    # Kill checker wiring sees unknown as blocked.
    assert panel.voice.kill_checker() is True
    assert panel.terminal.kill_check() is True


def test_unknown_paused_blocks_decide_not_deny(tmp_path):
    from fastapi import HTTPException
    from friday.api.routes.panel import Approval, _decide_approval
    panel, _client = _panel_client(tmp_path)
    approval = Approval("a1", "browser", "open x")
    panel.approvals = {"a1": approval}
    panel.paused = "false"
    with pytest.raises(HTTPException) as exc:
        _decide_approval(panel, NS(bridge=None), "a1", "once")
    assert exc.value.status_code == 409
    assert approval.status == "pending"
    out = _decide_approval(panel, NS(bridge=None), "a1", "deny")
    assert out["approval"]["status"] == "denied"


def test_singular_conversation_contradictory_done_not_ok():
    from friday.api.singular import execute_text
    for extra in ({"error": {"x": 1}}, {"handled": False},
                  {"truncated": True}, {"done": False},
                  {"complete": "false"}, {"errors": ["boom"]}):
        ctx = NS(panel=NS(conversation=NS(
            handle=lambda *a, _e=extra, **k: {
                "status": "done", "answer": "ok", **_e})),
            panel_injected=True, command_slots=None)
        assert execute_text(ctx, "hi")["ok"] is False, extra
    ctx = NS(panel=NS(conversation=NS(handle=lambda *a, **k: {
        "status": "Done", "answer": "ok"})),
        panel_injected=True, command_slots=None)
    out = execute_text(ctx, "hi")
    assert out["ok"] is True and out["status"] == "done"


def test_tasks_legacy_over_total_and_fraction_mismatch():
    from friday.api.routes.tasks import _panel_task_status
    panel = NS(progress=NS(get=lambda i: {
        "steps_total": 4, "steps_done": 0, "fraction": 1.0,
        "current_step": {"index": 0}}))
    out = _panel_task_status(panel, NS(id="1", goal="g"))
    assert out.progress is None
    # Legacy lane via router: over-total clamped to complete.
    from friday.api.routes.tasks import build_router
    from friday.api.dependencies import make_auth_dependency
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    goal = NS(text="g", steps_total=2, steps_completed=99,
              status="completed")
    ctx = NS(panel_injected=False, panel=None,
             memory=NS(working=NS(active_goal=goal)))
    app = FastAPI()
    app.include_router(build_router(
        ctx, make_auth_dependency("k123456")))
    client = TestClient(app, raise_server_exceptions=False)
    resp = client.get("/api/tasks/current",
                      headers={"X-API-Key": "k123456"})
    task = resp.json()["task"]
    assert task["completed_steps"] is None
    assert task["progress"] is None
    assert task["is_complete"] is False


def test_status_unknown_governance_not_online_and_goal_redacted():
    from friday.api.routes.status import _status
    mem = NS(get_statistics=lambda: {"a": 1},
             working=NS(active_goal=NS(
                 text="use sk-live-abcdefghijklmnop now")))
    _stats, goal, _model, online, mode = _status(NS(
        panel_injected=False,
        panel=NS(kill=None, paused="x"),
        memory=mem, model_router=None))
    assert online is False
    assert mode == "unknown"
    assert "sk-live" not in (goal or "")


def test_memory_redact_before_truncate():
    from friday.api.routes.memory import _redact_text
    out = _redact_text("x" * 3990 + "sk-" + "a" * 40, 4000)
    assert "sk-" not in out
    assert len(out) == 4000
    assert out.endswith("[redacted]")


def test_models_truncated_flag_caps_and_skips():
    from friday.api.routes.models import _models
    mr = NS(get_available_providers=lambda: ["p"],
            _providers={"p": NS(models=[NS(
                capabilities=[f"c{i}" for i in range(100)],
                provider="p", model_id="m", priority=1)])},
            service=None)
    out = _models(mr)
    assert len(out.models[0].capabilities) == 64
    assert out.truncated is True


def test_panel_task_evidence_truncation_honest_and_approval_expired():
    from friday.api.routes.panel import Approval, PanelTask
    task = PanelTask("1", "g")
    task.evidence = {f"k{i}": i for i in range(150)}
    task.evidence["lst"] = list(range(150))
    evidence = task.to_dict()["evidence"]
    assert len(evidence) == 101
    assert [v for v in evidence.values()
            if "truncated" in str(v)] == ["51 more keys truncated"]
    task2 = PanelTask("2", "g")
    task2.evidence = {"lst": list(range(150))}
    lst = task2.to_dict()["evidence"]["lst"]
    assert len(lst) == 101
    assert lst[-1] == "...[50 more truncated]"
    approval = Approval("a1", "browser", "open x")
    approval.expires_at = 1.0
    assert approval.to_dict()["status"] == "expired"
    approval.expires_at = "corrupt"
    assert approval.to_dict()["status"] == "expired"


def test_profile_import_normalised_authority_stripped(tmp_path):
    from friday.profile import ProfileStore
    src = tmp_path / "imp.toml"
    src.write_text(
        '[identity]\nuser_name = "Imp"\n[settings]\n'
        '" router.allow_personal_gemini" = true\n'
        '"router .allow_personal_providers" = "x"\n'
        '"cloud_queue_enabled" = true\n'
        '"brain.personal_provider " = "evil"\n'
        '"payments.exact_approval" = false\n'
        '"voice.speed" = 1.5\n', encoding="utf-8")
    profile = ProfileStore(tmp_path / "root").import_profile(src)
    assert profile.settings == {"voice.speed": 1.5}
    assert profile.import_stripped == [
        "setting  router.allow_personal_gemini removed",
        "setting router .allow_personal_providers removed",
        "setting cloud_queue_enabled removed",
        "setting brain.personal_provider  removed",
        "setting payments.exact_approval removed"]


def test_symlinked_profile_refused_and_identity_mismatch(tmp_path):
    from friday.profile import Profile, ProfileStore
    store = ProfileStore(tmp_path / "root")
    store.create(Profile(user_name="Real"))
    target = tmp_path / "root" / "real" / "profile.toml"
    outside = tmp_path / "outside.toml"
    outside.write_text(
        target.read_text(encoding="utf-8").replace("Real", "Outside"), encoding="utf-8")
    target.unlink()
    target.symlink_to(outside)
    with pytest.raises((ValueError, FileNotFoundError)):
        store.load("Real")


def test_autonomy_capability_and_homoglyph_commit_floor():
    from friday.profile.autonomy import hard_floor_kind
    for cap, kind in (("sendMessage", "send"),
                      ("deleteFile", "delete"),
                      ("message.send", "send"),
                      ("email_send", "send"),
                      ("transferMoney", "payment"),
                      ("pay_now", "payment"),
                      ("upload-file", "post")):
        assert hard_floor_kind("browser", "open gmail",
                               cap) == kind, cap
    for action, kind in (("тransfer money", "payment"),
                         ("donate to charity", "payment"),
                         ("sign up for an account", "account"),
                         ("charge my card", "payment"),
                         ("revoke access", "account"),
                         ("cancel my subscription", "account")):
        assert hard_floor_kind("browser", action) == kind, action
    assert hard_floor_kind("browser", "read my messages") is None
    assert hard_floor_kind("browser", "open the post") is None


def test_fastpath_wake_negation_and_handler_failure_forms():
    from friday.profile.fastpath import (
        FastPathRouter, FastResult, _handler_failed)
    router = FastPathRouter()
    for text in ("no, open gmail", "never, open gmail",
                 "delete, open gmail"):
        assert router.route(text).handled is False, text
    assert router.route("jarvis, open gmail").handled is True
    assert router.route(
        "search cats and download the file").handled is False
    for out in ({"done": False}, {"complete": "false"},
                {"truncated": True}, {"errors": ["boom"]},
                NS(done=False), NS(status="partial")):
        assert _handler_failed(out) is True, out
    result = FastResult(True, "x", {10 ** 5000: "v",
                                    "password": VALUE})
    assert VALUE not in json.dumps(result.args, default=str)


def test_store_refused_and_inject_sink_failure_forms():
    from friday.api.routes.memory import _store_refused
    for ref in ({"done": False}, {"complete": "false"},
                {"created": 0}, {"status": False},
                {"errors": ["boom"]}):
        assert _store_refused(ref) is True, ref
    assert _store_refused({"status": "stored"}) is False
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile)
    profile = Profile(user_name="T")
    profile.toggle_levels = {"browser": 3}
    broker = CredentialBroker(profile, InMemoryBackend())
    handle = broker.store("gmail", "u@example.com", VALUE,
                          origin="https://mail.google.com")
    for delivered in ({"done": False}, {"status": "partial"},
                      {"verified": False}, float("nan")):
        assert broker.inject(
            handle, toggle="browser",
            sink=lambda _s, _d=delivered: _d, approved=True,
            origin="https://mail.google.com") is False


def test_panel_secret_models_repr_redacted():
    from friday.api.routes.panel import (
        CloudSettings, CredentialCreate, ProviderKeySubmit)
    assert VALUE not in repr(ProviderKeySubmit(api_key=VALUE))
    assert VALUE not in repr(CredentialCreate(
        service="gmail", username="u", secret=VALUE))
    assert VALUE not in repr(CloudSettings(secret=VALUE))


def test_server_host_colon_garbage_refused():
    from friday.api.server import resolve_host_port
    for host in ("not:a:host", ":::garbage", "example.com:8801"):
        with pytest.raises(ValueError):
            resolve_host_port(host, 8801)
    assert resolve_host_port("::1", 8801) == ("::1", 8801)
    assert resolve_host_port("127.0.0.1", 8801) == ("127.0.0.1", 8801)
