"""brain30 holdouts: strict-bool, fabricated success, numerics,
bounds, redaction, privacy routing. Fakes only, no network."""
from __future__ import annotations

import asyncio
import math
import time

import pytest

SECRET = "sk-live-1234567890abcdefXYZ"


def _runtime(tmp_path, planner=None, executor=None, **kw):
    from friday.brain.agents import AgentRuntime

    async def _plan(goal):
        return {"steps": [{"action": "open"}]}

    async def _exec(plan):
        return {"ok": True, "steps": [{"ok": True}]}

    return AgentRuntime(tmp_path, planner=planner or _plan,
                        executor=executor or _exec, **kw)


# ---------------- agents ----------------

@pytest.mark.parametrize("bad", ["false", "true", 1, 0, None, "yes"])
def test_default_verify_strict_bool(bad):
    from friday.brain.agents import AgentRuntime
    assert AgentRuntime._default_verify(
        {}, {"ok": bad, "steps": [{"ok": True}]}) is False
    assert AgentRuntime._default_verify(
        {}, {"ok": True, "steps": [{"ok": bad}]}) is False
    assert AgentRuntime._default_verify(
        {}, {"ok": True,
             "steps": [{"ok": False, "optional": bad}]}) is False


def test_default_verify_corrupt_shapes():
    from friday.brain.agents import AgentRuntime
    v = AgentRuntime._default_verify
    assert v({}, None) is False
    assert v({}, {}) is False
    assert v({}, {"ok": True, "steps": "done"}) is False
    assert v({}, {"ok": True, "steps": ["ok"]}) is False
    assert v({}, {"ok": True, "steps": [{"ok": True}]}) is True


def test_run_goal_verifier_string_false_not_done(tmp_path):
    rt = _runtime(tmp_path, verifier=lambda p, r: "false")
    out = asyncio.run(rt.run_goal("do thing"))
    assert out["status"] != "done" and out["verified"] is False


def test_run_goal_resumed_corrupt_verified_not_done(tmp_path):
    rt = _runtime(tmp_path, verifier=lambda p, r: False)
    ref = rt.store.create("goal")
    rt.store.checkpoint(ref, "verify", {
        "plan": {"steps": []},
        "result": {"ok": True, "steps": [{"ok": True}]},
        "verified": "false", "curated": True})
    out = asyncio.run(rt.run_goal("goal", task_id=ref))
    assert out["status"] != "done" and out["verified"] is False


def test_run_goal_error_detail_redacted_bounded(tmp_path):
    async def boom(plan):
        raise RuntimeError(f"key={SECRET} " + "x" * 5000)
    rt = _runtime(tmp_path, executor=boom)
    out = asyncio.run(rt.run_goal("goal"))
    assert SECRET not in out["detail"] and len(out["detail"]) <= 400
    assert "RuntimeError" in out["detail"]


def test_checkpoint_corrupt_state_redacted(tmp_path):
    rt = _runtime(tmp_path)
    ref = rt.store.create("goal")
    rt.store._conn.execute(
        "UPDATE agent_tasks SET state=? WHERE id=?",
        (f'{{"k": "{SECRET}"', ref))
    rt.store._conn.commit()
    got = rt.store.get(ref)
    assert SECRET not in str(got["state"])


def test_checkpoint_state_bounded(tmp_path):
    rt = _runtime(tmp_path)
    ref = rt.store.create("goal")
    rt.store.checkpoint(ref, "plan", {"blob": "y" * 500_000})
    row = rt.store._conn.execute(
        "SELECT length(state) FROM agent_tasks WHERE id=?",
        (ref,)).fetchone()
    assert row[0] <= 100_000


def test_research_parallel_string_and_error_redaction(tmp_path):
    rt = _runtime(tmp_path)

    async def researcher(q):
        raise RuntimeError(f"token={SECRET}")
    with pytest.raises((TypeError, ValueError)):
        asyncio.run(rt.research_parallel("abc", researcher))
    out = asyncio.run(rt.research_parallel(["q"], researcher))
    assert SECRET not in out[0]["error"]


def test_research_parallel_bool_bounds_sanitised(tmp_path):
    rt = _runtime(tmp_path)
    seen = []

    async def researcher(q):
        seen.append(q)
        return q
    out = asyncio.run(rt.research_parallel(
        ["a"], researcher, max_parallel=True, timeout_s=True))
    assert out == ["a"]


# ---------------- brain providers / quota ----------------

def _profile(settings=None):
    from friday.profile import Profile
    return Profile(user_name="T", settings=settings or {})


def test_slots_corrupt_types_fail_closed():
    from friday.brain.providers import PrivacyClass, slots_from_profile
    slots = slots_from_profile(_profile({
        "brain.personal_provider": {"x": SECRET},
        "brain.personal_model": ["m"],
        "brain.public_provider": True,
    }))
    assert SECRET not in slots[PrivacyClass.PERSONAL].provider
    assert slots[PrivacyClass.PERSONAL].model == ""
    assert slots[PrivacyClass.PUBLIC].provider == ""


def test_classify_privacy_corrupt_and_huge():
    from friday.brain.providers import PrivacyClass, classify_privacy
    assert classify_privacy(None) is PrivacyClass.PERSONAL
    assert classify_privacy(123) is PrivacyClass.PERSONAL
    assert classify_privacy("research " + "x" * 200_000) \
        is PrivacyClass.PUBLIC


def test_quota_corrupt_rows_and_tokens(tmp_path):
    from friday.brain.providers import (
        PrivacyClass, ProviderSlot, QuotaLedger)
    ledger = QuotaLedger(tmp_path)
    ledger.record("local", tokens=-50)
    ledger.record("local", tokens=float("nan"))
    ledger.record("local", tokens=True)
    assert ledger.used_today("local") == 3
    # Corrupt stored count must not mint extra quota / crash.
    ledger._conn.execute(
        "UPDATE quota_usage SET requests='lots' WHERE provider='local'")
    ledger._conn.commit()
    slot = ProviderSlot(PrivacyClass.PERSONAL, "local", daily_quota=2)
    assert ledger.remaining(slot) == 0
    ledger._conn.execute(
        "UPDATE quota_usage SET requests=-99 WHERE provider='local'")
    ledger._conn.commit()
    assert ledger.used_today("local") >= 0
    assert ledger.remaining(slot) <= 2


def test_quota_day_zero_and_corrupt_now(tmp_path):
    from friday.brain.providers import QuotaLedger
    assert QuotaLedger._day(0) == "1970-01-01" or \
        QuotaLedger._day(0) == "1969-12-31"
    ledger = QuotaLedger(tmp_path)
    with pytest.raises((ValueError, OverflowError, OSError)):
        ledger.used_today("x", now=float("nan"))


def test_provider_slot_corrupt_quota_and_explicit(tmp_path):
    from friday.brain.providers import (
        PrivacyClass, ProviderSlot, QuotaLedger)
    ledger = QuotaLedger(tmp_path)
    for bad_quota in (float("nan"), -5, "200", True, None):
        slot = ProviderSlot(PrivacyClass.PERSONAL, "local",
                            daily_quota=bad_quota, explicit="false")
        assert ledger.remaining(slot) >= 0
        assert math.isfinite(ledger.remaining(slot))


# ---------------- models router ----------------

def _fake_provider(name="p1", text="ok", available=True, models=None,
                   exc=None):
    from friday.models.router import (
        ModelCapability, ModelInfo, ModelResponse)

    class P:
        calls = 0

        @property
        def name(self):
            return name

        @property
        def available(self):
            return available

        @property
        def models(self):
            return models if models is not None else [ModelInfo(
                provider=name, model_id="m1",
                capabilities=[ModelCapability.REASONING], priority=1)]

        async def complete(self, prompt, **kw):
            P.calls += 1
            if exc:
                raise exc
            return ModelResponse(text=text, model_used="m1",
                                 provider=name, tokens_used=3)

        async def check_health(self):
            return True
    return P()


def test_router_available_string_false_not_available():
    from friday.models.router import ModelRouter
    router = ModelRouter()
    router.register_provider(_fake_provider(available="false"))
    assert router.get_available_providers() == []
    with pytest.raises(RuntimeError):
        asyncio.run(router.complete("hi"))


def test_router_explicit_unknown_provider_not_substituted():
    from friday.models.router import ModelRouter
    router = ModelRouter()
    p = _fake_provider()
    router.register_provider(p)
    with pytest.raises(RuntimeError):
        asyncio.run(router.complete("hi", provider="nope"))
    assert p.calls == 0


def test_router_sensitivity_personal_blocks_nvidia_and_groq():
    from friday.models.router import ModelRouter
    for name in ("nvidia", "groq"):
        router = ModelRouter()
        p = _fake_provider(name=name)
        router.register_provider(p)
        with pytest.raises(RuntimeError):
            asyncio.run(router.complete(
                "my email", sensitivity="personal"))
        assert p.calls == 0


def test_router_openrouter_nonfree_model_blocked():
    from friday.models.router import ModelRouter
    router = ModelRouter()
    p = _fake_provider(name="openrouter")
    router.register_provider(p)
    with pytest.raises(RuntimeError):
        asyncio.run(router.complete(
            "hi", provider="openrouter", model="openai/gpt-5"))
    assert p.calls == 0


def test_router_empty_response_fails_over_or_raises():
    from friday.models.router import ModelRouter
    router = ModelRouter()
    router.register_provider(_fake_provider(text=""))
    with pytest.raises(RuntimeError):
        asyncio.run(router.complete("hi"))


def test_router_corrupt_params_rejected_before_call():
    from friday.models.router import ModelRouter
    router = ModelRouter()
    p = _fake_provider()
    router.register_provider(p)
    for kw in ({"max_tokens": float("nan")},
               {"max_tokens": -1},
               {"temperature": float("inf")},
               {"capability": "reasoning"},
               {"sensitivity": "unknown-class"}):
        with pytest.raises((TypeError, ValueError)):
            asyncio.run(router.complete("hi", **kw))
    with pytest.raises((TypeError, ValueError)):
        asyncio.run(router.complete(""))
    assert p.calls == 0


def test_router_duplicate_registration_no_duplicate_attempts():
    from friday.models.router import ModelRouter
    router = ModelRouter()
    p = _fake_provider(exc=RuntimeError("boom"))
    router.register_provider(p)
    router.register_provider(p)
    with pytest.raises(RuntimeError):
        asyncio.run(router.complete("hi"))
    assert p.calls == 1


def test_router_usage_stats_corrupt_records():
    from friday.models.router import ModelRouter, UsageRecord
    router = ModelRouter()
    router._record_usage(UsageRecord(
        timestamp=time.time(), provider="p", model_id="m",
        capability="reasoning", tokens_out=-5,
        latency_ms=float("nan"), success="false"))
    stats = router.get_usage_stats(since=0)
    assert stats["total_requests"] == 1
    assert stats["total_tokens"] >= 0
    assert math.isfinite(stats["avg_latency_ms"])
    assert stats["failure_rate"] == 1.0


def test_model_info_corrupt_numerics_sanitised():
    from friday.models.router import ModelCapability, ModelInfo
    info = ModelInfo(provider="p", model_id="m",
                     capabilities=[ModelCapability.REASONING],
                     max_tokens=float("nan"), supports_vision="false",
                     cost_per_1k_tokens=-1.0, priority=float("nan"),
                     capability_priority={
                         ModelCapability.REASONING: "high"})
    assert info.supports_vision is False
    assert info.cost_per_1k_tokens >= 0
    assert math.isfinite(info.priority_for(ModelCapability.REASONING))
    assert info.max_tokens > 0


def test_router_no_providers_honest_error():
    from friday.models.router import ModelRouter
    with pytest.raises(RuntimeError) as ei:
        asyncio.run(ModelRouter().complete("hi"))
    assert "None" not in str(ei.value)


# ---------------- nvidia provider + credentials ----------------

def _nvidia(monkeypatch, body, status=200):
    import friday.models.providers.nvidia_provider as nv

    calls = []

    class FakeResp:
        status_code = status
        headers = {}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def aiter_raw(self):
            yield body

    class FakeClient:
        def __init__(self, *a, **kw):
            calls.append(kw)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def stream(self, *a, **kw):
            calls.append(kw)
            return FakeResp()

    monkeypatch.setattr(nv, "httpx",
                        type("H", (), {"AsyncClient": FakeClient}))
    provider = nv.NvidiaProvider(nv.NvidiaConfig(api_key="test-key"))
    provider._available = True
    return nv, provider, calls


def test_nvidia_personal_sensitivity_refused(monkeypatch):
    _nv, provider, calls = _nvidia(monkeypatch, b"{}")
    with pytest.raises(RuntimeError):
        asyncio.run(provider.complete(
            "my email", sensitivity="personal"))
    assert calls == []


def test_nvidia_empty_content_not_success(monkeypatch):
    import json
    body = json.dumps({"choices": [{
        "message": {"content": ""}, "finish_reason": "stop"}],
        "usage": {"total_tokens": 1}}).encode()
    _nv, provider, _calls = _nvidia(monkeypatch, body)
    with pytest.raises(RuntimeError):
        asyncio.run(provider.complete("hi"))


def test_nvidia_error_body_redacted(monkeypatch):
    _nv, provider, _calls = _nvidia(
        monkeypatch, f'{{"error":"{SECRET}"}}'.encode(), status=400)
    with pytest.raises(RuntimeError) as ei:
        asyncio.run(provider.complete("hi"))
    assert SECRET not in str(ei.value)


def test_nvidia_corrupt_config_and_params(monkeypatch):
    nv, provider, calls = _nvidia(monkeypatch, b"{}")
    provider._config.max_retries = 0
    provider._config.timeout = float("nan")
    with pytest.raises((TypeError, ValueError, RuntimeError)):
        asyncio.run(provider.complete("hi", max_tokens=float("nan")))
    assert calls == []
    # Placeholder key is not availability.
    p2 = nv.NvidiaProvider(nv.NvidiaConfig(api_key="your-api-key-here"))
    assert p2.available is False


def test_nvidia_embed_empty_not_success(monkeypatch):
    import json
    body = json.dumps({"data": [{"embedding": []}]}).encode()
    _nv, provider, _calls = _nvidia(monkeypatch, body)
    with pytest.raises(RuntimeError):
        asyncio.run(provider.embed("hello"))


def test_credentials_corrupt_inputs(monkeypatch):
    from friday.models import credentials as cred

    class Vault:
        def get(self, key):
            return 12345

        def has(self, key):
            raise RuntimeError("vault down")

        def set(self, key, value):
            return False
    monkeypatch.setenv("SOME_KEY_X", "env-value")
    assert cred.resolve_secret("SOME_KEY_X", vault=Vault()) == "env-value"
    assert cred.resolve_secret(None, vault=Vault()) == ""
    assert cred.resolve_secret(123, vault=Vault()) == ""
    # String keys arg must not seed per-character; has() failure typed.
    assert cred.seed_vault_from_env("SOME_KEY_X", vault=Vault()) == 0
    assert cred.seed_vault_from_env(["SOME_KEY_X"], vault=Vault()) == 0


# ---------------- memory ----------------

def test_memory_corrupt_confidence_not_one(tmp_path):
    from friday.brain.memory import ProfileMemory
    mem = ProfileMemory(tmp_path)
    for i, bad in enumerate((None, float("nan"), "0.9", True)):
        ref = mem.add_fact(f"fact number {i} unique", confidence=bad)
        row = mem._conn.execute(
            "SELECT confidence FROM facts WHERE id=?",
            (ref,)).fetchone()
        assert row[0] == 0.0


def test_memory_event_secret_kind_not_stored(tmp_path):
    from friday.brain.memory import ProfileMemory
    mem = ProfileMemory(tmp_path)
    ref = mem.add_event("hello", kind=f"key={SECRET}",
                        source=f"token={SECRET}")
    row = mem._conn.execute(
        "SELECT kind, source, text FROM events WHERE id=?",
        (ref,)).fetchone()
    assert SECRET not in " ".join(str(c) for c in row)


def test_memory_search_legacy_secret_and_huge_redacted(tmp_path):
    from friday.brain.memory import ProfileMemory
    mem = ProfileMemory(tmp_path)
    mem._conn.execute(
        "INSERT INTO facts VALUES(?,?,?,?,?,?)",
        ("legacy1", time.time(), f"note {SECRET} " + "z" * 50000,
         "user", 1.0, "note"))
    mem._conn.commit()
    hits = mem.search("note")
    assert hits and SECRET not in hits[0]["text"]
    assert len(hits[0]["text"]) <= 5000


def test_memory_delete_fts_only_not_fabricated(tmp_path):
    from friday.brain.memory import ProfileMemory
    mem = ProfileMemory(tmp_path)
    mem._conn.execute(
        "INSERT INTO memory_fts VALUES('fact','ghost','hello')")
    mem._conn.commit()
    assert mem.delete("fact", "ghost") is False


def test_memory_consolidate_huge_reply_bounded(tmp_path):
    from friday.brain.memory import ProfileMemory
    mem = ProfileMemory(tmp_path)
    mem.add_event("remember that the router is in the hall")
    reply = "\n".join(f"FACT: fact {i}" for i in range(2000))
    result = mem.consolidate(llm=lambda p: reply)
    # Excess facts must not silently vanish with events marked done:
    # either capped honestly (events unmarked) or all stored.
    assert result["facts"] <= 500
    if result["facts"] < 2000:
        assert result["events"] == 0 or result.get("truncated")


# ---------------- planner ----------------

def test_plan_dataclass_strict_bool_and_privacy():
    from friday.brain.planner import Plan
    plan = Plan("goal", "browser", [], "none", "personal",
                needs_model="false")
    d = plan.to_dict()
    assert d["needs_model"] is False
    assert d["privacy"] == "personal"


def test_planner_press_dangerous_key_not_planned():
    from friday.brain.planner import GoalPlanner
    planner = GoalPlanner()
    for goal in ("press win+r", "press ctrl+shift+esc",
                 "press win+e"):
        plan = planner.heuristic_plan(goal)
        assert plan is None or not plan.steps


def test_planner_model_open_credential_url_and_shell_app_dropped():
    import json
    from friday.brain.planner import GoalPlanner
    steps, _ = GoalPlanner._parse(json.dumps({"steps": [
        {"action": "open",
         "target": f"https://user:{SECRET}@example.com/"},
        {"action": "open", "target": "powershell"},
        {"action": "open", "target": "https://example.com"},
    ]}))
    targets = [s.target for s in steps]
    assert targets == ["https://example.com"]


def test_planner_model_too_many_steps_not_partial():
    import json
    from friday.brain.planner import GoalPlanner
    steps, _ = GoalPlanner._parse(json.dumps({"steps": [
        {"action": "open", "target": "https://example.com"}
    ] * 31}))
    assert steps == []


def test_planner_sync_nan_timeout(tmp_path):
    from friday.brain.planner import GoalPlanner
    plan = GoalPlanner().plan_sync(
        "open gmail", timeout_s=float("nan"))
    assert plan.steps


def test_planner_routine_empty_steps_not_fabricated(tmp_path):
    from friday.brain.planner import GoalPlanner

    class Routines:
        def get(self, goal):
            return type("R", (), {"toggle": "browser", "steps": [],
                                  "successes": "false"})()
    plan = asyncio.run(GoalPlanner(routines=Routines()).plan("x y z"))
    assert plan.source != "routine"


# ---------------- scheduler ----------------

def _scheduler(tmp_path, runner=None, gate=None):
    from friday.brain.scheduler import Scheduler
    from friday.profile import Profile, ProfileGate
    profile = Profile(user_name="T", autonomy_preset="limitless")
    return Scheduler(tmp_path, gate or ProfileGate(profile),
                     runner=runner, clock=lambda: 1_700_000_000.0)


def test_scheduler_gate_string_false_not_allowed(tmp_path):
    from friday.brain.scheduler import Job

    class Gate:
        def check(self, toggle, action):
            return type("D", (), {"allowed": "false",
                                  "needs_approval": "false",
                                  "reason": "no"})()
    ran = []
    sched = _scheduler(
        tmp_path, gate=Gate(),
        runner=lambda job: ran.append(1) or {"status": "done"})
    sched.create(Job(goal="open gmail", kind="once",
                     run_at=1_700_000_000.0 - 10))
    results = sched.run_due(1_700_000_000.0)
    assert ran == [] and results[0]["status"] in (
        "denied", "needs_approval", "error")


def test_scheduler_runner_verified_false_not_done(tmp_path):
    from friday.brain.scheduler import Job
    sched = _scheduler(
        tmp_path,
        runner=lambda job: {"status": "done", "verified": "false"})
    job = sched.create(Job(goal="open gmail", kind="once",
                           run_at=1_700_000_000.0 - 10))
    results = sched.run_due(1_700_000_000.0)
    assert results[0]["status"] != "done"
    assert sched.get(job.id).status == "active"


def test_scheduler_include_done_and_unread_strict_bool(tmp_path):
    from friday.brain.scheduler import Job
    sched = _scheduler(tmp_path)
    sched.create(Job(goal="later", kind="once",
                     run_at=1_700_000_000.0 + 3600))
    assert len(sched.list(include_done="false")) == 1
    sched.add_notification("hi", "body")
    # Corrupt read flag "false" (text) is not read=True.
    sched._conn.execute("UPDATE notifications SET read='false'")
    sched._conn.commit()
    page = sched.notifications_page(unread_only="false")
    assert page["notifications"][0]["read"] is False


def test_scheduler_duplicate_identity_includes_toggle(tmp_path):
    from friday.brain.scheduler import Job
    sched = _scheduler(tmp_path)
    a = sched.create(Job(goal="check thing", toggle="browser",
                         kind="once", run_at=1_700_000_100.0))
    b = sched.create(Job(goal="check thing",
                         toggle="shopping_payments", kind="once",
                         run_at=1_700_000_100.0))
    assert a.id != b.id and b.toggle == "shopping_payments"


def test_scheduler_notification_legacy_secret_redacted(tmp_path):
    sched = _scheduler(tmp_path)
    sched._conn.execute(
        "INSERT INTO notifications VALUES(?,?,?,?,0)",
        ("n1", 1_700_000_000.0, f"key={SECRET}", "z" * 50000))
    sched._conn.commit()
    page = sched.notifications_page()
    assert SECRET not in page["notifications"][0]["title"]
    assert len(page["notifications"][0]["body"]) <= 5000
