"""One canonical kill-switch implementation for every route.

Before this module the kill existed in divergent copies:
panel ``POST /kill`` (tasks+progress+persist+cursor+voice),
daemon ``kill()`` (same minus cursor, different task claim),
conversation with no daemon (trip + three task states only:
no progress, persist, orb, cursor or voice stop), and reset
paths that disagreed on whether an explicit-failure return
from ``reset()`` counted.  Readers drifted too (truthiness
here, strict-bool there, ``kill=None`` clear in conversation
but unknown in the panel).  Copies that drift are how a kill
route silently stops blocking a lane.

Every route now delegates here:

- panel ``POST /kill`` / ``/kill/reset`` and
  ``POST /daemon/{kill,reset-kill}``
- daemon ``kill()`` / ``reset_kill()`` (conversation, CLI
  control file, panel daemon route)
- conversation kill / kill-reset with no daemon attached
- orb/status/singular/voice/scheduler/cloud readers via
  :func:`kill_blocked` / :func:`kill_value_blocked`

State itself is still the one ``KillSwitch`` instance the
panel wires into operator/windows/hardening/repair/voice/
heartbeat/lifecycle (durable marker, corrupt marker fails
closed as tripped; see ``friday.human.executor.KillSwitch``).
This module owns tripping/resetting it plus the cleanup that
must accompany every trip, and the strict reading of it.

Semantics preserved from the panel route (the strictest
copy): trip lands first and stands even when persistence
fails (reported as killed-now/not-durable, never masked);
cleanup steps are isolated so one failure cannot skip the
rest; a switch that refused to trip is not a killed panel;
reset only reports cleared when the switch verifiably reads
clear afterwards, and only then does the orb go idle.
Authorisation is unchanged: routes keep their auth and the
conversation reset keeps its confirmation; nothing here
widens who may trip or reset.
"""
from __future__ import annotations

import contextlib
import logging
import threading
from typing import Optional

log = logging.getLogger("jarvis.kill")

# Trip/reset return verdict is the shared verdict leaf, not a
# local copy: False/0/failure spellings and failure containers
# are failure, None (legacy doubles) and True are not.  The
# leaf is wider than the narrow copy this replaced (dicts,
# "blocked"/"timeout", unreadable values now count), which
# only makes durability/reset claims more conservative.
from friday.verdict import explicit_failure as _explicit_failure

ACTIVE_TASK_STATUSES = (
    "queued", "running", "waiting_approval", "paused",
    "blocked", "cancelling",
    # Prod29-d: the same live work under its other
    # status spellings (pending/scheduled/retrying/
    # in_progress/executing/active/awaiting-approval
    # and kin) escaped the sweep and the remainder
    # read complete while it still ran.
    "pending", "scheduled", "retrying", "waiting",
    "awaiting_approval", "awaiting", "needs_approval",
    "in_progress", "executing", "active", "starting",
    "resuming", "canceling", "stopping", "aborting",
    "killing", "terminating", "processing", "working",
    "busy", "held", "suspended", "interrupted",
    "restarting", "recovering", "clarify",
    "needs_choice", "needs_credential", "human_lane",
    # Prod30-d: queued/dispatched/leased,
    # awaiting-input, progress-gerund,
    # stalled/hung, takeover/yield and
    # staged/drafted spellings escaped the
    # sweep exactly like the prod29 set.
    "enqueued", "dispatched", "assigned", "claimed", "leased", "locked", "on_hold", "deferred", "delayed", "backoff", "cooldown", "throttled", "rate_limited", "awaiting_input", "awaiting_user", "needs_input", "needs_user", "waiting_user", "waiting_input", "input_required", "approval_pending", "pending_approval", "reviewing", "verifying", "validating", "checking", "confirming", "submitting", "uploading", "downloading", "installing", "updating", "syncing", "connecting", "reconnecting", "refreshing", "loading", "initializing", "preparing", "generating", "rendering", "compiling", "building", "deploying", "publishing", "saving", "backing_up", "restoring", "importing", "exporting", "converting", "analyzing", "scanning", "searching", "fetching", "retrieving", "dialing", "ringing", "calling", "talking", "listening", "speaking", "thinking", "planning", "reasoning", "tool_calling", "in_flight", "inflight", "outstanding", "unfinished", "incomplete", "finishing", "wrapping_up", "closing", "shutting_down", "sleeping", "hibernating", "frozen", "stalled", "hung", "hanging", "deadlocked", "spinning", "looping", "retry", "requeued", "rescheduled", "postponed", "snoozed", "background", "foreground", "takeover", "user_active", "human_active", "manual_control", "supervised", "pending_review", "under_review", "in_review", "awaiting_review", "needs_review", "pending_check", "awaiting_check", "needs_check", "ready_to_send", "staged", "drafted", "composed")
_TERMINAL_TASK_STATUSES = frozenset((
    "done", "completed", "complete", "finished",
    "failed", "failure", "error", "errored",
    "cancelled", "canceled", "killed", "refused",
    "denied", "rejected", "expired", "skipped",
    "superseded", "partial", "unverified", "unknown",
    "not_found", "stale", "idle", "ok", "success",
    "succeeded", "approved", "signed_in",
    # Prod30-d terminal spellings: a
    # successful/crashed/aborted/terminated/
    # stopped/timed-out/revoked/withdrawn/
    # purged/closed/resolved task is final
    # work, not an unknown remainder.
    "successful", "crashed", "aborted", "terminated", "stopped", "halted", "timed_out", "timeout", "revoked", "withdrawn", "abandoned", "discarded", "dropped", "purged", "deleted", "archived", "closed", "resolved", "solved", "voided", "annulled", "invalidated", "finalized", "sealed", "signed", "replaced", "merged", "consolidated", "duplicated"))


def _task_status_kind(status):
    """True active / False terminal / None unknown.

    Case/space/hyphen spellings ("RUNNING",
    " running ", "in-progress") are the same status;
    an unrecognised non-empty status is unknown work,
    never a provably complete remainder (prod29-d)."""
    if not isinstance(status, str) or not status.strip():
        return None
    folded = "_".join(
        status.strip().lower().replace("-", " ").split())
    if folded in ACTIVE_TASK_STATUSES:
        return True
    if folded in _TERMINAL_TASK_STATUSES:
        return False
    # Prod31-d status morphology: an awaiting/needs/
    # waiting head, a pending/needed/required/active
    # tail, a takeover/override tail or a gerund
    # token (compiling_code, connecting_to_server,
    # backing_up, taking_over and kin) is live work
    # under its next spelling, exactly like the
    # enumerated prod29/30 sets; a curated success
    # participle (delivered/paid/submitted and kin)
    # or a lapsed/forfeited/rescinded outcome is
    # final work.  Anything else stays unknown.
    _tokens = folded.split("_")
    if folded in (
            "admitted", "accepted", "acknowledged",
            "allocated", "armed", "live", "yielded",
            "intervention", "manual_override",
            "user_takeover", "human_takeover",
            # Prod32-d: started/start/begins/
            # commenced/resumed/restarted/reopened
            # and underway/mid-flight/preflight
            # work is live, not a remainder.
            "started", "start", "begins",
            "commenced", "resumed", "restarted",
            "reopened", "underway", "mid_flight",
            "preflight", "midflight"):
        return True
    # Prod32-d status morphology next: a
    # blocked/paused/held/suspended/frozen head
    # (blocked_captcha, paused_user), a
    # half/partly/partially/almost/nearly
    # done/complete tail, a step/phase/round/
    # attempt numbered stage or an ordinal
    # attempt is live work under its next
    # spelling.
    if _tokens[0] in (
            "blocked", "paused", "held",
            "suspended", "frozen") \
            or (_tokens[0] in (
                "half", "partly", "partially",
                "almost", "nearly")
                and _tokens[-1] in (
                    "done", "complete", "completed")) \
            or (_tokens[0] in (
                "step", "phase", "round", "attempt")
                and len(_tokens) > 1
                and _tokens[1].isdigit()) \
            or (len(_tokens) > 1
                and _tokens[-1] == "attempt"
                and _tokens[0] in (
                    "first", "second", "third",
                    "final", "last", "next")):
        return True
    if _tokens[0] in ("awaiting", "needs", "waiting") \
            or _tokens[-1] in (
                "pending", "needed", "required",
                "active", "takeover", "override",
                "intervening", "yielding") \
            or any(len(_t) > 4 and _t.endswith("ing")
                   and _t not in (
                       "king", "ring", "string",
                       "during", "morning", "evening")
                   for _t in _tokens):
        return True
    if folded in (
            "accomplished", "achieved", "answered",
            "applied", "attained", "authorised",
            "authorized", "billed", "booked",
            "bought", "built", "charged", "checked",
            "cleared", "committed", "confirmed",
            "created", "delivered", "deployed",
            "downloaded", "emailed", "exported",
            "filed", "granted", "imported",
            "installed", "issued", "launched",
            "logged_in", "messaged", "notified",
            "opened", "ordered", "paid", "posted",
            "printed", "published", "purchased",
            "refunded", "registered", "removed",
            "repaired", "replied", "reported",
            "reserved", "restored", "saved", "sent",
            "served", "settled", "shipped",
            "submitted", "synced", "transferred",
            "uninstalled", "updated", "upgraded",
            "uploaded", "verified", "waived",
            "written", "lapsed", "forfeited",
            "surrendered", "relinquished",
            "rescinded", "retracted", "overturned",
            "quashed", "vacated", "nullified",
            "disqualified", "ineligible",
            "scheduled_done",
            # Prod32-d terminal spellings: won/
            # lost/drawn/tied/conceded, void/
            # obsolete/deprecated/retired, split/
            # cloned/copied/moved/renamed/erased/
            # reset, backed-up/recovered/healed/
            # fixed/downgraded/reverted/undone/
            # redone and passed/pass are final.
            "won", "lost", "drawn", "tied",
            "conceded", "void", "obsolete",
            "deprecated", "retired", "split",
            "cloned", "copied", "moved", "renamed",
            "erased", "reset", "backed_up",
            "recovered", "healed", "fixed",
            "downgraded", "reverted", "undone",
            "redone", "passed", "pass"):
        return False
    return None


# -- strict reading ---------------------------------------------------

def _switch(panel):
    return getattr(panel, "kill", None)


def kill_tripped(panel) -> bool:
    """Only a real True is a tripped kill.  A raising or
    corrupt (``"false"``/1) state is not tripped for display;
    execution gates use :func:`kill_blocked`, which treats
    unknown as blocked."""
    try:
        return getattr(_switch(panel), "tripped", False) is True
    except Exception:
        return False


def kill_unknown(panel) -> bool:
    """Kill state unreadable (missing/corrupt): not clear.

    A panel always wires a kill switch, so ``kill=None`` on a
    panel is corrupt state, not "no switch installed" -- the
    conversation lane used to read it as clear while the
    panel blocked, which is exactly the drift this removes.
    """
    try:
        switch = _switch(panel)
        return switch is None or type(
            getattr(switch, "tripped", None)) is not bool
    except Exception:
        return True


def kill_blocked(panel) -> bool:
    return kill_tripped(panel) or kill_unknown(panel)


def kill_state(panel) -> Optional[bool]:
    """True tripped / False clear / None unknown.

    One read of the switch (run17): ``tripped`` may stat the
    durable marker file, and health/execution gates call this
    on hot paths -- composing kill_tripped()+kill_unknown()
    read it twice per call, and health then repeated it via
    daemon.state(), for eight filesystem stats per probe.
    """
    try:
        switch = _switch(panel)
        if switch is None:
            return None
        value = getattr(switch, "tripped", None)
    except Exception as exc:
        log.warning("kill state unreadable (%s)",
                    type(exc).__name__)
        return None
    if type(value) is not bool:
        return None
    return value


def kill_value_blocked(value, *, unwired_clear: bool = True,
                       errors: Optional[list] = None) -> bool:
    """Strict reading of a standalone kill value (voice loop /
    pipeline checker / operator switch).

    Only an exact False is clear.  ``None`` means unwired for
    standalone components (a VoiceLoop constructed without a
    kill in tests) and stays clear only when
    ``unwired_clear``; a wired-but-unreadable or contradictory
    value (``tripped=False`` beside ``killed=True``) blocks.

    A raising reader still blocks; when ``errors`` is given
    the typed diagnostic is appended there so callers can say
    *why* the state is unknown instead of reporting a plain
    trip (the terminal runner's kill detail).
    """
    if value is None:
        return not unwired_clear
    try:
        if isinstance(value, bool):
            return value is not False
        if callable(value):
            return value() is not False
        seen = False
        for attr in ("tripped", "killed", "is_set", "paused",
                     "kill_unknown", "paused_unknown",
                     "unknown", "stopped", "halted",
                     "cancelled", "canceled",
                     # Contradictory spellings beside a clear
                     # tripped=False must not read clear
                     # (deep-gaps2 C).
                     "emergency_stop", "kill_tripped",
                     "is_tripped", "is_paused", "blocked",
                     "disabled", "engaged",
                     # Prod29-d contradictory spellings:
                     # is_killed/stop_requested/abort/
                     # terminated beside a clear
                     # tripped=False read clear.
                     "is_killed", "kill_switch",
                     "emergency", "stop_requested",
                     "abort_requested",
                     "shutdown_requested",
                     "cancel_requested", "is_stopped",
                     "is_halted", "is_cancelled",
                     "is_canceled", "is_blocked",
                     "is_disabled", "is_engaged",
                     "tripped_state", "kill_state",
                     "stop", "abort", "shutdown",
                     "terminate", "terminated",
                     "is_terminated", "dead", "is_dead",
                     "tripped_flag", "kill_flag", "emergency_stop_active", "kill_active", "stop_active", "abort_active", "shutdown_active", "cancel_active", "halt_active", "pause_active", "paused_state", "blocked_state", "disabled_state", "engaged_state", "tripped_value", "kill_value", "stop_value", "abort_value", "halt_value", "emergency_value", "panic", "panic_button", "panic_state", "e_stop", "estop", "e_stop_active", "deadman", "deadman_switch", "deadman_active", "watchdog", "watchdog_tripped", "safety_stop", "safety_tripped", "interlock", "interlock_tripped", "lockout", "lockout_active", "frozen", "is_frozen", "suspended", "is_suspended", "offline", "is_offline", "disconnected", "is_disconnected", "unavailable", "is_unavailable"):
            if hasattr(value, attr):
                seen = True
                field = getattr(value, attr)
                if callable(field):
                    field = field()
                if field is not False:
                    return True
        # Prod31-d contradictory spellings next:
        # a kill/stop/abort/halt/cancel/shutdown/
        # emergency/panic/deadman/watchdog/
        # interlock/lockout/failsafe/inhibit/
        # quarantine stem joined to a flag/pending/
        # requested/active/engaged/state/value/
        # mode/latched/tripped tail (or an is_ head)
        # in the object's own state beside a clear
        # tripped=False reads blocked exactly like
        # the enumerated spellings above.  Only
        # instance state is judged, so methods and
        # stop_event-style locators stay untouched.
        _state = getattr(value, "__dict__", None)
        if isinstance(_state, dict):
            import re as _re
            _kill_attr = _re.compile(
                r"^(?:is_)?(?:kill|stop|abort|halt|"
                r"cancel|cancelled|canceled|shutdown|"
                r"emergency|panic|deadman|watchdog|"
                r"interlock|lockout|failsafe|inhibit|"
                r"inhibited|quarantine|quarantined|"
                r"isolation|containment|lockdown|"
                r"sealed|cordoned|fenced|walled|"
                r"airgap|airgapped|mains|supply|"
                r"isolated|latched|cutoff|blocked|"
                r"disabled|engaged|paused|locked|"
                r"frozen|offline|suspended|"
                r"unavailable|disconnected|tripped|"
                r"killed|stopped|halted|aborted|"
                r"terminated|guard|safety|breaker|"
                r"fuse|circuit|fail|cut|power|pause|"
                r"terminate|terminating|stopping|"
                r"cancelling|canceling|pausing|"
                r"blocking)"
                r"(?:_(?:flag|pending|requested|"
                r"active|engaged|state|value|mode|"
                r"latched|tripped|needed|required|"
                r"out|blown|open|cut|safe|off|stop))*$")
            for _name, _field in list(_state.items()):
                if not isinstance(_name, str) \
                        or _name.startswith("_"):
                    continue
                if _kill_attr.match(_name):
                    seen = True
                    if callable(_field):
                        _field = _field()
                    if _field is not False:
                        return True
        return not seen
    except Exception as exc:  # noqa: BLE001 - unknown blocks
        if errors is not None:
            try:
                from friday.exc_note import exc_note
                errors.append(exc_note(exc))
            except Exception:
                errors.append(type(exc).__name__)
        return True


def kill_switch_blocked(switch,
                        errors: Optional[list] = None) -> bool:
    """A wired switch object: anything but exact False blocks,
    including a missing switch (operator lanes are always
    wired in production; ``None`` there is corrupt)."""
    return kill_value_blocked(switch, unwired_clear=False,
                              errors=errors)


def execution_block_reason(panel) -> str:
    """Why an execution-bearing route must not run, or "".

    Paused is a block, not just unknown pause state
    (deep-gaps C): routes that relied on this gate alone
    (direct terminal, approvals, sign-in, escalation, ...)
    executed under a global pause while repair/terminal
    approval lanes special-cased it.  Read-only/status
    routes do not consult this gate and keep working
    paused; every execution-bearing route refuses.
    """
    state = kill_state(panel)
    if state is True:
        return "kill switch is tripped"
    if state is None:
        return "kill switch state is unknown; not executing"
    try:
        paused = getattr(panel, "paused", None)
    except Exception:
        paused = None
    if type(paused) is not bool:
        return "pause state is unknown; not executing"
    if paused is True:
        return "daemon is paused; not executing"
    return ""


def _typed_error(exc: BaseException) -> str:
    """Panel cleanup-error format: type, plus redacted message
    when present (bare exceptions stay just the type)."""
    try:
        if str(exc).strip():
            from friday.exc_note import exc_note
            return exc_note(exc)
    except Exception:
        pass
    return type(exc).__name__


def _note(errors: list, label: str, exc: BaseException) -> None:
    detail = _typed_error(exc)
    log.warning("%s failed: %s", label, detail)
    errors.append((label, detail))


# -- trip --------------------------------------------------------------

def _set_orb(panel, name: str, errors: list) -> None:
    try:
        from friday.voice import OrbState
        panel.orb_state = OrbState[name]
    except Exception as exc:  # noqa: BLE001
        _note(errors, "kill orb", exc)


def begin_kill(panel) -> dict:
    """Trip synchronously; return the trip verdict.

    Split from cleanup so the panel route can trip on the
    event loop (kill stays reachable while threadpool routes
    are blocked) and run cleanup in the threadpool under a
    timeout.  Preview cancellation and the orb land here too:
    a preview synthesizing while cleanup queues must already
    be fenced, and its audio cut, before cleanup starts.
    """
    errors: list = []
    trip_result = None
    trip_raised = False
    try:
        trip_result = _switch(panel).trip()
    except Exception as exc:  # noqa: BLE001
        # Continue with cleanup regardless: a kill that stops
        # halfway is worse than a recorded failure.
        trip_raised = True
        _note(errors, "kill switch trip", exc)
    tripped = kill_tripped(panel)
    if not tripped and not trip_raised:
        _note(errors, "kill switch trip",
              RuntimeError("trip reported refusal"))
    # trip() returns False when the durable marker could not
    # be written, but the in-memory trip stands: that is
    # killed-now/not-durable, not "did not trip".  Refused
    # only when the switch is not actually tripped.
    durable = not _explicit_failure(trip_result) \
        and not trip_raised
    detail = ""
    if tripped and not durable:
        detail = (
            "kill switch tripped in memory only; saving it "
            "failed (" + str(getattr(
                _switch(panel), "last_persist_error", "")
                or "unknown error") + "), so a restart would "
            "clear it")
    try:
        from friday.voice.preview import (
            cancel_preview, interrupt_speaker,
            speaker_interrupt)
    except Exception as exc:  # noqa: BLE001
        _note(errors, "kill voice preview cancel", exc)
    else:
        try:
            cancel_preview(
                panel,
                interrupt=speaker_interrupt(panel))
        except Exception as exc:  # noqa: BLE001
            _note(errors, "kill voice preview cancel",
                  exc)
        # Stop-all means all audio: pipeline speech
        # sounds even when no preview was active to
        # cancel, and a preview-cancel failure must
        # not skip the cut (prod29-d).
        try:
            interrupt_speaker(panel)
        except Exception as exc:  # noqa: BLE001
            _note(errors, "kill voice interrupt", exc)
    _set_orb(panel, "ERROR", errors)
    return {"tripped": tripped, "durable": durable,
            "detail": detail, "errors": errors}


def _task_lock(panel):
    lock = getattr(panel, "_inbox_lock", None)
    if lock is not None:
        return lock
    lock = threading.RLock()
    try:
        return panel.__dict__.setdefault("_inbox_lock", lock)
    except Exception:
        return contextlib.nullcontext()


def _stop_voice_bounded(panel, errors: list,
                        timeout_s: float = 2.0) -> None:
    """Voice stop must never hang kill.  Only stops a loop
    someone else started; voice is never started here."""
    voice_loop = getattr(panel, "voice_loop", None)
    stop = getattr(voice_loop, "stop", None)
    if not callable(stop):
        return
    failure: list = []

    def _run():
        try:
            stop()
        except Exception as exc:  # noqa: BLE001
            failure.append(exc)

    thread = threading.Thread(
        target=_run, name="jarvis-voice-stop", daemon=True)
    thread.start()
    thread.join(timeout=max(0.0, min(30.0, timeout_s)))
    if thread.is_alive():
        _note(errors, "kill voice stop", TimeoutError(
            f"still stopping after {timeout_s}s"))
    elif failure:
        _note(errors, "kill voice stop", failure[0])


def finish_kill(panel, verdict: Optional[dict] = None) -> dict:
    """Cleanup after :func:`begin_kill`: tasks, progress,
    persist, cursor, voice.  Each step isolated; returns the
    verdict with ``cleanup_errors`` (panel format: typed
    strings, durable detail appended last when present)."""
    verdict = dict(verdict or {})
    errors = list(verdict.get("errors") or [])
    progress = getattr(panel, "progress", None)

    def _active_remaining():
        """(remaining, unknown): active panel tasks plus
        progress cards.  An unreadable count is unknown,
        never zero (prod28-d): a counter/snapshot that
        raises must not let cleanup claim complete
        while work may still be running."""
        unknown = False
        try:
            with _task_lock(panel):
                kinds = [
                    _task_status_kind(
                        getattr(task, "status", None))
                    for task in panel.tasks.values()]
            remaining = sum(1 for kind in kinds if kind)
            if any(kind is None for kind in kinds):
                unknown = True
        except Exception:  # noqa: BLE001
            remaining, unknown = 0, True
        counter = getattr(progress, "active_count", None)
        if callable(counter):
            try:
                cards = counter()
                if isinstance(cards, bool) or \
                        not isinstance(cards, int) \
                        or cards < 0:
                    unknown = True
                else:
                    remaining += cards
            except Exception:  # noqa: BLE001
                unknown = True
        return remaining, unknown

    def _sweep() -> bool:
        """Kill every active task/card; True when none
        remain and the remainder is provably known.
        Sweep passes: work created while cleanup runs
        (a racing executor, a progress listener) is
        still work the kill claims to stop.  Bounded;
        a remainder after the cap is reported by the
        caller, never silently left running."""
        for _pass in range(8):
            try:
                with _task_lock(panel):
                    tasks = list(panel.tasks.values())
            except Exception as exc:  # noqa: BLE001
                _note(errors, "kill task snapshot", exc)
                tasks = []
            for task in tasks:
                claimed = False
                try:
                    with _task_lock(panel):
                        if _task_status_kind(getattr(
                                task, "status", None)):
                            task.status = "killed"
                            task.result = \
                                "kill switch tripped"
                            claimed = True
                except Exception as exc:  # noqa: BLE001
                    _note(errors, "kill task", exc)
                    continue
                if not claimed:
                    continue
                try:
                    panel.task_ledger.record(
                        task.id, "killed")
                except Exception as exc:  # noqa: BLE001
                    _note(errors, "kill task ledger", exc)
                try:
                    if progress is not None:
                        progress.task_error(
                            task.id,
                            error="kill switch tripped",
                            state="killed")
                except Exception as exc:  # noqa: BLE001
                    _note(errors, "kill progress state",
                          exc)
            try:
                kill_all = getattr(
                    progress, "kill_all_active", None)
                if callable(kill_all):
                    kill_all()
            except Exception as exc:  # noqa: BLE001
                _note(errors, "kill progress cards", exc)
            remaining, unknown = _active_remaining()
            if not remaining and not unknown:
                return True
            if unknown and not remaining:
                # Unprovable remainder: retrying the
                # same unreadable count cannot prove
                # completion; report incomplete.
                return False
        return False

    def _persist() -> None:
        try:
            persist = getattr(panel, "persist_inbox", None)
            if callable(persist) and persist() is not True:
                errors.append((
                    "kill inbox persist",
                    "inbox persist: " + str(getattr(
                        panel, "_inbox_persist_error", "")
                        or "inbox persist refused")))
        except Exception as exc:  # noqa: BLE001
            _note(errors, "kill inbox persist", exc)

    complete = _sweep()
    _persist()
    try:
        cursor = getattr(panel, "cursor", None)
        hide = getattr(cursor, "hide", None)
        if callable(hide):
            hide(phase="error")
    except Exception as exc:  # noqa: BLE001
        _note(errors, "kill cursor hide", exc)
    _stop_voice_bounded(panel, errors)
    # Work created during persist/cursor/voice cleanup
    # (prod28-d) escaped the first sweep and the first
    # persist: sweep and persist again, bounded, so a
    # racing executor cannot resurrect queued work
    # under a killed verdict.
    for _round in range(3):
        remaining, unknown = _active_remaining()
        if not remaining and not unknown:
            complete = True
            break
        if unknown and not remaining:
            complete = False
            break
        complete = _sweep()
        _persist()
    else:
        remaining, unknown = _active_remaining()
        complete = not remaining and not unknown
    if not complete:
        _note(errors, "kill incomplete", RuntimeError(
            "active work remained after kill sweeps"))
    verdict["errors"] = errors
    cleanup_errors = [detail for _label, detail in errors]
    if verdict.get("detail"):
        cleanup_errors = [*cleanup_errors, verdict["detail"]]
    verdict["cleanup_errors"] = cleanup_errors
    return verdict


def trip_kill(panel) -> dict:
    """Full canonical kill: trip + cleanup, one call."""
    return finish_kill(panel, begin_kill(panel))


# -- reset -------------------------------------------------------------

def reset_kill(panel) -> dict:
    """Explicit un-kill, canonical verdict.

    ``{"reset": bool, "errors": [(label, detail)]}``.  An
    explicit-failure return, a raise, or a switch that still
    reads tripped/unknown afterwards is not a reset: no idle
    orb, no cleared claim.  (Daemon reset used to ignore an
    explicit-failure return when the switch read clear; the
    panel refused.  The panel semantics win.)
    """
    errors: list = []
    try:
        result = _switch(panel).reset()
    except Exception as exc:  # noqa: BLE001
        _note(errors, "kill switch reset", exc)
        return {"reset": False, "errors": errors}
    if _explicit_failure(result) or kill_blocked(panel):
        _note(errors, "kill switch reset", RuntimeError(
            "kill switch still tripped/unknown after reset"))
        return {"reset": False, "errors": errors}
    _set_orb(panel, "IDLE", errors)
    # Held toasts surface on every reset route (panel,
    # daemon, conversation, control file), not only the
    # panel HTTP route (prod2-a). The lane re-checks
    # pause/quiet/toggle and claims exactly once, so a
    # route that also flushes cannot double-show.
    flush = getattr(panel, "_flush_deferred_toasts_async",
                    None)
    if callable(flush):
        try:
            flush()
        except Exception as exc:  # noqa: BLE001
            _note(errors, "deferred toast flush", exc)
    return {"reset": True, "errors": errors}
