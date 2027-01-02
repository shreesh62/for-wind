"""Ch 20 — CognitiveKernel: the singleton authority over global state.

Pure infrastructure: no LLMs, no browser, no cognition. Owns the clock,
event bus, event store, scheduler, checkpoints, and registered runtimes.
Goals are stubs in M1 (created/tracked, never executed).
"""

from __future__ import annotations

import logging
import threading
import uuid
from typing import Any, Dict, List, Optional

from friday.events.bus import EventBus
from friday.events.event import Event, make_event
from friday.events.store import EventStore
from friday.kernel.checkpoint import CheckpointManager
from friday.kernel.clock import CognitiveClock
from friday.kernel.contracts.runtime import RuntimeContract
from friday.kernel.scheduler import CognitiveScheduler

logger = logging.getLogger(__name__)

KERNEL_SOURCE = "kernel"


def _redacted_bounded(value, limit):
    """Local copy (kernel import boundary): redact before
    truncating, bounded window, partial secret token dropped."""
    if not isinstance(value, str) or isinstance(limit, bool) \
            or not isinstance(limit, int) or limit <= 0:
        return ""
    import re as _re
    window = value[:limit + 1024]
    parts = _re.split(r"(\s+)", window)
    window = "".join(
        part[:1000] if len(part) > 1000 and not part.isspace()
        else part for part in parts)
    try:
        from friday.secrets_text import redact as _redact
        result = _redact(window)[:limit]
    except Exception:  # noqa: BLE001
        return ""
    if len(value) > limit and result and not result[-1].isspace():
        tail = result.rsplit(None, 1)[-1]
        if any(ch.isdigit() for ch in tail) or \
                any(ch in tail for ch in "-_=/+:@"):
            result = result[:len(result) - len(tail)].rstrip()
    return result


def _explicit_failure(record):
    """Local copy (kernel import boundary): explicit failure
    fields beside a success claim contradict it."""
    def _get(name):
        if isinstance(record, dict):
            return record.get(name), name in record
        try:
            value = getattr(record, name, None)
        except Exception:  # noqa: BLE001
            return None, True
        if callable(value):
            return None, False
        return value, hasattr(record, name)

    for name in ("ok", "success", "is_success", "completed",
                 "sent", "achieved", "handled"):
        value, present = _get(name)
        # A present success field must say True exactly:
        # "banana"/2/"yes" beside a completion claim is a
        # corrupt verdict, not a yes.
        if present and value is not None and value is not True:
            return True
    for name in ("status", "state", "result_status"):
        value, present = _get(name)
        if present and isinstance(value, str) and \
                value.strip().lower() in (
                    "failed", "failure", "error", "unknown",
                    "partial", "timeout", "timed_out", "blocked",
                    "denied", "refused", "cancelled", "canceled",
                    "incomplete", "unverified", "needs_repair",
                    "missing", "offline", "not_found", "stale",
                    "expired", "invalid", "crashed", "gone",
                    "absent", "unreachable", "disconnected",
                    "forbidden", "unauthorized", "corrupt",
                    "broken", "dead", "lost", "halted",
                    "malformed", "not_available",
                    "needs_approval", "queued", "pending",
                    "running", "skipped", "landed_unknown"):
            return True
    for name in ("blocked", "needs_repair", "truncated", "timed_out"):
        value, present = _get(name)
        if present and value is not False:
            return True
    for name in ("error_code", "exit_code", "returncode",
                 "failed_count", "failure_count",
                 "error_count"):
        value, present = _get(name)
        if present and value is not None and value != 0:
            return True
    value, present = _get("error")
    return present and value is not None and (
        (isinstance(value, str) and bool(value.strip()))
        or (isinstance(value, (list, tuple)) and bool(value))
        or value is True)


class CognitiveKernel:
    """Continuously running, event-driven kernel (FAS §20.19 public API)."""

    def __init__(
        self,
        store_path: str = "~/.friday/events/session.jsonl",
        event_store: Optional[EventStore] = None,
        auto_checkpoint_every: int = 0,
        tick_min_interval: float = 0.005,
        tick_max_interval: float = 0.25,
    ) -> None:
        self._clock = CognitiveClock()
        self._bus = EventBus()
        self._store = event_store or EventStore(store_path)
        self._checkpoints = CheckpointManager(
            self._store, self._snapshot_state, auto_checkpoint_every
        )
        self._scheduler = CognitiveScheduler(
            self._tick, min_interval=tick_min_interval, max_interval=tick_max_interval
        )
        self._runtimes: Dict[str, RuntimeContract] = {}
        self._goals: Dict[str, Dict[str, Any]] = {}
        self._suspended_goals: set = set()
        self._capability_requests: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.RLock()
        self._running = False
        self._degraded_reasons: List[str] = []
        self._persist_attempts = 0
        # Event-log damage already reported, so boot scan /
        # restore / health surface it exactly once per
        # distinct count instead of never (prod24-a) or
        # once per health poll.
        self._event_log_reported: set = set()

    # ------------------------------------------------------------------ API

    def _report_event_log_damage(self) -> None:
        """Surface skipped corrupt event-log lines as a
        degraded reason, exactly once per distinct count.

        The count used to live only in
        ``store.last_replay_skipped``: boot never replayed,
        so a damaged log started with health ok and the
        lost events were silent (prod24-a)."""
        skipped = getattr(
            self._store, "last_replay_skipped", None)
        if isinstance(skipped, bool) or not isinstance(
                skipped, int) or skipped <= 0:
            return
        reason = f"event_log_lines_skipped={skipped}"
        with self._lock:
            # Restore replaces the degraded list from the
            # checkpoint; a reason wiped there must surface
            # again, a reason still listed must not double.
            if reason in self._event_log_reported and \
                    reason in self._degraded_reasons:
                return
            self._event_log_reported.add(reason)
        self._degrade(reason)

    def start(self) -> None:
        with self._lock:
            if self._running is True:
                return
            self._running = True
        # Boot scan of the existing log (streaming, no
        # state applied): corrupt/duplicate/tampered lines
        # degrade health visibly instead of booting clean
        # over lost history. A linked/wrong-type log now
        # heals aside and restarts empty (prod31-a, the
        # ledger shape); that lost history still degrades
        # health this boot, exactly once. A log that
        # cannot heal stays unreadable-degraded, never a
        # silent ok or a boot crash.
        _recovery = getattr(
            self._store, "last_recovery", "")
        if isinstance(_recovery, str) and _recovery:
            _reason = "event_log_recovered"
            with self._lock:
                _fresh = _reason not in \
                    self._event_log_reported
                self._event_log_reported.add(_reason)
            if _fresh:
                self._degrade(_reason)
        try:
            scan = getattr(self._store, "scan_corrupt", None)
            if callable(scan):
                scan()
            self._report_event_log_damage()
        except Exception as exc:  # noqa: BLE001
            reason = (f"event_log_unreadable:"
                      f"{type(exc).__name__}")
            with self._lock:
                fresh = reason not in self._event_log_reported
                self._event_log_reported.add(reason)
            if fresh:
                self._degrade(reason)
        try:
            self._emit("kernel.started", {})
            self._scheduler.start()
        except Exception:
            # Not a zombie "running" kernel with no scheduler:
            # roll back so a retry can actually start.
            with self._lock:
                self._running = False
            self._degrade("kernel_start_failed")
            raise

    def shutdown(self) -> None:
        with self._lock:
            if self._running is False and not getattr(
                    self._scheduler, "running", False):
                return
            self._running = False
        try:
            stopped = self._scheduler.stop()
        except Exception as exc:  # noqa: BLE001
            stopped = False
            self._degrade(
                f"scheduler_stop_failed:{type(exc).__name__}")
        if stopped is not True:
            # Scheduler thread may still tick runtimes: say so.
            self._degrade("scheduler_stop_unverified")
        for runtime in list(self._runtimes.values()):
            try:
                _shutdown_result = runtime.shutdown()
                if _shutdown_result is not True and \
                        _shutdown_result is not None:
                    self._degrade("runtime_shutdown_failed")
            except Exception as exc:  # noqa: BLE001
                logger.warning("Runtime shutdown failed: %s",
                               type(exc).__name__)
                self._degrade("runtime_shutdown_failed")
        self._emit("kernel.shutdown", {})

    def register_runtime(self, runtime: RuntimeContract) -> None:
        name = getattr(runtime, "name", None)
        if not isinstance(name, str) or not name or len(name) > 200:
            raise ValueError("runtime must have a non-empty string name")
        with self._lock:
            if any(rt is runtime for rt in self._runtimes.values()):
                # Same object under a mutated name would receive
                # and tick twice per event.
                raise ValueError("runtime already registered (same object)")
            if name in self._runtimes:
                # Replacing the registry entry while the old
                # runtime stays subscribed would double-deliver
                # every event (double execution).
                raise ValueError(f"runtime already registered: {name}")
            self._runtimes[name] = runtime
        try:
            _init = runtime.initialize(self)
            if _init is not True and _init is not None:
                raise RuntimeError(
                    "runtime initialize reported failure")
            _sub = self._bus.subscribe("*", runtime.receive)
            if not _sub:
                raise RuntimeError("runtime subscribe failed")
        except Exception:
            with self._lock:
                self._runtimes.pop(name, None)
            raise
        self._emit("kernel.runtime_registered", {"runtime": name})

    def submit_goal(self, goal_text: str, constraints: Optional[dict] = None) -> str:
        if not isinstance(goal_text, str) or not goal_text.strip() \
                or len(goal_text) > 20000:
            raise ValueError("goal_text must be a non-empty string "
                             "of at most 20000 characters")
        if constraints is not None and (
                not isinstance(constraints, dict)
                or len(constraints) > 100):
            raise ValueError("constraints must be a bounded dict or None")
        goal_id = str(uuid.uuid4())
        with self._lock:
            if len(self._goals) >= 10000:
                raise RuntimeError("goal registry full (10000)")
            self._goals[goal_id] = {
                "id": goal_id,
                "text": goal_text,
                "constraints": dict(constraints or {}),
                "state": "created",
            }
        self._emit("goal.created", {"goal_id": goal_id, "text": goal_text})
        return goal_id

    def interrupt_goal(self, goal_id: str, reason: str = "") -> bool:
        """Suspend an in-flight goal. Returns False for an unknown/terminal goal.

        Suspension is **cooperative**: it records the goal as suspended and emits
        ``goal.suspended``, and a runtime honors it at its next suspension
        checkpoint. Arbitrary in-progress work is not preempted mid-call — that
        cannot be done safely — so the granularity is the runtime's checkpoint, and
        no work is lost or repeated because the checkpoint sits between units of
        work rather than inside one.
        """
        if not isinstance(goal_id, str) or not goal_id:
            return False
        with self._lock:
            goal = self._goals.get(goal_id)
            if goal is None or goal.get("state") in (
                    "completed", "failed", "abandoned", "unknown"):
                return False
            if goal_id in self._suspended_goals:
                return True
            self._suspended_goals.add(goal_id)
        try:
            safe_reason = _redacted_bounded(reason, 500)
        except Exception:  # noqa: BLE001
            safe_reason = ""
        self._emit("goal.suspended",
                   {"goal_id": goal_id, "reason": safe_reason})
        return True

    def resume_goal(self, goal_id: str) -> bool:
        """Resume a suspended goal. Returns False when it was not suspended."""
        if not isinstance(goal_id, str) or not goal_id:
            return False
        with self._lock:
            goal = self._goals.get(goal_id)
            if goal is None:
                # Unknown goal: resuming it would fabricate work.
                self._suspended_goals.discard(goal_id)
                return False
            if goal.get("state") in (
                    "completed", "failed", "abandoned", "unknown"):
                # Terminal/unknown goals never resurrect.
                self._suspended_goals.discard(goal_id)
                return False
            if goal_id not in self._suspended_goals:
                return False
        # Emit BEFORE clearing the suspension (apply_event
        # clears it after the append): a runtime waiting at
        # its checkpoint must never finalize the goal before
        # goal.resumed is durably recorded.
        self._emit("goal.resumed", {"goal_id": goal_id})
        return True

    def is_goal_suspended(self, goal_id: str) -> bool:
        """Whether ``goal_id`` is currently suspended (runtime checkpoint query)."""
        if not isinstance(goal_id, str):
            return False
        with self._lock:
            return goal_id in self._suspended_goals

    def submit_observation(self, observation: dict) -> None:
        if not isinstance(observation, dict) or len(observation) > 200:
            raise ValueError("observation must be a bounded dict")
        self._emit("observation.received", dict(observation))

    def subscribe(self, pattern: str, handler) -> str:
        """Subscribe a handler to kernel events (fnmatch pattern)."""
        if not isinstance(pattern, str) or not pattern \
                or len(pattern) > 500 or not callable(handler):
            raise ValueError("subscribe needs a pattern and a callable")
        return self._bus.subscribe(pattern, handler)

    def unsubscribe(self, subscription_id: str) -> bool:
        """Remove a subscription made via subscribe()."""
        if not isinstance(subscription_id, str):
            return False
        return self._bus.unsubscribe(subscription_id) is True

    def publish_event(self, event: Event) -> None:
        """Publish an externally-constructed event through the kernel."""
        if not isinstance(getattr(event, "event_type", None), str) \
                or not event.event_type \
                or len(event.event_type) > 200 \
                or not isinstance(getattr(event, "payload", None), dict) \
                or len(event.payload) > 200:
            raise ValueError("event must have event_type and dict payload")
        self._clock.update(event.logical_time)
        self._persist_and_route(event)

    def query_world(self) -> dict:
        logical, wall = self._clock.now()
        return {"logical_time": logical, "wall_time": wall, "runtimes": list(self._runtimes)}

    def query_goals(self) -> List[dict]:
        with self._lock:
            return [dict(g) for g in self._goals.values()]

    def request_capability(self, capability: str, params: Optional[dict] = None) -> str:
        if not isinstance(capability, str) or not capability.strip() \
                or len(capability) > 200:
            raise ValueError("capability must be a non-empty string")
        if params is not None and (
                not isinstance(params, dict) or len(params) > 100):
            raise ValueError("params must be a bounded dict or None")
        request_id = str(uuid.uuid4())
        with self._lock:
            if len(self._capability_requests) >= 10000:
                raise RuntimeError("capability request registry full")
            self._capability_requests[request_id] = {
                "id": request_id,
                "capability": capability,
                "params": dict(params or {}),
                "state": "pending",
            }
        self._emit(
            "capability.requested",
            {"request_id": request_id, "capability": capability},
        )
        return request_id

    def checkpoint(self) -> str:
        logical, _ = self._clock.now()
        path = self._checkpoints.save(logical)
        self._emit("kernel.checkpoint", {"path": path})
        return path

    def restore(self, path: str) -> None:
        state, logical_time = self._checkpoints.load(path)
        if not isinstance(state, dict):
            raise ValueError("checkpoint state is not a dict")
        # Validate/salvage entry by entry: one malformed goal
        # must not crash restore or resurrect terminal work.
        goals: Dict[str, Dict[str, Any]] = {}
        raw_goals = state.get("goals", [])
        if "goals" in state and not isinstance(
                raw_goals, (list, tuple)):
            # Corrupt section is unknown state, not an empty
            # registry: preserve current goals and say degraded.
            self._degrade("restore_goals_malformed")
            with self._lock:
                goals = {gid: dict(g) for gid, g in
                         self._goals.items()
                         if isinstance(g, dict)}
        _known_states = ("created", "active", "suspended",
                         "completed", "failed", "abandoned")
        if isinstance(raw_goals, (list, tuple)):
            if len(raw_goals) > 10000:
                self._degrade("restore_goals_truncated")
            _dropped_goals = 0
            for g in raw_goals[:10000]:
                if not (isinstance(g, dict) and isinstance(
                        g.get("id"), str) and g["id"]
                        and len(g["id"]) <= 200):
                    _dropped_goals += 1
                if isinstance(g, dict) and isinstance(
                        g.get("id"), str) and g["id"] \
                        and len(g["id"]) <= 200:
                    if g["id"] in goals:
                        # Duplicate id in a corrupt checkpoint:
                        # first (possibly terminal) record wins;
                        # a later duplicate must not resurrect it.
                        self._degrade("restore_duplicate_goal_id")
                        continue
                    entry = dict(list(g.items())[:50])
                    if entry.get("state") not in _known_states:
                        entry["state"] = "unknown"
                    if not isinstance(entry.get("text"), str):
                        entry["text"] = ""
                    else:
                        entry["text"] = entry["text"][:20000]
                    goals[g["id"]] = entry
            if _dropped_goals:
                self._degrade("restore_goal_entries_dropped")
        suspended = set()
        raw_suspended = state.get("suspended_goals", [])
        if "suspended_goals" in state and not isinstance(
                raw_suspended, (list, tuple)):
            self._degrade("restore_suspended_malformed")
            with self._lock:
                suspended = set(self._suspended_goals)
        if isinstance(raw_suspended, (list, tuple)):
            for gid in raw_suspended[:10000]:
                goal = goals.get(gid) if isinstance(gid, str) else None
                if goal is not None and goal.get("state") not in (
                        "completed", "failed", "abandoned"):
                    suspended.add(gid)
        requests: Dict[str, Dict[str, Any]] = {}
        raw_requests = state.get("capability_requests", [])
        if "capability_requests" in state and not isinstance(
                raw_requests, (list, tuple)):
            self._degrade("restore_requests_malformed")
            with self._lock:
                requests = {rid: dict(r) for rid, r in
                            self._capability_requests.items()
                            if isinstance(r, dict)}
        if isinstance(raw_requests, (list, tuple)):
            if len(raw_requests) > 10000:
                self._degrade("restore_requests_truncated")
            for r in raw_requests[:10000]:
                if isinstance(r, dict) and isinstance(
                        r.get("id"), str) and r["id"] \
                        and len(r["id"]) <= 200 \
                        and r["id"] not in requests:
                    requests[r["id"]] = dict(list(r.items())[:50])
        raw_degraded = state.get("degraded_reasons", [])
        if "degraded_reasons" in state and not isinstance(
                raw_degraded, (list, tuple)):
            # A corrupt degraded list must not wipe the record
            # and read as a clean kernel.
            self._degrade("restore_degraded_malformed")
            with self._lock:
                degraded = list(self._degraded_reasons)
        else:
            degraded = [d[:300] for d in raw_degraded
                        if isinstance(d, str)][-100:] \
                if isinstance(raw_degraded, (list, tuple)) else []
            if isinstance(raw_degraded, (list, tuple)) and \
                    len(degraded) != min(len(raw_degraded), 100):
                degraded.append("restore_degraded_entries_dropped")
        # Validate clock BEFORE mutating any state: a corrupt
        # checkpoint must not half-restore then raise.
        from friday.kernel.clock import _valid_logical
        clock_state = state.get("clock", {"logical": logical_time})
        if not isinstance(clock_state, dict) \
                or "logical" not in clock_state:
            raise ValueError("checkpoint clock state malformed")
        _valid_logical(clock_state["logical"])
        _valid_logical(logical_time)
        with self._lock:
            # Merge, never blindly replace: a goal that reached
            # a terminal state after the checkpoint must not
            # be resurrected by restoring the older snapshot.
            for gid, current in self._goals.items():
                if current.get("state") in (
                        "completed", "failed", "abandoned"):
                    goals[gid] = current
                    suspended.discard(gid)
            self._goals = goals
            self._suspended_goals = suspended
            self._capability_requests = requests
            self._degraded_reasons = degraded
        self._clock.restore(clock_state)
        _replay = self._store.replay(
            from_logical_time=logical_time)
        # Corrupt lines skipped by this replay are lost
        # history: degrade, not just a count (prod24-a).
        self._report_event_log_damage()
        for event in _replay:
            try:
                self._clock.update(event.logical_time)
            except Exception:  # noqa: BLE001 - corrupt replay row
                self._degrade("replay_event_time_malformed")
                continue
            self._apply_event(event)
        raw_runtimes = state.get("runtimes", {})
        if "runtimes" in state and not isinstance(raw_runtimes, dict):
            self._degrade("restore_runtimes_malformed")
        if isinstance(raw_runtimes, dict):
            if len(raw_runtimes) > 200:
                self._degrade("restore_runtimes_truncated")
            for name, runtime_state in list(
                    raw_runtimes.items())[:200]:
                runtime = self._runtimes.get(name) \
                    if isinstance(name, str) else None
                if runtime is None:
                    self._degrade("restore_runtime_missing")
                    continue
                if not isinstance(runtime_state, dict) or \
                        "__checkpoint_error__" in runtime_state:
                    self._degrade(
                        f"runtime_restore_unknown:{name}")
                    continue
                try:
                    _restore_result = runtime.restore(runtime_state)
                    if _restore_result is not True and \
                            _restore_result is not None:
                        self._degrade(
                            f"runtime_restore_failed:{name}")
                except Exception as exc:  # noqa: BLE001
                    self._degrade(
                        f"runtime_restore_failed:{name}:"
                        f"{type(exc).__name__}")

    def health(self) -> dict:
        # A replay done outside restore/start (or damage
        # found since) still degrades health exactly once,
        # never ok beside a nonzero skipped count.
        self._report_event_log_damage()
        logical, wall = self._clock.now()
        with self._lock:
            degraded = list(self._degraded_reasons)
        tick_errors = getattr(self._scheduler, "tick_errors", None)
        if isinstance(tick_errors, int) and not isinstance(
                tick_errors, bool) and 0 < tick_errors <= 10 ** 12:
            degraded.append(f"tick_errors={tick_errors}")
        elif tick_errors not in (0, None):
            degraded.append("tick_errors_unknown")
        store_lag = self._store_lag()
        if store_lag:
            degraded.append(f"event_store_lag={store_lag}")
        # _store_lag may itself record a degradation; re-read
        # so health never says ok beside a recorded reason.
        with self._lock:
            for reason in self._degraded_reasons:
                if reason not in degraded:
                    degraded.append(reason)
        runtimes_health = {
            name: self._safe_runtime_health(rt)
            for name, rt in list(self._runtimes.items())[:200]
        }
        for _name, _health in runtimes_health.items():
            _status = _health.get("status") \
                if isinstance(_health, dict) else None
            _rt_degraded = _health.get("degraded_reasons") \
                if isinstance(_health, dict) else None
            if _status not in ("ok", "healthy", "running") or \
                    (isinstance(_rt_degraded, (list, tuple))
                     and len(_rt_degraded) > 0):
                # A runtime reporting error/stopped/degraded (or
                # no recognisable status) is not overall ok.
                reason = f"runtime_health:{_name}:{_status}"
                if reason not in degraded:
                    degraded.append(reason[:300])
        return {
            "status": "degraded" if degraded else "ok",
            "running": self._running is True,
            "tick": logical,
            "wall_time": wall,
            "runtimes": runtimes_health,
            "degraded_reasons": degraded,
            "handler_errors": self._bus.error_count
            if isinstance(getattr(self._bus, "error_count", None), int)
            and not isinstance(self._bus.error_count, bool)
            and 0 <= self._bus.error_count <= 10 ** 12 else None,
        }

    def _degrade(self, reason: str) -> None:
        try:
            from friday.secrets_text import redact as _redact
            text = _redact(str(reason))[:300]
        except Exception:  # noqa: BLE001
            text = "degraded (reason withheld)"
        with self._lock:
            self._degraded_reasons.append(text)
            del self._degraded_reasons[:-100]

    # ------------------------------------------------------------- internal

    def _emit(self, event_type: str, payload: dict, parent_id: Optional[str] = None) -> Event:
        event = make_event(
            event_type=event_type,
            source=KERNEL_SOURCE,
            logical_time=self._clock.tick(),
            payload=payload,
            parent_id=parent_id,
        )
        self._persist_and_route(event)
        return event

    def _persist_and_route(self, event: Event) -> None:
        with self._lock:
            self._persist_attempts += 1
        try:
            self._store.append(event)
        except Exception:  # noqa: BLE001 - persistence loss degrades, never crashes
            logger.warning("EventStore append failed")
            with self._lock:
                self._degrade(f"store_append_failed:{event.event_type}")
        try:
            self._checkpoints.notify_event(event.logical_time)
        except Exception:  # noqa: BLE001
            logger.warning("Checkpoint notify failed")
            self._degrade(
                f"checkpoint_notify_failed:{event.event_type}")
        try:
            self._apply_event(event)
        except Exception:  # noqa: BLE001
            logger.warning("Apply event failed")
            self._degrade(f"apply_event_failed:{event.event_type}")
        try:
            self._bus.publish(event)
        except Exception:  # noqa: BLE001
            logger.warning("Event bus publish failed")
            self._degrade(f"bus_publish_failed:{event.event_type}")

    def _apply_event(self, event: Event) -> None:
        """Rebuild kernel-owned state from an event (used live and in replay)."""
        if not isinstance(getattr(event, "payload", None), dict):
            return
        if event.event_type == "goal.created":
            goal_id = event.payload.get("goal_id")
            if isinstance(goal_id, str) and goal_id \
                    and len(goal_id) <= 200:
                with self._lock:
                    if len(self._goals) >= 10000 \
                            and goal_id not in self._goals:
                        self._degrade("goal_registry_full_event")
                        return
                    self._goals.setdefault(
                        goal_id,
                        {
                            "id": goal_id,
                            "text": event.payload.get("text", "")[:20000]
                            if isinstance(
                                event.payload.get("text"), str)
                            else "",
                            "constraints": {},
                            "state": "created",
                        },
                    )
            return

        # Terminal lifecycle is kernel-owned state too: without
        # recording it, a completed goal stayed "created"
        # forever -- interruptible, resumable, and resurrectable
        # by checkpoint restore/replay.
        if event.event_type in ("goal.completed", "goal.failed"):
            goal_id = event.payload.get("goal_id")
            if not isinstance(goal_id, str) or not goal_id \
                    or len(goal_id) > 200:
                return
            # A completed event whose payload denies completion
            # (completed not True, or an error riding along) is
            # contradictory: record unknown, never completed.
            _contradictory = event.event_type == "goal.completed" and (
                ("completed" in event.payload
                    and event.payload.get("completed") is not True)
                or _explicit_failure(event.payload))
            with self._lock:
                goal = self._goals.get(goal_id)
                if goal is not None and goal.get("state") not in (
                        "completed", "failed", "abandoned"):
                    # Terminal is terminal: a late duplicate/
                    # contradictory lifecycle event (executor
                    # finishing after kill/failure) must not
                    # overwrite the recorded outcome.
                    goal["state"] = ("unknown" if _contradictory
                                     else "completed"
                                     if event.event_type
                                     == "goal.completed"
                                     else "failed")
                self._suspended_goals.discard(goal_id)
            return

        # Suspension is part of kernel-owned goal state, so it is rebuilt on replay
        # too: restoring a crashed session must not lose the fact that a goal was
        # suspended (which would silently resume work the user paused).
        if event.event_type in ("goal.suspended", "goal.resumed"):
            goal_id = event.payload.get("goal_id")
            if not isinstance(goal_id, str) or not goal_id:
                return
            suspended = event.event_type == "goal.suspended"
            with self._lock:
                goal = self._goals.get(goal_id)
                if goal is None:
                    # Unknown goal: do not invent suspension
                    # state for work the kernel never created.
                    return
                if goal.get("state") in (
                        "completed", "failed", "abandoned"):
                    self._suspended_goals.discard(goal_id)
                    return
                goal["state"] = "suspended" if suspended else "active"
                if suspended:
                    self._suspended_goals.add(goal_id)
                else:
                    self._suspended_goals.discard(goal_id)

    def _tick(self) -> bool:
        logical = self._clock.tick()
        had_work = False
        for runtime in list(self._runtimes.values()):
            try:
                # Only an explicit True is work.  The old code
                # counted "a runtime exists" as work, pinning
                # the scheduler at its 5ms floor forever --
                # 200 wakeups/s idle beside the user, for a
                # production runtime whose tick is a no-op
                # (event-driven).  Idle now backs off to the
                # scheduler's max interval.
                if runtime.tick(logical) is True:
                    had_work = True
            except Exception:  # noqa: BLE001
                try:
                    rname = runtime.name
                except Exception:  # noqa: BLE001
                    rname = "unknown"
                logger.warning("Runtime tick failed: %s", str(rname)[:80])
                self._degrade(f"runtime_tick_failed:{rname}")
        return had_work

    def _snapshot_state(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "clock": self._clock.serialize(),
                "goals": [dict(g) for g in self._goals.values()],
                "suspended_goals": sorted(self._suspended_goals),
                "capability_requests": [
                    dict(r) for r in self._capability_requests.values()
                ],
                "degraded_reasons": list(self._degraded_reasons),
                "runtimes": {
                    name: self._safe_runtime_checkpoint(rt)
                    for name, rt in self._runtimes.items()
                },
            }

    def _store_lag(self) -> int:
        """Events that were emitted but never durably persisted."""
        with self._lock:
            attempts = self._persist_attempts
        try:
            persisted = self._store.append_count
        except Exception as exc:
            # Health reads must not grow state unboundedly.
            reason = f"store_lag_unknown:{type(exc).__name__}"
            with self._lock:
                if reason not in self._degraded_reasons:
                    self._degraded_reasons.append(reason)
                    del self._degraded_reasons[:-100]
            return attempts
        if isinstance(persisted, bool) or not isinstance(
                persisted, int) or persisted < 0:
            reason = "store_lag_unknown:malformed_count"
            with self._lock:
                if reason not in self._degraded_reasons:
                    self._degraded_reasons.append(reason)
                    del self._degraded_reasons[:-100]
            return attempts
        return max(0, attempts - persisted)

    @staticmethod
    def _safe_runtime_health(runtime: RuntimeContract) -> Dict[str, Any]:
        try:
            health = runtime.health()
        except Exception as exc:
            return {"status": "error",
                    "error_type": type(exc).__name__}
        if not isinstance(health, dict):
            return {"status": "error",
                    "error_type": "malformed_health"}
        # Bound + redact: runtime health reaches status APIs.
        try:
            import math as _math
            from friday.secrets_text import redact as _redact

            def _value(v):
                if isinstance(v, str):
                    return _redact(v)[:500]
                if isinstance(v, bool) or v is None:
                    return v
                if isinstance(v, int):
                    return v if abs(v) <= 10 ** 12 else None
                if isinstance(v, float):
                    return v if _math.isfinite(v) else None
                return f"<{type(v).__name__}>"

            out = {}
            # Status/degraded_reasons must survive the key cap: a
            # degraded runtime hiding behind 30 filler keys is
            # not a clean runtime.
            _items = [(k, health[k]) for k in
                      ("status", "degraded_reasons") if k in health]
            _items += [(k, v) for k, v in health.items()
                       if k not in ("status", "degraded_reasons")]
            for k, v in _items[:30]:
                if not isinstance(k, str):
                    continue
                key = _redact(k)[:80] if len(k) <= 100000 else ""
                if key not in out:  # first wins; no status overwrite
                    if key == "degraded_reasons" and isinstance(
                            v, (list, tuple)):
                        # Flattening this to "<list>" hid a
                        # degraded runtime behind status ok.
                        out[key] = [_redact(r)[:300] for r in v[:20]
                                    if isinstance(r, str)] or (
                            ["degraded_reasons_malformed"] if v else [])
                    else:
                        out[key] = _value(v)
            return out
        except Exception:  # noqa: BLE001
            return {"status": "error",
                    "error_type": "health_redaction_failed"}

    @staticmethod
    def _safe_runtime_checkpoint(runtime: RuntimeContract) -> Dict[str, Any]:
        try:
            state = runtime.checkpoint()
            if not isinstance(state, dict):
                raise TypeError("checkpoint is not a dict")
            return state
        except Exception as exc:
            # Unknown runtime state is not an empty state
            # that a restore could silently apply.
            return {"__checkpoint_error__":
                    type(exc).__name__}
