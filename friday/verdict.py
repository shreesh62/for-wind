"""Shared verdict judgement: one definition for every lane.

The canonical-spelling / claim / flag / record-failure helpers
used to be copy-pasted into thirteen modules (brain, models,
router).  Eleven copies were byte-identical; the scheduler copy
additionally recursed into nested records, the router-service
copy recognised extra success/clear words and extra failure
evidence, and two modules carried wider failure-status sets.
Those genuine differences are parameters here, not forks: the
old homes re-export these functions (wrapping only where they
pass a non-default parameter), so existing
``from friday.router.service import _record_failure`` style
imports keep working with unchanged semantics.

Leaf module: stdlib only, no friday imports, so no lane drags
another in at import time (the ``friday.errors`` pattern).
"""
from __future__ import annotations

import math
import re
import unicodedata

__all__ = [
    "FAILURE_STATUSES",
    "EXTENDED_FAILURE_STATUSES",
    "SERVICE_FAILURE_STATUSES",
    "canon",
    "claim_ok",
    "flag_set",
    "record_failure",
    "is_finite",
    "strict_number",
    "is_finite_number",
    "pixel_coord",
    "clamp_int",
    "FAILURE_WORDS",
    "OVERLAY_FAILURE_WORDS",
    "STREAMING_FAILURE_WORDS",
    "WIRING_FAILURE_WORDS",
    "WIRING_SUCCESS_KEYS",
    "FAILURE_FLAG_KEYS",
    "OVERLAY_FAILURE_FLAG_KEYS",
    "explicit_failure",
]

# Failure statuses recognised by eleven of the thirteen old
# copies.
FAILURE_STATUSES = frozenset({
    "failed", "failure", "error", "denied", "killed",
    "cancelled", "canceled", "partial", "incomplete", "unknown",
    "timeout", "timed_out", "refused", "landed_unknown",
    "needs_approval", "queued", "blocked", "paused",
    "human_lane", "waiting", "not_completed", "not_done",
    "pending", "running", "skipped", "unverified",
    "not_started", "in_progress", "needs_choice",
    "awaiting_approval", "approval_needed"})

# brain/agents additionally treated absence/corruption words as
# failure statuses.
EXTENDED_FAILURE_STATUSES = FAILURE_STATUSES | frozenset({
    "missing", "offline", "not_found", "stale", "expired",
    "invalid", "crashed", "gone", "absent", "unreachable",
    "disconnected", "forbidden", "unauthorized", "corrupt",
    "broken", "dead", "lost", "halted", "malformed",
    "not_available", "not_present", "not_connected"})

# router/service additionally treated human-lane/escalation
# words as failure statuses.
SERVICE_FAILURE_STATUSES = FAILURE_STATUSES | frozenset({
    "awaiting_human", "needs_human", "human_required",
    "awaiting", "escalated", "dead_letter"})

_CLAIM_WORDS = (
    "true", "yes", "on", "1", "ok",
    "success", "done", "verified",
    "completed", "passed", "finished",
    "complete")

_FLAG_CLEAR_WORDS = (
    "", "false", "no", "off", "0", "none", "error_free",
    "no_error", "not_failed", "failure_free")


_CANON_FIXED_RE = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)*")


def canon(value) -> str:
    """Canonical verdict/key spelling: fullwidth, zero-width,
    camelCase and separator variants are one identity."""
    if not isinstance(value, str):
        return ""
    if not value or _CANON_FIXED_RE.fullmatch(value):
        # Already canonical (breaker states, lifecycle
        # states, most keys on the routing hot path):
        # NFKC/camel/separator folding is the identity here.
        return value
    text = "".join(ch for ch in unicodedata.normalize("NFKC", value)
                   if unicodedata.category(ch) != "Cf")
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", text)
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def claim_ok(value, extra_words=()) -> bool:
    """A success claim in a recognised form.  ``extra_words``
    carries a lane's additional success spellings (router
    service also accepted "succeeded"/"successful")."""
    return value is True or (isinstance(value, int)
                             and not isinstance(value, bool)
                             and value == 1) or canon(value) in (
                                 _CLAIM_WORDS + tuple(extra_words))


def flag_set(value, extra_clear_words=()) -> bool:
    """A failure flag that is actually set; explicit clear
    spellings are not.  ``extra_clear_words`` carries a lane's
    additional clear spellings."""
    if value is None or value is False:
        return False
    if isinstance(value, int) and not isinstance(value, bool):
        return value != 0
    if isinstance(value, str):
        return canon(value) not in (
            _FLAG_CLEAR_WORDS + tuple(extra_clear_words))
    return True


def record_failure(record, failure_statuses=FAILURE_STATUSES, *,
                   nested=False, extended=False,
                   _depth=0, _seen=None) -> bool:
    """Explicit failure evidence in a verdict record, under any
    canonical key/status spelling. Benign error_free/error_code=0
    and author/verification_status fields stay clean.

    ``failure_statuses`` is the lane's status set.  ``nested``
    (scheduler) also recurses into nested result/evidence/steps
    records, bounded and cycle-safe: a top-level done wrapping
    a failed inner verdict is a contradiction, not a success.
    ``extended`` (router service) additionally recognises
    succeeded/successful claims, non-finite codes, failure
    tokens inside compound statuses, error-token field names
    and human-lane flag fields.
    """
    if not isinstance(record, dict):
        return True
    if len(record) > 256:
        # Past the scan cap the tail is uninspectable: fail
        # closed instead of silently scanning a prefix and
        # reading clean (deep-gaps C).
        return True
    if nested:
        if _seen is None:
            _seen = set()
        if id(record) in _seen:
            return False
        _seen.add(id(record))

    def _claim(value):
        if extended:
            return claim_ok(value, ("succeeded", "successful"))
        return claim_ok(value)

    def _flag(value):
        # Empty error containers / 0.0 are the clean shape
        # every other lane accepts (errors=[] beside ok);
        # flag_set alone read them as set (deep-gaps2 C).
        if isinstance(value, (list, tuple, set, frozenset,
                              dict)) and not value:
            return False
        if isinstance(value, float) and value == 0.0:
            return False
        if extended:
            return flag_set(value, ("no_errors", "no_failure",
                                    "no_failures", "error_none"))
        return flag_set(value)

    for key, value in record.items():
        name = canon(key)
        if name in ("error", "errors", "failed", "is_failed",
                    "has_failed", "truncated", "is_truncated",
                    "landed_unknown", "needs_approval", "refusal",
                    "refused", "blocked", "cancelled", "canceled",
                    "completed_with_errors", "done_with_errors",
                    "partial_success", "partially_successful",
                    # Same failure evidence explicit_failure
                    # judges (deep-gaps2 C): a partial/denied/
                    # crashed/timed-out record beside ok is
                    # not a clean success in this lane either.
                    # Bare "timeout" stays out: provider
                    # metadata carries it as a duration.
                    "partial", "incomplete", "denied",
                    "rejected", "aborted", "killed", "crashed",
                    "timed_out", "skipped", "pending",
                    "unverified", "exception", "failure"):
            if _flag(value):
                return True
        elif name in _COUNT_KEYS or (
                name.endswith("_count")
                and name[:-6] in _COUNT_STEMS):
            if _count_failure(value, True):
                return True
        elif name in ("exit_code", "return_code", "returncode",
                      "rc", "exit_status"):
            # A process exit code beside a success claim:
            # only 0 is clean (200 is an HTTP success, not
            # an exit code).
            if _code_failure(value):
                return True
        elif name in ("error_code", "status_code", "http_status",
                      "code"):
            if isinstance(value, bool) or value is None:
                if value is not None:
                    return True
            elif isinstance(value, (int, float)):
                if extended and (value != value or value in (
                        float("inf"), float("-inf"))):
                    return True
                if value not in (0, 200, 201, 202, 204) and not (
                        name == "code" and value == 0):
                    # error_code=0 is benign; a bare code is only
                    # failure evidence when it is an HTTP error.
                    if name != "code" or value >= 400:
                        return True
            elif canon(value) not in ("", "0", "ok", "success",
                                      "none", "error_free"):
                return True
        elif name in ("status", "state", "outcome", "verdict"):
            # The same verdict under its other field names
            # (deep-gaps C): state/outcome/verdict saying
            # failed or partial-success is failure exactly
            # like status.  A nested record outcome is
            # judged as a record, not ignored.
            if isinstance(value, dict):
                if record_failure(
                        value, failure_statuses,
                        nested=nested, extended=extended,
                        _depth=_depth + 1, _seen=_seen):
                    return True
            elif isinstance(value, (list, tuple)):
                if len(value) > 64:
                    return True  # past scan cap: unknown
                if any(record_failure(
                        item, failure_statuses, nested=nested,
                        extended=extended,
                        _depth=_depth + 1, _seen=_seen)
                        if isinstance(item, dict) else
                        _word_failure(canon(item), FAILURE_WORDS)
                        for item in value):
                    return True
            elif value is not None and not isinstance(value, str):
                if isinstance(value, (int, float)) and not isinstance(
                        value, bool):
                    if value >= 400:
                        return True
                else:
                    return True
            elif canon(value) in failure_statuses or (
                    extended and any(
                        tok in failure_statuses
                        for tok in canon(value).split("_"))) or \
                    _word_failure(canon(value), FAILURE_WORDS):
                return True
        elif name in ("ok", "success", "done", "verified",
                      "completed", "passed", "finished",
                      "complete", "is_done", "is_complete",
                      "is_success", "succeeded") or (
                extended and name == "successful"):
            if not _claim(value):
                return True
        elif extended and set(name.split("_")) & {
                "error", "errors", "exception", "failure",
                "failed", "refused", "refusal", "blocked",
                "cancelled", "canceled", "denied", "killed",
                "truncated"} and name not in (
                "error_free", "no_error", "no_errors",
                "failure_free", "no_failure", "no_failures",
                "not_failed", "error_handler", "on_error"):
            # has_error / error_message / failure_reason /
            # verification_failed spellings are the same
            # evidence as the exact keys above.
            if _flag(value):
                return True
        elif extended and name in (
                "timed_out", "is_timeout", "needs_human",
                "human_lane", "human_required",
                "awaiting_approval", "needs_choice",
                "landed_unknown", "escalated"):
            if _flag(value):
                return True
        elif name in ("finish_reason", "finishreason"):
            if canon(value) in ("length", "content_filter",
                                "error", "max_tokens", "refusal",
                                "incomplete", "failed"):
                return True
        if nested:
            if _depth >= 4:
                if isinstance(value, (dict, list, tuple)) \
                        and value:
                    return True  # past audit depth: unknown
            elif isinstance(value, dict) and record_failure(
                    value, failure_statuses, nested=True,
                    _depth=_depth + 1, _seen=_seen):
                return True
            elif isinstance(value, (list, tuple)):
                if len(value) > 64:
                    return True  # past scan cap: unknown
                for item in value:
                    if isinstance(item, dict) and record_failure(
                            item, failure_statuses, nested=True,
                            _depth=_depth + 1, _seen=_seen):
                        return True
    return False


def is_finite(value) -> bool:
    """math.isfinite without OverflowError on huge ints."""
    try:
        return math.isfinite(value)
    except (OverflowError, TypeError, ValueError):
        return False


def strict_number(value):
    """Finite float for a real int/float, else None.

    Ten byte-identical copies of this judgement lived across
    cognition/deliberation/learning/temporal/world/cloudqueue/
    voice/overlay (hygiene93); bool/str/None/NaN/inf/huge-int
    are unknown, never numbers.  Lanes that also catch
    ValueError, bound the magnitude, coerce strings, or raise
    (panel validator) are different judgements and stay local.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:  # huge int is corrupt, not a crash
        return None
    return number if math.isfinite(number) else None


def is_finite_number(value) -> bool:
    """True only for a real, finite int/float.

    Sixteen byte-identical copies of this judgement lived
    across brain/models/router/motor/overlay/embeddings
    (hygiene120).  Distinct from is_finite above: bool and
    non-int/float types (Decimal, Fraction, numeric strings)
    are not numbers here, however finite they look.
    """
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:  # huge int is corrupt, not a crash
        return False


def pixel_coord(value):
    """Finite, bounded pixel coordinate or None.

    The browser_controller copy (crazy107) duplicated
    desktop_browser's _coord byte-for-byte; one definition
    here, both lanes alias it.  Bool/str/NaN/inf and
    magnitudes past 100_000 are unknown, never JS text.
    """
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        return None
    if abs(value) > 100_000 or (isinstance(value, float)
            and not math.isfinite(value)):
        return None
    return int(value)


def clamp_int(value, default, lo, hi) -> int:
    """int(value) clamped to [lo, hi], else default.

    desktop_browser and web_search carried byte-identical
    copies (hygiene120).  Corrupt value or corrupt bounds
    both yield default: a bound that cannot be compared is
    unknown, not a crash.  browser_controller's variant
    clamps outside the try, so corrupt bounds raise there;
    that distinction is pinned, not silently unified.
    """
    if isinstance(value, bool):
        return default
    try:
        return max(lo, min(int(value), hi))
    except (TypeError, ValueError, OverflowError):
        return default


# --- explicit-failure judgement (motor/overlay/voice lanes) ---
#
# Four copies of this family existed.  Motor and voice/pipeline
# were identical; overlay/wiring recognised extra human-lane
# failure words/flag keys and treated a clear-spelling error
# text ("error": "no_error") as clean; voice/streaming
# recognised extra absence/corruption failure words and
# treated a negative failure count as corrupt.  Those are the
# parameters of explicit_failure below, not forks.

FAILURE_WORDS = (
    "false", "0", "failed", "failure", "fail", "error", "refused",
    "denied", "cancelled", "canceled", "killed", "timeout",
    "timed_out", "aborted", "abort", "cancel", "no", "off",
    "not_done", "incomplete", "partial", "skipped", "unknown",
    "pending", "blocked", "unverified", "not_verified",
    "not_heard", "not_delivered", "not_completed", "not_ok",
    "unsuccessful", "rejected", "declined", "errored",
    "not_approved", "not_accepted", "not_played", "not_spoken",
    "not_finished", "truncated", "unable", "unavailable",
    "queued", "running", "in_progress", "not_started", "dropped",
    "partially_complete", "partially_completed", "not_succeeded",
    "not_sent", "not_landed", "not_confirmed", "not_passed",
    "undelivered", "uncompleted", "notdone", "timedout",
    # Partial-success verdicts are failure, not success
    # with a qualifier (deep-gaps C).
    "partial_success", "partially_successful",
    "completed_with_errors", "done_with_errors",
    "success_with_errors", "finished_with_errors",
    "succeeded_with_errors")

# overlay/wiring extras.
OVERLAY_FAILURE_WORDS = FAILURE_WORDS + (
    "awaiting_human", "needs_human", "human_lane",
    "awaiting_approval", "needs_choice", "escalated")

# voice/streaming extras.
STREAMING_FAILURE_WORDS = FAILURE_WORDS + (
    "not_found", "missing", "offline", "disconnected",
    "stale", "expired", "invalid", "forbidden",
    "unauthorized", "unauthorised", "gone", "absent",
    "unreachable", "crashed", "halted", "dead", "lost",
    "broken", "corrupt", "malformed", "not_available",
    "not_present", "not_connected", "not_reachable")

# friday/wiring extras: its drifted copy recognised the
# streaming absence words plus "probing" (a probe still in
# flight is not a landed result).
WIRING_FAILURE_WORDS = STREAMING_FAILURE_WORDS + ("probing",)

_SUCCESS_WORDS = (
    "true", "yes", "1", "on", "ok", "done", "success",
    "successful", "completed", "complete", "verified", "heard",
    "delivered", "approved", "accepted", "played", "spoken",
    "finished", "succeeded", "passed", "sent", "landed",
    "confirmed")

_SUCCESS_KEYS = (
    "ok", "success", "verified", "heard", "delivered",
    "completed", "done", "approved", "accepted", "played",
    "spoken", "complete", "finished", "succeeded", "passed",
    "sent", "landed", "confirmed", "is_ok", "is_success",
    "is_done", "is_completed", "was_sent", "was_delivered",
    "has_completed", "has_succeeded")

# friday/wiring additionally judged these present fields as
# success claims (a connected/registered/saved field saying
# no is failure beside any ok claim).
WIRING_SUCCESS_KEYS = _SUCCESS_KEYS + (
    "connected", "registered", "cleared", "applied",
    "installed", "deleted", "attached", "saved", "present",
    "available")

FAILURE_FLAG_KEYS = (
    "failed", "refused", "denied", "cancelled", "canceled",
    "killed", "timeout", "timed_out", "aborted", "blocked",
    "skipped", "truncated", "partial", "incomplete", "unknown",
    "pending", "unverified", "not_verified", "errored",
    "rejected", "declined", "unsuccessful", "not_ok", "has_error",
    "is_failed", "queued", "running", "error_occurred",
    "has_failed", "completed_with_errors",
    "done_with_errors", "partial_success",
    "partially_successful",
    # Absence/corruption flags beside ok (deep-gaps2 C):
    # the streaming lane already judged these words as
    # failure statuses; as flags they are the same fact.
    "crashed", "terminated", "interrupted", "halted",
    "expired", "stale", "missing", "offline",
    "unreachable", "corrupt", "unauthorized",
    "unauthorised", "forbidden", "disconnected",
    "invalid", "broken", "dead", "gone", "absent",
    "malformed", "not_available", "not_present",
    "not_connected", "not_reachable", "lost")

# overlay/wiring extras.
OVERLAY_FAILURE_FLAG_KEYS = FAILURE_FLAG_KEYS + (
    "needs_human", "human_lane",
    "awaiting_approval", "needs_choice", "escalated",
    "is_error")

_ERROR_KEYS = ("error", "errors", "exception", "failure",
               "error_message", "error_kind", "err", "traceback",
               "exception_type")
_COUNT_KEYS = ("failed_count", "failure_count", "error_count",
               "errors_count", "steps_failed", "remaining_steps",
               "failures", "failed_steps",
               "remaining_count", "skipped_count",
               "pending_count", "blocked_count",
               "denied_count", "unverified_count",
               "incomplete_count", "cancelled_count",
               "canceled_count", "timeout_count",
               "not_done_count", "rejected_count",
               "aborted_count", "killed_count",
               "crashed_count", "partial_count")
# *_count keys whose stem names unfinished/failed work
# (deep-gaps2 C): skipped_count=2 beside ok is partial
# completion, exactly like failed_count. Benign counts
# (warning_count, token_count, retry_count) keep clean.
_COUNT_STEMS = frozenset({
    "failed", "failure", "failures", "error", "errors",
    "skipped", "pending", "blocked", "denied",
    "unverified", "incomplete", "cancelled", "canceled",
    "timeout", "timed_out", "not_done", "undone",
    "remaining", "rejected", "aborted", "killed",
    "crashed", "partial", "refused", "declined",
    "dropped", "missing", "unresolved", "outstanding"})
_CODE_KEYS = ("rc", "returncode", "return_code", "exit_code",
              "exit_status", "error_code", "errno")
_NESTED_KEYS = ("result", "outcome", "data", "detail",
                "payload", "response", "details", "sub_result",
                "inner_result", "inner",
                # Collection verdicts (deep-gaps2 C): ok
                # wrapping steps/items/results with a failed
                # entry is partial success, not success.
                "steps", "items", "results", "subtasks",
                "children", "entries")
_STATUS_KEYS = ("status", "state", "verdict", "phase",
                "status_code", "http_status")


def _verdict_word(value):
    """Normalised verdict word, or None for non-text."""
    if isinstance(value, (bytes, bytearray)):
        if len(value) > 64:
            return None  # truncated verdict is unknown
        try:
            value = bytes(value).decode("ascii", "strict")
        except (UnicodeDecodeError, ValueError):
            return None
    if not isinstance(value, str):
        return None
    if len(value) > 200:
        return None  # verdict past the scan cap is unknown
    value = unicodedata.normalize("NFKC", value)
    value = "".join(ch for ch in value
                    if unicodedata.category(ch) != "Cf")
    word = re.sub(r"[\s\-]+", "_", value.strip().lower())
    return word.strip("_.!?()[]{}\"'`,;:*")


def _word_failure(word, failure_words) -> bool:
    if word in failure_words:
        return True
    if word in ("no_error", "no_errors", "error_free",
                "errors_none", "not_failed", "no_failure"):
        return False
    # "error: timeout" carries the failure word as a prefix.
    head = re.split(r"[:=]", word, maxsplit=1)[0].strip("_")
    if head in failure_words and head not in ("no", "off"):
        return True
    tokens = [t for t in word.split("_") if t]
    if len(tokens) < 2:
        return False
    if tokens[0] in ("not", "never", "no") and \
            tokens[1] in ("failed", "failure", "error",
                          "refused", "denied", "rejected",
                          "blocked", "cancelled", "canceled"):
        return False  # negated failure is not failure
    # Partial-success phrases (deep-gaps C): "partial
    # success", "partially successful", "completed/done/
    # finished with errors" are failure verdicts however
    # success-shaped their head word is.  The negated
    # forms ("completed without errors", "done with no
    # errors") stay clean.
    if any(t in ("partial", "partially", "mostly", "half")
           for t in tokens) \
            and any(t in _SUCCESS_WORDS or t in (
                "successful", "succeeded") for t in tokens):
        return True
    # "success but incomplete" / "done but failed": the
    # qualifier after but is the verdict (deep-gaps2 C).
    if "but" in tokens:
        tail = tokens[tokens.index("but") + 1:]
        if any(t in ("incomplete", "failed", "failure",
                     "error", "errors", "partial",
                     "partially", "unverified", "skipped",
                     "blocked", "denied", "refused")
               for t in tail):
            return True
    if "with" in tokens and any(
            t in ("error", "errors", "failure", "failures")
            for t in tokens) and not any(
            t in ("without", "no", "zero", "none", "0")
            for t in tokens):
        return True
    if tokens[0] == "not" and tokens[1] in _SUCCESS_WORDS:
        return True
    # "never sent" / "no delivery" / "without success" /
    # "delivery not confirmed": negation anywhere before a
    # success noun is failure, not a success mention.
    if tokens[0] in ("never", "no", "without", "zero") and \
            any(t in _SUCCESS_WORDS or t in (
                "delivery", "completion", "confirmation")
                for t in tokens[1:]):
        return True
    if "not" in tokens[:-1] and tokens[-1] in _SUCCESS_WORDS:
        return True
    if tokens[:2] in (["could", "not"], ["can", "not"],
                      ["partially", "complete"],
                      ["partially", "completed"]):
        return True
    if "unable" in tokens or "cannot" in tokens:
        return True
    if tokens[0] in failure_words and \
            tokens[0] not in ("no", "off", "partial"):
        return True
    return tokens[-1] in (
        "failed", "failure", "error", "refused", "denied",
        "rejected", "blocked", "timeout", "aborted",
        "cancelled", "canceled", "unavailable", "dropped")


def _flag_failure(flag) -> bool:
    """Failure-flag value: only an explicit clear is clean;
    a corrupt flag value is unknown, never cleared."""
    if flag is None or flag is False:
        return False
    if isinstance(flag, (int, float)) and not isinstance(flag, bool):
        return flag != flag or flag not in (0, 0.0) \
            or flag in (float("inf"), float("-inf"))
    word = _verdict_word(flag)
    if word is not None:
        return word not in ("", "false", "no", "off", "0")
    return True


def _norm_key(key):
    """Dict/object field name normalised for verdict lookup:
    case, camelCase, bytes, spacing and obfuscation must not
    hide a failure field beside a success claim."""
    if isinstance(key, (bytes, bytearray)):
        try:
            key = bytes(key).decode("ascii", "strict")
        except (UnicodeDecodeError, ValueError):
            return ""
    if not isinstance(key, str) or len(key) > 128:
        return ""
    key = unicodedata.normalize("NFKC", key)
    key = "".join(ch for ch in key
                  if unicodedata.category(ch) != "Cf")
    key = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", key.strip())
    key = re.sub(r"[^A-Za-z0-9]+", "_", key).strip("_").lower()
    return {"isok": "is_ok", "issuccess": "is_success"}.get(key, key)


def _code_failure(value) -> bool:
    if value is None:
        return False
    if isinstance(value, bool):
        return True
    if isinstance(value, (int, float)):
        return value != 0
    word = _verdict_word(value)
    if word is not None and re.fullmatch(r"-?\d+", word):
        return int(word) != 0
    return True  # corrupt code beside a success claim


def _count_failure(value, negative_is_failure) -> bool:
    if value is None:
        return False
    if isinstance(value, bool):
        return True
    if isinstance(value, (int, float)):
        if negative_is_failure:
            # A negative failure count is corrupt, not clean.
            return value != value or value != 0
        return value != value or value > 0
    word = _verdict_word(value)
    if word is not None and re.fullmatch(r"-?\d+", word):
        if negative_is_failure:
            return int(word) != 0
        return int(word) > 0
    return True


def explicit_failure(value, _depth=0, *,
                     failure_words=FAILURE_WORDS,
                     failure_flag_keys=FAILURE_FLAG_KEYS,
                     error_text_clear=False,
                     negative_count_failure=False,
                     success_keys=_SUCCESS_KEYS,
                     strict_success=False) -> bool:
    """Explicit refusal values. None/True are the success
    contract (append-style fakes return None); False/0/"no"/
    "partial"/"unknown", error containers, failure-flag fields
    and nested result/status saying no must never read as
    heard/delivered, even beside a success-looking status.
    Corrupt present verdict fields fail closed.

    Lane differences are parameters: ``failure_words`` /
    ``failure_flag_keys`` (overlay and streaming recognised
    extra words/keys), ``error_text_clear`` (overlay treated a
    clear-spelling error text as clean) and
    ``negative_count_failure`` (streaming treated a negative
    failure count as corrupt), ``success_keys`` (wiring
    judged connected/registered/saved-style fields as
    success claims) and ``strict_success`` (wiring required
    exactly True, not 1/"ok").
    """
    # Exact fast path (suite49-b): the success contract
    # values and a bare False are decided below without
    # consulting any lane parameter -- False before the
    # depth check, None/True after it -- so a hot caller
    # checking every pointer sample need not rebuild the
    # widened word/flag tuples per call.
    if value is False:
        return True
    if _depth <= 4 and (value is None or value is True):
        return False
    # Lane extras widen the base judgement, never narrow
    # it: a caller passing a subset (wiring's flag keys)
    # must not lose completed_with_errors/partial-success.
    failure_words = tuple(dict.fromkeys(
        FAILURE_WORDS + tuple(failure_words)))
    failure_flag_keys = tuple(dict.fromkeys(
        FAILURE_FLAG_KEYS + tuple(failure_flag_keys)))

    def recurse(v, depth):
        return explicit_failure(
            v, depth, failure_words=failure_words,
            failure_flag_keys=failure_flag_keys,
            error_text_clear=error_text_clear,
            negative_count_failure=negative_count_failure,
            success_keys=success_keys,
            strict_success=strict_success)

    def success_failure(v, depth) -> bool:
        """A present done/heard/approved-style field must say
        yes in a recognised form; corrupt/empty/None is not
        success."""
        if strict_success:
            return v is not True
        if v is True:
            return False
        if v is None or v is False:
            return True
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            # Only a real 1 is a yes; 2/-1/0.5 are corrupt.
            return v != 1
        word = _verdict_word(v)
        if word is not None:
            return word not in _SUCCESS_WORDS
        if isinstance(v, (list, tuple, set, frozenset, dict)):
            return not v or recurse(v, depth + 1)
        return True

    def status_failure(status, depth) -> bool:
        if isinstance(status, bool):
            return status is not True
        if isinstance(status, (int, float)):
            # HTTP-style / exit-style status: 0, negative and
            # 4xx/5xx are failure beside any ok claim.
            return status != status or status <= 0 or \
                status >= 400 or status in (
                    float("inf"), float("-inf"))
        if isinstance(status, (str, bytes, bytearray, list, tuple,
                               set, frozenset, dict)):
            return recurse(status, depth + 1)
        return True

    def entry_failure(key, v, depth) -> bool:
        if key in _ERROR_KEYS:
            if error_text_clear:
                word = _verdict_word(v)
                if word is not None:
                    return word not in (
                        "", "false", "no", "off", "0", "none",
                        "no_error", "no_errors", "error_free",
                        "not_failed", "no_failure", "no_failures")
            return bool(v)
        if key in failure_flag_keys:
            return _flag_failure(v)
        if key in success_keys:
            return success_failure(v, depth)
        if key in _CODE_KEYS:
            return _code_failure(v)
        if key in _COUNT_KEYS or (
                key.endswith("_count")
                and key[:-6] in _COUNT_STEMS):
            return _count_failure(v, negative_count_failure)
        if key in ("message", "reason"):
            word = _verdict_word(v)
            return word is not None and _word_failure(
                word, failure_words)
        if key in _NESTED_KEYS:
            return v is not None and recurse(v, depth + 1)
        if key in _STATUS_KEYS:
            return v is not None and status_failure(v, depth)
        return False

    if value is False:
        return True
    if isinstance(value, (int, float)) \
            and not isinstance(value, bool):
        return value == 0 or value != value \
            or value in (float("inf"), float("-inf"))
    if isinstance(value, (bytes, bytearray, str)):
        word = _verdict_word(value)
        if word is None:
            return True  # unreadable verdict is not success
        return _word_failure(word, failure_words)
    if _depth > 4:
        return True  # nesting past audit depth: unknown
    if isinstance(value, (list, tuple, set, frozenset)):
        if len(value) > 256:
            return True  # failure past the scan cap is unknown
        return any(recurse(v, _depth + 1) for v in value)
    if isinstance(value, dict):
        if len(value) > 1024:
            return True  # failure past the scan cap is unknown
        return any(entry_failure(_norm_key(k), v, _depth)
                   for k, v in value.items())
    if value is None or value is True:
        return False
    # Result objects: a present verdict attribute saying no
    # (or corrupt) is failure, exactly as in a dict.
    try:
        fields = vars(value)
    except Exception:
        fields = None
    if isinstance(fields, dict) and fields:
        if len(fields) > 1024:
            return True
        if any(entry_failure(_norm_key(k), v, _depth)
               for k, v in fields.items()
               if (v is not None or (strict_success
                                     and _norm_key(k)
                                     in success_keys))
               and not callable(v)
               and not (isinstance(k, str)
                        and k.startswith("_"))):
            return True
    for key in (_ERROR_KEYS + failure_flag_keys + success_keys
                + _CODE_KEYS + _COUNT_KEYS + _STATUS_KEYS):
        if not hasattr(value, key):
            continue
        try:
            flag = getattr(value, key)
        except Exception:
            return True
        if callable(flag) or (flag is None and not (
                strict_success and key in success_keys)):
            continue
        if entry_failure(key, flag, _depth):
            return True
    return False
