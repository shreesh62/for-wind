"""Audit perf16 holdouts: settle-helper performance fixes.

Fake clocks/pages/discoveries only.  The fixes must not
change proof semantics: same sample counts, same slept
bounds, same hash values, timeout/unknown still typed and
never success -- only wasted per-sample work is removed
(signature hashing, element_signature sort, motor
signatures that cannot affect the outcome) and a derived
DOM interval that made tiny timeouts unable to settle.
"""
from __future__ import annotations

import asyncio
import math
from types import SimpleNamespace

import pytest

from friday.dom_settle import _normalise, settle_page
from friday.motor.settle import element_signature, settle_poll
from friday.stability import signature_hash, wait_for_stable


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.slept = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds

    async def asleep(self, seconds):
        self.sleep(seconds)


# ------------------------------------------------- signature hashing

# Golden values from the pre-perf16 implementation: the
# fast paths must feed byte-identical input to SHA-256.
@pytest.mark.parametrize("value,expected", [
    (None, "9ae7ec3c61fc705f558b2dabf8cea56fdc1a10ecd780b"
           "3d2bce4532adc84a359"),
    (True, "edc21313d8cf1c0b292cfa221a279f7dc0730b0a128a95"
           "7b7ede5cd25f2f12d7"),
    (0, "1355e78f0001de370d1b69acdd913dddc204c9137c2f1de4c"
        "7bfa0377a25aebf"),
    (-256, "859468142f0308e4fe3902773a7507119b04f4cfa953d5"
           "3682080b6492967837"),
    (65536, "f3d006b9bd85ed3c092cf9d7a09e5642cdf8e9c1d6e7a"
            "baeeddf13432056004d"),
    ("x", "6c434b140f9bfff3f266a39c1aabd40c10cee80f35b2ded"
          "b50d5d61aac2c4be7"),
    ([1, 2, "a"], "06a099d1c697d5f17d1a88b39ebeb2d07511e75"
                  "6dec9f4e0fc6137751ec95f5e"),
    ({"a": 1, "b": [2]},
     "3b3c6698b6fcd106c4a1d82b8d07d8089ca44a781bccf82fe43f"
     "8f2c4461ba29"),
    ({1, 2, 3}, "9749927c92c6c07f7602e5e11c72f500f5963870a"
                "2ade08f4ee4bca05548886b"),
])
def test_signature_hash_values_unchanged(value, expected):
    assert signature_hash(value) == expected


def test_signature_hash_subclasses_and_limits_unchanged():
    class Text(str):
        pass

    class Items(list):
        pass

    class Count(int):
        pass

    assert signature_hash(Text("x")) == signature_hash("x")
    assert signature_hash(Items([1, 2])) == \
        signature_hash([1, 2])
    assert signature_hash(Count(7)) == signature_hash(7)
    assert signature_hash([Text("a"), Count(1)]) == \
        signature_hash(["a", 1])
    with pytest.raises(ValueError):
        signature_hash(list(range(200_000)))
    deep = current = []
    for _ in range(60):
        nxt = []
        current.append(nxt)
        current = nxt
    with pytest.raises(ValueError):
        signature_hash(deep)
    with pytest.raises(ValueError):
        signature_hash([object()])
    with pytest.raises(ValueError):
        signature_hash(math.nan)


def test_stability_counts_unchanged():
    clock = FakeClock()
    out = wait_for_stable(
        lambda: "x", timeout_s=0.8, interval_s=0.1,
        stable_samples=3, clock=clock, sleep=clock.sleep)
    assert out.stable and out.samples == 3
    assert sum(clock.slept) == pytest.approx(0.2)


# ------------------------------------------------- element signature

def _el(name, x=0, **kw):
    return SimpleNamespace(
        name=name, role=kw.get("role", "button"),
        bounds=kw.get("bounds", SimpleNamespace(
            x=x, y=0, w=40, h=40)),
        enabled=kw.get("enabled", True),
        value=kw.get("value", ""))


def test_element_signature_order_insensitive_with_none_rect():
    a = _el("A", bounds=None)
    b = _el("A", x=10)
    c = _el("B", x=20)
    assert element_signature([a, b, c]) == \
        element_signature([c, b, a])
    # None rect is distinct from a real rect, duplicates
    # are kept (multiset), empty is unknown.
    assert element_signature([a]) != element_signature([b])
    assert len(element_signature([b, b])) == 2
    assert element_signature([]) is None
    assert element_signature(None) is None


def test_element_signature_defaults_and_coercion_unchanged():
    bare = SimpleNamespace()
    # Unknown enabled is not enabled; identity extras append.
    assert element_signature([bare]) == \
        (("", "", None, False, "", 0, "", 0, "", 0, "",
          (None, None, None)),)
    odd = SimpleNamespace(name=0, role=None, bounds=None,
                          enabled=1, value=None)
    assert element_signature([odd]) == \
        (("<non-text>", "<non-text>", None, False,
          "<non-text>", 10, "", 10, "", 10, "",
          (None, None, None)),)
    # Bounds missing axes: unknown signature, never stable.
    assert element_signature([SimpleNamespace(
        name="A", role="r", bounds=SimpleNamespace(x=1),
        enabled=True, value="")]) is None


def test_nan_bounds_never_stable():
    clock = FakeClock()
    nan_el = [_el("A", bounds=SimpleNamespace(
        x=math.nan, y=0, w=40, h=40))]
    out = settle_poll(
        lambda: nan_el, timeout_s=0.4, wait=clock.sleep,
        clock=clock,
        baseline_signature=element_signature([_el("Home")]),
        signature=element_signature)
    assert not out.met and out.timed_out
    assert sum(clock.slept) == pytest.approx(0.4)


# ------------------------------------------------- motor signature cost

def _counting_signature(calls):
    def signature(elements):
        calls["i"] += 1
        return element_signature(elements)
    return signature


def test_conclusive_only_never_computes_signature():
    clock, calls = FakeClock(), {"i": 0}

    def raising_signature(elements):
        calls["i"] += 1
        raise RuntimeError("signature walk broke")

    out = settle_poll(
        lambda: [_el("Marker")], timeout_s=0.4,
        wait=clock.sleep, clock=clock,
        conclusive=lambda els: True,
        signature=raising_signature)
    # A signature that cannot affect the outcome must not
    # block (or tax) a conclusive proof.
    assert out.met and out.attempts == 1 and calls["i"] == 0
    assert clock.slept == []

    clock, calls = FakeClock(), {"i": 0}
    out = settle_poll(
        lambda: [_el("Marker")], timeout_s=0.4,
        wait=clock.sleep, clock=clock,
        conclusive=lambda els: False,
        signature=_counting_signature(calls))
    assert not out.met and out.timed_out
    assert out.attempts == 5 and calls["i"] == 0
    assert sum(clock.slept) == pytest.approx(0.4)
    # Judged not-conclusive is not "unknown discovery".
    assert out.settle_error == ""


def test_require_stable_skips_signature_until_conclusive():
    clock, calls = FakeClock(), {"i": 0}
    script = [[_el("Waiting")], [_el("Waiting")],
              [_el("Done")], [_el("Done")]]
    state = {"i": 0}

    def discover():
        entry = script[min(state["i"], len(script) - 1)]
        state["i"] += 1
        return entry

    out = settle_poll(
        discover, timeout_s=0.4, wait=clock.sleep,
        clock=clock,
        conclusive=lambda els: els[0].name == "Done",
        require_stable=True,
        signature=_counting_signature(calls))
    # Same met/attempts/slept as computing every signature:
    # two waiting polls, then conclusive+stable on the
    # second Done sample.  Signature paid only twice.
    assert out.met and out.attempts == 4
    assert clock.slept == [0.1, 0.1, 0.1]
    assert calls["i"] == 2


def test_signature_failure_on_conclusive_sample_is_unknown():
    clock = FakeClock()
    calls = {"i": 0}

    def flaky_signature(elements):
        calls["i"] += 1
        if calls["i"] == 1:
            raise RuntimeError("uia walk broke")
        return element_signature(elements)

    out = settle_poll(
        lambda: [_el("Done")], timeout_s=0.4,
        wait=clock.sleep, clock=clock,
        conclusive=lambda els: True, require_stable=True,
        signature=flaky_signature)
    # First conclusive sample unmeasurable: stability must
    # restart, so this settles on the third poll, not the
    # second, and the recovered outcome carries no error.
    assert out.met and out.attempts == 3
    assert out.settle_error == ""


def test_empty_conclusive_stable_sample_is_unknown():
    clock = FakeClock()
    out = settle_poll(
        lambda: [], timeout_s=0.4, wait=clock.sleep,
        clock=clock, conclusive=lambda els: True,
        require_stable=True, signature=element_signature)
    assert not out.met and out.timed_out
    assert "unknown" in out.settle_error


def test_baseline_mode_still_signs_every_poll():
    clock, calls = FakeClock(), {"i": 0}
    out = settle_poll(
        lambda: [_el("Home")], timeout_s=0.4,
        wait=clock.sleep, clock=clock,
        baseline_signature=element_signature([_el("Home")]),
        signature=_counting_signature(calls))
    assert not out.met and out.timed_out
    assert calls["i"] == out.attempts == 5


# ------------------------------------------------- DOM settle

class _Page:
    def __init__(self, sigs):
        self.sigs = sigs
        self.calls = 0
        self.url = "https://example.test/"

    async def evaluate(self, script):
        idx = min(self.calls, len(self.sigs) - 1)
        self.calls += 1
        return self.sigs[idx]


_SIG = ["https://example.test/", "complete", "T", 100, 10, 0, 0]


def _settle(page, timeout, **kw):
    clock = FakeClock()
    out = asyncio.run(settle_page(
        page, timeout, clock=clock, sleep=clock.asleep, **kw))
    return out, clock


@pytest.mark.parametrize("timeout", [0.04, 0.03, 0.01])
def test_dom_tiny_timeout_can_settle(timeout):
    # Regression: the derived-interval floor left room for
    # only 2 of 3 samples, so stable pages always timed out.
    out, clock = _settle(_Page([_SIG]), timeout)
    assert out.settled and out.attempts == 3
    assert sum(clock.slept) == pytest.approx(timeout)


def test_dom_tiny_timeout_never_stable_still_typed():
    changing = [[*_SIG[:3], i, i, 0, 0] for i in range(20)]
    out, clock = _settle(_Page(changing), 0.04)
    assert not out.settled and out.timed_out
    assert out.error and "settle_timed_out" in out.error
    assert sum(clock.slept) <= 0.04 + 1e-9


def test_dom_explicit_interval_left_alone():
    out, clock = _settle(_Page([_SIG]), 0.04, interval_s=0.04)
    assert not out.settled and out.timed_out
    assert out.attempts == 2
    assert sum(clock.slept) == pytest.approx(0.04)


@pytest.mark.parametrize("timeout,slept", [
    (1.5, 0.2), (0.8, 0.2), (0.3, 0.08), (0.2, 0.08)])
def test_dom_normal_timeouts_unchanged(timeout, slept):
    out, clock = _settle(_Page([_SIG]), timeout)
    assert out.settled and out.attempts == 3
    assert sum(clock.slept) == pytest.approx(slept)


def test_dom_normalise_huge_dict_capped():
    huge = {str(i): i for i in range(100_000)}
    # Past the digest budget: unknown sample, never a
    # truncated prefix that could collide as settled.
    with pytest.raises(ValueError):
        _normalise(huge)
