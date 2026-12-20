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
from friday.human.surfaces import Surface, ssrf_refusal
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
    # Delivery/effect/escalation (Cua Driver MIT mechanism shape,
    # original code): how the action was delivered, whether its
    # effect was confirmed by observation, and what to do next
    # when it was not. Background + unconfirmed never claims done.
    delivery: str = ""       # cdp_dom|uia_pattern|foreground|none
    effect: str = ""         # confirmed|unconfirmed|none
    escalation: str = ""     # ""|foreground|ask
    status: str = ""         # ""|needs_choice|...
    candidates: tuple = ()   # scored grounding candidates on ask

    def to_dict(self) -> dict:
        return {"action": self.step.action, "target": self.step.target,
                "ok": self.ok, "evidence": self.evidence,
                "attempts": self.attempts, "repaired": self.repaired,
                "timing_ms": round(self.timing_ms, 1),
                "delivery": self.delivery, "effect": self.effect,
                "escalation": self.escalation, "status": self.status,
                "candidates": [dict(c) for c in self.candidates]}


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
                 background_session=None,
                 submit_guard: Optional[SubmitGuard] = None,
                 submit_ttl_s: float = 600.0,
                 progress=None, cursor=None) -> None:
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
        self.background_session = background_session
        self.submit_guard = submit_guard or SubmitGuard(
            ttl_s=submit_ttl_s)
        # Snapshot reuse: verified after-observation of step N is
        # the before-observation of step N+1 (halves snapshots,
        # the dominant per-step cost vs capture-speed agents).
        self._obs_cache = None
        self.observe_count = 0
        # Virtual cursor + task progress (friday.overlay).  Optional
        # and failure-isolated: UI trouble never breaks execution.
        self.progress = progress
        self.cursor = cursor
        self._ctx = threading.local()

    # -- progress / cursor plumbing --------------------------------------
    def _emit(self, method: str, *args, **kwargs) -> None:
        tracker = getattr(self, "progress", None)
        task_id = getattr(self._ctx, "task_id", "")
        if tracker is None or not task_id:
            return
        try:
            getattr(tracker, method)(task_id, *args, **kwargs)
        except Exception:
            pass

    def _cursor_to(self, step, element, obs, phase: str) -> None:
        """Point the virtual cursor at the resolved target and let
        it travel before the action lands.  No visible target (or a
        stale/moved/scrolled one) = progress only, with the reason
        recorded; the action itself is never blocked by the UI."""
        cursor = getattr(self, "cursor", None)
        task_id = getattr(self._ctx, "task_id", "")
        lane = getattr(self._ctx, "lane", "foreground")
        delivery = "foreground" if lane == "foreground" \
            else "background"
        if cursor is None:
            return
        try:
            from friday.overlay.geometry import (
                geometry_from_observation)
            geometry = geometry_from_observation(
                getattr(element, "bounds", None), obs) \
                if element is not None else None
            if geometry is not None:
                geometry.layout_hash = obs.layout_hash
            intent = cursor.intent_for_geometry(
                task_id, phase, geometry, action=step.action,
                target=step.target, delivery=delivery,
                fast=bool(getattr(self._ctx, "via_routine", False)),
                current_layout_hash=obs.layout_hash)
            self._emit("cursor_intent", intent.summary())
            wait_ms = cursor.arrival_wait_ms() \
                if intent.visible else 0.0
            if wait_ms > 0:
                self._sleep(wait_ms / 1000.0)
        except Exception:
            pass

    def _cursor_status(self, phase: str, label: str) -> None:
        cursor = getattr(self, "cursor", None)
        if cursor is None:
            return
        try:
            intent = cursor.intent(
                getattr(self._ctx, "task_id", ""), phase, None,
                label=label, delivery="none")
            self._emit("cursor_intent", intent.summary())
        except Exception:
            pass

    def _cursor_scroll(self, step, obs) -> None:
        """Scroll points at the visible window centre when known;
        otherwise progress only.  Never a fake element target."""
        cursor = getattr(self, "cursor", None)
        if cursor is None:
            return
        try:
            from friday.overlay.geometry import Rect
            geo = getattr(obs, "geometry", None) or {}
            window = geo.get("window_rect_screen")
            if window and geo.get("page_visible", True) and \
                    not geo.get("window_minimized"):
                rect = Rect.from_seq(window)
                centre = Rect(rect.center[0] - 60,
                              rect.center[1] - 40, 120, 80)
                intent = cursor.intent(
                    getattr(self._ctx, "task_id", ""), "scroll",
                    centre, label="Scrolling "
                    + (step.target or "down"),
                    delivery="foreground"
                    if getattr(self._ctx, "lane", "") == "foreground"
                    else "background")
            else:
                intent = cursor.intent(
                    getattr(self._ctx, "task_id", ""), "scroll",
                    None, label="Scrolling", delivery="none")
                intent.reason = ("window position unknown; "
                                 "progress only")
            self._emit("cursor_intent", intent.summary())
            if intent.visible:
                wait_ms = cursor.arrival_wait_ms()
                if wait_ms > 0:
                    self._sleep(wait_ms / 1000.0)
        except Exception:
            pass

    def _control_check(self) -> str:
        """Cooperative pause/cancel between steps.  Returns
        'run' or 'cancel'."""
        tracker = getattr(self, "progress", None)
        task_id = getattr(self._ctx, "task_id", "")
        if tracker is None or not task_id:
            return "run"
        while True:
            if self.kill.tripped:
                return "cancel"
            flags = tracker.control_flags(task_id)
            if flags.get("cancel"):
                return "cancel"
            if not flags.get("pause"):
                return "run"
            tracker.mark_paused(task_id)
            self._sleep(0.05)

    # -- public -----------------------------------------------------------
    def run(self, goal: str, toggle: str,
            steps: Optional[List[RoutineStep]] = None, *,
            lane: str = "foreground",
            replan: Optional[Callable[[str, Observation],
                                       List[RoutineStep]]] = None,
            task_id: str = "", agent: str = "JARVIS"
            ) -> TaskResult:
        """Run a goal. Learned routine first (verified replay); explicit
        steps next; replan callback supplies steps for novel goals."""
        if lane not in ("foreground", "background"):
            return TaskResult(goal, False, status="denied",
                              detail=f"unknown lane {lane!r} refused")
        self._ctx.task_id = task_id
        self._ctx.lane = lane
        self._ctx.depth = 0
        self._ctx.via_routine = False
        if getattr(self, "progress", None) is not None:
            try:
                self._ctx.task_id = self.progress.create_task(
                    goal, task_id=task_id, lane=lane, agent=agent,
                    kind="operator")
            except Exception:
                pass
        decision = self.gate.check(toggle, f"operator:{goal}")
        if not decision.allowed:
            status = ("needs_approval" if decision.needs_approval
                      else "denied")
            self._on_orb("waiting" if decision.needs_approval else "idle")
            if decision.needs_approval:
                self._emit("waiting_approval",
                           detail=decision.reason)
                self._cursor_status("approval", "Needs you")
            else:
                self._emit("task_error", error=decision.reason,
                           state="denied")
            return TaskResult(goal, False, status=status,
                              detail=decision.reason)
        # Consequential goal/step gate independent of caller toggle.
        _gate_steps = list(steps or [])
        if steps is None and self.routines is not None:
            # A learned routine is steps too: replaying a checkout
            # routine must hit the same payment gate as spelling
            # the steps out.
            _routine = self.routines.get(goal)
            if _routine is not None:
                _gate_steps = list(_routine.steps)
        _steps_text = " ".join(
            f"{st.action} {st.target} {st.text}" for st in _gate_steps)
        if _PAYMENT_STEP.search(goal) or \
                _PAYMENT_STEP.search(_steps_text):
            pay = self.gate.check(
                "shopping_payments",
                f"operator-step:{goal} {_steps_text}".strip())
            if not pay.allowed:
                if pay.needs_approval:
                    self._emit(
                        "waiting_approval",
                        detail="Consequential step needs exact "
                               "approval")
                    self._cursor_status("approval", "Needs you")
                else:
                    self._emit("task_error", error=pay.reason,
                               state="denied")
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
            result = self._run_locked(goal, toggle, steps, replan,
                                      lane)
            self._finish_progress(result)
            return result

    def _finish_progress(self, result: TaskResult) -> None:
        if result.ok:
            evidence = result.steps[-1].evidence \
                if result.steps else ""
            self._emit("task_done", detail="Done",
                       evidence=evidence, verified=True)
            self._cursor_status("success", "Done")
        elif result.status == "needs_approval":
            self._emit("waiting_approval",
                       detail=result.detail or
                       "Waiting for your approval")
            self._cursor_status("approval", "Needs you")
        elif result.status == "needs_choice":
            self._emit("blocked",
                       detail=result.detail or
                       "Which one did you mean?")
            self._cursor_status("blocked", "Needs you")
        elif result.status == "denied":
            self._emit("task_error",
                       error=result.detail or "not allowed",
                       state="denied")
        elif result.status == "killed":
            self._emit("task_error",
                       error=result.detail or "stopped",
                       state="killed")
            self._cursor_status("error", "Stopped")
        else:
            self._emit("task_error",
                       error=result.detail or "task failed")
            self._cursor_status("error", "Problem")

    def _run_locked(self, goal, toggle, steps, replan,
                    lane="foreground") -> TaskResult:
        self._on_orb("acting")
        self._emit("task_started")
        # Background work is visible work: register it so orb/status
        # can show background-busy instead of pretending idle.
        _bg_key = ""
        if lane == "background":
            _bg_key = f"{goal}:{threading.get_ident()}"
            register = getattr(self.lane_router, "register_background",
                               None)
            if register is not None:
                register(_bg_key, goal)
            if self.background_session is not None:
                self.background_session.begin(_bg_key, goal)
        try:
            routine = self.routines.get(goal) if self.routines else None
            completed = []
            if steps is None and routine is not None:
                result = self._execute(goal, routine.steps, replan,
                                       toggle=toggle, lane=lane)
                result.via_routine = True
                self._ctx.via_routine = True
                if self.routines:
                    self.routines.mark(goal, success=result.ok)
                if result.ok:
                    return result
                # Layout changed: routine invalidated by mark() after
                # repeated failure; fall through to fresh planning now.
                if replan is None:
                    return result
                steps = None
                completed = [(r.step.action, r.step.target)
                             for r in result.steps if r.ok]
            if steps is None:
                if replan is None:
                    return TaskResult(
                        goal, False, status="failed",
                        detail="no routine, steps or planner for goal")
                steps = replan(goal, self.surface.observe())
            if completed:
                steps = [st for st in steps
                         if (st.action, st.target) not in completed]
            result = self._execute(goal, steps, replan,
                                   toggle=toggle, lane=lane)
            if result.ok and self.routines is not None:
                recorded = [RoutineStep(
                    action=s.step.action, target=s.step.target,
                    text=s.step.text, expect=s.step.expect,
                    layout_hash=s.step.layout_hash,
                    exact=getattr(s.step, "exact", False),
                    preserve_draft=getattr(
                        s.step, "preserve_draft", False),
                    selector=getattr(s.step, "selector", ""))
                    for s in result.steps]
                self.routines.record(goal, toggle, recorded)
            return result
        finally:
            if _bg_key:
                unregister = getattr(
                    self.lane_router, "unregister_background", None)
                if unregister is not None:
                    unregister(_bg_key)
                if self.background_session is not None:
                    self.background_session.end(_bg_key)
            self._on_orb("idle")

    # -- execution ---------------------------------------------------------
    def _execute(self, goal: str, steps: List[RoutineStep],
                 replan, *, toggle: str = "browser",
                 lane: str = "foreground") -> TaskResult:
        self._obs_cache = None  # never reuse across tasks
        results: List[StepResult] = []
        final_text = ""
        completed = []
        depth = getattr(self._ctx, "depth", 0)
        if depth == 0:
            self._emit("plan_ready", [
                {"action": st.action, "target": st.target,
                 "typed_chars": len(st.text or "")
                 if st.action == "type" else None}
                for st in steps], total_known=True)
        self._ctx.depth = depth + 1
        try:
            return self._execute_inner(
                goal, steps, replan, toggle=toggle, lane=lane,
                results=results, completed=completed, depth=depth)
        finally:
            self._ctx.depth = depth

    def _execute_inner(self, goal, steps, replan, *, toggle, lane,
                       results, completed, depth) -> TaskResult:
        final_text = ""
        for index, step in enumerate(steps):
            if self._control_check() == "cancel":
                return TaskResult(
                    goal, False, results, status="killed",
                    detail="cancelled by user")
            # Toggle revocation mid-task stops the next step. Lane
            # and toggle travel as parameters, never instance state:
            # a second run() queueing on the surface lock must not
            # rewrite the lane/toggle of the task already running.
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
            if depth == 0:
                self._ctx.step_index = index
                self._emit("step_started", index, action=step.action,
                           target=step.target,
                           typed_chars=len(step.text or "")
                           if step.action == "type" else None)
            result, final_text = self._step(
                step, replan, goal, completed=completed,
                toggle=toggle, lane=lane)
            results.append(result)
            if depth == 0:
                if result.ok:
                    self._emit("step_done", index,
                               evidence=result.evidence,
                               delivery=result.delivery,
                               effect=result.effect)
                else:
                    self._emit("step_failed", index,
                               evidence=result.evidence)
            if result.ok:
                completed.append((step.action, step.target))
            if not result.ok:
                return TaskResult(
                    goal, False, results,
                    status=(result.status or "failed"),
                    detail=result.evidence, final_text=final_text)
        return TaskResult(goal, True, results, final_text=final_text)

    def _observe(self, *, fresh: bool = False):
        if self._obs_cache is not None and not fresh:
            obs, self._obs_cache = self._obs_cache, None
            return obs
        self.observe_count += 1
        return self.surface.observe()

    def _step(self, step: RoutineStep, replan, goal: str, completed=None,
              *, toggle: str = "browser", lane: str = "foreground"):
        """Observation-bound step with verification and repair."""
        _t0 = time.monotonic()
        result, final = self._step_inner(
            step, replan, goal, completed, toggle=toggle, lane=lane)
        result.timing_ms = (time.monotonic() - _t0) * 1000.0
        if not result.delivery:
            result.delivery = (
                "cdp_dom" if lane == "background"
                and self._surface_is_browser() else
                "background" if lane == "background" else "foreground")
        if not result.effect:
            result.effect = "confirmed" if result.ok else "none"
        if lane == "background" and not result.ok \
                and result.effect == "unconfirmed" \
                and not result.escalation:
            result.escalation = "foreground"
        return result, final

    def _surface_is_browser(self) -> bool:
        """Production surface is a composite (Chrome + desktop);
        background eligibility depends on which hand is active."""
        name = getattr(self.surface, "name", "")
        if name == "browser":
            return True
        if name == "composite":
            browser = getattr(self.surface, "browser", None)
            active = getattr(self.surface, "_active", None)
            return browser is not None and active is browser
        return False

    def _step_inner(self, step: RoutineStep, replan, goal: str,
                    completed=None, *, toggle: str = "browser",
                    lane: str = "foreground"):
        if lane == "background":
            kind = ("cdp_input" if self._surface_is_browser()
                    and step.action in ("open", "click", "type", "key")
                    else "read_tree" if step.action in (
                        "read", "screenshot", "scroll", "wait")
                    else "send_input")
            decision = self.lane_router.route(kind)
            if decision.lane != "background":
                return StepResult(
                    step, False,
                    f"background_unavailable: {decision.reason}",
                    1, delivery="none", effect="none",
                    escalation="foreground"), ""
        _step_text = f"{step.action} {step.target} {step.text}"
        if _PAYMENT_STEP.search(_step_text) or \
                _CONSEQUENTIAL_STEP.search(_step_text):
            _gate_toggle = ("shopping_payments"
                            if _PAYMENT_STEP.search(_step_text)
                            else toggle)
            pay = self.gate.check(
                _gate_toggle,
                f"operator-step:{step.action} {step.target}")
            if not pay.allowed:
                self._emit("waiting_approval",
                           detail="Needs exact approval")
                self._cursor_status("approval", "Needs you")
                return StepResult(
                    step, False,
                    "needs exact approval: " + pay.reason, 1), ""
        # Zero focus/cursor theft is enforced, not just described:
        # a wired FocusGuard snapshots around a background step and
        # a violation fails the step even if the action verified.
        _focus_before = None
        if lane == "background" and self.focus_guard is not None \
                and getattr(self.focus_guard, "snapshot_fn", None):
            _focus_before = self.focus_guard.snapshot()
        last_evidence = ""
        submit_key = ""
        for attempt in range(1, self.max_attempts + 1):
            if attempt > 1:
                self._emit("step_started",
                           getattr(self._ctx, "step_index", 0),
                           action=step.action, target=step.target,
                           attempt=attempt)
            if self.kill.tripped or \
                    self._control_check() == "cancel":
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
                        f"double-submit guard: identical submission "
                        f"already {state} within the last "
                        f"{self.submit_guard.ttl_s / 60:g} minutes "
                        f"(idempotency key {submit_key}); an "
                        "identical repeat (same message/form) is "
                        "refused inside that window so it cannot "
                        "duplicate -- verify the result, change the "
                        "text, or wait for the window to expire",
                        attempt), ""
            try:
                output = self._act(step, before, fuzzy=attempt > 1)
            except LookupError as exc:
                if str(exc).startswith("ambiguous"):
                    # Deterministic ambiguity: retrying the same
                    # layout cannot resolve it and only adds pace
                    # latency. Ask with scored candidates instead
                    # (localdive confidence-floor shape); never
                    # auto-click a guess.
                    cands = tuple(before.candidates(step.target)) \
                        if hasattr(before, "candidates") else ()
                    return StepResult(
                        step, False, str(exc), attempt,
                        effect="none", escalation="ask",
                        status="needs_choice",
                        candidates=cands), ""
                last_evidence = f"{type(exc).__name__}: {exc}"
                if attempt < self.max_attempts:
                    self._emit(
                        "step_failed",
                        getattr(self._ctx, "step_index", 0),
                        evidence=last_evidence, will_retry=True)
                self._sleep(self.pace)
                continue
            except Exception as exc:              # surface hiccup = repair
                last_evidence = f"{type(exc).__name__}: {exc}"
                if attempt < self.max_attempts:
                    self._emit(
                        "step_failed",
                        getattr(self._ctx, "step_index", 0),
                        evidence=last_evidence, will_retry=True)
                self._sleep(self.pace)
                continue
            self._emit("step_verifying",
                       getattr(self._ctx, "step_index", 0))
            after, ok, evidence = self._observe_and_verify(
                step, before, output)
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
            if ok and _focus_before is not None:
                verdict = self.focus_guard.check(
                    _focus_before, self.focus_guard.snapshot(),
                    app=getattr(self.surface, "name", ""))
                if not verdict.get("ok"):
                    self._obs_cache = None
                    return StepResult(
                        step, False,
                        "background focus guard violation: "
                        + str(verdict.get("detail", "focus theft")),
                        attempt), ""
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
                    attempt, effect="unconfirmed",
                    escalation=("foreground" if lane == "background"
                                else "ask")), ""
            # Repair: ask planner for a corrected tail once, if wired.
            if replan is not None and attempt == self.max_attempts - 1:
                self._emit("step_failed",
                           getattr(self._ctx, "step_index", 0),
                           evidence=last_evidence, repairing=True)
                try:
                    fixed = replan(goal, after)
                    if fixed and completed:
                        fixed = [st for st in fixed
                                 if (st.action, st.target)
                                 not in completed]
                    if fixed:
                        sub = self._execute(goal, fixed, None,
                                            toggle=toggle, lane=lane)
                        if sub.ok:
                            return (StepResult(step, True,
                                               "repaired by re-plan",
                                               attempt, repaired=True),
                                    sub.final_text)
                except Exception as exc:
                    last_evidence = f"replan failed: {exc}"
        return StepResult(step, False, last_evidence,
                          self.max_attempts), ""

    def _resolve(self, step: RoutineStep, obs: Observation,
                 roles, *, fuzzy: bool):
        """Selector-first replay with one self-heal (Stagehand MIT
        mechanism shape, original code): a cached resolved selector
        under the layout-hash fence skips label search; a selector
        miss re-resolves by label once and updates the selector; a
        second miss fails through the normal repair path. Identity
        (exact) steps still verify the label matches exactly, so a
        recycled selector can never click a different person."""
        selector = getattr(step, "selector", "") or ""
        if selector:
            hits = [e for e in obs.elements if e.enabled
                    and e.attrs.get("selector") == selector]
            if len(hits) == 1 and (
                    not getattr(step, "exact", False)
                    or " ".join(hits[0].label.lower().split())
                    == " ".join(step.target.lower().split())):
                obs.assert_fresh(hits[0])
                return hits[0]
            if getattr(step, "selector_healed", False):
                raise LookupError(
                    f"selector {selector!r} stale after self-heal; "
                    "refusing blind replay")
            step.selector_healed = True  # heal once, below by label
        element = None
        for role in roles:
            element = obs.find(
                step.target, role=role,
                fuzzy=fuzzy and not getattr(step, "exact", False),
                exact_only=getattr(step, "exact", False))
            if element is not None:
                break
        if element is not None:
            obs.assert_fresh(element)
            found = element.attrs.get("selector", "")
            if found and "password" not in step.target.lower() \
                    and element.attrs.get("type") != "password":
                step.selector = found  # learn for instant replay
        return element

    def _act(self, step: RoutineStep, obs: Observation,
             *, fuzzy: bool) -> Any:
        action = step.action
        if action not in ACTIONS:
            raise ValueError(f"unknown action: {action!r}")
        if action == "open":
            # SSRF guard at the operator layer, whatever surface
            # is attached (desktop fallback included): loopback /
            # link-local metadata targets never open.
            refusal = ssrf_refusal(step.target)
            if refusal:
                raise RuntimeError(refusal)
            self._cursor_to(step, None, obs, "moving")
            self.surface.open(step.target)
        elif action == "click":
            element = self._resolve(
                step, obs, ("button", "link", ""), fuzzy=fuzzy)
            if element is None:
                raise LookupError(f"no element matching {step.target!r} "
                                  f"on {obs.title!r}")
            self._cursor_to(step, element, obs, "click")
            self.surface.click(element)
        elif action == "type":
            element = None
            if step.target:
                element = self._resolve(
                    step, obs, ("textbox", "input", "textarea", ""),
                    fuzzy=fuzzy)
            if step.target and element is None:
                raise LookupError(f"no field matching {step.target!r}")
            self._cursor_to(step, element, obs, "type")
            if getattr(step, "only_if_value", "") and \
                    element is not None:
                _existing = (getattr(element, "value", "") or "")
                if _existing.strip() != \
                        step.only_if_value.strip():
                    raise RuntimeError(
                        "composer no longer holds the speculative "
                        "draft (edited or already cleared); "
                        "refusing to clear it")
            if getattr(step, "preserve_draft", False) and \
                    element is not None:
                _existing = (getattr(element, "value", "") or "")
                if _existing.strip() and \
                        _existing.strip() != step.text.strip():
                    raise RuntimeError(
                        "composer already holds an unsent draft; "
                        "refusing to overwrite it -- send or clear "
                        "it first, then ask again")
            from friday.human.surfaces import submit_keys_in
            if submit_keys_in(step.text) and not getattr(
                    step, "allow_submit_keys", False):
                raise RuntimeError(
                    "refusing to type newline/tab/control into "
                    f"{step.target or 'focused field'}: it acts as "
                    "Enter/Tab and can submit mid-type; segment "
                    "the step or set allow_submit_keys behind a "
                    "confirm gate")
            if submit_keys_in(step.text):
                # Confirmed submit keys: surfaces that understand
                # the flag handle field-fill vs keyboard correctly;
                # legacy surfaces get explicit segmentation (text
                # runs typed, Enter/Tab pressed as named keys).
                import inspect as _inspect
                try:
                    params = _inspect.signature(
                        self.surface.type_text).parameters
                except (TypeError, ValueError):
                    params = {}
                if "allow_submit_keys" in params:
                    self.surface.type_text(
                        element, step.text, allow_submit_keys=True)
                else:
                    import re as _re2
                    for chunk in _re2.split(r"(\r\n|\n|\r|\t)",
                                            step.text):
                        if chunk in ("\n", "\r", "\r\n"):
                            self.surface.press_key("Enter")
                        elif chunk == "\t":
                            self.surface.press_key("Tab")
                        elif chunk:
                            self.surface.type_text(element, chunk)
            else:
                self.surface.type_text(element, step.text)
        elif action == "key":
            self._cursor_to(step, None, obs, "key")
            self.surface.press_key(step.target or step.text)
        elif action == "scroll":
            self._cursor_scroll(step, obs)
            self.surface.scroll(step.target or "down")
        elif action == "wait":
            self._cursor_status("wait", "Waiting")
            self._sleep(self.pace * 2)
        elif action == "read":
            return obs.text
        elif action == "screenshot":
            return self.surface.screenshot()
        return None

    def _observe_and_verify(self, step, before, output):
        """Evidence without the blind pacing tax: observe at once;
        a fast surface verifies immediately (talking-speed), a
        slow one is polled until the pace budget expires, which
        is exactly the old sleep-then-observe worst case. Verify
        semantics are unchanged -- same evidence demanded."""
        if _SUBMIT_STEP.search(
                f"{step.action} {step.target} {step.text}"):
            # Consequential steps keep full human pacing before
            # verification; speed never rushes a send/submit.
            self._sleep(self.pace)
            self.observe_count += 1
            after = self.surface.observe()
            ok, evidence = self._verify(step, before, after, output)
            return after, ok, evidence
        deadline = time.monotonic() + max(0.0, self.pace)
        while True:
            self.observe_count += 1
            after = self.surface.observe()    # evidence, not hope
            ok, evidence = self._verify(step, before, after, output)
            if ok or self.pace <= 0:
                return after, ok, evidence
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return after, ok, evidence
            self._sleep(min(0.02, remaining))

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
        if step.action == "wait":
            return True, "evidence: waited"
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
                       or d.title_changed or d.url_changed
                       or d.value_changed)
        return changed, ("evidence: layout changed" if changed
                         else "no observable change after action")
