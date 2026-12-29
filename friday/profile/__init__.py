"""Profile core (slice 1): generic engine + user-owned profile.

One coherent JARVIS on the surface; underneath, exactly as much
machinery as measurably helps -- broad toggles, standing approvals,
a credential broker the brain cannot read, and a fast path for
everyday commands."""

# Lazy re-exports (speed round): importing a submodule of this
# package must not drag in every sibling (some pull heavy
# stacks -- cv2/pyautogui via planner, the whole panel via
# api, surfaces/voice/motor lanes).  Names resolve on first
# attribute access (PEP 562) and are then cached in globals,
# so `from friday.profile import X` behaves exactly as before,
# just later.  Submodule attributes resolve the same way.

import importlib as _importlib

_LAZY = {
    "PRESETS": "friday.profile.model",
    "TOGGLES": "friday.profile.model",
    "AutonomyLevel": "friday.profile.model",
    "Profile": "friday.profile.model",
    "StandingRule": "friday.profile.model",
    "ProfileStore": "friday.profile.store",
    "SettingSpec": "friday.profile.registry",
    "SettingsRegistry": "friday.profile.registry",
    "core_registry": "friday.profile.registry",
    "REMOVED_SETTINGS": "friday.profile.registry",
    "migrate_settings": "friday.profile.registry",
    "ProfileGate": "friday.profile.autonomy",
    "ProfileDecision": "friday.profile.autonomy",
    "CredentialBroker": "friday.profile.credentials",
    "CredentialHandle": "friday.profile.credentials",
    "InMemoryBackend": "friday.profile.credentials",
    "KeyringBackend": "friday.profile.credentials",
    "FastPathRouter": "friday.profile.fastpath",
    "FastResult": "friday.profile.fastpath",
}
_SUBMODULES = {"autonomy", "credentials", "fastpath", "model", "registry", "store"}

__all__ = [
    "PRESETS", "TOGGLES", "AutonomyLevel", "Profile", "StandingRule",
    "ProfileStore", "SettingSpec", "SettingsRegistry", "core_registry",
    "REMOVED_SETTINGS", "migrate_settings", "ProfileGate",
    "ProfileDecision", "CredentialBroker", "CredentialHandle",
    "InMemoryBackend", "KeyringBackend", "FastPathRouter", "FastResult",
]


def __getattr__(name):
    module_name = _LAZY.get(name)
    if module_name is not None:
        value = getattr(_importlib.import_module(module_name), name)
        globals()[name] = value
        return value
    if name in _SUBMODULES:
        return _importlib.import_module("friday.profile." + name)
    raise AttributeError(
        f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(__all__) | _SUBMODULES)
