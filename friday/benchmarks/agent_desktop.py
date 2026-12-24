"""Agent-desktop benchmark interface (P1).

A small, honest benchmark contract: tasks with setup/check
callables, run through any operator-like runner, scored on
success + disturbance + steps. Fake runners in VM tests; the same
interface runs on the PC against the real operator. No score is
claimed without a check callable returning evidence.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable, List, Optional
from friday.exc_note import exc_note


@dataclass
class DesktopTask:
    id: str
    goal: str
    toggle: str = "browser"
    check: Optional[Callable[[dict], bool]] = None
    max_steps: int = 20

    def __post_init__(self) -> None:
        from friday.secrets_text import redact as _redact

        def _clean(v, limit):
            return _redact(v)[:limit] if isinstance(v, str) else ""
        self.id = _clean(self.id, 200)
        self.goal = _clean(self.goal, 512)
        self.toggle = _clean(self.toggle, 128) or "browser"
        if not callable(self.check):
            self.check = None
        self.max_steps = self.max_steps if isinstance(
            self.max_steps, int) and not isinstance(
            self.max_steps, bool) and 0 < self.max_steps <= 100000 else 20


@dataclass
class BenchmarkResult:
    task_id: str
    ok: bool
    evidence: str = ""
    steps: int = 0
    foreground_disturbed: bool = False
    elapsed_s: float = 0.0

    def to_dict(self) -> dict:
        from friday.secrets_text import redact as _redact
        # A pass needs an identity and evidence, however the
        # record was constructed or mutated.
        has_identity = isinstance(self.task_id, str) \
            and bool(self.task_id.strip())
        has_evidence = isinstance(self.evidence, str) \
            and bool(self.evidence.strip())
        return {
            "task_id": _redact(self.task_id)[:200]
            if isinstance(self.task_id, str) else "unknown",
            "ok": self.ok is True and has_identity and has_evidence,
            "evidence": _redact(self.evidence)[:300]
            if isinstance(self.evidence, str) else "",
            "steps": self.steps if isinstance(self.steps, int)
            and not isinstance(self.steps, bool)
            and 0 <= self.steps <= 100000 else 0,
            "foreground_disturbed": self.foreground_disturbed is True,
            "elapsed_s": self.elapsed_s
            if isinstance(self.elapsed_s, (int, float))
            and not isinstance(self.elapsed_s, bool)
            and self.elapsed_s == self.elapsed_s
            and abs(self.elapsed_s) <= 86400 else 0.0,
        }


DEFAULT_TASKS = [
    DesktopTask("open-gmail", "open gmail", "email"),
    DesktopTask("web-search", "search the web for weather",
                "browser"),
    DesktopTask("screenshot", "take a screenshot",
                "system_control"),
    DesktopTask("tell-time", "what is the time", "browser"),
]


def _canonical_id(value):
    """Identity key: case/whitespace/unicode-format spellings
    of one id are one item, never double-counted."""
    if not isinstance(value, str):
        return None
    import unicodedata as _ud
    folded = "".join(
        c for c in _ud.normalize("NFKD", value)
        if _ud.category(c) != "Cf")
    folded = folded.strip().lower()
    return folded or None


def run_benchmark(tasks: List[DesktopTask],
                  runner: Callable[[DesktopTask], dict]) -> dict:
    results: List[BenchmarkResult] = []
    if isinstance(tasks, (list, tuple)) and len(tasks) > 1000:
        # Truncating could drop only failures and fabricate a
        # perfect score: an oversized suite is unrun/unknown.
        return {"tasks": [], "passed": 0, "total": len(tasks),
                "score": 0.0, "disturbances": 0,
                "note": "suite over cap: not run, score unknown"}
    tasks = list(tasks)[:1000] if isinstance(tasks, (list, tuple)) else []
    seen_ids = set()
    for task in tasks:
        started = time.monotonic()
        if not isinstance(task, DesktopTask):
            results.append(BenchmarkResult(
                "unknown", False, "task unknown: not a DesktopTask",
                0, False, 0.0))
            continue
        # Canonical identity: case/whitespace spellings of one
        # task id are one task, never double-counted.
        task_key = _canonical_id(task.id)
        if task_key is None:
            results.append(BenchmarkResult(
                "unknown", False, "anonymous task: no identity",
                0, False, 0.0))
            continue
        if task_key in seen_ids:
            results.append(BenchmarkResult(
                task_key[:200], False,
                "duplicate task id: not re-run or double-counted",
                0, False, 0.0))
            continue
        seen_ids.add(task_key)
        try:
            outcome = runner(task)
        except Exception as exc:
            outcome = {"ok": False, "evidence": f"runner error: {exc_note(exc)}"}
        if not isinstance(outcome, dict):
            outcome = {"ok": False,
                       "evidence": f"runner outcome unknown: "
                                   f"{type(outcome).__name__}, not dict"}
        # Explicit failure beside ok=True (any rc spelling, a
        # failed status, success=False, an errors list) is a
        # failure, not a pass.
        _contradiction = bool(outcome.get("errors")) \
            or outcome.get("success") is False \
            or outcome.get("error") not in (None, "") \
            or any(
                outcome.get(_rc) is not None and not (
                    type(outcome.get(_rc)) is int
                    and outcome.get(_rc) == 0)
                for _rc in ("returncode", "return_code",
                            "exit_code", "code")) \
            or outcome.get("status") not in (
                None, "ok", "success", "succeeded", "passed",
                "complete", "completed", 0, 200)
        ok = outcome.get("ok") is True and not _contradiction
        if ok and task.check is not None:
            try:
                ok = task.check(outcome) is True
            except Exception as exc:
                ok = False
                outcome = {**outcome,
                           "evidence": f"check error: {exc_note(exc)}"}
            if not ok and "check error" not in str(outcome.get("evidence", "")):
                outcome = {**outcome,
                           "evidence": "check callable rejected "
                                       "runner success"}
        evidence = outcome.get("evidence")
        if ok and not (isinstance(evidence, str) and evidence.strip()):
            ok = False
            outcome = {**outcome,
                       "evidence": "success without evidence "
                                   "is not a pass"}
        # Missing/corrupt steps or disturbance state is unknown,
        # not a clean zero-step undisturbed pass.
        steps = outcome.get("steps")
        steps_ok = isinstance(steps, int) and not isinstance(steps, bool) \
            and 0 <= steps <= 100000
        disturbed = outcome.get("foreground_disturbed", False)
        if ok and disturbed not in (True, False):
            ok = False
            outcome = {**outcome,
                       "evidence": "disturbance state unknown"}
        max_steps = task.max_steps if isinstance(
            task.max_steps, int) and not isinstance(task.max_steps, bool) \
            and task.max_steps > 0 else 20
        if ok and (not steps_ok or steps > max_steps):
            ok = False
            outcome = {**outcome,
                       "evidence": "step count unknown or over budget"}
        from friday.browser_unknown import _bounded_note
        from friday.secrets_text import redact as _redact
        task_id = _redact(task.id)[:200] if isinstance(task.id, str) else "unknown"
        results.append(BenchmarkResult(
            task_id, ok,
            _bounded_note(outcome.get("evidence", ""), 300),
            steps if steps_ok else 0,
            outcome.get("foreground_disturbed") is True,
            round(max(0.0, time.monotonic() - started), 3)))
    passed = sum(1 for r in results if r.ok)
    return {"tasks": [r.to_dict() for r in results],
            "passed": passed, "total": len(results),
            "score": round(passed / len(results), 4)
            if results else 0.0,
            "disturbances": sum(
                1 for r in results if r.foreground_disturbed),
            "note": "VM fake-runner scores prove the interface, "
                    "not desktop ability; PC run is the real score"}
