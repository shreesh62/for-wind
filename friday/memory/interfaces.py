"""Memory interfaces — framework-agnostic contracts for memory layers.

Designed for future synchronization across harnesses (unified agentic memory).
Each memory tier implements a common protocol so backends can be swapped
(local JSON → SQLite → MongoDB → Supermemory) without changing business logic.

Inspired by Memory OS 6-layer architecture:
1. Working Memory — current task context
2. Episodic Memory — interaction history
3. Procedural Memory — learned action patterns
4. Semantic Memory — facts and knowledge
5. User Memory — preferences and profiles
6. Long-Term Consolidation — periodic review + compression
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from enum import Enum
import hashlib
import math
import re


def finite_float(value: Any, default: float = 0.0,
                 lo: Optional[float] = None,
                 hi: Optional[float] = None) -> float:
    """Coerce to a finite float; bool/NaN/inf/garbage -> default.

    Persisted rows and event payloads are untrusted shapes: a
    NaN confidence or timestamp must never reach sorting,
    expiry, or JSON output (where it is not even valid JSON).
    Numeric strings from legacy rows are accepted.
    """
    try:
        if isinstance(default, bool) or not isinstance(
                default, (int, float)) or not math.isfinite(
                float(default)):
            default = 0.0
    except OverflowError:
        default = 0.0
    if isinstance(value, bool) or value is None:
        out = default
    elif isinstance(value, int) and abs(value) > 10 ** 308:
        # Huge int: clamp by sign against bounds below instead
        # of float() overflow defaulting a measured extreme to
        # an innocent-looking 0/default.
        out = math.inf if value > 0 else -math.inf
    else:
        try:
            out = float(value)
        except (TypeError, ValueError, OverflowError):
            out = default
    if not math.isfinite(out) and not (
            isinstance(value, int) and abs(value) > 10 ** 308):
        out = default
    # A NaN/inf bound must not poison the result (max(nan, x)
    # is nan, which then sorts/compares as neither).
    for bound, fn in ((lo, max), (hi, min)):
        if bound is None:
            continue
        if isinstance(bound, bool):
            continue
        try:
            finite_bound = math.isfinite(bound)
        except (OverflowError, TypeError):
            finite_bound = False
        if finite_bound:
            out = fn(float(bound), out)
        elif isinstance(bound, int) and abs(bound) > 10 ** 308:
            out = fn(math.inf if bound > 0 else -math.inf, out)
    if not math.isfinite(out):
        out = default
    return out


def safe_int(value: Any, default: int = 0,
             lo: Optional[int] = None,
             hi: Optional[int] = None) -> int:
    """Coerce to int; bool/NaN/inf/garbage -> default, clamped."""
    if isinstance(value, bool) or value is None:
        out = default
    elif isinstance(value, int):
        out = value  # exact: float() overflow/rounding must
        # not default or alias a huge measured count
    else:
        try:
            num = float(value)
        except (TypeError, ValueError, OverflowError):
            out = default
        else:
            out = int(num) if math.isfinite(num) else default
    for bound, fn in ((lo, max), (hi, min)):
        if bound is None:
            continue
        if isinstance(bound, bool):
            continue
        try:
            finite_bound = math.isfinite(bound)
        except (OverflowError, TypeError):
            finite_bound = False
        if finite_bound:
            out = fn(int(bound), out)
        elif isinstance(bound, int):
            out = fn(bound, out)
    return out


def safe_count(value: Any, default: int = 0,
               cap: int = 100000) -> int:
    """A limit/top_k: never negative (negative slices read from
    the end), never a float/NaN crashing a slice, never huge."""
    # A bool/string cap is a caller bug, not a bound of 1/5.
    if isinstance(cap, bool) or not isinstance(cap, int):
        return 0
    cap_value = cap
    return safe_int(value, default, lo=0,
                    hi=max(0, min(cap_value, 1000000)))


def event_dedupe_key(event_id: Any) -> str:
    """Stable dedupe key for a bus event id, or "" if none.

    Overlong/non-string ids used to skip dedupe entirely, so a
    duplicate delivery was counted/recorded twice. Hash any
    bounded-repr id instead of truncating (aliasing) it."""
    if event_id is None or isinstance(event_id, bool):
        return ""
    if isinstance(event_id, str):
        if not event_id:
            return ""
        if len(event_id) <= 512:
            return event_id
        return "sha256:" + hashlib.sha256(
            event_id.encode("utf-8", "surrogatepass")).hexdigest()
    if isinstance(event_id, int):
        return f"int:{event_id}"
    if isinstance(event_id, float) and math.isfinite(event_id):
        return f"float:{event_id!r}"
    if isinstance(event_id, (bytes, bytearray)) and event_id:
        return "sha256:" + hashlib.sha256(
            bytes(event_id)).hexdigest()
    return ""


_FAILURE_STATUSES = frozenset({
    "failed", "failure", "error", "errors", "denied", "refused",
    "cancelled", "canceled", "timeout", "timed_out", "partial",
    "partial_failure", "partially_failed", "rejected", "aborted",
    "not_ok", "blocked", "incomplete", "unverified", "unknown",
    "unavailable", "invalid", "expired", "skipped", "dropped",
    "unsuccessful", "undelivered", "not_sent", "not_delivered",
    "not_done", "not_completed", "not_verified", "captcha",
    "needs_approval", "down", "stop_failed", "awaiting_human",
    "needs_human", "human_lane", "awaiting_approval",
    "awaiting", "escalated",
})
_FAILURE_FLAGS = frozenset({
    "failed", "failure", "blocked", "partial", "truncated",
    "timed_out", "timeout", "cancelled", "canceled", "denied",
    "refused", "incomplete", "captcha", "needs_approval",
    "needs_human", "human_lane", "awaiting_approval",
    "needs_choice", "escalated", "has_error", "is_error",
})
# Pure verdict keys: a present corrupt value ("banana", [], 2)
# is not a success verdict. Count-like pushed/sent keep only
# the explicit False/0/"false" refusal (pushed=2 is a count).
_VERDICT_KEYS = frozenset({
    "ok", "success", "is_success", "verified", "stored",
    "handled", "delivered", "completed", "complete", "finished",
    "done", "satisfied", "applied", "saved", "installed",
    "uninstalled", "succeeded", "approved", "notified",
    "tripped", "settled", "healthy", "ready", "alive",
})
_COUNT_VERDICT_KEYS = frozenset({"pushed", "sent"})
_ERROR_KEYS = frozenset({
    "error", "errors", "exception", "error_message",
    "error_detail", "last_error", "has_error", "is_error",
    "failure_reason",
})
_COUNT_KEYS = frozenset({
    "failed_count", "failure_count", "error_count",
    "errors_count", "failures",
})
_CODE_KEYS = frozenset({
    "error_code", "exit_code", "return_code", "rc",
})
_HTTP_KEYS = frozenset({"http_status", "status_code"})
_STATUS_KEYS = frozenset({
    "status", "state", "verdict", "outcome", "result_status",
})
_NESTED_KEYS = frozenset({
    "result", "detail", "response", "payload", "data",
})
_CLEAN_VERDICT_STRINGS = frozenset({
    "true", "yes", "1", "ok", "success", "done", "completed",
    "verified", "on", "succeeded", "successful", "passed",
    "finished", "complete",
})


def _norm_key(key: Any) -> str:
    if not isinstance(key, str):
        return ""
    import unicodedata
    text = unicodedata.normalize("NFKC", key)
    text = "".join(ch for ch in text
                   if unicodedata.category(ch) != "Cf")
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", text)
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def _flag_is_failure(value: Any) -> bool:
    if value is None or value is False:
        return False
    if isinstance(value, (int, float)) \
            and not isinstance(value, bool):
        return value != 0
    if isinstance(value, str):
        norm = re.sub(r"[^a-z0-9]+", "_",
                      value.strip().lower()).strip("_")
        return norm not in (
            "", "false", "no", "0", "none", "no_error",
            "no_errors", "error_free", "not_failed",
            "no_failure", "no_failures", "failure_free")
    if isinstance(value, (list, tuple, dict, set, frozenset)):
        return bool(value)
    return True


def explicit_failure_payload(payload: Any, _depth: int = 0) -> bool:
    """Explicit failure beside any success shape.

    One canonical verdict for memory/daemon/cloudqueue copies
    (they drifted: boolean flags, hyphen/compound statuses,
    corrupt verdict values, counts/codes and nested results
    were honoured by newer subsystems but not here). Keys are
    normalised (case/camel/zero-width/fullwidth) and every
    spelling present is judged, so {"ok": True, "OK": False}
    cannot launder a refusal. Missing/None verdicts stay
    clean (pinned); running/paused states stay clean (daemon
    heartbeat); error_free/no_error stay clean.
    """
    if payload is False:
        return True
    if isinstance(payload, str):
        return payload.strip().lower() in (
            "false", "error", "failed")
    if isinstance(payload, (int, float)) \
            and not isinstance(payload, bool):
        return payload == 0
    if isinstance(payload, (list, tuple)):
        if _depth > 3 or len(payload) > 256:
            return True
        return any(explicit_failure_payload(v, _depth + 1)
                   for v in payload)
    if not isinstance(payload, dict):
        return False
    for raw_key, value in payload.items():
        key = _norm_key(raw_key)
        if not key:
            continue
        if key in _ERROR_KEYS:
            if _flag_is_failure(value):
                return True
        elif key in _FAILURE_FLAGS:
            if _flag_is_failure(value):
                return True
        elif key in _VERDICT_KEYS:
            if value is None or value is True:
                continue
            if isinstance(value, str) and \
                    value.strip().lower().strip(".!") in \
                    _CLEAN_VERDICT_STRINGS:
                continue
            if isinstance(value, (int, float)) \
                    and not isinstance(value, bool) \
                    and value == 1:
                continue
            return True
        elif key in _COUNT_VERDICT_KEYS:
            if value is False or (
                    isinstance(value, str)
                    and value.strip().lower() in
                    ("false", "error", "failed")) or (
                    isinstance(value, (int, float))
                    and not isinstance(value, bool)
                    and value == 0):
                return True
        elif key in _COUNT_KEYS:
            if value is None or value is False:
                continue
            if isinstance(value, (int, float)) \
                    and not isinstance(value, bool):
                if value != 0:
                    return True
                continue
            if isinstance(value, str) and \
                    value.strip() in ("", "0"):
                continue
            return True
        elif key in _CODE_KEYS or key in _HTTP_KEYS:
            if value is None or value is False:
                continue
            if isinstance(value, (int, float)) \
                    and not isinstance(value, bool):
                if key in _HTTP_KEYS:
                    if value >= 400:
                        return True
                elif value != 0:
                    return True
                continue
            if isinstance(value, str) and \
                    value.strip().lower() in (
                        "", "0", "ok", "none", "success"):
                continue
            return True
        elif key in _STATUS_KEYS:
            if value is None:
                continue
            if not isinstance(value, str):
                return True  # corrupt status is unknown
            norm = re.sub(r"[^a-z]+", "_",
                          value.strip().lower()).strip("_")
            if not norm or norm in (
                    "error_free", "no_error", "no_errors",
                    "without_error", "no_failure", "not_failed"):
                continue
            if norm in _FAILURE_STATUSES or any(
                    tok in _FAILURE_STATUSES
                    for tok in norm.split("_")):
                return True
            # A nonfinite number stringified into the
            # status slot ("nan"/"NaN"/"-Infinity",
            # run60-b) is a corrupt verdict, not a live
            # state vocabulary word.
            try:
                if not math.isfinite(
                        float(value.strip())):
                    return True
            except ValueError as exc:
                _ = exc  # ordinary status vocabulary
        elif key in _NESTED_KEYS and _depth < 3 and isinstance(
                value, (dict, list, tuple, str, bool)):
            # result=False / result=[{ok: False}] /
            # detail="failed" are the same refusal nested.
            if explicit_failure_payload(value, _depth + 1):
                return True
    return False


def error_note(exc: BaseException, prefix: str) -> str:
    """Typed, redacted, bounded error text for last_error/logs.

    Exception strings can embed the very content that failed
    (a secret, a personal fact); never carry them raw into a
    status surface or log line.
    """
    try:
        from friday.exc_note import exc_note
        from friday.secrets_text import redact
        detail = exc_note(exc)
        # The prefix is caller text too: it can carry the very
        # secret the detail redaction exists to keep out.
        prefix = redact(str(prefix))[:100]
    except Exception:
        detail = type(exc).__name__
        prefix = "error"
    return f"{prefix}: {detail[:300]}"


_SECRET_META_KEY = re.compile(
    r"(?i)(api[_-]?key|access[_-]?token|refresh[_-]?token|"
    r"password|passwd|secret|authorization|cookie|session|"
    r"otp|bearer|private[_-]?key|credential)")

_SECRET_KEY_TOKENS = frozenset({
    "password", "passwd", "pwd", "passphrase", "secret",
    "token", "authorization", "auth", "bearer", "cookie",
    "session", "credential", "credentials", "otp", "totp",
    "cvv", "cvc", "pin", "jwt", "csrf", "mnemonic",
    "passcode", "ssn", "passport", "aadhaar", "aadhar",
})
_SECRET_KEY_COMPACT = (
    "apikey", "accesskey", "privatekey", "signingkey",
    "encryptionkey", "sshkey", "gpgkey", "sessionkey",
    "authkey", "authtoken", "accesstoken", "refreshtoken",
    "clientsecret", "cardnumber", "securityanswer",
    "recoveryphrase", "seedphrase", "twofactor", "2fa",
    "passphrase", "password", "passwd", "secret",
    "credential", "passcode",
)


def is_secret_key_name(key: Any) -> bool:
    """Secret-labelled key name, any spelling.

    Token match keeps author/verification_status readable
    (auth/verification are not the token); compact match
    catches glued/zero-width forms (myclientsecret,
    api\\u200bkey, securityAnswer)."""
    if not isinstance(key, str):
        # A non-string key carries no label to judge; str() on a
        # hostile key can raise (and leak via the exception).
        return False
    norm = _norm_key(key)
    if not norm:
        return False
    if set(norm.split("_")) & _SECRET_KEY_TOKENS:
        return True
    compact = norm.replace("_", "")
    return any(word in compact for word in _SECRET_KEY_COMPACT)


_LABEL_SECRET_RE = re.compile(
    r"(?i)\b(api[_-]?key|access[_-]?token|refresh[_-]?token|"
    r"password|passwd|passphrase|pwd|secret|token|"
    r"authorization|cookie|session|otp|totp|cvv|cvc|pin|"
    r"jwt|csrf|mnemonic|credential|private[_-]?key|"
    r"signing[_-]?key|ssh[_-]?key|encryption[_-]?key|"
    r"access[_-]?key|security[_ ]answer|recovery[_ ]phrase|"
    r"seed[_ ]phrase|card[_ ]number)\b"
    r"\s*(?:[:=]|\bis\b)\s*('[^']*'|\"[^\"]*\"|\S+)")


def redact_bounded(text: Any, cap: int = 200000, *,
                   keep_code_word_values: bool = False) -> str:
    """Redact without feeding unbounded/long-token text to
    the strong redactor (superlinear on long runs: 10k chars
    of one token takes seconds). A fast labelled-secret pass
    covers the whole text first (token=... shapes the fast
    escalation redactor misses); the strong pass then runs
    in bounded chunks with overlap so a secret split across
    a chunk boundary is still seen whole by one chunk."""
    if isinstance(text, (bytes, bytearray)):
        text = bytes(text).decode("utf-8", "replace")
    out = text if isinstance(text, str) else str(text or "")
    if isinstance(cap, bool) or not isinstance(cap, int) \
            or cap < 0:
        cap = 0
    out = out[:cap]
    out = _LABEL_SECRET_RE.sub(r"\1=[redacted]", out)
    try:
        from friday.escalation.core import redact as _fast
        out = _fast(
            out, keep_code_word_values=keep_code_word_values)
    except Exception:  # noqa: BLE001
        pass
    try:
        from friday.secrets_text import redact as _strong
    except Exception:  # noqa: BLE001
        return out
    if len(out) <= 1000:
        return _strong(
            out, keep_code_word_values=keep_code_word_values)
    pieces = []
    step = 800
    for start in range(0, len(out), step):
        chunk = out[start:start + 1000]
        if not re.search(r"[-_@.:/=0-9]", chunk):
            # No secret-shape trigger characters: the strong
            # pass has nothing to find in a plain letter run,
            # and it is superlinear exactly there.
            pieces.append(chunk[:step])
            continue
        redacted = _strong(
            chunk,
            keep_code_word_values=keep_code_word_values)
        # Keep only this chunk's non-overlap region; the
        # overlap tail is re-redacted as the next chunk's
        # head. Redaction only shrinks labelled spans, so
        # map by proportion is unsafe -- instead, when the
        # chunk changed, keep the whole redacted chunk and
        # skip ahead past it.
        if redacted != chunk:
            pieces.append(redacted)
            # Skip input covered by this chunk.
            covered = start + 1000
            # Recompute remaining from covered offset.
            rest = out[covered:]
            if rest:
                pieces.append(redact_bounded(
                    rest, cap=cap,
                    keep_code_word_values=
                    keep_code_word_values))
            return "".join(pieces)
        pieces.append(chunk[:step])
    return "".join(pieces)


def clean_metadata(value: Any, depth: int = 0,
                   budget: list = None) -> Any:
    """Bounded, finite, secret-redacted metadata copy.

    Embeddings (long finite float lists) are legitimate
    metadata and are preserved; NaN/huge numbers, secret-keyed
    values, unbounded strings/containers are not.
    """
    if budget is None:
        budget = [40000]
    budget[0] -= 1
    if budget[0] < 0 or depth > 8:
        return "[withheld: metadata too large]"
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value if abs(value) <= 10 ** 15 else None
    if isinstance(value, float):
        # NaN/inf/huge is unknown (None), never a
        # fabricated 0.0 measurement. finite_float's
        # default is sanitised to 0.0, so it cannot
        # carry a NaN sentinel here.
        number = float(value)
        return number if math.isfinite(number) \
            and abs(number) <= 1e15 else None
    if isinstance(value, str):
        # Redact before truncating: a secret under an
        # innocent key, or split by the cap, must not leak.
        return redact_bounded(value)[:20000]
    if isinstance(value, (list, tuple)):
        return [clean_metadata(v, depth + 1, budget)
                for v in list(value)[:20000]]
    if isinstance(value, dict):
        out = {}
        for key, item in list(value.items())[:256]:
            name = redact_bounded(str(key))[:200]
            if name in out:
                # Distinct keys colliding after truncation/
                # redaction must not silently overwrite.
                suffix = 2
                while f"{name}#{suffix}" in out:
                    suffix += 1
                name = f"{name}#{suffix}"
            # Zero-width/format chars and glued prefixes must
            # not disguise a secret label ("api\u200bkey",
            # "myclientsecret" leaked plain values). Judge the
            # original key: redaction/truncation of the name
            # must not launder its label either.
            out[name] = ("[redacted]"
                         if is_secret_key_name(key)
                         or _SECRET_META_KEY.search(name)
                         else clean_metadata(
                             item, depth + 1, budget))
        return out
    return f"<{type(value).__name__} withheld>"


class MemoryTier(str, Enum):
    """Memory tier identifiers."""

    WORKING = "working"
    EPISODIC = "episodic"
    PROCEDURAL = "procedural"
    SEMANTIC = "semantic"
    USER = "user"
    FAILURE = "failure"        # M21 slice 1 — persistent failure memory (consumes M24 failures)
    CAPABILITY = "capability"  # M21 slice 2 — capability memory view (from competence.updated)
    PREFERENCE = "preference"  # M21 slice 2 — persistent user preferences


@dataclass
class MemoryEntry:
    """Universal memory entry that any tier can store/retrieve."""

    content: str
    tier: MemoryTier
    timestamp: float = 0.0
    relevance_score: float = 0.0
    tags: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    entry_id: str = ""
    expires_at: Optional[float] = None  # None = never expires

    def __post_init__(self):
        # Rows/payloads are untrusted shapes; normalize once so
        # no tier ever sorts/compares/serializes a NaN, a bool
        # timestamp, a string metadata, or a char-iterated tag.
        if isinstance(self.content, (bytes, bytearray)):
            self.content = bytes(self.content).decode(
                "utf-8", "replace")
        self.content = ("" if self.content is None
                        else str(self.content))[:100000]
        if isinstance(self.tier, str):
            try:
                self.tier = MemoryTier(
                    self.tier.strip().lower())
            except ValueError:
                self.tier = MemoryTier.WORKING
        elif not isinstance(self.tier, MemoryTier):
            self.tier = MemoryTier.WORKING
        self.timestamp = finite_float(self.timestamp, 0.0)
        self.relevance_score = finite_float(
            self.relevance_score, 0.0, lo=-1e6, hi=1e6)
        if isinstance(self.tags, str):
            self.tags = [self.tags[:500]]
        elif isinstance(self.tags, (list, tuple)):
            seen_tags = set()
            tags = []
            for t in list(self.tags)[:200]:
                if t is None:
                    continue
                tag = str(t)[:500]
                if tag not in seen_tags:
                    seen_tags.add(tag)
                    tags.append(tag)
            self.tags = tags
        else:
            self.tags = []
        # Metadata is NOT cleaned here: the store rejects
        # oversized/NaN/non-JSON metadata outright (pinned),
        # and silently truncating it would fabricate a
        # stored record. clean_metadata is for read surfaces.
        self.metadata = dict(self.metadata) if isinstance(
            self.metadata, dict) else {}
        self.entry_id = "" if self.entry_id is None \
            else str(self.entry_id)
        if len(self.entry_id) > 512:
            # Truncation would collide distinct ids.
            self.entry_id = "sha256:" + hashlib.sha256(
                self.entry_id.encode(
                    "utf-8", "surrogatepass")).hexdigest()
        self.expires_at = (None if self.expires_at is None else
                           finite_float(self.expires_at, float("nan")))
        if self.expires_at is not None and not math.isfinite(
                self.expires_at):
            # A NaN expiry compares False against every clock and
            # would read as "never expires"; treat as already due
            # rather than resurrecting a stale fact forever.
            self.expires_at = 0.0

    @property
    def expired(self) -> bool:
        if self.expires_at is None:
            return False
        import time
        return time.time() > finite_float(self.expires_at, 0.0)


class MemoryStore(ABC):
    """Abstract interface for a memory storage backend.

    Any memory tier implements this. Backends can be swapped:
    - JSONFileStore (local, default)
    - SQLiteStore (local, structured)
    - MongoStore (cloud, future — GitHub Student Pack)
    - VectorStore (semantic search, future)
    """

    @abstractmethod
    def store(self, entry: MemoryEntry) -> str:
        """Store an entry. Returns entry_id."""
        ...

    @abstractmethod
    def retrieve(self, query: str, top_k: int = 5) -> List[MemoryEntry]:
        """Retrieve entries by relevance to query."""
        ...

    @abstractmethod
    def get_by_id(self, entry_id: str) -> Optional[MemoryEntry]:
        """Get a specific entry by ID."""
        ...

    @abstractmethod
    def delete(self, entry_id: str) -> bool:
        """Delete an entry. Returns True if found and deleted."""
        ...

    @abstractmethod
    def list_recent(self, limit: int = 10) -> List[MemoryEntry]:
        """List most recent entries."""
        ...

    @abstractmethod
    def count(self) -> int:
        """Total entries in this store."""
        ...

    @abstractmethod
    def clear(self) -> None:
        """Clear all entries."""
        ...
