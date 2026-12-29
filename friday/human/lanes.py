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
import math
import threading
from dataclasses import dataclass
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

    def __post_init__(self):
        # Overlong GUID truncated is a different desktop:
        # unknown, never a prefix identity.
        self.jarvis_desktop_guid = \
            self.jarvis_desktop_guid.strip() \
            if isinstance(self.jarvis_desktop_guid, str) \
            and len(self.jarvis_desktop_guid.strip()) <= 128 \
            else ""
        self.ritual_done = self.ritual_done is True
        self.workspace_open = self.workspace_open is True

    @property
    def ready(self) -> bool:
        return bool(isinstance(self.jarvis_desktop_guid, str)
                    and self.jarvis_desktop_guid.strip()
                    and self.ritual_done is True)

    def status(self) -> dict:
        if self.ritual_done is not True or not (
                isinstance(self.jarvis_desktop_guid, str)
                and self.jarvis_desktop_guid.strip()):
            state = "ritual_needed"
            detail = ("Create a Task View desktop named JARVIS "
                      "(Win+Tab -> New desktop), switch to it, tap "
                      "'This is the JARVIS desktop', switch back. "
                      "Windows has no documented API to create it "
                      "for you, so this one step is yours.")
        elif self.workspace_open is not True:
            state = "workspace_closed"
            detail = ("JARVIS desktop known, but workspace windows "
                      "are not open there (normal after reboot: "
                      "desktops persist, windows do not).")
        else:
            state = "ready"
            detail = "JARVIS windows parked on their own desktop."
        return {"state": state, "detail": detail,
                "guid_recorded": bool(isinstance(self.jarvis_desktop_guid, str) and self.jarvis_desktop_guid.strip())}


class VirtualDesktopManager:
    """Documented IVirtualDesktopManager surface only.

    A backend (comtypes on Windows, fake in tests) supplies the
    three documented calls. Everything else reports honestly
    unavailable instead of reaching for undocumented COM.
    """

    def __init__(self, backend=None,
                 state: Optional[DesktopState] = None,
                 enabled: bool = True) -> None:
        self.backend = backend
        self.state = state or DesktopState()
        # background.virtual_desktop_enabled: the panel passes the
        # profile setting (default off); direct construction keeps
        # the library default. Live-flippable via apply_settings.
        # Only a real True enables parking: "false" is truthy.
        self.enabled = enabled is True

    def apply_settings(self, settings) -> None:
        value = settings.get(
            "background.virtual_desktop_enabled", False) \
            if isinstance(settings, dict) else False
        self.enabled = value is True

    def status(self) -> dict:
        if self.enabled is not True:
            return {"state": "disabled",
                    "detail": "virtual-desktop parking is off "
                              "(background.virtual_desktop_"
                              "enabled); JARVIS windows stay on "
                              "your current desktop",
                    "guid_recorded": bool(
                        isinstance(self.state.jarvis_desktop_guid, str)
                        and self.state.jarvis_desktop_guid.strip()),
                    "enabled": False}
        return {**self.state.status(), "enabled": True}

    def _disabled(self) -> dict:
        return {"status": "disabled",
                "detail": "virtual-desktop parking is off in "
                          "Settings (background.virtual_desktop_"
                          "enabled); nothing was moved"}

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
        if isinstance(own_hwnd, bool) \
                or not isinstance(own_hwnd, int) or own_hwnd <= 0:
            return {"status": "needs_ritual",
                    "detail": "own window handle unknown; "
                              "nothing recorded"}
        if self.enabled is not True:
            return self._disabled()
        if self.backend is None:
            return {"status": "background_unavailable",
                    "detail": "no Windows backend attached on this "
                              "machine; ritual runs on the PC"}
        try:
            guid = self.backend.get_window_desktop_id(own_hwnd)
        except Exception:
            return {"status": "background_unavailable",
                    "detail": "desktop GUID read failed; ritual "
                              "state unknown, nothing recorded"}
        if not isinstance(guid, str) or not guid.strip() \
                or len(guid.strip()) > 128:
            return {"status": "needs_ritual",
                    "detail": "could not read desktop GUID; switch "
                              "to the JARVIS desktop and retry"}
        self.state.jarvis_desktop_guid = guid.strip()
        self.state.ritual_done = True
        return {"status": "ok", "guid_recorded": True,
                "detail": "JARVIS desktop recorded"}

    def park_own_window(self, hwnd: int) -> dict:
        if isinstance(hwnd, bool) or not isinstance(hwnd, int) \
                or hwnd <= 0:
            return {"status": "background_unavailable",
                    "detail": "window handle unknown; nothing moved"}
        if self.enabled is not True:
            return self._disabled()
        if not self.state.ready:
            return {"status": "needs_ritual",
                    "detail": self.state.status()["detail"]}
        if self.backend is None:
            return {"status": "background_unavailable",
                    "detail": "no Windows backend attached"}
        try:
            ok = self.backend.move_window_to_desktop(
                hwnd, self.state.jarvis_desktop_guid) is True
        except Exception:
            return {"status": "background_unavailable",
                    "detail": "desktop move outcome unknown; "
                              "verify before retrying"}
        if ok:
            self.state.workspace_open = True
        return {"status": "ok" if ok else "background_unavailable",
                "detail": "own window parked on JARVIS desktop" if ok
                else "documented move refused (window not ours?)"}

    def is_on_current_desktop(self, hwnd: int) -> Optional[bool]:
        if isinstance(hwnd, bool) or not isinstance(hwnd, int) \
                or hwnd <= 0:
            return None
        if self.enabled is not True or self.backend is None:
            return None
        try:
            result = self.backend.is_window_on_current_desktop(hwnd)
        except Exception:
            return None  # unknown, never a fabricated yes/no
        return result if isinstance(result, bool) else None


class FakeDesktopBackend:
    """Test fake for the three documented calls."""

    def __init__(self, guid: str = "{jarvis-desktop-guid}") -> None:
        self.guid = guid
        self.moved: List = []
        self.current = True

    def get_window_desktop_id(self, hwnd: int) -> str:
        return self.guid

    def move_window_to_desktop(self, hwnd: int, guid: str) -> bool:
        if len(self.moved) < 1000:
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
    if explicit_fallback is not True:
        return {"status": "refused",
                "label": DEDICATED_LABEL,
                "is_dedicated_fallback": True,
                "detail": f"{DEDICATED_LABEL} is explicit-fallback "
                          "only; choose it in Settings or say 'use "
                          "the dedicated JARVIS Chrome profile'"}
    if not isinstance(chrome_exe, str) or not chrome_exe.strip() \
            or not is_real_chrome_executable(chrome_exe):
        return {"status": "refused",
                "label": DEDICATED_LABEL,
                "is_dedicated_fallback": True,
                "detail": "refusing non-Chrome executable "
                          "(JARVIS never launches Chromium)"}
    if not isinstance(profile_dir, (str, Path)) \
            or not str(profile_dir).strip():
        return {"status": "refused",
                "detail": "dedicated profile directory required"}
    try:
        # Resolve symlinks/junctions: an innocent-looking link
        # into the real profile is still the real profile.
        profile_dir = Path(profile_dir).expanduser().resolve()
    except (OSError, RuntimeError):
        return {"status": "refused",
                "detail": "dedicated profile directory unresolvable"}
    lowered = str(profile_dir).lower().replace("\\", "/")
    parts = [part for part in lowered.split("/") if part]
    if profile_dir.name.lower() in (
            "google-chrome", "chromium", "user data", "chrome") or \
            "user data" in parts or "google/chrome" in lowered or \
            "/.config/chromium" in lowered or \
            "/.config/google-chrome" in lowered or \
            lowered.endswith("/default"):
        return {"status": "refused",
                "detail": "refusing the default Chrome profile; "
                          "JARVIS uses its own dedicated profile "
                          "inside the JARVIS profile folder"}
    if isinstance(debugging_port, bool) or \
            not isinstance(debugging_port, int) or \
            not (1024 <= debugging_port <= 65535):
        return {"status": "refused", "detail": "bad debugging port"}
    if not isinstance(start_url, str) or len(start_url) > 2048 \
            or start_url != start_url.strip() \
            or any(ord(c) < 32 or c.isspace() for c in start_url) \
            or start_url.startswith("-") or not (
            start_url == "about:blank"
            or start_url.startswith(("http://", "https://"))):
        return {"status": "refused",
                "detail": "start_url must be http/https/about:blank, "
                          "never a Chrome switch"}
    if "://" in start_url:
        from urllib.parse import urlparse
        _parsed = urlparse(start_url)
        if _parsed.username or _parsed.password or not _parsed.hostname:
            return {"status": "refused",
                    "detail": "start_url must not carry credentials "
                              "and must name a host"}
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

    def __post_init__(self):
        self.foreground_hwnd = self.foreground_hwnd \
            if isinstance(self.foreground_hwnd, int) \
            and not isinstance(self.foreground_hwnd, bool) \
            and self.foreground_hwnd > 0 else 0
        cursor = self.cursor
        if isinstance(cursor, (list, tuple)) and len(cursor) == 2 \
                and all(isinstance(v, (int, float))
                        and not isinstance(v, bool)
                        and abs(v) <= 100000
                        and math.isfinite(float(v))
                        for v in cursor):
            self.cursor = (float(cursor[0]), float(cursor[1]))
        else:
            self.cursor = ()
        # Overlong identity truncated is a prefix collision
        # (two desktops/clipboards comparing equal): unknown.
        self.clipboard_hash = self.clipboard_hash \
            if isinstance(self.clipboard_hash, str) \
            and len(self.clipboard_hash) <= 128 else ""
        self.desktop_guid = self.desktop_guid \
            if isinstance(self.desktop_guid, str) \
            and len(self.desktop_guid) <= 128 else ""
        if isinstance(self.user_input_ts, bool) \
                or not isinstance(self.user_input_ts, (int, float)) \
                or not 0 <= self.user_input_ts <= 4102444800 \
                or not math.isfinite(float(self.user_input_ts)):
            self.user_input_ts = 0.0


class FocusGuard:
    """Pre/post snapshot enforcement of zero focus/cursor theft."""

    def __init__(self, snapshot_fn: Optional[Callable[[], FocusSnapshot]]
                 = None) -> None:
        self.snapshot_fn = snapshot_fn
        self.violations: List[dict] = []
        self.capability: Dict[str, str] = {}   # app -> ok|limited|fg
        self.last_snapshot_error = ""
        self._lock = threading.Lock()

    def snapshot(self) -> Optional[FocusSnapshot]:
        if not callable(self.snapshot_fn):
            return None
        try:
            snap = self.snapshot_fn()
        except Exception as exc:
            # Unknown focus state is not clean focus state.
            self.last_snapshot_error = (
                f"focus snapshot failed: {type(exc).__name__}")
            return None
        if not isinstance(snap, FocusSnapshot):
            self.last_snapshot_error = "focus snapshot malformed"
            return None
        self.last_snapshot_error = ""
        return snap

    def check(self, before: Optional[FocusSnapshot],
              after: Optional[FocusSnapshot], *,
              app: str = "") -> dict:
        if not isinstance(before, FocusSnapshot) \
                or not isinstance(after, FocusSnapshot):
            return {"ok": False,
                    "detail": "zero focus/cursor theft unverified: "
                    "no snapshot source attached"}
        def _snap_ok(snap):
            return isinstance(snap.foreground_hwnd, int) \
                and not isinstance(snap.foreground_hwnd, bool) \
                and snap.foreground_hwnd > 0 \
                and isinstance(snap.cursor, (list, tuple)) \
                and len(snap.cursor) == 2 and all(
                    isinstance(v, (int, float))
                    and not isinstance(v, bool)
                    and abs(v) <= 100000
                    and math.isfinite(float(v))
                    for v in snap.cursor) \
                and isinstance(snap.clipboard_hash, str) \
                and len(snap.clipboard_hash) <= 128 \
                and isinstance(snap.desktop_guid, str) \
                and len(snap.desktop_guid) <= 128
        if not _snap_ok(before) or not _snap_ok(after):
            return {"ok": False,
                    "detail": "zero focus/cursor theft unverified: "
                    "foreground/cursor unknown in snapshot"}
        changed = []
        unverified = []
        if before.foreground_hwnd != after.foreground_hwnd:
            changed.append("foreground window")
        if before.cursor != after.cursor:
            changed.append("cursor")
        if not before.clipboard_hash or not after.clipboard_hash:
            unverified.append("clipboard")
        elif before.clipboard_hash != after.clipboard_hash:
            changed.append("clipboard")
        if not before.desktop_guid or not after.desktop_guid:
            unverified.append("current desktop")
        elif before.desktop_guid != after.desktop_guid:
            changed.append("current desktop")
        if not changed:
            if unverified:
                return {"ok": True,
                        "unverified": unverified,
                        "detail": "foreground/cursor unchanged; "
                        + "/".join(unverified)
                        + " unverified (no snapshot source)"}
            return {"ok": True, "detail": "zero focus/cursor theft"}
        # User input may explain cursor+foreground together,
        # never a simultaneous clipboard+desktop+foreground sweep.
        def _ts(value):
            return float(value) if isinstance(value, (int, float)) \
                and not isinstance(value, bool) \
                and abs(value) <= 4102444800 \
                and math.isfinite(float(value)) else None
        _before_ts, _after_ts = _ts(before.user_input_ts), \
            _ts(after.user_input_ts)
        if _before_ts is not None and _after_ts is not None \
                and 0 < _before_ts and _after_ts > _before_ts \
                and _after_ts - _before_ts <= 3600 and \
                set(changed) <= {"cursor", "foreground window"}:
            return {"ok": True,
                    "detail": "change explained by user's own input: "
                              + ", ".join(changed)}
        from friday.human.perception import redacted_cap
        app = redacted_cap(app, 128) \
            if isinstance(app, str) else ""
        violation = {"app": app, "changed": changed,
                     "detail": "background lane stole: "
                     + ", ".join(changed)}
        with self._lock:
            self.violations.append(violation)
            del self.violations[:-100]  # bounded history
            if app and \
                    (app in self.capability
                     or len(self.capability) < 256):
                self.capability[app] = "foreground_only"
        return {"ok": False, **violation,
                "action": "abort task, restore if safe, demote "
                          "capability, report"}


def clipboard_hash(text: str) -> str:
    if not isinstance(text, str) or len(text) > 1_000_000:
        # Huge payload: unverified, never encode megabytes for
        # a guard hash (and never truncate into a collision).
        return ""
    return hashlib.sha256(text.encode()).hexdigest()[:16]


# ---------------------------------------------------------------- lane router
@dataclass
class LaneDecision:
    lane: str            # background | foreground | human | refused
    status: str          # ok | background_unavailable | ...
    reason: str

    # Only lane/status combinations the router itself emits:
    # background beside "failed" (or refused beside "ok") is a
    # contradictory verdict, never a background authorisation.
    _COMBOS = {
        "background": ("ok", "discarded_tab"),
        "foreground": ("background_unavailable", "cloaked_stale",
                       "no_pattern"),
        "human": ("elevated",),
        "refused": ("locked",),
    }

    def __post_init__(self):
        if self.lane not in self._COMBOS or \
                self.status not in self._COMBOS.get(
                    self.lane, ()):
            self.lane = "foreground"
            self.status = "background_unavailable"
        from friday.human.perception import redacted_cap
        self.reason = redacted_cap(self.reason, 1000)

    def to_dict(self) -> dict:
        # Re-normalise: a mutated decision must not serialise
        # a background/ok verdict it no longer holds.
        clean = LaneDecision(self.lane, self.status, self.reason)
        return {"lane": clean.lane, "status": clean.status,
                "reason": clean.reason}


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
        "open": "send_input", "write_file": "send_input",
        "close_reopen_file": "send_input",
        # Held-button drawing/dragging is foreground, always.
        "paint_draw": "send_input",
        # Held-button timeline dragging is foreground, always.
        "video_edit": "send_input",
        # Realtime held-key/pointer control is foreground, always.
        "realtime": "send_input",
    }

    def register_background(self, task_id: str,
                            description: str = "") -> bool:
        if not isinstance(task_id, str) or not task_id.strip() \
                or len(task_id.strip()) > 200:
            return False
        task_id = task_id.strip()
        from friday.human.perception import redacted_cap
        description = redacted_cap(description, 200)
        with self._lock:
            if task_id in self.active_background:
                return False  # duplicate must not overwrite
            if len(self.active_background) >= 128:
                # Bounded registry: refuse new work rather
                # than evicting (hiding) running background work.
                return False
            self.active_background[task_id] = description
            return True

    def unregister_background(self, task_id: str) -> None:
        if not isinstance(task_id, str):
            return
        with self._lock:
            self.active_background.pop(task_id.strip(), None)

    def route(self, action_kind: str, *, app: str = "",
              presence: str = "busy",      # busy|idle|locked|fullscreen
              target_state: str = "normal",  # normal|elevated|minimised|
              #                                cloaked|discarded|no_pattern
              read_only: bool = False) -> LaneDecision:
        if not isinstance(action_kind, str):
            return LaneDecision(
                "foreground", "background_unavailable",
                "unknown action kind type: refused in background")
        if len(action_kind.strip()) > 128:
            return LaneDecision(
                "foreground", "background_unavailable",
                "unknown action kind: refused in background "
                "until classified")
        normalised = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_",
                            action_kind.strip())
        normalised = re.sub(r"[^a-z0-9]+", "_",
                            normalised.lower()
                            ).strip("_")
        # A caller read_only assertion can never authorise
        # synthetic input / foregrounding in background, under
        # any respelling (sendinput, setForeground, type,
        # press...).  Checked on the raw normalised kind,
        # before the operator-action mapping can relabel type
        # as a CDP candidate: the assertion is the caller's
        # claim, not evidence about the delivery mechanism.
        _compact = normalised.replace("_", "")
        _input_kinds = {
            "sendinput", "setforeground", "setforegroundwindow",
            "bringtotop", "uiasetfocus", "pagebringtofront",
            "clipboardwrite", "desktopswitch", "switchdesktop",
            "pinwindow", "type", "typetext", "press",
            "presskey", "keypress", "keystroke"}
        # Only the assertion itself is refused here: without
        # it, the classification below owns the verdict (and
        # its established queued-for-foreground wording for
        # send_input, CDP-candidate lane for type, unknown
        # refusal for press).  Refusing every input kind here
        # rewrote those reasons even when nobody asserted
        # read_only.
        # Synonym spellings are the same input: mouse_click,
        # key_down, hotkey, set_value, scroll_wheel...  Token
        # judgement, not an exact-name list a respelling walks
        # around.  Only the read_only assertion is refused;
        # without it the classification below owns the verdict.
        _tokens = set(normalised.split("_"))
        _input_tokens = {
            "click", "tap", "drag", "drop", "key", "keys",
            "keyboard", "hotkey", "mouse", "type", "typing",
            "press", "invoke", "scroll", "swipe", "wheel",
            "hover", "clipboard", "foreground", "input",
            "keystroke", "sendinput"}
        _is_input = _compact in _input_kinds \
            or bool(_tokens & _input_tokens) \
            or {"set", "value"} <= _tokens \
            or _compact in ("setvalue", "mousemove",
                            "key_down".replace("_", ""))
        if _is_input and read_only is True:
            return LaneDecision(
                "foreground", "background_unavailable",
                f"{normalised} is synthetic input/foregrounding "
                "and is never background; a read_only assertion "
                "cannot authorise it there")
        action_kind = self._OPERATOR_ACTIONS.get(
            normalised, normalised)
        presence = presence.strip().lower() \
            if isinstance(presence, str) \
            and len(presence.strip()) <= 64 else ""
        target_state = target_state.strip().lower() \
            if isinstance(target_state, str) \
            and len(target_state.strip()) <= 64 else ""
        # Overlong app identity truncated could inherit a
        # demoted app's prefix (or escape its own demotion).
        app = app if isinstance(app, str) \
            and len(app) <= 128 else ""
        if presence not in ("busy", "idle", "locked", "fullscreen"):
            return LaneDecision(
                "foreground", "background_unavailable",
                f"unknown presence {presence[:64]!r}: refused in "
                "background until classified")
        if target_state not in ("normal", "elevated", "minimised",
                                "minimized", "cloaked", "discarded",
                                "no_pattern"):
            return LaneDecision(
                "foreground", "background_unavailable",
                f"unknown target state {target_state[:64]!r}: refused "
                "in background until classified")
        if target_state == "minimized":
            target_state = "minimised"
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
        # Demotion identity is case/whitespace-insensitive:
        # "chrome" / " Chrome " is the app that stole focus
        # as "Chrome", not a fresh background candidate.
        _app_key = app.strip().casefold() if app else ""
        _demoted = bool(_app_key) and any(
            isinstance(k, str)
            and k.strip().casefold() == _app_key
            and v == "foreground_only"
            for k, v in self.guard.capability.items())
        if _demoted and (action_kind in BACKGROUND_SAFE
                         or read_only is True):
            return LaneDecision(
                "foreground", "background_unavailable",
                f"{app.strip()} previously stole focus in "
                "background; demoted to foreground-only")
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
            # A discarded tab does not classify an unknown
            # action: only background-safe kinds (or an
            # explicitly read-only assertion that survived the
            # input fence above) may reload in background.
            if action_kind in BACKGROUND_SAFE \
                    or read_only is True:
                return LaneDecision(
                    "background", "discarded_tab",
                    "Memory Saver discarded the tab; reload and "
                    "rebuild state instead of assuming continuity")
            return LaneDecision(
                "foreground", "background_unavailable",
                f"unknown action kind {action_kind[:64]!r}: "
                "refused in background until classified")
        if target_state == "no_pattern":
            return LaneDecision(
                "foreground", "no_pattern",
                "control exposes no UIA pattern; background "
                "unavailable, announced foreground lane")
        if _demoted:
            return LaneDecision(
                "foreground", "background_unavailable",
                f"{app.strip()} previously stole focus in "
                "background; demoted to foreground-only")
        if action_kind in BACKGROUND_SAFE:
            return LaneDecision(
                "background", "ok",
                "background-safe surface (CDP/UIA pattern), zero "
                "focus/cursor theft enforced by guard")
        if read_only is True:
            # Caller explicitly asserts read-only; unknown kinds
            # without that assertion stay foreground (B-H7).
            return LaneDecision(
                "background", "ok",
                "caller-asserted read-only action in background")
        return LaneDecision(
            "foreground", "background_unavailable",
            f"unknown action kind {action_kind[:64]!r}: refused in "
            "background until classified")

    def status_view(self) -> dict:
        from friday.human.perception import redacted_cap
        with self._lock:
            _active = self.active_background if isinstance(
                self.active_background, dict) else {}
            active = {
                redacted_cap(k, 200): redacted_cap(v, 200)
                for k, v in list(_active.items())[:128]
                if isinstance(k, str)}
        _violations = self.guard.violations if isinstance(
            getattr(self.guard, "violations", None),
            (list, tuple)) else []
        violations = [
            {"app": redacted_cap(v.get("app", ""), 128),
             "changed": [redacted_cap(c, 64) for c in
                         (v.get("changed", [])
                          if isinstance(v.get("changed"),
                                        (list, tuple))
                          else [])[:8]
                         if isinstance(c, str)],
             "detail": redacted_cap(v.get("detail", ""), 500)}
            for v in list(_violations[-10:])
            if isinstance(v, dict)]
        _capability = self.guard.capability if isinstance(
            getattr(self.guard, "capability", None),
            dict) else {}
        capability = {
            redacted_cap(k, 128): v for k, v in list(
                _capability.items())[:256]
            if isinstance(k, str) and v in (
                "ok", "limited", "foreground_only")}
        return {
            "desktop": self.desktop.status(),
            "active_background": active,
            "busy": bool(_active),
            "violations": violations,
            "capability_matrix": capability,
            "policy": "SendInput/foreground input never background; "
                      "documented IVirtualDesktopManager only; "
                      "background_unavailable is reported honestly, "
                      "never faked",
        }
