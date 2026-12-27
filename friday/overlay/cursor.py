"""Virtual cursor controller: intents in, frames out.

One distinct JARVIS cursor (never the user's real pointer in
background lanes).  Executors send *intents* -- move to this resolved
target, click, type, scroll, wait, succeed, fail -- and the
controller turns them into a timed frame stream the Windows overlay
window (or a test, or the panel preview) renders.

Honesty rules:
- No target, no cursor.  Instant/background work with nothing
  visible to point at shows orb + progress only; the controller
  records ``visible: false`` with the reason instead of inventing a
  journey across the screen.
- Foreground SendInput work really does move the user's pointer;
  the intent is labelled ``delivery: foreground`` and the virtual
  cursor follows the same path the real pointer is animated along,
  so what you see is what the machine does.
- The cursor hides when idle.  ``tick()`` with nothing to do is a
  dict lookup, so idle cost is effectively zero on a Ryzen 7520U.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Sequence

from friday.overlay.animation import (
    PHASE_STYLES, click_pulse_frames, plan_path, trail_points)
from friday.overlay.geometry import (
    GeometryRefusal, Monitor, Rect, TargetGeometry,
    clamp_rect_to_monitors, virtual_screen)
from friday.overlay.privacy import safe_text, step_label

PHASES = tuple(PHASE_STYLES)

# Phases that mean "work is happening here": they hold and
# pulse until superseded instead of idle-hiding mid-step.
WORKING_PHASES = frozenset({
    "type", "click", "drag", "draw", "scroll", "key", "wait"})
STATUS_PHASES = frozenset({
    "success", "error", "approval", "blocked"})


@dataclass
class OverlaySettings:
    enabled: bool = True
    show_labels: bool = True
    show_trail: bool = True
    show_highlight: bool = True
    reduced_motion: bool = False
    # Exclude the overlay from screen capture so JARVIS never sees
    # its own cursor in verification screenshots (DeskDive mechanism,
    # original code).  Turn off only for demo screenshots.
    capture_excluded: bool = True
    fps: int = 60
    idle_hide_s: float = 2.5
    # Minimum time a terminal/status phase (success, error,
    # approval, blocked) stays on screen after it lands.  Fast
    # deterministic routines (open already-open apps, write a
    # file) finish in well under a second; without a hold the
    # cursor flashed and hid before the user -- or any honest
    # observer polling the overlay -- could see the phase at
    # all (PC smoke: phases=[] on T01/T10, seen on slow T02).
    status_hold_s: float = 3.5
    # Working phases (type/click/drag/draw/scroll/key/wait)
    # stay visible and gently pulse for the whole step: a long
    # file/media step settling into a static "type" frame hid
    # after idle_hide_s and overlay frames froze while work
    # was still running (frames 106->106 on the PC smoke).
    # The terminal success/error intent supersedes it; the
    # generous cap only stops a forgotten intent living forever.
    working_hold_s: float = 180.0
    # Cap on how long an executor waits for the cursor to arrive
    # before acting.  The cursor keeps travelling visually if the
    # action is instant; it never delays work beyond this.
    max_arrival_wait_ms: float = 650.0
    fast_routines: bool = True

    def __post_init__(self):
        # Direct construction gets the same strict-bool /
        # bounded-number treatment as from_dict: "false"/1
        # never enable, NaN/inf never pin the overlay.
        import math
        for key in ("enabled", "show_labels", "show_trail",
                    "show_highlight", "reduced_motion",
                    "capture_excluded", "fast_routines"):
            setattr(self, key, getattr(self, key) is True)
        defaults = {"fps": (60, 15, 120),
                    "idle_hide_s": (2.5, 0.5, 30.0),
                    "status_hold_s": (3.5, 0.5, 30.0),
                    "working_hold_s": (180.0, 5.0, 900.0),
                    "max_arrival_wait_ms": (650.0, 0.0, 2000.0)}
        for key, (default, lo, hi) in defaults.items():
            value = getattr(self, key)
            try:
                _ok = not isinstance(value, bool) and \
                    isinstance(value, (int, float)) and \
                    math.isfinite(float(value))
            except OverflowError:
                _ok = False
            if not _ok:
                value = default
            value = max(lo, min(hi, float(value)))
            setattr(self, key, int(value) if key == "fps" else value)

    def to_dict(self) -> dict:
        # Re-normalize a copy: post-construction mutation must
        # not smuggle corrupt values into status/settings views.
        clean = OverlaySettings()
        for key in vars(clean):
            setattr(clean, key, getattr(self, key, getattr(clean, key)))
        clean.__post_init__()
        return dict(vars(clean))

    @classmethod
    def from_dict(cls, data: Optional[dict]) -> "OverlaySettings":
        settings = cls()
        defaults = cls()
        if not isinstance(data, dict):
            return settings
        bool_fields = ("enabled", "show_labels", "show_trail",
                       "show_highlight", "reduced_motion",
                       "capture_excluded", "fast_routines")
        for key, value in (data or {}).items():
            if not hasattr(settings, key):
                continue
            if key in bool_fields:
                # Strict bool: "false"/1/None never enable; a
                # corrupt value reads as off, not as the default.
                setattr(settings, key, value is True)
                continue
            setattr(settings, key, value)
        import math
        def _num(value, default, lo, hi):
            # Numeric settings must be numbers: "60"/True from a
            # corrupt config fall back to the default, never coerce.
            if isinstance(value, bool) or not isinstance(
                    value, (int, float)):
                return default
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                return default
            if not math.isfinite(number):
                return default
            return max(lo, min(hi, number))
        settings.fps = int(_num(settings.fps, defaults.fps,
                                15, 120))
        settings.idle_hide_s = _num(
            settings.idle_hide_s, defaults.idle_hide_s, 0.5, 30.0)
        settings.status_hold_s = _num(
            settings.status_hold_s, defaults.status_hold_s,
            0.5, 30.0)
        settings.working_hold_s = _num(
            settings.working_hold_s, defaults.working_hold_s,
            5.0, 900.0)
        settings.max_arrival_wait_ms = _num(
            settings.max_arrival_wait_ms,
            defaults.max_arrival_wait_ms, 0.0, 2000.0)
        settings.__post_init__()
        return settings


@dataclass
class CursorIntent:
    task_id: str
    phase: str                       # moving|click|type|scroll|...
    label: str = ""
    target_rect: Optional[Rect] = None   # physical screen px
    # Drawn ring only: clamped to one monitor so it never spills
    # across a bezel. The cursor target stays target_rect.center.
    highlight_rect: Optional[Rect] = None
    delivery: str = "background"     # background|foreground|none
    visible: bool = True
    reason: str = ""                 # why not visible, when hidden
    fast: bool = False
    at: float = field(default_factory=time.time)

    def summary(self) -> dict:
        phase = self.phase if isinstance(self.phase, str) \
            and self.phase in PHASE_STYLES else "idle"
        style = PHASE_STYLES[phase]
        target = None
        highlight = None
        if isinstance(self.target_rect, Rect):
            try:
                centre = self.target_rect.center
                import math as _math
                if all(isinstance(v, (int, float))
                       and not isinstance(v, bool)
                       and _math.isfinite(float(v))
                       for v in centre):
                    target = {"x": round(float(centre[0]), 1),
                              "y": round(float(centre[1]), 1)}
                    ring = self.highlight_rect \
                        if isinstance(self.highlight_rect, Rect) \
                        else self.target_rect
                    highlight = ring.to_dict()
            except Exception:
                target = highlight = None
        return {
            "visible": self.visible is True and target is not None,
            "phase": phase,
            "label": safe_text(self.label, limit=90),
            "reason": safe_text(self.reason, limit=160),
            "delivery": self.delivery if self.delivery in
            ("background", "foreground", "none") else "none",
            "color": style["color"],
            "glyph": style["glyph"],
            "target": target,
            "highlight": highlight,
        }


class VirtualCursor:
    """Stateful frame generator.  Thread-safe; executors call
    ``intent()`` from worker threads, the overlay thread calls
    ``tick()`` at display rate only while ``active``."""

    def __init__(self, settings: Optional[OverlaySettings] = None,
                 *, clock: Callable[[], float] = time.monotonic,
                 monitors: Sequence[Monitor] = (),
                 on_intent: Optional[Callable[[CursorIntent], None]]
                 = None):
        self.settings = settings if settings is not None \
            else OverlaySettings()
        if not isinstance(self.settings, OverlaySettings):
            self.settings = OverlaySettings()
        if isinstance(self.settings, OverlaySettings):
            self.settings.__post_init__()
        self._clock = clock if callable(clock) else time.monotonic
        self.monitors = [m for m in monitors
                         if isinstance(m, Monitor)][:64] \
            if isinstance(monitors, (list, tuple)) else []
        self._on_intent = on_intent
        self._lock = threading.RLock()
        self.position: Optional[tuple] = None
        self.phase = "idle"
        self.label = ""
        self.highlight: Optional[Rect] = None
        self.delivery = "background"
        self._frames: List[dict] = []
        self._frame_index = 0
        self._started_at: Optional[float] = None
        self._pulse: List[dict] = []
        self._last_activity = clock()
        self._hold_until = 0.0
        self._visible = False
        self._current_task_id = ""
        self.history: List[CursorIntent] = []
        self._safe_label_key = None
        self._safe_label_value = ""

    def _safe_label(self) -> str:
        # tick() runs at display rate; re-redacting the same
        # label every frame made idle tick measurable.  The
        # label only changes on intent/hide, so cache by value.
        label = self.label
        if isinstance(label, str) and label == self._safe_label_key:
            return self._safe_label_value
        value = safe_text(label, limit=90)
        if isinstance(label, str):
            self._safe_label_key = label
            self._safe_label_value = value
        return value

    # ------------------------------------------------------------ inputs
    def set_monitors(self, monitors: Sequence[Monitor]) -> None:
        with self._lock:
            # A failed re-enumeration (display change mid-flight,
            # DPI context refusal) must not wipe known geometry:
            # with no monitors every desktop-routine cursor
            # intent loses its anchor and is never shown.
            if isinstance(monitors, (list, tuple)):
                clean = [m for m in monitors
                         if isinstance(m, Monitor)][:64]
                if clean or not self.monitors:
                    self.monitors = clean

    def intent_for_geometry(self, task_id: str, phase: str,
                            geometry: Optional[TargetGeometry],
                            *, action: str = "", target: str = "",
                            label: str = "",
                            delivery: str = "background",
                            fast: bool = False,
                            now_wall: Optional[float] = None,
                            current_layout_hash: str = "",
                            current_window_rect: Optional[Rect] = None,
                            current_scroll_css=None) -> CursorIntent:
        """Resolve geometry to a screen target, or honestly refuse.

        ``label`` is the caller's surface-resolved step label
        (profile preferred app applied); without it the label is
        built from action/target with known app names
        canonicalised, never a raw launch token."""
        label = safe_text(label, limit=90) if isinstance(
            label, str) and label else step_label(
                action or phase, target)
        if phase not in PHASE_STYLES:
            phase = "moving"
        fast = fast is True
        if delivery not in ("background", "foreground", "none"):
            delivery = "none"
        if self.settings.enabled is not True:
            return self._record(CursorIntent(
                task_id, phase, label, delivery=delivery,
                visible=False, reason="cursor overlay is off"))
        if geometry is None:
            return self._record(CursorIntent(
                task_id, phase, label, delivery=delivery,
                visible=False,
                reason="no visible target for this step; "
                       "progress only"))
        try:
            geometry.validate_fresh(
                now=now_wall,
                current_layout_hash=current_layout_hash,
                current_window_rect=current_window_rect,
                current_scroll_css=current_scroll_css)
            rect = geometry.to_screen(self.monitors)
        except GeometryRefusal as exc:
            return self._record(CursorIntent(
                task_id, phase, label, delivery=delivery,
                visible=False, reason=exc.reason))
        highlight = clamp_rect_to_monitors(rect, self.monitors) \
            if self.monitors else rect
        return self.intent(task_id, phase, rect, label=label,
                           delivery=delivery, fast=fast,
                           highlight_rect=highlight)

    def intent(self, task_id: str, phase: str,
               target_rect: Optional[Rect], *, label: str = "",
               delivery: str = "background",
               fast: bool = False,
               highlight_rect: Optional[Rect] = None) -> CursorIntent:
        if phase not in PHASE_STYLES:
            phase = "moving"
        fast = fast is True
        if delivery not in ("background", "foreground", "none"):
            delivery = "none"
        if target_rect is not None:
            import math
            try:
                def _fin(v):
                    return not isinstance(v, bool) and \
                        isinstance(v, (int, float)) and \
                        math.isfinite(float(v))
                valid = all(_fin(v) for v in (
                    target_rect.x, target_rect.y,
                    target_rect.w, target_rect.h)) and \
                    0 < target_rect.w <= 1_000_000 and \
                    0 < target_rect.h <= 1_000_000 and \
                    abs(target_rect.x) <= 1_000_000 and \
                    abs(target_rect.y) <= 1_000_000
            except Exception:
                valid = False
            if not valid:
                target_rect = None
            elif self.monitors and not any(
                    m.rect.contains(target_rect.center)
                    for m in self.monitors):
                target_rect = None
        if highlight_rect is not None:
            # A corrupt ring falls back to the target rect; it
            # must never crash tick()/summary() or hide a valid
            # cursor target.
            try:
                import math as _math
                _ring_ok = isinstance(highlight_rect, Rect) and all(
                    isinstance(v, (int, float))
                    and not isinstance(v, bool)
                    and _math.isfinite(float(v))
                    for v in (highlight_rect.x, highlight_rect.y,
                              highlight_rect.w, highlight_rect.h)) \
                    and 0 < highlight_rect.w <= 1_000_000 \
                    and 0 < highlight_rect.h <= 1_000_000
            except Exception:
                _ring_ok = False
            if not _ring_ok or target_rect is None:
                highlight_rect = None
        intent = CursorIntent(
            task_id=task_id, phase=phase,
            label=safe_text(label, limit=90),
            target_rect=target_rect,
            highlight_rect=highlight_rect, delivery=delivery,
            visible=self.settings.enabled is True
            and target_rect is not None,
            reason="" if target_rect else
            "no visible target for this step; progress only",
            fast=fast)
        if self.settings.enabled is not True:
            intent.reason = "cursor overlay is off"
        return self._record(intent)

    def _record(self, intent: CursorIntent) -> CursorIntent:
        with self._lock:
            if isinstance(self.settings, OverlaySettings):
                self.settings.__post_init__()
            self.history.append(intent)
            if len(self.history) > 200:
                del self.history[:-200]
            if intent.visible is True and intent.target_rect is not None:
                self._current_task_id = intent.task_id
                self._begin_motion(intent)
                if intent.phase in STATUS_PHASES:
                    self._hold_until = (
                        self._clock()
                        + self.settings.status_hold_s)
                elif intent.phase in WORKING_PHASES:
                    self._hold_until = (
                        self._clock()
                        + self.settings.working_hold_s)
                else:
                    self._hold_until = 0.0
            elif intent.phase in STATUS_PHASES | {"wait"} and \
                    (not self._current_task_id or
                     intent.task_id == self._current_task_id):
                # Status phases keep the cursor where it is (if it
                # was shown) and just change glyph/label.  A
                # different task's status must not relabel the
                # cursor another task is still using.
                self._current_task_id = intent.task_id
                self.phase = intent.phase
                self.label = intent.label
                self._last_activity = self._clock()
                if intent.phase in STATUS_PHASES:
                    self._hold_until = (
                        self._clock()
                        + self.settings.status_hold_s)
                elif intent.phase in WORKING_PHASES:
                    self._hold_until = (
                        self._clock()
                        + self.settings.working_hold_s)
                if intent.phase == "success" and self._visible \
                        and self.position is not None:
                    self._pulse = click_pulse_frames(
                        self.position,
                        fps=self.settings.fps,
                        reduced_motion=(self.settings.reduced_motion is True))
                    self._pulse_started = self._clock()
            elif intent.task_id == self._current_task_id and \
                    intent.phase not in STATUS_PHASES:
                # This task moved to work with no visible
                # target: its old cursor/highlight is stale.
                self._visible = False
                self._frames = []
                self._pulse = []
                self.highlight = None
                self.phase = "idle"
                self.label = ""
            if self._on_intent:
                try:
                    self._on_intent(intent)
                    self.last_listener_error = ""
                except Exception as exc:
                    self.last_listener_error = type(exc).__name__
        return intent

    def _begin_motion(self, intent: CursorIntent) -> None:
        target = intent.target_rect.center
        start = self.position or self._home_position(target)
        bounds = None
        if self.monitors:
            vs = virtual_screen(self.monitors)
            bounds = (vs.x, vs.y, vs.w, vs.h)
        frames = plan_path(
            start, target,
            target_width_px=max(intent.target_rect.w, 24.0),
            fps=self.settings.fps,
            fast=intent.fast and (self.settings.fast_routines is True),
            reduced_motion=(self.settings.reduced_motion is True),
            bounds=bounds)
        self._frames = [f.to_dict() for f in frames]
        self._frame_objects = frames
        self._frame_index = 0
        self._started_at = self._clock()
        self._duration_ms = frames[-1].t_ms if frames else 0.0
        self.phase = "moving" if len(frames) > 1 else intent.phase
        self._pending_phase = intent.phase
        self.label = intent.label if (self.settings.show_labels is True) else ""
        ring = intent.highlight_rect \
            if isinstance(intent.highlight_rect, Rect) \
            else intent.target_rect
        self.highlight = ring \
            if (self.settings.show_highlight is True) else None
        self.delivery = intent.delivery
        self._visible = True
        self._last_activity = self._clock()
        self._pulse = []
        self._pulse_started = None
        # When travel is due to finish; arrival pulse is only
        # played if a tick actually observes it promptly, never
        # replayed seconds later on a settled status frame.
        self._arrival_at = self._started_at + \
            self._duration_ms / 1000.0

    def _home_position(self, target: tuple) -> tuple:
        """First appearance: start near the target (offset up-left,
        like a hand entering the frame), never from a corner of a
        monitor the user is not looking at."""
        mon = None
        for m in self.monitors:
            if m.rect.contains(target):
                mon = m
                break
        x, y = target[0] - 180.0, target[1] - 120.0
        if mon is not None:
            x = max(mon.rect.x + 8, min(x, mon.rect.right - 8))
            y = max(mon.rect.y + 8, min(y, mon.rect.bottom - 8))
        return (x, y)

    # ------------------------------------------------------------- output
    @property
    def active(self) -> bool:
        """True while the overlay thread needs to tick.  False =
        hidden/idle, near-zero cost."""
        with self._lock:
            if not self._visible:
                return False
            if self._frames and self._frame_index < len(self._frames):
                return True
            if self._clock() < self._hold_until:
                return True
            return (self._clock() - self._last_activity
                    < self.settings.idle_hide_s)

    @property
    def animating(self) -> bool:
        """True only while frames/pulse are actually moving; a
        settled cursor in its status hold needs no 60fps loop."""
        with self._lock:
            return bool(self._visible and (
                (self._frames
                 and self._frame_index < len(self._frames))
                or self._pulse))

    @property
    def working(self) -> bool:
        """True while a working phase is held on screen.  The
        overlay polls these at a few Hz (pulse buckets), not
        display rate and not blocked-on-queue."""
        with self._lock:
            phase = getattr(self, "_pending_phase", self.phase) \
                if self._frames else self.phase
            return bool(self._visible
                        and phase in WORKING_PHASES
                        and self._clock() < self._hold_until)

    def arrival_wait_ms(self) -> float:
        """How long an executor should let the cursor travel before
        acting, capped by settings.  0 when hidden/reduced/off."""
        with self._lock:
            if not self._visible or not self._frames:
                return 0.0
            return min(getattr(self, "_duration_ms", 0.0),
                       self.settings.max_arrival_wait_ms)

    def tick(self, now: Optional[float] = None) -> dict:
        """Current frame for rendering.  Pure read of state advanced
        by elapsed time; safe to call at any rate."""
        with self._lock:
            if not self._visible:
                return {"visible": False, "phase": "idle",
                        "x": round(self.position[0], 2)
                        if self.position else 0,
                        "y": round(self.position[1], 2)
                        if self.position else 0,
                        "label": self._safe_label(), "trail": []}
            now = self._clock() if now is None else now
            import math as _math
            try:
                _now_ok = not isinstance(now, bool) and isinstance(
                    now, (int, float)) and _math.isfinite(float(now))
            except OverflowError:
                _now_ok = False
            if not _now_ok or not self._visible:
                # Hidden frame still reports the last known
                # position/label: consumers must not KeyError
                # or read a fabricated (0, 0).
                return {"visible": False, "phase": "idle",
                        "x": round(self.position[0], 2)
                        if self.position else 0,
                        "y": round(self.position[1], 2)
                        if self.position else 0,
                        "label": self._safe_label(), "trail": []}
            if self._frames and self._started_at is not None:
                elapsed_ms = (now - self._started_at) * 1000.0
                idx = 0
                for i, frame in enumerate(self._frames):
                    if frame["t_ms"] <= elapsed_ms:
                        idx = i
                    else:
                        break
                self._frame_index = idx
                frame = self._frames[idx]
                self.position = (frame["x"], frame["y"])
                if idx >= len(self._frames) - 1:
                    # Arrived: settle into the action phase.
                    self.phase = getattr(self, "_pending_phase",
                                         "hover")
                    arrival_at = getattr(
                        self, "_arrival_at", now)
                    if self.phase in ("click", "success") \
                            and not self._pulse \
                            and now - arrival_at < 0.5:
                        self._pulse = click_pulse_frames(
                            self.position, fps=self.settings.fps,
                            reduced_motion=
                            (self.settings.reduced_motion is True))
                        self._pulse_started = arrival_at
                    self._frames = []
                    self._last_activity = arrival_at
            idle_for = now - self._last_activity
            if not self._frames and now >= self._hold_until and \
                    idle_for >= self.settings.idle_hide_s and \
                    self.phase not in ("approval", "blocked"):
                self._visible = False
                self.phase = "idle"
                self.highlight = None
                return {"visible": False, "phase": "idle",
                        "x": round(self.position[0], 2)
                        if self.position else 0,
                        "y": round(self.position[1], 2)
                        if self.position else 0,
                        "label": self._safe_label(), "trail": []}
            style = PHASE_STYLES.get(self.phase, PHASE_STYLES["idle"])
            pulse = None
            if self._pulse:
                started = getattr(self, "_pulse_started", None)
                if started is None:
                    started = now
                elapsed_ms = (now - started) * 1000.0
                for p in self._pulse:
                    if p["t_ms"] <= elapsed_ms:
                        pulse = p
                if elapsed_ms > self._pulse[-1]["t_ms"]:
                    pulse = None
                    self._pulse = []
            if pulse is None and not self._frames and \
                    self.phase in WORKING_PHASES and \
                    now < self._hold_until and \
                    not (self.settings.reduced_motion is True):
                # Working pulse, quantised to 4 buckets/sec so
                # frames genuinely advance during a long step
                # without a 60fps repaint of a huge highlight.
                bucket = int(now * 4) % 4
                pulse = {
                    "t_ms": bucket * 250.0,
                    "radius": 12.0 + bucket * 6.0,
                    "opacity": round(0.85 - bucket * 0.18, 3)}
            trail = []
            if (self.settings.show_trail is True) and self._frames and \
                    not (self.settings.reduced_motion is True) and \
                    getattr(self, "_frame_objects", None):
                upto = self._frame_objects[:self._frame_index + 1]
                trail = trail_points(upto)
            return {
                "visible": True,
                "phase": self.phase,
                "x": round(self.position[0], 2) if self.position else 0,
                "y": round(self.position[1], 2) if self.position else 0,
                "label": self._safe_label(),
                "color": style["color"], "glyph": style["glyph"],
                "delivery": self.delivery if self.delivery in
                ("background", "foreground", "none") else "none",
                "highlight": self.highlight.to_dict()
                if isinstance(self.highlight, Rect) else None,
                "pulse": pulse,
                "trail": trail,
                "opacity": self._frames[self._frame_index]["opacity"]
                if self._frames else 1.0,
                "scale": self._frames[self._frame_index]["scale"]
                if self._frames else 1.0,
                "angle_deg": self._frames[self._frame_index]
                ["angle_deg"] if self._frames else -35.0,
            }

    def follow_point(self, x: float, y: float, *,
                     phase: str = "draw", label: str = "",
                     delivery: str = "foreground") -> None:
        """Motor-layer sync: the virtual cursor sits exactly
        where the real pointer is during a held-button stroke
        or drag, sample by sample. No travel animation (the
        stroke IS the motion); label/delivery stay honest --
        foreground means the user's real pointer is there."""
        with self._lock:
            if self.settings.enabled is not True:
                return
            import math
            if isinstance(x, bool) or isinstance(y, bool) or \
                    not isinstance(x, (int, float)) or \
                    not isinstance(y, (int, float)):
                self._visible = False
                return
            try:
                point = (float(x), float(y))
            except OverflowError:
                self._visible = False
                return
            if not all(math.isfinite(v) and abs(v) <= 1_000_000
                       for v in point):
                self._visible = False
                return
            if delivery not in ("background", "foreground", "none"):
                self._visible = False
                return
            if self.monitors and not any(
                    m.rect.contains(point) for m in self.monitors):
                self._visible = False
                return
            self.position = point
            self.phase = phase if phase in PHASE_STYLES else "draw"
            self.label = safe_text(label, limit=90) \
                if label and (self.settings.show_labels is True) else ""
            self.delivery = delivery
            self.highlight = None
            self._frame_objects = []
            self._pulse = []
            self._frames = []
            self._visible = True
            self._last_activity = self._clock()
            self._hold_until = self._clock() + \
                self.settings.working_hold_s \
                if self.phase in WORKING_PHASES else 0.0

    def hide(self, *, phase: str = "idle") -> None:
        if phase not in PHASE_STYLES:
            phase = "idle"
        with self._lock:
            self._hold_until = 0.0
            self._visible = False
            self._frames = []
            self._pulse = []
            self.phase = phase
            self.highlight = None

    def status(self) -> dict:
        with self._lock:
            if isinstance(self.settings, OverlaySettings):
                self.settings.__post_init__()
            phase = self.phase if isinstance(self.phase, str) \
                and self.phase in PHASE_STYLES else "idle"
            pending = getattr(self, "_pending_phase", phase)
            if not isinstance(pending, str) \
                    or pending not in PHASE_STYLES:
                pending = phase
            position = None
            if isinstance(self.position, (list, tuple)) \
                    and len(self.position) == 2:
                import math as _math
                try:
                    vals = [float(v) for v in self.position]
                except (TypeError, ValueError, OverflowError):
                    vals = []
                if len(vals) == 2 and all(
                        _math.isfinite(v) for v in vals) and all(
                        isinstance(v, (int, float))
                        and not isinstance(v, bool)
                        for v in self.position):
                    position = (vals[0], vals[1])
            try:
                hold = round(max(0.0, self._hold_until
                                 - self._clock()), 2)
                import math as _math
                if not _math.isfinite(hold):
                    hold = 0.0
            except Exception:
                hold = 0.0
            monitors = self.monitors[:64] if isinstance(
                self.monitors, (list, tuple)) else []
            return {"enabled": self.settings.enabled is True,
                    "visible": self._visible is True,
                    "phase": phase,
                    "label": self._safe_label(),
                    "active": self.active,
                    "working": self.working,
                    "animating": self.animating,
                    "pending_phase": pending,
                    "hold_remaining_s": hold,
                    "position": position,
                    "settings": self.settings.to_dict()
                    if isinstance(self.settings, OverlaySettings)
                    else {},
                    "monitors": [m.to_dict() for m in monitors
                                 if hasattr(m, "to_dict")]}
