"""Panel API (slice 2): profile, nine toggles, approvals, commands.

Everything the orb/panel UI needs, nothing more. Auth is the existing
fail-closed dependency; local dev opt-in only via
FRIDAY_ALLOW_UNAUTHENTICATED_LOCAL=1. Credential endpoints return
handles and audit events only -- values never leave the broker.
"""

from __future__ import annotations

import os
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from friday.profile import (
    PRESETS,
    TOGGLES,
    CredentialBroker,
    FastPathRouter,
    InMemoryBackend,
    Profile,
    ProfileGate,
    ProfileStore,
)
from friday.brain import (
    GoalPlanner, Job, PrivacyRouter, ProfileMemory, QuotaLedger,
    Scheduler, slots_from_profile,
)
from friday.human import (
    HumanOperator, KillSwitch, RoutineStep, RoutineStore,
)
from friday.voice import OrbState, VoicePipeline

UI_FILE = Path(__file__).resolve().parents[2] / "ui" / "panel.html"


@dataclass
class Approval:
    id: str
    toggle: str
    action: str
    detail: str = ""
    amount: Optional[float] = None
    status: str = "pending"          # pending|approved|always|denied

    def to_dict(self) -> dict:
        return {"id": self.id, "toggle": self.toggle,
                "action": self.action, "detail": self.detail,
                "amount": self.amount, "status": self.status}


@dataclass
class PanelTask:
    id: str
    goal: str
    status: str = "queued"           # queued|running|done|error
    result: str = ""

    def to_dict(self) -> dict:
        return {"id": self.id, "goal": self.goal,
                "status": self.status, "result": self.result}


class PanelState:
    """One profile, one gate, one broker, one inbox. Injected in tests
    with a temp profile root; in production loads/creates the profile."""

    def __init__(self, profile: Optional[Profile] = None,
                 store: Optional[ProfileStore] = None,
                 broker: Optional[CredentialBroker] = None,
                 surface: Any = None,
                 model_router: Any = None,
                 router_transport: Any = None) -> None:
        root = os.getenv("JARVIS_PROFILES_ROOT") or None
        if store is None and root is None and \
                os.getenv("FRIDAY_DRY_RUN") == "1":
            # Tests/dev dry-run: never touch the real profile folder.
            import tempfile
            store = ProfileStore(Path(tempfile.mkdtemp(
                prefix="jarvis-panel-")))
        self.store = store or ProfileStore(Path(root) if root else None)
        if profile is not None:
            self.profile = profile
        else:
            existing = self.store.list_profiles()
            self.profile = (self.store.load(existing[0]) if existing
                            else Profile(user_name="default"))
            if not existing:
                self.store.create(self.profile)
        self.gate = ProfileGate(self.profile)
        self.broker = broker or CredentialBroker(self.profile)
        self.fastpath = FastPathRouter()
        self.approvals: Dict[str, Approval] = {}
        self.tasks: Dict[str, PanelTask] = {}
        self.orb_state = OrbState.IDLE
        self.voice = VoicePipeline(self.profile)
        self.onboarded = bool(self.profile.user_name
                              and self.profile.user_name != "default")
        # Slice 3: human operator. Surface is injected by the runtime
        # on the user's PC (real Chrome/desktop); without one, operator
        # tasks queue honestly instead of pretending to act.
        self.kill = KillSwitch()
        profile_dir = self.store.profile_dir(
            self.profile.user_name or "default")
        self.routines = RoutineStore(profile_dir)
        self.surface = surface
        self.operator = (
            HumanOperator(surface, self.gate, routines=self.routines,
                          kill=self.kill, pace_seconds=0.15,
                          on_orb=lambda s: setattr(
                              self, "orb_state", OrbState(s)))
            if surface is not None else None)
        # Slice 4 brain: memory, quota, planner, scheduler. All state
        # in the profile folder; model router injected by runtime
        # when provider keys exist, planner honestly reports
        # needs_model until then.
        self.memory = ProfileMemory(profile_dir)
        self.quota = QuotaLedger(profile_dir)
        self.privacy_router = (
            PrivacyRouter(model_router, self.profile, self.quota)
            if model_router is not None else None)
        self.planner = GoalPlanner(
            fastpath=self.fastpath, routines=self.routines,
            privacy_router=self.privacy_router)
        # Slice 6 model router: provider registry, paste-key vault
        # (broker/keychain, values never returned), quota, routing
        # explain, lifecycle, buddy budgets. Transport injected in
        # tests (fake, no network/keys); production plain HTTPS.
        from friday.router import RouterService
        self.router_service = RouterService(
            self.profile, self.broker, profile_dir,
            transport=router_transport)
        self.scheduler = Scheduler(
            profile_dir, self.gate, runner=self._run_job,
            notify=lambda title, body: setattr(
                self, "orb_state", OrbState.WAITING))
        # Slice 7: laptop-off queue (local half), self-repair audit,
        # voice-model onboarding manifest. Cloud sync transport is
        # attached by the runtime only when the user enabled the
        # queue and configured a Worker URL + broker secret.
        from friday.cloudqueue import LocalQueue
        from friday.repair import AuditTrail
        self.profile_dir = profile_dir
        self.cloud_queue = LocalQueue(profile_dir)
        self.cloud_client = None
        self.repair_audit = AuditTrail(
            profile_dir / "repair" / "repair-audit.jsonl")
        from friday.human.background import BackgroundSession
        self.background = BackgroundSession()
        # Slice 8: big-AI escalation + memory bridge, full memory
        # import + people knowledge, memory brain, background
        # lanes, hardening. GUI operator attaches on the PC; without
        # it escalation reports background_unavailable honestly.
        from friday.escalation import Escalator, GuiDelegationAdapter
        from friday.escalation import MemoryBridge
        from friday.hardening import HardeningController
        from friday.human.lanes import LaneRouter
        from friday.memory_brain import MemoryBrain
        from friday.memory_import import MemoryImportStore
        from friday.memory_import import PeopleKnowledge
        settings = self.profile.settings or {}
        self.memory_bridge = MemoryBridge(profile_dir)
        self.escalator = Escalator(
            GuiDelegationAdapter(operator=None),
            bridge=self.memory_bridge,
            allow_personal=bool(settings.get(
                "escalation.allow_personal_context")),
            memory=self.memory)
        self.memory_import = MemoryImportStore(profile_dir)
        self.people_knowledge = PeopleKnowledge(
            profile_dir, self_name=self.profile.user_name or "")
        self.memory_brain = MemoryBrain(profile_dir, consent={
            "instagram": bool(settings.get("memory.domain_instagram")),
            "whatsapp": bool(settings.get("memory.domain_whatsapp")),
            "gmail": bool(settings.get("memory.domain_gmail")),
        })
        self.lanes = LaneRouter()
        self.hardening = HardeningController(profile_dir,
                                             kill=self.kill)

    def _run_job(self, job: Job) -> dict:
        """Scheduled work through the same fast path / operator."""
        fast = self.fastpath.route(job.goal)
        steps = _FAST_STEPS.get(fast.routine) if fast.handled else None
        if self.operator is not None and steps:
            result = self.operator.run(job.goal, job.toggle, steps)
            self.memory.add_event(
                f"Scheduled: {job.goal} -> {result.status}",
                kind="scheduled")
            return {"status": result.status, "detail": result.detail}
        plan = self.planner.plan_sync(job.goal)
        if self.operator is not None and plan.steps:
            result = self.operator.run(job.goal, plan.toggle,
                                       plan.steps)
            self.memory.add_event(
                f"Scheduled: {job.goal} -> {result.status}",
                kind="scheduled")
            return {"status": result.status, "detail": result.detail}
        return {"status": "queued",
                "detail": plan.rationale or
                "no surface attached on this machine yet"}

    def save(self) -> None:
        self.store.save(self.profile)

    def profile_view(self) -> dict:
        p = self.profile
        return {
            "user_name": p.user_name,
            "assistant_name": p.assistant_name,
            "wake_phrase": p.wake_phrase,
            "language": p.language,
            "autonomy_preset": p.autonomy_preset,
            "onboarded": self.onboarded,
            "toggles": [
                {"key": k, "label": label,
                 "enabled": p.is_enabled(k), "level": int(p.level(k))}
                for k, label in TOGGLES.items()
            ],
            "presets": sorted(PRESETS),
            "standing_rules": [r.to_dict() for r in p.standing_rules],
            "orb_state": self.orb_state.value,
        }


class ProfileUpdate(BaseModel):
    user_name: Optional[str] = None
    assistant_name: Optional[str] = None
    wake_phrase: Optional[str] = None
    language: Optional[str] = None


class ToggleUpdate(BaseModel):
    enabled: bool


class PresetUpdate(BaseModel):
    preset: str


class ApprovalCreate(BaseModel):
    toggle: str
    action: str
    detail: str = ""
    amount: Optional[float] = None


class ApprovalDecide(BaseModel):
    decision: str                    # once | always | deny
    cap: Optional[float] = None


class CommandSubmit(BaseModel):
    text: str


class OrbUpdate(BaseModel):
    state: str


class OperatorStep(BaseModel):
    action: str
    target: str = ""
    text: str = ""
    expect: str = ""


class OperatorRun(BaseModel):
    goal: str
    toggle: str = "browser"
    steps: Optional[List[OperatorStep]] = None


class JobCreate(BaseModel):
    goal: str
    toggle: str = "browser"
    kind: str = "once"
    run_at: Optional[float] = None
    interval_seconds: Optional[int] = None
    daily_time: str = ""
    watch_path: str = ""
    missed_policy: str = "run_once"


class MemoryCreate(BaseModel):
    kind: str = "fact"               # fact | event | preference
    text: str
    source: str = "user"


class MemoryUpdate(BaseModel):
    text: str


class ProviderKeySubmit(BaseModel):
    # Write-only: stored via broker, never echoed in any response.
    api_key: str


class QueueCreate(BaseModel):
    goal: str
    kind: str = "gui"                # prepare | research | gui
    payload: Optional[Dict[str, Any]] = None
    idempotency_key: Optional[str] = None
    ttl_seconds: float = 7 * 86400


class EscalationAssess(BaseModel):
    goal: str
    kind: str = "general"
    difficulty: int = 50
    quality_needed: int = 70
    context_tokens: int = 4000
    sources_needed: int = 0
    stakes: str = "normal"
    deadline_s: float = 600.0


class MemoryImportPreview(BaseModel):
    filename: str = "export.json"
    content_text: str = ""
    account_label: str = "default"


class CandidateReview(BaseModel):
    decision: str                    # approve | reject


class BrainRecall(BaseModel):
    query: str
    token_budget: int = 1200
    person_id: str = ""
    thread: str = ""


class RouterExplain(BaseModel):
    role: str = "executor"
    sensitivity: str = "personal"
    command: str = ""
    routine: str = ""
    est_context_tokens: int = 4096
    needs_tools: bool = False
    modalities: Optional[List[str]] = None


# Fast-path routines as human GUI steps: open the site in the real
# browser like a person. No Gmail/Maps API anywhere in this path.
_FAST_STEPS = {
    "open_gmail": [RoutineStep("open", "https://mail.google.com",
                               expect="Inbox")],
    "open_maps": [RoutineStep("open", "https://maps.google.com",
                              expect="Maps")],
    "open_youtube": [RoutineStep("open", "https://www.youtube.com",
                                 expect="YouTube")],
}


def build_router(ctx, auth) -> APIRouter:
    router = APIRouter(prefix="/api/panel", tags=["panel"])
    panel: PanelState = ctx.panel

    @router.get("/profile", dependencies=[Depends(auth)])
    async def get_profile() -> dict:
        return panel.profile_view()

    @router.put("/profile", dependencies=[Depends(auth)])
    async def update_profile(update: ProfileUpdate) -> dict:
        for key, value in update.model_dump(exclude_none=True).items():
            setattr(panel.profile, key, value)
        problems = panel.profile.validate()
        if problems:
            raise HTTPException(422, "; ".join(problems))
        panel.onboarded = True
        panel.save()
        return panel.profile_view()

    @router.post("/toggles/{toggle}", dependencies=[Depends(auth)])
    async def set_toggle(toggle: str, update: ToggleUpdate) -> dict:
        if toggle not in TOGGLES:
            raise HTTPException(404, f"unknown toggle: {toggle}")
        panel.profile.set_enabled(toggle, update.enabled)
        panel.save()
        return panel.profile_view()

    @router.post("/preset", dependencies=[Depends(auth)])
    async def set_preset(update: PresetUpdate) -> dict:
        try:
            panel.profile.apply_preset(update.preset)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        panel.save()
        return panel.profile_view()

    @router.get("/standing-rules", dependencies=[Depends(auth)])
    async def standing_rules() -> dict:
        return {"rules": [r.to_dict()
                          for r in panel.profile.standing_rules]}

    @router.delete("/standing-rules/{rule_id}",
                   dependencies=[Depends(auth)])
    async def delete_rule(rule_id: str) -> dict:
        before = len(panel.profile.standing_rules)
        panel.profile.standing_rules = [
            r for r in panel.profile.standing_rules if r.id != rule_id]
        if len(panel.profile.standing_rules) == before:
            raise HTTPException(404, "no such standing rule")
        panel.save()
        return {"deleted": rule_id}

    # -- approvals inbox -------------------------------------------------
    @router.get("/approvals", dependencies=[Depends(auth)])
    async def list_approvals() -> dict:
        return {"approvals": [a.to_dict() for a in panel.approvals.values()
                              if a.status == "pending"]}

    @router.post("/approvals", dependencies=[Depends(auth)])
    async def create_approval(req: ApprovalCreate) -> dict:
        """Gate-check first: if already allowed, no inbox entry needed."""
        if req.toggle not in TOGGLES:
            raise HTTPException(404, f"unknown toggle: {req.toggle}")
        decision = panel.gate.check(req.toggle, req.action,
                                    amount=req.amount)
        if decision.allowed:
            return {"decision": decision.to_dict(), "approval": None}
        if not decision.needs_approval:
            return {"decision": decision.to_dict(), "approval": None}
        approval = Approval(uuid.uuid4().hex[:12], req.toggle, req.action,
                            req.detail, req.amount)
        panel.approvals[approval.id] = approval
        panel.orb_state = OrbState.WAITING
        return {"decision": decision.to_dict(),
                "approval": approval.to_dict()}

    @router.post("/approvals/{approval_id}/decide",
                 dependencies=[Depends(auth)])
    async def decide_approval(approval_id: str,
                              req: ApprovalDecide) -> dict:
        approval = panel.approvals.get(approval_id)
        if approval is None or approval.status != "pending":
            raise HTTPException(404, "no such pending approval")
        if req.decision == "deny":
            approval.status = "denied"
        elif req.decision == "once":
            approval.status = "approved"
        elif req.decision == "always":
            approval.status = "always"
            panel.gate.approve_once(approval.toggle, approval.action,
                                    always=True,
                                    cap=req.cap if req.cap is not None
                                    else approval.amount)
            panel.save()
        else:
            raise HTTPException(422, "decision must be once|always|deny")
        if not any(a.status == "pending" for a in panel.approvals.values()):
            panel.orb_state = OrbState.IDLE
        return {"approval": approval.to_dict(),
                "standing_rules": [r.to_dict()
                                   for r in panel.profile.standing_rules]}

    # -- credentials: handles only, never values -------------------------
    @router.get("/credentials", dependencies=[Depends(auth)])
    async def credential_status() -> dict:
        return {
            "handles": [h.to_dict() for h in panel.broker.handles()],
            "audit": [e.to_dict() for e in panel.broker.audit[-50:]],
        }

    # -- commands & operator tasks ---------------------------------------
    @router.post("/command", dependencies=[Depends(auth)])
    async def submit_command(req: CommandSubmit) -> dict:
        panel.memory.add_event(f"Command: {req.text}", kind="command",
                               source="user")
        fast = panel.fastpath.route(req.text)
        if fast.handled:
            panel.orb_state = OrbState.ACTING
            steps = _FAST_STEPS.get(fast.routine)
            if panel.operator is not None and steps:
                toggle = "email" if fast.routine == "open_gmail" \
                    else "browser"
                result = panel.operator.run(req.text, toggle, steps)
                return {"path": "fast", "routine": fast.routine,
                        "args": fast.args, "task": None,
                        "operator": result.to_dict()}
            return {"path": "fast", "routine": fast.routine,
                    "args": fast.args, "task": None}
        task = _submit_task(panel, ctx, req.text)
        return {"path": "operator", "routine": "", "args": {},
                "task": task.to_dict()}

    @router.post("/tasks", dependencies=[Depends(auth)])
    async def submit_task(req: CommandSubmit) -> dict:
        return {"task": _submit_task(panel, ctx, req.text).to_dict()}

    @router.get("/tasks/{task_id}", dependencies=[Depends(auth)])
    async def task_status(task_id: str) -> dict:
        task = panel.tasks.get(task_id)
        if task is None:
            raise HTTPException(404, "no such task")
        return {"task": task.to_dict()}

    # -- human operator (slice 3) ---------------------------------------
    @router.post("/operator/run", dependencies=[Depends(auth)])
    async def operator_run(req: OperatorRun) -> dict:
        if req.toggle not in TOGGLES:
            raise HTTPException(404, f"unknown toggle: {req.toggle}")
        if panel.operator is None:
            task = _submit_task(panel, ctx, req.goal)
            return {"status": "queued", "task": task.to_dict(),
                    "detail": "no surface attached on this machine yet"}
        steps = ([RoutineStep(s.action, s.target, s.text, s.expect)
                  for s in req.steps] if req.steps else None)
        result = panel.operator.run(req.goal, req.toggle, steps)
        return {"status": result.status, "operator": result.to_dict()}

    @router.get("/routines", dependencies=[Depends(auth)])
    async def list_routines() -> dict:
        return {"routines": [r.to_dict() for r in panel.routines.list()]}

    @router.post("/kill", dependencies=[Depends(auth)])
    async def kill_switch() -> dict:
        panel.kill.trip()
        panel.orb_state = OrbState.ERROR
        return {"killed": True}

    @router.post("/kill/reset", dependencies=[Depends(auth)])
    async def kill_reset() -> dict:
        panel.kill.reset()
        panel.orb_state = OrbState.IDLE
        return {"killed": False}

    @router.get("/orb", dependencies=[Depends(auth)])
    async def get_orb() -> dict:
        return {"state": panel.orb_state.value,
                "voice": panel.voice.status()}

    @router.post("/orb", dependencies=[Depends(auth)])
    async def set_orb(update: OrbUpdate) -> dict:
        try:
            panel.orb_state = OrbState(update.state)
        except ValueError:
            raise HTTPException(422, f"unknown orb state: {update.state}")
        return {"state": panel.orb_state.value}

    # -- brain: planner, scheduler, memory (slice 4) ---------------------
    @router.post("/brain/plan", dependencies=[Depends(auth)])
    async def brain_plan(req: CommandSubmit) -> dict:
        context = "; ".join(
            item["text"] for item in panel.memory.search(req.text,
                                                        limit=5))
        plan = panel.planner.plan_sync(req.text,
                                       memory_context=context)
        return {"plan": plan.to_dict()}

    @router.get("/brain/quota", dependencies=[Depends(auth)])
    async def brain_quota() -> dict:
        return {"quota": panel.quota.view(
            slots_from_profile(panel.profile))}

    # -- windows-native layer (slice 5) ----------------------------------
    @router.get("/windows/health", dependencies=[Depends(auth)])
    async def windows_health() -> dict:
        from friday.windows import CapabilityRegistry
        return {"windows": CapabilityRegistry().report()}

    @router.post("/windows/route", dependencies=[Depends(auth)])
    async def windows_route(req: CommandSubmit) -> dict:
        from friday.profile.autonomy import ProfileGate
        from friday.windows import WindowsPlanner
        planner = WindowsPlanner(gate=ProfileGate(panel.profile))
        decision = planner.route(req.text)
        return {"route": decision.to_dict() if decision else None}

    # -- model router (slice 6) --------------------------------------
    @router.get("/router/providers", dependencies=[Depends(auth)])
    async def router_providers() -> dict:
        return {"providers": panel.router_service.providers_view()}

    @router.post("/router/providers/{provider_id}/key",
                 dependencies=[Depends(auth)])
    async def router_store_key(provider_id: str,
                               req: ProviderKeySubmit) -> dict:
        try:
            status = panel.router_service.store_key(
                provider_id, req.api_key)
        except KeyError:
            raise HTTPException(404, f"unknown provider: {provider_id}")
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return {"key": status}   # status only, never the value

    @router.post("/router/providers/{provider_id}/test",
                 dependencies=[Depends(auth)])
    async def router_test_key(provider_id: str) -> dict:
        try:
            return {"key": panel.router_service.test_key(provider_id)}
        except KeyError:
            raise HTTPException(404, f"unknown provider: {provider_id}")

    @router.delete("/router/providers/{provider_id}/key",
                   dependencies=[Depends(auth)])
    async def router_delete_key(provider_id: str) -> dict:
        try:
            return panel.router_service.delete_key(provider_id)
        except KeyError:
            raise HTTPException(404, f"unknown provider: {provider_id}")

    @router.get("/router/models", dependencies=[Depends(auth)])
    async def router_models() -> dict:
        return {"models": panel.router_service.models_view()}

    @router.post("/router/explain", dependencies=[Depends(auth)])
    async def router_explain(req: RouterExplain) -> dict:
        try:
            return {"decision": panel.router_service.explain(
                role=req.role, sensitivity=req.sensitivity,
                command=req.command, routine=req.routine,
                est_context_tokens=req.est_context_tokens,
                needs_tools=req.needs_tools,
                modalities=req.modalities)}
        except ValueError as exc:
            raise HTTPException(422, str(exc))

    @router.get("/router/lifecycle", dependencies=[Depends(auth)])
    async def router_lifecycle() -> dict:
        return {"lifecycle": panel.router_service.lifecycle_view(),
                "buddy": panel.router_service.buddy_view()}

    @router.get("/jobs", dependencies=[Depends(auth)])
    async def list_jobs() -> dict:
        return {"jobs": [j.to_dict() for j in panel.scheduler.list(
            include_done=True)]}

    @router.post("/jobs", dependencies=[Depends(auth)])
    async def create_job(req: JobCreate) -> dict:
        try:
            job = panel.scheduler.create(Job(
                goal=req.goal, toggle=req.toggle, kind=req.kind,
                run_at=req.run_at,
                interval_seconds=req.interval_seconds,
                daily_time=req.daily_time, watch_path=req.watch_path,
                missed_policy=req.missed_policy))
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return {"job": job.to_dict()}

    @router.delete("/jobs/{job_id}", dependencies=[Depends(auth)])
    async def cancel_job(job_id: str) -> dict:
        if not panel.scheduler.cancel(job_id):
            raise HTTPException(404, "no such active job")
        return {"cancelled": job_id}

    @router.post("/jobs/run-due", dependencies=[Depends(auth)])
    async def run_due_jobs() -> dict:
        return {"results": panel.scheduler.run_due()}

    @router.get("/notifications", dependencies=[Depends(auth)])
    async def list_notifications() -> dict:
        return {"notifications": panel.scheduler.notifications()}

    @router.post("/notifications/{ref}/read",
                 dependencies=[Depends(auth)])
    async def read_notification(ref: str) -> dict:
        if not panel.scheduler.mark_read(ref):
            raise HTTPException(404, "no such notification")
        return {"read": ref}

    @router.get("/memory", dependencies=[Depends(auth)])
    async def memory_view(q: str = "", kind: str = "fact") -> dict:
        if q:
            return {"results": panel.memory.search(q),
                    "counts": panel.memory.counts()}
        if kind not in ("fact", "event", "preference"):
            raise HTTPException(422, f"unknown memory kind: {kind}")
        return {"items": panel.memory.list_items(kind),
                "counts": panel.memory.counts()}

    @router.post("/memory", dependencies=[Depends(auth)])
    async def memory_add(req: MemoryCreate) -> dict:
        if req.kind == "fact":
            ref = panel.memory.add_fact(req.text, source=req.source)
            return {"id": ref, "duplicate": ref is None}
        if req.kind == "event":
            return {"id": panel.memory.add_event(
                req.text, source=req.source)}
        if req.kind == "preference":
            if "=" not in req.text:
                raise HTTPException(
                    422, "preference text must be key=value")
            key, value = req.text.split("=", 1)
            panel.memory.set_preference(key.strip(), value.strip(),
                                        source=req.source)
            return {"id": key.strip()}
        raise HTTPException(422, f"unknown memory kind: {req.kind}")

    @router.put("/memory/{kind}/{ref}", dependencies=[Depends(auth)])
    async def memory_update(kind: str, ref: str,
                            req: MemoryUpdate) -> dict:
        if kind not in ("fact", "event", "preference"):
            raise HTTPException(422, f"unknown memory kind: {kind}")
        if not panel.memory.update(kind, ref, req.text):
            raise HTTPException(404, "no such memory item")
        return {"updated": ref}

    @router.delete("/memory/{kind}/{ref}",
                   dependencies=[Depends(auth)])
    async def memory_delete(kind: str, ref: str) -> dict:
        if kind not in ("fact", "event", "preference"):
            raise HTTPException(422, f"unknown memory kind: {kind}")
        if not panel.memory.delete(kind, ref):
            raise HTTPException(404, "no such memory item")
        return {"deleted": ref}

    # -- slice 7: cloud queue, self-repair, onboarding ----------------
    @router.get("/queue", dependencies=[Depends(auth)])
    async def queue_status() -> dict:
        settings = panel.profile.settings or {}
        return {"queue": panel.cloud_queue.status_view(),
                "enabled": bool(settings.get("cloud.queue_enabled")),
                "configured": bool(settings.get("cloud.queue_url"))}

    @router.post("/queue", dependencies=[Depends(auth)])
    async def queue_create(req: QueueCreate) -> dict:
        from friday.cloudqueue import ConflictError, QueueError
        try:
            task = panel.cloud_queue.enqueue(
                req.goal, kind=req.kind, payload=req.payload,
                idempotency_key=req.idempotency_key,
                ttl_seconds=req.ttl_seconds)
        except ConflictError as exc:
            raise HTTPException(409, str(exc))
        except QueueError as exc:
            raise HTTPException(422, str(exc))
        return {"task": task.to_dict()}

    @router.post("/queue/sync", dependencies=[Depends(auth)])
    async def queue_sync() -> dict:
        if panel.cloud_client is None:
            return {"sync": {"status": "not_configured",
                             "detail": "enable the cloud queue and "
                             "set cloud.queue_url + queue secret "
                             "first; tasks stay safely local"}}
        return {"sync": panel.cloud_client.sync()}

    @router.get("/repair", dependencies=[Depends(auth)])
    async def repair_status() -> dict:
        entries = panel.repair_audit.entries()
        return {"audit_ok": panel.repair_audit.verify(),
                "entries": entries[-50:]}

    @router.get("/background", dependencies=[Depends(auth)])
    async def background_status() -> dict:
        return {"background": panel.background.status(),
                "orb_state": panel.background.orb_state(
                    panel.orb_state.value)}

    @router.get("/onboarding/models", dependencies=[Depends(auth)])
    async def onboarding_models() -> dict:
        from friday.onboarding import MANIFEST, manifest_view
        from friday.onboarding import ModelDownloader
        downloader = ModelDownloader(panel.profile_dir / "models")
        view = manifest_view()
        for item, spec in zip(view["models"], MANIFEST):
            item["installed"] = downloader.installed(spec)
        return {"onboarding": view}

    # -- slice 8: escalation, memory import/brain, lanes, hardening --
    @router.get("/escalation", dependencies=[Depends(auth)])
    async def escalation_status() -> dict:
        return {"escalation": panel.escalator.status_view()}

    @router.post("/escalation/assess", dependencies=[Depends(auth)])
    async def escalation_assess(req: EscalationAssess) -> dict:
        from friday.escalation import EscalationRequest, assess
        try:
            decision = assess(EscalationRequest(
                goal=req.goal, kind=req.kind,
                difficulty=req.difficulty,
                quality_needed=req.quality_needed,
                context_tokens=req.context_tokens,
                sources_needed=req.sources_needed,
                stakes=req.stakes, deadline_s=req.deadline_s),
                panel.escalator.own)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return {"assessment": decision.to_dict()}

    @router.get("/memory-import", dependencies=[Depends(auth)])
    async def memory_import_status() -> dict:
        return {"memory_import": panel.memory_import.status_view(),
                "people": panel.people_knowledge.people()}

    @router.post("/memory-import/preview",
                 dependencies=[Depends(auth)])
    async def memory_import_preview(req: MemoryImportPreview) -> dict:
        return {"preview": panel.memory_import.preview(
            req.content_text.encode(), req.filename,
            account_label=req.account_label)}

    @router.post("/memory-import/candidates/{fact_id}/review",
                 dependencies=[Depends(auth)])
    async def candidate_review(fact_id: str,
                               req: CandidateReview) -> dict:
        try:
            return panel.memory_import.review_candidate(
                fact_id, req.decision)
        except ValueError as exc:
            raise HTTPException(422, str(exc))

    @router.get("/memory-brain", dependencies=[Depends(auth)])
    async def memory_brain_status() -> dict:
        return {"memory_brain": panel.memory_brain.status_view()}

    @router.post("/memory-brain/recall", dependencies=[Depends(auth)])
    async def memory_brain_recall(req: BrainRecall) -> dict:
        return {"pack": panel.memory_brain.pack_context(
            req.query, token_budget=req.token_budget,
            person_id=req.person_id, thread=req.thread)}

    @router.get("/background/lanes", dependencies=[Depends(auth)])
    async def background_lanes() -> dict:
        return {"lanes": panel.lanes.status_view(),
                "background": panel.background.status()}

    @router.get("/hardening", dependencies=[Depends(auth)])
    async def hardening_status() -> dict:
        return {"hardening": panel.hardening.status_view()}

    @router.post("/hardening/offline-drill",
                 dependencies=[Depends(auth)])
    async def offline_drill() -> dict:
        from friday.hardening import offline_drill as drill
        return {"drill": drill(local_model=False,
                               queue_available=True)}

    return router


def _submit_task(panel: PanelState, ctx, goal: str) -> PanelTask:
    task = PanelTask(uuid.uuid4().hex[:12], goal)
    panel.tasks[task.id] = task
    panel.orb_state = OrbState.THINKING
    bridge = getattr(ctx, "bridge", None)
    if bridge is None or not hasattr(bridge, "process"):
        return task  # queued until operator runtime attaches

    def run() -> None:
        task.status = "running"
        try:
            result = bridge.process(command=goal, wake_word=False,
                                    context={})
            task.result = str(getattr(result, "response", result))
            task.status = "done"
            panel.orb_state = OrbState.IDLE
        except Exception as exc:  # operator failure is data, not crash
            task.result = str(exc)
            task.status = "error"
            panel.orb_state = OrbState.ERROR

    threading.Thread(target=run, daemon=True).start()
    return task


def build_ui_router() -> APIRouter:
    """The panel page itself. API calls from it still require auth
    (or explicit local-only opt-in); the page contains no secrets."""
    router = APIRouter(tags=["panel-ui"])

    @router.get("/panel")
    async def panel_page() -> FileResponse:
        return FileResponse(UI_FILE, media_type="text/html")

    return router
