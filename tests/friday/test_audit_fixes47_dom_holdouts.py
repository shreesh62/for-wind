"""Audit-fixes47 DOM holdouts: settle/stable verdict honesty.

Fake pages/clocks only.  A corrupt, partial, truncated or
explicit-failure signature must never read as settled; a
non-settled outcome must always carry a typed settle_error;
sanitised bounds must be reported; signatures must not alias
different states or retain page text.  Tests labelled benign
pin behaviour that already held on the base.
"""
from __future__ import annotations

import asyncio
import math

import pytest

from friday.dom_settle import SettleOutcome, _normalise, settle_page
from friday.polling import PollOutcome, bounded_seconds, poll_until
from friday.stability import StabilityOutcome, StabilityStatus

SIG = ["https://x.test/", "complete", "T", 100, 10, 0, 0]


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.slept = []

    def __call__(self):
        return self.now

    async def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds

    def sync_sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


class ScriptedPage:
    def __init__(self, signatures, url="https://x.test/"):
        self._signatures = list(signatures)
        self.url = url
        self.calls = 0

    async def evaluate(self, script):
        idx = min(self.calls, len(self._signatures) - 1)
        self.calls += 1
        value = self._signatures[idx]
        if isinstance(value, BaseException):
            raise value
        return value

    async def wait_for_timeout(self, ms):
        pass


def run_settle(signatures, timeout=0.8, **kw):
    clock = FakeClock()
    page = signatures if hasattr(signatures, "evaluate") \
        else ScriptedPage(signatures)
    outcome = asyncio.run(settle_page(
        page, timeout, clock=clock, sleep=clock.sleep, **kw))
    return outcome, clock


# ------------------------------------------------- corrupt signatures

@pytest.mark.parametrize("sig", [
    [],
    "",
    0,
    False,
    {"error": "navigation failed", "ok": False},
    SIG[:3],                       # partial / truncated
    SIG + [1],                     # extra field
    tuple(SIG),                    # evaluate returns a list
    ["", "complete", "T", 100, 10, 0, 0],
    [123, "complete", "T", 100, 10, 0, 0],
    ["https://x.test/", "", "T", 100, 10, 0, 0],
    ["https://x.test/", "bogus", "T", 100, 10, 0, 0],
    ["https://x.test/", "complete", None, 100, 10, 0, 0],
    ["https://x.test/", "complete", "T", float("nan"), 10, 0, 0],
    ["https://x.test/", "complete", "T", 100, float("inf"), 0, 0],
    ["https://x.test/", "complete", "T", True, 10, 0, 0],
    ["https://x.test/", "complete", "T", 100, -5, 0, 0],
    ["https://x.test/", "complete", "T", -2, 10, 0, 0],
    ["https://x.test/", "complete", "T", 100.5, 10, 0, 0],
    ["https://x.test/", "complete", "T", 10 ** 30, 10, 0, 0],
    ["https://x.test/", "complete", "T", "100", 10, 0, 0],
])
def test_corrupt_dom_signature_never_settles(sig):
    outcome, _ = run_settle([sig])
    assert outcome.settled is False
    assert outcome.timed_out is True
    assert outcome.samples == 0
    assert outcome.error and "signature" in outcome.error
    fields = outcome.fields()
    assert fields["settled"] is False
    assert fields["settle_error"]


@pytest.mark.parametrize("kind,sig", [
    ("scroll", []),
    ("scroll", [0]),
    ("scroll", [0, 0, 0]),
    ("scroll", [float("nan"), 0]),
    ("scroll", [0, float("-inf")]),
    ("scroll", ["0", 0]),
    ("scroll", [True, 0]),
    ("focus", ["INPUT"]),
    ("focus", [1, 2, 3, 4, 5, 6]),
    ("focus", ["", "id", "text", "name", "", ""]),
    ("focus", ["INPUT", "id", "text", "name", "", "", "extra"]),
])
def test_corrupt_scroll_focus_signature_never_settles(kind, sig):
    outcome, _ = run_settle([sig], kind=kind)
    assert outcome.settled is False
    assert outcome.samples == 0
    assert outcome.error


def test_benign_valid_scroll_focus_and_loading_settle():
    # benign: already settled on base; shape validation must
    # not reject legitimate signatures (empty focus = no
    # active element, loading is a real readyState).
    out, _ = run_settle([[0, 120]], kind="scroll")
    assert out.settled is True
    out, _ = run_settle([[]], kind="focus")
    assert out.settled is True
    out, _ = run_settle(
        [["INPUT", "id", "text", "name", "", "form"]],
        kind="focus")
    assert out.settled is True
    out, _ = run_settle(
        [["https://x.test/", "loading", "T", 100, 10, 0, 0]])
    assert out.settled is True
    out, _ = run_settle(
        [["https://x.test/", "complete", "T", 100.0, 10.0,
          0.0, 0.0]])
    assert out.settled is True


def test_invalid_sample_resets_streak_and_recovers():
    outcome, _ = run_settle([SIG, SIG, [], SIG, SIG, SIG])
    assert outcome.settled is True
    assert outcome.attempts == 6
    assert outcome.samples == 5  # invalid sample never counted
    assert outcome.error is None


def test_legacy_nonstring_kind_generic_but_not_failure():
    # benign pin: non-string kind keeps the legacy generic
    # signature seam (browser28 holdout).
    outcome, _ = run_settle([["x" * 1000, 1]], kind=["dom"])
    assert outcome.settled is True
    # ...but an explicit-failure / empty / non-finite generic
    # signature is still unknown, never settled.
    for sig in ({"error": "nav failed"}, {"ok": False}, [],
                {}, "", [float("nan")]):
        outcome, _ = run_settle([sig], kind=["dom"])
        assert outcome.settled is False, sig
        assert outcome.samples == 0, sig


def test_url_changing_during_evaluate_is_unknown_sample():
    class RacePage:
        def __init__(self):
            self.url = "https://x.test/a"

        async def evaluate(self, script):
            self.url = ("https://x.test/b"
                        if self.url.endswith("/a")
                        else "https://x.test/a")
            return list(SIG)

    outcome, _ = run_settle(RacePage())
    assert outcome.settled is False
    assert outcome.samples == 0
    assert outcome.error


# ------------------------------------------------------- fields honesty

@pytest.mark.parametrize("outcome", [
    SettleOutcome(settled=False, timed_out=True),
    SettleOutcome(settled=False),
    SettleOutcome(settled=True, timed_out=True),
    SettleOutcome(settled=False, error=""),
    SettleOutcome(settled=True, error="   "),
    SettleOutcome(settled=True, clamped="false"),
    SettleOutcome(settled=True, attempts="3"),
    SettleOutcome(settled=True, samples=-1),
    SettleOutcome(settled=True, elapsed_s=float("nan")),
    SettleOutcome(settled=True, elapsed_s=float("inf")),
])
def test_fields_nonsettled_always_typed_error(outcome):
    fields = outcome.fields()
    assert fields["settled"] is False
    assert isinstance(fields["settle_error"], str)
    assert fields["settle_error"].strip()


def test_benign_fields_clean_and_timeout_preserved():
    # benign pins from earlier rounds.
    assert SettleOutcome(settled=True, attempts=3,
                         samples=3).fields() == {
        "settled": True, "settle_timed_out": False}
    fields = SettleOutcome(
        settled=False, timed_out=True,
        error="page still changing").fields()
    assert fields["settled"] is False
    assert fields["settle_timed_out"] is True
    assert fields["settle_error"] == "page still changing"


def test_unknown_kind_does_not_echo_input():
    secret = "bogus-secret-token-abcdefghijklmnop"
    outcome, _ = run_settle([SIG], kind=secret)
    assert outcome.settled is False
    assert secret not in (outcome.error or "")
    assert "abcdefghijklmnop" not in str(outcome.fields())
    assert "bogus" not in (outcome.error or "")


# ------------------------------------------------- sanitised bounds

def test_sanitised_stable_samples_reported_clamped():
    outcome, _ = run_settle([SIG], stable_samples=100)
    assert outcome.settled is True
    assert outcome.attempts == 10
    assert outcome.clamped is True
    outcome, _ = run_settle([SIG], stable_samples="3")
    assert outcome.settled is True
    assert outcome.clamped is True
    outcome, _ = run_settle([SIG], stable_samples=1)
    assert outcome.settled is True
    assert outcome.attempts == 2
    assert outcome.clamped is True


@pytest.mark.parametrize("interval,settles", [
    (float("nan"), True), (float("inf"), False), (-5, True),
    (0, True), ("0.05", True), (True, True), (10 ** 400, False),
])
def test_sanitised_interval_reported_clamped(interval, settles):
    # Over-large intervals clamp to the cap, so only two
    # samples fit the deadline: honest timed_out, clamped.
    outcome, _ = run_settle([SIG], interval_s=interval)
    assert outcome.settled is settles
    assert outcome.timed_out is not settles
    assert outcome.clamped is True


def test_benign_valid_interval_not_clamped():
    outcome, _ = run_settle([SIG], interval_s=0.05)
    assert outcome.settled is True
    assert outcome.clamped is False


def test_huge_int_timeout_clamps_to_cap_not_zero():
    outcome, clock = run_settle([SIG], timeout=10 ** 400)
    assert outcome.settled is True
    assert outcome.clamped is True
    assert sum(clock.slept) <= 30.0
    assert bounded_seconds(10 ** 400, default=1.0,
                           maximum=30.0) == 30.0
    assert bounded_seconds(-(10 ** 400), default=1.0,
                           maximum=30.0) == 0.0
    assert bounded_seconds(None, default=10 ** 400,
                           maximum=30.0) == 30.0


# ------------------------------------------------ signature aliasing

def test_normalise_type_aliasing_and_nonfinite():
    assert _normalise(1) != _normalise(1.0)
    assert _normalise([1, 2]) != _normalise((1, 2))
    assert _normalise(b"x") != _normalise(bytearray(b"x"))
    assert _normalise({1, 2}) != _normalise(frozenset({1, 2}))
    assert _normalise([None]) != _normalise(["None"])
    assert _normalise(True) != _normalise(1)
    with pytest.raises(Exception):
        _normalise(float("nan"))
    with pytest.raises(Exception):
        _normalise([float("inf")])

    class SameStrA:
        def __str__(self):
            return "same"

    class SameStrB:
        def __str__(self):
            return "same"

    SameStrB.__name__ = "SameStrA"
    with pytest.raises(Exception):
        _normalise(SameStrA())
    with pytest.raises(Exception):
        _normalise(SameStrB())


def test_normalise_does_not_retain_page_text():
    secret = "private-title-token-abcdefghij"
    assert secret not in repr(_normalise(secret))
    assert secret not in repr(_normalise([secret, "complete"]))


def test_benign_normalise_dict_order_and_long_tail():
    # benign: already held on base.
    assert _normalise({"a": 1, "b": 2}) == \
        _normalise({"b": 2, "a": 1})
    assert _normalise("a" * 100000) != \
        _normalise("a" * 99999 + "b")
    assert _normalise(10 ** 100000)


def test_secret_url_and_title_not_in_outcome():
    # benign: outcome/fields never carried them on base.
    sig = ["https://x.test/?token=SECRETVALUE", "complete",
           "SECRETVALUE title", 100, 10, 0, 0]
    outcome, _ = run_settle(
        [sig], )
    assert outcome.settled is True
    assert "SECRETVALUE" not in repr(outcome)
    assert "SECRETVALUE" not in str(outcome.fields())


# ------------------------------------------------------- polling bounds

def test_poll_frozen_or_backwards_clock_sleep_budget():
    for mode in ("frozen", "backwards"):
        slept = []
        state = {"now": 0.0}

        def clock(state=state, mode=mode):
            if mode == "backwards":
                state["now"] -= 10.0
            return state["now"]

        def sleep(seconds, slept=slept):
            slept.append(seconds)

        outcome = poll_until(
            lambda: (False, None), timeout_s=0.8,
            interval_s=0.1, clock=clock, sleep=sleep)
        assert outcome.timed_out is True
        assert sum(slept) <= 0.8 + 1e-9, (mode, slept)


def test_poll_corrupt_check_shape_is_type_error():
    with pytest.raises(TypeError):
        poll_until(lambda: (True, 1, 2), timeout_s=0,
                   sleep=lambda s: None)
    with pytest.raises(TypeError):
        poll_until(lambda: "ab", timeout_s=0,
                   sleep=lambda s: None)


def test_benign_poll_check_first_and_deadline():
    # benign pins: already-met costs no sleep; timeout is typed.
    clock = FakeClock()
    outcome = poll_until(lambda: (True, 7), timeout_s=0.8,
                         clock=clock, sleep=clock.sync_sleep)
    assert outcome.met is True and outcome.attempts == 1
    assert clock.slept == []
    outcome, clock = run_settle([SIG], timeout=0)
    assert outcome.settled is False
    assert outcome.timed_out is True
    assert outcome.attempts == 1
    assert clock.slept == []


def test_benign_changing_page_never_sleeps_past_deadline():
    sigs = [[*SIG[:3], 100 + i, 10 + i, 0, 0]
            for i in range(50)]
    outcome, clock = run_settle(sigs, timeout=0.8)
    assert outcome.timed_out is True
    assert sum(clock.slept) <= 0.8 + 1e-9


def test_benign_mutated_signature_object_detected():
    mut = list(SIG)

    class MutPage:
        url = "https://x.test/"

        async def evaluate(self, script):
            return mut

    clock = FakeClock()

    async def sleep_mut(seconds):
        clock.now += seconds
        mut[3] += 1

    outcome = asyncio.run(settle_page(
        MutPage(), 0.8, clock=clock, sleep=sleep_mut))
    assert outcome.settled is False
    assert outcome.timed_out is True


# ------------------------------------------------ outcome contradictions

@pytest.mark.parametrize("kwargs", [
    dict(status=StabilityStatus.STABLE, samples=3,
         consecutive=3, required_samples=3,
         last_error="boom", signature_errors=1),
    dict(status=StabilityStatus.TIMED_OUT, samples=2,
         consecutive=1, required_samples=3, signature_errors=5),
    dict(status=StabilityStatus.TIMED_OUT, samples=0,
         consecutive=0, required_samples=3,
         last_signature_hash="a" * 64),
    dict(status=StabilityStatus.TIMED_OUT, samples=3,
         consecutive=3, required_samples=3),
    dict(status=StabilityStatus.CANCELLED, samples=3,
         consecutive=3, required_samples=3),
    dict(status=StabilityStatus.TIMED_OUT, samples=1,
         consecutive=0, required_samples=3,
         last_error="boom", signature_errors=0),
    dict(status=StabilityStatus.TIMED_OUT, samples=10 ** 30,
         consecutive=1, required_samples=3),
    dict(status=StabilityStatus.TIMED_OUT, samples=1,
         consecutive=1, required_samples=10 ** 9),
    dict(status=StabilityStatus.TIMED_OUT, samples=1,
         consecutive=1, required_samples=3, last_error=""),
])
def test_stability_outcome_contradictions_refused(kwargs):
    with pytest.raises(TypeError):
        StabilityOutcome(**kwargs)


def test_poll_outcome_huge_attempts_refused():
    with pytest.raises(TypeError):
        PollOutcome(True, attempts=10 ** 30)


def test_benign_outcome_placeholders_preserved():
    # benign pins from repaircore38.
    assert PollOutcome(met=True).met is True
    assert StabilityOutcome(
        status=StabilityStatus.STABLE).stable is True
    assert math.isfinite(bounded_seconds(
        float("inf"), default=1.0, maximum=30.0))
