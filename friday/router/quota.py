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

import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Optional, Tuple

from friday.router.providers import ProviderSpec, Role, ROLE_RESERVES

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover - py<3.9, not supported
    ZoneInfo = None  # type: ignore


def _tz(name: str):
    if ZoneInfo is None or not name or name == "UTC":
        return timezone.utc
    try:
        return ZoneInfo(name)
    except Exception:
        return timezone.utc


def day_key(reset_tz: str, now: float) -> str:
    return datetime.fromtimestamp(now, tz=_tz(reset_tz)).strftime(
        "%Y-%m-%d")


def next_reset(reset_tz: str, now: float) -> float:
    tz = _tz(reset_tz)
    local = datetime.fromtimestamp(now, tz=tz)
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
        self._conn = self._open()

    def _open(self) -> sqlite3.Connection:
        try:
            conn = sqlite3.connect(str(self.path),
                                   check_same_thread=False)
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
            return conn
        except sqlite3.DatabaseError:
            # Corrupt ledger must not take JARVIS down: quarantine
            # the bad file and start fresh, honestly.
            stamp = time.strftime("%Y%m%d%H%M%S")
            for suffix in ("", "-wal", "-shm"):
                side = Path(str(self.path) + suffix)
                try:
                    if side.exists():
                        side.rename(self.path.with_name(
                            self.path.stem
                            + f".corrupt-{stamp}.db" + suffix))
                except OSError:
                    pass
            conn = sqlite3.connect(str(self.path),
                                   check_same_thread=False)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA busy_timeout=5000")
            self._create(conn)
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
        now = time.time() if now is None else now
        counted = 1 if (ok or spec.quota.failed_counts) else 0
        with self._lock:
            self._conn.execute(
                "INSERT INTO router_usage VALUES (?,?,?,?,?,?,?,?,?)",
                (now, day_key(spec.quota.reset_tz, now), spec.id,
                 model_id, role.value, 1 if ok else 0, counted,
                 int(tokens_in), int(tokens_out)))
            self._conn.commit()

    def used_today(self, spec: ProviderSpec,
                   now: Optional[float] = None) -> int:
        now = time.time() if now is None else now
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(SUM(counted),0) FROM router_usage"
                " WHERE provider=? AND day=?",
                (spec.id, day_key(spec.quota.reset_tz, now))).fetchone()
        return int(row[0])

    def used_last_minute(self, spec: ProviderSpec,
                         now: Optional[float] = None) -> int:
        now = time.time() if now is None else now
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(SUM(counted),0) FROM router_usage"
                " WHERE provider=? AND ts>?",
                (spec.id, now - 60.0)).fetchone()
        return int(row[0])

    def tokens_last_minute(self, spec: ProviderSpec,
                           now: Optional[float] = None) -> int:
        now = time.time() if now is None else now
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(SUM(tokens_in+tokens_out),0)"
                " FROM router_usage WHERE provider=? AND ts>?",
                (spec.id, now - 60.0)).fetchone()
        return int(row[0])

    def used_today_model(self, spec, model_id, now=None) -> int:
        now = time.time() if now is None else now
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(SUM(counted),0) FROM router_usage"
                " WHERE provider=? AND model=? AND day=?",
                (spec.id, model_id,
                 day_key(spec.quota.reset_tz, now))).fetchone()
        return int(row[0])

    def tokens_today_model(self, spec, model_id, now=None) -> int:
        now = time.time() if now is None else now
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(SUM(tokens_in+tokens_out),0)"
                " FROM router_usage WHERE provider=? AND model=?"
                " AND day=?",
                (spec.id, model_id,
                 day_key(spec.quota.reset_tz, now))).fetchone()
        return int(row[0])

    def neurons_used_today(self, spec, now=None) -> float:
        now = time.time() if now is None else now
        total = 0.0
        with self._lock:
            rows = self._conn.execute(
                "SELECT model, COALESCE(SUM(tokens_in),0),"
                " COALESCE(SUM(tokens_out),0),"
                " COALESCE(SUM(counted),0) FROM router_usage"
                " WHERE provider=? AND day=? GROUP BY model",
                (spec.id, day_key(spec.quota.reset_tz, now))).fetchall()
        for model_id, tin, tout, counted in rows:
            model = spec.model(model_id)
            if model is None:
                continue
            # Estimate when token counts missing: 500in/300out.
            tin = tin or counted * 500
            tout = tout or counted * 300
            total += (tin / 1000.0 * model.neurons_per_1k_in
                      + tout / 1000.0 * model.neurons_per_1k_out)
        return total

    def headroom(self, spec: ProviderSpec, role: Role,
                 *, est_tokens: int = 0, model_id: str = "",
                 now: Optional[float] = None) -> Tuple[bool, str]:
        """(allowed, reason). Role reserves: non-reserve roles may
        not spend the reserved slice of the daily quota."""
        now = time.time() if now is None else now
        q = spec.quota
        model = spec.model(model_id) if model_id else None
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
                        "SELECT COALESCE(SUM(counted),0) FROM"
                        " router_usage WHERE provider=? AND model=?"
                        " AND ts>?",
                        (spec.id, model_id, now - 60.0)).fetchone()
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
        model = spec.model(model_id) if model_id else None
        if spec.quota.neurons_per_day:
            return min(1.0, self.neurons_used_today(spec, now)
                       / spec.quota.neurons_per_day)
        if model is not None and model.rpd:
            return min(1.0, self.used_today_model(
                spec, model_id, now) / model.rpd)
        if not spec.quota.rpd:
            return 0.0
        return min(1.0, self.used_today(spec, now) / spec.quota.rpd)

    def view(self, spec: ProviderSpec,
             now: Optional[float] = None) -> dict:
        now = time.time() if now is None else now
        return {
            "provider": spec.id,
            "used_today": self.used_today(spec, now),
            "neurons_used_today": round(
                self.neurons_used_today(spec, now), 1)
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
    success_ewma: float = 1.0
    tool_valid_ewma: float = 1.0
    samples: int = 0
    last_error_kind: str = ""
    updated_at: float = 0.0

    def observe(self, *, ok: bool, latency_s: float,
                tool_valid: bool = True, error_kind: str = "",
                now: Optional[float] = None, alpha: float = 0.3) -> None:
        now = time.time() if now is None else now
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
        self.samples += 1
        self.last_error_kind = error_kind
        self.updated_at = now

    def to_dict(self) -> dict:
        return {"latency_ewma_s": round(self.latency_ewma_s, 3),
                "success_ewma": round(self.success_ewma, 3),
                "tool_valid_ewma": round(self.tool_valid_ewma, 3),
                "samples": self.samples,
                "last_error_kind": self.last_error_kind}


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
        now = time.time() if now is None else now
        if self.disabled_reason:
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
        now = time.time() if now is None else now
        if self.disabled_reason:
            if self.disabled_until and now >= self.disabled_until:
                return True, "cooldown_elapsed"
            return False, self.disabled_reason
        if self.state == "open" and \
                now - self.opened_at < self.cooldown_s:
            return False, "circuit_open"
        if self.state == "half_open" and self._half_open_probe_taken:
            return False, "circuit_half_open_probe_in_flight"
        return True, self.state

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
        now = time.time() if now is None else now
        self._half_open_probe_taken = False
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
            self.disabled_until = now + (retry_after_s or 60.0)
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
        return {"state": self.state,
                "consecutive_failures": self.consecutive_failures,
                "cooldown_s": self.cooldown_s,
                "disabled_reason": self.disabled_reason}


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
        self._load_breakers()

    def _load_breakers(self) -> None:
        if self._state_path is None:
            return
        try:
            import json as _json
            data = _json.loads(self._state_path.read_text(
                encoding="utf-8"))
        except Exception:
            return  # corrupt/absent state never bricks routing
        now = time.time()
        for key, row in (data or {}).items():
            if "|" not in key or not isinstance(row, dict):
                continue
            provider, model = key.split("|", 1)
            reason = str(row.get("disabled_reason") or "")
            until = float(row.get("disabled_until") or 0)
            if not reason:
                continue
            if until and until <= now:
                continue  # quarantine already elapsed
            breaker = Breaker(state="open",
                              disabled_reason=reason,
                              disabled_until=until,
                              opened_at=float(
                                  row.get("opened_at") or now))
            self._breakers[(provider, model)] = breaker

    def _persist_breakers(self) -> None:
        if self._state_path is None:
            return
        try:
            import json as _json
            import os as _os
            with self._lock:
                data = {
                    f"{p}|{m}": {
                        "disabled_reason": b.disabled_reason,
                        "disabled_until": b.disabled_until,
                        "opened_at": b.opened_at}
                    for (p, m), b in self._breakers.items()
                    if b.disabled_reason}
            self._state_path.parent.mkdir(parents=True,
                                          exist_ok=True)
            tmp = self._state_path.with_suffix(".tmp")
            tmp.write_text(_json.dumps(data), encoding="utf-8")
            _os.replace(tmp, self._state_path)
        except Exception:
            pass

    def health(self, provider: str, model: str) -> Health:
        with self._lock:
            return self._health.setdefault((provider, model), Health())

    def breaker(self, provider: str, model: str) -> Breaker:
        with self._lock:
            return self._breakers.setdefault((provider, model), Breaker())

    def observe(self, provider: str, model: str, *, ok: bool,
                latency_s: float, tool_valid: bool = True,
                error_kind: str = "",
                retry_after_s: Optional[float] = None,
                now: Optional[float] = None) -> None:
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
                if p == provider and \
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
