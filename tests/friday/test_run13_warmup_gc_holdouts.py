"""Run13 shard6: warmup must not trigger GC mid native import."""
import gc

from friday import warmup


def test_gc_suspended_during_warmup_and_restored():
    gc.enable()
    seen = []
    warmup.warm_deterministic_lanes(
        sleep=lambda _s: seen.append(gc.isenabled()))
    assert seen and not any(seen)
    assert gc.isenabled()


def test_gc_prior_disabled_state_preserved():
    gc.disable()
    try:
        warmup.warm_deterministic_lanes(sleep=lambda _s: None)
        assert not gc.isenabled()
    finally:
        gc.enable()
