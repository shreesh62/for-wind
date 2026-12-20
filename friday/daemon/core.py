"""JARVIS background daemon: always there, never in the way.

Owns the background loops the panel used to improvise in the API
lifespan: scheduler (incl. file watchers), heartbeat, lifecycle
poll, memory consolidation and control-file polling -- each
supervised (crash restart + circuit breaker), each governed by
pause/kill, heavy maintenance deferred by idle/battery budgets.

Status is a file + API, not a guess: heartbeat.json is written
atomically (pid, state, orb, tasks, approvals, next job, loop
health) for the tray/orb/CLI. Voice/chat pause/kill/resume and
the CLI control file converge on the same methods.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from friday.daemon.lock import AlreadyRunning, SingleInstanceLock
from friday.daemon.logs import redact, setup_daemon_logging
from friday.daemon.supervisor import LoopSupervisor, RestartPolicy


def _atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


class JarvisDaemon:
    def __init__(self, panel: Any, *, state_dir: Optional[Path] = None,
                 scheduler_interval_s: float = 30.0,
                 heartbeat_interval_s: float = 15.0,
                 watcher_interval_s: float = 10.0,
                 maintenance_interval_s: float = 600.0,
                 control_interval_s: float = 2.0,
                 presence_probe: Optional[Callable[[], Any]] = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.panel = panel
        self.state_dir = Path(state_dir or
                              Path(panel.profile_dir) / "daemon")
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.clock = clock
        self.presence_probe = presence_probe
        self.paused = bool(getattr(panel, "paused", False))
        self.started_at: Optional[float] = None
        self.lock = SingleInstanceLock(self.state_dir / "daemon.lock")
        self.logger = setup_daemon_logging(self.state_dir / "logs")
        self.events: list = []
        self.maintenance_state: Dict[str, dict] = {}
        self._stop = threading.Event()
        policy = RestartPolicy(initial_backoff_s=2.0,
                               max_backoff_s=120.0, max_restarts=5,
                               window_s=600.0)
        self.supervisor = LoopSupervisor(
            clock=clock, on_event=self._on_loop_event)
        self.supervisor.add("scheduler", self._scheduler_tick,
                            scheduler_interval_s, policy=policy)
        self.supervisor.add("watchers", self._watcher_tick,
                            watcher_interval_s, policy=policy)
        self.supervisor.add("heartbeat", self._heartbeat_tick,
                            heartbeat_interval_s, policy=policy)
        self.supervisor.add("maintenance", self._maintenance_tick,
                            maintenance_interval_s, policy=policy)
        self.supervisor.add("control", self._control_tick,
                            control_interval_s, policy=policy)
        panel.daemon = self
        self._control_seen = 0.0
        self._control_seen_id = ""
        self._stop_requested = False
        # Stale control from before this process started must not
        # replay (C-C2): baseline to existing file, then clear it.
        try:
            _cp = self.state_dir / "control.json"
            if _cp.exists():
                _data = json.loads(_cp.read_text(encoding="utf-8"))
                self._control_seen = float(_data.get("ts") or 0)
                self._control_seen_id = str(_data.get("id") or "")
                _cp.unlink()
        except Exception:
            pass

    # -- lifecycle ---------------------------------------------------------
    def start(self, *, acquire_lock: bool = False,
              first_tick_delay: bool = True) -> dict:
        if acquire_lock:
            self.lock.acquire()   # raises AlreadyRunning
        self.started_at = self.clock()
        self._stop.clear()
        self.supervisor.start(first_tick_delay=first_tick_delay)
        self._heartbeat_tick()
        self._log("daemon started pid=%s lock=%s", os.getpid(),
                  self.lock.held)
        return self.status()

    def stop(self) -> dict:
        self._stop.set()
        self.supervisor.stop()
        try:
            self.panel.voice_loop.stop()
        except Exception:
            pass
        self._write_heartbeat(state="stopped")
        self.lock.release()
        self._log("daemon stopped")
        return self.status()

    def run_forever(self) -> int:
        """Standalone daemon main: lock, loops, wait, clean exit."""
        self.start(acquire_lock=True, first_tick_delay=False)
        try:
            while not self._stop.wait(1.0):
                if self._control_requested_stop():
                    break
        except KeyboardInterrupt:
            pass
        finally:
            self.stop()
        return 0

    @property
    def running(self) -> bool:
        return self.supervisor.running

    # -- control (voice/chat/CLI/API converge here) -------------------------
    def pause(self, *, source: str = "api") -> dict:
        self.paused = True
        self.panel.paused = True
        self._event("paused", source)
        self._heartbeat_tick()
        return self.status()

    def resume(self, *, source: str = "api") -> dict:
        if not self.running and self.started_at is not None:
            # Resume-after-stop must actually restart loops or say so.
            try:
                self.start(acquire_lock=not self.lock.held,
                           first_tick_delay=False)
            except Exception:
                pass
        self.paused = False
        self.panel.paused = False
        self.supervisor.reset_tripped()
        self._event("resumed", source)
        self._heartbeat_tick()
        return self.status()

    def kill(self, *, source: str = "api") -> dict:
        self.panel.kill.trip()
        for task in self.panel.tasks.values():
            if task.status in ("queued", "running",
                               "waiting_approval"):
                task.status = "killed"
                task.result = "kill switch tripped"
                try:
                    self.panel.task_ledger.record(task.id, "killed")
                except Exception:
                    pass
        try:
            from friday.voice import OrbState
            self.panel.orb_state = OrbState.ERROR
            self.panel.voice_loop.stop()
        except Exception:
            pass
        self._event("killed", source)
        self._heartbeat_tick()
        return self.status()

    def reset_kill(self, *, source: str = "api") -> dict:
        self.panel.kill.reset()
        try:
            from friday.voice import OrbState
            self.panel.orb_state = OrbState.IDLE
        except Exception:
            pass
        self._event("kill_reset", source)
        self._heartbeat_tick()
        return self.status()

    def request(self, action: str, *, source: str = "cli") -> dict:
        """Write a control request for a daemon in another process."""
        if action not in ("pause", "resume", "kill", "reset_kill",
                          "stop", "status"):
            raise ValueError(f"unknown daemon action {action!r}")
        import uuid as _uuid
        _atomic_write_json(self.state_dir / "control.json", {
            "action": action, "source": source, "ts": self.clock(),
            "id": _uuid.uuid4().hex})
        return {"requested": action, "source": source}

    def _control_requested_stop(self) -> bool:
        return getattr(self, "_stop_requested", False)

    def _control_tick(self) -> None:
        path = self.state_dir / "control.json"
        if not path.exists():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return
        ts = float(data.get("ts") or 0)
        cid = str(data.get("id") or "")
        if cid and cid == getattr(self, "_control_seen_id", ""):
            return
        if not cid and ts <= getattr(self, "_control_seen", 0):
            return
        if ts < getattr(self, "_control_seen", 0) and not cid:
            return
        self._control_seen = max(ts, getattr(self, "_control_seen", 0))
        self._control_seen_id = cid
        try:
            path.unlink()  # consumed: never replayed on restart
        except OSError:
            pass
        action = data.get("action")
        source = data.get("source", "cli")
        if action == "pause":
            self.pause(source=source)
        elif action == "resume":
            self.resume(source=source)
        elif action == "kill":
            self.kill(source=source)
        elif action == "reset_kill":
            self.reset_kill(source=source)
        elif action == "stop":
            self._stop_requested = True
            self._stop.set()

    # -- loops ----------------------------------------------------------------
    def _governed(self) -> bool:
        return not self.paused and not self.panel.kill.tripped

    def _scheduler_tick(self) -> None:
        if not self._governed():
            return
        results = self.panel.scheduler.run_due()
        for result in results:
            self._log("job %s -> %s", result.get("job"),
                      result.get("status"))

    def _watcher_tick(self) -> None:
        """File watchers poll faster than the scheduler loop."""
        if not self._governed():
            return
        watchers = [j for j in self.panel.scheduler.list()
                    if j.kind == "watch_file"]
        if watchers:
            self.panel.scheduler.run_due()

    def _heartbeat_tick(self) -> None:
        self.lock.heartbeat()
        self._write_heartbeat()
        try:
            self.panel.heartbeat.beat()
        except Exception:
            pass

    def _maintenance_tick(self) -> None:
        """Heavy work only inside idle/battery budgets."""
        if not self._governed():
            self.maintenance_state["last"] = {
                "deferred": True, "reasons": ["paused or killed"],
                "ts": self.clock()}
            return
        decision = self._idle_decision()
        if decision["defer"]:
            self.maintenance_state["last"] = {
                "deferred": True, "reasons": decision["reasons"],
                "ts": self.clock()}
            self._log("maintenance deferred: %s",
                      ", ".join(decision["reasons"]))
            return
        done = {}
        try:
            done["lifecycle"] = self.panel.lifecycle_poller \
                .poll_once()
        except Exception as exc:
            done["lifecycle"] = {"error": str(exc)}
        # Stale-state sync: settings changed after boot must
        # change behaviour without a restart. MemoryBrain
        # consent follows profile settings; a detected local
        # embedding model attaches to the brain; revalidation
        # queue surfaces once per item instead of never.
        try:
            done["memory_sync"] = self._sync_memory_state()
        except Exception as exc:
            done["memory_sync"] = {"error": str(exc)}
        try:
            done["consolidation"] = self.panel.memory_brain \
                .sleep_consolidate()
        except Exception as exc:
            done["consolidation"] = {"error": str(exc)}
        # Stream E: cloud queue + prospective memory were manual-
        # only (POST /queue/sync; due_prospective never called),
        # so laptop-off tasks and prospective reminders never
        # surfaced without a panel click. Maintenance now syncs
        # (when configured), expires due queue rows, and turns
        # due prospective items into scheduler notifications.
        # Claiming/executing GUI tasks still goes through the
        # governed panel submit path, not the daemon directly.
        try:
            queue = getattr(self.panel, "cloud_queue", None)
            client = getattr(self.panel, "cloud_client", None)
            cloud = {}
            if queue is not None:
                cloud["expired"] = queue.expire_due()
            if client is not None:
                cloud["sync"] = client.sync()
                # Claim + execute through the governed submit
                # path (toggles/approvals/kill), exactly like
                # POST /queue/sync. Previously maintenance only
                # notified -- every tick -- and laptop-off work
                # never ran without a panel click.
                cloud["claimed"] = self._claim_cloud_tasks(queue)
            done["cloud"] = cloud or {"status": "not_configured"}
        except Exception as exc:
            done["cloud"] = {"error": str(exc)}
        try:
            due = self.panel.memory_brain.due_prospective()
            seen = getattr(self, "_prospective_notified", None)
            if seen is None:
                seen = self._prospective_notified = set()
            fresh = [i for i in due if i.get("id") not in seen]
            for item in fresh:
                seen.add(item.get("id"))
                self._notify_once("Prospective reminder",
                                  item.get("text", ""))
            done["prospective_due"] = len(due)
            done["prospective_notified"] = len(fresh)
        except Exception as exc:
            done["prospective_due"] = {"error": str(exc)}
        # Agent resume: crash/sleep leftovers finish from their
        # checkpoint, governed by pause/kill above. Only tasks
        # with a completed stage checkpoint resume automatically;
        # a task interrupted mid-execute is surfaced, not blindly
        # re-run (its side effects are unknown).
        try:
            done["agent_resume"] = self._resume_agents()
        except Exception as exc:
            done["agent_resume"] = {"error": str(exc)}
        self.maintenance_state["last"] = {
            "deferred": False, "done": done, "ts": self.clock()}

    def _notify_once(self, title: str, body: str) -> bool:
        """Notification dedupe across ticks and restarts: an
        identical unread notification is not re-added."""
        try:
            for note in self.panel.scheduler.notifications(
                    unread_only=True):
                if note.get("title") == title and \
                        note.get("body") == body:
                    return False
        except Exception:
            pass
        self.panel.scheduler.add_notification(title, body)
        return True

    def _sync_memory_state(self) -> dict:
        panel = self.panel
        brain = getattr(panel, "memory_brain", None)
        out: Dict[str, Any] = {}
        if brain is None:
            return {"status": "no_memory_brain"}
        settings = getattr(panel.profile, "settings", None) or {}
        out["consent_changed"] = brain.sync_consent(settings)
        if getattr(brain, "embedder", None) is None:
            try:
                from friday.wiring import make_memory_embedder
                embedder = make_memory_embedder(
                    panel.router_service,
                    getattr(panel, "local_models", None))
            except Exception:
                embedder = None
            if embedder is not None:
                brain.embedder = embedder
                out["embedder"] = getattr(embedder, "name", "local")
        out["embedder_active"] = getattr(
            getattr(brain, "embedder", None), "name",
            "hashing-v1-fallback")
        try:
            out["reembed"] = brain.reembed_batch(limit=100)
        except Exception as exc:
            out["reembed"] = {"error": str(exc)}
        try:
            queue = brain.revalidation_queue(limit=20)
        except Exception:
            queue = []
        notified = 0
        for item in queue:
            if self._notify_once(
                    "Memory needs re-checking",
                    f"'{item.get('text', '')[:120]}' may be "
                    f"stale ({item.get('reason', '')}). Confirm "
                    "or correct it in the panel."):
                notified += 1
        out["revalidation_pending"] = len(queue)
        out["revalidation_notified"] = notified
        return out

    def _claim_cloud_tasks(self, queue) -> list:
        panel = self.panel
        submit = getattr(getattr(panel, "conversation", None),
                         "submit_task", None)
        claimed = []
        if queue is None or submit is None:
            return claimed
        for queued in queue.claim_ready_gui(allow_local=False):
            try:
                task = submit(queued.goal)
            except Exception as exc:
                queue.fail(queued.idempotency_key, str(exc))
                claimed.append({"goal": queued.goal,
                                "status": "error"})
                continue
            status = task.get("status", "queued")
            if status in ("denied", "killed", "error"):
                queue.fail(queued.idempotency_key,
                           task.get("result") or status)
            elif status == "waiting_approval":
                pass  # lease reclaims if approval never comes
            else:
                queue.complete(
                    queued.idempotency_key,
                    {"task_id": task.get("id"), "status": status,
                     "result": task.get("result")})
            claimed.append({"goal": queued.goal, "status": status})
        return claimed

    def _resume_agents(self) -> dict:
        agents = getattr(self.panel, "agents", None)
        if agents is None:
            return {"status": "no_agent_runtime"}
        incomplete = agents.store.incomplete()
        if not incomplete:
            return {"status": "idle", "resumed": 0}
        resumable = [t for t in incomplete
                     if t.get("stage") in ("plan", "execute",
                                           "verify", "curate")
                     and isinstance(t.get("state"), dict)
                     and "_corrupt_state" not in t["state"]]
        stranded = [t for t in incomplete if t not in resumable]
        for task in stranded:
            self._notify_once(
                "Interrupted task needs a decision",
                f"'{task.get('goal', '')[:120]}' was interrupted "
                "before a stage checkpoint; JARVIS will not "
                "blindly re-run it. Re-issue it if still wanted.")
        if not resumable:
            return {"status": "stranded_only",
                    "stranded": len(stranded), "resumed": 0}
        if getattr(self, "_resuming_agents", False):
            return {"status": "already_resuming"}
        self._resuming_agents = True
        try:
            import asyncio
            results = asyncio.run(agents.resume_incomplete())
        finally:
            self._resuming_agents = False
        return {"status": "resumed", "resumed": len(results),
                "stranded": len(stranded),
                "results": [{"id": r.get("id"),
                             "status": r.get("status")}
                            for r in results]}

    def _idle_decision(self) -> dict:
        from friday.router.buddy import Presence, background_decision
        presence = None
        if self.presence_probe is not None:
            presence = self.presence_probe()
        if presence is None:
            presence = Presence()
            try:
                import psutil
                batt = psutil.sensors_battery()
                if batt is not None:
                    presence.on_battery = not batt.power_plugged
                    presence.plugged_in = bool(batt.power_plugged)
                    presence.battery_percent = int(batt.percent)
                presence.user_cpu_percent = psutil.cpu_percent(
                    interval=0.1)
            except Exception:
                pass
        decision = background_decision(
            presence, self.panel.router_service.budgets)
        return decision.to_dict()

    # -- status ------------------------------------------------------------------
    def state(self) -> str:
        if self.panel.kill.tripped:
            return "killed"
        if self.paused:
            return "paused"
        if self.running:
            return "running"
        return "stopped"

    def status(self) -> dict:
        panel = self.panel
        jobs = panel.scheduler.list()
        nxt = min((j.next_run for j in jobs if j.next_run),
                  default=None)
        return {
            "state": self.state(), "pid": os.getpid(),
            "started_at": self.started_at,
            "uptime_s": (round(self.clock() - self.started_at, 1)
                         if self.started_at else 0),
            "paused": self.paused, "killed": panel.kill.tripped,
            "orb": panel.orb_state.value,
            "lock_held": self.lock.held,
            "loops": self.supervisor.status(),
            "active_tasks": sum(
                1 for t in panel.tasks.values() if t.status in (
                    "queued", "running", "waiting_approval")),
            "pending_approvals": sum(
                1 for a in panel.approvals.values()
                if a.status == "pending"),
            "progress": self._progress_summary(),
            "jobs": len(jobs), "next_job_at": nxt,
            "watchers": sum(1 for j in jobs
                            if j.kind == "watch_file"),
            "maintenance": self.maintenance_state,
            "heartbeat_file": str(self.state_dir / "heartbeat.json"),
            "log_file": str(self.state_dir / "logs" / "daemon.log"),
            "events": self.events[-20:],
        }

    def _progress_summary(self) -> dict:
        tracker = getattr(self.panel, "progress", None)
        if tracker is None:
            return {"active": 0, "queued": 0,
                    "waiting_approval": 0, "orb_state": "idle"}
        try:
            snap = tracker.snapshot(include_finished=0)
            return {"active": snap["active"],
                    "queued": snap["queued"],
                    "waiting_approval": snap["waiting_approval"],
                    "orb_state": snap["orb_state"],
                    "current": (snap["tasks"][0]["goal"]
                                if snap["tasks"] else "")}
        except Exception:
            return {"active": 0, "queued": 0,
                    "waiting_approval": 0, "orb_state": "idle"}

    def orb_status(self) -> dict:
        """Tray/orb payload: one glance, no panel needed."""
        status = self.status()
        return {
            "state": status["state"], "orb": status["orb"],
            "label": {
                "running": "JARVIS running",
                "paused": "JARVIS paused",
                "killed": "JARVIS stopped (kill switch)",
                "stopped": "JARVIS not running",
            }[status["state"]],
            "pending_approvals": status["pending_approvals"],
            "active_tasks": status["active_tasks"],
            "progress": status.get("progress", {}),
            "next_job_at": status["next_job_at"],
            "actions": ["pause", "resume", "kill", "reset_kill",
                        "open_panel"],
        }

    def _write_heartbeat(self, state: Optional[str] = None) -> None:
        data = self.status()
        if state:
            data["state"] = state
        data["heartbeat_at"] = self.clock()
        try:
            _atomic_write_json(self.state_dir / "heartbeat.json",
                               data)
        except OSError as exc:
            self._log("heartbeat write failed: %s", exc)

    @staticmethod
    def read_heartbeat(state_dir: Path) -> Optional[dict]:
        path = Path(state_dir) / "heartbeat.json"
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None

    # -- events / logging -----------------------------------------------------------
    def _event(self, name: str, source: str) -> None:
        entry = {"event": name, "source": source,
                 "ts": self.clock()}
        self.events.append(entry)
        del self.events[:-100]
        self._log("%s via %s", name, source)

    def _on_loop_event(self, event: dict) -> None:
        self.events.append(event)
        del self.events[:-100]
        self._log("loop %s %s %s", event.get("loop"),
                  event.get("event"), redact(event.get("error", "")))

    def _log(self, message: str, *args) -> None:
        try:
            self.logger.info(redact(message % args if args
                                    else message))
        except Exception:
            pass
