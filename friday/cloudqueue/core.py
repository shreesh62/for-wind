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

MAX_PAYLOAD_BYTES = 64 * 1024          # D1 row / Worker body sanity
MAX_TTL_SECONDS = 30 * 86400
KINDS = ("prepare", "research", "gui")
# kinds the cloud may finish by itself; gui is prepare-only there
CLOUD_COMPLETABLE = ("prepare", "research")
STATUSES = ("queued_local", "queued_cloud", "prepared", "ready_gui",
            "executing", "done", "expired", "conflict", "failed")


class QueueError(ValueError):
    pass


class ConflictError(QueueError):
    """Same idempotency key, different payload."""


def payload_hash(goal: str, kind: str, payload: dict) -> str:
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

    def to_dict(self) -> dict:
        return {"idempotency_key": self.idempotency_key,
                "goal": self.goal, "kind": self.kind,
                "payload": self.payload, "status": self.status,
                "created_at": self.created_at,
                "expires_at": self.expires_at, "version": self.version,
                "prepared_result": self.prepared_result,
                "result": self.result, "attempts": self.attempts,
                "duplicate": self.duplicate}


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
        try:
            conn = sqlite3.connect(str(self.db_path),
                                   check_same_thread=False)
            conn.execute("PRAGMA journal_mode=WAL")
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
            return conn
        except sqlite3.DatabaseError:
            stamp = int(self.clock())
            bad = self.db_path.with_name(
                f"cloud-queue.corrupt-{stamp}.db")
            try:
                self.db_path.replace(bad)
                self.quarantined = str(bad)
            except OSError:
                self.quarantined = "unmovable"
            conn = sqlite3.connect(str(self.db_path),
                                   check_same_thread=False)
            conn.execute(
                "CREATE TABLE IF NOT EXISTS tasks ("
                "key TEXT PRIMARY KEY, goal TEXT, kind TEXT, "
                "payload TEXT, payload_hash TEXT, status TEXT, "
                "created_at REAL, expires_at REAL, version INTEGER, "
                "prepared_result TEXT DEFAULT '', "
                "result TEXT DEFAULT '', attempts INTEGER DEFAULT 0, "
                "claim_token TEXT DEFAULT '', claimed_at REAL)")
            conn.commit()
            return conn

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # -- enqueue ------------------------------------------------------
    def enqueue(self, goal: str, *, kind: str = "gui",
                payload: Optional[dict] = None,
                idempotency_key: Optional[str] = None,
                ttl_seconds: float = 7 * 86400) -> QueueTask:
        goal = (goal or "").strip()
        if not goal:
            raise QueueError("goal is empty")
        if kind not in KINDS:
            raise QueueError(f"unknown kind: {kind}")
        payload = payload or {}
        if not isinstance(payload, dict):
            raise QueueError("payload must be an object")
        from friday.secrets_text import contains_secret, payload_has_secret
        if contains_secret(goal) or payload_has_secret(payload):
            raise QueueError(
                "secret values are never queued/synced; queue a "
                "task description without credentials")
        try:
            body = json.dumps(payload, ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            raise QueueError(f"payload not JSON-serializable: {exc}")
        if len(body.encode("utf-8")) + len(goal.encode("utf-8")) \
                > MAX_PAYLOAD_BYTES:
            raise QueueError(
                f"payload too large (>{MAX_PAYLOAD_BYTES} bytes); "
                "store big data locally and queue a reference")
        if ttl_seconds <= 0 or ttl_seconds > MAX_TTL_SECONDS:
            raise QueueError("ttl out of range (1s .. 30d)")
        key = idempotency_key or uuid.uuid4().hex
        if len(key) > 128 or not key.strip():
            raise QueueError("bad idempotency key")
        now = self.clock()
        ph = payload_hash(goal, kind, payload)
        with self._lock:
            row = self._conn.execute(
                "SELECT payload_hash FROM tasks WHERE key=?",
                (key,)).fetchone()
            if row:
                if row[0] != ph:
                    raise ConflictError(
                        "idempotency key already used with a "
                        "different payload")
                task = self._get_locked(key)
                task.duplicate = True
                return task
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
        return QueueTask(
            idempotency_key=row[0], goal=row[1], kind=row[2],
            payload=json.loads(row[3] or "{}"), status=row[5],
            created_at=row[6], expires_at=row[7], version=row[8],
            prepared_result=row[9] or "", result=row[10] or "",
            attempts=row[11] or 0)

    _COLS = ("key,goal,kind,payload,payload_hash,status,created_at,"
             "expires_at,version,prepared_result,result,attempts")

    def _get_locked(self, key: str) -> Optional[QueueTask]:
        row = self._conn.execute(
            f"SELECT {self._COLS} FROM tasks WHERE key=?",
            (key,)).fetchone()
        return self._row_task(row) if row else None

    def get(self, key: str) -> Optional[QueueTask]:
        with self._lock:
            return self._get_locked(key)

    def list(self, status: Optional[str] = None) -> List[QueueTask]:
        with self._lock:
            if status:
                rows = self._conn.execute(
                    f"SELECT {self._COLS} FROM tasks WHERE status=? "
                    "ORDER BY created_at", (status,)).fetchall()
            else:
                rows = self._conn.execute(
                    f"SELECT {self._COLS} FROM tasks "
                    "ORDER BY created_at").fetchall()
            return [self._row_task(r) for r in rows]

    def _set(self, key: str, **fields: Any) -> None:
        cols = ", ".join(f"{k}=?" for k in fields)
        with self._lock:
            self._conn.execute(
                f"UPDATE tasks SET {cols} WHERE key=?",
                (*fields.values(), key))
            self._conn.commit()

    def expire_due(self) -> int:
        now = self.clock()
        with self._lock:
            # Executing lease: reclaim after 15 min (crash/approval
            # strand), expire after TTL.
            self._conn.execute(
                "UPDATE tasks SET status='ready_gui', claim_token='' "
                "WHERE status='executing' AND claimed_at IS NOT NULL "
                "AND claimed_at<? AND expires_at>=?",
                (now - 900, now))
            cur = self._conn.execute(
                "UPDATE tasks SET status='expired' WHERE expires_at<? "
                "AND status IN ('queued_local','queued_cloud',"
                "'prepared','ready_gui','executing')", (now,))
            self._conn.commit()
            return cur.rowcount

    def status_view(self) -> dict:
        self.expire_due()
        counts: Dict[str, int] = {}
        for task in self.list():
            counts[task.status] = counts.get(task.status, 0) + 1
        return {"counts": counts,
                "tasks": [t.to_dict() for t in self.list()][-50:],
                "quarantined_db": self.quarantined}

    # -- wake execution (desktop GUI, exactly once) -------------------
    def claim_ready_gui(self, *, allow_local: bool = True) -> List[QueueTask]:
        """Claim prepared GUI tasks for desktop execution. Claiming
        is atomic; a second claim returns nothing for the same task,
        so a wake-sync replay cannot double-execute."""
        self.expire_due()
        claimed = []
        with self._lock:
            rows = self._conn.execute(
                f"SELECT {self._COLS} FROM tasks WHERE status IN "
                + ("('ready_gui','prepared','queued_local',"
                   "'queued_cloud')" if allow_local else
                   "('ready_gui','prepared','queued_cloud')")
                + " AND kind='gui' ORDER BY created_at").fetchall()
            for row in rows:
                token = uuid.uuid4().hex
                cur = self._conn.execute(
                    "UPDATE tasks SET status='executing', claimed_at=?, "
                    "claim_token=? WHERE key=? AND status=?",
                    (self.clock(), token, row[0], row[5]))
                if cur.rowcount == 1:
                    self._conn.commit()
                    claimed.append(self._get_locked(row[0]))
            return claimed

    def complete(self, key: str, result: str) -> QueueTask:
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
        self._set(key, status="done", result=str(result)[:8000])
        return self.get(key)

    def fail(self, key: str, detail: str) -> QueueTask:
        task = self.get(key)
        if task is None:
            raise QueueError("no such task")
        if task.status in ("done", "expired", "failed"):
            task.duplicate = True  # terminal state is immutable
            return task
        self._set(key, status="failed", result=str(detail)[:8000])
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
        ts = str(int(self.clock()))
        nonce = _secrets.token_hex(16)
        canonical = "\n".join([method.upper(), path, ts, nonce,
                               hashlib.sha256(body).hexdigest()])
        secret = self._secret_provider()
        if not secret:
            raise QueueError("queue secret not configured")
        sig = hmac.new(secret.encode(), canonical.encode(),
                       hashlib.sha256).hexdigest()
        return {"X-Jarvis-Device": self.device_id,
                "X-Jarvis-Timestamp": ts, "X-Jarvis-Nonce": nonce,
                "X-Jarvis-Signature": sig}


def verify_signature(secret: str, method: str, path: str, body: bytes,
                     headers: Dict[str, str], *,
                     now: float, window_seconds: float = 300,
                     seen_nonces: Optional[set] = None) -> bool:
    """Mirror of the Worker check, for tests and any local receiver.
    Rejects stale timestamps and nonce replay."""
    try:
        ts = int(headers["X-Jarvis-Timestamp"])
        nonce = headers["X-Jarvis-Nonce"]
        sig = headers["X-Jarvis-Signature"]
    except (KeyError, ValueError, TypeError):
        return False
    if abs(now - ts) > window_seconds or not nonce:
        return False
    if seen_nonces is not None:
        if nonce in seen_nonces:
            return False
    canonical = "\n".join([method.upper(), path, str(ts), nonce,
                           hashlib.sha256(body).hexdigest()])
    expect = hmac.new(secret.encode(), canonical.encode(),
                      hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expect, sig):
        return False
    if seen_nonces is not None:
        seen_nonces.add(nonce)
    return True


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
        if not self.enabled:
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
                        "detail": f"offline, kept locally: {exc}"}
            if status == 409:
                self.queue._set(task.idempotency_key, status="conflict")
                conflicts += 1
            elif status in (200, 201):
                self.queue._set(task.idempotency_key,
                                status="queued_cloud")
                pushed += 1
            else:
                self.queue._set(task.idempotency_key,
                                attempts=task.attempts + 1)
                if status in (429, 500, 502, 503):
                    return {"status": "backoff", "pushed": pushed,
                            "pulled": pulled,
                            "detail": f"cloud {status}; backing off, "
                                      "remaining tasks kept local"}
        # pull cloud state (prepared research / ready GUI)
        try:
            status, resp = self._call(
                "GET", f"/v1/tasks?device={self.signer.device_id}", {})
        except Exception as exc:
            return {"status": "offline", "pushed": pushed, "pulled": 0,
                    "detail": f"pull offline: {exc}"}
        if status != 200:
            return {"status": "error", "pushed": pushed, "pulled": 0,
                    "detail": f"cloud returned {status}"}
        if not isinstance(resp, dict) or not isinstance(
                resp.get("tasks", []), list):
            return {"status": "error", "pushed": pushed, "pulled": 0,
                    "detail": "malformed cloud response; local "
                              "state untouched"}
        for remote in resp.get("tasks", []):
            if not isinstance(remote, dict):
                conflicts += 1
                continue
            key = remote.get("idempotency_key", "")
            local = self.queue.get(key)
            if local is None:
                # task created while laptop off (e.g. from phone):
                # adopt it locally, GUI still executes here on wake
                try:
                    adopted = self.queue.enqueue(
                        remote.get("goal", ""), kind=remote.get(
                            "kind", "gui"),
                        payload=remote.get("payload") or {},
                        idempotency_key=key,
                        ttl_seconds=min(
                            MAX_TTL_SECONDS, max(
                                60.0, float(remote.get(
                                    "expires_at", 0))
                                - self.queue.clock())))
                except (QueueError, ValueError, TypeError):
                    conflicts += 1
                    continue
                local = adopted
            remote_hash = remote.get("payload_hash", "")
            local_hash = payload_hash(local.goal, local.kind,
                                      local.payload)
            if remote_hash and remote_hash != local_hash:
                self.queue._set(key, status="conflict")
                conflicts += 1
                continue
            if local.status in ("done", "executing", "expired",
                                "conflict", "failed"):
                continue                 # never resurrect finished work
            if float(remote.get("expires_at", local.expires_at)) \
                    < self.queue.clock():
                self.queue._set(key, status="expired")
                continue
            if int(remote.get("version", 1) or 1) < local.version:
                continue  # stale pull must not regress state
            new_status = remote.get("status", local.status)
            if new_status == "done" and local.kind == "gui":
                # cloud must never claim GUI done; treat as prepared
                new_status = "ready_gui"
            if new_status in STATUSES and new_status != "queued_local":
                self.queue._set(
                    key, status=new_status,
                    prepared_result=str(
                        remote.get("prepared_result", ""))[:8000],
                    version=max(local.version,
                                int(remote.get("version", 1))))
                pulled += 1
        self.queue.expire_due()
        return {"status": "ok", "pushed": pushed, "pulled": pulled,
                "conflicts": conflicts}
