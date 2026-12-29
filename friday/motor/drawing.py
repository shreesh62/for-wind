"""Drawing plans in canvas-normalised space (0..1 x 0..1).

A drawing is strokes with styles, authored once and mapped onto
any canvas rect. Subjects: house, smiley, house+smiley scene,
generic shapes (rect/ellipse/line/triangle/star/heart), freehand
(smoothed user/model points), and text as vector strokes (a tiny
5x7 stroke font -- deterministic, works on any canvas app even
when its text tool cannot be found, and the letters are real
held-button strokes like a hand would make).

Layout is proportional, not pixel-hardcoded: the same plan fits
a small Paint canvas or a full-screen one, and telemetry scales
with the canvas.
"""
from __future__ import annotations

import math
from typing import List, Sequence

from friday.motor.paths import (
    Point, arc_points, catmull_rom, chaikin_smooth,
    simplify_polyline)
from friday.motor.plan import (
    MotorPlan, MotorRefusal, Stroke, StrokeStyle, group_by_style,
    stroke_step)
from friday.verdict import is_finite_number as _fin

COLORS = {
    "black": (0, 0, 0), "white": (255, 255, 255),
    "red": (237, 28, 36), "orange": (255, 127, 39),
    "yellow": (255, 242, 0), "green": (34, 177, 76),
    "blue": (0, 162, 232), "purple": (163, 73, 164),
    "pink": (255, 174, 201), "brown": (185, 122, 87),
    "gray": (127, 127, 127), "grey": (127, 127, 127),
}


def style(color: str = "black", size_px: float = 3.0,
          tool: str = "pencil") -> StrokeStyle:
    if not isinstance(color, str):
        raise MotorRefusal("unknown colour")
    name = color.strip().lower()
    if name not in COLORS:
        raise MotorRefusal(
            f"unknown colour; known: {', '.join(sorted(COLORS))}")
    return StrokeStyle(tool=tool, color=name, size_px=size_px,
                       rgb=COLORS[name])


def _point(value, what="point"):
    if not isinstance(value, (list, tuple)) or len(value) != 2 \
            or not all(_fin(v) for v in value):
        raise MotorRefusal(f"{what} must be a finite (x, y) point")
    return (float(value[0]), float(value[1]))


def _positive(value, what):
    if not _fin(value) or value <= 0:
        raise MotorRefusal(f"{what} must be finite/positive")
    return float(value)


def _stroke(points, label, color="black", size=3.0, tool="pencil",
            closed=False, profile="linear", speed=900.0):
    pts = list(points)
    # Canvas-normalised space is 0..1: a point outside it maps
    # to a held-button drag outside the canvas window, onto
    # whatever desktop/app sits there. Refuse, never clamp
    # (clamping silently draws a different shape).
    for pt in pts:
        x, y = _point(pt, "stroke point")
        if not (-1e-9 <= x <= 1.0 + 1e-9
                and -1e-9 <= y <= 1.0 + 1e-9):
            raise MotorRefusal(
                "stroke point outside the canvas (0..1)")
    return Stroke(points=pts, label=label,
                  style=style(color, size, tool), closed=closed,
                  profile=profile, speed_px_s=speed)


# ------------------------------------------------------------- shapes
def line_stroke(a: Point, b: Point, label="line", **kw) -> Stroke:
    return _stroke([a, b], label, **kw)


def rect_stroke(x: float, y: float, w: float, h: float,
                label="rectangle", **kw) -> Stroke:
    if any(isinstance(v, bool) or not isinstance(v, (int, float))
           or not _fin(v) for v in (x, y, w, h)) or \
            w <= 0 or h <= 0:
        raise MotorRefusal("rectangle needs finite positive size")
    return _stroke([(x, y), (x + w, y), (x + w, y + h),
                    (x, y + h)], label, closed=True, **kw)


def ellipse_stroke(center: Point, rx: float, ry: float,
                   label="ellipse", **kw) -> Stroke:
    pts = arc_points(center, rx, ry, spacing_px=0.01)
    return _stroke(pts, label, closed=True, **kw)


def polygon_stroke(points: Sequence[Point], label="polygon",
                   **kw) -> Stroke:
    if isinstance(points, (str, bytes, dict)) or points is None:
        raise MotorRefusal("polygon points must be a sequence")
    pts = list(points)
    if len(pts) < 3:
        raise MotorRefusal("polygon needs 3+ points")
    return _stroke(pts, label, closed=True, **kw)


def star_stroke(center: Point, r_outer: float, r_inner: float,
                points: int = 5, label="star", **kw) -> Stroke:
    if isinstance(points, bool) or not isinstance(points, int) \
            or not 3 <= points <= 64:
        raise MotorRefusal("star needs 3..64 points")
    center = _point(center, "star center")
    if not all(_fin(v) for v in (r_outer, r_inner)) or \
            r_outer <= 0 or r_inner <= 0 or r_inner > r_outer:
        raise MotorRefusal("star radii must be finite/positive")
    pts = []
    for i in range(points * 2):
        r = r_outer if i % 2 == 0 else r_inner
        a = -math.pi / 2 + i * math.pi / points
        pts.append((center[0] + r * math.cos(a),
                    center[1] + r * math.sin(a)))
    return _stroke(pts, label, closed=True, **kw)


def heart_stroke(center: Point, extent: float, label="heart",
                 **kw) -> Stroke:
    center = _point(center, "heart center")
    extent = _positive(extent, "heart extent")
    pts = []
    for i in range(49):
        t = 2 * math.pi * i / 48
        x = 16 * math.sin(t) ** 3
        y = (13 * math.cos(t) - 5 * math.cos(2 * t)
             - 2 * math.cos(3 * t) - math.cos(4 * t))
        pts.append((center[0] + x / 17 * extent,
                    center[1] - y / 17 * extent))
    return _stroke(pts, label, closed=True, **kw)


def freehand_stroke(points: Sequence[Point], label="freehand",
                    *, smooth: int = 2, simplify_px: float = 0.004,
                    **kw) -> Stroke:
    """User/model freehand points (canvas_norm) -> one smooth
    stroke. Simplify first (fewer waypoints), then Chaikin."""
    if isinstance(smooth, bool) or not isinstance(smooth, int) \
            or not 0 <= smooth <= 8:
        raise MotorRefusal("freehand smooth must be 0..8")
    if not _fin(simplify_px) or simplify_px < 0:
        raise MotorRefusal("freehand simplify must be finite/>=0")
    pts = simplify_polyline(points, tolerance_px=simplify_px)
    pts = chaikin_smooth(pts, iterations=smooth)
    if len(pts) < 2:
        raise MotorRefusal("freehand stroke needs 2+ distinct "
                           "points")
    return _stroke(pts, label, **kw)


def spline_stroke(points: Sequence[Point], label="curve",
                  *, closed: bool = False, **kw) -> Stroke:
    pts = catmull_rom(points, samples_per_segment=14,
                      closed=closed)
    return _stroke(pts, label, closed=closed, **kw)


# --------------------------------------------------------------- text
# 5x7 stroke font: each glyph is polylines in a 4x6 grid
# (x right, y down). Original coordinates, drawn as strokes.
_GLYPHS = {
    "A": [[(0, 6), (2, 0), (4, 6)], [(1, 4), (3, 4)]],
    "B": [[(0, 0), (0, 6)], [(0, 0), (3, 0), (4, 1), (4, 2),
           (3, 3), (0, 3)], [(3, 3), (4, 4), (4, 5), (3, 6),
           (0, 6)]],
    "C": [[(4, 1), (3, 0), (1, 0), (0, 1), (0, 5), (1, 6),
           (3, 6), (4, 5)]],
    "D": [[(0, 0), (0, 6)], [(0, 0), (2, 0), (4, 2), (4, 4),
           (2, 6), (0, 6)]],
    "E": [[(4, 0), (0, 0), (0, 6), (4, 6)], [(0, 3), (3, 3)]],
    "F": [[(4, 0), (0, 0), (0, 6)], [(0, 3), (3, 3)]],
    "G": [[(4, 1), (3, 0), (1, 0), (0, 1), (0, 5), (1, 6),
           (3, 6), (4, 5), (4, 3), (2, 3)]],
    "H": [[(0, 0), (0, 6)], [(4, 0), (4, 6)], [(0, 3), (4, 3)]],
    "I": [[(2, 0), (2, 6)], [(0, 0), (4, 0)], [(0, 6), (4, 6)]],
    "J": [[(4, 0), (4, 5), (3, 6), (1, 6), (0, 5)]],
    "K": [[(0, 0), (0, 6)], [(4, 0), (0, 3)], [(1, 2), (4, 6)]],
    "L": [[(0, 0), (0, 6), (4, 6)]],
    "M": [[(0, 6), (0, 0), (2, 3), (4, 0), (4, 6)]],
    "N": [[(0, 6), (0, 0), (4, 6), (4, 0)]],
    "O": [[(1, 0), (3, 0), (4, 1), (4, 5), (3, 6), (1, 6),
           (0, 5), (0, 1), (1, 0)]],
    "P": [[(0, 6), (0, 0), (3, 0), (4, 1), (4, 2), (3, 3),
           (0, 3)]],
    "Q": [[(1, 0), (3, 0), (4, 1), (4, 5), (3, 6), (1, 6),
           (0, 5), (0, 1), (1, 0)], [(3, 4), (4, 6)]],
    "R": [[(0, 6), (0, 0), (3, 0), (4, 1), (4, 2), (3, 3),
           (0, 3)], [(2, 3), (4, 6)]],
    "S": [[(4, 1), (3, 0), (1, 0), (0, 1), (0, 2), (1, 3),
           (3, 3), (4, 4), (4, 5), (3, 6), (1, 6), (0, 5)]],
    "T": [[(0, 0), (4, 0)], [(2, 0), (2, 6)]],
    "U": [[(0, 0), (0, 5), (1, 6), (3, 6), (4, 5), (4, 0)]],
    "V": [[(0, 0), (2, 6), (4, 0)]],
    "W": [[(0, 0), (1, 6), (2, 2), (3, 6), (4, 0)]],
    "X": [[(0, 0), (4, 6)], [(4, 0), (0, 6)]],
    "Y": [[(0, 0), (2, 3), (4, 0)], [(2, 3), (2, 6)]],
    "Z": [[(0, 0), (4, 0), (0, 6), (4, 6)]],
    "0": [[(1, 0), (3, 0), (4, 1), (4, 5), (3, 6), (1, 6),
           (0, 5), (0, 1), (1, 0)], [(0, 6), (4, 0)]],
    "1": [[(1, 1), (2, 0), (2, 6)], [(0, 6), (4, 6)]],
    "2": [[(0, 1), (1, 0), (3, 0), (4, 1), (4, 2), (0, 6),
           (4, 6)]],
    "3": [[(0, 1), (1, 0), (3, 0), (4, 1), (3, 3), (1, 3)],
          [(3, 3), (4, 4), (4, 5), (3, 6), (1, 6), (0, 5)]],
    "4": [[(3, 6), (3, 0), (0, 4), (4, 4)]],
    "5": [[(4, 0), (0, 0), (0, 3), (3, 3), (4, 4), (4, 5),
           (3, 6), (1, 6), (0, 5)]],
    "6": [[(4, 1), (3, 0), (1, 0), (0, 2), (0, 5), (1, 6),
           (3, 6), (4, 5), (4, 4), (3, 3), (0, 3)]],
    "7": [[(0, 0), (4, 0), (2, 6)]],
    "8": [[(1, 0), (3, 0), (4, 1), (4, 2), (3, 3), (1, 3),
           (0, 2), (0, 1), (1, 0)],
          [(1, 3), (3, 3), (4, 4), (4, 5), (3, 6), (1, 6),
           (0, 5), (0, 4), (1, 3)]],
    "9": [[(0, 5), (1, 6), (3, 6), (4, 4), (4, 1), (3, 0),
           (1, 0), (0, 1), (0, 2), (1, 3), (4, 3)]],
    " ": [],
    "!": [[(2, 0), (2, 4)], [(2, 6), (2, 6)]],
    "?": [[(0, 1), (1, 0), (3, 0), (4, 1), (4, 2), (2, 3),
           (2, 4)], [(2, 6), (2, 6)]],
    ".": [[(2, 6), (2, 6)]],
    "-": [[(0, 3), (4, 3)]],
    "'": [[(2, 0), (2, 1)]],
    ":": [[(2, 1), (2, 1)], [(2, 5), (2, 5)]],
}


def text_strokes(text: str, *, origin: Point = (0.08, 0.86),
                 height: float = 0.09, color: str = "blue",
                 size: float = 3.0) -> List[Stroke]:
    """Text as held-button vector strokes. Width scales to fit
    the canvas: long text shrinks instead of running off."""
    if not isinstance(text, str):
        raise MotorRefusal("text must be text")
    raw_text = text
    if len(raw_text) > 200:
        raise MotorRefusal("text too long (>200 chars)")
    unsupported = sorted({
        ch for ch in raw_text
        if not ch.isspace() and ch.upper() not in _GLYPHS})
    if unsupported:
        # Silently blanking letters draws a different word.
        raise MotorRefusal(
            "text contains characters the stroke font "
            f"cannot draw: {''.join(unsupported)!r}")
    clean = "".join(ch if ch.upper() in _GLYPHS else " "
                    for ch in raw_text.upper()).strip()
    if not clean:
        raise MotorRefusal("no drawable text")
    origin = _point(origin, "text origin")
    if not _fin(height) or height <= 0 or \
            not 0 <= origin[0] < 1 or not 0 <= origin[1] < 1 or \
            origin[1] + height > 1.0 or origin[0] > 0.96:
        raise MotorRefusal(
            "text origin/height outside the canvas")
    cell_h = float(height)
    cell_w = cell_h * 4.0 / 6.0
    advance = cell_w * 1.35
    total = advance * len(clean) - (advance - cell_w)
    max_w = 1.0 - origin[0] - 0.04
    if max_w <= 1e-9:
        raise MotorRefusal("text origin leaves no canvas width")
    if total > max_w:
        scale = max_w / total
        cell_w *= scale
        cell_h *= scale
        advance *= scale
    strokes = []
    for i, ch in enumerate(clean):
        gx = origin[0] + i * advance
        for j, line in enumerate(_GLYPHS[ch]):
            pts = [(gx + x / 4.0 * cell_w,
                    origin[1] + y / 6.0 * cell_h) for x, y in line]
            if len(pts) == 1:
                pts = [pts[0], pts[0]]
            strokes.append(_stroke(
                pts, "text letter",  # length-only: no content
                color=color, size=size, speed=1100.0))
    return strokes


# ------------------------------------------------------------ subjects
def house_strokes(*, box=(0.06, 0.10, 0.52, 0.72),
                  size: float = 4.0) -> List[Stroke]:
    """House in ``box`` (x, y, w, h canvas_norm): walls, roof,
    chimney, door+knob, window+cross, sun+rays, ground, path."""
    if not isinstance(box, (list, tuple)) or len(box) != 4 \
            or not all(_fin(v) for v in box) \
            or box[2] <= 0 or box[3] <= 0:
        raise MotorRefusal("house box must be finite (x, y, w, h)")
    x, y, w, h = (float(v) for v in box)

    def P(fx, fy):
        return (x + fx * w, y + fy * h)
    s = []
    s.append(_stroke([P(0.18, 0.42), P(0.82, 0.42), P(0.82, 0.92),
                      P(0.18, 0.92)], "house walls",
                     color="black", size=size, closed=True))
    s.append(_stroke([P(0.08, 0.42), P(0.50, 0.08), P(0.92, 0.42)],
                     "house roof", color="red", size=size))
    s.append(_stroke([P(0.68, 0.22), P(0.68, 0.06), P(0.78, 0.06),
                      P(0.78, 0.30)], "house chimney",
                     color="brown", size=size))
    s.append(_stroke([P(0.43, 0.92), P(0.43, 0.62), P(0.57, 0.62),
                      P(0.57, 0.92)], "house door",
                     color="brown", size=size))
    s.append(ellipse_stroke(P(0.545, 0.78), 0.012 * w / max(w, h)
                            * 1.6, 0.016, label="door knob",
                            color="black", size=size))
    s.append(rect_stroke(*P(0.24, 0.52), 0.13 * w, 0.16 * h,
                         label="house window", color="blue",
                         size=size))
    wx, wy = P(0.24, 0.52)
    s.append(_stroke([(wx + 0.065 * w, wy),
                      (wx + 0.065 * w, wy + 0.16 * h)],
                     "window cross vertical", color="blue",
                     size=size))
    s.append(_stroke([(wx, wy + 0.08 * h),
                      (wx + 0.13 * w, wy + 0.08 * h)],
                     "window cross horizontal", color="blue",
                     size=size))
    sun = P(0.10, 0.12)
    s.append(ellipse_stroke(sun, 0.055 * w, 0.075 * h,
                            label="sun", color="orange", size=size))
    for k in range(8):
        a = k * math.pi / 4
        s.append(_stroke(
            [(sun[0] + 0.075 * w * math.cos(a),
              sun[1] + 0.10 * h * math.sin(a)),
             (sun[0] + 0.115 * w * math.cos(a),
              sun[1] + 0.15 * h * math.sin(a))],
            f"sun ray {k + 1}", color="orange", size=size))
    s.append(_stroke([P(0.02, 0.92), P(0.98, 0.92)], "ground",
                     color="green", size=size))
    s.append(_stroke([P(0.46, 0.92), P(0.40, 1.0)], "path left",
                     color="gray", size=size))
    s.append(_stroke([P(0.54, 0.92), P(0.60, 1.0)], "path right",
                     color="gray", size=size))
    return s


def smiley_strokes(*, center=(0.79, 0.42), radius: float = 0.16,
                   size: float = 4.0) -> List[Stroke]:
    center = _point(center, "smiley center")
    cx, cy = center
    r = _positive(radius, "smiley radius")
    s = [ellipse_stroke(center, r, r * 1.15, label="smiley face",
                        color="black", size=size)]
    for side, ex in (("left", cx - 0.38 * r), ("right",
                                               cx + 0.38 * r)):
        s.append(ellipse_stroke((ex, cy - 0.30 * r), 0.10 * r,
                                0.14 * r, label=f"smiley {side} eye",
                                color="black", size=size))
    smile = arc_points((cx, cy + 0.05 * r), 0.55 * r, 0.62 * r,
                       start_deg=25, end_deg=155,
                       spacing_px=0.008)
    s.append(_stroke(smile, "smiley smile", color="red",
                     size=size))
    for side, bx in (("left", cx - 0.62 * r),
                     ("right", cx + 0.62 * r)):
        s.append(ellipse_stroke((bx, cy + 0.28 * r), 0.13 * r,
                                0.09 * r,
                                label=f"smiley {side} cheek",
                                color="pink", size=size))
    return s


def sun_strokes(*, center=(0.5, 0.42), radius: float = 0.20,
                size: float = 4.0) -> List[Stroke]:
    center = _point(center, "sun center")
    radius = _positive(radius, "sun radius")
    cx, cy = center
    s = [ellipse_stroke(center, radius, radius * 1.12,
                        label="sun", color="orange", size=size)]
    for k in range(8):
        a = k * math.pi / 4
        s.append(_stroke(
            [(cx + radius * 1.25 * math.cos(a),
              cy + radius * 1.4 * math.sin(a)),
             (cx + radius * 1.65 * math.cos(a),
              cy + radius * 1.85 * math.sin(a))],
            f"sun ray {k + 1}", color="orange", size=size))
    return s


def cloud_strokes(*, center=(0.5, 0.42), scale: float = 1.0,
                  size: float = 4.0) -> List[Stroke]:
    center = _point(center, "cloud center")
    scale = _positive(scale, "cloud scale")
    cx, cy = center
    # Overlapping arcs: three bumps over a flat base.
    pts = []
    for (bx, by, br, a0, a1) in (
            (-0.20, 0.02, 0.11, 90, 270),
            (-0.06, -0.08, 0.15, 180, 360),
            (0.12, -0.04, 0.13, 180, 360),
            (0.22, 0.04, 0.09, 270, 90)):
        for deg in range(a0, a1 + 1, 15) if a1 > a0 else \
                list(range(a0, 361, 15)) + list(range(0, a1 + 1, 15)):
            a = math.radians(deg)
            pts.append((cx + (bx + br * math.cos(a)) * scale,
                        cy + (by + br * 1.1 * math.sin(a))
                        * scale))
    pts.append((cx - 0.31 * scale, cy + 0.13 * scale))
    return [_stroke(pts, "cloud", color="blue", size=size,
                    closed=True)]


def tree_strokes(*, center=(0.5, 0.42), scale: float = 1.0,
                 size: float = 4.0) -> List[Stroke]:
    center = _point(center, "tree center")
    scale = _positive(scale, "tree scale")
    cx, cy = center
    s = [_stroke([(cx - 0.035 * scale, cy + 0.38 * scale),
                  (cx - 0.02 * scale, cy + 0.05 * scale),
                  (cx + 0.02 * scale, cy + 0.05 * scale),
                  (cx + 0.035 * scale, cy + 0.38 * scale)],
                 "tree trunk", color="brown", size=size)]
    for dx, dy, r in ((0.0, -0.16, 0.20), (-0.15, -0.02, 0.14),
                      (0.15, -0.02, 0.14), (0.0, 0.02, 0.16)):
        s.append(ellipse_stroke(
            (cx + dx * scale, cy + dy * scale),
            r * scale, r * 1.1 * scale, label="tree canopy",
            color="green", size=size))
    s.append(_stroke([(cx - 0.30 * scale, cy + 0.38 * scale),
                      (cx + 0.30 * scale, cy + 0.38 * scale)],
                     "tree ground", color="green", size=size))
    return s


def flower_strokes(*, center=(0.5, 0.42), scale: float = 1.0,
                   size: float = 4.0) -> List[Stroke]:
    center = _point(center, "flower center")
    scale = _positive(scale, "flower scale")
    cx, cy = center
    head = (cx, cy - 0.16 * scale)
    s = [_stroke([(cx, cy + 0.38 * scale),
                  (cx - 0.02 * scale, cy + 0.10 * scale),
                  (cx, head[1] + 0.06 * scale)],
                 "flower stem", color="green", size=size)]
    for k in range(6):
        a = k * math.pi / 3
        s.append(ellipse_stroke(
            (head[0] + 0.13 * scale * math.cos(a),
             head[1] + 0.14 * scale * math.sin(a)),
            0.085 * scale, 0.095 * scale, label="flower petal",
            color="pink", size=size))
    s.append(ellipse_stroke(head, 0.07 * scale, 0.075 * scale,
                            label="flower center",
                            color="yellow", size=size))
    s.append(_stroke([(cx, cy + 0.22 * scale),
                      (cx + 0.14 * scale, cy + 0.14 * scale),
                      (cx + 0.16 * scale, cy + 0.26 * scale),
                      (cx, cy + 0.28 * scale)],
                     "flower leaf", color="green", size=size,
                     closed=True))
    return s


def butterfly_strokes(*, center=(0.5, 0.45), scale=1.0,
                      size: float = 4.0) -> List[Stroke]:
    center = _point(center, "butterfly center")
    scale = _positive(scale, "butterfly scale")
    cx, cy = center
    s = []
    for side in (-1, 1):
        s.append(ellipse_stroke(
            (cx + side * 0.20 * scale, cy - 0.16 * scale),
            0.20 * scale, 0.16 * scale,
            label="butterfly upper wing", color="purple",
            size=size))
        s.append(ellipse_stroke(
            (cx + side * 0.17 * scale, cy + 0.16 * scale),
            0.16 * scale, 0.14 * scale,
            label="butterfly lower wing", color="pink",
            size=size))
        s.append(_stroke(
            [(cx, cy - 0.30 * scale),
             (cx + side * 0.16 * scale, cy - 0.44 * scale)],
            "butterfly antenna", color="black", size=size))
    s.append(ellipse_stroke(center, 0.045 * scale,
                            0.30 * scale, label="butterfly body",
                            color="black", size=size))
    s.append(ellipse_stroke(
        (cx, cy - 0.34 * scale), 0.07 * scale, 0.07 * scale,
        label="butterfly head", color="black", size=size))
    return s


def boat_strokes(*, center=(0.5, 0.45), scale=1.0,
                 size: float = 4.0) -> List[Stroke]:
    center = _point(center, "boat center")
    scale = _positive(scale, "boat scale")
    cx, cy = center
    def P(fx, fy):
        return (cx + fx * scale, cy + fy * scale)
    s = [_stroke([P(-0.38, 0.18), P(0.38, 0.18), P(0.26, 0.38),
                  P(-0.26, 0.38)], "boat hull", color="brown",
                 size=size, closed=True),
         _stroke([P(0.0, 0.18), P(0.0, -0.38)], "boat mast",
                 color="brown", size=size),
         _stroke([P(0.02, -0.36), P(0.02, 0.12), P(0.30, 0.12)],
                 "boat sail", color="blue", size=size,
                 closed=True),
         _stroke([P(-0.02, -0.30), P(-0.02, 0.12),
                  P(-0.24, 0.12)], "boat sail small",
                 color="red", size=size, closed=True)]
    for k in range(3):
        # Waves must stay on canvas at the default centre:
        # 0.45 + 0.60 + amplitude ran to y=1.05 before.
        y = cy + (0.42 + 0.05 * k) * scale
        pts = [(cx + (-0.42 + 0.14 * i) * scale,
                y + (0.02 if i % 2 else -0.02) * scale)
               for i in range(7)]
        s.append(_stroke(pts, "boat wave", color="blue",
                         size=size))
    return s


def fish_strokes(*, center=(0.5, 0.45), scale=1.0,
                 size: float = 4.0) -> List[Stroke]:
    center = _point(center, "fish center")
    scale = _positive(scale, "fish scale")
    cx, cy = center
    body = []
    for k in range(33):
        a = 2 * math.pi * k / 32
        body.append((cx + 0.34 * scale * math.cos(a),
                     cy + 0.20 * scale * math.sin(a)
                     * (0.55 + 0.45 * abs(math.cos(a)))))
    s = [_stroke(body, "fish body", color="orange", size=size,
                 closed=True),
         _stroke([(cx - 0.32 * scale, cy),
                  (cx - 0.48 * scale, cy - 0.20 * scale),
                  (cx - 0.44 * scale, cy),
                  (cx - 0.48 * scale, cy + 0.20 * scale)],
                 "fish tail", color="orange", size=size,
                 closed=True),
         ellipse_stroke((cx + 0.20 * scale, cy - 0.05 * scale),
                        0.035 * scale, 0.035 * scale,
                        label="fish eye", color="black",
                        size=size),
         _stroke([(cx + 0.08 * scale, cy - 0.16 * scale),
                  (cx + 0.02 * scale, cy),
                  (cx + 0.08 * scale, cy + 0.16 * scale)],
                 "fish gill", color="red", size=size),
         _stroke([(cx - 0.05 * scale, cy + 0.08 * scale),
                  (cx + 0.08 * scale, cy + 0.20 * scale),
                  (cx - 0.12 * scale, cy + 0.20 * scale)],
                 "fish fin", color="red", size=size,
                 closed=True)]
    for dx, dy, r in ((0.38, -0.24, 0.04), (0.46, -0.36, 0.03)):
        s.append(ellipse_stroke(
            (cx + dx * scale, cy + dy * scale), r * scale,
            r * scale, label="fish bubble", color="blue",
            size=size))
    return s


_SINGLE_SUBJECTS = ("house", "smiley", "star", "heart",
                    "circle", "rectangle", "triangle", "sun",
                    "cloud", "tree", "flower", "butterfly",
                    "boat", "fish")


def drawing_plan(subject: str, *, text: str = "",
                 size: float = 4.0, color: str = "",
                 colors=None,
                 group_styles: bool = True) -> MotorPlan:
    """Subject name -> canvas_norm MotorPlan (strokes only;
    tool/colour/size selection steps are added by the surface
    routine, which knows what the app exposes)."""
    if text and not isinstance(text, str):
        raise MotorRefusal("drawing text must be text")
    if isinstance(size, bool) or not isinstance(size, (int, float)) \
            or not _fin(size):
        raise MotorRefusal("drawing size must be a finite number")
    if not isinstance(subject, str):
        raise MotorRefusal("unknown drawing subject")
    name = subject.strip().lower()
    strokes: List[Stroke] = []
    # Compound subjects ("sun and cloud", "house and star"):
    # each known subject drawn in its own slot, scaled from
    # its single-subject plan.  An unknown part refuses the
    # whole compound instead of silently dropping it.
    _parts = [pt.strip() for pt in name.split(" and ")
              if pt.strip()]
    if len(_parts) > 1 and name not in (
            "house and smiley", "house+smiley"):
        if any(pt not in _SINGLE_SUBJECTS for pt in _parts) \
                or len(_parts) > 3:
            raise MotorRefusal(
                "unknown drawing subject; known: "
                "house, smiley, house and smiley, star, heart, "
                "circle, rectangle, triangle, sun, cloud, "
                "tree, flower, butterfly, boat, fish")
        _slot_w = 1.0 / len(_parts)
        for _i, _part in enumerate(_parts):
            # Per-part colours ("lal phool aur hara ped"):
            # each part recolours alone; a part with no named
            # colour keeps its defaults, never the sibling's.
            _part_color = ""
            if isinstance(colors, dict):
                _part_color = colors.get(_part, "")
            elif isinstance(colors, (list, tuple)) \
                    and _i < len(colors):
                _part_color = colors[_i] or ""
            _sub = drawing_plan(_part, size=size,
                                color=_part_color,
                                group_styles=False)
            for _step in _sub.steps:
                _st = _step.stroke
                _pts = [(_i * _slot_w + x * _slot_w * 0.92
                         + _slot_w * 0.04,
                         0.06 + y * 0.80)
                        for x, y in _st.points]
                strokes.append(Stroke(
                    points=_pts, label=_st.label,
                    style=_st.style, button=_st.button,
                    profile=_st.profile,
                    speed_px_s=_st.speed_px_s,
                    closed=_st.closed))
        if color and not colors:
            _c = color.strip().lower() \
                if isinstance(color, str) else ""
            if _c not in COLORS:
                raise MotorRefusal("unknown colour")
            for _s in strokes:
                _s.style = style(_c, _s.style.size_px,
                                 _s.style.tool)
        if text:
            strokes += text_strokes(text,
                                    size=max(2.5, size - 1))
        if group_styles is True:
            strokes = group_by_style(strokes)
        return MotorPlan(
            name=f"draw {name}"
            + (f" + text ({len(text)} chars)" if text else ""),
            steps=[stroke_step(s) for s in strokes],
            delivery="foreground", space="canvas_norm")
    if name in ("house", "home"):
        strokes += house_strokes(size=size)
    elif name in ("smiley", "smiley face", "face", "emoji"):
        strokes += smiley_strokes(center=(0.5, 0.45), radius=0.30,
                                  size=size)
    elif name in ("house and smiley", "house+smiley",
                  "house smiley", "scene"):
        strokes += house_strokes(size=size)
        strokes += smiley_strokes(size=size)
    elif name == "star":
        strokes.append(star_stroke((0.5, 0.45), 0.34, 0.15,
                                   size=size, color="orange"))
    elif name == "heart":
        strokes.append(heart_stroke((0.5, 0.45), 0.34,
                                    size=size, color="red"))
    elif name in ("circle", "ellipse"):
        strokes.append(ellipse_stroke((0.5, 0.45), 0.32, 0.34,
                                      size=size))
    elif name in ("rectangle", "rect", "square", "box"):
        strokes.append(rect_stroke(0.18, 0.14, 0.64, 0.62,
                                   size=size))
    elif name == "sun":
        strokes += sun_strokes(size=size)
    elif name == "cloud":
        strokes += cloud_strokes(size=size)
    elif name == "tree":
        strokes += tree_strokes(size=size)
    elif name == "flower":
        strokes += flower_strokes(size=size)
    elif name == "butterfly":
        strokes += butterfly_strokes(size=size)
    elif name == "boat":
        strokes += boat_strokes(size=size)
    elif name == "fish":
        strokes += fish_strokes(size=size)
    elif name == "triangle":
        strokes.append(polygon_stroke(
            [(0.5, 0.12), (0.84, 0.78), (0.16, 0.78)],
            label="triangle", size=size))
    else:
        raise MotorRefusal(
            "unknown drawing subject; known: "
            "house, smiley, house and smiley, star, heart, "
            "circle, rectangle, triangle, sun, cloud, "
            "tree, flower, butterfly, boat, fish")
    if color:
        # An asked colour ("laal ghar") recolours the subject
        # strokes; it is never silently dropped for defaults.
        _c = color.strip().lower() \
            if isinstance(color, str) else ""
        if _c not in COLORS:
            raise MotorRefusal("unknown colour")
        for _s in strokes:
            _s.style = style(_c, _s.style.size_px,
                             _s.style.tool)
    if text:
        strokes += text_strokes(text, size=max(2.5, size - 1))
    if group_styles is True:
        strokes = group_by_style(strokes)
    return MotorPlan(
        name=f"draw {name}"
        + (f" + text ({len(text)} chars)" if text else ""),
        steps=[stroke_step(s) for s in strokes],
        delivery="foreground", space="canvas_norm")
