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
from typing import Callable, Dict, List, Optional, Sequence

from friday.overlay.animation import (
    PHASE_STYLES, click_pulse_frames, plan_path, trail_points)
from friday.overlay.geometry import (
    GeometryRefusal, Monitor, Rect, TargetGeometry,
    clamp_rect_to_monitors, virtual_screen)
from friday.overlay.privacy import safe_text, step_label

PHASES = tuple(PHASE_STYLES)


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
    # Cap on how long an executor waits for the cursor to arrive
    # before acting.  The cursor keeps travelling visually if the
    # action is instant; it never delays work beyond this.
    max_arrival_wait_ms: float = 650.0
    fast_routines: bool = True

    def to_dict(self) -> dict:
        return dict(vars(self))

    @classmethod
    def from_dict(cls, data: Optional[dict]) -> "OverlaySettings":
        settings = cls()
        for key, value in (data or {}).items():
            if hasattr(settings, key):
                setattr(settings, key, value)
        settings.fps = max(15, min(120, int(settings.fps or 60)))
        settings.idle_hide_s = max(0.5, min(30.0,
                                            float(settings.idle_hide_s)))
        settings.max_arrival_wait_ms = max(
            0.0, min(2000.0, float(settings.max_arrival_wait_ms)))
        return settings


@dataclass
class CursorIntent:
    task_id: str
    phase: str                       # moving|click|type|scroll|...
    label: str = ""
    target_rect: Optional[Rect] = None   # physical screen px
    delivery: str = "background"     # background|foreground|none
    visible: bool = True
    reason: str = ""                 # why not visible, when hidden
    fast: bool = False
    at: float = field(default_factory=time.time)

    def summary(self) -> dict:
        style = PHASE_STYLES.get(self.phase, PHASE_STYLES["idle"])
        return {
            "visible": self.visible,
            "phase": self.phase,
            "label": self.label,
            "reason": self.reason,
            "delivery": self.delivery,
            "color": style["color"],
            "glyph": style["glyph"],
            "target": ({"x": round(self.target_rect.center[0], 1),
                        "y": round(self.target_rect.center[1], 1)}
                       if self.target_rect else None),
            "highlight": self.target_rect.to_dict()
            if self.target_rect else None,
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
        self.settings = settings or OverlaySettings()
        self._clock = clock
        self.monitors = list(monitors)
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
        self._visible = False
        self.history: List[CursorIntent] = []

    # ------------------------------------------------------------ inputs
    def set_monitors(self, monitors: Sequence[Monitor]) -> None:
        with self._lock:
            self.monitors = list(monitors)

    def intent_for_geometry(self, task_id: str, phase: str,
                            geometry: Optional[TargetGeometry],
                            *, action: str = "", target: str = "",
                            delivery: str = "background",
                            fast: bool = False,
                            now_wall: Optional[float] = None,
                            current_layout_hash: str = "",
                            current_window_rect: Optional[Rect] = None,
                            current_scroll_css=None) -> CursorIntent:
        """Resolve geometry to a screen target, or honestly refuse."""
        label = step_label(action or phase, target)
        if not self.settings.enabled:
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
        if self.monitors:
            rect = clamp_rect_to_monitors(rect, self.monitors)
        return self.intent(task_id, phase, rect, label=label,
                           delivery=delivery, fast=fast)

    def intent(self, task_id: str, phase: str,
               target_rect: Optional[Rect], *, label: str = "",
               delivery: str = "background",
               fast: bool = False) -> CursorIntent:
        if phase not in PHASE_STYLES:
            phase = "moving"
        intent = CursorIntent(
            task_id=task_id, phase=phase,
            label=safe_text(label, limit=90),
            target_rect=target_rect, delivery=delivery,
            visible=bool(self.settings.enabled and target_rect),
            reason="" if target_rect else
            "no visible target for this step; progress only",
            fast=fast)
        if not self.settings.enabled:
            intent.reason = "cursor overlay is off"
        return self._record(intent)

    def _record(self, intent: CursorIntent) -> CursorIntent:
        with self._lock:
            self.history.append(intent)
            if len(self.history) > 200:
                del self.history[:-200]
            if intent.visible and intent.target_rect is not None:
                self._begin_motion(intent)
            elif intent.phase in ("success", "error", "approval",
                                  "blocked", "wait"):
                # Status phases keep the cursor where it is (if it
                # was shown) and just change glyph/label.
                self.phase = intent.phase
                self.label = intent.label
                self._last_activity = self._clock()
                if intent.phase == "success":
                    self._pulse = click_pulse_frames(
                        self.position or (0, 0),
                        fps=self.settings.fps,
                        reduced_motion=self.settings.reduced_motion)
            if self._on_intent:
                try:
                    self._on_intent(intent)
                except Exception:
                    pass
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
            fast=intent.fast and self.settings.fast_routines,
            reduced_motion=self.settings.reduced_motion,
            bounds=bounds)
        self._frames = [f.to_dict() for f in frames]
        self._frame_objects = frames
        self._frame_index = 0
        self._started_at = self._clock()
        self._duration_ms = frames[-1].t_ms if frames else 0.0
        self.phase = "moving" if len(frames) > 1 else intent.phase
        self._pending_phase = intent.phase
        self.label = intent.label if self.settings.show_labels else ""
        self.highlight = intent.target_rect \
            if self.settings.show_highlight else None
        self.delivery = intent.delivery
        self._visible = True
        self._last_activity = self._clock()
        self._pulse = []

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
            return (self._clock() - self._last_activity
                    < self.settings.idle_hide_s)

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
            now = self._clock() if now is None else now
            if not self._visible:
                return {"visible": False, "phase": "idle"}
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
                    if self.phase == "click" and not self._pulse:
                        self._pulse = click_pulse_frames(
                            self.position, fps=self.settings.fps,
                            reduced_motion=
                            self.settings.reduced_motion)
                        self._pulse_started = now
                    self._frames = []
                    self._last_activity = now
            idle_for = now - self._last_activity
            if not self._frames and \
                    idle_for >= self.settings.idle_hide_s and \
                    self.phase not in ("approval", "blocked",
                                       "error", "wait"):
                self._visible = False
                self.phase = "idle"
                self.highlight = None
                return {"visible": False, "phase": "idle"}
            style = PHASE_STYLES.get(self.phase, PHASE_STYLES["idle"])
            pulse = None
            if self._pulse:
                started = getattr(self, "_pulse_started", now)
                elapsed_ms = (now - started) * 1000.0
                for p in self._pulse:
                    if p["t_ms"] <= elapsed_ms:
                        pulse = p
                if elapsed_ms > self._pulse[-1]["t_ms"]:
                    pulse = None
                    self._pulse = []
            trail = []
            if self.settings.show_trail and \
                    not self.settings.reduced_motion and \
                    getattr(self, "_frame_objects", None):
                upto = self._frame_objects[:self._frame_index + 1]
                trail = trail_points(upto)
            return {
                "visible": True,
                "phase": self.phase,
                "x": round(self.position[0], 2) if self.position else 0,
                "y": round(self.position[1], 2) if self.position else 0,
                "label": self.label,
                "color": style["color"], "glyph": style["glyph"],
                "delivery": self.delivery,
                "highlight": self.highlight.to_dict()
                if self.highlight else None,
                "pulse": pulse,
                "trail": trail,
                "opacity": self._frames[self._frame_index]["opacity"]
                if self._frames else 1.0,
                "scale": self._frames[self._frame_index]["scale"]
                if self._frames else 1.0,
                "angle_deg": self._frames[self._frame_index]
                ["angle_deg"] if self._frames else -35.0,
            }

    def hide(self, *, phase: str = "idle") -> None:
        with self._lock:
            self._visible = False
            self._frames = []
            self._pulse = []
            self.phase = phase
            self.highlight = None

    def status(self) -> dict:
        with self._lock:
            return {"enabled": self.settings.enabled,
                    "visible": self._visible, "phase": self.phase,
                    "label": self.label, "active": self.active,
                    "position": self.position,
                    "settings": self.settings.to_dict(),
                    "monitors": [m.to_dict() for m in self.monitors]}
