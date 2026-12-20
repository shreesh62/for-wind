"""Scheduler + watchers: proactive work through the same operator.

Jobs live in the profile folder (SQLite). One-time, recurring
interval, daily-at-time, and file-change watcher jobs. Missed jobs
(laptop was off/asleep) catch up once or skip, per job policy --
never burst-fire ten missed runs at wake.

Every run goes through the same nine toggles and gateway as a
command typed by the user: proactive_scheduled governs whether
JARVIS may act unprompted at all, and the job's own toggle governs
the capability. Notifications land in the panel/orb inbox; no
third-party app is required to hear about finished work.
"""

from __future__ import annotations

import hashlib
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from friday.profile.autonomy import ProfileGate
from friday.profile.model import TOGGLES

JOB_KINDS = ("once", "interval", "daily", "weekly", "watch_file")
MISSED_POLICIES = ("run_once", "skip")


@dataclass
class Job:
    goal: str
    toggle: str = "browser"
    kind: str = "once"
    run_at: Optional[float] = None        # once: epoch
    interval_seconds: Optional[int] = None
    daily_time: str = ""                  # daily: "HH:MM" local
    watch_path: str = ""                  # watch_file: path to watch
    missed_policy: str = "run_once"
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    next_run: Optional[float] = None
    last_run: Optional[float] = None
    last_status: str = ""
    status: str = "active"                # active|cancelled|done
    watch_state: str = ""                 # last seen file fingerprint
    created_at: float = field(default_factory=time.time)
    weekday: Optional[int] = None       # weekly: 0=Mon
    retry_count: int = 0
    retry_after: Optional[float] = None

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in (
            "id", "goal", "toggle", "kind", "run_at", "interval_seconds",
            "daily_time", "watch_path", "missed_policy", "next_run", "weekday",
            "last_run", "last_status", "status", "created_at")}


def _tz(tz_name):
    if not tz_name:
        return None
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(str(tz_name))
    except Exception:
        return None


def _next_daily(daily_time: str, now: float, tz_name=None) -> float:
    parts = str(daily_time).split(":")
    if len(parts) != 2:
        raise ValueError("daily_time must be HH:MM")
    try:
        hour, minute = int(parts[0]), int(parts[1])
    except ValueError:
        raise ValueError("daily_time must be HH:MM")
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError("daily_time must be HH:MM within a day")
    dt = datetime.fromtimestamp(now, _tz(tz_name)).replace(
        hour=hour, minute=minute, second=0, microsecond=0)
    if dt.timestamp() <= now:
        dt += timedelta(days=1)
    return dt.timestamp()


def _next_weekly(weekday: int, daily_time: str, now: float,
                 tz_name=None) -> float:
    if not (0 <= int(weekday) <= 6):
        raise ValueError("weekday must be 0-6")
    base = _next_daily(daily_time, now, tz_name)
    dt = datetime.fromtimestamp(base, _tz(tz_name))
    delta = (int(weekday) - dt.weekday()) % 7
    cand = dt + timedelta(days=delta)
    if cand.timestamp() <= now:
        cand += timedelta(days=7)
    return cand.timestamp()


def _fingerprint(path: str) -> str:
    p = Path(path)
    try:
        stat = p.stat()
        head = p.read_bytes()[:65536] if p.is_file() else b""
    except OSError:
        return "missing"
    digest = hashlib.sha256(head).hexdigest()[:16]
    return f"{stat.st_mtime:.0f}:{stat.st_size}:{digest}"


class Scheduler:
    def __init__(self, profile_dir: Path, gate: ProfileGate, *,
                 runner: Optional[Callable[[Job], Dict[str, Any]]] = None,
                 notify: Optional[Callable[[str, str], None]] = None,
                 clock: Callable[[], float] = time.time,
                 missed_grace_seconds: float = 900) -> None:
        self.path = Path(profile_dir) / "brain.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.gate = gate
        self.runner = runner
        self.notify = notify or (lambda title, body: None)
        self.clock = clock
        self.missed_grace = missed_grace_seconds
        self.timezone_name = None  # set from profile by engine
        self._lock = threading.RLock()
        self._run_lock = threading.Lock()
        from friday.sqlite_guard import quarantine_if_corrupt
        self.quarantined = quarantine_if_corrupt(self.path)
        self._conn = sqlite3.connect(str(self.path),
                                     check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, goal TEXT, toggle TEXT, kind TEXT,
                run_at REAL, interval_seconds INTEGER, daily_time TEXT,
                watch_path TEXT, missed_policy TEXT, next_run REAL,
                last_run REAL, last_status TEXT, status TEXT,
                watch_state TEXT, created_at REAL);
            CREATE TABLE IF NOT EXISTS notifications (
                id TEXT PRIMARY KEY, ts REAL, title TEXT, body TEXT,
                read INTEGER DEFAULT 0);
            """)
        cols = {r[1] for r in self._conn.execute(
            "PRAGMA table_info(jobs)")}
        for col, decl in (("weekday","INTEGER"),
                          ("retry_count","INTEGER DEFAULT 0"),
                          ("retry_after","REAL"),
                          ("claim_token","TEXT"),
                          ("claim_until","REAL")):
            if col not in cols:
                self._conn.execute(
                    f"ALTER TABLE jobs ADD COLUMN {col} {decl}")
        self._conn.commit()

    # -- CRUD ---------------------------------------------------------------
    def create(self, job: Job) -> Job:
        if not (job.goal or "").strip():
            raise ValueError("job goal must not be empty")
        if job.toggle not in TOGGLES:
            raise ValueError(f"unknown toggle: {job.toggle}")
        if job.kind not in JOB_KINDS:
            raise ValueError(f"unknown job kind: {job.kind}")
        if job.missed_policy not in MISSED_POLICIES:
            raise ValueError(f"unknown missed policy: {job.missed_policy}")
        now = self.clock()
        if job.kind == "once":
            if job.run_at is None:
                raise ValueError("once job needs run_at")
            job.next_run = job.run_at
        elif job.kind == "interval":
            if not job.interval_seconds or job.interval_seconds < 60:
                raise ValueError("interval job needs interval_seconds>=60")
            job.next_run = job.run_at or (now + job.interval_seconds)
        elif job.kind == "daily":
            if not job.daily_time:
                raise ValueError("daily job needs daily_time HH:MM")
            job.next_run = _next_daily(job.daily_time, now, self.timezone_name)
        elif job.kind == "weekly":
            if job.weekday is None or not job.daily_time:
                raise ValueError("weekly job needs weekday + daily_time")
            job.next_run = _next_weekly(job.weekday, job.daily_time, now,
                             self.timezone_name)
        elif job.kind == "watch_file":
            if not job.watch_path:
                raise ValueError("watch_file job needs watch_path")
            job.watch_state = _fingerprint(job.watch_path)
            job.next_run = None
        # Dedupe identical active jobs (A-H4 duplicate schedule).
        with self._lock:
            return self._create_locked(job)

    def _create_locked(self, job: Job) -> Job:
        for existing in self.list():
            if (existing.goal.strip().lower() ==
                    job.goal.strip().lower()
                    and existing.kind == job.kind
                    and existing.next_run == job.next_run
                    and existing.daily_time == job.daily_time
                    and existing.weekday == job.weekday
                    and existing.interval_seconds ==
                    job.interval_seconds):
                existing.duplicate = True  # type: ignore[attr-defined]
                return existing
        with self._lock:
            self._conn.execute(
                "INSERT INTO jobs (id,goal,toggle,kind,run_at,"
                "interval_seconds,daily_time,watch_path,missed_policy,"
                "next_run,last_run,last_status,status,watch_state,"
                "created_at,weekday,retry_count,retry_after) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (job.id, job.goal, job.toggle, job.kind, job.run_at,
                 job.interval_seconds, job.daily_time, job.watch_path,
                 job.missed_policy, job.next_run, job.last_run,
                 job.last_status, job.status, job.watch_state,
                 job.created_at, job.weekday, 0, None))
            self._conn.commit()
        return job

    def update(self, job_id: str, **fields) -> Optional[Job]:
        """Edit an active job in place (goal/time/kind/toggle)."""
        job = self.get(job_id)
        if job is None or job.status != "active":
            return None
        for key in ("goal","toggle","kind","run_at",
                    "interval_seconds","daily_time","weekday",
                    "missed_policy","watch_path"):
            if key in fields and fields[key] is not None:
                setattr(job, key, fields[key])
        if not (job.goal or "").strip():
            raise ValueError("job goal must not be empty")
        if job.toggle not in TOGGLES:
            raise ValueError(f"unknown toggle: {job.toggle}")
        if job.kind not in JOB_KINDS:
            raise ValueError(f"unknown job kind: {job.kind}")
        if job.missed_policy not in MISSED_POLICIES:
            raise ValueError(f"unknown missed policy: {job.missed_policy}")
        now = self.clock()
        if job.kind == "watch_file":
            if not job.watch_path:
                raise ValueError("watch_file job needs watch_path")
            job.watch_state = _fingerprint(job.watch_path)
            job.next_run = None
        elif job.kind == "once":
            if job.run_at is None:
                raise ValueError("once job needs run_at")
            job.next_run = job.run_at
        elif job.kind == "daily":
            job.next_run = _next_daily(job.daily_time, now, self.timezone_name)
        elif job.kind == "weekly":
            if job.weekday is None or not job.daily_time:
                raise ValueError("weekly job needs weekday + daily_time")
            job.next_run = _next_weekly(job.weekday, job.daily_time, now,
                             self.timezone_name)
        elif job.kind == "interval":
            if not job.interval_seconds or job.interval_seconds < 60:
                raise ValueError("interval_seconds>=60")
            job.next_run = job.run_at or (now + job.interval_seconds)
        job.retry_count, job.retry_after = 0, None
        with self._lock:
            self._conn.execute(
                "UPDATE jobs SET goal=?,toggle=?,kind=?,run_at=?,"
                "interval_seconds=?,daily_time=?,watch_path=?,"
                "missed_policy=?,next_run=?,weekday=?,watch_state=?,"
                "retry_count=0,"
                "retry_after=NULL WHERE id=?",
                (job.goal, job.toggle, job.kind, job.run_at,
                 job.interval_seconds, job.daily_time, job.watch_path,
                 job.missed_policy, job.next_run, job.weekday,
                 job.watch_state, job.id))
            self._conn.commit()
        return job

    def _row_job(self, row: sqlite3.Row) -> Job:
        return Job(goal=row["goal"], toggle=row["toggle"],
                   kind=row["kind"], run_at=row["run_at"],
                   interval_seconds=row["interval_seconds"],
                   daily_time=row["daily_time"] or "",
                   watch_path=row["watch_path"] or "",
                   missed_policy=row["missed_policy"], id=row["id"],
                   next_run=row["next_run"], last_run=row["last_run"],
                   last_status=row["last_status"] or "",
                   status=row["status"],
                   watch_state=row["watch_state"] or "",
                   created_at=row["created_at"],
                   weekday=(row["weekday"] if "weekday" in row.keys()
                            else None),
                   retry_count=(row["retry_count"] or 0
                                if "retry_count" in row.keys() else 0),
                   retry_after=(row["retry_after"]
                                if "retry_after" in row.keys()
                                else None))

    def list(self, *, include_done: bool = False) -> List[Job]:
        sql = "SELECT * FROM jobs"
        if not include_done:
            sql += " WHERE status='active'"
        sql += " ORDER BY COALESCE(next_run, created_at)"
        return [self._row_job(r) for r in self._conn.execute(sql)]

    def get(self, job_id: str) -> Optional[Job]:
        row = self._conn.execute(
            "SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return self._row_job(row) if row else None

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE jobs SET status='cancelled'"
                " WHERE id=? AND status='active'", (job_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def _save(self, job: Job) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE jobs SET next_run=?, last_run=?, last_status=?,"
                " status=?, watch_state=?, retry_count=?,"
                " retry_after=?, claim_token=NULL, claim_until=NULL"
                " WHERE id=?",
                (job.next_run, job.last_run, job.last_status,
                 job.status, job.watch_state, job.retry_count,
                 job.retry_after, job.id))
            self._conn.commit()

    def _claim(self, job: Job, now: float,
               lease_s: float = 1800.0) -> bool:
        """Atomic cross-process claim: the in-process run lock
        cannot stop a second JARVIS process (panel + daemon, or
        a stale instance) firing the same due job. Exactly-once
        for external side effects is impossible in general; the
        lease makes double-fire require a crash mid-run plus
        lease expiry, and that state is visible in the row."""
        token = uuid.uuid4().hex
        with self._lock:
            cur = self._conn.execute(
                "UPDATE jobs SET claim_token=?, claim_until=?"
                " WHERE id=? AND status='active'"
                " AND (claim_until IS NULL OR claim_until<?)",
                (token, now + lease_s, job.id, now))
            self._conn.commit()
            return cur.rowcount > 0

    # -- notifications --------------------------------------------------------
    def add_notification(self, title: str, body: str = "") -> str:
        ref = uuid.uuid4().hex[:12]
        with self._lock:
            self._conn.execute(
                "INSERT INTO notifications VALUES(?,?,?,?,0)",
                (ref, self.clock(), title, body))
            self._conn.commit()
        self.notify(title, body)
        return ref

    def notifications(self, *, unread_only: bool = False) -> List[dict]:
        sql = "SELECT * FROM notifications"
        if unread_only:
            sql += " WHERE read=0"
        sql += " ORDER BY ts DESC LIMIT 50"
        return [{"id": r["id"], "ts": r["ts"], "title": r["title"],
                 "body": r["body"], "read": bool(r["read"])}
                for r in self._conn.execute(sql)]

    def mark_read(self, ref: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE notifications SET read=1 WHERE id=?", (ref,))
            self._conn.commit()
            return cur.rowcount > 0

    # -- running ---------------------------------------------------------------
    def due(self, now: Optional[float] = None) -> List[Job]:
        now = self.clock() if now is None else now
        return [j for j in self.list()
                if j.kind != "watch_file" and j.next_run is not None
                and j.next_run <= now]

    def run_due(self, now: Optional[float] = None) -> List[dict]:
        """Run everything due (incl. file watchers). Returns results.

        Governance: proactive_scheduled toggle first (may JARVIS act
        unprompted at all?), then the job's own toggle. Denied or
        approval-needed jobs are reported + notified, never forced.
        """
        now = self.clock() if now is None else now
        if not self._run_lock.acquire(blocking=False):
            return []  # another tick is running: never double-fire
        try:
            return self._run_due_locked(now)
        finally:
            self._run_lock.release()

    def _run_due_locked(self, now: float) -> List[dict]:
        results: List[dict] = []
        for job in self.list():
            trigger = ""
            if job.kind == "watch_file":
                if job.retry_after and job.retry_after > now:
                    continue  # backoff applies to watchers too
                current = _fingerprint(job.watch_path)
                if current != job.watch_state:
                    trigger = "file changed"
                    # State is consumed only after a successful run
                    # (see _run_one); denial must retry next poll.
                    job._pending_watch_state = current  # type: ignore[attr-defined]
                else:
                    continue
            elif job.next_run is None or job.next_run > now:
                continue
            elif job.retry_after and job.retry_after > now:
                continue  # backoff: queued job must not refire/spam
            else:
                trigger = "due"
                missed = now - job.next_run > self.missed_grace
                if missed and job.missed_policy == "skip":
                    self._advance(job, now, "skipped (missed)")
                    results.append({"job": job.id, "goal": job.goal,
                                    "status": "skipped_missed"})
                    continue
            if not self._claim(job, now):
                results.append({"job": job.id, "goal": job.goal,
                                "status": "claimed_elsewhere"})
                continue
            results.append(self._run_one(job, now, trigger))
        return results

    def _backoff(self, job: Job, now: float, status: str) -> bool:
        """Exponential backoff; True if first notification warranted."""
        first = job.last_status != status or job.retry_count == 0
        job.retry_count += 1
        delay = min(3600, 60 * (2 ** min(job.retry_count - 1, 6)))
        job.retry_after = now + delay
        return first

    def _run_one(self, job: Job, now: float, trigger: str) -> dict:
        for toggle, action in (
                ("proactive_scheduled", f"scheduled:{job.goal}"),
                (job.toggle, f"operator:{job.goal}")):
            decision = self.gate.check(toggle, action)
            if not decision.allowed:
                status = ("needs_approval" if decision.needs_approval
                          else "denied")
                first = self._backoff(job, now, status)
                if first:
                    try:
                        self.add_notification(
                            f"Scheduled task {status}: {job.goal}",
                            decision.reason)
                    except Exception:
                        pass
                job.last_run = now
                job.last_status = status
                self._save(job)
                return {"job": job.id, "goal": job.goal,
                        "status": status, "detail": decision.reason}
        if self.runner is None:
            first = self._backoff(job, now, "queued")
            job.last_run = now
            job.last_status = "queued"
            self._save(job)
            if first:
                try:
                    self.add_notification(
                        f"Scheduled task queued: {job.goal}",
                        "no operator runtime attached yet")
                except Exception:
                    pass
            return {"job": job.id, "goal": job.goal, "status": "queued",
                    "detail": "no operator runtime attached yet; "
                    "job kept due, not dropped"}
        try:
            outcome = self.runner(job) or {}
            status = str(outcome.get("status", "done"))
            detail = str(outcome.get("detail", ""))
        except Exception as exc:  # job failure is data, not a crash
            status, detail = "error", f"{type(exc).__name__}: {exc}"
        if status in ("queued", "needs_approval", "denied",
                      "killed", "paused", "error"):
            # Killed/paused/error mid-run must not advance the
            # schedule as if done: back off and retry, visibly.
            # Errors give up after 5 attempts (advance as failed,
            # notified) instead of retrying forever.
            if status == "error" and job.retry_count >= 5:
                self._advance(job, now, "error (gave up)")
                try:
                    self.add_notification(
                        f"Scheduled task failed: {job.goal}",
                        detail + " (5 attempts, giving up)")
                except Exception:
                    pass
                return {"job": job.id, "goal": job.goal,
                        "status": "error", "detail": detail,
                        "trigger": trigger, "gave_up": True}
            first = self._backoff(job, now, status)
            job.last_run = now
            job.last_status = status
            self._save(job)
            if first:
                try:
                    self.add_notification(
                        f"Scheduled task {status}: {job.goal}", detail)
                except Exception:
                    pass
            return {"job": job.id, "goal": job.goal, "status": status,
                    "detail": detail, "trigger": trigger}
        pending = getattr(job, "_pending_watch_state", None)
        if pending is not None:
            job.watch_state = pending
        self._advance(job, now, status)
        try:
            self.add_notification(
                f"Scheduled task {status}: {job.goal}", detail)
        except Exception:
            pass  # notification failure must not re-fire the job
        return {"job": job.id, "goal": job.goal, "status": status,
                "detail": detail, "trigger": trigger}

    def _advance(self, job: Job, now: float, status: str) -> None:
        job.last_run = now
        job.last_status = status
        if job.kind == "once":
            job.status = "done"
            job.next_run = None
        elif job.kind == "interval":
            # From now, never burst-fire missed intervals.
            job.next_run = now + (job.interval_seconds or 3600)
        elif job.kind == "daily":
            job.next_run = _next_daily(job.daily_time, now, self.timezone_name)
        elif job.kind == "weekly":
            job.next_run = _next_weekly(job.weekday or 0,
                                        job.daily_time, now,
                                        self.timezone_name)
        job.retry_count, job.retry_after = 0, None
        self._save(job)
