"""Background computer use: lane contract + honest feasibility.

Requirement: JARVIS works in background/minimised/tray, ideally on
a dedicated Windows Task View virtual desktop on his own laptop (not a cloud/VM desktop), showing idle vs background-busy, with
zero cursor/focus theft.

Feasibility, honestly (Windows, official surfaces first):
- Chrome via CDP/DOM: FEASIBLE in background. A background tab in
  the real profile can be read/operated over CDP without focus or
  cursor movement; occluded/minimised rendering may throttle
  timers/paint, so perception is DOM/accessibility-tree first
  (slice 3), screenshots last. Dedicated JARVIS profile/window can
  sit minimised or on another virtual desktop.
- Desktop apps via UIA patterns: FEASIBLE for pattern-supported
  controls (Invoke/Value/Selection) without foregrounding.
  Controls needing real keystrokes/mouse are foreground-only.
- SendInput/foreground synthetic input: NOT background. It moves
  the user's cursor and steals focus by definition; background
  lane must refuse it and escalate to announced foreground lane.
- Virtual desktops: PARTIAL. Official IVirtualDesktopManager COM
  can tell which desktop a window is on and move windows between
  desktops, but creating/switching desktops programmatically has
  no stable documented API (undocumented COM interfaces break
  across Windows builds). So: JARVIS can place its dedicated
  Chrome/app windows on a Task View desktop the user created once on his laptop, and work
  there via CDP/UIA; it must not depend on undocumented desktop
  creation. Cua Driver (MIT core, slice 5 candidate) remains the
  evaluated escape hatch for occluded background capture/input,
  behind the same gateway, never cua-perception (AGPL).
- Tray/minimised shell: Tauri orb shows state; panel hidden.

This module is the contract the operator/shell enforce; real
Windows bindings bind on the PC like slice 5 adapters.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Dict, List, Optional

# actions that can never run in the background lane
FOREGROUND_ONLY = ("send_input", "mouse_move", "keystroke",
                   "foreground_click", "drag")
BACKGROUND_SAFE = ("cdp_dom", "uia_pattern", "cdp_input",
                   "window_message", "read_tree", "screenshot_wgc")


@dataclass
class BackgroundCapability:
    surface: str
    feasible: str          # yes | partial | no
    note: str

    def to_dict(self) -> dict:
        return {"surface": self.surface, "feasible": self.feasible,
                "note": self.note}


def capability_report(on_windows: bool = True) -> List[dict]:
    """Feasibility contract on Windows; pass on_windows=False
    for the honest off-Windows view."""
    rows = [
        BackgroundCapability(
            "chrome_cdp_background_tab", "yes",
            "DOM/accessibility perception + CDP input, no focus "
            "or cursor movement; paint/timers may throttle when "
            "occluded, so tree-first"),
        BackgroundCapability(
            "desktop_uia_patterns", "partial",
            "pattern-supported controls only; keystroke-only "
            "controls escalate to announced foreground lane"),
        BackgroundCapability(
            "sendinput_foreground", "no",
            "moves cursor/steals focus by definition; refused in "
            "background lane"),
        BackgroundCapability(
            "virtual_desktop_placement", "partial",
            "official IVirtualDesktopManager can place windows on "
            "an existing Task View desktop on his laptop; creating/switching desktops has "
            "no stable documented API, so user creates the JARVIS "
            "desktop once"),
        BackgroundCapability(
            "cua_driver_escape_hatch", "partial",
            "MIT core candidate for occluded capture/input behind "
            "gateway; evaluate on PC, never AGPL cua-perception"),
        BackgroundCapability(
            "tray_orb_state", "yes",
            "orb shows idle vs background-busy vs waiting; panel "
            "hidden until opened"),
    ]
    if not on_windows:
        # Feasibility is a Windows claim; off Windows nothing here
        # is actually available, and the report must not say "yes".
        for row in rows:
            if row.feasible == "yes":
                row.feasible = "partial"
                row.note += " (not on Windows here: contract only)"
    return [r.to_dict() for r in rows]


@dataclass
class BackgroundSession:
    """Tracks background work and enforces zero focus theft."""
    _active: Dict[str, str] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def begin(self, task_id: str, description: str = "") -> None:
        with self._lock:
            self._active[task_id] = description

    def end(self, task_id: str) -> None:
        with self._lock:
            self._active.pop(task_id, None)

    @property
    def busy(self) -> bool:
        with self._lock:
            return bool(self._active)

    def orb_state(self, foreground_state: str = "idle") -> str:
        """Idle vs background-busy is visible, never hidden work."""
        if foreground_state == "offline":
            return "offline"   # offline outranks background-busy
        if foreground_state != "idle":
            return foreground_state
        return "background_busy" if self.busy else foreground_state

    def check_action(self, action_kind: str) -> Optional[str]:
        """None = allowed in background; string = refusal reason."""
        if action_kind in FOREGROUND_ONLY:
            return (f"{action_kind} needs the foreground and would "
                    "steal focus/cursor; escalate to the announced "
                    "foreground lane or ask the user")
        if action_kind in BACKGROUND_SAFE:
            return None
        return (f"unknown action kind {action_kind!r}: refused in "
                "background lane until classified")

    def status(self) -> dict:
        with self._lock:
            return {"busy": bool(self._active),
                    "tasks": dict(self._active),
                    "capabilities": capability_report(
                        on_windows=__import__("sys").platform
                        == "win32")}
