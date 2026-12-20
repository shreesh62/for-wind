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

import hashlib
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
import re as _re
_PAYMENT_STEP = _re.compile(
    r"\b(pay|payment|buy|purchase|checkout|confirm purchase|order|"
    r"book|subscribe|transfer|send money|upi|place order|paytm|"
    r"confirm order|pay now)\b", _re.IGNORECASE)
_CONSEQUENTIAL_STEP = _re.compile(
    r"\b(delete|remove|submit|send|post|publish)\b",
    _re.IGNORECASE)
_NON_IDEMPOTENT = ("click", "key", "type")
# Form-submit steps: repeating one creates a duplicate registration/
# order/message (tough-b D9). Guarded by SubmitGuard below.
_SUBMIT_STEP = _re.compile(
    r"\b(submit|register|sign up|signup|apply now|place order|"
    r"confirm order|checkout|pay now|send|post|publish|book now)\b",
    _re.IGNORECASE)
_EXPLICIT_FAILURE = _re.compile(
    r"(?i)\b(error|invalid|validation|failed|failure|try again|"
    r"server error|500|422|required field|please correct)\b")


class SubmitGuard:
    """Idempotency guard for consequential form submissions.

    One identical submission (same goal, target, field text and
    page) may take effect once. After a verified success, or after
    an acted-but-unverified submit (it may already have landed), an
    identical re-submit is refused until the result is checked or
    the guard expires. An explicit failure page (validation/500)
    releases the guard so a corrected retry can go through, and
    changed field values are a different key, never blocked."""

    def __init__(self, ttl_s: float = 600.0,
                 clock=time.monotonic) -> None:
        self.ttl_s = ttl_s
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: dict = {}   # key -> (state, expires_at)

    @staticmethod
    def key_for(goal: str, step, url: str = "") -> str:
        raw = "|".join((
            " ".join(str(goal).lower().split()),
            step.action,
            " ".join(str(step.target).lower().split()),
            str(step.text or ""),
            str(url or "").split("?")[0]))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    def check(self, key: str):
        """(allowed, state). Expired entries are forgotten."""
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return True, ""
            state, expires = entry
            if self._clock() >= expires:
                del self._entries[key]
                return True, ""
            return False, state

    def record(self, key: str, state: str) -> None:
        with self._lock:
            if state == "failed_explicit":
                self._entries.pop(key, None)
                return
            self._entries[key] = (state,
                                  self._clock() + self.ttl_s)

    def reset(self, key: str = "") -> None:
        with self._lock:
            if key:
                self._entries.pop(key, None)
            else:
                self._entries.clear()


@dataclass
class StepResult:
    step: RoutineStep
    ok: bool
    evidence: str = ""
    attempts: int = 1
    repaired: bool = False
    timing_ms: float = 0.0   # observe+act+verify wall time

    def to_dict(self) -> dict:
        return {"action": self.step.action, "target": self.step.target,
                "ok": self.ok, "evidence": self.evidence,
                "attempts": self.attempts, "repaired": self.repaired,
                "timing_ms": round(self.timing_ms, 1)}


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
                 max_attempts: int = 3,
                 lane_router=None, focus_guard=None,
                 submit_guard: Optional[SubmitGuard] = None,
                 submit_ttl_s: float = 600.0) -> None:
        self.surface = surface
        self.gate = gate
        self.routines = routines
        self.kill = kill or KillSwitch()
        self.pace = pace_seconds
        self._sleep = sleeper
        self._on_orb = on_orb or (lambda state: None)
        self.max_attempts = max_attempts
        # ONE lock per surface across lanes: foreground and
        # background can never drive the same surface at once.
        self._surface_lock = threading.RLock()
        self._foreground = self._surface_lock
        self._background = self._surface_lock
        from friday.human.lanes import LaneRouter
        self.lane_router = lane_router or LaneRouter()
        self.focus_guard = focus_guard
        self.submit_guard = submit_guard or SubmitGuard(
            ttl_s=submit_ttl_s)
        # Snapshot reuse: verified after-observation of step N is
        # the before-observation of step N+1 (halves snapshots,
        # the dominant per-step cost vs capture-speed agents).
        self._obs_cache = None
        self.observe_count = 0

    # -- public -----------------------------------------------------------
    def run(self, goal: str, toggle: str,
            steps: Optional[List[RoutineStep]] = None, *,
            lane: str = "foreground",
            replan: Optional[Callable[[str, Observation],
                                       List[RoutineStep]]] = None
            ) -> TaskResult:
        """Run a goal. Learned routine first (verified replay); explicit
        steps next; replan callback supplies steps for novel goals."""
        if lane not in ("foreground", "background"):
            return TaskResult(goal, False, status="denied",
                              detail=f"unknown lane {lane!r} refused")
        self._lane, self._toggle = lane, toggle
        decision = self.gate.check(toggle, f"operator:{goal}")
        if not decision.allowed:
            status = ("needs_approval" if decision.needs_approval
                      else "denied")
            self._on_orb("waiting" if decision.needs_approval else "idle")
            return TaskResult(goal, False, status=status,
                              detail=decision.reason)
        # Consequential goal/step gate independent of caller toggle.
        _steps_text = " ".join(
            f"{st.action} {st.target} {st.text}" for st in (steps or []))
        if _PAYMENT_STEP.search(goal) or \
                _PAYMENT_STEP.search(_steps_text):
            pay = self.gate.check(
                "shopping_payments",
                f"operator-step:{goal} {_steps_text}".strip())
            if not pay.allowed:
                return TaskResult(
                    goal, False,
                    status=("needs_approval" if pay.needs_approval
                            else "denied"),
                    detail="consequential step needs exact approval: "
                           + pay.reason)
        if self.kill.tripped:
            return TaskResult(goal, False, status="killed",
                              detail="kill switch tripped")
        with self._surface_lock:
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
                self._completed = [(r.step.action, r.step.target)
                                   for r in result.steps if r.ok]
            if steps is None:
                if replan is None:
                    return TaskResult(
                        goal, False, status="failed",
                        detail="no routine, steps or planner for goal")
                steps = replan(goal, self.surface.observe())
            completed = getattr(self, "_completed", [])
            if completed:
                steps = [st for st in steps
                         if (st.action, st.target) not in completed]
                self._completed = []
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
        self._obs_cache = None  # never reuse across tasks
        results: List[StepResult] = []
        final_text = ""
        completed = []
        for step in steps:
            # Toggle revocation mid-task stops the next step.
            toggle = getattr(self, "_toggle", "browser")
            decision = self.gate.check(toggle, "operator:step")
            if not decision.allowed:
                return TaskResult(
                    goal, False, results,
                    status=("needs_approval"
                            if decision.needs_approval else "denied"),
                    detail=decision.reason)
            if self.kill.tripped:
                self._on_orb("error")
                return TaskResult(goal, False, results, status="killed",
                                  detail="kill switch tripped")
            result, final_text = self._step(
                step, replan, goal, completed=completed)
            results.append(result)
            if result.ok:
                completed.append((step.action, step.target))
            if not result.ok:
                return TaskResult(goal, False, results, status="failed",
                                  detail=result.evidence,
                                  final_text=final_text)
        return TaskResult(goal, True, results, final_text=final_text)

    def _observe(self, *, fresh: bool = False):
        if self._obs_cache is not None and not fresh:
            obs, self._obs_cache = self._obs_cache, None
            return obs
        self.observe_count += 1
        return self.surface.observe()

    def _step(self, step: RoutineStep, replan, goal: str, completed=None):
        """Observation-bound step with verification and repair."""
        _t0 = time.monotonic()
        result, final = self._step_inner(step, replan, goal, completed)
        result.timing_ms = (time.monotonic() - _t0) * 1000.0
        return result, final

    def _step_inner(self, step: RoutineStep, replan, goal: str,
                    completed=None):
        if getattr(self, "_lane", "foreground") == "background":
            surface_name = getattr(self.surface, "name", "")
            kind = ("cdp_input" if surface_name == "browser"
                    and step.action in ("click", "type", "key")
                    else "read_tree" if step.action in (
                        "read", "screenshot", "scroll", "wait")
                    else "send_input")
            decision = self.lane_router.route(kind)
            if decision.lane != "background":
                return StepResult(
                    step, False,
                    f"background_unavailable: {decision.reason}",
                    1), ""
        _step_text = f"{step.action} {step.target} {step.text}"
        if _PAYMENT_STEP.search(_step_text) or \
                _CONSEQUENTIAL_STEP.search(_step_text):
            _gate_toggle = ("shopping_payments"
                            if _PAYMENT_STEP.search(_step_text)
                            else getattr(self, "_toggle", "browser"))
            pay = self.gate.check(
                _gate_toggle,
                f"operator-step:{step.action} {step.target}")
            if not pay.allowed:
                return StepResult(
                    step, False,
                    "needs exact approval: " + pay.reason, 1), ""
        last_evidence = ""
        submit_key = ""
        for attempt in range(1, self.max_attempts + 1):
            if self.kill.tripped:
                return StepResult(step, False, "killed", attempt), ""
            # Fresh eyes, always -- but a just-verified after-obs
            # from the previous step IS fresh (same surface, no
            # action since), so reuse it instead of re-snapshotting.
            before = self._observe(fresh=attempt > 1)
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
            if step.action in ("click", "key") and \
                    _SUBMIT_STEP.search(_step_text):
                submit_key = self.submit_guard.key_for(
                    goal, step, getattr(before, "url", ""))
                allowed, state = self.submit_guard.check(submit_key)
                if not allowed:
                    return StepResult(
                        step, False,
                        f"double-submit guard: identical form "
                        f"submission already {state} (idempotency "
                        f"key {submit_key}); verify the result "
                        "before resubmitting, a repeat would create "
                        "a duplicate", attempt), ""
            try:
                output = self._act(step, before, fuzzy=attempt > 1)
            except Exception as exc:              # surface hiccup = repair
                last_evidence = f"{type(exc).__name__}: {exc}"
                self._sleep(self.pace)
                continue
            self._sleep(self.pace)                # human pacing
            self.observe_count += 1
            after = self.surface.observe()        # evidence, not hope
            ok, evidence = self._verify(step, before, after, output)
            self._obs_cache = after if ok else None
            if submit_key:
                if ok:
                    self.submit_guard.record(submit_key, "succeeded")
                elif _EXPLICIT_FAILURE.search(
                        getattr(after, "text", "") or ""):
                    # Validation/server error page: the submission
                    # did not land; a corrected retry is allowed.
                    self.submit_guard.record(
                        submit_key, "failed_explicit")
                else:
                    self.submit_guard.record(
                        submit_key, "submitted_unverified")
            if ok:
                return (StepResult(step, True, evidence, attempt,
                                   repaired=attempt > 1),
                        after.text if step.action == "read" else "")
            last_evidence = evidence
            if step.action in _NON_IDEMPOTENT:
                # Acted but unverified: repeating could double-pay/
                # double-send/double-type. Never retry (B-C4).
                return StepResult(
                    step, False,
                    evidence + "; not retried: non-idempotent "
                    "action may already have taken effect",
                    attempt), ""
            # Repair: ask planner for a corrected tail once, if wired.
            if replan is not None and attempt == self.max_attempts - 1:
                try:
                    fixed = replan(goal, after)
                    if fixed and completed:
                        fixed = [st for st in fixed
                                 if (st.action, st.target)
                                 not in completed]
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
            element = None
            for _role in ("button", "link", ""):
                try:
                    element = obs.find(step.target, role=_role,
                                       fuzzy=fuzzy)
                except LookupError:
                    raise
                if element is not None:
                    break
            if element is None:
                raise LookupError(f"no element matching {step.target!r} "
                                  f"on {obs.title!r}")
            self.surface.click(element)
        elif action == "type":
            element = None
            if step.target:
                for _role in ("textbox", "input", "textarea", ""):
                    element = obs.find(step.target, role=_role,
                                       fuzzy=fuzzy)
                    if element is not None:
                        break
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
            if after.contains(step.expect) and (
                    not before.contains(step.expect)
                    or diff(before, after).changed):
                return True, f"evidence: {step.expect!r} present"
            if after.contains(step.expect):
                if step.action == "open":
                    from urllib.parse import urlparse
                    if urlparse(step.target).hostname == \
                            urlparse(after.url).hostname:
                        return True, "evidence: already at target"
                return False, (f"{step.expect!r} was already present "
                               "before acting; not evidence")
            return False, f"expected {step.expect!r} not seen on " \
                          f"{after.title!r}"
        if step.action == "open":
            from urllib.parse import urlparse
            _want = urlparse(step.target).hostname
            _got = urlparse(after.url).hostname
            changed = diff(before, after).changed and (
                not _want or _want == _got)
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
