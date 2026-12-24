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

import copy
import hashlib
import json
import math
import re
import threading
import time
import uuid
from dataclasses import dataclass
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

    MAX_ENTRIES = 128
    MAX_STEPS = 1000

    def __init__(self) -> None:
        self._cache: Dict[str, ObservedRoutine] = {}
        self._lock = threading.Lock()

    @staticmethod
    def fingerprint(snapshot_text: str) -> str:
        # Whole snapshot, token-streamed: truncating at 200k
        # made snapshots differing only in the tail collide,
        # so stale steps replayed against a changed page.
        digest = hashlib.sha256()
        if isinstance(snapshot_text, str):
            first = True
            for token in snapshot_text.lower().split():
                if not first:
                    digest.update(b" ")
                first = False
                digest.update(token.encode())
        return digest.hexdigest()[:16]

    @staticmethod
    def _goal_key(goal) -> str:
        key = goal.lower().strip() if isinstance(goal, str) else ""
        if len(key) > 400:
            # Truncated keys collided distinct long goals.
            key = key[:368] + ":" + hashlib.sha256(
                key.encode()).hexdigest()[:31]
        return key

    def observe(self, goal: str, snapshot_text: str,
                steps: List[dict]) -> ObservedRoutine:
        goal_key = self._goal_key(goal)
        raw_steps = list(steps) if isinstance(
            steps, (list, tuple)) else []
        # Over-cap or non-dict steps dropped silently cached a
        # partial routine that replayed as complete.
        clean_steps = [copy.deepcopy(step) for step in raw_steps
                       if isinstance(step, dict)] \
            if len(raw_steps) <= self.MAX_STEPS and all(
                isinstance(step, dict) for step in raw_steps) \
            else []
        if not goal_key or not clean_steps or not isinstance(
                snapshot_text, str) or not snapshot_text.strip():
            # Empty goal/snapshot/steps is not a replayable routine;
            # it also evicts any stale routine for that goal.
            with self._lock:
                self._cache.pop(goal_key, None)
            return ObservedRoutine(goal_key, "", [])
        routine = ObservedRoutine(
            goal_key, self.fingerprint(snapshot_text), clean_steps)
        with self._lock:
            # LRU bound: one entry per distinct goal forever
            # is unbounded growth in a long-lived daemon.
            self._cache.pop(routine.goal_key, None)
            self._cache[routine.goal_key] = routine
            while len(self._cache) > self.MAX_ENTRIES:
                self._cache.pop(next(iter(self._cache)))
        # A copy: caller mutation of the returned routine
        # must not rewrite the cached steps/fingerprint.
        return copy.deepcopy(routine)

    @staticmethod
    def _result_ok(result: dict) -> bool:
        # ok=True beside verified=False / status failed /
        # truncated / an error is a contradictory verdict,
        # not a successful replay.
        if result.get("ok") is not True:
            return False
        if any(key in result and result[key] is not True
               for key in ("success", "verified", "approved",
                           "completed", "succeeded", "done")):
            return False
        if any(result.get(key) not in (None, "", False, [], {})
               for key in ("failed", "failure", "blocked", "partial",
                           "truncated", "timed_out", "timeout",
                           "cancelled", "canceled", "denied",
                           "incomplete")):
            return False
        if any(str(result.get(key) or "").strip().lower().replace(
                "-", "_").replace(" ", "_") in (
                "failed", "failure", "error", "timeout", "timed_out",
                "partial", "unknown", "incomplete", "blocked",
                "denied", "cancelled", "canceled")
               for key in ("status", "state", "result", "outcome")):
            return False
        return not result.get("error") and \
            not result.get("errors")

    @staticmethod
    def _safe_result(result: dict) -> dict:
        try:
            from friday.secrets_text import redact_obj
            safe = redact_obj(dict(list(result.items())[:100]))
            if not isinstance(safe, dict):
                safe = {}
        except Exception:  # noqa: BLE001 - withhold raw
            safe = {}
        status = result.get("status")
        if isinstance(status, str) and status.strip():
            # Explicit executor verdict stays visible beside the
            # replay label instead of being overwritten by it.
            safe["executor_status"] = status.strip().lower()[:50]
        return safe

    @staticmethod
    def _execute(execute, steps) -> dict:
        try:
            result = execute([copy.deepcopy(step) for step in steps
                              if isinstance(step, dict)])
        except Exception as exc:  # noqa: BLE001 - executor is untrusted
            return {"ok": False,
                    "detail": f"executor failed: {type(exc).__name__}"}
        return result if isinstance(result, dict) else {
            "ok": False, "detail": "executor malformed"}

    def replay(self, goal: str, snapshot_text: str, *,
               execute: Callable[[List[dict]], dict],
               reobserve: Optional[Callable[[], Any]] = None
               ) -> dict:
        key = self._goal_key(goal)
        with self._lock:
            routine = self._cache.pop(key, None)
            if routine is not None:
                self._cache[key] = routine  # LRU touch
        if routine is None or not key or not isinstance(
                snapshot_text, str) or not snapshot_text.strip() \
                or not routine.steps:
            return {"status": "cache_miss", "ok": False,
                    "detail": "observe first; nothing cached"}
        if self.fingerprint(snapshot_text) == \
                routine.snapshot_fingerprint:
            result = self._execute(execute, routine.steps)
            if self._result_ok(result):
                routine.successes = routine.successes + 1 \
                    if isinstance(routine.successes, int) \
                    and not isinstance(routine.successes, bool) \
                    and routine.successes >= 0 else 1
            # Executor cannot relabel a replay as done/verified,
            # and its payload text is redacted before returning.
            return {**self._safe_result(result), "status": "replayed",
                    "ok": self._result_ok(result)}
        heals = routine.self_heals if isinstance(
            routine.self_heals, int) \
            and not isinstance(routine.self_heals, bool) \
            and routine.self_heals >= 0 else 1
        routine.self_heals = heals
        if heals >= 1 or reobserve is None:
            return {"status": "stale", "ok": False,
                    "detail": "snapshot changed and self-heal "
                              "budget (once) is spent; re-observe "
                              "with approval"}
        routine.self_heals += 1
        try:
            fresh_snapshot, fresh_steps = reobserve()
        except Exception as exc:  # noqa: BLE001
            return {"status": "stale", "ok": False,
                    "detail": f"re-observe failed: {type(exc).__name__}"}
        routine.snapshot_fingerprint = self.fingerprint(
            fresh_snapshot)
        _fresh = list(fresh_steps) if isinstance(
            fresh_steps, (list, tuple)) else []
        routine.steps = [copy.deepcopy(step) for step in _fresh] \
            if len(_fresh) <= self.MAX_STEPS and all(
                isinstance(step, dict) for step in _fresh) \
            else []
        if not routine.steps or not isinstance(
                fresh_snapshot, str) or not fresh_snapshot.strip():
            return {"status": "stale", "ok": False,
                    "detail": "re-observe produced no usable routine"}
        result = self._execute(execute, routine.steps)
        if self._result_ok(result):
            routine.successes = routine.successes + 1 \
                if isinstance(routine.successes, int) \
                and not isinstance(routine.successes, bool) \
                and routine.successes >= 0 else 1
        return {**self._safe_result(result),
                "status": "self_healed_once",
                "ok": self._result_ok(result)}


# ------------------------------------------------ snapshot-bound refs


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
    if not isinstance(mode, str) or mode not in MODES:
        mode = "companion"
    spec = MODES[mode]
    tools = list(spec["tools"])
    if toggles is not None:
        # Unknown/malformed toggles hide toggle-gated tools; only an
        # explicit True enables them. toggles=None means "no toggle
        # information requested" (mode disclosure only).
        mapping = {"browser": "browser", "desktop": "system_control",
                   "voice": "voice_listening",
                   "scheduler": "system_control"}
        safe_toggles = toggles if isinstance(toggles, dict) else {}
        tools = [t for t in tools
                 if mapping.get(t) is None
                 or safe_toggles.get(mapping[t]) is True]
    return {"mode": mode,
            "tools": tools, "detail": spec["detail"],
            "all_modes": sorted(MODES)}


# ---------------------------------------------------------- Pipecat


def spoken_only(text: str, max_chars: int = 600) -> str:
    """Text safe to speak: no markdown, code, URLs or tables."""
    if isinstance(max_chars, bool) or not isinstance(max_chars, int) \
            or not 0 < max_chars <= 10000:
        max_chars = 600
    source = text[:20000] if isinstance(text, str) else ""
    try:
        from friday.secrets_text import redact as _redact
        source = _redact(source)
    except Exception:  # noqa: BLE001 - never speak unredacted
        return ""
    out = re.sub(r"```.*?```", " (code omitted) ", source,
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
        from friday.polling import bounded_seconds
        self.interval_s = max(0.05, bounded_seconds(
            interval_s, default=60.0, maximum=86400.0) or 60.0)
        self.kill = kill
        self.beats = 0
        self.last: dict = {}
        self.last_error = ""
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def beat(self) -> dict:
        # Unknown kill state ("false"/1) fails closed, like repair.
        _tripped = getattr(self.kill, "tripped", False) \
            if self.kill is not None else False
        if self.kill is not None and _tripped is not False \
                and _tripped is not None:
            self.last = {"status": "killed"}
            return self.last
        self.beats += 1
        try:
            tick_result = self._tick()
        except Exception as exc:
            from friday.exc_note import exc_note
            self.last_error = f"heartbeat tick failed: {exc_note(exc)}"
            self.last = {"status": "error", "error": self.last_error}
            raise
        if not isinstance(tick_result, dict):
            tick_result = {}
        # An explicit tick failure verdict is not liveness ok,
        # and tick payload text is redacted before it is kept
        # in status surfaces. Contradictory forms count:
        # ok="false", verified=False, status timeout/unknown,
        # truncated, or a non-empty error beside ok.
        tick_failed = any(
            key in tick_result and tick_result[key] is not True
            for key in ("ok", "success", "verified", "approved",
                        "completed", "succeeded", "done")) or \
            any(tick_result.get(key) not in (None, "", False, [], {})
                for key in ("failed", "failure", "blocked", "partial",
                            "truncated", "timed_out", "timeout",
                            "cancelled", "canceled", "denied",
                            "incomplete")) or \
            str(tick_result.get("status") or "").strip().lower(
                ).replace("-", "_").replace(" ", "_") \
            in ("error", "failed", "failure", "timeout",
                "timed_out", "partial", "unknown", "incomplete",
                "blocked", "denied", "cancelled", "canceled") or \
            bool(tick_result.get("error")) or \
            bool(tick_result.get("errors"))
        try:
            from friday.secrets_text import redact_obj
            safe_tick = redact_obj(
                dict(list(tick_result.items())[:100]))
            if not isinstance(safe_tick, dict):
                safe_tick = {}
        except Exception:  # noqa: BLE001 - withhold raw
            safe_tick = {}
        self.last = {**safe_tick,
                     "status": "error" if tick_failed else "ok",
                     "beat": self.beats, "ts": time.time()}
        return self.last

    def start(self) -> bool:
        if self._thread and self._thread.is_alive():
            if not self._stop.is_set():
                return True
            # Stop-then-start while a tick is in flight used
            # to no-op here, then the old thread exited on the
            # stop flag: the restart was silently lost. Wait
            # for the old thread, then start a fresh one.
            self._thread.join(timeout=2.0)
            if self._thread.is_alive():
                self.last_error = (
                    "previous heartbeat thread still stopping")
                return False
        stop = self._stop = threading.Event()

        def run():
            while not stop.wait(self.interval_s):
                try:
                    self.beat()
                    self.last_error = ""
                except Exception as exc:  # noqa: BLE001
                    # A throwing tick must not kill the
                    # heartbeat thread silently forever.
                    from friday.exc_note import exc_note
                    self.last_error = (
                        f"heartbeat tick failed: {exc_note(exc)}")
                    self.last = {"status": "error",
                                 "error": self.last_error}
        self._thread = threading.Thread(target=run, daemon=True,
                                        name="jarvis-heartbeat")
        self._thread.start()
        return True

    def stop(self, timeout: float = 2.0) -> bool:
        self._stop.set()
        if self._thread is not None:
            from friday.polling import bounded_seconds
            self._thread.join(timeout=bounded_seconds(
                timeout, default=2.0, maximum=3600.0))
            return not self._thread.is_alive()
        return True

    def status(self) -> dict:
        return {"beats": self.beats, "last": self.last,
                "last_error": self.last_error,
                "running": bool(self._thread
                                and self._thread.is_alive())}


def security_audit(*, settings: dict, toggles: dict,
                   providers: List[dict]) -> dict:
    """Static audit of the live configuration (no secrets read)."""
    findings = []
    if not isinstance(settings, dict):
        findings.append("settings malformed: audit incomplete")
        settings = {}
    if not isinstance(toggles, dict):
        findings.append("toggles malformed: audit incomplete")
        toggles = {}
    if not isinstance(providers, list):
        findings.append("providers malformed: audit incomplete")
        providers = []
    elif len(providers) > 100:
        findings.append("provider list too large to audit fully")
    if settings.get("router.allow_personal_nvidia") is True:
        findings.append("NVIDIA personal toggle present: it is "
                        "hard-blocked and ignored; remove it")
    for provider in providers[:100]:
        if not isinstance(provider, dict):
            findings.append("malformed provider entry in audit")
            continue
        provider_id = str(provider.get("id", "")).lower()
        if "nvidia" in provider_id and \
                str(provider.get("privacy") or "").lower() != "public_only":
            findings.append("NVIDIA privacy must stay public_only")
        if "groq" in provider_id:
            findings.append("Groq provider present: forbidden")
    # A malformed payments toggle is unknown, not off: audit it.
    if toggles.get("shopping_payments") not in (False, None) and \
            settings.get(
            "payments.exact_approval") is not True:
        findings.append("payments without exact approval")
    return {"ok": not findings, "findings": findings,
            "checked": ["nvidia_personal_hard_block", "no_groq",
                        "payments_exact_approval"]}


def _redact_text(text: str) -> str:
    try:
        from friday.secrets_text import redact
        raw = text if isinstance(text, str) else str(text or "")
        return redact(raw[:20000])
    except Exception as exc:  # noqa: BLE001 - never leak raw
        # Redactor failure is unknown, not clean: returning the
        # raw text would write unredacted secrets to the ledger.
        return f"[redaction failed: {type(exc).__name__}]"


def _strict_ledger_loads(text: str):
    """Duplicate JSON keys refused (see repair AuditTrail)."""
    def _no_dupes(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(f"duplicate JSON key: {key}")
            obj[key] = value
        return obj
    return json.loads(text, object_pairs_hook=_no_dupes)


class TaskLedger:
    """Append-only task ledger (JSONL) with hash chaining."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def record(self, task_id: str, status: str,
               detail: str = "") -> dict:
        if self.path.is_symlink() or (
                self.path.exists() and self.path.is_file()
                and self.path.stat().st_nlink > 1):
            raise ValueError(
                "task ledger path is linked; refusing to "
                "append through a link")
        with self._lock:
            prev = ""
            if self.path.is_file():
                # Tail only: re-reading the whole ledger on every
                # append is O(n^2) over the ledger's life.
                from friday.bounded_io import tail_lines
                # Blank trailing lines must not reset the
                # chain to genesis (repair audit fixed this;
                # the ledger had the same hole).
                lines = [l for l in tail_lines(self.path, 100)
                         if l.strip()]
                if lines:
                    try:
                        prev = _strict_ledger_loads(lines[-1]).get("hash", "")
                    except (ValueError, AttributeError):
                        prev = None
                    if not isinstance(prev, str) or not prev:
                        # A corrupt tail must not reset the chain
                        # to genesis and read as a fresh ledger.
                        raise ValueError(
                            "task ledger tail is corrupt; refusing "
                            "to append")
            def _bounded_label(value, limit):
                # Overlong labels hash-suffix instead of truncating
                # into an alias of a different task/status.
                text = _redact_text(str(value))
                if len(text) <= limit:
                    return text
                digest = hashlib.sha256(
                    text.encode("utf-8")).hexdigest()[:31]
                return text[:limit - 32] + ":" + digest
            detail_text = _redact_text(detail)
            if len(detail_text) > 500:
                detail_text = detail_text[:486] + "...[truncated]"
            entry = {"id": uuid.uuid4().hex[:12],
                     "task": _bounded_label(task_id, 200),
                     "status": _bounded_label(status, 50),
                     "detail": detail_text,
                     "ts": time.time(), "prev": prev}
            entry["hash"] = hashlib.sha256(json.dumps(
                entry, sort_keys=True).encode()).hexdigest()[:16]
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry) + "\n")
            return entry

    def entries(self, limit: int = 50) -> List[dict]:
        if not self.path.is_file():
            return []
        from friday.bounded_io import tail_lines
        if isinstance(limit, bool) or not isinstance(limit, int):
            limit = 50
        limit = max(0, min(limit, 1000))
        lines = [l for l in tail_lines(
            self.path, limit,
            max_bytes=max(65536, limit * 4096)) if l.strip()]
        entries = []
        for line in lines:
            try:
                parsed = _strict_ledger_loads(line)
            except ValueError:
                # Corrupt lines are observable, never silently
                # dropped into a clean-looking ledger.
                entries.append({"event": "corrupt_line",
                                "status": "corrupt"})
                continue
            if isinstance(parsed, dict):
                entries.append(parsed)
            else:
                entries.append({"event": "corrupt_line",
                                "status": "corrupt"})
        return entries

    def verify(self) -> bool:
        # Streamed line by line: verifying the chain inherently
        # visits every entry, but never materialises the file.
        from friday.bounded_io import iter_lines_capped
        prev = ""
        if not self.path.exists() and not self.path.is_symlink():
            return True
        if not self.path.is_file() or self.path.is_symlink():
            # A directory/broken link is not an empty ledger.
            return False
        for line in iter_lines_capped(self.path):
            if not line.strip():
                continue
            try:
                entry = _strict_ledger_loads(line)
            except ValueError:
                return False
            if not isinstance(entry, dict) or \
                    entry.get("prev") != prev:
                return False
            check = dict(entry)
            digest = check.pop("hash", None)
            if not isinstance(digest, str) or not digest:
                return False
            if hashlib.sha256(json.dumps(
                    check, sort_keys=True).encode()
            ).hexdigest()[:16] != digest:
                return False
            prev = digest
        return True


# ---------------------------------------------------------- Jan


def exact_approval_binding(action: str, amount: Optional[float],
                           target: str = "") -> str:
    """Approval binds to the exact action+amount+target; any
    change invalidates it (Jan exact-approval pattern)."""
    try:
        amount_value = float(amount) if amount is not None else None
    except (TypeError, ValueError, OverflowError):
        amount_value = float("nan")
    if amount is not None and (isinstance(amount, bool) or not
                               isinstance(amount, (int, float)) or
                               amount_value is None or not
                               math.isfinite(amount_value)
                               or amount_value < 0):
        # Distinct invalid amounts must not share a binding:
        # hash the FULL repr, never a truncated prefix whose
        # differing suffix would collide.
        try:
            amount_text = repr(amount)
        except Exception:  # noqa: BLE001 - unrepr-able amount
            amount_text = "<unrepr-able>"
        amount_repr = "invalid:" + hashlib.sha256(
            f"{type(amount).__name__}:{amount_text}".encode(
                "utf-8", "surrogatepass")).hexdigest()
    elif amount is None:
        amount_repr = None
    else:
        amount_repr = repr(amount_value)
    # Bind to the FULL action/target: truncating first would let a
    # changed suffix ride on an approval for a different action.
    # Non-str action/target binds to type + full repr, so two
    # distinct dicts cannot share one approval.
    def _bind_text(value):
        if isinstance(value, str):
            return value
        try:
            return "\x00non-str:" + type(value).__name__ \
                + ":" + repr(value)
        except Exception:  # noqa: BLE001
            return "\x00non-str:" + type(value).__name__
    action_text = _bind_text(action)
    target_text = _bind_text(target)
    payload = json.dumps(
        [hashlib.sha256(action_text.encode(
            "utf-8", "surrogatepass")).hexdigest(),
         amount_repr,
         hashlib.sha256(target_text.encode(
             "utf-8", "surrogatepass")).hexdigest()],
        separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()[:16]
