"""Quota ledger, circuit breaker, latency/health EWMA (slice 6).

Free tiers are the budget; the ledger keeps them honest. SQLite in
the profile folder, one row per attempt (failed attempts count
where the provider counts them). Daily windows reset in each
provider's own timezone (Gemini midnight Pacific, Cloudflare and
OpenRouter UTC, NVIDIA account day approximated as UTC). Role
reserves hold back a slice of the daily quota for planner/coder so
classifier spam cannot starve planning.

Health per provider+model: EWMA latency, success rate and
tool-JSON validity, decayed by time so yesterday's fast model does
not win forever. Circuit breaker: repeated 5xx/timeout opens it,
half-open admits a single probe, cooldown doubles to a cap; 429
cools down until Retry-After/reset; 401 disables until the key
changes; 410 blacklists the model permanently and triggers the
lifecycle engine. All time is injectable for tests.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Optional, Tuple

from friday.router.providers import ProviderSpec, Role, ROLE_RESERVES

logger = logging.getLogger(__name__)
_last_tz_error = ""

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover - py<3.9, not supported
    ZoneInfo = None  # type: ignore


from friday.verdict import FAILURE_STATUSES as _FAILURE_STATUSES  # noqa: F401  re-exported
from friday.verdict import canon as _canon
from friday.verdict import claim_ok as _claim_ok  # noqa: F401  re-exported
from friday.verdict import flag_set as _flag_set  # noqa: F401  re-exported
from friday.verdict import record_failure as _record_failure  # noqa: F401  re-exported
from friday.verdict import is_finite_number as _is_finite_number


def _tz(name: str):
    if ZoneInfo is None or not name or name == "UTC":
        return timezone.utc
    try:
        return ZoneInfo(name)
    except Exception as exc:  # noqa: BLE001
        # Wrong timezone = wrong quota reset day. UTC is the
        # fallback, but never silently.
        global _last_tz_error
        from friday.secrets_text import redact as _redact
        _last_tz_error = (
            f"unknown reset timezone "
            f"{_redact(str(name))[:64]!r}: "
            f"{type(exc).__name__}; using UTC")
        logger.warning("%s", _last_tz_error)
        return timezone.utc


def _finite_now(now) -> float:
    if not _is_finite_number(now) or now < 0 \
            or float(now) > 4102444800:
        return time.time()
    return float(now)


def _clean_count(value, *, cap: int = 10_000_000) -> int:
    """Token/count fields: NaN/inf/negative/huge values must
    not poison the ledger (negative tokens bought back TPM
    headroom; int(NaN) crashed after a landed call)."""
    if not _is_finite_number(value):
        return 0
    return max(0, min(int(value), cap))


def _valid_quota(value) -> bool:
    """A configured quota limit is a positive finite int, or
    None for unlimited. NaN/inf/negative/string limits made
    every ``used >= limit`` comparison False: unlimited."""
    return value is None or (
        isinstance(value, int) and not isinstance(value, bool)
        and 0 < value <= 10 ** 9)


def day_key(reset_tz: str, now: float) -> str:
    return datetime.fromtimestamp(
        _finite_now(now), tz=_tz(reset_tz)).strftime("%Y-%m-%d")


def next_reset(reset_tz: str, now: float) -> float:
    tz = _tz(reset_tz)
    local = datetime.fromtimestamp(_finite_now(now), tz=tz)
    nxt = (local + timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0)
    return nxt.timestamp()


_COUNTED_SUM = ("COALESCE(SUM(CASE WHEN counted=1 "
                "THEN 1 ELSE 0 END),0)")
_TOKENS_IN_SUM = (
    "COALESCE(SUM(CASE WHEN typeof(tokens_in) IN "
    "('integer','real') AND tokens_in>0 "
    "THEN tokens_in ELSE 0 END),0)")
_TOKENS_OUT_SUM = (
    "COALESCE(SUM(CASE WHEN typeof(tokens_out) IN "
    "('integer','real') AND tokens_out>0 "
    "THEN tokens_out ELSE 0 END),0)")


class _LiveTotals:
    """Quota totals read fresh from the ledger per check.

    This is the enforcement path: reserve() re-checks
    headroom atomically under BEGIN IMMEDIATE through here,
    so a routing snapshot can never authorise spending the
    last slot twice."""

    def __init__(self, ledger, now):
        self._ledger = ledger
        self._now = now

    def reserved(self, spec, model_id):
        return self._ledger._reserved_totals(
            spec, model_id, self._now)

    def used_today(self, spec):
        return self._ledger.used_today(spec, self._now)

    def used_last_minute(self, spec):
        return self._ledger.used_last_minute(spec, self._now)

    def tokens_last_minute(self, spec):
        return self._ledger.tokens_last_minute(
            spec, self._now)

    def used_today_model(self, spec, model_id):
        return self._ledger.used_today_model(
            spec, model_id, self._now)

    def tokens_today_model(self, spec, model_id):
        return self._ledger.tokens_today_model(
            spec, model_id, self._now)

    def model_used_last_minute(self, spec, model_id):
        ledger = self._ledger
        with ledger._lock:
            row = ledger._conn.execute(
                "SELECT " + _COUNTED_SUM + " FROM"
                " router_usage WHERE provider=? AND model=?"
                " AND ts>?",
                (spec.id,
                 model_id[:256]
                 if isinstance(model_id, str) else "",
                 self._now - 60.0)).fetchone()
        return int(row[0])

    def model_tokens_last_minute(self, spec, model_id):
        ledger = self._ledger
        with ledger._lock:
            row = ledger._conn.execute(
                "SELECT " + _TOKENS_IN_SUM + " + "
                + _TOKENS_OUT_SUM + " FROM router_usage"
                " WHERE provider=? AND model=? AND ts>?",
                (spec.id,
                 model_id[:256]
                 if isinstance(model_id, str) else "",
                 self._now - 60.0)).fetchone()
        return int(row[0])

    def neurons_used_today(self, spec):
        return self._ledger.neurons_used_today(
            spec, self._now)


class QuotaSnapshot:
    """One routing decision's quota totals, read once.

    route() used to run 57 SQL statements + 13 write
    transactions (a reservation prune DELETE+COMMIT per
    candidate model) to answer headroom/scarcity for 13
    models, recomputing identical provider totals per model
    (suite7 routing flake: 6.72ms avg under shard load vs
    the 5ms budget).  A snapshot loads the same totals in
    three aggregate SELECTs and no writes: stale/future/
    corrupt reservation rows are filtered in Python with
    exactly the prune's counting semantics (the prune
    itself still runs on the live reserve/headroom path).
    Nothing is cached across decisions, so usage recorded
    between commands is seen by the next route, and
    reserve() enforcement never reads a snapshot."""

    def __init__(self, ledger, now, day_usage, minute_usage,
                 reserved_day, reserved_minute):
        self._ledger = ledger
        self._now = now
        self._day_usage = day_usage
        self._minute_usage = minute_usage
        self._reserved_day = reserved_day
        self._reserved_minute = reserved_minute
        self._day_cache = {}

    # -- decision entry points (same verdicts as ledger) --
    def headroom(self, spec, role, *, est_tokens=0,
                 model_id=""):
        return self._ledger._headroom(
            spec, role, est_tokens=est_tokens,
            model_id=model_id, now=self._now, totals=self)

    def scarcity(self, spec, model_id=""):
        return self._ledger._scarcity(
            spec, now=self._now, model_id=model_id,
            totals=self)

    # -- totals accessors --
    def _provider(self, spec):
        return spec.id if isinstance(spec.id, str) else ""

    def _day(self, spec):
        tz = spec.quota.reset_tz
        day = self._day_cache.get(tz)
        if day is None:
            day = day_key(tz, self._now)
            self._day_cache[tz] = day
        return day

    def reserved(self, spec, model_id):
        provider = self._provider(spec)
        wanted = model_id[:256] \
            if isinstance(model_id, str) else ""
        totals = {"provider_day": 0, "provider_minute": 0,
                  "model_day": 0, "model_minute": 0,
                  "tokens_minute": 0, "model_tokens_day": 0,
                  "model_tokens_minute": 0, "neurons": 0.0}
        day_entry = self._reserved_day.get(
            (provider, self._day(spec)))
        if day_entry:
            totals["provider_day"] = day_entry["count"]
            totals["neurons"] = day_entry["neurons"]
            model_entry = day_entry["models"].get(wanted)
            if model_entry:
                totals["model_day"] = model_entry[0]
                totals["model_tokens_day"] = model_entry[1]
        minute_entry = self._reserved_minute.get(provider)
        if minute_entry:
            totals["provider_minute"] = minute_entry["count"]
            totals["tokens_minute"] = minute_entry["tokens"]
            _model_minute = minute_entry["models"].get(
                wanted, (0, 0))
            if isinstance(_model_minute, (list, tuple)):
                totals["model_minute"] = _model_minute[0]
                totals["model_tokens_minute"] = \
                    _model_minute[1] if len(
                        _model_minute) > 1 else 0
            else:  # legacy count-only shape
                totals["model_minute"] = _model_minute
        return totals

    def used_today(self, spec):
        entry = self._day_usage.get(
            (self._provider(spec), self._day(spec)))
        return int(entry["counted"]) if entry else 0

    def used_last_minute(self, spec):
        entry = self._minute_usage.get(self._provider(spec))
        return int(entry["counted"]) if entry else 0

    def tokens_last_minute(self, spec):
        entry = self._minute_usage.get(self._provider(spec))
        return int(entry["tokens"]) if entry else 0

    def _model_day(self, spec, model_id):
        entry = self._day_usage.get(
            (self._provider(spec), self._day(spec)))
        if not entry:
            return (0, 0, 0)
        wanted = model_id[:256] \
            if isinstance(model_id, str) else ""
        return entry["models"].get(wanted, (0, 0, 0))

    def used_today_model(self, spec, model_id):
        return int(self._model_day(spec, model_id)[0])

    def tokens_today_model(self, spec, model_id):
        _counted, tin, tout = self._model_day(spec, model_id)
        return int(tin + tout)

    def _model_minute(self, spec, model_id):
        entry = self._minute_usage.get(self._provider(spec))
        if not entry:
            return (0, 0)
        wanted = model_id[:256] \
            if isinstance(model_id, str) else ""
        value = entry["models"].get(wanted, (0, 0))
        if isinstance(value, (list, tuple)):
            return (int(value[0]),
                    int(value[1]) if len(value) > 1 else 0)
        return (int(value), 0)  # legacy count-only shape

    def model_used_last_minute(self, spec, model_id):
        return self._model_minute(spec, model_id)[0]

    def model_tokens_last_minute(self, spec, model_id):
        return self._model_minute(spec, model_id)[1]

    def neurons_used_today(self, spec):
        # Same arithmetic as the live path, over the
        # snapshot's per-model day aggregates: estimate
        # when token counts missing, corrupt rate -> inf.
        entry = self._day_usage.get(
            (self._provider(spec), self._day(spec)))
        if not entry:
            return 0.0
        total = 0.0
        for model_id, (counted, tin, tout) in \
                entry["models"].items():
            model = spec.model(model_id)
            if model is None:
                continue
            tin = tin or counted * 500
            tout = tout or counted * 300
            tin = _clean_count(tin, cap=10 ** 12)
            tout = _clean_count(tout, cap=10 ** 12)
            for rate in (model.neurons_per_1k_in,
                         model.neurons_per_1k_out):
                if isinstance(rate, bool) or not isinstance(
                        rate, (int, float)) \
                        or not _is_finite_number(rate) \
                        or rate < 0:
                    return float("inf")
            total += (tin / 1000.0 * model.neurons_per_1k_in
                      + tout / 1000.0
                      * model.neurons_per_1k_out)
        return total


class QuotaLedger:
    """Per-provider/model/role attempt ledger. Thread-safe."""

    def __init__(self, profile_dir: Optional[Path] = None,
                 path: Optional[Path] = None) -> None:
        if path is None:
            base = Path(profile_dir) if profile_dir else Path(".")
            path = base / "router.db"
        self.path = Path(path)
        from friday.atomic_io import ensure_state_dir
        self.state_dir_recovered = ensure_state_dir(
            self.path.parent)
        self._lock = threading.RLock()
        # In-flight reservations live in SQLite, not memory:
        # headroom() alone is check-then-record, and an
        # in-memory reservation is invisible to a second
        # process (panel + daemon) sharing this profile, so
        # both could reserve the last free slot. A reservation
        # holds the slot from attempt start until the attempt
        # records (or is abandoned/stale).
        self.quarantined = None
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
            # WAL + NORMAL: commits do not fsync per attempt
            # (the fsync-per-record stall), while a process
            # crash still cannot corrupt the ledger. Only an OS
            # crash/power loss can drop the last quota rows --
            # acceptable for a free-tier counter, never for
            # memory/approvals (those keep FULL).
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA busy_timeout=5000")
            self._create(conn)
            # Prove the file is really a database (corrupt-file case).
            conn.execute("SELECT count(*) FROM router_usage").fetchone()

        conn, self.quarantined, self.path = open_resilient(
            self.path, init)
        return conn

    def close(self) -> None:
        """Release the SQLite handle: on Windows an open
        connection blocks deleting/replacing router.db
        (WinError 32), so owners must be able to close."""
        from friday.sqlite_guard import close_store
        with self._lock:
            close_store(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    @staticmethod
    def _create(conn: sqlite3.Connection) -> None:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS router_usage ("
            " ts REAL, day TEXT, provider TEXT, model TEXT, role TEXT,"
            " ok INTEGER, counted INTEGER, tokens_in INTEGER,"
            " tokens_out INTEGER)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_router_usage"
            " ON router_usage(provider, day)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_router_usage_ts"
            " ON router_usage(provider, ts)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_router_usage_model"
            " ON router_usage(provider, model, day)")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS router_reservations ("
            " token TEXT PRIMARY KEY, provider TEXT, model TEXT,"
            " day TEXT, ts REAL, est_tokens INTEGER, neurons REAL)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_router_reservations"
            " ON router_reservations(provider, ts)")
        conn.commit()

    def record(self, spec: ProviderSpec, model_id: str, role: Role,
               *, ok: bool, tokens_in: int = 0, tokens_out: int = 0,
               now: Optional[float] = None) -> None:
        now = _finite_now(now)
        # Exact True only: ok="false" recorded a success.
        ok = ok is True
        from friday.router.providers import parse_bool
        counted = 1 if (ok or parse_bool(
            spec.quota.failed_counts, default=True,
            field_name="failed_counts")) else 0
        role_value = role.value if isinstance(role, Role) \
            else "unknown"
        with self._lock:
            self._conn.execute(
                "INSERT INTO router_usage VALUES (?,?,?,?,?,?,?,?,?)",
                (now, day_key(spec.quota.reset_tz, now),
                 spec.id[:128] if isinstance(spec.id, str) else "",
                 model_id[:256] if isinstance(model_id, str) else "",
                 role_value,
                 1 if ok else 0, counted,
                 _clean_count(tokens_in),
                 _clean_count(tokens_out)))
            self._conn.commit()

    def used_today(self, spec: ProviderSpec,
                   now: Optional[float] = None) -> int:
        now = _finite_now(now)
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(SUM(CASE WHEN counted=1 THEN 1 ELSE 0 END),0) FROM router_usage"
                " WHERE provider=? AND day=?",
                (spec.id, day_key(spec.quota.reset_tz, now))).fetchone()
        return int(row[0])

    def used_last_minute(self, spec: ProviderSpec,
                         now: Optional[float] = None) -> int:
        now = _finite_now(now)
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(SUM(CASE WHEN counted=1 THEN 1 ELSE 0 END),0) FROM router_usage"
                " WHERE provider=? AND ts>?",
                (spec.id, now - 60.0)).fetchone()
        return int(row[0])

    def tokens_last_minute(self, spec: ProviderSpec,
                           now: Optional[float] = None) -> int:
        now = _finite_now(now)
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(SUM((CASE WHEN typeof(tokens_in) IN ('integer','real') AND tokens_in>0 THEN tokens_in ELSE 0 END)+(CASE WHEN typeof(tokens_out) IN ('integer','real') AND tokens_out>0 THEN tokens_out ELSE 0 END)),0)"
                " FROM router_usage WHERE provider=? AND ts>?",
                (spec.id, now - 60.0)).fetchone()
        return int(row[0])

    def used_today_model(self, spec, model_id, now=None) -> int:
        now = _finite_now(now)
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(SUM(CASE WHEN counted=1 THEN 1 ELSE 0 END),0) FROM router_usage"
                " WHERE provider=? AND model=? AND day=?",
                (spec.id, model_id[:256] if isinstance(model_id, str) else "",
                 day_key(spec.quota.reset_tz, now))).fetchone()
        return int(row[0])

    def tokens_today_model(self, spec, model_id, now=None) -> int:
        now = _finite_now(now)
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(SUM((CASE WHEN typeof(tokens_in) IN ('integer','real') AND tokens_in>0 THEN tokens_in ELSE 0 END)+(CASE WHEN typeof(tokens_out) IN ('integer','real') AND tokens_out>0 THEN tokens_out ELSE 0 END)),0)"
                " FROM router_usage WHERE provider=? AND model=?"
                " AND day=?",
                (spec.id, model_id[:256] if isinstance(model_id, str) else "",
                 day_key(spec.quota.reset_tz, now))).fetchone()
        return int(row[0])

    def neurons_used_today(self, spec, now=None) -> float:
        now = _finite_now(now)
        total = 0.0
        with self._lock:
            rows = self._conn.execute(
                "SELECT model, COALESCE(SUM(CASE WHEN typeof(tokens_in) IN ('integer','real') AND tokens_in>0 THEN tokens_in ELSE 0 END),0),"
                " COALESCE(SUM(CASE WHEN typeof(tokens_out) IN ('integer','real') AND tokens_out>0 THEN tokens_out ELSE 0 END),0),"
                " COALESCE(SUM(CASE WHEN counted=1 THEN 1 ELSE 0 END),0) FROM router_usage"
                " WHERE provider=? AND day=? GROUP BY model",
                (spec.id, day_key(spec.quota.reset_tz, now))).fetchall()
        for model_id, tin, tout, counted in rows:
            model = spec.model(model_id)
            if model is None:
                continue
            # Estimate when token counts missing: 500in/300out.
            tin = tin or counted * 500
            tout = tout or counted * 300
            tin = _clean_count(tin, cap=10 ** 12)
            tout = _clean_count(tout, cap=10 ** 12)
            for rate in (model.neurons_per_1k_in,
                         model.neurons_per_1k_out):
                if isinstance(rate, bool) or not isinstance(
                        rate, (int, float)) \
                        or not _is_finite_number(rate) or rate < 0:
                    return float("inf")
            total += (tin / 1000.0 * model.neurons_per_1k_in
                      + tout / 1000.0 * model.neurons_per_1k_out)
        return total

    def _reserved_totals(self, spec, model_id, now) -> dict:
        totals = {"provider_day": 0, "provider_minute": 0,
                  "model_day": 0, "model_minute": 0,
                  "tokens_minute": 0, "model_tokens_day": 0,
                  "model_tokens_minute": 0, "neurons": 0.0}
        day = day_key(spec.quota.reset_tz, now)
        provider = spec.id if isinstance(spec.id, str) else ""
        wanted_model = model_id[:256] \
            if isinstance(model_id, str) else ""
        with self._lock:
            # Attempts are deadline-bounded (<=600s); a
            # reservation older than an hour was abandoned by
            # a crashed caller/process and must not hold quota
            # forever. Corrupt rows are pruned, never counted
            # as fresh allowance or as a permanent hold.
            was_in_txn = self._conn.in_transaction
            self._conn.execute(
                "DELETE FROM router_reservations WHERE "
                "typeof(ts) NOT IN ('integer','real') OR ts<=? "
                "OR ts>?",
                # A future-dated row (corrupt clock/state) is
                # not an in-flight attempt: left alone it
                # would hold quota until its fake date.
                (now - 3600.0, now + 3600.0))
            rows = self._conn.execute(
                "SELECT model, day, ts, est_tokens, neurons "
                "FROM router_reservations WHERE provider=?",
                (provider,)).fetchall()
            if not was_in_txn and self._conn.in_transaction:
                # Standalone headroom must not leave the prune
                # transaction (and its write lock) open for the
                # next process to trip over.
                self._conn.commit()
        for model, row_day, ts, est_tokens, neurons in rows:
            if not _is_finite_number(ts) or float(ts) <= now - 3600.0:
                continue
            est = _clean_count(est_tokens, cap=10 ** 9)
            neuron_value = float(neurons) \
                if _is_finite_number(neurons) and neurons > 0 else 0.0
            if row_day == day:
                totals["provider_day"] += 1
                totals["neurons"] += neuron_value
                if model == wanted_model:
                    totals["model_day"] += 1
                    totals["model_tokens_day"] += est
            if float(ts) > now - 60.0:
                totals["provider_minute"] += 1
                totals["tokens_minute"] += est
                if model == wanted_model:
                    totals["model_minute"] += 1
                    totals["model_tokens_minute"] += est
        return totals

    def snapshot(self, specs, now=None) -> QuotaSnapshot:
        """Per-decision quota totals for ``specs`` in three
        aggregate SELECTs, no writes (see QuotaSnapshot)."""
        now = _finite_now(now)
        providers = []
        days = []
        for spec in specs or ():
            provider = spec.id if isinstance(
                getattr(spec, "id", None), str) else ""
            if provider not in providers:
                providers.append(provider)
            day = day_key(spec.quota.reset_tz, now)
            if day not in days:
                days.append(day)
        day_usage = {}
        minute_usage = {}
        reserved_day = {}
        reserved_minute = {}
        if providers:
            marks = ",".join("?" * len(providers))
            with self._lock:
                reservation_rows = self._conn.execute(
                    "SELECT provider, model, day, ts, "
                    "est_tokens, neurons FROM "
                    "router_reservations WHERE provider IN ("
                    + marks + ")", providers).fetchall()
                day_rows = self._conn.execute(
                    "SELECT provider, model, day, "
                    + _COUNTED_SUM + ", " + _TOKENS_IN_SUM
                    + ", " + _TOKENS_OUT_SUM
                    + " FROM router_usage WHERE provider IN ("
                    + marks + ") AND day IN ("
                    + ",".join("?" * len(days))
                    + ") GROUP BY provider, model, day",
                    (*providers, *days)).fetchall()
                minute_rows = self._conn.execute(
                    "SELECT provider, model, " + _COUNTED_SUM
                    + ", " + _TOKENS_IN_SUM + " + "
                    + _TOKENS_OUT_SUM
                    + " FROM router_usage WHERE provider IN ("
                    + marks + ") AND ts>? "
                    "GROUP BY provider, model",
                    (*providers, now - 60.0)).fetchall()
            for provider, model, day, ts, est_tokens, \
                    neurons in reservation_rows:
                # Exactly the live prune's counting semantics,
                # without the write: non-numeric, stale
                # (<=1h old) and future-dated (>1h ahead)
                # rows never hold quota.
                if not _is_finite_number(ts) \
                        or float(ts) <= now - 3600.0 \
                        or float(ts) > now + 3600.0:
                    continue
                est = _clean_count(est_tokens, cap=10 ** 9)
                neuron_value = float(neurons) \
                    if _is_finite_number(neurons) \
                    and neurons > 0 else 0.0
                day_entry = reserved_day.setdefault(
                    (provider, day),
                    {"count": 0, "neurons": 0.0, "models": {}})
                day_entry["count"] += 1
                day_entry["neurons"] += neuron_value
                model_entry = day_entry["models"].setdefault(
                    model, [0, 0])
                model_entry[0] += 1
                model_entry[1] += est
                if float(ts) > now - 60.0:
                    minute_entry = reserved_minute.setdefault(
                        provider, {"count": 0, "tokens": 0,
                                   "models": {}})
                    minute_entry["count"] += 1
                    minute_entry["tokens"] += est
                    _mm = minute_entry["models"].setdefault(
                        model, [0, 0])
                    _mm[0] += 1
                    _mm[1] += est
            for provider, model, day, counted, tin, tout \
                    in day_rows:
                entry = day_usage.setdefault(
                    (provider, day),
                    {"counted": 0, "models": {}})
                entry["counted"] += counted
                entry["models"][model] = (counted, tin, tout)
            for provider, model, counted, tokens \
                    in minute_rows:
                entry = minute_usage.setdefault(
                    provider, {"counted": 0, "tokens": 0,
                               "models": {}})
                entry["counted"] += counted
                entry["tokens"] += tokens
                entry["models"][model] = (counted, tokens)
        return QuotaSnapshot(self, now, day_usage,
                             minute_usage, reserved_day,
                             reserved_minute)

    def reserve(self, spec: ProviderSpec, role: Role,
                *, est_tokens: int = 0, model_id: str = "",
                now: Optional[float] = None) -> Optional[str]:
        """Atomically claim one in-flight slot, or None.

        BEGIN IMMEDIATE serialises the check+insert across
        processes sharing this ledger file, so two processes
        cannot both reserve the last slot. The caller releases
        with release_reservation() after record() (or when the
        attempt never ran)."""
        now = _finite_now(now)
        with self._lock:
            began = False
            try:
                if not self._conn.in_transaction:
                    self._conn.execute("BEGIN IMMEDIATE")
                    began = True
                allowed, _why = self.headroom(
                    spec, role, est_tokens=est_tokens,
                    model_id=model_id, now=now)
                if allowed is not True:
                    if began:
                        self._conn.rollback()
                    return None
                model = spec.model(model_id) if model_id else None
                neurons = 0.0
                if model is not None:
                    try:
                        neurons = (
                            max(int(est_tokens), 500) / 1000.0
                            * float(model.neurons_per_1k_in)
                            + 300 / 1000.0
                            * float(model.neurons_per_1k_out))
                    except (TypeError, ValueError, OverflowError):
                        neurons = 0.0
                    if not _is_finite_number(neurons) or neurons < 0:
                        neurons = 0.0
                token = uuid.uuid4().hex
                self._conn.execute(
                    "INSERT INTO router_reservations VALUES "
                    "(?,?,?,?,?,?,?)",
                    (token,
                     spec.id if isinstance(spec.id, str) else "",
                     model_id[:256]
                     if isinstance(model_id, str) else "",
                     day_key(spec.quota.reset_tz, now), now,
                     max(0, min(int(est_tokens), 10 ** 9))
                     if isinstance(est_tokens, (int, float))
                     and not isinstance(est_tokens, bool)
                     and _is_finite_number(est_tokens) else 0,
                     neurons))
                self._conn.commit()
                return token
            except Exception:
                if began and self._conn.in_transaction:
                    self._conn.rollback()
                raise

    def release_reservation(self, token) -> None:
        if not isinstance(token, str) or not token:
            return
        with self._lock:
            self._conn.execute(
                "DELETE FROM router_reservations WHERE token=?",
                (token[:128],))
            self._conn.commit()

    def headroom(self, spec: ProviderSpec, role: Role,
                 *, est_tokens: int = 0, model_id: str = "",
                 now: Optional[float] = None) -> Tuple[bool, str]:
        """(allowed, reason). Role reserves: non-reserve roles may
        not spend the reserved slice of the daily quota."""
        return self._headroom(
            spec, role, est_tokens=est_tokens,
            model_id=model_id, now=now, totals=None)

    def _headroom(self, spec, role, *, est_tokens=0,
                  model_id="", now=None, totals=None):
        now = _finite_now(now)
        if totals is None:
            totals = _LiveTotals(self, now)
        q = spec.quota
        # Corrupt limits/estimates fail closed, never open:
        # NaN est_tokens made tpm/token comparisons False.
        if isinstance(est_tokens, bool) \
                or not isinstance(est_tokens, (int, float)) \
                or not _is_finite_number(est_tokens) \
                or est_tokens < 0:
            return False, "invalid token estimate; quota held"
        est_tokens = min(int(est_tokens), 10 ** 9)
        for limit in (q.rpm, q.rpd, q.tpm, q.neurons_per_day):
            if not _valid_quota(limit):
                return False, "invalid provider quota config; held"
        model = spec.model(model_id) if model_id else None
        if model is not None:
            for limit in (model.rpm, model.rpd, model.tpm,
                          model.tokens_per_day):
                if not _valid_quota(limit):
                    return False, \
                        "invalid model quota config; held"
            for rate in (model.neurons_per_1k_in,
                         model.neurons_per_1k_out):
                if isinstance(rate, bool) \
                        or not isinstance(rate, (int, float)) \
                        or not _is_finite_number(rate) or rate < 0:
                    return False, \
                        "invalid neuron rate config; held"
        reserved = totals.reserved(spec, model_id)
        if model is not None:
            if model.rpd is not None and \
                    totals.used_today_model(spec, model_id) \
                    + reserved["model_day"] >= model.rpd:
                return False, (f"per-model daily quota "
                               f"{model.rpd} spent for {model_id}")
            if model.tokens_per_day is not None and \
                    totals.tokens_today_model(spec, model_id) \
                    + reserved["model_tokens_day"] \
                    + max(est_tokens, 1) > model.tokens_per_day:
                return False, "per-model daily token quota spent"
            if model.rpm is not None:
                if totals.model_used_last_minute(
                        spec, model_id) \
                        + reserved["model_minute"] \
                        >= model.rpm:
                    return False, f"per-model rpm {model.rpm} reached"
            if model.tpm is not None:
                # Per-model TPM (Gemini seeds carry it while
                # the provider quota has no tpm): validating
                # the limit without enforcing it let a model
                # burn past its free-tier token minute.
                if totals.model_tokens_last_minute(
                        spec, model_id) \
                        + reserved.get(
                            "model_tokens_minute", 0) \
                        + max(est_tokens, 1) > model.tpm:
                    return False, \
                        f"per-model tpm {model.tpm} would be exceeded"
        if q.neurons_per_day is not None and model is not None:
            est_neurons = (max(est_tokens, 500) / 1000.0
                           * model.neurons_per_1k_in
                           + 300 / 1000.0 * model.neurons_per_1k_out)
            if totals.neurons_used_today(spec) \
                    + reserved["neurons"] + est_neurons \
                    > q.neurons_per_day:
                return False, (f"Cloudflare Neuron budget "
                               f"{q.neurons_per_day}/day would be "
                               "exceeded")
        if q.rpm is not None and \
                totals.used_last_minute(spec) \
                + reserved["provider_minute"] >= q.rpm:
            return False, f"rpm limit {q.rpm} reached"
        if q.tpm is not None and \
                totals.tokens_last_minute(spec) \
                + reserved["tokens_minute"] \
                + max(est_tokens, 1) > q.tpm:
            return False, f"tpm limit {q.tpm} would be exceeded"
        if q.rpd is not None:
            used = totals.used_today(spec) \
                + reserved["provider_day"]
            if used >= q.rpd:
                return False, (
                    f"daily quota {q.rpd} spent; resets "
                    f"{datetime.fromtimestamp(next_reset(q.reset_tz, now), tz=_tz(q.reset_tz)).isoformat()}")
            reserve = sum(ROLE_RESERVES.values())
            if role not in ROLE_RESERVES and reserve > 0:
                ceiling = int(q.rpd * (1.0 - reserve))
                if used >= ceiling:
                    return False, (
                        f"daily quota reserved for planner/coder "
                        f"({used}/{q.rpd} used)")
        return True, "ok"

    def scarcity(self, spec: ProviderSpec,
                 now: Optional[float] = None,
                 model_id: str = "") -> float:
        """0 (plenty) .. 1 (spent), for routing score."""
        return self._scarcity(
            spec, now=now, model_id=model_id, totals=None)

    def _scarcity(self, spec, *, now=None, model_id="",
                  totals=None):
        now = _finite_now(now)
        if totals is None:
            totals = _LiveTotals(self, now)
        model = spec.model(model_id) if model_id else None
        if spec.quota.neurons_per_day is not None:
            if not _valid_quota(spec.quota.neurons_per_day):
                return 1.0
            used = totals.neurons_used_today(spec)
            if not _is_finite_number(used):
                return 1.0
            return min(1.0, max(0.0, used
                                / spec.quota.neurons_per_day))
        if model is not None and model.rpd is not None:
            if not _valid_quota(model.rpd):
                return 1.0
            return min(1.0, max(0.0, totals.used_today_model(
                spec, model_id) / model.rpd))
        if spec.quota.rpd is None:
            return 0.0
        if not _valid_quota(spec.quota.rpd):
            return 1.0
        return min(1.0, max(0.0, totals.used_today(spec)
                            / spec.quota.rpd))

    def view(self, spec: ProviderSpec,
             now: Optional[float] = None) -> dict:
        now = _finite_now(now)
        # Computed once (run50-fix-a): the view asked
        # neurons_used_today twice per provider per command.
        _neurons = (self.neurons_used_today(spec, now)
                    if spec.quota.neurons_per_day else None)
        return {
            "provider": spec.id,
            "used_today": self.used_today(spec, now),
            "neurons_used_today": (
                round(min(_neurons, 1e12), 1)
                if _is_finite_number(_neurons) else None)
            if spec.quota.neurons_per_day else None,
            "neurons_per_day": spec.quota.neurons_per_day,
            "rpd": spec.quota.rpd, "rpm": spec.quota.rpm,
            "used_last_minute": self.used_last_minute(spec, now),
            "reset_tz": spec.quota.reset_tz,
            "next_reset": datetime.fromtimestamp(
                next_reset(spec.quota.reset_tz, now),
                tz=timezone.utc).isoformat(),
        }


@dataclass
class Health:
    """EWMA health for one provider+model."""
    latency_ewma_s: float = 1.0
    # Unknown is neutral (the decay target), never perfect:
    # an unprobed model must not outrank a proven one.
    success_ewma: float = 0.9
    tool_valid_ewma: float = 0.9
    samples: int = 0
    last_error_kind: str = ""
    updated_at: float = 0.0
    _lock: threading.RLock = field(
        default_factory=threading.RLock, repr=False, compare=False)

    def observe(self, *, ok: bool, latency_s: float,
                tool_valid: bool = True, error_kind: str = "",
                now: Optional[float] = None,
                alpha: float = 0.3) -> None:
        with self._lock:
            self._observe_locked(
                ok=ok, latency_s=latency_s, tool_valid=tool_valid,
                error_kind=error_kind, now=now, alpha=alpha)

    def _observe_locked(self, *, ok: bool, latency_s: float,
                tool_valid: bool = True, error_kind: str = "",
                now: Optional[float] = None, alpha: float = 0.3) -> None:
        now = _finite_now(now)
        # An error kind beside ok=True is explicit failure
        # evidence, not a success sample.
        ok = ok is True and not (
            isinstance(error_kind, str) and error_kind.strip()
            and _canon(error_kind) not in (
                "none", "error_free", "no_error", "not_failed",
                "failure_free", "ok", "success"))
        tool_valid = tool_valid is True and ok
        if isinstance(latency_s, bool) or not isinstance(
                latency_s, (int, float)) \
                or not _is_finite_number(latency_s) \
                or float(latency_s) < 0:
            latency_s = 3600.0  # broken sample demotes, not NaNs
        latency_s = max(0.001, min(float(latency_s), 3600.0))
        if isinstance(alpha, bool) or not isinstance(
                alpha, (int, float)) or not _is_finite_number(alpha):
            alpha = 0.3
        alpha = max(0.0, min(float(alpha), 1.0)) or 0.3
        # A previously poisoned EWMA heals instead of NaNing
        # routing order forever.
        for attr, default in (("latency_ewma_s", 1.0),
                              ("success_ewma", 0.0),
                              ("tool_valid_ewma", 0.0)):
            value = getattr(self, attr)
            if isinstance(value, bool) or not isinstance(
                    value, (int, float)) \
                    or not _is_finite_number(value):
                setattr(self, attr, default)
            elif attr != "latency_ewma_s":
                setattr(self, attr, max(0.0, min(float(value), 1.0)))
        if isinstance(self.updated_at, bool) or not isinstance(
                self.updated_at, (int, float)) \
                or not _is_finite_number(self.updated_at) \
                or not 0 <= float(self.updated_at) <= 4102444800:
            self.updated_at = now
        if not isinstance(self.samples, int) \
                or isinstance(self.samples, bool) \
                or self.samples < 0:
            self.samples = 0
        if self.samples == 0:
            self.latency_ewma_s = max(latency_s, 0.001)
            self.success_ewma = 1.0 if ok else 0.0
            self.tool_valid_ewma = 1.0 if tool_valid else 0.0
        else:
            # Decay stale confidence toward neutral over hours.
            age_h = max(0.0, (now - self.updated_at) / 3600.0)
            decay = 0.5 ** (age_h / 12.0)
            self.success_ewma = (self.success_ewma * decay
                                 + 0.9 * (1 - decay))
            self.latency_ewma_s = (
                (1 - alpha) * self.latency_ewma_s
                + alpha * max(latency_s, 0.001))
            self.success_ewma = ((1 - alpha) * self.success_ewma
                                 + alpha * (1.0 if ok else 0.0))
            self.tool_valid_ewma = (
                (1 - alpha) * self.tool_valid_ewma
                + alpha * (1.0 if tool_valid else 0.0))
        self.samples = min(self.samples + 1, 10 ** 9)
        self.last_error_kind = _canon(error_kind)[:64]
        self.updated_at = now

    def to_dict(self) -> dict:
        def _ewma(value, default):
            return round(max(0.0, min(float(value), 1.0)), 3) \
                if _is_finite_number(value) else default
        latency = self.latency_ewma_s
        return {"latency_ewma_s":
                round(max(0.0, min(float(latency), 3600.0)), 3)
                if _is_finite_number(latency) else 1.0,
                "success_ewma": _ewma(self.success_ewma, 0.0),
                "tool_valid_ewma": _ewma(self.tool_valid_ewma, 0.0),
                "samples": self.samples
                if isinstance(self.samples, int)
                and not isinstance(self.samples, bool)
                and 0 <= self.samples <= 10 ** 9 else 0,
                "last_error_kind": _canon(
                    self.last_error_kind)[:64]}


@dataclass
class Breaker:
    """Circuit breaker for one provider+model."""
    state: str = "closed"        # closed | open | half_open
    consecutive_failures: int = 0
    opened_at: float = 0.0
    cooldown_s: float = 60.0
    disabled_reason: str = ""    # key_invalid | retired | rate_limited
    disabled_until: float = 0.0  # 0 = until explicitly reset
    _half_open_probe_taken: bool = field(default=False, repr=False)
    _lock: threading.RLock = field(
        default_factory=threading.RLock, repr=False, compare=False)

    def allows(self, now: Optional[float] = None) -> Tuple[bool, str]:
        with self._lock:
            return self._allows_locked(now)

    def _allows_locked(self, now: Optional[float] = None) -> Tuple[bool, str]:
        now = _finite_now(now)
        self._sanitize(now)
        if self.disabled_reason:
            if self.disabled_reason in ("retired", "key_invalid"):
                # Permanent until key fix/reset: a corrupt
                # disabled_until in the past must not resurrect
                # a retired model or a rejected key.
                return False, self.disabled_reason
            if self.disabled_until and now >= self.disabled_until:
                self.disabled_reason = ""
                self.disabled_until = 0.0
                self.state = "half_open"
                self._half_open_probe_taken = False
            else:
                return False, self.disabled_reason
        if self.state == "open":
            if now - self.opened_at >= self.cooldown_s:
                self.state = "half_open"
                self._half_open_probe_taken = False
            else:
                return False, "circuit_open"
        if self.state == "half_open":
            if self._half_open_probe_taken:
                return False, "circuit_half_open_probe_in_flight"
            self._half_open_probe_taken = True
            return True, "half_open_probe"
        return True, "closed"

    def peek(self, now: Optional[float] = None) -> Tuple[bool, str]:
        with self._lock:
            return self._peek_locked(now)

    def _peek_locked(self, now: Optional[float] = None) -> Tuple[bool, str]:
        """Non-consuming allows() for routing decisions: a decision
        must not burn the single half-open probe slot."""
        now = _finite_now(now)
        self._sanitize(now)
        if self.disabled_reason:
            if self.disabled_reason in ("retired", "key_invalid"):
                return False, self.disabled_reason
            if self.disabled_until and now >= self.disabled_until:
                return True, "cooldown_elapsed"
            return False, self.disabled_reason
        if self.state == "open" and \
                now - self.opened_at < self.cooldown_s:
            return False, "circuit_open"
        if self.state == "half_open" and self._half_open_probe_taken:
            return False, "circuit_half_open_probe_in_flight"
        return True, self.state

    def _sanitize(self, now: Optional[float] = None) -> None:
        """Poisoned breaker fields (NaN cooldown/until from a
        corrupt state file or Retry-After) bricked the model
        forever: every comparison against NaN is False."""
        for attr in ("opened_at", "cooldown_s", "disabled_until"):
            value = getattr(self, attr)
            if isinstance(value, bool) or not isinstance(
                    value, (int, float)) \
                    or not _is_finite_number(value):
                setattr(self, attr, 60.0 if attr == "cooldown_s"
                        else 0.0)
        self.cooldown_s = max(1.0, min(float(self.cooldown_s),
                                       900.0))
        self.disabled_until = max(0.0, float(self.disabled_until))
        self.opened_at = max(0.0, float(self.opened_at))
        _now = _finite_now(now)
        # Corrupt future timestamps brick the model for
        # centuries; cap them to a bounded horizon.
        if self.opened_at > _now:
            self.opened_at = _now
        if self.disabled_until > _now + 7 * 86400:
            self.disabled_until = _now + 7 * 86400
        self.state = _canon(self.state)
        if self.state not in ("closed", "open", "half_open"):
            # Corrupt state is unknown, not closed/allowed:
            # open it now so one probe is earned after cooldown.
            self.state = "open"
            self.opened_at = time.time()
        if not isinstance(self.consecutive_failures, int) \
                or isinstance(self.consecutive_failures, bool) \
                or self.consecutive_failures < 0:
            self.consecutive_failures = 0
        self.consecutive_failures = min(
            self.consecutive_failures, 10 ** 9)
        reason = _canon(self.disabled_reason)
        if reason in ("", "retired", "key_invalid",
                      "rate_limited", "not_served"):
            self.disabled_reason = reason
        else:
            # Unknown/secret-shaped reason clears (pinned):
            # only recognised variants above keep a hold.
            self.disabled_reason = ""
            self.disabled_until = 0.0
        self._half_open_probe_taken = \
            self._half_open_probe_taken is True

    def release_probe(self) -> None:
        with self._lock:
            self._release_probe_locked()

    def _release_probe_locked(self) -> None:
        """Attempt never ran (semaphore/deadline): free the single
        half-open probe instead of bricking the model forever."""
        self._half_open_probe_taken = False

    def on_success(self) -> None:
        with self._lock:
            self._on_success_locked()

    def _on_success_locked(self) -> None:
        if self.disabled_reason:
            # A success from a request already in flight when
            # the route was disabled (retired / key_invalid /
            # 429 / not_served) must not resurrect it: allows()
            # clears the disablement only after cooldown (or
            # reset for permanent), and only that earned
            # half-open probe's success closes the breaker.
            return
        self.state = "closed"
        self.consecutive_failures = 0
        self.cooldown_s = 60.0
        self.disabled_reason = ""
        self.disabled_until = 0.0
        self._half_open_probe_taken = False

    def on_failure(self, error_kind: str,
                   *, retry_after_s: Optional[float] = None,
                   now: Optional[float] = None) -> None:
        with self._lock:
            self._on_failure_locked(
                error_kind, retry_after_s=retry_after_s, now=now)

    def _on_failure_locked(self, error_kind: str,
                           *, retry_after_s: Optional[float] = None,
                           now: Optional[float] = None) -> None:
        now = _finite_now(now)
        self._sanitize()
        self._half_open_probe_taken = False
        if isinstance(error_kind, str):
            error_kind = _canon(error_kind)
        if error_kind == "retired":            # 410: permanent
            self.disabled_reason = "retired"
            self.disabled_until = 0.0
            self.state = "open"
            self.opened_at = now
            return
        if error_kind == "key_invalid":        # 401/403: till key fix
            self.disabled_reason = "key_invalid"
            self.disabled_until = 0.0
            self.state = "open"
            self.opened_at = now
            return
        if error_kind == "rate_limited":       # 429
            self.disabled_reason = "rate_limited"
            # NaN/inf/negative Retry-After: bounded cooldown,
            # never permanent disable or instant retry storm.
            retry = retry_after_s if isinstance(
                retry_after_s, (int, float)) \
                and not isinstance(retry_after_s, bool) \
                and _is_finite_number(retry_after_s) else 60.0
            self.disabled_until = now + max(
                1.0, min(float(retry), 3600.0))
            self.state = "open"
            self.opened_at = now
            return
        if error_kind in ("provider_refusal", "incomplete",
                          "malformed_structured",
                          "context_too_long"):
            # Policy refusal / length truncation / shape
            # breakage is not an outage: fall back for this
            # request, but do not count toward opening the
            # circuit or disable the route.
            return
        if error_kind in ("not_served", "silent_reroute",
                          "privacy_policy_unavailable"):
            # 404 quarantine (incl. OpenRouter data-policy 404:
            # route around it for an hour, never strip the deny)
            self.disabled_reason = "not_served"
            self.disabled_until = now + 3600.0
            self.state = "open"
            self.opened_at = now
            return
        # 5xx / timeout / transport / empty / malformed
        self.consecutive_failures += 1
        if self.state == "half_open" or \
                self.consecutive_failures >= 3:
            self.state = "open"
            self.opened_at = now
            self.cooldown_s = min(900.0, max(60.0, self.cooldown_s * 2)
                                  if self.consecutive_failures > 3
                                  else 60.0)

    def reset(self) -> None:
        with self._lock:
            self._reset_locked()

    def _reset_locked(self) -> None:
        """Key replaced / user retry: clear disablement."""
        self.__init__()  # type: ignore[misc]

    def to_dict(self) -> dict:
        self._sanitize()
        return {"state": self.state,
                "consecutive_failures":
                min(self.consecutive_failures, 10 ** 9),
                "cooldown_s": self.cooldown_s,
                "disabled_reason": self.disabled_reason[:64]
                if isinstance(self.disabled_reason, str) else ""}


class HealthStore:
    """Health + breakers keyed by (provider, model). Thread-safe.

    Breaker disablement (retired / key_invalid / rate_limited /
    not_served quarantine) persists to a small JSON file when a
    path is given, so a dead route is not retried after every
    restart until it fails again. EWMA health stays in memory:
    yesterday's latency must not win forever."""

    def __init__(self, state_path=None) -> None:
        self._lock = threading.RLock()
        self._health: Dict[Tuple[str, str], Health] = {}
        self._breakers: Dict[Tuple[str, str], Breaker] = {}
        self._state_path = Path(state_path) if state_path else None
        self.last_error: str = ""
        # Merge baseline/signature for cross-process state
        # (prod7-a): owner + second instance share this file.
        self._breaker_baseline: Dict[str, dict] = {}
        self._breaker_sig = None
        self._load_breakers()

    def _sig(self):
        if self._state_path is None:
            return None
        from friday.atomic_io import file_signature
        return file_signature(self._state_path)

    def _rows(self) -> Dict[str, dict]:
        return {
            f"{p}|{m}": {
                "disabled_reason": b.disabled_reason,
                "disabled_until": b.disabled_until,
                "opened_at": b.opened_at}
            for (p, m), b in self._breakers.items()
            if b.disabled_reason}

    def _parse_breakers(self) -> Dict[str, dict]:
        """Live quarantine rows from disk, fully validated.
        Raises on unreadable/corrupt state; absent file is
        an empty state, not corruption."""
        import json as _json
        from friday.bounded_io import read_text_capped
        try:
            data = _json.loads(read_text_capped(
                self._state_path, 1024 * 1024))
        except FileNotFoundError:
            return {}
        if not isinstance(data, dict):
            raise ValueError("breaker state malformed")
        rows: Dict[str, dict] = {}
        now = time.time()
        for key, row in list(data.items())[:4096]:
            if "|" not in key or not isinstance(row, dict):
                continue
            provider, model = key.split("|", 1)
            reason = _canon(row.get("disabled_reason"))
            if reason not in ("retired", "key_invalid",
                              "rate_limited", "not_served"):
                continue
            try:
                until = float(row.get("disabled_until") or 0)
                opened = float(row.get("opened_at") or now)
            except (TypeError, ValueError, OverflowError):
                continue
            if not _is_finite_number(until) \
                    or not _is_finite_number(opened) \
                    or until < 0 or opened < 0 \
                    or until > now + 7 * 86400:
                continue  # inf/NaN quarantine is corruption
            if until and until <= now:
                continue  # quarantine already elapsed
            p_key, m_key = self._key(provider, model)
            rows[f"{p_key}|{m_key}"] = {
                "disabled_reason": reason,
                "disabled_until": until,
                "opened_at": opened}
        return rows

    def _adopt_rows(self, rows: Dict[str, dict]) -> Dict[str, dict]:
        """Merge disk quarantine rows into memory against
        the baseline: disk changes win where we did not
        change the same route; concurrent changes keep the
        stronger quarantine (a reset racing a fresh
        disablement must not resurrect a dead route)."""
        ours = self._rows()
        base = self._breaker_baseline
        merged = {}
        for key in set(base) | set(ours) | set(rows):
            our, disk = ours.get(key), rows.get(key)
            if our == base.get(key):
                chosen = disk
            elif disk == base.get(key):
                chosen = our
            elif our is None:
                chosen = disk
            elif disk is None:
                chosen = our
            else:
                def _strength(row):
                    permanent = row["disabled_reason"] in (
                        "retired", "key_invalid")
                    return (permanent, row["disabled_until"],
                            row["opened_at"])
                chosen = max((our, disk), key=_strength)
            if chosen is not None:
                merged[key] = dict(chosen)
        for key, row in merged.items():
            provider, model = key.split("|", 1)
            breaker = self._breakers.setdefault(
                (provider, model), Breaker())
            breaker.disabled_reason = row["disabled_reason"]
            breaker.disabled_until = row["disabled_until"]
            breaker.opened_at = row["opened_at"]
            breaker.state = "open"
        for key in set(base) | set(ours):
            if key not in merged and ours.get(key) == base.get(key):
                provider, model = key.split("|", 1)
                breaker = self._breakers.get((provider, model))
                if breaker is not None and breaker.disabled_reason:
                    breaker.disabled_reason = ""
                    breaker.disabled_until = 0.0
        self._breaker_baseline = {
            key: dict(row) for key, row in rows.items()}
        return merged

    def _heal_state_file(self):
        """Quarantine a linked/wrong-type breaker file
        aside (prod30-a); dest or None. A symlink/
        hardlink imported a foreign profile's breaker
        quarantine and then wedged every persist
        against the lock/writer refusal, so a fresh
        disablement was lost on restart with boot
        silent; a FIFO/folder wedged the same way.
        The link target/other name keeps its data;
        in-memory breakers stand and re-persist at
        this store's own path. Must run before
        interprocess_lock(state_path), which refuses
        a hardlinked leaf. Raises on genuine failure.
        """
        if self._state_path is None:
            return None
        from friday.atomic_io import (
            recover_linked_or_wrong_type_state_file)
        dest = recover_linked_or_wrong_type_state_file(
            self._state_path)
        if dest is not None:
            self.last_error = (
                "breaker state was not a regular file; "
                f"quarantined to {dest.name} (contents "
                "preserved; a link's target is untouched) "
                "and restarted from in-memory breakers")
            logger.warning("%s", self.last_error)
            self._breaker_baseline = {}
            self._breaker_sig = None
        return dest

    def _refresh_breakers(self) -> None:
        if self._state_path is None:
            return
        if self._sig() == self._breaker_sig:
            return
        with self._lock:
            if self._sig() == self._breaker_sig:
                return
            try:
                if self._heal_state_file() is not None:
                    return
            except Exception as exc:  # noqa: BLE001
                self.last_error = (
                    "breaker state is not a regular file "
                    "and could not be quarantined: "
                    f"{type(exc).__name__}")
                logger.warning("%s", self.last_error)
                self._breaker_sig = self._sig()
                return
            from friday.atomic_io import interprocess_lock
            with interprocess_lock(self._state_path):
                if self._sig() == self._breaker_sig:
                    return
                try:
                    rows = self._parse_breakers()
                except Exception as exc:  # noqa: BLE001
                    self.last_error = (
                        "breaker state unreadable: "
                        f"{type(exc).__name__}")
                    logger.warning("%s", self.last_error)
                    self._breaker_sig = self._sig()
                    return
                self._adopt_rows(rows)
                self._breaker_sig = self._sig()

    def _load_breakers(self) -> None:
        if self._state_path is None:
            return
        try:
            if self._heal_state_file() is not None:
                return
        except Exception as exc:  # noqa: BLE001
            self.last_error = (
                "breaker state is not a regular file "
                "and could not be quarantined: "
                f"{type(exc).__name__}")
            logger.warning("%s", self.last_error)
            self._breaker_sig = self._sig()
            return
        try:
            rows = self._parse_breakers()
        except Exception as exc:  # noqa: BLE001
            # Corrupt state must not brick routing, but lost
            # breaker disablement (dead route retried) is
            # recorded with its type.
            self.last_error = ("breaker state unreadable: "
                               f"{type(exc).__name__}")
            logger.warning("%s", self.last_error)
            self._breaker_sig = self._sig()
            return
        self._adopt_rows(rows)
        self._breaker_sig = self._sig()

    def _persist_breakers(self) -> None:
        if self._state_path is None:
            return
        try:
            import json as _json
            from friday.atomic_io import (
                interprocess_lock, write_text_atomic)
            _healed = self._heal_state_file()
            # Serialised merge, never a stale whole-file
            # write (prod7-a): the second instance observing
            # one route erased the owner's quarantine of
            # another, resurrecting a dead/key-invalid route.
            with self._lock, interprocess_lock(self._state_path):
                if _healed is not None:
                    # Foreign/linked file quarantined
                    # above: persist in-memory breakers
                    # whole, never merge the foreign rows.
                    data = self._rows()
                    write_text_atomic(
                        self._state_path, _json.dumps(data))
                    self._breaker_baseline = {
                        key: dict(row)
                        for key, row in data.items()}
                    self._breaker_sig = self._sig()
                    return
                try:
                    rows = self._parse_breakers()
                except Exception as exc:  # noqa: BLE001
                    self.last_error = (
                        "breaker state unreadable: "
                        f"{type(exc).__name__}")
                    logger.warning("%s", self.last_error)
                    rows = None
                if rows is not None:
                    data = self._adopt_rows(rows)
                else:
                    # Corrupt original is the only copy of
                    # the quarantine history (prod10-a):
                    # preserve it beside the state file
                    # before replacing, and if it cannot
                    # be preserved do not overwrite it at
                    # all -- memory keeps the live rows
                    # and last_error says persist failed.
                    from friday.atomic_io import (
                        quarantine_copy)
                    kept = quarantine_copy(self._state_path)
                    if kept is None:
                        raise OSError(
                            "corrupt breaker state could "
                            "not be quarantined; refusing "
                            "to overwrite it")
                    self.last_error = (
                        "breaker state was corrupt; "
                        f"quarantined to {kept.name}")
                    data = self._rows()
                write_text_atomic(
                    self._state_path, _json.dumps(data))
                self._breaker_baseline = {
                    key: dict(row) for key, row in data.items()}
                self._breaker_sig = self._sig()
        except Exception as exc:  # noqa: BLE001
            self.last_error = ("breaker persist failed: "
                               f"{type(exc).__name__}")
            logger.warning("%s", self.last_error)

    @staticmethod
    def _key(provider, model):
        import unicodedata as _ud
        def _fold(v, cap, lower=False):
            if not isinstance(v, str):
                return ""
            if v.isascii() and v == v.strip():
                # NFKC is the identity on ASCII and no ASCII
                # character is a format character: the fold
                # is exact without per-character category
                # checks (routing hot path, 39 folds/decision).
                text = v
            else:
                text = "".join(
                    ch for ch in _ud.normalize(
                        "NFKC", v.strip())
                    if _ud.category(ch) != "Cf")
            return (text.lower() if lower else text)[:cap]
        return (_fold(provider, 128, lower=True),
                _fold(model, 256))

    def health(self, provider: str, model: str) -> Health:
        key = self._key(provider, model)
        with self._lock:
            if key not in self._health \
                    and len(self._health) >= 8192:
                self._health.pop(next(iter(self._health)))
            return self._health.setdefault(key, Health())

    def breaker(self, provider: str, model: str) -> Breaker:
        key = self._key(provider, model)
        self._refresh_breakers()
        with self._lock:
            if key not in self._breakers \
                    and len(self._breakers) >= 8192:
                # Disablement holds are never the eviction
                # victim: evict the oldest non-disabled
                # breaker, or exceed the cap if all hold.
                for old_key, old in list(self._breakers.items()):
                    if not getattr(old, "disabled_reason", ""):
                        self._breakers.pop(old_key)
                        break
            return self._breakers.setdefault(key, Breaker())

    def observe(self, provider: str, model: str, *, ok: bool,
                latency_s: float, tool_valid: bool = True,
                error_kind: str = "",
                retry_after_s: Optional[float] = None,
                now: Optional[float] = None) -> None:
        ok = ok is True and not (
            isinstance(error_kind, str) and error_kind.strip()
            and _canon(error_kind) not in (
                "none", "error_free", "no_error", "not_failed",
                "failure_free", "ok", "success"))
        # Health + breaker + persist are one observation: a
        # concurrent observe must not interleave half of it.
        self._refresh_breakers()
        with self._lock:
            self.health(provider, model).observe(
                ok=ok, latency_s=latency_s, tool_valid=tool_valid,
                error_kind=error_kind, now=now)
            breaker = self.breaker(provider, model)
            if ok:
                breaker.on_success()
            else:
                breaker.on_failure(
                    error_kind or "error",
                    retry_after_s=retry_after_s, now=now)
            self._persist_breakers()

    def reset_provider(self, provider: str) -> None:
        """Key changed: 401 disablement clears for that provider."""
        self._refresh_breakers()
        with self._lock:
            for (p, _m), breaker in self._breakers.items():
                if p == self._key(provider, "")[0] and \
                        breaker.disabled_reason == "key_invalid":
                    breaker.reset()
            self._persist_breakers()

    def view(self) -> dict:
        # Snapshot under the lock without health()/breaker()
        # recreating (or evicting) entries being viewed.
        self._refresh_breakers()
        with self._lock:
            keys = sorted(set(self._health) | set(self._breakers))
            return {
                f"{provider}/{model}": {
                    "health": self._health[
                        (provider, model)].to_dict()
                    if (provider, model) in self._health
                    else Health().to_dict(),
                    "breaker": self._breakers[
                        (provider, model)].to_dict()
                    if (provider, model) in self._breakers
                    else Breaker().to_dict(),
                }
                for provider, model in keys}
