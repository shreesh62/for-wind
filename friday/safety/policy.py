"""Ch 35 — SafetyPolicy: immutable hard boundaries + confirmation rules.

The SafetyPolicy is the constitutional core the PermissionManager consults
(Constitution Article IX): a table of PermissionLevels that always require
explicit confirmation and a set of levels that are never allowed autonomously.
It is a frozen dataclass so it cannot be mutated at runtime (self-protection,
Ch 35.7). This module imports nothing from the rest of ``friday`` — the level
enum is referenced lazily inside :meth:`SafetyPolicy.default` to avoid a
circular import with ``friday.safety.permission``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - typing only
    from friday.safety.permission import PermissionLevel


@dataclass(frozen=True)
class SafetyPolicy:
    """Ch 35 — hard boundaries + confirmation rules; immutable at runtime."""

    # Bare SafetyPolicy() is the default policy, never an empty
    # (fail-open-looking) one; an explicitly passed empty set is
    # still the caller's stated choice and stays empty.
    confirm_levels: frozenset = field(
        default_factory=lambda: frozenset({3, 4, 5, 6, 8}))
    forbidden_levels: frozenset = field(
        default_factory=lambda: frozenset({7}))
    irreversible_confidence_floor: float = 0.85

    # IntEnum values of the default sets, spelled as ints so this
    # module still imports nothing from permission.py at load time
    # (PermissionLevel members hash/compare equal to these ints).
    _DEFAULT_CONFIRM = frozenset({3, 4, 5, 6, 8})
    _DEFAULT_FORBIDDEN = frozenset({7})

    @classmethod
    def _clean_levels(cls, value, defaults):
        """Frozenset of valid levels; malformed input fails closed.

        A string is not a set of levels, unhashable/unknown entries
        are not silently dropped into an empty (fail-open) set, and
        an unbounded iterable is not drained: any of those falls
        back to the default set for that field, unioned with any
        valid levels that were present. An explicitly empty
        list/tuple/set/frozenset stays empty (caller's choice).
        """
        if isinstance(value, (str, bytes)) or not isinstance(
                value, (list, tuple, set, frozenset)):
            return defaults
        if len(value) > 64:
            return defaults
        valid = set()
        malformed = False
        for item in value:
            if isinstance(item, bool) or not isinstance(item, int) \
                    or not 0 <= int(item) <= 8:
                malformed = True
            else:
                valid.add(int(item))
        if malformed:
            valid |= defaults
        return frozenset(valid)

    def __post_init__(self) -> None:
        # A mutable set handed in must not stay mutable through the
        # frozen policy, and a NaN/inf/huge floor must never disable
        # or crash the irreversible-confidence gate.
        object.__setattr__(self, "confirm_levels", self._clean_levels(
            self.confirm_levels, self._DEFAULT_CONFIRM))
        object.__setattr__(self, "forbidden_levels", self._clean_levels(
            self.forbidden_levels, self._DEFAULT_FORBIDDEN))
        floor = self.irreversible_confidence_floor
        if isinstance(floor, bool) or not isinstance(floor, (int, float)):
            floor = 0.85
        elif isinstance(floor, int):
            # Clamp by comparison: float(huge) raises OverflowError.
            floor = 1.0 if floor >= 1 else 0.0 if floor <= 0 else float(floor)
        elif not math.isfinite(floor):
            floor = 0.85
        object.__setattr__(
            self, "irreversible_confidence_floor",
            min(1.0, max(0.0, float(floor))))

    def _level_in(self, levels, level) -> bool:
        # Unknown/unhashable level, or a set mutated into a
        # non-set after construction, is never "not listed".
        if isinstance(level, bool) or not isinstance(level, int) \
                or not 0 <= int(level) <= 8:
            return True
        if not isinstance(levels, (set, frozenset, list, tuple)) \
                or len(levels) > 64:
            return True
        cleaned = set()
        for x in levels:
            if isinstance(x, bool) or not isinstance(x, int) \
                    or not 0 <= int(x) <= 8:
                return True  # mutated/corrupt set: fail closed
            cleaned.add(int(x))
        return int(level) in cleaned

    def requires_confirmation(self, level: "PermissionLevel") -> bool:
        """True when ``level`` always requires explicit confirmation."""
        return self._level_in(self.confirm_levels, level)

    def is_forbidden(self, level: "PermissionLevel") -> bool:
        """True when ``level`` is never allowed autonomously."""
        return self._level_in(self.forbidden_levels, level)

    @classmethod
    def default(cls) -> "SafetyPolicy":
        """The default policy: confirm risky levels, forbid autonomous KERNEL."""
        # Lazy import so policy.py never imports permission.py at module load
        # (permission.py imports policy.py — avoids the circular/ordering problem).
        from friday.safety.permission import PermissionLevel

        return cls(
            confirm_levels=frozenset(
                {
                    PermissionLevel.DELETION,
                    PermissionLevel.FINANCIAL,
                    PermissionLevel.IDENTITY,
                    PermissionLevel.ADMINISTRATIVE,
                    PermissionLevel.HARDWARE,
                }
            ),
            forbidden_levels=frozenset({PermissionLevel.KERNEL}),
        )
