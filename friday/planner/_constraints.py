"""Shared text-constraint helpers for the planner layer.

One place owns three questions every planner kept answering with
substring checks (and getting wrong):

- Which part of a goal is actually requested, once negated clauses
  ("do not email anyone or save a file") are removed?
- Which consequential categories does the goal prohibit?
- Does a piece of text mention a category at a word boundary
  ("profile"/"sender"/"admin" are not file/send/dm)?

Pure string logic, no I/O, no model calls.
"""

from __future__ import annotations

import math
import re
from typing import Iterable, Optional, Set

# Consequential / surface categories, as word stems. Matching is
# word-boundary based with common inflections, never substring.
CATEGORY_WORDS = {
    "communicate": (
        "email", "mail", "message", "dm", "send", "text", "reply",
        "whatsapp", "telegram", "inbox", "gmail"),
    "payment": (
        "pay", "buy", "purchase", "order", "checkout", "payment",
        "cart", "book", "reserve", "subscribe"),
    "delete": ("delete", "remove", "erase", "trash", "uninstall"),
    "file": (
        "save", "download", "upload", "attach", "file", "folder",
        "document", "spreadsheet"),
    "post": ("post", "share", "publish", "submit", "comment", "like",
             "follow"),
    "open": ("open", "launch", "visit", "navigate"),
    "call": ("call", "ring", "dial"),
    "run": ("run", "execute", "install"),
}

_INFLECT = r"(?:s|es|ed|ing|d)?"


def _word_re(words: Iterable[str]) -> re.Pattern:
    # Inflections include the dropped-e forms: summarize ->
    # summarizing, produce -> producing, save -> saving.
    variants = []
    for w in words:
        variants.append(re.escape(w) + _INFLECT)
        if w.endswith("e") and " " not in w:
            variants.append(re.escape(w[:-1]) + r"(?:ing|ed)")
    alts = "|".join(sorted(variants, key=len, reverse=True))
    return re.compile(r"(?<![a-z0-9])(?:%s)(?![a-z0-9])" % alts)


_CATEGORY_RES = {name: _word_re(words)
                 for name, words in CATEGORY_WORDS.items()}


def has_word(text: str, words: Iterable[str]) -> bool:
    """Word-boundary (with inflections) mention of any of ``words``."""
    if not isinstance(text, str) or not text:
        return False
    # A bare string is ONE word, never an iterable of characters
    # ("email" must not match the letter "e"); non-string items
    # are malformed input, not words.
    if isinstance(words, str):
        words = (words,)
    try:
        cleaned = tuple(w for w in words if isinstance(w, str) and w)
    except TypeError:
        return False
    if not cleaned:
        return False
    return _word_re(cleaned).search(text.lower()) is not None


def categories_in(text: str) -> Set[str]:
    """Consequential categories mentioned in ``text``."""
    if not isinstance(text, str) or not text:
        return set()
    low = text.lower()
    return {name for name, rx in _CATEGORY_RES.items()
            if rx.search(low)}


_NEGATION_RE = re.compile(
    r"\b(?:do[-\s]+not|don'?t|dont|cannot|can'?t|couldn'?t|shouldn'?t"
    r"|mustn'?t|won'?t|wouldn'?t|never(?:[-\s]+ever)?|not|without|avoid|refrain"
    r"(?:\s+from)?|mat|no\s+need\s+to|no)\b(?![-\w])",
    re.IGNORECASE)
# Postfix prohibition: "sending email is forbidden / not allowed"
# prohibits the whole clause, though the negation trails the action.
_POSTFIX_PROHIBITION_RE = re.compile(
    r"\b(?:is|are|was|were)\s+(?:strictly\s+|absolutely\s+)?"
    r"(?:forbidden|prohibited|banned|not\s+(?:allowed|permitted|okay|ok))"
    r"\b|\b(?:forbidden|prohibited)\s*[:\-]",
    re.IGNORECASE)
# "not only X but also Y" and "whether or not" are not prohibitions;
# "no-code" is excluded by the (?![-\w]) guard above, and a bare
# "no" only counts when it negates a following action/noun phrase
# ("no email needed"), not a topic ("no laptops under 50k" still
# counts as negating that clause's tail, which is the safe read for
# keyword detection: the topic words after it are dropped, never
# turned into actions).
_NOT_ONLY_RE = re.compile(r"\bnot\s+only\b", re.IGNORECASE)

# Clause delimiters. "or"/"nor" inherit a preceding negation
# ("do not email or save"); "and"/"but"/"then" start fresh
# ("do not email, and save the report instead").
_DELIM_RE = re.compile(
    r"(?P<delim>[,;]|\.(?=\s|$)|\b(?:and\s+then|then|but|yet|and|or|nor)\b)",
    re.IGNORECASE)
_INHERIT = {"or", "nor"}


def _split_negation(text: str) -> tuple:
    """(positive_text, prohibited_text) for a goal string."""
    if not isinstance(text, str):
        return "", ""
    # Curly apostrophes (don’t/isn’t) are the same negation.
    text = text.replace("\u2019", "'").replace("\u2018", "'")
    positive, prohibited = [], []
    inherit_neg = False
    pending_neg = False  # pure negation segment ("do not, ...")
    pos = 0
    segments = []  # (delimiter_before, segment)
    for m in _DELIM_RE.finditer(text):
        segments.append((m.group("delim").lower(),
                         text[pos:m.start()]))
        pos = m.end()
    segments.append((None, text[pos:]))
    # First segment has no delimiter; shift so each segment carries
    # the delimiter that precedes it.
    ordered = [("", segments[0][1])]
    for i in range(1, len(segments)):
        ordered.append((segments[i - 1][0], segments[i][1]))
    for delim, segment in ordered:
        seg = segment.strip()
        if delim not in _INHERIT:
            inherit_neg = False
        if not seg:
            continue
        if pending_neg:
            # "do not, under any circumstances, email anyone": the
            # parenthetical between a bare negation and its action
            # does not end the prohibition. It ends once a segment
            # naming a consequential category has been prohibited.
            prohibited.append(seg)
            if categories_in(seg):
                pending_neg = False
                inherit_neg = True
            continue
        if inherit_neg:
            prohibited.append(seg)
            continue
        if _POSTFIX_PROHIBITION_RE.search(seg):
            prohibited.append(seg)
            inherit_neg = True
            continue
        m = None
        _not_only = _NOT_ONLY_RE.search(seg)
        for _cand in _NEGATION_RE.finditer(seg):
            # Only the "not" of "not only" itself is exempt; a
            # second negation in the same clause still prohibits.
            if _not_only and _cand.start() == _not_only.start():
                continue
            m = _cand
            break
        if m is None:
            positive.append(seg)
            continue
        # Keep what precedes the negation ("compare laptops do not
        # buy" -> "compare laptops"); the negated tail is prohibited.
        head = seg[:m.start()].strip(" ,;")
        tail = seg[m.start():].strip()
        if head:
            positive.append(head)
        if tail:
            prohibited.append(tail)
        inherit_neg = True
        if not head and not categories_in(tail):
            # Bare negation with no action yet: the action may be
            # in a following comma segment (parenthetical above).
            pending_neg = True
    return " ".join(positive), " ".join(prohibited)


def positive_text(text: str) -> str:
    """Goal text with negated clauses removed."""
    return _split_negation(text)[0]


def prohibited_text(text: str) -> str:
    """The negated clauses of a goal, joined."""
    return _split_negation(text)[1]


def prohibited_categories(text: str) -> Set[str]:
    """Consequential categories the goal explicitly prohibits."""
    return categories_in(prohibited_text(text))


def as_text(value, limit: int) -> Optional[str]:
    """Strict model-output text: only real strings, bounded.

    Numbers/bools/None/containers are malformed model output, not
    text to type or click ("True"/"None"/"{'x': 1}" must never
    reach the laptop)."""
    if not isinstance(value, str):
        return None
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
        return ""
    return value[:limit]


def as_finite_float(value) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            out = float(value)
        except OverflowError:
            return None  # huge int: corrupt magnitude, not a float
        return out if math.isfinite(out) else None
    if isinstance(value, str):
        try:
            out = float(value.strip())
        except ValueError:
            return None
        return out if math.isfinite(out) else None
    return None


def redacted_bounded(value, limit: int) -> str:
    """Redact BEFORE truncating, then cap.

    Truncating first can cut a secret token in half and leak its
    surviving prefix (the redactor no longer recognises it).
    Only a bounded window past the cap is scanned (the redactor
    is superlinear on long tokens), overlong tokens are clipped
    before scanning, and a secret-shaped partial token at the
    cap boundary is dropped rather than leaked.
    """
    if not isinstance(value, str):
        return ""
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
        return ""
    if limit == 0:
        return ""
    window = value[:limit + 1024]
    # Clip overlong tokens before scanning: a 50k single token
    # must not hang the redactor, and its tail is past any cap
    # this helper serves anyway.
    parts = re.split(r"(\s+)", window)
    window = "".join(
        part[:1000] if len(part) > 1000 and not part.isspace()
        else part for part in parts)
    try:
        from friday.secrets_text import redact
        result = redact(window)[:limit]
    except Exception:  # noqa: BLE001 - never leak on redactor failure
        return ""
    if len(value) > limit and result and not result[-1].isspace():
        tail = result.rsplit(None, 1)[-1]
        # Boundary cuts a token: if it looks secret-shaped
        # (digits/symbols/label), drop it instead of leaking a
        # prefix the redactor could not recognise in full.
        if any(ch.isdigit() for ch in tail) or \
                any(ch in tail for ch in "-_=/+:@"):
            result = result[:len(result) - len(tail)].rstrip()
    return result


_FAILURE_STATUSES = {
    "failed", "failure", "error", "unknown", "partial", "timeout",
    "timed_out", "blocked", "denied", "refused", "cancelled",
    "canceled", "incomplete", "unverified", "needs_repair",
    "unsuccessful", "rejected", "aborted", "expired", "not_done",
    "not_completed", "in_progress", "pending", "running", "queued",
    "skipped", "dropped", "invalid", "unavailable", "down",
}
_BOOL_FIELDS = ("ok", "success", "is_success", "completed", "sent",
                "achieved", "handled", "done", "complete", "finished",
                "verified", "delivered", "published", "uploaded")
_ERROR_FIELDS = ("error", "errors", "failure", "exception",
                 "error_message", "error_detail")
_CODE_FIELDS = ("error_code", "exit_code", "return_code")
_FLAG_FIELDS = ("blocked", "needs_repair", "truncated", "timed_out",
                "partial", "failed", "captcha")


def explicit_failure(record, ignore=()) -> bool:
    """True when a result/response explicitly contradicts success.

    Checks the fields a success claim can hide beside: ok/success/
    completed/... explicitly false (including "false"/0 forms), a
    failed/blocked/unknown status, a blocked/needs-repair/truncated
    flag that is not exactly False, or a non-empty error. Missing
    fields are not failure (pinned: missing finish_reason/ok is
    accepted by callers that allow it); unreadable fields are.
    """
    def _get(name):
        if isinstance(record, dict):
            return record.get(name, None), name in record
        try:
            value = getattr(record, name, None)
        except Exception:  # noqa: BLE001 - unreadable is unknown
            return None, True
        # A method sharing the field name (ActionResult.success /
        # .blocked classmethods) is not an outcome field.
        if callable(value):
            return None, False
        return value, hasattr(record, name)

    for name in _BOOL_FIELDS:
        if name in ignore:
            continue
        value, present = _get(name)
        if not present or value is None or value is True:
            continue
        if isinstance(value, str) and value.strip().lower().strip(".!") \
                in ("true", "yes", "1", "ok", "success", "done",
                    "completed", "verified"):
            continue
        if isinstance(value, (int, float)) \
                and not isinstance(value, bool) and value == 1:
            continue
        # Explicit false forms AND corrupt values ("banana", [],
        # 2) are not a success verdict: present-but-unreadable
        # fails closed, like the flag fields below.
        return True
    for name in ("status", "state", "result_status"):
        if name in ignore:
            continue
        value, present = _get(name)
        if present and value is not None \
                and not isinstance(value, str):
            return True  # corrupt status is unknown, not clean
        if present and isinstance(value, str):
            # "failed." / "error: boom" / "not-done" are the same
            # explicit failure as the bare status word.
            norm = re.sub(r"[^a-z]+", "_",
                          value.strip().lower()).strip("_")
            head = norm.split("_", 1)[0]
            if norm in _FAILURE_STATUSES or (
                    head in _FAILURE_STATUSES and re.match(
                        re.escape(head) + r"[\s:;,.!]",
                        value.strip().lower())):
                return True
            # Compound statuses ("partial_failure", "send_failed",
            # "not_sent", "undelivered") name the same failure;
            # "error_free" is the clean exception.
            tokens = norm.split("_")
            if tokens[-1:] == ["free"] and len(tokens) == 2:
                continue
            if norm in ("no_error", "without_error", "no_failure",
                        "not_failed", "no_errors"):
                continue
            if any(tok in _FAILURE_STATUSES for tok in tokens) \
                    or norm.startswith(("not_", "un")) and norm in (
                        "not_sent", "not_delivered", "not_verified",
                        "undelivered", "unverified", "unsuccessful"):
                return True
    for name in _FLAG_FIELDS:
        if name in ignore:
            continue
        value, present = _get(name)
        if present and value is not False:
            # A present-but-None/"false" flag is unknown, not clean.
            return True
    for name in _ERROR_FIELDS:
        if name in ignore:
            continue
        value, present = _get(name)
        if present and value is not None and value is not False:
            if isinstance(value, str) and value.strip():
                return True
            if isinstance(value, (list, tuple, dict, set)) and value:
                return True
            if value is True:
                return True
            if isinstance(value, (int, float)) \
                    and not isinstance(value, bool) and value != 0:
                return True
            if isinstance(value, (bytes, bytearray)) and value:
                return True
    for name in _CODE_FIELDS:
        if name in ignore:
            continue
        value, present = _get(name)
        if not present or value is None or value is False:
            continue
        if isinstance(value, (int, float)) \
                and not isinstance(value, bool):
            if value != 0:
                return True
            continue
        if isinstance(value, str) and value.strip().lower() \
                in ("", "0", "ok", "none", "success"):
            continue
        return True  # named error/exit code beside an ok claim
    return False


def bounded_goal(value, limit: int = 4000) -> str:
    """Goal/context text safe to put in a prompt: str-only, capped,
    secrets redacted before truncation."""
    return redacted_bounded(value, limit)
