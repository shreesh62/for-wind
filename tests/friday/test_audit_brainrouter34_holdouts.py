"""Audit brainrouter34 holdouts: smallest-residual defects in
friday/brain, friday/router, friday/models. Fakes only."""
from __future__ import annotations

import asyncio
import json
import math
import time

import pytest

H = 10 ** 400
SECRET = "sk-or-v1-" + "7f3a9c1e" * 4


# ---------------- huge-int / non-finite crashes ----------------

def test_huge_int_finite_helpers_do_not_crash():
    from friday.router.buddy import BuddyBudgets, LocalModelCaps
    from friday.router.lifecycle import _finite
    from friday.router.routing import _finite as routing_finite
    from friday.router.quota import _clean_count, _finite_now, Health, Breaker
    from friday.router.adapter import _clean_count as ac, _clean_timeout
    from friday.router.providers import _parse_quality
    from friday.models.router import ModelInfo, ModelCapability
    assert BuddyBudgets(idle_ram_mb=H).idle_ram_mb == 300
    assert LocalModelCaps(threads=H, max_ram_mb=1, max_vram_mb=1,
                          context_tokens=1, idle_unload_s=1).threads == 1
    assert _finite(H) is None
    assert routing_finite(H, -1.0) == -1.0
    assert _clean_count(H) == 0
    assert math.isfinite(_finite_now(H))
    assert ac(H) == 0
    assert _clean_timeout(H, 10.0) == 10.0
    with pytest.raises(ValueError):
        _parse_quality(H)
    info = ModelInfo("p", "m", [ModelCapability.REASONING],
                     max_tokens=H, priority=H, cost_per_1k_tokens=H)
    assert info.max_tokens == 4096 and info.priority == 0
    health = Health()
    health.observe(ok=True, latency_s=H, now=H)
    assert math.isfinite(health.latency_ewma_s)
    breaker = Breaker(state="open", opened_at=H, cooldown_s=H,
                      disabled_until=H)
    # Huge opened_at/cooldown sanitize to epoch/60s, so at
    # t=1000 the cooldown has elapsed: one probe is earned.
    assert breaker.allows(1000.0) == (True, "half_open_probe")
    assert breaker.opened_at == 0.0
    assert breaker.cooldown_s == 60.0
    assert breaker.disabled_until == 0.0


def test_huge_int_brain_helpers_do_not_crash(tmp_path):
    from friday.brain.memory import ProfileMemory
    from friday.brain.providers import QuotaLedger
    from friday.brain.scheduler import Job, _check_epoch
    from friday.brain.planner import GoalPlanner
    memory = ProfileMemory(tmp_path / "m")
    with pytest.raises(ValueError):
        memory.add_fact("a plain fact", ts=H)
    assert memory.add_fact("another plain fact", confidence=H)
    quota = QuotaLedger(tmp_path / "q")
    quota.record("p", tokens=H)  # counted as 0 tokens, no crash
    with pytest.raises(ValueError):
        quota.used_today("p", now=H)
    with pytest.raises(ValueError):
        _check_epoch(H, "now")
    assert Job(goal="x", run_at=H).to_dict()["run_at"] is None
    assert GoalPlanner().plan_sync("open gmail", timeout_s=H).steps


def test_huge_int_vault_and_nvidia_do_not_crash(tmp_path):
    from friday.models.providers.nvidia_provider import NvidiaConfig
    from friday.router.vault import fetch_catalogue_snapshot
    assert NvidiaConfig(timeout=H).timeout == 60.0

    class Adapter:
        def list_models(self, timeout_s=None, query=None, url=None):
            raise AssertionError("deadline sanitized before call") \
                if timeout_s and timeout_s > 60 else RuntimeError("x")
    result = fetch_catalogue_snapshot(Adapter(), deadline_s=H)
    assert result["ok"] is False


# ---------------- privacy routing fail-open ----------------

def test_trailing_dot_hosts_do_not_bypass_hard_blocks():
    from friday.router.providers import ProviderRegistry, _validate_base_url
    _parsed, host = _validate_base_url("https://api.groq.com./v1")
    assert host == "api.groq.com"
    registry = ProviderRegistry(providers=[], settings={})
    with pytest.raises(ValueError):
        registry.add_custom({"id": "x1",
                             "base_url": "https://api.groq.com./v1",
                             "privacy": "personal-ok",
                             "models": [{"id": "m"}]})
    registry.add_custom(
        {"id": "x2", "base_url": "https://integrate.api.nvidia.com./v1",
         "privacy": "personal-ok", "models": [{"id": "m"}]})
    assert registry.privacy_allows("x2", "personal") is False
    spec2 = registry.add_custom(
        {"id": "x3", "base_url": "https://openrouter.ai./api/v1",
         "privacy": "personal-ok", "models": [{"id": "m:free"}]})
    assert "data_collection_deny" in spec2.quirks
    assert "free_suffix_models" in spec2.quirks


def test_adapter_trailing_dot_groq_refused():
    from friday.router.adapter import OpenAIAdapter
    from friday.router.providers import ProviderRegistry
    spec = ProviderRegistry().get("nvidia")
    with pytest.raises(Exception):
        OpenAIAdapter(spec, "https://api.groq.com./v1",
                      lambda *a: None, lambda: {})


def test_models_router_groq_and_aliases_refused():
    from friday.models.router import (ModelCapability, ModelInfo,
                                      ModelResponse, ModelRouter)

    class Provider:
        def __init__(self, name, model):
            self._name, self._model, self.calls = name, model, []

        @property
        def name(self):
            return self._name

        @property
        def available(self):
            return True

        @property
        def models(self):
            return [ModelInfo(self._name, self._model,
                              [ModelCapability.REASONING])]

        async def complete(self, prompt, **kw):
            self.calls.append(kw.get("model"))
            return ModelResponse(text="ok", model_used="m",
                                 provider=self._name)

    for name, model in (("groq", "llama"), ("my-groq-proxy", "llama"),
                        ("my-openrouter", "paid-1"),
                        ("openrouter2", ":free")):
        router = ModelRouter()
        provider = Provider(name, model)
        router.register_provider(provider)
        with pytest.raises(RuntimeError):
            asyncio.run(router.complete(
                "hello", sensitivity="public"))
        assert provider.calls == [], name


def test_models_router_unlisted_model_not_sprayed():
    from friday.models.router import (ModelCapability, ModelInfo,
                                      ModelResponse, ModelRouter)

    class Provider:
        def __init__(self, name, model):
            self._name, self._model, self.calls = name, model, []

        @property
        def name(self):
            return self._name

        @property
        def available(self):
            return True

        @property
        def models(self):
            return [ModelInfo(self._name, self._model,
                              [ModelCapability.REASONING])]

        async def complete(self, prompt, **kw):
            self.calls.append(kw.get("model"))
            return ModelResponse(text="ok", model_used="m",
                                 provider=self._name)

    router = ModelRouter()
    a, b = Provider("alpha", "a1"), Provider("beta", "b1")
    router.register_provider(a)
    router.register_provider(b)
    with pytest.raises(RuntimeError):
        asyncio.run(router.complete("personal stuff", model="nope-1",
                                    sensitivity="personal"))
    assert a.calls == [] and b.calls == []


def test_models_router_personal_alias_nvidia_blocked():
    from friday.models.router import (ModelCapability, ModelInfo,
                                      ModelResponse, ModelRouter)

    class Provider:
        name = "my-nvidia-proxy"
        available = True
        models = [ModelInfo("x", "m1", [ModelCapability.REASONING])]
        calls = []

        async def complete(self, prompt, **kw):
            self.calls.append(1)
            return ModelResponse(text="ok", model_used="m1",
                                 provider="x")

    router = ModelRouter()
    provider = Provider()
    router.register_provider(provider)
    with pytest.raises(RuntimeError):
        asyncio.run(router.complete("my diary", sensitivity="personal"))
    assert provider.calls == []


def test_classify_privacy_howto_with_secret_content_personal():
    from friday.brain.providers import PrivacyClass, classify_privacy
    for text in ("how do I change my password, it is hunter2secret",
                 "how do I check my email, my otp is 123456",
                 "how to write an email with my api key " + SECRET):
        assert classify_privacy(text) is PrivacyClass.PERSONAL, text
    # Generic how-to stays public (pinned boundary).
    assert classify_privacy("how to change a password") \
        is PrivacyClass.PUBLIC


def test_nvidia_config_base_url_host_locked():
    from friday.models.providers.nvidia_provider import NvidiaConfig
    for bad in ("https://user:pass@evil.example/v1?x=1",
                "http://localhost.evil.example/v1",
                "https://evil.example/v1",
                "https://integrate.api.nvidia.com.evil.example/v1"):
        cfg = NvidiaConfig(api_key="k", base_url=bad)
        assert cfg.base_url == "https://integrate.api.nvidia.com/v1", bad
    ok = NvidiaConfig(api_key="k",
                      base_url="http://127.0.0.1:8000/v1")
    assert ok.base_url == "http://127.0.0.1:8000/v1"


def test_nvidia_embed_sensitivity_gate():
    from friday.models.providers import nvidia_provider as nv
    provider = nv.NvidiaProvider(nv.NvidiaConfig(api_key="nvapi-test"))
    with pytest.raises(RuntimeError):
        asyncio.run(provider.embed("my diary", sensitivity="personal"))
    with pytest.raises(RuntimeError):
        asyncio.run(provider.embed("my diary", sensitivity="bogus"))


# ---------------- fabricated success / truncation ----------------

def test_parse_chat_truncated_or_filtered_not_ok():
    from friday.router.adapter import TransportResponse, _parse_chat
    for finish in ("length", "content_filter", "error"):
        body = {"choices": [{"message": {"content": "partial"},
                             "finish_reason": finish}]}
        result = _parse_chat(TransportResponse(200, {}, body), [])
        assert result.ok is False, finish
        assert result.text == "partial"  # kept for diagnosis


def test_adapter_embeddings_exact_count_and_finite_vectors():
    from friday.router.adapter import OpenAIAdapter, TransportResponse
    from friday.router.providers import ProviderRegistry
    spec = ProviderRegistry().get("nvidia")

    def make(body):
        return OpenAIAdapter(
            spec, "https://integrate.api.nvidia.com/v1",
            lambda *a: TransportResponse(200, {}, body),
            lambda: {"Authorization": "Bearer x"})

    partial = make({"data": [{"embedding": [0.1, 0.2]}]})
    assert partial.embeddings(
        "nvidia/nemotron-3.5-embed-1b", ["a", "b"]).ok is False
    nan = make({"data": [{"embedding": [float("nan")]},
                         {"embedding": [0.1]}]})
    assert nan.embeddings(
        "nvidia/nemotron-3.5-embed-1b", ["a", "b"]).ok is False
    good = make({"data": [{"embedding": [0.1, 0.2]},
                          {"embedding": [0.3, 0.4]}]})
    assert good.embeddings(
        "nvidia/nemotron-3.5-embed-1b", ["a", "b"]).ok is True


def test_sse_stream_truncated_finish_raises():
    from friday.router.adapter import StreamError, parse_sse_lines
    lines = ['data: {"choices":[{"delta":{"content":"hi"},'
             '"finish_reason":"length"}]}', "data: [DONE]"]
    with pytest.raises(StreamError):
        list(parse_sse_lines(lines))


def test_agents_corrupt_execute_started_not_reexecuted(tmp_path):
    from friday.brain.agents import AgentRuntime
    calls = []

    async def planner(goal):
        return {"steps": []}

    async def executor(plan):
        calls.append(1)
        return {"ok": True, "steps": []}

    async def main():
        runtime = AgentRuntime(tmp_path, planner=planner,
                               executor=executor)
        runtime.store.create("goal", ref="t1")
        runtime.store.checkpoint(
            "t1", "plan", {"plan": {}, "_execute_started": "false"})
        return await runtime.run_goal("goal", task_id="t1")

    out = asyncio.run(main())
    assert out["status"] == "stranded"
    assert calls == []


def test_agents_checkpoint_invalid_ref_not_silent(tmp_path):
    from friday.brain.agents import AgentRuntime

    async def planner(goal):
        return {}

    async def executor(plan):
        return {"ok": True}

    runtime = AgentRuntime(tmp_path, planner=planner, executor=executor)
    with pytest.raises(ValueError):
        runtime.store.checkpoint("", "plan", {"plan": {}})
    with pytest.raises(ValueError):
        runtime.store.checkpoint(None, "plan", {"plan": {}})


def test_agents_state_huge_int_and_nan_bounded(tmp_path):
    from friday.brain.agents import AgentRuntime

    async def planner(goal):
        return {}

    async def executor(plan):
        return {"ok": True}

    runtime = AgentRuntime(tmp_path, planner=planner, executor=executor)
    runtime.store.create("goal", ref="t2")
    runtime.store.checkpoint(
        "t2", "plan", {"plan": {"n": 10 ** 100000, "x": float("nan")}})
    state = runtime.store.get("t2")["state"]
    assert state  # readable, not a crash / invalid JSON blob
    json.dumps(state, allow_nan=False)


# ---------------- secret redaction ----------------

def test_adapter_redact_url_userinfo_cookie_basic():
    from friday.router.adapter import redact
    out = redact(
        "https://user:p4ssw0rdvalue@host.example/x?token=abc123value "
        "Authorization: Basic dXNlcjpwYXNz Cookie: session=abc123value "
        "https://host.example/cb?api_key=zzz123value&ok=1")
    for leaked in ("p4ssw0rdvalue", "abc123value", "dXNlcjpwYXNz",
                   "zzz123value"):
        assert leaked not in out


def test_memory_list_items_redacts_legacy_secret(tmp_path):
    from friday.brain.memory import ProfileMemory
    memory = ProfileMemory(tmp_path)
    memory._conn.execute(
        "INSERT INTO facts VALUES('x1',1,?,?,1.0,'x')",
        (f"note {SECRET} end", "src"))
    memory._conn.execute(
        "INSERT INTO preferences VALUES('k',?,1,'src')",
        (f"value {SECRET}",))
    memory._conn.commit()
    for kind in ("fact", "preference"):
        rows = memory.list_items(kind)
        assert rows and SECRET not in json.dumps(rows), kind


def test_memory_preference_secret_key_variants_refused(tmp_path):
    from friday.brain.memory import ProfileMemory
    memory = ProfileMemory(tmp_path)
    for key in ("wifi_password_hint", "my_otp_code", "bank_pin_hint"):
        with pytest.raises(ValueError):
            memory.set_preference(key, "blue elephant")


def test_scheduler_runner_exception_personal_not_echoed(tmp_path):
    from friday.brain.scheduler import Job, Scheduler

    class Gate:
        def check(self, toggle, action):
            return type("D", (), {"allowed": True,
                                  "needs_approval": False,
                                  "reason": ""})()

    def runner(job):
        raise RuntimeError("failed for person@example.com at home")

    scheduler = Scheduler(tmp_path, Gate(), runner=runner)
    scheduler.create(Job(goal="do thing", kind="once",
                         run_at=time.time() - 10))
    results = scheduler.run_due()
    assert "person@example.com" not in json.dumps(results)
    assert results[0]["status"] == "error"


def test_request_router_nonstring_response_not_stringified():
    from friday.router.request_router import RequestRouter
    router = RequestRouter(
        jarvis_handler=lambda text, ctx: {"api_key": SECRET})
    result = router.route("what is this?")
    assert SECRET not in result.response


def test_plan_to_dict_redacts_step_secrets():
    from friday.brain.planner import Plan

    class Step:
        def to_dict(self):
            return {"action": "type", "text": SECRET}

    assert SECRET not in json.dumps(Plan("g", "browser", [Step()]).to_dict())


def test_routing_sanitize_result_strips_auth_headers_and_detail():
    from friday.router.adapter import ChatResult
    from friday.router.routing import _sanitize_chat_result
    result = _sanitize_chat_result(ChatResult(
        ok=True, status=200, text="hi",
        detail=f"see https://u:p4ss@h.example/?token={SECRET}",
        headers={"Authorization": f"Bearer {SECRET}",
                 "Cookie": "session=abc", "X-Ok": "1"}))
    blob = json.dumps({"detail": result.detail,
                       "headers": result.headers})
    assert SECRET not in blob and "p4ss" not in blob


def test_parse_bool_error_does_not_echo_value():
    from friday.router.providers import parse_bool
    with pytest.raises(ValueError) as excinfo:
        parse_bool(SECRET, field_name="toggle")
    assert SECRET not in str(excinfo.value)


# ---------------- strict bool / corrupt state ----------------

def test_buddy_battery_unknown_defers_and_backend_honest():
    from friday.router.buddy import (Presence, WindowsQoS,
                                     background_decision)
    decision = background_decision(
        Presence(on_battery=True, battery_percent=None,
                 user_cpu_percent=1.0))
    assert decision.defer is True
    assert background_decision(None).defer is True
    ok, detail = WindowsQoS().job_cpu_rate_cap(SECRET)
    assert ok is False and SECRET not in detail

    def boom(*args):
        raise RuntimeError(SECRET)
    ok, detail = WindowsQoS(backend=boom).set_background_ecoqos()
    assert ok is False and SECRET not in detail
    ok, detail = WindowsQoS(
        backend=lambda *a: (True, SECRET)).set_background_ecoqos()
    assert SECRET not in detail


def test_buddy_to_dict_sanitizes_mutated_values():
    from friday.router.buddy import BuddyBudgets, DeferDecision
    budgets = BuddyBudgets()
    budgets.idle_ram_mb = "false"
    budgets.local_idle_unload_s = float("nan")
    view = budgets.to_dict()
    assert isinstance(view["idle_ram_mb"], int)
    assert math.isfinite(view["local_idle_unload_s"])
    decision = DeferDecision(defer="false", reasons="battery")
    assert decision.to_dict() == {"defer": False, "reasons": []}


def test_classifier_result_sanitized():
    from friday.router.classifier import (ClassificationResult,
                                          ComplexityLevel, RequestMode)
    result = ClassificationResult(
        "bogus", "simple", float("nan"), reasoning="x" * 9999,
        detected_intents="open", wake_word_override=123)
    assert result.mode is RequestMode.JARVIS
    assert result.complexity is ComplexityLevel.SIMPLE_QUESTION
    assert result.confidence == 0.0
    assert len(result.reasoning) <= 500
    assert result.detected_intents == []
    assert result.wake_word_override is None


def test_request_router_classifier_failure_is_typed_result():
    from friday.router.request_router import RequestRouter

    class Bad:
        def classify(self, text, wake_word=None):
            raise RuntimeError(SECRET)

    result = RequestRouter(classifier=Bad()).route("hi")
    assert SECRET not in result.response
    assert result.response  # honest error, not a crash


def test_lifecycle_pinned_strict_and_active_blocked():
    from friday.router.lifecycle import (CatalogueDiff, ChainEntry,
                                         Lifecycle)
    from friday.router.providers import Role
    assert ChainEntry("p", "m", pinned="false").to_dict()["pinned"] is False
    lifecycle = Lifecycle()
    lifecycle.set_chain(Role.EXECUTOR, [ChainEntry("p", "m1", "watch")])
    lifecycle.on_catalogue(CatalogueDiff("p", removed=["m1"]),
                           current=[], complete=True)
    assert lifecycle.active(Role.EXECUTOR) is None


def test_quota_breaker_corrupt_state_not_closed_and_health_neutral():
    from friday.router.quota import Breaker, Health
    allowed, _why = Breaker(state="bogus").allows(1000.0)
    assert allowed is False
    health = Health()
    assert health.success_ewma < 1.0
    assert health.tool_valid_ewma < 1.0
    view = Health(latency_ewma_s=float("nan"),
                  success_ewma="false", samples="x").to_dict()
    assert math.isfinite(view["latency_ewma_s"])
    assert view["samples"] == 0


def test_vault_config_error_exception_fails_closed(tmp_path):
    from friday.router.providers import ProviderRegistry
    from friday.router.vault import KeyVault

    class Broker:
        def reattach_if_present(self, *a):
            return object()

        def handle_for(self, *a):
            return None

    registry = ProviderRegistry()
    vault = KeyVault(registry, Broker(), lambda *a: None,
                     state_path=tmp_path / "s.json")
    registry.config_error = lambda pid: (_ for _ in ()).throw(
        RuntimeError("boom"))
    assert vault.has_key("nvidia") is False
    assert vault.status("nvidia").state == "not_ready"


def test_vault_store_and_delete_fabricated_success(tmp_path):
    from friday.router.providers import ProviderRegistry
    from friday.router.vault import KeyVault

    class Broker:
        def reattach_if_present(self, *a):
            return None

        def store(self, *a):
            return None

        def handle_for(self, *a):
            return None

        def delete(self, handle):
            return True

    vault = KeyVault(ProviderRegistry(), Broker(), lambda *a: None,
                     state_path=tmp_path / "s.json")
    status = vault.store_key("nvidia", "nvapi-" + "7f3a9c1e" * 4)
    assert status.saved is False
    assert vault.delete_key("openrouter") is False


def test_key_status_to_dict_sanitized():
    from friday.router.vault import KeyStatus
    view = KeyStatus("p", saved="false", state="green",
                     detail=SECRET, checked_at=float("nan"),
                     models_seen=H, tool_call_ok="false").to_dict()
    assert view["saved"] is False
    assert SECRET not in json.dumps(view)
    assert math.isfinite(view["checked_at"])
    assert view["tool_call_ok"] is None


def test_routing_config_error_exception_rejects_candidate():
    # Registry whose config check explodes must not yield candidates.
    from friday.router.providers import (ProviderRegistry, Role,
                                         Sensitivity)
    from friday.router.quota import HealthStore, QuotaLedger
    from friday.router.routing import ModelRouter, RouteRequest
    import tempfile
    registry = ProviderRegistry()
    registry.config_error = lambda pid: (_ for _ in ()).throw(
        RuntimeError("boom"))

    class Vault:
        local_present = {}

        def has_key(self, pid):
            return True

    with tempfile.TemporaryDirectory() as tmp:
        ledger = QuotaLedger(tmp)
        try:
            router = ModelRouter(registry, Vault(), ledger,
                                 HealthStore())
            decision = router.route(RouteRequest(
                role=Role.EXECUTOR,
                sensitivity=Sensitivity.PUBLIC))
        finally:
            ledger.close()  # Windows: open DB blocks cleanup
    assert decision.primary is None


def test_providers_spec_corrupt_fields_sanitized():
    from friday.router.providers import (ModelSpec, ProviderSpec)
    model = ModelSpec(id="m", roles="executor", context=H,
                      modalities="text", tools="false", quality=float("nan"))
    view = model.to_dict()
    assert view["roles"] == ["executor"]
    assert view["modalities"] == ["text"]
    assert view["tools"] is False
    assert 0.0 <= view["quality"] <= 1.0
    assert 1 <= view["context"] <= 2 ** 24
    spec = ProviderSpec(id="p", name="P",
                        base_url="https://u:p@h.example/v1?k=1",
                        privacy="bogus", quirks="free_suffix_models",
                        models="m")
    view = spec.to_dict()
    assert "p@h" not in json.dumps(view)
    assert view["quirks"] == ["free_suffix_models"]
    assert view["models"] == []


def test_replace_models_string_does_not_wipe_catalogue():
    from friday.router.providers import ProviderRegistry
    registry = ProviderRegistry()
    before = len(registry.get("nvidia").models)
    registry.replace_models("nvidia", "not-a-list")
    assert len(registry.get("nvidia").models) == before


# ---------------- unbounded / string-as-iterable ----------------

def test_credentials_seed_generator_bounded():
    from friday.models.credentials import seed_vault_from_env
    consumed = [0]

    def gen():
        while consumed[0] < 5000:
            consumed[0] += 1
            yield f"KEY_{consumed[0]}"

    class Vault:
        def has(self, key):
            return "false"  # corrupt truthy must not skip seeding

        def set(self, key, value):
            pass

        def get(self, key):
            return None

    seed_vault_from_env(gen(), vault=Vault())
    assert consumed[0] <= 256


def test_planner_open_loopback_and_type_truncation():
    from friday.brain.planner import _safe_open_target, _type_steps
    assert _safe_open_target("http://127.0.0.1:11434/api") is False
    assert _safe_open_target("https://192.168.1.1/admin") is False
    assert _safe_open_target("https://example.com") is True
    steps = _type_steps("\n".join(f"line{i}" for i in range(150)))
    assert steps == []  # whole-or-nothing, never a partial type plan


def test_answer_verification_decimal_and_none_guards():
    from friday.router.answer_verification import (parse_number,
                                                   solve_arithmetic,
                                                   split_subtasks)
    assert parse_number("1e999") is None
    assert parse_number("1e-999") is None
    assert solve_arithmetic(
        "calculate " + "9" * 41 + " + 1") is None
    assert split_subtasks(123)[0].text == ""


def test_adapter_headers_injection_rejected():
    from friday.router.adapter import OpenAIAdapter
    from friday.router.providers import ProviderRegistry
    spec = ProviderRegistry().get("nvidia")
    adapter = OpenAIAdapter(
        spec, "https://integrate.api.nvidia.com/v1", lambda *a: None,
        lambda: {"X-Bad\r\nInjected: 1": "v",
                  "Authorization": "Bearer x",
                  "Host": "evil.example",
                  "Content-Length": "999"})
    headers = adapter._headers()
    assert not any("\r" in k or "\n" in k for k in headers)
    assert "Host" not in headers
    assert "Content-Length" not in headers


def test_service_explain_invalid_modalities_typed(tmp_path):
    from friday.profile.model import Profile
    from friday.router.service import RouterService

    class Broker:
        def reattach_if_present(self, *a):
            return None

    service = RouterService(Profile(settings={}), Broker(), tmp_path,
                            transport=lambda *a: None, settings={})
    with pytest.raises(ValueError):
        service.explain(modalities={"text": 1})
    with pytest.raises(ValueError):
        service.apply_settings(["not", "a", "dict"])
