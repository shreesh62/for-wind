"""Capability Memory (M21 slice 2 / A2.11) — persistent, queryable capability view.

The fifth of the seven FAS §A2.11.1 tiers. It is a memory VIEW, **not** an
authority: the evidence-only ``CompetenceModel`` (Ch 28) remains the sole
authority on competence. This tier merely subscribes to ``competence.updated``
and records what the authority *reported* — a queryable, reflective memory of
capability outcomes keyed by ``(capability, environment)`` — so planning /
deliberation can ask "what do we know about capability X in environment Y" and
have past outcomes inform future decisions.

Memory-not-authority (Requirement 2.3): this module performs NO competence math,
never recomputes or overrides the ``CompetenceModel``, exposes no gate /
confidence-authority method, and deliberately does NOT import
``friday.competence``. It stores only the values carried on the event.

Design:
- Reuses the existing bounded ``JSONFileStore`` (auto-evicts oldest → bounded
  storage); no new persistence mechanism.
- Kernel-driven and defensive: handlers never raise into the bus.
- Upserts by ``(capability, environment)`` so there is at most one current record
  per key (no unbounded duplicates).
"""

from __future__ import annotations

import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, List, Optional

from friday.memory.interfaces import (
    MemoryEntry, MemoryStore, MemoryTier, error_note,
    event_dedupe_key, explicit_failure_payload, finite_float,
    safe_count, safe_int)
from friday.memory.stores import JSONFileStore


@dataclass
class CapabilityRecord:
    """One remembered capability outcome (JSON-projectable)."""

    capability: str
    environment: str = ""
    confidence: float = 0.0
    attempts: int = 0
    summary: str = ""
    timestamp: float = 0.0

    def __post_init__(self):
        self.capability = str(self.capability or "")
        self.environment = str(self.environment or "")
        self.confidence = finite_float(self.confidence, 0.0,
                                       lo=0.0, hi=1.0)
        self.attempts = safe_int(self.attempts, 0, lo=0,
                                 hi=10 ** 9)
        self.summary = str(self.summary or "")[:4000]
        self.timestamp = finite_float(self.timestamp, 0.0)
        if not self.timestamp:
            self.timestamp = time.time()

    def to_memory_entry(self) -> MemoryEntry:
        content = (
            f"Capability '{self.capability}' in env='{self.environment or '-'}' "
            f"(confidence={self.confidence:.2f}, attempts={self.attempts})"
        )
        return MemoryEntry(
            content=content,
            tier=MemoryTier.CAPABILITY,
            timestamp=self.timestamp,
            tags=["capability", self.capability or "", self.environment or ""],
            metadata={
                "capability": self.capability,
                "environment": self.environment,
                "confidence": self.confidence,
                "attempts": self.attempts,
                "summary": self.summary,
            },
        )


class CapabilityMemory:
    """Persistent, queryable memory VIEW of capability outcomes.

    NOT a competence authority: the ``CompetenceModel`` (Ch 28) remains the sole
    authority on competence. This tier records only what ``competence.updated``
    reported and performs no competence computation of its own.
    """

    def __init__(
        self,
        store_path: str = "friday_data/capability_memory.json",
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
        """Subscribe to ``competence.updated`` (Ch 52 — kernel-driven)."""
        if self._kernel is kernel and self._subscribed:
            return  # re-attach must not double-record events
        if self._kernel is not kernel:
            self._subscribed = set()
        # Subscribe BEFORE claiming attachment: a failed
        # subscribe left _kernel set, so retry was a no-op
        # and events were silently never recorded. The
        # closure also ignores a superseded kernel, whose
        # subscription cannot always be withdrawn.
        def _handler(event, _kernel=kernel):
            if self._kernel is _kernel:
                self._on_competence(event)
        kernel.subscribe("competence.updated", _handler)
        self._subscribed.add("competence.updated")
        self._kernel = kernel

    def _on_competence(self, event: Any) -> None:
        """Record/update the capability memory from a ``competence.updated`` event.

        Reads the payload defensively and never raises into the bus. Records only
        what the authority reported (memory-not-authority); a missing/empty
        ``capability`` skips the update entirely.
        """
        try:
            payload = getattr(event, "payload", {}) or {}
            if not isinstance(payload, dict):
                return
            capability = payload.get("capability") or ""
            if not isinstance(capability, str) \
                    or not capability.strip() \
                    or len(capability) > 500:
                return  # malformed / empty event — nothing to remember
            # Duplicate delivery is not new evidence, and a
            # stale replay must not regress the record.
            event_id = event_dedupe_key(getattr(event, "id", None))
            if event_id:
                if event_id in self._seen_events:
                    return
                self._seen_events[event_id] = None
                while len(self._seen_events) > 4096:
                    self._seen_events.popitem(last=False)
            # A present-but-corrupt measurement is a malformed
            # event: typed on last_error, never silently
            # dropped as if nothing arrived (and never
            # recorded as a measured 0).
            _conf_raw = payload.get("confidence")
            if "confidence" in payload and (
                    isinstance(_conf_raw, bool)
                    or not isinstance(_conf_raw, (int, float))):
                self.last_error = (
                    "capability memory event failed: "
                    "ValueError: confidence is "
                    f"{type(_conf_raw).__name__}, not a number")
                return
            _att_raw = payload.get("attempts")
            if "attempts" in payload and (
                    isinstance(_att_raw, bool)
                    or not isinstance(_att_raw, int)):
                self.last_error = (
                    "capability memory event failed: "
                    "ValueError: attempts is "
                    f"{type(_att_raw).__name__}, not an int")
                return
            # Missing confidence/attempts is unknown, not a
            # measured 0 that erases the remembered record.
            if "confidence" not in payload \
                    or "attempts" not in payload:
                return
            # Explicit failure beside the numbers, or a
            # NaN/bool/string measurement, is not evidence
            # that may erase the remembered record as 0.
            if explicit_failure_payload(payload):
                return
            _conf = payload.get("confidence")
            _att = payload.get("attempts")
            import math as _math
            if isinstance(_conf, bool) or not isinstance(
                    _conf, (int, float)):
                return
            try:
                if not _math.isfinite(float(_conf)):
                    return
            except OverflowError:
                return  # huge-int confidence is corrupt here
            if isinstance(_att, bool) or not isinstance(_att, int):
                return
            _env = payload.get("environment", "")
            _existing = self.recall(
                capability=capability,
                environment=_env if isinstance(_env, str) else "",
                limit=1)
            if _existing and safe_int(
                    payload.get("attempts", 0), 0, lo=0) \
                    < _existing[0].attempts:
                return  # stale replay must not regress evidence
            self.record_capability(
                capability=capability,
                environment=str(payload.get("environment", "") or ""),
                confidence=finite_float(
                    payload.get("confidence", 0.0), 0.0,
                    lo=0.0, hi=1.0),
                attempts=safe_int(payload.get("attempts", 0), 0,
                                  lo=0),
                summary=str(payload.get("summary", "") or ""),
            )
            self.last_error = ""
        except Exception as exc:  # noqa: BLE001 - never break bus
            # Degrade to no-op, but a lost capability record is
            # recorded typed, not read as remembered.
            self.last_error = error_note(
                exc, "capability memory event failed")
            return

    # ---------------------------------------------------------------- record

    def record_capability(
        self,
        *,
        capability: str,
        environment: str = "",
        confidence: float = 0.0,
        attempts: int = 0,
        summary: str = "",
    ) -> str:
        """Record a capability outcome, upserting by ``(capability, environment)``.

        Returns the stored entry id. Any prior record for the same key is deleted
        first so there is at most one current record per key (no unbounded
        duplicates). Stores only the reported values — no competence math.
        """
        if not isinstance(capability, str) \
                or not capability.strip() or len(capability) > 500:
            raise ValueError("capability must be a bounded name")
        record = CapabilityRecord(
            capability=capability,
            environment=environment,
            confidence=confidence,
            attempts=attempts,
            summary=summary,
        )
        # Atomic upsert: every prior row for the key goes (not
        # just the newest, which left stale duplicates reading
        # as current), and only once the new row validates, so
        # a bad update cannot erase the remembered capability.
        return self._store.upsert_matching(
            record.to_memory_entry(),
            lambda e: isinstance(e.metadata, dict)
            and e.metadata.get("capability") == record.capability
            and e.metadata.get("environment") == record.environment)

    # ----------------------------------------------------------------- query

    def recall(
        self,
        *,
        capability: Optional[str] = None,
        environment: Optional[str] = None,
        limit: int = 10,
    ) -> List[CapabilityRecord]:
        """Return recent capability records filtered by capability/environment."""
        k = safe_count(limit, 0)
        if k == 0:
            return []
        out: List[CapabilityRecord] = []
        seen_keys = set()
        for entry in self._store.list_recent(
                limit=self._store.count() or 1):
            m = entry.metadata if isinstance(
                entry.metadata, dict) else {}
            if capability is not None and m.get("capability") != capability:
                continue
            if environment is not None and m.get("environment") != environment:
                continue
            key = (str(m.get("capability", "")),
                   str(m.get("environment", "")))
            if key in seen_keys:
                continue  # legacy duplicate: newest already kept
            seen_keys.add(key)
            out.append(self._entry_to_record(entry))
            if len(out) >= k:
                break
        return out

    def retrieve(self, query: str, top_k: int = 5) -> List[MemoryEntry]:
        """Uniform retrieval surface (for the M19 Retrieval Router): relevance-
        ranked capability entries for ``query``. Delegates to the backing store."""
        return self._store.retrieve(query, top_k=top_k)

    @staticmethod
    def _entry_to_record(entry: MemoryEntry) -> CapabilityRecord:
        m = entry.metadata if isinstance(entry.metadata, dict) else {}
        return CapabilityRecord(
            capability=m.get("capability", ""),
            environment=m.get("environment", ""),
            confidence=m.get("confidence", 0.0),
            attempts=m.get("attempts", 0),
            summary=m.get("summary", ""),
            timestamp=entry.timestamp,
        )

    def clear(self) -> None:
        self._store.clear()
