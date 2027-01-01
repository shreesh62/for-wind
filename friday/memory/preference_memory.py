"""Preference Memory (M21 / A2.11) — persistent, queryable user preferences.

One of the two seventh-tier completions. It persists durable user preferences as
upsertable ``(key, value)`` records (with an optional description) so FRIDAY's
behavior can respect them across sessions — distinct from the volatile
working-memory context that clears between sessions.

Bus note (Axiom 15 — no invented event types):
    A grep of the kernel event stream (``event_type=`` emitters and ``kernel.subscribe``
    consumers) found NO preference/user-preference event type on the bus today. The
    only preference-shaped constructs in the codebase are non-bus: semantic-memory
    ``Fact(category="preference")`` and the ``CognitiveIdentity.preferences`` direct
    API — neither is a published kernel event. Therefore this tier does NOT invent an
    application-specific event type. It is driven by its direct ``record_preference``
    API and, when attached, stores the kernel handle but subscribes to nothing. If a
    real preference event type is later introduced on the bus, ``attach`` is the single
    place to wire it (via the defensive ``_on_preference`` handler already provided).

Design:
- Reuses the existing bounded ``JSONFileStore`` (auto-evicts oldest → bounded storage);
  no new persistence mechanism.
- Mirrors ``FailureMemory``: ``attach(kernel)``, defensive handler that never raises,
  a direct ``record_*`` API, ``get``/``all`` queries, and the uniform
  ``retrieve(query, top_k)`` surface for the M19 Retrieval Router.
- Upsert semantics: at most one record per key; a newer value supersedes the older.
"""

from __future__ import annotations

import base64
import re
import time
from dataclasses import dataclass
from typing import Any, List, Optional

from friday.memory.interfaces import (
    MemoryEntry, MemoryStore, MemoryTier, error_note,
    finite_float, safe_count, safe_int)
from friday.memory.stores import JSONFileStore

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _safe_str(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (bool, int, float)):
        return str(value)
    return ""


def _redact_text(value: str) -> str:
    try:
        from friday.memory.interfaces import redact_bounded
        return redact_bounded(value, 20000)
    except Exception:
        return "[withheld]"


def _encode_key(key: Any) -> str:
    raw = _safe_str(key).encode("utf-8", "surrogatepass")
    # Hex, chunked with underscores every 4 chars.  The
    # previous chunked-base64 form could spell a secret
    # label across a chunk boundary (e.g. "...oTPg.r5A"
    # reads as an OTP label plus code to the store
    # screen), which masked the tail to [redacted] and
    # silently lost the key (suite10 provenance property,
    # decision id with mathematical/Tamil characters).
    # Hex chunks contain only [0-9a-f], so no label word
    # can form.  The separator must not be one the secret
    # screen treats as joining a digit run (space, hyphen
    # or, since prod5-d, dot): hex-encoding a numeric id,
    # a long run of one character, or a canonical
    # ``id-sha256:<hex>`` identity yields an all-digit hex
    # body, so dot-chunked it read as a dotted card number
    # and the store screen masked its middle, corrupting
    # every secret-shaped and bare-numeric decision id
    # (suite42).  Underscores break digit runs for the
    # screen while keeping the token identifier-shaped.
    body = raw.hex()
    return "prefh_" + "_".join(
        body[i:i + 4] for i in range(0, len(body), 4))


def _decode_key(stored: Any) -> str:
    text = str(stored or "")
    if text.startswith("prefh_"):
        # Current underscore chunks and legacy dot chunks
        # (pre-suite42 rows) decode identically.
        body = text[6:].replace(".", "").replace("_", "")
        try:
            return bytes.fromhex(body).decode(
                "utf-8", "surrogatepass")
        except ValueError:
            # fromhex / utf-8 decode failures only
            # (UnicodeDecodeError included); a corrupt stored
            # key reads back verbatim, never guessed.  Narrow
            # on purpose: anything else is a real bug and must
            # not masquerade as a legacy key, and the blind13
            # exception inventory pins broad handlers exactly
            # (run19 + suite13).
            return text
    if text.startswith("pref_"):
        body = text[5:].replace(".", "")
        try:
            return base64.urlsafe_b64decode(
                body + "=" * (-len(body) % 4)).decode(
                    "utf-8", "surrogatepass")
        except ValueError:
            # binascii.Error and UnicodeDecodeError are both
            # ValueError subclasses.
            return text
    return text  # legacy raw key


def _legacy_encoded_key(text: str) -> str:
    """Decoded key of a canonical pre-suite42 encoding.

    Returns the identity a dot-chunked hex (or
    chunked-base64) stored row carries, or ``""`` when
    ``text`` is not a canonical legacy encoding at all.
    Canonicality is
    the guard: a corrupt or merely prefh_-prefixed raw key
    (``prefh_zzzz``, ``pref_fake``) never re-encodes to
    itself, so it is left for the store screen verbatim.
    """
    if text.startswith("prefh_") and "." in text[6:]:
        decoded = _decode_key(text)
        body = decoded.encode(
            "utf-8", "surrogatepass").hex()
        legacy = "prefh_" + ".".join(
            body[i:i + 4] for i in range(0, len(body), 4))
        return decoded if legacy == text else ""
    if text.startswith("pref_") and "." in text[5:]:
        decoded = _decode_key(text)
        body = base64.urlsafe_b64encode(
            decoded.encode(
                "utf-8", "surrogatepass")).decode(
                    "ascii").rstrip("=")
        legacy = "pref_" + ".".join(
            body[i:i + 4] for i in range(0, len(body), 4))
        return decoded if legacy == text else ""
    return ""


def _migrate_encoded_key(value: Any) -> Any:
    """Re-encode a legacy stored key in the current form.

    Rows written before suite42 carry dot-chunked keys,
    which the store's secret screen now masks as dotted
    card numbers on load, corrupting the identity before
    the preference layer can decode it.  Re-encoding the
    same identity with underscore chunks before the
    screen preserves it; the screen still judges every
    other field, and a decoded identity that is itself
    secret material (never produced by the resolver,
    which hashes those ids first) is not migrated, so
    migration cannot launder a crafted encoded secret
    past the screen.
    """
    if not isinstance(value, str):
        return value
    decoded = _legacy_encoded_key(value)
    if not decoded or len(decoded) > 500 \
            or not decoded.strip():
        return value
    if _decoded_is_secret_material(decoded):
        return value
    return _encode_key(decoded)


# Migration-only guard, deliberately local: the memory
# tier imports no other subsystem (m21 isolation), so it
# cannot reuse the deliberation secret-material predicate.
# This only decides whether an already-encoded legacy
# identity may change separator before the store screen;
# it is not a general secret detector, and the screen
# still judges the row either way.
_SECRET_IDENTITY_RE = re.compile(
    r"(?i)(?:\b(?:password|passwd|passphrase|pwd|"
    r"api[_ -]?key|access[_ -]?token|auth[_ -]?token|"
    r"refresh[_ -]?token|secret|private[_ -]?key|"
    r"signing[_ -]?key|encryption[_ -]?key|"
    r"access[_ -]?key|ssh[_ -]?key|credential|cookie|"
    r"session|otp|pin|cvv|token|bearer|auth)\b"
    r"\s*(?:[:=]|\bis\b)\s*\S+"
    r"|\b(?:sk|gh[pousr]|xox[baprs]|glpat|Bearer)[-_ ]"
    r"|<redacted>|\[redacted\]"
    r"|-----BEGIN [A-Z0-9 ]*PRIVATE KEY)")


def _decoded_is_secret_material(decoded: str) -> bool:
    return bool(_SECRET_IDENTITY_RE.search(decoded))


class _PreferenceStore(JSONFileStore):
    """JSON store that migrates legacy encoded keys.

    ``_prepare`` is the one funnel for live writes and
    load-time salvage alike, so transforming the encoded
    key fields (metadata ``key`` and tags) there covers
    rows already on disk without pre-reading the file or
    disturbing the generic store's quarantine handling.
    The caller's entry is never mutated.
    """

    def _prepare(self, entry: MemoryEntry) -> MemoryEntry:
        tags = entry.tags
        if isinstance(tags, str):
            tags = _migrate_encoded_key(tags)
        elif isinstance(tags, (list, tuple)):
            tags = [_migrate_encoded_key(tag)
                    for tag in tags]
        metadata = entry.metadata
        if isinstance(metadata, dict) \
                and "key" in metadata:
            metadata = dict(metadata)
            metadata["key"] = _migrate_encoded_key(
                metadata["key"])
        if tags is entry.tags \
                and metadata is entry.metadata:
            return super()._prepare(entry)
        return super()._prepare(MemoryEntry(
            content=entry.content,
            tier=entry.tier,
            timestamp=entry.timestamp,
            relevance_score=entry.relevance_score,
            tags=tags,
            metadata=metadata,
            entry_id=entry.entry_id,
            expires_at=entry.expires_at))


def _validate_value(value: Any, depth: int = 0,
                    budget: list = None) -> None:
    """Finite, bounded, JSON-shaped preference value.

    json.dumps(default=str) silently stringified arbitrary
    objects, a huge int crashed with a digit-limit error,
    and a deeply nested value could crash later loads.
    """
    if budget is None:
        budget = [10000]
    budget[0] -= 1
    if budget[0] < 0 or depth > 32:
        raise ValueError("preference value too deeply nested")
    if value is None or isinstance(value, (str, bool)):
        if isinstance(value, str) and len(value) > 20000:
            raise ValueError("preference value too large")
        return
    if isinstance(value, int):
        if value.bit_length() > 4096:
            raise ValueError("preference value integer too large")
        return
    if isinstance(value, float):
        import math as _math
        if not _math.isfinite(value):
            raise ValueError("preference value must be finite")
        return
    if isinstance(value, dict):
        if len(value) > 1000:
            raise ValueError("preference value too large")
        for k, v in value.items():
            if not isinstance(k, str) or len(k) > 500:
                raise ValueError(
                    "preference value keys must be bounded strings")
            _validate_value(v, depth + 1, budget)
        return
    if isinstance(value, (list, tuple)):
        if len(value) > 1000:
            raise ValueError("preference value too large")
        for v in value:
            _validate_value(v, depth + 1, budget)
        return
    raise TypeError("preference value is not JSON-shaped")


@dataclass
class PreferenceRecord:
    """One remembered user preference (JSON-projectable).

    M25 additive fields (after existing ones) extend the record with contextual
    scope, confidence, lifecycle counters, and provenance. Existing callers that
    construct ``PreferenceRecord(key=..., value=...)`` continue to work — new
    fields have safe defaults that preserve prior behavior.
    """

    key: str
    value: Any
    description: str = ""
    timestamp: float = 0.0
    # --- M25 additive fields (safe defaults preserve prior behavior) ---
    context_scope: str = ""             # "goal:<id>", "env:<name>", "category:<cat>", or ""
    preference_class: str = "contextual"  # one-time | session | contextual | general | credential-ref
    confidence: float = 0.5             # empirical confidence [0, 1]
    reuse_count: int = 0                # how many times successfully reapplied
    last_verified: float = 0.0          # timestamp of last successful application
    corrections: int = 0                # how many times corrected
    superseded_by: str = ""             # key of the preference that superseded this one
    provenance: str = ""                # how this preference was learned (explicit/repeated/inferred)

    def __post_init__(self):
        self.key = _safe_str(self.key)
        # Description lands in screened content: a labelled
        # secret in it must never persist raw.
        self.description = _redact_text(
            _safe_str(self.description))[:4000]
        if isinstance(self.value, str):
            self.value = _redact_text(self.value)
        self.timestamp = finite_float(self.timestamp, 0.0)
        if not self.timestamp:
            self.timestamp = time.time()
        self.context_scope = _safe_str(self.context_scope)[:500]
        self.preference_class = (
            _safe_str(self.preference_class)
            or "contextual")[:100]
        # Corrupt confidence is unknown (0), not a fabricated
        # medium 0.5; the field default applies when omitted.
        self.confidence = finite_float(self.confidence, 0.0,
                                       lo=0.0, hi=1.0)
        self.reuse_count = safe_int(self.reuse_count, 0, lo=0,
                                    hi=10 ** 9)
        self.last_verified = finite_float(self.last_verified, 0.0)
        if self.last_verified > time.time() + 300.0:
            # A future verification is corrupt, not freshly
            # verified forever; cap at now.
            self.last_verified = time.time()
        self.corrections = safe_int(self.corrections, 0, lo=0,
                                    hi=10 ** 9)
        self.superseded_by = _safe_str(self.superseded_by)[:500]
        self.provenance = _redact_text(_safe_str(self.provenance))[:1000]

    def to_memory_entry(self) -> MemoryEntry:
        # The key is an identifier, not a value: a numeric
        # decision id ("0000000000000") embedded raw in
        # content/metadata reads as a card-like digit run
        # to the store's secret screen, which refused the
        # record and silently lost provenance.  Store the
        # key encoded (decoded on read, legacy raw keys
        # still readable) and keep raw key/value out of
        # the screened content; metadata carries them.
        content = (
            "Preference record"
            + (f" ({self.description})" if self.description else "")
        )
        return MemoryEntry(
            content=content,
            tier=MemoryTier.PREFERENCE,
            timestamp=self.timestamp,
            tags=["preference", _encode_key(self.key)],
            metadata={
                "key": _encode_key(self.key),
                "value": self.value,
                "description": self.description,
                "context_scope": self.context_scope,
                "preference_class": self.preference_class,
                "confidence": self.confidence,
                "reuse_count": self.reuse_count,
                "last_verified": self.last_verified,
                "corrections": self.corrections,
                "superseded_by": self.superseded_by,
                "provenance": self.provenance,
            },
        )


class PreferenceMemory:
    """Persistent, queryable, upsertable memory of user preferences."""

    def __init__(
        self,
        store_path: str = "friday_data/preference_memory.json",
        max_entries: int = 1000,
    ) -> None:
        self._store: MemoryStore = _PreferenceStore(store_path, max_entries=max_entries)
        self._kernel: Any = None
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
        """Store the kernel handle.

        No preference event type exists on the bus today (see module docstring —
        Axiom 15: no invented event types), so this tier subscribes to nothing and
        is driven by its direct ``record_preference`` API. If a real preference
        event type is introduced later, subscribe to it here and route it through
        the defensive ``_on_preference`` handler below.
        """
        self._kernel = kernel

    def _on_preference(self, event: Any) -> None:
        """Defensive handler for a (future) preference event. Never raises into the bus.

        Reads ``key``/``value``/``description`` defensively from the event payload and
        upserts the preference. Currently unused (no such event type exists) but kept
        so wiring a real event type later is a one-line ``attach`` change.
        """
        try:
            payload = getattr(event, "payload", {}) or {}
            if not isinstance(payload, dict) or not payload:
                return  # malformed / empty event — nothing to remember
            key = payload.get("key", "") or ""
            if not key or "value" not in payload:
                return  # a complete preference requires both a key and a value
            self.record_preference(
                key=_safe_str(key),
                value=payload["value"],
                description=_safe_str(payload.get("description", "")),
            )
        except Exception as exc:  # noqa: BLE001 - never break bus
            self.last_error = error_note(
                exc, "preference memory event failed")
            return

    # ---------------------------------------------------------------- record

    def record_preference(
            self, key: str, value: Any, description: str = "",
            *, context_scope: str = "",
            preference_class: str = "contextual",
            confidence: float = 0.5, provenance: str = "",
            reuse_count: int = 0, corrections: int = 0,
            superseded_by: str = "") -> str:
        """Record a preference; UPSERT by ``key`` (newer supersedes). Returns entry id.

        Deletes any existing store entry whose metadata ``key`` matches, then stores
        the new record — so at most one record per key survives and the latest value
        wins. Keys and descriptions are normalized to strings; JSON-projectable
        values are preserved exactly (including ``False``, ``0``, and ``None``).
        """
        if key is None or not _safe_str(key).strip():
            raise ValueError("preference key must not be empty")
        key = _safe_str(key)
        if len(key) > 500:
            raise ValueError("preference key too long")
        description = _safe_str(description)
        record = PreferenceRecord(
            key=key, value=value, description=description,
            context_scope=context_scope,
            preference_class=preference_class,
            confidence=confidence, provenance=provenance,
            reuse_count=reuse_count, corrections=corrections,
            superseded_by=superseded_by)
        # Atomic upsert: the old delete-first loop erased the
        # current preference when the new value then failed to
        # store (non-serializable, oversized description), and
        # a huge value bloated every whole-file save. The store
        # validates/serializes before any row is dropped.
        _validate_value(value)
        import json as _json
        try:
            _encoded = _json.dumps(value, allow_nan=False)
        except (TypeError, ValueError, RecursionError) as exc:
            raise ValueError(
                "preference value is not JSON-shaped") from exc
        if len(_encoded) > 20000:
            raise ValueError("preference value too large")
        return self._store.upsert_matching(
            record.to_memory_entry(),
            lambda e: isinstance(e.metadata, dict)
            and _decode_key(e.metadata.get("key", "")) == key)

    def _scan_all(self):
        """All rows incl. expired, for supersession shadowing."""
        _total = len(getattr(self._store, "_entries", [])
                     or []) or self._store.count() or 1
        try:
            return self._store.list_recent(
                limit=_total, include_expired=True)
        except TypeError:
            return self._store.list_recent(
                limit=self._store.count() or 1)

    # ----------------------------------------------------------------- query

    def get(self, key: str) -> Optional[PreferenceRecord]:
        """Return the current record for ``key`` or ``None``."""
        if key is None:
            return None
        key = str(key)
        for entry in self._scan_all():
            meta = entry.metadata if isinstance(
                entry.metadata, dict) else {}
            if _decode_key(meta.get("key", "")) == key:
                record = self._entry_to_record(entry)
                # A superseded/expired newest record is
                # history, not current, and shadows older rows.
                if record.superseded_by or (
                        entry.expires_at is not None
                        and time.time() > entry.expires_at):
                    return None
                return record
        return None

    def all(self) -> List[PreferenceRecord]:
        """Return all current preference records.

        Legacy duplicate rows for one key: only the newest is
        current; older duplicates must not read as live values.
        """
        out: List[PreferenceRecord] = []
        seen = set()
        for entry in self._scan_all():
            if entry.expires_at is not None and \
                    time.time() > entry.expires_at:
                # Expired newest shadows older duplicates but
                # is not itself current.
                record = self._entry_to_record(entry)
                seen.add(record.key)
                continue
            record = self._entry_to_record(entry)
            if record.key in seen:
                continue
            # Mark seen BEFORE the superseded check: a
            # superseded newest row otherwise let an older
            # duplicate resurrect as the current value.
            seen.add(record.key)
            if record.superseded_by:
                continue
            out.append(record)
        return out

    def retrieve(self, query: str, top_k: int = 5) -> List[MemoryEntry]:
        """Uniform retrieval surface (for the Retrieval Router): relevance-ranked
        preference entries for ``query``.  Exact key/value
        matches win (content no longer embeds the raw
        key/value); otherwise delegates to the backing store."""
        q = str(query or "").lower()
        if q:
            # Tokenised relevance across key/value/
            # description: content no longer embeds the raw
            # key/value, so a natural multi-token query
            # ("browser chrome", "which browser") must match
            # on content tokens split across fields, not as
            # one exact substring of a single field.  An
            # exact phrase in a field still wins outright.
            _stop = {"which", "what", "who", "when", "where",
                     "why", "how", "the", "a", "an", "is",
                     "are", "my", "mera", "meri", "mere",
                     "kya", "hai", "hain", "ka", "ki", "ke",
                     "ko", "mein", "me", "do", "does", "did",
                     "i", "you", "preference", "preferred"}
            q_tokens = set(_TOKEN_RE.findall(q))
            q_content = q_tokens - _stop
            if q_content:
                q_tokens = q_content
            # Keys whose newest row is superseded are history:
            # older duplicates must not resurface in retrieve.
            _dead_keys = set()
            _seen_keys = set()
            for _e in self._scan_all():
                _m = _e.metadata if isinstance(
                    _e.metadata, dict) else {}
                _k = _decode_key(_m.get("key", ""))
                if _k in _seen_keys:
                    continue
                _seen_keys.add(_k)
                if _m.get("superseded_by") or (
                        _e.expires_at is not None
                        and time.time() > _e.expires_at):
                    _dead_keys.add(_k)
            scored = []
            for entry in self._store.list_recent(
                    limit=self._store.count() or 1):
                m = entry.metadata if isinstance(
                    entry.metadata, dict) else {}
                fields = (
                    _decode_key(m.get("key", "")).lower(),
                    str(m.get("value", "")).lower(),
                    str(m.get("description", "")).lower(),
                    str(m.get("context_scope", "")).lower())
                field_tokens = set()
                for f in fields:
                    field_tokens |= set(_TOKEN_RE.findall(f))
                overlap = len(q_tokens & field_tokens)
                phrase = any(q in f for f in fields if f)
                if _decode_key(m.get("key", "")) in _dead_keys:
                    continue
                if m.get("superseded_by"):
                    continue
                if phrase or overlap:
                    scored.append(
                        ((5 if phrase else 0) + overlap,
                         entry))
            if scored:
                scored.sort(key=lambda s: s[0], reverse=True)
                out = []
                seen_keys = set()
                for _, e in scored:
                    m = e.metadata if isinstance(
                        e.metadata, dict) else {}
                    decoded = _decode_key(m.get("key", ""))
                    if decoded in seen_keys:
                        continue
                    seen_keys.add(decoded)
                    out.append(e)
                return out[:safe_count(top_k, 0)]
        _dead = set()
        _seen = set()
        for _e in self._scan_all():
            _m = _e.metadata if isinstance(
                _e.metadata, dict) else {}
            _k = _decode_key(_m.get("key", ""))
            if _k in _seen:
                continue
            _seen.add(_k)
            if _m.get("superseded_by") or (
                    _e.expires_at is not None
                    and time.time() > _e.expires_at):
                _dead.add(_k)
        return [e for e in self._store.retrieve(query, top_k=top_k)
                if not (isinstance(e.metadata, dict)
                        and (e.metadata.get("superseded_by")
                             or _decode_key(
                                 e.metadata.get("key", ""))
                             in _dead))]

    @staticmethod
    def _entry_to_record(entry: MemoryEntry) -> PreferenceRecord:
        m = entry.metadata if isinstance(entry.metadata, dict) else {}
        return PreferenceRecord(
            key=_decode_key(m.get("key", "")),
            value=m.get("value", ""),
            description=m.get("description", ""),
            timestamp=entry.timestamp,
            context_scope=m.get("context_scope", ""),
            preference_class=m.get("preference_class", "contextual"),
            confidence=m.get("confidence", 0.5),
            reuse_count=m.get("reuse_count", 0),
            last_verified=m.get("last_verified", 0.0),
            corrections=m.get("corrections", 0),
            superseded_by=m.get("superseded_by", ""),
            provenance=m.get("provenance", ""),
        )

    def clear(self) -> None:
        self._store.clear()
