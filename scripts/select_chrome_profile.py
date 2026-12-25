"""Interactive Chrome profile selection — works for ANY user, any device.

Lists the Chrome profiles found on this machine and lets the user choose
which one FRIDAY should operate. The choice is persisted to the device
config (~/.friday/config.json). No profile is hardcoded.

Usage:
    python scripts/select_chrome_profile.py            # interactive
    python scripts/select_chrome_profile.py --list     # just list
    python scripts/select_chrome_profile.py "Work"  # set directly
    python scripts/select_chrome_profile.py primary  # primary profile

Real Google Chrome profiles only (emails masked in the list);
never Chromium. The panel/conversation selector persists to
profile.toml and is the primary mechanism; this CLI writes the
legacy device config.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _persist(directory) -> bool:
    """Persist + read back: the setter returns None and raises
    on failure, so success is a verified read-back, not a
    truthiness check on its return value."""
    from friday.config.browser_config import (
        get_configured_profile, set_configured_profile)
    try:
        set_configured_profile(directory)
    except Exception:
        return False
    try:
        return get_configured_profile() == directory
    except Exception:
        return False


def main(argv) -> int:
    # Writing the profile selection is a live change; --list is
    # read-only and stays available under dry-run.
    if ((os.environ.get("FRIDAY_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on")
            or (os.environ.get("JARVIS_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on")) \
            and "--list" not in argv:
        print("[abort] FRIDAY_DRY_RUN=1: live script will not "
              "override the safety setting")
        return 2
    from friday.actions.chrome_profiles import discover_profiles, resolve_profile
    from friday.config.browser_config import get_configured_profile
    profiles = discover_profiles()
    if not profiles:
        print("No Chrome profiles found on this device.")
        print("Set JARVIS_CHROME_USER_DATA_DIR if Chrome is installed elsewhere.")
        return 1

    current = get_configured_profile()
    print("Chrome profiles found on this device:")
    for i, p in enumerate(profiles, 1):
        marker = "  <- current" if current and current.lower() in (
            p.display_name.lower(), p.directory.lower()) else ""
        print(f"  {i}. {p.label}{marker}")

    unknown = [a for a in argv
               if a.startswith("--") and a != "--list"]
    if unknown:
        print(f"Unknown option(s): {' '.join(unknown)}")
        return 2
    # Direct set: argument provided
    args = [a for a in argv if not a.startswith("--")]
    if "--list" in argv:
        if args:
            print("--list takes no profile argument")
            return 2
        return 0
    if len(args) > 1:
        print("Expected at most one profile argument")
        return 2
    if args:
        sel = args[0]
        p = resolve_profile(sel)
        if not p:
            print(f"No profile matches '{sel}'.")
            return 1
        if not _persist(p.directory):
            print("Failed to persist profile selection.")
            return 1
        print(f"[OK] JARVIS will use real Chrome profile: {p.label}")
        return 0

    # Interactive
    try:
        choice = input("\nSelect a profile number (or blank to cancel): ").strip()
    except EOFError:
        print("No input; cancelled.")
        return 1
    if not choice:
        print("Cancelled.")
        return 0
    # 0 must not wrap to the last profile via negative indexing.
    if not choice.isdigit() or not 1 <= int(choice) <= len(profiles):
        print("Invalid selection.")
        return 1
    p = profiles[int(choice) - 1]

    if not _persist(p.directory):
        print("Failed to persist profile selection.")
        return 1
    print(f"[OK] JARVIS will use real Chrome profile: {p.label}")
    print("Tip: this is stored in ~/.friday/config.json and can be changed anytime.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
