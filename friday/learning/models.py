"""Ch 15 — learning data models: the immutable records of the learning pipeline.

These frozen dataclasses are the pure vocabulary the M9 Learning subsystem folds
one verified experience through: a ``VerifiedExperience`` is discovered into a
``DiscoveredPattern`` (repeated verified evidence), generalized into a transferable
``Principle`` (Ch 15.6/15.9), and validated into a ``ValidationResult``; a
``LearningStep`` is the audit record of one ``ingest()``.

Isolation (Property 1 / Req 5.2): this module holds only plain data — it MUST NOT
import ``friday.memory.controller``, ``friday.memory.runtime``, or any
``friday.competence`` module, and MUST NOT reference ``FridayMemory``/``MemoryStore``.
No literal application name, site name, or URL appears here (Axiom 15).
"""

from __future__ import annotations

import math

def _is_finite(value) -> bool:
    """math.isfinite without OverflowError on huge ints."""
    try:
        return math.isfinite(value)
    except (OverflowError, TypeError, ValueError):
        return False

import hashlib
from dataclasses import dataclass
from enum import Enum
from typing import Optional, Tuple

# The (capability, environment) tuple keying competence evidence (mirrors the M8
# CompetenceModel precedent without importing it).
CompetenceKey = Tuple[str, str]


def _clean_text(value, limit=512):
    if not isinstance(value, str):
        return ""
    try:
        from friday.secrets_text import redact
        return redact(value)[:limit]
    except Exception:  # noqa: BLE001
        return "[withheld]"


def _finite(value, fallback, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return fallback
    try:
        number = float(value)
    except OverflowError:  # huge int is corrupt, not a crash
        return fallback
    return max(low, min(high, number)) if _is_finite(number) else fallback


def _clean_count(value):
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return max(0, min(value, 1000000))


def _clean_id(value, limit=512):
    """Identity-preserving id: overlong/secret ids hash, never
    truncate into an alias of a different identity."""
    if not isinstance(value, str) or not value:
        return ""
    try:
        from friday.secrets_text import redact
        secret = redact(value) != value
    except Exception:  # noqa: BLE001
        secret = True
    if len(value) <= limit and not secret:
        return value
    return "id-sha256:" + hashlib.sha256(
        value.encode("utf-8")).hexdigest()[:32]


def _clean_tuple(value, limit=128):
    if isinstance(value, str):
        return (_clean_id(value),) if value else ()
    if not isinstance(value, (list, tuple)):
        return ()
    # Dedupe: the same provenance/applicability token repeated
    # is one token, not corroboration counted repeatedly.
    return tuple(dict.fromkeys(
        _clean_id(v) for v in value[:limit] if isinstance(v, str) and v))


@dataclass(frozen=True)
class VerifiedExperience:
    """Ch 15.19 — one unit of experience the learner may consume.

    Only records whose ``verified`` field is ``True`` may enter the learning
    pipeline (the hard gate of Ch 15.19).
    """

    goal_id: str
    capability: str
    environment: str
    outcome_signature: str      # stable hash of the observed outcome (repetition key)
    prediction_error: float     # 0..1 from the M8 reflection
    verified: bool              # HARD GATE — must be True to be learned from
    competence_delta: float     # signed nudge carried from reflection
    logical_time: int
    wall_time: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "goal_id", _clean_id(self.goal_id))
        object.__setattr__(self, "capability", _clean_id(self.capability, 256))
        object.__setattr__(self, "environment", _clean_id(self.environment, 256))
        object.__setattr__(self, "outcome_signature",
                           _clean_id(self.outcome_signature))
        error = _finite(self.prediction_error, 1.0, -1.0, 1.0)
        object.__setattr__(self, "prediction_error",
                           error if error >= 0 else 1.0)
        object.__setattr__(self, "verified", self.verified is True)
        object.__setattr__(self, "competence_delta",
                           _finite(self.competence_delta, 0.0, -1.0, 1.0))
        object.__setattr__(self, "logical_time", _clean_count(self.logical_time))
        object.__setattr__(self, "wall_time",
                           _finite(self.wall_time, 0.0, 0.0, 253402300800.0))


@dataclass(frozen=True)
class DiscoveredPattern:
    """A pattern backed by repeated verified experience (support >= min_repetitions)."""

    signature: str
    capability: str
    environment: str
    support: int                # count of verified repetitions (>= min_repetitions)
    mean_prediction_error: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "signature", _clean_id(self.signature, 1024))
        object.__setattr__(self, "capability", _clean_id(self.capability, 256))
        object.__setattr__(self, "environment", _clean_id(self.environment, 256))
        object.__setattr__(self, "support", _clean_count(self.support))
        mean_error = _finite(self.mean_prediction_error, 1.0, -1.0, 1.0)
        # A pattern needs repetition: below support 2 there is no
        # pattern, and its error is unknown (1), never perfect (0).
        object.__setattr__(self, "mean_prediction_error",
                           mean_error if mean_error >= 0
                           and self.support >= 2 else 1.0)


@dataclass(frozen=True)
class Principle:
    """A generalized, transferable learning lifted from one or more patterns (Ch 15.6/15.9).

    ``applicability`` and ``source_signatures`` are tuples so the record stays
    immutable and hashable; ``statement`` carries no literal app/site name (Axiom 15).
    ``confidence`` is clamped to ``[0, 1]`` on construction and derived monotonically
    from accumulated support.
    """

    id: str
    statement: str                    # human-readable, NO literal app/site names (Axiom 15)
    applicability: Tuple[str, ...]    # capability/environment classes it transfers to
    source_signatures: Tuple[str, ...]
    support: int
    confidence: float                 # in [0, 1], monotonically derived from support

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _clean_id(self.id))
        object.__setattr__(self, "statement", _clean_text(self.statement, 1024))
        object.__setattr__(self, "applicability",
                           _clean_tuple(self.applicability))
        object.__setattr__(self, "source_signatures",
                           _clean_tuple(self.source_signatures))
        object.__setattr__(self, "support", _clean_count(self.support))
        # Bool/str/NaN confidence is unknown (0), never perfect (1).
        # Unit clamp preserved; only support < 2 earns no confidence
        # (a single/no observation is not a generalization).
        object.__setattr__(self, "confidence",
                           _finite(self.confidence, 0.0, 0.0, 1.0)
                           if self.support >= 2 else 0.0)


class ValidationStatus(str, Enum):
    """Ch 15.4 — the outcome of validating a Principle before promotion."""

    VALIDATED = "validated"
    REJECTED = "rejected"


@dataclass(frozen=True)
class ValidationResult:
    """The audited result of one validation: status plus the signed improvement delta."""

    status: ValidationStatus
    principle_id: str
    improvement: float          # signed observed - baseline
    reason: str

    def __post_init__(self) -> None:
        improvement = _finite(self.improvement, None, -2.0, 2.0) \
            if not isinstance(self.improvement, bool) \
            and isinstance(self.improvement, (int, float)) \
            and _is_finite(self.improvement) else None
        status = self.status if isinstance(
            self.status, ValidationStatus) else ValidationStatus.REJECTED
        if improvement is None:
            # A validated verdict on a non-finite improvement is fabricated.
            status = ValidationStatus.REJECTED
            improvement = 0.0
        elif status is ValidationStatus.VALIDATED and improvement <= 0.0:
            # Validated with no measured improvement is fabricated.
            status = ValidationStatus.REJECTED
        if status is ValidationStatus.VALIDATED and not (
                isinstance(self.principle_id, str)
                and self.principle_id.strip()):
            # A validated verdict for no principle is anonymous.
            status = ValidationStatus.REJECTED
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "principle_id", _clean_id(self.principle_id))
        object.__setattr__(self, "improvement", improvement)
        object.__setattr__(self, "reason", _clean_text(self.reason))


@dataclass(frozen=True)
class LearningStep:
    """Audit record of one ingest(): what the pipeline did with a single experience."""

    discovered: Optional[DiscoveredPattern]
    generalized: Optional[Principle]
    validation: Optional[ValidationResult]
