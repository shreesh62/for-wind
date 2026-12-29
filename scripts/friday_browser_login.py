"""Explicit fallback setup: logins for the dedicated JARVIS profile.

Not the default: JARVIS normally uses your real Chrome
primary/selected profile via auto-connect. This script is only
for the explicitly chosen dedicated fallback.

Why this exists (Chrome 127+/136+ reality):
  * Chrome ignores --remote-debugging-port on your default profile dir, so FRIDAY
    cannot attach to your daily-driver Chrome.
  * App-Bound Encryption means cookies copied from your live profile won't decrypt
    elsewhere (a clone lands logged-out).

The reliable answer: FRIDAY drives a PERSISTENT dedicated Chrome profile. You log
into your sites here ONCE; those logins persist on disk and every future FRIDAY
run reuses them automatically. Your normal Chrome is never touched or locked.

Usage (from repo root, your normal Chrome can stay open):
    python scripts/friday_browser_login.py

A Chrome window opens on FRIDAY's profile. Sign into the sites you want FRIDAY to
operate (Gmail, Instagram, etc.), then just leave it — you're done. Re-run this
anytime you need to refresh a login.
"""

from __future__ import annotations

import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import os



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
    from friday.actions.chrome_launcher import ensure_chrome_debug, _debug_profile_dir
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except Exception:  # noqa: BLE001
        pass
    try:
        port = _cdp_port()
    except ValueError as exc:
        print(f"[FAIL] {exc}")
        return 2
    profile_dir = _debug_profile_dir()

    print("=" * 64)
    print("  FRIDAY browser — one-time login setup")
    print("=" * 64)
    print(f"Dedicated profile dir : {profile_dir}")
    print(f"Debug port            : {port}")

    # Never invite sign-in into whatever happens to listen on
    # the port: ensure_chrome_debug verifies identity + profile
    # provenance first, and only a verified dedicated profile
    # below earns the sign-in invitation.
    print("\nExplicit fallback: opening the dedicated JARVIS Chrome profile (not your real profile) ...")
    result = ensure_chrome_debug(port=port, force_dedicated=True,
        explicit_dedicated_fallback=True)
    print(f"  chrome_path   : {result.chrome_path or '(not found)'}")
    print(f"  user_data_dir : {result.user_data_dir or '(default)'}")
    print(f"  launched      : {result.launched}")

    if result.ok is not True:
        print(f"\n[FAIL] {result.error}")
        return 1
    if result.used_dedicated_profile is not True:
        print("\n[FAIL] endpoint is Chrome but not verified as "
              "the dedicated JARVIS profile; do not sign in "
              "there on JARVIS's behalf.")
        return 1

    print("\n[OK] FRIDAY's Chrome is open with the debug port.")
    print("     1. Sign into the sites you want FRIDAY to operate (Gmail, Instagram, ...).")
    print("     2. Leave the window open (or just close it — the logins are saved).")
    print("     3. That's it. Every future FRIDAY run reuses these logins automatically.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
