"""Ch 9 — Belief: a confidence-weighted, decaying statement about the world."""

from __future__ import annotations

import math

def _is_finite(value) -> bool:
    """math.isfinite without OverflowError on huge ints."""
    try:
        return math.isfinite(value)
    except (OverflowError, TypeError, ValueError):
        return False

import hashlib
import time
import uuid
from dataclasses import dataclass, field, replace
from typing import List, Optional

from friday.temporal.aging import KnowledgeAging
from friday.world.provenance import (
    BeliefProvenance,
    RefreshPolicy,
    build_derivation_chain,
    derive_verification_status,
)


def _unit(value: object) -> float:
    """Clamp to [0, 1]; bool/str/NaN/inf become 0.0, never 1.0."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    try:
        number = float(value)
    except OverflowError:  # huge int is corrupt, not a crash
        return 0.0
    if not _is_finite(number):
        return 0.0
    return max(0.0, min(1.0, number))


def _strict(value: object):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:  # huge int is corrupt, not a crash
        return None
    return number if _is_finite(number) else None


def _clean_text(value: object, limit: int = 512) -> str:
    if not isinstance(value, str):
        return ""
    try:
        from friday.secrets_text import redact
        return redact(value)[:limit]
    except Exception:  # noqa: BLE001
        return "[withheld]"


def _safe_id(value: object, limit: int = 512) -> str:
    """Identity-preserving id: overlong/secret ids hash, never truncate
    into an alias of a different id or leak in reprs."""
    if not isinstance(value, str) or not value.strip():
        return ""
    try:
        from friday.secrets_text import redact
        clean = redact(value)
    except Exception:  # noqa: BLE001
        clean = ""
    if len(value) <= limit and clean == value:
        return value
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:32]
    return f"id-sha256:{digest}"


def _clean_ids(value: object, limit: int = 512) -> List[str]:
    if isinstance(value, str):
        return [_safe_id(value)] if value.strip() else []
    if not isinstance(value, (list, tuple)):
        return []
    return list(dict.fromkeys(
        _safe_id(v) for v in value[:10000]
        if isinstance(v, str) and v.strip()))[:limit]


def _clean_id_list(value: object, limit: int = 512) -> List[str]:
    """List/tuple of ids only; a bare string is corrupt, not evidence."""
    if not isinstance(value, (list, tuple)):
        return []
    return list(dict.fromkeys(
        _safe_id(v) for v in value[:10000]
        if isinstance(v, str) and v.strip()))[:limit]


@dataclass
class Belief:
    """A probabilistic statement the operator holds about reality."""

    description: str
    confidence: float  # 0.0 to 1.0
    source: str  # which sensor/runtime produced this
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    observed_at: float = field(default_factory=time.time)
    expires_at: Optional[float] = None  # None = never expires
    supporting_evidence: List[str] = field(default_factory=list)
    contradicting_evidence: List[str] = field(default_factory=list)
    dependencies: List[str] = field(default_factory=list)
    last_updated: float = field(default_factory=time.time)
    # M15 — World Model v2 additive fields (all defaulted; construction unaffected).
    half_life_seconds: float = 86400.0  # Req 1.7 — one day; <= 0 => instantly stale
    ttl_seconds: Optional[float] = None  # Req 2.1 — None = non-expiring
    refresh_policy: RefreshPolicy = RefreshPolicy.ON_STALE  # Req 2.3
    refresh_cost: float = 0.0  # Req 2.4 — clamped to [0.0, 1.0]
    high_impact: bool = False  # Req 4.3 — gates irreversible actions
    provenance: BeliefProvenance = field(default_factory=BeliefProvenance)  # Req 3.1

    def __post_init__(self) -> None:
        self.description = _clean_text(self.description, 1024)
        self.confidence = _unit(self.confidence)
        self.source = _clean_text(self.source, 256)
        if not isinstance(self.id, str) or not self.id.strip():
            self.id = str(uuid.uuid4())
        else:
            self.id = _safe_id(self.id)
        observed = _strict(self.observed_at)
        self.observed_at = max(0.0, observed) if observed is not None else 0.0
        if self.expires_at is not None:
            expires = _strict(self.expires_at)
            # Unknown expiry is already expired, never never-expiring.
            self.expires_at = expires if expires is not None else 0.0
        self.supporting_evidence = _clean_ids(self.supporting_evidence)
        self.contradicting_evidence = _clean_ids(self.contradicting_evidence)
        self.dependencies = _clean_ids(self.dependencies)
        updated = _strict(self.last_updated)
        self.last_updated = max(0.0, updated) \
            if updated is not None else self.observed_at
        half = _strict(self.half_life_seconds)
        # Invalid/infinite half-life is instantly stale, not eternal.
        self.half_life_seconds = half if half is not None else 0.0
        if self.ttl_seconds is not None:
            ttl = _strict(self.ttl_seconds)
            self.ttl_seconds = ttl if ttl is not None else 0.0
        if not isinstance(self.refresh_policy, RefreshPolicy):
            self.refresh_policy = RefreshPolicy.ON_STALE
        self.refresh_cost = _unit(self.refresh_cost)
        self.high_impact = self.high_impact is True
        if not isinstance(self.provenance, BeliefProvenance):
            self.provenance = BeliefProvenance()

    @property
    def expired(self) -> bool:
        if self.expires_at is None:
            return False
        expires = _strict(self.expires_at)
        return expires is None or time.time() >= expires

    def decay(self, rate: float = 0.01, now: Optional[float] = None) -> "Belief":
        """Return a new Belief with confidence reduced by temporal decay."""
        current = _strict(now) if now is not None else time.time()
        if current is None:
            return replace(self, confidence=0.0,
                           last_updated=_strict(self.observed_at) or 0.0)
        observed = _strict(self.observed_at) or 0.0
        dt = max(0.0, current - observed)
        parsed_rate = _strict(rate)
        if parsed_rate is None or parsed_rate < 0:
            # Corrupt decay rate: unknown decay is not preserved
            # confidence.
            return replace(self, confidence=0.0, last_updated=current)
        new_conf = _unit(_unit(self.confidence) - parsed_rate * dt)
        return replace(self, confidence=new_conf, last_updated=current)

    def reinforce(self, confidence: float, evidence_id: Optional[str] = None) -> "Belief":
        """Return a new Belief strengthened by a corroborating observation.

        Combined via noisy-OR: 1 - (1-a)(1-b) — two agreeing sources yield
        higher confidence than either alone.
        """
        supporting = _clean_ids(self.supporting_evidence)
        clean_id = _safe_id(evidence_id) \
            if isinstance(evidence_id, str) else ""
        if evidence_id is not None and not clean_id.strip():
            return replace(self, supporting_evidence=supporting)
        corroboration = _strict(confidence)
        if corroboration is None or not 0.0 < corroboration <= 1.0:
            # Corrupt/zero/out-of-range corroboration changes
            # nothing (never clamped into perfect proof) and must
            # not refresh the observation timestamp into freshness.
            return replace(self, supporting_evidence=supporting)
        if clean_id and clean_id in supporting:
            # The same evidence cannot corroborate itself repeatedly.
            return replace(self, supporting_evidence=supporting)
        combined = 1.0 - (1.0 - _unit(self.confidence)) \
            * (1.0 - corroboration)
        if clean_id:
            supporting = (supporting + [clean_id])[-512:]
        now = time.time()
        return replace(
            self,
            confidence=combined,
            supporting_evidence=supporting,
            observed_at=now,
            last_updated=now,
        )

    def contradict(self, confidence: float, evidence_id: Optional[str] = None) -> "Belief":
        """Return a new Belief weakened by a contradicting observation."""
        contradicting = _clean_ids(self.contradicting_evidence)
        clean_id = _safe_id(evidence_id) \
            if isinstance(evidence_id, str) else ""
        if evidence_id is not None and not clean_id.strip():
            return replace(self, contradicting_evidence=contradicting)
        contradiction = _strict(confidence)
        if contradiction is None or not 0.0 < contradiction <= 1.0:
            return replace(self, contradicting_evidence=contradicting)
        if clean_id and clean_id in contradicting:
            return replace(self, contradicting_evidence=contradicting)
        reduced = _unit(self.confidence) * (1.0 - contradiction)
        if clean_id:
            contradicting = (contradicting + [clean_id])[-512:]
        return replace(
            self,
            confidence=reduced,
            contradicting_evidence=contradicting,
            last_updated=time.time(),
        )

    def freshness(self, now: float) -> float:
        """Freshness in ``[0, 1]`` at ``now``, decaying by half-life from observation.

        Delegates to ``KnowledgeAging.freshness`` (M9) so there is exactly one
        implementation of the ``0.5 ** (age / half_life)`` decay curve in the codebase
        (Req 1.5). ``now`` is an explicit float argument; this method never reads a
        system clock, keeping freshness deterministic and replay-safe (Req 1.8).

        With ``half_life_seconds <= 0`` the belief is fresh only at the instant of
        observation (``1.0`` when ``now <= observed_at``, else ``0.0``); with
        ``now <= observed_at`` freshness clamps to ``1.0`` (Req 1.4, 1.7).
        """
        aging = KnowledgeAging(half_life_seconds=self.half_life_seconds)
        return aging.freshness(self.observed_at, now)

    def is_stale(self, now: float, staleness_threshold: float = 0.1) -> bool:
        """Whether the belief is stale at ``now`` by TTL or freshness decay.

        Stale when ``ttl_seconds`` is set and the age (``now - observed_at``) exceeds
        it (a non-positive ``ttl_seconds`` therefore makes the belief stale for any
        ``now > observed_at``), OR when ``freshness(now)`` has decayed below
        ``staleness_threshold`` (Req 2.2, 2.7, 4.7).

        Pure and replay-safe: ``now`` is explicit and no system clock is read. Hard
        expiry (``expires_at``) is intentionally not considered here — that
        precedence is resolved by the belief store (Req 2.8).
        """
        current = _strict(now)
        if current is None:
            return True
        observed = _strict(self.observed_at)
        if observed is None:
            return True
        if self.ttl_seconds is not None:
            ttl = _strict(self.ttl_seconds)
            if ttl is None or (current - observed) > ttl:
                return True
        threshold = _strict(staleness_threshold)
        threshold = max(0.0, min(1.0, threshold)) \
            if threshold is not None else 0.1
        return self.freshness(current) < threshold

    def add_supporting_observation(self, observation_id: str) -> "Belief":
        """Return a new Belief with ``observation_id`` recorded as supporting evidence.

        Appends the id to ``provenance.supporting_observations`` and mirrors it into
        the legacy ``supporting_evidence`` field (Req 3.9), then recomputes
        ``verification_status`` (Req 3.3). A brand-new ``BeliefProvenance`` is built
        with copied lists so the original belief and its provenance are never mutated.
        """
        clean_id = _safe_id(observation_id) \
            if isinstance(observation_id, str) else ""
        if not clean_id.strip():
            return replace(self)  # empty evidence verifies nothing
        observation_id = clean_id
        prov = self.provenance if isinstance(
            self.provenance, BeliefProvenance) else BeliefProvenance()
        existing_supporting = _clean_id_list(
            prov.supporting_observations)
        new_supporting = existing_supporting if (
            observation_id in existing_supporting) else (
            existing_supporting + [observation_id])[-512:]
        new_contradicting = _clean_id_list(
            prov.contradicting_observations)
        new_status = derive_verification_status(
            new_supporting, new_contradicting, prov.verification_status
        )
        new_prov = BeliefProvenance(
            supporting_observations=new_supporting,
            contradicting_observations=new_contradicting,
            derivation_chain=_clean_id_list(prov.derivation_chain, 20),
            verification_status=new_status,
        )
        legacy = _clean_ids(self.supporting_evidence)
        new_legacy = legacy if observation_id in legacy else (
            legacy + [observation_id])[-512:]
        return replace(self, provenance=new_prov, supporting_evidence=new_legacy)

    def add_contradicting_observation(self, observation_id: str) -> "Belief":
        """Return a new Belief with ``observation_id`` recorded as contradicting evidence.

        Symmetric to ``add_supporting_observation``: appends the id to
        ``provenance.contradicting_observations`` and mirrors it into the legacy
        ``contradicting_evidence`` field (Req 3.9, 3.4), then recomputes
        ``verification_status`` (Req 3.6). A new ``BeliefProvenance`` with copied
        lists is built so the original belief is never mutated.
        """
        clean_id = _safe_id(observation_id) \
            if isinstance(observation_id, str) else ""
        if not clean_id.strip():
            return replace(self)
        observation_id = clean_id
        prov = self.provenance if isinstance(
            self.provenance, BeliefProvenance) else BeliefProvenance()
        existing_contradicting = _clean_id_list(
            prov.contradicting_observations)
        new_contradicting = existing_contradicting if (
            observation_id in existing_contradicting) else (
            existing_contradicting + [observation_id])[-512:]
        new_supporting = _clean_id_list(prov.supporting_observations)
        new_status = derive_verification_status(
            new_supporting, new_contradicting, prov.verification_status
        )
        new_prov = BeliefProvenance(
            supporting_observations=new_supporting,
            contradicting_observations=new_contradicting,
            derivation_chain=_clean_id_list(prov.derivation_chain, 20),
            verification_status=new_status,
        )
        legacy = _clean_ids(self.contradicting_evidence)
        new_legacy = legacy if observation_id in legacy else (
            legacy + [observation_id])[-512:]
        return replace(self, provenance=new_prov, contradicting_evidence=new_legacy)

    def derive_from(self, parents: List["Belief"]) -> "Belief":
        """Return a new Belief recording ``parents`` as its derivation ancestry.

        Builds the ordered, de-duplicated, acyclic ``derivation_chain`` (root ->
        immediate parent) via ``build_derivation_chain``, which rejects self-reference
        and cycles and bounds the chain to ``MAX_DERIVATION_CHAIN`` entries (Req 3.1,
        3.2, 3.7, 3.8). A new ``BeliefProvenance`` copying the other fields is built so
        the original belief and its provenance are never mutated.
        """
        safe_parents = [
            p for p in parents[:100]
            if isinstance(p, Belief)
            and isinstance(getattr(p, "provenance", None), BeliefProvenance)
        ] if isinstance(parents, (list, tuple)) else []
        new_chain = build_derivation_chain(
            [(p.provenance.derivation_chain, p.id) for p in safe_parents],
            self.id,
        )
        prov = self.provenance if isinstance(
            self.provenance, BeliefProvenance) else BeliefProvenance()
        new_prov = BeliefProvenance(
            supporting_observations=_clean_id_list(
                prov.supporting_observations),
            contradicting_observations=_clean_id_list(
                prov.contradicting_observations),
            derivation_chain=new_chain,
            verification_status=prov.verification_status,
        )
        return replace(self, provenance=new_prov)
