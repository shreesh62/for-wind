"""JARVIS panel API: profile, nine toggles, approvals, commands.

Everything the orb/panel UI needs, nothing more. Auth is the existing
fail-closed dependency; local dev opt-in only via
JARVIS_ALLOW_UNAUTHENTICATED_LOCAL=1 (legacy FRIDAY_ alias accepted).
Credential endpoints return handles and audit events only -- values
never leave the broker.
"""

from __future__ import annotations

import os
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field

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
                (os.getenv("JARVIS_DRY_RUN") == "1"
                 or os.getenv("FRIDAY_DRY_RUN") == "1"):
            # Tests/dev dry-run: never touch the real profile folder.
            import tempfile
            store = ProfileStore(Path(tempfile.mkdtemp(
                prefix="jarvis-panel-")))
        self.store = store or ProfileStore(Path(root) if root else None)
        self._profile_slug = None
        if profile is not None:
            self.profile = profile
        else:
            # Active-profile pointer survives rename + restart;
            # fall back to first profile only for legacy roots.
            active = self.store.active_profile()
            existing = self.store.list_profiles()
            chosen = active or (existing[0] if existing else None)
            self._profile_slug = chosen
            self.profile = (self.store.load(chosen) if chosen
                            else Profile(user_name="default"))
            if not existing:
                self.store.create(self.profile)
            elif active is None:
                self.store.set_active(self.profile.user_name)
        self.gate = ProfileGate(self.profile)
        self.broker = broker or CredentialBroker(self.profile)
        self.fastpath = FastPathRouter()
        self.approvals: Dict[str, Approval] = {}
        self.tasks: Dict[str, PanelTask] = {}
        self.orb_state = OrbState.IDLE
        self.voice = VoicePipeline(self.profile)
        settings0 = self.profile.settings or {}
        self.onboarded = bool(
            settings0.get("onboarded")
            or (self.profile.user_name
                and self.profile.user_name != "default"
                and settings0.get("onboarded") is not False
                and bool(settings0.get("onboarding_completed"))))
        # Legacy profiles with a real name but no flag: treat as
        # onboarded only if they were saved after onboarding existed
        # is unknowable; a named profile from the wizard completed
        # step 2 at minimum, so keep wizard away (rename bug fix).
        if self.profile.user_name and \
                self.profile.user_name != "default":
            self.onboarded = bool(settings0.get("onboarded", True))
        # Slice 3: human operator. Surface is injected by the runtime
        # on the user's PC (real Chrome/desktop); without one, operator
        # tasks queue honestly instead of pretending to act.
        self.kill = KillSwitch()
        # Folder slug is stable across renames (active pointer).
        profile_dir = self.store.profile_dir(
            self._profile_slug or self.profile.user_name or "default")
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
        # Persist onboarded flag with the profile itself.
        self.profile.settings = dict(self.profile.settings or {})
        self.profile.settings["onboarded"] = bool(self.onboarded)
        # Stable home: first save fixes profile_dir; a rename writes
        # profile.toml into the SAME folder (pointer updated), so
        # memory/jobs/DBs never split from the profile.
        target_dir = getattr(self, "profile_dir", None)
        if target_dir is not None and \
                self.store.profile_dir(
                    self.profile.user_name or "default") != target_dir:
            import tempfile as _tf
            from friday.profile.store import dumps_toml
            problems = self.profile.validate()
            if problems:
                raise ValueError("invalid profile: "
                                 + "; ".join(problems))
            target_dir.mkdir(parents=True, exist_ok=True)
            fd, tmp = _tf.mkstemp(dir=str(target_dir), suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(dumps_toml(self.profile.to_dict()))
                os.replace(tmp, target_dir / "profile.toml")
            except BaseException:
                if os.path.exists(tmp):
                    os.unlink(tmp)
                raise
            # Pointer names the folder slug, not the display name.
            self.store.set_active(target_dir.name)
            return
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
    model_config = ConfigDict(strict=True)
    enabled: bool


class PresetUpdate(BaseModel):
    preset: str


class ApprovalCreate(BaseModel):
    toggle: str
    action: str = Field(min_length=1, max_length=500)
    detail: str = Field(default="", max_length=2000)
    amount: Optional[float] = Field(default=None, gt=0)


class ApprovalDecide(BaseModel):
    decision: str                    # once | always | deny
    cap: Optional[float] = Field(default=None, gt=0)


class CommandSubmit(BaseModel):
    text: str = Field(min_length=1, max_length=20000)


class OrbUpdate(BaseModel):
    state: str


class OperatorStep(BaseModel):
    action: str
    target: str = ""
    text: str = ""
    expect: str = ""


class OperatorRun(BaseModel):
    goal: str = Field(min_length=1, max_length=20000)
    toggle: str = "browser"
    steps: Optional[List[OperatorStep]] = None


class JobCreate(BaseModel):
    goal: str = Field(min_length=1, max_length=2000)
    toggle: str = "browser"
    kind: str = "once"
    run_at: Optional[float] = None
    interval_seconds: Optional[int] = None
    daily_time: str = ""
    watch_path: str = ""
    missed_policy: str = "run_once"


class MemoryCreate(BaseModel):
    kind: str = "fact"               # fact | event | preference
    text: str = Field(min_length=1, max_length=10000)
    source: str = "user"


class MemoryUpdate(BaseModel):
    text: str = Field(min_length=1, max_length=10000)


class ProviderKeySubmit(BaseModel):
    # Write-only: stored via broker, never echoed in any response.
    api_key: str


class QueueCreate(BaseModel):
    goal: str = Field(min_length=1, max_length=2000)
    kind: str = "gui"                # prepare | research | gui
    payload: Optional[Dict[str, Any]] = None
    idempotency_key: Optional[str] = None
    ttl_seconds: float = 7 * 86400


class EscalationAssess(BaseModel):
    goal: str = Field(min_length=1, max_length=4000)
    kind: str = "general"
    difficulty: int = Field(default=50, ge=0, le=100)
    quality_needed: int = Field(default=70, ge=0, le=100)
    context_tokens: int = Field(default=4000, ge=0)
    sources_needed: int = Field(default=0, ge=0)
    stakes: str = "normal"
    deadline_s: float = Field(default=600.0, gt=0)
    sensitivity: str = "public"


class MemoryImportPreview(BaseModel):
    filename: str = "export.json"
    content_text: str = ""
    account_label: str = "default"


class CandidateReview(BaseModel):
    decision: str                    # approve | reject


class BrainRecall(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    token_budget: int = Field(default=1200, ge=1, le=100000)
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
        import copy as _copy
        candidate = _copy.deepcopy(panel.profile)
        for key, value in update.model_dump(exclude_none=True).items():
            setattr(candidate, key,
                    value.strip() if isinstance(value, str) else value)
        if not candidate.user_name:
            raise HTTPException(422, "user_name must not be empty")
        problems = candidate.validate()
        if problems:
            # No mutation on rejection: live profile untouched.
            raise HTTPException(422, "; ".join(problems))
        panel.profile = candidate
        panel.gate.profile = candidate
        panel.broker._profile = candidate
        panel.voice.profile = candidate
        panel.router_service.profile = candidate
        panel.save()
        return panel.profile_view()

    @router.post("/onboarding/complete", dependencies=[Depends(auth)])
    async def onboarding_complete() -> dict:
        if not panel.profile.user_name or \
                panel.profile.user_name == "default":
            raise HTTPException(
                422, "set your name before finishing onboarding")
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
            cap = req.cap if req.cap is not None else approval.amount
            try:
                panel.gate.approve_once(
                    approval.toggle, approval.action,
                    always=True, cap=cap)
            except ValueError as exc:
                raise HTTPException(422, str(exc))
            approval.status = "always"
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
    @router.get("/capabilities", dependencies=[Depends(auth)])
    async def capabilities() -> dict:
        from friday.self_awareness import capability_registry
        return {"capabilities": capability_registry(
            panel.profile,
            router_providers=panel.router_service.providers_view(),
            surface_attached=panel.operator is not None)}

    @router.post("/command", dependencies=[Depends(auth)])
    async def submit_command(req: CommandSubmit) -> dict:
        if panel.kill.tripped:
            raise HTTPException(
                409, "kill switch is tripped; reset it to continue")
        text = req.text.strip()
        if not text:
            raise HTTPException(422, "command must not be empty")
        from friday.self_awareness import decide
        decision = decide(
            text, profile=panel.profile, memory=panel.memory,
            router_providers=panel.router_service.providers_view(),
            surface_attached=panel.operator is not None)
        panel.memory.add_event(f"Command: {text}", kind="command",
                               source="user")
        if decision.mode == "answer":
            panel.orb_state = OrbState.IDLE
            answer = decision.answer
            if not answer:
                # General question: model if configured, else honest.
                answer = ("I can answer that with a model, but no "
                          "provider key is saved yet. Paste one in "
                          "Settings -> Model providers, or ask me "
                          "what I can do.")
                try:
                    from friday.router.providers import (
                        Role, Sensitivity)
                    from friday.router.routing import RouteRequest
                    result = panel.router_service.router.execute(
                        RouteRequest(role=Role.EXECUTOR,
                                     sensitivity=Sensitivity.PERSONAL,
                                     command=""),
                        [{"role": "user", "content": text}])
                    if result.ok and result.text:
                        answer = result.text
                except Exception:
                    pass
            return {"path": "answer", "mode": "answer",
                    "intent": decision.intent, "answer": answer,
                    "routine": "", "args": {}, "task": None}
        fast = panel.fastpath.route(text)
        if fast.handled:
            panel.orb_state = OrbState.ACTING
            steps = _FAST_STEPS.get(fast.routine)
            if panel.operator is not None and steps:
                toggle = "email" if fast.routine == "open_gmail" \
                    else "browser"
                result = panel.operator.run(text, toggle, steps)
                return {"path": "fast", "routine": fast.routine,
                        "args": fast.args, "task": None,
                        "operator": result.to_dict()}
            return {"path": "fast", "routine": fast.routine,
                    "args": fast.args, "task": None}
        task = _submit_task(panel, ctx, text)
        return {"path": "operator", "mode": "act", "routine": "",
                "args": {}, "task": task.to_dict()}

    @router.post("/tasks", dependencies=[Depends(auth)])
    async def submit_task(req: CommandSubmit) -> dict:
        if panel.kill.tripped:
            raise HTTPException(409, "kill switch is tripped")
        if not req.text.strip():
            raise HTTPException(422, "task must not be empty")
        return {"task": _submit_task(
            panel, ctx, req.text.strip()).to_dict()}

    @router.get("/tasks/{task_id}", dependencies=[Depends(auth)])
    async def task_status(task_id: str) -> dict:
        task = panel.tasks.get(task_id)
        if task is None:
            raise HTTPException(404, "no such task")
        return {"task": task.to_dict()}

    # -- human operator (slice 3) ---------------------------------------
    @router.post("/operator/run", dependencies=[Depends(auth)])
    async def operator_run(req: OperatorRun) -> dict:
        if panel.kill.tripped:
            raise HTTPException(409, "kill switch is tripped")
        if not req.goal.strip():
            raise HTTPException(422, "goal must not be empty")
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
        from friday.profile.credentials import (
            CredentialBackendUnavailable)
        try:
            status = panel.router_service.store_key(
                provider_id, req.api_key)
        except KeyError:
            raise HTTPException(404, f"unknown provider: {provider_id}")
        except CredentialBackendUnavailable as exc:
            raise HTTPException(503, str(exc))
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return {"key": status}   # status only, never the value

    @router.post("/router/providers/{provider_id}/test",
                 dependencies=[Depends(auth)])
    async def router_test_key(provider_id: str) -> dict:
        from friday.profile.credentials import (
            CredentialBackendUnavailable)
        try:
            return {"key": panel.router_service.test_key(provider_id)}
        except KeyError:
            raise HTTPException(404, f"unknown provider: {provider_id}")
        except CredentialBackendUnavailable as exc:
            raise HTTPException(503, str(exc))

    @router.delete("/router/providers/{provider_id}/key",
                   dependencies=[Depends(auth)])
    async def router_delete_key(provider_id: str) -> dict:
        from friday.profile.credentials import (
            CredentialBackendUnavailable)
        try:
            return panel.router_service.delete_key(provider_id)
        except KeyError:
            raise HTTPException(404, f"unknown provider: {provider_id}")
        except CredentialBackendUnavailable as exc:
            raise HTTPException(503, str(exc))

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
        if not req.text.strip():
            raise HTTPException(422, "memory text must not be empty")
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
            if not key.strip() or not value.strip():
                raise HTTPException(
                    422, "preference text must be key=value")
            panel.memory.set_preference(key.strip(), value.strip(),
                                        source=req.source)
            return {"id": key.strip()}
        raise HTTPException(422, f"unknown memory kind: {req.kind}")

    @router.put("/memory/{kind}/{ref}", dependencies=[Depends(auth)])
    async def memory_update(kind: str, ref: str,
                            req: MemoryUpdate) -> dict:
        if kind not in ("fact", "event", "preference"):
            raise HTTPException(422, f"unknown memory kind: {kind}")
        if not req.text.strip():
            raise HTTPException(422, "memory text must not be empty")
        try:
            updated = panel.memory.update(kind, ref, req.text.strip())
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        if not updated:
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
                stakes=req.stakes, deadline_s=req.deadline_s,
                sensitivity=req.sensitivity),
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

    @router.get("/")
    async def root() -> JSONResponse:
        return JSONResponse(
            {"name": "JARVIS", "panel": "/panel",
             "docs": "/docs", "health": "/api/health"})

    @router.get("/panel")
    async def panel_page() -> FileResponse:
        return FileResponse(UI_FILE, media_type="text/html", headers={
            "Content-Security-Policy": (
                "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                "connect-src 'self'; object-src 'none'; "
                "base-uri 'none'; frame-ancestors 'none'"),
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
        })

    return router
