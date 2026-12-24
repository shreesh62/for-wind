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
import logging
import math
import re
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

log = logging.getLogger(__name__)

JOB_KINDS = ("once", "interval", "daily", "weekly",
             "monthly", "watch_file")
MISSED_POLICIES = ("run_once", "skip")

# Plausible epoch window: ancient/negative epochs are data
# errors (a run_at of -5 would fire immediately), and a
# far-future one strands the job silently forever. Slightly
# past times stay valid (missed while asleep, missed_policy).
_EPOCH_MIN = 946684800        # 2000-01-01 UTC
_EPOCH_MAX = 4102444800       # 2100-01-01 UTC
_MAX_INTERVAL = 366 * 86400
_MAX_ACTIVE_JOBS = 1000
_MAX_JOBS_PER_TICK = 50
_DAILY_RE = re.compile(r"^([0-9]{1,2}):([0-9]{1,2})$")



def _canon(value) -> str:
    """Canonical verdict/key spelling: fullwidth, zero-width,
    camelCase and separator variants are one identity."""
    if not isinstance(value, str):
        return ""
    import re as _re
    import unicodedata as _ud
    text = "".join(ch for ch in _ud.normalize("NFKC", value)
                   if _ud.category(ch) != "Cf")
    text = _re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", text)
    return _re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def _claim_ok(value) -> bool:
    return value is True or (isinstance(value, int)
                             and not isinstance(value, bool)
                             and value == 1) or _canon(value) in (
                                 "true", "yes", "on", "1", "ok",
                                 "success", "done", "verified",
                                 "completed", "passed", "finished",
                                 "complete")


def _flag_set(value) -> bool:
    if value is None or value is False:
        return False
    if isinstance(value, int) and not isinstance(value, bool):
        return value != 0
    if isinstance(value, str):
        return _canon(value) not in (
            "", "false", "no", "off", "0", "none", "error_free",
            "no_error", "not_failed", "failure_free")
    return True


_FAILURE_STATUSES = frozenset({
    "failed", "failure", "error", "denied", "killed",
    "cancelled", "canceled", "partial", "incomplete", "unknown",
    "timeout", "timed_out", "refused", "landed_unknown",
    "needs_approval", "queued", "blocked", "paused",
    "human_lane", "waiting", "not_completed", "not_done",
    "pending", "running", "skipped", "unverified",
    "not_started", "in_progress", "needs_choice", "incomplete",
    "needs_choice", "awaiting_approval", "approval_needed"})


def _record_failure(record) -> bool:
    """Explicit failure evidence in a verdict record, under any
    canonical key/status spelling. Benign error_free/error_code=0
    and author/verification_status fields stay clean."""
    if not isinstance(record, dict):
        return True
    for key, value in list(record.items())[:256]:
        name = _canon(key)
        if name in ("error", "errors", "failed", "is_failed", "has_failed",
                    "truncated", "is_truncated", "landed_unknown",
                    "needs_approval", "refusal", "refused",
                    "blocked", "cancelled", "canceled"):
            if _flag_set(value):
                return True
        elif name in ("error_code", "status_code", "http_status",
                      "code"):
            if isinstance(value, bool) or value is None:
                if value is not None:
                    return True
            elif isinstance(value, (int, float)):
                if value not in (0, 200, 201, 202, 204) and not (
                        name == "code" and value == 0):
                    # error_code=0 is benign; a bare code is only
                    # failure evidence when it is an HTTP error.
                    if name != "code" or value >= 400:
                        return True
            elif _canon(value) not in ("", "0", "ok", "success",
                                       "none", "error_free"):
                return True
        elif name == "status":
            if value is not None and not isinstance(value, str):
                if isinstance(value, (int, float)) and not isinstance(
                        value, bool):
                    if value >= 400:
                        return True
                else:
                    return True
            elif _canon(value) in _FAILURE_STATUSES:
                return True
        elif name in ("ok", "success", "done", "verified",
                      "completed", "passed", "finished",
                      "complete", "is_done", "is_complete",
                      "is_success", "succeeded"):
            if not _claim_ok(value):
                return True
        elif name in ("finish_reason", "finishreason"):
            if _canon(value) in ("length", "content_filter",
                                 "error", "max_tokens", "refusal",
                                 "incomplete", "failed"):
                return True
    return False

def _is_finite_number(value) -> bool:
    """math.isfinite that survives huge ints (10**400 raises
    OverflowError in float conversion, crashing the caller)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def _check_epoch(value, name: str) -> float:
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)) \
            or not _is_finite_number(value) \
            or not (_EPOCH_MIN <= float(value) <= _EPOCH_MAX):
        raise ValueError(f"{name} must be a plausible epoch time")
    return float(value)


def _parse_daily_time(daily_time) -> tuple:
    """Strict HH:MM (single digits allowed: "9:5"). Signs,
    spaces and non-ASCII digits are rejected, never guessed."""
    match = _DAILY_RE.fullmatch(daily_time) \
        if isinstance(daily_time, str) else None
    if not match:
        raise ValueError("daily_time must be HH:MM")
    hour, minute = int(match.group(1)), int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError("daily_time must be HH:MM within a day")
    return hour, minute


def _safe_text(value, cap: int) -> str:
    """Bounded, secret-redacted text for results/notifications:
    runner detail and legacy goals must never echo a secret
    value or bloat the inbox with a megabyte payload."""
    if not isinstance(value, str):
        text = "" if value is None else f"[{type(value).__name__}]"
    else:
        text = value
    truncated = len(text) > cap
    from friday.secrets_text import redact
    try:
        # Redact a wider window than shown: truncating first
        # splits a secret and leaks its first half.
        out = redact(text[:20000])[:cap]
        return out + "…[truncated]" if truncated else out
    except Exception:
        return "[redacted]"


def _validate_job_fields(job: "Job") -> None:
    """Shared create/update/runnable validation. NaN/inf times
    are rejected: a NaN next_run never compares due and an inf
    one strands the job forever, both silently. Wrong types
    raise ValueError, never AttributeError/TypeError."""
    if not isinstance(job.goal, str) or not job.goal.strip():
        raise ValueError("job goal must not be empty")
    if len(job.goal) > 2000:
        raise ValueError("job goal too long (>2000 chars)")
    from friday.secrets_text import contains_secret
    if contains_secret(job.goal):
        raise ValueError("job goal contains a secret value; "
                         "secrets are never stored in jobs, "
                         "use the credential broker")
    if not isinstance(job.id, str) or not job.id.strip() \
            or len(job.id) > 64 \
            or any(ord(c) < 32 for c in job.id):
        raise ValueError("job id must be 1-64 printable chars")
    if not isinstance(job.toggle, str) or job.toggle not in TOGGLES:
        raise ValueError(
            f"unknown toggle: {_safe_text(job.toggle, 64)!r}")
    if not isinstance(job.kind, str) or job.kind not in JOB_KINDS:
        raise ValueError(
            f"unknown job kind: {_safe_text(job.kind, 64)!r}")
    if not isinstance(job.missed_policy, str) \
            or job.missed_policy not in MISSED_POLICIES:
        raise ValueError(
            "unknown missed policy: "
            f"{_safe_text(job.missed_policy, 64)!r}")
    if job.status != "active":
        raise ValueError("job status must be active")
    if not isinstance(job.daily_time, str) \
            or len(job.daily_time) > 16:
        raise ValueError("daily_time must be HH:MM")
    if job.daily_time:
        _parse_daily_time(job.daily_time)
    if not isinstance(job.watch_path, str) \
            or len(job.watch_path) > 4096 \
            or "\x00" in job.watch_path:
        raise ValueError("watch_path must be a plausible path")
    if not isinstance(job.watch_state, str) \
            or len(job.watch_state) > 512:
        raise ValueError("watch_state is corrupt")
    if not isinstance(job.last_status, str) \
            or len(job.last_status) > 200:
        raise ValueError("last_status is corrupt")
    for name in ("run_at", "next_run"):
        value = getattr(job, name)
        if value is not None:
            _check_epoch(value, f"job {name}")
    if job.retry_after is not None:
        _check_epoch(job.retry_after, "job retry_after")
    if job.last_run is not None:
        _check_epoch(job.last_run, "job last_run")
    _check_epoch(job.created_at, "job created_at")
    if job.month_day is not None and not (
            isinstance(job.month_day, int)
            and not isinstance(job.month_day, bool)
            and 1 <= job.month_day <= 31):
        raise ValueError("month_day must be 1-31")
    if job.interval_seconds is not None and (
            isinstance(job.interval_seconds, bool)
            or not isinstance(job.interval_seconds, (int, float))
            or not _is_finite_number(job.interval_seconds)
            or not (0 < float(job.interval_seconds)
                    <= _MAX_INTERVAL)):
        raise ValueError(
            "job interval_seconds must be finite and bounded")
    if job.weekday is not None and not (
            isinstance(job.weekday, int)
            and not isinstance(job.weekday, bool)
            and 0 <= job.weekday <= 6):
        raise ValueError("weekday must be 0-6")
    if isinstance(job.retry_count, bool) \
            or not isinstance(job.retry_count, int) \
            or not (0 <= job.retry_count <= 1_000_000):
        raise ValueError("retry_count is corrupt")


def _validate_kind_requirements(job: "Job") -> None:
    """Per-kind required fields, shared by create/update and
    the run path (a corrupt/legacy row must be quarantined,
    never executed or refired every tick)."""
    if job.kind == "once":
        if job.run_at is None:
            raise ValueError("once job needs run_at")
    elif job.kind == "interval":
        if not job.interval_seconds or job.interval_seconds < 60:
            raise ValueError(
                "interval job needs interval_seconds>=60")
    elif job.kind == "daily":
        _parse_daily_time(job.daily_time)
    elif job.kind == "weekly":
        if job.weekday is None:
            raise ValueError("weekly job needs weekday + daily_time")
        _parse_daily_time(job.daily_time)
    elif job.kind == "monthly":
        if job.month_day is None:
            raise ValueError(
                "monthly job needs month_day + daily_time")
        _parse_daily_time(job.daily_time)
    elif job.kind == "watch_file":
        if not job.watch_path:
            raise ValueError("watch_file job needs watch_path")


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
    month_day: Optional[int] = None     # monthly: 1-31
    retry_count: int = 0
    retry_after: Optional[float] = None

    def __repr__(self) -> str:
        return (f"Job(id={_safe_text(self.id, 128)!r}, "
                f"kind={_safe_text(self.kind, 64)!r}, "
                f"status={_safe_text(self.status, 64)!r}, "
                f"goal_len="
                f"{len(self.goal) if isinstance(self.goal, str) else 0})")

    def to_dict(self) -> dict:
        def _epoch(v):
            return float(v) if isinstance(v, (int, float)) \
                and not isinstance(v, bool) \
                and _is_finite_number(v) \
                and 0 <= float(v) <= 4102444800 else None
        return {
            "id": _safe_text(self.id, 128),
            "goal": _safe_text(self.goal, 2000),
            "toggle": _safe_text(self.toggle, 64),
            "kind": _safe_text(self.kind, 64),
            "run_at": _epoch(self.run_at),
            "interval_seconds": self.interval_seconds
            if isinstance(self.interval_seconds, (int, float))
            and not isinstance(self.interval_seconds, bool)
            and _is_finite_number(self.interval_seconds)
            and 0 < float(self.interval_seconds) <= 31536000
            else None,
            "daily_time": _safe_text(self.daily_time, 16),
            "watch_path": _safe_text(self.watch_path, 4096),
            "missed_policy": _safe_text(self.missed_policy, 64),
            "next_run": _epoch(self.next_run),
            "weekday": self.weekday if isinstance(
                self.weekday, int) and not isinstance(
                self.weekday, bool) and 0 <= self.weekday <= 6
            else None,
            "month_day": self.month_day if isinstance(
                self.month_day, int) and not isinstance(
                self.month_day, bool) and 1 <= self.month_day <= 31
            else None,
            "last_run": _epoch(self.last_run),
            "last_status": _safe_text(self.last_status, 200),
            "status": _safe_text(self.status, 64),
            "created_at": _epoch(self.created_at),
        }


def _tz(tz_name):
    if tz_name is None or tz_name == "":
        return None
    if not isinstance(tz_name, str) or len(tz_name) > 128:
        raise ValueError("unknown timezone (corrupt value)")
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(tz_name)
    except Exception as exc:
        # An invalid timezone silently becoming local time
        # would fire a daily job at the wrong hour.
        raise ValueError(
            f"unknown timezone {_safe_text(tz_name, 64)!r} "
            f"({type(exc).__name__})") from exc


def _resolve_wall(dt: datetime) -> float:
    """Epoch for a local wall time. Ambiguous (fall-back) times
    resolve to the first occurrence. Nonexistent (spring-
    forward gap) times resolve to the first valid instant
    after the gap (02:30 -> 03:00), never an hour late at
    03:30 as a naive fold=0 timestamp would give."""
    ts = dt.timestamp()
    if dt.tzinfo is None:
        return ts
    back = datetime.fromtimestamp(ts, dt.tzinfo)
    if back.replace(tzinfo=None) == dt.replace(tzinfo=None):
        return ts
    # Gap: fold=1 uses the post-transition offset, so its
    # timestamp is before the transition; scan forward to the
    # first instant whose wall time reaches the asked time.
    # Bounded: the largest known skip is a full day.
    start = dt.replace(fold=1).timestamp()
    asked = dt.replace(tzinfo=None)
    step = 60.0
    probe = start
    for _ in range(60 * 49):
        probe += step
        if datetime.fromtimestamp(
                probe, dt.tzinfo).replace(tzinfo=None) >= asked:
            # Refine to the exact transition second.
            lo, hi = probe - step, probe
            while hi - lo > 1:
                mid = (lo + hi) / 2
                if datetime.fromtimestamp(
                        mid, dt.tzinfo).replace(
                        tzinfo=None) >= asked:
                    hi = mid
                else:
                    lo = mid
            return hi
    raise ValueError("no valid local time after DST gap")


def _next_daily(daily_time: str, now: float, tz_name=None) -> float:
    hour, minute = _parse_daily_time(daily_time)
    tz = _tz(tz_name)
    now = _check_epoch(now, "now")
    dt = datetime.fromtimestamp(now, tz).replace(
        hour=hour, minute=minute, second=0, microsecond=0)
    ts = _resolve_wall(dt)
    if ts <= now:
        ts = _resolve_wall(dt + timedelta(days=1))
    return ts


def _next_weekly(weekday: int, daily_time: str, now: float,
                 tz_name=None) -> float:
    if isinstance(weekday, bool) \
            or not isinstance(weekday, int) \
            or not (0 <= weekday <= 6):
        raise ValueError("weekday must be 0-6")
    hour, minute = _parse_daily_time(daily_time)
    tz = _tz(tz_name)
    base = _next_daily(daily_time, now, tz_name)
    dt = datetime.fromtimestamp(base, tz)
    delta = (weekday - dt.weekday()) % 7
    # Re-apply the asked wall time: base may have resolved out
    # of a DST gap to 03:00, which must not shift later weeks.
    cand = (dt + timedelta(days=delta)).replace(
        hour=hour, minute=minute, second=0, microsecond=0)
    ts = _resolve_wall(cand)
    if ts <= now:
        ts = _resolve_wall(cand + timedelta(days=7))
    return ts


def _next_monthly(month_day: int, daily_time: str, now: float,
                  tz_name=None) -> float:
    """Next monthly occurrence; day clamps to the month's
    length (31 -> Feb 28/29) and returns to the asked day
    the following month."""
    import calendar as _cal
    if isinstance(month_day, bool) \
            or not isinstance(month_day, int) \
            or not (1 <= month_day <= 31):
        raise ValueError("month_day must be 1-31")
    hour, minute = _parse_daily_time(daily_time)
    tz = _tz(tz_name)
    now = _check_epoch(now, "now")
    base = datetime.fromtimestamp(now, tz)
    year, month = base.year, base.month
    for _ in range(14):
        day = min(month_day, _cal.monthrange(year, month)[1])
        cand = base.replace(year=year, month=month, day=day,
                            hour=hour, minute=minute, second=0,
                            microsecond=0)
        ts = _resolve_wall(cand)
        if ts > now:
            return ts
        month += 1
        if month > 12:
            year, month = year + 1, 1
    raise ValueError("no monthly occurrence found")


def _fingerprint(path: str) -> str:
    try:
        p = Path(path)
        stat = p.stat()
        # Prefix read only: read_bytes()[:n] loads the whole
        # watched file (could be a multi-GB log) to hash 64 KiB.
        from friday.bounded_io import read_prefix
        head = read_prefix(p, 65536)[0] if p.is_file() else b""
    except FileNotFoundError:
        return "missing"
    except (OSError, ValueError) as exc:
        # Unreadable is not missing: conflating them would
        # fire the watcher on a permission error and then
        # again when access returns, with no honest signal.
        return f"unreadable:{type(exc).__name__}"
    digest = hashlib.sha256(head).hexdigest()[:16]
    # mtime_ns + ctime_ns + inode: a same-size tail change
    # past the hashed prefix within one second (or with the
    # mtime restored) still changes ctime, which userland
    # cannot set back. Format change fires each watcher
    # once after upgrade; a missed change is worse.
    return (f"{stat.st_mtime_ns}:{stat.st_ctime_ns}:"
            f"{stat.st_ino}:{stat.st_size}:{digest}")


_WS_RE = re.compile(r"\s+")
_ZERO_WIDTH_RE = re.compile("[\u200b-\u200f\ufeff]")


def _normalise_goal(goal: str) -> str:
    """Duplicate identity for a goal: case, internal spacing
    and trailing punctuation are not different reminders
    ("Remind me" vs "remind  me."). NFKC + casefold +
    zero-width stripping so visually identical goals match."""
    import unicodedata
    text = unicodedata.normalize("NFKC", str(goal or ""))
    text = _ZERO_WIDTH_RE.sub("", text)
    text = _WS_RE.sub(" ", text).strip().casefold()
    return text.strip(" .,;:!?").strip()


def _job_identity(job: "Job") -> tuple:
    daily = ""
    if job.daily_time:
        try:
            _h, _m = str(job.daily_time).split(":")
            daily = f"{int(_h):02d}:{int(_m):02d}"
        except (ValueError, TypeError):
            daily = str(job.daily_time)
    # Interval/watcher phase is not identity: the same goal on
    # the same cadence created a minute later is one reminder.
    return (_normalise_goal(job.goal), job.kind, job.toggle,
            job.missed_policy,
            job.next_run if job.kind == "once" else None,
            daily, job.weekday, job.month_day,
            job.interval_seconds,
            job.watch_path or "")


class Scheduler:
    def __init__(self, profile_dir: Path, gate: ProfileGate, *,
                 runner: Optional[Callable[[Job], Dict[str, Any]]] = None,
                 notify: Optional[Callable[[str, str], None]] = None,
                 clock: Callable[[], float] = time.time,
                 missed_grace_seconds: float = 900,
                 claim_lease_seconds: float = 1800.0) -> None:
        # A NaN grace makes every job "not missed" and a
        # negative one skips everything; validate, don't guess.
        for name, value, lo, hi in (
                ("missed_grace_seconds", missed_grace_seconds,
                 0, 7 * 86400),
                ("claim_lease_seconds", claim_lease_seconds,
                 1, 86400)):
            if isinstance(value, bool) \
                    or not isinstance(value, (int, float)) \
                    or not _is_finite_number(value) \
                    or not (lo <= float(value) <= hi):
                raise ValueError(f"{name} must be {lo}..{hi}")
        if gate is None or not callable(getattr(gate, "check", None)):
            raise ValueError("gate with check() is required")
        for name, fn in (("runner", runner), ("notify", notify),
                         ("clock", clock)):
            if fn is not None and not callable(fn):
                raise ValueError(f"{name} must be callable")
        try:
            self.path = Path(profile_dir) / "brain.db"
        except (TypeError, ValueError) as exc:
            raise ValueError("profile_dir must be a path") from exc
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.gate = gate
        self.runner = runner
        self.notify = notify or (lambda title, body: None)
        self.clock = clock
        self.missed_grace = float(missed_grace_seconds)
        self.claim_lease = float(claim_lease_seconds)
        self._missed_grace_default = self.missed_grace
        self._claim_lease_default = self.claim_lease
        self.timezone_name = None  # set from profile by engine
        self._lock = threading.RLock()
        self._run_lock = threading.Lock()
        from friday.sqlite_guard import quarantine_if_corrupt
        self.quarantined = quarantine_if_corrupt(self.path)
        from friday.sqlite_guard import open_resilient
        def _init(conn):
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(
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
                CREATE INDEX IF NOT EXISTS idx_jobs_status_next
                    ON jobs(status, next_run);
                CREATE INDEX IF NOT EXISTS idx_notifications_read_ts
                    ON notifications(read, ts);
                CREATE INDEX IF NOT EXISTS idx_notifications_ts
                    ON notifications(ts);
                """)
            cols = {r[1] for r in conn.execute(
                "PRAGMA table_info(jobs)")}
            for col, decl in (("weekday","INTEGER"),
                              ("month_day","INTEGER"),
                              ("retry_count","INTEGER DEFAULT 0"),
                              ("retry_after","REAL"),
                              ("claim_token","TEXT"),
                              ("claim_until","REAL")):
                if col not in cols:
                    conn.execute(
                        f"ALTER TABLE jobs ADD COLUMN {col} {decl}")
            conn.commit()
        self._conn, _q, _p = open_resilient(self.path, _init)
        self.quarantined = getattr(self, 'quarantined', None) or _q

    def _now(self, now: Optional[float] = None) -> float:
        """Validated clock read: a NaN/backwards-to-1970 clock
        must fail typed, never read as "nothing due"."""
        return _check_epoch(
            self.clock() if now is None else now, "now")

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    # -- CRUD ---------------------------------------------------------------
    def _lease(self) -> float:
        """Claim lease re-validated at use: a mutated inf/NaN
        lease would brick the claim (or double-fire) forever."""
        value = getattr(self, "claim_lease", None)
        if isinstance(value, bool) \
                or not isinstance(value, (int, float)) \
                or not _is_finite_number(value) \
                or not 1 <= float(value) <= 86400:
            value = getattr(self, "_claim_lease_default", 1800.0)
            self.claim_lease = float(value)
        return float(value)

    def _grace(self) -> float:
        value = getattr(self, "missed_grace", None)
        if isinstance(value, bool) \
                or not isinstance(value, (int, float)) \
                or not _is_finite_number(value) \
                or not 0 <= float(value) <= 7 * 86400:
            value = getattr(self, "_missed_grace_default", 900.0)
            self.missed_grace = float(value)
        return float(value)

    def _schedule_next(self, job: Job, now: float) -> None:
        """Compute next_run/watch_state for create/update."""
        _validate_kind_requirements(job)
        if job.kind == "once":
            job.next_run = job.run_at
        elif job.kind == "interval":
            job.next_run = job.run_at or (now + job.interval_seconds)
            _check_epoch(job.next_run, "job next_run")
        elif job.kind == "daily":
            job.next_run = _next_daily(
                job.daily_time, now, self.timezone_name)
        elif job.kind == "weekly":
            job.next_run = _next_weekly(
                job.weekday, job.daily_time, now,
                self.timezone_name)
        elif job.kind == "monthly":
            job.next_run = _next_monthly(
                job.month_day, job.daily_time, now,
                self.timezone_name)
        elif job.kind == "watch_file":
            job.watch_state = _fingerprint(job.watch_path)
            job.next_run = None

    def create(self, job: Job) -> Job:
        if not isinstance(job, Job):
            raise ValueError("create needs a Job")
        _validate_job_fields(job)
        now = self._now()
        # Caller-supplied run state is not stored; reset it so
        # the returned job matches the row exactly.
        job.retry_count, job.retry_after = 0, None
        job.last_run, job.last_status = None, ""
        if job.kind != "watch_file":
            job.watch_state = ""
        self._schedule_next(job, now)
        # Dedupe identical active jobs (A-H4 duplicate schedule).
        with self._lock:
            return self._create_locked(job)

    def _find_duplicate(self, job: Job,
                        exclude_id: Optional[str] = None
                        ) -> Optional[Job]:
        candidate = _job_identity(job)
        # SQL prefilter on identity fields that compare exactly
        # in SQL (daily_time normalises "9:5"->"09:05", so it
        # stays a Python check); _job_identity remains exact.
        existing_jobs = self._jobs(
            "status='active' AND kind=? AND weekday IS ?"
            " AND month_day IS ? AND interval_seconds IS ?"
            " AND COALESCE(watch_path,'')=?"
            " AND (?!='once' OR next_run IS ?)",
            (job.kind, job.weekday, job.month_day,
             job.interval_seconds, job.watch_path or "",
             job.kind, job.next_run))
        for existing in existing_jobs:
            if existing.id != exclude_id \
                    and _job_identity(existing) == candidate:
                return existing
        return None

    def _create_locked(self, job: Job) -> Job:
        duplicate = self._find_duplicate(job)
        if duplicate is not None:
            duplicate.duplicate = True  # type: ignore[attr-defined]
            return duplicate
        # Bounded: an unbounded active set makes every tick and
        # panel list materialise it. Duplicates above still
        # resolve at the cap; only genuinely new jobs refuse.
        row = self._conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE status='active'"
        ).fetchone()
        if int(row[0] or 0) >= _MAX_ACTIVE_JOBS:
            raise ValueError(
                f"too many active jobs (>{_MAX_ACTIVE_JOBS}); "
                "cancel some first")
        try:
            self._conn.execute(
                "INSERT INTO jobs (id,goal,toggle,kind,run_at,"
                "interval_seconds,daily_time,watch_path,missed_policy,"
                "next_run,last_run,last_status,status,watch_state,"
                "created_at,weekday,retry_count,retry_after,"
                "month_day) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (job.id, job.goal, job.toggle, job.kind, job.run_at,
                 job.interval_seconds, job.daily_time, job.watch_path,
                 job.missed_policy, job.next_run, job.last_run,
                 job.last_status, job.status, job.watch_state,
                 job.created_at, job.weekday, 0, None,
                 job.month_day))
            self._conn.commit()
        except sqlite3.IntegrityError as exc:
            self._conn.rollback()
            raise ValueError("job id already exists") from exc
        return job

    _UPDATABLE = ("goal", "toggle", "kind", "run_at",
                  "interval_seconds", "daily_time", "weekday",
                  "month_day", "missed_policy", "watch_path")

    def update(self, job_id: str, **fields) -> Optional[Job]:
        """Edit an active job in place (goal/time/kind/toggle).

        Unknown fields raise (a typo must not read as a
        successful edit); None means "leave unchanged" for
        caller compatibility. The whole read-modify-write is
        under the lock with a status guard, and any in-flight
        claim is invalidated so a finishing run cannot
        overwrite the edit."""
        if len(fields) > 32:
            raise ValueError("too many job fields")
        unknown = set(fields) - set(self._UPDATABLE)
        if unknown:
            raise ValueError(
                f"unknown job field(s): {sorted(unknown)}")
        if not isinstance(job_id, str) or len(job_id) > 128:
            return None
        with self._lock:
            job = self.get(job_id)
            if job is None or job.status != "active":
                return None
            schedule_fields = ("kind", "run_at",
                               "interval_seconds", "daily_time",
                               "weekday", "month_day",
                               "watch_path")
            before = tuple(getattr(job, k)
                           for k in schedule_fields)
            for key in self._UPDATABLE:
                if key in fields and fields[key] is not None:
                    setattr(job, key, fields[key])
            _validate_job_fields(job)
            _validate_kind_requirements(job)
            if tuple(getattr(job, k)
                     for k in schedule_fields) != before:
                # Only a schedule change reschedules: a
                # goal-only edit must not skip today's due
                # run, consume a pending file change, or
                # clear backoff.
                self._schedule_next(job, self._now())
                job.retry_count, job.retry_after = 0, None
            if self._find_duplicate(job, exclude_id=job.id) \
                    is not None:
                raise ValueError(
                    "edit would duplicate another active job")
            cur = self._conn.execute(
                "UPDATE jobs SET goal=?,toggle=?,kind=?,run_at=?,"
                "interval_seconds=?,daily_time=?,watch_path=?,"
                "missed_policy=?,next_run=?,weekday=?,watch_state=?,"
                "month_day=?,retry_count=?,retry_after=?,"
                "claim_token=NULL,claim_until=NULL "
                "WHERE id=? AND status='active'",
                (job.goal, job.toggle, job.kind, job.run_at,
                 job.interval_seconds, job.daily_time, job.watch_path,
                 job.missed_policy, job.next_run, job.weekday,
                 job.watch_state, job.month_day, job.retry_count,
                 job.retry_after, job.id))
            self._conn.commit()
            if cur.rowcount == 0:
                return None
            return job

    # Job dataclass field order; init migrates every column in,
    # so explicit selection is safe on old databases too.
    _JOB_COLS = ("goal,toggle,kind,run_at,interval_seconds,"
                 "daily_time,watch_path,missed_policy,id,next_run,"
                 "last_run,last_status,status,watch_state,"
                 "created_at,weekday,month_day,retry_count,"
                 "retry_after")

    @staticmethod
    def _row_text(value, cap: int) -> str:
        """Defensive text coercion for corrupt/legacy rows:
        blobs decode, numbers stringify (validation then
        rejects unknown kinds/toggles), oversize truncates so
        list()/to_dict() can never blow up on a bad row."""
        if value is None:
            return ""
        if isinstance(value, bytes):
            value = value.decode("utf-8", "replace")
        elif not isinstance(value, str):
            value = str(value)
        return value[:cap]

    @staticmethod
    def _row_epoch(value):
        if isinstance(value, bool) \
                or not isinstance(value, (int, float)) \
                or not _is_finite_number(value):
            return None
        return float(value)

    def _row_job(self, row) -> Job:
        # Positional unpack: row["name"] lookups plus four
        # row.keys() builds per row dominated list() at scale.
        (goal, toggle, kind, run_at, interval, daily, watch,
         missed, job_id, next_run, last_run, last_status, status,
         watch_state, created, weekday, month_day, retry_count,
         retry_after) = row
        # Cosmetic fields coerce; identity/schedule fields keep
        # raw values so runnable-validation can quarantine a
        # corrupt row instead of silently rescheduling it.
        created_at = self._row_epoch(created)
        if created_at is None or not (
                _EPOCH_MIN <= created_at <= _EPOCH_MAX):
            created_at = min(max(time.time(), _EPOCH_MIN),
                             _EPOCH_MAX)
        if isinstance(retry_count, bool) \
                or not isinstance(retry_count, int):
            retry_count = 0
        return Job(
            self._row_text(goal, 4000), self._row_text(toggle, 64),
            self._row_text(kind, 64), run_at, interval,
            self._row_text(daily, 64), self._row_text(watch, 8192),
            self._row_text(missed, 64),
            self._row_text(job_id, 128), next_run,
            self._row_epoch(last_run),
            self._row_text(last_status, 400),
            self._row_text(status, 64),
            self._row_text(watch_state, 1024), created_at,
            weekday, month_day,
            max(0, min(retry_count, 1_000_000)), retry_after)

    def _jobs(self, where: str = "", params: tuple = (),
              order: str = "COALESCE(next_run, created_at)",
              limit: Optional[int] = None) -> List[Job]:
        sql = f"SELECT {self._JOB_COLS} FROM jobs"
        if where:
            sql += f" WHERE {where}"
        sql += f" ORDER BY {order}"
        if limit is not None:
            sql += " LIMIT ?"
            params = tuple(params) + (int(limit),)
        with self._lock:
            return [self._row_job(r)
                    for r in self._conn.execute(sql, params)]

    def list(self, *, include_done: bool = False) -> List[Job]:
        if include_done is True:
            return self._jobs(limit=5000)
        return self._jobs("status='active'", limit=5000)

    def active_summary(self) -> dict:
        """Count/next/watchers for status polls in one aggregate
        query, instead of materialising every active Job row
        (the orb poll did that every few seconds)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*),"
                " MIN(CASE WHEN typeof(next_run) IN"
                " ('integer','real') THEN next_run END),"
                " COALESCE(SUM(kind='watch_file'), 0) FROM jobs"
                " WHERE status='active'").fetchone()
        next_run = row[1] if isinstance(row[1], (int, float)) \
            and not isinstance(row[1], bool) \
            and _is_finite_number(row[1]) \
            and _EPOCH_MIN <= float(row[1]) <= _EPOCH_MAX else None
        return {"count": int(row[0] or 0),
                "next_run": next_run,
                "watchers": int(row[2] or 0)}

    @staticmethod
    def _check_limit(value, name: str, lo: int, hi: int) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{name} must be an integer")
        return max(lo, min(value, hi))

    def list_bounded(self, *, terminal_limit: int = 50) -> dict:
        """Panel list view: every active job (cancellable, never
        truncated away) plus the newest terminal jobs, with
        totals so the UI can say "X of Y".  Terminal history is
        unbounded in the table, so it is capped in SQL, not
        after loading every row."""
        limit = self._check_limit(terminal_limit,
                                  "terminal_limit", 0, 500)
        with self._lock:
            active = self._jobs("status='active'")
            row = self._conn.execute(
                "SELECT COUNT(*),"
                " COALESCE(SUM(status='active'), 0) FROM jobs"
            ).fetchone()
            total = int(row[0] or 0)
            active_total = int(row[1] or 0)
            terminal = []
            if limit:
                sql = (f"SELECT {self._JOB_COLS} FROM jobs"
                       " WHERE status!='active'"
                       " ORDER BY COALESCE(last_run, created_at)"
                       " DESC, rowid DESC LIMIT ?")
                terminal = [self._row_job(r) for r in
                            self._conn.execute(sql, (limit,))]
        jobs = active + terminal
        return {"jobs": jobs, "total": total,
                "returned": len(jobs),
                "active_total": active_total,
                "terminal_total": total - active_total,
                "truncated": len(jobs) < total}

    def get(self, job_id: str) -> Optional[Job]:
        if not isinstance(job_id, str):
            return None
        with self._lock:
            row = self._conn.execute(
                f"SELECT {self._JOB_COLS} FROM jobs WHERE id=?",
                (job_id,)).fetchone()
        return self._row_job(row) if row else None

    def has_watchers(self) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM jobs WHERE status='active'"
                " AND kind='watch_file' LIMIT 1").fetchone()
        return row is not None

    def cancel(self, job_id: str) -> bool:
        """Cancel prevents future runs. A run already in flight
        cannot be un-executed, but its guarded save will not
        resurrect the job (see _save)."""
        if not isinstance(job_id, str):
            return False
        with self._lock:
            cur = self._conn.execute(
                "UPDATE jobs SET status='cancelled',"
                " claim_token=NULL, claim_until=NULL"
                " WHERE id=? AND status='active'", (job_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def _save(self, job: Job) -> bool:
        """Persist run state only if this tick still owns the
        job: still active and claim token unchanged. A cancel
        or edit during the run, or a lease takeover by another
        process, makes the save a no-op (returns False) instead
        of resurrecting/overwriting the newer state."""
        token = getattr(job, "_claim_token", None)
        with self._lock:
            if token:
                cur = self._conn.execute(
                    "UPDATE jobs SET next_run=?, last_run=?,"
                    " last_status=?, status=?, watch_state=?,"
                    " retry_count=?, retry_after=?,"
                    " claim_token=NULL, claim_until=NULL"
                    " WHERE id=? AND status='active'"
                    " AND claim_token=?",
                    (job.next_run, job.last_run, job.last_status,
                     job.status, job.watch_state, job.retry_count,
                     job.retry_after, job.id, token))
            else:
                cur = self._conn.execute(
                    "UPDATE jobs SET next_run=?, last_run=?,"
                    " last_status=?, status=?, watch_state=?,"
                    " retry_count=?, retry_after=?,"
                    " claim_token=NULL, claim_until=NULL"
                    " WHERE id=? AND status='active'"
                    " AND claim_token IS NULL",
                    (job.next_run, job.last_run, job.last_status,
                     job.status, job.watch_state, job.retry_count,
                     job.retry_after, job.id))
            self._conn.commit()
            return cur.rowcount > 0

    def _claim(self, job: Job, now: float) -> bool:
        """Atomic cross-process claim: the in-process run lock
        cannot stop a second JARVIS process (panel + daemon, or
        a stale instance) firing the same due job. Exactly-once
        for external side effects is impossible in general; the
        lease (renewed by heartbeat during long runs) makes
        double-fire require a crash mid-run plus lease expiry,
        and that state is visible in the row."""
        token = uuid.uuid4().hex
        with self._lock:
            cur = self._conn.execute(
                "UPDATE jobs SET claim_token=?, claim_until=?"
                " WHERE id=? AND status='active'"
                " AND (claim_until IS NULL OR claim_until<?)",
                (token, now + self._lease(), job.id, now))
            self._conn.commit()
            if cur.rowcount > 0:
                job._claim_token = token  # type: ignore[attr-defined]
                return True
            return False

    def _claim_heartbeat(self, job: Job):
        """Renew the claim lease while the runner executes, so
        a run longer than the lease is not double-fired by
        another process. Returns a stop callable."""
        token = getattr(job, "_claim_token", None)
        if not token:
            return lambda: None
        stop = threading.Event()
        interval = max(0.05, min(60.0, self._lease() / 3))

        def beat():
            while not stop.wait(interval):
                try:
                    until = self._now() + self._lease()
                except Exception:
                    return
                with self._lock:
                    cur = self._conn.execute(
                        "UPDATE jobs SET claim_until=?"
                        " WHERE id=? AND status='active'"
                        " AND claim_token=?",
                        (until, job.id, token))
                    self._conn.commit()
                if cur.rowcount == 0:
                    return  # superseded; stop renewing

        thread = threading.Thread(
            target=beat, name="friday-scheduler-claim",
            daemon=True)
        thread.start()

        def _stop():
            stop.set()
            thread.join(timeout=2)

        return _stop

    def _quarantine(self, job: Job, now: float,
                    reason: str) -> dict:
        """Corrupt/legacy row: never execute, never refire.
        Cancel it with a typed reason (no goal echo: the goal
        itself may be the corrupt/secret-bearing part)."""
        detail = _safe_text(reason, 300)
        with self._lock:
            cur = self._conn.execute(
                "UPDATE jobs SET status='cancelled', last_run=?,"
                " last_status=?, claim_token=NULL,"
                " claim_until=NULL WHERE id=?"
                " AND status='active' AND claim_token=?",
                (now, f"invalid: {detail}"[:200], job.id,
                 getattr(job, "_claim_token", None)))
            self._conn.commit()
        if cur.rowcount == 0:
            return {"job": job.id, "goal": _safe_text(job.goal, 200),
                    "status": "superseded",
                    "detail": "job changed before quarantine"}
        self._notify_safe(
            f"Scheduled task invalid: {job.id}",
            f"{detail}; job cancelled, not run")
        return {"job": job.id, "goal": _safe_text(job.goal, 200),
                "status": "invalid", "detail": detail}

    # -- notifications --------------------------------------------------------
    # Read notifications kept for inbox history (200); unread
    # kept to the newest 1000. Unread were once never pruned,
    # but a daemon running for months with an unopened inbox
    # grew the table forever; the newest 1000 unread (far past
    # any plausible unseen backlog) is the bound, and totals
    # in notifications_page keep truncation visible.
    _READ_NOTIFICATIONS_KEPT = 200
    _UNREAD_NOTIFICATIONS_KEPT = 1000

    def add_notification(self, title: str, body: str = "") -> str:
        title = _safe_text(title, 500)
        body = _safe_text(body, 4000)
        ts = self._now()
        with self._lock:
            for _attempt in range(3):
                ref = uuid.uuid4().hex[:12]
                try:
                    self._conn.execute(
                        "INSERT INTO notifications"
                        " VALUES(?,?,?,?,0)",
                        (ref, ts, title, body))
                    break
                except sqlite3.IntegrityError:
                    self._conn.rollback()
                    continue
            else:
                raise ValueError(
                    "could not allocate notification id")
            self._prune_notifications()
            self._conn.commit()
        # The row is persisted; a broken orb/notify callback
        # must not fail the caller or lose the notice.
        try:
            self.notify(title, body)
        except Exception:
            log.exception("scheduler notify callback failed: %s",
                          title)
        return ref

    def _notify_safe(self, title: str, body: str) -> None:
        """Notify without letting a notification failure re-fire
        or fail the job -- but never silently: a swallowed
        approval-needed/failure notice means the user is never
        told, so the failure is logged with its title."""
        try:
            self.add_notification(title, body)
        except Exception:
            log.exception("scheduler notification failed: %s",
                          _safe_text(title, 200))

    def notifications(self, *, unread_only: bool = False) -> List[dict]:
        return self.notifications_page(
            unread_only=unread_only)["notifications"]

    def notifications_page(self, *, limit: int = 50,
                           unread_only: bool = False) -> dict:
        """Newest notifications (bounded) plus totals, so a
        >limit backlog never silently looks like exactly
        `limit`."""
        limit = self._check_limit(limit, "limit", 1, 500)
        unread_only = unread_only is True
        sql = "SELECT id,ts,title,body,read FROM notifications"
        if unread_only:
            sql += " WHERE read=0"
        sql += " ORDER BY ts DESC, rowid DESC LIMIT ?"
        with self._lock:
            rows = [{"id": _safe_text(self._row_text(r[0], 128), 128),
                     "ts": self._row_epoch(r[1]),
                     "title": _safe_text(
                         self._row_text(r[2], 2000), 500),
                     "body": _safe_text(
                         self._row_text(r[3], 8000), 4000),
                     "read": r[4] is True or r[4] == 1
                     and isinstance(r[4], int)
                     and not isinstance(r[4], bool)}
                    for r in self._conn.execute(sql, (limit,))]
            row = self._conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(read=0), 0)"
                " FROM notifications").fetchone()
        total, unread = int(row[0] or 0), int(row[1] or 0)
        scoped = unread if unread_only else total
        return {"notifications": rows, "total": total,
                "unread_total": unread,
                "returned": len(rows),
                "truncated": len(rows) < scoped}

    def _prune_notifications(self) -> None:
        """Caller holds the lock."""
        for read_flag, kept in (
                (1, self._READ_NOTIFICATIONS_KEPT),
                (0, self._UNREAD_NOTIFICATIONS_KEPT)):
            self._conn.execute(
                "DELETE FROM notifications WHERE read=? AND id "
                "NOT IN (SELECT id FROM notifications WHERE "
                "read=? ORDER BY ts DESC, rowid DESC LIMIT ?)",
                (read_flag, read_flag, kept))

    def mark_read(self, ref: str) -> bool:
        if not isinstance(ref, str) or len(ref) > 128:
            return False
        with self._lock:
            cur = self._conn.execute(
                "UPDATE notifications SET read=1 WHERE id=?", (ref,))
            self._prune_notifications()
            self._conn.commit()
            return cur.rowcount > 0

    # -- running ---------------------------------------------------------------
    def due(self, now: Optional[float] = None) -> List[Job]:
        now = self._now(now)
        return self._jobs(
            "status='active' AND kind!='watch_file'"
            " AND typeof(next_run) IN ('integer','real')"
            " AND next_run<=?", (now,), limit=1000)

    def run_due(self, now: Optional[float] = None) -> List[dict]:
        """Run due jobs (incl. file watchers). Returns results.

        Governance: proactive_scheduled toggle first (may JARVIS act
        unprompted at all?), then the job's own toggle. Denied or
        approval-needed jobs are reported + notified, never forced.
        A tick already in progress returns a typed
        tick_in_progress result, never an empty list that reads
        as "nothing due". At most _MAX_JOBS_PER_TICK jobs are
        handled per tick (oldest timed jobs first, watchers
        after); the rest stay due and a deferred result says so,
        so a wake-up catch-up storm cannot monopolise a tick.
        """
        now = self._now(now)
        if not self._run_lock.acquire(blocking=False):
            return [{"job": None, "goal": "",
                     "status": "tick_in_progress",
                     "detail": "another scheduler tick is "
                     "already running"}]
        try:
            return self._run_due_locked(now)
        finally:
            self._run_lock.release()

    def _validate_runnable(self, job: Job) -> None:
        """Full validation for a persisted row about to run,
        including that recurring kinds can compute their next
        occurrence (bad timezone/daily_time quarantines BEFORE
        execution, not after the side effect)."""
        _validate_job_fields(job)
        _validate_kind_requirements(job)
        if job.kind != "watch_file":
            if job.next_run is None:
                raise ValueError("timed job has no next_run")
            _check_epoch(job.next_run, "job next_run")
        # Dry-run the recurrence so _advance cannot fail after
        # the runner already executed.
        if job.kind == "daily":
            _next_daily(job.daily_time, job.next_run,
                        self.timezone_name)
        elif job.kind == "weekly":
            _next_weekly(job.weekday, job.daily_time,
                         job.next_run, self.timezone_name)
        elif job.kind == "monthly":
            _next_monthly(job.month_day, job.daily_time,
                          job.next_run, self.timezone_name)

    def _run_due_locked(self, now: float) -> List[dict]:
        results: List[dict] = []
        seen_identities = set()
        handled = 0
        deferred = False
        # Candidates: watchers (fingerprint decides), due timed
        # jobs, and corrupt timed rows (missing/non-numeric
        # next_run) so they quarantine instead of sitting
        # active forever. Timed jobs order before watchers so
        # a watcher backlog cannot starve reminders.
        candidates = self._jobs(
            "status='active' AND (kind='watch_file'"
            " OR typeof(next_run) NOT IN ('integer','real')"
            " OR next_run<=?)", (now,),
            order="(kind='watch_file'),"
                  " COALESCE(next_run, created_at)",
            limit=_MAX_ACTIVE_JOBS + 1)
        if len(candidates) > _MAX_ACTIVE_JOBS:
            deferred = True
            candidates = candidates[:_MAX_ACTIVE_JOBS]
        for job in candidates:
            if handled >= _MAX_JOBS_PER_TICK:
                deferred = True
                break
            try:
                self._validate_runnable(job)
            except ValueError as exc:
                if not self._claim(job, now):
                    results.append(
                        {"job": job.id,
                         "goal": _safe_text(job.goal, 200),
                         "status": "claimed_elsewhere"})
                    continue
                results.append(self._quarantine(
                        job, now,
                        f"invalid job ({type(exc).__name__})"))
                handled += 1
                continue
            trigger = ""
            if job.kind == "watch_file":
                if job.retry_after and job.retry_after > now:
                    continue  # backoff applies to watchers too
                current = _fingerprint(job.watch_path)
                if current != job.watch_state:
                    trigger = "file changed"
                    # State is consumed only when the change is
                    # handled (success/give-up/duplicate), never
                    # on denial/backoff, which must retry.
                    job._pending_watch_state = current  # type: ignore[attr-defined]
                else:
                    continue
            elif job.next_run is None or job.next_run > now:
                continue
            elif job.retry_after and job.retry_after > now:
                continue  # backoff: queued job must not refire/spam
            else:
                trigger = "due"
                missed = now - job.next_run > self._grace()
                if missed and job.missed_policy == "skip":
                    if not self._claim(job, now):
                        results.append(
                            {"job": job.id, "goal": _safe_text(job.goal, 500),
                             "status": "claimed_elsewhere"})
                        continue
                    handled += 1
                    if self._advance(job, now, "skipped (missed)"):
                        results.append(
                            {"job": job.id, "goal": _safe_text(job.goal, 500),
                             "status": "skipped_missed"})
                    else:
                        results.append(
                            {"job": job.id, "goal": _safe_text(job.goal, 500),
                             "status": "superseded"})
                    continue
            identity = _job_identity(job)
            if identity in seen_identities:
                # A duplicate row (created before normalised
                # dedupe, or by another process): the identical
                # job already handled this tick, so this copy
                # advances without executing a second time.
                if not self._claim(job, now):
                    results.append(
                        {"job": job.id, "goal": _safe_text(job.goal, 500),
                         "status": "claimed_elsewhere"})
                    continue
                handled += 1
                if self._advance(job, now, "duplicate skipped"):
                    results.append(
                        {"job": job.id, "goal": _safe_text(job.goal, 500),
                         "status": "duplicate_skipped"})
                else:
                    results.append(
                        {"job": job.id, "goal": _safe_text(job.goal, 500),
                         "status": "superseded"})
                continue
            seen_identities.add(identity)
            if not self._claim(job, now):
                results.append({"job": job.id, "goal": _safe_text(job.goal, 500),
                                "status": "claimed_elsewhere"})
                continue
            handled += 1
            results.append(self._run_one(job, now, trigger))
        if deferred:
            results.append(
                {"job": None, "goal": "", "status": "deferred",
                 "detail": "per-tick job bound reached; "
                 "remaining candidates stay for the next tick"})
        return results

    def _backoff(self, job: Job, now: float, status: str) -> bool:
        """Exponential backoff; True if notification warranted
        (first time, status change, or every 24th retry so a
        months-old approval need is not notified exactly once
        and then forgotten)."""
        first = job.last_status != status or job.retry_count == 0 \
            or (job.retry_count + 1) % 24 == 0
        job.retry_count += 1
        delay = min(3600, 60 * (2 ** min(job.retry_count - 1, 6)))
        job.retry_after = min(now + delay, _EPOCH_MAX)
        return first

    # Runner outcome taxonomy. Unknown/missing status is an
    # error, never success: "failed" once advanced a once-job
    # to done, and {} defaulted to done.
    _SUCCESS_STATUSES = ("done", "ok", "completed", "success")
    _RETRY_STATUSES = ("queued", "needs_approval",
                       "waiting_approval", "denied", "killed",
                       "paused", "human_lane", "blocked")
    _ERROR_STATUSES = ("error", "failed", "failure", "cancelled")

    def _run_one(self, job: Job, now: float, trigger: str) -> dict:
        goal = _safe_text(job.goal, 500)
        for toggle, action in (
                ("proactive_scheduled", f"scheduled:{job.goal}"),
                (job.toggle, f"operator:{job.goal}")):
            try:
                decision = self.gate.check(toggle, action)
                # Strict: "false"/1 is not consent to act
                # unprompted, whatever a corrupt gate returned.
                allowed = getattr(decision, "allowed", None) is True
                _needs = getattr(decision, "needs_approval", None)
                # Present-but-corrupt ("true"/1) is not a
                # recognised False: unknown approval need is
                # never consent to act unprompted.
                needs_approval = _needs is True or (
                    _needs is not None
                    and not isinstance(_needs, bool))
                reason = _safe_text(
                    getattr(decision, "reason", ""), 1000)
            except Exception as exc:
                # Gate failure is unknown, and unknown is never
                # allowed: fail closed with backoff.
                return self._retry_result(
                    job, now, trigger, "error",
                    f"gate check failed: {type(exc).__name__}")
            if not allowed or needs_approval:
                # allowed+needs_approval is contradictory:
                # the approval need wins, never silent action.
                status = ("needs_approval" if needs_approval
                          else "denied")
                return self._retry_result(
                    job, now, trigger, status, reason)
        if self.runner is None:
            return self._retry_result(
                job, now, trigger, "queued",
                "no operator runtime attached yet; "
                "job kept due, not dropped",
                notify_body="no operator runtime attached yet")
        stop_heartbeat = self._claim_heartbeat(job)
        try:
            outcome = self.runner(job)
        except Exception as exc:  # job failure is data, not a crash
            # Type-only: runner exception text can carry
            # personal data (emails, addresses) verbatim.
            outcome = {"status": "error",
                       "detail": f"runner failed "
                                 f"({type(exc).__name__})"}
        finally:
            stop_heartbeat()
        if not isinstance(outcome, dict):
            outcome = {"status": "error",
                       "detail": "runner returned invalid "
                       f"outcome type {type(outcome).__name__}"}
        raw_status = next(
            (v for k, v in outcome.items()
             if _canon(k) == "status"), None)
        status = _canon(raw_status)
        detail = _safe_text(outcome.get("detail", ""), 4000)
        if status in self._SUCCESS_STATUSES and \
                _record_failure(outcome):
            detail = ("runner claimed success with explicit "
                      "failure evidence; " + detail)
            status = "error"
        _landed = next(
            (v for k, v in outcome.items()
             if _canon(k) == "landed_unknown"), None)
        if _flag_set(_landed):
            detail = ("runner outcome landed-unknown; not "
                      "retrying to avoid a duplicate; " + detail)
            status = "error"
            job.retry_count = max(job.retry_count, 4)
        if status in self._SUCCESS_STATUSES:
            if not self._advance(job, now, status):
                return {"job": job.id, "goal": goal,
                        "status": "superseded", "detail": detail,
                        "trigger": trigger}
            self._notify_safe(
                f"Scheduled task {status}: {goal}", detail)
            return {"job": job.id, "goal": goal, "status": status,
                    "detail": detail, "trigger": trigger}
        if status in self._RETRY_STATUSES:
            return self._retry_result(
                job, now, trigger, status, detail)
        # Error-like and unknown statuses: back off, give up
        # after exactly 5 attempts (advance as failed,
        # notified) instead of retrying forever or advancing
        # as if done.
        if status not in self._ERROR_STATUSES:
            detail = (f"unknown runner status {status!r}; "
                      + detail).strip()
            status = "error"
        if job.retry_count >= 4:
            if not self._advance(job, now, "error (gave up)"):
                return {"job": job.id, "goal": goal,
                        "status": "superseded", "detail": detail,
                        "trigger": trigger}
            self._notify_safe(
                f"Scheduled task failed: {goal}",
                detail + " (5 attempts, giving up)")
            return {"job": job.id, "goal": goal,
                    "status": "error", "detail": detail,
                    "trigger": trigger, "gave_up": True}
        return self._retry_result(
            job, now, trigger, "error", detail)

    def _retry_result(self, job: Job, now: float, trigger: str,
                      status: str, detail: str,
                      notify_body: Optional[str] = None) -> dict:
        """Backoff path: job stays due, visibly, with a bounded
        retry delay. Killed/paused/denied/queued mid-run must
        not advance the schedule as if done."""
        goal = _safe_text(job.goal, 500)
        first = self._backoff(job, now, status)
        job.last_run = now
        job.last_status = status
        if not self._save(job):
            return {"job": job.id, "goal": goal,
                    "status": "superseded", "detail": detail,
                    "trigger": trigger}
        if first:
            self._notify_safe(
                f"Scheduled task {status}: {goal}",
                notify_body if notify_body is not None else detail)
        return {"job": job.id, "goal": goal, "status": status,
                "detail": detail, "trigger": trigger}

    def _advance(self, job: Job, now: float, status: str) -> bool:
        """Move the schedule past this occurrence. Returns
        False when the guarded save lost to a cancel/edit/
        takeover, so callers report superseded honestly."""
        job.last_run = now
        job.last_status = status
        pending = getattr(job, "_pending_watch_state", None)
        if pending is not None:
            # Consumed on every advance path (success, give-up,
            # duplicate): otherwise the same file change
            # re-triggers forever after an error give-up.
            job.watch_state = pending
        if job.kind == "once":
            job.status = "done"
            job.next_run = None
        elif job.kind == "interval":
            # From now, never burst-fire missed intervals.
            job.next_run = now + job.interval_seconds
        elif job.kind == "daily":
            job.next_run = _next_daily(
                job.daily_time, now, self.timezone_name)
        elif job.kind == "weekly":
            job.next_run = _next_weekly(
                job.weekday, job.daily_time, now,
                self.timezone_name)
        elif job.kind == "monthly":
            job.next_run = _next_monthly(
                job.month_day, job.daily_time, now,
                self.timezone_name)
        job.retry_count, job.retry_after = 0, None
        return self._save(job)
