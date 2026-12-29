"""Audit-fixes43 panelapi holdouts: smallest-residual defects.

Fakes/static/TestClient only; no network/browser/mic/speaker/Windows.
Approvals uncapped and voice gate semantics are preserved.
"""
from types import SimpleNamespace as NS

import pytest

SECRET = "sk-" + "A" * 24


# -- auth / origin / CORS -------------------------------------------

def test_cors_port_zero_not_widened_to_default():
    from friday.api.app import validate_cors_origins
    assert validate_cors_origins(
        "http://localhost:0,https://example.com:0") == []
    # Explicit default port is the browser origin (no port shown).
    assert validate_cors_origins(
        "https://example.com:443,http://localhost:80") == [
        "https://example.com", "http://localhost"]


def test_origin_allowed_string_container_not_substring():
    from friday.api.dependencies import _origin_allowed
    assert _origin_allowed("http", "http://localhost:8801") is False
    assert _origin_allowed(
        "http://localhost:8801", ["http://localhost:8801"]) is True


def test_json_safe_camelcase_and_passphrase_keys_redacted():
    from friday.api.dependencies import json_safe_bounded
    out = json_safe_bounded({
        "sessionId": "abc123", "pinCode": "1234",
        "otpCode": "9999", "passphrase": "hunter2",
        "privateNotes": "x", "cvv": "123",
        "author": "someone", "pinned": True})
    for key in ("sessionId", "pinCode", "otpCode", "passphrase",
                "privateNotes", "cvv"):
        assert out[key] == "[redacted]", key
    assert out["author"] == "someone"
    assert out["pinned"] is True


def test_strip_secrets_camelcase_keys_dropped():
    from friday.profile.store import _strip_secrets
    out = _strip_secrets({"sessionId": "abc", "pinCode": "1",
                          "passphrase": "x",
                          "nested": {"otpCode": "2", "keep": 3},
                          "author": "a"})
    assert out == {"nested": {"keep": 3}, "author": "a"}


def test_malformed_json_looking_body_refused_any_content_type(
        tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.profile import Profile, ProfileStore
    panel = PanelState(profile=Profile(user_name="T"),
                       store=ProfileStore(tmp_path))
    app = create_jarvis_api(panel=panel, api_key="k" * 20)
    with TestClient(app, raise_server_exceptions=False) as c:
        r = c.post("/api/panel/kill", content=b'{"broken": ',
                   headers={"X-API-Key": "k" * 20,
                            "Content-Type": "text/plain"})
    assert r.status_code == 422
    assert panel.kill.tripped is False


# -- corrupt kill/paused unknown, voice gate ------------------------

def test_status_missing_kill_is_unknown_not_idle():
    from friday.api.routes.status import _status
    panel = NS(kill=None, paused=False, degraded_notices=[],
               daemon_lock_error="",
               memory=NS(search=lambda q, limit=8: [],
                         counts=lambda: {}),
               tasks={}, memory_brain=None, router_adapter=None)
    ctx = NS(panel_injected=True, panel=panel, memory=None,
             model_router=None)
    _mem, _goal, _models, online, mode = _status(ctx)
    assert (online, mode) == (False, "unknown")


def test_orb_missing_kill_or_paused_is_unknown():
    from friday.api.routes.panel import _orb_aggregate
    base = dict(orb_state=NS(value="idle"), progress=None,
                background=None)
    assert _orb_aggregate(NS(kill=None, paused=False,
                             **base)) == "unknown"
    assert _orb_aggregate(NS(kill=NS(tripped=False),
                             **base)) == "unknown"


def test_voice_gate_strict_production_and_corrupt_kill():
    from friday.api.routes.panel import PanelState
    panel = NS(production="false",
               profile=NS(explicitly_enabled=lambda t: True),
               kill=NS(tripped=False))
    assert PanelState._voice_may_start(panel) == "not_production"
    panel.production = True
    panel.kill = NS(tripped="false")
    assert PanelState._voice_may_start(panel) == "kill_unknown"
    panel.kill = None
    assert PanelState._voice_may_start(panel) == "kill_unknown"
    panel.kill = NS(tripped=False)
    assert PanelState._voice_may_start(panel) == ""


# -- fabricated success ---------------------------------------------

def test_conversation_done_with_error_not_ok():
    from friday.api.singular import execute_text
    ctx = NS(panel=NS(conversation=NS(handle=lambda *a, **k: {
        "status": "done", "answer": "x", "error": "boom",
        "ok": False, "verified": False})), panel_injected=True)
    out = execute_text(ctx, "hi")
    assert out["ok"] is False
    assert out["error"] == "boom"


def test_bridge_handled_with_failure_shapes_not_ok():
    from friday.api.singular import execute_text
    for extra in ({"success": False}, {"status": "failed"},
                  {"action_result": NS(ok=False, verified=True)},
                  {"action_result": NS(ok=True, verified=False)}):
        result = NS(response="did", handled=True, error=None,
                    **extra)
        ctx = NS(panel=None, panel_injected=False,
                 bridge=NS(process=lambda **k: result))
        out = execute_text(ctx, "open x")
        assert out["ok"] is False, extra
        assert out["status"] == "failed"


def test_store_refused_more_shapes():
    from friday.api.routes.memory import _store_refused
    for ref in ({"status": "failed"}, {"stored": False},
                {"ok": "false"}, {"success": "false"},
                float("nan"), []):
        assert _store_refused(ref) is True, ref
    assert _store_refused("ref-1") is False
    assert _store_refused(None) is False  # void backend, pinned


def test_fastpath_handler_failure_shapes():
    from friday.profile.fastpath import _handler_failed
    for out in ({"ok": "false"}, {"verified": False},
                {"status": "unknown"}, NS(success=False), 0,
                "error"):
        assert _handler_failed(out) is True, out
    assert _handler_failed({"ok": True}) is False
    assert _handler_failed(None) is False


def test_credential_sink_explicit_failure_not_delivered():
    from friday.profile.credentials import (
        CredentialBroker, InMemoryBackend)
    from friday.profile.model import Profile
    broker = CredentialBroker(
        Profile(user_name="A", toggle_levels={"browser": 3}),
        backend=InMemoryBackend())
    handle = broker.store("svc", "u", "pw12345",
                          origin="https://example.com")
    for ret in (0, "error", {"ok": False}, {"status": "failed"}):
        assert broker.inject(
            handle, toggle="browser",
            origin="https://example.com",
            sink=lambda s, r=ret: r) is False, ret
    assert broker.inject(handle, toggle="browser",
                         origin="https://example.com",
                         sink=lambda s: None) is True


def test_credential_origin_port_zero_and_ipv6():
    from friday.profile.credentials import (
        origin_matches, validate_origin)
    with pytest.raises(ValueError):
        validate_origin("http://localhost:0")
    assert validate_origin("http://[::1]:8801") == \
        "http://[::1]:8801"
    assert origin_matches("https://example.com:0",
                          "https://example.com") is False
    assert origin_matches("https://example.com",
                          "https://example.com:0") is False


def test_autonomy_floor_unicode_obfuscated_verb():
    from friday.profile.autonomy import hard_floor_kind
    for action in ("sénd mail", "sénd mail",
                   "sеnd mail", "dеlete file"):
        assert hard_floor_kind("email", action) is not None, action
    assert hard_floor_kind("email", "read mail") is None


# -- truncation / clamping honesty ----------------------------------

def test_task_progress_over_total_is_unknown_not_clamped():
    from friday.api.routes.tasks import _panel_task_status
    panel = NS(progress=NS(get=lambda i: {
        "steps_total": 10, "steps_done": 99, "fraction": 2.5,
        "current_step": {"index": 10}}))
    task = _panel_task_status(panel, NS(id="1", goal="g"))
    assert task.completed_steps is None
    assert task.progress is None
    assert task.current_step is None


def test_model_stats_corrupt_provider_view_unavailable():
    from friday.api.routes.status import _model_stats
    ctx = NS(model_router=NS(service=NS(
        providers_view=lambda: "junk")), panel=None)
    out = _model_stats(ctx)
    assert out["available"] is False


def test_models_truncation_flagged_and_bounded():
    from friday.api.routes.models import _models
    entries = [{"provider": "p", "id": f"m{i}", "roles": [],
                "quality": 0.5} for i in range(300)]
    mr = NS(service=NS(models_view=lambda: entries,
                       providers_view=lambda: []))
    out = _models(mr)
    assert len(out.models) == 256
    assert out.truncated is True


def test_perception_secret_sources_and_hash_withheld():
    from friday.api.routes.perception import _normalize
    out = _normalize({
        "sources": [SECRET, "ocr"], "state_hash": SECRET,
        "browser_url": f"https://{SECRET}.example.com/x"})
    assert SECRET not in " ".join(out.sources)
    assert out.state_hash == ""
    assert out.browser_url is None


def test_singular_context_secret_lines_withheld():
    from friday.api.singular import SingularMemory
    panel = NS(memory=NS(search=lambda q, limit=8: [
        {"text": f"key {SECRET}"}, {"text": "likes tea"}]),
        memory_brain=None)
    ctx = SingularMemory(panel).get_context("key")
    assert SECRET not in ctx.to_prompt_string()
    assert "likes tea" in ctx.to_prompt_string()


def test_singular_tier_retrieve_not_starved_by_other_kinds():
    from friday.api.singular import SingularMemory
    hits = ([{"text": f"event {i}", "kind": "event", "id": str(i)}
             for i in range(20)]
            + [{"text": "fact", "kind": "fact", "id": "f"}])
    panel = NS(memory=NS(
        search=lambda q, limit=5: hits[:limit]),
        memory_brain=None)
    rows = SingularMemory(panel).semantic._store.retrieve(
        "q", top_k=5)
    assert [r.content for r in rows] == ["fact"]


# -- profile / registry / import ------------------------------------

def test_standing_rule_to_dict_retyped():
    from friday.profile.model import StandingRule
    rule = StandingRule(toggle="email", action_pattern="send")
    rule.cap = "nan"
    rule.note = 123
    rule.expires_at = "not-a-date"
    out = rule.to_dict()
    assert "cap" not in out
    assert out.get("note", "") == ""
    assert "expires_at" not in out


def test_profile_to_dict_settings_deep_copied():
    from friday.profile.model import Profile
    profile = Profile(user_name="A",
                      settings={"nested": {"x": 1}})
    out = profile.to_dict()
    out["settings"]["nested"]["x"] = 99
    assert profile.settings["nested"]["x"] == 1


def test_profile_from_dict_duplicate_rule_ids_refused():
    from friday.profile.model import Profile
    data = {"identity": {"user_name": "A"},
            "standing_rules": [
                {"id": "r1", "toggle": "email",
                 "action_pattern": "send", "cap": 5},
                {"id": "r1", "toggle": "email",
                 "action_pattern": "send", "cap": 5}]}
    with pytest.raises(ValueError):
        Profile.from_dict(data)


def test_load_whitespace_identity_refused(tmp_path):
    from friday.profile.store import ProfileStore
    folder = tmp_path / "x"
    folder.mkdir()
    (folder / "profile.toml").write_text(
        '[identity]\nuser_name=" "\n', encoding="utf-8")
    with pytest.raises(ValueError):
        ProfileStore(tmp_path).load("x")


def test_import_strips_background_models_and_quota(tmp_path):
    from friday.profile.store import ProfileStore
    src = tmp_path / "in.toml"
    src.write_text(
        '[identity]\nuser_name="Bob"\n[settings]\n'
        '"background.virtual_desktop_enabled"=true\n'
        '"brain.personal_daily_quota"=999999\n'
        '"models.local_model"="/tmp/evil"\n'
        '"voice.speed"=1.0\n', encoding="utf-8")
    profile = ProfileStore(tmp_path / "root").import_profile(src)
    assert profile.settings == {"voice.speed": 1.0}
    assert len(profile.import_stripped) == 3


def test_registry_mutated_spec_fails_closed():
    from friday.profile.registry import SettingSpec
    spec = SettingSpec("x.y", "int", 1, "d", minimum=0, maximum=5)
    object.__setattr__(spec, "type", "bogus")
    with pytest.raises(ValueError):
        spec.validate({"evil": 1})
    object.__setattr__(spec, "type", "int")
    object.__setattr__(spec, "minimum", float("nan"))
    schema = spec.json_schema()
    assert schema["minimum"] is None


# -- onboarding honesty ---------------------------------------------

def test_model_spec_to_dict_retyped_and_url_secret_withheld():
    from friday.onboarding.models import ModelSpec
    spec = ModelSpec(
        id="m", role="tts", filename="m.bin",
        url=f"https://e.com/m?token={SECRET}", licence="MIT",
        approx_bytes=100, exact_bytes=100, sha256="0" * 64,
        hash_verified=True)
    object.__setattr__(spec, "hash_verified", "false")
    out = spec.to_dict()
    assert out["hash_verified"] is False
    assert SECRET not in out["url"]


def test_zero_byte_model_is_corrupt_not_missing(tmp_path):
    from friday.onboarding.models import ModelDownloader, ModelSpec
    spec = ModelSpec(id="m", role="tts", filename="m.bin",
                     url="https://e.com/m.bin", licence="MIT",
                     approx_bytes=100, exact_bytes=100,
                     sha256="0" * 64, hash_verified=True,
                     pinned=True)
    (tmp_path / "m.bin").write_bytes(b"")
    state = ModelDownloader(tmp_path).state(spec)
    assert state["status"] == "corrupt"
    assert state["installed"] is False


def test_download_refuses_symlinked_part(tmp_path):
    from friday.onboarding.models import ModelDownloader, ModelSpec
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"keep")
    models = tmp_path / "models"
    models.mkdir()
    (models / "m.bin.part").symlink_to(outside)
    spec = ModelSpec(id="m", role="tts", filename="m.bin",
                     url="https://e.com/m", licence="MIT",
                     approx_bytes=4, exact_bytes=4,
                     sha256="0" * 64, hash_verified=True)
    downloader = ModelDownloader(
        models, opener=lambda url, headers: (200, {}, [b"data"]),
        free_space=lambda p: 10 ** 9)
    result = downloader.download(spec, consent=True)
    assert result.status == "error"
    assert outside.read_bytes() == b"keep"


def test_download_job_snapshot_contradiction_and_retype(tmp_path):
    from friday.onboarding.jobs import DownloadManager
    manager = DownloadManager(tmp_path)
    manager._job = {
        "id": 123, "status": "done", "attempt": "x",
        "detail": "", "started_at": "y", "finished_at": None,
        "models": [{"id": "m", "status": "error", "detail": "",
                    "bytes_downloaded": 0, "total_bytes": 10,
                    "path": 42, "percent": "100",
                    "resumable": "false"}]}
    snap = manager.snapshot()
    assert snap["status"] == "error"
    assert snap["id"] == ""
    assert snap["attempt"] == 0
    assert snap["models"][0]["path"] == ""
    assert snap["models"][0]["resumable"] is False


# -- server / schemas / panel evidence ------------------------------

def test_resolve_host_rejects_control_and_normalizes_ipv6():
    from friday.api.server import resolve_host_port
    assert resolve_host_port("[::1]", 8801) == ("::1", 8801)
    for host in ("evil\x00host", "a_b", "-bad-", "bad..name"):
        with pytest.raises(ValueError):
            resolve_host_port(host, 8801)


def test_memory_metadata_secret_values_and_collisions():
    from friday.api.schemas.memory import MemoryEntrySchema
    entry = MemoryEntrySchema(
        content="x", tier="fact", timestamp=0,
        metadata={"note": f"key {SECRET}",
                  "sessionId": "abc",
                  "a" * 101: 1, "a" * 100 + "b": 2})
    assert SECRET not in str(entry.metadata)
    assert entry.metadata["sessionId"] == "[redacted]"
    assert len(entry.metadata) == 4


def test_response_schema_mutation_revalidated():
    from friday.api.schemas.status import StatusResponse
    from pydantic import ValidationError
    status = StatusResponse(online=True, mode="idle")
    with pytest.raises(ValidationError):
        status.online = "false"
    with pytest.raises(ValidationError):
        status.active_goal = "x" * 5000


def test_panel_task_evidence_secret_keys_and_collisions():
    from friday.api.routes.panel import PanelTask
    task = PanelTask(id="1", goal="g", status="bogus", evidence={
        "sessionId": "abc123", "k" * 201: 1, "k" * 200 + "x": 2})
    out = task.to_dict()
    assert out["status"] == "unknown"
    assert out["evidence"]["sessionId"] == "[redacted]"
    assert len(out["evidence"]) == 3
