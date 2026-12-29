"""Ch 16 — CompetenceRecord: evidence-tracked competence.

Evidence-backed success statistics with a Laplace-smoothed
confidence estimator clamped to ``[0.0, 1.0]``. (The former
CapabilityContract/Condition/WorldStateDelta types were
retired 2026-12-23; see docs/audit-dead-kernel-chapters.md.)
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class CompetenceRecord:
    """Ch 16 — evidence-backed success statistics for one capability."""

    attempts: int = 0
    successes: int = 0

    @property
    def confidence(self) -> float:
        """Laplace-smoothed success rate ``(successes + 1) / (attempts + 2)``.

        The estimator is a pure function of ``(successes, attempts)`` and the
        result is clamped to ``[0.0, 1.0]``.
        """
        # Corrupt counts (negative attempts, successes > attempts)
        # must not fabricate confidence: sanitise before estimating.
        attempts = min(max(0, int(self.attempts)), 10 ** 12) \
            if isinstance(self.attempts, int) \
            and not isinstance(self.attempts, bool) else 0
        successes = min(max(0, int(self.successes)), 10 ** 12) \
            if isinstance(self.successes, int) \
            and not isinstance(self.successes, bool) else 0
        successes = min(successes, attempts)
        value = (successes + 1) / (attempts + 2)
        return max(0.0, min(1.0, value))


