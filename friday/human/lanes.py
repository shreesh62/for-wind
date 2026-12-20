"""Background lanes (slice 8): Task View desktop parking, dedicated
Chrome profile, focus/cursor/desktop guard.

Honest feasibility (documented APIs only in core):
- IVirtualDesktopManager has exactly three documented methods:
  IsWindowOnCurrentVirtualDesktop, GetWindowDesktopId,
  MoveWindowToDesktop (own windows only). There is no documented
  create/enumerate/name/switch/pin/move-other-app API; those live
  in undocumented COM whose GUIDs churn per Windows build. Core
  therefore uses a bootstrap ritual: the user creates the JARVIS
  Task View desktop once on their own laptop, JARVIS records its
  GUID from its own window, and moves only its own windows there.
- Dedicated Chrome profile (non-default --user-data-dir) so CDP
  background tabs work without touching the user's real profile
  tabs; separate sign-ins are the cost and the benefit.
- SendInput/SetForegroundWindow/UIA SetFocus/Page.bringToFront/
  clipboard writes are NEVER background. Anything needing them is
  background_unavailable and routes to the announced foreground
  lane. Zero focus/cursor theft is enforced by pre/post snapshots.
"""
from __future__ import annotations

import hashlib
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

from friday.human.background import BACKGROUND_SAFE, FOREGROUND_ONLY

FORBIDDEN_BACKGROUND = FOREGROUND_ONLY + (
    "set_foreground_window", "bring_to_top", "uia_set_focus",
    "page_bring_to_front", "clipboard_write", "desktop_switch",
    "switch_desktop", "pin_window")
STRUCTURED_REFUSALS = ("background_unavailable", "elevated",
                       "minimised", "cloaked_stale", "no_pattern",
                       "stale_tree", "discarded_tab", "locked",
                       "needs_sign_in", "needs_ritual")


@dataclass
class DesktopState:
    jarvis_desktop_guid: str = ""
    ritual_done: bool = False
    workspace_open: bool = False

    @property
    def ready(self) -> bool:
        return bool(self.jarvis_desktop_guid and self.ritual_done)

    def status(self) -> dict:
        if not self.ritual_done:
            state = "ritual_needed"
            detail = ("Create a Task View desktop named JARVIS "
                      "(Win+Tab -> New desktop), switch to it, tap "
                      "'This is the JARVIS desktop', switch back. "
                      "Windows has no documented API to create it "
                      "for you, so this one step is yours.")
        elif not self.workspace_open:
            state = "workspace_closed"
            detail = ("JARVIS desktop known, but workspace windows "
                      "are not open there (normal after reboot: "
                      "desktops persist, windows do not).")
        else:
            state = "ready"
            detail = "JARVIS windows parked on their own desktop."
        return {"state": state, "detail": detail,
                "guid_recorded": bool(self.jarvis_desktop_guid)}


class VirtualDesktopManager:
    """Documented IVirtualDesktopManager surface only.

    A backend (comtypes on Windows, fake in tests) supplies the
    three documented calls. Everything else reports honestly
    unavailable instead of reaching for undocumented COM.
    """

    def __init__(self, backend=None,
                 state: Optional[DesktopState] = None) -> None:
        self.backend = backend
        self.state = state or DesktopState()

    def _unavailable(self, what: str) -> dict:
        return {"status": "background_unavailable",
                "detail": f"{what} has no documented Windows API; "
                          "core will not use undocumented COM that "
                          "breaks across Windows builds"}

    def create_desktop(self, name: str = "JARVIS") -> dict:
        return self._unavailable("creating a virtual desktop")

    def switch_desktop(self, guid: str) -> dict:
        return self._unavailable(
            "switching the user's desktop silently")

    def pin_window(self, hwnd: int) -> dict:
        return self._unavailable("pinning a window to all desktops")

    def move_other_window(self, hwnd: int, guid: str) -> dict:
        return self._unavailable(
            "moving another app's window between desktops")

    def bootstrap(self, own_hwnd: int) -> dict:
        """Record the JARVIS desktop GUID from our own window."""
        if self.backend is None:
            return {"status": "background_unavailable",
                    "detail": "no Windows backend attached on this "
                              "machine; ritual runs on the PC"}
        guid = self.backend.get_window_desktop_id(own_hwnd)
        if not guid:
            return {"status": "needs_ritual",
                    "detail": "could not read desktop GUID; switch "
                              "to the JARVIS desktop and retry"}
        self.state.jarvis_desktop_guid = str(guid)
        self.state.ritual_done = True
        return {"status": "ok", "guid_recorded": True,
                "detail": "JARVIS desktop recorded"}

    def park_own_window(self, hwnd: int) -> dict:
        if not self.state.ready:
            return {"status": "needs_ritual",
                    "detail": self.state.status()["detail"]}
        if self.backend is None:
            return {"status": "background_unavailable",
                    "detail": "no Windows backend attached"}
        ok = self.backend.move_window_to_desktop(
            hwnd, self.state.jarvis_desktop_guid)
        if ok:
            self.state.workspace_open = True
        return {"status": "ok" if ok else "background_unavailable",
                "detail": "own window parked on JARVIS desktop" if ok
                else "documented move refused (window not ours?)"}

    def is_on_current_desktop(self, hwnd: int) -> Optional[bool]:
        if self.backend is None:
            return None
        return bool(self.backend.is_window_on_current_desktop(hwnd))


class FakeDesktopBackend:
    """Test fake for the three documented calls."""

    def __init__(self, guid: str = "{jarvis-desktop-guid}") -> None:
        self.guid = guid
        self.moved: List = []
        self.current = True

    def get_window_desktop_id(self, hwnd: int) -> str:
        return self.guid

    def move_window_to_desktop(self, hwnd: int, guid: str) -> bool:
        self.moved.append((hwnd, guid))
        return guid == self.guid

    def is_window_on_current_desktop(self, hwnd: int) -> bool:
        return self.current


# ---------------------------------------------------------------- Chrome
def dedicated_chrome_command(chrome_exe: str, profile_dir: Path, *,
                             debugging_port: int = 9333,
                             start_url: str = "about:blank",
                             explicit_fallback: bool = False) -> dict:
    """Launch flags for the dedicated JARVIS Chrome profile.

    Explicit-fallback only and labelled as such; refuses a
    Chromium executable and the user's real profile directory.
    Debug port binds localhost only.
    """
    from friday.actions.chrome_profiles import (
        DEDICATED_LABEL, is_real_chrome_executable)
    if not explicit_fallback:
        return {"status": "refused",
                "label": DEDICATED_LABEL,
                "is_dedicated_fallback": True,
                "detail": f"{DEDICATED_LABEL} is explicit-fallback "
                          "only; choose it in Settings or say 'use "
                          "the dedicated JARVIS Chrome profile'"}
    if not is_real_chrome_executable(chrome_exe):
        return {"status": "refused",
                "label": DEDICATED_LABEL,
                "is_dedicated_fallback": True,
                "detail": f"refusing {chrome_exe!r}: not real Google "
                          "Chrome (JARVIS never launches Chromium)"}
    profile_dir = Path(profile_dir)
    lowered = str(profile_dir).lower().replace("\\", "/")
    if profile_dir.name.lower() in (
            "google-chrome", "chromium", "user data", "chrome") or \
            "google/chrome/user data" in lowered or \
            "/.config/chromium" in lowered or \
            lowered.endswith("/default") or "user data/default" in lowered:
        return {"status": "refused",
                "detail": "refusing the default Chrome profile; "
                          "JARVIS uses its own dedicated profile "
                          "inside the JARVIS profile folder"}
    if isinstance(debugging_port, bool) or \
            not isinstance(debugging_port, int) or \
            not (1024 <= debugging_port <= 65535):
        return {"status": "refused", "detail": "bad debugging port"}
    if start_url.startswith("-") or not (
            start_url == "about:blank"
            or start_url.startswith(("http://", "https://"))):
        return {"status": "refused",
                "detail": "start_url must be http/https/about:blank, "
                          "never a Chrome switch"}
    user_data = profile_dir / "chrome-jarvis"
    args = [
        chrome_exe,
        f"--user-data-dir={user_data}",
        f"--remote-debugging-port={debugging_port}",
        "--remote-debugging-address=127.0.0.1",
        "--no-first-run", "--no-default-browser-check",
        "--disable-features=Translate",
        "--restore-last-session",
        start_url,
    ]
    return {"status": "ok", "args": args, "shell": False,
            "label": DEDICATED_LABEL,
            "is_dedicated_fallback": True,
            "explicit_fallback": True,
            "user_data_dir": str(user_data),
            "note": "explicit fallback: separate sign-ins in this "
                    "profile, not your real profile; pin "
                    "WhatsApp/Instagram/task tabs against Memory "
                    "Saver discard"}


# ---------------------------------------------------------------- guard
@dataclass
class FocusSnapshot:
    foreground_hwnd: int = 0
    cursor: tuple = (0, 0)
    clipboard_hash: str = ""
    desktop_guid: str = ""
    user_input_ts: float = 0.0


class FocusGuard:
    """Pre/post snapshot enforcement of zero focus/cursor theft."""

    def __init__(self, snapshot_fn: Optional[Callable[[], FocusSnapshot]]
                 = None) -> None:
        self.snapshot_fn = snapshot_fn
        self.violations: List[dict] = []
        self.capability: Dict[str, str] = {}   # app -> ok|limited|fg

    def snapshot(self) -> Optional[FocusSnapshot]:
        return self.snapshot_fn() if self.snapshot_fn else None

    def check(self, before: Optional[FocusSnapshot],
              after: Optional[FocusSnapshot], *,
              app: str = "") -> dict:
        if before is None or after is None:
            return {"ok": False,
                    "detail": "zero focus/cursor theft unverified: "
                    "no snapshot source attached"}
        changed = []
        if before.foreground_hwnd != after.foreground_hwnd:
            changed.append("foreground window")
        if before.cursor != after.cursor:
            changed.append("cursor")
        if before.clipboard_hash != after.clipboard_hash:
            changed.append("clipboard")
        if before.desktop_guid != after.desktop_guid:
            changed.append("current desktop")
        if not changed:
            return {"ok": True, "detail": "zero focus/cursor theft"}
        # User input may explain cursor+foreground together,
        # never a simultaneous clipboard+desktop+foreground sweep.
        if after.user_input_ts > before.user_input_ts and \
                set(changed) <= {"cursor", "foreground window"}:
            return {"ok": True,
                    "detail": "change explained by user's own input: "
                              + ", ".join(changed)}
        violation = {"app": app, "changed": changed,
                     "detail": "background lane stole: "
                     + ", ".join(changed)}
        self.violations.append(violation)
        if app:
            self.capability[app] = "foreground_only"
        return {"ok": False, **violation,
                "action": "abort task, restore if safe, demote "
                          "capability, report"}


def clipboard_hash(text: str) -> str:
    return hashlib.sha256((text or "").encode()).hexdigest()[:16]


# ---------------------------------------------------------------- lane router
@dataclass
class LaneDecision:
    lane: str            # background | foreground | human | refused
    status: str          # ok | background_unavailable | ...
    reason: str

    def to_dict(self) -> dict:
        return vars(self).copy()


class LaneRouter:
    def __init__(self, guard: Optional[FocusGuard] = None,
                 desktop: Optional[VirtualDesktopManager] = None) -> None:
        self.guard = guard or FocusGuard()
        self.desktop = desktop or VirtualDesktopManager()
        self._lock = threading.Lock()
        self.active_background: Dict[str, str] = {}

    # Operator step actions (what panel/fast-path callers actually
    # pass) mapped to lane kinds. click/type/key are background
    # *candidates* only: the executor re-checks the surface and
    # refuses them in background unless it is really Chrome/CDP,
    # so a desktop click can never ride this mapping into
    # SendInput. open stays foreground here (navigation of the
    # user's visible tab is not assumed background-safe).
    _OPERATOR_ACTIONS = {
        "click": "cdp_input", "type": "cdp_input", "key": "cdp_input",
        "read": "read_tree", "screenshot": "read_tree",
        "scroll": "read_tree", "wait": "read_tree",
        "open": "send_input",
    }

    def register_background(self, task_id: str,
                            description: str = "") -> None:
        with self._lock:
            self.active_background[task_id] = description

    def unregister_background(self, task_id: str) -> None:
        with self._lock:
            self.active_background.pop(task_id, None)

    def route(self, action_kind: str, *, app: str = "",
              presence: str = "busy",      # busy|idle|locked|fullscreen
              target_state: str = "normal",  # normal|elevated|minimised|
              #                                cloaked|discarded|no_pattern
              read_only: bool = False) -> LaneDecision:
        action_kind = self._OPERATOR_ACTIONS.get(action_kind,
                                                 action_kind)
        if presence == "locked":
            return LaneDecision(
                "refused", "locked",
                "screen locked: no GUI work; queue for wake, never "
                "pretend to run")
        if action_kind in FORBIDDEN_BACKGROUND or \
                action_kind == "send_input":
            if presence in ("busy", "fullscreen"):
                return LaneDecision(
                    "foreground", "background_unavailable",
                    f"{action_kind} is never background (SendInput/"
                    "foreground input steals focus/cursor); queued "
                    "for the announced foreground lane when free")
            return LaneDecision(
                "foreground", "background_unavailable",
                f"{action_kind} needs the announced foreground lane")
        if target_state == "elevated":
            return LaneDecision(
                "human", "elevated",
                "elevated/admin window cannot be driven from "
                "non-elevated JARVIS (UIPI); human lane")
        if target_state in ("minimised", "cloaked"):
            if action_kind in ("cdp_dom", "cdp_input", "read_tree"):
                return LaneDecision(
                    "background", "ok",
                    "CDP/DOM perception works cloaked/minimised; "
                    "pixels would be stale, tree is truth")
            return LaneDecision(
                "foreground", "cloaked_stale",
                "minimised/cloaked window: UIA/pixels stale; "
                "foreground lane or CDP route required")
        if target_state == "discarded":
            return LaneDecision(
                "background", "discarded_tab",
                "Memory Saver discarded the tab; reload and rebuild "
                "state instead of assuming continuity")
        if target_state == "no_pattern":
            return LaneDecision(
                "foreground", "no_pattern",
                "control exposes no UIA pattern; background "
                "unavailable, announced foreground lane")
        if self.guard.capability.get(app) == "foreground_only" and app:
            return LaneDecision(
                "foreground", "background_unavailable",
                f"{app} previously stole focus in background; "
                "demoted to foreground-only")
        if action_kind in BACKGROUND_SAFE:
            return LaneDecision(
                "background", "ok",
                "background-safe surface (CDP/UIA pattern), zero "
                "focus/cursor theft enforced by guard")
        if read_only:
            # Caller explicitly asserts read-only; unknown kinds
            # without that assertion stay foreground (B-H7).
            return LaneDecision(
                "background", "ok",
                "caller-asserted read-only action in background")
        return LaneDecision(
            "foreground", "background_unavailable",
            f"unknown action kind {action_kind!r}: refused in "
            "background until classified")

    def status_view(self) -> dict:
        with self._lock:
            active = dict(self.active_background)
        return {
            "desktop": self.desktop.state.status(),
            "active_background": active,
            "busy": bool(active),
            "violations": self.guard.violations[-10:],
            "capability_matrix": dict(self.guard.capability),
            "policy": "SendInput/foreground input never background; "
                      "documented IVirtualDesktopManager only; "
                      "background_unavailable is reported honestly, "
                      "never faked",
        }
