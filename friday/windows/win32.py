"""Win32 windows/monitors/DPI/session/power. Lazy pywin32 (PSF).

One coordinate space internally: physical pixels. Per-Monitor V2
DPI awareness declared at startup on Windows. Never yank the
user's foreground window for background work; elevated targets
(UIPI) are detected and routed to the human lane.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, List, Optional

from friday.windows.probes import is_windows
from friday.windows.uia import SurfaceUnavailable


@dataclass
class WindowInfo:
    hwnd: int
    title: str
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
        return self.dpi / 96.0

    def logical_to_physical(self, x: float, y: float) -> tuple:
        return (round(x * self.scale), round(y * self.scale))

    def physical_to_logical(self, x: float, y: float) -> tuple:
        return (x / self.scale, y / self.scale)


@dataclass
class SessionState:
    locked: bool = False
    idle_seconds: float = 0.0
    fullscreen_app: bool = False
    focus_assist: bool = False
    on_battery: bool = False
    battery_percent: Optional[int] = None


class FakeWin32Backend:
    def __init__(self):
        self.windows: List[WindowInfo] = []
        self.monitors = [MonitorInfo("primary", (0, 0, 1920, 1080),
                                     (0, 0, 1920, 1040), 96)]
        self.session = SessionState()
        self.foreground_hwnd = 0
        self.actions: List[str] = []

    def list_windows(self) -> List[WindowInfo]:
        return list(self.windows)

    def move(self, hwnd: int, rect: tuple) -> str:
        for w in self.windows:
            if w.hwnd == hwnd:
                if w.elevated:
                    raise SurfaceUnavailable(
                        "elevated target (UIPI): human lane")
                w.rect = rect
                self.actions.append(f"move:{hwnd}:{rect}")
                return f"window rect read-back: {w.rect}"
        raise SurfaceUnavailable(f"window {hwnd} gone; re-observe")


class Win32Adapter:
    def __init__(self, backend: Any = None):
        self._backend = backend

    def _real(self) -> Any:
        if self._backend is not None:
            return self._backend
        if not is_windows():
            raise SurfaceUnavailable("Win32 requires Windows")
        try:
            import win32gui  # noqa: F401  lazy pywin32
        except ImportError as exc:
            raise SurfaceUnavailable("pywin32 not installed") from exc
        raise SurfaceUnavailable(
            "real Win32 backend binds on PC install; fake in VM tests")

    @staticmethod
    def declare_dpi_awareness() -> str:
        if not is_windows():
            return "not-windows"
        import ctypes
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        ctypes.windll.user32.SetProcessDpiAwarenessContext(
            ctypes.c_void_p(-4))
        return "per-monitor-v2"

    def windows(self) -> List[WindowInfo]:
        return self._real().list_windows()

    def monitors(self) -> List[MonitorInfo]:
        return list(self._real().monitors)

    def session(self) -> SessionState:
        return self._real().session

    def move_window(self, hwnd: int, rect: tuple) -> str:
        return self._real().move(hwnd, rect)

    def wait_idle(self, seconds: float, *, poll: float = 0.5,
                  timeout: float = 60.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.session().idle_seconds >= seconds:
                return True
            time.sleep(poll)
        return False
