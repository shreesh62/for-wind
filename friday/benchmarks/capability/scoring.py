"""M14 — evidence-based scoring for capability benchmarks.

A benchmark passes ONLY if every ``required_evidence`` kind is present in the
execution's :class:`ExecutionEvidence` — the Evidence Law is the judge, never an
LLM self-report (the 4th law). Domain scores are weighted, bounded, deterministic
pass ratios.
"""

from __future__ import annotations

import math

def _is_finite(value) -> bool:
    """math.isfinite without OverflowError on huge ints."""
    try:
        return math.isfinite(value)
    except (OverflowError, TypeError, ValueError):
        return False

from typing import Tuple

from friday.benchmarks.capability.domains import CapabilityBenchmark
from friday.verification.evidence_law import EvidenceKind, ExecutionEvidence


def _canonical_id(value):
    """Identity key: case/whitespace/unicode-format spellings
    of one id are one item, never double-counted."""
    if not isinstance(value, str):
        return None
    import unicodedata as _ud
    folded = "".join(
        c for c in _ud.normalize("NFKD", value)
        if _ud.category(c) != "Cf")
    folded = folded.strip().lower()
    return folded or None


def _resolve_kind(name: str):
    """Resolve an EvidenceKind member name to the enum, or None if unknown."""
    try:
        return EvidenceKind[name]
    except KeyError:
        return None


def score_benchmark(benchmark: CapabilityBenchmark, evidence: ExecutionEvidence) -> bool:
    """True iff EVERY required evidence kind is present (real artifacts).

    An unknown evidence-kind name in a benchmark definition fails safe (the
    benchmark cannot pass), never raises. A benchmark with no required evidence
    passes only if at least one real artifact exists (generic activity).
    """
    required = getattr(benchmark, "required_evidence", None)
    if not isinstance(required, (tuple, list)) or len(required) > 100:
        # An over-cap checklist cannot be fully verified; truncating
        # it would drop unmet kinds and fabricate a pass.
        return False
    if not required:
        artifacts = getattr(evidence, "artifacts", None)
        if not isinstance(artifacts, (list, tuple)):
            return False
        return any(getattr(a, "is_real", False) is True
                   for a in list(artifacts)[:1000])
    for name in list(required)[:100]:
        kind = _resolve_kind(name) if isinstance(name, str) else None
        if kind is None:
            return False
        try:
            if evidence.has(kind) is not True:
                return False
        except Exception:
            return False
    return True


def score_domain(results: Tuple[Tuple[CapabilityBenchmark, bool], ...]) -> float:
    """Weighted pass ratio in [0, 1]; 0.0 when empty; deterministic.

    ``results`` is a tuple of (benchmark, passed) pairs.
    """
    def _weight(benchmark) -> float:
        # A NaN/inf/negative weight is corrupt input; counting it
        # made total NaN, the <= 0 guard false, and the naive clamp
        # max(0, min(1, nan)) == 1.0 a perfect score.
        weight = getattr(benchmark, "weight", None)
        if isinstance(weight, bool) or not isinstance(
                weight, (int, float)):
            return 0.0
        try:
            value = float(weight)
        except OverflowError:
            return 0.0
        return value if _is_finite(value) and 0 < value <= 10 ** 12 else 0.0

    if not isinstance(results, (tuple, list)) or len(results) > 10000:
        # Dropping the tail of an over-cap set could drop only
        # failures; the score is unknown, not perfect.
        return 0.0
    pairs = []
    by_id = {}
    for entry in results:
        if not (isinstance(entry, (tuple, list))
                and len(entry) == 2):
            # A malformed entry is unknown, never silently
            # dropped into an inflated score.
            return 0.0
        benchmark, passed = entry[0], entry[1]
        bid = _canonical_id(getattr(benchmark, "id", None))
        if bid:
            # One benchmark counted once; conflicting verdicts
            # resolve to the failure, never the inflated pass.
            if bid in by_id:
                prev_b, prev_passed = by_id[bid]
                keep = prev_b if _weight(prev_b) >= _weight(
                    benchmark) else benchmark
                by_id[bid] = (keep, prev_passed is True
                              and passed is True)
            else:
                by_id[bid] = (benchmark, passed)
        else:
            # Anonymous benchmarks dedupe by identity: the
            # same object repeated is one benchmark, and
            # conflicting verdicts resolve to the failure.
            anon_key = ("\x00anon", id(benchmark))
            if anon_key in by_id:
                prev_b, prev_passed = by_id[anon_key]
                by_id[anon_key] = (prev_b, prev_passed is True
                                   and passed is True)
            else:
                by_id[anon_key] = (benchmark, passed)
    pairs.extend(by_id.values())
    total_weight = sum(_weight(b) for b, _passed in pairs)
    if total_weight <= 0:
        return 0.0
    passed_weight = sum(_weight(b) for b, passed in pairs if passed is True)
    score = passed_weight / total_weight
    return max(0.0, min(1.0, score)) if _is_finite(score) else 0.0
