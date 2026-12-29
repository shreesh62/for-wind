"""Audit fixes40 panelapi holdouts: voice kill wiring, strict-bool
fabricated success, corrupt-state-as-clean, secret echo, bounds and
huge-int crashes across api/ui/onboarding/profile. Synthetic/fake
only; voice off, no network/browser/mic/speaker."""
from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.api.dependencies import (
    AuthFailureLimiter, _origin_allowed, json_safe_bounded)
from friday.api.routes.panel import Approval, PanelState, PanelTask
from friday.api.server import kernel_enabled, resolve_host_port
from friday.api.singular import SingularMemory, execute_text
from friday.onboarding.models import ModelDownloader, ModelSpec
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore)
from friday.profile.autonomy import (
    ProfileDecision, ProfileGate, hard_floor_kind)
from friday.profile.model import StandingRule, slugify
from friday.profile.registry import (
    SettingSpec, SettingsRegistry, migrate_settings)
from friday.profile.store import _strip_secrets

SECRET = "sk-" + "a" * 40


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
        profile=profile, store=store, production=False,
        broker=CredentialBroker(profile, InMemoryBackend()))


def client_for(panel):
    return TestClient(create_jarvis_api(api_key="", panel=panel),
                      raise_server_exceptions=False)


# ---------------------------------------------------------- voice
def test_panel_voice_pipeline_sees_kill_switch(tmp_path):
    panel = make_panel(tmp_path)
    assert panel.voice.kill_checker is not None
    assert panel.voice._kill_blocked() is False
    panel.kill.trip()
    assert panel.voice._kill_blocked() is True
    panel.kill.reset()
    assert panel.voice._kill_blocked() is False


# ------------------------------------------------- auth/origin/data
def test_empty_configured_cors_list_allows_no_ws_origin():
    assert _origin_allowed("http://127.0.0.1:9999", []) is False
    assert _origin_allowed("http://127.0.0.1:9999/path", None) is False
    assert _origin_allowed("http://127.0.0.1:99999", None) is False
    assert _origin_allowed("http://127.0.0.1:8801", None) is True


def test_json_safe_redacts_common_secret_keys_not_innocent():
    out = json_safe_bounded({
        "pin": "1234", "cookie": "c=1", "authorization": "Bearer x",
        "session_id": "s", "otp": "9", "shipping": "fast"})
    assert out["pin"] == out["cookie"] == "[redacted]"
    assert out["authorization"] == out["session_id"] == "[redacted]"
    assert out["otp"] == "[redacted]"
    assert out["shipping"] == "fast"


def test_json_safe_key_collisions_do_not_overwrite():
    out = json_safe_bounded({True: "bool", "True": "str",
                             1.5: "a", 2.5: "b"})
    assert "bool" in out.values() and "str" in out.values()
    assert "a" in out.values() and "b" in out.values()
    big = {"...": "mine"}
    big.update({f"k{i}": i for i in range(40)})
    out = json_safe_bounded(big)
    assert out["..."] == "mine"
    assert any("more keys truncated" in str(v)
               for v in out.values())


def test_auth_limiter_corrupt_bounds_and_clock():
    limiter = AuthFailureLimiter(
        window_s=float("nan"), limit=-1, max_ips=0,
        clock=lambda: float("nan"))
    assert limiter.is_blocked("1.2.3.4") is False
    assert limiter.record_failure("1.2.3.4") is False
    assert limiter.tracked_ips() == 1


# ------------------------------------------------------- singular
def test_singular_slots_require_exact_true():
    ran = []
    ctx = SimpleNamespace(
        command_slots=SimpleNamespace(
            acquire=lambda blocking=False: "false",
            release=lambda: ran.append("released")),
        panel=SimpleNamespace(
            handle_command_text=lambda t: ran.append(t) or
            {"answer": "ok"}))
    result = execute_text(ctx, "hello")
    assert result["status"] == "busy"
    assert ran == []


def test_singular_task_bounded_and_redacted():
    ctx = SimpleNamespace(
        command_slots=None, panel_injected=True,
        panel=SimpleNamespace(conversation=SimpleNamespace(
            handle=lambda t, **k: {
                "answer": "x" * 50000,
                "task": {"note": SECRET,
                         "items": list(range(10000))}})))
    result = execute_text(ctx, "hello")
    assert len(result["text"]) <= 20000
    assert SECRET not in json.dumps(result)
    assert len(result["task"]["items"]) <= 33


def test_singular_memory_search_failure_and_huge_turn():
    def boom(*a, **k):
        raise RuntimeError("boom")
    panel = SimpleNamespace(
        memory=SimpleNamespace(search=boom), memory_brain=None)
    mem = SingularMemory(panel)
    assert mem.get_context("query").to_prompt_string() == ""
    events = []
    panel.memory = SimpleNamespace(
        add_event=lambda text, **k: events.append(text))
    mem.record_turn(10 ** 5000, "ok")
    assert events and "ok" in events[0]


# --------------------------------------------------------- status
def test_status_corrupt_kill_is_unknown_not_idle(tmp_path):
    panel = make_panel(tmp_path)
    panel.kill = SimpleNamespace(tripped="false")
    panel.paused = "false"
    with client_for(panel) as c:
        body = c.get("/api/status").json()
    assert body["mode"] == "unknown"
    assert body["online"] is False


def test_broadcast_corrupt_clients_does_not_mask_command(tmp_path):
    from friday.api.routes.commands import _broadcast
    ctx = SimpleNamespace(ws_clients=12345)
    import asyncio
    assert asyncio.run(_broadcast(ctx, {"type": "x"})) is None
    assert ctx.ws_clients == 12345  # registry left untouched
    # Neighbour: a live list delivers to good clients and
    # drops dead ones, so corrupt-registry silence is a lane,
    # not broadcast being a no-op in general.
    sent = []

    class Good:
        async def send_json(self, message):
            sent.append(message)

    class Dead:
        async def send_json(self, message):
            raise RuntimeError("gone")

    good, dead = Good(), Dead()
    ctx2 = SimpleNamespace(ws_clients=[dead, good])
    asyncio.run(_broadcast(ctx2, {"type": "y"}))
    assert sent == [{"type": "y"}]
    assert ctx2.ws_clients == [good]


# --------------------------------------------------------- server
def test_kernel_env_value_not_echoed(monkeypatch, capsys):
    monkeypatch.setenv("JARVIS_USE_KERNEL_EXECUTION", SECRET)
    assert kernel_enabled() is True
    assert SECRET not in capsys.readouterr().out


@pytest.mark.parametrize("host", [True, 123, b"localhost",
                                  10 ** 5000, "x" * 300],
                         ids=["bool", "int", "bytes",
                              "huge-int", "long"])
def test_resolve_host_rejects_corrupt_host(host):
    with pytest.raises(ValueError):
        resolve_host_port(host, 8801)


# -------------------------------------------------------- profile
def test_registry_corrupt_secret_flag_fails_closed():
    registry = SettingsRegistry()
    spec = SettingSpec(key="x.y", type="choice", default="a",
                       description="d",
                       choices=["a", SECRET], secret=False)
    registry.register(spec)
    object.__setattr__(spec, "secret", "false")
    with pytest.raises(ValueError):
        registry.resolve({"x.y": "a"})
    assert SECRET not in json.dumps(registry.json_schema())


def test_migration_corrupt_modern_fallback_not_flipped_to_consent():
    migrated, _notes = migrate_settings({
        "background.dedicated_chrome_enabled": True,
        "browser.allow_dedicated_fallback": "false"})
    assert migrated.get("browser.allow_dedicated_fallback") \
        is not True
    assert migrated.get("browser.chrome_profile_mode") \
        != "dedicated_fallback"


def test_slug_colliding_profiles_load_and_save_own_folder(tmp_path):
    store = ProfileStore(tmp_path)
    first = Profile(user_name="A B")
    first.assistant_name = "First"
    store.create(first)
    second = Profile(user_name="a-b")
    second.assistant_name = "Second"
    store.create(second)
    assert store.load("a-b").user_name == "a-b"
    assert store.load("A B").assistant_name == "First"
    second.assistant_name = "Second2"
    store.save(second)
    assert store.load("A B").assistant_name == "First"
    assert store.load("a-b").assistant_name == "Second2"
    store.set_active("a-b")
    assert store.load(store.active_profile()).user_name == "a-b"


def test_strip_secrets_drops_secret_shaped_keys():
    out = _strip_secrets({SECRET: "v", "plain": 1})
    assert SECRET not in json.dumps(out)
    assert out["plain"] == 1


def test_slugify_reserved_and_bounded():
    assert slugify("CON") != "con"
    assert slugify("aux") != "aux"
    assert len(slugify("a " * 200)) <= 64
    assert slugify("a " * 200) != slugify("a " * 199 + "b")


@pytest.mark.parametrize("rule", [
    {"toggle": "nope", "action_pattern": "x"},
    {"toggle": "browser", "action_pattern": ""},
    {"toggle": "browser", "action_pattern": "x",
     "note": "n" * 5000},
])
def test_standing_rule_from_dict_validates(rule):
    with pytest.raises(ValueError):
        StandingRule.from_dict(rule)


def test_decision_to_dict_retypes_corrupt_fields():
    decision = ProfileDecision(True, False, False, "ok", "browser")
    object.__setattr__(decision, "allowed", "false")
    object.__setattr__(decision, "reason", SECRET)
    out = decision.to_dict()
    assert out["allowed"] is False
    assert SECRET not in json.dumps(out)


def test_hard_floor_huge_int_capability_no_crash():
    assert hard_floor_kind("browser", "open",
                           capability=10 ** 5000) is None
    assert hard_floor_kind("browser", 10 ** 5000) is None


def test_approve_once_expired_duplicate_not_returned(tmp_path):
    profile = Profile(user_name="Test User")
    gate = ProfileGate(profile)
    past = "2000-01-01T00:00:00+00:00"
    rule = gate.approve_once("browser", "open example",
                             always=True, expires_at=past)
    fresh = gate.approve_once("browser", "open example",
                              always=True, expires_at=past)
    assert fresh is not rule
    assert rule not in profile.standing_rules


def test_reattach_empty_backend_value_no_phantom_handle():
    profile = Profile(user_name="Test User")
    backend = InMemoryBackend()
    broker = CredentialBroker(profile, backend)
    backend.set(broker._scoped("provider:x"), "u", "")
    assert broker.reattach_if_present("provider:x", "u") is None


# ----------------------------------------------------- onboarding
def test_corrupt_hash_flag_same_size_file_not_installed(tmp_path):
    import hashlib
    spec = ModelSpec(
        id="m", role="r", filename="m.bin",
        url="https://example.invalid/m.bin", licence="MIT",
        approx_bytes=5, exact_bytes=5,
        sha256=hashlib.sha256(b"world").hexdigest(),
        hash_verified="false")
    (tmp_path / "m.bin").write_bytes(b"hello")
    downloader = ModelDownloader(tmp_path)
    assert downloader.installed(spec) is False
    assert downloader.state(spec, verify=True)["status"] \
        != "installed"


# ---------------------------------------------------------- panel
def test_expired_approval_not_listed_pending_uncapped(tmp_path):
    panel = make_panel(tmp_path)
    panel._add_approval(Approval(
        id="old", toggle="browser", action="open x",
        expires_at=1.0))
    for i in range(60):
        panel._add_approval(Approval(
            id=f"a{i}", toggle="browser", action="open x",
            expires_at=time.time() + 3600))
    with client_for(panel) as c:
        body = c.get("/api/panel/approvals").json()
    ids = [a["id"] for a in body["approvals"]]
    assert "old" not in ids
    assert len(ids) == 60  # approvals remain uncapped
    assert body["truncated"] is False


def test_unknown_settings_key_not_echoed(tmp_path):
    panel = make_panel(tmp_path)
    with client_for(panel) as c:
        r = c.put("/api/panel/settings",
                  json={"settings": {"totally.unknown.key": 1}})
    assert r.status_code == 422
    assert "totally.unknown.key" not in r.text


def test_progress_truthiness_not_requested(tmp_path):
    panel = make_panel(tmp_path)
    panel.progress.get = lambda task_id: {"id": task_id}
    panel.progress.request_cancel = lambda task_id: "false"
    panel.progress.request_pause = lambda task_id: "false"
    panel.progress.request_resume = lambda task_id: "false"
    with client_for(panel) as c:
        assert c.post("/api/panel/progress/t1/cancel").json()[
            "cancel_requested"] is False
        assert c.post("/api/panel/progress/t1/pause").json()[
            "pause_requested"] is False
        assert c.post("/api/panel/progress/t1/resume").json()[
            "resumed"] is False


def test_job_and_notification_truthiness_not_success(tmp_path):
    panel = make_panel(tmp_path)
    panel.scheduler.cancel = lambda job_id: "false"
    panel.scheduler.mark_read = lambda ref: "false"
    with client_for(panel) as c:
        assert c.delete("/api/panel/jobs/j1").status_code == 404
        assert c.post(
            "/api/panel/notifications/n1/read").status_code == 404


def test_memory_truthiness_not_success(tmp_path):
    panel = make_panel(tmp_path)
    panel.memory.update = lambda kind, ref, text: "false"
    panel.memory.delete = lambda kind, ref: "false"
    with client_for(panel) as c:
        assert c.put("/api/panel/memory/fact/r1",
                     json={"text": "hello"}).status_code == 404
        assert c.delete(
            "/api/panel/memory/fact/r1").status_code == 404


def test_repair_rollback_truthiness_not_success(tmp_path):
    panel = make_panel(tmp_path)
    panel.repair.rollback = lambda snapshot_id: "false"
    with client_for(panel) as c:
        r = c.post("/api/panel/repair/rollback/s1")
    assert r.status_code == 404


def test_ability_load_none_not_loaded(tmp_path):
    panel = make_panel(tmp_path)
    panel.abilities.load = lambda ability_id: None
    panel.abilities.status = lambda ability_id: {"state": "ready"}
    with client_for(panel) as c:
        r = c.post("/api/panel/abilities/x/load")
    assert r.status_code == 409


def test_scheduled_compound_briefing_not_fabricated_done(tmp_path):
    panel = make_panel(tmp_path)
    panel.briefing = lambda: {"text": "BRIEFING TEXT"}
    panel.fastpath.route = lambda goal: SimpleNamespace(
        handled=False, routine="", args={})
    panel.planner.plan_sync = lambda goal: SimpleNamespace(
        steps=[], toggle="browser", rationale="")
    result = panel._run_job_inner(SimpleNamespace(
        goal="email the briefing to mom", id="j1"))
    assert result["status"] != "done"
    assert "BRIEFING TEXT" not in json.dumps(result)
    pure = panel._run_job_inner(SimpleNamespace(
        goal="morning briefing", id="j2"))
    assert pure["status"] == "done"


def test_approval_and_task_to_dict_sanitised():
    approval = Approval(
        id="a1", toggle="browser", action="open x",
        detail=SECRET, amount=float("nan"), status="pending")
    out = approval.to_dict()
    assert out["amount"] is None
    assert SECRET not in json.dumps(out)
    task = PanelTask(id="t1", goal="g", status="done",
                     result=SECRET,
                     evidence={"n": 10 ** 5000, "note": SECRET})
    out = task.to_dict()
    assert SECRET not in json.dumps(out)
    assert out["evidence"]["n"] is None


def test_model_answer_truthiness_not_answer(tmp_path):
    panel = make_panel(tmp_path)
    panel._answer_messages = lambda *a, **k: ([], "low", "en")
    panel.router_adapter.complete_text = lambda **k: \
        SimpleNamespace(ok="false", text="fabricated")
    assert panel._model_answer("hi") == ""


def test_recall_context_search_failure_guarded(tmp_path):
    panel = make_panel(tmp_path)

    def boom(*a, **k):
        raise RuntimeError("boom")
    panel.memory.search = boom
    panel.memory_brain = SimpleNamespace(
        core_context=lambda: {"blocks": []},
        pack_context=lambda q: {"index_lines": []})
    assert panel.recall_context("query") == ""


def test_frontend_progress_unknown_state_rendering():
    from pathlib import Path
    html = (Path(__file__).resolve().parents[2]
            / "friday" / "ui" / "panel.html").read_text(
                encoding="utf-8")
    assert 'typeof st !== "string" ? "Unknown"' in html
    assert 't && typeof t === "object"' in html
    assert 'st && typeof st === "object"' in html
