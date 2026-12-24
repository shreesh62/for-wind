"""M24 — VerificationEventPublisher (audit objective 4: recovery activation).

THE ROOT-CAUSE FIX. ``RecoveryEngine``, ``CompetenceModel``, and ``ReflectionEngine``
all subscribe to the ``verification.completed`` kernel event, but nothing in
``friday/`` publishes it — so the entire failure→recovery/competence/reflection loop
is DORMANT in production. This publisher is the missing producer: it emits
``verification.completed`` in the exact payload shape the existing subscribers read,
activating the loop.

Design invariants:
- Reuses the kernel event system (``make_event`` + ``kernel.publish_event``); it does
  NOT create a new event channel or bus.
- Additive & safe: without an attached kernel, publishing is a silent no-op. It never
  raises into the caller (the verdict path must not break because telemetry failed).
"""

from __future__ import annotations

import math

def _is_finite(value) -> bool:
    """math.isfinite without OverflowError on huge ints."""
    try:
        return math.isfinite(value)
    except (OverflowError, TypeError, ValueError):
        return False

from typing import Any, Optional

from friday.events.event import make_event
from friday.verification.evidence_law import ExecutionEvidence


def _clean(value, limit):
    if not isinstance(value, str):
        return ""
    try:
        from friday.secrets_text import redact
        return redact(value)[:limit]
    except Exception:
        return "[withheld]"


def _summarize_evidence(evidence: Optional[ExecutionEvidence]) -> dict:
    """A JSON-safe summary of an evidence bundle (counts of real artifacts by kind).

    The live ``ExecutionEvidence`` object is deliberately NOT placed in the event
    payload: the append-only ``EventStore`` JSON-serializes every event, so the
    payload must stay JSON-safe to remain replay-compatible. Subscribers that need
    a working evidence object build an empty one when it is absent (which faithfully
    represents an unmet requirement — its demanded evidence is missing).
    """
    if evidence is None:
        return {"artifact_count": 0, "kinds": {}}
    kinds: dict = {}
    try:
        artifacts = getattr(evidence, "artifacts", [])
        if not isinstance(artifacts, (list, tuple)):
            return {"artifact_count": None, "kinds": {},
                    "summary_error": "artifacts not a list"}
        if len(artifacts) > 1000:
            # A truncated count would read as exact.
            return {"artifact_count": None, "kinds": {},
                    "summary_error": "artifacts truncated"}
        _seen = set()
        for art in list(artifacts)[:1000]:
            if getattr(art, "is_real", False) is True:
                raw_key = getattr(getattr(art, "kind", None), "value", "")
                # The same artifact recorded twice is one
                # piece of evidence, not two.
                _identity = (
                    raw_key if isinstance(raw_key, str) else "",
                    str(getattr(art, "detail", "")).strip().lower()
                    .split("#", 1)[0].rstrip("/"),
                    str(getattr(art, "source", "")).strip().lower()
                    .split("#", 1)[0].rstrip("/"))
                if _identity in _seen:
                    continue
                _seen.add(_identity)
                key = _clean(raw_key, 64) or "unknown"
                if key not in kinds and len(kinds) >= 63:
                    key = "other"
                kinds[key] = kinds.get(key, 0) + 1
    except Exception as exc:
        # Unknown evidence is not zero artifacts.
        return {"artifact_count": None, "kinds": {},
                "summary_error": type(exc).__name__}
    return {"artifact_count": sum(kinds.values()), "kinds": kinds}


class VerificationEventPublisher:
    """Publishes ``verification.completed`` events to activate the recovery loop."""

    EVENT_TYPE = "verification.completed"
    SOURCE = "verification"

    def __init__(self, kernel: Any = None) -> None:
        self._kernel = kernel
        self.last_publish_error = ""
        self._fallback_tick = 0

    def attach(self, kernel: Any) -> None:
        """Attach a kernel; subsequent ``publish_verdict`` calls emit events."""
        self._kernel = kernel

    @property
    def active(self) -> bool:
        """True when a kernel is attached (events will be emitted)."""
        return self._kernel is not None

    def publish_verdict(
        self,
        *,
        goal_id: str,
        requirement: str,
        satisfied: bool,
        evidence: Optional[ExecutionEvidence] = None,
        capability: str = "",
        environment: str = "",
        reversible: bool = True,
        blocked: bool = False,
        competence: float = 1.0,  # pinned: recovery alternatives gate on this
    ) -> bool:
        """Emit one ``verification.completed`` event for a requirement verdict.

        Returns True if an event was published, False on no-op (no kernel) or on a
        swallowed error. Never raises into the caller.

        The payload carries exactly the fields the existing subscribers read
        (``RecoveryEngine._on_verification`` / ``CompetenceModel._on_verification`` /
        the reflection engine): goal_id, satisfied, requirement, evidence, capability,
        environment, reversible, blocked, competence.
        """
        kernel = self._kernel
        if kernel is None:
            return False
        try:
            try:
                raw_tick = kernel.health().get("tick", 0)
                if isinstance(raw_tick, bool) or not isinstance(
                        raw_tick, int) or not 0 <= raw_tick <= 2 ** 53:
                    raise ValueError("tick invalid")
                tick = raw_tick
                self._fallback_tick = max(self._fallback_tick, tick)
            except Exception as exc:
                self.last_publish_error = (
                    f"health:{type(exc).__name__}")
                self._fallback_tick += 1
                tick = self._fallback_tick
            event = make_event(
                event_type=self.EVENT_TYPE,
                source=self.SOURCE,
                logical_time=tick + 1,
                payload={
                    "goal_id": _clean(goal_id, 200),
                    "satisfied": satisfied is True
                    and blocked is not True,
                    "requirement": _clean(requirement, 1000),
                    # JSON-safe summary only (see _summarize_evidence). The live
                    # evidence object is intentionally omitted to keep events
                    # replay-serializable; subscribers build an empty bundle when
                    # a real one is absent.
                    "evidence": None,
                    "evidence_summary": _summarize_evidence(evidence),
                    "capability": _clean(capability, 100),
                    "environment": _clean(environment, 100),
                    "reversible": reversible is True,
                    "blocked": blocked is True,
                    # Out-of-range competence (e.g. 150) is corrupt,
                    # not perfect competence for recovery gating.
                    "competence": float(competence) if isinstance(
                        competence, (int, float)) and not isinstance(
                        competence, bool) and _is_finite(competence)
                    and 0.0 <= competence <= 1.0 else 0.0,
                },
            )
            kernel.publish_event(event)
            self.last_publish_error = ""
            return True
        except Exception as exc:
            # False alone conflates "no kernel" with a lost
            # verdict event that recovery never sees.
            self.last_publish_error = type(exc).__name__
            return False
