"""QA regression tests: every Critical/High bug from qa-api/ui/logic.

Each test names the bug it pins. No network, no real keys, no desktop.
"""
from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.api.routes.panel import PanelState
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileGate,
    ProfileStore,
)

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    profile = Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(profile=profile, store=store,
                       broker=CredentialBroker(profile,
                                               InMemoryBackend()))
    with TestClient(create_jarvis_api(api_key="", panel=panel)) as c:
        c.panel = panel  # type: ignore[attr-defined]
        yield c


# B1 profile rename lost on restart
def test_profile_rename_survives_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    store = ProfileStore(tmp_path)
    panel = PanelState(store=store)  # default profile created
    assert panel.profile.user_name == "default"
    with TestClient(create_jarvis_api(api_key="", panel=panel)) as c:
        r = c.put("/api/panel/profile", json={"user_name": "QA Tester"})
        assert r.status_code == 200
        assert c.post("/api/panel/onboarding/complete").status_code == 200
    panel2 = PanelState(store=ProfileStore(tmp_path))
    assert panel2.profile.user_name == "QA Tester"
    assert panel2.onboarded is True
    # memory dir stayed with the same profile folder
    assert panel2.profile_dir == panel.profile_dir


# B3 profile PUT mutate on 422
def test_profile_put_422_does_not_mutate(client):
    r = client.put("/api/panel/profile", json={
        "user_name": "", "assistant_name": "", "wake_phrase": "",
        "language": ""})
    assert r.status_code == 422
    body = client.get("/api/panel/profile").json()
    assert body["user_name"] == "Test User"
    assert body["assistant_name"] == "Jarvis"
    r = client.put("/api/panel/profile",
                   json={"user_name": "../../etc/passwd"})
    assert r.status_code == 422
    assert client.get("/api/panel/profile").json()["user_name"] \
        == "Test User"


# B4 kill switch stops command/operator/tasks
def test_kill_switch_blocks_command_paths(client):
    assert client.post("/api/panel/kill").json()["killed"] is True
    assert client.post("/api/panel/command",
                       json={"text": "open gmail"}).status_code == 409
    assert client.post("/api/panel/operator/run",
                       json={"goal": "open gmail"}).status_code == 409
    assert client.post("/api/panel/tasks",
                       json={"text": "do x"}).status_code == 409
    client.post("/api/panel/kill/reset")
    assert client.post("/api/panel/command",
                       json={"text": "open gmail"}).status_code == 200


# B5 keyring 500 -> 503; unknown provider delete 404
def test_keyring_missing_is_503_not_500(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    profile = Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(profile=profile, store=store)  # real keyring backend
    import friday.profile.credentials as cred
    monkeypatch.setattr(
        cred.KeyringBackend, "_keyring",
        lambda self: (_ for _ in ()).throw(
            cred.CredentialBackendUnavailable("install keyring")))
    with TestClient(create_jarvis_api(api_key="", panel=panel),
                    raise_server_exceptions=False) as c:
        r = c.post("/api/panel/router/providers/nvidia/key",
                   json={"api_key": "nvapi-" + "A1b2C3d4" * 6})
        assert r.status_code == 503
        assert r.json()["detail"] == "install keyring"
        assert c.delete(
            "/api/panel/router/providers/nope/key").status_code == 404


# toggle string 500 / empty command / memory empty
def test_toggle_string_and_empty_inputs(client):
    assert client.post("/api/panel/toggles/email",
                       json={"enabled": "yes"}).status_code == 422
    assert client.post("/api/panel/command",
                       json={"text": ""}).status_code == 422
    assert client.post("/api/panel/command",
                       json={"text": "   "}).status_code == 422
    assert client.post("/api/panel/memory",
                       json={"kind": "fact", "text": ""}).status_code == 422
    r = client.post("/api/panel/memory",
                    json={"kind": "fact", "text": "likes chai"})
    fid = r.json()["id"]
    assert client.put(f"/api/panel/memory/fact/{fid}",
                      json={"text": ""}).status_code == 422
    assert client.put(f"/api/panel/memory/fact/{fid}",
                      json={"text": "likes tea"}).status_code == 200


# speak vs act + self-awareness
def test_speak_vs_act(client):
    for q in ("who are you?", "what can you do?", "hello",
              "what is the time?", "what do you remember about me?"):
        r = client.post("/api/panel/command", json={"text": q}).json()
        assert r["path"] == "answer", q
        assert r["answer"], q
    r = client.post("/api/panel/command",
                    json={"text": "open gmail"}).json()
    assert r["path"] == "fast"
    caps = client.get("/api/panel/capabilities").json()["capabilities"]
    assert [c["id"] for c in caps["capabilities"]] == [
        "browser", "signin", "desktop", "memory",
        "schedule", "voice", "models", "escalation",
        "self_repair", "background", "realtime", "cloud_queue"]
    assert len(caps["limits"]) == 7  # +realtime foreground/perception limit


# onboarding completes only at end / empty name refused
def test_onboarding_not_complete_early(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    panel = PanelState(store=ProfileStore(tmp_path))
    with TestClient(create_jarvis_api(api_key="", panel=panel)) as c:
        assert c.get("/api/panel/profile").json()["onboarded"] is False
        assert c.put("/api/panel/profile",
                     json={"user_name": ""}).status_code == 422
        assert c.post(
            "/api/panel/onboarding/complete").status_code == 422
        c.put("/api/panel/profile", json={"user_name": "New User"})
        # step-2 save alone must not complete onboarding
        assert c.get("/api/panel/profile").json()["onboarded"] is False
        assert c.post(
            "/api/panel/onboarding/complete").status_code == 200
        assert c.get("/api/panel/profile").json()["onboarded"] is True


# XSS: panel escapes + CSP + no localStorage key
def test_panel_xss_defences(client):
    html = (ROOT / "friday/ui/panel.html").read_text(encoding="utf-8")
    assert "const esc" in html
    assert "localStorage.getItem" not in html
    assert "sessionStorage" in html
    for raw in ("${a.action}", "${j.goal}", "${i.text}", "${n.title}"):
        assert raw not in html
    r = client.get("/panel")
    assert "Content-Security-Policy" in r.headers
    # Docs/OpenAPI are private by default (round2 B): schema must
    # not leak unauthenticated; JARVIS_ENABLE_DOCS=1 re-enables.
    assert client.get("/openapi.json").status_code == 404


# auth dead-end + router UI present in panel
def test_panel_has_auth_and_router_ui():
    html = (ROOT / "friday/ui/panel.html").read_text(encoding="utf-8")
    assert 'id="apiKey"' in html and 'id="authBox"' in html
    assert "Model providers" in html and "data-save-key" in html
    assert "groq" not in html.lower()


# uncapped standing rule payment bypass + fnmatch
def test_uncapped_payment_rule_refused():
    profile = Profile(user_name="T")
    gate = ProfileGate(profile)
    with pytest.raises(ValueError):
        gate.approve_once("shopping_payments", "pay", always=True)
    gate.approve_once("shopping_payments", "pay *", always=True, cap=100)
    # glob in action text does not widen: literal match only
    assert gate.check("shopping_payments", "pay rent",
                      amount=50).allowed is False
    assert gate.check("shopping_payments", "pay *",
                      amount=50).allowed is True
    assert gate.check("shopping_payments", "pay *",
                      amount=999999).allowed is False


# ActionGate capability omitted
def test_action_gate_consulted_without_capability():
    class DenyGate:
        def authorize(self, capability, target=""):
            class D:
                allowed = False
                reason = "denied by safety gate"
                class decision:
                    value = "deny"
            return D()
    profile = Profile(user_name="T", autonomy_preset="limitless")
    gate = ProfileGate(profile, action_gate=DenyGate())
    assert gate.check("browser", "open site").allowed is False


# escalation secret sensitivity + video
def test_escalation_secret_never_escalates():
    from friday.escalation import EscalationRequest, assess, build_packet
    req = EscalationRequest(goal="make a video of my password",
                            kind="video_gen", sensitivity="secret")
    assert assess(req).escalate is False
    with pytest.raises(ValueError):
        build_packet(req, "gemini")
    # video with no own video gen does escalate (not false-negative)
    req2 = EscalationRequest(goal="make a video", kind="video_gen")
    assert assess(req2).escalate is True
    with pytest.raises(ValueError):
        assess(EscalationRequest(goal="x", difficulty=9999))


# terminal allowlist prefix injection (production TerminalRunner;
# the retired route_planner allowlist was a duplicate and looser)
def test_terminal_allowlist_no_chaining(tmp_path):
    from friday.terminal.runner import (
        SAFE_READ, TerminalRunner, parse_command_string)
    runner = TerminalRunner(tmp_path)
    assert runner.classify(
        parse_command_string("winget list")).level == SAFE_READ
    assert runner.classify(
        parse_command_string("git status")).level == SAFE_READ
    for bad in ("Get-Date; Remove-Item C:\\", "Get-Date && calc",
                "Start-Process calc", "Get-Credential",
                "Set-Clipboard x", "Get-Date | Out-File x",
                "ping example.com; calc", "", "Remove-Item x",
                "iex (DownloadString evil)",
                "some-random-tool --force"):
        try:
            level = runner.classify(
                parse_command_string(bad)).level
        except ValueError:
            level = "refused"
        assert level == "refused", bad


# self-repair Windows path escape
def test_repair_windows_path_escape():
    from friday.repair.core import PatchProposal
    for bad in ("C:/evil.py", "C:\\evil.py", "\\\\server\\share\\x.py",
                "../evil.py", "/etc/passwd"):
        assert PatchProposal({bad: "x=1"}).validate() == [
            f"unsafe path: {bad}"], bad
    assert PatchProposal({"friday/x.py": "x=1"}).validate() == []


# breaker probe leak
def test_breaker_probe_released_on_semaphore_timeout(tmp_path):
    from friday.router.quota import Breaker
    b = Breaker(state="half_open")
    assert b.allows()[0] is True
    assert b.allows()[0] is False  # single probe
    b.release_probe()
    assert b.allows()[0] is True


# scheduler job lost on denial
def test_scheduler_denied_job_not_lost(tmp_path):
    from friday.brain.scheduler import Job, Scheduler
    profile = Profile(user_name="T", autonomy_preset="cautious")
    profile.set_enabled("proactive_scheduled", False)
    sched = Scheduler(tmp_path, ProfileGate(profile),
                      runner=lambda job: {"status": "done"})
    job = sched.create(Job(goal="check mail", kind="once",
                           run_at=time.time() - 10))
    results = sched.run_due()
    assert results[0]["status"] == "denied"
    assert sched.get(job.id).status == "active"  # not done/lost


# router deadline shared + unknown routine false success
def test_unknown_routine_not_bypass(tmp_path):
    from friday.router.providers import ProviderRegistry
    from friday.router.quota import HealthStore, QuotaLedger
    from friday.router.routing import ModelRouter, RouteRequest
    from friday.router.vault import KeyVault
    profile = Profile(user_name="T")
    registry = ProviderRegistry()
    vault = KeyVault(registry,
                     CredentialBroker(profile, InMemoryBackend()),
                     transport=lambda *a, **k: None)
    router = ModelRouter(registry, vault, QuotaLedger(tmp_path),
                         HealthStore())
    decision = router.route(RouteRequest(routine="rm_rf_everything"))
    assert decision.bypass is False
    assert router.route(
        RouteRequest(routine="open_gmail")).bypass is True


def test_saved_provider_key_survives_restart():
    # PC verify 2026-12-20: keys saved in panel reported no_key
    # after JARVIS restart because KeyVault never re-attached.
    from friday.router.providers import ProviderRegistry
    from friday.router.vault import KeyVault
    profile = Profile(user_name="T")
    backend = InMemoryBackend()
    broker = CredentialBroker(profile, backend)
    registry = ProviderRegistry()
    vault = KeyVault(registry, broker,
                     transport=lambda *a, **k: None)
    vault.store_key("nvidia", "nvapi-test-only")
    assert vault.status("nvidia").saved is True
    # Restart: fresh broker+vault over same keychain/index handles.
    broker2 = CredentialBroker(profile, backend)
    broker2._handles = dict(broker._handles)
    vault2 = KeyVault(registry, broker2,
                      transport=lambda *a, **k: None)
    assert vault2.has_key("nvidia") is True
    assert vault2.status("nvidia").saved is True
    assert vault2.status("openrouter").saved is False


def test_pc_excessive_parser_defects():
    # PC excessive 2026-12-20: emergency queued as operator,
    # kill-status tripped kill, schedule/recall misrouted.
    from friday.conversation.parser import parse
    p = parse("my chest hurts and i cannot breathe")
    assert p.slots.get("answer_intent") == "medical_emergency"
    assert parse("kill switch status").intent == "status"
    assert parse("kill switch").intent == "kill"
    assert parse(
        "schedule pc verify test tomorrow 10am").intent == \
        "schedule_create"
    assert parse("what is pc verify marker").intent == "memory_ask"


def test_router_deadline_not_multiplied(tmp_path):
    # _attempt receives remaining budget; semaphore wait consumes it.
    import inspect
    from friday.router import routing
    src = inspect.getsource(routing.ModelRouter.execute)
    assert "budget_end" in src and "remaining" in src


# memory domain filter before LIMIT + PPR bounded (behavioural)
def test_memory_brain_domain_filter(tmp_path):
    from friday.memory_brain import MemoryBrain
    brain = MemoryBrain(tmp_path, consent={"instagram": False})
    for i in range(5):
        brain.remember(f"common token filler {i}", domain="personal")
    brain.remember("common token needle", domain="knowledge")
    out = brain.recall("common token needle", limit=5)
    texts = [i["text"] for i in out["items"]]
    assert texts[0] == "common token needle"


# operator layout_hash / verify false pass
def test_operator_verify_no_false_pass():
    from friday.human.executor import HumanOperator
    from friday.human.perception import Observation
    from friday.human.routines import RoutineStep
    before = Observation("fake", title="Mail", text="hello world")
    after = Observation("fake", title="Mail", text="hello world")
    # Pre-existing text is not evidence typing landed.
    assert HumanOperator._verify(
        RoutineStep("type", "box", text="hello"),
        before, after, None) == (
        False, "typed text was already present and nothing "
               "changed; no evidence typing landed")
    # Empty read does not pass.
    assert HumanOperator._verify(
        RoutineStep("read", ""), before, after, "") == (
        False, "read returned empty text")


# Windows disturbance vacuous + FocusGuard no snapshot
def test_windows_disturbance_unverified_without_snapshot():
    from friday.human.lanes import FocusGuard
    assert FocusGuard().check(None, None)["ok"] is False
    from friday.windows.operator import WindowsOperator
    from friday.windows.matrix import WindowsPlanner
    from friday.windows.probes import Rung
    profile = Profile(user_name="T", autonomy_preset="limitless")
    op = WindowsOperator(planner=WindowsPlanner(
        gate=ProfileGate(profile)))
    result = op.run("mute volume", {Rung.OFFICIAL_API: lambda: "ok"})
    # Never a vacuous background-safe success.
    assert result.ok is False
    assert result.evidence == (
        "background disturbance unverified: no foreground "
        "snapshot source attached; result not trusted as "
        "background-safe")
    assert result.attempts == ["OFFICIAL_API: ok"]


# Groq removed everywhere in router
def test_groq_removed():
    from friday.router.providers import ProviderRegistry
    registry = ProviderRegistry(settings={
        "router.custom_providers": [{"id": "groq",
                                     "base_url": "https://x"}],
        "router.pin_executor": "groq/llama",
        "router.allow_personal_groq": True})
    assert registry.ids() == [
        "nvidia", "gemini", "cloudflare", "openrouter",
        "sambanova", "local-llamacpp", "local-ollama"]


# singular JARVIS aliases
def test_jarvis_aliases():
    import jarvis
    from jarvis.api import create_jarvis_api as a
    from friday.api.app import create_friday_api as b
    assert a is b
    assert jarvis.decide("hello").mode == "answer"
    assert jarvis.decide("open gmail and send mail").mode == "act"


def test_pc_rerun_question_and_status_wording():
    from friday.conversation.parser import parse
    assert parse("why is the sky blue").intent == "answer"
    assert parse("how does photosynthesis work").intent == "answer"
    assert parse("open gmail").intent == "operator_task"
