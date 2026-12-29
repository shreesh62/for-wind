"""Win32 windows/monitors/DPI/session/power. Lazy pywin32 (PSF).

One coordinate space internally: physical pixels. Per-Monitor V2
DPI awareness declared at startup on Windows. Never yank the
user's foreground window for background work; elevated targets
(UIPI) are detected and routed to the human lane.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Any, List, Optional

from friday.windows.probes import is_windows
from friday.windows.uia import SurfaceUnavailable

_MAX_WINDOWS = 1000
_MAX_MONITORS = 64
_MAX_COORD = 100000


def validate_rect(rect: tuple) -> tuple:
    """(left, top, right, bottom) finite ints, positive size,
    bounded. NaN/negative/huge rects never move a window."""
    if not isinstance(rect, (tuple, list)) or len(rect) != 4:
        raise SurfaceUnavailable(
            "window rect must be (left, top, right, bottom)")
    values = []
    for value in rect:
        if isinstance(value, bool) or not isinstance(value, int):
            raise SurfaceUnavailable(
                "window rect values must be integer pixels")
        values.append(value)
    left, top, right, bottom = values
    if not all(-_MAX_COORD <= v <= _MAX_COORD for v in values) \
            or right <= left or bottom <= top:
        raise SurfaceUnavailable(
            f"window rect out of bounds: {tuple(values)!r}")
    return tuple(values)


def _validate_hwnd(hwnd: int) -> int:
    if isinstance(hwnd, bool) or not isinstance(hwnd, int) \
            or not 0 < hwnd <= 2 ** 63 - 1:
        raise SurfaceUnavailable("invalid window handle")
    return hwnd


@dataclass
class WindowInfo:
    hwnd: int
    title: str = field(repr=False)
    pid: int = 0
    class_name: str = ""
    rect: tuple = ()
    elevated: bool = False
    cloaked: bool = False


@dataclass
class MonitorInfo:
    name: str
    rect: tuple
    work_area: tuple
    dpi: int = 96

    @property
    def scale(self) -> float:
        # Corrupt DPI must not silently scale coordinates by
        # 0/negative/NaN: coordinate safety fails closed.
        if isinstance(self.dpi, bool) or not isinstance(
                self.dpi, int) or not 48 <= self.dpi <= 768:
            raise ValueError(f"invalid monitor DPI: {self.dpi!r}")
        return self.dpi / 96.0

    @staticmethod
    def _coords(x: float, y: float) -> tuple:
        for value in (x, y):
            if isinstance(value, bool) or not isinstance(
                    value, (int, float)) or abs(value) > _MAX_COORD \
                    or (isinstance(value, float)
                        and not math.isfinite(value)):
                raise ValueError("coordinates must be finite "
                                 "bounded numbers")
        return float(x), float(y)

    def logical_to_physical(self, x: float, y: float) -> tuple:
        x, y = self._coords(x, y)
        return (round(x * self.scale), round(y * self.scale))

    def physical_to_logical(self, x: float, y: float) -> tuple:
        x, y = self._coords(x, y)
        return (x / self.scale, y / self.scale)


@dataclass
class SessionState:
    locked: bool = False
    idle_seconds: float = 0.0
    fullscreen_app: bool = False
    focus_assist: bool = False
    on_battery: bool = False
    battery_percent: Optional[int] = None


class Win32Adapter:
    def __init__(self, backend: Any = None):
        self._backend = backend

    def _real(self) -> Any:
        if self._backend is not None:
            return self._backend
        if not is_windows():
            raise SurfaceUnavailable("Win32 requires Windows")
        from friday.windows.real_backends import Pywin32Backend
        self._backend = Pywin32Backend()
        return self._backend

    @staticmethod
    def declare_dpi_awareness() -> str:
        if not is_windows():
            return "not-windows"
        import ctypes
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        result = ctypes.windll.user32.SetProcessDpiAwarenessContext(
            ctypes.c_void_p(-4))
        if result is not True and not (
                isinstance(result, int)
                and not isinstance(result, bool) and result == 1):
            raise SurfaceUnavailable(
                "DPI awareness declaration refused; coordinate "
                "space unverified")
        return "per-monitor-v2"

    def windows(self) -> List[WindowInfo]:
        result = self._real().list_windows()
        if not isinstance(result, (list, tuple)):
            raise SurfaceUnavailable(
                "window enumeration returned malformed result; "
                "absence unproven")
        if len(result) > _MAX_WINDOWS:
            raise SurfaceUnavailable(
                "window enumeration truncated at "
                f"{_MAX_WINDOWS}; absence unproven")
        out = []
        seen_hwnds = set()
        for w in result:
            if not isinstance(w, WindowInfo) \
                    or isinstance(w.hwnd, bool) \
                    or not isinstance(w.hwnd, int) \
                    or not 0 < w.hwnd <= 2 ** 63 - 1 \
                    or not isinstance(w.title, str) \
                    or len(w.title) > 2000:
                raise SurfaceUnavailable(
                    "window enumeration returned malformed entry; "
                    "absence unproven")
            if w.hwnd in seen_hwnds:
                # Duplicate identity: which window a later move
                # hits would be a guess.
                raise SurfaceUnavailable(
                    "window enumeration returned duplicate "
                    "handle; identity ambiguous")
            seen_hwnds.add(w.hwnd)
            # Corrupt flags fail closed in the copy handed out:
            # unknown elevated/cloaked never reads as safe.
            out.append(WindowInfo(
                w.hwnd, w.title,
                w.pid if isinstance(w.pid, int)
                and not isinstance(w.pid, bool)
                and 0 <= w.pid <= 2 ** 31 else 0,
                w.class_name[:200] if isinstance(
                    w.class_name, str) else "",
                tuple(w.rect) if isinstance(w.rect, (tuple, list))
                and len(w.rect) == 4 and all(
                    isinstance(v, int) and not isinstance(v, bool)
                    and abs(v) <= _MAX_COORD for v in w.rect)
                else (),
                elevated=w.elevated is not False,
                cloaked=w.cloaked is not False))
        return out

    def monitors(self) -> List[MonitorInfo]:
        result = self._real().monitors
        if not isinstance(result, (list, tuple)) \
                or not result or len(result) > _MAX_MONITORS:
            raise SurfaceUnavailable(
                "monitor enumeration malformed or truncated; "
                "coordinate space unverified")
        for m in result:
            if not isinstance(m, MonitorInfo) \
                    or not isinstance(m.name, str) \
                    or len(m.name) > 200:
                raise SurfaceUnavailable(
                    "monitor enumeration malformed entry; "
                    "coordinate space unverified")
            # Rects/DPI must be usable before coordinates scale.
            validate_rect(m.rect)
            validate_rect(m.work_area)
            _ = m.scale
        # Copies: caller mutation must not poison the backend's
        # coordinate space (dpi/rect) for the next caller.
        return [MonitorInfo(m.name, tuple(m.rect),
                            tuple(m.work_area), m.dpi)
                for m in result]

    def session(self) -> SessionState:
        result = self._real().session
        if not isinstance(result, SessionState):
            raise SurfaceUnavailable(
                "session read returned malformed result")
        idle = result.idle_seconds
        if isinstance(idle, bool) or not isinstance(
                idle, (int, float)) or idle < 0 or (
                isinstance(idle, float)
                and not math.isfinite(idle)):
            idle = None  # unknown, never zero/idle
        elif idle > 86400 * 365:
            idle = float(86400 * 365)
        battery = result.battery_percent
        if isinstance(battery, bool) or not isinstance(
                battery, int) or not 0 <= battery <= 100:
            battery = None
        # Corrupt flags fail closed (locked/fullscreen/focus/
        # battery unknown is never the permissive reading).
        return SessionState(
            locked=result.locked is not False,
            idle_seconds=idle,
            fullscreen_app=result.fullscreen_app is not False,
            focus_assist=result.focus_assist is not False,
            on_battery=result.on_battery is not False,
            battery_percent=battery)

    def move_window(self, hwnd: int, rect: tuple) -> str:
        rect = validate_rect(rect)
        result = self._real().move(_validate_hwnd(hwnd), rect)
        if not isinstance(result, str) \
                or result.strip() != f"window rect read-back: {rect}":
            # Substring is not read-back: a mismatch report
            # naming the requested rect contains it too. Only
            # the exact verified-evidence shape counts.
            raise SurfaceUnavailable(
                "window move returned no matching read-back "
                "evidence; outcome unknown")
        return result[:500]

    def wait_idle(self, seconds: float, *, poll: float = 0.5,
                  timeout: float = 60.0) -> bool:
        if isinstance(seconds, bool) or not isinstance(
                seconds, (int, float)) or seconds < 0 \
                or seconds > 86400 * 365 or (
                isinstance(seconds, float)
                and not math.isfinite(seconds)):
            raise ValueError("idle seconds must be finite and "
                             "non-negative")
        # Bounded poll: never oversleeps the deadline by a whole
        # poll interval, and non-finite timeout/poll cannot pin
        # the caller (poll14).
        from friday.polling import poll_until

        def _idle():
            value = self.session().idle_seconds
            if isinstance(value, bool) or not isinstance(
                    value, (int, float)) or value < 0 or (
                    isinstance(value, float)
                    and not math.isfinite(value)):
                return False, None  # unknown idle is not idle
            return value >= seconds, None

        outcome = poll_until(
            _idle, timeout_s=timeout, interval_s=poll,
            sleep=lambda s: time.sleep(s))
        return outcome.met is True
