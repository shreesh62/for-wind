"""Pointer-return, window-layout undo, confirmed-step reporting.

Original JARVIS implementation of mechanisms noted in the
2026-12-20 saved-reels audit (Jiwa, MIT; mechanisms only, no code
copied, no fork/install):

- A foreground action that must move the real pointer returns it
  to where the user left it, even when the action raises.
- A window layout change snapshots rectangles first; undo
  restores exactly those rectangles.
- Task reports state how many steps were *confirmed* by
  observation, never claiming unconfirmed steps as done.
- Hands-free Send/purchases are NOT adopted: approvals stay the
  default for consequential actions.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

Point = Tuple[int, int]
Rect = Tuple[int, int, int, int]  # left, top, width, height


class PointerReturn:
    """Context manager: restore pointer position on exit.

    ``get``/``set`` are injected (Win32 GetCursorPos/SetCursorPos
    in production, fakes in tests). Restore failures are recorded,
    never raised over the action's own result.
    """

    def __init__(self, get: Callable[[], Optional[Point]],
                 set_: Callable[[Point], None]) -> None:
        self._get, self._set = get, set_
        self.origin: Optional[Point] = None
        self.restored = False
        self.restore_error = ""

    def __enter__(self) -> "PointerReturn":
        try:
            self.origin = self._get()
        except Exception:
            self.origin = None
        return self

    def __exit__(self, *exc) -> bool:
        if self.origin is not None:
            try:
                self._set(self.origin)
                self.restored = True
            except Exception as err:  # never mask the action
                self.restore_error = type(err).__name__
        return False


def side_by_side_rects(work_area: Rect,
                       count: int) -> List[Rect]:
    """Equal columns across the work area for 2-9 windows."""
    if not 2 <= count <= 9:
        raise ValueError("side-by-side layout supports 2-9 windows")
    left, top, width, height = work_area
    col = width // count
    rects = []
    for i in range(count):
        w = col if i < count - 1 else width - col * (count - 1)
        rects.append((left + col * i, top, w, height))
    return rects


@dataclass
class WindowLayoutUndo:
    """Snapshot rectangles before a layout; undo restores them."""

    _snapshot: Dict[str, Rect] = field(default_factory=dict)

    def capture(self, rects: Dict[str, Rect]) -> None:
        self._snapshot = dict(rects)

    @property
    def has_snapshot(self) -> bool:
        return bool(self._snapshot)

    def undo(self, apply: Callable[[str, Rect], None]) -> List[str]:
        restored = []
        for title, rect in self._snapshot.items():
            apply(title, rect)
            restored.append(title)
        self._snapshot = {}
        return restored


def confirmed_steps_report(steps: Sequence[dict]) -> dict:
    """Honest step accounting: confirmed vs attempted vs failed.

    Each step: {"label": str, "confirmed": bool}. A step without
    observation evidence is unconfirmed, not done.
    """
    confirmed = [s["label"] for s in steps if s.get("confirmed")]
    unconfirmed = [s["label"] for s in steps
                   if not s.get("confirmed")]
    return {
        "attempted": len(steps),
        "confirmed": len(confirmed),
        "unconfirmed": unconfirmed,
        "complete": bool(steps) and not unconfirmed,
        "summary": (f"{len(confirmed)}/{len(steps)} steps "
                    "confirmed"
                    + (f"; unconfirmed: {', '.join(unconfirmed)}"
                       if unconfirmed else "")),
    }


def animate_pointer(get, set_, target, *, fps: float = 60.0,
                    sleeper=None, reduced_motion: bool = False,
                    fast: bool = False, abort=None,
                    clock=None) -> list:
    """Glide the *real* pointer to ``target`` (foreground only).

    Jiwa glide mechanism (MIT, see NOTICE.md): straight-line
    minimum-jerk, at most 198 ms, segment-contained (never
    overshoots into a neighbouring control), abort checked before
    every frame, late frames skipped rather than queued.  Returns
    frame positions used; an abort returns the positions so far
    and never forces the final set.  Background lanes must never
    call this; they use the virtual cursor alone.  Failures to
    read the current position degrade to a direct set.
    """
    import time as _time

    from friday.overlay.animation import glide_path

    sleep = sleeper or _time.sleep
    now = clock or _time.monotonic
    try:
        start = get()
    except Exception:
        start = None
    if start is None or reduced_motion:
        set_(target)
        return [target]
    frames = glide_path(tuple(start), tuple(target), fps=fps,
                        reduced_motion=reduced_motion)
    positions = []
    t0 = now()
    for frame in frames:
        if abort is not None and abort():
            return positions
        due = t0 + frame.t_ms / 1000.0
        delay = due - now()
        if delay > 0:
            sleep(delay)
        elif delay < -0.024 and frame is not frames[-1]:
            continue  # late frame: skip, never queue a backlog
        if abort is not None and abort():
            return positions
        point = (round(frame.x), round(frame.y))
        set_(point)
        positions.append(point)
    if not positions or positions[-1] != tuple(target):
        set_(target)
        positions.append(tuple(target))
    return positions
