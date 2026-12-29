"""DOM-stability settles for browser actions (audit browser15).

Fixed ``wait_for_timeout`` settles ("sleep 800ms, hope the page
finished reacting") are replaced by polling a cheap page
signature until it is unchanged for consecutive samples, with
the old fixed wait as the deadline: the common case returns
early, the worst case never sleeps past the old wait, and a
deadline expiry is a typed ``settle_timed_out`` outcome, never
a fabricated "settled".

The signature is deliberately coarse -- URL, readyState,
title, body text length, element count, scroll position --
so clocks, progress bars and animations that change neither
structure nor text length do not keep a page "unsettled"
forever, while navigation, results loading, menus opening
and smooth scrolling all change it.  Signature values are
compared internally only; they are never reported (URLs and
titles can carry private data).

An unreadable sample (navigation destroyed the execution
context, URL read failed, malformed evaluate result) is
not-stable, never stable-by-default: for a named kind the
evaluate result must match the signature script's exact
shape (a partial, extra-field, non-finite or explicit-failure
result is unknown, not a stable page), the URL must not
change while the sample is taken, the streak resets, the
typed last error (``friday.exc_note``) is kept, and polling
continues to the deadline so a transient navigation can
recover.  Only a sleeper failure (the page's own
``wait_for_timeout`` raising) ends the settle early, with
that typed error -- the same ``settle_error`` contract the
fixed waits had.

Callers must treat ``settled=False`` as landed-but-unmeasured
for consequential actions: re-observe, never re-click/retry
the action that may already have landed.
"""
from __future__ import annotations

import asyncio
import hashlib
import math
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, Optional

from friday.exc_note import exc_note
from friday.polling import async_poll_until, bounded_seconds

#: A settle is an observe-after pause, not a load wait; clamp
#: corrupt/huge requests well inside the controller's 30s
#: submit bound instead of pinning the browser loop.
MAX_SETTLE_S = 30.0
_DEFAULT_STABLE_SAMPLES = 3

_SIGNATURE_JS = {
    # Coarse DOM signature (see module docstring).
    "dom": (
        "() => [location.href, document.readyState,"
        " document.title,"
        " document.body ? document.body.textContent.length : -1,"
        " document.getElementsByTagName('*').length,"
        " Math.round(window.scrollX || 0),"
        " Math.round(window.scrollY || 0)]"
    ),
    # Pre-click pacing: only the scroll position must stop
    # moving before coordinates are measured.
    "scroll": (
        "() => [Math.round(window.scrollX || 0),"
        " Math.round(window.scrollY || 0)]"
    ),
    # Pre-typing pacing: only the focused element must stop
    # changing before clear/type keys are sent.
    "focus": (
        "() => { const a = document.activeElement;"
        " if (!a) return [];"
        " const r = a.getBoundingClientRect"
        " ? a.getBoundingClientRect() : null;"
        # Geometry folded into the id field keeps the exact
        # 6-field shape while distinguishing duplicate
        # inputs that share tag/id/type/name/role/form.
        " return [a.tagName || '', (a.id || '') + (r ? '@'"
        " + String(Math.round(r.left)) + ','"
        " + String(Math.round(r.top)) + ','"
        " + String(Math.round(r.width)) + ','"
        " + String(Math.round(r.height)) : ''),"
        " a.getAttribute && a.getAttribute('type') || '',"
        " a.getAttribute && a.getAttribute('name') || '',"
        " a.getAttribute && a.getAttribute('role') || '',"
        " a.form ? (a.form.id || a.form.getAttribute('name')"
        " || '') : '']; }"
    ),
}


@dataclass
class SettleOutcome:
    settled: bool
    timed_out: bool = False
    #: Typed reason the settle is unknown (sleeper failure, or
    #: still-changing/unreadable at the deadline); None only
    #: when stability was actually observed.
    error: Optional[str] = None
    attempts: int = 0
    #: Successful signature samples (0 = page never readable).
    samples: int = 0
    elapsed_s: float = 0.0
    clamped: bool = False

    def fields(self) -> Dict[str, Any]:
        """Result-dict fields, compatible with existing contracts.

        ``settle_error`` is set on timeout as well as on
        sleeper failure so existing landed-unknown handling
        (``result_notes`` / ``landed_unknown`` / adapter
        do-not-retry) fires without callers learning a new
        flag; ``settle_timed_out`` distinguishes the two.
        """
        # Snapshot each field once: a mutated/corrupt container
        # must not present one verdict to the check and another
        # to the report.
        settled = self.settled
        timed_out = self.timed_out
        error = self.error
        clamped = self.clamped
        counts_ok = all(
            isinstance(v, int) and not isinstance(v, bool)
            and 0 <= v <= 1_000_000_000
            for v in (self.attempts, self.samples))
        elapsed = self.elapsed_s
        try:
            elapsed_ok = isinstance(elapsed, (int, float)) \
                and not isinstance(elapsed, bool) \
                and math.isfinite(float(elapsed)) \
                and elapsed >= 0
        except (OverflowError, ValueError):
            elapsed_ok = False
        corrupt = (settled is True and counts_ok
                   and self.samples < 2) \
            or timed_out not in (True, False) \
            or clamped not in (True, False) \
            or not counts_ok or not elapsed_ok \
            or (counts_ok and self.samples > self.attempts) \
            or (elapsed_ok and float(elapsed) > 3600) \
            or (error is not None and not isinstance(error, str))
        clean = settled is True and timed_out is False \
            and error in (None, "") and not corrupt
        out: Dict[str, Any] = {
            # Strict: a corrupt "false"/1 settled flag is not
            # measured stability, and neither is settled=True
            # beside a corrupt timed_out/error container.
            "settled": clean,
            "settle_timed_out": timed_out is True or corrupt,
        }
        if clean:
            return out
        # Every non-settled outcome carries a non-empty typed
        # settle_error (the docstring contract above): a bare
        # timed_out, an empty/whitespace error or a corrupt
        # container must still fire landed-unknown handling,
        # never read as a clean non-settle.
        note = ""
        if isinstance(error, str) and error.strip():
            try:
                from friday.browser_unknown import _bounded_note
                note = _bounded_note(error).strip()
            except Exception:  # noqa: BLE001 - diagnostic only
                note = ""
        if not note:
            if corrupt:
                note = "settle outcome corrupt"
            elif timed_out is True:
                note = "page still changing (settle_timed_out)"
            else:
                note = "page did not settle (settle unknown)"
        out["settle_error"] = note
        return out


def _hash_text(value: str) -> str:
    """SHA-256 of text, chunked so a huge title/URL is never
    copied whole just to compare identity.  Base-class encode
    so a str subclass cannot lie about its content."""
    digest = hashlib.sha256()
    for start in range(0, len(value), 65536):
        digest.update(str.encode(
            value[start:start + 65536],
            "utf-8", "surrogatepass"))
    return digest.hexdigest()


def _signature_digest(value: Any) -> str:
    """Full-content digest for shapes too large/deep for the
    tuple form, within a node budget.  Truncating instead could
    collide two different page states into a fabricated settle;
    exceeding the budget raises (unknown sample).

    Canonical and type-tagged (1 != 1.0 != True, list != tuple,
    bytes != bytearray, set != frozenset, dict/set order does
    not matter).  Non-finite floats are unknown state, not a
    signature, and unsupported types raise instead of colliding
    through ``str()`` -- two different objects with the same
    text form must not alias as the same page.
    """
    budget = [10000]

    def subdigest(item: Any, depth: int) -> bytes:
        digest = hashlib.sha256(b"friday-dom-settle-v2\x00")
        walk(digest, item, depth)
        return digest.digest()

    def walk(digest, item: Any, depth: int) -> None:
        budget[0] -= 1
        if budget[0] < 0 or depth > 64:
            raise ValueError("page signature too large to compare")

        def feed(tag: bytes, raw: bytes = b"") -> None:
            digest.update(tag)
            digest.update(len(raw).to_bytes(8, "big"))
            digest.update(raw)

        if item is None:
            feed(b"N")
        elif isinstance(item, bool):
            feed(b"B", b"\x01" if item else b"\x00")
        elif isinstance(item, int):
            number = int.__int__(item)
            if number.bit_length() > 4_000_000:
                raise ValueError("page signature number too large")
            feed(b"I", number.to_bytes(
                max(1, (number.bit_length() + 8) // 8), "big",
                signed=True))
        elif isinstance(item, float):
            number = float.__float__(item)
            if not math.isfinite(number):
                raise ValueError(
                    "page signature number is not finite")
            feed(b"F", repr(
                0.0 if number == 0 else number).encode())
        elif isinstance(item, str):
            feed(b"S", len(item).to_bytes(8, "big"))
            for start in range(0, len(item), 65536):
                digest.update(str.encode(
                    item[start:start + 65536],
                    "utf-8", "surrogatepass"))
        elif isinstance(item, (bytes, bytearray)):
            feed(b"Y" if isinstance(item, bytes) else b"A",
                 len(item).to_bytes(8, "big"))
            digest.update(memoryview(item))
        elif isinstance(item, (list, tuple)):
            feed(b"L" if isinstance(item, list) else b"T",
                 len(item).to_bytes(8, "big"))
            for child in list(item):
                walk(digest, child, depth + 1)
        elif isinstance(item, dict):
            items = list(item.items())
            feed(b"D", len(items).to_bytes(8, "big"))
            pairs = sorted(
                subdigest((key, val), depth + 1)
                for key, val in items)
            for pair in pairs:
                feed(b"P", pair)
        elif isinstance(item, (set, frozenset)):
            members = list(item)
            feed(b"E" if isinstance(item, set) else b"R",
                 len(members).to_bytes(8, "big"))
            for member_digest in sorted(
                    subdigest(member, depth + 1)
                    for member in members):
                feed(b"P", member_digest)
        else:
            raise ValueError(
                "page signature contains an unsupported type")

    return subdigest(value, 0).hex()


def _normalise(value: Any, depth: int = 0) -> Any:
    """Hashable, comparable form of an evaluate result.

    The signature script returns a flat list, but the value is
    treated as opaque: any JSON-shaped result compares by
    content.  ``None`` never reaches here at the top level
    (unknown sample); nested nulls compare as nulls.  Strings
    compare by length+digest only, so page text (titles, URLs)
    is never retained in the streak state.  Shapes past the
    tuple caps compare by full-content digest, never by a
    truncated prefix that could collide.  Non-finite numbers
    and unsupported types raise (unknown sample).
    """
    if depth > 4:
        return ("digest", _signature_digest(value))
    if value is None:
        return ("none",)
    if isinstance(value, bool):
        return ("bool", value)
    if isinstance(value, int):
        number = int.__int__(value)
        if abs(number) > 10 ** 15:
            return ("int-huge", _signature_digest(number))
        return ("int", number)
    if isinstance(value, float):
        number = float.__float__(value)
        if not math.isfinite(number):
            raise ValueError("page signature number is not finite")
        return ("float", 0.0 if number == 0 else number)
    if isinstance(value, str):
        return ("str", len(value), _hash_text(value))
    if isinstance(value, (bytes, bytearray)):
        return ("bytes" if isinstance(value, bytes)
                else "bytearray", len(value),
                hashlib.sha256(memoryview(value)).hexdigest())
    if isinstance(value, (list, tuple)):
        items = list(value)
        if len(items) > 64:
            return ("digest", _signature_digest(items)
                    if isinstance(value, list)
                    else _signature_digest(tuple(items)))
        return ("list" if isinstance(value, list) else "tuple",
                len(items), tuple(
                    _normalise(v, depth + 1) for v in items))
    if isinstance(value, dict):
        items = list(value.items())
        if len(items) > 64 or any(
                not isinstance(k, str) or len(k) > 128
                for k, _v in items[:65]):
            return ("digest", _signature_digest(dict(items)))
        normalised = [(k, _normalise(v, depth + 1))
                      for k, v in items]
        return ("map", len(items), tuple(sorted(
            normalised, key=lambda item: item[0])))
    if isinstance(value, (set, frozenset)):
        return ("digest", _signature_digest(value))
    raise ValueError("page signature contains an unsupported type")


def _stable_samples(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return _DEFAULT_STABLE_SAMPLES
    # 1 would declare stability on first sight; cap the rest.
    return max(2, min(value, 10))


#: JS numbers are exact integers only up to 2**53; a signature
#: count past that is corrupt, not a huge page.
_MAX_SIGNATURE_NUMBER = 2 ** 53
_READY_STATES = ("loading", "interactive", "complete")


def _signature_number(value: Any, *, minimum: int) -> bool:
    if type(value) is int:
        return minimum <= value <= _MAX_SIGNATURE_NUMBER
    if type(value) is float:
        return math.isfinite(value) and value.is_integer() \
            and minimum <= value <= _MAX_SIGNATURE_NUMBER
    return False


def _validate_signature(kind: str, raw: Any) -> Any:
    """Exact-shape check for a named settle kind.

    Returns a snapshot list.  Anything else -- partial/extra
    fields, wrong types, non-finite or bool numbers, an
    explicit-failure dict, a scalar -- raises ``ValueError``
    (unknown sample), so a corrupt evaluate result repeated
    identically can never fabricate a settle.  Error text
    names the shape only, never signature values.
    """
    if type(raw) is not list:
        raise ValueError(
            f"page signature is {type(raw).__name__}, not a list")
    items = list(raw)
    if kind == "dom":
        if len(items) != 7 \
                or type(items[0]) is not str or not items[0] \
                or items[1] not in _READY_STATES \
                or type(items[2]) is not str \
                or not _signature_number(items[3], minimum=-1) \
                or not _signature_number(items[4], minimum=0) \
                or not _signature_number(
                    items[5], minimum=-_MAX_SIGNATURE_NUMBER) \
                or not _signature_number(
                    items[6], minimum=-_MAX_SIGNATURE_NUMBER):
            raise ValueError("page signature shape is corrupt")
    elif kind == "scroll":
        if len(items) != 2 or not all(
                _signature_number(v, minimum=-_MAX_SIGNATURE_NUMBER)
                for v in items):
            raise ValueError("page signature shape is corrupt")
    elif kind == "focus":
        if len(items) not in (0, 6) or not all(
                type(v) is str for v in items) \
                or (items and not items[0]):
            raise ValueError("page signature shape is corrupt")
    return items


def _validate_generic_signature(raw: Any) -> Any:
    """Legacy non-string-kind seam: generic shapes may settle,
    but empty containers and explicit-failure dicts may not."""
    if isinstance(raw, dict):
        items = dict(raw)
        if not items:
            raise ValueError("page signature is empty")
        for key in ("ok", "settled", "success", "stable",
                    "verdict"):
            if key in items and items.get(key) is not True \
                    and not (isinstance(items.get(key), str)
                             and items.get(key).strip().lower()
                             in ("ok", "success", "pass",
                                 "passed", "ready", "stable",
                                 "settled")):
                raise ValueError(
                    "page signature reports explicit failure")
        for key in ("status", "state", "outcome"):
            if key in items and not (
                    isinstance(items.get(key), str)
                    and items.get(key).strip().lower() in (
                        "ok", "success", "succeeded",
                        "complete", "completed", "done",
                        "settled", "stable", "ready", "")):
                raise ValueError(
                    "page signature reports explicit failure")
        for key in ("error", "errors", "warnings", "warning"):
            if items.get(key) not in (None, "", [], {}):
                raise ValueError(
                    "page signature reports explicit failure")
        return items
    if isinstance(raw, (list, tuple)):
        if len(raw) == 0:
            raise ValueError("page signature is empty")
        return list(raw) if isinstance(raw, list) else tuple(raw)
    raise ValueError(
        f"page signature is {type(raw).__name__}, not a value")


async def settle_page(
    page: Any,
    timeout_s: Any,
    *,
    kind: str = "dom",
    stable_samples: int = _DEFAULT_STABLE_SAMPLES,
    interval_s: Optional[float] = None,
    clock: Optional[Callable[[], float]] = None,
    sleep: Optional[Callable[[float], Awaitable[None]]] = None,
) -> SettleOutcome:
    """Poll ``page``'s signature until stable or the deadline.

    ``timeout_s`` is the old fixed wait: total slept time is
    bounded by it (``async_poll_until`` never sleeps past the
    deadline), non-finite/corrupt values are clamped via
    ``bounded_seconds`` and reported in ``clamped``.  This
    never raises for page/sleeper failures (typed in the
    outcome); task cancellation propagates.
    """
    timeout = bounded_seconds(timeout_s, default=0.0,
                              maximum=MAX_SETTLE_S)
    clamped = timeout != timeout_s if isinstance(
        timeout_s, (int, float)) and not isinstance(
        timeout_s, bool) else True
    if interval_s is None:
        interval = min(0.1, max(0.04, timeout / 8.0)) \
            if timeout > 0 else 0.04
    else:
        interval = bounded_seconds(interval_s, default=0.05,
                                   maximum=MAX_SETTLE_S)
        # A sanitised interval is reported, like a sanitised
        # timeout: the wait that ran is not the wait asked for.
        try:
            interval_clean = isinstance(
                interval_s, (int, float)) \
                and not isinstance(interval_s, bool) \
                and math.isfinite(float(interval_s)) \
                and 0 < interval_s <= MAX_SETTLE_S \
                and interval == interval_s
        except (OverflowError, ValueError):
            interval_clean = False
        if not interval_clean or (
                timeout > 0 and interval > timeout):
            clamped = True
        if interval <= 0:
            interval = 0.05
    if isinstance(kind, str) and kind not in _SIGNATURE_JS:
        # An unknown settle kind must not silently measure the
        # DOM signature instead of the requested focus/scroll.
        # (A non-string kind keeps the legacy dom fallback.)
        return SettleOutcome(
            settled=False, timed_out=False,
            # Never echo the kind: caller-supplied text can
            # carry secrets into errors/logs.
            error="settle kind unknown",
            clamped=True)
    script = _SIGNATURE_JS.get(
        kind if isinstance(kind, str) else "dom",
        _SIGNATURE_JS["dom"])
    needed = _stable_samples(stable_samples)
    if isinstance(stable_samples, bool) \
            or not isinstance(stable_samples, int) \
            or needed != stable_samples:
        # Sanitised sample count (corrupt, 1, or over the cap)
        # is reported: stability was measured to a different
        # standard than the caller asked for.
        clamped = True
    if interval_s is None and timeout > 0:
        # The derived interval must leave room for the
        # required samples inside the deadline (perf16):
        # the 0.04 floor made every timeout <= 0.04s
        # mathematically unable to settle (only 2 of the
        # 3 samples fit), so a perfectly stable page always
        # reported settle_timed_out and callers paid the
        # landed-unknown re-observe path.  Capping the
        # derived interval at timeout/(needed-1) keeps the
        # same sample count and the same total slept bound;
        # an explicitly passed interval is left alone.
        interval = min(interval, timeout / (needed - 1))
    state: Dict[str, Any] = {
        "prev": None, "streak": 0, "samples": 0,
        "attempts": 0, "last_error": None,
    }

    async def _check():
        state["attempts"] += 1
        try:
            url = page.url
            if not isinstance(url, str) or not url:
                raise TypeError(
                    f"url is {type(url).__name__}, not a URL")
            # Hash the URL: signatures compare identity without
            # retaining a possibly huge/private URL string.
            url_hash = _hash_text(url)
            raw = await page.evaluate(script)
            if raw is None:
                raise TypeError(
                    "page signature is NoneType, not a value")
            validated = _validate_signature(kind, raw) \
                if isinstance(kind, str) \
                else _validate_generic_signature(raw)
            url_after = page.url
            if not isinstance(url_after, str) or not url_after \
                    or _hash_text(url_after) != url_hash:
                # The sample pairs a pre-navigation URL with a
                # post-navigation DOM: not one page state.
                raise ValueError(
                    "page url changed during signature sample")
            signature = (url_hash, _normalise(validated))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - not-stable
            # Navigation destroying the context is the normal
            # case here: unknown sample, streak resets, typed
            # last error kept for the deadline report.
            state["prev"] = None
            state["streak"] = 0
            state["last_error"] = exc_note(exc)
            return False, None
        state["samples"] += 1
        state["last_error"] = None
        if signature == state["prev"]:
            state["streak"] += 1
        else:
            state["prev"] = signature
            state["streak"] = 1
        return state["streak"] >= needed, signature

    if sleep is None:
        async def sleep(seconds: float) -> None:  # noqa: F811
            # The page's own wait, as before: a page whose
            # wait raises keeps the old typed settle_error.
            await page.wait_for_timeout(seconds * 1000)

    try:
        outcome = await async_poll_until(
            _check, timeout_s=timeout, interval_s=interval,
            clock=clock, sleep=sleep)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - sleeper failure
        return SettleOutcome(
            settled=False, timed_out=False,
            error=exc_note(exc), attempts=state["attempts"],
            samples=state["samples"], clamped=clamped)
    if outcome.met:
        return SettleOutcome(
            settled=True, attempts=outcome.attempts,
            samples=state["samples"],
            elapsed_s=outcome.elapsed_s,
            clamped=clamped or outcome.clamped)
    if state["last_error"]:
        error = (f"settle unknown after {timeout:g}s: "
                 f"{state['last_error']}")
    else:
        error = (f"page still changing after {timeout:g}s "
                 "(settle_timed_out)")
    return SettleOutcome(
        settled=False, timed_out=True, error=error,
        attempts=outcome.attempts, samples=state["samples"],
        elapsed_s=outcome.elapsed_s,
        clamped=clamped or outcome.clamped)
