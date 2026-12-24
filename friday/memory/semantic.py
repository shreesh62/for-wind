"""Semantic Memory — facts, knowledge, and embedding-based retrieval.

The semantic tier stores durable facts and knowledge with vector
embeddings for similarity search. Unlike episodic memory (events),
semantic memory holds generalized knowledge:
- User facts ("user prefers DOM over screenshots")
- Learned facts about apps/sites ("Gmail compose button is top-left")
- General knowledge the user wants remembered

Embeddings via NVIDIA nv-embed-v1 (with graceful fallback to lexical).

Inspired by Memory OS semantic layer + Supermemory retrieval patterns.
"""

from __future__ import annotations

import asyncio
import math
import time
from dataclasses import dataclass
from typing import List, Optional

from friday.memory.interfaces import (
    MemoryEntry, MemoryStore, MemoryTier, error_note,
    finite_float, safe_count, safe_int)
from friday.memory.stores import JSONFileStore


@dataclass
class Fact:
    """A semantic fact with optional embedding and temporal validity.

    Temporal edges (Memory OS pattern): facts carry valid_at/invalid_at
    timestamps instead of being overwritten. Updating a fact invalidates
    the old version rather than destroying history. Enables temporal
    reasoning ("what did I believe last week?") and clean knowledge updates.
    """

    content: str
    category: str = "general"  # general, user, app, site, preference
    confidence: float = 1.0
    embedding: Optional[List[float]] = None
    source: str = ""
    timestamp: float = 0.0
    access_count: int = 0
    valid_at: float = 0.0           # When this fact became valid
    invalid_at: Optional[float] = None  # When superseded/invalidated (None = still valid)

    def __post_init__(self):
        self.content = ("" if self.content is None
                        else str(self.content))[:20000]
        _cat = str(self.category or "general")
        if len(_cat) > 64:
            # Hash, never truncate into another category.
            import hashlib as _hl
            _cat = _cat[:24] + ":" + _hl.sha256(
                _cat.encode("utf-8", "surrogatepass")
            ).hexdigest()[:32]
        self.category = _cat
        # Unknown/garbage confidence is 0, never perfect 1.0.
        self.confidence = finite_float(self.confidence, 0.0,
                                       lo=0.0, hi=1.0)
        self.embedding = _clean_embedding(self.embedding)
        self.source = ("" if self.source is None
                       else str(self.source))[:500]
        self.timestamp = finite_float(self.timestamp, 0.0)
        if not self.timestamp:
            self.timestamp = time.time()
        self.access_count = safe_int(self.access_count, 0, lo=0)
        self.valid_at = finite_float(self.valid_at, 0.0)
        if not self.valid_at:
            self.valid_at = self.timestamp
        if self.invalid_at is not None:
            cleaned = finite_float(self.invalid_at, float("nan"))
            # NaN/inf/garbage invalidation is not "still valid
            # forever"; it is corrupt, so the fact is not
            # presented as current.
            self.invalid_at = cleaned if math.isfinite(cleaned) else 0.0

    @property
    def is_currently_valid(self) -> bool:
        """Valid now: validity window contains the present.

        A fact valid only in the future, or invalidated from a
        future time, was previously read backwards (future
        valid_at counted as current, future invalid_at counted
        as already gone).
        """
        now = time.time()
        valid_at = finite_float(self.valid_at, 0.0)
        if valid_at and now < valid_at:
            return False
        if self.invalid_at is None:
            return True
        invalid_at = finite_float(self.invalid_at, float("nan"))
        # Corrupt invalidation is not "still valid".
        return math.isfinite(invalid_at) and now < invalid_at

    def to_memory_entry(self) -> MemoryEntry:
        return MemoryEntry(
            content=self.content,
            tier=MemoryTier.SEMANTIC,
            timestamp=self.timestamp,
            tags=[self.category],
            metadata={
                "category": self.category,
                "confidence": self.confidence,
                "embedding": self.embedding,
                "source": self.source,
                "access_count": self.access_count,
                "valid_at": self.valid_at,
                "invalid_at": self.invalid_at,
            },
        )


_MAX_EMBEDDING_DIM = 16384


def _clean_embedding(value) -> Optional[List[float]]:
    """A finite numeric vector, or None.

    NaN/inf/string components poisoned cosine scores (NaN
    sorts arbitrarily) and were persisted as invalid JSON;
    an unbounded vector bloated every whole-file save.
    """
    if not isinstance(value, (list, tuple)) or not value:
        return None
    if len(value) > _MAX_EMBEDDING_DIM:
        return None
    out = []
    for component in value:
        if isinstance(component, bool):
            return None
        num = finite_float(component, float("nan"))
        if not math.isfinite(num):
            return None
        out.append(num)
    return out


def _cosine_similarity(a: List[float], b: List[float]) -> float:
    """Compute cosine similarity between two vectors."""
    a = _clean_embedding(a)
    b = _clean_embedding(b)
    if not a or not b or len(a) != len(b):
        return 0.0
    # Scale first: identical huge vectors overflowed to
    # inf/inf = NaN and read as unrelated (0.0).
    scale_a = max(abs(x) for x in a)
    scale_b = max(abs(y) for y in b)
    if scale_a == 0 or scale_b == 0:
        return 0.0
    a = [x / scale_a for x in a]
    b = [y / scale_b for y in b]
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    sim = dot / (norm_a * norm_b)
    return sim if math.isfinite(sim) else 0.0


class SemanticMemory:
    """Knowledge store with embedding-based semantic search.

    Uses NVIDIA nv-embed-v1 for embeddings when a provider is available,
    falls back to lexical (keyword) search otherwise.

    Usage:
        sem = SemanticMemory(embedding_provider=nvidia_provider)
        sem.add_fact(Fact(content="user prefers DOM over screenshots",
                          category="preference"))

        # Semantic retrieval
        results = sem.search("how should I perceive the screen?")
    """

    def __init__(
        self,
        store_path: str = "friday_data/semantic_memory.json",
        embedding_provider=None,
    ) -> None:
        self._store: MemoryStore = JSONFileStore(store_path, max_entries=3000)
        self._embedding_provider = embedding_provider
        self.last_embedding_error = ""

    @property
    def has_embeddings(self) -> bool:
        """Whether embedding-based search is available."""
        try:
            return bool(
                self._embedding_provider is not None
                and getattr(self._embedding_provider,
                            "available", False) is True
                and callable(getattr(
                    self._embedding_provider, "embed", None))
            )
        except Exception:
            return False

    def add_fact(self, fact: Fact) -> str:
        """Add a fact to semantic memory.

        Computes embedding if a provider is available.
        Re-adding the identical currently-valid fact is
        idempotent: duplicates crowded search results and
        double-counted one piece of evidence.
        """
        normalised = " ".join(
            str(fact.content or "").split()).casefold()
        if normalised:
            for entry in self._store.list_recent(limit=3000):
                meta = entry.metadata if isinstance(
                    entry.metadata, dict) else {}
                if meta.get("category") != fact.category:
                    continue
                if " ".join(str(entry.content or "").split()
                            ).casefold() != normalised:
                    continue
                if self._entry_to_fact(entry).is_currently_valid:
                    return entry.entry_id
        if self.has_embeddings and fact.embedding is None:
            fact.embedding = self._compute_embedding(fact.content)

        return self._store.store(fact.to_memory_entry())

    def add_facts(self, facts: List[Fact]) -> List[str]:
        """Add multiple facts (bounded batch)."""
        if not isinstance(facts, (list, tuple)) \
                or len(facts) > 1000:
            raise ValueError("facts must be a list of <=1000")
        return [self.add_fact(f) for f in facts]

    def search(self, query: str, top_k: int = 5, include_invalid: bool = False) -> List[Fact]:
        """Search facts by semantic similarity (embeddings) or lexical fallback.

        Args:
            query: Search query
            top_k: Number of results
            include_invalid: If True, include invalidated (historical) facts

        Returns:
            List of relevant facts, ranked by similarity (valid facts only by default)
        """
        include_invalid = include_invalid is True
        k = safe_count(top_k, 0)
        if k == 0:
            return []
        # Filtering invalid facts AFTER a 2k fetch silently
        # dropped valid facts ranked below a run of invalid
        # ones. The store is capped at 3000 and retrieval
        # already scans it; fetch the full candidate set when
        # validity filtering will shrink it.
        fetch = k if include_invalid else 3000
        if self.has_embeddings:
            results = self._semantic_search(query, fetch)
        else:
            results = self._lexical_search(query, fetch)

        if not include_invalid:
            results = [f for f in results if f.is_currently_valid]

        return results[:k]

    def update_fact(self, old_content: str, new_content: str, category: str = "general") -> bool:
        """Update a fact via temporal edges: invalidate old, add new.

        Preserves history instead of overwriting (Memory OS pattern).

        Returns True if an old fact was found and invalidated.
        """
        # Validate the replacement first: invalidating the old
        # fact and then failing to store the new one (secret /
        # oversized) left neither.
        if not isinstance(new_content, str) \
                or not new_content.strip():
            raise ValueError(
                "replacement fact must not be empty; "
                "refusing to invalidate the old fact for nothing")
        new_fact = Fact(content=new_content, category=category)
        from friday.secrets_text import contains_secret
        if contains_secret(new_fact.content):
            raise ValueError(
                "secret values are never stored in memory")
        if len(new_fact.content) > 20000:
            raise ValueError(
                "memory entry too large (>20000 chars); store a "
                "summary or a file reference instead")
        # Exact-match invalidation only: substring matching
        # mass-invalidated every fact merely containing the
        # old text ("alpha" killed alpha beta AND gamma).
        invalidated = self._invalidate_exact(
            old_content, category=new_fact.category)
        self.add_fact(new_fact)
        return invalidated

    def _invalidate_exact(self, content: str,
                          category: str = None) -> bool:
        if not isinstance(content, str) or not content.strip():
            return False
        target = " ".join(content.split()).casefold()
        now = time.time()
        found = False
        for entry in self._store.list_recent(limit=3000):
            if " ".join(str(entry.content or "").split()
                        ).casefold() != target:
                continue
            if not isinstance(entry.metadata, dict):
                continue
            if category is not None and \
                    entry.metadata.get("category") != category:
                continue  # same text, other category: untouched
            if self._entry_to_fact(entry).is_currently_valid:
                entry.metadata["invalid_at"] = now
                if self._store.update(entry) is True:
                    found = True
        return found

    def invalidate(self, content_substring: str) -> bool:
        """Mark matching facts as invalid (sets invalid_at) without deleting.

        Returns True if any fact was invalidated.
        """
        if not isinstance(content_substring, str) or \
                not content_substring.strip():
            return False  # "" matches everything: never mass-invalidate
        now = time.time()
        entries = self._store.list_recent(limit=3000)
        found = False
        for entry in entries:
            meta = entry.metadata if isinstance(
                entry.metadata, dict) else {}
            invalid_at = meta.get("invalid_at")
            _inv = finite_float(invalid_at, float("nan")) \
                if isinstance(invalid_at, (int, float)) and \
                not isinstance(invalid_at, bool) else float("nan")
            already = invalid_at is not None and \
                math.isfinite(_inv) and _inv <= now
            # Corrupt/future invalid_at must not make the fact
            # impossible to invalidate now.
            if (content_substring.lower()
                    in str(entry.content or "").lower()
                    and not already):
                entry.metadata["invalid_at"] = now
                # One atomic update: delete+store lost the fact
                # entirely when the re-store failed.
                if self._store.update(entry) is True:
                    found = True
        return found

    def get_facts_by_category(self, category: str) -> List[Fact]:
        """Get all facts in a category."""
        category = Fact(content="x", category=category).category
        entries = self._store.list_recent(limit=3000)
        facts = []
        for entry in entries:
            meta = entry.metadata if isinstance(
                entry.metadata, dict) else {}
            if meta.get("category") == category:
                facts.append(self._entry_to_fact(entry))
        return facts

    def get_user_preferences(self) -> List[Fact]:
        """Current user preference facts (invalidated excluded)."""
        return [f for f in self.get_facts_by_category("preference")
                if f.is_currently_valid]

    @property
    def total_facts(self) -> int:
        return self._store.count()

    def clear(self) -> None:
        self._store.clear()

    def _semantic_search(self, query: str, top_k: int) -> List[Fact]:
        """Embedding-based similarity search."""
        query_embedding = self._compute_embedding(query)
        if not query_embedding:
            return self._lexical_search(query, top_k)

        entries = self._store.list_recent(limit=3000)
        scored: List[tuple] = []

        for entry in entries:
            meta = entry.metadata if isinstance(
                entry.metadata, dict) else {}
            emb = _clean_embedding(meta.get("embedding"))
            if emb:
                sim = _cosine_similarity(query_embedding, emb)
                if sim > 0:
                    scored.append((sim, entry))
            else:
                # No embedding — lexical fallback score. An
                # empty query is a substring of everything and
                # must not make every fact relevant.
                q = str(query or "").lower()
                if q.strip() and q in entry.content.lower():
                    scored.append((0.5, entry))

        scored.sort(key=lambda x: x[0], reverse=True)
        return [self._entry_to_fact(e) for _, e in scored[:safe_count(top_k, 0)]]

    def _lexical_search(self, query: str, top_k: int) -> List[Fact]:
        """Keyword-based fallback search."""
        entries = self._store.retrieve(query, top_k=top_k)
        return [self._entry_to_fact(e) for e in entries]

    def _compute_embedding(self, text: str) -> Optional[List[float]]:
        """Compute an embedding via the NVIDIA provider."""
        if not self.has_embeddings:
            return None
        try:
            # embed() is async; run it appropriately. The loop
            # probe is separate: a RuntimeError FROM embed must
            # not be misread as "no loop" and retried (duplicate
            # provider call).
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                result = asyncio.run(
                    self._embedding_provider.embed(text))
            else:
                import concurrent.futures
                with concurrent.futures.ThreadPoolExecutor() as pool:
                    future = pool.submit(
                        asyncio.run, self._embedding_provider.embed(text)
                    )
                    result = future.result(timeout=30)
            cleaned = _clean_embedding(result)
            if cleaned is None:
                self.last_embedding_error = (
                    "embedding failed: provider returned an "
                    "invalid vector")
                return None
            self.last_embedding_error = ""
            return cleaned
        except Exception as exc:  # noqa: BLE001 - lexical fallback
            self.last_embedding_error = error_note(
                exc, "embedding failed")
            return None

    def _entry_to_fact(self, entry: MemoryEntry) -> Fact:
        meta = entry.metadata if isinstance(
            entry.metadata, dict) else {}
        return Fact(
            content=entry.content,
            category=meta.get("category", "general"),
            confidence=meta.get("confidence", 0.0),
            embedding=meta.get("embedding"),
            source=meta.get("source", ""),
            timestamp=entry.timestamp,
            access_count=meta.get("access_count", 0),
            valid_at=meta.get("valid_at", entry.timestamp),
            invalid_at=meta.get("invalid_at"),
        )
