"""Secret detection/redaction for text that must never be stored,
spoken, logged, queued, or sent to a model (round2 A-C2/B-C3/C-C5).

One place so conversation memory, task queue, terminal audit,
escalation ledger and cloud payloads share the same policy.
"""
from __future__ import annotations

import re
from typing import Any

# label + value forms: password is X, otp: 123456, api key = ...
_LABEL = (r"(?:password|passwd|pwd|passcode|pin|otp|one[- ]time code|पासवर्ड|"
          r"secret(?:\s*code)?|api[ _-]?key|access[ _-]?token|"
          r"auth[ _-]?token|bearer|private[ _-]?key|seed phrase|"
          r"recovery code|cvv|card number|bank password)")
_SECRET_VALUE = re.compile(
    _LABEL + r"\s*(?:is|hai|:|=|-)?\s*['\"]?([^\s'\"]{3,})",
    re.IGNORECASE)
# Bare credential shapes regardless of label.
_BARE = [
    re.compile(r"\b(?:sk|nvapi|ghp|github_pat|xox[baprs])[-_][A-Za-z0-9_\-]{8,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{8,}", re.IGNORECASE),
    re.compile(r"\b(?:\d[ -]?){13,19}\b"),  # card-like digit runs
]
_LABEL_ONLY = re.compile(_LABEL, re.IGNORECASE)


def contains_secret(text: Any) -> bool:
    """True when text carries an actual secret *value* (not just the
    word 'password' in a benign sentence like 'password field')."""
    s = str(text or "")
    m = _SECRET_VALUE.search(s)
    if m and m.group(1).lower() not in (
            "field", "fields", "manager", "reset", "page", "screen",
            "box", "input", "required", "policy", "forgot", "change",
            "the", "a", "my", "your", "is", "hai"):
        return True
    return any(p.search(s) for p in _BARE)


def mentions_secret_label(text: Any) -> bool:
    return bool(_LABEL_ONLY.search(str(text or "")))


def redact(text: Any) -> str:
    s = str(text or "")
    def _sub(m: re.Match) -> str:
        whole = m.group(0)
        val = m.group(1)
        if val.lower() in ("field", "manager", "reset", "page"):
            return whole
        return whole[:len(whole) - len(val)] + "[redacted]"
    s = _SECRET_VALUE.sub(_sub, s)
    for p in _BARE:
        s = p.sub("[redacted]", s)
    return s


def redact_obj(obj: Any) -> Any:
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if _LABEL_ONLY.fullmatch(str(k).strip()) or re.search(
                    r"(password|secret|token|api[_-]?key|otp|cvv)",
                    str(k), re.IGNORECASE):
                out[k] = "[redacted]"
            else:
                out[k] = redact_obj(v)
        return out
    if isinstance(obj, (list, tuple)):
        return [redact_obj(v) for v in obj]
    return obj


def payload_has_secret(obj: Any) -> bool:
    if isinstance(obj, str):
        return contains_secret(obj)
    if isinstance(obj, dict):
        return any(
            re.search(r"(password|secret|token|api[_-]?key|otp|cvv)",
                      str(k), re.IGNORECASE) and bool(v)
            or payload_has_secret(v) for k, v in obj.items())
    if isinstance(obj, (list, tuple)):
        return any(payload_has_secret(v) for v in obj)
    return False
