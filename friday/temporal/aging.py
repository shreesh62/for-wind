"""Ch 9.22/49 — KnowledgeAging: decay knowledge freshness; flag stale items.

Ages knowledge/belief freshness over time and flags items that have decayed
below a staleness threshold as candidates for refresh. Freshness decays with a
half-life, reusing the ``CompetenceModel`` decay precedent
(``0.5 ** (elapsed / half_life)``, see ``friday/competence/model.py``) rather
than re-implementing a decay curve.

Like every temporal component, ``KnowledgeAging`` reads time ONLY from values
carried on Kernel_Events (``logical_time`` / ``wall_time``, Ch 52) — it takes
``now`` and ``observed_at`` as arguments and constructs no clock of its own, so
freshness reasoning stays deterministic and replay-safe under ``FRIDAY_DRY_RUN=1``.

This half-life decay is distinct from linear ttl-window freshness: a
half-life expresses gradual, unbounded decay while a ttl expresses a
hard freshness window.
"""

from __future__ import annotations

import math

def _is_finite(value) -> bool:
    """math.isfinite without OverflowError on huge ints."""
    try:
        return math.isfinite(value)
    except (OverflowError, TypeError, ValueError):
        return False

from typing import Any, List, Optional

_FUTURE_SKEW_SECONDS = 60.0


def _strict(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:  # huge int is corrupt, not a crash
        return None
    return number if _is_finite(number) else None


class KnowledgeAging:
    """Ch 9.22/49 — decay knowledge freshness; flag stale items for refresh.

    Reuses the ``CompetenceModel`` decay precedent:
    ``factor = 0.5 ** (elapsed / half_life)``.
    """

    def __init__(
        self, *, half_life_seconds: float = 86_400.0, stale_threshold: float = 0.25
    ) -> None:
        half = _strict(half_life_seconds)
        # Invalid half-life is instantly stale, never fresh-forever.
        self._half_life = half if half is not None and half > 0 else 0.0
        threshold = _strict(stale_threshold)
        self._stale_threshold = threshold \
            if threshold is not None and 0.0 <= threshold <= 1.0 else 0.25

    def freshness(self, observed_at: float, now: float) -> float:
        """Freshness in [0, 1]; unknown timestamps are 0."""
        observed = _strict(observed_at)
        current = _strict(now)
        if observed is None or current is None or observed < 0 \
                or current < 0:
            return 0.0  # negative stamps are unknown, never fresh
        elapsed = current - observed
        if elapsed < -_FUTURE_SKEW_SECONDS:
            return 0.0  # far-future stamp: unknown, not fresh
        if elapsed <= 0.0:
            return 1.0
        half = _strict(self._half_life)
        if half is None or half <= 0.0:
            return 0.0
        value = 0.5 ** (elapsed / half)
        return max(0.0, min(1.0, value)) if _is_finite(value) else 0.0

    def stale_items(self, items: List[Any], now: float) -> List[Any]:
        """Items whose recomputed freshness is below the threshold (bounded)."""
        if not isinstance(items, (list, tuple)):
            return []
        threshold = _strict(self._stale_threshold)
        threshold = threshold \
            if threshold is not None and 0.0 <= threshold <= 1.0 else 0.25
        # The caller already materialised the list; truncating it
        # would read stale items past the cap as clean.
        return [
            item
            for item in items
            if self.freshness(getattr(item, "observed_at", None), now)
            < threshold
        ]
