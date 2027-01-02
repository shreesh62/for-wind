"""JARVIS panel API: profile, nine toggles, approvals, commands.

Everything the orb/panel UI needs, nothing more. Auth is the existing
fail-closed dependency; local dev opt-in only via
JARVIS_ALLOW_UNAUTHENTICATED_LOCAL=1 (legacy FRIDAY_ alias accepted).
Credential endpoints return handles and audit events only -- values
never leave the broker.

Threading convention: handlers whose body is synchronous work are
plain ``def`` so Starlette runs them in its threadpool; an
``async def`` handler must never call blocking sync work inline
(it would stall the event loop, including kill/health, for
minutes). Only trivially-fast handlers (kill trip, progress
cancel/pause/resume, SSE stream, page) stay ``async def``, plus
handlers that explicitly offload via run_in_threadpool.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import math
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from starlette.responses import Response
from pydantic import (
    BaseModel, BeforeValidator, ConfigDict, Field, StrictBool,
    StrictInt, field_validator)

from friday.profile import (
    PRESETS,
    TOGGLES,
    CredentialBroker,
    FastPathRouter,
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
    run_operator,
)
from friday.voice import OrbState, VoicePipeline
from friday.api.dependencies import secret_key_name
from friday.exc_note import exc_note

UI_FILE = Path(__file__).resolve().parents[2] / "ui" / "panel.html"

_LOG = logging.getLogger("jarvis.panel")


def _exc_detail(exc: BaseException, *,
                include_message: bool = True) -> str:
    """Typed diagnostic that never erases to an empty string.

    ``str(exc)`` is empty for a bare ``ValueError()`` and can
    carry caller input; callers on secret-adjacent paths pass
    ``include_message=False`` so only the type name surfaces.
    Messages are truncated, matching existing detail bounds.
    """
    if include_message and str(exc).strip():
        # Shared helper redacts secrets/URL queries/home paths
        # and bounds length; strip its "TypeName: " prefix to
        # keep this function's detail-without-type contract.
        prefix = f"{type(exc).__name__}: "
        note = exc_note(exc, limit=300 + len(prefix))
        return note[len(prefix):] if note.startswith(prefix) else note
    return type(exc).__name__


def _typed_error(exc: BaseException, *,
                 include_message: bool = True) -> str:
    detail = _exc_detail(exc, include_message=include_message)
    if detail == type(exc).__name__:
        return detail
    return f"{type(exc).__name__}: {detail}"


def _log_swallowed(where: str, exc: BaseException, *,
                   include_message: bool = True) -> str:
    """Log a best-effort failure with its type; return the
    typed detail so callers can also surface it.  Never logs
    the caller's input text (which may carry a secret)."""
    detail = _typed_error(exc, include_message=include_message)
    _LOG.warning("%s failed: %s", where, detail)
    return detail

def _flag(value, *, invalid: bool = False) -> bool:
    """Strict bool: only a real bool counts.

    Persisted/imported settings and planner dicts bypass the
    registry/pydantic validation, so ``"false"``/``1``/``"yes"``
    must never read as consent/opt-in through truthiness.
    ``invalid`` is the fail-safe direction for the flag in
    question (protective flags default on, permissive off).
    """
    return value if isinstance(value, bool) else invalid


def _is_hardlinked_file(path) -> bool:
    try:
        from friday.atomic_io import is_hardlinked_file
        return is_hardlinked_file(path)
    except Exception:  # noqa: BLE001
        return False


def _is_link_like(path) -> bool:
    """Symlink OR Windows junction/reparse redirect.

    Every panel contract that refuses a link (profile
    folder, boot sweep, inbox, pause marker,
    profile.toml) keyed on the symlink check alone,
    which is False for a junction: state was
    read/written through the junction into the
    outside folder it names (run66-fix-c).  The
    canonical judgement is friday.atomic_io's;
    imported per call like the other atomic_io
    seams in this module."""
    from friday.atomic_io import is_link_like
    return is_link_like(path)


def _setting_bool(settings, key: str, *, default: bool = False,
                  invalid: bool = False) -> bool:
    """Strict bool setting read: missing -> registry default,
    present-but-corrupt -> fail-safe ``invalid``, never truthy."""
    if not isinstance(settings, dict) or key not in settings:
        return default
    return _flag(settings.get(key), invalid=invalid)


def _finite_number(value, *, default=None, lo=None, hi=None):
    """Finite int/float (never bool/str/NaN/inf) or ``default``,
    clamped to [lo, hi] when given."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    try:
        number = float(value)
    except (OverflowError, ValueError):
        return default
    if not math.isfinite(number):
        return default
    if lo is not None:
        number = max(lo, number)
    if hi is not None:
        number = min(hi, number)
    return number


def _bounded_int(value, *, default: int, lo: int, hi: int) -> int:
    number = _finite_number(value, default=None, lo=lo, hi=hi)
    return default if number is None else int(number)


def _env_float(name: str):
    try:
        return float(os.getenv(name, ""))
    except (TypeError, ValueError):
        return None


def _lane_for_steps(panel, steps) -> str:
    """Lane gated by the highest-risk step, not steps[0].

    Background only when every step routes background; any
    foreground/refused/unknown step (or a router failure, or
    no steps) keeps the whole run foreground where the user
    can see it.
    """
    route = getattr(getattr(panel, "lanes", None), "route", None)
    # A string/dict is not a step list (it iterated into
    # per-character "steps" that could all route background).
    if not isinstance(steps, (list, tuple)) or not steps \
            or len(steps) > 500 or not callable(route):
        return "foreground"
    for step in steps:
        try:
            lane = route(getattr(step, "action", "")).lane
        except Exception:
            return "foreground"
        if lane != "background":
            return "foreground"
    return "background"


# Polled-endpoint resource bounds (panelapi17).  The panel
# polls progress ~1.2s, orb ~4s and refreshOps (wiring, tasks,
# credentials, voice, profiles) ~5s, so per-poll discovery and
# unbounded lists are paid forever.  Staleness bounds are
# explicit: credential presence (a keychain read per handle)
# may lag an external keychain change by _PRESENCE_TTL_S, an
# error by _PRESENCE_ERROR_TTL_S; Chrome discovery by
# _CHROME_VIEW_TTL_S.  Panel mutations invalidate immediately
# (credential create/delete/rotate, Chrome selection), and
# kill/toggle/voice state is never cached at all.
_PRESENCE_TTL_S = 30.0
_PRESENCE_ERROR_TTL_S = 5.0
_CHROME_VIEW_TTL_S = 10.0
_TASKS_TERMINAL_LIMIT = 50
_ACTIVE_TASK_STATUSES = ("queued", "running", "waiting_approval")
_TERMINAL_TASK_STATUSES = frozenset(
    ("done", "error", "denied", "killed", "unverified",
     # Crazy264: interrupted is a known progress-lane
     # terminal, not corrupt vocabulary.
     "interrupted",
     # Crazy320: failed is the same terminal truth as
     # error, not corrupt vocabulary reading unknown.
     "failed",
     # Crazy338: cancelled/completed/succeeded/timeout/
     # expired rows are the same terminal truth.
     "cancelled", "canceled", "completed", "succeeded",
     "timeout", "timed_out", "expired",
     # Crazy356: stopped/halted/aborted/terminated/
     # finished/complete/success/errored/failure/crashed/
     # rejected/declined/skipped/ignored/stale/orphaned/
     # lost/closed/archived rows likewise.
     "stopped", "halted", "aborted", "terminated",
     "finished", "complete", "success", "successful",
     "errored", "failure", "crashed", "rejected",
     "declined", "skipped", "ignored", "stale",
     "orphaned", "lost", "closed", "archived"))


def _task_transition_lock(panel):
    lock = getattr(panel, "_inbox_lock", None)
    if lock is None:
        lock = panel._inbox_lock = threading.RLock()
    return lock


def _kill_tripped(panel) -> bool:
    # Canonical strict reading (friday.kill_control): only a
    # real True is tripped; unknown blocks execution gates
    # via _kill_blocked without reading as tripped.
    from friday.kill_control import kill_tripped
    return kill_tripped(panel)


def _paused(panel) -> bool:
    try:
        return getattr(panel, "paused", False) is True
    except Exception:
        return False


def _kill_unknown(panel) -> bool:
    from friday.kill_control import kill_unknown
    return kill_unknown(panel)


def _paused_unknown(panel) -> bool:
    try:
        return type(getattr(panel, "paused", None)) is not bool
    except Exception:
        return True


def _kill_blocked(panel) -> bool:
    from friday.kill_control import kill_blocked
    return kill_blocked(panel)


def _execution_block_reason(panel) -> str:
    """Why an execution-bearing route must not run, or "".

    Canonical (friday.kill_control): tripped kill blocks,
    paused blocks, and unreadable kill/paused state blocks
    exactly like tripped (unknown is not clear).  Read-only
    routes do not consult this gate."""
    from friday.kill_control import execution_block_reason
    return execution_block_reason(panel)


def _queue_block_reason(panel) -> str:
    """Why even queueing (approval-card creation) must not
    happen: kill tripped/unknown or pause state unknown.
    A known pause only holds execution; a card queued
    under pause stays pending and decidable after resume,
    exactly like a task queued until resume."""
    if _kill_blocked(panel) or _paused_unknown(panel):
        return _execution_block_reason(panel)
    return ""


def _prune_repair_pending(panel) -> None:
    """Expired repair approvals must not hold patch contents
    in memory forever (manual and model lanes share this)."""
    _now = time.time()
    for _aid in list(panel._repair_pending):
        _ap = panel.approvals.get(_aid)
        _exp = _finite_number(
            getattr(_ap, "expires_at", None), default=None) \
            if _ap is not None else None
        if _ap is None or _ap.status != "pending" or (
                _exp is None or _exp < _now):
            panel._repair_pending.pop(_aid, None)


def _repair_outcome_result(panel, error_text, proposal,
                           outcome_status, outcome_dict,
                           diagnosis_dict) -> dict:
    """Shared manual/model repair result: a consequential
    patch gets the exact, once-only inbox approval bound to
    its patch hash; the patch was NOT executed yet
    (approve-to-test). Deciding it re-runs the pipeline,
    which then tests and promotes."""
    result = {"diagnosis": diagnosis_dict,
              "outcome": outcome_dict}
    if outcome_status == "needs_approval":
        from friday.mechanisms import exact_approval_binding
        action = f"repair:{proposal.patch_hash}"
        detail = (f"test and promote self-repair patch "
                  f"{proposal.patch_hash[:12]} touching "
                  f"{sorted(proposal.files)}")
        approval = Approval(
            id=uuid.uuid4().hex[:12], toggle="coding",
            action=action, detail=detail,
            binding=exact_approval_binding(
                action, None, detail, toggle="coding"))
        approval = panel._add_approval(approval)
        panel._repair_pending[approval.id] = {
            "error_text": error_text, "proposal": proposal}
        result["persisted"] = panel.persist_inbox()
        result["approval_id"] = approval.id
        result["detail"] = (
            "consequential patch needs your exact approval "
            "in the inbox before its tests run or it "
            "promotes; nothing was executed")
        if not result["persisted"]:
            result["ok"] = False
            result["detail"] += (
                "; warning: the approval could not be saved ("
                + getattr(panel, "_inbox_persist_error", "")
                + ") and is held in memory only")
    return result


_ORB_STATES = frozenset((
    "idle", "listening", "thinking", "acting", "waiting",
    "error", "offline", "background_busy", "paused"))


def _raw_orb_state(panel) -> str:
    value = getattr(getattr(panel, "orb_state", None),
                    "value", None)
    return value if value in _ORB_STATES else "unknown"


def _foreground_orb_state(panel) -> str:
    """Raw foreground claim, minus stale waiting: the raw
    state is set for approvals, and when the panel lane
    proves none is pending (expired/decided while the raw
    state lingered) foreground_state must not keep
    claiming waiting beside an idle aggregate (crazy210)."""
    raw = _raw_orb_state(panel)
    if raw == "waiting":
        waiting, _r, _q, _p, known, corrupt = _panel_lane(panel)
        if known and not waiting and not corrupt:
            return "idle"
        if corrupt and not waiting:
            return "unknown"
    return raw


def _panel_lane(panel):
    """(waiting, running, queued, paused, known, corrupt).

    The panel task/approval rows are a lane of their own: a
    running panel task with no progress card, and a pending
    approval restored after restart (raw orb reset to idle),
    both read "idle" while the daemon said waiting/active.
    Expired approvals are not waiting. Containers absent on
    a test double mean the lane is simply not attached
    (known=False); containers present but corrupt are
    unknown, never a confirmed idle.
    """
    waiting = running = queued = paused = known = \
        corrupt = False
    tasks = getattr(panel, "tasks", None)
    if tasks is not None:
        known = True
        if not isinstance(tasks, dict):
            corrupt = True
        else:
            for task in list(tasks.values()):
                status = getattr(task, "status", None)
                # paused/blocked/cancelling are valid panel
                # statuses (load + duplicate-claim know them);
                # calling them corrupt read "unknown" for
                # honestly held work.
                if status in ("waiting_approval", "blocked",
                              # Crazy320: waiting/pending
                              # task rows are waiting on the
                              # user, never unknown.
                              "waiting", "pending",
                              # Crazy338: waiting-for-user /
                              # needs-input / awaiting rows
                              # are the same waiting truth.
                              "waiting_for_user", "needs_input",
                              "awaiting_approval",
                              "awaiting_user",
                              # Crazy356: awaiting-input /
                              # needs-approval / action-
                              # required / pending-decision
                              # rows wait on the user too.
                              "awaiting_input",
                              "awaiting_user_input",
                              "blocked_on_user",
                              "needs_approval",
                              "needs_confirmation",
                              "confirm_pending",
                              "user_action_required",
                              "action_required",
                              "input_required",
                              "approval_required",
                              "permission_required",
                              "waiting_for_approval",
                              "waiting_for_input",
                              "waiting_for_confirmation",
                              "pending_confirmation",
                              "pending_input", "pending_user",
                              "awaiting_decision",
                              "needs_decision",
                              "decision_pending"):
                    waiting = True
                elif status in ("running", "cancelling",
                                # Crazy264: active
                                # progress-lane states on a
                                # panel task are acting,
                                # never unknown.
                                "planning", "verifying",
                                "retrying", "repairing",
                                # Crazy338: in-progress /
                                # processing / executing /
                                # starting / stopping rows
                                # are acting too.
                                "in_progress", "processing",
                                "executing", "starting",
                                "stopping",
                                # Crazy356: working/busy/
                                # active/ongoing/preparing/
                                # reasoning/searching/
                                # loading/syncing/retry rows
                                # are acting too.
                                "inflight", "in_flight",
                                "working", "busy", "active",
                                "live", "ongoing", "underway",
                                "dispatching", "launched",
                                "booting", "initializing",
                                "initialising", "preparing",
                                "thinking", "reasoning",
                                "analyzing", "analysing",
                                "researching", "searching",
                                "reading", "writing",
                                "typing", "clicking",
                                "navigating", "loading",
                                "fetching", "downloading",
                                "uploading", "installing",
                                "updating", "syncing",
                                "rendering", "exporting",
                                "importing", "scanning",
                                "printing", "backing_up",
                                "retry", "backoff",
                                "cooldown", "throttled",
                                "rate_limited"):
                    running = True
                elif status in ("queued",
                                # Crazy338: scheduled /
                                # deferred / ready rows are
                                # queued work, thinking.
                                "scheduled", "deferred",
                                "ready",
                                # Crazy356: enqueued/new/
                                # created/draft/open rows are
                                # queued work, thinking.
                                "enqueued", "new", "created",
                                "draft", "open"):
                    queued = True
                elif status in ("paused",
                                # Crazy338: held/suspended
                                # rows are paused work.
                                "held", "suspended",
                                # Crazy356: on-hold/frozen
                                # rows are paused work.
                                "paused_by_user", "on_hold",
                                "hold", "frozen",
                                "suspended_by_user"):
                    paused = True
                elif status not in _TERMINAL_TASK_STATUSES:
                    corrupt = True
    approvals = getattr(panel, "approvals", None)
    if approvals is not None:
        known = True
        if not isinstance(approvals, dict):
            corrupt = True
        else:
            for approval in list(approvals.values()):
                status = getattr(approval, "status", None)
                if status in ("pending",
                              # Crazy338: waiting/awaiting/
                              # needs-input approval rows are
                              # pending on the user too.
                              "waiting", "awaiting",
                              "needs_input",
                              "pending_approval",
                              # Crazy356: awaiting-decision /
                              # action-required / open /
                              # requested approval rows are
                              # pending on the user too.
                              "awaiting_decision",
                              "needs_decision",
                              "decision_pending",
                              "confirm_pending",
                              "pending_confirmation",
                              "action_required",
                              "user_action_required",
                              "blocked", "open", "new",
                              "created", "requested",
                              "submitted", "escalated"):
                    if not _approval_expired(approval):
                        waiting = True
                elif status not in ("approved", "always",
                                    "denied", "expired"):
                    # A corrupt status is not a decided
                    # approval: unknown, never idle.
                    corrupt = True
    scheduler = getattr(panel, "scheduler", None)
    if scheduler is not None:
        # Unread notifications are waiting-on-the-user work:
        # the scheduler notify callback sets raw WAITING, but
        # the stale-waiting guard above cancelled it whenever
        # no approval was pending, so a reminder/job notice
        # never showed on the orb. The inbox is the truth
        # (mark-read clears it; it survives restart).
        known = True
        page = getattr(scheduler, "notifications_page", None)
        try:
            if not callable(page):
                raise TypeError("notifications_page missing")
            view = page(limit=1, unread_only=True)
            unread = view.get("unread_total") \
                if isinstance(view, dict) else None
            if isinstance(unread, bool) or \
                    not isinstance(unread, int) or unread < 0:
                raise TypeError("unread_total malformed")
            if unread:
                waiting = True
        except Exception as exc:  # noqa: BLE001
            _LOG.warning("inbox unread check failed (%s)",
                         type(exc).__name__)
            corrupt = True
    return waiting, running, queued, paused, known, corrupt


def _orb_aggregate(panel) -> str:
    """One honest orb state from every lane that can be busy.

    The foreground orb_state alone read "idle" while progress/
    background work ran, while paused, and after kill tripped;
    the 4s orb poll then overwrote the progress poll's acting/
    waiting. Priority: kill > waiting > acting/background >
    paused > foreground state. Kill tripped is its own
    "killed" state, never generic "error" (the orb/panel must
    say the kill switch tripped, not look like any failure).
    A progress snapshot failure is
    "unknown", never a confirmed idle. Corrupt raw state is
    likewise unknown, not a 500 or a fabricated idle.
    """
    if _kill_tripped(panel):
        return "killed"
    # Corrupt/missing kill/paused ("false"/1/None) is
    # unknown, not idle.
    if _kill_unknown(panel) or _paused_unknown(panel):
        return "unknown"
    raw = _raw_orb_state(panel)
    if raw == "listening":
        # A stale foreground "listening" must never claim a
        # live mic while voice is off (toggle flip, kill
        # cleanup and voice stop all leave the raw state
        # behind). Voice explicitly off proves idle (real
        # work still outranks via progress below); corrupt
        # voice state is unknown, never listening.
        voice = getattr(panel, "voice", None)
        if voice is not None:
            try:
                enabled = getattr(voice, "enabled", None)
            except Exception:
                enabled = None
            if enabled is False:
                raw = "idle"
            elif enabled is not True:
                raw = "unknown"
    lane_waiting, lane_running, lane_queued, lane_paused, \
        lane_known, lane_corrupt = _panel_lane(panel)
    if lane_corrupt and not lane_waiting and not lane_running:
        return "unknown"
    if raw == "waiting" and lane_known and not lane_waiting:
        # Raw waiting is set for approvals; when the panel
        # lane proves none is pending (expired/decided while
        # the raw state lingered) it is a stale claim. The
        # progress lane can still re-raise waiting below.
        raw = "idle"
    _waiting_claim = lane_waiting or raw == "waiting"
    _known = ("waiting" if _waiting_claim else
              "acting" if lane_running else
              "paused" if lane_paused or _paused(panel)
              else "thinking" if lane_queued else "unknown")
    progress_state = None
    progress_obj = getattr(panel, "progress", None)
    snapshot = getattr(progress_obj, "snapshot", None)
    if progress_obj is not None:
        # An attached progress lane whose snapshot is missing
        # or malformed is a failed read, exactly like a
        # raising one: unknown, never a confirmed idle.
        # (progress=None is the not-attached lane; raw stands.)
        # A known waiting/running panel lane is the truth
        # even when another lane reads corrupt/unknown
        # (crazy210): unknown must not mask live work.
        # Queued/paused panel work is known too (crazy230):
        # an unknown progress lane beside it read unknown
        # instead of thinking/paused.
        _known = ("waiting" if _waiting_claim else
                  "acting" if lane_running else
                  "paused" if lane_paused or _paused(panel)
                  else "thinking" if lane_queued
                  else "unknown")
        if not callable(snapshot):
            return _known
        try:
            snap = snapshot()
        except Exception as exc:
            _log_swallowed("orb progress snapshot", exc)
            return _known
        candidate = snap.get("orb_state") \
            if isinstance(snap, dict) else None
        # The progress lane's own vocabulary (crazy230):
        # it never emits listening/error/offline, so a
        # snapshot claiming them is corrupt, not idle
        # proof; unknown likewise falls to the known lane.
        if candidate not in ("idle", "thinking", "acting",
                             "waiting", "background_busy",
                             "paused"):
            return _known
        progress_state = candidate
    background_busy = False
    background_obj = getattr(panel, "background", None)
    status = getattr(background_obj, "status", None)
    if background_obj is not None:
        if not callable(status):
            return _known
        try:
            view = status()
        except Exception as exc:
            _log_swallowed("orb background status", exc)
            return _known
        if not isinstance(view, dict) \
                or type(view.get("busy")) is not bool:
            # Corrupt busy ("yes"/1/missing) is unknown,
            # never a confirmed not-busy idle.
            return _known
        background_busy = view["busy"]
    if _waiting_claim or progress_state == "waiting":
        return "waiting"
    if progress_state == "acting":
        # A step genuinely still running under a cooperative
        # pause is acting until the executor confirms hold.
        return "acting"
    if lane_running and not _paused(panel):
        return "acting"
    if progress_state == "background_busy" or background_busy:
        return "background_busy" if raw in (
            "idle", "background_busy", "unknown") else raw
    if progress_state == "paused" or _paused(panel) \
            or lane_paused:
        # Global pause outranks a stale raw acting/listening/
        # thinking claim: no foreground lane runs while
        # paused, so the avatar must not claim it does.
        return "paused"
    if raw == "acting" or lane_running:
        return "acting"
    if (progress_state == "thinking" or lane_queued) \
            and raw in ("idle", "unknown", "thinking"):
        # Queued work outranks idle/unknown; a raw error/
        # offline/listening claim is the foreground truth
        # and stands (crazy157 orb matrix).
        return "thinking"
    return raw


def _claim_task_outcome(panel, task, status, result=None) -> bool:
    """First terminal outcome wins, atomically.

    An executor finishing after kill cleanup (or after any
    terminal state landed) must not overwrite it, and a kill
    that tripped while work ran converts its outcome to
    killed instead of done/error/queued/waiting.  Returns
    True when this call set the outcome."""
    if status not in ("queued", "running", "waiting_approval",
                      "done", "error", "denied", "killed",
                      "unverified"):
        status, result = "error", (
            "executor returned an unknown outcome")
    with _task_transition_lock(panel):
        if task.status in _TERMINAL_TASK_STATUSES:
            return False
        if _kill_tripped(panel) and status != "killed":
            status, result = "killed", "kill switch tripped"
        task.status = status
        if result is not None:
            task.result = result[:20000] \
                if isinstance(result, str) else str(result)[:20000]
        return True


_CONTROL_INTENTS = frozenset(
    ("kill", "kill_reset", "pause", "resume"))


def _panel_parse_tz(panel):
    """Profile timezone for panel-side parses (run50-fix-a).

    The slot check and the routing parse used tz=None while
    the conversation engine parses with the profile zone, so
    the parse memo (keyed by tz) missed and every command
    paid two full parses (~2-7ms each on Linux, several
    times that on a loaded Windows shard) before any lane
    ran.  Parsing in the profile zone -- the zone the
    engine will use for the same text -- makes the three
    parses one memoised parse; schedule slots also read in
    the user's zone instead of the default."""
    try:
        from friday.conversation.parser import profile_timezone
        return profile_timezone(getattr(panel, "profile", None))
    except Exception as exc:
        _log_swallowed("panel parse timezone", exc)
        return None


def _acquire_command_slot(ctx, panel, text):
    """Bound panel command concurrency by the shared legacy
    command slots: excess work gets an honest busy/409 from
    the caller instead of an unbounded threadpool queue.
    Safety-control intents (kill/pause/...) are never
    slot-starved.  Returns (slots, acquired); slots is None
    for a control bypass.  Only a real True acquires."""
    try:
        from friday.conversation.parser import parse as _parse
        if _parse(text, tz=_panel_parse_tz(panel)).intent \
                in _CONTROL_INTENTS:
            return None, True
    except Exception as exc:
        _log_swallowed("command slot control parse", exc)
    slots = getattr(ctx, "command_slots", None)
    if slots is None:
        slots = getattr(panel, "_panel_command_slots", None)
        if slots is None:
            slots = panel._panel_command_slots = \
                threading.BoundedSemaphore(8)
    try:
        return slots, slots.acquire(blocking=False) is True
    except Exception as exc:
        _log_swallowed("command slot acquire", exc)
        return slots, False


def _release_command_slot(slots) -> None:
    if slots is None:
        return
    try:
        slots.release()
    except Exception as exc:
        _log_swallowed("command slot release", exc)


def _begin_task_execution(panel, task) -> str:
    """Claim the queued->running transition.

    Returns "run", "killed" (kill tripped; task now killed) or
    "terminal" (already terminal; never resurrect/rerun it,
    even if the kill has since been reset)."""
    with _task_transition_lock(panel):
        if task.status in _TERMINAL_TASK_STATUSES:
            return "terminal"
        if _kill_tripped(panel) or _kill_unknown(panel):
            task.status = "killed"
            task.result = ("kill switch tripped"
                           if _kill_tripped(panel) else
                           "kill switch state unknown; "
                           "task not run")
            return "killed"
        if _paused(panel) or _paused_unknown(panel):
            task.status = "queued"
            task.result = ("paused; task queued until resume"
                           if _paused(panel) else
                           "pause state unknown; task queued, "
                           "not run")
            return "paused"
        task.status = "running"
        return "run"


def _etag_matches(if_none_match: str, etag: str) -> bool:
    """RFC 9110 weak comparison for If-None-Match on GET."""
    for candidate in (if_none_match or "").split(","):
        candidate = candidate.strip()
        if candidate == "*":
            return True
        if candidate.startswith("W/"):
            candidate = candidate[2:].strip()
        if candidate == etag:
            return True
    return False


def _conditional_json(request: Request, payload: dict):
    """JSON response with ETag revalidation for polled GETs.

    The payload is computed fresh on every poll (kill, voice
    and task state are never served stale); only the body
    bytes are saved when nothing changed.  ``private,
    no-cache`` lets the user's own browser store but forces
    revalidation, and the auth dependency has already run
    before the handler, so a 304 still requires the key.
    ``Vary: X-API-Key`` keeps a different key's cache entry
    from answering.  Not used for credential metadata, which
    should not land in a browser disk cache."""
    try:
        # Polled payloads are already JSON-native dicts;
        # jsonable_encoder's recursive walk cost ~25ms on a
        # 100-task progress snapshot vs ~2ms to serialise.
        # Anything non-native (set/Decimal/dataclass/...)
        # raises here and takes the exact encoder path.
        response = JSONResponse(payload)
    except (TypeError, ValueError):
        from fastapi.encoders import jsonable_encoder
        response = JSONResponse(jsonable_encoder(payload))
    etag = '"' + hashlib.sha256(response.body).hexdigest()[:32] + '"'
    headers = {"ETag": etag,
               "Cache-Control": "private, no-cache",
               "Vary": "X-API-Key"}
    if _etag_matches(request.headers.get("if-none-match", ""),
                     etag):
        return Response(status_code=304, headers=headers)
    response.headers.update(headers)
    return response


# The panel task id currently executing on this thread/context.
# The agent executor reads it so the operator reports progress
# under the same id the panel created -- one command, one
# progress card (text20 showed two: outer "unverified" plus an
# inner operator "error" for the same goal).
_CURRENT_TASK_ID: contextvars.ContextVar = contextvars.ContextVar(
    "jarvis_current_task_id", default="")


# In-process serialisation of inbox read-merge-write per
# path: two panel instances on one profile (reload overlap)
# must not interleave merge and replace.
_INBOX_PERSIST_LOCKS: dict = {}
_INBOX_PERSIST_LOCKS_GUARD = threading.Lock()


def _inbox_persist_lock(path):
    key = os.path.normcase(os.path.abspath(str(path)))
    with _INBOX_PERSIST_LOCKS_GUARD:
        lock = _INBOX_PERSIST_LOCKS.get(key)
        if lock is None:
            lock = _INBOX_PERSIST_LOCKS[key] = threading.RLock()
        return lock


_APPROVAL_MAX_LIFETIME_S = 86400.0
_APPROVAL_CLOCK_SKEW_S = 300.0


def _approval_expired(approval, now=None) -> bool:
    """Pending-approval expiry truth, shared by card, list
    and decide: finite future expiry, created not in the
    future, and lifetime within the 24h every creation site
    grants. An expiry mutated/imported years out (or a
    future created_at stretching it) is expired, never a
    longer grant than was created."""
    now = time.time() if now is None else now
    expires = _finite_number(
        getattr(approval, "expires_at", None), default=None)
    created = _finite_number(
        getattr(approval, "created_at", None), default=None)
    if expires is None or expires <= now:
        return True
    if created is None or created < 0 \
            or created > now + _APPROVAL_CLOCK_SKEW_S:
        return True
    if expires <= created:
        # Inconsistent lifetime (mutated/imported): an
        # expiry at or before creation is not a grant.
        return True
    return expires - created > (
        _APPROVAL_MAX_LIFETIME_S + _APPROVAL_CLOCK_SKEW_S)


def _dedupe_norm(text) -> str:
    """Double-submit identity for a goal/action/detail:
    whitespace, case, trailing punctuation and amount
    formatting ("500.00" vs "500") are typing variants of
    the same work, not new work (crazy210). Numbers keep
    their value; words keep their identity."""
    if not isinstance(text, str):
        return ""
    # Fullwidth/zero-width spellings are the same work
    # (crazy230), as are currency spellings of one amount:
    # the rupee sign, Rs., rupees, INR and 500/- are one
    # identity, while dollars stay a different currency.
    import unicodedata
    folded = "".join(
        " " if unicodedata.category(c) == "Cf" else c
        for c in unicodedata.normalize("NFKC", text))
    norm = " ".join(folded.split()).casefold()
    norm = norm.strip(" \t\"'`").rstrip(".!?;,")
    # Exact decimal arithmetic for every conversion below
    # (suite42 lane C): float multiplication made one
    # amount two identities by path (2.589988110336 square
    # km -> 2589988.1103359996 sqm, but 1 square mile ->
    # 2589988.110336 sqm), so equivalent submissions at
    # high precision duplicated. Decimal factors are the
    # exact spellings the conversions state; typed digits
    # keep their full precision, so distinct amounts that
    # differ in the last typed digit stay distinct.
    from decimal import Context, Decimal
    _dctx = Context(prec=80)

    def _dec(text):
        return Decimal(str(text).replace(",", ""))

    def _fmt_dec(value):
        text = format(value, "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return "0" if text in ("", "-0") else text

    def _mul_dec(text, factor):
        return _fmt_dec(_dctx.multiply(
            _dec(text), _dec(factor)))

    def _div_dec(text, divisor):
        # Exact when the quotient terminates (90 sec is
        # 1.5 min); a repeating quotient keeps the float
        # spelling typed equivalents use (1 sec is
        # 0.016666666666666666 min).
        from fractions import Fraction
        frac = Fraction(_dec(text)) / divisor
        den = frac.denominator
        for prime in (2, 5):
            while den % prime == 0:
                den //= prime
        if den == 1:
            return _fmt_dec(_dctx.divide(
                _dec(text), Decimal(divisor)))
        return repr(float(frac))

    # Grouped digits are one amount in either grouping
    # this panel sees: western 2,589,988.110336 and Indian
    # 25,89,988.110336 are 2589988.110336 before any unit
    # conversion reads only the last group.
    norm = re.sub(
        r"(?<![\w.,])(?:\d{1,3}(?:,\d{3})+|"
        r"\d{1,2}(?:,\d{2})+,\d{3})(?:\.\d+)?(?!\w)",
        lambda m: m.group(0).replace(",", ""), norm)
    # Scientific notation is the same amount: a decimal
    # mantissa with an exponent (2.589988110336e6 sqm), or
    # a standalone integer mantissa (1e6), expands exact.
    # The exponent is bounded so a hostile spelling cannot
    # expand into a giant digit string.
    def _exp_form(m):
        mantissa, exp = m.group(1), int(m.group(2))
        if abs(exp) > 30 or len(mantissa) > 32:
            return m.group(0)
        value = _dec(mantissa)
        sign, digits, exponent = value.as_tuple()
        return _fmt_dec(Decimal(
            (sign, digits, exponent + exp)))
    norm = re.sub(
        r"(?<![\w.])(\d+\.\d+)[eE]([+-]?\d+)(?!\d)",
        _exp_form, norm)
    norm = re.sub(
        r"(?<![\w.])(\d+)[eE]([+-]?\d+)(?![\w.])",
        _exp_form, norm)
    # A leading-dot decimal is the same amount (.5 kg is
    # 0.5 kg), not a 5 with a stray dot.
    norm = re.sub(r"(?<![\w.])\.(\d+)", r"0.\1", norm)
    # Accent folds and emoji tails are presentation
    # (crazy264): café / cafe+combining / cafe and a
    # trailing emoji are one double-submit. Only Latin
    # accents fold; Devanagari marks keep identity.
    def _accent(c):
        parts = unicodedata.normalize("NFKD", c)
        if len(parts) > 1 and parts[0].isascii() and \
                parts[0].isalpha() and all(
                    unicodedata.category(p) == "Mn"
                    for p in parts[1:]):
            return parts[0]
        return c
    norm = "".join(_accent(c) for c in norm)
    norm = re.sub(
        r"[\s\ufe0f\u200d]*"
        r"(?:[\U0001F000-\U0001FAFF\u2600-\u27BF]"
        r"[\ufe0f\u200d]*)+$",
        "", norm).strip().rstrip(".!?;,")
    # Word numbers are the same amount (crazy264):
    # two/fifty spell 2/50 in a double-submit.
    _words = {
        "one": 1, "two": 2, "three": 3, "four": 4,
        "five": 5, "six": 6, "seven": 7, "eight": 8,
        "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
        "thirteen": 13, "fourteen": 14, "fifteen": 15,
        "sixteen": 16, "seventeen": 17, "eighteen": 18,
        "nineteen": 19, "twenty": 20, "thirty": 30,
        "forty": 40, "fifty": 50, "sixty": 60,
        "seventy": 70, "eighty": 80, "ninety": 90,
    }
    # Compound word numbers (crazy285): twenty-five /
    # twenty five is 25 and one hundred is 100, not the
    # two separate amounts 20 5 / 1 hundred. Half a dozen
    # is 6 likewise.
    norm = re.sub(r"\bhalf\s+(?:a\s+)?dozen\b", "6", norm)
    # Crazy356: dozen-and-a-half, half-a-gross,
    # one/two-and-a-half and a-third/quarter/score/gross/
    # pair/century counts keep their value like half a
    # dozen above.
    norm = re.sub(
        r"\b(\d+(?:\.\d+)?)\s+dozen\s+and\s+a\s+half\b",
        lambda m: _fmt_dec(_dctx.multiply(
            _dctx.add(_dec(m.group(1)), Decimal("0.5")),
            Decimal(12))), norm)
    norm = re.sub(r"\bhalf\s+a\s+gross\b", "72", norm)
    norm = re.sub(
        r"\b(one|two|three|four|five|six|seven|eight|"
        r"nine|ten)\s+and\s+a\s+half\b",
        lambda m: str(_words[m.group(1)] + 0.5), norm)
    norm = re.sub(r"\ba\s+third\b", str(1 / 3), norm)
    norm = re.sub(r"\ba\s+quarter\b", "0.25", norm)
    norm = re.sub(r"\ba\s+score\b", "1 score", norm)
    norm = re.sub(r"\ba\s+gross\b", "1 gross", norm)
    norm = re.sub(r"\ba\s+pair\b", "1 pair", norm)
    norm = re.sub(r"\bpair\s+of\b", "1 pair", norm)
    norm = re.sub(r"\ba\s+century\b", "1 century", norm)
    # Fraction words and vulgar fractions are the same
    # amount (crazy302): half kg is 0.5 kg, ½ is 0.5.
    norm = norm.translate(str.maketrans({
        "\u00bd": " 0.5 ", "\u00bc": " 0.25 ",
        "\u00be": " 0.75 ", "\u2153": " 0.3333333333333333 ",
        "\u2154": " 0.6666666666666666 "}))
    norm = " ".join(norm.split())
    # NFKC already folded ½ to the 1⁄2 spelling.
    norm = re.sub(
        r"(\d+)\u2044(\d+)",
        lambda m: str(int(m.group(1)) / int(m.group(2)))
        if int(m.group(2)) else m.group(0), norm)
    # Plain fraction before a unit is the same amount
    # (crazy338): 2/3 kg is two thirds kg. Unit-anchored
    # so a date spelling keeps its identity.
    norm = re.sub(
        r"\b(\d+)/(\d+)(?=\s+(?:kg|g|litres?|liters?|ml|"
        r"km|m|cm|mm|cl|dl|metres?|meters?|hours?|hrs?|"
        r"minutes?|mins?|min|seconds?|secs?|sqm|sqcm|"
        r"hectares?|acres?|miles?|yards?|feet|foot|"
        r"inches|inch|tonnes?|days?|weeks?|years?|"
        r"gallons?|pints?|quarts?|lbs?|oz|stones?|"
        r"furlongs?|knots?|square\s+\w+|"
        r"nautical\s+miles?)\b)",
        lambda m: str(int(m.group(1)) / int(m.group(2)))
        if int(m.group(2)) else m.group(0), norm)
    norm = re.sub(r"\bhalf\b", "0.5", norm)
    # Counted quarters are the same amount (crazy320):
    # three quarters kg is 0.75 kg, like 750 g.
    norm = re.sub(
        r"\b(one|two|three)\s+quarters?\b",
        lambda m: str(_words[m.group(1)] * 0.25), norm)
    norm = re.sub(r"\bquarter\b", "0.25", norm)
    # Fraction words past quarters are the same amount
    # (crazy338): two thirds / five eighths keep value.
    _frac_den = {"third": 3, "thirds": 3, "fifth": 5,
                 "fifths": 5, "sixth": 6, "sixths": 6,
                 "eighth": 8, "eighths": 8, "tenth": 10,
                 "tenths": 10,
                 # Crazy356: sevenths/ninths/elevenths/
                 # twelfths keep value like thirds above.
                 "seventh": 7, "sevenths": 7,
                 "ninth": 9, "ninths": 9,
                 "eleventh": 11, "elevenths": 11,
                 "twelfth": 12, "twelfths": 12}
    norm = re.sub(
        r"\b(one|two|three|four|five|six|seven|eight|"
        r"nine)\s+(thirds?|fifths?|sixths?|eighths?|"
        r"tenths?|sevenths?|ninths?|elevenths?|"
        r"twelfths?)\b",
        lambda m: str(_words[m.group(1)]
                      / _frac_den[m.group(2)]), norm)
    # A dozen is one dozen and a dozen dozen is a gross
    # (crazy338), like the bare dozen below.
    norm = re.sub(r"\ba\s+dozen\b", "12", norm)
    norm = re.sub(
        r"\b(\d+(?:\.\d+)?)\s+dozen\s+dozen\b",
        lambda m: _mul_dec(m.group(1), 144), norm)
    norm = re.sub(r"\bdozen\s+dozen\b", "144", norm)
    _tens = {w: v for w, v in _words.items() if v >= 20}
    _ones = {w: v for w, v in _words.items() if v < 10}
    norm = re.sub(
        r"\b(" + "|".join(_tens) + r")[- ]("
        + "|".join(_ones) + r")\b",
        lambda m: str(_tens[m.group(1)] + _ones[m.group(2)]),
        norm)
    norm = re.sub(
        r"\b(" + "|".join(_ones) + r")\s+hundred\b",
        lambda m: str(_ones[m.group(1)] * 100), norm)
    norm = re.sub(
        r"\b(?:" + "|".join(_words) + r")\b",
        lambda m: str(_words[m.group(0)]), norm)
    # Lakh/crore amounts keep their value (crazy285):
    # 1 lakh is 100000 and 1 crore is 10000000 in this
    # panel's home numbering, like 1k is 1000.
    def _scaled(factor):
        def repl(m):
            return _mul_dec(m.group(1), factor)
        return repl
    norm = re.sub(r"\b(\d+(?:\.\d+)?)\s*lakhs?\b",
                  _scaled(100000), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?)\s*crores?\b",
                  _scaled(10000000), norm)
    # Thousand/million/billion multipliers keep their
    # value (crazy302) like lakh/crore; gross/pair counts
    # likewise (1 gross is 144, 1 pair is 2).
    norm = re.sub(r"\b(\d+(?:\.\d+)?)\s*thousands?\b",
                  _scaled(1000), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?)\s*millions?\b",
                  _scaled(1000000), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?)\s*billions?\b",
                  _scaled(1000000000), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?)\s*gross\b",
                  _scaled(144), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?)\s*pairs?\b",
                  _scaled(2), norm)
    # Score and baker's dozen counts keep their value
    # (crazy320): 1 score is 20, 1 baker's dozen is 13.
    norm = re.sub(r"\b(\d+(?:\.\d+)?)\s*scores?\b",
                  _scaled(20), norm)
    norm = re.sub(
        r"\b(\d+(?:\.\d+)?)\s*baker'?s?\s+dozen\b",
        _scaled(13), norm)
    # Dozen and k-suffix amounts keep their value:
    # 1 dozen is 12, 1k / 1.5k are 1000 / 1500.
    norm = re.sub(
        r"\b(\d+(?:\.\d+)?)\s*dozen\b",
        lambda m: _mul_dec(m.group(1), 12), norm)
    # A bare dozen is one dozen (crazy320).
    norm = re.sub(r"\bdozen\b", "12", norm)
    norm = re.sub(
        r"\b(\d+(?:\.\d+)?)k\b",
        lambda m: _mul_dec(m.group(1), 1000), norm)
    # Month spellings and day/month order are one date:
    # 5 jan / 5 january / jan 5 / january 5.
    _months = {
        "january": "jan", "february": "feb",
        "march": "mar", "april": "apr", "june": "jun",
        "july": "jul", "august": "aug",
        "september": "sep", "sept": "sep",
        "october": "oct", "november": "nov",
        "december": "dec",
    }
    norm = re.sub(
        r"\b(?:" + "|".join(_months) + r")\b",
        lambda m: _months[m.group(0)], norm)
    norm = re.sub(
        r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|"
        r"nov|dec)\s+(\d{1,2})(?:st|nd|rd|th)?\b",
        r"\2 \1", norm)
    norm = re.sub(
        r"\b(\d{1,2})(?:st|nd|rd|th)\s+"
        r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|"
        r"nov|dec)\b",
        r"\1 \2", norm)
    # Quoted words are presentation (crazy246): send 'hi'
    # and send hi are one double-submit. Only wrapping
    # quotes go; the word inside keeps its identity.
    norm = re.sub(r"(?<![\w])['\"`]([^'\"`]+)['\"`](?![\w])",
                  r"\1", norm)
    # Clock spellings are one time: 5.30 pm is 5:30 pm,
    # and 5:00 pm / 5.00 pm are 5 pm, not decimals.
    norm = re.sub(
        r"\b(\d{1,2})[.:]00\s*(am|pm)\b", r"\1 \2", norm)
    norm = re.sub(
        r"\b(\d{1,2})\.(\d{2})\s*(am|pm)\b",
        r"\1:\2 \3", norm)
    # 24h clock is the same time (crazy264): 17:00 is
    # 5 pm and a bare 12:30 is 12:30 pm.
    def _clock(m):
        hour, minute = int(m.group(1)), int(m.group(2))
        if hour > 23 or minute > 59:
            return m.group(0)
        suffix = "am" if hour < 12 else "pm"
        hour12 = hour % 12 or 12
        if minute == 0:
            return f"{hour12} {suffix}"
        return f"{hour12}:{minute:02d} {suffix}"
    norm = re.sub(
        r"\b(\d{1,2}):(\d{2})\b(?!\s*(?:am|pm)\b)",
        _clock, norm)
    # Midnight/noon are the same clock times (crazy285).
    norm = re.sub(r"\bmidnight\b", "12 am", norm)
    norm = re.sub(r"\bnoon\b", "12 pm", norm)
    # Speed spellings are one unit (crazy320): kmph, kph
    # and km/h are the same rate. Mph keeps its value in
    # kmh (crazy338): 60 mph is 96.56064 kmh.
    norm = re.sub(r"\b(?:kmph|kph|km/hr|km/h)\b", "kmh", norm)
    norm = re.sub(
        r"\b(\d+(?:\.\d+)?)\s*mph\b",
        lambda m: f"{_mul_dec(m.group(1), '1.609344')} kmh",
        norm)
    # Temperature scales are one amount (crazy320):
    # canonical fahrenheit, 100 celsius is 212 fahrenheit.
    def _temp(m):
        # Sign-aware: -40 celsius is -40 fahrenheit, not
        # the -104 a dropped minus produced.
        value = _dec(m.group(1))
        if m.group(2).startswith("c") or \
                m.group(2) == "°c":
            value = _dctx.add(_dctx.divide(
                _dctx.multiply(value, Decimal(9)),
                Decimal(5)), Decimal(32))
        return f"{_fmt_dec(value)} fahrenheit"
    norm = re.sub(
        r"(?<![\w.])(-?\d+(?:\.\d+)?)\s*(?:degrees?\s+)?"
        r"(celsius|fahrenheit|°c|°f)\b", _temp, norm)
    # Glued number+unit and unit synonyms are one amount:
    # 2kg / 2 kilograms, 5pm / 5 pm, 10min / 10 minutes,
    # 50% / 50 percent. The unit word canonicalises, the
    # number keeps its value, different units stay apart.
    _units = {
        "kg": "kg", "kgs": "kg", "kilogram": "kg",
        "kilograms": "kg", "g": "g", "gram": "g",
        "grams": "g", "min": "min", "mins": "min",
        "minute": "min", "minutes": "min",
        "hr": "hr", "hrs": "hr", "hour": "hr",
        "hours": "hr", "sec": "sec", "secs": "sec",
        "second": "sec", "seconds": "sec",
        "am": "am", "pm": "pm", "%": "%",
        "percent": "%", "percentage": "%", "h": "hr",
        # Crazy285: litre/ml, km/m, tonne and day/week
        # spellings canonicalise like kg/g and hr/min.
        "litre": "litre", "litres": "litre",
        "liter": "litre", "liters": "litre", "l": "litre",
        "ml": "ml", "km": "km", "m": "m",
        "metre": "m", "metres": "m", "meter": "m",
        "meters": "m", "tonne": "tonne",
        "tonnes": "tonne", "day": "day", "days": "day",
        "week": "week", "weeks": "week",
        # Crazy302: imperial length and longer calendar
        # units canonicalise like km/m and day/week.
        "foot": "foot", "feet": "foot", "ft": "foot",
        "yard": "yard", "yards": "yard",
        "inch": "inch", "inches": "inch",
        "cm": "cm", "fortnight": "fortnight",
        "fortnights": "fortnight", "decade": "decade",
        "decades": "decade", "year": "year",
        "years": "year",
        # Crazy320: hectare and square-metre spellings
        # canonicalise like km/m.
        "hectare": "hectare", "hectares": "hectare",
        "sqm": "sqm", "sq m": "sqm",
        "square metre": "sqm", "square metres": "sqm",
        "square meter": "sqm", "square meters": "sqm",
        "kmh": "kmh",
        # Crazy338: imperial mile/lb/oz/gallon/acre and
        # century/millennium spellings canonicalise like
        # foot/yard and decade above.
        "mile": "mile", "miles": "mile",
        "lb": "lb", "lbs": "lb",
        "oz": "oz", "ounce": "oz", "ounces": "oz",
        "gallon": "gallon", "gallons": "gallon",
        "acre": "acre", "acres": "acre",
        "century": "century", "centuries": "century",
        "millennium": "millennium",
        "millennia": "millennium",
        # Crazy356: pint/quart/spoon/stone/furlong/
        # nautical-mile/knot/mm/cl/dl/square units
        # canonicalise like mile/lb above.
        "pint": "pint", "pints": "pint",
        "quart": "quart", "quarts": "quart",
        "tablespoon": "tablespoon",
        "tablespoons": "tablespoon",
        "teaspoon": "teaspoon", "teaspoons": "teaspoon",
        "stone": "stone", "stones": "stone",
        "furlong": "furlong", "furlongs": "furlong",
        "nautical mile": "nautical mile",
        "nautical miles": "nautical mile",
        "knot": "knot", "knots": "knot",
        "mm": "mm", "cl": "cl", "dl": "dl",
        "square foot": "square foot",
        "square feet": "square foot",
        "square yard": "square yard",
        "square yards": "square yard",
        "square mile": "square mile",
        "square miles": "square mile",
        "square km": "square km",
        "sqcm": "sqcm", "sq cm": "sqcm",
    }
    norm = re.sub(
        r"(\d+(?:\.\d+)?)\s*(%|kilograms?|kgs?|grams?|g|"
        r"minutes?|mins?|hours?|hrs?|h|seconds?|secs?|"
        r"nautical\s+miles?|square\s+foot|square\s+feet|"
        r"square\s+yards?|square\s+miles?|square\s+km|"
        r"tablespoons?|teaspoons?|pints?|quarts?|"
        r"stones?|furlongs?|knots?|mm|cl|dl|sq\s*cm|sqcm|"
        r"litres?|liters?|ml|l|km|metres?|meters?|m|"
        r"tonnes?|days?|weeks?|feet|foot|ft|yards?|"
        r"inches|inch|cm|fortnights?|decades?|years?|"
        r"hectares?|sq\s*m|sqm|square\s+metres?|"
        r"square\s+meters?|kmh|miles?|lbs?|ounces?|oz|"
        r"gallons?|acres?|centur(?:y|ies)|"
        r"millenni(?:um|a)|"
        r"percent(?:age)?|am|pm)(?![a-z0-9])",
        lambda m: f"{m.group(1)} "
        f"{_units[' '.join(m.group(2).split())]}",
        norm)
    # Equivalent units keep one value (crazy264):
    # 1 hr is 60 min, 120 sec is 2 min, 2.5 kg is
    # 2500 g. Canonical unit is min / g.
    def _convert(factor, unit):
        def repl(m):
            if isinstance(factor, tuple):
                text = _div_dec(m.group(1), factor[1])
            else:
                text = _mul_dec(m.group(1), factor)
            return f"{text} {unit}"
        return repl
    norm = re.sub(r"\b(\d+(?:\.\d+)?) hr\b",
                  _convert(60, "min"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) sec\b",
                  _convert((1, 60), "min"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) kg\b",
                  _convert(1000, "g"), norm)
    # Crazy285 equivalents: 1 litre is 1000 ml, 1 km is
    # 1000 m, 1 tonne is 1000000 g, 1 day/week are
    # 1440/10080 min.
    norm = re.sub(r"\b(\d+(?:\.\d+)?) litre\b",
                  _convert(1000, "ml"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) km\b",
                  _convert(1000, "m"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) tonne\b",
                  _convert(1000000, "g"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) day\b",
                  _convert(1440, "min"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) week\b",
                  _convert(10080, "min"), norm)
    # Crazy302 equivalents: 1 fortnight is 14 days,
    # 1 decade is 10 years (canonical year), 1 foot is
    # 12 inches, 1 yard is 3 feet, 1 inch is 2.54 cm
    # (canonical cm).
    norm = re.sub(r"\b(\d+(?:\.\d+)?) fortnight\b",
                  _convert(20160, "min"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) decade\b",
                  _convert(10, "year"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) yard\b",
                  _convert(91.44, "cm"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) foot\b",
                  _convert(30.48, "cm"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) inch\b",
                  _convert(2.54, "cm"), norm)
    # Crazy320: 1 hectare is 10000 sq m.
    norm = re.sub(r"\b(\d+(?:\.\d+)?) hectare\b",
                  _convert(10000, "sqm"), norm)
    # Crazy338 equivalents: 1 mile is 1609.344 m, 1 lb
    # is 453.592 g (16 oz the same), 1 gallon is
    # 3785.411784 ml, 1 acre is 4046.8564224 sqm, and
    # century/millennium are 100/1000 years.
    norm = re.sub(r"\b(\d+(?:\.\d+)?) mile\b",
                  _convert(1609.344, "m"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) lb\b",
                  _convert(453.592, "g"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) oz\b",
                  _convert(28.3495, "g"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) gallon\b",
                  _convert(3785.411784, "ml"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) acre\b",
                  _convert(4046.8564224, "sqm"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) century\b",
                  _convert(100, "year"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) millennium\b",
                  _convert(1000, "year"), norm)
    # Crazy356 equivalents: pint/quart/spoon to ml,
    # stone to g, furlong/nautical-mile to m, knots to
    # kmh, mm to cm, cl/dl to ml, square units to
    # sqcm/sqm.
    norm = re.sub(r"\b(\d+(?:\.\d+)?) pint\b",
                  _convert(473.176, "ml"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) quart\b",
                  _convert(946.353, "ml"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) tablespoon\b",
                  _convert(14.7868, "ml"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) teaspoon\b",
                  _convert(4.92892, "ml"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) stone\b",
                  _convert(6350.29, "g"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) furlong\b",
                  _convert(201.168, "m"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) nautical mile\b",
                  _convert(1852, "m"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) knot\b",
                  _convert(1.852, "kmh"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) mm\b",
                  _convert(0.1, "cm"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) cl\b",
                  _convert(10, "ml"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) dl\b",
                  _convert(100, "ml"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) square foot\b",
                  _convert(929.0304, "sqcm"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) square yard\b",
                  _convert(0.83612736, "sqm"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) square mile\b",
                  _convert(2589988.110336, "sqm"), norm)
    norm = re.sub(r"\b(\d+(?:\.\d+)?) square km\b",
                  _convert(1000000, "sqm"), norm)
    # A compound duration is its total (crazy302):
    # 1 hour 30 minutes canonicalises to 60 min 30 min
    # above and is the same work as 90 minutes.
    def _compound_min(m):
        total = _dctx.add(_dec(m.group(1)),
                          _dec(m.group(2)))
        return f"{_fmt_dec(total)} min"
    norm = re.sub(
        r"\b(\d+(?:\.\d+)?) min\s+"
        r"(\d+(?:\.\d+)?) min\b", _compound_min, norm)
    # Crazy302: a currency prefix after an earlier number
    # ("order 302 rs 500") must not be re-read as that
    # number's suffix unit ("inr 302 500"); mark prefixes
    # with a sentinel the suffix rules cannot swallow,
    # then resolve both spellings to one marker.
    norm = re.sub(r"(?:₹|\brs\.?|\binr\b)\s*(?=\d)",
                  lambda m: "\x00inr ", norm)
    norm = re.sub(
        r"([\d,]+(?:\.\d+)?)\s*(?:/-|\brupees?\b|\binr\b)",
        lambda m: "\x00inr " + m.group(1), norm)
    # Crazy320: a usd code prefix is the same amount as
    # its dollar suffix spelling, like rs/inr above.
    norm = re.sub(r"(?:\$|\busd\b)\s*(?=\d)",
                  lambda m: "\x00usd ", norm)
    norm = re.sub(
        r"([\d,]+(?:\.\d+)?)\s*(?:\bdollars?\b|\busd\b)",
        lambda m: "\x00usd " + m.group(1), norm)
    # Pound/yen spellings are their own currencies
    # (crazy320), marked like USD/EUR so they never
    # merge with INR/USD/EUR.
    norm = re.sub(r"(?:£|\bgbp\b)\s*(?=\d)",
                  lambda m: "\x00gbp ", norm)
    norm = re.sub(
        r"([\d,]+(?:\.\d+)?)\s*(?:\bpounds?\b|\bgbp\b)",
        lambda m: "\x00gbp " + m.group(1), norm)
    norm = re.sub(r"(?:¥|\bjpy\b)\s*(?=\d)",
                  lambda m: "\x00jpy ", norm)
    norm = re.sub(
        r"([\d,]+(?:\.\d+)?)\s*(?:\byen\b|\bjpy\b)",
        lambda m: "\x00jpy " + m.group(1), norm)
    # Other currency codes are their own currencies
    # (crazy338): aud/cad/chf/aed/sgd and kin prefix and
    # suffix spellings are one amount, marked like USD
    # so distinct codes never merge. Quid is GBP and
    # bucks is USD in the same spelling class.
    # (try/rub omitted: ordinary verbs, not codes here.)
    _codes338 = (r"aud|cad|chf|aed|sgd|nzd|hkd|zar|thb|"
                 r"myr|idr|php|vnd|krw|cny|pln|sek|nok|dkk|"
                 # Crazy356: more currency codes are their
                 # own currencies like aud/cad above.
                 r"mxn|brl|pkr|bdt|lkr|npr|twd|czk|huf|"
                 r"ils|qar|kwd|uah|kzt|ngn|kes|egp|isk|"
                 r"ron|sar")
    norm = re.sub(
        r"\b(" + _codes338 + r")\s*(?=\d)",
        lambda m: "\x00" + m.group(1) + " ", norm)
    norm = re.sub(
        r"([\d,]+(?:\.\d+)?)\s*\b(" + _codes338 + r")\b",
        lambda m: "\x00" + m.group(2) + " " + m.group(1),
        norm)
    norm = re.sub(r"([\d,]+(?:\.\d+)?)\s*\bquid\b",
                  lambda m: "\x00gbp " + m.group(1), norm)
    norm = re.sub(r"([\d,]+(?:\.\d+)?)\s*\bbucks\b",
                  lambda m: "\x00usd " + m.group(1), norm)
    # Crazy356: currency names are their code's amount
    # (dirham is AED, rand ZAR, baht THB, ringgit MYR,
    # rupiah IDR, won KRW, yuan/renminbi CNY, zloty PLN).
    for _cname, _ccode in (
            ("dirham", "aed"), ("rand", "zar"),
            ("baht", "thb"), ("ringgit", "myr"),
            ("rupiah", "idr"), ("won", "krw"),
            ("yuan", "cny"), ("renminbi", "cny"),
            ("zloty", "pln")):
        norm = re.sub(
            r"([\d,]+(?:\.\d+)?)\s*\b" + _cname + r"s?\b",
            lambda m, c=_ccode: "\x00" + c + " " + m.group(1),
            norm)
    # Euro spellings are one currency (crazy285), kept
    # marked like USD so it never merges with INR/USD.
    norm = re.sub(r"€\s*(?=\d)",
                  lambda m: "\x00eur ", norm)
    norm = re.sub(
        r"([\d,]+(?:\.\d+)?)\s*(?:\beuros?\b|\beur\b)",
        lambda m: "\x00eur " + m.group(1), norm)
    norm = norm.replace("\x00usd", "usd").replace(
        "\x00eur", "eur").replace("\x00gbp", "gbp").replace(
        "\x00jpy", "jpy")
    norm = re.sub(r"\x00(" + _codes338 + r")\b", r"\1", norm)
    # A bare amount and its INR spelling are the same
    # double-submit in this panel's home currency; USD
    # keeps its marker so the two never merge.
    norm = re.sub(r"\x00inr\s+(?=\d)", "", norm)
    def _num(m):
        try:
            return _fmt_dec(_dec(m.group(0)))
        except (ValueError, ArithmeticError):
            return m.group(0)
    return re.sub(r"\d[\d,]*(?:\.\d+)?", _num, norm)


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

    def __post_init__(self):
        # A binding valid for this approval's current fields
        # in a weaker form (legacy action+amount+detail, or
        # toggle/task-bound) is upgraded at birth to the
        # full identity binding (crazy129: toggle, task, id
        # and lifetime included), however the approval was
        # constructed or loaded.  A binding valid for no
        # current field set is left untouched and refused
        # at decide time; an empty binding stays empty.
        if not self.binding or not isinstance(
                self.binding, str):
            return
        try:
            from friday.mechanisms import (
                exact_approval_binding)
            weaker = {
                exact_approval_binding(
                    self.action, self.amount, self.detail),
                # Toggle-only (crazy128 creation sites) and
                # task-only forms are weaker-but-valid too.
                exact_approval_binding(
                    self.action, self.amount, self.detail,
                    toggle=self.toggle),
                exact_approval_binding(
                    self.action, self.amount, self.detail,
                    task_id=self.task_id),
                exact_approval_binding(
                    self.action, self.amount, self.detail,
                    toggle=self.toggle, task_id=self.task_id),
            }
            if self.binding in weaker:
                self.binding = exact_approval_binding(
                    self.action, self.amount, self.detail,
                    toggle=self.toggle, task_id=self.task_id,
                    approval_id=self.id,
                    expires_at=self.expires_at,
                    created_at=self.created_at)
        except Exception:  # noqa: BLE001 - decide fails closed
            pass

    def to_dict(self) -> dict:
        # Re-typed/bounded vs mutation: NaN amounts, unknown
        # statuses and secret-shaped detail must not
        # serialise as a clean pending approval. Bounds match
        # the inbox loader's, so persistence loses nothing
        # legitimate. Approvals stay uncapped.
        from friday.secrets_text import contains_secret

        def _text(value, limit):
            if not isinstance(value, str):
                return ""
            if contains_secret(value):
                try:
                    from friday.escalation.core import redact
                    value = redact(value)
                except Exception:
                    value = "[redacted]"
            if len(value) > limit:
                # Head+tail, never head-only: the recipient /
                # amount / constraint a card asks about often
                # sits at the tail, and truncating it away
                # asks the user to approve what they cannot
                # see. The marker keeps the cut honest.
                marker = " ...[truncated]... "
                keep = max(0, limit - len(marker))
                head = keep // 2
                value = (value[:head] + marker
                         + value[len(value) - (keep - head):])
            return value
        # _finite_number, never math.isfinite on the raw
        # value: a mutated huge int raised OverflowError.
        amount = _finite_number(self.amount)
        if amount is None or amount <= 0:
            amount = None

        def _ts(value):
            number = _finite_number(value)
            return number if number is not None \
                and number >= 0 else 0.0
        status = self.status if self.status in (
            "pending", "approved", "always", "denied",
            "expired") else "unknown"
        if status == "pending" and _approval_expired(self):
            # Corrupt/past/over-long expiry is expired, never
            # a clean pending approval (snapshot parity).
            status = "expired"
        return {"id": _text(self.id, 128),
                "toggle": _text(self.toggle, 64),
                "action": _text(self.action, 2000),
                "detail": _text(self.detail, 4000),
                "amount": amount, "status": status,
                "task_id": _text(self.task_id, 128),
                "binding": _text(self.binding, 512),
                "created_at": _ts(self.created_at),
                "expires_at": _ts(self.expires_at)}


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
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        from friday.secrets_text import contains_secret

        def _text(value, limit):
            if not isinstance(value, str):
                return ""
            if contains_secret(value):
                try:
                    from friday.escalation.core import redact
                    value = redact(value)
                except Exception:
                    value = "[redacted]"
            return value[:limit]
        def _evidence(value, depth=0):
            if depth > 6:
                return None
            if isinstance(value, dict):
                from itertools import islice
                out = {}
                for k, v in islice(value.items(), 100):
                    if not isinstance(k, str) \
                            or contains_secret(k):
                        continue
                    label = k[:200]
                    base, suffix = label, 2
                    while label in out:
                        label = f"{base}#{suffix}"
                        suffix += 1
                    if secret_key_name(k):
                        out[label] = "[redacted]"
                    else:
                        out[label] = _evidence(v, depth + 1)
                if len(value) > 100:
                    marker, suffix = "...", 2
                    while marker in out:
                        marker = f"...#{suffix}"
                        suffix += 1
                    out[marker] = (
                        f"{len(value) - 100} more keys "
                        "truncated")
                return out
            if isinstance(value, list):
                out_list = [_evidence(v, depth + 1)
                            for v in value[:100]]
                if len(value) > 100:
                    out_list.append(
                        f"...[{len(value) - 100} more "
                        "truncated]")
                return out_list
            if isinstance(value, bool) or value is None:
                return value
            if isinstance(value, int):
                return value if -10**18 <= value <= 10**18 \
                    else None
            if isinstance(value, float):
                return value if math.isfinite(value) else None
            if isinstance(value, str):
                return _text(value, 20000)
            return None
        created = _finite_number(self.created_at)
        if created is None or created < 0:
            created = 0.0
        evidence = _evidence(self.evidence)
        return {"id": _text(self.id, 128),
                "goal": _text(self.goal, 20000),
                "status": self.status if self.status in (
                    "queued", "running", "waiting_approval",
                    "done", "error", "denied", "killed",
                    "unverified", "paused", "blocked",
                    "cancelling") else "unknown",
                "result": _text(self.result, 20000),
                "toggle": _text(self.toggle, 64),
                "approval_id": _text(self.approval_id, 128),
                "lane": _text(self.lane, 64),
                "evidence": evidence
                if isinstance(evidence, dict) else {},
                "created_at": created}



def _compound_control_clause(text: str) -> bool:
    """True when a compound joins a panel-control clause.

    "pause jarvis and play music" parses whole as operator
    work, so the panel queued/approval-gated the whole
    sentence and never paused (crazy210). The engine's
    multi-intent lane already decomposes and names both
    clauses, including inert conditional/report clauses;
    routing there is the general fix. A single clause, or
    a compound with no control/status clause, keeps its
    existing lane.
    """
    try:
        raw = str(text or "")
        # Over the conversation limit the message is refused
        # whole; a control clause buried in a huge paste must
        # not hijack routing, and clause-parsing the paste
        # cost seconds before that refusal (prod-e2e-d:
        # 20k paste = 580 full parses, ~11s).
        if len(raw.strip()) > 4000:
            return False
        from friday.conversation.parser import parse as _p
        clauses = [c.strip(" ,;.!?") for c in re.split(
            r"[,;]\s*(?:and\s+|aur\s+|phir\s+|then\s+|"
            r"ani\s+|mag\s+)?|\.\s+|\s+(?:aur|and|ani|"
            r"aani|phir|then|mag|nantar)\s+|और|आणि|फिर|मग|"
            r"नंतर", raw, flags=re.IGNORECASE)
            if len(c.split()) >= 1]
        clauses = [c for c in clauses if c]
        if len(clauses) < 2:
            return False
        # Hot-path bound (prod-e2e-d): a long paste splits
        # into dozens of clauses and full-parsing every one
        # cost ~2.9s even under the 4000-char limit.  A
        # clause can only parse as pause/resume/kill/status
        # if it carries control vocabulary (any language the
        # parser accepts) or is short enough to be a fuzzy
        # typo form ("paus jarvis"); long clauses with no
        # control stem cannot be a whole-clause control
        # intent, so they are not parsed.  Identical clauses
        # (repeated paste) parse once: any() over duplicates
        # is the same verdict.
        _stems = (
            "paus", "resum", "kill", "status", "stop", "halt",
            "freez", "reset", "wake", "band", "ruk", "rok",
            "thamb", "thambav", "chalu", "shuru", "suru",
            "haal", "kasa", "kaisa", "uth", "so ja",
            "hold", "wait", "tight", "thah", "aaram",
            "rest ghe", "hang on", "break le", "chill",
            "पॉज", "बंद", "रुक", "थांब", "चालू", "शुरू",
            "सुरू", "स्टेटस", "स्थिति", "हाल", "कसा", "उठ")
        _fold = str.maketrans({
            "а": "a", "е": "e", "о": "o", "р": "p", "с": "c",
            "у": "y", "х": "x", "і": "i", "ѕ": "s", "һ": "h",
            "​": "", "‌": "", "‍": "", "﻿": ""})

        _prefixes = (
            "pa", "re", "ki", "st", "ha", "ba", "ru", "ro",
            "th", "ch", "sh", "su", "wa", "fr", "ut")

        def _plausible(clause: str) -> bool:
            folded = clause.lower().translate(_fold)
            if any(stem in folded for stem in _stems):
                return True
            words = folded.split()
            if len(words) > 4:
                return False
            # Short fuzzy form ("paus jarvis", homoglyph
            # spellings folded above, Devanagari control):
            # a token starting like a control word, or any
            # non-ASCII letter, keeps the full parse.  Short
            # filler clauses ("budget 12") do not.
            if any(not ch.isascii() and ch.isalpha()
                   for ch in clause):
                return True
            return any(word.strip(" ,;.!?").startswith(
                _prefixes) for word in words)

        seen = set()
        parsed = 0
        for clause in clauses:
            if clause in seen or not _plausible(clause):
                continue
            # Hard bound: a genuine compound command has a
            # handful of clauses; dozens of plausible ones
            # is a paste, and parsing all of them is the
            # blowup this guard exists to stop.
            if parsed >= 32:
                break
            seen.add(clause)
            parsed += 1
            if _p(clause).intent in (
                    "pause", "resume", "kill", "kill_reset",
                    "status"):
                return True
        return False
    except Exception:
        return False


def _find_saved_handle(panel, name):
    """Saved login handle for a generic service name.

    A handle saved as "spotify" is the same saved login
    asked for as "spotify.com"/"www.spotify.com", and a
    handle saved under the host spelling answers the bare
    name (crazy302). Crazy320: a known service subdomain
    (open./music./accounts./app./web./m.) and the .in /
    .co.in host spellings fold the same way. Lookalike
    hosts (spotify.example, spotify-verify, a foreign
    parent like spotify.evil.example) never match.
    """
    if not isinstance(name, str) or not name:
        return None
    base = name.strip().lower()
    # Crazy338: play/login/secure/auth/old/my/dashboard/
    # portal/api/drive/docs/mail/watch/listen subdomains
    # and .co.uk/.org/.net/.io/.app/.de/.co/.me/.tv host
    # spellings fold the same way; a foreign parent
    # (spotify.co.uk.evil.example) still keeps its dot
    # and never matches.
    for prefix in ("www.", "open.", "music.", "accounts.",
                   "app.", "web.", "m.", "play.", "login.",
                   "secure.", "auth.", "old.", "my.",
                   "dashboard.", "portal.", "api.",
                   "drive.", "docs.", "mail.", "watch.",
                   "listen.",
                   # Crazy356: sso/id/account/signin/oauth/
                   # connect/mobile subdomains fold too.
                   "sso.", "id.", "account.", "signin.",
                   "sign-in.", "oauth.", "connect.",
                   "mobile."):
        if base.startswith(prefix):
            base = base[len(prefix):]
            break
    _suffixes = (".co.in", ".co.uk",
                 # Crazy356: compound ccTLD and more
                 # country host spellings fold the same
                 # way; longest first so .com.au is not
                 # read as .au over a dotted remainder.
                 ".com.au", ".co.nz", ".com.br", ".co.jp",
                 ".com.sg", ".co.za", ".com.mx", ".com.ar",
                 ".com", ".in",
                 ".org", ".net", ".io", ".app", ".de",
                 ".co", ".me", ".tv", ".ca", ".fr", ".es",
                 ".it", ".nl", ".ae", ".au", ".nz", ".jp",
                 ".sg", ".za", ".mx", ".br")
    for suffix in _suffixes:
        if base.endswith(suffix):
            base = base[:-len(suffix)]
            break
    if not base or "." in base or \
            not re.fullmatch(r"[a-z0-9][a-z0-9-]*", base):
        return panel.broker.find(name)
    _candidates = [name, base]
    for suffix in _suffixes:
        _candidates.append(base + suffix)
        _candidates.append("www." + base + suffix)
    for prefix in ("open.", "play.", "login.",
                   # Crazy356: a handle saved under an
                   # accounts/secure/sso host spelling
                   # answers the bare name too.
                   "accounts.", "secure.", "sso.", "auth.",
                   "my.", "app.", "web.", "mobile."):
        _candidates.append(prefix + base + ".com")
    for candidate in _candidates:
        handle = panel.broker.find(candidate)
        if handle is not None:
            return handle
    return None


class PanelState:
    """One profile, one gate, one broker, one inbox. Injected in tests
    with a temp profile root; in production loads/creates the profile."""

    # Serialises lazy lock creation for __init__-less doubles
    # only; real instances initialise every lock in __init__.
    _lazy_lock_guard = threading.Lock()

    def __init__(self, profile: Optional[Profile] = None,
                 store: Optional[ProfileStore] = None,
                 broker: Optional[CredentialBroker] = None,
                 surface: Any = None,
                 model_router: Any = None,
                 router_transport: Any = None,
                 production: bool = False,
                 surface_status: str = "",
                 defer_warmup: bool = False) -> None:
        production = production is True
        self.production = production
        self.surface_status = surface_status
        # First-action warmup (speed round; gaps-speed moved
        # the spawn here): deterministic-lane regex/module
        # compilation runs on a one-shot daemon thread while
        # the rest of construction (stores, surfaces) proceeds
        # in parallel, instead of only starting after it --
        # so the first real command after panel start is
        # warm.  Production or explicit opt-in only, like
        # desktop awareness, so tests never spawn it
        # implicitly.  Readiness stays honest via
        # friday.warmup.warmup_status(); nothing here claims
        # warm before the thread reports done.
        self.warmup_started = False
        self._warmup_wanted = bool(
            production or os.getenv("JARVIS_WARMUP") == "1")
        # Boot-contention round: spawning here made the rest
        # of construction + kernel/app wiring queue behind
        # warmup's imports/regex compiles on the GIL/import
        # locks (boot-to-healthy 16-40s measured).  The
        # production server defers the spawn until the app
        # is built (start_warmup below); standalone
        # construction spawns at the end of __init__.
        if self._warmup_wanted and not defer_warmup:
            self._warmup_deferred_to_init_end = True
        else:
            self._warmup_deferred_to_init_end = False
        # An explicit JARVIS_PROFILE_DIR pin (daemon
        # --profile-dir / autostart) beats a stale profiles
        # root: pass root=None so ProfileStore resolves the
        # pin. Dry-run still wins over both (temp store).
        dry_run = (os.getenv("JARVIS_DRY_RUN") == "1"
                   or os.getenv("FRIDAY_DRY_RUN") == "1")
        pinned = bool(os.getenv(
            "JARVIS_PROFILE_DIR", "").strip())
        root = os.getenv("JARVIS_PROFILES_ROOT") or None
        if pinned and not dry_run:
            root = None  # pin wins; store resolves it
        if store is None and dry_run and (pinned or root is None):
            # Tests/dev dry-run: never touch the real profile folder.
            import tempfile
            store = ProfileStore(Path(tempfile.mkdtemp(
                prefix="jarvis-panel-")))
        self.store = store or ProfileStore(Path(root) if root else None)
        self._profile_slug = None
        self._inbox_persist_error = ""
        if profile is not None:
            self.profile = profile
        else:
            # Active-profile pointer survives rename + restart;
            # fall back to first profile only for legacy roots.
            active = self.store.active_profile()
            _pointer_error = getattr(
                self.store, "active_pointer_error", "")
            existing = self.store.list_profiles()
            chosen = active or (existing[0] if existing else None)
            self._profile_slug = chosen
            # Exact folder this boot is bound to, when the
            # reference names one (prod14-a): recovery and
            # profile_dir must stay in that folder, never
            # resolve its name as the slug twin's identity.
            self._boot_folder = None
            if chosen:
                try:
                    self.store._exact_folder(chosen)
                    self._boot_folder = chosen
                except Exception:  # noqa: BLE001 - legacy ref
                    self._boot_folder = None
            self.degraded_notices = []
            if _pointer_error:
                # Corrupt/missing/symlinked active pointer
                # (prod15-a): falling back to another
                # profile is degraded truth, never a
                # silent boot of whoever sorts first. The
                # corrupt bytes are quarantined by the
                # pointer write below, not erased.
                # An ambiguous legacy pointer still boots
                # its folder-exact choice (prod16-a): say
                # booted that folder, not "instead".
                self.degraded_notices.append(
                    _pointer_error + "; booted "
                    + (f"'{chosen}'"
                       + ("" if active else " instead")
                       if chosen else "a fresh profile")
                    + " -- switch in the Profiles section "
                    "and restart if that is not you")
            if chosen:
                try:
                    self.profile = self.store.load_boot_reference(chosen)
                except Exception as exc:
                    # Fresh identity after corruption is NOT
                    # onboarded: settings/identity were lost, so
                    # the wizard must run again instead of setup
                    # claiming a named, finished profile.
                    self.profile = Profile(
                        user_name=chosen,
                        settings={"onboarded": False})
                    try:
                        quarantined = self.store.quarantine_folder(chosen)
                        if quarantined is None and \
                                self._boot_folder is None:
                            # Legacy reference: the corrupt
                            # file load actually read lives in
                            # the identity (hashed) folder;
                            # quarantine that, never overwrite
                            # it unpreserved on the fresh save.
                            quarantined = self.store.quarantine(
                                chosen)
                    except Exception as q_exc:
                        quarantined = None
                        notice = (
                            f"profile.toml was corrupt/empty "
                            f"({_typed_error(exc)}) and could not "
                            f"be moved aside "
                            f"({_log_swallowed('profile quarantine', q_exc)}); "
                            "booted degraded in memory only, the "
                            "corrupt file was left untouched for "
                            "recovery; memory/jobs untouched")
                        self.degraded_notices.append(notice)
                    else:
                        _q = (f"quarantined to {quarantined}"
                              if quarantined else
                              "could not be moved aside "
                              "(already moved or unresolved)")
                        notice = (
                            f"profile.toml was corrupt/empty "
                            f"({_typed_error(exc)}); {_q}, booted "
                            "degraded with a fresh identity in the "
                            "same folder; finish setup again; "
                            "memory/jobs untouched")
                        # Reload-and-adopt under the
                        # profiles-root lock (prod15-a): a
                        # peer instance (or an external
                        # restore) may already have recovered
                        # this folder between our failed load
                        # and quarantine -- quarantine then
                        # returns None, or lands after the
                        # peer's save -- and saving our fresh
                        # identity over their healthy profile
                        # erased their recovery. The lock
                        # makes check+save one outcome for
                        # cooperating instances; the reload
                        # covers the rest.
                        from contextlib import ExitStack
                        _boot_lock = ExitStack()
                        try:
                            from friday.atomic_io import (
                                interprocess_lock)
                            _boot_lock.enter_context(
                                interprocess_lock(
                                    self.store.root
                                    / "active-profile.txt"))
                        except Exception:  # noqa: BLE001
                            pass  # reload check still guards
                        try:
                            try:
                                # Folder-exact when the boot
                                # reference named a folder:
                                # load_boot_reference falls
                                # back to display-name
                                # resolution once quarantine
                                # empties the folder, which
                                # adopted the slug twin's
                                # healthy profile as the
                                # "recovery" (prod14-a twin
                                # shape, caught by its
                                # holdout).
                                if self._boot_folder is not None:
                                    _recovered = self.store \
                                        .load_folder(
                                            self._boot_folder)
                                else:
                                    _recovered = self.store \
                                        .load(chosen)
                            except Exception:  # noqa: BLE001
                                _recovered = None
                            if _recovered is not None:
                                self.profile = _recovered
                                notice = (
                                    "profile.toml was "
                                    "corrupt/empty "
                                    f"({_typed_error(exc)}), "
                                    "but a healthy profile "
                                    "was already restored in "
                                    "its folder; booted that "
                                    "profile instead of "
                                    "overwriting it; "
                                    "memory/jobs untouched")
                                if active in (None, chosen):
                                    if self._boot_folder \
                                            is not None:
                                        self.store \
                                            .set_active_folder(
                                                chosen)
                                    else:
                                        self.store.set_active(
                                            chosen)
                            elif self._boot_folder is not None:
                                # Fresh identity lands back
                                # in the corrupt folder
                                # itself: saving by display
                                # name overwrote the slug
                                # twin's healthy profile
                                # (prod14-a).
                                self.store.save_folder(
                                    self._boot_folder,
                                    self.profile)
                                if active in (None, chosen):
                                    self.store \
                                        .set_active_folder(chosen)
                            else:
                                self.store.save(
                                    self.profile,
                                    set_active=False)
                                if active in (None, chosen):
                                    self.store.set_active(chosen)
                        except Exception as save_exc:
                            # The fresh identity is memory-only:
                            # the next boot re-quarantines.  Say
                            # so instead of implying persisted.
                            notice += (
                                "; saving the fresh profile failed "
                                f"({_log_swallowed('profile save', save_exc)}), "
                                "so it is not persisted yet")
                        finally:
                            _boot_lock.close()
                        self.degraded_notices.append(notice)
            else:
                self.profile = Profile(user_name="default")
            if chosen is None:
                # First boot only: recovery above may have
                # saved the chosen profile into a folder
                # the existing snapshot did not list (a
                # symlinked slug folder's hashed home),
                # and creating it again crashed boot on
                # "already exists" (prod15-a). A create
                # failure degrades visibly, never bricks.
                try:
                    self.store.create(self.profile)
                except Exception as create_exc:
                    self.degraded_notices.append(
                        "could not create the first profile "
                        f"({_log_swallowed('profile create', create_exc)}); "
                        "booted degraded in memory only")
            elif active is None:
                # Pointer names the folder, not the display
                # name (hashed collision folders differ).
                try:
                    self.store.set_active_folder(chosen)
                except Exception as pointer_exc:
                    self.degraded_notices.append(
                        "could not record the active "
                        "profile pointer "
                        f"({_log_swallowed('active pointer', pointer_exc)}); "
                        "the next boot may choose again")
                if len(existing) > 1:
                    self.degraded_notices.append(
                        "no active profile was recorded and "
                        f"{len(existing)} profiles exist; booted "
                        f"'{chosen}' (first by folder name). If "
                        "that is not you, switch in the Profiles section and restart")
        if not hasattr(self, "degraded_notices"):
            self.degraded_notices = []
        pin_error = getattr(self.store, "pin_error", "")
        if pin_error:
            self.degraded_notices.append(pin_error)
        # Removed toggles migrate to their modern equivalent;
        # old saved values never break load or silently do
        # nothing. Notes surface in the settings view.
        from friday.profile.registry import migrate_settings
        _migrated, _notes = migrate_settings(
            self.profile.settings or {})
        # Notes from profile load (already-migrated settings)
        # plus any from this pass, deduped, stay visible.
        self.settings_migration_notes = list(dict.fromkeys(
            list(getattr(self.profile,
                         "settings_migration_notes", []) or [])
            + _notes))
        self.profile.settings = _migrated
        self.gate = ProfileGate(self.profile)
        self.broker = broker or CredentialBroker(self.profile)
        self.fastpath = FastPathRouter()
        self.approvals: Dict[str, Approval] = {}
        self.tasks: Dict[str, PanelTask] = {}
        # Route handlers now run concurrently in the threadpool
        # (plain-def endpoints) alongside task executor threads:
        # guard inbox dict size changes + snapshots + persist.
        self._inbox_lock = threading.RLock()
        # Voice preview single-flight/cancel-prior fence
        # (friday.voice.preview).  Preview is explicit-action
        # only; this never enables listening/autostart.
        from friday.voice.preview import VoicePreviewCoordinator
        self._voice_preview_coordinator = \
            VoicePreviewCoordinator()
        # Approval decide is single-flight: check-pending ->
        # persist -> execute must not interleave with a second
        # decide of the same (or another) approval.
        self._decide_lock = threading.RLock()
        # Profile/settings mutations are read-merge-save:
        # concurrent PUTs must serialise or the second merge
        # (from the pre-first base) silently drops the first
        # update while both report success.
        self._profile_lock = threading.RLock()
        # Concurrent identical profile restores are one
        # double-submit (crazy210): the single-flight
        # registry must exist before the first request, not
        # be lazily created by whichever concurrent callers
        # arrive first -- two first callers each built their
        # own registry/lock (or saw the dict before its
        # lock) and both restored (run61 Windows).
        self._restore_flights: Dict[tuple, dict] = {}
        self._restore_flights_lock = threading.Lock()
        # Merge-on-save baselines (crazy210/230, prod3-a):
        # profile state as this instance last saw it on disk,
        # so a stale instance's whole-profile save keeps what
        # another instance changed instead of clobbering it.
        self._refresh_profile_baselines()
        self._executing_tasks: set = set()
        self._executing_lock = threading.Lock()
        # Short-TTL discovery caches for polled endpoints
        # (see _PRESENCE_TTL_S/_CHROME_VIEW_TTL_S).  The clock
        # is injectable so tests advance time without sleeping.
        self._cache_clock = time.monotonic
        self._presence_lock = threading.Lock()
        self._presence_cache: Dict[str, tuple] = {}
        self._chrome_view_lock = threading.Lock()
        self._chrome_view_cache: Optional[tuple] = None
        # Bounded task execution: submitting many tasks queues
        # them instead of spawning a thread per task.
        from concurrent.futures import ThreadPoolExecutor
        self._task_executor = ThreadPoolExecutor(
            max_workers=4, thread_name_prefix="jarvis-task")
        self.orb_state = OrbState.IDLE
        # kill_checker wired: the pipeline itself must see
        # a tripped kill, not only the start gate/loop.
        self.voice = VoicePipeline(
            self.profile,
            kill_checker=lambda: _kill_blocked(self))
        settings0 = self.profile.settings or {}
        self.onboarded = bool(
            _setting_bool(settings0, "onboarded")
            or (self.profile.user_name
                and self.profile.user_name != "default"
                and settings0.get("onboarded") is not False
                and _setting_bool(
                    settings0, "onboarding_completed")))
        # Legacy profiles with a real name but no flag: treat as
        # onboarded only if they were saved after onboarding existed
        # is unknowable; a named profile from the wizard completed
        # step 2 at minimum, so keep wizard away (rename bug fix).
        if self.profile.user_name and \
                self.profile.user_name != "default":
            # Legacy named profile: missing flag keeps the
            # rename-bug behaviour, a corrupt present value
            # ("false"/1) is not proof onboarding finished.
            self.onboarded = _setting_bool(
                settings0, "onboarded", default=True)
        # Slice 3: human operator. Surface is injected by the runtime
        # on the user's PC (real Chrome/desktop); without one, operator
        # tasks queue honestly instead of pretending to act.
        # The booted home is the exact folder when the
        # reference named one, else the folder that holds
        # this identity (prod14-a): slugifying a legacy
        # bare-slug reference pointed memory/jobs/kill at
        # a nonexistent (or the slug twin's) folder while
        # the profile itself loaded from its hashed home.
        _boot_folder = getattr(self, "_boot_folder", None)
        if _boot_folder:
            profile_dir = self.store.root / _boot_folder
        else:
            try:
                profile_dir = self.store.identity_folder(
                    self.profile.user_name or "default")
            except Exception:  # noqa: BLE001 - degraded boot
                profile_dir = self.store.profile_dir(
                    self._profile_slug
                    or self.profile.user_name or "default")
        if _is_link_like(profile_dir):
            # No safe home resolved (both slug and hashed
            # folders are symlinks out of the root):
            # memory/jobs/kill must not land in the
            # outside folder. A deterministic recovered
            # folder inside the root keeps state together
            # across restarts of this degraded boot.
            profile_dir = self.store.root / "recovered-profile"
            if _is_link_like(profile_dir):
                profile_dir = self.store.root / (
                    "recovered-profile-" + uuid.uuid4().hex[:8])
            self.degraded_notices.append(
                "profile folder is a symlink/junction outside the "
                "profiles root; booted degraded with state "
                f"in {profile_dir.name} instead")
        # Profile folder (or the profiles root, or the
        # recovered folder above) standing as a regular
        # file/FIFO after a torn restore used to raw-
        # crash boot at the first store mkdir with no
        # degraded notice (prod19-a). Quarantine the
        # blocker with its bytes preserved and recreate
        # the folder; if even that fails, boot degraded
        # in a recovered/temp folder instead of bricking.
        from friday.atomic_io import ensure_state_dir
        for _candidate in (
                profile_dir,
                self.store.root / "recovered-profile",
                self.store.root / (
                    "recovered-profile-"
                    + uuid.uuid4().hex[:8])):
            if _is_link_like(_candidate):
                continue
            try:
                _recovered = ensure_state_dir(_candidate)
            except Exception as exc:  # noqa: BLE001
                self.degraded_notices.append(
                    "profile folder "
                    f"{_candidate.name} was not usable "
                    f"({_log_swallowed('profile folder', exc)}); "
                    "trying a recovered folder instead")
                continue
            for _blocker, _dest in _recovered:
                self.degraded_notices.append(
                    f"{_blocker.name} was not a folder; "
                    + (f"quarantined to {_dest.name} "
                       "(bytes preserved) and recreated "
                       "as a folder"
                       if _dest is not None else
                       "its other hardlink keeps the "
                       "data, so this name was unlinked "
                       "and recreated as a folder"))
            profile_dir = _candidate
            break
        else:
            import tempfile
            profile_dir = Path(tempfile.mkdtemp(
                prefix="jarvis-recovered-profile-"))
            self.degraded_notices.append(
                "no profile folder could be made usable; "
                "booted degraded with state in a "
                "temporary folder, so it will not "
                "survive a restart")
        self.profile_dir = profile_dir
        self._recover_wrong_type_state(profile_dir)
        # Durable kill: a restart must not silently un-kill;
        # only the explicit kill/reset route clears it.
        self.kill = KillSwitch(
            state_path=profile_dir / "kill-switch.state")
        # Durable pause, same contract: a restart (update,
        # crash) must not silently un-pause and fire the
        # scheduled/background work the user held. Only an
        # explicit resume clears the marker.
        self._pause_state_path = profile_dir / "pause.state"
        self._pause_persist_error = ""
        self._paused_value = self._pause_marker_present()
        for _marker, _held in (
                (profile_dir / "kill-switch.state",
                 "killed"),
                (self._pause_state_path, "paused")):
            if _is_link_like(_marker):
                # Linked safety marker (prod31-a): fail
                # closed like the wrong-type form, but
                # boot was silent and an explicit
                # resume/reset refuses to delete through
                # a link, so the wedge needs a visible
                # reason and the manual way out.
                self.degraded_notices.append(
                    f"{_marker.name} is a link, not a "
                    f"regular file; staying {_held} "
                    "(fail closed) and an explicit "
                    + ("kill reset" if _held == "killed"
                       else "resume")
                    + " cannot clear a linked marker; "
                    "remove the link manually to clear "
                    "it")
            elif _marker.exists() \
                    and not _marker.is_file():
                self.degraded_notices.append(
                    f"{_marker.name} is not a regular "
                    f"file; staying {_held} (fail "
                    "closed) until an explicit "
                    + ("kill reset" if _held == "killed"
                       else "resume")
                    + " quarantines it")
        if self.settings_migration_notes:
            try:
                self.save()
            except Exception as exc:
                # Migrated in memory; a later save persists.
                # Until then the on-disk settings still carry
                # the legacy keys, so this is a visible
                # degraded notice, not a silent pass.
                self.degraded_notices.append(
                    "settings migration applied in memory but "
                    "saving it failed ("
                    + _log_swallowed("settings migration save",
                                     exc)
                    + "); it will retry on the next save")
        self.broker.attach_index(
            profile_dir / "credentials-index.json")
        if getattr(self.broker, "last_error", ""):
            # Corrupt/wrong-type credential index recovery
            # was recorded on the broker but never surfaced
            # at boot (prod20-a): handles lost/reset must
            # be a visible degraded notice.
            self.degraded_notices.append(
                self.broker.last_error)
        self.routines = RoutineStore(profile_dir)
        if getattr(self.routines, "load_error", ""):
            self.degraded_notices.append(
                self.routines.load_error)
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
        self.focus_snapshot_error = ""
        def _focus_snapshot():
            import sys as _sys
            if _sys.platform != "win32":
                self.focus_snapshot_error = "off_windows"
                return None
            try:
                from friday.windows.win32 import Win32Adapter
                hwnd = Win32Adapter().foreground_hwnd()
            except Exception as exc:
                # Unknown foreground != no snapshot source:
                # FocusGuard already fails closed on None;
                # keep the typed reason distinguishable.
                self.focus_snapshot_error = type(exc).__name__
                return None
            try:
                import ctypes
                class _Pt(ctypes.Structure):
                    _fields_ = [("x", ctypes.c_long),
                                ("y", ctypes.c_long)]
                _pt = _Pt()
                if not ctypes.windll.user32.GetCursorPos(
                        ctypes.byref(_pt)):
                    # No cursor reading: an honest no-snapshot
                    # beats a fabricated cursor at (0, 0).
                    self.focus_snapshot_error = "cursor_unreadable"
                    return None
                cursor = (_pt.x, _pt.y)
            except Exception as exc:
                self.focus_snapshot_error = type(exc).__name__
                return None
            self.focus_snapshot_error = ""
            user_input_ts = 0.0
            try:
                import ctypes as _ct
                import time as _time

                class _Lii(_ct.Structure):
                    _fields_ = [("cbSize", _ct.c_uint),
                                ("dwTime", _ct.c_uint)]
                _lii = _Lii()
                _lii.cbSize = _ct.sizeof(_Lii)
                if _ct.windll.user32.GetLastInputInfo(
                        _ct.byref(_lii)):
                    # dwTime is a 32-bit tick wrapping every
                    # ~49.7 days; subtracting it from
                    # GetTickCount64 exploded the age after
                    # wrap/long uptime and input read as
                    # unknown forever. Wrap-safe 32-bit age;
                    # implausible age stays unknown (0.0).
                    from friday.presence import tick_age_ms
                    _age_ms = tick_age_ms(
                        int(_ct.windll.kernel32.GetTickCount()),
                        int(_lii.dwTime))
                    if _age_ms is not None:
                        user_input_ts = _time.time() \
                            - _age_ms / 1000
                    else:
                        self.focus_snapshot_error = (
                            "last_input_tick_implausible")
                else:
                    self.focus_snapshot_error = (
                        "last_input_unreadable:"
                        "GetLastInputInfoFailed")
            except Exception as exc:
                # Unknown input time, guard fails closed; the
                # typed reason stays distinguishable.
                self.focus_snapshot_error = (
                    "last_input_unreadable:"
                    + type(exc).__name__)
                user_input_ts = 0.0
            return FocusSnapshot(foreground_hwnd=int(hwnd or 0),
                                 cursor=cursor,
                                 user_input_ts=user_input_ts)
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
        # Seed monitor geometry now (not only when the overlay
        # service starts): desktop-routine cursor intents anchor
        # at the primary monitor, and without monitors every
        # intent was invisible with no phase shown (text20).
        try:
            from friday.overlay.win32_overlay import \
                enumerate_monitors
            _monitors = enumerate_monitors()
            if _monitors:
                self.cursor.set_monitors(_monitors)
        except Exception as exc:
            _log_swallowed("monitor enumeration", exc)
        from friday.overlay.win32_overlay import Win32OverlayService
        self.overlay = Win32OverlayService(
            self.cursor, self.progress)
        self.progress.add_listener(
            lambda _event: self.overlay.wake())
        if production or os.getenv("JARVIS_OVERLAY") == "1":
            try:
                self.overlay.start()
            except Exception as exc:
                # Overlay failure never blocks the panel, but
                # it must not look like a running overlay.
                _log_swallowed("overlay start", exc)
        _unknown_ui = None
        if _setting_bool(self.profile.settings or {},
                         "perception.unknown_ui_research",
                         default=True):
            try:
                from friday.human.unknown_ui import UnknownUiHook
                _unknown_ui = UnknownUiHook(
                    cache_path=profile_dir / "unknown-ui-cache.json")
            except Exception as exc:
                _log_swallowed("unknown-ui hook init", exc)
                _unknown_ui = None
        self.operator = (
            HumanOperator(surface, self.gate, routines=self.routines,
                          unknown_ui_hook=_unknown_ui,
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
        except Exception as exc:
            _log_swallowed("chrome bridge init", exc)
            self.chrome_bridge = None
        try:
            import sys as _sys
            from friday.human.lanes import VirtualDesktopManager
            _backend = None
            if _sys.platform == "win32":
                from friday.windows.real_backends import \
                    VirtualDesktopComBackend
                _backend = VirtualDesktopComBackend()
            self.task_view = VirtualDesktopManager(
                backend=_backend,
                enabled=_setting_bool(
                    self.profile.settings or {},
                    "background.virtual_desktop_enabled"))
            # One manager: lanes status and wiring status must
            # report the same desktop state, not two snapshots.
            self.lanes.desktop = self.task_view
        except Exception as exc:
            _log_swallowed("virtual desktop init", exc)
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
        # Vision closed loop: attach the free/local router-backed
        # vision provider to the desktop hand so JARVIS itself
        # sees target crops before/after consequential actions.
        # The surface was built before the router existed, hence
        # the late attach; the getter resolves the live adapter.
        try:
            from friday.wiring import RouterVisionProvider
            _attach = getattr(self.surface,
                              "attach_vision_provider", None)
            # Attach when either vision consumer is on: the
            # provider powers closed-loop verification and
            # vision grounding alike.
            if _attach is not None and (
                    _setting_bool(
                        self.profile.settings or {},
                        "perception.vision_closed_loop",
                        default=True)
                    or _setting_bool(
                        self.profile.settings or {},
                        "perception.vision_grounding",
                        default=True)):
                _attach(RouterVisionProvider(
                    lambda: getattr(self, "router_adapter",
                                    None)))
        except Exception as exc:
            # OCR/structured refusal remains the fallback, but a
            # silently unattached vision provider must be visible
            # in logs, not discovered as blindness later.
            _log_swallowed(
                "vision provider attach (continuing with "
                "OCR/structured refusal)", exc)
        self.privacy_router = PrivacyRouter(
            self.router_adapter, self.profile, self.quota)
        from friday.human.desktop_routines import \
            preferred_apps_from_settings as _pref_apps
        self.planner = GoalPlanner(
            fastpath=self.fastpath, routines=self.routines,
            privacy_router=self.privacy_router,
            preferred_apps=_pref_apps(
                self.profile.settings or {}))
        # Presence probe + OS toast lane: notification
        # creation (scheduler inbox) also submits a governed
        # Windows toast. While paused/killed or in quiet
        # presence a non-urgent toast is deferred in the
        # lane and surfaced on resume; urgent safety/kill
        # confirmations still show. The settings toggle
        # governs all of it and the inbox always keeps the
        # notice.
        self._presence_sample_cache = None
        self._presence_sample_lock = threading.Lock()
        self._toast_presence_cache = None
        self._toast_presence_lock = threading.Lock()
        # Single-flight toast worker (run42): boot flush,
        # resume flush and sends queue in order on one
        # thread instead of racing claims and clobbering
        # _toast_thread/_toast_pending.
        self._toast_lock = threading.Lock()
        self._toast_cond = threading.Condition(
            self._toast_lock)
        self._toast_jobs = []
        self._toast_claimed = None
        self._toast_pending = False
        self._toast_worker_active = False
        self._toast_worker_idle = False
        # Bounded idle window (suite41): burst triggers
        # (boot flush, resume flush, presence-poll flush,
        # notification sends) coalesce on the one worker
        # instead of churning a thread per trigger when an
        # earlier trivial job drains first. After the
        # window the worker exits and a later enqueue
        # respawns cleanly, as before.
        self._toast_worker_idle_s = 1.0
        self._toast_thread = None
        from friday.toast import ToastLane
        self.toast_lane = ToastLane(
            enabled_fn=lambda: _setting_bool(
                self.profile.settings or {},
                "notifications.os_toast_enabled", default=True),
            kill_fn=lambda: True if _kill_blocked(self)
            else False,
            paused_fn=lambda: True if (
                _paused(self) or _paused_unknown(self))
            else False,
            presence_fn=lambda: self._toast_presence_snapshot(),
            app_id_fn=lambda: (self.profile.settings or {}).get(
                "notifications.toast_app_id"),
            # Held toasts survive restart (prod2-a): the
            # queue is durable in the profile, reloaded
            # here and flushed below if no hold applies.
            queue_path=profile_dir / "deferred-toasts.json")
        if getattr(self.toast_lane, "persistence_error", ""):
            self.degraded_notices.append(
                self.toast_lane.persistence_error)
        self.scheduler = Scheduler(
            profile_dir, self.gate, runner=self._run_job,
            notify=self._on_notification)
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
                         1 for a in self._approvals_snapshot()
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
        def _own_capabilities():
            # Live, not a boot snapshot: keys pasted/tested or a
            # local chat model detected after boot change
            # scoring. Embed/rerank-only local presence is not
            # local chat availability, and local chat is not
            # cloud availability.
            keyed_now = self.router_adapter.keyed_providers()
            local_chat = [p for p in keyed_now
                          if p.startswith("local-")]
            cloud_keyed = [p for p in keyed_now
                           if not p.startswith("local-")]
            return OwnCapabilities(
                reasoning_score=80 if keyed_now else 65,
                code_score=80 if keyed_now else 65,
                local_available=bool(local_chat),
                cloud_available=bool(cloud_keyed))
        self.escalator = Escalator(
            CliDelegationAdapter(),
            bridge=self.memory_bridge,
            own=_own_capabilities(),
            capabilities_provider=_own_capabilities,
            allow_personal=_setting_bool(
                settings, "escalation.allow_personal_context"),
            memory=self.memory)
        self.memory_import = MemoryImportStore(profile_dir)
        self.people_knowledge = PeopleKnowledge(
            profile_dir, self_name=self.profile.user_name or "")
        self.memory_brain = MemoryBrain(profile_dir, consent={
            "instagram": _setting_bool(
                settings, "memory.domain_instagram"),
            "whatsapp": _setting_bool(
                settings, "memory.domain_whatsapp"),
            "gmail": _setting_bool(settings, "memory.domain_gmail"),
        })
        def _drill_facts():
            _settings = self.profile.settings or {}
            from friday.wiring import local_chat_available
            return {
                "enabled": _setting_bool(
                    _settings, "hardening.offline_drill_enabled",
                    default=True),
                # Offline reasoning needs a detected local
                # CHAT model; embed/rerank ids and probing
                # state do not count.
                "local_model": local_chat_available(
                    getattr(self, "local_models", None)),
                "queue_available": getattr(
                    self, "cloud_client", None) is not None,
            }
        self.hardening = HardeningController(
            profile_dir, kill=self.kill,
            drill_facts_fn=_drill_facts)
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
            self.router_service, kill=self.kill,
            enabled_fn=lambda: _setting_bool(
                self.profile.settings or {},
                "router.registry_auto_refresh", default=True))
        self.local_models: dict = {"status": "not_probed"}
        self._local_models_thread = None
        if production:
            # Local-model probes can wait on loopback timeouts; they
            # must not delay panel boot, kill, or setup. Detection
            # updates status when it finishes and
            # POST /router/local/probe can force a fresh probe
            # in a threadpool (GET /router/local is read-only).
            self.local_models = {"status": "probing"}
            def _probe_local_models():
                from friday.wiring import (
                    attach_memory_models, detect_local_models)
                try:
                    result = detect_local_models(
                        self.router_service)
                    self.local_models = {
                        "status": "ready", **result}
                except Exception as exc:
                    self.local_models = {
                        "status": "error",
                        "error": _typed_error(exc)}
                    return
                # Attach embedder/reranker as soon as detection
                # lands: the panel brain must not stay on
                # hashing until a daemon maintenance tick.
                # Still this probe thread, so boot never blocks;
                # attach failures are typed in the status.
                try:
                    memory_models = attach_memory_models(
                        self.router_service, self.memory_brain,
                        self.local_models)
                except Exception as exc:
                    memory_models = {
                        "embedder": None, "reranker": None,
                        "detached": [],
                        "embedder_error": _typed_error(exc)}
                self.local_models = {
                    **self.local_models,
                    "memory_models": memory_models}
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
        _settings = self.profile.settings or {}
        self.repair = RepairPipeline(
            source_root, profile_dir / "repair-work",
            golden_tests=_golden,
            kill_switch=self.kill,
            max_attempts_per_fingerprint=_bounded_int(
                _settings.get("repair.max_attempts_per_error", 3),
                default=3, lo=1, hi=10),
            require_approval_consequential=_setting_bool(
                _settings, "repair.require_approval_consequential",
                default=True, invalid=True),
            pause_checker=lambda: _paused(self)
            or _paused_unknown(self),
            approve=lambda proposal: proposal.get("patch_hash")
            in self._repair_approved_hashes)
        self.repair_audit = self.repair.audit
        self._wire_agents()
        self._wire_voice()
        self.voice_autostart = self._maybe_autostart_voice()
        # Persistent desktop awareness: startup reconcile+tidy
        # off the boot path, then a wake watcher (a tick that
        # arrives far late means the machine slept; session
        # restore clutter is reconciled then).  Production or
        # explicit opt-in only, so tests never touch a desktop.
        self.desktop_awareness_status = {"status": "not_started"}
        if (production or os.getenv(
                "JARVIS_DESKTOP_AWARENESS") == "1") and \
                _setting_bool(self.profile.settings or {},
                              "desktop.awareness_enabled",
                              default=True):
            self._start_desktop_awareness()
        self.observer_state = {"running": False, "last": None}
        self._observer_lock = threading.Lock()
        # Conversational layer + background daemon + terminal +
        # super-abilities: chat/voice can do nearly everything
        # the panel can; daemon loops are supervised, not ad-hoc.
        # (paused was initialised from the durable marker
        # beside the kill switch; never reset it here.)
        self._ctx = None
        from friday.terminal import TerminalRunner
        _term_root = (self.profile.settings or {}).get(
            "terminal.root")
        if not isinstance(_term_root, str) or not _term_root.strip():
            _term_root = None
        from friday.protected_roots import collect_protected_roots
        self.terminal = TerminalRunner(
            Path(_term_root) if _term_root else profile_dir,
            # Install folder (runner default) + profile
            # terminal.protected_roots + env (crazy119): the
            # panel/conversation terminal lane can never
            # destructive-git the canonical tree, even after
            # exact approval.
            protected_roots=collect_protected_roots(
                settings=self.profile.settings or {}),
            kill_check=lambda: _kill_blocked(self),
            audit=lambda entry: self.memory.add_event(
                f"Terminal: {entry['argv']} -> "
                f"{entry['classification']}/{entry['category']} "
                f"ok={entry['ok']}", kind="terminal"))
        from friday.abilities import AbilityRegistry
        self.abilities = AbilityRegistry(self.profile)
        from friday.daemon import JarvisDaemon
        self.daemon = JarvisDaemon(
            self,
            scheduler_interval_s=_finite_number(
                _env_float("JARVIS_SCHEDULER_INTERVAL_S"),
                default=30.0, lo=1.0, hi=3600.0))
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
        if getattr(self.conversation,
                   "pending_load_error", ""):
            # Corrupt pending-conversation state was
            # quarantined/dropped on load: visible degraded
            # notice, same contract as routines.json.
            self.degraded_notices.append(
                self.conversation.pending_load_error)
        # Live-lookup lane (crazy100): live questions check
        # via the existing GUI search lane on the panel
        # surface (real Chrome profile, own tab) -- no API
        # connector/key, no model quota for the fetch.
        # Providers are late-bound so a surface attached or
        # a toggle flipped after boot is honoured; absent
        # surface/toggle-off stays honest needs-live-check.
        from friday.conversation.live_lookup import (
            LiveLookupLane)
        self.live_lookup = LiveLookupLane(
            surface_provider=lambda: getattr(
                self, "surface", None),
            enabled_provider=lambda: self.profile.is_enabled(
                "browser"),
            private_terms_provider=lambda: (
                getattr(self.profile, "user_name", ""),))
        self.conversation.live_lookup = self.live_lookup
        # Warmup spawns only now (standalone) or after the
        # app is built (production server, defer_warmup):
        # never during construction, where it starved boot.
        if self._warmup_deferred_to_init_end:
            self.start_warmup()
        # Held toasts reloaded from the durable queue
        # surface on boot when no pause/kill/quiet hold
        # applies (the lane re-checks and keeps the queue
        # untouched while held, exactly once when clear).
        if getattr(self.toast_lane, "deferred_count", 0):
            self._flush_deferred_toasts_async()
        # Every store is constructed by now: any DB a store
        # quarantined on open becomes a visible degraded
        # notice, never a silently-empty store.
        self._collect_quarantine_notices()

    def start_warmup(self) -> bool:
        """Spawn first-action warmup once construction/boot
        wiring is done. Idempotent; honest warmup_started."""
        if not getattr(self, "_warmup_wanted", False):
            return False
        if self.warmup_started:
            return True
        try:
            from friday.warmup import (
                start_warmup_once, warmup_status)
            # start_warmup_once is one-shot per process: a
            # False here can mean an earlier panel already
            # spawned (or finished) warmup, which is still
            # "started" for this panel's honest reporting.
            self.warmup_started = bool(
                start_warmup_once()
                or warmup_status().get("state")
                != "not_started")
        except Exception as exc:  # noqa: BLE001
            _log_swallowed("warmup spawn", exc)
        return self.warmup_started

    def _start_desktop_awareness(self) -> None:
        method = getattr(self.surface,
                         "desktop_awareness_startup", None)
        if method is None:
            self.desktop_awareness_status = {
                "status": "no_desktop_surface"}
            return
        self.desktop_awareness_status = {"status": "running"}

        def _run(reason):
            if not _setting_bool(
                    self.profile.settings or {},
                    "desktop.awareness_enabled", default=True):
                # Toggled off live: wake ticks must not run a
                # pass (the surface flag also gates it) or
                # overwrite the disabled status.
                self.desktop_awareness_status = {
                    "status": "disabled"}
                return
            try:
                result = method(reason)
                self.desktop_awareness_status = {
                    "status": "done", "reason": reason,
                    **(result or {})}
            except Exception as exc:
                self.desktop_awareness_status = {
                    "status": "error", "reason": reason,
                    "error": _typed_error(exc)}

        threading.Thread(
            target=_run, args=("startup",),
            name="jarvis-desktop-awareness",
            daemon=True).start()

        def _wake_watcher():
            last = time.monotonic()
            while True:
                time.sleep(30.0)  # wake-watch tick pacing (sleeps13: legit)
                now = time.monotonic()
                # Tick far later than scheduled: the machine
                # slept (thread frozen) and session restore
                # may have resurrected stale tabs/windows.
                if now - last > 90.0:
                    _run("wake")
                last = now

        threading.Thread(
            target=_wake_watcher,
            name="jarvis-desktop-awareness-wake",
            daemon=True).start()

    def _add_degraded_notice(self, text, key=None) -> bool:
        """Append a degraded notice exactly once per key.

        Dedupe is by exact event key, never substring
        (prod23-a): the old ``label in " ".join(notices)``
        check suppressed a second distinct unmovable
        store (both labelled "unmovable") and any store
        whose quarantine name happened to be a substring
        of an earlier notice, so real data loss booted
        silent. A label already named as a whole token
        in an existing notice (boot scan named the same
        quarantine dest) still counts as reported."""
        if not hasattr(self, "degraded_notices"):
            self.degraded_notices = []
        keys = self.__dict__.setdefault(
            "_degraded_notice_keys", set())
        if key is not None:
            if key in keys:
                return False
            keys.add(key)
        elif text in self.degraded_notices:
            # Keyless notices dedupe by exact text; keyed
            # ones by event identity, so two distinct
            # stores with identical wording (both
            # unmovable, same file name) each surface.
            return False
        self.degraded_notices.append(text)
        return True

    def _notice_mentions(self, label) -> bool:
        """True when ``label`` stands as a whole token in
        an existing notice (not merely a substring)."""
        import re as _re
        if not label:
            return False
        pattern = (r"(?<![\w.\-])" + _re.escape(label)
                   + r"(?![\w.\-])")
        return any(_re.search(pattern, notice)
                   for notice in getattr(
                       self, "degraded_notices", [])
                   if isinstance(notice, str))

    def _recover_wrong_type_state(self, profile_dir) -> None:
        """State entries restored with the wrong type
        (prod19-a): a directory/FIFO where a state file
        belongs read as "absent" in store after store --
        routines, credentials index, approvals inbox,
        task ledger, quota DB, lock sidecars -- so boot
        was silent and every later persist failed
        against the wrong type, losing state on restart
        with no degraded notice. Quarantine the blocker
        aside (bytes/contents preserved) before any
        store constructs, by file suffix rather than a
        fixed name list a new store could fall off, and
        recreate known state subfolders that stand as
        files. Links (symlinks and junctions alike)
        keep their existing per-store contracts and
        are left alone here: sweeping through a
        junction would quarantine the outside
        folder's entries as this profile's state.

        Scope is the profile root plus every immediate
        state subfolder (prod23-a): the fixed
        memory/repair list missed kernel-memory/, so a
        folder restored over events.jsonl or a kernel
        JSON tier was never swept and kernel boot then
        failed or degraded with no panel notice. Huge
        non-state trees stay skipped, like the DB scan."""
        from friday.atomic_io import (
            ensure_state_dir, quarantine_move)
        file_suffixes = (
            ".json", ".jsonl", ".db", ".state", ".toml",
            ".txt", ".log", ".lock", "-wal", "-shm")
        dir_names = ("memory", "models", "repair",
                     "repair-work", "kernel-memory",
                     "daemon")
        skip_dirs = {"models", "repair-work", "downloads",
                     "__pycache__"}
        folders = [profile_dir]
        try:
            if profile_dir.is_dir() \
                    and not _is_link_like(profile_dir):
                for child in sorted(profile_dir.iterdir()):
                    if child.name.startswith(".") \
                            or child.name.lower() in skip_dirs:
                        continue
                    try:
                        if child.is_dir() \
                                and not _is_link_like(child):
                            folders.append(child)
                    except OSError:
                        continue
        except OSError:
            pass
        for folder in folders[:258]:
            if _is_link_like(folder) or not folder.is_dir():
                continue
            try:
                entries = sorted(folder.iterdir())[:4096]
            except OSError:
                continue
            for entry in entries:
                try:
                    if entry.name.endswith(".lock") and (
                            _is_link_like(entry)
                            or _is_hardlinked_file(entry)):
                        # Linked lock leaf (prod31-a):
                        # acquisition refuses it forever
                        # (it may alias a live lock inode,
                        # so it is never healed aside),
                        # yet boot and doctor were silent
                        # while that store's every persist
                        # failed. Fail closed, visibly.
                        self._add_degraded_notice(
                            f"{entry.name} is a link, not "
                            "a regular lock file; locking "
                            "through it is refused (it may "
                            "alias a live lock), so that "
                            "store cannot persist until "
                            "the linked lock file is "
                            "removed manually",
                            key=("linked-lock", str(entry)))
                        continue
                    if _is_link_like(entry):
                        continue
                    if folder == profile_dir and \
                            entry.name in dir_names and \
                            not entry.is_dir():
                        recovered = ensure_state_dir(entry)
                        for _blocker, _dest in recovered:
                            self._add_degraded_notice(
                                f"{_blocker.name} was not "
                                "a folder; quarantined to "
                                f"{_dest.name} (bytes "
                                "preserved) and recreated "
                                "as a folder"
                                if _dest is not None else
                                f"{_blocker.name} was not "
                                "a folder; its other "
                                "hardlink keeps the data, "
                                "so this name was unlinked "
                                "and recreated as a folder",
                                key=("state-dir",
                                     str(_blocker),
                                     str(_dest)))
                        continue
                    if entry.is_file():
                        continue
                    if entry.name in (
                            "kill-switch.state",
                            "pause.state"):
                        # Safety markers fail closed: a
                        # wrong-type marker is evidence
                        # of kill/pause, never swept away
                        # into a silent un-kill/un-pause.
                        continue
                    if not entry.name.endswith(
                            file_suffixes):
                        continue
                    dest = quarantine_move(entry)
                except Exception as exc:  # noqa: BLE001
                    self._add_degraded_notice(
                        f"{entry.name} has the wrong type "
                        "for a state file and could not "
                        "be moved aside ("
                        + _log_swallowed(
                            "wrong-type state", exc)
                        + "); that store may not persist",
                        key=("wrong-type-unmovable",
                             str(entry)))
                    continue
                if dest is not None:
                    self._add_degraded_notice(
                        f"{entry.name} was not a regular "
                        f"file; quarantined to {dest.name} "
                        "(contents preserved) so its "
                        "store can persist again",
                        key=("wrong-type", str(entry),
                             str(dest)))

    def _quarantine_corrupt_dbs(self, profile_dir) -> None:
        """Corrupt DB must not brick boot (D-H2): quarantine +
        notice. Scans every profile store (root + one level),
        not a fixed name list a new store could fall off, with
        the bounded integrity check instead of reading whole
        DB files into memory at boot. Quarantine means that
        store restarts empty, so the notice says data was lost
        from it and where the corrupt copy is kept. An
        unmovable DB was NOT quarantined or recreated
        (prod23-a): saying so claimed a recovery that
        never happened while the corrupt original still
        stood in place."""
        from friday.sqlite_guard import quarantine_corrupt_dbs
        for name, dest in quarantine_corrupt_dbs(profile_dir):
            if dest == "unmovable":
                self._add_degraded_notice(
                    f"{name} was corrupt and could not be "
                    "moved aside, so it was not quarantined "
                    "or recreated empty; the corrupt "
                    "original is preserved where it stands "
                    "and that store runs degraded; other "
                    "profile data untouched",
                    key=("db-unmovable", name))
                continue
            self._add_degraded_notice(
                f"{name} was corrupt; quarantined as "
                f"{Path(dest).name} and recreated empty, "
                "so data in that store was lost/reset "
                "(corrupt copy kept for recovery); other "
                "profile data untouched",
                key=("db-quarantine", dest))

    def _collect_quarantine_notices(self, extra=()) -> None:
        """Stores that quarantine their own state on open
        record ``.quarantined``; surface every one as a
        degraded notice so no store silently starts
        empty. Holders are direct panel attributes, one
        nesting level (scheduler/memory inner stores,
        kernel tiers wrapping a JSON store), and
        ``extra`` holders built after the panel (kernel
        JSON memory in server boot, prod23-a: those
        quarantined silently). Exactly once per event:
        repeat collects and a boot-scan notice naming
        the same dest do not duplicate, and distinct
        stores never suppress each other."""
        roots = [getattr(self, "store", None)] \
            + list(vars(self).values()) + list(extra or ())
        holders = []
        seen_ids = set()
        stack = [(obj, 0) for obj in roots]
        while stack:
            obj, depth = stack.pop()
            if obj is None or isinstance(
                    obj, (str, bytes, int, float, bool,
                          Path)):
                continue
            if id(obj) in seen_ids:
                continue
            seen_ids.add(id(obj))
            if isinstance(obj, (list, tuple, set,
                                frozenset)):
                stack.extend((item, depth) for item in obj)
                continue
            if isinstance(obj, dict):
                stack.extend(
                    (item, depth)
                    for pair in obj.items()
                    for item in pair)
                continue
            holders.append(obj)
            if depth >= 1:
                continue
            try:
                children = list(vars(obj).values())
            except TypeError:
                children = []
            stack.extend((item, depth + 1)
                         for item in children)
        for attr in holders:
            for _blocker, _dest in (
                    getattr(attr, "state_dir_recovered",
                            None) or []):
                _label = (_dest.name if _dest is not None
                          else None)
                if _label and self._notice_mentions(_label):
                    continue
                self._add_degraded_notice(
                    f"{_blocker.name} was not a folder; "
                    + (f"quarantined to {_dest.name} "
                       "(bytes preserved) and recreated "
                       "as a folder"
                       if _dest is not None else
                       "its other hardlink keeps the "
                       "data, so this name was unlinked "
                       "and recreated as a folder"),
                    key=("state-dir", str(_blocker),
                         str(_dest)))
            _dir_error = getattr(
                attr, "state_dir_error", "")
            if isinstance(_dir_error, str) and _dir_error:
                self._add_degraded_notice(
                    _dir_error,
                    key=("state-dir-error", _dir_error))
            # Wrong-type ledger/audit/marker recovery a
            # store recorded on open (prod20-a): same
            # visible-degraded contract, never a silent
            # restart-empty chain.
            for _field in ("recovered", "last_recovery"):
                _note = getattr(attr, _field, "")
                if isinstance(_note, str) and _note:
                    self._add_degraded_notice(
                        _note, key=("recovery-note", _note))
        for attr in holders:
            dest = getattr(attr, "quarantined", None)
            if not dest or not isinstance(dest, str):
                continue
            _path = None
            for _field in ("_path", "store_path", "path",
                           "db_path", "_db_path",
                           "file_path"):
                _candidate = getattr(attr, _field, None)
                if isinstance(_candidate, (str, Path)) \
                        and str(_candidate):
                    _path = Path(_candidate)
                    break
            name = _path.name if _path is not None \
                else type(attr).__name__
            kind = getattr(attr, "quarantine_kind", None)
            if dest == "unmovable" or kind == "unmovable":
                # Honest unmovable wording (prod23-a):
                # nothing was moved, copied aside, or
                # recreated empty; the corrupt original
                # is the only copy and still stands.
                self._add_degraded_notice(
                    f"{name} could not be moved aside "
                    "or opened in place, so it was not "
                    "quarantined or recreated empty; the "
                    "original is preserved where it "
                    "stands and that store runs "
                    "degraded rather than overwriting "
                    "the only copy",
                    key=("quarantine-unmovable",
                         id(attr), name))
                continue
            label = Path(dest).name
            if self._notice_mentions(label):
                # Boot scan already named this exact
                # quarantine dest: reported, exactly once.
                keys = self.__dict__.setdefault(
                    "_degraded_notice_keys", set())
                keys.add(("quarantine", dest))
                continue
            if kind == "copy":
                text = (
                    f"{name} had corrupt or dropped "
                    f"entries; the original was preserved "
                    f"as {label} (contents preserved) "
                    "and the readable entries were kept, "
                    "so only the dropped entries were "
                    "lost unless recovered from that copy")
            else:
                text = (
                    f"{name} was corrupt; quarantined as "
                    f"{label} and recreated empty, so "
                    "data in that store was lost/reset "
                    "(corrupt copy kept for recovery)")
            self._add_degraded_notice(
                text, key=("quarantine", dest))
        # Kernel event log (prod24-a): corrupt/duplicate/
        # tampered lines skipped by the boot scan/replay
        # were only a count on the store, so the panel
        # booted healthy over lost history. Surface each
        # damaged log exactly once per distinct count;
        # the log itself is preserved in place.
        for attr in holders:
            skipped = getattr(
                attr, "last_replay_skipped", None)
            if isinstance(skipped, bool) or not isinstance(
                    skipped, int) or skipped <= 0:
                continue
            _path = None
            for _field in ("_path", "store_path", "path",
                           "db_path", "_db_path",
                           "file_path"):
                _candidate = getattr(attr, _field, None)
                if isinstance(_candidate, (str, Path)) \
                        and str(_candidate):
                    _path = Path(_candidate)
                    break
            name = _path.name if _path is not None \
                else "event log"
            self._add_degraded_notice(
                f"{name} had {skipped} corrupt, duplicate "
                "or tampered line(s) that were skipped on "
                "replay, so those events were lost; the "
                "log file is preserved where it stands "
                "and the rest of the history loaded",
                key=("event-log-skipped", id(attr),
                     skipped))


    def close(self) -> None:
        """Release every profile-store DB handle this panel
        holds (direct stores and one nesting level, e.g. the
        scheduler's).  A restart/upgrade/corrupt-DB quarantine
        on Windows cannot rename or overwrite a DB another
        live panel still has open; POSIX masks that.  Safe to
        call twice; the panel is not usable afterwards."""
        from friday.sqlite_guard import close_store
        # Stop the daemon and release daemon.log first:
        # Windows cannot rename/delete the profile dir
        # while the log handler holds it (WinError 32).
        daemon = getattr(self, "daemon", None)
        stop = getattr(daemon, "stop", None)
        if callable(stop):
            try:
                stop()
            except Exception:  # noqa: BLE001
                pass
        try:
            from friday.daemon.logs import (
                close_daemon_logging)
            close_daemon_logging()
        except Exception:  # noqa: BLE001
            pass
        self.close_errors = []
        # Bounded to the documented depth (prod3-a): direct
        # stores plus one nesting level. The unbounded walk
        # traversed the whole reachable object graph (4840
        # "unwalkable" locks/functions/contextvars recorded as
        # close errors on a healthy panel, so close_errors
        # meant nothing) and could close SQLite handles this
        # panel does not own but merely references.
        # Depth is the SHALLOWEST reach (run49): the router
        # service is both a direct panel attribute and nested
        # inside the adapter/privacy router, and whichever
        # path popped first at depth 1 poisoned the seen-set,
        # so its quota ledger (bench/router.db) never closed
        # and Windows teardown unlink hit WinError 32 while
        # POSIX hid it.  An object first reached deep is
        # revisited when a shallower path reaches it; plain
        # containers do not consume the nesting level (a list
        # of stores inside a component is still that
        # component's stores); and closing an object's own
        # connection does not prune its nested stores.
        best_depth = {}
        errored = set()
        stack = [(obj, 0) for obj in vars(self).values()]
        while stack:
            obj, depth = stack.pop()
            if obj is None or isinstance(
                    obj, (str, bytes, int, float, bool, Path)):
                continue
            if best_depth.get(id(obj), depth + 1) <= depth:
                continue
            best_depth[id(obj)] = depth
            if isinstance(obj, (list, tuple, set, frozenset)):
                stack.extend((item, depth) for item in obj)
                continue
            if isinstance(obj, dict):
                # Keys too: a store used as a mapping key
                # is still a held handle.
                stack.extend(
                    (item, depth)
                    for pair in obj.items()
                    for item in pair)
                continue
            close_store(obj)
            if depth >= 1:
                continue
            # vars() plus __slots__ (run50-fix-b2): a
            # slots component has no vars() but can still
            # hold a store, and a mixed class can hold
            # stores in both places.
            children = []
            walkable = False
            try:
                children.extend(vars(obj).values())
                walkable = True
            except TypeError:
                pass
            for klass in type(obj).__mro__:
                slots = klass.__dict__.get("__slots__")
                if isinstance(slots, str):
                    slots = (slots,)
                for slot in slots or ():
                    if slot in ("__dict__", "__weakref__"):
                        continue
                    walkable = True
                    try:
                        children.append(getattr(obj, slot))
                    except AttributeError:
                        pass
            if walkable:
                stack.extend(
                    (item, depth + 1) for item in children)
                continue
            # A direct panel attribute that cannot be
            # walked may hold an open DB handle that
            # blocks restart/rename: name it, do not
            # report a clean close. Locks/functions/etc.
            # hold no store in vars by construction.
            import types as _types
            if isinstance(obj, _types.ModuleType) or \
                    callable(obj) or type(obj).__module__ \
                    in ("threading", "_thread",
                        "contextvars", "collections",
                        "queue", "re"):
                continue
            if id(obj) not in errored:
                errored.add(id(obj))
                self.close_errors.append(
                    f"{type(obj).__name__}:TypeError")
        # Release idle cached interprocess-lock sidecar
        # fds too (run50-fix-b2): panel commands cache
        # them (pending-conversation/active-profile
        # sidecars), and a surviving handle blocks
        # deleting/replacing the profile tree on Windows
        # exactly like an open DB.  Idle-only, so a lock
        # another live panel is holding is untouched and
        # its next acquisition simply reopens.
        try:
            from friday.atomic_io import close_cached_locks
            close_cached_locks()
        except Exception as exc:
            self.close_errors.append(
                f"close_cached_locks:{type(exc).__name__}")

    def _degraded_notices_view(self) -> list:
        """Boot notices plus leftover corrupt-DB artifacts, so
        doctor still reports the data loss on later boots when
        the in-memory notice from quarantine day is gone."""
        from friday.secrets_text import contains_secret

        def _safe_notice(text):
            text = text if isinstance(text, str) else str(text)
            if contains_secret(text):
                try:
                    from friday.escalation.core import redact
                    text = redact(text)
                except Exception:  # noqa: BLE001
                    text = "[redacted notice]"
            if len(text) > 2000:
                # Named truncation (prod24-a): a bare cut
                # hid the rest of a notice silently.
                marker = (f"\u2026 [truncated: {len(text)} "
                          "chars total, rest not shown]")
                return text[:2000 - len(marker)].rstrip() \
                    + marker
            return text

        notices = [_safe_notice(n) for n in
                   getattr(self, "degraded_notices", [])]
        persist_error = getattr(self, "_inbox_persist_error", "")
        if persist_error:
            notices.append(
                "approvals/tasks inbox could not be saved ("
                + persist_error + "); decisions and tasks are "
                "held in memory only and would not survive a "
                "restart")
        try:
            from friday.sqlite_guard import quarantine_artifacts
            # Whole-token dedupe, not substring
            # (prod23-a), and wording that stays true
            # for JSON copy-salvage artifacts too: not
            # every kept copy means the store restarted
            # empty, but some/all earlier data is gone
            # from the live store either way.
            import re as _re
            for artifact in quarantine_artifacts(
                    self.profile_dir):
                _label = Path(artifact).name
                _pattern = (r"(?<![\w.\-])"
                            + _re.escape(_label)
                            + r"(?![\w.\-])")
                if any(_re.search(_pattern, notice)
                       for notice in notices):
                    continue
                notices.append(
                    f"corrupt state copy kept at "
                    f"{artifact}; that store lost/reset "
                    "some or all of its earlier data "
                    "unless recovered from the corrupt "
                    "copy")
        except Exception as exc:
            # An unscannable profile dir is not "no data
            # loss": say the check itself failed.
            notices.append(
                "could not check for quarantined corrupt "
                "state copies (" + _typed_error(exc) + "); any "
                "earlier data-loss notice may be missing")
        return [_safe_notice(n) for n in notices]

    # -- durable pause (mirrors the kill switch contract) --
    def _pause_marker_present(self) -> bool:
        path = getattr(self, "_pause_state_path", None)
        if path is None:
            return False
        try:
            path.lstat()
            return True
        except FileNotFoundError:
            # Blocked by a non-folder ancestor: the
            # marker is inaccessible, not absent --
            # exists() read it as resumed (prod20-a,
            # mirrors KillSwitch).
            ancestor = path.parent
            while True:
                try:
                    ancestor.lstat()
                except FileNotFoundError:
                    if ancestor.parent == ancestor:
                        return True
                    ancestor = ancestor.parent
                    continue
                except OSError:
                    return True
                return not ancestor.is_dir()
        except OSError:
            return True  # unreadable is not resumed

    def _recover_pause_marker(self, path) -> None:
        """Explicit pause/resume quarantines a wrong-type
        marker/parent (prod20-a, mirrors KillSwitch):
        folder/FIFO/broken or folder-pointing link is
        preserved aside exactly once instead of staying
        paused until manual removal. A link to a regular
        file keeps the refusal. Boot never recovers."""
        from friday.atomic_io import (
            ensure_state_dir, recover_wrong_type_state_file)
        if _is_link_like(path.parent):
            # ensure_state_dir leaves a link to a real
            # directory alone (deliberate relocation);
            # the profile folder contract refuses a
            # linked folder, so a mid-run swap of the
            # folder for a junction must not let the
            # pause marker land outside it.  The
            # setter catches this and stays paused /
            # in-memory-paused, fail closed.
            raise OSError(
                "pause state folder is a "
                "symlink/junction; refusing to write "
                "the marker through it")
        notes = []
        for blocker, dest in ensure_state_dir(path.parent):
            notes.append(
                f"{blocker.name} was not a folder; "
                + (f"quarantined to {dest.name}"
                   if dest is not None else
                   "unlinked (hardlink keeps the data)"))
        dest = recover_wrong_type_state_file(path)
        if dest is not None:
            notes.append(
                "pause marker was not a regular file; "
                f"quarantined to {dest.name} (contents "
                "preserved)")
        for note in notes:
            if note not in self.degraded_notices:
                self.degraded_notices.append(note)

    @property
    def paused(self):
        if "_paused_value" not in self.__dict__ and \
                "_pause_state_path" not in self.__dict__:
            # Panel double without __init__: missing stays
            # missing (unknown), never a fabricated False.
            raise AttributeError("paused")
        value = self.__dict__.get("_paused_value", False)
        if type(value) is not bool:
            return value  # corrupt: unknown, fail closed
        return value or self._pause_marker_present()

    @paused.setter
    def paused(self, value) -> None:
        if type(value) is not bool:
            self._paused_value = value
            return
        path = getattr(self, "_pause_state_path", None)
        if value:
            # In-memory pause lands first and stands even if
            # persistence fails; the failure is degraded
            # truth, never a silent un-pause on restart.
            self._paused_value = True
            if path is None:
                return
            try:
                self._recover_pause_marker(path)
                if _is_link_like(path):
                    raise OSError(
                        "pause state path is a "
                        "symlink/junction")
                from friday.atomic_io import write_text_atomic
                write_text_atomic(path, "paused\n")
            except Exception as exc:  # noqa: BLE001
                self._pause_persist_error = _log_swallowed(
                    "pause persist", exc)
                notice = (
                    "pause is in memory only; saving it failed ("
                    + self._pause_persist_error
                    + "), so a restart would resume work")
                if notice not in self.degraded_notices:
                    self.degraded_notices.append(notice)
            else:
                self._pause_persist_error = ""
            return
        was_paused = self.__dict__.get(
            "_paused_value") is True or (
                path is not None
                and self._pause_marker_present())
        # Resume: the durable marker goes first. If it cannot
        # be removed the panel stays paused, so a restart
        # cannot resurrect a pause the user was told cleared
        # (or clear one they were not).
        if path is not None and self._pause_marker_present():
            try:
                self._recover_pause_marker(path)
                if _is_link_like(path):
                    raise OSError(
                        "pause state path is a "
                        "symlink/junction")
                path.unlink(missing_ok=True)
            except Exception as exc:  # noqa: BLE001
                self._paused_value = True
                self._pause_persist_error = _log_swallowed(
                    "pause clear", exc)
                return
        self._paused_value = False
        self._pause_persist_error = ""
        if was_paused:
            # Resume surfaces toasts held while paused
            # (exactly once; the lane re-checks kill/quiet).
            # Every resume route converges on this setter:
            # daemon, conversation and panel alike.
            flush = getattr(
                self, "_flush_deferred_toasts_async", None)
            if callable(flush):
                flush()

    # -- approvals/tasks persistence (D-H3) --
    def _inbox_path(self):
        return self.profile_dir / "approvals-tasks.json"

    # Terminal inbox entries kept for the panel/history; active
    # tasks and pending approvals are never pruned.
    _INBOX_KEEP_TERMINAL = 200

    def _tasks_snapshot(self) -> List[PanelTask]:
        with self._inbox_lock:
            return list(self.tasks.values())

    def _approvals_snapshot(self) -> List[Approval]:
        with self._inbox_lock:
            now = time.time()
            for approval in self.approvals.values():
                if approval.status != "pending":
                    continue
                if _approval_expired(approval, now):
                    # Past-due/corrupt/over-long expiry is
                    # expired, not a decision the user still
                    # owes. Every unexpired approval stays
                    # listed (uncapped).
                    approval.status = "expired"
            return list(self.approvals.values())

    def _add_task(self, task: PanelTask) -> None:
        with self._inbox_lock:
            self.tasks[task.id] = task

    def _add_approval(self, approval: Approval) -> Approval:
        """Add, deduping a double-clicked identical request.

        A pending approval for the same toggle/action/amount/
        detail/task is the same decision already awaiting the
        user; a second copy would stay live after the first
        is decided and could be approved again. Returns the
        approval that stands (existing or new).

        A binding that validly covers the approval's current
        fields in a weaker form (legacy action+amount+detail,
        or toggle/task-bound at creation) is upgraded here to
        the full identity binding (crazy129), so any later
        mutation of toggle/task/id/expiry is detectable at
        decide time.  A binding valid for no current field
        set is left untouched and refused at decide."""
        from friday.mechanisms import exact_approval_binding
        with self._inbox_lock:
            if approval.binding and approval.status == "pending":
                now = time.time()
                for existing in self.approvals.values():
                    if (existing.status == "pending"
                            and existing.toggle == approval.toggle
                            and _dedupe_norm(existing.action)
                            == _dedupe_norm(approval.action)
                            and existing.amount == approval.amount
                            and _dedupe_norm(existing.detail)
                            == _dedupe_norm(approval.detail)
                            and existing.task_id == approval.task_id
                            and existing.binding
                            and approval.binding
                            # Full expiry truth, not just a
                            # future expires_at: deduping onto
                            # an over-long/future-created card
                            # returns a decision that listing
                            # expires and decide refuses, so
                            # the fresh request is lost.
                            and not _approval_expired(
                                existing, now)):
                        return existing
                weaker = {
                    exact_approval_binding(
                        approval.action, approval.amount,
                        approval.detail),
                    exact_approval_binding(
                        approval.action, approval.amount,
                        approval.detail,
                        toggle=approval.toggle),
                    exact_approval_binding(
                        approval.action, approval.amount,
                        approval.detail,
                        task_id=approval.task_id),
                    exact_approval_binding(
                        approval.action, approval.amount,
                        approval.detail, toggle=approval.toggle,
                        task_id=approval.task_id),
                }
                if approval.binding in weaker:
                    approval.binding = exact_approval_binding(
                        approval.action, approval.amount,
                        approval.detail, toggle=approval.toggle,
                        task_id=approval.task_id,
                        approval_id=approval.id,
                        expires_at=approval.expires_at,
                        created_at=approval.created_at)
            self.approvals[approval.id] = approval
            return approval

    def resume_paused_tasks(self) -> int:
        """Re-drive tasks queued by pause (daemon resume).

        Only tasks carrying the paused_queued marker: they
        were submitted for execution, claimed queued in
        _begin_task_execution, and their executor thread
        ended. No-surface and restart-loaded queued tasks
        have no marker and stay queued honestly. Kill/paused
        state is re-checked by _begin_task_execution on the
        re-drive, so a kill racing resume still wins.
        """
        if _paused(self) or _paused_unknown(self) \
                or _kill_blocked(self):
            return 0
        self._flush_deferred_toasts_async()
        resumed = 0
        for task in self._tasks_snapshot():
            if task.status != "queued" or not isinstance(
                    task.evidence, dict) or \
                    task.evidence.get("paused_queued") is not True:
                continue
            # Marker stays until execution actually begins:
            # if the paused executor thread is still exiting,
            # this call single-flights away and its wrapper
            # re-drives on exit instead of losing the task.
            _execute_task(self, getattr(self, "_task_ctx", None),
                          task)
            resumed += 1
        return resumed

    def _prune_inbox_locked(self) -> None:
        """Bound inbox growth. Caller holds _inbox_lock."""
        terminal = [t for t in self.tasks.values()
                    if t.status not in (
                        "queued", "running", "waiting_approval")]
        if len(terminal) > self._INBOX_KEEP_TERMINAL:
            terminal.sort(key=lambda t: _finite_number(
                t.created_at, default=0.0) or 0.0)
            for task in terminal[:-self._INBOX_KEEP_TERMINAL]:
                self.tasks.pop(task.id, None)
        decided = [a for a in self.approvals.values()
                   if a.status != "pending"]
        if len(decided) > self._INBOX_KEEP_TERMINAL:
            decided.sort(key=lambda a: _finite_number(
                a.created_at, default=0.0) or 0.0)
            for approval in decided[:-self._INBOX_KEEP_TERMINAL]:
                self.approvals.pop(approval.id, None)

    def _read_disk_inbox(self):
        """Parsed on-disk inbox, or None when absent.

        Caller holds the per-path + interprocess persist
        locks (so no cooperating peer can swap the file
        between read and write) but NOT _inbox_lock:
        that lock is also the task-transition lock, and
        a slow-disk merge read under it stalled every
        transition and orb/approvals snapshot for the
        whole read (run60-b, seconds on a busy disk).
        Raises on a corrupt/symlinked disk inbox so
        persist fails closed instead of overwriting the
        only copy.
        """
        path = self._inbox_path()
        if _is_link_like(path):
            raise ValueError(
                "inbox is a symlink/junction; refusing to "
                "overwrite it")
        if not path.is_file():
            if path.exists():
                # Wrong-type disk inbox is corrupt state,
                # not an absent one (prod20-a): persist
                # recovery quarantines it first; anything
                # still standing here fails closed.
                raise ValueError(
                    "inbox is not a regular file; "
                    "refusing to overwrite it")
            return None
        from friday.bounded_io import read_text_capped

        def _no_dupes(pairs):
            obj = {}
            for key, value in pairs:
                if key in obj:
                    raise ValueError(
                        "duplicate JSON key in inbox")
                obj[key] = value
            return obj

        disk = json.loads(
            read_text_capped(path, 8 * 1024 * 1024),
            object_pairs_hook=_no_dupes)
        if not isinstance(disk, dict):
            raise ValueError("inbox is not an object")
        for key in ("approvals", "tasks"):
            if key in disk and not isinstance(disk[key], list):
                raise ValueError(f"inbox {key} is not a list")
        return disk

    def _merge_parsed_disk_inbox_locked(
            self, data: dict, disk) -> None:
        if disk is None:
            return

        def _merge(key, decided_statuses, live_statuses,
                   objects):
            disk_by_id = {}
            for entry in disk.get(key, []):
                if isinstance(entry, dict) and isinstance(
                        entry.get("id"), str) and entry["id"]:
                    disk_by_id[entry["id"]] = entry
            merged = []
            seen = set()
            for entry in data[key]:
                entry_id = entry.get("id")
                seen.add(entry_id)
                disk_entry = disk_by_id.get(entry_id)
                if disk_entry is not None and \
                        disk_entry.get("status") in \
                        decided_statuses and \
                        entry.get("status") in live_statuses and \
                        entry_id not in getattr(
                            self, "_approval_rollback_ids", ()):
                    # First terminal/decided outcome wins,
                    # whichever instance recorded it.
                    merged.append(disk_entry)
                    obj = objects.get(entry_id)
                    if obj is not None:
                        obj.status = disk_entry["status"]
                        if isinstance(
                                disk_entry.get("result"), str):
                            obj.result = disk_entry["result"]
                else:
                    merged.append(entry)
            for entry_id, entry in disk_by_id.items():
                if entry_id not in seen:
                    merged.append(entry)
            # Bound terminal history in the merged payload
            # exactly as _prune_inbox_locked bounds memory;
            # live entries are never pruned.
            terminal = [e for e in merged
                        if e.get("status") in decided_statuses]
            if len(terminal) > self._INBOX_KEEP_TERMINAL:
                terminal.sort(key=lambda e: _finite_number(
                    e.get("created_at"), default=0.0) or 0.0)
                drop = {id(e) for e in terminal[
                    :-self._INBOX_KEEP_TERMINAL]}
                merged = [e for e in merged
                          if id(e) not in drop]
            data[key] = merged

        _merge("approvals",
               ("approved", "always", "denied", "expired"),
               ("pending",), self.approvals)
        _merge("tasks", tuple(_TERMINAL_TASK_STATUSES),
               ("queued", "running", "waiting_approval",
                "paused", "blocked", "cancelling"),
               self.tasks)

    def persist_inbox(self) -> bool:
        """Persist approvals/tasks; True only when durable.

        A swallowed failure here resurrects decided approvals
        (and loses pending ones) on restart, so the failure is
        logged with its type, remembered for the degraded
        notices, and returned for consequential callers to
        fail closed on.
        """
        if getattr(self, "_inbox_quarantine_failed", False):
            # A corrupt inbox could not be moved aside at load:
            # writing now would destroy the only copy of that
            # state. Fail honest until storage is fixed.
            self._inbox_persist_error = (
                "corrupt inbox could not be quarantined; "
                "refusing to overwrite it")
            return False
        try:
            # Merge-on-persist under a per-path lock: a stale
            # second instance (reload overlap) writing its
            # old view resurrected decided approvals, revived
            # killed tasks and dropped entries the other
            # instance added. Disk terminal/decided state
            # wins over stale pending/active memory, disk-only
            # entries survive, and a corrupt/symlinked inbox
            # on disk is never overwritten blind.
            # The per-path lock above is in-process only: two
            # processes (owner + second instance) could merge
            # from the same snapshot and the later write
            # resurrected a denied approval to pending
            # (prod6-a, reproduced cross-process). The
            # inter-process lock serialises merge+write.
            # Heal a mid-run link/wrong-type swap BEFORE
            # the per-file lock (prod30-a): that lock
            # refuses a hardlinked leaf and resolves
            # through a symlink, so recovery inside it
            # never ran for the hardlink form and every
            # persist failed forever with boot silent.
            from friday.atomic_io import (
                interprocess_lock,
                recover_linked_or_wrong_type_state_file)
            _dest = recover_linked_or_wrong_type_state_file(
                self._inbox_path())
            with _inbox_persist_lock(self._inbox_path()), \
                    interprocess_lock(self._inbox_path()):
                if _dest is not None:
                    _note = (
                        "approvals/tasks inbox was not a "
                        "regular file; quarantined to "
                        f"{_dest.name} (contents preserved) "
                        "and re-persisted from memory")
                    if _note not in self.degraded_notices:
                        self.degraded_notices.append(_note)
                # Disk read outside _inbox_lock (run60-b):
                # the persist locks above already exclude
                # peer writers, and in-process transitions
                # landing during the read are captured by
                # the snapshot taken after it, under the
                # lock, exactly as before.
                disk = self._read_disk_inbox()
                with self._inbox_lock:
                    self._prune_inbox_locked()
                    data = {
                        "approvals": [a.to_dict() for a in
                                      self.approvals.values()],
                        "tasks": [t.to_dict() for t in
                                  self.tasks.values()]}
                    self._merge_parsed_disk_inbox_locked(
                        data, disk)
                from friday.atomic_io import write_text_atomic
                from friday.secrets_text import redact_obj
                write_text_atomic(
                    self._inbox_path(),
                    json.dumps(redact_obj(data)))
        except Exception as exc:
            self._inbox_persist_error = _log_swallowed(
                "approvals/tasks inbox persist", exc)
            return False
        self._inbox_persist_error = ""
        return True

    def _load_inbox(self, _attempt: int = 0) -> None:
        path = self._inbox_path()
        # Wrong-type/linked inbox standalone (prod20-a):
        # a folder/FIFO read as an absent inbox (silent
        # empty, every persist failing) when the panel
        # sweep had not run; quarantine it visibly.
        try:
            from friday.atomic_io import (
                recover_linked_or_wrong_type_state_file)
            _dest = recover_linked_or_wrong_type_state_file(
                path)
        except Exception as exc:  # noqa: BLE001
            self._inbox_quarantine_failed = True
            self.degraded_notices.append(
                "approvals/tasks inbox is not a regular "
                "file and could not be quarantined ("
                + _typed_error(exc)
                + "); started with empty inbox and "
                "refusing to overwrite it")
            return
        if _dest is not None:
            self._inbox_quarantine_failed = False
            self.degraded_notices.append(
                "approvals/tasks inbox was not a regular "
                f"file; quarantined to {_dest.name} "
                "(contents preserved) and started with "
                "empty inbox")
            return
        if not path.is_file():
            return
        from friday.atomic_io import file_signature
        _inbox_sig = file_signature(path)
        try:
            if _is_link_like(path):
                # Like profile.toml: a symlinked inbox imports
                # another profile's tasks/approvals (or a planted
                # file) as this profile's own state.
                raise ValueError(
                    "inbox is a symlink/junction; refusing to load "
                    "state from outside the profile")
            from friday.bounded_io import read_text_capped

            def _no_dupes(pairs):
                obj = {}
                for key, value in pairs:
                    if key in obj:
                        # Last-key-wins would silently hide a
                        # whole task/approval list.
                        raise ValueError(
                            "duplicate JSON key in inbox")
                    obj[key] = value
                return obj

            data = json.loads(read_text_capped(
                path, 8 * 1024 * 1024),
                object_pairs_hook=_no_dupes)
            if not isinstance(data, dict):
                raise ValueError("inbox is not an object")
            # One key missing is an old shape (pre-approvals
            # inboxes); neither key, or a non-list value, is a
            # shape the writer never produces. Loading it as
            # empty let the next persist wipe it silently.
            if "tasks" not in data and "approvals" not in data:
                raise ValueError(
                    "inbox has neither tasks nor approvals")
            for key in ("tasks", "approvals"):
                if key in data and not isinstance(
                        data[key], list):
                    raise ValueError(f"inbox {key} is not a list")
            now = time.time()
            loaded_approvals = {}
            loaded_tasks = {}
            # Exact duplicate rows (restore/merge artefact)
            # merge; a conflicting reuse of an id still
            # fails the whole load closed (prod21-a).
            _seen_approval_rows = {}
            _seen_task_rows = {}
            _deduped_rows = 0

            def _text(value, limit):
                return value[:limit] if isinstance(value, str) \
                    else None

            for item in data.get("approvals", []) \
                    if isinstance(data.get("approvals"), list) \
                    else []:
                # A corrupt entry (NaN amount, duplicate id,
                # missing fields) must never load as a live
                # decision; the whole load fails with the
                # empty-inbox notice (all-or-nothing).
                if not isinstance(item, dict):
                    raise ValueError("approval entry is not "
                                     "an object")
                approval_id = _text(item.get("id"), 128)
                toggle = _text(item.get("toggle"), 64)
                action = _text(item.get("action"), 2000)
                if not approval_id or not toggle or not action:
                    # KeyError shape kept for the notice.
                    raise KeyError(
                        "approval id/toggle/action missing")
                if approval_id in loaded_approvals:
                    if _seen_approval_rows.get(
                            approval_id) == item:
                        _deduped_rows += 1
                        continue
                    raise ValueError("duplicate approval id")
                _seen_approval_rows[approval_id] = item
                amount = item.get("amount")
                if amount is not None:
                    amount = _finite_number(amount, default=None)
                    if amount is None or amount <= 0:
                        raise ValueError(
                            "approval amount is not finite "
                            "positive")
                status = item.get("status", "pending")
                if status not in ("pending", "approved", "always",
                                  "denied", "expired"):
                    status = "expired"
                created = _finite_number(
                    item.get("created_at", now), default=now)
                # Missing/corrupt expiry is expired, never a
                # fresh 24h grant on every restart.
                expires = _finite_number(
                    item.get("expires_at"), default=None)
                if expires is None:
                    # A non-finite expiry would never expire.
                    status = "expired"
                    expires = now
                approval = Approval(
                    approval_id, toggle, action,
                    _text(item.get("detail", ""), 4000) or "",
                    amount, status,
                    _text(item.get("task_id", ""), 128) or "",
                    _text(item.get("binding", ""), 512) or "",
                    created, expires)
                if approval.status == "pending" and \
                        approval.expires_at < now:
                    approval.status = "expired"
                loaded_approvals[approval.id] = approval
            for item in data.get("tasks", []) \
                    if isinstance(data.get("tasks"), list) else []:
                if not isinstance(item, dict):
                    raise ValueError("task entry is not an object")
                task_id = _text(item.get("id"), 128)
                goal = _text(item.get("goal"), 20000)
                if not task_id or goal is None:
                    raise KeyError("task id/goal missing")
                if task_id in loaded_tasks:
                    if _seen_task_rows.get(task_id) == item:
                        _deduped_rows += 1
                        continue
                    raise ValueError("duplicate task id")
                _seen_task_rows[task_id] = item
                status = item.get("status", "queued")
                if status not in (
                        "queued", "running", "waiting_approval",
                        "done", "error", "denied", "killed",
                        "unverified", "paused", "blocked",
                        "cancelling"):
                    status = "error"
                # NaN/inf evidence (Python json accepts the
                # constants) must not round-trip back out as
                # invalid JSON or a fabricated measurement.
                def _clean_evidence(value, depth=0):
                    if depth > 6:
                        return None
                    if isinstance(value, dict):
                        from itertools import islice
                        from friday.secrets_text import (
                            contains_secret)
                        out = {}
                        for k, v in islice(value.items(), 100):
                            if not isinstance(k, str) \
                                    or contains_secret(k):
                                continue
                            # Secret-named keys redact on load
                            # too, not only on to_dict export.
                            out[k[:200]] = (
                                "[redacted]"
                                if secret_key_name(k) else
                                _clean_evidence(v, depth + 1))
                        return out
                    if isinstance(value, list):
                        return [_clean_evidence(v, depth + 1)
                                for v in value[:100]]
                    if isinstance(value, float):
                        return value if math.isfinite(
                            value) else None
                    if isinstance(value, int) \
                            and not isinstance(value, bool):
                        # Several-thousand-digit ints from a
                        # corrupt inbox break JSON encoding.
                        return value if -10**18 <= value \
                            <= 10**18 else None
                    if isinstance(value, str):
                        from friday.secrets_text import (
                            contains_secret)
                        if contains_secret(value):
                            try:
                                from friday.escalation.core \
                                    import redact
                                value = redact(value)
                            except Exception:
                                value = "[redacted]"
                        return value[:20000]
                    if isinstance(value, bool) or value is None:
                        return value
                    return None
                evidence = _clean_evidence(
                    item.get("evidence", {}))
                task = PanelTask(
                    task_id, goal, status,
                    _text(item.get("result", ""), 20000) or "",
                    _text(item.get("toggle", "browser"), 64)
                    or "browser",
                    _text(item.get("approval_id", ""), 128) or "",
                    _text(item.get("lane", ""), 64) or "",
                    evidence if isinstance(evidence, dict) else {})
                task.created_at = _finite_number(
                    item.get("created_at"), default=now)
                # A paused-queued marker from before the
                # restart must not let a later resume silently
                # execute stale work: restart-queued tasks
                # stay queued until re-issued. The result text
                # must say exactly that -- "queued again, not
                # lost" / "queued until resume" promised an
                # execution that never happens on its own.
                if task.status == "running":
                    task.status = "queued"
                    task.result = (
                        "interrupted by restart; held for "
                        "review, not run automatically -- "
                        "re-issue it to run it again")
                elif task.status in (
                        "queued", "paused", "blocked",
                        "cancelling"):
                    task.status = "queued"
                    task.result = (
                        "held after restart for review, not "
                        "run automatically -- re-issue it to "
                        "run it again")
                elif task.status == "waiting_approval":
                    # Waiting is only a real state when a
                    # pending approval is bidirectionally
                    # linked to this task (approval.task_id ==
                    # task.id and task.approval_id ==
                    # approval.id, the only shape creation
                    # writes). Anything else can never be
                    # decided for this task: leaving it waiting
                    # wedged it active forever, and deciding an
                    # unlinked approval would execute/deny a
                    # different task. Held queued is the safe
                    # state -- never auto-run (no live grant),
                    # never lost -- with wording that says what
                    # happened to the approval.
                    approval = loaded_approvals.get(
                        task.approval_id) \
                        if task.approval_id else None
                    linked = approval is not None and \
                        approval.task_id == task.id
                    if linked and approval.status in (
                            "denied", "expired"):
                        task.status = "denied"
                        task.result = (
                            f"approval {approval.status} "
                            "while JARVIS was down; not "
                            "run -- re-issue it to ask "
                            "again")
                    elif linked and approval.status in (
                            "approved", "always"):
                        # Granted while down: the grant is
                        # stale, so held, never auto-executed
                        # -- but not still "waiting" either.
                        task.status = "queued"
                        task.result = (
                            "approval was approved while "
                            "JARVIS was down; held for "
                            "review, not run automatically "
                            "-- re-issue it to run it again")
                    elif approval is None:
                        task.status = "queued"
                        task.result = (
                            "approval record missing after "
                            "restart; not approved and not "
                            "run automatically -- re-issue "
                            "it to ask again")
                    elif not linked:
                        task.status = "queued"
                        task.result = (
                            "approval record no longer "
                            "linked to this task after "
                            "restart; not run automatically "
                            "-- re-issue it to ask again")
                    # linked + pending: genuinely still
                    # waiting; restored exactly.
                if isinstance(task.evidence, dict):
                    task.evidence.pop("paused_queued", None)
                loaded_tasks[task.id] = task
            # Reverse link: a pending approval naming a task
            # that is not waiting on it is orphaned (its task
            # was held/decided/killed before the restart).
            # Leaving it decidable would let a decision execute
            # a merely-queued task. Task-less approvals
            # (terminal/repair/standing) carry no task_id and
            # are untouched.
            for approval in loaded_approvals.values():
                if approval.status != "pending" or \
                        not approval.task_id:
                    continue
                owner = loaded_tasks.get(approval.task_id)
                if owner is None or \
                        owner.status != "waiting_approval" or \
                        owner.approval_id != approval.id:
                    approval.status = "expired"
            # Commit only a fully parsed inbox: a corrupt
            # entry midway must not leave a partial inbox
            # behind a notice claiming it started empty.
            with self._inbox_lock:
                self.approvals.update(loaded_approvals)
                self.tasks.update(loaded_tasks)
                self._prune_inbox_locked()
            self._inbox_quarantine_failed = False
            if _deduped_rows:
                self.degraded_notices.append(
                    "approvals/tasks inbox had duplicate "
                    "rows; exact duplicates were merged")
        except Exception as exc:
            # Quarantine, never wipe: starting empty in memory
            # is recoverable, but the next persist used to
            # overwrite the corrupt file -- the only copy of
            # the lost approvals/tasks -- with no trace. Move
            # it aside (unique name, like profile/DB
            # quarantine); if even that fails, persist_inbox
            # refuses to overwrite it.
            quarantined = ""
            try:
                # Signature-checked move (prod11-a): a peer
                # instance that already quarantined the
                # corrupt inbox and persisted fresh
                # approvals/tasks must not have that fresh
                # inbox moved aside by this stale load, and
                # an absent file must not wedge persist.
                from friday.atomic_io import quarantine_move
                dest = quarantine_move(
                    path, _inbox_sig, allow_symlink=True)
                if dest is None:
                    if _attempt < 2:
                        self._load_inbox(_attempt + 1)
                    return
                quarantined = dest.name
            except Exception as q_exc:
                self._inbox_quarantine_failed = True
                quarantined = (
                    "could not be quarantined ("
                    + _typed_error(q_exc)
                    + "); refusing to overwrite it")
            self.degraded_notices.append(
                "approvals/tasks inbox unreadable ("
                + _typed_error(exc)
                + "); started with empty inbox; corrupt file "
                + (f"quarantined to {quarantined}"
                   if not quarantined.startswith("could")
                   else quarantined))

    def _operator_replan_kw(self, toggle, steps=None):
        """Repair-replan callback for HumanOperator.run.

        The operator's unexpected-screen repair lane was dead
        in production: no caller supplied ``replan=``, so a
        failed verification only retried the same steps and
        then stopped.  This binds the planner's model-only
        tail (screen-aware, toggle-fenced, human-lane screens
        excluded) to the task's approved toggle and original
        steps.  Returns None when the planner cannot replan
        or the attached operator does not accept the keyword
        (duck-typed lanes keep their exact old call shape).
        Exact-step lanes whose goal is not the user's words
        (DM draft/send macros) deliberately do not use this.
        """
        planner = getattr(self, "planner", None)
        replan_steps = getattr(planner, "replan_steps", None)
        operator = getattr(self, "operator", None)
        run = getattr(operator, "run", None)
        if not callable(replan_steps) or not callable(run):
            return {}
        import inspect as _inspect
        try:
            params = _inspect.signature(run).parameters
        except (TypeError, ValueError):
            return {}
        if "replan" not in params and not any(
                p.kind is _inspect.Parameter.VAR_KEYWORD
                for p in params.values()):
            return {}
        original = list(steps) if isinstance(
            steps, (list, tuple)) else None
        bound_toggle = toggle if isinstance(toggle, str) else ""

        def _replan(goal, observation):
            return replan_steps(
                goal, observation, toggle=bound_toggle,
                original_steps=original)

        return {"replan": _replan}

    def _wire_agents(self) -> None:
        import asyncio as _asyncio
        from friday.brain.agents import AgentRuntime
        # Per-execution context (panel task id + exact-approval
        # flag) for the executor closure below; set by
        # _execute_task on its worker thread.
        self._exec_ctx = threading.local()

        async def plan(goal: str) -> dict:
            # plan_sync blocks (model call): never inline on
            # whatever loop run_goal is executing on.
            def _plan_sync() -> dict:
                context = self.recall_context(goal)
                return self.planner.plan_sync(
                    goal, memory_context=context).to_dict()
            return await _asyncio.to_thread(_plan_sync)

        async def execute(plan_dict: dict) -> dict:
            if _kill_blocked(self) or _paused_unknown(self):
                return {"ok": False,
                        "status": "killed"
                        if _kill_tripped(self) else "unknown",
                        "steps": []}
            if self.operator is None:
                return {"ok": False, "status": "queued",
                        "detail": self.surface_status, "steps": []}
            raw_steps = plan_dict.get("steps", [])
            if not isinstance(raw_steps, list) or \
                    len(raw_steps) > 200 or not all(
                        isinstance(s, dict) for s in raw_steps):
                return {"ok": False, "status": "failed",
                        "detail": "plan steps are malformed or "
                                  "unbounded; refusing to run",
                        "steps": []}
            def _step_flag(step, key, *, invalid):
                # Missing = planner did not ask; present but
                # corrupt ("false"/1) fails safe per flag:
                # protective flags on, permissive flags off.
                if key not in step:
                    return False
                return _flag(step.get(key), invalid=invalid)
            steps = [RoutineStep(
                str(s.get("action", "read") or "read")[:40],
                str(s.get("target", "") or "")[:2000],
                str(s.get("text", "") or "")[:20000],
                str(s.get("expect", "") or "")[:2000],
                exact=_step_flag(s, "exact", invalid=True),
                preserve_draft=_step_flag(
                    s, "preserve_draft", invalid=True),
                selector=str(s.get("selector", "") or "")[:500],
                allow_submit_keys=_step_flag(
                    s, "allow_submit_keys", invalid=False),
                optional=_step_flag(s, "optional", invalid=False))
                for s in raw_steps]
            if not steps:
                # Empty plan: say exactly why (usually no eligible
                # model provider) on the one existing progress
                # card. Calling the operator with no steps used
                # to mint a second card whose only message was
                # the misleading "no routine, steps or planner".
                rationale = str(plan_dict.get("rationale") or
                                "no usable plan for this goal")
                return {"ok": False, "status": "failed",
                        "detail": ("I could not plan that: "
                                   + rationale),
                        "steps": []}
            lane = _lane_for_steps(self, steps)
            # Capture thread-local execution context before
            # leaving this thread; operator.run blocks for the
            # whole task and must not stall the agent loop.
            task_id = (getattr(self._exec_ctx, "task_id", "")
                       or _CURRENT_TASK_ID.get())
            preapproved = getattr(
                self._exec_ctx, "preapproved", False) is True
            # run_operator enforces the operator contract: a
            # duck-typed operator without preapproved/lane
            # support fails closed here (agent error state)
            # instead of running a confirmed action ungated.
            _toggle = plan_dict.get("toggle", "browser")
            _toggle = _toggle if _toggle in TOGGLES else "browser"
            result = await _asyncio.to_thread(
                run_operator, self.operator,
                str(plan_dict.get("goal", "") or "")[:20000],
                _toggle, steps,
                lane=lane,
                task_id=task_id, preapproved=preapproved,
                **self._operator_replan_kw(_toggle, steps))
            return result.to_dict()

        def curate(goal: str, state: dict) -> None:
            self.memory.add_event(
                f"Task: {goal} -> verified="
                f"{state.get('verified')}", kind="task")
            # memory.learn_preferences: inferred learning stops
            # when off; the task event log above is history, not
            # a learned preference, and explicit "remember X"
            # still works either way.
            if _setting_bool(self.profile.settings or {},
                             "memory.learn_preferences",
                             default=True):
                self.memory_brain.remember(
                    f"Task {goal}: verified="
                    f"{state.get('verified')}",
                    tier="episodic", domain="personal",
                    source="inferred",
                    provenance="agent curator")

        self.agents = AgentRuntime(
            self.profile_dir, planner=plan, executor=execute,
            curator=curate)
        # Identity-token heal/failure (prod31-a) was
        # recorded on the checkpoint store but boot was
        # silent: a fresh identity strands stamped
        # checkpoints, which must be a visible notice.
        for _note in (
                getattr(self.agents.store,
                        "identity_recovery", ""),
                getattr(self.agents.store,
                        "identity_error", "")):
            if _note:
                self._add_degraded_notice(
                    _note, key=("agent-identity", _note))
        self._asyncio = _asyncio

    def _wire_voice(self) -> None:
        # Rewire replaces tts/pipeline/speaker: a preview
        # synthesizing against the old wiring must not play
        # through it afterwards.
        from friday.voice.preview import (
            cancel_preview, speaker_interrupt)
        cancel_preview(self,
                       interrupt=speaker_interrupt(self))
        from friday.voice import VoiceLoop, build_voice_components
        built = build_voice_components(
            self.profile, self.profile_dir / "models")
        if built.get("ready") is True:
            try:
                if not self.voice_models_installed():
                    # Files exist but are truncated/corrupt:
                    # not ready, and autostart must not open
                    # the mic on them.
                    built = {**built, "ready": False}
            except Exception as exc:
                _log_swallowed("voice model state check", exc)
                built = {**built, "ready": False}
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
            turn_detector=comps.get("turn"),
            kill_checker=lambda: _kill_blocked(self))
        self.voice_loop = VoiceLoop(self.voice, kill=self.kill)

    def _maybe_autostart_voice(self) -> dict:
        """Production JARVIS must listen after restart without a
        manual panel click when the user left voice listening on
        and models are ready. Tests/dry-run never open the mic."""
        import logging as _logging
        log = _logging.getLogger("jarvis.voice")
        if getattr(self, "production", None) is not True:
            return {"status": "not_production"}
        if os.environ.get(
                "JARVIS_DISABLE_VOICE_AUTOSTART") == "1":
            log.info("voice autostart skipped env_disabled")
            return {"status": "env_disabled"}
        if not self.voice.enabled:
            log.info("voice autostart skipped toggle_off")
            return {"status": "toggle_off"}
        if (self.voice_components or {}).get("ready") is not True:
            log.info("voice autostart skipped models_missing")
            return {"status": "models_missing"}
        if _kill_tripped(self):
            log.info("voice autostart skipped kill_tripped")
            return {"status": "kill_tripped"}
        if _kill_unknown(self):
            log.info("voice autostart skipped kill_unknown")
            return {"status": "kill_unknown"}
        result = self.voice_loop.start()
        log.info("voice autostart %s", result)
        return result

    def _voice_may_start(self) -> str:
        """"" when listening may start, else the honest reason.

        Every start path (autostart, toggle sync, direct panel
        click, settings/download restart) shares this gate:
        production, explicit persisted opt-in, kill clear.
        A direct click is not itself the persisted opt-in --
        the toggle is, so a click with the toggle off (or in
        dry-run/tests) never opens the microphone."""
        if getattr(self, "production", None) is not True:
            return "not_production"
        if not self.profile.explicitly_enabled(
                "voice_listening"):
            return "toggle_off"
        if _kill_tripped(self):
            return "kill_tripped"
        if _kill_unknown(self):
            return "kill_unknown"
        return ""

    def sync_voice_loop(self) -> dict:
        """Voice toggle actually starts/stops the loop (Stream E
        #12), from panel switches, presets and conversation.
        Off always stops. On starts only in production with
        models ready and kill clear; otherwise honest status,
        never a mic opened in tests/dry-run."""
        if not self.voice.enabled:
            from friday.voice.preview import (
                cancel_preview, speaker_interrupt)
            cancel_preview(self,
                           interrupt=speaker_interrupt(self))
            result = self.voice_loop.stop()
            self.voice_autostart = {**result,
                                    "status": "toggle_off"}
            return self.voice_autostart
        if getattr(self, "production", None) is not True:
            self.voice_autostart = {"status": "not_production"}
            return self.voice_autostart
        self.voice_autostart = self._maybe_autostart_voice()
        return self.voice_autostart

    def _restart_voice_after_rewire(self, was_running) -> dict:
        """Restart listening after a component rewire, or record
        the honest reason it stays off in voice_autostart.

        Every rewire path (voice settings, generic settings,
        model download) shares this: previously the settings
        paths restarted (or silently did not) without updating
        voice_autostart, so the recorded start decision could
        claim a state the loop was no longer in, and the
        download path reported every refusal as models_missing
        (kill/toggle/not-production included). A rewire never
        starts listening that was not already running."""
        if not was_running:
            reason = self._voice_may_start()
            if reason:
                self.voice_autostart = {"status": reason}
            elif (self.voice_components or {}).get(
                    "ready") is not True:
                self.voice_autostart = {
                    "status": "models_missing"}
            else:
                self.voice_autostart = {
                    "status": "not_running"}
            return self.voice_autostart
        reason = self._voice_may_start()
        if reason:
            self.voice_autostart = {"status": reason}
            return self.voice_autostart
        if (self.voice_components or {}).get("ready") is not True:
            self.voice_autostart = {"status": "models_missing"}
            return self.voice_autostart
        self.voice_autostart = self.voice_loop.start()
        return self.voice_autostart

    def _after_model_download(self, results) -> None:
        """Download finished with something installed: rewire
        voice components. Listening itself still follows the
        toggle/kill/autostart policy; a download alone never
        opens the microphone. Runs on the download thread."""
        was_running = self.voice_loop.status().get(
            "running") is True
        if was_running:
            self.voice_loop.stop()
        self._wire_voice()
        # A partial/cancelled download that installed one file
        # must not restart listening on an incomplete set, and
        # never under a tripped kill. Not-running follows the
        # normal autostart policy (toggle left on + models now
        # ready starts without a manual click).
        if was_running:
            self._restart_voice_after_rewire(True)
        else:
            self.voice_autostart = self._maybe_autostart_voice()

    def voice_models_installed(self) -> bool:
        """Default voice set actually complete on disk.

        ``voice_components["ready"]`` is built from is_file()
        checks, so a truncated/corrupt model (interrupted
        copy, disk error) counted as ready.  Stat-only state
        (exact sizes) for every default model, both TinyASR
        packs included, is the honest setup/autostart gate;
        the shim itself is gated by component readiness."""
        from friday.onboarding import (
            ModelDownloader, default_download_specs)
        downloader = ModelDownloader(self.profile_dir / "models")
        defaults = default_download_specs(
            language=getattr(self.profile, "language", ""))
        return all(
            downloader.state(spec)["status"] == "installed"
            for spec in defaults)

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
        from friday.placeholder_keys import real_key_or_empty
        api_key_set = bool(real_key_or_empty(
            getattr(ctx, "api_key", "")
            or os.getenv("REMOTE_API_KEY", "")))
        if api_key_set:
            auth_mode, auth_enabled = "key", True
        elif os.getenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL") == "1" \
                or os.getenv(
                    "FRIDAY_ALLOW_UNAUTHENTICATED_LOCAL") == "1":
            auth_mode, auth_enabled = "unauthenticated_local", False
        else:
            auth_mode, auth_enabled = "fail_closed_no_key", False
        fact_errors = []
        bind_host = "127.0.0.1"
        try:
            from friday.api.server import resolve_host_port
            bind_host = resolve_host_port()[0]
        except Exception as exc:
            bind_host = (os.getenv("JARVIS_HOST")
                         or os.getenv("FRIDAY_HOST")
                         or "127.0.0.1")
            fact_errors.append(
                "bind host resolution failed ("
                + _typed_error(exc) + "); showing the "
                "configured/default host, which may not be "
                "the bound one")
        providers = None
        try:
            local_present = getattr(
                self.router_service.vault, "local_present", {}) or {}
            providers = [
                {"id": p.get("id"), "needs_key": p.get("needs_key"),
                 "local_present": p.get(
                     "local_present",
                     local_present.get(p.get("id"))),
                 # Chat/embedding evidence must reach the
                 # doctor: presence alone would let an
                 # embed-only endpoint read as a chat route.
                 "chat_available": p.get("chat_available"),
                 "embedding_available": p.get(
                     "embedding_available"),
                 "models": p.get("models"),
                 "config_error": p.get("config_error"),
                 "key": {"state": (p.get("key") or {}).get("state"),
                         "detail": (p.get("key") or {}).get("detail"),
                         "code": (p.get("key") or {}).get("code"),
                         "saved": (p.get("key") or {}).get("saved")}}
                for p in self.router_service.providers_view()]
        except Exception as exc:
            # None omits the providers check from the
            # report entirely; name the failure so an
            # all-green doctor cannot hide it.
            providers = None
            fact_errors.append(
                "model provider discovery failed ("
                + _typed_error(exc) + "); provider key "
                "states are unknown, not absent")
        chrome = None
        try:
            # Doctor is an explicit diagnostic: never report
            # cached discovery as current fact.
            view = self.chrome_profile_view(fresh=True)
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
        except Exception as exc:
            chrome = {"mode": "unresolved",
                      "selection_error": "Chrome profile "
                                         "discovery failed ("
                                         + _typed_error(exc)
                                         + ")"}
        try:
            voice_models = self.download_model_states(verify=True)
        except Exception as exc:
            voice_models = None
            fact_errors.append(
                "voice model state check failed ("
                + _typed_error(exc) + "); model presence is "
                "unknown, not missing")
        local_model = False
        try:
            from friday.wiring import local_chat_available
            local_model = local_chat_available(self.local_models)
        except Exception as exc:
            fact_errors.append(
                "local model detection state unreadable ("
                + _typed_error(exc) + "); treated as no "
                "local model")
            local_model = False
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
            kill_tripped=_kill_tripped(self),
            install={
                "kind": "installer" if getattr(
                    _sys, "frozen", False) else "source",
                "python_version": _platform.python_version(),
                "profile_writable": os.access(
                    self.profile_dir, os.W_OK),
                "degraded_notices": (
                    self._degraded_notices_view() + fact_errors),
            },
            local_model=local_model,
            local_probe_status=str(
                (getattr(self, "local_models", None) or {})
                .get("status") or ""),
            queue_available=self.cloud_client is not None,
            offline_drill_enabled=_setting_bool(
                self.profile.settings or {},
                "hardening.offline_drill_enabled", default=True))

    def recall_context(self, query: str) -> str:
        """Core blocks + relevance-gated recall, injected (#8)."""
        parts = []
        try:
            core = self.memory_brain.core_context()
            parts += [f"[{b['name']}] {b['text']}"
                      for b in core["blocks"]]
            pack = self.memory_brain.pack_context(query)
            parts += pack["index_lines"]
        except Exception as exc:
            # Empty context from a broken memory brain must
            # be distinguishable in logs from "nothing
            # remembered"; the prompt itself stays clean.
            _log_swallowed("memory brain recall", exc)
        try:
            from itertools import islice
            hits = self.memory.search(query, limit=3) or []
            for hit in islice(hits, 16) if not isinstance(
                    hits, (str, bytes, dict)) else []:
                if isinstance(hit, dict) and isinstance(
                        hit.get("text"), str) and hit["text"]:
                    parts.append(hit["text"][:1000])
        except Exception as exc:
            _log_swallowed("profile memory recall", exc)
        clean = []
        from friday.secrets_text import contains_secret
        for part in parts[:64]:
            if not isinstance(part, str):
                continue
            if contains_secret(part):
                try:
                    from friday.escalation.core import redact
                    part = redact(part)
                except Exception:
                    continue
            clean.append(part[:2000])
        return "\n".join(clean)[:4000]

    def wiring_status(self) -> dict:
        # Readiness is derived, never labelled: escalation is
        # ready only with its setting on and a vendor CLI
        # actually present; repair only with its setting on;
        # schedule/memory only with the real objects wired.
        _settings = getattr(self.profile, "settings", None) or {}
        _escalation_ready = False
        if _setting_bool(_settings, "escalation.enabled",
                         default=True):
            _adapter = getattr(
                getattr(self, "escalator", None), "adapter", None)
            _available = getattr(_adapter, "available", None)
            if callable(_available):
                try:
                    _escalation_ready = any(
                        _available(service) is True
                        for service in ("claude", "chatgpt",
                                        "gemini", "copilot"))
                except Exception:  # noqa: BLE001
                    _escalation_ready = False
        return {
            "surface": self.surface_status,
            "operator": self.operator is not None,
            "windows_operator": getattr(self, "windows_operator", None) is not None,
            "keyed_providers": self.router_adapter
            .keyed_providers(),
            "local_chat_providers": self.router_adapter
            .local_chat_providers(),
            "local_models": self.local_models,
            "cloud_configured": self.cloud_client is not None,
            "voice": self.voice_components["files"],
            "voice_ready": self.voice_components["ready"],
            "escalation_lane": "sanctioned CLI handoff",
            "escalation_ready": _escalation_ready,
            "schedule_ready": getattr(
                self, "scheduler", None) is not None,
            "memory_ready": getattr(
                self, "memory", None) is not None,
            "agents": getattr(self, "agents", None) is not None,
            "repair": getattr(self, "repair", None) is not None
            and _setting_bool(_settings, "repair.enabled",
                              default=True),
            "kill_tripped": _kill_tripped(self),
            "chrome_profile": self.chrome_profile_summary(),
            "chrome_bridge": self.chrome_bridge is not None,
            "task_view": (self.task_view.status()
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
        if getattr(result, "ok", False) is not True:
            return ""
        text_out = getattr(result, "text", "")
        return text_out if isinstance(text_out, str) else ""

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

    def _run_desktop_command(self, text: str):
        """Deterministic desktop/media/app routine for the
        voice/text path, or None when it is not one.  Same
        gate/approval/progress semantics as the panel command
        API; the answer reports the verified outcome."""
        from friday.human.desktop_routines import (
            match_desktop_command,
            preferred_apps_from_settings,
            primary_chrome_directory_from_settings)
        plan = match_desktop_command(
            text, preferred_apps=preferred_apps_from_settings(
                self.profile.settings or {}),
            primary_chrome_directory=(
                primary_chrome_directory_from_settings(
                    self.profile.settings or {})))
        if plan is None:
            return None
        if _kill_unknown(self) or _paused_unknown(self):
            return {"answer": "Kill/pause state is unknown; "
                              "not executing until it is "
                              "readable again.",
                    "status": "unknown",
                    "routine": plan.routine}
        if _kill_tripped(self) or _paused(self):
            return None
        if _flag(plan.args.get("confirm_required"),
                 invalid="confirm_required" in plan.args):
            # Confirm-required plan (explicit non-primary
            # Chrome profile, or a consequential form step --
            # quantity/upload/submit, crazy58): approval inbox
            # first, never run free.
            task = _submit_task(self, self._ctx, text,
                                toggle=plan.toggle)
            _why = ("That opens a different Chrome profile; "
                    if plan.routine == "open_chrome_profile"
                    else "That changes something consequential; ")
            return {"answer": _why + "it needs your approval "
                              "first and is in the approvals "
                              "inbox.",
                    "status": "waiting_approval",
                    "routine": plan.routine, "task": task.to_dict(),
                    "progress_id": task.id}
        decision = self.gate.check(plan.toggle, f"fast:{text}")
        if not decision.allowed and decision.needs_approval:
            task = _submit_task(self, self._ctx, text,
                                toggle=plan.toggle)
            return {"answer": "That needs your approval first; "
                              "it is in the approvals inbox.",
                    "status": "waiting_approval",
                    "routine": plan.routine, "task": task.to_dict(),
                    "progress_id": task.id}
        if not decision.allowed:
            return {"answer": decision.reason, "status": "denied",
                    "routine": plan.routine, "task": None}
        if self.operator is None:
            return {"answer": self.surface_status,
                    "status": "queued", "routine": plan.routine,
                    "task": None}
        result = self.operator.run(
            text, plan.toggle, list(plan.steps),
            **self._operator_replan_kw(
                plan.toggle, list(plan.steps)))
        evidence = result.steps[-1].evidence \
            if result.ok is True and result.steps \
            else result.detail
        return {"answer": evidence or result.status,
                "status": result.status,
                "routine": plan.routine, "task": None,
                "progress_id": result.task_id,
                "operator": result.to_dict()}

    def handle_command_text(self, text: str,
                            session: str = "voice") -> dict:
        """Sync command path shared by voice + API answer mode.

        Deterministic desktop/media/app routines first (voice
        "pause music" is an action, not a clarify), then the
        conversational layer (schedule/toggles/approvals/
        memory/pause/kill/status...); general questions fall to
        the paste-key router. Voice transcripts and chat text
        behave identically.
        """
        # Panel control is not media transport: "jarvis
        # resume karo" matched the desktop media-resume
        # routine and demanded approval instead of resuming
        # JARVIS (crazy210). A whole-text control/status
        # parse goes straight to the conversational layer;
        # media objects ("pause music") parse as operator
        # work and keep the desktop lane.
        # Over-limit paste (prod-e2e-d): the conversation
        # lane refuses >4000 chars whole, so paying a full
        # control parse + per-clause parse first cost
        # 2-11s before that refusal.  Skip control routing
        # for over-limit text (a buried "pause" clause in a
        # paste is not a command); the desktop matcher
        # truncates internally and stays fast, so a long
        # type-this routine keeps its existing lane, and
        # everything else gets the same refusal below.
        _over_limit = isinstance(text, str) \
            and len(text.strip()) > 4000
        try:
            if _over_limit:
                _control = False
            else:
                from friday.conversation.parser import (
                    parse as _parse_control)
                _control = _parse_control(text).intent in (
                    "pause", "resume", "kill", "kill_reset",
                    "status") or _compound_control_clause(text)
        except Exception as exc:
            _log_swallowed("panel control parse", exc)
            _control = False
        try:
            desktop = None if _control else \
                self._run_desktop_command(text)
        except Exception as exc:
            _log_swallowed("desktop command", exc)
            desktop = {"answer": _typed_error(exc),
                       "status": "error", "routine": "",
                       "task": None}
        if desktop is not None:
            # Desktop routines bypass conversation.handle: a
            # pending confirm must still be superseded by this
            # explicit command, never left alive to hijack the
            # next conversational command (fix87).
            _note = self.conversation.supersede_pending(
                session, text)
            if _note:
                desktop = dict(desktop)
                desktop["answer"] = _note + str(
                    desktop.get("answer") or "")
                desktop["pending_cancelled"] = True
            return desktop
        if _over_limit:
            # Same refusal the conversation lane returns for
            # >4000 chars, without re-entering it.
            return {"path": "answer", "mode": "answer",
                    "intent": "answer",
                    "answer": "Message too long (4000 char "
                              "limit). Chhota karke bhejo.",
                    "status": "refused", "task": None,
                    "routine": ""}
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
            keyed_error = ""
            try:
                keyed = self.router_adapter.keyed_providers()
            except Exception as exc:
                keyed_error = _log_swallowed(
                    "keyed provider lookup", exc)
            _local_keyed = [p for p in keyed
                            if p.startswith("local-")]
            _cloud_keyed = [p for p in keyed
                            if not p.startswith("local-")]
            result["answer"] = (
                "A local chat model is detected ("
                + ", ".join(_local_keyed)
                + ") but no model route is usable for this "
                "question yet; check the local model is still "
                "running, or add/test a free cloud key in the "
                "Model providers section."
                if _local_keyed and not _cloud_keyed else
                "Chat providers are keyed/detected ("
                + ", ".join(keyed)
                + ") but no model route is usable yet: a cloud "
                "key test may be red (account verification "
                "pending), a detected local model may have "
                "stopped, or privacy rules block this question "
                "from those providers. Run Test in the Model "
                "providers section."
                if keyed else
                "Could not check which model providers are "
                "configured (" + keyed_error + "); this does "
                "not mean no key is saved or no local chat "
                "model is detected. Check the Model providers "
                "section."
                if keyed_error else
                "No chat model is configured yet; paste a free "
                "key in the Model providers section and press "
                "Test, or start a local chat model (an "
                "embedding/reranker-only local model does not "
                "count).")
        result.setdefault("routine", "")
        return result

    def setup_checklist(self) -> dict:
        """Fresh-install checklist: what is done, exact next step.

        No code editing anywhere: every todo names a panel action
        or a plain sentence to say. Saved key != green is explicit;
        a chat-detected local model satisfies the model item with
        no cloud key, probing is unknown, and a broken cloud
        config beside a working route is a named non-blocking
        warning, never a blocker or a silent pass.
        """
        items = []
        named = bool(self.profile.user_name
                     and self.profile.user_name != "default")
        # Diagnosis, not just done/not-done: ready=false on PC was
        # undiagnosable between (a) default profile booted while a
        # named profile exists (wrong profile: its key/settings
        # are in the other folder), (b) fresh default profile,
        # (c) named but wizard unfinished.
        _discovery_errors = {}
        try:
            _profiles = list(self.store.list_profiles() or [])
            _active = self.store.active_profile() or ""
        except Exception as exc:
            _profiles, _active = [], ""
            _discovery_errors["profiles"] = _typed_error(exc)
        _others = [x for x in _profiles
                   if x and x != "default"
                   and x != self.profile.user_name]
        if "profiles" in _discovery_errors and not (
                named and self.onboarded):
            _profile_code = "profile_discovery_failed"
            _profile_next = (
                "could not list saved profiles ("
                + _discovery_errors["profiles"] + "); whether "
                "a named profile exists is unknown, not "
                "absent. Check the profile folder, then "
                "reopen setup")
        elif named and self.onboarded:
            _profile_next, _profile_code = "profile ready", "ok"
        elif not named and _others:
            _profile_code = "default_profile_booted"
            _profile_next = (
                "the default profile booted, but named "
                f"profile(s) exist ({', '.join(_others)}): "
                "switch to your profile in the Profiles section "
                "(saved provider keys and settings live in that "
                "profile, so setup looks empty here)")
        elif not named:
            _profile_code = "default_profile_fresh"
            _profile_next = (
                "finish the first-run wizard in the panel "
                "(name, language, autonomy); still on the "
                "default profile")
        else:
            _profile_code = "onboarding_incomplete"
            _profile_next = (
                "finish the first-run wizard in the panel "
                "(name, language, autonomy)")
        items.append({
            "id": "profile", "label": "Your profile",
            "done": bool(named and self.onboarded),
            "code": _profile_code,
            "next": _profile_next})
        keyed, green, key_details, not_ready = [], [], [], []
        not_ready_details, saved_not_green = [], []
        local_chat, local_nonchat, local_unknown = [], [], []
        try:
            from friday.router.providers import (
                row_chat_available, row_is_local,
                row_keyed_chat)
            for prov in self.router_service.providers_view():
                key = prov.get("key") or {}
                _not_ready = bool(
                    prov.get("config_error")
                    or key.get("state") == "not_ready")
                if row_is_local(prov) and \
                        row_keyed_chat(prov):
                    # Chat-detected local only: embed/rerank-
                    # only, seed placeholders and unresolved
                    # config never count (row_keyed_chat).
                    local_chat.append(prov["id"])
                elif row_is_local(prov) and \
                        prov.get("local_present") is True:
                    # Presence splits honestly (probe23): only
                    # listed non-seed models or explicit
                    # embed/rerank availability is non-chat
                    # evidence; a bare presence claim over seed
                    # placeholders is unknown/not chat-ready,
                    # never fabricated as embedding-only.
                    _models = prov.get("models")
                    _listed = [m for m in _models
                               if not (isinstance(m, dict)
                                       and m.get("seed") is True)] \
                        if isinstance(_models, list) else []
                    if _listed or \
                            prov.get("embedding_available") is True \
                            or prov.get("reranker_available") \
                            is True:
                        local_nonchat.append(prov["id"])
                    else:
                        local_unknown.append(prov["id"])
                if _not_ready and key.get("saved") is True:
                    # Saved key, unresolved endpoint config
                    # (e.g. Cloudflare without account id):
                    # not keyed-ready, Test cannot fix it.
                    not_ready.append(prov["id"])
                    _detail = str(key.get("detail") or (
                        prov.get("config_error") or {}).get(
                            "detail")
                        or "provider configuration incomplete")
                    not_ready_details.append(
                        f"{prov['id']}: {_detail}")
                elif key.get("saved") is True and \
                        not row_is_local(prov) and \
                        row_keyed_chat(prov) and \
                        key.get("state") != "green":
                    saved_not_green.append(prov["id"])
                if key.get("saved") is True and (
                        row_keyed_chat(prov) or _not_ready):
                    keyed.append(prov["id"])
                    key_details.append(
                        f"{prov['id']}: {key.get('state') or 'saved'}"
                        + (f" - {key['detail']}"
                           if key.get("detail") else "")
                        + (f" ({key['format_warning']})"
                           if key.get("format_warning") else ""))
                elif "keychain unavailable" in str(
                        key.get("detail") or ""):
                    # Not "paste a key": the store itself failed.
                    key_details.append(
                        f"{prov['id']}: {key['detail']}")
                if key.get("state") == "green" and \
                        not _not_ready and \
                        not row_is_local(prov) and not (
                        prov.get("chat_available") is False
                        or (isinstance(prov.get("models"), list)
                            and not row_chat_available(prov))):
                    green.append(prov["id"])
        except Exception as exc:
            _discovery_errors["providers"] = _typed_error(exc)
        _route = {}
        try:
            _route = self.router_service.route_state(
                role="answer", sensitivity="public") or {}
        except Exception as exc:
            _discovery_errors["route"] = _typed_error(exc)
        _route_notice = _route.get("notice", "")
        # Embed/rerank-only local presence (including a
        # reranker-only endpoint, which is not router-present)
        # helps memory but never makes setup chat-ready.
        _local_state = getattr(self, "local_models", None) or {}
        _rerank_only = bool(
            _local_state.get("status") == "ready"
            and _local_state.get("reranker_available") is True
            and _local_state.get("chat_available") is not True)
        _nonchat_note = ""
        if (local_nonchat or _rerank_only) and not local_chat:
            _nonchat_note = (
                " A local embedding/reranker-only model is "
                "detected; it helps memory search but does not "
                "answer chat questions, so a chat provider is "
                "still needed.")
        elif local_unknown and not local_chat:
            _nonchat_note = (
                " A local model server is reported present ("
                + ", ".join(local_unknown)
                + ") but with no chat-model evidence, so "
                "local chat is unknown/not chat-ready until "
                "a probe finds a chat model.")
        # Local-only readiness: a chat-detected local model
        # satisfies the model requirement exactly like a green
        # cloud key; a cloud key is an alternative, not
        # mandatory. Probing / error / not-yet-probed is
        # unknown, never done, even if a stale row rides
        # along. A not-ready cloud config (unresolved
        # template) never counts, but also never blocks when
        # local chat (or a green cloud route) genuinely
        # works: it surfaces as a named non-blocking warning.
        _probe_status = str(
            _local_state.get("status") or "").strip().lower()
        _probing = _probe_status == "probing"
        _probe_unknown = _probe_status in (
            "probing", "error", "not_probed")
        _local_ready = bool(local_chat) and not _probe_unknown \
            and "providers" not in _discovery_errors
        _candidates = bool(green) or _local_ready
        # A persisted green (up to 7 days) or a detected local
        # model with no usable answer route (quota/health/
        # privacy) is not setup-done.
        _route_unusable = _candidates and \
            _route.get("usable") is False
        _route_unknown = _candidates and \
            "route" in _discovery_errors
        _model_done = _candidates and not _route_unusable \
            and not _route_unknown \
            and "providers" not in _discovery_errors
        _model_via = []
        if _model_done and _local_ready:
            _model_via.append("local")
        if _model_done and green:
            _model_via.append("green_cloud")
        _model_warnings = []
        if _model_done:
            if not_ready_details:
                _model_warnings.append(
                    "Non-blocking warning: saved but not "
                    "ready: " + "; ".join(not_ready_details)
                    + " Fix the named setting in the "
                      "Settings section, then press Test in "
                      "the Model providers section. Chat "
                      "already works, so this does not block "
                      "setup.")
            if saved_not_green:
                _model_warnings.append(
                    "Non-blocking warning: a key is saved "
                    "for " + ", ".join(saved_not_green)
                    + " but has not passed Test yet; press "
                      "Test in the Model providers section "
                      "if you want that cloud route too. It "
                      "does not block setup.")
            _keychain_details = [
                d for d in key_details
                if "keychain unavailable" in d]
            if _keychain_details:
                _model_warnings.append(
                    "Non-blocking warning: "
                    + "; ".join(_keychain_details)
                    + ". Chat already works, so this does "
                      "not block setup.")
        _probe_note = ""
        if _probe_status == "error":
            _probe_note = (
                " The local-model check failed ("
                + str(_local_state.get("error") or "unknown")
                + "), so whether a local chat model is "
                  "available is unknown, not absent.")
        elif _probe_status == "not_probed":
            _probe_note = (
                " Local chat models have not been checked "
                "yet, so local availability is unknown.")
        if "providers" in _discovery_errors:
            _key_code = "provider_discovery_failed"
            _next = ("could not read model provider states ("
                     + _discovery_errors["providers"] + "); "
                     "whether a key is saved or a local chat "
                     "model is detected is unknown, not "
                     "absent. Check the Model providers "
                     "section")
        elif _route_unknown:
            _key_code = "route_check_failed"
            _what = []
            if green:
                _what.append(
                    "key test is green (" + ", ".join(green)
                    + ")")
            if _local_ready:
                _what.append(
                    "a local chat model is detected ("
                    + ", ".join(local_chat) + ")")
            _next = (" and ".join(_what)
                     + " but checking whether an answer route "
                     "is usable failed ("
                     + _discovery_errors["route"] + "); setup "
                     "is not confirmed ready")
        elif _model_done:
            _key_code = "ok"
            _parts = []
            if _local_ready:
                _parts.append(
                    "local chat model detected ("
                    + ", ".join(local_chat)
                    + "); no cloud key needed")
            if green:
                _parts.append(
                    "green route: " + ", ".join(green))
            _next = "; ".join(_parts)
            if _model_warnings:
                _next += ". " + " ".join(_model_warnings)
        elif _route_unusable:
            _key_code = (
                "green_but_route_unusable" if green
                else "local_chat_route_unusable")
            _what = []
            if green:
                _what.append(
                    "key test is green (" + ", ".join(green)
                    + ")")
            if _local_ready:
                _what.append(
                    "a local chat model is detected ("
                    + ", ".join(local_chat) + ")")
            _next = (" and ".join(_what)
                     + " but no answer route is usable right "
                     "now: "
                     + str(_route_notice or _route.get("explain")
                           or "check quota/health in the "
                              "Model providers section"))
        elif _probing:
            _key_code = "local_probing_unknown"
            _next = ("still checking for a local chat model, "
                     "so whether one is available is unknown "
                     "yet, not absent; setup is not ready on "
                     "local alone yet. Wait a few seconds and "
                     "reopen the Setup checklist, or paste a "
                     "free NVIDIA or OpenRouter key in the "
                     "Model providers section and press Test "
                     "(saved is not green)")
            if not_ready_details:
                _next += (
                    ". Also saved but not ready: "
                    + "; ".join(not_ready_details)
                    + " Fix the named setting in the "
                      "Settings section, then press Test in "
                      "the Model providers section; Test "
                      "alone cannot fix unresolved provider "
                      "configuration")
            elif saved_not_green:
                _next += (
                    ". A key is also saved for "
                    + ", ".join(saved_not_green)
                    + " but is not green yet; press Test in "
                      "the Model providers section")
        elif local_chat and _probe_unknown:
            _key_code = "local_detection_unknown"
            _next = ("a local chat model row exists ("
                     + ", ".join(local_chat)
                     + ") but local detection is "
                     + ("not checked yet"
                        if _probe_status == "not_probed"
                        else "in an error state")
                     + ", so local availability is unknown, "
                     "not confirmed ready. Reopen the Setup "
                     "checklist once detection completes, or "
                     "paste a free NVIDIA or OpenRouter key "
                     "in the Model providers section and "
                     "press Test (saved is not green)"
                     + _probe_note)
        elif not_ready and set(keyed) <= set(not_ready):
            _key_code = "provider_not_ready"
            _next = ("key saved but provider not ready yet: "
                     + "; ".join(not_ready_details
                                 or key_details)
                     + ". Fix the named setting in the "
                       "Settings section, then press Test in "
                       "the Model providers section; Test "
                       "alone cannot fix unresolved provider "
                       "configuration. A detected local chat "
                       "model or another green provider would "
                       "also satisfy setup" + _probe_note)
        elif keyed:
            _key_code = "key_saved_not_green"
            _next = ("key saved but not green yet: press Test "
                     "in the Model providers section, or use "
                     "a detected local chat model instead. "
                     + "; ".join(key_details) + _probe_note)
        elif key_details:
            _key_code = "keychain_unavailable"
            _next = ("no key could be read: "
                     + "; ".join(key_details)
                     + ". Fix the OS keychain, then paste a "
                       "free NVIDIA or OpenRouter key and "
                       "press Test (saved is not green), or "
                       "use a detected local chat model"
                     + _probe_note)
        else:
            _key_code = "no_key_saved"
            _next = ("paste a free NVIDIA or OpenRouter key "
                     "in the Model providers section, then "
                     "press Test (saved is not green), or "
                     "start a local chat model and reopen "
                     "setup once it is detected; an "
                     "embedding/reranker-only local model "
                     "does not count" + _probe_note)
        _next_final = _next + (
            (" " + _route_notice)
            if _route_notice and not _route_unusable
            and not _model_done and not _probing
            and not _discovery_errors
            and keyed == ["openrouter"] else "")
        if _nonchat_note and not _model_done and \
                "does not answer" not in _next_final:
            _next_final += _nonchat_note
        items.append({
            "id": "model_key",
            "label": "Chat model (local or free key)",
            "code": _key_code,
            "done": _model_done,
            "warnings": list(_model_warnings),
            "next": _next_final})
        chrome = self.chrome_profile_summary()
        # Done means a real profile was actually discovered, not
        # merely that the default mode is "primary": on a machine
        # with no Chrome the checklist said Done (Stream A panel
        # screenshot on the VM).
        chrome_done = False
        chrome_code = "chrome_profile_not_discovered"
        chrome_next = ("install Google Chrome and open it once, "
                       "then pick your primary profile in "
                       "the Chrome profile (real Chrome only) section. Never "
                       "Chromium.")
        if chrome.get("mode") in ("primary", "selected"):
            try:
                view = self.chrome_profile_view()
                selection = view.get("selection") or {}
                discovered = {
                    str(prof.get("directory") or "")
                    for prof in (view.get("profiles") or [])
                    if isinstance(prof, dict)}
                # A stale pin (selected profile deleted, or
                # primary pin gone) sets selection_error while
                # other profiles still exist: that is not done,
                # however many profiles were discovered.
                chrome_done = bool(discovered) and \
                    view.get("chrome_executable_found") is True and \
                    not view.get("selection_error") and \
                    selection.get("mode") in (
                        "primary", "selected") and \
                    str(selection.get("profile_directory")
                        or "") in discovered
                if view.get("selection_error"):
                    chrome_code = "chrome_selection_stale"
                    chrome_next = (
                        str(view["selection_error"])
                        + " Pick your profile again in "
                          "the Chrome profile (real Chrome only) section. "
                          "Never Chromium.")
            except Exception as exc:
                chrome_done = False
                _discovery_errors["chrome"] = _typed_error(exc)
                chrome_next = (
                    "Chrome profile discovery failed ("
                    + _discovery_errors["chrome"] + "); "
                    "whether your real Chrome profile is "
                    "available is unknown. Retry from "
                    "the Chrome profile (real Chrome only) section. Never "
                    "Chromium.")
            if chrome_done:
                chrome_next = (chrome.get("label", "") +
                               "; allow remote debugging at "
                               "chrome://inspect/"
                               "#remote-debugging for "
                               "auto-connect. Never Chromium.")
        items.append({
            "id": "chrome", "label": "Real Chrome profile",
            "code": "ok" if chrome_done else chrome_code,
            "done": chrome_done,
            "next": chrome_next})
        voice_ready = getattr(
            self, "voice_components", {}).get("ready") is True
        if voice_ready:
            try:
                # Deleted/truncated after boot: the boot
                # snapshot must not keep claiming ready.
                voice_ready = self.voice_models_installed()
            except Exception as exc:
                _discovery_errors["voice"] = _typed_error(exc)
                voice_ready = False
        items.append({
            "id": "voice", "label": "Voice (optional)",
            "code": "ok" if voice_ready else "voice_models_missing",
            "done": voice_ready,
            "next": ("voice ready" if voice_ready else
                     "optional: open Voice in the panel and "
                     "download the voice models when prompted; "
                     "chat works without it")})
        try:
            _handles = self.broker.handles()
            _cred_error = ""
        except Exception as exc:
            _handles = []
            _cred_error = _typed_error(exc)
            _discovery_errors["credentials"] = _cred_error
        items.append({
            "id": "credentials", "label": "Sign-ins (optional)",
            "code": ("credentials_unknown" if _cred_error else
                     "ok" if _handles else "none_saved"),
            "done": bool(_handles) and not _cred_error,
            "next": ("could not check saved logins ("
                     + _cred_error + "); whether any are saved "
                     "is unknown, not absent"
                     if _cred_error else
                     "saved logins present (values never shown)"
                     if _handles else
                     "optional: stay signed in in your real "
                     "Chrome (preferred), or add logins once in "
                     "the Credentials & sign-in section; never "
                     "paste passwords in chat")})
        _blocking = [i["id"] for i in items[:3] if not i["done"]]
        _voice_done = bool(items[3]["done"])
        return {"items": items,
                # ready = chat/operator setup complete (profile
                # + chat model (detected local chat OR green
                # cloud key) + real Chrome). Voice is an
                # explicit optional download, so it is reported
                # separately instead of hiding the setup box
                # until gigabytes land; fully_ready is the
                # everything-including-voice claim. Warnings
                # are non-blocking (e.g. a broken cloud config
                # beside a working local model): ready stays
                # true, but they are named, never hidden.
                "ready": not _blocking,
                "chat_ready": not _blocking,
                "voice_ready": _voice_done,
                "fully_ready": not _blocking and _voice_done,
                "warnings": list(_model_warnings),
                # Machine-readable why-not-ready, in fix order.
                # ready=false + codes [default_profile_booted]
                # means switch profile first; the key may already
                # be green in the named profile.
                "diagnosis": {
                    "blocking": _blocking,
                    "codes": {i["id"]: i.get("code", "")
                              for i in items[:3]},
                    "active_profile": _active,
                    "booted_profile": self.profile.user_name or "",
                    "profiles": _profiles,
                    "keyed_providers": keyed,
                    "green_providers": green,
                    "local_chat_providers": local_chat,
                    "local_nonchat_providers": local_nonchat,
                    "local_unknown_providers": local_unknown,
                    "local_probe_status": _probe_status,
                    "model_ready_via": list(_model_via),
                    "not_ready_providers": list(not_ready),
                    "warnings": list(_model_warnings),
                    "discovery_errors": _discovery_errors,
                },
                "degraded_notices": list(getattr(
                    self, "degraded_notices", []))}

    def briefing(self, now_ts: float = None) -> dict:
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
        # Conversation passes its (possibly injected) clock so
        # briefing date/counts agree with job creation; panel
        # route and scheduler use the real wall clock.
        now = (_dt.fromtimestamp(now_ts, tz)
               if now_ts is not None else _dt.now(tz))
        jobs = self.scheduler.list()
        today = sorted(
            (j for j in jobs if j.next_run and
             _dt.fromtimestamp(j.next_run, tz).date() == now.date()),
            key=lambda j: j.next_run)
        upcoming = sorted((j for j in jobs if j.next_run),
                          key=lambda j: j.next_run)[:5]
        unread = self.scheduler.notifications(unread_only=True)
        approvals = [a for a in self._approvals_snapshot()
                     if a.status == "pending"]
        active = [t for t in self._tasks_snapshot()
                  if t.status in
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
        _keyed_now = self.router_adapter.keyed_providers()
        _local_now = [p for p in _keyed_now
                      if p.startswith("local-")]
        _probe_now = str(
            (getattr(self, "local_models", None) or {})
            .get("status") or "").strip().lower()
        _model_note = (
            " (still checking for a local chat model; local "
            "availability is unknown yet)"
            if _probe_now == "probing" and not _keyed_now else
            " (detected local chat counts for setup; no cloud "
            "key needed)"
            if _local_now and len(_local_now) == len(_keyed_now)
            else "")
        lines.append(
            f"Daemon: {daemon.get('state', 'unknown')}; "
            f"chat providers keyed/detected: "
            f"{', '.join(_keyed_now) or 'none yet'}"
            f"{_model_note}.")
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


    def _scheduled_outcome(self, result) -> dict:
        """run65: scheduler must see landed-unknown / dishonest
        done, not just status+detail, or it retries a possibly
        landed non-idempotent job up to 5x (duplicate action)."""
        detail = result.detail if isinstance(
            getattr(result, "detail", None), str) else ""
        low = detail.lower()
        landed_unknown = any(m in low for m in (
            "may already have taken effect", "outcome unknown",
            "landed-unknown", "landed unknown"))
        status = result.status
        _td = getattr(result, "to_dict", None)
        _d = _td() if callable(_td) else None
        honest = isinstance(_d, dict) and _d.get("ok") is True
        if status in ("done", "ok") and not honest:
            status = "error"
            detail = ("runner claimed done without confirmed "
                      "evidence; " + detail)
        out = {"status": status, "detail": detail}
        if landed_unknown:
            out["landed_unknown"] = True
        return out

    def _run_job_inner(self, job: Job) -> dict:
        if _kill_tripped(self):
            return {"status": "killed",
                    "detail": "kill switch tripped"}
        if _kill_unknown(self) or _paused_unknown(self) \
                or _paused(self):
            return {"status": "queued",
                    "detail": "kill/pause state unknown or "
                              "paused; scheduled work held"}
        goal_text = job.goal.strip().lower() \
            if isinstance(job.goal, str) else ""
        if goal_text.strip(" .!") in (
                "briefing", "morning briefing",
                "daily briefing", "give me the briefing",
                "give me a briefing", "show the briefing",
                "show me the briefing"):
            # Pure briefing only: "email the briefing to X"
            # is a consequential job for the governed path,
            # not a fabricated done with the text attached.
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
                    task_id=self._scheduled_task_id(job),
                    **self._operator_replan_kw(toggle, steps))
                self.memory.add_event(
                    f"Scheduled: {job.goal} -> {result.status}",
                    kind="scheduled")
                return self._scheduled_outcome(result)
            if mapped:
                return {"status": "queued",
                        "detail": self.surface_status}
        plan = self.planner.plan_sync(job.goal)
        if self.operator is not None and plan.steps:
            result = self.operator.run(
                job.goal, plan.toggle, plan.steps, lane="background",
                task_id=self._scheduled_task_id(job),
                **self._operator_replan_kw(
                    plan.toggle, plan.steps))
            self.memory.add_event(
                f"Scheduled: {job.goal} -> {result.status}",
                kind="scheduled")
            return self._scheduled_outcome(result)
        return {"status": "queued",
                "detail": plan.rationale or
                "no surface attached on this machine yet"}

    def _scheduled_task_id(self, job) -> str:
        """Progress card created by scheduler_job_tracked for this
        job, so operator steps land on the same card."""
        from friday.overlay.wiring import current_task_id
        return current_task_id()

    def save(self) -> None:
        # Serialise with profile read-modify-write routes:
        # an unrelated save must not persist a half-applied
        # mutation another route is about to roll back.
        with self._profile_mutation_lock():
            self._save_locked()

    def _refresh_profile_baselines(self) -> None:
        """Snapshot merge baselines from the live profile.

        Called at construction and after every successful
        save, so the next save's three-way merge compares
        against exactly what this instance last persisted.
        """
        profile = self.profile
        self._settings_baseline = dict(profile.settings or {})
        self._toggles_baseline = dict(
            profile.toggle_levels or {})
        # Identity-field baseline (crazy230): assistant/
        # wake/language merge like settings; user_name
        # stays explicit rename, never merged.
        self._identity_baseline = {
            fname: getattr(profile, fname, "")
            for fname in ("assistant_name", "wake_phrase",
                          "language")}
        # prod3-a: preset, standing rules and onboarded were
        # outside the merge, so a stale second instance's
        # unrelated save resurrected a deleted always-allow
        # rule, reverted the autonomy preset, and could
        # un-complete onboarding.
        preset = getattr(profile, "autonomy_preset", "")
        self._preset_baseline = preset if isinstance(
            preset, str) else ""
        rules = getattr(profile, "standing_rules", None)
        self._rules_baseline = [
            r.to_dict() for r in rules
            if hasattr(r, "to_dict")] \
            if isinstance(rules, list) else []
        self._onboarded_baseline = (
            (profile.settings or {}).get("onboarded") is True)

    def _merge_disk_profile_locked(self, target_dir) -> None:
        """Fold another instance's on-disk profile state
        into this save (crazy210 concurrent reload).

        A key the disk changed since this instance's
        baseline, and this instance did not change, keeps
        the disk value; a key this instance changed wins;
        deletions by the other instance stick. Assistant/
        wake/language merge too (crazy230), as do autonomy
        preset, standing rules and onboarded (prod3-a);
        user_name is not merged: rename stays explicit."""
        try:
            disk_file = Path(target_dir) / "profile.toml"
            if not disk_file.is_file() or \
                    _is_link_like(disk_file):
                return
            disk = self.store._load_file(disk_file)
        except Exception as exc:
            _log_swallowed("profile merge load", exc)
            return
        for attr, baseline_attr in (
                ("settings", "_settings_baseline"),
                ("toggle_levels", "_toggles_baseline")):
            local = dict(getattr(self.profile, attr) or {})
            disk_values = dict(getattr(disk, attr) or {})
            baseline = getattr(self, baseline_attr, None)
            if not isinstance(baseline, dict):
                baseline = {}
            for key in set(disk_values) | set(baseline):
                if key == "onboarded":
                    continue
                disk_changed = disk_values.get(key) != \
                    baseline.get(key) or (
                        (key in disk_values)
                        != (key in baseline))
                local_changed = local.get(key) != \
                    baseline.get(key) or (
                        (key in local) != (key in baseline))
                if disk_changed and not local_changed:
                    if key in disk_values:
                        local[key] = disk_values[key]
                    else:
                        local.pop(key, None)
            setattr(self.profile, attr, local)
        # Assistant/wake/language merge the same way
        # (crazy230): a stale instance saving one field
        # clobbered another instance's identity fields.
        # user_name is not merged: rename stays explicit.
        baseline = getattr(self, "_identity_baseline", None)
        if not isinstance(baseline, dict):
            baseline = {}
        for fname in ("assistant_name", "wake_phrase",
                      "language"):
            disk_value = getattr(disk, fname, None)
            local_value = getattr(self.profile, fname, None)
            if disk_value != baseline.get(fname) and \
                    local_value == baseline.get(fname) and \
                    isinstance(disk_value, str) and disk_value:
                setattr(self.profile, fname, disk_value)
        # Autonomy preset (prod3-a): a stale instance saving
        # settings reverted another instance's preset switch
        # (cautious -> balanced) while toggle merge kept the
        # new toggles, leaving preset and toggles describing
        # different choices.
        preset_baseline = getattr(
            self, "_preset_baseline", None)
        if isinstance(preset_baseline, str) \
                and isinstance(disk.autonomy_preset, str) \
                and disk.autonomy_preset \
                and disk.autonomy_preset != preset_baseline \
                and self.profile.autonomy_preset \
                == preset_baseline:
            self.profile.autonomy_preset = disk.autonomy_preset
        # Onboarded (prod3-a): same three-way rule; the
        # settings loop above deliberately skips the key
        # because _save_locked stamps it from self.onboarded.
        onboarded_baseline = getattr(
            self, "_onboarded_baseline", None)
        if isinstance(onboarded_baseline, bool):
            disk_onboarded = (disk.settings or {}).get(
                "onboarded") is True
            if disk_onboarded != onboarded_baseline and \
                    (getattr(self, "onboarded", False) is True) \
                    == onboarded_baseline:
                self.onboarded = disk_onboarded
                self.profile.settings = dict(
                    self.profile.settings or {})
                self.profile.settings["onboarded"] = \
                    disk_onboarded
        # Standing rules (prod3-a): an always-allow approval
        # deleted in one instance must never resurrect from a
        # stale instance's unrelated save. Three-way by rule
        # id; a disk deletion wins over a local copy/edit of
        # the same id (permission-safe: re-adding creates a
        # new id), disk additions/modifications fold in when
        # this instance did not touch that rule, and local
        # additions/deletions stand.
        local_rules = getattr(
            self.profile, "standing_rules", None)
        disk_rules = getattr(disk, "standing_rules", None)
        rules_baseline = getattr(
            self, "_rules_baseline", None)
        if isinstance(local_rules, list) and isinstance(
                disk_rules, list) and isinstance(
                rules_baseline, list):
            def _by_id(rules):
                out = {}
                for rule in rules:
                    if hasattr(rule, "to_dict"):
                        data = rule.to_dict()
                        rid = data.get("id")
                        if isinstance(rid, str) and rid:
                            out[rid] = (rule, data)
                return out
            local_by_id = _by_id(local_rules)
            disk_by_id = _by_id(disk_rules)
            base_by_id = {
                d["id"]: d for d in rules_baseline
                if isinstance(d, dict)
                and isinstance(d.get("id"), str) and d["id"]}
            merged = []
            for rule in local_rules:
                data = rule.to_dict() if hasattr(
                    rule, "to_dict") else None
                rid = data.get("id") if data else None
                if not isinstance(rid, str) or not rid:
                    merged.append(rule)  # validate() judges it
                    continue
                if rid in base_by_id and rid not in disk_by_id:
                    continue  # deleted on disk: never resurrect
                if rid in disk_by_id and rid in base_by_id \
                        and disk_by_id[rid][1] != base_by_id[rid] \
                        and data == base_by_id[rid]:
                    merged.append(disk_by_id[rid][0])
                else:
                    merged.append(rule)
            disk_added_ids = set()
            for rid, (rule, _data) in disk_by_id.items():
                if rid not in local_by_id \
                        and rid not in base_by_id:
                    merged.append(rule)  # added on disk
                    disk_added_ids.add(rid)
            # A local rule removed from the live list while
            # this merge was computing (suite40 race: an
            # approval rollback un-minting its rule against
            # a concurrent toggle save) must not be
            # resurrected by reassigning the stale merged
            # list. Disk additions are exempt: they were
            # never in the local list to remove.
            current_rules = getattr(
                self.profile, "standing_rules", None)
            if isinstance(current_rules, list):
                current_ids = {
                    r.to_dict().get("id") for r in current_rules
                    if hasattr(r, "to_dict")}
                current_obj_ids = {
                    id(r) for r in current_rules}
                kept = []
                for rule in merged:
                    data = rule.to_dict() if hasattr(
                        rule, "to_dict") else None
                    rid = data.get("id") if data else None
                    if isinstance(rid, str) and rid:
                        if rid in disk_added_ids or \
                                rid in current_ids:
                            kept.append(rule)
                    elif id(rule) in current_obj_ids:
                        kept.append(rule)
                merged = kept
            self.profile.standing_rules = merged

    def _save_locked(self) -> None:
        # Persist onboarded flag with the profile itself.
        self.profile.settings = dict(self.profile.settings or {})
        self.profile.settings["onboarded"] = \
            self.onboarded is True
        # Serialise merge+write per profile file across
        # instances (reload overlap), like the inbox.
        _merge_dir = getattr(self, "profile_dir", None)
        if _merge_dir is None:
            try:
                _merge_dir = self.store.profile_dir(
                    self.profile.user_name or "default")
            except Exception:
                _merge_dir = None
        if _merge_dir is not None:
            # In-process lock alone did not serialise two
            # processes saving one profile (owner + second
            # instance): each merged from the same snapshot
            # and the later write erased the other's change
            # / resurrected a revoked standing rule.
            from friday.atomic_io import interprocess_lock
            with _inbox_persist_lock(
                    Path(_merge_dir) / "profile.toml"), \
                    interprocess_lock(
                        Path(_merge_dir) / "profile.toml"):
                self._merge_disk_profile_locked(_merge_dir)
                self._save_locked_inner()
            return
        self._save_locked_inner()

    def _save_locked_inner(self) -> None:
        # Stable home: first save fixes profile_dir; every
        # save writes profile.toml into that SAME folder
        # (pointer updated), so memory/jobs/DBs never split
        # from the profile. Exact-folder always: identity-
        # resolving the current user_name can land in a
        # slug-collision twin's folder -- a degraded boot's
        # fresh identity is named for its folder, which may
        # be the twin's display name (suite50).
        target_dir = getattr(self, "profile_dir", None)
        if target_dir is not None:
            target_dir = Path(target_dir)
            if target_dir.parent == self.store.root \
                    and target_dir.name:
                self.store.save_folder(
                    target_dir.name, self.profile)
            else:
                from friday.atomic_io import write_text_atomic
                from friday.profile.store import dumps_toml
                problems = self.profile.validate()
                if problems:
                    raise ValueError(
                        "invalid profile: "
                        + "; ".join(problems))
                target_dir.mkdir(
                    parents=True, exist_ok=True)
                # Same invariant as ProfileStore.save: a
                # save must not overwrite an unloadable
                # profile.toml whose quarantine already
                # failed at boot; the corrupt original
                # stays untouched for recovery and this
                # save refuses instead (suite50).
                self.store.quarantine_unloadable_profile(
                    target_dir)
                write_text_atomic(
                    target_dir / "profile.toml",
                    dumps_toml(self.profile.to_dict()))
            # Atomic claim: only when unset or already here,
            # never undoing a switch from another instance.
            self.store.claim_active(target_dir.name)
            self._refresh_profile_baselines()
            return
        folder = self.store.profile_dir(
            self.profile.user_name or "default").name
        self.store.save(self.profile, set_active=False)
        self.store.claim_active(folder)
        self._refresh_profile_baselines()

    def _profile_mutation_lock(self):
        lock = getattr(self, "_profile_lock", None)
        if lock is None:  # panel double without __init__
            # Two concurrent first callers must share one
            # lock, not each mint their own (run61 class).
            with PanelState._lazy_lock_guard:
                lock = getattr(self, "_profile_lock", None)
                if lock is None:
                    lock = self._profile_lock = \
                        threading.RLock()
        return lock

    def apply_profile_update(self, candidate) -> None:
        with self._profile_mutation_lock():
            self._apply_profile_update_locked(candidate)

    def _apply_profile_update_locked(self, candidate) -> None:
        """Swap in an edited profile (wizard rename etc.).

        Refuses a name whose slug belongs to a different
        profile folder: credential scope derives from the
        name, so renaming onto another person would merge /
        overwrite their saved keys.  On save failure the live
        profile and credential scope roll back, so the panel
        never claims a rename that a restart would undo."""
        if not candidate.user_name:
            raise ValueError("user_name must not be empty")
        problems = candidate.validate()
        if problems:
            raise ValueError("; ".join(problems))
        from friday.profile.model import slugify
        own_folder = getattr(self, "profile_dir", None)
        own_name = own_folder.name if own_folder else ""
        new_slug = slugify(candidate.user_name)
        if candidate.user_name != self.profile.user_name and \
                new_slug != own_name:
            try:
                others = self.store.list_profiles()
            except Exception:
                others = []
            if new_slug in others:
                raise ValueError(
                    "another profile already uses that name; "
                    "pick a different name, or switch to that "
                    "profile in the Profiles section")
        old = self.profile
        migrated = False
        if candidate.user_name != old.user_name:
            self.broker.migrate_profile_name(
                old.user_name, candidate.user_name)
            migrated = True
        refs = []
        for attr in ("gate", "privacy_router", "abilities",
                     "router_service", "voice"):
            obj = getattr(self, attr, None)
            if obj is not None and hasattr(obj, "profile"):
                refs.append((obj, obj.profile))
                obj.profile = candidate
        broker_old = getattr(self.broker, "_profile", None)
        self.profile = candidate
        self.broker._profile = candidate
        try:
            self.save()
        except Exception:
            self.profile = old
            self.broker._profile = broker_old
            for obj, prev in refs:
                obj.profile = prev
            if migrated:
                try:
                    self.broker.migrate_profile_name(
                        candidate.user_name, old.user_name)
                except Exception as exc:
                    _log_swallowed(
                        "credential scope rollback", exc)
            raise
        people = getattr(self, "people_knowledge", None)
        if people is not None and hasattr(people, "self_name"):
            people.self_name = candidate.user_name
        terminal = getattr(self, "terminal", None)
        if terminal is not None and hasattr(
                terminal, "set_protected_roots"):
            # Profile swap must not leave the previous
            # profile's protected roots live (crazy119).
            terminal.set_protected_roots(
                candidate.settings or {})
        self.invalidate_credential_presence()

    # -- settings registry: view / update / live apply ----------
    def settings_view(self) -> dict:
        """Registry schema + current values for the settings UI.

        Saved values that no longer validate are reported in
        ``invalid`` and shown at their default; they are not
        silently overwritten until the user saves that setting.
        Non-registry profile keys (onboarded, overlay, ...) are
        internal state and never exposed here.
        """
        from friday.profile.registry import core_registry
        registry = core_registry()
        saved = self.profile.settings or {}
        values: Dict[str, Any] = {}
        invalid: Dict[str, str] = {}
        entries = []
        for entry in registry.json_schema()["settings"]:
            key = entry["key"]
            value = entry["default"]
            if key in saved:
                try:
                    value = registry.spec(key).validate(saved[key])
                    if key == "terminal.protected_roots":
                        # Hand-edited invalid roots protect
                        # nothing at runtime; flag them here
                        # instead of echoing them as live.
                        from friday.protected_roots import (
                            validate_protected_roots_setting)
                        value = \
                            validate_protected_roots_setting(
                                value)
                except ValueError as exc:
                    invalid[key] = _exc_detail(exc)
                    value = entry["default"]
            if isinstance(value, str) and value:
                from friday.secrets_text import contains_secret
                if entry.get("secret") or contains_secret(value):
                    # A secret typed into a plain setting is
                    # still a secret: never echo it back in
                    # the settings API (export already strips
                    # it). Saving the placeholder back keeps
                    # the stored value (update_settings).
                    value = "<redacted>"
            values[key] = value
            entries.append({**entry, "value": value})
        return {"settings": entries, "values": values,
                "invalid": invalid,
                "migration_notes": list(getattr(
                    self, "settings_migration_notes", []))}

    def update_settings(self, updates: Dict[str, Any]) -> dict:
        with self._profile_mutation_lock():
            return self._update_settings_locked(updates)

    def _update_settings_locked(
            self, updates: Dict[str, Any]) -> dict:
        """Validate, persist, then apply live (no restart).

        Atomic validation: any unknown/invalid key rejects the
        whole batch with nothing saved. Removed legacy keys are
        migrated rather than rejected, so an old client/profile
        still loads. Returns the new view plus what was applied
        to running components.
        """
        from friday.profile.registry import (
            core_registry, migrate_settings)
        if not isinstance(updates, dict) or not updates:
            raise ValueError("settings update must be a "
                             "non-empty object")
        registry = core_registry()
        # Migrate in the context of the merged settings so the
        # legacy dedicated flag respects an explicit selector.
        merged = dict(self.profile.settings or {})
        merged.update(updates)
        merged, notes = migrate_settings(merged)
        # Removed legacy keys migrate; anything else the
        # registry does not declare is rejected, never saved as
        # a dead setting that does nothing.
        from friday.profile.registry import REMOVED_SETTINGS
        unknown = sorted(str(k) for k in updates
                         if not registry.has(k)
                         and k not in REMOVED_SETTINGS)
        if unknown:
            # Count only: submitted keys are caller data and
            # may be secret-shaped; never echo them back.
            raise ValueError(
                f"{len(unknown)} unknown setting(s) rejected")
        validated: Dict[str, Any] = {}
        for key, value in updates.items():
            if registry.has(key):
                from friday.placeholder_keys import (
                    is_placeholder_key, is_redacted_marker)
                if isinstance(value, str) and \
                        is_redacted_marker(value):
                    # The placeholder as displayed, pasted
                    # back with surrounding whitespace or in
                    # the bracket spelling other surfaces
                    # emit, is still the placeholder: saving
                    # it must not clobber a stored secret
                    # with the marker text itself.
                    from friday.secrets_text import contains_secret
                    saved_value = (self.profile.settings
                                   or {}).get(key)
                    if isinstance(saved_value, str) and \
                            saved_value and (
                                registry.spec(key).secret
                                or contains_secret(saved_value)):
                        # Settings UI saving the redacted
                        # placeholder back must not clobber
                        # the stored value with the marker:
                        # merged already carries the placeholder
                        # from updates, so restore the stored
                        # value into the candidate explicitly.
                        merged[key] = saved_value
                        continue
                    # The placeholder is not a value a user
                    # can set; with nothing stored behind it
                    # the whole batch rejects atomically.
                    raise ValueError(
                        f"{key}: '<redacted>' is a display "
                        "placeholder, not a setting value")
                if isinstance(value, str) and value.strip() \
                        and is_placeholder_key(value):
                    # Empty is an explicit clear, not a
                    # placeholder paste (crazy246): it
                    # clears even a secret-backed value.
                    # A placeholder spelling past the marker
                    # (unknown/not-configured/pending/
                    # qwerty123, crazy230) pasted over a
                    # stored secret is still not a value:
                    # keep the secret. With no secret behind
                    # it the word is an ordinary plain value
                    # the user may choose, so it sets below.
                    from friday.secrets_text import \
                        contains_secret
                    saved_value = (self.profile.settings
                                   or {}).get(key)
                    if isinstance(saved_value, str) and \
                            saved_value and (
                                registry.spec(key).secret
                                or contains_secret(saved_value)):
                        merged[key] = saved_value
                        continue
                validated[key] = registry.spec(key).validate(value)
                if key == "terminal.protected_roots":
                    # Strict canonicalisation at write time:
                    # relative/ambiguous roots reject the whole
                    # batch atomically, duplicates collapse.
                    from friday.protected_roots import (
                        validate_protected_roots_setting)
                    validated[key] = \
                        validate_protected_roots_setting(
                            validated[key])
        # Cross-field guards that keep a saved profile usable.
        candidate = dict(merged)
        candidate.update(validated)
        mode = str(candidate.get("browser.chrome_profile_mode")
                   or "primary").strip().lower()
        if mode == "dedicated_fallback" and candidate.get(
                "browser.allow_dedicated_fallback") is not True:
            raise ValueError(
                "browser.chrome_profile_mode=dedicated_fallback "
                "needs browser.allow_dedicated_fallback=true "
                "(explicit opt-in to the dedicated JARVIS "
                "profile, not your real profile)")
        if mode == "selected" and not (
                candidate.get("browser.chrome_profile_directory")
                or candidate.get("browser.chrome_profile_name")):
            raise ValueError(
                "browser.chrome_profile_mode=selected needs "
                "browser.chrome_profile_directory (or name) "
                "set to a real Chrome profile")
        if mode in ("primary", "selected") and (
                "browser.chrome_profile_mode" in validated):
            # Choosing a real profile revokes the dedicated
            # opt-in, mirroring apply_selection_to_settings.
            candidate["browser.allow_dedicated_fallback"] = False
        voice_id = candidate.get("voice.voice")
        if voice_id and not isinstance(voice_id, str):
            raise ValueError("unknown voice")
        if voice_id:
            from friday.voice.interfaces import VOICE_BY_ID
            if voice_id not in VOICE_BY_ID:
                raise ValueError("unknown voice")
        changed = sorted(
            k for k in validated
            if (self.profile.settings or {}).get(k)
            != validated[k])
        before_settings = self.profile.settings
        before_notes = getattr(
            self, "settings_migration_notes", [])
        self.profile.settings = candidate
        if notes:
            self.settings_migration_notes = list(
                before_notes) + notes
        try:
            self.save()
        except Exception:
            # Unpersisted settings must not drive live
            # components or a later accidental save.
            self.profile.settings = before_settings
            self.settings_migration_notes = before_notes
            raise
        applied = self.apply_settings_live(changed)
        view = self.settings_view()
        view["changed"] = changed
        view["applied"] = applied
        view["migration_notes"] = list(
            self.settings_migration_notes)
        return view

    def apply_settings_live(self, changed=None) -> dict:
        """Push current profile settings into running components.

        Every consumer that snapshot settings at boot is updated
        here; consumers that read profile.settings at decision
        time (gates, poller, drill facts, executor provider)
        need no push. Failures are reported per component, never
        swallowed into a fake "applied".
        """
        settings = dict(self.profile.settings or {})
        if isinstance(changed, (list, tuple, set, frozenset)):
            changed = {k for k in changed if isinstance(k, str)}
        else:
            changed = set()
        applied: Dict[str, Any] = {}
        errors: Dict[str, str] = {}
        # Components holding a Profile reference must see the
        # current object (profile replace/rename paths swap it).
        for _attr in ("gate", "privacy_router", "abilities",
                      "router_service"):
            _obj = getattr(self, _attr, None)
            if _obj is not None and hasattr(_obj, "profile"):
                _obj.profile = self.profile

        def _apply(name, fn):
            try:
                applied[name] = fn()
            except Exception as exc:  # noqa: BLE001
                errors[name] = _typed_error(exc)

        repair = getattr(self, "repair", None)
        if repair is not None:
            def _repair():
                repair.max_attempts = _bounded_int(
                    settings.get("repair.max_attempts_per_error", 3),
                    default=3, lo=1, hi=10)
                repair.require_approval = _setting_bool(
                    settings,
                    "repair.require_approval_consequential",
                    default=True, invalid=True)
                return {"max_attempts": repair.max_attempts,
                        "require_approval":
                            repair.require_approval}
            _apply("repair", _repair)
        escalator = getattr(self, "escalator", None)
        if escalator is not None:
            def _escalator():
                escalator.allow_personal = _setting_bool(
                    settings, "escalation.allow_personal_context")
                return {"allow_personal":
                        escalator.allow_personal}
            _apply("escalator", _escalator)
        brain = getattr(self, "memory_brain", None)
        if brain is not None:
            _apply("memory_brain_consent",
                   lambda: brain.sync_consent(settings))
        router_service = getattr(self, "router_service", None)
        if router_service is not None and hasattr(
                router_service, "apply_settings"):
            _apply("router", lambda: router_service.apply_settings(
                settings))
        bridge = getattr(self, "chrome_bridge", None)
        if bridge is not None:
            def _bridge():
                bridge.settings = dict(settings)
                return {"settings_keys": len(settings)}
            _apply("chrome_bridge", _bridge)
        task_view = getattr(self, "task_view", None)
        if task_view is not None:
            def _task_view():
                task_view.apply_settings(settings)
                lanes = getattr(self, "lanes", None)
                if lanes is not None:
                    lanes.desktop = task_view
                return task_view.status()
            _apply("virtual_desktop", _task_view)
        planner = getattr(self, "planner", None)
        if planner is not None and hasattr(
                planner, "preferred_apps"):
            def _planner_apps():
                from friday.human.desktop_routines import \
                    preferred_apps_from_settings
                planner.preferred_apps = \
                    preferred_apps_from_settings(settings)
                return dict(planner.preferred_apps)
            _apply("planner_preferred_apps", _planner_apps)
        surface = getattr(self, "surface", None)
        if surface is not None and hasattr(
                surface, "apply_settings"):
            _apply("surface",
                   lambda: surface.apply_settings(settings))
        terminal = getattr(self, "terminal", None)
        if terminal is not None and hasattr(
                terminal, "set_protected_roots"):
            # Protected roots apply live: adding a root
            # protects the panel terminal immediately, removing
            # one never unprotects the install folder (the
            # runner re-derives install + env). Count only in
            # the applied echo, never the paths.
            _apply("terminal_protected_roots", lambda: {
                "count": terminal.set_protected_roots(settings)})
        # Desktop awareness toggle, live: off gates every pass
        # via the surface flag above (wake watcher included);
        # on after a disabled boot starts startup+watcher now
        # instead of waiting for a restart.  Same production /
        # explicit opt-in gate as boot, so tests never spawn
        # a watcher against a real desktop.
        if changed and "desktop.awareness_enabled" in changed:
            def _awareness():
                enabled = _setting_bool(
                    settings, "desktop.awareness_enabled",
                    default=True)
                if not enabled:
                    self.desktop_awareness_status = {
                        "status": "disabled"}
                    return {"enabled": False}
                if getattr(self, "desktop_awareness_status",
                           {}).get("status") in (
                        "not_started", "disabled") and (
                        getattr(self, "production", False) is True
                        or os.getenv(
                            "JARVIS_DESKTOP_AWARENESS") == "1"):
                    self._start_desktop_awareness()
                    return {"enabled": True, "started": True}
                return {"enabled": True, "started": False}
            _apply("desktop_awareness", _awareness)
        # Cloud client is built from settings + broker secret;
        # rebuilding it is what makes cloud.* apply live.
        def _cloud():
            from friday.wiring import make_cloud_client
            self.cloud_client = make_cloud_client(self)
            return {"configured": self.cloud_client is not None}
        _apply("cloud", _cloud)
        # Voice components snapshot voice.* at build time.
        # Rewire only when a voice setting actually changed, and
        # never start listening that was not already running.
        if changed and any(str(k).startswith("voice.")
                           for k in changed):
            def _voice():
                was_running = self.voice_loop.status().get(
                    "running") is True
                if was_running:
                    self.voice_loop.stop()
                self._wire_voice()
                restart = self._restart_voice_after_rewire(
                    was_running)
                return {"rewired": True,
                        "was_running": was_running,
                        "restart": restart,
                        "tts": self.voice_components.get(
                            "tts_settings") or {}}
            _apply("voice", _voice)
        if errors:
            applied["errors"] = errors
        # Applied component echoes (preferred apps, surface
        # status, ...) can carry a secret-shaped setting value
        # back out; the settings API never echoes secrets.
        from friday.secrets_text import contains_secret

        def _redact(value, depth=0):
            if depth > 6:
                return None
            if isinstance(value, dict):
                return {k: _redact(v, depth + 1)
                        for k, v in value.items()}
            if isinstance(value, list):
                return [_redact(v, depth + 1) for v in value]
            if isinstance(value, str) and contains_secret(value):
                return "<redacted>"
            return value
        return _redact(applied)

    def _presence_sample(self):
        """Cached (buddy Presence, PresenceSnapshot), 5s TTL.

        Real probe (last input/fullscreen/meeting) + battery/
        CPU; unknowns stay unknown. The cache keeps polled
        orb/lifecycle endpoints from re-enumerating the
        Windows consent store on every poll.
        """
        now = self._cache_clock()
        with self._presence_sample_lock:
            cached = self._presence_sample_cache
            if cached is not None and now - cached[0] < 5.0:
                return cached[1], cached[2]
            from friday.presence import sample_presence
            presence, snapshot = sample_presence()
            # TTL runs from completion, not from before the
            # probe: a slow Windows sample (thermal
            # PowerShell) must not expire its own cache and
            # force an immediate full re-probe (run42).
            self._presence_sample_cache = (
                self._cache_clock(), presence, snapshot)
            return presence, snapshot

    def _toast_presence_snapshot(self):
        """Light presence for the toast quiet decision.

        Only fullscreen/meeting/OS-notification state can
        hold a toast; thermal, battery and CPU cannot, so
        they are not sampled here. The full sample spawns
        Windows thermal PowerShell reads (seconds each),
        which delayed resume flushes past any sane wait
        (run42). Cached briefly from completion; the lane
        still re-checks every governor before claiming.
        """
        clock = getattr(self, "_cache_clock", time.monotonic)
        lock = self.__dict__.get("_toast_presence_lock")
        if lock is None:
            lock = threading.Lock()
            self._toast_presence_lock = lock
        now = clock()
        with lock:
            cached = self.__dict__.get(
                "_toast_presence_cache")
            if cached is not None and now - cached[0] < 1.0:
                return cached[1]
            from friday.presence import probe_presence
            snapshot = probe_presence(include_thermal=False)
            self._toast_presence_cache = (clock(), snapshot)
            return snapshot

    def presence_view(self) -> dict:
        try:
            _presence, snapshot = self._presence_sample()
            view = snapshot.to_dict()
        except Exception as exc:
            view = {"activity": "unknown",
                    "fullscreen": None, "meeting_or_mic": None,
                    "quiet": None,
                    "degraded": ["presence sample failed: "
                                 + type(exc).__name__]}
        lane = getattr(self, "toast_lane", None)
        last = getattr(lane, "last_result", None)
        if getattr(self, "_toast_pending", False) is True:
            view["toast"] = {
                "status": "pending",
                "detail": "toast submission in progress; "
                          "outcome not yet known"}
        else:
            view["toast"] = last.to_dict() \
                if last is not None else {
                    "status": "none",
                    "detail": "no toast attempted yet"}
        # Prompt snapshot (run60-b): the exact count can
        # stall behind a slow-disk toast persist, and
        # this view backs the orb poll.
        _snapshot = getattr(
            lane, "deferred_count_snapshot", None)
        deferred = _snapshot() if callable(_snapshot) \
            else getattr(lane, "deferred_count", 0)
        view["toast"]["deferred"] = deferred \
            if isinstance(deferred, int) \
            and not isinstance(deferred, bool) \
            and deferred >= 0 else 0
        persist_error = getattr(
            lane, "persistence_error", "")
        if isinstance(persist_error, str) and persist_error:
            view["toast"]["persistence_error"] = \
                persist_error[:300]
        # Quiet-end flush (prod2-a): presence is polled, so
        # a meeting/fullscreen ending surfaces held toasts
        # without waiting for the next notice or a resume
        # click. Only on a known-clear sample (quiet is a
        # real False, not paused/killed); the lane still
        # re-checks every governor before claiming.
        if view["toast"]["deferred"] \
                and view.get("quiet") is False \
                and not _paused(self) \
                and not _paused_unknown(self) \
                and not _kill_blocked(self) \
                and getattr(self, "_toast_pending",
                            False) is not True:
            self._flush_deferred_toasts_async()
        return view

    def _toast_enqueue(self, job, *, urgent=False) -> None:
        """Queue toast work on the single toast worker.

        Boot flush, resume flush and sends used to spawn a
        thread each: concurrent flushes raced the lane
        claim, _toast_thread pointed at whichever spawned
        last, and _toast_pending could read False while a
        flush was still in flight (run42). One ordered
        worker makes pending/thread truthful and every
        queued flush run in call order, so a boot flush
        queued while paused and a resume flush queued
        after it cannot lose or duplicate a held toast.
        Urgent confirmations jump the pending queue (never
        the job already running, and never each other:
        urgent jobs keep their call order). The job that
        wakes an idle worker is claimed synchronously at
        spawn, before this call returns: thread start can
        lag arbitrarily on a loaded Windows runner, and
        until the worker first ran, that job still sat in
        the pending list where a later urgent insert at
        the head jumped it (run43: urgent, first, normal,
        flush). Claiming at spawn makes the first job the
        running job from the caller's point of view, so
        urgent priority only ever reorders work that is
        genuinely still pending.

        A drained worker lingers idle for a bounded window
        (suite41) so near-simultaneous burst triggers --
        boot flush then resume flush, a presence-poll
        flush racing a resume click -- coalesce on the
        same worker even when the first trivial job (a
        held flush) drains before the next trigger is
        enqueued. Pending is False while idle (no work is
        in flight); the job that wakes the idle worker is
        claimed synchronously, exactly as at spawn, so a
        later urgent cannot jump it either. Once the
        window expires the worker exits and the next
        enqueue respawns: thread identity is promised
        only while work is in flight or the idle window
        is open, never across an arbitrary idle gap, and
        exactly-once/order hold in both cases because
        every transition is serialised on the same lock.
        """
        lock = self.__dict__.get("_toast_lock")
        if lock is None:
            lock = threading.Lock()
            self._toast_lock = lock
            self._toast_cond = threading.Condition(lock)
        cond = self.__dict__.get("_toast_cond")
        if cond is None:
            cond = threading.Condition(lock)
            self._toast_cond = cond
        with lock:
            jobs = self.__dict__.setdefault("_toast_jobs", [])
            if self.__dict__.get("_toast_worker_active") \
                    and self.__dict__.get(
                        "_toast_worker_idle") \
                    and not jobs \
                    and self.__dict__.get(
                        "_toast_claimed") is None:
                # Wake the idle worker: claim this job as
                # the running job before returning (run43
                # semantics), pending queue stays empty
                # for genuinely pending work behind it.
                self._toast_claimed = (urgent is True, job)
                self._toast_worker_idle = False
                self._toast_pending = True
                cond.notify_all()
                return
            if urgent is True:
                # Behind urgent jobs already pending, ahead
                # of everything else.
                at = 0
                while at < len(jobs) and jobs[at][0]:
                    at += 1
                jobs.insert(at, (True, job))
            else:
                jobs.append((False, job))
            self._toast_pending = True
            if self.__dict__.get("_toast_worker_active"):
                cond.notify_all()
                return
            # Claim the head job now, not when the new
            # thread first gets scheduled. A job claimed
            # by an earlier spawn that failed stays
            # claimed (in _toast_claimed) and runs first
            # on the retry, ahead of anything queued
            # since, urgent included.
            claimed = self.__dict__.get("_toast_claimed")
            if claimed is None:
                claimed = jobs.pop(0)
            self._toast_claimed = None
            self._toast_worker_active = True
            thread = threading.Thread(
                target=self._toast_worker,
                args=(claimed[1],),
                name="jarvis-toast", daemon=True)
            self._toast_thread = thread
            try:
                thread.start()
            except Exception as exc:  # noqa: BLE001
                # Never strand queued work behind a worker
                # that never started; the claimed job stays
                # claimed, the next enqueue retries the
                # spawn, pending stays truthful.
                self._toast_claimed = claimed
                self._toast_worker_active = False
                self._toast_worker_idle = False
                _log_swallowed("os toast worker spawn", exc)

    def _toast_worker(self, job=None) -> None:
        while True:
            if job is None:
                lock = self.__dict__["_toast_lock"]
                cond = self.__dict__.get("_toast_cond")
                if cond is None:
                    cond = threading.Condition(lock)
                    self._toast_cond = cond
                # Bounded idle linger (suite41): pending
                # goes False as soon as the queue drains
                # (truthful: nothing in flight), but the
                # worker stays claimable for the window so
                # a burst trigger enqueued just after a
                # trivial job drained reuses this thread
                # instead of respawning. A corrupt window
                # value falls back to the default rather
                # than hanging or stranding the worker;
                # an explicit 0 restores exit-on-drain.
                linger = self.__dict__.get(
                    "_toast_worker_idle_s", 1.0)
                if isinstance(linger, bool) \
                        or not isinstance(
                            linger, (int, float)) \
                        or not math.isfinite(linger) \
                        or linger < 0 or linger > 30:
                    linger = 1.0
                deadline = None
                with lock:
                    while True:
                        claimed = self.__dict__.get(
                            "_toast_claimed")
                        if claimed is not None:
                            # Claimed at idle-wake (or left
                            # claimed by a failed spawn and
                            # handed to this worker): runs
                            # ahead of the pending queue.
                            self._toast_claimed = None
                            self._toast_worker_idle = False
                            self._toast_pending = True
                            job = claimed[1]
                            break
                        jobs = self.__dict__.get(
                            "_toast_jobs") or []
                        if jobs:
                            self._toast_worker_idle = False
                            self._toast_pending = True
                            job = jobs.pop(0)[1]
                            break
                        self._toast_pending = False
                        if deadline is None:
                            deadline = time.monotonic() \
                                + float(linger)
                        remaining = deadline \
                            - time.monotonic()
                        if remaining <= 0:
                            self._toast_worker_idle = False
                            self._toast_worker_active = False
                            return
                        self._toast_worker_idle = True
                        cond.wait(timeout=remaining)
            try:
                job()
            except Exception as exc:  # noqa: BLE001
                _log_swallowed("os toast", exc)
            job = None

    def _send_toast_async(self, title, body, *,
                          urgent=False) -> None:
        """Governed OS toast on the toast worker.

        Async: PowerShell startup must not stall the caller
        (scheduler tick, kill route). Outcome lands on the
        lane and is served via presence_view (pending until
        known, never pre-claimed); a toast failure never
        loses the inbox notice or raises into the caller.
        """
        lane = getattr(self, "toast_lane", None)
        if lane is None:
            return

        def _send():
            lane.send(title, body, urgent=urgent)

        self._toast_enqueue(_send, urgent=urgent)

    def _flush_deferred_toasts_async(self) -> None:
        """Surface toasts held while paused/killed/quiet.

        Safe to call on any resume/reset: the lane keeps
        the queue untouched while a hold still applies and
        claims each entry exactly once when clear. Always
        queued (not gated on the count at call time): a
        send ahead of it in the worker queue may be the
        one that defers, and this flush must run after it.
        """
        lane = getattr(self, "toast_lane", None)
        if lane is None:
            return

        def _flush():
            lane.flush_deferred()

        self._toast_enqueue(_flush)

    def _on_notification(self, title, body) -> None:
        """Inbox notice -> orb waiting + governed OS toast."""
        self.orb_state = OrbState.WAITING
        self._send_toast_async(title, body)

    def profile_view(self) -> dict:
        p = self.profile
        from friday.secrets_text import contains_secret

        def _name(value):
            # A mutated/hand-edited secret-shaped name must
            # not echo through the profile API.
            if not isinstance(value, str):
                return ""
            return "[redacted]" if contains_secret(value) \
                else value

        return {
            "user_name": _name(p.user_name),
            "assistant_name": _name(p.assistant_name),
            "wake_phrase": _name(p.wake_phrase),
            "language": _name(p.language),
            "autonomy_preset": _name(p.autonomy_preset),
            "onboarded": self.onboarded is True,
            "toggles": [
                {"key": k, "label": label,
                 "enabled": p.is_enabled(k), "level": int(p.level(k))}
                for k, label in TOGGLES.items()
            ],
            "presets": sorted(PRESETS),
            "standing_rules": [r.to_dict() for r in p.standing_rules],
            "orb_state": _orb_aggregate(self),
            "degraded_notices": self._degraded_notices_view(),
            "chrome_profile": self.chrome_profile_summary(),
        }

    def chrome_profile_summary(self) -> dict:
        """Settings-derived label only (no discovery I/O)."""
        settings = self.profile.settings or {}
        mode = str(settings.get("browser.chrome_profile_mode")
                   or "primary")
        if not str(settings.get(
                "browser.chrome_profile_mode") or "").strip() \
                and settings.get(
                    "background.dedicated_chrome_enabled") \
                is True:
            mode = "dedicated_fallback"
            settings = {**settings,
                        "browser.allow_dedicated_fallback": True}
        if mode == "dedicated_fallback" and settings.get(
                "browser.allow_dedicated_fallback") is True:
            from friday.actions.chrome_profiles import DEDICATED_LABEL
            return {"mode": mode, "label": DEDICATED_LABEL,
                    "is_dedicated_fallback": True,
                    "explicit_fallback": True,
                    "never_chromium": True}
        from friday.secrets_text import contains_secret

        def _label(value):
            text = str(value or "")
            return "[redacted]" if contains_secret(text) \
                else text

        mode = _label(mode)
        name = _label(settings.get(
            "browser.chrome_profile_name"))
        directory = _label(settings.get(
            "browser.chrome_profile_directory"))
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

    # -- polled discovery caches -------------------------------------
    def _poll_cache_clock(self) -> float:
        return getattr(self, "_cache_clock", time.monotonic)()

    def credential_presence_many(self, handles, *,
                                 prune: bool = False) -> dict:
        """{handle_id: (present, error)} for the credentials poll.

        Presence is a keychain read per handle (the backend
        ``get`` touches the secret value), and refreshOps polls
        it every ~5s, so results are cached _PRESENCE_TTL_S
        (errors _PRESENCE_ERROR_TTL_S, still typed unknown,
        never fabricated False).  Concurrent polls coalesce on
        one lock: the second waits, then hits the cache instead
        of re-reading the keychain.  Panel credential mutations
        invalidate immediately; only an external keychain
        change can lag, by at most the TTL.  Lockout seconds
        stay live in the route (in-memory, cheap)."""
        from friday.profile.credentials import (
            CredentialBackendUnavailable)
        lock = getattr(self, "_presence_lock", None)
        if lock is None:  # PanelState built without __init__
            lock = self._presence_lock = threading.Lock()
            self._presence_cache = {}
        now = self._poll_cache_clock()
        with lock:
            out = {}
            for handle in handles:
                entry = self._presence_cache.get(handle.id)
                if entry is not None and entry[0] > now:
                    out[handle.id] = (entry[1], entry[2])
                    continue
                try:
                    present, error = self.broker.presence(handle), ""
                    ttl = _PRESENCE_TTL_S
                except CredentialBackendUnavailable as exc:
                    present, error = None, _typed_error(exc)
                    ttl = _PRESENCE_ERROR_TTL_S
                self._presence_cache[handle.id] = (
                    now + ttl, present, error)
                out[handle.id] = (present, error)
            if prune:
                # Caller passed the full password-handle list
                # (the poll does): drop deleted handles so the
                # cache cannot grow with them.  A partial call
                # must not evict other handles.
                live = {h.id for h in handles}
                for stale in [k for k in self._presence_cache
                              if k not in live]:
                    del self._presence_cache[stale]
            return out

    def invalidate_credential_presence(
            self, handle_id: Optional[str] = None) -> None:
        lock = getattr(self, "_presence_lock", None)
        if lock is None:
            return
        with lock:
            if handle_id is None:
                self._presence_cache.clear()
            else:
                self._presence_cache.pop(handle_id, None)

    def _chrome_view_key(self) -> tuple:
        settings = self.profile.settings or {}
        return (
            str(settings.get("browser.chrome_profile_mode") or ""),
            str(settings.get("browser.chrome_profile_name") or ""),
            str(settings.get(
                "browser.chrome_profile_directory") or ""),
            settings.get("browser.allow_dedicated_fallback") is True,
            settings.get(
                "background.dedicated_chrome_enabled") is True,
            os.getenv("JARVIS_CHROME_USER_DATA_DIR", ""),
            os.getenv("FRIDAY_CHROME_USER_DATA_DIR", ""),
        )

    def chrome_profile_view(self, *, fresh: bool = False) -> dict:
        """Chrome discovery, cached _CHROME_VIEW_TTL_S.

        Discovery reads Chrome's Local State (megabytes on a
        real profile), scans profile dirs and probes the
        executable/DevTools port; setup + the chrome-profiles
        route both paid it per refresh.  The cache key carries
        the selection settings, so a settings/selection change
        misses immediately; only external changes (Chrome
        installed, profile added, remote debugging toggled)
        can lag, by at most the TTL.  ``fresh=True`` (doctor,
        just-saved selection) bypasses and repopulates.
        Exceptions are not cached: unknown stays unknown and
        the next poll retries.  Callers get a deep copy so
        mutating a view cannot poison the cache."""
        import copy as _copy
        lock = getattr(self, "_chrome_view_lock", None)
        if lock is None:  # PanelState built without __init__
            lock = self._chrome_view_lock = threading.Lock()
            self._chrome_view_cache = None
        key = self._chrome_view_key()
        now = self._poll_cache_clock()
        with lock:
            cached = self._chrome_view_cache
            if not fresh and cached is not None \
                    and cached[0] == key and cached[1] > now:
                return _copy.deepcopy(cached[2])
            view = self._chrome_profile_view_uncached()
            self._chrome_view_cache = (
                key, now + _CHROME_VIEW_TTL_S,
                _copy.deepcopy(view))
            return view

    def invalidate_chrome_view(self) -> None:
        lock = getattr(self, "_chrome_view_lock", None)
        if lock is None:
            return
        with lock:
            self._chrome_view_cache = None

    def _chrome_profile_view_uncached(self) -> dict:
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
            selection_error = _exc_detail(exc)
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
        with self._profile_mutation_lock():
            return self._set_chrome_profile_locked(
                mode, selection_text,
                explicit_fallback=explicit_fallback)

    def _set_chrome_profile_locked(
            self, mode: str, selection_text: str = "",
            *, explicit_fallback: bool = False) -> dict:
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
            raise ValueError(_exc_detail(exc)) from exc
        before = self.profile.settings
        settings = dict(before or {})
        apply_selection_to_settings(settings, selection)
        self.profile.settings = settings
        try:
            self.save()
        except Exception:
            # Unpersisted pin must not drive the live bridge
            # while a restart would revert it.
            self.profile.settings = before
            raise
        self.invalidate_chrome_view()
        # Live: the bridge must resolve the new selection on its
        # next connect, not the boot snapshot.
        bridge = getattr(self, "chrome_bridge", None)
        if bridge is not None:
            bridge.settings = dict(settings)
        try:
            self.memory.add_event(
                f"Chrome profile selection: {selection.label}",
                kind="settings")
        except Exception as exc:
            _log_swallowed("chrome profile event log", exc)
        # Just-saved selection: fresh discovery, and it
        # repopulates the poll cache with the new key.
        return self.chrome_profile_view(fresh=True)


def _strict_number(value):
    # JSON numbers only: True/"5" must not coerce into an
    # amount/cap/timeout (pydantic float accepts both).
    if isinstance(value, bool) or not isinstance(
            value, (int, float)):
        raise ValueError("must be a number")
    return value


StrictNumber = Annotated[float, BeforeValidator(_strict_number)]


def _bounded_plain_dict(value):
    """Plain-JSON dict with aggregate node/string bounds.

    Dict[str, Any] fields (settings, queue payload) otherwise
    carried tuple/set/NaN/huge-int nesting past validation
    into persistence/execution."""
    if value is None:
        return value
    if not isinstance(value, dict):
        raise ValueError("must be an object")
    nodes = [0]

    def check(item, depth):
        nodes[0] += 1
        if nodes[0] > 1024 or depth > 6:
            raise ValueError("object too large or nested")
        if isinstance(item, dict):
            if len(item) > 200:
                raise ValueError("object has too many keys")
            for key, sub in item.items():
                if not isinstance(key, str) or len(key) > 200:
                    raise ValueError("object key too long")
                check(sub, depth + 1)
        elif isinstance(item, list):
            if len(item) > 256:
                raise ValueError("list too long")
            for sub in item:
                check(sub, depth + 1)
        elif isinstance(item, bool) or item is None:
            pass
        elif isinstance(item, int):
            if abs(item) > 2 ** 53:
                raise ValueError("integer out of range")
        elif isinstance(item, float):
            if not math.isfinite(item):
                raise ValueError("number not finite")
        elif isinstance(item, str):
            if len(item) > 20000:
                raise ValueError("string too long")
        else:
            raise ValueError("values must be plain JSON")
    check(value, 0)
    return value


class ProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    user_name: Optional[str] = Field(default=None, max_length=120)
    assistant_name: Optional[str] = Field(
        default=None, max_length=120)
    wake_phrase: Optional[str] = Field(default=None, max_length=120)
    language: Optional[str] = Field(default=None, max_length=32)


class SettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    # {registry key: value}; validated against the settings
    # registry, persisted, and applied live (no restart).
    settings: Dict[str, Any] = Field(max_length=200)

    @field_validator("settings")
    @classmethod
    def _settings_bounded(cls, value):
        return _bounded_plain_dict(value)


class ToggleUpdate(BaseModel):
    # Exactly one of enabled (simple switch) or level (per-toggle
    # autonomy override 0=off..3=free, the same set_level the
    # conversation lane uses); the route refuses both/neither.
    # Strict: "2"/True/2.9 are never a level, "yes" never consent.
    model_config = ConfigDict(extra="forbid", strict=True,
                        validate_assignment=True)
    enabled: Optional[bool] = None
    level: Optional[StrictInt] = Field(default=None, ge=0, le=3)


class PresetUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    preset: str = Field(min_length=1, max_length=40)


class ChromeProfileUpdate(BaseModel):
    # strict: explicit_fallback="yes" is not consent.
    model_config = ConfigDict(extra="forbid", strict=True,
                        validate_assignment=True)
    # primary | selected | dedicated_fallback
    mode: str = Field(min_length=1, max_length=40)
    selection: str = Field(default="", max_length=200)
    profile_directory: str = Field(default="", max_length=200)
    explicit_fallback: bool = False


class ApprovalCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    toggle: str = Field(min_length=1, max_length=64)
    action: str = Field(min_length=1, max_length=500)
    detail: str = Field(default="", max_length=2000)
    amount: Optional[StrictNumber] = Field(default=None, gt=0, allow_inf_nan=False)


class ApprovalDecide(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    decision: str = Field(min_length=1, max_length=16)
    # once | always | deny
    cap: Optional[StrictNumber] = Field(default=None, gt=0, allow_inf_nan=False)


class CommandSubmit(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    text: str = Field(min_length=1, max_length=20000)


class ConversationSubmit(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    text: str = Field(min_length=1, max_length=4000)
    session: str = Field(default="chat", max_length=64)
    source: str = Field(default="chat", max_length=32)


class TerminalRun(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    command: str = Field(min_length=1, max_length=2000)
    # Ignored server-side, but "yes"/1 is still not a bool.
    approved: StrictBool = False
    timeout_s: StrictNumber = Field(default=60.0, gt=0, le=600,
                             allow_inf_nan=False)


class OrbUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    state: str = Field(min_length=1, max_length=32)


class OverlaySettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    enabled: Optional[StrictBool] = None
    show_labels: Optional[StrictBool] = None
    show_trail: Optional[StrictBool] = None
    show_highlight: Optional[StrictBool] = None
    reduced_motion: Optional[StrictBool] = None
    capture_excluded: Optional[StrictBool] = None
    fps: Optional[StrictInt] = Field(default=None, ge=1, le=240)
    idle_hide_s: Optional[StrictNumber] = Field(
        default=None, ge=0, le=3600, allow_inf_nan=False)
    max_arrival_wait_ms: Optional[StrictNumber] = Field(
        default=None, ge=0, le=60000, allow_inf_nan=False)
    fast_routines: Optional[StrictBool] = None


class OperatorStep(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    action: str = Field(min_length=1, max_length=40)
    target: str = Field(default="", max_length=2000)
    text: str = Field(default="", max_length=20000)
    expect: str = Field(default="", max_length=2000)


class OperatorRun(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    goal: str = Field(min_length=1, max_length=20000)
    toggle: str = Field(default="browser", max_length=64)
    steps: Optional[List[OperatorStep]] = Field(
        default=None, max_length=200)


class JobCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    goal: str = Field(min_length=1, max_length=2000)
    toggle: str = Field(default="browser", max_length=64)
    kind: str = Field(default="once", max_length=32)
    run_at: Optional[StrictNumber] = Field(
        default=None, ge=0, allow_inf_nan=False)
    interval_seconds: Optional[StrictInt] = Field(
        default=None, ge=1, le=366 * 86400)
    daily_time: str = Field(default="", max_length=32)
    watch_path: str = Field(default="", max_length=1000)
    missed_policy: str = Field(default="run_once", max_length=32)
    weekday: Optional[StrictInt] = Field(default=None, ge=0, le=6)
    month_day: Optional[StrictInt] = Field(default=None, ge=1, le=31)
    # yearly: month + month_day + daily_time (Feb 29 clamps in
    # non-leap years; Feb 30 / Apr 31 are rejected by the
    # scheduler's kind validation, surfaced as 422).
    month: Optional[StrictInt] = Field(default=None, ge=1, le=12)
    tz_name: str = Field(default="", max_length=128)
    # Recurring bounds (crazy78), validated by scheduler.
    ends_at: Optional[StrictNumber] = Field(
        default=None, ge=0, allow_inf_nan=False)
    max_runs: Optional[StrictInt] = Field(
        default=None, ge=1, le=100000)


class JobUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    goal: Optional[str] = Field(default=None, max_length=2000)
    toggle: Optional[str] = Field(default=None, max_length=64)
    kind: Optional[str] = Field(default=None, max_length=32)
    run_at: Optional[StrictNumber] = Field(
        default=None, ge=0, allow_inf_nan=False)
    interval_seconds: Optional[StrictInt] = Field(
        default=None, ge=1, le=366 * 86400)
    daily_time: Optional[str] = Field(default=None, max_length=32)
    watch_path: Optional[str] = Field(default=None, max_length=1000)
    missed_policy: Optional[str] = Field(
        default=None, max_length=32)
    weekday: Optional[StrictInt] = Field(default=None, ge=0, le=6)
    month_day: Optional[StrictInt] = Field(default=None, ge=1, le=31)
    month: Optional[StrictInt] = Field(default=None, ge=1, le=12)
    # "" clears an explicit timezone back to the profile zone;
    # None (omitted) leaves it unchanged.
    tz_name: Optional[str] = Field(default=None, max_length=128)
    ends_at: Optional[StrictNumber] = Field(
        default=None, ge=0, allow_inf_nan=False)
    max_runs: Optional[StrictInt] = Field(
        default=None, ge=1, le=100000)


class MemoryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    kind: str = Field(default="fact", max_length=32)
    # fact | event | preference
    text: str = Field(min_length=1, max_length=10000)
    source: str = Field(default="user", max_length=64)


class MemoryUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    text: str = Field(min_length=1, max_length=10000)


class ProviderKeySubmit(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    # Write-only, validated in-route: a pydantic type/length
    # error would echo the submitted value in the 422 body.
    api_key: Annotated[Any, Field(repr=False)] = None


class QueueCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    goal: str = Field(min_length=1, max_length=2000)
    kind: str = Field(default="gui", max_length=32)
    # prepare | research | gui
    payload: Optional[Dict[str, Any]] = Field(
        default=None, max_length=100)

    @field_validator("payload")
    @classmethod
    def _payload_bounded(cls, value):
        return _bounded_plain_dict(value)
    idempotency_key: Optional[str] = Field(
        default=None, max_length=200)
    ttl_seconds: StrictNumber = Field(default=7 * 86400, gt=0,
                               le=30 * 86400, allow_inf_nan=False)


class EscalationAssess(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    goal: str = Field(min_length=1, max_length=4000)
    kind: str = Field(default="general", max_length=64)
    difficulty: StrictInt = Field(default=50, ge=0, le=100)
    quality_needed: StrictInt = Field(default=70, ge=0, le=100)
    context_tokens: StrictInt = Field(default=4000, ge=0, le=10000000)
    sources_needed: StrictInt = Field(default=0, ge=0, le=10000)
    stakes: str = Field(default="normal", max_length=32)
    deadline_s: StrictNumber = Field(default=600.0, gt=0, le=86400,
                              allow_inf_nan=False)
    sensitivity: str = Field(default="public", max_length=32)


class MemoryImportPreview(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    filename: str = Field(default="export.json", max_length=255)
    # Body cap is 1 MB at the app layer; the field bound keeps
    # direct/model-level use honest too.
    content_text: str = Field(default="", max_length=1000000)
    account_label: str = Field(default="default", max_length=120)


class MemoryImportImport(MemoryImportPreview):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    consent: StrictBool = False  # explicit; no consent, no write


class CandidateReview(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    decision: str = Field(min_length=1, max_length=16)
    # approve | reject


class PeopleExcludeChat(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    platform: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=200)


class BrainRecall(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    query: str = Field(min_length=1, max_length=2000)
    token_budget: StrictInt = Field(default=1200, ge=1, le=100000)
    person_id: str = Field(default="", max_length=200)
    thread: str = Field(default="", max_length=200)


class BrainMemoryImport(BaseModel):
    # The snapshot itself is validated by import_items
    # (format/items/graph/core gates); the model only pins
    # the envelope so no extra field can ride along.  Body
    # size is capped at the app layer for this exact route
    # (a 3k-memory snapshot legitimately exceeds 1 MB).
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    snapshot: Dict[str, Any]


class CredentialCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    service: str = Field(min_length=1, max_length=120)
    username: str = Field(min_length=1, max_length=200)
    origin: str = Field(default="", max_length=300)
    label: str = Field(default="", max_length=120)
    kind: str = Field(default="", max_length=20)
    # Any, validated in-route: a pydantic length error would echo
    # the full secret value in the 422 body.
    secret: Annotated[Any, Field(repr=False)] = None


class CredentialRotate(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    secret: Annotated[Any, Field(repr=False)] = None  # validated in-route, never echoed


class SignInRun(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    service: str = Field(min_length=1, max_length=120)
    username: str = Field(default="", max_length=200)
    approved: StrictBool = False
    background: StrictBool = True


class CredentialInject(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    toggle: str = Field(default="browser", max_length=64)
    element: str = Field(default="", max_length=500)


class ProfileSwitch(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    name: str = Field(min_length=1, max_length=120)


class ProfileImport(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True,
                        validate_assignment=True)
    content: str = Field(min_length=1, max_length=200000)
    overwrite: bool = False


# Base64 transport cap for profile backup archives over the
# panel API (~32 MiB archive); larger profiles back up to a
# file through friday.hardening.backup_profile directly.
_PROFILE_BACKUP_B64_MAX = 45_000_000


class ProfileRestore(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True,
                        validate_assignment=True)
    content_base64: str = Field(
        min_length=1, max_length=_PROFILE_BACKUP_B64_MAX)
    on_collision: str = Field(default="refuse", max_length=10)


class VoiceSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    voice: str = Field(default="", max_length=60)
    speed: StrictNumber = Field(default=0.95, ge=0.5, le=2.0,
                         allow_inf_nan=False)
    volume: StrictNumber = Field(default=1.0, ge=0.0, le=1.0,
                          allow_inf_nan=False)


class VoicePreview(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    voice: str = Field(default="", max_length=60)
    speed: StrictNumber = Field(default=0.95, ge=0.5, le=2.0,
                         allow_inf_nan=False)
    volume: StrictNumber = Field(default=1.0, ge=0.0, le=1.0,
                          allow_inf_nan=False)
    text: str = Field(default="Hi, I am Jarvis. This is my normal voice.",
                      max_length=300)


class VoiceDownload(BaseModel):
    # strict: consent="yes"/1 is not the explicit tap.
    model_config = ConfigDict(extra="forbid", strict=True,
                        validate_assignment=True)
    consent: bool = False
    allow_unverified: bool = False
    model_id: str = Field(default="", max_length=80)


class EscalationRun(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    goal: str = Field(min_length=1, max_length=4000)
    kind: str = Field(default="general", max_length=64)
    difficulty: StrictInt = Field(default=80, ge=0, le=100)
    sensitivity: str = Field(default="public", max_length=32)
    confirm_personal: StrictBool = False


class RepairPropose(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    error_text: str = Field(min_length=1, max_length=8000)
    # Optional patch: {relative path: full new content or null
    # to delete}. Without files this is diagnosis-only.
    files: Optional[Dict[str, Optional[
        Annotated[str, Field(max_length=262144)]]]] = Field(
        default=None, max_length=50)
    rationale: str = Field(default="", max_length=2000)


class RepairModelPropose(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    error_text: str = Field(min_length=1, max_length=8000)
    # Optional explicit code files the model may see/patch;
    # without them the diagnosis files are used. Bounded by
    # the lane itself as well (tests/gate/data refused).
    target_paths: Optional[List[
        Annotated[str, Field(max_length=300)]]] = Field(
        default=None, max_length=5)


class CloudSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    enabled: StrictBool = False
    queue_url: str = Field(default="", max_length=500)
    device_id: str = Field(default="", max_length=200)
    secret: Annotated[Any, Field(repr=False)] = ""


class RouterExplain(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    role: str = Field(default="executor", max_length=64)
    sensitivity: str = Field(default="personal", max_length=32)
    command: str = Field(default="", max_length=4000)
    routine: str = Field(default="", max_length=200)
    est_context_tokens: StrictInt = Field(default=4096, ge=0, le=10000000)
    needs_tools: StrictBool = False
    modalities: Optional[List[
        Annotated[str, Field(max_length=64)]]] = Field(
        default=None, max_length=20)


def _decide_approval(panel: PanelState, ctx, approval_id: str,
                     decision: str, cap=None) -> dict:
    """One approval-decide path for panel clicks and conversation.

    Single-flight under the panel decide lock: two concurrent
    decides (panel click + conversation, double tap) must not
    both pass the pending check and execute twice.  Decision
    and cap are validated before any state is touched, so a
    typo/NaN cap never consumes the approval.
    """
    if decision not in ("once", "always", "deny"):
        raise HTTPException(422, "decision must be once|always|deny")
    if cap is not None:
        if decision != "always":
            raise HTTPException(
                422, "cap only applies to an always decision")
        cap_number = _finite_number(cap, default=None)
        if cap_number is None or cap_number <= 0:
            raise HTTPException(
                422, "cap must be a finite positive number")
        cap = cap_number
    lock = getattr(panel, "_decide_lock", None)
    if lock is None:  # panel double without __init__
        lock = panel._decide_lock = threading.RLock()
    with lock:
        return _decide_approval_locked(
            panel, ctx, approval_id, decision, cap=cap)


def _decide_approval_locked(panel: PanelState, ctx,
                            approval_id: str, decision: str,
                            cap=None) -> dict:
    approval = panel.approvals.get(approval_id)
    if approval is None or approval.status != "pending":
        raise HTTPException(404, "no such pending approval")
    if _approval_expired(approval):
        # 0/None/corrupt/over-long expiry is expired, never
        # forever: every real approval carries a finite
        # future expiry within its 24h lifetime.
        approval.status = "expired"
        panel.__dict__.get(
            "_terminal_preview_digests", {}).pop(
                approval_id, None)
        panel.persist_inbox()
        raise HTTPException(410, "approval expired; ask again")
    if not isinstance(approval.action, str) \
            or not approval.action:
        raise HTTPException(
            409, "approval action is corrupt; refusing")
    from friday.mechanisms import exact_approval_binding
    # Full identity binding (crazy129): toggle/task/id and
    # lifetime are part of what was approved, not mutable
    # dressing around an action hash.
    expected = exact_approval_binding(
        approval.action, approval.amount, approval.detail,
        toggle=approval.toggle, task_id=approval.task_id,
        approval_id=approval.id,
        expires_at=approval.expires_at,
        created_at=approval.created_at)
    task = panel.tasks.get(approval.task_id) \
        if approval.task_id else None
    if decision != "deny" and approval.binding \
            and approval.binding != expected:
        # Deny executes nothing and stays allowed: a mutated
        # card must be clearable, not wedged pending forever.
        raise HTTPException(
            409, "approval binding mismatch: action changed since "
                 "approval was created; refusing")
    if decision != "deny" and not approval.binding:
        # Unbound (legacy/corrupt) approval: nothing proves
        # this payload is what was created, so an execution-
        # bearing decision refuses and leaves it pending.
        # Deny stays allowed: clearing it executes nothing.
        raise HTTPException(
            409, "approval has no binding to its action; "
                 "refusing to execute an unbound approval, "
                 "ask again")
    if approval.task_id and task is not None and \
            getattr(task, "approval_id", "") != approval_id:
        # Approval points at a task that does not point back
        # (waiting on a different approval, or on none):
        # deciding it would execute or deny the wrong task.
        # Creation always writes the bidirectional link.
        raise HTTPException(
            409, "approval does not belong to that task; "
                 "refusing")
    if approval.task_id and task is None and decision != "deny":
        raise HTTPException(
            409, "approval's task no longer exists; refusing "
                 "to fake-approve it, ask again")
    if task is not None and decision != "deny" and \
            getattr(task, "status", "") in _TERMINAL_TASK_STATUSES:
        # Approve-after-cancel/kill/done: nothing can run, so
        # consuming the approval and reporting "approved"
        # (or minting a standing rule) is a lie. Refuse
        # before consuming; deny still clears the card.
        raise HTTPException(
            409, "approval's task is already "
                 + str(task.status)
                 + "; nothing would run, so it was not "
                   "approved (deny clears the card)")
    if approval.task_id and decision != "deny":
        # Progress-card terminal/cancel-requested is the
        # same truth even when the panel task row lags
        # (chat cancel kills the card first, crazy124):
        # approving would execute/report a dead task.
        try:
            _card = panel.progress.get(approval.task_id)
        except Exception:
            _card = None
        if isinstance(_card, dict) and (
                str(_card.get("state")) in (
                    "done", "error", "denied", "killed",
                    "interrupted", "unverified", "completed",
                    "cancelled", "canceled", "cancelling")
                or _card.get("cancel_requested") is True):
            raise HTTPException(
                409, "approval's task is already "
                     + str(_card.get("state"))
                     + "; nothing would run, so it was not "
                       "approved (deny clears the card)")
    if task is not None and approval.action.startswith("task:") \
            and task.goal != approval.detail:
        raise HTTPException(
            409, "task goal changed since approval was created; "
                 "refusing to execute mutated goal")
    if approval.amount is not None and (
            _finite_number(approval.amount, default=None) is None
            or approval.amount <= 0):
        raise HTTPException(
            409, "approval amount is not a finite positive "
                 "number; refusing")
    if decision != "deny":
        # Toggle flipped OFF (or unknown/corrupt) after the
        # card was created: off means off. Deciding once
        # executed under a switched-off toggle, and always
        # minted a standing rule that silently allowed the
        # action when the toggle later flipped back to ask.
        # Refuse before consuming; deny still clears.
        try:
            _level = panel.profile.level(approval.toggle)
            _level_int = int(_level)
        except Exception:
            raise HTTPException(
                409, "approval toggle is unknown or corrupt; "
                     "refusing to execute, approval left "
                     "pending (deny clears the card)")
        if _level_int == 0:
            raise HTTPException(
                409, f"{approval.toggle} is switched off; "
                     "approval left pending and nothing "
                     "executed (deny clears the card, or "
                     "switch the toggle back on first)")
    # A once approval for a linked task is queueable under
    # a known pause: the approval is consumed, the task
    # queues with paused wording, resume re-drives it, and
    # nothing executes while paused (_execute_task owns
    # that shape).  Every other execution-bearing decision
    # (always standing rule, non-task, terminal, repair)
    # is held pending under pause; kill/unknown still
    # blocks even the queueable lane.
    _queueable_under_pause = (
        decision == "once" and task is not None
        and not approval.action.startswith(
            ("terminal:", "repair:")))
    _known_pause_only = (
        _paused(panel) and not _paused_unknown(panel)
        and not _kill_blocked(panel))
    if decision != "deny" and _paused(panel) \
            and not _kill_blocked(panel) \
            and not _queueable_under_pause:
        # Known pause holds every other execution-bearing
        # decision in its established shape: ok=False, card
        # left pending, no standing rule minted.  Deny
        # still clears under pause.
        return {"ok": False,
                "persisted": panel.persist_inbox(),
                "approval": approval.to_dict(),
                "detail": "daemon is paused; not executed, "
                          "approval left pending"}
    if decision != "deny" and _execution_block_reason(panel) \
            and not (_queueable_under_pause
                     and _known_pause_only):
        # Kill (or unreadable kill state) wins over every
        # execution-bearing decision
        # (task, terminal, repair, standing rule): refuse
        # before consuming, so the approval can still be
        # decided honestly after a reset.  Deny stays allowed.
        raise HTTPException(
            409, _execution_block_reason(panel)
            + "; approval left pending")
    if decision == "once" and \
            approval.action.startswith("repair:"):
        # Preflight before consuming: a missing/mismatched
        # proposal or disabled repair must not burn the
        # one-shot approval and then report refusal.
        pending = panel._repair_pending.get(approval_id)
        if pending is None:
            raise HTTPException(
                409, "repair proposal no longer held (restart?); "
                     "propose it again")
        if pending["proposal"].patch_hash != \
                approval.action[len("repair:"):]:
            raise HTTPException(
                409, "repair patch changed since approval was "
                     "created; refusing")
        if _paused(panel) or _paused_unknown(panel):
            return {"ok": False,
                    "persisted": panel.persist_inbox(),
                    "approval": approval.to_dict(),
                    "detail": "daemon is paused; repair not "
                              "promoted, approval left pending"}
        if not _setting_bool(panel.profile.settings or {},
                             "repair.enabled", default=True):
            return {"ok": False,
                    "persisted": panel.persist_inbox(),
                    "approval": approval.to_dict(),
                    "detail": "self-repair is off "
                              "(repair.enabled); not promoting, "
                              "approval left pending"}
    if decision in ("once", "always") and \
            approval.action.startswith("terminal:") and \
            (_paused(panel) or _paused_unknown(panel)):
        # Global pause means nothing executes, terminal
        # included (repair already refused this way), and
        # "always" must not mint its standing rule under
        # pause either: leave the approval pending for an
        # honest decide after resume.
        return {"ok": False,
                "persisted": panel.persist_inbox(),
                "approval": approval.to_dict(),
                "detail": "daemon is paused; terminal command "
                          "not run, approval left pending"}
    if approval.action.startswith("repair:") and \
            decision == "always":
        # Self-repair promotion is exact + once-only, never a
        # standing rule.
        raise HTTPException(
            422, "self-repair approval is once-only; "
                 "no standing rule")
    # Race guard (crazy195): kill / toggle-off / pause can
    # land between the preflight above and the status/rule
    # commit or the inbox persist. A block that arrives
    # before anything executes rolls the decision back to
    # pending (and un-mints a just-created standing rule),
    # exactly as if it had been tripped at preflight.
    _minted_rule = None
    _prior_rule_ids = set()

    def _race_block():
        # Kill wins; a pause landing mid-decide keeps its
        # honest 200 ok=False shape (approval left pending)
        # now that execution_block_reason includes paused
        # for every action, not just terminal/repair.
        if _kill_blocked(panel):
            return ("kill", _execution_block_reason(panel))
        if (_paused(panel) or _paused_unknown(panel)) \
                and not (_queueable_under_pause
                         and _paused(panel)
                         and not _paused_unknown(panel)):
            # Pause landing mid-decide rolls back, except a
            # once/linked-task approval, which queues under
            # the pause exactly as at preflight.
            return ("pause", "daemon is paused")
        blocked = _execution_block_reason(panel)
        if blocked and not (_queueable_under_pause
                            and _paused(panel)
                            and not _paused_unknown(panel)):
            return ("kill", blocked)
        try:
            if int(panel.profile.level(approval.toggle)) == 0:
                return ("toggle",
                        f"{approval.toggle} is switched off")
        except Exception:  # noqa: BLE001 - unknown is off
            return ("toggle",
                    "approval toggle is unknown or corrupt")
        return None

    def _rollback_race():
        # Removal + save are atomic under the profile lock
        # (suite40): unlocked, a concurrent toggle save's
        # merge-on-save computed its merged rule list before
        # the removal and reassigned it afterwards,
        # resurrecting the just-un-minted rule while the
        # approval went back to pending with a 409 -- a
        # standing always-allow nobody had granted.
        with panel._profile_mutation_lock():
            if _minted_rule is not None and \
                    id(_minted_rule) not in _prior_rule_ids \
                    and _minted_rule in \
                    panel.profile.standing_rules:
                panel.profile.standing_rules.remove(
                    _minted_rule)
                try:
                    panel.save()
                except Exception as exc:  # noqa: BLE001
                    _log_swallowed(
                        "standing rule rollback", exc)
        approval.status = "pending"
        # Merge-on-persist would resurrect the decided disk
        # copy over this deliberate rollback (crazy195): mark
        # the one approval whose pending state must win.
        _rollbacks = panel.__dict__.setdefault(
            "_approval_rollback_ids", set())
        _rollbacks.add(approval_id)
        try:
            if panel.persist_inbox():
                _rollbacks.discard(approval_id)
        except Exception:  # noqa: BLE001 - keep the marker
            pass

    def _raise_race(block):
        kind, detail = block
        _rollback_race()
        if kind == "pause":
            return {"ok": False, "persisted": True,
                    "approval": approval.to_dict(),
                    "detail": detail + "; not executed, "
                              "approval left pending"}
        raise HTTPException(
            409, detail + "; approval left pending, "
                 "nothing executed")

    if decision == "deny":
        approval.status = "denied"
        if approval.action.startswith("repair:"):
            panel._repair_pending.pop(approval_id, None)
        # Crazy285: a denied script-preview approval must
        # not leave its memory-only digest behind.
        panel.__dict__.get(
            "_terminal_preview_digests", {}).pop(
                approval_id, None)
    elif decision == "once":
        approval.status = "approved"
    elif decision == "always":
        with panel._profile_mutation_lock():
            use_cap = cap if cap is not None else approval.amount
            prior_rule_ids = {
                id(r) for r in panel.profile.standing_rules}
            _prior_rule_ids = prior_rule_ids
            # Bind the detail/target the card named (crazy195)
            # unless the action already encodes it (task:<goal>
            # with detail=<goal>): always for one recipient
            # must not allow the same action to another.
            _target = approval.detail if (
                isinstance(approval.detail, str)
                and approval.detail
                and approval.detail not in approval.action
            ) else ""
            try:
                rule = panel.gate.approve_once(
                    approval.toggle, approval.action,
                    always=True, cap=use_cap, target=_target)
                _minted_rule = rule
            except ValueError as exc:
                raise HTTPException(422, _exc_detail(exc))
            approval.status = "always"
            try:
                panel.save()
            except Exception as exc:
                # A standing rule that only exists in memory
                # would silently vanish on restart while the
                # approval looks decided.  Roll both back so
                # the decision can be retried honestly.
                if rule is not None \
                        and id(rule) not in prior_rule_ids \
                        and rule in panel.profile.standing_rules:
                    # Only a rule this decision created rolls
                    # back; a pre-existing duplicate stands.
                    panel.profile.standing_rules.remove(rule)
                approval.status = "pending"
                raise HTTPException(
                    503, "standing rule could not be saved ("
                    + _log_swallowed("standing rule save", exc)
                    + "); approval left pending, nothing "
                    "executed")
    if decision in ("once", "always"):
        _block = _race_block()
        if _block is not None:
            return _raise_race(_block)
    if decision in ("once", "always") and \
            not panel.persist_inbox():
        # Fail closed: executing now and losing the
        # decision on restart would resurrect this
        # approval for a second execution.  The in-memory
        # decision stands (no re-decide this boot); the
        # action simply does not run.
        panel._repair_pending.pop(approval_id, None)
        if task is not None and _claim_task_outcome(
                panel, task, "error",
                "approval decision could not be saved; "
                "action not executed"):
            panel.progress.task_error(
                task.id, error=task.result)
        raise HTTPException(
            503, "approval decision could not be saved ("
            + getattr(panel, "_inbox_persist_error", "")
            + "); action not executed, ask again once "
            "storage is fixed")
    if decision in ("once", "always"):
        # The persist itself is a race window (crazy195).
        _block = _race_block()
        if _block is not None:
            return _raise_race(_block)
    if not any(a.status == "pending"
               for a in panel._approvals_snapshot()):
        panel.orb_state = OrbState.IDLE
    terminal_result = None
    repair_result = None
    if decision == "once" and \
            approval.action.startswith("repair:") and \
            _execution_block_reason(panel):
        repair_result = {
            "ok": False, "status": "unknown",
            "detail": _execution_block_reason(panel)
            + "; repair not promoted"}
    elif decision == "once" and \
            approval.action.startswith("repair:"):
        pending = panel._repair_pending.pop(approval_id, None)
        patch_hash = approval.action[len("repair:"):]
        panel._repair_approved_hashes.add(patch_hash)
        try:
            outcome = panel.repair.repair(
                pending["error_text"], pending["proposal"])
            repair_result = outcome.to_dict()
        finally:
            panel._repair_approved_hashes.discard(patch_hash)
    if decision in ("once", "always") and \
            approval.action.startswith("terminal:") and \
            not _execution_block_reason(panel):
        command = approval.action[len("terminal:"):]
        from friday.overlay.wiring import run_terminal_tracked
        from friday.terminal.runner import parse_command_string
        try:
            argv = parse_command_string(command)
        except ValueError as exc:
            # Approval never rehabilitates a command the
            # parser refused (chaining/substitution/
            # elevation): executing it as one argv token
            # would be a different command than approved.
            terminal_result = {
                "ok": False, "classification": "refused",
                "detail": "approved command refused by the "
                          "terminal parser ("
                          + _exc_detail(exc) + "); not run"}
        else:
            _digest = panel.__dict__.setdefault(
                "_terminal_preview_digests", {}
            ).pop(approval_id, None)
            # Crazy285: the preview digest is memory-only,
            # so after a restart it is gone while the
            # approval (and its bound preview detail)
            # survives. Re-preview and compare the script
            # hash the card showed: unchanged runs under
            # the fresh digest, swapped refuses instead of
            # running unchecked with no digest at all.
            _preview_refused = False
            if _digest is None and isinstance(
                    approval.detail, str) and \
                    "Script preview" in approval.detail:
                _shown = re.search(
                    r"sha256 ([0-9a-f]{12})",
                    approval.detail)
                try:
                    _now = panel.terminal.preview(argv)
                except Exception:  # noqa: BLE001
                    _now = None
                _script = (_now or {}).get("script") or {}
                if _shown and str(
                        _script.get("sha256", "")
                        ).startswith(_shown.group(1)):
                    _digest = (_now or {}).get("digest")
                else:
                    _preview_refused = True
            if _preview_refused:
                terminal_result = {
                    "ok": False,
                    "classification": "refused",
                    "detail": "script changed since the "
                              "preview was approved; "
                              "not run, ask again"}
            else:
                result = run_terminal_tracked(
                    panel.progress, panel.cursor,
                    panel.terminal, argv, approved=True,
                    approved_preview=_digest)
                terminal_result = result.to_dict()
    task_view = None
    if approval.task_id and approval.task_id in panel.tasks:
        task = panel.tasks[approval.task_id]
        if decision == "deny":
            # First terminal wins: a task already killed by
            # cleanup stays killed, not denied.
            if _claim_task_outcome(
                    panel, task, "denied", "approval denied"):
                panel.progress.approval_decided(
                    task.id, approved=False)
        elif _kill_tripped(panel):
            # Kill tripped mid-decide (after preflight): the
            # approval is consumed but nothing executes, and
            # the task says so instead of waiting forever.
            if _claim_task_outcome(
                    panel, task, "killed",
                    "kill switch tripped"):
                panel.progress.task_error(
                    task.id, error=task.result, state="killed")
        else:
            panel.progress.approval_decided(task.id, approved=True)
            _execute_task(panel, ctx, task, preapproved=True)
        task_view = task.to_dict()
    persisted = panel.persist_inbox()
    result = {"approval": approval.to_dict(), "task": task_view,
              "terminal_result": terminal_result,
              "repair_result": repair_result,
              "persisted": persisted,
              "standing_rules": [r.to_dict()
                                 for r in panel.profile.standing_rules]}
    if not persisted:
        result["ok"] = False
        result["detail"] = (
            "decision applied in memory but could not be "
            "saved (" + getattr(
                panel, "_inbox_persist_error", "")
            + "); it would not survive a restart")
    return result


def build_router(ctx, auth) -> APIRouter:
    router = APIRouter(prefix="/api/panel", tags=["panel"])
    panel: PanelState = ctx.panel
    panel._ctx = ctx
    # Guards lazy creation of the restore single-flight
    # registry for __init__-less panel doubles (run61):
    # created here, single-threaded, so concurrent first
    # restores can never mint competing registries.
    _restore_registry_lock = threading.Lock()

    def _profile_mutation(fn):
        """Serialise profile read-modify-write routes.

        Settings/profile updates already held the profile
        lock; toggle/preset/voice/cloud/overlay/chrome/
        onboarding/standing-rule routes mutated the same
        profile unlocked, so a concurrent merge or rollback
        could lose or resurrect another route's change."""
        import functools

        @functools.wraps(fn)
        def wrapped(*args, **kwargs):
            with panel._profile_mutation_lock():
                return fn(*args, **kwargs)
        return wrapped

    @router.get("/profile", dependencies=[Depends(auth)])
    def get_profile() -> dict:
        return panel.profile_view()

    @router.get("/settings", dependencies=[Depends(auth)])
    def get_settings() -> dict:
        return panel.settings_view()

    @router.put("/settings", dependencies=[Depends(auth)])
    def put_settings(update: SettingsUpdate) -> dict:
        try:
            return panel.update_settings(update.settings)
        except ValueError as exc:
            raise HTTPException(422, _exc_detail(exc))
        except OSError as exc:
            raise HTTPException(
                503, "settings could not be saved ("
                + _log_swallowed("settings save", exc)
                + "); they were left as they were")

    @router.get("/setup", dependencies=[Depends(auth)])
    def get_setup() -> dict:
        return {"setup": panel.setup_checklist()}

    @router.get("/doctor", dependencies=[Depends(auth)])
    async def get_doctor() -> dict:
        # Hashing model files + Chrome discovery are blocking;
        # keep them off the event loop.
        from starlette.concurrency import run_in_threadpool
        return {"doctor": await run_in_threadpool(
            panel.doctor_view)}

    @router.put("/profile", dependencies=[Depends(auth)])
    @_profile_mutation
    def update_profile(update: ProfileUpdate) -> dict:
        import copy as _copy
        candidate = _copy.deepcopy(panel.profile)
        for key, value in update.model_dump(exclude_none=True).items():
            setattr(candidate, key,
                    value.strip() if isinstance(value, str) else value)
        try:
            panel.apply_profile_update(candidate)
        except ValueError as exc:
            raise HTTPException(422, _exc_detail(exc))
        except OSError as exc:
            raise HTTPException(
                503, "profile could not be saved ("
                + _log_swallowed("profile save", exc)
                + "); nothing was changed. Check the profile "
                  "folder is writable, then try again")
        return panel.profile_view()

    @router.post("/onboarding/complete", dependencies=[Depends(auth)])
    @_profile_mutation
    def onboarding_complete() -> dict:
        if not panel.profile.user_name or \
                panel.profile.user_name == "default":
            raise HTTPException(
                422, "set your name before finishing onboarding")
        problems = panel.profile.validate()
        if problems:
            raise HTTPException(422, "; ".join(problems))
        was_onboarded = panel.onboarded
        panel.onboarded = True
        try:
            panel.save()
        except Exception as exc:
            # Not persisted = not onboarded, however the wizard
            # looked; a restart must resume setup, not skip it.
            panel.onboarded = was_onboarded
            raise HTTPException(
                503, "setup could not be saved ("
                + _log_swallowed("onboarding save", exc)
                + "); setup is not finished yet. Check the "
                  "profile folder is writable, then tap "
                  "Finish again")
        return panel.profile_view()

    @router.post("/toggles/{toggle}", dependencies=[Depends(auth)])
    @_profile_mutation
    def set_toggle(toggle: str, update: ToggleUpdate) -> dict:
        if toggle not in TOGGLES:
            raise HTTPException(404, "unknown toggle")
        if (update.enabled is None) == (update.level is None):
            raise HTTPException(
                422, "send exactly one of enabled or level")
        before = dict(panel.profile.toggle_levels)
        if update.level is not None:
            # Explicit per-toggle level from the panel: same
            # opt-in record semantics as the switch (for voice,
            # level>0 is the user's own mic opt-in; preset alone
            # never sets it, gate floors still apply downstream).
            from friday.profile.model import AutonomyLevel
            panel.profile.set_level(
                toggle, AutonomyLevel(update.level))
        else:
            panel.profile.set_enabled(toggle, update.enabled)
        try:
            panel.save()
        except Exception as exc:
            # Especially voice: an unpersisted opt-in must not
            # linger in memory and open the mic / persist later
            # by accident.
            panel.profile.toggle_levels = before
            raise HTTPException(
                503, "that switch could not be saved ("
                + _log_swallowed("toggle save", exc)
                + "); it was left as it was")
        view = panel.profile_view()
        if toggle == "voice_listening":
            view["voice_loop"] = panel.sync_voice_loop()
        return view

    @router.post("/preset", dependencies=[Depends(auth)])
    @_profile_mutation
    def set_preset(update: PresetUpdate) -> dict:
        before_preset = panel.profile.autonomy_preset
        before_levels = dict(panel.profile.toggle_levels)
        try:
            panel.profile.apply_preset(update.preset)
        except ValueError as exc:
            raise HTTPException(422, _exc_detail(exc))
        try:
            panel.save()
        except Exception as exc:
            panel.profile.autonomy_preset = before_preset
            panel.profile.toggle_levels = before_levels
            raise HTTPException(
                503, "that preset could not be saved ("
                + _log_swallowed("preset save", exc)
                + "); it was left as it was")
        view = panel.profile_view()
        view["voice_loop"] = panel.sync_voice_loop()
        return view

    @router.get("/chrome-profiles", dependencies=[Depends(auth)])
    def chrome_profiles() -> dict:
        return panel.chrome_profile_view()

    @router.post("/chrome-profile", dependencies=[Depends(auth)])
    @_profile_mutation
    def set_chrome_profile(
            update: ChromeProfileUpdate) -> dict:
        try:
            return panel.set_chrome_profile(
                update.mode,
                update.selection or update.profile_directory,
                explicit_fallback=update.explicit_fallback)
        except ValueError as exc:
            raise HTTPException(422, _exc_detail(exc))
        except OSError as exc:
            raise HTTPException(
                503, "Chrome profile choice could not be saved ("
                + _log_swallowed("chrome profile save", exc)
                + "); the previous choice is unchanged")

    @router.get("/standing-rules", dependencies=[Depends(auth)])
    def standing_rules() -> dict:
        return {"rules": [r.to_dict()
                          for r in panel.profile.standing_rules]}

    @router.delete("/standing-rules/{rule_id}",
                   dependencies=[Depends(auth)])
    @_profile_mutation
    def delete_rule(rule_id: str) -> dict:
        before = list(panel.profile.standing_rules)
        panel.profile.standing_rules = [
            r for r in before if r.id != rule_id]
        if len(panel.profile.standing_rules) == len(before):
            panel.profile.standing_rules = before
            raise HTTPException(404, "no such standing rule")
        try:
            panel.save()
        except Exception as exc:
            # An unpersisted deletion would resurrect on
            # restart while the UI claims it is gone.
            panel.profile.standing_rules = before
            raise HTTPException(
                503, "standing rule could not be deleted ("
                + _log_swallowed("standing rule delete", exc)
                + "); it was left as it was")
        return {"deleted": rule_id[:128]}

    # -- approvals inbox -------------------------------------------------
    @router.get("/approvals", dependencies=[Depends(auth)])
    def list_approvals() -> dict:
        # Pending approvals are never truncated away: each one
        # is a decision the user still owes.
        pending = [a.to_dict()
                   for a in panel._approvals_snapshot()
                   if a.status == "pending"]
        return {"approvals": pending, "total": len(pending),
                "returned": len(pending), "truncated": False}

    @router.post("/approvals", dependencies=[Depends(auth)])
    def create_approval(req: ApprovalCreate) -> dict:
        """Gate-check first: if already allowed, no inbox entry needed."""
        if req.toggle not in TOGGLES:
            raise HTTPException(404, "unknown toggle")
        _blocked = _queue_block_reason(panel)
        if _blocked:
            # A card queued while killed would become
            # decidable after reset for an action requested
            # under the kill: refuse creation, ask again
            # after reset.  A known pause still queues the
            # card pending; only execution is held.
            raise HTTPException(
                409, _blocked + "; approval not created")
        from friday.secrets_text import contains_secret
        if contains_secret(req.action) or \
                contains_secret(req.detail):
            # A secret-bearing card can never survive
            # redacted persistence with its binding intact,
            # and must not echo the secret back.
            raise HTTPException(
                422, "approval action/detail carries a "
                     "secret value; refusing (use the "
                     "credential broker)")
        decision = panel.gate.check(
            req.toggle, req.action, amount=req.amount,
            target=req.detail)
        # Kill landing mid-gate (crazy195): neither an
        # allowed-by-rule verdict nor a fresh card may be
        # handed out for an action requested under the kill.
        _blocked = _queue_block_reason(panel)
        if _blocked:
            raise HTTPException(
                409, _blocked + "; approval not created")
        if decision.allowed and _paused(panel):
            # An allowed verdict is a licence to execute
            # now; under pause that licence must not be
            # handed out.  Needs-approval cards still queue.
            raise HTTPException(
                409, "daemon is paused; not executing, "
                     "approval not created")
        if decision.allowed:
            return {"decision": decision.to_dict(), "approval": None}
        if not decision.needs_approval:
            return {"decision": decision.to_dict(), "approval": None}
        from friday.mechanisms import exact_approval_binding
        approval = Approval(
            uuid.uuid4().hex[:12], req.toggle, req.action,
            req.detail, req.amount,
            binding=exact_approval_binding(
                req.action, req.amount, req.detail,
                toggle=req.toggle))
        approval = panel._add_approval(approval)
        panel.orb_state = OrbState.WAITING
        persisted = panel.persist_inbox()
        result = {"decision": decision.to_dict(),
                  "approval": approval.to_dict(),
                  "persisted": persisted}
        if not persisted:
            result["ok"] = False
            result["detail"] = (
                "approval is held in memory only; saving it "
                "failed (" + getattr(
                    panel, "_inbox_persist_error", "")
                + ") and it would be lost on restart")
        return result

    @router.post("/approvals/{approval_id}/decide",
                 dependencies=[Depends(auth)])
    def decide_approval(approval_id: str,
                              req: ApprovalDecide) -> dict:
        return _decide_approval(panel, ctx, approval_id,
                                req.decision, cap=req.cap)

    # -- credentials: handles only, never values -------------------------
    @router.get("/credentials", dependencies=[Depends(auth)])
    def credential_status() -> dict:
        from friday.signin import SERVICES
        password_handles = [
            h for h in panel.broker.handles()
            if h.kind == "password"]
        # Presence is a keychain read per handle; the poll
        # uses the short-TTL coalesced cache (mutations
        # invalidate).  Handles/lockout/audit stay live.
        presence = panel.credential_presence_many(
            password_handles, prune=True)
        handles = []
        for h in password_handles:
            row = h.to_dict()
            present, error = presence[h.id]
            # None (unknown) stays distinct from False
            # (missing); the typed reason rides along.
            row["present"] = present
            if error:
                row["present_error"] = error
            row["locked_seconds"] = int(panel.broker.locked_seconds(h))
            handles.append(row)
        audit = panel.broker.audit
        return {
            "handles": handles,
            "handles_total": len(handles),
            "audit": [e.to_dict() for e in audit[-50:]],
            "audit_total": len(audit),
            "audit_returned": min(len(audit), 50),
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
    def capabilities() -> dict:
        from friday.self_awareness import capability_registry
        # One wiring snapshot, used for both fields: computing
        # it twice could also disagree with itself mid-request.
        wiring = panel.wiring_status()
        return {"capabilities": capability_registry(
            panel.profile,
            router_providers=panel.router_service.providers_view(),
            surface_attached=panel.operator is not None,
            wiring=wiring),
            "wiring": wiring}

    def _begin_command_progress(text):
        """Create the command's one progress card at intake.

        Progress first, before slot-acquire parse / match /
        memory / routing: the card must exist from the first
        poll, and first observable progress must not wait on
        a full parse (suite43: reminder first_progress
        batch_p95 53ms vs the 50ms budget under shard load,
        because the slot bound full-parsed the command --
        ~6ms isolated for a schedule phrasing -- before the
        card was created in the sync body; every other path
        parsed in <1ms or memo-hit).  Creation is ~0.03ms,
        safe on the event loop.  Returns (progress_id,
        progress_error); a capacity refusal returns "" with
        the reason named, never a fabricated card."""
        progress_id = ""
        progress_error = ""
        try:
            progress_id = panel.progress.create_task(
                text, lane="foreground", kind="operator")
            if not progress_id:
                # Capacity refusal returns "": no card will
                # exist for this command, which the result
                # must say instead of implying one.
                progress_error = (
                    "progress tracker at capacity; no "
                    "progress card for this command")
        except Exception as exc:
            progress_error = _log_swallowed(
                "command progress create", exc)
        if progress_id:
            # Note/wake failures must not discard a card
            # that was created.
            try:
                panel.progress.note(progress_id, "Working on it",
                                    state="planning")
                panel.overlay.wake()
            except Exception as exc:
                progress_error = _log_swallowed(
                    "command progress note", exc)
        return progress_id, progress_error

    @router.post("/command", dependencies=[Depends(auth)])
    async def submit_command(req: CommandSubmit) -> dict:
        text = req.text.strip()
        if not text:
            raise HTTPException(422, "command must not be empty")
        # First observable progress before anything that can
        # be slow (slot parse included); see
        # _begin_command_progress.
        progress_id, progress_error = _begin_command_progress(text)
        # Real command preempts background warmup compiles.
        try:
            from friday.warmup import note_foreground_activity
            note_foreground_activity()
        except Exception as exc:  # noqa: BLE001
            _log_swallowed("warmup foreground note", exc)
        # Bounded by the shared legacy command slots (excess
        # is an honest busy/409, never an unbounded queue);
        # kill/pause control intents bypass the bound.
        slots, acquired = _acquire_command_slot(ctx, panel, text)
        if not acquired:
            # The intake card must not sit in planning for a
            # command that never ran: terminalise it with
            # the same busy reason the caller gets.
            if progress_id:
                try:
                    panel.progress.task_error(
                        progress_id,
                        error="busy: too many commands in "
                              "flight; try again shortly",
                        state="denied")
                except Exception as exc:
                    _log_swallowed(
                        "command progress busy state", exc)
            raise HTTPException(
                409, "busy: too many commands in flight; "
                     "try again shortly")
        try:
            # Threadpool: operator/model work in the sync body
            # must not block the event loop (kill/pause stay
            # reachable).
            from starlette.concurrency import run_in_threadpool
            return await run_in_threadpool(
                _submit_command_sync, req,
                progress_id, progress_error)
        finally:
            _release_command_slot(slots)

    def _finish_command_progress(progress_id, result):
        """Terminal/parked state for the command's one progress
        card on paths that never reach the operator (answer,
        conversational).  Sticky terminal states make this a
        no-op when the operator already finished the card."""
        if not progress_id or not isinstance(result, dict):
            return result
        result.setdefault("progress_id", progress_id)
        # An async panel task owns its card until its executor
        # finishes it; never terminalise it from here.
        task = panel.tasks.get(progress_id)
        if task is not None and task.status in (
                "queued", "running", "waiting_approval"):
            return result
        task_dict = result.get("task")
        if isinstance(task_dict, dict) and \
                task_dict.get("status") in (
                    "queued", "running", "waiting_approval"):
            return result
        try:
            card = panel.progress.get(progress_id)
            if card is None or card.get("state") in (
                    "done", "error", "denied", "killed",
                    "interrupted", "unverified",
                    "waiting_approval", "blocked", "queued"):
                # Queued is a parked state only when a task
                # actually queued; an answered command whose
                # card still says queued was never picked up.
                if not (card and card.get("state") == "queued"
                        and result.get("status") not in (
                            "queued", "waiting_approval")):
                    return result
            status = str(result.get("status") or "")
            if status == "waiting_approval":
                panel.progress.waiting_approval(
                    progress_id,
                    detail=str(result.get("answer") or
                               "Waiting for your approval"))
            elif status == "blocked":
                panel.progress.blocked(
                    progress_id,
                    detail=str(result.get("answer") or
                               "Needs you"))
            elif status in ("denied", "killed"):
                panel.progress.task_error(
                    progress_id,
                    error=str(result.get("answer") or status),
                    state=status)
            elif status == "error":
                panel.progress.task_error(
                    progress_id,
                    error=str(result.get("detail")
                              or result.get("answer")
                              or "command failed"))
            elif status == "queued":
                panel.progress.note(
                    progress_id, panel.surface_status,
                    state="queued")
            elif status in ("error", "failed", "unknown",
                            "no_model", "refused",
                            "chromium_refused", "cancelled",
                            "secret_refused"):
                panel.progress.task_error(
                    progress_id,
                    error=str(result.get("detail")
                              or result.get("answer")
                              or status))
            elif status in ("unverified", "partial",
                            "needs_surface",
                            "captcha_human_lane"):
                panel.progress.task_done(
                    progress_id,
                    detail=str(result.get("answer")
                               or "Done, but not verified"),
                    verified=False)
            elif status in ("done", "ok", "answered", "clarify",
                            "clarify_unknown", "confirm", "paused",
                            "health", "question", "negated_noop",
                            "emergency", "scam_warning",
                            "research", "idle", "pending"):
                panel.progress.task_done(
                    progress_id, detail="Done", verified=True)
            else:
                # Unknown status is not success: never paint
                # an unrecognised outcome verified-done.
                panel.progress.task_error(
                    progress_id,
                    error=str(result.get("detail")
                              or result.get("answer")
                              or "command ended in an unknown "
                                 "state"))
        except Exception as exc:
            # The result stands, but its progress card may
            # be stale; name that instead of a clean pass.
            result["progress_error"] = _log_swallowed(
                "command progress finish", exc)
        return result

    def _run_steps_sync(text, toggle, steps, routine, args,
                        path="fast", progress_id="") -> dict:
        """Gate + execute deterministic/fast steps, with progress.

        Approval-needed creates the linked task (progress shows
        waiting_approval); denied is reported, never executed;
        no surface queues honestly.  Operator failures come back
        as a structured status, never an exception.  The
        progress card is created by the caller at command entry
        and reused here: exactly one card per command, visible
        from the first poll."""
        if not progress_id:
            progress_id = panel.progress.create_task(
                text, lane="foreground", kind="operator")
        decision = panel.gate.check(toggle, f"fast:{text}")
        if not decision.allowed and decision.needs_approval:
            task = _submit_task(panel, ctx, text, toggle=toggle,
                                task_id=progress_id)
            return {"path": path, "routine": routine,
                    "args": args, "task": task.to_dict(),
                    "status": "waiting_approval",
                    "answer": _task_answer(task),
                    "progress_id": task.id}
        if not decision.allowed:
            panel.progress.task_error(
                progress_id, error=decision.reason,
                state="denied")
            return {"path": path, "routine": routine,
                    "args": args, "task": None,
                    "status": "denied",
                    "answer": "Denied by your toggles: "
                              + decision.reason,
                    "detail": decision.reason,
                    "progress_id": progress_id}
        if not steps:
            panel.progress.task_error(
                progress_id, error="no steps to run")
            return {"path": path, "routine": routine,
                    "args": args, "task": None, "status": "error",
                    "answer": "That did not work: no steps",
                    "detail": "no steps",
                    "progress_id": progress_id}
        panel.orb_state = OrbState.ACTING
        if panel.operator is not None:
            lane = _lane_for_steps(panel, steps)
            try:
                result = panel.operator.run(
                    text, toggle, steps, lane=lane,
                    task_id=progress_id,
                    **panel._operator_replan_kw(toggle, steps))
            except Exception as exc:
                # The operator converts surface failures to a
                # failed result itself; this is the belt to that
                # braces so a command never 500s with an empty
                # answer (text20 T02). One error card, terminal.
                _log_swallowed("operator run", exc)
                panel.orb_state = OrbState.ERROR
                detail = _typed_error(exc)
                panel.progress.task_error(
                    progress_id, error=detail)
                return {"path": path, "routine": routine,
                        "args": args, "task": None,
                        "status": "error", "lane": lane,
                        "answer": "That failed: " + detail,
                        "detail": detail,
                        "progress_id": progress_id}
            # Kill landed while the operator finished: killed
            # wins over its done/needs-approval result.
            if _kill_tripped(panel) and result.status != "killed":
                try:
                    result.ok = False
                    result.status = "killed"
                    result.detail = "kill switch tripped"
                except Exception as exc:
                    _log_swallowed(
                        "operator killed conversion", exc)
                try:
                    panel.progress.task_error(
                        progress_id,
                        error="kill switch tripped",
                        state="killed")
                except Exception as exc:
                    _log_swallowed(
                        "operator killed progress", exc)
            panel.orb_state = OrbState.IDLE \
                if result.ok is True else OrbState.ERROR
            if result.ok is True:
                answer = (result.steps[-1].evidence
                          if result.steps and
                          result.steps[-1].evidence else "Done.")
            elif result.status == "needs_approval":
                answer = ("That needs your approval first: "
                          + (result.detail or text))
            else:
                answer = ("That did not work: "
                          + (result.detail or result.status))
            return {"path": path, "routine": routine,
                    "args": args, "task": None,
                    "status": result.status, "lane": lane,
                    "answer": answer,
                    "detail": result.detail,
                    "progress_id": result.task_id,
                    "operator": result.to_dict()}
        panel.progress.note(progress_id, panel.surface_status,
                            state="queued")
        return {"path": path, "routine": routine,
                "args": args, "task": None,
                "status": "queued",
                "answer": "Queued: " + panel.surface_status,
                "detail": panel.surface_status,
                "progress_id": progress_id}

    def _submit_command_sync(req: CommandSubmit,
                             progress_id=None,
                             progress_error="") -> dict:
        text = req.text.strip()
        if not text:
            raise HTTPException(422, "command must not be empty")
        # The route created the one progress card at intake,
        # before the slot-acquire parse (suite43); every path
        # reuses it.  progress_id=None means no intake card
        # was attempted (direct callers): create it here,
        # still before parse/match/memory/routing.
        if progress_id is None:
            progress_id, progress_error = \
                _begin_command_progress(text)
        try:
            result = _submit_command_inner(text, progress_id)
            result = _finish_command_progress(progress_id, result)
            if progress_error and isinstance(result, dict):
                result.setdefault("progress_error",
                                  progress_error)
            return result
        except HTTPException as exc:
            if progress_id:
                try:
                    panel.progress.task_error(
                        progress_id,
                        error=str(exc.detail or exc.status_code),
                        state="denied"
                        if exc.status_code in (403, 409)
                        else "error")
                except Exception as progress_exc:
                    _log_swallowed(
                        "command progress error state",
                        progress_exc)
            raise
        except Exception as exc:
            # Never a bare 500 with no progress: log the
            # typed failure (never the command text, which
            # may carry a secret), terminal-error the
            # progress task, and return the failure in the
            # same shape as an operator failure.
            _log_swallowed("panel command", exc)
            cleanup_error = progress_error
            try:
                if not progress_id:
                    progress_id = panel.progress.create_task(
                        text, lane="foreground", kind="operator")
                if progress_id:
                    panel.progress.task_error(
                        progress_id, error=_typed_error(exc))
                panel.cursor.hide(phase="error")
            except Exception as cleanup_exc:
                cleanup_error = _log_swallowed(
                    "command error cleanup", cleanup_exc)
            panel.orb_state = OrbState.ERROR
            result = {"path": "error", "mode": "act",
                      "routine": "", "args": {}, "task": None,
                      "status": "error",
                      "detail": _typed_error(exc),
                      "progress_id": progress_id}
            if cleanup_error:
                result["progress_error"] = cleanup_error
            return result

    def _submit_command_inner(text: str,
                              progress_id: str = "") -> dict:
        # Secret values never enter parse/memory/queue/model
        # lanes from the panel, and are never echoed back in an
        # answer ("mera password hunter2 hai" used to return
        # verbatim inside a memory_ask reply).  Benign mentions
        # ("password field") are not secret values and pass.
        # A secret+benign compound still does its benign part:
        # only the secret-free benign clauses re-enter routing,
        # aggregated to partial with the secret part refused
        # (suite24 B, same splitter as the conversation lane).
        from friday.secrets_text import contains_secret as _has_secret
        if _has_secret(text):
            from friday.conversation.engine import (
                apply_secret_compound_refusal,
                split_secret_compound)
            _benign = split_secret_compound(text)
            if _benign is not None:
                _result = _submit_command_inner(
                    _benign, progress_id)
                _result = apply_secret_compound_refusal(
                    _result)
                _result.setdefault("progress_id",
                                   progress_id)
                return _result
            return {"path": "answer", "mode": "answer",
                    "intent": "secret_refused", "routine": "",
                    "args": {}, "task": None, "status": "denied",
                    "secret_refused": True,
                    "answer": "Password chat mein mat bhejo. "
                    "Ye secret lagta hai, isliye main use "
                              "repeat, store ya queue nahi karunga. "
                              "Password chat mein mat bhejo; "
                              "passwords/codes credential broker "
                              "(the Credentials & sign-in section) mein rakho; "
                              "wahan se main bina dekhe use kar "
                              "sakta hun.",
                    "progress_id": progress_id}
        # Over-limit paste (prod-e2e-d): API admits 20000
        # chars but the conversation lane refuses >4000
        # whole; full-parsing first cost 0.5-1.3s before
        # that refusal.  The desktop matcher truncates
        # internally and is fast, so only a real desktop
        # routine (long type-this) falls through to the
        # full path; everything else refuses here with the
        # same shape the conversation lane returns.  The
        # secret scan above already ran, so no secret is
        # echoed, stored or queued by this refusal.
        if isinstance(text, str) and len(text.strip()) > 4000:
            from friday.human.desktop_routines import (
                match_desktop_command as _match_desktop,
                preferred_apps_from_settings as _pref_apps)
            if _match_desktop(
                    text,
                    preferred_apps=_pref_apps(
                        panel.profile.settings or {})) is None:
                return {"path": "answer", "mode": "answer",
                        "intent": "answer", "routine": "",
                        "args": {}, "task": None,
                        "status": "refused",
                        "answer": "Message too long (4000 "
                                  "char limit). Chhota "
                                  "karke bhejo.",
                        "progress_id": progress_id}
        from friday.conversation.parser import parse as _parse_cmd
        # Profile zone, matching the slot parse and the
        # engine's parse of the same text: one memoised
        # parse per command, not three (run50-fix-a).
        _parsed = _parse_cmd(text, tz=_panel_parse_tz(panel))
        # Deterministic desktop/media/app routines run before
        # conversational routing: "pause music" is an action,
        # not a clarify-unknown, and "Open Spotify and play ..."
        # is a compound routine, not an app with that whole name.
        # Anchored patterns + negation exclusion in the matcher
        # keep "don't open spotify" conversational.
        from friday.human.desktop_routines import (
            match_desktop_command,
            preferred_apps_from_settings)
        _desktop = None
        _compound_control = _compound_control_clause(text)
        if _parsed.intent in ("pause", "resume", "kill",
                              "kill_reset", "status") or \
                _compound_control:
            # Panel control is not media transport
            # (crazy210): "jarvis pause kar do" demanded a
            # media approval instead of pausing JARVIS.
            _desktop = None
        elif not _parsed.consequential and not _parsed.needs:
            _desktop = match_desktop_command(
                text,
                preferred_apps=preferred_apps_from_settings(
                    panel.profile.settings or {}))
        if _desktop is not None:
            if _kill_blocked(panel):
                raise HTTPException(
                    409, "kill switch is tripped; reset it to "
                         "continue")
            if _paused(panel) or _paused_unknown(panel):
                return panel.conversation.handle(
                    text, session="chat", source="chat",
                    progress_id=progress_id)
            from friday.secrets_text import redact as _redact_cmd
            try:
                panel.memory.add_event(
                    f"Command: {_redact_cmd(text)}",
                    kind="command", source="user")
            except Exception as exc:
                # Bookkeeping never blocks the action, but a
                # missing audit event is logged, not erased.
                _log_swallowed("command event log", exc)
            _note = panel.conversation.supersede_pending(
                "chat", text)
            _result = _run_steps_sync(
                text, _desktop.toggle, list(_desktop.steps),
                _desktop.routine, _desktop.args, path="desktop",
                progress_id=progress_id)
            if _note:
                _result = dict(_result)
                _result["answer"] = _note + str(
                    _result.get("answer") or "")
                _result["pending_cancelled"] = True
            return _result
        # Answer intents (negation, gibberish, identity, clarify)
        # must never fall through to the operator queue.
        _conversational = _parsed.intent != "operator_task" \
            or _parsed.consequential or bool(_parsed.needs) \
            or _compound_control
        # Crazy338: a read-only settings-state read
        # (battery/volume/wifi/storage status) stays
        # responsive behind pause and kill -- the frozen
        # gate holds work, never a read. It still flows
        # through the same approval/operator lane as
        # unpaused; executing anything consequential
        # remains gated there and at decide time.
        _state_read = (
            _parsed.intent == "operator_task"
            and not _parsed.consequential
            and not _parsed.needs
            and _parsed.slots.get("state_read") is True)
        if _kill_tripped(panel) and not _conversational \
                and not _state_read:
            raise HTTPException(
                409, "kill switch is tripped; reset it to continue")
        if _conversational:
            result = panel.conversation.handle(
                text, session="chat", source="chat",
                progress_id=progress_id)
            if result.get("status") == "killed" and \
                    _parsed.intent not in (
                        "kill", "kill_reset", "status", "pause",
                        "resume"):
                raise HTTPException(
                    409, "kill switch is tripped; reset it to "
                         "continue")
            return result
        if _paused(panel) and _parsed.intent == "operator_task" \
                and not _state_read:
            return panel.conversation.handle(
                text, session="chat", source="chat",
                progress_id=progress_id)
        from friday.self_awareness import decide
        decision = decide(
            text, profile=panel.profile, memory=panel.memory,
            router_providers=panel.router_service.providers_view(),
            surface_attached=panel.operator is not None)
        from friday.secrets_text import redact as _redact_cmd
        try:
            panel.memory.add_event(
                f"Command: {_redact_cmd(text)}",
                kind="command", source="user")
        except Exception as exc:
            _log_swallowed("command event log", exc)
        if decision.mode == "answer":
            panel.orb_state = OrbState.IDLE
            answer = decision.answer
            if not answer:
                answer = panel.handle_command_text(text)["answer"]
            return {"path": "answer", "mode": "answer",
                    "intent": decision.intent, "answer": answer,
                    "routine": "", "args": {}, "task": None}
        # Operator/fast submission bypasses conversation.handle:
        # supersede any pending confirm explicitly (fix87).
        _note = panel.conversation.supersede_pending("chat", text)
        fast = panel.fastpath.route(text)
        if fast.handled:
            from friday.human.fast_steps import handler_for, steps_for
            answer = handler_for(fast.routine)
            if answer:
                return {"path": "answer",
                        "answer": _note + answer,
                        "pending_cancelled": bool(_note),
                        "routine": fast.routine, "args": fast.args,
                        "task": None}
            mapped = steps_for(fast.routine, fast.args)
            if mapped is None:
                task = _submit_task(panel, ctx, text,
                                    task_id=progress_id)
                return {"path": "operator", "routine": fast.routine,
                        "args": fast.args, "task": task.to_dict(),
                        "answer": _note + _task_answer(task),
                        "pending_cancelled": bool(_note),
                        "progress_id": task.id,
                        "detail": "routine falls through to "
                                  "planner; no fake success"}
            toggle, steps = mapped
            _result = _run_steps_sync(
                text, toggle, steps, fast.routine, fast.args,
                progress_id=progress_id)
            if _note:
                _result = dict(_result)
                _result["answer"] = _note + str(
                    _result.get("answer") or "")
                _result["pending_cancelled"] = True
            return _result
        task = _submit_task(panel, ctx, text,
                            task_id=progress_id)
        return {"path": "operator", "mode": "act", "routine": "",
                "args": {}, "task": task.to_dict(),
                "answer": _note + _task_answer(task),
                "pending_cancelled": bool(_note),
                "progress_id": task.id}

    @router.post("/tasks", dependencies=[Depends(auth)])
    def submit_task(req: CommandSubmit) -> dict:
        if _kill_blocked(panel):
            raise HTTPException(409, "kill switch is tripped")
        if not req.text.strip():
            raise HTTPException(422, "task must not be empty")
        return {"task": _submit_task(
            panel, ctx, req.text.strip()).to_dict()}

    @router.get("/tasks", dependencies=[Depends(auth)])
    def list_tasks(request: Request,
                   terminal_limit: int = _TASKS_TERMINAL_LIMIT):
        # Polled every ~5s: active tasks are never truncated
        # away, terminal history is bounded to the newest
        # `terminal_limit` (inbox keeps 200), with totals so
        # the UI can show "X of Y".  Full result/evidence for
        # any single task stays on GET /tasks/{id}.
        limit = max(0, min(int(terminal_limit), 200))
        snapshot = panel._tasks_snapshot()
        active = [t for t in snapshot
                  if t.status in _ACTIVE_TASK_STATUSES]
        terminal = sorted(
            (t for t in snapshot
             if t.status not in _ACTIVE_TASK_STATUSES),
            key=lambda t: _finite_number(t.created_at,
                                         default=0.0) or 0.0,
            reverse=True)
        shown = sorted(active + terminal[:limit],
                       key=lambda t: _finite_number(t.created_at,
                                         default=0.0) or 0.0)
        return _conditional_json(request, {
            "tasks": [t.to_dict() for t in shown],
            "total": len(snapshot), "returned": len(shown),
            "active_total": len(active),
            "terminal_total": len(terminal),
            "truncated": len(shown) < len(snapshot)})

    @router.get("/tasks/{task_id}", dependencies=[Depends(auth)])
    def task_status(task_id: str) -> dict:
        task = panel.tasks.get(task_id)
        if task is None:
            raise HTTPException(404, "no such task")
        return {"task": task.to_dict()}

    # -- human operator (slice 3) ---------------------------------------
    @router.post("/operator/run", dependencies=[Depends(auth)])
    # Heavy routes are plain def: FastAPI runs them in the
    # threadpool, so operator/model/network work never blocks
    # the event loop (kill/pause/health stay reachable).
    def operator_run(req: OperatorRun) -> dict:
        if _kill_blocked(panel):
            raise HTTPException(409, "kill switch is tripped")
        if not req.goal.strip():
            raise HTTPException(422, "goal must not be empty")
        if req.toggle not in TOGGLES:
            raise HTTPException(404, "unknown toggle")
        if panel.operator is None:
            task = _submit_task(panel, ctx, req.goal)
            return {"status": "queued", "task": task.to_dict(),
                    "detail": "no surface attached on this machine yet"}
        if req.steps is not None and not req.steps:
            raise HTTPException(
                422, "steps must not be empty; omit steps to "
                     "let the planner plan")
        steps = ([RoutineStep(s.action, s.target, s.text, s.expect)
                  for s in req.steps] if req.steps else None)
        if steps is None:
            # "Omit steps to let the planner plan" must actually
            # plan: deterministic layers first (no model needed
            # for everyday goals), repair-replan as the tail.
            # A plan that escalates past the requested toggle
            # is refused, never run under the lower toggle.
            from friday.brain.planner import TOGGLE_RANK
            plan = panel.planner.plan_sync(req.goal.strip())
            if plan.steps and TOGGLE_RANK.get(
                    plan.toggle, 0) > TOGGLE_RANK.get(
                        req.toggle, 0):
                return {"status": "denied",
                        "detail": (
                            f"planned work needs the "
                            f"{plan.toggle} toggle, not "
                            f"{req.toggle}; nothing executed"),
                        "progress": panel.progress.snapshot()}
            steps = list(plan.steps) or None
        result = run_operator(
            panel.operator, req.goal.strip(), req.toggle, steps,
            lane=_lane_for_steps(panel, steps) if steps
            else "foreground",
            **panel._operator_replan_kw(req.toggle, steps))
        return {"status": result.status, "operator": result.to_dict(),
                "progress": panel.progress.snapshot()}

    @router.get("/routines", dependencies=[Depends(auth)])
    def list_routines() -> dict:
        return {"routines": [r.to_dict() for r in panel.routines.list()]}

    @router.post("/kill", dependencies=[Depends(auth)])
    async def kill_switch() -> dict:
        # Canonical kill (friday.kill_control), shared with
        # daemon/conversation/control-file routes.  Trip
        # synchronously on the event loop first: the kill is
        # effective even if cleanup (ledger IO, cursor, voice
        # stop) is slow or the threadpool is saturated with
        # blocked routes.  Cleanup itself is blocking sync
        # work, so it runs in the threadpool under a timeout;
        # health/kill-reset stay responsive throughout.
        from friday.kill_control import begin_kill, finish_kill
        verdict = begin_kill(panel)
        _trip_refused = not verdict["tripped"]
        _trip_detail = verdict["detail"]

        import asyncio as _asyncio
        from starlette.concurrency import run_in_threadpool
        try:
            verdict = await _asyncio.wait_for(
                run_in_threadpool(finish_kill, panel, verdict),
                timeout=5.0)
        except _asyncio.TimeoutError:
            if _trip_refused:
                raise HTTPException(
                    503, "kill switch did not trip; cleanup "
                         "still pending, state unknown")
            panel._send_toast_async(
                "JARVIS killed",
                "Kill switch tripped; background work "
                "stopped.", urgent=True)
            return {"killed": True, "cleanup_pending": True,
                    **({"durable": False,
                        "detail": _trip_detail}
                       if _trip_detail else {})}
        if _trip_refused:
            # Cleanup ran, but a switch that refused/no-oped
            # is not a killed panel: governed work may still
            # run and the response must say so.
            raise HTTPException(
                503, "kill switch did not trip; tasks were "
                     "cleaned up but state is unknown")
        # Urgent confirmation: shown even though the kill
        # now holds every non-urgent toast (toggle still
        # governs). Async, never delays the kill response.
        panel._send_toast_async(
            "JARVIS killed",
            "Kill switch tripped; background work stopped.",
            urgent=True)
        result = {"killed": True}
        if _trip_detail:
            result["durable"] = False
            result["detail"] = _trip_detail
        errors = verdict.get("cleanup_errors") or []
        if errors:
            result["cleanup_errors"] = errors
        return result

    @router.post("/kill/reset", dependencies=[Depends(auth)])
    async def kill_reset() -> dict:
        # Canonical reset: explicit-failure return or a switch
        # still tripped/unknown afterwards is not a reset (no
        # idle orb, no killed=false claim).  Auth unchanged.
        from friday.kill_control import reset_kill
        if not reset_kill(panel)["reset"]:
            raise HTTPException(
                409, "kill switch did not reset; still "
                     "tripped or state unknown")
        # Held toasts surface now unless pause/quiet still
        # holds them (the lane decides, exactly once).
        panel._flush_deferred_toasts_async()
        return {"killed": False}

    @router.get("/orb", dependencies=[Depends(auth)])
    def get_orb(request: Request):
        # Computed fresh (kill/orb state immediate); ETag only
        # saves re-sending an unchanged body.
        return _conditional_json(request, {
            "state": _orb_aggregate(panel),
            "foreground_state": _foreground_orb_state(panel),
            "always_visible": _setting_bool(
                panel.profile.settings or {},
                "ui.orb_always_visible", default=True),
            # Shell settings the Tauri panel syncs from here:
            # autostart + update check are opt-in Settings,
            # not env vars the user cannot see. Corrupt values
            # read as off (never consent).
            "shell": {
                "autostart": _setting_bool(
                    panel.profile.settings or {},
                    "shell.autostart", default=False),
                "update_check": _setting_bool(
                    panel.profile.settings or {},
                    "shell.update_check", default=False)},
            "voice": panel.voice.status(),
            "presence": panel.presence_view(),
            "daemon": panel.daemon.orb_status()})

    @router.post("/orb", dependencies=[Depends(auth)])
    def set_orb(update: OrbUpdate) -> dict:
        try:
            state = OrbState(update.state)
        except ValueError:
            raise HTTPException(422, "unknown orb state")
        if state is OrbState.LISTENING and \
                getattr(panel.voice, "enabled", False) is not True:
            # The avatar must never claim a live mic while
            # voice listening is off; the voice pipeline
            # itself sets listening when it really listens.
            raise HTTPException(
                409, "voice listening is off; the orb cannot "
                     "claim to be listening")
        panel.orb_state = state
        return {"state": _orb_aggregate(panel),
                "foreground_state": _foreground_orb_state(panel)}


    # -- virtual cursor + task progress overlay -------------------------
    # Plain def (threadpool), not async: progress/overlay polls
    # must answer while the event loop is busy, or first
    # progress/cursor evidence is starved by unrelated work.
    @router.get("/progress", dependencies=[Depends(auth)])
    def get_progress(request: Request):
        # Snapshot computed fresh every poll; when idle it is
        # byte-identical, so revalidation saves the whole body
        # at the 1.2s poll cadence.
        return _conditional_json(request, panel.progress.snapshot())

    @router.get("/progress/events", dependencies=[Depends(auth)])
    def get_progress_events(since: int = 0) -> dict:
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
            _span = _finite_number(max_seconds, default=25.0,
                                   lo=0.1, hi=120.0)
            deadline = time.time() + _span
            yield "event: snapshot\ndata: " + _json.dumps(
                panel.progress.snapshot()) + "\n\n"
            # Event-driven tail (speed round): a tracker
            # listener wakes the stream the instant an event
            # lands; idle streams heartbeat every 10s instead
            # of polling events_since + heartbeating every
            # 0.5s.  Listener cap reached -> old 0.5s poll.
            _loop = _asyncio.get_running_loop()
            _wake = _asyncio.Event()

            def _on_event(_event):
                _loop.call_soon_threadsafe(_wake.set)

            _listening = panel.progress.add_listener(
                _on_event) is True
            _last_heartbeat = time.time()
            # The first replay batch is unconditional
            # (run35): max_seconds bounds the live tail, not
            # the replay the client reconnected for.  A slow
            # snapshot/consumer under load could otherwise
            # consume the whole span before the loop's first
            # deadline check and silently drop every replay
            # event (reconnect seqs [1, 2] vs []).  After
            # that first batch the deadline governs as
            # before, including breaking out of a batch
            # that finished past it.
            _first_batch = True
            try:
                while _first_batch or time.time() < deadline:
                    _first_batch = False
                    _wake.clear()
                    batch = panel.progress.events_since(
                        cursor_seq)
                    for event in batch["events"]:
                        cursor_seq = event["seq"]
                        yield "data: " + _json.dumps(
                            event) + "\n\n"
                    if batch["gap"]:
                        yield ("event: snapshot\ndata: "
                               + _json.dumps(
                                   panel.progress.snapshot())
                               + "\n\n")
                        if not batch["events"]:
                            # Cursor ahead of latest (daemon
                            # restart reset seq): without
                            # resetting, every poll gaps again
                            # (snapshot spam) and live events
                            # below the stale cursor never
                            # arrive.
                            cursor_seq = batch["latest_seq"]
                    if batch["events"] or batch["gap"]:
                        continue
                    _remaining = deadline - time.time()
                    if _remaining <= 0:
                        break
                    try:
                        await _asyncio.wait_for(
                            _wake.wait(),
                            timeout=min(
                                _remaining,
                                10.0 if _listening else 0.5))
                    except _asyncio.TimeoutError:
                        if time.time() - _last_heartbeat >= 10.0:
                            _last_heartbeat = time.time()
                            yield ": heartbeat\n\n"
            finally:
                if _listening:
                    panel.progress.remove_listener(_on_event)

        return StreamingResponse(
            gen(), media_type="text/event-stream",
            headers={"Cache-Control": "no-store",
                     "X-Accel-Buffering": "no"})

    @router.get("/progress/{task_id}", dependencies=[Depends(auth)])
    def get_progress_task(task_id: str) -> dict:
        task = panel.progress.get(task_id)
        if task is None:
            raise HTTPException(404, "no such progress task")
        return {"task": task}

    @router.post("/progress/{task_id}/cancel",
                 dependencies=[Depends(auth)])
    async def cancel_progress_task(task_id: str) -> dict:
        if panel.progress.get(task_id) is None:
            raise HTTPException(404, "no such progress task")
        ok = panel.progress.request_cancel(task_id) is True
        return {"cancel_requested": ok,
                "task": panel.progress.get(task_id)}

    @router.post("/progress/{task_id}/pause",
                 dependencies=[Depends(auth)])
    async def pause_progress_task(task_id: str) -> dict:
        if panel.progress.get(task_id) is None:
            raise HTTPException(404, "no such progress task")
        ok = panel.progress.request_pause(task_id) is True
        return {"pause_requested": ok,
                "task": panel.progress.get(task_id)}

    @router.post("/progress/{task_id}/resume",
                 dependencies=[Depends(auth)])
    async def resume_progress_task(task_id: str) -> dict:
        _blocked = _execution_block_reason(panel)
        if _blocked:
            raise HTTPException(409, _blocked)
        if _paused(panel):
            # Global pause outranks a per-task resume: the
            # card must not flip back to "running" while
            # every lane is held. Resume the daemon first.
            raise HTTPException(
                409, "paused; resume JARVIS before resuming "
                     "individual tasks")
        if panel.progress.get(task_id) is None:
            raise HTTPException(404, "no such progress task")
        ok = panel.progress.request_resume(task_id) is True
        return {"resumed": ok, "task": panel.progress.get(task_id)}

    @router.get("/overlay", dependencies=[Depends(auth)])
    def get_overlay() -> dict:
        return {"cursor": panel.cursor.status(),
                "service": panel.overlay.status(),
                "progress": panel.progress.snapshot()}

    @router.put("/overlay/settings", dependencies=[Depends(auth)])
    @_profile_mutation
    def put_overlay_settings(
            update: OverlaySettingsUpdate) -> dict:
        from friday.overlay import OverlaySettings
        before_cursor = panel.cursor.settings
        before_settings = panel.profile.settings
        merged = dict(before_cursor.to_dict())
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
        except Exception as exc:
            # Roll live + profile back: unpersisted settings
            # must not drive the cursor until a restart
            # silently reverts them.
            panel.cursor.settings = before_cursor
            panel.profile.settings = before_settings
            panel.overlay.wake()
            raise HTTPException(
                503, "overlay settings could not be saved ("
                + _log_swallowed("overlay settings save", exc)
                + "); they were left as they were, so "
                  "nothing would revert on restart")
        panel.overlay.wake()
        return {"settings": panel.cursor.settings.to_dict(),
                "persisted": True}

    @router.post("/overlay/demo", dependencies=[Depends(auth)])
    def overlay_demo() -> dict:
        """Safe visual demo: cursor travels to labelled points on
        the primary monitor and pulses.  Clicks nothing, types
        nothing, touches no surface."""
        _blocked = _execution_block_reason(panel)
        if _blocked:
            raise HTTPException(409, _blocked)
        task_id = _run_overlay_demo(panel)
        return {"task_id": task_id,
                "detail": "demo running: pointing only, "
                          "no clicks or typing"}

    # -- brain: planner, scheduler, memory (slice 4) ---------------------
    @router.post("/brain/plan", dependencies=[Depends(auth)])
    def brain_plan(req: CommandSubmit) -> dict:
        _blocked = _execution_block_reason(panel)
        if _blocked:
            raise HTTPException(409, _blocked)
        context = panel.recall_context(req.text)
        plan = panel.planner.plan_sync(req.text,
                                       memory_context=context)
        return {"plan": plan.to_dict()}

    @router.get("/brain/quota", dependencies=[Depends(auth)])
    def brain_quota() -> dict:
        return {"quota": panel.quota.view(
            slots_from_profile(panel.profile))}

    # -- windows-native layer (slice 5) ----------------------------------
    @router.get("/windows/health", dependencies=[Depends(auth)])
    def windows_health() -> dict:
        from friday.windows import CapabilityRegistry
        return {"windows": CapabilityRegistry().report()}

    @router.post("/windows/route", dependencies=[Depends(auth)])
    def windows_route(req: CommandSubmit) -> dict:
        _blocked = _execution_block_reason(panel)
        if _blocked:
            raise HTTPException(409, _blocked)
        decision = panel.windows_operator.planner.route(req.text)
        if decision is None:
            task = _submit_task(panel, ctx, req.text)
            return {"route": None, "task": task.to_dict(),
                    "detail": "no matrix entry; planner task"}
        if decision.route in ("denied", "ask", "human_lane"):
            return {"route": decision.to_dict(),
                    "executed": False, "detail": decision.reason}
        attempts = _windows_attempts(panel, req.text, decision)
        foreground_before = None
        foreground_probe_error = ""
        try:
            from friday.windows.win32 import Win32Adapter
            foreground_before = Win32Adapter().foreground_hwnd()
        except Exception as exc:
            # The operator fail-closes to "disturbance
            # unverified" without a snapshot; keep the
            # typed reason visible alongside that verdict.
            foreground_before = None
            foreground_probe_error = _typed_error(exc)

        def foreground_after():
            from friday.windows.win32 import Win32Adapter
            return Win32Adapter().foreground_hwnd()
        _snap_before = panel.focus_guard.snapshot()
        cursor_before = (_snap_before.cursor
                         if _snap_before is not None else None)

        def cursor_after():
            snap = panel.focus_guard.snapshot()
            if snap is None:
                raise RuntimeError("cursor snapshot unknown")
            return snap.cursor
        result = panel.windows_operator.run(
            req.text, attempts,
            foreground_before=foreground_before,
            foreground_after=foreground_after
            if foreground_before is not None else None,
            cursor_before=cursor_before,
            cursor_after=cursor_after
            if cursor_before is not None else None)
        response = {"route": decision.to_dict(),
                    # Attempted is not executed-successfully:
                    # a failed result must not read as done.
                    "executed": getattr(result, "ok", False) is True,
                    "attempted": True,
                    "result": result.to_dict()}
        if foreground_probe_error:
            response["foreground_probe_error"] = \
                foreground_probe_error
        return response

    # -- model router (slice 6) --------------------------------------
    @router.get("/router/providers", dependencies=[Depends(auth)])
    def router_providers() -> dict:
        return {"providers": panel.router_service.providers_view()}

    @router.post("/router/providers/{provider_id}/key",
                 dependencies=[Depends(auth)])
    def router_store_key(provider_id: str,
                               req: ProviderKeySubmit) -> dict:
        from friday.profile.credentials import (
            CredentialBackendUnavailable)
        if not isinstance(req.api_key, str):
            raise HTTPException(
                422, "paste the key as text, then press Save")
        try:
            status = panel.router_service.store_key(
                provider_id, req.api_key)
        except KeyError:
            raise HTTPException(404, "unknown provider")
        except CredentialBackendUnavailable as exc:
            raise HTTPException(503, _exc_detail(exc))
        except ValueError as exc:
            from friday.router.vault import KeyInputError
            if isinstance(exc, KeyInputError):
                raise HTTPException(422, _exc_detail(exc))
            raise HTTPException(422, _exc_detail(
                exc, include_message=False))
        panel.invalidate_credential_presence()
        return {"key": status}   # status only, never the value

    @router.post("/router/providers/{provider_id}/test",
                 dependencies=[Depends(auth)])
    def router_test_key(provider_id: str) -> dict:
        _blocked = _execution_block_reason(panel)
        if _blocked:
            raise HTTPException(409, _blocked)
        from friday.profile.credentials import (
            CredentialBackendUnavailable)
        try:
            return {"key": panel.router_service.test_key(provider_id)}
        except KeyError:
            raise HTTPException(404, "unknown provider")
        except CredentialBackendUnavailable as exc:
            raise HTTPException(503, _exc_detail(exc))

    @router.delete("/router/providers/{provider_id}/key",
                   dependencies=[Depends(auth)])
    def router_delete_key(provider_id: str) -> dict:
        from friday.profile.credentials import (
            CredentialBackendUnavailable)
        try:
            result = panel.router_service.delete_key(provider_id)
            panel.invalidate_credential_presence()
            return result
        except KeyError:
            raise HTTPException(404, "unknown provider")
        except CredentialBackendUnavailable as exc:
            raise HTTPException(503, _exc_detail(exc))

    @router.get("/router/models", dependencies=[Depends(auth)])
    def router_models() -> dict:
        return {"models": panel.router_service.models_view()}

    @router.post("/router/explain", dependencies=[Depends(auth)])
    def router_explain(req: RouterExplain) -> dict:
        try:
            return {"decision": panel.router_service.explain(
                role=req.role, sensitivity=req.sensitivity,
                command=req.command, routine=req.routine,
                est_context_tokens=req.est_context_tokens,
                needs_tools=req.needs_tools,
                modalities=req.modalities)}
        except ValueError as exc:
            raise HTTPException(422, _exc_detail(exc))

    @router.get("/router/lifecycle", dependencies=[Depends(auth)])
    def router_lifecycle() -> dict:
        _presence, _snapshot = panel._presence_sample()
        return {"lifecycle": panel.router_service.lifecycle_view(),
                "buddy": panel.router_service.buddy_view(
                    presence=_presence),
                "presence": panel.presence_view()}

    @router.get("/jobs", dependencies=[Depends(auth)])
    def list_jobs(terminal_limit: int = 50) -> dict:
        # Active jobs never truncated (cancellable); terminal
        # history bounded in SQL with totals ("X of Y").
        page = panel.scheduler.list_bounded(
            terminal_limit=terminal_limit)
        return {"jobs": [j.to_dict() for j in page["jobs"]],
                "total": page["total"],
                "returned": page["returned"],
                "active_total": page["active_total"],
                "terminal_total": page["terminal_total"],
                "truncated": page["truncated"]}

    @router.post("/jobs", dependencies=[Depends(auth)])
    def create_job(req: JobCreate) -> dict:
        try:
            job = panel.scheduler.create(Job(
                goal=req.goal, toggle=req.toggle, kind=req.kind,
                run_at=req.run_at,
                interval_seconds=req.interval_seconds,
                daily_time=req.daily_time, watch_path=req.watch_path,
                missed_policy=req.missed_policy, weekday=req.weekday,
                month_day=req.month_day, month=req.month,
                tz_name=req.tz_name, ends_at=req.ends_at,
                max_runs=req.max_runs))
        except ValueError as exc:
            raise HTTPException(422, _exc_detail(exc))
        return {"job": job.to_dict()}

    @router.put("/jobs/{job_id}", dependencies=[Depends(auth)])
    @router.patch("/jobs/{job_id}", dependencies=[Depends(auth)])
    def update_job(job_id: str, req: JobUpdate) -> dict:
        try:
            job = panel.scheduler.update(
                job_id, **req.model_dump(exclude_none=True))
        except ValueError as exc:
            raise HTTPException(422, _exc_detail(exc))
        if job is None:
            raise HTTPException(404, "no such active job")
        return {"job": job.to_dict()}

    @router.delete("/jobs/{job_id}", dependencies=[Depends(auth)])
    def cancel_job(job_id: str) -> dict:
        if panel.scheduler.cancel(job_id) is not True:
            raise HTTPException(404, "no such active job")
        return {"cancelled": job_id}

    @router.post("/jobs/run-due", dependencies=[Depends(auth)])
    async def run_due_jobs() -> dict:
        def _run_due_sync() -> dict:
            # Governance reads too (run17): the kill marker
            # stat on the event loop is synchronous filesystem
            # work before the offload, and health queued
            # behind it on a loaded Windows box.  Checking in
            # the threadpool is also closer to execution.
            _blocked = _execution_block_reason(panel)
            if _paused(panel) or _blocked:
                return {"results": [], "detail":
                        _blocked or
                        "paused/killed: scheduled work held"}
            return {"results": panel.scheduler.run_due()}

        # Job runners do real (blocking) work; never on the
        # event loop, or health/panel stall behind one job.
        from starlette.concurrency import run_in_threadpool
        return await run_in_threadpool(_run_due_sync)

    @router.get("/notifications", dependencies=[Depends(auth)])
    def list_notifications(limit: int = 50) -> dict:
        page = panel.scheduler.notifications_page(limit=limit)
        return {"notifications": page["notifications"],
                "total": page["total"],
                "unread_total": page["unread_total"],
                "returned": page["returned"],
                "truncated": page["truncated"]}

    @router.post("/notifications/{ref}/read",
                 dependencies=[Depends(auth)])
    def read_notification(ref: str) -> dict:
        if panel.scheduler.mark_read(ref) is not True:
            raise HTTPException(404, "no such notification")
        return {"read": ref}

    @router.get("/memory", dependencies=[Depends(auth)])
    def memory_view(q: str = "", kind: str = "fact") -> dict:
        if len(q) > 2000 or len(kind) > 32:
            raise HTTPException(422, "memory query too long")
        # Already bounded underneath (search 20, list 100);
        # surface returned/total so truncation is visible,
        # never mistaken for "that is all there is".
        if q:
            # Fetch one past the page so truncation is exact,
            # not guessed from a full page.
            found = panel.memory.search(q, limit=21)
            found = found if isinstance(found, list) else []
            results = found[:20]
            return {"results": results,
                    "returned": len(results),
                    "truncated": len(found) > len(results),
                    "counts": panel.memory.counts()}
        if kind not in ("fact", "event", "preference"):
            raise HTTPException(422, "unknown memory kind")
        items = panel.memory.list_items(kind)
        counts = panel.memory.counts()
        total = counts.get(kind, len(items))
        return {"items": items, "counts": counts,
                "total": total, "returned": len(items),
                "truncated": len(items) < total}

    @router.post("/memory", dependencies=[Depends(auth)])
    def memory_add(req: MemoryCreate) -> dict:
        if not req.text.strip():
            raise HTTPException(422, "memory text must not be empty")
        from friday.secrets_text import contains_secret
        if contains_secret(req.text):
            raise HTTPException(
                422, "secret values are never stored in memory; "
                     "use the credential broker")
        if req.kind == "fact":
            clean_text = " ".join(req.text.split())
            ref = panel.memory.add_fact(
                clean_text, source=req.source)
            # Duplicate or not, the brain copy must exist:
            # a fact stored before brain mirroring (or whose
            # brain copy was forgotten) otherwise never
            # reaches pack_context recall. remember() dedupes
            # on the case-insensitive digest, so a whitespace/
            # case variant refreshes the one copy instead of
            # minting a second; explicit=True makes a panel
            # re-add the user's un-forget (import/export
            # sources still cannot lift a tombstone).
            try:
                brain = panel.memory_brain.remember(
                    clean_text, tier="semantic",
                    domain="personal",
                    source=req.source if req.source in (
                        "user", "manual", "import", "export")
                    else "user",
                    provenance="panel memory (unified)",
                    explicit=True)
            except Exception as exc:  # noqa: BLE001
                brain = {"status": "error",
                         "detail": _typed_error(exc)}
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
        raise HTTPException(422, "unknown memory kind")

    @router.put("/memory/{kind}/{ref}", dependencies=[Depends(auth)])
    def memory_update(kind: str, ref: str,
                            req: MemoryUpdate) -> dict:
        if kind not in ("fact", "event", "preference"):
            raise HTTPException(422, "unknown memory kind")
        if not req.text.strip():
            raise HTTPException(422, "memory text must not be empty")
        from friday.secrets_text import contains_secret
        if contains_secret(req.text):
            raise HTTPException(
                422, "secret values are never stored in memory; "
                     "use the credential broker")
        # Capture the old text first: the mirrored brain
        # copy must be forgotten on edit/delete, or recall
        # keeps answering with the superseded/deleted fact
        # (add mirrored to the brain; edit/delete did not).
        try:
            old = panel.memory.get_item(kind, ref)
        except Exception as exc:  # noqa: BLE001
            _LOG.warning("memory old-item read failed (%s)",
                         type(exc).__name__)
            old = None
        old_text = old.get("text") if isinstance(old, dict) \
            else None
        try:
            updated = panel.memory.update(kind, ref, req.text.strip())
        except ValueError as exc:
            raise HTTPException(422, _exc_detail(exc))
        if updated is not True:
            raise HTTPException(404, "no such memory item")
        brain: dict = {}
        new_text = " ".join(req.text.split())
        try:
            if isinstance(old_text, str) and old_text.strip() \
                    and " ".join(old_text.split()).lower() \
                    != new_text.lower():
                brain["forgotten"] = panel.memory_brain.forget(
                    exact_text=old_text)
            elif not isinstance(old_text, str):
                brain["forgotten"] = {
                    "status": "unknown_old_text",
                    "detail": "old text unreadable; a mirrored "
                              "brain copy may remain"}
            if kind == "fact":
                brain["remembered"] = \
                    panel.memory_brain.remember(
                        new_text, tier="semantic",
                        domain="personal", source="user",
                        provenance="panel memory edit (unified)",
                        explicit=True)
        except Exception as exc:  # noqa: BLE001
            brain["status"] = "error"
            brain["detail"] = _typed_error(exc)
        return {"updated": ref, "brain": brain}

    @router.delete("/memory/{kind}/{ref}",
                   dependencies=[Depends(auth)])
    def memory_delete(kind: str, ref: str) -> dict:
        if kind not in ("fact", "event", "preference"):
            raise HTTPException(422, "unknown memory kind")
        try:
            old = panel.memory.get_item(kind, ref)
        except Exception as exc:  # noqa: BLE001
            _LOG.warning("memory old-item read failed (%s)",
                         type(exc).__name__)
            old = None
        old_text = old.get("text") if isinstance(old, dict) \
            else None
        if panel.memory.delete(kind, ref) is not True:
            raise HTTPException(404, "no such memory item")
        # Forget the mirrored brain copy exactly (never a
        # substring sweep over longer facts) and report the
        # outcome instead of claiming a clean forget.
        if isinstance(old_text, str) and old_text.strip():
            try:
                brain = panel.memory_brain.forget(
                    exact_text=old_text)
            except Exception as exc:  # noqa: BLE001
                brain = {"status": "error",
                         "detail": _typed_error(exc)}
        else:
            brain = {"status": "unknown_old_text",
                     "detail": "old text unreadable; a mirrored "
                               "brain copy may remain"}
        return {"deleted": ref, "brain": brain}

    # -- slice 7: cloud queue, self-repair, onboarding ----------------
    @router.get("/queue", dependencies=[Depends(auth)])
    def queue_status() -> dict:
        settings = panel.profile.settings or {}
        return {"queue": panel.cloud_queue.status_view(),
                "enabled": _setting_bool(
                    settings, "cloud.queue_enabled"),
                "configured": isinstance(
                    settings.get("cloud.queue_url"), str)
                and bool(settings["cloud.queue_url"].strip())}

    @router.post("/queue", dependencies=[Depends(auth)])
    async def queue_create(req: QueueCreate) -> dict:
        from friday.cloudqueue import ConflictError, QueueError

        def _enqueue_and_push() -> dict:
            try:
                task = panel.cloud_queue.enqueue(
                    req.goal, kind=req.kind, payload=req.payload,
                    idempotency_key=req.idempotency_key,
                    ttl_seconds=req.ttl_seconds)
            except ConflictError as exc:
                raise HTTPException(409, _exc_detail(exc))
            except QueueError as exc:
                raise HTTPException(422, _exc_detail(exc))
            # Push now, not at the next idle maintenance tick
            # (up to 10 min, deferred while the machine is
            # busy): a laptop-off queue task that only exists
            # locally when the lid closes was never queued.
            # Kill/unknown governance still blocks the egress;
            # the task then stays safely local and says so.
            blocked = _execution_block_reason(panel)
            if blocked:
                sync = {"status": "blocked", "detail": blocked
                        + "; task stays safely local"}
            elif panel.cloud_client is None:
                sync = {"status": "not_configured",
                        "detail": "cloud queue not configured; "
                                  "task stays safely local"}
            else:
                try:
                    sync = panel.cloud_client.sync()
                except Exception as exc:  # noqa: BLE001
                    sync = {"status": "error",
                            "detail": _typed_error(exc)
                            + "; task stays safely local"}
                if not isinstance(sync, dict):
                    sync = {"status": "error",
                            "detail": "cloud sync returned a "
                                      "malformed result; task "
                                      "stays safely local"}
                # Report the post-push state, not the stale
                # queued_local snapshot from before the sync.
                refreshed = panel.cloud_queue.get(
                    task.idempotency_key)
                if refreshed is not None:
                    task = refreshed
            return {"task": task.to_dict(), "sync": sync}

        from starlette.concurrency import run_in_threadpool
        return await run_in_threadpool(_enqueue_and_push)

    @router.post("/queue/sync", dependencies=[Depends(auth)])
    async def queue_sync() -> dict:
        def _sync_and_claim() -> dict:
            # Governance/config reads in the threadpool too
            # (run17): no synchronous filesystem/settings work
            # on the event loop before the offload.
            _blocked = _execution_block_reason(panel)
            if _blocked:
                raise HTTPException(409, _blocked)
            if panel.cloud_client is None:
                return {"sync": {"status": "not_configured",
                                 "detail": "enable the cloud queue "
                                 "and set cloud.queue_url + queue "
                                 "secret first; tasks stay safely "
                                 "local"}}
            # Network sync (20s transport timeout) + claiming
            # GUI tasks is blocking work: threadpool, never the
            # event loop (health stalled 2.7s behind a 3s sync).
            sync = panel.cloud_client.sync()
            claimed = []

            def _queue_call(method, queued, value=None,
                            panel_task_id=None):
                # Signature-aware (daemon settle parity):
                # real queue gets claim token + panel id;
                # minimal fakes keep working.
                import inspect as _inspect
                fn = getattr(panel.cloud_queue, method, None)
                if fn is None:
                    return None
                kwargs = {}
                try:
                    params = _inspect.signature(fn).parameters
                except (TypeError, ValueError):
                    params = {}
                variadic = any(
                    q.kind is _inspect.Parameter.VAR_KEYWORD
                    for q in params.values())
                token = getattr(queued, "claim_token", "") or None
                if variadic or "claim_token" in params:
                    kwargs["claim_token"] = token
                if panel_task_id and (variadic
                                      or "panel_task_id" in params):
                    kwargs["panel_task_id"] = panel_task_id
                if value is None:
                    return fn(queued.idempotency_key, **kwargs)
                return fn(queued.idempotency_key, value, **kwargs)

            for queued in panel.cloud_queue.claim_ready_gui(
                    allow_local=False):
                try:
                    task = _submit_task(panel, ctx, queued.goal)
                except Exception as exc:
                    _queue_call("fail", queued,
                                _typed_error(exc))
                    continue
                claimed.append(task.to_dict())
                if task.status in ("denied", "killed", "error",
                                   "unverified"):
                    _queue_call("fail", queued,
                                task.result or task.status,
                                panel_task_id=task.id)
                elif task.status == "done":
                    _queue_call(
                        "complete", queued,
                        {"task_id": task.id,
                         "status": task.status,
                         "result": task.result},
                        panel_task_id=task.id)
                else:
                    # queued/running/waiting_approval: not
                    # done yet.  Persist the panel task id
                    # and renew the lease (deep-gaps B) so
                    # the daemon reconciles the terminal
                    # outcome instead of reclaim-resubmitting.
                    _queue_call("renew_claim", queued,
                                panel_task_id=task.id)
            return {"sync": sync, "claimed_gui_tasks": claimed}

        from starlette.concurrency import run_in_threadpool
        return await run_in_threadpool(_sync_and_claim)

    @router.get("/repair", dependencies=[Depends(auth)])
    def repair_status() -> dict:
        entries = panel.repair_audit.entries()
        settings = panel.profile.settings or {}
        return {"audit_ok": panel.repair_audit.verify(),
                "enabled": _setting_bool(
                    settings, "repair.enabled", default=True),
                "model_lane_enabled": _setting_bool(
                    settings, "repair.model_lane_enabled",
                    default=True),
                "entries": entries[-50:]}

    @router.get("/background", dependencies=[Depends(auth)])
    def background_status() -> dict:
        return {"background": panel.background.status(),
                "orb_state": _orb_aggregate(panel)}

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
    def escalation_status() -> dict:
        return {"escalation": panel.escalator.status_view()}

    @router.post("/escalation/assess", dependencies=[Depends(auth)])
    def escalation_assess(req: EscalationAssess) -> dict:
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
            raise HTTPException(422, _exc_detail(exc))
        return {"assessment": decision.to_dict()}

    @router.get("/memory-import", dependencies=[Depends(auth)])
    def memory_import_status() -> dict:
        return {"memory_import": panel.memory_import.status_view(),
                "people": panel.people_knowledge.people()}

    @router.post("/memory-import/preview",
                 dependencies=[Depends(auth)])
    def memory_import_preview(req: MemoryImportPreview) -> dict:
        return {"preview": panel.memory_import.preview(
            req.content_text.encode(), req.filename,
            account_label=req.account_label)}

    @router.post("/memory-import/import",
                 dependencies=[Depends(auth)])
    def memory_import_import(req: MemoryImportImport) -> dict:
        """Production import path (Stream E #1): consent-gated
        import_bytes + people/told-whom ledger. Candidates are
        created for review; nothing enters long-term memory
        until a candidate is approved."""
        _blocked = _execution_block_reason(panel)
        if _blocked:
            raise HTTPException(409, _blocked)
        if not _setting_bool(panel.profile.settings or {},
                             "memory.import_enabled",
                             default=True):
            return {"status": "import_disabled", "imported": 0,
                    "detail": "memory import is off in Settings "
                              "(memory.import_enabled); nothing "
                              "written"}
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
                    _n = out.get(key, 0) if isinstance(
                        out, dict) else 0
                    people[key] += _n if isinstance(
                        _n, int) and not isinstance(_n, bool) \
                        and 0 <= _n <= 1000000 else 0
        return {"import": result, "people": people,
                "candidates": [
                    c for c in panel.memory_import.candidates()
                    if c["status"] in ("candidate", "contested")]}

    @router.get("/memory-import/candidates",
                dependencies=[Depends(auth)])
    def memory_import_candidates(
            status: str = "") -> dict:
        if len(status) > 32:
            raise HTTPException(422, "status filter too long")
        return {"candidates": panel.memory_import.candidates(
            status=status)}

    @router.get("/people/told-whom", dependencies=[Depends(auth)])
    def people_told_whom(person: str = "", topic: str = "",
                               limit: int = 50) -> dict:
        if len(person) > 200 or len(topic) > 200:
            raise HTTPException(422, "people query too long")
        limit = max(1, min(limit, 200))
        return {"told_whom": panel.people_knowledge.told_whom(
            person=person, topic=topic, limit=limit),
            "people": panel.people_knowledge.people()}

    @router.post("/people/merge/{suggestion_id}/confirm",
                 dependencies=[Depends(auth)])
    def people_merge_confirm(suggestion_id: str) -> dict:
        # Merge suggestions were exposed in people() with no
        # way to act on them: confirm_merge was library-only.
        # Identity merge is a memory write, so kill/unknown
        # governance blocks it like candidate approve.
        _blocked = _execution_block_reason(panel)
        if _blocked:
            raise HTTPException(409, _blocked)
        if not suggestion_id or len(suggestion_id) > 128:
            raise HTTPException(422, "bad suggestion id")
        if panel.people_knowledge.confirm_merge(
                suggestion_id) is not True:
            raise HTTPException(
                404, "no such pending merge suggestion")
        return {"merged": suggestion_id,
                "people": panel.people_knowledge.people()}

    @router.post("/people/exclude-chat",
                 dependencies=[Depends(auth)])
    def people_exclude_chat(req: PeopleExcludeChat) -> dict:
        # Excluding a chat from people learning is the deny/
        # privacy lane: it stays available even when kill is
        # tripped, like candidate reject.
        if not req.platform.strip() or not req.title.strip():
            raise HTTPException(
                422, "platform and title must not be blank")
        panel.people_knowledge.exclude_chat(
            req.platform.strip(), req.title.strip())
        return {"excluded": {"platform": req.platform.strip(),
                             "title": req.title.strip()}}

    @router.post("/memory-import/candidates/{fact_id}/review",
                 dependencies=[Depends(auth)])
    def candidate_review(fact_id: str,
                               req: CandidateReview) -> dict:
        if req.decision not in ("approve", "reject"):
            raise HTTPException(
                422, "decision must be approve|reject")
        if req.decision == "approve":
            # Approve writes long-term memory (execution);
            # reject is the deny lane and stays unaffected.
            _blocked = _execution_block_reason(panel)
            if _blocked:
                raise HTTPException(409, _blocked)
        try:
            out = panel.memory_import.review_candidate(
                fact_id, req.decision)
        except ValueError as exc:
            raise HTTPException(422, _exc_detail(exc))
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
    def memory_brain_status() -> dict:
        return {"memory_brain": panel.memory_brain.status_view()}

    @router.post("/memory-brain/recall", dependencies=[Depends(auth)])
    def memory_brain_recall(req: BrainRecall) -> dict:
        return {"pack": panel.memory_brain.pack_context(
            req.query, token_budget=req.token_budget,
            person_id=req.person_id, thread=req.thread)}

    @router.get("/memory-brain/export",
                dependencies=[Depends(auth)])
    def memory_brain_export() -> dict:
        # The user's own memory snapshot (items + core
        # blocks + graph), secret-screened and consent-
        # gated inside export_items; auth like every other
        # memory read.  Residuals-b: this API existed with
        # no panel route surfacing it.
        return {"export": panel.memory_brain.export_items(),
                "filename": "jarvis-memory-export.json",
                "note": "secrets and consent-off domains are "
                        "excluded; keep this file private"}

    @router.post("/memory-brain/import",
                 dependencies=[Depends(auth)])
    def memory_brain_import(req: BrainMemoryImport) -> dict:
        # Import writes long-term memory (execution); the
        # snapshot still passes every consent/secret/
        # tombstone/TTL gate inside import_items, so this
        # route cannot resurrect a forgotten fact or plant
        # a credential.
        _blocked = _execution_block_reason(panel)
        if _blocked:
            raise HTTPException(409, _blocked)
        try:
            result = panel.memory_brain.import_items(
                req.snapshot)
        except ValueError as exc:
            raise HTTPException(422, _exc_detail(exc))
        return {"import": result}

    @router.get("/background/lanes", dependencies=[Depends(auth)])
    def background_lanes() -> dict:
        return {"lanes": panel.lanes.status_view(),
                "background": panel.background.status()}

    @router.get("/hardening", dependencies=[Depends(auth)])
    def hardening_status() -> dict:
        return {"hardening": panel.hardening.status_view()}

    @router.post("/hardening/offline-drill",
                 dependencies=[Depends(auth)])
    def offline_drill() -> dict:
        _blocked = _execution_block_reason(panel)
        if _blocked:
            raise HTTPException(409, _blocked)
        # Real facts (detected local model, configured queue)
        # and the hardening.offline_drill_enabled gate, both
        # resolved live by the controller.
        return {"drill": panel.hardening.run_offline_drill()}

    # -- credentials CRUD (write-only) --------------------------------
    @router.post("/credentials", dependencies=[Depends(auth)])
    def credential_create(req: CredentialCreate) -> dict:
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
                    raise HTTPException(422, _exc_detail(exc))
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
                raise HTTPException(422, _exc_detail(exc))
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
            raise HTTPException(503, _exc_detail(exc))
        except ValueError as exc:
            raise HTTPException(422, _exc_detail(
                exc, include_message=False))
        # Next credentials poll must show the new handle's
        # real presence, not a cached pre-create answer.
        panel.invalidate_credential_presence(handle.id)
        return {"handle": handle.to_dict()}  # never the value

    @router.delete("/credentials/{handle_id}",
                   dependencies=[Depends(auth)])
    def credential_delete(handle_id: str) -> dict:
        for handle in panel.broker.handles():
            if handle.id == handle_id:
                deleted = panel.broker.delete(handle)
                panel.invalidate_credential_presence(handle_id)
                return {"deleted": deleted is True}
        raise HTTPException(404, "no such credential handle")

    @router.post("/credentials/{handle_id}/rotate",
                 dependencies=[Depends(auth)])
    def credential_rotate(handle_id: str,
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
            raise HTTPException(503, _exc_detail(exc))
        except ValueError as exc:
            raise HTTPException(422, _exc_detail(
                exc, include_message=False))
        panel.invalidate_credential_presence(handle_id)
        return {"handle": rotated.to_dict(), "rotated": True}

    @router.get("/credentials/{handle_id}/presence",
                dependencies=[Depends(auth)])
    def credential_presence(handle_id: str) -> dict:
        from friday.profile.credentials import (
            CredentialBackendUnavailable)
        handle = panel.broker.get_handle(handle_id)
        if handle is None:
            raise HTTPException(404, "no such credential handle")
        try:
            present = panel.broker.presence(handle)
        except CredentialBackendUnavailable as exc:
            raise HTTPException(503, _exc_detail(exc))
        return {"present": present is True,
                "locked_seconds": int(
                    panel.broker.locked_seconds(handle))}

    @router.get("/signin/plan", dependencies=[Depends(auth)])
    def signin_plan(service: str = "gmail") -> dict:
        if len(service) > 120:
            raise HTTPException(422, "service name too long")
        from friday.signin import (
            parse_service_request, plan_sign_in,
            resolve_service)
        name, _u, secret_supplied = parse_service_request(
            service)
        if secret_supplied:
            return JSONResponse(status_code=422, content={
                "status": "refused",
                "detail": "passwords/secrets are never "
                          "accepted in the service name"})
        spec = resolve_service(name)
        handle = _find_saved_handle(
            panel, spec.id if spec else name)
        if spec is None and not handle:
            # An unknown service with no saved login has no
            # verified origin to plan against; echoing the
            # caller-supplied name back as a plan target
            # laundered secret/URL-shaped input (crazy210).
            return JSONResponse(status_code=404, content={
                "status": "refused",
                "detail": "unknown service; save its login "
                          "in Settings > Credentials first"})
        return {"service": spec.id if spec else name,
                "plan": plan_sign_in(name, profile_label=panel.chrome_profile_summary()["label"]),
                "saved_login": bool(handle),
                "username": handle.username if handle else "",
                "surface_attached": panel.surface is not None}

    @router.post("/signin", dependencies=[Depends(auth)])
    def signin_run(req: SignInRun) -> dict:
        from friday.signin import (
            SignInExecutor, parse_service_request, plan_sign_in)
        _blocked = _execution_block_reason(panel)
        if _blocked:
            raise HTTPException(409, _blocked)
        name, _u, secret_supplied = parse_service_request(req.service)
        if secret_supplied:
            return JSONResponse(status_code=422, content={
                "status": "refused",
                "detail": "passwords/secrets are never "
                          "accepted in the service name; "
                          "save the login in Settings > "
                          "Credentials"})
        from friday.signin import resolve_service
        if resolve_service(name) is None and \
                not _find_saved_handle(panel, name):
            return JSONResponse(status_code=404, content={
                "status": "refused",
                "detail": "unknown service; save its login "
                          "in Settings > Credentials first"})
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
    def signout_run(req: SignInRun) -> dict:
        from friday.signin import (
            SignInExecutor, parse_service_request,
            resolve_service)
        _blocked = _execution_block_reason(panel)
        if _blocked:
            raise HTTPException(409, _blocked)
        _name, _u, _secret = parse_service_request(req.service)
        if _secret:
            return JSONResponse(status_code=422, content={
                "status": "refused",
                "detail": "passwords/secrets are never "
                          "accepted in the service name"})
        _spec = resolve_service(_name)
        if _spec is None and not _find_saved_handle(
                panel, _name):
            return JSONResponse(status_code=404, content={
                "status": "refused",
                "detail": "unknown service; save its login "
                          "in Settings > Credentials first"})
        if panel.surface is None:
            return {"status": "needs_surface",
                    "service": _spec.id if _spec else _name,
                    "detail": "no browser surface attached here",
                    "whatsapp_flag": True}
        executor = SignInExecutor(panel.surface, panel.broker,
                                  panel.profile, kill=panel.kill)
        return executor.sign_out(req.service, username=req.username,
                                 approved=req.approved).to_dict()

    @router.post("/credentials/{handle_id}/inject",
                 dependencies=[Depends(auth)])
    def credential_inject(handle_id: str,
                                req: CredentialInject) -> dict:
        _blocked = _execution_block_reason(panel)
        if _blocked:
            raise HTTPException(409, _blocked)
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
        except Exception as exc:
            return {"injected": False,
                    "detail": "cannot observe current page ("
                              + _exc_detail(
                                  exc, include_message=False)
                              + "); refusing to inject blind"}
        element = next((c for c in obs.elements
                        if c.attrs.get("type") == "password"), None)
        if element is None:
            return {"injected": False,
                    "detail": "no password field in current "
                              "observation"}
        if not getattr(obs, "url", ""):
            return {"injected": False,
                    "detail": "no page origin; refusing to inject"}
        def sink(secret: str):
            # A surface reporting failure ("false"/False)
            # must reach the broker as a refusal, not be
            # swallowed into an "injected" claim.
            return panel.surface.type_text(element, secret)
        # Explicit authenticated panel action = approval for ASK.
        return {"injected": panel.broker.inject(
            handle, toggle=toggle, sink=sink, approved=True,
            origin=obs.url)}

    # -- profile export/import/switch ---------------------------------
    def _booted_profile() -> str:
        # The booted folder is the identity: a rename writes
        # the same folder under a new display name, so
        # resolving export/backup by user_name broke both
        # (500/422) until restart.
        folder = getattr(panel, "profile_dir", None)
        if folder is not None and getattr(folder, "name", ""):
            return folder.name
        return getattr(panel, "_profile_slug", None) or \
            panel.profile.user_name

    @router.get("/profiles", dependencies=[Depends(auth)])
    def list_profiles() -> dict:
        active = panel.store.active_profile()
        booted = _booted_profile()
        return {"profiles": panel.store.list_profiles(),
                "active": active, "booted_profile": booted,
                "restart_required": bool(
                    active and active != booted)}

    @router.get("/profiles/export", dependencies=[Depends(auth)])
    @_profile_mutation
    def export_profile() -> dict:
        import shutil
        import tempfile
        tmp = Path(tempfile.mkdtemp(
            prefix="jarvis-profile-export-"))
        try:
            dest = tmp / "profile-export.toml"
            # Export the booted profile, not the active
            # pointer: after a switch (restart pending) the
            # pointer names a different person than the
            # panel the user is looking at.
            _folder = getattr(panel, "profile_dir", None)
            if _folder is not None and \
                    getattr(_folder, "name", ""):
                # Folder-exact: resolving the booted folder
                # name as a display name exported the slug
                # twin (prod14-a residual).
                panel.store.export_profile_folder(
                    _folder.name, dest)
            else:
                panel.store.export_profile(
                    _booted_profile(), dest)
            return {"content": dest.read_text(
                        encoding="utf-8"),
                    "note": "secrets are stripped from exports"}
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    @router.post("/profiles/import", dependencies=[Depends(auth)])
    @_profile_mutation
    def import_profile(req: ProfileImport) -> dict:
        import shutil
        import tempfile
        tmp = Path(tempfile.mkdtemp(
            prefix="jarvis-profile-import-"))
        try:
            src = tmp / "profile-import.toml"
            src.write_text(req.content, encoding="utf-8")
            try:
                profile = panel.store.import_profile(
                    src, overwrite=req.overwrite)
            except Exception as exc:
                raise HTTPException(422, _exc_detail(
                    exc, include_message=False))
        finally:
            # Imported profile content must not linger.
            shutil.rmtree(tmp, ignore_errors=True)
        return {"imported": profile.user_name,
                "stripped_authority": getattr(
                    profile, "import_stripped", [])}

    @router.get("/profiles/backup", dependencies=[Depends(auth)])
    @_profile_mutation
    def backup_profile_route() -> dict:
        """Full secret-free backup archive of the booted
        profile (memory/routines/settings; never credentials,
        browser or runtime state), base64 for transport."""
        import base64
        import shutil
        import tempfile
        from friday.hardening.core import backup_profile
        tmp = Path(tempfile.mkdtemp(
            prefix="jarvis-profile-backup-"))
        try:
            dest = tmp / "profile-backup.zip"
            # Booted profile folder, not the active pointer
            # (same rule as export above).
            folder = getattr(panel, "profile_dir", None)
            if folder is None:
                # _booted_profile names a folder; resolving
                # it as a display name backed up the slug
                # twin (prod14-a). Identity resolution is
                # only for a bare display-name fallback.
                try:
                    folder = panel.store._exact_folder(
                        _booted_profile())
                except Exception:  # noqa: BLE001
                    folder = panel.store._folder_for_identity(
                        panel.profile.user_name or "default")
            try:
                result = backup_profile(folder, dest)
            except Exception as exc:
                raise HTTPException(422, _exc_detail(
                    exc, include_message=False))
            if dest.stat().st_size > 32 * 1024 * 1024:
                raise HTTPException(
                    413, "backup archive over 32 MiB panel "
                         "transport cap; back up to a file "
                         "instead")
            raw = dest.read_bytes()
            return {
                "content_base64": base64.b64encode(
                    raw).decode("ascii"),
                "filename": "jarvis-profile-backup.zip",
                "profile_name": result["profile_name"],
                "files": result["files"],
                "bytes": result["bytes"],
                "excluded": result["excluded"],
                "warnings": result["warnings"],
                "note": "secrets, credentials, browser and "
                        "runtime state are excluded"}
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    @router.post("/profiles/restore", dependencies=[Depends(auth)])
    def restore_profile_route(req: ProfileRestore) -> dict:
        """Restore a backup archive as a new profile; never
        overwrites a live profile or steals the active
        pointer."""
        import base64
        import binascii
        import shutil
        import tempfile
        from friday.hardening.core import restore_profile
        if req.on_collision not in ("refuse", "rename"):
            raise HTTPException(
                422, 'on_collision must be "refuse" or "rename"')
        try:
            # Archives copied through mail/terminals arrive
            # line-wrapped; whitespace is transport noise,
            # not archive content. Everything else stays
            # strict (validate=True on the stripped text).
            raw = base64.b64decode(
                "".join(req.content_base64.split()),
                validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(
                422, "content_base64 is not valid base64")
        # Concurrent identical restores are one double-
        # submit, not N deliberate copies (crazy210): the
        # first runs, identical in-flight callers share its
        # result; a later sequential restore still copies.
        import hashlib as _hashlib
        _key = (_hashlib.sha256(raw).hexdigest(),
                req.on_collision, str(panel.store.root))
        # Registry + lock are initialised in PanelState
        # __init__; the guarded fallback covers doubles.
        # Either way both are fetched/created atomically:
        # no caller may see the dict before its lock, or
        # mint a second registry (run61 Windows race).
        with _restore_registry_lock:
            _flights = getattr(
                panel, "_restore_flights", None)
            if _flights is None:
                _flights = panel._restore_flights = {}
            _flights_lock = getattr(
                panel, "_restore_flights_lock", None)
            if _flights_lock is None:
                _flights_lock = \
                    panel._restore_flights_lock = \
                    threading.Lock()
        with _flights_lock:
            _flight = _flights.get(_key)
            _leader = _flight is None
            if _leader:
                _flight = {"event": threading.Event(),
                           "result": None, "error": None}
                _flights[_key] = _flight
        if not _leader:
            _flight["event"].wait(timeout=600)
            if _flight["error"] is not None:
                raise _flight["error"]
            if _flight["result"] is None:
                raise HTTPException(
                    503, "identical restore still running; "
                         "check Profiles before retrying")
            return dict(_flight["result"])
        try:
            tmp = Path(tempfile.mkdtemp(
                prefix="jarvis-profile-restore-"))
            try:
                src = tmp / "profile-backup.zip"
                src.write_bytes(raw)
                try:
                    with panel._profile_mutation_lock():
                        result = restore_profile(
                            src, panel.store.root,
                            on_collision=req.on_collision)
                except FileExistsError as exc:
                    raise HTTPException(409, _exc_detail(
                        exc, include_message=False))
                except Exception as exc:
                    raise HTTPException(422, _exc_detail(
                        exc, include_message=False))
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
            _flight["result"] = result
            return result
        except BaseException as exc:
            _flight["error"] = exc
            raise
        finally:
            with _flights_lock:
                _flights.pop(_key, None)
            _flight["event"].set()

    @router.post("/profiles/switch", dependencies=[Depends(auth)])
    @_profile_mutation
    def switch_profile(req: ProfileSwitch) -> dict:
        if req.name not in panel.store.list_profiles():
            raise HTTPException(404, "no such profile")
        panel.store.set_active_folder(req.name)
        panel.invalidate_credential_presence()
        panel.invalidate_chrome_view()
        booted = _booted_profile()
        restart = req.name != booted
        return {"active": req.name, "booted_profile": booted,
                "restart_required": restart,
                "detail": ("restart JARVIS to load the switched "
                           "profile fully; until then this "
                           "panel still serves the booted "
                           "profile" if restart else
                           "already the booted profile")}

    # -- voice ---------------------------------------------------------
    @router.get("/voice", dependencies=[Depends(auth)])
    def voice_status(request: Request):
        # Fresh every poll (start/stop/download rewire show
        # immediately); ETag saves the unchanged body only.
        built = panel.voice_components or {}
        return _conditional_json(request, {
            "voice": panel.voice.status(),
                "components": {
                    "components": {
                        k: (type(v).__name__ if v else None)
                        for k, v in (built.get("components")
                                     or {}).items()},
                    "files": built.get("files", {}),
                    "pins": built.get("pins", {}),
                    "stt_engine": built.get("stt_engine"),
                    "stt_engine_wanted": built.get(
                        "stt_engine_wanted"),
                    "stt_notice": built.get("stt_notice", ""),
                    "stt_threads": built.get("stt_threads"),
                    "ready": built.get("ready") is True},
            "tts": built.get("tts_settings") or {},
            # Last start/autostart decision with its honest
            # reason (toggle_off/models_missing/kill_tripped/
            # not_production/env_disabled/not_running/started):
            # recorded since boot but previously never served,
            # so the panel could not say why voice was off.
            "autostart": getattr(
                panel, "voice_autostart", None) or
                {"status": "unknown"},
            "loop": panel.voice_loop.status()})

    def _download_specs(model_id: str):
        from friday.onboarding import (MANIFEST,
                                       default_download_specs)
        # Download-all = default set (both TinyASR packs);
        # explicit model_id can fetch any single model.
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
        resume after cancel or a restart -- there is deliberately
        no stored-consent setting that substitutes for the tap
        (onboarding.voice_models_consented was removed)."""
        _blocked = _execution_block_reason(panel)
        if _blocked:
            raise HTTPException(409, _blocked)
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
                "consented": req.consent is True,
                "components": panel.voice_components["files"]}

    @router.post("/voice/download", dependencies=[Depends(auth)])
    def voice_download(req: VoiceDownload):
        return _start_download(req)

    @router.post("/voice/download/retry",
                 dependencies=[Depends(auth)])
    def voice_download_retry(req: VoiceDownload):
        # Retry is resume: partial files continue via Range,
        # damaged files are replaced, installed files are
        # checksum-checked and skipped.
        return _start_download(req)

    @router.post("/voice/download/cancel",
                 dependencies=[Depends(auth)])
    def voice_download_cancel() -> dict:
        job = panel.downloads.cancel()
        return {"job": job, "results": job["results"]}

    @router.get("/voice/download", dependencies=[Depends(auth)])
    def voice_download_status() -> dict:
        # Pollable progress. Stat-only model states (no hashing
        # gigabytes per poll), so this stays cheap and never
        # blocks the event loop meaningfully.
        job = panel.downloads.snapshot()
        return {"job": job, "results": job["results"],
                "models": panel.download_model_states(),
                "components": panel.voice_components["files"]}

    @router.post("/voice/start", dependencies=[Depends(auth)])
    def voice_start() -> dict:
        # Same gate as autostart/toggle sync: production +
        # explicit persisted opt-in + kill clear. The click
        # alone does not re-check/replace the opt-in.
        reason = panel._voice_may_start()
        if reason == "kill_tripped":
            raise HTTPException(409, "kill switch is tripped")
        if reason == "kill_unknown":
            raise HTTPException(
                409, "kill switch state is unknown; voice "
                     "listening stays off")
        if reason == "toggle_off":
            raise HTTPException(
                409, "voice listening is off; turn on the "
                     "voice toggle first (that is the opt-in)")
        if reason:
            raise HTTPException(
                409, "voice listening does not start outside "
                     "production")
        panel.voice_autostart = panel.voice_loop.start()
        return panel.voice_autostart

    @router.post("/voice/stop", dependencies=[Depends(auth)])
    def voice_stop() -> dict:
        # Stop fences an in-flight/playing preview too: it
        # must not enqueue after the loop stopped.
        from friday.voice.preview import (
            cancel_preview, speaker_interrupt)
        cancel_preview(panel,
                       interrupt=speaker_interrupt(panel))
        result = panel.voice_loop.stop()
        panel.voice_autostart = {
            **result, "status": "not_running"}
        return result

    @router.post("/voice/settings", dependencies=[Depends(auth)])
    @_profile_mutation
    def voice_settings(req: VoiceSettings) -> dict:
        from friday.voice.interfaces import VOICE_BY_ID
        if req.voice and req.voice not in VOICE_BY_ID:
            raise HTTPException(422, "unknown voice")
        before_settings = panel.profile.settings
        panel.profile.settings = dict(panel.profile.settings or {})
        panel.profile.settings.update({
            "voice.voice": req.voice, "voice.speed": req.speed,
            "voice.volume": req.volume})
        try:
            panel.save()
        except Exception as exc:
            panel.profile.settings = before_settings
            raise HTTPException(
                503, "voice settings could not be saved ("
                + _log_swallowed("voice settings save", exc)
                + "); they were left as they were")
        was_running = panel.voice_loop.status().get(
            "running") is True
        if was_running:
            panel.voice_loop.stop()
        panel._wire_voice()
        restart = panel._restart_voice_after_rewire(was_running)
        return {"status": "saved", "restart": restart,
                "tts": panel.voice_components.get("tts_settings") or {}}

    @router.post("/voice/preview/cancel",
                 dependencies=[Depends(auth)])
    def voice_preview_cancel() -> dict:
        # Explicit cancel: fence the generation and cut its
        # audio.  Honest about whether anything was active;
        # never enables listening.
        from friday.voice.preview import (
            cancel_preview, speaker_interrupt)
        cancelled = cancel_preview(
            panel, interrupt=speaker_interrupt(panel))
        return {"status": "cancelled" if cancelled
                else "not_playing", "cancelled": cancelled}

    @router.post("/voice/preview", dependencies=[Depends(auth)])
    def voice_preview(req: VoicePreview) -> dict:
        # Explicit panel action only; voice listening stays
        # off exactly as before (no toggle/autostart change).
        # Kill wins before synthesis and again before playback:
        # never claim "playing" for audio the speaker refused.
        _blocked = _execution_block_reason(panel)
        if _blocked:
            raise HTTPException(409, _blocked)
        from friday.voice.interfaces import VOICE_BY_ID
        if req.voice and req.voice not in VOICE_BY_ID:
            raise HTTPException(422, "unknown voice")
        tts = (panel.voice_components.get("components") or {}).get("tts")
        if tts is None:
            raise HTTPException(409, "voice models not downloaded yet")
        # Cancel-prior single-flight: begin() fences every
        # earlier preview and cuts its audio *before* this
        # request waits for the synth/play lock, so rapid
        # A-then-B can only ever play/report B.  A superseded
        # or cancelled preview reports 409, never "playing".
        from friday.voice.preview import (
            preview_coordinator, speaker_interrupt)
        coordinator = preview_coordinator(panel)
        interrupt = speaker_interrupt(panel)
        token = coordinator.begin(interrupt=interrupt)

        def _superseded() -> HTTPException:
            _blocked_now = _execution_block_reason(panel)
            if _blocked_now:
                return HTTPException(409, _blocked_now)
            return HTTPException(
                409, "voice preview superseded or cancelled; "
                     "nothing is playing")

        try:
            with coordinator.run_lock:
                if not coordinator.is_current(token):
                    raise _superseded()
                _blocked = _execution_block_reason(panel)
                if _blocked:
                    raise HTTPException(409, _blocked)
                try:
                    preview_synth = getattr(
                        tts, "synthesize_preview", None)
                    if callable(preview_synth):
                        # Real engine: settings are parameters,
                        # live voice/speed/volume never mutate.
                        audio, resolved = preview_synth(
                            req.text, voice=req.voice,
                            speed=req.speed, volume=req.volume)
                    else:
                        # Generic engine: mutate under the
                        # coordinator lock (previews cannot
                        # interleave) and always restore, even
                        # on synthesis failure.
                        old = (tts.voice, tts.speed, tts.volume)
                        try:
                            tts.voice, tts.speed, tts.volume = \
                                req.voice, req.speed, req.volume
                            audio = tts.synthesize(req.text)
                            resolved = tts.resolved(req.text)
                        finally:
                            tts.voice, tts.speed, tts.volume = old
                except HTTPException:
                    raise
                except Exception as exc:
                    raise HTTPException(
                        409, "voice preview failed ("
                        + _log_swallowed("voice preview synth", exc)
                        + "); nothing is playing")
                if not coordinator.is_current(token):
                    raise _superseded()
                if not isinstance(audio, (bytes, bytearray)) \
                        or not audio:
                    raise HTTPException(422, "nothing to preview")
                if len(audio) > 2_000_000:
                    raise HTTPException(
                        409, "voice preview audio too large; "
                             "nothing is playing")
                if not isinstance(resolved, dict) or not isinstance(
                        resolved.get("id"), str) or not isinstance(
                        resolved.get("lang"), str):
                    raise HTTPException(
                        409, "voice resolution unknown; not playing")
                _blocked = _execution_block_reason(panel)
                if _blocked:
                    raise HTTPException(409, _blocked)
                # Interruptible speaker queue: only a real True
                # (accepted) may read as playing. None/False/0/
                # "false"/unknown is not evidence audio is
                # playing, and an unwired speaker is a refusal,
                # not a 500.
                _play = getattr(panel.voice, "play", None)
                # Production sink is the loop's toggle-gated
                # enqueue: preview through it was refused
                # whenever listening was off, so the greeting
                # could never be heard before enabling voice
                # (run32).  The loop's explicit preview lane
                # sounds with listening off and still obeys
                # kill; an injected custom sink is used as-is.
                _loop = getattr(panel, "voice_loop", None)
                if _loop is not None and getattr(
                        _play, "__self__", None) is _loop and \
                        callable(getattr(
                            _loop, "play_preview", None)):
                    _play = _loop.play_preview
                if not callable(_play):
                    raise HTTPException(
                        409, "speaker is not wired; nothing is playing")
                try:
                    _played = _play(audio)
                except Exception as exc:
                    # Partial enqueue must not keep sounding
                    # behind a failure report.
                    if callable(interrupt):
                        try:
                            interrupt()
                        except Exception:
                            pass
                    raise HTTPException(
                        409, "voice preview playback failed ("
                        + _log_swallowed("voice preview play", exc)
                        + "); preview stopped")
                if _played is not True:
                    raise HTTPException(
                        409, "kill switch is tripped"
                        if _kill_tripped(panel) else
                        "speaker refused the preview audio; "
                        "nothing is playing")
                if not coordinator.is_current(token):
                    # Superseded/cancelled/killed while play
                    # was enqueueing: cut what just queued and
                    # report honestly instead of "playing".
                    if callable(interrupt):
                        try:
                            interrupt()
                        except Exception:
                            pass
                    raise _superseded()
                _blocked = _execution_block_reason(panel)
                if _blocked:
                    if callable(interrupt):
                        try:
                            interrupt()
                        except Exception:
                            pass
                    raise HTTPException(409, _blocked)
                coordinator.finish(token, playing=True)
                return {"status": "playing", "voice": resolved["id"],
                        "lang": resolved["lang"], "bytes": len(audio),
                        "seconds": round(len(audio) / 32000.0, 2)}
        finally:
            # No-op for a superseded token (must not clear the
            # newer preview) and for the playing token above.
            coordinator.finish(token)

    # -- escalation run / repair / cloud settings ----------------------
    @router.post("/escalation/run", dependencies=[Depends(auth)])
    def escalation_run(req: EscalationRun) -> dict:
        _blocked = _execution_block_reason(panel)
        if _blocked:
            raise HTTPException(409, _blocked)
        settings = panel.profile.settings or {}
        if not _setting_bool(settings, "escalation.enabled",
                             default=True):
            return {"status": "disabled",
                    "detail": "escalation.enabled is off"}
        from friday.escalation import is_personal_sensitivity
        if is_personal_sensitivity(req.sensitivity) \
                and req.confirm_personal is not True:
            raise HTTPException(
                422, "personal escalation needs confirm_personal=true "
                     "(goal leaves this machine)")
        from friday.escalation import EscalationRequest
        try:
            outcome = panel.escalator.run(
                EscalationRequest(
                    goal=req.goal, kind=req.kind,
                    difficulty=req.difficulty,
                    deadline_s=_finite_number(
                        settings.get(
                            "escalation.deadline_seconds", 600),
                        default=600.0, lo=1.0, hi=86400.0),
                    sensitivity=req.sensitivity),
                kill=lambda: _kill_blocked(panel))
        except ValueError as exc:
            raise HTTPException(422, _exc_detail(exc))
        return {"outcome": outcome.to_dict()}

    @router.post("/repair/propose", dependencies=[Depends(auth)])
    async def repair_propose(req: RepairPropose) -> dict:
        def _propose_sync() -> dict:
            # Kill/settings/validation/prune in the threadpool
            # too (run17): the async handler itself must do no
            # synchronous work health can queue behind.
            if _kill_blocked(panel):
                raise HTTPException(
                    409, "kill switch is tripped")
            if not _setting_bool(panel.profile.settings or {},
                                 "repair.enabled", default=True):
                raise HTTPException(
                    409, "self-repair is off (repair.enabled)")
            if req.files:
                total_chars = 0
                for path, content in req.files.items():
                    if len(path) > 300 or (
                            content is not None
                            and not isinstance(content, str)):
                        raise HTTPException(
                            422, "repair files must map short "
                                 "relative paths to text")
                    total_chars += len(content or "")
                if total_chars > 500000:
                    raise HTTPException(
                        422, "repair patch is too large")
            _prune_repair_pending(panel)
            # Diagnosis + proof-gated pipeline runs pytest in
            # an isolated copy: blocking subprocess work that
            # must never stall the event loop / health checks.
            from friday.repair import diagnose
            diagnosis = diagnose(req.error_text)
            try:
                panel.repair_audit.record(
                    "diagnosis",
                    fingerprint=diagnosis.fingerprint,
                    category=diagnosis.kind)
            except Exception as exc:  # noqa: BLE001
                # Corrupt/forked audit chain refuses appends
                # (prod9-a): fail closed with an honest 503,
                # never run repair unaudited or 500-crash.
                raise HTTPException(
                    503, "repair audit trail is corrupt or "
                    "unwritable; repair refused unaudited "
                    f"({type(exc).__name__})") from exc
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
            return _repair_outcome_result(
                panel, req.error_text, proposal, outcome.status,
                outcome.to_dict(), diagnosis.to_dict())

        from starlette.concurrency import run_in_threadpool
        return await run_in_threadpool(_propose_sync)

    @router.post("/repair/model-propose",
                 dependencies=[Depends(auth)])
    async def repair_model_propose(
            req: RepairModelPropose) -> dict:
        # Model author, same proof gate: the lane proposes a
        # bounded diff from redacted context, the existing
        # pipeline tests/promotes or holds for exact approval.
        # Generation alone never writes the source tree.
        def _model_sync() -> dict:
            if _kill_blocked(panel):
                raise HTTPException(
                    409, "kill switch is tripped")
            settings = panel.profile.settings or {}
            if not _setting_bool(settings, "repair.enabled",
                                 default=True):
                raise HTTPException(
                    409, "self-repair is off (repair.enabled)")
            if not _setting_bool(settings,
                                 "repair.model_lane_enabled",
                                 default=True):
                raise HTTPException(
                    409, "model repair lane is off "
                         "(repair.model_lane_enabled)")
            _prune_repair_pending(panel)
            from friday.repair import run_model_repair
            adapter = getattr(panel, "router_adapter", None)
            complete = None
            if adapter is not None and hasattr(
                    adapter, "complete_text"):
                def complete(messages):
                    # Coder role through the paste-key router:
                    # OpenRouter :free only, no Groq, NVIDIA
                    # public-only, sensitivity re-scanned.
                    # Context is already redacted and
                    # secret/personal-scanned by the lane.
                    return adapter.complete_text(
                        role="coder", sensitivity="public",
                        messages=messages)
            outcome = run_model_repair(
                req.error_text, pipeline=panel.repair,
                model_complete=complete,
                target_paths=req.target_paths,
                kill_checker=lambda: _kill_blocked(panel),
                pause_checker=lambda: _paused(panel)
                or _paused_unknown(panel))
            lane = {"status": outcome.status,
                    "provider": outcome.provider,
                    "model": outcome.model,
                    "files": outcome.files,
                    "patch_hash": (outcome.proposal.patch_hash
                                   if outcome.proposal else "")}
            if outcome.proposal is not None \
                    and outcome.repair is not None:
                result = _repair_outcome_result(
                    panel, req.error_text, outcome.proposal,
                    outcome.status, outcome.repair,
                    outcome.diagnosis)
                result["model_lane"] = lane
                result.setdefault("detail", outcome.detail)
                return result
            return {"diagnosis": outcome.diagnosis,
                    "model_lane": lane,
                    "detail": outcome.detail}

        from starlette.concurrency import run_in_threadpool
        return await run_in_threadpool(_model_sync)

    @router.post("/repair/rollback/{snapshot_id}",
                 dependencies=[Depends(auth)])
    async def repair_rollback(snapshot_id: str) -> dict:
        def _rollback_sync():
            if not _setting_bool(panel.profile.settings or {},
                                 "repair.enabled", default=True):
                raise HTTPException(
                    409, "self-repair is off (repair.enabled)")
            _blocked = _execution_block_reason(panel)
            if _blocked:
                raise HTTPException(409, _blocked)
            return panel.repair.rollback(snapshot_id)

        from starlette.concurrency import run_in_threadpool
        ok = await run_in_threadpool(_rollback_sync)
        if ok is not True:
            raise HTTPException(
                404, "no such repair snapshot (or rollback "
                     "incomplete; see repair audit)")
        return {"rolled_back": snapshot_id, "ok": True}

    @router.post("/cloud/settings", dependencies=[Depends(auth)])
    @_profile_mutation
    def cloud_settings(req: CloudSettings) -> dict:
        if req.secret is not None and (
                not isinstance(req.secret, str)
                or len(req.secret) > 4000):
            raise HTTPException(
                422, "queue secret must be text up to 4000 "
                     "characters")
        before_settings = panel.profile.settings
        settings = dict(panel.profile.settings or {})
        settings["cloud.queue_enabled"] = req.enabled
        settings["cloud.queue_url"] = req.queue_url
        if req.device_id:
            settings["cloud.device_id"] = req.device_id
        panel.profile.settings = settings
        try:
            panel.save()
        except Exception as exc:
            # Settings first: a secret stored for settings
            # that never persisted is a dangling credential.
            panel.profile.settings = before_settings
            raise HTTPException(
                503, "cloud settings could not be saved ("
                + _log_swallowed("cloud settings save", exc)
                + "); they were left as they were")
        if req.secret:
            try:
                panel.broker.store("cloud-queue", "device-secret",
                                   req.secret)
            except Exception as exc:
                raise HTTPException(
                    503, "queue secret could not be stored ("
                    + _log_swallowed(
                        "cloud secret store", exc,
                        include_message=False)
                    + "); settings were saved, queue is not "
                      "configured until the secret is saved")
        from friday.wiring import make_cloud_client
        panel.cloud_client = make_cloud_client(panel)
        detail = ""
        if req.enabled and req.queue_url and \
                panel.cloud_client is None:
            from friday.safety.web_fetch import (
                literal_ssrf_refusal)
            detail = literal_ssrf_refusal(req.queue_url) or (
                "cloud queue not configured: needs an https "
                "public queue URL and a saved queue secret")
        return {"configured": panel.cloud_client is not None,
                "enabled": req.enabled, "detail": detail}

    # -- memory brain diffs / observer / wiring / benchmark ------------
    @router.post("/memory-brain/consolidation/propose",
                 dependencies=[Depends(auth)])
    def consolidation_propose() -> dict:
        return panel.memory_brain.propose_consolidation()

    @router.post("/memory-brain/consolidation/{diff_id}/decide",
                 dependencies=[Depends(auth)])
    def consolidation_decide(diff_id: str,
                                   req: ApprovalDecide) -> dict:
        if req.decision not in ("once", "always", "deny"):
            raise HTTPException(
                422, "decision must be once|always|deny")
        if req.decision != "deny":
            _blocked = _execution_block_reason(panel)
            if _blocked:
                raise HTTPException(409, _blocked)
        return panel.memory_brain.decide_consolidation(
            diff_id, approved=req.decision in ("once", "always"))

    @router.post("/memory-brain/core/propose",
                 dependencies=[Depends(auth)])
    def core_propose(req: CommandSubmit) -> dict:
        name, _, text = req.text.partition(":")
        return panel.memory_brain.propose_core_block(
            name.strip() or "human", text.strip())

    @router.post("/memory-brain/core/{proposal_id}/decide",
                 dependencies=[Depends(auth)])
    def core_decide(proposal_id: str,
                          req: ApprovalDecide) -> dict:
        if req.decision not in ("once", "always", "deny"):
            raise HTTPException(
                422, "decision must be once|always|deny")
        if req.decision != "deny":
            _blocked = _execution_block_reason(panel)
            if _blocked:
                raise HTTPException(409, _blocked)
        return panel.memory_brain.decide_core_block(
            proposal_id, approved=req.decision in ("once", "always"))

    @router.post("/memory-brain/extract",
                 dependencies=[Depends(auth)])
    def memory_extract(req: CommandSubmit) -> dict:
        _blocked = _execution_block_reason(panel)
        if _blocked:
            raise HTTPException(409, _blocked)
        if not _setting_bool(panel.profile.settings or {},
                             "memory.learn_preferences",
                             default=True):
            return {"status": "disabled", "added": [],
                    "skipped": [],
                    "detail": "preference learning is off in "
                              "Settings (memory."
                              "learn_preferences); nothing "
                              "extracted or stored"}
        return panel.memory_brain.extract_add_only(req.text)

    @router.get("/wiring", dependencies=[Depends(auth)])
    def wiring(request: Request):
        # In-memory status, computed fresh (kill_tripped is
        # immediate); ETag saves the unchanged body only.
        return _conditional_json(
            request, {"wiring": panel.wiring_status()})

    @router.get("/router/local", dependencies=[Depends(auth)])
    def router_local() -> dict:
        # Read-only snapshot: a GET must never probe loopback
        # services or attach/detach memory models (a cross-site
        # top-level navigation carries no Origin for the guard
        # to refuse).  Probing is POST /router/local/probe,
        # behind the origin+auth guard for non-GET requests.
        local = getattr(panel, "local_models", None)
        if not isinstance(local, dict):
            local = {"status": "unknown"}
        memory_models = local.get("memory_models")
        if not isinstance(memory_models, dict):
            memory_models = {"embedder": None, "reranker": None,
                             "detached": []}
        return {"local": dict(local),
                "memory_models": memory_models}

    @router.post("/router/local/probe",
                 dependencies=[Depends(auth)])
    async def router_local_probe() -> dict:
        _blocked = _execution_block_reason(panel)
        if _blocked:
            raise HTTPException(409, _blocked)
        from friday.wiring import (
            attach_memory_models, detect_local_models)
        from starlette.concurrency import run_in_threadpool
        result = await run_in_threadpool(
            detect_local_models, panel.router_service)
        panel.local_models = {"status": "ready", **result}
        # A refresh that finds (or loses) a local embedder /
        # reranker applies to the panel brain immediately,
        # in the threadpool so the event loop never waits on
        # the attach lock. Failures are typed in the status.
        try:
            memory_models = await run_in_threadpool(
                attach_memory_models, panel.router_service,
                panel.memory_brain, panel.local_models)
        except Exception as exc:
            memory_models = {
                "embedder": None, "reranker": None,
                "detached": [],
                "embedder_error": _typed_error(exc)}
        panel.local_models = {
            **panel.local_models,
            "memory_models": memory_models}
        return {"local": panel.local_models,
                "memory_models": memory_models}

    @router.post("/observer/run-once", dependencies=[Depends(auth)])
    def observer_once() -> dict:
        settings = panel.profile.settings or {}
        _blocked = _execution_block_reason(panel)
        if _blocked:
            return {"status": "killed"
                    if _kill_tripped(panel) else "unknown",
                    "detail": _blocked}
        # people.observation_mode drives the real planner: the
        # plan (preview-only vs open-changed, caps, refusals) is
        # what a run would do, and is returned either way so the
        # mode is observable, never a dead toggle.
        from friday.memory_import.observer import plan_observation
        mode = str(settings.get("people.observation_mode")
                   or "preview_only")
        plan = plan_observation(
            messaging_enabled=panel.profile.is_enabled(
                "messaging"),
            learning_enabled=_setting_bool(
                settings, "people.learning_enabled"),
            risk_accepted=_setting_bool(
                settings, "people.gui_observation_risk_accepted"),
            mode=mode)
        if not plan.allowed:
            status = ("toggle_off"
                      if not panel.profile.is_enabled("messaging")
                      else "consent_off"
                      if not _setting_bool(
                          settings, "people.learning_enabled")
                      else "risk_not_accepted"
                      if not _setting_bool(
                          settings,
                          "people.gui_observation_risk_accepted")
                      else "refused")
            return {"status": status, "plan": plan.to_dict(),
                    "detail": "; ".join(plan.refusals)}
        surface = getattr(panel.operator, "surface", None)
        if surface is None or not callable(
                getattr(surface, "observe", None)):
            panel.observer_state = {
                "running": False,
                "last": "plan only; no observation was run "
                        "(no surface attached)",
                "mode": plan.mode}
            return {"status": "plan_only",
                    **panel.observer_state,
                    "plan": plan.to_dict()}
        # Live read (observer41): preview-only snapshot of the
        # already-open messaging page, consent re-checked per
        # chat, candidates to the review store, nothing sent.
        # open_changed stays honest-off on this surface.
        from friday.memory_import.observer import (
            ObservationSurfaceAdapter, candidate_sink,
            run_observation)

        def _consent(platform=""):
            live = panel.profile.settings or {}
            if _execution_block_reason(panel):
                return False
            if not panel.profile.is_enabled("messaging"):
                return False
            if not _setting_bool(live, "people.learning_enabled"):
                return False
            if not _setting_bool(
                    live, "people.gui_observation_risk_accepted"):
                return False
            if platform in ("whatsapp", "instagram") and \
                    not _setting_bool(
                        live, f"memory.domain_{platform}"):
                return False
            return True

        if not panel._observer_lock.acquire(blocking=False):
            return {"status": "already_running",
                    "detail": "an observation run is already "
                              "in progress",
                    "plan": plan.to_dict()}
        try:
            panel.observer_state = {"running": True,
                                    "last": None,
                                    "mode": plan.mode}
            result = run_observation(
                surface=ObservationSurfaceAdapter(surface),
                sink=candidate_sink(panel.memory_import),
                consent=_consent, mode=plan.mode)
        finally:
            panel._observer_lock.release()
        panel.observer_state = {
            "running": False, "last": result["detail"],
            "mode": plan.mode,
            "chats_read": result["chats_read"],
            "messages_read": result["messages_read"],
            "platform": result["platform"]}
        return {"status": result["status"],
                **panel.observer_state,
                "detail": result["detail"],
                "plan": plan.to_dict()}

    @router.get("/benchmark/agent-desktop",
                dependencies=[Depends(auth)])
    def agent_desktop_benchmark() -> dict:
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
    def modes(mode: str = "operator") -> dict:
        if len(mode) > 64:
            raise HTTPException(422, "mode name too long")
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
        # Same shared command-slot bound as /command and the
        # legacy lane; control intents bypass it.
        slots, acquired = _acquire_command_slot(
            ctx, panel, req.text.strip())
        if not acquired:
            raise HTTPException(
                409, "busy: too many commands in flight; "
                     "try again shortly")
        try:
            # Threadpool: long conversation/model work must not
            # block the event loop (kill/pause stay reachable).
            from starlette.concurrency import run_in_threadpool
            return await run_in_threadpool(
                panel.conversation.handle, req.text.strip(),
                session=req.session or "chat",
                source=req.source or "chat")
        finally:
            _release_command_slot(slots)

    @router.get("/briefing", dependencies=[Depends(auth)])
    def briefing() -> dict:
        return {"briefing": panel.briefing()}

    @router.get("/daemon", dependencies=[Depends(auth)])
    def daemon_status() -> dict:
        return {"daemon": panel.daemon.status(),
                "orb": panel.daemon.orb_status()}

    @router.post("/daemon/{action}", dependencies=[Depends(auth)])
    def daemon_action(action: str) -> dict:
        actions = {"pause": panel.daemon.pause,
                   "resume": panel.daemon.resume,
                   "kill": panel.daemon.kill,
                   "reset-kill": panel.daemon.reset_kill,
                   "reset_kill": panel.daemon.reset_kill}
        if action not in actions:
            raise HTTPException(404, "unknown daemon action")
        return {"daemon": actions[action](source="panel")}

    @router.get("/abilities", dependencies=[Depends(auth)])
    def abilities() -> dict:
        return panel.abilities.status_view()

    @router.get("/abilities/{ability_id}",
                dependencies=[Depends(auth)])
    def ability_status(ability_id: str) -> dict:
        status = panel.abilities.status(ability_id)
        if status.get("state") == "unknown":
            raise HTTPException(404, "unknown ability")
        return status

    @router.post("/abilities/{ability_id}/load",
                 dependencies=[Depends(auth)])
    def ability_load(ability_id: str) -> dict:
        """Production caller for AbilityRegistry.load() (Stream E
        #7): lazy-loads the adapter, honest refusal when the
        toggle is off / not installed / interface-only. Loading
        never downloads anything."""
        _blocked = _execution_block_reason(panel)
        if _blocked:
            raise HTTPException(409, _blocked)
        try:
            adapter = panel.abilities.load(ability_id)
        except KeyError:
            raise HTTPException(404, "unknown ability")
        except PermissionError as exc:
            raise HTTPException(403, _exc_detail(exc))
        except Exception as exc:  # AbilityUnavailable etc.
            raise HTTPException(409, _exc_detail(exc))
        if adapter is None:
            raise HTTPException(
                409, "ability loader returned no adapter; "
                "not loaded")
        return {"id": ability_id, "loaded": True,
                "adapter": type(adapter).__name__,
                "status": panel.abilities.status(ability_id)}

    @router.get("/terminal/system", dependencies=[Depends(auth)])
    def terminal_system() -> dict:
        return {"system": panel.terminal.system_info(),
                "processes": panel.terminal.processes(limit=20)}

    @router.post("/terminal", dependencies=[Depends(auth)])
    def terminal_run(req: TerminalRun) -> dict:
        _blocked = _execution_block_reason(panel)
        if _blocked:
            raise HTTPException(409, _blocked)
        # Client-supplied `approved` is IGNORED (B-C1): approval is
        # a server-side exact-bound inbox decision.
        from friday.terminal.runner import parse_command_string
        try:
            argv = parse_command_string(req.command)
        except ValueError as exc:
            # A parser-refused command (chaining, elevation,
            # unparseable) is refused outright: it must not
            # become an approval the inbox could bless, and
            # argv must never be unbound downstream.
            return {"result": {
                "ok": False, "classification": "refused",
                "detail": "terminal parser refused the "
                          "command (" + _exc_detail(exc)
                          + "); not run and not approvable"}}
        try:
            cls = panel.terminal.classify(argv)
        except ValueError as exc:
            return {"result": {
                "ok": False, "classification": "refused",
                "detail": "terminal classification failed ("
                          + _typed_error(exc) + "); not run"}}
        # Full command, never a prefix: a standing rule for
        # one command must not match another sharing its
        # first 80 characters.
        decision = panel.gate.check(
            "coding", f"terminal:{req.command}")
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
            # Preview-bound approval (crazy184): the digest
            # of the exact script content shown to the
            # approver is kept beside the approval; a script
            # swapped before the decision refuses at run.
            _preview = None
            try:
                _preview = panel.terminal.preview(argv)
            except Exception:  # noqa: BLE001 - advisory
                _preview = None
            _script = (_preview or {}).get("script") or {}
            _desc = req.command
            if _script.get("preview"):
                _desc += (
                    f"\nScript preview "
                    f"({_script.get('path', '')}, sha256 "
                    f"{str(_script.get('sha256', ''))[:12]}):\n"
                    + str(_script["preview"])[:800])
            # Crazy285: bind the exact detail the card
            # shows (command + script preview), not the
            # bare command -- binding the command while the
            # detail carried the preview made every
            # script-preview approval undecidable.
            approval = Approval(
                uuid.uuid4().hex[:12], "coding", action,
                _desc, None,
                binding=exact_approval_binding(
                    action, None, _desc,
                    toggle="coding"))
            approval = panel._add_approval(approval)
            if _preview is not None:
                panel.__dict__.setdefault(
                    "_terminal_preview_digests", {}
                )[approval.id] = _preview.get("digest")
            panel.orb_state = OrbState.WAITING
            persisted = panel.persist_inbox()
            from friday.overlay.privacy import command_label
            _tid = panel.progress.create_task(
                command_label(argv or [req.command]),
                lane="terminal", kind="terminal")
            panel.progress.waiting_approval(
                _tid, approval_id=approval.id,
                detail="Waiting for your approval")
            return {"result": {
                "ok": False, "classification": "approval",
                "detail": "needs exact approval in inbox"
                          + ("" if persisted else
                             " (warning: approval held in "
                             "memory only; saving it failed: "
                             + getattr(
                                 panel,
                                 "_inbox_persist_error", "")
                             + ")"),
                "approval_id": approval.id},
                "persisted": persisted,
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
        # Deterministic desktop routine for this goal, executed
        # on the real surface with its own verification.
        from friday.human.desktop_routines import (
            match_desktop_command,
            preferred_apps_from_settings)
        plan = match_desktop_command(
            goal, preferred_apps=preferred_apps_from_settings(
                panel.profile.settings or {}))
        if plan is not None and panel.operator is None:
            raise RuntimeError(panel.surface_status)
        if plan is not None and panel.operator is not None:
            result = panel.operator.run(
                goal, plan.toggle, list(plan.steps),
                **panel._operator_replan_kw(
                    plan.toggle, list(plan.steps)))
            if result.ok is True and result.steps:
                return result.steps[-1].evidence or result.detail \
                    or "routine finished"
            if result.ok is True:
                raise RuntimeError(
                    "desktop routine reported ok with no steps; "
                    "no evidence to claim done")
            raise RuntimeError(
                result.detail or "desktop routine failed")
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


def _task_answer(task: PanelTask) -> str:
    """Spoken/display answer for an async task submission. The
    operator path used to return no answer at all, which voice
    and the text harness read as an empty reply."""
    if task.status in ("queued", "running"):
        # A queued task with a reason (surface unavailable,
        # paused) must say so; "On it" masked the typed error
        # detail in the harness answer (fix87).
        _result = str(getattr(task, "result", "") or "").strip()
        if task.status == "queued" and _result:
            return f"Queued: {_result}"
        return f"On it: {task.goal}"
    if task.status == "waiting_approval":
        return f"That needs your approval first: {task.goal}"
    if task.status == "done":
        return "Done."
    if task.status == "unverified":
        return ("I did that, but could not verify it worked: "
                + (task.result or task.goal))
    return "That did not work: " + (task.result or task.status)


def _infer_toggle(panel: PanelState, goal: str) -> str:
    # Planner grammar first (it owns the broader compound
    # shapes and their toggles: Notepad write+save is files,
    # Gmail is email); basic desktop routines are the fallback
    # for shapes it does not parse.
    heuristic = panel.planner.heuristic_plan(goal) \
        if hasattr(panel.planner, "heuristic_plan") else None
    if heuristic is not None and heuristic.steps:
        return heuristic.toggle
    from friday.human.desktop_routines import match_desktop_command
    desktop = match_desktop_command(goal)
    if desktop is not None:
        return desktop.toggle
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


def _persist_task_state(panel: PanelState,
                        task: PanelTask) -> bool:
    """Persist inbox and mark the task when it is not durable,
    so a returned task never implies restart-survival it does
    not have."""
    persisted = panel.persist_inbox()
    if not persisted:
        task.evidence["persisted"] = False
        task.evidence["persist_error"] = getattr(
            panel, "_inbox_persist_error", "")
    return persisted


def _execute_task(panel: PanelState, ctx, task: PanelTask,
                  *, preapproved: bool = False) -> None:
    preapproved = preapproved is True
    if ctx is not None:
        # Remembered so a paused-queued task can be re-driven
        # on resume with the same bridge context.
        panel._task_ctx = ctx
    bridge = getattr(ctx, "bridge", None)
    def run() -> None:
        # Atomic begin: a terminal task (killed by cleanup,
        # done, denied) is never resurrected or rerun, even
        # after a kill reset; a tripped kill kills it here.
        _begin = _begin_task_execution(panel, task)
        if _begin == "terminal":
            return
        if _begin == "paused":
            # Mark exactly this shape for resume re-drive:
            # this executor thread is about to end, so
            # without the marker (and daemon resume calling
            # resume_paused_tasks) the task wedges queued
            # forever. No-surface/restart-queued tasks carry
            # no marker and are never silently executed.
            if isinstance(task.evidence, dict):
                task.evidence["paused_queued"] = True
            try:
                panel.progress.note(
                    task.id, task.result, state="queued")
            except Exception as exc:
                task.evidence["progress_error"] = \
                    _log_swallowed("paused task progress", exc)
            _persist_task_state(panel, task)
            return
        if _begin == "killed":
            try:
                panel.progress.task_error(
                    task.id, error="kill switch tripped",
                    state="killed")
            except Exception as exc:
                task.evidence["progress_error"] = \
                    _log_swallowed("killed task progress", exc)
            _persist_task_state(panel, task)
            return
        if isinstance(task.evidence, dict):
            task.evidence.pop("paused_queued", None)
        try:
            panel.task_ledger.record(task.id, "running", task.goal)
        except Exception as exc:
            _log_swallowed("task ledger running", exc)
        try:
            panel.progress.task_started(task.id)
        except Exception as exc:
            task.evidence["progress_error"] = _log_swallowed(
                "task progress start", exc)
        try:
            if panel.operator is not None:
                from friday.human.desktop_routines import (
                    match_desktop_command,
                    preferred_apps_from_settings)
                desktop = match_desktop_command(
                    task.goal,
                    preferred_apps=preferred_apps_from_settings(
                        panel.profile.settings or {}))
                if desktop is not None:
                    # Basic desktop/media/app command: run the
                    # deterministic routine directly on this
                    # task's progress id. No model planner, no
                    # duplicate progress task, approval honoured
                    # exactly once via preapproved.
                    result = run_operator(
                        panel.operator, task.goal, desktop.toggle,
                        list(desktop.steps), task_id=task.id,
                        preapproved=preapproved,
                        **panel._operator_replan_kw(
                            desktop.toggle,
                            list(desktop.steps)))
                    task.evidence = {
                        "routine": desktop.routine,
                        "operator": result.to_dict()}
                    _claim_task_outcome(panel, task, (
                        "done" if result.ok is True
                        else "unverified"
                        if result.status == "unverified"
                        else "waiting_approval"
                        if result.status == "needs_approval"
                        else result.status
                        if result.status in ("denied", "killed",
                                             "queued")
                        else "error"), (
                        result.steps[-1].evidence
                        if result.ok is True and result.steps
                        else result.detail or result.status))
                else:
                    # Broader goal: planner grammar (multi-app,
                    # Brave/YouTube/Chrome/Instagram/WhatsApp/
                    # Gmail, Notepad write+save) then model, all
                    # under this task's one progress id.
                    import asyncio
                    panel._exec_ctx.task_id = task.id
                    panel._exec_ctx.preapproved = preapproved
                    token = _CURRENT_TASK_ID.set(task.id)
                    try:
                        def _note_queued(_tid=task.id):
                            panel.progress.note(
                                _tid,
                                "Queued behind another task",
                                state="queued")
                        # Injected agents predating the
                        # on_waiting callback must still run:
                        # passing it unconditionally raised
                        # TypeError before their body (and any
                        # kill cleanup inside it) ever ran.
                        import inspect as _inspect
                        _run_goal = panel.agents.run_goal
                        try:
                            _params = _inspect.signature(
                                _run_goal).parameters
                            _accepts = "on_waiting" in _params \
                                or any(
                                    p.kind is
                                    _inspect.Parameter.VAR_KEYWORD
                                    for p in _params.values())
                        except (TypeError, ValueError):
                            _accepts = True
                        outcome = asyncio.run(
                            _run_goal(
                                task.goal, task_id=task.id,
                                **({"on_waiting": _note_queued}
                                   if _accepts else {})))
                    finally:
                        _CURRENT_TASK_ID.reset(token)
                        panel._exec_ctx.task_id = ""
                        panel._exec_ctx.preapproved = False
                    _state = outcome.get("state")
                    task.evidence = _state if isinstance(
                        _state, dict) else {}
                    _result = task.evidence.get("result") or {}
                    if not isinstance(_result, dict):
                        _result = {}
                    outcome_status = outcome.get("status")
                    _claim_task_outcome(panel, task, (
                        "done" if outcome.get("verified") is True
                        and outcome_status in (
                            None, "done", "completed", "verified",
                            "success", "ok")
                        else "unverified"
                        if outcome_status == "unverified"
                        else "waiting_approval"
                        if outcome_status == "needs_approval"
                        else outcome_status
                        if outcome_status in ("denied", "killed",
                                              "queued")
                        else "error"), str(
                        outcome.get("detail")
                        or _result.get("detail")
                        # Never the plan rationale: it is not
                        # an outcome, and as task.result it
                        # read as "That did not work: close
                        # and reopen saved file" beside a
                        # conclusively reopened file (fix94).
                        or "task ended without a verified "
                           "outcome"))
            elif bridge is not None and hasattr(bridge, "process"):
                result = bridge.process(
                    command=task.goal, wake_word=False,
                    context={"memory": panel.recall_context(
                        task.goal)})
                _bridge_ok = getattr(result, "ok", None)
                _bridge_status = getattr(result, "status", None)
                _bridge_done = (
                    getattr(result, "handled", True) is True
                    and (_bridge_ok is None or _bridge_ok is True)
                    and _bridge_status in (
                        None, "done", "completed", "ok")
                    and not getattr(result, "error", None))
                _claim_task_outcome(panel, task, (
                    "done" if _bridge_done else "error"),
                    str(getattr(result, "response", "") or
                        getattr(result, "error", "") or
                        "bridge returned no completed outcome"))
            else:
                # Queued honestly (no surface/bridge): still fall
                # through so the progress note + ledger record
                # happen; the old bare return skipped both.
                _claim_task_outcome(
                    panel, task, "queued", panel.surface_status)
            panel.orb_state = OrbState.ERROR \
                if task.status == "killed" else OrbState.IDLE
            # The operator already finished this same progress
            # card when it ran the steps; these calls are the
            # terminal record for paths that never reached it
            # (empty plan, queued, bridge) and are sticky no-ops
            # on an already-terminal card.
            if task.status == "done":
                panel.progress.task_done(task.id, detail="Done",
                                         verified=True)
            elif task.status == "unverified":
                panel.progress.task_done(
                    task.id, detail="Done, but not verified",
                    verified=False)
            elif task.status == "waiting_approval":
                panel.progress.waiting_approval(
                    task.id, detail=task.result)
            elif task.status in ("denied", "killed"):
                panel.progress.task_error(task.id,
                                          error=task.result,
                                          state=task.status)
            elif task.status == "error":
                panel.progress.task_error(task.id, error=task.result)
            elif task.status == "queued":
                panel.progress.note(task.id, task.result,
                                    state="queued")
        except Exception as exc:
            # A late failure after kill cleanup stays killed.
            _claim_task_outcome(
                panel, task, "error", _typed_error(exc))
            panel.orb_state = OrbState.ERROR
            try:
                if task.status == "killed":
                    panel.progress.task_error(
                        task.id, error=task.result,
                        state="killed")
                else:
                    panel.progress.task_error(
                        task.id, error=task.result)
            except Exception as progress_exc:
                task.evidence["progress_error"] = \
                    _log_swallowed("task progress error",
                                   progress_exc)
            # Repair diagnosis on runtime errors, governed.
            if task.status == "error":
                try:
                    from friday.repair import diagnose
                    diagnosis = diagnose(task.result)
                    panel.repair_audit.record(
                        "task_error_diagnosis",
                        fingerprint=diagnosis.fingerprint,
                        category=diagnosis.kind)
                    task.evidence["repair_diagnosis"] = \
                        diagnosis.to_dict()
                except Exception as diag_exc:
                    _log_swallowed(
                        "task error diagnosis", diag_exc)
        # Lifecycle guarantee: this thread is the task's only
        # executor, so when it ends the task + its progress card
        # must be terminal or honestly parked (queued /
        # waiting_approval).  A path that left either "running"
        # is finished as an error here instead of wedging the
        # card at a stale fraction and masking later tasks.
        if task.status in ("running", "submitted", ""):
            _claim_task_outcome(panel, task, "error",
                                task.result or (
                                    "task ended without a "
                                    "terminal outcome"))
            panel.orb_state = OrbState.ERROR
        try:
            _card = panel.progress.get(task.id)
            if _card is not None and _card.get("state") not in (
                    "done", "error", "denied", "killed",
                    "interrupted", "unverified",
                    "waiting_approval", "blocked", "queued"):
                if task.status == "done":
                    panel.progress.task_done(
                        task.id, detail="Done", verified=True)
                elif task.status == "unverified":
                    panel.progress.task_done(
                        task.id, detail="Done, but not verified",
                        verified=False)
                elif task.status in ("denied", "killed"):
                    panel.progress.task_error(
                        task.id, error=task.result,
                        state=task.status)
                elif task.status == "waiting_approval":
                    panel.progress.waiting_approval(
                        task.id, detail=task.result)
                elif task.status == "queued":
                    panel.progress.note(task.id, task.result,
                                        state="queued")
                else:
                    panel.progress.task_error(
                        task.id,
                        error=task.result or "task failed")
        except Exception as exc:
            # Card may stay non-terminal; the task record
            # itself names the progress failure.
            task.evidence["progress_error"] = _log_swallowed(
                "task lifecycle progress", exc)
        try:
            panel.task_ledger.record(task.id, task.status,
                                     task.result[:200])
        except Exception as exc:
            _log_swallowed("task ledger terminal", exc)
        # Terminal/parked state must survive restart, or a
        # finished task resurrects as queued work.
        _persist_task_state(panel, task)
    # Single-flight per task id: a second execute of the
    # same task (double decide, duplicate submit) must not
    # run the goal twice on two workers.
    _exec_lock = getattr(panel, "_executing_lock", None)
    if _exec_lock is None:
        _exec_lock = panel._executing_lock = threading.Lock()
        panel._executing_tasks = set()
    with _exec_lock:
        if task.id in panel._executing_tasks:
            return
        panel._executing_tasks.add(task.id)
    _run_inner = run

    def run() -> None:  # noqa: F811 - wraps _run_inner
        try:
            _run_inner()
        finally:
            with _exec_lock:
                panel._executing_tasks.discard(task.id)
            # Resume raced this thread's paused-queued exit:
            # the resume hook's re-drive was single-flighted
            # away while the marker still stands and pause is
            # now off, so re-drive here or the task wedges.
            if task.status == "queued" and isinstance(
                    task.evidence, dict) and \
                    task.evidence.get("paused_queued") is True \
                    and not _paused(panel) \
                    and not _paused_unknown(panel) \
                    and not _kill_blocked(panel):
                _execute_task(panel, ctx, task,
                              preapproved=preapproved)

    executor = getattr(panel, "_task_executor", None)
    if executor is None:  # panel double without __init__
        from concurrent.futures import ThreadPoolExecutor
        executor = panel._task_executor = ThreadPoolExecutor(
            max_workers=4, thread_name_prefix="jarvis-task")
    try:
        executor.submit(run)
    except RuntimeError:
        # Executor shut down (process teardown): run inline on a
        # daemon thread rather than dropping the task silently.
        threading.Thread(target=run, daemon=True).start()


def _run_overlay_demo(panel: PanelState) -> str:
    """Cursor/progress demo sequence on a background thread.
    One demo at a time: repeat calls return the running demo's
    id instead of spawning unbounded demo threads."""
    existing = getattr(panel, "_overlay_demo_thread", None)
    if existing is not None and existing.is_alive():
        return panel._overlay_demo_id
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

    thread = threading.Thread(target=run, daemon=True,
                              name="jarvis-overlay-demo")
    panel._overlay_demo_thread = thread
    panel._overlay_demo_id = task_id
    thread.start()
    return task_id


def _new_panel_task_id() -> str:
    """Generated task id that is never PII-shaped as a whole.

    A bare uuid hex slice can be all digits (~0.3% at 12
    chars), which reads as a phone/account number and is
    refused as a progress-card id; regenerate those so a
    generated identity is never the reason a queued task
    loses its card (crazy171)."""
    while True:
        tid = uuid.uuid4().hex[:12]
        if not tid.isdigit():
            return tid


def _submit_task(panel: PanelState, ctx, goal: str,
                 toggle: str = "",
                 task_id: str = "") -> PanelTask:
    """Governed task submission (#3): toggles, approvals and kill
    govern bridge/operator/agent paths. Denied gate creates no
    approval; approval-needed creates a linked inbox entry and
    waits; kill marks tasks killed.  ``task_id`` reuses the
    progress card created at command entry (one card)."""
    from friday.secrets_text import contains_secret
    if task_id:
        with panel._inbox_lock:
            existing = panel.tasks.get(task_id)
        if existing is not None:
            # One card, one task: a duplicate submit with
            # the same id returns the existing task instead
            # of overwriting it and executing twice. This
            # precedes even the secret lane, whose denied
            # card must not replace a live task of that id.
            return existing
    if contains_secret(goal):
        task = PanelTask(task_id or _new_panel_task_id(),
                         "[redacted secret-bearing task]")
        task.status = "denied"
        task.result = ("secret value in task text; refused and "
                       "not queued (use credential broker)")
        panel._add_task(task)
        _persist_task_state(panel, task)
        try:
            # The progress label is shown/logged: never the
            # raw secret-bearing goal.
            created = panel.progress.create_task(
                "[redacted secret-bearing task]",
                task_id=task.id, lane="foreground",
                kind="operator")
            if not created:
                task.evidence["progress_error"] = (
                    "progress tracker at capacity; no "
                    "progress card for this task")
            else:
                panel.progress.task_error(
                    task.id, error=task.result, state="denied")
        except Exception as exc:
            task.evidence["progress_error"] = _log_swallowed(
                "secret task progress", exc)
        return task
    # Duplicate check and insertion are one atomic claim:
    # checking, releasing the lock, then adding let a
    # concurrent double-submit (double-click/retry burst)
    # pass the check in every thread and queue N copies of
    # the same goal, each of which would execute.
    inferred_toggle = toggle or _infer_toggle(panel, goal)
    with panel._inbox_lock:
        if task_id and task_id in panel.tasks:
            return panel.tasks[task_id]
        # Progress card is the live truth: a task cancelled
        # via conversation is killed there while its panel
        # row may still read queued; that zombie must not
        # dedupe a genuine repeat after cancel.
        _terminal = {}
        try:
            for _row in panel.progress.snapshot()["tasks"]:
                if _row.get("state") in (
                        "killed", "done", "error", "denied",
                        "cancelled", "canceled"):
                    _terminal[str(_row.get("id"))] = \
                        _row.get("state")
        except Exception as exc:
            # Unreadable progress snapshot: no terminal
            # states are invented, and the failure is
            # named rather than silently swallowed.
            _log_swallowed("terminal task snapshot", exc)
            _terminal = {}
        for _t in panel.tasks.values():
            if _t.id in _terminal and _t.status in (
                    "queued", "running", "waiting_approval",
                    "paused", "blocked", "cancelling"):
                _t.status = _terminal[_t.id]
        duplicate = next(
            (t for t in panel.tasks.values()
             if _dedupe_norm(t.goal) == _dedupe_norm(goal)
             and t.status in (
                 "queued", "running", "waiting_approval",
                 "paused", "blocked", "cancelling")
             and t.id != task_id), None)
        task = None
        if duplicate is None:
            task = PanelTask(
                task_id or _new_panel_task_id(), goal)
            task.toggle = inferred_toggle
            panel.tasks[task.id] = task
    if duplicate is not None:
        # Panel double-click / retry of the identical goal
        # while it is still active: one task, not two queued
        # copies that would both execute. A repeat after the
        # first reaches a terminal state is a new task.
        if task_id:
            try:
                panel.progress.task_error(
                    task_id,
                    error="duplicate of active task "
                          + duplicate.id
                          + "; not queued twice",
                    state="denied")
            except Exception as exc:
                _log_swallowed("duplicate task progress", exc)
        return duplicate
    if task.toggle not in TOGGLES:
        task.status = "denied"
        task.result = "unknown toggle; refusing to run ungated"
        _persist_task_state(panel, task)
        return task
    _persist_task_state(panel, task)
    try:
        panel.task_ledger.record(task.id, "submitted", goal)
    except Exception as exc:
        _log_swallowed("task ledger submitted", exc)
    try:
        created = panel.progress.create_task(
            goal, task_id=task.id, lane="foreground",
            kind="operator")
        if not created and panel.progress.get(task.id) is None:
            task.evidence["progress_error"] = (
                "progress tracker at capacity; no progress "
                "card for this task")
    except Exception as exc:
        task.evidence["progress_error"] = _log_swallowed(
            "task progress create", exc)
    # Crazy338: a read-only settings-state read stays
    # responsive behind kill (approval lane below, and
    # decide-time execution remains kill-gated); every
    # other task is still marked killed here.
    _state_read = False
    try:
        from friday.conversation.parser import (
            parse as _parse_goal)
        _gp = _parse_goal(goal)
        _state_read = (
            _gp.intent == "operator_task"
            and not _gp.consequential and not _gp.needs
            and _gp.slots.get("state_read") is True)
    except Exception as exc:
        _log_swallowed("readonly read parse", exc)
    if _kill_blocked(panel) and not _state_read:
        task.status = "killed"
        task.result = ("kill switch tripped"
                       if _kill_tripped(panel) else
                       "kill switch state unknown; "
                       "task not run")
        panel.progress.task_error(task.id, error=task.result,
                                  state="killed")
        _persist_task_state(panel, task)
        return task
    decision = panel.gate.check(task.toggle, f"task:{goal}")
    if not decision.allowed and not decision.needs_approval:
        task.status = "denied"
        task.result = decision.reason
        try:
            panel.task_ledger.record(
                task.id, "denied", decision.reason)
        except Exception as exc:
            _log_swallowed("task ledger denied", exc)
        panel.progress.task_error(task.id, error=decision.reason,
                                  state="denied")
        _persist_task_state(panel, task)
        return task
    if decision.needs_approval:
        from friday.mechanisms import exact_approval_binding
        from friday.conversation.parser import _AMOUNT
        _m = _AMOUNT.search(goal)
        # _AMOUNT groups: rupees+paise | currency | rupees
        # (crazy262): reading only groups 1/2 crashed on a
        # plain "pay 100 rupees" goal (group 4) whenever an
        # approved confirm submitted it for approval.
        _amount = None
        if _m:
            _g = _m.groups()
            if _g[0] is not None:
                _amount = float(_g[0].replace(",", "")) + \
                    float(_g[1] or 0) / 100.0
            else:
                _raw_amt = next(
                    (g for g in _g[2:] if g is not None), None)
                if _raw_amt is not None:
                    _amount = float(_raw_amt.replace(",", ""))
        if _amount is not None and not math.isfinite(_amount):
            _amount = None
        approval = Approval(
            uuid.uuid4().hex[:12], task.toggle, f"task:{goal}",
            goal, _amount, task_id=task.id,
            binding=exact_approval_binding(
                f"task:{goal}", _amount, goal,
                toggle=task.toggle, task_id=task.id))
        approval = panel._add_approval(approval)
        task.approval_id = approval.id
        task.status = "waiting_approval"
        panel.orb_state = OrbState.WAITING
        panel.progress.waiting_approval(
            task.id, approval_id=approval.id,
            detail="Waiting for your approval")
        panel.cursor.intent(task.id, "approval", None,
                            label="Needs you", delivery="none")
        # The approval + waiting state were created after
        # the submit-time persist; without this a restart
        # loses the approval and resurrects the task queued.
        _persist_task_state(panel, task)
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
        _persist_task_state(panel, task)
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
    async def panel_page(request: Request):
        # Conditional GET: FileResponse already emits a stat
        # ETag but Starlette does not answer If-None-Match, so
        # every shell/panel load re-sent the whole page.
        # ``no-cache`` = store but always revalidate: an
        # updated panel.html is picked up on the next load,
        # an unchanged one costs a 304 with no body.  The page
        # carries no secrets and no key (API calls still auth
        # separately), so this changes no auth semantics.
        headers = {
            # frame-ancestors: the Tauri shell embeds this page
            # in an iframe; allow exactly its origins (plus
            # self), never *. No X-Frame-Options here: DENY
            # would override and re-break the shell panel; API
            # routes keep DENY via the app middleware.
            "Content-Security-Policy": (
                "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                "connect-src 'self'; object-src 'none'; "
                "base-uri 'none'; frame-ancestors 'self' "
                "https://tauri.localhost http://tauri.localhost "
                "tauri://localhost"),
            "X-Content-Type-Options": "nosniff",
            # No X-Frame-Options: DENY/SAMEORIGIN would block
            # the Tauri shell iframe; CSP frame-ancestors
            # above is the allowlist (self + shell origins).
            "Referrer-Policy": "no-referrer",
            "Cache-Control": "no-cache",
        }
        try:
            stat = UI_FILE.stat()
        except OSError:
            # Let FileResponse raise its honest missing-file
            # error rather than fabricating a 304/empty page.
            return FileResponse(UI_FILE, media_type="text/html",
                                headers=headers)
        # Same stat ETag Starlette's FileResponse emits, so a
        # validator cached from an older build still matches.
        etag = '"' + hashlib.md5(
            f"{stat.st_mtime}-{stat.st_size}".encode()
        ).hexdigest() + '"'
        headers["ETag"] = etag
        if _etag_matches(request.headers.get("if-none-match", ""),
                         etag):
            return Response(status_code=304,
                                headers=headers)
        return FileResponse(UI_FILE, media_type="text/html",
                            headers=headers)

    return router
