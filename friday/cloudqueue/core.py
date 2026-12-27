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
        if abs(value) > 10 ** 18:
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
    norm_goal = " ".join(goal.split()).casefold().rstrip(".!?")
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
            "duplicate": self.duplicate is True}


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
        self.dir.mkdir(parents=True, exist_ok=True)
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
            if "claimed_at" not in cols:
                conn.execute(
                    "ALTER TABLE tasks ADD COLUMN claimed_at REAL")
            conn.execute("SELECT count(*) FROM tasks").fetchone()
            conn.commit()

        conn, self.quarantined, self.db_path = open_resilient(
            self.db_path, init)
        return conn

    def close(self) -> None:
        with self._lock:
            self._conn.close()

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
        if not isinstance(key, str) or len(key) > 128 \
                or not key.strip() or any(
                    ord(c) < 32 or ord(c) == 127
                    or 0xD800 <= ord(c) <= 0xDFFF for c in key):
            raise QueueError("bad idempotency key")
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
            version=max(1, _int(row[8], 1)),
            prepared_result=redact(row[9])[:8000]
            if isinstance(row[9], str) else "",
            result=redact(row[10])[:8000]
            if isinstance(row[10], str) else "",
            attempts=max(0, _int(row[11], 0)))

    _COLS = ("key,goal,kind,payload,payload_hash,status,created_at,"
             "expires_at,version,prepared_result,result,attempts")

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
        is bounded; active work is never pruned)."""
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
        if commit:
            self._conn.commit()
        return cur.rowcount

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
                 "claimed_at", "expires_at"}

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
            # Executing lease: reclaim after 15 min (crash/approval
            # strand), expire after TTL.
            # typeof guards: a text/NULL expiry compares greater
            # than every number in SQLite and would be immortal;
            # a future claimed_at would never reclaim its lease.
            self._conn.execute(
                "UPDATE tasks SET status='ready_gui', claim_token='' "
                "WHERE status='executing' AND (claimed_at IS NULL "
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
        with self._lock:
            row = self._conn.execute(
                "SELECT claim_token FROM tasks WHERE key=?",
                (key,)).fetchone()
        if not row or not isinstance(claim_token, str) \
                or row[0] != claim_token:
            # A stale executor whose lease was reclaimed must
            # not complete/fail the new execution.
            raise QueueError("stale claim token")

    def complete(self, key: str, result: str,
                 claim_token: Optional[str] = None) -> QueueTask:
        if not isinstance(key, str):
            raise QueueError("no such task")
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
        if not self._set(
                key, _expected=("executing", "ready_gui",
                                "prepared", "queued_cloud"),
                _expected_token=claim_token,
                status="done", result=_bounded_result(result)):
            task = self.get(key)
            if task is not None and task.status == "done":
                task.duplicate = True
                return task
            raise QueueError(
                "task state changed before completion")
        return self.get(key)

    def fail(self, key: str, detail: str,
             claim_token: Optional[str] = None) -> QueueTask:
        if not isinstance(key, str):
            raise QueueError("no such task")
        self._check_claim_token(key, claim_token)
        task = self.get(key)
        if task is None:
            raise QueueError("no such task")
        if task.status in TERMINAL_STATUSES:
            task.duplicate = True  # terminal state is immutable
            return task
        if not self._set(
                key, _expected=tuple(
                    s for s in STATUSES
                    if s not in TERMINAL_STATUSES),
                _expected_token=claim_token,
                status="failed", result=_bounded_result(detail)):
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

    def sync(self) -> dict:
        if self.enabled is not True:
            return {"status": "disabled", "pushed": 0, "pulled": 0,
                    "detail": "cloud queue toggle is off"}
        self.queue.expire_due()
        pushed = pulled = conflicts = 0
        # push local -> cloud (idempotent on the Worker)
        for task in self.queue.list("queued_local"):
            try:
                status, resp = self._call("POST", "/v1/tasks", {
                    "idempotency_key": task.idempotency_key,
                    "goal": task.goal, "kind": task.kind,
                    "payload": task.payload,
                    "payload_hash": payload_hash(
                        task.goal, task.kind, task.payload),
                    "expires_at": task.expires_at,
                    "version": task.version})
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
            if not isinstance(key, str) or not key \
                    or len(key) > 128 or any(
                        ord(c) < 32 or ord(c) == 127 for c in key):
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
        return {"status": "ok", "pushed": pushed, "pulled": pulled,
                "conflicts": conflicts}
