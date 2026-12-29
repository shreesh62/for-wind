"""Background daemon: lock, loops, heartbeat, autostart.

Lazy re-exports (speed28, same PEP 562 pattern as
friday.planner): importing a submodule such as
friday.daemon.logs must not drag in core/supervisor/lock
(~70ms of the ~90ms package import).  Names resolve on
first attribute access and are then cached in globals, so
``from friday.daemon import X`` behaves exactly as before,
just later.
"""
import importlib as _importlib

_LAZY = {
    "JarvisDaemon": "friday.daemon.core",
    "AlreadyRunning": "friday.daemon.lock",
    "SingleInstanceLock": "friday.daemon.lock",
    "LoopSupervisor": "friday.daemon.supervisor",
}
_SUBMODULES = {"autostart", "core", "lock", "logs",
               "supervisor"}

__all__ = ["JarvisDaemon", "AlreadyRunning",
           "SingleInstanceLock", "LoopSupervisor"]


def __getattr__(name):
    module_name = _LAZY.get(name)
    if module_name is not None:
        value = getattr(
            _importlib.import_module(module_name), name)
        globals()[name] = value
        return value
    if name in _SUBMODULES:
        return _importlib.import_module(
            "friday.daemon." + name)
    raise AttributeError(
        f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(__all__) | _SUBMODULES)
