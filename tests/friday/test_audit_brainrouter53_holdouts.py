"""Audit-fixes53 brainrouter holdouts. Fakes/static only."""
import asyncio
import time

import pytest

SECRET = "nvapi-" + "B" * 40


def test_agents_canonical_verdict_and_benign_pins():
    from friday.brain.agents import AgentRuntime
    v = AgentRuntime._default_verify
    for result in (
            {"ok": True, "status": "ｆａｉｌｅｄ"},
            {"ok": True, "status": "notCompleted"},
            {"ok": True, "landedUnknown": True},
            {"ok": True, "errorCode": 500},
            {"ok": True, "isFailed": True},
            {"ok": True, "success": True, "Success": False},
            {"ok": True, "steps": [
                {"ok": True, "status": "inProgress"}]}):
        assert v({}, result) is False, result
    assert v({}, {"ok": True, "error_free": True, "done": 1,
                  "success": "yes", "error_code": 0,
                  "author": "someone",
                  "verification_status": "verified"}) is True


def test_request_router_and_scheduler_canonical_verdict(tmp_path):
    from friday.router.classifier import (
        ClassificationResult, ComplexityLevel, RequestMode)
    from friday.router.request_router import RequestRouter
    cls = ClassificationResult(
        RequestMode.FRIDAY, ComplexityLevel.SIMPLE_ACTION, 0.9)
    for result in ({"ok": True, "status": "inProgress",
                    "message": "x"},
                   {"ok": True, "landedUnknown": True,
                    "message": "x"}):
        out = RequestRouter(
            friday_handler=lambda t, c, l, r=result: r
        )._handle_friday("x", {}, cls)
        assert out.metadata.get("error") == "action_failed"
    benign = RequestRouter(
        friday_handler=lambda t, c, l: {
            "ok": True, "done": 1, "success": "yes",
            "error_code": 0, "message": "done"}
    )._handle_friday("x", {}, cls)
    assert "error" not in benign.metadata

    from friday.brain.scheduler import Job, Scheduler

    class Gate:
        def check(self, toggle, action):
            class D:
                allowed = True
                needs_approval = False
                reason = ""
            return D()

    for outcome, expected in (
            ({"status": "done", "landedUnknown": True}, "error"),
            ({"status": "done", "errorCode": 500}, "error"),
            ({"status": "ｄｏｎｅ", "done": 1,
              "success": "yes", "error_code": 0}, "done")):
        sched = Scheduler(tmp_path, Gate(),
                          runner=lambda job, o=outcome: o)
        sched.create(Job(
            goal=f"goal {outcome}", kind="once",
            run_at=time.time() - 10))
        assert sched.run_due()[0]["status"] == expected, outcome
        sched.close()


def test_buddy_qos_benign_and_canonical_failure():
    from friday.router.buddy import DeferDecision, WindowsQoS
    for detail in ("error_free", "error-free applied",
                   "no error", "not failed"):
        ok, _ = WindowsQoS(
            backend=lambda n, *a, d=detail: (True, d)
        ).set_background_ecoqos()
        assert ok is True, detail
    for detail in ("​failed", "ｆａｉｌｅｄ",
                   "applied with error", "cancelled"):
        ok, _ = WindowsQoS(
            backend=lambda n, *a, d=detail: (True, d)
        ).set_background_ecoqos()
        assert ok is False, detail
    assert DeferDecision(
        False, (x for x in ["thermal"])).to_dict()["defer"] is True
    # Pinned frozen semantics: bare-string reasons is corrupt.
    assert DeferDecision(False, "thermal").to_dict() == {
        "defer": False, "reasons": []}


def test_privacy_classifier_evasions_and_benign():
    from friday.brain.providers import PrivacyClass, classify_privacy
    for goal in ("how do I find my phone number",
                 "how do I check my home address",
                 "research 9 8 7 6 5 4 3 2 1 0",
                 "research 98765.43210"):
        assert classify_privacy(goal) is PrivacyClass.PERSONAL, goal
    assert classify_privacy(
        "how do I write an email") is PrivacyClass.PUBLIC


def test_provider_slot_repr_and_brain_quota_alias(tmp_path):
    from friday.brain.providers import ProviderSlot, QuotaLedger
    assert SECRET not in repr(
        ProviderSlot("personal", "x", model=SECRET))
    ledger = QuotaLedger(tmp_path)
    ledger.record("OPENROUTER")
    assert ledger.used_today("openrouter") == 1
    assert ledger.used_today("ｏｐｅｎｒｏｕｔｅｒ") == 1


def _provider(name="nvidia", model="m", response=None):
    from friday.models.router import (
        ModelCapability, ModelInfo, ModelResponse)

    class P:
        available = True

        def __init__(self):
            self.name = name
            self.models = [ModelInfo(
                provider=name, model_id=model,
                capabilities=[ModelCapability.REASONING])]
            self.calls = 0

        async def complete(self, prompt, **kwargs):
            self.calls += 1
            return response or ModelResponse(
                text="hi", model_used=model, provider=name)
    return P()


def test_models_router_option_variants_and_duplicate_provider():
    from friday.models.router import ModelRouter
    for kwargs in ({"dataCollection": "allow"},
                   {"ｓｅｎｓｉｔｉｖｉｔｙ": "personal"},
                   {"secretKey": SECRET},
                   {"tokenValue": SECRET},
                   {"xAuth": SECRET}):
        provider = _provider()
        router = ModelRouter()
        router.register_provider(provider)
        with pytest.raises((ValueError, RuntimeError)):
            asyncio.run(router.complete("hello", **kwargs))
        assert provider.calls == 0, kwargs
    router = ModelRouter()
    for name in ("openrouter", "open-router",
                 "ｏｐｅｎｒｏｕｔｅｒ"):
        router.register_provider(_provider(name=name))
    assert len(router.get_available_providers()) == 1


def test_models_router_canonical_failure_and_benign():
    from friday.models.router import (
        ModelResponse, ModelRouter, UsageRecord)
    assert UsageRecord(
        1, "p", "m", "c", success=True,
        error="error_free").success is True
    assert UsageRecord(
        1, "p", "m", "c", success=True, error=0).success is True
    for meta in ({"landedUnknown": True}, {"errorCode": 500},
                 {"status": "notCompleted"}):
        router = ModelRouter()
        router.register_provider(_provider(response=ModelResponse(
            text="hi", model_used="m", provider="nvidia",
            metadata=meta)))
        with pytest.raises(RuntimeError):
            asyncio.run(router.complete("hello"))
    router = ModelRouter()
    router.register_provider(_provider(response=ModelResponse(
        text="hi", model_used="m", provider="nvidia",
        metadata={"done": 1, "success": "yes", "error_code": 0,
                  "error_free": True, "author": "someone",
                  "verification_status": "verified"})))
    assert asyncio.run(router.complete("hello")).text == "hi"


def test_adapter_redact_variants_and_benign():
    from friday.router.adapter import ChatResult, redact
    for text in (f"xApiKey={SECRET}", f"tokenValue={SECRET}",
                 f"api​key={SECRET}"):
        assert SECRET not in redact(text), text
    assert redact("author=someone") == "author=someone"
    assert redact(
        "verification_status=verified"
    ) == "verification_status=verified"
    assert ChatResult(
        ok=True, status=200, text="hi",
        detail="error_free").ok is True
    assert ChatResult(
        ok=True, status=200, text="hi",
        detail="​failed").ok is False


def test_adapter_sse_finish_reason_variant():
    from friday.router.adapter import StreamError, parse_sse_lines
    with pytest.raises(StreamError):
        list(parse_sse_lines([
            'data: {"choices":[{"index":0,'
            '"finishReason":"length",'
            '"delta":{"content":"hi"}}]}',
            "data: [DONE]"]))


def test_vault_catalogue_canonical_signals():
    from friday.router.vault import (
        _catalogue_page, _catalogue_rows, _row_free_status)
    assert _catalogue_rows(
        {"data": [{"id": "m"}], "status": "ｆａｉｌｅｄ"}) is None
    page = _catalogue_page(
        {"data": [{"id": "m"}], "hasMorePages": True}, {})
    assert page["has_more"] is True
    assert page["continuation"] is None  # incomplete, not complete
    page = _catalogue_page(
        {"data": [{"id": "m"}], "truncated": True}, {})
    assert page["has_more"] is True
    assert _row_free_status(
        {"id": "m:free", "isFree": False}, "m:free") is False
    assert _row_free_status(
        {"id": "m:free", "paid": True}, "m:free") is False


def test_lifecycle_canary_diff_headers():
    from friday.router.lifecycle import (
        CanaryResult, diff_catalogue, parse_deprecation_headers)
    from friday.router.providers import Role
    assert CanaryResult(
        "p", "m", Role.ANSWER, 1, 1, True, 0.1, 1.0,
        incomplete="false").ok is False
    assert CanaryResult(
        "p", "m", Role.ANSWER, 1, 1, True, 0.1, 1.0).ok is True
    diff = diff_catalogue("p", ["a", "b"],
                          (x for x in ["a", "b"]))
    assert diff.removed == [] and diff.added == []
    assert parse_deprecation_headers(
        {"ｓｕｎｓｅｔ": "@1893456000"})["sunset_at"] == 1893456000
    # Conflicting duplicate sunset is ambiguous, neither wins.
    assert parse_deprecation_headers(
        {"Sunset": "@1893456000",
         "sunset": "@4102444800"})["sunset_at"] is None


def test_quota_breaker_health_alias(tmp_path):
    from friday.router.quota import Breaker, Health, HealthStore
    for reason in ("ｒｅｔｉｒｅｄ", "keyInvalid",
                   "rateLimited", "retired​"):
        breaker = Breaker(state="open", disabled_reason=reason)
        assert breaker.allows()[0] is False, reason
    health = Health()
    health.observe(ok=True, latency_s=0.1, error_kind="error_free")
    assert health.success_ewma == 1.0
    health = Health()
    health.observe(ok=True, latency_s=0.1,
                   error_kind=f"api_key={SECRET}")
    assert SECRET not in str(health.to_dict())
    store = HealthStore()
    store.breaker("OpenRouter", "m").on_failure("retired")
    assert store.breaker("openrouter", "m").allows()[0] is False
    assert store.breaker(
        "ｏｐｅｎｒｏｕｔｅｒ", "m").allows()[0] is False


def test_providers_template_custom_and_row_variants():
    from friday.router.providers import (
        ProviderRegistry, row_chat_available,
        valid_template_value)
    assert valid_template_value("abc\n") is False
    assert valid_template_value("abc-1") is True
    registry = ProviderRegistry(settings={
        "ｇｒｏｑ.api_key": "x",
        "router.allowPersonalNvidia": True,
        "pin": " ｇｒｏｑ/model"})
    assert registry.settings == {}
    spec = registry.add_custom({
        "id": "trainx", "base_url": "https://example.com/v1",
        "privacy": "personal-ok", "trainsOnData": True,
        "models": [{"id": "m", "roles": ["executor"]}]})
    assert spec.trains_on_data is True
    assert registry.privacy_allows("trainx", "personal") is False
    assert registry.privacy_allows("nope", "personal") is False
    assert row_chat_available({
        "id": "x", "chatAvailable": False,
        "models": [{"roles": ["executor"]}]}) is False


def test_credentials_format_chars_and_checkpoint_dupes(tmp_path):
    from friday.brain.agents import CheckpointStore
    from friday.models.credentials import _clean_value
    assert _clean_value("abc​def123456") == ""
    assert _clean_value("abcdef123456") == "abcdef123456"
    store = CheckpointStore(tmp_path)
    ref = store.create("goal")
    store._conn.execute(
        "UPDATE agent_tasks SET state=? WHERE id=?",
        ('{"verified":false,"verified":true,"k":"'
         + SECRET + '"}', ref))
    store._conn.commit()
    state = store.get(ref)["state"]
    assert "_corrupt_state" in state
    assert SECRET not in str(state)


def test_routing_and_answer_benign_canonical():
    from friday.router.answer_verification import verify_answer
    from friday.router.routing import ExecuteResult
    assert ExecuteResult(
        ok=True, text="hi", detail="error_free").to_dict()["ok"]
    assert not ExecuteResult(
        ok=True, text="hi", detail="​failed").to_dict()["ok"]
    assert not ExecuteResult(
        ok=True, text="hi", detail="notCompleted").to_dict()["ok"]
    result = verify_answer(
        "compare phones",
        "Your ｂｕｄｇｅｔ is 25000 rupees for this phone.")
    assert result.corrected is True


def test_nvidia_sensitivity_variant_refused():
    from friday.models.providers.nvidia_provider import NvidiaProvider
    provider = NvidiaProvider.__new__(NvidiaProvider)
    with pytest.raises(RuntimeError):
        asyncio.run(provider.complete(
            "hello", **{"ｓｅｎｓｉｔｉｖｉｔｙ": "personal"}))
