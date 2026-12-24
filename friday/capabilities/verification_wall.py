"""Verification-wall handling — human-in-the-loop pause.

When the WebAgent hits a captcha / verification / login wall, JARVIS does not
try to solve or bypass it. It pauses, tells the user to clear the wall in
their own Chrome window, and polls for the wall clearing by human action.
If it does not clear within the timeout, the caller honest-stops with
evidence, exactly as before.

Detection requires challenge-shaped evidence, not a bare substring: an
article ABOUT captchas (or a ``/captcha-history`` URL) is content, not a
wall, and must not pause the agent for a human. A wall is a challenge
phrase in the page text ("complete the captcha", "verify you are
human", ...) or a URL whose path segment / query key is exactly a
challenge marker (``/captcha``, ``?recaptcha=...``).

No solver extensions, no solving APIs, no token injection, no webdriver
patching. The user's real logged-in Chrome profile is the legitimate path;
challenges are for the human.
"""

from __future__ import annotations

import re
import time
from typing import Any
from urllib.parse import parse_qsl, urlsplit

# Exact URL path segments / query keys that name a challenge endpoint.
_WALL_URL_MARKERS = frozenset(
    {"captcha", "recaptcha", "hcaptcha", "challenge", "verify",
     "verification", "security-check", "bot-check"})

# Challenge-shaped phrases. Deliberately NOT bare "captcha": discussing
# a captcha is not being challenged by one.
_WALL_TEXT_RE = re.compile(
    r"(verify[\s-]+(that[\s-]+)?you('re|[\s-]+are)[\s-]+(a[\s-]+)?human"
    r"|prove you('re| are) (a )?human"
    r"|are you a robot"
    r"|i'?m not a robot"
    r"|i am not a robot"
    r"|(complete|solve|finish|pass|enter|type) the "
    r"(captcha|recaptcha|hcaptcha|security check|verification( code)?)"
    r"|captcha verification"
    r"|verification (is )?required"
    r"|security check (is )?required"
    r"|unusual traffic"
    r"|automated queries"
    r"|please verify (your identity|you are human))",
    re.IGNORECASE,
)


def _url_is_wall(url: str) -> bool:
    if not isinstance(url, str):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    from urllib.parse import unquote
    def _decode(seg):
        for _ in range(3):
            nxt = unquote(seg)
            if nxt == seg:
                break
            seg = nxt
        return seg.lower().split(".")[0].split(";")[0]
    segments = [_decode(seg)
                for seg in parts.path.split("/") if seg]
    if any(seg in _WALL_URL_MARKERS for seg in segments):
        return True
    try:
        keys = [key.lower() for key, _ in parse_qsl(parts.query)]
    except ValueError:
        keys = []
    return any(key in _WALL_URL_MARKERS for key in keys)


def _wall_state(browser_controller: Any):
    """Tri-state wall check: True (wall), False (known clean), None.

    None means UNKNOWN: the URL or page text could not be read
    (exception, missing reader, or an empty shape with ``last_error``
    / ``_read_unknown`` set).  Unknown is never "no wall": an
    unreadable page may be exactly the challenge page.
    """
    from friday.browser_unknown import read_text_unknown, typed, url_unknown

    url, url_err = "", None
    current_url = getattr(browser_controller, "current_url", None)
    if not callable(current_url):
        url_err = "url unknown: controller has no current_url()"
    else:
        try:
            raw_url = current_url()
            url = raw_url if isinstance(raw_url, str) else ""
            url_err = url_unknown(browser_controller, raw_url)
        except Exception as exc:  # noqa: BLE001 - unknown, not clean
            url, url_err = "", f"url unknown: {typed(exc)}"
    if url and _url_is_wall(url):
        return True

    page_text, text_err = "", None
    read_text = getattr(browser_controller, "read_text", None)
    if not callable(read_text):
        text_err = "text unknown: controller has no read_text()"
    else:
        try:
            raw_text = read_text(5000)
            page_text = raw_text[:5000] if isinstance(raw_text, str) else ""
            text_err = read_text_unknown(browser_controller, raw_text)
        except Exception as exc:  # noqa: BLE001 - unknown, not clean
            page_text, text_err = "", f"text unknown: {typed(exc)}"
    # Collapse whitespace runs: "verify  you\nare human" is the
    # same challenge phrase with different spacing. Fold curly
    # apostrophes and zero-width/format chars too.
    _norm = "".join(
        ch for ch in page_text.replace("\u2019", "'")
        if ch not in "\u200b\u200c\u200d\ufeff\u00ad")
    if _WALL_TEXT_RE.search(" ".join(_norm.split())):
        return True
    if url_err or text_err:
        return None
    if not page_text.strip():
        # An empty read is unknown, not a known-clean page: the
        # challenge may be exactly what failed to render.
        return None
    if len(page_text) >= 5000:
        # The read was capped: a challenge phrase past the cap
        # is unseen, so this is unknown, never known-clean.
        return None
    return False


def _wall_present(browser_controller: Any) -> bool:
    """Fail-closed boolean view: unknown counts as present.

    Kept for existing callers; new code should use ``_wall_state``
    so unknown is not conflated with a confirmed wall either.
    """
    return _wall_state(browser_controller) is not False


def wait_for_human_verification(browser_controller: Any, timeout: float = 30.0) -> bool:
    """Wait for the human to clear a verification wall.

    Returns True only if the wall is known to have cleared (by
    human action) within ``timeout`` seconds.  An initially clean
    page must be a known-clean read: unknown URL/text never counts
    as cleared.  Never raises, never solves anything.
    """
    try:
        # Only an explicit True is availability; "false"/1/None
        # are corrupt, never a licence to poll a dead controller.
        available = browser_controller is not None and \
            getattr(browser_controller, "available", False) is True
    except Exception:
        return False
    if not available:
        return False
    if _wall_state(browser_controller) is False:
        return True
    print(
        "[JARVIS] Verification wall encountered. Please solve it in your "
        "Chrome window; JARVIS will continue automatically once it clears."
    )
    # Bounded poll (poll14): a non-finite timeout is clamped
    # instead of waiting for the human forever, and the wall is
    # re-read at once rather than after a first blind second.
    # Only a KNOWN-clean read clears the wall; an unreadable
    # page keeps waiting and ultimately honest-stops.
    from friday.polling import poll_until
    try:
        outcome = poll_until(
            lambda: (_wall_state(browser_controller) is False,
                     None),
            timeout_s=timeout, interval_s=1.0,
            clock=time.monotonic, sleep=lambda s: time.sleep(s))
    except (TypeError, ValueError):
        # Corrupt timeout/clock: unknown, never cleared, and
        # this function's contract is never-raise.
        return False
    return outcome.met is True
