"""Learned routines: muscle memory for the human operator.

A successful task trajectory -- goal, steps, layout hashes seen -- is
saved in the user's profile. Next time the same goal arrives, JARVIS
replays it fast, verifying each step against a fresh observation. If
the layout changed, the routine invalidates itself and the full
operator re-plans. First time careful, tenth time instant -- like a
human, and it is how speed comes without service connectors.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class RoutineStep:
    action: str                    # open|click|type|key|scroll|wait|read
    target: str = ""               # URL/app, or element description
    text: str = ""                 # typed text (never secrets)
    expect: str = ""               # text that must appear after the step
    layout_hash: str = ""          # layout seen before the step

    def to_dict(self) -> dict:
        return {"action": self.action, "target": self.target,
                "text": self.text, "expect": self.expect,
                "layout_hash": self.layout_hash}

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "RoutineStep":
        return cls(action=str(d["action"]), target=str(d.get("target", "")),
                   text=str(d.get("text", "")), expect=str(d.get("expect", "")),
                   layout_hash=str(d.get("layout_hash", "")))


@dataclass
class Routine:
    goal_key: str                  # normalised goal, e.g. "open gmail"
    toggle: str = "browser"        # broad toggle governing replay
    steps: List[RoutineStep] = field(default_factory=list)
    successes: int = 0
    failures: int = 0
    valid: bool = True
    updated_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return {"goal_key": self.goal_key, "toggle": self.toggle,
                "steps": [s.to_dict() for s in self.steps],
                "successes": self.successes, "failures": self.failures,
                "valid": self.valid, "updated_at": self.updated_at}

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Routine":
        return cls(goal_key=str(d["goal_key"]),
                   toggle=str(d.get("toggle", "browser")),
                   steps=[RoutineStep.from_dict(s)
                          for s in d.get("steps", [])],
                   successes=int(d.get("successes", 0)),
                   failures=int(d.get("failures", 0)),
                   valid=bool(d.get("valid", True)),
                   updated_at=float(d.get("updated_at", 0)))


def goal_key(goal: str) -> str:
    # Keep punctuation/amounts: "login to bank!" != "login to bank".
    return " ".join(goal.strip().lower().split())


class RoutineStore:
    """Routines live in the profile folder: personal, portable, visible."""

    def __init__(self, profile_dir: Path) -> None:
        self.path = Path(profile_dir) / "routines.json"
        self._routines: Dict[str, Routine] = {}
        self._lock = threading.RLock()
        self._load()

    def _load(self) -> None:
        if self.path.is_file():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                self._routines = {k: Routine.from_dict(v)
                                  for k, v in data.items()}
            except (ValueError, KeyError, TypeError):
                self._routines = {}   # corrupt store never blocks JARVIS

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(self.path.parent),
                                   suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({k: r.to_dict()
                           for k, r in self._routines.items()},
                          fh, indent=1)
            os.replace(tmp, self.path)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    def get(self, goal: str) -> Optional[Routine]:
        routine = self._routines.get(goal_key(goal))
        if routine is None or not routine.valid or not routine.steps:
            return None
        return routine

    def record(self, goal: str, toggle: str,
               steps: List[RoutineStep]) -> Routine:
        from friday.secrets_text import contains_secret, redact
        clean = []
        for step in steps:
            text = step.text
            if contains_secret(text) or "password" in \
                    (step.target or "").lower():
                text = ""  # secrets never persist in routines
            clean.append(RoutineStep(
                action=step.action, target=redact(step.target),
                text=text, expect=redact(step.expect),
                layout_hash=step.layout_hash))
        with self._lock:
            routine = Routine(goal_key=goal_key(redact(goal)),
                              toggle=toggle, steps=clean, successes=1)
            self._routines[routine.goal_key] = routine
            self._save()
            return routine

    def mark(self, goal: str, *, success: bool) -> None:
        with self._lock:
            return self._mark_locked(goal, success=success)

    def _mark_locked(self, goal: str, *, success: bool) -> None:
        routine = self._routines.get(goal_key(goal))
        if routine is None:
            return
        if success:
            routine.successes += 1
            routine.failures = 0
        else:
            routine.failures += 1
            # Two straight failures = layout probably changed for good.
            if routine.failures >= 2:
                routine.valid = False
        routine.updated_at = time.time()
        self._save()

    def invalidate(self, goal: str) -> None:
        routine = self._routines.get(goal_key(goal))
        if routine is not None:
            routine.valid = False
            self._save()

    def list(self) -> List[Routine]:
        return sorted(self._routines.values(), key=lambda r: r.goal_key)
