"""Verification-wall handling — human-in-the-loop pause.

When the WebAgent hits a captcha / verification / login wall, JARVIS does not
try to solve or bypass it. It pauses, tells the user to clear the wall in
their own Chrome window, and polls for the wall clearing by human action.
If it does not clear within the timeout, the caller honest-stops with
evidence, exactly as before.

No solver extensions, no solving APIs, no token injection, no webdriver
patching. The user's real logged-in Chrome profile is the legitimate path;
challenges are for the human.
"""

from __future__ import annotations

import time
from typing import Any

_WALL_MARKERS = ("captcha", "recaptcha", "hcaptcha", "verify you are human")


def _wall_present(browser_controller: Any) -> bool:
    try:
        url = (browser_controller.current_url() or "").lower()
    except Exception:
        url = ""
    if any(marker in url for marker in _WALL_MARKERS):
        return True
    try:
        page_text = ""
        if hasattr(browser_controller, "read_text"):
            page_text = browser_controller.read_text(500) or ""
    except Exception:
        page_text = ""
    lowered = page_text.lower()
    return any(marker in lowered for marker in _WALL_MARKERS)


def attempt_captcha_solve(browser_controller: Any, timeout: float = 30.0) -> bool:
    """Wait for the human to clear a verification wall.

    Same signature as the old solver so callers are unchanged. Returns True
    only if the wall clears (by human action) within ``timeout`` seconds.
    Never raises.
    """
    if not browser_controller or not getattr(browser_controller, "available", False):
        return False
    if not _wall_present(browser_controller):
        return True
    print(
        "[JARVIS] Verification wall encountered. Please solve it in your "
        "Chrome window; JARVIS will continue automatically once it clears."
    )
    deadline = time.monotonic() + max(timeout, 0.0)
    while time.monotonic() < deadline:
        time.sleep(1.0)
        if not _wall_present(browser_controller):
            return True
    return False
