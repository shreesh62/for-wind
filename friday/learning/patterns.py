"""Ch 15.5 — pattern discovery: patterns emerge from repetition, never a single success.

``PatternDiscovery`` accumulates :class:`VerifiedExperience` records and only emits a
:class:`DiscoveredPattern` once the *same* stable signature
``(capability, environment, outcome_signature)`` has recurred at least
``min_repetitions`` times. A single verified success proves nothing (Ch 15.5); only
repeated verified evidence is a pattern.

Isolation (Property 1 / Req 5.2): this module holds only pure discovery logic over the
plain data models in :mod:`friday.learning.models`. It MUST NOT import
``friday.memory.controller``, ``friday.memory.runtime``, or any ``friday.competence``
module, and MUST NOT reference ``FridayMemory``/``MemoryStore``. No literal application
name, site name, or URL appears here (Axiom 15).
"""

from __future__ import annotations

import hashlib
import math

def _is_finite(value) -> bool:
    """math.isfinite without OverflowError on huge ints."""
    try:
        return math.isfinite(value)
    except (OverflowError, TypeError, ValueError):
        return False

from collections import OrderedDict
from typing import List, Optional

from friday.learning.models import DiscoveredPattern, VerifiedExperience


def _signature(experience: VerifiedExperience) -> str:
    """Stable string key grouping repeated verified experience.

    Derived deterministically from ``(capability, environment, outcome_signature)`` so the
    same recurring outcome always buckets together. Uses a NUL delimiter so component
    values cannot collide across bucket boundaries.
    """

    return "\x00".join(
        (experience.capability, experience.environment, experience.outcome_signature)
    )


class PatternDiscovery:
    """Ch 15.5 — patterns emerge from repetition, never a single success."""

    _MAX_BUCKETS = 4096

    def __init__(self, *, min_repetitions: int = 3) -> None:
        # A single success proves nothing: the floor is 2, and an
        # invalid threshold falls back to the documented default.
        if isinstance(min_repetitions, bool) or not isinstance(
                min_repetitions, int):
            min_repetitions = 3
        self._min_repetitions = max(2, min(min_repetitions, 10000))
        # signature -> [count, error_sum] aggregate (bounded keys,
        # no unbounded per-bucket experience lists).
        self._buckets: "OrderedDict[str, List[float]]" = OrderedDict()
        # Exact same experience object redelivered is duplicate
        # delivery, not repetition. Strong refs (bounded) also
        # prevent id() reuse aliasing a fresh experience.
        self._seen_objects: "OrderedDict[int, object]" = OrderedDict()

    def observe(self, experience: VerifiedExperience) -> Optional[DiscoveredPattern]:
        """Accumulate a verified experience; return a pattern once repetition threshold met."""
        if getattr(experience, "verified", None) is not True:
            return None
        seen = getattr(self, "_seen_objects", None)
        if not isinstance(seen, OrderedDict):
            seen = OrderedDict()
            self._seen_objects = seen
        if id(experience) in seen:
            return None
        seen[id(experience)] = experience
        while len(seen) > 4096:
            seen.popitem(last=False)
        # Capability + signature are the identity; environment may be
        # legitimately unknown ("") in the real reflection stream.
        # Empty identity never aggregates; a whitespace string is
        # still a distinct caller-supplied key, not missing data.
        if not all(isinstance(getattr(experience, name, None), str)
                   and getattr(experience, name)
                   for name in ("capability", "outcome_signature")):
            return None
        if not isinstance(getattr(experience, "environment", None), str):
            return None
        # Hash the FULL signature: truncating it merged distinct
        # outcomes sharing a long prefix into one fabricated pattern.
        signature = hashlib.sha256(
            _signature(experience).encode("utf-8")).hexdigest()
        bucket = self._buckets.get(signature)
        if bucket is None:
            bucket = [0, 0.0]
            self._buckets[signature] = bucket
            while len(self._buckets) > self._MAX_BUCKETS:
                self._buckets.popitem(last=False)
        else:
            self._buckets.move_to_end(signature)
        error = experience.prediction_error
        if isinstance(error, bool) or not isinstance(error, (int, float)) \
                or not _is_finite(error) or not 0.0 <= error <= 1.0:
            # Out-of-range error is corrupt, never clamped into
            # a perfect (0) or known score.
            error = 1.0
        bucket[0] += 1
        bucket[1] += float(error)
        support = int(bucket[0])
        if support < self._min_repetitions:
            return None
        return DiscoveredPattern(
            signature=signature,
            capability=experience.capability,
            environment=experience.environment,
            support=support,
            mean_prediction_error=bucket[1] / support,
        )

    def support(self, signature: str) -> int:
        """How many verified repetitions currently back this pattern signature."""
        if not isinstance(signature, str):
            return 0
        bucket = self._buckets.get(signature[:1024])
        if bucket is None and len(signature) > 64:
            # Accept the pre-hash joined form for lookup compat.
            bucket = self._buckets.get(hashlib.sha256(
                signature.encode("utf-8")).hexdigest())
        if not isinstance(bucket, (list, tuple)) or not bucket:
            return 0
        count = bucket[0]
        return count if isinstance(count, int) \
            and not isinstance(count, bool) and 0 <= count <= 10 ** 9 else 0
