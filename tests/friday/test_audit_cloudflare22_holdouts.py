"""Audit cloudflare22 holdouts: a keyed provider whose endpoint
URL template is unresolved (Cloudflare without a valid account
id, or any provider template) is saved-but-not-ready -- never
routable, never keyed-ready, and no request is ever built with
an unresolved placeholder.  Fake transport only."""

from __future__ import annotations

import pytest

from friday.profile import CredentialBroker, InMemoryBackend, Profile
from friday.router.adapter import OpenAIAdapter, TransportResponse
from friday.router.providers import (
    ModelSpec, PrivacyClass, ProviderConfigError, ProviderRegistry,
    ProviderSpec, Role, Sensitivity)
from friday.router.routing import RouteRequest
from friday.router.service import RouterService
from friday.wiring import LifecyclePoller, RouterServiceAdapter

FAKE_KEY = "fake-test-key-1234567890"


class FakeTransport:
    def __init__(self):
        self.calls = []

    def __call__(self, method, url, headers, payload, timeout):
        self.calls.append({"method": method, "url": url,
                           "payload": payload})
        if method == "GET":
            return TransportResponse(
                200, {}, {"data": [{"id": "m"}]}, latency_s=0.01)
        return TransportResponse(200, {}, {"choices": [
            {"message": {"content": "ok"}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1}},
            latency_s=0.01)


def make_service(tmp_path, settings=None):
    profile = Profile(user_name="Test User",
                      settings=dict(settings or {}))
    transport = FakeTransport()
    service = RouterService(
        profile, CredentialBroker(profile, InMemoryBackend()),
        tmp_path, transport=transport)
    service.vault.local_present = {
        "local-llamacpp": False, "local-ollama": False}
    return service, transport


# ------------------------------------------------------- registry
@pytest.mark.parametrize("settings,code", [
    ({}, "missing_account_id"),
    ({"router.cloudflare_account_id": ""}, "missing_account_id"),
    ({"router.cloudflare_account_id": None}, "missing_account_id"),
    ({"router.cloudflare_account_id": "has space"},
     "invalid_account_id"),
    ({"router.cloudflare_account_id": " padded-1 "},
     "invalid_account_id"),
    ({"router.cloudflare_account_id": "a/b"}, "invalid_account_id"),
    ({"router.cloudflare_account_id": "../evil"},
     "invalid_account_id"),
    ({"router.cloudflare_account_id": "a?x=1"},
     "invalid_account_id"),
    ({"router.cloudflare_account_id": "a#frag"},
     "invalid_account_id"),
    ({"router.cloudflare_account_id": "a%2fb"},
     "invalid_account_id"),
    ({"router.cloudflare_account_id": "a:b@c"},
     "invalid_account_id"),
    ({"router.cloudflare_account_id": "x" * 65},
     "invalid_account_id"),
    ({"router.cloudflare_account_id": 12345},
     "invalid_account_id"),
    ({"router.cloudflare_account_id": ["acct"]},
     "invalid_account_id"),
])
def test_cloudflare_without_valid_account_not_ready(settings, code):
    registry = ProviderRegistry(settings=settings)
    error = registry.config_error("cloudflare")
    assert error is not None
    assert error.code == code
    with pytest.raises(ProviderConfigError) as caught:
        registry.base_url("cloudflare")
    assert caught.value.code == code
    # Personal/public/secret all fail closed while unresolved.
    for sensitivity in Sensitivity:
        assert registry.privacy_allows("cloudflare", sensitivity) is False


def test_malformed_account_id_never_echoed():
    bad = "evil/<script>?x=1"
    registry = ProviderRegistry(settings={
        "router.cloudflare_account_id": bad})
    error = registry.config_error("cloudflare")
    assert bad not in str(error)
    assert bad not in str(error.to_dict())


def test_valid_account_id_still_resolves_and_allows_personal():
    registry = ProviderRegistry(settings={
        "router.cloudflare_account_id": "Acct_123-xyz"})
    assert registry.config_error("cloudflare") is None
    assert registry.base_url("cloudflare") == (
        "https://api.cloudflare.com/client/v4/accounts/"
        "Acct_123-xyz/ai/v1")
    assert registry.privacy_allows(
        "cloudflare", Sensitivity.PERSONAL) is True
    assert registry.privacy_allows(
        "cloudflare", Sensitivity.SECRET) is False


def test_clean_base_url_override_needs_no_account_id():
    registry = ProviderRegistry(settings={
        "router.cloudflare_base_url":
            "https://api.cloudflare.com/client/v4/accounts/"
            "realacct/ai/v1"})
    assert registry.config_error("cloudflare") is None
    assert registry.base_url("cloudflare") == (
        "https://api.cloudflare.com/client/v4/accounts/"
        "realacct/ai/v1")


def test_generic_template_provider_same_rule():
    spec = ProviderSpec(
        id="acme", name="Acme",
        base_url="https://api.acme.example/{tenant}/v1",
        privacy=PrivacyClass.PERSONAL_OK,
        models=[ModelSpec(id="m", roles=(Role.EXECUTOR,))])
    registry = ProviderRegistry(providers=[spec])
    error = registry.config_error("acme")
    assert error.code == "unresolved_url_template"
    assert error.placeholder == "tenant"
    assert registry.privacy_allows("acme", Sensitivity.PUBLIC) is False
    # A resolvable generic template still resolves.
    assert spec.resolve_base_url({"tenant": "team-1"}) == \
        "https://api.acme.example/team-1/v1"
    with pytest.raises(ProviderConfigError) as caught:
        spec.resolve_base_url({"tenant": "a/b"})
    assert caught.value.code == "invalid_url_template_value"
    assert caught.value.placeholder == "tenant"
    broken = ProviderSpec(
        id="broken", name="Broken",
        base_url="https://api.example/{tenant/v1")
    assert ProviderRegistry(
        providers=[broken]).config_error("broken").code == \
        "malformed_url_template"


def test_adapter_refuses_unresolved_template_directly():
    registry = ProviderRegistry()
    spec = registry.get("cloudflare")
    calls = []

    def transport(*args):
        calls.append(args)
        return TransportResponse(200, {}, {})

    with pytest.raises(ProviderConfigError) as caught:
        OpenAIAdapter(spec, spec.base_url, transport)
    assert caught.value.code == "unresolved_url_template"
    assert calls == []


# ------------------------------------------------- service surfaces
def test_keyed_cloudflare_without_account_never_routes(tmp_path):
    service, transport = make_service(tmp_path)
    stored = service.store_key("cloudflare", FAKE_KEY)
    assert stored["saved"] is True
    assert stored["state"] == "not_ready"
    assert stored["code"] == "missing_account_id"
    assert service.vault.has_key("cloudflare") is False
    assert "cloudflare" not in \
        RouterServiceAdapter(service).keyed_providers()
    view = next(p for p in service.providers_view()
                if p["id"] == "cloudflare")
    assert view["ready"] is False
    assert view["config_error"]["code"] == "missing_account_id"
    assert view["personal_allowed"] is False

    for sensitivity in (Sensitivity.PERSONAL, Sensitivity.PUBLIC):
        decision = service.router.route(RouteRequest(
            role=Role.EXECUTOR, sensitivity=sensitivity,
            pinned_provider="cloudflare"))
        assert decision.primary is None
        assert any("missing_account_id" in r["reason"]
                   for r in decision.rejected)
    result = service.router.execute(
        RouteRequest(role=Role.EXECUTOR,
                     sensitivity=Sensitivity.PERSONAL,
                     pinned_provider="cloudflare"),
        [{"role": "user", "content": "summarise my inbox"}])
    assert result.ok is False
    assert transport.calls == []  # personal data sent nowhere

    state = service.route_state(role="executor",
                                sensitivity="personal")
    assert "cloudflare" not in state["keyed"]
    assert state["not_ready"][0]["code"] == "missing_account_id"
    assert "account id is missing" in state["notice"]


def test_test_key_and_poll_never_probe_unresolved(tmp_path):
    service, transport = make_service(tmp_path)
    service.store_key("cloudflare", FAKE_KEY)
    tested = service.test_key("cloudflare")
    assert tested["state"] == "not_ready"
    assert tested["code"] == "missing_account_id"
    poll = service.poll_catalogue("cloudflare")
    assert poll["ok"] is False
    assert poll["error"] == "missing_account_id"
    assert "cloudflare" not in LifecyclePoller(service).due_providers()
    assert transport.calls == []


def test_valid_account_key_routes_personal_and_tests(tmp_path):
    service, transport = make_service(tmp_path, settings={
        "router.cloudflare_account_id": "acct-123"})
    stored = service.store_key("cloudflare", FAKE_KEY)
    assert stored["state"] == "saved"
    assert service.vault.has_key("cloudflare") is True
    assert "cloudflare" in \
        RouterServiceAdapter(service).keyed_providers()
    result = service.router.execute(
        RouteRequest(role=Role.EXECUTOR,
                     sensitivity=Sensitivity.PERSONAL,
                     pinned_provider="cloudflare"),
        [{"role": "user", "content": "summarise my inbox"}])
    assert result.ok is True
    assert result.provider == "cloudflare"
    assert len(transport.calls) == 1
    assert "/accounts/acct-123/" in transport.calls[0]["url"]
    assert "{account_id}" not in transport.calls[0]["url"]


def test_account_removed_after_green_drops_readiness(tmp_path):
    service, transport = make_service(tmp_path, settings={
        "router.cloudflare_account_id": "acct-123"})
    service.store_key("cloudflare", FAKE_KEY)
    assert service.test_key("cloudflare")["state"] == "green"
    calls_before = len(transport.calls)
    service.apply_settings({})
    status = service.vault.status("cloudflare")
    assert status.saved is True
    assert status.state == "not_ready"
    assert status.code == "missing_account_id"
    assert service.vault.has_key("cloudflare") is False
    # Fixing the setting live restores the prior green state
    # (the overlay masked it, it did not destroy it).
    service.apply_settings(
        {"router.cloudflare_account_id": "acct-123"})
    assert service.vault.status("cloudflare").state == "green"
    assert service.vault.has_key("cloudflare")
    assert len(transport.calls) == calls_before


def test_doctor_names_not_ready_not_press_test(tmp_path):
    from friday.hardening.doctor import _providers_check
    service, _transport = make_service(tmp_path)
    service.store_key("cloudflare", FAKE_KEY)
    rows = [{**row, "local_present": False}
            for row in service.providers_view()]
    check = _providers_check(rows)
    assert check["status"] == "warn"
    assert "missing" in check["detail"]
    assert "account id" in check["detail"]


def test_privacy_neighbours_unchanged(tmp_path):
    service, _transport = make_service(tmp_path, settings={
        "router.cloudflare_account_id": "acct-123",
        "router.allow_personal_providers": "nvidia,openrouter"})
    registry = service.registry
    # NVIDIA personal hard-block, OpenRouter public-only by
    # default class (toggle is the explicit user allowance),
    # secret never cloud, groq absent.
    assert not registry.privacy_allows(
        "nvidia", Sensitivity.PERSONAL)
    assert not registry.privacy_allows(
        "openrouter", Sensitivity.SECRET)
    assert "groq" not in registry.ids()
    decision = service.router.route(RouteRequest(
        role=Role.EXECUTOR, sensitivity=Sensitivity.PERSONAL,
        pinned_provider="nvidia"))
    assert decision.primary is None
