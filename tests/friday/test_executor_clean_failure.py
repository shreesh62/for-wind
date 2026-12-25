"""Unresolved targets fail cleanly; the executor never guesses.

The chapter exploration engine (environments.unknown) was never
wired into production and was retired in the quarantine cleanup.
What must survive is the safety property it was guarding: when the
resolver cannot resolve a target, click/type report a clean
failure instead of a blind action. Unknown-app handling in
production is the human operator's perception/planning loop.
"""
from __future__ import annotations

from friday.actions.result import ActionResult
from friday.executor import ExecutionContext, GoalExecutor


def _unresolved(monkeypatch):
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    from friday.actions import primitives as P

    async def _fake(target, ws, **kwargs):
        return ActionResult.failed(
            action="click", target="x",
            error="No adapter can handle target",
            error_category="target_not_found")

    monkeypatch.setattr(P, "get_resolver", lambda: object())
    monkeypatch.setattr(P, "click", _fake)
    monkeypatch.setattr(P, "type_text", _fake)


def test_click_target_not_found_reports_clean_failure(monkeypatch):
    _unresolved(monkeypatch)
    out = GoalExecutor()._execute_click(
        "Nonexistent", ExecutionContext(goal="g"))
    assert out == "Click failed: No adapter can handle target"


def test_type_target_not_found_reports_clean_failure(monkeypatch):
    _unresolved(monkeypatch)
    out = GoalExecutor()._execute_type(
        "hello", ExecutionContext(goal="g"))
    assert out == "Type failed: No adapter can handle target"


def test_executor_has_no_exploration_hook():
    # Retired hook must not silently return: no constructor
    # parameter, no method, nothing to half-wire.
    import inspect
    params = inspect.signature(GoalExecutor.__init__).parameters
    assert "exploration_engine" not in params
    assert "environment_provider" not in params
    assert not hasattr(GoalExecutor, "_explore_on_low_confidence")
