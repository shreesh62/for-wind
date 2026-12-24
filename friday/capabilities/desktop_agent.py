"""Desktop Agent — RETIRED legacy lane, fail-closed.

This used to be a vision-first loop: full-screen screenshot ->
unredacted VLM -> model-chosen pyautogui click/type, repeated. That
shape has no per-action approval gate and no screenshot redaction,
so a model step could send/post/delete/pay or leak whatever was on
screen without the hard floor ever being consulted. Wiring the
human operator's approval + redaction machinery into this lane was
not safe to improvise, so the lane is retired honestly instead:
``run`` refuses without taking a screenshot, calling a model, or
touching mouse/keyboard, and points at the governed human operator
lane. The class/result API stays so callers fail honestly rather
than crashing or silently falling through to another ungated lane.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List

RETIRED_REASON = (
    "legacy desktop-agent lane is retired: it had no per-action "
    "approval gate and sent full-screen unredacted screenshots to a "
    "vision model, so it cannot click/type/send safely; use the "
    "governed human operator lane instead (nothing was done)")


@dataclass
class DesktopAgentResult:
    """Outcome of the desktop agent's goal attempt."""
    goal: str
    achieved: bool = False
    steps_taken: int = 0
    history: List[str] = field(default_factory=list)
    stuck_reason: str = ""
    screenshots: List[str] = field(default_factory=list)

    def __post_init__(self):
        self.achieved = self.achieved is True and not (
            isinstance(self.stuck_reason, str)
            and self.stuck_reason.strip())
        self.goal = self.goal[:4000] if isinstance(self.goal, str) else ""
        self.stuck_reason = self.stuck_reason[:1000] \
            if isinstance(self.stuck_reason, str) else ""
        from friday.browser_unknown import _bounded_note
        self.goal = _bounded_note(self.goal, 500)
        self.stuck_reason = _bounded_note(self.stuck_reason, 1000)
        for attr in ("history", "screenshots"):
            value = getattr(self, attr)
            # Bounded scan: a huge history list must not be
            # walked whole to keep its first 100 strings.
            setattr(self, attr, [_bounded_note(v, 1000)
                                 for v in value[:1000]
                                 if isinstance(v, str)][:100]
                    if isinstance(value, (list, tuple)) else [])
        if isinstance(self.steps_taken, bool) or not isinstance(
                self.steps_taken, int) \
                or not 0 <= self.steps_taken <= 100000:
            self.steps_taken = 0


def _extract_credentials(goal: str) -> Dict[str, str]:
    """Detect a password travelling in goal text (never used)."""
    creds = {}
    for pattern in [
        r"(?:password|passwd|pwd|pass)[:=\s]+([^\s,\.]+)",
        r"(?:api[ _-]?key|secret|token)[:=\s]+([^\s,\.]+)",
    ]:
        m = re.search(pattern, goal, re.IGNORECASE)
        if m:
            creds["password"] = m.group(1).strip("\"'")
            break
    return creds


class DesktopAgent:
    """Retired legacy lane. ``run`` always refuses, fail-closed."""

    def __init__(self, model_router, *, max_steps: int = 20) -> None:
        self._router = model_router
        self._max_steps = max_steps if isinstance(max_steps, int) \
            and not isinstance(max_steps, bool) \
            and 0 <= max_steps <= 1000 else 20

    def run(self, goal: str) -> DesktopAgentResult:
        """Refuse honestly: no screenshot, no model call, no input."""
        return self._run_inner(goal)

    def _run_inner(self, goal: str) -> DesktopAgentResult:
        goal = goal[:4000] if isinstance(goal, str) else ""
        # Goal text may carry a credential: never echo it back.
        from friday.browser_unknown import _bounded_note
        result = DesktopAgentResult(goal=_bounded_note(goal, 500))
        # Credentials never travel in goal text: refuse and point
        # at the credential broker / secure settings instead of
        # parsing and typing a password from the prompt.
        if _extract_credentials(goal).get("password"):
            result.stuck_reason = (
                "goal contains a password; credentials belong in "
                "JARVIS secure settings / credential broker, "
                "never in the task text")
            return result
        result.stuck_reason = RETIRED_REASON
        return result
