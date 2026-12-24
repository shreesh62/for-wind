"""Audit keyed22 holdouts: embed/rerank-only local presence
must never count as chat/keyed-chat availability anywhere
(keyed list, alias, doctor, escalation, setup, router status,
panel copy), while memory attach still sees the detected
embedding/reranker ids and chat-detected local still counts.
Fake opener/transport only, no network, no PC, voice off."""
from __future__ import annotations

import json
import types
from pathlib import Path

import pytest

from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore)
from friday.router import RouterService
from friday.wiring import (
    LifecyclePoller, RouterServiceAdapter, attach_memory_models,
    detect_local_models)

LLAMA = "local-llamacpp"
OLLAMA = "local-ollama"


def make_service(tmp_path):
    profile = Profile(user_name="Test User")
    broker = CredentialBroker(profile, InMemoryBackend())
    return RouterService(
        profile, broker, tmp_path,
        transport=lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("no transport in keyed22 tests")))


def catalogue(*ids):
    return json.dumps({"data": [{"id": i} for i in ids]})


def opener_for(mapping):
    def opener(url, timeout):
        provider = LLAMA if ":8080" in url else OLLAMA
        return mapping.get(provider, (404, "{}"))
    return opener


def detect(service, mapping):
    return detect_local_models(
        service, opener=opener_for(mapping))


def make_panel(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)
    from friday.api.routes.panel import PanelState
    profile = Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def check(report, name):
    return next(c for c in report["checks"]
                if c["name"] == name)


# ------------------------------------------------ keyed / alias
def test_embed_only_not_keyed_no_local_alias(tmp_path):
    service = make_service(tmp_path)
    result = detect(service, {OLLAMA: (200, catalogue("bge-m3"))})
    assert result["chat_available"] is False
    assert result["embedding_available"] is True
    adapter = RouterServiceAdapter(service)
    # Even a stale adapter-side detected-id map must not
    # resurrect embed-only presence as chat availability.
    adapter.local_models = {OLLAMA: ["bge-m3"]}
    assert adapter.keyed_providers() == []
    assert adapter.get_available_providers() == []
    assert adapter.available is False


def test_rerank_only_not_keyed(tmp_path):
    service = make_service(tmp_path)
    result = detect(
        service, {LLAMA: (200, catalogue("qwen3-reranker"))})
    assert result["reranker_available"] is True
    adapter = RouterServiceAdapter(service)
    adapter.local_models = {LLAMA: ["qwen3-reranker"]}
    assert adapter.keyed_providers() == []
    assert "local" not in adapter.get_available_providers()


def test_chat_local_still_keyed_with_alias(tmp_path):
    service = make_service(tmp_path)
    detect(service, {
        LLAMA: (200, catalogue("plain-chat-7b")),
        OLLAMA: (200, catalogue("bge-m3"))})
    adapter = RouterServiceAdapter(service)
    # Mixed: only the chat provider is keyed-chat.
    assert adapter.keyed_providers() == [LLAMA]
    available = adapter.get_available_providers()
    assert LLAMA in available and "local" in available
    assert OLLAMA not in available
    assert adapter.available is True


def test_unknown_local_never_keyed(tmp_path):
    # Fresh service: vault seeds state="local" for keyless
    # providers before any probe; that is unknown, not chat.
    service = make_service(tmp_path)
    adapter = RouterServiceAdapter(service)
    assert adapter.keyed_providers() == []
    assert adapter.get_available_providers() == []


def test_providers_view_fallback_embed_vs_chat():
    def adapter_for(rows):
        return RouterServiceAdapter(types.SimpleNamespace(
            providers_view=lambda: rows))
    embed_row = {
        "id": OLLAMA, "needs_key": False, "local_present": True,
        "key": {"state": "local", "saved": False},
        "models": [{"id": "bge-m3", "roles": ["embeddings"],
                    "seed": False}]}
    chat_row = {
        "id": LLAMA, "needs_key": False, "local_present": True,
        "key": {"state": "local", "saved": False},
        "models": [{"id": "chat-7b",
                    "roles": ["executor", "answer"],
                    "seed": False}]}
    unknown_row = {
        "id": OLLAMA, "needs_key": False,
        "key": {"state": "local", "saved": False},
        "models": [{"id": "local", "roles": ["executor"],
                    "seed": True}]}
    cloud_row = {"id": "nvidia", "chat_available": True,
                 "models": [{"id": "chat-1", "roles": ["executor"]}],
                 "key": {"state": "saved", "saved": True}}
    assert adapter_for(
        [embed_row]).keyed_providers() == []
    assert adapter_for(
        [unknown_row]).keyed_providers() == []
    assert adapter_for(
        [embed_row, chat_row, cloud_row]
    ).keyed_providers() == [LLAMA, "nvidia"]


def test_custom_keyless_embed_only_not_keyed(tmp_path):
    service = make_service(tmp_path)
    service.registry.add_custom({
        "id": "mybox-embed", "base_url": "http://127.0.0.1:9999/v1",
        "auth": "none-local", "needs_key": False,
        "privacy": "local",
        "models": [{"id": "vec-1", "roles": ["embeddings"]}]})
    service.registry.add_custom({
        "id": "mybox-chat", "base_url": "http://127.0.0.1:9998/v1",
        "auth": "none-local", "needs_key": False,
        "privacy": "local",
        "models": [{"id": "chat-1", "roles": ["executor"]}]})
    # Vault seeds keyless providers as state="local" at boot;
    # simulate that seeding for the custom pair.
    from friday.router.vault import KeyStatus
    for pid in ("mybox-embed", "mybox-chat"):
        service.vault._status[pid] = KeyStatus(
            pid, saved=False, state="local")
    adapter = RouterServiceAdapter(service)
    assert adapter.keyed_providers() == ["mybox-chat"]
    rows = {r["id"]: r for r in service.providers_view()}
    assert rows["mybox-embed"]["chat_available"] is False
    assert rows["mybox-embed"]["embedding_available"] is True
    assert rows["mybox-chat"]["chat_available"] is True


# --------------------------------------- providers_view / router
def test_providers_view_and_route_state_embed_only(tmp_path):
    service = make_service(tmp_path)
    detect(service, {OLLAMA: (200, catalogue("bge-m3"))})
    row = next(r for r in service.providers_view()
               if r["id"] == OLLAMA)
    assert row["local_present"] is True
    assert row["chat_available"] is False
    assert row["embedding_available"] is True
    state = service.route_state(role="answer",
                                sensitivity="public")
    assert state["usable"] is False
    assert state["local_detected"] == []
    assert "Local model only" not in state.get("notice", "")
    assert "embedding" in state.get("notice", "").lower()
    assert "does not answer" in state.get("notice", "")


def test_route_state_openrouter_notice_not_hidden_by_embed(
        tmp_path):
    service = make_service(tmp_path)
    service.store_key("openrouter", "fake-test-key-1234567890")
    detect(service, {OLLAMA: (200, catalogue("bge-m3"))})
    state = service.route_state(role="answer",
                                sensitivity="public")
    # Embed-only local must not suppress the OpenRouter-only
    # reliability notice as if a local chat fallback existed.
    assert "Only OpenRouter is keyed" in state.get(
        "notice", "")


def test_route_state_chat_local_counts(tmp_path):
    service = make_service(tmp_path)
    detect(service, {LLAMA: (200, catalogue("plain-chat-7b"))})
    state = service.route_state(role="answer",
                                sensitivity="public")
    assert state["local_detected"] == [LLAMA]
    assert "Local model only" in state.get("notice", "")


def test_self_awareness_embed_and_unknown_not_ready(tmp_path):
    from friday.self_awareness import capability_registry
    service = make_service(tmp_path)
    # Unknown (pre-probe seeded local state) is not ready.
    reg = capability_registry(
        router_providers=service.providers_view())
    assert reg["model_providers_ready"] == []
    detect(service, {OLLAMA: (200, catalogue("bge-m3"))})
    reg = capability_registry(
        router_providers=service.providers_view())
    assert reg["model_providers_ready"] == []
    models_cap = next(c for c in reg["capabilities"]
                      if c["id"] == "models")
    assert models_cap["ready"] is False
    detect(service, {LLAMA: (200, catalogue("plain-chat-7b"))})
    reg = capability_registry(
        router_providers=service.providers_view())
    assert reg["model_providers_ready"] == [LLAMA]


def test_lifecycle_poller_never_polls_local_as_keyed(tmp_path):
    service = make_service(tmp_path)
    detect(service, {OLLAMA: (200, catalogue("bge-m3"))})
    poller = LifecyclePoller(service)
    assert poller.due_providers(now=10 ** 10) == []
    service.store_key("nvidia", "fake-test-key-1234567890")
    assert poller.due_providers(now=10 ** 10) == ["nvidia"]


# ------------------------------------------------------- doctor
def test_doctor_embed_only_not_ok_chat_ok():
    from friday.hardening.doctor import doctor_report
    embed = doctor_report(providers=[{
        "id": OLLAMA, "needs_key": False, "local_present": True,
        "chat_available": False, "embedding_available": True,
        "key": {"state": "local", "saved": False},
        "models": [{"id": "bge-m3", "roles": ["embeddings"]}]}])
    providers = check(embed, "providers")
    assert providers["status"] == "warn"
    assert "no cloud key needed" not in providers["detail"]
    assert "embedding" in providers["detail"].lower()
    chat = doctor_report(providers=[{
        "id": LLAMA, "needs_key": False, "local_present": True,
        "chat_available": True,
        "key": {"state": "local", "saved": False},
        "models": [{"id": "chat-7b", "roles": ["executor"]}]}])
    assert check(chat, "providers")["status"] == "ok"
    # Models evidence alone (no explicit flag) also decides.
    models_only = doctor_report(providers=[{
        "id": OLLAMA, "needs_key": False, "local_present": True,
        "key": {"state": "local", "saved": False},
        "models": [{"id": "bge-m3", "roles": ["embeddings"]}]}])
    assert check(models_only, "providers")["status"] == "warn"


# ------------------------------------------- panel integration
def test_panel_embed_rerank_only_everywhere(
        tmp_path, monkeypatch):
    panel = make_panel(tmp_path, monkeypatch)
    result = detect(panel.router_service, {
        LLAMA: (200, catalogue("bge-m3", "qwen3-reranker"))})
    panel.local_models = {"status": "ready", **result}
    assert panel.router_adapter.keyed_providers() == []
    assert panel.wiring_status()["keyed_providers"] == []
    # Escalation: no local chat, no cloud, no score boost.
    own = panel.escalator.refresh_own()
    assert own.local_available is False
    assert own.cloud_available is False
    assert own.any_available is False
    assert own.reasoning_score == 65
    assert own.code_score == 65
    # Doctor + offline drill: embed/rerank is not reasoning.
    report = panel.doctor_view()
    assert check(report, "providers")["status"] == "warn"
    drill = panel.hardening.run_offline_drill()
    reasoning = next(c for c in drill["checks"]
                     if c["capability"]
                     == "local model reasoning")
    assert reasoning["works"] is False
    # Setup: model key not done, copy says why honestly.
    setup = panel.setup_checklist()
    item = next(i for i in setup["items"]
                if i["id"] == "model_key")
    assert item["done"] is False
    assert "does not answer" in item["next"]
    assert setup["diagnosis"]["keyed_providers"] == []
    assert setup["diagnosis"]["local_chat_providers"] == []
    # Briefing must not list the embed provider as ready.
    assert LLAMA not in panel.briefing()["text"]


def test_panel_chat_local_counts_not_cloud(
        tmp_path, monkeypatch):
    panel = make_panel(tmp_path, monkeypatch)
    result = detect(panel.router_service, {
        LLAMA: (200, catalogue("plain-chat-7b"))})
    panel.local_models = {"status": "ready", **result}
    assert panel.router_adapter.keyed_providers() == [LLAMA]
    own = panel.escalator.refresh_own()
    assert own.local_available is True
    # Local chat is not cloud availability.
    assert own.cloud_available is False
    assert own.any_available is True
    report = panel.doctor_view()
    assert check(report, "providers")["status"] == "ok"
    drill = panel.hardening.run_offline_drill()
    reasoning = next(c for c in drill["checks"]
                     if c["capability"]
                     == "local model reasoning")
    assert reasoning["works"] is True
    setup = panel.setup_checklist()
    assert setup["diagnosis"]["local_chat_providers"] == [LLAMA]


def test_panel_probing_unknown_not_available(
        tmp_path, monkeypatch):
    panel = make_panel(tmp_path, monkeypatch)
    for status in ("probing", "not_probed", "error"):
        panel.local_models = {
            "status": status,
            "detected": {LLAMA: ["bge-m3"]},
            "chat_available": False,
            "embedding_available": True}
        drill = panel.hardening.run_offline_drill()
        reasoning = next(c for c in drill["checks"]
                         if c["capability"]
                         == "local model reasoning")
        assert reasoning["works"] is False, status
    assert panel.router_adapter.keyed_providers() == []
    own = panel.escalator.refresh_own()
    assert own.local_available is False
    assert own.cloud_available is False


# -------------------------------------- memory attach preserved
def test_memory_attach_still_sees_embed_and_rerank(
        tmp_path, monkeypatch):
    import friday.wiring as wiring
    monkeypatch.setattr(
        wiring, "_embeddings_probe",
        lambda base, model, timeout=5.0: [0.1, 0.2],
        raising=False)
    service = make_service(tmp_path)
    result = detect(service, {
        LLAMA: (200, catalogue("bge-m3", "qwen3-reranker"))})
    brain = types.SimpleNamespace(embedder=None, reranker=None)
    status = attach_memory_models(
        service, brain, {"status": "ready", **result})
    assert status["embedder"] == "bge-m3@local"
    assert status["reranker"] == "qwen3-reranker@local"
    assert brain.embedder.model == "bge-m3"
    assert brain.reranker.model == "qwen3-reranker"
    # ...while chat availability stays honestly absent.
    assert RouterServiceAdapter(
        service).keyed_providers() == []


# ---------------------------------------------------- panel copy
def test_panel_copy_chat_providers_and_probing():
    html = (Path(__file__).resolve().parents[2]
            / "friday" / "ui" / "panel.html").read_text(
                encoding="utf-8")
    assert "Chat providers" in html
    assert "Providers with keys" not in html
    assert "still probing" in html.lower()
    assert "embedding/reranker only" in html


@pytest.mark.parametrize("ids", [
    ("bge-m3",), ("qwen3-reranker",),
    ("bge-m3", "qwen3-reranker"),
    ("embeddinggemma:latest", "some-reranker"),
])
def test_no_model_answer_copy_embed_only(
        tmp_path, monkeypatch, ids):
    panel = make_panel(tmp_path, monkeypatch)
    result = detect(panel.router_service, {
        LLAMA: (200, catalogue(*ids))})
    panel.local_models = {"status": "ready", **result}
    out = panel.handle_command_text(
        "explain quantum tunnelling in detail please")
    # No chat route: honest no-model/setup copy, never a
    # claim that a saved key/local chat route exists.
    assert LLAMA not in out["answer"]
    assert "Provider key(s) are saved" not in out["answer"]
