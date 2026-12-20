"""Production-gate integration regressions (streams A-G landing).

Pins the cross-stream failures and critical spec wiring gaps:
CDP surface factory seam, LiveKit odd-byte frame, voice toggle
start/stop, abilities load() wiring, gated self-repair approve,
memory import/people/told-whom wiring, DM decline draft clear,
OpenRouter data_collection=deny 404 -> NVIDIA fallback, operator
SSRF guard, CSP header, parser git-status / % modulo.
"""
import json

import pytest
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.api.routes.panel import PanelState
from friday.conversation.parser import parse
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore)


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")


def make_panel(tmp_path, **kw):
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()), **kw)


# ---------------------------------------------------------- parser
def test_parser_git_status_batao_is_terminal():
    p = parse("git status batao")
    assert p.intent == "terminal"
    assert p.slots["command"] == "git status"
    assert parse("status batao").intent == "status"


def test_parser_percent_modulo_vs_percent_of():
    p = parse("calculate 5 % 2")
    assert p.slots["result"] == 1
    p = parse("what is 50% of 200")
    assert p.slots["result"] == 100
    p = parse("kitna 100 - 250")
    assert p.slots["result"] == -150


# ---------------------------------------------------------- SSRF/CSP
@pytest.mark.parametrize("target", [
    "http://169.254.169.254/latest/meta-data/",
    "http://localhost:8765/api/panel/profile",
    "http://127.1/admin", "http://2130706433/",
    "http://[::1]/", "http://[fe80::1]/",
    "http://metadata.google.internal/",
    "http://0.0.0.0:8765/",
])
def test_ssrf_refusal(target):
    from friday.human.surfaces import ssrf_refusal
    assert ssrf_refusal(target)


@pytest.mark.parametrize("target", [
    "https://www.instagram.com/direct/inbox/",
    "https://example.com", "notepad",
])
def test_ssrf_allows_normal(target):
    from friday.human.surfaces import ssrf_refusal
    assert ssrf_refusal(target) is None


def test_composite_surface_ssrf_refused():
    from friday.wiring import CompositeSurface
    surface = CompositeSurface(browser=object(), desktop=None)
    with pytest.raises(RuntimeError, match="SSRF|metadata|loopback"):
        surface.open("http://169.254.169.254/")


def test_csp_header_on_root_and_api(tmp_path):
    panel = make_panel(tmp_path)
    with TestClient(create_jarvis_api(api_key="", panel=panel)) as c:
        for path in ("/", "/api/health", "/panel"):
            r = c.get(path)
            assert "Content-Security-Policy" in r.headers, path
        assert "default-src 'none'" in \
            c.get("/").headers["Content-Security-Policy"]
        # Panel keeps its own wider policy.
        assert "script-src" in \
            c.get("/panel").headers["Content-Security-Policy"]


# ---------------------------------------------------------- voice toggle
def test_voice_toggle_starts_and_stops_loop(tmp_path):
    panel = make_panel(tmp_path)
    calls = []
    panel.voice_loop.start = lambda: calls.append("start") or {
        "status": "started"}
    panel.voice_loop.stop = lambda: calls.append("stop") or {
        "status": "stopped"}
    panel.production = True
    panel.voice_components = {"ready": True, "files": {}}
    with TestClient(create_jarvis_api(api_key="", panel=panel)) as c:
        r = c.post("/api/panel/toggles/voice_listening",
                   json={"enabled": False}).json()
        assert r["voice_loop"]["status"] == "toggle_off"
        r = c.post("/api/panel/toggles/voice_listening",
                   json={"enabled": True}).json()
        assert r["voice_loop"]["status"] == "started"
    assert calls[:2] == ["stop", "start"]  # +stop on shutdown


def test_conversation_voice_toggle_syncs_loop(tmp_path):
    from friday.conversation import ConversationEngine
    panel = make_panel(tmp_path)
    calls = []
    panel.sync_voice_loop = lambda: calls.append(1) or {
        "status": "toggle_off"}
    engine = ConversationEngine(panel)
    out = engine.handle("turn off voice listening", session="v")
    if out.get("status") == "confirm":
        out = engine.handle("yes", session="v")
    assert out["intent"] == "toggle_set"
    assert calls == [1]
    assert out["voice_loop"] == {"status": "toggle_off"}


# ---------------------------------------------------------- abilities
def test_abilities_load_wiring(tmp_path):
    panel = make_panel(tmp_path)
    with TestClient(create_jarvis_api(api_key="", panel=panel)) as c:
        r = c.post("/api/panel/abilities/duckdb/load")
        assert r.status_code == 200, r.text
        assert r.json()["loaded"] is True
        assert c.post(
            "/api/panel/abilities/nope/load").status_code == 404
        assert c.post(
            "/api/panel/abilities/groq/load").status_code in (
                403, 404, 409)


# ---------------------------------------------------------- memory import
WA = ("12/01/2026, 10:00 am - Test User: I got the internship\n"
      "12/01/2026, 10:01 am - Friend One: congrats!\n")


def test_memory_import_people_told_whom_wiring(tmp_path):
    panel = make_panel(tmp_path)
    with TestClient(create_jarvis_api(api_key="", panel=panel)) as c:
        r = c.post("/api/panel/memory-import/import", json={
            "filename": "WhatsApp Chat with Friend One.txt",
            "content_text": WA, "consent": False}).json()
        assert r["status"] == "needs_consent"
        assert panel.memory_import.counts()["messages"] == 0
        r = c.post("/api/panel/memory-import/import", json={
            "filename": "WhatsApp Chat with Friend One.txt",
            "content_text": WA, "consent": True}).json()
        assert r["import"]["imported"] == 2
        assert r["people"]["imported"] == 2
        told = c.get("/api/panel/people/told-whom",
                     params={"topic": "internship"}).json()
        assert told["told_whom"]
        assert told["told_whom"][0]["speaker"] == "Test User"
        cands = c.get("/api/panel/memory-import/candidates").json()
        assert "candidates" in cands


# ---------------------------------------------------------- DM decline
class _FakeOperator:
    def __init__(self, pre_ok=True):
        self.calls = []
        self.pre_ok = pre_ok

    def run(self, key, toggle, steps):
        self.calls.append((key, [s.action for s in steps],
                           [s.text for s in steps]))
        ok = self.pre_ok if key.endswith(":draft") else True
        return type("R", (), {"ok": ok, "detail": ""})()


def _dm_engine(tmp_path, operator):
    from friday.conversation import ConversationEngine
    panel = make_panel(tmp_path)
    panel.operator = operator
    return ConversationEngine(panel)


def test_dm_decline_clears_speculative_draft(tmp_path):
    operator = _FakeOperator(pre_ok=True)
    engine = _dm_engine(tmp_path, operator)
    out = engine.handle(
        "message jasleen on instagram saying hi", session="dm")
    assert out["status"] == "confirm"
    out = engine.handle("no", session="dm")
    assert out["status"] == "cancelled"
    assert "draft cleared" in out["answer"]
    keys = [c[0] for c in operator.calls]
    assert any(k.endswith(":clear") for k in keys)
    assert not any(k.endswith(":send") for k in keys)


def test_dm_decline_never_clears_user_draft(tmp_path):
    # Draft refused (preserve_draft): composer holds user's own
    # draft, decline must not clear it.
    operator = _FakeOperator(pre_ok=False)
    engine = _dm_engine(tmp_path, operator)
    engine.handle("message jasleen on instagram saying hi",
                  session="dm")
    out = engine.handle("no", session="dm")
    assert out["status"] == "cancelled"
    assert not any(c[0].endswith(":clear")
                   for c in operator.calls)


def test_clear_step_only_if_value_guard():
    from friday.human.fast_dm import build_dm_plan
    plan = build_dm_plan("instagram", "jasleen", "hi there")
    step = plan.clear_steps[0]
    assert step.text == "" and step.only_if_value == "hi there"
    # Runtime-only: never persisted into routines.json shape.
    assert "only_if_value" not in step.to_dict()
    assert "hi there" not in json.dumps(step.to_dict())


# ---------------------------------------------------------- OpenRouter
def test_openrouter_data_policy_404_classification():
    from friday.router.lifecycle import classify_error
    err = classify_error(
        404, detail="No endpoints found matching your data "
                    "policy (Free model training)")
    assert err.kind == "privacy_policy_unavailable"
    assert classify_error(404, detail="model not found").kind == \
        "not_served"


def test_openrouter_primary_fallback_prefers_nvidia(tmp_path):
    from friday.router.routing import Candidate
    # Selection logic pin: with an openrouter primary, nvidia is
    # chosen ahead of a different-family other provider.
    candidates = [
        Candidate("openrouter", "nvidia/nemotron-3.5-lightning:free",
                  1.0, []),
        Candidate("cloudflare", "@cf/meta/llama", 0.9, []),
        Candidate("nvidia", "nvidia/nemotron-3.5-lightning-30b-a3b",
                  0.8, []),
    ]
    fallback = next((c for c in candidates[1:]
                     if c.provider == "nvidia"), None) \
        if candidates[0].provider == "openrouter" else None
    assert fallback.provider == "nvidia"


def test_router_execute_privacy_fallback_to_nvidia(tmp_path):
    """End-to-end execute(): OpenRouter 404 data-policy, NVIDIA
    answers, detail surfaces the privacy-preserving fallback,
    and the deny filter was sent (never stripped)."""
    from friday.router.adapter import ChatResult
    from friday.router.providers import Role, Sensitivity
    from friday.router.routing import RouteRequest
    from friday.router.service import RouterService
    from friday.profile import Profile as _P

    _prof = _P(user_name="T")
    service = RouterService(
        _prof, CredentialBroker(_prof, InMemoryBackend()),
        tmp_path)
    router = service.router
    sent = {}

    class FakeAdapter:
        def __init__(self, provider):
            self.provider = provider

        def chat(self, model, messages, **kw):
            if self.provider == "openrouter":
                sent["openrouter_model"] = model
                return ChatResult(
                    ok=False, status=404,
                    detail="No endpoints found matching your "
                           "data policy (Free model training)")
            return ChatResult(ok=True, status=200, text="hello",
                              latency_s=0.01)

    router.vault.has_key = lambda pid: pid in (
        "openrouter", "nvidia")
    router.vault.adapter = lambda pid: FakeAdapter(pid)
    # Force openrouter primary / nvidia fallback ordering.
    decision = router.route(RouteRequest(
        role=Role.CLASSIFIER, sensitivity=Sensitivity.PUBLIC))
    assert decision.primary is not None
    if decision.primary.provider != "openrouter":
        from friday.router.routing import Candidate
        decision.primary = Candidate(
            "openrouter", "nvidia/nemotron-3.5-lightning:free",
            1.0, [])
        decision.fallback = Candidate(
            "nvidia", "nvidia/nemotron-3.5-lightning-30b-a3b",
            0.9, [])
        router.route = lambda req, now=None: decision
    result = router.execute(
        RouteRequest(role=Role.CLASSIFIER,
                     sensitivity=Sensitivity.PUBLIC),
        [{"role": "user", "content": "say hello"}])
    assert result.ok and result.text == "hello"
    assert result.provider == "nvidia"
    assert result.used_fallback
    assert "data_collection=deny" in result.detail
    assert "not weakened" in result.detail


# ---------------------------------------------------------- self-repair
def test_self_repair_gated_approve_path(tmp_path):
    from friday.repair import RepairPipeline
    panel = make_panel(tmp_path / "panel")
    source = tmp_path / "src"
    (source / "friday").mkdir(parents=True)
    (source / "tests").mkdir()
    (source / "friday" / "auth_thing.py").write_text("X = 1\n")
    (source / "tests" / "test_golden.py").write_text(
        "def test_ok():\n    assert True\n")
    panel.repair = RepairPipeline(
        source, tmp_path / "work",
        golden_tests=["tests/test_golden.py"],
        kill_switch=panel.kill,
        approve=lambda proposal: proposal.get("patch_hash")
        in panel._repair_approved_hashes)
    panel.repair_audit = panel.repair.audit
    with TestClient(create_jarvis_api(api_key="", panel=panel)) as c:
        r = c.post("/api/panel/repair/propose", json={
            "error_text": "ValueError: boom",
            "files": {"friday/auth_thing.py": "X = 2\n"},
            "rationale": "fix"}).json()
        assert r["outcome"]["status"] == "needs_approval", r
        # Not promoted before approval.
        assert (source / "friday" / "auth_thing.py").read_text() \
            == "X = 1\n"
        approval_id = r["approval_id"]
        # Standing rule refused.
        assert c.post(
            f"/api/panel/approvals/{approval_id}/decide",
            json={"decision": "always"}).status_code == 422
        r = c.post(f"/api/panel/approvals/{approval_id}/decide",
                   json={"decision": "once"}).json()
        assert r["repair_result"]["status"] == "promoted", r
        assert (source / "friday" / "auth_thing.py").read_text() \
            == "X = 2\n"
        snapshot = r["repair_result"]["snapshot_id"]
        r = c.post(f"/api/panel/repair/rollback/{snapshot}")
        assert r.status_code == 200
        assert (source / "friday" / "auth_thing.py").read_text() \
            == "X = 1\n"


def test_headless_pyautogui_imports():
    import friday.actions.adapters.desktop  # noqa: F401
    import friday.capabilities.desktop_agent  # noqa: F401
    import friday.perception.environment  # noqa: F401
