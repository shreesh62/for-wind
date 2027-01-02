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
import os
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
    # Count alone is not a bound: 1000 steps each carrying a
    # megabyte of text is a gigabyte cache. Total step payload
    # (bounded walk, no serialisation of untrusted objects)
    # and nesting are capped too.
    MAX_STEP_BYTES = 262144
    MAX_STEP_NODES = 10000
    MAX_STEP_DEPTH = 32

    def __init__(self) -> None:
        self._cache: Dict[str, ObservedRoutine] = {}
        self._lock = threading.Lock()
        # Goals with a replay in flight: a second concurrent
        # replay of the same routine must not execute the same
        # steps twice (duplicate side effects) or spend the
        # self-heal budget twice.
        self._inflight: set = set()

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

    @classmethod
    def _steps_within_bounds(cls, steps) -> bool:
        """Bounded payload walk: total string/bytes/key size,
        node count and depth. Cycles and absurd nesting are
        refused, never recursed into."""
        total = 0
        nodes = 0
        stack = [(step, 0) for step in steps]
        seen = set()
        while stack:
            value, depth = stack.pop()
            nodes += 1
            if nodes > cls.MAX_STEP_NODES \
                    or depth > cls.MAX_STEP_DEPTH:
                return False
            if isinstance(value, (str, bytes, bytearray)):
                total += len(value)
                if total > cls.MAX_STEP_BYTES:
                    return False
            elif isinstance(value, dict):
                if id(value) in seen:
                    return False
                seen.add(id(value))
                for key, item in value.items():
                    if isinstance(key, (str, bytes)):
                        total += len(key)
                        if total > cls.MAX_STEP_BYTES:
                            return False
                    stack.append((item, depth + 1))
            elif isinstance(value, (list, tuple, set, frozenset)):
                if id(value) in seen:
                    return False
                seen.add(id(value))
                stack.extend((item, depth + 1) for item in value)
        return True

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
            and self._steps_within_bounds(raw_steps) \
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
            if goal_key in self._inflight:
                # Replacing the routine mid-replay orphans the
                # running execution (its heal/success writes
                # land on a routine no longer cached). Refuse
                # to cache; caller re-observes after replay.
                return ObservedRoutine(goal_key, "", [])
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
    def _has_evidence(result: dict) -> bool:
        """Positive end-state evidence, not a bare claim.

        prod23-c: ``{"ok": True}`` (or ok beside only
        absence flags like ``failed: False`` / a done
        status / ``verified: True``) counted as a
        successful replay and incremented successes with
        nothing observed. Success now needs an evidence
        carrier: non-failure evidence/observation/output
        text, a substantive detail, a non-empty artifact
        list, or a concrete url/path reference. Bare
        claim words ("done", "ok", "success") and
        failure-shaped text ("no evidence", "not
        verified") are not evidence."""
        from friday.actions.result import failure_evidence_text
        bare = {"ok", "done", "success", "successful",
                "completed", "complete", "finished",
                "verified", "confirmed", "true", "yes"}
        for key in ("evidence", "evidence_detail",
                    "observation", "observed", "readback",
                    "read_back", "output", "result_text",
                    "text", "detail", "summary"):
            value = result.get(key)
            if isinstance(value, str) and value.strip() \
                    and value.strip().lower().strip(
                        ".! ") not in bare \
                    and not failure_evidence_text(value):
                return True
            if isinstance(value, (list, tuple)) and value \
                    and any(isinstance(item, str)
                            and item.strip()
                            and not failure_evidence_text(item)
                            for item in value[:20]):
                return True
            if isinstance(value, dict) and value and any(
                    isinstance(item, str) and item.strip()
                    and not failure_evidence_text(item)
                    for item in list(value.values())[:20]):
                return True
        for key in ("artifacts", "evidence_artifacts",
                    "observations"):
            value = result.get(key)
            if isinstance(value, (list, tuple)) and any(
                    (isinstance(item, dict) and item)
                    or (isinstance(item, str)
                        and item.strip()
                        and not failure_evidence_text(item))
                    for item in value[:20]):
                return True
        for key in ("url", "path", "file_path", "filepath",
                    "artifact_path", "screenshot_path"):
            value = result.get(key)
            if isinstance(value, str) and value.strip() \
                    and not failure_evidence_text(value):
                return True
        return False

    @classmethod
    def _result_ok(cls, result: dict) -> bool:
        # ok=True beside verified=False / status failed /
        # truncated / an error is a contradictory verdict,
        # not a successful replay. A bare ok with no
        # evidence carrier is not success either.
        if not isinstance(result, dict) \
                or result.get("ok") is not True:
            return False
        if not cls._has_evidence(result):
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
                "denied", "cancelled", "canceled", "missing",
                "offline", "not_found", "stale", "expired",
                "invalid", "crashed", "gone", "absent",
                "unreachable", "disconnected", "forbidden",
                "unauthorized", "corrupt", "broken")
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
                    snapshot_text, str) \
                    or not snapshot_text.strip() \
                    or not routine.steps:
                return {"status": "cache_miss", "ok": False,
                        "detail": "observe first; nothing cached"}
            if key in self._inflight:
                # Same routine already executing: running it
                # again duplicates side effects. Honest refusal,
                # never a queued second execution.
                return {"status": "replay_in_progress",
                        "ok": False,
                        "detail": "replay already in progress "
                                  "for this goal; not executed "
                                  "twice"}
            self._inflight.add(key)
            # Snapshot under the lock: heal/success bookkeeping
            # below mutates only through the lock, and the
            # executor never sees the cached objects.
            fingerprint = routine.snapshot_fingerprint
            steps_snapshot = copy.deepcopy(routine.steps)
        try:
            return self._replay_claimed(
                key, routine, fingerprint, steps_snapshot,
                snapshot_text, execute=execute,
                reobserve=reobserve)
        finally:
            with self._lock:
                self._inflight.discard(key)

    def _note_success(self, routine) -> None:
        with self._lock:
            if self._cache.get(routine.goal_key) is routine:
                routine.successes = routine.successes + 1 \
                    if isinstance(routine.successes, int) \
                    and not isinstance(routine.successes, bool) \
                    and routine.successes >= 0 else 1

    def _replay_claimed(self, key, routine, fingerprint,
                        steps_snapshot, snapshot_text, *,
                        execute, reobserve) -> dict:
        if self.fingerprint(snapshot_text) == fingerprint:
            result = self._execute(execute, steps_snapshot)
            if self._result_ok(result):
                self._note_success(routine)
            # Executor cannot relabel a replay as done/verified,
            # and its payload text is redacted before returning.
            return self._replay_verdict(result, "replayed")
        # Claim the single self-heal atomically before any
        # re-observe work, so concurrent stale replays cannot
        # each spend it.
        with self._lock:
            heals = routine.self_heals if isinstance(
                routine.self_heals, int) \
                and not isinstance(routine.self_heals, bool) \
                and routine.self_heals >= 0 else 1
            if heals >= 1 or reobserve is None:
                routine.self_heals = heals
                return {"status": "stale", "ok": False,
                        "detail": "snapshot changed and "
                                  "self-heal budget (once) is "
                                  "spent; re-observe with "
                                  "approval"}
            routine.self_heals = heals + 1
        try:
            fresh_snapshot, fresh_steps = reobserve()
        except Exception as exc:  # noqa: BLE001
            return {"status": "stale", "ok": False,
                    "detail": f"re-observe failed: "
                              f"{type(exc).__name__}"}
        _fresh = list(fresh_steps) if isinstance(
            fresh_steps, (list, tuple)) else []
        clean = [copy.deepcopy(step) for step in _fresh] \
            if len(_fresh) <= self.MAX_STEPS and all(
                isinstance(step, dict) for step in _fresh) \
            and self._steps_within_bounds(_fresh) else []
        if not clean or not isinstance(
                fresh_snapshot, str) \
                or not fresh_snapshot.strip():
            return {"status": "stale", "ok": False,
                    "detail": "re-observe produced no usable "
                              "routine"}
        with self._lock:
            if self._cache.get(key) is routine:
                routine.snapshot_fingerprint = \
                    self.fingerprint(fresh_snapshot)
                routine.steps = copy.deepcopy(clean)
        result = self._execute(execute, clean)
        if self._result_ok(result):
            self._note_success(routine)
        return self._replay_verdict(result, "self_healed_once")

    @classmethod
    def _replay_verdict(cls, result: dict, status: str) -> dict:
        ok = cls._result_ok(result)
        verdict = {**cls._safe_result(result),
                   "status": status, "ok": ok}
        if not ok and result.get("ok") is True \
                and not cls._has_evidence(result):
            # Say why a bare ok did not count, instead of a
            # silent ok=False beside the executor's claim.
            verdict["detail"] = (
                "executor reported ok with no evidence; "
                "not counted as success")
            verdict["evidence_missing"] = True
        return verdict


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
        # Canonical strict reading: unknown kill state
        # ("false"/1/raising) fails closed; unwired clear.
        from friday.kill_control import kill_value_blocked
        if kill_value_blocked(self.kill):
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
                "blocked", "denied", "cancelled", "canceled",
                "missing", "offline", "not_found", "stale",
                "expired", "invalid", "crashed", "gone",
                "absent", "unreachable", "disconnected",
                "forbidden", "unauthorized", "corrupt",
                "broken") or \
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
        # Inert like the audit trail / toast / doctor
        # (prod25-a): a lone surrogate persisted as a
        # \ud800 escape in the chain and crashed every
        # ensure_ascii=False JSON/CLI surface that read
        # the entry back; raw ANSI/NUL spoofed lines.
        raw = "".join(
            ch if not (ord(ch) < 0x20
                       or 0x7F <= ord(ch) <= 0x9F
                       or 0xD800 <= ord(ch) <= 0xDFFF)
            else " " for ch in raw)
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
        self._lock = threading.Lock()
        self._lock_pid = os.getpid()
        self.last_anchor_error = ""
        # Wrong-type recovery notice (prod20-a), for the
        # panel's degraded surface: a folder/FIFO/link
        # restored over the ledger or its head anchor
        # used to read as absent/corrupt standalone --
        # record() failed raw on a folder, hung forever
        # appending to a FIFO, and only the panel boot
        # sweep ever moved the blocker aside.
        self.recovered = ""
        self.state_dir_recovered = []
        try:
            from friday.atomic_io import ensure_state_dir
            self.state_dir_recovered = ensure_state_dir(
                self.path.parent)
            self._recover_wrong_type()
            self._normalize_encoding()
        except Exception as exc:  # noqa: BLE001
            self.recovered = (
                "task ledger folder/file is not usable "
                f"({type(exc).__name__}); appends may fail "
                "until storage is repaired")
        # Signature-validated chain-hash cache (prod14-a):
        # record() re-scanned every entry on every append
        # to prove the anchor count, O(n^2) over the
        # ledger's life. The cache is only trusted when
        # the file signature is byte-for-byte the one
        # scanned (peer appends/replacements move it and
        # force a rescan), and own appends extend it.
        self._chain_cache = None

    def _ensure_own_lock(self) -> None:
        """Forget a fork-inherited lock (prod15-a): a
        child forked while another thread held the
        ledger lock inherited it locked by a thread
        that does not exist in the child, and record()
        hung forever instead of arbitrating through
        the interprocess lock like a second instance.
        The chain cache is dropped with it; signature
        validation would catch staleness, but the
        parent may append after the fork."""
        if getattr(self, "_lock_pid", None) != os.getpid():
            self._lock = threading.Lock()
            self._lock_pid = os.getpid()
            self._chain_cache = None

    def _recover_wrong_type(self) -> None:
        """Quarantine a wrong-type ledger/anchor pair.

        A folder/FIFO/link-to-non-file over the ledger
        is preserved aside together with its head
        anchor: leaving the anchor naming the lost
        chain made every later append refuse as a fork
        forever, so the pair restarts clean with both
        copies kept. A wrong-type anchor alone is
        preserved aside and rewritten by the next
        append (a corrupt regular anchor still fails
        closed). A link to a regular ledger keeps the
        existing linked refusal. Exactly once under
        the ledger lock via the shared recovery."""
        from friday.atomic_io import (
            chain_anchor_path, quarantine_move,
            recover_wrong_type_state_file)
        notes = []
        dest = recover_wrong_type_state_file(self.path)
        if dest is not None:
            notes.append(
                "task ledger was not a regular file; "
                f"quarantined to {dest.name} (contents "
                "preserved) and restarted empty")
            anchor = chain_anchor_path(self.path)
            if os.path.lexists(anchor):
                kept = quarantine_move(
                    anchor, allow_symlink=True)
                if kept is not None:
                    notes.append(
                        "its head anchor was quarantined "
                        f"to {kept.name} with it")
        else:
            adest = recover_wrong_type_state_file(
                chain_anchor_path(self.path))
            if adest is not None:
                notes.append(
                    "task ledger head anchor was not a "
                    f"regular file; quarantined to "
                    f"{adest.name} (contents preserved) "
                    "and rewritten on the next append")
        if notes:
            # Accumulate, never overwrite (suite57-a): a
            # second mid-run recovery must not erase the
            # first recovery's notice before a caller or
            # the panel degraded surface has seen it.
            _note = "; ".join(notes)
            if _note not in self.recovered:
                self.recovered = (
                    f"{self.recovered}; {_note}"
                    if self.recovered else _note)
            self._chain_cache = None

    def _normalize_encoding(self) -> None:
        """BOM/UTF-16 ledger (Windows editor restore) is
        valid state, not a corrupt tail (prod21-a):
        rewrite as UTF-8 exactly once, visibly, so the
        chain verifies and appends extend it."""
        from friday.atomic_io import normalize_state_text_file
        if normalize_state_text_file(self.path):
            note = ("task ledger was saved in a non-UTF-8 "
                    "encoding; converted to UTF-8 with its "
                    "entries preserved")
            self.recovered = (
                f"{self.recovered}; {note}"
                if self.recovered else note)
            self._chain_cache = None
        from friday.atomic_io import chain_health_note
        note = chain_health_note(self.path, "task ledger")
        if note and note not in self.recovered:
            self.recovered = (
                f"{self.recovered}; {note}"
                if self.recovered else note)

    def _recover_torn_tail(self) -> str:
        """Recover a crash-torn final line; return append prefix.

        A final line with no terminating newline was never
        committed: if it still parses as a complete entry the
        newline alone was lost (prefix one, never concatenate
        two entries into one corrupt line); if it does not
        parse it is a torn write and is truncated back to the
        last committed line, so one crash does not brick the
        ledger forever. A newline-terminated corrupt line is
        committed corruption and is left for record() to
        refuse. Caller holds the lock."""
        try:
            size = self.path.stat().st_size
        except OSError:
            return ""
        if size == 0:
            return ""
        with self.path.open("rb+") as fh:
            fh.seek(size - 1)
            if fh.read(1) in (b"\n", b"\r"):
                return ""
            # Bounded tail scan for the last terminator.
            window = min(size, 1024 * 1024)
            fh.seek(size - window)
            raw = fh.read(window)
            cut = max(raw.rfind(b"\n"), raw.rfind(b"\r"))
            tail = raw[cut + 1:]
            if cut < 0 and window < size:
                # No terminator in the last megabyte: the tail
                # is not a plausible single entry; refuse to
                # guess where the torn write began.
                raise ValueError(
                    "task ledger tail is corrupt; refusing "
                    "to append")
            try:
                parsed = _strict_ledger_loads(
                    tail.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                parsed = None
            if isinstance(parsed, dict) and parsed.get("hash"):
                return "\n"
            fh.truncate(size - len(tail))
            fh.flush()
            os.fsync(fh.fileno())
            return ""

    def record(self, task_id: str, status: str,
               detail: str = "") -> dict:
        self._ensure_own_lock()
        # Mid-run wrong-type swap (prod20-a): recover
        # before the linked check/append, so a folder
        # fails no longer raw and a FIFO cannot hang
        # the append open forever.
        self._recover_wrong_type()
        self._normalize_encoding()
        # Parity with AuditTrail (run64): a directory /
        # junction / broken link still standing after
        # recovery is a typed refusal, never a raw
        # PermissionError from appending to a folder
        # (Windows) and never an append through a
        # junction, which is_symlink() does not see.
        if os.path.lexists(self.path) \
                and not self.path.is_file():
            raise ValueError(
                "task ledger path is not a file; refusing "
                "to append to a corrupt ledger")
        from friday.atomic_io import is_link_like
        if is_link_like(self.path) or (
                self.path.exists() and self.path.is_file()
                and self.path.stat().st_nlink > 1):
            raise ValueError(
                "task ledger path is linked; refusing to "
                "append through a link")
        # Cross-process (prod8-a): owner + second instance
        # each hold a TaskLedger on the same profile file;
        # the in-process lock alone let both read the same
        # prev hash and fork the chain (verify() False
        # forever), and torn-tail recovery could truncate
        # the other process's in-flight append. The whole
        # recover-read-append cycle serialises on the
        # interprocess lock.
        from friday.atomic_io import interprocess_lock
        with self._lock, interprocess_lock(self.path):
            prefix = self._recover_torn_tail() \
                if self.path.is_file() else ""
            prev = ""
            if self.path.is_file():
                # Tail only: re-reading the whole ledger on every
                # append is O(n^2) over the ledger's life.
                from friday.bounded_io import tail_lines
                # Blank trailing lines must not reset the
                # chain to genesis (repair audit fixed this;
                # the ledger had the same hole).
                lines = [ln for ln in tail_lines(self.path, 100)
                         if ln.strip()]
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
            # Head anchor (prod9-a): a truncated/forked
            # chain is a valid prefix and used to verify
            # True, then fork silently on the next append.
            # Refuse to append unless the anchor is absent
            # (legacy), names this head, or names a prefix
            # of this chain (crash before anchor update).
            from friday.atomic_io import read_chain_anchor
            anchor = read_chain_anchor(self.path)
            if anchor is False:
                raise ValueError(
                    "task ledger head anchor is corrupt; "
                    "refusing to append")
            if anchor is None:
                base_count = len(self._chain_hashes()) \
                    if prev else 0
            elif anchor[1] == prev:
                # Head matches but the count may not
                # (prod13-a): a transplanted/corrupt count
                # made verify() fail while record() minted
                # count+1 and reported success, leaving the
                # chain unverifiable forever. The anchor
                # must name this exact chain length, with
                # no corrupt rows hiding inside it.
                hashes = self._chain_hashes()
                if anchor[0] != len(hashes) or \
                        not all(hashes):
                    raise ValueError(
                        "task ledger head anchor does not "
                        "match its chain; refusing to append")
                base_count = anchor[0]
            else:
                hashes = self._chain_hashes()
                if 0 < anchor[0] <= len(hashes) and \
                        hashes[anchor[0] - 1] == anchor[1] \
                        and all(hashes):
                    base_count = len(hashes)
                else:
                    raise ValueError(
                        "task ledger was truncated or "
                        "forked since its last committed "
                        "append; refusing to append")
            if not self._chain_intact():
                raise ValueError(
                    "task ledger chain is forked, duplicated "
                    "or corrupt; refusing to append onto a "
                    "chain that does not verify")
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
                fh.write(prefix + json.dumps(entry) + "\n")
                fh.flush()
                # Durable before record() returns: a crash
                # after a reported append must not lose it
                # (or leave the torn tail recovery above to
                # guess whether it committed).
                os.fsync(fh.fileno())
            self._note_chain_appended(base_count, entry["hash"])
            try:
                from friday.atomic_io import write_chain_anchor
                write_chain_anchor(
                    self.path, base_count + 1, entry["hash"])
            except OSError as exc:
                # Append is committed; a lost anchor update
                # leaves the anchor naming a prefix, which
                # verify/record accept. Reporting failure
                # here would invite a duplicate retry.
                self.last_anchor_error = type(exc).__name__
            return entry

    def _chain_hashes(self) -> List[str]:
        """Entry hashes in order ('' for unparseable rows);
        caller holds the interprocess lock. Cached by file
        signature: an unchanged chain is not re-parsed on
        every append (prod14-a), a changed one always is."""
        from friday.atomic_io import file_signature
        sig = file_signature(self.path)
        cache = self._chain_cache
        if cache is not None and sig is not None \
                and cache[0] == sig:
            return list(cache[1])
        from friday.bounded_io import iter_lines_capped
        hashes = []
        # Chain intactness rides the same signature-cached
        # scan (prod27-a): anchor checks alone let record()
        # append onto a duplicated/forked/swapped chain
        # whenever the anchor was absent (restored chain
        # file only) or named a prefix before the damage,
        # reporting success on a chain verify() rejects
        # forever. Linkage + hash recompute here mirror
        # _verify_locked exactly; own appends extend the
        # cache, so steady-state record() stays O(tail).
        intact = True
        prev = ""
        if self.path.is_file():
            for line in iter_lines_capped(self.path):
                if not line.strip():
                    continue
                try:
                    parsed = _strict_ledger_loads(line)
                    digest = parsed.get("hash") \
                        if isinstance(parsed, dict) else None
                except ValueError:
                    parsed = None
                    digest = None
                hashes.append(
                    digest if isinstance(digest, str) else "")
                if intact:
                    if not isinstance(parsed, dict) \
                            or parsed.get("prev") != prev \
                            or not isinstance(digest, str) \
                            or not digest:
                        intact = False
                    else:
                        check = dict(parsed)
                        check.pop("hash", None)
                        if hashlib.sha256(json.dumps(
                                check, sort_keys=True
                        ).encode()).hexdigest()[:16] != digest:
                            intact = False
                        else:
                            prev = digest
        if sig is not None and file_signature(self.path) == sig:
            self._chain_cache = (sig, tuple(hashes), intact)
        else:
            self._chain_cache = None
        return hashes

    def _chain_intact(self) -> bool:
        """Whole-chain linkage/hash verdict for the exact
        bytes record() is about to extend. Caller holds
        the locks. An empty/absent chain is intact; a
        scan that could not be cached (bytes moved under
        it) fails closed."""
        hashes = self._chain_hashes()
        if not hashes:
            return True
        cache = self._chain_cache
        return bool(cache is not None and len(cache) > 2
                    and cache[2])

    def _note_chain_appended(self, base_count: int,
                             digest: str) -> None:
        """Extend the signature cache after own append;
        caller holds the locks and the append is fsynced.
        A cache that does not name exactly the pre-append
        chain is dropped, never extended on trust."""
        from friday.atomic_io import file_signature
        cache = self._chain_cache
        if cache is not None and len(cache[1]) == base_count:
            hashes = cache[1] + (digest,)
        elif base_count == 0:
            hashes = (digest,)
        else:
            self._chain_cache = None
            return
        sig = file_signature(self.path)
        # record() only appends onto an intact chain, so
        # the extended cache is intact by construction.
        self._chain_cache = (sig, hashes, True) \
            if sig is not None else None

    def entries(self, limit: int = 50) -> List[dict]:
        self._ensure_own_lock()
        if not os.path.lexists(self.path):
            return []
        from friday.atomic_io import is_link_like
        if not self.path.is_file() or is_link_like(self.path) \
                or self.path.stat().st_nlink > 1:
            # Present but wrong-type/linked (folder,
            # junction, broken link swapped in mid-run):
            # a corrupt marker, never a silent empty
            # history (AuditTrail parity, run64).
            return [{"event": "corrupt_line",
                     "status": "corrupt"}]
        from friday.atomic_io import interprocess_lock
        try:
            with interprocess_lock(self.path):
                return self._entries_locked(limit)
        except OSError:
            return [{"event": "corrupt_line",
                     "status": "corrupt"}]

    def _entries_locked(self, limit: int = 50) -> List[dict]:
        from friday.bounded_io import tail_lines
        if isinstance(limit, bool) or not isinstance(limit, int):
            limit = 50
        limit = max(0, min(limit, 1000))
        lines = [ln for ln in tail_lines(
            self.path, limit,
            max_bytes=max(65536, limit * 4096)) if ln.strip()]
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
        self._ensure_own_lock()
        from friday.atomic_io import is_link_like
        if self.path.is_file() and not is_link_like(self.path):
            from friday.atomic_io import interprocess_lock
            try:
                with interprocess_lock(self.path):
                    return self._verify_locked()
            except OSError:
                # Lock refusal (hardlinked ledger, planted
                # sidecar, contention) is the verdict:
                # False honestly, never a raw OSError to
                # predicate callers and never an unlocked
                # check that could say True (AuditTrail
                # parity, run64).
                return False
        return self._verify_locked()

    def _verify_locked(self) -> bool:
        # Streamed line by line: verifying the chain inherently
        # visits every entry, but never materialises the file.
        from friday.bounded_io import iter_lines_capped
        prev = ""
        from friday.atomic_io import read_chain_anchor
        if not os.path.lexists(self.path):
            # A missing ledger with a surviving head anchor
            # was deleted/truncated away, not never written.
            # lexists, not exists/is_symlink: a broken
            # junction is present evidence, not absence
            # (run64 Windows semantics).
            return read_chain_anchor(self.path) is None
        from friday.atomic_io import is_link_like
        if not self.path.is_file() or is_link_like(self.path) \
                or self.path.stat().st_nlink > 1:
            # A directory/broken link is not an empty ledger.
            return False
        anchor = read_chain_anchor(self.path)
        if anchor is False:
            return False
        count = 0
        anchor_head_seen = anchor is None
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
            count += 1
            if anchor is not None and count == anchor[0]:
                anchor_head_seen = digest == anchor[1]
        # Truncation to a valid prefix / fork replacement:
        # the chain must still contain the anchored head
        # at its recorded count (prod9-a). An anchor one
        # entry behind (crash before its update) names a
        # prefix and passes.
        return anchor_head_seen and \
            (anchor is None or count >= anchor[0])


# ---------------------------------------------------------- Jan


def exact_approval_binding(action: str, amount: Optional[float],
                           target: str = "", *, toggle: str = "",
                           task_id: str = "",
                           approval_id: str = "",
                           expires_at=None,
                           created_at=None) -> str:
    """Approval binds to the exact action+amount+target; any
    change invalidates it (Jan exact-approval pattern).

    With the identity fields supplied (crazy129) the binding
    also covers toggle, task, approval id and its lifetime:
    mutating any of them after creation -- retargeting the
    standing rule to another toggle, pointing the approval
    at another task, extending its expiry, or transplanting
    the binding onto a fresh approval id for a replay --
    invalidates it.  The bare three-field form is unchanged
    for legacy callers; the panel upgrades it at add time."""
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
    parts = [hashlib.sha256(action_text.encode(
                 "utf-8", "surrogatepass")).hexdigest(),
             amount_repr,
             hashlib.sha256(target_text.encode(
                 "utf-8", "surrogatepass")).hexdigest()]
    if toggle or task_id or approval_id \
            or expires_at is not None or created_at is not None:
        def _stamp(value):
            # Exact float repr: a nudged expiry is a
            # different approval lifetime.
            if isinstance(value, bool) or not isinstance(
                    value, (int, float)):
                return _bind_text(value)
            return repr(float(value))
        for value in (toggle, task_id, approval_id):
            parts.append(hashlib.sha256(
                _bind_text(value).encode(
                    "utf-8", "surrogatepass")).hexdigest())
        parts.append(_stamp(expires_at))
        parts.append(_stamp(created_at))
    payload = json.dumps(parts, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()[:16]
