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
from typing import Optional, Sequence, Tuple
from friday.verdict import is_finite_number as _fin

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
        try:
            vals = (self.x, self.y, self.w, self.h,
                    point[0], point[1], margin)
            if not all(_fin(v) for v in vals) or margin < 0 \
                    or self.w < 0 or self.h < 0:
                return False
        except Exception:
            return False
        return (self.left - margin <= point[0] <= self.right + margin
                and self.top - margin <= point[1] <= self.bottom + margin)

    def intersects(self, other: "Rect") -> bool:
        try:
            vals = (self.x, self.y, self.w, self.h,
                    other.x, other.y, other.w, other.h)
        except AttributeError:
            return False
        if not all(_fin(v) for v in vals) or \
                self.w <= 0 or self.h <= 0 or \
                other.w <= 0 or other.h <= 0:
            return False
        return not (self.right <= other.left or other.right <= self.left
                    or self.bottom <= other.top
                    or other.bottom <= self.top)

    def moved_by(self, dx: float, dy: float) -> "Rect":
        if not all(_fin(v) for v in (self.x, self.y, dx, dy)):
            raise GeometryRefusal("rect move is not finite")
        return Rect(self.x + dx, self.y + dy, self.w, self.h)

    def scaled(self, factor: float) -> "Rect":
        if not _fin(factor) or factor < 0 or not all(
                _fin(v) for v in (self.x, self.y, self.w, self.h)):
            raise GeometryRefusal("rect scale is not finite")
        return Rect(self.x * factor, self.y * factor,
                    self.w * factor, self.h * factor)

    def to_dict(self) -> dict:
        def _v(value):
            return round(float(value), 2) if _fin(value) \
                and abs(float(value)) <= 1_000_000 else 0.0
        return {"x": _v(self.x), "y": _v(self.y),
                "w": _v(self.w), "h": _v(self.h)}

    @classmethod
    def from_seq(cls, seq: Sequence[float]) -> "Rect":
        if not isinstance(seq, (list, tuple)) or len(seq) != 4 \
                or not all(_fin(v) for v in seq):
            raise GeometryRefusal("bad rectangle")
        return cls(*(float(v) for v in seq))


@dataclass(frozen=True)
class Monitor:
    """One physical display in virtual-screen coordinates."""

    rect: Rect                      # physical pixels
    work_rect: Optional[Rect] = None
    scale: float = 1.0              # DPI scale, e.g. 1.25 / 1.5 / 2.0
    primary: bool = False
    name: str = ""

    def to_dict(self) -> dict:
        scale = float(self.scale) if _fin(self.scale) \
            and 0.25 <= float(self.scale) <= 8.0 else 1.0
        name = self.name[:80] if isinstance(self.name, str) else ""
        # Monitor names are labels, not a secret channel.
        try:
            from friday.secrets_text import redact
            name = redact(name)[:80]
        except Exception:
            name = ""
        return {"rect": self.rect.to_dict()
                if isinstance(self.rect, Rect) else Rect(0, 0, 0, 0).to_dict(),
                "work_rect": self.work_rect.to_dict()
                if isinstance(self.work_rect, Rect) else None,
                "scale": scale, "primary": self.primary is True,
                "name": name}


def virtual_screen(monitors: Sequence[Monitor]) -> Rect:
    if not isinstance(monitors, (list, tuple)) or \
            not monitors or len(monitors) > 64:
        raise GeometryRefusal("no monitors known")
    for m in monitors:
        r = getattr(m, "rect", None)
        if r is None or not all(_fin(v) for v in
                                (r.x, r.y, r.w, r.h)) \
                or r.w <= 0 or r.h <= 0 \
                or r.w > 100000 or r.h > 100000 \
                or abs(r.x) > 1000000 or abs(r.y) > 1000000:
            raise GeometryRefusal("monitor rect is not finite/positive")
    left = min(m.rect.left for m in monitors)
    top = min(m.rect.top for m in monitors)
    right = max(m.rect.right for m in monitors)
    bottom = max(m.rect.bottom for m in monitors)
    return Rect(left, top, right - left, bottom - top)


def monitor_at(point: Point,
               monitors: Sequence[Monitor]) -> Optional[Monitor]:
    if not isinstance(monitors, (list, tuple)):
        return None
    for m in monitors[:64]:
        rect = getattr(m, "rect", None)
        if rect is not None and rect.contains(point):
            return m
    return None


def sendinput_absolute(point: Point, monitors: Sequence[Monitor]
                       ) -> Tuple[int, int]:
    """Map a physical point to SendInput's 0..65535 absolute axis
    over the whole virtual screen (MOUSEEVENTF_VIRTUALDESK)."""
    # Off-screen must refuse, never clamp onto an edge pixel
    # (that would click whatever lives at the screen edge).
    try:
        px, py = point[0], point[1]
    except Exception:
        raise GeometryRefusal("bad point")
    if any(isinstance(v, bool) or not isinstance(v, (int, float))
           or not _fin(v) for v in (px, py)):
        raise GeometryRefusal("non-finite point")
    # Pure mapping only: callers that send real input must
    # require_on_monitor first (executor/Win32 backend do);
    # clamping here is axis mapping, not permission to click.
    vs = virtual_screen(monitors)
    if vs.w <= 1 or vs.h <= 1:
        raise GeometryRefusal("virtual screen too small")
    if not (vs.left <= px <= vs.right - 1
            and vs.top <= py <= vs.bottom - 1):
        # Off-screen refuses here too: clamping onto an
        # edge pixel clicks whatever lives at the edge,
        # whoever forgot the require_on_monitor fence.
        raise GeometryRefusal("point is off the virtual screen")
    ax = round((px - vs.left) * 65535.0 / (vs.w - 1))
    ay = round((py - vs.top) * 65535.0 / (vs.h - 1))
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
        for _v in (now, self.taken_at, max_age_s, move_tolerance_px):
            if isinstance(_v, bool) or not isinstance(_v, (int, float)) \
                    or not _fin(_v):
                raise GeometryRefusal(
                    "observation timing is not finite; re-observe")
        if max_age_s < 0 or move_tolerance_px < 0:
            raise GeometryRefusal("freshness bounds must be non-negative")
        age = now - self.taken_at
        if age > max_age_s:
            raise GeometryRefusal(
                f"observation is {age:.1f}s old; re-observe before "
                "pointing")
        if age < -1.0:
            raise GeometryRefusal("observation timestamp is in the "
                                  "future; refusing to point")
        if current_layout_hash and (
                not self.layout_hash
                or current_layout_hash != self.layout_hash):
            raise GeometryRefusal(
                "layout changed since observation; target may have "
                "moved")
        if self.window_minimized is not False:
            raise GeometryRefusal("window is minimised; target is not "
                                  "on screen")
        if current_window_rect is not None and \
                self.window_rect_screen is None:
            raise GeometryRefusal(
                "window rect unknown since observation; "
                "re-observe before pointing")
        if current_window_rect is not None and \
                self.window_rect_screen is not None:
            if not all(_fin(v) for v in (
                    current_window_rect.x, current_window_rect.y,
                    current_window_rect.w, current_window_rect.h,
                    self.window_rect_screen.x,
                    self.window_rect_screen.y,
                    self.window_rect_screen.w,
                    self.window_rect_screen.h)):
                raise GeometryRefusal(
                    "window rect is not finite; re-observe")
            dx = abs(current_window_rect.x - self.window_rect_screen.x)
            dy = abs(current_window_rect.y - self.window_rect_screen.y)
            dw = abs(current_window_rect.w - self.window_rect_screen.w)
            dh = abs(current_window_rect.h - self.window_rect_screen.h)
            if not all(math.isfinite(v) for v in (dx, dy, dw, dh)) or \
                    max(dx, dy, dw, dh) > move_tolerance_px:
                raise GeometryRefusal(
                    "window moved or resized since observation; "
                    "re-observe before pointing")
        if current_scroll_css is not None and \
                self.space == "dom_viewport_css":
            _cur = current_scroll_css
            _bound = self.scroll_css
            if not isinstance(_cur, (list, tuple)) or \
                    not isinstance(_bound, (list, tuple)) or \
                    len(_cur) != 2 or len(_bound) != 2 or \
                    not all(_fin(v) for v in (*_cur, *_bound)):
                raise GeometryRefusal(
                    "page scroll unknown; re-observe "
                    "before pointing")
            _sd = [abs(a - b) for a, b in zip(_cur, _bound)]
            if max(_sd) > 2:
                raise GeometryRefusal(
                    "page scrolled since observation; re-observe "
                    "before pointing")

    def to_screen(self, monitors: Sequence[Monitor] = ()) -> Rect:
        """Physical virtual-screen rect, or GeometryRefusal."""
        b = self.bounds
        if any(isinstance(v, bool) or not isinstance(v, (int, float))
               or not _fin(v)
               for v in (b.x, b.y, b.w, b.h)) or b.w <= 0 or b.h <= 0:
            raise GeometryRefusal("target bounds are not finite/positive")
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
            raise GeometryRefusal("unknown coordinate space")
        if not all(_fin(v) for v in (rect.x, rect.y, rect.w,
                                     rect.h)) or \
                abs(rect.x) > 1_000_000 or abs(rect.y) > 1_000_000 \
                or not 0 < rect.w <= 1_000_000 \
                or not 0 < rect.h <= 1_000_000:
            # Huge-but-finite inputs overflow to inf/nan rects;
            # unknown placement refuses, never draws there.
            raise GeometryRefusal(
                "target rect is not finite/plausible")
        if monitors:
            centre = rect.center
            if monitor_at(centre, monitors) is None:
                raise GeometryRefusal(
                    "target centre is not on any known monitor")
        return rect

    def _dom_to_screen(self) -> Rect:
        if self.page_visible is not True:
            raise GeometryRefusal(
                "page is in a background/hidden tab; no cursor "
                "theatre for a target nobody can see")
        if self.content_origin_screen is None:
            raise GeometryRefusal(
                "browser content origin on screen is unknown; "
                "progress only")
        # Viewport is required evidence for DOM placement: without
        # it an off-screen target cannot be distinguished from a
        # visible one, so placement refuses instead of guessing.
        if not isinstance(self.viewport_css, (list, tuple)) \
                or len(self.viewport_css) != 2:
            raise GeometryRefusal(
                "page viewport size unknown; progress only")
        vw, vh = self.viewport_css
        if any(isinstance(v, bool) or not isinstance(v, (int, float))
               or not _fin(v) or v <= 0
               for v in (vw, vh)):
            raise GeometryRefusal("viewport size is not finite/positive")
        b = self.bounds
        if b.right <= 0 or b.bottom <= 0 or b.x >= vw or b.y >= vh:
            raise GeometryRefusal(
                "target is outside the visible page viewport "
                "(scrolled away)")
        dpr = self.device_pixel_ratio
        if isinstance(dpr, bool) or not isinstance(dpr, (int, float)) \
                or not (0.25 <= dpr <= 8.0):
            raise GeometryRefusal("implausible devicePixelRatio")
        if not isinstance(self.content_origin_screen, (list, tuple)) \
                or len(self.content_origin_screen) != 2:
            raise GeometryRefusal("content origin is not finite")
        ox, oy = self.content_origin_screen
        if any(isinstance(v, bool) or not isinstance(v, (int, float))
               or not _fin(v) for v in (ox, oy)):
            raise GeometryRefusal("content origin is not finite")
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
        cr = self.capture_rect_screen
        if any(isinstance(v, bool) or not isinstance(v, (int, float))
               or not _fin(v)
               for v in (cw, ch, cr.x, cr.y, cr.w, cr.h)) or \
                cw <= 0 or ch <= 0 or cr.w <= 0 or cr.h <= 0:
            raise GeometryRefusal("empty capture size")
        b0 = self.bounds
        if b0.x < 0 or b0.y < 0 or b0.right > cw or b0.bottom > ch:
            raise GeometryRefusal(
                "screenshot target outside the capture")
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
        if any(isinstance(v, bool) or not isinstance(v, (int, float))
               or not _fin(v)
               for v in (anchor.x, anchor.y, anchor.w, anchor.h)) or \
                anchor.w <= 0 or anchor.h <= 0:
            raise GeometryRefusal("normalized anchor is not finite/positive")
        if not (-0.05 <= b.x <= 1.05 and -0.05 <= b.y <= 1.05
                and 0 < b.w <= 1.1 and 0 < b.h <= 1.1
                and b.right <= 1.1 and b.bottom <= 1.1):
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
    if any(isinstance(v, bool) or not isinstance(v, (int, float))
           or not _fin(v) for v in (
               screen_x, screen_y, outer_w, outer_h, inner_w, inner_h,
               device_pixel_ratio)) or not (
               0.25 <= device_pixel_ratio <= 8.0) or \
            outer_w <= 0 or outer_h <= 0 or inner_w <= 0 or inner_h <= 0:
        raise GeometryRefusal("window metrics are not finite/plausible")
    dpr = float(device_pixel_ratio)
    border_x = max(0.0, (outer_w - inner_w) / 2.0)
    chrome_top = max(0.0, (outer_h - inner_h) - border_x)
    origin = ((screen_x + border_x) * dpr,
              (screen_y + chrome_top) * dpr)
    if not all(_fin(v) and abs(v) <= 1_000_000 for v in origin):
        raise GeometryRefusal("window origin is not plausible")
    return origin


def _safe_float(value, default):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    try:
        number = float(value)
    except OverflowError:
        return default
    return number if math.isfinite(number) else default


def _safe_taken_at(observation) -> float:
    value = getattr(observation, "taken_at", 0.0)
    if isinstance(value, bool) or not isinstance(value, (int, float)) \
            or not _fin(value) or not value:
        # Unknown capture time is stale, not "now".
        return 0.0
    return float(value)


def _safe_rect(value):
    try:
        return Rect.from_seq(value) if value else None
    except Exception:
        return None


def _safe_pair(value):
    # Only a real pair: strings/generators are not geometry and
    # must not be consumed to find out.
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    a, b = value
    if any(isinstance(v, bool) or not isinstance(v, (int, float))
           or not _fin(v) for v in (a, b)):
        return None
    return (float(a), float(b))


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
    except Exception:
        return None
    geo = getattr(observation, "geometry", None)
    if not isinstance(geo, dict):
        geo = {}
    source = getattr(observation, "source", "") or ""
    surface = getattr(observation, "surface", "") or ""
    common = dict(
        snap_id=getattr(observation, "snap_id", "") or "",
        layout_hash="",  # filled by caller when it wants the fence
        taken_at=_safe_taken_at(observation))
    if source == "dom" or surface == "browser":
        origin = geo.get("content_origin_screen")
        return TargetGeometry(
            space="dom_viewport_css", bounds=bounds,
            viewport_css=_safe_pair(geo.get("viewport_css")),
            content_origin_screen=_safe_pair(origin),
            device_pixel_ratio=_safe_float(
                geo.get("device_pixel_ratio"), 0.0),
            scroll_css=_safe_pair(geo.get("scroll_css"))
            or (float("nan"), float("nan")),
            page_visible=geo.get("page_visible") is True,
            window_rect_screen=_safe_rect(
                geo.get("window_rect_screen")),
            window_minimized="window_minimized" in geo
            and geo.get("window_minimized") is not False,
            **common)
    if source in ("ocr", "vision"):
        return TargetGeometry(
            space="screenshot_px", bounds=bounds,
            capture_rect_screen=_safe_rect(
                geo.get("capture_rect_screen")),
            capture_size_px=_safe_pair(geo.get("capture_size_px")),
            **common)
    if source == "uia" or surface == "desktop":
        return TargetGeometry(
            space="uia_screen", bounds=bounds,
            window_rect_screen=_safe_rect(
                geo.get("window_rect_screen")),
            window_minimized="window_minimized" in geo
            and geo.get("window_minimized") is not False,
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
