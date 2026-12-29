"""Audit-fixes50 brainrouter holdouts. Fakes only, synthetic secrets."""
import asyncio

import pytest

SECRET = "sk-live-1234567890abcdef"


def test_classifier_punctuation_question_tail_and_wake_unicode():
    from friday.router.classifier import (
        ComplexityLevel, RequestClassifier, RequestMode)
    c = RequestClassifier()
    r = c.classify("open, chrome!")
    assert r.mode is RequestMode.FRIDAY
    assert r.complexity is ComplexityLevel.SIMPLE_ACTION
    r = c.classify("what is this? open chrome and delete the file")
    assert r.mode is RequestMode.FRIDAY
    r = c.classify("hello", wake_word="ｆｒｉｄａｙ\u200b")
    assert r.mode is RequestMode.FRIDAY
    assert r.wake_word_override == "friday"
    # Benign pure question stays conversational.
    assert c.classify("what is Python?").mode is RequestMode.JARVIS


def test_request_router_empty_friday_and_falsy_handlers():
    from friday.router.request_router import RequestRouter
    for reply in ("", "   "):
        out = RequestRouter(
            friday_handler=lambda t, c, l, r=reply: r).route(
                "open chrome")
        assert out.metadata.get("error") == "action_failed"
        assert out.response.strip()

    class Falsy:
        def __bool__(self):
            return False

        def __call__(self, text, ctx):
            return "assistant answer"

    out = RequestRouter(jarvis_handler=Falsy()).route("what is x?")
    assert out.response == "assistant answer"
    assert "error" not in out.metadata


def test_route_result_repr_hides_response_and_metadata():
    from friday.router.classifier import ComplexityLevel, RequestMode
    from friday.router.request_router import RouteResult
    out = RouteResult(
        mode=RequestMode.JARVIS,
        complexity=ComplexityLevel.SIMPLE_QUESTION,
        response=f"key {SECRET}", metadata={"detail": SECRET})
    assert SECRET not in repr(out)


def _provider(name="localx", model="m", priority=1, response=None):
    from friday.models.router import (
        ModelCapability, ModelInfo, ModelResponse)

    class P:
        available = True

        def __init__(self):
            self.name = name
            self.models = [ModelInfo(
                provider=name, model_id=model,
                capabilities=[ModelCapability.REASONING],
                priority=priority)]
            self.calls = 0

        async def complete(self, prompt, **kwargs):
            self.calls += 1
            if response is not None:
                return response
            return ModelResponse(
                text="hi", model_used=model, provider=name)
    return P()


def test_usage_record_success_beside_error_demotes():
    from friday.models.router import UsageRecord
    rec = UsageRecord(1, "p", "m", "c", success=True, error="boom")
    assert rec.success is False
    assert UsageRecord(1, "p", "m", "c", success=True).success is True


def test_model_router_explicit_failure_metadata_and_attrs():
    from friday.models.router import ModelResponse, ModelRouter
    for meta in ({"truncated": True}, {"verified": False},
                 {"done": False}, {"status": 500},
                 {"needs_approval": True},
                 {"finish_reason": "refusal"}):
        p = _provider(response=ModelResponse(
            text="hi", model_used="m", provider="localx",
            metadata=meta))
        router = ModelRouter()
        router.register_provider(p)
        with pytest.raises(RuntimeError):
            asyncio.run(router.complete("hello"))

    class Resp:
        text = "hi"
        provider = "localx"
        model_used = "m"
        tokens_used = 1
        metadata = {}
        ok = False
        status = "failed"
        truncated = True

    router = ModelRouter()
    router.register_provider(_provider(response=Resp()))
    with pytest.raises(RuntimeError):
        asyncio.run(router.complete("hello"))


def test_model_router_fullwidth_credential_and_deny_kwargs_refused():
    from friday.models.router import ModelRouter
    for kwargs in ({"ａｐｉｋｅｙ": SECRET},
                   {"extra_body": {
                       "ｄａｔａ＿ｃｏｌｌｅｃｔｉｏｎ": "allow"}},
                   {"headers": [("Authorization", SECRET)]}):
        p = _provider()
        router = ModelRouter()
        router.register_provider(p)
        with pytest.raises(ValueError):
            asyncio.run(router.complete("hello", **kwargs))
        assert p.calls == 0


def test_model_router_openrouter_alias_and_duplicate_provider():
    from friday.models.router import ModelRouter
    p = _provider(name="open-router", model="paid/model")
    router = ModelRouter()
    router.register_provider(p)
    with pytest.raises(RuntimeError):
        asyncio.run(router.complete("hello", sensitivity="personal"))
    assert p.calls == 0

    router = ModelRouter()
    router.register_provider(_provider(name="localx"))
    router.register_provider(_provider(name="LOCALX"))
    assert len(router.get_available_providers()) == 1


def test_model_router_negative_priority_still_eligible():
    from friday.models.router import ModelRouter
    router = ModelRouter()
    router.register_provider(_provider(priority=-5))
    assert asyncio.run(router.complete("hello")).text == "hi"


def test_model_response_repr_hides_text():
    from friday.models.router import ModelResponse
    resp = ModelResponse(
        text=f"key {SECRET}", model_used="m", provider="p")
    assert SECRET not in repr(resp)


def test_credentials_corrupt_has_does_not_overwrite(monkeypatch):
    from friday.models.credentials import seed_vault_from_env
    monkeypatch.setenv("SEED_X50", SECRET)
    for has_value in ("false", 1, None, "yes"):
        class Vault:
            def __init__(self):
                self.data = {"SEED_X50": "old-value"}

            def has(self, key):
                return has_value

            def set(self, key, value):
                self.data[key] = value

            def get(self, key):
                return self.data.get(key)
        vault = Vault()
        assert seed_vault_from_env(["SEED_X50"], vault=vault) == 0
        assert vault.data["SEED_X50"] == "old-value"


def test_nvidia_config_key_and_base_url_sanitised():
    from friday.models.providers.nvidia_provider import (
        NVIDIA_API_BASE, NvidiaConfig)
    assert NvidiaConfig(api_key=f" {SECRET}\n").api_key == ""
    assert NvidiaConfig(api_key=f"{SECRET} extra").api_key == ""
    for bad in ("https://integrate.api.nvidia.com/v1\n@evil.example",
                "https://integrate.api.nvidia.com\\@evil.example",
                "https://integrate.api.nvidia.com:99999/v1"):
        assert NvidiaConfig(
            api_key=SECRET, base_url=bad).base_url == NVIDIA_API_BASE


def test_buddy_qos_failure_detail_beside_true():
    from friday.router.buddy import WindowsQoS
    for detail in ("error", "not applied", "unknown",
                   "partially applied", "no-op", "unavailable",
                   "denied", "timeout", "skipped",
                   "not completed", ""):
        ok, _ = WindowsQoS(
            backend=lambda n, *a, d=detail: (True, d)
        ).set_background_ecoqos()
        assert ok is False, detail
    ok, _ = WindowsQoS(
        backend=lambda n, *a: (True, "EcoQoS on")
    ).set_background_ecoqos()
    assert ok is True


def test_adapter_secret_headers_and_crlf():
    from friday.router.adapter import _sanitize_headers
    headers = {
        "X-CSRF-Token": "plainsecretvalue123",
        "otp-code": "123456",
        "access-key": "plainsecretvalue123",
        "signing-key": "plainsecretvalue123",
        "ｘ－ａｐｉ－ｋｅｙ": "plainsecretvalue123",
        "X-Test\r\nInjected": "value",
        "Retry-After": "5\r\nSet-Cookie: plainsecretvalue123",
    }
    clean = _sanitize_headers(headers)
    assert "plainsecretvalue123" not in str(clean)
    assert "123456" not in str(clean)
    assert "\r" not in str(clean) and "\n" not in str(clean)


def test_chat_result_contradictions_not_ok():
    from friday.router.adapter import ChatResult
    for result in (
            ChatResult(ok=True, status=0, text="hi"),
            ChatResult(ok=True, status=302, text="hi"),
            ChatResult(ok=True, status=200, text=""),
            ChatResult(ok=True, status=200, text="hi",
                       tool_json_valid=False),
            ChatResult(ok=True, status=200, text="hi",
                       detail="error: failed")):
        assert result.ok is False
    assert ChatResult(ok=True, status=200, text="hi").ok is True


def test_sse_explicit_failure_and_tool_delta_not_complete():
    from friday.router.adapter import StreamError, parse_sse_lines
    streams = [
        ['data: {"ok":false,"choices":[{"delta":'
         '{"content":"hi"},"finish_reason":"stop"}]}',
         "data: [DONE]"],
        ['data: {"choices":[{"index":3,"delta":'
         '{"content":"hi"},"finish_reason":"stop"}]}',
         "data: [DONE]"],
        ['data: {"choices":[{"delta":{"tool_calls":'
         '[{"id":"1"}]},"finish_reason":"tool_calls"}]}',
         "data: [DONE]"],
    ]
    for lines in streams:
        with pytest.raises(StreamError):
            list(parse_sse_lines(lines))


def test_parse_chat_explicit_failure_shapes():
    from friday.router.adapter import TransportResponse, _parse_chat

    def body(**over):
        base = {"choices": [{"index": 0, "message": {
            "role": "assistant", "content": "hi"},
            "finish_reason": "stop"}]}
        base.update(over)
        return base

    cases = [
        body(ok=False),
        body(status="failed"),
        {"choices": [{"index": 2, "message": {
            "role": "assistant", "content": "hi"},
            "finish_reason": "stop"}]},
        {"choices": [{"message": {
            "role": "user", "content": "hi"},
            "finish_reason": "stop"}]},
        {"choices": [{"message": {"role": "assistant", "content": [
            {"type": "refusal", "text": "hi"}]},
            "finish_reason": "stop"}]},
        {"choices": [{"message": {
            "role": "assistant", "content": "",
            "tool_calls": [
                {"id": "1", "function": {
                    "name": "a", "arguments": "{}"}},
                {"id": "1", "function": {
                    "name": "b", "arguments": "{}"}}]},
            "finish_reason": "tool_calls"}]},
    ]
    for payload in cases:
        result = _parse_chat(
            TransportResponse(200, {}, payload), [])
        assert result.ok is False, payload


def test_routing_result_contradictions_and_repr():
    from friday.router.routing import (
        ExecuteResult, RouteDecision, RouteRequest)
    assert ExecuteResult(ok=True).to_dict()["ok"] is False
    assert ExecuteResult(
        ok=True, text="hi", detail="error: failed"
    ).to_dict()["ok"] is False
    assert RouteDecision(
        bypass=True, bypass_routine="evil_routine").ok is False
    assert RouteDecision(
        bypass=True, bypass_routine="tell_time").ok is True
    assert SECRET not in repr(RouteRequest(command=f"key {SECRET}"))


def test_service_falsy_transport_not_replaced(tmp_path):
    from friday.profile.credentials import (
        CredentialBroker, InMemoryBackend)
    from friday.profile.model import Profile
    from friday.router.service import RouterService

    class FalsyTransport:
        def __bool__(self):
            return False

        def __call__(self, *args):
            raise AssertionError("not called")

    transport = FalsyTransport()
    profile = Profile(user_name="Test User")
    svc = RouterService(
        profile, CredentialBroker(profile, InMemoryBackend()),
        tmp_path, transport=transport)
    assert svc.transport is transport


def test_plan_job_verification_repr_hide_text():
    from friday.brain.planner import Plan
    from friday.brain.scheduler import Job
    from friday.router.answer_verification import Subtask, Verification
    assert SECRET not in repr(Plan(
        goal=f"key {SECRET}", toggle="browser", steps=[]))
    assert SECRET not in repr(Job(goal=f"key {SECRET}"))
    assert SECRET not in repr(Verification(
        text=f"key {SECRET}", checked=True, verified=True))
    assert SECRET not in repr(Subtask(text=f"key {SECRET}"))
