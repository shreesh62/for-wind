"""Hardening (slice 8): latency/idle budgets, offline drill, kill
switch, audit hash-chain verification, profile backup/export/import.

Everything fails safe and says so: offline work queues honestly,
the kill switch stops mid-task, a tampered audit chain fails
verification, and profile backups exclude secrets, carry a hash
manifest, and import only into a fresh folder with traversal and
quota guards.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Callable, Dict, List, Optional

from friday.escalation.core import leak_scan

SECRET_NAME_HINTS = ("credential", "secret", "password", "token",
                     ".key", ".pem", "id_rsa", ".env")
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

    def check(self, op: str, elapsed_ms: float) -> dict:
        budget = getattr(self, f"{op}_ms", None)
        if budget is None:
            return {"op": op, "ok": True, "detail": "no budget set"}
        return {"op": op, "ok": elapsed_ms <= budget,
                "elapsed_ms": round(elapsed_ms, 2), "budget_ms": budget,
                "detail": "within budget" if elapsed_ms <= budget
                else f"{op} took {elapsed_ms:.0f}ms over "
                     f"{budget:.0f}ms budget; profile before adding "
                     "features"}

    def check_idle(self, cpu_percent: float, ram_mb: float) -> dict:
        ok = cpu_percent <= self.idle_cpu_percent_one_core and \
            ram_mb <= self.idle_ram_mb
        return {"ok": ok, "cpu_percent": cpu_percent, "ram_mb": ram_mb,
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
        {"capability": "local model reasoning", "works": local_model,
         "detail": "on-device model" if local_model else
         "no local model installed; reasoning queues"},
        {"capability": "free-tier cloud models", "works": False,
         "detail": "offline; requests queue, never fake an answer"},
        {"capability": "big-AI escalation", "works": False,
         "detail": "needs Chrome + network; "
         + ("this task queues until back online"
            if escalation_needed else "not needed right now")},
        {"capability": "laptop-off cloud queue sync",
         "works": False,
         "detail": "local outbox keeps tasks safely"
         if queue_available else "queue not configured"},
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
    trail = AuditTrail(Path(path))
    entries = trail.entries()
    ok = trail.verify()
    return {"ok": ok, "entries": len(entries),
            "detail": "hash chain intact" if ok else
            "AUDIT TAMPERED or corrupt: chain does not verify; "
            "investigate before trusting history"}


# ---------------------------------------------------------------- backup
def _is_secret_name(name: str) -> bool:
    lowered = name.lower()
    return any(hint in lowered for hint in SECRET_NAME_HINTS)


def backup_profile(profile_dir: Path, dest: Path) -> dict:
    """Zip a profile with a hash manifest; secrets never included."""
    profile_dir, dest = Path(profile_dir), Path(dest)
    if not profile_dir.is_dir():
        return {"status": "refused", "detail": "profile folder missing"}
    manifest: Dict[str, str] = {}
    skipped: List[str] = []
    total = 0
    files = [p for p in sorted(profile_dir.rglob("*")) if p.is_file()]
    if len(files) > MAX_BACKUP_FILES:
        return {"status": "refused",
                "detail": f"too many files ({len(files)})"}
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            rel = path.relative_to(profile_dir).as_posix()
            if _is_secret_name(rel):
                skipped.append(f"{rel}: secret-looking name excluded")
                continue
            data = path.read_bytes()
            total += len(data)
            if total > MAX_BACKUP_BYTES:
                return {"status": "refused",
                        "detail": "profile exceeds backup size cap"}
            if rel.endswith((".toml", ".json", ".md", ".txt")) and \
                    leak_scan(data.decode("utf-8", errors="replace")):
                skipped.append(f"{rel}: contains secret-like content, "
                               "excluded")
                continue
            manifest[rel] = hashlib.sha256(data).hexdigest()
            archive.writestr(rel, data)
        archive.writestr("backup-manifest.json", json.dumps(
            {"version": 1, "created_at": time.time(),
             "files": manifest}, indent=1))
    return {"status": "ok", "dest": str(dest),
            "files": len(manifest), "bytes": total,
            "skipped": skipped,
            "note": "credentials stay in the OS keychain and are "
                    "never in backups; re-enter keys after restore"}


def restore_profile(backup: Path, dest_dir: Path, *,
                    overwrite: bool = False) -> dict:
    backup, dest_dir = Path(backup), Path(dest_dir)
    if dest_dir.exists() and any(dest_dir.iterdir()) and not overwrite:
        return {"status": "refused",
                "detail": "destination not empty; pass overwrite "
                          "explicitly or pick a fresh folder"}
    try:
        archive = zipfile.ZipFile(backup)
    except (zipfile.BadZipFile, OSError) as exc:
        return {"status": "refused", "detail": f"bad backup: {exc}"}
    infos = archive.infolist()
    if len(infos) > MAX_BACKUP_FILES + 1:
        return {"status": "refused", "detail": "too many members"}
    manifest = {}
    if "backup-manifest.json" in archive.namelist():
        try:
            manifest = json.loads(
                archive.read("backup-manifest.json")).get("files", {})
        except ValueError:
            return {"status": "refused",
                    "detail": "corrupt backup manifest"}
    restored, quarantined = [], []
    total = 0
    for info in infos:
        name = info.filename
        if name == "backup-manifest.json" or name.endswith("/"):
            continue
        pure = PurePosixPath(name.replace("\\", "/"))
        if pure.is_absolute() or ".." in pure.parts or \
                re.match(r"^[A-Za-z]:", name) or \
                (info.external_attr >> 16) & 0o170000 == 0o120000 or \
                _is_secret_name(name):
            quarantined.append(f"{name}: unsafe/secret entry refused")
            continue
        data = archive.read(info)
        total += len(data)
        if total > MAX_BACKUP_BYTES:
            return {"status": "refused",
                    "detail": "backup exceeds size cap"}
        expected = manifest.get(name)
        if expected and hashlib.sha256(data).hexdigest() != expected:
            quarantined.append(f"{name}: hash mismatch, not restored")
            continue
        target = dest_dir.joinpath(*pure.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        restored.append(name)
    return {"status": "ok" if restored else "empty",
            "restored": restored, "quarantined": quarantined,
            "manifest_verified": bool(manifest)}


class HardeningController:
    """Kill switch + budgets + drill, one status surface."""

    def __init__(self, profile_dir: Path, kill=None) -> None:
        from friday.human import KillSwitch
        self.profile_dir = Path(profile_dir)
        self.kill = kill or KillSwitch()
        self.budgets = LatencyBudgets()

    def status_view(self) -> dict:
        audit_path = self.profile_dir / "repair" / "repair-audit.jsonl"
        return {
            "killed": self.kill.tripped,
            "budgets": vars(self.budgets),
            "audit": verify_audit_chain(audit_path)
            if audit_path.exists() else
            {"ok": True, "entries": 0, "detail": "no audit trail yet"},
            "offline_drill": offline_drill(local_model=False,
                                           queue_available=True),
        }
