"""JARVIS panel API: profile, nine toggles, approvals, commands.

Everything the orb/panel UI needs, nothing more. Auth is the existing
fail-closed dependency; local dev opt-in only via
JARVIS_ALLOW_UNAUTHENTICATED_LOCAL=1 (legacy FRIDAY_ alias accepted).
Credential endpoints return handles and audit events only -- values
never leave the broker.
"""

from __future__ import annotations

import json
import os
import threading
import time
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
    task_id: str = ""
    binding: str = ""                # exact action+amount+target
    created_at: float = field(default_factory=time.time)
    expires_at: float = field(
        default_factory=lambda: time.time() + 86400)

    def to_dict(self) -> dict:
        return {"id": self.id, "toggle": self.toggle,
                "action": self.action, "detail": self.detail,
                "amount": self.amount, "status": self.status,
                "task_id": self.task_id, "binding": self.binding,
                "created_at": self.created_at,
                "expires_at": self.expires_at}


@dataclass
class PanelTask:
    id: str
    goal: str
    status: str = "queued"  # queued|running|waiting_approval|done|
    #                         error|denied|killed|unverified
    result: str = ""
    toggle: str = "browser"
    approval_id: str = ""
    lane: str = ""
    evidence: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"id": self.id, "goal": self.goal,
                "status": self.status, "result": self.result,
                "toggle": self.toggle,
                "approval_id": self.approval_id, "lane": self.lane,
                "evidence": self.evidence}


class PanelState:
    """One profile, one gate, one broker, one inbox. Injected in tests
    with a temp profile root; in production loads/creates the profile."""

    def __init__(self, profile: Optional[Profile] = None,
                 store: Optional[ProfileStore] = None,
                 broker: Optional[CredentialBroker] = None,
                 surface: Any = None,
                 model_router: Any = None,
                 router_transport: Any = None,
                 production: bool = False,
                 surface_status: str = "") -> None:
        self.production = production
        self.surface_status = surface_status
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
            self.degraded_notices = []
            if chosen:
                try:
                    self.profile = self.store.load(chosen)
                except Exception as exc:
                    quarantined = self.store.quarantine(chosen)
                    self.degraded_notices.append(
                        f"profile.toml was corrupt/empty ({exc}); "
                        f"quarantined to {quarantined}, booted "
                        "degraded with a fresh identity in the same "
                        "folder; memory/jobs untouched")
                    self.profile = Profile(user_name=chosen)
                    try:
                        self.store.save(self.profile)
                    except Exception:
                        pass
            else:
                self.profile = Profile(user_name="default")
            if not existing:
                self.store.create(self.profile)
            elif active is None:
                self.store.set_active(self.profile.user_name)
        if not hasattr(self, "degraded_notices"):
            self.degraded_notices = []
        self.gate = ProfileGate(self.profile)
        self.broker = broker or CredentialBroker(self.profile)
        self.fastpath = FastPathRouter()
        self.approvals: Dict[str, Approval] = {}
        self.tasks: Dict[str, PanelTask] = {}
        self.orb_state = OrbState.IDLE
        self.voice = VoicePipeline(self.profile)  # rewired below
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
        profile_dir = self.store.profile_dir(
            self._profile_slug or self.profile.user_name or "default")
        self.profile_dir = profile_dir
        self.broker.attach_index(
            profile_dir / "credentials-index.json")
        self.routines = RoutineStore(profile_dir)
        # Voice-model downloads run as a background job with
        # progress/cancel/resume; the panel polls its snapshot
        # instead of holding one request open for gigabytes.
        from friday.onboarding import DownloadManager
        self.downloads = DownloadManager(
            profile_dir / "models",
            on_complete=self._after_model_download)
        self._load_inbox()
        # Production surface factory (anti-nerf #1): win32-guarded
        # DesktopSurface + CDP real Chrome, honest failure. Tests
        # inject a surface or run off-Windows/dry-run and never
        # touch the real desktop.
        if surface is None and (production or (
                os.getenv("JARVIS_DRY_RUN") != "1"
                and os.getenv("FRIDAY_DRY_RUN") != "1"
                and os.getenv("JARVIS_NO_SURFACE") != "1")):
            import sys as _sys
            if _sys.platform == "win32" or production:
                from friday.wiring import make_surface
                result = make_surface(self.profile.settings or {})
                surface = result.surface
                self.surface_status = str(result.status)
        if surface is not None and not self.surface_status:
            self.surface_status = "injected surface attached"
        if surface is None and not self.surface_status:
            self.surface_status = (
                "no surface attached (off-Windows or dry-run); "
                "operator tasks queue honestly")
        self.surface = surface
        # Stream E/C wiring: operator must share the panel lane
        # router + background session (status/orb read those exact
        # instances) and carry a FocusGuard with a real snapshot
        # source on Windows (honest None elsewhere).
        from friday.human.background import BackgroundSession
        from friday.human.lanes import FocusGuard, FocusSnapshot
        from friday.human.lanes import LaneRouter
        self.background = BackgroundSession()
        self.lanes = LaneRouter()
        def _focus_snapshot():
            import sys as _sys
            if _sys.platform != "win32":
                return None
            try:
                from friday.windows.win32 import Win32Adapter
                hwnd = Win32Adapter().foreground_hwnd()
            except Exception:
                return None
            cursor = (0, 0)
            try:
                import ctypes
                class _Pt(ctypes.Structure):
                    _fields_ = [("x", ctypes.c_long),
                                ("y", ctypes.c_long)]
                _pt = _Pt()
                if ctypes.windll.user32.GetCursorPos(
                        ctypes.byref(_pt)):
                    cursor = (_pt.x, _pt.y)
            except Exception:
                pass
            return FocusSnapshot(foreground_hwnd=int(hwnd or 0),
                                 cursor=cursor)
        self.focus_guard = FocusGuard(snapshot_fn=_focus_snapshot)
        # Virtual cursor + task progress overlay (friday.overlay):
        # one tracker every executor lane reports into, one distinct
        # JARVIS cursor, native Win32 overlay window on the PC.
        from friday.overlay import (
            OverlaySettings, ProgressTracker, VirtualCursor)
        _overlay_settings = OverlaySettings.from_dict(
            (self.profile.settings or {}).get("overlay"))
        if os.getenv("JARVIS_OVERLAY") == "0":
            _overlay_settings.enabled = False
        self.progress = ProgressTracker()
        self.cursor = VirtualCursor(_overlay_settings)
        from friday.overlay.win32_overlay import Win32OverlayService
        self.overlay = Win32OverlayService(
            self.cursor, self.progress)
        self.progress.add_listener(
            lambda _event: self.overlay.wake())
        if production or os.getenv("JARVIS_OVERLAY") == "1":
            try:
                self.overlay.start()
            except Exception:
                pass  # overlay failure never blocks the panel
        self.operator = (
            HumanOperator(surface, self.gate, routines=self.routines,
                          kill=self.kill, pace_seconds=0.15,
                          lane_router=self.lanes,
                          background_session=self.background,
                          focus_guard=self.focus_guard,
                          progress=self.progress, cursor=self.cursor,
                          on_orb=lambda s: setattr(
                              self, "orb_state", OrbState(s)))
            if surface is not None else None)
        # ChromeBridge + Task View manager instantiated in
        # production (previously library-only): bridge carries the
        # profile selection/settings, desktop manager gets the
        # documented COM backend on Windows, honest None elsewhere.
        try:
            from friday.windows.chrome import ChromeBridge
            self.chrome_bridge = ChromeBridge(
                profile_dir=profile_dir,
                settings=self.profile.settings or {})
        except Exception:
            self.chrome_bridge = None
        try:
            import sys as _sys
            from friday.human.lanes import VirtualDesktopManager
            _backend = None
            if _sys.platform == "win32":
                from friday.windows.real_backends import \
                    VirtualDesktopComBackend
                _backend = VirtualDesktopComBackend()
            self.task_view = VirtualDesktopManager(backend=_backend)
        except Exception:
            self.task_view = None
        self._quarantine_corrupt_dbs(profile_dir)
        self.memory = ProfileMemory(profile_dir)
        self.quota = QuotaLedger(profile_dir)
        # Paste-key router powers tasks (#2): RouterService first,
        # adapter as planner/bridge provider, legacy router demoted
        # to explicit fallback inside the adapter only.
        from friday.router import RouterService
        from friday.wiring import RouterServiceAdapter
        self.router_service = RouterService(
            self.profile, self.broker, profile_dir,
            transport=router_transport)
        self.router_adapter = RouterServiceAdapter(
            self.router_service, legacy=model_router)
        self.privacy_router = PrivacyRouter(
            self.router_adapter, self.profile, self.quota)
        self.planner = GoalPlanner(
            fastpath=self.fastpath, routines=self.routines,
            privacy_router=self.privacy_router)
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
        self.cloud_queue = LocalQueue(profile_dir)
        self.repair_audit = AuditTrail(
            profile_dir / "repair" / "repair-audit.jsonl")
        from friday.mechanisms import Heartbeat, ObserveCache
        from friday.mechanisms import TaskLedger
        self.observe_cache = ObserveCache()
        self.task_ledger = TaskLedger(
            profile_dir / "task-ledger.jsonl")
        self.heartbeat = Heartbeat(
            lambda: {"tasks": len(self.tasks),
                     "approvals_pending": sum(
                         1 for a in self.approvals.values()
                         if a.status == "pending")},
            kill=self.kill)
        # Slice 8: big-AI escalation + memory bridge, full memory
        # import + people knowledge, memory brain, background
        # lanes, hardening. GUI operator attaches on the PC; without
        # it escalation reports background_unavailable honestly.
        from friday.escalation import CliDelegationAdapter, Escalator
        from friday.escalation import MemoryBridge, OwnCapabilities
        from friday.hardening import HardeningController
        from friday.memory_brain import MemoryBrain
        from friday.memory_import import MemoryImportStore
        from friday.memory_import import PeopleKnowledge
        settings = self.profile.settings or {}
        self.memory_bridge = MemoryBridge(profile_dir)
        # Sanctioned CLI handoff, not consumer GUI abuse (P0).
        keyed = self.router_adapter.keyed_providers()
        def _own_capabilities():
            # Live, not a boot snapshot: keys pasted/tested or a
            # local model detected after boot change scoring.
            keyed_now = self.router_adapter.keyed_providers()
            local_present = \
                self.router_service.vault.local_present
            return OwnCapabilities(
                reasoning_score=80 if keyed_now else 65,
                code_score=80 if keyed_now else 65,
                local_available=any(local_present.values())
                if local_present else False,
                cloud_available=bool(keyed_now))
        self.escalator = Escalator(
            CliDelegationAdapter(),
            bridge=self.memory_bridge,
            own=_own_capabilities(),
            capabilities_provider=_own_capabilities,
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
        self.hardening = HardeningController(profile_dir,
                                             kill=self.kill)
        # Windows operator instantiated (#4), cloud client from
        # settings (#12), lifecycle poller (#13), repair pipeline
        # (#7), agent runtime (#7), voice components (#6).
        from friday.windows.matrix import WindowsPlanner
        from friday.windows.operator import WindowsOperator
        self.windows_operator = WindowsOperator(
            planner=WindowsPlanner(gate=self.gate),
            kill_switch=self.kill,
            announce=lambda msg: self.memory.add_event(
                msg, kind="windows"))
        from friday.wiring import LifecyclePoller, make_cloud_client
        self.cloud_client = make_cloud_client(self)
        self.lifecycle_poller = LifecyclePoller(
            self.router_service, kill=self.kill)
        self.local_models: dict = {"status": "not_probed"}
        self._local_models_thread = None
        if production:
            # Local-model probes can wait on loopback timeouts; they
            # must not delay panel boot, kill, or setup. Detection
            # updates status when it finishes and /router/local can
            # force a fresh probe in a threadpool.
            self.local_models = {"status": "probing"}
            def _probe_local_models():
                from friday.wiring import detect_local_models
                try:
                    result = detect_local_models(
                        self.router_service)
                    self.local_models = {
                        "status": "ready", **result}
                except Exception as exc:
                    self.local_models = {
                        "status": "error", "error": str(exc)}
            self._local_models_thread = threading.Thread(
                target=_probe_local_models,
                name="jarvis-local-model-probe", daemon=True)
            self._local_models_thread.start()
        from friday.repair import RepairPipeline
        source_root = Path(__file__).resolve().parents[2]
        # Gated approve path (Stream E #3): consequential patches
        # promote only after an exact, once-only approvals-inbox
        # decision bound to the patch hash. No standing rule.
        self._repair_approved_hashes: set = set()
        self._repair_pending: Dict[str, dict] = {}
        _golden = [t for t in
                   ("tests/friday/test_stream_e_wiring.py",)
                   if (source_root / t).is_file()]
        self.repair = RepairPipeline(
            source_root, profile_dir / "repair-work",
            golden_tests=_golden,
            kill_switch=self.kill,
            approve=lambda proposal: proposal.get("patch_hash")
            in self._repair_approved_hashes)
        self.repair_audit = self.repair.audit
        self._wire_agents()
        self._wire_voice()
        self.voice_autostart = self._maybe_autostart_voice()
        self.observer_state = {"running": False, "last": None}
        # Conversational layer + background daemon + terminal +
        # super-abilities: chat/voice can do nearly everything
        # the panel can; daemon loops are supervised, not ad-hoc.
        self.paused = False
        self._ctx = None
        from friday.terminal import TerminalRunner
        _term_root = (self.profile.settings or {}).get(
            "terminal.root")
        self.terminal = TerminalRunner(
            Path(_term_root) if _term_root else profile_dir,
            kill_check=lambda: self.kill.tripped,
            audit=lambda entry: self.memory.add_event(
                f"Terminal: {entry['argv']} -> "
                f"{entry['classification']}/{entry['category']} "
                f"ok={entry['ok']}", kind="terminal"))
        from friday.abilities import AbilityRegistry
        self.abilities = AbilityRegistry(self.profile)
        from friday.daemon import JarvisDaemon
        self.daemon = JarvisDaemon(
            self,
            scheduler_interval_s=float(os.getenv(
                "JARVIS_SCHEDULER_INTERVAL_S", "30")))
        from friday.conversation import ConversationEngine
        from friday.conversation.engine import model_classifier
        self.conversation = ConversationEngine(
            self,
            submit_task=lambda goal: _submit_task(
                self, self._ctx, goal).to_dict(),
            decide_approval=lambda approval_id, decision:
                _decide_approval(self, self._ctx, approval_id,
                                 decision),
            model_answer=lambda text: self._model_answer(text),
            classifier=model_classifier(self.router_adapter))

    def _quarantine_corrupt_dbs(self, profile_dir) -> None:
        """Corrupt DB must not brick boot (D-H2): quarantine + notice."""
        import sqlite3 as _sq
        candidates = [profile_dir / name for name in (
            "brain.db", "memory_brain.db", "cloud-queue.db",
            "escalation.db", "router.db", "memory_import.db",
            "people_knowledge.db")]
        candidates.append(profile_dir / "memory" / "memory.db")
        for path in candidates:
            if not path.is_file() or path.stat().st_size == 0:
                continue
            bad = False
            try:
                head = path.read_bytes()[:16]
                if not head.startswith(b"SQLite format 3"):
                    bad = True
                else:
                    conn = _sq.connect(f"file:{path}?mode=ro",
                                       uri=True)
                    row = conn.execute(
                        "PRAGMA integrity_check").fetchone()
                    conn.close()
                    bad = not row or row[0] != "ok"
            except Exception:
                bad = True
            if bad:
                stamp = int(time.time())
                for suffix in ("", "-wal", "-shm"):
                    src = Path(str(path) + suffix)
                    if src.is_file():
                        src.replace(Path(
                            str(path) + f".corrupt-{stamp}" + suffix))
                self.degraded_notices.append(
                    f"{path.name} was corrupt; quarantined as "
                    f"{path.name}.corrupt-{stamp} and recreated; "
                    "other profile data untouched")

    # -- approvals/tasks persistence (D-H3) --
    def _inbox_path(self):
        return self.profile_dir / "approvals-tasks.json"

    def persist_inbox(self) -> None:
        try:
            data = {"approvals": [a.to_dict()
                                  for a in self.approvals.values()],
                    "tasks": [t.to_dict()
                              for t in self.tasks.values()]}
            path = self._inbox_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            tmp.replace(path)
        except Exception:
            pass

    def _load_inbox(self) -> None:
        path = self._inbox_path()
        if not path.is_file():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            now = time.time()
            for item in data.get("approvals", []):
                approval = Approval(
                    item["id"], item["toggle"], item["action"],
                    item.get("detail", ""), item.get("amount"),
                    item.get("status", "pending"),
                    item.get("task_id", ""), item.get("binding", ""),
                    item.get("created_at", now),
                    item.get("expires_at", now + 86400))
                if approval.status == "pending" and \
                        approval.expires_at < now:
                    approval.status = "expired"
                self.approvals[approval.id] = approval
            for item in data.get("tasks", []):
                task = PanelTask(
                    item["id"], item["goal"],
                    item.get("status", "queued"),
                    item.get("result", ""), item.get("toggle", "browser"),
                    item.get("approval_id", ""), item.get("lane", ""),
                    item.get("evidence", {}))
                if task.status == "running":
                    task.status = "queued"
                    task.result = ("interrupted by restart; queued "
                                   "again, not lost")
                self.tasks[task.id] = task
        except Exception as exc:
            self.degraded_notices.append(
                f"approvals/tasks inbox unreadable ({exc}); "
                "started with empty inbox")

    def _wire_agents(self) -> None:
        import asyncio as _asyncio
        from friday.brain.agents import AgentRuntime

        async def plan(goal: str) -> dict:
            context = self.recall_context(goal)
            result = self.planner.plan_sync(
                goal, memory_context=context)
            return result.to_dict()

        async def execute(plan_dict: dict) -> dict:
            if self.kill.tripped:
                return {"ok": False, "status": "killed",
                        "steps": []}
            if self.operator is None:
                return {"ok": False, "status": "queued",
                        "detail": self.surface_status, "steps": []}
            steps = [RoutineStep(s.get("action", "read"),
                                 s.get("target", ""),
                                 s.get("text", ""),
                                 s.get("expect", ""))
                     for s in plan_dict.get("steps", [])]
            lane = self.lanes.route(
                steps[0].action if steps else "read").lane \
                if hasattr(self.lanes, "route") else "foreground"
            result = self.operator.run(
                plan_dict.get("goal", ""), plan_dict.get(
                    "toggle", "browser"), steps or None,
                lane=lane if lane in ("foreground", "background")
                else "foreground")
            return result.to_dict()

        def curate(goal: str, state: dict) -> None:
            self.memory.add_event(
                f"Task: {goal} -> verified="
                f"{state.get('verified')}", kind="task")
            self.memory_brain.remember(
                f"Task {goal}: verified={state.get('verified')}",
                tier="episodic", domain="personal",
                source="inferred", provenance="agent curator")

        self.agents = AgentRuntime(
            self.profile_dir, planner=plan, executor=execute,
            curator=curate)
        self._asyncio = _asyncio

    def _wire_voice(self) -> None:
        from friday.voice import VoiceLoop, build_voice_components
        built = build_voice_components(
            self.profile, self.profile_dir / "models")
        self.voice_components = built
        comps = built["components"]

        def on_command(text: str) -> str:
            return self.handle_command_text(text).get(
                "answer", "Done.")

        self.voice = VoicePipeline(
            self.profile, wake=comps["wake"], vad=comps["vad"],
            stt=comps["stt"], tts=comps["tts"],
            on_command=on_command,
            on_command_stream=self.voice_answer_stream,
            turn_detector=comps.get("turn"))
        self.voice_loop = VoiceLoop(self.voice, kill=self.kill)

    def _maybe_autostart_voice(self) -> dict:
        """Production JARVIS must listen after restart without a
        manual panel click when the user left voice listening on
        and models are ready. Tests/dry-run never open the mic."""
        import logging as _logging
        log = _logging.getLogger("jarvis.voice")
        if not self.production:
            return {"status": "not_production"}
        if os.environ.get(
                "JARVIS_DISABLE_VOICE_AUTOSTART") == "1":
            log.info("voice autostart skipped env_disabled")
            return {"status": "env_disabled"}
        if not self.voice.enabled:
            log.info("voice autostart skipped toggle_off")
            return {"status": "toggle_off"}
        if not (self.voice_components or {}).get("ready"):
            log.info("voice autostart skipped models_missing")
            return {"status": "models_missing"}
        if self.kill.tripped:
            log.info("voice autostart skipped kill_tripped")
            return {"status": "kill_tripped"}
        result = self.voice_loop.start()
        log.info("voice autostart %s", result)
        return result

    def sync_voice_loop(self) -> dict:
        """Voice toggle actually starts/stops the loop (Stream E
        #12), from panel switches, presets and conversation.
        Off always stops. On starts only in production with
        models ready and kill clear; otherwise honest status,
        never a mic opened in tests/dry-run."""
        if not self.voice.enabled:
            result = self.voice_loop.stop()
            self.voice_autostart = {**result,
                                    "status": "toggle_off"}
            return self.voice_autostart
        if not self.production:
            self.voice_autostart = {"status": "not_production"}
            return self.voice_autostart
        self.voice_autostart = self._maybe_autostart_voice()
        return self.voice_autostart

    def _after_model_download(self, results) -> None:
        """Download finished with something installed: rewire
        voice components. Listening itself still follows the
        toggle/kill/autostart policy; a download alone never
        opens the microphone. Runs on the download thread."""
        was_running = bool(
            self.voice_loop.status().get("running"))
        if was_running:
            self.voice_loop.stop()
        self._wire_voice()
        self.voice_autostart = (
            self.voice_loop.start() if was_running
            else self._maybe_autostart_voice())

    def download_model_states(self, *, verify: bool = False) -> list:
        """On-disk state of the default voice-model set.
        ``verify=False`` is stat-only for polling; ``True``
        hashes, so same-size corruption is caught (doctor)."""
        from friday.onboarding import (ModelDownloader,
                                       default_download_specs)
        downloader = ModelDownloader(self.profile_dir / "models")
        specs = default_download_specs(
            language=getattr(self.profile, "language", ""))
        return [downloader.state(spec, verify=verify)
                for spec in specs]

    def doctor_view(self) -> dict:
        """Doctor report from this panel's real facts.

        Blocking work (hashing model files, Chrome discovery)
        happens here; the route runs it in a threadpool so the
        event loop never stalls. No secret values are read:
        auth is a mode, providers are key states only.
        """
        import platform as _platform
        import sys as _sys
        from friday.hardening.doctor import doctor_report
        ctx = getattr(self, "_ctx", None)
        api_key_set = bool(getattr(ctx, "api_key", "")
                           or os.getenv("REMOTE_API_KEY", ""))
        if api_key_set:
            auth_mode, auth_enabled = "key", True
        elif os.getenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL") == "1" \
                or os.getenv(
                    "FRIDAY_ALLOW_UNAUTHENTICATED_LOCAL") == "1":
            auth_mode, auth_enabled = "unauthenticated_local", False
        else:
            auth_mode, auth_enabled = "fail_closed_no_key", False
        bind_host = "127.0.0.1"
        try:
            from friday.api.server import resolve_host_port
            bind_host = resolve_host_port()[0]
        except Exception:
            bind_host = (os.getenv("JARVIS_HOST")
                         or os.getenv("FRIDAY_HOST")
                         or "127.0.0.1")
        providers = None
        try:
            local_present = getattr(
                self.router_service.vault, "local_present", {}) or {}
            providers = [
                {"id": p.get("id"), "needs_key": p.get("needs_key"),
                 "local_present": local_present.get(p.get("id")),
                 "key": {"state": (p.get("key") or {}).get("state"),
                         "saved": (p.get("key") or {}).get("saved")}}
                for p in self.router_service.providers_view()]
        except Exception:
            providers = None
        chrome = None
        try:
            view = self.chrome_profile_view()
            selection = view.get("selection") or {}
            chrome = {
                "mode": selection.get("mode"),
                "label": selection.get("label"),
                "selection_error": view.get("selection_error"),
                "executable_found":
                    view.get("chrome_executable_found"),
                "profiles_found": len(view.get("profiles") or []),
                "autoconnect_available":
                    (view.get("autoconnect") or {}).get("available"),
            }
        except Exception:
            chrome = {"mode": "unresolved",
                      "selection_error": "Chrome profile "
                                         "discovery failed"}
        try:
            voice_models = self.download_model_states(verify=True)
        except Exception:
            voice_models = None
        local_model = False
        try:
            detected = (self.local_models or {}).get("detected") or {}
            local_model = bool(detected)
        except Exception:
            pass
        return doctor_report(
            bind_host=bind_host,
            auth_enabled=auth_enabled, auth_mode=auth_mode,
            telemetry_enabled=False,
            toggles={key: self.profile.is_enabled(key)
                     for key in TOGGLES},
            audit_path=(self.profile_dir / "repair"
                        / "repair-audit.jsonl"),
            providers=providers, chrome=chrome,
            voice_models=voice_models,
            downloads=self.downloads.snapshot(),
            kill_tripped=bool(self.kill.tripped),
            install={
                "kind": "installer" if getattr(
                    _sys, "frozen", False) else "source",
                "python_version": _platform.python_version(),
                "profile_writable": os.access(
                    self.profile_dir, os.W_OK),
                "degraded_notices": list(getattr(
                    self, "degraded_notices", [])),
            },
            local_model=local_model,
            queue_available=self.cloud_client is not None)

    def recall_context(self, query: str) -> str:
        """Core blocks + relevance-gated recall, injected (#8)."""
        parts = []
        try:
            core = self.memory_brain.core_context()
            parts += [f"[{b['name']}] {b['text']}"
                      for b in core["blocks"]]
            pack = self.memory_brain.pack_context(query)
            parts += pack["index_lines"]
        except Exception:
            pass
        parts += [i["text"] for i in
                  self.memory.search(query, limit=3)]
        return "\n".join(parts)[:4000]

    def wiring_status(self) -> dict:
        return {
            "surface": self.surface_status,
            "operator": self.operator is not None,
            "windows_operator": True,
            "keyed_providers": self.router_adapter
            .keyed_providers(),
            "local_models": self.local_models,
            "cloud_configured": self.cloud_client is not None,
            "voice": self.voice_components["files"],
            "voice_ready": self.voice_components["ready"],
            "escalation_lane": "sanctioned CLI handoff",
            "agents": True, "repair": True,
            "kill_tripped": self.kill.tripped,
            "chrome_profile": self.chrome_profile_summary(),
            "chrome_bridge": self.chrome_bridge is not None,
            "task_view": (self.task_view.state.status()
                          if getattr(self, "task_view", None)
                          else None),
            "background": self.background.status(),
            "lanes": self.lanes.status_view(),
            "heartbeat": self.heartbeat.status(),
        }

    @staticmethod
    def is_personal_question(text: str) -> bool:
        """Delegates to conversation.answers (single source)."""
        from friday.conversation.answers import is_personal_question
        return is_personal_question(text)

    def _model_answer(self, text: str, *, prev=None,
                      correction: str = "",
                      previous_answer: str = "") -> str:
        messages, sensitivity, language = self._answer_messages(
            text, prev=prev, correction=correction,
            previous_answer=previous_answer)
        result = self.router_adapter.complete_text(
            role="answer", sensitivity=sensitivity,
            messages=messages, language=language)
        return result.text if getattr(result, "ok", False) else ""

    def _answer_messages(self, text: str, *, prev=None,
                         correction: str = "",
                         previous_answer: str = ""):
        from friday.conversation.answers import (
            build_answer_messages, is_personal_question)
        personal = is_personal_question(text) or bool(
            prev and is_personal_question(prev[0]))
        return build_answer_messages(
            text, prev=prev, correction=correction,
            previous_answer=previous_answer,
            memory_context=self.recall_context(text)
            if personal else "",
            assistant_name=getattr(
                getattr(self, "profile", None),
                "assistant_name", "JARVIS") or "JARVIS")

    def _answer_prompt(self, text: str):
        from friday.conversation.answers import build_answer_prompt
        from friday.conversation.parser import detect_language
        personal = self.is_personal_question(text)
        return build_answer_prompt(
            text, language=detect_language(text),
            memory_context=self.recall_context(text)
            if personal else "",
            assistant_name=getattr(
                getattr(self, "profile", None),
                "assistant_name", "JARVIS") or "JARVIS")

    def _model_answer_stream(self, text: str):
        messages, sensitivity, language = \
            self._answer_messages(text)
        yield from self.router_adapter.complete_text_stream(
            role="answer", sensitivity=sensitivity,
            messages=messages, language=language)

    def voice_answer_stream(self, text: str):
        """Deltas for general questions only; commands, confirms
        and consequential actions keep the exact sync path."""
        from friday.conversation.parser import parse
        if self.conversation.pending_view("voice") is not None:
            return None
        parsed = parse(text)
        if parsed.intent != "answer" or parsed.consequential \
                or parsed.needs or parsed.ambiguous:
            return None
        if parsed.slots.get("answer_intent") not in (
                "question", "explain", "general"):
            # Deterministic answers (time/arithmetic/medical)
            # stay sync and exact.
            if parsed.slots.get("answer_intent"):
                return None
        return self._model_answer_stream(text)

    def handle_command_text(self, text: str,
                            session: str = "voice") -> dict:
        """Sync command path shared by voice + API answer mode.

        Conversational layer first (schedule/toggles/approvals/
        memory/pause/kill/status...); general questions fall to
        the paste-key router. Voice transcripts and chat text
        behave identically.
        """
        def model_answer(question: str, *, prev=None,
                         correction: str = "",
                         previous_answer: str = "") -> str:
            return self._model_answer(
                question, prev=prev, correction=correction,
                previous_answer=previous_answer)

        result = self.conversation.handle(
            text, session=session, source="voice",
            model_answer=model_answer)
        if result.get("status") == "no_model":
            result = dict(result)
            keyed = []
            try:
                keyed = self.router_adapter.keyed_providers()
            except Exception:
                pass
            result["answer"] = (
                "Provider key(s) are saved ("
                + ", ".join(keyed)
                + ") but no model route is usable yet: the key "
                "test may be red (account verification pending) "
                "or privacy rules block this question from those "
                "providers. Run Test in Settings -> Model "
                "providers."
                if keyed else
                "No model provider is configured yet; paste a "
                "free key in Settings.")
        result.setdefault("routine", "")
        return result

    def setup_checklist(self) -> dict:
        """Fresh-install checklist: what is done, exact next step.

        No code editing anywhere: every todo names a panel action
        or a plain sentence to say. Saved key != green is explicit.
        """
        items = []
        named = bool(self.profile.user_name
                     and self.profile.user_name != "default")
        items.append({
            "id": "profile", "label": "Your profile",
            "done": bool(named and self.onboarded),
            "next": ("profile ready" if named and self.onboarded
                     else "finish the first-run wizard in the "
                          "panel (name, language, autonomy)")})
        keyed, green = [], []
        try:
            for prov in self.router_service.providers_view():
                key = prov.get("key") or {}
                if key.get("saved"):
                    keyed.append(prov["id"])
                if key.get("state") == "green":
                    green.append(prov["id"])
        except Exception:
            pass
        _route_notice = ""
        try:
            _route_notice = self.router_service.route_state(
                role="answer", sensitivity="public").get(
                    "notice", "")
        except Exception:
            pass
        items.append({
            "id": "model_key", "label": "Free model key",
            "done": bool(green),
            "next": (f"green route: {', '.join(green)}" if green
                     else ("key saved (" + ", ".join(keyed) +
                           ") but not green yet: press Test in "
                           "Settings -> Model providers; red means "
                           "account verification/quota, not a "
                           "broken install" if keyed else
                           "paste a free NVIDIA or OpenRouter key "
                           "in Settings -> Model providers, then "
                           "press Test (saved is not green)"))
                    + ((" " + _route_notice)
                       if _route_notice and
                       set(keyed) <= {"openrouter"} else "")})
        chrome = self.chrome_profile_summary()
        # Done means a real profile was actually discovered, not
        # merely that the default mode is "primary": on a machine
        # with no Chrome the checklist said Done (Stream A panel
        # screenshot on the VM).
        chrome_done = False
        chrome_next = ("install Google Chrome and open it once, "
                       "then pick your primary profile in "
                       "Settings -> Chrome profile. Never "
                       "Chromium.")
        if chrome.get("mode") in ("primary", "selected"):
            try:
                view = self.chrome_profile_view()
                chrome_done = bool(view.get("profiles")) and \
                    bool(view.get("chrome_executable_found"))
            except Exception:
                chrome_done = False
            if chrome_done:
                chrome_next = (chrome.get("label", "") +
                               "; allow remote debugging at "
                               "chrome://inspect/"
                               "#remote-debugging for "
                               "auto-connect. Never Chromium.")
        items.append({
            "id": "chrome", "label": "Real Chrome profile",
            "done": chrome_done,
            "next": chrome_next})
        voice_ready = bool(getattr(self, "voice_components", {})
                           .get("ready"))
        items.append({
            "id": "voice", "label": "Voice (optional)",
            "done": voice_ready,
            "next": ("voice ready" if voice_ready else
                     "optional: open Voice in the panel and "
                     "download the voice models when prompted; "
                     "chat works without it")})
        items.append({
            "id": "credentials", "label": "Sign-ins (optional)",
            "done": bool(self.broker.handles()),
            "next": ("saved logins present (values never shown)"
                     if self.broker.handles() else
                     "optional: stay signed in in your real "
                     "Chrome (preferred), or add logins once in "
                     "Settings -> Credentials; never paste "
                     "passwords in chat")})
        return {"items": items,
                "ready": all(i["done"] for i in items[:3]),
                "degraded_notices": list(getattr(
                    self, "degraded_notices", []))}

    def briefing(self) -> dict:
        """Morning briefing composed from local state only.

        Profile timezone (Asia/Kolkata default) governs the date
        and "due today" counts; the listed jobs are exactly the
        counted ones (tough A4/A13). No invented mail/calendar.
        """
        from datetime import datetime as _dt
        from friday.conversation.parser import (
            profile_timezone, tzinfo_for)
        tz_name = profile_timezone(self.profile)
        tz = tzinfo_for(tz_name)
        self.scheduler.timezone_name = tz_name
        now = _dt.now(tz)
        jobs = self.scheduler.list()
        today = sorted(
            (j for j in jobs if j.next_run and
             _dt.fromtimestamp(j.next_run, tz).date() == now.date()),
            key=lambda j: j.next_run)
        upcoming = sorted((j for j in jobs if j.next_run),
                          key=lambda j: j.next_run)[:5]
        unread = self.scheduler.notifications(unread_only=True)
        approvals = [a for a in self.approvals.values()
                     if a.status == "pending"]
        active = [t for t in self.tasks.values() if t.status in
                  ("queued", "running", "waiting_approval")]
        queue = self.cloud_queue.status_view()
        daemon = self.daemon.status() if getattr(
            self, "daemon", None) is not None else {}
        lines = [f"Briefing -- {now.strftime('%a %d %b, %I:%M %p')} "
                 f"({tz_name})."]
        lines.append(
            f"Scheduled: {len(today)} job(s) due today, "
            f"{len(jobs)} active total.")
        for j in today:
            lines.append(
                f"- {j.goal} at "
                f"{_dt.fromtimestamp(j.next_run, tz).strftime('%a %I:%M %p')}")
        # Same-time conflicts are called out, not listed silently.
        _seen = {}
        for j in jobs:
            if j.next_run:
                _seen.setdefault(int(j.next_run // 60), []).append(j)
        for group in _seen.values():
            if len(group) > 1:
                lines.append(
                    "Conflict: same time par "
                    + ", ".join(f"'{j.goal}'" for j in group) + ".")
        later = [j for j in upcoming if j not in today]
        if later:
            lines.append("Next up: " + "; ".join(
                f"{j.goal} ({_dt.fromtimestamp(j.next_run, tz).strftime('%a %I:%M %p')})"
                for j in later[:3]) + ".")
        lines.append(f"Notifications: {len(unread)} unread.")
        for n in unread[:3]:
            lines.append(f"- {n['title']}")
        _qcounts = queue.get("counts", {}) or {}
        _qtext = ", ".join(f"{k} {v}" for k, v in _qcounts.items()
                           if v) or "empty"
        lines.append(
            f"Approvals pending: {len(approvals)}. "
            f"Active tasks: {len(active)}"
            + (" (yeh laptop surface par chalenge)" if active
               and self.operator is None else "")
            + f". Offline queue: {_qtext}.")
        lines.append(
            f"Daemon: {daemon.get('state', 'unknown')}; "
            f"models ready: "
            f"{', '.join(self.router_adapter.keyed_providers()) or 'none yet'}.")
        if self.operator is None:
            lines.append(
                "Mail/calendar are not in this briefing: no "
                "desktop surface on this machine yet (PC lane).")
        return {"text": "\n".join(lines),
                "timezone": tz_name,
                "jobs_today": len(today), "jobs_active": len(jobs),
                "unread_notifications": len(unread),
                "pending_approvals": len(approvals),
                "active_tasks": len(active),
                "queue": queue.get("counts", {}),
                "daemon_state": daemon.get("state", "unknown"),
                "surface_attached": self.operator is not None}

    def _run_job(self, job: Job) -> dict:
        """Scheduled work through the governed operator path."""
        from friday.overlay.wiring import scheduler_job_tracked
        return scheduler_job_tracked(
            self.progress, self.cursor, job, self._run_job_inner)

    def _run_job_inner(self, job: Job) -> dict:
        if self.kill.tripped:
            return {"status": "killed",
                    "detail": "kill switch tripped"}
        if "briefing" in job.goal.lower():
            return {"status": "done",
                    "detail": self.briefing()["text"]}
        from friday.human.fast_steps import handler_for, steps_for
        fast = self.fastpath.route(job.goal)
        if fast.handled:
            answer = handler_for(fast.routine)
            if answer:
                return {"status": "done", "detail": answer}
            mapped = steps_for(fast.routine, fast.args)
            if mapped and self.operator is not None:
                toggle, steps = mapped
                result = self.operator.run(
                    job.goal, toggle, steps, lane="background",
                    task_id=self._scheduled_task_id(job))
                self.memory.add_event(
                    f"Scheduled: {job.goal} -> {result.status}",
                    kind="scheduled")
                return {"status": result.status,
                        "detail": result.detail}
            if mapped:
                return {"status": "queued",
                        "detail": self.surface_status}
        plan = self.planner.plan_sync(job.goal)
        if self.operator is not None and plan.steps:
            result = self.operator.run(
                job.goal, plan.toggle, plan.steps, lane="background",
                task_id=self._scheduled_task_id(job))
            self.memory.add_event(
                f"Scheduled: {job.goal} -> {result.status}",
                kind="scheduled")
            return {"status": result.status, "detail": result.detail}
        return {"status": "queued",
                "detail": plan.rationale or
                "no surface attached on this machine yet"}

    def _scheduled_task_id(self, job) -> str:
        """Progress card created by scheduler_job_tracked for this
        job, so operator steps land on the same card."""
        from friday.overlay.wiring import current_task_id
        return current_task_id()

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
            "degraded_notices": list(
                getattr(self, "degraded_notices", [])),
            "chrome_profile": self.chrome_profile_summary(),
        }

    def chrome_profile_summary(self) -> dict:
        """Settings-derived label only (no discovery I/O)."""
        settings = self.profile.settings or {}
        mode = str(settings.get("browser.chrome_profile_mode")
                   or "primary")
        if mode == "dedicated_fallback" and settings.get(
                "browser.allow_dedicated_fallback"):
            from friday.actions.chrome_profiles import DEDICATED_LABEL
            return {"mode": mode, "label": DEDICATED_LABEL,
                    "is_dedicated_fallback": True,
                    "explicit_fallback": True,
                    "never_chromium": True}
        name = str(settings.get("browser.chrome_profile_name") or "")
        directory = str(
            settings.get("browser.chrome_profile_directory") or "")
        if mode == "selected" and (name or directory):
            label = (f"Real Chrome profile: {name or directory} "
                     f"[{directory}] (selected)" if directory
                     else f"Real Chrome profile: {name} (selected)")
        elif mode == "primary" or not mode:
            mode = "primary"
            label = "Primary real Chrome profile"
        else:
            # Corrupt/unconfirmed settings must not masquerade as
            # primary (dedicated without opt-in, unknown mode, or
            # selected with nothing saved).
            return {"mode": "unresolved",
                    "label": f"Chrome profile selection unresolved "
                             f"(saved mode {mode!r}); pick your "
                             "primary profile in Settings",
                    "is_dedicated_fallback": False,
                    "explicit_fallback": False,
                    "profile_directory": directory or None,
                    "display_name": name or None,
                    "never_chromium": True}
        return {"mode": mode, "label": label,
                "is_dedicated_fallback": False,
                "explicit_fallback": False,
                "profile_directory": directory or None,
                "display_name": name or None,
                "never_chromium": True}

    def chrome_profile_view(self) -> dict:
        """Discovered real Chrome profiles (emails masked) plus the
        current selection and the explicit dedicated option."""
        from friday.actions.chrome_profiles import (
            DEDICATED_LABEL, ChromeProfileError,
            default_user_data_dir, devtools_active_port,
            discover_profiles, find_chrome_executable,
            selection_from_settings)
        udd = default_user_data_dir()
        profiles = discover_profiles(udd) if udd else []
        try:
            selection = selection_from_settings(
                self.profile.settings or {}, user_data_dir=udd,
                profiles=profiles)
            selection_view = selection.to_dict()
            selection_error = ""
        except ChromeProfileError as exc:
            selection_view = self.chrome_profile_summary()
            selection_error = str(exc)
        auto = devtools_active_port(udd) if udd else None
        return {
            "selection": selection_view,
            "selection_error": selection_error,
            "profiles": [prof.to_dict() for prof in profiles],
            "primary_option": {
                "mode": "primary",
                "label": "Primary real Chrome profile"
                         + (f": {profiles[0].label}"
                            if profiles else
                            " (not discovered yet)"),
            },
            "dedicated_option": {
                "mode": "dedicated_fallback",
                "label": DEDICATED_LABEL,
                "explicit_fallback": True,
                "requires_explicit_confirmation": True,
            },
            "chrome_executable_found":
                find_chrome_executable() is not None,
            "autoconnect": {
                "available": auto is not None,
                "endpoint": auto["endpoint"] if auto else None,
                "hint": "Allow remote debugging at "
                        "chrome://inspect/#remote-debugging in "
                        "your real Chrome for auto-connect.",
            },
            "never_chromium": True,
            "notice": "JARVIS uses your real Google Chrome and "
                      "real profile. It never launches Chromium; "
                      "the dedicated JARVIS profile is an "
                      "explicit, labelled fallback only.",
        }

    def set_chrome_profile(self, mode: str,
                           selection_text: str = "",
                           *, explicit_fallback: bool = False
                           ) -> dict:
        """Validate + persist a Chrome profile selection to
        profile.toml. Raises ValueError on refusal (nothing saved)."""
        from friday.actions.chrome_profiles import (
            ChromeProfileError, apply_selection_to_settings,
            default_user_data_dir, discover_profiles, make_selection)
        udd = default_user_data_dir()
        profiles = discover_profiles(udd) if udd else []
        try:
            selection = make_selection(
                mode, selection_text,
                explicit_fallback=explicit_fallback,
                user_data_dir=udd, profiles=profiles)
        except ChromeProfileError as exc:
            raise ValueError(str(exc)) from exc
        settings = dict(self.profile.settings or {})
        apply_selection_to_settings(settings, selection)
        self.profile.settings = settings
        self.save()
        try:
            self.memory.add_event(
                f"Chrome profile selection: {selection.label}",
                kind="settings")
        except Exception:
            pass
        return self.chrome_profile_view()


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


class ChromeProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # primary | selected | dedicated_fallback
    mode: str = Field(min_length=1, max_length=40)
    selection: str = Field(default="", max_length=200)
    profile_directory: str = Field(default="", max_length=200)
    explicit_fallback: bool = False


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


class ConversationSubmit(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    session: str = Field(default="chat", max_length=64)
    source: str = Field(default="chat", max_length=32)


class TerminalRun(BaseModel):
    command: str = Field(min_length=1, max_length=2000)
    approved: bool = False
    timeout_s: float = Field(default=60.0, gt=0, le=600)


class OrbUpdate(BaseModel):
    state: str


class OverlaySettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: Optional[bool] = None
    show_labels: Optional[bool] = None
    show_trail: Optional[bool] = None
    show_highlight: Optional[bool] = None
    reduced_motion: Optional[bool] = None
    capture_excluded: Optional[bool] = None
    fps: Optional[int] = None
    idle_hide_s: Optional[float] = None
    max_arrival_wait_ms: Optional[float] = None
    fast_routines: Optional[bool] = None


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
    weekday: Optional[int] = None


class JobUpdate(BaseModel):
    goal: Optional[str] = None
    toggle: Optional[str] = None
    kind: Optional[str] = None
    run_at: Optional[float] = None
    interval_seconds: Optional[int] = None
    daily_time: Optional[str] = None
    watch_path: Optional[str] = None
    missed_policy: Optional[str] = None
    weekday: Optional[int] = None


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


class MemoryImportImport(MemoryImportPreview):
    model_config = ConfigDict(extra="forbid")
    consent: bool = False       # explicit; no consent, no write


class CandidateReview(BaseModel):
    decision: str                    # approve | reject


class BrainRecall(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    token_budget: int = Field(default=1200, ge=1, le=100000)
    person_id: str = ""
    thread: str = ""


class CredentialCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    service: str = Field(min_length=1, max_length=120)
    username: str = Field(min_length=1, max_length=200)
    origin: str = Field(default="", max_length=300)
    label: str = Field(default="", max_length=120)
    kind: str = Field(default="", max_length=20)
    # Any, validated in-route: a pydantic length error would echo
    # the full secret value in the 422 body.
    secret: Any = None


class CredentialRotate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    secret: Any = None  # validated in-route, never echoed


class SignInRun(BaseModel):
    model_config = ConfigDict(extra="forbid")
    service: str = Field(min_length=1, max_length=120)
    username: str = Field(default="", max_length=200)
    approved: bool = False
    background: bool = True


class CredentialInject(BaseModel):
    model_config = ConfigDict(extra="forbid")
    toggle: str = "browser"
    element: str = ""


class ProfileSwitch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)


class ProfileImport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(min_length=1, max_length=200000)
    overwrite: bool = False


class VoiceSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    voice: str = Field(default="", max_length=60)
    speed: float = Field(default=0.95, ge=0.5, le=2.0)
    volume: float = Field(default=1.0, ge=0.0, le=1.0)


class VoicePreview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    voice: str = Field(default="", max_length=60)
    speed: float = Field(default=0.95, ge=0.5, le=2.0)
    volume: float = Field(default=1.0, ge=0.0, le=1.0)
    text: str = Field(default="Hi, I am Jarvis. This is my normal voice.",
                      max_length=300)


class VoiceDownload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    consent: bool = False
    allow_unverified: bool = False
    model_id: str = ""


class EscalationRun(BaseModel):
    model_config = ConfigDict(extra="forbid")
    goal: str = Field(min_length=1, max_length=4000)
    kind: str = "general"
    difficulty: int = 80
    sensitivity: str = "public"
    confirm_personal: bool = False


class RepairPropose(BaseModel):
    model_config = ConfigDict(extra="forbid")
    error_text: str = Field(min_length=1, max_length=8000)
    # Optional patch: {relative path: full new content or null
    # to delete}. Without files this is diagnosis-only.
    files: Optional[Dict[str, Optional[str]]] = None
    rationale: str = Field(default="", max_length=2000)


class CloudSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    queue_url: str = ""
    device_id: str = ""
    secret: str = ""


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



def _decide_approval(panel: PanelState, ctx, approval_id: str,
                     decision: str, cap=None) -> dict:
    """One approval-decide path for panel clicks and conversation."""
    approval = panel.approvals.get(approval_id)
    if approval is None or approval.status != "pending":
        raise HTTPException(404, "no such pending approval")
    if approval.expires_at and approval.expires_at < time.time():
        approval.status = "expired"
        panel.persist_inbox()
        raise HTTPException(410, "approval expired; ask again")
    from friday.mechanisms import exact_approval_binding
    expected = exact_approval_binding(
        approval.action, approval.amount, approval.detail)
    task = panel.tasks.get(approval.task_id) \
        if approval.task_id else None
    if approval.binding and approval.binding != expected:
        raise HTTPException(
            409, "approval binding mismatch: action changed since "
                 "approval was created; refusing")
    if task is not None and approval.action.startswith("task:") \
            and task.goal != approval.detail:
        raise HTTPException(
            409, "task goal changed since approval was created; "
                 "refusing to execute mutated goal")
    if approval.action.startswith("repair:") and \
            decision == "always":
        # Self-repair promotion is exact + once-only, never a
        # standing rule.
        raise HTTPException(
            422, "self-repair approval is once-only; "
                 "no standing rule")
    if decision == "deny":
        approval.status = "denied"
        if approval.action.startswith("repair:"):
            panel._repair_pending.pop(approval_id, None)
    elif decision == "once":
        approval.status = "approved"
    elif decision == "always":
        use_cap = cap if cap is not None else approval.amount
        try:
            panel.gate.approve_once(
                approval.toggle, approval.action,
                always=True, cap=use_cap)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        approval.status = "always"
        panel.save()
    else:
        raise HTTPException(422, "decision must be once|always|deny")
    if not any(a.status == "pending" for a in panel.approvals.values()):
        panel.orb_state = OrbState.IDLE
    terminal_result = None
    repair_result = None
    if decision == "once" and \
            approval.action.startswith("repair:"):
        pending = panel._repair_pending.pop(approval_id, None)
        if pending is None:
            raise HTTPException(
                409, "repair proposal no longer held (restart?); "
                     "propose it again")
        if panel.kill.tripped:
            raise HTTPException(409, "kill switch is tripped")
        patch_hash = approval.action[len("repair:"):]
        if pending["proposal"].patch_hash != patch_hash:
            raise HTTPException(
                409, "repair patch changed since approval was "
                     "created; refusing")
        panel._repair_approved_hashes.add(patch_hash)
        try:
            outcome = panel.repair.repair(
                pending["error_text"], pending["proposal"])
            repair_result = outcome.to_dict()
        finally:
            panel._repair_approved_hashes.discard(patch_hash)
    if decision in ("once", "always") and \
            approval.action.startswith("terminal:"):
        command = approval.action[len("terminal:"):]
        from friday.overlay.wiring import run_terminal_tracked
        from friday.terminal.runner import parse_command_string
        try:
            argv = parse_command_string(command)
        except ValueError:
            argv = [command]
        result = run_terminal_tracked(
            panel.progress, panel.cursor, panel.terminal, argv,
            approved=True)
        terminal_result = result.to_dict()
    task_view = None
    if approval.task_id and approval.task_id in panel.tasks:
        task = panel.tasks[approval.task_id]
        if decision == "deny":
            task.status = "denied"
            task.result = "approval denied"
            panel.progress.approval_decided(task.id, approved=False)
        elif not panel.kill.tripped:
            panel.progress.approval_decided(task.id, approved=True)
            _execute_task(panel, ctx, task)
        task_view = task.to_dict()
    panel.persist_inbox()
    return {"approval": approval.to_dict(), "task": task_view,
            "terminal_result": terminal_result,
            "repair_result": repair_result,
            "standing_rules": [r.to_dict()
                               for r in panel.profile.standing_rules]}


def build_router(ctx, auth) -> APIRouter:
    router = APIRouter(prefix="/api/panel", tags=["panel"])
    panel: PanelState = ctx.panel
    panel._ctx = ctx

    @router.get("/profile", dependencies=[Depends(auth)])
    async def get_profile() -> dict:
        return panel.profile_view()

    @router.get("/setup", dependencies=[Depends(auth)])
    async def get_setup() -> dict:
        return {"setup": panel.setup_checklist()}

    @router.get("/doctor", dependencies=[Depends(auth)])
    async def get_doctor() -> dict:
        # Hashing model files + Chrome discovery are blocking;
        # keep them off the event loop.
        from starlette.concurrency import run_in_threadpool
        return {"doctor": await run_in_threadpool(
            panel.doctor_view)}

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
        if candidate.user_name != panel.profile.user_name:
            panel.broker.migrate_profile_name(
                panel.profile.user_name, candidate.user_name)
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
        view = panel.profile_view()
        if toggle == "voice_listening":
            view["voice_loop"] = panel.sync_voice_loop()
        return view

    @router.post("/preset", dependencies=[Depends(auth)])
    async def set_preset(update: PresetUpdate) -> dict:
        try:
            panel.profile.apply_preset(update.preset)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        panel.save()
        view = panel.profile_view()
        view["voice_loop"] = panel.sync_voice_loop()
        return view

    @router.get("/chrome-profiles", dependencies=[Depends(auth)])
    async def chrome_profiles() -> dict:
        return panel.chrome_profile_view()

    @router.post("/chrome-profile", dependencies=[Depends(auth)])
    async def set_chrome_profile(
            update: ChromeProfileUpdate) -> dict:
        try:
            return panel.set_chrome_profile(
                update.mode,
                update.selection or update.profile_directory,
                explicit_fallback=update.explicit_fallback)
        except ValueError as exc:
            raise HTTPException(422, str(exc))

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
        from friday.mechanisms import exact_approval_binding
        approval = Approval(
            uuid.uuid4().hex[:12], req.toggle, req.action,
            req.detail, req.amount,
            binding=exact_approval_binding(
                req.action, req.amount, req.detail))
        panel.approvals[approval.id] = approval
        panel.orb_state = OrbState.WAITING
        panel.persist_inbox()
        return {"decision": decision.to_dict(),
                "approval": approval.to_dict()}

    @router.post("/approvals/{approval_id}/decide",
                 dependencies=[Depends(auth)])
    async def decide_approval(approval_id: str,
                              req: ApprovalDecide) -> dict:
        return _decide_approval(panel, ctx, approval_id,
                                req.decision, cap=req.cap)

    # -- credentials: handles only, never values -------------------------
    @router.get("/credentials", dependencies=[Depends(auth)])
    async def credential_status() -> dict:
        from friday.profile.credentials import (
            CredentialBackendUnavailable)
        from friday.signin import SERVICES
        handles = []
        for h in panel.broker.handles():
            if h.kind != "password":
                continue  # provider/cloud keys live elsewhere
            row = h.to_dict()
            try:
                row["present"] = panel.broker.presence(h)
            except CredentialBackendUnavailable:
                row["present"] = None  # keychain unavailable (setup)
            row["locked_seconds"] = int(panel.broker.locked_seconds(h))
            handles.append(row)
        return {
            "handles": handles,
            "audit": [e.to_dict() for e in panel.broker.audit[-50:]],
            "services": [
                {"id": spec.id, "toggle": spec.toggle,
                 "origin": spec.hosts[0],
                 "origins": [f"https://{h}" for h in spec.hosts],
                 "username_hint": spec.username_hint}
                for spec in SERVICES.values()],
            "profile": panel.broker.profile_slug,
            "note": "values are write-only in the OS keychain "
                    "(Windows Credential Manager); handles only here",
        }

    # -- commands & operator tasks ---------------------------------------
    @router.get("/capabilities", dependencies=[Depends(auth)])
    async def capabilities() -> dict:
        from friday.self_awareness import capability_registry
        return {"capabilities": capability_registry(
            panel.profile,
            router_providers=panel.router_service.providers_view(),
            surface_attached=panel.operator is not None,
            wiring=panel.wiring_status()),
            "wiring": panel.wiring_status()}

    @router.post("/command", dependencies=[Depends(auth)])
    async def submit_command(req: CommandSubmit) -> dict:
        # Threadpool: operator/model work in the sync body must
        # not block the event loop (kill/pause stay reachable).
        from starlette.concurrency import run_in_threadpool
        return await run_in_threadpool(_submit_command_sync, req)

    def _submit_command_sync(req: CommandSubmit) -> dict:
        text = req.text.strip()
        if not text:
            raise HTTPException(422, "command must not be empty")
        from friday.conversation.parser import parse as _parse_cmd
        _parsed = _parse_cmd(text)
        # Answer intents (negation, gibberish, identity, clarify)
        # must never fall through to the operator queue.
        _conversational = _parsed.intent != "operator_task" \
            or _parsed.consequential or bool(_parsed.needs)
        if panel.kill.tripped and not _conversational:
            raise HTTPException(
                409, "kill switch is tripped; reset it to continue")
        if _conversational:
            result = panel.conversation.handle(
                text, session="chat", source="chat")
            if result.get("status") == "killed" and \
                    _parsed.intent not in (
                        "kill", "kill_reset", "status", "pause",
                        "resume"):
                raise HTTPException(
                    409, "kill switch is tripped; reset it to "
                         "continue")
            return result
        if panel.paused and _parsed.intent == "operator_task":
            return panel.conversation.handle(
                text, session="chat", source="chat")
        from friday.self_awareness import decide
        decision = decide(
            text, profile=panel.profile, memory=panel.memory,
            router_providers=panel.router_service.providers_view(),
            surface_attached=panel.operator is not None)
        from friday.secrets_text import redact as _redact_cmd
        panel.memory.add_event(f"Command: {_redact_cmd(text)}",
                               kind="command", source="user")
        if decision.mode == "answer":
            panel.orb_state = OrbState.IDLE
            answer = decision.answer
            if not answer:
                # General question: model if configured, else honest.
                answer = ("I can answer that with a model, but no "
                          "provider key is saved yet. Paste one in "
                          "Settings -> Model providers, or ask me "
                          "what I can do.")
                answer = panel.handle_command_text(text)["answer"]
            return {"path": "answer", "mode": "answer",
                    "intent": decision.intent, "answer": answer,
                    "routine": "", "args": {}, "task": None}
        fast = panel.fastpath.route(text)
        if fast.handled:
            from friday.human.fast_steps import handler_for, steps_for
            answer = handler_for(fast.routine)
            if answer:
                return {"path": "answer", "answer": answer,
                        "routine": fast.routine, "args": fast.args,
                        "task": None}
            mapped = steps_for(fast.routine, fast.args)
            if mapped is None:
                task = _submit_task(panel, ctx, text)
                return {"path": "operator", "routine": fast.routine,
                        "args": fast.args, "task": task.to_dict(),
                        "detail": "routine falls through to "
                                  "planner; no fake success"}
            toggle, steps = mapped
            decision = panel.gate.check(toggle, f"fast:{text}")
            if not decision.allowed and decision.needs_approval:
                task = _submit_task(panel, ctx, text, toggle=toggle)
                return {"path": "fast", "routine": fast.routine,
                        "args": fast.args, "task": task.to_dict(),
                        "status": "waiting_approval"}
            if not decision.allowed:
                return {"path": "fast", "routine": fast.routine,
                        "args": fast.args, "task": None,
                        "status": "denied",
                        "detail": decision.reason}
            panel.orb_state = OrbState.ACTING
            if panel.operator is not None:
                lane = panel.lanes.route(
                    steps[0].action).lane
                result = panel.operator.run(
                    text, toggle, steps,
                    lane=lane if lane in ("foreground", "background")
                    else "foreground")
                return {"path": "fast", "routine": fast.routine,
                        "args": fast.args, "task": None,
                        "status": result.status, "lane": lane,
                        "operator": result.to_dict()}
            return {"path": "fast", "routine": fast.routine,
                    "args": fast.args, "task": None,
                    "status": "queued",
                    "detail": panel.surface_status}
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

    @router.get("/tasks", dependencies=[Depends(auth)])
    async def list_tasks() -> dict:
        return {"tasks": [t.to_dict() for t in
                          panel.tasks.values()]}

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
        return {"status": result.status, "operator": result.to_dict(),
                "progress": panel.progress.snapshot()}

    @router.get("/routines", dependencies=[Depends(auth)])
    async def list_routines() -> dict:
        return {"routines": [r.to_dict() for r in panel.routines.list()]}

    @router.post("/kill", dependencies=[Depends(auth)])
    async def kill_switch() -> dict:
        panel.kill.trip()
        panel.orb_state = OrbState.ERROR
        for task in panel.tasks.values():
            if task.status in ("queued", "running",
                               "waiting_approval"):
                task.status = "killed"
                task.result = "kill switch tripped"
                panel.task_ledger.record(task.id, "killed")
                panel.progress.task_error(
                    task.id, error="kill switch tripped",
                    state="killed")
        panel.cursor.hide(phase="error")
        panel.voice_loop.stop()
        return {"killed": True}

    @router.post("/kill/reset", dependencies=[Depends(auth)])
    async def kill_reset() -> dict:
        panel.kill.reset()
        panel.orb_state = OrbState.IDLE
        return {"killed": False}

    @router.get("/orb", dependencies=[Depends(auth)])
    async def get_orb() -> dict:
        return {"state": panel.orb_state.value,
                "voice": panel.voice.status(),
                "daemon": panel.daemon.orb_status()}

    @router.post("/orb", dependencies=[Depends(auth)])
    async def set_orb(update: OrbUpdate) -> dict:
        try:
            panel.orb_state = OrbState(update.state)
        except ValueError:
            raise HTTPException(422, f"unknown orb state: {update.state}")
        return {"state": panel.orb_state.value}


    # -- virtual cursor + task progress overlay -------------------------
    @router.get("/progress", dependencies=[Depends(auth)])
    async def get_progress() -> dict:
        return panel.progress.snapshot()

    @router.get("/progress/events", dependencies=[Depends(auth)])
    async def get_progress_events(since: int = 0) -> dict:
        return panel.progress.events_since(max(0, since))

    @router.get("/progress/stream", dependencies=[Depends(auth)])
    async def progress_stream(since: int = 0,
                              max_seconds: float = 25.0):
        """SSE replay + live tail.  Panel polls instead (EventSource
        cannot send the API-key header); Tauri/native clients with
        headers can stream."""
        import asyncio as _asyncio
        import json as _json
        from fastapi.responses import StreamingResponse

        async def gen():
            cursor_seq = max(0, since)
            deadline = time.time() + max(0.1, min(120.0, max_seconds))
            yield "event: snapshot\ndata: " + _json.dumps(
                panel.progress.snapshot()) + "\n\n"
            while time.time() < deadline:
                batch = panel.progress.events_since(cursor_seq)
                for event in batch["events"]:
                    cursor_seq = event["seq"]
                    yield "data: " + _json.dumps(event) + "\n\n"
                if batch["gap"]:
                    yield "event: snapshot\ndata: " + _json.dumps(
                        panel.progress.snapshot()) + "\n\n"
                yield ": heartbeat\n\n"
                await _asyncio.sleep(0.5)

        return StreamingResponse(
            gen(), media_type="text/event-stream",
            headers={"Cache-Control": "no-store",
                     "X-Accel-Buffering": "no"})

    @router.get("/progress/{task_id}", dependencies=[Depends(auth)])
    async def get_progress_task(task_id: str) -> dict:
        task = panel.progress.get(task_id)
        if task is None:
            raise HTTPException(404, "no such progress task")
        return {"task": task}

    @router.post("/progress/{task_id}/cancel",
                 dependencies=[Depends(auth)])
    async def cancel_progress_task(task_id: str) -> dict:
        if panel.progress.get(task_id) is None:
            raise HTTPException(404, "no such progress task")
        ok = panel.progress.request_cancel(task_id)
        return {"cancel_requested": ok,
                "task": panel.progress.get(task_id)}

    @router.post("/progress/{task_id}/pause",
                 dependencies=[Depends(auth)])
    async def pause_progress_task(task_id: str) -> dict:
        if panel.progress.get(task_id) is None:
            raise HTTPException(404, "no such progress task")
        ok = panel.progress.request_pause(task_id)
        return {"pause_requested": ok,
                "task": panel.progress.get(task_id)}

    @router.post("/progress/{task_id}/resume",
                 dependencies=[Depends(auth)])
    async def resume_progress_task(task_id: str) -> dict:
        if panel.progress.get(task_id) is None:
            raise HTTPException(404, "no such progress task")
        ok = panel.progress.request_resume(task_id)
        return {"resumed": ok, "task": panel.progress.get(task_id)}

    @router.get("/overlay", dependencies=[Depends(auth)])
    async def get_overlay() -> dict:
        return {"cursor": panel.cursor.status(),
                "service": panel.overlay.status(),
                "progress": panel.progress.snapshot()}

    @router.put("/overlay/settings", dependencies=[Depends(auth)])
    async def put_overlay_settings(
            update: OverlaySettingsUpdate) -> dict:
        from friday.overlay import OverlaySettings
        merged = dict(panel.cursor.settings.to_dict())
        for key, value in update.model_dump().items():
            if value is not None:
                merged[key] = value
        panel.cursor.settings = OverlaySettings.from_dict(merged)
        if not panel.cursor.settings.enabled:
            panel.cursor.hide()
        settings = dict(panel.profile.settings or {})
        settings["overlay"] = panel.cursor.settings.to_dict()
        panel.profile.settings = settings
        try:
            panel.save()
        except Exception:
            pass
        panel.overlay.wake()
        return {"settings": panel.cursor.settings.to_dict()}

    @router.post("/overlay/demo", dependencies=[Depends(auth)])
    async def overlay_demo() -> dict:
        """Safe visual demo: cursor travels to labelled points on
        the primary monitor and pulses.  Clicks nothing, types
        nothing, touches no surface."""
        if panel.kill.tripped:
            raise HTTPException(409, "kill switch is tripped")
        task_id = _run_overlay_demo(panel)
        return {"task_id": task_id,
                "detail": "demo running: pointing only, "
                          "no clicks or typing"}

    # -- brain: planner, scheduler, memory (slice 4) ---------------------
    @router.post("/brain/plan", dependencies=[Depends(auth)])
    async def brain_plan(req: CommandSubmit) -> dict:
        context = panel.recall_context(req.text)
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
        if panel.kill.tripped:
            raise HTTPException(409, "kill switch is tripped")
        decision = panel.windows_operator.planner.route(req.text)
        if decision is None:
            task = _submit_task(panel, ctx, req.text)
            return {"route": None, "task": task.to_dict(),
                    "detail": "no matrix entry; planner task"}
        if decision.route in ("denied", "ask", "human_lane"):
            return {"route": decision.to_dict(),
                    "executed": False, "detail": decision.reason}
        from friday.windows.probes import Rung
        attempts = _windows_attempts(panel, req.text, decision)
        foreground_before = None
        try:
            from friday.windows.win32 import Win32Adapter
            foreground_before = Win32Adapter().foreground_hwnd()
        except Exception:
            foreground_before = None

        def foreground_after():
            from friday.windows.win32 import Win32Adapter
            return Win32Adapter().foreground_hwnd()
        result = panel.windows_operator.run(
            req.text, attempts,
            foreground_before=foreground_before,
            foreground_after=foreground_after
            if foreground_before is not None else None)
        return {"route": decision.to_dict(), "executed": True,
                "result": result.to_dict()}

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
                missed_policy=req.missed_policy, weekday=req.weekday))
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return {"job": job.to_dict()}

    @router.put("/jobs/{job_id}", dependencies=[Depends(auth)])
    @router.patch("/jobs/{job_id}", dependencies=[Depends(auth)])
    async def update_job(job_id: str, req: JobUpdate) -> dict:
        try:
            job = panel.scheduler.update(
                job_id, **req.model_dump(exclude_none=True))
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        if job is None:
            raise HTTPException(404, "no such active job")
        return {"job": job.to_dict()}

    @router.delete("/jobs/{job_id}", dependencies=[Depends(auth)])
    async def cancel_job(job_id: str) -> dict:
        if not panel.scheduler.cancel(job_id):
            raise HTTPException(404, "no such active job")
        return {"cancelled": job_id}

    @router.post("/jobs/run-due", dependencies=[Depends(auth)])
    async def run_due_jobs() -> dict:
        if panel.paused or panel.kill.tripped:
            return {"results": [], "detail":
                    "paused/killed: scheduled work held"}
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
        from friday.secrets_text import contains_secret
        if contains_secret(req.text):
            raise HTTPException(
                422, "secret values are never stored in memory; "
                     "use the credential broker")
        if req.kind == "fact":
            ref = panel.memory.add_fact(req.text, source=req.source)
            brain = panel.memory_brain.remember(
                req.text, tier="semantic", domain="personal",
                source=req.source if req.source in (
                    "user", "manual", "import", "export") else "user",
                provenance="panel memory (unified)")
            return {"id": ref, "duplicate": ref is None,
                    "brain": brain}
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
        sync = panel.cloud_client.sync()
        claimed = []
        for queued in panel.cloud_queue.claim_ready_gui(allow_local=False):
            try:
                task = _submit_task(panel, ctx, queued.goal)
            except Exception as exc:
                panel.cloud_queue.fail(queued.idempotency_key,
                                       str(exc))
                continue
            claimed.append(task.to_dict())
            if task.status in ("denied", "killed", "error"):
                panel.cloud_queue.fail(
                    queued.idempotency_key,
                    task.result or task.status)
            elif task.status == "waiting_approval":
                # Lease will reclaim if approval never comes.
                pass
            else:
                panel.cloud_queue.complete(
                    queued.idempotency_key,
                    {"task_id": task.id, "status": task.status,
                     "result": task.result})
        return {"sync": sync, "claimed_gui_tasks": claimed}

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

        def _view():
            view = manifest_view()
            for item, spec in zip(view["models"], MANIFEST):
                # verified: hashing catches same-size corruption
                state = downloader.state(spec, verify=True)
                item["installed"] = state["installed"]
                item["state"] = state["status"]
                item["partial_bytes"] = state["partial_bytes"]
                item["percent"] = state["percent"]
                item["resumable"] = state["resumable"]
            return view
        from starlette.concurrency import run_in_threadpool
        return {"onboarding": await run_in_threadpool(_view)}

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
                panel.escalator.refresh_own())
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

    @router.post("/memory-import/import",
                 dependencies=[Depends(auth)])
    async def memory_import_import(req: MemoryImportImport) -> dict:
        """Production import path (Stream E #1): consent-gated
        import_bytes + people/told-whom ledger. Candidates are
        created for review; nothing enters long-term memory
        until a candidate is approved."""
        if panel.kill.tripped:
            raise HTTPException(409, "kill switch is tripped")
        if not req.consent:
            return {"status": "needs_consent", "imported": 0,
                    "detail": "explicit consent=true required; "
                              "nothing written"}
        data = req.content_text.encode()
        result = panel.memory_import.import_bytes(
            data, req.filename, account_label=req.account_label,
            consent=True)
        people = {"imported": 0, "duplicates": 0,
                  "tombstoned": 0, "excluded": 0}
        if result.get("status") in ("ok", "partial"):
            from friday.memory_import.parsers import parse_bytes
            parsed = parse_bytes(data, req.filename)
            for conv in parsed.conversations:
                out = panel.people_knowledge.import_conversation(
                    conv, parsed.source, consent=True)
                for key in people:
                    people[key] += int(out.get(key, 0) or 0)
        return {"import": result, "people": people,
                "candidates": [
                    c for c in panel.memory_import.candidates()
                    if c["status"] in ("candidate", "contested")]}

    @router.get("/memory-import/candidates",
                dependencies=[Depends(auth)])
    async def memory_import_candidates(
            status: str = "") -> dict:
        return {"candidates": panel.memory_import.candidates(
            status=status)}

    @router.get("/people/told-whom", dependencies=[Depends(auth)])
    async def people_told_whom(person: str = "", topic: str = "",
                               limit: int = 50) -> dict:
        limit = max(1, min(limit, 200))
        return {"told_whom": panel.people_knowledge.told_whom(
            person=person, topic=topic, limit=limit),
            "people": panel.people_knowledge.people()}

    @router.post("/memory-import/candidates/{fact_id}/review",
                 dependencies=[Depends(auth)])
    async def candidate_review(fact_id: str,
                               req: CandidateReview) -> dict:
        try:
            out = panel.memory_import.review_candidate(
                fact_id, req.decision)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        if req.decision == "approve" and \
                out.get("status") == "approved":
            row = panel.memory_import._conn.execute(
                "SELECT subject,predicate,value,provenance FROM "
                "candidate_facts WHERE id=?", (fact_id,)).fetchone()
            if row:
                text = f"{row[0]} {row[1]} {row[2]}".strip()
                out["brain"] = panel.memory_brain.remember(
                    text, tier="semantic", domain="personal",
                    subject=row[0], predicate=row[1],
                    source="import",
                    provenance=row[3] or "memory import")
                panel.memory.add_fact(text, source="import")
        return out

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

    # -- credentials CRUD (write-only) --------------------------------
    @router.post("/credentials", dependencies=[Depends(auth)])
    async def credential_create(req: CredentialCreate) -> dict:
        from friday.profile.credentials import (
            CredentialBackendUnavailable, origin_hosts,
            validate_origin)
        from friday.signin import parse_service_request, resolve_service
        if not isinstance(req.secret, str) or not (
                1 <= len(req.secret) <= 4000):
            raise HTTPException(422, "secret must be 1-4000 characters")
        name, _user, secret_supplied = parse_service_request(req.service)
        if secret_supplied or not name:
            raise HTTPException(422, "invalid service name")
        spec = resolve_service(name)
        # Web logins are always passwords; api_key relabelling would
        # exempt a password from origin binding, so it is rejected
        # here (provider/cloud keys have their own routes).
        if req.kind not in ("", "password"):
            raise HTTPException(
                422, "kind must be password for web logins")
        if spec:
            service = spec.id
            if req.origin:
                try:
                    supplied = validate_origin(req.origin)
                except ValueError as exc:
                    raise HTTPException(422, str(exc))
                host = origin_hosts(supplied)[0]
                if not any(host == h or host.endswith("." + h)
                           for h in spec.hosts):
                    raise HTTPException(
                        422, f"origin host {host} is not a real "
                             f"{spec.id} host ({', '.join(spec.hosts)})")
            # Bind the full vetted host set (Gmail: mail + accounts,
            # where the password form actually lives).
            origin = " ".join(f"https://{h}" for h in spec.hosts)
            vetted = spec.hosts
        else:
            service = name
            if not req.origin:
                raise HTTPException(
                    422, "generic services require an https origin")
            try:
                origin = validate_origin(req.origin)
            except ValueError as exc:
                raise HTTPException(422, str(exc))
            vetted = ()
        try:
            existing = panel.broker.find(service, req.username)
            if existing is not None and existing.origin != origin:
                # Bind first (widening only to vetted hosts); if this
                # raises, the secret is not stored.
                panel.broker.bind_origin(existing, origin,
                                         vetted_hosts=vetted)
            handle = panel.broker.store(
                service, req.username, req.secret, origin=origin,
                label=req.label, kind="password")
        except CredentialBackendUnavailable as exc:
            raise HTTPException(503, str(exc))
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return {"handle": handle.to_dict()}  # never the value

    @router.delete("/credentials/{handle_id}",
                   dependencies=[Depends(auth)])
    async def credential_delete(handle_id: str) -> dict:
        for handle in panel.broker.handles():
            if handle.id == handle_id:
                return {"deleted": panel.broker.delete(handle)}
        raise HTTPException(404, "no such credential handle")

    @router.post("/credentials/{handle_id}/rotate",
                 dependencies=[Depends(auth)])
    async def credential_rotate(handle_id: str,
                                req: CredentialRotate) -> dict:
        from friday.profile.credentials import (
            CredentialBackendUnavailable)
        handle = panel.broker.get_handle(handle_id)
        if handle is None:
            raise HTTPException(404, "no such credential handle")
        if not isinstance(req.secret, str) or not (
                1 <= len(req.secret) <= 2000):
            raise HTTPException(422, "secret must be 1-2000 characters")
        try:
            rotated = panel.broker.rotate(handle, req.secret)
        except CredentialBackendUnavailable as exc:
            raise HTTPException(503, str(exc))
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return {"handle": rotated.to_dict(), "rotated": True}

    @router.get("/credentials/{handle_id}/presence",
                dependencies=[Depends(auth)])
    async def credential_presence(handle_id: str) -> dict:
        from friday.profile.credentials import (
            CredentialBackendUnavailable)
        handle = panel.broker.get_handle(handle_id)
        if handle is None:
            raise HTTPException(404, "no such credential handle")
        try:
            present = panel.broker.presence(handle)
        except CredentialBackendUnavailable as exc:
            raise HTTPException(503, str(exc))
        return {"present": present,
                "locked_seconds": int(
                    panel.broker.locked_seconds(handle))}

    @router.get("/signin/plan", dependencies=[Depends(auth)])
    async def signin_plan(service: str = "gmail") -> dict:
        from friday.signin import (
            clean_service_name, plan_sign_in, resolve_service)
        name = clean_service_name(service)
        spec = resolve_service(name)
        handle = panel.broker.find(spec.id if spec else name)
        return {"service": spec.id if spec else name,
                "plan": plan_sign_in(name, profile_label=panel.chrome_profile_summary()["label"]),
                "saved_login": bool(handle),
                "username": handle.username if handle else "",
                "surface_attached": panel.surface is not None}

    @router.post("/signin", dependencies=[Depends(auth)])
    async def signin_run(req: SignInRun) -> dict:
        from friday.signin import (
            SignInExecutor, parse_service_request, plan_sign_in)
        if panel.kill.tripped:
            raise HTTPException(409, "kill switch is tripped")
        name, _u, secret_supplied = parse_service_request(req.service)
        if secret_supplied:
            return {"status": "refused", "service": name or "unknown",
                    "detail": "passwords in chat are never accepted "
                              "or echoed; save the login in Settings "
                              "> Credentials",
                    "whatsapp_flag": True}
        if panel.surface is None:
            return {"status": "needs_surface",
                    "service": name,
                    "detail": "no browser surface attached here; "
                              "sign-in runs in your real Chrome on "
                              "the laptop",
                    "plan": plan_sign_in(name, profile_label=panel.chrome_profile_summary()["label"]),
                    "whatsapp_flag": True}
        executor = SignInExecutor(panel.surface, panel.broker,
                                  panel.profile, kill=panel.kill)
        from friday.overlay.wiring import signin_tracked
        result = signin_tracked(
            panel.progress, panel.cursor, name or req.service,
            lambda: executor.sign_in(
                req.service, username=req.username,
                approved=req.approved, background=req.background))
        return result.to_dict()

    @router.post("/signout", dependencies=[Depends(auth)])
    async def signout_run(req: SignInRun) -> dict:
        from friday.signin import SignInExecutor, clean_service_name
        if panel.kill.tripped:
            raise HTTPException(409, "kill switch is tripped")
        if panel.surface is None:
            return {"status": "needs_surface",
                    "service": clean_service_name(req.service),
                    "detail": "no browser surface attached here",
                    "whatsapp_flag": True}
        executor = SignInExecutor(panel.surface, panel.broker,
                                  panel.profile, kill=panel.kill)
        return executor.sign_out(req.service, username=req.username,
                                 approved=req.approved).to_dict()

    @router.post("/credentials/{handle_id}/inject",
                 dependencies=[Depends(auth)])
    async def credential_inject(handle_id: str,
                                req: CredentialInject) -> dict:
        if panel.kill.tripped:
            raise HTTPException(409, "kill switch is tripped")
        handle = next((h for h in panel.broker.handles()
                       if h.id == handle_id), None)
        if handle is None:
            raise HTTPException(404, "no such credential handle")
        if panel.surface is None:
            return {"injected": False,
                    "detail": panel.surface_status}
        # Toggle is derived from the service, never client-chosen;
        # only a real type=password element on a verified origin
        # receives the secret. Client toggle/element are ignored.
        from friday.signin import resolve_service
        spec = resolve_service(handle.service)
        toggle = spec.toggle if spec else "browser"
        try:
            obs = panel.surface.observe()
        except Exception:
            return {"injected": False,
                    "detail": "cannot observe current page; "
                              "refusing to inject blind"}
        element = next((c for c in obs.elements
                        if c.attrs.get("type") == "password"), None)
        if element is None:
            return {"injected": False,
                    "detail": "no password field in current "
                              "observation"}
        if not getattr(obs, "url", ""):
            return {"injected": False,
                    "detail": "no page origin; refusing to inject"}
        def sink(secret: str) -> None:
            panel.surface.type_text(element, secret)
        # Explicit authenticated panel action = approval for ASK.
        return {"injected": panel.broker.inject(
            handle, toggle=toggle, sink=sink, approved=True,
            origin=obs.url)}

    # -- profile export/import/switch ---------------------------------
    @router.get("/profiles", dependencies=[Depends(auth)])
    async def list_profiles() -> dict:
        return {"profiles": panel.store.list_profiles(),
                "active": panel.store.active_profile()}

    @router.get("/profiles/export", dependencies=[Depends(auth)])
    async def export_profile() -> dict:
        import tempfile
        dest = Path(tempfile.mkdtemp()) / "profile-export.toml"
        panel.store.export_profile(
            panel.store.active_profile()
            or panel.profile.user_name, dest)
        return {"content": dest.read_text(encoding="utf-8"),
                "note": "secrets are stripped from exports"}

    @router.post("/profiles/import", dependencies=[Depends(auth)])
    async def import_profile(req: ProfileImport) -> dict:
        import tempfile
        src = Path(tempfile.mkdtemp()) / "profile-import.toml"
        src.write_text(req.content, encoding="utf-8")
        try:
            profile = panel.store.import_profile(
                src, overwrite=req.overwrite)
        except Exception as exc:
            raise HTTPException(422, str(exc))
        return {"imported": profile.user_name,
                "stripped_authority": getattr(
                    profile, "import_stripped", [])}

    @router.post("/profiles/switch", dependencies=[Depends(auth)])
    async def switch_profile(req: ProfileSwitch) -> dict:
        if req.name not in panel.store.list_profiles():
            raise HTTPException(404, "no such profile")
        panel.store.set_active(req.name)
        return {"active": req.name,
                "detail": "restart JARVIS to load the switched "
                          "profile fully"}

    # -- voice ---------------------------------------------------------
    @router.get("/voice", dependencies=[Depends(auth)])
    async def voice_status() -> dict:
        built = panel.voice_components or {}
        return {"voice": panel.voice.status(),
                "components": {
                    "components": {
                        k: (type(v).__name__ if v else None)
                        for k, v in (built.get("components")
                                     or {}).items()},
                    "files": built.get("files", {}),
                    "pins": built.get("pins", {}),
                    "stt_tier": built.get("stt_tier"),
                    "stt_tier_wanted": built.get("stt_tier_wanted"),
                    "stt_threads": built.get("stt_threads"),
                    "ready": bool(built.get("ready"))},
                "tts": built.get("tts_settings") or {},
                "loop": panel.voice_loop.status()}

    def _download_specs(model_id: str):
        from friday.onboarding import (MANIFEST,
                                       default_download_specs)
        # Download-all = default set (auto STT tier only, not
        # the full model); explicit model_id can fetch any tier.
        specs = ([s for s in MANIFEST if s.id == model_id]
                 if model_id else default_download_specs(
                     language=getattr(panel.profile,
                                      "language", "")))
        if not specs:
            raise HTTPException(404, "unknown voice model")
        return specs

    def _start_download(req: VoiceDownload):
        """Start/resume the background job; never blocks on
        bytes. Consent is required on every start, including
        resume after cancel or a restart."""
        from friday.onboarding import DownloadBusy
        specs = _download_specs(req.model_id)
        try:
            job = panel.downloads.start(
                specs, consent=req.consent,
                allow_unverified=req.allow_unverified)
        except DownloadBusy:
            return JSONResponse(
                {"detail": "a voice model download is already "
                           "running",
                 "job": panel.downloads.snapshot(),
                 "results": panel.downloads.snapshot()["results"]},
                status_code=409)
        return {"job": job, "results": job["results"],
                "components": panel.voice_components["files"]}

    @router.post("/voice/download", dependencies=[Depends(auth)])
    async def voice_download(req: VoiceDownload):
        return _start_download(req)

    @router.post("/voice/download/retry",
                 dependencies=[Depends(auth)])
    async def voice_download_retry(req: VoiceDownload):
        # Retry is resume: partial files continue via Range,
        # damaged files are replaced, installed files are
        # checksum-checked and skipped.
        return _start_download(req)

    @router.post("/voice/download/cancel",
                 dependencies=[Depends(auth)])
    async def voice_download_cancel() -> dict:
        job = panel.downloads.cancel()
        return {"job": job, "results": job["results"]}

    @router.get("/voice/download", dependencies=[Depends(auth)])
    async def voice_download_status() -> dict:
        # Pollable progress. Stat-only model states (no hashing
        # gigabytes per poll), so this stays cheap and never
        # blocks the event loop meaningfully.
        job = panel.downloads.snapshot()
        return {"job": job, "results": job["results"],
                "models": panel.download_model_states(),
                "components": panel.voice_components["files"]}

    @router.post("/voice/start", dependencies=[Depends(auth)])
    async def voice_start() -> dict:
        if panel.kill.tripped:
            raise HTTPException(409, "kill switch is tripped")
        return panel.voice_loop.start()

    @router.post("/voice/stop", dependencies=[Depends(auth)])
    async def voice_stop() -> dict:
        return panel.voice_loop.stop()

    @router.post("/voice/settings", dependencies=[Depends(auth)])
    async def voice_settings(req: VoiceSettings) -> dict:
        from friday.voice.interfaces import VOICE_BY_ID
        if req.voice and req.voice not in VOICE_BY_ID:
            raise HTTPException(422, "unknown voice")
        panel.profile.settings = dict(panel.profile.settings or {})
        panel.profile.settings.update({
            "voice.voice": req.voice, "voice.speed": req.speed,
            "voice.volume": req.volume})
        panel.save()
        was_running = panel.voice_loop.status().get("running")
        if was_running:
            panel.voice_loop.stop()
        panel._wire_voice()
        if was_running:
            panel.voice_loop.start()
        return {"status": "saved",
                "tts": panel.voice_components.get("tts_settings") or {}}

    @router.post("/voice/preview", dependencies=[Depends(auth)])
    async def voice_preview(req: VoicePreview) -> dict:
        from friday.voice.interfaces import VOICE_BY_ID
        if req.voice and req.voice not in VOICE_BY_ID:
            raise HTTPException(422, "unknown voice")
        tts = (panel.voice_components.get("components") or {}).get("tts")
        if tts is None:
            raise HTTPException(409, "voice models not downloaded yet")
        old = (tts.voice, tts.speed, tts.volume)
        try:
            tts.voice, tts.speed, tts.volume = req.voice, req.speed, req.volume
            audio = tts.synthesize(req.text)
            resolved = tts.resolved(req.text)
        finally:
            tts.voice, tts.speed, tts.volume = old
        if not audio:
            raise HTTPException(422, "nothing to preview")
        panel.voice.play(audio)  # interruptible speaker queue
        return {"status": "playing", "voice": resolved["id"],
                "lang": resolved["lang"], "bytes": len(audio),
                "seconds": round(len(audio) / 32000.0, 2)}

    # -- escalation run / repair / cloud settings ----------------------
    @router.post("/escalation/run", dependencies=[Depends(auth)])
    async def escalation_run(req: EscalationRun) -> dict:
        if panel.kill.tripped:
            raise HTTPException(409, "kill switch is tripped")
        settings = panel.profile.settings or {}
        if not settings.get("escalation.enabled", True):
            return {"status": "disabled",
                    "detail": "escalation.enabled is off"}
        if req.sensitivity.lower() in ("personal", "private") \
                and not req.confirm_personal:
            raise HTTPException(
                422, "personal escalation needs confirm_personal=true "
                     "(goal leaves this machine)")
        from friday.escalation import EscalationRequest
        try:
            outcome = panel.escalator.run(
                EscalationRequest(
                    goal=req.goal, kind=req.kind,
                    difficulty=req.difficulty,
                    sensitivity=req.sensitivity),
                kill=lambda: panel.kill.tripped)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return {"outcome": outcome.to_dict()}

    @router.post("/repair/propose", dependencies=[Depends(auth)])
    async def repair_propose(req: RepairPropose) -> dict:
        if panel.kill.tripped:
            raise HTTPException(409, "kill switch is tripped")
        from friday.repair import diagnose
        diagnosis = diagnose(req.error_text)
        panel.repair_audit.record(
            "diagnosis", fingerprint=diagnosis.fingerprint,
            category=diagnosis.kind)
        if not req.files:
            return {"diagnosis": diagnosis.to_dict(),
                    "detail": "diagnosis recorded; supply files "
                              "{path: new content} to run the "
                              "proof-gated repair pipeline"}
        from friday.repair import PatchProposal
        proposal = PatchProposal(
            files=dict(req.files), rationale=req.rationale,
            author="panel")
        outcome = panel.repair.repair(req.error_text, proposal)
        result = {"diagnosis": diagnosis.to_dict(),
                  "outcome": outcome.to_dict()}
        if outcome.status == "needs_approval":
            # Exact, once-only inbox approval bound to this
            # patch hash; deciding it re-runs the pipeline,
            # which re-proves tests before promoting.
            from friday.mechanisms import exact_approval_binding
            action = f"repair:{proposal.patch_hash}"
            detail = (f"promote self-repair patch "
                      f"{proposal.patch_hash[:12]} touching "
                      f"{sorted(proposal.files)}")
            approval = Approval(
                id=uuid.uuid4().hex[:12], toggle="coding",
                action=action, detail=detail,
                binding=exact_approval_binding(action, None,
                                               detail))
            panel.approvals[approval.id] = approval
            panel._repair_pending[approval.id] = {
                "error_text": req.error_text,
                "proposal": proposal}
            panel.persist_inbox()
            result["approval_id"] = approval.id
            result["detail"] = (
                "tests pass; consequential patch needs your "
                "exact approval in the inbox before promotion")
        return result

    @router.post("/repair/rollback/{snapshot_id}",
                 dependencies=[Depends(auth)])
    async def repair_rollback(snapshot_id: str) -> dict:
        if panel.kill.tripped:
            raise HTTPException(409, "kill switch is tripped")
        ok = panel.repair.rollback(snapshot_id)
        if not ok:
            raise HTTPException(
                404, "no such repair snapshot (or rollback "
                     "incomplete; see repair audit)")
        return {"rolled_back": snapshot_id, "ok": True}

    @router.post("/cloud/settings", dependencies=[Depends(auth)])
    async def cloud_settings(req: CloudSettings) -> dict:
        settings = dict(panel.profile.settings or {})
        settings["cloud.queue_enabled"] = req.enabled
        settings["cloud.queue_url"] = req.queue_url
        if req.device_id:
            settings["cloud.device_id"] = req.device_id
        panel.profile.settings = settings
        if req.secret:
            panel.broker.store("cloud-queue", "device-secret",
                               req.secret)
        panel.save()
        from friday.wiring import make_cloud_client
        panel.cloud_client = make_cloud_client(panel)
        return {"configured": panel.cloud_client is not None,
                "enabled": req.enabled}

    # -- memory brain diffs / observer / wiring / benchmark ------------
    @router.post("/memory-brain/consolidation/propose",
                 dependencies=[Depends(auth)])
    async def consolidation_propose() -> dict:
        return panel.memory_brain.propose_consolidation()

    @router.post("/memory-brain/consolidation/{diff_id}/decide",
                 dependencies=[Depends(auth)])
    async def consolidation_decide(diff_id: str,
                                   req: ApprovalDecide) -> dict:
        return panel.memory_brain.decide_consolidation(
            diff_id, approved=req.decision in ("once", "always"))

    @router.post("/memory-brain/core/propose",
                 dependencies=[Depends(auth)])
    async def core_propose(req: CommandSubmit) -> dict:
        name, _, text = req.text.partition(":")
        return panel.memory_brain.propose_core_block(
            name.strip() or "human", text.strip())

    @router.post("/memory-brain/core/{proposal_id}/decide",
                 dependencies=[Depends(auth)])
    async def core_decide(proposal_id: str,
                          req: ApprovalDecide) -> dict:
        return panel.memory_brain.decide_core_block(
            proposal_id, approved=req.decision in ("once", "always"))

    @router.post("/memory-brain/extract",
                 dependencies=[Depends(auth)])
    async def memory_extract(req: CommandSubmit) -> dict:
        return panel.memory_brain.extract_add_only(req.text)

    @router.get("/wiring", dependencies=[Depends(auth)])
    async def wiring() -> dict:
        return {"wiring": panel.wiring_status()}

    @router.get("/router/local", dependencies=[Depends(auth)])
    async def router_local() -> dict:
        from friday.wiring import detect_local_models
        from starlette.concurrency import run_in_threadpool
        result = await run_in_threadpool(
            detect_local_models, panel.router_service)
        panel.local_models = {"status": "ready", **result}
        return {"local": panel.local_models}

    @router.post("/observer/run-once", dependencies=[Depends(auth)])
    async def observer_once() -> dict:
        settings = panel.profile.settings or {}
        if panel.kill.tripped:
            return {"status": "killed"}
        if not panel.profile.is_enabled("messaging"):
            return {"status": "toggle_off",
                    "detail": "messaging toggle off; observer "
                              "does not read anything"}
        if not settings.get("people.learning_enabled"):
            return {"status": "consent_off",
                    "detail": "people learning consent off; "
                              "export-first import is the path"}
        if not settings.get("people.gui_observation_risk_accepted"):
            return {"status": "risk_not_accepted",
                    "detail": "GUI observation risk not accepted"}
        panel.observer_state = {"running": False,
                                "last": "no surface attached"
                                if panel.operator is None
                                else "observed 0 new threads"}
        return {"status": "done", **panel.observer_state}

    @router.get("/benchmark/agent-desktop",
                dependencies=[Depends(auth)])
    async def agent_desktop_benchmark() -> dict:
        from friday.benchmarks.agent_desktop import (
            DEFAULT_TASKS, run_benchmark)
        def runner(task):
            if panel.operator is None:
                return {"ok": False,
                        "evidence": panel.surface_status}
            return {"ok": False,
                    "evidence": "run on PC with operator; "
                                "interface only here"}
        return run_benchmark(DEFAULT_TASKS, runner)

    @router.get("/modes", dependencies=[Depends(auth)])
    async def modes(mode: str = "operator") -> dict:
        from friday.mechanisms import security_audit, toolkit_for
        toggles = {k: panel.profile.is_enabled(k) for k in TOGGLES}
        return {"toolkit": toolkit_for(mode, toggles=toggles),
                "audit": security_audit(
                    settings=panel.profile.settings or {},
                    toggles=toggles,
                    providers=panel.router_service
                    .providers_view())}

    # -- conversation / daemon / terminal / abilities -------------------
    @router.post("/conversation", dependencies=[Depends(auth)])
    async def conversation(req: ConversationSubmit) -> dict:
        if not req.text.strip():
            raise HTTPException(422, "command must not be empty")
        # Threadpool: long conversation/model work must not
        # block the event loop (kill/pause stay reachable).
        from starlette.concurrency import run_in_threadpool
        return await run_in_threadpool(
            panel.conversation.handle, req.text.strip(),
            session=req.session or "chat",
            source=req.source or "chat")

    @router.get("/briefing", dependencies=[Depends(auth)])
    async def briefing() -> dict:
        return {"briefing": panel.briefing()}

    @router.get("/daemon", dependencies=[Depends(auth)])
    async def daemon_status() -> dict:
        return {"daemon": panel.daemon.status(),
                "orb": panel.daemon.orb_status()}

    @router.post("/daemon/{action}", dependencies=[Depends(auth)])
    async def daemon_action(action: str) -> dict:
        actions = {"pause": panel.daemon.pause,
                   "resume": panel.daemon.resume,
                   "kill": panel.daemon.kill,
                   "reset-kill": panel.daemon.reset_kill,
                   "reset_kill": panel.daemon.reset_kill}
        if action not in actions:
            raise HTTPException(404, f"unknown daemon action {action}")
        return {"daemon": actions[action](source="panel")}

    @router.get("/abilities", dependencies=[Depends(auth)])
    async def abilities() -> dict:
        return panel.abilities.status_view()

    @router.get("/abilities/{ability_id}",
                dependencies=[Depends(auth)])
    async def ability_status(ability_id: str) -> dict:
        status = panel.abilities.status(ability_id)
        if status.get("state") == "unknown":
            raise HTTPException(404, f"unknown ability: {ability_id}")
        return status

    @router.post("/abilities/{ability_id}/load",
                 dependencies=[Depends(auth)])
    async def ability_load(ability_id: str) -> dict:
        """Production caller for AbilityRegistry.load() (Stream E
        #7): lazy-loads the adapter, honest refusal when the
        toggle is off / not installed / interface-only. Loading
        never downloads anything."""
        if panel.kill.tripped:
            raise HTTPException(409, "kill switch is tripped")
        try:
            adapter = panel.abilities.load(ability_id)
        except KeyError:
            raise HTTPException(
                404, f"unknown ability: {ability_id}")
        except PermissionError as exc:
            raise HTTPException(403, str(exc))
        except Exception as exc:  # AbilityUnavailable etc.
            raise HTTPException(409, str(exc))
        return {"id": ability_id, "loaded": True,
                "adapter": type(adapter).__name__,
                "status": panel.abilities.status(ability_id)}

    @router.get("/terminal/system", dependencies=[Depends(auth)])
    async def terminal_system() -> dict:
        return {"system": panel.terminal.system_info(),
                "processes": panel.terminal.processes(limit=20)}

    @router.post("/terminal", dependencies=[Depends(auth)])
    async def terminal_run(req: TerminalRun) -> dict:
        if panel.kill.tripped:
            raise HTTPException(409, "kill switch is tripped")
        # Client-supplied `approved` is IGNORED (B-C1): approval is
        # a server-side exact-bound inbox decision.
        from friday.terminal.runner import parse_command_string
        try:
            argv = parse_command_string(req.command)
            cls = panel.terminal.classify(argv)
        except ValueError:
            cls = None
        decision = panel.gate.check(
            "coding", f"terminal:{req.command[:80]}")
        needs = (not decision.allowed) or (
            cls is not None and cls.level == "approval")
        if cls is not None and cls.level == "refused":
            from friday.overlay.wiring import run_terminal_tracked
            result = run_terminal_tracked(
                panel.progress, panel.cursor, panel.terminal,
                argv or [req.command])
            return {"result": result.to_dict()}
        if needs:
            if not decision.allowed and not decision.needs_approval \
                    and (cls is None or cls.level != "approval"):
                return {"result": {
                    "ok": False, "classification": "denied",
                    "detail": decision.reason}}
            from friday.mechanisms import exact_approval_binding
            action = f"terminal:{req.command}"
            approval = Approval(
                uuid.uuid4().hex[:12], "coding", action,
                req.command, None,
                binding=exact_approval_binding(
                    action, None, req.command))
            panel.approvals[approval.id] = approval
            panel.orb_state = OrbState.WAITING
            panel.persist_inbox()
            from friday.overlay.privacy import command_label
            _tid = panel.progress.create_task(
                command_label(argv or [req.command]),
                lane="terminal", kind="terminal")
            panel.progress.waiting_approval(
                _tid, approval_id=approval.id,
                detail="Waiting for your approval")
            return {"result": {
                "ok": False, "classification": "approval",
                "detail": "needs exact approval in inbox",
                "approval_id": approval.id},
                "approval": approval.to_dict()}
        from friday.overlay.wiring import run_terminal_tracked
        result = run_terminal_tracked(
            panel.progress, panel.cursor, panel.terminal,
            argv or [req.command], approved=False,
            timeout_s=req.timeout_s)
        return {"result": result.to_dict()}

    return router


def _windows_attempts(panel: PanelState, goal: str, decision) -> dict:
    from friday.windows.probes import Rung
    task = decision.entry.task if decision else ""
    def official() -> str:
        if task in ("open_app", "open_file", "open_folder",
                    "launch", "open_app_file_folder"):
            import sys
            if sys.platform != "win32":
                raise RuntimeError(
                    "shell launch needs Windows; route verified, "
                    "execution is PC-only")
            from friday.windows.real_backends import shell_launch
            target = goal.split()[-1]
            shell_launch(target)
            return f"launched {target} via ShellExecute"
        if task in ("screenshot", "screenshot_read"):
            if panel.surface is None:
                raise RuntimeError(panel.surface_status)
            return f"screenshot saved: {panel.surface.screenshot()}"
        if task in ("volume", "media", "media_control"):
            from friday.windows.audio import AudioAdapter
            return str(AudioAdapter().status())
        raise RuntimeError(
            f"no official attempt wired for matrix task {task}; "
            "human operator handles it")
    return {Rung.OFFICIAL_API: official}


def _infer_toggle(panel: PanelState, goal: str) -> str:
    fast = panel.fastpath.route(goal)
    if fast.handled:
        from friday.human.fast_steps import steps_for
        mapped = steps_for(fast.routine, fast.args)
        if mapped:
            return mapped[0]
    decision = panel.windows_operator.planner.route(goal)
    if decision is not None and decision.entry.toggle:
        return decision.entry.toggle
    low = goal.lower()
    if any(k in low for k in ("gmail", "email", "mail")):
        return "email"
    if any(k in low for k in ("whatsapp", "message", "instagram")):
        return "messaging"
    if any(k in low for k in (
            "pay", "buy", "order", "book", "purchase", "checkout",
            "transfer", "subscribe", "send money", "upi", "paytm",
            "confirm purchase", "place order")):
        return "shopping_payments"
    if any(k in low for k in ("file", "folder", "window", "volume",
                              "screenshot", "lock")):
        return "system_control"
    return "browser"


def _execute_task(panel: PanelState, ctx, task: PanelTask) -> None:
    bridge = getattr(ctx, "bridge", None)
    def run() -> None:
        if panel.kill.tripped:
            task.status = "killed"
            return
        task.status = "running"
        panel.task_ledger.record(task.id, "running", task.goal)
        panel.progress.task_started(task.id)
        try:
            if panel.operator is not None:
                import asyncio
                outcome = asyncio.run(
                    panel.agents.run_goal(task.goal))
                task.evidence = outcome.get("state", {})
                task.result = str(outcome.get("detail") or
                                  outcome.get("status"))
                task.status = ("done" if outcome.get("verified")
                               else "unverified"
                               if outcome.get("status")
                               == "unverified" else "error")
            elif bridge is not None and hasattr(bridge, "process"):
                result = bridge.process(
                    command=task.goal, wake_word=False,
                    context={"memory": panel.recall_context(
                        task.goal)})
                task.result = str(getattr(result, "response",
                                          result))
                task.status = "done"
            else:
                task.status = "queued"
                task.result = panel.surface_status
                return
            panel.orb_state = OrbState.IDLE
            if task.status == "done":
                panel.progress.task_done(task.id, detail="Done",
                                         verified=True)
            elif task.status == "unverified":
                panel.progress.task_done(
                    task.id, detail="Done, but not verified",
                    verified=False)
            elif task.status == "error":
                panel.progress.task_error(task.id, error=task.result)
            elif task.status == "queued":
                panel.progress.note(task.id, task.result,
                                    state="queued")
        except Exception as exc:
            task.result = str(exc)
            task.status = "error"
            panel.orb_state = OrbState.ERROR
            panel.progress.task_error(task.id, error=str(exc))
            # Repair diagnosis on runtime errors, governed.
            try:
                from friday.repair import diagnose
                diagnosis = diagnose(str(exc))
                panel.repair_audit.record(
                    "task_error_diagnosis",
                    fingerprint=diagnosis.fingerprint,
                    category=diagnosis.kind)
                task.evidence["repair_diagnosis"] = \
                    diagnosis.to_dict()
            except Exception:
                pass
        panel.task_ledger.record(task.id, task.status,
                                 task.result[:200])
    threading.Thread(target=run, daemon=True).start()


def _run_overlay_demo(panel: PanelState) -> str:
    """Cursor/progress demo sequence on a background thread."""
    from friday.overlay.geometry import Monitor, Rect
    tracker, cursor = panel.progress, panel.cursor
    task_id = tracker.create_task(
        "Cursor demo (pointing only, nothing clicked)",
        lane="foreground", kind="demo")
    monitors = cursor.monitors or panel.overlay.monitors
    if monitors:
        primary = next((m for m in monitors if m.primary),
                       monitors[0])
        area = primary.work_rect or primary.rect
    else:
        # No monitor known (off Windows): still exercise progress;
        # cursor intents record the honest reason.
        area = Rect(0, 0, 1280, 800)
        cursor.set_monitors([Monitor(rect=area, primary=True)])
    points = [
        ("hover", "Demo: top left", 0.18, 0.22),
        ("hover", "Demo: centre", 0.5, 0.45),
        ("scroll", "Demo: scrolling here", 0.72, 0.62),
        ("type", "Demo: typing would go here", 0.35, 0.78),
        ("success", "Demo done, nothing was clicked", 0.5, 0.45),
    ]

    def run() -> None:
        tracker.task_started(task_id)
        tracker.plan_ready(task_id, [
            {"action": "hover", "label": label}
            for _phase, label, _fx, _fy in points])
        for index, (phase, label, fx, fy) in enumerate(points):
            if tracker.control_flags(task_id)["cancel"]:
                tracker.task_error(task_id, error="demo cancelled",
                                   state="killed")
                cursor.hide()
                return
            tracker.step_started(task_id, index, action="hover",
                                 label=label)
            cx = area.x + area.w * fx
            cy = area.y + area.h * fy
            intent = cursor.intent(
                task_id, phase, Rect(cx - 70, cy - 24, 140, 48),
                label=label, delivery="background")
            tracker.cursor_intent(task_id, intent.summary())
            panel.overlay.wake()
            wait_s = max(0.45, cursor.arrival_wait_ms() / 1000.0)
            time.sleep(wait_s)
            tracker.step_done(task_id, index,
                              evidence="pointed, not clicked",
                              delivery="none", effect="none")
        tracker.task_done(task_id, detail="Demo done",
                          evidence="nothing was clicked or typed")
        panel.overlay.wake()

    threading.Thread(target=run, daemon=True,
                     name="jarvis-overlay-demo").start()
    return task_id


def _submit_task(panel: PanelState, ctx, goal: str,
                 toggle: str = "") -> PanelTask:
    """Governed task submission (#3): toggles, approvals and kill
    govern bridge/operator/agent paths. Denied gate creates no
    approval; approval-needed creates a linked inbox entry and
    waits; kill marks tasks killed."""
    from friday.secrets_text import contains_secret
    if contains_secret(goal):
        task = PanelTask(uuid.uuid4().hex[:12],
                         "[redacted secret-bearing task]")
        task.status = "denied"
        task.result = ("secret value in task text; refused and "
                       "not queued (use credential broker)")
        panel.tasks[task.id] = task
        panel.persist_inbox()
        return task
    task = PanelTask(uuid.uuid4().hex[:12], goal)
    task.toggle = toggle or _infer_toggle(panel, goal)
    panel.tasks[task.id] = task
    panel.persist_inbox()
    panel.task_ledger.record(task.id, "submitted", goal)
    try:
        panel.progress.create_task(goal, task_id=task.id,
                                   lane="foreground",
                                   kind="operator")
    except Exception:
        pass
    if panel.kill.tripped:
        task.status = "killed"
        task.result = "kill switch tripped"
        panel.progress.task_error(task.id, error=task.result,
                                  state="killed")
        return task
    decision = panel.gate.check(task.toggle, f"task:{goal}")
    if not decision.allowed and not decision.needs_approval:
        task.status = "denied"
        task.result = decision.reason
        panel.task_ledger.record(task.id, "denied", decision.reason)
        panel.progress.task_error(task.id, error=decision.reason,
                                  state="denied")
        return task
    if decision.needs_approval:
        from friday.mechanisms import exact_approval_binding
        from friday.conversation.parser import _AMOUNT
        _m = _AMOUNT.search(goal)
        _amount = float((_m.group(1) or _m.group(2)).replace(",", "")) \
            if _m else None
        approval = Approval(
            uuid.uuid4().hex[:12], task.toggle, f"task:{goal}",
            goal, _amount, task_id=task.id,
            binding=exact_approval_binding(f"task:{goal}", _amount,
                                           goal))
        panel.approvals[approval.id] = approval
        task.approval_id = approval.id
        task.status = "waiting_approval"
        panel.orb_state = OrbState.WAITING
        panel.progress.waiting_approval(
            task.id, approval_id=approval.id,
            detail="Waiting for your approval")
        panel.cursor.intent(task.id, "approval", None,
                            label="Needs you", delivery="none")
        return task
    panel.orb_state = OrbState.THINKING
    # Legacy bridge execution is opt-in only: without a desktop
    # operator a GUI task queues honestly instead of reporting
    # "running" through the demoted legacy path.
    legacy_bridge = os.getenv("JARVIS_LEGACY_BRIDGE") == "1"
    if panel.operator is None and not (
            legacy_bridge and getattr(ctx, "bridge", None) is not None):
        task.status = "queued"
        task.result = panel.surface_status
        panel.progress.note(task.id, panel.surface_status,
                            state="queued")
        return task
    _execute_task(panel, ctx, task)
    return task


def build_ui_router() -> APIRouter:
    """The panel page itself. API calls from it still require auth
    (or explicit local-only opt-in); the page contains no secrets."""
    router = APIRouter(tags=["panel-ui"])

    @router.get("/")
    async def root() -> JSONResponse:
        # Honest docs link: /docs exists only when enabled.
        docs = "/docs" if os.getenv(
            "JARVIS_ENABLE_DOCS") == "1" else None
        return JSONResponse(
            {"name": "JARVIS", "panel": "/panel",
             "docs": docs, "health": "/api/health"})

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
