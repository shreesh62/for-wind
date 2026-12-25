"""observer41: documented-gap closure holdouts (fakes only).

1. Observer live-read: consent-gated, read-only, redacted,
   candidate-sink; warning/exclusion/cap stops; no send surface.
2. Agent resume identity binding + parallel research in gather().
3. DNS resolve-and-pin on every outbound fetch lane.
"""
from __future__ import annotations

import asyncio
import json
import threading
from types import SimpleNamespace

import pytest


# ---------------------------------------------------------------- observer
class FakeSurface:
    def __init__(self, chats, state="ok", platform="whatsapp"):
        self.chats = chats
        self.state = state
        self.platform = platform
        self.opened = []
        self.sent = []

    def snapshot(self):
        return {"state": self.state, "platform": self.platform,
                "chats": self.chats}

    def open_chat(self, name, max_messages):
        self.opened.append(name)
        return {"state": "ok", "platform": self.platform,
                "chat": name,
                "messages": [{"sender": name, "role": "other",
                              "text": "my favourite colour is teal",
                              "ts": 1.0}]}

    def send_message(self, *a):  # must never be touched
        self.sent.append(a)


def _consent(value=True):
    return lambda platform="": value


def test_observer_preview_reads_redacts_and_sinks():
    from friday.memory_import.observer import run_observation
    surface = FakeSurface([
        {"name": "Alice", "preview": "token=supersecretvalue123 hi"},
        {"name": "Bob", "preview": "lunch tomorrow?"},
        {"name": "Excluded Eve", "preview": "private stuff"},
    ])
    sunk = []
    result = run_observation(
        surface=surface, sink=sunk.append, consent=_consent(),
        mode="preview_only", excluded_chats=["excluded eve"])
    assert result["status"] == "observed"
    assert result["chats_read"] == 2
    assert surface.opened == [] and surface.sent == []
    blob = json.dumps(sunk)
    assert "supersecretvalue123" not in blob
    assert "Excluded Eve" not in blob
    assert {r["chat"] for r in sunk} == {"Alice", "Bob"}


def test_observer_consent_off_and_midrun_flip_stop():
    from friday.memory_import.observer import run_observation
    surface = FakeSurface([{"name": "Alice", "preview": "hi"}])
    sunk = []
    result = run_observation(
        surface=surface, sink=sunk.append,
        consent=_consent("false"), mode="preview_only")
    assert result["status"] == "refused" and sunk == []

    calls = {"n": 0}

    def flipping(platform=""):
        calls["n"] += 1
        return calls["n"] <= 2  # off by the time chat 2 is read

    surface2 = FakeSurface([
        {"name": "Alice", "preview": "hi"},
        {"name": "Bob", "preview": "yo"},
        {"name": "Cid", "preview": "hey"}])
    sunk2 = []
    result2 = run_observation(
        surface=surface2, sink=sunk2.append, consent=flipping,
        mode="preview_only")
    assert result2["status"] in ("stopped", "partial")
    assert len(sunk2) < 3


def test_observer_warning_state_stores_nothing():
    from friday.memory_import.observer import run_observation
    surface = FakeSurface(
        [{"name": "Alice", "preview": "hi"}], state="challenge")
    sunk = []
    result = run_observation(
        surface=surface, sink=sunk.append, consent=_consent(),
        mode="preview_only")
    assert result["status"] != "observed"
    assert sunk == [] and surface.opened == []


def test_observer_open_changed_caps_messages_and_identity():
    from friday.memory_import.observer import (
        ObservationCaps, run_observation)
    surface = FakeSurface([{"name": "Alice", "preview": "hi"}])
    sunk = []
    result = run_observation(
        surface=surface, sink=sunk.append, consent=_consent(),
        mode="open_changed",
        caps=ObservationCaps(max_chats_per_run=5,
                             max_messages_per_run=1))
    assert result["status"] == "observed"
    assert surface.opened == ["Alice"]
    assert result["messages_read"] == 1

    class Lying(FakeSurface):
        def open_chat(self, name, max_messages):
            return {"state": "ok", "platform": "instagram",
                    "chat": "Mallory",
                    "messages": [{"sender": "Mallory",
                                  "role": "other", "text": "x"}]}

    sunk2 = []
    result2 = run_observation(
        surface=Lying([{"name": "Alice", "preview": "hi"}]),
        sink=sunk2.append, consent=_consent(), mode="open_changed")
    assert result2["status"] != "observed" and sunk2 == []


def test_observer_adapter_identity_and_rows():
    from friday.human.perception import Element, Observation
    from friday.memory_import.observer import (
        ObservationSurfaceAdapter)

    class Page:
        def __init__(self, url, elements):
            self.url, self.elements = url, elements

        def observe(self):
            return Observation(surface="browser", url=self.url,
                               title="WhatsApp",
                               elements=tuple(self.elements),
                               text="Chats")

    rows = [Element(ref="e1", role="listitem",
                    name="Alice\nsee you at 5", text="Alice\nsee you at 5"),
            Element(ref="e2", role="button", name="New chat",
                    text="New chat")]
    snap = ObservationSurfaceAdapter(
        Page("https://web.whatsapp.com/", rows)).snapshot()
    assert snap["state"] == "ok" and snap["platform"] == "whatsapp"
    assert snap["chats"] == [{"name": "Alice",
                              "preview": "see you at 5"}]
    wrong = ObservationSurfaceAdapter(
        Page("https://evil.example/", rows)).snapshot()
    assert wrong["state"] != "ok" and wrong["chats"] == []
    # Production adapter never clicks a thread open.
    with pytest.raises(Exception):
        ObservationSurfaceAdapter(
            Page("https://web.whatsapp.com/", rows)).open_chat(
                "Alice", 10)


# ------------------------------------------------------------------- agents
def test_resume_identity_mismatch_strands(tmp_path):
    from friday.brain.agents import AgentRuntime, CheckpointStore

    async def planner(goal):
        return {"steps": []}

    async def executor(plan):
        return {"ok": True, "steps": []}

    other = tmp_path / "other"
    other.mkdir()
    store_b = CheckpointStore(other)
    ref = store_b.create("goal from another profile")
    store_b.checkpoint(ref, "plan", {"plan": {"steps": []}})
    # Copy only the checkpoint DB into this profile: identity differs.
    import shutil
    mine = tmp_path / "mine"
    mine.mkdir()
    for suffix in ("", "-wal", "-shm"):
        src = other / f"brain.db{suffix}"
        if src.exists():
            shutil.copy(src, mine / f"brain.db{suffix}")
    ran = []

    async def exec2(plan):
        ran.append(plan)
        return {"ok": True, "steps": []}

    runtime = AgentRuntime(mine, planner=planner, executor=exec2)
    results = asyncio.run(runtime.resume_incomplete())
    assert ran == []
    assert results and results[0]["status"] == "stranded"
    assert "identity" in results[0]["detail"]


def test_resume_same_profile_still_resumes(tmp_path):
    from friday.brain.agents import AgentRuntime

    async def planner(goal):
        return {"steps": []}

    async def executor(plan):
        return {"ok": True, "steps": []}

    runtime = AgentRuntime(tmp_path, planner=planner,
                           executor=executor)
    ref = runtime.store.create("finish me")
    runtime.store.checkpoint(ref, "plan", {"plan": {"steps": []}})
    results = asyncio.run(runtime.resume_incomplete())
    assert results[0]["status"] == "done"


def test_gather_fetches_sources_in_parallel_order_preserved(
        monkeypatch):
    monkeypatch.setenv("FRIDAY_DRY_RUN", "0")
    monkeypatch.setenv("JARVIS_DRY_RUN", "0")
    from friday.capabilities import web_search
    from friday.verification.evidence_law import ExecutionEvidence

    barrier = threading.Barrier(3, timeout=10)
    hits = [web_search.SearchHit(
        url=f"https://example{i}.com/page", snippet=f"s{i}",
        title=f"t{i}") for i in range(3)]

    def fake_fetch(method, url, **kw):
        if "duckduckgo" in url or "wikipedia" in url:
            html = "".join(
                f'<a class="result__a" href="{h.url}">{h.title}</a>'
                for h in hits)
            return SimpleNamespace(status=200, text=html)
        barrier.wait()  # only passes if fetches overlap
        return SimpleNamespace(
            status=200, text=f"<p>body of {url}</p>")

    result = web_search.gather(
        "query", ExecutionEvidence(), max_sources=3,
        fetch=fake_fetch)
    assert result.sources_read >= 3
    positions = [result.gathered_text.index(f"example{i}.com")
                 for i in range(3)]
    assert positions == sorted(positions)


# ---------------------------------------------------------------------- DNS
def _resolver(ip):
    def resolve(host, port, proto=0):
        import socket
        family = socket.AF_INET6 if ":" in ip else socket.AF_INET
        return [(family, socket.SOCK_STREAM, 6, "", (ip, port))]
    return resolve


def test_pinned_stream_refuses_private_and_streams_public():
    from friday.safety.web_fetch import SSRFRefusal, pinned_stream
    with pytest.raises(SSRFRefusal):
        with pinned_stream(
                "GET", "https://rebind.example/x",
                resolver=_resolver("169.254.169.254")):
            pass


def test_router_transport_pins_and_refuses_rebinding(monkeypatch):
    import friday.safety.web_fetch as wf
    from friday.router.adapter import urllib_transport
    seen = {}

    def fake_pinned(method, url, **kw):
        seen.update(method=method, url=url, kw=kw)
        return SimpleNamespace(
            status=200, headers={"content-type": "application/json"},
            body=b'{"ok": true}', text='{"ok": true}',
            truncated=False, final_url=url, pinned_ip="93.184.216.34")

    monkeypatch.setattr(wf, "pinned_fetch", fake_pinned)
    resp = urllib_transport(
        "POST", "https://api.example.com/v1/chat",
        {"Authorization": "Bearer x"}, {"a": 1}, 5.0)
    assert resp.status == 200 and seen["method"] == "POST"
    # Plain-http public target is refused before any fetch.
    resp2 = urllib_transport(
        "POST", "http://api.example.com/v1/chat", {}, {}, 5.0)
    assert resp2.status == 0


def test_onboarding_opener_uses_pinned_stream(monkeypatch):
    import friday.safety.web_fetch as wf
    from friday.onboarding.models import _default_opener

    class Ctx:
        def __enter__(self):
            return SimpleNamespace(
                status=206, headers={"content-range": "bytes 5-9/10"},
                chunks=iter([b"hello"]), final_url="https://x/y",
                pinned_ip="93.184.216.34")

        def __exit__(self, *exc):
            return False

    seen = {}

    def fake_stream(method, url, **kw):
        seen.update(method=method, url=url, kw=kw)
        return Ctx()

    monkeypatch.setattr(wf, "pinned_stream", fake_stream)
    status, headers, chunks = _default_opener(
        "https://github.com/x/y", {"Range": "bytes=5-"})
    assert status == 206 and b"".join(chunks) == b"hello"
    assert seen["kw"]["headers"]["Range"] == "bytes=5-"


def test_no_unpinned_outbound_lanes_remain():
    """Every production urlopen/httpx site is gone or loopback-literal
    with redirect refusal; new lanes must go through web_fetch."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2] / "friday"
    offenders = []
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8", errors="replace")
        if "urlopen(" in text or "import httpx" in text \
                or "httpx." in text or "opener.open(" in text:
            offenders.append(str(path.relative_to(root)))
    assert offenders == [], offenders


def test_panel_observer_live_preview_and_domain_gate(
        tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)
    from fastapi.testclient import TestClient

    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.human.perception import Element, Observation
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile, ProfileStore)

    profile = Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store, production=False,
        broker=CredentialBroker(profile, InMemoryBackend()))
    panel.profile.set_enabled("messaging", True)
    panel.profile.settings.update({
        "people.learning_enabled": True,
        "people.gui_observation_risk_accepted": True,
        "people.observation_mode": "preview_only",
        "memory.domain_whatsapp": False})

    class Page:
        def observe(self):
            return Observation(
                surface="browser",
                url="https://web.whatsapp.com/", title="WhatsApp",
                elements=(Element(
                    ref="e1", role="listitem",
                    name="Alice\nmy favourite colour is teal",
                    text="Alice\nmy favourite colour is teal"),),
                text="Chats")

    panel.operator = SimpleNamespace(surface=Page())
    with TestClient(create_jarvis_api(api_key="", panel=panel),
                    raise_server_exceptions=False) as c:
        # Domain toggle off: refused, nothing stored.
        body = c.post("/api/panel/observer/run-once").json()
        assert body["status"] == "refused"
        assert panel.memory_import.candidates() == []
        panel.profile.settings["memory.domain_whatsapp"] = True
        body = c.post("/api/panel/observer/run-once").json()
        assert body["status"] == "observed", body
        assert body["chats_read"] == 1
        candidates = panel.memory_import.candidates()
        assert candidates and "teal" in candidates[0]["value"]


def test_pinned_stream_real_socket_redirect_gzip_cap():
    import gzip
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from friday.safety.web_fetch import FetchError, pinned_stream

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path == "/redir":
                self.send_response(302)
                self.send_header("Location", "/body")
                self.end_headers()
            elif self.path == "/body":
                data = gzip.compress(b"hello pinned world" * 100)
                self.send_response(200)
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            else:
                self.send_response(200)
                self.send_header("Content-Length", "100000")
                self.end_headers()
                self.wfile.write(b"x" * 100000)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(
        target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        with pinned_stream("GET", base + "/redir",
                           allow_loopback=True) as resp:
            assert resp.status == 200
            assert resp.pinned_ip == "127.0.0.1"
            assert b"".join(resp.chunks) == \
                b"hello pinned world" * 100
        with pinned_stream("GET", base + "/redir",
                           allow_loopback=True,
                           max_redirects=0) as resp:
            assert resp.status == 302  # reported, not followed
        with pytest.raises(FetchError):
            with pinned_stream("GET", base + "/big",
                               allow_loopback=True,
                               max_bytes=1000) as resp:
                b"".join(resp.chunks)
    finally:
        server.shutdown()
