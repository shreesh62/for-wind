"""Continuous pointer paths: the geometry half of the motor layer.

A click is a point; drawing, dragging a slider, scrubbing a
timeline and resizing a window are *paths with a button held*.
This module turns waypoint lists (a house outline, a smile arc, a
slider track) into timed samples a pointer backend can replay:

- Velocity profiles are explicit and honest. ``minimum_jerk``
  (10t^3-15t^4+6t^5, zero velocity/acceleration at both ends) is
  the default for travel and for strokes that start/stop; a
  constant-speed ``linear`` profile (arc-length parameterised) is
  right for drawing, where easing would make line weight pool at
  corners; ``ease_in_out``/``ease_out`` cover drags that should
  settle. No tremor, no overshoot, no random settle pauses: the
  Jiwa ``humanPath`` theatre was studied and rejected (see
  NOTICE.md); a path that overshoots into a neighbouring toolbar
  button is a reliability bug, not humanity.
- Curves are real curves: quadratic/cubic Bezier and Catmull-Rom
  splines through control points, sampled by arc length so speed
  is uniform along the curve, not bunched at control points.
- Deterministic: same inputs, same samples, bit for bit. Tests
  assert endpoints, spacing, peak velocity and jerk bounds.
- Resource-light: pure stdlib maths, samples are small tuples,
  planning a whole drawing is microseconds-to-milliseconds, so
  the first action of a task is never gated on planning.

Mechanism context (original code, nothing copied): Jiwa/Opensky
(MIT) minimum-jerk glide; Cua (MIT) agent-cursor Fitts duration +
minimum-jerk/arc presentation; DeskDive/Freefall (MIT) companion
cursor. Open Interface is GPL-3.0: mechanism awareness only, no
code. See NOTICE.md.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Sequence, Tuple

Point = Tuple[float, float]

PROFILES = ("minimum_jerk", "linear", "ease_in_out", "ease_out",
            "ease_in")


def _finite(value, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    try:
        number = float(value)
    except OverflowError:
        raise ValueError(f"{name} must be a finite number") from None
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    if ("point" in name or "center" in name or "start" in name
            or "end" in name or name == "bounds") \
            and abs(number) > 10_000_000:
        # Huge-but-finite coordinates overflow to inf/nan
        # geometry; durations/lengths clamp instead (pinned).
        raise ValueError(f"{name} must be a finite number")
    return number


def _clamp01(t: float) -> float:
    return max(0.0, min(1.0, _finite(t, "t")))


def profile_value(profile: str, t: float) -> float:
    """Eased progress 0..1 for ``profile`` at normalised time t."""
    t = _clamp01(t)
    if profile == "linear":
        return t
    if profile == "minimum_jerk":
        return t * t * t * (10.0 + t * (-15.0 + 6.0 * t))
    if profile == "ease_in_out":
        return t * t * (3.0 - 2.0 * t)          # smoothstep
    if profile == "ease_out":
        return 1.0 - (1.0 - t) ** 3
    if profile == "ease_in":
        return t ** 3
    raise ValueError(f"unknown velocity profile {profile!r}; "
                     f"expected one of {PROFILES}")


def profile_derivative(profile: str, t: float) -> float:
    """d(progress)/d(t); peak speed factor over mean speed."""
    t = _clamp01(t)
    if profile == "linear":
        return 1.0
    if profile == "minimum_jerk":
        return 30.0 * t * t * (1.0 - t) ** 2    # peak 1.875 at .5
    if profile == "ease_in_out":
        return 6.0 * t * (1.0 - t)              # peak 1.5
    if profile == "ease_out":
        return 3.0 * (1.0 - t) ** 2             # peak 3 at start
    if profile == "ease_in":
        return 3.0 * t * t
    raise ValueError(f"unknown velocity profile {profile!r}")


def fitts_duration_ms(distance_px: float,
                      target_width_px: float = 48.0, *,
                      min_ms: float = 90.0,
                      max_ms: float = 900.0) -> float:
    """Fitts-flavoured travel time, clamped. Short hops snappy,
    cross-monitor trips watchable, never a fake human pause."""
    distance_px = _finite(distance_px, "distance_px")
    if distance_px < 0:
        raise ValueError("distance_px must be non-negative")
    if distance_px <= 2.0:
        return 0.0
    width = max(4.0, _finite(
        48.0 if target_width_px is None else target_width_px,
        "target_width_px"))
    min_ms = max(0.0, _finite(min_ms, "min_ms"))
    max_ms = max(min_ms, _finite(max_ms, "max_ms"))
    ms = 120.0 + 140.0 * math.log2(distance_px / width + 1.0)
    return max(min_ms, min(max_ms, ms))


def stroke_duration_ms(length_px: float, *,
                       speed_px_s: float = 900.0,
                       min_ms: float = 60.0,
                       max_ms: float = 4000.0) -> float:
    """Drawing/dragging time from path length at a steady hand
    speed. 900 px/s draws a house side in well under a second
    without outrunning Paint's stroke rasteriser."""
    length_px = _finite(length_px, "length_px")
    if length_px < 0:
        raise ValueError("length_px must be non-negative")
    if length_px <= 0.5:
        return 0.0
    speed = max(50.0, _finite(speed_px_s, "speed_px_s"))
    min_ms = max(0.0, _finite(min_ms, "min_ms"))
    max_ms = max(min_ms, _finite(max_ms, "max_ms"))
    return max(min_ms, min(max_ms, length_px / speed * 1000.0))


# ------------------------------------------------------------ polylines
def polyline_length(points: Sequence[Point]) -> float:
    if isinstance(points, (str, bytes, dict, set, frozenset)) or points is None:
        raise ValueError("path points must be a sequence of points")
    raw = []
    for p in points:
        raw.append(p)
        if len(raw) > 20000:
            raise ValueError("path exceeds 20000 points")
    pts = [(_finite(p[0], "point x"),
            _finite(p[1], "point y")) for p in raw]
    return sum(math.hypot(b[0] - a[0], b[1] - a[1])
               for a, b in zip(pts, pts[1:]))


def dedupe(points: Sequence[Point],
           eps: float = 1e-6) -> List[Point]:
    # eps is in the points' own units: canvas_norm strokes have
    # legitimate spacing under 0.01, so only exact duplicates go.
    eps = _finite(eps, "eps")
    if eps < 0:
        raise ValueError("eps must be non-negative")
    if isinstance(points, (str, bytes, dict, set, frozenset)) or points is None:
        raise ValueError("path points must be a sequence of points")
    out: List[Point] = []
    count = 0
    for p in points:
        count += 1
        if count > 20000:
            raise ValueError("path exceeds 20000 points")
        pt = (_finite(p[0], "point x"), _finite(p[1], "point y"))
        if not (math.isfinite(pt[0]) and math.isfinite(pt[1])):
            raise ValueError(f"non-finite point {p!r}")
        if not out or math.hypot(pt[0] - out[-1][0],
                                 pt[1] - out[-1][1]) > eps:
            out.append(pt)
    return out


def simplify_polyline(points: Sequence[Point], *,
                      tolerance_px: float = 1.5) -> List[Point]:
    """Ramer-Douglas-Peucker: freehand input -> few waypoints,
    shape preserved within tolerance. Iterative (no recursion
    limit on long scribbles)."""
    tolerance_px = _finite(tolerance_px, "tolerance_px")
    if tolerance_px < 0:
        raise ValueError("tolerance_px must be non-negative")
    pts = dedupe(points)
    if len(pts) < 3 or tolerance_px == 0:
        return pts
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        lo, hi = stack.pop()
        ax, ay = pts[lo]
        bx, by = pts[hi]
        dx, dy = bx - ax, by - ay
        norm = math.hypot(dx, dy)
        worst, worst_i = tolerance_px, -1
        for i in range(lo + 1, hi):
            px, py = pts[i]
            if norm == 0:
                dist = math.hypot(px - ax, py - ay)
            else:
                dist = abs(dy * px - dx * py + bx * ay
                           - by * ax) / norm
            if dist > worst:
                worst, worst_i = dist, i
        if worst_i > 0:
            keep[worst_i] = True
            stack.append((lo, worst_i))
            stack.append((worst_i, hi))
    return [p for p, k in zip(pts, keep) if k]


def chaikin_smooth(points: Sequence[Point], *,
                   iterations: int = 2,
                   closed: bool = False) -> List[Point]:
    """Corner-cutting smoothing for freehand strokes. Endpoints
    preserved for open strokes; closed strokes stay closed."""
    pts = dedupe(points)
    if not isinstance(closed, bool):
        raise ValueError("closed must be a bool")
    iterations = int(_finite(iterations, "iterations"))
    if iterations < 0 or iterations > 12 or \
            len(pts) * (2 ** max(0, iterations)) > 20000:
        raise ValueError(
            "smoothing would exceed 20000 points")
    for _ in range(iterations):
        if len(pts) < 3:
            break
        out: List[Point] = [] if closed else [pts[0]]
        pairs = list(zip(pts, pts[1:]))
        if closed:
            pairs.append((pts[-1], pts[0]))
        for a, b in pairs:
            out.append((a[0] * 0.75 + b[0] * 0.25,
                        a[1] * 0.75 + b[1] * 0.25))
            out.append((a[0] * 0.25 + b[0] * 0.75,
                        a[1] * 0.25 + b[1] * 0.75))
        if not closed:
            out.append(pts[-1])
        pts = out
    return pts


# --------------------------------------------------------------- curves
def quadratic_bezier(p0: Point, p1: Point, p2: Point,
                     t: float) -> Point:
    # Points may be lists (unhashable): validate, never set().
    for point in (p0, p1, p2):
        _finite(point[0], "point x")
        _finite(point[1], "point y")
    for point in (p0, p1, p2):
        _finite(point[0], "point x")
        _finite(point[1], "point y")
    t = _clamp01(t)
    u = 1.0 - t
    return (u * u * p0[0] + 2 * u * t * p1[0] + t * t * p2[0],
            u * u * p0[1] + 2 * u * t * p1[1] + t * t * p2[1])


def cubic_bezier(p0: Point, p1: Point, p2: Point, p3: Point,
                 t: float) -> Point:
    for point in (p0, p1, p2, p3):
        _finite(point[0], "point x")
        _finite(point[1], "point y")
    t = _clamp01(t)
    u = 1.0 - t
    a, b, c, d = u ** 3, 3 * u * u * t, 3 * u * t * t, t ** 3
    return (a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0],
            a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1])


def catmull_rom(points: Sequence[Point], *,
                samples_per_segment: int = 16,
                closed: bool = False) -> List[Point]:
    """Spline through every waypoint (unlike Bezier control
    points, which the curve only approaches). Endpoints are
    duplicated for open splines so the curve starts/ends exactly
    on the first/last waypoint."""
    pts = dedupe(points)
    if not isinstance(closed, bool):
        raise ValueError("closed must be a bool")
    if len(pts) < 3:
        return pts
    n = int(_finite(samples_per_segment,
                    "samples_per_segment"))
    if n < 2 or n * max(1, len(pts)) > 20000:
        raise ValueError(
            "spline would exceed 20000 points")
    if closed:
        ext = [pts[-1]] + pts + [pts[0], pts[1]]
        segments = len(pts)
    else:
        ext = [pts[0]] + pts + [pts[-1]]
        segments = len(pts) - 1
    out: List[Point] = []
    for s in range(segments):
        p0, p1, p2, p3 = ext[s:s + 4]
        for i in range(n):
            t = i / n
            t2, t3 = t * t, t * t * t
            out.append(tuple(
                0.5 * ((2 * p1[k])
                       + (-p0[k] + p2[k]) * t
                       + (2 * p0[k] - 5 * p1[k] + 4 * p2[k]
                          - p3[k]) * t2
                       + (-p0[k] + 3 * p1[k] - 3 * p2[k]
                          + p3[k]) * t3)
                for k in (0, 1)))
    out.append(pts[0] if closed else pts[-1])
    return out


def arc_points(center: Point, rx: float, ry: float, *,
               start_deg: float = 0.0, end_deg: float = 360.0,
               spacing_px: float = 4.0) -> List[Point]:
    """Ellipse/arc waypoints at roughly uniform spacing."""
    rx = _finite(rx, "rx")
    ry = _finite(ry, "ry")
    if rx < 0 or ry < 0:
        raise ValueError("arc radii must be non-negative")
    spacing_px = _finite(spacing_px, "spacing_px")
    if spacing_px <= 0:
        raise ValueError("spacing_px must be positive")
    if rx > 10_000_000 or ry > 10_000_000:
        raise ValueError("arc radii too large")
    _start = _finite(start_deg, "start_deg")
    _end = _finite(end_deg, "end_deg")
    if abs(_start) > 36000 or abs(_end) > 36000:
        raise ValueError("arc angles too large")
    sweep = math.radians(_end - _start)
    approx = max(rx, ry) * abs(sweep)
    steps = max(2, int(math.ceil(approx / spacing_px)))
    if steps > 20000:
        raise ValueError("arc would exceed 20000 points")
    cx, cy = (_finite(center[0], "center x"),
              _finite(center[1], "center y"))
    return [(cx + rx * math.cos(math.radians(start_deg)
                                 + sweep * i / steps),
             cy + ry * math.sin(math.radians(start_deg)
                                 + sweep * i / steps))
            for i in range(steps + 1)]


# -------------------------------------------------------------- samples
@dataclass(frozen=True)
class PathSample:
    t_ms: float
    x: float
    y: float
    # Instantaneous speed along the path, px/s (telemetry/tests).
    speed_px_s: float = 0.0

    @property
    def point(self) -> Point:
        return (self.x, self.y)

    def to_dict(self) -> dict:
        return {"t_ms": round(self.t_ms, 2), "x": round(self.x, 2),
                "y": round(self.y, 2),
                "speed_px_s": round(self.speed_px_s, 1)}


@dataclass(frozen=True)
class PathTelemetry:
    length_px: float
    duration_ms: float
    samples: int
    max_step_px: float
    peak_speed_px_s: float
    mean_speed_px_s: float
    profile: str

    def to_dict(self) -> dict:
        return {"length_px": round(self.length_px, 1),
                "duration_ms": round(self.duration_ms, 1),
                "samples": self.samples,
                "max_step_px": round(self.max_step_px, 2),
                "peak_speed_px_s": round(self.peak_speed_px_s, 1),
                "mean_speed_px_s": round(self.mean_speed_px_s, 1),
                "profile": self.profile}


def _point_at_arclength(pts: Sequence[Point],
                        cumulative: Sequence[float],
                        dist: float) -> Point:
    if dist <= 0:
        return pts[0]
    if dist >= cumulative[-1]:
        return pts[-1]
    lo, hi = 0, len(cumulative) - 1
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if cumulative[mid] <= dist:
            lo = mid
        else:
            hi = mid
    seg = cumulative[hi] - cumulative[lo]
    f = (dist - cumulative[lo]) / seg if seg > 0 else 0.0
    a, b = pts[lo], pts[hi]
    return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)


def plan_samples(points: Sequence[Point], *,
                 duration_ms: float = None,
                 profile: str = "minimum_jerk",
                 fps: float = 120.0,
                 max_step_px: float = None,
                 speed_px_s: float = 900.0) -> List[PathSample]:
    """Timed samples along a waypoint path.

    Sample count is the max of the frame-rate count and the
    ``max_step_px`` count, so a fast long stroke still emits
    closely-spaced points (no gaps in Paint) while a short move
    stays a handful of frames. First sample is the exact start
    at t=0 (first action latency is planning, not waiting);
    last sample is the exact end.
    """
    if profile not in PROFILES:
        raise ValueError(f"unknown velocity profile {profile!r}")
    pts = dedupe(points)
    if not pts:
        raise ValueError("path needs at least one point")
    if len(pts) == 1:
        return [PathSample(0.0, pts[0][0], pts[0][1], 0.0)]
    cumulative = [0.0]
    for a, b in zip(pts, pts[1:]):
        cumulative.append(cumulative[-1]
                          + math.hypot(b[0] - a[0], b[1] - a[1]))
    length = cumulative[-1]
    if duration_ms is None:
        duration_ms = stroke_duration_ms(length,
                                         speed_px_s=speed_px_s)
    duration_ms = _finite(duration_ms, "duration_ms")
    if duration_ms == 0 and length > 0.5:
        # A real path in zero time is a teleport with
        # fabricated zero speed, never a plan.
        raise ValueError("duration_ms must be positive for a path")
    if duration_ms < 0 or duration_ms > 600_000:
        raise ValueError("duration_ms outside 0..600000")
    fps = max(10.0, min(480.0, _finite(
        120.0 if fps is None else fps, "fps")))
    steps = int(round(duration_ms / 1000.0 * fps))
    if max_step_px is not None:
        max_step = _finite(max_step_px, "max_step_px")
        if max_step <= 0:
            raise ValueError("max_step_px must be positive")
        # Eased profiles move fastest mid-path; spacing by
        # mean step alone can still gap there.
        peak = max(1.0, profile_derivative(profile, 0.5),
                   profile_derivative(profile, 0.0))
        needed = int(math.ceil(
            length * peak / max(0.25, max_step)))
        if needed > 20000:
            raise ValueError(
                "path cannot meet max_step_px within "
                "20000 samples; refusing a gapped stroke")
        steps = max(steps, needed)
    if steps > 20000:
        raise ValueError("path would exceed 20000 samples")
    steps = max(1, steps)
    samples: List[PathSample] = []
    for i in range(steps + 1):
        t = i / steps
        progress = profile_value(profile, t)
        x, y = _point_at_arclength(pts, cumulative,
                                   length * progress)
        if i == 0:
            x, y = pts[0]
        elif i == steps:
            x, y = pts[-1]
        speed = 0.0
        if duration_ms > 0:
            speed = (length * profile_derivative(profile, t)
                     / (duration_ms / 1000.0))
        samples.append(PathSample(duration_ms * t, x, y, speed))
    return samples


def telemetry(samples: Sequence[PathSample],
              profile: str = "") -> PathTelemetry:
    from friday.secrets_text import redact
    profile = redact(profile[:200])[:64] \
        if isinstance(profile, str) else ""
    if not isinstance(samples, (list, tuple)) \
            or len(samples) > 20001:
        # Truncated telemetry is unknown, not a partial path
        # with fabricated length/duration/count.
        return PathTelemetry(0, 0, 0, 0, 0, 0, profile)
    def _ok(s):
        try:
            return all(isinstance(v, (int, float))
                       and not isinstance(v, bool)
                       and math.isfinite(float(v))
                       for v in (s.t_ms, s.x, s.y, s.speed_px_s))
        except (AttributeError, OverflowError):
            return False
    if not all(_ok(s) for s in samples):
        # Dropping an invalid sample would fabricate the
        # remaining path's length/duration.
        return PathTelemetry(0, 0, 0, 0, 0, 0, profile)
    if not samples:
        return PathTelemetry(0, 0, 0, 0, 0, 0, profile)
    if any(b.t_ms < a.t_ms for a, b in zip(samples, samples[1:])) \
            or any(s.speed_px_s < 0 for s in samples):
        # Non-monotonic time / negative speed is corrupt
        # telemetry, not a zero-duration path.
        return PathTelemetry(0, 0, 0, 0, 0, 0, profile)
    steps = [math.hypot(b.x - a.x, b.y - a.y)
             for a, b in zip(samples, samples[1:])]
    length = sum(steps)
    duration = max(0.0, samples[-1].t_ms - samples[0].t_ms)
    if not all(math.isfinite(v) for v in (
            length, duration,
            max(steps) if steps else 0.0,
            max((s.speed_px_s for s in samples), default=0.0))):
        # Finite-but-huge coordinates overflowed: unknown,
        # never inf/NaN telemetry.
        return PathTelemetry(0, 0, 0, 0, 0, 0, profile)
    return PathTelemetry(
        length_px=length, duration_ms=duration,
        samples=len(samples),
        max_step_px=max(steps) if steps else 0.0,
        peak_speed_px_s=max((s.speed_px_s for s in samples),
                            default=0.0),
        mean_speed_px_s=(length / (duration / 1000.0)
                         if duration > 0 else 0.0),
        profile=profile)


def travel_samples(start: Point, end: Point, *,
                   target_width_px: float = 48.0,
                   fps: float = 120.0,
                   fast: bool = False,
                   arc_height_px: float = None,
                   bounds=None) -> List[PathSample]:
    """Button-up travel to a target: minimum-jerk, gently arced
    (presentation), exact arrival, intermediate points clamped
    to ``bounds`` (x, y, w, h) so the arc never leaves the
    virtual screen. ``fast`` caps at the 198ms Jiwa glide."""
    start = (_finite(start[0], "start x"),
             _finite(start[1], "start y"))
    end = (_finite(end[0], "end x"),
           _finite(end[1], "end y"))
    dx, dy = end[0] - start[0], end[1] - start[1]
    dist = math.hypot(dx, dy)
    if dist <= 2.0:
        return [PathSample(0.0, end[0], end[1], 0.0)]
    duration = fitts_duration_ms(dist, target_width_px)
    if fast is True:
        duration = min(duration, 198.0)
    bow = (min(90.0, dist * 0.14) if arc_height_px is None
           else max(0.0, _finite(arc_height_px,
                                 "arc_height_px")))
    px, py = -dy / dist, dx / dist
    if py > 0:
        px, py = -px, -py
    waypoints = []
    for i in range(17):
        t = i / 16
        lift = math.sin(math.pi * t) * bow
        x = start[0] + dx * t + px * lift
        y = start[1] + dy * t + py * lift
        if bounds is not None and 0 < i < 16:
            bx, by, bw, bh = (
                _finite(v, "bounds") for v in bounds)
            if bw < 1 or bh < 1:
                raise ValueError("bounds has no area")
            x = min(bx + bw - 1, max(bx, x))
            y = min(by + bh - 1, max(by, y))
        waypoints.append((x, y))
    waypoints[0], waypoints[-1] = (float(start[0]), float(start[1])), \
        (float(end[0]), float(end[1]))
    return plan_samples(waypoints, duration_ms=duration,
                        profile="minimum_jerk", fps=fps)
