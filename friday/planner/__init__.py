"""Planner layer — goal decomposition and task graph execution.

The planner NEVER directly controls devices. It outputs task plans
that the action layer executes. The planner observes outcomes and
replans when actions fail.

Components:
- GoalParser: NL → structured Goal (intent, target, parameters)
- OperatorPlanner: Goal → operator plan (tool-aware steps)

Cycle: Observe → Plan → Act → Verify → Repair/Replan"""

# Lazy re-exports (speed round): importing a submodule of this
# package must not drag in every sibling (some pull heavy
# stacks -- cv2/pyautogui via planner, the whole panel via
# api, surfaces/voice/motor lanes).  Names resolve on first
# attribute access (PEP 562) and are then cached in globals,
# so `from friday.planner import X` behaves exactly as before,
# just later.  Submodule attributes resolve the same way.

import importlib as _importlib

_LAZY = {
    "Goal": "friday.planner.goal_parser",
    "GoalIntent": "friday.planner.goal_parser",
    "GoalParser": "friday.planner.goal_parser",
    "TaskStatus": "friday.planner.decomposer",
    "OperatorPlanner": "friday.planner.operator_planner",
    "OperatorPlan": "friday.planner.operator_planner",
    "OperatorStep": "friday.planner.operator_planner",
    "RequirementsDiscovery": "friday.planner.requirements",
    "Requirement": "friday.planner.requirements",
    "RequirementSet": "friday.planner.requirements",
}
_SUBMODULES = {"decomposer", "goal_parser", "operator_planner", "requirements"}

__all__ = [
    "Goal", "GoalIntent", "GoalParser", "TaskStatus", "OperatorPlanner",
    "OperatorPlan", "OperatorStep", "RequirementsDiscovery", "Requirement",
    "RequirementSet",
]


def __getattr__(name):
    module_name = _LAZY.get(name)
    if module_name is not None:
        value = getattr(_importlib.import_module(module_name), name)
        globals()[name] = value
        return value
    if name in _SUBMODULES:
        return _importlib.import_module("friday.planner." + name)
    raise AttributeError(
        f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(__all__) | _SUBMODULES)
