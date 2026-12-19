"""Human operator: perceive -> plan -> act -> verify -> repair.

The systematic order of a human brain, automated: observe the real
surface, resolve the target in that fresh observation, act with human
pacing, re-observe, and demand evidence the step worked. On mismatch,
repair: re-observe, fuzzy re-resolve, retry, then re-plan via callback.
Successful trajectories become learned routines for instant replay.

Governance is the nine broad toggles through ProfileGate -- one yes
for email, then JARVIS just uses Gmail in Chrome like its user does.
Kill switch and foreground lock are first-class: one foreground actor,
background lanes bounded, stop means stop.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, List, Optional

from friday.human.perception import Observation, diff
from friday.human.routines import Routine, RoutineStep, RoutineStore
from friday.human.surfaces import Surface
from friday.profile.autonomy import ProfileGate

ACTIONS = ("open", "click", "type", "key", "scroll", "wait", "read",
           "screenshot")


@dataclass
class StepResult:
    step: RoutineStep
    ok: bool
    evidence: str = ""
    attempts: int = 1
    repaired: bool = False

    def to_dict(self) -> dict:
        return {"action": self.step.action, "target": self.step.target,
                "ok": self.ok, "evidence": self.evidence,
                "attempts": self.attempts, "repaired": self.repaired}


@dataclass
class TaskResult:
    goal: str
    ok: bool
    steps: List[StepResult] = field(default_factory=list)
    status: str = "done"   # done|denied|needs_approval|killed|failed
    detail: str = ""
    via_routine: bool = False
    final_text: str = ""

    def to_dict(self) -> dict:
        return {"goal": self.goal, "ok": self.ok, "status": self.status,
                "detail": self.detail, "via_routine": self.via_routine,
                "steps": [s.to_dict() for s in self.steps],
                "final_text": self.final_text[:2000]}


class KillSwitch:
    def __init__(self) -> None:
        self._event = threading.Event()

    def trip(self) -> None:
        self._event.set()

    def reset(self) -> None:
        self._event.clear()

    @property
    def tripped(self) -> bool:
        return self._event.is_set()


class HumanOperator:
    def __init__(self, surface: Surface, gate: ProfileGate, *,
                 routines: Optional[RoutineStore] = None,
                 kill: Optional[KillSwitch] = None,
                 pace_seconds: float = 0.15,
                 sleeper: Callable[[float], None] = time.sleep,
                 on_orb: Optional[Callable[[str], None]] = None,
                 max_attempts: int = 3) -> None:
        self.surface = surface
        self.gate = gate
        self.routines = routines
        self.kill = kill or KillSwitch()
        self.pace = pace_seconds
        self._sleep = sleeper
        self._on_orb = on_orb or (lambda state: None)
        self.max_attempts = max_attempts
        self._foreground = threading.Lock()          # one foreground actor
        self._background = threading.Semaphore(2)    # bounded bg lanes

    # -- public -----------------------------------------------------------
    def run(self, goal: str, toggle: str,
            steps: Optional[List[RoutineStep]] = None, *,
            lane: str = "foreground",
            replan: Optional[Callable[[str, Observation],
                                       List[RoutineStep]]] = None
            ) -> TaskResult:
        """Run a goal. Learned routine first (verified replay); explicit
        steps next; replan callback supplies steps for novel goals."""
        decision = self.gate.check(toggle, f"operator:{goal}")
        if not decision.allowed:
            status = ("needs_approval" if decision.needs_approval
                      else "denied")
            self._on_orb("waiting" if decision.needs_approval else "idle")
            return TaskResult(goal, False, status=status,
                              detail=decision.reason)

        if self.kill.tripped:
            return TaskResult(goal, False, status="killed",
                              detail="kill switch tripped")
        lock = (self._foreground if lane == "foreground"
                else self._background)
        with lock:
            if self.kill.tripped:
                return TaskResult(goal, False, status="killed",
                                  detail="kill switch tripped")
            decision = self.gate.check(toggle, f"operator:{goal}")
            if not decision.allowed:
                status = ("needs_approval" if decision.needs_approval
                          else "denied")
                return TaskResult(goal, False, status=status,
                                  detail=decision.reason)
            return self._run_locked(goal, toggle, steps, replan)

    def _run_locked(self, goal, toggle, steps, replan) -> TaskResult:
        self._on_orb("acting")
        try:
            routine = self.routines.get(goal) if self.routines else None
            if steps is None and routine is not None:
                result = self._execute(goal, routine.steps, replan)
                result.via_routine = True
                if self.routines:
                    self.routines.mark(goal, success=result.ok)
                if result.ok:
                    return result
                # Layout changed: routine invalidated by mark() after
                # repeated failure; fall through to fresh planning now.
                if replan is None:
                    return result
                steps = None
            if steps is None:
                if replan is None:
                    return TaskResult(
                        goal, False, status="failed",
                        detail="no routine, steps or planner for goal")
                steps = replan(goal, self.surface.observe())
            result = self._execute(goal, steps, replan)
            if result.ok and self.routines is not None:
                recorded = [RoutineStep(
                    action=s.step.action, target=s.step.target,
                    text=s.step.text, expect=s.step.expect,
                    layout_hash=s.step.layout_hash)
                    for s in result.steps]
                self.routines.record(goal, toggle, recorded)
            return result
        finally:
            self._on_orb("idle")

    # -- execution ---------------------------------------------------------
    def _execute(self, goal: str, steps: List[RoutineStep],
                 replan) -> TaskResult:
        results: List[StepResult] = []
        final_text = ""
        for step in steps:
            if self.kill.tripped:
                self._on_orb("error")
                return TaskResult(goal, False, results, status="killed",
                                  detail="kill switch tripped")
            result, final_text = self._step(step, replan, goal)
            results.append(result)
            if not result.ok:
                return TaskResult(goal, False, results, status="failed",
                                  detail=result.evidence,
                                  final_text=final_text)
        return TaskResult(goal, True, results, final_text=final_text)

    def _step(self, step: RoutineStep, replan, goal: str):
        """Observation-bound step with verification and repair."""
        last_evidence = ""
        for attempt in range(1, self.max_attempts + 1):
            if self.kill.tripped:
                return StepResult(step, False, "killed", attempt), ""
            before = self.surface.observe()       # fresh eyes, always
            if step.layout_hash and \
                    step.layout_hash != before.layout_hash:
                # Layout changed since routine was learned: do not
                # blindly replay; fail so re-plan/invalidation runs.
                last_evidence = (
                    "layout changed since routine was learned "
                    f"({step.layout_hash} != {before.layout_hash}); "
                    "re-plan required")
                if attempt == self.max_attempts:
                    break
                self._sleep(self.pace)
                continue
            if not step.layout_hash:
                step.layout_hash = before.layout_hash
            try:
                output = self._act(step, before, fuzzy=attempt > 1)
            except Exception as exc:              # surface hiccup = repair
                last_evidence = f"{type(exc).__name__}: {exc}"
                self._sleep(self.pace)
                continue
            self._sleep(self.pace)                # human pacing
            after = self.surface.observe()        # evidence, not hope
            ok, evidence = self._verify(step, before, after, output)
            if ok:
                return (StepResult(step, True, evidence, attempt,
                                   repaired=attempt > 1),
                        after.text if step.action == "read" else "")
            last_evidence = evidence
            # Repair: ask planner for a corrected tail once, if wired.
            if replan is not None and attempt == self.max_attempts - 1:
                try:
                    fixed = replan(goal, after)
                    if fixed:
                        sub = self._execute(goal, fixed, None)
                        if sub.ok:
                            return (StepResult(step, True,
                                               "repaired by re-plan",
                                               attempt, repaired=True),
                                    sub.final_text)
                except Exception as exc:
                    last_evidence = f"replan failed: {exc}"
        return StepResult(step, False, last_evidence,
                          self.max_attempts), ""

    def _act(self, step: RoutineStep, obs: Observation,
             *, fuzzy: bool) -> Any:
        action = step.action
        if action not in ACTIONS:
            raise ValueError(f"unknown action: {action!r}")
        if action == "open":
            self.surface.open(step.target)
        elif action == "click":
            element = obs.find(step.target, fuzzy=fuzzy)
            if element is None:
                raise LookupError(f"no element matching {step.target!r} "
                                  f"on {obs.title!r}")
            self.surface.click(element)
        elif action == "type":
            element = (obs.find(step.target, fuzzy=fuzzy)
                       if step.target else None)
            if step.target and element is None:
                raise LookupError(f"no field matching {step.target!r}")
            self.surface.type_text(element, step.text)
        elif action == "key":
            self.surface.press_key(step.target or step.text)
        elif action == "scroll":
            self.surface.scroll(step.target or "down")
        elif action == "wait":
            self._sleep(self.pace * 2)
        elif action == "read":
            return obs.text
        elif action == "screenshot":
            return self.surface.screenshot()
        return None

    @staticmethod
    def _verify(step: RoutineStep, before: Observation,
                after: Observation, output: Any):
        if step.expect:
            if after.contains(step.expect):
                return True, f"evidence: {step.expect!r} present"
            return False, f"expected {step.expect!r} not seen on " \
                          f"{after.title!r}"
        if step.action == "open":
            changed = diff(before, after).changed or \
                step.target.split("//")[-1].split("/")[0] in after.url
            return changed, ("evidence: surface changed to "
                             f"{after.title!r}") if changed else \
                "open produced no observable change"
        if step.action == "read":
            ok = bool(output and str(output).strip())
            return ok, ("evidence: text read" if ok
                        else "read returned empty text")
        if step.action == "screenshot":
            return bool(output), "evidence: screenshot captured"
        if step.action == "type" and step.text:
            # Pre-existing text is not evidence: require it to be
            # newly present or the surface to have changed.
            newly = after.contains(step.text) and \
                not before.contains(step.text)
            changed = diff(before, after).changed
            ok = newly or changed
            return ok, ("evidence: typed text newly present"
                        if newly else
                        "evidence: surface changed after typing"
                        if changed else
                        "typed text was already present and nothing "
                        "changed; no evidence typing landed")
        # click/key/scroll: structural change (labels/title/url),
        # not mere clock/notification text churn.
        d = diff(before, after)
        changed = bool(d.appeared or d.disappeared
                       or d.title_changed or d.url_changed)
        return changed, ("evidence: layout changed" if changed
                         else "no observable change after action")
