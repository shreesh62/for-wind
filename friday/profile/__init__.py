"""Profile core (slice 1): generic engine + user-owned profile.

One coherent JARVIS on the surface; underneath, exactly as much
machinery as measurably helps -- broad toggles, standing approvals,
a credential broker the brain cannot read, and a fast path for
everyday commands.
"""

from friday.profile.autonomy import ProfileDecision, ProfileGate
from friday.profile.credentials import (
    CredentialBroker,
    CredentialHandle,
    InMemoryBackend,
    KeyringBackend,
)
from friday.profile.fastpath import FastPathRouter, FastResult
from friday.profile.model import (
    PRESETS,
    TOGGLES,
    AutonomyLevel,
    Profile,
    StandingRule,
)
from friday.profile.registry import (
    REMOVED_SETTINGS,
    SettingSpec,
    SettingsRegistry,
    core_registry,
    migrate_settings,
)
from friday.profile.store import ProfileStore

__all__ = [
    "PRESETS", "TOGGLES", "AutonomyLevel", "Profile", "StandingRule",
    "ProfileStore", 
    "SettingSpec", "SettingsRegistry", "core_registry",
    "REMOVED_SETTINGS", "migrate_settings",
    "ProfileGate", "ProfileDecision",
    "CredentialBroker", "CredentialHandle", "InMemoryBackend",
    "KeyringBackend", "FastPathRouter", "FastResult",
]
