"""The operator ``run`` contract, enforced at call sites.

The production operator is ``HumanOperator.run(goal, toggle,
steps, *, lane, replan, task_id, agent, preapproved)``.
``preapproved=True`` is the exact-approval path: the user just
confirmed this exact action, so the hard floor (send / post /
delete / account / payment) must not park it for a second,
duplicate approval -- and the operator must know the approval
was given, so it can apply the floor's remaining rules (kill
switch, payment toggle) correctly.

Duck-typed operators (tests, future lanes) may not implement
the whole contract. Calling one with an unexpected keyword
crashes the caller; silently dropping ``preapproved=True``
would run a confirmed commit action through an operator that
never heard about the approval -- ungated, with no hard floor
at all. So :func:`run_operator` inspects the signature first:

- supported keywords are passed through unchanged;
- ``preapproved=False`` may be dropped (it is the gated
  default every operator already applies);
- ``task_id`` may be dropped (progress bookkeeping only);
- anything else unsupported -- above all ``preapproved=True``
  and ``lane`` (foreground/background is a safety property) --
  raises :class:`OperatorContractError` *before* the operator
  is called, so nothing runs ungated and nothing crashes.
"""

from __future__ import annotations

import functools
import inspect
from typing import Any

# Keywords that are safe to omit when an operator does not
# accept them. preapproved is handled separately: only the
# False (gated-default) form may be dropped.
_DROPPABLE = frozenset({"task_id"})


class OperatorContractError(RuntimeError):
    """The operator cannot honour a required run() keyword.

    Raised before the operator is invoked: the goal did not
    run at all, so callers can honestly report nothing was
    sent / done.
    """

    def __init__(self, keyword: str, operator: Any) -> None:
        self.keyword = keyword
        self.operator = operator
        super().__init__(
            f"operator {type(operator).__name__} does not "
            f"accept run(..., {keyword}=...); refusing to run "
            "without it rather than dropping a safety-relevant "
            "argument")


def _supported_keywords(run: Any):
    """(named, accepts_kwargs, bound_keywords) for a run callable.

    ``bound_keywords`` covers functools.partial wrappers that
    already bound a keyword: re-passing the same value is a
    no-op, a different value cannot be honoured.
    """
    bound = {}
    target = run
    layers = []
    while isinstance(target, functools.partial):
        if target.args:
            # Bound positionals shift goal/toggle/steps into the
            # wrong parameters (or crash the caller): the exact
            # goal the user approved would not be what runs.
            bound["__bound_positional__"] = True
        layers.append(target.keywords or {})
        target = target.func
    # Outermost binding wins at call time; apply inner first.
    for keywords in reversed(layers):
        bound.update(keywords)
    try:
        params = inspect.signature(target).parameters
    except (TypeError, ValueError):
        # Uninspectable callable (some builtins): fail closed
        # for required keywords instead of guessing.
        return frozenset(), False, bound
    named = frozenset(
        name for name, param in params.items()
        if param.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD,
                          inspect.Parameter.KEYWORD_ONLY))
    accepts_kwargs = any(
        param.kind == inspect.Parameter.VAR_KEYWORD
        for param in params.values())
    return named, accepts_kwargs, bound


def supports_preapproved(operator: Any) -> bool:
    """True when operator.run can receive preapproved=... ."""
    run = getattr(operator, "run", None)
    if not callable(run):
        return False
    named, accepts_kwargs, bound = _supported_keywords(run)
    if bound.get("__bound_positional__"):
        return False
    if "preapproved" in bound:
        # A bound non-bool (1 == True) is not an exact approval,
        # and a bound False cannot be overridden through here.
        return bound["preapproved"] is True
    return "preapproved" in named or accepts_kwargs


def run_operator(operator: Any, goal: str, toggle: str,
                 steps: Any = None, **kwargs: Any) -> Any:
    """Call operator.run honouring the contract above."""
    run = getattr(operator, "run", None)
    if not callable(run):
        raise OperatorContractError("run", operator)
    if not isinstance(goal, str) or not goal.strip() \
            or len(goal) > 20000 \
            or not isinstance(toggle, str) or not toggle.strip() \
            or len(toggle) > 128 \
            or (steps is not None
                and (not isinstance(steps, (list, tuple))
                     or len(steps) > 1000)):
        raise OperatorContractError("goal/toggle/steps", operator)
    named, accepts_kwargs, bound = _supported_keywords(run)
    if bound.get("__bound_positional__"):
        raise OperatorContractError("goal", operator)
    if "preapproved" in bound and (
            not isinstance(bound["preapproved"], bool)
            or (bound["preapproved"] is True
                and kwargs.get("preapproved") is not True)):
        # A pre-bound approval (functools.partial) must not leak
        # into a call that never carried the exact approval; a
        # bound non-bool (1/"yes") is truthy to the operator
        # even when the caller omits preapproved entirely.
        raise OperatorContractError("preapproved", operator)
    _known_bound = {"goal", "toggle", "steps", "lane",
                    "preapproved", "agent", "task_id", "replan"}
    for _bound_name in bound:
        if _bound_name not in _known_bound:
            # A pre-bound unknown keyword (payment=True and
            # friends) would leak into a call that never
            # carried it: refuse rather than guess its effect.
            raise OperatorContractError(_bound_name, operator)
    for _identity in ("goal", "toggle", "steps"):
        if _identity in bound:
            # Bound positionals-by-keyword collide with the
            # positional goal/toggle/steps run_operator passes:
            # crash, or the bound (unapproved) goal runs.
            raise OperatorContractError(_identity, operator)
    for _identity in ("agent", "task_id", "replan"):
        if _identity in bound and (
                _identity not in kwargs
                or type(bound[_identity])
                is not type(kwargs[_identity])
                or bound[_identity] != kwargs[_identity]):
            # A pre-bound agent/task/replan identity must not
            # leak into a call that named a different (or no)
            # identity: progress/approval attribution and the
            # repair planner are part of what was approved.
            raise OperatorContractError(_identity, operator)
    if "lane" in bound and kwargs.get("lane") != bound["lane"] \
            and not ("lane" not in kwargs
                     and bound["lane"] == "foreground"):
        # Lane is a safety property: a bound background lane
        # must not leak into a call that asked for the
        # foreground default by omitting it.
        raise OperatorContractError("lane", operator)
    passed = {}
    for keyword, value in kwargs.items():
        if keyword in ("goal", "toggle", "steps"):
            # Already supplied positionally; re-passing would
            # crash the caller with a duplicate-argument error.
            raise OperatorContractError(keyword, operator)
        if keyword == "lane" and value not in (
                "foreground", "background"):
            raise OperatorContractError(keyword, operator)
        if keyword in ("task_id", "agent") and (
                not isinstance(value, str) or len(value) > 200):
            raise OperatorContractError(keyword, operator)
        if keyword == "preapproved" and not isinstance(value, bool):
            # "false"/1 are not an exact approval, in either
            # direction: refuse rather than guess truthiness.
            raise OperatorContractError(keyword, operator)
        if keyword in bound:
            if type(bound[keyword]) is type(value) and \
                    bound[keyword] == value:
                continue  # already bound to the requested value
            raise OperatorContractError(keyword, operator)
        if keyword in named or accepts_kwargs:
            passed[keyword] = value
        elif keyword == "preapproved" and value is False:
            continue  # gated default; dropping changes nothing
        elif keyword in _DROPPABLE:
            continue
        else:
            raise OperatorContractError(keyword, operator)
    return run(goal, toggle, steps, **passed)
