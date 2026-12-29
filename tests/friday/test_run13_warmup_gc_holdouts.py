"""Run13 shard6: warmup must not trigger GC mid native import.

Run32 coldboot refinement: GC is suspended while a shape
executes (the warmup thread's allocations must never be
the collection trigger), but restored during foreground
yields -- holding it off across yields left the first
real command allocating with no collection for up to
yield-cap x shapes under continuous foreground work.
"""
import gc

from friday import warmup
from friday.conversation import parser as parser_mod


def test_gc_suspended_during_shapes_restored_during_yields():
    gc.enable()
    shape_gc = []
    real_parse = parser_mod.parse

    def spying_parse(*args, **kwargs):
        shape_gc.append(gc.isenabled())
        return real_parse(*args, **kwargs)

    yield_gc = []
    parser_mod.parse = spying_parse
    try:
        warmup.warm_deterministic_lanes(
            sleep=lambda _s: yield_gc.append(gc.isenabled()))
    finally:
        parser_mod.parse = real_parse
    assert shape_gc and not any(shape_gc)
    assert yield_gc and all(yield_gc)
    assert gc.isenabled()


def test_gc_prior_disabled_state_preserved():
    gc.disable()
    try:
        warmup.warm_deterministic_lanes(sleep=lambda _s: None)
        assert not gc.isenabled()
    finally:
        gc.enable()
