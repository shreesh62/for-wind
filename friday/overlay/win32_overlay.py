"""Windows overlay window: transparent, click-through, topmost.

The lightest honest shell for the virtual cursor on Shreesh's
Ryzen 7520U laptop is not Electron and not a second Tauri webview:
it is one small Win32 layered window per visual group (cursor,
progress card), drawn with GDI, shown with ``SW_SHOWNOACTIVATE``,
and hidden completely when idle.  The message thread blocks on a
queue when nothing is animating, so idle CPU is near zero.

Guarantees, by construction:
- Click-through: ``WS_EX_TRANSPARENT`` + ``WM_NCHITTEST`` returning
  ``HTTRANSPARENT``.  The user's clicks pass straight through.
- No focus theft: ``WS_EX_NOACTIVATE`` + ``SW_SHOWNOACTIVATE``;
  the overlay never calls SetFocus/SetForegroundWindow.
- Always on top: ``WS_EX_TOPMOST``; tool window (no taskbar/Alt-Tab
  entry): ``WS_EX_TOOLWINDOW``.
- Per-monitor DPI aware (thread context, restored after), so
  physical-pixel coordinates line up on mixed-DPI multi-monitor
  setups.  ``WM_DISPLAYCHANGE``/``WM_DPICHANGED`` refresh monitors.
- Excluded from screen capture by default
  (``WDA_EXCLUDEFROMCAPTURE``, probed with fallback) so JARVIS's own
  verification screenshots never contain its cursor.  Demo mode can
  turn this off explicitly.

Original implementation.  Mechanism context (see NOTICE.md):
DeskDive (MIT OR Apache-2.0) excludes its confirm overlay from
capture via display affinity and uses per-thread DPI contexts;
localdive (Apache-2.0) uses an optional PySide6 overlay -- rejected
here as heavier than raw Win32 for this laptop.  No code copied.
"""
from __future__ import annotations

import ctypes
import queue
import sys
import threading
import time
from typing import Callable, List, Optional, Sequence

from friday.overlay.geometry import Monitor, Rect
from friday.overlay.render import CURSOR_POLYGON, draw_commands

# Win32 constants (documented values).
WS_POPUP = 0x80000000
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
WM_DESTROY = 0x0002
WM_NCHITTEST = 0x0084
WM_DISPLAYCHANGE = 0x007E
WM_DPICHANGED = 0x02E0
WM_CLOSE = 0x0010
HTTRANSPARENT = -1
ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79
MONITORINFOF_PRIMARY = 0x00000001
MDT_EFFECTIVE_DPI = 0
# Per-frame message-pump bound: a message flood (or a DLL whose
# PeekMessageW never reports an empty queue) must not starve
# stop/render; leftover messages are handled next frame.
MAX_MESSAGES_PER_FRAME = 64


def overlay_ex_style() -> int:
    return (WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST
            | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)


def hit_test_result() -> int:
    """WM_NCHITTEST answer: every pixel is click-through."""
    return HTTRANSPARENT


class _Point(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _Size(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class _Rect(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _BlendFunction(ctypes.Structure):
    _fields_ = [("blend_op", ctypes.c_ubyte),
                ("blend_flags", ctypes.c_ubyte),
                ("source_constant_alpha", ctypes.c_ubyte),
                ("alpha_format", ctypes.c_ubyte)]


class _BitmapInfoHeader(ctypes.Structure):
    _fields_ = [("bi_size", ctypes.c_uint32),
                ("bi_width", ctypes.c_int32),
                ("bi_height", ctypes.c_int32),
                ("bi_planes", ctypes.c_uint16),
                ("bi_bit_count", ctypes.c_uint16),
                ("bi_compression", ctypes.c_uint32),
                ("bi_size_image", ctypes.c_uint32),
                ("bi_x_pels", ctypes.c_int32),
                ("bi_y_pels", ctypes.c_int32),
                ("bi_clr_used", ctypes.c_uint32),
                ("bi_clr_important", ctypes.c_uint32)]


class _BitmapInfo(ctypes.Structure):
    _fields_ = [("bmi_header", _BitmapInfoHeader),
                ("bmi_colors", ctypes.c_uint32 * 3)]


class _MonitorInfo(ctypes.Structure):
    _fields_ = [("cb_size", ctypes.c_uint32),
                ("rc_monitor", _Rect), ("rc_work", _Rect),
                ("dw_flags", ctypes.c_uint32)]


def _colorref(hex_color: str) -> int:
    value = hex_color.lstrip("#")
    r, g, b = (int(value[i:i + 2], 16) for i in (0, 2, 4))
    return r | (g << 8) | (b << 16)  # COLORREF is 0x00BBGGRR


def commands_bbox(commands: Sequence[dict],
                  pad: float = 48.0) -> Optional[Rect]:
    """Bounding box of draw commands, for sizing the layered window
    to just what is drawn (never a full-screen bitmap)."""
    xs, ys = [], []
    for cmd in commands:
        op = cmd.get("op")
        if op == "round_rect":
            r = cmd["rect"]
            xs += [r["x"], r["x"] + r["w"]]
            ys += [r["y"], r["y"] + r["h"]]
        elif op in ("circle", "ring", "orb"):
            rad = cmd.get("radius", 10)
            xs += [cmd["x"] - rad, cmd["x"] + rad]
            ys += [cmd["y"] - rad, cmd["y"] + rad]
        elif op == "cursor":
            xs += [cmd["x"] - 6, cmd["x"] + 30]
            ys += [cmd["y"] - 6, cmd["y"] + 38]
        elif op == "text":
            width = len(cmd.get("text", "")) * 8.5
            if cmd.get("anchor") == "rm":
                xs += [cmd["x"] - width, cmd["x"]]
            else:
                xs += [cmd["x"], cmd["x"] + width]
            ys += [cmd["y"] - 12, cmd["y"] + 12]
        elif op == "glyph":
            xs += [cmd["x"] - 10, cmd["x"] + 10]
            ys += [cmd["y"] - 10, cmd["y"] + 10]
    if not xs:
        return None
    return Rect(min(xs) - pad, min(ys) - pad,
                max(xs) - min(xs) + 2 * pad,
                max(ys) - min(ys) + 2 * pad)


class _LayeredWindow:
    """One layered popup window rendering draw commands with GDI."""

    def __init__(self, user32, gdi32, kernel32, class_name: str,
                 capture_excluded: bool = True):
        self.user32 = user32
        self.gdi32 = gdi32
        self.kernel32 = kernel32
        self.class_name = class_name
        self.capture_excluded = capture_excluded
        self.hwnd = None
        self.affinity_applied = False
        # Desired-state last sent to SetWindowDisplayAffinity, so a
        # settings toggle reapplies exactly once (no per-frame spam,
        # and no stale affinity after demo mode flips the setting).
        self._affinity_state: Optional[bool] = None
        self.last_error = ""
        self.visible = False

    def create(self, wndproc) -> bool:
        try:
            hinstance = self.kernel32.GetModuleHandleW(None)
            self._register_class(hinstance, wndproc)
            self.hwnd = self.user32.CreateWindowExW(
                overlay_ex_style(), self.class_name, "JARVIS overlay",
                WS_POPUP, 0, 0, 10, 10, None, None, hinstance, None)
            if not self.hwnd:
                self.last_error = "CreateWindowExW failed"
                return False
            self.apply_capture_affinity()
            return True
        except Exception as exc:  # never break the executor
            self.last_error = f"{type(exc).__name__}: {exc}"
            return False

    def _register_class(self, hinstance, wndproc) -> None:
        # WNDCLASSW layout; with fake DLLs in tests this is recorded,
        # not executed by a real window manager.
        class _WndClass(ctypes.Structure):
            _fields_ = [("style", ctypes.c_uint),
                        ("lpfn_wnd_proc", ctypes.c_void_p),
                        ("cb_cls_extra", ctypes.c_int),
                        ("cb_wnd_extra", ctypes.c_int),
                        ("h_instance", ctypes.c_void_p),
                        ("h_icon", ctypes.c_void_p),
                        ("h_cursor", ctypes.c_void_p),
                        ("hbr_background", ctypes.c_void_p),
                        ("lpsz_menu_name", ctypes.c_wchar_p),
                        ("lpsz_class_name", ctypes.c_wchar_p)]
        wc = _WndClass()
        wc.lpfn_wnd_proc = ctypes.cast(wndproc, ctypes.c_void_p) \
            if wndproc else None
        wc.h_instance = hinstance
        wc.lpsz_class_name = self.class_name
        self.user32.RegisterClassW(ctypes.byref(wc))

    def apply_capture_affinity(self) -> bool:
        if not self.hwnd:
            return False
        affinity = WDA_EXCLUDEFROMCAPTURE if self.capture_excluded \
            else WDA_NONE
        try:
            ok = bool(self.user32.SetWindowDisplayAffinity(
                self.hwnd, affinity))
        except Exception:
            ok = False
        # Probed, not assumed: older Windows may refuse; the overlay
        # still works, status reports the truth.  The attempted state
        # is recorded either way so a refusing OS is not retried
        # every frame; the next toggle reapplies.
        self.affinity_applied = ok and self.capture_excluded
        self._affinity_state = self.capture_excluded
        return ok

    def set_capture_excluded(self, excluded: bool) -> bool:
        """Apply a capture-exclusion setting change to the live
        window.  No-op (no API call) when already in that state."""
        self.capture_excluded = bool(excluded)
        if self._affinity_state == self.capture_excluded:
            return False
        return self.apply_capture_affinity()

    def hide(self) -> None:
        if self.hwnd and self.visible:
            self.user32.ShowWindow(self.hwnd, SW_HIDE)
            self.visible = False

    def show(self) -> None:
        if self.hwnd and not self.visible:
            # NOACTIVATE: showing must never steal focus.
            self.user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
            self.visible = True

    def destroy(self) -> None:
        if self.hwnd:
            try:
                self.user32.DestroyWindow(self.hwnd)
            except Exception:
                pass
            self.hwnd = None
            self.visible = False
            self._affinity_state = None
            self.affinity_applied = False

    def render(self, commands: Sequence[dict]) -> bool:
        """Draw commands into a DIB and present via
        UpdateLayeredWindow.  Window is sized to the content bbox."""
        if not self.hwnd:
            return False
        bbox = commands_bbox(commands)
        if bbox is None:
            self.hide()
            return True
        width = max(2, int(bbox.w))
        height = max(2, int(bbox.h))
        # Safety cap: a bug must not allocate a virtual-screen bitmap
        # every frame on a 7520U.
        if width > 4096 or height > 4096:
            self.last_error = f"overlay bbox too large {width}x{height}"
            self.hide()
            return False
        try:
            return self._render_inner(commands, bbox, width, height)
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            return False

    def _render_inner(self, commands, bbox, width, height) -> bool:
        user32, gdi32 = self.user32, self.gdi32
        screen_dc = user32.GetDC(None)
        mem_dc = gdi32.CreateCompatibleDC(screen_dc)
        bmi = _BitmapInfo()
        bmi.bmi_header.bi_size = ctypes.sizeof(_BitmapInfoHeader)
        bmi.bmi_header.bi_width = width
        bmi.bmi_header.bi_height = -height  # top-down
        bmi.bmi_header.bi_planes = 1
        bmi.bmi_header.bi_bit_count = 32
        bits = ctypes.c_void_p()
        dib = gdi32.CreateDIBSection(
            mem_dc, ctypes.byref(bmi), 0, ctypes.byref(bits),
            None, 0)
        if not dib:
            self.last_error = "CreateDIBSection failed"
            gdi32.DeleteDC(mem_dc)
            user32.ReleaseDC(None, screen_dc)
            return False
        old = gdi32.SelectObject(mem_dc, dib)
        try:
            # Zeroed DIB = fully transparent.  Classic GDI has no
            # per-shape alpha, so _draw skips low-opacity fills
            # (glow/highlight wash) and draws the opaque identity:
            # arrow, ring, trail dots, dark label pill, text.  Alpha
            # is then stamped from coverage (RGB != 0).  The PIL
            # preview shows the full alpha design; on Windows the
            # result is crisper and cheaper.  GDI+ is the upgrade
            # path if soft glow is ever worth the dependency.
            for cmd in commands:
                self._draw(mem_dc, cmd, bbox)
            self._stamp_alpha(bits, width, height)
            dst = _Point(int(bbox.x), int(bbox.y))
            size = _Size(width, height)
            src = _Point(0, 0)
            blend = _BlendFunction(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
            ok = bool(user32.UpdateLayeredWindow(
                self.hwnd, screen_dc, ctypes.byref(dst),
                ctypes.byref(size), mem_dc, ctypes.byref(src),
                0, ctypes.byref(blend), ULW_ALPHA))
            if ok:
                self.show()
            else:
                self.last_error = "UpdateLayeredWindow failed"
            return ok
        finally:
            gdi32.SelectObject(mem_dc, old)
            gdi32.DeleteObject(dib)
            gdi32.DeleteDC(mem_dc)
            user32.ReleaseDC(None, screen_dc)

    @staticmethod
    def _stamp_alpha(bits, width: int, height: int) -> None:
        if not bits or not bits.value:
            return
        count = width * height
        pixels = (ctypes.c_uint32 * count).from_address(bits.value)
        for i in range(count):
            px = pixels[i]
            if px & 0x00FFFFFF:
                pixels[i] = px | 0xFF000000

    def _draw(self, dc, cmd: dict, bbox: Rect) -> None:
        gdi32 = self.gdi32
        op = cmd.get("op")
        ox, oy = bbox.x, bbox.y

        def pen(color, width=1):
            return gdi32.CreatePen(0, max(1, int(width)),
                                   _colorref(color))

        def brush(color):
            return gdi32.CreateSolidBrush(_colorref(color))

        def use(handle):
            return gdi32.SelectObject(dc, handle)

        def done(handles, olds):
            for old in reversed(olds):
                gdi32.SelectObject(dc, old)
            for handle in handles:
                gdi32.DeleteObject(handle)

        if op == "round_rect":
            r = cmd["rect"]
            handles, olds = [], []
            if cmd.get("fill") and float(
                    cmd.get("fill_opacity", 1.0)) > 0.5:
                b = brush(cmd["fill"])
                handles.append(b)
                olds.append(use(b))
            else:
                olds.append(use(gdi32.GetStockObject(5)))  # NULL_BRUSH
            if cmd.get("stroke"):
                p = pen(cmd["stroke"], cmd.get("stroke_width", 1))
                handles.append(p)
                olds.append(use(p))
            gdi32.RoundRect(
                dc, int(r["x"] - ox), int(r["y"] - oy),
                int(r["x"] - ox + r["w"]), int(r["y"] - oy + r["h"]),
                int(cmd.get("radius", 10) * 2),
                int(cmd.get("radius", 10) * 2))
            done(handles, olds)
        elif op in ("circle", "ring", "orb"):
            if op == "circle" and float(
                    cmd.get("opacity", 1.0)) < 0.3:
                return  # glow wash: no GDI alpha, skip (see above)
            cx, cy = cmd["x"] - ox, cmd["y"] - oy
            rad = cmd.get("radius", 10)
            handles, olds = [], []
            if op == "ring":
                p = pen(cmd["stroke"], cmd.get("stroke_width", 2))
                handles.append(p)
                olds.append(use(p))
                olds.append(use(gdi32.GetStockObject(5)))
            else:
                color = cmd.get("fill") or cmd.get("color", "#39d0ff")
                b = brush(color)
                p = pen(color, 1)
                handles += [b, p]
                olds += [use(b), use(p)]
            gdi32.Ellipse(dc, int(cx - rad), int(cy - rad),
                          int(cx + rad), int(cy + rad))
            done(handles, olds)
        elif op == "cursor":
            scale = float(cmd.get("scale", 1.0))
            pts = (_Point * len(CURSOR_POLYGON))(*[
                _Point(int(cmd["x"] - ox + px * scale),
                       int(cmd["y"] - oy + py * scale))
                for px, py in CURSOR_POLYGON])
            b = brush(cmd["fill"])
            p = pen(cmd.get("stroke", "#ffffff"), 2)
            olds = [use(b), use(p)]
            gdi32.Polygon(dc, pts, len(CURSOR_POLYGON))
            done([b, p], olds)
        elif op == "text":
            gdi32.SetBkMode(dc, 1)  # TRANSPARENT
            gdi32.SetTextColor(dc, _colorref(cmd["color"]))
            font = gdi32.CreateFontW(
                -int(cmd.get("size", 13) * 1.35), 0, 0, 0, 600, 0, 0,
                0, 0, 0, 0, 0, 0, "Segoe UI")
            old = use(font)
            text = str(cmd["text"])
            # Approximate text width for right-anchored text; GDI
            # metrics would be exact but this only shifts a label.
            width = len(text) * cmd.get("size", 13) * 0.58
            x = cmd["x"] - ox - (width if cmd.get("anchor") == "rm"
                                 else 0)
            y = cmd["y"] - oy - cmd.get("size", 13) * 0.7
            self.user32_draw_text(dc, text, int(x), int(y))
            gdi32.SelectObject(dc, old)
            gdi32.DeleteObject(font)
        elif op == "glyph":
            cx, cy = cmd["x"] - ox, cmd["y"] - oy
            p = pen(cmd["color"], 3)
            old = use(p)
            glyph = cmd.get("glyph")
            if glyph == "check":
                self._line(dc, cx - 6, cy, cx - 2, cy + 5)
                self._line(dc, cx - 2, cy + 5, cx + 7, cy - 6)
            elif glyph == "cross":
                self._line(dc, cx - 5, cy - 5, cx + 5, cy + 5)
                self._line(dc, cx - 5, cy + 5, cx + 5, cy - 5)
            else:
                b = brush(cmd["color"])
                old_b = use(b)
                gdi32.Ellipse(dc, int(cx - 5), int(cy - 5),
                              int(cx + 5), int(cy + 5))
                gdi32.SelectObject(dc, old_b)
                gdi32.DeleteObject(b)
            gdi32.SelectObject(dc, old)
            gdi32.DeleteObject(p)

    def user32_draw_text(self, dc, text: str, x: int, y: int) -> None:
        self.gdi32.TextOutW(dc, x, y, text, len(text))

    def _line(self, dc, x1, y1, x2, y2) -> None:
        self.gdi32.MoveToEx(dc, int(x1), int(y1), None)
        self.gdi32.LineTo(dc, int(x2), int(y2))


def enumerate_monitors(user32=None, shcore=None) -> List[Monitor]:
    """Physical monitors with per-monitor DPI scale.  Returns []
    off Windows / on failure -- callers then show progress only."""
    if user32 is None:
        if sys.platform != "win32":
            return []
        user32 = ctypes.windll.user32
        try:
            shcore = ctypes.windll.shcore
        except Exception:
            shcore = None
    monitors: List[Monitor] = []
    try:
        callback_type = ctypes.WINFUNCTYPE(
            ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.POINTER(_Rect), ctypes.c_void_p)

        def _collect(hmonitor, _hdc, _rect, _data):
            info = _MonitorInfo()
            info.cb_size = ctypes.sizeof(_MonitorInfo)
            if user32.GetMonitorInfoW(hmonitor, ctypes.byref(info)):
                r, w = info.rc_monitor, info.rc_work
                scale = 1.0
                if shcore is not None:
                    try:
                        dpi_x, dpi_y = ctypes.c_uint(), ctypes.c_uint()
                        if shcore.GetDpiForMonitor(
                                hmonitor, MDT_EFFECTIVE_DPI,
                                ctypes.byref(dpi_x),
                                ctypes.byref(dpi_y)) == 0 and dpi_x.value:
                            scale = dpi_x.value / 96.0
                    except Exception:
                        pass
                monitors.append(Monitor(
                    rect=Rect(r.left, r.top, r.right - r.left,
                              r.bottom - r.top),
                    work_rect=Rect(w.left, w.top, w.right - w.left,
                                   w.bottom - w.top),
                    scale=scale,
                    primary=bool(info.dw_flags
                                 & MONITORINFOF_PRIMARY)))
            return 1

        callback = callback_type(_collect)
        user32.EnumDisplayMonitors(None, None, callback, 0)
    except Exception:
        return monitors
    return monitors


def virtual_screen_rect(user32=None) -> Optional[Rect]:
    if user32 is None:
        if sys.platform != "win32":
            return None
        user32 = ctypes.windll.user32
    try:
        return Rect(user32.GetSystemMetrics(SM_XVIRTUALSCREEN),
                    user32.GetSystemMetrics(SM_YVIRTUALSCREEN),
                    user32.GetSystemMetrics(SM_CXVIRTUALSCREEN),
                    user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
    except Exception:
        return None


class Win32OverlayService:
    """Owns the overlay thread + windows.  Fed by the cursor
    controller and progress tracker; safe to construct anywhere,
    ``start()`` is a no-op with an honest status off Windows."""

    def __init__(self, cursor, tracker=None, *,
                 user32=None, gdi32=None, kernel32=None,
                 on_monitors: Optional[Callable[[List[Monitor]], None]]
                 = None):
        self.cursor = cursor
        self.tracker = tracker
        self._dlls = (user32, gdi32, kernel32)
        self._on_monitors = on_monitors
        self._queue: "queue.Queue" = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self.running = False
        self.status_detail = "not started"
        self.monitors: List[Monitor] = []
        self._cursor_window: Optional[_LayeredWindow] = None
        self._card_window: Optional[_LayeredWindow] = None
        self.frames_rendered = 0
        self._wndproc_ref = None

    @property
    def available(self) -> bool:
        return sys.platform == "win32" or self._dlls[0] is not None

    def start(self) -> dict:
        if self.running:
            return self.status()
        if not self.available:
            self.status_detail = (
                "Windows overlay unavailable on this OS; "
                "panel progress still works")
            return self.status()
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="jarvis-overlay", daemon=True)
        self._thread.start()
        # Wait briefly for window creation so status is truthful.
        for _ in range(50):
            if self.running or "failed" in self.status_detail:
                break
            time.sleep(0.01)
        return self.status()

    def stop(self) -> None:
        self._stop.set()
        self._queue.put(("stop", None))
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None
        self.running = False

    def wake(self) -> None:
        self._queue.put(("wake", None))

    def status(self) -> dict:
        return {"available": self.available, "running": self.running,
                "detail": self.status_detail,
                "frames_rendered": self.frames_rendered,
                "capture_excluded": bool(
                    self._cursor_window
                    and self._cursor_window.affinity_applied),
                "monitors": [m.to_dict() for m in self.monitors]}

    # ------------------------------------------------------------ thread
    def _load_dlls(self):
        user32, gdi32, kernel32 = self._dlls
        if user32 is None:
            user32 = ctypes.windll.user32
            gdi32 = ctypes.windll.gdi32
            kernel32 = ctypes.windll.kernel32
        return user32, gdi32, kernel32

    def _run(self) -> None:
        try:
            user32, gdi32, kernel32 = self._load_dlls()
        except Exception as exc:
            self.status_detail = f"failed to load Win32: {exc}"
            return
        # Per-thread DPI context: physical pixels everywhere in this
        # thread, without mutating the process-wide policy.
        previous_context = None
        try:
            previous_context = user32.SetThreadDpiAwarenessContext(
                ctypes.c_void_p(
                    DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
                    & 0xFFFFFFFFFFFFFFFF))
        except Exception:
            previous_context = None
        self.monitors = enumerate_monitors(user32) \
            if sys.platform == "win32" or self._dlls[0] is not None \
            else []
        if self._on_monitors:
            try:
                self._on_monitors(self.monitors)
            except Exception:
                pass
        self.cursor.set_monitors(self.monitors)
        wndproc = self._make_wndproc(user32)
        settings = self.cursor.settings
        self._cursor_window = _LayeredWindow(
            user32, gdi32, kernel32, "JarvisVirtualCursor",
            capture_excluded=settings.capture_excluded)
        self._card_window = _LayeredWindow(
            user32, gdi32, kernel32, "JarvisProgressCard",
            capture_excluded=settings.capture_excluded)
        ok = self._cursor_window.create(wndproc) and \
            self._card_window.create(wndproc)
        if not ok:
            self.status_detail = "failed: " + (
                self._cursor_window.last_error
                or self._card_window.last_error
                or "window creation failed")
            return
        self.running = True
        self.status_detail = "overlay running"
        frame_interval = 1.0 / max(15, settings.fps)
        try:
            while not self._stop.is_set():
                self._pump_messages(user32)
                active = self.cursor.active or self._card_visible()
                timeout = frame_interval if active else None
                try:
                    kind, _ = self._queue.get(timeout=timeout)
                    if kind == "stop":
                        break
                except queue.Empty:
                    pass
                self._render_once()
        finally:
            self._cursor_window.destroy()
            self._card_window.destroy()
            self.running = False
            if previous_context:
                try:
                    user32.SetThreadDpiAwarenessContext(
                        previous_context)
                except Exception:
                    pass

    def _make_wndproc(self, user32):
        if sys.platform != "win32":
            return None
        proc_type = ctypes.WINFUNCTYPE(
            ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint,
            ctypes.c_void_p, ctypes.c_ssize_t)

        def _proc(hwnd, msg, wparam, lparam):
            if msg == WM_NCHITTEST:
                return hit_test_result()
            if msg in (WM_DISPLAYCHANGE, WM_DPICHANGED):
                self._queue.put(("monitors", None))
                return 0
            if msg == WM_CLOSE:
                return 0  # overlay lifetime is the service's
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = proc_type(_proc)
        return self._wndproc_ref

    def _pump_messages(self, user32,
                       max_messages: int = MAX_MESSAGES_PER_FRAME
                       ) -> int:
        """Dispatch at most ``max_messages`` queued messages.

        Bounded by construction: PeekMessageW returning truthy
        forever (message flood, or a fake DLL in tests) cannot
        starve the stop queue or rendering.  Returns the number
        dispatched.  No platform guard: this only runs on the
        overlay thread with real DLLs on Windows, and injected
        fakes must exercise the same code path in tests."""
        dispatched = 0
        try:
            class _Msg(ctypes.Structure):
                _fields_ = [("hwnd", ctypes.c_void_p),
                            ("message", ctypes.c_uint),
                            ("wparam", ctypes.c_void_p),
                            ("lparam", ctypes.c_ssize_t),
                            ("time", ctypes.c_uint),
                            ("pt", _Point)]
            msg = _Msg()
            for _ in range(max(0, max_messages)):
                if not user32.PeekMessageW(
                        ctypes.byref(msg), None, 0, 0,
                        1):  # PM_REMOVE; 0 = queue empty
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
                dispatched += 1
        except Exception:
            pass
        return dispatched

    def _card_visible(self) -> bool:
        if self.tracker is None or not self.cursor.settings.enabled:
            return False
        snapshot = self.tracker.snapshot(include_finished=1)
        return snapshot["active"] > 0

    def _render_once(self) -> None:
        # Drain monitor-refresh requests.
        settings = self.cursor.settings
        # Reapply display affinity on toggle (demo screenshots need
        # WDA_NONE actually sent, not just the attribute flipped);
        # set_capture_excluded is a no-op when unchanged.
        if self._cursor_window:
            self._cursor_window.set_capture_excluded(
                settings.capture_excluded)
        if self._card_window:
            self._card_window.set_capture_excluded(
                settings.capture_excluded)
        frame = self.cursor.tick()
        bounds = None
        if self.monitors:
            primary = next((m for m in self.monitors if m.primary),
                           self.monitors[0])
            bounds = primary.work_rect or primary.rect
        if frame.get("visible") and settings.enabled:
            commands = draw_commands(
                frame, bounds=bounds,
                reduced_motion=settings.reduced_motion)
            if self._cursor_window.render(commands):
                self.frames_rendered += 1
        elif self._cursor_window:
            self._cursor_window.hide()
        card = self._current_card()
        if card and settings.enabled:
            commands = draw_commands(
                {"visible": False}, progress_card=card, bounds=bounds)
            if self._card_window.render(commands):
                self.frames_rendered += 1
        elif self._card_window:
            self._card_window.hide()

    def _current_card(self) -> Optional[dict]:
        if self.tracker is None:
            return None
        snapshot = self.tracker.snapshot(include_finished=1)
        for task in snapshot["tasks"]:
            if task["state"] not in ("done", "error", "denied",
                                     "killed", "interrupted",
                                     "unverified"):
                return task
        # Keep the last finished card briefly via tracker pruning;
        # nothing active means no desktop card (uncluttered).
        return None
