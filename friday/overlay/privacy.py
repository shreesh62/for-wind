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

import hashlib
import re
import threading
import unicodedata
from typing import Optional
from urllib.parse import urlparse

from friday.secrets_text import contains_secret, redact

MAX_LABEL = 72
MAX_GOAL = 110
MAX_DETAIL = 240

_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b")
_PHONE = re.compile(r"(?<!\d)(?:\+?\d[\s-]?){9,14}\d(?!\d)")
_OTP = re.compile(r"\b\d{4,8}\b")
_URL = re.compile(
    r"(?:https?://|ftp://|file://|www\.)[^\s'\"]+", re.IGNORECASE)
# Long opaque tokens (session ids, hashes) never belong in a label.
_TOKEN = re.compile(r"\b[A-Za-z0-9_\-]{24,}\b")
_PATH = re.compile(
    r"(?:[A-Za-z]:\\|\\\\[^\\\s]+\\|~/|/home/|/Users/)"
    r"[^\s'\"]*")
_WHITESPACE = re.compile(r"\s+")
# Identity PII values: labelled date of birth / home address.
# The label may show ("date of birth [date]"); the value never
# does.  Bare dates and street names are ordinary labels and
# stay ("MG Road station", a calendar date).
_DOB = re.compile(
    r"\b(?P<label>date\s+of\s+birth|d\.?o\.?b\.?|born(?:\s+on)?|"
    r"birth\s*date|janm\s*(?:tithi|din|tareekh|tarikh|date))"
    r"\b\s*(?:[:\-]|\bis\b|\bwas\b)?\s*"
    r"(?:\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}"
    r"|\d{4}[/\-.]\d{1,2}[/\-.]\d{1,2}"
    r"|\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|"
    r"nov|dec)[a-z]*\.?\s+\d{4}"
    r"|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)"
    r"[a-z]*\.?\s+\d{1,2},?\s+\d{4})",
    re.IGNORECASE)
_ADDRESS = re.compile(
    r"\b(?P<label>(?:home|residential|postal|permanent|"
    r"current|mailing|billing|shipping)?\s*address)\b"
    r"\s*(?:[:\-]|\bis\b)\s*[^\n;]+",
    re.IGNORECASE)
_ADDRESS_HI = re.compile(
    r"\b(?P<label>(?:mera\s+|ghar\s+ka\s+|apna\s+)?pata)"
    r"\s*(?:[:\-]|\bis\b)\s*[^\n;]+",
    re.IGNORECASE)
_ADDRESS_HI_STREET = re.compile(
    r"\b(?P<label>pata)\b\s+"
    r"\d{1,5}[a-z]?\b[^\n;]*?\b(?:road|rd|street|st|"
    r"avenue|ave|lane|ln|nagar|chowk|marg|sector|colony|"
    r"society)\b[^\n;,]*(?:,\s*[^\n;,]+)?",
    re.IGNORECASE)
_ADDRESS_STREET = re.compile(
    r"\b(?P<label>address)\b\s+"
    r"\d{1,5}[a-z]?\b[^\n;]*?\b(?:road|rd|street|st|avenue|"
    r"ave|lane|ln|nagar|chowk|marg|sector|colony|society)\b"
    r"[^\n;,]*(?:,\s*[^\n;,]+)?",
    re.IGNORECASE)

# Words that mark a field/control as secret-bearing.  The label may say
# "password field" (that is not a secret) but never echo a value.
_SECRET_FIELD = re.compile(
    r"password|pass[\s\-]*word|passcode|passphrase|pass[\s\-]+phrase|passwd|"
    r"\bpwd\b|\bmpin\b|\bupin\b|seed[\s_\-]*phrase|mnemonic|"
    r"private[\s_\-]*key|signing[\s_\-]*key|secret[\s_\-]*key|credentials?|"
    r"verification[\s_\-]*code|auth[\s_\-]*code|security[\s_\-]*code|"
    r"recovery\s+code|backup\s+code|authenticator|"
    r"one[ -]?time\s+code|\botp\b|\bpin\b|cvv|\bssn\b|"
    r"social\s+security|\biban\b|secret|token|api[ _-]?key|"
    r"session\s+id|card\s+number|account\s+number|"
    r"security\s+answer|maiden\s+name",
    re.IGNORECASE)
# Labelled forms the shared redactor misses: "pass phrase is X",
# "pwd X", grouped social-security digits.
_PASS_PHRASE = re.compile(
    r"\b(?P<label>pass[\s\-]+phrase|passphrase|pass[\s\-]+word|secret[\s_\-]*key|seed[\s_\-]*phrase|pwd|mpin|upin)\b"
    r"(?:\s*(?:is|:|=)\s*\S+|\s+\S{4,})",
    re.IGNORECASE)
_SSN = re.compile(
    r"\b(?P<label>social\s+security(?:\s+number)?|ssn)\b"
    r"\s*[:\-]?\s*(?:\d[ -]?){8,}\d",
    re.IGNORECASE)


def _host_only(url: str) -> str:
    try:
        host = urlparse(url).hostname or ""
    except ValueError:
        # Malformed authority (e.g. bad IPv6 literal):
        # host unknown, never the raw URL.
        host = ""
    return host or "a website"


# The overlay re-renders the same label at display rate and
# tick() reports it while idle, so re-running the full
# redaction regex battery per frame made idle cost ~30us/tick
# instead of near-zero.  Cache the *redacted* result keyed by
# a digest of the input (never the raw text, which may carry
# a secret): a changed label is a different digest and is
# always re-redacted, so mutation cannot smuggle raw text in.
_SAFE_TEXT_CACHE: dict = {}
_SAFE_TEXT_CACHE_LOCK = threading.Lock()
_SAFE_TEXT_CACHE_MAX = 128


def safe_text(text: object, *, limit: int = MAX_DETAIL) -> str:
    """Redact and bound arbitrary text for display on the overlay."""
    if isinstance(limit, bool) \
            or not isinstance(limit, (int, float)):
        limit = MAX_DETAIL
    try:
        limit = int(limit)
    except (OverflowError, ValueError):
        limit = MAX_DETAIL
    limit = max(0, min(1000, limit))
    if limit == 0:
        return ""
    if text == "":
        # _safe_text_compute("") is "" by construction
        # (every substitution is a no-op on empty); skip the
        # digest/cache/battery -- most step fields are empty
        # and snapshot polls call this per field per step.
        return ""
    cache_key = None
    if isinstance(text, str) and len(text) <= 2000:
        cache_key = (hashlib.sha256(
            text.encode("utf-8", "surrogatepass")).digest(),
            limit)
        with _SAFE_TEXT_CACHE_LOCK:
            hit = _SAFE_TEXT_CACHE.get(cache_key)
        if hit is not None:
            return hit
    result = _safe_text_compute(text, limit)
    if cache_key is not None:
        with _SAFE_TEXT_CACHE_LOCK:
            if len(_SAFE_TEXT_CACHE) >= _SAFE_TEXT_CACHE_MAX:
                _SAFE_TEXT_CACHE.pop(
                    next(iter(_SAFE_TEXT_CACHE)), None)
            _SAFE_TEXT_CACHE[cache_key] = result
    return result


def _safe_text_compute(text: object, limit: int) -> str:
    # Bound before regex work: a megabyte label must not pin
    # the overlay thread in redaction patterns.
    # Non-text is unknown; str() can leak/raise before bounding.
    # Fullwidth/zero-width obfuscation must not hide a secret
    # label from the redactor: normalise before redacting.
    raw = unicodedata.normalize("NFKC", text[:20000]) \
        if isinstance(text, str) else ""
    # Cf (bidi/zero-width) plus Cc/Cs: null bytes, ANSI
    # escapes and lone surrogates in a command must not reach
    # overlay labels, progress events or logs (terminal/log
    # injection, unencodable payloads). Whitespace controls
    # stay; _WHITESPACE collapses them below.
    raw = "".join(
        ch for ch in raw
        if unicodedata.category(ch) not in ("Cf", "Cs")
        and (unicodedata.category(ch) != "Cc"
             or ch in "\t\n\r\f\v"))
    raw = re.sub(
        r"(\*\*|__)(?=[A-Za-z])"
        r"|(?<![`])`(?=[A-Za-z])"
        r"|(?<=[A-Za-z])(\*\*|__)"
        r"|(?<=[A-Za-z])`(?![`])",
        "", raw)
    # Before redact(): it eats the first digit group of a
    # grouped SSN and leaves the rest readable.
    s = re.sub(r"\b(?:\d{4}[- ]){3}\d{4}\b", "[number]", raw)
    s = re.sub(r"\b(seed[\s_\-]*phrase|mnemonic)\b"
               r"(?:\s*(?:is|:|=)\s*|\s+)[^\n;.]+",
               r"\1 [redacted]", s, flags=re.IGNORECASE)
    s = _PASS_PHRASE.sub(
        lambda m: m.group("label") + " [redacted]", s)
    s = _SSN.sub(
        lambda m: m.group("label") + " [redacted]", s)
    s = redact(s)
    s = _DOB.sub(lambda m: m.group("label") + " [date]", s)
    s = _ADDRESS.sub(lambda m: m.group("label") + ": [address]", s)
    s = _ADDRESS_STREET.sub(
        lambda m: m.group("label") + " [address]", s)
    s = _ADDRESS_HI.sub(
        lambda m: m.group("label") + ": [address]", s)
    s = _ADDRESS_HI_STREET.sub(
        lambda m: m.group("label") + " [address]", s)
    s = re.sub(r"\b(?:\d[ .,_:/-]?){9,18}\d\b", "[number]", s)
    s = re.sub(r"\b(?:\d[ -]){3,7}\d\b", "[code]", s)
    s = re.sub(r"(?:\+\d{1,3}[ -]?)?\(\d{3,5}\)[ -]?\d{3,5}"
               r"[ -]?\d{4}\b", "[number]", s)
    s = re.sub(
        r"\b(code|pin)\b\s*(?:is|:|=)\s*"
        r"(?:\d[ -]?){3,7}\d\b",
        r"\1 [redacted]", s, flags=re.IGNORECASE)
    s = re.sub(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}"
               r"-[0-9a-fA-F]{4}-(?:[0-9a-fA-F]{12}\b|\[(?:number|id)\])", "[id]", s)
    s = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "[address]", s)
    s = re.sub(r"\b(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}\b",
               "[id]", s)
    s = re.sub(r"\$\{[^}]+\}(?:/\S*)?", "[path]", s)
    s = re.sub(
        r"\b(?:[\w-]+\.)+(?:com|in|org|net|io|ai|co|dev|app|"
        r"edu|gov|info|me|tv|uk|us)(?:\.[\w-]+)?/\S*",
        "[link]", s, flags=re.IGNORECASE)
    s = re.sub(r"\b(?:mailto|tel|sms):\S+", "[link]", s,
               flags=re.IGNORECASE)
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
    raw = goal[:20000] if isinstance(goal, str) else ""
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
    raw = target.strip()[:20000] if isinstance(target, str) else ""
    if not raw:
        return ""
    if raw.lower().startswith(("http://", "https://")):
        return _host_only(raw)
    s = safe_text(raw, limit=MAX_LABEL)
    # A bare digit run in a label is an OTP/account fragment, not a name.
    if _OTP.fullmatch(re.sub(r"[\s\-]", "", s)):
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
    "write_file": "Writing",
}


def _open_target_label(target: object,
                       display_target: str = "") -> str:
    """What an ``open`` step will actually open, as a label.

    ``display_target`` is the surface-resolved phrase (profile
    preferred app applied, e.g. "RustyFiles" or "Downloads in
    RustyFiles"); without it, known app/folder/launch-id targets
    are canonicalised (explorer -> File Explorer, calc ->
    Calculator, msedge -> Microsoft Edge) so a raw planner token
    never reaches the cursor.  Unknown names keep their casing;
    URLs show the host; local paths show the file/folder name,
    never the full path."""
    if display_target:
        return safe_text(display_target, limit=MAX_LABEL)
    raw = target.strip()[:500] if isinstance(target, str) else ""
    if not raw:
        return ""
    if raw.lower().startswith(("http://", "https://")):
        return _host_only(raw)
    try:
        from friday.windows.app_launch import resolved_display_name
        resolved = resolved_display_name(raw)
    except Exception:
        resolved = ""
    return safe_text(resolved or safe_target_label(raw),
                     limit=MAX_LABEL)


_MEDIA_LABELS = {
    "play": "Playing music", "resume": "Playing music",
    "pause": "Pausing music", "stop": "Pausing music",
    "next": "Next track", "skip": "Next track",
    "previous": "Previous track", "prev": "Previous track",
    "now_playing": "Checking what's playing",
    "spotify_search_play": "Playing music",
}
_LEVEL_LABELS = {
    ("volume", "mute"): "Muting volume",
    ("volume", "unmute"): "Unmuting volume",
    ("volume", "up"): "Turning volume up",
    ("volume", "down"): "Turning volume down",
    ("volume", "set"): "Setting volume",
    ("brightness", "up"): "Turning brightness up",
    ("brightness", "down"): "Turning brightness down",
    ("brightness", "set"): "Setting brightness",
}


def step_label(action: str, target: object = "", *,
               typed_chars: Optional[int] = None,
               display_target: str = "") -> str:
    """Plain-language step label.  Typed *content* is never included;
    at most its length, and not even that for secret fields."""
    action = action.strip().lower()[:64] \
        if isinstance(action, str) else ""
    target = target[:500] if isinstance(target, str) else ""
    label = safe_target_label(target)
    if action == "type":
        _norm_target = unicodedata.normalize("NFKC", target)
        _norm_target = "".join(
            ch for ch in _norm_target
            if unicodedata.category(ch) != "Cf")
        _norm_target = re.sub(
            r"(?<=[a-z0-9])(?=[A-Z])", " ", _norm_target)
        if _SECRET_FIELD.search(_norm_target):
            return "Typing in a password field" \
                if "password" in _norm_target.lower() \
                else "Typing in a secure field"
        base = f"Typing in {label}" if label else "Typing"
        if isinstance(typed_chars, int) and not isinstance(
                typed_chars, bool) and 0 < typed_chars <= 100000:
            base += f" ({typed_chars} characters)"
        return base[:MAX_LABEL]
    if action == "scroll":
        direction = (target or "down").strip().lower()
        if direction in ("up", "down", "left", "right"):
            return f"Scrolling {direction}"
        return "Scrolling"
    if action == "key":
        # Only allowlisted key shapes are shown; arbitrary
        # target text here may be typed secret content.
        key = target.strip().lower()
        _part = (r"(?:ctrl|alt|shift|win|cmd|meta|enter|esc|"
                 r"escape|tab|space|backspace|delete|insert|home|"
                 r"end|pageup|pagedown|up|down|left|right|"
                 r"f[1-9]|f1[0-2]|[a-z0-9])")
        if re.fullmatch(_part + r"(?:[+\-]" + _part + r")*", key):
            return f"Pressing {key}"
        return "Pressing a key"
    if action == "open":
        opened = _open_target_label(target, display_target)
        return f"Opening {opened}" if opened else "Opening"
    if action == "media":
        return _MEDIA_LABELS.get(
            target.strip().lower(), "Media control")
    if action in ("volume", "brightness"):
        verb = target.strip().lower()
        if verb not in ("mute", "unmute", "up", "down"):
            verb = "set"
        return _LEVEL_LABELS[(action, verb)]
    if action == "paint_draw":
        return f"Drawing {label}".strip()[:MAX_LABEL] \
            if label else "Drawing"
    if action == "realtime":
        return "Realtime task"
    if action == "video_edit":
        return f"Editing {label}".strip()[:MAX_LABEL] \
            if label else "Editing"
    if action == "settings_toggle":
        name = target.strip().lower().replace("_", " ")
        if name in ("wifi", "bluetooth", "airplane mode",
                    "night light", "dark mode"):
            return f"Setting {name}"[:MAX_LABEL]
        return "Changing a setting"
    if action in ("create_folder", "rename_file", "copy_file",
                  "move_file", "delete_file",
                  "extract_archive", "find_duplicates",
                  "preview_bulk_rename", "confirm_bulk_rename",
                  "search_files", "list_recent_files",
                  "check_disk_space", "file_properties",
                  "compress_archive", "preview_empty_folders",
                  "confirm_empty_cleanup"):
        verb = {"create_folder": "Creating folder",
                "rename_file": "Renaming",
                "copy_file": "Copying",
                "move_file": "Moving",
                "delete_file": "Recycling",
                "extract_archive": "Extracting",
                "find_duplicates": "Finding duplicates in",
                "preview_bulk_rename": "Previewing renames in",
                "confirm_bulk_rename": "Renaming files in",
                "search_files": "Searching files in",
                "list_recent_files": "Listing recent files in",
                "check_disk_space": "Checking disk space for",
                "file_properties": "Checking properties of",
                "compress_archive": "Compressing",
                "preview_empty_folders":
                    "Checking empty folders in",
                "confirm_empty_cleanup":
                    "Recycling empty folders in",
                }[action]
        name = safe_text(
            re.split(r"[/\\]", target)[-1], limit=MAX_LABEL)
        return f"{verb} {name}".strip()[:MAX_LABEL]
    if action == "write_file":
        name = re.split(r"[/\\]", target)[-1]
        name = safe_text(name, limit=MAX_LABEL)
        return f"Writing {name}" if name else "Writing a file"
    if action == "close_reopen_file":
        name = re.split(r"[/\\]", target)[-1]
        name = safe_text(name, limit=MAX_LABEL)
        return f"Reopening {name}" if name else "Reopening file"
    verb = _VERBS.get(action)
    if verb:
        return f"{verb} {label}".strip()[:MAX_LABEL]
    return safe_text(f"{action} {label}".strip(), limit=MAX_LABEL) \
        or "Working"


def command_label(argv) -> str:
    """Terminal progress label: program name only, never arguments
    (arguments carry paths, tokens and message text)."""
    # Only a real argv list/tuple: a generator/dict/string is
    # not argv, and materialising it could consume unbounded
    # input just to read the program name.
    prog = argv[0][:500] if isinstance(argv, (list, tuple)) \
        and argv and isinstance(argv[0], str) else ""
    prog = prog.replace("\\", "/").rstrip("/").split("/")[-1]
    prog = re.sub(r"\.(exe|bat|cmd|ps1|sh)$", "", prog,
                  flags=re.IGNORECASE)
    prog = safe_text(prog, limit=32)
    return f"Running {prog}" if prog else "Running a command"


def evidence_label(evidence: object) -> str:
    """Verification evidence, bounded and redacted.  Evidence strings
    quote expected page text, which can be private, so quotes are
    shortened aggressively."""
    raw = evidence[:20000] if isinstance(evidence, str) else ""
    if not raw:
        return ""
    if _SECRET_FIELD.search(raw) or contains_secret(raw):
        return "evidence recorded (details hidden)"
    s = safe_text(raw, limit=MAX_DETAIL)
    # Drop quoted spans longer than a short UI label.
    s = re.sub(r"'[^']{41,}'", "'…'", s)
    s = re.sub(r'"[^"]{41,}"', '"…"', s)
    return s
