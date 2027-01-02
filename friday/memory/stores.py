"""Memory stores — concrete backend implementations.

Local-first. JSON for simplicity, with path to SQLite and cloud.
"""

from __future__ import annotations

import json
import re
import threading
import time
import uuid
from pathlib import Path
from typing import List, Optional

from friday.memory.interfaces import (
    MemoryEntry, MemoryStore, MemoryTier, finite_float,
    safe_count, safe_int)

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOP_WORDS = frozenset({
    "which", "what", "who", "when", "where", "why", "how",
    "the", "a", "an", "is", "are", "my", "mera", "meri",
    "mere", "kya", "hai", "hain", "ka", "ki", "ke", "ko",
    "mein", "me", "do", "does", "did", "i", "you"})


_UNCACHEABLE = object()


def _has_lone_surrogate(value, depth=0) -> bool:
    """Lone surrogates anywhere in a row (content, id,
    tags, metadata keys/values): JSON ``\\ud800`` escapes
    load cleanly, but the row has no UTF-8 form, so it
    wedged every later whole-file save with a raw
    UnicodeEncodeError and no quarantine (prod26-a)."""
    if depth > 32:
        return True
    if isinstance(value, str):
        return any(0xD800 <= ord(c) <= 0xDFFF
                   for c in value)
    if isinstance(value, dict):
        return any(_has_lone_surrogate(k, depth + 1)
                   or _has_lone_surrogate(v, depth + 1)
                   for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return any(_has_lone_surrogate(v, depth + 1)
                   for v in value)
    return False


def _has_controls(value, depth=0) -> bool:
    """NUL/ANSI/control characters anywhere in a row.

    A restored row carrying ``a\\u0000b\\u001b[31mred``
    loaded clean (prod29-a): the NUL/escape survived
    into retrieval, panel and CLI surfaces as spoofed
    text, exactly what the ledger/toast cleaners strip.
    Tab/newline/carriage-return are real memory text
    and stay.
    """
    if depth > 32:
        return True
    if isinstance(value, str):
        return any(
            (ord(c) < 0x20 and c not in "\t\r\n")
            or 0x7F <= ord(c) <= 0x9F for c in value)
    if isinstance(value, dict):
        return any(_has_controls(k, depth + 1)
                   or _has_controls(v, depth + 1)
                   for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return any(_has_controls(v, depth + 1)
                   for v in value)
    return False


def _clean_controls(value, depth=0):
    """Control characters become spaces, recursively.

    The memory text survives; only the spoofing bytes
    go. Applied on every prepare (live write and load
    alike) so no path stores them again.
    """
    if depth > 32:
        return value
    if isinstance(value, str):
        return "".join(
            c if not ((ord(c) < 0x20
                       and c not in "\t\r\n")
                      or 0x7F <= ord(c) <= 0x9F)
            else " " for c in value)
    if isinstance(value, dict):
        return {_clean_controls(k, depth + 1):
                _clean_controls(v, depth + 1)
                for k, v in value.items()}
    if isinstance(value, list):
        return [_clean_controls(v, depth + 1)
                for v in value]
    if isinstance(value, tuple):
        return [_clean_controls(v, depth + 1)
                for v in value]
    return value


class JSONFileStore(MemoryStore):
    """JSON file-backed memory store. Simple, local, human-readable.

    Good for: development, small datasets, debugging.
    Scales to: ~10k entries comfortably.
    Future upgrade path: SQLite or MongoDB Atlas (Student Pack).
    """

    def __init__(self, file_path: str, max_entries: int = 5000) -> None:
        self._path = Path(file_path)
        # bool/NaN/huge caps are caller bugs, not a licence for
        # unbounded memory: fall back to the default bound.
        self._max_entries = safe_int(max_entries, 5000, lo=0,
                                     hi=100000)
        self._signature = None  # file_signature last seen
        self._entries: List[MemoryEntry] = []
        # id(entry) -> (content, lower, tokens); validated by
        # content equality, so in-place content edits and id
        # reuse after GC both stay correct.
        self._token_cache: dict = {}
        self._lock = threading.RLock()
        self.quarantined = None
        # How the corrupt original was preserved:
        # "moved" (store restarted empty), "copy"
        # (readable rows kept, original copied aside),
        # or "unmovable" (nothing moved/recreated).
        # Notice wording must not claim a move or an
        # empty recreation that never happened
        # (prod23-a).
        self.quarantine_kind = None
        # Corrupt original could not be preserved (run60-b):
        # saves refuse rather than overwrite the only copy,
        # the same contract the inbox/toast lanes keep. A
        # later mutation retries the load first, so fixing
        # storage (or a peer quarantining it) unwedges us.
        self._quarantine_failed = False
        # Wrong-type/hardlink recovery note (prod28-a),
        # surfaced by the panel like other stores'
        # last_recovery fields.
        self.last_recovery = ""
        self._load()

    def _prepare(self, entry: MemoryEntry) -> MemoryEntry:
        """A validated, redacted copy; raises before any mutation.

        The store keeps its own copy so a caller mutating the
        entry afterwards cannot rewrite stored history (or slip
        a secret past the screen) without a save.
        """
        from friday.secrets_text import contains_secret, redact_obj
        content = _clean_controls(
            "" if entry.content is None
            else str(entry.content))
        if contains_secret(content):
            raise ValueError(
                "secret values are never stored in memory")
        if len(content) > 20000:
            raise ValueError(
                "memory entry too large (>20000 chars); store a "
                "summary or a file reference instead")
        entry_id = _clean_controls(
            "" if entry.entry_id is None
            else str(entry.entry_id))
        if len(entry_id) > 256 or contains_secret(entry_id):
            raise ValueError("memory entry id is not storable")
        # A bare string tag is one tag, not chars; metadata must
        # be a dict. Size-check the serialized row BEFORE the
        # redaction scan so an oversized blob is refused cheaply
        # instead of bloating every whole-file save.
        raw_tags = entry.tags
        if isinstance(raw_tags, str):
            raw_tags = [raw_tags]
        elif not isinstance(raw_tags, (list, tuple)):
            raw_tags = []
        raw_metadata = entry.metadata
        if raw_metadata is None:
            raw_metadata = {}
        if not isinstance(raw_metadata, dict):
            raise ValueError("memory entry metadata must be a dict")
        if _has_lone_surrogate(content) \
                or _has_lone_surrogate(entry_id) \
                or _has_lone_surrogate(raw_tags) \
                or _has_lone_surrogate(raw_metadata):
            raise ValueError(
                "memory entry contains a lone surrogate; "
                "it has no UTF-8 form and cannot be stored")
        try:
            row_bytes = len(json.dumps(
                {"tags": list(raw_tags), "metadata": raw_metadata},
                allow_nan=False, default=str))
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(
                "memory entry is not serializable") from exc
        if row_bytes > 2_000_000:
            raise ValueError(
                "memory entry metadata too large (>2MB); store "
                "a summary or a file reference instead")
        _ts = finite_float(entry.timestamp, 0.0)
        if _ts > time.time() + 300.0:
            # Future-dated row would sit atop list_recent
            # (and earn full recency) indefinitely.
            _ts = time.time()
        prepared = MemoryEntry(
            content=content, tier=entry.tier,
            timestamp=_ts,
            relevance_score=entry.relevance_score,
            tags=redact_obj(_clean_controls(
                list(raw_tags))),
            metadata=redact_obj(_clean_controls(
                dict(raw_metadata))),
            entry_id=entry_id, expires_at=entry.expires_at)
        # Prove the whole row serializes (strict JSON: no NaN,
        # no sets/objects) BEFORE touching live state, so a bad
        # row can never half-apply: appended in memory, absent
        # on disk, evicting good rows on the way.  The proof
        # serialisation is cached on the prepared row (see
        # _row_json), so _save does not re-dump every row.
        self._row_json(prepared)
        return prepared

    @staticmethod
    def _row(e: MemoryEntry) -> dict:
        return {
            "content": e.content,
            "tier": e.tier.value,
            "timestamp": e.timestamp,
            "relevance_score": e.relevance_score,
            "tags": e.tags,
            "metadata": e.metadata,
            "entry_id": e.entry_id,
            "expires_at": e.expires_at,
        }

    @classmethod
    def _row_json(cls, e: MemoryEntry) -> str:
        """Serialised row, cached on the entry (deep-gaps2-d).

        Every store rewrites the whole file; re-dumping
        2,000 unchanged rows cost ~3.4ms of a 4.3ms store.
        The cache is validated against a fingerprint of
        every serialised field (tags/metadata by deep-copied
        value), so any mutation -- including in-place nested
        metadata edits by a matcher -- misses and re-dumps.
        Bytes are identical to json.dumps of the row list
        with the save separators."""
        fingerprint = None
        cached = getattr(e, "_row_json_cache", None)
        if cached is not None:
            fingerprint, text = cached
            if (e.content == fingerprint[0]
                    and e.tier.value == fingerprint[1]
                    and e.timestamp == fingerprint[2]
                    and e.relevance_score == fingerprint[3]
                    and e.tags == fingerprint[4]
                    and e.metadata == fingerprint[5]
                    and e.entry_id == fingerprint[6]
                    and e.expires_at == fingerprint[7]):
                return text
        text = json.dumps(cls._row(e), separators=(",", ":"),
                          ensure_ascii=False, allow_nan=False)
        # Fingerprint only plain JSON-shaped tags/metadata.
        # The dumps above has already proved serialisability;
        # anything more exotic (subclasses, very deep nesting)
        # simply stays uncached and is re-dumped next save,
        # rather than deepcopying arbitrary objects here.
        tags_copy = cls._json_shape_copy(e.tags)
        metadata_copy = cls._json_shape_copy(e.metadata)
        if tags_copy is not _UNCACHEABLE \
                and metadata_copy is not _UNCACHEABLE:
            e._row_json_cache = ((
                e.content, e.tier.value, e.timestamp,
                e.relevance_score, tags_copy, metadata_copy,
                e.entry_id, e.expires_at), text)
        return text

    @classmethod
    def _json_shape_copy(cls, value, _depth=0):
        """Deep copy of a plain JSON-shaped value, or the
        _UNCACHEABLE sentinel for anything else."""
        if _depth > 128:
            return _UNCACHEABLE
        kind = type(value)
        if kind in (str, int, float, bool, type(None)):
            return value
        if kind is list or kind is tuple:
            copied = []
            for item in value:
                item_copy = cls._json_shape_copy(
                    item, _depth + 1)
                if item_copy is _UNCACHEABLE:
                    return _UNCACHEABLE
                copied.append(item_copy)
            return copied if kind is list else tuple(copied)
        if kind is dict:
            copied = {}
            for key, item in value.items():
                if type(key) not in (str, int, float, bool,
                                     type(None)):
                    return _UNCACHEABLE
                item_copy = cls._json_shape_copy(
                    item, _depth + 1)
                if item_copy is _UNCACHEABLE:
                    return _UNCACHEABLE
                copied[key] = item_copy
            return copied
        return _UNCACHEABLE

    @staticmethod
    def _copy(e: MemoryEntry) -> MemoryEntry:
        # Reads hand out copies: mutating a retrieved entry must
        # not rewrite the store behind its back (unsaved, and
        # past the secret screen) -- nested metadata included.
        import copy as _copy_module
        try:
            metadata = _copy_module.deepcopy(e.metadata)
            tags = _copy_module.deepcopy(list(e.tags))
        except Exception:  # noqa: BLE001
            metadata = dict(e.metadata)
            tags = list(e.tags)
        return MemoryEntry(
            content=e.content, tier=e.tier, timestamp=e.timestamp,
            relevance_score=e.relevance_score, tags=tags,
            metadata=metadata, entry_id=e.entry_id,
            expires_at=e.expires_at)

    def _mutation_lock(self):
        """Serialise one refresh-mutate-save cycle across
        threads AND processes (prod6-a): the in-process lock
        alone let two JARVIS processes on one profile each
        refresh from the same snapshot and whole-file-save
        over each other, silently losing most concurrent
        stores while every caller got a success id."""
        from contextlib import contextmanager

        @contextmanager
        def _held():
            from friday.atomic_io import interprocess_lock
            with interprocess_lock(self._path):
                with self._lock:
                    yield
        return _held()

    def _refuse_unquarantined_locked(self) -> None:
        """Refuse a save over an unpreserved corrupt file.

        Re-judge what stands now first: a transient
        Windows EINVAL/sharing failure at load, or
        storage fixed since, must not wedge the store
        forever -- but while the corrupt original still
        cannot be preserved, a whole-file save would
        destroy it. Caller holds the mutation lock and
        has refreshed.
        """
        if getattr(self, "_quarantine_failed", False):
            self._load()
            if self._quarantine_failed:
                raise OSError(
                    "corrupt memory store could not be "
                    "quarantined; refusing to overwrite "
                    "the only copy")

    def _mutate(self, apply) -> None:
        """Apply a mutation + save, or roll memory back to disk
        truth. A failed save must not leave memory claiming a
        delete/store that a restart would resurrect/erase."""
        with self._mutation_lock():
            self._refresh_locked()
            self._refuse_unquarantined_locked()
            snapshot = self._entries
            self._entries = list(snapshot)
            try:
                apply()
                self._save()
            except BaseException:
                self._entries = snapshot
                raise

    def store(self, entry: MemoryEntry) -> str:
        """Store an entry. Auto-generates ID if empty.

        Storing an id that already exists replaces that entry
        (one row per id) instead of accumulating duplicates a
        later delete/get cannot tell apart.
        """
        prepared = self._prepare(entry)
        if self._max_entries == 0:
            return ""  # cap 0 stores nothing; never claim an id
        with self._mutation_lock():
            self._refresh_locked()
            self._refuse_unquarantined_locked()
            if not prepared.entry_id:
                existing = {e.entry_id for e in self._entries}
                prepared.entry_id = str(uuid.uuid4())[:8]
                while prepared.entry_id in existing:
                    prepared.entry_id = str(uuid.uuid4())[:8]
            if not prepared.timestamp:
                prepared.timestamp = time.time()
            snapshot = self._entries
            self._entries = [
                e for e in snapshot
                if e.entry_id != prepared.entry_id]
            self._entries.append(prepared)
            if len(self._entries) > self._max_entries:
                self._entries = self._entries[-self._max_entries:]
            try:
                self._save()
            except BaseException:
                self._entries = snapshot
                raise
        # Compat: callers read the assigned id/timestamp back.
        entry.entry_id = prepared.entry_id
        entry.timestamp = prepared.timestamp
        return prepared.entry_id

    def store_many(self, entries) -> List[str]:
        """Store a batch with ONE whole-file save.

        Durability is identical to store(): every entry is
        prepared/validated before any mutation, the batch
        lands in a single atomic save, and a failed save
        rolls memory back to disk truth.  No debounce: a
        returned id is on disk, exactly as store() promises.
        (deep-gaps-d: N store() calls rewrote the whole
        file N times.)  Duplicate ids within the batch:
        last wins, one row per id, as sequential store()
        would leave it.
        """
        prepared = [self._prepare(e) for e in entries]
        if self._max_entries == 0:
            return ["" for _ in prepared]
        if not prepared:
            return []
        with self._mutation_lock():
            self._refresh_locked()
            self._refuse_unquarantined_locked()
            existing = {e.entry_id for e in self._entries}
            now = time.time()
            for row in prepared:
                if not row.entry_id:
                    row.entry_id = str(uuid.uuid4())[:8]
                    while row.entry_id in existing:
                        row.entry_id = str(uuid.uuid4())[:8]
                existing.add(row.entry_id)
                if not row.timestamp:
                    row.timestamp = now
            batch_ids = {row.entry_id for row in prepared}
            snapshot = self._entries
            kept = [e for e in snapshot
                    if e.entry_id not in batch_ids]
            # Last wins within the batch, at its last position.
            seen = set()
            rows = []
            for row in reversed(prepared):
                if row.entry_id in seen:
                    continue
                seen.add(row.entry_id)
                rows.append(row)
            self._entries = kept + list(reversed(rows))
            if len(self._entries) > self._max_entries:
                self._entries = \
                    self._entries[-self._max_entries:]
            try:
                self._save()
            except BaseException:
                self._entries = snapshot
                raise
        for entry, row in zip(entries, prepared):
            entry.entry_id = row.entry_id
            entry.timestamp = row.timestamp
        return [row.entry_id for row in prepared]

    def update(self, entry: MemoryEntry) -> bool:
        """Replace the stored row with this id, in place.

        The delete+store dance tiers used for annotation lost
        the row entirely when the re-store failed (legacy
        secret/oversized content); update is one save with
        rollback, and preserves position/recency.
        """
        if not entry.entry_id:
            return False
        prepared = self._prepare(entry)
        found = []

        def apply():
            for i, e in enumerate(self._entries):
                if e.entry_id == prepared.entry_id:
                    if not prepared.timestamp:
                        prepared.timestamp = e.timestamp
                    self._entries[i] = prepared
                    found.append(True)
                    return
        self._mutate(apply)
        return bool(found)

    def upsert_matching(self, entry: MemoryEntry, matches) -> str:
        """Atomically drop rows matching ``matches`` and store.

        Upsert-by-key tiers deleted the old row (a save) before
        validating the new one, so a bad new value erased the
        preference/capability it was replacing.
        """
        prepared = self._prepare(entry)
        if self._max_entries == 0:
            return ""
        with self._mutation_lock():
            self._refresh_locked()
            self._refuse_unquarantined_locked()
            if not prepared.entry_id:
                existing = {e.entry_id for e in self._entries}
                prepared.entry_id = str(uuid.uuid4())[:8]
                while prepared.entry_id in existing:
                    prepared.entry_id = str(uuid.uuid4())[:8]
            if not prepared.timestamp:
                prepared.timestamp = time.time()
            snapshot = self._entries
            # Only a real True matches: a matcher returning "false"
            # (truthy) must not drop rows it never matched.
            self._entries = [e for e in snapshot
                             if matches(e) is not True]
            self._entries.append(prepared)
            if len(self._entries) > self._max_entries:
                self._entries = self._entries[-self._max_entries:]
            try:
                self._save()
            except BaseException:
                self._entries = snapshot
                raise
        entry.entry_id = prepared.entry_id
        entry.timestamp = prepared.timestamp
        return prepared.entry_id

    def retrieve(self, query: str, top_k: int = 5) -> List[MemoryEntry]:
        """Retrieve entries by text similarity (basic keyword matching).

        For production, upgrade to embedding-based retrieval via
        NVIDIA nv-embed-v1 or local sentence-transformers.
        """
        if not isinstance(query, str) or len(query) > 10000:
            return []
        query_lower = query.lower()
        if not query_lower.strip():
            # "" is a substring of everything; an empty query
            # must not return arbitrary entries as relevant.
            return []
        # Tokenised relevance: a natural multi-token query
        # ("which browser", "browser chrome") matches on its
        # content tokens, not only as an exact substring.
        # Question/function words carry no relevance and are
        # dropped when content tokens remain.
        query_words = set(_TOKEN_RE.findall(query_lower))
        content_query = query_words - _STOP_WORDS
        if content_query:
            query_words = content_query

        now = time.time()
        scored: List[tuple] = []
        with self._lock:
            self._refresh_locked()
            entries = list(self._entries)
            cache = self._token_cache
            if len(cache) > 2 * len(entries) + 64:
                cache.clear()
        for entry in entries:
            _exp = entry.expires_at
            if _exp is not None and (
                    isinstance(_exp, bool)
                    or not isinstance(_exp, (int, float))
                    or now > _exp):
                continue  # corrupt expiry is not current
            if isinstance(entry.timestamp, bool) or not isinstance(
                    entry.timestamp, (int, float)) \
                    or not isinstance(entry.content, str):
                continue
            # Tokenising every entry on every query dominated
            # retrieve at scale; cache per entry, revalidated
            # against the live content.
            cached = cache.get(id(entry))
            if cached is not None and cached[0] == entry.content:
                content_lower, content_words = cached[1], cached[2]
            else:
                content_lower = entry.content.lower()
                content_words = frozenset(
                    _TOKEN_RE.findall(content_lower))
                cache[id(entry)] = (entry.content, content_lower,
                                    content_words)
            overlap = len(query_words & content_words)
            substring = query_lower in content_lower
            if overlap == 0 and not substring:
                continue
            # Score: overlap + substring bonus + recency
            score = overlap * 2.0
            if substring:
                score += 5.0
            # Recency bonus (decays over 30 days); a future
            # timestamp (clock skew/corrupt row) earns at most
            # the full bonus, never an unbounded score.
            age = max(0.0, now - entry.timestamp)
            if age < 2592000:
                score += 1.0 - age / 2592000
            scored.append((score, entry))

        k = safe_count(top_k, 0)
        if k == 0:
            return []
        # Entries arrive chronologically and recency is part of
        # the score, so scored is near-sorted: Timsort run
        # detection beats a heap here (measured).
        scored.sort(key=lambda x: x[0], reverse=True)
        return [self._copy(entry) for _, entry in scored[:k]]

    def get_by_id(self, entry_id: str) -> Optional[MemoryEntry]:
        if not entry_id:
            return None
        now = time.time()
        with self._lock:
            self._refresh_locked()
            entries = list(self._entries)
        for entry in entries:
            if entry.entry_id == entry_id:
                if entry.expires_at is not None and \
                        now > entry.expires_at:
                    return None  # expired is not current
                return self._copy(entry)
        return None

    def delete(self, entry_id: str) -> bool:
        if not entry_id:
            return False  # never mass-delete empty-id rows
        found = []

        def apply():
            before = len(self._entries)
            self._entries = [e for e in self._entries
                             if e.entry_id != entry_id]
            if len(self._entries) < before:
                found.append(True)
        self._mutate(apply)
        return bool(found)

    def list_recent(self, limit: int = 10,
                    include_expired: bool = False
                    ) -> List[MemoryEntry]:
        k = safe_count(limit, 0)
        if k == 0:
            return []
        now = time.time()
        with self._lock:
            self._refresh_locked()
            snapshot = list(self._entries)
        # include_expired is for supersession checks only: an
        # expired newest row must still shadow older duplicates
        # or they resurrect as current.
        valid = [(i, e) for i, e in enumerate(snapshot)
                 if include_expired is True
                 or e.expires_at is None or now <= e.expires_at]
        # Chronological append order is a Timsort run; a heap
        # measured slower at this shape.
        ordered = sorted(
            valid, key=lambda pair: (pair[1].timestamp, pair[0]),
            reverse=True)
        return [self._copy(e) for _, e in ordered[:k]]

    def count(self) -> int:
        # Current entries only: expired rows are invisible to
        # retrieve/list_recent/get_by_id, so counting them
        # fabricates a live memory total.
        now = time.time()
        with self._lock:
            self._refresh_locked()
            return sum(1 for e in self._entries
                       if e.expires_at is None
                       or now <= e.expires_at)

    def clear(self) -> None:
        def apply():
            self._entries = []
        self._mutate(apply)

    def _file_signature(self):
        from friday.atomic_io import file_signature
        return file_signature(self._path)

    def _refresh_locked(self) -> None:
        """Pick up another instance/process's writes.

        Two stores on one path each held a load-time snapshot
        and whole-file saves silently erased the other's rows
        (lost update). Reload when the file changed under us;
        an externally deleted file is an external clear, not
        something our next save resurrects. Caller holds lock.
        """
        sig = self._file_signature()
        if sig == self._signature:
            return
        if sig is None:
            if self._signature is not None:
                self._entries = []
                self._token_cache.clear()
                # The corrupt original is gone by an
                # external act; a fresh save overwrites
                # nothing that still stands.
                self._quarantine_failed = False
            self._signature = None
            return
        self._load()
        self._signature = self._file_signature()

    def _quarantine_copy(self) -> None:
        """Preserve the original bytes beside the store.
        Exact bytes via quarantine_copy: a non-UTF-8
        original used to fail the surrogateescape round
        trip and report unmovable (prod11-a)."""
        from friday.atomic_io import quarantine_copy
        try:
            kept = quarantine_copy(self._path, 67108864)
        except (OSError, ValueError):
            # Windows EINVAL/sharing at the copy seam is a
            # preservation failure, not a load crash: the
            # salvaged rows stand and saves refuse (below)
            # instead of overwriting the dropped rows' only
            # copy.
            kept = None
        self.quarantined = str(kept) if kept else "unmovable"
        self.quarantine_kind = "copy" if kept else "unmovable"
        self._quarantine_failed = not kept

    def _quarantine_move(self, expected_sig) -> bool:
        """Move the corrupt store aside; False when the
        file judged corrupt is no longer on disk (peer
        instance already quarantined it and may have
        stored fresh memories -- moving that fresh store
        aside erased them, prod11-a). Caller reloads."""
        from friday.atomic_io import quarantine_move
        try:
            dest = quarantine_move(self._path, expected_sig)
        except OSError:
            self.quarantined = "unmovable"
            self.quarantine_kind = "unmovable"
            self._quarantine_failed = True
            self._signature = self._file_signature()
            return True
        if dest is None:
            return False
        self.quarantined = str(dest)
        self.quarantine_kind = "moved"
        self._quarantine_failed = False
        self._signature = self._file_signature()
        return True

    def _load(self, _attempt: int = 0) -> None:
        # Wrong-type/linked memory file (prod28-a): this
        # was the one state store still reading through
        # whatever stood at its path -- a FIFO hung boot
        # in open() forever standalone, a symlink imported
        # another profile's memories as this profile's own
        # and then wedged every save against the link with
        # no notice, a hardlink did the same against the
        # lock. Recover exactly like routines/inbox/toast:
        # quarantine the blocker (link target untouched),
        # keep any in-memory rows a mid-run swap would
        # otherwise erase, and record the quarantine so
        # the panel surfaces it instead of a silent empty.
        # One exception (suite65, the prod11-a contract):
        # a link to a regular file whose contents are
        # corrupt / wrong-schema / truncated is corrupt
        # state behind a link, not a foreign store to
        # recover from -- moving the link strands the
        # corrupt target and diverges this profile from
        # it, so link and target stand untouched,
        # quarantined="unmovable", saves refuse. Only a
        # link to a readable memory list (a foreign
        # store) or to a wrong type is recovered below.
        try:
            from friday.atomic_io import is_link_like
            import stat as _stat_link
            if is_link_like(self._path):
                _target = self._path.stat()
                if _stat_link.S_ISREG(_target.st_mode):
                    from friday.bounded_io import (
                        read_text_capped as _read_capped)
                    _peek = _read_capped(
                        self._path, 67108864)
                    # Same poisoned-number tolerance as
                    # the load below: a list with a huge
                    # int / NaN row is a readable foreign
                    # store, not corrupt-whole state.
                    _parsed = json.loads(
                        _peek,
                        parse_int=lambda t: int(t)
                        if len(t.lstrip("-")) <= 19 else 0,
                        parse_constant=lambda _c: 0)
                    if not isinstance(_parsed, list):
                        raise ValueError(
                            "linked memory is not a list")
        except Exception:  # noqa: BLE001 - fail closed
            # Corrupt/unreadable linked state (or a link
            # whose target cannot even be judged): never
            # move or diverge it. In-memory rows from a
            # mid-run swap stand; saves refuse. A broken
            # link (target gone) is wrong-type recovery
            # below, not corrupt state to preserve.
            from friday.atomic_io import is_link_like
            if is_link_like(self._path) \
                    and self._path.exists():
                self.quarantined = "unmovable"
                self.quarantine_kind = "unmovable"
                self._quarantine_failed = True
                self._signature = self._file_signature()
                return
        try:
            from friday.atomic_io import (
                recover_wrong_type_state_file)
            _dest = recover_wrong_type_state_file(
                self._path, recover_symlink_to_file=True)
        except Exception:  # noqa: BLE001 - fail closed below
            self.quarantined = "unmovable"
            self.quarantine_kind = "unmovable"
            self._quarantine_failed = True
            self._signature = self._file_signature()
            return
        if _dest is not None:
            self.quarantined = str(_dest)
            self.quarantine_kind = "moved"
            self._quarantine_failed = False
            if self._entries:
                # Mid-run swap: memory is the only copy.
                try:
                    with self._mutation_lock():
                        if not self._path.exists():
                            self._save()
                        else:
                            # A peer already recreated the
                            # store; load what stands.
                            self._load(_attempt + 1) \
                                if _attempt < 2 else None
                except Exception:  # noqa: BLE001
                    # Rows stand in memory; the next save
                    # retries against the absent path.
                    self._signature = None
            else:
                self._entries = []
                self._token_cache.clear()
                self._signature = None
            return
        # Hardlinked regular file: the other name may be
        # another profile's store, and every writer/lock
        # refuses the alias, so loading it wedged the
        # store permanently. Unlinking this name destroys
        # nothing (the data lives on at its other name,
        # the ensure_state_dir precedent); start/resave
        # from memory instead of importing foreign rows.
        try:
            import stat as _stat
            _st = self._path.lstat()
            _hardlinked = _stat.S_ISREG(_st.st_mode) \
                and _st.st_nlink > 1
        except OSError:
            _hardlinked = False
        if _hardlinked:
            try:
                from friday.atomic_io import interprocess_lock
                # Sibling lock key: the lock itself refuses
                # a hardlinked leaf, one of the shapes
                # being recovered here.
                _lock_key = self._path.with_name(
                    self._path.name + ".ensure-dir")
                with interprocess_lock(_lock_key):
                    _now = self._path.lstat()
                    if (_now.st_dev, _now.st_ino) == \
                            (_st.st_dev, _st.st_ino) \
                            and _now.st_nlink > 1:
                        self._path.unlink()
                    else:
                        raise OSError("memory file changed")
            except Exception:  # noqa: BLE001 - fail closed
                self.quarantined = "unmovable"
                self.quarantine_kind = "unmovable"
                self._quarantine_failed = True
                self._signature = self._file_signature()
                return
            self.last_recovery = (
                f"{self._path.name} was hardlinked to "
                "another file; this name was unlinked "
                "(the other name keeps the data) so this "
                "profile's memory is not imported from or "
                "wedged against another file")
            self.quarantined = None
            self.quarantine_kind = None
            self._quarantine_failed = False
            if self._entries:
                try:
                    with self._mutation_lock():
                        if not self._path.exists():
                            self._save()
                except Exception:  # noqa: BLE001
                    self._signature = None
            else:
                self._entries = []
                self._token_cache.clear()
                self._signature = None
            return
        _sig = self._file_signature()
        self._signature = _sig
        try:
            _exists = self._path.exists()
        except (OSError, ValueError):
            # Windows can raise EINVAL (22) probing an
            # invalid/unreadable path instead of returning
            # False: presence is unknown, not absent, and
            # boot must not crash on its own memory file.
            # Fail closed like an unmovable quarantine.
            self._entries = []
            self.quarantined = "unmovable"
            self.quarantine_kind = "unmovable"
            self._quarantine_failed = True
            return
        if not _exists:
            self._entries = []
            self._quarantine_failed = False
            self.quarantined = None
            self.quarantine_kind = None
            return
        try:
            from friday.bounded_io import read_text_capped
            class _DupDict(dict):
                pass
            def _no_dupes(pairs):
                # Duplicate keys: last-wins silently rewrote a
                # record. Mark the object; salvage drops that
                # row and quarantines a copy, good rows survive.
                obj = _DupDict()
                obj.has_dupes = False
                for k, v in pairs:
                    if k in obj:
                        obj.has_dupes = True
                    obj[k] = v
                return obj
            class _NonFinite:
                pass
            def _parse_int(text):
                # A >4300-digit int raised ValueError in
                # json.loads and quarantined every good
                # row with the poisoned one (prod28-a);
                # mark absurd ints like NaN so salvage
                # drops exactly that row. 19 digits covers
                # every epoch/count this store writes.
                if len(text.lstrip("-")) > 19:
                    return _NonFinite()
                return int(text)
            def _parse_float(text):
                value = float(text)
                return value if value == value \
                    and abs(value) != float("inf") \
                    else _NonFinite()
            _hooks = dict(
                object_pairs_hook=_no_dupes,
                # NaN/Infinity are not JSON: Python's
                # default accepted them and finite_float
                # coerced the row clean, leaving invalid
                # JSON live forever with no quarantine or
                # heal (prod25-a). Mark them; salvage
                # drops the row like a duplicate-key row.
                parse_constant=lambda _c: _NonFinite(),
                parse_int=_parse_int,
                parse_float=_parse_float)
            _text = read_text_capped(self._path, 67108864)
            _prefix_salvaged = False
            try:
                data = json.loads(_text, **_hooks)
            except Exception:
                # Truncated array (restore/copy cut
                # mid-row): the complete rows before the
                # cut are readable memories, not corrupt
                # ones -- salvage the prefix and let the
                # dropped-row path preserve the original
                # in a quarantine copy and heal the live
                # file (prod28-a). A non-array shape is
                # not salvageable here and re-raises into
                # the whole-file quarantine below.
                from friday.bounded_io import (
                    salvage_json_array_prefix)
                if not _text.lstrip(
                        " \t\r\n\ufeff").startswith("["):
                    raise
                data, _complete = salvage_json_array_prefix(
                    _text, **_hooks)
                if not data and not _complete:
                    # Zero complete rows salvaged is not
                    # a truncated store, it is a corrupt
                    # one ("[not json"): the copy+heal
                    # salvage path would overwrite the
                    # live file beside a copy and bypass
                    # the quarantine-move refusal when
                    # the move fails (suite65). Whole-file
                    # quarantine decides, fail-closed.
                    raise
                _prefix_salvaged = not _complete
        except Exception:
            # Corrupt store is quarantined, never silently
            # overwritten by the next save.
            self._entries = []
            if not self._quarantine_move(_sig):
                if _attempt < 2:
                    self._load(_attempt + 1)
                else:
                    # The file kept changing under every
                    # judgement: what stands was never
                    # proven ours to overwrite.
                    self._quarantine_failed = True
            return
        if not isinstance(data, list):
            # Unknown schema (dict/scalar): unknown is not empty.
            # Quarantine it instead of letting the next save
            # silently overwrite whatever it was.
            self._entries = []
            if not self._quarantine_move(_sig):
                if _attempt < 2:
                    self._load(_attempt + 1)
                else:
                    # The file kept changing under every
                    # judgement: what stands was never
                    # proven ours to overwrite.
                    self._quarantine_failed = True
            return
        # Salvage row by row: one bad row (unknown tier, wrong
        # shapes) must not quarantine every good memory with
        # it. Dropped/duplicate/over-cap rows are preserved in
        # a quarantine copy, never silently vanished.
        entries: List[MemoryEntry] = []
        dropped = _prefix_salvaged
        def _has_dupes(obj, depth=0):
            if depth > 32:
                return True
            if isinstance(obj, _NonFinite):
                return True
            if isinstance(obj, dict):
                if getattr(obj, "has_dupes", False):
                    return True
                return any(_has_dupes(v, depth + 1)
                           for v in obj.values())
            if isinstance(obj, list):
                return any(_has_dupes(v, depth + 1) for v in obj)
            return False
        # Walk newest-first and stop once the cap is full
        # (prod28-a): preparing every row of a huge
        # restored store before trimming to max_entries
        # made boot O(file) in secret scans -- 20k rows
        # took ~10s, the 64MiB read cap allows ~1M rows
        # and minutes. Newest-first is exactly the old
        # semantics (latest duplicate id wins, identical
        # empty-id rows dedupe to the latest, the last
        # max_entries valid rows stand); rows never
        # reached are over-cap/dropped either way, which
        # the quarantine copy + heal below already
        # preserve and notice. An invalid newest row does
        # not shadow an older valid row with the same id:
        # the id is only claimed by a prepared row.
        seen_ids = set()
        seen_empty = set()
        kept_reversed: List[MemoryEntry] = []
        for item in reversed(data):
            if len(kept_reversed) >= self._max_entries:
                dropped = True
                break
            if not isinstance(item, dict) or _has_dupes(item):
                dropped = True
                continue
            if _has_controls(item):
                # Kept cleaned below; dropped=True only
                # preserves the original in a quarantine
                # copy and heals the live file once.
                dropped = True
            try:
                tier = MemoryTier(item.get("tier", "working"))
            except ValueError:
                dropped = True
                continue
            if not isinstance(item.get("content"), str) \
                    or not item["content"].strip():
                # A row with no content at all ({},
                # {"bogus": 1}) is not a memory: it used
                # to become a phantom empty entry that
                # counted, listed and healed back to
                # disk as if real (prod25-a). A
                # whitespace-only row is the same phantom
                # with padding (prod26-a).
                dropped = True
                continue
            if len(item.get("content", "")) > 20000:
                dropped = True
                continue
            # Load through the same screen as a live write: a
            # legacy secret in metadata/tags/entry_id (not just
            # content) must not be resurrected into retrieval,
            # and oversized metadata must not bloat every save.
            try:
                entry = self._prepare(MemoryEntry(
                    content=item.get("content", ""),
                    tier=tier,
                    timestamp=item.get("timestamp", 0),
                    relevance_score=item.get("relevance_score", 0),
                    tags=item.get("tags", []),
                    metadata=item.get("metadata", {}),
                    entry_id=item.get("entry_id", ""),
                    expires_at=item.get("expires_at"),
                ))
            except Exception:  # noqa: BLE001 - salvage other rows
                dropped = True
                continue
            if entry.entry_id:
                if entry.entry_id in seen_ids:
                    dropped = True
                    continue
                seen_ids.add(entry.entry_id)
            else:
                # Identical empty-id legacy rows are one memory
                # counted twice (and undeletable by id).
                try:
                    # NOT _sig: that name is the judged
                    # file's signature, and rebinding it
                    # here made the heal below compare
                    # against a row's JSON, so the live
                    # file never healed and every boot
                    # minted a fresh quarantine copy
                    # whenever an empty-id row stood
                    # beside a dropped row (prod25-a).
                    _row_sig = json.dumps(
                        self._row(entry), sort_keys=True,
                        default=str)
                except (TypeError, ValueError):
                    _row_sig = None
                if _row_sig is not None \
                        and _row_sig in seen_empty:
                    dropped = True
                    continue
                if _row_sig is not None:
                    seen_empty.add(_row_sig)
            kept_reversed.append(entry)
        entries = list(reversed(kept_reversed))
        self._entries = entries
        self._token_cache.clear()
        if dropped:
            self._quarantine_copy()
            if not self._quarantine_failed:
                # Exactly-once recovery (prod24-a): the
                # copy preserved the original bytes, but
                # leaving the corrupt file live re-dropped
                # the same rows, minted a fresh quarantine
                # copy and re-noticed on every boot until
                # some unrelated save happened. Heal the
                # live file to the salvaged rows now --
                # only if it is still the exact file we
                # judged, under the mutation lock, so a
                # peer's fresh rows are never erased. A
                # failed heal keeps this boot's notice and
                # the preserved copy; saves remain safe.
                try:
                    with self._mutation_lock():
                        if self._file_signature() == _sig:
                            self._save()
                except Exception:  # noqa: BLE001
                    pass
        else:
            self._quarantine_failed = False
            # A clean (re)load after an external repair
            # must not keep reporting the old quarantine
            # as current degradation (prod23-a).
            self.quarantined = None
            self.quarantine_kind = None

    def _save(self) -> None:
        if getattr(self, "_quarantine_failed", False):
            raise OSError(
                "corrupt memory store could not be "
                "quarantined; refusing to overwrite "
                "the only copy")
        from friday.atomic_io import write_text_atomic
        # Compact separators: the whole file is rewritten on
        # every store (atomicity), and indent=2 inflated both
        # serialisation and bytes written by ~30% at 5,000
        # entries.  Same JSON value; _load parses either.
        # Row strings come from the validated per-entry cache;
        # write_text_atomic creates the parent directory.
        write_text_atomic(
            self._path,
            "[" + ",".join(self._row_json(e)
                           for e in self._entries) + "]",
            mode=0o600)
        self._signature = self._file_signature()
