"""Ch 35.6 — vault-first credential resolution (retires plaintext .env reads).

Providers previously read API keys directly from ``os.getenv`` (the plaintext
``.env`` anti-pattern, Constitution Article IX / TD-9). This module centralises
credential access behind a :class:`~friday.safety.vault.SecretVault`:

- :func:`resolve_secret` returns a secret by key NAME, preferring the vault and
  falling back to the process environment for backward compatibility. The value
  is never logged.
- :func:`seed_vault_from_env` copies known keys from the environment into the
  vault once at startup so the running process reads them from the vault rather
  than re-reading plaintext ``.env`` on every call.

A module-level default vault is used so providers need no constructor changes.
Under ``FRIDAY_DRY_RUN=1`` the vault is in-memory and empty, so resolution
transparently falls back to the environment and the existing test suite is
unaffected.
"""

from __future__ import annotations

import os
import re
import threading
from typing import Iterable, Optional

from friday.placeholder_keys import is_placeholder_key
from friday.safety.vault import SecretVault

_lock = threading.RLock()
_default_vault: Optional[SecretVault] = None


# Typed diagnostic for vault read/seed failures (never a value).
last_vault_error = ""

def default_vault() -> SecretVault:
    """Return the process-wide default vault, constructing it once on first use."""
    global _default_vault
    with _lock:
        if _default_vault is None:
            _default_vault = SecretVault(service="friday")
        return _default_vault


def set_default_vault(vault: SecretVault) -> None:
    """Override the default vault (primarily for tests / explicit wiring)."""
    global _default_vault
    if vault is None or not callable(getattr(vault, "get", None)):
        raise ValueError("vault with get() is required")
    with _lock:
        _default_vault = vault


_KEY_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")


def _valid_key(key) -> bool:
    # fullmatch: "$" also matches before a trailing newline,
    # so "API_KEY\n" used to pass as a key name.
    return isinstance(key, str) and bool(_KEY_RE.fullmatch(key))


def _clean_value(value) -> str:
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if len(value) > 8192:
        return ""
    # A credential containing whitespace/control characters
    # is not a usable key; it would break (or smuggle into)
    # an auth header downstream.
    import unicodedata as _ud
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F
           or _ud.category(ch) == "Cf" for ch in value):
        return ""
    return "" if is_placeholder_key(value) else value


def resolve_secret(key: str, *, vault: Optional[SecretVault] = None) -> str:
    """Resolve a secret by key name: vault first, then environment fallback.

    Returns an empty string when the key is unknown in both. The value is never
    logged or echoed by this function.
    """
    if not _valid_key(key):
        return ""
    store = vault if vault is not None else default_vault()
    global last_vault_error
    try:
        value = store.get(key)
        last_vault_error = ""
    except Exception as exc:
        # Env fallback may be a stale/rotated secret when the
        # vault is unreadable: keep that distinguishable.
        last_vault_error = type(exc).__name__
        value = None
    cleaned = _clean_value(value)
    if cleaned:
        return cleaned
    # A template placeholder in .env/vault is not a key.
    return _clean_value(os.getenv(key, ""))


def seed_vault_from_env(
    keys: Iterable[str], *, vault: Optional[SecretVault] = None
) -> int:
    """Copy any present environment values for ``keys`` into the vault.

    Returns the number of keys seeded. Missing/empty env values are skipped. This
    lets a process migrate off repeated plaintext ``.env`` reads: after seeding,
    :func:`resolve_secret` returns the vault-held copy. Never logs the values.
    """
    global last_vault_error
    if isinstance(keys, (str, bytes)) or keys is None:
        return 0
    store = vault if vault is not None else default_vault()
    seeded = 0
    seen = set()
    # Bounded iteration: list(keys) drained an unbounded
    # generator whole before the 256 cap ever applied.
    import itertools
    try:
        bounded = itertools.islice(iter(keys), 256)
    except TypeError:
        return 0
    while True:
        try:
            key = next(bounded)
        except StopIteration:
            break
        except Exception as exc:
            last_vault_error = type(exc).__name__
            break
        if not _valid_key(key) or key in seen:
            continue
        seen.add(key)
        env_value = _clean_value(os.getenv(key, ""))
        if not env_value:
            continue
        try:
            has = store.has(key)
            if has is True:
                continue
            if has is not False:
                # Corrupt has() ("false"/1/None) is unknown
                # occupancy: overwriting could destroy the
                # vault-held secret with a stale env copy.
                last_vault_error = "VaultHasCorrupt"
                continue
            store.set(key, env_value)
        except Exception as exc:
            last_vault_error = type(exc).__name__
            continue
        # set() False means session-only (not persisted), not
        # refused: verify by readback before counting, so a
        # no-op set cannot fabricate the migration either.
        try:
            if store.get(key) != env_value:
                last_vault_error = "VaultSetRefused"
                continue
        except Exception as exc:
            last_vault_error = type(exc).__name__
            continue
        seeded += 1
    return seeded
