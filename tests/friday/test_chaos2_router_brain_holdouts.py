"""Chaos round 2 router/brain holdouts: concurrency + ownership.

Each test pins a general invariant found by literal read of
friday/router + friday/brain, not a specific task shape.
"""
from __future__ import annotations

import asyncio
import sys
import threading
import time



def _run_threads(fn, count):
    barrier = threading.Barrier(count)
    errors = []

    def worker(i):
        try:
            barrier.wait(timeout=10)
            fn(i)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    old = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    try:
        threads = [threading.Thread(target=worker, args=(i,))
                   for i in range(count)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
    finally:
        sys.setswitchinterval(old)
    assert [t.is_alive() for t in threads] == \
        [False] * count
    assert errors == []


def test_quota_reservation_blocks_concurrent_overspend(tmp_path):
    from friday.router import ProviderRegistry, QuotaLedger, Role
    from dataclasses import replace
    reg = ProviderRegistry()
    base = reg.get("openrouter")
    spec = replace(base, quota=replace(base.quota, rpd=1, rpm=None))
    ledger = QuotaLedger(tmp_path)
    first = ledger.reserve(spec, Role.PLANNER, est_tokens=10,
                           model_id="m:free")
    assert first is not None
    # A second in-flight attempt must see the reservation, not
    # just recorded usage: headroom and reserve both refuse.
    assert ledger.reserve(spec, Role.PLANNER, est_tokens=10,
                          model_id="m:free") is None
    allowed, _why = ledger.headroom(spec, Role.PLANNER,
                                    model_id="m:free")
    assert allowed is False
    ledger.release_reservation(first)
    assert ledger.reserve(spec, Role.PLANNER, est_tokens=10,
                          model_id="m:free") is not None


def test_health_observe_concurrent_samples_not_lost():
    from friday.router.quota import HealthStore
    store = HealthStore()
    per_thread = 200

    def observe(_i):
        for _ in range(per_thread):
            store.observe("p", "m", ok=False, latency_s=0.1,
                          error_kind="server", now=1_000_000.0)

    _run_threads(observe, 8)
    health = store.health("p", "m")
    breaker = store.breaker("p", "m")
    assert health.samples == 8 * per_thread
    assert breaker.consecutive_failures == 8 * per_thread


def test_breaker_half_open_probe_claimed_once():
    from friday.router.quota import Breaker
    breaker = Breaker(state="half_open")
    results = []
    lock = threading.Lock()

    def claim(_i):
        allowed, _why = breaker.allows(1_000_000.0)
        with lock:
            results.append(allowed)

    _run_threads(claim, 32)
    assert results.count(True) == 1
    assert results.count(False) == 31


def test_vault_status_returns_copy(tmp_path):
    from friday.profile import CredentialBroker, InMemoryBackend, Profile
    from friday.router import RouterService
    profile = Profile(user_name="T")
    svc = RouterService(profile,
                        CredentialBroker(profile, InMemoryBackend()),
                        tmp_path)
    svc.store_key("nvidia", "nvapi-7f3a9c1e8b2d4a6f9c1e3b5d7a9f2c4e")
    status = svc.vault.status("nvidia")
    assert status.saved is True
    status.saved = False
    status.state = "green"
    fresh = svc.vault.status("nvidia")
    assert fresh.saved is True
    assert fresh.state == "saved"
    assert fresh.code == ""


def test_lifecycle_concurrent_pin_single_entry():
    from friday.router import Lifecycle, Role
    life = Lifecycle()

    def pin(_i):
        for _ in range(50):
            life.pin(Role.EXECUTOR, "nvidia", "model-a")

    _run_threads(pin, 8)
    entries = [e for e in life.chains[Role.EXECUTOR]
               if e.key() == ("nvidia", "model-a")]
    assert len(entries) == 1
    assert entries[0].pinned is True


def test_brain_quota_inflight_claimed_once(tmp_path):
    from friday.brain import PrivacyClass, PrivacyRouter, QuotaExceeded
    from friday.brain.providers import QuotaLedger as BrainLedger
    from friday.models.router import ModelResponse
    from friday.profile import Profile

    profile = Profile(user_name="T", settings={
        "brain.public_provider": "gemini",
        "brain.public_daily_quota": 1,
    })
    calls = []
    entered = threading.Event()
    release = threading.Event()

    start_barrier = threading.Barrier(4)

    class FakeRouter:
        def get_available_providers(self):
            # Release all callers into the quota check together.
            start_barrier.wait(timeout=10)
            return ["gemini"]

        async def complete(self, prompt, **kwargs):
            calls.append(prompt)
            entered.set()
            await asyncio.to_thread(release.wait, 10)
            return ModelResponse(text="ok", model_used="m",
                                 provider="gemini", tokens_used=1)

    router = PrivacyRouter(FakeRouter(), profile,
                           BrainLedger(tmp_path))
    outcomes = []

    def call():
        try:
            router.complete_sync("research black holes",
                                 privacy=PrivacyClass.PUBLIC,
                                 timeout_s=15)
            outcomes.append("ok")
        except QuotaExceeded:
            outcomes.append("quota")
        except BaseException as exc:  # noqa: BLE001
            outcomes.append(type(exc).__name__)

    threads = [threading.Thread(target=call) for _ in range(4)]
    for t in threads:
        t.start()
    assert entered.wait(timeout=10)
    time.sleep(0.5)
    release.set()
    for t in threads:
        t.join(timeout=20)
    assert outcomes.count("ok") == 1, outcomes
    assert outcomes.count("quota") == 3, outcomes
    assert len(calls) == 1


def test_agent_same_task_concurrent_runs_execute_once(tmp_path):
    from friday.brain import AgentRuntime
    executions = []

    async def planner(goal):
        return {"steps": []}

    async def executor(plan):
        executions.append(1)
        await asyncio.sleep(0.2)
        return {"ok": True, "steps": []}

    runtime = AgentRuntime(tmp_path, planner=planner,
                           executor=executor)

    async def both():
        return await asyncio.gather(
            runtime.run_goal("do the thing", task_id="task-1"),
            runtime.run_goal("do the thing", task_id="task-1"))

    results = asyncio.run(both())
    assert len(executions) == 1
    assert [r["status"] for r in results] == ["done", "done"]


def test_scheduler_update_while_claimed_cannot_double_fire(tmp_path):
    from friday.brain import Job, Scheduler
    from friday.profile import Profile, ProfileGate
    now = [1_700_000_000.0]
    profile = Profile(user_name="T", autonomy_preset="limitless")
    sched = Scheduler(tmp_path, ProfileGate(profile),
                      runner=lambda job: {"status": "done"},
                      clock=lambda: now[0])
    job = sched.create(Job(goal="open gmail", toggle="email",
                           kind="once", run_at=now[0] + 60))
    claimed = sched.get(job.id)
    assert sched._claim(claimed, now[0]) is True
    # Edit during the run is allowed and wins, but the lease
    # stays: no second tick may claim/fire the edited job
    # while the old run is still executing.
    sched.update(job.id, goal="open maps", run_at=now[0] - 1)
    assert sched.get(job.id).goal == "open maps"
    rival = sched.get(job.id)
    assert sched._claim(rival, now[0]) is False
    # The old runner's outcome is superseded, not overwriting.
    assert sched._save(claimed) is False
