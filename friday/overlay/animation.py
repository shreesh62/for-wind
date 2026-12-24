"""Human-like virtual-cursor motion: easing, paths, frame sampling.

The Skydive-alternative feel Shreesh asked for is mostly this: a
distinct second cursor that *travels* to the target with smooth,
eased, slightly arced motion, settles, then clicks/types/scrolls --
instead of teleporting or moving the user's real pointer.

Motion model (original implementation):
- Minimum-jerk easing (the trajectory human hands approximate):
  zero velocity and acceleration at both ends.
- Duration from Fitts's law over distance/target width, clamped so
  short hops stay snappy and cross-monitor trips stay watchable.
- A gentle perpendicular arc whose height scales with distance and
  is capped, so the path reads as a hand movement, not a ruler line.
  The arc always returns to the exact target: the final frame is the
  target centre, bit for bit.
- Deterministic: same inputs, same frames.  No randomness, so tests
  can assert endpoints, monotonic progress and velocity bounds.
- Intermediate frames are clamped to the known virtual-screen
  bounds so the arc never leaves the display; exact start/arrival
  always win over the clamp.  No overshoot, no tremor: overshoot
  into a neighbouring toolbar button is a reliability bug (the
  Jiwa humanPath theatre was studied and rejected; see glide_path
  for the Jiwa mechanism that was adopted).

Reduced motion collapses travel to a short fade in place; the label
and highlight still appear so the action stays legible.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Sequence, Tuple

Point = Tuple[float, float]


def _num(value, name):
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    try:
        number = float(value)
    except OverflowError:
        raise ValueError(
            f"{name} must be a finite number") from None
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    return number


def _point(p, name="point"):
    try:
        point = (_num(p[0], name), _num(p[1], name))
        if abs(point[0]) > 1_000_000 or abs(point[1]) > 1_000_000:
            raise ValueError(f"{name} must be a finite point")
        return point
    except (TypeError, IndexError, KeyError) as exc:
        raise ValueError(f"{name} must be a finite point") from exc


def _clamp01(t) -> float:
    if isinstance(t, bool) or not isinstance(t, (int, float)):
        return 0.0
    try:
        value = float(t)
    except OverflowError:
        return 1.0 if t > 0 else 0.0
    return max(0.0, min(1.0, value)) if math.isfinite(value) else 0.0


def minimum_jerk(t: float) -> float:
    """10t^3 - 15t^4 + 6t^5, clamped to [0, 1]."""
    t = _clamp01(t)
    return t * t * t * (10.0 + t * (-15.0 + 6.0 * t))


def ease_out_cubic(t: float) -> float:
    t = _clamp01(t)
    return 1.0 - (1.0 - t) ** 3


def travel_duration_ms(distance_px: float, target_width_px: float = 48.0,
                       *, fast: bool = False,
                       reduced_motion: bool = False) -> float:
    """Fitts-flavoured duration.  ``fast`` is the routine-replay cap:
    a learned routine still shows the cursor arriving, briefly."""
    distance_px = _num(distance_px, "distance_px")
    if distance_px < 0:
        raise ValueError("distance_px must be non-negative")
    if reduced_motion is True:
        return 60.0
    if distance_px <= 2.0:
        return 0.0
    width = max(8.0, _num(
        48.0 if target_width_px is None else target_width_px,
        "target_width_px"))
    index = math.log2(distance_px / width + 1.0)
    ms = 140.0 + 130.0 * index
    if fast is True:
        ms = min(ms, 240.0)
    return max(160.0, min(900.0, ms))


@dataclass(frozen=True)
class CursorFrame:
    t_ms: float
    x: float
    y: float
    # Heading in degrees, for tilting the cursor glyph along travel.
    angle_deg: float = -35.0
    # 0..1 travel progress (eased), for trail/opacity shaping.
    progress: float = 0.0
    scale: float = 1.0       # press squash / arrival settle
    opacity: float = 1.0

    def to_dict(self) -> dict:
        def _v(value, places, default=0.0):
            try:
                return round(_num(value, "frame"), places)
            except Exception:
                return default
        return {"t_ms": max(0.0, _v(self.t_ms, 2)),
                "x": _v(self.x, 2),
                "y": _v(self.y, 2),
                "angle_deg": _v(self.angle_deg, 2, -35.0),
                "progress": max(0.0, min(1.0,
                                         _v(self.progress, 4))),
                "scale": max(0.0, min(4.0,
                                      _v(self.scale, 4, 1.0))),
                "opacity": max(0.0, min(1.0,
                                        _v(self.opacity, 4, 1.0)))}


def plan_path(start: Point, end: Point, *,
              target_width_px: float = 48.0,
              fps: float = 60.0,
              fast: bool = False,
              reduced_motion: bool = False,
              arc: bool = True,
              bounds=None) -> List[CursorFrame]:
    """Frames from ``start`` to ``end`` inclusive.

    Always at least one frame (the target).  With reduced motion the
    cursor fades in at the target over ~60 ms and never travels.
    """
    fps = max(10.0, min(240.0, _num(
        60.0 if fps is None else fps, "fps")))
    start, end = _point(start, "start"), _point(end, "end")
    if bounds is not None:
        if not isinstance(bounds, (list, tuple)) or len(bounds) != 4:
            raise ValueError("bounds must be (x, y, w, h)")
        bx, by, bw, bh = (_num(v, "bounds") for v in bounds)
        if bw < 1 or bh < 1:
            raise ValueError("bounds has no area")
        bounds = (bx, by, bw, bh)
    dx, dy = end[0] - start[0], end[1] - start[1]
    dist = math.hypot(dx, dy)
    duration = travel_duration_ms(
        dist, target_width_px, fast=fast,
        reduced_motion=reduced_motion)
    if reduced_motion is True or dist <= 2.0 or duration <= 0:
        steps = max(1, int(round(duration / 1000.0 * fps))) \
            if reduced_motion is True else 1
        return [CursorFrame(
            t_ms=duration * i / steps, x=end[0], y=end[1],
            progress=1.0,
            opacity=(i + 1) / (steps + 1)
            if reduced_motion is True else 1.0)
            for i in range(steps + 1)]
    steps = max(2, int(round(duration / 1000.0 * fps)))
    # Perpendicular unit vector; arc bows "uphill" (toward the top of
    # the screen) like a hand lifting slightly, capped at 90 px.
    px, py = -dy / dist, dx / dist
    if py > 0:
        px, py = -px, -py
    bow = min(90.0, dist * 0.14) if arc is True else 0.0
    frames: List[CursorFrame] = []
    prev = start
    for i in range(steps + 1):
        t = i / steps
        e = minimum_jerk(t)
        # sin(pi*t) arc: zero at both ends, peak mid-flight.
        lift = math.sin(math.pi * t) * bow
        x = start[0] + dx * e + px * lift
        y = start[1] + dy * e + py * lift
        if bounds is not None and 0 < i < steps:
            bx, by, bw, bh = bounds
            x = min(bx + bw - 1, max(bx, x))
            y = min(by + bh - 1, max(by, y))
        if i == steps:
            x, y = end  # exact arrival, no easing residue
        if i == 0:
            x, y = start
        vx, vy = x - prev[0], y - prev[1]
        angle = math.degrees(math.atan2(vy, vx)) + 35.0 \
            if (vx or vy) else -35.0
        # Slight settle squash in the last 15% of travel.
        scale = 1.0 - 0.08 * max(0.0, (t - 0.85) / 0.15)
        frames.append(CursorFrame(
            t_ms=duration * t, x=x, y=y, angle_deg=angle,
            progress=e, scale=scale,
            opacity=min(1.0, 0.35 + 0.65 * t * 3)))
        prev = (x, y)
    return frames


def glide_duration_ms(distance_px: float, *, slow: bool = False) -> float:
    """Jiwa glide timing (AryaBandhu/jiwa v0.9.2 pointer-tracking,
    MIT, Opensky derivative; mechanism reimplemented): fast enough
    to feel instant, smooth enough to follow with the eye."""
    distance_px = _num(distance_px, "distance_px")
    if distance_px < 0:
        raise ValueError("distance_px must be non-negative")
    if distance_px <= 2.0:
        return 0.0
    cap = 330.0 if slow is True else 198.0
    return min(cap, 35.0 + math.sqrt(distance_px) * 4.7)


def glide_path(start: Point, end: Point, *, fps: float = 60.0,
               slow: bool = False, reduced_motion: bool = False,
               bounds=None) -> List[CursorFrame]:
    """Straight-line minimum-jerk glide, segment-contained.

    Every frame lies on the start->end segment (never overshoots
    into a neighbouring control), duration is capped at 198 ms
    (330 slow), and the final frame is the exact target.  This is
    the foreground/routine movement; plan_path's arced travel is
    the watchable virtual-cursor presentation.  Reduced motion
    collapses to the target, like plan_path.
    """
    fps = max(10.0, min(240.0, _num(
        60.0 if fps is None else fps, "fps")))
    start, end = _point(start, "start"), _point(end, "end")
    if bounds is not None:
        if not isinstance(bounds, (list, tuple)) or len(bounds) != 4:
            raise ValueError("bounds must be (x, y, w, h)")
        bx, by, bw, bh = (_num(v, "bounds") for v in bounds)
        if bw < 1 or bh < 1:
            raise ValueError("bounds has no area")
        bounds = (bx, by, bw, bh)
    dx, dy = end[0] - start[0], end[1] - start[1]
    dist = math.hypot(dx, dy)
    duration = glide_duration_ms(dist, slow=slow)
    if reduced_motion is True or dist <= 2.0 or duration <= 0:
        return [CursorFrame(t_ms=0.0, x=end[0], y=end[1],
                            progress=1.0)]
    steps = max(2, int(round(duration / 1000.0 * fps)))
    frames: List[CursorFrame] = []
    prev = start
    for i in range(steps + 1):
        t = i / steps
        e = minimum_jerk(t)
        x, y = start[0] + dx * e, start[1] + dy * e
        if bounds is not None and 0 < i < steps:
            bx, by, bw, bh = bounds
            x = min(bx + bw - 1, max(bx, x))
            y = min(by + bh - 1, max(by, y))
        if i == 0:
            x, y = start
        if i == steps:
            x, y = end
        vx, vy = x - prev[0], y - prev[1]
        angle = math.degrees(math.atan2(vy, vx)) + 35.0 \
            if (vx or vy) else -35.0
        frames.append(CursorFrame(
            t_ms=duration * t, x=x, y=y, angle_deg=angle,
            progress=t))
        prev = (x, y)
    return frames


def click_pulse_frames(centre: Point, *, fps: float = 60.0,
                       reduced_motion: bool = False) -> List[dict]:
    """Expanding ring(s) for a click.  Reduced motion: one static
    ring, no expansion."""
    _point(centre, "centre")
    if reduced_motion is True:
        return [{"t_ms": 0.0, "radius": 18.0, "opacity": 0.9},
                {"t_ms": 180.0, "radius": 18.0, "opacity": 0.0}]
    fps = max(10.0, min(240.0, _num(
        60.0 if fps is None else fps, "fps")))
    steps = max(2, int(round(0.42 * fps)))
    out = []
    for i in range(steps + 1):
        t = i / steps
        out.append({"t_ms": 420.0 * t,
                    "radius": 8.0 + 34.0 * ease_out_cubic(t),
                    "opacity": 0.95 * (1.0 - t)})
    return out


def trail_points(frames: Sequence[CursorFrame], *,
                 max_points: int = 14,
                 min_spacing_px: float = 6.0) -> List[dict]:
    """Decaying trail behind the cursor: recent frame positions,
    spaced out, oldest faintest.  Empty when reduced motion has
    already collapsed the path to a point."""
    try:
        max_points = _num(max_points, "max_points")
    except ValueError:
        max_points = 14
    max_points = max(0, min(100, int(max_points)))
    try:
        min_spacing_px = _num(min_spacing_px, "min_spacing_px")
        if min_spacing_px < 0:
            min_spacing_px = 6.0
    except ValueError:
        min_spacing_px = 6.0
    if not isinstance(frames, (list, tuple)):
        return []
    clean = []
    # Trail is about recent motion: keep the newest frames,
    # never a stale prefix past the cap.
    for fr in frames[-5000:]:
        try:
            x, y = _num(fr.x, "x"), _num(fr.y, "y")
        except (ValueError, AttributeError):
            continue
        if abs(x) > 1_000_000 or abs(y) > 1_000_000:
            continue  # corrupt frame, not a trail point
        clean.append(CursorFrame(t_ms=0.0, x=x, y=y))
    frames = clean
    pts: List[CursorFrame] = []
    for frame in reversed(frames):
        if not pts or math.hypot(frame.x - pts[-1].x,
                                 frame.y - pts[-1].y) \
                >= min_spacing_px:
            pts.append(frame)
        if len(pts) >= max_points:
            break
    pts.reverse()
    n = len(pts)
    return [{"x": round(p.x, 2), "y": round(p.y, 2),
             "opacity": round(0.32 * (i + 1) / n, 3)
             if n else 0.0,
             "radius": round(3.0 + 5.0 * (i + 1) / n, 2) if n else 3.0}
            for i, p in enumerate(pts[:-1])]  # head is the cursor


# Visual identity per cursor phase: colour is never the only signal
# (label + icon shape differ too), for colour-blind safety.
PHASE_STYLES = {
    "idle": {"color": "#7c6cff", "glyph": "arrow", "label": ""},
    "moving": {"color": "#39d0ff", "glyph": "arrow", "label": ""},
    "hover": {"color": "#39d0ff", "glyph": "arrow", "label": ""},
    "click": {"color": "#2ee6a8", "glyph": "arrow", "label": "Click"},
    "drag": {"color": "#39d0ff", "glyph": "hand", "label": "Dragging"},
    "draw": {"color": "#2ee6a8", "glyph": "pencil",
             "label": "Drawing"},
    "type": {"color": "#b18cff", "glyph": "ibeam", "label": "Typing"},
    "scroll": {"color": "#39d0ff", "glyph": "scroll", "label": "Scroll"},
    "key": {"color": "#b18cff", "glyph": "key", "label": "Key"},
    "wait": {"color": "#ffb454", "glyph": "hourglass",
             "label": "Waiting"},
    "success": {"color": "#2ee6a8", "glyph": "check", "label": "Done"},
    "error": {"color": "#ff6473", "glyph": "cross", "label": "Problem"},
    "approval": {"color": "#ffb454", "glyph": "hand",
                 "label": "Needs you"},
    "blocked": {"color": "#ffb454", "glyph": "hand",
                "label": "Blocked"},
}
