"""Laptop-off cloud queue: local client half (slice 7).

Design (plan v3): optional Cloudflare Worker + D1 queue prepares /
researches / holds work while the laptop is off; GUI work is NEVER
executed in the cloud, it executes on the desktop on wake through
the same operator pipeline and broad toggles. The cloud never holds
passwords, sessions or master keys: requests are HMAC-signed with a
per-device queue secret held in the credential broker, and payloads
are task descriptions, not credentials.

This module is the local half: durable SQLite outbox/inbox,
idempotency keys, expiry, conflict handling, signed-request
abstraction, and a sync engine over an injected transport (fake in
tests, plain HTTPS in production). Worker half: cloudflare-queue/.
Stdlib only.
"""
from __future__ import annotations

import hashlib
import math
import hmac
import json
import re
import secrets as _secrets
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from friday.exc_note import exc_note
from friday.verdict import strict_number as _finite_number

MAX_PAYLOAD_BYTES = 64 * 1024          # D1 row / Worker body sanity
MAX_GOAL_CHARS = 2000                  # matches panel QueueCreate cap
MAX_TTL_SECONDS = 30 * 86400
MAX_ACTIVE_TASKS = 1000       # queued/executing rows; enqueue refuses beyond
MAX_TERMINAL_KEPT = 500       # done/failed/expired history retained
MAX_CLAIM_BATCH = 50          # GUI claims per wake pass
MAX_TOMBSTONES = 5000         # pruned terminal keys remembered
# Worker idempotency-key charset (cloudflare-queue/worker.js):
# a local key outside it can never sync and must be refused at
# enqueue, not poison the push queue forever.
IDEMPOTENCY_KEY_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
TERMINAL_STATUSES = ("done", "expired", "conflict", "failed")
KINDS = ("prepare", "research", "gui")
# kinds the cloud may finish by itself; gui is prepare-only there
CLOUD_COMPLETABLE = ("prepare", "research")
STATUSES = ("queued_local", "queued_cloud", "prepared", "ready_gui",
            "executing", "done", "expired", "conflict", "failed")


class QueueError(ValueError):
    pass


class ConflictError(QueueError):
    """Same idempotency key, different payload."""


def _clamp_limit(value, default: int, maximum: int) -> int:
    number = _finite_number(value)
    if number is None:
        return default
    return max(1, min(int(number), maximum))


def _validate_json_value(value: Any, depth: int = 0,
                         budget: list = None) -> None:
    """Payloads must be finite, JSON-shaped and bounded.

    NaN/inf hash differently across Python/JS, non-string keys
    collide after stringification, and deeply nested payloads
    crash the canonicaliser with RecursionError.
    """
    if budget is None:
        budget = [10000]
    budget[0] -= 1
    if budget[0] < 0 or depth > 32:
        raise QueueError("payload too deeply nested or too large")
    if value is None or isinstance(value, (str, bool)):
        if isinstance(value, str) and (len(value) > 65536 or any(
                0xD800 <= ord(c) <= 0xDFFF for c in value)):
            # Lone surrogates crash UTF-8 encoding downstream
            # (hash/body) with a raw UnicodeEncodeError.
            raise QueueError("payload string too long or malformed")
        return
    if isinstance(value, int):
        # JS numbers are doubles: an integer past 2**53-1
        # rounds on JSON.parse in the Worker, so its
        # recomputed hash can never match and the task
        # quarantines on first sync. Refuse it up front.
        if abs(value) > 2 ** 53 - 1:
            raise QueueError("payload integer out of range")
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise QueueError("payload numbers must be finite")
        return
    if isinstance(value, dict):
        if len(value) > 1000:
            raise QueueError("payload object too large")
        for key, item in value.items():
            if not isinstance(key, str) or len(key) > 500 or any(
                    0xD800 <= ord(c) <= 0xDFFF for c in key):
                raise QueueError("payload keys must be strings")
            _validate_json_value(item, depth + 1, budget)
        return
    if isinstance(value, (list, tuple)):
        if len(value) > 1000:
            raise QueueError("payload list too large")
        for item in value:
            _validate_json_value(item, depth + 1, budget)
        return
    raise QueueError("payload must be JSON-shaped")


def _canonical_number(value: float) -> str:
    """JS ``JSON.stringify`` number form (the Worker mirror).

    Integral floats print as integers below 1e21 (Python json
    prints ``1000000000000000.0`` / ``1e+16``), and exponents
    carry no leading zero (``1e-7``, not ``1e-07``); either
    drift makes the Worker reject the payload hash.
    """
    if value == 0:
        return "0"
    if value.is_integer() and abs(value) < 1e21:
        return str(int(value))
    text = repr(value)
    if "e" in text or "E" in text:
        mantissa, _, exponent = text.lower().partition("e")
        exp = int(exponent)
        if -7 < exp < 21:
            # JS uses plain decimal in this range; Decimal
            # keeps every shortest-repr digit (format "f"
            # would round to six decimal places).
            from decimal import Decimal
            text = format(Decimal(repr(value)), "f")
            return text or "0"
        return f"{mantissa}e{'+' if exp >= 0 else '-'}{abs(exp)}"
    return text


def _canonical_json(value: Any) -> str:
    """Cross-language canonical JSON (mirrored in worker.js).

    Sorted keys, compact separators, integral floats as ints
    (Python json prints 1.0, JS JSON.stringify prints 1), unicode
    unescaped. The Worker recomputes payload_hash from this exact
    form and rejects a supplied hash that does not match, so the
    definition must not drift between the two implementations;
    holdout vectors pin it."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return _canonical_number(value)
    if isinstance(value, dict):
        # JS sorts keys by UTF-16 code unit, Python by code
        # point: they differ for astral-plane keys.
        keys = sorted(
            value, key=lambda k: str(k).encode(
                "utf-16-be", "surrogatepass"))
        items = ",".join(
            json.dumps(str(k), ensure_ascii=False) + ":"
            + _canonical_json(value[k]) for k in keys)
        return "{" + items + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(
            _canonical_json(v) for v in value) + "]"
    return json.dumps(value, ensure_ascii=False,
                      separators=(",", ":"))


# JS \s whitespace set (worker.js normalizeGoal splits on
# it): Python str.split also splits on \x1c-\x1f/\x85 and
# does not split on \ufeff, so the two sides hashed
# different goals for those characters.
_JS_WS_RE = re.compile(
    "[\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028"
    "\u2029\u202f\u205f\u3000\ufeff]+")


def _normalize_goal(goal: str) -> str:
    parts = [part for part in _JS_WS_RE.split(goal) if part]
    return " ".join(parts).casefold().rstrip(".!?")


def payload_hash(goal: str, kind: str, payload: dict) -> str:
    if not isinstance(goal, str) or not isinstance(kind, str) \
            or not isinstance(payload, dict) \
            or len(goal) > MAX_GOAL_CHARS or len(kind) > 64 or any(
                0xD800 <= ord(c) <= 0xDFFF for c in goal + kind):
        raise QueueError("goal/kind/payload are malformed")
    _validate_json_value(payload)
    # Double-submit identity is the work, not its typing:
    # whitespace/case/trailing-period variants of one goal
    # hash as the same queued task (crazy210), matching
    # panel task/approval dedupe.
    norm_goal = _normalize_goal(goal)
    body = _canonical_json(
        {"goal": norm_goal, "kind": kind, "payload": payload})
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _legacy_payload_hash(goal: str, kind: str, payload: dict) -> str:
    """Pre-canonical definition, accepted only when comparing a
    hash stored by an older local queue / Worker row, so an
    upgrade does not manufacture conflicts for existing tasks.
    Never sent for new tasks."""
    body = json.dumps({"goal": goal, "kind": kind, "payload": payload},
                      sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


@dataclass
class QueueTask:
    idempotency_key: str
    goal: str
    kind: str
    payload: dict
    status: str
    created_at: float
    expires_at: float
    version: int = 1
    prepared_result: str = ""
    result: str = ""
    attempts: int = 0
    duplicate: bool = False
    # Lease proof for the claiming executor; never serialised
    # into status views (to_dict omits it).
    claim_token: str = ""
    panel_task_id: str = ""
    acked_at: Optional[float] = None

    def to_dict(self) -> dict:
        # Re-typed vs mutation: a payload mutated to carry a
        # secret/NaN, or duplicate="false", must not
        # serialise raw. claim_token stays omitted.
        from friday.secrets_text import redact, redact_obj
        def _text(value, limit):
            # Redact before truncating: slicing first split a
            # secret at the cap and leaked its prefix.
            return redact(value)[:limit] \
                if isinstance(value, str) else ""
        payload = {}
        if isinstance(self.payload, dict):
            try:
                _validate_json_value(self.payload)
                payload = redact_obj(self.payload)
            except Exception:
                payload = {"_withheld": "corrupt payload"}
        return {
            "idempotency_key": _text(self.idempotency_key, 128),
            "goal": _text(self.goal, MAX_GOAL_CHARS),
            "kind": self.kind if self.kind in KINDS else "gui",
            "payload": payload,
            "status": self.status if self.status in STATUSES
            else "failed",
            "created_at": _finite_number(self.created_at) or 0.0,
            "expires_at": _finite_number(self.expires_at) or 0.0,
            "version": max(1, min(
                int(_finite_number(self.version) or 1), 10 ** 9)),
            "prepared_result": _text(self.prepared_result, 8000),
            "result": _text(self.result, 8000),
            "attempts": max(0, min(
                int(_finite_number(self.attempts) or 0), 10 ** 9)),
            "duplicate": self.duplicate is True,
            "panel_task_id": _text(self.panel_task_id, 128)}


def _bounded_result(value: Any) -> str:
    """Stored result text: redacted, bounded, honest truncation."""
    try:
        text = value if isinstance(value, str) else str(value)
    except Exception:  # noqa: BLE001 - hostile __str__
        return "[withheld: result could not be rendered]"
    if not isinstance(text, str):
        return "[withheld: result could not be rendered]"
    was_long = len(text) > 8000
    try:
        from friday.secrets_text import redact
        text = redact(text[:20000])
    except Exception:
        text = "[withheld: redaction failed]"
    if was_long or len(text) > 8000:
        text = text[:7900] + "\n...[truncated]"
    return text


class LocalQueue:
    """Durable local queue. Corrupt DB is quarantined, never crashes
    the daemon (same pattern as the router quota ledger)."""

    def __init__(self, profile_dir: Path, *,
                 clock: Callable[[], float] = time.time) -> None:
        self.dir = Path(profile_dir)
        from friday.atomic_io import ensure_state_dir
        self.state_dir_recovered = ensure_state_dir(self.dir)
        self.db_path = self.dir / "cloud-queue.db"
        self.clock = clock
        self._lock = threading.Lock()
        self.quarantined: Optional[str] = None
        self._conn = self._open()

    def _open(self) -> sqlite3.Connection:
        from friday.sqlite_guard import open_resilient

        def init(conn):
            conn.execute("PRAGMA journal_mode=WAL")
            # WAL + NORMAL: commits survive an app crash;
            # only OS crash/power loss may drop the last
            # transaction (never corruption).  FULL fsynced
            # every write (~10ms) on the command path.
            conn.execute("PRAGMA synchronous=NORMAL")
            # Multi-process enqueue/claim serialise on
            # BEGIN IMMEDIATE; wait for the writer instead of
            # surfacing "database is locked" as a queue error.
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS tasks ("
                "key TEXT PRIMARY KEY, goal TEXT, kind TEXT, "
                "payload TEXT, payload_hash TEXT, status TEXT, "
                "created_at REAL, expires_at REAL, version INTEGER, "
                "prepared_result TEXT DEFAULT '', "
                "result TEXT DEFAULT '', attempts INTEGER DEFAULT 0, "
                "claim_token TEXT DEFAULT '', claimed_at REAL)")
            cols = {r[1] for r in conn.execute(
                "PRAGMA table_info(tasks)")}
            for col, decl in (("claimed_at", "REAL"),
                              ("panel_task_id",
                               "TEXT DEFAULT ''"),
                              ("acked_at", "REAL")):
                if col not in cols:
                    conn.execute(
                        f"ALTER TABLE tasks ADD COLUMN "
                        f"{col} {decl}")
            # Tombstones outlive terminal-row pruning: a
            # completed key the cloud still lists (ack lost)
            # must never be re-adopted and re-executed.
            conn.execute(
                "CREATE TABLE IF NOT EXISTS tombstones ("
                "key TEXT PRIMARY KEY, payload_hash TEXT, "
                "status TEXT, acked_at REAL, created_at REAL)")
            conn.execute("SELECT count(*) FROM tasks").fetchone()
            conn.commit()

        conn, self.quarantined, self.db_path = open_resilient(
            self.db_path, init)
        return conn

    def close(self) -> None:
        from friday.sqlite_guard import close_store
        with self._lock:
            close_store(self)

    def _now(self) -> float:
        try:
            now = float(self.clock())
        except Exception as exc:
            raise QueueError(
                f"queue clock failed: {exc_note(exc)}") from exc
        if not math.isfinite(now):
            raise QueueError("queue clock is non-finite")
        return now

    # -- enqueue ------------------------------------------------------
    def enqueue(self, goal: str, *, kind: str = "gui",
                payload: Optional[dict] = None,
                idempotency_key: Optional[str] = None,
                ttl_seconds: float = 7 * 86400) -> QueueTask:
        if not isinstance(goal, str):
            raise QueueError("goal must be a string")
        goal = goal.strip()
        if any(0xD800 <= ord(c) <= 0xDFFF for c in goal):
            raise QueueError("goal is malformed")
        if not goal:
            raise QueueError("goal is empty")
        if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]",
                     goal):
            # The Worker refuses these outright; accepting
            # locally only quarantines the task on first sync.
            raise QueueError("goal contains control characters")
        if len(goal) > MAX_GOAL_CHARS:
            raise QueueError(
                f"goal too long (>{MAX_GOAL_CHARS} chars); "
                "queue a task description and keep big text "
                "in a local file reference")
        if kind not in KINDS:
            raise QueueError(f"unknown kind: {kind}")
        if payload is None:
            payload = {}
        if not isinstance(payload, dict):
            raise QueueError("payload must be an object")
        _validate_json_value(payload)
        from friday.secrets_text import contains_secret, payload_has_secret
        if contains_secret(goal) or payload_has_secret(payload):
            raise QueueError(
                "secret values are never queued/synced; queue a "
                "task description without credentials")
        try:
            body = json.dumps(payload, ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            raise QueueError(f"payload not JSON-serializable: {exc_note(exc)}")
        if len(body.encode("utf-8")) + len(goal.encode("utf-8")) \
                > MAX_PAYLOAD_BYTES:
            raise QueueError(
                f"payload too large (>{MAX_PAYLOAD_BYTES} bytes); "
                "store big data locally and queue a reference")
        if _finite_number(ttl_seconds) is None \
                or ttl_seconds <= 0 \
                or ttl_seconds > MAX_TTL_SECONDS:
            # NaN would make expires_at NaN: never expires, never
            # pruned. A string would crash the comparison.
            raise QueueError("ttl out of range (1s .. 30d)")
        generated_key = idempotency_key is None
        key = idempotency_key if idempotency_key is not None \
            else uuid.uuid4().hex
        if not isinstance(key, str) \
                or not IDEMPOTENCY_KEY_RE.fullmatch(key):
            raise QueueError(
                "bad idempotency key (worker charset is "
                "A-Za-z0-9._-, 1-128 chars)")
        self.expire_due()
        now = self._now()
        ph = payload_hash(goal, kind, payload)
        with self._lock:
            # BEGIN IMMEDIATE: duplicate check, active-cap
            # check and insert are one atomic step across
            # processes sharing this queue file; otherwise two
            # processes both see "no row" and one crashes on
            # the primary key instead of reading duplicate.
            began = False
            try:
                if not self._conn.in_transaction:
                    self._conn.execute("BEGIN IMMEDIATE")
                    began = True
                return self._enqueue_locked(
                    goal, kind, payload, body, key, ph, now,
                    ttl_seconds, generated_key=generated_key)
            except BaseException:
                if began and self._conn.in_transaction:
                    self._conn.rollback()
                raise

    def _enqueue_locked(self, goal, kind, payload, body, key,
            ph, now, ttl_seconds,
            generated_key: bool = False) -> QueueTask:
        row = self._conn.execute(
            "SELECT payload_hash FROM tasks WHERE key=?",
            (key,)).fetchone()
        if row:
            if row[0] not in (ph, _legacy_payload_hash(
                    goal, kind, payload)):
                raise ConflictError(
                    "idempotency key already used with a "
                    "different payload")
            if row[0] != ph:
                self._conn.execute(
                    "UPDATE tasks SET payload_hash=? WHERE key=?",
                    (ph, key))
                self._conn.commit()
            task = self._get_locked(key)
            self._conn.commit()
            task.duplicate = True
            return task
        if not generated_key:
            tomb = self._conn.execute(
                "SELECT payload_hash,status,created_at,acked_at "
                "FROM tombstones WHERE key=?", (key,)).fetchone()
            if tomb:
                if tomb[0] not in (ph, _legacy_payload_hash(
                        goal, kind, payload)):
                    raise ConflictError(
                        "idempotency key already used with a "
                        "different payload")
                # Same key+work already reached a terminal
                # state and was pruned: idempotent duplicate,
                # never a second execution.
                self._conn.commit()
                return QueueTask(
                    idempotency_key=key, goal=goal, kind=kind,
                    payload=payload,
                    status=tomb[1] if tomb[1] in
                    TERMINAL_STATUSES else "done",
                    created_at=_finite_number(tomb[2]) or now,
                    expires_at=now + ttl_seconds,
                    duplicate=True,
                    acked_at=_finite_number(tomb[3]))
        if generated_key:
            # No caller idempotency key (panel double-click):
            # an identical still-active task is the same work
            # already queued, not a second copy. Terminal
            # rows do not block a genuine re-queue.
            row = self._conn.execute(
                "SELECT key FROM tasks WHERE payload_hash=? "
                "AND status NOT IN "
                "('done','expired','conflict','failed') "
                "ORDER BY created_at LIMIT 1", (ph,)).fetchone()
            if row:
                task = self._get_locked(row[0])
                self._conn.commit()
                task.duplicate = True
                return task
        active = self._conn.execute(
            "SELECT count(*) FROM tasks WHERE status NOT IN "
            "('done','expired','conflict','failed')"
        ).fetchone()[0]
        if active >= MAX_ACTIVE_TASKS:
            raise QueueError(
                f"queue full ({MAX_ACTIVE_TASKS} active tasks); "
                "let queued work finish or expire first")
        self._prune_terminal_locked(commit=False)
        self._conn.execute(
            "INSERT INTO tasks (key,goal,kind,payload,"
            "payload_hash,status,created_at,expires_at,version,"
            "prepared_result,result,attempts,claim_token) "
            "VALUES (?,?,?,?,?,?,?,?,?, '', '', 0, '')",
            (key, goal, kind, body, ph, "queued_local", now,
             now + ttl_seconds, 1))
        self._conn.commit()
        return self._get_locked(key)

    def _row_task(self, row) -> QueueTask:
        # A corrupt row must not crash list/claim/status: it
        # surfaces as a failed task with an empty payload.
        raw_payload = row[3] if isinstance(row[3], str) else ""
        payload_corrupt = False
        try:
            # A corrupt oversized payload column must not be
            # parsed into an unbounded in-memory/status payload.
            if len(raw_payload) > MAX_PAYLOAD_BYTES * 2:
                raise ValueError("payload column too large")
            def _no_dupes(pairs):
                obj = {}
                for k, v in pairs:
                    if k in obj:
                        raise ValueError(
                            "duplicate JSON key in payload")
                    obj[k] = v
                return obj
            payload = json.loads(raw_payload or "{}",
                                 object_pairs_hook=_no_dupes)
            if not isinstance(payload, dict):
                payload = {}
                payload_corrupt = True
            else:
                _validate_json_value(payload)
        except (ValueError, TypeError, QueueError):
            payload = {}
            payload_corrupt = True
        def _num(value, default=0.0):
            number = _finite_number(value)
            return default if number is None else number
        def _int(value, default=0):
            number = _finite_number(value)
            return default if number is None else int(number)
        status = row[5] if row[5] in STATUSES else "failed"
        # Corrupt rows fail closed: an empty goal, unknown
        # kind, or unparseable payload in a live status was
        # claimable/executable as a fabricated empty task.
        if status not in TERMINAL_STATUSES and (
                payload_corrupt
                or row[2] not in KINDS
                or not isinstance(row[1], str)
                or not row[1].strip()):
            status = "failed"
        # Corrupt rows are untrusted text: goal/payload/results
        # reach status views, so redact like a live write would
        # have screened them.
        from friday.secrets_text import redact, redact_obj
        return QueueTask(
            idempotency_key=str(row[0] or "")[:128],
            goal=redact(row[1])[:MAX_GOAL_CHARS]
            if isinstance(row[1], str) else "",
            kind=row[2] if row[2] in KINDS else "gui",
            payload=redact_obj(payload), status=status,
            created_at=_num(row[6]), expires_at=_num(row[7]),
            version=max(1, min(_int(row[8], 1), 10 ** 9)),
            prepared_result=redact(row[9])[:8000]
            if isinstance(row[9], str) else "",
            result=redact(row[10])[:8000]
            if isinstance(row[10], str) else "",
            attempts=max(0, _int(row[11], 0)),
            panel_task_id=row[12][:128]
            if len(row) > 12 and isinstance(row[12], str)
            else "",
            acked_at=_num(row[13], None)
            if len(row) > 13 else None)

    _COLS = ("key,goal,kind,payload,payload_hash,status,created_at,"
             "expires_at,version,prepared_result,result,attempts,"
             "panel_task_id,acked_at")

    def _get_locked(self, key: str) -> Optional[QueueTask]:
        row = self._conn.execute(
            f"SELECT {self._COLS} FROM tasks WHERE key=?",
            (key,)).fetchone()
        return self._row_task(row) if row else None

    def get(self, key: str) -> Optional[QueueTask]:
        if not isinstance(key, str) or len(key) > 128:
            return None
        self.expire_due()
        with self._lock:
            return self._get_locked(key)

    def _prune_terminal_locked(self, *, commit: bool = True) -> int:
        """Keep only the newest terminal rows (idempotency history
        is bounded; active work is never pruned). Pruned keys
        become tombstones (bounded, larger) so a cloud replay
        of completed work is recognised, not re-executed."""
        self._conn.execute(
            "INSERT INTO tombstones (key,payload_hash,status,"
            "acked_at,created_at) SELECT key,payload_hash,status,"
            "acked_at,created_at FROM tasks WHERE status IN "
            "('done','expired','conflict','failed') AND key NOT IN "
            "(SELECT key FROM tasks WHERE status IN "
            "('done','expired','conflict','failed') "
            "ORDER BY (typeof(created_at) "
            "IN ('integer','real')) DESC, created_at DESC "
            "LIMIT ?) ON CONFLICT(key) DO UPDATE SET "
            "payload_hash=excluded.payload_hash, "
            "status=excluded.status, "
            "acked_at=coalesce(tombstones.acked_at, "
            "excluded.acked_at)",
            (MAX_TERMINAL_KEPT,))
        cur = self._conn.execute(
            "DELETE FROM tasks WHERE status IN "
            "('done','expired','conflict','failed') AND key NOT IN "
            "(SELECT key FROM tasks WHERE status IN "
            "('done','expired','conflict','failed') "
            # Corrupt text/NULL created_at sorts above every
            # number in SQLite: without the typeof guard,
            # corrupt terminal rows are retained forever and
            # legit history is pruned in their place.
            "ORDER BY (typeof(created_at) "
            "IN ('integer','real')) DESC, created_at DESC "
            "LIMIT ?)",
            (MAX_TERMINAL_KEPT,))
        pruned = cur.rowcount
        count = self._conn.execute(
            "SELECT count(*) FROM tombstones").fetchone()[0]
        if count > MAX_TOMBSTONES:
            # Acked tombstones go first; unacked ones are the
            # belt against re-execution and are kept longest.
            self._conn.execute(
                "DELETE FROM tombstones WHERE key IN "
                "(SELECT key FROM tombstones ORDER BY "
                "(acked_at IS NULL) ASC, "
                "(typeof(created_at) IN ('integer','real')) ASC, "
                "created_at ASC LIMIT ?)",
                (count - MAX_TOMBSTONES,))
        if commit:
            self._conn.commit()
        return pruned

    def tombstone(self, key: str) -> Optional[dict]:
        if not isinstance(key, str) or len(key) > 128:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT payload_hash,status,acked_at,created_at "
                "FROM tombstones WHERE key=?", (key,)).fetchone()
        if not row:
            return None
        return {"idempotency_key": key, "payload_hash": row[0],
                "status": row[1], "acked_at": row[2],
                "created_at": row[3]}

    def pending_acks(self, limit: int = 100) -> List[dict]:
        """Terminal work the cloud has not acknowledged yet:
        live terminal rows plus unacked tombstones."""
        limit = _clamp_limit(limit, 100, 500)
        with self._lock:
            rows = self._conn.execute(
                "SELECT key,status FROM tasks WHERE status IN "
                "('done','expired','conflict','failed') AND "
                "acked_at IS NULL ORDER BY created_at LIMIT ?",
                (limit,)).fetchall()
            out = [{"idempotency_key": r[0], "status": r[1]}
                   for r in rows
                   if isinstance(r[0], str)
                   and IDEMPOTENCY_KEY_RE.fullmatch(r[0])]
            if len(out) < limit:
                rows = self._conn.execute(
                    "SELECT key,status FROM tombstones WHERE "
                    "acked_at IS NULL ORDER BY created_at "
                    "LIMIT ?", (limit - len(out),)).fetchall()
                seen = {o["idempotency_key"] for o in out}
                out.extend(
                    {"idempotency_key": r[0], "status": r[1]}
                    for r in rows
                    if isinstance(r[0], str)
                    and IDEMPOTENCY_KEY_RE.fullmatch(r[0])
                    and r[0] not in seen)
            return out

    def mark_acked(self, keys) -> int:
        if not isinstance(keys, (list, tuple, set)):
            return 0  # a bare string would mark single-char keys
        keys = [k for k in keys if isinstance(k, str)
                and IDEMPOTENCY_KEY_RE.fullmatch(k)][:500]
        if not keys:
            return 0
        now = self._now()
        marks = ",".join("?" * len(keys))
        with self._lock:
            cur = self._conn.execute(
                f"UPDATE tasks SET acked_at=? WHERE acked_at "
                f"IS NULL AND status IN "
                f"('done','expired','conflict','failed') "
                f"AND key IN ({marks})", (now, *keys))
            cur2 = self._conn.execute(
                f"UPDATE tombstones SET acked_at=? WHERE "
                f"acked_at IS NULL AND key IN ({marks})",
                (now, *keys))
            self._conn.commit()
            return cur.rowcount + cur2.rowcount

    def list(self, status: Optional[str] = None,
             limit: int = MAX_ACTIVE_TASKS + MAX_TERMINAL_KEPT
             ) -> List[QueueTask]:
        if _finite_number(limit) is None:
            limit = MAX_ACTIVE_TASKS + MAX_TERMINAL_KEPT
        if int(limit) <= 0:
            return []  # zero/negative asks for nothing
        limit = max(1, min(int(limit),
                           MAX_ACTIVE_TASKS + MAX_TERMINAL_KEPT))
        if status is not None and status not in STATUSES:
            return []
        self.expire_due()
        with self._lock:
            if status:
                rows = self._conn.execute(
                    f"SELECT {self._COLS} FROM tasks WHERE status=? "
                    "ORDER BY created_at LIMIT ?",
                    (status, limit)).fetchall()
            else:
                rows = self._conn.execute(
                    f"SELECT {self._COLS} FROM tasks "
                    "ORDER BY created_at LIMIT ?",
                    (limit,)).fetchall()
            return [self._row_task(r) for r in rows]

    _SETTABLE = {"status", "payload_hash", "prepared_result",
                 "result", "attempts", "version", "claim_token",
                 "claimed_at", "expires_at", "panel_task_id",
                 "acked_at"}

    def _set(self, key: str, _expected=None,
             _expected_token=None, **fields: Any) -> bool:
        if not fields or any(k not in self._SETTABLE
                             for k in fields):
            raise QueueError("refusing to set unknown queue field")
        if "status" in fields and fields["status"] not in STATUSES:
            raise QueueError("refusing unknown queue status")
        cols = ", ".join(f"{k}=?" for k in fields)
        where = "key=?"
        params = [*fields.values(), key]
        if _expected:
            # Conditional transition: a late completion/failure
            # must not overwrite a terminal state that landed
            # between the caller's read and this write.
            marks = ",".join("?" * len(_expected))
            where += f" AND status IN ({marks})"
            params.extend(_expected)
        if _expected_token is not None:
            where += " AND claim_token=?"
            params.append(_expected_token)
        with self._lock:
            cur = self._conn.execute(
                f"UPDATE tasks SET {cols} WHERE {where}", params)
            self._conn.commit()
            return cur.rowcount == 1

    def expire_due(self) -> int:
        now = self._now()
        with self._lock:
            # Unknown status is failed in every view
            # (_row_task); leaving it in the row made it
            # immortal: never expired, never pruned, and
            # counted against the active cap forever.
            self._conn.execute(
                "UPDATE tasks SET status='failed', "
                "claim_token='' WHERE status NOT IN "
                "('queued_local','queued_cloud','prepared',"
                "'ready_gui','executing','done','expired',"
                "'conflict','failed')")
            # Executing lease: reclaim after 15 min (crash/approval
            # strand), expire after TTL.
            # typeof guards: a text/NULL expiry compares greater
            # than every number in SQLite and would be immortal;
            # a future claimed_at would never reclaim its lease.
            self._conn.execute(
                "UPDATE tasks SET status='ready_gui', claim_token='' "
                "WHERE status='executing' AND "
                "coalesce(panel_task_id,'')='' AND "
                "(claimed_at IS NULL "
                "OR typeof(claimed_at) NOT IN ('integer','real') "
                "OR claimed_at<? OR claimed_at>?) "
                "AND typeof(expires_at) "
                "IN ('integer','real') AND expires_at>=?",
                (now - 900, now + 900, now))
            cur = self._conn.execute(
                "UPDATE tasks SET status='expired' WHERE "
                "(typeof(expires_at) NOT IN ('integer','real') "
                "OR expires_at<?) "
                "AND status IN ('queued_local','queued_cloud',"
                "'prepared','ready_gui','executing')", (now,))
            self._conn.commit()
            return cur.rowcount

    def status_view(self) -> dict:
        self.expire_due()
        with self._lock:
            self._prune_terminal_locked()
            counts: dict = {}
            for row in self._conn.execute(
                    "SELECT status, count(*) FROM tasks "
                    "GROUP BY status"):
                # Corrupt status strings are untrusted text:
                # they must not leak verbatim into status.
                name = row[0] if row[0] in STATUSES else "unknown"
                counts[name] = counts.get(name, 0) + (
                    row[1] if isinstance(row[1], int) else 0)
            rows = self._conn.execute(
                f"SELECT {self._COLS} FROM tasks "
                "ORDER BY created_at DESC LIMIT 50").fetchall()
        return {"counts": counts,
                "tasks": [self._row_task(r).to_dict()
                          for r in reversed(rows)],
                "quarantined_db": self.quarantined}

    # -- wake execution (desktop GUI, exactly once) -------------------
    def claim_ready_gui(self, *, allow_local: bool = True) -> List[QueueTask]:
        """Claim prepared GUI tasks for desktop execution. Claiming
        is atomic; a second claim returns nothing for the same task,
        so a wake-sync replay cannot double-execute.

        A corrupt row (unparseable payload, unknown kind, empty
        or secret-shaped goal/payload that status views redact)
        is marked failed and skipped: claiming it would execute
        a fabricated empty/redacted task while the row sat in
        ``executing`` behind a ``failed``-looking task object.
        """
        # Only exact True may claim locally-queued work.
        allow_local = allow_local is True
        self.expire_due()
        claimed = []
        with self._lock:
            rows = self._conn.execute(
                f"SELECT {self._COLS} FROM tasks WHERE status IN "
                + ("('ready_gui','prepared','queued_local',"
                   "'queued_cloud')" if allow_local else
                   "('ready_gui','prepared','queued_cloud')")
                + " AND kind='gui' AND goal IS NOT NULL "
                "AND length(trim(goal)) > 0 "
                "ORDER BY created_at LIMIT ?",
                (MAX_CLAIM_BATCH * 10,)).fetchall()
            for row in rows:
                if len(claimed) >= MAX_CLAIM_BATCH:
                    break
                task = self._row_task(row)
                if task.status == "failed" or \
                        task.goal != row[1] or \
                        not self._payload_intact(row):
                    self._conn.execute(
                        "UPDATE tasks SET status='failed', "
                        "claim_token='' WHERE key=? AND status=?",
                        (row[0], row[5]))
                    self._conn.commit()
                    continue
                token = uuid.uuid4().hex
                cur = self._conn.execute(
                    "UPDATE tasks SET status='executing', claimed_at=?, "
                    "claim_token=? WHERE key=? AND status=?",
                    (self._now(), token, row[0], row[5]))
                if cur.rowcount == 1:
                    self._conn.commit()
                    task = self._get_locked(row[0])
                    if task is None:
                        continue
                    task.claim_token = token
                    claimed.append(task)
            return claimed

    def _push_intact(self, task) -> bool:
        """Stored row is exactly the task being pushed: a
        legacy secret-bearing goal/payload surfaces redacted
        in _row_task, and pushing that redacted copy stored
        a mutated task in the cloud that local claim then
        failed. Quarantine instead."""
        with self._lock:
            row = self._conn.execute(
                "SELECT goal,kind,payload FROM tasks "
                "WHERE key=?",
                (task.idempotency_key,)).fetchone()
        if row is None or row[0] != task.goal:
            return False
        from friday.secrets_text import contains_secret
        if contains_secret(row[0]):
            return False
        return self._payload_intact((None, None, None, row[2]))

    @staticmethod
    def _payload_intact(row) -> bool:
        """Stored payload parses, validates, and carries no
        secret the status view would have to redact away."""
        raw = row[3] if isinstance(row[3], str) else ""
        if len(raw) > MAX_PAYLOAD_BYTES * 2:
            return False
        try:
            payload = json.loads(raw or "{}")
            if not isinstance(payload, dict):
                return False
            _validate_json_value(payload)
            from friday.secrets_text import payload_has_secret
            return not payload_has_secret(payload)
        except Exception:  # noqa: BLE001 - corrupt row
            return False

    def _check_claim_token(self, key, claim_token):
        if claim_token is None:
            return
        if not isinstance(claim_token, str) or not claim_token:
            # An empty token matches a cleared claim_token
            # column; it is not lease proof.
            raise QueueError("stale claim token")
        with self._lock:
            row = self._conn.execute(
                "SELECT claim_token FROM tasks WHERE key=?",
                (key,)).fetchone()
        if not row or not isinstance(claim_token, str) \
                or row[0] != claim_token:
            # A stale executor whose lease was reclaimed must
            # not complete/fail the new execution.
            raise QueueError("stale claim token")

    def renew_claim(self, key: str,
                    claim_token: Optional[str] = None,
                    panel_task_id: Optional[str] = None) -> bool:
        """Renew an executing lease (queued/running/waiting
        approval on the panel) and persist the panel task id,
        so the lease never reclaims into a duplicate submit.
        Only the lease holder may renew."""
        if not isinstance(key, str) or len(key) > 128:
            return False
        self._check_panel_task_id(panel_task_id)
        self._check_claim_token(key, claim_token)
        fields = {"claimed_at": self._now()}
        if panel_task_id:
            fields["panel_task_id"] = panel_task_id
        return self._set(key, _expected=("executing",),
                         _expected_token=claim_token, **fields)

    def executing_claims(self, limit: int = 500) -> List[QueueTask]:
        """Executing rows with lease proof, for the daemon to
        poll the persisted panel task and settle/renew."""
        limit = _clamp_limit(limit, 500, 500)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT {self._COLS},claim_token FROM tasks "
                "WHERE status='executing' ORDER BY "
                "(typeof(claimed_at) IN ('integer','real')), "
                "claimed_at, created_at "
                "LIMIT ?", (limit,)).fetchall()
            out = []
            for row in rows:
                task = self._row_task(row)
                task.claim_token = row[14] \
                    if isinstance(row[14], str) else ""
                out.append(task)
            return out

    @staticmethod
    def _check_panel_task_id(panel_task_id) -> None:
        if panel_task_id is not None and (
                not isinstance(panel_task_id, str)
                or len(panel_task_id) > 128
                or any(ord(c) < 32 or ord(c) == 127
                       for c in panel_task_id)):
            raise QueueError("bad panel task id")

    def complete(self, key: str, result: str,
                 claim_token: Optional[str] = None,
                 panel_task_id: Optional[str] = None) -> QueueTask:
        if not isinstance(key, str):
            raise QueueError("no such task")
        self._check_panel_task_id(panel_task_id)
        self._check_claim_token(key, claim_token)
        task = self.get(key)
        if task is None:
            raise QueueError("no such task")
        if task.status == "done":
            task.duplicate = True        # idempotent completion
            return task
        if task.status not in ("executing", "ready_gui", "prepared",
                               "queued_cloud"):
            raise QueueError(
                f"cannot complete task in status {task.status}")
        _fields = {"status": "done",
                   "result": _bounded_result(result)}
        if isinstance(panel_task_id, str) and panel_task_id \
                and len(panel_task_id) <= 128:
            _fields["panel_task_id"] = panel_task_id
        if not self._set(
                key, _expected=("executing", "ready_gui",
                                "prepared", "queued_cloud"),
                _expected_token=claim_token, **_fields):
            task = self.get(key)
            if task is not None and task.status == "done":
                task.duplicate = True
                return task
            raise QueueError(
                "task state changed before completion")
        return self.get(key)

    def fail(self, key: str, detail: str,
             claim_token: Optional[str] = None,
             panel_task_id: Optional[str] = None) -> QueueTask:
        if not isinstance(key, str):
            raise QueueError("no such task")
        self._check_panel_task_id(panel_task_id)
        self._check_claim_token(key, claim_token)
        task = self.get(key)
        if task is None:
            raise QueueError("no such task")
        if task.status in TERMINAL_STATUSES:
            task.duplicate = True  # terminal state is immutable
            return task
        _fields = {"status": "failed",
                   "result": _bounded_result(detail)}
        if isinstance(panel_task_id, str) and panel_task_id \
                and len(panel_task_id) <= 128:
            _fields["panel_task_id"] = panel_task_id
        if not self._set(
                key, _expected=tuple(
                    s for s in STATUSES
                    if s not in TERMINAL_STATUSES),
                _expected_token=claim_token, **_fields):
            task = self.get(key)
            if task is not None and \
                    task.status in TERMINAL_STATUSES:
                task.duplicate = True
                return task
            raise QueueError("task state changed before failure")
        return self.get(key)


# ---------------------------------------------------------------- signing
class RequestSigner:
    """HMAC-SHA256 signed requests. Secret comes from a callable
    (credential broker sink in production); it is never stored on
    this object beyond the call, logged, or returned."""

    def __init__(self, device_id: str,
                 secret_provider: Callable[[], str], *,
                 clock: Callable[[], float] = time.time) -> None:
        self.device_id = device_id
        self._secret_provider = secret_provider
        self.clock = clock

    def sign(self, method: str, path: str, body: bytes) -> Dict[str, str]:
        # Canonical fields must not contain the separator:
        # a newline in device/method/path would let one
        # signed form be reinterpreted as another.
        for value in (self.device_id, method, path):
            if not isinstance(value, str) or not value \
                    or len(value) > 500 or any(
                        ord(c) < 32 or ord(c) == 127
                        for c in value):
                raise QueueError("signing field is malformed")
        if not isinstance(body, (bytes, bytearray)):
            raise QueueError("signing body must be bytes")
        try:
            now = float(self.clock())
        except Exception as exc:
            raise QueueError(
                f"signing clock failed: {exc_note(exc)}") from exc
        if not math.isfinite(now):
            raise QueueError("signing clock is non-finite")
        ts = str(int(now))
        nonce = _secrets.token_hex(16)
        # v2 canonical binds the device id into the signature:
        # v1 left x-jarvis-device unsigned, so a captured request
        # could be replayed under another device header inside
        # the timestamp window. Worker mirrors this exactly;
        # deploying one side without the other fails closed 401.
        canonical = "\n".join(
            ["v2", self.device_id, method.upper(), path, ts, nonce,
             hashlib.sha256(body).hexdigest()])
        try:
            secret = self._secret_provider()
        except Exception as exc:
            raise QueueError(
                f"queue secret unavailable: {exc_note(exc)}"
            ) from exc
        if not isinstance(secret, str) or not secret:
            raise QueueError("queue secret not configured")
        sig = hmac.new(secret.encode(), canonical.encode(),
                       hashlib.sha256).hexdigest()
        return {"X-Jarvis-Device": self.device_id,
                "X-Jarvis-Timestamp": ts, "X-Jarvis-Nonce": nonce,
                "X-Jarvis-Signature": sig}


def _resp_failed(resp) -> bool:
    """Canonical verdict (memory.interfaces): explicit
    failure body beside a success HTTP status."""
    from friday.memory.interfaces import explicit_failure_payload
    return isinstance(resp, dict) and \
        explicit_failure_payload(resp)

# ---------------------------------------------------------------- sync
class CloudQueueClient:
    """Sync engine. Transport protocol:
    transport(method, path, body_bytes, headers) -> (status, dict)
    Raising OSError = offline; local queue keeps everything."""

    def __init__(self, queue: LocalQueue, signer: RequestSigner,
                 transport: Callable, *, enabled: bool = True) -> None:
        self.queue = queue
        self.signer = signer
        self.transport = transport
        self.enabled = enabled

    def _call(self, method: str, path: str, obj: Any):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        headers = self.signer.sign(method, path, body)
        headers["Content-Type"] = "application/json"
        return self.transport(method, path, body, headers)

    def ack_terminal(self) -> dict:
        """Ack terminal work to the cloud so its list stops
        returning completed tasks. Best-effort: failure keeps
        local terminal rows/tombstones as the belt and is
        reported, never raised into the settle path."""
        if self.enabled is not True:
            return {"acked": 0, "detail": "disabled"}
        total = 0
        for _batch in range(10):
            pending = self.queue.pending_acks(100)
            if not pending:
                break
            try:
                status, resp = self._call(
                    "POST", "/v1/tasks/ack", {"acks": [
                        {"idempotency_key":
                         a["idempotency_key"],
                         "outcome": a["status"]
                         if a["status"] in TERMINAL_STATUSES
                         else "done"} for a in pending]})
            except Exception as exc:
                return {"acked": total,
                        "detail": f"ack offline: {exc_note(exc)}"}
            acked = resp.get("acked") if isinstance(
                resp, dict) else None
            if status != 200 or not isinstance(acked, list) \
                    or _resp_failed(resp):
                return {"acked": total,
                        "detail": f"ack refused ({status})"}
            wanted = {a["idempotency_key"] for a in pending}
            keys = [k for k in acked if k in wanted]
            if not keys:
                return {"acked": total,
                        "detail": "ack acknowledged nothing"}
            self.queue.mark_acked(keys)
            total += len(keys)
            if len(keys) < len(pending):
                break
        return {"acked": total}

    def complete(self, key: str, result: str,
                 claim_token: Optional[str] = None,
                 panel_task_id: Optional[str] = None) -> QueueTask:
        task = self.queue.complete(
            key, result, claim_token=claim_token,
            panel_task_id=panel_task_id)
        self.ack_terminal()
        return task

    def fail(self, key: str, detail: str,
             claim_token: Optional[str] = None,
             panel_task_id: Optional[str] = None) -> QueueTask:
        task = self.queue.fail(
            key, detail, claim_token=claim_token,
            panel_task_id=panel_task_id)
        self.ack_terminal()
        return task

    def sync(self) -> dict:
        if self.enabled is not True:
            return {"status": "disabled", "pushed": 0, "pulled": 0,
                    "detail": "cloud queue toggle is off"}
        self.queue.expire_due()
        pushed = pulled = conflicts = 0
        # push local -> cloud (idempotent on the Worker)
        for task in self.queue.list("queued_local"):
            # Poison quarantine: a legacy/corrupt row the
            # Worker can never accept (key charset, goal,
            # payload) is conflicted and skipped, never
            # head-of-line blocking every later task.
            try:
                if not IDEMPOTENCY_KEY_RE.fullmatch(
                        task.idempotency_key or ""):
                    raise QueueError("bad idempotency key")
                _hash = payload_hash(
                    task.goal, task.kind, task.payload)
                if not task.goal.strip() or \
                        len(task.goal) > MAX_GOAL_CHARS:
                    raise QueueError("bad goal")
                if not self.queue._push_intact(task):
                    raise QueueError(
                        "stored task is corrupt or "
                        "secret-bearing")
            except Exception as exc:
                if self.queue._set(
                        task.idempotency_key,
                        _expected=("queued_local",),
                        status="conflict",
                        result=_bounded_result(
                            f"quarantined poison task: "
                            f"{exc_note(exc)}")):
                    conflicts += 1
                continue
            try:
                status, resp = self._call("POST", "/v1/tasks", {
                    "idempotency_key": task.idempotency_key,
                    "goal": task.goal, "kind": task.kind,
                    "payload": task.payload,
                    "payload_hash": _hash,
                    # Worker bounds: a legacy version/expiry
                    # past them 422-quarantined a valid task.
                    "expires_at": min(
                        task.expires_at,
                        self.queue._now() + MAX_TTL_SECONDS),
                    "version": max(1, min(task.version, 1000))})
            except Exception as exc:
                self.queue._set(task.idempotency_key,
                                attempts=task.attempts + 1)
                return {"status": "offline", "pushed": pushed,
                        "pulled": pulled,
                        "detail": f"offline, kept locally: {exc_note(exc)}"}
            if isinstance(status, bool) or not isinstance(
                    status, int):
                self.queue._set(task.idempotency_key,
                                attempts=task.attempts + 1)
                return {"status": "error", "pushed": pushed,
                        "pulled": pulled,
                        "detail": "malformed cloud status; "
                                  "remaining tasks kept local"}
            if status in (200, 201) and isinstance(resp, dict) \
                    and _resp_failed(resp):
                # HTTP 200 with an explicit failure body is
                # not proof the cloud stored the task.
                self.queue._set(task.idempotency_key,
                                attempts=task.attempts + 1)
                return {"status": "error", "pushed": pushed,
                        "pulled": pulled,
                        "detail": "cloud refused the task; "
                                  "remaining tasks kept local"}
            if status in (200, 201) and not isinstance(resp, dict):
                # A success status with a malformed body is not
                # proof the cloud stored the task.
                self.queue._set(task.idempotency_key,
                                attempts=task.attempts + 1)
                return {"status": "error", "pushed": pushed,
                        "pulled": pulled,
                        "detail": "malformed cloud response; "
                                  "remaining tasks kept local"}
            if status == 409:
                if self.queue._set(
                        task.idempotency_key,
                        _expected=("queued_local",),
                        status="conflict"):
                    conflicts += 1
            elif status in (200, 201):
                # Conditional: a task completed/expired while
                # the push was in flight must not be resurrected
                # to queued_cloud for duplicate execution.
                if self.queue._set(
                        task.idempotency_key,
                        _expected=("queued_local",),
                        status="queued_cloud"):
                    pushed += 1
            elif status == 422 and isinstance(resp, dict) \
                    and resp.get("error") == "bad expiry":
                # Expiry-only refusal of a locally-live task
                # (expire_due already ran) is clock skew at the
                # boundary, not poison: a client a few minutes
                # behind the Worker sends a short-TTL expiry
                # already past by the Worker clock.  Quarantining
                # it as conflict lost the work permanently; keep
                # it queued and back off like a transient refusal.
                self.queue._set(task.idempotency_key,
                                attempts=task.attempts + 1)
                return {"status": "backoff", "pushed": pushed,
                        "pulled": pulled,
                        "detail": "cloud refused expiry "
                                  "(clock skew?); task kept "
                                  "local for retry"}
            elif status in (413, 422):
                # Task-specific validation refusal: this row
                # can never sync as-is. Quarantine it and
                # keep pushing the rest (auth/endpoint 4xx
                # below still stops the whole sync).
                if self.queue._set(
                        task.idempotency_key,
                        _expected=("queued_local",),
                        status="conflict",
                        attempts=task.attempts + 1,
                        result=_bounded_result(
                            f"cloud rejected task ({status}); "
                            "quarantined")):
                    conflicts += 1
            else:
                self.queue._set(task.idempotency_key,
                                attempts=task.attempts + 1)
                if status in (429, 500, 502, 503):
                    return {"status": "backoff", "pushed": pushed,
                            "pulled": pulled,
                            "detail": f"cloud {status}; backing off, "
                                      "remaining tasks kept local"}
                # Any other refusal (4xx auth/validation) is a
                # failed push, never a final "ok" sync.
                return {"status": "error", "pushed": pushed,
                        "pulled": pulled,
                        "detail": f"cloud refused push ({status}); "
                                  "remaining tasks kept local"}
        # Ack terminal work before pulling, so completed
        # tasks leave the cloud list instead of replaying.
        _ack = self.ack_terminal()
        acked = _ack.get("acked", 0)
        ack_error = _ack.get("detail", "")
        # pull cloud state (prepared research / ready GUI),
        # cursor-paginated: one oldest-100 page permanently
        # wedged sync once terminal rows filled it.
        remotes: List[dict] = []
        cursor = ""
        seen_cursors = {""}
        truncated = False
        for _page in range(100):          # bounded: 100*100 tasks
            from urllib.parse import quote as _quote
            path = ("/v1/tasks?device="
                    + _quote(self.signer.device_id, safe=""))
            if cursor:
                path += "&cursor=" + _quote(cursor, safe="")
            try:
                status, resp = self._call("GET", path, {})
            except Exception as exc:
                return {"status": "offline", "pushed": pushed,
                        "pulled": 0,
                        "detail": f"pull offline: {exc_note(exc)}"}
            if isinstance(status, bool) or not isinstance(
                    status, int) or status != 200:
                return {"status": "error", "pushed": pushed,
                        "pulled": 0,
                        "detail": "cloud returned "
                                  f"{status if isinstance(status, int) and not isinstance(status, bool) else 'malformed'}"}
            if isinstance(resp, dict) and _resp_failed(resp):
                return {"status": "error", "pushed": pushed,
                        "pulled": 0,
                        "detail": "cloud pull refused; local "
                                  "state untouched"}
            if not isinstance(resp, dict) or not isinstance(
                    resp.get("tasks", []), list):
                return {"status": "error", "pushed": pushed,
                        "pulled": 0,
                        "detail": "malformed cloud response; local "
                                  "state untouched"}
            page = resp.get("tasks", [])
            if len(page) > 100 or len(remotes) + len(page) > 10000:
                return {"status": "error", "pushed": pushed,
                        "pulled": 0, "truncated": True,
                        "detail": "cloud page too large; local "
                                  "state untouched"}
            remotes.extend(page)
            raw_cursor = resp.get("next_cursor") or ""
            if not isinstance(raw_cursor, str) \
                    or len(raw_cursor) > 500:
                return {"status": "error", "pushed": pushed,
                        "pulled": 0,
                        "detail": "malformed cloud cursor; local "
                                  "state untouched"}
            cursor = raw_cursor
            if not cursor:
                break
            if cursor in seen_cursors:
                truncated = True
                break
            seen_cursors.add(cursor)
        else:
            truncated = bool(cursor)
        if truncated:
            # A repeating/exhausted cursor means the pull is
            # incomplete: processing a partial page as a full
            # sync would fabricate completeness.
            return {"status": "error", "pushed": pushed,
                    "pulled": 0, "truncated": True,
                    "detail": "cloud pull truncated; local "
                              "state untouched"}
        _seen_remote = set()
        for remote in remotes:
            if isinstance(remote, dict):
                _rk = remote.get("idempotency_key")
                if isinstance(_rk, str) and _rk in _seen_remote:
                    continue  # duplicate row, not new evidence
                if isinstance(_rk, str):
                    _seen_remote.add(_rk)
            if not isinstance(remote, dict):
                conflicts += 1
                continue
            key = remote.get("idempotency_key", "")
            if not isinstance(key, str) \
                    or not IDEMPOTENCY_KEY_RE.fullmatch(key):
                conflicts += 1
                continue
            if remote.get("payload_corrupt") is True:
                # The cloud copy is unreadable; its hash
                # cannot match, and conflicting the intact
                # local row over it loses executable work.
                conflicts += 1
                continue
            # Remote numeric fields are untrusted: malformed
            # version/expiry is a conflict, never a crash and
            # never a fabricated state transition.
            version = remote.get("version", 1)
            expires = remote.get("expires_at")
            if isinstance(version, bool) or not isinstance(
                    version, int) or not 1 <= version <= 10 ** 9:
                conflicts += 1
                continue
            if expires is not None and \
                    _finite_number(expires) is None:
                conflicts += 1
                continue
            local = self.queue.get(key)
            if local is None and self.queue.tombstone(key):
                # Completed here, pruned, ack lost: the cloud
                # replay is not new work. Next sync re-acks.
                continue
            if local is None:
                # task created while laptop off (e.g. from phone):
                # adopt it locally, GUI still executes here on wake
                try:
                    ttl = MAX_TTL_SECONDS if expires is None else min(
                        MAX_TTL_SECONDS, max(
                            60.0, float(expires)
                            - self.queue._now()))
                    adopted = self.queue.enqueue(
                        remote.get("goal", ""), kind=remote.get(
                            "kind", "gui"),
                        payload=remote.get("payload")
                        if isinstance(remote.get("payload"), dict)
                        else {},
                        idempotency_key=key,
                        ttl_seconds=ttl)
                except (QueueError, ValueError, TypeError):
                    conflicts += 1
                    continue
                local = adopted
            if local.status in TERMINAL_STATUSES or \
                    local.status == "executing":
                # Terminal/executing local work is immutable:
                # a stale or hostile pull (even a hash
                # mismatch) must not resurrect or overwrite it.
                continue
            remote_hash = remote.get("payload_hash", "")
            local_hash = payload_hash(local.goal, local.kind,
                                      local.payload)
            if not isinstance(remote_hash, str) or not remote_hash \
                    or remote_hash not in (
                    local_hash, _legacy_payload_hash(
                        local.goal, local.kind, local.payload)):
                if self.queue._set(
                        key, _expected=("queued_local",
                                        "queued_cloud",
                                        "prepared", "ready_gui"),
                        status="conflict"):
                    conflicts += 1
                continue
            if expires is not None and float(expires) \
                    < self.queue._now():
                self.queue._set(
                    key, _expected=("queued_local", "queued_cloud",
                                    "prepared", "ready_gui"),
                    status="expired")
                continue
            if version < local.version:
                continue  # stale pull must not regress state
            new_status = remote.get("status", local.status)
            if new_status == "done" and local.kind == "gui":
                # cloud must never claim GUI done; treat as prepared
                new_status = "ready_gui"
            # The cloud may prepare/ready/fail/expire work; it
            # may never claim local execution, and done is only
            # for cloud-completable kinds.
            allowed = {"queued_cloud", "prepared", "ready_gui",
                       "expired", "conflict", "failed"}
            if local.kind in CLOUD_COMPLETABLE:
                allowed.add("done")
            if new_status in allowed:
                # Equal-version stale pulls must not regress a
                # task (prepared -> queued_cloud) or erase a
                # prepared result with an empty one.
                rank = {"queued_cloud": 0, "prepared": 1,
                        "ready_gui": 2, "done": 3, "failed": 3,
                        "expired": 3, "conflict": 3}
                if version == local.version and rank.get(
                        new_status, 0) < rank.get(local.status, 0):
                    continue
                prepared = _bounded_result(
                    remote.get("prepared_result", ""))
                if not prepared and local.prepared_result:
                    prepared = local.prepared_result
                if self.queue._set(
                        key, _expected=("queued_local",
                                        "queued_cloud",
                                        "prepared", "ready_gui"),
                        status=new_status,
                        prepared_result=prepared,
                        version=max(local.version, version)):
                    pulled += 1
            elif new_status != local.status:
                conflicts += 1
        self.queue.expire_due()
        out = {"status": "ok", "pushed": pushed, "pulled": pulled,
               "conflicts": conflicts}
        if acked:
            out["acked"] = acked
        if ack_error:
            out["ack_error"] = ack_error
        return out
