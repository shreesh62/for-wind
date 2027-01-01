"""Failure Memory (M21 / A2.11) — persistent, queryable memory of failures.

The seventh memory tier. It is a CONSUMER of the M24 failure→recovery loop: it
subscribes to `verification.completed` (failures) and `recovery.proposed`, records
a structured `FailureRecord` per failure, and annotates it with the recovery that
was proposed. Planning/deliberation can then ask "have we failed at this before,
and what happened?" so past failures inform future decisions instead of being
silently repeated.

Design:
- Reuses the existing bounded `JSONFileStore` (auto-evicts oldest → bounded storage,
  audit objective 10/11); no new persistence mechanism.
- Consumes M24 `StructuredFailure` directly via `record_structured(...)`, and the
  kernel event stream via `attach(kernel)` — no duplicate failure taxonomy.
- Kernel-driven and defensive: handlers never raise into the bus.
"""

from __future__ import annotations

import re as _re
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from friday.memory.interfaces import (
    MemoryEntry, MemoryStore, MemoryTier, error_note,
    event_dedupe_key, explicit_failure_payload, finite_float,
    redact_bounded, safe_count, safe_int)
from friday.memory.stores import JSONFileStore
from friday.verification.failure import StructuredFailure


def _safe_text(value) -> str:
    # Hostile __str__ must not crash recording / leak repr:
    # only real text (and plain numbers) are fields.
    if isinstance(value, str):
        return value
    if isinstance(value, (bool, int, float)):
        return str(value)
    return ""


_PLACEHOLDER = _re.compile(
    r"(?:\[redacted(?:-[a-z]+)?\]|<redacted>)",
    _re.IGNORECASE)


def _redact_field(text: str, cap: int) -> str:
    """Redact with a lookahead window, then truncate.

    redact_bounded truncates to its cap before redacting, so a
    secret straddling the cap survived as a leaked prefix.
    Feeding cap+lookahead lets the redactor see the whole
    straddling secret; the stored field is still cap-bounded.
    """
    window = cap + 8192
    return redact_bounded(text[:window], window)[:cap]


def _collapse_secret_field(text: str, cap: int) -> str:
    """Redact, collapsing secret-bearing fields wholesale.

    The canonical redactor leaves a benign placeholder
    ("password=[redacted]") that contains_secret no
    longer flags (placeholder idempotence), but a
    failure record must not persist even the labelled
    shape. Detect the original secret or any
    placeholder spelling.
    """
    redacted = _redact_field(text, cap)
    from friday.secrets_text import contains_secret
    if contains_secret(text[:cap + 8192]) or \
            _PLACEHOLDER.search(redacted):
        return "[redacted]"
    return redacted


@dataclass
class FailureRecord:
    """One remembered failure (JSON-projectable)."""

    requirement: str
    domain: str = "unknown"
    category: str = ""
    capability: str = ""
    environment: str = ""
    goal_id: str = ""
    severity: int = 1
    message: str = ""
    recoverable: bool = True
    recovery_class: str = ""       # filled from a matching recovery.proposed
    recovery_actionable: bool = False
    timestamp: float = 0.0

    def __post_init__(self):
        # Hostile/non-text fields are unknown, never str()ed:
        # a raising __str__ must not crash recording, and a
        # secret-bearing requirement/message must not persist
        # raw into content, metadata or tags.
        def _field(value, cap):
            if isinstance(value, str):
                text = value
            elif isinstance(value, (bool, int, float)):
                text = str(value)
            else:
                return ""
            return _collapse_secret_field(text, cap)
        self.requirement = _field(self.requirement, 4000)
        self.message = _field(self.message, 4000)
        for _name in ("domain", "category", "capability",
                      "environment", "goal_id", "recovery_class"):
            setattr(self, _name, _field(getattr(self, _name), 500))
        # Corrupt severity is unknown (0), not a fabricated 1;
        # the field default only applies when omitted.
        self.severity = safe_int(self.severity, 0, lo=0, hi=100)
        self.recoverable = self.recoverable is True
        self.recovery_actionable = self.recovery_actionable is True
        self.timestamp = finite_float(self.timestamp, 0.0)
        if self.timestamp <= 0:
            self.timestamp = time.time()

    def to_memory_entry(self) -> MemoryEntry:
        content = (
            f"Failure [{self.domain}] on '{self.requirement[:80]}' "
            f"(capability={self.capability or '-'}, env={self.environment or '-'})"
        )
        return MemoryEntry(
            content=content,
            tier=MemoryTier.FAILURE,
            timestamp=self.timestamp,
            tags=["failure", self.domain, self.capability or "", self.environment or ""],
            metadata={
                "requirement": self.requirement,
                "domain": self.domain,
                "category": self.category,
                "capability": self.capability,
                "environment": self.environment,
                "goal_id": self.goal_id,
                "severity": self.severity,
                "message": self.message,
                "recoverable": self.recoverable,
                "recovery_class": self.recovery_class,
                "recovery_actionable": self.recovery_actionable,
            },
        )


class FailureMemory:
    """Persistent, queryable memory of failures + their proposed recoveries."""

    def __init__(
        self,
        store_path: str = "friday_data/failure_memory.json",
        max_entries: int = 2000,
    ) -> None:
        self._store: MemoryStore = JSONFileStore(store_path, max_entries=max_entries)
        self._kernel: Any = None
        self._subscribed: set = set()
        self._seen_events: "OrderedDict[str, None]" = OrderedDict()
        self.last_error = ""

    # Quarantine evidence from the inner JSON store
    # (prod23-a): boot collected only direct panel
    # holders, so a corrupt kernel-memory file was
    # quarantined silently and the tier restarted
    # empty with no degraded notice.
    @property
    def quarantined(self):
        return getattr(self._store, "quarantined", None)

    @property
    def quarantine_kind(self):
        return getattr(self._store, "quarantine_kind", None)

    @property
    def store_path(self):
        return getattr(self._store, "_path", None)

    # --------------------------------------------------------------- wiring

    def attach(self, kernel: Any) -> None:
        """Subscribe to the M24 failure/recovery events (Ch 52 — kernel-driven)."""
        if self._kernel is kernel and len(self._subscribed) == 2:
            return  # re-attach must not double-record events
        if self._kernel is not kernel:
            self._subscribed = set()
            self._kernel = kernel
        # Track each subscription separately: if the second
        # subscribe failed, _kernel was already set and a
        # retry returned early, so recovery annotation was
        # silently never wired (and re-subscribing the first
        # topic would double-record). Closures ignore a
        # superseded kernel that cannot be unsubscribed.
        for topic, handler in (
                ("verification.completed", self._on_verification),
                ("recovery.proposed", self._on_recovery)):
            if topic in self._subscribed:
                continue
            def _guarded(event, _kernel=kernel, _handler=handler):
                if self._kernel is _kernel:
                    _handler(event)
            # An explicit False means not subscribed: marking
            # it wired would silently never record.
            if kernel.subscribe(topic, _guarded) is not False:
                self._subscribed.add(topic)

    def _on_verification(self, event: Any) -> None:
        """Record an unmet verdict as a failure. Never raises into the bus."""
        try:
            payload = getattr(event, "payload", {}) or {}
            if not isinstance(payload, dict) or not payload:
                return  # malformed / empty event — nothing to remember
            # Only a real True is satisfied: "false" is truthy
            # and previously suppressed the failure record.
            # satisfied=True beside an explicit error is a
            # failure; an explicit ok/success with no failure
            # field is a pass, not a fabricated failure.
            if not explicit_failure_payload(payload) and (
                    payload.get("satisfied") is True
                    or payload.get("ok") is True
                    or payload.get("success") is True):
                return  # only failures are remembered
            event_id = event_dedupe_key(getattr(event, "id", None))
            if event_id and event_id in self._seen_events:
                return  # duplicate delivery, not new evidence
            requirement = payload.get("requirement", "") or ""
            self.record_failure(
                requirement=_safe_text(requirement),
                # A verification-stage detection: an unmet requirement.
                domain="verification",
                category="verification_failed",
                capability=_safe_text(payload.get("capability", "")),
                environment=_safe_text(payload.get("environment", "")),
                goal_id=_safe_text(payload.get("goal_id", "")),
                message=_safe_text(requirement),
            )
            # Mark seen only after a successful record: a
            # failed record must stay retryable on redelivery.
            if event_id:
                self._seen_events[event_id] = None
                while len(self._seen_events) > 4096:
                    self._seen_events.popitem(last=False)
            self.last_error = ""
        except Exception as exc:  # noqa: BLE001 - never break bus
            self.last_error = error_note(
                exc, "failure memory event failed")
            return

    def _on_recovery(self, event: Any) -> None:
        """Annotate the most recent failure for this goal with the recovery proposal."""
        try:
            payload = getattr(event, "payload", {}) or {}
            if not isinstance(payload, dict):
                return
            goal_id = _safe_text(payload.get("goal_id", ""))
            if not goal_id:
                return
            self._annotate_recovery(
                goal_id=goal_id,
                recovery_class=_safe_text(payload.get("failure_class", "")),
                # chosen is a dict alternative or None; False/""
                # /"false" is not an actionable recovery.
                actionable=isinstance(
                    payload.get("chosen"), dict)
                and bool(payload.get("chosen"))
                and not explicit_failure_payload(
                    payload.get("chosen")),
            )
        except Exception as exc:  # noqa: BLE001 - never break bus
            self.last_error = error_note(
                exc, "failure memory recovery annotate failed")
            return

    # ---------------------------------------------------------------- record

    def record_failure(
        self,
        *,
        requirement: str,
        domain: str = "unknown",
        category: str = "",
        capability: str = "",
        environment: str = "",
        goal_id: str = "",
        severity: int = 1,
        message: str = "",
        recoverable: bool = True,
    ) -> str:
        """Record a failure; returns the stored entry id."""
        record = FailureRecord(
            requirement=requirement, domain=domain, category=category,
            capability=capability, environment=environment, goal_id=goal_id,
            severity=severity, message=message, recoverable=recoverable,
        )
        return self._store.store(record.to_memory_entry())

    def record_structured(
            self, failure: "StructuredFailure | Any") -> str:
        """Record a first-class M24 ``StructuredFailure`` directly (richest path).

        A real ``StructuredFailure`` is consumed through its typed
        fields; any other (duck-typed) object keeps the previous
        getattr-based behaviour unchanged.
        """
        if isinstance(failure, StructuredFailure):
            return self.record_failure(
                requirement=_safe_text(failure.requirement),
                domain=getattr(failure.domain, "value",
                               str(failure.domain)),
                category=failure.category or "",
                capability=failure.capability or "",
                environment=failure.environment or "",
                goal_id=failure.goal_id or "",
                severity=safe_int(failure.severity, 1, lo=0, hi=100),
                message=_safe_text(failure.message),
                recoverable=failure.recoverable is True,
            )
        return self.record_failure(
            requirement=_safe_text(getattr(failure, "requirement", "")),
            domain=getattr(getattr(failure, "domain", None), "value",
                           str(getattr(failure, "domain", "unknown"))),
            category=getattr(failure, "category", "") or "",
            capability=getattr(failure, "capability", "") or "",
            environment=getattr(failure, "environment", "") or "",
            goal_id=getattr(failure, "goal_id", "") or "",
            severity=safe_int(getattr(failure, "severity", 1), 1,
                              lo=0, hi=100),
            message=_safe_text(getattr(failure, "message", "")),
            recoverable=getattr(failure, "recoverable", True) is True,
        )

    def _annotate_recovery(
        self, *, goal_id: str, recovery_class: str, actionable: bool
    ) -> bool:
        """Update the newest failure entry for ``goal_id`` with recovery info."""
        for entry in self._store.list_recent(
                limit=self._store.count() or 1):
            meta = entry.metadata if isinstance(
                entry.metadata, dict) else {}
            if meta.get("goal_id") == goal_id:
                entry.metadata["recovery_class"] = \
                    _collapse_secret_field(
                        recovery_class if isinstance(
                            recovery_class, str) else "", 500)
                entry.metadata["recovery_actionable"] = (
                    actionable is True)
                return self._store.update(entry) is True
        return False

    # ----------------------------------------------------------------- query

    def recall(
        self,
        *,
        capability: Optional[str] = None,
        environment: Optional[str] = None,
        domain: Optional[str] = None,
        limit: int = 10,
    ) -> List[FailureRecord]:
        """Return recent failures filtered by capability/environment/domain."""
        k = safe_count(limit, 0)
        if k == 0:
            return []
        out: List[FailureRecord] = []
        for entry in self._store.list_recent(
                limit=self._store.count() or 1):
            m = entry.metadata if isinstance(
                entry.metadata, dict) else {}
            if capability is not None and m.get("capability") != capability:
                continue
            if environment is not None and m.get("environment") != environment:
                continue
            if domain is not None and m.get("domain") != domain:
                continue
            out.append(self._entry_to_record(entry))
            if len(out) >= k:
                break
        return out

    def has_failed_before(
        self,
        requirement: str,
        *,
        capability: Optional[str] = None,
        environment: Optional[str] = None,
    ) -> bool:
        """True if a matching failure was previously recorded."""
        # Stored requirements are redacted; redact the query
        # the same way or a secret-bearing requirement could
        # never match its own record.
        req = _collapse_secret_field(
            requirement if isinstance(requirement, str) else "",
            4000).strip().lower()
        if not req:
            return False
        # A 500-row window answered "never failed" for older
        # failures still in the capped store; scan it all.
        for entry in self._store.list_recent(
                limit=self._store.count() or 1):
            m = entry.metadata if isinstance(
                entry.metadata, dict) else {}
            if capability is not None and m.get("capability") != capability:
                continue
            if environment is not None and m.get("environment") != environment:
                continue
            if req and req == str(m.get("requirement", "")).strip().lower():
                return True
        return False

    def failure_count(
        self,
        *,
        capability: Optional[str] = None,
        environment: Optional[str] = None,
        domain: Optional[str] = None,
    ) -> int:
        """Count recorded failures matching the filters."""
        count = 0
        for entry in self._store.list_recent(limit=self._store.count() or 1):
            m = entry.metadata if isinstance(
                entry.metadata, dict) else {}
            if capability is not None and m.get("capability") != capability:
                continue
            if environment is not None and m.get("environment") != environment:
                continue
            if domain is not None and m.get("domain") != domain:
                continue
            count += 1
        return count

    def statistics(self) -> Dict[str, Any]:
        """Aggregate stats: totals + distribution by domain."""
        by_domain: Dict[str, int] = {}
        recovered = 0
        recent = self._store.list_recent(limit=self._store.count() or 1)
        for entry in recent:
            meta = entry.metadata if isinstance(
                entry.metadata, dict) else {}
            dom = meta.get("domain", "unknown")
            if not isinstance(dom, str):
                dom = "unknown"
            by_domain[dom] = by_domain.get(dom, 0) + 1
            if meta.get("recovery_actionable") is True:
                recovered += 1
        return {
            "total_failures": self._store.count(),
            "by_domain": by_domain,
            "with_actionable_recovery": recovered,
        }

    def retrieve(self, query: str, top_k: int = 5) -> List[MemoryEntry]:
        """Uniform retrieval surface (for the Retrieval Router): relevance-ranked
        failure entries for ``query``. Delegates to the backing store."""
        return self._store.retrieve(query, top_k=top_k)

    @staticmethod
    def _entry_to_record(entry: MemoryEntry) -> FailureRecord:
        m = entry.metadata if isinstance(entry.metadata, dict) else {}
        return FailureRecord(
            requirement=m.get("requirement", ""),
            domain=m.get("domain", "unknown"),
            category=m.get("category", ""),
            capability=m.get("capability", ""),
            environment=m.get("environment", ""),
            goal_id=m.get("goal_id", ""),
            severity=m.get("severity", 0),
            message=m.get("message", ""),
            # "false" is truthy; only a stored real bool counts.
            # Missing recoverable is unknown, not recoverable.
            recoverable=m.get("recoverable", False) is True,
            recovery_class=m.get("recovery_class", ""),
            recovery_actionable=(
                m.get("recovery_actionable", False) is True),
            timestamp=entry.timestamp,
        )

    def clear(self) -> None:
        self._store.clear()
        # Clearing must forget dedupe state too, or redelivery
        # of a pre-clear event is suppressed forever.
        self._seen_events.clear()
        self.last_error = ""
