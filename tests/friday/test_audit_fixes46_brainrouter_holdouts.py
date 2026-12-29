"""Audit-fixes46 brainrouter holdouts: smallest-residual defects.

Fakes only; no network/API/browser/mic. Secret-shaped strings are
synthetic. Each test fails on the fixes45 base unless noted benign.
"""
import asyncio
import time

import pytest

SECRET = "sk-" + "A" * 40


# --- replace_models verified-empty clear (wiring45 caveat) ---

def _registry_with_model():
    from friday.router.providers import (
        ModelSpec, ProviderRegistry, ProviderSpec, Role)
    spec = ProviderSpec(
        id="cloud", name="Cloud", base_url="https://example.com",
        models=(ModelSpec(id="m", roles=(Role.EXECUTOR,)),))
    return ProviderRegistry(providers=[spec], settings={})


def test_replace_models_verified_empty_clears_and_reports():
    reg = _registry_with_model()
    assert reg.replace_models(
        "cloud", [], verified_complete=True) is True
    assert reg.get("cloud").models == ()


def test_replace_models_unverified_empty_never_wipes():
    for flag in (None, "true", 1, 0, "false", [], {}):
        reg = _registry_with_model()
        assert reg.replace_models(
            "cloud", [], verified_complete=flag) is False
        assert [m.id for m in reg.get("cloud").models] == ["m"]
    reg = _registry_with_model()
    assert reg.replace_models("cloud", []) is False
    assert [m.id for m in reg.get("cloud").models] == ["m"]


def test_replace_models_verified_flag_does_not_bless_corrupt():
    for bad in ("not-a-list", None, {"id": "m"}, [object()],
                [{"id": "m"}]):
        reg = _registry_with_model()
        assert reg.replace_models(
            "cloud", bad, verified_complete=True) is False
        assert [m.id for m in reg.get("cloud").models] == ["m"]


def test_replace_models_reports_applied_catalogue():
    from friday.router.providers import ModelSpec, Role
    reg = _registry_with_model()
    assert reg.replace_models("cloud", [
        ModelSpec(id="n", roles=(Role.EXECUTOR,))]) is True
    assert [m.id for m in reg.get("cloud").models] == ["n"]


# --- adapter result/header secret leakage + strict bool ---

def test_chat_result_repr_and_headers_hide_secrets():
    from friday.router.adapter import ChatResult
    result = ChatResult(
        ok="false", status=200, text="hi",
        headers={"Authorization": "Bearer " + SECRET,
                 "X-Session-Id": "plain-session-value",
                 "Retry-After": "5"},
        detail=SECRET, error_kind="provider_error")
    assert result.ok is False  # "false"/error beside ok is not ok
    assert SECRET not in repr(result)
    assert "plain-session-value" not in repr(result)
    assert "plain-session-value" not in str(result.headers)


def test_transport_response_repr_hides_body_and_headers():
    from friday.router.adapter import TransportResponse
    resp = TransportResponse(
        200, {"Set-Cookie": "session=plainvalue"},
        body={"k": SECRET}, text=SECRET)
    assert SECRET not in repr(resp)
    assert "plainvalue" not in repr(resp)


def test_stream_error_secret_named_headers_dropped():
    from friday.router.adapter import StreamError
    err = StreamError("boom", headers={
        "apikey": "plainvalue1", "X-Session-Id": "plainvalue2",
        "x-auth-token": "plainvalue3", "Retry-After": "5"})
    blob = str(err.headers)
    assert "plainvalue1" not in blob
    assert "plainvalue2" not in blob
    assert "plainvalue3" not in blob
    assert err.headers.get("Retry-After") == "5"


def test_catalogue_rows_success_false_beside_rows_not_complete():
    from friday.router.vault import _catalogue_snapshot
    for body in ({"success": False, "data": [{"id": "m"}]},
                 {"ok": False, "data": [{"id": "m"}]},
                 {"errors": ["boom"], "data": [{"id": "m"}]},
                 {"status": "error", "data": [{"id": "m"}]}):
        assert _catalogue_snapshot(body) is None


def test_key_status_green_beside_unsaved_not_green():
    from friday.router.vault import KeyStatus
    view = KeyStatus("cloud", saved="false", state="green",
                     detail=SECRET).to_dict()
    assert view["saved"] is False
    assert view["state"] == "unknown"
    assert view["detail"] == "sk-[redacted]"
    assert SECRET not in str(view)
    assert SECRET not in repr(KeyStatus("cloud", detail=SECRET))


# --- routing/request-router fabricated success + redaction ---

def test_routing_views_redact_before_truncate():
    from friday.router.routing import (
        Candidate, ExecuteResult, RouteDecision)
    detail = "x" * 1990 + " " + SECRET
    out = ExecuteResult(ok=True, detail=detail,
                        provider=SECRET, model=SECRET).to_dict()
    assert "sk-AAA" not in str(out)
    cand = Candidate(SECRET, SECRET, 1.0,
                     ["x" * 290 + " " + SECRET]).to_dict()
    assert "sk-AAA" not in str(cand)
    decision = RouteDecision(
        explain=SECRET,
        rejected=[{"provider": SECRET, "reason": SECRET}]).to_dict()
    assert SECRET not in str(decision)


def test_request_router_missing_ok_and_unfinished_status_fail():
    from friday.router.request_router import RequestRouter
    for payload in ({"message": "done"},
                    {"ok": True, "status": "not_completed",
                     "message": "done"},
                    {"ok": True, "status": "pending",
                     "message": "done"},
                    {"ok": True, "completed": False,
                     "message": "done"}):
        router = RequestRouter(
            friday_handler=lambda t, c, lvl, p=payload: p)
        result = router.route("open chrome and send hello")
        assert result.metadata.get("error") == "action_failed", payload
        assert result.response == "Action failed."


def test_request_router_no_handler_and_handler_error_typed():
    from friday.router.request_router import RequestRouter
    result = RequestRouter().route("what is python?")
    assert result.metadata.get("error") == "handler_failed"
    assert result.response == "No assistant handler is configured."
    def boom(text, ctx):
        raise RuntimeError(SECRET)
    result = RequestRouter(jarvis_handler=boom).route(
        "what is python?")
    assert result.metadata.get("error") == "handler_failed"
    assert result.response == "I encountered an error (RuntimeError)"
    assert SECRET not in result.response
    result = RequestRouter().route("open chrome and send hello")
    assert result.metadata.get("error") == "action_failed"
    assert result.response == "No action handler is configured."


# --- buddy strict/truncation ---

def test_defer_decision_reasons_past_cap_and_redacted():
    from friday.router.buddy import DeferDecision
    decision = DeferDecision(False, [""] * 16 + ["battery low"])
    assert decision.defer is True
    assert decision.reasons == ["battery low"]
    assert SECRET not in str(
        DeferDecision(True, [SECRET]).to_dict())
    assert SECRET not in repr(DeferDecision(True, [SECRET]))


def test_buddy_qos_error_beside_ok_not_success():
    from friday.router.buddy import WindowsQoS
    assert WindowsQoS(
        backend=lambda name, *a: (True, "error: failed")
    ).set_background_ecoqos() == (False, "error: failed")
    assert WindowsQoS(
        backend=lambda name, *a: (True, None)
    ).set_background_ecoqos() == (
        False, "thread_ecoqos backend returned malformed result")


# --- lifecycle canary / duplicate identity ---

def test_canary_empty_expectation_and_zero_runs_not_pass():
    from friday.router.lifecycle import GoldenTask, run_canary
    from friday.router.providers import Role
    calls = []
    def runner(task):
        calls.append(task)
        return "anything", "", True, 0.1
    result = run_canary(
        "p", "m", Role.ANSWER, runner,
        tasks=[GoldenTask(Role.ANSWER, "t", "prompt",
                          expect_contains=("",))])
    assert result.ok is False
    assert (result.passed, result.total, result.score) == (0, 1, 0.0)
    calls.clear()
    result = run_canary(
        "p", "m", Role.ANSWER, runner, runs=0,
        tasks=[GoldenTask(Role.ANSWER, "t", "prompt",
                          expect_contains=("any",))])
    assert calls == []
    assert result.ok is False


def test_canary_over_cap_suite_not_complete_score():
    from friday.router.lifecycle import GoldenTask, run_canary
    from friday.router.providers import Role
    tasks = [GoldenTask(Role.ANSWER, f"t{i}", f"prompt {i}",
                        expect_contains=("yes",))
             for i in range(65)]
    result = run_canary(
        "p", "m", Role.ANSWER,
        lambda task: ("yes", "", True, 0.1), tasks=tasks)
    assert result.ok is False
    assert (result.passed, result.total) == (64, 64)
    assert result.incomplete is True


def test_lifecycle_duplicate_identity_retired_evidence_wins():
    from friday.router.lifecycle import ChainEntry, Lifecycle
    from friday.router.providers import Role
    life = Lifecycle()
    life.chains[Role.EXECUTOR] = [
        ChainEntry("p", "m", "watch"),
        ChainEntry("p", "m", "retired"),
    ]
    assert life.blocked_reason("p", "m", Role.EXECUTOR) == "retired"
    assert life.active(Role.EXECUTOR) is None


# --- quota explicit failure / resurrection ---

def test_health_ok_beside_error_kind_does_not_clear_breaker():
    from friday.router.quota import HealthStore
    store = HealthStore()
    store.observe("p", "m", ok=False, latency_s=0.1,
                  error_kind="key_invalid",
                  now=1700000000.0)
    assert store.breaker("p", "m").disabled_reason == "key_invalid"
    store.observe("p", "m", ok=True, latency_s=0.1,
                  error_kind="key_invalid",
                  now=1700000000.01)
    assert store.breaker("p", "m").disabled_reason == "key_invalid"
    assert 0 < store.health("p", "m").success_ewma < 0.001
    assert store.health("p", "m").samples == 2


def test_breaker_retired_not_resurrected_by_corrupt_until():
    from friday.router.quota import Breaker
    breaker = Breaker(state="open", disabled_reason="retired",
                      disabled_until=time.time() - 10)
    assert breaker.allows() == (False, "retired")
    assert breaker.state == "open"
    assert breaker.disabled_reason == "retired"


# --- legacy models router explicit failure / nested options ---

def _legacy_router(metadata):
    from friday.models.router import (
        ModelCapability, ModelInfo, ModelResponse, ModelRouter)
    class Provider:
        name = "openrouter"
        available = True
        models = [ModelInfo("openrouter", "m:free",
                            [ModelCapability.REASONING])]
        async def complete(self, prompt, **kwargs):
            return ModelResponse("hi", "m:free", "openrouter",
                                 metadata=metadata)
    router = ModelRouter()
    router.register_provider(Provider())
    return router


def test_legacy_router_metadata_failure_not_success():
    for metadata in ({"ok": False}, {"failed": True},
                     {"status": "error"},
                     {"finish_reason": "length"},
                     {"finish_reason": "content_filter"}):
        router = _legacy_router(metadata)
        with pytest.raises(RuntimeError):
            asyncio.run(router.complete(
                "hi", provider="openrouter", model="m:free"))


def test_legacy_router_nested_privacy_option_refused():
    router = _legacy_router({})
    with pytest.raises((RuntimeError, ValueError)):
        asyncio.run(router.complete(
            "hi", provider="openrouter", model="m:free",
            extra_body={"provider": {"data_collection": "allow"}}))
    with pytest.raises((RuntimeError, ValueError)):
        asyncio.run(router.complete(
            "hi", provider="openrouter", model="m:free",
            extra_body={"api_key": SECRET}))


def test_usage_record_error_redact_before_truncate():
    from friday.models.router import UsageRecord
    record = UsageRecord(0, "p", "m", "c",
                         error="x" * 490 + " " + SECRET)
    assert "sk-AAA" not in record.error
    assert SECRET not in repr(record)


# --- agents checkpoint contradiction / status words ---

def test_agent_verified_beside_failed_result_not_done(tmp_path):
    from friday.brain.agents import AgentRuntime
    async def planner(goal):
        return {"steps": []}
    async def executor(plan):
        return {"ok": False, "status": "failed"}
    runtime = AgentRuntime(tmp_path, planner=planner,
                           executor=executor)
    runtime.store.create("goal", ref="t1")
    runtime.store.checkpoint("t1", "verify", {
        "plan": {}, "result": {"ok": False, "status": "failed"},
        "verified": True, "curated": True})
    out = asyncio.run(runtime.run_goal("goal", task_id="t1"))
    assert out["status"] == "failed"
    assert out["verified"] is False


def test_agent_verify_unfinished_status_words():
    from friday.brain.agents import AgentRuntime
    for status in ("not_completed", "pending", "running",
                   "skipped", "unverified", "not_started"):
        assert AgentRuntime._default_verify(
            {}, {"ok": True, "status": status}) is False


# --- scheduler consent strictness / mutated lease ---

def _scheduler(tmp_path, decision, runner=None):
    from friday.brain.scheduler import Scheduler
    class Gate:
        def check(self, toggle, action):
            return decision
    return Scheduler(tmp_path, Gate(), runner=runner)


def test_scheduler_corrupt_needs_approval_is_not_consent(tmp_path):
    from friday.brain.scheduler import Job
    class Decision:
        allowed = True
        needs_approval = "true"
        reason = ""
    calls = []
    sched = _scheduler(
        tmp_path, Decision(),
        runner=lambda job: calls.append(1) or {"status": "done"})
    sched.create(Job(goal="send x", run_at=time.time() - 10))
    result = sched.run_due()
    assert calls == []
    assert result[0]["status"] == "needs_approval"


def test_scheduler_mutated_lease_and_grace_resanitised(tmp_path):
    from friday.brain.scheduler import Job
    class Decision:
        allowed = True
        needs_approval = False
        reason = ""
    sched = _scheduler(
        tmp_path, Decision(),
        runner=lambda job: {"status": "done"})
    sched.claim_lease = float("inf")
    sched.missed_grace = float("nan")
    job = sched.create(Job(goal="remind x",
                           run_at=time.time() - 10))
    result = sched.run_due()
    assert result[0]["status"] == "done"
    # Lease written to the DB must be finite/bounded, not inf.
    row = sched._conn.execute(
        "SELECT claim_until FROM jobs WHERE id=?",
        (job.id,)).fetchone()
    # Completed job's lease is cleared, never left at inf.
    assert row is not None and row[0] is None


# --- service ambiguous local pin ---

def test_local_model_preference_ambiguous_id_not_first_match():
    from friday.router.lifecycle import Lifecycle
    from friday.router.providers import (
        ModelSpec, ProviderRegistry, ProviderSpec, Role)
    from friday.router.service import RouterService
    specs = [
        ProviderSpec(
            id=f"local-{name}", name=name,
            base_url="http://127.0.0.1:11434",
            needs_key=False,
            models=(ModelSpec(id="same-model",
                              roles=(Role.EXECUTOR,),
                              seed=False),))
        for name in ("a", "b")]
    service = RouterService.__new__(RouterService)
    service.registry = ProviderRegistry(providers=specs,
                                        settings={})
    service.lifecycle = Lifecycle()
    service._local_model_preference = "same-model"
    out = service.apply_local_model_preference()
    assert out["pinned"] == []
    assert out["unresolved"] is True
