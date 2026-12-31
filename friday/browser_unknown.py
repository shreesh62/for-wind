"""Caller-side unknown-vs-empty handling for browser-shaped APIs.

The browser implementations keep legacy return shapes (``""`` / ``[]`` /
``None``) and signal an unreadable page separately: ``last_error``,
``_read_unknown``, ``links_supported``, ``summary_known`` /
``dropped_elements``, and result-dict flags such as ``estimated``,
``settle_error``, ``verify_error``, ``changed_unknown`` and ``partial``.

Callers must not read those shapes as "empty page / no links / zero
tabs / blank screenshot / measured viewport / clean page".  This module
is the single place that interpretation lives, so every caller applies
it the same general way (no site/app/test-specific logic).
"""

from __future__ import annotations

import math
import re
from typing import Any, List, Optional, Tuple
from friday.exc_note import exc_note

# Scheme/host shapes are length-bounded and anchored off
# scheme/host characters: an unbounded "[a-z0-9+.-]*" scheme
# or label retried at every offset inside one long word
# backtracks quadratically (50k-char page text took ~47s
# per strip, suite48 browservision34 perception timeout).
# Real schemes/host labels are far below these caps, and a
# match may still start mid-host after a dot, so query
# stripping still lands on deep-subdomain shapes.
_URL_QUERY_RE = re.compile(
    r"((?<![a-z0-9+.-])(?:[a-z][a-z0-9+.-]{0,63}:)?"
    r"//[^\s?#'\"]+)[?#][^\s'\"]*",
    re.IGNORECASE)


# Same home-prefix policy as friday.exc_note: every separator
# spelling, spaced/apostrophe names terminated by the next
# separator (stopping at the space leaked "Smith" from
# C:/Users/Alice Smith/...).
_HOME_RE = re.compile(
    r"(?:[A-Za-z]:[\\/]Users[\\/]"
    r"|(?:\\\\|//)[^\\/\s'\"]+[\\/]"
    r"(?:[^\\/\s'\"]+[\\/])?Users[\\/]"
    r"|/(?:home|Users)/)"
    r"[^\\/'\"]+?(?:'[^\\/'\"]+?)*(?=[\\/])"
    r"|(?:[A-Za-z]:[\\/]Users[\\/]|/(?:home|Users)/)"
    r"[^\\/'\"\s]+", re.IGNORECASE)
# Greedy to the LAST @ before the path: a password may itself
# contain @, and stopping at the first one leaked its tail.
_USERINFO_RE = re.compile(
    r"((?<![a-z0-9+.-])(?:[a-z][a-z0-9+.-]{0,63}:)?//)"
    r"[^\s/?#]+@", re.IGNORECASE)
# Percent-encoded URL shape (https%3A%2F%2Fuser%3Apass%40host%3Ftoken%3Dx):
# the plain patterns above never see the separators, so the
# credential rode through verbatim.
_ENCODED_USERINFO_RE = re.compile(
    r"(%2f%2f)(?:(?!%3f|%23)[^\s])*%40", re.IGNORECASE)
_ENCODED_QUERY_RE = re.compile(
    r"(%3f|%23)[^\s]*", re.IGNORECASE)
# Path parameters (;jsessionid=...) carry session identity in
# the path, where query stripping never looks.
_PATH_PARAM_RE = re.compile(
    r";[a-z0-9_-]*(?:jsessionid|session|sid|token|auth|api[_-]?key"
    r"|secret|password|passwd|credential|csrf|xsrf|jwt)"
    r"[a-z0-9_-]*=[^\s/?#;]*", re.IGNORECASE)
# Percent-encoded path parameter (;jsessionid= as %3b..%3d) and
# backslash-authority / scheme-less host URLs evade the plain
# patterns above while carrying the same credential material.
_ENCODED_PATH_PARAM_RE = re.compile(
    r"%3b[a-z0-9_%-]*(?:session|sid|token|auth|secret|password"
    r"|credential|csrf|jwt)[a-z0-9_%-]*%3d[^\s]*", re.IGNORECASE)
_BACKSLASH_USERINFO_RE = re.compile(
    r"((?<![a-z0-9+.-])(?:[a-z][a-z0-9+.-]{0,63}:)?\\\\)"
    r"[^\s/?#]+@", re.IGNORECASE)
_SCHEMELESS_QUERY_RE = re.compile(
    r"((?<![a-z0-9-])(?:[a-z0-9-]{1,63}\.){1,16}"
    r"[a-z]{2,63}(?:/[^\s?#'\"]*)?)[?#][^\s'\"]*",
    re.IGNORECASE)
# data: URLs carry their payload inline; a token/reset/verify
# path segment carries the credential as the NEXT segment;
# double-percent-encoded separators (%253f) hide the same
# query/userinfo shapes one encoding layer deeper.
_DATA_URL_RE = re.compile(r"data:[^\s,]*,[^\s'\"]*", re.IGNORECASE)
_TOKEN_PATH_RE = re.compile(
    r"(/)(?:reset|verify|verification|confirm|activate|invite"
    r"|token|auth|password|passwd|secret|session|magic[-_]?link"
    r"|one[-_]?time|otp)(/)[^\s/?#'\"]+",
    re.IGNORECASE)
_DOUBLE_ENCODED_QUERY_RE = re.compile(
    r"(%253f|%2523)[^\s]*", re.IGNORECASE)
_DOUBLE_ENCODED_USERINFO_RE = re.compile(
    r"(%252f%252f)(?:(?!%253f|%2523)[^\s])*%2540", re.IGNORECASE)


def _strip_url_secrets(raw: str) -> str:
    # Each pattern is gated on a literal it cannot match
    # without: page text is routinely tens of thousands of
    # chars with no URL shape at all, and scanning it with
    # every credential pattern is the latency trap above.
    # Gates are necessary conditions only, never sufficient,
    # so stripping semantics are unchanged. The gate text
    # is recomputed after a substitution only when the
    # substitution could have created a later trigger
    # (redaction markers introduce no URL punctuation
    # beyond what the matched text already carried, except
    # "[redacted]@" keeping its @), so one lower() up front
    # plus the surviving punctuation is enough: every gate
    # below tests punctuation/encodings that substitutions
    # preserve or that were present in the original.
    low = raw.lower()
    for pattern, repl, gate in (
            (_DATA_URL_RE, "data:[redacted]",
             "data:" in low),
            (_USERINFO_RE, r"\1[redacted]@",
             "//" in low and "@" in low),
            (_BACKSLASH_USERINFO_RE, r"\1[redacted]@",
             "\\\\" in low and "@" in low),
            (_ENCODED_USERINFO_RE, r"\1[redacted]%40",
             "%2f%2f" in low and "%40" in low),
            (_DOUBLE_ENCODED_USERINFO_RE, r"\1[redacted]%2540",
             "%252f%252f" in low and "%2540" in low),
            (_PATH_PARAM_RE, ";[redacted]",
             ";" in low and "=" in low),
            (_ENCODED_PATH_PARAM_RE, "%3b[redacted]",
             "%3b" in low and "%3d" in low),
            (_TOKEN_PATH_RE, r"\1[redacted]\2[redacted]",
             "/" in low),
            (_URL_QUERY_RE, r"\1?[redacted]",
             "//" in low and ("?" in low or "#" in low)),
            (_SCHEMELESS_QUERY_RE, r"\1?[redacted]",
             "." in low and ("?" in low or "#" in low)),
            (_ENCODED_QUERY_RE, r"\1[redacted]",
             "%3f" in low or "%23" in low),
            (_DOUBLE_ENCODED_QUERY_RE, r"\1[redacted]",
             "%253f" in low or "%2523" in low),
            (_HOME_RE, "~",
             "users" in low or "/home/" in low)):
        if gate:
            raw = pattern.sub(repl, raw)
    return raw


# Producer key spellings for the same verdict fields:
# camelCase / hyphenated / glued forms must not evade the
# contradictory-verdict checks that snake_case forms get.
_KEY_ALIASES = {
    re.sub(r"[^a-z0-9]", "", key): key
    for key in (
        "settle_error", "verify_error", "text_error",
        "links_error", "title_error", "locator_error",
        "hydration_error", "perception_error", "url_error",
        "changed_unknown", "scrolled_unknown", "text_unknown",
        "partial", "truncated", "dropped_elements",
        "dialog_handler", "selector_ignored", "error",
        "errors", "success", "ok", "complete", "completed",
        "done", "finished", "failed", "captcha",
        "human_required", "needs_human", "manual_required",
        "ambiguous", "blocked", "unknown", "incomplete",
        "pending", "skipped", "unverified", "not_verified",
        "timed_out", "timeout", "cancelled", "canceled",
        "aborted", "rejected", "needs_approval",
        "approval_required", "not_done", "stale", "fallback",
        "fabricated", "estimated", "measured", "status",
        "text_truncated", "elements_truncated",
        "truncated_label", "label_truncated",
        "landed_unknown", "do_not_retry", "settle_timed_out",
        "hydration_timed_out", "foreground_verified",
        "url_verified", "automation_verified",
        "fill_verified", "settled", "verified",
        "error_code", "exit_code", "returncode",
        "return_code", "http_status", "status_code",
        "state", "outcome", "verdict", "warnings", "warning",
        "degraded", "has_error", "is_truncated", "cached",
    )
}
_KEY_ALIASES.update({
    "errno": "error_code", "exitstatus": "exit_code",
    "httpcode": "http_status", "resultstatus": "status",
    "resultstate": "state",
})


def _canonical_result(result: dict) -> dict:
    """Result dict with aliased verdict keys folded to their
    canonical spelling (exact canonical key wins)."""
    out = dict(result)
    for key, value in result.items():
        if not isinstance(key, str):
            continue
        canonical = _KEY_ALIASES.get(
            re.sub(r"[^a-z0-9]", "", key.lower()))
        if not canonical:
            continue
        if canonical not in out:
            out[canonical] = value
        elif key != canonical and out[canonical] != value:
            # Contradictory spellings of one verdict field
            # (settle_error=None beside settleError="boom",
            # ok=True beside OK=False): the failure/unknown
            # spelling wins, never the clean one.  Clean
            # values are None/""/[]/{} and, for positive
            # verdict keys, True; anything else is evidence.
            clean = (None, "", [], {})
            positive = canonical in (
                "ok", "success", "complete", "completed",
                "done", "finished", "settled", "verified",
                "measured", "foreground_verified",
                "url_verified", "automation_verified",
                "fill_verified", "dialog_handler")
            existing, incoming = out[canonical], value
            if positive:
                if existing is True and incoming is not True:
                    out[canonical] = incoming
            elif existing in clean and incoming not in clean:
                out[canonical] = incoming
            elif canonical in ("status", "state", "outcome",
                               "verdict") and isinstance(
                    incoming, str) and incoming.strip() \
                    and incoming != existing:
                # Two different status words: keep the one
                # that is not a recognised success word.
                ok_words = ("ok", "success", "succeeded",
                            "complete", "completed", "done",
                            "settled", "verified", "ready", "")
                if not isinstance(existing, str) or \
                        existing.strip().lower() in ok_words:
                    if incoming.strip().lower() not in ok_words:
                        out[canonical] = incoming
    return out


def _bounded_note(text: Any, limit: int = 300) -> str:
    """Bounded, redacted diagnostic.

    Error strings from pages/controllers routinely embed the full
    URL (query tokens and userinfo included), home paths and
    labelled secrets; notes travel into history/logs, so they
    get the shared secrets_text policy, not just query stripping.
    """
    if isinstance(limit, bool) or not isinstance(limit, int) \
            or limit < 16:
        limit = 300
    limit = min(limit, 4000)
    try:
        # Bound before redaction: a huge diagnostic must not
        # make the redactor scan unbounded text.  The note is
        # capped far below this anyway.
        raw = text[:20000] if isinstance(text, str) else str(text)[:20000]
    except Exception as exc:  # noqa: BLE001 - diagnostic
        return f"note unreadable: {exc_note(exc)}"[:limit]
    # Strip userinfo/query/home FIRST: the generic redactor
    # can mangle a credential URL into a shape the URL
    # patterns no longer recognise, leaking the password tail.
    raw = _strip_url_secrets(raw)
    try:
        from friday.secrets_text import redact
        out = redact(raw)
    except Exception:
        return "note withheld: redaction failed"[:limit]
    out = _strip_url_secrets(out)
    out = " ".join(out.split())
    return out[:limit]


def typed(exc: BaseException) -> str:
    """Type-qualified error; ``str(exc)`` alone erases empty messages."""
    return exc_note(exc)


def last_error_of(obj: Any) -> Optional[str]:
    """The object's ``last_error`` as a non-empty string, or None.

    A ``last_error`` property that itself raises is unknown state, not
    a clean state, so it is reported (typed) rather than swallowed.
    """
    try:
        err = getattr(obj, "last_error", None)
    except Exception as exc:  # noqa: BLE001 - diagnostic, fail-closed
        return f"last_error unreadable: {typed(exc)}"
    if err is None:
        return None
    try:
        text = str(err).strip()
    except Exception as exc:  # noqa: BLE001 - diagnostic, fail-closed
        return f"last_error unreadable: {typed(exc)}"
    return _bounded_note(text) or None


def empty_unknown(obj: Any, value: Any, kind: str) -> Optional[str]:
    """Reason ``value`` is UNKNOWN rather than legitimately empty.

    Returns None when the value is non-empty (content was actually
    observed) or when it is empty with no error signal (a genuinely
    empty page / list).  Returns a diagnostic string when an empty
    shape arrived together with an error/unsupported signal.
    """
    # Summary-level signals: an unreadable summary or dropped
    # elements beside any shape is partial/unknown, even when
    # last_error was cleared or never set.  An explicit known
    # text read (_read_unknown False) still overrides sticky
    # signals for the text kind, as pinned.
    _text_known = False
    if kind == "text":
        try:
            _text_known = hasattr(obj, "_read_unknown") and \
                getattr(obj, "_read_unknown") is False
        except Exception:
            _text_known = False
    if not _text_known:
        try:
            if hasattr(obj, "summary_known") and \
                    getattr(obj, "summary_known") is not True:
                return (f"{kind} {'partial' if value else 'unknown'}: "
                        "summary not known")
            if hasattr(obj, "dropped_elements"):
                _dropped = getattr(obj, "dropped_elements")
                if not (type(_dropped) is int and _dropped == 0):
                    return (f"{kind} partial: dropped elements "
                            "unknown")
        except Exception as exc:
            return f"{kind} unknown: summary signal unreadable: {typed(exc)}"
    if value:
        # Non-empty is observed content, but a partial/unsupported
        # signal beside it means the enumeration may be incomplete:
        # never read it as the complete list/text.
        if kind == "links":
            try:
                if getattr(obj, "links_supported", True) is not True:
                    return ("links partial: enumeration unsupported "
                            "by this controller")
            except Exception as exc:
                return f"links unknown: links_supported unreadable: {typed(exc)}"
        if kind == "text":
            try:
                if hasattr(obj, "_read_unknown") and \
                        getattr(obj, "_read_unknown") is not False:
                    return (last_error_of(obj)
                            or "text partial: read unknown")
            except Exception as exc:
                return f"text unknown: read flag unreadable: {typed(exc)}"
            if hasattr(obj, "_read_unknown"):
                return None  # explicit known read overrides sticky
        # Content beside a current error signal is partial
        # evidence, never the complete list/text/url.
        err = last_error_of(obj)
        if err:
            return f"{kind} partial: {err}"
        return None
    if kind == "links":
        try:
            links_supported = getattr(obj, "links_supported", True)
        except Exception as exc:  # noqa: BLE001 - unknown, fail-closed
            return f"links unknown: links_supported unreadable: {typed(exc)}"
        if links_supported is not True:
            # Only an explicit True means DOM link enumeration
            # exists; "false"/0/None are corrupt, never known-empty.
            return "links unsupported by this controller (no DOM access)"
    if kind == "text":
        try:
            has_read_unknown = hasattr(obj, "_read_unknown")
            read_unknown = getattr(obj, "_read_unknown", None) \
                if has_read_unknown else None
        except Exception as exc:  # noqa: BLE001 - unknown
            return f"text unknown: read flag unreadable: {typed(exc)}"
        if has_read_unknown:
            # Explicit per-read flag (desktop controller): only
            # False is a known read (overrides a sticky
            # last_error); True -- or any corrupt non-bool --
            # is unknown, never clean.
            if read_unknown is not False:
                return (last_error_of(obj)
                        or "read_text unknown: perception unavailable")
            return None
    err = last_error_of(obj)
    if err:
        return f"{kind} unknown: {err}"
    return None


def read_text_unknown(obj: Any, text: Any) -> Optional[str]:
    """Reason an empty ``read_text`` result is unknown, else None."""
    if not isinstance(text, str):
        return f"text unknown: read_text returned {type(text).__name__}, not str"
    return empty_unknown(obj, text, "text")


def url_unknown(obj: Any, url: Any) -> Optional[str]:
    """Reason an empty ``current_url`` result is unknown, else None."""
    if not isinstance(url, str):
        return f"url unknown: current_url returned {type(url).__name__}, not str"
    if not url.strip():
        # Whitespace is not a URL; it is an unreadable/blank
        # navigation state, never a known current page.
        return last_error_of(obj) or "url unknown: blank url"
    return empty_unknown(obj, url, "url")


def list_unknown(obj: Any, value: Any, kind: str) -> Optional[str]:
    """Reason an empty list result (links/tabs/elements) is unknown."""
    if not isinstance(value, list):
        return f"{kind} unknown: returned {type(value).__name__}, not list"
    return empty_unknown(obj, value, kind)


def screenshot_unknown(obj: Any, shot: Any) -> Optional[str]:
    """Reason a ``None`` screenshot is unknown rather than blank."""
    if isinstance(shot, (bytes, bytearray)) and shot:
        err = last_error_of(obj)
        return f"screenshot partial: {err}" if err else None
    if isinstance(shot, str) and shot.strip():
        err = last_error_of(obj)
        return f"screenshot partial: {err}" if err else None
    if shot is not None and not isinstance(
            shot, (bytes, bytearray, str)):
        return (f"screenshot unknown: capture returned "
                f"{type(shot).__name__}, not image data")
    err = last_error_of(obj)
    return f"screenshot unknown: {err}" if err else \
        "screenshot unknown: capture returned no image data"


def _benign_error(value: Any) -> bool:
    """Empty or explicitly-no-error value: not an error note."""
    if value in (None, "", [], {}):
        return True
    if isinstance(value, str):
        norm = re.sub(r"[^a-z0-9]+", "_",
                      value.strip().lower()).strip("_")
        return norm in ("false", "no", "none", "0",
                        "no_error", "no_errors", "error_free",
                        "not_failed", "no_failure",
                        "no_failures", "failure_free")
    return False


def _code_is_failure(result: dict) -> bool:
    """Nonzero/corrupt error/exit codes and HTTP error statuses
    beside an ok verdict are explicit failure, never clean."""
    result = _canonical_result(result)
    for key in ("error_code", "exit_code", "returncode",
                "return_code"):
        if key in result:
            value = result.get(key)
            if not (type(value) is int and value == 0):
                return True
    for key in ("http_status", "status_code"):
        if key in result:
            value = result.get(key)
            if not (type(value) is int and 100 <= value < 400):
                return True
    return False


def measured_viewport(vp: Any) -> Tuple[Optional[int], Optional[int], Optional[str]]:
    """``(width, height, None)`` only for a measured viewport.

    A fabricated/estimated viewport (``ok: False`` / ``estimated:
    True``), a missing viewport, or non-positive/non-numeric
    dimensions must never scale coordinates for a real click.
    Legacy dicts carrying only positive ``width``/``height`` (no
    flags) are accepted as measured, matching pre-flag callers.
    """
    if not isinstance(vp, dict):
        return None, None, f"viewport unknown: {type(vp).__name__}, not dict"
    vp = _canonical_result(vp)
    if ("estimated" in vp and vp.get("estimated") is not False) or \
            ("ok" in vp and vp.get("ok") is not True) or \
            ("success" in vp and vp.get("success") is not True) or \
            ("partial" in vp and _flag_is_unknown(vp.get("partial"))) or \
            ("truncated" in vp and vp.get("truncated") is not False) or \
            ("landed_unknown" in vp
             and _flag_is_unknown(vp.get("landed_unknown"))) or \
            ("do_not_retry" in vp
             and _flag_is_unknown(vp.get("do_not_retry"))) or \
            ("measured" in vp and vp.get("measured") is not True) or \
            any(key in vp and _flag_is_unknown(vp.get(key))
                for key in ("fallback", "fabricated", "defaulted",
                            "timed_out", "timeout", "cancelled",
                            "canceled", "aborted", "rejected",
                            "needs_approval")) or \
            _code_is_failure(vp) or \
            ("status" in vp and not (
                isinstance(vp.get("status"), str)
                and vp.get("status").strip().lower() in (
                    "ok", "success", "succeeded", "complete",
                    "completed", "done", "measured", "ready",
                    ""))) or \
            any(key in vp and _flag_is_unknown(vp.get(key))
                for key in ("failed", "unknown", "incomplete",
                            "pending", "captcha", "blocked",
                            "ambiguous", "degraded", "stale",
                            "cached", "has_error",
                            "is_truncated")) or \
            any(key in vp and vp.get(key) not in (None, "", [], {})
                for key in ("warnings", "warning")) or \
            any(key in vp and not (
                isinstance(vp.get(key), str)
                and vp.get(key).strip().lower() in (
                    "ok", "success", "succeeded", "complete",
                    "completed", "done", "measured", "ready",
                    ""))
                for key in ("state", "outcome")) or \
            ("verdict" in vp and vp.get("verdict") is not True
             and not (isinstance(vp.get("verdict"), str)
                      and vp.get("verdict").strip().lower() in (
                          "ok", "success", "pass", "passed",
                          "measured", "ready"))) or \
            any(key in vp and not _benign_error(vp.get(key))
                for key in ("error", "errors",
                            "perception_error")):
        # Corrupt flags ("false"/0/1) are not measured proof.
        detail = _bounded_note(vp.get("error") or "estimated/fabricated size")
        return None, None, f"viewport unknown (estimated, not measured): {detail}"
    width, height = vp.get("width"), vp.get("height")
    for name, val in (("width", width), ("height", height)):
        # Range-check before float(): a huge int (10**400) must
        # read unknown, not raise OverflowError into the caller.
        if isinstance(val, bool) or not isinstance(val, (int, float)) \
                or not (1 <= val <= 100_000) \
                or not math.isfinite(float(val)) \
                or float(val) != int(float(val)):
            return None, None, f"viewport unknown: {name} is not a measured size"
    return int(width), int(height), None


def _flag_is_unknown(value: Any) -> bool:
    """True for True and for corrupt flag values; recognised
    false spellings ("false"/"no"/0/"") are a measured False,
    matching the result-dict shapes callers already produce."""
    if value is True:
        return True
    if value is False or value is None:
        return False
    try:
        if type(value) in (int, float) and value == 0:
            return False
    except Exception:
        return True
    if isinstance(value, str) and value.strip().lower() in (
            "false", "no", "0", ""):
        return False
    return True


def _flag_is_measured(value: Any) -> bool:
    if value is True:
        return True
    return isinstance(value, str) and \
        value.strip().lower() in ("true", "yes", "1")


def result_notes(result: Any) -> List[str]:
    """Unknown/partial notes carried by a landed-action result dict.

    ``settle_error`` / ``verify_error`` / ``*_unknown`` mean the action
    landed but its aftermath could not be measured.  That must be
    surfaced as unknown -- never as clean success, and never as a
    failure that invites a duplicate click/send/type.
    """
    if not isinstance(result, dict):
        return [f"result unknown: {type(result).__name__}, not dict"]
    result = _canonical_result(result)
    notes: List[str] = []
    for key in ("settle_error", "verify_error", "text_error",
                "links_error", "title_error", "locator_error",
                "hydration_error", "perception_error", "url_error"):
        # Singular *_error: only None / a benign string is
        # clean; []/{} is a corrupt container, unlike the
        # plural "errors" list where [] means no errors.
        _v = result.get(key)
        _benign = _v is None or (
            isinstance(_v, str) and _benign_error(_v))
        if key in result and not _benign:
            # A present-but-corrupt error value (123/[]/False)
            # is unknown aftermath, never a clean result.
            notes.append(f"{key}: {_bounded_note(result[key])}")
    for key in ("changed_unknown", "scrolled_unknown", "text_unknown"):
        if key in result and _flag_is_unknown(result.get(key)):
            # True means unknown; a corrupt non-bool ("true"/1)
            # is unknown too, never measured-clean.
            notes.append(f"{key}: outcome not measured")
    if "partial" in result and _flag_is_unknown(result.get("partial")):
        notes.append("partial: some reads unknown")
    if "truncated" in result and result.get("truncated") is not False:
        notes.append("truncated: enumeration incomplete")
    if "dropped_elements" in result:
        dropped = result.get("dropped_elements")
        if not (type(dropped) is int and dropped == 0):
            notes.append("dropped_elements: some elements unknown")
    if "dialog_handler" in result and \
            result.get("dialog_handler") is not True:
        notes.append("dialog_handler: native dialogs unhandled")
    if "selector_ignored" in result and _flag_is_unknown(
            result.get("selector_ignored")):
        notes.append("selector_ignored: typing was untargeted")
    _ev = result.get("error")
    if "error" in result and not (
            _ev is None
            or (isinstance(_ev, str) and _benign_error(_ev))):
        notes.append(f"error: {_bounded_note(result['error'])}")
    if "errors" in result and not _benign_error(
            result.get("errors")):
        notes.append(f"errors: {_bounded_note(result['errors'])}")
    if "success" in result and result.get("success") is not True:
        notes.append("success: not confirmed")
    if "ok" in result and result.get("ok") is not True:
        notes.append("ok: not confirmed")
    for key in ("complete", "completed", "done", "finished"):
        if key in result and result.get(key) is not True:
            notes.append(f"{key}: not confirmed")
    for key in ("failed", "captcha", "human_required",
                "needs_human", "manual_required",
                "ambiguous", "blocked", "unknown",
                "incomplete", "pending", "skipped",
                "unverified", "not_verified", "timed_out",
                "timeout", "cancelled", "canceled", "aborted",
                "rejected", "needs_approval",
                "approval_required", "not_done", "stale",
                "fallback", "fabricated", "degraded",
                "cached", "has_error", "is_truncated"):
        if key in result and _flag_is_unknown(result.get(key)):
            notes.append(f"{key}: outcome not clean")
    if _code_is_failure(result):
        notes.append("error/exit/http code: outcome not clean")
    status = result.get("status")
    if "status" in result and not (
            isinstance(status, str)
            and status.strip().lower() in (
                "ok", "success", "succeeded", "complete",
                "completed", "done", "settled", "verified",
                "ready", "approved", "signed_in", "installed",
                "resumed", "sent", "submitted", "landed",
                "playing", "")):
        # A present-but-corrupt status (123/["failed"]/False)
        # beside ok is unknown aftermath, never clean; an
        # unrecognised status word is likewise not success.
        notes.append("status: not confirmed")
    for key in ("state", "outcome"):
        value = result.get(key)
        if key in result and not (
                isinstance(value, str)
                and value.strip().lower() in (
                    "ok", "success", "succeeded", "complete",
                    "completed", "done", "settled", "verified",
                    "ready", "approved", "signed_in",
                    "installed", "resumed", "sent",
                    "submitted", "landed", "playing", "")):
            notes.append(f"{key}: not confirmed")
    if "verdict" in result and result.get("verdict") is not True \
            and not (isinstance(result.get("verdict"), str)
                     and result.get("verdict").strip().lower() in (
                         "ok", "success", "pass", "passed",
                         "verified", "ready")):
        notes.append("verdict: not confirmed")
    for key in ("warnings", "warning"):
        if key in result and result.get(key) not in (
                None, "", [], {}):
            notes.append(
                f"{key}: {_bounded_note(result[key])}")
    for key in ("text_truncated", "elements_truncated",
                "truncated_label", "label_truncated",
                "landed_unknown", "do_not_retry",
                "settle_timed_out", "hydration_timed_out"):
        if key in result and _flag_is_unknown(result.get(key)):
            # hydration_timed_out alone can be a sparse page; it is
            # only noted when another partial signal rides along.
            if key == "hydration_timed_out" and not notes:
                continue
            notes.append(f"{key}: outcome not fully measured")
    for key in ("foreground_verified", "url_verified",
                "automation_verified", "fill_verified"):
        if key in result and result.get(key) is not True:
            notes.append(f"{key}: not verified")
    if "settled" in result \
            and not _flag_is_measured(result.get("settled")):
        notes.append("settled: not measured (post-action state unknown)")
    if "verified" in result \
            and not _flag_is_measured(result.get("verified")):
        notes.append("verified: not confirmed (landed value unknown)")
    # Duplicate evidence is one note, not two.
    return list(dict.fromkeys(notes))


def landed_unknown(result: Any) -> bool:
    """True when a result landed but settle/verify/change is unknown."""
    if not isinstance(result, dict):
        return False
    result = _canonical_result(result)
    def _spelling(value):
        return value is True or (
            type(value) in (int, float) and value == 1) or (
            isinstance(value, str)
            and value.strip().lower() in ("true", "yes", "1"))
    if "ok" in result and not _spelling(result.get("ok")):
        return False
    _ok_spelling = _spelling(result.get("ok")) or \
        _spelling(result.get("success"))
    if not _ok_spelling:
        # Pinned: an explicit ok:"false" failure is not
        # landed-unknown.  A corrupt truthy spelling beside
        # unknown-aftermath notes may still have landed:
        # retrying it could duplicate the action.
        return False
    # Any note result_notes surfaces on an ok result means the
    # action landed with unmeasured aftermath: retrying it could
    # duplicate a send/submit/fill, so it is landed-unknown.
    return bool(result_notes(result))
