"""Run23 holdouts: dm_macro_parse p95 13.281ms > 5ms.

The parse itself costs ~0.02ms; with reps=4 the stage had
8 samples, so p95 was effectively the max and one coarse
Windows thread_time tick (~15.6ms) failed the target.
Cheap CPU stages now take enough samples for p95 to be a
tail.  The per-call target is unchanged.
"""
import time

from friday.benchmarks import speed as bench
from friday.human.fast_dm import instagram_thread_url, parse_dm_command


def test_timeit_min_samples_honoured_and_corrupt_ignored():
    assert len(bench._timeit(lambda: None, 4,
                             clock=time.thread_time,
                             min_samples=100)) == 100
    assert len(bench._timeit(lambda: None, 4,
                             clock=time.thread_time)) == 4
    for bad in (0, -5, True, "100", None, 2.5):
        assert len(bench._timeit(lambda: None, 4,
                                 clock=time.thread_time,
                                 min_samples=bad)) == 4
    # Cap stays bounded however large the request.
    assert len(bench._timeit(lambda: None, 4,
                             clock=time.thread_time,
                             min_samples=10 ** 9)) == 1000


def test_coarse_clock_tick_no_longer_fails_p95():
    # Simulate Windows thread_time: value only advances in
    # 15.625ms ticks, one tick landing mid-measurement.
    state = {"calls": 0}

    def coarse_clock():
        state["calls"] += 1
        # One tick crosses during the 4th sample pair.
        return 0.015625 if state["calls"] > 7 else 0.0

    samples = bench._timeit(lambda: None, 4, clock=coarse_clock,
                            min_samples=100)
    assert max(samples) >= 15.0  # the tick sample is real
    assert bench.percentile(samples, 95) < 5.0
    # The old 8-sample shape fails the same clock.
    state["calls"] = 0
    old = bench._timeit(lambda: None, 8, clock=coarse_clock)
    assert bench.percentile(old, 95) > 5.0


def test_cheap_cpu_stages_sample_enough_for_p95():
    out = bench.bench_parser_fastpath(4)
    assert out["dm_macro_parse"]["n"] >= 100
    assert out["fastpath_route"]["n"] >= 100
    assert out["dm_macro_parse"]["p95_ms"] <= \
        bench.TARGETS_MS["dm_macro_parse"]
    snap = bench.bench_snapshot(4)
    assert snap["find_exact"]["n"] >= 100


def test_dm_parse_equivalence_and_refusals():
    plan = parse_dm_command(
        "message jasleen on instagram saying hi")
    assert plan is not None
    assert (plan.app, plan.recipient, plan.message) == \
        ("instagram", "jasleen", "hi")
    plan = parse_dm_command(
        "instagram pe jasleen ko message karo: hi")
    assert plan is not None and plan.recipient == "jasleen"
    # Identity guards precompiled in this fix still refuse.
    for text in (
            "message jasleen or priya on instagram saying hi",
            "message uski behen on instagram saying hi",
            "message all friends on instagram saying hi",
            "message jasleen from college on instagram saying hi",
            "message jasleen 2 on instagram saying hi",
            "message jasleen chi tai on instagram saying hi",
            "message jasleen and priya on instagram saying hi",
            "message jasleen on instagram saying hi tomorrow"):
        assert parse_dm_command(text) is None, text
    assert instagram_thread_url("jasleen.k") == \
        "https://www.instagram.com/direct/t/jasleen.k/"
    assert instagram_thread_url("bad handle") == ""
