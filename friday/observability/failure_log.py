"""M24 — FailureLogSubscriber (audit objective 2: unified observability).

Logging becomes a CONSUMER of the event system. This subscriber listens for the
failure-bearing kernel events (``verification.completed`` failures and
``recovery.proposed``) and emits exactly one structured ``logging`` record per event,
carrying subsystem id, goal id, correlation id, logical time, failure domain, and
severity in the record's ``extra`` fields.

Invariants:
- Reuses the kernel event bus (subscribe), not a private channel.
- Never raises into the bus (a broken observer must not break event delivery),
  mirroring ``EventBus.publish`` isolation.
- Purely a consumer: it publishes nothing and mutates no world state.
"""

from __future__ import annotations

import logging
from typing import Any

from friday.events.bus import _result_failed
from friday.exc_note import exc_note
from friday.secrets_text import redact

from friday.verification.failure import FailureDomain, Severity

_LOGGER_NAME = "friday.observability.failure"

# Severity -> logging level.
_LEVEL_BY_SEVERITY = {
    Severity.LOW: logging.INFO,
    Severity.MEDIUM: logging.INFO,
    Severity.HIGH: logging.WARNING,
    Severity.CRITICAL: logging.ERROR,
}

# RecoveryLevel ordinal at/above which a recovery.proposed is a warning (HUMAN=4).
_HUMAN_LEVEL = 4


def _clean(value, limit, fallback="unknown"):
    if not isinstance(value, str) or not value:
        return fallback
    try:
        # Head several times the output bound, redacted
        # before the final cut.
        return redact(value[:4000])[:limit] or fallback
    except Exception:
        return "[withheld]"


class FailureLogSubscriber:
    """Turns failure/recovery kernel events into structured log records."""

    def __init__(self, logger: Any = None) -> None:
        self._logger = logger or logging.getLogger(_LOGGER_NAME)
        self.records_emitted = 0
        self.last_error = ""
        self._attached = []  # (kernel, event_type), identity-held

    def attach(self, kernel: Any) -> None:
        """Subscribe to the failure-bearing kernel event types."""
        for event_type in ("verification.completed",
                           "recovery.proposed"):
            if any(kernel is seen and event_type == seen_type
                   for seen, seen_type in self._attached):
                continue  # duplicate attach = duplicate records
            kernel.subscribe(event_type, self._on_event)
            self._attached.append((kernel, event_type))

    def _on_event(self, event: Any) -> None:
        """Emit one structured record for a failure/recovery event. Never raises."""
        try:
            event_type = getattr(event, "event_type", "")
            payload = getattr(event, "payload", {}) or {}
            if not isinstance(payload, dict):
                payload = {}

            if event_type == "verification.completed":
                # Only a real True is satisfied; "false" is a
                # failure. Satisfied beside any failure
                # verdict (success=False, status=fail, an
                # error count, timed_out...) is a
                # contradictory verdict, still a failure.
                if payload.get("satisfied") is True and not \
                        _result_failed(payload):
                    return
                domain = FailureDomain.VERIFICATION
                severity = Severity.HIGH
                failure_class = "verification"
                req = payload.get("requirement", "")
                message = redact(req[:4000])[:300] \
                    if isinstance(req, str) and req \
                    else "requirement unmet"
            elif event_type == "recovery.proposed":
                failure_class = _clean(payload.get("failure_class"), 50)
                raw_level = payload.get("level", 0)
                level = raw_level if isinstance(raw_level, int) and not \
                    isinstance(raw_level, bool) else 0
                level = max(0, min(10, level))
                domain = FailureDomain.UNKNOWN
                severity = Severity.HIGH if level >= _HUMAN_LEVEL else Severity.MEDIUM
                message = f"recovery proposed (class={failure_class}, level={level})"
            else:
                return

            level = _LEVEL_BY_SEVERITY.get(severity, logging.INFO)
            self._logger.log(
                level,
                "%s: %s",
                _clean(event_type, 100),
                message,
                extra={
                    "subsystem": _clean(getattr(event, "source", ""), 50),
                    "goal_id": _clean(payload.get("goal_id"), 100, ""),
                    "correlation_id": _clean(
                        getattr(event, "correlation_id", ""), 100, ""),
                    "logical_time": getattr(event, "logical_time", 0)
                    if isinstance(getattr(event, "logical_time", 0), int)
                    and not isinstance(
                        getattr(event, "logical_time", 0), bool)
                    and 0 <= getattr(event, "logical_time", 0) <= 2 ** 53
                    else 0,
                    "failure_domain": domain.value,
                    "failure_class": failure_class,
                    "severity": int(severity),
                    "event_type": _clean(event_type, 100),
                },
            )
            self.records_emitted += 1
        except Exception as exc:  # noqa: BLE001 - never break bus
            self.last_error = f"failure log emit failed: {exc_note(exc)}"
            return
