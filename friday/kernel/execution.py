"""Ch 17/18/20 — GoalExecutionRuntime: execute kernel goals via the proven Operator.

The M1–M11 kernel could record a goal (``submit_goal`` → ``goal.created``) but
nothing executed it. This runtime is the missing link: it subscribes to
``goal.created`` and **delegates execution to the existing, proven Operator**
(injected as a factory), maps the ``OperatorOutcome`` into a
:class:`GoalExecutionRecord`, emits a single ``goal.completed`` / ``goal.failed``
lifecycle event, and records a completed-goal episode through an optional,
duck-typed memory sink.

Import boundary (Ch 52): this module imports ONLY ``friday.events``,
``friday.kernel.contracts``, and standard-library modules. It does NOT import
``friday.operator``, ``friday.memory``, ``friday.bridge``, or ``friday.executor``
— the Operator arrives as a factory and memory as a sink, injected by the wiring
layer. It contains no hardcoded application/site names or URLs (Axiom 15).
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

from friday.events.event import Event, make_event
from friday.kernel.contracts.runtime import RuntimeContract
from friday.exc_note import exc_note

RUNTIME_NAME = "goal_execution"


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
                 "sent", "achieved", "handled", "done",
                 "verified", "delivered", "published"):
        value, present = _get(name)
        if not present or value is None or value is True:
            continue
        if isinstance(value, str) and value.strip().lower() in (
                "true", "yes", "1", "ok", "success", "done"):
            continue
        if isinstance(value, (int, float)) and not isinstance(
                value, bool) and value == 1:
            continue
        # Corrupt verdicts ("banana"/2/[]) beside a completed
        # claim contradict it, not only explicit false.
        return True
    _failed = ("failed", "failure", "error", "unknown",
               "partial", "timeout", "timed_out", "blocked",
               "denied", "refused", "cancelled", "canceled",
               "incomplete", "unverified", "needs_repair",
               "unsuccessful", "undelivered", "not_done")
    for name in ("status", "state", "result_status"):
        value, present = _get(name)
        if present and value is not None \
                and not isinstance(value, str):
            return True
        if present and isinstance(value, str):
            norm = value.strip().lower().replace(
                "-", "_").replace(" ", "_").strip("._:")
            tokens = [t for t in norm.split("_") if t]
            if norm in _failed or any(
                    t in _failed or t == "fail"
                    for t in tokens):
                return True
    for name in ("blocked", "needs_repair", "truncated",
                 "timed_out", "partial", "failed", "captcha"):
        value, present = _get(name)
        if present and value is not False:
            return True
    for name in ("error", "errors", "exception"):
        value, present = _get(name)
        if present and value is not None and value is not False:
            if isinstance(value, str) and value.strip():
                return True
            if isinstance(value, (list, tuple, dict, set)) \
                    and value:
                return True
            if not isinstance(value, (str, list, tuple, dict,
                                      set)):
                return True  # exception object / error code
    return False


@dataclass(frozen=True)
class GoalExecutionRecord:
    """The outcome of executing one kernel goal via the Operator."""

    goal_id: str
    goal_text: str
    completed: bool
    summary: str = ""
    created_files: Tuple[str, ...] = ()
    error: str = ""

    def __post_init__(self):
        # Only exact True completes; "false"/1 is not success,
        # and a completed record carrying an error contradicts
        # itself: unknown, never fabricated success.
        object.__setattr__(
            self, "completed",
            self.completed is True
            and not (isinstance(self.error, str) and self.error.strip()))
        for attr in ("goal_id", "goal_text", "summary", "error"):
            value = getattr(self, attr)
            object.__setattr__(
                self, attr, value[:20000] if isinstance(value, str) else "")
        files = self.created_files
        object.__setattr__(self, "created_files", tuple(
            f for f in files if isinstance(f, str))[:100]
            if isinstance(files, (list, tuple)) else ())


class GoalExecutionRuntime(RuntimeContract):
    """Ch 17/18/20 — executes kernel goals by delegating to the proven Operator."""

    def __init__(
        self,
        operator_factory: Callable[[str], Any],
        *,
        memory_sink: Optional[Any] = None,
    ) -> None:
        # operator_factory: goal_text -> object exposing .run(goal) -> OperatorOutcome.
        # memory_sink: duck-typed object exposing .record_episode(dict) -> bool.
        self._operator_factory = operator_factory
        self._memory_sink = memory_sink
        self._kernel: Any = None
        self._executed_count = 0
        self._degraded_reasons: List[str] = []
        # Goal ids already executed: a replayed/duplicated
        # goal.created must never re-run consequential work.
        # Insertion-ordered: eviction drops the OLDEST ids,
        # never the just-claimed one (sorted-set eviction
        # dropped a new lexicographically-small id at once,
        # resurrecting it for duplicate execution).
        self._seen_goal_ids: "OrderedDict[str, None]" = OrderedDict()
        self._seen_lock = threading.Lock()
        self._fallback_tick = 0

    def _degrade(self, reason: str) -> None:
        try:
            from friday.secrets_text import redact as _redact
            text = _redact(str(reason))[:300]
        except Exception:  # noqa: BLE001
            text = "degraded (reason withheld)"
        self._degraded_reasons.append(text)
        del self._degraded_reasons[:-100]

    # ------------------------------------------------------------------ core

    def execute_goal(self, goal_id: str, goal_text: str) -> GoalExecutionRecord:
        """Build an operator via the factory, run it, map the outcome.

        Never raises: a factory or ``.run`` failure is captured as a record with
        ``completed=False`` and the error text.
        """
        if getattr(self, "_stopped", False) is not False:
            return GoalExecutionRecord(
                goal_id=goal_id, goal_text=goal_text, completed=False,
                error="runtime stopped/unknown; goal not executed")
        # Direct callers get the same validation as the event
        # path: an empty/corrupt id cannot be deduplicated, so
        # running it would allow duplicate consequential work.
        if not isinstance(goal_id, str) or not goal_id \
                or len(goal_id) > 200 \
                or not isinstance(goal_text, str) \
                or not goal_text.strip() or len(goal_text) > 20000:
            self._degrade("execute_goal_fields_malformed")
            return GoalExecutionRecord(
                goal_id=goal_id if isinstance(goal_id, str) else "",
                goal_text=goal_text if isinstance(goal_text, str) else "",
                completed=False,
                error="malformed goal id/text; goal not executed")
        # Atomic claim: check-and-add under one lock, or two
        # concurrent deliveries of one goal id both pass the
        # check and run consequential work twice.
        with self._seen_lock:
            if goal_id in self._seen_goal_ids:
                duplicate = True
            else:
                duplicate = False
                self._seen_goal_ids[goal_id] = None
                if len(self._seen_goal_ids) > 10000:
                    while len(self._seen_goal_ids) > 5000:
                        self._seen_goal_ids.popitem(last=False)
                    evicted = True
                else:
                    evicted = False
        if duplicate:
            self._degrade(f"duplicate_goal_execute:{goal_id}")
            return GoalExecutionRecord(
                goal_id=goal_id, goal_text=goal_text,
                completed=False,
                error="duplicate goal id; not re-executed")
        if evicted:
            self._degrade("seen_goal_ids_evicted")
        try:
            operator = self._operator_factory(goal_text)
            outcome = operator.run(goal_text)
        except Exception as exc:  # noqa: BLE001 — a failure is data, not a crash
            return GoalExecutionRecord(
                goal_id=goal_id,
                goal_text=goal_text,
                completed=False,
                error=exc_note(exc),
            )

        # Only exact True completes: "false"/1/unknown outcomes
        # are not fabricated success. Attribute access itself
        # can raise (property/descriptor): that is a failed
        # outcome record, never a crash out of execute_goal.
        try:
            completed = getattr(outcome, "completed", None) is True
            _summary = getattr(outcome, "summary", "")
            _created_raw = getattr(outcome, "created_files", ())
            _error_raw = getattr(outcome, "error", "")
        except Exception as exc:  # noqa: BLE001
            return GoalExecutionRecord(
                goal_id=goal_id, goal_text=goal_text, completed=False,
                error=f"outcome unreadable: {type(exc).__name__}")
        summary = _summary if isinstance(_summary, str) else ""
        try:
            summary = _redacted_bounded(summary, 200000)
        except Exception:  # noqa: BLE001
            summary = "[summary withheld]"
        created = _created_raw
        if isinstance(created, (list, tuple)):
            # An overlong path truncated to 1000 chars names a
            # different file: malformed evidence, not a file.
            created_files = tuple(
                f for f in created
                if isinstance(f, str) and f and len(f) <= 1000)[:100]
            if len(created_files) != len(created):
                completed = False
                self._degrade("created_files_malformed")
        elif created:
            # A bare string would iterate into per-character
            # "files"; malformed evidence voids completion.
            created_files = ()
            completed = False
            self._degrade("created_files_malformed")
        else:
            created_files = ()
        _error = _error_raw
        error = _error if isinstance(_error, str) else ""
        try:
            error = _redacted_bounded(error, 200000)
        except Exception:  # noqa: BLE001
            error = "[error withheld]"
        # Completed beside an explicit failure field (status
        # failed / blocked / ok=False / needs_repair / truncated)
        # contradicts itself, exactly like completed+error.
        try:
            if completed and _explicit_failure(outcome):
                completed = False
                self._degrade("outcome_completed_contradictory")
                if not error.strip():
                    error = "outcome contradicted its completion"
        except Exception:  # noqa: BLE001
            completed = False
        if completed and error.strip():
            # ok beside an error is contradictory, not success.
            completed = False
            self._degrade("outcome_completed_with_error")
        if not completed and not error:
            error = "goal did not complete (unverified outcome)"

        return GoalExecutionRecord(
            goal_id=goal_id,
            goal_text=goal_text,
            completed=completed,
            summary=summary[:4000],
            created_files=created_files,
            error=error[:1000],
        )

    # --------------------------------------------------------------- wiring

    @property
    def name(self) -> str:
        return RUNTIME_NAME

    def initialize(self, kernel: Any) -> None:
        """Store the kernel and subscribe to ``goal.created`` (Ch 52)."""
        if getattr(self, "_subscribed", False) is True and \
                getattr(self, "_kernel", None) is kernel:
            # Re-initializing would deliver every goal twice.
            self._stopped = False
            return
        if getattr(self, "_subscribed", False) is True and \
                getattr(self, "_kernel", None) is not None:
            # Already subscribed to another kernel: that
            # subscription stays live, so subscribing a second
            # kernel double-delivers goals and emits lifecycle
            # events to the wrong kernel. Keep the proven one.
            self._degrade("initialize_refused_other_kernel")
            return
        self._kernel = kernel
        self._stopped = False
        try:
            _sub = kernel.subscribe("goal.created", self._on_goal_created)
            if not _sub:
                # Not subscribed: goals would silently never run
                # behind a healthy-looking runtime.
                self._subscribed = False
                self._degrade("subscribe_failed: not subscribed")
            else:
                self._subscribed = True
        except Exception as exc:  # noqa: BLE001 — never break registration
            self._subscribed = False
            self._degrade(f"subscribe_failed: {exc_note(exc)}")

    def tick(self, logical_time: int) -> None:
        # Reactive runtime: all work is event-driven via _on_goal_created.
        return None

    def observe(self) -> List[Dict[str, Any]]:
        return []

    def receive(self, event: Event) -> None:
        # The kernel broadcasts every event to every runtime's receive(); this
        # runtime acts only on its explicit goal.created subscription, so
        # receive() is a no-op that never raises.
        return None

    def publish(self, event: Event) -> None:
        if self._kernel is not None:
            try:
                self._kernel.publish_event(event)
            except Exception as exc:  # noqa: BLE001
                self._degrade(f"publish_failed: {exc_note(exc)}")

    def checkpoint(self) -> Dict[str, Any]:
        # All seen ids (bounded at 10000 by execute/restore):
        # truncating here would resurrect executed goals after
        # a restore.
        _count = self._executed_count
        # Snapshot under the claim lock, insertion order kept
        # so restore evicts oldest-first, not by spelling.
        with self._seen_lock:
            _seen = [g for g in self._seen_goal_ids
                     if isinstance(g, str) and g
                     and len(g) <= 200]
        return {"executed_count": _count
                if isinstance(_count, int)
                and not isinstance(_count, bool)
                and 0 <= _count <= 10 ** 12 else 0,
                "seen_goal_ids": _seen}

    def restore(self, state: Dict[str, Any]) -> None:
        if not isinstance(state, dict):
            self._degrade("restore_state_malformed")
            return
        count = state.get("executed_count", 0)
        if isinstance(count, int) and not isinstance(count, bool) \
                and 0 <= count <= 10 ** 12:
            # Never move the count backwards.
            self._executed_count = max(self._executed_count, count)
        elif "executed_count" in state:
            self._degrade("restore_count_malformed")
        seen = state.get("seen_goal_ids")
        if "seen_goal_ids" in state and not isinstance(
                seen, (list, tuple)):
            # Corrupt seen-set reads as unknown, never as
            # "nothing executed yet".
            self._degrade("restore_seen_goal_ids_malformed")
        if isinstance(seen, (list, tuple)) and len(seen) > 10000:
            self._degrade("restore_seen_goal_ids_truncated")
        if isinstance(seen, (list, tuple)):
            # Restored seen-ids keep completed/cancelled goals
            # from resurrecting after a checkpoint restore.
            with self._seen_lock:
                for g in list(seen)[-10000:]:
                    if isinstance(g, str) and g and len(g) <= 200:
                        self._seen_goal_ids[g] = None
                        self._seen_goal_ids.move_to_end(g)
                _evicted = False
                while len(self._seen_goal_ids) > 10000:
                    self._seen_goal_ids.popitem(last=False)
                    _evicted = True
            if _evicted:
                self._degrade("seen_goal_ids_evicted")

    def shutdown(self) -> None:
        self._stopped = True

    def health(self) -> Dict[str, Any]:
        return {
            "name": RUNTIME_NAME,
            "status": "stopped" if getattr(self, "_stopped", False)
            is True else "degraded" if self._degraded_reasons
            or getattr(self, "_stopped", False) is not False
            else "ok",
            "executed_count": self._executed_count,
            "degraded_reasons": [r[:300] for r in
                                 self._degraded_reasons[-100:]
                                 if isinstance(r, str)]
            if isinstance(self._degraded_reasons, (list, tuple))
            else ["degraded_reasons_malformed"],
        }

    # ---- event handler (never raises into the tick loop) -------------------

    def _on_goal_created(self, event: Any) -> None:
        """Reflect a ``goal.created`` event into execution + lifecycle emission."""
        try:
            payload = getattr(event, "payload", None)
            if not isinstance(payload, dict):
                self._degrade("goal_created_payload_malformed")
                return
            goal_id = payload.get("goal_id")
            goal_text = payload.get("text")
            if not isinstance(goal_id, str) or not goal_id \
                    or len(goal_id) > 200 \
                    or not isinstance(goal_text, str) \
                    or not goal_text.strip() \
                    or len(goal_text) > 20000:
                self._degrade("goal_created_fields_malformed")
                return
            if getattr(self, "_stopped", False) is True:
                self._degrade("goal_created_after_shutdown")
                return
            if goal_id in self._seen_goal_ids:
                # Duplicate/replayed delivery: already executed
                # (or in flight); never re-run.
                self._degrade(f"duplicate_goal_created:{goal_id}")
                return
            record = self.execute_goal(goal_id, goal_text)
            self._executed_count += 1

            # SUSPENSION CHECKPOINT — honor a cooperative interrupt before the
            # goal's lifecycle is finalized. The unit of work is already complete
            # here, so waiting loses nothing and repeats nothing; resuming simply
            # continues to the lifecycle emission.
            self._await_resume(goal_id)

            if record.completed:
                self._emit(
                    "goal.completed",
                    {
                        "goal_id": record.goal_id,
                        "summary": record.summary,
                        "created_files": list(record.created_files),
                        "completed": True,
                    },
                )
                self._record_episode(record)
            else:
                self._emit(
                    "goal.failed",
                    {"goal_id": record.goal_id, "error": record.error},
                )
        except Exception as exc:  # noqa: BLE001 — a handler must never break the loop
            self._degrade(f"on_goal_created_failed: {exc_note(exc)}")

    def _await_resume(self, goal_id: str, timeout: float = 300.0) -> bool:
        """Block while ``goal_id`` is suspended, up to ``timeout`` seconds.

        Duck-typed against the kernel's ``is_goal_suspended``: a kernel without the
        capability (or an error asking it) means "not suspended", so this is inert
        rather than fragile. Returns True if a suspension was actually waited out.

        The bound exists so a goal suspended and never resumed cannot pin a thread
        forever; hitting it is recorded as a degraded reason rather than ignored.
        """
        kernel = self._kernel
        if kernel is None:
            return False
        probe = getattr(kernel, "is_goal_suspended", None)
        if not callable(probe):
            return False

        import math

        # A non-finite timeout must not pin this thread forever
        # (poll14): NaN/negative waits not at all, infinity is
        # clamped to the same ceiling friday.polling uses.
        try:
            _nan = math.isnan(float(timeout)) if isinstance(
                timeout, (int, float)) else True
        except OverflowError:
            _nan = True  # huge int: corrupt, wait not at all
        if not isinstance(timeout, (int, float)) \
                or isinstance(timeout, bool) or _nan or timeout < 0:
            timeout = 0.0
        elif timeout > 3600.0:
            timeout = 3600.0
        # Bounded poll (dom15): same timeout/interval and
        # degraded-reason semantics as the hand loop it
        # replaces; a probe error stops the wait as before.
        from friday.polling import poll_until

        state = {"waited": False, "failed": False}

        def _check():
            try:
                raw = probe(goal_id)
            except Exception as exc:  # noqa: BLE001
                self._degrade(
                    f"suspend_check_failed: {exc_note(exc)}")
                state["failed"] = True
                return True, None
            if not isinstance(raw, bool):
                # Corrupt probe ("false"/0/None) is unknown,
                # never "not suspended" and never a wait.
                self._degrade("suspend_check_malformed")
                state["failed"] = True
                return True, None
            suspended = raw
            if suspended:
                state["waited"] = True
            return not suspended, None

        outcome = poll_until(
            _check, timeout_s=timeout, interval_s=0.02)
        if outcome.timed_out and not state["failed"]:
            self._degrade(
                f"suspend_wait_timeout: goal {goal_id} still "
                f"suspended after {timeout:.0f}s")
        return state["waited"]

    def _record_episode(self, record: GoalExecutionRecord) -> None:
        """Record a completed goal via the optional sink; never raises."""
        sink = self._memory_sink
        if sink is None:
            return
        try:
            result = sink.record_episode(
                {
                    "goal_id": record.goal_id,
                    "goal": record.goal_text,
                    "summary": record.summary,
                    "created_files": list(record.created_files),
                    "completed": record.completed,
                }
            )
            if result is not True and result is not None:
                self._degrade("record_episode_reported_failure")
        except Exception as exc:  # noqa: BLE001 — memory failures never break execution
            self._degrade(f"record_episode_failed: {exc_note(exc)}")

    def _emit(self, event_type: str, payload: Dict[str, Any]) -> None:
        """Publish a lifecycle event via the kernel; never raises into the loop."""
        if self._kernel is None:
            return
        try:
            self._kernel.publish_event(
                make_event(
                    event_type=event_type,
                    source=RUNTIME_NAME,
                    logical_time=self._next_logical_time(),
                    payload=payload,
                )
            )
        except Exception as exc:  # noqa: BLE001
            self._degrade(f"emit_failed: {exc_note(exc)}")

    def _next_logical_time(self) -> int:
        try:
            raw = self._kernel.health().get("tick", 0)
            if isinstance(raw, bool) or not isinstance(raw, int) \
                    or raw < 0 or raw > 2 ** 62:
                raise TypeError("tick malformed")
            tick = raw + 1
        except Exception as exc:
            self._degrade(
                f"logical_time_unknown:{type(exc).__name__}")
            tick = 0
        # Monotonic: never re-issue a logical time.
        self._fallback_tick = max(
            getattr(self, "_fallback_tick", 0) + 1, tick)
        return self._fallback_tick
