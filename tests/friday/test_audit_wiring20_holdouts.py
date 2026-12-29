"""Audit wiring20 holdouts: memory embedder/reranker wiring.

The panel MemoryBrain used to stay on hashing until a daemon
maintenance tick attached an embedder; the panel probe thread
and the router/local refresh never attached, the reranker was never
injected, bge-m3 never qualified as an embedder (no "embed" in
its id), and first-match ignored EMBEDDING_TIERS preference.

HttpReranker lands in a parallel stream
(friday.memory_brain.embeddings.HttpReranker(base_url, model,
transport=None, name="") with .name/.rerank(query, texts));
these tests stub sys.modules for it so they hold whether or
not that stream has merged, and pin that its absence is a
typed error, never a crash. Synthetic state only; voice off.
"""
from __future__ import annotations

import sys
import types

import pytest

from friday.wiring import (
    attach_memory_models, make_memory_embedder,
    make_memory_reranker)


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


# ---------------------------------------------------------- fakes
class FakeRegistry:
    def __init__(self, urls=None, boom_providers=()):
        self.urls = urls or {
            "local-llamacpp": "http://127.0.0.1:8080/v1",
            "local-ollama": "http://127.0.0.1:11434/v1",
        }
        self.boom_providers = set(boom_providers)

    def base_url(self, provider_id):
        if provider_id in self.boom_providers:
            raise RuntimeError(f"no base for {provider_id}")
        return self.urls[provider_id]


def fake_router(**kwargs):
    return types.SimpleNamespace(registry=FakeRegistry(**kwargs))


class FakeHttpEmbedder:
    def __init__(self, base_url, model, transport=None, name=""):
        self.base_url = base_url
        self.model = model
        self.name = name or f"{model}@http"

    def embed(self, text):
        return [1.0, 0.0]


class FakeHttpReranker:
    def __init__(self, base_url, model, transport=None, name=""):
        self.base_url = base_url
        self.model = model
        self.name = name or f"{model}@http"

    def rerank(self, query, texts):
        return list(reversed(range(len(texts))))


def stub_embeddings(monkeypatch, *, reranker=FakeHttpReranker,
                    embedder=FakeHttpEmbedder):
    module = types.ModuleType("friday.memory_brain.embeddings")
    module.HttpEmbedder = embedder
    if reranker is not None:
        module.HttpReranker = reranker
    monkeypatch.setitem(
        sys.modules, "friday.memory_brain.embeddings", module)
    return module


class FakeBrain:
    """Brain with attach_* methods (parallel stream shape)."""

    def __init__(self, embedder=None, reranker=None):
        self.embedder = embedder
        self.reranker = reranker
        self.attach_calls = []

    def attach_embedder(self, embedder):
        self.attach_calls.append(("embedder", embedder))
        self.embedder = embedder
        return {"embedder": getattr(embedder, "name", None)}

    def attach_reranker(self, reranker):
        self.attach_calls.append(("reranker", reranker))
        self.reranker = reranker
        return {"reranker": getattr(reranker, "name", None)}


def named(name):
    return types.SimpleNamespace(name=name)


def ready(detected):
    return {"status": "ready", "detected": detected,
            "errors": {}, "available": bool(detected)}


# ------------------------------------------------- candidate picks
def test_bge_m3_qualifies_as_embedder():
    # Real HttpEmbedder: bge-m3 has no "embed" substring and
    # was silently skipped before wiring20.
    result = make_memory_embedder(
        fake_router(),
        ready({"local-ollama": ["chat-7b", "bge-m3:latest"]}))
    assert result is not None
    assert result.model == "bge-m3:latest"
    assert result.name == "bge-m3:latest@local"


def test_rerank_id_never_picked_as_embedder(monkeypatch):
    stub_embeddings(monkeypatch)
    result = make_memory_embedder(
        fake_router(),
        ready({"local-llamacpp": ["qwen3-reranker", "bge-m3"]}))
    assert result.model == "bge-m3"
    only_rerank = make_memory_embedder(
        fake_router(),
        ready({"local-llamacpp": ["embed-rerank-x"]}))
    assert only_rerank is None


def test_embedding_tier_preference_beats_provider_and_order(
        monkeypatch):
    stub_embeddings(monkeypatch)
    # Tier order beats provider order: ollama embeddinggemma
    # (tier 0) over llamacpp bge-m3 (tier 2).
    result = make_memory_embedder(fake_router(), ready({
        "local-llamacpp": ["bge-m3"],
        "local-ollama": ["embeddinggemma:latest"],
    }))
    assert result.model == "embeddinggemma:latest"
    assert result.base_url == "http://127.0.0.1:11434/v1"
    # qwen3-embedding (tier 1) over bge-m3 (tier 2), and a
    # known tier over a generic embed id listed first.
    result = make_memory_embedder(fake_router(), ready({
        "local-llamacpp": ["some-embed-x", "bge-m3",
                           "qwen3-embedding"],
    }))
    assert result.model == "qwen3-embedding"
    # Same tier on both providers: llamacpp first.
    result = make_memory_embedder(fake_router(), ready({
        "local-ollama": ["bge-m3"],
        "local-llamacpp": ["bge-m3"],
    }))
    assert result.base_url == "http://127.0.0.1:8080/v1"


def test_ollama_and_cloud_reranker_refused(monkeypatch):
    stub_embeddings(monkeypatch)
    errors = {}
    result = make_memory_reranker(
        fake_router(),
        ready({"local-ollama": ["qwen3-reranker"]}),
        errors=errors)
    assert result is None
    assert "refused" in errors["local-ollama"]
    errors = {}
    result = make_memory_reranker(
        fake_router(),
        ready({"openrouter": ["qwen3-reranker"]}),
        errors=errors)
    assert result is None
    assert "refused" in errors["openrouter"]


def test_llamacpp_reranker_picked(monkeypatch):
    stub_embeddings(monkeypatch)
    result = make_memory_reranker(
        fake_router(),
        ready({"local-llamacpp": ["other-rerank-x",
                                  "qwen3-reranker"],
               "local-ollama": ["qwen3-reranker"]}))
    assert result is not None
    assert result.model == "qwen3-reranker"
    assert result.name == "qwen3-reranker@local"
    assert result.base_url == "http://127.0.0.1:8080/v1"
    assert result.rerank("q", ["a", "b"]) == [1, 0]


# ------------------------------------------------------- attach
def test_attach_both_and_idempotent(monkeypatch):
    stub_embeddings(monkeypatch)
    brain = FakeBrain()
    local = ready({"local-llamacpp": ["bge-m3",
                                      "qwen3-reranker"]})
    status = attach_memory_models(fake_router(), brain, local)
    assert status == {"embedder": "bge-m3@local",
                      "reranker": "qwen3-reranker@local",
                      "detached": []}
    first_embedder, first_reranker = brain.embedder, brain.reranker
    again = attach_memory_models(fake_router(), brain, local)
    assert again == status
    # Same identity: no rebuild, no object swap, no re-attach.
    assert brain.embedder is first_embedder
    assert brain.reranker is first_reranker
    assert len(brain.attach_calls) == 2


def test_attach_replaces_on_identity_change(monkeypatch):
    stub_embeddings(monkeypatch)
    brain = FakeBrain(embedder=named("bge-m3@local"),
                      reranker=named("old-rerank@local"))
    status = attach_memory_models(fake_router(), brain, ready({
        "local-llamacpp": ["embeddinggemma-2", "qwen3-reranker"],
    }))
    assert status["embedder"] == "embeddinggemma-2@local"
    assert status["reranker"] == "qwen3-reranker@local"
    assert brain.embedder.model == "embeddinggemma-2"
    assert brain.reranker.model == "qwen3-reranker"
    assert status["detached"] == []


def test_attach_attribute_set_without_attach_methods(monkeypatch):
    stub_embeddings(monkeypatch)
    brain = types.SimpleNamespace(embedder=None, reranker=None)
    status = attach_memory_models(
        fake_router(), brain,
        ready({"local-llamacpp": ["bge-m3", "qwen3-reranker"]}))
    assert status["embedder"] == "bge-m3@local"
    assert brain.embedder.model == "bge-m3"
    assert brain.reranker.model == "qwen3-reranker"
    # Detach also goes through plain attribute set.
    status = attach_memory_models(
        fake_router(), brain, ready({}))
    assert status["detached"] == ["embedder", "reranker"]
    assert brain.embedder is None and brain.reranker is None


def test_detach_only_on_ready_empty(monkeypatch):
    stub_embeddings(monkeypatch)
    brain = FakeBrain(embedder=named("bge-m3@local"),
                      reranker=named("qwen3-reranker@local"))
    status = attach_memory_models(
        fake_router(), brain,
        ready({"local-llamacpp": ["chat-7b"]}))
    assert status["embedder"] is None
    assert status["reranker"] is None
    assert status["detached"] == ["embedder", "reranker"]
    assert brain.embedder is None and brain.reranker is None


@pytest.mark.parametrize("local_models", [
    {"status": "probing"},
    {"status": "error", "error": "probe failed"},
    # Explicit unready status wins over a detected dict
    # riding along: still never detaches.
    {"status": "error", "error": "probe failed",
     "detected": {}},
    {"status": "probing", "detected": {}},
    {"status": "not_probed"},
    {},
    None,
    "garbage",
])
def test_unready_detection_keeps_existing(monkeypatch,
                                          local_models):
    stub_embeddings(monkeypatch)
    embedder = named("bge-m3@local")
    reranker = named("qwen3-reranker@local")
    brain = FakeBrain(embedder=embedder, reranker=reranker)
    status = attach_memory_models(
        fake_router(), brain, local_models)
    assert status["detached"] == []
    assert status["embedder"] == "bge-m3@local"
    assert status["reranker"] == "qwen3-reranker@local"
    assert brain.embedder is embedder
    assert brain.reranker is reranker
    assert brain.attach_calls == []


def test_ready_empty_keeps_hashing_fallback_label(monkeypatch):
    stub_embeddings(monkeypatch)
    hashing = named("hashing-v1-fallback")
    brain = FakeBrain(embedder=hashing)
    status = attach_memory_models(
        fake_router(), brain, ready({}))
    assert status["detached"] == []
    assert status["embedder"] == "hashing-v1-fallback"
    assert brain.embedder is hashing


def test_ollama_reranker_attach_refused_typed(monkeypatch):
    stub_embeddings(monkeypatch)
    brain = FakeBrain()
    status = attach_memory_models(
        fake_router(), brain,
        ready({"local-ollama": ["bge-m3", "qwen3-reranker"]}))
    # Embedder attaches from ollama; reranker does not, and
    # the refusal is typed in the status, not silent.
    assert status["embedder"] == "bge-m3@local"
    assert status["reranker"] is None
    assert "refused" in status["reranker_error"]
    assert brain.reranker is None


# ------------------------------------------------------ failures
def test_failure_typed_not_raised_base_url(monkeypatch):
    stub_embeddings(monkeypatch)
    brain = FakeBrain(embedder=named("old-embed@local"))
    status = attach_memory_models(
        fake_router(boom_providers={"local-llamacpp"}), brain,
        ready({"local-llamacpp": ["bge-m3", "qwen3-reranker"]}))
    assert "RuntimeError" in status["embedder_error"]
    assert "RuntimeError" in status["reranker_error"]
    # Candidate unusable is not ready-empty: existing kept.
    assert brain.embedder.name == "old-embed@local"
    assert status["detached"] == []


def test_failure_typed_not_raised_reranker_absent(monkeypatch):
    # Parallel stream not merged: HttpReranker missing from
    # the embeddings module entirely.
    stub_embeddings(monkeypatch, reranker=None)
    brain = FakeBrain()
    status = attach_memory_models(
        fake_router(), brain,
        ready({"local-llamacpp": ["bge-m3", "qwen3-reranker"]}))
    assert status["embedder"] == "bge-m3@local"
    assert status["reranker"] is None
    assert "reranker unavailable" in status["reranker_error"]
    assert "ImportError" in status["reranker_error"]


def test_failure_typed_not_raised_constructor(monkeypatch):
    class Refusing:
        def __init__(self, *args, **kwargs):
            raise ValueError("endpoint must be loopback")

    stub_embeddings(monkeypatch, reranker=Refusing,
                    embedder=Refusing)
    brain = FakeBrain()
    status = attach_memory_models(
        fake_router(), brain,
        ready({"local-llamacpp": ["bge-m3", "qwen3-reranker"]}))
    assert "ValueError" in status["embedder_error"]
    assert "ValueError" in status["reranker_error"]
    assert brain.embedder is None and brain.reranker is None


def test_failure_typed_not_raised_attach_method(monkeypatch):
    stub_embeddings(monkeypatch)

    class RefusingBrain(FakeBrain):
        def attach_embedder(self, embedder):
            raise RuntimeError("brain locked")

    brain = RefusingBrain()
    status = attach_memory_models(
        fake_router(), brain,
        ready({"local-llamacpp": ["bge-m3", "qwen3-reranker"]}))
    assert "RuntimeError" in status["embedder_error"]
    assert status["embedder"] is None
    # Reranker still attaches: one failure starves neither.
    assert status["reranker"] == "qwen3-reranker@local"


def test_attach_no_brain_typed_not_raised():
    status = attach_memory_models(fake_router(), None, ready({}))
    assert status["embedder"] is None
    assert status["reranker"] is None
    assert status["detached"] == []
    assert "no memory brain" in status["embedder_error"]
    assert "no memory brain" in status["reranker_error"]


def test_make_reranker_absent_class_typed(monkeypatch):
    stub_embeddings(monkeypatch, reranker=None)
    errors = {}
    result = make_memory_reranker(
        fake_router(),
        ready({"local-llamacpp": ["qwen3-reranker"]}),
        errors=errors)
    assert result is None
    assert "reranker unavailable" in errors["local-llamacpp"]


# ------------------------------------------- daemon attach point
def test_daemon_sync_memory_state_attaches_both(monkeypatch):
    stub_embeddings(monkeypatch)
    from friday.daemon.core import JarvisDaemon

    calls = []

    class Brain(FakeBrain):
        def sync_consent(self, settings):
            calls.append(("consent", settings))
            return []

        def reembed_batch(self, limit=100):
            calls.append(("reembed", limit,
                          getattr(self.embedder, "name", None)))
            return {"reembedded": 0}

        def revalidation_queue(self, limit=20):
            return []

    brain = Brain()
    panel = types.SimpleNamespace(
        memory_brain=brain,
        profile=types.SimpleNamespace(settings={}),
        router_service=fake_router(),
        local_models=ready({"local-llamacpp": [
            "bge-m3", "qwen3-reranker"]}))
    daemon = types.SimpleNamespace(
        panel=panel, _note_error=lambda *a: None)
    out = JarvisDaemon._sync_memory_state(daemon)
    assert out["embedder_active"] == "bge-m3@local"
    assert out["reranker_active"] == "qwen3-reranker@local"
    assert out["memory_models"]["detached"] == []
    assert brain.embedder.model == "bge-m3"
    assert brain.reranker.model == "qwen3-reranker"
    # Consent sync kept, reembed runs after attach so stored
    # vectors migrate to the new embedder.
    assert calls[0][0] == "consent"
    assert calls[1] == ("reembed", 100, "bge-m3@local")


def test_daemon_sync_honest_when_no_local_models(monkeypatch):
    stub_embeddings(monkeypatch)
    from friday.daemon.core import JarvisDaemon

    class Brain(FakeBrain):
        sync_consent = lambda self, settings: []  # noqa: E731
        reembed_batch = lambda self, limit=100: {}  # noqa: E731
        revalidation_queue = lambda self, limit=20: []  # noqa: E731

    panel = types.SimpleNamespace(
        memory_brain=Brain(),
        profile=types.SimpleNamespace(settings={}),
        router_service=fake_router(),
        local_models={"status": "probing"})
    daemon = types.SimpleNamespace(
        panel=panel, _note_error=lambda *a: None)
    out = JarvisDaemon._sync_memory_state(daemon)
    assert out["embedder_active"] == "hashing-v1-fallback"
    assert out["reranker_active"] is None


# -------------------------------------------- panel attach points
def _make_panel(tmp_path, production=False):
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile, ProfileStore)
    profile = Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()),
        production=production)


def _fake_detect(detected):
    def detect(router_service, **kwargs):
        return {"detected": detected, "errors": {},
                "available": bool(detected),
                "local_preference": None}
    return detect


def test_panel_probe_thread_attaches_memory_models(
        tmp_path, monkeypatch):
    stub_embeddings(monkeypatch)
    monkeypatch.setattr(
        "friday.wiring.detect_local_models",
        _fake_detect({"local-llamacpp": ["bge-m3",
                                         "qwen3-reranker"]}))
    panel = _make_panel(tmp_path, production=True)
    thread = panel._local_models_thread
    assert thread is not None  # boot did not block on probe
    thread.join(timeout=30)
    assert not thread.is_alive()
    assert panel.local_models["status"] == "ready"
    assert panel.local_models["memory_models"] == {
        "embedder": "bge-m3@local",
        "reranker": "qwen3-reranker@local", "detached": []}
    assert panel.memory_brain.embedder.name == "bge-m3@local"
    assert panel.memory_brain.reranker.name == \
        "qwen3-reranker@local"


def test_router_local_refresh_attaches_and_reports(
        tmp_path, monkeypatch):
    stub_embeddings(monkeypatch)
    from fastapi.testclient import TestClient

    from friday.api.app import create_jarvis_api
    panel = _make_panel(tmp_path)
    assert panel.memory_brain.embedder is None
    monkeypatch.setattr(
        "friday.wiring.detect_local_models",
        _fake_detect({"local-llamacpp": ["bge-m3",
                                         "qwen3-reranker"]}))
    client = TestClient(create_jarvis_api(api_key="", panel=panel))
    # residual31: GET is a read-only snapshot; probing and
    # attaching happen on POST /router/local/probe.
    assert client.get(
        "/api/panel/router/local").json()["local"][
            "status"] == "not_probed"
    assert panel.memory_brain.embedder is None
    response = client.post("/api/panel/router/local/probe")
    assert response.status_code == 200
    body = response.json()
    assert body["memory_models"] == {
        "embedder": "bge-m3@local",
        "reranker": "qwen3-reranker@local", "detached": []}
    assert body["local"]["memory_models"] == body["memory_models"]
    assert panel.memory_brain.embedder.name == "bge-m3@local"
    assert panel.memory_brain.reranker.name == \
        "qwen3-reranker@local"
    # Refresh that loses the models detaches them again.
    monkeypatch.setattr(
        "friday.wiring.detect_local_models", _fake_detect({}))
    body = client.post("/api/panel/router/local/probe").json()
    assert body["memory_models"]["detached"] == [
        "embedder", "reranker"]
    assert panel.memory_brain.embedder is None
    assert panel.memory_brain.reranker is None
