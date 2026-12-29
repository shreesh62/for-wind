"""Auto model lifecycle: models expire, JARVIS already moved.

Catalogues churn weekly and rotation can be silent, so detection
is layered, cheapest first:

1. Catalogue diff (daily, idle, off the task path): added, removed,
   free-mark lost. Presence in a catalogue is not proof of access;
   removal is a signal.
2. Per-model probe / real-call errors, classified by taxonomy:
   410 retired (blacklist now, forced migration), 404 not served
   (quarantine + probe), 429 rate limited (Retry-After), 400
   unsupported parameter (adapter quirk), 401/403 key problem
   (stop, notify, never retry-loop), 5xx/timeout (breaker).
3. Deprecation (RFC 9745) / Sunset (RFC 8594) / Link headers on
   every response: a sunset date schedules migration *before* it.
4. Behavioural drift: empty responses, tool-JSON breakage,
   latency doubling, golden-task score drop = soft deprecation.

Promotion path per role chain: active -> watch -> canary (golden
tasks, synthetic/public data only, idle) -> shadow (small share of
low-stakes public calls) -> promoted, previous kept as rollback.
Forced migration on 410 needs no approval to keep working;
approval is needed only if privacy class or cost would change
(free -> paid is never automatic). Embeddings never silent-swap:
a new index is built side-by-side and switched atomically.
User pins are respected until the pinned model dies, then the
user is notified and migration proceeds.

Notifications are plain language for the panel; history is kept.

Audit-catalog21 hardening: every external signal here (catalogue
ids, headers, runner results, promotion thresholds) is treated
as untrusted input. Unknown/malformed must never read as
"everything removed" or "gate passed": parsers fail closed,
numeric gates reject NaN/inf/out-of-range, a model that left
the catalogue or lost its free mark cannot be pinned, canaried
into shadow, promoted or rolled back to, and all bookkeeping
(notifications, catalogues, shadow samples, chains) is bounded.
"""

from __future__ import annotations

import math
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

from friday.router.providers import Role

# Bounds: a hostile/broken provider response must not grow
# in-memory state or notification history without limit.
_MAX_ID_LEN = 256
# Matches the vault catalogue row cap: a proven-complete
# snapshot must be stored whole, never silently truncated
# (truncation would make later diffs read unseen models as
# removed). Still a hard bound.
_MAX_CATALOGUE_IDS = 10000
_MAX_CHAIN_ENTRIES = 128
_MAX_NOTIFICATIONS = 200
_MAX_NOTIFICATION_LEN = 500
_MAX_SHADOW_SAMPLES = 100
_MAX_SHADOW_KEYS = 256
_MAX_CATALOGUE_PROVIDERS = 128
_MAX_HEADER_LEN = 4096
_MAX_SUCCESSOR_LEN = 512
# 2100-01-01 UTC: sunset/deprecation dates beyond this are
# garbage, not a migration schedule.
_MAX_EPOCH = 4102444800.0
_STATES = ("active", "watch", "canary", "shadow", "retired")


from friday.verdict import FAILURE_STATUSES as _FAILURE_STATUSES  # noqa: F401  re-exported
from friday.verdict import canon as _canon
from friday.verdict import claim_ok as _claim_ok  # noqa: F401  re-exported
from friday.verdict import flag_set as _flag_set  # noqa: F401  re-exported
from friday.verdict import record_failure as _record_failure  # noqa: F401  re-exported

def _finite(value: Any) -> Optional[float]:
    """Finite float or None. Only real numbers count: bools
    and numeric strings are not gate values here."""
    if isinstance(value, bool) or not isinstance(
            value, (int, float)):
        return None
    try:
        out = float(value)
    except (OverflowError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _finite_text(value: str) -> Optional[float]:
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) else None


def _clean_text(value: Any, limit: int = _MAX_NOTIFICATION_LEN) -> str:
    # Never str() arbitrary objects into notifications.
    text = value if isinstance(value, str) else ""
    from friday.router.adapter import redact
    text = redact(text[:20000])
    text = "".join(c if c >= " " and c != "\x7f" else " "
                   for c in text)
    return " ".join(text.split())[:limit]


_ID_ASCII_RE = re.compile(r"[!-~]+")


def _clean_id(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    if len(value) <= _MAX_ID_LEN \
            and _ID_ASCII_RE.fullmatch(value):
        # Printable ASCII: NFKC is the identity, no format
        # characters, nothing to strip (the routing hot
        # path's provider/model ids).
        return value
    import unicodedata as _ud
    text = "".join(
        ch for ch in _ud.normalize("NFKC", value.strip())
        if _ud.category(ch) != "Cf")
    if not text or len(text) > _MAX_ID_LEN:
        return None
    if any(c <= " " or c == "\x7f" for c in text):
        return None
    return text


def _clean_ids(values: Any) -> List[str]:
    """De-duplicated valid ids, order preserved, bounded.

    A bare string is one id, never an iterable of characters;
    non-strings and unhashable rows are dropped, not coerced
    into phantom model names."""
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, (list, tuple, set, frozenset)):
        return []
    out: List[str] = []
    seen = set()
    for value in values:
        cleaned = _clean_id(value)
        if cleaned is None or cleaned in seen:
            continue
        seen.add(cleaned)
        out.append(cleaned)
        if len(out) >= _MAX_CATALOGUE_IDS:
            break
    return out


# ---------------------------------------------------------------- taxonomy
@dataclass
class ErrorClass:
    kind: str            # retired|not_served|rate_limited|quirk|
                         # key_invalid|server|timeout|empty|malformed|ok
    action: str          # what the router does about it
    retry_after_s: Optional[float] = None
    sunset_at: Optional[float] = None
    successor: str = ""


def _parse_epoch(value: str) -> Optional[float]:
    """HTTP-date / ISO-8601 / @unix -> bounded epoch or None."""
    text = value.strip()
    if not text:
        return None
    if text.startswith("@"):
        epoch = _finite_text(text[1:])
        if epoch is not None and 0 <= epoch <= _MAX_EPOCH:
            return epoch
        return None
    for parser in (parsedate_to_datetime,):
        try:
            dt = parser(text)
        except (TypeError, ValueError):
            dt = None
        if dt is not None:
            try:
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                epoch = dt.timestamp()
            except (OverflowError, OSError, ValueError):
                return None
            if math.isfinite(epoch) and 0 <= epoch <= _MAX_EPOCH:
                return epoch
            return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        epoch = dt.timestamp()
    except (OverflowError, OSError, ValueError):
        return None
    if math.isfinite(epoch) and 0 <= epoch <= _MAX_EPOCH:
        return epoch
    return None


def _clean_successor(url: str) -> str:
    """Successor links are shown to the user; only plain https
    URLs survive (no javascript:/data:/file:, no credentials,
    no protocol-relative or control-char tricks)."""
    text = (url or "").strip()
    if not text or len(text) > _MAX_SUCCESSOR_LEN:
        return ""
    if any(c <= " " or c == "\x7f" for c in text):
        return ""
    try:
        parts = urlsplit(text)
    except ValueError:
        return ""
    if parts.scheme != "https" or not parts.hostname:
        return ""
    if parts.username or parts.password:
        return ""
    # Query/fragment never shown: they are where tokens ride.
    host = parts.hostname.lower()
    netloc = f"[{host}]" if ":" in host else host
    try:
        if parts.port:
            netloc += f":{parts.port}"
    except ValueError:
        return ""
    return f"https://{netloc}{parts.path or ''}"


def parse_deprecation_headers(headers: Dict[str, str],
                              now: Optional[float] = None) -> dict:
    """Deprecation/Sunset/Link/Retry-After, case-insensitive.

    Header names/values from a provider are untrusted: non-string
    values, NaN/inf/overflow numbers and non-https successor
    links are ignored (unknown), never crash and never read as
    a schedule or an instant retry."""
    now_value = _finite(now)
    now = time.time() if now_value is None else now_value
    lowered: Dict[str, str] = {}
    if isinstance(headers, dict):
        for key, value in list(headers.items())[:512]:
            if not isinstance(key, str):
                continue
            name = _canon(key).replace("_", "-")
            if isinstance(value, str):
                text = value[:_MAX_HEADER_LEN]
            elif isinstance(value, (int, float)) \
                    and not isinstance(value, bool) \
                    and _finite(value) is not None:
                text = repr(float(value))
            else:
                continue
            if name in lowered and lowered[name] != text:
                # Conflicting duplicate header identity is
                # ambiguous evidence: neither value wins,
                # except sunset/retry where the conservative
                # (earliest/longest) reading is kept below via
                # a sentinel the parsers treat as unknown.
                lowered[name] = "\x00ambiguous"
            else:
                lowered[name] = text
    out: Dict[str, Any] = {"deprecated_at": None, "sunset_at": None,
                           "successor": "", "retry_after_s": None}
    dep = lowered.get("deprecation", "").strip()
    if dep.lower() == "true":
        out["deprecated_at"] = now
    elif dep:
        out["deprecated_at"] = _parse_epoch(dep)
    sunset = lowered.get("sunset", "").strip()
    if sunset:
        out["sunset_at"] = _parse_epoch(sunset)
    link = lowered.get("link", "")
    for part in link.split(","):
        m = re.search(r"<([^>]+)>\s*;\s*rel=\"?([^\"]+)\"?", part)
        if not m:
            continue
        rels = m.group(2).strip().lower().split()
        if any(rel in ("successor-version", "deprecation",
                       "sunset") for rel in rels):
            successor = _clean_successor(m.group(1))
            if successor:
                out["successor"] = successor
    retry = lowered.get("retry-after", "").strip()
    if retry:
        seconds = _finite_text(retry)
        if seconds is not None:
            # Negative/NaN/inf is garbage, not "retry in 1s"
            # and not "wait an hour": unknown.
            if seconds >= 0:
                out["retry_after_s"] = min(3600.0,
                                           max(1.0, seconds))
        else:
            epoch = _parse_epoch(retry)
            if epoch is not None:
                out["retry_after_s"] = min(
                    3600.0, max(1.0, epoch - now))
    return out


def classify_error(status: int, headers: Optional[Dict[str, str]] = None,
                   *, detail: str = "", empty: bool = False,
                   tool_valid: bool = True,
                   now: Optional[float] = None) -> ErrorClass:
    parsed = parse_deprecation_headers(headers or {}, now)
    sunset = parsed["sunset_at"]
    successor = parsed["successor"]
    # Status/detail arrive from transports; coerce defensively
    # so a malformed value classifies instead of crashing the
    # caller on the task path.
    status_value = _finite(status)
    status = int(status_value) if status_value is not None \
        and float(status_value).is_integer() else 0
    detail_text = detail[:2000] if isinstance(detail, str) else ""
    if status == 200 and empty is True:
        return ErrorClass("empty", "breaker_and_fallback",
                          sunset_at=sunset, successor=successor)
    if status == 200 and tool_valid is not True:
        return ErrorClass("malformed", "breaker_and_fallback",
                          sunset_at=sunset, successor=successor)
    if status == 200:
        return ErrorClass("ok", "none", sunset_at=sunset,
                          successor=successor)
    if status == 410:
        return ErrorClass("retired", "blacklist_and_forced_migration",
                          sunset_at=sunset, successor=successor)
    if status == 404 and ("data_policy" in _canon(detail_text)
                          or "data_collection" in _canon(detail_text)):
        # OpenRouter free endpoints refuse data_collection=deny
        # (verified live 2026-12-20: 404 "No endpoints found
        # matching your data policy"). Privacy is NOT weakened
        # to retry: quarantine this model and fall back (NVIDIA
        # direct preferred in routing), with the reason surfaced.
        return ErrorClass("privacy_policy_unavailable",
                          "quarantine_and_fallback",
                          sunset_at=sunset, successor=successor)
    if status == 404:
        return ErrorClass("not_served", "quarantine_and_probe",
                          sunset_at=sunset, successor=successor)
    if status in (400, 403, 429) and any(
            phrase in _canon(detail_text) for phrase in (
                # Card/payment-method/deposit gates and
                # plan-exclusion wording are the 402 fact
                # with another status: quarantine, never
                # key-invalid, strip-retry or cooldown.
                "card_required", "payment_method",
                "insufficient_funds", "enterprise_plan",
                "billing_not_enabled", "prepaid_balance",
                "wallet_balance", "deposit_required",
                "card_on_file", "does_not_include",
                "add_a_payment", "wallet_required",
                "balance_required", "add_credits",
                "upgrade_required", "subscription_expired",
                "not_included_in_free",
                "free_plan_does_not", "paid_access",
                "nonpayment", "non_payment",
                "invoice_overdue", "outstanding_balance",
                "premium_model", "paid_subscription",
                "requires_a_paid", "credits_depleted",
                "balance_depleted", "funds_depleted",
                "wallet_empty", "payment_declined",
                "card_declined", "free_access_ended",
                "trial_ended", "credits_drained",
                "balance_drained", "funds_exhausted",
                "wallet_drained", "account_empty",
                "payment_rejected", "card_rejected",
                "transaction_declined", "billing_declined",
                "free_quota_ended", "free_tier_ended",
                "trial_finished", "credits_finished",
                "balance_finished", "quota_drained",
                "credits_used_up", "balance_used_up",
                "funds_used_up", "wallet_used_up",
                "quota_used_up", "payment_failed",
                "card_failed", "transaction_failed",
                "billing_failed", "free_access_finished",
                "free_quota_finished", "trial_used_up")):
        return ErrorClass("not_served", "quarantine_and_probe",
                          sunset_at=sunset, successor=successor)
    if status == 429 and any(
            phrase in _canon(detail_text) for phrase in (
                "insufficient_credits", "payment_required",
                "insufficient_balance", "out_of_credits",
                "billing_required", "no_credits",
                "trial_expired", "credits_expired",
                "paid_account", "non_payment")):
        # A 429 naming an empty wallet is the 402 fact, not
        # a cooldown: retrying after Retry-After re-hits the
        # same paywall. Quarantine like payment required.
        return ErrorClass("not_served", "quarantine_and_probe",
                          sunset_at=sunset, successor=successor)
    if status == 429:
        return ErrorClass("rate_limited", "cooldown",
                          retry_after_s=parsed["retry_after_s"],
                          sunset_at=sunset, successor=successor)
    if status == 400 and "degraded" in _canon(detail_text):
        # Real NVIDIA test 2026-12-20: nemotron-3-ultra returned
        # 400 DEGRADED function cannot be invoked. Not a param
        # quirk; breaker + fallback, never strip-and-retry.
        return ErrorClass("degraded", "breaker_and_fallback",
                          sunset_at=sunset, successor=successor)
    if status == 413:
        # Payload too large is request-shaped like a context
        # overflow: fall back, never strip-retry or blame
        # the breaker's health.
        return ErrorClass("context_too_long",
                          "breaker_and_fallback",
                          sunset_at=sunset, successor=successor)
    if status == 400 and any(
            phrase in _canon(detail_text) for phrase in (
                "insufficient_credits", "payment_required",
                "insufficient_quota", "quota_exceeded",
                "billing_required", "insufficient_balance",
                "balance_too_low", "add_funds", "top_up",
                "out_of_credits", "no_credits",
                "free_tier", "free_quota",
                "requires_subscription",
                "subscription_required", "paid_plan",
                "upgrade_to", "upgrade_your", "trial_expired",
                "trial_has_expired", "free_trial",
                "credits_expired", "paid_account",
                "non_payment")):
        # Credits/payment refusal in a 400 is the 402 fact
        # with another status: quarantine, never strip a
        # parameter and resend into the same paywall.
        return ErrorClass("not_served", "quarantine_and_probe",
                          sunset_at=sunset, successor=successor)
    if status in (400, 403) and any(
            phrase in _canon(detail_text) for phrase in (
                # A dead model named in the detail is the
                # retired fact with another status; a
                # deprecated *parameter* stays a quirk below.
                "model_is_deprecated", "model_deprecated",
                "deprecated_model", "model_has_been_retired",
                "model_retired", "retired_model",
                "model_end_of_life", "end_of_life",
                "model_discontinued", "discontinued_model",
                "model_sunset", "sunset_model",
                "model_no_longer",
                "no_longer_available", "model_is_obsolete",
                "model_obsolete", "obsolete_model",
                "model_withdrawn", "withdrawn_model",
                "model_decommissioned",
                "decommissioned_model", "model_was_removed",
                "model_has_been_removed", "model_removed",
                "removed_model", "model_is_gone",
                "model_is_dead", "model_dead", "dead_model",
                "model_killed", "killed_model",
                "model_terminated", "terminated_model",
                "model_revoked", "revoked_model",
                "model_shut_down", "model_shutdown",
                "model_phased_out", "phased_out_model",
                "support_ended_for", "model_mothballed",
                "mothballed_model", "model_shelved",
                "shelved_model", "model_scrapped",
                "scrapped_model", "model_sunsetted",
                "model_archived", "archived_model",
                "model_delisted", "delisted_model",
                "support_withdrawn_for")):
        return ErrorClass(
            "retired", "blacklist_and_forced_migration",
            sunset_at=sunset, successor=successor)
    if status == 400 and any(
            phrase in _canon(detail_text) for phrase in (
                "unknown_model", "model_not_supported",
                "unsupported_model", "model_not_found",
                "credits_exhausted", "quota_exhausted",
                "free_credits", "not_served_by",
                "model_not_served", "no_providers_available",
                "no_such_model", "model_unknown",
                "unrecognized_model",
                "model_not_recognized",
                "endpoint_not_found",
                "deployment_not_found",
                "no_provider_available",
                "no_provider_serves", "invalid_model",
                "model_does_not_exist",
                "does_not_exist", "model_unavailable",
                "unavailable_model", "model_missing",
                "missing_model", "no_such_endpoint",
                "endpoint_unknown", "unknown_endpoint",
                "route_not_found", "deployment_unknown",
                "route_unknown", "unknown_route",
                "no_deployment_serves",
                "deployment_missing")):
        return ErrorClass("not_served", "quarantine_and_probe",
                          sunset_at=sunset, successor=successor)
    if status == 400 and any(
            phrase in _canon(detail_text) for phrase in (
                "context_length", "maximum_context",
                "too_many_tokens", "token_limit",
                "prompt_is_too_long", "input_too_long")):
        # Request-shaped, not a param quirk and not an
        # outage: fall back (a larger-context model may fit)
        # without strip-retrying the same oversized prompt
        # or counting it against the breaker's health.
        return ErrorClass("context_too_long",
                          "breaker_and_fallback",
                          sunset_at=sunset, successor=successor)
    if status == 400:
        return ErrorClass("quirk", "strip_param_once",
                          sunset_at=sunset, successor=successor)
    if status == 408:
        return ErrorClass("timeout", "breaker_and_fallback",
                          sunset_at=sunset, successor=successor)
    if status == 402:
        # Payment required / credits exhausted: this route
        # cannot serve on the free lane. Quarantine the model
        # (retrying every request burns nothing but time and
        # hides the honest unavailable), never key-invalid.
        return ErrorClass("not_served", "quarantine_and_probe",
                          sunset_at=sunset, successor=successor)
    if status == 403 and any(
            phrase in _canon(detail_text) for phrase in (
                "entitled", "entitlement", "model_not_available",
                "model_not_served", "no_access_to_model",
                "model_access", "not_available_for_this_account",
                "not_available_on_your_plan", "your_plan",
                "subscription", "upgrade_your", "for_this_model",
                "access_to_this_model", "insufficient_credits",
                "insufficient_quota", "quota_exceeded",
                "quota_exhausted", "billing",
                "payment_required", "upgrade_to",
                "paid_plan", "pro_plan",
                "insufficient_balance", "balance_too_low",
                "add_funds", "top_up", "out_of_credits",
                "no_credits", "free_tier", "free_quota",
                "requires_subscription",
                "subscription_required", "trial_expired",
                "trial_has_expired", "free_trial",
                "credits_expired", "paid_account",
                "non_payment")):
        # Per-model entitlement 403: the key may serve other
        # models fine. Quarantine this model, do not disable
        # the route as key-invalid until key replacement.
        return ErrorClass("not_served", "quarantine_and_probe",
                          sunset_at=sunset, successor=successor)
    if status in (401, 403):
        return ErrorClass("key_invalid", "disable_until_key_change",
                          sunset_at=sunset, successor=successor)
    if status == 0:
        return ErrorClass("timeout", "breaker_and_fallback",
                          sunset_at=sunset, successor=successor)
    if status >= 500:
        return ErrorClass("server", "breaker_and_fallback",
                          sunset_at=sunset, successor=successor)
    return ErrorClass("server", "breaker_and_fallback",
                      sunset_at=sunset, successor=successor)


# ---------------------------------------------------------------- catalogue
@dataclass
class CatalogueDiff:
    provider: str
    added: List[str] = field(default_factory=list)
    removed: List[str] = field(default_factory=list)
    free_mark_lost: List[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(_clean_ids(self.added) or _clean_ids(self.removed)
                    or _clean_ids(self.free_mark_lost))

    def to_dict(self) -> dict:
        from friday.secrets_text import redact as _redact
        return {"provider": _redact(_clean_text(
                    self.provider, _MAX_ID_LEN)),
                "added": [_redact(x) for x in _clean_ids(self.added)],
                "removed": [_redact(x)
                            for x in _clean_ids(self.removed)],
                "free_mark_lost": [_redact(x) for x in
                                   _clean_ids(self.free_mark_lost)]}


def diff_catalogue(provider: str, previous: Sequence[str],
                   current: Sequence[str],
                   *, free_previous: Optional[Sequence[str]] = None,
                   free_current: Optional[Sequence[str]] = None
                   ) -> CatalogueDiff:
    def _materialise(seq):
        if seq is None or isinstance(seq, (list, tuple, set,
                                           frozenset, str)):
            return seq
        try:
            import itertools as _it
            return list(_it.islice(iter(seq), 10001))
        except TypeError:
            return []
    previous, current = _materialise(previous), _materialise(current)
    free_previous = _materialise(free_previous)
    free_current = _materialise(free_current)
    for _seq in (previous, current, free_previous, free_current):
        if _seq is not None and isinstance(
                _seq, (list, tuple, set, frozenset)) \
                and len(_seq) > 10000:
            # Over-cap catalogue input truncated to 10000
            # would read unseen models as removed.
            return CatalogueDiff(
                _clean_text(provider, _MAX_ID_LEN), [], [], [])
    prev = set(_clean_ids(previous))
    cur = set(_clean_ids(current))
    lost: List[str] = []
    if free_previous is not None and free_current is not None:
        lost = sorted((set(_clean_ids(free_previous))
                       - set(_clean_ids(free_current))) & cur)
    return CatalogueDiff(_clean_text(provider, _MAX_ID_LEN),
                         sorted(cur - prev),
                         sorted(prev - cur), lost)


# ---------------------------------------------------------------- canary
@dataclass
class GoldenTask:
    role: Role
    name: str
    prompt: str
    expect_contains: Sequence[str] = ()
    expect_tool: str = ""
    max_latency_s: float = 10.0


# Synthetic/public prompts only -- canary never touches user data.
GOLDEN_TASKS: List[GoldenTask] = [
    GoldenTask(Role.PLANNER, "decompose",
               "List 3 steps to plan a birthday party. Number them.",
               expect_contains=("1", "2", "3")),
    GoldenTask(Role.EXECUTOR, "tool_exact",
               "Call ping with ok=true.", expect_tool="ping"),
    GoldenTask(Role.CODER, "patch",
               "Write a Python function add(a,b) returning a+b.",
               expect_contains=("def add", "return")),
    GoldenTask(Role.VISION, "describe",
               "Describe this fixture image in one word: a red square.",
               expect_contains=("red",)),
    GoldenTask(Role.ANSWER, "answer_short",
               "Why is the sky blue? Answer in two short sentences.",
               expect_contains=("blue",)),
    GoldenTask(Role.CLASSIFIER, "intent_en",
               "Classify as email or research: check my inbox",
               expect_contains=("email",)),
    GoldenTask(Role.CLASSIFIER, "intent_hinglish",
               "Classify as email or research: mera inbox check karo",
               expect_contains=("email",)),
    GoldenTask(Role.EMBEDDINGS, "recall",
               "embed: the cat sat on the mat",
               expect_contains=("vector",)),
]


@dataclass
class CanaryResult:
    provider: str
    model: str
    role: Role
    passed: int
    total: int
    tool_valid: bool
    p95_latency_s: float
    score: float
    incomplete: bool = False

    @property
    def ok(self) -> bool:
        return isinstance(self.total, int) \
            and not isinstance(self.total, bool) \
            and isinstance(self.passed, int) \
            and not isinstance(self.passed, bool) \
            and 0 < self.passed == self.total \
            and self.tool_valid is True \
            and self.incomplete is False

    def to_dict(self) -> dict:
        p95 = _finite(self.p95_latency_s)
        score = _finite(self.score)
        def _count(v):
            return v if isinstance(v, int) and not isinstance(v, bool) \
                and 0 <= v <= 100000 else 0
        from friday.secrets_text import redact as _redact
        return {"provider": _redact(_clean_text(
                    self.provider, _MAX_ID_LEN)),
                "model": _redact(_clean_text(self.model, 256)),
                "role": self.role.value if isinstance(self.role, Role)
                else "", "passed": _count(self.passed),
                "total": _count(self.total),
                "tool_valid": self.tool_valid is True,
                "p95_latency_s": round(p95, 3) if p95 is not None
                else None,
                "score": round(max(0.0, min(score, 1.0)), 3) if score is not None
                else 0.0, "ok": self.ok,
                "incomplete": self.incomplete is not False}


# Runner: (task) -> (text, tool_name, tool_valid, latency_s)
CanaryRunner = Callable[[GoldenTask], Tuple[str, str, bool, float]]


def run_canary(provider: str, model: str, role: Role,
               runner: CanaryRunner,
               tasks: Optional[Sequence[GoldenTask]] = None,
               runs: int = 1) -> CanaryResult:
    # runs/tasks bound real runner calls: a huge or non-finite
    # runs value must not burn provider quota in a loop.
    runs_value = _finite(runs)
    if runs_value is not None and runs_value < 1:
        # Explicit zero/negative runs is no evidence: never
        # execute the runner once anyway and call it a pass.
        # (Corrupt NaN runs defaulting to one run is pinned.)
        return CanaryResult(provider, model, role, 0, 0,
                            False, 0.0, 0.0, incomplete=True)
    runs = min(5, max(1, int(runs_value))) \
        if runs_value is not None else 1
    raw_tasks = GOLDEN_TASKS if tasks is None else tasks
    incomplete = isinstance(raw_tasks, (list, tuple)) \
        and len(raw_tasks) > 512
    try:
        raw_list = list(raw_tasks)[:512] \
            if isinstance(raw_tasks, (list, tuple)) else []
    except TypeError:
        raw_list = []
    suite = []
    seen_tasks = set()
    for task in raw_list:
        if not isinstance(task, GoldenTask) or task.role is not role:
            continue
        identity = (task.name, task.prompt,
                    task.expect_contains
                    if isinstance(task.expect_contains,
                                  (str, tuple)) else (),
                    task.expect_tool)
        if identity in seen_tasks:
            continue  # duplicate task, duplicate evidence
        seen_tasks.add(identity)
        suite.append(task)
        if len(suite) > 64:
            # Over-cap suite truncated to 64 would read a
            # subset score as the whole-suite verdict.
            incomplete = True
            suite = suite[:64]
            break
    # Materialise expectations once: a generator would be
    # exhausted after the first run and pass vacuously after.
    expects_by_task = []
    for task in suite:
        expects = task.expect_contains
        if isinstance(expects, str):
            expects = (expects,)
        # Blank expectations match every text: they are no
        # expectation at all, never vacuous evidence.
        expects_by_task.append(tuple(
            e for e in (expects or ())
            if isinstance(e, str) and e.strip()))
    passed = 0
    total = 0
    tool_valid = True
    latencies: List[float] = []
    for _ in range(runs):
        for task, expects in zip(suite, expects_by_task):
            total += 1
            try:
                text, tool_name, valid, latency = runner(task)
            except Exception:
                valid, text, tool_name, latency = False, "", "", 99.0
            latency_value = _finite(latency)
            if latency_value is None or latency_value < 0:
                # NaN/inf/negative latency is a broken sample,
                # never a fast pass.
                valid, latency_value = False, 99.0
            latencies.append(latency_value)
            valid = valid is True
            tool_valid = tool_valid and valid
            max_latency = _finite(task.max_latency_s)
            ok = valid and max_latency is not None \
                and max_latency >= 0 \
                and latency_value <= max_latency
            if task.expect_tool:
                ok = ok and tool_name == task.expect_tool
            if isinstance(text, str) and len(text) > 1000000:
                ok = False
                text = ""
            lowered = text.lower() if isinstance(text, str) else ""
            # A task with no expectations and no tool check
            # proves nothing: it cannot pass vacuously.
            ok = ok and bool(expects or task.expect_tool) and all(
                isinstance(s, str) and s.lower() in lowered
                for s in (expects or ()))
            if ok:
                passed += 1
    latencies.sort()
    p95 = latencies[int(0.95 * (len(latencies) - 1))] if latencies else 0.0
    score = passed / total if total else 0.0
    return CanaryResult(provider, model, role, passed, total,
                        tool_valid, p95, score,
                        incomplete=incomplete)


# ---------------------------------------------------------------- lifecycle
@dataclass
class ChainEntry:
    provider: str
    model: str
    state: str = "active"   # active|watch|canary|shadow|retired
    quality: float = 0.5
    sunset_at: Optional[float] = None
    pinned: bool = False

    def key(self) -> Tuple[str, str]:
        return (self.provider, self.model)

    def to_dict(self) -> dict:
        quality = _finite(self.quality)
        sunset = _finite(self.sunset_at)
        return {"provider": _clean_id(self.provider) or "",
                "model": _clean_id(self.model) or "",
                "state": _canon(self.state)
                if _canon(self.state) in _STATES else "watch",
                "quality": min(1.0, max(0.0, quality))
                if quality is not None else 0.5,
                "sunset_at": sunset
                if sunset is not None and 0 <= sunset <= _MAX_EPOCH
                else None,
                "pinned": self.pinned is True}


@dataclass
class Notification:
    text: str
    at: float = field(default_factory=time.time)
    kind: str = "lifecycle"

    def to_dict(self) -> dict:
        at = _finite(self.at)
        return {"text": _clean_text(self.text),
                "at": at if at is not None else 0.0,
                "kind": _clean_text(self.kind, 64) or "lifecycle"}


class Lifecycle:
    """Role chains + promotion state machine + notifications.

    Invariants enforced here, whatever the caller seeded:
    at most one ``active`` and one ``pinned`` entry per role;
    a model that left its catalogue or lost its free mark
    (``_unavailable``) is unpinned, held on watch, and cannot
    be canaried into shadow, promoted or rolled back to until
    a later catalogue shows it present (and, for free-loss,
    free again); retired and past-sunset models likewise.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.chains: Dict[Role, List[ChainEntry]] = {
            role: [] for role in Role}
        self.rollback: Dict[Role, Optional[ChainEntry]] = {
            role: None for role in Role}
        self.notifications: List[Notification] = []
        self.catalogues: Dict[str, List[str]] = {}
        # Ids last known free per provider. A model whose free
        # status becomes unknown stays in here (unknown is not
        # lost); only known-not-free removes it.
        self.free_catalogues: Dict[str, List[str]] = {}
        self._shadow: Dict[Tuple[Role, str, str], List[bool]] = {}
        # (provider, model) -> "removed" | "free_lost"
        self._unavailable: Dict[Tuple[str, str], str] = {}

    # -- helpers ---------------------------------------------------------
    def _entry(self, role: Role, provider: str,
               model: str) -> Optional[ChainEntry]:
        matches = [entry for entry in self.chains.get(role, [])
                   if isinstance(entry, ChainEntry)
                   and entry.key() == (provider, model)]
        if not matches:
            return None
        # Duplicate rows for one identity are ambiguous: a
        # retired/blocked duplicate is evidence about the
        # model, so it wins over a healthy first match.
        for entry in matches:
            if self._blocked_reason(entry):
                return entry
        return matches[0]

    def _blocked_reason(self, entry: ChainEntry,
                        now: Optional[float] = None) -> str:
        if _canon(entry.state) == "retired":
            return "retired"
        reason = self._unavailable.get(entry.key())
        if reason:
            return reason
        sunset = _finite(entry.sunset_at)
        now_value = _finite(now)
        if sunset is not None and sunset <= (
                time.time() if now_value is None else now_value):
            return "sunset_passed"
        return ""

    def blocked_reason(self, provider: str, model: str,
                       role: Optional[Role] = None,
                       now: Optional[float] = None) -> str:
        """Why routing must not select this model, or "".

        Catalogue removal / free-loss is provider-global; retired
        and past-sunset are read from the role chain when given
        (any chain otherwise). A plain ``watch`` state (seeded
        non-primary, canary successor) is NOT blocked: routing
        candidates come from the registry, and watch models are
        legitimate fallbacks until a signal above fires.
        """
        provider_id = _clean_id(provider)
        model_id = _clean_id(model)
        if provider_id is None or model_id is None:
            return "invalid_model"
        reason = self._unavailable.get((provider_id, model_id))
        if reason:
            return reason
        roles = [role] if role is not None else list(self.chains)
        for chain_role in roles:
            entry = self._entry(chain_role, provider_id, model_id)
            if entry is not None:
                reason = self._blocked_reason(entry, now)
                if reason:
                    return reason
        return ""

    def blocked_map(self, role: Role,
                    now: Optional[float] = None
                    ) -> Dict[Tuple[str, str], str]:
        """{(provider, model): reason} for one role chain,
        in one pass, for a routing decision.

        blocked_reason() per candidate rescanned the whole
        chain (13 candidates x 18 entries, suite7 routing
        flake).  Semantics match blocked_reason exactly for
        printable-ASCII ids (where _clean_id is the
        identity): catalogue-unavailable reasons win over
        chain reasons, and a blocked duplicate entry wins
        over a healthy one (first blocked duplicate's
        reason).  Callers fall back to blocked_reason for
        ids _clean_id would transform."""
        reasons: Dict[Tuple[str, str], str] = {}
        for entry in self.chains.get(role, []):
            if not isinstance(entry, ChainEntry):
                continue
            key = entry.key()
            if key in reasons:
                continue
            reason = self._blocked_reason(entry, now)
            if reason:
                reasons[key] = reason
        for key, reason in self._unavailable.items():
            if reason:
                reasons[key] = reason
        return reasons

    def _activate(self, role: Role, entry: ChainEntry) -> None:
        """Sole active for the role, first in chain order."""
        for other in self.chains.get(role, []):
            if other is not entry and other.state == "active":
                other.state = "watch"
        entry.state = "active"
        chain = self.chains[role]
        chain.remove(entry)
        chain.insert(0, entry)

    # -- chain management ---------------------------------------------
    def set_chain(self, role: Role,
                  entries: Sequence[ChainEntry]) -> None:
        if role not in self.chains:
            return
        cleaned: List[ChainEntry] = []
        seen = set()
        active_seen = False
        pinned_seen = False
        for entry in entries or []:
            if not isinstance(entry, ChainEntry):
                continue
            provider = _clean_id(entry.provider)
            model = _clean_id(entry.model)
            if provider is None or model is None:
                continue
            if (provider, model) in seen:
                continue
            seen.add((provider, model))
            entry.provider, entry.model = provider, model
            entry.state = _canon(entry.state)
            if entry.state not in _STATES:
                entry.state = "watch"
            if entry.state == "active":
                if active_seen:
                    # Seeded chains marked every model active;
                    # only the first (best) one is.
                    entry.state = "watch"
                else:
                    active_seen = True
            if entry.state == "retired" or self._blocked_reason(entry):
                entry.pinned = False
                if entry.state == "active":
                    entry.state = "watch"
                    active_seen = False
            entry.pinned = entry.pinned is True
            if entry.pinned:
                if pinned_seen:
                    entry.pinned = False
                else:
                    pinned_seen = True
            quality = _finite(entry.quality)
            entry.quality = min(1.0, max(0.0, quality)) \
                if quality is not None else 0.5
            sunset = _finite(entry.sunset_at)
            entry.sunset_at = sunset if sunset is not None \
                and 0 <= sunset <= _MAX_EPOCH else None
            cleaned.append(entry)
            if len(cleaned) >= _MAX_CHAIN_ENTRIES:
                break
        self.chains[role] = cleaned

    def active(self, role: Role) -> Optional[ChainEntry]:
        chain = [e for e in self.chains.get(role, [])
                 if isinstance(e, ChainEntry)]
        blocked_ids = {e.key() for e in chain
                       if self._blocked_reason(e)}
        for entry in chain:
            if entry.state == "active" \
                    and entry.key() not in blocked_ids:
                return entry
        for entry in chain:
            if entry.state in ("watch", "shadow") \
                    and entry.key() not in blocked_ids:
                return entry
        return None

    def pin(self, role: Role, provider: str, model: str) -> None:
        if role not in self.chains:
            return
        provider_id = _clean_id(provider)
        model_id = _clean_id(model)
        if provider_id is None or model_id is None:
            return
        entry = self._entry(role, provider_id, model_id)
        if entry is not None and self._blocked_reason(entry):
            # A removed/free-lost/retired/past-sunset model
            # cannot be (re)pinned back into routing.
            entry.pinned = False
            return
        if entry is None:
            if (provider_id, model_id) in self._unavailable:
                return
            if len(self.chains[role]) >= _MAX_CHAIN_ENTRIES:
                return
            entry = ChainEntry(provider_id, model_id, "active")
            self.chains[role].insert(0, entry)
            for other in self.chains[role]:
                if other is not entry and other.state == "active":
                    other.state = "watch"
        for other in self.chains[role]:
            other.pinned = other is entry

    def notify(self, text: str, kind: str = "lifecycle") -> None:
        self.notifications.append(Notification(
            _clean_text(text), kind=_clean_text(kind, 64)
            or "lifecycle"))
        del self.notifications[:-_MAX_NOTIFICATIONS]

    # -- signals ---------------------------------------------------------
    def on_catalogue(self, diff: CatalogueDiff, *,
                     current: Optional[Sequence[str]] = None,
                     free_current: Optional[Sequence[str]] = None,
                     not_free_current: Optional[Sequence[str]] = None,
                     complete: bool = True
                     ) -> List[str]:
        """Removed/free-lost models go to watch and are held
        unavailable (unpinned, shadow evidence dropped, rollback
        cleared) in every state, not just active. Returns
        human-readable actions taken; repeat polls of the same
        catalogue are idempotent (no notification spam).

        ``complete`` must be exactly True (audit-pagination22):
        a partial/incomplete catalogue diff is inert -- no
        watch, no unavailable hold, no snapshot replacement --
        because unseen in a partial poll is not removed.

        ``current``/``free_current``/``not_free_current`` carry
        the full parsed snapshot when the caller has it: a
        removed model that reappears clears, a free-lost model
        clears only when known free again, and a chain model
        known not-free is held even if its free status was
        previously unknown (free -> paid is never automatic).
        Catalogue presence alone never registers a model as
        routable; it only clears a previous removal signal."""
        if complete is not True:
            return []
        def _mat(seq):
            if seq is None or isinstance(
                    seq, (list, tuple, set, frozenset, str)):
                return seq
            try:
                import itertools as _it
                return list(_it.islice(iter(seq), 10001))
            except TypeError:
                return None
        current, free_current, not_free_current = (
            _mat(current), _mat(free_current),
            _mat(not_free_current))
        for _seq in (current, free_current, not_free_current):
            if isinstance(_seq, (list, tuple, set, frozenset)) \
                    and len(_seq) > 10000:
                return []  # truncated snapshot is not complete
        provider = _clean_id(getattr(diff, "provider", "")) or ""
        if not provider:
            return []
        removed = set(_clean_ids(getattr(diff, "removed", [])))
        free_lost = set(_clean_ids(
            getattr(diff, "free_mark_lost", [])))
        added = set(_clean_ids(getattr(diff, "added", [])))
        current_ids = _clean_ids(current) if current is not None \
            else None
        known_free = set(_clean_ids(free_current)) \
            if free_current is not None else None
        known_not_free = set(_clean_ids(not_free_current)) \
            if not_free_current is not None else set()
        if current_ids is not None:
            present = set(current_ids)
            # Chain models present but known not-free are held
            # even without a diff free_mark_lost entry.
            for chain in self.chains.values():
                for entry in chain:
                    if entry.provider == provider \
                            and entry.model in known_not_free:
                        free_lost.add(entry.model)
            for key, reason in list(self._unavailable.items()):
                if key[0] != provider:
                    continue
                if reason == "removed" and key[1] in present \
                        and key[1] not in known_not_free:
                    del self._unavailable[key]
                elif reason == "free_lost" and known_free is not None \
                        and key[1] in known_free:
                    del self._unavailable[key]
        else:
            for model in added:
                self._unavailable.pop((provider, model), None)
        # Holds are never evicted for bookkeeping bounds:
        # dropping a removed/free-lost hold makes that model
        # routable again. Catalogue caps bound growth.
        gone: Dict[str, str] = {m: "removed" for m in removed}
        for model in free_lost:
            gone.setdefault(model, "free_lost")
        actions: List[str] = []
        for model, reason in sorted(gone.items()):
            newly = self._unavailable.get((provider, model)) != reason
            self._unavailable[(provider, model)] = reason
            for key in [k for k in self._shadow
                        if k[1] == provider and k[2] == model]:
                del self._shadow[key]
            for role, chain in self.chains.items():
                rollback = self.rollback.get(role)
                if rollback is not None \
                        and rollback.key() == (provider, model):
                    self.rollback[role] = None
                for entry in chain:
                    if entry.key() != (provider, model):
                        continue
                    was_pinned = entry.pinned
                    if entry.state == "retired":
                        entry.pinned = False
                        continue
                    changed = entry.state != "watch" or was_pinned
                    entry.state = "watch"
                    entry.pinned = False
                    if changed or newly:
                        if reason == "free_lost":
                            text = (
                                f"{model} is no longer free on "
                                f"{provider}; {role.value} chain "
                                "on watch, canary successor "
                                "scheduled (free to paid is "
                                "never automatic)")
                        else:
                            text = (
                                f"{model} left the {provider} "
                                f"catalogue; {role.value} chain "
                                "on watch, canary successor "
                                "scheduled")
                        if was_pinned:
                            text += " (your pin yielded)"
                        actions.append(text)
                        self.notify(text)
        # Snapshot bookkeeping (bounded). With a full snapshot
        # the lifecycle owns it; legacy diff-only callers get
        # the union-minus-removed update.
        if provider in self.catalogues \
                or len(self.catalogues) < _MAX_CATALOGUE_PROVIDERS:
            if current_ids is not None:
                self.catalogues[provider] = current_ids
                if known_free is not None:
                    unknown = set(current_ids) - known_free \
                        - known_not_free
                    preserved = set(self.free_catalogues.get(
                        provider, [])) & unknown
                    self.free_catalogues[provider] = sorted(
                        (known_free | preserved)
                        & set(current_ids))
            else:
                self.catalogues[provider] = sorted(
                    (set(self.catalogues.get(provider, []))
                     | added) - removed)
                if provider in self.free_catalogues:
                    self.free_catalogues[provider] = sorted(
                        set(self.free_catalogues[provider])
                        - set(gone))
        return actions

    def on_sunset(self, provider: str, model: str, sunset_at: float,
                  successor: str = "",
                  now: Optional[float] = None) -> str:
        sunset = _finite(sunset_at)
        if sunset is None or not 0 <= sunset <= _MAX_EPOCH:
            return ""
        provider_id = _clean_id(provider)
        model_id = _clean_id(model)
        if provider_id is None or model_id is None:
            return ""
        matched = False
        already = True
        for chain in self.chains.values():
            for entry in chain:
                if entry.key() == (provider_id, model_id):
                    matched = True
                    if entry.sunset_at != sunset \
                            or entry.state == "active":
                        already = False
                    entry.sunset_at = sunset
                    if entry.state in ("active", "shadow"):
                        entry.state = "watch"
                    now_value = _finite(now)
                    if sunset <= (time.time()
                                  if now_value is None
                                  else now_value):
                        entry.pinned = False
        if not matched:
            return ""
        when = datetime.fromtimestamp(
            sunset, tz=timezone.utc).date().isoformat()
        # Only a clean https successor is shown; falling back
        # to raw text echoed javascript:/credential URLs.
        successor_text = _clean_successor(successor)
        text = (f"{model_id} sunsets {when}; migration scheduled "
                f"before then"
                + (f" to {successor_text}" if successor_text else ""))
        if not already:
            self.notify(text)
        return text

    def on_retired(self, provider: str, model: str,
                   now: Optional[float] = None) -> Optional[ChainEntry]:
        """410: forced migration. Pin respected until death -- this
        is death, so the pin yields and the user is told. Only a
        role whose active (or pinned) model died is migrated;
        a shadow/canary candidate dying never displaces a
        healthy active model."""
        provider_id = _clean_id(provider)
        model_id = _clean_id(model)
        if provider_id is None or model_id is None:
            return None
        promoted = None
        for role, chain in self.chains.items():
            entry = self._entry(role, provider_id, model_id)
            if entry is None or entry.state == "retired":
                continue
            was_pinned = entry.pinned
            was_active = entry.state == "active"
            entry.state = "retired"
            entry.pinned = False
            for key in [k for k in self._shadow
                        if k[0] is role and k[1] == provider_id
                        and k[2] == model_id]:
                del self._shadow[key]
            rollback = self.rollback.get(role)
            if rollback is not None \
                    and rollback.key() == (provider_id, model_id):
                self.rollback[role] = None
            if not was_active and not was_pinned:
                self.notify(
                    f"{model_id} retired by {provider_id}; it was "
                    f"not the active {role.value} model, so no "
                    "migration was needed.")
                continue
            if not was_active:
                # Pinned candidate died; the active model stays.
                self.notify(
                    f"{model_id} retired by {provider_id} (your "
                    f"pin died with it); {role.value} stays on "
                    "its active model.")
                continue
            rank = {"shadow": 0, "watch": 1, "canary": 2}
            candidates = [
                (rank[e.state], index, e)
                for index, e in enumerate(chain)
                if e.state in rank and not self._blocked_reason(e)]
            successor = min(candidates)[2] if candidates else None
            if successor is not None:
                self.rollback[role] = None  # old is dead
                self._activate(role, successor)
                promoted = successor
                self.notify(
                    f"{model_id} retired by {provider_id}. Switched "
                    f"{role.value} to {successor.model}"
                    + (" (your pin died with it)" if was_pinned
                       else "")
                    + ". Undo in the Model providers section.")
            else:
                self.notify(
                    f"{model_id} retired by {provider_id} and no "
                    f"canaried successor exists for "
                    f"{role.value} yet; routing falls back "
                    "to the next provider chain.")
        return promoted

    # -- canary / shadow / promote / rollback ---------------------------
    def canary_candidate(self, role: Role, provider: str, model: str,
                         runner: CanaryRunner, *,
                         tolerance: float = 0.0,
                         active_score: Optional[float] = None,
                         index_plan: bool = False) -> CanaryResult:
        provider_id = _clean_id(provider) or ""
        model_id = _clean_id(model) or ""
        with self._lock:
            entry = self._entry(role, provider_id, model_id) \
                if provider_id and model_id else None
            if not provider_id or not model_id or role not in self.chains:
                return CanaryResult(provider_id, model_id, role,
                                    0, 0, False, 0.0, 0.0)
            if entry is not None and self._blocked_reason(entry):
                # Never spend runner calls (quota) canarying a
                # removed/free-lost/retired model back to life.
                self.notify(
                    f"Canary of {model_id} held: it is "
                    f"{self._blocked_reason(entry).replace('_', ' ')} "
                    f"on {provider_id}.")
                return CanaryResult(provider_id, model_id, role,
                                    0, 0, False, 0.0, 0.0)
            if (provider_id, model_id) in self._unavailable:
                self.notify(
                    f"Canary of {model_id} held: it left the "
                    f"{provider_id} catalogue or lost its free mark.")
                return CanaryResult(provider_id, model_id, role,
                                    0, 0, False, 0.0, 0.0)
        result = run_canary(provider_id, model_id, role, runner)
        with self._lock:
            # The runner ran unlocked: a 410/catalogue removal
            # may have landed meanwhile. Re-check before any
            # state change so a passing canary cannot resurrect
            # a retired/removed/free-lost model into shadow.
            current = self._entry(role, provider_id, model_id)
            if (provider_id, model_id) in self._unavailable or (
                    current is not None
                    and self._blocked_reason(current)):
                reason = self._unavailable.get(
                    (provider_id, model_id)) or \
                    self._blocked_reason(current)
                self.notify(
                    f"Canary of {model_id} held: it is "
                    f"{reason.replace('_', ' ')} on {provider_id}.")
                return result
            if entry is not None and current is None:
                # Chain was replaced while canarying and this
                # model is no longer in it: do not re-append it.
                return result
            if entry is not None and current is not entry:
                # Chain was replaced while canarying; the
                # evidence belongs to the old entry object.
                entry = current
            if entry is None:
                if len(self.chains[role]) >= _MAX_CHAIN_ENTRIES:
                    return result
                entry = ChainEntry(provider_id, model_id, "canary")
                self.chains[role].append(entry)
            entry.quality = result.score
            was_active = entry.state == "active"
            # Invalid tolerance/active_score fails closed to a
            # perfect-score bar, never to "anything passes".
            tolerance_value = _finite(tolerance)
            score_value = _finite(active_score) \
                if active_score is not None else None
            if active_score is not None and (
                    score_value is None
                    or not 0.0 <= score_value <= 1.0
                    or tolerance_value is None
                    or not 0.0 <= tolerance_value <= 1.0):
                bar = 1.0
            elif score_value is not None:
                bar = score_value - (tolerance_value or 0.0)
            else:
                bar = 1.0
            if role is Role.EMBEDDINGS and index_plan is not True:
                # Never silent-swap embeddings: side-by-side index first.
                if not was_active:
                    entry.state = "canary"
                self.notify(
                    f"Embeddings candidate {model_id} canaried "
                    f"{result.passed}/{result.total}; promotion held "
                    "until a side-by-side index plan exists.")
                return result
            if result.ok and result.score >= bar:
                if not was_active:
                    entry.state = "shadow"
                self.notify(
                    f"{model_id} passed {role.value} canary "
                    f"{result.passed}/{result.total}; "
                    + ("staying active." if was_active else
                       "shadowing low-stakes calls before "
                       "promotion."))
            else:
                # A failed canary of the active model puts it on
                # watch (visible, still the fallback), it does not
                # silently vacate the active slot.
                entry.state = "watch" if was_active else "canary"
                self.notify(
                    f"{model_id} failed {role.value} canary "
                    f"{result.passed}/{result.total}; not promoted.")
            return result

    def record_shadow(self, role: Role, provider: str, model: str,
                      agreed: bool) -> None:
        provider_id = _clean_id(provider)
        model_id = _clean_id(model)
        if role not in self.chains or provider_id is None \
                or model_id is None:
            return
        if (provider_id, model_id) in self._unavailable:
            return  # no shadow evidence for a held model
        entry = self._entry(role, provider_id, model_id)
        if entry is not None and self._blocked_reason(entry):
            return
        key = (role, provider_id, model_id)
        if key not in self._shadow \
                and len(self._shadow) >= _MAX_SHADOW_KEYS:
            self._shadow.pop(next(iter(self._shadow)))
        samples = self._shadow.setdefault(key, [])
        samples.append(agreed is True)
        del samples[:-_MAX_SHADOW_SAMPLES]

    def shadow_agreement(self, role: Role, provider: str,
                         model: str) -> Tuple[int, float]:
        samples = self._shadow.get(
            (role, _clean_id(provider) or "",
             _clean_id(model) or ""), [])
        if not isinstance(samples, (list, tuple)) or not samples:
            return 0, 0.0
        # Only strict bools are evidence; corrupt samples
        # count as disagreement, never crash or inflate.
        clean = [1.0 if sample is True else 0.0
                 for sample in list(samples)[:_MAX_SHADOW_SAMPLES]]
        return len(clean), sum(clean) / len(clean)

    def promote(self, role: Role, provider: str, model: str, *,
                min_shadow: int = 5,
                min_agreement: float = 0.8) -> bool:
        # Gate thresholds are validated fail-closed: NaN, inf,
        # zero/negative or out-of-range values must never read
        # as "no shadow evidence needed".
        min_shadow_value = _finite(min_shadow)
        agreement_value = _finite(min_agreement)
        if min_shadow_value is None \
                or not float(min_shadow_value).is_integer() \
                or not 1 <= min_shadow_value <= _MAX_SHADOW_SAMPLES \
                or agreement_value is None \
                or not 0.0 < agreement_value <= 1.0:
            return False
        entry = self._entry(role, provider, model)
        if entry is None or entry.state not in ("shadow", "canary",
                                                "watch"):
            return False
        if self._blocked_reason(entry):
            self.notify(
                f"Promotion of {model} held: it is "
                f"{self._blocked_reason(entry).replace('_', ' ')} "
                f"on {provider}.")
            return False
        pinned_other = next(
            (e for e in self.chains.get(role, [])
             if e.pinned is True and e.key() != (provider, model)
             and e.state != "retired"), None)
        if pinned_other is not None:
            self.notify(
                f"Promotion of {model} held: {pinned_other.model} "
                "is pinned by you and still alive.")
            return False
        count, agreement = self.shadow_agreement(role, provider, model)
        if count < int(min_shadow_value) \
                or agreement < agreement_value:
            return False
        current = self.active(role)
        self.rollback[role] = current if current is not None \
            and current.key() != (provider, model) \
            and current.state == "active" else None
        self._activate(role, entry)
        self.notify(
            f"Promoted {model} for {role.value} after canary + "
            f"shadow ({count} calls, {agreement:.0%} agreement). "
            "Previous model kept as rollback.")
        return True

    def rollback_role(self, role: Role) -> bool:
        previous = self.rollback.get(role)
        if previous is None:
            return False
        # Roll back to the chain entry itself, never a stale
        # object that left the chain, and never to a model
        # that has since been removed/lost free/retired.
        entry = self._entry(role, previous.provider, previous.model)
        if entry is None or self._blocked_reason(entry):
            self.rollback[role] = None
            return False
        current = self.active(role)
        if current is not None and current.key() != entry.key() \
                and current.pinned:
            self.notify(
                f"Rollback of {role.value} held: {current.model} "
                "is pinned by you and still alive.")
            return False
        if current is not None and current.key() != entry.key() \
                and current.state == "active":
            current.state = "canary"
        self._activate(role, entry)
        self.rollback[role] = None
        self.notify(f"Rolled {role.value} back to {entry.model}.")
        return True

    def status(self) -> dict:
        return {
            "chains": {role.value: [e.to_dict() for e in chain]
                       for role, chain in self.chains.items()},
            "rollback": {role.value: (e.to_dict() if e else None)
                         for role, e in self.rollback.items()},
            "notifications": [n.to_dict()
                              for n in self.notifications[-50:]],
            "catalogues": {k: len(v)
                           for k, v in self.catalogues.items()},
            "free_catalogues": {k: len(v) for k, v
                                in self.free_catalogues.items()},
        }

    # -- locked snapshots for routing/service readers ----------
    def chain_snapshot(self, role: Role) -> List[ChainEntry]:
        with self._lock:
            return list(self.chains.get(role, []))

    def catalogue_snapshot(self, provider: str):
        """(is_baseline, previous_ids, free_ids) copies."""
        with self._lock:
            return (provider not in self.catalogues,
                    list(self.catalogues.get(provider, [])),
                    list(self.free_catalogues.get(provider, [])))

    def clear_pins(self) -> None:
        with self._lock:
            for chain in self.chains.values():
                for entry in chain:
                    entry.pinned = False

    def unpin_local(self, role: Role) -> None:
        with self._lock:
            for entry in self.chains.get(role, []):
                if entry.pinned and entry.provider.startswith(
                        "local-"):
                    entry.pinned = False

    def unpin_stale_local(self, role: Role, wanted: str) -> None:
        with self._lock:
            for entry in self.chains.get(role, []):
                if entry.pinned and entry.provider.startswith(
                        "local-") and entry.model != wanted:
                    entry.pinned = False

    # Every public state transition above runs under _lock:
    # routing reads chains while catalogue/canary/promote
    # mutate them on other threads. canary_candidate is the
    # exception (its runner callback must not hold the lock);
    # it locks its pre/post sections itself.
    for _locked_name in (
            "blocked_reason", "blocked_map", "set_chain",
            "active", "pin",
            "notify", "on_catalogue", "on_sunset", "on_retired",
            "record_shadow", "shadow_agreement", "promote",
            "rollback_role", "status"):
        _locked_orig = locals()[_locked_name]

        def _locked_wrap(self, *args, _orig=_locked_orig, **kwargs):
            with self._lock:
                return _orig(self, *args, **kwargs)

        locals()[_locked_name] = _locked_wrap
    del _locked_name, _locked_orig, _locked_wrap
