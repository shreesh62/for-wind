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

from friday.exc_note import exc_note
from friday.human.executor import KillSwitch
from friday.secrets_text import redact as _redact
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
        def _text(value, limit):
            return _redact(value)[:limit] \
                if isinstance(value, str) else ""
        route = None
        if isinstance(self.route, RouteDecision):
            try:
                route = self.route.to_dict()
            except Exception:
                route = None
        lane = None
        if isinstance(self.human_lane, HumanLane):
            try:
                lane = self.human_lane.to_dict()
            except Exception:
                lane = None
        attempts = self.attempts if isinstance(
            self.attempts, (list, tuple)) else []
        return {"goal": _text(self.goal, 500),
                "ok": self.ok is True,
                "route": route,
                "evidence": _text(self.evidence, 1000),
                "attempts": [_text(a, 200)
                             for a in list(attempts)[:50]],
                "human_lane": lane,
                "foreground_disturbed":
                    self.foreground_disturbed is True}


class WindowsOperator:
    def __init__(self, planner: Optional[WindowsPlanner] = None,
                 kill_switch: Optional[KillSwitch] = None,
                 announce: Optional[Callable[[str], None]] = None):
        # Only None defaults: a corrupt falsy kill switch /
        # announcer must not be silently replaced by a fresh
        # untripped switch / silent announcer.
        self.planner = planner if planner is not None \
            else WindowsPlanner()
        self.kill_switch = kill_switch if kill_switch is not None \
            else KillSwitch()
        self.announce = announce if announce is not None \
            else (lambda msg: None)
        self._foreground = threading.Lock()

    def run(self, goal: str,
            attempts: Dict[Rung, Callable[[], str]],
            *, locked: bool = False, captcha: bool = False,
            payment: bool = False, elevated_target: bool = False,
            foreground_before: Optional[int] = None,
            foreground_after: Optional[Callable[[], int]] = None,
            background_only: bool = False,
            cursor_before=None,
            cursor_after: Optional[Callable] = None
            ) -> WindowsTaskResult:
        if not isinstance(goal, str) or not goal.strip() \
                or len(goal) > 20000:
            return WindowsTaskResult(
                goal[:200] if isinstance(goal, str) else "",
                False, evidence="invalid goal; nothing run")
        if not isinstance(attempts, dict) or len(attempts) > 64:
            return WindowsTaskResult(
                goal, False,
                evidence="invalid attempts; nothing run")
        # Malformed flags are unknown, hence treated as the
        # restrictive value, never as permission.
        locked = locked is not False
        captcha = captcha is not False
        payment = payment is not False
        elevated_target = elevated_target is not False
        # Corrupt background_only is restrictive (background
        # only), never permission to steal foreground.
        background_only = background_only is not False
        if getattr(self.kill_switch, "tripped", True) is not False:
            return WindowsTaskResult(
                goal, False, evidence="kill switch engaged; stopped")
        try:
            route = self.planner.route(
                goal, locked=locked, captcha=captcha, payment=payment,
                elevated_target=elevated_target)
        except Exception as exc:  # noqa: BLE001
            return WindowsTaskResult(
                goal, False,
                evidence=f"planner failed: {type(exc).__name__}; "
                         "nothing run")
        if route is None:
            return WindowsTaskResult(
                goal, False,
                evidence="no matrix entry; human operator/planner "
                         "handles novel goals")
        route_kind = getattr(route, "route", None)
        reason = getattr(route, "reason", "")
        reason = reason if isinstance(reason, str) else ""
        if route_kind in ("denied", "ask"):
            return WindowsTaskResult(goal, False, route=route,
                                     evidence=reason)
        if route_kind == "human_lane":
            try:
                self.announce(f"waiting for you: {reason}")
            except Exception:  # noqa: BLE001
                pass
            return WindowsTaskResult(
                goal, False, route=route, evidence=reason,
                human_lane=getattr(route, "human_lane", None))
        if route_kind not in ("official", "gui"):
            # An unknown route kind is not permission to walk
            # the ladder with whatever attempts were supplied.
            return WindowsTaskResult(
                goal, False, route=route,
                evidence=f"unknown route {route_kind!r}; nothing run")
        # Foreground rung is announced and serialised, never silent.
        if background_only and Rung.FOREGROUND in attempts:
            attempts = {r: f for r, f in attempts.items()
                        if r is not Rung.FOREGROUND}
        wrapped: Dict[Rung, Callable[[], str]] = {}
        for rung, fn in attempts.items():
            if rung is Rung.FOREGROUND:
                def _fg(fn=fn):
                    with self._foreground:
                        # Announced, never silent: if the
                        # announcement itself fails, the
                        # foreground attempt does not run.
                        self.announce("using foreground input")
                        if getattr(self.kill_switch, "tripped",
                                   True) is not False:
                            raise RuntimeError(
                                "kill switch engaged")
                        return fn()
                wrapped[rung] = _fg
            else:
                wrapped[rung] = fn
        # Only callable attempts on known rungs.
        wrapped = {r: f for r, f in wrapped.items()
                   if isinstance(r, Rung) and callable(f)}
        if not wrapped:
            return WindowsTaskResult(
                goal, False, route=route,
                evidence="no callable attempts; nothing run")
        result: LadderResult = walk_ladder(
            wrapped,
            human_lane=getattr(route, "human_lane", None),
            should_stop=lambda: getattr(
                self.kill_switch, "tripped", True) is not False)
        result_ok = getattr(result, "ok", None) is True
        result_attempts = getattr(result, "attempts", [])
        if not isinstance(result_attempts, (list, tuple)):
            result_attempts = []
        result_attempts = [_redact(a)[:200]
                           if isinstance(a, str) else ""
                           for a in list(result_attempts)[:50]]
        result_evidence = getattr(result, "evidence", "")
        if not isinstance(result_evidence, str):
            result_evidence = ""
        result_evidence = _redact(result_evidence)[:1000]
        result_rung = getattr(result, "rung", None)
        result_lane = getattr(result, "human_lane", None)
        if getattr(self.kill_switch, "tripped", True) is not False:
            # Kill engaged during the task: even a claimed-ok
            # ladder result is not reported as success.
            return WindowsTaskResult(
                goal, False, route=route,
                evidence="kill switch engaged mid-task; stopped "
                         "(outcome not trusted as success)",
                attempts=result_attempts,
                human_lane=result_lane)
        if result_rung is Rung.FOREGROUND:
            # Announced and serialised, but the foreground WAS
            # used: report disturbance honestly, never claim zero.
            disturbed = True
        elif foreground_before is None or foreground_after is None \
                or cursor_before is None or cursor_after is None:
            # Background proof is cursor AND foreground.  A
            # present proof that shows movement is a proven
            # disturbance even if the other proof is missing;
            # otherwise zero disturbance is unproven.
            _proven_disturbed = False
            try:
                if foreground_before is not None and \
                        foreground_after is not None:
                    _fa = foreground_after()
                    _proven_disturbed = isinstance(_fa, int) \
                        and not isinstance(_fa, bool) \
                        and _fa > 0 and isinstance(
                            foreground_before, int) \
                        and foreground_before > 0 \
                        and _fa != foreground_before
                if not _proven_disturbed and \
                        cursor_before is not None and \
                        cursor_after is not None:
                    def _cur(v):
                        if not isinstance(v, (list, tuple)) \
                                or len(v) != 2 or any(
                                    isinstance(x, bool) or not
                                    isinstance(x, int)
                                    or abs(x) > 100000 for x in v):
                            raise TypeError("cursor unknown")
                        return (v[0], v[1])
                    _proven_disturbed = _cur(cursor_after()) \
                        != _cur(cursor_before)
            except Exception:  # noqa: BLE001 - unverified below
                _proven_disturbed = False
            if _proven_disturbed:
                return WindowsTaskResult(
                    goal, False, route=route,
                    evidence="background lane disturbed "
                             "foreground/cursor: bug, "
                             "result rejected",
                    attempts=result_attempts,
                    human_lane=result_lane,
                    foreground_disturbed=True)
            _missing = ("foreground" if foreground_before is None
                        or foreground_after is None else "cursor")
            return WindowsTaskResult(
                goal, False, route=route,
                evidence="background disturbance unverified: no "
                f"{_missing} snapshot source attached; result not "
                "trusted as background-safe",
                attempts=result_attempts,
                human_lane=result_lane,
                foreground_disturbed=False)
        else:
            try:
                _after = foreground_after()
                if not isinstance(_after, int) \
                        or isinstance(_after, bool) \
                        or not isinstance(foreground_before, int) \
                        or isinstance(foreground_before, bool) \
                        or _after <= 0 or foreground_before <= 0:
                    # 0/negative = no/unknown foreground window:
                    # unknown never reads as undisturbed.
                    raise TypeError("foreground snapshot unknown")
                def _cursor(value):
                    if not isinstance(value, (list, tuple)) \
                            or len(value) != 2 or any(
                                isinstance(v, bool) or not
                                isinstance(v, int)
                                or abs(v) > 100000 for v in value):
                        raise TypeError("cursor snapshot unknown")
                    return (value[0], value[1])
                disturbed = _after != foreground_before or \
                    _cursor(cursor_after()) != _cursor(cursor_before)
            except Exception as exc:
                return WindowsTaskResult(
                    goal, False, route=route,
                    evidence="background disturbance unverified: "
                    f"foreground/cursor snapshot failed "
                    f"({exc_note(exc)}) "
                    "after the task; "
                    "result not trusted as background-safe",
                    attempts=result_attempts,
                    human_lane=result_lane,
                    foreground_disturbed=False)
        foreground_used = result_rung is Rung.FOREGROUND
        return WindowsTaskResult(
            goal, result_ok and (foreground_used or not disturbed),
            route=route,
            evidence=(result_evidence if foreground_used
                      or not disturbed else
                      "background lane disturbed foreground/cursor: "
                      "bug, result rejected"),
            attempts=result_attempts,
            human_lane=result_lane,
            foreground_disturbed=disturbed)
