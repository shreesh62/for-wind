"""Resource/no-fry benchmark (VM only: no PC, network, or voice).

Reproduces the perf16 audit measurements: progress snapshot
cost, vision provider concurrency, research fan-out task
count, checkpoint batching, and blocking-timeout orphans.
Fake-clock/sleeper sections are labelled; the rest is real
time. Prints one JSON object.

Usage: python scripts/resource_benchmark.py
"""
from __future__ import annotations

import asyncio
import json
import os
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from friday.overlay.progress import ProgressTracker


def _pct(xs, p):
    if isinstance(p, bool) or not isinstance(p, (int, float)):
        raise ValueError("p must be in [0, 1]")
    try:
        p = float(p)
    except (OverflowError, ValueError):
        raise ValueError("p must be in [0, 1]") from None
    if p != p or not 0.0 <= p <= 1.0:
        raise ValueError("p must be in [0, 1]")
    vals = []
    for x in xs:
        if isinstance(x, bool) or not isinstance(x, (int, float)):
            raise ValueError("xs must be finite numbers")
        try:
            v = float(x)
        except (OverflowError, ValueError):
            raise ValueError("xs must be finite numbers") from None
        if v != v or v in (float("inf"), float("-inf")):
            raise ValueError("xs must be finite numbers")
        vals.append(v)
    vals.sort()
    return vals[min(len(vals) - 1, int(p * len(vals)))] \
        if vals else None


def main() -> int:
    out = {}

    # Progress snapshot cost at the active-task cap.
    tracker = ProgressTracker()
    started = time.perf_counter()
    for i in range(500):
        tracker.create_task(f"task {i}")
    create_ms = (time.perf_counter() - started) * 1000
    times = []
    for _ in range(50):
        started = time.perf_counter()
        tracker.snapshot()
        times.append((time.perf_counter() - started) * 1000)
    out["progress_500_tasks"] = {
        "create_total_ms": round(create_ms, 1),
        "snapshot_p50_ms": round(statistics.median(times), 3),
        "snapshot_p95_ms": round(_pct(times, 0.95), 3)}

    # Vision provider concurrency under 32 concurrent callers.
    from friday.human.vision_loop import VisionClosedLoop
    lock = threading.Lock()
    state = {"cur": 0, "peak": 0, "calls": 0}

    def slow_vision(prompt, path):
        with lock:
            state["cur"] += 1
            state["calls"] += 1
            state["peak"] = max(state["peak"], state["cur"])
        time.sleep(0.15)
        with lock:
            state["cur"] -= 1
        return "{}"

    loop = VisionClosedLoop(vision=slow_vision,
                            vision_timeout_s=10)
    threads = [threading.Thread(
        target=lambda: loop._call_vision("p", "/tmp/x.png"))
        for _ in range(32)]
    started = time.perf_counter()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    out["vision_32_concurrent"] = {
        "calls": state["calls"],
        "peak_provider_concurrency": state["peak"],
        "elapsed_s": round(time.perf_counter() - started, 3)}

    # Research fan-out: live asyncio tasks for 5,000 queries.
    from friday.brain.agents import AgentRuntime
    with tempfile.TemporaryDirectory() as tmp:
        async def planner(goal):
            return {}

        async def executor(plan):
            return {"ok": True}

        runtime = AgentRuntime(Path(tmp), planner=planner,
                               executor=executor)
        stats = {"peak": 0}

        async def researcher(query):
            stats["peak"] = max(stats["peak"],
                                len(asyncio.all_tasks()))
            return query

        started = time.perf_counter()
        results = asyncio.run(runtime.research_parallel(
            [str(i) for i in range(5000)], researcher,
            max_parallel=4, timeout_s=5))
        out["research_5000_queries"] = {
            "elapsed_ms": round(
                (time.perf_counter() - started) * 1000, 1),
            "peak_asyncio_tasks": stats["peak"],
            "results": len(results),
            "run": sum(1 for r in results
                       if not isinstance(r, dict))}
        for i in range(500):
            ref = runtime.store.create(f"goal {i}")
            runtime.store.checkpoint(ref, "plan", {"plan": {}})
        started = time.perf_counter()
        incomplete = runtime.store.incomplete()
        out["checkpoint_incomplete_batch"] = {
            "elapsed_ms": round(
                (time.perf_counter() - started) * 1000, 1),
            "rows_returned": len(incomplete)}

    # Blocking-timeout orphans: thread delta after 20 timeouts.
    from friday.bounded_async import run_async_bounded

    async def blocking():
        time.sleep(0.5)
        return 1

    base = threading.active_count()
    timeouts = 0
    started = time.perf_counter()
    for _ in range(20):
        try:
            run_async_bounded(lambda: blocking(), timeout=0.02)
        except TimeoutError:
            timeouts += 1
    out["blocking_timeouts_x20"] = {
        "timeouts": timeouts,
        "elapsed_s": round(time.perf_counter() - started, 3),
        "active_thread_delta": threading.active_count() - base}
    time.sleep(0.7)
    threads_stopped = threading.active_count() - base <= 0
    out["blocking_timeouts_x20"]["threads_stopped"] = \
        threads_stopped

    try:
        import resource
        out["rss_peak_mb"] = round(
            resource.getrusage(
                resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    except Exception:  # noqa: BLE001 - non-POSIX
        out["rss_peak_mb"] = None
    out["pid"] = os.getpid()
    print(json.dumps(out, indent=2))
    # A benchmark that observed missing timeouts is a failure,
    # not a successful measurement.
    ok = threads_stopped is True and timeouts == 20
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
