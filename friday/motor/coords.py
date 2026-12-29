"""Coordinate spaces for motor work: DPI, monitors, canvas.

The overlay geometry module already owns target resolution
(DOM/UIA/screenshot -> physical screen). Motor work adds the
spaces a *stroke* lives in:

- ``canvas_norm``  0..1 inside an app's canvas/client rect. A
  drawing plan is authored once in this space and mapped onto
  whatever canvas rect Paint actually shows, on whatever
  monitor, at whatever DPI. This is why a house drawn on a
  125% laptop panel and a 100% external monitor is the same
  house.
- ``logical``      per-monitor DPI-scaled pixels (what a
  DPI-unaware app or a CSS-like layout thinks). Physical =
  monitor origin + logical * scale.
- ``normalized1000`` 0..1000 grid (the Jiwa/Opensky overlay mark
  space, MIT mechanism): handy for model-supplied points, never
  trusted without a fresh observation behind it.
- ``screen``       physical virtual-screen pixels, negative
  origins included. The only space SendInput understands.

Every transform refuses non-finite input and, where a monitor
layout is known, refuses points that land on no monitor --
drawing into a bezel gap is a silent failure, so it is a loud
one here instead.
"""
from __future__ import annotations

import math
from typing import List, Sequence

from friday.overlay.geometry import (
    GeometryRefusal, Monitor, Rect, monitor_at, sendinput_absolute,
    virtual_screen)
from friday.motor.paths import Point

__all__ = [
    "GeometryRefusal", "Monitor", "Rect", "monitor_at",
    "sendinput_absolute", "virtual_screen",
    "canvas_to_screen", "screen_to_canvas", "map_stroke_to_canvas",
    "logical_to_physical", "physical_to_logical",
    "normalized1000_to_screen", "screen_to_normalized1000",
    "require_on_monitor", "fit_rect",
    "inset_rect",
]


def _is_finite(v) -> bool:
    try:
        return not isinstance(v, bool) and \
            isinstance(v, (int, float)) and math.isfinite(float(v)) \
            and abs(float(v)) <= 10_000_000
    except OverflowError:
        return False


def _finite(point: Point) -> Point:
    try:
        raw = (point[0], point[1])
    except Exception:
        raise GeometryRefusal("bad point")
    if any(isinstance(v, bool) or not isinstance(v, (int, float))
           for v in raw):
        raise GeometryRefusal("non-numeric point")
    if not all(_is_finite(v) for v in raw):
        raise GeometryRefusal("non-finite point")
    x, y = float(raw[0]), float(raw[1])
    if not (math.isfinite(x) and math.isfinite(y)):
        raise GeometryRefusal("non-finite point")
    return (x, y)


def inset_rect(rect: Rect, margin: float) -> Rect:
    if any(isinstance(v, bool) or not isinstance(v, (int, float))
           for v in (rect.x, rect.y, rect.w, rect.h, margin)) or \
            not all(_is_finite(v) for v in
                    (rect.x, rect.y, rect.w, rect.h, margin)):
        raise GeometryRefusal("non-finite rect or margin")
    m = max(0.0, float(margin))
    if rect.w <= 2 * m or rect.h <= 2 * m:
        raise GeometryRefusal(
            f"rect {rect.w:.0f}x{rect.h:.0f} too small for "
            f"{m:.0f}px margin")
    return Rect(rect.x + m, rect.y + m,
                rect.w - 2 * m, rect.h - 2 * m)


def fit_rect(inner_w: float, inner_h: float, outer: Rect) -> Rect:
    """Largest rect of aspect inner_w:inner_h centred in outer
    (letterbox). A square drawing on a wide canvas stays square."""
    if any(isinstance(v, bool) or not isinstance(v, (int, float))
           for v in (inner_w, inner_h, outer.x, outer.y,
                     outer.w, outer.h)) or \
            not all(_is_finite(v) for v in
                    (inner_w, inner_h, outer.x, outer.y,
                     outer.w, outer.h)) or \
            inner_w <= 0 or inner_h <= 0 or \
            outer.w <= 0 or outer.h <= 0:
        raise GeometryRefusal("fit_rect needs positive sizes")
    scale = min(outer.w / inner_w, outer.h / inner_h)
    w, h = inner_w * scale, inner_h * scale
    return Rect(outer.x + (outer.w - w) / 2,
                outer.y + (outer.h - h) / 2, w, h)


def canvas_to_screen(point: Point, canvas: Rect, *,
                     clamp: bool = True) -> Point:
    """0..1 canvas point -> physical screen point. Out-of-range
    points clamp to the canvas edge by default (a stroke vertex
    authored at 1.0 must land inside, not on the scrollbar);
    ``clamp=False`` refuses instead, for validation."""
    if not isinstance(clamp, bool):
        raise GeometryRefusal("clamp must be a bool")
    x, y = _finite(point)
    if any(isinstance(v, bool) or not isinstance(v, (int, float))
           for v in (canvas.x, canvas.y, canvas.w, canvas.h)) or \
            not all(_is_finite(v) for v in
                    (canvas.x, canvas.y, canvas.w, canvas.h)) or \
            canvas.w <= 0 or canvas.h <= 0:
        raise GeometryRefusal("canvas rect has no area")
    if clamp:
        x, y = max(0.0, min(1.0, x)), max(0.0, min(1.0, y))
    elif not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
        raise GeometryRefusal(
            f"canvas point {(x, y)} outside 0..1")
    # -1: the last addressable pixel column/row of the canvas.
    return (canvas.x + x * max(0.0, canvas.w - 1),
            canvas.y + y * max(0.0, canvas.h - 1))


def screen_to_canvas(point: Point, canvas: Rect) -> Point:
    x, y = _finite(point)
    if any(isinstance(v, bool) or not isinstance(v, (int, float))
           or not _is_finite(v)
           for v in (canvas.x, canvas.y, canvas.w, canvas.h)) or \
            canvas.w <= 1 or canvas.h <= 1:
        raise GeometryRefusal("canvas rect too small to invert")
    return ((x - canvas.x) / (canvas.w - 1),
            (y - canvas.y) / (canvas.h - 1))


def map_stroke_to_canvas(points: Sequence[Point],
                         canvas: Rect) -> List[Point]:
    if isinstance(points, (str, bytes, dict, set, frozenset)) \
            or points is None:
        raise GeometryRefusal("stroke points must be a sequence")
    pts = []
    for _p in points:
        pts.append(_p)
        if len(pts) > 20000:
            raise GeometryRefusal("stroke exceeds 20000 points")
    return [canvas_to_screen(p, canvas) for p in pts]


def logical_to_physical(point: Point, monitor: Monitor) -> Point:
    """DPI-scaled logical point (relative to the monitor's
    logical origin) -> physical virtual-screen point."""
    x, y = _finite(point)
    if any(isinstance(v, bool) or not isinstance(v, (int, float))
           or not _is_finite(v) for v in (
               monitor.rect.x, monitor.rect.y,
               monitor.rect.w, monitor.rect.h)) or \
            monitor.rect.w <= 0 or monitor.rect.h <= 0:
        raise GeometryRefusal("monitor rect is not finite/positive")
    if isinstance(monitor.scale, bool) or not isinstance(
            monitor.scale, (int, float)):
        raise GeometryRefusal("implausible DPI scale")
    try:
        scale = float(monitor.scale)
    except OverflowError:
        raise GeometryRefusal("implausible DPI scale") from None
    if not (0.25 <= scale <= 8.0):
        raise GeometryRefusal(f"implausible DPI scale {scale}")
    return (monitor.rect.x + x * scale,
            monitor.rect.y + y * scale)


def physical_to_logical(point: Point, monitor: Monitor) -> Point:
    x, y = _finite(point)
    if any(isinstance(v, bool) or not isinstance(v, (int, float))
           or not _is_finite(v) for v in (
               monitor.rect.x, monitor.rect.y,
               monitor.rect.w, monitor.rect.h)) or \
            monitor.rect.w <= 0 or monitor.rect.h <= 0:
        raise GeometryRefusal("monitor rect is not finite/positive")
    if isinstance(monitor.scale, bool) or not isinstance(
            monitor.scale, (int, float)):
        raise GeometryRefusal("implausible DPI scale")
    try:
        scale = float(monitor.scale)
    except OverflowError:
        raise GeometryRefusal("implausible DPI scale") from None
    if not (0.25 <= scale <= 8.0):
        raise GeometryRefusal(f"implausible DPI scale {scale}")
    return ((x - monitor.rect.x) / scale,
            (y - monitor.rect.y) / scale)


def normalized1000_to_screen(point: Point,
                             monitors: Sequence[Monitor]) -> Point:
    x, y = _finite(point)
    if not (0.0 <= x <= 1000.0 and 0.0 <= y <= 1000.0):
        raise GeometryRefusal(
            f"normalized point {(x, y)} outside 0..1000")
    vs = virtual_screen(monitors)
    return (vs.x + x / 1000.0 * max(0.0, vs.w - 1),
            vs.y + y / 1000.0 * max(0.0, vs.h - 1))


def screen_to_normalized1000(point: Point,
                             monitors: Sequence[Monitor]) -> Point:
    x, y = _finite(point)
    vs = virtual_screen(monitors)
    if vs.w <= 1 or vs.h <= 1:
        raise GeometryRefusal("virtual screen too small")
    return ((x - vs.x) / (vs.w - 1) * 1000.0,
            (y - vs.y) / (vs.h - 1) * 1000.0)


def require_on_monitor(point: Point,
                       monitors: Sequence[Monitor]) -> Monitor:
    """The monitor a point lands on, or a refusal. With no
    monitor layout known this refuses too: unknown layout is
    not permission to draw blind (callers that genuinely have
    no layout pass no monitors to the executor instead)."""
    x, y = _finite(point)
    mon = monitor_at((x, y), monitors)
    if mon is None:
        raise GeometryRefusal(
            f"point ({x:.0f},{y:.0f}) is not on any known "
            "monitor; refusing to act into a bezel gap")
    return mon


