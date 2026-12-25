"""Ch 20 — Cognitive Kernel. Pure infrastructure: clock, scheduler,
checkpoints, and the singleton kernel authority.

Lazy re-exports (speed28, PEP 562 as in friday.planner):
importing a submodule must not drag in every sibling.
Names resolve on first attribute access and are cached.
"""
import importlib as _importlib

_LAZY = {
    "CognitiveClock": "friday.kernel.clock",
    "CognitiveScheduler": "friday.kernel.scheduler",
    "CheckpointManager": "friday.kernel.checkpoint",
    "CognitiveKernel": "friday.kernel.kernel",
}
_SUBMODULES = {"checkpoint", "clock", "execution", "kernel",
               "memory_sink", "reactive_loop", "scheduler"}

__all__ = [
    "CognitiveClock",
    "CognitiveScheduler",
    "CheckpointManager",
    "CognitiveKernel",
]


def __getattr__(name):
    module_name = _LAZY.get(name)
    if module_name is not None:
        value = getattr(
            _importlib.import_module(module_name), name)
        globals()[name] = value
        return value
    if name in _SUBMODULES:
        return _importlib.import_module(
            "friday.kernel." + name)
    raise AttributeError(
        f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(__all__) | _SUBMODULES)
