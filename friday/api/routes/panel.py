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
                 broker: Optional[CredentialBroker] = None) -> None:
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
        fast = panel.fastpath.route(req.text)
        if fast.handled:
            panel.orb_state = OrbState.ACTING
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
