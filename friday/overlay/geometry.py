"""Coordinate spaces and transforms for the virtual cursor.

JARVIS perceives targets in several different coordinate spaces and
must never confuse them:

- ``dom_viewport_css``  Chrome DOM ``getBoundingClientRect`` values:
  CSS pixels relative to the page viewport.
- ``uia_screen``        Windows UI Automation rectangles: physical
  pixels in virtual-screen coordinates (can be negative).
- ``screenshot_px``     pixels inside a captured image (OCR/vision).
- ``normalized``        0..1 fractions of a capture/window/monitor.
- ``window_client``     physical pixels relative to a window's client
  area origin.
- ``screen``            physical virtual-screen pixels; the only space
  the Windows overlay window and SendInput understand.

Every transform is explicit about its inputs (window rect, content
origin, device pixel ratio, scroll, capture rect, monitor layout) and
refuses -- rather than guessing -- when a required input is missing,
the observation is stale, the layout changed, the window moved or was
minimised, or the target falls outside the visible viewport/monitors.
A refused transform means "show progress only, no cursor theatre";
it never blocks the underlying action, which resolves its own target
through the surface.

Original implementation.  Mechanism context (see NOTICE.md):
DeskDive (MIT OR Apache-2.0) does per-thread DPI awareness and keeps
its overlay out of captures; localdive (Apache-2.0) returns capture
origin+scale so coordinates map back.  No code was copied.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

Point = Tuple[float, float]


class GeometryRefusal(ValueError):
    """Target cannot be placed on screen honestly; show no cursor."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    w: float
    h: float

    @property
    def left(self) -> float:
        return self.x

    @property
    def top(self) -> float:
        return self.y

    @property
    def right(self) -> float:
        return self.x + self.w

    @property
    def bottom(self) -> float:
        return self.y + self.h

    @property
    def center(self) -> Point:
        return (self.x + self.w / 2.0, self.y + self.h / 2.0)

    @property
    def area(self) -> float:
        return max(0.0, self.w) * max(0.0, self.h)

    def contains(self, point: Point, *, margin: float = 0.0) -> bool:
        return (self.left - margin <= point[0] <= self.right + margin
                and self.top - margin <= point[1] <= self.bottom + margin)

    def intersects(self, other: "Rect") -> bool:
        return not (self.right <= other.left or other.right <= self.left
                    or self.bottom <= other.top
                    or other.bottom <= self.top)

    def moved_by(self, dx: float, dy: float) -> "Rect":
        return Rect(self.x + dx, self.y + dy, self.w, self.h)

    def scaled(self, factor: float) -> "Rect":
        return Rect(self.x * factor, self.y * factor,
                    self.w * factor, self.h * factor)

    def to_dict(self) -> dict:
        return {"x": round(self.x, 2), "y": round(self.y, 2),
                "w": round(self.w, 2), "h": round(self.h, 2)}

    @classmethod
    def from_seq(cls, seq: Sequence[float]) -> "Rect":
        vals = [float(v) for v in seq]
        if len(vals) != 4 or not all(math.isfinite(v) for v in vals):
            raise GeometryRefusal(f"bad rectangle {seq!r}")
        return cls(*vals)


@dataclass(frozen=True)
class Monitor:
    """One physical display in virtual-screen coordinates."""

    rect: Rect                      # physical pixels
    work_rect: Optional[Rect] = None
    scale: float = 1.0              # DPI scale, e.g. 1.25 / 1.5 / 2.0
    primary: bool = False
    name: str = ""

    def to_dict(self) -> dict:
        return {"rect": self.rect.to_dict(),
                "work_rect": self.work_rect.to_dict()
                if self.work_rect else None,
                "scale": self.scale, "primary": self.primary,
                "name": self.name}


def virtual_screen(monitors: Sequence[Monitor]) -> Rect:
    if not monitors:
        raise GeometryRefusal("no monitors known")
    left = min(m.rect.left for m in monitors)
    top = min(m.rect.top for m in monitors)
    right = max(m.rect.right for m in monitors)
    bottom = max(m.rect.bottom for m in monitors)
    return Rect(left, top, right - left, bottom - top)


def monitor_at(point: Point,
               monitors: Sequence[Monitor]) -> Optional[Monitor]:
    for m in monitors:
        if m.rect.contains(point):
            return m
    return None


def sendinput_absolute(point: Point, monitors: Sequence[Monitor]
                       ) -> Tuple[int, int]:
    """Map a physical point to SendInput's 0..65535 absolute axis
    over the whole virtual screen (MOUSEEVENTF_VIRTUALDESK)."""
    vs = virtual_screen(monitors)
    if vs.w <= 1 or vs.h <= 1:
        raise GeometryRefusal("virtual screen too small")
    ax = round((point[0] - vs.left) * 65535.0 / (vs.w - 1))
    ay = round((point[1] - vs.top) * 65535.0 / (vs.h - 1))
    return (max(0, min(65535, ax)), max(0, min(65535, ay)))


# ------------------------------------------------------------------ spaces
@dataclass
class TargetGeometry:
    """Everything known about where a perceived target sits.

    ``bounds`` is in ``space``.  The remaining fields describe the
    frame that space is anchored to, captured at observation time so
    staleness (window moved, page scrolled, layout changed) can be
    detected before the cursor is drawn.
    """

    space: str
    bounds: Rect
    # dom_viewport_css anchoring
    viewport_css: Optional[Tuple[float, float]] = None  # (w, h)
    content_origin_screen: Optional[Point] = None       # physical px
    device_pixel_ratio: float = 1.0
    scroll_css: Tuple[float, float] = (0.0, 0.0)
    page_visible: bool = True
    # screenshot anchoring
    capture_rect_screen: Optional[Rect] = None
    capture_size_px: Optional[Tuple[float, float]] = None
    # window anchoring
    window_rect_screen: Optional[Rect] = None
    window_minimized: bool = False
    # freshness
    snap_id: str = ""
    layout_hash: str = ""
    taken_at: float = field(default_factory=time.time)

    def validate_fresh(self, *, now: Optional[float] = None,
                       max_age_s: float = 4.0,
                       current_layout_hash: str = "",
                       current_window_rect: Optional[Rect] = None,
                       current_scroll_css: Optional[Tuple[float, float]]
                       = None,
                       move_tolerance_px: float = 6.0) -> None:
        now = time.time() if now is None else now
        age = now - self.taken_at
        if age > max_age_s:
            raise GeometryRefusal(
                f"observation is {age:.1f}s old; re-observe before "
                "pointing")
        if age < -1.0:
            raise GeometryRefusal("observation timestamp is in the "
                                  "future; refusing to point")
        if current_layout_hash and self.layout_hash and \
                current_layout_hash != self.layout_hash:
            raise GeometryRefusal(
                "layout changed since observation; target may have "
                "moved")
        if self.window_minimized:
            raise GeometryRefusal("window is minimised; target is not "
                                  "on screen")
        if current_window_rect is not None and \
                self.window_rect_screen is not None:
            dx = abs(current_window_rect.x - self.window_rect_screen.x)
            dy = abs(current_window_rect.y - self.window_rect_screen.y)
            dw = abs(current_window_rect.w - self.window_rect_screen.w)
            dh = abs(current_window_rect.h - self.window_rect_screen.h)
            if max(dx, dy, dw, dh) > move_tolerance_px:
                raise GeometryRefusal(
                    "window moved or resized since observation; "
                    "re-observe before pointing")
        if current_scroll_css is not None and \
                self.space == "dom_viewport_css":
            if abs(current_scroll_css[0] - self.scroll_css[0]) > 2 or \
                    abs(current_scroll_css[1] - self.scroll_css[1]) > 2:
                raise GeometryRefusal(
                    "page scrolled since observation; re-observe "
                    "before pointing")

    def to_screen(self, monitors: Sequence[Monitor] = ()) -> Rect:
        """Physical virtual-screen rect, or GeometryRefusal."""
        b = self.bounds
        if b.w < 0 or b.h < 0:
            raise GeometryRefusal("negative-size target bounds")
        if self.space == "screen" or self.space == "uia_screen":
            rect = b
        elif self.space == "dom_viewport_css":
            rect = self._dom_to_screen()
        elif self.space == "screenshot_px":
            rect = self._screenshot_to_screen()
        elif self.space == "normalized":
            rect = self._normalized_to_screen(monitors)
        elif self.space == "window_client":
            if self.window_rect_screen is None:
                raise GeometryRefusal(
                    "window-client target without a window rect")
            rect = b.moved_by(self.window_rect_screen.x,
                              self.window_rect_screen.y)
        else:
            raise GeometryRefusal(
                f"unknown coordinate space {self.space!r}")
        if monitors:
            centre = rect.center
            if monitor_at(centre, monitors) is None:
                raise GeometryRefusal(
                    "target centre is not on any known monitor")
        return rect

    def _dom_to_screen(self) -> Rect:
        if not self.page_visible:
            raise GeometryRefusal(
                "page is in a background/hidden tab; no cursor "
                "theatre for a target nobody can see")
        if self.content_origin_screen is None:
            raise GeometryRefusal(
                "browser content origin on screen is unknown; "
                "progress only")
        if self.viewport_css:
            vw, vh = self.viewport_css
            b = self.bounds
            # getBoundingClientRect is viewport-relative: a target
            # scrolled out of view must not be drawn over whatever
            # happens to be at those screen pixels now.
            if b.right <= 0 or b.bottom <= 0 or b.x >= vw or b.y >= vh:
                raise GeometryRefusal(
                    "target is outside the visible page viewport "
                    "(scrolled away)")
        dpr = self.device_pixel_ratio or 1.0
        if not (0.25 <= dpr <= 8.0):
            raise GeometryRefusal(f"implausible devicePixelRatio {dpr}")
        ox, oy = self.content_origin_screen
        b = self.bounds
        return Rect(ox + b.x * dpr, oy + b.y * dpr,
                    max(b.w * dpr, 1.0), max(b.h * dpr, 1.0))

    def _screenshot_to_screen(self) -> Rect:
        if self.capture_rect_screen is None or \
                not self.capture_size_px:
            raise GeometryRefusal(
                "screenshot target without capture rect/size; "
                "cannot place it on screen")
        cw, ch = self.capture_size_px
        if cw <= 0 or ch <= 0:
            raise GeometryRefusal("empty capture size")
        sx = self.capture_rect_screen.w / cw
        sy = self.capture_rect_screen.h / ch
        b = self.bounds
        return Rect(self.capture_rect_screen.x + b.x * sx,
                    self.capture_rect_screen.y + b.y * sy,
                    max(b.w * sx, 1.0), max(b.h * sy, 1.0))

    def _normalized_to_screen(self, monitors) -> Rect:
        anchor = self.capture_rect_screen or self.window_rect_screen
        if anchor is None and monitors:
            anchor = virtual_screen(monitors)
        if anchor is None:
            raise GeometryRefusal(
                "normalized target without an anchor rect")
        b = self.bounds
        if not (-0.05 <= b.x <= 1.05 and -0.05 <= b.y <= 1.05):
            raise GeometryRefusal("normalized target outside 0..1")
        return Rect(anchor.x + b.x * anchor.w,
                    anchor.y + b.y * anchor.h,
                    max(b.w * anchor.w, 1.0),
                    max(b.h * anchor.h, 1.0))


def dom_content_origin(screen_x: float, screen_y: float,
                       outer_w: float, outer_h: float,
                       inner_w: float, inner_h: float,
                       device_pixel_ratio: float = 1.0) -> Point:
    """Estimate Chrome's page-content origin in physical pixels from
    ``window.screenX/Y`` + outer/inner sizes (all CSS pixels).

    The side borders split evenly; the top chrome (tab strip +
    toolbar) takes the rest.  This is accurate to a few pixels on a
    normal window and is only ever used to *draw* the virtual cursor
    -- the click itself goes through the DOM/CDP, so a small drawing
    offset can never cause a wrong click.  Maximised windows have
    outer == inner + borders handled by the same arithmetic.
    """
    dpr = device_pixel_ratio or 1.0
    border_x = max(0.0, (outer_w - inner_w) / 2.0)
    chrome_top = max(0.0, (outer_h - inner_h) - border_x)
    return ((screen_x + border_x) * dpr,
            (screen_y + chrome_top) * dpr)


def geometry_from_observation(element_bounds, observation) -> \
        Optional[TargetGeometry]:
    """Build TargetGeometry from an Element + Observation pair.

    Returns None when the element has no bounds at all (progress
    only).  Raises nothing: unknown spaces become a geometry whose
    ``to_screen`` refuses with a reason.
    """
    if not element_bounds:
        return None
    try:
        bounds = Rect.from_seq(element_bounds)
    except GeometryRefusal:
        return None
    geo = getattr(observation, "geometry", None) or {}
    source = getattr(observation, "source", "") or ""
    surface = getattr(observation, "surface", "") or ""
    common = dict(
        snap_id=getattr(observation, "snap_id", "") or "",
        layout_hash="",  # filled by caller when it wants the fence
        taken_at=float(getattr(observation, "taken_at", 0.0)
                       or time.time()))
    if source == "dom" or surface == "browser":
        origin = geo.get("content_origin_screen")
        return TargetGeometry(
            space="dom_viewport_css", bounds=bounds,
            viewport_css=tuple(geo["viewport_css"])
            if geo.get("viewport_css") else None,
            content_origin_screen=tuple(origin) if origin else None,
            device_pixel_ratio=float(
                geo.get("device_pixel_ratio") or 1.0),
            scroll_css=tuple(geo.get("scroll_css") or (0.0, 0.0)),
            page_visible=bool(geo.get("page_visible", True)),
            window_rect_screen=Rect.from_seq(geo["window_rect_screen"])
            if geo.get("window_rect_screen") else None,
            window_minimized=bool(geo.get("window_minimized", False)),
            **common)
    if source in ("ocr", "vision"):
        return TargetGeometry(
            space="screenshot_px", bounds=bounds,
            capture_rect_screen=Rect.from_seq(
                geo["capture_rect_screen"])
            if geo.get("capture_rect_screen") else None,
            capture_size_px=tuple(geo["capture_size_px"])
            if geo.get("capture_size_px") else None,
            **common)
    if source == "uia" or surface == "desktop":
        return TargetGeometry(
            space="uia_screen", bounds=bounds,
            window_rect_screen=Rect.from_seq(geo["window_rect_screen"])
            if geo.get("window_rect_screen") else None,
            window_minimized=bool(geo.get("window_minimized", False)),
            **common)
    return TargetGeometry(space="unknown", bounds=bounds, **common)


def clamp_rect_to_monitors(rect: Rect,
                           monitors: Sequence[Monitor]) -> Rect:
    """Shrink a highlight rect to the monitor it mostly sits on, so a
    highlight never spills across a bezel gap.  Cursor centre is
    untouched; only the drawn ring is clamped."""
    mon = monitor_at(rect.center, monitors)
    if mon is None:
        return rect
    m = mon.rect
    x = max(rect.x, m.x)
    y = max(rect.y, m.y)
    right = min(rect.right, m.right)
    bottom = min(rect.bottom, m.bottom)
    if right <= x or bottom <= y:
        return rect
    return Rect(x, y, right - x, bottom - y)
