"""Hover -> disambiguate -> exact confirm -> re-verify -> act.

Flow studied in AryaBandhu/jiwa v0.9.2 (MIT, Opensky derivative;
both copyrights in NOTICE.md), reimplemented as a pure state
machine: "Save button par mouse le jao" hovers without clicking;
numbered badges + ordinal/position words ("right wala", "dusra",
"second one") disambiguate duplicates; "ab ispe click karo"
confirms within 15 s; before acting, pointer position, active
window and the original control identity are re-verified.  If the
user moved the pointer, the window changed, or time expired, the
target must be named again.  Nothing here clicks: it only decides
whether a previously shown target may be acted on.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Sequence

from friday.overlay.tracking import ControlIdentity

CONFIRM_WINDOW_S = 15.0

# Ordinal/position words, English + Hinglish + Hindi/Marathi roman.
# Row order is left-to-right, top-to-bottom (reading order).
_ORDINALS = {
    "first": 0, "pehla": 0, "pahila": 0, "1": 0, "one": 0,
    "second": 1, "dusra": 1, "dusri": 1, "doosra": 1, "2": 1,
    "two": 1,
    "third": 2, "teesra": 2, "tisra": 2, "3": 2, "three": 2,
    "fourth": 3, "chautha": 3, "4": 3, "four": 3,
    "fifth": 4, "panchwa": 4, "5": 4, "five": 4,
}
_POSITIONS = {
    "left": "left", "leftmost": "left", "baya": "left",
    "baya wala": "left", "left wala": "left",
    "right": "right", "rightmost": "right", "daya": "right",
    "daya wala": "right", "right wala": "right",
    "upar": "top", "upar wala": "top", "top": "top",
    "neeche": "bottom", "niche": "bottom", "bottom": "bottom",
    "neeche wala": "bottom",
    "last": "last", "aakhri": "last", "akhri": "last",
    "aakhri wala": "last",
}


def row_order(candidates: Sequence[ControlIdentity]
              ) -> List[ControlIdentity]:
    """Reading order: rows top-to-bottom (24 px row band), then
    left-to-right.  Badge numbers follow this order."""
    return sorted(candidates,
                  key=lambda c: (round(c.centre[1] / 24.0),
                                 c.centre[0]))


def resolve_choice(text: str,
                   candidates: Sequence[ControlIdentity]
                   ) -> Optional[ControlIdentity]:
    """Resolve "right wala" / "dusra" / "2" against candidates.
    Returns None when the words do not pick exactly one."""
    ordered = row_order(candidates)
    if not ordered:
        return None
    words = " ".join(str(text or "").lower().split())
    for phrase, kind in sorted(_POSITIONS.items(),
                               key=lambda kv: -len(kv[0])):
        if phrase in words:
            if kind == "left":
                return min(ordered, key=lambda c: c.centre[0])
            if kind == "right":
                return max(ordered, key=lambda c: c.centre[0])
            if kind == "top":
                return min(ordered, key=lambda c: c.centre[1])
            if kind == "bottom":
                return max(ordered, key=lambda c: c.centre[1])
            if kind == "last":
                return ordered[-1]
    for token in words.replace(",", " ").split():
        if token in _ORDINALS:
            idx = _ORDINALS[token]
            return ordered[idx] if idx < len(ordered) else None
    return None


@dataclass
class HoverSession:
    """One hovered target awaiting exact confirmation."""
    identity: ControlIdentity
    window_id: str
    pointer_at_hover: tuple
    candidates: List[ControlIdentity] = field(default_factory=list)
    created_at: float = field(default_factory=time.monotonic)
    clock: Callable[[], float] = time.monotonic
    confirmed: bool = False
    invalidated: str = ""

    @classmethod
    def start(cls, identity: ControlIdentity, *,
              candidates: Sequence[ControlIdentity] = (),
              pointer: Optional[tuple] = None,
              clock: Callable[[], float] = time.monotonic
              ) -> "HoverSession":
        return cls(identity=identity, window_id=identity.window_id,
                   pointer_at_hover=pointer or identity.centre,
                   candidates=list(candidates),
                   created_at=clock(), clock=clock)

    def badges(self) -> List[dict]:
        """Numbered badge marks for the candidate choices."""
        return [{"number": i + 1, "x": c.centre[0],
                 "y": c.centre[1], "control_id": c.control_id,
                 "label": c.name}
                for i, c in enumerate(row_order(self.candidates))]

    def disambiguate(self, text: str) -> bool:
        """Pick a candidate by ordinal/position words.  Resets the
        confirm window: the newly shown target gets its own 15 s."""
        if self.invalidated:
            return False
        chosen = resolve_choice(text, self.candidates)
        if chosen is None:
            return False
        self.identity = chosen
        self.window_id = chosen.window_id
        self.pointer_at_hover = chosen.centre
        self.created_at = self.clock()
        self.confirmed = False
        return True

    def expired(self) -> bool:
        return self.clock() - self.created_at > CONFIRM_WINDOW_S

    def confirm(self, *, pointer_now: tuple, window_now: str,
                observed: Sequence[ControlIdentity],
                pointer_tolerance_px: float = 24.0) -> dict:
        """Exact-confirm gate.  Every check must pass; any failure
        invalidates the session (name the target again)."""
        def fail(reason: str) -> dict:
            self.invalidated = reason
            return {"ok": False, "reason": reason,
                    "nothing_clicked": True}
        if self.invalidated:
            return fail(self.invalidated)
        if self.expired():
            return fail("confirmation expired; name the target "
                        "again")
        if window_now != self.window_id:
            return fail("active window changed; name the target "
                        "again")
        if (abs(pointer_now[0] - self.pointer_at_hover[0])
                > pointer_tolerance_px
                or abs(pointer_now[1] - self.pointer_at_hover[1])
                > pointer_tolerance_px):
            return fail("pointer was moved; name the target again")
        matches = [c for c in observed
                   if self.identity.matches(c)]
        if len(matches) != 1:
            return fail("target identity no longer unique; "
                        "nothing was clicked")
        found = matches[0]
        if (abs(found.centre[0] - self.identity.centre[0]) > 2.0
                or abs(found.centre[1] - self.identity.centre[1])
                > 2.0):
            return fail("target moved since hover; name it again")
        self.confirmed = True
        return {"ok": True, "centre": found.centre,
                "control_id": found.control_id,
                "reason": "re-verified after exact confirm"}
