"""Suite22 holdouts: benchmark target test failed under
8-shard load (1 failed, 66,288 passed) while every stage
passed isolated with wide margins.  Near-target and
wall-clock target stages now take enough samples for a
p95 tail and report the least-contended of 3 batches;
targets are unchanged, and a genuinely slow stage is
slow in every batch.
"""
import time

from friday.benchmarks import speed as bench


def _durations_clock(durations_ms):
    """Clock whose sample pairs span the given durations."""
    state = {"t": 0.0, "i": 0, "open": False}

    def clock():
        if not state["open"]:
            state["open"] = True
            return state["t"]
        state["open"] = False
        state["t"] += durations_ms[state["i"]] / 1000.0
        state["i"] += 1
        return state["t"]

    return clock


def test_timeit_batches_least_contended():
    # Batch p95s: 100ms (contended), 1ms, 50ms.
    durations = [100.0] * 4 + [1.0] * 4 + [50.0] * 4
    samples = bench._timeit(lambda: None, 4,
                            clock=_durations_clock(durations),
                            batches=3)
    assert all(abs(x - 1.0) < 1e-6 for x in samples)
    # A genuinely slow stage stays slow in every batch.
    durations = [80.0] * 12
    samples = bench._timeit(lambda: None, 4,
                            clock=_durations_clock(durations),
                            batches=3)
    assert abs(bench.percentile(samples, 95) - 80.0) < 1e-6


def test_timeit_batches_corrupt_ignored_and_capped():
    calls = {"n": 0}

    def fn():
        calls["n"] += 1

    for bad in (0, -3, True, "3", None, 2.5):
        calls["n"] = 0
        assert len(bench._timeit(fn, 4, clock=time.thread_time,
                                 batches=bad)) == 4
        assert calls["n"] == 1 + 4  # warmup + one batch
    calls["n"] = 0
    assert len(bench._timeit(fn, 2, clock=time.thread_time,
                             batches=10 ** 9)) == 2
    assert calls["n"] == 1 + 5 * 2  # capped at 5 batches


def test_under_sampled_target_stages_sample_enough():
    snap = bench.bench_snapshot(4)
    assert snap["snapshot_300el"]["n"] >= 40
    assert snap["snapshot_300el"]["p95_ms"] <= \
        bench.TARGETS_MS["snapshot_300el"]
    mem = bench.bench_memory(4)
    assert mem["memory_recall_500"]["n"] >= 10
    assert mem["memory_recall_500"]["p95_ms"] <= \
        bench.TARGETS_MS["memory_recall_500"]
    parser = bench.bench_parser_fastpath(4)
    assert parser["parser"]["n"] >= 40
    assert parser["parser"]["p95_ms"] <= \
        bench.TARGETS_MS["parser"]
