"""Audit fixes11 integration holdouts: no fabricated execution/pass.

Unknown capability, VERIFY_RESULT with no evidence, and the bridge
automation fallback previously reported work/checks that never ran.
"""
from __future__ import annotations

import os

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

from friday.executor import ExecutionContext, GoalExecutor
from friday.safety.action_gate import ActionGate
from friday.tools.registry import ToolCapability


def _step(capability, target="t", description="a step"):
    class _S:
        pass

    s = _S()
    s.capability = capability
    s.target = target
    s.description = description
    s.can_skip = False
    return s


def _executor():
    return GoalExecutor(
        permission_gate=ActionGate(approval_fn=lambda p: True))


def test_unknown_capability_not_executed():
    out = _executor()._execute_step(
        _step(ToolCapability.SCROLL, description="scroll down"),
        ExecutionContext(goal="g"))
    assert out.startswith("Not executed:")
    assert "scroll" in out


def test_verify_result_no_evidence_never_passes():
    out = _executor()._execute_step(
        _step(ToolCapability.VERIFY_RESULT, "report done"),
        ExecutionContext(goal="g"))
    assert "passed" not in out
    assert "no evidence yet" in out
    assert "not verified" in out


def test_verify_result_reports_real_evidence_counts():
    ctx = ExecutionContext(goal="g")
    ctx.evidence.add_gathered_info("real page text", source="https://x")
    ctx.withheld.append("WITHHELD something")
    out = _executor()._execute_step(
        _step(ToolCapability.VERIFY_RESULT, "report done"), ctx)
    assert "1 real evidence artifact(s)" in out
    assert "gathered_info" in out
    assert "1 withheld" in out
    assert "passed" not in out


def test_bridge_fallback_not_executed_and_screenshot_typed():
    from friday.bridge import FridayBridge

    bridge = FridayBridge.__new__(FridayBridge)
    out = bridge._dispatch_to_automation("frobnicate the widget", None)
    assert out.startswith("Not executed:")

    class _Boom:
        def take_screenshot(self):
            raise RuntimeError("")  # empty str(exc) must keep type

    out = bridge._dispatch_to_automation("take a screenshot", _Boom())
    assert out.startswith("Screenshot failed/unknown:")
    assert "RuntimeError" in out
