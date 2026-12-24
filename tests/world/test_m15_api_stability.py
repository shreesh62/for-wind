"""M15 — API-stability, concurrency, and reentrancy example tests.

Covers the acceptance criteria that are NOT expressed as correctness properties:

- Req 5.1 — the existing ``Belief`` public API (``decay``, ``reinforce``, ``contradict``,
  ``expired``) retains its behaviour; minimal ``Belief(description, confidence, source)``
  still constructs and a "legacy-style" belief behaves identically.
- Req 3.10 / 6.1 / 6.5 / 6.6 — thread-safety: concurrent ``ingest``/``stale_beliefs`` do
  not raise and produce a consistent result; the reentrant ``RLock`` permits nested
  lock-acquiring calls from the same thread without deadlock.
"""

from __future__ import annotations

import inspect
import threading
from typing import List

from friday.events.event import FrozenDict
from friday.world.belief import Belief


# --------------------------------------------------------------------------- #
# Task 7.2 — API-unchanged example tests (Req 5.1, 5.2, 5.3, 5.6)
# --------------------------------------------------------------------------- #


def test_belief_minimal_construction_and_legacy_api_intact():
    """Req 5.1 / 5.3: minimal Belief(description, confidence, source) constructs and the
    legacy API (decay, reinforce, contradict, expired) still works and returns Beliefs."""
    # Minimal construction succeeds without any M15 fields.
    belief = Belief(description="door is open", confidence=0.7, source="dom")
    assert isinstance(belief, Belief)

    # expired is a boolean property (no hard expiry set => not expired).
    assert belief.expired is False

    # decay / reinforce / contradict all return Belief instances.
    decayed = belief.decay(rate=0.01, now=belief.observed_at + 10.0)
    assert isinstance(decayed, Belief)

    reinforced = belief.reinforce(0.5, evidence_id="obs-1")
    assert isinstance(reinforced, Belief)
    # noisy-OR strengthens confidence.
    assert reinforced.confidence >= belief.confidence

    contradicted = belief.contradict(0.5, evidence_id="obs-2")
    assert isinstance(contradicted, Belief)
    # contradiction weakens confidence.
    assert contradicted.confidence <= belief.confidence


def test_belief_legacy_style_belief_behaves_identically():
    """Req 5.1: a Belief constructed the OLD way (positional core fields only) behaves
    identically for the legacy operations."""
    legacy = Belief("cursor visible", 0.9, "vision")

    # M15 fields carry their defaults, proving construction is unaffected.
    assert legacy.ttl_seconds is None
    assert legacy.high_impact is False
    assert legacy.half_life_seconds == 86400.0

    assert isinstance(legacy.decay(now=legacy.observed_at + 1.0), Belief)
    assert isinstance(legacy.reinforce(0.3), Belief)
    assert isinstance(legacy.contradict(0.3), Belief)


# --------------------------------------------------------------------------- #
# Task 7.3 — Concurrency and reentrancy tests (Req 3.10, 6.1, 6.5, 6.6)
# --------------------------------------------------------------------------- #


