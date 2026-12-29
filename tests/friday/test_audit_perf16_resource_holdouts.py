"""perf16 resource/no-fry holdouts.

Each test pins a measured defect: paused-event spam, sparse
step blowup, unbounded vision concurrency, task-per-query
research fan-out, checkpoint growth, stop latency in backoff,
timeout-defeating thread pools, corrupt resource bounds.
"""
import asyncio
import threading
import time
from types import SimpleNamespace

import pytest


# ---------------------------------------------------------- progress


def test_repeated_control_and_note_requests_dedupe():
    from friday.overlay.progress import ProgressTracker
    tracker = ProgressTracker()
    events = []
    tracker.add_listener(lambda e: events.append(e.kind))
    tid = tracker.create_task("x")
    tracker.task_started(tid)
    events.clear()
    for _ in range(100):
        assert tracker.request_pause(tid)
    assert events == ["paused"]
    events.clear()
    for _ in range(100):
        assert tracker.request_cancel(tid)
    assert events == ["cancel_requested"]
    assert tracker.get(tid)["state"] == "cancelling"

    tracker2 = ProgressTracker()
    events2 = []
    tracker2.add_listener(lambda e: events2.append(e.kind))
    tid2 = tracker2.create_task("y")
    tracker2.task_started(tid2)
    events2.clear()
    for _ in range(1000):
        tracker2.note(tid2, "same detail")
    assert events2 == ["note"]
    tracker2.note(tid2, "same detail", state="verifying")
    assert events2 == ["note", "note"]  # state change still lands


def test_sparse_step_index_cannot_materialise_10k_steps():
    from friday.overlay.progress import ProgressTracker
    tracker = ProgressTracker()
    tid = tracker.create_task("big")
    tracker.task_started(tid)
    tracker.step_started(tid, 10000, action="click")
    assert tracker.get(tid)["steps"] == []
    tracker.step_started(tid, 999, action="click")
    assert len(tracker.get(tid)["steps"]) == 1000


# ---------------------------------------------------------- vision
def test_vision_provider_concurrency_is_globally_bounded():
    from friday.human.vision_loop import VisionClosedLoop
    lock = threading.Lock()
    state = {"cur": 0, "peak": 0, "calls": 0}

    def slow(prompt, path):
        with lock:
            state["cur"] += 1
            state["calls"] += 1
            state["peak"] = max(state["peak"], state["cur"])
        time.sleep(0.15)
        with lock:
            state["cur"] -= 1
        return "{}"

    loop = VisionClosedLoop(vision=slow, vision_timeout_s=5)
    threads = [threading.Thread(
        target=lambda: loop._call_vision("p", "/tmp/x.png"))
        for _ in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert state["calls"] == 16
    assert state["peak"] <= 4


def test_vision_timeout_orphans_count_against_bound():
    from friday.human.vision_loop import VisionClosedLoop
    lock = threading.Lock()
    state = {"calls": 0}

    def slow(prompt, path):
        with lock:
            state["calls"] += 1
        time.sleep(0.4)
        return "{}"

    loop = VisionClosedLoop(vision=slow, vision_timeout_s=0.05)
    errors = []

    def call():
        try:
            loop._call_vision("p", "/tmp/nonexistent.png")
        except Exception as exc:  # noqa: BLE001
            errors.append(type(exc).__name__)

    threads = [threading.Thread(target=call) for _ in range(16)]
    started = time.monotonic()
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)
    assert time.monotonic() - started < 1.0
    assert len(errors) == 16
    assert state["calls"] <= 4
    time.sleep(0.5)  # let orphans release slots


def test_vision_corrupt_bounds_sanitised():
    from friday.human.vision_loop import VisionClosedLoop
    loop = VisionClosedLoop(max_vision_calls=float("inf"),
                            cache_size=10 ** 9,
                            vision_timeout_s=None)
    assert loop.max_vision_calls == 2
    assert loop._cache_size == 256
    assert loop.vision_timeout_s == 12.0


# ---------------------------------------------------------- agents
def test_research_parallel_worker_pool_not_task_per_query(tmp_path):
    from friday.brain.agents import AgentRuntime

    async def planner(goal):
        return {}

    async def executor(plan):
        return {"ok": True}

    runtime = AgentRuntime(tmp_path, planner=planner,
                           executor=executor)
    stats = {"peak": 0}

    async def researcher(query):
        stats["peak"] = max(stats["peak"],
                            len(asyncio.all_tasks()))
        return query

    results = asyncio.run(runtime.research_parallel(
        [str(i) for i in range(5000)], researcher,
        max_parallel=4, timeout_s=5))
    assert len(results) == 5000
    assert results[:256] == [str(i) for i in range(256)]
    assert "budget" in results[256]["error"]
    assert stats["peak"] <= 8


def test_checkpoint_history_pruned_and_incomplete_batched(tmp_path):
    from friday.brain.agents import CheckpointStore
    store = CheckpointStore(tmp_path)
    for i in range(260):
        ref = store.create(f"goal {i}")
        store.checkpoint(ref, "curate", {"verified": True},
                         status="done")
    rows = store._conn.execute(
        "SELECT COUNT(*) c FROM agent_tasks"
        " WHERE status='done'").fetchone()["c"]
    assert rows <= CheckpointStore.MAX_HISTORY_ROWS
    for i in range(80):
        ref = store.create(f"running {i}")
        store.checkpoint(ref, "plan", {"plan": {}})
    assert len(store.incomplete()) == CheckpointStore.MAX_BATCH
    # Duplicate create (concurrent same id) resumes, not crashes
    # or resets checkpointed state.
    ref = store.create("dup", ref="fixed-id")
    store.checkpoint(ref, "plan", {"plan": {"steps": []}})
    assert store.create("dup again", ref="fixed-id") == "fixed-id"
    assert store.get("fixed-id")["state"] == {"plan": {"steps": []}}


# ---------------------------------------------------------- supervisor


def test_supervisor_interval_floor_and_policy_sanitised():
    import math
    from friday.daemon.supervisor import (
        LoopSupervisor, RestartPolicy)
    sup = LoopSupervisor()
    loop = sup.add("x", lambda: None, 1e-9, policy=RestartPolicy(
        initial_backoff_s=0, window_s=math.nan,
        max_restarts=10 ** 9))
    assert loop.interval_s >= 0.05
    assert loop.policy.initial_backoff_s >= 0.01
    assert loop.policy.window_s == 300.0
    assert loop.policy.max_restarts <= 1000


# ---------------------------------------------------------- mechanisms
def test_heartbeat_restart_after_stop_and_tick_errors():
    from friday.mechanisms import Heartbeat
    beats = [0]

    def tick():
        beats[0] += 1
        time.sleep(0.2)
        return {}

    hb = Heartbeat(tick, interval_s=0.01)
    assert hb.interval_s >= 0.05
    assert hb.start()
    time.sleep(0.08)
    hb.stop(timeout=0.01)  # tick still in flight
    assert hb.start()  # restart must not be silently lost
    deadline = time.time() + 3
    while time.time() < deadline and beats[0] < 2:
        time.sleep(0.02)
    assert beats[0] >= 2
    assert hb.stop(timeout=2)

    calls = [0]

    def flaky():
        calls[0] += 1
        if calls[0] == 1:
            raise RuntimeError("boom")
        return {}

    hb2 = Heartbeat(flaky, interval_s=0.05)
    hb2.start()
    deadline = time.time() + 3
    while time.time() < deadline and calls[0] < 3:
        time.sleep(0.02)
    hb2.stop(timeout=2)
    assert calls[0] >= 3  # thread survived the throwing tick


def test_observe_cache_lru_bounded():
    from friday.mechanisms import ObserveCache
    cache = ObserveCache()
    for i in range(500):
        cache.observe(f"goal {i}", "snap", [{"a": 1}])
    assert len(cache._cache) == ObserveCache.MAX_ENTRIES
    assert cache.replay(
        "goal 499", "snap",
        execute=lambda steps: {"ok": True})["status"] == "replayed"
    assert cache.replay(
        "goal 0", "snap",
        execute=lambda steps: {"ok": True})["status"] == "cache_miss"


# ---------------------------------------------------------- terminal
def test_terminal_corrupt_bounds_and_cap(tmp_path):
    from friday.terminal.runner import TerminalRunner
    runner = TerminalRunner(tmp_path, max_concurrent=10 ** 9,
                            max_output_chars=0)
    assert runner._sem._value == 16
    assert runner.max_output_chars == 100
    text, truncated = runner._cap("x" * 1000)
    assert truncated and len(text) < 200
    runner2 = TerminalRunner(tmp_path, max_output_chars=-5)
    text2, _ = runner2._cap("x" * 1000)
    assert len(text2) < 200


# ---------------------------------------------------------- retention
def test_retention_sweeps_throttled_per_directory(monkeypatch,
                                                   tmp_path):
    from friday.verification import screenshot_evidence as se
    calls = {"evidence": 0, "temp": 0}
    monkeypatch.setattr(
        se, "sweep_evidence",
        lambda **kw: calls.__setitem__(
            "evidence", calls["evidence"] + 1))
    monkeypatch.setattr(
        se, "sweep_stale_temp_captures",
        lambda **kw: calls.__setitem__(
            "temp", calls["temp"] + 1))
    monkeypatch.setenv("FRIDAY_EVIDENCE_DIR", str(tmp_path / "ev"))
    monkeypatch.setenv("JARVIS_TEMP_CAPTURE_DIR",
                       str(tmp_path / "tmp"))
    se._RETENTION_LAST.clear()
    for _ in range(20):
        se._run_retention_quietly()
    assert calls == {"evidence": 1, "temp": 1}
    monkeypatch.undo()
    # Corrupt env caps fall back instead of crashing int(inf).
    report = se.sweep_evidence(
        tmp_path, environ={"JARVIS_EVIDENCE_MAX_FILES": "inf",
                           "JARVIS_EVIDENCE_MAX_AGE_DAYS": "inf"},
        dry_run=True)
    assert report["skipped_reason"] == "not_jarvis_owned"


# ---------------------------------------------------------- bounded async
def test_bounded_async_blocking_orphans_capped():
    from friday.bounded_async import run_async_bounded

    async def blocking():
        time.sleep(0.5)
        return 1

    base = threading.active_count()
    timeouts = 0
    for _ in range(20):
        try:
            run_async_bounded(lambda: blocking(), timeout=0.02)
        except TimeoutError:
            timeouts += 1
    assert timeouts == 20
    assert threading.active_count() - base <= 10
    time.sleep(0.7)


def test_bounded_async_factory_not_created_when_refused():
    from friday.bounded_async import MAX_WORKERS, run_async_bounded
    gate = threading.Event()

    async def blocking():
        gate.wait(5)
        return 1

    def call():
        try:
            run_async_bounded(lambda: blocking(), timeout=5)
        except Exception:  # noqa: BLE001
            pass

    threads = [threading.Thread(target=call)
               for _ in range(MAX_WORKERS)]
    for t in threads:
        t.start()
    time.sleep(0.3)
    created = [False]

    def factory():
        created[0] = True

        async def coro():
            return 1
        return coro()

    with pytest.raises(TimeoutError):
        run_async_bounded(factory, timeout=0.05)
    assert created[0] is False
    gate.set()
    for t in threads:
        t.join(timeout=5)


def test_decomposer_and_requirements_timeouts_are_real():
    from friday.planner.llm_decomposer import LLMDecomposer
    from friday.planner.requirements import RequirementsDiscovery

    class SlowRouter:
        async def complete(self, *args, **kwargs):
            await asyncio.sleep(2)
            return SimpleNamespace(text="[]")

    started = time.monotonic()
    result = LLMDecomposer(SlowRouter()).decompose_sync(
        "goal", timeout_s=0.05)
    assert time.monotonic() - started < 1.0
    assert not result.from_llm and result.steps

    started = time.monotonic()
    req = RequirementsDiscovery(
        model_router=SlowRouter()).discover(
            "goal", timeout_s=0.05)
    assert time.monotonic() - started < 1.0
    assert req.requirements


def test_operator_prefetch_shared_deadline():
    from friday.operator import Operator
    from friday.planner.requirements import RequirementSet
    op = object.__new__(Operator)
    op._browser_strategy = None
    op._memory = None
    op._max_iterations = 1
    op._prefetch_timeout_s = 0.1
    op._observer = SimpleNamespace(snapshot=lambda: None)
    op._recall_context = lambda goal: ""
    op._begin_goal = lambda goal: None
    op._verify_requirements = lambda req, res: None
    op._build_summary = lambda *a: "summary"
    op._remember_outcome = lambda outcome: None

    def slow_discover(goal, ctx):
        time.sleep(2)
        return RequirementSet(goal=goal, requirements=[])

    plan_calls = [0]

    def slow_plan(goal, env=None, ctx="", **kwargs):
        plan_calls[0] += 1
        if plan_calls[0] == 1:
            time.sleep(2)
            return None
        return SimpleNamespace(total_steps=0, skipped_steps=0)

    op._discovery = SimpleNamespace(
        discover=slow_discover,
        _fallback=lambda goal: RequirementSet(
            goal=goal, requirements=[], reasoning="fallback"))
    op._planner = SimpleNamespace(plan=slow_plan)
    op._executor = SimpleNamespace(execute_plan=lambda plan, goal:
                                   SimpleNamespace(
                                       blocked=False, step_log=[],
                                       created_files=[],
                                       final_content="",
                                       evidence=None))
    started = time.monotonic()
    outcome = op.run("goal")
    assert time.monotonic() - started < 1.0
    assert outcome.trace


def test_web_agent_decide_timeout_is_real():
    from friday.capabilities.web_agent import WebAgent
    agent = object.__new__(WebAgent)
    agent._decide_timeout_s = 0.05

    class SlowRouter:
        async def complete(self, *args, **kwargs):
            await asyncio.sleep(2)
            return SimpleNamespace(text="{}")

    agent._router = SlowRouter()
    started = time.monotonic()
    decision = agent._decide("goal", "https://x", "t", [], [])
    assert time.monotonic() - started < 1.0
    assert decision["action"] == "stuck"
