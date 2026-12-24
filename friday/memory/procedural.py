"""Procedural Memory — learned action patterns and repair strategies.

Stores successful UI interaction patterns and repair outcomes so
FRIDAY can learn from experience. When a similar situation is
encountered, procedural memory suggests proven strategies.

Bridges the existing ui_pattern_memory.py (wraps, doesn't replace).

Inspired by Memory OS procedural layer + Supermemory retrieval patterns.
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from friday.memory.interfaces import (
    MemoryEntry, MemoryStore, MemoryTier, finite_float,
    safe_int)
from friday.memory.stores import JSONFileStore


@dataclass
class ActionPattern:
    """A learned pattern for successful action execution."""

    action_type: str
    target_description: str
    context_hash: str  # WorldState hash when this pattern worked
    steps: List[str]  # Ordered steps that succeeded
    success_count: int = 1
    last_used: float = 0.0
    avg_duration_ms: float = 0.0
    repair_strategy: Optional[str] = None  # What repair worked if initial failed
    tags: List[str] = field(default_factory=list)

    def __post_init__(self):
        # Identifiers are hashed when overlong, never
        # truncated into an alias of a different pattern.
        import hashlib as _hl
        def _ident(value, cap):
            text = str(value or "")
            if len(text) <= cap:
                return text
            return text[:cap - 40] + ":" + _hl.sha256(
                text.encode("utf-8", "surrogatepass")
            ).hexdigest()[:32]
        self.action_type = _ident(self.action_type, 200)
        self.target_description = str(
            self.target_description or "")[:2000]
        self.context_hash = _ident(self.context_hash, 500)
        self.repair_strategy = (
            self.repair_strategy[:2000]
            if isinstance(self.repair_strategy, str) else None)
        # Steps are replayed as instructions; keep only bounded
        # strings, never an unbounded/nested payload.
        if isinstance(self.steps, (list, tuple)) and \
                len(self.steps) <= 200 and all(
                    isinstance(s, str) and s and len(s) <= 2000
                    for s in self.steps):
            self.steps = list(self.steps)
        else:
            # A truncated/coerced procedure is not the proven
            # one: no steps, so suggest_strategy returns None
            # instead of replaying a partial procedure.
            self.steps = []
        # Corrupt count is unproven (0), not one success; the
        # field default of 1 only applies when omitted.
        self.success_count = safe_int(self.success_count, 0, lo=0)
        self.last_used = finite_float(self.last_used, 0.0)
        self.avg_duration_ms = finite_float(
            self.avg_duration_ms, 0.0, lo=0.0)
        if isinstance(self.tags, str):
            self.tags = [self.tags]
        elif not isinstance(self.tags, list):
            self.tags = []

    def to_memory_entry(self) -> MemoryEntry:
        content = f"Pattern: {self.action_type} on {self.target_description} ({self.success_count} successes)"
        return MemoryEntry(
            content=content,
            tier=MemoryTier.PROCEDURAL,
            timestamp=self.last_used or time.time(),
            tags=self.tags + [self.action_type],
            metadata={
                "action_type": self.action_type,
                "target": self.target_description,
                "context_hash": self.context_hash,
                "steps": self.steps,
                "success_count": self.success_count,
                "avg_duration_ms": self.avg_duration_ms,
                "repair_strategy": self.repair_strategy,
            },
        )


@dataclass
class RepairOutcome:
    """Record of a repair attempt and its outcome."""

    failure_type: str
    repair_strategy: str
    succeeded: bool
    action_type: str
    context_description: str = ""
    timestamp: float = 0.0

    def __post_init__(self):
        self.failure_type = str(self.failure_type or "")
        self.repair_strategy = str(self.repair_strategy or "")
        self.succeeded = self.succeeded is True
        self.action_type = str(self.action_type or "")
        self.context_description = str(self.context_description or "")
        self.timestamp = finite_float(self.timestamp, 0.0)
        if not self.timestamp:
            self.timestamp = time.time()


class ProceduralMemory:
    """Manages learned action patterns and repair strategies.

    Usage:
        proc = ProceduralMemory()

        # Record a successful pattern
        proc.record_success(ActionPattern(
            action_type="click",
            target_description="Submit button on login form",
            context_hash="abc123",
            steps=["focus_window", "find_element", "click"],
        ))

        # Later, suggest a strategy for similar situation
        suggestion = proc.suggest_strategy("click", "abc123")
    """

    def __init__(self, store_path: str = "friday_data/procedural_memory.json") -> None:
        self._store: MemoryStore = JSONFileStore(store_path, max_entries=2000)
        # Bounded like every other tier: this list previously grew
        # for the life of the process.
        self._repair_log = deque(maxlen=1000)

    def record_success(self, pattern: ActionPattern) -> None:
        """Record a successful action pattern."""
        # Check if we already have this pattern (update count)
        existing = self._find_matching_pattern(
            pattern.action_type, pattern.context_hash
        )
        if existing:
            # Update existing, including the steps/strategy that
            # just succeeded; keeping the first-seen steps
            # suggested a superseded procedure forever.
            meta = existing.metadata
            meta["success_count"] = safe_int(
                meta.get("success_count", 0), 0, lo=0) + 1
            meta["avg_duration_ms"] = finite_float(
                (finite_float(meta.get("avg_duration_ms", 0), 0.0,
                              lo=0.0, hi=1e15)
                 + finite_float(pattern.avg_duration_ms, 0.0,
                                lo=0.0, hi=1e15)) / 2,
                0.0, lo=0.0)
            if pattern.steps:
                meta["steps"] = list(pattern.steps)
            if pattern.repair_strategy is not None:
                meta["repair_strategy"] = pattern.repair_strategy
            existing.timestamp = time.time()
            existing.content = (
                f"Pattern: {pattern.action_type} on "
                f"{pattern.target_description} "
                f"({meta['success_count']} successes)")
            if self._store.update(existing) is not True:
                raise RuntimeError(
                    "procedural pattern update did not land")
        else:
            # This recording IS a success, even if the caller
            # constructed the pattern with a zero count.
            pattern.success_count = max(1, pattern.success_count)
            pattern.last_used = time.time()
            self._store.store(pattern.to_memory_entry())

    def record_repair(self, outcome: RepairOutcome) -> None:
        """Record a repair attempt outcome."""
        # Store first: appending to the log before a store that
        # then failed left the two records disagreeing.
        entry = MemoryEntry(
            content=f"Repair: {outcome.repair_strategy} for {outcome.failure_type} -> {'success' if outcome.succeeded else 'failed'}",
            tier=MemoryTier.PROCEDURAL,
            timestamp=outcome.timestamp,
            tags=["repair", outcome.failure_type, outcome.action_type],
            metadata={
                "failure_type": outcome.failure_type,
                "repair_strategy": outcome.repair_strategy,
                "succeeded": outcome.succeeded,
                "action_type": outcome.action_type,
                "context": outcome.context_description,
            },
        )
        self._store.store(entry)
        self._repair_log.append(outcome)

    def suggest_strategy(
        self, action_type: str, context_hash: str
    ) -> Optional[List[str]]:
        """Suggest a proven strategy for an action in this context.

        Returns ordered steps that previously succeeded, or None.
        """
        probe = ActionPattern(
            action_type=action_type, target_description="",
            context_hash=context_hash, steps=[])
        match = self._find_matching_pattern(
            probe.action_type, probe.context_hash)
        if match and safe_int(
                match.metadata.get("success_count", 0), 0,
                lo=0) >= 1:
            steps = match.metadata.get("steps", [])
            if isinstance(steps, (list, tuple)) and len(steps) > 200:
                # A truncated procedure is not the proven one.
                return None
            if isinstance(steps, (list, tuple)) and steps:
                # Dropping empty/non-string steps presents a
                # truncated procedure as the proven one.
                if any(not isinstance(step, str) or not step
                       or len(step) > 2000 for step in steps):
                    return None
                return list(steps)
        return None

    def suggest_repair(self, failure_type: str, action_type: str) -> Optional[str]:
        """Suggest a repair strategy based on past outcomes.

        Returns the most successful repair strategy for this failure type.
        """
        # Check repair log for successful repairs
        successful_repairs: Dict[str, int] = {}
        _seen_outcomes = set()
        for outcome in self._repair_log:
            if outcome.failure_type == failure_type and \
                    outcome.action_type == action_type:
                # The same outcome recorded twice (retry /
                # duplicate delivery) is one piece of
                # evidence, not two votes for its strategy.
                _identity = (outcome.repair_strategy,
                             outcome.timestamp)
                if _identity in _seen_outcomes:
                    continue
                _seen_outcomes.add(_identity)
                key = outcome.repair_strategy
                if not isinstance(key, str) or not key:
                    continue
                # Failures count against a strategy: two early
                # successes beside five later failures must not
                # outvote a clean strategy.
                successful_repairs[key] = \
                    successful_repairs.get(key, 0) + (
                        1 if outcome.succeeded is True else -1)

        successful_repairs = {
            k: v for k, v in successful_repairs.items() if v > 0}
        if successful_repairs:
            return max(successful_repairs, key=successful_repairs.get)

        # Fall back to stored memory. A top-5 lexical fetch
        # missed the proven repair whenever newer failures
        # crowded it out; the store is capped, scan it.
        entries = self._store.list_recent(
            limit=self._store.count() or 1)
        _scores: Dict[str, int] = {}
        _seen_rows = set()
        for entry in entries:
            meta = entry.metadata if isinstance(
                entry.metadata, dict) else {}
            if meta.get("failure_type") != failure_type or \
                    meta.get("action_type") != action_type:
                continue
            strategy = meta.get("repair_strategy")
            if not isinstance(strategy, str) or not strategy:
                continue
            _row = (strategy, entry.timestamp,
                    meta.get("succeeded") is True)
            if _row in _seen_rows:
                continue
            _seen_rows.add(_row)
            _scores[strategy] = _scores.get(strategy, 0) + (
                1 if meta.get("succeeded") is True else -1)
        _scores = {k: v for k, v in _scores.items() if v > 0}
        if _scores:
            best = max(_scores, key=_scores.get)
            return best[:2000]
        return None

    def get_statistics(self) -> Dict[str, Any]:
        """Get procedural memory statistics."""
        # Scan the capped store and count only pattern rows:
        # a recent-50 window undercounted successes, and
        # repair rows inflated total_patterns.
        recent = self._store.list_recent(
            limit=self._store.count() or 1)

        action_types: Dict[str, int] = {}
        total_successes = 0
        total = 0
        for entry in recent:
            meta = entry.metadata if isinstance(
                entry.metadata, dict) else {}
            if "steps" not in meta:
                continue
            total += 1
            atype = meta.get("action_type", "unknown")
            if not isinstance(atype, str) or not atype:
                atype = "unknown"
            atype = atype[:200]
            action_types[atype] = action_types.get(atype, 0) + 1
            total_successes += safe_int(
                meta.get("success_count", 0), 0, lo=0)

        return {
            "total_patterns": total,
            "total_successes": total_successes,
            "action_types": action_types,
            "repair_outcomes": len(self._repair_log),
        }

    def _find_matching_pattern(
        self, action_type: str, context_hash: str
    ) -> Optional[MemoryEntry]:
        """Find a stored pattern matching action type and context."""
        # Lexical top-20 missed the matching context whenever
        # >20 patterns shared an action type, accumulating
        # duplicates and hiding the proven pattern. Scan the
        # capped store exactly.
        entries = self._store.list_recent(
            limit=self._store.count() or 1)
        for entry in entries:
            meta = entry.metadata if isinstance(
                entry.metadata, dict) else {}
            if (meta.get("action_type") == action_type and
                    meta.get("context_hash") == context_hash
                    and "steps" in meta):
                return entry
        return None

    def clear(self) -> None:
        """Clear all procedural memory."""
        self._store.clear()
        self._repair_log.clear()
