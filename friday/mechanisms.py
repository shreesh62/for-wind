"""Licence-clean mechanisms adopted from famous projects (P0).

Mechanisms only, no code copied:
- Stagehand: observe -> cache -> replay, self-heal exactly once.
- Snapshot-bound refs: stale ref -> second snapshot -> UNKNOWN
  needs approval (never act on a stale ref silently).
- Leon: modes with progressive toolkit disclosure.
- Pipecat: SmartTurn-style endpointing, barge-in, spoken-only text.
- OpenClaw patterns: heartbeat, SKILL.md validation, security
  audit, task ledger.
- Jan: paste-key fitness scoring, exact-approval binding.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional


# ---------------------------------------------------------- Stagehand
@dataclass
class ObservedRoutine:
    goal_key: str
    snapshot_fingerprint: str
    steps: List[dict]
    successes: int = 0
    self_heals: int = 0


class ObserveCache:
    """Observe once, cache steps bound to a snapshot fingerprint,
    replay while the fingerprint matches. On mismatch, self-heal
    exactly once (re-observe); a second mismatch is a failure."""

    def __init__(self) -> None:
        self._cache: Dict[str, ObservedRoutine] = {}

    @staticmethod
    def fingerprint(snapshot_text: str) -> str:
        return hashlib.sha256(
            " ".join((snapshot_text or "").lower().split())
            .encode()).hexdigest()[:16]

    def observe(self, goal: str, snapshot_text: str,
                steps: List[dict]) -> ObservedRoutine:
        routine = ObservedRoutine(
            goal.lower().strip(), self.fingerprint(snapshot_text),
            list(steps))
        self._cache[routine.goal_key] = routine
        return routine

    def replay(self, goal: str, snapshot_text: str, *,
               execute: Callable[[List[dict]], dict],
               reobserve: Optional[Callable[[], Any]] = None
               ) -> dict:
        routine = self._cache.get(goal.lower().strip())
        if routine is None:
            return {"status": "cache_miss",
                    "detail": "observe first; nothing cached"}
        if self.fingerprint(snapshot_text) == \
                routine.snapshot_fingerprint:
            result = execute(routine.steps)
            if result.get("ok"):
                routine.successes += 1
            return {"status": "replayed", **result}
        if routine.self_heals >= 1 or reobserve is None:
            return {"status": "stale",
                    "detail": "snapshot changed and self-heal "
                              "budget (once) is spent; re-observe "
                              "with approval"}
        routine.self_heals += 1
        fresh_snapshot, fresh_steps = reobserve()
        routine.snapshot_fingerprint = self.fingerprint(
            fresh_snapshot)
        routine.steps = list(fresh_steps)
        result = execute(routine.steps)
        return {"status": "self_healed_once", **result}


# ------------------------------------------------ snapshot-bound refs
def verify_snapshot_ref(ref: str, first_snapshot: str,
                        second_snapshot: Optional[str]) -> dict:
    """A ref is only valid in the snapshot that produced it.
    Stale ref -> verify against a second snapshot; if the element
    is UNKNOWN there, approval is required before acting."""
    if ref and ref in (first_snapshot or ""):
        return {"status": "verified", "snapshot": 1}
    if second_snapshot is None:
        return {"status": "unknown", "needs_approval": True,
                "detail": "stale ref and no second snapshot; "
                          "UNKNOWN requires approval"}
    if ref and ref in second_snapshot:
        return {"status": "verified", "snapshot": 2}
    return {"status": "unknown", "needs_approval": True,
            "detail": "ref absent from second snapshot; UNKNOWN "
                      "requires approval, never guess-click"}


# ---------------------------------------------------------- Leon modes
MODES = {
    "companion": {"tools": ["answer", "memory", "voice"],
                  "detail": "chat + memory only"},
    "operator": {"tools": ["answer", "memory", "voice", "browser",
                           "desktop", "scheduler", "credentials"],
                 "detail": "acts on the PC under toggles"},
    "developer": {"tools": ["answer", "memory", "voice", "browser",
                            "desktop", "scheduler", "credentials",
                            "repair", "benchmarks", "skills"],
                  "detail": "operator plus self-repair/benchmarks"},
}


def toolkit_for(mode: str, *, toggles: Optional[dict] = None) -> dict:
    """Progressive disclosure: tools appear by mode, and toggle-off
    tools are hidden rather than erroring later."""
    spec = MODES.get(mode, MODES["operator"])
    tools = list(spec["tools"])
    if toggles:
        mapping = {"browser": "browser", "desktop": "system_control",
                   "voice": "voice_listening",
                   "scheduler": "system_control"}
        tools = [t for t in tools
                 if toggles.get(mapping.get(t, ""), True)]
    return {"mode": mode if mode in MODES else "operator",
            "tools": tools, "detail": spec["detail"],
            "all_modes": sorted(MODES)}


# ---------------------------------------------------------- Pipecat
class SmartTurn:
    """Endpointing: end-of-turn when silence follows speech and
    the transcript looks complete (terminal punctuation or a
    command verb), else wait a little longer."""

    def __init__(self, silence_frames: int = 12,
                 max_silence_frames: int = 40) -> None:
        self.silence_frames = silence_frames
        self.max_silence_frames = max_silence_frames
        self._silence = 0
        self._heard_speech = False

    def feed(self, is_speech: bool, partial: str = "") -> bool:
        if is_speech:
            self._heard_speech = True
            self._silence = 0
            return False
        if not self._heard_speech:
            return False
        self._silence += 1
        complete = partial.strip().endswith((".", "?", "!")) or \
            bool(re.match(r"(?i)(open|play|search|remind|send|"
                          r"check|what|when|where)\b",
                          partial.strip()))
        threshold = self.silence_frames if complete \
            else self.max_silence_frames
        if self._silence >= threshold:
            self._silence = 0
            self._heard_speech = False
            return True
        return False


def spoken_only(text: str, max_chars: int = 600) -> str:
    """Text safe to speak: no markdown, code, URLs or tables."""
    out = re.sub(r"```.*?```", " (code omitted) ", text or "",
                 flags=re.S)
    out = re.sub(r"https?://\S+", "a link", out)
    out = re.sub(r"[#*_`>|]", "", out)
    out = re.sub(r"\s+", " ", out).strip()
    return out[:max_chars]


class BargeIn:
    """Speaking state that user speech interrupts immediately."""

    def __init__(self) -> None:
        self.speaking = False
        self.interrupted = 0

    def start_speaking(self) -> None:
        self.speaking = True

    def user_speech(self) -> bool:
        if self.speaking:
            self.speaking = False
            self.interrupted += 1
            return True
        return False

    def finish(self) -> None:
        self.speaking = False


# ---------------------------------------------------------- OpenClaw
class Heartbeat:
    """Periodic liveness + due-work tick, kill-aware."""

    def __init__(self, tick: Callable[[], dict], *,
                 interval_s: float = 60.0, kill=None) -> None:
        self._tick = tick
        self.interval_s = interval_s
        self.kill = kill
        self.beats = 0
        self.last: dict = {}
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def beat(self) -> dict:
        if self.kill is not None and getattr(
                self.kill, "tripped", False):
            self.last = {"status": "killed"}
            return self.last
        self.beats += 1
        self.last = {"status": "ok", "beat": self.beats,
                     "ts": time.time(), **(self._tick() or {})}
        return self.last

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()

        def run():
            while not self._stop.wait(self.interval_s):
                self.beat()
        self._thread = threading.Thread(target=run, daemon=True,
                                        name="jarvis-heartbeat")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def status(self) -> dict:
        return {"beats": self.beats, "last": self.last,
                "running": bool(self._thread
                                and self._thread.is_alive())}


def validate_skill_md(text: str) -> dict:
    """SKILL.md pattern: frontmatter name+description required,
    no secret-looking content, bounded size."""
    problems = []
    if len(text or "") > 200_000:
        problems.append("skill file too large")
    match = re.match(r"^---\n(.*?)\n---\n", text or "", re.S)
    if not match:
        problems.append("missing YAML frontmatter")
        meta = {}
    else:
        meta = dict(re.findall(r"^(\w+):\s*(.+)$", match.group(1),
                               re.M))
        for key in ("name", "description"):
            if not meta.get(key):
                problems.append(f"frontmatter missing {key}")
    if re.search(r"(?i)(api[_ ]?key|password|secret)\s*[:=]\s*\S+",
                 text or ""):
        problems.append("secret-looking content in skill")
    return {"ok": not problems, "problems": problems, "meta": meta}


def security_audit(*, settings: dict, toggles: dict,
                   providers: List[dict]) -> dict:
    """Static audit of the live configuration (no secrets read)."""
    findings = []
    if settings.get("router.allow_personal_nvidia"):
        findings.append("NVIDIA personal toggle present: it is "
                        "hard-blocked and ignored; remove it")
    for provider in providers:
        if provider.get("id") == "nvidia" and \
                provider.get("privacy") != "public_only":
            findings.append("NVIDIA privacy must stay public_only")
        if "groq" in str(provider.get("id", "")).lower():
            findings.append("Groq provider present: forbidden")
    if toggles.get("shopping_payments") and not settings.get(
            "payments.exact_approval", True):
        findings.append("payments without exact approval")
    return {"ok": not findings, "findings": findings,
            "checked": ["nvidia_personal_hard_block", "no_groq",
                        "payments_exact_approval"]}


class TaskLedger:
    """Append-only task ledger (JSONL) with hash chaining."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def record(self, task_id: str, status: str,
               detail: str = "") -> dict:
        with self._lock:
            prev = ""
            if self.path.is_file():
                lines = self.path.read_text(
                    encoding="utf-8").splitlines()
                if lines:
                    prev = json.loads(lines[-1]).get("hash", "")
            entry = {"id": uuid.uuid4().hex[:12], "task": task_id,
                     "status": status, "detail": detail[:500],
                     "ts": time.time(), "prev": prev}
            entry["hash"] = hashlib.sha256(json.dumps(
                entry, sort_keys=True).encode()).hexdigest()[:16]
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry) + "\n")
            return entry

    def entries(self, limit: int = 50) -> List[dict]:
        if not self.path.is_file():
            return []
        lines = self.path.read_text(encoding="utf-8").splitlines()
        return [json.loads(l) for l in lines[-limit:]]

    def verify(self) -> bool:
        prev = ""
        for entry in self.entries(limit=100000):
            if entry.get("prev") != prev:
                return False
            check = dict(entry)
            digest = check.pop("hash")
            if hashlib.sha256(json.dumps(
                    check, sort_keys=True).encode()
            ).hexdigest()[:16] != digest:
                return False
            prev = digest
        return True


# ---------------------------------------------------------- Jan
def paste_key_fitness(*, quality: float, success_rate: float,
                      latency_s: float, quota_scarcity: float,
                      privacy_ok: bool) -> dict:
    """Fitness score for a pasted-key provider/model (Jan pattern):
    privacy is a gate, not a weighted preference."""
    if not privacy_ok:
        return {"fitness": 0.0, "eligible": False,
                "reason": "privacy class excludes this data"}
    latency_score = 1.0 / (1.0 + max(0.0, latency_s))
    fitness = (0.45 * quality + 0.3 * success_rate
               + 0.15 * latency_score
               + 0.1 * (1.0 - quota_scarcity))
    return {"fitness": round(fitness, 4), "eligible": True,
            "components": {"quality": quality,
                           "success_rate": success_rate,
                           "latency_score": round(latency_score, 3),
                           "quota_scarcity": quota_scarcity}}


def exact_approval_binding(action: str, amount: Optional[float],
                           target: str = "") -> str:
    """Approval binds to the exact action+amount+target; any
    change invalidates it (Jan exact-approval pattern)."""
    return hashlib.sha256(
        f"{action}|{amount}|{target}".encode()).hexdigest()[:16]
