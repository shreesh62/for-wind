"""Retrieval Router (M19 / A2.7, Ch 14.13) — one general way to retrieve memory.

The router unifies retrieval across memory tiers. Callers describe WHAT they want
(a query, optionally which tiers) and the router fans out to the registered sources,
normalizes their results into uniform ``RetrievedItem``s, merges, ranks, de-duplicates,
and returns a single provenance-carrying list. Callers never hardcode which tier to
hit — that is the point of a router.

Design (no duplicate systems):
- Works over the existing uniform surface: any source exposing
  ``retrieve(query, top_k) -> List[MemoryEntry]`` (every ``MemoryStore``, and
  ``FailureMemory`` via its ``retrieve``). No tier internals are touched.
- Ranking is RANK-based per source (best-first position → score), then scaled by an
  optional per-source weight. This is robust regardless of each backend's internal
  scoring scheme, and keeps the router backend-agnostic (Axiom 15 — no per-tier or
  app-specific logic; tier selection is data).
- Never raises: a source that errors is skipped; the router degrades, never crashes.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

from friday.memory.interfaces import (
    MemoryTier, clean_metadata, error_note, finite_float,
    safe_count)

logger = logging.getLogger(__name__)


@dataclass
class RetrievedItem:
    """A uniform, ranked retrieval result with provenance."""

    content: str
    tier: str
    score: float
    source: str
    entry_id: str = ""
    timestamp: float = 0.0
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        # Re-typed vs mutation: huge/secret content and
        # metadata must not serialise raw.
        content = self.content if isinstance(
            self.content, str) else ""
        try:
            from friday.secrets_text import redact
            content = redact(content)
        except Exception:
            content = "[withheld: redaction failed]"
        return {
            "content": content[:20000],
            "tier": self.tier[:64] if isinstance(
                self.tier, str) else "",
            "score": round(finite_float(
                self.score, 0.0, lo=0.0, hi=1e6), 6),
            "source": self.source[:200] if isinstance(
                self.source, str) else "",
            "entry_id": self.entry_id[:512] if isinstance(
                self.entry_id, str) else "",
            "timestamp": finite_float(self.timestamp, 0.0),
            "metadata": clean_metadata(self.metadata)
            if isinstance(self.metadata, dict) else {},
        }


@dataclass
class _Source:
    tier: MemoryTier
    source: Any        # exposes retrieve(query, top_k) -> List[MemoryEntry]
    weight: float


class RetrievalRouter:
    """Routes a retrieval query across registered memory sources; merges + ranks."""

    def __init__(self) -> None:
        self._sources: Dict[str, _Source] = {}
        # Observable degradation record: maps a source name to the repr of the last
        # exception it raised during `route`. Reset at the start of each `route` call
        # so it reflects the most recent routing pass (see the degradation boundary
        # in `route`; A2.14.2 / Requirement 5.3 — failures are recorded, not swallowed).
        self._last_errors: Dict[str, str] = {}

    # --------------------------------------------------------------- registry

    def register_source(
        self, name: str, tier: MemoryTier, source: Any, *, weight: float = 1.0
    ) -> None:
        """Register a retrievable source under ``name``.

        ``source`` must expose ``retrieve(query, top_k) -> List[MemoryEntry]``
        (every ``MemoryStore`` and ``FailureMemory`` qualifies). ``weight`` scales
        this source's contribution to the merged ranking (>= 0).
        """
        if not isinstance(name, str) or not name.strip() \
                or len(name) > 200:
            raise ValueError("source name must be a bounded string")
        if isinstance(tier, str):
            try:
                tier = MemoryTier(tier)
            except ValueError:
                raise ValueError(
                    f"unknown memory tier: {tier!r}") from None
        if not isinstance(tier, MemoryTier):
            raise ValueError("tier must be a MemoryTier")
        if name not in self._sources and len(self._sources) >= 200:
            raise ValueError("retrieval source registry full (200)")
        if not callable(getattr(source, "retrieve", None)):
            raise TypeError(
                f"source {name!r} must expose a callable retrieve(query, top_k) method"
            )
        # Registering an existing name replaces the prior registration (Requirement 1.4).
        # inf weight produced inf scores (invalid JSON downstream);
        # NaN/garbage weight is no weight, not a crash or a boost.
        self._sources[name] = _Source(
            tier=tier, source=source,
            weight=finite_float(weight, 0.0, lo=0.0, hi=1000.0))

    def unregister(self, name: str) -> bool:
        return self._sources.pop(name, None) is not None

    @property
    def last_errors(self) -> Dict[str, str]:
        """Source-name → last-exception repr, recorded during the most recent ``route``.

        Empty when the last routing pass had no failing sources. Exposed so callers /
        operators can observe degraded sources rather than have failures silently
        swallowed (A2.14.2 / Requirement 5.3).
        """
        return dict(self._last_errors)

    @property
    def source_count(self) -> int:
        return len(self._sources)

    def tiers(self) -> List[MemoryTier]:
        """Distinct tiers currently registered."""
        seen: List[MemoryTier] = []
        for s in self._sources.values():
            if s.tier not in seen:
                seen.append(s.tier)
        return seen

    # ----------------------------------------------------------------- route

    def route(
        self,
        query: str,
        *,
        tiers: Optional[Iterable[MemoryTier]] = None,
        top_k: int = 10,
        per_source_k: int = 10,
    ) -> List[RetrievedItem]:
        """Retrieve across sources (optionally tier-filtered); merged + ranked.

        - When ``tiers`` is None, every registered source is queried; otherwise only
          sources whose tier is in ``tiers``.
        - Each source's results are scored by rank (1.0 for the top hit, decreasing),
          scaled by the source weight; results merge, sort by score desc,
          de-duplicate (by entry_id, else tier+content), and cap at ``top_k``.
        - Never raises; a failing source is skipped.
        """
        if tiers is None:
            wanted = None
        elif isinstance(tiers, (str, MemoryTier)):
            wanted = {tiers}
        else:
            try:
                # Bounded consumption: an unbounded tier iterable
                # must not hang/exhaust the router; over-cap
                # fails closed like an unparseable filter.
                from itertools import islice
                tier_list = list(islice(tiers, 1001))
                wanted = set(tier_list) if len(tier_list) <= 1000 \
                    else set()
            except TypeError:
                # An unparseable tier filter fails CLOSED (no
                # sources), never open to every tier.
                wanted = set()
        # Bound the request/return sizes (Requirement 2.4): never ask a source for a
        # negative count, and never let a negative `top_k` slice from the end.
        # Float/NaN counts crashed the final slice despite the
        # never-raises contract; coerce and cap both.
        per_source_k = safe_count(per_source_k, 0, cap=1000)
        top_k = safe_count(top_k, 0, cap=1000)
        collected: List[RetrievedItem] = []
        # Reset per-call so `last_errors` reflects only this routing pass.
        self._last_errors = {}
        if not isinstance(query, str) or len(query) > 20000:
            self._last_errors["router"] = (
                "query is not a bounded string; "
                "no sources queried")
            return []

        for name, s in list(self._sources.items()):
            if wanted is not None and s.tier not in wanted:
                continue
            try:
                raw_entries = s.source.retrieve(query, per_source_k)
                if isinstance(raw_entries, (str, bytes, dict)):
                    raise TypeError(
                        "retrieve must return a list of entries")
                # A generator/oversized/non-iterable result must
                # degrade this source, not crash the router or
                # flood the merge beyond what was asked for:
                # consume at most per_source_k items.
                from itertools import islice
                # Peek one extra only for sized results: a
                # generator must not be over-consumed.
                _peek = per_source_k + 1 if isinstance(
                    raw_entries, (list, tuple)) else per_source_k
                entries = list(islice(
                    raw_entries or [], _peek))
                if len(entries) > per_source_k:
                    # Truncation is degradation, not a clean
                    # complete result set.
                    self._last_errors[name] = (
                        "retrieve truncated: source returned "
                        "more than per_source_k entries")
                    entries = entries[:per_source_k]
            except Exception as exc:  # noqa: BLE001
                # DEGRADATION BOUNDARY (A2.14.2 / Requirements 5.1, 5.2, 5.3):
                # a single misbehaving source must not break routing for the rest.
                # This broad catch is deliberate and NOT a silent swallow — the
                # failure is recorded (observable via `last_errors`) and logged with
                # structured context before we continue with the healthy sources.
                # BaseException (KeyboardInterrupt/SystemExit) intentionally propagates.
                # Redacted/bounded: exception text can embed the
                # query or stored content; repr() carried it raw
                # into last_errors and the log.
                self._last_errors[name] = error_note(exc, "retrieve")
                logger.warning(
                    "retrieval_router: source %r (tier=%s) raised "
                    "during retrieve (%s); skipping this source "
                    "and continuing",
                    name,
                    getattr(s.tier, "value", s.tier),
                    type(exc).__name__,
                )
                continue
            n = len(entries)
            for i, entry in enumerate(entries):
                _meta0 = getattr(entry, "metadata", None)
                if isinstance(_meta0, dict) and (
                        _meta0.get("superseded_by")
                        or _meta0.get("deleted") is True
                        or _meta0.get("tombstoned") is True):
                    continue  # history, not current memory
                # Rank-based score in (0, 1]: top hit = 1.0, decreasing by position.
                rank_score = 1.0 - (i / n) if n > 0 else 0.0
                try:
                    metadata = getattr(entry, "metadata", {}) or {}
                    metadata = clean_metadata(metadata) \
                        if isinstance(metadata, dict) else {}
                    content = getattr(entry, "content", "")
                    _full_content = content if isinstance(
                        content, str) else ""
                    if isinstance(content, str):
                        content = content[:20000]
                    collected.append(
                        RetrievedItem(
                            content="" if content is None else str(content),
                            tier=str(getattr(
                                getattr(entry, "tier", s.tier),
                                "value", getattr(s.tier, "value", s.tier))),
                            score=finite_float(
                                rank_score * s.weight, 0.0, lo=0.0),
                            source=name,
                            entry_id=str(getattr(
                                entry, "entry_id", "") or "")[:512],
                            timestamp=finite_float(
                                getattr(entry, "timestamp", 0.0), 0.0),
                            metadata=metadata,
                        )
                    )
                    # Dedupe identity is the FULL content/id:
                    # truncation aliased distinct memories.
                    import hashlib as _hl
                    collected[-1]._dedupe_digest = _hl.sha256(
                        _full_content.encode(
                            "utf-8", "surrogatepass")).hexdigest()
                    _eid = str(getattr(entry, "entry_id", "")
                               or "")
                    collected[-1]._dedupe_id = (
                        _eid if len(_eid) <= 512 else
                        "sha256:" + _hl.sha256(_eid.encode(
                            "utf-8", "surrogatepass")).hexdigest())
                except Exception as exc:  # noqa: BLE001
                    self._last_errors[name] = error_note(
                        exc, "retrieve entry")
                    continue

        collected.sort(key=lambda it: it.score, reverse=True)
        return self._dedupe(collected)[:top_k]

    @staticmethod
    def _dedupe(items: List[RetrievedItem]) -> List[RetrievedItem]:
        """Drop duplicates, keeping the highest-scored occurrence (stable)."""
        seen: set = set()
        out: List[RetrievedItem] = []
        for it in items:
            # Entry ids are per-store: same id + identical
            # content across tiers/sources is one memory
            # (double evidence otherwise); same id with
            # different content is a distinct memory from
            # another store and is kept.  Id-less items
            # dedupe by tier+content.
            _digest = getattr(it, "_dedupe_digest", None) \
                or it.content
            _eid = getattr(it, "_dedupe_id", None) or it.entry_id
            key = ((_eid, _digest)
                   if _eid else (it.tier, _digest))
            if key in seen:
                continue
            seen.add(key)
            out.append(it)
        return out
