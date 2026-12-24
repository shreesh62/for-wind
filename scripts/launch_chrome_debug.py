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

from friday.actions.chrome_launcher import ensure_chrome_debug, cdp_reachable


def main() -> int:
    if ((os.environ.get("FRIDAY_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on") or (os.environ.get("JARVIS_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on")):
        print("[abort] FRIDAY_DRY_RUN=1: live script will not "
              "override the safety setting")
        return 2
    port = 9222
    print(f"Checking CDP on port {port} ...")
    if cdp_reachable(port) is True:
        print(f"[OK] CDP already reachable on {port}. FRIDAY can use real Chrome.")
        return 0

    print("Explicit fallback: launching the dedicated JARVIS "
          "Chrome profile (not your real profile) ...")
    result = ensure_chrome_debug(port=port, force_dedicated=True,
        explicit_dedicated_fallback=True)

    print(f"  chrome_path   : {result.chrome_path or '(not found)'}")
    print(f"  user_data_dir : {result.user_data_dir or '(default)'}")
    print(f"  profile       : {result.profile_label}")
    print(f"  already_running: {result.already_running}")
    print(f"  launched      : {result.launched}")

    if result.ok is True:
        print(f"[OK] CDP reachable on {port}. FRIDAY can now operate its Chrome.")
        print("     First time? Sign into your sites once:")
        print("       python scripts/friday_browser_login.py")
        return 0

    print(f"[FAIL] {result.error}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
