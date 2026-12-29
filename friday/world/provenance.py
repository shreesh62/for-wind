"""Ch 9 — Belief provenance: the recorded origin and derivation of a belief.

Captures why the World Model holds a belief — the supporting and contradicting
observation IDs, the ordered derivation chain of parent beliefs (root -> immediate
parent), and a verification status. Also declares the refresh policy vocabulary a
future refresh executor will consume.

Domain-agnostic per Axiom 15: this module depends only on the standard library and
imports no belief/observation types.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, List, Tuple


def _clean_ids(value: Any, limit: int = 512) -> List[str]:
    if not isinstance(value, (list, tuple)):
        return []
    # Whitespace is not an observation; an overlong id is dropped,
    # never truncated into a colliding / self-referencing alias.
    # Scan past an invalid prefix (bounded) so a real id after 512
    # junk entries is not truncated into "no evidence", and dedupe
    # so one observation cannot count repeatedly.
    out = []
    seen = set()
    for v in value[:10000]:
        if isinstance(v, str) and v.strip():
            # Secret-shaped ids hash: identity/dedupe preserved,
            # raw secret never stored or repr'd.
            # Overlong ids hash like secret-shaped ones:
            # dropping them erased ancestry/evidence and let
            # a long self-id slip past the cycle check.
            try:
                from friday.secrets_text import redact
                clean = v if len(v) <= 512 and redact(v) == v \
                    else "id-sha256:" + hashlib.sha256(
                        v.encode(
                            "utf-8", "surrogatepass")
                    ).hexdigest()[:32]
            except Exception:  # noqa: BLE001
                clean = "id-sha256:" + hashlib.sha256(
                    v.encode(
                        "utf-8", "surrogatepass")
                ).hexdigest()[:32]
            if clean in seen:
                continue
            seen.add(clean)
            out.append(clean)
            if len(out) >= limit:
                break
    return out


class VerificationStatus(str, Enum):
    """Whether a belief has been independently confirmed."""

    UNVERIFIED = "unverified"
    VERIFIED = "verified"
    CONTRADICTED = "contradicted"


class RefreshPolicy(str, Enum):
    """The strategy for refreshing a stale belief."""

    ON_READ = "on_read"
    ON_STALE = "on_stale"
    PERIODIC = "periodic"
    NEVER = "never"


# Maximum number of parent belief IDs retained in a derivation chain.
MAX_DERIVATION_CHAIN = 20


@dataclass
class BeliefProvenance:
    """The origin and derivation record for a single belief."""

    supporting_observations: List[str] = field(default_factory=list)
    contradicting_observations: List[str] = field(default_factory=list)
    derivation_chain: List[str] = field(default_factory=list)  # root -> immediate parent
    verification_status: VerificationStatus = VerificationStatus.UNVERIFIED

    def __post_init__(self) -> None:
        self.supporting_observations = _clean_ids(
            self.supporting_observations)
        self.contradicting_observations = _clean_ids(
            self.contradicting_observations)
        self.derivation_chain = _clean_ids(
            self.derivation_chain, MAX_DERIVATION_CHAIN)
        if not isinstance(self.verification_status, VerificationStatus):
            self.verification_status = VerificationStatus.UNVERIFIED
        if self.verification_status is VerificationStatus.VERIFIED:
            # Verified is evidence-backed: it needs supporting
            # observations that are not themselves contradicted.
            support = set(self.supporting_observations) - set(
                self.contradicting_observations)
            if not support:
                self.verification_status = (
                    VerificationStatus.CONTRADICTED
                    if self.contradicting_observations
                    else VerificationStatus.UNVERIFIED)


def derive_verification_status(
    supporting: List[str],
    contradicting: List[str],
    current: VerificationStatus,
) -> VerificationStatus:
    """Resolve a belief's verification status from its observation evidence.

    Reality outranks belief: contradiction with no corroboration is the strongest
    signal, so it takes precedence. When at least one supporting observation exists,
    a previously ``UNVERIFIED`` belief is promoted to ``VERIFIED`` — but we never
    silently downgrade an already ``VERIFIED`` belief here, nor override a caller's
    explicit ``CONTRADICTED`` state unless the evidence rule below re-derives it.

    Rules:
    - ``CONTRADICTED`` iff ``contradicting`` is non-empty AND ``supporting`` is empty
      (Req 3.6): a belief challenged with zero corroboration is contradicted.
    - Promote ``UNVERIFIED`` -> ``VERIFIED`` when a supporting observation exists
      (Req 3.3): independent support confirms the belief.
    - Otherwise preserve ``current`` unchanged.

    Pure and total: no side effects, never raises.
    """
    # A bare string is not an evidence list ("support" != observations).
    # An overlong id is hashed by _clean_ids to preserve
    # identity for cycle checks, but a >512-char blob is not
    # a real observation id and must not promote a belief to
    # VERIFIED (or contradict it) on its own.
    def _evidence_ids(value):
        if not isinstance(value, (list, tuple)):
            return []
        return _clean_ids([
            v for v in value
            if isinstance(v, str) and len(v) <= 512])
    supporting_ids = _evidence_ids(supporting)
    contradicting_ids = _evidence_ids(contradicting)
    if not isinstance(current, VerificationStatus):
        current = VerificationStatus.UNVERIFIED
    # Evidence that contradicts itself cannot verify: only
    # uncontradicted support counts (aligns BeliefProvenance).
    uncontradicted = [v for v in supporting_ids
                      if v not in set(contradicting_ids)]
    if contradicting_ids and not uncontradicted:
        return VerificationStatus.CONTRADICTED
    if uncontradicted and current is VerificationStatus.UNVERIFIED:
        return VerificationStatus.VERIFIED
    return current


def build_derivation_chain(
    parent_chains_and_ids: List[Tuple[List[str], str]],
    own_id: str,
) -> List[str]:
    """Merge parent ancestor paths into a single ordered, acyclic derivation chain.

    The evidence graph is a DAG (Req 3.7): a belief can be derived from several
    parents, each carrying its own root->parent ancestor path. We flatten those
    paths — each parent's chain followed by the parent's own id — into one sequence
    that preserves root-to-immediate-parent order, then enforce the DAG invariants:

    - De-duplicate while preserving first-seen order. A repeated id is an existing
      ancestor; re-adding it would create a cycle, so the first occurrence wins.
    - Drop any occurrence of ``own_id`` (Req 3.7): a belief may never appear in its
      own ancestry (no self-reference).
    - Truncate to at most ``MAX_DERIVATION_CHAIN`` entries (Req 3.1, 3.8), keeping the
      immediate-parent-ward (tail) entries. The nearest ancestors are the most
      relevant for explanation, so when the bound is exceeded we discard the oldest
      roots rather than the recent parents, still preserving order.

    Pure and total: never raises, even on adversarial input (self-referencing ids,
    duplicate chains, or oversized ancestries).
    """
    ordered: List[str] = []
    seen = set()
    if not isinstance(parent_chains_and_ids, (list, tuple)):
        return []
    if not isinstance(own_id, str):
        own_id = ""
    elif own_id.strip():
        cleaned_own = _clean_ids([own_id], 1)
        own_id = cleaned_own[0] if cleaned_own else own_id
    for entry in parent_chains_and_ids[:1000]:
        if not isinstance(entry, (list, tuple)) or len(entry) != 2:
            continue
        chain, parent_id = entry
        ids = _clean_ids(chain, 1000)
        if isinstance(parent_id, str) and parent_id.strip():
            ids.extend(_clean_ids([parent_id], 1))
        for belief_id in ids:
            if belief_id == own_id:
                # No self-reference: a belief cannot be its own ancestor.
                continue
            if belief_id in seen:
                # Already present; skipping avoids a cycle / duplicate.
                continue
            seen.add(belief_id)
            ordered.append(belief_id)
    # Keep the immediate-parent-ward tail when over the bound.
    if len(ordered) > MAX_DERIVATION_CHAIN:
        ordered = ordered[-MAX_DERIVATION_CHAIN:]
    return ordered
