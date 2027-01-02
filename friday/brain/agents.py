"""Multi-agent where it measurably helps, one JARVIS on the surface.

Roles: planner (decompose), executor (GUI, serialised -- one pair
of hands on one laptop), verifier (evidence check), memory curator
(record what happened). Research fans out in parallel because
reading is parallel-safe; GUI actions never do, because two agents
fighting over one cursor is how tasks break.

Every stage checkpoints to SQLite in the profile folder, so a
crash, reboot or laptop sleep mid-task resumes from the last
completed stage instead of starting over or pretending.
"""

from __future__ import annotations

import asyncio
import json
import math
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

STAGES = ("plan", "execute", "verify", "curate")

_MAX_STATE_CHARS = 100_000
_MAX_GOAL_CHARS = 4000


from friday.verdict import EXTENDED_FAILURE_STATUSES as _FAILURE_STATUSES
from friday.verdict import canon as _canon
from friday.verdict import claim_ok as _claim_ok  # noqa: F401  re-exported
from friday.verdict import flag_set as _flag_set  # noqa: F401  re-exported
from friday.verdict import record_failure as _record_failure_shared


def _record_failure(record) -> bool:
    return _record_failure_shared(record, _FAILURE_STATUSES)

def _strict_true(value) -> bool:
    """Only a real True is consent/ok/verified: "false", 1 and
    other truthy corruptions fail closed."""
    return value is True


def _bounded_text(value, cap: int) -> str:
    text = value if isinstance(value, str) else ""
    return _redact(text[:20000])[:cap]


def _clean_epoch(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    try:
        epoch = float(value)
    except OverflowError:
        return 0.0
    return epoch if math.isfinite(epoch) and 0 <= epoch <= 4102444800 \
        else 0.0


def _redact(text):
    try:
        from friday.secrets_text import redact
        # Bound BEFORE redaction: secret regexes over a
        # megabyte blob are a self-DoS.
        return redact(str(text or "")[:20000])
    except Exception as exc:
        # Fail closed: unredacted text must never reach the
        # checkpoint DB because the redactor choked.
        return f"[redaction unavailable: {type(exc).__name__}]"


def _pre_bound(obj, depth=0):
    if depth > 8:
        return "[truncated]"
    if isinstance(obj, str):
        return obj[:10000]
    if isinstance(obj, dict):
        return {str(k)[:128]: _pre_bound(v, depth + 1)
                for k, v in list(obj.items())[:128]}
    if isinstance(obj, (list, tuple)):
        return [_pre_bound(v, depth + 1)
                for v in list(obj)[:256]]
    if obj is None or isinstance(obj, bool):
        return obj
    if isinstance(obj, int):
        # 10**100000 serialises to a 100k-digit JSON number
        # (and crashes int->str limits): bound it honestly.
        return obj if abs(obj) <= 10 ** 18 else "[huge number]"
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    return str(obj)[:1000]


def _bound_truncates(obj, depth=0) -> bool:
    """True when _pre_bound would drop part of obj. Silent
    truncation checkpointed as complete state lets resume
    verify a partial result as the whole thing."""
    if depth > 8:
        return True
    if isinstance(obj, str):
        return len(obj) > 10000
    if isinstance(obj, dict):
        return len(obj) > 128 or any(
            len(str(k)) > 128 or _bound_truncates(v, depth + 1)
            for k, v in list(obj.items())[:128])
    if isinstance(obj, (list, tuple)):
        return len(obj) > 256 or any(
            _bound_truncates(v, depth + 1) for v in list(obj)[:256])
    if isinstance(obj, int) and not isinstance(obj, bool):
        return abs(obj) > 10 ** 18
    return False


def _redact_obj(obj):
    try:
        from friday.secrets_text import redact_obj
        return redact_obj(_pre_bound(obj))
    except Exception as exc:
        return {"redaction_unavailable": type(exc).__name__}

class CheckpointStore:
    # Terminal/error rows are history, not resume state: keep
    # the newest slice so brain.db cannot grow for the whole
    # life of the install. Running rows are never pruned.
    MAX_HISTORY_ROWS = 200
    MAX_BATCH = 50

    def __init__(self, profile_dir: Path) -> None:
        self.path = Path(profile_dir) / "brain.db"
        from friday.atomic_io import ensure_state_dir
        self.state_dir_recovered = ensure_state_dir(
            self.path.parent)
        # Identity binding (observer41): checkpoints are stamped
        # with a hash of a per-profile token file, and resume
        # re-verifies it. Copying brain.db alone into another
        # profile therefore strands its tasks instead of
        # executing them under the wrong profile's toggles,
        # approvals and memory. Copying the whole profile keeps
        # the token, so a legitimate move still resumes.
        self.identity_recovery = ""
        self.identity_error = ""
        self._identity = self._load_identity(self.path.parent)
        self._lock = threading.RLock()
        from friday.sqlite_guard import quarantine_if_corrupt
        self.quarantined = quarantine_if_corrupt(self.path)
        from friday.sqlite_guard import open_resilient
        def _init(conn):
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            # WAL + NORMAL: commits survive an app crash;
            # only OS crash/power loss may drop the last
            # transaction (never corruption).  FULL fsynced
            # every write (~10ms) on the command path.
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS agent_tasks ("
                " id TEXT PRIMARY KEY, goal TEXT, status TEXT, stage TEXT,"
                " state TEXT, created_at REAL, updated_at REAL,"
                " identity TEXT)")
            columns = {row[1] for row in conn.execute(
                "PRAGMA table_info(agent_tasks)")}
            if "identity" not in columns:
                conn.execute(
                    "ALTER TABLE agent_tasks ADD COLUMN identity TEXT")
            conn.commit()
        self._conn, _q, _p = open_resilient(self.path, _init)
        self.quarantined = getattr(self, 'quarantined', None) or _q


    def _load_identity(self, profile_dir: Path) -> str:
        """Per-profile identity token, healed (prod31-a).

        The token file was the one state file the linked/
        wrong-type ring never reached (a dotfile with no
        state suffix, so neither the panel sweep nor
        doctor saw it): a symlink/hardlink adopted a
        foreign profile's identity wholesale, defeating
        the checkpoint binding; a folder/FIFO/socket,
        broken link, empty file (SIGKILL between the
        O_EXCL create and the write) or corrupt text
        minted a fresh per-process identity on every
        boot, stranding every checkpoint forever with
        boot silent -- and a FIFO hung the read forever.
        Heal like the other stores: quarantine the entry
        itself aside exactly once (a link's target/other
        name untouched, contents preserved), then mint
        under the interprocess lock so concurrent first
        boots stamp one identity, not one per process.
        Editor-encoded (BOM/UTF-16) tokens salvage. An
        unwritable profile still degrades to a
        per-process identity, now recorded honestly."""
        import hashlib
        import os
        token_path = Path(profile_dir) / ".agent-identity"

        def _valid(raw: str) -> str:
            raw = raw.strip()
            if 32 <= len(raw) <= 64 and all(
                    c in "0123456789abcdef" for c in raw):
                return raw
            return ""

        def _read() -> str:
            # Bounded, regular-file-only: never open a
            # FIFO/device, never read a huge planted file.
            from friday.bounded_io import (
                decode_state_text, read_bytes_capped)
            return _valid(decode_state_text(
                read_bytes_capped(token_path, 4096)))

        def _heal() -> None:
            from friday.atomic_io import (
                quarantine_move,
                recover_linked_or_wrong_type_state_file)
            dest = recover_linked_or_wrong_type_state_file(
                token_path)
            if dest is None and os.path.lexists(token_path):
                # Regular but corrupt/empty/oversized: the
                # bytes are preserved aside, a fresh token
                # mints at the path. Checkpoints stamped
                # under the lost token strand honestly
                # (they already stranded per-process).
                try:
                    if _read():
                        return
                except Exception:  # noqa: BLE001
                    pass
                dest = quarantine_move(token_path)
            if dest is not None:
                self.identity_recovery = (
                    ".agent-identity was not a usable "
                    "regular file; quarantined to "
                    f"{dest.name} (contents preserved; a "
                    "link's target is untouched) and a "
                    "fresh profile identity was minted, "
                    "so checkpoints stamped under the old "
                    "identity will not resume")

        token = ""
        try:
            _heal()
            if os.path.lexists(token_path):
                token = _read()
        except Exception as exc:  # noqa: BLE001
            self.identity_error = (
                "profile identity token could not be "
                f"recovered ({type(exc).__name__}); "
                "checkpoints use a per-process identity "
                "and will not resume after a restart")
            token = ""
        if not token and not self.identity_error:
            minted = uuid.uuid4().hex
            try:
                from friday.atomic_io import interprocess_lock
                with interprocess_lock(token_path.with_name(
                        ".agent-identity.mint")):
                    # Re-judge inside the lock: a peer may
                    # have minted (or damage may have
                    # landed) since the heal above.
                    _heal()
                    if os.path.lexists(token_path):
                        token = _read()
                    if not token:
                        fd = os.open(
                            token_path,
                            os.O_WRONLY | os.O_CREAT
                            | os.O_EXCL, 0o600)
                        try:
                            os.write(
                                fd, minted.encode("utf-8"))
                            os.fsync(fd)
                        finally:
                            os.close(fd)
                        token = minted
            except FileExistsError:
                # A non-cooperating minter won the create:
                # adopt theirs so both stamp one identity.
                try:
                    token = _read()
                except Exception:  # noqa: BLE001
                    token = ""
            except Exception as exc:  # noqa: BLE001
                self.identity_error = (
                    "profile identity token could not be "
                    f"minted ({type(exc).__name__}); "
                    "checkpoints use a per-process "
                    "identity and will not resume after "
                    "a restart")
                token = ""
            if not token:
                token = minted
                if not self.identity_error:
                    self.identity_error = (
                        "profile identity token was not "
                        "usable after minting; checkpoints "
                        "use a per-process identity and "
                        "will not resume after a restart")
        if not token:
            token = uuid.uuid4().hex
        return hashlib.sha256(
            token.encode("utf-8")).hexdigest()

    def identity_matches(self, task) -> bool:
        return isinstance(task, dict) and \
            task.get("identity_match") is True

    def create(self, goal: str, ref: str = "") -> str:
        if not isinstance(ref, str) or len(ref) > 128 \
                or any(ord(c) < 0x20 or ord(c) == 0x7f
                       for c in ref):
            ref = uuid.uuid4().hex[:12]
        ref = ref.strip() or uuid.uuid4().hex[:12]
        now = time.time()
        with self._lock:
            # OR IGNORE: two concurrent run_goal() calls with
            # the same caller id race get()->create(); the loser
            # must resume the winner's row, not crash or reset
            # its checkpointed state.
            self._conn.execute(
                "INSERT OR IGNORE INTO agent_tasks"
                " (id, goal, status, stage, state, created_at,"
                "  updated_at, identity)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (ref, _redact(goal)[:4000], "running", "", "{}",
                 now, now, self._identity))
            self._conn.commit()
        return ref

    def _prune_history_locked(self) -> None:
        # Error rows (retry_failed) and all other non-running
        # rows (history) each keep their newest slice.
        for where in ("status='error'",
                      "status NOT IN ('running','error')"):
            self._conn.execute(
                "DELETE FROM agent_tasks WHERE " + where +
                " AND id NOT IN (SELECT id FROM agent_tasks"
                " WHERE " + where +
                " ORDER BY updated_at DESC, rowid DESC"
                " LIMIT ?)", (self.MAX_HISTORY_ROWS,))

    def checkpoint(self, ref: str, stage: str, state: Dict[str, Any],
                   status: str = "running") -> None:
        if not isinstance(ref, str) or not ref.strip() \
                or len(ref) > 128:
            # Silent no-op checkpoint = fabricated durability.
            raise ValueError("checkpoint ref must be bounded text")
        if not isinstance(state, dict):
            state = {"_invalid_state": type(state).__name__}
        stage = stage if isinstance(stage, str) else ""
        status = status if isinstance(status, str) and status \
            else "running"
        if _bound_truncates(state):
            state = {**state, "_truncated_state": True}
        encoded = json.dumps(_redact_obj(state), default=str)
        if len(encoded) > _MAX_STATE_CHARS:
            # Honest truncation marker, never an unbounded blob
            # (or a silently half-written state) in brain.db.
            encoded = json.dumps({
                "_truncated_state": True,
                "original_chars": len(encoded)})
        with self._lock:
            cur = self._conn.execute(
                "UPDATE agent_tasks SET stage=?, state=?, status=?,"
                " updated_at=? WHERE id=? AND identity=?",
                (stage[:64], encoded, status[:64],
                 time.time(), ref, self._identity))
            if not cur.rowcount:
                self._conn.rollback()
                raise ValueError(
                    "checkpoint ref does not exist or belongs "
                    "to a different profile identity")
            if status != "running":
                self._prune_history_locked()
            self._conn.commit()

    def get(self, ref: str) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM agent_tasks WHERE id=?",
                (ref,)).fetchone()
        if row is None:
            return None
        raw_state = row["state"] if isinstance(row["state"], str) \
            else ""
        def _no_dupes(pairs):
            obj = {}
            for k, v in pairs:
                if k in obj:
                    # Duplicate JSON keys: last-wins would let a
                    # planted second "verified":true overwrite
                    # the real false. Ambiguous = corrupt.
                    raise ValueError("duplicate checkpoint key")
                obj[k] = v
            return obj
        try:
            state = json.loads(raw_state[:_MAX_STATE_CHARS] or "{}",
                               object_pairs_hook=_no_dupes)
            if not isinstance(state, dict):
                state = {"_corrupt_state":
                         _bounded_text(str(state), 200)}
            else:
                # Stored state is untrusted on read too: a legacy
                # or planted row must not echo secrets verbatim.
                state = _redact_obj(state)
                if not isinstance(state, dict):
                    state = {"_corrupt_state": "unreadable"}
        except ValueError:
            state = {"_corrupt_state":
                     _bounded_text(raw_state, 200)}
        try:
            stored_identity = row["identity"]
        except (IndexError, KeyError):
            stored_identity = None
        return {"id": _bounded_text(row["id"], 128),
                "identity_match": isinstance(
                    stored_identity, str)
                and stored_identity == self._identity,
                "goal": _bounded_text(row["goal"], _MAX_GOAL_CHARS),
                "status": _bounded_text(row["status"], 64),
                "stage": _bounded_text(row["stage"], 64),
                "state": _redact_obj(state),
                "created_at": _clean_epoch(row["created_at"]),
                "updated_at": _clean_epoch(row["updated_at"])}

    def incomplete(self, limit: int = MAX_BATCH) -> List[dict]:
        # Batched: a crash backlog must not load/resume an
        # unbounded number of goals in one maintenance tick;
        # the next tick takes the next oldest batch.
        if isinstance(limit, bool) or not isinstance(limit, int):
            limit = self.MAX_BATCH
        limit = max(1, min(self.MAX_BATCH, limit))
        with self._lock:
            rows = self._conn.execute(
                "SELECT id FROM agent_tasks"
                " WHERE status='running'"
                " ORDER BY created_at, rowid LIMIT ?",
                (limit,)).fetchall()
        return [self.get(r["id"]) for r in rows]  # type: ignore[misc]


class _CrossLoopLock:
    """Async context manager serialising across event loops.

    Acquisition parks a threadpool thread, never the event loop,
    and the lock itself has no loop affinity, so concurrent
    run_goal() calls on different asyncio.run() loops (one per
    panel task thread) serialise instead of raising
    "bound to a different event loop".

    Ownership is explicit state under a condition, not a bare
    threading.Lock handoff: a cancelled waiter is marked under
    the same mutex that grants ownership, so it can never be
    granted after cancellation, and if the grant landed just
    before the cancellation the except path itself revokes it
    synchronously.  The previous design released a cancelled
    waiter's late acquire from a loop done-callback, which
    leaked the GUI forever when the loop closed (or the next
    holder came and went) before that callback ran (suite13).
    """

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._owner = None
        self._queue: list = []
        self._cancelled: set = set()

    def _wait(self, token) -> bool:
        with self._cond:
            while True:
                if token in self._cancelled:
                    self._cancelled.discard(token)
                    if token in self._queue:
                        self._queue.remove(token)
                    self._cond.notify_all()
                    return False
                if self._owner is None and self._queue \
                        and self._queue[0] is token:
                    self._queue.pop(0)
                    self._owner = token
                    return True
                self._cond.wait(timeout=1.0)

    async def __aenter__(self) -> "_CrossLoopLock":
        token = object()
        with self._cond:
            self._queue.append(token)
        acquire = asyncio.ensure_future(
            asyncio.to_thread(self._wait, token))
        try:
            await asyncio.shield(acquire)
        except BaseException:
            with self._cond:
                self._cancelled.add(token)
                if token in self._queue:
                    self._queue.remove(token)
                if self._owner is token:
                    self._owner = None
                if acquire.done():
                    # Waiter thread already finished; it will
                    # not clean the cancelled mark itself.
                    self._cancelled.discard(token)
                self._cond.notify_all()
            raise
        return self

    async def __aexit__(self, *exc) -> None:
        with self._cond:
            self._owner = None
            self._cond.notify_all()

    @property
    def locked(self) -> bool:
        with self._cond:
            return self._owner is not None


class AgentRuntime:
    """Planner/executor/verifier/curator with checkpoint/resume.

    Callables are injected (planner from planner.py, executor wraps
    HumanOperator, curator wraps ProfileMemory) so tests run with
    fakes and no model, browser or desktop is touched.
    """

    def __init__(self, profile_dir: Path, *,
                 planner: Callable[[str], Awaitable[Dict[str, Any]]],
                 executor: Callable[[Dict[str, Any]],
                                    Awaitable[Dict[str, Any]]],
                 verifier: Optional[Callable[[Dict[str, Any],
                                              Dict[str, Any]], bool]] = None,
                 curator: Optional[Callable[[str, Dict[str, Any]],
                                            None]] = None,
                 replanner: Optional[Callable[
                     [str, Dict[str, Any], Dict[str, Any]],
                     Awaitable[Dict[str, Any]]]] = None) -> None:
        self.store = CheckpointStore(profile_dir)
        self.planner = planner
        self.executor = executor
        self.verifier = verifier or self._default_verify
        self.curator = curator
        # Optional: (goal, failed_plan, failed_result) -> new plan.
        # Without it a failed verification is honestly unverified,
        # never silently retried with the same plan.
        self.replanner = replanner
        # One pair of hands, across every event loop: the panel
        # runs each goal via asyncio.run() on its own worker
        # thread, so an asyncio.Lock here binds to whichever loop
        # first waits on it and every later goal on a fresh loop
        # dies with "bound to a different event loop" (smoke
        # cleanup "Pause any music").  A threading lock acquired
        # off-loop serialises GUI work across loops AND threads.
        self._gui_lock = _CrossLoopLock()
        # Per-task locks: two concurrent run_goal calls for the
        # same task id both read the same checkpoint and both
        # executed (duplicate side effects, last writer wins).
        # Refcounted so the registry stays bounded; a waiter
        # holds a reference, so its lock is never swapped out
        # from under it.
        self._task_locks: Dict[str, list] = {}
        self._task_locks_guard = threading.Lock()

    @staticmethod
    def _default_verify(plan: Dict[str, Any],
                        result: Dict[str, Any]) -> bool:
        """Evidence, not hope: strict ok flag plus per-step
        evidence. Corrupt shapes ("false", 1, a string of steps)
        are unverified, never truthy-coerced into done."""
        if not isinstance(result, dict) \
                or not _strict_true(result.get("ok")):
            return False
        # Explicit failure evidence beats ok=True: a failed/
        # error status, an error message, or failed/truncated/
        # landed-unknown flags are never verified done.
        if _record_failure(result):
            return False
        steps = result.get("steps")
        if steps is None or steps == []:
            return True
        if not isinstance(steps, list):
            return False
        for step in steps:
            if not isinstance(step, dict):
                return False
            if _strict_true(step.get("optional")):
                continue  # pinned: optional steps may fail
            if not _strict_true(step.get("ok")) \
                    or _record_failure(step):
                return False
        return True

    async def run_goal(self, goal: str,
                       task_id: Optional[str] = None,
                       on_waiting=None) -> dict:
        # A caller-supplied id (the panel task/progress id) is the
        # one identity for this work everywhere; create its
        # checkpoint row under that id instead of minting a
        # second task the UI then shows as a duplicate.
        goal = goal if isinstance(goal, str) else ""
        if task_id is not None and (
                not isinstance(task_id, str) or len(task_id) > 128):
            task_id = None
        ref = task_id or self.store.create(goal)
        with self._task_locks_guard:
            entry = self._task_locks.setdefault(
                ref, [_CrossLoopLock(), 0])
            entry[1] += 1
            task_lock = entry[0]
        try:
            async with task_lock:
                return await self._run_goal_locked(
                    goal, ref, bool(task_id), on_waiting)
        finally:
            with self._task_locks_guard:
                entry[1] -= 1
                if entry[1] <= 0:
                    self._task_locks.pop(ref, None)

    async def _run_goal_locked(self, goal: str, ref: str,
                               caller_id: bool,
                               on_waiting=None) -> dict:
        task_id = ref if caller_id else None
        existing = self.store.get(ref)
        if existing is not None and not self.store.identity_matches(
                existing):
            # Persisted state from another profile (or a legacy
            # row with no identity stamp) must never execute
            # under this profile's toggles/approvals/memory.
            return {"id": task_id, "goal": _redact(goal)[:4000],
                    "status": "stranded",
                    "detail": "checkpoint identity does not match "
                              "this profile; not resuming it -- "
                              "re-issue the task here",
                    "verified": False, "state": {}}
        if existing is not None and goal.strip() \
                and existing.get("goal", "").strip() \
                and _redact(goal)[:4000] != existing["goal"]:
            # Same id, different goal: the old checkpoint is
            # not evidence this goal ran.
            return {"id": task_id, "goal": _redact(goal)[:4000],
                    "status": "stranded",
                    "detail": "task id already belongs to a "
                              "different goal; not reusing it",
                    "verified": False, "state": {}}
        if existing is None:
            self.store.create(goal, ref=ref)
        state: Dict[str, Any] = {}
        if existing and existing["state"]:
            state = existing["state"]     # resume: keep finished stages
        if ("_truncated_state" in state
                and state.get("_truncated_state") is not False) \
                or "_corrupt_state" in state \
                or ("_execute_started" in state
                    and "result" not in state
                    # A cleanly-checkpointed error is an
                    # explicit-retry surface, not landed-unknown.
                    and not (existing
                             and existing.get("status") == "error")):
            # Landed-unknown: the checkpoint cannot prove what
            # already ran, so re-executing could duplicate it.
            return {"id": ref, "goal": _redact(goal)[:4000], "status": "stranded",
                    "detail": "checkpoint state incomplete; "
                              "not blindly re-run",
                    "verified": False, "state": _redact_obj(state)}
        # Corrupt resumed flags fail closed: a stored "false"/1
        # verified/replanned/curated is recomputed, not trusted.
        if "verified" in state \
                and not isinstance(state["verified"], bool):
            del state["verified"]
        for flag in ("replanned", "curated"):
            if flag in state and not isinstance(state[flag], bool):
                # Unknown whether it already happened: assume
                # it did rather than duplicating side effects.
                state[flag] = True
        for key in ("plan", "result"):
            if key in state and not isinstance(state[key], dict):
                del state[key]
                state.pop("verified", None)
        if state.get("verified") is True \
                and isinstance(state.get("result"), dict) \
                and not self._default_verify(
                    state.get("plan") if isinstance(
                        state.get("plan"), dict) else {},
                    state["result"]):
            # A checkpointed verified=True beside a failed/
            # unfinished result is contradictory evidence,
            # not done: recompute, never trust the flag alone.
            state["verified"] = False

        try:
            if "plan" not in state:
                state["plan"] = await self.planner(goal)
                if not isinstance(state["plan"], dict):
                    raise TypeError("planner returned non-dict plan")
                self.store.checkpoint(ref, "plan", state)
            if "result" not in state:
                # Intent checkpoint BEFORE side effects: a crash
                # during execute is landed-unknown, and resume
                # must strand it rather than duplicate the work.
                state["_execute_started"] = True
                self.store.checkpoint(ref, "plan", state)
                if self._gui_lock.locked and callable(on_waiting):
                    try:
                        on_waiting()
                    except Exception:
                        pass
                async with self._gui_lock:   # GUI serialised, always
                    state["result"] = await self.executor(state["plan"])
                if not isinstance(state["result"], dict):
                    raise TypeError("executor returned non-dict result")
                state.pop("_execute_started", None)
                self.store.checkpoint(ref, "execute", state)
            if "verified" not in state:
                state["verified"] = _strict_true(
                    self.verifier(state["plan"], state["result"]))
                self.store.checkpoint(ref, "verify", state)
            if not state["verified"] and self.replanner is not None \
                    and state.get("replanned") is not True:
                # One replan with the failure evidence, then
                # re-execute + re-verify. Bounded: no loop.
                state["replanned"] = True
                state["plan"] = await self.replanner(
                    goal, state["plan"], state["result"])
                if not isinstance(state["plan"], dict):
                    raise TypeError("replanner returned non-dict plan")
                state.pop("result", None)
                state["_execute_started"] = True
                self.store.checkpoint(ref, "plan", state)
                if self._gui_lock.locked and callable(on_waiting):
                    try:
                        on_waiting()
                    except Exception:
                        pass
                async with self._gui_lock:
                    state["result"] = await self.executor(
                        state["plan"])
                if not isinstance(state["result"], dict):
                    raise TypeError("executor returned non-dict result")
                state.pop("_execute_started", None)
                self.store.checkpoint(ref, "execute", state)
                state["verified"] = _strict_true(
                    self.verifier(state["plan"], state["result"]))
                self.store.checkpoint(ref, "verify", state)
            if "curated" not in state:
                if self.curator is not None:
                    self.curator(goal, state)
                state["curated"] = True
                self.store.checkpoint(ref, "curate", state)
        except Exception as exc:
            self.store.checkpoint(ref, state.get("_stage", ""),
                                  state, status="error")
            from friday.exc_note import exc_note
            return {"id": ref, "goal": _redact(goal)[:4000], "status": "error",
                    "detail": exc_note(exc),
                    "state": _redact_obj(state)}
        # A failed execution is a failure, not "unverified": the
        # text20 smoke showed one progress card "unverified" and
        # a duplicate "error" for the same empty plan because
        # every unverified outcome collapsed to one status here.
        # "unverified" is reserved for work that ran but whose
        # evidence did not prove the outcome.
        result = state.get("result")             if isinstance(state.get("result"), dict) else {}
        result_status = _canon(result.get("status"))
        if state.get("verified") is True:
            status = "done"
        elif result_status in ("failed", "error", "denied",
                               "killed", "needs_approval",
                               "needs_choice", "queued"):
            status = result_status
        else:
            status = "unverified"
        # A read step's text is the answer the user asked for
        # (unread count, newest sender, subject): it must reach
        # the task result, not die in final_text while the
        # answer says "On it"/"Done" (fix87).  A verified run
        # claims its step evidence; an unverified/failed run
        # with no detail says so honestly.  The plan
        # rationale is never the outcome: falling back to it
        # turned a conclusively reopened file into "That did
        # not work: close and reopen saved file" (fix94).
        _step_evidence = ""
        _steps = result.get("steps")
        if isinstance(_steps, list):
            for _step in reversed(_steps):
                if isinstance(_step, dict) and isinstance(
                        _step.get("evidence"), str) and \
                        _step["evidence"].strip():
                    _step_evidence = _step["evidence"]
                    break
        if state.get("verified") is True:
            detail = _bounded_text(
                result.get("final_text")
                or result.get("detail")
                or _step_evidence or "Done.", 1000) or "Done."
        else:
            detail = _bounded_text(
                result.get("final_text")
                or result.get("detail")
                or (f"execution ended {status} without "
                    "conclusive evidence"), 1000) or status
        self.store.checkpoint(ref, "curate", state, status=status)
        return {"id": ref, "goal": _redact(goal)[:4000], "status": status,
                "detail": detail,
                "verified": state.get("verified") is True,
                "state": _redact_obj(state)}

    async def resume_incomplete(self) -> List[dict]:
        """After a crash/sleep: finish what was started, in order.

        Only tasks with a completed stage checkpoint resume: a
        task interrupted before any checkpoint may have unknown
        side effects, so it is reported stranded, not re-run."""
        results = []
        for task in self.store.incomplete():
            task_state = task.get("state") or {}
            if not self.store.identity_matches(task):
                results.append({
                    "id": task["id"], "goal": task["goal"],
                    "status": "stranded",
                    "detail": "checkpoint identity does not "
                              "match this profile; not resuming "
                              "it -- re-issue the task here"})
                continue
            if (task.get("stage") not in STAGES
                    or "_corrupt_state" in task_state
                    or ("_truncated_state" in task_state
                        and task_state.get("_truncated_state")
                        is not False)
                    or ("_execute_started" in task_state
                        and "result" not in task_state)):
                results.append({
                    "id": task["id"], "goal": task["goal"],
                    "status": "stranded",
                    "detail": "interrupted before a stage "
                              "checkpoint; not blindly re-run"})
                continue
            results.append(await self.run_goal(task["goal"],
                                               task_id=task["id"]))
        return results

    async def retry_failed(self) -> List[dict]:
        """Explicit opt-in retry of error tasks. resume_incomplete
        deliberately only resumes 'running' (crash/sleep), never
        auto-retries a task that already failed cleanly."""
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT id FROM agent_tasks WHERE status='error'"
                " ORDER BY created_at, rowid LIMIT ?",
                (CheckpointStore.MAX_BATCH,)).fetchall()
        results = []
        for row in rows:
            task = self.store.get(row["id"])
            if task:
                results.append(await self.run_goal(
                    task["goal"], task_id=task["id"]))
        return results

    async def research_parallel(
            self, queries: List[str],
            researcher: Callable[[str], Awaitable[Any]],
            *, max_parallel: int = 4,
            timeout_s: float = 60.0) -> List[Any]:
        """Reading fans out; only GUI hands are serialised.
        Bounded fan-out + per-query timeout: unbounded gather
        against free-tier quotas is how JARVIS rate-limits
        itself into silence.

        A fixed worker pool pulls query indices instead of
        creating one asyncio task per query behind a semaphore
        (measured: 5,000 queries = 5,001 live tasks and ~4.8s
        of scheduler churn for instant researchers). Excess
        queries beyond the cap get an explicit error entry in
        place, preserving result order/length."""
        import math
        if isinstance(queries, (str, bytes)) or queries is None:
            raise TypeError("queries must be a list of strings")
        workers = max_parallel if isinstance(max_parallel, int) \
            and not isinstance(max_parallel, bool) else 4
        workers = max(1, min(16, workers))
        try:
            timeout = float(timeout_s) if isinstance(
                timeout_s, (int, float)) and not isinstance(
                timeout_s, bool) else 60.0
        except OverflowError:
            timeout = 60.0
        if not math.isfinite(timeout) or timeout <= 0:
            timeout = 60.0
        timeout = min(timeout, 3600.0)
        # Cap materialisation: a generator must not be drained
        # unboundedly just to report per-query budget errors.
        _src = queries
        queries = []
        for _q in _src:
            queries.append(_q)
            if len(queries) > 10000:
                break
        max_queries = 256
        results: List[Any] = [None] * len(queries)
        for i in range(max_queries, len(queries)):
            results[i] = {
                "error": "research query budget exceeded "
                         f"({max_queries} per call); not run"}
        runnable = min(len(queries), max_queries)
        if not runnable:
            return results
        next_index = 0

        async def worker() -> None:
            nonlocal next_index
            while next_index < runnable:
                index = next_index
                next_index += 1
                try:
                    results[index] = await asyncio.wait_for(
                        researcher(queries[index]),
                        timeout=timeout)
                except asyncio.CancelledError:
                    raise
                except BaseException as exc:
                    from friday.exc_note import exc_note
                    results[index] = {"error": exc_note(exc)}

        await asyncio.gather(*(
            worker() for _ in range(min(workers, runnable))))
        return results
