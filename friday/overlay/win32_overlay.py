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
import logging
import math
import queue
import sys
import threading
import time
from typing import Callable, List, Optional, Sequence

from friday.overlay.geometry import Monitor, Rect
from friday.overlay.render import (
    CURSOR_POLYGON, draw_commands, estimate_text_width)
from friday.exc_note import exc_note
from friday.verdict import strict_number as _num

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

log = logging.getLogger("jarvis.overlay")


def _exc_note(exc) -> str:
    return exc_note(exc)


def _win_ok(value) -> bool:
    """Strict Win32 BOOL: only True / nonzero int is success.
    A corrupt "false" string is truthy in Python and must
    never count as a delivered window operation."""
    return value is True or (isinstance(value, int)
                             and not isinstance(value, bool)
                             and value != 0)


def _valid_hwnd(value) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return value > 0
    inner = getattr(value, "value", None)
    return isinstance(inner, int) and not isinstance(inner, bool) \
        and inner > 0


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
    to just what is drawn (never a full-screen bitmap).

    Corrupt command sets are refused (None), never partially
    boxed: a non-dict/unknown/malformed command means the box
    would not cover what is drawn."""
    pad = _num(pad)
    if pad is None or pad < 0 or pad > 512:
        return None
    if not isinstance(commands, (list, tuple)) \
            or len(commands) > 512:
        return None
    xs, ys = [], []
    for cmd in commands:
        if not isinstance(cmd, dict):
            return None
        op = cmd.get("op")
        if op == "round_rect":
            r = cmd.get("rect")
            if not isinstance(r, dict):
                return None
            x, y = _num(r.get("x")), _num(r.get("y"))
            w, h = _num(r.get("w")), _num(r.get("h"))
            if None in (x, y, w, h) or w < 0 or h < 0:
                return None
            xs += [x, x + w]
            ys += [y, y + h]
        elif op in ("circle", "ring", "orb"):
            x, y = _num(cmd.get("x")), _num(cmd.get("y"))
            rad = _num(cmd.get("radius", 10))
            if None in (x, y, rad) or rad < 0:
                return None
            xs += [x - rad, x + rad]
            ys += [y - rad, y + rad]
        elif op in ("cursor", "glyph"):
            x, y = _num(cmd.get("x")), _num(cmd.get("y"))
            if None in (x, y):
                return None
            if op == "cursor":
                xs += [x - 6, x + 30]
                ys += [y - 6, y + 38]
            else:
                xs += [x - 10, x + 10]
                ys += [y - 10, y + 10]
        elif op == "text":
            x, y = _num(cmd.get("x")), _num(cmd.get("y"))
            size = _num(cmd.get("size", 13))
            text = cmd.get("text", "")
            if None in (x, y, size) or size <= 0 \
                    or not isinstance(text, str):
                return None
            width = estimate_text_width(text[:2000], size)
            if cmd.get("max_width") is not None:
                max_width = _num(cmd.get("max_width"))
                if max_width is None or max_width < 0:
                    return None
                if max_width:
                    width = min(width, max_width)
            if cmd.get("anchor") == "rm":
                xs += [x - width, x]
            else:
                xs += [x, x + width]
            ys += [y - 12, y + 12]
        else:
            return None
    if not xs or not all(math.isfinite(v) for v in xs + ys):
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
        self.capture_excluded = capture_excluded is True
        self.hwnd = None
        self.affinity_applied = False
        # Desired-state last sent to SetWindowDisplayAffinity, so a
        # settings toggle reapplies exactly once (no per-frame spam,
        # and no stale affinity after demo mode flips the setting).
        self._affinity_state: Optional[bool] = None
        self.last_error = ""
        self.last_affinity_error = ""
        self.last_destroy_error = ""
        self.visible = False

    def create(self, wndproc) -> bool:
        try:
            hinstance = self.kernel32.GetModuleHandleW(None)
            self._register_class(hinstance, wndproc)
            self.hwnd = self.user32.CreateWindowExW(
                overlay_ex_style(), self.class_name, "JARVIS overlay",
                WS_POPUP, 0, 0, 10, 10, None, None, hinstance, None)
            if not _valid_hwnd(self.hwnd):
                self.hwnd = None
                self.last_error = "CreateWindowExW failed"
                return False
            if not self.apply_capture_affinity():
                # Window exists but may appear in JARVIS's
                # own screenshots; status must say so.
                self.last_error = (
                    "capture affinity not applied: "
                    + (self.last_affinity_error
                       or "SetWindowDisplayAffinity refused"))
            return True
        except Exception as exc:  # never break the executor
            self.last_error = _exc_note(exc)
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
        if not _valid_hwnd(self.hwnd):
            return False
        affinity = WDA_EXCLUDEFROMCAPTURE if self.capture_excluded \
            else WDA_NONE
        try:
            ok = _win_ok(self.user32.SetWindowDisplayAffinity(
                self.hwnd, affinity))
            self.last_affinity_error = (
                "" if ok else
                "SetWindowDisplayAffinity refused")
        except Exception as exc:
            ok = False
            self.last_affinity_error = _exc_note(exc)
        # Probed, not assumed: older Windows may refuse; the overlay
        # still works, status reports the truth.  The attempted state
        # is recorded either way so a refusing OS is not retried
        # every frame; the next toggle reapplies.
        self.affinity_applied = ok and self.capture_excluded
        self._affinity_state = self.capture_excluded
        if not ok:
            log.warning("capture affinity failed: %s",
                        self.last_affinity_error)
        return ok

    def set_capture_excluded(self, excluded: bool) -> bool:
        """Apply a capture-exclusion setting change to the live
        window.  No-op (no API call) when already in that state."""
        self.capture_excluded = excluded is True
        if self._affinity_state == self.capture_excluded:
            return False
        return self.apply_capture_affinity()

    def _read_visible(self):
        """True/False from IsWindowVisible, None if unreadable."""
        if not _valid_hwnd(self.hwnd):
            return None
        try:
            value = self.user32.IsWindowVisible(self.hwnd)
        except Exception as exc:
            self.last_error = "visibility read-back failed: " \
                + _exc_note(exc)
            return None
        if value is True or (isinstance(value, int)
                             and not isinstance(value, bool)
                             and value != 0):
            return True
        if value is False or value == 0 and isinstance(
                value, int) and not isinstance(value, bool):
            return False
        self.last_error = "visibility read-back was not a BOOL"
        return None

    def hide(self) -> bool:
        if not _valid_hwnd(self.hwnd):
            self.visible = False
            return True  # no window: nothing is shown
        was_visible = self.visible is True
        try:
            # ShowWindow returns previous visibility, not success;
            # only the read-back proves the window is hidden. A
            # previous-hidden return while believed visible is
            # contradictory state and fails closed.
            previous = self.user32.ShowWindow(self.hwnd, SW_HIDE)
            if was_visible and not _win_ok(previous):
                self.last_error = "hide failed: ShowWindow refused"
                self.visible = True
                return False
        except Exception as exc:
            self.last_error = "hide failed: " + _exc_note(exc)
            log.warning("%s", self.last_error)
            return False
        visible = self._read_visible()
        if visible is not False:
            if visible is True:
                self.last_error = "hide failed: window still visible"
            self.visible = visible is True
            return False
        self.visible = False
        return True

    def show(self) -> bool:
        if not _valid_hwnd(self.hwnd):
            self.visible = False
            self.last_error = "show failed: no window"
            return False
        was_visible = self.visible is True
        try:
            # NOACTIVATE: showing must never steal focus.
            previous = self.user32.ShowWindow(
                self.hwnd, SW_SHOWNOACTIVATE)
            if was_visible and not _win_ok(previous):
                self.last_error = "show failed: state unknown"
                self.visible = False
                return False
        except Exception as exc:
            self.last_error = "show failed: " + _exc_note(exc)
            log.warning("%s", self.last_error)
            return False
        visible = self._read_visible()
        if visible is not True:
            if visible is False:
                self.last_error = "show failed: window not visible"
            self.visible = False
            return False
        self.visible = True
        return True

    def destroy(self) -> bool:
        if not self.hwnd:
            return True
        error = ""
        for _attempt in range(2):
            try:
                if not _win_ok(self.user32.DestroyWindow(self.hwnd)):
                    error = "DestroyWindow refused"
                    continue
                error = ""
                break
            except Exception as exc:
                error = _exc_note(exc)
        self.last_destroy_error = error
        if error:
            # The topmost window may still exist; do not
            # invent a clean destroy.
            self.last_error = "destroy failed: " + error
            log.warning("%s", self.last_error)
            return False
        self.hwnd = None
        self.visible = False
        self._affinity_state = None
        self.affinity_applied = False
        return True

    def render(self, commands: Sequence[dict]) -> bool:
        """Draw commands into a DIB and present via
        UpdateLayeredWindow.  Window is sized to the content bbox."""
        if not _valid_hwnd(self.hwnd):
            return False
        if not isinstance(commands, (list, tuple)) \
                or len(commands) > 512:
            self.last_error = "draw commands truncated/unknown"
            return False
        if any(not isinstance(c, dict) or c.get("op") not in (
                "round_rect", "circle", "ring", "orb", "cursor",
                "text", "glyph") for c in commands):
            self.last_error = "unknown draw command"
            return False
        commands = list(commands)
        try:
            bbox = commands_bbox(commands)
        except Exception as exc:
            self.last_error = _exc_note(exc)
            return False
        if bbox is None:
            # No drawable content (incl. non-finite): hide and
            # report not-rendered, never success.
            hidden = self.hide()
            return hidden if not commands else False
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
            self.last_error = _exc_note(exc)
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
            ok = _win_ok(user32.UpdateLayeredWindow(
                self.hwnd, screen_dc, ctypes.byref(dst),
                ctypes.byref(size), mem_dc, ctypes.byref(src),
                0, ctypes.byref(blend), ULW_ALPHA))
            if ok:
                if not self.show():
                    ok = False
            else:
                self.last_error = "UpdateLayeredWindow failed"
            return ok
        finally:
            for label, cleanup in (
                    ("restore object",
                     lambda: gdi32.SelectObject(mem_dc, old)),
                    ("delete DIB",
                     lambda: gdi32.DeleteObject(dib)),
                    ("delete mem DC",
                     lambda: gdi32.DeleteDC(mem_dc)),
                    ("release screen DC",
                     lambda: user32.ReleaseDC(
                         None, screen_dc))):
                try:
                    cleanup()
                except Exception as exc:
                    self.last_error = (
                        f"render cleanup {label} failed: "
                        + _exc_note(exc))
                    log.warning("%s", self.last_error)
                    # Cleanup failure is recorded; the presented
                    # frame result above stays the return value
                    # only if it already failed honestly.
                    if ok:
                        ok = False

    @staticmethod
    def _stamp_alpha(bits, width: int, height: int) -> None:
        if not bits or not bits.value:
            return
        count = width * height
        # The cursor window's bbox includes the whole target
        # highlight (an editor window), so this loop is over
        # ~1M pixels: in pure Python it throttled the overlay
        # thread to a few fps and starved frame advance.
        # Vectorise when numpy is present (it is a declared
        # dependency); fall back to the loop otherwise.
        try:
            import numpy as _np
            pixels = _np.ctypeslib.as_array(
                (ctypes.c_uint32 * count).from_address(
                    bits.value))
            covered = (pixels & 0x00FFFFFF) != 0
            pixels[covered] |= 0xFF000000
            return
        except Exception as exc:
            # Pure-Python loop below is the downstream
            # proof path; name why it was taken.
            log.debug("numpy alpha stamp unavailable: %s",
                      _exc_note(exc))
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
                try:
                    gdi32.SelectObject(dc, old)
                except Exception:
                    pass
            for handle in handles:
                try:
                    gdi32.DeleteObject(handle)
                except Exception:
                    pass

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
            try:
                gdi32.RoundRect(
                    dc, int(r["x"] - ox), int(r["y"] - oy),
                    int(r["x"] - ox + r["w"]),
                    int(r["y"] - oy + r["h"]),
                    int(cmd.get("radius", 10) * 2),
                    int(cmd.get("radius", 10) * 2))
            finally:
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
            try:
                gdi32.Ellipse(dc, int(cx - rad), int(cy - rad),
                              int(cx + rad), int(cy + rad))
            finally:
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
            try:
                gdi32.Polygon(dc, pts, len(CURSOR_POLYGON))
            finally:
                done([b, p], olds)
        elif op == "text":
            gdi32.SetBkMode(dc, 1)  # TRANSPARENT
            gdi32.SetTextColor(dc, _colorref(cmd["color"]))
            font = gdi32.CreateFontW(
                -int(cmd.get("size", 13) * 1.25), 0, 0, 0, 600, 0, 0,
                0, 0, 0, 0, 0, 0, "Segoe UI")
            old = use(font)
            text = str(cmd["text"])
            # Real GDI metrics, not the renderer's estimate: the
            # estimate under-measured Segoe semibold and card
            # text ran past the card's right edge on the PC.
            # Ellipsise to the command's max_width with measured
            # widths; right-anchored text starts at x - measured.
            max_width = cmd.get("max_width")
            if max_width:
                text = self._ellipsise_measured(
                    dc, text, float(max_width),
                    float(cmd.get("size", 13)))
            width = self._measure_text(
                dc, text, float(cmd.get("size", 13)))
            x = cmd["x"] - ox - (width if cmd.get("anchor") == "rm"
                                 else 0)
            y = cmd["y"] - oy - cmd.get("size", 13) * 0.7
            try:
                self.user32_draw_text(dc, text, int(x), int(y))
            finally:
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
            elif glyph == "pencil":
                self._line(dc, cx - 6, cy + 6, cx + 5, cy - 5)
                self._line(dc, cx - 7, cy + 7, cx - 3, cy + 7)
            elif glyph == "arrow":
                self._line(dc, cx - 4, cy - 7, cx + 6, cy + 2)
                self._line(dc, cx + 6, cy + 2, cx + 1, cy + 2)
                self._line(dc, cx + 1, cy + 2, cx + 3, cy + 7)
            elif glyph == "hand":
                # Raised hand / stop: palm outline + fingers.
                self._line(dc, cx - 5, cy + 7, cx - 5, cy - 2)
                self._line(dc, cx - 5, cy - 2, cx - 2, cy - 7)
                self._line(dc, cx - 2, cy - 7, cx + 1, cy - 2)
                self._line(dc, cx + 1, cy - 2, cx + 4, cy - 6)
                self._line(dc, cx + 4, cy - 6, cx + 5, cy + 7)
            elif glyph == "scroll":
                self._line(dc, cx, cy - 7, cx, cy + 7)
                self._line(dc, cx - 4, cy - 3, cx, cy - 7)
                self._line(dc, cx + 4, cy - 3, cx, cy - 7)
                self._line(dc, cx - 4, cy + 3, cx, cy + 7)
                self._line(dc, cx + 4, cy + 3, cx, cy + 7)
                self._line(dc, cx - 5, cy, cx + 5, cy)
            elif glyph == "ibeam":
                self._line(dc, cx, cy - 7, cx, cy + 7)
                self._line(dc, cx - 4, cy - 7, cx + 4, cy - 7)
                self._line(dc, cx - 4, cy + 7, cx + 4, cy + 7)
                self._line(dc, cx - 4, cy - 7, cx - 4, cy - 4)
            elif glyph == "hourglass":
                self._line(dc, cx - 5, cy - 7, cx + 5, cy - 7)
                self._line(dc, cx - 5, cy + 7, cx + 5, cy + 7)
                self._line(dc, cx - 5, cy - 7, cx + 5, cy + 7)
                self._line(dc, cx + 5, cy - 7, cx - 5, cy + 7)
                self._line(dc, cx - 5, cy - 7, cx - 5, cy - 4)
                self._line(dc, cx + 5, cy + 7, cx + 5, cy + 4)
                self._line(dc, cx - 2, cy + 4, cx + 2, cy + 4)
            elif glyph == "key":
                self._line(dc, cx - 7, cy - 1, cx - 4, cy - 4)
                self._line(dc, cx - 4, cy - 4, cx - 1, cy - 1)
                self._line(dc, cx - 1, cy - 1, cx - 4, cy + 2)
                self._line(dc, cx - 4, cy + 2, cx - 7, cy - 1)
                self._line(dc, cx - 1, cy - 1, cx + 7, cy - 1)
                self._line(dc, cx + 4, cy - 1, cx + 4, cy + 3)
                self._line(dc, cx + 7, cy - 1, cx + 7, cy + 3)
                self._line(dc, cx + 4, cy + 3, cx + 7, cy + 3)
            else:
                # Unknown glyph: a question-mark-ish hook, never
                # a plain dot that could read as a known phase.
                self._line(dc, cx - 4, cy - 5, cx + 3, cy - 6)
                self._line(dc, cx + 3, cy - 6, cx, cy)
                self._line(dc, cx, cy + 5, cx + 1, cy + 6)
            gdi32.SelectObject(dc, old)
            gdi32.DeleteObject(p)

    def user32_draw_text(self, dc, text: str, x: int, y: int) -> None:
        self.gdi32.TextOutW(dc, x, y, text, len(text))

    def _measure_text(self, dc, text: str, size: float) -> float:
        """Measured GDI advance width; estimate fallback when the
        metrics call is unavailable/implausible (fake DLLs)."""
        try:
            extent = _Size(0, 0)
            ok = self.gdi32.GetTextExtentPoint32W(
                dc, text, len(text), ctypes.byref(extent))
            if ok and extent.cx > 0:
                return float(extent.cx)
        except Exception as exc:
            log.debug("text measure failed, estimating: %s",
                      _exc_note(exc))
        return estimate_text_width(text, size)

    def _ellipsise_measured(self, dc, text: str, max_width: float,
                            size: float) -> str:
        if self._measure_text(dc, text, size) <= max_width:
            return text
        if not math.isfinite(max_width) or max_width <= 0:
            return "…"
        kept = text[:500]
        while kept and self._measure_text(
                dc, kept.rstrip() + "…", size) > max_width:
            kept = kept[:-1]
        return kept.rstrip() + "…" if kept else "…"

    def _line(self, dc, x1, y1, x2, y2) -> None:
        self.gdi32.MoveToEx(dc, int(x1), int(y1), None)
        self.gdi32.LineTo(dc, int(x2), int(y2))


def enumerate_monitors(user32=None, shcore=None,
                       errors: Optional[List[str]] = None
                       ) -> List[Monitor]:
    """Physical monitors with per-monitor DPI scale.  Returns []
    off Windows / on failure -- callers then show progress only.
    ``errors`` (when given) collects typed notes so a partial or
    failed enumeration is distinguishable from a proven empty
    one; scale 1.0 after a DPI failure is an assumption, named
    there, never a measurement."""
    def note(message):
        if errors is not None:
            errors.append(message)
        log.warning("monitor enumeration: %s", message)
    if user32 is None:
        if sys.platform != "win32":
            return []
        user32 = ctypes.windll.user32
    if shcore is None and sys.platform == "win32":
        try:
            shcore = ctypes.windll.shcore
        except Exception as exc:
            shcore = None
            note("shcore unavailable, DPI scale assumed "
                 f"1.0: {_exc_note(exc)}")
    monitors: List[Monitor] = []
    # Physical pixels regardless of the calling thread: panel
    # seeding ran DPI-unaware and recorded logical work areas,
    # so the card anchored inside a smaller virtual screen than
    # the overlay window actually draws on (and vice versa).
    previous_context = None
    if sys.platform == "win32":
        try:
            previous_context = user32.SetThreadDpiAwarenessContext(
                ctypes.c_void_p(
                    DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
                    & 0xFFFFFFFFFFFFFFFF))
        except Exception as exc:
            previous_context = None
            note("DPI context set failed, coordinates may "
                 f"be logical: {_exc_note(exc)}")
    try:
        callback_type = ctypes.WINFUNCTYPE(
            ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.POINTER(_Rect), ctypes.c_void_p)

        def _collect(hmonitor, _hdc, _rect, _data):
            info = _MonitorInfo()
            info.cb_size = ctypes.sizeof(_MonitorInfo)
            try:
                got = user32.GetMonitorInfoW(
                    hmonitor, ctypes.byref(info))
            except Exception as exc:
                note("monitor info read failed, monitor "
                     f"dropped: {_exc_note(exc)}")
                return 1
            if not got:
                note("monitor info refused, monitor dropped")
            if got:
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
                        else:
                            note("monitor DPI unknown, scale "
                                 "assumed 1.0")
                    except Exception as exc:
                        note("monitor DPI read failed, scale "
                             f"assumed 1.0: {_exc_note(exc)}")
                if r.right - r.left <= 0 or r.bottom - r.top <= 0:
                    note("monitor rect degenerate, dropped")
                    return 1
                if not 0.25 <= scale <= 8.0:
                    note("monitor DPI implausible, scale "
                         "assumed 1.0")
                    scale = 1.0
                if len(monitors) >= 64:
                    return 1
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
        if not user32.EnumDisplayMonitors(
                None, None, callback, 0):
            note("EnumDisplayMonitors refused; monitor "
                 "list may be partial")
    except Exception as exc:
        note("monitor enumeration failed: "
             + _exc_note(exc))
    finally:
        if previous_context:
            try:
                user32.SetThreadDpiAwarenessContext(
                    previous_context)
            except Exception as exc:
                note("DPI context restore failed: "
                     + _exc_note(exc))
    return monitors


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
        # Wake/monitors are coalescible hints, not work items: a hung
        # or dead overlay thread must not accumulate them forever.
        self._queue: "queue.Queue" = queue.Queue(maxsize=8)
        self._thread: Optional[threading.Thread] = None
        self._start_lock = threading.Lock()
        self._stop = threading.Event()
        # Event, not poll: start() wakes when the window pair
        # is up (or setup failed), not up to 10ms later.
        self._ready = threading.Event()
        self.running = False
        self.status_detail = "not started"
        self.monitors: List[Monitor] = []
        self._cursor_window: Optional[_LayeredWindow] = None
        self._card_window: Optional[_LayeredWindow] = None
        self.frames_rendered = 0
        self._wndproc_ref = None
        self.last_queue_error = ""
        self.last_monitor_error = ""
        self.last_pump_error = ""
        self.last_wndproc_error = ""
        self.last_stop_error = ""
        # Terminal card hold: a finished task's card (Done 1/1,
        # or the error) stays up briefly, then hides.  Without
        # it the last rendered frame froze at the pre-terminal
        # state (stale "0/1 steps" on the PC smoke screenshot)
        # because the loop blocked before rendering the finish.
        self.terminal_hold_s = 3.5
        self._now = time.time
        # Render-on-change signatures: a settled cursor / static
        # card must not repaint a layered window at 60fps.
        self._last_cursor_sig = None
        self._last_card_sig = None
        self._render_retry_after = {}

    @property
    def available(self) -> bool:
        return sys.platform == "win32" or self._dlls[0] is not None

    def start(self) -> dict:
        with self._start_lock:
            return self._start_locked()

    def _start_locked(self) -> dict:
        if self.running and self._thread is not None \
                and self._thread.is_alive():
            return self.status()
        self.running = False
        if not self.available:
            self.status_detail = (
                "Windows overlay unavailable on this OS; "
                "panel progress still works")
            return self.status()
        self._stop.clear()
        self._ready.clear()
        self._thread = threading.Thread(
            target=self._run, name="jarvis-overlay", daemon=True)
        self._thread.start()
        # Wait briefly for window creation so status is
        # truthful (same 0.5s bound as the old 50x10ms poll).
        self._ready.wait(timeout=0.5)
        return self.status()

    def stop(self) -> bool:
        self._stop.set()
        offered = self._offer(("stop", None), force=True)
        if self._thread:
            self._thread.join(timeout=2.0)
            if self._thread.is_alive():
                # Still running: keep the reference so a
                # retry can join it; never invent stopped.
                self.last_stop_error = (
                    "overlay thread still alive after stop"
                    + ("" if offered else
                       " (stop item could not be queued)"))
                self.status_detail = self.last_stop_error
                log.warning("%s", self.last_stop_error)
                return False
            self._thread = None
        self.running = False
        self.last_stop_error = ""
        return True

    def _offer(self, item, *, force: bool = False) -> bool:
        try:
            self._queue.put_nowait(item)
            return True
        except queue.Full:
            if not force:
                return False  # a wake is pending; coalesce
            # Stop must get through: drop pending hints first.
            while True:
                try:
                    self._queue.get_nowait()
                except queue.Empty:
                    break
            try:
                self._queue.put_nowait(item)
                return True
            except queue.Full as exc:
                self.last_queue_error = (
                    "forced queue offer failed: "
                    + _exc_note(exc))
                log.warning("%s", self.last_queue_error)
                return False

    def wake(self) -> None:
        self._offer(("wake", None))

    def status(self) -> dict:
        return {"available": self.available, "running": self.running,
                "detail": self.status_detail,
                "frames_rendered": self.frames_rendered,
                "capture_excluded": bool(
                    self._cursor_window and
                    self._cursor_window.affinity_applied is True),
                "card_capture_excluded": bool(
                    self._card_window and
                    self._card_window.affinity_applied is True),
                "last_monitor_error": self.last_monitor_error,
                "last_pump_error": self.last_pump_error,
                "last_queue_error": self.last_queue_error,
                "last_stop_error": self.last_stop_error,
                "cursor_window_error": (
                    self._cursor_window.last_error
                    if self._cursor_window else ""),
                "card_window_error": (
                    self._card_window.last_error
                    if self._card_window else ""),
                "monitors": [m.to_dict() for m in self.monitors]}

    def _signal_ready(self) -> None:
        ready = getattr(self, "_ready", None)
        if ready is not None:
            ready.set()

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
            self.status_detail = (
                "failed to load Win32: " + _exc_note(exc))
            self.running = False
            self._signal_ready()
            return
        # Per-thread DPI context: physical pixels everywhere in this
        # thread, without mutating the process-wide policy.
        previous_context = None
        try:
            previous_context = user32.SetThreadDpiAwarenessContext(
                ctypes.c_void_p(
                    DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
                    & 0xFFFFFFFFFFFFFFFF))
        except Exception as exc:
            previous_context = None
            self.status_detail = (
                "overlay DPI context failed: "
                + _exc_note(exc))
            log.warning("%s", self.status_detail)
        try:
            self._refresh_monitors(user32)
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
        except Exception as exc:
            self.status_detail = (
                "failed: overlay setup: " + _exc_note(exc))
            self.running = False
            self._signal_ready()
            for window in (self._cursor_window,
                           self._card_window):
                if window is not None:
                    window.destroy()
            return
        if not ok:
            self.status_detail = "failed: " + (
                self._cursor_window.last_error
                or self._card_window.last_error
                or "window creation failed")
            self.running = False
            # A half-created pair must not leave a topmost
            # window behind with no service owning it.
            self._cursor_window.destroy()
            self._card_window.destroy()
            self._signal_ready()
            return
        self.running = True
        self._signal_ready()
        self.status_detail = "overlay running"
        # Settings normally clamp fps to <=120; clamp again
        # here so a corrupt/fake settings object cannot turn
        # the render loop into a busy-spin.
        try:
            _fps = float(settings.fps)
        except (TypeError, ValueError, OverflowError):
            _fps = 60.0
        if _fps != _fps or _fps in (float("inf"), float("-inf")):
            _fps = 60.0
        frame_interval = 1.0 / max(15.0, min(120.0, _fps))
        try:
            while not self._stop.is_set():
                self._pump_messages(user32)
                # Render BEFORE blocking: when a task finishes,
                # active goes false and the old order blocked on
                # the queue with the stale pre-terminal frame
                # still on screen.  Render-on-change makes the
                # extra pass when idle a dict comparison.  A
                # render error must never kill the thread (that
                # froze the card and frames_rendered mid-task).
                try:
                    self._render_once()
                except Exception as exc:
                    self.status_detail = (
                        "overlay render error: "
                        + _exc_note(exc))
                active = self.cursor.active or self._card_visible()
                # Animating: display rate.  Settled working
                # phase / card: poll at 4-5Hz so pulse buckets
                # and elapsed seconds render as new frames
                # instead of freezing while work runs.  Idle:
                # block on the wake queue, near-zero cost.
                if not active:
                    timeout = None
                elif getattr(self.cursor, "animating", False):
                    timeout = frame_interval
                elif getattr(self.cursor, "working", False):
                    timeout = 0.25
                else:
                    timeout = 0.2
                try:
                    kind, _ = self._queue.get(timeout=timeout)
                    if kind == "stop":
                        break
                    if kind == "monitors":
                        self._refresh_monitors(user32)
                except queue.Empty:
                    pass  # idle timeout; loop re-checks stop
        finally:
            destroyed = True
            for window in (self._cursor_window,
                           self._card_window):
                if window is not None and not window.destroy():
                    destroyed = False
            self.running = False
            if not destroyed:
                self.status_detail = (
                    "overlay stopped but a window destroy "
                    "failed: "
                    + (self._cursor_window.last_destroy_error
                       or self._card_window.last_destroy_error))
            if previous_context:
                try:
                    user32.SetThreadDpiAwarenessContext(
                        previous_context)
                except Exception as exc:
                    log.warning(
                        "overlay DPI context restore failed: %s",
                        _exc_note(exc))

    def _make_wndproc(self, user32):
        if sys.platform != "win32":
            return None
        proc_type = ctypes.WINFUNCTYPE(
            ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint,
            ctypes.c_void_p, ctypes.c_ssize_t)
        # Without argtypes ctypes truncates/overflows 64-bit
        # lparam values (ArgumentError in panel log).
        try:
            user32.DefWindowProcW.argtypes = [
                ctypes.c_void_p, ctypes.c_uint,
                ctypes.c_void_p, ctypes.c_ssize_t]
            user32.DefWindowProcW.restype = ctypes.c_ssize_t
        except Exception as exc:
            self.last_wndproc_error = (
                "DefWindowProcW argtypes failed (64-bit "
                "truncation risk): " + _exc_note(exc))
            log.warning("%s", self.last_wndproc_error)

        def _proc(hwnd, msg, wparam, lparam):
            if msg == WM_NCHITTEST:
                return hit_test_result()
            if msg in (WM_DISPLAYCHANGE, WM_DPICHANGED):
                self._offer(("monitors", None))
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
            if isinstance(max_messages, bool) or not isinstance(
                    max_messages, int):
                max_messages = MAX_MESSAGES_PER_FRAME
            max_messages = max(0, min(MAX_MESSAGES_PER_FRAME,
                                      max_messages))
            for _ in range(max_messages):
                if not _win_ok(user32.PeekMessageW(
                        ctypes.byref(msg), None, 0, 0,
                        1)):  # PM_REMOVE; 0 = queue empty
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
                dispatched += 1
        except Exception as exc:
            self.last_pump_error = (
                f"message pump failed after {dispatched} "
                f"dispatch(es): " + _exc_note(exc))
            log.warning("%s", self.last_pump_error)
        return dispatched

    def _refresh_monitors(self, user32=None) -> None:
        """Re-enumerate displays; a failed/empty enumeration
        keeps the last known geometry (never wipes anchors)."""
        errors: List[str] = []
        try:
            monitors = enumerate_monitors(
                user32, errors=errors) \
                if sys.platform == "win32" \
                or self._dlls[0] is not None else []
        except Exception as exc:
            monitors = []
            errors.append(_exc_note(exc))
        if monitors:
            self.monitors = monitors
            self.last_monitor_error = "; ".join(errors)
        elif not self.monitors and getattr(
                self.cursor, "monitors", None):
            # Panel-seeded geometry is better than none,
            # but it is stale/seeded, not measured now.
            self.monitors = list(self.cursor.monitors)
            self.last_monitor_error = (
                "monitor enumeration empty/failed; using "
                "panel-seeded geometry"
                + (": " + "; ".join(errors) if errors else ""))
        else:
            self.last_monitor_error = (
                "monitor enumeration empty/failed; "
                + ("keeping last known geometry"
                   if self.monitors else "no geometry known")
                + (": " + "; ".join(errors) if errors else ""))
        if self.last_monitor_error:
            log.warning("%s", self.last_monitor_error)
        if self._on_monitors:
            try:
                self._on_monitors(self.monitors)
            except Exception as exc:
                log.warning("on_monitors callback failed: %s",
                            _exc_note(exc))
        try:
            self.cursor.set_monitors(self.monitors)
        except Exception as exc:
            log.warning("cursor set_monitors failed: %s",
                        _exc_note(exc))
        self._last_cursor_sig = None
        self._last_card_sig = None
        self._render_retry_after = {}

    def _card_visible(self) -> bool:
        if self.tracker is None or \
                self.cursor.settings.enabled is not True:
            return False
        return self._current_card() is not None

    @staticmethod
    def _sig(commands) -> str:
        import json as _json
        try:
            return _json.dumps(commands, sort_keys=True,
                               default=str)
        except Exception as exc:
            # repr signature still changes with content:
            # render-on-change proof is preserved.
            log.debug("command signature fallback: %s",
                      _exc_note(exc))
            return repr(commands)

    def _render_once(self) -> None:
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
        monitors = self.monitors or getattr(
            self.cursor, "monitors", None) or []
        if monitors:
            primary = next((m for m in monitors if m.primary),
                           monitors[0])
            bounds = primary.work_rect or primary.rect
        if frame.get("visible") is True and settings.enabled is True \
                and self._cursor_window:
            commands = draw_commands(
                frame, bounds=bounds,
                reduced_motion=settings.reduced_motion)
            self._last_cursor_sig = self._render_changed(
                "cursor", self._cursor_window, commands,
                self._last_cursor_sig)
        elif self._cursor_window:
            self._cursor_window.hide()
            self._last_cursor_sig = None
        card = self._current_card()
        if card and settings.enabled is True and self._card_window:
            commands = draw_commands(
                {"visible": False}, progress_card=card, bounds=bounds)
            self._last_card_sig = self._render_changed(
                "card", self._card_window, commands,
                self._last_card_sig)
        elif self._card_window:
            self._card_window.hide()
            self._last_card_sig = None

    def _render_changed(self, key, window, commands, last_sig):
        """Render only on change; a failing render backs off
        for a second instead of busy-retrying at display rate
        (which starved the thread and froze frame advance).
        frames_rendered counts only successful renders."""
        sig = self._sig(commands)
        if sig == last_sig and window.visible:
            return last_sig
        retry_after = getattr(
            self, "_render_retry_after", None)
        if retry_after is None:
            retry_after = self._render_retry_after = {}
        if time.monotonic() < retry_after.get(key, 0.0):
            return last_sig
        if window.render(commands):
            self.frames_rendered += 1
            retry_after.pop(key, None)
            if "render failed" in self.status_detail or \
                    "render error" in self.status_detail:
                self.status_detail = "overlay running"
            return sig
        retry_after[key] = time.monotonic() + 1.0
        self.status_detail = (
            f"overlay {key} render failed: "
            f"{getattr(window, 'last_error', '') or 'unknown'}")
        return last_sig

    def _current_card(self) -> Optional[dict]:
        """Active task's card, else the most recently finished
        card inside its terminal hold (Done/Error with final
        step counts), else None (uncluttered desktop)."""
        if self.tracker is None:
            return None
        snapshot = self.tracker.snapshot(include_finished=1)
        terminal = ("done", "error", "denied", "killed",
                    "interrupted", "unverified")
        finished = None
        for task in snapshot["tasks"]:
            if task["state"] not in terminal:
                return task
            if finished is None:
                finished = task
        if finished is not None:
            finished_at = finished.get("finished_at")
            if isinstance(finished_at, (int, float)) and \
                    not isinstance(finished_at, bool) and \
                    math.isfinite(float(finished_at)) and \
                    0 <= self._now() - float(finished_at) \
                    <= self.terminal_hold_s:
                return finished
        return None
