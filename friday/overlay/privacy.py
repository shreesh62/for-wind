"""Privacy-safe labels for the virtual cursor and task progress UI.

The overlay is visible to anyone looking at the screen (and may be
screenshotted for evidence), so labels are held to a stricter standard
than logs: never typed text, never credentials, never message bodies,
never full URLs with query strings, never email addresses or phone
numbers.  A label says *what kind of thing* JARVIS is touching
("Clicking Compose", "Typing in Search mail") and nothing private.

Original implementation.  Mechanism context (see NOTICE.md): the
Skydive-alternative survey found companion overlays that caption the
action about to happen (Freefall, MIT) and highlight the candidate
control before acting (Opensky, MIT); no code was copied from any of
them, and the redaction policy here is JARVIS's own, built on
``friday.secrets_text``.
"""
from __future__ import annotations

import re
from typing import Optional
from urllib.parse import urlparse

from friday.secrets_text import contains_secret, redact

MAX_LABEL = 72
MAX_GOAL = 110
MAX_DETAIL = 240

_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b")
_PHONE = re.compile(r"(?<!\d)(?:\+?\d[\s-]?){9,14}\d(?!\d)")
_OTP = re.compile(r"\b\d{4,8}\b")
_URL = re.compile(r"https?://[^\s'\"]+", re.IGNORECASE)
# Long opaque tokens (session ids, hashes) never belong in a label.
_TOKEN = re.compile(r"\b[A-Za-z0-9_\-]{24,}\b")
_PATH = re.compile(r"(?:[A-Za-z]:\\|~/|/home/|/Users/)[^\s'\"]*")
_WHITESPACE = re.compile(r"\s+")

# Words that mark a field/control as secret-bearing.  The label may say
# "password field" (that is not a secret) but never echo a value.
_SECRET_FIELD = re.compile(
    r"password|passcode|\botp\b|\bpin\b|cvv|secret|token|api[ _-]?key",
    re.IGNORECASE)


def _host_only(url: str) -> str:
    try:
        host = urlparse(url).hostname or ""
    except Exception:
        host = ""
    return host or "a website"


def safe_text(text: object, *, limit: int = MAX_DETAIL) -> str:
    """Redact and bound arbitrary text for display on the overlay."""
    s = redact(str(text or ""))
    s = _URL.sub(lambda m: _host_only(m.group(0)), s)
    s = _EMAIL.sub("[email]", s)
    s = _PHONE.sub("[number]", s)
    s = _PATH.sub("[path]", s)
    s = _TOKEN.sub("[id]", s)
    s = _WHITESPACE.sub(" ", s).strip()
    if len(s) > limit:
        s = s[: max(0, limit - 1)].rstrip() + "…"
    return s


def safe_goal(goal: object) -> str:
    """A task goal as shown on a progress card.

    Goals are user words, but they can still contain a pasted secret,
    an email address or a private URL, so they go through the same
    redaction.  A secret-bearing goal is replaced wholesale, matching
    the panel's existing refusal to queue such tasks.
    """
    raw = str(goal or "")
    if contains_secret(raw):
        return "[redacted secret-bearing task]"
    return safe_text(raw, limit=MAX_GOAL) or "Task"


def safe_target_label(target: object, *, role: str = "") -> str:
    """Element label safe to draw next to the cursor.

    Identity labels (a person's name on a DM thread) are exactly what
    the user needs to see to verify JARVIS picked the right row, so a
    short plain name is kept.  Anything that looks like an email,
    phone, OTP, token, path or secret value is masked.
    """
    raw = str(target or "").strip()
    if not raw:
        return ""
    if raw.lower().startswith(("http://", "https://")):
        return _host_only(raw)
    s = safe_text(raw, limit=MAX_LABEL)
    # A bare digit run in a label is an OTP/account fragment, not a name.
    if _OTP.fullmatch(s.replace(" ", "")):
        return "[code]"
    return s


_VERBS = {
    "open": "Opening",
    "click": "Clicking",
    "type": "Typing in",
    "key": "Pressing",
    "scroll": "Scrolling",
    "wait": "Waiting",
    "read": "Reading",
    "screenshot": "Capturing",
    "hover": "Pointing at",
    "drag": "Dragging",
    "select": "Selecting",
}


def step_label(action: str, target: object = "", *,
               typed_chars: Optional[int] = None) -> str:
    """Plain-language step label.  Typed *content* is never included;
    at most its length, and not even that for secret fields."""
    action = str(action or "").strip().lower()
    label = safe_target_label(target)
    if action == "type":
        if _SECRET_FIELD.search(str(target or "")):
            return "Typing in a password field" \
                if "password" in str(target).lower() \
                else "Typing in a secure field"
        base = f"Typing in {label}" if label else "Typing"
        if typed_chars:
            base += f" ({typed_chars} characters)"
        return base[:MAX_LABEL]
    if action == "scroll":
        direction = str(target or "down").strip().lower()
        if direction in ("up", "down", "left", "right"):
            return f"Scrolling {direction}"
        return "Scrolling"
    if action == "key":
        key = safe_target_label(target)
        return f"Pressing {key}" if key else "Pressing a key"
    if action == "open":
        return f"Opening {label}" if label else "Opening"
    verb = _VERBS.get(action)
    if verb:
        return f"{verb} {label}".strip()[:MAX_LABEL]
    return safe_text(f"{action} {label}".strip(), limit=MAX_LABEL) \
        or "Working"


def command_label(argv) -> str:
    """Terminal progress label: program name only, never arguments
    (arguments carry paths, tokens and message text)."""
    try:
        prog = str(list(argv)[0]) if argv else ""
    except Exception:
        prog = ""
    prog = prog.replace("\\", "/").rstrip("/").split("/")[-1]
    prog = re.sub(r"\.(exe|bat|cmd|ps1|sh)$", "", prog,
                  flags=re.IGNORECASE)
    prog = safe_text(prog, limit=32)
    return f"Running {prog}" if prog else "Running a command"


def evidence_label(evidence: object) -> str:
    """Verification evidence, bounded and redacted.  Evidence strings
    quote expected page text, which can be private, so quotes are
    shortened aggressively."""
    raw = str(evidence or "")
    if _SECRET_FIELD.search(raw) or contains_secret(raw):
        return "evidence recorded (details hidden)"
    s = safe_text(raw, limit=MAX_DETAIL)
    # Drop quoted spans longer than a short UI label.
    s = re.sub(r"'[^']{41,}'", "'…'", s)
    s = re.sub(r'"[^"]{41,}"', '"…"', s)
    return s
