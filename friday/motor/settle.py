"""Bounded discovery-settle polls for motor routines (motor15).

Motor routines used to ``adapter.wait(fixed)`` after an action
and then re-discover once, hoping the fixed dwell was long
enough for the UI to change.  A settle poll replaces that
dwell with observation, bounded by the old fixed wait as the
deadline, so the worst case never exceeds the old wait and
the common case (effect already visible) returns early:

- ``conclusive`` mode: the caller knows the postcondition it
  is about to verify anyway (clip count grew, menu sizes
  present, slider read-back at target).  The poll returns as
  soon as that condition is observed; with ``require_stable``
  it must also hold across two identical discovery
  signatures one interval apart, so a geometry value merely
  passing through the target mid-animation is not proof.
- ``baseline`` mode: no single postcondition is known (a
  generic control click).  The poll returns only when the
  discovery signature has *changed* from the pre-action
  baseline and then held stable across an interval.  An
  unchanged signature is never early proof: the effect may
  simply not have manifested yet, so that case runs to the
  deadline exactly like the old fixed wait.
- Pure stability (neither given) returns on two identical
  signatures; only for callers who already know the effect
  has manifested, never as a substitute for a postcondition.

Honesty rules, mirroring friday.polling: a timeout is a typed
outcome (``timed_out`` / ``settle_error`` on the outcome, and
callers record it on their result), never success; the
caller's downstream verification still decides.  Discovery
that raises, or whose signature is ``None`` (unknown: empty
or failed scan), is unknown -- it resets stability and can
never count as stable/empty, though a later good discovery
can still settle.  Cancellation is honoured between polls.
Sleeping goes through the adapter's own ``wait`` and the
routine's clock, respecting the motor adapter abstraction;
``poll_until`` caps attempts so a no-op simulated ``wait``
cannot busy-spin, and no sleep overshoots the deadline.

Cost rule (audit perf16): the signature is computed only
when it can affect the outcome.  In conclusive-only mode it
never can, and with ``require_stable`` a sample whose
conclusive predicate is false can neither settle nor arm
the next sample (that needs ``prev_conclusive``), so its
signature -- an ``element_signature`` walk over every
discovered element, paid on every waiting poll -- is
skipped.  Met/attempts/slept time are unchanged; in those
skipped cases only the ``settle_error`` diagnostic (a
signature failure there is no longer reported, because the
predicate already judged the discovery not-conclusive and
the timeout stays typed either way) and the retained last
discovery (the fresher one is kept) can differ.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass

from friday.exc_note import exc_note
from typing import Any, Callable, Optional, Sequence

from friday.polling import poll_until

#: Poll interval for motor settles.  Discovery is a UIA walk
#: (hundreds of descendants on a real editor window), so this
#: is deliberately coarser than polling.DEFAULT_INTERVAL_S:
#: at most ~5 discoveries inside a 0.4s settle, and a stable
#: conclusive state still returns in ~0.1s instead of 0.4s.
SETTLE_INTERVAL_S = 0.1

_UNSET = object()


@dataclass
class SettleOutcome:
    met: bool
    #: Last successfully discovered value, or None if discovery
    #: never succeeded (unknown, not empty).
    value: Any = None
    attempts: int = 0
    elapsed_s: float = 0.0
    timed_out: bool = False
    cancelled: bool = False
    #: Typed discovery/predicate failure, "" when the last
    #: discovery succeeded.  Set on timeout-from-unknown so the
    #: caller can record why the settle never proved anything.
    settle_error: str = ""


def element_signature(elements: Sequence) -> Optional[tuple]:
    """Order-insensitive signature of observed elements:
    (name, role, rounded bounds, enabled, value) multiset.

    ``None`` for an empty observation: an empty scan is
    unknown (window gone, UIA failure), never a stable state.
    Bounds are rounded to 0.1px so float jitter does not
    reset stability while real animation still does.
    """
    if not isinstance(elements, (list, tuple)) or \
            len(elements) > 10000:
        return None  # unknown, never a stable signature
    items = []
    append = items.append
    for e in elements:
        # Direct attribute access with the same defaults
        # getattr gave (audit perf16: nine getattr calls and
        # three str() per element, plus a repr() sort key
        # per element, cost ~0.9ms at 500
        # elements and ~20ms at 10k -- paid on every settle
        # poll).  A missing bounds attribute is still
        # unknown-rect; a bounds object missing x/y/w/h
        # still raises, exactly as before.
        try:
            bounds = e.bounds
        except AttributeError:
            bounds = None
        rect = None
        if bounds is not None:
            if not all(hasattr(bounds, attr)
                       for attr in ("x", "y", "w", "h")):
                return None
            def _fin(v):
                try:
                    return not isinstance(v, bool) and \
                        isinstance(v, (int, float)) and \
                        math.isfinite(float(v))
                except OverflowError:
                    return False
            if not all(_fin(v) for v in
                       (bounds.x, bounds.y, bounds.w, bounds.h)) \
                    or bounds.w < 0 or bounds.h < 0:
                return None
            rect = (round(float(bounds.x), 1),
                    round(float(bounds.y), 1),
                    round(float(bounds.w), 1),
                    round(float(bounds.h), 1))
        try:
            name = e.name
        except AttributeError:
            name = ""
        if type(name) is not str:
            name = "<non-text>"
        try:
            role = e.role
        except AttributeError:
            role = ""
        if type(role) is not str:
            role = "<non-text>"
        try:
            enabled = e.enabled
        except AttributeError:
            enabled = False  # unknown is not enabled
        if type(enabled) is not bool:
            enabled = enabled is True
        try:
            value = e.value
        except AttributeError:
            value = ""
        if type(value) is not str:
            value = "<non-text>"
        # Length + digest ride along so a change past the
        # truncation point cannot masquerade as stable. Absurd
        # lengths are unknown, not hashed forever.
        if len(name) > 20000 or len(value) > 20000 \
                or len(role) > 20000:
            return None
        import hashlib
        def _digest(text, limit=500):
            return hashlib.sha256(
                text.encode("utf-8", "replace")).hexdigest()[:16] \
                if len(text) > limit else ""
        # Legacy field order preserved; identity extras append.
        _ids = []
        for _attr in ("control_id", "window_id", "selected"):
            try:
                _v = getattr(e, _attr, None)
            except Exception:
                return None
            if isinstance(_v, str) and len(_v) > 512:
                return None  # unbounded identity is unknown
            _ids.append(_v if isinstance(
                _v, (str, bool)) or _v is None else "<corrupt>")
        append((name[:500], role[:100], rect, enabled,
                value[:500], len(name), _digest(name),
                len(value), _digest(value),
                len(role), _digest(role, 100),
                tuple(_ids)))
    if not items:
        return None
    # Canonical multiset order without building a repr
    # string per element: the key is a total order on the
    # item fields (rect presence breaks the None/tuple tie
    # a plain tuple sort cannot compare), so equal
    # multisets sort identically regardless of input order.
    # NaN bounds still never compare equal, so a NaN rect
    # can never count as stable -- as before.
    items.sort(key=lambda item: (
        item[0], item[1], item[2] is not None,
        item[2] or (), item[3], item[4], item[5],
        item[6], item[7], item[8], item[9], item[10],
        repr(item[11])))
    return tuple(items)


def _typed(exc: BaseException) -> str:
    return exc_note(exc)


def settle_poll(
    discover: Callable[[], Any],
    *,
    timeout_s: float,
    wait: Callable[[float], None],
    clock: Callable[[], float] = time.monotonic,
    cancelled: Optional[Callable[[], bool]] = None,
    conclusive: Optional[Callable[[Any], bool]] = None,
    baseline_signature: Any = _UNSET,
    require_stable: bool = False,
    signature: Optional[Callable[[Any], Optional[tuple]]] = None,
    interval_s: float = SETTLE_INTERVAL_S,
) -> SettleOutcome:
    """Poll ``discover`` until conclusive/stable or deadline.

    ``timeout_s`` is the old fixed wait: total slept time
    never exceeds it.  See module docstring for the modes.
    ``wait`` exceptions propagate (same as the old fixed
    wait raising); discovery/predicate exceptions are typed
    into ``settle_error`` and polling continues to deadline.
    """
    # Corrupt stability requirement is not downgraded to
    # single-sample proof.
    require_stable = require_stable is not False
    if signature is None and (
            require_stable or baseline_signature is not _UNSET
            or conclusive is None):
        raise ValueError(
            "settle_poll stability/baseline modes need a "
            "signature callable; without one nothing can "
            "prove stability")
    state = {"value": None, "prev_sig": _UNSET,
             "prev_conclusive": False, "error": ""}

    def check():
        try:
            value = discover()
        except Exception as exc:
            # Unknown discovery: resets stability, never met.
            state["prev_sig"] = _UNSET
            state["prev_conclusive"] = False
            state["error"] = _typed(exc)
            return False, None
        state["error"] = ""
        cond = None
        if conclusive is not None:
            try:
                cond = conclusive(value) is True
            except Exception as exc:
                # Predicate cannot judge this discovery (e.g.
                # the clip it indexes is absent): not met, and
                # typed if it never becomes judgeable.  The
                # caller's downstream check re-derives the
                # refusal from the last discovery either way.
                cond = False
                state["error"] = _typed(exc)
        # Signature only when it can affect met (perf16,
        # module docstring): baseline/pure modes always,
        # require_stable only on a conclusive sample,
        # conclusive-only never.
        need_sig = signature is not None and (
            conclusive is None
            or baseline_signature is not _UNSET
            or (require_stable and cond is True))
        sig = _UNSET
        if need_sig:
            try:
                sig = signature(value)
            except Exception as exc:
                # Unknown signature: resets stability, never
                # met, and the last good discovery is kept
                # (this one could not be measured).
                state["prev_sig"] = _UNSET
                state["prev_conclusive"] = False
                state["error"] = _typed(exc)
                return False, None
        state["value"] = value
        prev_sig = state["prev_sig"]
        try:
            # A corrupt signature (False/0/""/non-tuple) is
            # unknown, never stable by equality with itself.
            _sig_ok = isinstance(sig, tuple) and bool(sig)
            stable = (_sig_ok
                      and isinstance(prev_sig, tuple)
                      and bool(prev_sig)
                      and sig == prev_sig)
        except Exception:
            stable = False  # uncomparable signature: unknown
        if conclusive is not None:
            met = cond is True and (
                stable and state["prev_conclusive"]
                if require_stable else True)
            if baseline_signature is not _UNSET:
                met = bool(met and stable
                           and isinstance(baseline_signature,
                                          tuple)
                           and bool(baseline_signature)
                           and sig != baseline_signature)
        elif baseline_signature is not _UNSET:
            # Unknown baseline proves no change.
            met = bool(stable
                       and isinstance(baseline_signature, tuple)
                       and bool(baseline_signature)
                       and sig != baseline_signature)
        else:
            met = bool(stable)
        state["prev_sig"] = sig
        state["prev_conclusive"] = cond is True
        if need_sig and not (isinstance(sig, tuple)
                             and sig) and not met:
            state["error"] = state["error"] or (
                "discovery unknown (empty/failed scan)")
        return met, value

    outcome = poll_until(
        check, timeout_s=timeout_s, interval_s=interval_s,
        clock=clock, sleep=wait,
        # Only an explicit False is clear; corrupt cancel
        # state stops polling rather than running on.
        cancelled=(lambda: cancelled() is not False)
        if cancelled is not None else None)
    return SettleOutcome(
        met=outcome.met,
        value=state["value"],
        attempts=outcome.attempts,
        elapsed_s=outcome.elapsed_s,
        timed_out=outcome.timed_out,
        cancelled=outcome.cancelled,
        settle_error="" if outcome.met else state["error"])
