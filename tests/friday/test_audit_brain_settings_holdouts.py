"""Audit P1 holdouts: brain.* provider/model settings wired to
the router honestly.

Unseen shapes: only NVIDIA/OpenRouter keys present (defaults
local/gemini unconfigured), explicit pins honoured exactly or
typed-error, privacy deny and the :free guard preserved, no
Groq, no silent substitution.
"""

from __future__ import annotations

import pytest

from friday.brain import (
    BrainSlotError, GoalPlanner, PrivacyClass, PrivacyRouter,
    QuotaLedger,
)
from friday.profile import CredentialBroker, InMemoryBackend, Profile
from friday.router import RouterService, TransportResponse
from friday.router.providers import Role, Sensitivity
from friday.router.routing import RouteRequest
from friday.wiring import RouterServiceAdapter

FAKE_KEY = "fake-test-key-1234567890"
PLAN_JSON = ('{"rationale": "tour plan", "steps": ['
             '{"action": "open", "target": "https://example.org",'
             ' "expect": "Example"}]}')


class FakeTransport:
    def __init__(self, content="ok"):
        self.calls = []
        self.content = content

    def __call__(self, method, url, headers, payload, timeout):
        self.calls.append({"method": method, "url": url,
                           "payload": payload})
        return TransportResponse(200, {}, {"choices": [
            {"message": {"content": self.content}}],
            "usage": {"prompt_tokens": 10,
                      "completion_tokens": 5}}, latency_s=0.01)


def make(tmp_path, keyed=("nvidia", "openrouter"), settings=None,
         content="ok"):
    merged = {"router.cloudflare_account_id": "acct-test"}
    merged.update(settings or {})
    profile = Profile(user_name="Test User", settings=merged)
    broker = CredentialBroker(profile, InMemoryBackend())
    transport = FakeTransport(content)
    service = RouterService(profile, broker, tmp_path,
                            transport=transport)
    for pid in keyed:
        service.store_key(pid, FAKE_KEY)
    # No local model server detected on this machine.
    service.vault.local_present = {
        "local-llamacpp": False, "local-ollama": False}
    adapter = RouterServiceAdapter(service)
    ledger = QuotaLedger(tmp_path / "brain")
    privacy = PrivacyRouter(adapter, profile, ledger)
    return privacy, adapter, service, transport, ledger, profile


def test_default_public_routes_to_available_free(tmp_path):
    # Defaults are local/gemini; neither is configured/keyed,
    # only NVIDIA/OpenRouter free keys exist.
    privacy, *_rest, transport, ledger, _p = make(tmp_path)
    resp = privacy.complete_sync(
        "research community library funding models",
        privacy=PrivacyClass.PUBLIC)
    assert resp.text == "ok"
    # Deterministic with this fixture: NVIDIA free route wins;
    # a provider-in-tuple + conditional payload check let a
    # silent substitution to any listed provider pass.
    assert resp.provider == "nvidia"
    assert resp.model_used == \
        "nvidia/nemotron-3.5-lightning-30b-a3b"
    assert len(transport.calls) == 1
    assert ledger.used_today("auto-public") == 1


def test_default_personal_privacy_deny_preserved(tmp_path):
    # Same keys, personal data: NVIDIA hard-blocked and
    # OpenRouter not personal-allowed, so no eligible route and
    # nothing is sent anywhere.
    privacy, *_rest, transport, _ledger, _p = make(tmp_path)
    with pytest.raises(BrainSlotError) as err:
        privacy.complete_sync("summarise my inbox",
                              privacy=PrivacyClass.PERSONAL)
    assert err.value.kind == "no_eligible_provider"
    assert transport.calls == []


def test_default_personal_routes_to_personal_eligible(tmp_path):
    privacy, *_rest, transport, _ledger, _p = make(
        tmp_path, keyed=("cloudflare",))
    resp = privacy.complete_sync(
        "summarise my inbox", privacy=PrivacyClass.PERSONAL)
    assert resp.provider == "cloudflare"
    assert resp.model_used == "@cf/google/gemma-4-26b-a4b-it"
    assert len(transport.calls) == 1


def test_explicit_provider_and_model_honoured_exactly(tmp_path):
    privacy, *_rest, transport, _ledger, _p = make(
        tmp_path, settings={
            "brain.public_provider": "openrouter",
            "brain.public_model": "google/gemma-4-31b-it:free"})
    resp = privacy.complete_sync(
        "research tide tables", privacy=PrivacyClass.PUBLIC)
    assert resp.provider == "openrouter"
    assert resp.model_used == "google/gemma-4-31b-it:free"
    payload = transport.calls[-1]["payload"]
    assert payload["model"] == "google/gemma-4-31b-it:free"
    assert payload["provider"] == {"data_collection": "deny"}


def test_explicit_unkeyed_provider_typed_error_no_substitution(
        tmp_path):
    privacy, *_rest, transport, _ledger, _p = make(
        tmp_path, settings={"brain.public_provider": "gemini"})
    with pytest.raises(BrainSlotError) as err:
        privacy.complete_sync("research tide tables",
                              privacy=PrivacyClass.PUBLIC)
    assert err.value.kind == "provider_not_configured"
    assert err.value.provider == "gemini"
    assert "not configured" in str(err.value)
    assert transport.calls == []


def test_explicit_personal_nvidia_pin_privacy_refused(tmp_path):
    privacy, *_rest, transport, _ledger, _p = make(
        tmp_path, settings={"brain.personal_provider": "nvidia"})
    with pytest.raises(BrainSlotError) as err:
        privacy.complete_sync("summarise my inbox",
                              privacy=PrivacyClass.PERSONAL)
    assert err.value.kind == "pinned_route_failed"
    assert transport.calls == []


def test_non_free_openrouter_model_pin_refused(tmp_path):
    privacy, *_rest, transport, _ledger, _p = make(
        tmp_path, settings={
            "brain.public_provider": "openrouter",
            "brain.public_model": "openai/gpt-5"})
    with pytest.raises(BrainSlotError) as err:
        privacy.complete_sync("research tide tables",
                              privacy=PrivacyClass.PUBLIC)
    assert err.value.kind == "pinned_route_failed"
    assert ":free" in str(err.value)
    assert transport.calls == []


def test_groq_pin_refused_typed(tmp_path):
    privacy, *_rest, transport, _ledger, _p = make(
        tmp_path, settings={"brain.public_provider": "groq"})
    with pytest.raises(BrainSlotError) as err:
        privacy.complete_sync("research tide tables",
                              privacy=PrivacyClass.PUBLIC)
    assert err.value.kind == "provider_refused"
    assert transport.calls == []


def test_unknown_model_pin_typed_no_substitution(tmp_path):
    privacy, *_rest, transport, _ledger, _p = make(
        tmp_path, settings={
            "brain.public_provider": "nvidia",
            "brain.public_model": "nvidia/no-such-model-xyz"})
    with pytest.raises(BrainSlotError) as err:
        privacy.complete_sync("research tide tables",
                              privacy=PrivacyClass.PUBLIC)
    assert err.value.kind == "pinned_route_failed"
    assert "catalogue" in str(err.value)
    assert transport.calls == []


def test_planner_uses_default_auto_route(tmp_path):
    privacy, *_rest, transport, _ledger, _p = make(
        tmp_path, content=PLAN_JSON)
    planner = GoalPlanner(privacy_router=privacy)
    plan = planner.plan_sync(
        "research how to structure a multi-city robotics "
        "workshop tour for schools")
    assert plan.source == "model"
    assert [s.action for s in plan.steps] == ["open"]
    assert len(transport.calls) == 1


@pytest.mark.parametrize("bad", ["lots", True, 0, -5, 100001,
                                 1.5, None])
def test_corrupt_daily_quota_falls_back_to_default(tmp_path, bad):
    """A corrupt saved quota neither crashes the planner nor
    disables/expands the cap: registry default applies."""
    from friday.brain import slots_from_profile
    profile = Profile(user_name="Test User", settings={
        "brain.personal_daily_quota": bad,
        "brain.public_daily_quota": bad})
    slots = slots_from_profile(profile)
    assert slots[PrivacyClass.PERSONAL].daily_quota == 200
    assert slots[PrivacyClass.PUBLIC].daily_quota == 500


def test_route_pin_fallback_stays_on_provider(tmp_path):
    _privacy, _adapter, service, _t, _l, _p = make(tmp_path)
    decision = service.router.route(RouteRequest(
        role=Role.PLANNER, sensitivity=Sensitivity.PUBLIC,
        pinned_provider="nvidia"))
    assert decision.primary.provider == "nvidia"
    assert decision.primary.model == \
        "nvidia/nemotron-3.5-lightning-30b-a3b"
    assert decision.fallback is not None
    assert decision.fallback.provider == "nvidia"
    assert decision.fallback.model == "qwen/qwen4-35b-a3b"
    decision = service.router.route(RouteRequest(
        role=Role.PLANNER, sensitivity=Sensitivity.PUBLIC,
        pinned_provider="nvidia",
        pinned_model="qwen/qwen4-35b-a3b"))
    assert decision.primary.provider == "nvidia"
    assert decision.primary.model == "qwen/qwen4-35b-a3b"
    assert decision.fallback is None
