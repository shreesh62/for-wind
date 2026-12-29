"""Real Windows backends behind the slice-5 protocols.

Previously every adapter raised "binds on PC install" even on the
PC. These are the actual bindings: pywinauto (UIA), pywin32 +
ctypes (Win32 windows/monitors/session, clipboard, SendInput
Unicode), pycaw (WASAPI volume), winsdk (GSMTC media, WiFi/BT
where present), mss/dxcam-style capture via BitBlt/PrintWindow
ctypes, winreg, Schedule.Service COM, ShellExecute.

All imports are lazy and every constructor takes injectable module
objects so VM tests drive the exact code paths with fakes.
PC-verify list: docs/pc-verify.md.
"""
from __future__ import annotations

import ctypes
import logging
import math
import sys
import os
import time
from typing import Any, Callable, Optional

from friday.windows.uia import SurfaceUnavailable
from friday.exc_note import exc_note

log = logging.getLogger("jarvis.windows.real_backends")

# Typed discovery diagnostics (capture ladder bindings).
CAPTURE_DISCOVERY_ERRORS: dict = {}


def _exc_note(exc) -> str:
    return exc_note(exc)


def _win_bool(value) -> bool:
    """Win32 BOOL: True or int 1 only. "false"/2/None are not
    a proven visible/muted/on-current state."""
    return value is True or (isinstance(value, int)
                             and not isinstance(value, bool)
                             and value == 1)


def _clean_text(value, limit=500) -> str:
    if not isinstance(value, str):
        return ""
    return "".join(ch if ch >= " " and ch != "\x7f" else " "
                   for ch in value)[:limit]


def _finite_number(value):
    if isinstance(value, bool) or not isinstance(
            value, (int, float)):
        return None
    if abs(value) > 10 ** 15 or (isinstance(value, float)
                                  and not math.isfinite(value)):
        return None
    return float(value)


def _require_windows(platform: Optional[str] = None) -> None:
    plat = platform or sys.platform
    if plat != "win32":
        raise SurfaceUnavailable(f"requires Windows (this is {plat})")


def _import(name: str, hint: str):
    try:
        __import__(name)
    except ImportError as exc:
        raise SurfaceUnavailable(
            f"{name} not installed; pip install {hint}") from exc
    import importlib
    return importlib.import_module(name)


# ------------------------------------------------------------------ UIA
BOUND_PATTERNS = ("Invoke", "Value", "Toggle", "Selection",
                  "ExpandCollapse", "RangeValue", "Scroll",
                  "Window")
UNBOUND_PATTERNS = ("Text", "Grid", "Transform")


def pattern_status() -> dict:
    return {"bound": list(BOUND_PATTERNS),
            "unbound": list(UNBOUND_PATTERNS),
            "detail": "Text/Grid/Transform are recognised UIA "
                      "patterns with no binding in this backend; "
                      "they are never advertised on elements"}


def _has_pattern(ctrl: Any, pattern: str) -> bool:
    # pywinauto iface_* lazy properties raise a bare
    # NoPatternInterfaceError (empty message) when the
    # pattern is absent; unreadable means absent.
    try:
        iface = getattr(ctrl, "iface_" + pattern.lower(), None)
    except Exception as exc:
        iface = None
        log.debug("pattern %s iface read failed: %s",
                  pattern, _exc_note(exc))
    if iface is not None:
        return True
    try:
        result = getattr(
            ctrl, "has_" + pattern.lower() + "_pattern",
            lambda: False)()
        return result is True or (isinstance(result, int)
                                  and not isinstance(result, bool)
                                  and result == 1)
    except Exception as exc:
        # Unknown pattern = not advertised = never invoked
        # (fail-closed direction), but named in debug log.
        log.debug("pattern %s probe failed: %s",
                  pattern, _exc_note(exc))
        return False


def _safe_value(ctrl: Any) -> Optional[str]:
    info = getattr(ctrl, "element_info", None)
    if info is not None and getattr(info, "is_password", False) \
            is not False:
        return None            # never read a password value
    try:
        value = ctrl.get_value()
        return value[:2000] if isinstance(value, str) else None
    except Exception as exc:
        log.debug("value read failed, trying text: %s",
                  _exc_note(exc))
        try:
            value = ctrl.window_text()
            return value[:2000] if isinstance(value, str) else None
        except Exception as exc2:
            log.debug("value/text read failed: %s",
                      _exc_note(exc2))
            return None


# ------------------------------------------------------------------ Win32
class Pywin32Backend:
    """Windows/monitors/session/move via pywin32 + ctypes."""

    def __init__(self, gui: Any = None, api: Any = None,
                 ctypes_mod: Any = None,
                 platform: Optional[str] = None):
        if gui is None:
            _require_windows(platform)
            gui = _import("win32gui", "pywin32==312")
            api = _import("win32api", "pywin32==312")
        self.gui, self.api = gui, api
        self.ctypes = ctypes_mod or ctypes
        self.foreground_hwnd = 0
        self.last_window_list_error = ""
        self.last_session_error = ""
        self.last_move_error = ""

    def list_windows(self):
        from friday.windows.win32 import WindowInfo
        out = []

        def cb(hwnd, _extra):
            if len(out) >= 1000:
                self.last_window_list_error = (
                    "window enumeration truncated at 1000; "
                    "absence unproven")
                return False
            if _win_bool(self.gui.IsWindowVisible(hwnd)) \
                    and isinstance(hwnd, int) \
                    and not isinstance(hwnd, bool) and hwnd > 0:
                title = self.gui.GetWindowText(hwnd)
                if isinstance(title, str) and title:
                    _tid, pid = self.gui.GetWindowThreadProcessId(
                        hwnd)
                    rect = self.gui.GetWindowRect(hwnd)
                    out.append(WindowInfo(
                        hwnd=hwnd, title=_clean_text(title),
                        pid=pid if isinstance(pid, int)
                        and not isinstance(pid, bool)
                        and pid >= 0 else 0,
                        class_name=_clean_text(
                            self.gui.GetClassName(hwnd), 200),
                        rect=tuple(rect) if isinstance(
                            rect, (tuple, list))
                        and len(rect) == 4 and all(
                            isinstance(v, int)
                            and not isinstance(v, bool)
                            for v in rect) else (),
                        cloaked=_is_cloaked(self.ctypes, hwnd)))
            return True

        try:
            self.gui.EnumWindows(cb, None)
        except Exception as exc:
            self.last_window_list_error = (
                "window enumeration failed: "
                + _exc_note(exc))
            raise SurfaceUnavailable(
                self.last_window_list_error) from exc
        truncated = self.last_window_list_error
        try:
            fg = self.gui.GetForegroundWindow()
            self.foreground_hwnd = fg if isinstance(fg, int) \
                and not isinstance(fg, bool) and fg > 0 else 0
        except Exception as exc:
            self.foreground_hwnd = 0
            self.last_window_list_error = (
                "foreground window read failed: "
                + _exc_note(exc))
            return out
        if truncated:
            self.last_window_list_error = truncated
        else:
            self.last_window_list_error = (
                "" if self.foreground_hwnd else
                "foreground window unknown (none reported)")
        return out

    @property
    def monitors(self):
        from friday.windows.win32 import MonitorInfo
        out = []
        monitors = self.api.EnumDisplayMonitors()
        if not isinstance(monitors, (list, tuple)):
            raise SurfaceUnavailable(
                "monitor enumeration malformed; coordinate "
                "space unverified")
        if len(monitors) > 64:
            raise SurfaceUnavailable(
                "monitor enumeration truncated; coordinate "
                "space unverified")
        for i, entry in enumerate(monitors):
            hmon, _dc, rect = entry
            info = self.api.GetMonitorInfo(hmon)
            if not isinstance(info, dict):
                raise SurfaceUnavailable(
                    "monitor info malformed; coordinate space "
                    "unverified")
            dpi = _monitor_dpi(self.ctypes, hmon)
            def _rect(value):
                return tuple(value) if isinstance(
                    value, (tuple, list)) and len(value) == 4 \
                    and all(isinstance(v, int)
                            and not isinstance(v, bool)
                            for v in value) else ()
            out.append(MonitorInfo(
                name=_clean_text(info.get("Device"), 200)
                or f"monitor-{i}",
                rect=_rect(rect),
                work_area=_rect(info.get("Work", rect)), dpi=dpi))
        return out

    @property
    def session(self):
        from friday.windows.win32 import SessionState
        idle = 0.0
        errors = []
        try:
            class LASTINPUTINFO(ctypes.Structure):
                _fields_ = [("cbSize", ctypes.c_uint),
                            ("dwTime", ctypes.c_uint)]
            info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
            if _win_bool(
                    self.ctypes.windll.user32.GetLastInputInfo(
                        ctypes.byref(info))):
                tick = self.ctypes.windll.kernel32.GetTickCount()
                if isinstance(tick, int) and tick >= info.dwTime:
                    idle = min((tick - info.dwTime) / 1000.0,
                               86400.0 * 30)
                else:
                    errors.append(
                        "idle time unknown (tick wrap/corrupt)")
            else:
                errors.append(
                    "idle time unknown "
                    "(GetLastInputInfo failed)")
        except Exception as exc:
            errors.append(
                "idle time unknown: " + _exc_note(exc))
        # Unknown lock state reads locked (fail-closed),
        # never unlocked.
        locked = True
        try:
            fg = self.gui.GetForegroundWindow()
            if isinstance(fg, int) and not isinstance(fg, bool) \
                    and fg >= 0:
                locked = fg == 0
            else:
                errors.append("lock state unknown (corrupt "
                              "foreground handle)")
        except Exception as exc:
            errors.append(
                "lock state unknown: " + _exc_note(exc))
        self.last_session_error = "; ".join(errors)
        if errors:
            log.warning("session state partial: %s",
                        self.last_session_error)
        battery_percent, on_battery = _battery(self.ctypes)
        return SessionState(locked=locked, idle_seconds=idle,
                            on_battery=on_battery,
                            battery_percent=battery_percent)

    def move(self, hwnd: int, rect: tuple) -> str:
        from friday.windows.win32 import _validate_hwnd, \
            validate_rect
        hwnd = _validate_hwnd(hwnd)
        rect = validate_rect(rect)
        x, y, x2, y2 = rect
        # SWP_NOZORDER | SWP_NOACTIVATE: never steal focus to move.
        ok = self.gui.SetWindowPos(hwnd, 0, x, y, x2 - x, y2 - y,
                                   0x0004 | 0x0010)
        if not _win_bool(ok):
            raise SurfaceUnavailable(
                f"SetWindowPos refused for {hwnd} (elevated/UIPI?)")
        readback = tuple(self.gui.GetWindowRect(hwnd))
        if tuple(readback) != tuple(rect):
            self.last_move_error = (
                f"window move read-back {readback} != "
                f"requested {tuple(rect)}")
            raise SurfaceUnavailable(
                "window move read-back mismatch; outcome "
                "unknown, do not retry blindly")
        self.last_move_error = ""
        return f"window rect read-back: {readback}"


def _is_cloaked(ctypes_mod: Any, hwnd: int) -> bool:
    try:
        value = ctypes.c_int(0)
        # DWMWA_CLOAKED = 14
        result = ctypes_mod.windll.dwmapi.DwmGetWindowAttribute(
            hwnd, 14, ctypes.byref(value), ctypes.sizeof(value))
        if result not in (0, None):
            log.warning(
                "cloaked check failed (HRESULT %s); "
                "treating window as cloaked", result)
            return True
        return value.value != 0
    except Exception as exc:
        # Unknown cloaked state must not read visible/
        # clickable: treat as cloaked (stale surface).
        log.warning("cloaked check failed: %s; treating "
                    "window as cloaked", _exc_note(exc))
        return True


def _monitor_dpi(ctypes_mod: Any, hmon: Any) -> int:
    try:
        dpi_x, dpi_y = ctypes.c_uint(96), ctypes.c_uint(96)
        result = ctypes_mod.windll.shcore.GetDpiForMonitor(
            hmon, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y))
        if result not in (0, None) or not dpi_x.value \
                or not 48 <= dpi_x.value <= 768:
            log.warning(
                "monitor DPI unknown (result %s); "
                "assuming 96", result)
            return 96
        return int(dpi_x.value)
    except Exception as exc:
        log.warning("monitor DPI read failed: %s; "
                    "assuming 96", _exc_note(exc))
        return 96


def _battery(ctypes_mod: Any):
    try:
        class SYSTEM_POWER_STATUS(ctypes.Structure):
            _fields_ = [("ACLineStatus", ctypes.c_ubyte),
                        ("BatteryFlag", ctypes.c_ubyte),
                        ("BatteryLifePercent", ctypes.c_ubyte),
                        ("SystemStatusFlag", ctypes.c_ubyte),
                        ("BatteryLifeTime", ctypes.c_ulong),
                        ("BatteryFullLifeTime", ctypes.c_ulong)]
        status = SYSTEM_POWER_STATUS()
        if ctypes_mod.windll.kernel32.GetSystemPowerStatus(
                ctypes.byref(status)):
            percent = status.BatteryLifePercent
            # ACLineStatus 255 = unknown: on_battery reads
            # True (defer-heavy-work direction), percent
            # stays honestly None.
            return (None if percent == 255 or percent > 100
                    else int(percent),
                    status.ACLineStatus != 1)
    except Exception as exc:
        log.warning("battery read failed: %s",
                    _exc_note(exc))
    return None, True


# ------------------------------------------------------------------ input


# ------------------------------------------------------------------ audio
def _winrt_status_name(status) -> str:
    """AsyncStatus / playback-status enum -> lowercase name.

    winsdk (pywinrt) enums may stringify as their integer value
    (``str(IntEnum)`` is the number on Python 3.12), so checking
    only ``str(status).endswith("playing")`` can silently read a
    playing session as paused.  Prefer ``.name``, then the known
    numeric values, then the string form."""
    name = getattr(status, "name", None)
    if isinstance(name, str) and name:
        return name.lower()
    if isinstance(status, bool):
        return ""
    if isinstance(status, int):
        return {0: "started/closed", 1: "completed/opened",
                2: "canceled/changing", 3: "error/stopped",
                4: "playing", 5: "paused"}.get(status, str(status))
    text = str(status or "").strip().lower()
    return text.rsplit(".", 1)[-1]


async def _await_winrt(operation_factory):
    """Await whatever a winsdk ``*_async()`` call returned.

    The installed winsdk 1.0.0b10 (pywinrt) projection returns an
    ``IAsyncOperation`` object: it is *awaitable* (``await op``
    inside a coroutine works, via its ``__await__`` completed-
    handler bridge) but it is NOT a coroutine, so passing it
    straight to ``asyncio.run`` raises ``ValueError: a coroutine
    was expected, got <_winsdk...IAsyncOperation object>`` --
    the exact PC smoke failure that broke every GSMTC read.
    The factory is therefore called inside this coroutine and
    the operation awaited here.  Operations without ``__await__``
    are bridged through their WinRT ``completed`` handler +
    ``get_results()`` instead.  A plain (non-async) return value
    passes through, so fakes may return results directly."""
    import asyncio
    import inspect
    operation = operation_factory()
    if inspect.isawaitable(operation):
        return await operation
    get_results = getattr(operation, "get_results", None)
    if get_results is None and not hasattr(operation, "completed"):
        return operation
    loop = asyncio.get_running_loop()
    future = loop.create_future()

    def resolve(op):
        if future.done():
            return
        try:
            result = get_results() if get_results is not None \
                else None
        except BaseException as exc:  # WinRT error/cancel surface
            future.set_exception(exc)
        else:
            future.set_result(result)

    def completed(op, _status=None):
        # WinRT may invoke this on a thread-pool thread.
        try:
            loop.call_soon_threadsafe(resolve, op)
        except RuntimeError as exc:
            # Loop already closed (timeout path): the
            # operation may still complete, but nobody is
            # waiting; name it, never claim completion.
            log.debug("WinRT completion after loop close: %s",
                      _exc_note(exc))

    try:
        operation.completed = completed
    except Exception as exc:
        # Handler refused (e.g. operation already terminal in a
        # projection that will not re-invoke): fall through to
        # the status check below; the bounded timeout is the
        # downstream proof if it never completes.
        log.debug("WinRT completed handler refused: %s",
                  _exc_note(exc))
    # Setting Completed on an already-finished operation is not
    # guaranteed to invoke the handler in every projection.
    status = _winrt_status_name(getattr(operation, "status", None))
    if status.split("/")[0] in ("completed", "canceled", "error") \
            and not future.done():
        resolve(operation)
    try:
        return await future
    except asyncio.CancelledError:
        cancel = getattr(operation, "cancel", None)
        if callable(cancel):
            try:
                cancel()
            except Exception as exc:
                log.warning(
                    "WinRT cancel failed: %s; operation may "
                    "still take effect", _exc_note(exc))
        raise


def _run_async(operation_factory, timeout: float = 15.0):
    """Run a winsdk async operation to completion from sync code.

    ``asyncio.run`` explodes when the caller already runs an event
    loop in this thread (panel/voice paths); in that case the
    operation runs on a short-lived thread with its own loop.
    Either way the operation is created and awaited inside that
    loop (see :func:`_await_winrt`), and bounded by ``timeout``
    so a wedged media call fails honestly instead of leaving a
    task stuck in ``running``."""
    import asyncio
    import threading
    # Corrupt timeout must not become an unbounded await.
    if isinstance(timeout, bool) or not isinstance(
            timeout, (int, float)) or timeout <= 0 or (
            isinstance(timeout, float)
            and not math.isfinite(timeout)):
        timeout = 15.0
    timeout = 60.0 if timeout > 60 else float(timeout)

    async def bounded():
        return await asyncio.wait_for(
            _await_winrt(operation_factory), timeout)

    def run_here():
        try:
            return asyncio.run(bounded())
        except (asyncio.TimeoutError, TimeoutError) as exc:
            err = SurfaceUnavailable(
                f"media session call timed out after "
                f"{timeout:g}s")
            err.retryable = False
            raise err from exc

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return run_here()
    box = {}

    def run():
        try:
            box["value"] = run_here()
        except BaseException as exc:  # surfaced to caller below
            box["error"] = exc

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(timeout=timeout + 5.0)
    if thread.is_alive():
        err = SurfaceUnavailable("media session call timed out")
        err.retryable = False
        raise err
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _playback_playing(info) -> bool:
    """GSMTC playback_status -> bool, enum-spelling proof.

    GlobalSystemMediaTransportControlsSessionPlaybackStatus:
    Closed=0, Opened=1, Changing=2, Stopped=3, Playing=4,
    Paused=5."""
    if info is None:
        return False
    status = getattr(info, "playback_status", None)
    if isinstance(status, int) and not isinstance(status, bool):
        return status == 4
    return _winrt_status_name(status) == "playing"


def _playback_type_name(value) -> str:
    """GSMTC MediaPlaybackType -> lowercase name.

    Unknown=0, Music=1, Video=2, Image=3.  A session playing
    an episode/video must not be read as a music track just
    because its title field names one; the type is part of
    the identity evidence when the session exposes it."""
    name = getattr(value, "name", None)
    if isinstance(name, str) and name:
        return name.lower()
    if isinstance(value, bool):
        return ""
    if isinstance(value, int):
        return {0: "unknown", 1: "music", 2: "video",
                3: "image"}.get(value, "")
    text = str(value or "").strip().lower()
    for known in ("music", "video", "image", "unknown"):
        if text.endswith(known):
            return known
    return ""


class PycawAudioBackend:
    """WASAPI endpoint volume (pycaw) + GSMTC media (winsdk)."""

    def __init__(self, endpoint: Any = None, media_manager: Any = None,
                 platform: Optional[str] = None, sleeper=None,
                 media_polls: int = 8, media_poll_s: float = 0.2):
        self._endpoint = endpoint
        # An injected endpoint is the caller's; a self-resolved
        # one is a snapshot of the default device at resolve
        # time and goes stale when the default output changes
        # (headphones in/out, device switch): set+read-back on
        # the stale endpoint agree with each other while the
        # actual system volume never moves (PC smoke
        # 20261224-225419 T03 claimed done, endpoint elsewhere).
        self._endpoint_injected = endpoint is not None
        self._media = media_manager
        self._platform = platform
        self._sleep = sleeper or time.sleep
        # Bounded poll config (poll14): corrupt values cannot
        # crash construction or sleep unboundedly per read-back.
        from friday.polling import bounded_seconds
        try:
            polls = int(media_polls)
        except (TypeError, ValueError, OverflowError):
            polls = 8
        self._media_polls = max(1, min(polls, 100))
        self._media_poll_s = bounded_seconds(
            media_poll_s, default=0.2, maximum=5.0)
        from friday.windows.audio import MediaState
        self.media = MediaState()
        self.last_volume_error = ""
        self.last_media_error = ""
        self.last_timeline_error = ""

    def _ep(self, refresh: bool = False):
        if refresh and not self._endpoint_injected:
            self._endpoint = None
        if self._endpoint is None:
            _require_windows(self._platform)
            pycaw = _import("pycaw.pycaw", "pycaw")
            devices = pycaw.AudioUtilities.GetSpeakers()
            interface = devices.Activate(
                pycaw.IAudioEndpointVolume._iid_, 1, None)
            self._endpoint = interface.QueryInterface(
                pycaw.IAudioEndpointVolume)
        return self._endpoint

    # -- volume (WASAPI, always read back) -------------------------
    def get_volume(self) -> float:
        value = _finite_number(
            self._ep(refresh=True).GetMasterVolumeLevelScalar())
        if value is None or not 0.0 <= value <= 1.0:
            self.last_volume_error = (
                "volume read-back corrupt; level unknown")
            raise SurfaceUnavailable(self.last_volume_error)
        return value

    def is_muted(self) -> bool:
        try:
            muted = self._ep(refresh=True).GetMute()
            if muted is True or (isinstance(muted, int)
                                 and not isinstance(muted, bool)
                                 and muted == 1):
                return True
            if muted is False or (isinstance(muted, int)
                                  and not isinstance(muted, bool)
                                  and muted == 0):
                return False
            raise SurfaceUnavailable("mute state unknown "
                                     "(corrupt read-back)")
        except SurfaceUnavailable:
            raise
        except Exception as exc:
            # Unknown mute state must not read unmuted.
            self.last_volume_error = (
                "mute state unknown: " + _exc_note(exc))
            raise SurfaceUnavailable(
                self.last_volume_error) from exc

    # Absolute-set tolerance: claim only when the settled
    # read-back of the CURRENT default endpoint is this close
    # to the requested level (matches the executor's verify
    # tolerance, well inside any observer's near-target band).
    _VOLUME_TOL = 0.02

    def _settled_volume(self, level: float) -> float:
        """Read-back that has stopped moving (bounded).

        A single immediate read can lie both ways: lagging
        drivers report the old level after a good set, and
        others report the requested level then settle
        elsewhere.  Poll until two consecutive readings agree
        within tolerance of each other (settled, wherever it
        landed) or the bounded budget ends; the last reading
        is the one judged."""
        # Minimum window first: lagging read-back returns a
        # constant old level, so two equal early readings do
        # not prove settling.  Poll the whole window, then
        # extend only while still moving.
        readback = self.get_volume()
        for _ in range(3):
            self._sleep(0.12)
            readback = self.get_volume()
        for _ in range(4):
            self._sleep(0.12)
            nxt = self.get_volume()
            settled = abs(nxt - readback) <= self._VOLUME_TOL
            readback = nxt
            if settled:
                break
        return readback

    def _volume_step_toward(self, level: float,
                            readback: float) -> float:
        """Endpoint step keys (VolumeStepUp/Down) as the
        correction lane when absolute sets do not land
        (quantised/stuck endpoint).  Bounded steps, re-read
        after each, stop within tolerance, on overshoot past
        tolerance, or when steps stop moving the level."""
        ep = self._ep(refresh=True)
        up = getattr(ep, "VolumeStepUp", None)
        down = getattr(ep, "VolumeStepDown", None)
        if not callable(up) or not callable(down):
            return readback
        stalled = 0
        for _ in range(80):
            if abs(readback - level) <= self._VOLUME_TOL + 1e-9:
                break
            step = up if readback < level else down
            try:
                step(None)
            except TypeError:
                step()
            nxt = self.get_volume()
            if abs(nxt - readback) <= 1e-9:
                stalled += 1
                if stalled >= 3:
                    readback = nxt
                    break
            else:
                stalled = 0
            crossed = (readback - level) * (nxt - level) < 0
            readback = nxt
            if crossed and abs(readback - level) \
                    > self._VOLUME_TOL:
                # One step back toward the target, then judge:
                # oscillating around a quantised grid must not
                # burn the whole budget.
                back = down if readback > level else up
                try:
                    back(None)
                except TypeError:
                    back()
                readback = self.get_volume()
                break
        return readback

    def set_volume(self, level: float) -> str:
        _lvl = _finite_number(level)
        if _lvl is None:
            # NaN/string/bool level is refused, never silently
            # turned into mute or full volume.
            raise ValueError("volume level must be a finite number")
        level = max(0.0, min(1.0, _lvl))
        commanded = level
        readback = None
        muted_block = False
        last_error = ""
        attempts = 0
        for attempt in range(4):
            attempts = attempt + 1
            # Fresh default endpoint every attempt: a cached
            # endpoint can be a device that is no longer the
            # system output, where set+read-back agree while
            # the real system volume never moves.
            ep = self._ep(refresh=True)
            try:
                ep.SetMasterVolumeLevelScalar(commanded, None)
            except Exception as exc:
                last_error = ("endpoint set failed: "
                              + _exc_note(exc))
                self.last_volume_error = last_error
                continue
            if level > 0:
                try:
                    ep.SetMute(0, None)
                except Exception as exc:
                    self.last_volume_error = (
                        "unmute failed: " + _exc_note(exc))
            try:
                readback = self._settled_volume(level)
            except SurfaceUnavailable:
                raise
            except Exception as exc:
                last_error = ("volume read-back failed: "
                              + _exc_note(exc))
                self.last_volume_error = last_error
                continue
            muted_block = False
            if level > 0:
                try:
                    muted_block = self.is_muted()
                except SurfaceUnavailable:
                    raise
                except Exception as exc:
                    self.last_volume_error = (
                        "mute read-back failed: "
                        + _exc_note(exc))
                    raise SurfaceUnavailable(
                        self.last_volume_error) from exc
            if abs(readback - level) <= self._VOLUME_TOL + 1e-9 \
                    and not muted_block:
                break
            if muted_block and abs(readback - level) \
                    <= self._VOLUME_TOL:
                continue  # retry the unmute on a fresh endpoint
            # Delta compensation: an endpoint that lands a
            # fixed offset / quantised step away from the
            # commanded level is commanded past the target by
            # the measured error, bounded to 0..1.
            corrected = max(0.0, min(
                1.0, level + (level - readback)))
            if corrected == commanded:
                break
            commanded = corrected
        if readback is not None and not muted_block and \
                abs(readback - level) > self._VOLUME_TOL + 1e-9:
            try:
                readback = self._volume_step_toward(
                    level, readback)
                readback = self._settled_volume(level)
            except Exception as exc:
                last_error = ("volume step correction failed: "
                              + _exc_note(exc))
                self.last_volume_error = last_error
        if readback is None:
            raise SurfaceUnavailable(
                "volume set could not be verified: "
                + (last_error or "no endpoint read-back"))
        if muted_block:
            raise SurfaceUnavailable(
                "volume set but endpoint is still "
                "muted (unmute did not land)")
        if abs(readback - level) > self._VOLUME_TOL + 1e-9:
            raise SurfaceUnavailable(
                f"volume set to {level:.2f} but endpoint "
                f"read-back is {readback:.2f} after bounded "
                "correction; not claiming the requested level"
                + (f" ({last_error})" if last_error else ""))
        return (f"evidence: volume {round(readback * 100)}% "
                f"(endpoint read-back level {readback:.3f}, "
                f"target {level:.2f}, attempts {attempts})")

    def adjust_volume(self, delta: float) -> str:
        number = _finite_number(delta)
        if number is None:
            raise ValueError("volume delta must be a finite number")
        return self.set_volume(self.get_volume() + number)

    def set_mute(self, muted: bool) -> str:
        if not isinstance(muted, bool):
            raise TypeError("muted must be a bool")
        ep = self._ep(refresh=True)
        ep.SetMute(1 if muted else 0, None)
        readback = self.is_muted()
        if readback != muted:
            raise SurfaceUnavailable(
                "mute read-back mismatch; outcome unknown")
        level = round(self.get_volume() * 100)
        return (f"evidence: volume {'muted' if readback else 'unmuted'}"
                f" at {level}% (endpoint read-back)")

    def volume_control(self, action: str, value: str = "") -> str:
        from friday.windows.audio import _parse_number
        if action == "set":
            percent = _parse_number(value, "volume percent") \
                if value != "" else 0.0
            return self.set_volume(percent / 100.0)
        if action in ("up", "down"):
            percent = _parse_number(value, "volume step") \
                if value != "" else 10.0
            if percent < 0:
                raise ValueError("volume step must not be negative")
            step = percent / 100.0
            return self.adjust_volume(
                step if action == "up" else -step)
        if action == "mute":
            return self.set_mute(True)
        if action == "unmute":
            return self.set_mute(False)
        shown = action[:40] if isinstance(action, str) \
            else type(action).__name__
        raise ValueError(f"unknown volume action {shown!r}")

    # -- media transport (GSMTC) ------------------------------------
    def _gsmtc(self):
        if self._media is None:
            try:
                _require_windows(self._platform)
                mod = _import(
                    "winsdk.windows.media.control", "winsdk")
                self._media = _run_async(
                    lambda: mod
                    .GlobalSystemMediaTransportControlsSessionManager
                    .request_async(), timeout=4.0)
            except Exception as exc:
                # No session manager at all: a media key is a
                # safe directional fallback, and the caller may
                # use it.  (A session that exists but refuses /
                # fails verification is NOT marked safe: toggling
                # play/pause blind could invert the state.)
                err = SurfaceUnavailable(
                    "GSMTC session manager unavailable: "
                    + _exc_note(exc))
                err.media_fallback_safe = True
                raise err from exc
        return self._media

    @staticmethod
    def _session_source(session) -> str:
        return str(getattr(
            session, "source_app_user_model_id", "") or "").lower()

    def _session(self, prefer_app: str = ""):
        manager = self._gsmtc()
        prefer = prefer_app.lower()[:200] \
            if isinstance(prefer_app, str) else ""
        self.last_media_error = ""
        sessions = None
        try:
            raw_sessions = manager.get_sessions()
            sessions = list(raw_sessions)[:64] \
                if isinstance(raw_sessions, (list, tuple)) \
                else None
            if sessions is None and raw_sessions is not None:
                self.last_media_error = (
                    "media session enumeration malformed")
        except Exception as exc:
            sessions = None  # enumeration failed; try current
            self.last_media_error = (
                "media session enumeration failed: "
                + _exc_note(exc))
        def playing(session):
            try:
                return _playback_playing(
                    session.get_playback_info())
            except Exception as exc:
                self.last_media_error = (
                    "playback info read failed: "
                    + _exc_note(exc))
                return False

        if prefer and sessions:
            matches = [s for s in sessions
                       if prefer in self._session_source(s)]
            if not matches:
                # Sessions exist but none is the preferred app:
                # do not report/control an unrelated player's
                # track as if it were the target's.
                return None
            # Duplicate sessions for one app happen (helper /
            # stale registrations): the playing one is the
            # live surface, a paused twin is not.
            for session in matches:
                if playing(session):
                    return session
            return matches[0]
        current = None
        try:
            current = manager.get_current_session()
        except Exception as exc:
            current = None
            self.last_media_error = (
                "current media session read failed: "
                + _exc_note(exc))
        if sessions:
            # A playing session outranks a paused "current"
            # one: pausing a player can leave Windows pointing
            # current at another app's paused session, and a
            # generic transport aimed there resumes/pauses the
            # wrong surface while the real track sits untouched
            # (smoke T03 resume).  Callers that mean one exact
            # paused track pass prefer_app for its source.
            for session in sessions:
                if playing(session):
                    return session
        if current is not None:
            source = self._session_source(current)
            if prefer and (not source
                           or prefer not in source):
                # Preferred app not proven on the current
                # session (unknown source included, and
                # enumeration failure does not waive this):
                # never control/report another player.
                return None
            return current
        if sessions:
            return sessions[0]
        if sessions is not None and not self.last_media_error:
            self.last_media_error = "no media session found"
        return None

    def now_playing(self, prefer_app: str = ""):
        session = self._session(prefer_app)
        if session is None:
            from friday.windows.audio import MediaState
            self.media = MediaState()
            if not self.last_media_error:
                self.last_media_error = "no media session found"
            return self.media
        return self._refresh_media(session)

    def media_control(self, action: str,
                      prefer_app: str = "",
                      text: str = "") -> str:
        if action == "now_playing":
            media = self.now_playing(prefer_app)
            if not media.title and not media.source_app:
                err = SurfaceUnavailable(
                    "no media session is playing anything "
                    "right now"
                    + (f" ({self.last_media_error})"
                       if self.last_media_error else ""))
                # A blind media key is only safe when the
                # absence was proven, not when enumeration
                # failed and a session may exist.
                err.media_fallback_safe = (
                    self.last_media_error
                    == "no media session found")
                err.media_no_session = err.media_fallback_safe
                raise err
            return (f"evidence: playback "
                    f"{'playing' if media.playing else 'paused'}: "
                    f"{media.title} by {media.artist} "
                    f"({media.source_app})")
        if action not in ("play", "pause", "next", "previous",
                          "seek_back", "seek_forward", "seek_to"):
            shown = action[:40] if isinstance(action, str) \
                else type(action).__name__
            raise ValueError(f"unknown media action {shown!r}")
        session = self._session(prefer_app)
        if session is None:
            err = SurfaceUnavailable(
                "no media session found; open Spotify (or another "
                "player) and start something first"
                + (f" ({self.last_media_error})"
                   if self.last_media_error else ""))
            err.media_fallback_safe = (
                self.last_media_error
                == "no media session found")
            err.media_no_session = err.media_fallback_safe
            raise err
        before = None
        before_error = ""
        try:
            before = self._refresh_media(session)
        except Exception as exc:
            before = None  # transport may still work; verify after
            before_error = _exc_note(exc)
            self.last_media_error = (
                "pre-transport media read failed: "
                + before_error)
        if action in ("next", "previous") and (
                before is None or not before.title):
            # Without a proven before-identity a landed
            # skip reads unchanged and a caller retry
            # skips again. Refuse before sending.
            err = SurfaceUnavailable(
                f"refusing {action}: current track identity "
                "unknown, a landed skip could not be "
                "verified"
                + (f" ({before_error})" if before_error
                   else ""))
            err.retryable = False
            raise err
        if action in ("seek_back", "seek_forward", "seek_to"):
            return self._media_seek(session, action, text, before)
        if action == "pause" and before is not None and \
                not before.playing:
            # Already paused -- advertisement, episode,
            # video or untitled session alike -- is the
            # requested end state.  Sending TryPause (or a
            # toggle) at it risks restarting playback on
            # players that treat it as play/pause.
            return (f"evidence: playback paused: "
                    f"{before.title} by {before.artist} "
                    "(already in requested state)")

        def landed(media):
            """The session landed something new after a skip:
            different title/artist, or the same song in a
            different release (album changed), or a restart
            (position reset far behind the pre-skip sample).
            Title+artist alone made every same-song version
            poll the full skip budget (~4s a press) before the
            surface could classify it and skip on -- a queue
            of versions then burned the whole command budget
            (smoke T03: 14 skips, still the same song).  Whether
            the landing is a genuinely different track is the
            surface's identity judgement, never this layer's."""
            if before is None or not media.title:
                return False
            if (media.title, media.artist) != (
                    before.title, before.artist):
                return True
            if (getattr(media, "album", "") or "") and \
                    (getattr(before, "album", "") or "") and \
                    media.album != before.album:
                return True
            pos = getattr(media, "position_s", None)
            before_pos = getattr(before, "position_s", None)
            return bool(pos is not None
                        and before_pos is not None
                        and before_pos > 10
                        and pos < min(15.0, before_pos - 5))

        def poll(polls):
            """(verified, refresh_error): bounded read-back.
            ``ok`` from the request is not trusted either way:
            some players return False yet act, True yet do
            nothing."""
            refresh_error = None
            for attempt in range(max(1, polls)):
                try:
                    media = self._refresh_media(session)
                except Exception as exc:
                    return False, exc
                if action == "pause" and not media.playing:
                    return True, None
                if action == "play" and media.playing:
                    return True, None
                if action in ("next", "previous") and \
                        landed(media):
                    return True, None
                if attempt + 1 < polls:
                    self._sleep(self._media_poll_s)
            return False, refresh_error

        fn = {"play": session.try_play_async,
              "pause": session.try_pause_async,
              "next": session.try_skip_next_async,
              "previous": session.try_skip_previous_async}[action]
        try:
            ok = _run_async(fn, timeout=4.0)
        except SurfaceUnavailable:
            raise
        except Exception as exc:
            raise SurfaceUnavailable(
                f"media session {action} failed: "
                + _exc_note(exc)) from exc
        # Identity change can lag seconds on a loaded PC;
        # a short poll raises "unchanged" over a skip that
        # then lands, and callers may skip again past it.  An
        # explicit refusal (ok False) needs only a short
        # grace poll before the toggle fallback below.
        polls = self._media_polls
        if action in ("next", "previous"):
            polls = max(polls, 20)
        elif action == "play":
            polls = max(polls, 12)
        if ok is False and action in ("play", "pause"):
            polls = min(polls, 3)
        verified, refresh_error = poll(polls)
        toggled = False
        toggle_error = ""
        if not verified and refresh_error is None and \
                action in ("play", "pause"):
            # Some players refuse/ignore TryPlay/TryPause on a
            # paused session yet honour the session toggle
            # (the exact resume failure: still paused at
            # 249/266 after TryPlay).  The toggle is safe here
            # only because read-back just proved the state is
            # the opposite of the requested one on this exact
            # session; it is never sent blind.
            toggle = getattr(
                session, "try_toggle_play_pause_async", None)
            media = self.media
            want_playing = action == "play"
            # No title requirement: an untitled video/ad
            # session whose read-back just proved the
            # opposite state on this exact session is as
            # safe to toggle as a titled track.
            if callable(toggle) and \
                    (media.playing is True) != want_playing:
                try:
                    _run_async(toggle, timeout=4.0)
                    toggled = True
                except Exception as exc:
                    toggled = False
                    toggle_error = _exc_note(exc)
                    self.last_media_error = (
                        "session toggle failed: "
                        + toggle_error)
                if toggled:
                    verified, refresh_error = poll(
                        max(polls, 12))
        if refresh_error is not None:
            raise SurfaceUnavailable(
                f"{action} sent to the media session but playback "
                "could not be verified: "
                + _exc_note(refresh_error))
        media = self.media
        state = "playing" if media.playing else "paused"
        if action in ("play", "pause") and not verified:
            want = "playing" if action == "play" else "paused"
            raise SurfaceUnavailable(
                f"{action} sent but playback is still {state}, "
                f"not {want}: {media.title} by {media.artist}"
                + ("" if ok is not False else
                   " (media session also refused the request)")
                + (" (session toggle also tried)"
                   if toggled else "")
                + (f" (session toggle failed: {toggle_error})"
                   if toggle_error else ""))
        if action in ("next", "previous") and not verified:
            # Skip accepted (or refused) and state read back,
            # but nothing landed (end of queue / single track
            # / paused episode): that is a failure of the
            # requested action, never a success with a caveat.
            # Raise with a marker so the surface retries
            # through the app's own transport control / media
            # key and verifies a changed, playing identity
            # before claiming done.
            err = SurfaceUnavailable(
                f"media session {action} did not change the "
                f"track: {media.title} by {media.artist} "
                f"({state}; track unchanged in GSMTC "
                "read-back"
                + ("" if ok is not False else
                   "; media session also refused the request")
                + ")")
            err.media_unchanged = True
            raise err
        note = " (via session toggle)" if toggled else ""
        return (f"evidence: playback {state}: {media.title} "
                f"by {media.artist}{note}")

    def _media_seek(self, session, action: str, text: str,
                    before) -> str:
        """Relative seek via GSMTC playback-position, verified
        by timeline read-back.  No timeline / no seek support
        is an honest failure, never a claimed seek."""
        from friday.windows.audio import _parse_number
        secs = _parse_number(text, "seek seconds")
        # A relative seek is bounded by an hour; an absolute
        # seek-to names a position in long-form content and
        # may legitimately sit past it (the planner accepts
        # timestamps to 36000s, so the backend must too).
        cap = 36000 if action == "seek_to" else 3600
        # Seek-to 0:00 is the start, a real position; only
        # a relative seek of zero moves nothing (crazy108).
        floor = 0 if action == "seek_to" else 1
        if secs < floor or secs > cap:
            raise ValueError(
                f"seek needs {floor}..{cap} seconds")
        pos = _finite_number(getattr(before, "position_s", None)) \
            if before is not None else None
        if action != "seek_to" and (pos is None or pos < 0):
            raise SurfaceUnavailable(
                "media session reports no timeline position; "
                "cannot seek relative to an unknown position")
        dur = _finite_number(getattr(before, "duration_s", None))
        # seek_to is absolute ("seek to one minute"): the target
        # is the named position, verified by the same timeline
        # read-back as a relative seek (fix87).
        target = secs if action == "seek_to" else \
            pos - secs if action == "seek_back" else pos + secs
        raw_target = target
        target = max(0.0, target)
        if dur is not None and dur > 0:
            target = min(target, dur)
        clamped = abs(target - raw_target) > 0.5
        fn = getattr(session,
                     "try_change_playback_position_async", None)
        if not callable(fn):
            raise SurfaceUnavailable(
                "media session does not support seeking")
        from datetime import timedelta as _td
        try:
            _run_async(lambda: fn(_td(seconds=target)),
                       timeout=4.0)
        except SurfaceUnavailable:
            raise
        except Exception as exc:
            raise SurfaceUnavailable(
                "media session seek failed: "
                + _exc_note(exc)) from exc
        media = before
        refresh_error = ""
        for _attempt in range(12):
            try:
                media = self._refresh_media(session)
            except Exception as exc:
                refresh_error = _exc_note(exc)
                self.last_media_error = (
                    "seek read-back failed: "
                    + refresh_error)
                break
            got = _finite_number(
                getattr(media, "position_s", None))
            # Identity is part of the proof: an ad or the
            # next track landing near the target position is
            # not this track seeked.  Keep polling (a break
            # may pass), then fail honestly naming the
            # landing instead of claiming the seek.
            def _identity(state):
                return (
                    " ".join(str(getattr(
                        state, "title", "") or "")
                        .casefold().split()),
                    " ".join(str(getattr(
                        state, "artist", "") or "")
                        .casefold().split()))
            same_identity = before is None or not _identity(
                before)[0] or _identity(media) == _identity(
                    before)
            if got is not None and same_identity and \
                    abs(got - target) <= 3.0:
                state = "playing" if media.playing else "paused"
                return (f"evidence: playback {state}: "
                        f"{media.title} by {media.artist}; "
                        f"position {got:g}s "
                        f"({action} {secs:g}s"
                        + (f", clamped to {target:g}s"
                           if clamped else "") + ")")
            if _attempt + 1 < 12:
                # No sleep after the final read-back (poll14).
                self._sleep(self._media_poll_s)
        got = getattr(media, "position_s", None)
        landed = ""
        if media is not None and before is not None and \
                (getattr(media, "title", "") or "") != \
                (getattr(before, "title", "") or ""):
            landed = (f"; playback is now "
                      f"{media.title!r} by {media.artist!r}, "
                      "not the seeked track")
        raise SurfaceUnavailable(
            f"seek sent but position read-back is {got}, "
            f"not near {target:g}s{landed}"
            + (f" (read-back failed: {refresh_error})"
               if refresh_error else ""))

    def status(self) -> dict:
        out = {"volume": None, "muted": None, "media": None,
               "errors": []}
        try:
            out["volume"] = round(self.get_volume() * 100)
        except Exception as exc:
            out["errors"].append(
                "volume: " + _exc_note(exc))
        try:
            out["muted"] = self.is_muted()
        except Exception as exc:
            out["errors"].append(
                "muted: " + _exc_note(exc))
        try:
            media = self.now_playing()
            out["media"] = {
                "title": media.title, "artist": media.artist,
                "playing": media.playing,
                "source_app": media.source_app,
                "album": getattr(media, "album", ""),
                "playback_type": getattr(
                    media, "playback_type", ""),
                "position_s": media.position_s,
                "duration_s": media.duration_s}
        except Exception as exc:
            out["errors"].append(
                "media: " + _exc_note(exc))
        if self.last_media_error and \
                self.last_media_error != "no media session found":
            out["errors"].append(
                "media session: " + self.last_media_error)
        return out

    def _refresh_media(self, session: Any):
        """Read title/artist/status from a GSMTC session.

        Failures raise instead of being swallowed: silently
        keeping the previous (empty) state is what turned the
        winsdk awaiting bug into a misleading "no playback
        reported" during Spotify verification."""
        from friday.windows.audio import MediaState
        try:
            props = _run_async(
                session.try_get_media_properties_async,
                timeout=3.0)
            info = session.get_playback_info()
        except SurfaceUnavailable:
            raise
        except Exception as exc:
            raise SurfaceUnavailable(
                "GSMTC media properties unavailable: "
                + _exc_note(exc)) from exc
        position_s, duration_s = self._timeline_seconds(session)

        def prop(*names):
            for name in names:
                value = getattr(props, name, None) \
                    if props else None
                if isinstance(value, str) and value:
                    return _clean_text(value)
            return ""

        genres = ()
        raw_genres = getattr(props, "genres", None) \
            if props else None
        if isinstance(raw_genres, (list, tuple)):
            genres = tuple(_clean_text(g, 80)
                           for g in list(raw_genres)[:20]
                           if isinstance(g, str))
        elif isinstance(raw_genres, str) and raw_genres:
            genres = (_clean_text(raw_genres, 80),)
        self.media = MediaState(
            title=prop("title"),
            artist=prop("artist"),
            playing=_playback_playing(info),
            source_app=_clean_text(
                getattr(session, "source_app_user_model_id", ""),
                200),
            position_s=position_s, duration_s=duration_s,
            album=prop("album_title", "album"),
            album_artist=prop("album_artist"),
            subtitle=prop("subtitle"),
            playback_type=_playback_type_name(
                getattr(props, "playback_type", None)
                if props else None),
            genres=genres)
        return self.media

    def _timeline_seconds(self, session):
        """(position_s, duration_s) from the GSMTC timeline, or
        (None, None) when the session reports none.  Best-effort
        only: a player without a timeline still yields title /
        artist / playing, and position stays honestly unknown
        rather than a fabricated zero.  Ad handling needs the
        remaining length to bound its wait, and playback
        verification needs position to prove advancing."""
        def seconds(value):
            if value is None or isinstance(value, bool):
                return None
            total = getattr(value, "total_seconds", None)
            try:
                raw = total() if callable(total) else value
            except Exception as exc:
                self.last_timeline_error = (
                    "timeline value unreadable: "
                    + _exc_note(exc))
                return None
            number = _finite_number(raw)
            if number is None or number < 0 or number > 86400 * 7:
                if raw is not None:
                    self.last_timeline_error = (
                        "timeline value corrupt; position unknown")
                return None
            return number

        try:
            timeline = session.get_timeline_properties()
        except Exception as exc:
            self.last_timeline_error = (
                "timeline read failed: " + _exc_note(exc))
            return None, None
        if timeline is None:
            return None, None
        position = seconds(getattr(timeline, "position", None))
        start = seconds(getattr(timeline, "start_time", None))
        end = seconds(getattr(timeline, "end_time", None))
        duration = None
        if end is not None:
            duration = end - (start or 0.0)
            if duration <= 0:
                duration = None
        if duration is not None and duration > 86400:
            duration = None
        return position, duration


# ------------------------------------------------------------------ capture
def bitblt_capture(region: tuple = (), *, gui: Any = None,
                   ui: Any = None, platform: Optional[str] = None,
                   out_path: Optional[str] = None):
    """PrintWindow/BitBlt capture to a PNG via pywin32 + PIL.
    Protected content comes back black and is reported, not fixed."""
    if gui is None:
        _require_windows(platform)
        gui = _import("win32gui", "pywin32==312")
        ui = _import("win32ui", "pywin32==312")
    from friday.windows.capture import Frame, validate_region
    region = validate_region(region)
    hwnd = gui.GetDesktopWindow()
    rect = gui.GetWindowRect(hwnd)
    if not isinstance(rect, (tuple, list)) or len(rect) != 4 \
            or any(isinstance(v, bool) or not isinstance(v, int)
                   for v in rect):
        raise SurfaceUnavailable(
            "desktop rect corrupt; capture refused")
    left, top, right, bottom = rect
    if region:
        left, top, width, height = region
        right, bottom = left + width, top + height
    width, height = right - left, bottom - top
    if width <= 0 or height <= 0 or width > 32768 \
            or height > 32768:
        raise SurfaceUnavailable(
            "capture size out of bounds; refused")
    hwnd_dc = gui.GetWindowDC(hwnd)
    src_dc = mem_dc = bitmap = None
    try:
        src_dc = ui.CreateDCFromHandle(hwnd_dc)
        mem_dc = src_dc.CreateCompatibleDC()
        bitmap = ui.CreateBitmap()
        bitmap.CreateCompatibleBitmap(src_dc, width, height)
        mem_dc.SelectObject(bitmap)
        ok = mem_dc.BitBlt((0, 0), (width, height), src_dc,
                           (left, top), 0x00CC0020)  # SRCCOPY
        if not _win_bool(ok):
            raise SurfaceUnavailable(
                "BitBlt failed (secure desktop?)")
        if out_path:
            path = out_path
        else:
            import tempfile as _tempfile
            fd, path = _tempfile.mkstemp(
                prefix="jarvis-capture-", suffix=".png")
            os.close(fd)
        bitmap.SaveBitmapFile(mem_dc, path)
        try:
            from PIL import Image
            with Image.open(path) as image:
                max_luma = _finite_number(
                    image.convert("L").getextrema()[1])
                if max_luma is None or max_luma > 255:
                    raise SurfaceUnavailable(
                        "BitBlt frame luma corrupt")
        except Exception as exc:
            # Unmeasured luma cannot distinguish a real
            # frame from a black/protected one; refuse so
            # the capture ladder falls through instead of
            # accepting an unverified screenshot.
            raise SurfaceUnavailable(
                "BitBlt frame luma unmeasured: "
                + _exc_note(exc)) from exc
        return Frame(width=width, height=height,
                     source="bitblt",
                     region=(left, top, width, height),
                     max_luma=max_luma)
    finally:
        for label, cleanup in (
                ("mem DC", lambda: mem_dc.DeleteDC()
                 if mem_dc is not None else None),
                ("src DC", lambda: src_dc.DeleteDC()
                 if src_dc is not None else None),
                ("window DC",
                 lambda: gui.ReleaseDC(hwnd, hwnd_dc)),
                ("bitmap",
                 lambda: gui.DeleteObject(bitmap.GetHandle())
                 if bitmap is not None else None)):
            try:
                cleanup()
            except Exception as exc:
                log.warning("BitBlt %s cleanup failed: %s",
                            label, _exc_note(exc))


# ------------------------------------------------------------------ system
_SHELL_FOLDER_ARGS = frozenset({
    "shell:MyComputerFolder", "shell:Home", "shell:Personal",
    "shell:Desktop", "shell:Downloads", "shell:Documents",
    "shell:Pictures", "shell:Music", "shell:Videos",
})


def shell_launch(target: str, *, platform: Optional[str] = None,
                 shell_execute: Optional[Callable] = None,
                 approved_target: Optional[str] = None,
                 argument: str = "") -> str:
    """ShellExecuteW behind the launch allowlist (see
    friday.windows.shell.validate_launch_target): https, known
    ms-settings pages, app ids, known folders, documents.
    Executables need exact approval naming the resolved path
    (app resolution supplies it for discovered installs);
    UNC/ADS/arbitrary protocols are refused at this layer.

    ``argument`` is a single validated parameter (an http/https
    URL for a browser app, or a local folder path for Explorer);
    it is never a free-form command line."""
    from friday.windows.shell import validate_launch_target
    target = validate_launch_target(
        target, approved_target=approved_target)
    params = None
    if argument:
        if not isinstance(argument, str) or len(argument) > 4096:
            raise SurfaceUnavailable(
                "launch argument must be bounded text")
        argument = argument.strip()
        import re as _re_arg
        _profile_arg = _re_arg.fullmatch(
            r"--profile-directory=(Default|Profile \d+)",
            argument)
        if _profile_arg:
            # The one validated Chrome switch: exact profile
            # directory shape, real Chrome target only.  The
            # surface already checked it against the
            # configured/primary profile lane.
            base = str(target).replace("\\", "/") \
                .rstrip("/").split("/")[-1].lower()
            if base not in ("chrome", "chrome.exe",
                            "google chrome", "google-chrome",
                            "google-chrome-stable"):
                from friday.windows.shell import _shown_target
                raise SurfaceUnavailable(
                    "profile-directory argument refused for "
                    f"non-Chrome target {_shown_target(target)!r}")
            directory = _profile_arg.group(1)
            params = (f'--profile-directory="{directory}"'
                      if " " in directory
                      else f"--profile-directory={directory}")
        elif argument in _SHELL_FOLDER_ARGS:
            # explorer.exe shell:MyComputerFolder -- the explicit
            # folder argument that makes the already-running shell
            # open a new File Explorer window (bare explorer.exe
            # may open nothing).  Exact allowlist, no free-form
            # shell: target from a plan.
            params = argument
        elif argument.lower().startswith(("http://", "https://")):
            from friday.human.surfaces import ssrf_refusal
            refusal = ssrf_refusal(argument)
            if refusal:
                from friday.secrets_text import redact
                raise SurfaceUnavailable(redact(str(refusal))[:300])
            params = argument
        elif "\\" in argument or "/" in argument:
            # Local folder/document path parameter (Explorer).
            validate_launch_target(argument)
            params = f'"{argument}"' if " " in argument else argument
        else:
            raise SurfaceUnavailable(
                "refusing launch argument that is not a URL or "
                "local path")
    if shell_execute is None:
        _require_windows(platform)
        api = _import("win32api", "pywin32==312")
        shell_execute = api.ShellExecute
    result = shell_execute(0, "open", target, params, None, 1)
    from friday.windows.shell import _shown_target
    if isinstance(result, bool) or not isinstance(result, int) \
            or result <= 32:
        code = result if isinstance(result, int) \
            and not isinstance(result, bool) else "unknown"
        exc = SurfaceUnavailable(
            f"ShellExecute refused {_shown_target(target)!r} "
            f"(code {code}); the app may not be installed")
        exc.retryable = False
        raise exc
    return f"ShellExecute opened {_shown_target(target)}"


def _virtual_desktop_interface(comtypes_client: Any):
    """comtypes interface class for IVirtualDesktopManager with
    exactly the three documented methods, IID-bound."""
    from comtypes import GUID, IUnknown, COMMETHOD
    from ctypes import HRESULT, c_void_p

    class IVirtualDesktopManager(IUnknown):
        _iid_ = GUID(VirtualDesktopComBackend.IID)
        _methods_ = [
            COMMETHOD([], HRESULT, "IsWindowOnCurrentVirtualDesktop",
                      (["in"], c_void_p, "topLevelWindow"),
                      (["out"], c_void_p, "onCurrentDesktop")),
            COMMETHOD([], HRESULT, "GetWindowDesktopId",
                      (["in"], c_void_p, "topLevelWindow"),
                      (["out"], c_void_p, "desktopId")),
            COMMETHOD([], HRESULT, "MoveWindowToDesktop",
                      (["in"], c_void_p, "topLevelWindow"),
                      (["in"], c_void_p, "desktopId")),
        ]
    return IVirtualDesktopManager


class VirtualDesktopComBackend:
    """Documented IVirtualDesktopManager via comtypes.

    CLSID_VirtualDesktopManager {AA509086-5CA9-4C25-8F95-589D3C07B48A},
    IID {A5CD92FF-29BE-454C-8D04-D82879FB3F1B}: exactly the three
    documented methods, nothing undocumented."""

    CLSID = "{AA509086-5CA9-4C25-8F95-589D3C07B48A}"
    IID = "{A5CD92FF-29BE-454C-8D04-D82879FB3F1B}"

    def __init__(self, manager: Any = None, platform=None):
        self._manager = manager
        self._platform = platform

    def _mgr(self):
        if self._manager is None:
            _require_windows(self._platform)
            comtypes = _import("comtypes.client", "comtypes==1.5")
            # Request the documented IVirtualDesktopManager
            # interface explicitly by IID, not just the CLSID.
            # PC-only to prove; Task View placement is not claimed
            # until verified on the laptop.
            interface = _virtual_desktop_interface(comtypes)
            self._manager = comtypes.CreateObject(
                self.CLSID, interface=interface)
        return self._manager

    def get_window_desktop_id(self, hwnd: int) -> str:
        value = self._mgr().GetWindowDesktopId(hwnd)
        return _clean_text(value, 200) if isinstance(value, str) \
            else ""

    def move_window_to_desktop(self, hwnd: int, guid: str) -> bool:
        if not isinstance(guid, str) or not guid.strip() \
                or len(guid) > 200:
            return False
        self._mgr().MoveWindowToDesktop(hwnd, guid)
        return self.get_window_desktop_id(hwnd) == guid

    def is_window_on_current_desktop(self, hwnd: int) -> bool:
        return _win_bool(
            self._mgr().IsWindowOnCurrentVirtualDesktop(hwnd))
