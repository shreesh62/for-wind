"""Ch 21 — Event System: thread-safe publish/subscribe bus.

Subscriptions use fnmatch patterns, e.g. "goal.*" matches "goal.created".
Handlers are invoked synchronously in the publishing thread; a failing
handler never prevents other handlers from running.
"""

from __future__ import annotations

import fnmatch
import logging
import os
import re
import threading
import uuid
from typing import Callable, Dict, List, Tuple

from friday.events.event import Event

logger = logging.getLogger(__name__)

Handler = Callable[[Event], None]

_VERDICT_KEYS = ("ok", "success", "verified", "approved",
                 "completed", "complete", "succeeded", "done")
_FAILURE_STATUSES = (
    "failed", "failure", "error", "errored", "timeout",
    "timed_out", "cancelled", "canceled", "denied", "blocked",
    "partial", "partial_success", "unverified", "not_verified",
    "skipped", "aborted", "rejected", "unknown", "incomplete",
    "pending", "queued", "running", "in_progress", "not_done",
    "truncated", "fail", "unsuccessful", "not_ok", "not-ok",
    "not ok", "errored_out", "timedout", "time_out")
_FAILURE_FLAGS = ("failed", "truncated", "timed_out", "timeout",
                  "cancelled", "canceled", "denied", "blocked",
                  "incomplete", "unverified", "not_verified",
                  "partial", "aborted", "rejected", "errored")
_COUNT_KEYS = ("exit_code", "returncode", "error_code",
               "error_count", "failure_count", "failed_count",
               "errors_count", "failures_count")


def _status_failed(status) -> bool:
    if status is False:
        return True
    if not isinstance(status, str):
        return False
    text = status.strip().lower()
    if text in _FAILURE_STATUSES:
        return True
    # "failed: boom" / "error - timeout" state the verdict
    # first; exact-match only read them as delivered.
    head = re.split(r"[^a-z_]+", text, maxsplit=1)[0]
    return head in _FAILURE_STATUSES


def _count_failed(value) -> bool:
    return isinstance(value, (int, float)) and \
        not isinstance(value, bool) and value != 0


def _result_failed(result, _depth=0) -> bool:
    try:
        if isinstance(result, str):
            return _status_failed(result)
        if isinstance(result, dict):
            if any(key in result and result[key] is not True
                   for key in _VERDICT_KEYS):
                return True
            if any(result.get(key) is True
                   for key in _FAILURE_FLAGS):
                # ok=True beside failed/timed_out/blocked...
                # is contradictory, not delivered.
                return True
            if isinstance(result.get("failed"), (int, float)) \
                    and not isinstance(result.get("failed"),
                                       bool) \
                    and result["failed"] > 0:
                return True
            if any(_count_failed(result.get(key))
                   for key in _COUNT_KEYS):
                return True
            if _status_failed(result.get("status")) or \
                    _status_failed(result.get("verdict")) or \
                    _status_failed(result.get("outcome")) or \
                    _status_failed(result.get("result_status")):
                return True
            if _depth < 2:
                for key in ("result", "verdict", "outcome"):
                    nested = result.get(key)
                    if isinstance(nested, dict) and \
                            _result_failed(nested, _depth + 1):
                        return True
            return bool(result.get("error")) or \
                bool(result.get("errors")) or \
                bool(result.get("failures"))
        for attr in _VERDICT_KEYS:
            if hasattr(result, attr):
                value = getattr(result, attr)
                if not callable(value) and value is not True:
                    return True
        if any(getattr(result, key, None) is True
               for key in _FAILURE_FLAGS):
            return True
        failed = getattr(result, "failed", None)
        if isinstance(failed, (int, float)) and \
                not isinstance(failed, bool) and failed > 0:
            return True
        if any(_count_failed(getattr(result, key, None))
               for key in _COUNT_KEYS):
            return True
        if _status_failed(getattr(result, "status", None)) or \
                _status_failed(getattr(result, "verdict", None)) \
                or _status_failed(
                    getattr(result, "outcome", None)):
            return True
        if _depth < 2:
            nested = getattr(result, "result", None)
            if isinstance(nested, dict) and \
                    _result_failed(nested, _depth + 1):
                return True
        error = getattr(result, "error", None)
        errors = getattr(result, "errors", None)
        failures = getattr(result, "failures", None)
        return (bool(error) and not callable(error)) or \
            (bool(errors) and not callable(errors)) or \
            (bool(failures) and not callable(failures))
    except Exception:  # noqa: BLE001 - corrupt verdict
        return True


class EventBus:
    """Thread-safe pattern-matching event bus."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        # pattern compiled once at subscribe: fnmatch.fnmatch
        # re-normalises name+pattern on every publish.
        self._subscriptions: Dict[str, Tuple[object, Handler]] = {}
        self._error_count = 0

    MAX_SUBSCRIPTIONS = 10_000
    MAX_PATTERN_LEN = 512

    def subscribe(self, pattern: str, handler: Handler) -> str:
        if not isinstance(pattern, str):
            raise TypeError(
                f"pattern is {type(pattern).__name__}, not str")
        if not pattern or len(pattern) > self.MAX_PATTERN_LEN:
            raise ValueError("pattern is empty or too long")
        if not callable(handler):
            raise TypeError("handler is not callable")
        subscription_id = str(uuid.uuid4())
        compiled = re.compile(
            fnmatch.translate(os.path.normcase(pattern))).match
        with self._lock:
            if len(self._subscriptions) >= self.MAX_SUBSCRIPTIONS:
                raise RuntimeError(
                    "event bus subscription cap reached; "
                    "refusing unbounded listener growth")
            self._subscriptions[subscription_id] = (compiled, handler)
        return subscription_id

    def unsubscribe(self, subscription_id: str) -> bool:
        if not isinstance(subscription_id, str):
            return False
        with self._lock:
            return self._subscriptions.pop(subscription_id, None) is not None

    def route(self, event: Event) -> List[Handler]:
        """Return handlers whose pattern matches the event type."""
        if not isinstance(getattr(event, "event_type", None), str) \
                or len(event.event_type) > 512:
            raise TypeError("event_type is not a bounded string")
        name = os.path.normcase(event.event_type)
        with self._lock:
            return [
                handler
                for match, handler in self._subscriptions.values()
                if match(name)
            ]

    def publish(self, event: Event) -> int:
        """Deliver the event to all matching handlers. Returns delivery count."""
        delivered = 0
        for handler in self.route(event):
            try:
                result = handler(event)
                # A coroutine/generator result means the handler
                # body never ran (async def / yield): counting it
                # delivered fabricates fan-out and leaks a
                # never-awaited coroutine. Close it, count error.
                import inspect as _inspect
                if _inspect.isawaitable(result) or \
                        _inspect.isgenerator(result) or \
                        _inspect.isasyncgen(result):
                    close = getattr(result, "close", None)
                    if callable(close):
                        try:
                            close()
                        except Exception:  # noqa: BLE001
                            pass
                    with self._lock:
                        self._error_count += 1
                    logger.warning(
                        "Event handler for %s returned an "
                        "un-awaited %s; not delivered",
                        str(event.event_type)[:100],
                        type(result).__name__)
                    continue
                # An explicit failure verdict is not delivery:
                # False / {"ok": False} / {"verified": False} /
                # a timeout status / non-empty errors counted
                # as delivered fabricated successful fan-out.
                # Contradictory forms count too: ok=True beside
                # status unknown/incomplete, truncated=True, a
                # non-zero exit code, or an object verdict.
                if result is False or _result_failed(result):
                    with self._lock:
                        self._error_count += 1
                    continue
                delivered += 1
            except Exception as exc:  # noqa: BLE001 - a bad handler must not break the bus
                with self._lock:
                    self._error_count += 1
                # logger.exception would print the raw handler
                # message (secrets included) with a traceback.
                from friday.exc_note import exc_note
                logger.warning(
                    "Event handler failed for %s: %s",
                    str(event.event_type)[:100], exc_note(exc))
        return delivered

    @property
    def subscription_count(self) -> int:
        with self._lock:
            return len(self._subscriptions)

    @property
    def error_count(self) -> int:
        with self._lock:
            return self._error_count
