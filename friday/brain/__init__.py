"""Brain (slice 4): planner, scheduler, memory, agents.

Fast path and learned routines first, model only for novel goals,
privacy-routed with a free-tier quota ledger. Scheduled/proactive
work through the same operator and toggles. One SQLite memory the
user owns. Multi-agent roles with checkpoint/resume; GUI hands
serialised, research parallel. One coherent JARVIS on the surface."""

# Lazy re-exports (speed round): importing a submodule of this
# package must not drag in every sibling (some pull heavy
# stacks -- cv2/pyautogui via planner, the whole panel via
# api, surfaces/voice/motor lanes).  Names resolve on first
# attribute access (PEP 562) and are then cached in globals,
# so `from friday.brain import X` behaves exactly as before,
# just later.  Submodule attributes resolve the same way.

import importlib as _importlib

_LAZY = {
    "AgentRuntime": "friday.brain.agents",
    "CheckpointStore": "friday.brain.agents",
    "ProfileMemory": "friday.brain.memory",
    "GoalPlanner": "friday.brain.planner",
    "Plan": "friday.brain.planner",
    "infer_toggle": "friday.brain.planner",
    "BrainSlotError": "friday.brain.providers",
    "PrivacyClass": "friday.brain.providers",
    "PrivacyRouter": "friday.brain.providers",
    "ProviderSlot": "friday.brain.providers",
    "QuotaExceeded": "friday.brain.providers",
    "QuotaLedger": "friday.brain.providers",
    "classify_privacy": "friday.brain.providers",
    "slots_from_profile": "friday.brain.providers",
    "Job": "friday.brain.scheduler",
    "Scheduler": "friday.brain.scheduler",
}
_SUBMODULES = {"agents", "memory", "planner", "providers", "scheduler"}

__all__ = [
    "AgentRuntime", "CheckpointStore", "ProfileMemory", "GoalPlanner",
    "Plan", "infer_toggle", "BrainSlotError", "PrivacyClass",
    "PrivacyRouter", "ProviderSlot", "QuotaExceeded", "QuotaLedger",
    "classify_privacy", "slots_from_profile", "Job", "Scheduler",
]


def __getattr__(name):
    module_name = _LAZY.get(name)
    if module_name is not None:
        value = getattr(_importlib.import_module(module_name), name)
        globals()[name] = value
        return value
    if name in _SUBMODULES:
        return _importlib.import_module("friday.brain." + name)
    raise AttributeError(
        f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(__all__) | _SUBMODULES)
