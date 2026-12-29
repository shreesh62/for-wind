"""Explicit-fallback launcher: dedicated JARVIS Chrome profile on CDP.

This is NOT the default path. JARVIS normally uses your real
Chrome primary/selected profile via auto-connect
(chrome://inspect/#remote-debugging). Running this script is the
explicit choice of the dedicated fallback (separate sign-ins).

Usage (from repo root):
    python scripts/launch_chrome_debug.py

After this prints OK, FRIDAY can connect via BrowserController(require_real_chrome=True).

This uses FRIDAY's PERSISTENT dedicated profile (not your daily-driver Chrome):
Chrome 136+ blocks remote debugging on the default profile dir and Chrome 127+
App-Bound Encryption prevents cloning your existing logins. Sign into your sites
once in the dedicated profile via `python scripts/friday_browser_login.py`; those
logins then persist for every run. Your normal Chrome is never touched.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _cdp_port() -> int:
    """CHROME_REMOTE_DEBUG_PORT, strictly parsed (default 9222).

    Only plain ASCII digits in 1024-65535: int() alone would
    accept " 9222 ", "+9222" and "9_222", silently honouring a
    port the operator did not plainly write.
    """
    raw = os.environ.get("CHROME_REMOTE_DEBUG_PORT")
    if raw is None:
        return 9222
    if not raw or len(raw) > 5 or not all(
            c in "0123456789" for c in raw) \
            or not 1024 <= int(raw) <= 65535:
        raise ValueError(
            "CHROME_REMOTE_DEBUG_PORT must be a plain port "
            f"number 1024-65535, got {raw!r}")
    return int(raw)


def main() -> int:
    if ((os.environ.get("FRIDAY_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on") or (os.environ.get("JARVIS_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on")):
        print("[abort] FRIDAY_DRY_RUN=1: live script will not "
              "override the safety setting")
        return 2
    from friday.actions.chrome_launcher import ensure_chrome_debug
    try:
        port = _cdp_port()
    except ValueError as exc:
        print(f"[FAIL] {exc}")
        return 2
    # No cdp_reachable shortcut: anything listening on the port
    # is not thereby Chrome, let alone the dedicated profile.
    # ensure_chrome_debug verifies the endpoint's identity and
    # profile provenance (the dedicated dir's DevToolsActivePort)
    # and refuses an unverifiable endpoint instead of claiming it.
    print("Explicit fallback: ensuring the dedicated JARVIS "
          "Chrome profile (not your real profile) ...")
    result = ensure_chrome_debug(port=port, force_dedicated=True,
        explicit_dedicated_fallback=True)

    print(f"  chrome_path   : {result.chrome_path or '(not found)'}")
    print(f"  user_data_dir : {result.user_data_dir or '(default)'}")
    print(f"  profile       : {result.profile_label}")
    print(f"  already_running: {result.already_running}")
    print(f"  launched      : {result.launched}")

    if result.ok is True and result.used_dedicated_profile is True:
        print(f"[OK] Dedicated-profile Chrome verified on "
              f"{result.port or port} ({result.profile_label}).")
        print("     First time? Sign into your sites once:")
        print("       python scripts/friday_browser_login.py")
        return 0

    if result.ok is True:
        print("[FAIL] endpoint verified as Chrome but not as the "
              "dedicated JARVIS profile; refusing to claim it or "
              "invite sign-in there.")
        return 1
    print(f"[FAIL] {result.error}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
