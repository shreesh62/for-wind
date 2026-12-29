"""Audit-fixes40 brainrouter holdouts. Fakes/static only."""
import time

import pytest

SECRET = "sk-" + "a" * 40


def test_classify_privacy_tail_phone_and_secret():
    from friday.brain.providers import PrivacyClass, classify_privacy
    pad = " research history of rome. " * 400
    assert classify_privacy(pad + " call 9876543210") is PrivacyClass.PERSONAL
    assert classify_privacy(pad + " key " + SECRET) is PrivacyClass.PERSONAL


def test_planner_numeric_loopback_spellings():
    from friday.brain.planner import _safe_open_target
    for url in ("https://127.1/admin", "https://0x7f.1/admin",
                "https://0177.1/admin", "https://10.1/admin",
                "https://192.168.1/admin"):
        assert _safe_open_target(url) is False, url
    assert _safe_open_target("https://8.8.8.8/x") is True


def test_plan_over_64_steps_not_truncated_partial():
    from friday.brain.planner import Plan
    from friday.human.routines import RoutineStep
    plan = Plan("goal", "browser", [RoutineStep("read")] * 65)
    assert plan.steps == []
    assert plan.needs_model is True


def test_scheduler_fingerprint_tail_change(tmp_path):
    import os
    from friday.brain.scheduler import _fingerprint
    p = tmp_path / "f.bin"
    p.write_bytes(b"a" * 70000)
    before = _fingerprint(str(p))
    data = bytearray(p.read_bytes())
    data[-1] = 98
    p.write_bytes(bytes(data))
    st = p.stat()
    os.utime(p, (st.st_atime, int(st.st_mtime)))
    assert _fingerprint(str(p)) != before


def test_scheduler_runner_explicit_failure_not_done(tmp_path):
    from friday.brain.scheduler import Job, Scheduler

    class Gate:
        def check(self, toggle, action):
            class D:
                allowed = True
                needs_approval = False
                reason = ""
            return D()

    sched = Scheduler(
        tmp_path, Gate(),
        runner=lambda job: {"status": "done", "error": "boom",
                            "failed": True, "truncated": True})
    job = sched.create(Job(goal="remind x", run_at=time.time() - 10))
    result = sched.run_due()
    assert result[0]["status"] == "error"
    assert result[0]["detail"] == (
        "runner claimed success with explicit failure "
        "evidence; ")
    assert sched.get(job.id).status == "active"


def test_scheduler_landed_unknown_not_retried_as_done(tmp_path):
    from friday.brain.scheduler import Job, Scheduler

    class Gate:
        def check(self, toggle, action):
            class D:
                allowed = True
                needs_approval = False
                reason = ""
            return D()

    calls = []
    sched = Scheduler(
        tmp_path, Gate(),
        runner=lambda job: calls.append(1) or
        {"status": "done", "landed_unknown": True})
    job = sched.create(Job(goal="send x", run_at=time.time() - 10))
    result = sched.run_due()
    assert result[0]["status"] == "error"
    assert result[0].get("gave_up") is True
    assert sched.get(job.id).status == "done"  # advanced, not refired


def test_memory_consolidate_reply_offset_and_secret_pref_keys(tmp_path):
    from friday.brain.memory import ProfileMemory
    mem = ProfileMemory(tmp_path)
    mem.add_event("remember that my colour is blue")
    reply = "\n".join(["noise"] * 501 + ["FACT: my colour is blue"])
    out = mem.consolidate(lambda prompt: reply)
    assert out["facts"] == 1
    for key in ("secret123", "cvv2"):
        with pytest.raises(ValueError):
            mem.set_preference(key, "123456")


def test_agents_checkpoint_truncation_and_verify_explicit(tmp_path):
    from friday.brain.agents import AgentRuntime, CheckpointStore
    store = CheckpointStore(tmp_path)
    ref = store.create("goal")
    store.checkpoint(ref, "execute",
                     {"result": {"ok": True,
                                 "steps": [{"ok": True}] * 300}})
    state = store.get(ref)["state"]
    assert state.get("_truncated_state") is True
    assert AgentRuntime._default_verify(
        {}, {"ok": True, "status": "failed", "error": "boom"}) is False
    assert AgentRuntime._default_verify(
        {}, {"ok": True, "truncated": True}) is False


def test_adapter_sse_eof_and_oversized_delta():
    from friday.router.adapter import StreamError, parse_sse_lines
    with pytest.raises(StreamError):
        list(parse_sse_lines(
            ['data: {"choices":[{"delta":{"content":"hi"}}]}']))
    big = ('data: {"choices":[{"delta":{"content":"'
           + "x" * 100001 + '"}}]}')
    with pytest.raises(StreamError):
        list(parse_sse_lines([big, "data: [DONE]"]))


def test_adapter_parse_chat_error_oversized_unknown_finish():
    from friday.router.adapter import TransportResponse, _parse_chat
    resp = TransportResponse(200, {}, {
        "error": {"message": "boom"},
        "choices": [{"message": {"content": "x" * 1000001},
                     "finish_reason": "stop"}]})
    assert _parse_chat(resp, []).ok is False
    resp2 = TransportResponse(200, {}, {
        "choices": [{"message": {"content": [{"text": "a"}] * 65},
                     "finish_reason": "weird"}]})
    assert _parse_chat(resp2, []).ok is False


def test_adapter_mutated_base_url_revalidated():
    from friday.router.adapter import OpenAIAdapter, TransportResponse
    from friday.router.providers import ModelSpec, ProviderSpec, Role
    spec = ProviderSpec(
        id="custom", name="Custom", base_url="https://example.com/v1",
        models=(ModelSpec(id="m", roles=(Role.EXECUTOR,)),))
    seen = []

    def transport(method, url, headers, payload, timeout):
        seen.append(url)
        return TransportResponse(200, {}, {
            "choices": [{"message": {"content": "ok"},
                         "finish_reason": "stop"}]})

    adapter = OpenAIAdapter(spec, "https://example.com/v1", transport,
                            lambda: {"Authorization": "Bearer " + SECRET})
    adapter.base_url = "https://api.groq.com/v1"
    with pytest.raises(Exception):
        adapter.chat("m", [{"role": "user", "content": "hi"}])
    assert seen == []


def test_routing_corrupt_presence_and_huge_est(tmp_path):
    from friday.router.providers import (ModelSpec, ProviderRegistry,
                                         ProviderSpec, Role, Sensitivity)
    from friday.router.quota import HealthStore, QuotaLedger
    from friday.router.routing import ModelRouter, RouteRequest, _sanitize_request
    from friday.router.vault import KeyVault

    class Broker:
        def reattach_if_present(self, *args):
            return None

    spec = ProviderSpec(
        id="local-x", name="Local", base_url="http://127.0.0.1:8080/v1",
        auth="none-local", privacy="local", needs_key=False,
        models=(ModelSpec(id="real-model", roles=(Role.EXECUTOR,),
                          seed=False),))
    reg = ProviderRegistry(providers=[spec], settings={})
    vault = KeyVault(reg, Broker(), lambda *a: None)
    vault.local_present["local-x"] = "false"
    router = ModelRouter(reg, vault, QuotaLedger(tmp_path), HealthStore())
    decision = router.route(RouteRequest(
        role=Role.EXECUTOR, sensitivity=Sensitivity.SECRET))
    assert decision.primary is None
    _clean, invalid = _sanitize_request(
        RouteRequest(est_context_tokens="9" * 5000))
    assert invalid
    _clean, invalid = _sanitize_request(
        RouteRequest(command="open gmail " + "x" * 20001))
    assert invalid


def test_providers_row_corrupt_presence_replace_empty_catalogue_path():
    from friday.router.providers import (ProviderRegistry, ProviderSpec,
                                         ModelSpec, Role, row_chat_available)
    assert row_chat_available({
        "id": "local-x", "local_present": "false",
        "models": [{"roles": ["executor"], "seed": False}]}) is False
    spec = ProviderSpec(
        id="cloud", name="Cloud", base_url="https://example.com",
        catalogue_path="//evil.example/models",
        models=(ModelSpec(id="m", roles=(Role.EXECUTOR,)),))
    assert spec.catalogue_path == "/models"
    reg = ProviderRegistry(providers=[spec], settings={})
    reg.replace_models("cloud", [])
    assert [m.id for m in reg.get("cloud").models] == ["m"]


def test_vault_corrupt_needs_key_and_presence():
    from friday.router.providers import (ModelSpec, ProviderRegistry,
                                         ProviderSpec, Role)
    from friday.router.vault import KeyVault

    class Broker:
        def reattach_if_present(self, *args):
            return None

    spec = ProviderSpec(
        id="cloud", name="Cloud", base_url="https://example.com",
        needs_key=True,
        models=(ModelSpec(id="m", roles=(Role.EXECUTOR,)),))
    reg = ProviderRegistry(providers=[spec], settings={})
    vault = KeyVault(reg, Broker(), lambda *a: None)
    object.__setattr__(spec, "needs_key", 0)
    vault.local_present["cloud"] = "false"
    assert vault.has_key("cloud") is False
    assert vault.cloud_allowed("cloud") is False


def test_quota_future_and_corrupt_counted_and_breaker_future(tmp_path):
    from friday.router.providers import ProviderSpec
    from friday.router.quota import Breaker, QuotaLedger, day_key
    assert len(day_key("UTC", 1e18)) == 10
    ledger = QuotaLedger(tmp_path)
    spec = ProviderSpec(id="x", name="x",
                        base_url="https://example.com")
    import datetime
    day = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    ledger._conn.execute(
        "INSERT INTO router_usage VALUES (?,?,?,?,?,?,?,?,?)",
        (time.time(), day, "x", "m", "executor", 1, -100, -5, "junk"))
    ledger._conn.commit()
    assert ledger.used_today(spec) == 0
    assert ledger.tokens_today_model(spec, "m") == 0
    breaker = Breaker(state="open", opened_at=9999999999.0,
                      cooldown_s=60)
    breaker.peek(now=1700000000.0)  # caps future opened_at
    allowed, _why = breaker.peek(now=1700000061.0)
    assert allowed is True  # future opened_at capped, not centuries


def test_lifecycle_unavailable_not_evicted_and_oversized_diff_inert():
    from friday.router.lifecycle import CatalogueDiff, Lifecycle, diff_catalogue
    lc = Lifecycle()
    lc._unavailable = {("p", f"m{i}"): "removed" for i in range(20001)}
    lc.on_catalogue(CatalogueDiff("p", removed=["new"]), current=[])
    assert ("p", "m0") in lc._unavailable
    big = [f"m{i}" for i in range(10001)]
    diff = diff_catalogue("p", big, [])
    assert diff.removed == []


def test_buddy_recent_input_and_string_budgets():
    from friday.router.buddy import BuddyBudgets, Presence, background_decision
    assert background_decision(Presence(user_input_recent_s=0)).defer
    assert background_decision(
        Presence(user_input_recent_s=float("nan"))).defer
    assert BuddyBudgets(idle_ram_mb="1").idle_ram_mb == 300


def test_classifier_wake_strip_and_oversized():
    from friday.router.classifier import RequestClassifier, RequestMode
    clf = RequestClassifier()
    assert clf.classify("hello", wake_word=" Friday ").mode is RequestMode.FRIDAY
    result = clf.classify("what is this? " + "x " * 11000
                          + "open chrome and delete files")
    assert result.confidence == 0.0


def test_request_router_explicit_failure_and_truncation_flag():
    from friday.router.request_router import RequestRouter
    router = RequestRouter(
        friday_handler=lambda *a: {"ok": False,
                                   "message": "done successfully"})
    result = router.route("open chrome")
    assert result.metadata.get("error") == "action_failed"
    assert result.response == "Action failed."
    router2 = RequestRouter(jarvis_handler=lambda *a: "x" * 100001)
    result2 = router2.route("what is x?")
    assert result2.metadata.get("truncated") is True
    assert len(result2.response) == 100000


def test_answer_quote_tax_percent_and_paren_arithmetic():
    from friday.router.answer_verification import solve_arithmetic, solve_quote
    assert solve_quote("quote subtotal 1000 tax 18% total 1180") is None
    assert solve_arithmetic("what is (2+3)*4") is None


def test_model_response_oversized_not_truncated():
    from friday.models.router import ModelResponse
    assert ModelResponse("x" * 2000000, "m", "p").text == ""


def test_brain_quota_day_future_rejected(tmp_path):
    from friday.brain.providers import QuotaLedger
    ledger = QuotaLedger(tmp_path)
    with pytest.raises(ValueError):
        ledger.used_today("x", now=1e18)


def test_service_buddy_corrupt_presence_and_settings_values(tmp_path):
    from friday.profile.credentials import CredentialBroker
    from friday.profile.model import Profile
    from friday.router.service import RouterService
    svc = RouterService(Profile(settings={}), CredentialBroker(Profile()),
                        tmp_path, transport=lambda *a: None)
    view = svc.buddy_view(presence=False)
    assert view["background"]["defer"] is True
    out = svc.apply_settings({"models.local_model": {"x": SECRET},
                              "router.pin_executor": ["groq/m"]})
    assert SECRET not in str(out)
    assert svc._local_model_preference == ""
