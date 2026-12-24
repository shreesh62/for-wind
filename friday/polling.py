"""Bounded poll-until-condition waits (audit sleeps13, poll14).

Fixed settle sleeps ("sleep 2s, hope the UI changed") are replaced
by polling an observable condition with a deadline: the common
case returns as soon as the condition is met, the worst case is
the old fixed sleep, and a timeout is a typed outcome the caller
must report honestly -- never silently treated as success.

``check`` returns ``(met, value)``; ``value`` is the last observed
value either way, so callers can report what was actually seen on
timeout.  Exceptions from ``check``, ``cancelled`` and ``sleep``
propagate: an unreadable condition is unknown, not met, and the
caller decides how to type it.  ``cancelled`` is consulted before
every check (so also after every sleep); cancellation returns
``cancelled=True, met=False``.  A condition met on the same pass
that cancellation lands still reports met: the observation is
real either way.

Bounds are sanitised, never trusted (poll14): a non-finite or
over-large ``timeout_s`` is clamped to ``MAX_TIMEOUT_S`` so it
cannot create an unbounded wait, NaN/negative timeouts check
once and report ``timed_out``, and a NaN/non-positive interval
falls back to the default interval instead of crashing or
busy-spinning.  ``PollOutcome.clamped`` records that the
requested bound was not honoured as given.  Attempts are also
capped so a no-op/fake sleeper (tests, simulated surfaces)
cannot busy-spin for the whole wall-clock deadline, and a clock
that jumps backwards cannot extend the total slept time past
roughly the timeout: every sleep is at most the (sanitised)
interval and never past the deadline.
"""
from __future__ import annotations

import asyncio
import math
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Optional, Tuple

Check = Callable[[], Tuple[bool, Any]]
AsyncCheck = Callable[[], Awaitable[Tuple[bool, Any]]]

#: Hard ceiling for any single poll wait.  A caller asking for
#: infinity (or a corrupt huge value) gets a bounded, typed
#: timeout instead of a thread pinned forever.
MAX_TIMEOUT_S = 3600.0
DEFAULT_INTERVAL_S = 0.05
_MIN_INTERVAL_S = 0.001
_MAX_ATTEMPTS = 100_000


@dataclass(frozen=True)
class PollOutcome:
    met: bool
    value: Any = None
    attempts: int = 0
    elapsed_s: float = 0.0
    timed_out: bool = False
    cancelled: bool = False
    #: True when timeout/interval had to be sanitised (non-finite,
    #: negative, over the ceiling): the wait that ran is not the
    #: wait that was asked for, and callers may say so.
    clamped: bool = False

    def __post_init__(self) -> None:
        # A corrupt outcome ("false" met, 1 timed_out) must not
        # read as a met/timed-out condition downstream.
        for name in ("met", "timed_out", "cancelled", "clamped"):
            if not isinstance(getattr(self, name), bool):
                raise TypeError(f"PollOutcome.{name} is not bool")
        if self.met and (self.timed_out or self.cancelled):
            raise TypeError(
                "PollOutcome is contradictory: met beside "
                "timed_out/cancelled")
        if self.timed_out and self.cancelled:
            raise TypeError(
                "PollOutcome is contradictory: timed_out "
                "beside cancelled")
        if isinstance(self.attempts, bool) or not isinstance(
                self.attempts, int) or self.attempts < 0 \
                or self.attempts > _MAX_ATTEMPTS:
            raise TypeError("PollOutcome.attempts is not a count")
        try:
            elapsed = float(self.elapsed_s)
        except (TypeError, ValueError, OverflowError):
            raise TypeError(
                "PollOutcome.elapsed_s is not finite") from None
        if isinstance(self.elapsed_s, bool) or not math.isfinite(
                elapsed) or elapsed < 0:
            raise TypeError("PollOutcome.elapsed_s is not finite")
        object.__setattr__(self, "elapsed_s", elapsed)


def _float_or_overflow(value: Any):
    """(float value, overflow sign); (None, 0) if unconvertible.

    A huge int/Fraction overflows ``float()`` but is still
    plainly over-large (or plainly negative): the sign lets
    callers clamp it to the cap/zero instead of silently
    substituting the default for an over-large request.
    """
    try:
        return float(value), 0
    except OverflowError:
        try:
            return None, 1 if value > 0 else -1
        except Exception:  # noqa: BLE001 - corrupt bound
            return None, 0
    except Exception:  # noqa: BLE001 - corrupt bound
        return None, 0


def bounded_seconds(value: Any, *, default: float,
                    maximum: float = MAX_TIMEOUT_S) -> float:
    """Sanitise a caller-supplied duration to a finite bound.

    NaN, non-numeric and bool values become ``default``;
    negatives become 0; infinity/over-large become ``maximum``.
    For adoption sites whose own loops cannot use poll_until
    directly but must not sleep/wait unboundedly on corrupt
    input.
    """
    # The bounds themselves are data too: a NaN/inf default or
    # maximum must not smuggle an unbounded wait back in.
    cap, _cap_overflow = _float_or_overflow(maximum)
    if cap is None or not math.isfinite(cap) or cap <= 0:
        cap = MAX_TIMEOUT_S
    fallback, fallback_overflow = _float_or_overflow(default)
    if fallback is None:
        # An over-large default clamps to the cap, like an
        # over-large value; anything else unconvertible is 0.
        fallback = cap if fallback_overflow > 0 else 0.0
    if not math.isfinite(fallback) or fallback < 0:
        fallback = 0.0
    fallback = min(fallback, cap)
    if isinstance(value, bool):
        return fallback
    seconds, overflow = _float_or_overflow(value)
    if seconds is None:
        if overflow > 0:
            return cap
        if overflow < 0:
            return 0.0
        return fallback
    if math.isnan(seconds):
        return fallback
    if seconds <= 0:
        return 0.0
    return min(seconds, cap)


def _sanitise(timeout_s: float,
              interval_s: float) -> Tuple[float, float, bool]:
    """(timeout, interval, clamped) with every bound finite."""
    clamped = False
    if isinstance(timeout_s, bool) \
            or not isinstance(timeout_s, (int, float)):
        raise TypeError(
            f"timeout_s is {type(timeout_s).__name__}, not a number")
    if isinstance(interval_s, bool) \
            or not isinstance(interval_s, (int, float)):
        raise TypeError(
            f"interval_s is {type(interval_s).__name__}, "
            "not a number")
    try:
        timeout = float(timeout_s)
    except OverflowError:
        timeout, clamped = MAX_TIMEOUT_S, True
    if math.isnan(timeout) or timeout < 0:
        timeout, clamped = 0.0, True
    elif timeout > MAX_TIMEOUT_S:
        timeout, clamped = MAX_TIMEOUT_S, True
    try:
        interval = float(interval_s)
    except OverflowError:
        interval, clamped = MAX_TIMEOUT_S, True
    if math.isnan(interval) or interval <= 0:
        interval, clamped = DEFAULT_INTERVAL_S, True
    if interval > MAX_TIMEOUT_S:
        interval, clamped = MAX_TIMEOUT_S, True
    if timeout > 0 and interval > timeout:
        # Sleeping the whole remaining budget in one go is the
        # old behaviour for interval > timeout; keep it, but the
        # sleep amount itself stays <= timeout even if the clock
        # later jumps backwards.  The requested interval was
        # not honoured as given, so say so.
        interval = timeout
        clamped = True
    if interval < _MIN_INTERVAL_S and timeout >= _MIN_INTERVAL_S:
        interval, clamped = _MIN_INTERVAL_S, True
    return timeout, interval, clamped


def _max_attempts(timeout_s: float, interval_s: float) -> int:
    if timeout_s <= 0:
        return 1
    return min(int(math.ceil(timeout_s / interval_s)) + 2,
               _MAX_ATTEMPTS)


def _read_clock(clock: Callable[[], float]) -> float:
    now = clock()
    if isinstance(now, bool) \
            or not isinstance(now, (int, float)):
        raise ValueError(
            f"clock returned {type(now).__name__}, not a finite time")
    try:
        value = float(now)
    except OverflowError:
        raise ValueError("clock returned an out-of-range time") \
            from None
    if not math.isfinite(value):
        raise ValueError("clock returned a non-finite time")
    return value


def _elapsed(start: float, now: float) -> float:
    # A backwards clock jump must not report negative elapsed.
    return max(0.0, now - start)


def poll_until(
    check: Check,
    *,
    timeout_s: float,
    interval_s: float = DEFAULT_INTERVAL_S,
    clock: Optional[Callable[[], float]] = None,
    sleep: Optional[Callable[[float], None]] = None,
    cancelled: Optional[Callable[[], bool]] = None,
) -> PollOutcome:
    """Poll ``check`` until met, deadline, or cancellation.

    Checks immediately first (an already-met condition costs no
    sleep), then sleeps at most ``interval_s`` and never past the
    deadline.
    """
    clock = clock or time.monotonic
    sleep = sleep or time.sleep
    timeout, interval, clamped = _sanitise(timeout_s, interval_s)
    start = _read_clock(clock)
    deadline = start + timeout
    cap = _max_attempts(timeout, interval)
    attempts = 0
    slept = 0.0
    value: Any = None
    while True:
        if cancelled is not None:
            cancel_flag = cancelled()
            if not isinstance(cancel_flag, bool):
                raise TypeError(
                    "cancelled() returned "
                    f"{type(cancel_flag).__name__}, not bool")
            if cancel_flag:
                return PollOutcome(
                    False, value, attempts,
                    _elapsed(start, _read_clock(clock)),
                    cancelled=True, clamped=clamped)
        result = check()
        if not isinstance(result, (tuple, list)) \
                or len(result) != 2:
            raise TypeError(
                "check() must return a (met, value) pair")
        met, value = result
        if not isinstance(met, bool):
            # "false"/1 is corrupt, never a met condition.
            raise TypeError(
                f"check() met is {type(met).__name__}, not bool")
        attempts += 1
        now = _read_clock(clock)
        if met:
            return PollOutcome(True, value, attempts,
                               _elapsed(start, now), clamped=clamped)
        remaining = deadline - now
        # Nominal sleep budget too: a frozen/backwards clock
        # must not let the sleeps themselves sum past the
        # timeout (the old fixed wait) even though the
        # wall-clock deadline never arrives.
        budget = timeout - slept
        if remaining <= 0 or budget <= 0 or attempts >= cap:
            return PollOutcome(False, value, attempts,
                               _elapsed(start, now), timed_out=True,
                               clamped=clamped)
        nap = min(interval, remaining, budget)
        slept += nap
        sleep(nap)


async def async_poll_until(
    check: AsyncCheck,
    *,
    timeout_s: float,
    interval_s: float = DEFAULT_INTERVAL_S,
    clock: Optional[Callable[[], float]] = None,
    sleep: Optional[Callable[[float], Awaitable[None]]] = None,
    cancelled: Optional[Callable[[], bool]] = None,
) -> PollOutcome:
    """Async twin of :func:`poll_until` (same bounds/semantics).

    Task cancellation propagates as ``asyncio.CancelledError``
    from the sleep/check; the ``cancelled`` predicate covers
    cooperative (non-task) cancellation.
    """
    clock = clock or time.monotonic
    sleep = sleep or asyncio.sleep
    timeout, interval, clamped = _sanitise(timeout_s, interval_s)
    start = _read_clock(clock)
    deadline = start + timeout
    cap = _max_attempts(timeout, interval)
    attempts = 0
    slept = 0.0
    value: Any = None
    while True:
        if cancelled is not None:
            cancel_flag = cancelled()
            if not isinstance(cancel_flag, bool):
                raise TypeError(
                    "cancelled() returned "
                    f"{type(cancel_flag).__name__}, not bool")
            if cancel_flag:
                return PollOutcome(
                    False, value, attempts,
                    _elapsed(start, _read_clock(clock)),
                    cancelled=True, clamped=clamped)
        result = await check()
        if not isinstance(result, (tuple, list)) \
                or len(result) != 2:
            raise TypeError(
                "check() must return a (met, value) pair")
        met, value = result
        if not isinstance(met, bool):
            raise TypeError(
                f"check() met is {type(met).__name__}, not bool")
        attempts += 1
        now = _read_clock(clock)
        if met:
            return PollOutcome(True, value, attempts,
                               _elapsed(start, now), clamped=clamped)
        remaining = deadline - now
        budget = timeout - slept
        if remaining <= 0 or budget <= 0 or attempts >= cap:
            return PollOutcome(False, value, attempts,
                               _elapsed(start, now), timed_out=True,
                               clamped=clamped)
        nap = min(interval, remaining, budget)
        slept += nap
        await sleep(nap)
