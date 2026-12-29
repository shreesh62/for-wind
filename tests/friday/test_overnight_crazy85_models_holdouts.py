"""crazy85 models/quota round2 holdouts. Fakes only, zero quota.

Building on models27 (proxy identity, split secrets, basic 429
cooldown, stream abandonment): this round probes unoffered-tool
injection, structured-output breakage, secret-as-dict-key,
actual-prompt context fit, cancel leaks, usage accounting
dialects/gaps, strip-retry double counting, nested pricing
free-loss, refusal/truncation breaker honesty, 429 hard stop
with deterministic degrade, free-id homoglyphs, and 403
entitlement vs key-invalid.
"""
from __future__ import annotations

import json

import pytest

from friday.router.adapter import OpenAIAdapter, TransportResponse
from friday.router.providers import (
    ProviderRegistry, QuotaSpec, Role, Sensitivity)
from friday.router.quota import HealthStore, QuotaLedger
from friday.router.routing import ModelRouter, RouteRequest
from friday.router.vault import _row_free_status

FAKE_SECRET = "sk-" + "or-v1-" + "b" * 24


def _reg():
    return ProviderRegistry(providers=[], settings={})


def _custom(reg, pid, host, model="vendor/alpha-1", quality=0.9,
            context=32768, **extra):
    cfg = {"id": pid, "base_url": f"https://{host}/v1",
           "models": [{"id": model,
                       "roles": ["executor", "answer", "planner"],
                       "quality": quality, "context": context}]}
    cfg.update(extra)
    return reg.add_custom(cfg)


class FakeVault:
    def __init__(self, registry, transport, stream_transport=None):
        self.registry = registry
        self.transport = transport
        self.stream_transport = stream_transport
        self.local_present = {}

    def has_key(self, provider_id):
        return True

    def adapter(self, provider_id):
        spec = self.registry.get(provider_id)
        return OpenAIAdapter(
            spec, self.registry.base_url(provider_id),
            self.transport,
            headers_fn=lambda: {"Authorization": "Bearer fake"},
            stream_transport=self.stream_transport)


def _ok(text="fallback answer", usage=None):
    body = {"choices": [{"message": {"content": text},
                         "finish_reason": "stop"}]}
    if usage is not None:
        body["usage"] = usage
    return body


def _tool_body(name, args='{"ok": true}'):
    return {"choices": [{"message": {
        "content": "",
        "tool_calls": [{"id": "c1", "function": {
            "name": name, "arguments": args}}]},
        "finish_reason": "tool_calls"}],
        "usage": {"prompt_tokens": 3, "completion_tokens": 2}}


def _router(tmp_path, transport, stream_transport=None,
            primary_context=32768, fallback_context=32768):
    reg = _reg()
    _custom(reg, "primary", "primary.example.invalid",
            quality=0.95, context=primary_context)
    _custom(reg, "fallback", "fallback.example.invalid",
            model="vendor/beta-1", quality=0.5,
            context=fallback_context)
    return ModelRouter(reg, FakeVault(reg, transport,
                                      stream_transport),
                       QuotaLedger(tmp_path), HealthStore())


def _exec(router, text="hello there", **kw):
    return router.execute(
        RouteRequest(role=kw.pop("role", Role.ANSWER),
                     sensitivity=Sensitivity.PUBLIC, **kw),
        [{"role": "user", "content": text}])


PING = [{"type": "function", "function": {"name": "ping"}}]


# ------------------------------------------- tool-call injection

def test_unoffered_tool_name_falls_back(tmp_path):
    def transport(method, url, headers, payload, timeout):
        if "primary.example" in url:
            return TransportResponse(200, {}, _tool_body("delete_all"))
        return TransportResponse(200, {}, _tool_body("ping"))

    result = _router(tmp_path, transport).execute(
        RouteRequest(role=Role.EXECUTOR,
                     sensitivity=Sensitivity.PUBLIC,
                     needs_tools=True),
        [{"role": "user", "content": "ping it"}],
        tools=PING, tool_choice="required")
    assert result.ok and result.used_fallback
    assert [c["name"] for c in result.tool_calls] == ["ping"]


def test_named_tool_choice_other_tool_falls_back(tmp_path):
    def transport(method, url, headers, payload, timeout):
        if "primary.example" in url:
            return TransportResponse(200, {}, _tool_body("pong"))
        return TransportResponse(200, {}, _tool_body("ping"))

    tools = PING + [{"type": "function",
                     "function": {"name": "pong"}}]
    result = _router(tmp_path, transport).execute(
        RouteRequest(role=Role.EXECUTOR,
                     sensitivity=Sensitivity.PUBLIC,
                     needs_tools=True),
        [{"role": "user", "content": "ping it"}],
        tools=tools,
        tool_choice={"type": "function",
                     "function": {"name": "ping"}})
    assert result.ok and result.used_fallback
    assert [c["name"] for c in result.tool_calls] == ["ping"]


def test_tool_call_when_no_tools_offered_falls_back(tmp_path):
    def transport(method, url, headers, payload, timeout):
        if "primary.example" in url:
            return TransportResponse(200, {}, _tool_body("ping"))
        return TransportResponse(200, {}, _ok())

    result = _exec(_router(tmp_path, transport))
    assert result.ok and result.used_fallback
    assert result.tool_calls == []
    assert result.text == "fallback answer"


# ------------------------------------------ structured breakage

@pytest.mark.parametrize("bad", [
    "the answer is forty two",
    '{"answer": 42',
    '[{"answer": 42}]',
    '{"answer": 42} hope that helps',
    '"just a string"',
])
def test_structured_non_object_falls_back(tmp_path, bad):
    def transport(method, url, headers, payload, timeout):
        if "primary.example" in url:
            return TransportResponse(200, {}, _ok(bad))
        return TransportResponse(200, {}, _ok('{"answer": 42}'))

    result = _router(tmp_path, transport).execute(
        RouteRequest(role=Role.EXECUTOR,
                     sensitivity=Sensitivity.PUBLIC),
        [{"role": "user", "content": "answer as json"}],
        structured=True)
    assert result.ok and result.used_fallback
    assert json.loads(result.text) == {"answer": 42}


# ------------------------------------------------ secret shapes

def test_secret_as_dict_key_never_reaches_cloud(tmp_path):
    calls = []

    def transport(method, url, headers, payload, timeout):
        calls.append(payload)
        return TransportResponse(200, {}, _ok("cloud"))

    router = _router(tmp_path, transport)
    result = router.execute(
        RouteRequest(role=Role.EXECUTOR,
                     sensitivity=Sensitivity.PUBLIC,
                     needs_tools=True),
        [{"role": "user", "content": "run it",
          FAKE_SECRET: "x"}],
        tools=[{"type": "function", "function": {
            "name": "ping", FAKE_SECRET: "y"}}])
    assert calls == [] and not result.ok
    assert FAKE_SECRET not in (result.detail or "")


def test_personal_never_to_openrouter_proxy(tmp_path):
    calls = []
    reg = _reg()
    reg.add_custom({
        "id": "proxy",
        "base_url": "https://proxy.example.invalid/openrouter/v1",
        "privacy": "personal-ok", "trains_on_data": False,
        "models": [{"id": "vendor/alpha-1:free",
                    "roles": ["answer"], "quality": 0.9,
                    "deny_compatible": True}]})

    def transport(method, url, headers, payload, timeout):
        calls.append(payload)
        return TransportResponse(200, {}, _ok("cloud"))

    router = ModelRouter(reg, FakeVault(reg, transport),
                         QuotaLedger(tmp_path), HealthStore())
    result = router.execute(
        RouteRequest(role=Role.ANSWER,
                     sensitivity=Sensitivity.PERSONAL),
        [{"role": "user", "content": "my private notes"}])
    assert calls == [] and not result.ok


# --------------------------------------------- context honesty

def test_actual_prompt_size_beats_caller_estimate(tmp_path):
    seen = []

    def transport(method, url, headers, payload, timeout):
        seen.append(url)
        return TransportResponse(200, {}, _ok("big-context answer"))

    # Primary context 8k, fallback 256k; caller estimate is the
    # default 4096 but the real prompt is ~200k chars.
    router = _router(tmp_path, transport, primary_context=8192,
                     fallback_context=262144)
    result = _exec(router, "summarise: " + "word " * 40000)
    # Fallback provider is the sole eligible candidate.
    assert result.ok and result.provider == "fallback"
    assert not any("primary.example" in u for u in seen)


def test_prompt_fitting_no_model_is_honest_no_call(tmp_path):
    calls = []

    def transport(method, url, headers, payload, timeout):
        calls.append(url)
        return TransportResponse(200, {}, _ok("truncated guess"))

    router = _router(tmp_path, transport, primary_context=8192,
                     fallback_context=8192)
    result = _exec(router, "summarise: " + "word " * 40000)
    assert not result.ok and calls == []
    assert "context" in result.detail.lower() or \
        "compact" in (result.decision.explain.lower()
                      if result.decision else "")


def test_stream_actual_prompt_size_beats_estimate(tmp_path):
    seen = []

    def stream_transport(url, headers, payload, timeout):
        seen.append(url)
        yield "streamed"

    router = _router(
        tmp_path,
        lambda *a: TransportResponse(200, {}, _ok()),
        stream_transport, primary_context=8192,
        fallback_context=262144)
    text = "".join(router.execute_stream(
        RouteRequest(role=Role.ANSWER,
                     sensitivity=Sensitivity.PUBLIC),
        [{"role": "user",
          "content": "summarise: " + "word " * 40000}]))
    assert text == "streamed"
    assert not any("primary.example" in u for u in seen)


# ------------------------------------------- cancel / leak lanes

def test_cancel_releases_quota_reservation(tmp_path):
    reg = _reg()
    spec = _custom(reg, "only", "only.example.invalid")
    object.__setattr__(spec, "quota", QuotaSpec(
        rpd=1, failed_counts=False))
    state = {"cancel": True}

    def transport(method, url, headers, payload, timeout):
        if state["cancel"]:
            raise KeyboardInterrupt
        return TransportResponse(200, {}, _ok("recovered"))

    router = ModelRouter(reg, FakeVault(reg, transport),
                         QuotaLedger(tmp_path), HealthStore())
    request = RouteRequest(role=Role.PLANNER,
                           sensitivity=Sensitivity.PUBLIC)
    with pytest.raises(KeyboardInterrupt):
        router.execute(request,
                       [{"role": "user", "content": "hello"}])
    state["cancel"] = False
    result = router.execute(
        request, [{"role": "user", "content": "hello"}])
    assert result.ok and result.text == "recovered"


# -------------------------------------------- usage accounting

def test_usage_input_output_dialect_recorded(tmp_path):
    def transport(method, url, headers, payload, timeout):
        return TransportResponse(200, {}, _ok(
            "dialect", usage={"input_tokens": 111,
                              "output_tokens": 22}))

    router = _router(tmp_path, transport)
    assert _exec(router).ok
    spec = router.registry.get("primary")
    assert router.ledger.tokens_last_minute(spec) == 133


def test_usage_total_only_recorded(tmp_path):
    def transport(method, url, headers, payload, timeout):
        return TransportResponse(200, {}, _ok(
            "total only", usage={"total_tokens": 77}))

    router = _router(tmp_path, transport)
    assert _exec(router).ok
    spec = router.registry.get("primary")
    assert router.ledger.tokens_last_minute(spec) == 77


def test_usage_missing_estimates_not_zero(tmp_path):
    def transport(method, url, headers, payload, timeout):
        return TransportResponse(200, {}, _ok("x" * 400))

    router = _router(tmp_path, transport)
    assert _exec(router, "hello " * 100).ok
    spec = router.registry.get("primary")
    # Prompt ~600 chars + answer 400 chars: recorded tokens
    # must be a real estimate, not a free 0 for TPM/neurons.
    assert router.ledger.tokens_last_minute(spec) >= 100


def test_strip_retry_counts_both_requests(tmp_path):
    calls = []

    def transport(method, url, headers, payload, timeout):
        calls.append(url)
        if len(calls) == 1:
            return TransportResponse(400, {}, {"error": {
                "message": "unsupported parameter: "
                           "reasoning_effort"}})
        return TransportResponse(200, {}, _ok(
            "after strip",
            usage={"prompt_tokens": 5, "completion_tokens": 2}))

    reg = _reg()
    spec = _custom(reg, "only", "only.example.invalid",
                   quirks=["reasoning_effort_per_model"])
    router = ModelRouter(reg, FakeVault(reg, transport),
                         QuotaLedger(tmp_path), HealthStore())
    result = _exec(router)
    assert result.ok and len(calls) == 2
    # Two provider requests burned quota, not one.
    assert router.ledger.used_today(spec) == 2


# ---------------------------------------------- free-loss pricing

@pytest.mark.parametrize("row", [
    {"id": "vendor/m:free",
     "pricing": {"prompt": {"amount": "0.001"}}},
    {"id": "vendor/m:free",
     "pricing": {"prompt": "$0.001", "completion": "0"}},
    {"id": "vendor/m:free", "price": 0.01},
    {"id": "vendor/m:free",
     "cost": {"prompt": 0.001, "completion": 0}},
    {"id": "vendor/m:free",
     "pricing": [{"prompt": "0.001"}]},
])
def test_nested_or_currency_pricing_is_not_free(row):
    assert _row_free_status(row, row["id"]) is False


def test_zero_pricing_still_free():
    row = {"id": "vendor/m:free",
           "pricing": {"prompt": "0", "completion": "0.00"}}
    assert _row_free_status(row, row["id"]) is True


@pytest.mark.parametrize("model", [
    "vendor/model\uff1afree",       # fullwidth colon
    "vendor/model:\uff46ree",       # fullwidth f
    "vendor/model:\u200bfree",      # zero-width in suffix
    "vendor/model.:free",
    "vendor/.model:free",
    "vendor/model:free.",
])
def test_free_id_homoglyph_variants_refused(model):
    reg = _reg()
    spec = _custom(reg, "freeonly", "proxy.example.invalid",
                   model="vendor/model:free",
                   quirks=["free_suffix_models"])
    calls = []
    adapter = OpenAIAdapter(
        spec, "https://proxy.example.invalid/v1",
        lambda *a: calls.append(a) or TransportResponse(
            200, {}, _ok()),
        headers_fn=lambda: {"Authorization": "Bearer fake"})
    with pytest.raises(ValueError):
        adapter.chat(model, [{"role": "user", "content": "hi"}])
    assert calls == []


# --------------------------------- refusal / truncation honesty

def test_refusal_falls_back_without_poisoning_breaker(tmp_path):
    def transport(method, url, headers, payload, timeout):
        if "primary.example" in url:
            return TransportResponse(200, {}, {"choices": [{
                "message": {"content": "partial",
                            "refusal": "cannot help"},
                "finish_reason": "stop"}]})
        return TransportResponse(200, {}, _ok())

    router = _router(tmp_path, transport)
    result = _exec(router)
    assert result.ok and result.used_fallback
    breaker = router.health.breaker("primary", "vendor/alpha-1")
    # A policy refusal is not an outage: no disablement, and it
    # must not count toward opening the circuit.
    assert breaker.disabled_reason == ""
    assert breaker.consecutive_failures == 0
    assert breaker.peek()[0] is True


def test_length_truncation_falls_back_not_presented(tmp_path):
    def transport(method, url, headers, payload, timeout):
        if "primary.example" in url:
            return TransportResponse(200, {}, {"choices": [{
                "message": {"content": "half an ans"},
                "finish_reason": "length"}]})
        return TransportResponse(200, {}, _ok("whole answer"))

    result = _exec(_router(tmp_path, transport))
    assert result.ok and result.used_fallback
    assert result.text == "whole answer"


# ------------------------------------------------- 429 hard stop

def test_both_429_hard_stop_and_deterministic_degrade(tmp_path):
    calls = []

    def transport(method, url, headers, payload, timeout):
        calls.append(url)
        return TransportResponse(
            429, {"Retry-After": "300"},
            {"error": {"message": "rate limited"}})

    router = _router(tmp_path, transport)
    first = _exec(router)
    assert not first.ok and len(calls) == 2
    calls.clear()
    second = _exec(router, "another question entirely")
    assert not second.ok
    assert calls == []  # no retry storm inside cooldown
    # Deterministic lane still answers offline.
    third = _exec(router, "what is 19 * 21?")
    assert third.ok and "399" in third.text
    assert calls == []


# ------------------------------------------- key / entitlement

def test_403_model_entitlement_is_not_key_invalid(tmp_path):
    def transport(method, url, headers, payload, timeout):
        if "primary.example" in url:
            return TransportResponse(403, {}, {"error": {
                "message": "model not entitled for this account"}})
        return TransportResponse(200, {}, _ok())

    router = _router(tmp_path, transport)
    result = _exec(router)
    assert result.ok and result.used_fallback
    breaker = router.health.breaker("primary", "vendor/alpha-1")
    # Entitlement is per-model quarantine, not "key is dead
    # until replaced" (the same key may serve other models).
    assert breaker.disabled_reason != "key_invalid"


def test_401_disables_until_key_reset_then_recovers(tmp_path):
    state = {"bad_key": True}
    calls = []

    def transport(method, url, headers, payload, timeout):
        calls.append(url)
        if "primary.example" in url and state["bad_key"]:
            return TransportResponse(401, {}, {"error": {
                "message": "invalid api key"}})
        return TransportResponse(200, {}, _ok("primary answer"))

    router = _router(tmp_path, transport)
    first = _exec(router)
    assert first.ok and first.used_fallback
    calls.clear()
    second = _exec(router)
    assert second.ok
    assert not any("primary.example" in u for u in calls)
    # Key rotated (service store_key path calls reset_provider).
    state["bad_key"] = False
    router.health.reset_provider("primary")
    # Disablement cleared: primary is an eligible candidate
    # again (health score may still prefer the proven fallback
    # for the next answer; eligibility is the key-rotation
    # promise, not instant re-promotion).
    decision = router.route(RouteRequest(
        role=Role.ANSWER, sensitivity=Sensitivity.PUBLIC))
    offered = {c.provider for c in
               (decision.primary, decision.fallback) if c}
    assert "primary" in offered
    assert _exec(router).ok
