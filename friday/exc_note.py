"""One typed, redacted, bounded exception diagnostic.

``str(exc)`` alone is a harmful diagnostic twice over: bare
exceptions (pywinauto ``NoPatternInterfaceError()``, bare
``TimeoutError`` / ``queue.Empty``) stringify to ``""``, erasing
which layer failed -- the overlay77/78 T02 root cause -- and a
non-empty message can carry secrets, tokens, URLs with query
strings and home-directory paths straight into user-facing
text, logs, the DB and memory.

``exc_note`` always names the type, keeps a normal message,
redacts secret-looking values (shared ``secrets_text`` policy),
strips URL query/fragment, masks the home-directory prefix and
bounds the length.  It never raises: a diagnostic must not
become the next failure.  Diagnostic use only -- user-facing
validation text keeps its own wording (guarded non-empty at
the call site), and classification code keeps matching on the
raw ``str(exc)``.
"""
from __future__ import annotations

import re

from friday.secrets_text import redact as _redact

_LIMIT = 300
_URL_QUERY = re.compile(
    r"([a-z][a-z0-9+.-]*://[^\s?#'\"]+)[?#][^\s'\"]*",
    re.IGNORECASE)
# Home prefixes, including names with spaces (terminated by
# the next path separator) and UNC \\server\Users\<name>.
_HOME = re.compile(
    r"(?:[A-Za-z]:\\Users\\|\\\\[^\\\s]+\\Users\\)"
    r"[^\\/'\"]+?(?=\\)"
    r"|(?:/home/|/Users/)[^/'\"]+?(?=/)"
    r"|(?:[A-Za-z]:\\Users\\|/home/|/Users/)"
    r"[^\\/'\"\s]+")
_USERINFO = re.compile(r"([a-z][a-z0-9+.-]*://)[^\s/@]+@",
                       re.IGNORECASE)
_WS = re.compile(r"\s+")


def exc_note(exc: BaseException, limit: int = _LIMIT) -> str:
    """``"TypeName: message"``, or ``"TypeName (empty message)"``.

    Message is whitespace-collapsed, secret-redacted, URL
    query/fragment stripped, home prefix masked and truncated
    to ``limit`` chars (type name always survives truncation).
    """
    # A corrupt limit must not make the diagnostic raise.
    if isinstance(limit, bool) or not isinstance(limit, int) \
            or limit < 16:
        limit = _LIMIT
    limit = min(limit, 4000)
    # Dynamic type names are arbitrary strings: bound and
    # redact them like any other diagnostic text.
    try:
        name = _WS.sub(
            " ", _redact(str(type(exc).__name__))[:80]).strip() \
            or "Exception"
    except Exception:
        name = "Exception"
    try:
        # Bound before redaction scans: a multi-MB exception
        # message must not stall the diagnostic path. The
        # kept head is several times the output limit.
        msg = str(exc)[:min(8000, max(limit * 4, 2000))].strip()
    except Exception:
        msg = ""
    if not msg:
        return f"{name} (empty message)"
    try:
        msg = _WS.sub(" ", msg)
        msg = _USERINFO.sub(r"\1[redacted]@", msg)
        msg = _URL_QUERY.sub(r"\1?[redacted]", msg)
        msg = _HOME.sub("~", msg)
        msg = _redact(msg)
    except Exception:
        # Redaction itself failed: type only, never raw text.
        return f"{name} (message withheld: redaction failed)"
    note = f"{name}: {msg}"
    if len(note) > limit:
        note = note[:max(limit - 1, len(name))].rstrip() + "…"
    return note
