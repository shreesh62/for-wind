"""Audit brainrouter37 holdouts: smallest-residual defects.

Fakes/static only; no network, PC, voice or real keys.
"""
import asyncio
import math

import pytest

SECRET = "sk-testsecretvalue1234567890"


def test_classifier_bool_confidence_not_perfect():
    from friday.router.classifier import (
        ClassificationResult, ComplexityLevel, RequestMode)
    r = ClassificationResult(RequestMode.JARVIS,
                             ComplexityLevel.SIMPLE_QUESTION, True)
    assert r.confidence == 0.0


def test_buddy_plugged_in_false_defers_and_huge_ram():
    from friday.router.buddy import (
        Presence, background_decision, local_model_caps)
    decision = background_decision(
        Presence(plugged_in=False, battery_percent=10))
    assert decision.defer is True
    assert decision.reasons == ["battery 10% below 30%"]
    caps = local_model_caps(ram_gb=1e308, budgets=object())
    assert caps.max_ram_mb == 10_000_000


def test_request_router_no_handler_and_oversized_not_executed():
    from friday.router.request_router import RequestRouter
    routed = RequestRouter().route("what is this?")
    assert routed.response == "No assistant handler is configured."
    assert routed.action_result is None
    called = []
    router = RequestRouter(
        friday_handler=lambda *a: called.append(a) or "done")
    result = router.route("open chrome " + "x" * 20001)
    assert called == []
    assert result.metadata.get("error") == "request_too_long"


def test_answer_verification_strict_and_truncation():
    from friday.router.answer_verification import (
        Verification, numbers_in, verify_answer)
    v = Verification("x", checked="false", verified="false",
                     corrected=1)
    assert v.checked is False and v.verified is False
    assert v.corrected is False
    assert numbers_in(123) == []
    assert numbers_in("9999999999999999999 crore") == []
    check = verify_answer("calculate 2 + 2", "4 " + "x" * 100001)
    assert check.verified is False and check.corrected is True


def test_answer_quote_negative_tax_and_finance_pct():
    from friday.router.answer_verification import solve
    assert solve("quote subtotal 1000 tax -100 total 900") is None
    sol = solve("income 50000, rent 10000, food 5000, "
                "save 150 percent")
    assert sol is not None
    assert "savings" not in sol.facts
    assert str(sol.facts["left"]) == "35000"


def test_models_router_credential_alias_and_metadata_resanitize():
    from friday.models.router import (
        ModelCapability, ModelInfo, ModelResponse, ModelRouter)

    class P:
        name = "fake"
        available = True
        models = [ModelInfo("fake", "m", [ModelCapability.REASONING])]

        async def complete(self, prompt, **kw):
            r = ModelResponse("ok", "m", "fake")
            r.metadata = {"api_key": SECRET}
            r.cached = "false"
            return r

    router = ModelRouter()
    router.register_provider(P())
    with pytest.raises(ValueError):
        asyncio.run(router.complete("hi", auth_token=SECRET))
    resp = asyncio.run(router.complete("hi"))
    assert SECRET not in str(resp.metadata)
    assert resp.cached is False


def test_models_router_oversized_response_not_truncated_success():
    from friday.models.router import (
        ModelCapability, ModelInfo, ModelResponse, ModelRouter)

    class P:
        name = "fake"
        available = True
        models = [ModelInfo("fake", "m", [ModelCapability.REASONING])]

        async def complete(self, prompt, **kw):
            return ModelResponse("x" * 1_000_001, "m", "fake")

    router = ModelRouter()
    router.register_provider(P())
    with pytest.raises(RuntimeError):
        asyncio.run(router.complete("hi"))


def test_nvidia_config_repr_and_unverified_default_model():
    from friday.models.providers import nvidia_provider as nv
    cfg = nv.NvidiaConfig(api_key=SECRET,
                          default_model="paid/unknown-model")
    assert SECRET not in repr(cfg)
    provider = nv.NvidiaProvider(cfg)
    provider._available = True
    with pytest.raises(RuntimeError):
        asyncio.run(provider.complete("hi", sensitivity="public"))


def test_nvidia_image_url_userinfo_and_svg_data_rejected():
    from friday.models.providers import nvidia_provider as nv
    provider = nv.NvidiaProvider(nv.NvidiaConfig(api_key=SECRET))
    provider._available = True
    for url in ("https://user:pass@example.com/x.png",
                "data:image/svg+xml;base64,PHN2Zz4="):
        with pytest.raises(ValueError):
            asyncio.run(provider.complete(
                "hi", sensitivity="public", image_url=url))


def test_agents_checkpoint_missing_and_goal_mismatch(tmp_path):
    from friday.brain.agents import AgentRuntime, CheckpointStore
    store = CheckpointStore(tmp_path)
    with pytest.raises(ValueError):
        store.checkpoint("missing", "plan", {})

    async def planner(goal):
        return {"steps": []}

    async def executor(plan):
        return {"ok": True, "steps": []}

    runtime = AgentRuntime(tmp_path, planner=planner,
                           executor=executor)
    first = asyncio.run(runtime.run_goal("first goal", task_id="t1"))
    assert first["status"] == "done"
    second = asyncio.run(runtime.run_goal("other goal", task_id="t1"))
    assert second["status"] == "stranded"
    assert second["verified"] is False


def test_memory_secret_key_aliases(tmp_path):
    from friday.brain.memory import ProfileMemory
    mem = ProfileMemory(tmp_path)
    for key in ("apikey", "authToken", "myPassword", "bearer"):
        with pytest.raises(ValueError):
            mem.set_preference(key, "plainvalue123")


def test_classify_privacy_long_goal_personal():
    from friday.brain.providers import PrivacyClass, classify_privacy
    goal = "research history of Rome " + "x" * 9000 + " my email inbox"
    assert classify_privacy(goal) is PrivacyClass.PERSONAL


def test_planner_open_target_numeric_loopback_and_exe_dot():
    from friday.brain.planner import _safe_open_target
    for target in ("https://2130706433/admin",
                   "https://0177.0.0.1/admin",
                   "https://0x7f000001/admin",
                   "https:example.com",
                   "C:\\tmp\\evil.exe.",
                   "https://%6cocalhost/admin"):
        assert _safe_open_target(target) is False, target
    assert _safe_open_target("https://example.com") is True


def test_service_corrupt_presence_and_store_key_reset(tmp_path):
    from friday.profile.model import Profile
    from friday.router.service import RouterService

    class Broker:
        def reattach_if_present(self, *a):
            return None

    svc = RouterService(Profile(settings={}), Broker(), tmp_path,
                        transport=lambda *a: None, settings={})
    # corrupt presence on a keyless spec must not read available
    for spec in svc.registry.all():
        if not spec.needs_key and not spec.id.startswith("local-"):
            svc.vault.local_present[spec.id] = "false"
            view = [v for v in svc.providers_view()
                    if v["id"] == spec.id][0]
            assert view["local_present"] is None
            assert view["chat_available"] is False
            break
    state = svc.route_state(role=SECRET, sensitivity=SECRET)
    assert SECRET not in str(state)


def test_credentials_seed_generator_failure():
    from friday.models.credentials import seed_vault_from_env

    def gen():
        yield "SOME_KEY_X"
        raise RuntimeError(SECRET)

    class Vault:
        def has(self, k):
            return False

        def set(self, k, v):
            pass

        def get(self, k):
            return None

    assert seed_vault_from_env(gen(), vault=Vault()) == 0


def test_adapter_sse_malformed_not_clean_and_stream_error_redacted():
    from friday.router.adapter import StreamError, parse_sse_lines
    with pytest.raises(StreamError):
        list(parse_sse_lines(
            ['data: {"choices":[{"delta":{"content":"hi"}}]}',
             "data: {truncated", "data: [DONE]"]))
    err = StreamError(f"failed {SECRET}", status="429",
                      headers={"Authorization": f"Bearer {SECRET}"})
    assert SECRET not in err.detail
    assert err.status == 0
    assert "Authorization" not in err.headers


def test_quota_health_and_breaker_sanitize():
    from friday.router.quota import Breaker, Health
    h = Health(success_ewma=5.0, updated_at="bogus")
    h.observe(ok=True, latency_s=1.0, error_kind={"k": SECRET})
    assert h.success_ewma == 1.0
    assert h.last_error_kind == ""
    b = Breaker(disabled_reason=SECRET, consecutive_failures=10 ** 20)
    b._sanitize()
    assert b.disabled_reason == ""
    assert b.consecutive_failures == 10 ** 9


def test_lifecycle_diff_and_canary_to_dict_sanitize():
    from friday.router.lifecycle import CanaryResult, CatalogueDiff
    d = CatalogueDiff(SECRET, added="notalist", removed=[SECRET])
    assert d.changed is True  # sanitised rows still count as a change
    assert SECRET not in str(d.to_dict())
    c = CanaryResult(SECRET, "m", "bogus", "1", True, "false",
                     math.inf, 5.0)
    view = c.to_dict()
    assert view["tool_valid"] is False
    assert view["score"] == 1.0
    assert view["ok"] is False
    assert SECRET not in str(view)
    assert view["role"] == ""


def test_routing_to_dict_strict_bool_and_redaction():
    from friday.router.routing import (
        Candidate, ExecuteResult, RouteDecision)
    cand = Candidate("p", "m", math.nan, reasons=[SECRET])
    assert cand.to_dict()["score"] == 0.0
    dec = RouteDecision(bypass="false", deadline_s=math.inf)
    assert dec.ok is False
    assert dec.to_dict()["bypass"] is False
    res = ExecuteResult(ok="false", verified="false",
                        detail=f"see {SECRET}",
                        tool_calls=[{"api_key": SECRET}])
    view = res.to_dict()
    assert view["ok"] is False and view["verified"] is False
    assert SECRET not in str(view)


def test_quota_spec_strict():
    from friday.router.providers import QuotaSpec
    q = QuotaSpec(rpm=-5, failed_counts="false",
                  concurrency=math.nan, reset_tz=123)
    assert q.rpm == -1
    assert q.failed_counts is False
    assert q.concurrency == 2
    assert q.reset_tz == "UTC"


def test_scheduler_job_to_dict_bounds():
    from friday.brain.scheduler import Job
    job = Job(goal="x", weekday=99, month_day=99,
              interval_seconds=10 ** 20, run_at=1e308)
    view = job.to_dict()
    assert view["weekday"] is None
    assert view["month_day"] is None
    assert view["interval_seconds"] is None
    assert view["run_at"] is None
