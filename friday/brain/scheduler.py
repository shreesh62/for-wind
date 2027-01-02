"""Scheduler + watchers: proactive work through the same operator.

Jobs live in the profile folder (SQLite). One-time, recurring
interval, daily/weekly/monthly/yearly-at-time, and file-change
watcher jobs. Missed jobs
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
import os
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
             "monthly", "yearly", "watch_file")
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
_MAX_TERMINAL_JOBS = 500  # bounded terminal history retention
_DAILY_RE = re.compile(r"^([0-9]{1,2}):([0-9]{1,2})$")


from friday.verdict import FAILURE_STATUSES as _FAILURE_STATUSES
from friday.verdict import canon as _canon
from friday.verdict import claim_ok as _claim_ok  # noqa: F401  re-exported
from friday.verdict import flag_set as _flag_set
from friday.verdict import record_failure as _record_failure_shared
from friday.verdict import is_finite_number as _is_finite_number


def _record_failure(record, _depth=0, _seen=None) -> bool:
    return _record_failure_shared(
        record, _FAILURE_STATUSES, nested=True,
        _depth=_depth, _seen=_seen)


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


_REDACT_IMPL = None


def _redact_cached():
    global _REDACT_IMPL
    if _REDACT_IMPL is None:
        from friday.secrets_text import redact
        _REDACT_IMPL = redact
    return _REDACT_IMPL


def _safe_text(value, cap: int) -> str:
    """Bounded, secret-redacted text for results/notifications:
    runner detail and legacy goals must never echo a secret
    value or bloat the inbox with a megabyte payload."""
    if not isinstance(value, str):
        text = "" if value is None else f"[{type(value).__name__}]"
    else:
        text = value
    truncated = len(text) > cap
    # Lazy cached import (deep-gaps2-d): the import ran per
    # field per job in list serialisation (~5500 import
    # lookups for 500 jobs); secrets_text stays off this
    # module's cold-import path until first use.
    redact = _redact_cached()
    # Inert: a legacy/corrupt row's lone surrogate or
    # ANSI/NUL must not crash or spoof the surface that
    # reports the job (prod26-a).
    text = "".join(
        ch if not (ord(ch) < 0x20
                   or 0x7F <= ord(ch) <= 0x9F
                   or 0xD800 <= ord(ch) <= 0xDFFF)
        else " " for ch in text)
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
    # A lone surrogate goal (JSON \ud800 escape) has no
    # UTF-8/SQLite form: create crashed raw with
    # UnicodeEncodeError instead of a typed refusal
    # (prod26-a). Same for every persisted text field.
    for _text in (job.goal, job.id, job.daily_time,
                  job.watch_path, job.watch_state,
                  job.last_status,
                  getattr(job, "tz_name", "")):
        if isinstance(_text, str) and any(
                0xD800 <= ord(c) <= 0xDFFF for c in _text):
            raise ValueError(
                "job text contains a lone surrogate")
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
    if job.status not in ("active", "paused"):
        raise ValueError("job status must be active or paused")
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
    _month = getattr(job, "month", None)
    if _month is not None and not (
            isinstance(_month, int)
            and not isinstance(_month, bool)
            and 1 <= _month <= 12):
        raise ValueError("month must be 1-12")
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
    _tz_name = getattr(job, "tz_name", "")
    if _tz_name:
        _tz(_tz_name)  # raises on unknown/corrupt zone
    if isinstance(job.retry_count, bool) \
            or not isinstance(job.retry_count, int) \
            or not (0 <= job.retry_count <= 1_000_000):
        raise ValueError("retry_count is corrupt")
    # Recurring bounds (crazy78): an end date / run count is
    # part of the schedule, never silently dropped.  Bounds
    # on a watcher (no occurrences) are a caller error.
    _ends = getattr(job, "ends_at", None)
    if _ends is not None:
        _check_epoch(_ends, "job ends_at")
    _max_runs = getattr(job, "max_runs", None)
    if _max_runs is not None and (
            isinstance(_max_runs, bool)
            or not isinstance(_max_runs, int)
            or not 1 <= _max_runs <= 100_000):
        raise ValueError("max_runs must be 1..100000")
    _runs_done = getattr(job, "runs_done", 0)
    if isinstance(_runs_done, bool) \
            or not isinstance(_runs_done, int) \
            or not 0 <= _runs_done <= 1_000_000:
        raise ValueError("runs_done is corrupt")
    if job.kind == "watch_file" and (
            _ends is not None or _max_runs is not None):
        raise ValueError("watch_file jobs take no end/count bound")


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
    elif job.kind == "yearly":
        if getattr(job, "month", None) is None or \
                job.month_day is None:
            raise ValueError(
                "yearly job needs month + month_day + daily_time")
        import calendar as _cal
        # Feb 29 is a real yearly date (clamps in non-leap
        # years); Feb 30 / Apr 31 never exist.
        _max_day = 29 if job.month == 2 else \
            _cal.monthrange(2027, job.month)[1]
        if job.month_day > _max_day:
            raise ValueError("yearly date does not exist")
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
    status: str = "active"                # active|paused|cancelled|done
    watch_state: str = ""                 # last seen file fingerprint
    created_at: float = field(default_factory=time.time)
    weekday: Optional[int] = None       # weekly: 0=Mon
    month_day: Optional[int] = None     # monthly: 1-31
    retry_count: int = 0
    retry_after: Optional[float] = None
    # Explicit per-job timezone ("9am UTC" from an IST
    # profile): recurring wall times resolve in this zone,
    # never silently in the profile zone.
    tz_name: str = ""
    month: Optional[int] = None        # yearly: 1-12
    paused_at: Optional[float] = None  # pause start (crazy45)
    # Recurring bounds (crazy78): ends_at is inclusive (an
    # occurrence at/before it fires); max_runs caps firings.
    ends_at: Optional[float] = None
    max_runs: Optional[int] = None
    runs_done: int = 0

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
            "month": self.month if isinstance(
                getattr(self, "month", None), int)
            and not isinstance(self.month, bool)
            and 1 <= self.month <= 12 else None,
            "tz_name": _safe_text(
                getattr(self, "tz_name", ""), 128),
            "paused_at": _epoch(
                getattr(self, "paused_at", None)),
            "ends_at": _epoch(getattr(self, "ends_at", None)),
            "max_runs": self.max_runs if isinstance(
                getattr(self, "max_runs", None), int)
            and not isinstance(self.max_runs, bool)
            and 1 <= self.max_runs <= 100000 else None,
            "runs_done": self.runs_done if isinstance(
                getattr(self, "runs_done", 0), int)
            and not isinstance(self.runs_done, bool)
            and 0 <= self.runs_done <= 1000000 else 0,
            "created_at": _epoch(self.created_at),
        }


def _tz(tz_name):
    if tz_name is None or tz_name == "":
        return None
    if not isinstance(tz_name, str) or len(tz_name) > 128:
        raise ValueError("unknown timezone (corrupt value)")
    # Fixed offsets are timezones too: "+05:30", "UTC+05:30",
    # "GMT-05:00" (and bare utc/gmt in any case) must not
    # quarantine a job or fall back to the profile zone.
    _off = re.fullmatch(
        r"(?:utc|gmt)?\s*([+-])([0-9]{1,2})(?::?([0-9]{2}))?",
        tz_name.strip(), re.IGNORECASE)
    if _off:
        _hh, _mm = int(_off.group(2)), int(_off.group(3) or 0)
        if _hh > 14 or _mm > 59 or (_hh == 14 and _mm):
            raise ValueError(
                f"unknown timezone {_safe_text(tz_name, 64)!r}")
        from datetime import timezone as _timezone
        _delta = timedelta(hours=_hh, minutes=_mm)
        return _timezone(
            _delta if _off.group(1) == "+" else -_delta)
    if tz_name.strip().lower() in ("utc", "gmt", "z"):
        from datetime import timezone as _timezone
        return _timezone.utc
    first_error = None
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(tz_name.strip())
    except Exception as exc:  # canonical spelling may resolve
        first_error = exc
    # Spelling variants of a real zone are that zone
    # (crazy359): dictation/model casing, padding and
    # spaces for underscores ("america/new_york",
    # "America/New York", "Asia/Kolkata ") must not
    # quarantine the job or fall back to the profile zone.
    # Identity is still exact after canonicalisation: an
    # unknown name refuses below, never local time.
    from zoneinfo import ZoneInfo, available_timezones
    wanted = re.sub(r"\s+", "_", tz_name.strip()).lower()
    global _TZ_CANON
    try:
        canon = _TZ_CANON
    except NameError:
        canon = {name.lower(): name
                 for name in available_timezones()}
        # Link names some tzdata builds omit.
        for alias, real in (
                ("us/eastern", "America/New_York"),
                ("us/central", "America/Chicago"),
                ("us/mountain", "America/Denver"),
                ("us/pacific", "America/Los_Angeles"),
                ("us/alaska", "America/Anchorage"),
                ("us/hawaii", "Pacific/Honolulu"),
                ("asia/calcutta", "Asia/Kolkata"),
                ("gmt", "UTC"), ("utc", "UTC")):
            canon.setdefault(alias, real)
        _TZ_CANON = canon
    real = canon.get(wanted)
    if real is not None:
        try:
            return ZoneInfo(real)
        except Exception as exc:
            first_error = exc
    # An invalid timezone silently becoming local time
    # would fire a daily job at the wrong hour.
    raise ValueError(
        f"unknown timezone {_safe_text(tz_name, 64)!r} "
        f"({type(first_error).__name__})") from first_error


def _resolve_wall(dt: datetime) -> float:
    """Epoch for a local wall time. Ambiguous (fall-back) times
    resolve to the first occurrence. Nonexistent (spring-
    forward gap) times resolve to the first valid instant
    after the gap (02:30 -> 03:00), never an hour late at
    03:30 as a naive fold=0 timestamp would give."""
    # First occurrence only (prod12-a): candidates built
    # from a "now" already inside the repeated hour
    # inherited fold=1, so daily/monthly/yearly fired at
    # the SECOND ambiguous wall time while weekly skipped
    # the day. Pinning fold=0 makes every recurrence kind
    # agree the occurrence was the first one; callers'
    # ts <= now step then moves to the next period.
    dt = dt.replace(fold=0)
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


def _next_yearly(month: int, month_day: int, daily_time: str,
                 now: float, tz_name=None) -> float:
    """Next yearly occurrence; Feb 29 clamps to Feb 28 in
    non-leap years and returns to Feb 29 in leap years --
    never skipped for four years, never Mar 1."""
    import calendar as _cal
    if isinstance(month, bool) or not isinstance(month, int) \
            or not (1 <= month <= 12):
        raise ValueError("month must be 1-12")
    if isinstance(month_day, bool) \
            or not isinstance(month_day, int) \
            or not (1 <= month_day <= 31):
        raise ValueError("month_day must be 1-31")
    hour, minute = _parse_daily_time(daily_time)
    tz = _tz(tz_name)
    now = _check_epoch(now, "now")
    base = datetime.fromtimestamp(now, tz)
    for year in range(base.year, base.year + 3):
        day = min(month_day, _cal.monthrange(year, month)[1])
        cand = base.replace(year=year, month=month, day=day,
                            hour=hour, minute=minute, second=0,
                            microsecond=0)
        ts = _resolve_wall(cand)
        if ts > now:
            return ts
    raise ValueError("no yearly occurrence found")


_FINGERPRINT_FULL_CAP = 4 * 1024 * 1024
_FINGERPRINT_CHUNK = 65536
# Stat-first cache: path -> (stat tuple incl. ctime, fingerprint).
# ctime gates re-hashing only; it is never part of the
# fingerprint, so a metadata touch re-hashes and compares
# equal (no fire), while a write with mtime restored moves
# ctime and is re-hashed (change caught). Bounded.
# Windows exception: there st_ctime is creation time, not
# change time, so it never moves on a write; trusting the
# stat key there returned the cached fingerprint for a
# same-size middle change with mtime restored.  On Windows
# the content is re-hashed (bounded: full under the cap,
# sampled above) on every tick instead.
_fingerprint_cache: Dict[str, tuple] = {}
_fingerprint_lock = threading.Lock()


def _ctime_is_change_time() -> bool:
    return os.name != "nt"


def _fingerprint(path: str) -> str:
    try:
        p = Path(path)
        stat = p.stat()
    except FileNotFoundError:
        return "missing"
    except (OSError, ValueError) as exc:
        # Unreadable is not missing: conflating them would
        # fire the watcher on a permission error and then
        # again when access returns, with no honest signal.
        return f"unreadable:{type(exc).__name__}"
    stat_key = (stat.st_mtime_ns, stat.st_ctime_ns,
                stat.st_ino, stat.st_size)
    with _fingerprint_lock:
        cached = _fingerprint_cache.get(path)
    if cached and cached[0] == stat_key \
            and _ctime_is_change_time():
        return cached[1]
    try:
        digest = hashlib.sha256()
        if p.is_file():
            with p.open("rb") as fh:
                if stat.st_size <= _FINGERPRINT_FULL_CAP:
                    # Full hash under the cap: a same-size
                    # middle change (mtime restored) is
                    # content, not metadata.
                    while True:
                        chunk = fh.read(_FINGERPRINT_CHUNK)
                        if not chunk:
                            break
                        digest.update(chunk)
                else:
                    # Bounded sampling for huge files: head,
                    # quarter/middle/three-quarter and tail
                    # chunks, offset-tagged so chunk swaps
                    # cannot collide.
                    offsets = {
                        0,
                        max(0, stat.st_size // 4
                            - _FINGERPRINT_CHUNK // 2),
                        max(0, stat.st_size // 2
                            - _FINGERPRINT_CHUNK // 2),
                        max(0, (3 * stat.st_size) // 4
                            - _FINGERPRINT_CHUNK // 2),
                        max(0, stat.st_size
                            - _FINGERPRINT_CHUNK)}
                    for offset in sorted(offsets):
                        fh.seek(offset)
                        digest.update(
                            str(offset).encode() + b":")
                        digest.update(
                            fh.read(_FINGERPRINT_CHUNK))
        after = p.stat()
    except FileNotFoundError:
        return "missing"
    except (OSError, ValueError) as exc:
        # Permission-only change (chmod moves ctime, so the
        # stat cache missed): mtime/ino/size unchanged means
        # no evidence of a content change; keep the cached
        # fingerprint instead of firing on unreadability.
        if cached and cached[0][0] == stat.st_mtime_ns \
                and cached[0][2] == stat.st_ino \
                and cached[0][3] == stat.st_size:
            return cached[1]
        # Stat identity rides along so a later tick can tell
        # "same file, still unreadable" from a replacement.
        return (f"unreadable:{type(exc).__name__}:"
                f"{stat.st_mtime_ns}:{stat.st_ino}:"
                f"{stat.st_size}")
    # mtime_ns + inode + size + content digest. ctime_ns is
    # excluded from the fingerprint: it settles
    # asynchronously after a write (and moves on metadata
    # touches), so including it made unchanged watchers fire
    # on themselves under load.
    result = (f"{stat.st_mtime_ns}:"
              f"{stat.st_ino}:{stat.st_size}:"
              f"{digest.hexdigest()[:16]}")
    # ctime-only drift during the read (async settle) does
    # not change the bytes hashed; requiring exact ctime
    # left the fingerprint uncached, so a later chmod
    # (permission-only) had no cached fallback and fired
    # the watcher on unreadability (suite19).
    if (after.st_mtime_ns, after.st_ino, after.st_size) == \
            (stat.st_mtime_ns, stat.st_ino, stat.st_size):
        # Only cache a fingerprint whose stat still matches
        # the bytes hashed; a mid-read change re-hashes next
        # tick instead of caching a mixed state.
        with _fingerprint_lock:
            if len(_fingerprint_cache) >= 512:
                _fingerprint_cache.clear()
            _fingerprint_cache[path] = (stat_key, result)
    return result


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


def _daily_identity(daily_time) -> str:
    if not daily_time:
        return ""
    try:
        _h, _m = str(daily_time).split(":")
        return f"{int(_h):02d}:{int(_m):02d}"
    except (ValueError, TypeError):
        return str(daily_time)


def _job_identity(job: "Job") -> tuple:
    daily = _daily_identity(job.daily_time)
    # Interval/watcher phase is not identity: the same goal on
    # the same cadence created a minute later is one reminder.
    return (_normalise_goal(job.goal), job.kind, job.toggle,
            job.missed_policy,
            job.next_run if job.kind == "once" else None,
            daily, job.weekday, job.month_day,
            getattr(job, "month", None),
            job.interval_seconds,
            job.watch_path or "",
            getattr(job, "tz_name", "") or "",
            # A bounded recurrence is not the unbounded one.
            getattr(job, "ends_at", None),
            getattr(job, "max_runs", None))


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
        from friday.atomic_io import ensure_state_dir
        self.state_dir_recovered = ensure_state_dir(
            self.path.parent)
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
            # WAL + NORMAL: commits survive an app crash;
            # only OS crash/power loss may drop the last
            # transaction (never corruption).  FULL fsynced
            # every write (~10ms) on the command path.
            conn.execute("PRAGMA synchronous=NORMAL")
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
                              ("claim_until","REAL"),
                              ("tz_name","TEXT"),
                              ("month","INTEGER"),
                              ("paused_at","REAL"),
                              ("ends_at","REAL"),
                              ("max_runs","INTEGER"),
                              ("runs_done","INTEGER DEFAULT 0"),
                              ("attempt_key","TEXT"),
                              ("discard_claim_until","REAL"),
                              ("discard_attempt_key","TEXT")):
                if col not in cols:
                    conn.execute(
                        f"ALTER TABLE jobs ADD COLUMN {col} {decl}")
            # Dedupe prefilter equality columns (status/kind/
            # weekday/month_day/interval): without this every
            # create scanned the jobs table as it grew.
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_jobs_dedupe "
                "ON jobs(status, kind, weekday, month_day, "
                "interval_seconds)")
            conn.commit()
        self._conn, _q, _p = open_resilient(self.path, _init)
        self.quarantined = getattr(self, 'quarantined', None) or _q
        # Degraded-store honesty (prod29-a): a linked
        # brain.db runs on the deterministic recovered
        # sibling, reused across boots so jobs survive
        # restart; say where they live instead of the
        # generic corrupt/unmovable wording alone.
        self.recovered = ""
        if _p != self.path:
            if str(_p) == ":memory:":
                self.recovered = (
                    "brain.db could not be opened in "
                    "place and no recovered sibling was "
                    "usable; scheduler jobs are in "
                    "memory only and would not survive "
                    "a restart (original preserved)")
            else:
                self.recovered = (
                    "brain.db could not be opened in "
                    "place (linked or unmovable; original "
                    f"preserved); scheduler jobs are kept "
                    f"in {_p.name} instead, reused across "
                    "restarts")

    def _now(self, now: Optional[float] = None) -> float:
        """Validated clock read: a NaN/backwards-to-1970 clock
        must fail typed, never read as "nothing due"."""
        return _check_epoch(
            self.clock() if now is None else now, "now")

    def close(self) -> None:
        # Via close_store: use-after-close is a typed
        # StoreClosedError, not ProgrammingError on a dead
        # connection (prod3-a).
        from friday.sqlite_guard import close_store
        with self._lock:
            close_store(self)

    def _write_txn(self):
        """Cross-process read-modify-write transaction.

        The in-process lock cannot stop a second JARVIS
        process interleaving between an edit's read and
        its whole-row write (prod15-a): a claim landing
        in that window had its lease cleared by the
        edit's preserved-lease snapshot (taken before
        the claim), so resume+tick fired a concurrent
        duplicate of the in-flight run, and two edits to
        different fields silently overwrote each other.
        BEGIN IMMEDIATE takes the SQLite write lock
        before the read, so read+write is one outcome
        across processes, exactly as create already
        arbitrates its dedupe check. The wrapped method
        commits its own write; any transaction still
        open on exit (early return, validation refusal)
        rolls back, releasing the write lock."""
        from contextlib import contextmanager

        @contextmanager
        def _held():
            with self._lock:
                began = False
                try:
                    self._conn.execute("BEGIN IMMEDIATE")
                    began = True
                except sqlite3.Error:
                    if not self._conn.in_transaction:
                        # Locked/closed/disk failure:
                        # proceeding without the write
                        # lock reopens the race above.
                        raise
                    # Already in a transaction (nested
                    # caller): that transaction is the
                    # arbitration; do not roll it back.
                try:
                    yield
                finally:
                    if began and self._conn.in_transaction:
                        self._conn.rollback()
        return _held()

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

    def _lease_expiry(self, claim_until, now=None):
        """Live lease expiry or None. A lease stamped more
        than the maximum mintable lease (86400s) past now
        cannot be a lease this scheduler minted on a
        correct clock: a skewed claimer clock (or corrupt
        row) otherwise blocks the job effectively forever
        (prod9-a). It reads as expired, exactly as a lease
        whose window has passed; a plausible live lease
        still blocks."""
        now = self._now() if now is None else now
        if isinstance(claim_until, (int, float)) \
                and not isinstance(claim_until, bool) \
                and _is_finite_number(claim_until) \
                and now < claim_until <= now + 86400:
            return float(claim_until)
        return None

    def _live_lease(self, job_id: str):
        """Live claim lease expiry for a job, or None. Pause/
        resume/skip/edit preserve it: clearing it while a run
        is in flight lets resume+tick fire a concurrent
        duplicate of the same occurrence."""
        row = self._conn.execute(
            "SELECT claim_until FROM jobs WHERE id=?",
            (job_id,)).fetchone()
        claim_until = row[0] if row else None
        return self._lease_expiry(claim_until)

    @staticmethod
    def _occurrence_key(job: Job) -> str:
        pending = getattr(job, "_pending_watch_state", None)
        return (f"{job.next_run!r}|"
                f"{pending if pending is not None else job.watch_state or ''}")

    def _mark_attempt_started(self, job: Job) -> bool:
        """Journal that the runner is about to execute
        this occurrence, guarded by the claim token.

        This is the hard-kill boundary (prod16-a): a
        crash after claim but before this mark never
        ran, so lease-expiry takeover refires it
        (prod4-a/crazy73 recovery); a crash after it
        may have landed a side effect, so the next
        tick resolves landed-unknown instead of
        duplicating it."""
        token = getattr(job, "_claim_token", None)
        if not token:
            return False
        with self._lock:
            cur = self._conn.execute(
                "UPDATE jobs SET attempt_key=? "
                "WHERE id=? AND status='active' "
                "AND claim_token=?",
                (self._occurrence_key(job), job.id, token))
            self._conn.commit()
            return cur.rowcount > 0

    def _attempt_state(self, job_id: str):
        """Raw attempt-journal state on the row.

        (claim_until, attempt_key, claim_corrupt,
        attempt_present, discard_claim, discard_key).
        claim_until/attempt_key are the usable typed
        values; the flags remember present-but-corrupt
        journal halves (non-numeric claim, non-text
        attempt key) so they resolve visibly instead of
        reading as "never started" and refiring a side
        effect that may already have landed (prod18-a).
        The discard pair is a started attempt a mutation
        discarded while its lease was still live: its
        outcome may still record, so the unknown notice
        waits for lease expiry (sweep) or completion
        (which clears it) instead of firing immediately
        beside the completion notice."""
        with self._lock:
            row = self._conn.execute(
                "SELECT claim_until, attempt_key, "
                "discard_claim_until, discard_attempt_key "
                "FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            return None, None, False, False, None, None
        claim_ok = isinstance(row[0], (int, float)) \
            and not isinstance(row[0], bool) \
            and _is_finite_number(row[0])
        attempt_key = row[1] if isinstance(
            row[1], str) and row[1] else None
        return (float(row[0]) if claim_ok else None,
                attempt_key,
                row[0] is not None and not claim_ok,
                row[1] is not None and row[1] != "",
                row[2], row[3])

    def _attempt_evidence(self, job_id: str):
        """(standing claim_until, attempt_key) on the row.

        Mutations read both inside their write transaction:
        the pair is the hard-kill evidence, and a mutation
        that clears one half or orphans the other by
        shifting the occurrence lets the next tick refire
        a side effect that may already have landed."""
        claim_until, attempt_key = \
            self._attempt_state(job_id)[:2]
        return claim_until, attempt_key

    @staticmethod
    def _lease_unknown(claim_until, claim_corrupt,
                       now: float) -> bool:
        """Lease expired, implausible-future, or corrupt:
        no live run can still be guarded by it."""
        if claim_corrupt:
            return True
        return claim_until is not None and not (
            now <= claim_until <= now + 86400)

    def _attempt_unknown_evidence(
            self, job: Job, claim_until, attempt_key,
            now: float, claim_corrupt: bool = False,
            attempt_present: bool = False,
            orphan_counts: bool = False) -> bool:
        if not self._lease_unknown(
                claim_until, claim_corrupt, now):
            return False
        # A started attempt on this exact occurrence is
        # landed-unknown evidence. A tokenless/unstarted
        # expired or far-future lease is the corrupt/
        # skewed/never-ran row prod4-a/prod9-a unblock by
        # takeover-and-run; treating it as an attempt
        # would lose a job that never ran. A present but
        # unreadable attempt key cannot prove it belongs
        # to a different occurrence, so it counts too;
        # a readable key for a superseded occurrence is
        # an orphan: the new occurrence may run, with
        # the prior unknown outcome surfaced (tick), or
        # counts here when the caller is discarding the
        # occurrence anyway (orphan_counts).
        if attempt_key == self._occurrence_key(job):
            return True
        if attempt_present and attempt_key is None:
            return True
        return orphan_counts and attempt_present

    def _prior_attempt_unknown(self, job: Job,
                               now: float,
                               orphan_counts: bool = False
                               ) -> bool:
        (claim_until, attempt_key, claim_corrupt,
         attempt_present) = self._attempt_state(job.id)[:4]
        return self._attempt_unknown_evidence(
            job, claim_until, attempt_key, now,
            claim_corrupt=claim_corrupt,
            attempt_present=attempt_present,
            orphan_counts=orphan_counts)

    def _started_attempt(self, job: Job, claim_until,
                         attempt_key,
                         claim_corrupt: bool = False
                         ) -> bool:
        """Runner started this occurrence and no outcome
        has recorded yet (live lease included)."""
        return (claim_until is not None or claim_corrupt) \
            and attempt_key == self._occurrence_key(job)

    def _discard_started_attempt(
            self, job_before: Job, claim_until,
            attempt_key, claim_corrupt: bool,
            now: float) -> bool:
        """A mutation is discarding a started attempt.

        Caller holds the write transaction and has made
        its main update; returns True when the caller
        must notify outcome-unknown after commit. A
        lease already unknown notifies now (prod17-a).
        A still-live lease may yet record its outcome:
        stash the evidence on the row instead, so death
        before the outcome surfaces it at lease expiry
        (sweep) and completion clears it silently beside
        its own notice (prod18-a: cancel/skip/reschedule
        during the run then hard kill erased it)."""
        if not self._started_attempt(
                job_before, claim_until, attempt_key,
                claim_corrupt):
            return False
        if self._lease_unknown(
                claim_until, claim_corrupt, now):
            return True
        stash_claim, _stash_key = \
            self._attempt_state(job_before.id)[4:]
        with self._lock:
            self._conn.execute(
                "UPDATE jobs SET discard_claim_until=?, "
                "discard_attempt_key=? WHERE id=?",
                (claim_until, attempt_key, job_before.id))
        # An earlier discarded attempt still pending:
        # its notice flushes now rather than being
        # overwritten by this newer stash.
        return stash_claim is not None

    def _sweep_discarded_attempts(self, now: float) -> None:
        """Surface discarded started attempts whose lease
        expired without an outcome recording, exactly
        once across instances (guarded clear wins)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, goal, discard_claim_until, "
                "discard_attempt_key, claim_until "
                "FROM jobs WHERE "
                "discard_claim_until IS NOT NULL "
                "LIMIT 100").fetchall()
        for (job_id, goal, stash_claim, stash_key,
             claim_until) in rows:
            # The stash snapshots the lease at discard
            # time; the run's heartbeat may have renewed
            # the standing lease since, so a live standing
            # lease also means the outcome may still
            # record and the notice must wait.
            if self._lease_expiry(stash_claim, now) \
                    is not None or \
                    self._lease_expiry(claim_until, now) \
                    is not None:
                continue
            with self._lock:
                cur = self._conn.execute(
                    "UPDATE jobs SET "
                    "discard_claim_until=NULL, "
                    "discard_attempt_key=NULL WHERE id=? "
                    "AND discard_claim_until IS ? "
                    "AND discard_attempt_key IS ?",
                    (job_id, stash_claim, stash_key))
                self._conn.commit()
            if cur.rowcount:
                from types import SimpleNamespace
                self._notify_unknown_attempt_discarded(
                    SimpleNamespace(
                        goal=self._row_text(goal, 4000)))

    def _notify_unknown_attempt_discarded(
            self, job: Job) -> None:
        """A mutation that discards/reschedules the
        occurrence (cancel, skip, schedule edit, resume
        past the end bound) over a started attempt whose
        outcome is unknown must not erase that evidence
        silently: the side effect may already have
        landed, and only the user can check."""
        goal = _safe_text(job.goal, 500)
        self._notify_safe(
            f"Scheduled task outcome unknown: {goal}",
            "previous run outcome unknown after "
            "restart/hard kill; it may already have "
            "happened. Your change was applied; check "
            "whether it already happened before "
            "re-creating it")

    def _landed_unknown_result(self, job: Job, now: float,
                               trigger: str) -> dict:
        """Resolve a claimed occurrence whose previous
        attempt died without recording an outcome."""
        goal = _safe_text(job.goal, 500)
        detail = ("previous run outcome unknown after "
                  "restart/hard kill; not refiring this "
                  "occurrence to avoid a duplicate")
        if not self._advance(job, now, "landed_unknown"):
            return {"job": job.id, "goal": goal,
                    "status": "superseded",
                    "detail": detail, "trigger": trigger}
        self._notify_safe(
            f"Scheduled task outcome unknown: {goal}",
            detail + "; check whether it already "
            "happened before re-creating it")
        return {"job": job.id, "goal": goal,
                "status": "landed_unknown",
                "detail": detail, "trigger": trigger}

    def _prune_terminal(self) -> int:
        """Bounded terminal retention: keep the newest
        _MAX_TERMINAL_JOBS done/cancelled/etc rows; active
        and paused jobs are never pruned."""
        with self._lock:
            count = self._conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE status NOT IN "
                "('active','paused') AND "
                "discard_claim_until IS NULL").fetchone()[0]
            if int(count or 0) <= _MAX_TERMINAL_JOBS:
                return 0
            cur = self._conn.execute(
                "DELETE FROM jobs WHERE status NOT IN "
                "('active','paused') AND "
                "discard_claim_until IS NULL AND id NOT IN "
                "(SELECT id FROM jobs WHERE status NOT IN "
                "('active','paused') AND "
                "discard_claim_until IS NULL ORDER BY "
                "(typeof(coalesce(last_run, created_at)) "
                "IN ('integer','real')) DESC, "
                "coalesce(last_run, created_at) DESC, "
                "rowid DESC LIMIT ?)",
                (_MAX_TERMINAL_JOBS,))
            self._conn.commit()
            return cur.rowcount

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
                job.daily_time, now,
                getattr(job, "tz_name", "") or
                self.timezone_name)
        elif job.kind == "weekly":
            job.next_run = _next_weekly(
                job.weekday, job.daily_time, now,
                getattr(job, "tz_name", "") or
                self.timezone_name)
        elif job.kind == "monthly":
            job.next_run = _next_monthly(
                job.month_day, job.daily_time, now,
                getattr(job, "tz_name", "") or
                self.timezone_name)
        elif job.kind == "yearly":
            job.next_run = _next_yearly(
                job.month, job.month_day, job.daily_time, now,
                getattr(job, "tz_name", "") or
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
        # the returned job matches the row exactly.  A job is
        # born active; pause is a later explicit transition.
        job.status, job.paused_at = "active", None
        job.retry_count, job.retry_after = 0, None
        job.runs_done = 0
        job.last_run, job.last_status = None, ""
        if job.kind != "watch_file":
            job.watch_state = ""
        self._schedule_next(job, now)
        if getattr(job, "ends_at", None) is not None and \
                job.next_run is not None and \
                job.next_run > job.ends_at:
            raise ValueError(
                "job ends before its first occurrence")
        # Dedupe identical active jobs (A-H4 duplicate schedule).
        with self._lock:
            created = self._create_locked(job)
            self._prune_terminal()
            return created

    def _find_duplicate(self, job: Job,
                        exclude_id: Optional[str] = None
                        ) -> Optional[Job]:
        candidate = _job_identity(job)
        # SQL prefilter on identity fields that compare exactly
        # in SQL (daily_time normalises "9:5"->"09:05", so it
        # stays a Python check); identity remains exact.
        # Only identity columns are read and no Job is built
        # per candidate: at ~900 same-kind jobs _row_job
        # construction dominated create.  Coercions mirror
        # _row_job exactly (caps, ends_at epoch), goal is
        # compared first, and the full Job is materialised
        # only for the one duplicate actually returned.
        rows = self._conn.execute(
            "SELECT id,goal,toggle,kind,missed_policy,next_run,"
            "daily_time,weekday,month_day,month,"
            "interval_seconds,watch_path,tz_name,ends_at,"
            "max_runs FROM jobs "
            "WHERE status IN ('active','paused') AND kind=? "
            "AND weekday IS ?"
            " AND month_day IS ? AND interval_seconds IS ?"
            " AND COALESCE(watch_path,'')=?"
            " AND (?!='once' OR next_run IS ?)",
            (job.kind, job.weekday, job.month_day,
             job.interval_seconds, job.watch_path or "",
             job.kind, job.next_run)).fetchall()
        for row in rows:
            (job_id, goal, toggle, kind, missed, next_run,
             daily, weekday, month_day, month, interval,
             watch, tz_name, ends_at, max_runs) = row
            if self._row_text(job_id, 128) == exclude_id:
                continue
            if _normalise_goal(
                    self._row_text(goal, 4000)) != candidate[0]:
                continue
            kind_text = self._row_text(kind, 64)
            identity = (
                candidate[0], kind_text,
                self._row_text(toggle, 64),
                self._row_text(missed, 64),
                next_run if kind_text == "once" else None,
                _daily_identity(self._row_text(daily, 64)),
                weekday, month_day, month, interval,
                self._row_text(watch, 8192) or "",
                self._row_text(tz_name, 128) or "",
                self._row_epoch(ends_at), max_runs)
            if identity == candidate:
                # Fetch by the raw stored id: the coerced id
                # _row_job reports may be truncated, and a
                # lookup by it could miss the very row that
                # matched.
                full = self._conn.execute(
                    f"SELECT {self._JOB_COLS} FROM jobs "
                    "WHERE id=?", (job_id,)).fetchone()
                return self._row_job(full) if full else None
        return None

    def _create_locked(self, job: Job) -> Job:
        # Cross-process create race (crazy110): the
        # in-process lock cannot stop two JARVIS processes
        # both passing the dedupe check and inserting the
        # same job twice.  BEGIN IMMEDIATE takes the write
        # lock before the check, so check+insert is one
        # outcome.  busy_timeout lets the loser wait, then
        # see the winner's row as its duplicate.
        self._conn.execute("PRAGMA busy_timeout=5000")
        _began = False
        try:
            self._conn.execute("BEGIN IMMEDIATE")
            _began = True
        except sqlite3.Error as exc:
            if not self._conn.in_transaction:
                # Locked/closed/disk failure: proceeding
                # without the write lock reopens the duplicate
                # race BEGIN IMMEDIATE exists to close.
                raise
            log.warning("scheduler create inside existing "
                        "transaction (%s)", type(exc).__name__)
            _began = False  # already in a transaction
        try:
            return self._create_txn(job)
        finally:
            if _began and self._conn.in_transaction:
                self._conn.rollback()

    def _create_txn(self, job: Job) -> Job:
        duplicate = self._find_duplicate(job)
        if duplicate is not None:
            duplicate.duplicate = True  # type: ignore[attr-defined]
            return duplicate
        # Bounded: an unbounded active set makes every tick and
        # panel list materialise it. Duplicates above still
        # resolve at the cap; only genuinely new jobs refuse.
        row = self._conn.execute(
            "SELECT COUNT(*) FROM jobs "
            "WHERE status IN ('active','paused')"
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
                "month_day,tz_name,month,ends_at,max_runs,"
                "runs_done) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (job.id, job.goal, job.toggle, job.kind, job.run_at,
                 job.interval_seconds, job.daily_time, job.watch_path,
                 job.missed_policy, job.next_run, job.last_run,
                 job.last_status, job.status, job.watch_state,
                 job.created_at, job.weekday, 0, None,
                 job.month_day,
                 getattr(job, "tz_name", "") or "",
                 getattr(job, "month", None),
                 getattr(job, "ends_at", None),
                 getattr(job, "max_runs", None), 0))
            self._conn.commit()
        except sqlite3.IntegrityError as exc:
            self._conn.rollback()
            raise ValueError("job id already exists") from exc
        return job

    _UPDATABLE = ("goal", "toggle", "kind", "run_at",
                  "interval_seconds", "daily_time", "weekday",
                  "month_day", "missed_policy", "watch_path",
                  "tz_name", "month", "ends_at", "max_runs")

    def update(self, job_id: str, **fields) -> Optional[Job]:
        """Edit an active job in place (goal/time/kind/toggle).

        Unknown fields raise (a typo must not read as a
        successful edit); None means "leave unchanged" for
        caller compatibility. The whole read-modify-write is
        under the lock with a status guard. An edit during a
        run invalidates the runner's claim token (its outcome
        lands as superseded, never overwriting the edit) but
        keeps the claim lease, so the edited job cannot fire
        again while the old run is still executing."""
        if len(fields) > 32:
            raise ValueError("too many job fields")
        unknown = set(fields) - set(self._UPDATABLE)
        if unknown:
            raise ValueError(
                f"unknown job field(s): {sorted(unknown)}")
        if not isinstance(job_id, str) or len(job_id) > 128:
            return None
        with self._write_txn():
            job = self.get(job_id)
            if job is None or job.status not in (
                    "active", "paused"):
                return None
            (claim_until, attempt_key, claim_corrupt) = \
                self._attempt_state(job_id)[:3]
            live_lease = self._lease_expiry(claim_until)
            # Judged on the pre-edit occurrence: a goal-only
            # edit is the same occurrence, so its unknown
            # attempt evidence must survive whole; a schedule
            # edit creates a new occurrence and discards a
            # started attempt only visibly (below).
            import copy as _copy
            job_before = _copy.copy(job)
            schedule_fields = ("kind", "run_at",
                               "interval_seconds", "daily_time",
                               "weekday", "month_day",
                               "watch_path", "tz_name", "month")
            before = tuple(getattr(job, k)
                           for k in schedule_fields)
            _old_kind = job.kind
            for key in self._UPDATABLE:
                if key in fields and fields[key] is not None:
                    setattr(job, key, fields[key])
            if job.kind != _old_kind:
                # A kind change drops schedule fields the new
                # kind does not use (yearly -> daily kept
                # month/month_day, polluting identity/dedupe
                # against a fresh daily job). Fields the
                # caller passed explicitly are kept; tz_name
                # is a job preference and always survives.
                _relevant = {
                    "once": {"run_at"},
                    "interval": {"interval_seconds", "run_at"},
                    "daily": {"daily_time"},
                    "weekly": {"daily_time", "weekday"},
                    "monthly": {"daily_time", "month_day"},
                    "yearly": {"daily_time", "month_day",
                               "month"},
                    "watch_file": {"watch_path"},
                }.get(job.kind, set())
                for _f in schedule_fields:
                    if _f in ("kind", "tz_name") \
                            or _f in _relevant \
                            or fields.get(_f) is not None:
                        continue
                    setattr(job, _f, "" if _f in (
                        "daily_time", "watch_path") else None)
            _validate_job_fields(job)
            _validate_kind_requirements(job)
            if getattr(job, "max_runs", None) is not None and \
                    job.max_runs <= getattr(job, "runs_done", 0):
                raise ValueError(
                    "max_runs already reached; cancel instead")
            schedule_changed = tuple(
                getattr(job, k)
                for k in schedule_fields) != before
            if schedule_changed:
                # Only a schedule change reschedules: a
                # goal-only edit must not skip today's due
                # run, consume a pending file change, or
                # clear backoff.
                self._schedule_next(job, self._now())
                job.retry_count, job.retry_after = 0, None
            if getattr(job, "ends_at", None) is not None and \
                    job.next_run is not None and \
                    job.next_run > job.ends_at:
                raise ValueError(
                    "job ends before its next occurrence")
            if self._find_duplicate(job, exclude_id=job.id) \
                    is not None:
                raise ValueError(
                    "edit would duplicate another active job")
            started_before = schedule_changed and \
                self._started_attempt(
                    job_before, claim_until, attempt_key,
                    claim_corrupt)
            if started_before:
                # New occurrence over a started attempt:
                # evidence moves to the discard stash (or
                # an immediate notice); the live lease
                # stays so the new occurrence cannot fire
                # beside the still-running old attempt.
                write_lease, write_attempt = live_lease, None
            elif schedule_changed:
                write_lease, write_attempt = \
                    live_lease, attempt_key
            else:
                # Same occurrence: preserve the standing
                # lease whole, expired included, or the
                # next tick refires a landed-unknown run.
                write_lease, write_attempt = \
                    claim_until, attempt_key
            cur = self._conn.execute(
                "UPDATE jobs SET goal=?,toggle=?,kind=?,run_at=?,"
                "interval_seconds=?,daily_time=?,watch_path=?,"
                "missed_policy=?,next_run=?,weekday=?,watch_state=?,"
                "month_day=?,retry_count=?,retry_after=?,"
                "tz_name=?,month=?,ends_at=?,max_runs=?,"
                "claim_token=NULL,claim_until=?,attempt_key=? "
                "WHERE id=? AND status IN "
                "('active','paused')",
                (job.goal, job.toggle, job.kind, job.run_at,
                 job.interval_seconds, job.daily_time, job.watch_path,
                 job.missed_policy, job.next_run, job.weekday,
                 job.watch_state, job.month_day, job.retry_count,
                 job.retry_after,
                 getattr(job, "tz_name", "") or "",
                 getattr(job, "month", None),
                 getattr(job, "ends_at", None),
                 getattr(job, "max_runs", None),
                 write_lease, write_attempt, job.id))
            notify_discarded = cur.rowcount and \
                started_before and \
                self._discard_started_attempt(
                    job_before, claim_until, attempt_key,
                    claim_corrupt, self._now())
            self._conn.commit()
            if cur.rowcount == 0:
                return None
            if notify_discarded:
                self._notify_unknown_attempt_discarded(
                    job_before)
            return job

    def snooze(self, job_id: str,
               delay_seconds: float) -> Optional[Job]:
        """Delay the next occurrence (positive only)."""
        if isinstance(delay_seconds, bool) \
                or not isinstance(delay_seconds, (int, float)) \
                or not _is_finite_number(delay_seconds) \
                or not 1 <= float(delay_seconds) \
                <= 366 * 86400:
            raise ValueError("snooze delay out of range")
        return self.shift_next(job_id, delay_seconds)

    def shift_next(self, job_id: str,
                   delay_seconds: float) -> Optional[Job]:
        """Shift the next occurrence, preserving schedule.

        Snoozing a recurring job shifts only its next_run;
        converting it to a one-shot (the old conversation
        behaviour) silently killed the recurrence after one
        firing. _advance recomputes the following occurrence
        from the unchanged schedule fields, so the cadence
        resumes. Returns None for a missing/inactive job or
        a watcher (no timed occurrence to delay). A negative
        delay is an earlier-move (crazy231: "ek tas aadhi
        kar"), never into the past; snooze() itself stays
        positive-only."""

        if isinstance(delay_seconds, bool) \
                or not isinstance(delay_seconds, (int, float)) \
                or not _is_finite_number(delay_seconds) \
                or float(delay_seconds) == 0 \
                or not -366 * 86400 <= float(delay_seconds) \
                <= 366 * 86400:
            raise ValueError("snooze delay out of range")
        if not isinstance(job_id, str) or len(job_id) > 128:
            return None
        with self._write_txn():
            job = self.get(job_id)
            if job is None or job.status not in (
                    "active", "paused") \
                    or job.kind == "watch_file" \
                    or job.next_run is None:
                return None
            claim_until, _attempt = \
                self._attempt_evidence(job_id)
            old_key = self._occurrence_key(job)
            # Extending a paused timer grows its frozen
            # remaining time; max(now, ...) would erase it.
            _base231 = (job.next_run
                        if job.status == "paused" else
                        max(self._now(), job.next_run))
            if float(delay_seconds) < 0 and (
                    (job.status != "paused" and
                     _base231 + float(delay_seconds)
                     <= self._now())
                    or (job.status == "paused" and
                        job.paused_at is not None and
                        _base231 + float(delay_seconds)
                        <= job.paused_at)):
                raise ValueError(
                    "earlier move would land in the past")
            job.next_run = _base231 + float(delay_seconds)
            _check_epoch(job.next_run, "job next_run")
            if getattr(job, "ends_at", None) is not None and \
                    job.next_run > job.ends_at:
                raise ValueError(
                    "snooze would pass the job's end date")
            job.retry_count, job.retry_after = 0, None
            if self._find_duplicate(job, exclude_id=job.id) \
                    is not None:
                raise ValueError(
                    "snooze would duplicate another active job")
            # Same occurrence, moved: the standing lease
            # (expired included) and the attempt journal
            # move with it, rebound to the shifted
            # occurrence, or a landed-unknown attempt
            # refires at the snoozed time.
            cur = self._conn.execute(
                "UPDATE jobs SET next_run=?,retry_count=0,"
                "retry_after=NULL,claim_token=NULL,"
                "claim_until=?,attempt_key=CASE "
                "WHEN attempt_key=? THEN ? "
                "ELSE attempt_key END "
                "WHERE id=? AND status IN "
                "('active','paused')",
                (job.next_run, claim_until, old_key,
                 self._occurrence_key(job), job.id))
            self._conn.commit()
            if cur.rowcount == 0:
                return None
            return job

    def skip_next(self, job_id: str) -> Optional[Job]:
        """Skip exactly the next occurrence (crazy78).

        The recurrence, id and history survive; a skipped
        occurrence is not a firing, so it does not consume
        max_runs.  Skipping past ends_at (or a one-shot's
        only occurrence) ends the job.  Paused/watcher jobs
        have no live occurrence to skip."""
        if not isinstance(job_id, str) or len(job_id) > 128:
            return None
        with self._write_txn():
            job = self.get(job_id)
            if job is None or job.status != "active" \
                    or job.kind == "watch_file" \
                    or job.next_run is None:
                return None
            _validate_job_fields(job)
            _validate_kind_requirements(job)
            (claim_until, attempt_key, claim_corrupt) = \
                self._attempt_state(job_id)[:3]
            live_lease = self._lease_expiry(claim_until)
            import copy as _copy
            job_before = _copy.copy(job)
            started_before = self._started_attempt(
                job, claim_until, attempt_key, claim_corrupt)
            tz = getattr(job, "tz_name", "") or self.timezone_name
            now = self._now()
            # Skip advances past now: an overdue job skipped
            # by one occurrence was still overdue and fired
            # immediately, the opposite of skipping. Ends/
            # max_runs are re-checked below on the result.
            if job.kind == "once":
                job.status, job.next_run = "done", None
            elif job.kind == "interval":
                if job.next_run <= now:
                    steps = int(
                        (now - job.next_run)
                        // job.interval_seconds) + 1
                    job.next_run += steps * job.interval_seconds
                else:
                    job.next_run += job.interval_seconds
            else:
                def _advance_once(value):
                    if job.kind == "daily":
                        return _next_daily(
                            job.daily_time, value, tz)
                    if job.kind == "weekly":
                        return _next_weekly(
                            job.weekday, job.daily_time,
                            value, tz)
                    if job.kind == "monthly":
                        return _next_monthly(
                            job.month_day, job.daily_time,
                            value, tz)
                    return _next_yearly(
                        job.month, job.month_day,
                        job.daily_time, value, tz)
                job.next_run = _advance_once(job.next_run)
                for _ in range(10000):
                    if job.next_run > now:
                        break
                    job.next_run = _advance_once(job.next_run)
            if job.next_run is not None and (
                    (getattr(job, "ends_at", None) is not None
                     and job.next_run > job.ends_at)
                    or (getattr(job, "max_runs", None) is not None
                        and getattr(job, "runs_done", 0)
                        >= job.max_runs)):
                job.status, job.next_run = "done", None
            job.retry_count, job.retry_after = 0, None
            if started_before:
                write_lease, write_attempt = live_lease, None
            else:
                write_lease, write_attempt = \
                    live_lease, attempt_key
            cur = self._conn.execute(
                "UPDATE jobs SET next_run=?,status=?,"
                "retry_count=0,retry_after=NULL,"
                "claim_token=NULL,claim_until=?,attempt_key=? "
                "WHERE id=? AND status='active'",
                (job.next_run, job.status, write_lease,
                 write_attempt, job.id))
            notify_discarded = cur.rowcount and \
                started_before and \
                self._discard_started_attempt(
                    job_before, claim_until, attempt_key,
                    claim_corrupt, now)
            self._conn.commit()
            if notify_discarded:
                self._notify_unknown_attempt_discarded(
                    job_before)
            return job if cur.rowcount else None

    # Job dataclass field order; init migrates every column in,
    # so explicit selection is safe on old databases too.
    _JOB_COLS = ("goal,toggle,kind,run_at,interval_seconds,"
                 "daily_time,watch_path,missed_policy,id,next_run,"
                 "last_run,last_status,status,watch_state,"
                 "created_at,weekday,month_day,retry_count,"
                 "retry_after,tz_name,month,paused_at,ends_at,max_runs,runs_done")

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
         retry_after, tz_name, month, paused_at, ends_at,
         max_runs, runs_done) = row
        # Cosmetic fields coerce; identity/schedule fields keep
        # raw values so runnable-validation can quarantine a
        # corrupt row instead of silently rescheduling it.
        _rt = self._row_text
        _re = self._row_epoch
        created_at = _re(created)
        if created_at is None or not (
                _EPOCH_MIN <= created_at <= _EPOCH_MAX):
            created_at = min(max(time.time(), _EPOCH_MIN),
                             _EPOCH_MAX)
        if isinstance(retry_count, bool) \
                or not isinstance(retry_count, int):
            retry_count = 0
        return Job(
            _rt(goal, 4000), _rt(toggle, 64),
            _rt(kind, 64), run_at, interval,
            _rt(daily, 64), _rt(watch, 8192),
            _rt(missed, 64),
            _rt(job_id, 128), next_run,
            _re(last_run),
            _rt(last_status, 400),
            _rt(status, 64),
            _rt(watch_state, 1024), created_at,
            weekday, month_day,
            max(0, min(retry_count, 1_000_000)), retry_after,
            _rt(tz_name, 128), month,
            _re(paused_at),
            _re(ends_at), max_runs,
            runs_done if isinstance(runs_done, int)
            and not isinstance(runs_done, bool)
            and 0 <= runs_done <= 1_000_000 else 0)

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
        # Paused jobs are live (crazy45): hiding a paused
        # timer from every list made it uncancellable and
        # unresumable.  due() stays active-only.
        return self._jobs(
            "status IN ('active','paused')", limit=5000)

    def active_summary(self) -> dict:
        """Count/next/watchers for status polls in one aggregate
        query, instead of materialising every active Job row
        (the orb poll did that every few seconds)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*),"
                " MIN(CASE WHEN status='active' AND "
                "typeof(next_run) IN"
                " ('integer','real') THEN next_run END),"
                " COALESCE(SUM(kind='watch_file'), 0) FROM jobs"
                " WHERE status IN ('active','paused')"
            ).fetchone()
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
            active = self._jobs(
                "status IN ('active','paused')")
            row = self._conn.execute(
                "SELECT COUNT(*),"
                " COALESCE(SUM(status IN "
                "('active','paused')), 0) FROM jobs"
            ).fetchone()
            total = int(row[0] or 0)
            active_total = int(row[1] or 0)
            terminal = []
            if limit:
                sql = (f"SELECT {self._JOB_COLS} FROM jobs"
                       " WHERE status NOT IN "
                       "('active','paused')"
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
        with self._write_txn():
            job = self.get(job_id)
            (claim_until, attempt_key, claim_corrupt) = \
                self._attempt_state(job_id)[:3]
            started_before = bool(job) and \
                self._started_attempt(
                    job, claim_until, attempt_key,
                    claim_corrupt)
            cur = self._conn.execute(
                "UPDATE jobs SET status='cancelled',"
                " claim_token=NULL, claim_until=NULL,"
                " attempt_key=NULL, paused_at=NULL"
                " WHERE id=? AND status IN "
                "('active','paused')", (job_id,))
            notify_discarded = cur.rowcount > 0 and \
                started_before and \
                self._discard_started_attempt(
                    job, claim_until, attempt_key,
                    claim_corrupt, self._now())
            self._conn.commit()
            if cur.rowcount > 0:
                if notify_discarded:
                    self._notify_unknown_attempt_discarded(
                        job)
                self._prune_terminal()
            return cur.rowcount > 0

    def pause(self, job_id: str) -> Optional[Job]:
        """Pause a timed job (crazy45): it stops being due,
        remaining time freezes at next_run - paused_at, and
        resume shifts the occurrence by the paused span.
        Watchers have no occurrence to freeze."""
        if not isinstance(job_id, str):
            return None
        with self._write_txn():
            job = self.get(job_id)
            if job is None or job.status != "active" \
                    or job.kind == "watch_file" \
                    or job.next_run is None:
                return None
            job.status, job.paused_at = "paused", self._now()
            # Preserve the standing claim lease whole
            # (token cleared so the in-flight run's save
            # is superseded, lease kept so resume cannot
            # refire concurrently; an expired lease is
            # the landed-unknown evidence and clearing it
            # here refired the dead attempt on resume).
            standing_lease, _attempt = \
                self._attempt_evidence(job.id)
            # Live-lease snapshot inside the same write
            # transaction: a claim landing mid-pause waits
            # on the write lock and then finds the job
            # paused, never a cleared lease to fire under.
            live_lease = self._live_lease(job.id)
            if standing_lease is None:
                standing_lease = live_lease
            cur = self._conn.execute(
                "UPDATE jobs SET status='paused',paused_at=?,"
                "claim_token=NULL,claim_until=? "
                "WHERE id=? AND status='active'",
                (job.paused_at, standing_lease, job.id))
            self._conn.commit()
            return job if cur.rowcount else None

    def resume(self, job_id: str) -> Optional[Job]:
        """Resume a paused job, shifting its next occurrence
        (and a one-shot's run_at) by exactly the paused
        span, so remaining time is preserved."""
        if not isinstance(job_id, str):
            return None
        with self._write_txn():
            job = self.get(job_id)
            if job is None or job.status != "paused" \
                    or job.next_run is None:
                return None
            now = self._now()
            (claim_until, attempt_key, claim_corrupt) = \
                self._attempt_state(job_id)[:3]
            import copy as _copy
            job_before = _copy.copy(job)
            started_before = self._started_attempt(
                job_before, claim_until, attempt_key,
                claim_corrupt)
            old_key = self._occurrence_key(job)
            span = max(0.0, now - job.paused_at) \
                if job.paused_at else 0.0
            job.next_run += span
            if job.retry_after is not None:
                # Backoff freezes with the occurrence: an
                # unshifted retry_after in the past silently
                # shortened the backoff by the paused span.
                job.retry_after = min(
                    job.retry_after + span, _EPOCH_MAX)
            _check_epoch(job.next_run, "job next_run")
            if job.kind in ("once", "interval") \
                    and job.run_at is not None:
                job.run_at += span
            # Resuming past the end bound (crazy110): the
            # job ends honestly instead of returning active
            # with a next_run it may never fire at (snooze/
            # update already refuse this; resume was the
            # hole).  No firing, and the user is told.
            if getattr(job, "ends_at", None) is not None \
                    and job.next_run > job.ends_at:
                job.status, job.paused_at = "done", None
                job.next_run = None
                job.last_run, job.last_status = now, "ended"
                cur = self._conn.execute(
                    "UPDATE jobs SET status='done',"
                    "paused_at=NULL,next_run=NULL,last_run=?,"
                    "last_status='ended',claim_token=NULL,"
                    "claim_until=NULL,attempt_key=NULL "
                    "WHERE id=? AND status='paused'",
                    (now, job.id))
                notify_discarded = cur.rowcount and \
                    started_before and \
                    self._discard_started_attempt(
                        job_before, claim_until, attempt_key,
                        claim_corrupt, now)
                self._conn.commit()
                if notify_discarded:
                    self._notify_unknown_attempt_discarded(
                        job_before)
                if cur.rowcount:
                    self._notify_safe(
                        f"Scheduled task ended: "
                        f"{_safe_text(job.goal, 200)}",
                        "resume time end date ke baad tha, "
                        "isliye job khatam ho gaya, fire "
                        "nahi hua")
                    return job
                return None
            job.status, job.paused_at = "active", None
            # Same occurrence, shifted by the paused span:
            # rebind the attempt journal to the shifted
            # occurrence or it orphans and the dead
            # attempt refires after resume.
            cur = self._conn.execute(
                "UPDATE jobs SET status='active',"
                "paused_at=NULL,next_run=?,run_at=?,"
                "retry_after=?,attempt_key=CASE "
                "WHEN attempt_key=? THEN ? "
                "ELSE attempt_key END "
                "WHERE id=? AND status='paused'",
                (job.next_run, job.run_at,
                 job.retry_after, old_key,
                 self._occurrence_key(job), job.id))
            self._conn.commit()
            return job if cur.rowcount else None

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
                    " retry_count=?, retry_after=?, runs_done=?,"
                    " claim_token=NULL, claim_until=NULL,"
                    " attempt_key=NULL"
                    " WHERE id=? AND status='active'"
                    " AND claim_token=?",
                    (job.next_run, job.last_run, job.last_status,
                     job.status, job.watch_state, job.retry_count,
                     job.retry_after,
                     getattr(job, "runs_done", 0), job.id, token))
            else:
                cur = self._conn.execute(
                    "UPDATE jobs SET next_run=?, last_run=?,"
                    " last_status=?, status=?, watch_state=?,"
                    " retry_count=?, retry_after=?, runs_done=?,"
                    " claim_token=NULL, claim_until=NULL,"
                    " attempt_key=NULL"
                    " WHERE id=? AND status='active'"
                    " AND claim_token IS NULL",
                    (job.next_run, job.last_run, job.last_status,
                     job.status, job.watch_state, job.retry_count,
                     job.retry_after,
                     getattr(job, "runs_done", 0), job.id))
            self._conn.commit()
            return cur.rowcount > 0

    def _claim(self, job: Job, now: float) -> bool:
        """Atomic cross-process claim: the in-process run lock
        cannot stop a second JARVIS process (panel + daemon, or
        a stale instance) firing the same due job. Exactly-once
        for external side effects is impossible in general; the
        lease (renewed by heartbeat during long runs) makes
        double-fire require a crash mid-run plus lease expiry,
        and that state is visible in the row.

        Occurrence-exact (prod16-a): the claim also requires
        the row to still be the candidate this tick read --
        same goal/kind/schedule/next_run/watch_state/
        retry_after. A tick that read its candidates, then
        waited (validation, fingerprint, GIL) while a peer
        ran and advanced the job, edited its goal, or put
        it in retry backoff, used to claim the *new* row
        the moment the peer's lease cleared: tomorrow's
        daily occurrence fired today, the old goal ran
        after the edit, backoff was ignored. Text guards
        mirror _row_job's caps so a corrupt over-long row
        still claims for quarantine."""
        token = uuid.uuid4().hex
        with self._lock:
            until = now + self._lease()
            cur = self._conn.execute(
                "UPDATE jobs SET claim_token=?, claim_until=?, "
                "attempt_key=NULL"
                " WHERE id=? AND status='active'"
                " AND (claim_until IS NULL OR claim_until<?"
                " OR claim_until>?)"
                " AND (typeof(goal)<>\'text\' OR coalesce(substr(goal,1,4000),\'\')=?)"
                " AND (typeof(toggle)<>\'text\' OR coalesce(substr(toggle,1,64),\'\')=?)"
                " AND (typeof(kind)<>\'text\' OR coalesce(substr(kind,1,64),\'\')=?)"
                " AND (typeof(missed_policy)<>\'text\' OR coalesce(substr(missed_policy,1,64),\'\')=?)"
                " AND next_run IS ? AND retry_after IS ?"
                " AND (typeof(watch_state)<>\'text\' OR coalesce(substr(watch_state,1,1024),\'\')=?)"
                " AND (typeof(watch_path)<>\'text\' OR coalesce(substr(watch_path,1,8192),\'\')=?)"
                " AND (typeof(daily_time)<>\'text\' OR coalesce(substr(daily_time,1,64),\'\')=?)"
                " AND weekday IS ? AND month_day IS ?"
                " AND month IS ? AND interval_seconds IS ?"
                " AND run_at IS ?"
                " AND (typeof(tz_name)<>\'text\' OR coalesce(substr(tz_name,1,128),\'\')=?)",
                (token, until, job.id, now, now + 86400,
                 job.goal, job.toggle, job.kind,
                 job.missed_policy, job.next_run,
                 getattr(job, "_retry_after_as_read",
                         job.retry_after),
                 job.watch_state or "",
                 job.watch_path or "", job.daily_time or "",
                 job.weekday, job.month_day,
                 getattr(job, "month", None),
                 job.interval_seconds, job.run_at,
                 getattr(job, "tz_name", "") or ""))
            self._conn.commit()
            if cur.rowcount > 0:
                job._claim_token = token  # type: ignore[attr-defined]
                # Track the lease value we own so a superseded
                # outcome can clear exactly this lease (never
                # a newer claim's) when the run ends.
                job._claim_until = until  # type: ignore[attr-defined]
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
                except Exception as exc:
                    # A transient clock failure must not silently
                    # stop lease renewal (double-fire risk):
                    # log and retry on the next interval.
                    log.warning(
                        "scheduler claim heartbeat clock failed: %s",
                        type(exc).__name__)
                    continue
                with self._lock:
                    # An edit/pause/resume/snooze/skip during
                    # the run nulls the token (so the outcome
                    # lands superseded) but preserves the
                    # lease. Renewing only on token match
                    # stopped renewal at that moment, so a run
                    # outliving the lease was double-fired
                    # concurrently by another instance
                    # (prod6-a). Renew the preserved lease
                    # too: token NULL + a lease still present
                    # + active means this run is the one the
                    # lease guards. A newer claim sets a token,
                    # cancel clears the lease, pause changes
                    # status -- none of those match.
                    # A wall-clock jump backwards during
                    # the run must never shorten the lease
                    # (prod10-a): heartbeat rewrote
                    # claim_until to the skewed past, the
                    # lease read expired on a correct
                    # clock, and a second instance fired
                    # the same occurrence concurrently.
                    # Renewal only ever extends; the
                    # preserved-lease branch still refuses
                    # a lease longer than any this run
                    # minted (a newer claim's).
                    bound = max(
                        until,
                        getattr(job, "_claim_until", 0) or 0)
                    cur = self._conn.execute(
                        "UPDATE jobs SET claim_until="
                        "MAX(COALESCE(claim_until,?),?)"
                        " WHERE id=? AND status='active'"
                        " AND (claim_token=?"
                        " OR (claim_token IS NULL"
                        " AND claim_until IS NOT NULL"
                        " AND typeof(claim_until)"
                        " IN ('integer','real')"
                        " AND claim_until<=?))",
                        (until, until, job.id, token, bound))
                    self._conn.commit()
                if cur.rowcount == 0:
                    return  # superseded; stop renewing
                job._claim_until = max(  # type: ignore[attr-defined]
                    until,
                    getattr(job, "_claim_until", 0) or 0)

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
                " claim_until=NULL, attempt_key=NULL "
                "WHERE id=?"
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
        # Corrupt read flags (2, NULL, text) matched neither
        # prune bucket and were retained forever. They are
        # unread until proven read: visible, and bounded by
        # the unread cap below.
        self._conn.execute(
            "UPDATE notifications SET read=0 "
            "WHERE read IS NULL OR read NOT IN (0, 1)")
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

    def _validate_not_stranded(self, job: Job,
                               now: float) -> None:
        """Tick-context stranded-row check (prod21-a).

        Separate from _validate_runnable: that seam is
        row validation with a one-argument contract, and
        threading the tick's ``now`` through it (prod21)
        broke every interleave that stands in for it --
        the stale-tick holdouts crashed with TypeError
        before the occurrence-exact claim could arbitrate
        (suite58). The tick applies this check itself,
        in the same quarantine path."""
        if job.kind not in ("once", "watch_file") \
                and isinstance(job.next_run, (int, float)) \
                and not isinstance(job.next_run, bool) \
                and job.next_run > now + 366 * 86400:
            # A recurring job's next occurrence is at
            # most one period (<=366d, the snooze cap)
            # out; further is clock-skew/corruption
            # stranding it silently for years. A once
            # job may legitimately be years out.
            raise ValueError(
                "recurring job next_run implausibly far")

    def _validate_runnable(self, job: Job,
                           now: float = None) -> None:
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
            if now is not None:
                self._validate_not_stranded(job, now)
        # Dry-run the recurrence so _advance cannot fail after
        # the runner already executed.
        if job.kind == "daily":
            _next_daily(job.daily_time, job.next_run,
                        getattr(job, "tz_name", "") or
                        self.timezone_name)
        elif job.kind == "weekly":
            _next_weekly(job.weekday, job.daily_time,
                         job.next_run,
                         getattr(job, "tz_name", "") or
                         self.timezone_name)
        elif job.kind == "monthly":
            _next_monthly(job.month_day, job.daily_time,
                          job.next_run,
                          getattr(job, "tz_name", "") or
                          self.timezone_name)
        elif job.kind == "yearly":
            _next_yearly(job.month, job.month_day,
                         job.daily_time, job.next_run,
                         getattr(job, "tz_name", "") or
                         self.timezone_name)

    def _sweep_unknown_status(self, now: float) -> List[dict]:
        """Rows in a status no code path produces or reads
        (corruption, a restore from another build, clock-
        skew 'running' leftovers) were invisible to list/
        due and stranded silently forever (prod21-a).
        Cancel each exactly once (the status-guarded
        update arbitrates concurrent ticks) with a visible
        notification; never execute it."""
        results = []
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, goal, status FROM jobs WHERE"
                " status NOT IN ('active','paused','done',"
                "'cancelled') OR status IS NULL"
                " ORDER BY COALESCE(next_run, created_at)"
                " LIMIT ?", (_MAX_JOBS_PER_TICK,)).fetchall()
        for job_id, goal, status in rows:
            with self._lock:
                cur = self._conn.execute(
                    "UPDATE jobs SET status='cancelled',"
                    " last_run=?, last_status=?,"
                    " claim_token=NULL, claim_until=NULL,"
                    " attempt_key=NULL WHERE id=?"
                    " AND status IS ?",
                    (now, "invalid: unknown job status",
                     job_id, status))
                self._conn.commit()
            if cur.rowcount:
                self._notify_safe(
                    f"Scheduled task invalid: {job_id}",
                    "unknown job status; job cancelled, "
                    "not run")
                results.append(
                    {"job": job_id,
                     "goal": _safe_text(goal, 200),
                     "status": "invalid",
                     "detail": "unknown job status"})
        return results

    def _run_due_locked(self, now: float) -> List[dict]:
        self._sweep_discarded_attempts(now)
        results: List[dict] = self._sweep_unknown_status(now)
        seen_identities = set()
        handled = 0
        deferred = False
        # Candidates: watchers (fingerprint decides), due timed
        # jobs, and corrupt timed rows (missing/non-numeric
        # next_run) so they quarantine instead of sitting
        # active forever. Timed jobs order before watchers so
        # a watcher backlog cannot starve reminders.
        # Implausible-future rows (inf/huge next_run, a
        # retry_after past the plausible epoch from clock
        # skew or corruption) never compare due, so the
        # due-only query stranded them silently forever
        # with no validation or notice (prod21-a). They
        # are candidates so _validate_runnable quarantines
        # them visibly; a legitimate far-future job inside
        # the plausible window stays untouched until due.
        candidates = self._jobs(
            "status='active' AND (kind='watch_file'"
            " OR typeof(next_run) NOT IN ('integer','real')"
            " OR next_run<=? OR next_run>?"
            " OR (retry_after IS NOT NULL AND"
            " (typeof(retry_after) NOT IN"
            " ('integer','real') OR retry_after>?))"
            " OR (run_at IS NOT NULL AND"
            " (typeof(run_at) NOT IN ('integer','real')"
            " OR run_at<? OR run_at>?))"
            " OR (ends_at IS NOT NULL AND"
            " (typeof(ends_at) NOT IN ('integer','real')"
            " OR ends_at<? OR ends_at>?))"
            " OR retry_after>?"
            " OR (kind NOT IN ('once','watch_file')"
            " AND next_run>?))",
            (now, _EPOCH_MAX, _EPOCH_MAX,
             _EPOCH_MIN, _EPOCH_MAX,
             _EPOCH_MIN, _EPOCH_MAX,
             now + 7 * 86400, now + 366 * 86400),
            order="(kind='watch_file'),"
                  " COALESCE(next_run, created_at)",
            limit=_MAX_ACTIVE_JOBS + 1)
        if len(candidates) > _MAX_ACTIVE_JOBS:
            deferred = True
            candidates = candidates[:_MAX_ACTIVE_JOBS]
        # One fingerprint per watched path per tick (crazy72):
        # N watchers on one file each read+hashed its 64KiB
        # prefix every tick.  The cache lives for this tick
        # only, so a change mid-tick is seen next tick exactly
        # as a watcher later in the same tick would have
        # raced it before.
        fingerprints: dict = {}
        for job in candidates:
            if handled >= _MAX_JOBS_PER_TICK:
                deferred = True
                break
            # Corrupt/absurd backoff (prod22-a): retry_after
            # is transient state minted at <=3600s, never
            # part of the schedule's identity. A finite
            # years-out value already reset visibly and ran
            # (prod21-a), but inf/text/negative quarantined
            # and cancelled the whole job, and a watcher
            # with an absurd finite value stranded silently
            # (its branch only ever waited). Normalise all
            # of them to the same reset-and-run; the value
            # as read is kept for the occurrence-exact
            # claim guard, and the clear+notice happen
            # after the claim, exactly once.
            _retry = job.retry_after
            if _retry is not None and (
                    isinstance(_retry, bool)
                    or not isinstance(_retry, (int, float))
                    or not _is_finite_number(_retry)
                    or _retry < _EPOCH_MIN
                    or _retry > now + 7 * 86400):
                job._retry_after_as_read = _retry  # type: ignore[attr-defined]
                job.retry_after = None
                job._clear_retry_after = True  # type: ignore[attr-defined]
            try:
                self._validate_runnable(job)
                self._validate_not_stranded(job, now)
            except ValueError as exc:
                _unknown = self._prior_attempt_unknown(
                    job, now, orphan_counts=True)
                if not self._claim(job, now):
                    results.append(
                        {"job": job.id,
                         "goal": _safe_text(job.goal, 200),
                         "status": "claimed_elsewhere"})
                    continue
                results.append(self._quarantine(
                        job, now,
                        f"invalid job ({type(exc).__name__})"))
                if _unknown:
                    self._notify_unknown_attempt_discarded(
                        job)
                handled += 1
                continue
            if job.kind != "watch_file" and (
                    (getattr(job, "ends_at", None) is not None
                     and job.next_run is not None
                     and job.next_run > job.ends_at)
                    or (getattr(job, "max_runs", None) is not None
                        and getattr(job, "runs_done", 0)
                        >= job.max_runs)):
                # Bound already passed (legacy/edit race):
                # end honestly, never fire past the bound.
                _unknown = self._prior_attempt_unknown(
                    job, now, orphan_counts=True)
                if not self._claim(job, now):
                    results.append(
                        {"job": job.id,
                         "goal": _safe_text(job.goal, 500),
                         "status": "claimed_elsewhere"})
                    continue
                handled += 1
                job.status, job.next_run = "done", None
                job.last_run, job.last_status = now, "ended"
                _saved = self._save(job)
                if _saved:
                    # Never a silent drop (crazy110).
                    self._notify_safe(
                        f"Scheduled task ended: "
                        f"{_safe_text(job.goal, 200)}",
                        "end/count bound pura ho gaya, "
                        "aage fire nahi hoga")
                if _saved and _unknown:
                    self._notify_unknown_attempt_discarded(
                        job)
                results.append(
                    {"job": job.id,
                     "goal": _safe_text(job.goal, 500),
                     "status": "ended" if _saved
                     else "superseded"})
                continue
            trigger = ""
            if job.kind == "watch_file":
                if job.retry_after and job.retry_after > now:
                    continue  # backoff applies to watchers too
                if job.watch_path not in fingerprints:
                    fingerprints[job.watch_path] = \
                        _fingerprint(job.watch_path)
                current = fingerprints[job.watch_path]
                if current.startswith("unreadable:"):
                    # No evidence of a content change: firing
                    # here (chmod, parent-dir permission, a
                    # transient ACL) ran the job for a
                    # non-change and consumed the state, so
                    # access returning fired it again. The
                    # stored fingerprint stands; when the file
                    # is readable/missing again the comparison
                    # below decides honestly.
                    continue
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
            elif job.retry_after and now < job.retry_after \
                    <= now + 7 * 86400:
                continue  # backoff: queued job must not refire/spam
            else:
                if job.retry_after \
                        and job.retry_after > now + 7 * 86400:
                    # Backoff is minted at <=3600s; a
                    # retry_after years out is clock skew
                    # or corruption stranding a due job
                    # silently. Clear it visibly and run
                    # the occurrence instead of losing it.
                    # Clear only after the claim: the
                    # claim guards on the row as read.
                    job._clear_retry_after = True  # type: ignore[attr-defined]
                trigger = "due"
                # An occurrence already attempted (runner
                # error, gate denial, approval wait) is in
                # backoff/retry, not "missed while off": the
                # cumulative backoff delays (60+120+240+480)
                # reach the default grace exactly, so any
                # tick latency past it made a skip-policy
                # job lose its final retry as skipped_missed
                # without ever being missed. Missed-skip and
                # the missed label apply only to an occurrence
                # never attempted.
                attempted = job.retry_count > 0 or (
                    job.last_run is not None
                    and job.last_run >= job.next_run)
                missed = not attempted and \
                    now - job.next_run > self._grace()
                if missed:
                    # Catch-up honesty (crazy175): a job
                    # firing long after its time (machine
                    # off / clock jump) is labelled missed/
                    # late in the result and notification,
                    # never presented as on-time.
                    trigger = "missed"
                if missed and job.missed_policy == "skip":
                    _unknown = self._prior_attempt_unknown(
                        job, now)
                    if not self._claim(job, now):
                        results.append(
                            {"job": job.id, "goal": _safe_text(job.goal, 500),
                             "status": "claimed_elsewhere"})
                        continue
                    handled += 1
                    if _unknown:
                        # A prior attempt may already have
                        # landed; a silent missed-skip would
                        # hide that (prod16-a).
                        results.append(
                            self._landed_unknown_result(
                                job, now, trigger))
                    elif self._advance(job, now, "skipped (missed)"):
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
                _unknown = self._prior_attempt_unknown(
                    job, now, orphan_counts=True)
                if not self._claim(job, now):
                    results.append(
                        {"job": job.id, "goal": _safe_text(job.goal, 500),
                         "status": "claimed_elsewhere"})
                    continue
                handled += 1
                if _unknown:
                    results.append(
                        self._landed_unknown_result(
                            job, now, trigger))
                elif self._advance(job, now, "duplicate skipped"):
                    results.append(
                        {"job": job.id, "goal": _safe_text(job.goal, 500),
                         "status": "duplicate_skipped"})
                else:
                    results.append(
                        {"job": job.id, "goal": _safe_text(job.goal, 500),
                         "status": "superseded"})
                continue
            seen_identities.add(identity)
            # Hard-kill landed-unknown (prod16-a): a
            # standing expired/implausible claimed lease
            # on a due job means a previous tick claimed this
            # occurrence and never recorded an outcome --
            # the process died mid-run (or its heartbeat
            # did), and the runner's side effect may
            # already have landed. Refiring on lease
            # expiry was at-least-once by design and
            # duplicated that side effect silently. Claim
            # the occurrence to arbitrate, then resolve
            # it as landed-unknown: advance past it,
            # notify visibly, never execute it again.
            # Every recorded outcome (advance/retry/
            # superseded) clears the lease, so a standing
            # claimed lease has no innocent explanation
            # left; a claim that died before the runner
            # started loses this occurrence visibly
            # instead of risking a duplicate send/action.
            (claim_until, attempt_key, claim_corrupt,
             attempt_present) = \
                self._attempt_state(job.id)[:4]
            _landed_unknown = \
                self._attempt_unknown_evidence(
                    job, claim_until, attempt_key, now,
                    claim_corrupt=claim_corrupt,
                    attempt_present=attempt_present)
            _orphan_unknown = not _landed_unknown and \
                attempt_present and attempt_key is not None \
                and attempt_key != \
                self._occurrence_key(job) and \
                self._lease_unknown(
                    claim_until, claim_corrupt, now)
            if not self._claim(job, now):
                results.append({"job": job.id, "goal": _safe_text(job.goal, 500),
                                "status": "claimed_elsewhere"})
                continue
            handled += 1
            if getattr(job, "_clear_retry_after", False):
                job.retry_after = None
                self._notify_safe(
                    f"Scheduled task backoff reset: "
                    f"{_safe_text(job.goal, 200)}",
                    "implausible retry time cleared; "
                    "job runs now")
            if _landed_unknown:
                results.append(self._landed_unknown_result(
                    job, now, trigger))
                continue
            if _orphan_unknown:
                # Journal for a superseded occurrence
                # (legacy reschedule, watcher changed
                # again): this occurrence runs, the prior
                # unknown outcome is surfaced first.
                self._notify_unknown_attempt_discarded(job)
            results.append(self._run_one(job, now, trigger))
        self._prune_terminal()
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

    def _superseded_result(self, job: Job, now: float,
                           trigger: str, status: str,
                           detail: str, *,
                           executed: bool) -> dict:
        """Outcome of a run whose guarded save lost to a
        cancel/pause/edit/takeover mid-run (prod3-a).

        The schedule state stays the newer writer's (never
        resurrected), but work that actually executed must not
        become invisible: previously a job cancelled while
        running completed for real, yet showed status=cancelled
        with no last_run/last_status and no notification, so
        the panel claimed nothing ever happened. Record
        last_run/last_status (and the consumed run count) on
        the row without touching its status/schedule, guarded
        so a newer run's record is never overwritten, and tell
        the user what ran.
        """
        goal = _safe_text(job.goal, 500)
        current_status = ""
        # This run is over: release exactly the lease it owned
        # (tracked value, token already nulled by the newer
        # writer) so the edited/paused job is not blocked
        # until lease expiry -- up to the full lease after a
        # seconds-long run. A newer claim's lease differs in
        # value (and carries a token), so it is never cleared.
        _owned_until = getattr(job, "_claim_until", None)
        if isinstance(_owned_until, (int, float)) and not \
                isinstance(_owned_until, bool):
            try:
                with self._lock:
                    self._conn.execute(
                        "UPDATE jobs SET claim_until=NULL, "
                        "attempt_key=NULL "
                        "WHERE id=? AND claim_token IS NULL "
                        "AND claim_until=?",
                        (job.id, float(_owned_until)))
                    self._conn.commit()
            except Exception:
                log.exception(
                    "scheduler superseded lease release failed")
        if executed:
            # Outcome recorded: a discard stash from this
            # run (cancel/skip/reschedule during it) is
            # resolved by this notice, never swept later
            # as outcome-unknown. Guarded to this run's
            # lease so a newer discarded attempt stands.
            if isinstance(_owned_until, (int, float)) and \
                    not isinstance(_owned_until, bool):
                try:
                    with self._lock:
                        self._conn.execute(
                            "UPDATE jobs SET "
                            "discard_claim_until=NULL, "
                            "discard_attempt_key=NULL "
                            "WHERE id=? AND "
                            "discard_claim_until IS NOT NULL "
                            "AND typeof(discard_claim_until) "
                            "IN ('integer','real') AND "
                            "discard_claim_until<=?",
                            (job.id, float(_owned_until)))
                        self._conn.commit()
                except Exception:
                    log.exception(
                        "scheduler discard stash clear failed")
            try:
                with self._lock:
                    row = self._conn.execute(
                        "SELECT status FROM jobs WHERE id=?",
                        (job.id,)).fetchone()
                    current_status = row[0] if row else ""
                    # Only fill the outcome record when no newer
                    # run has recorded one since this tick began.
                    self._conn.execute(
                        "UPDATE jobs SET last_run=?,"
                        " last_status=?, runs_done=MAX("
                        " COALESCE(runs_done,0), ?) "
                        "WHERE id=? AND (last_run IS NULL OR "
                        " typeof(last_run) NOT IN "
                        " ('integer','real') OR last_run<=?)",
                        (now, _safe_text(status, 200),
                         getattr(job, "runs_done", 0) or 0,
                         job.id, now))
                    self._conn.commit()
            except Exception:
                log.exception(
                    "scheduler superseded outcome record failed")
            note = ("the job was cancelled while it ran; "
                    "this run still completed and it will not "
                    "run again" if current_status == "cancelled"
                    else "the job was paused while it ran; "
                    "this run still completed"
                    if current_status == "paused"
                    else "the job was changed while it ran; "
                    "this run still completed under the old "
                    "schedule")
            self._notify_safe(
                f"Scheduled task {status}: {goal}",
                (detail + " (" + note + ")").strip())
        return {"job": job.id, "goal": goal,
                "status": "superseded", "detail": detail,
                "trigger": trigger}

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
                    f"gate check failed: {type(exc).__name__}",
                    stored_status="gate_error")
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
        try:
            started = self._mark_attempt_started(job)
        except Exception as exc:  # noqa: BLE001
            # No journal, no execution: running unmarked
            # would reopen duplicate-on-hard-kill.
            return self._retry_result(
                job, now, trigger, "error",
                "attempt journal failed: "
                f"{type(exc).__name__}",
                stored_status="journal_error")
        if not started:
            return self._superseded_result(
                job, now, trigger, "superseded",
                "job changed before the run started",
                executed=False)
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
        _landed_unknown = _flag_set(_landed)
        if _landed_unknown:
            detail = ("runner outcome landed-unknown; not "
                      "retrying to avoid a duplicate; " + detail)
            status = "error"
            job.retry_count = max(job.retry_count, 4)
        if status in self._SUCCESS_STATUSES:
            if not self._advance(job, now, status):
                return self._superseded_result(
                    job, now, trigger, status, detail,
                    executed=True)
            if trigger == "missed":
                detail = ("missed/late catch-up: scheduled "
                          "time guzar chuka tha, ab chalaya. "
                          + detail).strip()
            self._notify_safe(
                f"Scheduled task {status}: {goal}", detail)
            return {"job": job.id, "goal": goal, "status": status,
                    "detail": detail, "trigger": trigger}
        if status in self._RETRY_STATUSES:
            return self._retry_result(
                job, now, trigger, status, detail,
                executed=True)
        # Error-like and unknown statuses: back off, give up
        # after exactly 5 attempts (advance as failed,
        # notified) instead of retrying forever or advancing
        # as if done.
        if status not in self._ERROR_STATUSES:
            detail = (f"unknown runner status {status!r}; "
                      + detail).strip()
            status = "error"
        if not _landed_unknown and job.last_status != "error":
            # The 5-attempt budget counts consecutive runner
            # errors.  retry_count also grows on gate-denied /
            # needs-approval / queued / gate-error backoff,
            # where the runner never ran: after proactive was
            # off for a while, the first transient runner error
            # read as attempt 7 and gave up immediately, losing
            # a once-job without its attempts.
            job.retry_count = 0
        if job.retry_count >= 4:
            if not self._advance(job, now, "error (gave up)"):
                return self._superseded_result(
                    job, now, trigger, "error (gave up)",
                    detail + " (5 attempts, giving up)",
                    executed=True)
            self._notify_safe(
                f"Scheduled task failed: {goal}",
                detail + " (5 attempts, giving up)")
            return {"job": job.id, "goal": goal,
                    "status": "error", "detail": detail,
                    "trigger": trigger, "gave_up": True}
        return self._retry_result(
            job, now, trigger, "error", detail, executed=True)

    def _retry_result(self, job: Job, now: float, trigger: str,
                      status: str, detail: str,
                      notify_body: Optional[str] = None,
                      stored_status: Optional[str] = None,
                      executed: bool = False) -> dict:
        """Backoff path: job stays due, visibly, with a bounded
        retry delay. Killed/paused/denied/queued mid-run must
        not advance the schedule as if done.  stored_status
        distinguishes a gate failure (runner never ran) from a
        runner error in last_status, which the error-attempt
        budget keys on."""
        goal = _safe_text(job.goal, 500)
        first = self._backoff(job, now, status)
        job.last_run = now
        job.last_status = stored_status or status
        if not self._save(job):
            return self._superseded_result(
                job, now, trigger, stored_status or status,
                detail, executed=executed)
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
        # A firing consumes max_runs; a missed/duplicate skip
        # consumes only that occurrence (crazy78). A
        # landed-unknown attempt may have fired, so it
        # consumes the bound too (prod16-a).
        if status in self._SUCCESS_STATUSES or \
                status in ("error (gave up)",
                           "landed_unknown"):
            job.runs_done = getattr(job, "runs_done", 0) + 1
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
                job.daily_time, now,
                getattr(job, "tz_name", "") or
                self.timezone_name)
        elif job.kind == "weekly":
            job.next_run = _next_weekly(
                job.weekday, job.daily_time, now,
                getattr(job, "tz_name", "") or
                self.timezone_name)
        elif job.kind == "monthly":
            job.next_run = _next_monthly(
                job.month_day, job.daily_time, now,
                getattr(job, "tz_name", "") or
                self.timezone_name)
        elif job.kind == "yearly":
            # Without this the fired yearly job kept its past
            # next_run and refired on every tick forever.
            job.next_run = _next_yearly(
                job.month, job.month_day, job.daily_time, now,
                getattr(job, "tz_name", "") or
                self.timezone_name)
        if job.kind != "once" and job.next_run is not None and (
                (getattr(job, "ends_at", None) is not None
                 and job.next_run > job.ends_at)
                or (getattr(job, "max_runs", None) is not None
                    and getattr(job, "runs_done", 0)
                    >= job.max_runs)):
            job.status, job.next_run = "done", None
        job.retry_count, job.retry_after = 0, None
        return self._save(job)
