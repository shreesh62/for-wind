"""Template placeholder keys are not keys.

A fresh install often starts from a copied ``.env.example`` or a
setup guide.  Values like ``change-me`` or ``nvapi-xxxx`` in that
file must never count as a configured panel/provider key: the
panel would otherwise accept a publicly known "secret", a
non-loopback bind would look protected, and setup would report a
key where none was ever pasted.  One shared predicate so auth,
env seeding, the doctor and the paste-key flow agree.
"""
from __future__ import annotations

import re
import unicodedata

_EXACT = {
    "", "change-me", "changeme", "change_me", "your-key-here",
    "your_key_here", "your-api-key", "your_api_key", "placeholder",
    "todo", "tbd", "example", "example-key", "sample-key",
    "insert-key-here", "insert_key_here", "replace-me",
    "replace_me", "replace-with-your-key", "none", "null",
    "undefined", "xxx", "xxxx", "xxxxx", "...", "sk-...",
    "nvapi-...", "sk-or-...", "password", "admin", "letmein",
    "123456", "default", "test", "demo", "sample", "yourkey",
}
# Provider-shaped templates: nvapi-xxxx, sk-or-your-key, gsk_0000.
_TEMPLATE_TAIL = re.compile(
    r"^(?:x+|\*+|0+|\.+|(?:x{3,}|\*{3,}|0{3,})\d*|your[-_].*|example.*|placeholder.*|"
    r"insert[-_].*|replace[-_].*|change[-_]?me.*)$",
    re.IGNORECASE)
# Segment-wise templates: xxxx-xxxx, 0000-0000, your-api-key-here,
# insert-your-key-here -- every segment is template vocabulary.
_TEMPLATE_SEGMENTS = {
    "x", "xx", "xxx", "xxxx", "xxxxx", "0", "00", "000", "0000",
    "your", "insert", "replace", "change", "me", "api", "key",
    "here", "placeholder", "example", "sample", "todo", "tbd",
    "token", "secret", "value", "goes", "paste", "enter", "add",
    "please", "this", "that", "dummy", "fake", "mock",
}
_TEMPLATE_WORD = re.compile(
    r"^(?:x+|\*+|0+|\.+)$", re.IGNORECASE)
_PREFIXES = ("nvapi-", "sk-or-", "sk-", "gsk_", "AIza")


def is_placeholder_key(value) -> bool:
    """True for empty/template values, False for a real-looking
    key.  Deliberately narrow: a short user-chosen panel key is
    weak but real, and is not second-guessed here."""
    if not isinstance(value, str):
        return True
    text = value.strip()
    # Bracket/backtick/quote wrappers are presentation, not
    # value: "[insert key]", "{your-api-key}", "`change-me`".
    for _ in range(4):
        stripped = text.strip().strip("\"'`").strip()
        if len(stripped) >= 2 and (
                (stripped[0], stripped[-1]) in (
                    ("[", "]"), ("{", "}"), ("(", ")"))):
            stripped = stripped[1:-1].strip()
        if stripped == text:
            break
        text = stripped
    text = text.rstrip("!").strip()
    # Fullwidth/zero-width spellings of a template are the
    # same publicly-known placeholder ("change\u200b-me").
    text = "".join(
        c for c in unicodedata.normalize("NFKC", text)
        if unicodedata.category(c) != "Cf")
    if any(ord(c) < 0x20 or ord(c) == 0x7f for c in text):
        # CR/LF in a key is header/log injection, never a key.
        return True
    # Pasted wrappers are not values: "Bearer <key>" and
    # "api_key=<key>" judge the inner value, so a template
    # inside the wrapper is still a template.
    # Wrappers nest ("Authorization: Bearer change-me"):
    # strip them all, bounded, judging the innermost value.
    for _ in range(3):
        wrapper = re.match(
            r"(?i)(?:bearer\s+|[a-z][a-z0-9_-]*\s*[:=]\s*)(.+)$",
            text)
        if not wrapper:
            break
        text = wrapper.group(1).strip().strip("\"'`").strip()
    low = text.lower()
    if low in _EXACT:
        return True
    if (text.startswith("<") and text.endswith(">")) or \
            (text.startswith("${") and text.endswith("}")) or \
            (text.startswith("{{") and text.endswith("}}")):
        return True
    # Env-reference spellings are not values: $API_KEY,
    # %API_KEY%, env:API_KEY.
    if re.fullmatch(r"\$[A-Za-z_][A-Za-z0-9_]*", text) or \
            re.fullmatch(r"\$\([A-Za-z_][A-Za-z0-9_]*\)", text) or \
            re.fullmatch(r"%[A-Za-z_][A-Za-z0-9_]*%", text) or \
            re.fullmatch(r"env:(?://)?[A-Za-z_][A-Za-z0-9_]*",
                         text, re.IGNORECASE):
        return True
    if set(text) <= {"x", "X", "*", ".", "0", "-", "_", "#"} \
            and len(text) >= 3:
        return True
    # Glued template phrases: yourkeyhere, insertkeyhere.
    if re.fullmatch(
            r"(?:your|insert|enter|paste|replace|add)"
            r"(?:api)?key(?:here)?", low):
        return True
    segments = [seg for seg in re.split(r"[-_./ ]+", low) if seg]
    if len(segments) >= 2 and all(
            seg in _TEMPLATE_SEGMENTS
            or _TEMPLATE_WORD.match(seg) for seg in segments):
        return True
    # dummy-key / fake-key: a template head with only
    # template/digit tail segments is a template, however
    # the digits are spelled. ("test-key-123" stays a weak
    # but real user-chosen key, deliberately not judged.)
    if len(segments) >= 2 and segments[0] in (
            "dummy", "fake", "mock", "sample",
            "example") and all(
            seg in _TEMPLATE_SEGMENTS or seg.isdigit()
            or _TEMPLATE_WORD.match(seg)
            for seg in segments[1:]):
        return True
    for prefix in _PREFIXES:
        # Provider prefixes pasted in another case ("SK-XXXX",
        # "NVAPI-XXXX") are the same template; a case-sensitive
        # check counted them as real configured keys.
        if low.startswith(prefix.lower()):
            tail = text[len(prefix):]
            if _TEMPLATE_TAIL.match(tail):
                return True
            # Versioned template: sk-or-v1-xxxx -- a version
            # segment does not make the placeholder tail real.
            tail_segments = [seg for seg in
                             re.split(r"[-_]+", tail.lower()) if seg]
            # A template segment anywhere in the tail
            # (sk-proj-xxxx, nvapi-abc-xxxx) is a template:
            # a version/product segment before it does not
            # make the placeholder tail a real key.
            if any(_TEMPLATE_WORD.match(seg)
                   and len(seg) >= 3 for seg in tail_segments):
                return True
            if tail_segments and all(
                    seg in _TEMPLATE_SEGMENTS
                    or _TEMPLATE_WORD.match(seg)
                    or re.fullmatch(r"v\d+", seg)
                    for seg in tail_segments) and any(
                    _TEMPLATE_WORD.match(seg)
                    or seg in ("your", "placeholder", "example",
                               "insert", "replace", "change")
                    for seg in tail_segments):
                return True
            return False
    return False


def real_key_or_empty(value) -> str:
    """The value if it is a real key, else "" (fail closed).

    A pasted wrapper ("Bearer <key>", "api_key=<key>") is
    presentation, judged by its inner value above; returning
    the wrapper whole would ship "Bearer Bearer ..." as the
    credential, so the inner value is what returns.
    """
    if is_placeholder_key(value):
        return ""
    text = str(value).strip().strip("\"'`").strip()
    for _ in range(3):
        wrapper = re.match(
            r"(?i)(?:bearer\s+|[a-z][a-z0-9_-]*\s*[:=]\s*)(.+)$",
            text)
        if not wrapper:
            break
        inner = wrapper.group(1).strip().strip("\"'`").strip()
        if not inner or any(ch.isspace() for ch in inner):
            break
        text = inner
    return text
