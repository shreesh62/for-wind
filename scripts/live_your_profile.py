"""Live validation on a selected real Chrome profile.

Uses the profile selected in JARVIS settings/environment; no owner
name, account, or filesystem path is hard-coded. Validates observe,
viewport, and tabs through CDP.
Run: python scripts/live_your_profile.py [--profile-directory NAME]
Requires: Chrome completely closed first.
"""
import os
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

# Live run: FRIDAY_DRY_RUN=1 aborts in main(); never
# silently override the operator safety setting.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dotenv import load_dotenv
from pathlib import Path as _Path
load_dotenv(_Path(__file__).resolve().parents[1] / '.env')


def main():
    if ((os.environ.get("FRIDAY_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on") or (os.environ.get("JARVIS_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on")):
        print("[abort] FRIDAY_DRY_RUN=1: live script will not "
              "override the safety setting")
        return 2
    from friday.actions.chrome_launcher import ensure_chrome_debug, cdp_reachable
    from friday.actions.browser_controller import BrowserController

    print("=" * 60)
    print("LIVE TEST - SELECTED REAL CHROME PROFILE")
    print("=" * 60)

    import argparse
    from friday.actions.chrome_profiles import (
        default_user_data_dir, discover_profiles)
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile-directory", default="")
    args = parser.parse_args()
    udd = default_user_data_dir() or ""
    profiles = discover_profiles(udd) if udd else []
    profile_directory = args.profile_directory or (
        profiles[0].directory if profiles else "")
    if not udd or not profile_directory:
        print("No real Chrome profile discovered. Discovered: "
              + ", ".join(p.directory for p in profiles))
        return 2
    if profile_directory not in {p.directory for p in profiles}:
        print("Unknown Chrome profile directory: "
              + profile_directory)
        return 2

    result = ensure_chrome_debug(
        port=9222,
        user_data_dir=udd,
        profile_directory=profile_directory,
        force_dedicated=False,
        allow_dedicated_profile=False,
    )
    print(f"launch ok={result.ok} launched={result.launched} "
          f"dedicated={result.used_dedicated_profile}")
    print(f"user_data_dir={result.user_data_dir}")
    if result.ok is not True:
        print(f"ERROR: {result.error}")
        return 1

    ctrl = BrowserController(remote_debug_port=9222, require_real_chrome=True)
    if ctrl.start() is not True:
        print(f"controller FAIL: {ctrl.last_error}")
        return 1
    print(f"connected mode={ctrl.connection_mode}")
    print(f"current url: {ctrl.current_url()}")

    # Observe
    snap = ctrl.observe_interactive()
    n_els = len(snap.get("elements", []))
    print(f"observe ok={snap.get('ok')} elements={n_els}")

    # Viewport
    vs = ctrl.viewport_size()
    print(f"viewport: {vs}")

    # Tabs
    tabs = ctrl.list_tabs()
    print(f"tabs: {len(tabs)}")
    for t in tabs[:5]:
        print(f"  {t.get('url', '')[:70]} active={t.get('active')}")

    # Navigate to a non-Google site to prove CDP control works
    print("\nNavigating to Wikipedia...")
    r = ctrl.navigate("https://en.wikipedia.org/wiki/Main_Page")
    print(f"navigate ok={r.get('ok')} url={r.get('url', '')[:60]}")

    # Observe again
    snap2 = ctrl.observe_interactive()
    n2 = len(snap2.get("elements", []))
    print(f"observe after nav: ok={snap2.get('ok')} elements={n2}")

    # Scroll
    sr = ctrl.scroll("down")
    print(f"scroll down: ok={sr.get('ok')} scrolled={sr.get('scrolled')}")

    print("\n" + "=" * 60)
    ok = (snap.get("ok") is True and snap2.get("ok") is True
          and r.get("ok") is True and sr.get("ok") is True
          and isinstance(vs.get("width"), (int, float))
          and not isinstance(vs.get("width"), bool)
          and vs.get("width", 0) > 0 and len(tabs) >= 1)
    if ok:
        print("YOUR PROFILE WORKS WITH CDP - ALL FEATURES OPERATIONAL [OK]")
    else:
        print("SOME FEATURES FAILED - see output above")
    print("=" * 60)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
