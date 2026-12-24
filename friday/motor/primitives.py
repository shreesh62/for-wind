"""General held-button primitives beyond drawing.

Drag/drop, sliders, timeline scrubbing, canvas selection,
resize handles and scrollbar thumbs are the same motor skill
with different geometry and different settle behaviour:

- Pick-up hold: many apps (file managers, editors) only start
  a drag after the button is down and the pointer moves a few
  px, or after a short hold. Primitives move a threshold step
  first, then travel -- never teleport with the button held.
- Drop settle: pause on the target before releasing so drop
  targets highlight/register; releasing mid-flight is how
  files land in the wrong folder.
- Sliders/timelines: value -> position is linear in the track
  rect (inset by thumb radius); the path is minimum-jerk so
  the thumb eases into the value instead of overshooting it.
  The caller verifies by reading the value back -- position
  sent is not value set.
- All primitives are foreground plans in screen space, built
  from observed rects. No rect, no plan: guessing a slider
  track from a screenshot label is refused upstream.
"""
from __future__ import annotations

import math
from typing import Sequence, Tuple

from friday.motor.paths import Point, arc_points
from friday.motor.plan import MotorPlan, MotorRefusal, Stroke, StrokeStyle, stroke_step
from friday.overlay.geometry import Rect

_DRAG_STYLE = StrokeStyle(tool="drag", color="black", size_px=1)


def _drag_stroke(points, label, *, profile="minimum_jerk",
                 speed=1400.0, hold_down_ms=120.0,
                 hold_up_ms=160.0, button="left",
                 duration_ms=None) -> Stroke:
    return Stroke(points=list(points), label=label,
                  style=_DRAG_STYLE, button=button,
                  profile=profile, speed_px_s=speed,
                  hold_down_ms=hold_down_ms,
                  hold_up_ms=hold_up_ms,
                  duration_ms=duration_ms)


def _with_pickup(start: Point, end: Point,
                 threshold_px: float = 6.0) -> list:
    """Insert a small first move toward the target so drag
    detection (which waits for movement past a threshold)
    fires before the main travel."""
    dx, dy = end[0] - start[0], end[1] - start[1]
    dist = math.hypot(dx, dy)
    if dist <= threshold_px * 2:
        return [start, end]
    return [start,
            (start[0] + dx / dist * threshold_px,
             start[1] + dy / dist * threshold_px),
            end]


def _fin(v) -> bool:
    try:
        return not isinstance(v, bool) and \
            isinstance(v, (int, float)) and math.isfinite(float(v))
    except OverflowError:
        return False


def _finite_point(p, name="point"):
    try:
        raw = (p[0], p[1])
    except Exception:
        raise MotorRefusal(f"{name} is not a point")
    if not all(_fin(v) for v in raw):
        raise MotorRefusal(f"{name} must be finite")
    return (float(raw[0]), float(raw[1]))


def drag_drop_plan(start: Point, end: Point, *,
                   label: str = "drag and drop",
                   via: Sequence[Point] = (),
                   button: str = "left") -> MotorPlan:
    start, end = _finite_point(start), _finite_point(end)
    if isinstance(via, (str, bytes, dict, set, frozenset)) or via is None:
        raise MotorRefusal("drag via must be a sequence of points")
    via_list = []
    for _p in via:
        via_list.append(_p)
        if len(via_list) > 1000:
            raise MotorRefusal("drag via exceeds 1000 points")
    via = [_finite_point(p, "via point") for p in via_list]
    points = _with_pickup(start, via[0] if via else end)
    points += list(via) + [end]
    return MotorPlan(
        name=label, delivery="foreground", space="screen",
        steps=[stroke_step(_drag_stroke(points, label,
                                        button=button))])


def slider_plan(track: Rect, from_value: float, to_value: float,
                *, minimum: float = 0.0, maximum: float = 1.0,
                orientation: str = "horizontal",
                thumb_px: float = 14.0,
                label: str = "slider") -> MotorPlan:
    """Drag a slider thumb from one value to another. Values
    clamp to [minimum, maximum]; a no-op move is refused so a
    caller cannot claim it changed something it did not."""
    if any(isinstance(v, bool) or not isinstance(v, (int, float))
           for v in (minimum, maximum, from_value, to_value,
                     track.x, track.y, track.w, track.h, thumb_px)) or \
            not all(_fin(v) for v in (
                minimum, maximum, from_value, to_value,
                track.x, track.y, track.w, track.h, thumb_px)):
        raise MotorRefusal("slider values must be finite")
    if maximum <= minimum:
        raise MotorRefusal("slider maximum must exceed minimum")
    if track.w <= 0 or track.h <= 0 or thumb_px <= 0:
        raise MotorRefusal("slider track has no area")
    lo, hi = float(minimum), float(maximum)
    a = max(lo, min(hi, float(from_value)))
    b = max(lo, min(hi, float(to_value)))
    if abs(b - a) < (hi - lo) * 0.001:
        raise MotorRefusal(
            f"slider already at {a:g}; refusing a no-op drag")
    fa, fb = (a - lo) / (hi - lo), (b - lo) / (hi - lo)
    inset = min(thumb_px / 2, track.w / 4, track.h / 4)
    if orientation == "horizontal":
        y = track.y + track.h / 2
        x0 = track.x + inset + fa * max(0.0, track.w - 2 * inset)
        x1 = track.x + inset + fb * max(0.0, track.w - 2 * inset)
        start, end = (x0, y), (x1, y)
    elif orientation == "vertical":
        # Vertical sliders: maximum at the top.
        x = track.x + track.w / 2
        y0 = track.y + inset + (1 - fa) * max(
            0.0, track.h - 2 * inset)
        y1 = track.y + inset + (1 - fb) * max(
            0.0, track.h - 2 * inset)
        start, end = (x, y0), (x, y1)
    else:
        raise MotorRefusal(
            f"unknown slider orientation {orientation!r}")
    return MotorPlan(
        name=f"{label} {a:g} -> {b:g}", delivery="foreground",
        space="screen",
        steps=[stroke_step(_drag_stroke(
            _with_pickup(start, end, 4.0),
            f"{label} to {b:g}", speed=900.0,
            hold_down_ms=80.0, hold_up_ms=120.0))])


def resize_plan(handle: Point, delta: Tuple[float, float], *,
                label: str = "resize") -> MotorPlan:
    """Drag a resize handle by (dx, dy). Zero delta refused."""
    handle = _finite_point(handle, "handle")
    delta = _finite_point(delta, "delta")
    if abs(delta[0]) < 1 and abs(delta[1]) < 1:
        raise MotorRefusal("resize delta is zero; refusing")
    end = (handle[0] + delta[0], handle[1] + delta[1])
    return MotorPlan(
        name=label, delivery="foreground", space="screen",
        steps=[stroke_step(_drag_stroke(
            _with_pickup(handle, end), label, speed=800.0,
            hold_down_ms=100.0, hold_up_ms=200.0))])


def rotate_plan(center: Point, radius: float,
                from_deg: float, to_deg: float, *,
                label: str = "rotate") -> MotorPlan:
    """Drag around a centre (rotation handles, dials, knobs)."""
    center = _finite_point(center, "center")
    if any(isinstance(v, bool) or not isinstance(v, (int, float))
           for v in (radius, from_deg, to_deg)) or \
            not all(_fin(v) for v in (radius, from_deg, to_deg)):
        raise MotorRefusal("rotate values must be finite")
    if radius < 8:
        raise MotorRefusal("rotate radius too small to drag")
    if abs(to_deg - from_deg) < 1 or abs(to_deg - from_deg) > 3600:
        raise MotorRefusal("rotate sweep is zero; refusing")
    pts = arc_points(center, radius, radius, start_deg=from_deg,
                     end_deg=to_deg, spacing_px=6.0)
    return MotorPlan(
        name=label, delivery="foreground", space="screen",
        steps=[stroke_step(_drag_stroke(
            pts, label, profile="ease_in_out", speed=700.0))])
