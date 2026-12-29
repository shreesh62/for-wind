"""Motor plans: strokes and steps, validated before any input.

A plan is data. It can be previewed on the virtual cursor,
telemetried, unit-tested, and only then executed. Validation is
where the honesty lives:

- A stroke is button-down, a continuous path, button-up. Plans
  with unbalanced buttons are refused at construction, so a
  stuck mouse button is unrepresentable, not just unlikely.
- ``delivery`` is explicit: ``foreground`` means the real
  pointer moves and the real button is held (drawing, dragging);
  ``virtual`` means presentation only and can never draw, drag
  or drop anything. There is no background drag: PostMessage
  drags are silently dropped by Chromium/WebView2/WPF (the Cua
  delivery-matrix finding, MIT), so JARVIS does not pretend.
- Every stroke carries its style (tool/colour/size) and label,
  so progress can say "Drawing the roof" and a correction hook
  can re-observe between strokes.
"""
from __future__ import annotations

import math
import threading
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

from friday.motor.paths import (
    PROFILES, Point, dedupe, plan_samples, polyline_length,
    telemetry)

BUTTONS = ("left", "right", "middle")
DELIVERIES = ("foreground", "virtual")


class MotorRefusal(ValueError):
    """Plan cannot run honestly; nothing was sent."""


class AbortToken:
    """Cooperative cancel: checked before every sample. Wraps a
    threading.Event so the kill switch / progress cancel can
    trip it from another thread."""

    def __init__(self, event: Optional[threading.Event] = None):
        self._event = event if event is not None \
            else threading.Event()
        self.reason = ""

    def abort(self, reason: str = "cancelled") -> None:
        raw = reason[:500] if isinstance(reason, str) \
            and reason else "cancelled"
        try:
            from friday.secrets_text import redact
            raw = redact(raw)
        except Exception:
            raw = "cancelled"
        self.reason = raw[:200]
        self._event.set()

    @property
    def aborted(self) -> bool:
        try:
            return self._event.is_set() is True
        except Exception:
            return True  # unreadable kill state fails closed

    def __call__(self) -> bool:
        return self.aborted


_CAPS = {"size_px": 200.0, "speed_px_s": 20000.0,
         "duration_ms": 600_000.0, "hold_down_ms": 60_000.0,
         "hold_up_ms": 60_000.0, "wait_ms": 600_000.0}


def _finite_nonnegative(value, name: str,
                        *, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MotorRefusal(f"{name} must be a finite number")
    try:
        number = float(value)
    except OverflowError:
        raise MotorRefusal(f"{name} must be a finite number") from None
    if not math.isfinite(number) or number < 0 or \
            number > _CAPS.get(name, float("inf")) or \
            (positive and number == 0):
        raise MotorRefusal(
            f"{name} must be {'positive' if positive else 'non-negative'}")
    return number


@dataclass(frozen=True)
class StrokeStyle:
    tool: str = "pencil"        # pencil|brush|eraser|fill|text|select
    color: str = "black"        # palette name, resolved by surface
    size_px: float = 3.0
    # RGB for raster verification / simulated surfaces; palette
    # name remains what a real surface selects by.
    rgb: Tuple[int, int, int] = (0, 0, 0)

    def __post_init__(self):
        if not isinstance(self.tool, str) or not isinstance(
                self.color, str) or len(self.tool) > 64 or \
                len(self.color) > 64 or \
                not self.tool.strip() or not self.color.strip():
            raise MotorRefusal("stroke style needs tool and colour")
        _finite_nonnegative(self.size_px, "size_px",
                            positive=True)
        if not isinstance(self.rgb, (list, tuple)) or \
                len(self.rgb) != 3 or any(
                isinstance(v, bool) or not isinstance(v, int)
                or not 0 <= v <= 255 for v in self.rgb):
            raise MotorRefusal("rgb must be three 0..255 ints")

    def key(self) -> tuple:
        return (self.tool, self.color.lower(), float(self.size_px),
                tuple(self.rgb))


@dataclass
class Stroke:
    """One held-button path. Points are in the plan's coordinate
    space (canvas_norm for drawings, screen for primitives);
    the executor maps them through the plan transform."""
    points: List[Point]
    label: str = ""
    style: StrokeStyle = field(default_factory=StrokeStyle)
    button: str = "left"
    profile: str = "linear"     # drawing: uniform speed
    speed_px_s: float = 900.0
    duration_ms: Optional[float] = None
    closed: bool = False
    # Hold still this long after button-down (drag pick-up: many
    # apps need a beat before the drag registers) and before
    # button-up (drop settle).
    hold_down_ms: float = 0.0
    hold_up_ms: float = 0.0

    def __post_init__(self):
        if not isinstance(self.style, StrokeStyle):
            raise MotorRefusal("stroke style is unknown")
        StrokeStyle.__post_init__(self.style)
        if not isinstance(self.closed, bool):
            raise MotorRefusal("closed must be a bool")
        if not isinstance(self.label, str) or len(self.label) > 200:
            raise MotorRefusal("stroke label must be bounded text")
        try:
            self.points = dedupe(self.points)
        except ValueError as exc:
            from friday.exc_note import exc_note
            raise MotorRefusal(exc_note(exc)) from exc
        if not self.points:
            raise MotorRefusal("stroke needs at least one point")
        if self.button not in BUTTONS:
            raise MotorRefusal(f"unknown button {self.button!r}")
        if self.profile not in PROFILES:
            raise MotorRefusal(
                f"unknown velocity profile {self.profile!r}")
        _finite_nonnegative(self.speed_px_s, "speed_px_s",
                            positive=True)
        if self.duration_ms is not None:
            _finite_nonnegative(self.duration_ms, "duration_ms")
        _finite_nonnegative(self.hold_down_ms, "hold_down_ms")
        _finite_nonnegative(self.hold_up_ms, "hold_up_ms")
        if len(self.points) > 20000:
            raise MotorRefusal("stroke exceeds 20000 points")
        if self.closed and len(self.points) > 1 \
                and self.points[0] != self.points[-1]:
            self.points = self.points + [self.points[0]]

    @property
    def length(self) -> float:
        return polyline_length(self.points)

    def to_dict(self) -> dict:
        from friday.overlay.privacy import safe_text
        label = safe_text(self.label, limit=200)
        return {"label": label, "points": len(self.points),
                "button": self.button, "profile": self.profile,
                "tool": safe_text(self.style.tool, limit=64),
                "color": safe_text(self.style.color, limit=64),
                "size_px": self.style.size_px,
                "closed": self.closed}


@dataclass
class MotorStep:
    """One plan step. ``kind``: stroke|move|click|key|type|wait|
    observe|select_tool|select_color|select_size|text_box."""
    kind: str
    label: str = ""
    stroke: Optional[Stroke] = None
    point: Optional[Point] = None      # move/click target
    text: str = ""                     # key/type/select value
    wait_ms: float = 0.0
    # observe steps: name of the checkpoint the correction hook
    # is asked about (e.g. "canvas", "timeline").
    checkpoint: str = ""

    def __post_init__(self):
        if not isinstance(self.label, str) or len(self.label) > 200 or \
                not isinstance(self.text, str) or len(self.text) > 10000 or \
                not isinstance(self.checkpoint, str) or \
                len(self.checkpoint) > 200:
            raise MotorRefusal("step text fields must be bounded text")
        kinds = ("stroke", "move", "click", "key", "type", "wait",
                 "observe", "select_tool", "select_color",
                 "select_size", "text_box")
        if self.kind not in kinds:
            raise MotorRefusal(f"unknown motor step {self.kind!r}")
        if self.kind == "stroke" and self.stroke is None:
            raise MotorRefusal("stroke step without a stroke")
        if self.stroke is not None and not isinstance(
                self.stroke, Stroke):
            raise MotorRefusal("step stroke is not a Stroke")
        if self.kind in ("move", "click") and self.point is None:
            raise MotorRefusal(f"{self.kind} step without a point")
        if self.point is not None:
            try:
                point = tuple(self.point)
            except TypeError:
                raise MotorRefusal(
                    f"non-finite point {self.point!r}")
            def _fin(v):
                try:
                    return isinstance(v, (int, float)) and \
                        not isinstance(v, bool) and \
                        math.isfinite(float(v))
                except OverflowError:
                    return False
            if len(point) != 2 or not all(_fin(v) for v in point):
                raise MotorRefusal(
                    f"non-finite point {self.point!r}")
            self.point = (float(point[0]), float(point[1]))
        _finite_nonnegative(self.wait_ms, "wait_ms")
        if self.kind in ("key", "type") and not str(
                self.text or ""):
            raise MotorRefusal(f"{self.kind} step without text")


@dataclass
class MotorPlan:
    name: str
    steps: List[MotorStep]
    delivery: str = "foreground"
    space: str = "screen"       # screen|canvas_norm
    # Declared total for progress fraction; only verified steps
    # count toward it (never a fake percentage).
    declared_steps: Optional[int] = None

    def __post_init__(self):
        self.validate()

    def validate(self) -> None:
        """Re-check a plan at execution time: dataclasses are
        mutable, so construction-time checks alone let a
        mutated unknown/virtual input step run as a no-op."""
        if self.declared_steps is not None and (
                isinstance(self.declared_steps, bool)
                or not isinstance(self.declared_steps, int)
                or self.declared_steps < 1):
            raise MotorRefusal("declared_steps must be positive")
        if not isinstance(self.name, str) or len(self.name) > 200:
            raise MotorRefusal("plan name must be bounded text")
        if not isinstance(self.steps, (list, tuple)) or \
                len(self.steps) > 2000:
            raise MotorRefusal("motor plan exceeds 2000 steps")
        if self.declared_steps is not None and isinstance(
                self.declared_steps, int) and not isinstance(
                self.declared_steps, bool) and \
                self.declared_steps < len(self.steps):
            raise MotorRefusal(
                "declared_steps is below the actual step count")
        for step in self.steps or []:
            if not isinstance(step, MotorStep):
                raise MotorRefusal("motor plan steps must be MotorStep")
            # Re-run step/stroke validation on current values.
            MotorStep.__post_init__(step)
            if step.stroke is not None:
                Stroke.__post_init__(step.stroke)
        if self.delivery not in DELIVERIES:
            raise MotorRefusal(
                f"unknown delivery {self.delivery!r}; drag/draw "
                "is foreground or virtual-preview, never "
                "background")
        if self.space not in ("screen", "canvas_norm"):
            raise MotorRefusal(f"unknown plan space {self.space!r}")
        if not self.steps:
            raise MotorRefusal("motor plan has no steps")
        if self.delivery == "virtual" and any(
                s.kind in ("stroke", "click", "key", "type",
                           "text_box") for s in self.steps):
            # A virtual preview may move the JARVIS cursor and
            # observe; it must not claim to draw/type/click.
            raise MotorRefusal(
                "virtual-delivery plan contains input steps; "
                "preview plans may only move/observe")

    @property
    def strokes(self) -> List[Stroke]:
        return [s.stroke for s in self.steps
                if s.kind == "stroke" and s.stroke is not None]

    def summary(self) -> dict:
        from friday.overlay.privacy import safe_text
        def _t(v):
            return safe_text(v, limit=200)
        return {"name": _t(self.name), "delivery": self.delivery,
                "space": self.space, "steps": len(self.steps),
                "strokes": len(self.strokes),
                "labels": [_t(s.label) or s.kind
                           for s in self.steps]}

    def telemetry(self, *, scale_px: float = 1.0) -> dict:
        try:
            _scale_ok = not isinstance(scale_px, bool) and \
                isinstance(scale_px, (int, float)) and \
                math.isfinite(float(scale_px)) and \
                0 < scale_px <= 100000
        except OverflowError:
            _scale_ok = False
        if not _scale_ok:
            raise MotorRefusal("scale_px must be finite/positive")
        """Path telemetry at a nominal scale (canvas_norm plans:
        pass canvas width so lengths/speeds are in real px)."""
        rows = []
        total_len = total_ms = 0.0
        for stroke in self.strokes:
            pts = [(x * scale_px, y * scale_px)
                   for x, y in stroke.points]
            samples = plan_samples(
                pts, duration_ms=stroke.duration_ms,
                profile=stroke.profile,
                speed_px_s=stroke.speed_px_s,
                max_step_px=max(1.0, stroke.style.size_px / 2))
            t = telemetry(samples, stroke.profile)
            from friday.overlay.privacy import safe_text
            rows.append({"label": safe_text(stroke.label,
                                            limit=200),
                         **t.to_dict()})
            total_len += t.length_px
            total_ms += t.duration_ms + stroke.hold_down_ms \
                + stroke.hold_up_ms
        return {"strokes": rows,
                "total_length_px": round(total_len, 1),
                "total_stroke_ms": round(total_ms, 1)}


def stroke_step(stroke: Stroke) -> MotorStep:
    return MotorStep("stroke", label=stroke.label, stroke=stroke)


def group_by_style(strokes: Sequence[Stroke]) -> List[Stroke]:
    """Reorder strokes so same-style strokes are consecutive
    (stable within a style): fewer tool/colour switches in
    Paint, same drawing. Only safe when strokes do not overlap
    in a way where order matters (fills); callers opt in."""
    if not isinstance(strokes, (list, tuple)) or \
            len(strokes) > 2000:
        raise MotorRefusal("strokes must be a bounded list")
    if any(not isinstance(s, Stroke) for s in strokes):
        raise MotorRefusal("strokes must be Stroke objects")
    order: List[tuple] = []
    buckets = {}
    for s in strokes:
        k = s.style.key()
        if k not in buckets:
            buckets[k] = []
            order.append(k)
        buckets[k].append(s)
    return [s for k in order for s in buckets[k]]


def style_switches(strokes: Sequence[Stroke]) -> int:
    if not isinstance(strokes, (list, tuple)) or \
            len(strokes) > 2000:
        raise MotorRefusal("strokes must be a bounded list")
    if any(not isinstance(s, Stroke) for s in strokes):
        raise MotorRefusal("strokes must be Stroke objects")
    return sum(1 for a, b in zip(strokes, strokes[1:])
               if a.style.key() != b.style.key())
