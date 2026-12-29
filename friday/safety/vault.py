"""Ch 35 — SecretVault: secrets referenced by key name, never echoed to logs.

The SecretVault replaces plaintext ``.env`` secret access (Constitution
Article IX / Ch 35.6). Secrets are stored and retrieved by key *name*; their
*values* never appear in ``repr``/``str`` output nor in :meth:`SecretVault.keys`,
so credentials cannot leak into logs or source (Property 4). A ``set`` then
``get`` round-trips the identical value, and ``delete`` removes it (Property 5).

Backends, chosen once at construction:

* Under ``FRIDAY_DRY_RUN=1`` (read from the environment at init time) the vault
  uses an **in-memory** store only. It touches no real OS credential store and
  no file, so the existing test suite stays green with zero side effects
  (Requirement 2.4).
* Otherwise it prefers the optional ``keyring`` library (Windows Credential
  Manager and friends). The import is guarded by try/except so a machine without
  ``keyring`` never hard-fails (Requirement 2.5).
* If ``keyring`` is unavailable, it fails closed to an **in-memory-only**
  store for the session.  Secrets are never written to a file with a
  reversible home-grown cipher: a known-key XOR file is plaintext to
  anyone who can read it.  Persistence requires the OS keychain.

Import boundary (Ch 52): this module imports only standard-library modules and,
optionally and guarded, ``keyring``. It MUST NOT import
memory/competence/learning/resources/identity/cognition modules. It contains no
hardcoded application/site names or URLs (Axiom 15).
"""

from __future__ import annotations

import itertools
import logging
import os
import threading
from pathlib import Path
from typing import Dict, List, Optional


_MAX_ENTRIES = 512
_MAX_KEY_CHARS = 200
_MAX_VALUE_CHARS = 100_000


def _clean_key(key):
    """Normalised key name or None. Whitespace is stripped so
    " key " and "key" are one identity, and control/bidi
    characters (log/terminal spoofing in key listings) refuse."""
    if not isinstance(key, str) or len(key) > _MAX_KEY_CHARS:
        return None
    cleaned = key.strip()
    # Key names are identifiers (env-style): a homoglyph spelling
    # is a different slot that renders as the reviewed key, and
    # punctuation spellings ("password=...") would echo a
    # secret-shaped name into keys() listings.
    if not cleaned or not cleaned.isascii() or not (
            cleaned[0].isalnum() or cleaned[0] == "_") or any(
            not (c.isalnum() or c in "_.-") for c in cleaned):
        return None
    return cleaned


_NO_VALUE = object()


def _validate_key_value(key, value=_NO_VALUE) -> str:
    cleaned = _clean_key(key)
    if cleaned is None:
        raise ValueError("secret key name must be a short non-empty string")
    if value is not _NO_VALUE and (not isinstance(value, str)
                              or not value.strip()
                              or len(value) > _MAX_VALUE_CHARS
                              or "\x00" in value
                              or any(0xD800 <= ord(c) <= 0xDFFF
                                     for c in value)):
        raise ValueError("secret value must be a bounded string")
    return cleaned


def _is_dry_run() -> bool:
    """True under a dry-run spelling (read at call time).

    Every affirmative spelling counts: "true"/"yes"/"on" or a
    BOM/zero-width padded "1" that read as not-dry-run would
    touch the real OS keychain in a run the operator believed
    was hermetic."""
    # Both spellings count: the rest of the system honours
    # JARVIS_DRY_RUN, and a vault that only read FRIDAY_DRY_RUN
    # would touch the real keychain in a run the operator
    # believed was hermetic.
    for name in ("FRIDAY_DRY_RUN", "JARVIS_DRY_RUN"):
        raw = os.environ.get(name) or ""
        if not isinstance(raw, str):
            continue
        cleaned = "".join(
            c for c in raw
            if c not in "\ufeff\u200b\u200c\u200d\u2060")
        if cleaned.strip().lower() in ("1", "true", "yes", "on"):
            return True
    return False


class SecretVault:
    """Ch 35.6 — secrets referenced by key name, never returned to logs."""

    def __init__(self, *, service: str = "friday", fallback_path: str = None) -> None:
        # Service names are identifiers: a homoglyph spelling is
        # a different keychain slot rendering as the reviewed
        # service, and a secret-shaped name must not be stored.
        if not isinstance(service, str) \
                or _clean_key(service.strip()) is None \
                or len(service.strip()) > 100:
            service = "friday"
        service = service.strip()
        self._service = service
        self._store: Dict[str, str] = {}
        # Key NAMES set through this instance (never values),
        # so keys()/repr stay truthful on the keyring backend,
        # which cannot enumerate its own entries.
        self._names = set()
        self._keyring = None
        self._fallback_path: Optional[Path] = None
        self.last_error: str = ""
        # key -> True only when verified in OS keychain;
        # session-only copies are explicitly False.
        self._persisted: Dict[str, bool] = {}
        # Serialises set/get/delete/has/keys/persisted: a
        # delete racing a set could verify the keychain
        # absent, then pop the new secret's name/session
        # copy, leaving a live credential keys() hid.
        self._lock = threading.RLock()

        if _is_dry_run():
            # Dry-run: in-memory only. Touch no real credential store and no file.
            self._backend = "memory"
            return

        # Prefer a real OS credential store when the optional dependency exists.
        try:
            import keyring  # type: ignore

            # A trivial probe keeps us from selecting a backend with no usable
            # keyring implementation configured on the host.
            # keyring's fail backend reports priority 0 and
            # raises on every set: selecting it would lose
            # secrets while looking persistent.
            backend = keyring.get_keyring()
            priority = getattr(backend, "priority", None)
            if isinstance(priority, bool) or not isinstance(
                    priority, (int, float)) or priority != priority \
                    or priority in (float("inf"), float("-inf")) \
                    or priority <= 0:
                raise RuntimeError("keyring fail backend")
            self._keyring = keyring
            self._backend = "keyring"
            return
        except Exception as exc:  # noqa: BLE001
            # ImportError or any keyring initialisation failure
            # falls through to session-only without raising
            # (Requirement 2.5), with the type recorded.
            self._keyring = None
            self.last_error = (f"keychain unavailable: "
                               f"{type(exc).__name__}")

        # Fail closed: no OS keychain = session memory only.
        # fallback_path is accepted for API compatibility and
        # deliberately never written.
        self._backend = "memory"
        self._fallback_path = None
        self._store = {}
        logging.getLogger(__name__).warning(
            "no OS keychain available: secrets are session-only "
            "and will not persist across restarts")
        # fallback_path is never written; a malformed one (wrong
        # type, NUL, absurd length) must not crash construction
        # or probe arbitrary paths.
        legacy = None
        if isinstance(fallback_path, str) and fallback_path \
                and len(fallback_path) <= 4096 \
                and "\x00" not in fallback_path:
            legacy = Path(fallback_path)
        elif not fallback_path:
            legacy = Path.home() / ".config" / service / "vault.enc"
        try:
            legacy_exists = legacy is not None and legacy.exists()
        except OSError:
            legacy_exists = False
        if legacy_exists:
            logging.getLogger(__name__).warning(
                "legacy weak-cipher vault file exists at %s; it "
                "is no longer read -- delete it and rotate any "
                "secrets it held", legacy)

    # ---- public API ---------------------------------------------------------

    def _keyring_live(self) -> bool:
        """Keychain may be touched only outside dry-run, judged
        at call time: dry-run toggled on after construction
        must still never read a real secret into the dry run,
        write one, or delete one."""
        return getattr(self, "_backend", None) == "keyring" \
            and not _is_dry_run()

    def _vault_lock(self):
        lock = getattr(self, "_lock", None)
        if lock is None:
            lock = self._lock = threading.RLock()
        return lock

    def set(self, key: str, value: str) -> bool:
        with self._vault_lock():
            return self._set_locked(key, value)

    def _set_locked(self, key: str, value: str) -> bool:
        """Store ``value`` under ``key``; True iff verified in
        the OS keychain. Session-only fallback returns False
        and is recorded in ``persisted(key)`` -- a caller must
        never be told a secret persisted when it did not.
        The value is never logged."""
        key = _validate_key_value(key, value)
        if not isinstance(getattr(self, "_names", None),
                          (set, frozenset)):
            self._names = set()
        if not isinstance(getattr(self, "_store", None), dict):
            self._store = {}
        if not isinstance(getattr(self, "_persisted", None), dict):
            self._persisted = {}
        if key not in self._names and key not in self._store \
                and len(self._names | set(self._store)) >= _MAX_ENTRIES:
            raise ValueError("secret vault entry cap reached")
        if self._keyring_live():
            try:
                self._keyring.set_password(
                    self._service, key, value)
                if self._keyring.get_password(
                        self._service, key) != value:
                    raise RuntimeError("keychain readback mismatch")
                self._names.add(key)
                self._persisted[key] = True
                self._store.pop(key, None)
                return True
            except Exception as exc:  # noqa: BLE001
                # Backend refused (locked keychain, no session
                # bus, silent no-op): keep the secret for this
                # session rather than losing it, but say so.
                self.last_error = ("keychain store failed: "
                                   f"{type(exc).__name__}")
                logging.getLogger(__name__).warning(
                    "keychain refused a secret (%s); keeping it "
                    "session-only", type(exc).__name__)
        self._store[key] = value
        self._names.add(key)
        self._persisted[key] = False
        return False

    def persisted(self, key: str) -> Optional[bool]:
        with self._vault_lock():
            return self._persisted_locked(key)

    def _persisted_locked(self, key: str) -> Optional[bool]:
        """True verified keychain, False session-only, None
        unknown/not set through this instance."""
        cleaned = _clean_key(key)
        if not cleaned:
            return None
        recorded = getattr(self, "_persisted", None)
        if isinstance(recorded, dict) and cleaned in recorded \
                and recorded[cleaned] is not True \
                and recorded[cleaned] is not False:
            # Mutated verdict ("false"/1) is unknown in every
            # backend, dry-run included: never a claim.
            return None
        if _is_dry_run():
            # A corrupt persisted marker ("false"/1) is unknown
            # in dry-run too, never a session-only verdict.
            markers = getattr(self, "_persisted", None)
            if isinstance(markers, dict) \
                    and cleaned in markers \
                    and markers[cleaned] is not True \
                    and markers[cleaned] is not False:
                return None
            store = getattr(self, "_store", None)
            return False if isinstance(store, dict) \
                and cleaned in store else None
        if not isinstance(
                getattr(self, "_persisted", None), dict):
            return None
        value = self._persisted.get(cleaned)
        # Only a real bool is a persistence verdict; a mutated
        # "false"/1 is unknown, never a truthy/falsy claim.
        return value if value is True or value is False else None

    def get(self, key: str) -> Optional[str]:
        with self._vault_lock():
            return self._get_locked(key)

    def _get_locked(self, key: str) -> Optional[str]:
        """Return the secret for ``key``, or ``None``. Never logs the value."""
        key = _clean_key(key)
        if key is None:
            return None
        store = self._store if isinstance(
            getattr(self, "_store", None), dict) else {}
        if key in store:
            value = store[key]
            if not isinstance(value, str) or not value.strip() \
                    or len(value) > _MAX_VALUE_CHARS \
                    or "\x00" in value or any(
                        0xD800 <= ord(c) <= 0xDFFF for c in value):
                self.last_error = "session secret malformed"
                return None
            return value
        if self._keyring_live():
            try:
                value = self._keyring.get_password(self._service, key)
                if value is not None and (not isinstance(value, str)
                                          or not value.strip()
                                          or len(value) > _MAX_VALUE_CHARS
                                          or "\x00" in value
                                          or any(0xD800 <= ord(c)
                                                 <= 0xDFFF
                                                 for c in value)):
                    self.last_error = "keychain returned malformed secret"
                    return None
                return value
            except Exception as exc:  # noqa: BLE001
                # Unknown is not absent: record the type so a
                # locked keychain does not read as "no secret".
                self.last_error = ("keychain read failed: "
                                   f"{type(exc).__name__}")
                logging.getLogger(__name__).warning(
                    "%s", self.last_error)
                return None
        return None

    def has(self, key: str) -> bool:
        with self._vault_lock():
            return self._has_locked(key)

    def _has_locked(self, key: str) -> bool:
        """True when a secret is stored under ``key``."""
        key = _clean_key(key)
        if key is None:
            return False
        if isinstance(getattr(self, "_store", None), dict) \
                and key in self._store:
            return self.get(key) is not None
        if self._keyring_live():
            return self.get(key) is not None
        return False

    def delete(self, key: str) -> None:
        with self._vault_lock():
            return self._delete_locked(key)

    def _delete_locked(self, key: str) -> None:
        """Remove the secret stored under ``key`` (no-op if absent).

        Keyring delete errors are only swallowed when the entry
        is verified absent afterwards (the usual absent-key
        error). A delete that leaves the secret live raises, so
        no caller believes a credential is gone when it is not,
        and the name/session copy are kept so keys() stays
        truthful. The value itself is never in the error."""
        key = _validate_key_value(key)
        if self._keyring_live():
            delete_error = ""
            try:
                self._keyring.delete_password(self._service, key)
            except Exception as exc:  # noqa: BLE001
                delete_error = type(exc).__name__
            try:
                still = self._keyring.get_password(
                    self._service, key)
            except Exception as exc:
                raise RuntimeError(
                    "could not verify deletion of secret "
                    "from the OS keychain") from exc
            if still is not None:
                raise RuntimeError(
                    "secret is still present in the OS "
                    "keychain after delete"
                    + (f" ({delete_error})" if delete_error
                       else ""))
        if isinstance(getattr(self, "_store", None), dict):
            self._store.pop(key, None)
        names = getattr(self, "_names", None)
        if isinstance(names, (set, frozenset)):
            # A frozenset name set (mutated) must still lose
            # the deleted name, or keys() keeps listing a
            # credential that was just deleted.
            self._names = {n for n in names if n != key}
        persisted = getattr(self, "_persisted", None)
        if isinstance(persisted, dict):
            persisted.pop(key, None)

    def keys(self) -> List[str]:
        with self._vault_lock():
            return self._keys_locked()

    def _keys_locked(self) -> List[str]:
        """Return known key NAMES only — never values (Property 4)."""
        # The keyring backend cannot enumerate its entries, so
        # report the names set through this instance (names
        # only, never values, nothing beyond this service).
        names = self._names if isinstance(
            self._names, (set, frozenset, list, tuple)) else ()
        store = self._store if isinstance(self._store, dict) else {}
        # Re-validate at read: a mutated name set must not echo
        # a secret-shaped string into a key listing.
        clean = {_clean_key(n) for n in
                 itertools.islice(names, 4096)}
        clean |= {_clean_key(k) for k in
                  itertools.islice(store, 4096)}
        return sorted(n for n in clean if n)[:_MAX_ENTRIES]

    # ---- no-leak representations -------------------------------------------

    def __repr__(self) -> str:
        """Show only the backend name and key COUNT — never any value (Property 4)."""
        count = len(self.keys())
        backend = self._backend if self._backend in (
            "memory", "keyring") else "unknown"
        if backend == "keyring" and _is_dry_run():
            backend = "memory"
        return f"SecretVault(backend={backend!r}, keys={count})"

    __str__ = __repr__
