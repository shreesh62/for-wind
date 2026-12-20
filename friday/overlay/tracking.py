"""Target re-identification after cursor movement (fail-closed).

Mechanism studied in AryaBandhu/jiwa v0.9.2 ``pointer-tracking.js``
``track()``/``followControl()`` (MIT; Jiwa is an Opensky derivative,
both copyrights credited in NOTICE.md) and reimplemented as pure
logic: after the cursor travels, re-read the surface and verify the
*same* control is still there (same window, control id, role, name,
selected state, and hit-test still returns it).  If layout shifted,
follow the same control to its new position, at most
``MAX_ATTEMPTS`` times, then fail closed: nothing was clicked.

Hard rules, no exceptions:
- An approved/reviewed click is bound to its original position and
  identity and *never* follows a moved control.
- Duplicate identity (two controls match) is ambiguous: fail.
- A renamed/re-roled/deselected control is a different control: fail.
- An uncertain input is never repeated by this layer.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, List, Optional, Sequence

MAX_ATTEMPTS = 3


@dataclass(frozen=True)
class ControlIdentity:
    window_id: str
    control_id: str
    role: str = ""
    name: str = ""
    selected: Optional[bool] = None
    # Centre the identity was bound at, screen px.
    centre: tuple = (0.0, 0.0)

    def matches(self, other: "ControlIdentity") -> bool:
        if self.window_id != other.window_id:
            return False
        if not self.control_id or \
                self.control_id != other.control_id:
            return False
        if self.role and other.role and self.role != other.role:
            return False
        if self.name and other.name and \
                self.name.strip().lower() != \
                other.name.strip().lower():
            return False
        if self.selected is not None and \
                other.selected is not None and \
                self.selected != other.selected:
            return False
        return True


@dataclass(frozen=True)
class TrackResult:
    ok: bool
    centre: Optional[tuple] = None
    attempts: int = 0
    followed: bool = False
    reason: str = ""

    @property
    def nothing_clicked(self) -> bool:
        return not self.ok


def reidentify(bound: ControlIdentity,
               candidates: Sequence[ControlIdentity],
               *, approved: bool = False,
               hit_test_id: Optional[str] = None,
               tolerance_px: float = 2.0) -> TrackResult:
    """One re-identification pass against a fresh observation."""
    matches = [c for c in candidates if bound.matches(c)]
    if not matches:
        return TrackResult(False, attempts=1,
                           reason="target no longer present; "
                                  "nothing was clicked")
    if len(matches) > 1:
        return TrackResult(False, attempts=1,
                           reason="duplicate target identity; "
                                  "nothing was clicked")
    found = matches[0]
    if hit_test_id is not None and hit_test_id != bound.control_id:
        return TrackResult(False, attempts=1,
                           reason="hit-test returns a different "
                                  "control (covered?); nothing "
                                  "was clicked")
    moved = (abs(found.centre[0] - bound.centre[0]) > tolerance_px
             or abs(found.centre[1] - bound.centre[1])
             > tolerance_px)
    if moved and approved:
        return TrackResult(False, attempts=1,
                           reason="approved click never follows a "
                                  "moved control; nothing was "
                                  "clicked")
    return TrackResult(True, centre=found.centre, attempts=1,
                       followed=moved,
                       reason="followed moved control" if moved
                       else "same control, same place")


def track(bound: ControlIdentity,
          observe: Callable[[], Sequence[ControlIdentity]],
          *, approved: bool = False,
          hit_test: Optional[Callable[[tuple], Optional[str]]] = None,
          max_attempts: int = MAX_ATTEMPTS,
          settle: Optional[Callable[[], None]] = None
          ) -> TrackResult:
    """Bounded follow loop.  ``observe`` re-reads the surface;
    ``settle`` (e.g. a 22 ms wait) runs before each re-read.
    Failures other than a moved-but-identical control stop at once;
    only a still-moving layout consumes attempts."""
    attempts = max(1, min(int(max_attempts or MAX_ATTEMPTS),
                          MAX_ATTEMPTS))
    current = bound
    for attempt in range(1, attempts + 1):
        if settle is not None:
            settle()
        try:
            candidates = list(observe())
        except Exception:
            return TrackResult(False, attempts=attempt,
                               reason="re-observation failed; "
                                      "nothing was clicked")
        hit_id = None
        if hit_test is not None:
            try:
                hit_id = hit_test(current.centre)
            except Exception:
                hit_id = None
        result = reidentify(current, candidates,
                            approved=approved, hit_test_id=hit_id)
        if not result.ok:
            return TrackResult(False, attempts=attempt,
                               reason=result.reason)
        if not result.followed:
            return TrackResult(True, centre=result.centre,
                               attempts=attempt,
                               followed=current is not bound,
                               reason=result.reason)
        if attempt == attempts:
            return TrackResult(False, attempts=attempt,
                               reason="target kept moving; "
                                      "nothing was clicked")
        # Follow the same control to its new centre and re-verify
        # there; identity fields never change while following.
        current = ControlIdentity(
            window_id=bound.window_id,
            control_id=bound.control_id, role=bound.role,
            name=bound.name, selected=bound.selected,
            centre=result.centre)
    return TrackResult(False, attempts=attempts,
                       reason="nothing was clicked")
