"""Ch 20 — Cognitive Kernel: Lamport logical clock paired with wall time."""

from __future__ import annotations

import math
import threading
import time
from typing import Dict, Tuple


def _valid_logical(value: object) -> int:
    """Coerce a logical time to a non-negative int or raise ValueError.

    Bools, NaN/inf, non-numeric and negative values are corrupt
    state, not a time: silently accepting them (int(nan) raises
    anyway; int(True) == 1) would corrupt ordering guarantees.
    """
    if isinstance(value, bool):
        raise ValueError("invalid logical time")
    if isinstance(value, int):
        if value < 0 or value > 2 ** 62:
            raise ValueError("invalid logical time")
        return value
    if isinstance(value, float):
        # Integral floats only: 1.9 truncating to 1 would
        # silently move ordering backwards, and a string
        # "5" is corrupt state, not a time.
        if not math.isfinite(value) or value < 0 \
                or not value.is_integer() or value > 2 ** 62:
            raise ValueError("invalid logical time")
        return int(value)
    raise ValueError("invalid logical time")


class CognitiveClock:
    """Monotonic logical clock (Lamport) with wall-time pairing."""

    def __init__(self, initial: int = 0) -> None:
        self._lock = threading.RLock()
        self._t = _valid_logical(initial)

    def tick(self) -> int:
        with self._lock:
            # Post-construction mutation must not issue a corrupt
            # (NaN/string/huge) logical time as if it were valid.
            self._t = _valid_logical(self._t)
            if self._t >= 2 ** 62:
                # Issuing past the bound would produce a time
                # restore() itself rejects as corrupt.
                raise OverflowError("logical clock exhausted")
            self._t += 1
            return self._t

    def now(self) -> Tuple[int, float]:
        with self._lock:
            return _valid_logical(self._t), time.time()

    def update(self, received: int) -> int:
        """Lamport merge with a logical time received from elsewhere."""
        received = _valid_logical(received)
        with self._lock:
            self._t = _valid_logical(self._t)
            if max(self._t, received) >= 2 ** 62:
                raise OverflowError("logical clock exhausted")
            self._t = max(self._t, received) + 1
            return self._t

    def serialize(self) -> Dict[str, float]:
        with self._lock:
            return {"logical": _valid_logical(self._t),
                    "wall": time.time()}

    def restore(self, state: Dict[str, float]) -> None:
        """Restore from serialize() output. Never moves backwards:
        restoring an older checkpoint into a clock that has already
        advanced past it keeps the higher value, so logical times
        already handed out are never re-issued."""
        if not isinstance(state, dict) or "logical" not in state:
            raise ValueError("invalid clock state")
        restored = _valid_logical(state["logical"])
        with self._lock:
            self._t = max(_valid_logical(self._t), restored)
