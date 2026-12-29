"""ActionResult — Universal contract for action outcomes.

Every action in FRIDAY must return an ActionResult. This is the single
most important contract in the system. It eliminates "illusion success"
by requiring evidence for every outcome.

Design principles:
- Every action produces an ActionResult (no exceptions)
- Success requires evidence (state change proof)
- Failures include diagnostic information for repair
- Before/after hashes enable verification
- Duration tracking enables performance monitoring
"""

from __future__ import annotations

import math
import re
import time
import unicodedata
from itertools import islice
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class ActionStatus(str, Enum):
    """Outcome status of an action."""

    SUCCESS = "success"         # Action completed and verified
    PARTIAL = "partial"         # Action partially completed
    FAILED = "failed"           # Action failed
    TIMEOUT = "timeout"         # Action timed out
    BLOCKED = "blocked"         # Action blocked (dialog, auth, etc.)
    SKIPPED = "skipped"         # Action was skipped (precondition not met)
    NEEDS_REPAIR = "needs_repair"  # Action failed but repair is possible


def _clean_text(value, limit=1000):
    """Bounded, redacted diagnostic text (never raw secrets/URLs)."""
    if not isinstance(value, str):
        return "" if value is None else f"{type(value).__name__} (not text)"
    try:
        from friday.browser_unknown import _bounded_note
        return _bounded_note(value, limit)
    except Exception:
        return value[:limit]


def _finite_nonneg(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    if value < 0 or value > 10 ** 15:
        return 0.0
    v = float(value)
    return v if math.isfinite(v) else 0.0


_SECRET_KEY_TOKENS = {
    "password", "passwd", "pwd", "secret", "token", "api", "apikey",
    "auth", "authorization", "cookie", "session", "otp", "pin",
    "cvv", "bearer", "credential", "credentials", "private",
    "keychain", "jwt", "refresh", "access", "passphrase",
    "passcode", "totp", "mnemonic", "seed", "pass", "salt",
}

# Verdict flags: only exactly True is yes.  Safety flags: only
# exactly False is no -- a corrupt "false"/1/None beside a landed
# action must fail safe (landed, do not retry), never read as the
# string/number it happens to be.
_VERDICT_KEYS = {
    "ok", "success", "verified", "approved", "sent", "confirmed",
    "complete", "completed", "done", "is_success", "succeeded",
}
_SAFETY_KEYS = {"landed", "landed_unknown", "do_not_retry"}
_FAILED_KEYS = {"failed", "failure", "errored"}
# Explicit non-success flags beside a SUCCESS status.  Only an
# exact False/None/empty/"false"-spelling is clean; a corrupt
# value fails safe like the failed flags.  (``truncated`` is
# deliberately absent: ok+truncated-flag is pinned honest, and
# ``verified=False`` / ``approved`` stay non-contradictions.)
_CONTRA_KEYS = {
    "partial", "timed_out", "cancelled", "canceled", "aborted",
    "blocked", "skipped", "incomplete", "unverified",
    "needs_repair", "rejected", "denied", "undelivered",
}
_STATUS_KEYS = {"status", "state", "outcome", "verdict",
                "result_status", "delivery_status"}
_CODE_KEYS = {"error_code", "exit_code", "return_code", "rc",
              "http_status", "status_code"}
_PRIORITY_KEYS = _VERDICT_KEYS | _SAFETY_KEYS | _FAILED_KEYS | \
    _CONTRA_KEYS | _STATUS_KEYS | _CODE_KEYS | {
        "error", "unknown_notes", "_truncated"}
_FAILURE_STATUS_VALUES = {
    "failed", "failure", "error", "errored", "partial",
    "partial_failure", "timeout", "timed_out", "cancelled",
    "canceled", "aborted", "blocked", "skipped", "pending",
    "queued", "draft", "scheduled", "processing",
    "in_progress", "unknown", "unverified", "undelivered",
    "not_sent", "rejected", "denied", "incomplete",
    "needs_repair", "unsuccessful", "not_delivered",
}


def canonical_key(key) -> str:
    """Canonical metadata key: spelling is not a loophole.

    NFKC folds fullwidth, format characters (zero-width, BOM,
    bidi controls) are dropped, camelCase and any separator
    run become underscores: ``isSuccess`` / ``is-success`` /
    ``ｏｋ`` / ``o<zwsp>k`` all name the same verdict key as
    ``is_success`` / ``ok``."""
    if not isinstance(key, str):
        return ""
    # Homoglyph spellings render as the plain key
    # ("p<cy-a>ssword", "<cy-o>k"): fold before judging.
    from friday.secrets_text import fold_key_name
    text = fold_key_name(key)
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", text)
    text = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", "_", text)
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def failure_evidence_text(value) -> bool:
    """True when backend evidence text reports failure/unknown.

    Evidence strings are short verdicts ("launched X", "value
    read-back verified (len=3)").  A leading or segment-leading
    failure word, or an explicit not-/unknown phrase anywhere,
    is not success evidence: "not ok", "did not launch",
    "delivery unknown" and "not verified; outcome unknown" must
    never dress as done.  Non-text/empty is no evidence at all.
    """
    if not isinstance(value, str) or not value.strip():
        return True
    # Fold fullwidth/format characters so a respelled verdict
    # cannot dress as evidence; scan head AND tail so a
    # failure verdict past a long pad is not truncated away.
    folded = unicodedata.normalize("NFKC", value)
    folded = "".join(c for c in folded
                     if unicodedata.category(c) != "Cf")
    folded = folded.replace("\u2019", "'")
    low = " ".join(folded.strip().lower().split())
    if len(low) > 4000:
        low = low[:2000] + " ; " + low[-2000:]
    # Benign negations are not failure evidence.
    low = re.sub(
        r"\b(?:no|without|zero|0)\s+errors?\b|\berror[- ]free\b",
        "clean", low)
    lead = re.compile(
        r"^(failed|failure|error|errored|refused|denied|rejected|"
        r"aborted|cancelled|canceled|timeout|timed out|unknown|"
        r"unsuccessful|unverified|undelivered|incomplete|"
        r"blocked|skipped|exception|"
        r"pending|queued|draft|scheduled|processing|"
        r"status posted|story published|poll created|"
        r"voice note recorded|(?:message\s+)?will be sent|"
        r"not\s|no evidence|no change|nothing\s|did not|"
        r"could not|cannot|can't|unable\b)")
    for segment in re.split(r"[;|.]", low):
        if lead.match(segment.strip(" \t([{'\".")):
            return True
    return bool(re.search(
        r"\b(outcome unknown|unknown|not verified|not delivered|"
        r"not sent|not found|not applied|not registered|"
        r"not pasted|not launched|not changed|did not|"
        r"could not|unable to|no evidence|may have landed|"
        # Suffix/embedded failure verdicts: "launch failed",
        # "completed with errors", "success: false" are not
        # success evidence merely for not leading with them.
        r"\w+ (?:failed|failure)|with errors?|errors? occurred|"
        r"(?:success|ok|verified|sent|delivered|complete[d]?)"
        r"\s*[:=]\s*(?:false|no|0)|"
        r"exit (?:code|status) [1-9]\d*|non-?zero|"
        r"not (?:in|at|on|yet|completed|complete|done|finished|"
        r"confirmed|observed|seen|present)|never \w+|"
        r"was not|were not|is not|are not|"
        # Queued/draft/scheduled is not delivered; absent or
        # unchanged is not a measured effect.
        r"still (?:queued|pending|waiting|draft|scheduled|"
        r"unsent|undelivered|loading)|queued|pending delivery|"
        r"draft only|scheduled for|absent from|missing from|"
        r"no \w+ (?:record|evidence|change)|unchanged|"
        r"no-?op|nothing (?:changed|happened|sent)|partially|"
        # Non-states and hedges are not measured delivery:
        # unconfirmed / in progress / awaiting / blocked /
        # skipped / contractions / HTTP failure / retry owed.
        r"unsuccessfully|partial success|unconfirmed|"
        r"confirmation pending|pending confirmation|"
        r"in progress|awaiting|blocked|skipped|"
        r"\w+n't\b|exception|crashed|no response|"
        r"retry (?:required|needed)|needs retry|"
        r"(?:returned|http|status) [45]\d\d|"
        r"assumed|presumed|maybe|possibly|"
        r"appears to have|not attempted|not really|"
        r"wrong (?:person|recipient|file|window|target|"
        r"account|button|tab|app|document|folder|chat|"
        r"thread|conversation)|"
        # A login wall / human check / expired session is a
        # human lane, never verified delivery evidence.
        r"login required|(?:login|sign[- ]in|"
        r"auth(?:entication)?) wall|"
        r"sign in (?:required|to continue)|"
        r"log in (?:required|again|to continue)|"
        r"session expired|logged out|captcha|"
        r"verify you are human|human verification|"
        r"verify your identity|identity verification|"
        r"account (?:restricted|suspended|disabled|locked)|"
        r"paywall|subscription required|"
        r"composer still (?:holds|shows|contains)|"
        r"(?:draft|message) still in (?:the )?composer|"
        r"two-factor|2fa required|otp required|"
        r"still (?:open|showing|visible) (?:after|despite))\b",
        low))


def _is_secret_key(key) -> bool:
    """Secret-labelled mapping key: its bare value is a secret
    even though the value alone carries no label to redact."""
    if not isinstance(key, str):
        return True
    tokens = [t for t in canonical_key(key).split("_") if t]
    if not tokens:
        return True
    # Whole-label credential stores whose tokens alone are
    # ordinary words (dsn, connection_string, webhook_url).
    if tokens in (["dsn"], ["connection", "string"],
                  ["database", "url"], ["webhook", "url"],
                  ["signing"], ["ssh"], ["encryption"],
                  ["decryption"], ["keytab"]):
        return True
    if tokens[-2:] in (["recovery", "phrase"],
                       ["security", "answer"]):
        return True
    # Plural credential labels and credential-bearing
    # connection labels: spelling/plural is not a loophole.
    tokens = [{"codes": "code", "links": "link",
               "keys": "key"}.get(t, t) for t in tokens]
    if "maiden" in tokens:
        return True
    if tokens[-1:] == ["answer"] and any(
            t in ("security", "secret", "question")
            for t in tokens):
        return True
    if "dsn" in tokens:
        return True
    if tokens[-1:] in (["url"], ["uri"]) and any(
            t in ("database", "db", "webhook", "connection",
                  "mongodb", "mongo", "redis", "postgres",
                  "postgresql", "mysql", "amqp", "kafka",
                  "mariadb", "oracle", "mssql", "sqlserver")
            for t in tokens):
        return True
    if tokens[:2] == ["connection", "string"] or \
            tokens[:2] == ["connection", "uri"]:
        return True
    # Plural labels carry the same secret ("secrets",
    # "passwords", "cookies", "tokens" beside the singulars).
    tokens = [t[:-1] if len(t) > 3 and t.endswith("s")
              and t[:-1] in _SECRET_KEY_TOKENS else t
              for t in tokens]
    if tokens == ["key"] or "key" in tokens and any(
            t in _SECRET_KEY_TOKENS or t in (
                "encryption", "decryption", "signing", "master",
                "ssh", "gpg", "pgp", "license", "licence",
                "activation", "recovery", "backup", "deploy",
                "github", "gitlab", "aws", "azure", "gcp",
                "google", "reset", "private") for t in tokens):
        return True
    # verification/recovery/backup/auth code is a credential;
    # verification_status / status_code are not.
    # A magic/reset/login link is itself the credential.
    if "link" in tokens and any(t in (
            "magic", "reset", "login", "signin", "recovery",
            "invite", "activation", "verification")
            for t in tokens):
        return True
    if "code" in tokens and any(t in (
            "verification", "recovery", "backup", "auth", "otp",
            "totp", "mfa", "security", "login") for t in tokens):
        return True
    if not any(t in _SECRET_KEY_TOKENS for t in tokens):
        return False
    # A measurement suffix (token_count, password_length)
    # names a number, not the secret.  An ``id`` suffix only
    # cleanses identifier labels (token_id); session/cookie/
    # auth ids and api_key_id are credential material.
    if tokens[-1] in ("count", "length", "len", "present",
                      "exists", "type", "name"):
        return False
    if tokens[-1] == "id" and not any(
            t in ("password", "secret", "session", "cookie",
                  "auth", "otp", "totp", "jwt", "bearer",
                  "credential", "credentials", "private",
                  "key") for t in tokens):
        return False
    return True


def _flag_value(key, v):
    """Strict-bool normalisation for verdict/safety/failed keys,
    or None when ``key`` is not a flag key."""
    norm = canonical_key(key)
    if norm in _VERDICT_KEYS:
        return v is True
    if norm in _SAFETY_KEYS:
        return v is not False
    if norm in _FAILED_KEYS or norm in _CONTRA_KEYS:
        return v not in (False, None, "", "false", "no", "0")
    return None


def _code_is_failure(value, http=False) -> bool:
    """Nonzero error/exit code, or HTTP >= 400, beside success.
    Zero / 2xx / absent is clean; a corrupt code fails safe."""
    if value is None or value is False or value == "":
        return False
    if isinstance(value, bool):
        return True
    if isinstance(value, str):
        text = value.strip()
        if not re.fullmatch(r"-?\d{1,9}", text):
            return True
        value = int(text)
    if not isinstance(value, (int, float)) \
            or (isinstance(value, float)
                and not math.isfinite(value)):
        return True
    return value >= 400 if http else value != 0


def _metadata_contradiction(meta, depth=0, budget=None) -> bool:
    """Explicit failure anywhere in (bounded, nested) metadata.

    Iterative with a node budget: nesting depth is not a
    loophole (a failed flag four dicts deep still contradicts
    SUCCESS), and hostile nesting cannot exhaust the stack.
    ``verified=False``/``approved`` stay non-contradictions."""
    if budget is None:
        budget = [2000]
    stack = [meta]
    while stack:
        node = stack.pop()
        budget[0] -= 1
        if budget[0] <= 0:
            return True
        if isinstance(node, (list, tuple)):
            stack.extend(islice(node, 50))
            continue
        if not isinstance(node, dict):
            continue
        for raw_key, value in node.items():
            budget[0] -= 1
            if budget[0] <= 0:
                return True
            key = canonical_key(raw_key)
            if key in (_VERDICT_KEYS - {"verified", "approved"}) \
                    and value is not True:
                return True
            if (key in _FAILED_KEYS or key in _CONTRA_KEYS) \
                    and _flag_value(key, value):
                return True
            if key == "landed_unknown" and value is not False:
                return True
            if key == "error" and value not in (None, "", False):
                return True
            if key in _STATUS_KEYS and isinstance(value, str) \
                    and canonical_key(value) \
                    in _FAILURE_STATUS_VALUES:
                return True
            if key in _CODE_KEYS and _code_is_failure(
                    value, http=key in ("http_status",
                                        "status_code")):
                return True
            if isinstance(value, (dict, list, tuple)):
                stack.append(value)
    return False


def metadata_safety_flag(meta) -> bool:
    """Landed / do-not-retry anywhere in (bounded, nested)
    metadata under any spelling; only exactly False is no.
    Iterative: deep nesting is not a retry loophole."""
    budget = [2000]
    stack = [meta]
    while stack:
        node = stack.pop()
        budget[0] -= 1
        if budget[0] <= 0:
            return True
        if isinstance(node, (list, tuple)):
            stack.extend(islice(node, 50))
            continue
        if not isinstance(node, dict):
            continue
        for raw_key, value in node.items():
            budget[0] -= 1
            if budget[0] <= 0:
                return True
            if canonical_key(raw_key) in _SAFETY_KEYS \
                    and value is not False:
                return True
            if isinstance(value, (dict, list, tuple)):
                stack.append(value)
    return False


def _clean_raw(raw, depth=0):
    if not isinstance(raw, dict) or depth > 8:
        return {}
    # Safety/verdict keys survive the 50-key cap wherever they
    # sit: a do_not_retry past the cap must not be truncated
    # away into a blind-retry invitation.  The scan is bounded;
    # truncation itself is named, never silent.
    truncated = len(raw) > 50
    priority = []
    ordinary = []
    # Scan the whole mapping for priority keys: a safety flag
    # past an arbitrary scan bound must not be truncated away
    # into a blind-retry invitation.  Ordinary entries stop
    # being collected once the cap is provably filled.
    for k, v in raw.items():
        if isinstance(k, str) \
                and canonical_key(k) in _PRIORITY_KEYS:
            priority.append((k, v))
        elif len(ordinary) < 50:
            ordinary.append((k, v))
    # Merge priority duplicates by normalised key before the
    # cap, fail-safe per kind, so 51 spellings of ok cannot
    # push the one ok=False (or a safety flag) past the cap.
    merged = {}
    for k, v in priority:
        norm = canonical_key(k)
        if norm not in merged:
            merged[norm] = (k, v)
            continue
        prev_k, prev_v = merged[norm]
        if norm in _VERDICT_KEYS:
            merged[norm] = (prev_k, prev_v is True and v is True)
        elif norm in _SAFETY_KEYS:
            merged[norm] = (prev_k, prev_v is not False
                            or v is not False)
        elif norm in _FAILED_KEYS or norm in _CONTRA_KEYS:
            merged[norm] = (prev_k, bool(
                _flag_value(norm, prev_v)
                or _flag_value(norm, v)))
        elif norm in _STATUS_KEYS:
            # A failure spelling wins over a success one.
            if canonical_key(v) in _FAILURE_STATUS_VALUES:
                merged[norm] = (prev_k, v)
        elif norm in _CODE_KEYS:
            _http = norm in ("http_status", "status_code")
            if _code_is_failure(v, http=_http) and not \
                    _code_is_failure(prev_v, http=_http):
                merged[norm] = (prev_k, v)
        elif norm == "error" and not prev_v and v:
            merged[norm] = (prev_k, v)
    priority = sorted(
        merged.values(),
        key=lambda kv: canonical_key(kv[0])
        not in _SAFETY_KEYS)
    entries = (priority + ordinary)[:50]
    out = {}
    for k, v in entries:
        key = _clean_text(str(k), 100)
        flag = _flag_value(k, v)
        if flag is not None:
            value = flag
        elif _is_secret_key(k if isinstance(k, str) else key):
            value = "[redacted]"
        elif isinstance(v, str):
            value = _clean_text(v, 1000)
        elif isinstance(v, dict):
            value = _clean_raw(v, depth + 1)
        elif isinstance(v, (list, tuple)):
            value = [
                _clean_text(x, 500) if isinstance(x, str)
                else _clean_raw(x, depth + 1)
                if isinstance(x, dict)
                else x if isinstance(x, bool) or x is None
                else x if isinstance(x, int)
                and abs(x) <= 10 ** 15
                else x if isinstance(x, float)
                and math.isfinite(x) else None
                for x in islice(v, 50)
                if isinstance(x, (str, int, float, bool, dict))
                or x is None]
        elif isinstance(v, (int, float, bool)) or v is None:
            value = v if isinstance(v, bool) or v is None or (
                isinstance(v, int) and abs(v) <= 10 ** 15) or (
                isinstance(v, float)
                and math.isfinite(v)) else None
        else:
            value = f"{type(v).__name__} (omitted)"
        if key in out:
            # Cleaned-key collision ("do_not_retry" vs
            # "do_not_retry ", "ok" vs "OK"): merge fail-safe
            # per key kind -- safety/failed flags OR (a later
            # False never erases landed/do-not-retry), verdict
            # flags AND (a later ok=True never erases an
            # earlier ok=False), error keeps any real text.
            norm = canonical_key(key)
            if isinstance(out[key], bool) \
                    and isinstance(value, bool):
                if norm in _VERDICT_KEYS:
                    out[key] = out[key] and value
                else:
                    out[key] = out[key] or value
            elif norm == "error" and not out[key] and value:
                out[key] = value
            continue
        out[key] = value
    if truncated:
        out["_truncated"] = True
    return out


@dataclass
class ActionEvidence:
    """Evidence that an action succeeded or failed.

    Evidence is what distinguishes a verified outcome from an
    "illusion success". At minimum, before/after state hashes
    should differ for state-changing actions.
    """

    before_hash: str = ""
    after_hash: str = ""
    state_changed: bool = False

    # What changed (specific signals)
    window_changed: bool = False
    url_changed: bool = False
    focus_changed: bool = False
    text_appeared: Optional[str] = None
    text_disappeared: Optional[str] = None
    element_appeared: Optional[str] = None
    screenshot_changed: bool = False

    # Raw evidence data (for debugging / repair)
    raw: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        # Corrupt flags ("false"/1/None) are never evidence.
        for f in ("state_changed", "window_changed", "url_changed",
                  "focus_changed", "screenshot_changed"):
            setattr(self, f, getattr(self, f) is True)
        for f in ("before_hash", "after_hash"):
            v = getattr(self, f)
            setattr(self, f, _clean_text(v, 500) if isinstance(v, str) else "")
        for f in ("text_appeared", "text_disappeared", "element_appeared"):
            v = getattr(self, f)
            setattr(self, f, _clean_text(v, 500)
                    if isinstance(v, str) and v.strip() else None)
        self.raw = _clean_raw(self.raw)

    @property
    def has_evidence(self) -> bool:
        """Whether any evidence of change was collected (strict)."""
        return (
            self.state_changed is True
            or self.window_changed is True
            or self.url_changed is True
            or self.focus_changed is True
            or (isinstance(self.text_appeared, str)
                and bool(self.text_appeared.strip()))
            or (isinstance(self.text_disappeared, str)
                and bool(self.text_disappeared.strip()))
            or (isinstance(self.element_appeared, str)
                and bool(self.element_appeared.strip()))
            or self.screenshot_changed is True
            or (isinstance(self.before_hash, str)
                and isinstance(self.after_hash, str)
                and bool(self.before_hash and self.after_hash
                         and self.before_hash != self.after_hash))
        )


@dataclass
class ActionResult:
    """Universal result contract for all FRIDAY actions.

    Usage:
        result = ActionResult.success(
            action="click",
            target="Submit button",
            evidence=ActionEvidence(
                before_hash="abc123",
                after_hash="def456",
                state_changed=True,
                text_appeared="Form submitted",
            ),
        )
    """

    # Core outcome
    status: ActionStatus
    action_type: str
    target: str = ""
    message: str = ""

    # Evidence (required for SUCCESS)
    evidence: ActionEvidence = field(default_factory=ActionEvidence)

    # Timing
    started_at: float = 0.0
    completed_at: float = 0.0
    duration_ms: float = 0.0

    # Error information (for FAILED / NEEDS_REPAIR)
    error: Optional[str] = None
    error_category: Optional[str] = None
    repair_hints: List[str] = field(default_factory=list)

    # Context
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if isinstance(self.status, str) and not isinstance(
                self.status, ActionStatus):
            try:
                self.status = ActionStatus(self.status)
            except ValueError:
                self.status = ActionStatus.FAILED
        elif not isinstance(self.status, ActionStatus):
            self.status = ActionStatus.FAILED
        self.action_type = _clean_text(self.action_type, 200) or "action"
        self.target = _clean_text(self.target, 1000)
        self.message = _clean_text(self.message, 5000)
        self.error = _clean_text(self.error, 2000) if self.error else None
        self.error_category = (_clean_text(self.error_category, 200)
                               if self.error_category else None)
        if not isinstance(self.evidence, ActionEvidence):
            self.evidence = ActionEvidence()
        self.started_at = _finite_nonneg(self.started_at)
        self.completed_at = _finite_nonneg(self.completed_at)
        self.duration_ms = _finite_nonneg(self.duration_ms)
        hints = self.repair_hints if isinstance(
            self.repair_hints, (list, tuple)) else []
        self.repair_hints = [_clean_text(h, 200) for h in islice(hints, 20)
                             if isinstance(h, str) and h.strip()]
        self.metadata = _clean_raw(self.metadata) if isinstance(
            self.metadata, dict) else {}
        if self.status is ActionStatus.SUCCESS \
                and self._contradicted():
            # Direct construction is not a loophole around
            # success(error=...): explicit failure beside a
            # success status is a failure, however it arrived.
            self.status = ActionStatus.FAILED
            if not self.error:
                self.error = ("success contradicted by explicit "
                              "failure metadata")

    def _contradicted(self) -> bool:
        """Explicit failure beside the outcome: an error, a
        not-true ok/success verdict, or a failed flag in
        metadata (raw, so post-construction mutation counts).
        verified=False is NOT a contradiction: dispatched-
        unmeasured success is pinned honest."""
        if self.error not in (None, ""):
            return True
        if isinstance(self.error_category, str) \
                and self.error_category.strip():
            # Every error_category in the codebase names a
            # failure kind; one beside SUCCESS is explicit
            # failure, however it was mutated in.
            return True
        if not isinstance(self.metadata, dict):
            # Corrupt metadata beside SUCCESS: the verdict
            # cannot be proven clean.
            return True
        return _metadata_contradiction(self.metadata)

    @property
    def is_success(self) -> bool:
        """Whether the action succeeded."""
        return self.status is ActionStatus.SUCCESS \
            and not self._contradicted()

    @property
    def verified(self) -> bool:
        """Whether the action outcome is backed by evidence."""
        return self.is_success and isinstance(
            self.evidence, ActionEvidence) \
            and self.evidence.has_evidence is True

    @property
    def needs_repair(self) -> bool:
        """Whether the action failed but repair is possible."""
        return self.status == ActionStatus.NEEDS_REPAIR

    def to_dict(self) -> Dict[str, Any]:
        """Serialize for logging, API responses, telemetry."""
        # Re-clean at serialisation: post-construction mutation
        # must not smuggle raw secrets / unbounded text / a
        # corrupt evidence object into logs or API responses.
        status = self.status if isinstance(
            self.status, ActionStatus) else ActionStatus.FAILED
        if status is ActionStatus.SUCCESS and self._contradicted():
            status = ActionStatus.FAILED
        evidence = self.evidence if isinstance(
            self.evidence, ActionEvidence) else ActionEvidence()
        hints = self.repair_hints if isinstance(
            self.repair_hints, (list, tuple)) else []
        return {
            "status": status.value,
            "action_type": _clean_text(self.action_type, 200)
            or "action",
            "target": _clean_text(self.target, 1000),
            "message": _clean_text(self.message, 5000),
            "success": self.is_success,
            "verified": self.verified,
            "duration_ms": _finite_nonneg(self.duration_ms),
            "error": _clean_text(self.error, 2000)
            if self.error else None,
            "error_category": _clean_text(
                self.error_category, 200)
            if self.error_category else None,
            "repair_hints": [_clean_text(h, 200)
                             for h in islice(hints, 20)
                             if isinstance(h, str) and h.strip()],
            # Landed/do-not-retry metadata must survive
            # serialisation or a consumer re-deciding from the
            # dict could duplicate a landed send/click.
            "metadata": _clean_raw(self.metadata)
            if isinstance(self.metadata, dict) else {},
            "evidence": {
                "before_hash": _clean_text(
                    evidence.before_hash, 500)
                if isinstance(evidence.before_hash, str) else "",
                "after_hash": _clean_text(
                    evidence.after_hash, 500)
                if isinstance(evidence.after_hash, str) else "",
                "state_changed": evidence.state_changed is True,
                "has_evidence": evidence.has_evidence is True,
            },
        }

    # --- Factory Methods ---

    @classmethod
    def success(
        cls,
        action: str,
        target: str = "",
        message: str = "",
        evidence: Optional[ActionEvidence] = None,
        **kwargs: Any,
    ) -> "ActionResult":
        """Create a successful action result."""
        if kwargs.get("error"):
            # success(error=...) is contradictory: never dress
            # an explicit error as a clean success.
            return cls.failed(
                action=action, error=str(kwargs["error"]),
                target=target, evidence=evidence,
                metadata=kwargs.get("metadata", {}))
        now = time.time()
        return cls(
            status=ActionStatus.SUCCESS,
            action_type=action,
            target=target,
            message=message or f"{action} completed successfully",
            evidence=evidence or ActionEvidence(),
            started_at=kwargs.get("started_at", now),
            completed_at=now,
            duration_ms=kwargs.get("duration_ms", 0.0),
            error_category=kwargs.get("error_category"),
            metadata=kwargs.get("metadata", {}),
        )

    @classmethod
    def failed(
        cls,
        action: str,
        error: str,
        target: str = "",
        error_category: Optional[str] = None,
        repair_hints: Optional[List[str]] = None,
        evidence: Optional[ActionEvidence] = None,
        **kwargs: Any,
    ) -> "ActionResult":
        """Create a failed action result."""
        now = time.time()
        return cls(
            status=ActionStatus.FAILED,
            action_type=action,
            target=target,
            message=f"{action} failed: {_clean_text(error, 1000)}",
            error=_clean_text(error, 2000) or "unknown error",
            error_category=error_category,
            repair_hints=repair_hints or [],
            evidence=evidence or ActionEvidence(),
            started_at=kwargs.get("started_at", now),
            completed_at=now,
            duration_ms=kwargs.get("duration_ms", 0.0),
            metadata=kwargs.get("metadata", {}),
        )

    @classmethod
    def timeout(
        cls,
        action: str,
        target: str = "",
        duration_ms: float = 0.0,
        **kwargs: Any,
    ) -> "ActionResult":
        """Create a timeout action result."""
        now = time.time()
        meta = kwargs.get("metadata", {})
        landed = metadata_safety_flag(meta)
        return cls(
            status=ActionStatus.TIMEOUT,
            action_type=action,
            target=target,
            message=f"{action} timed out after {_finite_nonneg(duration_ms):.0f}ms",
            error="Timeout",
            error_category="timeout",
            # A timeout that may have landed must not invite a
            # blind retry (duplicate send/click/type).
            repair_hints=(["check_state", "re_observe"] if landed
                          else ["retry", "increase_timeout",
                                "check_state"]),
            started_at=kwargs.get("started_at", now),
            completed_at=now,
            duration_ms=_finite_nonneg(duration_ms),
            metadata=kwargs.get("metadata", {}),
        )

    @classmethod
    def blocked(
        cls,
        action: str,
        reason: str,
        target: str = "",
        repair_hints: Optional[List[str]] = None,
        **kwargs: Any,
    ) -> "ActionResult":
        """Create a blocked action result (dialog, auth barrier, etc.)."""
        now = time.time()
        return cls(
            status=ActionStatus.BLOCKED,
            action_type=action,
            target=target,
            message=f"{action} blocked: {reason}",
            error=reason,
            error_category="blocked",
            repair_hints=repair_hints or ["dismiss_dialog", "handle_auth"],
            started_at=kwargs.get("started_at", now),
            completed_at=now,
            metadata=kwargs.get("metadata", {}),
        )


class ActionTimer:
    """Context manager for timing action execution.

    Usage:
        with ActionTimer() as timer:
            # perform action
            ...
        result.started_at = timer.started_at
        result.completed_at = timer.completed_at
        result.duration_ms = timer.duration_ms
    """

    def __init__(self) -> None:
        self.started_at: float = 0.0
        self.completed_at: float = 0.0
        self.duration_ms: float = 0.0

    def __enter__(self) -> "ActionTimer":
        self.started_at = time.time()
        self._perf_start = time.perf_counter()
        return self

    def __exit__(self, *args: Any) -> None:
        self.completed_at = time.time()
        self.duration_ms = (time.perf_counter() - self._perf_start) * 1000
