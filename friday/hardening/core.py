"""Hardening (slice 8): latency/idle budgets, offline drill, kill
switch, audit hash-chain verification, profile backup/export/import.

Everything fails safe and says so: offline work queues honestly,
the kill switch stops mid-task, a tampered audit chain fails
verification, and profile backups exclude secrets, carry a hash
manifest, and import only into a fresh folder with traversal and
quota guards.
"""
from __future__ import annotations

import json
import math
import re
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable, Optional

from friday.escalation.core import leak_scan
from friday.exc_note import exc_note

SECRET_NAME_HINTS = ("credential", "secret", "password", "passwd",
                     "token", "api_key", "apikey", "keychain",
                     ".key", ".pem", ".p12", ".pfx", ".keystore",
                     "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa",
                     ".env", ".netrc", ".npmrc", ".pypirc",
                     "privatekey", "private_key", "ssh_key",
                     "encryption_key", "signing_key", "oauth",
                     "bearer", "vault", "kubeconfig",
                     "backup_code", "backup-code", "recovery_code",
                     "recovery-code", "totp", "passphrase",
                     "keystore", "wallet", "seedphrase",
                     "logins.json", "login data", "key4.db",
                     "service-account", "auth.json",
                     ".jks", ".keytab", ".ppk", ".kdbx", "2fa",
                     "security_answer", "secret_answer",
                     "encryptionkey", "signingkey",
                     "accesskey", "sshkey", "keypair",
                     "keyring", "pass_phrase", "seed_phrase",
                     "mnemonic_phrase", "recovery_phrase",
                     ".gnupg")
_SECRET_NAME_PARTS = {"auth", "cookie", "cookies", "session",
                      "private", "passwd", "jwt", "seed",
                      "mnemonic", "otp", "totp", "shadow",
                      "passphrase", "netrc", "kubeconfig", "cvv",
                      "cvc"}
MAX_BACKUP_FILES = 5000
MAX_BACKUP_BYTES = 1024 * 1024 * 1024


@dataclass
class LatencyBudgets:
    fastpath_ms: float = 50.0
    routing_ms: float = 5.0
    recall_ms: float = 250.0
    panel_ms: float = 300.0
    idle_cpu_percent_one_core: float = 5.0
    idle_ram_mb: float = 300.0

    @staticmethod
    def _finite(value, default=None):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return default
        try:
            value = float(value)
        except OverflowError:
            return default
        return value if math.isfinite(value) else default

    def check(self, op: str, elapsed_ms: float) -> dict:
        op = op if isinstance(op, str) else ""
        budget = self._finite(getattr(self, f"{op}_ms", None))
        elapsed = self._finite(elapsed_ms)
        if budget is None or budget <= 0:
            return {"op": op[:50], "ok": False,
                    "detail": "no valid budget set; unknown, not ok"}
        if elapsed is None or elapsed < 0:
            return {"op": op[:50], "ok": False, "budget_ms": budget,
                    "detail": "elapsed time invalid; unknown, not ok"}
        return {"op": op[:50], "ok": elapsed <= budget,
                "elapsed_ms": round(elapsed, 2), "budget_ms": budget,
                "detail": "within budget" if elapsed <= budget
                else f"{op[:50]} took {elapsed:.0f}ms over "
                     f"{budget:.0f}ms budget; profile before adding "
                     "features"}

    def check_idle(self, cpu_percent: float, ram_mb: float) -> dict:
        cpu = self._finite(cpu_percent)
        ram = self._finite(ram_mb)
        cpu_budget = self._finite(self.idle_cpu_percent_one_core)
        ram_budget = self._finite(self.idle_ram_mb)
        ok = (cpu is not None and ram is not None
              and cpu_budget is not None and ram_budget is not None
              and 0 <= cpu <= cpu_budget and 0 <= ram <= ram_budget)
        return {"ok": ok, "cpu_percent": cpu, "ram_mb": ram,
                "detail": "idle buddy budget held" if ok else
                "idle budget breached: unload models, defer "
                "background work"}

    def measure(self, op: str, fn: Callable):
        started = time.perf_counter()
        result = fn()
        elapsed = (time.perf_counter() - started) * 1000.0
        return result, self.check(op, elapsed)


def offline_drill(*, local_model: bool, queue_available: bool,
                  escalation_needed: bool = False) -> dict:
    """What still works with the network cable pulled. Honest list."""
    checks = [
        {"capability": "fastpath commands", "works": True,
         "detail": "deterministic, no network"},
        {"capability": "profile memory recall", "works": True,
         "detail": "local SQLite/FTS"},
        {"capability": "local model reasoning",
         "works": local_model is True,
         "detail": "on-device model" if local_model is True else
         "no local model installed; reasoning queues"},
        {"capability": "free-tier cloud models", "works": False,
         "detail": "offline; requests queue, never fake an answer"},
        {"capability": "big-AI escalation", "works": False,
         "detail": "needs Chrome + network; "
         + ("this task queues until back online"
            if escalation_needed is True else "not needed right now")},
        {"capability": "laptop-off cloud queue sync",
         "works": False,
         "detail": "local outbox keeps tasks safely"
         if queue_available is True else "queue not configured"},
        {"capability": "GUI work on local apps", "works": True,
         "detail": "desktop apps do not need the network"},
    ]
    return {"offline": True, "checks": checks,
            "summary": f"{sum(c['works'] for c in checks)}/"
                       f"{len(checks)} capabilities work offline; "
                       "the rest queue honestly"}


def verify_audit_chain(path: Path) -> dict:
    """Verify a hash-chained JSONL audit trail (repair format)."""
    from friday.repair import AuditTrail
    if Path(path).is_symlink() or (
            Path(path).exists() and Path(path).is_file()
            and Path(path).stat().st_nlink > 1):
        # A linked audit trail verifies someone else's file.
        return {"ok": False, "entries": 0,
                "detail": "audit trail is linked; refusing "
                          "to trust linked history"}
    try:
        trail = AuditTrail(Path(path))
        # Exact streamed count: entries() is a 5000-tail, so
        # reporting its length understated long histories.
        from friday.bounded_io import iter_lines_capped
        count = sum(1 for line in iter_lines_capped(Path(path))
                    if line.strip()) if Path(path).exists() else 0
        ok = trail.verify() is True
    except Exception as exc:  # noqa: BLE001 - unknown is not intact
        return {"ok": False, "entries": 0,
                "detail": f"audit chain could not be verified "
                          f"({exc_note(exc)}); do not trust history"}
    return {"ok": ok, "entries": min(count, 10 ** 9),
            "detail": "hash chain intact" if ok else
            "AUDIT TAMPERED or corrupt: chain does not verify; "
            "investigate before trusting history"}


# ---------------------------------------------------------------- backup
def _is_secret_name(name: str) -> bool:
    import unicodedata
    # Fullwidth/zero-width spellings name the same file on
    # the filesystems that matter; judge the normalised name.
    lowered = "".join(
        c for c in unicodedata.normalize("NFKC", name)
        if unicodedata.category(c) != "Cf").lower()
    if any(hint in lowered for hint in SECRET_NAME_HINTS):
        return True
    parts = set(re.split(r"[^a-z0-9]+", lowered))
    return bool(parts & _SECRET_NAME_PARTS)


_WINDOWS_RESERVED = {"con", "prn", "aux", "nul",
                     "conin$", "conout$"} | \
    {f"com{i}" for i in range(1, 10)} | \
    {f"lpt{i}" for i in range(1, 10)}


def _unsafe_member_name(name: str) -> Optional[str]:
    """Windows-unsafe zip member: traversal, drive, ADS colon,
    reserved device name, trailing dot/space component."""
    if not name or name.endswith("/"):
        return None
    if any(ord(c) < 0x20 or ord(c) == 0x7f for c in name):
        return "control character in name"
    normalized = name.replace("\\", "/")
    pure = PurePosixPath(normalized)
    if pure.is_absolute() or ".." in pure.parts or \
            re.match(r"^[A-Za-z]:", name):
        return "path traversal/drive"
    for part in pure.parts:
        if ":" in part:
            return "alternate data stream"
        if part.rstrip(". ") != part:
            return "trailing dot/space component"
        if part.split(".")[0].lower() in _WINDOWS_RESERVED:
            return "Windows reserved device name"
    return None


def _data_has_secret(data: bytes) -> bool:
    """Chunked secret scan for any file size. ``leak_scan``
    refuses text over 200k chars as unscannable, so scan in
    overlapping chunks; a scanner failure fails closed."""
    chunk = 100_000
    overlap = 8192
    try:
        for start in range(0, max(len(data), 1), chunk):
            piece = data[start:start + chunk + overlap]
            if leak_scan(piece.decode("utf-8", errors="replace")):
                return True
            if start + chunk >= len(data):
                break
    except Exception:  # noqa: BLE001 - unscanned is not clean
        return True
    return False


class HardeningController:
    """Kill switch + budgets + drill, one status surface."""

    def __init__(self, profile_dir: Path, kill=None,
                 drill_facts_fn=None) -> None:
        from friday.human import KillSwitch
        self.profile_dir = Path(profile_dir)
        self.kill = kill or KillSwitch()
        self.budgets = LatencyBudgets()
        # Live facts for the offline drill:
        # () -> {enabled, local_model, queue_available}. The
        # panel supplies real values; standalone defaults keep
        # the historical status shape.
        self.drill_facts_fn = drill_facts_fn
        self.last_drill: Optional[dict] = None
        self.last_drill_at: float = 0.0

    def drill_facts(self) -> dict:
        facts = {"enabled": True, "local_model": False,
                 "queue_available": True}
        if self.drill_facts_fn is not None:
            try:
                supplied = self.drill_facts_fn()
                if not isinstance(supplied, dict):
                    raise TypeError("drill facts not a dict")
                facts.update(supplied)
            except Exception as exc:
                # Unknown facts are not the optimistic
                # defaults (queue available etc.).
                facts.update({
                    "enabled": True, "local_model": False,
                    "queue_available": False,
                    "facts_error": type(exc).__name__})
        return facts

    def run_offline_drill(self) -> dict:
        """Run the drill now, unless the user turned it off
        (hardening.offline_drill_enabled)."""
        facts = self.drill_facts()
        if facts.get("facts_error"):
            return {"status": "unknown", "offline": None,
                    "checks": [],
                    "summary": "offline drill facts could "
                               "not be read "
                               f"({facts['facts_error']}); "
                               "readiness unknown, not ready"}
        if facts.get("enabled", True) is not True:
            return {"status": "disabled", "offline": None,
                    "checks": [],
                    "summary": "offline drill is off in "
                               "Settings (hardening."
                               "offline_drill_enabled)"}
        result = offline_drill(
            local_model=facts.get("local_model") is True,
            queue_available=facts.get("queue_available") is True)
        self.last_drill = result
        self.last_drill_at = time.time()
        return result

    def status_view(self) -> dict:
        import copy
        audit_path = self.profile_dir / "repair" / "repair-audit.jsonl"
        try:
            _tripped = getattr(self.kill, "tripped", None)
            # Unknown kill state fails closed, matching the
            # repair gate: "false"/1/a raising property is
            # not "not killed".
            _killed = _tripped is not False \
                and _tripped is not None
        except Exception:  # noqa: BLE001
            _killed = True
        return {
            "killed": _killed,
            # Copies: vars()/last_drill aliased live state, so
            # a status consumer could rewrite budgets/drill.
            "budgets": dict(vars(self.budgets)),
            # A broken symlink is a planted link, not "no
            # trail yet": exists() follows it to nothing and
            # reported a clean empty history.
            "audit": verify_audit_chain(audit_path)
            if audit_path.exists() or audit_path.is_symlink() else
            {"ok": True, "entries": 0, "detail": "no audit trail yet"},
            # Disabled wins over a stale earlier result.
            "offline_drill": copy.deepcopy(
                self.run_offline_drill()
                if self.drill_facts().get(
                    "enabled", True) is not True
                else self.last_drill
                if self.last_drill is not None
                else self.run_offline_drill()),
            "offline_drill_at": self.last_drill_at or None,
        }
