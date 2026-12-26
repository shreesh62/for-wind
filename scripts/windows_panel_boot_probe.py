"""Panel boot probe for the Windows runner.

Constructs PanelState against a throwaway profile in a
temp directory, asserts voice is off, and prints a small
JSON summary.  No server socket, no sends, no secrets,
no real profile touched.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parent.parent))


def main() -> int:
    os.environ.setdefault("FRIDAY_DRY_RUN", "1")
    os.environ.setdefault("JARVIS_DRY_RUN", "1")
    os.environ.setdefault(
        "JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile,
        ProfileStore)
    with tempfile.TemporaryDirectory(
            ignore_cleanup_errors=True) as tmp:
        profile = Profile(user_name="Runner Probe")
        store = ProfileStore(Path(tmp))
        store.create(profile)
        panel = PanelState(
            profile=profile, store=store,
            broker=CredentialBroker(
                profile, InMemoryBackend()))
        view = panel.settings_view()
        voice = view.get("voice", {}) \
            if isinstance(view, dict) else {}
        summary = {
            "booted": True,
            "orb_state": str(getattr(
                panel, "orb_state", "unknown")),
            "voice_enabled": bool(
                voice.get("enabled", False))
            if isinstance(voice, dict) else None,
            "approvals": len(getattr(
                panel, "approvals", {})),
            "tasks": len(getattr(panel, "tasks", {})),
            "settings_keys": sorted(view.keys())
            if isinstance(view, dict) else [],
        }
        print(json.dumps(summary, indent=2, default=str))
        try:
            panel.close()
        except Exception:
            pass
        if summary["voice_enabled"]:
            print("FAIL: voice enabled on runner probe")
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
