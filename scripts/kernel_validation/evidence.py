"""M13 — structured, JSON-serializable validation evidence records.

Every scenario run (on each path) produces a :class:`ValidationEvidence`
capturing the observable result, the lifecycle event types seen, timing, and any
error. Records are pure values with a ``to_dict`` for the parity report and
persistence.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, Tuple


@dataclass(frozen=True)
class ValidationEvidence:
    """Evidence from running one scenario on one path (legacy or kernel)."""

    scenario_id: str
    path: str                       # "legacy" | "kernel"
    result: str                     # "pass" | "fail" | "skipped"
    output: str = ""
    event_types: Tuple[str, ...] = ()
    latency_ms: float = 0.0
    error: str = ""
    probe_id: str = ""              # "" when the scenario is goal-text only
    assertions: Tuple[str, ...] = ()  # ordered probe observations
    truncated: bool = False

    def __post_init__(self) -> None:
        # Strict evidence: a string "false"/NaN latency/string
        # event_types must not become a pass-shaped record.
        if not isinstance(self.scenario_id, str) or not self.scenario_id.strip():
            raise ValueError("scenario_id must be non-empty str")
        if self.path not in ("legacy", "kernel"):
            raise ValueError(f"invalid evidence path {self.path!r}")
        if self.result not in ("pass", "fail", "skipped"):
            raise ValueError(f"invalid evidence result {self.result!r}")
        for name in ("output", "error", "probe_id"):
            if not isinstance(getattr(self, name), str):
                raise TypeError(f"{name} must be str")
        for name in ("event_types", "assertions"):
            value = getattr(self, name)
            if not isinstance(value, tuple) or not all(
                    isinstance(v, str) and v.strip() for v in value):
                raise TypeError(
                    f"{name} must be a tuple of non-empty str")
        if type(self.truncated) is not bool:
            raise TypeError("truncated must be a bool")
        if self.result == "pass" and self.error.strip():
            raise ValueError(
                "pass evidence with an error is contradictory")
        if isinstance(self.latency_ms, bool) or not isinstance(
                self.latency_ms, (int, float)):
            raise ValueError("latency_ms must be finite and >= 0")
        try:
            _lat = float(self.latency_ms)
        except (OverflowError, ValueError):
            raise ValueError(
                "latency_ms must be finite and >= 0") from None
        if not math.isfinite(_lat) or _lat < 0 or _lat > 10**9:
            raise ValueError("latency_ms must be finite and >= 0")
        # Truncation is judged on the ORIGINAL lengths: checking
        # after bounding made a 5000-char output report
        # truncated=False because the bound had already cut it.
        _trunc = (len(self.assertions) > 100
                  or len(self.event_types) > 100
                  or any(len(a) > 1000 for a in self.assertions)
                  or any(len(e) > 200 for e in self.event_types)
                  or len(self.output) > 2000
                  or len(self.error) > 1000
                  or len(self.scenario_id) > 200
                  or len(self.probe_id) > 200)
        # Bounded, redacted text: evidence travels into reports.
        from friday.browser_unknown import _bounded_note
        object.__setattr__(self, "output",
                           _bounded_note(self.output, 2000))
        object.__setattr__(self, "error",
                           _bounded_note(self.error, 1000))
        object.__setattr__(self, "scenario_id",
                           _bounded_note(self.scenario_id, 200))
        object.__setattr__(self, "probe_id",
                           _bounded_note(self.probe_id, 200))
        object.__setattr__(self, "truncated",
                           self.truncated is True or _trunc)
        object.__setattr__(self, "assertions", tuple(
            _bounded_note(a, 1000) for a in self.assertions[:100]))
        object.__setattr__(self, "event_types", tuple(
            _bounded_note(e, 200)
            for e in self.event_types[:100]))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "scenario_id": self.scenario_id,
            "path": self.path,
            "result": self.result,
            "output": self.output,
            "event_types": list(self.event_types),
            "latency_ms": self.latency_ms,
            "error": self.error,
            "probe_id": self.probe_id,
            "assertions": list(self.assertions),
            "truncated": self.truncated is True,
        }
