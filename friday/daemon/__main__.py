"""Daemon CLI: python -m friday.daemon run|status|pause|...

Control actions write control.json into the profile daemon dir;
the running daemon polls it. Status reads heartbeat.json. This
is the same path voice/chat use, so every surface agrees.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


def _state_dir(profile_dir: str = "") -> Path:
    if profile_dir:
        return Path(profile_dir) / "daemon"
    root = os.getenv("JARVIS_PROFILES_ROOT")
    if root:
        # Active profile folder holds daemon/; find first heartbeat.
        for candidate in sorted(Path(root).glob("*/daemon")):
            return candidate
        return Path(root) / "daemon"
    return Path.home() / ".jarvis" / "daemon"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="jarvis-daemon")
    parser.add_argument(
        "action", choices=("run", "status", "pause", "resume",
                           "kill", "reset-kill", "stop",
                           "install-autostart",
                           "uninstall-autostart"))
    parser.add_argument("--profile-dir", default="")
    parser.add_argument("--root", default=".")
    args = parser.parse_args(argv)
    state_dir = _state_dir(args.profile_dir)

    if args.action == "run":
        os.environ.setdefault("JARVIS_DRY_RUN", "0")
        from friday.api.routes.panel import PanelState
        panel = PanelState(production=True)
        daemon = panel.daemon
        if args.profile_dir:
            from friday.daemon.core import JarvisDaemon
            daemon = JarvisDaemon(
                panel, state_dir=Path(args.profile_dir) / "daemon")
        try:
            return daemon.run_forever()
        except Exception as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
    if args.action == "status":
        from friday.daemon.core import JarvisDaemon
        heartbeat = JarvisDaemon.read_heartbeat(state_dir)
        print(json.dumps(heartbeat or {
            "state": "stopped",
            "detail": f"no heartbeat in {state_dir}"}, indent=2))
        return 0 if heartbeat else 1
    if args.action in ("install-autostart", "uninstall-autostart"):
        from friday.daemon.autostart import (
            AutostartManager, default_spec)
        manager = AutostartManager()
        if args.action == "install-autostart":
            spec = default_spec(
                Path(args.root).resolve(),
                profile_dir=Path(args.profile_dir)
                if args.profile_dir else None)
            result = manager.install(
                spec, state_dir / "jarvis-daemon-task.xml")
        else:
            result = manager.uninstall()
        print(json.dumps(result, indent=2))
        return 0 if (result.get("installed")
                     or result.get("uninstalled")) else 1
    # pause/resume/kill/reset-kill/stop via control file
    from friday.daemon.core import _atomic_write_json
    import time
    action = args.action.replace("-", "_")
    _atomic_write_json(state_dir / "control.json", {
        "action": action, "source": "cli", "ts": time.time()})
    print(json.dumps({"requested": action,
                      "control_file": str(state_dir /
                                          "control.json")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
