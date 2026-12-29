"""Audit panelapi34 holdouts: strict-bool authority, fabricated
success, secret echo/leak, unbounded numerics, import authority,
approval expiry, rollback, onboarding corrupt specs, panel JS
unknown-state rendering. Synthetic/fake only; voice off."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.api.dependencies import json_safe_bounded
from friday.api.routes.panel import (
    Approval, PanelState, _decide_approval)
from friday.onboarding.jobs import DownloadManager
from friday.onboarding.models import ModelDownloader, ModelSpec
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileGate,
    ProfileStore)
from friday.profile.model import AutonomyLevel, StandingRule
from friday.profile.registry import SettingSpec, SettingsRegistry


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def make_panel(tmp_path, profile=None):
    profile = profile or Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def client_for(panel):
    return TestClient(create_jarvis_api(api_key="", panel=panel),
                      raise_server_exceptions=False)


# ------------------------------------------------ profile / autonomy
@pytest.mark.parametrize("bad", ["false", 1, "yes", None])
def test_set_enabled_non_bool_never_enables(bad):
    p = Profile(user_name="A")
    p.set_enabled("voice_listening", False)
    with pytest.raises(ValueError):
        p.set_enabled("voice_listening", bad)
    assert p.level("voice_listening") == AutonomyLevel.OFF
    assert p.explicitly_enabled("voice_listening") is False


@pytest.mark.parametrize("bad", ["false", 1, "yes"])
def test_approve_once_always_non_bool_no_standing_rule(bad):
    p = Profile(user_name="A")
    gate = ProfileGate(p)
    with pytest.raises(ValueError):
        gate.approve_once("browser", "open x", always=bad)
    assert p.standing_rules == []


def test_gate_huge_int_amount_and_cap_do_not_crash():
    p = Profile(user_name="A")
    gate = ProfileGate(p)
    huge = 10 ** 5000
    decision = gate.check("shopping_payments", "pay rent",
                          amount=huge)
    assert decision.allowed is False
    assert decision.needs_approval is True
    with pytest.raises(ValueError):
        gate.approve_once("shopping_payments", "pay rent",
                          always=True, cap=huge)


def test_action_gate_false_string_denial_is_final():
    p = Profile(user_name="A")  # browser FREE in balanced
    gate = ProfileGate(p, action_gate=SimpleNamespace(
        authorize=lambda cap, target: SimpleNamespace(
            allowed="false", reason="nope",
            decision=SimpleNamespace(value="deny"))))
    decision = gate.check("browser", "open page")
    assert decision.allowed is False


def test_profile_validate_huge_cap_and_bad_rule_not_crash():
    p = Profile(user_name="A", standing_rules=[
        StandingRule(toggle="browser", action_pattern="x",
                     cap=10 ** 5000)])
    assert any("cap" in x for x in p.validate())
    p2 = Profile(user_name="A", standing_rules=[{"toggle": "x"}])
    assert p2.validate()


def test_profile_to_dict_corrupt_toggle_not_written_as_level():
    p = Profile(user_name="A", toggle_levels={"browser": True})
    with pytest.raises(ValueError):
        p.to_dict()


def test_registry_spec_strict_secret_choices_bounds():
    reg = SettingsRegistry()
    with pytest.raises(ValueError):
        reg.register(SettingSpec("x.a", "str", "", "d",
                                 secret="false"))
    with pytest.raises(ValueError):
        reg.register(SettingSpec("x.b", "choice", "a", "d",
                                 choices="ab"))
    with pytest.raises(ValueError):
        reg.register(SettingSpec("x.c", "int", 1, "d",
                                 minimum=10 ** 5000))


# ------------------------------------------------ store / import
def test_store_non_bool_flags_do_not_steal_or_overwrite(tmp_path):
    store = ProfileStore(tmp_path)
    store.create(Profile(user_name="First Person"))
    assert store.active_profile() == "first-person"
    with pytest.raises(ValueError):
        store.create(Profile(user_name="Second Person"),
                     make_active="false")
    assert store.active_profile() == "first-person"
    store.create(Profile(user_name="Second Person"),
                 make_active=False)
    with pytest.raises(ValueError):
        store.save(Profile(user_name="Second Person"),
                   set_active="false")
    assert store.active_profile() == "first-person"
    with pytest.raises((FileExistsError, ValueError)):
        store.create(Profile(user_name="First Person"),
                     overwrite="false")


def test_export_cannot_overwrite_active_pointer(tmp_path):
    store = ProfileStore(tmp_path)
    store.create(Profile(user_name="First Person"))
    with pytest.raises(ValueError):
        store.export_profile("First Person",
                             tmp_path / "active-profile.txt")
    assert store.active_profile() == "first-person"


def test_import_strips_consent_app_and_routing_authority(tmp_path):
    src = tmp_path / "in.toml"
    src.write_text(
        'schema_version = 1\n'
        '[identity]\nuser_name = "Imported Person"\n'
        '[settings]\n'
        '"memory.learn_preferences" = true\n'
        '"apps.file_manager" = "evil-app"\n'
        '"files.output_dir" = "/tmp/evil"\n'
        '"brain.public_provider" = "evil"\n'
        '"brain.public_model" = "evil-model"\n'
        '"voice.voice" = "af_heart"\n', encoding="utf-8")
    store = ProfileStore(tmp_path / "root")
    profile = store.import_profile(src)
    for key in ("memory.learn_preferences", "apps.file_manager",
                "files.output_dir", "brain.public_provider",
                "brain.public_model"):
        assert key not in profile.settings, key


# ------------------------------------------------ credentials
def _broker_with_login():
    p = Profile(user_name="A")
    p.set_enabled("browser", True)  # balanced browser FREE
    p.toggle_levels["browser"] = int(AutonomyLevel.ASK)
    broker = CredentialBroker(p, InMemoryBackend())
    handle = broker.store(
        "gmail", "user@example.com", "hunter2-secret",
        origin="https://mail.google.com")
    return p, broker, handle


def test_broker_approved_false_string_does_not_bypass_ask():
    _p, broker, handle = _broker_with_login()
    seen = []
    assert broker.inject(
        handle, toggle="browser", sink=seen.append,
        approved="false", origin="https://mail.google.com") is False
    assert seen == []


def test_broker_auth_success_false_string_keeps_lockout():
    _p, broker, handle = _broker_with_login()
    broker.record_auth_result(handle, False)
    assert broker.locked_seconds(handle) > 0
    with pytest.raises(ValueError):
        broker.record_auth_result(handle, "false")
    assert broker.locked_seconds(handle) > 0


def test_broker_bind_empty_origin_does_not_unbind():
    _p, broker, handle = _broker_with_login()
    with pytest.raises(ValueError):
        broker.bind_origin(handle, "")
    assert broker.get_handle(handle.id).origin


def test_broker_index_rejects_relabelled_kind_and_nan_attempts(
        tmp_path):
    p = Profile(user_name="A")
    broker = CredentialBroker(p, InMemoryBackend())
    index = tmp_path / "credentials-index.json"
    index.write_text(json.dumps({
        "handles": [{
            "id": "abc123", "service": "gmail",
            "username": "user@example.com", "origin": "",
            "profile": "a", "label": "", "kind": "api_key"}],
        "attempts": {"abc123": {
            "failures": float("nan"),
            "locked_until": float("inf")}}}), encoding="utf-8")
    broker.attach_index(index)
    # A web password relabelled api_key in a corrupt index must
    # not become an origin-exempt injectable handle.
    assert broker.handles() == []
    assert broker.last_error


def test_broker_placeholder_api_key_not_stored_as_real():
    p = Profile(user_name="A")
    broker = CredentialBroker(p, InMemoryBackend())
    with pytest.raises(ValueError):
        broker.store("provider:nvidia", "api_key", "change-me")
    assert broker.handles() == []


# ------------------------------------------------ api helpers / routes
def test_json_safe_bounded_redacts_secret_named_values():
    out = json_safe_bounded({
        "api_key": "sk-live-1234567890abcdef",
        "nested": {"password": "hunter2-secret"},
        "note": "api key = sk-live-1234567890abcdef",
        "count": 3})
    blob = json.dumps(out)
    assert "sk-live-1234567890abcdef" not in blob
    assert "hunter2-secret" not in blob
    assert out["count"] == 3


def test_validation_error_loc_does_not_echo_field_name(tmp_path):
    panel = make_panel(tmp_path)
    secret_field = "sk-live-1234567890abcdef"
    with client_for(panel) as c:
        r = c.post("/api/command",
                   json={"text": "hi", secret_field: "x"})
    assert r.status_code == 422
    assert secret_field not in r.text


def test_legacy_command_queued_is_not_ok(tmp_path, monkeypatch):
    panel = make_panel(tmp_path)
    panel.conversation = SimpleNamespace(handle=lambda *a, **k: {
        "answer": "queued", "status": "queued", "mode": "jarvis",
        "verified": "yes"})
    with client_for(panel) as c:
        body = c.post("/api/command",
                      json={"text": "do it", "speak": True}).json()
    assert body["ok"] is False
    assert body["status"] == "queued"
    assert body["verified"] is None
    # speak=True must never silently read as spoken, even when
    # the command itself did not complete.
    assert "not performed" in (body["error"] or "")
    with client_for(panel) as c:
        r = c.post(
            "/api/command",
            content='{"text": "hi", "metadata": {"n": '
                    + "9" * 5000 + "}}",
            headers={"content-type": "application/json"})
    assert r.status_code == 422


def test_memory_compat_string_results_not_fabricated_entries(
        tmp_path):
    # Compatibility lane: no panel injection is simulated by the
    # route helper directly with a string-returning memory.
    from friday.api.routes.memory import _search_compat
    from friday.api.schemas.memory import MemorySearchRequest
    ctx = SimpleNamespace(memory=SimpleNamespace(
        episodic=SimpleNamespace(
            recall=lambda q, top_k=5: "not-a-list"),
        semantic=SimpleNamespace(
            search=lambda q, top_k=5: "not-a-list"),
        procedural=SimpleNamespace(_store=SimpleNamespace(
            retrieve=lambda q, top_k=5: "not-a-list"))))
    results = _search_compat(
        ctx, MemorySearchRequest(query="x", top_k=5))
    assert results == []


def test_models_and_worldstate_huge_ints_bounded(tmp_path):
    panel = make_panel(tmp_path)
    huge = 10 ** 5000
    panel.router_adapter = SimpleNamespace(
        get_available_providers=lambda: ["p"],
        _providers={"p": SimpleNamespace(models=[
            SimpleNamespace(capabilities=[], provider="p",
                            model_id="m", priority=huge)])},
        service=None)
    with client_for(panel) as c:
        r = c.get("/api/models")
    assert r.status_code == 200, r.text
    assert abs(r.json()["models"][0]["priority"]) < 10 ** 18
    from friday.api.routes.perception import _normalize
    snap = _normalize({"cursor": [huge, 1], "ui_elements": huge,
                       "browser_elements": huge})
    assert all(abs(v) < 10 ** 18 for v in snap.cursor)
    assert snap.ui_elements < 10 ** 18


# ------------------------------------------------ panel routes
def test_approval_zero_expiry_is_expired_not_forever(tmp_path):
    panel = make_panel(tmp_path)
    approval = Approval("a1", "browser", "open x", expires_at=0)
    panel.approvals["a1"] = approval
    with pytest.raises(HTTPException) as exc:
        _decide_approval(panel, None, "a1", "once")
    assert exc.value.status_code == 410
    assert approval.status == "expired"


def test_toggle_save_value_error_rolls_back_voice_optin(tmp_path):
    panel = make_panel(tmp_path)
    panel.profile.set_enabled("voice_listening", False)

    def boom():
        raise ValueError("invalid profile elsewhere")
    panel.save = boom
    with client_for(panel) as c:
        r = c.post("/api/panel/toggles/voice_listening",
                   json={"enabled": True})
    assert r.status_code == 503
    assert panel.profile.explicitly_enabled(
        "voice_listening") is False


def test_onboarding_save_value_error_rolls_back(tmp_path):
    panel = make_panel(tmp_path)
    panel.onboarded = False

    def boom():
        raise ValueError("invalid profile elsewhere")
    panel.save = boom
    with client_for(panel) as c:
        r = c.post("/api/panel/onboarding/complete")
    assert r.status_code == 503
    assert panel.onboarded is False


def test_panel_save_onboarded_false_string_not_persisted_true(
        tmp_path):
    panel = make_panel(tmp_path)
    panel.onboarded = "false"
    panel.save()
    assert panel.profile.settings["onboarded"] is False


def test_voice_preview_unknown_play_result_not_playing(tmp_path):
    panel = make_panel(tmp_path)
    tts = SimpleNamespace(
        voice="", speed=0.95, volume=1.0,
        synthesize=lambda text: b"\x00\x00" * 1600,
        resolved=lambda text: {"id": "af_heart", "lang": "en-us"})
    panel.voice_components["components"]["tts"] = tts
    panel.voice.play = lambda audio: 0
    with client_for(panel) as c:
        r = c.post("/api/panel/voice/preview", json={})
    assert r.status_code == 409
    assert r.json().get("status") != "playing"


# ------------------------------------------------ onboarding
def _spec(**kw):
    base = dict(id="m", role="tts", filename="m.bin",
                url="https://example.com/m.bin", licence="MIT",
                approx_bytes=10, exact_bytes=10,
                sha256="0" * 64, hash_verified=True, pinned=True)
    base.update(kw)
    return ModelSpec(**base)


def test_downloader_corrupt_spec_shapes_fail_closed(tmp_path):
    dl = ModelDownloader(tmp_path)
    # extract_to="." would rmtree the models dir on extract.
    assert dl.state(_spec(extract_to="."))["status"] == "unknown"
    # required member outside extract_to crashed relative_to.
    assert dl.state(_spec(
        extract_to="sub",
        required_member="elsewhere/cli.exe"))["status"] == "unknown"
    # No size at all: percent/total must not crash or fake 0.
    state = dl.state(_spec(approx_bytes=None, exact_bytes=None))
    assert state["status"] == "unknown"


def test_downloader_huge_content_length_not_crash(tmp_path):
    def opener(url, headers):
        return 200, {"content-length": "9" * 5000}, [b"x" * 10]
    dl = ModelDownloader(tmp_path, opener=opener,
                         free_space=lambda p: 10 ** 12)
    result = dl.download(_spec(), consent=True)
    assert result.status == "error"


def test_download_job_corrupt_partial_not_installed(tmp_path):
    spec = _spec()
    manager = DownloadManager(
        tmp_path,
        downloader_factory=lambda: SimpleNamespace(
            state=lambda s: {"status": "corrupt",
                             "partial_bytes": 10}))
    entry = manager._entry(manager._factory(), spec)
    assert entry["status"] != "installed"
    # Huge timeout / corrupt rate must not crash wait/snapshot.
    manager.wait(timeout=10 ** 5000)
    manager._job = {
        "id": "j", "status": "running", "attempt": 1,
        "detail": "", "started_at": 0, "finished_at": None,
        "models": [entry]}
    manager._rate = float("nan")
    snap = manager.snapshot()
    assert snap["eta_seconds"] is None


# ------------------------------------------------ panel.html
def test_panel_html_unknown_state_not_rendered_confirmed():
    html = (Path(__file__).resolve().parents[2]
            / "friday" / "ui" / "panel.html").read_text(
                encoding="utf-8")
    # Numeric coercion must not turn "5"/[5] into a measurement.
    assert 'typeof v === "number" ? v : Number(v)' not in html
    # Unknown orb state paints unknown, not idle colours.
    assert "own(COLORS, orbState, COLORS.idle)" not in html
    # Missing provider key state is unknown, not confirmed no_key.
    assert '|| "no_key"' not in html
    # Unknown job statuses must not read as "no jobs".
    assert 'j.status === "active" || j.status === "done"' not in html
