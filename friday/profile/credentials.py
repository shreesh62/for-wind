"""Credential broker: JARVIS uses your logins; the brain never sees them.

You enter a login once in JARVIS secure settings. It is stored in the
OS keychain (Windows Credential Manager via keyring/DPAPI). The
LLM-facing layer only ever holds an opaque handle. At action time the
broker injects the secret directly into the sink (e.g. the login field)
-- the value never passes through prompts, memory, logs or the profile.
Audit events record *that* a credential was used, never its value.

Governance is by broad toggle: if the relevant capability (browser,
email, ...) is switched off in the profile, injection is refused.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Protocol

from friday.profile.model import Profile


class CredentialBackend(Protocol):
    def set(self, service: str, username: str, secret: str) -> None: ...
    def get(self, service: str, username: str) -> Optional[str]: ...
    def delete(self, service: str, username: str) -> bool: ...


class CredentialBackendUnavailable(RuntimeError):
    """OS keychain unavailable (e.g. keyring package missing).

    Callers must surface this as a clean setup state (503), never a
    bare 500, and never fall back to plaintext storage."""


class InMemoryBackend:
    """Test/dev backend. Never use for real credentials."""

    def __init__(self) -> None:
        self._data: Dict[tuple, str] = {}

    def set(self, service: str, username: str, secret: str) -> None:
        self._data[(service, username)] = secret

    def get(self, service: str, username: str) -> Optional[str]:
        return self._data.get((service, username))

    def delete(self, service: str, username: str) -> bool:
        return self._data.pop((service, username), None) is not None


class KeyringBackend:
    """OS keychain backend (Windows Credential Manager / DPAPI on
    Windows). keyring is imported lazily so the core stays stdlib-only
    and tests never touch a real keychain."""

    def __init__(self, namespace: str = "jarvis") -> None:
        self._namespace = namespace

    def _keyring(self) -> Any:
        try:
            import keyring  # optional, only when actually used
        except ImportError as exc:
            raise CredentialBackendUnavailable(
                "OS keychain unavailable: install the 'keyring' "
                "package (Windows Credential Manager backend) to "
                "save keys; keys are never stored in plaintext"
            ) from exc
        return keyring

    def _service(self, service: str) -> str:
        return f"{self._namespace}:{service}"

    def set(self, service: str, username: str, secret: str) -> None:
        self._keyring().set_password(self._service(service), username, secret)

    def get(self, service: str, username: str) -> Optional[str]:
        return self._keyring().get_password(self._service(service), username)

    def delete(self, service: str, username: str) -> bool:
        kr = self._keyring()  # unavailable must not look like deleted
        try:
            kr.delete_password(self._service(service), username)
            return True
        except Exception:
            return False


@dataclass(frozen=True)
class CredentialHandle:
    """What the brain may see: which login, never the secret itself."""

    id: str
    service: str
    username: str
    origin: str = ""      # bound site origin/host, if known

    def to_dict(self) -> Dict[str, str]:
        return {"id": self.id, "service": self.service,
                "username": self.username, "origin": self.origin}


@dataclass
class AuditEvent:
    action: str            # store | inject | delete | refused
    service: str
    username: str
    toggle: str = ""
    at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> Dict[str, str]:
        return {"action": self.action, "service": self.service,
                "username": self.username, "toggle": self.toggle,
                "at": self.at}


class CredentialBroker:
    def __init__(self, profile: Profile,
                 backend: Optional[CredentialBackend] = None) -> None:
        self._profile = profile
        self._backend: CredentialBackend = backend or KeyringBackend()
        self._handles: Dict[str, CredentialHandle] = {}
        self.audit: List[AuditEvent] = []
        self._index_path = None

    def attach_index(self, path) -> None:
        """Persist handle metadata (never values) so CRUD survives
        restart; secrets stay in the keychain backend."""
        import json
        from pathlib import Path
        self._index_path = Path(path)
        if self._index_path.is_file():
            try:
                for item in json.loads(self._index_path.read_text(
                        encoding="utf-8")):
                    handle = CredentialHandle(
                        item["id"], item["service"], item["username"],
                        item.get("origin", ""))
                    self._handles[handle.id] = handle
            except Exception:
                pass

    def _save_index(self) -> None:
        if self._index_path is None:
            return
        import json
        self._index_path.parent.mkdir(parents=True, exist_ok=True)
        self._index_path.write_text(json.dumps(
            [h.to_dict() for h in self._handles.values()]),
            encoding="utf-8")

    def store(self, service: str, username: str, secret: str,
              origin: str = "") -> CredentialHandle:
        if not secret:
            raise ValueError("secret must not be empty")
        self._backend.set(service, username, secret)
        for existing in self._handles.values():
            if existing.service == service and \
                    existing.username == username:
                return existing  # one handle per login
        handle = CredentialHandle(uuid.uuid4().hex[:12], service,
                                  username, origin or service)
        self._handles[handle.id] = handle
        self._save_index()
        self.audit.append(AuditEvent("store", service, username))
        del self.audit[:-500]
        return handle

    def handle_for(self, service: str, username: str) -> CredentialHandle:
        """Re-attach to an existing keychain entry without reading it."""
        handle = CredentialHandle(uuid.uuid4().hex[:12], service, username)
        self._handles[handle.id] = handle
        return handle

    def inject(self, handle: CredentialHandle, *, toggle: str,
               sink: Callable[[str], None], approved: bool = False,
               origin: str = "") -> bool:
        """Deliver the secret straight to the sink (login field) if the
        broad toggle allows it. Returns False and audits a refusal if
        the capability is off or the credential is missing. The value
        is never returned to the caller."""
        from friday.profile.model import AutonomyLevel
        if not self._profile.is_enabled(toggle) or (
                self._profile.level(toggle) == AutonomyLevel.ASK
                and not approved):
            self.audit.append(AuditEvent("refused", handle.service,
                                         handle.username, toggle))
            return False
        if origin and handle.origin:
            from urllib.parse import urlparse
            want = urlparse(handle.origin).hostname or handle.origin
            got = urlparse(origin).hostname or origin
            if want.lower() != got.lower() and \
                    not got.lower().endswith("." + want.lower()):
                self.audit.append(AuditEvent(
                    "refused", handle.service, handle.username, toggle))
                return False
        secret = self._backend.get(handle.service, handle.username)
        if secret is None:
            self.audit.append(AuditEvent("refused", handle.service,
                                         handle.username, toggle))
            return False
        sink(secret)
        self.audit.append(AuditEvent("inject", handle.service,
                                     handle.username, toggle))
        return True

    def handles(self) -> List[CredentialHandle]:
        """Opaque handles only -- safe to show in UI/API. Never values."""
        return list(self._handles.values())

    def delete(self, handle: CredentialHandle) -> bool:
        shared = any(h.id != handle.id and h.service == handle.service
                     and h.username == handle.username
                     for h in self._handles.values())
        ok = True if shared else self._backend.delete(
            handle.service, handle.username)
        self._handles.pop(handle.id, None)
        self._save_index()
        self.audit.append(AuditEvent("delete", handle.service,
                                     handle.username))
        return ok
