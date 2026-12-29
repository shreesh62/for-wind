"""M4-Gaps unit tests — concrete examples and edge cases.

Plain example-based tests for the M4 subsystems (Safety & Permission,
Cognitive State), complementing the
universal Hypothesis properties in ``test_m4_properties.py``.

All tests run under FRIDAY_DRY_RUN=1 — no real credential store or I/O.
"""

import os

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

from friday.safety.permission import (
    Decision,
    PermissionLevel,
    PermissionManager,
    PermissionRequest,
    TrustZone,
)
from friday.cognition.state import (
    CognitiveMode,
    CognitiveStateManager,
    ThinkingDepth,
)


# ======================================================================
# PermissionManager — permission matrix
# ======================================================================
def _request(level, trust_zone, *, reversible=True, confidence=1.0):
    return PermissionRequest(
        action="act",
        level=level,
        trust_zone=trust_zone,
        reversible=reversible,
        confidence=confidence,
    )


def test_observation_interaction_trusted_verified_allow():
    manager = PermissionManager()
    for level in (PermissionLevel.OBSERVATION, PermissionLevel.INTERACTION):
        for zone in (TrustZone.TRUSTED, TrustZone.VERIFIED):
            verdict = manager.evaluate(_request(level, zone))
            assert verdict.decision == Decision.ALLOW


def test_modification_notifies_in_trusted_zone():
    manager = PermissionManager()
    verdict = manager.evaluate(_request(PermissionLevel.MODIFICATION, TrustZone.TRUSTED))
    assert verdict.decision == Decision.NOTIFY


def test_hostile_zone_escalates_modification_to_deny():
    manager = PermissionManager()
    verdict = manager.evaluate(_request(PermissionLevel.MODIFICATION, TrustZone.HOSTILE))
    assert verdict.decision == Decision.DENY


def test_hostile_zone_escalates_interaction_to_confirm():
    manager = PermissionManager()
    verdict = manager.evaluate(_request(PermissionLevel.INTERACTION, TrustZone.HOSTILE))
    assert verdict.decision == Decision.CONFIRM


def test_untrusted_zone_escalates_interaction_to_confirm():
    manager = PermissionManager()
    verdict = manager.evaluate(_request(PermissionLevel.INTERACTION, TrustZone.UNTRUSTED))
    assert verdict.decision == Decision.CONFIRM


def test_kernel_level_is_denied():
    manager = PermissionManager()
    verdict = manager.evaluate(_request(PermissionLevel.KERNEL, TrustZone.TRUSTED))
    assert verdict.decision == Decision.DENY


def test_financial_level_requires_confirmation():
    manager = PermissionManager()
    verdict = manager.evaluate(_request(PermissionLevel.FINANCIAL, TrustZone.TRUSTED))
    assert verdict.decision == Decision.CONFIRM
















# ======================================================================
# CognitiveStateManager — transitions + snapshot copy
# ======================================================================
def test_enter_mode():
    manager = CognitiveStateManager()
    assert manager.snapshot().mode == CognitiveMode.IDLE
    manager.enter_mode(CognitiveMode.EXECUTION)
    assert manager.snapshot().mode == CognitiveMode.EXECUTION


def test_set_focus():
    manager = CognitiveStateManager()
    manager.set_focus("goal-1", attention=0.5)
    snap = manager.snapshot()
    assert snap.focus == "goal-1"
    assert snap.active_goal == "goal-1"
    assert snap.attention == 0.5


def test_set_focus_clamps_attention():
    manager = CognitiveStateManager()
    manager.set_focus("g", attention=5.0)
    assert manager.snapshot().attention == 1.0


def test_set_thinking_depth():
    manager = CognitiveStateManager()
    manager.set_thinking_depth(ThinkingDepth.DEEP)
    assert manager.snapshot().thinking_depth == ThinkingDepth.DEEP


def test_set_interruptible():
    manager = CognitiveStateManager()
    manager.set_interruptible(False)
    assert manager.snapshot().interruptible is False


def test_snapshot_returns_copy():
    manager = CognitiveStateManager()
    snap = manager.snapshot()
    snap.mode = CognitiveMode.CONVERSATION
    snap.focus = "mutated"
    # Mutating the snapshot does not affect internal state.
    fresh = manager.snapshot()
    assert fresh.mode == CognitiveMode.IDLE
    assert fresh.focus is None


def test_consume_and_reset_budget():
    manager = CognitiveStateManager()
    remaining = manager.consume_budget(0.3)
    assert abs(remaining - 0.7) < 1e-9
    manager.consume_budget(1.0)  # over-consume clamps to 0
    assert manager.snapshot().reasoning_budget == 0.0
    manager.reset_budget()
    assert manager.snapshot().reasoning_budget == 1.0
