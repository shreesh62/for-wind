"""Audit setup23 holdouts: local-only readiness semantics.

A chat-detected local model satisfies setup exactly like a
green cloud key (cloud key is an alternative, not mandatory);
embed/rerank-only and probing/unknown never do; a not-ready
cloud config never counts and never blocks a working local
route, surfacing as a named non-blocking warning instead.
Voice stays optional for ready, required for fully_ready.
Fake opener/transport only, no network, no PC, voice off.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore)
from friday.router import TransportResponse
from friday.wiring import detect_local_models

ROOT = Path(__file__).resolve().parents[2]
LLAMA = "local-llamacpp"
FAKE_KEY = "fake-test-key-1234567890"


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def make_panel(tmp_path, monkeypatch, transport=None):
    from friday.api.routes.panel import PanelState
    profile = Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()),
        router_transport=transport)
    panel.onboarded = True
    # Real Chrome profile discovered + selected: the only
    # remaining setup variable in these holdouts is the model
    # item (and voice, separately).
    monkeypatch.setattr(panel, "chrome_profile_view", lambda: {
        "profiles": [{"directory": "Default"}],
        "chrome_executable_found": True,
        "selection": {"mode": "primary",
                      "profile_directory": "Default"}})
    return panel


def detect(panel, *ids):
    def opener(url, timeout):
        if ":8080" in url:
            return 200, json.dumps(
                {"data": [{"id": i} for i in ids]})
        return 404, "{}"
    result = detect_local_models(
        panel.router_service, opener=opener)
    panel.local_models = {"status": "ready", **result}
    return result


def model_item(setup):
    return next(i for i in setup["items"]
                if i["id"] == "model_key")


def doctor_providers(panel):
    report = panel.doctor_view()
    return next(c for c in report["checks"]
                if c["name"] == "providers")


def green_transport(method, url, headers, payload, timeout):
    if method == "GET":
        return TransportResponse(
            200, {}, {"data": [
                {"id": "nvidia/nemotron-3.5-lightning-30b-a3b"}]},
            latency_s=0.01)
    return TransportResponse(
        200, {}, {"choices": [
            {"message": {"content": "ok"}}],
            "usage": {"prompt_tokens": 1,
                      "completion_tokens": 1}},
        latency_s=0.01)


# ------------------------------------------------ required holdouts
def test_local_chat_only_ready_no_cloud_key(tmp_path, monkeypatch):
    panel = make_panel(tmp_path, monkeypatch)
    detect(panel, "plain-chat-7b")
    setup = panel.setup_checklist()
    item = model_item(setup)
    assert item["done"] is True
    assert item["code"] == "ok"
    assert "no cloud key needed" in item["next"]
    assert "paste a free" not in item["next"].lower()
    assert setup["ready"] is True
    assert setup["chat_ready"] is True
    assert setup["diagnosis"]["blocking"] == []
    assert setup["diagnosis"]["model_ready_via"] == ["local"]
    assert setup["diagnosis"]["green_providers"] == []
    assert setup["warnings"] == []
    # Every consumer agrees.
    check = doctor_providers(panel)
    assert check["status"] == "ok"
    assert "no cloud key needed" in check["detail"]
    assert LLAMA in panel.briefing()["text"]
    assert "no cloud key needed" in panel.briefing()["text"]
    out = panel.conversation.handle("setup status")
    assert "no cloud key needed" in out["answer"]
    assert "provider test decides" not in out["answer"]


def test_embed_only_local_not_ready(tmp_path, monkeypatch):
    panel = make_panel(tmp_path, monkeypatch)
    detect(panel, "bge-m3", "qwen3-reranker")
    setup = panel.setup_checklist()
    item = model_item(setup)
    assert item["done"] is False
    assert setup["ready"] is False
    assert setup["chat_ready"] is False
    assert "model_key" in setup["diagnosis"]["blocking"]
    assert setup["diagnosis"]["model_ready_via"] == []
    assert "does not answer" in item["next"]
    assert doctor_providers(panel)["status"] == "warn"


def test_probing_not_ready_unknown_wording(tmp_path, monkeypatch):
    panel = make_panel(tmp_path, monkeypatch)
    panel.local_models = {"status": "probing"}
    setup = panel.setup_checklist()
    item = model_item(setup)
    assert item["done"] is False
    assert item["code"] == "local_probing_unknown"
    assert "unknown" in item["next"]
    assert "not absent" in item["next"]
    assert "not ready on local alone yet" in item["next"]
    assert setup["ready"] is False
    assert setup["diagnosis"]["local_probe_status"] == "probing"
    check = doctor_providers(panel)
    assert check["status"] == "warn"
    assert "unknown yet" in check["detail"]
    assert "unknown yet" in panel.briefing()["text"]


def test_probing_with_stale_local_row_still_not_ready(
        tmp_path, monkeypatch):
    panel = make_panel(tmp_path, monkeypatch)
    detect(panel, "plain-chat-7b")
    assert panel.setup_checklist()["ready"] is True
    # A fresh probe in flight: the stale row must not keep
    # claiming ready while detection is unknown again.
    panel.local_models = {"status": "probing"}
    setup = panel.setup_checklist()
    assert model_item(setup)["done"] is False
    assert model_item(setup)["code"] == "local_probing_unknown"
    assert setup["ready"] is False
    assert doctor_providers(panel)["status"] == "warn"


def test_local_plus_broken_cloud_ready_with_warning(
        tmp_path, monkeypatch):
    panel = make_panel(tmp_path, monkeypatch)
    stored = panel.router_service.store_key("cloudflare", FAKE_KEY)
    assert stored["state"] == "not_ready"
    detect(panel, "plain-chat-7b")
    setup = panel.setup_checklist()
    item = model_item(setup)
    assert item["done"] is True
    assert setup["ready"] is True
    assert setup["chat_ready"] is True
    assert setup["diagnosis"]["blocking"] == []
    assert setup["diagnosis"]["not_ready_providers"] == [
        "cloudflare"]
    # Named non-blocking warning with the exact fix, in the
    # item, the top-level warnings and the diagnosis.
    assert len(setup["warnings"]) == 1
    warning = setup["warnings"][0]
    assert warning.startswith("Non-blocking warning")
    assert "cloudflare" in warning
    assert "account id is missing" in warning
    assert "Settings section" in warning
    assert "Model providers section" in warning
    assert "does not block setup" in warning
    assert item["warnings"] == setup["warnings"]
    assert setup["diagnosis"]["warnings"] == setup["warnings"]
    assert warning in item["next"]
    # Doctor agrees: ok, warning named, optional fix given.
    check = doctor_providers(panel)
    assert check["status"] == "ok"
    assert "Non-blocking warning" in check["detail"]
    assert "cloudflare" in check["detail"]
    assert "does not block setup" in check["next_step"]


def test_broken_cloud_alone_not_ready_named_fix(
        tmp_path, monkeypatch):
    panel = make_panel(tmp_path, monkeypatch)
    panel.router_service.store_key("cloudflare", FAKE_KEY)
    panel.local_models = {
        "status": "ready", "detected": {},
        "chat_available": False}
    setup = panel.setup_checklist()
    item = model_item(setup)
    assert item["done"] is False
    assert item["code"] == "provider_not_ready"
    assert setup["ready"] is False
    assert setup["warnings"] == []
    assert "account id is missing" in item["next"]
    assert "Settings section" in item["next"]
    assert "Model providers section" in item["next"]
    assert "Test alone cannot fix" in item["next"]
    check = doctor_providers(panel)
    assert check["status"] == "warn"
    assert "account id" in check["detail"]
    assert "Settings section" in check["next_step"]


def test_green_cloud_alone_ready(tmp_path, monkeypatch):
    panel = make_panel(
        tmp_path, monkeypatch, transport=green_transport)
    panel.router_service.store_key("nvidia", "nvapi-Ab3dEf6hIjKlMnOpQrStUvWx")
    tested = panel.router_service.test_key("nvidia")
    assert tested["state"] == "green"
    panel.local_models = {
        "status": "ready", "detected": {},
        "chat_available": False}
    setup = panel.setup_checklist()
    item = model_item(setup)
    assert item["done"] is True
    assert setup["ready"] is True
    assert setup["diagnosis"]["model_ready_via"] == [
        "green_cloud"]
    assert setup["diagnosis"]["local_chat_providers"] == []
    assert doctor_providers(panel)["status"] == "ok"


def test_voice_missing_ready_but_not_fully_ready(
        tmp_path, monkeypatch):
    panel = make_panel(tmp_path, monkeypatch)
    detect(panel, "plain-chat-7b")
    setup = panel.setup_checklist()
    assert setup["ready"] is True
    assert setup["chat_ready"] is True
    assert setup["voice_ready"] is False
    assert setup["fully_ready"] is False
    # Voice present: only then fully_ready.
    panel.voice_components = {"ready": True, "files": {}}
    monkeypatch.setattr(
        panel, "voice_models_installed", lambda: True)
    setup = panel.setup_checklist()
    assert setup["voice_ready"] is True
    assert setup["fully_ready"] is True


def test_stale_chrome_pin_still_blocks_with_local(
        tmp_path, monkeypatch):
    panel = make_panel(tmp_path, monkeypatch)
    detect(panel, "plain-chat-7b")
    panel.profile.settings["browser.chrome_profile_mode"] = \
        "selected"
    panel.profile.settings[
        "browser.chrome_profile_directory"] = "Profile 9"
    monkeypatch.setattr(panel, "chrome_profile_view", lambda: {
        "profiles": [{"directory": "Default"}],
        "chrome_executable_found": True,
        "selection": {"mode": "selected",
                      "profile_directory": "Profile 9"},
        "selection_error": "Selected Chrome profile 'Profile 9' "
                           "was not found in your real Chrome"})
    setup = panel.setup_checklist()
    assert model_item(setup)["done"] is True
    chrome = next(i for i in setup["items"]
                  if i["id"] == "chrome")
    assert chrome["done"] is False
    assert chrome["code"] == "chrome_selection_stale"
    assert "Chrome profile (real Chrome only) section" in \
        chrome["next"]
    assert setup["ready"] is False
    assert setup["chat_ready"] is False
    assert setup["fully_ready"] is False
    assert setup["diagnosis"]["blocking"] == ["chrome"]


# ------------------------------------------------ extra agreement
def test_local_plus_saved_not_green_warns_not_blocks(
        tmp_path, monkeypatch):
    panel = make_panel(tmp_path, monkeypatch)
    panel.router_service.store_key(
        "openrouter", "sk-or-" + "v1-Ab3dEf6hIjKlMnOpQrStUvWxYz0123456789abcd")
    detect(panel, "plain-chat-7b")
    setup = panel.setup_checklist()
    assert setup["ready"] is True
    assert len(setup["warnings"]) == 1
    assert "openrouter" in setup["warnings"][0]
    assert "does not block setup" in setup["warnings"][0]
    # The OpenRouter-only reliability notice must not claim
    # local does not exist.
    assert "Only OpenRouter is keyed" not in \
        model_item(setup)["next"]


def test_local_route_unusable_not_done(tmp_path, monkeypatch):
    panel = make_panel(tmp_path, monkeypatch)
    detect(panel, "plain-chat-7b")
    monkeypatch.setattr(
        panel.router_service, "route_state",
        lambda **kw: {"usable": False,
                      "explain": "local route unhealthy"})
    setup = panel.setup_checklist()
    item = model_item(setup)
    assert item["done"] is False
    assert item["code"] == "local_chat_route_unusable"
    assert setup["ready"] is False


def test_no_model_copy_local_alternative(tmp_path, monkeypatch):
    panel = make_panel(tmp_path, monkeypatch)
    detect(panel, "bge-m3")
    out = panel.handle_command_text(
        "explain quantum tunnelling in detail please")
    assert "local chat model" in out["answer"]
    assert "Model providers section" in out["answer"]
    assert "free key in Settings" not in out["answer"]


def test_panel_wizard_and_docs_copy_agree():
    html = (ROOT / "friday/ui/panel.html").read_text(
        encoding="utf-8")
    quick = (ROOT / "docs/QUICKSTART.md").read_text(
        encoding="utf-8")
    # Wizard key step reflects local-detected / probing state
    # from the setup checklist, never a must-add-key claim.
    assert "local_ready" in html
    assert "no cloud key is needed" in html
    assert "local_probing_unknown" in html
    assert "not ready on local alone yet" in html
    assert "embedding/reranker-only" in html
    # Ready box stays visible while a warning is named.
    assert "setup.warnings" in html
    assert "non-blocking warning" in html
    # Exact section names, no phantom Settings submenus.
    for text in (html, quick):
        assert "Settings, Model providers" not in text
        assert "Settings, Chrome profile" not in text
    assert "Model providers" in html
    assert "Chrome profile (real Chrome only)" in html
    # Docs truth matches the semantics.
    assert "detected local chat model needs no cloud" in quick
    assert "non-blocking warning" in quick
    assert "fully ready" in quick
    doctor = (ROOT / "friday/hardening/doctor.py").read_text(
        encoding="utf-8")
    assert "Settings, Model providers" not in doctor
    assert "Settings, Chrome profile" not in doctor


def test_bare_local_presence_unknown_not_embedding_only(
        tmp_path, monkeypatch):
    # Integration (setup23 x probe23): a legacy presence claim
    # over seed placeholders is unknown/not chat-ready in the
    # checklist too, never fabricated as embedding-only.
    panel = make_panel(tmp_path, monkeypatch)
    panel.router_service.vault.set_local_present(LLAMA, True)
    setup = panel.setup_checklist()
    item = model_item(setup)
    assert item["done"] is False
    assert setup["ready"] is False
    assert "unknown/not chat-ready" in item["next"]
    assert "embedding/reranker-only model is detected" \
        not in item["next"]
    assert setup["diagnosis"]["local_unknown_providers"] == [LLAMA]
    assert setup["diagnosis"]["local_nonchat_providers"] == []
