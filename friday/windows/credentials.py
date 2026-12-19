"""Credential Manager surface: keyring -> Windows Credential
Manager/DPAPI, through the existing broker. The brain holds
opaque handles; values inject at action time, never logged.
"""

from __future__ import annotations

from friday.profile.credentials import CredentialBroker, KeyringBackend
from friday.profile.model import Profile


def windows_credential_broker(profile: Profile) -> CredentialBroker:
    """Broker backed by Windows Credential Manager via keyring."""
    return CredentialBroker(profile, backend=KeyringBackend(
        namespace="jarvis"))


__all__ = ["windows_credential_broker", "CredentialBroker",
           "KeyringBackend"]
