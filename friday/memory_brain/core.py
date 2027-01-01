"""Memory brain (slice 8 upgrade): best-in-world recall, no fry.

Tiered memory (working / episodic / semantic / people / procedural)
across domain namespaces (personal, friends, knowledge, Instagram,
WhatsApp, Gmail, work) with per-domain consent toggles. Gmail /
WhatsApp / Instagram knowledge arrives ONLY via export files or
GUI observation the user enabled: never connectors in core, and
connector-sourced writes are refused outright.

Hybrid retrieval: FTS5 candidates + deterministic local vector
abstraction (hashing embeddings, swappable for a real local model)
+ people-graph expansion + recency/importance/confidence scoring.
Every hit explains its score and cites provenance. Context packing
is relevant-only under token and latency budgets: irrelevant memory
is excluded with a stated reason, never stuffed in.

Freshness: TTLs per item, stale flags, a revalidation queue,
contradiction supersession (newer trusted fact wins, loser kept as
superseded history), consolidation/dedupe, and forget that
propagates through every tier with tombstones. Working memory is a
bounded ring so recall stays fast and the PC never fries.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import math
import re
import sqlite3
import os
import threading
import time
import unicodedata
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence

logger = logging.getLogger(__name__)

# Lazy heavy lanes (deep-gaps2-d): escalation.core (and its
# exc_note/verdict chain) plus secrets_text cost ~70ms of
# cold import, paid by every consumer of this module --
# including engine's DOMAINS-only import.  First use pays
# it once and caches; warmup's secret_scan already imports
# secrets_text at panel boot, so recall never sees it cold
# in production.  Semantics are the imported functions'.
_redact_impl = None
_contains_secret_impl = None


def redact(text, *, keep_code_word_values=False):
    global _redact_impl
    if _redact_impl is None:
        from friday.escalation.core import redact as _impl
        _redact_impl = _impl
    return _redact_impl(
        text, keep_code_word_values=keep_code_word_values)


def contains_secret(text):
    global _contains_secret_impl
    if _contains_secret_impl is None:
        from friday.secrets_text import contains_secret as _impl
        _contains_secret_impl = _impl
    return _contains_secret_impl(text)

TIERS = ("working", "episodic", "semantic", "people", "procedural",
         "prospective")  # six tiers; core blocks are a curated view
DOMAINS = ("personal", "friends", "knowledge", "instagram",
           "whatsapp", "gmail", "work")
# Consent defaults: messaging/mail domains are opt-in, export/GUI only.
DEFAULT_CONSENT = {"personal": True, "friends": True,
                   "knowledge": True, "work": True,
                   "instagram": False, "whatsapp": False,
                   "gmail": False}
GUI_EXPORT_DOMAINS = {"instagram", "whatsapp", "gmail"}
ALLOWED_GUI_SOURCES = ("export", "gui_observation", "manual",
                       "user", "import")
SOURCE_TRUST = {"user": 1.0, "curated": 1.0, "manual": 0.95,
                "export": 0.9, "import": 0.85,
                "gui_observation": 0.8, "big_ai": 0.7,
                "inferred": 0.5}
DEFAULT_TTL = {"working": 1800.0, "episodic": None,
               "semantic": 180 * 86400.0, "people": 90 * 86400.0,
               "procedural": None, "prospective": None}
# TTL classes: volatile hours-days, medium weeks, stable no TTL.
TTL_CLASSES = {"volatile": 86400.0, "medium": 28 * 86400.0,
               "stable": None}
# Romanised Hinglish aliases so code-switched recall still lands.
HINGLISH_ALIASES = {"chai": "tea", "dost": "friend", "ghar": "home",
                    "padhna": "study", "padhai": "study",
                    "khaana": "food", "paani": "water",
                    "mummy": "mother", "papa": "father",
                    "bhai": "brother", "behen": "sister",
                    "kaam": "work", "paisa": "money",
                    "bimaar": "sick", "dawai": "medicine",
                    # Devanagari aliases (Marathi/Hindi script).
                    "आई": "mother", "माँ": "mother", "मम्मी": "mother",
                    "बाबा": "father", "पापा": "father",
                    "वडील": "father", "चहा": "tea", "चाय": "tea",
                    "घर": "home", "मित्र": "friend", "दोस्त": "friend",
                    "महाविद्यालय": "college", "विद्यापीठ": "university",
                    "पाणी": "water", "जेवण": "food", "काम": "work",
                    "पैसे": "money", "भाऊ": "brother",
                    "बहीण": "sister", "अभ्यास": "study"}
# Static facts do not expire; dynamic facts do (static/dynamic expiry).
STATIC_PREDICATES = {"name", "born", "birthplace", "mother",
                     "father", "native_language"}
VECTOR_DIM = 96
# Reranking is a head refinement, not a full re-sort: only the
# top RRF items are sent to the (optional, possibly slow) reranker,
# the tail keeps RRF order untouched. Bounds latency/no-fry.
RERANK_HEAD_CAP = 50
# Real embedders are a few hundred to a few thousand dims; anything
# beyond this bound is a broken/poison output, not a vector.
MAX_EMBEDDING_DIM = 16384
_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
_ZERO_WIDTH_RE = re.compile(
    "[\u200b-\u200f\u202a-\u202e\u2060\ufeff\u00ad]")


MAX_TEXT_CHARS = 50000
MODALITIES = ("fact", "plan", "hypothetical")


def _clean_text(value, *, max_chars: int = MAX_TEXT_CHARS) -> str:
    """Stored/queried text as a bounded, encodable string.

    Non-strings become "" (callers that must reject check the
    type first); lone surrogates, which SQLite/UTF-8 cannot
    store and which used to crash remember() mid-write, are
    replaced; length is capped so one paste cannot blow up
    tokenisation, hashing, or the DB."""
    if not isinstance(value, str):
        return ""
    return value.encode("utf-8", "replace").decode(
        "utf-8")[:max_chars]


def _finite(value) -> bool:
    """math.isfinite that survives huge ints (10**400 raises
    OverflowError there) and non-numbers."""
    try:
        return math.isfinite(value)
    except (OverflowError, TypeError, ValueError):
        return False


def _require_str(value, name: str, max_chars: int) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string")
    if len(value) > max_chars:
        raise ValueError(f"{name} too long ({max_chars} char limit)")
    return _clean_text(value, max_chars=max_chars)


def _finite_input(value, fallback: float) -> float:
    """Importance/confidence input: bool/str/NaN/inf -> fallback,
    otherwise clamped to [0, 1] BEFORE any trust arithmetic, so
    confidence=100 cannot out-trust a user fact."""
    if isinstance(value, bool) or \
            not isinstance(value, (int, float)) or \
            not _finite(value):
        return fallback
    return max(0.0, min(1.0, float(value)))


def _optional_time(value, name: str) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool) or \
            not isinstance(value, (int, float)) or \
            not _finite(value):
        raise ValueError(f"{name} must be a finite timestamp")
    return float(value)


def _clamp_limit(value, default: int, maximum: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        raise ValueError("limit must be an integer")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("limit must be an integer") from None
    if not _finite(number):
        raise ValueError("limit must be finite")
    return max(0, min(int(number), maximum))


def _strict_bool(value) -> Optional[bool]:
    """Consent values: only a real bool (or 0/1 int) counts.
    The string "false" is truthy in Python and used to switch
    a consent domain ON."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    return None


def _row_text(value) -> str:
    return value if isinstance(value, str) else ""


def _row_time(value) -> Optional[float]:
    if isinstance(value, bool) or \
            not isinstance(value, (int, float)) or \
            not _finite(value):
        return None
    return float(value)


def _like_pattern(needle: str) -> str:
    esc = needle.replace("\\", "\\\\").replace(
        "%", "\\%").replace("_", "\\_")
    return f"%{esc}%"


def tokenize(text: str) -> List[str]:
    """Unicode tokens: Devanagari/Hinglish/English all first-class."""
    normalized = unicodedata.normalize(
        "NFKC", _clean_text(text)).lower()
    normalized = _ZERO_WIDTH_RE.sub("", normalized)
    return _TOKEN_RE.findall(normalized)


def _norm_identity_text(text) -> str:
    """Duplicate/forget identity for a fact: NFKC, zero-width
    stripped, whitespace collapsed, casefolded, trailing
    punctuation dropped. "Favourite colour blue hai" and
    "favourite  colour blue hai." are one fact, not two
    active copies recall returns side by side."""
    normalized = unicodedata.normalize(
        "NFKC", _clean_text(text if isinstance(text, str)
                             else ""))
    normalized = _ZERO_WIDTH_RE.sub("", normalized)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return normalized.casefold().strip(" .,;:!?").strip()


def _item_digest(domain, person_id, subject, predicate,
                 text) -> str:
    """Person-scoped identity: the same words about two
    people are two facts, and forgetting one person's copy
    must not tombstone the other's."""
    return hashlib.sha256(
        f"{domain}|{person_id or ''}|"
        f"{_norm_identity_text(subject)}|"
        f"{_norm_identity_text(predicate)}|"
        f"{_norm_identity_text(text)}".encode()).hexdigest()


def _core_block_key(name, text) -> str:
    """Tombstone key for a core block a forget swept away
    (residuals-b): importing an old snapshot must not
    resurrect it; an approved apply_core_block clears it."""
    return "core:" + hashlib.sha256(
        f"{_norm_identity_text(name)}|"
        f"{_norm_identity_text(text)}".encode()).hexdigest()


def _legacy_item_digest(domain, subject, predicate,
                        text) -> str:
    """Pre-normalisation digest, recognised only so legacy
    rows/tombstones still match after the upgrade."""
    return hashlib.sha256(
        f"{domain}|{(subject or '').lower()}|"
        f"{(predicate or '').lower()}|"
        f"{(text or '').lower()}".encode()).hexdigest()


def _embed_tokens(tokens, cache=None) -> List[float]:
    """Hashing embedding of already-tokenised text.

    ``cache`` is an optional per-call feature -> (index, sign)
    memo: recall rescores hundreds of candidates whose word/
    trigram features repeat heavily, and re-hashing each one
    was the dominant recall cost at 3000 items (suite7
    huge-memory latency).  The memo is caller-owned and
    bounded, never a module-global store of user features,
    and the vector is bit-identical to the uncached path
    (feature contributions are exact +-1 sums)."""
    vec = [0.0] * VECTOR_DIM
    # Bounded work: a 10MB paste must not mint millions of
    # trigram hashes on the recall hot path.
    for token in list(tokens)[:4096]:
        for index, delta in _token_contrib(token, cache):
            vec[index] += delta
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [round(v / norm, 5) for v in vec]


def _token_contrib(token, cache=None):
    """Per-token sparse contribution (the token plus its
    trigrams) as ((index, delta), ...), memoised whole when
    a cache is given.  Shared by the dense and sparse
    embedders: the sparse path used to populate the memo by
    building a whole dense 96-float vector (norm + 96
    rounds) for a single token (deep-gaps2-d)."""
    hit = cache.get(token) if cache is not None else None
    if hit is not None:
        return hit
    contrib: Dict[int, float] = {}
    padded = f"#{token[:64]}#"
    features = [token] + [
        padded[i:i + 3]
        for i in range(len(padded) - 2)]
    for feature in features:
        digest = hashlib.sha256(feature.encode()).digest()
        index = int.from_bytes(
            digest[:2], "little") % VECTOR_DIM
        contrib[index] = contrib.get(index, 0.0) + (
            1.0 if digest[2] % 2 == 0 else -1.0)
    hit = tuple(contrib.items())
    if cache is not None and len(cache) < 20000:
        cache[token] = hit
    return hit


def _sparse_embed_tokens(tokens, cache=None):
    """Sparse twin of _embed_tokens: {index: rounded value}.

    Recall's no-overlap rescore builds a dense 96-float vector
    plus a full cosine for each of ~300 candidates, although
    a short item touches only a handful of indices.  The
    sparse form carries exactly the nonzero components of
    the same rounded, normalised vector (accumulation and
    norm summed in the same order), so _sparse_cosine below
    is bit-identical to cosine(_embed_tokens(a),
    _embed_tokens(b)) at a fraction of the work (suite16
    huge-memory latency under load)."""
    acc: Dict[int, float] = {}
    for token in list(tokens)[:4096]:
        for index, delta in _token_contrib(token, cache):
            acc[index] = acc.get(index, 0.0) + delta
    norm = math.sqrt(sum(acc[i] * acc[i]
                         for i in sorted(acc))) or 1.0
    # Round each component once (the dict comprehension
    # rounded twice per index).
    out = {}
    for i in sorted(acc):
        value = round(acc[i] / norm, 5)
        if value != 0.0:
            out[i] = value
    return out


def _sparse_norm(vec: Dict[int, float]) -> float:
    """sqrt(sum of squares) in ascending index order: the
    exact norm _sparse_cosine used to recompute (with two
    sorts) for every candidate on every recall."""
    return math.sqrt(sum(vec[i] * vec[i] for i in sorted(vec)))


def _sparse_cosine(a: Dict[int, float],
                   b: Dict[int, float],
                   a_norm: Optional[float] = None,
                   b_norm: Optional[float] = None) -> float:
    """cosine() of two _sparse_embed_tokens vectors.

    Both are already rounded/normalised, so cosine()'s
    type/extreme-magnitude guards cannot trigger; sums run
    in ascending index order exactly as the dense path.
    Precomputed norms (from _sparse_norm) are the identical
    floats, so passing them changes no result."""
    if not a or not b:
        return 0.0
    denom = (a_norm if a_norm is not None
             else _sparse_norm(a)) * \
        (b_norm if b_norm is not None else _sparse_norm(b))
    if denom == 0.0 or not _finite(denom):
        return 0.0
    # Iterate the smaller side in ascending order: the
    # common terms are still added in ascending index
    # order, bit-identical to summing the sorted
    # intersection, without building that intersection.
    if len(a) <= len(b):
        total = sum(a[i] * b[i] for i in sorted(a) if i in b) \
            / denom
    else:
        total = sum(a[i] * b[i] for i in sorted(b) if i in a) \
            / denom
    return total if _finite(total) else 0.0


def embed(text: str) -> List[float]:
    """Deterministic local vector abstraction (hashing embedding).

    Word + character-trigram features so Hinglish spelling variants
    and Devanagari still land near each other. A real local
    embedding model can replace this behind the same interface;
    stored vectors carry the embedder version.
    """
    return _embed_tokens(tokenize(text))


def _finite01(value, fallback: float = 0.0) -> float:
    """Clamp to [0, 1]; corrupt/non-finite stored values -> fallback.

    Legacy DB rows can carry NaN importance/confidence/semantic
    scores; ``max(0.0, min(1.0, nan))`` is 1.0 and a NaN final
    score sorts unpredictably and can win recall.
    """
    if isinstance(value, bool):
        return fallback
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return fallback
    return max(0.0, min(1.0, number)) \
        if _finite(number) else fallback


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    """Cosine of two equal-length numeric vectors, else 0.0.

    Strings/bools are not vectors (cosine("12", [1, 2]) used
    to return 5.0), mismatched dimensions are not silently
    truncated to a partial similarity, and components are
    scaled before squaring so huge-but-finite values do not
    overflow to inf and read as unrelated."""
    if not isinstance(a, (list, tuple)) or \
            not isinstance(b, (list, tuple)) or \
            not a or len(a) != len(b) or \
            len(a) > MAX_EMBEDDING_DIM:
        return 0.0
    # Type-set check first (C loops): bool/str components
    # are not vectors, exactly as the per-element check
    # refused them, without a Python call per component on
    # the recall hot path (500 rows x 128 dims per query).
    _types_a = set(map(type, a))
    _types_b = set(map(type, b))
    if not _types_a <= {int, float} or \
            not _types_b <= {int, float}:
        return 0.0
    try:
        left = a if _types_a == {float} \
            else list(map(float, a))
        right = b if _types_b == {float} \
            else list(map(float, b))
    except OverflowError:
        return 0.0  # huge int component: not finite
    if not all(map(math.isfinite, left)) or \
            not all(map(math.isfinite, right)):
        return 0.0
    scale_a = max(map(abs, left))
    scale_b = max(map(abs, right))
    if scale_a == 0.0 or scale_b == 0.0:
        return 0.0
    if not (1e-100 <= scale_a <= 1e100
            and 1e-100 <= scale_b <= 1e100):
        # Extreme magnitudes scale first so squaring can
        # neither overflow nor underflow to a fake zero;
        # ordinary vectors (embeddings) skip the copies.
        left = [v / scale_a for v in left]
        right = [v / scale_b for v in right]
    from operator import mul as _mul
    denom = math.sqrt(sum(map(_mul, left, left))) * \
        math.sqrt(sum(map(_mul, right, right)))
    if denom == 0.0 or not _finite(denom):
        return 0.0
    total = sum(map(_mul, left, right)) / denom
    return total if _finite(total) else 0.0


def _vec_norm(vec):
    """(float vector, sqrt(sum of squares)) when cosine()'s
    guards pass on the unscaled path, else None.

    Recall cosines ~600 stored vectors against one query:
    re-running cosine()'s type/finiteness/scale guards and
    both norm sums per candidate dominated match recall.
    The norm is computed with the identical operations
    cosine() uses, so dot/(query_norm*vec_norm) is
    bit-identical to cosine(query, vec) whenever both
    sides take this path; anything corrupt/extreme returns
    None and the caller falls back to cosine() itself."""
    if not isinstance(vec, (list, tuple)) or not vec or \
            len(vec) > MAX_EMBEDDING_DIM:
        return None
    types = set(map(type, vec))
    if not types <= {int, float}:
        return None
    try:
        left = vec if types == {float} else list(map(float, vec))
    except OverflowError:
        return None
    if not all(map(math.isfinite, left)):
        return None
    scale = max(map(abs, left))
    if scale == 0.0 or not (1e-100 <= scale <= 1e100):
        return None
    from operator import mul as _mul
    denom = math.sqrt(sum(map(_mul, left, left)))
    if denom == 0.0 or not _finite(denom):
        return None
    return (list(left), denom)


_COPULA = {"hai", "है", "हैं", "is", "are", "was", "आहे", "h"}
# Function words carry no relevance on their own: a query
# sharing only "hai/is/mera/kya" with a stored item is an
# unrelated recall and must return empty, not that item.
_STOPWORDS = _COPULA | {
    "the", "a", "an", "of", "to", "in", "on", "for", "and",
    "or", "what", "who", "when", "where", "how", "why",
    "which", "do", "does", "did", "can", "could", "please",
    "tell", "show", "my", "mera",
    "meri", "mere", "mujhe", "kya", "ka", "ki", "ke", "ko",
    "me", "mein", "se", "aur", "bhi", "yeh", "woh", "this",
    "that", "it", "i", "you", "he", "she", "we", "they",
    # Hinglish/Marathi question + request words: "cricket
    # score kya hai", "weather kaisa hai", "kab/kahan/kitna
    # batao" share only these with unrelated stored facts.
    "kab", "kahan", "kidhar", "kyun", "kyon", "kaun",
    "kaisa", "kaisi", "kaise", "kitna", "kitni", "kitne",
    "batao", "bata", "bolo", "dikhao",
    "माझं", "माझा", "माझी", "मला", "काय", "आणि",
    "कधी", "कुठे", "कसा", "कशी", "किती", "का"}
_NEGATION = {"nahi", "nahin", "नहीं", "नाही"}


def _parse_correction(text: str):
    """Explicit free-text correction -> (prefix, old, new).

    "favourite colour blue nahi, green hai",
    "favourite colour not blue but green",
    "my city is not Pune, it is Mumbai",
    Devanagari equivalents.  Only an explicit negation shape
    counts: a plain restatement ("mera dost Aman hai" after
    "mera dost Rahul hai") may be a second true fact and must
    never supersede on its own."""
    # Whitespace tokens, not tokenize(): the unicode token
    # regex fragments Devanagari combining marks, which would
    # hide the negation word from the shape match.
    tokens = re.findall(r"[^\s,.;:!?]+", _clean_text(text).lower())
    while tokens and tokens[-1] in _COPULA:
        tokens.pop()
    if len(tokens) < 4:
        return None
    # <prefix> <old> nahi [ab] <new>
    for i, tok in enumerate(tokens):
        if tok in _NEGATION and i >= 2:
            rest = tokens[i + 1:]
            if rest and rest[0] in ("ab", "now", "आता"):
                rest = rest[1:]
            if len(rest) == 1:
                prefix, old, new = tokens[:i - 1], tokens[i - 1], rest[0]
                if prefix and old != new and \
                        not (set(prefix) & _NEGATION):
                    return prefix, old, new
            return None
    # <prefix> not <old> but <new> / <prefix> is not <old> it is <new>
    if "not" in tokens:
        i = tokens.index("not")
        prefix = tokens[:i]
        if prefix and prefix[-1] in _COPULA:
            prefix = prefix[:-1]
        rest = tokens[i + 1:]
        if len(rest) >= 3 and rest[1] == "but" and len(rest) == 3:
            old, new = rest[0], rest[2]
        elif len(rest) >= 4 and rest[1:3] == ["it", "is"] \
                and len(rest) == 4:
            old, new = rest[0], rest[3]
        else:
            return None
        if prefix and old != new:
            return prefix, old, new
    return None


_FAVOURITE_WORDS = ("favourite", "favorite", "pasandeeda",
                    "pasandida", "pasandeda")
_FAVOURITE_DROP = {"my", "mera", "meri", "mere", "मेरा", "मेरी",
                   # Marathi self-possessives + third-person
                   # self ("User favourite...", as consolidation
                   # and imports phrase it) are the same owner
                   # as "my favourite..."; without these the
                   # stored fact owner-mismatched its own recall
                   # query and never superseded.  Mirrors
                   # ProfileMemory's drop set.
                   "maza", "mazi", "maze", "majha", "majhi",
                   "majhe", "माझा", "माझी", "माझे",
                   "user", "users", "user's", "user’s",
                   "i", "me", "main", "self",
                   "ka", "ki", "ke", "the", "a", "an", "s",
                   # Intensifiers are not owners: "mera sabse
                   # pasandeeda rang" is still my favourite.
                   "sabse", "sab", "most", "very", "bahut",
                   "bohut", "zyada", "jyada"}


def _favourite_key(text: str):
    """(owner, attribute, value) for a singular preference
    statement, else None.  Mirrors ProfileMemory's rule so
    both stores agree: "favourite colour neela" restated as
    "favourite colour hara" replaces the old value, while
    "sister ka favourite khana" is a different owner's fact.
    Questions/negations are not statements."""
    tokens = re.findall(r"[^\s,.;:!?]+", _clean_text(text).lower())
    while tokens and tokens[-1] in _COPULA:
        tokens.pop()
    for i, tok in enumerate(tokens):
        if tok not in _FAVOURITE_WORDS:
            continue
        if i + 2 >= len(tokens):
            return None
        attribute = tokens[i + 1]
        value = tokens[i + 2:]
        while value and value[0] in _COPULA | {":", "="}:
            value = value[1:]
        while value and value[-1] in _COPULA:
            value = value[:-1]
        owner = tuple(t for t in tokens[:i]
                      if t not in _FAVOURITE_DROP)
        attribute = _FAVOURITE_SYNONYMS.get(attribute,
                                            attribute)
        if not value or attribute in _COPULA or \
                attribute in ("kya", "what", "kaun", "which") or \
                set(tokens) & {"kya", "what", "nahi", "nahin",
                               "not", "नहीं"}:
            return None
        return owner, attribute, tuple(value)
    return None


_RELATION_WORDS = {
    "dost": "friend", "mitra": "friend", "maitrin": "friend",
    "friend": "friend", "दोस्त": "friend", "मित्र": "friend",
    "मैत्रीण": "friend",
    "bhai": "brother", "bhau": "brother", "brother": "brother",
    "भाई": "brother", "भाऊ": "brother",
    "behen": "sister", "bahin": "sister", "sister": "sister",
    "बहन": "sister", "बहीण": "sister",
    "papa": "father", "baba": "father", "father": "father",
    "पापा": "father", "बाबा": "father", "वडील": "father",
    "maa": "mother", "aai": "mother", "mummy": "mother",
    "mother": "mother", "माँ": "mother", "आई": "mother",
    "मम्मी": "mother",
    "beta": "son", "mulga": "son", "son": "son",
    "beti": "daughter", "mulgi": "daughter",
    "daughter": "daughter",
    "pati": "husband", "navra": "husband",
    "husband": "husband",
    "patni": "wife", "bayko": "wife", "wife": "wife",
}


def _relation_identity_key(text: str):
    """(person, canonical relation) for a relation-identity
    fact, else None.  Mirrors ProfileMemory's rule so both
    stores agree: one person carries one current relation
    to the owner, and the newest statement supersedes.
    Chains, negations and questions never supersede."""
    low = " ".join(
        unicodedata.normalize(
            "NFKC", _clean_text(text)).lower().split()
    ).strip(" .?")
    if not low or re.search(
            r"\b(?:nahi|nahin|not|kya|kaun|kon|who)\b|"
            r"नाही|नहीं|कौन|कोण", low):
        return None
    match = re.match(
        r"^(.+?)\s+(?:mera|meri|mere|majha|majhi|majhe|"
        r"maza|mazi|maze|my|मेरा|मेरी|मेरे|माझा|माझी|माझे)\s+"
        r"(\S+)\s+(?:hai|hain|ahe|ahet|is|है|हैं|आहे|आहेत)$",
        low) or re.match(r"^(.+?)\s+is\s+my\s+(\S+)$", low)
    if not match:
        return None
    person = " ".join(match.group(1).split())
    relation = _RELATION_WORDS.get(match.group(2))
    if not relation or not person or len(person.split()) > 3:
        return None
    if person in ("mera", "meri", "mere", "my", "main", "i",
                  "maza", "mazi", "majha", "majhi",
                  "मेरा", "मेरी", "माझा", "माझी"):
        return None
    return person, relation


# Attribute synonym groups: every member is the same
# attribute ("color" stored, "colour"/"rang" asked).
# Equivalence classes, not one-way aliases -- a one-way
# colour->rang map never matched a stored "color".
_FAVOURITE_SYNONYM_GROUPS = (
    {"khana", "khaana", "food"},
    {"rang", "colour", "color"},
    {"gaana", "gana", "song"},
    {"film", "movie"},
    {"kitaab", "kitab", "book"},
    {"khel", "game", "sport"},
    {"sheher", "shahar", "city"})
_FAVOURITE_SYNONYMS = {
    w: sorted(g)[0]
    for g in _FAVOURITE_SYNONYM_GROUPS for w in g}


def _favourite_attribute_group(attr: str) -> set:
    for group in _FAVOURITE_SYNONYM_GROUPS:
        if attr in group:
            return set(group)
    return {attr} if attr else set()


def _favourite_query_attribute(query: str) -> str:
    """Attribute named by a favourite query ("mera favourite
    khana" -> "khana"), or "" when none is named."""
    tokens = tokenize(query)
    for i, tok in enumerate(tokens):
        if tok in _FAVOURITE_WORDS and i + 1 < len(tokens):
            attr = tokens[i + 1]
            if attr not in _STOPWORDS and attr not in (
                    "kya", "what", "kaun", "which"):
                return attr
            return ""
    return ""


def _est_tokens(text: str) -> int:
    """Conservative token estimate: ~4 ASCII chars/token, but
    non-ASCII scripts (Devanagari/CJK) tokenise near one token
    per character, so len//4 would blow the stated budget."""
    if not isinstance(text, str) or not text:
        return 1
    ascii_chars = sum(1 for ch in text if ord(ch) < 128)
    return max(1, ascii_chars // 4 + (len(text) - ascii_chars))


@dataclass
class MemoryItem:
    id: str
    tier: str
    domain: str
    subject: str
    predicate: str
    text: str
    ts: float
    importance: float = 0.5
    confidence: float = 0.9
    source: str = "user"
    provenance: str = ""
    person_id: str = ""
    thread: str = ""
    status: str = "active"
    expires_at: Optional[float] = None
    score: float = 0.0
    explain: dict = field(default_factory=dict)
    modality: str = "fact"

    def to_dict(self) -> dict:
        return {k: v for k, v in vars(self).items()}


class MemoryBrain:
    def __init__(self, profile_dir: Path, *,
                 consent: Optional[Dict[str, bool]] = None,
                 working_capacity: int = 200,
                 clock=time.time, embedder=None,
                 reranker=None) -> None:
        # Embedding adapter: EmbeddingGemma2/Qwen3-Embedding local
        # or Cloudflare overflow; hashing is labelled fallback only.
        self.embedder = embedder
        self.reranker = reranker
        self.last_error: str = ""
        self.last_recall_error: str = ""
        self.dir = Path(profile_dir)
        from friday.atomic_io import ensure_state_dir
        self.state_dir_recovered = ensure_state_dir(self.dir)
        self.consent = dict(DEFAULT_CONSENT)
        if isinstance(consent, dict):
            for key, value in consent.items():
                parsed = _strict_bool(value)
                if key in DOMAINS and parsed is not None:
                    self.consent[key] = parsed
        self._clock = clock if callable(clock) else time.time
        self._working: "OrderedDict[str, MemoryItem]" = OrderedDict()
        self.working_capacity = _clamp_limit(
            working_capacity, 200, 10000)
        self._lock = threading.RLock()
        # Recall row caches (deep-gaps2-d): token sets and
        # parsed vectors per item id, validated against the
        # exact row text/vector string, so a changed row
        # always recomputes.  Bounded, cleared when full;
        # recall re-tokenised and re-parsed JSON vectors for
        # ~600 candidates on every query.
        self._recall_cache_lock = threading.Lock()
        self._token_cache: dict = {}
        self._vector_cache: dict = {}
        self._sparse_cache: dict = {}
        self._feature_cache: dict = {}
        # Secret-screen verdict per item id, validated by the
        # exact screened field tuple (residuals-b): recall
        # re-screened every passing row on every query, and
        # the scan cache in secrets_text still paid a sha256
        # of the screened string plus a lock per row, and a
        # full regex-suite scan whenever varied queries
        # brought in rows its bounded cache had evicted.
        # Bounded, cleared when full, RAM only like the
        # token cache beside it; a changed field always
        # re-screens.
        self._secret_cache: dict = {}
        # Store-version-keyed recall caches (residuals-b):
        # FTS channel ids, candidate rows and PPR ranks are
        # pure functions of the store, so they are cached
        # against (total_changes, data_version) -- any write
        # on this connection bumps the first, any committed
        # write from another connection bumps the second,
        # and a stale entry can therefore never be served.
        # Bounded, cleared when full.
        self._channel_cache: dict = {}
        self._row_cache: dict = {}
        self._ppr_cache: dict = {}
        from friday.sqlite_guard import quarantine_if_corrupt
        self.quarantined = quarantine_if_corrupt(
            self.dir / "memory_brain.db")
        from friday.sqlite_guard import open_resilient
        def _init(conn):
            conn.execute("PRAGMA secure_delete=ON")
            conn.execute("PRAGMA busy_timeout=5000")
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                # WAL + NORMAL: commits survive an app crash;
                # only OS crash/power loss may drop the last
                # transaction (never corruption).  FULL fsynced
                # every write (~10ms) on the command path.
                conn.execute("PRAGMA synchronous=NORMAL")
            except Exception:  # noqa: BLE001 - :memory:/ro fs
                pass
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS brain_items (
                    id TEXT PRIMARY KEY, tier TEXT, domain TEXT,
                    subject TEXT, predicate TEXT, text TEXT, ts REAL,
                    importance REAL, confidence REAL, source TEXT,
                    provenance TEXT, person_id TEXT, thread TEXT,
                    status TEXT, expires_at REAL, hash TEXT,
                    vector TEXT, embedder TEXT);
                CREATE VIRTUAL TABLE IF NOT EXISTS brain_fts
                    USING fts5(item_id, text, tokenize='unicode61');
                CREATE TABLE IF NOT EXISTS brain_edges (
                    a TEXT, b TEXT, relation TEXT, weight REAL,
                    PRIMARY KEY(a,b,relation));
                CREATE TABLE IF NOT EXISTS revalidation (
                    item_id TEXT PRIMARY KEY, due_at REAL, reason TEXT,
                    status TEXT DEFAULT 'pending');
                CREATE TABLE IF NOT EXISTS brain_tombstones (
                    key TEXT PRIMARY KEY, ts REAL, reason TEXT);
                CREATE TABLE IF NOT EXISTS core_blocks (
                    name TEXT PRIMARY KEY, text TEXT, updated_at REAL,
                    version INTEGER DEFAULT 1);
                CREATE TABLE IF NOT EXISTS sleep_state (
                    id INTEGER PRIMARY KEY CHECK(id=1), last_run REAL,
                    stage TEXT, report TEXT);
                CREATE TABLE IF NOT EXISTS graph_entities(
                    id TEXT PRIMARY KEY, name TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'entity',
                    aliases TEXT NOT NULL DEFAULT '[]',
                    created_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS graph_episodes(
                    id TEXT PRIMARY KEY, source TEXT NOT NULL,
                    summary TEXT NOT NULL DEFAULT '',
                    occurred_at REAL, ingested_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS graph_edges(
                    id TEXT PRIMARY KEY, source_entity TEXT NOT NULL,
                    relation TEXT NOT NULL,
                    target_entity TEXT NOT NULL DEFAULT '',
                    fact TEXT NOT NULL, item_id TEXT, episode_id TEXT,
                    valid_from REAL, valid_to REAL,
                    learned_at REAL NOT NULL, invalidated_at REAL,
                    modality TEXT NOT NULL DEFAULT 'fact');
                CREATE TABLE IF NOT EXISTS core_block_proposals(
                    id TEXT PRIMARY KEY, block TEXT NOT NULL,
                    before_text TEXT NOT NULL, after_text TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at REAL NOT NULL, decided_at REAL);
                CREATE TABLE IF NOT EXISTS consolidation_diffs(
                    id TEXT PRIMARY KEY, diff_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at REAL NOT NULL, decided_at REAL);
            """)
            # Additive migration for EVERY table, before any
            # index touches a column: a legacy/partial schema
            # (missing subject/hash/vector/...) used to raise
            # DatabaseError in init, and open_resilient then
            # quarantined a healthy DB as "corrupt" and started
            # empty. Missing columns are added, rows kept.
            def _ensure(table, columns):
                have = {r[1] for r in conn.execute(
                    f"PRAGMA table_info({table})")}
                for col, decl in columns.items():
                    if col not in have:
                        conn.execute(
                            f"ALTER TABLE {table} "
                            f"ADD COLUMN {col} {decl}")
            _ensure("brain_items", {
                "tier": "TEXT", "domain": "TEXT",
                "subject": "TEXT", "predicate": "TEXT",
                "text": "TEXT", "ts": "REAL",
                "importance": "REAL", "confidence": "REAL",
                "source": "TEXT", "provenance": "TEXT",
                "person_id": "TEXT", "thread": "TEXT",
                "status": "TEXT DEFAULT 'active'",
                "expires_at": "REAL", "hash": "TEXT",
                "vector": "TEXT", "embedder": "TEXT",
                # Bi-temporal: valid interval vs
                # learned/invalidated time.
                "valid_from": "REAL", "valid_to": "REAL",
                "learned_at": "REAL", "invalidated_at": "REAL",
                "superseded_by": "TEXT", "ttl_class": "TEXT",
                "trigger_at": "REAL",
                "modality": "TEXT DEFAULT 'fact'"})
            _ensure("brain_edges", {
                "a": "TEXT", "b": "TEXT", "relation": "TEXT",
                "weight": "REAL"})
            _ensure("revalidation", {
                "item_id": "TEXT", "due_at": "REAL",
                "reason": "TEXT",
                "status": "TEXT DEFAULT 'pending'"})
            _ensure("brain_tombstones", {
                "key": "TEXT", "ts": "REAL", "reason": "TEXT"})
            _ensure("core_blocks", {
                "name": "TEXT", "text": "TEXT",
                "updated_at": "REAL",
                "version": "INTEGER DEFAULT 1"})
            _ensure("sleep_state", {
                "last_run": "REAL", "stage": "TEXT",
                "report": "TEXT"})
            _ensure("graph_entities", {
                "name": "TEXT NOT NULL DEFAULT ''",
                "kind": "TEXT NOT NULL DEFAULT 'entity'",
                "aliases": "TEXT NOT NULL DEFAULT '[]'",
                "created_at": "REAL NOT NULL DEFAULT 0"})
            _ensure("graph_episodes", {
                "source": "TEXT NOT NULL DEFAULT ''",
                "summary": "TEXT NOT NULL DEFAULT ''",
                "occurred_at": "REAL",
                "ingested_at": "REAL NOT NULL DEFAULT 0"})
            _ensure("graph_edges", {
                "source_entity": "TEXT NOT NULL DEFAULT ''",
                "relation": "TEXT NOT NULL DEFAULT ''",
                "target_entity": "TEXT NOT NULL DEFAULT ''",
                "fact": "TEXT NOT NULL DEFAULT ''",
                "item_id": "TEXT", "episode_id": "TEXT",
                "valid_from": "REAL", "valid_to": "REAL",
                "learned_at": "REAL NOT NULL DEFAULT 0",
                "invalidated_at": "REAL",
                "modality": "TEXT NOT NULL DEFAULT 'fact'"})
            _ensure("core_block_proposals", {
                "block": "TEXT NOT NULL DEFAULT ''",
                "before_text": "TEXT NOT NULL DEFAULT ''",
                "after_text": "TEXT NOT NULL DEFAULT ''",
                "status": "TEXT NOT NULL DEFAULT 'pending'",
                "created_at": "REAL NOT NULL DEFAULT 0",
                "decided_at": "REAL"})
            _ensure("consolidation_diffs", {
                "diff_json": "TEXT NOT NULL DEFAULT '{}'",
                "status": "TEXT NOT NULL DEFAULT 'pending'",
                "created_at": "REAL NOT NULL DEFAULT 0",
                "decided_at": "REAL"})
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_brain_subject "
                "ON brain_items(lower(subject), "
                "lower(predicate))")
            # Recall candidate union orders by importance/ts
            # within status+domain; without this index every
            # recall scanned+sorted the whole store (3ms at
            # 3000 rows, suite7 huge-memory latency).  The
            # CAST expressions match the query verbatim so
            # corrupt non-numeric importance/ts still order
            # exactly as before.
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_brain_recall "
                "ON brain_items(status, domain, "
                "CAST(importance AS REAL) DESC, "
                "CAST(ts AS REAL) DESC)")
            # PPR seed expansion ORs lower(subject) with
            # person_id; the person side needs its own index
            # for the multi-index OR instead of a full scan.
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_brain_person "
                "ON brain_items(person_id)")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS graph_edges_src "
                "ON graph_edges(source_entity, relation)")
            # Dedup lookup is by hash (+person/status) on
            # every remember(); without this it scanned the
            # whole store as it grew.
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_brain_hash "
                "ON brain_items(hash, person_id, status)")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS graph_edges_item "
                "ON graph_edges(item_id)")
            # PPR expansion ORs brain_edges.a with .b; without
            # indexes every recall scanned the whole edge
            # table per hop (residuals-b).
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_brain_edges_a "
                "ON brain_edges(a)")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_brain_edges_b "
                "ON brain_edges(b)")
            # An FTS table with the wrong shape cannot be
            # migrated in place; it is a derived index, so
            # rebuild it from the items rather than bricking
            # (or quarantining) the store.
            fts_cols = [r[1] for r in conn.execute(
                "PRAGMA table_info(brain_fts)")]
            if fts_cols != ["item_id", "text"]:
                conn.execute("DROP TABLE IF EXISTS brain_fts")
                conn.execute(
                    "CREATE VIRTUAL TABLE brain_fts USING "
                    "fts5(item_id, text, tokenize='unicode61')")
                conn.execute(
                    "INSERT INTO brain_fts(item_id, text) "
                    "SELECT id, coalesce(subject,'') || ' ' || "
                    "coalesce(predicate,'') || ' ' || "
                    "coalesce(text,'') FROM brain_items WHERE "
                    "status IN ('active','contested')")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS brain_consent ("
                "domain TEXT PRIMARY KEY, enabled INTEGER)")
            _ensure("brain_consent", {"enabled": "INTEGER"})
            for dom, enabled in conn.execute(
                    "SELECT domain, enabled FROM brain_consent"):
                parsed = _strict_bool(enabled)
                if dom in DOMAINS and parsed is not None and \
                        dom not in (consent if isinstance(consent, dict) else {}):
                    self.consent[dom] = parsed
            conn.commit()
        self._conn, _q, _p = open_resilient(self.dir / "memory_brain.db", _init)
        self.quarantined = getattr(self, 'quarantined', None) or _q
        self._db_path = _p
        # Personal memory is private: tighten dir/file modes
        # best-effort (no-op semantics on Windows).
        for target, mode in ((self.dir, 0o700), (_p, 0o600)):
            try:
                if str(target) != ":memory:":
                    os.chmod(target, mode)
            except OSError:
                pass

    @contextlib.contextmanager
    def _txn(self):
        """Roll back on failure. Without this, a write that
        crashed midway (trigger/disk/corrupt row) left its
        partial updates in the open transaction, and the NEXT
        unrelated commit silently persisted them - e.g. an old
        fact superseded with no replacement ever stored."""
        try:
            yield
        except BaseException:
            try:
                self._conn.rollback()
            except Exception:  # noqa: BLE001
                pass
            raise

    def close(self) -> None:
        """Release the DB handle (Windows rename/overwrite and
        clean restart need it)."""
        from friday.sqlite_guard import close_store
        with self._lock:
            close_store(self)

    def attach_embedder(self, embedder) -> dict:
        """Attach a real local embedder after boot (detected
        local model). Existing vectors migrate lazily via
        reembed_batch; recall never compares across spaces.
        ``attach_embedder(None)`` detaches cleanly and reports
        the labelled hashing fallback honestly."""
        self.embedder = embedder
        return {"embedder": self._embedder_name()}

    def attach_reranker(self, reranker) -> dict:
        """Attach an optional reranker after boot (detected
        local model), mirroring attach_embedder. It only
        refines the head of the RRF order in recall.
        ``attach_reranker(None)`` detaches cleanly and reports
        None: no reranker is not a named model."""
        self.reranker = reranker
        return {"reranker": self._reranker_name()}

    def reembed_batch(self, limit: int = 200) -> dict:
        """Migrate stored vectors to the current embedder,
        bounded per call (maintenance-friendly)."""
        name = self._embedder_name()
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, text FROM brain_items"
                " WHERE status IN ('active','contested')"
                " AND (embedder IS NULL OR embedder!=?) LIMIT ?",
                (name, _clamp_limit(limit, 200, 1000))).fetchall()
        done = 0
        failed = 0
        for item_id, text in rows:
            vec, actual = self._embed_with_name(_row_text(text))
            if actual != name:
                # Fallback vector must not be labelled as the
                # real embedder or counted as migrated; the
                # row stays queued for a later batch.
                failed += 1
                continue
            with self._lock, self._txn():
                cur = self._conn.execute(
                    "UPDATE brain_items SET vector=?, embedder=?"
                    " WHERE id=? AND status IN "
                    "('active','contested')",
                    (json.dumps(vec), name, item_id))
                self._conn.commit()
            # Forgotten/superseded while embedding: not done.
            done += 1 if cur.rowcount else 0
            failed += 0 if cur.rowcount else 1
        result = {"reembedded": done, "embedder": name}
        if failed:
            result["failed"] = failed
            result["error"] = self.last_error
        return result

    def sync_consent(self, settings: dict) -> list:
        """Consent follows profile settings at decision time,
        not only at construction."""
        changed = []
        if not isinstance(settings, dict):
            return changed
        for domain in DOMAINS:
            key = f"memory.domain_{domain}"
            parsed = _strict_bool(settings.get(key)) \
                if key in settings else None
            if parsed is not None and \
                    parsed != bool(self.consent.get(domain)):
                self.set_consent(domain, parsed)
                changed.append(domain)
        return changed

    # ---------------------------------------------------------- consent
    def set_consent(self, domain: str, enabled: bool) -> dict:
        if domain not in DOMAINS:
            raise ValueError(f"unknown memory domain: {domain}")
        parsed = _strict_bool(enabled)
        if parsed is None:
            raise ValueError("consent enabled must be a boolean")
        # Persist first: if the write fails, in-memory consent
        # must not diverge from what a restart would load.
        with self._lock, self._txn():
            self._conn.execute(
                "INSERT OR REPLACE INTO brain_consent VALUES (?,?)",
                (domain, 1 if parsed else 0))
            self._conn.commit()
        self.consent[domain] = parsed
        return {"domain": domain, "consent": self.consent[domain],
                "note": "existing memory retained until forgotten; "
                        "toggle stops new learning and recall"}

    # ---------------------------------------------------------- write
    def remember(self, text: str, *, tier: str = "semantic",
                 domain: str = "personal", subject: str = "",
                 predicate: str = "", importance: float = 0.5,
                 confidence: float = 0.9, source: str = "user",
                 provenance: str = "", person_id: str = "",
                 thread: str = "", ttl_s: Optional[float] = None,
                 ts: Optional[float] = None,
                 valid_from: Optional[float] = None,
                 ttl_class: str = "", trigger_at: Optional[float] = None,
                 modality: str = "fact",
                 correction: bool = False,
                 explicit: bool = False) -> dict:
        """Bi-temporal write: valid_from/valid_to is when the claim
        was true in the world; learned_at/invalidated_at is when
        JARVIS learned/retracted it. A change closes the old
        validity interval; a correction retracts it (never true)
        and tombstones it so consolidation cannot resurrect it.
        Plans/hypotheticals carry modality and are not facts."""
        if tier not in TIERS:
            raise ValueError(f"unknown memory tier: {tier}")
        if domain not in DOMAINS:
            raise ValueError(f"unknown memory domain: {domain}")
        # Type/length validation for every stored field, not
        # just text: an unbounded subject/person/thread or a
        # secret in provenance used to be stored verbatim and
        # handed back in recall explanations.
        if not isinstance(text, str):
            raise ValueError("memory text must be a string")
        subject = _require_str(subject, "subject", 500)
        predicate = _require_str(predicate, "predicate", 500)
        source = _require_str(source, "source", 200) or "user"
        provenance = _require_str(provenance, "provenance", 500)
        person_id = _require_str(person_id, "person_id", 200)
        thread = _require_str(thread, "thread", 200)
        modality = _require_str(modality, "modality", 32) \
            .strip().lower() or "fact"
        if modality not in MODALITIES:
            raise ValueError(f"unknown memory modality: {modality}")
        # Only a real True retracts: "false" must not tombstone.
        correction = correction is True
        importance = _finite_input(importance, 0.5)
        confidence = _finite_input(confidence, 0.9)
        ts = _optional_time(ts, "ts")
        valid_from = _optional_time(valid_from, "valid_from")
        trigger_at = _optional_time(trigger_at, "trigger_at")
        if ttl_s is not None:
            if isinstance(ttl_s, bool) or \
                    not isinstance(ttl_s, (int, float)) or \
                    not _finite(ttl_s):
                raise ValueError("ttl_s must be a finite number")
            ttl_s = float(ttl_s)
        if not self.consent.get(domain, False):
            return {"status": "consent_off", "domain": domain,
                    "detail": f"{domain} memory is off; enable the "
                              "domain toggle first"}
        if domain in GUI_EXPORT_DOMAINS and \
                source.split(":")[0] not in ALLOWED_GUI_SOURCES:
            return {"status": "refused_source", "domain": domain,
                    "detail": f"{domain} knowledge comes only via "
                              "export files or GUI observation you "
                              "enabled, never connectors"}
        # Defence in depth at the brain itself: parser/panel
        # refuse secrets upstream, but any other caller writing
        # directly must not store a credential or Indian ID
        # value ("password hunter2 hai", labelled Aadhaar/PAN/
        # UPI/account) in any phrasing, in ANY stored field.
        if len(text) > MAX_TEXT_CHARS:
            # _clean_text caps at the same bound, so checking
            # after it silently stored a truncated memory.
            return {"status": "rejected",
                    "detail": "memory too long (50000 char limit)"}
        raw_text = _clean_text(text).strip()
        if contains_secret(raw_text) \
                or contains_secret(
                    f"{subject} {predicate} {provenance} "
                    f"{person_id} {thread} {source}".strip()) \
                or predicate.strip().lower() in (
                    "password", "passwd", "pwd", "passcode",
                    "pin", "otp", "cvv", "secret", "api_key",
                    "aadhaar", "aadhar", "pan", "ifsc", "upi"):
            return {"status": "rejected",
                    "detail": "secret-looking text is never stored "
                              "as memory"}
        # Storage lane: real credentials were rejected
        # above; a code word the user explicitly asked
        # JARVIS to remember must survive storage/recall
        # (log/prompt/export lanes still mask it).
        text = redact(raw_text, keep_code_word_values=True)
        if not text:
            return {"status": "rejected", "detail": "empty memory"}
        if len(text) > MAX_TEXT_CHARS:
            return {"status": "rejected",
                    "detail": "memory too long (50000 char limit)"}
        if ttl_class and ttl_class not in TTL_CLASSES:
            raise ValueError(f"unknown ttl_class: {ttl_class}")
        if ttl_s is not None and ttl_s < 0:
            return {"status": "rejected", "detail": "negative ttl"}
        if _SECRET_TEXT.search(text):
            return {"status": "rejected",
                    "detail": "secret-looking text is never stored "
                              "as memory"}
        try:
            now = float(ts if ts is not None else self._clock())
        except (OverflowError, TypeError, ValueError):
            raise ValueError(
                "clock returned a non-finite time") from None
        if not _finite(now):
            raise ValueError("clock returned a non-finite time")
        if predicate.lower() in STATIC_PREDICATES and \
                ttl_s is None and not ttl_class:
            ttl_class = "stable"
        ttl = ttl_s if ttl_s is not None else (
            TTL_CLASSES[ttl_class] if ttl_class
            else DEFAULT_TTL[tier])
        # ttl=0 expires immediately; only None means never.
        expires = now + ttl if ttl is not None else None
        if expires is not None and not _finite(expires):
            raise ValueError("ttl_s is too large")
        if expires is not None and valid_from is not None \
                and expires <= valid_from:
            # Never valid at any instant; storing it would
            # still supersede the current fact into a gap.
            return {"status": "rejected",
                    "detail": "memory expires before it "
                              "becomes valid"}
        digest = _item_digest(domain, person_id, subject,
                              predicate, text)
        legacy_digest = _legacy_item_digest(
            domain, subject, predicate, text)
        with self._lock, self._txn():
            if self._conn.execute(
                    "SELECT 1 FROM brain_tombstones WHERE "
                    "key IN (?,?)",
                    (f"hash:{digest}",
                     f"hash:{legacy_digest}")).fetchone():
                # Tombstones stop silent resurrection via
                # consolidation/import/inference -- and via a
                # bare remember() call, whose default source
                # is "user" whether or not a human asked.
                # Only an explicit user remember (the
                # conversation "remember that..." lane) IS
                # the un-forget: profile memory stored it
                # while the brain refused forever, leaving
                # the tiers permanently disagreeing.
                if explicit is True and \
                        source.split(":")[0] in (
                            "user", "manual", "curated"):
                    self._conn.execute(
                        "DELETE FROM brain_tombstones "
                        "WHERE key IN (?,?)",
                        (f"hash:{digest}",
                         f"hash:{legacy_digest}"))
                else:
                    return {"status": "tombstoned",
                            "detail": "this was forgotten; "
                                      "re-learning it needs "
                                      "explicit un-forget"}
            existing = self._conn.execute(
                "SELECT id,tier,subject,predicate,text,source,"
                "provenance,person_id,thread,status,importance,"
                "confidence,modality,trigger_at,expires_at,"
                "valid_from,ttl_class,valid_to FROM brain_items "
                "WHERE hash IN (?,?) AND "
                "status IN ('active','contested') AND "
                "COALESCE(person_id,'')=?",
                (digest, legacy_digest,
                 person_id or "")).fetchone()
            if existing:
                # Duplicate remember merges/upgrades instead
                # of discarding the new write's intent: tier
                # and modality only move up (prospective and
                # fact are never lost to a weaker restatement),
                # a new trigger replaces/sets the prospective
                # trigger, expiry never shortens, importance/
                # confidence keep the max, and a more trusted
                # source upgrades provenance.
                _tier_rank = {"working": 0, "episodic": 1,
                              "semantic": 2, "people": 3,
                              "procedural": 3,
                              "prospective": 4}
                _mod_rank = {"hypothetical": 0, "plan": 1,
                             "fact": 2}
                old_tier = _row_text(existing[1]) or "semantic"
                merged_tier = tier if _tier_rank.get(
                    tier, 0) > _tier_rank.get(old_tier, 0) \
                    else old_tier
                old_mod = _row_text(existing[12]) or "fact"
                merged_mod = modality if _mod_rank.get(
                    modality, 0) >= _mod_rank.get(old_mod, 0) \
                    else old_mod
                old_trigger = _row_time(existing[13])
                merged_trigger = trigger_at \
                    if trigger_at is not None else old_trigger
                old_expires = _row_time(existing[14])
                if old_expires is None or expires is None:
                    merged_expires = None
                else:
                    merged_expires = max(old_expires, expires)
                old_source = _row_text(existing[5]) or "user"
                new_trust = SOURCE_TRUST.get(
                    source.split(":")[0], 0.7)
                old_trust = SOURCE_TRUST.get(
                    old_source.split(":")[0], 0.7)
                merged_source = source \
                    if new_trust > old_trust else old_source
                merged_provenance = (
                    provenance if new_trust > old_trust
                    and provenance else
                    _row_text(existing[6]) or provenance)
                merged_thread = _row_text(existing[8]) or thread
                merged_importance = min(1.0, max(
                    _finite01(existing[10], 0.5), importance)
                    + 0.05)
                merged_confidence = max(
                    _finite01(existing[11], 0.9), confidence)
                old_valid = _row_time(existing[15])
                merged_valid = min(
                    [v for v in (old_valid, valid_from)
                     if v is not None], default=None)
                merged_ttl_class = (
                    "stable" if "stable" in (
                        _row_text(existing[16]), ttl_class)
                    else ttl_class or _row_text(existing[16])
                    or None)
                # A future-valid restatement must not reopen
                # a validity interval that already closed.
                _old_valid_to = _row_time(existing[17]) \
                    if len(existing) > 17 else None
                _merged_valid_to = _old_valid_to if (
                    valid_from is not None
                    and valid_from > now) else None
                self._conn.execute(
                    "UPDATE brain_items SET ts=?, expires_at=?, "
                    "valid_to=?, tier=?, modality=?, "
                    "trigger_at=?, importance=?, confidence=?, "
                    "source=?, provenance=?, thread=?, "
                    "valid_from=coalesce(?, valid_from), "
                    "ttl_class=?, hash=? WHERE id=?",
                    (now, merged_expires, _merged_valid_to,
                     merged_tier,
                     merged_mod, merged_trigger,
                     merged_importance, merged_confidence,
                     merged_source, merged_provenance,
                     merged_thread, merged_valid,
                     merged_ttl_class, digest, existing[0]))
                if merged_mod != old_mod:
                    self._conn.execute(
                        "UPDATE graph_edges SET modality=? "
                        "WHERE item_id=?",
                        (merged_mod, existing[0]))
                self._conn.execute(
                    "INSERT INTO brain_fts(item_id, text) "
                    "SELECT ?,? WHERE NOT EXISTS (SELECT 1 FROM "
                    "brain_fts WHERE item_id=?)",
                    (existing[0],
                     f"{subject} {predicate} {text}", existing[0]))
                self._conn.commit()
                if merged_tier != "working":
                    self._working.pop(existing[0], None)
                if tier == "working" and \
                        (valid_from is None or valid_from <= now):
                    self._working[existing[0]] = MemoryItem(
                        id=existing[0], tier="working",
                        domain=domain,
                        subject=_row_text(existing[2]),
                        predicate=_row_text(existing[3]),
                        text=_row_text(existing[4]), ts=now,
                        importance=merged_importance,
                        confidence=merged_confidence,
                        source=merged_source,
                        provenance=merged_provenance,
                        person_id=_row_text(existing[7]),
                        thread=merged_thread,
                        status=_row_text(existing[9]) or "active",
                        expires_at=merged_expires,
                        modality=merged_mod)
                    while len(self._working) > \
                            self.working_capacity:
                        self._working.popitem(last=False)
                return {"status": "duplicate", "id": existing[0],
                        "tier": merged_tier,
                        "modality": merged_mod,
                        "trigger_at": merged_trigger}
            # Contradiction supersession for fact-shaped items.
            superseded = []
            scheduled = set()
            contested = False

            def _supersede_old(old_id):
                # Future-valid fact: close the old interval
                # at valid_from but keep it active/recallable
                # until then. Superseding it now left a gap
                # where neither fact answered recall.
                if valid_from is not None and valid_from > now:
                    self._conn.execute(
                        "UPDATE brain_items SET valid_to=? "
                        "WHERE id=?", (float(valid_from), old_id))
                    scheduled.add(old_id)
                else:
                    self._conn.execute(
                        "UPDATE brain_items SET status="
                        "'superseded', valid_to=?, "
                        "invalidated_at=? WHERE id=?",
                        (float(valid_from or now), now, old_id))
                    self._conn.execute(
                        "DELETE FROM brain_fts WHERE item_id=?",
                        (old_id,))
                superseded.append(old_id)
            if subject and predicate:
                rows = self._conn.execute(
                    "SELECT id,confidence,source,subject,"
                    "predicate,text FROM brain_items "
                    "WHERE lower(subject)=lower(?) AND "
                    "lower(predicate)=lower(?) AND domain=? AND "
                    "status='active' AND "
                    "COALESCE(modality,'fact') NOT IN "
                    "('hypothetical','plan') AND "
                    "COALESCE(person_id,'')=?",
                    (subject, predicate, domain,
                     person_id or "")).fetchall()
                if modality in ("hypothetical", "plan"):
                    rows = []  # a maybe never replaces a fact
                trust = SOURCE_TRUST.get(source.split(":")[0], 0.7) \
                    * confidence
                for (old_id, old_conf, old_source,
                     old_subj, old_pred, old_text) in rows:
                    old_trust = SOURCE_TRUST.get(
                        _row_text(old_source).split(":")[0],
                        0.7) * _finite01(old_conf, 0.9)
                    if trust >= old_trust - 0.05:
                        if correction:
                            self._conn.execute(
                                "UPDATE brain_items SET status="
                                "'retracted', invalidated_at=?, "
                                "valid_to=valid_from WHERE id=?",
                                (now, old_id))
                            self._conn.execute(
                                "INSERT OR IGNORE INTO "
                                "brain_tombstones VALUES (?,?,?)",
                                ("hash:" + _item_digest(
                                    domain, person_id,
                                    _row_text(old_subj),
                                    _row_text(old_pred),
                                    _row_text(old_text)),
                                 now, "correction"))
                            self._conn.execute(
                                "DELETE FROM brain_fts "
                                "WHERE item_id=?", (old_id,))
                            superseded.append(old_id)
                        else:
                            _supersede_old(old_id)
                    else:
                        contested = True
            # Free-text correction supersession: "favourite
            # colour blue nahi, green hai" closes the old
            # "favourite colour blue hai" even without
            # subject/predicate, so recall ranks the corrected
            # value first instead of the retracted one.
            parsed = _parse_correction(text) \
                if modality not in ("hypothetical", "plan") \
                else None
            if parsed:
                prefix, old_val, new_val = parsed
                trust = SOURCE_TRUST.get(
                    source.split(":")[0], 0.7) * confidence
                # SQL prefilter: scanning every active row's
                # text on each correction write is O(store).
                for old_id, old_text, old_conf, old_source in \
                        self._conn.execute(
                            "SELECT id,text,confidence,source "
                            "FROM brain_items WHERE domain=? AND "
                            "status='active' AND "
                            "COALESCE(modality,'fact') NOT IN "
                            "('hypothetical','plan') AND "
                            "COALESCE(person_id,'')=? AND "
                            "lower(coalesce(text,'')) LIKE ? "
                            "ESCAPE '\\' AND "
                            "lower(coalesce(text,'')) LIKE ? "
                            "ESCAPE '\\'",
                            (domain, person_id or "",
                             _like_pattern(prefix[0]),
                             _like_pattern(old_val))).fetchall():
                    if old_id in superseded:
                        continue
                    old_tokens = set(re.findall(
                        r"[^\s,.;:!?]+",
                        _row_text(old_text).lower()))
                    if not set(prefix) <= old_tokens \
                            or old_val not in old_tokens \
                            or new_val in old_tokens:
                        continue
                    old_trust = SOURCE_TRUST.get(
                        _row_text(old_source).split(":")[0],
                        0.7) * _finite01(old_conf, 0.9)
                    if trust < old_trust - 0.05:
                        contested = True
                        continue
                    _supersede_old(old_id)
            # Singular favourite restatement: "favourite colour
            # neela" then "favourite colour hara" (no copula, no
            # subject/predicate) supersedes the older value for
            # the same owner+attribute, so recall ranks the
            # current value first instead of the stale one.  A
            # different owner's favourite stays untouched, and
            # a hypothetical/plan never replaces a fact.
            fav = _favourite_key(text) \
                if modality not in ("hypothetical", "plan") \
                and tier != "working" else None
            if fav:
                trust = SOURCE_TRUST.get(
                    source.split(":")[0], 0.7) * confidence
                fav_clauses = " OR ".join(
                    "lower(coalesce(text,'')) LIKE ? "
                    "ESCAPE '\\'" for _ in _FAVOURITE_WORDS)
                for old_id, old_text, old_conf, old_source in \
                        self._conn.execute(
                            "SELECT id,text,confidence,source "
                            "FROM brain_items WHERE domain=? AND "
                            "status='active' AND "
                            "COALESCE(modality,'fact') NOT IN "
                            "('hypothetical','plan') AND "
                            "COALESCE(person_id,'')=? AND ("
                            + fav_clauses + ")",
                            (domain, person_id or "",
                             *(_like_pattern(w)
                               for w in _FAVOURITE_WORDS))
                            ).fetchall():
                    if old_id in superseded:
                        continue
                    old_fav = _favourite_key(_row_text(old_text))
                    if not old_fav or old_fav[:2] != fav[:2] \
                            or old_fav[2] == fav[2]:
                        continue
                    old_trust = SOURCE_TRUST.get(
                        _row_text(old_source).split(":")[0],
                        0.7) * _finite01(old_conf, 0.9)
                    if trust < old_trust - 0.05:
                        contested = True
                        continue
                    _supersede_old(old_id)
            # Relation-identity restatement: "Rahul mera bhai
            # hai" after "Rahul mera dost hai" is the same
            # person's corrected relation, never both active
            # (win4: brain recall returned both on Windows).
            # Subject/predicate extraction keys these by the
            # relation word itself, so the contradiction lane
            # above cannot see them as one fact.
            relation = _relation_identity_key(text) \
                if modality not in ("hypothetical", "plan") \
                and tier != "working" else None
            if relation:
                trust = SOURCE_TRUST.get(
                    source.split(":")[0], 0.7) * confidence
                for old_id, old_text, old_conf, old_source in \
                        self._conn.execute(
                            "SELECT id,text,confidence,source "
                            "FROM brain_items WHERE domain=? AND "
                            "status='active' AND "
                            "COALESCE(modality,'fact') NOT IN "
                            "('hypothetical','plan') AND "
                            "COALESCE(person_id,'')=? AND "
                            "lower(coalesce(text,'')) LIKE ? "
                            "ESCAPE '\\'",
                            (domain, person_id or "",
                             _like_pattern(
                                 relation[0].split()[0]))
                            ).fetchall():
                    if old_id in superseded:
                        continue
                    old_rel = _relation_identity_key(
                        _row_text(old_text))
                    if not old_rel or old_rel[0] != relation[0]:
                        continue
                    old_trust = SOURCE_TRUST.get(
                        _row_text(old_source).split(":")[0],
                        0.7) * _finite01(old_conf, 0.9)
                    if trust < old_trust - 0.05:
                        contested = True
                        continue
                    _supersede_old(old_id)
            item = MemoryItem(
                id=uuid.uuid4().hex[:16], tier=tier, domain=domain,
                subject=subject, predicate=predicate, text=text,
                ts=now, importance=importance,
                confidence=confidence,
                source=source, provenance=provenance[:500],
                person_id=person_id, thread=thread,
                status="contested" if contested else "active",
                expires_at=expires, modality=modality)
            _vec, _vec_name = self._embed_with_name(
                f"{subject} {predicate} {text}")
            self._conn.execute(
                "INSERT INTO brain_items (id,tier,domain,subject,"
                "predicate,text,ts,importance,confidence,source,"
                "provenance,person_id,thread,status,expires_at,hash,"
                "vector,embedder,valid_from,valid_to,learned_at,"
                "invalidated_at,superseded_by,ttl_class,trigger_at,"
                "modality) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,"
                "?,?,?,?,?,?,?,?)",
                (item.id, tier, domain, subject, predicate, text, now,
                 item.importance, item.confidence, source,
                 item.provenance, person_id, thread, item.status,
                 expires, digest,
                 json.dumps(_vec),
                 _vec_name, float(valid_from or now), None, now,
                 None, None, ttl_class or None, trigger_at, modality))
            for old_id in superseded:
                self._conn.execute(
                    "UPDATE brain_items SET superseded_by=? "
                    "WHERE id=?", (item.id, old_id))
                if old_id not in scheduled:
                    self._conn.execute(
                        "UPDATE graph_edges SET valid_to=?, "
                        "invalidated_at=? WHERE item_id=? AND "
                        "valid_to IS NULL", (now, now, old_id))
            self._conn.execute("INSERT INTO brain_fts VALUES (?,?)",
                               (item.id,
                                f"{subject} {predicate} {text}"))
            if person_id and subject:
                self._conn.execute(
                    "INSERT OR REPLACE INTO brain_edges VALUES "
                    "(?,?,?,?)", (person_id, subject.lower(),
                                  predicate or "related", 1.0))
            self._graph_write(item, source, modality, now,
                              valid_from)
            self._conn.commit()
            # Ring + superseded eviction only after the DB
            # commit: a failed insert must not leave a phantom
            # working item recall can see, and a superseded
            # working copy must not keep answering recall.
            for old_id in superseded:
                if old_id not in scheduled:
                    self._working.pop(old_id, None)
            if tier == "working" and \
                    (valid_from is None or valid_from <= now):
                self._working[item.id] = item
                while len(self._working) > self.working_capacity:
                    self._working.popitem(last=False)
        return {"status": item.status, "id": item.id,
                "superseded": superseded,
                "modality": modality,
                "modality_label": (
                    "hypothetical (not a fact; excluded from "
                    "factual recall)"
                    if modality in ("hypothetical", "plan")
                    else modality)}

    def remember_working(self, text: str, **kwargs) -> dict:
        kwargs.setdefault("tier", "working")
        return self.remember(text, **kwargs)

    # ---------------------------------------------------------- recall
    _COLS = ("id,tier,domain,subject,predicate,text,ts,importance,"
             "confidence,source,provenance,person_id,thread,status,"
             "expires_at,hash,vector,embedder,valid_from,valid_to,"
             "learned_at,invalidated_at,superseded_by,ttl_class,"
             "trigger_at,modality")

    def _store_version(self):
        """(own-connection changes, other-connection data
        version): changes iff the store may have changed."""
        try:
            data_version = self._conn.execute(
                "PRAGMA data_version").fetchone()[0]
        except sqlite3.Error as exc:
            # Cache just misses; never serve stale on probe failure.
            logger.debug("memory_brain store version probe: %s",
                         type(exc).__name__)
            data_version = None
        return (self._conn.total_changes, data_version)

    def _fetch_rows(self, ids: List[str],
                    version=None) -> List[tuple]:
        """Full candidate rows for ids, in ids order.

        One union fetch instead of a full-row fetch per
        channel (residuals-b): the channels overlapped
        heavily, so recall materialised the ~1.7KB vector
        string of the same row up to four times.  The vector
        column is fetched in its own narrow query and
        patched in: a wide-row IN fetch measured ~2x the
        narrow+vector pair at 300 rows.  Rows are the exact
        tuples the per-channel SELECTs returned."""
        if not ids:
            return []
        row_cache = getattr(self, "_row_cache", None)
        if row_cache is None:
            row_cache = self._row_cache = {}
        if version is not None:
            cached = [row_cache.get(i) for i in ids]
            if all(hit is not None and hit[0] == version
                   for hit in cached):
                return [hit[1] for hit in cached]
            # Fetch only the misses; hits keep their order
            # slot below via the by_id map.
            ids_to_fetch = [
                i for i, hit in zip(ids, cached)
                if hit is None or hit[0] != version]
        else:
            cached = [None] * len(ids)
            ids_to_fetch = list(ids)
        cols = self._COLS.split(",")
        narrow = ",".join(
            "NULL" if c == "vector" else c for c in cols)
        vec_at = cols.index("vector")
        by_id: Dict[str, tuple] = {}
        vectors: Dict[str, object] = {}
        for start in range(0, len(ids_to_fetch), 400):
            chunk = ids_to_fetch[start:start + 400]
            marks = ",".join("?" * len(chunk))
            for row in self._conn.execute(
                    f"SELECT {narrow},rowid FROM brain_items "
                    f"WHERE id IN ({marks})", chunk):
                by_id[row[0]] = row
            for item_id, vector in self._conn.execute(
                    "SELECT id,vector FROM brain_items "
                    f"WHERE id IN ({marks})", chunk):
                vectors[item_id] = vector
        out = []
        for item_id, hit in zip(ids, cached):
            if hit is not None and hit[0] == version:
                out.append(hit[1])
                continue
            row = by_id.get(item_id)
            if row is None and not isinstance(item_id, str):
                # Corrupt FTS item_id of another type: the old
                # JOIN's TEXT affinity matched the text id.
                row = by_id.get(str(item_id))
            if row is None:
                continue
            full = row[:vec_at] + (vectors.get(row[0]),) \
                + row[vec_at + 1:]
            if version is not None and \
                    isinstance(item_id, str):
                if len(row_cache) >= 2048:
                    row_cache.clear()
                row_cache[item_id] = (version, full)
            out.append(full)
        return out

    def _fts_channel_ids(self, fts_query: str,
                         domains: List[str],
                         limit: int, version=None) -> List[str]:
        """Top-`limit` filtered ids for one FTS channel, in
        bm25 order: exactly the ids the old JOIN channel
        returned, in the same order.

        Two-phase (residuals-b): the JOIN evaluated a
        brain_items PK lookup (into rows carrying the vector
        string) for EVERY match before the LIMIT could
        apply -- ~38ms for a common-token query at 3200
        memories, per channel.  Fetching bm25-ordered ids
        from the FTS alone (~10ms) and checking
        status/domain for just the prefix that can fill the
        channel is the same filter-then-limit result.
        Duplicate FTS rows for one id count toward the
        limit exactly as they did in the JOIN, then dedupe
        keeping first position, as the old rows dict did."""
        channel_cache = getattr(self, "_channel_cache", None)
        if channel_cache is None:
            channel_cache = self._channel_cache = {}
        cache_key = (fts_query, tuple(domains), limit, version) \
            if version is not None else None
        if cache_key is not None:
            hit = channel_cache.get(cache_key)
            if hit is not None:
                return list(hit)
        domain_set = set(domains)
        checked: Dict[object, bool] = {}
        fetch = limit
        while True:
            raw = [r[0] for r in self._conn.execute(
                "SELECT item_id FROM brain_fts WHERE "
                "brain_fts MATCH ? ORDER BY bm25(brain_fts) "
                "LIMIT ?", (fts_query, fetch))]
            unknown = [i for i in dict.fromkeys(raw)
                       if i not in checked]
            for start in range(0, len(unknown), 400):
                chunk = unknown[start:start + 400]
                marks = ",".join("?" * len(chunk))
                found = {}
                for item_id, status, domain in \
                        self._conn.execute(
                            "SELECT id,status,domain FROM "
                            f"brain_items WHERE id IN ({marks})",
                            chunk):
                    found[item_id] = (
                        status in ("active", "contested")
                        and domain in domain_set)
                for item_id in chunk:
                    checked[item_id] = found.get(
                        item_id,
                        found.get(str(item_id), False)
                        if not isinstance(item_id, str)
                        else False)
            ids: List[str] = []
            seen = set()
            passing = 0
            for item_id in raw:
                if not checked.get(item_id, False):
                    continue
                passing += 1
                if passing > limit:
                    break
                if item_id not in seen:
                    seen.add(item_id)
                    ids.append(item_id)
            if passing >= limit or len(raw) < fetch:
                if cache_key is not None:
                    if len(channel_cache) >= 256:
                        channel_cache.clear()
                    channel_cache[cache_key] = tuple(ids)
                return ids
            # Filtered-out prefix: widen and re-check.  The
            # checked map carries over, so only the new tail
            # pays status/domain lookups.
            fetch = fetch * 4 + limit

    def _candidates(self, query: str, domains: List[str],
                    limit: int = 300,
                    as_of: Optional[float] = None) -> List[tuple]:
        raw_tokens = tokenize(query)
        # Long paste: the first 12 tokens are rarely the
        # needle. Keep the 12 most specific content tokens
        # (longest first), occurrence order restored;
        # stopword-only queries keep their tokens.
        _content = list(dict.fromkeys(
            t for t in raw_tokens if t not in _STOPWORDS))
        if len(_content) > 12:
            _ranked = sorted(
                enumerate(_content),
                key=lambda p: (-len(p[1]),
                               not any(c.isdigit()
                                       for c in p[1]),
                               p[0]))[:12]
            tokens = [_content[i] for i in
                      sorted(i for i, _t in _ranked)]
        elif _content:
            tokens = _content
        else:
            tokens = raw_tokens[:12]
        expanded = tokens + [HINGLISH_ALIASES[t] for t in tokens
                             if t in HINGLISH_ALIASES]
        if not domains:
            return []
        version = self._store_version()
        marks = ",".join("?" * len(domains))
        if as_of is not None:
            # Bi-temporal point-in-time: interval contains
            # as_of, retracted never, superseded/expired/
            # archived history included (it WAS true then).
            # Relevance-prefilter in SQL so the 2000-row bound
            # is spent on rows that can match, not merely the
            # newest rows in the store.  Ids only, then one
            # union fetch (residuals-b); same rows, same
            # order as the full-row channels.
            content = [t for t in expanded
                       if t not in _STOPWORDS][:12]
            clause, params = "", []
            likes = []
            if content:
                for tok in content:
                    likes.append(
                        "lower(coalesce(text,'') || ' ' || "
                        "coalesce(subject,'') || ' ' || "
                        "coalesce(predicate,'')) LIKE ? "
                        "ESCAPE '\\'")
                    params.append(_like_pattern(tok))
                clause = " AND (" + " OR ".join(likes) + ")"
            base = (
                "SELECT id FROM brain_items WHERE "
                "status IN ('active','contested',"
                "'superseded','expired','archived') "
                f"AND domain IN ({marks}) "
                "AND (valid_from IS NULL OR valid_from<=?) AND "
                "(valid_to IS NULL OR valid_to>?)")
            ordered: List[str] = []
            seen_ids = set()
            if len(likes) > 1:
                # All-token channel first: exact needle is
                # not crowded out by newer partial matches.
                for (item_id,) in self._conn.execute(
                        base + " AND (" + " AND ".join(likes)
                        + ") ORDER BY CAST(ts AS REAL) DESC "
                        "LIMIT 300",
                        (*domains, as_of, as_of, *params)):
                    if item_id not in seen_ids:
                        seen_ids.add(item_id)
                        ordered.append(item_id)
            for (item_id,) in self._conn.execute(
                    base + clause +
                    " ORDER BY CAST(ts AS REAL) DESC LIMIT 2000",
                    (*domains, as_of, as_of, *params)):
                if item_id not in seen_ids:
                    seen_ids.add(item_id)
                    ordered.append(item_id)
            return [r for r in self._fetch_rows(ordered, version)
                    if r[2] in domains]
        # Candidate channels, best first so an exact needle
        # cannot be crowded out of the bound by common-token
        # rows: all-content-token AND, the rarest content
        # token, then OR ordered by FTS bm25.  Fetch order
        # is OR, rare, AND with exact redundancy skips
        # (residuals-b): each channel is a bm25 sort over
        # every match, and at 3k memories a common-token
        # query paid it three times (~250ms under load).
        # AND/rare matches are subsets of OR matches, so an
        # OR channel that returned under the limit already
        # contains them all; AND matches are a subset of
        # rare-token matches, so a rare channel under the
        # limit already contains every AND row.  The merged
        # id order stays AND, rare, OR, importance -- the
        # old insertion order -- so candidate rows are
        # identical, not just equivalent.
        content = list(dict.fromkeys(
            t for t in expanded if t not in _STOPWORDS))[:12]
        and_ids: List[str] = []
        rare_ids: List[str] = []
        or_ids: List[str] = []
        if expanded:
            or_query = " OR ".join(
                f'"{t}"' for t in expanded)
            try:
                or_ids = self._fts_channel_ids(
                    or_query, domains, limit, version)
                if len(or_ids) >= limit and content:
                    rare_tok = None
                    count_failed = False
                    if not (len(content) == 1
                            and or_query == f'"{content[0]}"'):
                        try:
                            # Rarest content token, exact
                            # (count, token) minimum as
                            # before, but counts are capped
                            # at best+1: a token already
                            # known commoner than the best
                            # cannot be rarest, and counting
                            # its whole posting list was
                            # wasted work.  Longest token
                            # first so the cap bites early.
                            best = None
                            for tok in sorted(
                                    content,
                                    key=lambda t: (-len(t), t)):
                                if best is None:
                                    n = self._conn.execute(
                                        "SELECT count(*) FROM "
                                        "brain_fts WHERE "
                                        "brain_fts MATCH ?",
                                        (f'"{tok}"',)
                                    ).fetchone()[0]
                                else:
                                    n = self._conn.execute(
                                        "SELECT count(*) FROM "
                                        "(SELECT 1 FROM "
                                        "brain_fts WHERE "
                                        "brain_fts MATCH ? "
                                        "LIMIT ?)",
                                        (f'"{tok}"',
                                         best[0] + 1)
                                    ).fetchone()[0]
                                    if n > best[0]:
                                        continue
                                cand = (int(n or 0), tok)
                                if best is None or cand < best:
                                    best = cand
                            if best is not None and best[0] > 0:
                                rare_tok = best[1]
                        except sqlite3.Error:
                            count_failed = True
                    if rare_tok is not None:
                        rare_ids = self._fts_channel_ids(
                            f'"{rare_tok}"', domains, limit, version)
                    if len(content) > 1 and (
                            count_failed
                            or len(rare_ids) >= limit):
                        # AND rows are a subset of rare rows;
                        # only a full rare channel (or a
                        # failed count, where the old code
                        # still ran AND) can crowd them out.
                        and_ids = self._fts_channel_ids(
                            " AND ".join(
                                f'"{t}"' for t in content),
                            domains, limit, version)
            except sqlite3.Error as exc:
                # The old channel order ran AND before OR, so
                # an OR failure still kept AND rows; preserve
                # that instead of returning importance-only.
                if not and_ids and len(content) > 1:
                    try:
                        and_ids = self._fts_channel_ids(
                            " AND ".join(
                                f'"{t}"' for t in content),
                            domains, limit, version)
                    except sqlite3.Error:
                        pass
                self.last_recall_error = (
                    f"FTS candidate query failed: "
                    f"{type(exc).__name__}: {redact(str(exc))}")
                logger.warning("memory_brain %s",
                               self.last_recall_error)
        # Vector/graph channel candidates: recent+important
        # union so semantic neighbours without lexical
        # overlap still surface.  Ids only (the recall index
        # covers the ordering), merged last as before.
        importance_ids = [r[0] for r in self._conn.execute(
            "SELECT id FROM brain_items WHERE status "
            f"IN ('active','contested') AND domain IN ({marks}) "
            "ORDER BY CAST(importance AS REAL) DESC, "
            "CAST(ts AS REAL) DESC LIMIT ?",
            (*domains, limit))]
        ordered = []
        seen_ids = set()
        for channel_ids in (and_ids, rare_ids, or_ids,
                            importance_ids):
            for item_id in channel_ids:
                if item_id not in seen_ids:
                    seen_ids.add(item_id)
                    ordered.append(item_id)
        return [r for r in self._fetch_rows(ordered, version)
                if r[2] in domains]

    def _ppr(self, seeds: List[str],
             version=None) -> Dict[str, float]:
        """Personalized PageRank, bounded to the seed neighbourhood.

        Loading the whole graph per recall breaks the latency budget
        at scale, so expand at most 2 hops / 2000 edges from seeds.
        """
        seeds = [x for x in dict.fromkeys(seeds)
                 if isinstance(x, str) and x][:64]
        ppr_cache = getattr(self, "_ppr_cache", None)
        if ppr_cache is None:
            ppr_cache = self._ppr_cache = {}
        cache_key = (frozenset(seeds), version) \
            if version is not None and seeds else None
        if cache_key is not None:
            hit = ppr_cache.get(cache_key)
            if hit is not None:
                return dict(hit)
        adjacency: Dict[str, List[str]] = {}
        frontier = set(seeds)
        seen = set(seeds)
        for _hop in range(2):
            if not frontier or len(seen) > 2000:
                break
            marks = ",".join("?" * len(frontier))
            nxt = set()
            for a, b in self._conn.execute(
                    f"SELECT a,b FROM brain_edges WHERE a IN ({marks}) "
                    f"OR b IN ({marks}) LIMIT 2000",
                    (*frontier, *frontier)):
                adjacency.setdefault(a, []).append(b)
                adjacency.setdefault(b, []).append(a)
                nxt.update((a, b))
            for subject, pid in self._conn.execute(
                    "SELECT DISTINCT lower(subject), person_id FROM "
                    "brain_items WHERE subject!='' AND person_id!='' "
                    f"AND (lower(subject) IN ({marks}) "
                    f"OR person_id IN ({marks})) LIMIT 2000",
                    (*frontier, *frontier)):
                adjacency.setdefault(subject, []).append(pid)
                adjacency.setdefault(pid, []).append(subject)
                nxt.update((subject, pid))
            frontier = nxt - seen
            seen |= nxt
        nodes = set(adjacency) | set(seeds)
        if not nodes or not seeds:
            return {}
        rank = {n: (1.0 / len(seeds) if n in seeds else 0.0)
                for n in nodes}
        teleport = dict(rank)
        # Same iteration, same addition order; neighbour
        # counts and teleport scaling are loop-invariant
        # and were recomputed 25 times (residuals-b).
        _adj = [(node, neighbours, len(neighbours))
                for node, neighbours in adjacency.items()
                if neighbours]
        _tele = {n: 0.15 * teleport.get(n, 0.0)
                 for n in nodes}
        for _ in range(25):
            new = dict(_tele)
            for node, neighbours, degree in _adj:
                node_rank = rank.get(node, 0)
                if node_rank == 0:
                    continue
                share = 0.85 * node_rank / degree
                for neighbour in neighbours:
                    new[neighbour] = new.get(neighbour, 0.0) + share
            rank = new
        if cache_key is not None:
            if len(ppr_cache) >= 256:
                ppr_cache.clear()
            ppr_cache[cache_key] = dict(rank)
        return rank

    def recall(self, query: str, *, domains: Optional[List[str]] = None,
               person_id: str = "", thread: str = "",
               since: Optional[float] = None,
               until: Optional[float] = None,
               limit: int = 10,
               include_stale: bool = False,
               as_of: Optional[float] = None,
               include_hypothetical: bool = False) -> dict:
        """Hybrid FTS + vector + graph PPR, fused with weighted
        Reciprocal Rank Fusion (k=60), then recency/importance/
        confidence/validity multipliers. Deterministic, no LLM."""
        started = time.perf_counter()
        # Only a real True widens recall to stale/hypothetical.
        include_stale = include_stale is True
        include_hypothetical = include_hypothetical is True
        if query is None:
            query = ""
        if not isinstance(query, str):
            raise ValueError("recall query must be a string")
        # Bounded query: tokenising/embedding a megabyte paste
        # on the hot path is a self-inflicted stall.
        query = _clean_text(query, max_chars=8000)
        person_id = _require_str(person_id, "person_id", 200)
        thread = _require_str(thread, "thread", 200)
        since = _optional_time(since, "since")
        until = _optional_time(until, "until")
        as_of = _optional_time(as_of, "as_of")
        if domains is None:
            domains = list(DOMAINS)
        elif isinstance(domains, str):
            domains = [domains]
        elif isinstance(domains, (list, tuple, set)):
            domains = [d for d in dict.fromkeys(domains)
                       if isinstance(d, str)]
        else:
            raise ValueError("domains must be a list of strings")
        limit = _clamp_limit(limit, 10, 200)
        if limit == 0 or not query.strip():
            return {"query": query, "items": [],
                    "candidates_considered": 0,
                    "domains_searched": [d for d in domains
                                         if self.consent.get(d, False)],
                    "elapsed_ms": 0.0}
        allowed = [d for d in domains
                   if d in DOMAINS and self.consent.get(d, False)]
        now = self._clock()
        if not isinstance(now, (int, float)) or \
                isinstance(now, bool) or not _finite(now):
            now = time.time()
        _query_token_list = tokenize(query)
        if self.embedder is None:
            # embed(query) is _embed_tokens(tokenize(query)):
            # reuse the one tokenisation (residuals-b).
            query_vec = _embed_tokens(_query_token_list)
            query_embedder = "hashing-v1-fallback"
        else:
            query_vec, query_embedder = \
                self._embed_with_name(query)
        query_tokens = set(_query_token_list)
        query_tokens |= {HINGLISH_ALIASES[t] for t in query_tokens
                         if t in HINGLISH_ALIASES}
        with self._lock:
            _version = self._store_version()
            rows = self._candidates(query, allowed, as_of=as_of)
            seeds = [s for s in [person_id] if s]
            # Function/question words are not graph seeds:
            # "kya hai" must not link unrelated subjects.
            seeds += [t for t in query_tokens
                      if t not in _STOPWORDS]
            ppr = self._ppr(seeds, _version)
        _fav_attr = _favourite_query_attribute(query)
        _fav_want = ((_favourite_attribute_group(_fav_attr)
                      | {HINGLISH_ALIASES.get(_fav_attr, "")})
                     - {""} if _fav_attr else set())
        # Owner named (or implied self) by the query: "mera
        # favourite khana" must not answer with sister's, and
        # "sister ka favourite khana" must not answer with mine.
        _fav_owner = None
        if _fav_attr:
            _qtoks = _query_token_list
            for _i, _t in enumerate(_qtoks):
                if _t in _FAVOURITE_WORDS:
                    _fav_owner = tuple(
                        t for t in _qtoks[:_i]
                        if t not in _FAVOURITE_DROP
                        and t not in _STOPWORDS)
                    break
        scored = []
        # Content tokens are query-only: compute once, not
        # per candidate row.
        content_tokens = query_tokens - _STOPWORDS
        # Hashing-fallback rescore state, built lazily on the
        # first no-overlap candidate: the query content vector
        # is identical for every candidate (it was re-embedded
        # per row), and candidate features repeat across rows.
        # Instance feature memo (bounded inside
        # _token_contrib): a fresh memo per recall
        # re-hashed every distinct token's trigrams.
        _feature_cache = getattr(self, "_feature_cache", None)
        if _feature_cache is None:
            _feature_cache = self._feature_cache = {}
        _content_vec = None
        _content_norm = None
        _query_normed = _vec_norm(query_vec)
        _secret_cache = getattr(self, "_secret_cache", None)
        if _secret_cache is None:
            _secret_cache = self._secret_cache = {}
        for row in rows:
            (item_id, tier, domain, subject, predicate, text, ts,
             importance, confidence, source, provenance, pid, thr,
             status, expires, _hash, vector, _emb, valid_from,
             valid_to, learned_at, _inv, _sup, ttl_class,
             _trigger, modality) = row[:26]
            # Insertion sequence (rowid): timestamps can tie
            # at coarse clock granularity (Windows), and
            # candidate fetch order (bm25) must not decide
            # equal-relevance ordering.
            _seq = row[26] if len(row) > 26 and \
                isinstance(row[26], int) and \
                not isinstance(row[26], bool) else 1 << 62
            # Corrupt/legacy row: coerce, never crash recall
            # for every other item in the store.
            # _row_text/_row_time inlined on the hot path
            # (residuals-b): identical results, the helpers
            # remain the fallback for corrupt row types.
            if type(tier) is not str:
                tier = ""
            if type(domain) is not str:
                domain = ""
            if type(subject) is not str:
                subject = ""
            if type(predicate) is not str:
                predicate = ""
            if type(text) is not str:
                text = ""
            if type(source) is not str:
                source = ""
            if type(provenance) is not str:
                provenance = ""
            if type(pid) is not str:
                pid = ""
            if type(thr) is not str:
                thr = ""
            if type(status) is not str:
                status = ""
            if type(modality) is not str or not modality:
                modality = "fact"
            ts_num = float(ts) if type(ts) in (int, float) \
                and _finite(ts) else None
            expires = float(expires) \
                if type(expires) in (int, float) \
                and _finite(expires) else None
            valid_from = float(valid_from) \
                if type(valid_from) in (int, float) \
                and _finite(valid_from) else None
            valid_to = float(valid_to) \
                if type(valid_to) in (int, float) \
                and _finite(valid_to) else None
            learned_at = float(learned_at) \
                if type(learned_at) in (int, float) \
                and _finite(learned_at) else None
            if since is not None and \
                    (ts_num is None or ts_num < since):
                continue
            if until is not None and \
                    (ts_num is None or ts_num > until):
                continue
            if as_of is None and valid_from is not None \
                    and valid_from > now:
                continue  # not true yet
            if as_of is None and valid_to is not None \
                    and valid_to <= now and status == "active":
                continue  # validity closed: not true now
            if (modality or "fact") in ("hypothetical", "plan") \
                    and not include_hypothetical:
                continue  # labelled, excluded from factual recall
            stale = expires is not None and expires <= now
            if stale and not include_stale and as_of is None:
                self._enqueue_revalidation(item_id, "ttl_expired")
                continue
            # Token set via the validated row cache: recall
            # re-tokenised every candidate on every query.
            _tok_key = (subject, predicate, text)
            # One lock acquisition for every per-row cache
            # (residuals-b); hits are validated below against
            # the exact row values, as before.  The token
            # cache also carries subject/text lowers, which
            # the score loop used to recompute per row.
            with self._recall_cache_lock:
                _tok_hit = self._token_cache.get(item_id)
                _sparse_hit = self._sparse_cache.get(item_id)
                _vec_hit = self._vector_cache.get(item_id)
                _secret_hit = _secret_cache.get(item_id)
            if _tok_hit is not None and _tok_hit[0] == _tok_key:
                item_tokens = _tok_hit[1]
                _subject_lower = _tok_hit[2]
                _text_lower = _tok_hit[3]
            else:
                _toks = set(tokenize(
                    f"{subject} {predicate} {text}"))
                _toks |= {HINGLISH_ALIASES[t] for t in _toks
                          if t in HINGLISH_ALIASES}
                item_tokens = frozenset(_toks)
                _subject_lower = subject.lower()
                _text_lower = text.lower()
                if isinstance(item_id, str):
                    with self._recall_cache_lock:
                        if len(self._token_cache) >= 4096:
                            self._token_cache.clear()
                        self._token_cache[item_id] = (
                            _tok_key, item_tokens,
                            _subject_lower, _text_lower)
            # Lexical relevance counts content tokens only:
            # sharing "kya hai" with a stored fact is not a
            # quarter-match, it is no match.
            content_overlap = len(content_tokens & item_tokens)
            lexical = (content_overlap
                       / max(1, len(content_tokens))) \
                if content_tokens else 0.0
            graph = max(ppr.get(_subject_lower, 0.0),
                        ppr.get(pid, 0.0)) if ppr else 0.0
            if person_id and pid == person_id:
                graph = max(graph, 0.5)
            # Relevance floor: no content-token overlap, no
            # real semantic neighbour, no graph/person/thread
            # link -> unrelated, excluded instead of riding
            # RRF ranks into the answer.  Stopword-only overlap
            # ("hai", "mera") does not count as relevance.
            # Favourite-attribute relevance: "mera favourite
            # khana" names the food attribute, so a favourite-
            # colour fact sharing only the modifier is the
            # wrong attribute, not a partial match.  The named
            # attribute (or its synonym/alias) must be present.
            if _fav_want and not (_fav_want & item_tokens):
                continue
            if _fav_owner is not None:
                _item_fav = _favourite_key(text)
                if _item_fav and _item_fav[0] != _fav_owner:
                    continue
            if not content_overlap and content_tokens and \
                    self.embedder is None:
                # Hashing-fallback "semantic" is word+trigram
                # overlap, not meaning: shared function words
                # ("kya hai") inflate unrelated short texts
                # past the floor (0.35-0.53 observed).  Judge
                # the floor on content tokens only.  A real
                # embedder keeps its stored-vector score, so
                # true paraphrase recall is unaffected.  This
                # rescore replaces the stored-vector score
                # outright, so parsing that vector and cosining
                # it first (the old order) was pure waste on
                # every no-overlap candidate.
                if _content_vec is None:
                    _content_vec = _sparse_embed_tokens(
                        sorted(content_tokens),
                        _feature_cache)
                    _content_norm = _sparse_norm(_content_vec)
                if _sparse_hit is not None and \
                        _sparse_hit[0] == item_tokens:
                    _item_vec = _sparse_hit[1]
                    _item_norm = _sparse_hit[2]
                else:
                    _item_vec = _sparse_embed_tokens(
                        sorted(item_tokens - _STOPWORDS),
                        _feature_cache)
                    _item_norm = _sparse_norm(_item_vec)
                    if isinstance(item_id, str):
                        with self._recall_cache_lock:
                            if len(self._sparse_cache) >= 4096:
                                self._sparse_cache.clear()
                            self._sparse_cache[item_id] = (
                                item_tokens, _item_vec,
                                _item_norm)
                semantic = max(0.0, _sparse_cosine(
                    _content_vec, _item_vec,
                    _content_norm, _item_norm))
            else:
                vec = []
                _vec_normed = None
                if isinstance(vector, str) and \
                        len(vector) <= 400000:
                    # Parsed-vector cache validated by the
                    # exact stored string: json.loads of a
                    # 96-float vector per candidate per query
                    # was ~17ms of a 600-candidate recall.
                    if _vec_hit is not None and \
                            _vec_hit[0] == vector:
                        vec, _vec_normed = _vec_hit[1], _vec_hit[2]
                    else:
                        try:
                            parsed_vec = json.loads(vector)
                        except ValueError:
                            parsed_vec = []
                        if isinstance(parsed_vec, list) and \
                                len(parsed_vec) <= MAX_EMBEDDING_DIM:
                            vec = parsed_vec
                            _vec_normed = _vec_norm(vec)
                        if isinstance(item_id, str):
                            with self._recall_cache_lock:
                                if len(self._vector_cache) >= 4096:
                                    self._vector_cache.clear()
                                self._vector_cache[item_id] = (
                                    vector, vec, _vec_normed)
                # Vectors from a different embedder live in a
                # different space: comparing them is noise.
                # Lexical + graph channels still rank those
                # items until reembed_batch migrates them.
                if _emb != query_embedder:
                    semantic = 0.0
                elif _query_normed is not None and \
                        _vec_normed is not None and \
                        len(_vec_normed[0]) == len(_query_normed[0]):
                    from operator import mul as _mul
                    _denom = _query_normed[1] * _vec_normed[1]
                    _total = sum(map(
                        _mul, _query_normed[0],
                        _vec_normed[0])) / _denom \
                        if _denom != 0.0 and _finite(_denom) \
                        else 0.0
                    semantic = max(
                        0.0, _total if _finite(_total) else 0.0)
                else:
                    semantic = max(0.0, cosine(query_vec, vec))
            # Hash noise on short texts reaches ~0.37 with
            # zero shared content, so the hashing fallback
            # admits semantic-only items only at near-duplicate
            # spelling similarity; a real embedder's 0.35 is
            # a meaning threshold and stays.
            _sem_floor = 0.55 if self.embedder is None else 0.35
            if not content_overlap \
                    and (not content_tokens
                         or semantic <= _sem_floor) \
                    and graph <= 0.2 \
                    and not (thread and thr == thread) \
                    and not (person_id and pid == person_id):
                continue
            # Secret screen last (deep-gaps2-d): it only ever
            # excludes, and every gate above is independent
            # of it, so screening only rows that pass them
            # leaves the result identical while irrelevant
            # candidates never pay the scan.  Rows that pass
            # are screened exactly as before.
            _screen_fields = (
                subject, predicate, text, provenance, source,
                pid, thr, tier, domain, status, modality)
            if _secret_hit is not None and \
                    _secret_hit[0] == _screen_fields:
                _is_secret = _secret_hit[1]
            else:
                _is_secret = contains_secret(
                    f"{subject} {predicate} {text} "
                    f"{provenance} {source} {pid} {thr} "
                    f"{tier} {domain} {status} {modality}")
                if isinstance(item_id, str):
                    with self._recall_cache_lock:
                        if len(_secret_cache) >= 4096:
                            _secret_cache.clear()
                        _secret_cache[item_id] = (
                            _screen_fields, _is_secret)
            if _is_secret:
                continue  # legacy secret row: never recalled
            # _finite01 fast path: in-range floats pass
            # through unchanged, anything else takes the
            # helper exactly as before.
            scored.append(dict(
                row=row,
                lexical=lexical if type(lexical) is float
                    and 0.0 <= lexical <= 1.0
                    else _finite01(lexical),
                semantic=semantic if type(semantic) is float
                    and 0.0 <= semantic <= 1.0
                    else _finite01(semantic),
                graph=graph if type(graph) is float
                    and 0.0 <= graph <= 1.0
                    else _finite01(graph),
                stale=stale,
                ts=ts_num if ts_num is not None else now,
                importance=importance
                    if type(importance) is float
                    and 0.0 <= importance <= 1.0
                    else _finite01(importance, 0.5),
                confidence=confidence
                    if type(confidence) is float
                    and 0.0 <= confidence <= 1.0
                    else _finite01(confidence, 0.9),
                status=status, modality=modality,
                item_tokens=item_tokens, text=text,
                text_lower=_text_lower,
                tier=tier, domain=domain, subject=subject,
                predicate=predicate, source=source,
                provenance=provenance, pid=pid, thr=thr,
                expires=expires,
                valid_from=valid_from, valid_to=valid_to,
                learned_at=learned_at, ttl_class=ttl_class,
                seq=_seq))
        # Channel ranks -> weighted RRF k=60.
        channels = [("lexical", 1.0), ("semantic", 0.9),
                    ("graph", 0.8)]
        for name, _w in channels:
            # Deterministic tie-break by age, not candidate
            # fetch order (bm25 channel order must not
            # reshuffle equal-relevance facts).
            ranked = sorted(
                scored,
                key=lambda s, n=name: (-s[n], s["ts"], s["seq"]))
            for rank, entry in enumerate(ranked, start=1):
                entry[f"{name}_rank"] = rank if entry[name] > 0 else 0
        # (rounded score, ts, seq, append order, entry):
        # MemoryItem construction is deferred until after
        # sort+dedupe (residuals-b) -- recall built an item
        # plus explain dict for every scored candidate
        # (~300) to return limit (usually 10).  Sorting by
        # the same rounded score the item carries, with
        # append order as the final tie-break, reproduces
        # the old stable sort exactly.
        items: List[tuple] = []
        _query_lower = query.lower()
        _query_nums = [t for t in query_tokens if t.isdigit()]
        _half_lives = {"whatsapp": 30.0, "instagram": 30.0,
                       "gmail": 60.0}
        _rrf_denom = (1.0 + 0.9 + 0.8) / 61.0
        _exp = math.exp
        for entry in scored:
            _lr = entry["lexical_rank"]
            _sr = entry["semantic_rank"]
            _gr = entry["graph_rank"]
            rrf = (1.0 / (60 + _lr) if _lr else 0.0) + \
                (0.9 / (60 + _sr) if _sr else 0.0) + \
                (0.8 / (60 + _gr) if _gr else 0.0)
            entry["rrf"] = rrf
            rrf_norm = rrf / _rrf_denom
            age_days = max(0.0, (now - entry["ts"]) / 86400.0)
            half_life = _half_lives.get(entry["domain"], 180.0)
            recency = _exp(-age_days / half_life)
            entry["recency"] = recency
            context = 0.0
            if thread and entry["thr"] == thread:
                context += 0.15
            if person_id and entry["pid"] == person_id:
                context += 0.15
            score = rrf_norm * (0.55 + 0.2 * recency
                                + 0.15 * entry["importance"]
                                + 0.1 * entry["confidence"]) + context
            # RRF is rank-only: gate by absolute relevance magnitude
            # so irrelevant items cannot ride ranks into context.
            semantic_factor = max(
                0.0, min(1.0, (entry["semantic"] - 0.3) / 0.5))
            relevance = max(entry["lexical"], semantic_factor,
                            0.6 if entry["graph"] > 0.2 else 0.0)
            score = (0.75 * score + 0.25 * entry["lexical"]) \
                * (0.08 + 0.92 * relevance)
            if _query_nums and all(
                    t in entry["item_tokens"]
                    for t in _query_nums):
                score += 0.5  # exact numeric id wins (D-M11)
            if _query_lower in entry["text_lower"]:
                score += 0.3
            if entry["status"] == "contested":
                score *= 0.7
            if entry["stale"]:
                score *= 0.5
            if entry["modality"] != "fact":
                score *= 0.85  # plans/hypotheticals are not facts
            entry["final_score"] = round(min(score, 1.5), 4) \
                if _finite(score) else 0.0
            items.append((-entry["final_score"], entry["ts"],
                          entry["seq"], len(items), entry))
        # Working memory participates, bounded and fresh.
        for item in list(self._working.values()):
            if item.domain not in allowed:
                continue
            if item.expires_at is not None and \
                    item.expires_at <= now and not include_stale:
                continue
            # Working copies obey the same factual-recall rules
            # as persistent rows: plans/hypotheticals are not
            # facts, and time windows apply.
            if (item.modality or "fact") in ("hypothetical",
                                             "plan") and \
                    not include_hypothetical:
                continue
            if since is not None and item.ts < since:
                continue
            if until is not None and item.ts > until:
                continue
            if as_of is not None and item.ts > as_of:
                continue
            _wtokens = set(tokenize(item.text))
            if _fav_want and not (_fav_want & _wtokens):
                continue
            if _fav_owner is not None:
                _item_fav = _favourite_key(item.text)
                if _item_fav and _item_fav[0] != _fav_owner:
                    continue
            overlap = len(content_tokens & _wtokens) / max(
                1, len(content_tokens))
            if overlap:
                # Screen only rows that will actually surface
                # (same exclusion, later gate; see above),
                # with the same verdict cache.
                _screen_fields = (
                    item.subject, item.predicate, item.text,
                    item.provenance, item.source,
                    item.person_id, item.thread, item.tier,
                    item.domain, item.status, item.modality)
                with self._recall_cache_lock:
                    _secret_hit = _secret_cache.get(item.id)
                if _secret_hit is not None and \
                        _secret_hit[0] == _screen_fields:
                    _is_secret = _secret_hit[1]
                else:
                    _is_secret = contains_secret(
                        f"{item.subject} {item.predicate} "
                        f"{item.text} {item.provenance} "
                        f"{item.source} {item.person_id} "
                        f"{item.thread} {item.tier} "
                        f"{item.domain} {item.status} "
                        f"{item.modality}")
                    if isinstance(item.id, str):
                        with self._recall_cache_lock:
                            if len(_secret_cache) >= 4096:
                                _secret_cache.clear()
                            _secret_cache[item.id] = (
                                _screen_fields, _is_secret)
                if _is_secret:
                    continue
                _wscore = round(0.4 + 0.4 * overlap, 4)
                items.append((
                    -_wscore, item.ts, 1 << 62, len(items),
                    {"working_item": item, "overlap": overlap,
                     "final_score": _wscore}))
        # Equal scores keep age/insertion order, never
        # candidate fetch order.
        items.sort(key=lambda t: t[:4])
        # Dedupe working/persistent copies of the same item
        # BEFORE reranking: the reranker must never see (or be
        # charged for) the same item twice, and its indices
        # address unique items only. Sorted order means the
        # highest-scored copy wins.  Only the entries that
        # can surface are materialised: limit, or the
        # rerank head when a reranker may reorder it.
        _needed = max(limit, RERANK_HEAD_CAP) \
            if self.reranker is not None else limit
        seen, unique_entries = set(), []
        for _neg, _ts, _seq, _idx, entry in items:
            _entry_id = entry["working_item"].id \
                if "working_item" in entry else entry["row"][0]
            if _entry_id in seen:
                continue
            seen.add(_entry_id)
            unique_entries.append(entry)
            if len(unique_entries) >= _needed:
                break
        unique = []
        for entry in unique_entries:
            if "working_item" in entry:
                item = entry["working_item"]
                unique.append(MemoryItem(
                    **{**vars(item),
                       "score": entry["final_score"],
                       "explain": {
                           "working": True,
                           "lexical": entry["overlap"],
                           "modality": item.modality,
                           "provenance": item.provenance
                           or item.source}}))
                continue
            unique.append(MemoryItem(
                id=entry["row"][0], tier=entry["tier"],
                domain=entry["domain"],
                subject=entry["subject"],
                predicate=entry["predicate"],
                text=entry["text"], ts=entry["ts"],
                importance=entry["importance"],
                confidence=entry["confidence"],
                source=entry["source"],
                provenance=entry["provenance"],
                person_id=entry["pid"],
                thread=entry["thr"],
                status=entry["status"],
                expires_at=entry["expires"],
                modality=entry["modality"],
                score=entry["final_score"],
                explain={"lexical": round(entry["lexical"], 3),
                         "semantic": round(entry["semantic"], 3),
                         "graph_ppr": round(entry["graph"], 4),
                         "rrf": round(entry["rrf"], 5),
                         "channel_ranks": {
                             n: entry[f"{n}_rank"]
                             for n, _w in channels},
                         "recency": round(entry["recency"], 3),
                         "importance": entry["importance"],
                         "confidence": entry["confidence"],
                         "stale": entry["stale"],
                         "valid_from": entry["valid_from"],
                         "valid_to": entry["valid_to"],
                         "learned_at": entry["learned_at"],
                         "ttl_class": entry["ttl_class"],
                         "modality": entry["modality"],
                         "provenance": entry["provenance"]
                         or entry["source"]}))
        if self.reranker is not None and unique:
            # Head-only rerank: tail keeps RRF order and is
            # never sent to the reranker.
            head = unique[:RERANK_HEAD_CAP]
            tail = unique[RERANK_HEAD_CAP:]
            try:
                order = self.reranker.rerank(
                    query, [i.text for i in head])
                order = self._validate_rerank_order(
                    order, len(head))
            except Exception as exc:  # noqa: BLE001
                # RRF order stands; reranker is optional, but
                # its failure (raised or invalid order) is
                # recorded typed, and no item is lost,
                # duplicated, or marked as reranked.
                self.last_recall_error = (
                    f"reranker failed: {type(exc).__name__}: "
                    f"{redact(str(exc))}")
                logger.warning("memory_brain %s",
                               self.last_recall_error)
            else:
                placed = set(order)
                # Missing indices are appended in RRF order;
                # only items the reranker actually placed are
                # explained as reranked.
                for index in order:
                    head[index].explain["reranker"] = \
                        self._reranker_name()
                unique = [head[i] for i in order] + [
                    item for j, item in enumerate(head)
                    if j not in placed] + tail
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return {"query": query, "items": [i.to_dict()
                                          for i in unique[:limit]],
                "candidates_considered": len(rows),
                "domains_searched": allowed,
                "elapsed_ms": round(elapsed_ms, 2)}

    def disambiguate_person(self, name: str, *, domain: str = "",
                            thread: str = "") -> dict:
        """Same-name people stay separate; context picks, ties ask."""
        now = self._clock()
        if not isinstance(now, (int, float)) or \
                isinstance(now, bool) or not _finite(now):
            now = time.time()
        with self._lock:
            rows = self._conn.execute(
                "SELECT person_id, domain, thread, max(ts), count(*) "
                "FROM brain_items WHERE lower(subject)=lower(?) AND "
                "person_id!='' AND status IN ('active','contested') "
                "AND (expires_at IS NULL OR expires_at>?) "
                "AND COALESCE(modality,'fact') NOT IN "
                "('hypothetical','plan') "
                "AND (valid_to IS NULL OR valid_to>?) "
                "GROUP BY person_id, domain, thread",
                (name, now, now)).fetchall()
            rows = [r for r in rows if self.consent.get(r[1], False)]
        people: Dict[str, dict] = {}
        for pid, dom, thr, last_ts, count in rows:
            pid, thr = _row_text(pid), _row_text(thr)
            if not pid:
                continue
            entry = people.setdefault(pid, {"person_id": pid,
                                            "score": 0.0,
                                            "last_ts": last_ts,
                                            "mentions": 0})
            entry["mentions"] += count or 0
            entry["last_ts"] = max(
                _row_time(entry["last_ts"]) or 0,
                _row_time(last_ts) or 0)
            if domain and dom == domain:
                entry["score"] += 2.0
            if thread and thr == thread:
                entry["score"] += 3.0
        ranked = sorted(people.values(),
                        key=lambda p: (-p["score"], -p["last_ts"]))
        if not ranked:
            return {"status": "unknown_person", "name": name}
        if len(ranked) > 1 and ranked[0]["score"] == ranked[1]["score"]:
            return {"status": "ambiguous", "name": name,
                    "candidates": ranked,
                    "detail": "same-name people with no context to "
                              "separate them; ask which one"}
        return {"status": "resolved", "name": name,
                "person_id": ranked[0]["person_id"],
                "candidates": ranked}

    # ---------------------------------------------------------- packing
    def pack_context(self, query: str, *, token_budget: int = 1200,
                     latency_budget_ms: float = 80.0,
                     min_score: float = 0.18,
                     **recall_kwargs) -> dict:
        """Relevance-gated anti-dump packing: threshold + MMR
        diversity + hard token budget + progressive disclosure
        (compact index lines first, full text on demand). Below
        the gate, abstain honestly instead of dumping irrelevant
        memory."""
        if isinstance(token_budget, bool) or \
                not isinstance(token_budget, (int, float)) or \
                not _finite(token_budget):
            raise ValueError("token_budget must be finite")
        token_budget = max(0, min(int(token_budget), 100000))
        if isinstance(min_score, bool) or \
                not isinstance(min_score, (int, float)) or \
                not _finite(min_score):
            min_score = 0.18
        else:
            min_score = max(0.0, min(2.0, float(min_score)))
        if isinstance(latency_budget_ms, bool) or \
                not isinstance(latency_budget_ms, (int, float)) \
                or not _finite(latency_budget_ms):
            raise ValueError("latency_budget_ms must be finite")
        recall_kwargs.pop("limit", None)
        result = self.recall(query, limit=50, **recall_kwargs)
        packed, excluded, used = [], [], 0
        packed_token_sets = []
        for item in result["items"]:
            if len(packed) >= 12:
                excluded.append({"id": item["id"],
                                 "reason": "pack item cap (12)"})
                continue
            tokens = _est_tokens(item["text"])
            if item["score"] < min_score:
                excluded.append({"id": item["id"],
                                 "reason": f"score {item['score']} "
                                 f"below relevance gate {min_score}"})
                continue
            item_tokens = set(tokenize(item["text"]))
            if any(item_tokens and packed_tokens and
                   len(item_tokens & packed_tokens)
                   / len(item_tokens | packed_tokens) > 0.85
                   for packed_tokens in packed_token_sets):
                excluded.append({"id": item["id"],
                                 "reason": "near-duplicate of packed "
                                 "item (MMR diversity)"})
                continue
            if used + tokens > token_budget:
                excluded.append({"id": item["id"],
                                 "reason": "token budget full; lower "
                                 "ranked than packed items"})
                continue
            used += tokens
            packed_token_sets.append(item_tokens)
            packed.append({**item, "est_tokens": tokens})
        index_lines = [
            f"[{i['tier']}/{i['domain']}] {i['subject']} "
            f"{i['predicate']} {i['text'][:80]} "
            f"(score {i['score']}, {i['explain']['provenance']})"
            for i in packed]
        return {"query": query, "packed": packed, "excluded": excluded,
                "index_lines": index_lines,
                "abstained": not packed,
                "abstain_detail": ("I don't have relevant memory "
                                   "for that" if not packed else ""),
                "est_tokens": used, "token_budget": token_budget,
                "elapsed_ms": result["elapsed_ms"],
                "latency_budget_ms": latency_budget_ms,
                "within_latency": result["elapsed_ms"]
                <= latency_budget_ms,
                "detail": "relevant-only: gate + MMR + token budget; "
                          "irrelevant excluded with reasons"}

    # ---------------------------------------------------------- freshness
    def _enqueue_revalidation(self, item_id: str, reason: str) -> None:
        try:
            with self._lock, self._txn():
                # Upsert, not INSERT OR IGNORE: a row marked
                # done for an earlier expiry must re-open when
                # the item goes stale again, or it is never
                # queued again.
                self._conn.execute(
                    "INSERT INTO revalidation VALUES "
                    "(?,?,?,'pending') ON CONFLICT(item_id) "
                    "DO UPDATE SET due_at=excluded.due_at, "
                    "reason=excluded.reason, status='pending'",
                    (item_id, self._clock(), reason))
                self._conn.commit()
        except sqlite3.Error as exc:
            self.last_error = (
                f"revalidation enqueue failed: "
                f"{type(exc).__name__}: {redact(str(exc))}")
            logger.warning("memory_brain %s", self.last_error)

    def revalidation_queue(self, limit: int = 50) -> List[dict]:
        limit = _clamp_limit(limit, 50, 500)
        if limit == 0:
            return []
        now = self._clock()
        if not isinstance(now, (int, float)) or \
                isinstance(now, bool) or not _finite(now):
            now = time.time()
        with self._lock, self._txn():
            # Bounded enqueue: status_view() calls this, so an
            # unbounded stale scan + insert-all made every
            # status poll O(store). Remainder queues next call.
            stale = self._conn.execute(
                "SELECT id FROM brain_items WHERE status='active' "
                "AND expires_at IS NOT NULL AND expires_at<? "
                "ORDER BY CAST(expires_at AS REAL) LIMIT ?",
                (now, limit)).fetchall()
            for (item_id,) in stale:
                self._conn.execute(
                    "INSERT INTO revalidation VALUES "
                    "(?,?,?,'pending') ON CONFLICT(item_id) "
                    "DO UPDATE SET due_at=excluded.due_at, "
                    "reason=excluded.reason, status='pending'",
                    (item_id, now, "ttl_expired"))
            self._conn.commit()
            rows = self._conn.execute(
                "SELECT r.item_id, r.reason, i.subject, i.predicate, "
                "i.text, i.domain FROM revalidation r JOIN brain_items "
                "i ON i.id=r.item_id WHERE r.status='pending' "
                "AND i.status IN ('active','contested') "
                "LIMIT ?", (limit,)).fetchall()
        keys = ("item_id", "reason", "subject", "predicate", "text",
                "domain")
        out = []
        for r in rows:
            entry = dict(zip(keys, r))
            # Consent-off domains stop recall in every read
            # path, and legacy secret rows never surface.
            if not self.consent.get(entry["domain"], False):
                continue
            entry = {k: _row_text(v) for k, v in entry.items()}
            if contains_secret(entry["text"]):
                continue
            out.append(entry)
        return out

    def revalidate(self, item_id: str, *, confirmed: bool,
                   new_text: str = "") -> dict:
        now = self._clock()
        if not isinstance(now, (int, float)) or \
                isinstance(now, bool) or not _finite(now):
            now = time.time()
        with self._lock:
            row = self._conn.execute(
                "SELECT tier,domain,subject,predicate,text,status "
                "FROM brain_items WHERE id=?", (item_id,)).fetchone()
            if not row:
                return {"status": "not_found"}
            tier, domain, subject, predicate, text, status = row
            tier, domain = _row_text(tier), _row_text(domain)
            subject, predicate = _row_text(subject), \
                _row_text(predicate)
            if confirmed is not True and confirmed is not False:
                # Unknown confirmation mutates nothing: expiring
                # or superseding on a corrupt flag destroys a
                # memory nobody judged.
                return {"status": "unknown_confirmation",
                        "id": item_id}
            if status not in ("active", "contested"):
                # Confirming/expiring a superseded or retracted
                # item must not resurrect it or overwrite its
                # history while claiming success.
                return {"status": "not_active", "id": item_id,
                        "item_status": _row_text(status)}
            if confirmed is True and not new_text:
                ttl = DEFAULT_TTL.get(tier)
                with self._txn():
                    self._conn.execute(
                        "UPDATE revalidation SET status='done' "
                        "WHERE item_id=?", (item_id,))
                    self._conn.execute(
                        "UPDATE brain_items SET ts=?, expires_at=? "
                        "WHERE id=?",
                        (now, now + ttl if ttl else None, item_id))
                    self._conn.commit()
                return {"status": "confirmed_fresh", "id": item_id}
        if new_text:
            out = self.remember(new_text, tier=tier, domain=domain,
                                subject=subject, predicate=predicate,
                                source="user",
                                provenance="revalidation")
            if out.get("status") not in ("active", "contested",
                                         "duplicate"):
                # Queue entry stays pending: marking it done
                # before a rejected replacement lost the stale
                # item from every future queue.
                return out
            with self._lock, self._txn():
                self._conn.execute(
                    "UPDATE revalidation SET status='done' "
                    "WHERE item_id=?", (item_id,))
                self._conn.commit()
            return {**out, "status": "superseded_with_new"}
        with self._lock, self._txn():
            self._conn.execute(
                "UPDATE revalidation SET status='done' "
                "WHERE item_id=?", (item_id,))
            self._conn.execute(
                "UPDATE brain_items SET status='expired' WHERE id=?",
                (item_id,))
            self._conn.execute(
                "DELETE FROM brain_fts WHERE item_id=?", (item_id,))
            self._conn.commit()
            self._working.pop(item_id, None)
        return {"status": "expired", "id": item_id}

    # ---------------------------------------------------------- consolidation
    def consolidate(self, *, episodic_cap: int = 5000) -> dict:
        """Dedupe near-identical, promote repeats, prune for no-fry."""
        if isinstance(episodic_cap, bool) or \
                not isinstance(episodic_cap, (int, float)) or \
                not _finite(episodic_cap) or episodic_cap < 0:
            # A negative cap archived EVERY episodic item.
            raise ValueError("episodic_cap must be >= 0")
        episodic_cap = min(int(episodic_cap), 1000000)
        merged = promoted = pruned = 0
        now = self._clock()
        if not isinstance(now, (int, float)) or \
                isinstance(now, bool) or not _finite(now):
            now = time.time()
        promote_queue = []  # local: shared queue raced/lost work
        dropped_ids = set()
        with self._lock, self._txn():
            rows = self._conn.execute(
                "SELECT id,tier,domain,subject,predicate,text,"
                "importance,person_id,thread,modality "
                "FROM brain_items WHERE status='active'"
            ).fetchall()
            by_key: Dict[str, list] = {}
            for row in rows:
                # Identity is part of sameness: near-identical
                # facts about different people/threads, or a
                # plan vs a fact, must never merge away.
                key = (f"{_row_text(row[2])}|"
                       f"{_row_text(row[3]).lower()}|"
                       f"{_row_text(row[4]).lower()}|"
                       f"{_row_text(row[7])}|{_row_text(row[8])}|"
                       f"{_row_text(row[9]) or 'fact'}")
                by_key.setdefault(key, []).append(row)
            for group in by_key.values():
                if len(group) < 2:
                    continue
                token_sets = [set(tokenize(_row_text(r[5])))
                              for r in group]
                comparisons = 0
                for i in range(len(group)):
                    for j in range(i + 1, len(group)):
                        comparisons += 1
                        if comparisons > 20000:
                            break  # bounded maintenance work
                        if group[i][0] in dropped_ids or \
                                group[j][0] in dropped_ids:
                            # A dropped item cannot be the
                            # survivor of a later pair, or a
                            # near-duplicate cluster can lose
                            # every copy.
                            continue
                        a, b = token_sets[i], token_sets[j]
                        if not a or not b:
                            continue
                        # A differing number or negation is a
                        # different fact however long the
                        # shared wording ("...at 10" vs
                        # "...at 11", "confirmed" vs "not
                        # confirmed" merged at jaccard>=0.9).
                        _diff = a ^ b
                        if any(any(c.isdigit() for c in t)
                               or t in _NEGATION
                               or t in ("not", "no", "never")
                               for t in _diff):
                            continue
                        jaccard = len(a & b) / len(a | b)
                        if jaccard >= 0.9:
                            keep, drop = (group[i], group[j]) \
                                if _finite01(group[i][6], 0.5) >= \
                                _finite01(group[j][6], 0.5) \
                                else (group[j], group[i])
                            self._conn.execute(
                                "UPDATE brain_items SET status="
                                "'superseded' WHERE id=?", (drop[0],))
                            self._conn.execute(
                                "DELETE FROM brain_fts WHERE item_id=?",
                                (drop[0],))
                            self._conn.execute(
                                "UPDATE brain_items SET importance="
                                "min(1.0, coalesce(importance,0.5)"
                                "+0.1) WHERE id=?", (keep[0],))
                            dropped_ids.add(drop[0])
                            merged += 1
            # Repeated episodic facts promote to semantic.
            repeats = self._conn.execute(
                "SELECT subject,predicate,count(*) c FROM brain_items "
                "WHERE tier='episodic' AND status='active' AND "
                "subject!='' GROUP BY lower(subject),"
                "lower(predicate) HAVING c>=3").fetchall()
            for subject, predicate, _count in repeats:
                subject, predicate = _row_text(subject), \
                    _row_text(predicate)
                exists = self._conn.execute(
                    "SELECT 1 FROM brain_items WHERE tier='semantic' "
                    "AND lower(subject)=lower(?) AND "
                    "lower(predicate)=lower(?) AND status='active'",
                    (subject, predicate)).fetchone()
                if not exists:
                    latest = self._conn.execute(
                        "SELECT domain,text FROM brain_items WHERE "
                        "tier='episodic' AND status='active' AND "
                        "lower(subject)=lower(?) AND "
                        "lower(predicate)=lower(?) "
                        "ORDER BY CAST(ts AS REAL) DESC LIMIT 1",
                        (subject, predicate)).fetchone()
                    if latest and _row_text(latest[1]):
                        promote_queue.append(
                            (_row_text(latest[0]), subject,
                             predicate, _row_text(latest[1])))
            # Prune expired working + overflow low-importance
            # episodic. FTS rows go too: expired text must not
            # linger in the index.
            expired_working = [r[0] for r in self._conn.execute(
                "SELECT id FROM brain_items WHERE "
                "tier='working' AND status='active' AND "
                "expires_at IS NOT NULL AND expires_at<?",
                (now,))]
            for item_id in expired_working:
                self._conn.execute(
                    "UPDATE brain_items SET status='expired' "
                    "WHERE id=?", (item_id,))
                self._conn.execute(
                    "DELETE FROM brain_fts WHERE item_id=?",
                    (item_id,))
                dropped_ids.add(item_id)
                pruned += 1
            count = self._conn.execute(
                "SELECT count(*) FROM brain_items WHERE "
                "tier='episodic' AND status='active'").fetchone()[0]
            if count > episodic_cap:
                excess = count - episodic_cap
                old = self._conn.execute(
                    "SELECT id FROM brain_items WHERE tier='episodic' "
                    "AND status='active' ORDER BY "
                    "CAST(importance AS REAL) ASC, "
                    "CAST(ts AS REAL) ASC LIMIT ?",
                    (excess,)).fetchall()
                for (item_id,) in old:
                    self._conn.execute(
                        "UPDATE brain_items SET status='archived' "
                        "WHERE id=?", (item_id,))
                    self._conn.execute(
                        "DELETE FROM brain_fts WHERE item_id=?",
                        (item_id,))
                    dropped_ids.add(item_id)
                    pruned += 1
            # Bounded history/graph retention: superseded
            # and other terminal history, invalidated/orphan
            # graph edges, unreferenced episodes/entities
            # are capped newest-first so consolidate actually
            # bounds growth instead of archiving forever.
            history_cap = 1000
            old_history = [r[0] for r in self._conn.execute(
                "SELECT id FROM brain_items WHERE status IN "
                "('superseded','retracted','archived','expired') "
                "ORDER BY (typeof(ts) IN ('integer','real')) "
                "DESC, CAST(ts AS REAL) DESC LIMIT -1 "
                "OFFSET ?", (history_cap,))]
            for _start in range(0, len(old_history), 500):
                chunk = old_history[_start:_start + 500]
                marks = ",".join("?" * len(chunk))
                for table, col in (
                        ("brain_fts", "item_id"),
                        ("graph_edges", "item_id"),
                        ("revalidation", "item_id"),
                        ("brain_items", "id")):
                    self._conn.execute(
                        f"DELETE FROM {table} WHERE {col} "
                        f"IN ({marks})", chunk)
            dropped_ids.update(old_history)
            pruned += len(old_history)
            graph_cap = 2000
            stale_edges = [r[0] for r in self._conn.execute(
                "SELECT id FROM graph_edges WHERE "
                "valid_to IS NOT NULL OR "
                "invalidated_at IS NOT NULL OR item_id IS NULL "
                "OR item_id NOT IN (SELECT id FROM brain_items) "
                "ORDER BY (typeof(learned_at) "
                "IN ('integer','real')) DESC, "
                "CAST(learned_at AS REAL) DESC LIMIT -1 "
                "OFFSET ?", (graph_cap,))]
            for _start in range(0, len(stale_edges), 500):
                chunk = stale_edges[_start:_start + 500]
                marks = ",".join("?" * len(chunk))
                self._conn.execute(
                    f"DELETE FROM graph_edges WHERE id "
                    f"IN ({marks})", chunk)
            pruned += len(stale_edges)
            orphan_episodes = [r[0] for r in self._conn.execute(
                "SELECT id FROM graph_episodes WHERE id NOT IN "
                "(SELECT episode_id FROM graph_edges "
                "WHERE episode_id IS NOT NULL) "
                "ORDER BY (typeof(ingested_at) "
                "IN ('integer','real')) DESC, "
                "CAST(ingested_at AS REAL) DESC LIMIT -1 "
                "OFFSET 1000")]
            for _start in range(0, len(orphan_episodes), 500):
                chunk = orphan_episodes[_start:_start + 500]
                marks = ",".join("?" * len(chunk))
                self._conn.execute(
                    f"DELETE FROM graph_episodes WHERE id "
                    f"IN ({marks})", chunk)
            pruned += len(orphan_episodes)
            orphan_entities = [r[0] for r in self._conn.execute(
                "SELECT id FROM graph_entities WHERE id NOT IN "
                "(SELECT source_entity FROM graph_edges) AND "
                "lower(name) NOT IN (SELECT "
                "lower(source_entity) FROM graph_edges) AND "
                "id NOT IN (SELECT target_entity "
                "FROM graph_edges) "
                "ORDER BY (typeof(created_at) "
                "IN ('integer','real')) DESC, "
                "CAST(created_at AS REAL) DESC LIMIT -1 "
                "OFFSET 1000")]
            for _start in range(0, len(orphan_entities), 500):
                chunk = orphan_entities[_start:_start + 500]
                marks = ",".join("?" * len(chunk))
                self._conn.execute(
                    f"DELETE FROM graph_entities WHERE id "
                    f"IN ({marks})", chunk)
            pruned += len(orphan_entities)
            self._conn.commit()
            for item_id in dropped_ids:
                self._working.pop(item_id, None)
        for domain, subject, predicate, text in promote_queue:
            if domain not in DOMAINS:
                continue
            out = self.remember(
                text, tier="semantic", domain=domain,
                subject=subject, predicate=predicate,
                source="inferred",
                provenance="consolidation: repeated episodic",
                confidence=0.75)
            if out.get("status") in ("active", "contested"):
                promoted += 1
        # Working ring expiry.
        expired = [k for k, v in list(self._working.items())
                   if v.expires_at and v.expires_at < now]
        for key in expired:
            del self._working[key]
        return {"merged_near_duplicates": merged,
                "promoted_to_semantic": promoted, "pruned": pruned,
                "working_size": len(self._working)}

    # ---------------------------------------------------------- core/prospective
    def propose_core_block(self, name: str, text: str) -> dict:
        """Core blocks are curated, token-capped, approval-gated."""
        name = _require_str(name, "core block name", 100).strip()
        if not name:
            raise ValueError("core block name must not be empty")
        if not isinstance(text, str):
            raise ValueError("core block text must be a string")
        if len(text) > 4000:
            return {"status": "rejected", "name": name,
                    "detail": "core block too long (4000 char "
                              "limit); not truncated"}
        text = _clean_text(text, max_chars=4000)
        if contains_secret(text) or contains_secret(name):
            # A proposal is storage too: a secret parked in a
            # pending proposal sat in the DB and the diff.
            return {"status": "rejected", "name": name,
                    "detail": "secret values are never stored"}
        with self._lock, self._txn():
            row = self._conn.execute(
                "SELECT text,version FROM core_blocks WHERE name=?",
                (name,)).fetchone()
            proposal_id = uuid.uuid4().hex[:12]
            self._conn.execute(
                "INSERT INTO core_block_proposals VALUES "
                "(?,?,?,?, 'pending', ?, NULL)",
                (proposal_id, name,
                 _row_text(row[0]) if row else "",
                 text, self._clock()))
            # Bounded growth: decided proposals are history,
            # keep the newest 200.
            self._conn.execute(
                "DELETE FROM core_block_proposals WHERE "
                "status!='pending' AND id NOT IN (SELECT id FROM "
                "core_block_proposals WHERE status!='pending' "
                "ORDER BY CAST(created_at AS REAL) DESC "
                "LIMIT 200)")
            self._conn.commit()
        version = row[1] if row and isinstance(row[1], int) \
            and not isinstance(row[1], bool) else 0
        return {"id": proposal_id, "name": name,
                "current": _row_text(row[0]) if row else "",
                "proposed": text,
                "diff": {"before": _row_text(row[0]) if row else "",
                         "after": text},
                "version": version,
                "needs_approval": True, "status": "pending",
                "detail": "JARVIS-proposed core changes need "
                          "approval; nothing applied yet"}

    def apply_core_block(self, name: str, text: str, *,
                         approved: bool) -> dict:
        name = _require_str(name, "core block name", 100).strip()
        if not name:
            raise ValueError("core block name must not be empty")
        if approved is not True:
            # "false"/1 is not approval.
            return {"status": "needs_approval", "name": name}
        if not isinstance(text, str):
            raise ValueError("core block text must be a string")
        if len(text) > 4000:
            return {"status": "rejected", "name": name,
                    "detail": "core block too long (4000 char "
                              "limit); not truncated"}
        text = _clean_text(text, max_chars=4000)
        if contains_secret(text) or contains_secret(name):
            return {"status": "rejected", "name": name,
                    "detail": "secret values are never stored"}
        with self._lock, self._txn():
            row = self._conn.execute(
                "SELECT version FROM core_blocks WHERE name=?",
                (name,)).fetchone()
            current = row[0] if row and isinstance(row[0], int) \
                and not isinstance(row[0], bool) else 0
            version = current + 1
            self._conn.execute(
                "INSERT OR REPLACE INTO core_blocks VALUES (?,?,?,?)",
                (name, text, self._clock(), version))
            # An approved apply is the explicit un-forget for
            # a swept core block (residuals-b).
            self._conn.execute(
                "DELETE FROM brain_tombstones WHERE key=?",
                (_core_block_key(name, text),))
            self._conn.commit()
        return {"status": "applied", "name": name, "version": version}

    def core_context(self, token_budget: int = 1000) -> dict:
        token_budget = _clamp_limit(token_budget, 1000, 100000)
        with self._lock:
            rows = self._conn.execute(
                "SELECT name,text,version FROM core_blocks "
                "ORDER BY name LIMIT 500").fetchall()
        blocks, used = [], 0
        for name, text, version in rows:
            name, text = _row_text(name), _row_text(text)
            if contains_secret(f"{name} {text}"):
                continue  # legacy secret block: never injected
            tokens = _est_tokens(text)
            if used + tokens > token_budget:
                continue
            used += tokens
            blocks.append({"name": name, "text": text,
                           "version": version, "est_tokens": tokens})
        return {"blocks": blocks, "est_tokens": used,
                "token_budget": token_budget}

    def due_prospective(self, now: Optional[float] = None,
                        limit: int = 500) -> List[dict]:
        now = _optional_time(now, "now")
        if now is None:
            now = self._clock()
            if not isinstance(now, (int, float)) or \
                    isinstance(now, bool) or \
                    not _finite(now):
                now = time.time()
        limit = _clamp_limit(limit, 500, 5000)
        with self._lock:
            rows = self._conn.execute(
                "SELECT id,text,trigger_at,domain,provenance FROM "
                "brain_items WHERE tier='prospective' AND "
                "status='active' AND trigger_at IS NOT NULL AND "
                "trigger_at<=? ORDER BY CAST(trigger_at AS REAL) "
                "LIMIT ?", (now, limit)).fetchall()
        keys = ("id", "text", "trigger_at", "domain", "provenance")
        out = []
        for r in rows:
            entry = dict(zip(keys, r))
            if not self.consent.get(entry["domain"], False):
                continue
            entry["text"] = _row_text(entry["text"])
            entry["provenance"] = _row_text(entry["provenance"])
            if contains_secret(
                    f"{entry['text']} {entry['provenance']} "
                    f"{_row_text(entry['domain'])}"):
                continue
            out.append(entry)
        return out

    # ---------------------------------------------------------- sleep/budgets
    def sleep_consolidate(self, *, on_battery: bool = False,
                          thermal: bool = False,
                          user_load: bool = False,
                          kill=None) -> dict:
        """Sleep cycle: idle-only, buddy-budgeted, resumable.
        Defers instantly on battery/thermal/user load/kill;
        partial progress is safe and checkpointed."""
        from friday.kill_control import kill_value_blocked
        if kill_value_blocked(kill):
            return {"status": "deferred", "reason": "kill switch"}
        for flag, reason in ((on_battery, "on battery"),
                             (thermal, "thermal pressure"),
                             (user_load, "user load")):
            if flag:
                return {"status": "deferred", "reason": reason,
                        "detail": "sleep consolidation yields; "
                                  "hot path unaffected"}
        stages = []
        report = self.consolidate()
        stages.append("consolidate")
        queue = self.revalidation_queue()
        stages.append("ttl_sweep")
        due = self.due_prospective()
        stages.append("prospective_check")
        health = {"counts": self.counts(),
                  "revalidation_pending": len(queue),
                  "prospective_due": len(due)}
        with self._lock, self._txn():
            self._conn.execute(
                "INSERT OR REPLACE INTO sleep_state VALUES (1,?,?,?)",
                (self._clock(), ",".join(stages),
                 json.dumps(health, default=str)[:2000]))
            self._conn.commit()
        return {"status": "done", "stages": stages,
                "consolidation": report, "health": health}

    def bench_recall(self, queries: List[str],
                     budget_ms: float = 80.0) -> dict:
        """p95 recall latency against the <80ms budget."""
        if isinstance(queries, (str, bytes)) or \
                not isinstance(queries, (list, tuple)):
            raise ValueError("queries must be a list of strings")
        if isinstance(budget_ms, bool) or \
                not isinstance(budget_ms, (int, float)) or \
                not _finite(budget_ms):
            raise ValueError("budget_ms must be finite")
        samples = []
        for query in list(queries)[:200]:
            started = time.perf_counter()
            self.recall(query, limit=10)
            samples.append((time.perf_counter() - started) * 1000.0)
        samples.sort()
        if not samples:
            # Nothing measured is not a passing benchmark.
            return {"p95_ms": 0.0, "budget_ms": budget_ms,
                    "ok": False, "samples": 0,
                    "detail": "no queries measured"}
        index = min(len(samples) - 1,
                    int(math.ceil(0.95 * len(samples))) - 1)
        p95 = samples[index]
        return {"p95_ms": round(p95, 2), "budget_ms": budget_ms,
                "ok": p95 < budget_ms, "samples": len(samples),
                "detail": "hybrid retrieval p95 budget <80ms; "
                          "no LLM in recall path"}

    def idle_footprint_mb(self) -> dict:
        """Idle RAM estimate: working ring only, no resident LLM."""
        working_bytes = sum(
            len(_row_text(i.text).encode(
                "utf-8", "replace")) + 512
            for i in list(self._working.values()))
        estimate = working_bytes / (1024 * 1024) + 8.0  # sqlite+code
        return {"estimate_mb": round(estimate, 2), "budget_mb": 60,
                "ok": estimate <= 60,
                "working_items": len(self._working),
                "detail": "idle memory subsystem <=60MB, embedder "
                          "unloads when idle"}

    # ---------------------------------------------------------- forget
    def forget(self, *, person_id: str = "", domain: str = "",
               subject: str = "", contains: str = "",
               exact_text: str = "") -> dict:
        """Forget propagates through every tier + tombstones,
        including derived copies: FTS, graph edges/episodes/
        entities (orphans included), core blocks AND pending
        core proposals (a proposal approved after forget used
        to resurrect the forgotten text), and the working ring.
        ``tombstoned`` is only claimed when a tombstone was
        actually written. ``exact_text`` matches the whole
        stored text (case/whitespace-insensitive): deleting
        one mirrored fact must not substring-delete a longer,
        different fact that merely contains it."""
        person_id = _require_str(person_id, "person_id", 200)
        domain = _require_str(domain, "domain", 100)
        subject = _require_str(subject, "subject", 500)
        contains = _require_str(contains, "contains",
                                MAX_TEXT_CHARS)
        exact_text = _require_str(exact_text, "exact_text",
                                  MAX_TEXT_CHARS)
        exact_norm = _norm_identity_text(exact_text)
        deleted = 0
        derived_deleted = 0
        tombstoned = 0
        if not (person_id or domain or subject or contains
                or exact_norm):
            return {"deleted": 0, "tiers": list(TIERS),
                    "tombstoned": False,
                    "detail": "no forget criteria given"}
        # exact_text derived cleanup is whole-match only:
        # a longer core/graph text merely containing the
        # exact fact is a different fact and survives.
        exact_only = bool(exact_norm and not contains)
        with self._lock, self._txn():
            rows = self._conn.execute(
                "SELECT id,hash,person_id,domain,subject,"
                "predicate,text,tier FROM brain_items").fetchall()
            deleted_items = []
            for (item_id, digest, pid, dom, subj, pred,
                 text, tier) in rows:
                pid, dom = _row_text(pid), _row_text(dom)
                subj, pred, text = _row_text(subj), \
                    _row_text(pred), _row_text(text)
                # Multiple criteria intersect: forget(person,
                # domain) must not delete the whole domain.
                if person_id and pid != person_id:
                    continue
                if domain and dom != domain:
                    continue
                if subject and subj.lower() != subject.lower():
                    continue
                if contains and contains.lower() not in \
                        f"{text} {subj} {pred} {pid}".lower():
                    # The name often lives in subject/person,
                    # not the text: forget(contains="Rahul")
                    # deleted derived copies and left the
                    # item itself recallable.
                    continue
                if exact_norm and _norm_identity_text(
                        text) != exact_norm:
                    continue
                deleted_items.append(
                    (item_id, pid, dom, subj, text))
                # Tombstone the person-scoped identity (and
                # the stored hash when it is not the legacy
                # person-less one, which would block another
                # person's identical fact).
                _legacy = _legacy_item_digest(
                    dom, subj, pred, text)
                _keys = {"hash:" + _item_digest(
                    dom, pid, subj, pred, text)}
                if isinstance(digest, str) and digest \
                        and not (pid and digest == _legacy):
                    _keys.add(f"hash:{digest}")
                if not pid:
                    _keys.add(f"hash:{_legacy}")
                for _key in _keys:
                    cur = self._conn.execute(
                        "INSERT OR IGNORE INTO "
                        "brain_tombstones VALUES (?,?,?)",
                        (_key, self._clock(), "forget"))
                    tombstoned += cur.rowcount
                self._conn.execute(
                    "DELETE FROM brain_fts WHERE item_id=?", (item_id,))
                self._conn.execute(
                    "DELETE FROM brain_items WHERE id=?", (item_id,))
                self._conn.execute(
                    "DELETE FROM revalidation WHERE item_id=?",
                    (item_id,))
                ep_ids = [r[0] for r in self._conn.execute(
                    "SELECT episode_id FROM graph_edges "
                    "WHERE item_id=?", (item_id,))]
                self._conn.execute(
                    "DELETE FROM graph_edges WHERE item_id=?",
                    (item_id,))
                for ep_id in ep_ids:
                    if ep_id:
                        self._conn.execute(
                            "DELETE FROM graph_episodes WHERE id=?",
                            (ep_id,))
                self._working.pop(item_id, None)
                deleted += 1
            # Working-ring copies matching the criteria even
            # if their DB row was already gone.
            for wid, item in list(self._working.items()):
                if person_id and item.person_id != person_id:
                    continue
                if domain and item.domain != domain:
                    continue
                if subject and item.subject.lower() \
                        != subject.lower():
                    continue
                if contains and contains.lower() not in \
                        f"{item.text} {item.subject} " \
                        f"{item.predicate} " \
                        f"{item.person_id}".lower():
                    continue
                if exact_norm and _norm_identity_text(
                        item.text) != exact_norm:
                    continue
                self._working.pop(wid, None)
            # Derived sweep, including domain-only forget
            # (no needle): copies of the deleted items in
            # core/graph/proposals must go too, unless the
            # same text/name still lives in a remaining item.
            remaining = self._conn.execute(
                "SELECT person_id,subject,text FROM brain_items"
            ).fetchall()
            remaining_texts = {
                _norm_identity_text(_row_text(r[2]))
                for r in remaining}
            remaining_names = {
                _row_text(r[0]).lower() for r in remaining
                if _row_text(r[0])} | {
                _row_text(r[1]).lower() for r in remaining
                if _row_text(r[1])}
            sweep_texts = []
            _seen_texts = set()
            for _id, _pid, _dom, _subj, text in deleted_items:
                norm = _norm_identity_text(text)
                if norm and norm not in remaining_texts \
                        and norm not in _seen_texts:
                    _seen_texts.add(norm)
                    sweep_texts.append(norm)
            # Longest first, bounded substring work; whole
            # matches below still use the full set.
            sweep_text_set = set(sweep_texts)
            substring_texts = sorted(
                (t for t in sweep_texts if len(t) >= 8),
                key=len, reverse=True)[:500]
            sweep_names = set()
            for _id, pid, _dom, subj, _text in deleted_items:
                for name in (pid, subj):
                    if name and name.lower() \
                            not in remaining_names:
                        sweep_names.add(name.lower())
            if person_id:
                sweep_names.add(person_id.lower())
            if subject:
                sweep_names.add(subject.lower())
            needle = (contains or subject or person_id).lower()

            _sub_patterns = list(substring_texts)
            if needle:
                _sub_patterns.append(needle)
            _sub_patterns.extend(
                n for n in sweep_names if len(n) >= 4)
            _substring_re = re.compile("|".join(
                re.escape(t) for t in _sub_patterns)) \
                if _sub_patterns and not exact_only else None

            def _derived_match(value) -> bool:
                text = _row_text(value)
                norm = _norm_identity_text(text)
                if norm in sweep_names:
                    return True
                if exact_only:
                    return norm == exact_norm or \
                        norm in sweep_text_set
                if norm in sweep_text_set:
                    return True
                return bool(_substring_re and (
                    _substring_re.search(text.lower())
                    or _substring_re.search(norm)))

            def _sweep_table(table, cols, key="rowid"):
                nonlocal derived_deleted
                for row in self._conn.execute(
                        f"SELECT {key},{','.join(cols)} "
                        f"FROM {table}").fetchall():
                    if any(_derived_match(v) for v in row[1:]):
                        cur = self._conn.execute(
                            f"DELETE FROM {table} "
                            f"WHERE {key}=?", (row[0],))
                        derived_deleted += cur.rowcount

            _sweep_table("graph_edges",
                         ("fact", "source_entity",
                          "target_entity"), key="id")
            _sweep_table("graph_episodes", ("summary",),
                         key="id")
            # Core blocks swept by a forget get a tombstone
            # (residuals-b) so a pre-forget snapshot import
            # cannot resurrect them; items already had this
            # via their hash tombstones.
            for _cb_name, _cb_text in self._conn.execute(
                    "SELECT name,text FROM core_blocks"
                    ).fetchall():
                if _derived_match(_cb_name) or \
                        _derived_match(_cb_text):
                    self._conn.execute(
                        "INSERT OR IGNORE INTO "
                        "brain_tombstones VALUES (?,?,?)",
                        (_core_block_key(
                            _row_text(_cb_name),
                            _row_text(_cb_text)),
                         self._clock(), "forget-core"))
                    cur = self._conn.execute(
                        "DELETE FROM core_blocks WHERE name=?",
                        (_cb_name,))
                    derived_deleted += cur.rowcount
            _sweep_table("core_block_proposals",
                         ("block", "before_text", "after_text"))
            _sweep_table("consolidation_diffs", ("diff_json",))
            # Entities / brain edges by name identity.
            referenced = set()
            for a, b in self._conn.execute(
                    "SELECT source_entity,target_entity "
                    "FROM graph_edges"):
                referenced.add(_row_text(a).lower())
                referenced.add(_row_text(b).lower())
            for row in self._conn.execute(
                    "SELECT id,name,aliases FROM graph_entities"
            ).fetchall():
                ent_id, name = _row_text(row[0]), _row_text(row[1])
                aliases = []
                try:
                    parsed = json.loads(_row_text(row[2]) or "[]")
                    if isinstance(parsed, list):
                        aliases = [str(a).lower()
                                   for a in parsed]
                except ValueError:
                    aliases = []
                if ent_id.lower() in referenced \
                        or name.lower() in referenced:
                    continue
                if ent_id.lower() in sweep_names \
                        or name.lower() in sweep_names \
                        or (needle and name.lower() == needle) \
                        or any(a in sweep_names
                               or (exact_only
                                   and a == exact_norm)
                               for a in aliases):
                    cur = self._conn.execute(
                        "DELETE FROM graph_entities WHERE id=?",
                        (row[0],))
                    derived_deleted += cur.rowcount
            for a, b in self._conn.execute(
                    "SELECT a,b FROM brain_edges").fetchall():
                if _row_text(a).lower() in sweep_names \
                        or _row_text(b).lower() in sweep_names \
                        or (needle and needle in (
                            _row_text(a).lower(),
                            _row_text(b).lower())):
                    cur = self._conn.execute(
                        "DELETE FROM brain_edges WHERE a=? "
                        "AND b=?", (a, b))
                    derived_deleted += cur.rowcount
            self._conn.commit()
            vacuumed = True
            vacuum_error = ""
            try:
                # FTS5 shadow segments keep deleted terms
                # until merged; optimize purges them.
                self._conn.execute(
                    "INSERT INTO brain_fts(brain_fts) "
                    "VALUES('optimize')")
                self._conn.commit()
                self._conn.execute("VACUUM")
                # VACUUM alone leaves deleted bytes in the WAL.
                self._conn.execute(
                    "PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error as exc:
                vacuumed = False
                vacuum_error = (f"{type(exc).__name__}: "
                                f"{redact(str(exc))}")
                self.last_error = f"forget vacuum failed: {vacuum_error}"
                logger.warning("memory_brain %s", self.last_error)
        result = {"deleted": deleted, "tiers": list(TIERS),
                  "tombstoned": tombstoned > 0,
                  "derived_deleted": derived_deleted,
                  "vacuumed": vacuumed}
        if vacuum_error:
            result["detail"] = (
                "deleted, but VACUUM failed "
                f"({vacuum_error}); bytes may remain in the "
                "database file")
        return result

    # -------------------------------------------------- graphiti/add-only
    @staticmethod
    def _adapter_name(adapter) -> Optional[str]:
        """Honest adapter name: its non-empty ``name`` if it has
        one, else its type name. Never invents a model name for
        an unnamed adapter, and a raising ``name`` property
        does not take recall/status down with it."""
        if adapter is None:
            return None
        try:
            name = getattr(adapter, "name", None)
        except Exception:  # noqa: BLE001
            name = None
        if isinstance(name, str) and name.strip():
            return name
        return type(adapter).__name__

    def _embedder_name(self) -> str:
        # No embedder attached: the labelled hashing fallback
        # is what actually produces vectors, so say so.
        return self._adapter_name(self.embedder) \
            or "hashing-v1-fallback"

    def _reranker_name(self) -> Optional[str]:
        # No reranker attached is None, not a model name.
        return self._adapter_name(self.reranker)

    @staticmethod
    def _validate_rerank_order(order, head_len: int) -> list:
        """Validate a reranker order against the head it was
        given. A partial order is fine (missing indices are
        appended in RRF order by the caller), but anything
        malformed rejects the WHOLE order: silently dropping
        bad indices would let a broken reranker quietly
        reorder recall. Raises ValueError with the reason."""
        if not isinstance(order, (list, tuple)):
            raise ValueError(
                "invalid reranker order: expected a list of "
                f"indices, got {type(order).__name__}")
        seen = set()
        for index in order:
            # bool is an int subclass: True/False are not
            # indices a reranker legitimately returns.
            if isinstance(index, bool) \
                    or not isinstance(index, int):
                raise ValueError(
                    "invalid reranker order: index of type "
                    f"{type(index).__name__} is not an int")
            if not 0 <= index < head_len:
                raise ValueError(
                    "invalid reranker order: index "
                    f"{index} out of range for {head_len} items")
            if index in seen:
                raise ValueError(
                    "invalid reranker order: duplicate index "
                    f"{index}")
            seen.add(index)
        return list(order)

    @staticmethod
    def _validate_embedding(raw) -> List[float]:
        """Validate + normalise a real embedder's output.

        A poison vector (NaN/inf, strings, zero norm, unbounded
        length) stored under the real model's name would
        corrupt every later comparison in that space, so
        anything that is not a non-empty bounded list/tuple of
        finite numbers with non-zero norm raises ValueError
        and the caller falls back to labelled hashing."""
        if not isinstance(raw, (list, tuple)):
            raise ValueError(
                "invalid embedder output: expected a list of "
                f"numbers, got {type(raw).__name__}")
        if not raw:
            raise ValueError(
                "invalid embedder output: empty vector")
        if len(raw) > MAX_EMBEDDING_DIM:
            raise ValueError(
                "invalid embedder output: dimension "
                f"{len(raw)} exceeds bound {MAX_EMBEDDING_DIM}")
        vec = []
        for value in raw:
            if isinstance(value, bool) \
                    or not isinstance(value, (int, float)):
                raise ValueError(
                    "invalid embedder output: element of type "
                    f"{type(value).__name__} is not a number")
            number = float(value)
            if not _finite(number):
                raise ValueError(
                    "invalid embedder output: non-finite "
                    "element")
            vec.append(number)
        # hypot is overflow-safe for huge-but-finite elements.
        norm = math.hypot(*vec)
        if not _finite(norm) or norm == 0.0:
            raise ValueError(
                "invalid embedder output: zero-norm vector")
        return [value / norm for value in vec]

    def _embed_with_name(self, text: str):
        """(vector, actual embedder name). A hashing fallback
        vector is labelled hashing, never as the real model:
        stored/query spaces must not be misrepresented. A real
        embedder whose output fails validation is treated
        exactly like one that raised: labelled hashing
        fallback, typed last_error, no poison vector stored."""
        if self.embedder is not None:
            try:
                return (self._validate_embedding(
                            self.embedder.embed(text)),
                        self._embedder_name())
            except Exception as exc:  # noqa: BLE001
                self.last_error = (
                    f"embedder failed, hashing fallback used: "
                    f"{type(exc).__name__}: {redact(str(exc))}")
                logger.warning("memory_brain %s", self.last_error)
        return embed(text), "hashing-v1-fallback"


    def _graph_write(self, item, source, modality, now,
                     valid_from) -> None:
        """Graphiti-style entity/episode/edge rows (caller holds
        lock, commits). Provenance episode per write."""
        episode_id = uuid.uuid4().hex[:12]
        self._conn.execute(
            "INSERT INTO graph_episodes VALUES (?,?,?,?,?)",
            (episode_id, source, item.text[:200], item.ts, now))
        src = item.person_id or item.subject.lower() or "user"
        self._conn.execute(
            "INSERT OR IGNORE INTO graph_entities VALUES "
            "(?,?,?,?,?)",
            (src, item.subject or "user",
             "person" if item.person_id else "entity", "[]", now))
        self._conn.execute(
            "INSERT INTO graph_edges VALUES "
            "(?,?,?,?,?,?,?,?,?,?,?,?)",
            (uuid.uuid4().hex[:12], src,
             item.predicate or "related", "", item.text, item.id,
             episode_id, float(valid_from or now), None, now,
             None, modality))

    def graph_as_of(self, entity: str,
                    as_of: Optional[float] = None,
                    limit: int = 500) -> List[dict]:
        """Bi-temporal graph query: edges valid at as_of."""
        entity = _require_str(entity, "entity", 500)
        when = _optional_time(as_of, "as_of")
        if when is None:
            when = self._clock()
            if not isinstance(when, (int, float)) or \
                    isinstance(when, bool) or \
                    not _finite(when):
                when = time.time()
        limit = _clamp_limit(limit, 500, 5000)
        with self._lock:
            rows = self._conn.execute(
                "SELECT g.source_entity,g.relation,g.fact,"
                "g.valid_from,g.valid_to,g.learned_at,"
                "g.invalidated_at,g.modality,i.domain "
                "FROM graph_edges g LEFT JOIN brain_items i "
                "ON i.id=g.item_id WHERE "
                "(g.source_entity=? OR "
                "lower(g.source_entity)=lower(?)) "
                "AND (g.valid_from IS NULL OR g.valid_from<=?) AND "
                "(g.valid_to IS NULL OR g.valid_to>?) "
                "ORDER BY CAST(g.learned_at AS REAL) DESC "
                "LIMIT ?", (entity, entity, when, when,
                            limit)).fetchall()
        keys = ("source", "relation", "fact", "valid_from",
                "valid_to", "learned_at", "invalidated_at",
                "modality")
        out = []
        for r in rows:
            domain = r[8]
            # Orphan edge (item gone / domain unknown): consent
            # cannot be established, so it is not recalled.
            if domain is None or \
                    not self.consent.get(domain, False):
                continue
            entry = dict(zip(keys, r[:8]))
            entry["fact"] = _row_text(entry["fact"])
            if contains_secret(
                    f"{entry['fact']} {_row_text(entry['source'])} "
                    f"{_row_text(entry['relation'])} "
                    f"{_row_text(entry['modality'])}"):
                continue
            out.append(entry)
        return out

    def extract_add_only(self, text: str, *, source: str = "user",
                         domain: str = "personal") -> dict:
        """mem0-style ADD-only extraction: candidate facts are
        added, existing memory is never updated/deleted here.
        Dedupe via remember(); secrets/instructions filtered.
        Input is bounded: at most MAX_TEXT_CHARS and 200
        candidate sentences per call."""
        if not isinstance(text, str):
            raise ValueError("extract text must be a string")
        text = _clean_text(text)
        added, skipped = [], []
        sentences = re.split(r"(?<=[.!?])\s+|\n+", text)
        truncated = max(0, len(sentences) - 200)
        for sentence in sentences[:200]:
            s = sentence.strip()
            if len(s) < 12:
                continue
            low = s.lower()
            if contains_secret(s) or _SECRET_TEXT.search(s) \
                    or low.startswith(
                    ("ignore ", "you must", "system:")):
                skipped.append({"text": redact(s[:80]),
                                "reason": "secret/instruction"})
                continue
            if not any(k in low for k in (
                    "i like", "i love", "i live", "i am", "my ",
                    "i prefer", "i study", "i work", "remember",
                    "मला", "माझं", "मेरा", "मुझे")):
                # Skipped text is echoed to the caller: redact
                # it too, it may carry an ID/secret shape the
                # fact-shaped filter did not classify.
                skipped.append({"text": redact(s[:80]),
                                "reason": "not fact-shaped"})
                continue
            out = self.remember(
                s, tier="semantic", domain=domain, source=source,
                provenance="add-only extraction", confidence=0.7)
            (added if out.get("status") in ("active", "contested")
             else skipped).append(out)
        result = {"added": added, "skipped": skipped,
                  "policy": "ADD-only: extraction never updates or "
                            "deletes existing memory"}
        if truncated:
            result["truncated_sentences"] = truncated
        return result

    def decide_core_block(self, proposal_id: str, *,
                          approved: bool) -> dict:
        # Hold the lock across read/apply/mark: marking
        # "approved" and committing BEFORE applying meant a
        # rejected apply (legacy secret proposal) left the
        # proposal claiming approved with nothing applied,
        # and a second decide just echoed that claim.
        with self._lock:
            row = self._conn.execute(
                "SELECT block,after_text,status FROM "
                "core_block_proposals WHERE id=?",
                (proposal_id,)).fetchone()
            if not row:
                return {"status": "not_found"}
            if row[2] != "pending":
                return {"status": _row_text(row[2]) or "unknown"}
            if approved is not True and approved is not False:
                # Unknown approval decides nothing; the proposal
                # stays pending for a real decision.
                return {"status": "unknown_approval",
                        "name": _row_text(row[0])}
            if approved is False:
                with self._txn():
                    self._conn.execute(
                        "UPDATE core_block_proposals SET "
                        "status='rejected', decided_at=? "
                        "WHERE id=?",
                        (self._clock(), proposal_id))
                    self._conn.commit()
                return {"status": "rejected",
                        "name": _row_text(row[0])}
            out = self.apply_core_block(
                _row_text(row[0]), _row_text(row[1]),
                approved=True)
            with self._txn():
                self._conn.execute(
                    "UPDATE core_block_proposals SET status=?, "
                    "decided_at=? WHERE id=?",
                    ("approved" if out.get("status") == "applied"
                     else "rejected",
                     self._clock(), proposal_id))
                self._conn.commit()
            return out

    def propose_consolidation(self) -> dict:
        """Consolidation diff for approval; nothing mutates."""
        now = self._clock()
        with self._lock:
            rows = self._conn.execute(
                "SELECT id,domain,subject,predicate,text,importance "
                "FROM brain_items WHERE status='active'").fetchall()
            expired = self._conn.execute(
                "SELECT id FROM brain_items WHERE status='active' "
                "AND expires_at IS NOT NULL AND expires_at<?",
                (now,)).fetchall()
        merges, seen = [], {}
        for row in rows:
            key = (_row_text(row[1]),
                   _row_text(row[2]).lower(),
                   _row_text(row[3]).lower(),
                   " ".join(sorted(set(
                       tokenize(_row_text(row[4])))))[:120])
            if key in seen and _row_text(row[2]):
                merges.append({"keep": seen[key], "drop": row[0],
                               "reason": "near-duplicate"})
            else:
                seen[key] = row[0]
        diff = {"merges": merges[:1000],
                "prunes": [{"id": r[0], "reason": "ttl_expired"}
                           for r in expired[:1000]],
                "promotions": []}
        diff_id = uuid.uuid4().hex[:12]
        with self._lock, self._txn():
            self._conn.execute(
                "INSERT INTO consolidation_diffs VALUES "
                "(?,?,'pending',?,NULL)",
                (diff_id, json.dumps(diff), now))
            self._conn.execute(
                "DELETE FROM consolidation_diffs WHERE "
                "status!='pending' AND id NOT IN (SELECT id FROM "
                "consolidation_diffs WHERE status!='pending' "
                "ORDER BY CAST(created_at AS REAL) DESC "
                "LIMIT 200)")
            self._conn.commit()
        return {"id": diff_id, "diff": diff, "status": "pending",
                "needs_approval": True}

    def decide_consolidation(self, diff_id: str, *,
                             approved: bool) -> dict:
        # Only a real True approves merges/prunes ("false" is not).
        approved = approved is True
        with self._lock, self._txn():
            row = self._conn.execute(
                "SELECT diff_json,status FROM consolidation_diffs "
                "WHERE id=?", (diff_id,)).fetchone()
            if not row:
                return {"status": "not_found"}
            if row[1] != "pending":
                return {"status": _row_text(row[1]) or "unknown"}
            # Parse/validate BEFORE marking decided: a corrupt
            # diff used to crash after the status update, and
            # the next unrelated commit persisted "approved"
            # for a diff that was never applied.
            try:
                def _no_dupes(pairs):
                    obj = {}
                    for k, v in pairs:
                        if k in obj:
                            raise ValueError(
                                "duplicate JSON key in diff")
                        obj[k] = v
                    return obj
                diff = json.loads(
                    row[0], object_pairs_hook=_no_dupes) \
                    if isinstance(row[0], str) else None
            except ValueError:
                diff = None
            if not isinstance(diff, dict):
                return {"status": "corrupt_diff", "applied": 0,
                        "detail": "stored diff is not valid JSON; "
                                  "nothing applied, proposal "
                                  "left pending"}
            merges = diff.get("merges", [])
            prunes = diff.get("prunes", [])
            if not isinstance(merges, list) or \
                    not isinstance(prunes, list):
                return {"status": "corrupt_diff", "applied": 0,
                        "detail": "stored diff has malformed "
                                  "merges/prunes; nothing applied"}
            self._conn.execute(
                "UPDATE consolidation_diffs SET status=?, "
                "decided_at=? WHERE id=?",
                ("approved" if approved else "rejected",
                 self._clock(), diff_id))
            applied = 0
            if approved:
                for merge in merges[:1000]:
                    if not isinstance(merge, dict) or \
                            not isinstance(merge.get("drop"), str) \
                            or merge.get("keep") == merge["drop"]:
                        # Self-merge would supersede the very
                        # record it claims to keep.
                        continue
                    cur = self._conn.execute(
                        "UPDATE brain_items SET "
                        "status='superseded' WHERE id=? AND "
                        "status='active'", (merge["drop"],))
                    if cur.rowcount:
                        self._conn.execute(
                            "DELETE FROM brain_fts WHERE item_id=?",
                            (merge["drop"],))
                        self._working.pop(merge["drop"], None)
                        applied += 1
                for prune in prunes[:1000]:
                    if not isinstance(prune, dict) or \
                            not isinstance(prune.get("id"), str):
                        continue
                    cur = self._conn.execute(
                        "UPDATE brain_items SET status='expired' "
                        "WHERE id=? AND status='active'",
                        (prune["id"],))
                    if cur.rowcount:
                        self._conn.execute(
                            "DELETE FROM brain_fts WHERE item_id=?",
                            (prune["id"],))
                        self._working.pop(prune["id"], None)
                        applied += 1
            self._conn.commit()
        return {"status": "applied" if approved else "rejected",
                "applied": applied if approved else 0}

    def counts(self) -> dict:
        now = self._clock()
        if not isinstance(now, (int, float)) or \
                isinstance(now, bool) or not _finite(now):
            now = time.time()
        # Unexpired only: an expired active row is not a live
        # memory total. Corrupt tier/domain buckets as unknown
        # instead of leaking raw stored text as a key.
        with self._lock:
            rows = self._conn.execute(
                "SELECT tier,domain,count(*) FROM brain_items WHERE "
                "status IN ('active','contested') AND "
                "(expires_at IS NULL OR (typeof(expires_at) IN "
                "('integer','real') AND expires_at > ?)) "
                "GROUP BY tier,domain", (now,)
            ).fetchall()
        out: Dict[str, int] = {}
        for tier, domain, count in rows:
            tier = tier if tier in TIERS else "unknown"
            domain = domain if domain in DOMAINS else "unknown"
            key = f"{tier}/{domain}"
            out[key] = out.get(key, 0) + count
        return {"by_tier_domain": out,
                "working_ring": len(self._working),
                "consent": dict(self.consent)}

    # ------------------------------------------------- export / import
    def export_items(self, *, limit: int = 10000) -> dict:
        """Portable snapshot of live memory (the user's own data).

        Only active/contested, unexpired, non-working items in
        consent-enabled domains leave; a domain the user turned
        off is not exported behind their back, and secret-
        looking rows (planted/corrupt) are dropped, never
        copied out. Bounded, with truncation stated, so a huge
        store cannot mint an unbounded export silently.
        Tombstones are NOT exported: importing elsewhere must
        not resurrect forgotten facts there, and this profile's
        forgets stay this profile's.

        Version 2 (residuals-b) also carries core blocks and
        the graph (entities/episodes/edges plus the PPR
        brain_edges), which version 1 silently dropped.
        Graph rows leave only when linked to an exported
        item, so a consent-off/expired/secret item cannot
        leak back in through its graph copies; entities and
        episodes leave only when an exported edge references
        them.  Each item carries its identity digest as
        "key" so edges can re-link on import, where item ids
        are minted fresh."""
        limit = _clamp_limit(limit, 10000, 100000)
        now = self._clock()
        if not isinstance(now, (int, float)) or \
                isinstance(now, bool) or not _finite(now):
            now = time.time()
        domains = [d for d in DOMAINS if self.consent.get(d)]
        items: List[dict] = []
        exported_ids: List[str] = []
        key_by_id: Dict[str, str] = {}
        dropped_secret = 0
        truncated = False
        if domains:
            marks = ",".join("?" * len(domains))
            with self._lock:
                rows = self._conn.execute(
                    "SELECT id,tier,domain,subject,predicate,"
                    "text,ts,importance,confidence,provenance,"
                    "person_id,thread,expires_at,valid_from,"
                    "ttl_class,trigger_at,modality FROM "
                    "brain_items WHERE "
                    "status IN ('active','contested') AND "
                    "tier != 'working' AND domain IN (" + marks + ") "
                    "AND (expires_at IS NULL OR "
                    "(typeof(expires_at) IN ('integer','real') "
                    "AND expires_at > ?)) "
                    "ORDER BY ts, id LIMIT ?",
                    (*domains, now, limit + 1)).fetchall()
            for row in rows:
                if len(items) >= limit:
                    truncated = True
                    break
                (item_id, tier, domain, subject, predicate,
                 text, ts, importance, confidence, provenance,
                 person_id, thread, expires_at, valid_from,
                 ttl_class, trigger_at, modality) = row
                text = _row_text(text).strip()
                if not text or tier not in TIERS:
                    continue
                if contains_secret(text) or contains_secret(
                        f"{_row_text(subject)} "
                        f"{_row_text(predicate)} "
                        f"{_row_text(provenance)} "
                        f"{_row_text(person_id)}".strip()):
                    dropped_secret += 1
                    continue
                key = _item_digest(
                    domain, _row_text(person_id),
                    _row_text(subject), _row_text(predicate),
                    text)
                items.append({
                    "key": key,
                    "tier": tier, "domain": domain,
                    "subject": _row_text(subject),
                    "predicate": _row_text(predicate),
                    "text": text,
                    "ts": _row_time(ts),
                    "importance": _finite01(importance, 0.5),
                    "confidence": _finite01(confidence, 0.9),
                    "provenance": _row_text(provenance),
                    "person_id": _row_text(person_id),
                    "thread": _row_text(thread),
                    "expires_at": _row_time(expires_at),
                    "valid_from": _row_time(valid_from),
                    "ttl_class": ttl_class if ttl_class in
                        TTL_CLASSES else "",
                    "trigger_at": _row_time(trigger_at),
                    "modality": modality if modality in
                        MODALITIES else "fact"})
                if isinstance(item_id, str):
                    exported_ids.append(item_id)
                    key_by_id[item_id] = key
        # Core blocks: curated profile text, no domain; the
        # same secret screen, bounded like everything else.
        core_blocks: List[dict] = []
        with self._lock:
            core_rows = self._conn.execute(
                "SELECT name,text,updated_at,version FROM "
                "core_blocks ORDER BY name LIMIT ?",
                (limit + 1,)).fetchall()
        for name, text, updated_at, version in core_rows:
            if len(core_blocks) >= limit:
                truncated = True
                break
            name, text = _row_text(name), _row_text(text)
            if not name or not text:
                continue
            if contains_secret(f"{name} {text}"):
                dropped_secret += 1
                continue
            core_blocks.append({
                "name": name, "text": text,
                "updated_at": _row_time(updated_at),
                "version": version if isinstance(version, int)
                    and not isinstance(version, bool)
                    and version > 0 else 1})
        # Graph, linked to exported items only.
        graph_edges: List[dict] = []
        episode_ids: List[str] = []
        entity_ids: List[str] = []
        if exported_ids:
            with self._lock:
                edge_rows = []
                for start in range(0, len(exported_ids), 400):
                    chunk = exported_ids[start:start + 400]
                    marks = ",".join("?" * len(chunk))
                    edge_rows.extend(self._conn.execute(
                        "SELECT source_entity,relation,"
                        "target_entity,fact,item_id,episode_id,"
                        "valid_from,valid_to,learned_at,"
                        "invalidated_at,modality FROM graph_edges "
                        f"WHERE item_id IN ({marks}) "
                        "ORDER BY CAST(learned_at AS REAL), id",
                        chunk).fetchall())
            for row in edge_rows:
                if len(graph_edges) >= limit:
                    truncated = True
                    break
                (source_entity, relation, target_entity, fact,
                 item_id, episode_id, valid_from, valid_to,
                 learned_at, invalidated_at, modality) = row
                source_entity = _row_text(source_entity)
                relation = _row_text(relation)
                target_entity = _row_text(target_entity)
                fact = _row_text(fact)
                if not fact or item_id not in key_by_id:
                    continue
                if contains_secret(
                        f"{fact} {source_entity} {relation} "
                        f"{target_entity}"):
                    dropped_secret += 1
                    continue
                graph_edges.append({
                    "source_entity": source_entity,
                    "relation": relation,
                    "target_entity": target_entity,
                    "fact": fact,
                    "item_key": key_by_id[item_id],
                    "episode_id": _row_text(episode_id) or None,
                    "valid_from": _row_time(valid_from),
                    "valid_to": _row_time(valid_to),
                    "learned_at": _row_time(learned_at),
                    "invalidated_at": _row_time(invalidated_at),
                    "modality": modality if modality in
                        MODALITIES else "fact"})
                if isinstance(episode_id, str) and episode_id:
                    episode_ids.append(episode_id)
                for entity_id in (source_entity, target_entity):
                    if entity_id:
                        entity_ids.append(entity_id)
        graph_episodes: List[dict] = []
        if episode_ids:
            wanted = list(dict.fromkeys(episode_ids))
            with self._lock:
                ep_rows = []
                for start in range(0, len(wanted), 400):
                    chunk = wanted[start:start + 400]
                    marks = ",".join("?" * len(chunk))
                    ep_rows.extend(self._conn.execute(
                        "SELECT id,source,summary,occurred_at,"
                        "ingested_at FROM graph_episodes "
                        f"WHERE id IN ({marks})", chunk).fetchall())
            for ep_id, source, summary, occurred, ingested \
                    in ep_rows:
                source, summary = _row_text(source), \
                    _row_text(summary)
                if contains_secret(f"{source} {summary}"):
                    dropped_secret += 1
                    continue
                graph_episodes.append({
                    "id": _row_text(ep_id), "source": source,
                    "summary": summary,
                    "occurred_at": _row_time(occurred),
                    "ingested_at": _row_time(ingested)})
            kept_episodes = {e["id"] for e in graph_episodes}
            for edge in graph_edges:
                if edge["episode_id"] not in kept_episodes:
                    edge["episode_id"] = None
        graph_entities: List[dict] = []
        if entity_ids:
            wanted = list(dict.fromkeys(entity_ids))
            with self._lock:
                ent_rows = []
                for start in range(0, len(wanted), 400):
                    chunk = wanted[start:start + 400]
                    marks = ",".join("?" * len(chunk))
                    ent_rows.extend(self._conn.execute(
                        "SELECT id,name,kind,aliases,created_at "
                        "FROM graph_entities "
                        f"WHERE id IN ({marks})", chunk).fetchall())
            for ent_id, name, kind, aliases, created in ent_rows:
                name, kind = _row_text(name), _row_text(kind)
                try:
                    parsed_aliases = json.loads(
                        _row_text(aliases) or "[]")
                except ValueError:
                    parsed_aliases = []
                if not isinstance(parsed_aliases, list):
                    parsed_aliases = []
                parsed_aliases = [
                    a for a in parsed_aliases
                    if isinstance(a, str)][:50]
                if contains_secret(
                        f"{_row_text(ent_id)} {name} "
                        f"{' '.join(parsed_aliases)}"):
                    dropped_secret += 1
                    continue
                graph_entities.append({
                    "id": _row_text(ent_id), "name": name,
                    "kind": kind or "entity",
                    "aliases": parsed_aliases,
                    "created_at": _row_time(created)})
        # PPR people graph, only pairs an exported item
        # itself establishes.
        brain_edges: List[dict] = []
        pairs = {(i["person_id"], i["subject"].lower())
                 for i in items
                 if i["person_id"] and i["subject"]}
        if pairs:
            person_ids = list(dict.fromkeys(
                a for a, _b in pairs))
            with self._lock:
                be_rows = []
                for start in range(0, len(person_ids), 400):
                    chunk = person_ids[start:start + 400]
                    marks = ",".join("?" * len(chunk))
                    be_rows.extend(self._conn.execute(
                        "SELECT a,b,relation,weight FROM "
                        f"brain_edges WHERE a IN ({marks})",
                        chunk).fetchall())
            for a, b, relation, weight in be_rows:
                if len(brain_edges) >= limit:
                    truncated = True
                    break
                a, b, relation = _row_text(a), _row_text(b), \
                    _row_text(relation)
                if (a, b) not in pairs:
                    continue
                if contains_secret(f"{a} {b} {relation}"):
                    dropped_secret += 1
                    continue
                brain_edges.append({
                    "a": a, "b": b, "relation": relation,
                    "weight": float(weight)
                        if isinstance(weight, (int, float))
                        and not isinstance(weight, bool)
                        and _finite(weight) else 1.0})
        return {"format": "jarvis-memory-export", "version": 2,
                "exported_at": now, "items": items,
                "count": len(items), "truncated": truncated,
                "dropped_secret": dropped_secret,
                "domains": domains,
                "core_blocks": core_blocks,
                "core_block_count": len(core_blocks),
                "graph": {
                    "entities": graph_entities,
                    "episodes": graph_episodes,
                    "edges": graph_edges,
                    "brain_edges": brain_edges},
                "graph_edge_count": len(graph_edges)}

    def import_items(self, data, *, limit: int = 10000) -> dict:
        """Re-import an export_items snapshot through remember().

        Import is not a back door: every item passes the same
        consent, secret, GUI-source and tombstone gates as a
        fresh write (source="import", never explicit), so a
        snapshot cannot resurrect a fact forgotten here, plant
        a credential, or learn into a consent-off domain.
        Malformed entries are counted, never fatal to the rest.
        Remaining TTL is preserved, not restarted.

        Version-2 core blocks and graph (residuals-b) pass
        the same gates: a graph edge imports only when its
        linked item imported (so tombstone/consent/TTL
        refusals take the edge with them), its fact is
        secret-screened and tombstone-checked, and entities/
        episodes import only when an accepted edge references
        them.  A core block imports only when absent (or
        identical): overwriting a curated block still needs
        the proposal/approval lane, and a block a forget
        swept away stays gone via its core tombstone."""
        limit = _clamp_limit(limit, 10000, 100000)
        if not isinstance(data, dict) or \
                data.get("format") != "jarvis-memory-export" or \
                not isinstance(data.get("items"), list):
            raise ValueError("not a jarvis-memory-export snapshot")
        # Explicit version must be one this build reads
        # (1 legacy, 2 current; missing is pre-versioning
        # v1). A future/corrupt version silently imported
        # as v2 could half-restore with wrong semantics
        # and report success: refuse whole, import nothing
        # (prod2-a).
        version = data.get("version", 1)
        if isinstance(version, bool) \
                or not isinstance(version, int) \
                or version not in (1, 2):
            raise ValueError(
                "unsupported jarvis-memory-export version "
                + (str(version)
                   if isinstance(version, int)
                   and not isinstance(version, bool)
                   and abs(version) < 1000000
                   else f"({type(version).__name__})")
                + "; this build reads versions 1-2, "
                "nothing was imported")
        now = self._clock()
        if not isinstance(now, (int, float)) or \
                isinstance(now, bool) or not _finite(now):
            now = time.time()
        counts = {"imported": 0, "duplicate": 0, "refused": 0,
                  "malformed": 0, "truncated": 0}
        # key -> (destination id, entry, newly imported?)
        imported_by_key: Dict[str, tuple] = {}
        for entry in data["items"]:
            if counts["imported"] + counts["duplicate"] + \
                    counts["refused"] + counts["malformed"] >= limit:
                counts["truncated"] += 1
                continue
            if not isinstance(entry, dict) or \
                    not isinstance(entry.get("text"), str) or \
                    entry.get("tier", "semantic") not in TIERS or \
                    entry.get("domain", "personal") not in DOMAINS:
                counts["malformed"] += 1
                continue
            expires_at = _row_time(entry.get("expires_at"))
            ttl_s = None
            if expires_at is not None:
                ttl_s = expires_at - now
                if ttl_s <= 0:
                    counts["refused"] += 1
                    continue
            try:
                result = self.remember(
                    entry["text"],
                    tier=entry.get("tier", "semantic"),
                    domain=entry.get("domain", "personal"),
                    subject=entry.get("subject", "")
                        if isinstance(entry.get("subject"), str)
                        else "",
                    predicate=entry.get("predicate", "")
                        if isinstance(entry.get("predicate"), str)
                        else "",
                    importance=entry.get("importance", 0.5),
                    confidence=entry.get("confidence", 0.9),
                    source="import",
                    provenance=entry.get("provenance", "")
                        if isinstance(
                            entry.get("provenance"), str) else "",
                    person_id=entry.get("person_id", "")
                        if isinstance(
                            entry.get("person_id"), str) else "",
                    thread=entry.get("thread", "")
                        if isinstance(entry.get("thread"), str)
                        else "",
                    ttl_s=ttl_s,
                    valid_from=_row_time(entry.get("valid_from")),
                    ttl_class=entry.get("ttl_class", "")
                        if entry.get("ttl_class") in TTL_CLASSES
                        and ttl_s is None else "",
                    trigger_at=_row_time(entry.get("trigger_at")),
                    modality=entry.get("modality", "fact")
                        if entry.get("modality") in MODALITIES
                        else "fact",
                    explicit=False)
            except (ValueError, TypeError):
                counts["malformed"] += 1
                continue
            status = result.get("status") if isinstance(
                result, dict) else None
            if status == "active":
                counts["imported"] += 1
            elif status in ("duplicate", "unchanged"):
                counts["duplicate"] += 1
            else:
                counts["refused"] += 1
            dest_id = result.get("id") if isinstance(
                result, dict) else None
            key = entry.get("key")
            if status in ("active", "contested", "duplicate",
                          "unchanged") and \
                    isinstance(dest_id, str) and \
                    isinstance(key, str) and key:
                imported_by_key[key] = (
                    dest_id, entry,
                    status in ("active", "contested"))
        counts["core_blocks"] = self._import_core_blocks(
            data.get("core_blocks"), limit=limit, now=now)
        counts["graph"] = self._import_graph(
            data.get("graph"), imported_by_key,
            limit=limit, now=now)
        return counts

    def _import_core_blocks(self, blocks, *, limit: int,
                            now: float) -> dict:
        counts = {"imported": 0, "duplicate": 0, "refused": 0,
                  "malformed": 0, "truncated": 0}
        if blocks is None:
            return counts
        if not isinstance(blocks, list):
            counts["malformed"] += 1
            return counts
        with self._lock, self._txn():
            for entry in blocks:
                if sum(counts.values()) - counts["truncated"] \
                        >= limit:
                    counts["truncated"] += 1
                    continue
                if not isinstance(entry, dict) or \
                        not isinstance(entry.get("name"), str) or \
                        not isinstance(entry.get("text"), str) or \
                        not entry["name"].strip() or \
                        len(entry["name"]) > 100 or \
                        not entry["text"] or \
                        len(entry["text"]) > 4000:
                    counts["malformed"] += 1
                    continue
                name = entry["name"].strip()
                text = _clean_text(entry["text"], max_chars=4000)
                if contains_secret(text) or \
                        contains_secret(name):
                    counts["refused"] += 1
                    continue
                if self._conn.execute(
                        "SELECT 1 FROM brain_tombstones "
                        "WHERE key=?",
                        (_core_block_key(name, text),)
                        ).fetchone():
                    counts["refused"] += 1  # forgotten stays gone
                    continue
                row = self._conn.execute(
                    "SELECT text FROM core_blocks WHERE name=?",
                    (name,)).fetchone()
                if row is not None:
                    # Identical is a duplicate; different is a
                    # conflict the approval lane decides, never
                    # a silent overwrite of a curated block.
                    counts["duplicate" if _row_text(row[0]) == text
                           else "refused"] += 1
                    continue
                version = entry.get("version")
                version = version if isinstance(version, int) \
                    and not isinstance(version, bool) \
                    and 0 < version <= 1000000 else 1
                updated = _row_time(entry.get("updated_at"))
                self._conn.execute(
                    "INSERT INTO core_blocks VALUES (?,?,?,?)",
                    (name, text,
                     updated if updated is not None else now,
                     version))
                counts["imported"] += 1
            self._conn.commit()
        return counts

    def _import_graph(self, graph, imported_by_key, *,
                      limit: int, now: float) -> dict:
        counts = {"edges_imported": 0, "edges_duplicate": 0,
                  "edges_refused": 0, "edges_malformed": 0,
                  "entities_imported": 0,
                  "episodes_imported": 0,
                  "brain_edges_imported": 0, "truncated": 0}
        if graph is None:
            return counts
        if not isinstance(graph, dict):
            counts["edges_malformed"] += 1
            return counts
        edges = graph.get("edges")
        if edges is None:
            edges = []
        if not isinstance(edges, list):
            counts["edges_malformed"] += 1
            edges = []
        # Validate edges first: only accepted edges may pull
        # their entities/episodes in with them.
        accepted = []
        for entry in edges:
            if len(accepted) + counts["edges_duplicate"] + \
                    counts["edges_refused"] + \
                    counts["edges_malformed"] >= limit:
                counts["truncated"] += 1
                continue
            if not isinstance(entry, dict) or \
                    not isinstance(entry.get("fact"), str) or \
                    not entry["fact"] or \
                    len(entry["fact"]) > MAX_TEXT_CHARS or \
                    not isinstance(
                        entry.get("source_entity"), str) or \
                    len(entry["source_entity"]) > 500 or \
                    not isinstance(entry.get("relation"), str) or \
                    len(entry["relation"]) > 500 or \
                    not isinstance(
                        entry.get("target_entity", ""), str) or \
                    len(entry.get("target_entity", "")) > 500 or \
                    entry.get("modality", "fact") not in MODALITIES:
                counts["edges_malformed"] += 1
                continue
            linked = imported_by_key.get(entry.get("item_key"))
            if linked is None:
                # Item refused/tombstoned/expired/consent-off
                # (or never in the snapshot): the edge is a
                # copy of that fact and goes with it.
                counts["edges_refused"] += 1
                continue
            dest_id, item_entry, newly = linked
            fact = _clean_text(entry["fact"])
            if contains_secret(
                    f"{fact} {entry['source_entity']} "
                    f"{entry['relation']} "
                    f"{entry.get('target_entity', '')}"):
                counts["edges_refused"] += 1
                continue
            valid_from = _row_time(entry.get("valid_from"))
            valid_to = _row_time(entry.get("valid_to"))
            if valid_from is not None and valid_to is not None \
                    and valid_to <= valid_from:
                counts["edges_malformed"] += 1
                continue
            # Tombstone-check the fact itself under the linked
            # item's identity: an edge whose fact differs from
            # the item text must not plant a forgotten fact.
            domain = item_entry.get("domain", "personal")
            person_id = item_entry.get("person_id", "") \
                if isinstance(item_entry.get("person_id"), str) \
                else ""
            subject = item_entry.get("subject", "") \
                if isinstance(item_entry.get("subject"), str) \
                else ""
            predicate = item_entry.get("predicate", "") \
                if isinstance(item_entry.get("predicate"), str) \
                else ""
            with self._lock:
                tombstoned = self._conn.execute(
                    "SELECT 1 FROM brain_tombstones "
                    "WHERE key IN (?,?)",
                    ("hash:" + _item_digest(
                        domain, person_id, subject, predicate,
                        fact),
                     "hash:" + _legacy_item_digest(
                         domain, subject, predicate, fact))
                    ).fetchone()
            if tombstoned:
                counts["edges_refused"] += 1
                continue
            accepted.append({
                "source_entity": entry["source_entity"],
                "relation": entry["relation"],
                "target_entity": entry.get("target_entity", ""),
                "fact": fact, "item_id": dest_id,
                "episode_id": entry.get("episode_id")
                    if isinstance(entry.get("episode_id"), str)
                    else None,
                "valid_from": valid_from, "valid_to": valid_to,
                "learned_at": _row_time(entry.get("learned_at"))
                    or now,
                "invalidated_at": _row_time(
                    entry.get("invalidated_at")),
                "modality": entry.get("modality", "fact"),
                "newly": newly})
        # Referenced entities/episodes from the snapshot,
        # secret-screened; unreferenced ones never import.
        def _referenced(section, wanted_ids):
            raw = graph.get(section)
            out = {}
            if not isinstance(raw, list):
                return out
            for entry in raw[:limit]:
                if isinstance(entry, dict) and \
                        isinstance(entry.get("id"), str) and \
                        entry["id"] in wanted_ids:
                    out[entry["id"]] = entry
            return out

        wanted_episodes = {e["episode_id"] for e in accepted
                           if e["episode_id"]}
        wanted_entities = set()
        for edge in accepted:
            wanted_entities.add(edge["source_entity"])
            if edge["target_entity"]:
                wanted_entities.add(edge["target_entity"])
        episodes = _referenced("episodes", wanted_episodes)
        entities = _referenced("entities", wanted_entities)
        brain_edges = graph.get("brain_edges")
        if not isinstance(brain_edges, list):
            brain_edges = []
        imported_pairs = set()
        for _dest, item_entry, _newly in \
                imported_by_key.values():
            person_id = item_entry.get("person_id", "")
            subject = item_entry.get("subject", "")
            if isinstance(person_id, str) and person_id and \
                    isinstance(subject, str) and subject:
                imported_pairs.add((person_id, subject.lower()))
        with self._lock, self._txn():
            # A newly imported item's remember() already wrote
            # a graph edge/episode for it; restored edges
            # replace that copy instead of duplicating the
            # fact in graph_as_of.  Pre-existing (duplicate)
            # items keep their graph untouched.
            replaced_items = {e["item_id"] for e in accepted
                              if e["newly"]}
            for item_id in replaced_items:
                ep_ids = [r[0] for r in self._conn.execute(
                    "SELECT episode_id FROM graph_edges "
                    "WHERE item_id=?", (item_id,))]
                self._conn.execute(
                    "DELETE FROM graph_edges WHERE item_id=?",
                    (item_id,))
                for ep_id in ep_ids:
                    if ep_id and not self._conn.execute(
                            "SELECT 1 FROM graph_edges "
                            "WHERE episode_id=?",
                            (ep_id,)).fetchone():
                        self._conn.execute(
                            "DELETE FROM graph_episodes "
                            "WHERE id=?", (ep_id,))
            episode_map: Dict[str, Optional[str]] = {}
            for ep_id, entry in episodes.items():
                source = entry.get("source", "")
                summary = entry.get("summary", "")
                if not isinstance(source, str) or \
                        not isinstance(summary, str) or \
                        len(source) > 500 or \
                        len(summary) > MAX_TEXT_CHARS or \
                        contains_secret(f"{source} {summary}"):
                    episode_map[ep_id] = None
                    continue
                existing = self._conn.execute(
                    "SELECT source,summary FROM graph_episodes "
                    "WHERE id=?", (ep_id,)).fetchone()
                if existing is not None:
                    episode_map[ep_id] = ep_id if (
                        _row_text(existing[0]) == source
                        and _row_text(existing[1]) == summary
                    ) else None
                    continue
                self._conn.execute(
                    "INSERT INTO graph_episodes VALUES "
                    "(?,?,?,?,?)",
                    (ep_id, source, summary,
                     _row_time(entry.get("occurred_at")),
                     _row_time(entry.get("ingested_at")) or now))
                episode_map[ep_id] = ep_id
                counts["episodes_imported"] += 1
            for ent_id, entry in entities.items():
                name = entry.get("name", "")
                kind = entry.get("kind", "entity")
                aliases = entry.get("aliases", [])
                if not isinstance(name, str) or len(name) > 500 \
                        or not isinstance(kind, str) \
                        or len(kind) > 100 \
                        or not isinstance(aliases, list) \
                        or contains_secret(
                            f"{ent_id} {name} "
                            f"{' '.join(a for a in aliases if isinstance(a, str))}"):
                    continue
                aliases = [a for a in aliases
                           if isinstance(a, str)
                           and len(a) <= 200][:50]
                cur = self._conn.execute(
                    "INSERT OR IGNORE INTO graph_entities "
                    "VALUES (?,?,?,?,?)",
                    (ent_id, name, kind or "entity",
                     json.dumps(aliases),
                     _row_time(entry.get("created_at")) or now))
                counts["entities_imported"] += cur.rowcount
            for edge in accepted:
                episode_id = episode_map.get(
                    edge["episode_id"]) \
                    if edge["episode_id"] else None
                duplicate = self._conn.execute(
                    "SELECT 1 FROM graph_edges WHERE "
                    "item_id=? AND source_entity=? AND "
                    "relation=? AND target_entity=? AND "
                    "fact=? AND valid_from IS ? AND "
                    "valid_to IS ? AND modality=?",
                    (edge["item_id"], edge["source_entity"],
                     edge["relation"], edge["target_entity"],
                     edge["fact"], edge["valid_from"],
                     edge["valid_to"], edge["modality"])
                    ).fetchone()
                if duplicate:
                    counts["edges_duplicate"] += 1
                    continue
                self._conn.execute(
                    "INSERT INTO graph_edges VALUES "
                    "(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (uuid.uuid4().hex[:12],
                     edge["source_entity"], edge["relation"],
                     edge["target_entity"], edge["fact"],
                     edge["item_id"], episode_id,
                     edge["valid_from"], edge["valid_to"],
                     edge["learned_at"],
                     edge["invalidated_at"], edge["modality"]))
                counts["edges_imported"] += 1
            for entry in brain_edges[:limit]:
                if not isinstance(entry, dict):
                    continue
                a, b, relation = entry.get("a"), entry.get("b"), \
                    entry.get("relation", "")
                weight = entry.get("weight", 1.0)
                if not isinstance(a, str) or \
                        not isinstance(b, str) or \
                        not isinstance(relation, str) or \
                        len(relation) > 500 or \
                        (a, b) not in imported_pairs or \
                        isinstance(weight, bool) or \
                        not isinstance(weight, (int, float)) or \
                        not _finite(weight) or \
                        contains_secret(f"{a} {b} {relation}"):
                    continue
                existing = self._conn.execute(
                    "SELECT weight FROM brain_edges WHERE "
                    "a=? AND b=? AND relation=?",
                    (a, b, relation)).fetchone()
                self._conn.execute(
                    "INSERT OR REPLACE INTO brain_edges "
                    "VALUES (?,?,?,?)",
                    (a, b, relation, float(weight)))
                if existing is None:
                    counts["brain_edges_imported"] += 1
            self._conn.commit()
        return counts

    def status_view(self) -> dict:
        # Stable schema: "embedder" keeps its back-compat key
        # (hashing fallback named honestly), "reranker" is the
        # attached reranker's name or None, and the last typed
        # errors are always present ("" when none) so panel
        # consumers never guess at missing keys.
        return {"counts": self.counts(),
                "quarantined_db": self.quarantined,
                "embedder": self._embedder_name(),
                "reranker": self._reranker_name(),
                "last_error": self.last_error,
                "last_recall_error": self.last_recall_error,
                "revalidation_pending": len(self.revalidation_queue()),
                "policy": "six tiers + core blocks, bi-temporal claims, "
                          "FTS+vector+graph+recency/importance; "
                          "relevant-only packing; TTL revalidation; "
                          "Gmail/WhatsApp/Instagram export-or-GUI "
                          "only, never connectors"}


_SECRET_TEXT = re.compile(
    r"(?i)\b(password|otp|cvv|api[_ ]?key|secret)\b\s*[:=]\s*\S+")
