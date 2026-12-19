"""Agent-desktop benchmark interface (P1).

A small, honest benchmark contract: tasks with setup/check
callables, run through any operator-like runner, scored on
success + disturbance + steps. Fake runners in VM tests; the same
interface runs on the PC against the real operator. No score is
claimed without a check callable returning evidence.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, List, Optional


@dataclass
class DesktopTask:
    id: str
    goal: str
    toggle: str = "browser"
    check: Optional[Callable[[dict], bool]] = None
    max_steps: int = 20


@dataclass
class BenchmarkResult:
    task_id: str
    ok: bool
    evidence: str = ""
    steps: int = 0
    foreground_disturbed: bool = False
    elapsed_s: float = 0.0

    def to_dict(self) -> dict:
        return vars(self)


DEFAULT_TASKS = [
    DesktopTask("open-gmail", "open gmail", "email"),
    DesktopTask("web-search", "search the web for weather",
                "browser"),
    DesktopTask("screenshot", "take a screenshot",
                "system_control"),
    DesktopTask("tell-time", "what is the time", "browser"),
]


def run_benchmark(tasks: List[DesktopTask],
                  runner: Callable[[DesktopTask], dict]) -> dict:
    results: List[BenchmarkResult] = []
    for task in tasks:
        started = time.monotonic()
        try:
            outcome = runner(task) or {}
        except Exception as exc:
            outcome = {"ok": False, "evidence": f"runner error: {exc}"}
        ok = bool(outcome.get("ok"))
        if ok and task.check is not None:
            ok = bool(task.check(outcome))
            if not ok:
                outcome = {**outcome,
                           "evidence": "check callable rejected "
                                       "runner success"}
        if ok and not outcome.get("evidence"):
            ok = False
            outcome = {**outcome,
                       "evidence": "success without evidence "
                                   "is not a pass"}
        results.append(BenchmarkResult(
            task.id, ok, str(outcome.get("evidence", ""))[:300],
            int(outcome.get("steps", 0)),
            bool(outcome.get("foreground_disturbed")),
            round(time.monotonic() - started, 3)))
    passed = sum(1 for r in results if r.ok)
    return {"tasks": [r.to_dict() for r in results],
            "passed": passed, "total": len(results),
            "score": round(passed / len(results), 4)
            if results else 0.0,
            "disturbances": sum(
                1 for r in results if r.foreground_disturbed),
            "note": "VM fake-runner scores prove the interface, "
                    "not desktop ability; PC run is the real score"}
