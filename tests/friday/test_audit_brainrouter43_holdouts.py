"""Audit-fixes43 brainrouter holdouts. Fakes/static only."""
import asyncio
import time

import pytest


def test_buddy_corrupt_presence_defers_but_false_string_clears():
    from friday.router.buddy import (
        DeferDecision, Presence, background_decision)
    base = dict(user_cpu_percent=1, user_input_recent_s=999)
    assert background_decision(Presence(
        thermal_throttling="false", fullscreen_app="false",
        meeting_or_mic="false", **base)).defer is False
    for kwargs in ({"thermal_throttling": "true"},
                   {"thermal_throttling": 1},
                   {"fullscreen_app": "yes"},
                   {"meeting_or_mic": None},
                   {"on_battery": "true", "plugged_in": "false",
                    "battery_percent": 5},
                   {"plugged_in": "false", "battery_percent": 5}):
        assert background_decision(
            Presence(**{**base, **kwargs})).defer is True, kwargs
    assert DeferDecision(False, ["x", "x"]).to_dict() == {
        "defer": True, "reasons": ["x"]}
    assert DeferDecision(True, []).to_dict()["reasons"]


def test_request_router_explicit_failure_forms():
    from friday.router.classifier import (
        ClassificationResult, ComplexityLevel, RequestMode)
    from friday.router.request_router import RequestRouter

    def route(result):
        router = RequestRouter(
            friday_handler=lambda text, ctx, cx: result)
        cls = ClassificationResult(
            mode=RequestMode.FRIDAY,
            complexity=ComplexityLevel.SIMPLE_ACTION, confidence=0.9)
        return router._handle_friday("do it", {}, cls)

    for result in ({"message": "done", "ok": True,
                    "error": {"code": 1}},
                   {"message": "done", "ok": True, "error": 1},
                   {"message": "done", "ok": True,
                    "status": "unknown"},
                   {"message": "done", "ok": True,
                    "status": "landed_unknown"},
                   {"message": "done", "ok": True,
                    "failed": "true"},
                   {"message": "done", "ok": True,
                    "truncated": 1},
                   {"message": "done", "ok": True,
                    "success": False}):
        out = route(result)
        assert out.metadata.get("error") == "action_failed", result
        assert out.response == "Action failed."
    assert route({"message": "", "ok": True}).response == \
        "Action completed."
    jarvis = RequestRouter(jarvis_handler=lambda text, ctx: " ")
    cls = ClassificationResult(
        mode=RequestMode.JARVIS,
        complexity=ComplexityLevel.SIMPLE_QUESTION, confidence=0.9)
    assert "error" in jarvis._handle_jarvis("hi", {}, cls).response


def test_classifier_duplicate_intents_and_string_confidence():
    from friday.router.classifier import (
        ClassificationResult, ComplexityLevel, RequestMode)
    result = ClassificationResult(
        mode=RequestMode.JARVIS,
        complexity=ComplexityLevel.SIMPLE_QUESTION,
        confidence="0.9",
        detected_intents=["open", "open", " Open "])
    assert result.confidence == 0.0
    assert result.detected_intents == ["open"]


def test_credentials_key_newline_and_value_whitespace():
    from friday.models.credentials import _clean_value, _valid_key
    assert _valid_key("API_KEY\n") is False
    assert _valid_key("API_KEY") is True
    assert _clean_value("abc def123") == ""
    assert _clean_value("abcdef123") == "abcdef123"


def test_nvidia_root_host_personal_hard_block_and_trains_mutation():
    from friday.router.providers import (
        PrivacyClass, ProviderRegistry, Sensitivity)
    registry = ProviderRegistry(settings={})
    spec = registry.add_custom({
        "id": "mynv", "base_url": "https://nvidia.com/v1",
        "privacy": "personal-ok", "trains_on_data": False,
        "models": [{"id": "m1", "roles": ["executor"]}]})
    assert spec.privacy is PrivacyClass.PUBLIC_ONLY
    assert spec.trains_on_data is True
    assert registry.privacy_allows(
        "mynv", Sensitivity.PERSONAL) is False
    registry2 = ProviderRegistry(settings={})
    spec2 = registry2.add_custom({
        "id": "cloudx", "base_url": "https://example.com/v1",
        "privacy": "personal-ok", "trains_on_data": False,
        "models": [{"id": "m1", "roles": ["executor"]}]})
    assert registry2.privacy_allows(
        "cloudx", Sensitivity.PERSONAL) is True
    object.__setattr__(spec2, "trains_on_data", "true")
    assert registry2.privacy_allows(
        "cloudx", Sensitivity.PERSONAL) is False


def test_openrouter_hard_quirks_survive_cap():
    from friday.router.providers import ProviderRegistry
    registry = ProviderRegistry(settings={})
    spec = registry.add_custom({
        "id": "orx", "base_url": "https://openrouter.ai/api/v1",
        "quirks": [f"q{i}" for i in range(32)],
        "models": [{"id": "m:free", "roles": ["executor"],
                    "deny_compatible": True}]})
    assert "free_suffix_models" in spec.quirks
    assert "data_collection_deny" in spec.quirks
    assert len(spec.quirks) <= 32


def _adapter(spec, base_url, handler):
    from friday.router.adapter import OpenAIAdapter
    return OpenAIAdapter(spec, base_url, handler,
                           headers_fn=lambda: {
                               "Authorization": "Bearer test"})


def test_embeddings_mutated_host_free_and_deny():
    from friday.router.adapter import TransportResponse
    from friday.router.providers import (
        ModelSpec, ProviderSpec, Role)
    calls = []

    def handler(method, url, headers, payload, timeout):
        calls.append((url, payload))
        return TransportResponse(200, {}, {"data": [
            {"index": 0, "embedding": [0.1]}]}, "")

    spec = ProviderSpec(
        id="local-x", name="local", base_url="http://127.0.0.1:11434/v1",
        needs_key=False,
        models=(ModelSpec(id="paid-model", roles=(Role.EMBEDDINGS,)),))
    adapter = _adapter(spec, "http://127.0.0.1:11434/v1", handler)
    adapter.base_url = "https://openrouter.ai/api/v1"
    with pytest.raises(ValueError):
        adapter.embeddings("paid-model", ["personal text"])
    assert calls == []


def test_adapter_corrupt_finish_refusal_and_invalid_tool_call():
    from friday.router.adapter import TransportResponse, _parse_chat

    def parse(message, finish="stop"):
        return _parse_chat(TransportResponse(200, {}, {
            "choices": [{"message": message,
                         "finish_reason": finish}]}, ""), [])

    for finish in (False, 0, ["length"], {"x": 1}, ""):
        assert parse({"content": "hi"}, finish).ok is False
    assert parse({"content": "hi", "refusal": "no"}).ok is False
    result = parse({"content": "hi", "tool_calls": [
        {"function": {"name": "delete", "arguments": "{bad"}}]})
    assert result.ok is False
    assert result.tool_calls == []
    assert result.tool_json_valid is False
    multi = _parse_chat(TransportResponse(200, {}, {"choices": [
        {"message": {"content": "a"}, "finish_reason": "stop"},
        {"message": {"content": "b"}, "finish_reason": "stop"}]},
        ""), [])
    assert multi.ok is False


def test_sse_malformed_shapes_not_complete():
    from friday.router.adapter import StreamError, parse_sse_lines
    bad_streams = [
        ['data: {"choices":"nope"}', "data: [DONE]"],
        ['data: {"choices":[{"delta":{"content":"hi"},'
         '"finish_reason":"abort"}]}', "data: [DONE]"],
        ['data: {"choices":[{"delta":{"content":"hi"}},'
         '{"delta":{"content":"hi"}}]}', "data: [DONE]"],
        ['data: {"choices":[{"delta":{"content":123}}]}',
         "data: [DONE]"],
        ['data: {"choices":[{"delta":{"refusal":"no"}}]}',
         "data: [DONE]"],
    ]
    for lines in bad_streams:
        with pytest.raises(StreamError):
            list(parse_sse_lines(lines))
    assert list(parse_sse_lines([
        'data: {"choices":[{"delta":{"content":"hi"}}]}',
        "data: [DONE]"])) == ["hi"]


def test_adapter_redact_variants_and_learned_quirks_dedupe():
    from friday.router.adapter import (
        TransportResponse, redact)
    for text, secret in (("apikey=abc123456", "abc123456"),
                         ("api-key: abc123456", "abc123456"),
                         ("otp=123456", "123456"),
                         ("pin: 4321", "4321"),
                         ("refresh_token='tok123456'", "tok123456")):
        assert secret not in redact(text), text
    from friday.router.providers import (
        ModelSpec, ProviderSpec, Role)
    spec = ProviderSpec(
        id="cloudx", name="x", base_url="https://example.com/v1",
        quirks=("reasoning_effort_per_model",),
        models=(ModelSpec(id="m1", roles=(Role.EXECUTOR,)),))

    def handler(method, url, headers, payload, timeout):
        if "reasoning_effort" in payload:
            return TransportResponse(400, {}, {"error": {
                "message": "unsupported parameter reasoning_effort"}},
                "")
        return TransportResponse(200, {}, {"choices": [{
            "message": {"content": "hi"},
            "finish_reason": "stop"}]}, "")

    adapter = _adapter(spec, "https://example.com/v1", handler)
    for _ in range(3):
        assert adapter.chat(
            "m1", [{"role": "user", "content": "hi"}],
            reasoning="high").ok
    assert adapter.learned_quirks == ["strip:reasoning_effort"]


def test_routing_sanitize_contradictions_and_headers():
    from friday.router.adapter import ChatResult
    from friday.router.routing import _sanitize_chat_result
    for result in (ChatResult(ok=True, status=500, text="hi"),
                   ChatResult(ok=True, status=200, text="hi",
                              error_kind="retired"),
                   ChatResult(ok=True, status=200,
                              text="x" * 1000001),
                   ChatResult(ok=True, status=200, text="hi",
                              tool_json_valid=False)):
        assert _sanitize_chat_result(result).ok is False
    result = _sanitize_chat_result(ChatResult(
        ok=True, status=200, text="hi",
        headers={"api-key": "bare123", "Authorization ": "Bearer x",
                 "x-retry": "1"}))
    assert result.ok is True
    assert set(result.headers) == {"x-retry"}


def test_routing_data_answer_explicit_failure(monkeypatch):
    import friday.abilities.adapters as adapters
    from friday.router.routing import ModelRouter
    monkeypatch.setattr(
        adapters, "chat_data_answer",
        lambda q, roots: {"ok": False, "text": "total 42",
                          "engine": "x", "error": "bad"})
    router = ModelRouter.__new__(ModelRouter)
    router.data_roots = []
    result = router._data_answer("total?")
    assert result.ok is False
    assert "42" not in result.text


def test_row_availability_config_error_and_corrupt_flag():
    from friday.router.providers import (
        row_chat_available, row_keyed_chat)
    row = {"id": "cloud", "config_error": {"code": "x"},
           "ready": False, "chat_available": True,
           "models": [{"roles": ["executor"]}],
           "key": {"saved": True}}
    assert row_chat_available(row) is False
    assert row_keyed_chat(row) is False
    row2 = {"id": "cloud", "chat_available": "false",
            "models": [{"roles": ["executor"]}],
            "key": {"saved": True}}
    assert row_chat_available(row2) is False
    assert row_keyed_chat(row2) is False
    row3 = {"id": "cloud", "models": [{"roles": 123}],
            "key": {"saved": True}}
    assert row_chat_available(row3) is False


def test_quota_failed_counts_corrupt_and_breaker_reason_variant(
        tmp_path):
    from friday.router.providers import (
        ProviderSpec, QuotaSpec, Role)
    from friday.router.quota import Breaker, QuotaLedger
    ledger = QuotaLedger(tmp_path)
    spec = ProviderSpec(
        id="p", name="p", base_url="https://example.com/v1",
        quota=QuotaSpec(rpd=10, failed_counts=True))
    object.__setattr__(spec.quota, "failed_counts", "true")
    ledger.record(spec, "m", Role.EXECUTOR, ok=False)
    assert ledger.used_today(spec) == 1
    now = time.time()
    breaker = Breaker(state="open", opened_at=now,
                      disabled_reason="RETIRED", disabled_until=0)
    allowed, reason = breaker.peek(now)
    assert allowed is False and reason == "retired"
    breaker2 = Breaker(state="closed",
                       disabled_reason="key-invalid",
                       disabled_until=0)
    assert breaker2.peek(now)[0] is False


def test_lifecycle_successor_query_and_canary_vacuous():
    from friday.router.lifecycle import (
        GoldenTask, parse_deprecation_headers, run_canary)
    from friday.router.providers import Role
    headers = parse_deprecation_headers({"Link":
        '<https://example.com/new?api_key=abc123456>; '
        'rel="successor-version"'})
    assert "abc123456" not in headers["successor"]
    assert "?" not in headers["successor"]
    task = GoldenTask(Role.EXECUTOR, "t", "prompt",
                      expect_contains=(), expect_tool="")
    result = run_canary("p", "m", Role.EXECUTOR,
                        lambda t: ("anything", "", True, 0.1),
                        tasks=[task, task])
    assert result.total == 1
    assert result.passed == 0


def test_classify_privacy_obfuscation_grouped_digits_howto():
    from friday.brain.providers import PrivacyClass, classify_privacy
    assert classify_privacy(
        "how do I check my em\u200bail inbox latest message"
    ) is PrivacyClass.PERSONAL
    assert classify_privacy(
        "how do I read my email inbox and tell me the latest "
        "message") is PrivacyClass.PERSONAL
    assert classify_privacy(
        "research this number 98765 43210") is PrivacyClass.PERSONAL
    assert classify_privacy(
        "how do I write an email") is PrivacyClass.PUBLIC


def test_agents_verify_explicit_failure_forms():
    from friday.brain.agents import AgentRuntime
    for result in ({"ok": True, "status": "unknown"},
                   {"ok": True, "error": {"x": 1}},
                   {"ok": True, "failed": "true"},
                   {"ok": True, "success": False},
                   {"ok": True, "steps": [
                       {"ok": True, "error": "boom"}]}):
        assert AgentRuntime._default_verify({}, result) is False
    assert AgentRuntime._default_verify(
        {}, {"ok": True, "steps": [
            {"ok": False, "optional": True}]}) is True


def test_scheduler_corrupt_outcome_flags(tmp_path):
    from friday.brain.scheduler import Job, Scheduler

    class Gate:
        def check(self, toggle, action):
            class D:
                allowed = True
                needs_approval = False
                reason = ""
            return D()

    for outcome in ({"status": "done", "landed_unknown": "true"},
                    {"status": "done", "failed": "true"},
                    {"status": "done", "error": {"x": 1}},
                    {"status": "success", "truncated": 1}):
        sched = Scheduler(tmp_path, Gate(),
                          runner=lambda job, o=outcome: o)
        job = sched.create(Job(goal=f"goal {outcome}",
                               kind="once",
                               run_at=time.time() - 10))
        result = sched.run_due()[0]
        assert result["status"] == "error", outcome
        assert sched.get(job.id).last_status != "done"
        sched.close()


def test_memory_preference_secret_key_variants(tmp_path):
    from friday.brain.memory import ProfileMemory
    memory = ProfileMemory(tmp_path)
    for key in ("token123", "auth", "p@ssword", "cookie2"):
        with pytest.raises(ValueError):
            memory.set_preference(key, "somevalue123")
    memory.set_preference("author_name", "someone")
    memory.set_preference("tokenizer_model", "bert")
    memory.close()


def test_plan_to_dict_mutated_oversized_not_partial():
    from friday.brain.planner import Plan
    from friday.human.routines import RoutineStep
    plan = Plan("goal", "browser",
                [RoutineStep("open", "brave")], "model")
    plan.steps = [RoutineStep("open", "brave")] * 65
    plan.needs_model = False
    out = plan.to_dict()
    assert out["steps"] == []
    assert out["needs_model"] is True


def test_models_router_substitution_and_duplicate_models():
    from friday.models.router import (
        ModelCapability, ModelInfo, ModelResponse, ModelRouter)

    class Fake:
        name = "prov"
        available = True
        models = [ModelInfo(
            provider="prov", model_id="m1",
            capabilities=[ModelCapability.REASONING])] * 2

        async def complete(self, prompt, **kwargs):
            return ModelResponse(text="hi", model_used="other",
                                 provider="other")

    router = ModelRouter()
    router.register_provider(Fake())
    assert len(router.get_models_for_capability(
        ModelCapability.REASONING)) == 1
    with pytest.raises(RuntimeError):
        asyncio.run(router.complete(
            "hello", provider="prov", model="m1",
            sensitivity="public"))


def test_answer_verification_duplicate_evidence():
    from friday.router.answer_verification import verify_answer
    question = ("income 50000, rent 20000, food 5000, "
                "how much left?")
    assert verify_answer(question, "It is 25,000.").verified \
        is False
    question2 = "quote subtotal 1000 tax 100 total?"
    assert verify_answer(
        question2,
        "Total is 1,100. Actually total is 9,999.").verified \
        is False


def test_split_subtasks_no_dropped_text():
    from friday.router.answer_verification import split_subtasks
    text = ("Plan a trip to Goa with flights and hotels for "
            "five days in December please. "
            "Also remember the blue folder. "
            "Compare phones and laptops for shopping under a "
            "tight budget this week please.")
    parts = split_subtasks(text)
    joined = " ".join(p.text for p in parts)
    assert "blue folder" in joined
