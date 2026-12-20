"""Windows operator: matrix route -> ladder -> evidence.

Integrates with slice 3 human operator: service tasks execute as
GUI steps in real Chrome/apps; OS tasks execute through official
Windows adapters. Background lanes must show zero foreground/
cursor disturbance; foreground escalation is announced, never
silent. Kill switch and nine toggles govern everything.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

from friday.human.executor import KillSwitch
from friday.windows.matrix import (
    HumanLane, LadderResult, RouteDecision, WindowsPlanner,
    walk_ladder)
from friday.windows.probes import Rung


@dataclass
class WindowsTaskResult:
    goal: str
    ok: bool
    route: Optional[RouteDecision] = None
    evidence: str = ""
    attempts: List[str] = field(default_factory=list)
    human_lane: Optional[HumanLane] = None
    foreground_disturbed: bool = False

    def to_dict(self) -> dict:
        return {"goal": self.goal, "ok": self.ok,
                "route": self.route.to_dict() if self.route else None,
                "evidence": self.evidence,
                "attempts": self.attempts,
                "human_lane": (self.human_lane.to_dict()
                               if self.human_lane else None),
                "foreground_disturbed": self.foreground_disturbed}


class WindowsOperator:
    def __init__(self, planner: Optional[WindowsPlanner] = None,
                 kill_switch: Optional[KillSwitch] = None,
                 announce: Optional[Callable[[str], None]] = None):
        self.planner = planner or WindowsPlanner()
        self.kill_switch = kill_switch or KillSwitch()
        self.announce = announce or (lambda msg: None)
        self._foreground = threading.Lock()

    def run(self, goal: str,
            attempts: Dict[Rung, Callable[[], str]],
            *, locked: bool = False, captcha: bool = False,
            payment: bool = False, elevated_target: bool = False,
            foreground_before: Optional[int] = None,
            foreground_after: Optional[Callable[[], int]] = None,
            background_only: bool = False
            ) -> WindowsTaskResult:
        if self.kill_switch.tripped:
            return WindowsTaskResult(
                goal, False, evidence="kill switch engaged; stopped")
        route = self.planner.route(
            goal, locked=locked, captcha=captcha, payment=payment,
            elevated_target=elevated_target)
        if route is None:
            return WindowsTaskResult(
                goal, False,
                evidence="no matrix entry; human operator/planner "
                         "handles novel goals")
        if route.route in ("denied", "ask"):
            return WindowsTaskResult(goal, False, route=route,
                                     evidence=route.reason)
        if route.route == "human_lane":
            self.announce(f"waiting for you: {route.reason}")
            return WindowsTaskResult(
                goal, False, route=route, evidence=route.reason,
                human_lane=route.human_lane)
        # Foreground rung is announced and serialised, never silent.
        if background_only and Rung.FOREGROUND in attempts:
            attempts = {r: f for r, f in attempts.items()
                        if r is not Rung.FOREGROUND}
        wrapped: Dict[Rung, Callable[[], str]] = {}
        for rung, fn in attempts.items():
            if rung is Rung.FOREGROUND:
                def _fg(fn=fn):
                    with self._foreground:
                        self.announce("using foreground input")
                        return fn()
                wrapped[rung] = _fg
            else:
                wrapped[rung] = fn
        result: LadderResult = walk_ladder(
            wrapped, should_stop=lambda: self.kill_switch.tripped)
        if self.kill_switch.tripped and not result.ok:
            return WindowsTaskResult(
                goal, False, route=route,
                evidence="kill switch engaged mid-task; stopped",
                attempts=result.attempts,
                human_lane=result.human_lane)
        if result.rung is Rung.FOREGROUND:
            # Announced and serialised, but the foreground WAS
            # used: report disturbance honestly, never claim zero.
            disturbed = True
        elif foreground_before is None or foreground_after is None:
            # No snapshot source: cannot claim zero disturbance.
            return WindowsTaskResult(
                goal, False, route=route,
                evidence="background disturbance unverified: no "
                "foreground snapshot source attached; result not "
                "trusted as background-safe",
                attempts=result.attempts,
                human_lane=result.human_lane,
                foreground_disturbed=False)
        else:
            try:
                disturbed = foreground_after() != foreground_before
            except Exception:
                return WindowsTaskResult(
                    goal, False, route=route,
                    evidence="background disturbance unverified: "
                    "foreground snapshot failed after the task; "
                    "result not trusted as background-safe",
                    attempts=result.attempts,
                    human_lane=result.human_lane,
                    foreground_disturbed=False)
        foreground_used = result.rung is Rung.FOREGROUND
        return WindowsTaskResult(
            goal, result.ok and (foreground_used or not disturbed),
            route=route,
            evidence=(result.evidence if foreground_used
                      or not disturbed else
                      "background lane disturbed foreground: bug, "
                      "result rejected"),
            attempts=result.attempts,
            human_lane=result.human_lane,
            foreground_disturbed=disturbed)
