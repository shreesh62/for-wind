"""Episodic Memory — interaction history and session logs.

Stores past interactions for:
- Long-term context (what happened before)
- Pattern recognition (repeated requests)
- User preference inference
- Debugging (what went wrong)

Persistent: survives restarts. Grows over time with consolidation.
Backend: JSONFileStore (upgradeable to SQLite/MongoDB).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from friday.memory.interfaces import (
    MemoryEntry, MemoryStore, MemoryTier, finite_float,
    safe_count, safe_int)
from friday.memory.stores import JSONFileStore


@dataclass
class Episode:
    """A recorded interaction episode."""

    user_text: str
    assistant_response: str
    mode: str = "jarvis"  # jarvis or friday
    timestamp: float = 0.0
    action_type: Optional[str] = None
    action_success: Optional[bool] = None
    complexity_level: int = 0
    duration_ms: float = 0.0
    tags: List[str] = field(default_factory=list)

    def __post_init__(self):
        self.user_text = ("" if self.user_text is None
                          else str(self.user_text))[:20000]
        self.assistant_response = (
            "" if self.assistant_response is None
            else str(self.assistant_response))[:20000]
        self.mode = (self.mode[:64]
                     if isinstance(self.mode, str) and self.mode
                     else "jarvis")
        self.action_type = (self.action_type[:200]
                            if isinstance(self.action_type, str)
                            else None)
        self.timestamp = finite_float(self.timestamp, 0.0)
        if not self.timestamp:
            self.timestamp = time.time()
        # Only a real bool is an outcome; "false"/1 from a
        # legacy row must not read as success.
        if not isinstance(self.action_success, bool):
            self.action_success = None
        self.complexity_level = safe_int(self.complexity_level, 0)
        self.duration_ms = finite_float(self.duration_ms, 0.0, lo=0.0)
        if isinstance(self.tags, str):
            self.tags = [self.tags]
        elif not isinstance(self.tags, (list, tuple)):
            self.tags = []
        # Bounded, de-duplicated: the mode tag appended on
        # store used to accumulate one copy per recall cycle.
        seen = set()
        tags = []
        for tag in list(self.tags)[:200]:
            if isinstance(tag, str) and tag:
                # Dedupe on the stored (truncated) form: two
                # tags differing past 500 stored as duplicates.
                stored = tag[:500]
                if stored not in seen:
                    seen.add(stored)
                    tags.append(stored)
        self.tags = tags

    def to_memory_entry(self) -> MemoryEntry:
        """Convert to generic MemoryEntry for storage."""
        content = f"User: {self.user_text}\nAssistant: {self.assistant_response}"
        return MemoryEntry(
            content=content,
            tier=MemoryTier.EPISODIC,
            timestamp=self.timestamp,
            tags=list(self.tags) if self.mode in self.tags
            else list(self.tags) + [self.mode],
            metadata={
                "user_text": self.user_text,
                "assistant_response": self.assistant_response,
                "mode": self.mode,
                "action_type": self.action_type,
                "action_success": self.action_success,
                "complexity": self.complexity_level,
                "duration_ms": self.duration_ms,
            },
        )


class EpisodicMemory:
    """Manages interaction history with retrieval and analysis.

    Usage:
        episodic = EpisodicMemory()
        episodic.record(Episode(
            user_text="Open Chrome",
            assistant_response="Chrome opened.",
            mode="friday",
            action_success=True,
        ))

        # Later, retrieve relevant past interactions
        relevant = episodic.recall("chrome")
    """

    def __init__(self, store_path: str = "friday_data/episodic_memory.json") -> None:
        self._store: MemoryStore = JSONFileStore(store_path, max_entries=5000)

    def record(self, episode: Episode) -> str:
        """Record an interaction episode."""
        entry = episode.to_memory_entry()
        return self._store.store(entry)

    def recall(self, query: str, top_k: int = 5) -> List[Episode]:
        """Recall past episodes relevant to a query."""
        entries = self._store.retrieve(query, top_k=top_k)
        return [self._entry_to_episode(e) for e in entries]

    def recent(self, limit: int = 10) -> List[Episode]:
        """Get most recent episodes."""
        entries = self._store.list_recent(limit=limit)
        return [self._entry_to_episode(e) for e in entries]

    def get_success_rate(self, action_type: Optional[str] = None) -> float:
        """Calculate success rate for actions (overall or by type)."""
        # Scan the capped store: a recent-100 window
        # reported 100% while older failures still existed.
        entries = self._store.list_recent(
            limit=self._store.count() or 1)
        relevant = []
        for e in entries:
            meta = e.metadata if isinstance(e.metadata, dict) else {}
            # "false" (string) is truthy; only real bools count.
            if isinstance(meta.get("action_success"), bool):
                if action_type is None or meta.get("action_type") == action_type:
                    relevant.append(meta["action_success"])

        if not relevant:
            return 0.0
        return sum(1 for s in relevant if s) / len(relevant)

    def get_frequent_commands(self, limit: int = 10) -> List[Dict[str, Any]]:
        """Get most frequently used commands."""
        entries = self._store.list_recent(
            limit=self._store.count() or 1)
        command_counts: Dict[str, int] = {}
        for e in entries:
            meta = e.metadata if isinstance(e.metadata, dict) else {}
            user_text = meta.get("user_text", "")
            if not isinstance(user_text, str):
                continue
            if user_text:
                # Count on the full command; truncating the key
                # aliased commands differing past 500 chars.
                key = user_text.lower().strip()
                command_counts[key] = command_counts.get(key, 0) + 1

        sorted_commands = sorted(command_counts.items(), key=lambda x: x[1], reverse=True)
        out = []
        for cmd, count in sorted_commands[:safe_count(limit, 0)]:
            if len(cmd) > 500:
                import hashlib as _hl
                cmd = cmd[:460] + ":" + _hl.sha256(
                    cmd.encode("utf-8", "surrogatepass")
                ).hexdigest()[:32]
            out.append({"command": cmd, "count": count})
        return out

    @property
    def total_episodes(self) -> int:
        return self._store.count()

    def clear(self) -> None:
        """Clear all episodic memory."""
        self._store.clear()

    def _entry_to_episode(self, entry: MemoryEntry) -> Episode:
        """Convert MemoryEntry back to Episode."""
        meta = entry.metadata if isinstance(entry.metadata, dict) else {}
        return Episode(
            user_text=meta.get("user_text", ""),
            assistant_response=meta.get("assistant_response", ""),
            mode=meta.get("mode", "jarvis"),
            timestamp=entry.timestamp,
            action_type=meta.get("action_type"),
            action_success=meta.get("action_success"),
            complexity_level=meta.get("complexity", 0),
            duration_ms=meta.get("duration_ms", 0),
            tags=entry.tags,
        )
