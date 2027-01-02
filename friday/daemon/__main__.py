"""Daemon CLI: python -m friday.daemon run|status|pause|...

Control actions queue a command file under control.d/ in the
profile daemon dir (unique per command, so concurrent CLI
invocations cannot overwrite each other);
the running daemon polls it. Status reads heartbeat.json. This
is the same path voice/chat use, so every surface agrees.

Honesty rules: a stale/corrupt heartbeat is never reported as
a running daemon, a control command written with no fresh
daemon heartbeat warns that it may never be applied, and
failures are JSON + a non-zero exit, not a traceback or a
success-shaped lie.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Optional, Tuple

# Heartbeat interval is 15s and the instance lock goes stale
# at 120s; a heartbeat older than that cannot prove a live
# daemon, however confidently it says "running".
_STALE_AFTER_S = 120.0


def _resolve_state_dir(
        profile_dir: str = "") -> Tuple[Path, str]:
    """(state_dir, error). Error is set only when the profile
    is genuinely ambiguous: several profile daemon dirs and no
    heartbeat to tell which one a daemon owns. Writing a
    kill/stop command into a guessed profile is worse than
    refusing."""
    if profile_dir:
        return Path(profile_dir) / "daemon", ""
    root = os.getenv("JARVIS_PROFILES_ROOT")
    if root:
        root_path = Path(root)
        try:
            candidates = sorted(
                p for p in root_path.glob("*/daemon")
                if p.is_dir())
        except OSError:
            candidates = []
        with_heartbeat = []
        for candidate in candidates[:200]:
            try:
                # A linked heartbeat is a foreign record
                # (prod32-a): its target's fresh mtime
                # must not make this profile look like the
                # live daemon's and attract control
                # commands meant for another profile.
                import stat as _stat
                hb = candidate / "heartbeat.json"
                lst = hb.lstat()
                if not _stat.S_ISREG(lst.st_mode) or \
                        lst.st_nlink > 1:
                    continue
                from friday.atomic_io import is_link_like
                if is_link_like(hb, lst):
                    continue
                mtime = lst.st_mtime
            except OSError:
                continue
            with_heartbeat.append((mtime, candidate))
        if with_heartbeat:
            # The freshest heartbeat is the live daemon's
            # profile, not the alphabetically first folder. A
            # future-dated heartbeat (clock jump / planted file)
            # must not outrank a genuinely fresh one.
            now = time.time()
            plausible = [(m, c) for m, c in with_heartbeat
                         if m <= now + 300.0]
            return max(plausible or with_heartbeat)[1], ""
        if len(candidates) == 1:
            return candidates[0], ""
        if len(candidates) > 1:
            return root_path / "daemon", (
                "multiple profiles with daemon dirs and no "
                "heartbeat to identify the running one; pass "
                "--profile-dir")
        return root_path / "daemon", ""
    return Path.home() / ".jarvis" / "daemon", ""


def _state_dir(profile_dir: str = "") -> Path:
    return _resolve_state_dir(profile_dir)[0]


def _print_json(payload) -> None:
    print(json.dumps(payload, indent=2, default=str,
                     allow_nan=False))


def _error_json(exc: BaseException) -> dict:
    try:
        from friday.daemon.logs import redact
        from friday.exc_note import exc_note
        detail = redact(exc_note(exc))[:500]
    except Exception:  # noqa: BLE001
        detail = type(exc).__name__
    return {"error": detail}


def _heartbeat_assessment(state_dir: Path) -> Tuple[dict, int, str]:
    """(payload, exit_code, freshness).

    freshness: fresh | stale | absent | corrupt | unknown
    (heartbeat present but no usable timestamp: legacy record,
    reported as unknown freshness, never as proven fresh).
    """
    from friday.daemon.core import JarvisDaemon, _safe_value
    path = state_dir / "heartbeat.json"
    # lexists: a broken-link heartbeat is present-but-
    # corrupt, never clean absence (prod32-a).
    if not os.path.lexists(path):
        return ({"state": "stopped",
                 "detail": f"no heartbeat in {state_dir}",
                 "stale": None}, 1, "absent")
    heartbeat = JarvisDaemon.read_heartbeat(state_dir)
    if heartbeat is None:
        return ({"state": "unknown",
                 "detail": f"heartbeat in {state_dir} is "
                           "corrupt or unreadable",
                 "stale": None}, 1, "corrupt")
    payload = _safe_value(heartbeat)
    if not isinstance(payload, dict):
        payload = {"state": "unknown"}
    ts = heartbeat.get("heartbeat_at")
    age: Optional[float] = None
    if isinstance(ts, (int, float)) and not isinstance(ts, bool):
        try:
            age = time.time() - float(ts)
        except (OverflowError, ValueError):
            age = None  # huge-int timestamp: corrupt, not fresh
        if age is not None and (age != age or age in (
                float("inf"), float("-inf"))):
            age = None
    payload["heartbeat_age_s"] = (
        round(age, 1) if age is not None else None)
    if age is None:
        payload["stale"] = None
        payload["warning"] = (
            "heartbeat has no usable timestamp; freshness "
            "unknown")
        # Unknown freshness proves no live daemon: never exit 0,
        # whatever state the record claims.
        return payload, 1, "unknown"
    if age > _STALE_AFTER_S or age < -300.0:
        payload["reported_state"] = payload.get("state")
        payload["state"] = "stale"
        payload["stale"] = True
        payload["detail"] = (
            "heartbeat is stale; the daemon that wrote it "
            "cannot be shown to be alive")
        return payload, 1, "stale"
    payload["stale"] = False
    from friday.daemon.core import _explicit_failure
    if _explicit_failure(heartbeat):
        payload.setdefault(
            "warning", "heartbeat carries an explicit failure")
        return payload, 1, "fresh"
    if payload.get("state") in ("running", "paused", "killed"):
        return payload, 0, "fresh"
    # stopped/stop_failed/unknown/anything else: not a proven
    # live daemon, never exit 0.
    return payload, 1, "fresh"


class _NoEchoParser(argparse.ArgumentParser):
    """Argparse errors must never echo argument values
    (prod4-a): a secret pasted on the command line landed
    verbatim in terminal/service logs via "unrecognized
    arguments: --bogus <secret>" / "invalid choice:
    '<secret>'", the class prod3-a closed for the server
    launcher. Usage + a value-free message only."""

    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: error: invalid "
                     "arguments (see usage above)\n")


def main(argv=None) -> int:
    parser = _NoEchoParser(prog="jarvis-daemon")
    # No action = run: the Tauri shell spawns the frozen
    # jarvis-daemon sidecar with no arguments, and autostart
    # passes "run" explicitly. Both must start the daemon.
    parser.add_argument(
        "action", nargs="?", default="run",
        choices=("run", "status", "pause", "resume",
                           "kill", "reset-kill", "stop",
                           "install-autostart",
                           "uninstall-autostart"))
    parser.add_argument("--profile-dir", default="")
    parser.add_argument("--root", default=".")
    args = parser.parse_args(argv)
    state_dir, resolve_error = _resolve_state_dir(
        args.profile_dir)

    try:
        if args.action == "run":
            # One production entrypoint: panel + daemon loops,
            # the same server every launcher starts. (Loops-only
            # run left autostart/shell with no panel to show.)
            os.environ.setdefault("JARVIS_DRY_RUN", "0")
            if args.profile_dir and not (
                    Path(args.profile_dir)
                    / "profile.toml").is_file():
                # Refuse rather than boot a different (active)
                # profile or a fresh identity in the wrong
                # folder: --profile-dir names an existing
                # profile, e.g. from autostart.
                _print_json({
                    "error": "--profile-dir "
                    f"{args.profile_dir} has no profile.toml; "
                    "refusing to boot a different profile",
                    "state": "unknown"})
                return 2
            if args.profile_dir:
                # An explicit argument beats a stale inherited
                # env value.
                os.environ["JARVIS_PROFILE_DIR"] = \
                    args.profile_dir
            from friday.api.server import main as serve
            result = serve([])
            if result is None:
                return 0
            if isinstance(result, bool) or \
                    not isinstance(result, int):
                _print_json({"error": "server returned a "
                                      "non-integer exit code"})
                return 1
            return result
        if resolve_error and \
                args.action != "uninstall-autostart":
            # Uninstall needs no state dir; everything else
            # must not guess a profile.
            _print_json({"error": resolve_error,
                         "state": "unknown"})
            return 2
        if args.action == "status":
            payload, code, _freshness = _heartbeat_assessment(
                state_dir)
            _print_json(payload)
            return code
        if args.action in ("install-autostart",
                           "uninstall-autostart"):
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
                key = "installed"
            else:
                result = manager.uninstall()
                key = "uninstalled"
            if not isinstance(result, dict):
                _print_json({"error": "autostart manager "
                                      "returned no result"})
                return 1
            from friday.daemon.core import _explicit_failure, \
                _safe_value
            # Redacted/bounded: manager results can carry
            # paths/args with secret-shaped values.
            _print_json(_safe_value(result))
            # installed:True beside an explicit failure is
            # not an installed autostart.
            return 0 if result.get(key) is True and not \
                _explicit_failure(result) else 1
        # pause/resume/kill/reset-kill/stop via queued control
        # file: unique per command, so a concurrent CLI
        # invocation cannot overwrite this one before the
        # daemon's next poll (both used to report success
        # while one command silently never ran).
        from friday.daemon.core import write_control_request
        action = args.action.replace("-", "_")
        _payload, _code, freshness = _heartbeat_assessment(
            state_dir)
        if freshness == "fresh" and _code != 0:
            freshness = "stale"
        queued = write_control_request(
            state_dir, action, source="cli")
        out = {"requested": action,
               "control_file": str(queued),
               "daemon_heartbeat": freshness}
        if freshness in ("absent", "stale", "corrupt",
                         "unknown"):
            # Written, but no live daemon is shown to be
            # polling: a later start discards pre-start
            # commands, so this must not read as applied.
            out["warning"] = (
                f"no fresh daemon heartbeat ({freshness}); "
                "the command may never be applied")
            _print_json(out)
            return 1
        _print_json(out)
        return 0
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # noqa: BLE001
        _print_json(_error_json(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
