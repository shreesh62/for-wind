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

Hardening:
- Handles are scoped to a profile: the keychain entry key includes the
  profile slug plus a hash of the exact profile name (so slug-colliding
  names like "Alice User" / "alice-user" never share a key), and every
  broker operation (inject, rotate, delete, presence, bind, lockout)
  verifies the handle is registered to this profile. A handle object
  minted for another profile -- or fabricated -- is refused everywhere.
  Pre-scoping legacy entries are claimed (moved + deleted) on first
  successful injection by their owning profile, never shared.
- Origin binding: a password handle is bound to an origin *set*
  (whitespace-separated, e.g. Gmail = mail.google.com +
  accounts.google.com, where the real password form lives). Injection
  requires a page origin, https (plain http only for loopback fixture
  origins), a matching host (bound host or subdomain), a compatible
  port, and never a punycode host. Unbound password handles and
  password injection without a page origin fail closed. API-key
  handles (provider keys, cloud secret) inject into headers only and
  are refused if a page origin is supplied, so relabelling a password
  as an api_key cannot exempt it from origin binding.
- Bind widening is refused: rebinding to a broader/different host set
  raises unless every new host is in a caller-supplied vetted set
  (the sign-in executor passes the known service's real hosts).
- Wrong-password lockout: recorded auth failures back off
  (1: 30s, 2: 5min, 3+: 30min) and injection is refused while locked.
  The executor records a failure for every submitted-but-not-signed-in
  outcome and never retries the same password. Rotate / re-store with
  a fresh value clears the lockout.
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Protocol, Sequence
from urllib.parse import urlparse

from friday.profile.model import Profile, slugify

LOCKOUT_BACKOFF = {1: 30.0, 2: 300.0}
LOCKOUT_MAX_SECONDS = 1800.0

# Services whose secrets are API keys, never web passwords. Only these
# may carry kind="api_key"; anything else labelled api_key is refused.
API_KEY_SERVICE_PREFIXES = ("provider:", "cloud-")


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


# -- origin parsing / matching ----------------------------------------------
def _is_loopback(host: str) -> bool:
    return host in ("localhost", "127.0.0.1", "::1") or \
        host.endswith(".localhost")


def _is_punycode(host: str) -> bool:
    return any(label.startswith("xn--") for label in host.split("."))


def _split_origins(value: str) -> List[str]:
    return [p for p in re.split(r"[\s,;]+", (value or "").strip()) if p]


def _parse(value: str):
    """(scheme, host, port, has_userinfo) for an origin/URL/host."""
    value = (value or "").strip().lower()
    if not value:
        return "", "", None, False
    parsed = urlparse(value if "://" in value else f"//{value}")
    try:
        port = parsed.port
    except ValueError:
        port = -1  # malformed port: never matches
    return ((parsed.scheme or "").lower(),
            (parsed.hostname or "").lower(), port,
            bool(parsed.username or parsed.password))


def _host(value: str) -> str:
    parts = _split_origins(value)
    return _parse(parts[0])[1] if parts else ""


def origin_hosts(value: str) -> List[str]:
    """Hosts of a bound origin (set), in order, deduped."""
    out: List[str] = []
    for part in _split_origins(value):
        host = _parse(part)[1]
        if host and host not in out:
            out.append(host)
    return out


def validate_origin(value: str) -> str:
    """Normalise one origin to ``https://host`` (http+port only for
    loopback fixtures). Raises ValueError for anything else: plain
    http, non-443 ports, punycode, userinfo, paths, queries."""
    parts = _split_origins(value)
    if len(parts) != 1:
        raise ValueError("origin must be a single https origin")
    raw = parts[0]
    parsed = urlparse(raw if "://" in raw else f"https://{raw}")
    scheme, host, port, userinfo = _parse(raw)
    if "://" not in raw:
        scheme = "https"
    if not host or ("." not in host and not _is_loopback(host)):
        raise ValueError(f"origin host {host!r} is not a real host")
    if _is_punycode(host):
        raise ValueError("punycode origins are refused")
    if userinfo or parsed.path not in ("", "/") or parsed.query \
            or parsed.fragment:
        raise ValueError("origin must not carry userinfo/path/query")
    if _is_loopback(host):
        if scheme not in ("http", "https"):
            raise ValueError("loopback origin must be http(s)")
        return f"{scheme}://{host}" + (f":{port}" if port else "")
    if scheme != "https":
        raise ValueError("origin must use https")
    if port not in (None, 443):
        raise ValueError("origin port must be 443")
    return f"https://{host}"


def validate_origin_set(value: str) -> str:
    """Normalise a whitespace-separated origin set."""
    return " ".join(validate_origin(p) for p in _split_origins(value))


def origin_matches(bound: str, page_origin: str) -> bool:
    """True only if the page is https (http loopback excepted), on the
    bound host or a subdomain of one bound host, on a compatible port,
    and not punycode/userinfo-disguised. Suffix lookalikes, http
    downgrades and non-443 ports fail."""
    scheme, got, got_port, userinfo = _parse(page_origin)
    if not got or userinfo or _is_punycode(got):
        return False
    if scheme == "https":
        pass
    elif scheme == "http" and _is_loopback(got):
        pass
    else:
        return False  # no scheme / http downgrade / other scheme
    for part in _split_origins(bound):
        b_scheme, want, want_port, b_userinfo = _parse(part)
        if not want or b_userinfo or _is_punycode(want):
            continue
        if b_scheme == "http" and not _is_loopback(want):
            continue
        if b_scheme not in ("", "https", "http"):
            continue
        if not (got == want or got.endswith("." + want)):
            continue
        if want_port is not None:
            if (got_port or (443 if scheme == "https" else 80)) \
                    != want_port:
                continue
        elif got_port not in (None, 443) and not _is_loopback(got):
            continue
        elif _is_loopback(got) and want_port is None \
                and got_port not in (None, 80, 443):
            continue
        return True
    return False


@dataclass(frozen=True)
class CredentialHandle:
    """What the brain may see: which login, never the secret itself."""

    id: str
    service: str
    username: str
    origin: str = ""      # bound origin set, if known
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
        self._lock = threading.RLock()
        self._attempts: Dict[str, Dict[str, float]] = {}

    # -- profile scoping -------------------------------------------------
    @property
    def profile_slug(self) -> str:
        return slugify(self._profile.user_name or "default")

    def _scoped_for(self, name: str, service: str) -> str:
        digest = hashlib.sha256(
            (name or "default").encode()).hexdigest()[:10]
        return (f"profile:{slugify(name or 'default')}:"
                f"{digest}:{service}")

    def _scoped(self, service: str) -> str:
        # Slug + hash of the exact name: slug-colliding profiles
        # ("Alice User" vs "alice-user") get different keychain keys.
        return self._scoped_for(self._profile.user_name, service)

    def migrate_profile_name(self, old_name: str,
                             new_name: str) -> int:
        """Move keychain entries when the profile is renamed.

        Scope derives from the profile name, so a rename (fresh
        install: default -> your name) must move values or saved
        keys report no_key after restart. Values move inside the
        broker only; nothing is returned or logged.
        """
        if not old_name or not new_name or old_name == new_name:
            return 0
        moved = 0
        with self._lock:
            for handle in list(self._handles.values()):
                if handle.profile not in (
                        "", slugify(old_name or "default")):
                    continue
                value = self._backend.get(
                    self._scoped_for(old_name, handle.service),
                    handle.username)
                if value is not None:
                    self._backend.set(
                        self._scoped_for(new_name, handle.service),
                        handle.username, value)
                    self._backend.delete(
                        self._scoped_for(old_name, handle.service),
                        handle.username)
                    moved += 1
                self._handles[handle.id] = CredentialHandle(
                    handle.id, handle.service, handle.username,
                    handle.origin, slugify(new_name),
                    handle.label, handle.kind)
            self._save_index()
        return moved

    def _old_scoped(self, service: str) -> str:
        return f"profile:{self.profile_slug}:{service}"

    def _registered(self, handle: CredentialHandle) \
            -> Optional[CredentialHandle]:
        """Registry entry iff it belongs to this profile and the passed
        object matches it. Fabricated/other-profile handles: None."""
        entry = self._handles.get(handle.id)
        if entry is None:
            return None
        if entry.profile not in ("", self.profile_slug):
            return None
        if handle.profile not in ("", self.profile_slug):
            return None
        if (entry.service, entry.username, entry.kind) != \
                (handle.service, handle.username, handle.kind):
            return None
        return entry

    def _require_own(self, handle: CredentialHandle) -> CredentialHandle:
        entry = self._registered(handle)
        if entry is None:
            raise ValueError("handle belongs to another profile")
        return entry

    def _legacy_keys(self, service: str) -> List[str]:
        keys = [self._old_scoped(service), service]
        return [k for k in keys if k != self._scoped(service)]

    def _backend_present(self, service: str, username: str) -> bool:
        if self._backend.get(self._scoped(service), username) is not None:
            return True
        return any(self._backend.get(k, username) is not None
                   for k in self._legacy_keys(service))

    def _resolve_secret(self, handle: CredentialHandle) \
            -> Optional[str]:
        """Scoped value; a pre-scoping legacy value is claimed (moved
        to the scoped key, legacy deleted) on first injection by the
        owning profile so it can never be shared afterwards."""
        value = self._backend.get(self._scoped(handle.service),
                                  handle.username)
        if value is not None:
            return value
        for key in self._legacy_keys(handle.service):
            value = self._backend.get(key, handle.username)
            if value is not None:
                self._backend.set(self._scoped(handle.service),
                                  handle.username, value)
                self._backend.delete(key, handle.username)
                return value
        return None

    def _audit(self, action: str, handle: CredentialHandle,
               toggle: str = "", reason: str = "") -> None:
        self.audit.append(AuditEvent(action, handle.service,
                                     handle.username, toggle, reason))
        del self.audit[:-500]

    # -- index (metadata only, never values) -----------------------------
    def attach_index(self, path) -> None:
        """Persist handle metadata (never values) so CRUD survives
        restart; secrets stay in the keychain. A corrupt index is
        preserved as a .corrupt backup, not silently overwritten."""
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
                try:
                    backup = self._index_path.with_suffix(
                        ".json.corrupt")
                    if not backup.exists():
                        backup.write_bytes(self._index_path.read_bytes())
                except Exception:
                    pass

    def _save_index(self) -> None:
        if self._index_path is None:
            return
        import json
        import os
        self._index_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._index_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({
            "handles": [h.to_dict() for h in self._handles.values()],
            "attempts": self._attempts}), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except Exception:
            pass
        os.replace(tmp, self._index_path)  # atomic

    # -- CRUD -------------------------------------------------------------
    def store(self, service: str, username: str, secret: str,
              origin: str = "", label: str = "",
              kind: str = "") -> CredentialHandle:
        if not secret:
            raise ValueError("secret must not be empty")
        if not service.strip() or not username.strip():
            raise ValueError("service and username must not be empty")
        kind = kind or ("api_key" if service.startswith(
            API_KEY_SERVICE_PREFIXES) else "password")
        if kind not in ("password", "api_key"):
            raise ValueError(f"unknown credential kind {kind!r}")
        if kind == "api_key" and not service.startswith(
                API_KEY_SERVICE_PREFIXES):
            raise ValueError(
                "api_key kind is only for provider/cloud secrets; "
                "web logins are passwords and stay origin-bound")
        if origin:
            origin = validate_origin_set(origin)
        with self._lock:
            existing = self.find(service, username)
            if existing is not None and origin and existing.origin:
                old_hosts = origin_hosts(existing.origin)
                if any(not any(h == o or h.endswith("." + o)
                               for o in old_hosts)
                       for h in origin_hosts(origin)):
                    raise ValueError(
                        "refusing to widen the bound origin on "
                        "re-store; delete and re-add the login")
            self._backend.set(self._scoped(service), username, secret)
            for key in self._legacy_keys(service):
                try:
                    self._backend.delete(key, username)
                except Exception:
                    pass
            if existing is not None:
                handle = CredentialHandle(
                    existing.id, service, username,
                    origin or existing.origin, self.profile_slug,
                    label or existing.label, kind)
                self._handles[handle.id] = handle
                self._attempts.pop(handle.id, None)  # fresh value
                self._save_index()
                self._audit("rotate", handle)
                return handle
            handle = CredentialHandle(uuid.uuid4().hex[:12], service,
                                      username, origin,
                                      self.profile_slug, label, kind)
            self._handles[handle.id] = handle
            self._save_index()
            self._audit("store", handle)
            return handle

    def rotate(self, handle: CredentialHandle,
               new_secret: str) -> CredentialHandle:
        """Replace the value write-only; clears lockout (fresh value)."""
        if not new_secret:
            raise ValueError("secret must not be empty")
        with self._lock:
            entry = self._require_own(handle)
            self._backend.set(self._scoped(entry.service),
                              entry.username, new_secret)
            for key in self._legacy_keys(entry.service):
                try:
                    self._backend.delete(key, entry.username)
                except Exception:
                    pass
            self._attempts.pop(entry.id, None)
            rotated = CredentialHandle(
                entry.id, entry.service, entry.username, entry.origin,
                self.profile_slug, entry.label, entry.kind)
            self._handles[entry.id] = rotated
            self._save_index()
            self._audit("rotate", rotated)
            return rotated

    def handle_for(self, service: str, username: str) -> CredentialHandle:
        """Re-attach to an existing keychain entry without reading it.
        Only internal api_key services; password logins use store()
        so no phantom password handles appear."""
        existing = self.find(service, username)
        if existing is not None:
            return existing
        if not service.startswith(API_KEY_SERVICE_PREFIXES):
            raise ValueError(
                "handle_for is only for provider/cloud api_key "
                "services; save web logins via store()")
        handle = CredentialHandle(uuid.uuid4().hex[:12], service,
                                  username, "", self.profile_slug,
                                  "", "api_key")
        self._handles[handle.id] = handle
        self._save_index()
        return handle

    def find(self, service: str,
             username: str = "") -> Optional[CredentialHandle]:
        for handle in self._handles.values():
            if handle.profile not in ("", self.profile_slug):
                continue
            if handle.service == service and (
                    not username or handle.username == username):
                return handle
        return None

    def reattach_if_present(
            self, service: str,
            username: str) -> Optional[CredentialHandle]:
        """Re-attach an api_key handle from the keychain itself.

        The metadata index can be missing/corrupt after a restart
        or reinstall while the OS-keychain value survives; a saved
        provider key must not report no_key in that case (PC
        restart class). Presence only: the value is never read
        into a return value. No value -> no phantom handle.
        Other profiles' scoped entries are invisible here.
        """
        existing = self.find(service, username)
        if existing is not None:
            return existing if self.presence(existing) else None
        if not service.startswith(API_KEY_SERVICE_PREFIXES):
            return None
        # Scoped entry only: a legacy unscoped value must not be
        # claimed by whichever profile happens to boot first.
        if self._backend.get(self._scoped(service),
                             username) is None:
            return None
        return self.handle_for(service, username)

    def get_handle(self, handle_id: str) -> Optional[CredentialHandle]:
        handle = self._handles.get(handle_id)
        if handle is None or handle.profile not in (
                "", self.profile_slug):
            return None
        return handle

    def bind_origin(self, handle: CredentialHandle, origin: str,
                    vetted_hosts: Sequence[str] = ()) -> CredentialHandle:
        """Bind to an origin set. Widening beyond the current binding
        is refused unless every new host is in ``vetted_hosts``."""
        with self._lock:
            entry = self._require_own(handle)
            normalized = validate_origin_set(origin)
            if entry.origin:
                old_hosts = origin_hosts(entry.origin)
                vetted = {h.lower() for h in vetted_hosts}
                for host in origin_hosts(normalized):
                    if any(host == o or host.endswith("." + o)
                           for o in old_hosts):
                        continue
                    if host in vetted:
                        continue
                    raise ValueError(
                        f"refusing to widen bound origin "
                        f"{', '.join(old_hosts)} to {host}")
            bound = CredentialHandle(entry.id, entry.service,
                                     entry.username, normalized,
                                     self.profile_slug, entry.label,
                                     entry.kind)
            self._handles[bound.id] = bound
            self._save_index()
            return bound

    def presence(self, handle: CredentialHandle) -> bool:
        """Does a value exist? Never returns it. Other-profile or
        unregistered handles answer False."""
        if self._registered(handle) is None:
            return False
        try:
            return self._backend_present(handle.service,
                                         handle.username)
        except CredentialBackendUnavailable:
            raise
        except Exception:
            return False

    def handles(self) -> List[CredentialHandle]:
        """This profile's opaque handles only. Never values."""
        return [h for h in self._handles.values()
                if h.profile in ("", self.profile_slug)]

    def delete(self, handle: CredentialHandle) -> bool:
        with self._lock:
            entry = self._registered(handle)
            if entry is None:
                return False
            shared = any(h.id != entry.id
                         and h.service == entry.service
                         and h.username == entry.username
                         and h.profile in ("", self.profile_slug)
                         for h in self._handles.values())
            if shared:
                ok = True
            else:
                ok = self._backend.delete(
                    self._scoped(entry.service), entry.username)
                for key in self._legacy_keys(entry.service):
                    legacy = self._backend.delete(key, entry.username)
                    ok = bool(ok or legacy)
            self._handles.pop(entry.id, None)
            self._attempts.pop(entry.id, None)
            self._save_index()
            self._audit("delete", entry)
            return ok

    # -- lockout ----------------------------------------------------------
    def locked_seconds(self, handle: CredentialHandle) -> float:
        if self._registered(handle) is None:
            return 0.0
        att = self._attempts.get(handle.id) or {}
        return max(0.0, att.get("locked_until", 0.0) - self._clock())

    def record_auth_result(self, handle: CredentialHandle,
                           success: bool) -> dict:
        """Executor reports the page outcome. Failure backs off and
        locks injection; success clears the counter."""
        with self._lock:
            entry = self._require_own(handle)
            if success:
                self._attempts.pop(entry.id, None)
                self._save_index()
                self._audit("auth_ok", entry)
                return {"failures": 0, "locked_seconds": 0.0}
            att = self._attempts.setdefault(
                entry.id, {"failures": 0.0, "locked_until": 0.0})
            att["failures"] += 1
            backoff = LOCKOUT_BACKOFF.get(int(att["failures"]),
                                          LOCKOUT_MAX_SECONDS)
            att["locked_until"] = self._clock() + backoff
            self._save_index()
            self._audit("auth_fail", entry,
                        reason=f"failure {int(att['failures'])}; "
                               f"locked {int(backoff)}s")
            return {"failures": int(att["failures"]),
                    "locked_seconds": backoff}

    # -- injection ----------------------------------------------------------
    def preflight(self, handle: CredentialHandle, *, toggle: str,
                  approved: bool = False, origin: str = "") -> str:
        """Would inject() deliver? "" if yes, else refusal reason.
        Reads no secret, calls no sink: check injectability *before*
        typing a username anywhere."""
        from friday.profile.model import AutonomyLevel
        entry = self._registered(handle)
        if entry is None:
            return "handle belongs to another profile"
        try:
            enabled = self._profile.is_enabled(toggle)
            level = self._profile.level(toggle)
        except KeyError:
            return f"unknown toggle {toggle!r}"
        if not enabled:
            return f"toggle {toggle} is off"
        if level == AutonomyLevel.ASK and not approved:
            return f"toggle {toggle} needs approval"
        if self.locked_seconds(handle) > 0:
            return ("locked after failed sign-in attempts; "
                    f"retry in {int(self.locked_seconds(handle))}s "
                    "or rotate the password in settings")
        if entry.kind == "api_key":
            if origin:
                return "api_key credentials never inject into a web page"
        else:  # password: page origin mandatory, fail closed
            if not origin:
                return ("password injection requires the page "
                        "origin; refusing without it")
            if not entry.origin:
                return ("password credential has no bound origin; "
                        "refusing to inject into a web page")
            if not origin_matches(entry.origin, origin):
                return (f"origin mismatch: credential bound to "
                        f"{', '.join(origin_hosts(entry.origin))}, "
                        f"page is {_host(origin) or 'unknown'}")
        if not self._backend_present(entry.service, entry.username):
            return "no value in keychain for this handle"
        return ""

    def inject(self, handle: CredentialHandle, *, toggle: str,
               sink: Callable[[str], None], approved: bool = False,
               origin: str = "") -> bool:
        """Deliver the secret straight to the sink if allowed. False +
        audited refusal otherwise; value never returned to caller."""
        with self._lock:
            reason = self.preflight(handle, toggle=toggle,
                                    approved=approved, origin=origin)
            if reason:
                self._audit("refused", handle, toggle, reason)
                return False
            secret = self._resolve_secret(handle)
            if secret is None:
                self._audit("refused", handle, toggle,
                            "no value in keychain for this handle")
                return False
            sink(secret)
            self._audit("inject", handle, toggle)
            return True
