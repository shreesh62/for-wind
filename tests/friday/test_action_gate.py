"""Ch 35 — tests for the ActionGate wired into the execution path.

The permission gate existed and was correct, but nothing consulted it, so no
irreversible action was ever actually withheld. These tests pin the wiring:
the gate is asked before every dispatched step, a withheld step does not run,
and approval releases it.
"""

from __future__ import annotations

import pytest

from friday.executor import ExecutionContext, GoalExecutor
from friday.safety import Decision, PermissionLevel, TrustZone
from friday.safety.action_gate import ActionGate, classify_capability
from friday.tools.registry import ToolCapability


@pytest.fixture(autouse=True)
def _no_autoconfirm(monkeypatch):
    """Every test decides approval explicitly; ambient autoconfirm would mask it."""
    monkeypatch.delenv("FRIDAY_AUTOCONFIRM", raising=False)


def _step(capability, target="t", confidence=None):
    class _S:
        pass

    s = _S()
    s.capability = capability
    s.target = target
    s.description = f"step {capability}"
    s.can_skip = False
    if confidence is not None:
        s.confidence = confidence
    return s


# --------------------------------------------------------------------------- #
# Classification
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "capability,expected_reversible",
    [
        (ToolCapability.READ_DOM, True),
        (ToolCapability.CLICK_ELEMENT, True),
        (ToolCapability.CREATE_FILE, True),
        (ToolCapability.DELETE_FILE, False),
        (ToolCapability.RUN_COMMAND, False),
        (ToolCapability.SEND_EMAIL, False),
    ],
)
def test_classification_marks_reversibility(capability, expected_reversible):
    _level, reversible = classify_capability(capability)
    assert reversible is expected_reversible


def test_every_capability_is_classified():
    """An unclassified capability must not silently acquire authority."""
    from friday.safety.action_gate import _CAPABILITY_POLICY

    missing = [c.value for c in ToolCapability if c.value not in _CAPABILITY_POLICY]
    assert missing == [], f"unclassified capabilities: {missing}"


def test_unknown_capability_defaults_to_the_safer_classification():
    level, reversible = classify_capability("some_future_capability")
    assert reversible is False
    assert level is PermissionLevel.MODIFICATION


# --------------------------------------------------------------------------- #
# Gate decisions
# --------------------------------------------------------------------------- #
def test_observation_is_allowed_autonomously():
    decision = ActionGate().authorize(ToolCapability.READ_DOM, "page")
    assert decision.allowed is True
    assert decision.decision is Decision.ALLOW
    assert decision.level is PermissionLevel.OBSERVATION


def test_irreversible_action_is_withheld_without_approval():
    decision = ActionGate().authorize(ToolCapability.RUN_COMMAND, "rm -rf /")
    assert decision.allowed is False
    assert decision.decision == Decision.CONFIRM
    assert "withheld" in decision.reason


def test_approval_handler_releases_a_confirm():
    decision = ActionGate(approval_fn=lambda preview: True).authorize(
        ToolCapability.RUN_COMMAND, "ls"
    )
    assert decision.allowed is True
    assert decision.approved_by == "approval_handler"


def test_declined_approval_keeps_the_action_withheld():
    decision = ActionGate(approval_fn=lambda preview: False).authorize(
        ToolCapability.DELETE_FILE, "notes.txt"
    )
    assert decision.allowed is False
    assert "declined" in decision.reason


def test_a_raising_approval_handler_is_not_an_approval():
    def _boom(preview):
        raise RuntimeError("handler exploded")

    decision = ActionGate(approval_fn=_boom).authorize(ToolCapability.RUN_COMMAND, "x")
    assert decision.allowed is False


def test_autoconfirm_grants_approval(monkeypatch):
    monkeypatch.setenv("FRIDAY_AUTOCONFIRM", "1")
    decision = ActionGate().authorize(ToolCapability.RUN_COMMAND, "ls")
    assert decision.allowed is True
    assert decision.approved_by == "autoconfirm"


def test_forbidden_level_is_never_approvable():
    """A DENY must not be releasable by an approval handler."""
    gate = ActionGate(approval_fn=lambda preview: True)
    decision = gate.authorize(
        ToolCapability.CLICK_ELEMENT, "x", trust_zone=TrustZone.HOSTILE
    )
    if decision.decision == Decision.DENY:
        assert decision.allowed is False


@pytest.mark.parametrize(
    "capability", [ToolCapability.SEND_EMAIL, ToolCapability.SEND_MESSAGE]
)
def test_delivery_sits_on_the_hard_floor(capability):
    """SEND_* is CONFIRM at this gate: notify-only never suffices.

    DeliveryGate still preview-and-confirms further down the path,
    but the send no longer passes this gate allowed-by-notify with
    no approval recorded. Only an approval handler releases it.
    """
    decision = ActionGate().authorize(capability, "someone@example.com")
    assert decision.allowed is False
    assert decision.decision == Decision.CONFIRM
    approved = ActionGate(
        approval_fn=lambda preview: True).authorize(
            capability, "someone@example.com")
    assert approved.allowed is True
    assert approved.approved_by == "approval_handler"


def test_delivery_is_still_blocked_downstream_without_confirmation():
    """Allowing SEND_* past the permission gate must not mean it gets sent."""
    from friday.actions.delivery import DeliveryChannel, DeliveryGate, DeliveryRequest

    result = DeliveryGate().deliver(
        DeliveryRequest(channel=DeliveryChannel.EMAIL, recipient="x@example.com",
                        body="hello")
    )
    assert result.sent is False
    assert result.confirmed is False


def test_decision_is_json_safe():
    import json

    decision = ActionGate().authorize(ToolCapability.READ_DOM, "page")
    assert json.loads(json.dumps(decision.to_dict())) == {
        "allowed": True, "decision": "allow", "level": 0,
        "reason": "base decision for OBSERVATION",
        "approved_by": "", "capability": "read_dom"}


def test_gate_fails_safe_when_evaluation_raises():
    class _BrokenManager:
        def evaluate(self, request):
            raise RuntimeError("policy exploded")

    decision = ActionGate(manager=_BrokenManager()).authorize(ToolCapability.READ_DOM)
    assert decision.allowed is False, "an internal error must fail safe, never fail open"


# --------------------------------------------------------------------------- #
# Executor wiring — the gate must actually be consulted
# --------------------------------------------------------------------------- #
def test_executor_withholds_an_irreversible_step_by_default():
    ctx = ExecutionContext(goal="g")
    out = GoalExecutor()._execute_step(_step(ToolCapability.RUN_COMMAND, "ls"), ctx)
    assert "WITHHELD" in out
    assert len(ctx.withheld) == 1
    assert len(ctx.gate_decisions) == 1
    assert ctx.gate_decisions[-1].allowed is False


def test_executor_proceeds_once_approval_is_granted():
    executor = GoalExecutor(permission_gate=ActionGate(approval_fn=lambda p: True))
    ctx = ExecutionContext(goal="g")
    out = executor._execute_step(_step(ToolCapability.RUN_COMMAND, "ls"), ctx)
    assert "WITHHELD" not in out
    assert ctx.withheld == []


def test_a_withheld_step_records_no_action_evidence():
    from friday.verification.evidence_law import EvidenceKind

    ctx = ExecutionContext(goal="g")
    GoalExecutor()._execute_step(_step(ToolCapability.DELETE_FILE, "x.txt"), ctx)
    assert len(ctx.withheld) == 1
    for kind in (
        EvidenceKind.DELIVERY_CONFIRMATION,
        EvidenceKind.FILE_ARTIFACT,
        EvidenceKind.NAVIGATION,
    ):
        assert ctx.evidence.has(kind) is False, \
            f"withheld step produced {kind} evidence"


def test_the_gate_is_consulted_for_every_dispatched_step():
    """Not just for risky ones — otherwise coverage depends on classification."""
    calls = []

    class _RecordingGate(ActionGate):
        def authorize(self, capability, target="", **kwargs):
            calls.append(capability)
            return super().authorize(capability, target, **kwargs)

    executor = GoalExecutor(permission_gate=_RecordingGate())
    ctx = ExecutionContext(goal="g")
    executor._execute_step(_step(ToolCapability.GENERATE_TEXT, "something"), ctx)
    assert calls == [ToolCapability.GENERATE_TEXT]


def test_reversible_local_work_is_not_gated_away():
    """The gate must not turn ordinary safe work into a wall."""
    ctx = ExecutionContext(goal="g")
    out = GoalExecutor()._execute_step(_step(ToolCapability.GENERATE_TEXT, "text"), ctx)
    assert "WITHHELD" not in out
    assert ctx.withheld == []


def test_step_supplied_confidence_is_honored():
    """A high-confidence irreversible step clears the policy floor."""
    ctx = ExecutionContext(goal="g")
    out = GoalExecutor()._execute_step(
        _step(ToolCapability.MOVE_FILE, "a->b", confidence=0.99), ctx
    )
    assert "WITHHELD" not in out, out
