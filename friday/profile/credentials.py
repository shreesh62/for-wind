"""Credential broker: JARVIS uses your logins; the brain never sees them.

You enter a login once in JARVIS secure settings. It is stored in the
OS keychain (Windows Credential Manager via keyring/DPAPI). The
LLM-facing layer only ever holds an opaque handle. At action time the
broker injects the secret directly into the sink (e.g. the login field)
-- the value never passes through prompts, memory, logs or the profile.
Audit events record *that* a credential was used, never its value.

Governance is by broad toggle: if the relevant capability (browser,
email, messaging, ...) is switched off in the profile, injection is
refused. ASK level needs an explicit approval for that injection.

Hardening (sign-in round):
- Handles are scoped to a profile: the keychain entry key includes the
  profile slug, so two profiles on one machine never share a login,
  and a handle minted for another profile is refused here. Legacy
  unscoped entries are still read (migration) but new writes are scoped.
- Origin binding: a password handle bound to an origin is only injected
  on that host or a subdomain of it; an unbound password handle is
  refused when the caller supplies a page origin (fail closed, so a
  phishing lookalike can never receive it). API-key handles (provider
  keys, cloud secret) have no page origin and inject into headers only.
- Wrong-password lockout: recorded auth failures back off
  (1: 30s, 2: 5min, 3+: 30min) and injection is refused while locked,
  so JARVIS can never hammer a login into an account lockout. A
  recorded success clears the counter. The executor additionally never
  retries the same password after a wrong-password page.
- Rotate / presence / find: replace a value write-only, test that a
  value exists without reading it into any caller-visible form, and
  look handles up by service+username label.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Protocol
from urllib.parse import urlparse

from friday.profile.model import Profile, slugify

# Failure count -> seconds injection stays locked after that failure.
LOCKOUT_BACKOFF = {1: 30.0, 2: 300.0}
LOCKOUT_MAX_SECONDS = 1800.0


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


def _host(value: str) -> str:
    value = (value or "").strip().lower()
    if not value:
        return ""
    parsed = urlparse(value if "://" in value else f"//{value}")
    return (parsed.hostname or "").lower()


def origin_matches(bound: str, page_origin: str) -> bool:
    """True only if page host is the bound host or a subdomain of it.
    Suffix lookalikes (evil-google.com, google.com.evil.example) fail."""
    want, got = _host(bound), _host(page_origin)
    if not want or not got:
        return False
    return got == want or got.endswith("." + want)


@dataclass(frozen=True)
class CredentialHandle:
    """What the brain may see: which login, never the secret itself."""

    id: str
    service: str
    username: str
    origin: str = ""      # bound site origin/host, if known
    profile: str = ""     # owning profile slug
    label: str = ""       # human label, e.g. "Gmail (personal)"
    kind: str = "password"  # password | api_key

    def to_dict(self) -> Dict[str, str]:
        return {"id": self.id, "service": self.service,
                "username": self.username, "origin": self.origin,
                "profile": self.profile, "label": self.label,
                "kind": self.kind}


@dataclass
class AuditEvent:
    action: str   # store|rotate|inject|delete|refused|auth_ok|auth_fail
    service: str
    username: str
    toggle: str = ""
    reason: str = ""       # refusal/lockout reason, never a value
    at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> Dict[str, str]:
        return {"action": self.action, "service": self.service,
                "username": self.username, "toggle": self.toggle,
                "reason": self.reason, "at": self.at}


class CredentialBroker:
    def __init__(self, profile: Profile,
                 backend: Optional[CredentialBackend] = None,
                 clock: Callable[[], float] = time.time) -> None:
        self._profile = profile
        self._backend: CredentialBackend = backend or KeyringBackend()
        self._handles: Dict[str, CredentialHandle] = {}
        self.audit: List[AuditEvent] = []
        self._index_path = None
        self._clock = clock
        # handle id -> {"failures": int, "locked_until": float}
        self._attempts: Dict[str, Dict[str, float]] = {}

    # -- profile scoping -------------------------------------------------
    @property
    def profile_slug(self) -> str:
        return slugify(self._profile.user_name or "default")

    def _scoped(self, service: str) -> str:
        return f"profile:{self.profile_slug}:{service}"

    def _backend_get(self, service: str,
                     username: str) -> Optional[str]:
        value = self._backend.get(self._scoped(service), username)
        if value is None:  # legacy unscoped entry (pre-scoping)
            value = self._backend.get(service, username)
        return value

    def _audit(self, action: str, handle: CredentialHandle,
               toggle: str = "", reason: str = "") -> None:
        self.audit.append(AuditEvent(action, handle.service,
                                     handle.username, toggle, reason))
        del self.audit[:-500]

    # -- index (metadata only, never values) -----------------------------
    def attach_index(self, path) -> None:
        """Persist handle metadata (never values) so CRUD survives
        restart; secrets stay in the keychain backend."""
        import json
        from pathlib import Path
        self._index_path = Path(path)
        if self._index_path.is_file():
            try:
                data = json.loads(self._index_path.read_text(
                    encoding="utf-8"))
                items = data.get("handles", data) \
                    if isinstance(data, dict) else data
                for item in items:
                    handle = CredentialHandle(
                        item["id"], item["service"], item["username"],
                        item.get("origin", ""), item.get("profile", ""),
                        item.get("label", ""),
                        item.get("kind", "password"))
                    self._handles[handle.id] = handle
                if isinstance(data, dict):
                    for hid, att in (data.get("attempts") or {}).items():
                        self._attempts[hid] = {
                            "failures": float(att.get("failures", 0)),
                            "locked_until": float(
                                att.get("locked_until", 0))}
            except Exception:
                pass

    def _save_index(self) -> None:
        if self._index_path is None:
            return
        import json
        self._index_path.parent.mkdir(parents=True, exist_ok=True)
        self._index_path.write_text(json.dumps({
            "handles": [h.to_dict() for h in self._handles.values()],
            "attempts": self._attempts}), encoding="utf-8")

    # -- CRUD -------------------------------------------------------------
    def store(self, service: str, username: str, secret: str,
              origin: str = "", label: str = "",
              kind: str = "") -> CredentialHandle:
        if not secret:
            raise ValueError("secret must not be empty")
        if not service.strip() or not username.strip():
            raise ValueError("service and username must not be empty")
        kind = kind or ("api_key" if service.startswith(
            ("provider:", "cloud-")) else "password")
        existing = self.find(service, username)
        self._backend.set(self._scoped(service), username, secret)
        if existing is not None:
            handle = CredentialHandle(
                existing.id, service, username,
                origin or existing.origin, self.profile_slug,
                label or existing.label, kind)
            self._handles[handle.id] = handle
            self._save_index()
            self._audit("rotate", handle)
            return handle
        handle = CredentialHandle(uuid.uuid4().hex[:12], service,
                                  username, origin, self.profile_slug,
                                  label, kind)
        self._handles[handle.id] = handle
        self._save_index()
        self._audit("store", handle)
        return handle

    def rotate(self, handle: CredentialHandle,
               new_secret: str) -> CredentialHandle:
        """Replace the value write-only; also clears any lockout, since
        the owner just supplied a fresh password."""
        if not new_secret:
            raise ValueError("secret must not be empty")
        self._backend.set(self._scoped(handle.service),
                          handle.username, new_secret)
        self._attempts.pop(handle.id, None)
        self._handles[handle.id] = handle
        self._save_index()
        self._audit("rotate", handle)
        return handle

    def handle_for(self, service: str, username: str) -> CredentialHandle:
        """Re-attach to an existing keychain entry without reading it.
        Reuses the known handle for that login instead of minting a
        duplicate each call."""
        existing = self.find(service, username)
        if existing is not None:
            return existing
        kind = "api_key" if service.startswith(
            ("provider:", "cloud-")) else "password"
        handle = CredentialHandle(uuid.uuid4().hex[:12], service,
                                  username, "", self.profile_slug,
                                  "", kind)
        self._handles[handle.id] = handle
        return handle

    def find(self, service: str,
             username: str = "") -> Optional[CredentialHandle]:
        for handle in self._handles.values():
            if handle.service == service and (
                    not username or handle.username == username):
                return handle
        return None

    def get_handle(self, handle_id: str) -> Optional[CredentialHandle]:
        return self._handles.get(handle_id)

    def bind_origin(self, handle: CredentialHandle,
                    origin: str) -> CredentialHandle:
        """Bind a handle to its service origin (first sign-in / panel
        save). Refuses to silently rebind to a different host."""
        if handle.origin and not origin_matches(handle.origin, origin) \
                and not origin_matches(origin, handle.origin):
            raise ValueError(
                f"handle already bound to {_host(handle.origin)}")
        bound = CredentialHandle(handle.id, handle.service,
                                 handle.username, origin,
                                 handle.profile or self.profile_slug,
                                 handle.label, handle.kind)
        self._handles[bound.id] = bound
        self._save_index()
        return bound

    def presence(self, handle: CredentialHandle) -> bool:
        """Test-presence: does a value exist? Never returns it."""
        try:
            return self._backend_get(handle.service,
                                     handle.username) is not None
        except CredentialBackendUnavailable:
            raise
        except Exception:
            return False

    def handles(self) -> List[CredentialHandle]:
        """Opaque handles only -- safe to show in UI/API. Never values."""
        return list(self._handles.values())

    def delete(self, handle: CredentialHandle) -> bool:
        shared = any(h.id != handle.id and h.service == handle.service
                     and h.username == handle.username
                     for h in self._handles.values())
        if shared:
            ok = True
        else:
            ok = self._backend.delete(self._scoped(handle.service),
                                      handle.username)
            legacy = self._backend.delete(handle.service,
                                          handle.username)
            ok = bool(ok or legacy)
        self._handles.pop(handle.id, None)
        self._attempts.pop(handle.id, None)
        self._save_index()
        self._audit("delete", handle)
        return ok

    # -- lockout ----------------------------------------------------------
    def locked_seconds(self, handle: CredentialHandle) -> float:
        att = self._attempts.get(handle.id) or {}
        return max(0.0, att.get("locked_until", 0.0) - self._clock())

    def record_auth_result(self, handle: CredentialHandle,
                           success: bool) -> dict:
        """Executor reports the page outcome. Failure backs off and
        locks injection; success clears the counter."""
        if success:
            self._attempts.pop(handle.id, None)
            self._save_index()
            self._audit("auth_ok", handle)
            return {"failures": 0, "locked_seconds": 0.0}
        att = self._attempts.setdefault(
            handle.id, {"failures": 0.0, "locked_until": 0.0})
        att["failures"] += 1
        backoff = LOCKOUT_BACKOFF.get(int(att["failures"]),
                                      LOCKOUT_MAX_SECONDS)
        att["locked_until"] = self._clock() + backoff
        self._save_index()
        self._audit("auth_fail", handle,
                    reason=f"failure {int(att['failures'])}; "
                           f"locked {int(backoff)}s")
        return {"failures": int(att["failures"]),
                "locked_seconds": backoff}

    # -- injection ----------------------------------------------------------
    def inject(self, handle: CredentialHandle, *, toggle: str,
               sink: Callable[[str], None], approved: bool = False,
               origin: str = "") -> bool:
        """Deliver the secret straight to the sink (login field/header)
        if the broad toggle allows it. Returns False and audits a
        refusal (with reason, never a value) otherwise. The value is
        never returned to the caller."""
        from friday.profile.model import AutonomyLevel

        def refuse(reason: str) -> bool:
            self._audit("refused", handle, toggle, reason)
            return False

        if handle.profile and handle.profile != self.profile_slug:
            return refuse("handle belongs to another profile")
        try:
            enabled = self._profile.is_enabled(toggle)
            level = self._profile.level(toggle)
        except KeyError:
            return refuse(f"unknown toggle {toggle!r}")
        if not enabled:
            return refuse(f"toggle {toggle} is off")
        if level == AutonomyLevel.ASK and not approved:
            return refuse(f"toggle {toggle} needs approval")
        if self.locked_seconds(handle) > 0:
            return refuse("locked after failed sign-in attempts; "
                          f"retry in {int(self.locked_seconds(handle))}s "
                          "or rotate the password in settings")
        if origin:
            if handle.origin:
                if not origin_matches(handle.origin, origin):
                    return refuse(
                        f"origin mismatch: credential bound to "
                        f"{_host(handle.origin)}, page is {_host(origin)}")
            elif handle.kind == "password":
                return refuse("password credential has no bound origin; "
                              "refusing to inject into a web page")
        secret = self._backend_get(handle.service, handle.username)
        if secret is None:
            return refuse("no value in keychain for this handle")
        sink(secret)
        self._audit("inject", handle, toggle)
        return True
