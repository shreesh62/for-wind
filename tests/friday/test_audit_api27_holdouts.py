"""Audit api27 holdouts: legacy API surface honesty/bounds.

Fake/monkeypatch/TestClient only; no real API calls, no PC.
Each test names a defect class that failed on base e05b748.
"""
import asyncio
import sys
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

KEY = "test-key-123"
H = {"X-API-Key": KEY}


@pytest.fixture(autouse=True)
def _no_unauth(monkeypatch):
    monkeypatch.delenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL",
                       raising=False)
    monkeypatch.delenv("FRIDAY_ALLOW_UNAUTHENTICATED_LOCAL",
                       raising=False)
    monkeypatch.delenv("JARVIS_CORS_ORIGINS", raising=False)
    monkeypatch.delenv("FRIDAY_CORS_ORIGINS", raising=False)


def _panel(**kw):
    base = dict(tasks={}, memory=None, memory_brain=None,
                conversation=None,
                kill=SimpleNamespace(tripped=False), paused=False,
                daemon=SimpleNamespace(paused=False),
                degraded_notices=[], daemon_lock_error="",
                progress=None, router_adapter=None)
    base.update(kw)
    return SimpleNamespace(**base)


def _bridge_result(**kw):
    from friday.bridge import BridgeResult
    from friday.router.classifier import (
        ComplexityLevel, RequestMode)
    vals = dict(response="hi", mode=RequestMode.JARVIS,
                complexity=ComplexityLevel.SIMPLE_QUESTION,
                handled=True)
    vals.update(kw)
    return BridgeResult(**vals)


def _app(bridge=None, panel=None, api_key=KEY, memory=None,
         model_router=None):
    from friday.api.app import create_jarvis_api
    if bridge is None:
        bridge = SimpleNamespace(
            process=lambda **kw: _bridge_result())
    app = create_jarvis_api(
        bridge=bridge, memory=memory, model_router=model_router,
        api_key=api_key, panel=panel if panel is not None
        else _panel())
    return app


def _client(**kw):
    return TestClient(_app(**kw), raise_server_exceptions=False)


def _router_client(build, ctx):
    from friday.api.dependencies import make_auth_dependency
    app = FastAPI()
    app.include_router(build(ctx, make_auth_dependency(KEY)))
    return TestClient(app, raise_server_exceptions=False)


def _ctx(**kw):
    from friday.api.dependencies import AppContext
    vals = dict(api_key=KEY, start_time=time.time(),
                panel=_panel(), panel_injected=True,
                cors_origins=["http://localhost:5173"])
    vals.update(kw)
    return AppContext(**vals)


# -- prior findings must not regress --------------------------------

def test_prior_auth401_crossorigin403_malformed422_worldstate410():
    c = _client()
    assert c.post("/api/command",
                  json={"text": "hi"}).status_code == 401
    r = c.post("/api/command", json={"text": "hi"},
               headers={**H, "Origin": "https://evil.example"})
    assert r.status_code == 403
    r = c.post("/api/command", content=b"{bad",
               headers={**H, "Content-Type": "application/json"})
    assert r.status_code == 422
    # Overlay79 retired the legacy snapshot (410): it came
    # from a parallel stack and lied about perception.
    r = c.get("/api/worldstate", headers=H)
    assert r.status_code == 410
    assert "retired" in r.json()["detail"]


# -- auth / limiter / origin -----------------------------------------

def test_auth_limiter_actually_blocks_then_success_clears():
    from friday.api.dependencies import AuthFailureLimiter
    lim = AuthFailureLimiter(limit=3, window_s=60)
    for _ in range(4):
        lim.record_failure("1.2.3.4")
    assert lim.is_blocked("1.2.3.4") is True
    lim.clear("1.2.3.4")
    assert lim.is_blocked("1.2.3.4") is False


def test_auth_over_limit_correct_key_gets_429_not_unlimited_guess():
    c = _client()
    for _ in range(25):
        c.get("/api/status", headers={"X-API-Key": "wrong"})
    r = c.get("/api/status", headers=H)
    assert r.status_code == 429


def test_unauthenticated_local_unknown_client_fail_closed(monkeypatch):
    from friday.api.dependencies import (
        _unauthenticated_local_allowed)
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    assert _unauthenticated_local_allowed(None) is False
    assert _unauthenticated_local_allowed("127.0.0.1") is True
    assert _unauthenticated_local_allowed("8.8.8.8") is False


def test_limiter_bounded_under_backwards_clock():
    from friday.api.dependencies import AuthFailureLimiter
    now = [10000.0]
    lim = AuthFailureLimiter(max_ips=8, clock=lambda: now[0])
    for i in range(50):
        now[0] -= 10  # clock skew backwards: nothing expires
        lim.record_failure(f"10.0.0.{i}")
    assert lim.tracked_ips() <= 8


def test_ws_origin_must_match_configured_cors_like_http():
    c = _client()
    # HTTP state change from this origin is 403; WS must not be
    # the softer back door (esp. in unauthenticated-local mode).
    with pytest.raises(Exception):
        with c.websocket_connect(
                "/api/ws?token=" + KEY,
                headers={"Origin": "http://localhost:9999"}):
            pass
    with c.websocket_connect(
            "/api/ws?token=" + KEY,
            headers={"Origin": "http://localhost:5173"}) as ws:
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"


def test_cors_validation_normalizes_and_rejects_tauri_evil():
    from friday.api.app import validate_cors_origins
    got = validate_cors_origins(
        "HTTP://LOCALHOST:5173/,tauri://evil.example,"
        "https://example.com:99999,https://example.com,"
        "https://example.com")
    assert got == ["http://localhost:5173",
                   "https://example.com"]


# -- guard: body, JSON, headers, host --------------------------------

def test_validation_error_does_not_echo_secret_input():
    c = _client()
    secret = "sk-or-" + "A" * 24
    r = c.post("/api/command",
               json={"text": "hi", "speak": secret}, headers=H)
    assert r.status_code == 422
    assert secret not in r.text
    assert "input" not in r.text


def test_nonstandard_json_constants_rejected():
    c = _client()
    for raw in (b'{"text":"hi","metadata":{"x":NaN}}',
                b'{"text":"hi","metadata":{"x":Infinity}}',
                b'{"text":"hi","metadata":{"x":-Infinity}}'):
        r = c.post("/api/command", content=raw,
                   headers={**H,
                            "Content-Type": "application/json"})
        assert r.status_code == 422, raw


def test_deeply_nested_json_422_not_500():
    c = _client()
    deep = (b'{"text":"hi","metadata":' + b'{"a":' * 20000
            + b'1' + b'}' * 20000 + b'}')
    r = c.post("/api/command", content=deep,
               headers={**H, "Content-Type": "application/json"})
    assert r.status_code == 422


def test_cross_origin_get_refused_and_early_errors_have_headers():
    c = _client()
    r = c.get("/api/status",
              headers={**H, "Origin": "https://evil.example"})
    assert r.status_code == 403
    assert r.headers.get("x-content-type-options") == "nosniff"
    r = c.post("/api/command", content=b"{bad",
               headers={**H, "Content-Type": "application/json"})
    assert r.status_code == 422
    assert r.headers.get("x-content-type-options") == "nosniff"
    assert r.headers.get("x-frame-options") == "DENY"


def test_dns_rebinding_host_refused_without_api_key(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    c = _client(api_key="")
    r = c.get("/api/status", headers={"Host": "evil.example"})
    assert r.status_code == 403
    r = c.get("/api/status", headers={"Host": "127.0.0.1:8801"})
    assert r.status_code == 200


def test_chunked_get_body_capped():
    c = _client()

    def gen():
        yield b"x" * 600_000
        yield b"y" * 600_000
    r = c.request("GET", "/api/health", content=gen())
    assert r.status_code == 413


# -- strict request schemas ------------------------------------------

def test_command_request_strict_and_bounded():
    c = _client()
    for payload in ({"text": "hi", "speak": "false"},
                    {"text": "hi", "speak": 1},
                    {"text": "x" * 4001},
                    {"text": "hi", "bogus_field": 1},
                    {"text": "hi", "wake_word": "w" * 65},
                    {"text": "hi",
                     "metadata": {f"k{i}": i for i in range(64)}}):
        r = c.post("/api/command", json=payload, headers=H)
        assert r.status_code == 422, payload.keys()


def test_memory_request_strict_and_bounded():
    c = _client()
    for path, payload in (
            ("/api/memory/search", {"query": "x", "top_k": True}),
            ("/api/memory/search", {"query": "x" * 1001}),
            ("/api/memory/search",
             {"query": "x", "tier": "bogus"}),
            ("/api/memory/remember",
             {"content": "fact", "category": "a\nb"}),
            ("/api/memory/remember",
             {"content": "x" * 4001})):
        r = c.post(path, json=payload, headers=H)
        assert r.status_code == 422, (path, payload)


# -- fabricated success: singular ------------------------------------

@pytest.mark.parametrize("status", [
    "failed", "queued", "clarify", "confirm", "no_model",
    "needs_surface", "unknown", "unverified", "partial",
    "cancelled", "", "something_new"])
def test_conversation_non_done_status_is_not_ok(status):
    from friday.api.singular import execute_text
    panel = _panel(conversation=SimpleNamespace(
        handle=lambda *a, **k: {"answer": "ans",
                                "status": status,
                                "mode": "act", "path": "x"}))
    out = execute_text(_ctx(panel=panel), "do it")
    assert out["ok"] is False
    assert out["status"] == status


def test_conversation_done_ok_and_garbage_result_not_ok():
    from friday.api.singular import execute_text
    panel = _panel(conversation=SimpleNamespace(
        handle=lambda *a, **k: {"answer": "ans", "status": "done",
                                "verified": "yes"}))
    out = execute_text(_ctx(panel=panel), "do it")
    assert out["ok"] is True
    assert out["verified"] is None  # "yes" is not verification
    panel = _panel(conversation=SimpleNamespace(
        handle=lambda *a, **k: "done, trust me"))
    out = execute_text(_ctx(panel=panel), "do it")
    assert out["ok"] is False and out["handled"] is False


def test_bridge_lane_strict_fields():
    from friday.api.singular import execute_text
    bridge = SimpleNamespace(process=lambda **kw: SimpleNamespace(
        response="hi", mode=SimpleNamespace(value="jarvis"),
        complexity=float("nan"), handled="false",
        action_result=SimpleNamespace(verified=1)))
    out = execute_text(
        _ctx(panel=_panel(conversation=None), bridge=bridge),
        "hi")
    assert out["ok"] is False
    assert out["handled"] is False
    assert out["verified"] is None
    assert out["complexity"] == 0
    assert out["status"] != "done"


def test_command_concurrency_bounded():
    from friday.api.singular import execute_text
    release = threading.Event()
    entered = []

    def process(**kw):
        entered.append(1)
        release.wait(10)
        return _bridge_result()
    ctx = _ctx(panel=_panel(conversation=None),
               bridge=SimpleNamespace(process=process))
    threads = [threading.Thread(
        target=execute_text, args=(ctx, "hi"), daemon=True)
        for _ in range(8)]
    for t in threads:
        t.start()
    deadline = time.time() + 5
    while len(entered) < 8 and time.time() < deadline:
        time.sleep(0.01)
    ninth = []
    t9 = threading.Thread(
        target=lambda: ninth.append(execute_text(ctx, "hi")),
        daemon=True)
    t9.start()
    t9.join(3)
    try:
        assert ninth and ninth[0]["ok"] is False
        assert ninth[0]["status"] == "busy"
    finally:
        release.set()
        for t in threads:
            t.join(5)


# -- routes normalization / honesty ----------------------------------

def test_command_route_strict_result_and_redacted_error(monkeypatch):
    import friday.api.routes.commands as commands
    monkeypatch.setattr(
        commands, "execute_text",
        lambda *a, **k: {"ok": "false", "handled": "false",
                         "verified": "yes",
                         "complexity": float("inf"),
                         "text": "hi", "mode": "jarvis",
                         "status": "failed", "error": "no"})
    c = _client()
    r = c.post("/api/command", json={"text": "hi"}, headers=H)
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is False and data["handled"] is False
    assert data["verified"] is None
    assert data["complexity"] == 0
    assert data["status"] == "failed"

    def boom(*a, **k):
        raise RuntimeError("key sk-or-" + "B" * 24 + " leaked")
    monkeypatch.setattr(commands, "execute_text", boom)
    r = c.post("/api/command", json={"text": "hi"}, headers=H)
    assert r.json()["ok"] is False
    assert "B" * 24 not in r.text


def test_status_honest_when_nothing_wired_and_uptime_sane():
    from friday.api.routes.status import build_router
    ctx = _ctx(panel=None, panel_injected=False, memory=None,
               model_router=None, start_time=0.0)
    c = _router_client(build_router, ctx)
    r = c.get("/api/status", headers=H)
    assert r.status_code == 200
    data = r.json()
    assert data["online"] is False
    assert data["memory_stats"]["available"] is False
    assert data["model_stats"]["available"] is False
    assert 0 <= data["uptime_seconds"] < 3600
    r = c.get("/api/health")
    assert 0 <= r.json()["uptime"] < 3600


def test_status_model_stats_garbage_sanitized():
    from friday.api.routes.status import build_router
    mr = SimpleNamespace(get_usage_stats=lambda: {
        "calls": float("nan"), "nested": {"x": float("inf")},
        "big": "y" * 5000})
    c = _router_client(build_router, _ctx(model_router=mr))
    r = c.get("/api/status", headers=H)
    assert r.status_code == 200
    assert "NaN" not in r.text and "Infinity" not in r.text
    assert len(r.text) < 4000


def test_models_honest_and_never_500_on_router_garbage():
    from friday.api.routes.models import build_router
    c = _router_client(build_router, _ctx(model_router=None))
    data = c.get("/api/models", headers=H).json()
    assert data["usage"]["available"] is False

    def boom():
        raise RuntimeError("sk-or-" + "C" * 24)
    mr = SimpleNamespace(get_available_providers=boom)
    c = _router_client(build_router, _ctx(model_router=mr))
    r = c.get("/api/models", headers=H)
    assert r.status_code == 200
    assert r.json()["usage"]["available"] is False
    assert "C" * 24 not in r.text

    service = SimpleNamespace(
        models_view=lambda: [
            {"provider": "p", "id": "m", "roles": "chat",
             "quality": float("nan")},
            "garbage",
            {"provider": "p", "id": "m2", "roles": ["chat"],
             "quality": 0.5}],
        providers_view=lambda: [{"quota_today": {}}])  # no id
    mr = SimpleNamespace(
        get_available_providers=lambda: ["p", 42, "p"],
        service=service)
    c = _router_client(build_router, _ctx(model_router=mr))
    r = c.get("/api/models", headers=H)
    assert r.status_code == 200
    data = r.json()
    assert data["providers"] == ["p"]
    assert [m["model_id"] for m in data["models"]] == ["m", "m2"]
    assert data["models"][0]["capabilities"] == []


def test_tasks_strict_counts_and_running_preferred():
    from friday.api.routes.tasks import build_router
    queued = SimpleNamespace(id="q", goal="queued goal",
                             status="queued")
    running = SimpleNamespace(id="r", goal="running goal",
                              status="running")
    panel = _panel(
        tasks={"q": queued, "r": running},
        progress=SimpleNamespace(get=lambda tid: {
            "steps_total": True, "steps_done": True,
            "fraction": True,
            "current_step": {"index": -3}}))
    c = _router_client(build_router, _ctx(panel=panel))
    data = c.get("/api/tasks/current", headers=H).json()
    assert data["active"] is True
    assert data["task"]["goal"] == "running goal"
    assert data["task"]["total_steps"] is None
    assert data["task"]["progress"] is None
    assert data["task"]["current_step"] is None


def test_tasks_completed_goal_not_active():
    from friday.api.routes.tasks import build_router
    goal = SimpleNamespace(text="g", steps_total=2,
                           steps_completed=2, status="completed")
    memory = SimpleNamespace(
        working=SimpleNamespace(active_goal=goal))
    ctx = _ctx(panel=None, panel_injected=False, memory=memory)
    c = _router_client(build_router, ctx)
    data = c.get("/api/tasks/current", headers=H).json()
    assert data["active"] is False
    assert data["task"]["is_complete"] is True


def test_perception_retired_410_never_calls_engine_or_leaks():
    # Overlay79 integration: worldstate stays retired even
    # when a legacy engine exists; no perception work runs
    # and no snapshot field (or URL token) can leak.
    from friday.api.routes.perception import build_router
    calls = []
    engine = SimpleNamespace(perceive_as_dict=lambda: (
        calls.append(1), {
            "browser_url":
                "https://x.example/p?token=<redacted>"})[1])
    ctx = _ctx(bridge=SimpleNamespace(engine=engine))
    c = _router_client(build_router, ctx)
    r = c.get("/api/worldstate", headers=H)
    assert r.status_code == 410
    assert calls == []
    assert "secret123" not in r.text
    assert "browser_url" not in r.text


def test_perception_engine_without_method_is_also_410():
    from friday.api.routes.perception import build_router
    ctx = _ctx(bridge=SimpleNamespace(engine=SimpleNamespace()))
    c = _router_client(build_router, ctx)
    assert c.get("/api/worldstate",
                 headers=H).status_code == 410


def test_memory_brain_respects_tier_and_recent_bounds():
    panel = _panel(
        memory=SimpleNamespace(
            search=lambda q, limit=5: [],
            list_items=lambda kind, limit=10: [
                {"text": f"item {i}", "kind": "event",
                 "ts": float("nan")} for i in range(50)]),
        memory_brain=SimpleNamespace(recall=lambda q, limit=5: {
            "items": [{"text": "brain hit", "tier": "brain",
                       "ts": 1.0}]}))
    c = _client(panel=panel)
    r = c.post("/api/memory/search",
               json={"query": "x", "tier": "semantic"},
               headers=H)
    assert r.status_code == 200
    assert r.json()["results"] == []
    r = c.get("/api/memory/recent?limit=5", headers=H)
    assert len(r.json()["episodes"]) == 5
    assert "NaN" not in r.text
    assert c.get("/api/memory/recent?limit=-1",
                 headers=H).status_code == 422
    assert c.get("/api/memory/recent?limit=101",
                 headers=H).status_code == 422


def test_memory_remember_compat_refuses_secret():
    from friday.api.routes.memory import build_router
    stored = []
    memory = SimpleNamespace(
        remember_fact=lambda content, category="general":
        stored.append(content))
    ctx = _ctx(panel=None, panel_injected=False, memory=memory)
    c = _router_client(build_router, ctx)
    r = c.post("/api/memory/remember",
               json={"content": "api key is sk-or-" + "D" * 24},
               headers=H)
    assert r.status_code == 422
    assert stored == []


# -- websocket --------------------------------------------------------

def test_ws_binary_and_bad_frames_get_error_not_disconnect():
    c = _client()
    with c.websocket_connect("/api/ws?token=" + KEY) as ws:
        ws.send_bytes(b"\x00\x01")
        assert ws.receive_json()["type"] == "error"
        ws.send_json({"type": "x" * 5000})
        msg = ws.receive_json()
        assert msg["type"] == "error"
        assert len(str(msg)) < 500
        ws.send_json({"type": "command", "text": "hi",
                      "wake_word": {"evil": 1}})
        assert ws.receive_json()["type"] == "error"
        ws.send_text('{"type":"ping","x":NaN}')
        assert ws.receive_json()["type"] == "error"
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"


def test_ws_execute_exception_error_frame_then_recovers(monkeypatch):
    import friday.api.routes.websocket as ws_routes

    def boom(*a, **k):
        raise RuntimeError("sk-or-" + "E" * 24)
    monkeypatch.setattr(ws_routes, "execute_text", boom)
    c = _client()
    with c.websocket_connect("/api/ws?token=" + KEY) as ws:
        ws.send_json({"type": "command", "text": "hi"})
        msg = ws.receive_json()
        assert msg["type"] == "error"
        assert "E" * 24 not in str(msg)
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"


def test_ws_client_cap():
    app = _app()
    app.state.ctx.ws_clients.extend(
        [object() for _ in range(32)])
    c = TestClient(app, raise_server_exceptions=False)
    with pytest.raises(Exception):
        with c.websocket_connect("/api/ws?token=" + KEY):
            pass


def test_broadcast_slow_client_times_out_and_is_dropped():
    from friday.api.routes.commands import _broadcast

    class Slow:
        async def send_json(self, message):
            await asyncio.sleep(30)
    slow = Slow()
    ctx = SimpleNamespace(ws_clients=[slow])
    asyncio.run(asyncio.wait_for(
        _broadcast(ctx, {"type": "x"}), timeout=5))
    assert ctx.ws_clients == []


# -- server launcher ---------------------------------------------------

def test_resolve_host_port_strict():
    from friday.api.server import resolve_host_port
    for host, port in ((None, True), (None, 8801.9),
                       (None, "88x"), ("bad host", 8801),
                       ("", 8801)):
        with pytest.raises(ValueError):
            resolve_host_port(host, port)
    assert resolve_host_port("LOCALHOST", "8802") == \
        ("localhost", 8802)


def test_start_server_loopback_range_needs_no_key(monkeypatch):
    import friday.api.server as server
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)
    # Hermetic: no real .env load (a generated key there
    # would defeat the no-key refusal below) and no real
    # uvicorn install needed to pin the launcher contract.
    monkeypatch.setattr(server, "load_env", lambda: None)
    monkeypatch.setattr(server, "create_app", lambda: object())
    calls = []
    fake_uvicorn = SimpleNamespace(
        run=lambda app, host, port, **kw:
        calls.append((host, kw)))
    monkeypatch.setitem(sys.modules, "uvicorn", fake_uvicorn)
    server.start_server(host="127.0.0.2", port=8801)
    assert calls and calls[0][0] == "127.0.0.2"
    assert calls[0][1].get("ws_max_size", 10 ** 9) <= 262144
    # access log would print legacy WS ?token=<api key>
    assert calls[0][1].get("access_log") is False
    with pytest.raises(SystemExit):
        server.start_server(host="0.0.0.0", port=8801)


def test_kernel_enabled_garbage_warns(monkeypatch, capsys):
    from friday.api.server import kernel_enabled
    monkeypatch.setenv("JARVIS_USE_KERNEL_EXECUTION", "banana")
    monkeypatch.delenv("FRIDAY_USE_KERNEL_EXECUTION",
                       raising=False)
    assert kernel_enabled() is True  # default-on preserved
    # warning must name the variable, not silently enable
    assert "JARVIS_USE_KERNEL_EXECUTION" in \
        capsys.readouterr().out


def test_speak_request_not_silently_faked():
    c = _client()
    r = c.post("/api/command",
               json={"text": "hi", "speak": True}, headers=H)
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert "voice output not performed" in r.json()["error"]
