"""M16 — RecoveryContract: how a candidate action can be walked back if it
goes wrong. FAS §A2.3.3 — every action declares
``{undo, rollback, verification, compensation, recovery}``.

The descriptor strings *name* the plan (empty = none); the object is a pure,
immutable, JSON-projectable value with no I/O.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict


def _clean(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    try:
        from friday.secrets_text import redact
        return redact(value.strip())[:512]
    except Exception:  # noqa: BLE001
        return "[withheld]"


@dataclass(frozen=True)
class RecoveryContract:
    """A candidate's declared walk-back plan (Requirement 1.1)."""

    undoable: bool = False
    rollback: str = ""
    verification: str = ""
    compensation: str = ""
    recovery: str = ""

    def __post_init__(self) -> None:
        # "false"/1 is not undoable; whitespace is not a rollback plan.
        object.__setattr__(self, "undoable", self.undoable is True)
        for name in ("rollback", "verification", "compensation", "recovery"):
            object.__setattr__(self, name, _clean(getattr(self, name)))

    @property
    def has_undo_path(self) -> bool:
        """True only for an explicit undoable flag or a named plan."""
        return self.undoable is True or bool(
            isinstance(self.rollback, str) and self.rollback.strip()) or bool(
            isinstance(self.compensation, str)
            and self.compensation.strip())

    def to_dict(self) -> Dict[str, Any]:
        """JSON-safe projection of all fields (Requirement 1.5)."""
        # Re-sanitise: frozen fields can still be mutated via
        # object.__setattr__; descriptors must never leak secrets.
        return {
            "undoable": self.undoable is True,
            "rollback": _clean(self.rollback),
            "verification": _clean(self.verification),
            "compensation": _clean(self.compensation),
            "recovery": _clean(self.recovery),
        }
