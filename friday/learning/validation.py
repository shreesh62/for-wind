"""Ch 15.4/15.19 — the validated pipeline: promote a learning only after measurable, verified improvement.

``PatternDiscovery`` proves a lesson *recurred* and the :class:`Generalizer` lifts it into a
transferable :class:`Principle`; the :class:`LearningValidator` is the final gate before that
principle may be promoted to procedural memory. It enforces the two conditions of Ch 15.4/15.19:

* **Hard verification gate (Ch 15.19).** Only a ``verified is True`` experience may ever be
  promoted — an unverified experience is always ``REJECTED``, regardless of any measured delta.
* **Measurable improvement.** Even when verified, promotion requires a signed improvement delta
  ``observed - baseline >= min_improvement`` — a learning that does not measurably help is
  ``REJECTED``.

The validator also provides the *unlearning* predicate: a previously-validated principle whose
confidence has decayed at or below the configured ``retire_floor`` should be retired
(:meth:`should_unlearn`), so it is no longer proposed for procedural promotion.

Isolation (Property 1 / Req 5.2): this module holds only pure validation logic over the plain
data models in :mod:`friday.learning.models`. It MUST NOT import ``friday.memory.controller``,
``friday.memory.runtime``, or any ``friday.competence`` module, and MUST NOT reference
``FridayMemory``/``MemoryStore``. No literal application name, site name, or URL appears here
(Axiom 15).
"""

from __future__ import annotations

import math

def _is_finite(value) -> bool:
    """math.isfinite without OverflowError on huge ints."""
    try:
        return math.isfinite(value)
    except (OverflowError, TypeError, ValueError):
        return False


from friday.learning.models import Principle, ValidationResult, ValidationStatus


def _strict(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:  # huge int is corrupt, not a crash
        return None
    return number if _is_finite(number) else None


class LearningValidator:
    """Ch 15.4/15.19 — promote a learning only after measurable, verified improvement."""

    def __init__(self, *, min_improvement: float = 0.05, retire_floor: float = 0.2) -> None:
        # NaN/negative thresholds would validate worsening or never
        # retire; unknown policy falls back to documented defaults.
        parsed = _strict(min_improvement)
        # Negative/zero policy would validate no improvement at all.
        self._min_improvement = parsed \
            if parsed is not None and 0.0 < parsed <= 2.0 else 0.05
        parsed = _strict(retire_floor)
        self._retire_floor = parsed \
            if parsed is not None and 0.0 <= parsed <= 1.0 else 0.2

    def validate(
        self,
        principle: Principle,
        *,
        baseline: float,
        observed: float,
        verified: bool,
    ) -> ValidationResult:
        """Return ``VALIDATED`` iff ``verified is True`` AND ``observed - baseline >= min_improvement``.

        The result always carries the signed ``improvement`` delta (``observed - baseline``) so the
        outcome is auditable. Returns ``REJECTED`` when the experience is unverified (the hard gate
        of Ch 15.19) or when the improvement falls below ``min_improvement``.
        """

        base = _strict(baseline)
        obs = _strict(observed)
        # Measurements are unit scores: an out-of-range value is
        # corrupt evidence, not a clamped fabricated improvement.
        if base is not None and not 0.0 <= base <= 1.0:
            base = None
        if obs is not None and not 0.0 <= obs <= 1.0:
            obs = None
        if not isinstance(principle, Principle) or not principle.id:
            return ValidationResult(
                status=ValidationStatus.REJECTED,
                principle_id="",
                improvement=0.0,
                reason="unknown principle",
            )
        # A principle with no provenance/support/applicability is
        # fabricated, however large the claimed improvement.
        _support = getattr(principle, "support", None)
        _sources = getattr(principle, "source_signatures", ())
        _applies = getattr(principle, "applicability", ())
        _statement = getattr(principle, "statement", "")
        _confidence = _strict(getattr(principle, "confidence", None))
        if isinstance(_support, bool) or not isinstance(_support, int) \
                or not 2 <= _support <= 1000000 \
                or _confidence is None \
                or not 0.0 <= _confidence <= 1.0 \
                or not isinstance(_sources, (list, tuple)) \
                or not any(isinstance(v, str) and v.strip()
                           for v in _sources) \
                or not isinstance(_applies, (list, tuple)) \
                or not any(isinstance(v, str) and v.strip()
                           for v in _applies) \
                or not isinstance(_statement, str) \
                or not _statement.strip() \
                or "insufficient" in _statement.lower():
            return ValidationResult(
                status=ValidationStatus.REJECTED,
                principle_id=principle.id,
                improvement=0.0,
                reason="principle lacks provenance/support",
            )
        if base is None or obs is None:
            return ValidationResult(
                status=ValidationStatus.REJECTED,
                principle_id=getattr(principle, "id", ""),
                improvement=0.0,
                reason="invalid measurement (non-finite baseline/observed)",
            )
        improvement = max(-2.0, min(2.0, obs - base))

        if verified is not True:
            return ValidationResult(
                status=ValidationStatus.REJECTED,
                principle_id=principle.id,
                improvement=improvement,
                reason="unverified experience (hard gate, Ch 15.19)",
            )

        threshold = _strict(self._min_improvement)
        threshold = threshold \
            if threshold is not None and 0.0 < threshold <= 2.0 else 0.05
        if improvement < threshold:
            return ValidationResult(
                status=ValidationStatus.REJECTED,
                principle_id=principle.id,
                improvement=improvement,
                reason=(
                    f"improvement {improvement:.4f} below min_improvement "
                    f"{threshold:.4f}"
                ),
            )

        return ValidationResult(
            status=ValidationStatus.VALIDATED,
            principle_id=principle.id,
            improvement=improvement,
            reason=(
                f"verified improvement {improvement:.4f} >= min_improvement "
                f"{threshold:.4f}"
            ),
        )

    def should_unlearn(self, principle: Principle, current_confidence: float) -> bool:
        """``True`` when a previously-validated principle's confidence has decayed to/below the retire floor.

        The retire floor is a fixed policy of this validator (``retire_floor`` from ``__init__``).
        Fires exactly at or below the floor so a principle sitting on the boundary is retired.
        """

        confidence = _strict(current_confidence)
        if confidence is None or not 0.0 <= confidence <= 1.0:
            return True  # unknown/corrupt confidence: retire
        floor = _strict(self._retire_floor)
        floor = floor \
            if floor is not None and 0.0 <= floor <= 1.0 else 0.2
        return confidence <= floor
