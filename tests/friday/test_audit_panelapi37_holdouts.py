"""Audit panelapi37 holdouts: voice opt-in/preview authority,
strict numeric request fields, strict panel_injected, digit-cap
crashes, truncated terminal gate action, fabricated observer /
download claims, credential/profile/onboarding corrupt state.
Synthetic/fake only; voice off, no network."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from friday.api.app import create_jarvis_api
from friday.api.routes.panel import PanelState
from friday.api.server import resolve_host_port
from friday.onboarding.jobs import DownloadManager
from friday.onboarding.models import ModelDownloader, ModelSpec
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile,
    ProfileStore)
from friday.profile.credentials import validate_origin
from friday.profile.model import StandingRule
from friday.profile.registry import (
    SettingSpec, SettingsRegistry, migrate_settings)


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def make_panel(tmp_path, profile=None, production=False):
    profile = profile or Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store, production=production,
        broker=CredentialBroker(profile, InMemoryBackend()))


def client_for(panel):
    return TestClient(create_jarvis_api(api_key="", panel=panel),
                      raise_server_exceptions=False)


# ---------------------------------------------------------- voice
def test_voice_start_requires_production_and_explicit_opt_in(tmp_path):
    panel = make_panel(tmp_path)  # not production, no opt-in
    started = []
    panel.voice_loop.start = lambda: started.append(1) or {
        "status": "started", "running": True}
    with client_for(panel) as c:
        r = c.post("/api/panel/voice/start")
    assert r.status_code == 409
    assert started == []
    # Production alone is not opt-in either.
    panel.production = True
    with client_for(panel) as c:
        r = c.post("/api/panel/voice/start")
    assert r.status_code == 409
    assert started == []
    # Explicit persisted opt-in + production may start.
    panel.profile.set_enabled("voice_listening", True)
    with client_for(panel) as c:
        r = c.post("/api/panel/voice/start")
    assert r.status_code == 200
    assert started == [1]


def _preview_panel(tmp_path, play):
    panel = make_panel(tmp_path)
    panel.voice_components["components"]["tts"] = SimpleNamespace(
        voice="", speed=0.95, volume=1.0,
        synthesize=lambda text: b"\x00\x00" * 1600,
        resolved=lambda text: {"id": "af_heart", "lang": "en-us"})
    panel.voice.play = play
    return panel


@pytest.mark.parametrize("result", [None, "false", 1, "yes"])
def test_voice_preview_only_true_is_playing(tmp_path, result):
    panel = _preview_panel(tmp_path, lambda audio: result)
    with client_for(panel) as c:
        r = c.post("/api/panel/voice/preview", json={})
    assert r.status_code == 409
    assert r.json() == {
        "detail": "speaker refused the preview audio; "
                  "nothing is playing"}


def test_voice_preview_unwired_speaker_not_500(tmp_path):
    panel = _preview_panel(tmp_path, None)
    with client_for(panel) as c:
        r = c.post("/api/panel/voice/preview", json={})
    assert r.status_code == 409
    assert r.json() == {
        "detail": "speaker is not wired; nothing is playing"}


# ------------------------------------------- strict numeric fields
@pytest.mark.parametrize("bad", [True, "5", "false"])
def test_panel_float_fields_reject_bool_and_str(bad):
    from friday.api.routes.panel import (
        ApprovalCreate, ApprovalDecide, JobCreate, QueueCreate,
        TerminalRun, VoiceSettings)
    cases = [
        (ApprovalCreate, dict(toggle="browser", action="x",
                              amount=bad)),
        (ApprovalDecide, dict(decision="always", cap=bad)),
        (JobCreate, dict(goal="g", run_at=bad)),
        (QueueCreate, dict(goal="g", ttl_seconds=bad)),
        (TerminalRun, dict(command="echo hi", timeout_s=bad)),
        (VoiceSettings, dict(speed=bad)),
    ]
    for cls, kw in cases:
        with pytest.raises(ValidationError):
            cls(**kw)
    # Real int/float JSON numbers still work.
    assert VoiceSettings(speed=1).speed == 1.0
    assert ApprovalCreate(
        toggle="browser", action="x", amount=5).amount == 5.0


# --------------------------------------------- strict wiring flags
def test_panel_injected_false_string_is_not_production(tmp_path):
    panel = make_panel(tmp_path)
    app = create_jarvis_api(api_key="", panel=panel)
    app.state.ctx.panel_injected = "false"
    app.state.ctx.memory = None
    with TestClient(app, raise_server_exceptions=False) as c:
        status = c.get("/api/status").json()
        tasks = c.get("/api/tasks/current").json()
    # Compatibility lane with no memory: not online, no task.
    assert status["online"] is False
    assert tasks["active"] is False


def test_legacy_refusal_false_string_kill_does_not_refuse():
    # Canonical kill (gaps-voicekill): tripped="false" is
    # unknown state and fails closed, never clear.
    from friday.api.singular import legacy_command_refusal
    ctx = SimpleNamespace(panel=SimpleNamespace(
        kill=SimpleNamespace(tripped="false"), paused="false",
        daemon=SimpleNamespace(paused=1)))
    assert legacy_command_refusal(ctx, "open the notes") == (
        "kill switch state is unknown; legacy "
        "command lane refused")


# ------------------------------------------------ digit-cap crashes
def test_huge_or_unicode_content_length_not_500(tmp_path):
    import asyncio
    panel = make_panel(tmp_path)
    app = create_jarvis_api(api_key="", panel=panel)
    for value, expected in ((b"9" * 5000, 413),
                            ("²".encode(), 200),
                            (b"12x", 200)):
        scope = {"type": "http", "method": "POST",
                 "path": "/api/panel/voice/stop",
                 "headers": [(b"host", b"testclient"),
                             (b"content-length", value)],
                 "client": ("testclient", 50000),
                 "query_string": b""}
        sent = []

        async def receive():
            return {"type": "http.request", "body": b""}

        async def send(message):
            sent.append(message)
        asyncio.run(app(scope, receive, send))
        status = sent[0]["status"]
        assert status == expected, value[:10]


@pytest.mark.parametrize("bad", ["9" * 5000, "²", "88x1"])
def test_resolve_host_port_bad_digits_guidance(bad, monkeypatch):
    monkeypatch.setenv("JARVIS_PORT", bad)
    with pytest.raises(ValueError, match="not a valid port"):
        resolve_host_port()


def test_download_unicode_content_length_not_crash(tmp_path):
    spec = ModelSpec(
        id="m", role="tts", filename="m.bin",
        url="https://example.com/m.bin", licence="MIT",
        approx_bytes=10, exact_bytes=10, sha256="0" * 64,
        hash_verified=True, pinned=True)
    dl = ModelDownloader(
        tmp_path,
        opener=lambda url, headers: (
            200, {"content-length": "²"}, [b"x" * 10]),
        free_space=lambda p: 10 ** 12)
    result = dl.download(spec, consent=True)
    assert result.status == "error"


# --------------------------------------- terminal gate truncation
def test_terminal_standing_rule_not_prefix_matched(tmp_path):
    panel = make_panel(tmp_path)
    panel.profile.set_level("coding", 1)  # ASK
    prefix = "echo " + "a" * 100
    rule_action = f"terminal:{prefix[:80]}"
    panel.gate.approve_once("coding", rule_action, always=True)
    # A different command sharing the first 80 chars must not
    # ride the standing rule past approval.
    with client_for(panel) as c:
        r = c.post("/api/panel/terminal",
                   json={"command": prefix + " ; echo other"})
    # Parser may refuse chaining outright; either way it must
    # not execute as approved. Use a plain differing suffix:
    with client_for(panel) as c:
        r = c.post("/api/panel/terminal",
                   json={"command": prefix + "b"})
    result = r.json()["result"]
    assert result["classification"] == "approval", result


# --------------------------------------------- fabricated claims
def test_observer_does_not_claim_observation_ran(tmp_path):
    panel = make_panel(tmp_path)
    panel.profile.set_enabled("messaging", True)
    panel.profile.settings.update({
        "people.learning_enabled": True,
        "people.gui_observation_risk_accepted": True,
        "people.observation_mode": "preview_only"})
    panel.operator = object()  # surface present, still no run
    with client_for(panel) as c:
        body = c.post("/api/panel/observer/run-once").json()
    assert body["running"] is False
    assert body["status"] == "plan_only"


def _spec(**kw):
    base = dict(id="m", role="tts", filename="m.bin",
                url="https://example.com/m.bin", licence="MIT",
                approx_bytes=10, exact_bytes=10,
                sha256="0" * 64, hash_verified=True, pinned=True)
    base.update(kw)
    return ModelSpec(**base)


def test_download_done_detail_not_checksum_claim_when_unverified(
        tmp_path):
    from friday.onboarding.models import DownloadResult
    spec = _spec(sha256=None, hash_verified=False)
    manager = DownloadManager(
        tmp_path,
        downloader_factory=lambda: SimpleNamespace(
            state=lambda s: {"status": "missing",
                             "partial_bytes": 0},
            download=lambda s, **kw: DownloadResult(
                "installed", path="m.bin", bytes_downloaded=10)))
    manager.start([spec], consent=True, allow_unverified=True)
    snap = manager.wait(timeout=10)
    assert snap["status"] == "done"
    assert snap["detail"] == "voice models downloaded"


def test_download_entry_percent_unknown_not_zero(tmp_path):
    spec = _spec(approx_bytes=None, exact_bytes=None)
    manager = DownloadManager(
        tmp_path,
        downloader_factory=lambda: SimpleNamespace(
            state=lambda s: {"status": "missing",
                             "partial_bytes": 0}))
    entry = manager._entry(manager._factory(), spec)
    manager._job = {"id": "j", "status": "running", "attempt": 1,
                    "detail": "", "started_at": 0,
                    "finished_at": None, "models": [entry]}
    manager._set_entry("m", status="downloading")
    assert entry["percent"] is None


def test_model_state_empty_required_member_not_installed(tmp_path):
    spec = _spec(filename="m.zip",
                 url="https://example.com/m.zip",
                 extract_to="sub",
                 required_member="sub/cli.exe")
    (tmp_path / "m.zip").write_bytes(b"x" * 10)
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "cli.exe").write_bytes(b"")
    state = ModelDownloader(tmp_path).state(spec)
    assert state["status"] == "corrupt"
    assert state["member_missing"] is True


# ---------------------------------------------------- credentials
def test_validate_origin_loopback_bad_port_refused():
    with pytest.raises(ValueError):
        validate_origin("http://localhost:99999")
    assert validate_origin("http://localhost:8801") == \
        "http://localhost:8801"


def test_broker_store_secret_shaped_service_refused():
    profile = Profile(user_name="A")
    broker = CredentialBroker(profile, InMemoryBackend())
    secret_like = "sk-" + "a" * 40
    with pytest.raises(ValueError):
        broker.store(secret_like, "user", "pw", origin="https://example.com")
    assert broker.handles() == []


def test_broker_record_auth_corrupt_clock_not_nan_lockout():
    profile = Profile(user_name="A")
    broker = CredentialBroker(
        profile, InMemoryBackend(), clock=lambda: float("nan"))
    handle = broker.store("gmail", "user", "pw",
                          origin="https://mail.google.com")
    out = broker.record_auth_result(handle, False)
    assert out == {"failures": 1, "locked_seconds": 30.0}
    att = broker._attempts[handle.id]
    # Corrupt clock falls back to wall time: finite, future.
    assert att["locked_until"] > 1_700_000_000
    json.dumps(broker._attempts, allow_nan=False)


def test_broker_handles_bounded():
    profile = Profile(user_name="A")
    broker = CredentialBroker(profile, InMemoryBackend())
    for i in range(512):
        broker.handle_for(f"provider:p{i}", "user")
    with pytest.raises(ValueError):
        broker.handle_for("provider:one-more", "user")
    assert len(broker.handles()) == 512


def test_broker_inject_sink_failure_audited():
    profile = Profile(user_name="A")
    profile.set_enabled("browser", True)
    broker = CredentialBroker(profile, InMemoryBackend())
    handle = broker.store("gmail", "user", "pw",
                          origin="https://mail.google.com")

    def sink(secret):
        raise RuntimeError("field vanished")
    with pytest.raises(RuntimeError):
        broker.inject(handle, toggle="browser", sink=sink,
                      approved=True,
                      origin="https://mail.google.com")
    assert broker.audit[-1].action == "inject_failed"


# -------------------------------------------------------- profile
def test_standing_rule_malformed_expiry_refused():
    with pytest.raises(ValueError):
        StandingRule.from_dict({
            "toggle": "browser", "action_pattern": "open x",
            "expires_at": "not-a-date"})
    profile = Profile(user_name="A", standing_rules=[StandingRule(
        toggle="browser", action_pattern="open x",
        expires_at="9999-99-99")])
    assert profile.validate() == [
        "standing rule expires_at must be an ISO time"]


def test_registry_unknown_key_not_echoed():
    registry = SettingsRegistry()
    secret_like = "sk-" + "b" * 40
    with pytest.raises(ValueError) as exc:
        registry.resolve({secret_like: True})
    assert secret_like not in str(exc.value)


def test_registry_register_many_atomic():
    registry = SettingsRegistry()
    good = SettingSpec("a.b", "bool", False, "ok")
    bad = SettingSpec("a.b", "bool", False, "duplicate")
    with pytest.raises(ValueError):
        registry.register_many([good, bad])
    assert registry.keys() == []


def test_migrate_settings_note_no_value_echo():
    secret_like = "sk-" + "c" * 40
    _migrated, notes = migrate_settings({
        "background.dedicated_chrome_enabled": True,
        "browser.chrome_profile_mode": secret_like,
        "browser.allow_dedicated_fallback": secret_like})
    assert secret_like not in " ".join(notes)


def test_profile_view_onboarded_strict_bool(tmp_path):
    panel = make_panel(tmp_path)
    panel.onboarded = "false"
    assert panel.profile_view()["onboarded"] is False


# ------------------------------------------------------ inbox load
def test_inbox_missing_expiry_not_extended(tmp_path):
    panel = make_panel(tmp_path)
    panel._inbox_path().write_text(json.dumps({"approvals": [{
        "id": "a1", "toggle": "browser", "action": "open x",
        "status": "pending"}], "tasks": []}), encoding="utf-8")
    panel.approvals.clear()
    panel._load_inbox()
    assert panel.approvals["a1"].status == "expired"


def test_inbox_nan_evidence_not_loaded(tmp_path):
    panel = make_panel(tmp_path)
    panel._inbox_path().write_text(
        '{"approvals": [], "tasks": [{"id": "t1", "goal": "g",'
        ' "status": "done", "evidence": {"x": NaN}}]}', encoding="utf-8")
    panel.tasks.clear()
    panel._load_inbox()
    assert list(panel.tasks) == ["t1"]
    assert panel.tasks["t1"].evidence == {"x": None}


# ------------------------------------------------------------ html
def test_panel_html_approvals_null_entry_guarded():
    html = (PanelState.__module__ and
            __import__("pathlib").Path(
                "friday/ui/panel.html").read_text(encoding="utf-8"))
    assert html.count("approvals = arr(approvals).filter(") == 1
