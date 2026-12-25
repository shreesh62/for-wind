"""models27 chaos holdouts: provider identity, quota, privacy,
fallback and response shapes. Fakes only: no real keys, no
network, zero quota spent."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone

import pytest

from friday.router.adapter import OpenAIAdapter, TransportResponse
from friday.router.providers import (
    ModelSpec, PrivacyClass, ProviderRegistry, ProviderSpec,
    QuotaSpec, Role, Sensitivity)
from friday.router.quota import HealthStore, QuotaLedger, day_key, next_reset
from friday.router.routing import ModelRouter, RouteRequest

FAKE_SECRET = "sk-" + "or-v1-" + "a" * 24


def _reg():
    return ProviderRegistry(providers=[], settings={})


def _custom(reg, pid, host, model="vendor/alpha-1", quality=0.9,
            **extra):
    cfg = {"id": pid, "base_url": f"https://{host}/v1",
           "models": [{"id": model, "roles": ["executor", "answer"],
                       "quality": quality}]}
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


def _ok_body(text="fallback answer"):
    return {"choices": [{"message": {"content": text},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 2}}


def _router(tmp_path, transport, stream_transport=None,
            primary_model="vendor/alpha-1",
            fallback_model="vendor/beta-1"):
    reg = _reg()
    _custom(reg, "primary", "primary.example.invalid",
            model=primary_model, quality=0.95)
    _custom(reg, "fallback", "fallback.example.invalid",
            model=fallback_model, quality=0.5)
    vault = FakeVault(reg, transport, stream_transport)
    return ModelRouter(reg, vault, QuotaLedger(tmp_path),
                       HealthStore()), reg


def _execute(router, text="hello there", **kw):
    request = RouteRequest(role=Role.ANSWER,
                           sensitivity=Sensitivity.PUBLIC, **kw)
    return router.execute(
        request, [{"role": "user", "content": text}])


# ---------------------------------------------------------- identity

@pytest.mark.parametrize("path", [
    "/groq/v1", "/%67roq/v1", "/groq-proxy/v1", "/v1/groq",
    "/openai/groq/v1",
])
def test_groq_via_proxy_path_refused(path):
    reg = _reg()
    with pytest.raises(ValueError):
        reg.add_custom({
            "id": "proxy", "base_url": f"https://proxy.example.invalid{path}",
            "models": [{"id": "llama-x", "roles": ["executor"]}]})


@pytest.mark.parametrize("model", [
    "groq/llama-3.3-70b", "vendor/groq-llama", "llama-groq-70b",
])
def test_groq_model_id_on_custom_provider_refused(model):
    reg = _reg()
    with pytest.raises(ValueError):
        _custom(reg, "proxy", "proxy.example.invalid", model=model)


def test_openrouter_via_proxy_path_keeps_hard_rules():
    reg = _reg()
    spec = reg.add_custom({
        "id": "proxy",
        "base_url": "https://proxy.example.invalid/openrouter/v1",
        "privacy": "personal-ok", "trains_on_data": False,
        "models": [{"id": "vendor/paid-model",
                    "roles": ["executor"]}]})
    assert "free_suffix_models" in spec.quirks
    assert "data_collection_deny" in spec.quirks
    assert not reg.privacy_allows("proxy", Sensitivity.PERSONAL)


@pytest.mark.parametrize("cfg", [
    {"id": "nvproxy", "name": "NVIDIA proxy"},
    {"id": "nvidia2", "name": "proxy"},
    {"id": "proxy", "name": "proxy",
     "base_url": "https://proxy.example.invalid/nvidia/v1"},
])
def test_nvidia_alias_never_personal(cfg):
    reg = ProviderRegistry(providers=[], settings={
        "router.allow_personal_providers": "nvproxy,nvidia2,proxy"})
    cfg.setdefault("base_url", "https://proxy.example.invalid/v1")
    cfg.update({"privacy": "personal-ok", "trains_on_data": False,
                "models": [{"id": "vendor/alpha-1",
                            "roles": ["executor"]}]})
    reg.add_custom(cfg)
    assert not reg.privacy_allows(cfg["id"], Sensitivity.PERSONAL)


def test_adapter_refuses_groq_path_and_model_without_sending():
    reg = _reg()
    spec = _custom(reg, "gen", "proxy.example.invalid")
    calls = []

    def transport(*args):
        calls.append(args)
        return TransportResponse(200, {}, _ok_body())

    with pytest.raises(Exception):
        OpenAIAdapter(spec, "https://proxy.example.invalid/groq/v1",
                      transport)
    adapter = OpenAIAdapter(
        spec, "https://proxy.example.invalid/v1", transport,
        headers_fn=lambda: {"Authorization": "Bearer fake"})
    with pytest.raises(ValueError):
        adapter.chat("groq/llama-x",
                     [{"role": "user", "content": "hi"}])
    with pytest.raises(ValueError):
        adapter.embeddings("vendor/groq-embed", ["hi"])
    # Mutated base_url revalidated at request time.
    adapter.base_url = "https://proxy.example.invalid/%67roq/v1"
    with pytest.raises(Exception):
        adapter.chat("vendor/alpha-1",
                     [{"role": "user", "content": "hi"}])
    assert calls == []


@pytest.mark.parametrize("model", [
    "vendor/model::free", "vendor/:free", "vendor/model:free:free",
    "vendor/model:free-turbo", "vendor/model:FREE",
    "vendor/model%3Afree", ":free", "free:vendor/model",
    "vendor/model:free/", "/model:free", "vendor//model:free",
])
def test_paid_model_id_variants_refused_on_free_provider(model):
    reg = _reg()
    spec = _custom(reg, "freeonly", "proxy.example.invalid",
                   model="vendor/model:free",
                   quirks=["free_suffix_models"])
    calls = []
    adapter = OpenAIAdapter(
        spec, "https://proxy.example.invalid/v1",
        lambda *a: calls.append(a) or TransportResponse(
            200, {}, _ok_body()),
        headers_fn=lambda: {"Authorization": "Bearer fake"})
    with pytest.raises(ValueError):
        adapter.chat(model, [{"role": "user", "content": "hi"}])
    assert calls == []


def test_exact_free_model_id_still_sent():
    reg = _reg()
    spec = _custom(reg, "freeonly", "proxy.example.invalid",
                   model="vendor/model:free",
                   quirks=["free_suffix_models"])
    adapter = OpenAIAdapter(
        spec, "https://proxy.example.invalid/v1",
        lambda *a: TransportResponse(200, {}, _ok_body("free ok")),
        headers_fn=lambda: {"Authorization": "Bearer fake"})
    result = adapter.chat("vendor/model:free",
                          [{"role": "user", "content": "hi"}])
    assert result.ok and result.text == "free ok"


def test_route_never_offers_groq_or_paid_catalogue_mutants(tmp_path):
    # Specs constructed directly (registry door bypassed): the
    # route decision itself must not offer refused models.
    def spec(pid, host, model, quirks=()):
        return ProviderSpec(
            id=pid, name=pid, base_url=f"https://{host}/v1",
            privacy=PrivacyClass.PUBLIC_ONLY, quirks=quirks,
            models=(ModelSpec(id=model, roles=(Role.ANSWER,),
                              quality=0.95),))

    reg = ProviderRegistry(providers=[
        spec("gen", "gen.example.invalid", "groq/llama-x"),
        spec("orproxy", "proxy.example.invalid", "vendor/paid",
             quirks=("free_suffix_models", "data_collection_deny")),
        spec("good", "good.example.invalid", "vendor/beta-1"),
    ], settings={})
    router = ModelRouter(
        reg, FakeVault(reg, lambda *a: TransportResponse(
            200, {}, _ok_body())),
        QuotaLedger(tmp_path), HealthStore())
    decision = router.route(RouteRequest(
        role=Role.ANSWER, sensitivity=Sensitivity.PUBLIC))
    offered = {(c.provider, c.model) for c in
               (decision.primary, decision.fallback) if c}
    assert offered == {("good", "vendor/beta-1")}


# ------------------------------------------------------------- quota

def _quota_spec(rpd=5, **quota_kw):
    return ProviderSpec(
        id="qprov", name="qprov",
        base_url="https://q.example.invalid/v1",
        quota=QuotaSpec(rpd=rpd, **quota_kw),
        models=(ModelSpec(id="vendor/alpha-1",
                          roles=(Role.PLANNER,)),))


def test_concurrent_reservations_exhaust_exactly(tmp_path):
    spec = _quota_spec(rpd=5)
    ledgers = [QuotaLedger(tmp_path), QuotaLedger(tmp_path)]
    tokens, lock = [], threading.Lock()

    def claim(i):
        token = ledgers[i % 2].reserve(
            spec, Role.PLANNER, model_id="vendor/alpha-1")
        with lock:
            tokens.append(token)

    threads = [threading.Thread(target=claim, args=(i,))
               for i in range(24)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    granted = [t for t in tokens if t]
    assert len(granted) == 5
    assert len(set(granted)) == 5
    for token in granted:
        ledgers[0].release_reservation(token)
    assert ledgers[1].reserve(
        spec, Role.PLANNER, model_id="vendor/alpha-1")


def test_reservation_released_when_attempt_raises(tmp_path):
    reg = _reg()
    spec = _custom(reg, "only", "only.example.invalid")
    object.__setattr__(spec, "quota", QuotaSpec(
        rpd=1, failed_counts=False))
    object.__setattr__(spec, "models", tuple(
        ModelSpec(id=m.id, roles=(Role.PLANNER, Role.ANSWER),
                  quality=m.quality) for m in spec.models))
    state = {"fail": True}

    def transport(*args):
        if state["fail"]:
            raise TimeoutError("fake timeout")
        return TransportResponse(200, {}, _ok_body("recovered"))

    router = ModelRouter(reg, FakeVault(reg, transport),
                         QuotaLedger(tmp_path), HealthStore())
    # PLANNER is a reserve role: it may spend the last slot
    # (non-reserve roles are held back by the reserve slice).
    first = router.execute(RouteRequest(
        role=Role.PLANNER, sensitivity=Sensitivity.PUBLIC),
        [{"role": "user", "content": "hello there"}])
    assert not first.ok
    state["fail"] = False
    second = router.execute(RouteRequest(
        role=Role.PLANNER, sensitivity=Sensitivity.PUBLIC),
        [{"role": "user", "content": "hello there"}])
    assert second.ok and second.text == "recovered"


def test_stream_abandonment_releases_reservation(tmp_path):
    reg = _reg()
    spec = _custom(reg, "only", "only.example.invalid")
    object.__setattr__(spec, "quota", QuotaSpec(
        rpd=1, failed_counts=False))
    object.__setattr__(spec, "models", tuple(
        ModelSpec(id=m.id, roles=(Role.PLANNER, Role.ANSWER),
                  quality=m.quality) for m in spec.models))

    def stream_transport(url, headers, payload, timeout):
        yield "partial "
        yield "answer"

    router = ModelRouter(
        reg, FakeVault(reg, lambda *a: TransportResponse(
            200, {}, _ok_body()), stream_transport),
        QuotaLedger(tmp_path), HealthStore())
    request = RouteRequest(role=Role.PLANNER,
                           sensitivity=Sensitivity.PUBLIC)
    gen = router.execute_stream(
        request, [{"role": "user", "content": "hi"}])
    assert next(gen) == "partial "
    gen.close()  # voice interrupt: consumer walks away mid-stream
    # The single quota slot must be free again, not held for an hour.
    assert router.ledger.reserve(
        spec, Role.PLANNER, model_id="vendor/alpha-1")


def test_quota_reset_boundary_and_dst():
    # America/Los_Angeles spring-forward day (2026-03-08) and
    # fall-back day (2026-11-01): next reset is local midnight.
    for day in ("2026-03-08", "2026-11-01", "2026-12-25"):
        noon = datetime.fromisoformat(day + "T12:00:00+00:00")
        nxt = next_reset("America/Los_Angeles", noon.timestamp())
        local = datetime.fromtimestamp(
            nxt, tz=timezone.utc).astimezone(
                __import__("zoneinfo").ZoneInfo(
                    "America/Los_Angeles"))
        assert (local.hour, local.minute, local.second) == (0, 0, 0)
        assert day_key("America/Los_Angeles", nxt - 1) != \
            day_key("America/Los_Angeles", nxt)


def test_corrupt_quota_db_quarantined_and_usable(tmp_path):
    (tmp_path / "router.db").write_bytes(b"not a database" * 64)
    ledger = QuotaLedger(tmp_path)
    assert ledger.quarantined is not None
    spec = _quota_spec(rpd=2)
    assert ledger.reserve(spec, Role.PLANNER,
                          model_id="vendor/alpha-1")
    ledger.record(spec, "vendor/alpha-1", Role.PLANNER, ok=True)
    assert ledger.used_today(spec) == 1


# ---------------------------------------------- privacy and fallback

def test_secret_shaped_prompt_never_reaches_cloud(tmp_path):
    calls = []

    def transport(method, url, headers, payload, timeout):
        calls.append(payload)
        return TransportResponse(200, {}, _ok_body("cloud"))

    router, _ = _router(tmp_path, transport)
    result = _execute(
        router, f"please use this key {FAKE_SECRET} for the call")
    assert calls == []
    assert not result.ok
    assert FAKE_SECRET not in (result.detail or "")
    assert FAKE_SECRET not in (result.text or "")


def test_benign_password_question_still_routes(tmp_path):
    def transport(method, url, headers, payload, timeout):
        return TransportResponse(200, {}, _ok_body("steps"))

    router, _ = _router(tmp_path, transport)
    result = _execute(router, "how do I change my password")
    assert result.ok and result.text == "steps"


@pytest.mark.parametrize("primary", [
    "429", "500", "timeout", "malformed", "empty", "huge",
])
def test_fallback_after_primary_failure_shapes(tmp_path, primary):
    def transport(method, url, headers, payload, timeout):
        if "primary.example" in url:
            if primary == "429":
                return TransportResponse(
                    429, {"Retry-After": "30"},
                    {"error": {"message": "rate limited"}})
            if primary == "500":
                return TransportResponse(
                    500, {}, {"error": {"message": "boom"}})
            if primary == "timeout":
                raise TimeoutError("fake timeout")
            if primary == "malformed":
                return TransportResponse(200, {}, None,
                                         text="<html>nope")
            if primary == "empty":
                return TransportResponse(200, {}, {"choices": []})
            return TransportResponse(
                200, {}, _ok_body("x" * 1_000_001))
        return TransportResponse(200, {}, _ok_body())

    router, _ = _router(tmp_path, transport)
    result = _execute(router)
    assert result.ok and result.used_fallback
    assert result.text == "fallback answer"


def test_stream_cut_before_token_falls_back(tmp_path):
    def stream_transport(url, headers, payload, timeout):
        if "primary.example" in url:
            raise RuntimeError("stream cut")
            yield  # pragma: no cover
        yield "fallback "
        yield "stream"

    router, _ = _router(
        tmp_path, lambda *a: TransportResponse(200, {}, _ok_body()),
        stream_transport)
    request = RouteRequest(role=Role.ANSWER,
                           sensitivity=Sensitivity.PUBLIC)
    text = "".join(router.execute_stream(
        request, [{"role": "user", "content": "hi"}]))
    assert text == "fallback stream"


def test_stream_cut_mid_token_never_speaks_second_answer(tmp_path):
    seen = []

    def stream_transport(url, headers, payload, timeout):
        seen.append(url)
        yield "partial"
        raise RuntimeError("cut mid-token")

    router, _ = _router(
        tmp_path, lambda *a: TransportResponse(200, {}, _ok_body()),
        stream_transport)
    request = RouteRequest(role=Role.ANSWER,
                           sensitivity=Sensitivity.PUBLIC)
    gen = router.execute_stream(
        request, [{"role": "user", "content": "hi"}])
    assert next(gen) == "partial"
    with pytest.raises(RuntimeError):
        next(gen)
    assert len(seen) == 1


def test_all_providers_down_is_honest_offline(tmp_path):
    def transport(method, url, headers, payload, timeout):
        return TransportResponse(
            503, {}, {"error": {"message": "down"}})

    router, _ = _router(tmp_path, transport)
    result = _execute(router)
    assert not result.ok
    assert not result.text
    assert "fail" in result.detail.lower()


def test_deterministic_task_never_calls_model(tmp_path):
    calls = []

    def transport(*args):
        calls.append(args)
        return TransportResponse(200, {}, _ok_body("model guess"))

    router, _ = _router(tmp_path, transport)
    result = _execute(router, "what is 17 * 24?")
    assert result.ok and "408" in result.text
    assert calls == []


# ---------------------------------------------------- response shapes

def test_control_and_bidi_chars_stripped_from_answer(tmp_path):
    dirty = "hi\x00\x07\x1b[31mred\x7f\u202eevil\u200d\nnext\tline"

    def transport(method, url, headers, payload, timeout):
        return TransportResponse(200, {}, _ok_body(dirty))

    router, _ = _router(tmp_path, transport)
    result = _execute(router)
    assert result.ok
    assert "\x00" not in result.text and "\x1b" not in result.text
    assert "\u202e" not in result.text
    assert "\u200d" in result.text  # ZWJ kept (Indic/emoji shaping)
    assert "\n" in result.text and "\t" in result.text


def test_tool_call_json_in_text_fails_when_tool_required(tmp_path):
    def transport(method, url, headers, payload, timeout):
        if "primary.example" in url:
            return TransportResponse(200, {}, _ok_body(
                '{"name": "ping", "arguments": {"ok": true}}'))
        return TransportResponse(200, {}, {"choices": [{"message": {
            "content": "", "tool_calls": [{"id": "c1", "function": {
                "name": "ping",
                "arguments": '{"ok": true}'}}]},
            "finish_reason": "tool_calls"}]})

    router, _ = _router(tmp_path, transport)
    request = RouteRequest(role=Role.EXECUTOR,
                           sensitivity=Sensitivity.PUBLIC,
                           needs_tools=True)
    result = router.execute(
        request, [{"role": "user", "content": "ping it"}],
        tools=[{"type": "function",
                "function": {"name": "ping"}}],
        tool_choice="required")
    assert result.ok and result.used_fallback
    assert result.tool_calls and \
        result.tool_calls[0]["name"] == "ping"


def test_structured_fenced_json_normalised(tmp_path):
    def transport(method, url, headers, payload, timeout):
        return TransportResponse(200, {}, _ok_body(
            '```json\n{"answer": 42}\n```'))

    router, _ = _router(tmp_path, transport)
    request = RouteRequest(role=Role.EXECUTOR,
                           sensitivity=Sensitivity.PUBLIC)
    result = router.execute(
        request, [{"role": "user", "content": "answer as json"}],
        structured=True)
    assert result.ok
    assert json.loads(result.text) == {"answer": 42}


# ------------------------------------------------------- batch 2

def test_secret_split_across_messages_never_reaches_cloud(tmp_path):
    calls = []

    def transport(method, url, headers, payload, timeout):
        calls.append(payload)
        return TransportResponse(200, {}, _ok_body("cloud"))

    router, _ = _router(tmp_path, transport)
    half = len(FAKE_SECRET) // 2
    result = router.execute(
        RouteRequest(role=Role.ANSWER,
                     sensitivity=Sensitivity.PUBLIC),
        [{"role": "system", "content": "key part one: "
          + FAKE_SECRET[:half]},
         {"role": "user", "content": "part two: "
          + FAKE_SECRET[half:] + " use it"}])
    assert calls == [] and not result.ok


def test_secret_in_tool_description_never_reaches_cloud(tmp_path):
    calls = []

    def transport(method, url, headers, payload, timeout):
        calls.append(payload)
        return TransportResponse(200, {}, _ok_body("cloud"))

    router, _ = _router(tmp_path, transport)
    result = router.execute(
        RouteRequest(role=Role.EXECUTOR,
                     sensitivity=Sensitivity.PUBLIC,
                     needs_tools=True),
        [{"role": "user", "content": "run the tool"}],
        tools=[{"type": "function", "function": {
            "name": "ping",
            "description": f"auth with {FAKE_SECRET}"}}])
    assert calls == [] and not result.ok


def test_secret_stream_never_reaches_cloud(tmp_path):
    seen = []

    def stream_transport(url, headers, payload, timeout):
        seen.append(url)
        yield "cloud"

    router, _ = _router(
        tmp_path, lambda *a: TransportResponse(200, {}, _ok_body()),
        stream_transport)
    gen = router.execute_stream(
        RouteRequest(role=Role.ANSWER,
                     sensitivity=Sensitivity.PUBLIC),
        [{"role": "user",
          "content": f"use {FAKE_SECRET} please"}])
    with pytest.raises(RuntimeError):
        next(gen)
    assert seen == []


@pytest.mark.parametrize("model", [
    "\uff47\uff52\uff4f\uff51/llama-x",  # fullwidth groq
    "gr\u200boq/llama-x",                # zero-width split
    "GROQ/llama-x",
])
def test_groq_model_spelling_variants_refused(model):
    reg = _reg()
    with pytest.raises(ValueError):
        _custom(reg, "proxy", "proxy.example.invalid", model=model)


def test_base_url_override_groq_path_loses_privacy():
    reg = ProviderRegistry(providers=[], settings={
        "router.gen_base_url":
            "https://gen.example.invalid/groq/v1"})
    _custom(reg, "gen", "gen.example.invalid")
    assert not reg.privacy_allows("gen", Sensitivity.PUBLIC)
    assert not reg.privacy_allows("gen", Sensitivity.PERSONAL)


def test_paid_reroute_response_rejected(tmp_path):
    def transport(method, url, headers, payload, timeout):
        body = _ok_body("paid answer")
        body["model"] = "vendor/paid-model"
        return TransportResponse(200, {}, body)

    router, _ = _router(
        tmp_path, transport,
        primary_model="vendor/alpha-1:free",
        fallback_model="vendor/beta-1:free")
    # Free-suffix identity comes from the model shape here only
    # if the provider carries the quirk; give both providers it.
    for spec in router.registry.all():
        object.__setattr__(
            spec, "quirks", tuple(spec.quirks)
            + ("free_suffix_models",))
    result = _execute(router)
    assert not result.ok
    assert "paid answer" not in result.text


def test_devanagari_answer_preserved(tmp_path):
    text = "नमस्ते, आप कैसे हैं? क्षत्रिय ज्ञानी।"

    def transport(method, url, headers, payload, timeout):
        return TransportResponse(200, {}, _ok_body(text))

    router, _ = _router(tmp_path, transport)
    result = _execute(router)
    assert result.ok and result.text == text


def test_stale_reservation_frees_quota(tmp_path):
    spec = _quota_spec(rpd=1)
    ledger = QuotaLedger(tmp_path)
    now = 1_800_000_000.0
    token = ledger.reserve(spec, Role.PLANNER,
                           model_id="vendor/alpha-1", now=now)
    assert token
    assert ledger.reserve(spec, Role.PLANNER,
                          model_id="vendor/alpha-1",
                          now=now + 60) is None
    # Abandoned by a crashed process: after the stale horizon
    # the slot is reclaimable, not held forever.
    assert ledger.reserve(spec, Role.PLANNER,
                          model_id="vendor/alpha-1",
                          now=now + 3601)


def test_reservation_before_midnight_does_not_block_new_day(tmp_path):
    spec = _quota_spec(rpd=1)
    ledger = QuotaLedger(tmp_path)
    before = datetime(2026, 12, 25, 23, 59,
                      tzinfo=timezone.utc).timestamp()
    assert ledger.reserve(spec, Role.PLANNER,
                          model_id="vendor/alpha-1", now=before)
    after = before + 180  # new UTC day, reservation still fresh
    assert ledger.reserve(spec, Role.PLANNER,
                          model_id="vendor/alpha-1", now=after)


# ------------------------------------------------------- batch 3

def test_429_reactive_cooldown_routes_around_primary(tmp_path):
    calls = []

    def transport(method, url, headers, payload, timeout):
        calls.append(url)
        if "primary.example" in url:
            return TransportResponse(
                429, {"Retry-After": "120"},
                {"error": {"message": "rate limited"}})
        return TransportResponse(200, {}, _ok_body())

    router, _ = _router(tmp_path, transport)
    first = _execute(router)
    assert first.ok and first.used_fallback
    calls.clear()
    second = _execute(router)
    assert second.ok
    assert not any("primary.example" in u for u in calls)


def test_deny_payload_on_wire_for_openrouter_identity(tmp_path):
    payloads = []

    def transport(method, url, headers, payload, timeout):
        payloads.append(payload)
        return TransportResponse(200, {}, _ok_body("deny ok"))

    reg = _reg()
    spec = reg.add_custom({
        "id": "proxy",
        "base_url": "https://proxy.example.invalid/openrouter/v1",
        "models": [{"id": "vendor/alpha-1:free",
                    "roles": ["executor", "answer"],
                    "quality": 0.9, "deny_compatible": True}]})
    router = ModelRouter(reg, FakeVault(reg, transport),
                         QuotaLedger(tmp_path), HealthStore())
    result = _execute(router)
    assert result.ok and result.text == "deny ok"
    assert payloads[0]["provider"] == {"data_collection": "deny"}
    assert payloads[0]["model"] == "vendor/alpha-1:free"
    assert spec.id == "proxy"


def test_corrupt_quota_rows_do_not_poison_headroom(tmp_path):
    spec = _quota_spec(rpd=2)
    ledger = QuotaLedger(tmp_path)
    ledger._conn.execute(
        "INSERT INTO router_reservations VALUES "
        "('bad1','qprov','vendor/alpha-1','2026-01-01',"
        "'not-a-time',-5,'junk')")
    ledger._conn.execute(
        "INSERT INTO router_usage VALUES "
        "(0,'2026-01-01','qprov','vendor/alpha-1','planner',"
        "1,1,-100000,-100000)")
    ledger._conn.commit()
    assert ledger.reserve(spec, Role.PLANNER,
                          model_id="vendor/alpha-1")
    assert ledger.tokens_last_minute(spec) >= 0
