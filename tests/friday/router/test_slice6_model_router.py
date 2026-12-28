"""Slice 6 model router tests: best case, worst case, edge cases.

Fake transport only: no real keys, no network. Scenario coverage:
provider down/429/410/404/401/400/timeout/malformed JSON/empty,
quota exhausted everywhere, invalid key, breaker half-open,
concurrent routing, huge inputs, Devanagari/Hinglish, offline,
battery/thermal/fullscreen deferral, corrupt quota DB, model
dies mid-task fallback, canary worse -> no promote/rollback,
pin death forced migration, privacy gates, key never leaks.
"""

from __future__ import annotations

import json
import threading
import time

import pytest

from friday.profile import CredentialBroker, InMemoryBackend, Profile
from friday.router import BuddyBudgets, ChainEntry, Lifecycle, Presence, ProviderRegistry, QuotaLedger, Role, RouteRequest, RouterService, Sensitivity, TransportResponse, WindowsQoS, background_decision, classify_error, diff_catalogue, parse_deprecation_headers, redact, run_canary
from friday.router.lifecycle import GOLDEN_TASKS
from friday.router.quota import HealthStore, day_key, next_reset

FAKE_KEY = "fake-test-key-1234567890"


class FakeTransport:
    """Scripted transport. Records calls (headers included, so tests
    can prove the key reached only the provider header)."""

    def __init__(self, handler=None):
        self.calls = []
        self.handler = handler or self._default

    def _default(self, method, url, headers, payload, timeout):
        if method == "GET" and url.endswith("/models"):
            return TransportResponse(200, {}, {"data": [
                {"id": "z-ai/glm-5.3-flash"},
                {"id": "nvidia/nemotron-3.5-bolt-e4b"},
                {"id": "Meta-Llama-3.1-8B-Instruct"},
                {"id": "gemini-2.5-flash-lite"},
                {"id": "@cf/meta/llama-3.1-8b-instruct"},
                {"id": "local"}, {"id": "local-embed"},
            ]}, latency_s=0.01)
        if url.endswith("/embeddings"):
            return TransportResponse(200, {}, {
                "data": [{"embedding": [0.1, 0.2]}],
                "usage": {"prompt_tokens": 5}}, latency_s=0.01)
        if payload and payload.get("tools"):
            return TransportResponse(200, {}, {"choices": [{"message": {
                "content": "", "tool_calls": [{"function": {
                    "name": "ping", "arguments": '{"ok": true}'}}]}}],
                "usage": {"prompt_tokens": 10,
                          "completion_tokens": 5}}, latency_s=0.02)
        return TransportResponse(200, {}, {"choices": [{"message": {
            "content": "ok"}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 1}},
            latency_s=0.02)

    def __call__(self, method, url, headers, payload, timeout):
        self.calls.append({"method": method, "url": url,
                           "headers": dict(headers),
                           "payload": payload, "timeout": timeout})
        return self.handler(method, url, headers, payload, timeout)


def make_service(tmp_path, transport=None, settings=None,
                 profile=None):
    profile = profile or Profile(user_name="Test User")
    if settings:
        profile.settings.update(settings)
    broker = CredentialBroker(profile, InMemoryBackend())
    return RouterService(profile, broker, tmp_path,
                         transport=transport or FakeTransport())


def keyed_service(tmp_path, transport=None, settings=None):
    # Cloudflare is only keyed-ready with a valid account id
    # (audit-cloudflare22); fixtures keying it supply one.
    merged = {"router.cloudflare_account_id": "acct-test"}
    merged.update(settings or {})
    svc = make_service(tmp_path, transport, merged)
    for pid in ("nvidia", "gemini", "cloudflare",
                "openrouter", "sambanova"):
        svc.store_key(pid, FAKE_KEY)
    return svc


# --------------------------------------------------------------- registry
def test_registry_providers_and_privacy_defaults():
    reg = ProviderRegistry(settings={
        "router.cloudflare_account_id": "acct-test"})
    assert reg.ids() == ["nvidia", "gemini", "cloudflare",
                         "openrouter", "sambanova",
                         "local-llamacpp", "local-ollama"]
    # Personal defaults local/Cloudflare only.
    for pid in ("nvidia", "gemini", "openrouter",
                "sambanova"):
        assert not reg.privacy_allows(pid, Sensitivity.PERSONAL)
        assert reg.privacy_allows(pid, Sensitivity.PUBLIC)
    for pid in ("cloudflare", "local-llamacpp", "local-ollama"):
        assert reg.privacy_allows(pid, Sensitivity.PERSONAL)
    # Secret: local only, even Cloudflare excluded.
    assert reg.privacy_allows("local-ollama", Sensitivity.SECRET)
    assert not reg.privacy_allows("cloudflare", Sensitivity.SECRET)
    # NVIDIA role winners seeded.
    nvidia = reg.get("nvidia")
    assert nvidia.models_for(Role.PLANNER)
    assert nvidia.models_for(Role.VISION)
    # No NVIDIA embeddings role: embed-1b/8b DEGRADED and
    # embed-qa-4/arctic 404 live 2026-12-28 rerun.
    assert nvidia.models_for(Role.EMBEDDINGS) == []
    assert nvidia.trains_on_data


def test_personal_toggle_overrides_nvidia_gemini_only_when_set():
    # P0: NVIDIA personal is hard-blocked; toggle removed/ignored.
    reg = ProviderRegistry(settings={
        "router.allow_personal_nvidia": True,
        "router.allow_personal_providers": "nvidia"})
    assert not reg.privacy_allows("nvidia", Sensitivity.PERSONAL)
    assert not reg.privacy_allows("gemini", Sensitivity.PERSONAL)
    # Toggle never unlocks secret data.
    assert not reg.privacy_allows("nvidia", Sensitivity.SECRET)
    reg2 = ProviderRegistry(settings={
        "router.allow_personal_providers": "openrouter, sambanova"})
    assert reg2.privacy_allows("openrouter", Sensitivity.PERSONAL)


def test_custom_provider_defaults_public_and_cloudflare_url():
    reg = ProviderRegistry(settings={
        "router.cloudflare_account_id": "acct123",
        "router.custom_providers": [{
            "id": "myhost", "base_url": "https://example.invalid/v1",
            "models": [{"id": "m1", "roles": ["executor"]}]}]})
    assert reg.base_url("cloudflare").endswith(
        "/accounts/acct123/ai/v1")
    assert not reg.privacy_allows("myhost", Sensitivity.PERSONAL)
    with pytest.raises(ValueError):
        reg.add_custom({"id": "nvidia",
                        "base_url": "https://x.invalid/v1"})


# --------------------------------------------------------------- vault/probe
def test_paste_key_probe_green_and_key_never_leaks(tmp_path):
    transport = FakeTransport()
    svc = make_service(tmp_path, transport)
    status = svc.store_key("nvidia", FAKE_KEY)
    assert status["state"] == "saved" and FAKE_KEY not in json.dumps(status)
    result = svc.test_key("nvidia")
    assert result["state"] == "green", result
    assert result["tool_call_ok"] is True
    assert result["models_seen"] >= 2
    assert FAKE_KEY not in json.dumps(result)
    assert FAKE_KEY not in json.dumps(svc.providers_view())
    assert FAKE_KEY not in json.dumps(svc.lifecycle_view())
    # Key reached only the Authorization header of provider calls.
    assert any(c["headers"].get("Authorization")
               == f"Bearer {FAKE_KEY}" for c in transport.calls)
    # Broker audit has no values.
    assert FAKE_KEY not in json.dumps(
        [e.to_dict() for e in svc.vault.broker.audit])


@pytest.mark.parametrize("status,needle", [
    (401, "rejected"), (403, "rejected"), (429, "rate limited"),
    (0, "unreachable"), (500, "models list failed"),
])
def test_probe_red_states(tmp_path, status, needle):
    def handler(method, url, headers, payload, timeout):
        return TransportResponse(status, {}, {"error": {
            "message": "nope"}}, latency_s=0.01)
    svc = make_service(tmp_path, FakeTransport(handler))
    svc.store_key("sambanova", FAKE_KEY)
    result = svc.test_key("sambanova")
    assert result["state"] == "red" and needle in result["detail"]


def test_probe_listed_but_not_served_404_and_retired_410(tmp_path):
    for chat_status, needle in ((404, "not served"),
                                (410, "retired")):
        def handler(method, url, headers, payload, timeout,
                    chat_status=chat_status):
            if method == "GET":
                return TransportResponse(200, {}, {"data": [
                    {"id": "Meta-Llama-3.1-8B-Instruct"}]})
            return TransportResponse(chat_status, {}, {"error": {
                "message": "gone"}})
        svc = make_service(tmp_path, FakeTransport(handler))
        svc.store_key("sambanova", FAKE_KEY)
        result = svc.test_key("sambanova")
        assert result["state"] == "red" and needle in result["detail"]


def test_probe_no_key_local_and_format_warning(tmp_path):
    svc = make_service(tmp_path)
    assert svc.test_key("nvidia")["state"] == "no_key"
    assert svc.test_key("local-ollama")["state"] == "local"
    status = svc.store_key("nvidia", "wrong-prefix-key")
    assert "nvapi-" in status["format_warning"]
    with pytest.raises(ValueError):
        svc.store_key("local-ollama", FAKE_KEY)
    with pytest.raises(ValueError):
        svc.store_key("nvidia", "   ")
    assert svc.delete_key("nvidia")["deleted"] is True
    assert svc.vault.status("nvidia").state == "no_key"


def test_redact_key_shaped_text():
    assert FAKE_KEY not in redact(f"Bearer {FAKE_KEY}")
    assert "redacted" in redact("key nvapi-abcdefgh12345678 leaked")


# --------------------------------------------------------------- adapter quirks
def test_adapter_quirks_tool_choice_and_param_strip(tmp_path):
    calls = []

    def handler(method, url, headers, payload, timeout):
        calls.append(payload)
        if payload and "reasoning_effort" in payload:
            return TransportResponse(400, {}, {"error": {
                "message": "unsupported parameter: reasoning_effort"}})
        return TransportResponse(200, {}, {"choices": [{"message": {
            "content": "ok"}}]})

    svc = keyed_service(tmp_path, FakeTransport(handler))
    adapter = svc.vault.adapter("nvidia")
    result = adapter.chat(
        "z-ai/glm-5.3-flash", [{"role": "user", "content": "hi"}],
        role=Role.EXECUTOR,
        tools=[{"type": "function", "function": {"name": "ping"}}],
        tool_choice={"type": "function",
                     "function": {"name": "ping"}})
    assert result.ok and result.stripped_params == ["reasoning_effort"]
    assert calls[0]["tool_choice"] == "auto"   # unenforced -> auto
    assert "reasoning_effort" not in calls[1]
    assert "strip:reasoning_effort" in adapter.learned_quirks


def test_adapter_malformed_tool_json_and_empty(tmp_path):
    def handler(method, url, headers, payload, timeout):
        return TransportResponse(200, {}, {"choices": [{"message": {
            "content": "", "tool_calls": [{"function": {
                "name": "ping", "arguments": "{not json"}}]}}]})
    svc = keyed_service(tmp_path, FakeTransport(handler))
    result = svc.vault.adapter("sambanova").chat(
        "Meta-Llama-3.1-8B-Instruct", [{"role": "user", "content": "hi"}],
        tools=[{"type": "function", "function": {"name": "ping"}}])
    assert result.tool_json_valid is False

    def empty(method, url, headers, payload, timeout):
        return TransportResponse(200, {}, {"choices": []})
    svc2 = keyed_service(tmp_path, FakeTransport(empty))
    result2 = svc2.vault.adapter("sambanova").chat(
        "Meta-Llama-3.1-8B-Instruct", [{"role": "user", "content": "hi"}])
    assert not result2.ok and "empty" in result2.detail


def test_embeddings_input_type_quirk(tmp_path):
    transport = FakeTransport()
    svc = keyed_service(tmp_path, transport)
    result = svc.vault.adapter("nvidia").embeddings(
        "nvidia/nemotron-3.5-embed-1b", ["hello"],
        input_type="query")
    assert result.ok
    assert transport.calls[-1]["payload"]["input_type"] == "query"


# --------------------------------------------------------------- quota/breaker
def test_quota_reset_timezones_and_role_reserve(tmp_path):
    reg = ProviderRegistry()
    openrouter = reg.get("openrouter")
    # 2026-12-20 04:00 UTC is still 2026-12-19 in Los Angeles, so
    # the daily windows (and their resets) genuinely differ.
    from datetime import datetime, timezone
    ts = datetime(2026, 12, 20, 4, 0,
                  tzinfo=timezone.utc).timestamp()
    assert day_key("UTC", ts) == "2026-12-20"
    assert day_key("America/Los_Angeles", ts) == "2026-12-19"
    assert next_reset("America/Los_Angeles", ts) < \
        next_reset("UTC", ts)
    ledger = QuotaLedger(tmp_path)
    # OpenRouter rpd=50, reserve 35% -> classifier ceiling 32.
    for _ in range(32):
        ledger.record(openrouter, "m", Role.CLASSIFIER, ok=True,
                      now=ts)
    later = ts + 3600     # same UTC day, RPM window clear
    allowed, why = ledger.headroom(openrouter, Role.CLASSIFIER,
                                   now=later)
    assert not allowed and "reserved" in why
    allowed, _ = ledger.headroom(openrouter, Role.PLANNER, now=later)
    assert allowed     # planner may spend the reserve
    for _ in range(18):
        ledger.record(openrouter, "m", Role.PLANNER, ok=True, now=ts)
    allowed, why = ledger.headroom(openrouter, Role.PLANNER,
                                   now=later)
    assert not allowed and "daily quota" in why
    # RPM window: 20 in one minute hits the cap first.
    allowed, why = ledger.headroom(openrouter, Role.PLANNER, now=ts)
    assert not allowed and "rpm" in why


def test_failed_attempts_count_only_where_provider_counts(tmp_path):
    reg = ProviderRegistry()
    ledger = QuotaLedger(tmp_path)
    ledger.record(reg.get("openrouter"), "m", Role.EXECUTOR,
                  ok=False)
    ledger.record(reg.get("cloudflare"), "m", Role.EXECUTOR,
                  ok=False)
    assert ledger.used_today(reg.get("openrouter")) == 1
    assert ledger.used_today(reg.get("cloudflare")) == 0


def test_corrupt_quota_db_quarantined_not_fatal(tmp_path):
    (tmp_path / "router.db").write_bytes(b"this is not sqlite at all")
    ledger = QuotaLedger(tmp_path)
    reg = ProviderRegistry()
    ledger.record(reg.get("sambanova"), "m", Role.EXECUTOR, ok=True)
    assert ledger.used_today(reg.get("sambanova")) == 1
    assert list(tmp_path.glob("router.corrupt-*.db"))


def test_breaker_half_open_single_probe_and_recovery():
    health = HealthStore()
    t0 = 1_000_000.0
    for i in range(3):
        health.observe("sambanova", "m", ok=False, latency_s=1.0,
                       error_kind="server", now=t0 + i)
    breaker = health.breaker("sambanova", "m")
    assert breaker.state == "open"
    assert breaker.peek(t0 + 10)[0] is False
    # After cooldown: peek does not consume, allows() admits one.
    assert breaker.peek(t0 + 70)[0] is True
    assert breaker.peek(t0 + 70)[0] is True
    assert breaker.allows(t0 + 70)[0] is True
    assert breaker.allows(t0 + 70)[0] is False   # single probe
    health.observe("sambanova", "m", ok=True, latency_s=0.2, now=t0 + 71)
    assert breaker.state == "closed"
    assert breaker.allows(t0 + 72)[0] is True


def test_breaker_taxonomy_429_401_410_404():
    health = HealthStore()
    t0 = 2_000_000.0
    health.observe("a", "m", ok=False, latency_s=0.1,
                   error_kind="rate_limited", retry_after_s=120,
                   now=t0)
    assert health.breaker("a", "m").peek(t0 + 10) == \
        (False, "rate_limited")
    assert health.breaker("a", "m").peek(t0 + 121)[0] is True
    health.observe("b", "m", ok=False, latency_s=0.1,
                   error_kind="key_invalid", now=t0)
    assert health.breaker("b", "m").peek(t0 + 99999)[0] is False
    health.reset_provider("b")     # key replaced
    assert health.breaker("b", "m").peek(t0)[0] is True
    health.observe("c", "m", ok=False, latency_s=0.1,
                   error_kind="retired", now=t0)
    assert health.breaker("c", "m").peek(t0 + 99999) == \
        (False, "retired")
    health.observe("d", "m", ok=False, latency_s=0.1,
                   error_kind="not_served", now=t0)
    assert health.breaker("d", "m").peek(t0 + 10)[0] is False
    assert health.breaker("d", "m").peek(t0 + 3601)[0] is True


def test_latency_ewma_scoring_prefers_fast_healthy(tmp_path):
    svc = keyed_service(tmp_path)
    # Make local slow/failing, cloudflare fast: personal executor
    # should prefer cloudflare.
    for _ in range(5):
        svc.health.observe("local-ollama", "local", ok=False,
                           latency_s=7.0, error_kind="server")
        svc.health.observe("local-llamacpp", "local", ok=False,
                           latency_s=7.0, error_kind="server")
    decision = svc.router.route(RouteRequest(
        role=Role.EXECUTOR, sensitivity=Sensitivity.PERSONAL))
    assert decision.primary.provider == "cloudflare"


# --------------------------------------------------------------- routing
def test_fastpath_and_routine_bypass_no_model(tmp_path):
    transport = FakeTransport()
    svc = keyed_service(tmp_path, transport)
    for command in ("open gmail", "check my inbox", "open maps"):
        d = svc.router.route(RouteRequest(command=command))
        assert d.bypass, command
    result = svc.router.execute(
        RouteRequest(command="open gmail"),
        [{"role": "user", "content": "open gmail"}])
    assert result.ok and result.bypass
    assert transport.calls == []          # zero model calls
    # Unknown routine is NOT a false-success bypass (QA).
    d = svc.router.route(RouteRequest(routine="gmail_send_v3"))
    assert not d.bypass
    svc.router.known_routines.add("gmail_send_v3")
    d = svc.router.route(RouteRequest(routine="gmail_send_v3"))
    assert d.bypass and d.bypass_routine == "gmail_send_v3"


def test_privacy_routing_personal_secret_public(tmp_path):
    svc = keyed_service(tmp_path)
    # Detected local presence: an undetected seed placeholder
    # must not claim the secret route (audit-router21).
    svc.vault.set_local_present("local-llamacpp", True)
    svc.vault.set_local_present("local-ollama", True)
    personal = svc.router.route(RouteRequest(
        role=Role.PLANNER, sensitivity=Sensitivity.PERSONAL))
    assert personal.primary.provider in (
        "cloudflare", "local-llamacpp", "local-ollama")
    # Every public provider is rejected by name for privacy
    # (the old all(... or privacy) passed if they were simply
    # absent from the rejected list).
    assert {r["provider"] for r in personal.rejected} == {
        "nvidia", "gemini", "openrouter", "sambanova"}
    assert all("privacy" in r["reason"]
               for r in personal.rejected)
    secret = svc.router.route(RouteRequest(
        role=Role.EXECUTOR, sensitivity=Sensitivity.SECRET))
    assert secret.primary.provider.startswith("local-")
    public = svc.router.route(RouteRequest(
        role=Role.PLANNER, sensitivity=Sensitivity.PUBLIC))
    assert public.primary is not None
    # Vision personal: local or Cloudflare Gemma vision, never NV.
    vision = svc.router.route(RouteRequest(
        role=Role.VISION, sensitivity=Sensitivity.PERSONAL,
        modalities=("text", "image")))
    assert vision.primary.provider in (
        "cloudflare", "local-llamacpp", "local-ollama")
    # Embeddings personal: local/cloudflare, never NVIDIA.
    emb = svc.router.route(RouteRequest(
        role=Role.EMBEDDINGS, sensitivity=Sensitivity.PERSONAL))
    assert emb.primary.provider in (
        "cloudflare", "local-llamacpp", "local-ollama")


def test_capability_context_tools_modality_filters(tmp_path):
    svc = keyed_service(tmp_path)
    huge = svc.router.route(RouteRequest(
        role=Role.CLASSIFIER, sensitivity=Sensitivity.PUBLIC,
        est_context_tokens=10_000_000))
    assert huge.primary is None
    assert any("context" in r["reason"] for r in huge.rejected)
    tools = svc.router.route(RouteRequest(
        role=Role.EMBEDDINGS, sensitivity=Sensitivity.PUBLIC,
        needs_tools=True))
    assert tools.primary is None
    assert "no eligible model" in tools.explain


def test_no_keys_personal_still_local_public_honest(tmp_path):
    svc = make_service(tmp_path)      # no keys at all
    # Local server detected by the presence probe; without
    # detection the placeholder must not claim the route.
    svc.vault.set_local_present("local-llamacpp", True)
    svc.vault.set_local_present("local-ollama", True)
    personal = svc.router.route(RouteRequest(
        role=Role.EXECUTOR, sensitivity=Sensitivity.PERSONAL))
    assert personal.primary.provider.startswith("local-")
    assert any("missing_account_id" in r["reason"]
               for r in personal.rejected)


def test_quota_exhausted_everywhere_honest_failure(tmp_path):
    svc = keyed_service(tmp_path)
    now = time.time()
    for spec in svc.registry.all():
        if spec.quota.rpd:
            for _ in range(spec.quota.rpd):
                svc.ledger.record(spec, "m", Role.PLANNER, ok=True,
                                  now=now)
        for model in spec.models:
            if model.rpd:
                for _ in range(model.rpd):
                    svc.ledger.record(spec, model.id, Role.PLANNER,
                                      ok=True, now=now)
        if spec.quota.neurons_per_day:
            for _ in range(200):
                svc.ledger.record(
                    spec, spec.models[0].id, Role.PLANNER, ok=True,
                    tokens_in=100000, tokens_out=100000, now=now)
        if spec.id == "nvidia":
            # No daily cap: exhaust RPM window instead.
            for _ in range(spec.quota.rpm):
                svc.ledger.record(spec, "m", Role.PLANNER, ok=True,
                                  now=now)
        # Local has no rpd: break it too.
        svc.health.observe(spec.id, "local", ok=False, latency_s=1,
                           error_kind="retired", now=now)
        svc.health.observe(spec.id, "local-embed", ok=False,
                           latency_s=1, error_kind="retired", now=now)
    decision = svc.router.route(RouteRequest(
        role=Role.PLANNER, sensitivity=Sensitivity.PUBLIC), now=now)
    assert decision.primary is None
    result = svc.router.execute(
        RouteRequest(role=Role.PLANNER,
                     sensitivity=Sensitivity.PUBLIC),
        [{"role": "user", "content": "plan"}], now=now)
    assert not result.ok and "no eligible" in result.detail


def test_execute_success_records_quota_and_health(tmp_path):
    svc = keyed_service(tmp_path)
    result = svc.router.execute(
        RouteRequest(role=Role.CLASSIFIER,
                     sensitivity=Sensitivity.PUBLIC),
        [{"role": "user", "content": "classify: hello"}])
    assert result.ok and result.text == "ok"
    spec = svc.registry.get(result.provider)
    assert svc.ledger.used_today(spec) >= 1
    assert svc.health.health(result.provider,
                             result.model).samples >= 1


def test_model_dies_mid_task_single_fallback(tmp_path):
    state = {"calls": 0}

    def handler(method, url, headers, payload, timeout):
        state["calls"] += 1
        if state["calls"] == 1:
            return TransportResponse(410, {}, {"error": {
                "message": "model has reached its end of life"}})
        return TransportResponse(200, {}, {"choices": [{"message": {
            "content": "recovered"}}]})

    svc = keyed_service(tmp_path, FakeTransport(handler))
    result = svc.router.execute(
        RouteRequest(role=Role.PLANNER,
                     sensitivity=Sensitivity.PUBLIC),
        [{"role": "user", "content": "plan it"}])
    assert result.ok and result.used_fallback
    assert result.text == "recovered"
    assert state["calls"] == 2           # exactly one fallback
    # Dead model blacklisted + lifecycle notified.
    assert any("retired" in n.text
               for n in svc.lifecycle.notifications)


@pytest.mark.parametrize("status,kind", [
    (429, "rate_limited"), (404, "not_served"),
    (401, "key_invalid"), (500, "server"), (0, "timeout"),
])
def test_execute_failure_taxonomy_then_fallback(tmp_path, status,
                                                 kind):
    state = {"calls": 0}

    def handler(method, url, headers, payload, timeout):
        state["calls"] += 1
        if state["calls"] == 1:
            headers_out = {"Retry-After": "30"} if status == 429 \
                else {}
            return TransportResponse(status, headers_out,
                                     {"error": {"message": "x"}})
        return TransportResponse(200, {}, {"choices": [{"message": {
            "content": "ok2"}}]})

    svc = keyed_service(tmp_path, FakeTransport(handler))
    result = svc.router.execute(
        RouteRequest(role=Role.EXECUTOR,
                     sensitivity=Sensitivity.PUBLIC),
        [{"role": "user", "content": "do it"}])
    assert result.ok and result.used_fallback, (status, result.detail)
    assert classify_error(status).kind == kind


def test_both_fail_honest_no_retry_loop(tmp_path):
    state = {"calls": 0}

    def handler(method, url, headers, payload, timeout):
        state["calls"] += 1
        return TransportResponse(500, {}, {"error": {"message": "x"}})

    svc = keyed_service(tmp_path, FakeTransport(handler))
    result = svc.router.execute(
        RouteRequest(role=Role.EXECUTOR,
                     sensitivity=Sensitivity.PUBLIC),
        [{"role": "user", "content": "do it"}])
    assert not result.ok
    assert state["calls"] == 2     # primary + one fallback, stop


def test_offline_all_transport_zero(tmp_path):
    def handler(method, url, headers, payload, timeout):
        return TransportResponse(0, {}, None,
                                 text="transport error: URLError")
    svc = keyed_service(tmp_path, FakeTransport(handler))
    result = svc.router.execute(
        RouteRequest(role=Role.EXECUTOR,
                     sensitivity=Sensitivity.PUBLIC),
        [{"role": "user", "content": "hi"}])
    assert not result.ok and "failed" in result.detail


def test_transport_exception_never_crashes_routing(tmp_path):
    def handler(method, url, headers, payload, timeout):
        raise RuntimeError("boom with " + FAKE_KEY)
    svc = keyed_service(tmp_path, FakeTransport(handler))
    result = svc.router.execute(
        RouteRequest(role=Role.EXECUTOR,
                     sensitivity=Sensitivity.PUBLIC),
        [{"role": "user", "content": "hi"}])
    assert not result.ok
    assert FAKE_KEY not in result.detail


def test_huge_and_devanagari_hinglish_prompts(tmp_path):
    transport = FakeTransport()
    svc = keyed_service(tmp_path, transport)
    huge = "x" * 500_000
    result = svc.router.execute(
        RouteRequest(role=Role.EXECUTOR,
                     sensitivity=Sensitivity.PUBLIC,
                     est_context_tokens=200_000),
        [{"role": "user", "content": huge}])
    assert result.ok     # routed to a big-context model
    for text in ("मेरा इनबॉक्स चेक करो",
                 "mera inbox check karo, kal meeting hai",
                 "कृपया यह ईमेल भेजो"):
        result = svc.router.execute(
            RouteRequest(role=Role.CLASSIFIER,
                         sensitivity=Sensitivity.PERSONAL),
            [{"role": "user", "content": text}])
        assert result.ok, text
        assert result.provider in ("cloudflare", "local-llamacpp",
                                   "local-ollama")


def test_concurrent_routing_and_execute(tmp_path):
    svc = keyed_service(tmp_path)
    errors = []

    def work(n):
        try:
            for _ in range(20):
                d = svc.router.route(RouteRequest(
                    role=Role.CLASSIFIER,
                    sensitivity=Sensitivity.PUBLIC))
                assert d.primary is not None
            r = svc.router.execute(
                RouteRequest(role=Role.CLASSIFIER,
                             sensitivity=Sensitivity.PUBLIC),
                [{"role": "user", "content": f"hi {n}"}])
            assert r.ok
        except Exception as exc:  # collected, asserted below
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(i,))
               for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not errors


def test_routing_decision_under_5ms(tmp_path):
    svc = keyed_service(tmp_path)
    request = RouteRequest(role=Role.PLANNER,
                           sensitivity=Sensitivity.PUBLIC)
    svc.router.route(request)     # warm
    # Least-contended batch at the same 5ms budget: under
    # full-suite shard load a single wall-clock batch
    # measures the scheduler, not the decision.
    avgs = []
    for _batch in range(5):
        started = time.perf_counter()
        for _ in range(200):
            svc.router.route(request)
        avgs.append(
            (time.perf_counter() - started) * 1000 / 200)
    avg_ms = min(avgs)
    assert avg_ms < 5.0, f"avg decision {avg_ms:.2f}ms"


def test_role_deadlines_in_decision(tmp_path):
    svc = keyed_service(tmp_path)
    assert svc.router.route(RouteRequest(
        role=Role.CLASSIFIER)).deadline_s == 5.0
    assert svc.router.route(RouteRequest(
        role=Role.PLANNER)).deadline_s == 60.0
    assert svc.router.route(RouteRequest(
        role=Role.CODER)).deadline_s == 180.0


# --------------------------------------------------------------- lifecycle
def test_error_taxonomy_and_headers():
    assert classify_error(410).action == \
        "blacklist_and_forced_migration"
    assert classify_error(404).kind == "not_served"
    assert classify_error(400).kind == "quirk"
    assert classify_error(401).kind == "key_invalid"
    assert classify_error(503).kind == "server"
    assert classify_error(200, empty=True).kind == "empty"
    assert classify_error(200, tool_valid=False).kind == "malformed"
    parsed = parse_deprecation_headers({
        "Deprecation": "@1798761600",
        "Sunset": "Fri, 01 Jan 2027 00:00:00 GMT",
        "Link": '<https://example.invalid/new>; '
                'rel="successor-version"',
        "Retry-After": "45"})
    assert parsed["deprecated_at"] == 1798761600
    assert parsed["sunset_at"] is not None
    assert parsed["successor"].endswith("/new")
    assert parsed["retry_after_s"] == 45
    err = classify_error(429, {"Retry-After": "45"})
    assert err.retry_after_s == 45


def test_catalogue_diff_add_remove_free_lost():
    diff = diff_catalogue(
        "nvidia", ["a", "b", "c"], ["b", "c", "d"],
        free_previous=["a", "b", "c"], free_current=["c", "d"])
    assert diff.added == ["d"] and diff.removed == ["a"]
    assert diff.free_mark_lost == ["b"] and diff.changed


def _good_runner(task):
    text = " ".join(task.expect_contains) + " def add return 1 2 3"
    return text, task.expect_tool or "ping", True, 0.1


def _bad_runner(task):
    return "wrong", "", False, 0.1


def test_canary_golden_tasks_including_hinglish():
    for role in Role:
        result = run_canary("p", "m", role, _good_runner)
        assert result.ok, (role, result)
    bad = run_canary("p", "m", Role.CLASSIFIER, _bad_runner)
    assert not bad.ok and bad.passed == 0
    assert any(t.name == "intent_hinglish" for t in GOLDEN_TASKS)


def test_canary_worse_not_promoted_and_rollback():
    life = Lifecycle()
    life.set_chain(Role.EXECUTOR, [
        ChainEntry("sambanova", "old", "active", quality=0.8),
        ChainEntry("sambanova", "new", "canary")])
    result = life.canary_candidate(Role.EXECUTOR, "sambanova", "new",
                                   _bad_runner, active_score=1.0)
    assert not result.ok
    entry = next(e for e in life.chains[Role.EXECUTOR]
                 if e.model == "new")
    assert entry.state == "canary"          # held, not shadow
    assert life.active(Role.EXECUTOR).model == "old"
    # Good canary -> shadow -> promote -> rollback.
    life.canary_candidate(Role.EXECUTOR, "sambanova", "new",
                          _good_runner, active_score=1.0)
    assert entry.state == "shadow"
    assert not life.promote(Role.EXECUTOR, "sambanova", "new")  # no shadow data
    for _ in range(5):
        life.record_shadow(Role.EXECUTOR, "sambanova", "new", True)
    assert life.promote(Role.EXECUTOR, "sambanova", "new")
    assert life.active(Role.EXECUTOR).model == "new"
    assert life.rollback_role(Role.EXECUTOR)
    assert life.active(Role.EXECUTOR).model == "old"


def test_shadow_disagreement_blocks_promotion():
    life = Lifecycle()
    life.set_chain(Role.PLANNER, [
        ChainEntry("a", "old", "active"),
        ChainEntry("a", "new", "shadow")])
    for agreed in (True, False, False, False, True):
        life.record_shadow(Role.PLANNER, "a", "new", agreed)
    assert not life.promote(Role.PLANNER, "a", "new")
    assert life.active(Role.PLANNER).model == "old"


def test_pin_respected_until_death_then_forced_migration():
    life = Lifecycle()
    life.set_chain(Role.EXECUTOR, [
        ChainEntry("nvidia", "pinned-model", "active", pinned=True),
        ChainEntry("nvidia", "successor", "shadow")])
    for _ in range(5):
        life.record_shadow(Role.EXECUTOR, "nvidia", "successor", True)
    assert not life.promote(Role.EXECUTOR, "nvidia", "successor")
    assert life.active(Role.EXECUTOR).model == "pinned-model"
    promoted = life.on_retired("nvidia", "pinned-model")
    assert promoted is not None and promoted.model == "successor"
    assert life.active(Role.EXECUTOR).model == "successor"
    assert any("pin died" in n.text for n in life.notifications)


def test_embeddings_never_silent_swap():
    life = Lifecycle()
    life.set_chain(Role.EMBEDDINGS, [
        ChainEntry("local-ollama", "old-embed", "active")])
    life.canary_candidate(Role.EMBEDDINGS, "cloudflare", "bge",
                          _good_runner, active_score=1.0)
    entry = next(e for e in life.chains[Role.EMBEDDINGS]
                 if e.model == "bge")
    assert entry.state == "canary"     # held without index plan
    life.canary_candidate(Role.EMBEDDINGS, "cloudflare", "bge",
                          _good_runner, active_score=1.0,
                          index_plan=True)
    assert entry.state == "shadow"


def test_sunset_and_catalogue_watch_notifications():
    life = Lifecycle()
    life.set_chain(Role.PLANNER, [
        ChainEntry("gemini", "old", "active")])
    life.on_sunset("gemini", "old", time.time() + 86400,
                   successor="new")
    assert life.chains[Role.PLANNER][0].state == "watch"
    assert any("sunsets" in n.text for n in life.notifications)
    life2 = Lifecycle()
    life2.set_chain(Role.PLANNER, [
        ChainEntry("nvidia", "gone", "active")])
    actions = life2.on_catalogue(diff_catalogue(
        "nvidia", ["gone"], []))
    assert actions and life2.chains[Role.PLANNER][0].state == "watch"


def test_poll_catalogue_diff_via_service(tmp_path):
    svc = keyed_service(tmp_path)
    first = svc.poll_catalogue("nvidia")
    assert first["ok"] and first["models"] >= 2
    second = svc.poll_catalogue("nvidia")
    assert second["diff"]["added"] == []


# --------------------------------------------------------------- buddy
def test_buddy_budgets_and_deferral_matrix():
    budgets = BuddyBudgets()
    assert budgets.check_idle(1.0, 200)
    assert not budgets.check_idle(50.0, 200)
    assert not budgets.check_idle(1.0, 900)
    assert background_decision(Presence()).defer is False
    cases = [
        Presence(on_battery=True, battery_percent=20,
                 plugged_in=False),
        Presence(thermal_throttling=True),
        Presence(fullscreen_app=True),
        Presence(meeting_or_mic=True),
        Presence(user_cpu_percent=95.0),
    ]
    for presence in cases:
        decision = background_decision(presence, budgets)
        assert decision.defer and decision.reasons, presence
    # Battery fine / plugged: no defer.
    assert not background_decision(Presence(
        on_battery=True, battery_percent=80)).defer


def test_windows_qos_guarded_and_fake_backend():
    qos = WindowsQoS()
    ok, detail = qos.set_background_ecoqos()
    import sys
    if sys.platform != "win32":
        assert ok is False and "not Windows" in detail
    seen = []
    fake = WindowsQoS(backend=lambda name, *a: (
        seen.append((name, a)) or (True, "ok")))
    assert fake.set_background_ecoqos()[0]
    assert fake.job_cpu_rate_cap(25)[0]
    assert fake.job_cpu_rate_cap(999)[0]     # clamped, no crash
    assert fake.below_normal_priority()[0]
    assert seen[0][0] == "thread_ecoqos"


# --------------------------------------------------------------- panel API
def test_panel_router_endpoints_no_key_leak(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from friday.api.app import create_friday_api
    from friday.api.routes.panel import PanelState
    from friday.profile import ProfileStore
    monkeypatch.setenv("FRIDAY_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    profile = Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()),
        router_transport=FakeTransport())
    # Local presence probe found a server; undetected seed
    # placeholders must not claim the personal route.
    panel.router_service.vault.set_local_present(
        "local-llamacpp", True)
    panel.router_service.vault.set_local_present(
        "local-ollama", True)
    with TestClient(create_friday_api(api_key="", panel=panel)) as c:
        providers = c.get("/api/panel/router/providers")
        assert providers.status_code == 200
        ids = [p["id"] for p in providers.json()["providers"]]
        assert "nvidia" in ids and "local-ollama" in ids
        stored = c.post("/api/panel/router/providers/nvidia/key",
                        json={"api_key": FAKE_KEY})
        assert stored.status_code == 200
        assert FAKE_KEY not in stored.text
        tested = c.post("/api/panel/router/providers/nvidia/test")
        assert tested.json()["key"]["state"] == "green"
        assert FAKE_KEY not in tested.text
        models = c.get("/api/panel/router/models")
        assert models.status_code == 200 and models.json()["models"]
        explain = c.post("/api/panel/router/explain", json={
            "role": "planner", "sensitivity": "personal"})
        assert explain.status_code == 200
        decision = explain.json()["decision"]
        assert decision["primary"]["provider"] in (
            "cloudflare", "local-llamacpp", "local-ollama")
        bypass = c.post("/api/panel/router/explain", json={
            "command": "open gmail"})
        assert bypass.json()["decision"]["bypass"] is True
        life = c.get("/api/panel/router/lifecycle")
        assert life.status_code == 200
        assert "chains" in life.json()["lifecycle"]
        assert "budgets" in life.json()["buddy"]
        assert FAKE_KEY not in life.text
        deleted = c.delete("/api/panel/router/providers/nvidia/key")
        assert deleted.json()["deleted"] is True
        assert c.post("/api/panel/router/providers/nope/test") \
            .status_code == 404
        assert c.post("/api/panel/router/explain",
                      json={"role": "bogus"}).status_code == 422


def test_real_nvidia_findings_2026_12_20():
    # DEGRADED 400 is breaker+fallback, not param quirk.
    err = classify_error(400, detail="DEGRADED function cannot be invoked")
    assert err.kind == "degraded"
    assert err.action == "breaker_and_fallback"
    # Verified live role winners are seeded first for NVIDIA.
    from friday.router.providers import SEED_PROVIDERS
    nv = next(p for p in SEED_PROVIDERS if p.id == "nvidia")
    assert nv.models[0].id == "nvidia/nemotron-3.5-lightning-30b-a3b"
    assert "chat_template_thinking_off" in nv.quirks
    # Adapter sends enable_thinking=false for low reasoning.
    from friday.router.adapter import OpenAIAdapter
    adapter = OpenAIAdapter(nv, nv.base_url, FakeTransport())
    payload = adapter.build_chat_payload(
        nv.models[0].id, [{"role": "user", "content": "hi"}],
        role=Role.CLASSIFIER)
    assert payload["chat_template_kwargs"] == {"enable_thinking": False}
