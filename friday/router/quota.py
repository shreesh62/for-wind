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
import math
import sqlite3
import threading
import time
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


def _is_finite_number(value) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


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


class QuotaLedger:
    """Per-provider/model/role attempt ledger. Thread-safe."""

    def __init__(self, profile_dir: Optional[Path] = None,
                 path: Optional[Path] = None) -> None:
        if path is None:
            base = Path(profile_dir) if profile_dir else Path(".")
            path = base / "router.db"
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.quarantined = None
        self._conn = self._open()

    def _open(self) -> sqlite3.Connection:
        from friday.sqlite_guard import open_resilient

        def init(conn):
            conn.execute("PRAGMA journal_mode=WAL")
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

    def headroom(self, spec: ProviderSpec, role: Role,
                 *, est_tokens: int = 0, model_id: str = "",
                 now: Optional[float] = None) -> Tuple[bool, str]:
        """(allowed, reason). Role reserves: non-reserve roles may
        not spend the reserved slice of the daily quota."""
        now = _finite_now(now)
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
        if model is not None:
            if model.rpd is not None and \
                    self.used_today_model(spec, model_id, now) \
                    >= model.rpd:
                return False, (f"per-model daily quota "
                               f"{model.rpd} spent for {model_id}")
            if model.tokens_per_day is not None and \
                    self.tokens_today_model(spec, model_id, now) \
                    + max(est_tokens, 1) > model.tokens_per_day:
                return False, "per-model daily token quota spent"
            if model.rpm is not None:
                with self._lock:
                    row = self._conn.execute(
                        "SELECT COALESCE(SUM(CASE WHEN counted=1 THEN 1 ELSE 0 END),0) FROM"
                        " router_usage WHERE provider=? AND model=?"
                        " AND ts>?",
                        (spec.id, model_id[:256] if isinstance(model_id, str) else "", now - 60.0)).fetchone()
                if int(row[0]) >= model.rpm:
                    return False, f"per-model rpm {model.rpm} reached"
        if q.neurons_per_day is not None and model is not None:
            est_neurons = (max(est_tokens, 500) / 1000.0
                           * model.neurons_per_1k_in
                           + 300 / 1000.0 * model.neurons_per_1k_out)
            if self.neurons_used_today(spec, now) + est_neurons \
                    > q.neurons_per_day:
                return False, (f"Cloudflare Neuron budget "
                               f"{q.neurons_per_day}/day would be "
                               "exceeded")
        if q.rpm is not None and \
                self.used_last_minute(spec, now) >= q.rpm:
            return False, f"rpm limit {q.rpm} reached"
        if q.tpm is not None and \
                self.tokens_last_minute(spec, now) \
                + max(est_tokens, 1) > q.tpm:
            return False, f"tpm limit {q.tpm} would be exceeded"
        if q.rpd is not None:
            used = self.used_today(spec, now)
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
        now = _finite_now(now)
        model = spec.model(model_id) if model_id else None
        if spec.quota.neurons_per_day is not None:
            if not _valid_quota(spec.quota.neurons_per_day):
                return 1.0
            used = self.neurons_used_today(spec, now)
            if not _is_finite_number(used):
                return 1.0
            return min(1.0, max(0.0, used
                                / spec.quota.neurons_per_day))
        if model is not None and model.rpd is not None:
            if not _valid_quota(model.rpd):
                return 1.0
            return min(1.0, max(0.0, self.used_today_model(
                spec, model_id, now) / model.rpd))
        if spec.quota.rpd is None:
            return 0.0
        if not _valid_quota(spec.quota.rpd):
            return 1.0
        return min(1.0, max(0.0, self.used_today(spec, now)
                            / spec.quota.rpd))

    def view(self, spec: ProviderSpec,
             now: Optional[float] = None) -> dict:
        now = _finite_now(now)
        return {
            "provider": spec.id,
            "used_today": self.used_today(spec, now),
            "neurons_used_today": (
                round(min(self.neurons_used_today(spec, now),
                          1e12), 1)
                if _is_finite_number(
                    self.neurons_used_today(spec, now))
                else None)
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

    def observe(self, *, ok: bool, latency_s: float,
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

    def allows(self, now: Optional[float] = None) -> Tuple[bool, str]:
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
        """Attempt never ran (semaphore/deadline): free the single
        half-open probe instead of bricking the model forever."""
        self._half_open_probe_taken = False

    def on_success(self) -> None:
        self.state = "closed"
        self.consecutive_failures = 0
        self.cooldown_s = 60.0
        self.disabled_reason = ""
        self.disabled_until = 0.0
        self._half_open_probe_taken = False

    def on_failure(self, error_kind: str,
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
        if error_kind in ("not_served",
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
        self._lock = threading.Lock()
        self._health: Dict[Tuple[str, str], Health] = {}
        self._breakers: Dict[Tuple[str, str], Breaker] = {}
        self._state_path = Path(state_path) if state_path else None
        self.last_error: str = ""
        self._load_breakers()

    def _load_breakers(self) -> None:
        if self._state_path is None:
            return
        try:
            import json as _json
            from friday.bounded_io import read_text_capped
            data = _json.loads(read_text_capped(
                self._state_path, 1024 * 1024))
        except FileNotFoundError:
            return
        except Exception as exc:  # noqa: BLE001
            # Corrupt state must not brick routing, but lost
            # breaker disablement (dead route retried) is
            # recorded with its type.
            self.last_error = ("breaker state unreadable: "
                               f"{type(exc).__name__}")
            logger.warning("%s", self.last_error)
            return
        if not isinstance(data, dict):
            self.last_error = "breaker state malformed; ignored"
            return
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
            if not reason:
                continue
            if until and until <= now:
                continue  # quarantine already elapsed
            breaker = Breaker(state="open",
                              disabled_reason=reason,
                              disabled_until=until,
                              opened_at=opened)
            self._breakers[self._key(provider, model)] = breaker

    def _persist_breakers(self) -> None:
        if self._state_path is None:
            return
        try:
            import json as _json
            with self._lock:
                data = {
                    f"{p}|{m}": {
                        "disabled_reason": b.disabled_reason,
                        "disabled_until": b.disabled_until,
                        "opened_at": b.opened_at}
                    for (p, m), b in self._breakers.items()
                    if b.disabled_reason}
            from friday.atomic_io import write_text_atomic
            write_text_atomic(self._state_path, _json.dumps(data))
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
            text = "".join(
                ch for ch in _ud.normalize("NFKC", v.strip())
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
        self.health(provider, model).observe(
            ok=ok, latency_s=latency_s, tool_valid=tool_valid,
            error_kind=error_kind, now=now)
        breaker = self.breaker(provider, model)
        if ok:
            breaker.on_success()
        else:
            breaker.on_failure(error_kind or "error",
                               retry_after_s=retry_after_s, now=now)
        self._persist_breakers()

    def reset_provider(self, provider: str) -> None:
        """Key changed: 401 disablement clears for that provider."""
        with self._lock:
            for (p, _m), breaker in self._breakers.items():
                if p == self._key(provider, "")[0] and \
                        breaker.disabled_reason == "key_invalid":
                    breaker.reset()
        self._persist_breakers()

    def view(self) -> dict:
        with self._lock:
            keys = sorted(set(self._health) | set(self._breakers))
        out = {}
        for provider, model in keys:
            out[f"{provider}/{model}"] = {
                "health": self.health(provider, model).to_dict(),
                "breaker": self.breaker(provider, model).to_dict(),
            }
        return out
