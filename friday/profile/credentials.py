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
import logging
import math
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

log = logging.getLogger(__name__)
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
        except Exception as exc:  # noqa: BLE001
            # Absent-key and locked-keychain both land here;
            # callers verify absence by readback, and the type
            # is logged (service/username only, never a value)
            # so a refused delete is not indistinguishable
            # from a clean one in diagnostics.
            log.warning("keychain delete refused for %r/%r: %s",
                        service, username, type(exc).__name__)
            return False


# -- origin parsing / matching ----------------------------------------------
def _is_loopback(host: str) -> bool:
    return host in ("localhost", "127.0.0.1", "::1") or \
        host.endswith(".localhost")


def _is_punycode(host: str) -> bool:
    return any(label.startswith("xn--") for label in host.split("."))


def _split_origins(value: str) -> List[str]:
    if not isinstance(value, str):
        return []
    return [p for p in re.split(r"[\s,;]+", value.strip()) if p]


def _parse(value: str):
    """(scheme, host, port, has_userinfo) for an origin/URL/host."""
    value = value.strip().lower() if isinstance(value, str) else ""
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


_PUBLIC_SUFFIXES = frozenset({
    "co.uk", "org.uk", "ac.uk", "com.au", "net.au", "co.in",
    "com.br", "co.jp", "github.io", "gitlab.io", "pages.dev",
    "netlify.app", "vercel.app", "herokuapp.com",
    "appspot.com", "firebaseapp.com", "web.app",
})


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
    host = host.rstrip(".")
    if not host or ("." not in host and not _is_loopback(host)):
        raise ValueError("origin host is not a real host")
    if not _is_loopback(host) and (
            len(host) > 253 or any(
                not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",
                                 label)
                for label in host.split("."))):
        raise ValueError("origin host is malformed")
    if _is_punycode(host):
        raise ValueError("punycode origins are refused")
    if host in _PUBLIC_SUFFIXES:
        raise ValueError("origin host is a public suffix, "
                         "not a site")
    if userinfo or parsed.path not in ("", "/") or parsed.query \
            or parsed.fragment:
        raise ValueError("origin must not carry userinfo/path/query")
    if port in (-1, 0):
        raise ValueError("origin port is malformed")
    if _is_loopback(host):
        if scheme not in ("http", "https"):
            raise ValueError("loopback origin must be http(s)")
        shown = f"[{host}]" if ":" in host else host
        return f"{scheme}://{shown}" + (f":{port}" if port else "")
    if scheme != "https":
        raise ValueError("origin must use https")
    if port not in (None, 443):
        raise ValueError("origin port must be 443")
    return f"https://{host}"


def validate_origin_set(value: str) -> str:
    """Normalise a whitespace-separated origin set. Empty is
    refused: binding "" would silently unbind a login."""
    if not isinstance(value, str) or not _split_origins(value):
        raise ValueError("origin must not be empty")
    return " ".join(validate_origin(p) for p in _split_origins(value))


def origin_matches(bound: str, page_origin: str) -> bool:
    """True only if the page is https (http loopback excepted), on
    the bound host exactly (or its www. form), on a compatible
    port, and not punycode/userinfo-disguised. Arbitrary
    subdomains fail: a user-content or compromised subdomain
    must never receive a credential bound to the parent; bind
    the exact login origin (origin sets support several).
    Suffix lookalikes, http downgrades and non-443 ports fail."""
    scheme, got, got_port, userinfo = _parse(page_origin)
    if not got or userinfo or _is_punycode(got) \
            or got_port in (-1, 0):
        return False
    if scheme == "https":
        pass
    elif scheme == "http" and _is_loopback(got):
        pass
    else:
        return False  # no scheme / http downgrade / other scheme
    for part in _split_origins(bound):
        b_scheme, want, want_port, b_userinfo = _parse(part)
        if not want or b_userinfo or _is_punycode(want) \
                or want_port in (-1, 0) or \
                want.rstrip(".") in _PUBLIC_SUFFIXES:
            # A legacy/hand-edited bound of github.io must not
            # match www.github.io (validate_origin refuses it).
            continue
        if b_scheme == "http" and not _is_loopback(want):
            continue
        if b_scheme not in ("", "https", "http"):
            continue
        if got not in (want, "www." + want):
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
        # Re-typed/bounded vs mutation; a secret-shaped
        # label/username never serialises back out.
        from friday.secrets_text import contains_secret

        def _text(value, limit, *, redact=False):
            if not isinstance(value, str):
                return ""
            if redact and contains_secret(value):
                return "[redacted]"
            return value[:limit]
        kind = self.kind if self.kind in (
            "password", "api_key") else "unknown"
        return {"id": _text(self.id, 64),
                "service": _text(self.service, 200, redact=True),
                "username": _text(self.username, 320,
                                  redact=True),
                "origin": _text(self.origin, 1000),
                "profile": _text(self.profile, 128),
                "label": _text(self.label, 200, redact=True),
                "kind": kind}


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
        from friday.secrets_text import contains_secret

        def _text(value, limit=200):
            if not isinstance(value, str):
                return ""
            return "[redacted]" if contains_secret(value) \
                else value[:limit]
        return {"action": _text(self.action, 64),
                "service": _text(self.service),
                "username": _text(self.username, 320),
                "toggle": _text(self.toggle, 64),
                "reason": _text(self.reason, 500),
                "at": _text(self.at, 64)}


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
        self.last_error: str = ""
        # Last index state this instance loaded/persisted:
        # the three-way merge baseline for cross-process
        # saves (prod7-a). None until attach_index.
        self._index_baseline = None
        self._index_sig = None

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
                    self._set_verified(
                        self._scoped_for(new_name, handle.service),
                        handle.username, value)
                    self._purge_key_verified(
                        self._scoped_for(old_name, handle.service),
                        handle.username)
                    moved += 1
                self._handles[handle.id] = CredentialHandle(
                    handle.id, handle.service, handle.username,
                    handle.origin, slugify(new_name),
                    handle.label, handle.kind)
            self._save_index_safe()
        return moved

    def _old_scoped(self, service: str) -> str:
        return f"profile:{self.profile_slug}:{service}"

    def _registered(self, handle: CredentialHandle) \
            -> Optional[CredentialHandle]:
        """Registry entry iff it belongs to this profile and the passed
        object matches it. Fabricated/other-profile handles: None."""
        self._refresh_index()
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

    def _set_verified(self, key: str, username: str,
                      secret: str) -> None:
        """Store and read back; never claim stored on a silent
        backend no-op. On mismatch, purge the partial copy so
        no unverified secret copy is left behind, then raise
        a typed error carrying no value."""
        self._backend.set(key, username, secret)
        try:
            readback = self._backend.get(key, username)
        except Exception as exc:  # noqa: BLE001
            self._purge_key_verified(key, username)
            self.last_error = (f"store verify failed: "
                               f"{type(exc).__name__}")
            raise CredentialBackendUnavailable(
                "credential store could not be verified "
                f"({type(exc).__name__}); nothing was kept"
            ) from exc
        if readback != secret:
            self._purge_key_verified(key, username)
            self.last_error = "store verify failed: readback mismatch"
            raise CredentialBackendUnavailable(
                "credential store did not take (readback "
                "mismatch); nothing was kept")

    def _purge_key_verified(self, key: str, username: str) -> bool:
        """Delete one backend entry and verify it is gone.

        A swallowed delete failure leaves a live secret copy
        behind (legacy/shared scope after rotation, claim or
        profile rename) while every caller reports success.
        Returns True only when the entry is verified absent;
        an unverifiable or still-present entry is logged (key
        name only, never the value) so it is not silent."""
        delete_error = ""
        try:
            self._backend.delete(key, username)
        except Exception as exc:  # noqa: BLE001
            delete_error = type(exc).__name__
        try:
            gone = self._backend.get(key, username) is None
        except Exception as exc:  # noqa: BLE001
            gone = False
            delete_error = delete_error or type(exc).__name__
        if not gone:
            self.last_error = (
                f"credential purge unverified for {key!r} "
                f"({delete_error or 'still present'})")
            log.warning(
                "credential entry %r for %r could not be "
                "deleted (%s); a copy may remain in the keychain",
                key, username, delete_error or "still present")
        return gone

    def _purge_legacy(self, service: str, username: str) -> bool:
        return all([self._purge_key_verified(k, username)
                    for k in self._legacy_keys(service)])

    def _backend_present(self, service: str, username: str) -> bool:
        def usable(value) -> bool:
            return isinstance(value, str) and bool(value)
        if usable(self._backend.get(
                self._scoped(service), username)):
            return True
        return any(usable(self._backend.get(k, username))
                   for k in self._legacy_keys(service))

    def _resolve_secret(self, handle: CredentialHandle) \
            -> Optional[str]:
        """Scoped value; a pre-scoping legacy value is claimed (moved
        to the scoped key, legacy deleted) on first injection by the
        owning profile so it can never be shared afterwards."""
        value = self._backend.get(self._scoped(handle.service),
                                  handle.username)
        if isinstance(value, str) and value:
            return value
        for key in self._legacy_keys(handle.service):
            value = self._backend.get(key, handle.username)
            if isinstance(value, str) and value:
                self._set_verified(self._scoped(handle.service),
                                   handle.username, value)
                # Verified: an un-deleted legacy copy stays
                # shareable by other profiles, defeating the claim.
                self._purge_key_verified(key, handle.username)
                return value
        return None

    def _audit(self, action: str, handle: CredentialHandle,
               toggle: str = "", reason: str = "") -> None:
        def bound(v) -> str:
            return v[:200] if isinstance(v, str) else ""
        self.audit.append(AuditEvent(
            bound(action), bound(handle.service),
            bound(handle.username), bound(toggle), bound(reason)))
        del self.audit[:-500]

    # -- index (metadata only, never values) -----------------------------
    def _parse_index(self, path):
        """Validated (handles, attempts) from an index file.
        Raises on any corruption: loading is all-or-nothing
        and fully validated, so a crafted index must not
        relabel a web password api_key (origin exempt),
        smuggle unbounded/secret-shaped labels, or plant
        NaN/inf lockout state."""
        import json
        from friday.bounded_io import (
            decode_state_text, read_bytes_capped)
        raw = read_bytes_capped(path, 1024 * 1024)

        def _reject_duplicates(pairs):
            obj = {}
            for key, value in pairs:
                if key in obj:
                    raise ValueError(
                        "duplicate JSON key in index")
                obj[key] = value
            return obj
        data = json.loads(
            decode_state_text(raw),
            object_pairs_hook=_reject_duplicates)
        items = data.get("handles", data) \
            if isinstance(data, dict) else data
        if not isinstance(items, list) or len(items) > 512:
            raise ValueError("credential index handles invalid")
        handles: Dict[str, CredentialHandle] = {}
        for item in items:
            if not isinstance(item, dict):
                raise ValueError("credential handle invalid")
            fields = {}
            for name, limit in (("id", 64), ("service", 200),
                                ("username", 320),
                                ("origin", 1000),
                                ("profile", 128),
                                ("label", 200), ("kind", 32)):
                value = item.get(name, "" if name not in (
                    "id", "service", "username") else None)
                if name == "kind" and value in (None, ""):
                    value = "password"
                if not isinstance(value, str) \
                        or len(value) > limit:
                    raise ValueError(
                        "credential handle field invalid")
                fields[name] = value
            if not fields["id"] or not fields["service"] \
                    or not fields["username"]:
                raise ValueError("credential handle invalid")
            if fields["id"] in handles:
                # An exact duplicate row (restore/merge
                # artefact) must not orphan every handle;
                # a conflicting reuse of the id is crafted
                # state and still fails closed (prod21-a).
                existing = handles[fields["id"]]
                if all(getattr(existing, k) == v
                       for k, v in fields.items()):
                    self._index_deduped = getattr(
                        self, "_index_deduped", 0) + 1
                    continue
                raise ValueError("credential handle invalid")
            if fields["kind"] not in ("password", "api_key"):
                raise ValueError("credential kind invalid")
            if fields["kind"] == "api_key" and not fields[
                    "service"].startswith(
                        API_KEY_SERVICE_PREFIXES):
                raise ValueError(
                    "api_key handle for non-provider service")
            if fields["origin"]:
                fields["origin"] = validate_origin_set(
                    fields["origin"])
            from friday.secrets_text import contains_secret
            if contains_secret(fields["label"]) or \
                    contains_secret(fields["username"]):
                raise ValueError(
                    "credential label/username secret-shaped")
            handles[fields["id"]] = CredentialHandle(**fields)
        attempts: Dict[str, Dict[str, float]] = {}
        raw_attempts = data.get("attempts") or {} \
            if isinstance(data, dict) else {}
        if not isinstance(raw_attempts, dict) \
                or len(raw_attempts) > 512:
            raise ValueError("credential attempts invalid")
        for hid, att in raw_attempts.items():
            if not isinstance(hid, str) or len(hid) > 64 \
                    or not isinstance(att, dict):
                raise ValueError("credential attempts invalid")
            failures = att.get("failures", 0)
            locked = att.get("locked_until", 0)
            for value in (failures, locked):
                if isinstance(value, bool) or not isinstance(
                        value, (int, float)):
                    raise ValueError(
                        "credential attempts invalid")
                try:
                    finite = math.isfinite(float(value))
                except OverflowError:
                    finite = False
                if not finite:
                    raise ValueError(
                        "credential attempts invalid")
            if not (0 <= float(failures) <= 1000) or not (
                    0 <= float(locked) <= 4102444800):
                raise ValueError("credential attempts invalid")
            attempts[hid] = {
                "failures": float(failures),
                "locked_until": float(locked)}
        return handles, attempts

    def _index_snapshot(self, handles=None, attempts=None):
        handles = self._handles if handles is None else handles
        attempts = self._attempts if attempts is None else attempts
        return ({hid: h.to_dict() for hid, h in handles.items()},
                {hid: dict(att) for hid, att in attempts.items()})

    def _sig_of(self, path):
        from friday.atomic_io import file_signature
        return file_signature(path)

    def _recover_index_wrong_type(self):
        """Quarantine a folder/FIFO/link standing where
        the index file belongs (prod20-a); dest or None.

        Standalone attach read a wrong-type index as
        absent with no error, store() reported success
        while the index save failed against the blocker,
        and a restart silently lost every handle (secrets
        orphaned in the keychain). A link imported a
        foreign index and then refused every save. The
        blocker is preserved aside, target untouched,
        exactly once under the index lock; the caller
        re-persists its in-memory handles so a mid-run
        swap loses nothing. Raises on genuine failure."""
        from friday.atomic_io import (
            recover_linked_or_wrong_type_state_file)
        dest = recover_linked_or_wrong_type_state_file(
            self._index_path)
        if dest is not None:
            self.last_error = (
                "credential index was not a regular file; "
                f"quarantined to {dest.name} (contents "
                "preserved) so handles can persist again")
            log.warning("%s", self.last_error)
        return dest

    def _backup_corrupt_index(self) -> None:
        """Preserve a corrupt index beside itself once.

        A wrong-type backup path (folder/link restored
        over it, prod20-a) used to skip the backup
        silently: quarantine that blocker first, and say
        so when preservation still fails."""
        try:
            backup = self._index_path.with_suffix(
                ".json.corrupt")
            from friday.atomic_io import (
                recover_linked_or_wrong_type_state_file)
            recover_linked_or_wrong_type_state_file(backup)
            if backup.exists() or backup.is_symlink():
                return  # an earlier preserved copy stands
            if self._index_path.stat().st_size \
                    <= 1024 * 1024:
                backup.write_bytes(
                    self._index_path.read_bytes())
        except Exception as exc:  # noqa: BLE001
            self.last_error += (
                "; corrupt backup failed: "
                f"{type(exc).__name__}")
            log.warning("%s", self.last_error)

    def attach_index(self, path) -> None:
        """Persist handle metadata (never values) so CRUD survives
        restart; secrets stay in the keychain. A corrupt index is
        preserved as a .corrupt backup, not silently overwritten."""
        from pathlib import Path
        self._index_path = Path(path)
        try:
            from friday.atomic_io import ensure_state_dir
            ensure_state_dir(self._index_path.parent)
            dest = self._recover_index_wrong_type()
        except Exception as exc:  # noqa: BLE001
            self._index_baseline = ({}, {})
            self._index_sig = self._sig_of(self._index_path)
            self.last_error = (
                "credential index is not a regular file "
                "and could not be quarantined "
                f"({type(exc).__name__}); handles may not "
                "persist")
            log.warning("%s", self.last_error)
            return
        if dest is not None:
            self._index_baseline = ({}, {})
            self._index_sig = None
            if self._handles:
                self._save_index_safe()
            return
        from friday.atomic_io import is_hardlinked_file
        if self._index_path.is_symlink() \
                or is_hardlinked_file(self._index_path) or (
                self._index_path.exists()
                and not self._index_path.is_file()):
            # Recovery moved nothing yet a wrong-type entry
            # still stands there (suite57): never parse
            # through a link or read a folder/FIFO as an
            # index -- that reported a foreign file's
            # JSONDecodeError instead of the real shape.
            self._index_baseline = ({}, {})
            self._index_sig = self._sig_of(self._index_path)
            self.last_error = (
                "credential index is not a regular file "
                "and could not be quarantined; handles may "
                "not persist")
            log.warning("%s", self.last_error)
            return
        if not self._index_path.is_file():
            self._index_baseline = ({}, {})
            self._index_sig = None
            return
        try:
            handles, attempts = self._parse_index(
                self._index_path)
            self._index_baseline = self._index_snapshot(
                handles, attempts)
            self._index_sig = self._sig_of(self._index_path)
            self._handles.update(handles)
            self._attempts.update(attempts)
            if getattr(self, "_index_deduped", 0):
                self.last_error = (
                    "credential index had duplicate handle "
                    "rows; exact duplicates were merged")
        except Exception as exc:  # noqa: BLE001
            # Corrupt index != no credentials. Type only: the
            # exception text can carry index content.
            self._index_baseline = ({}, {})
            self._index_sig = self._sig_of(self._index_path)
            self.last_error = (f"credential index unreadable: "
                               f"{type(exc).__name__}")
            log.warning("%s", self.last_error)
            self._backup_corrupt_index()

    def _refresh_index(self) -> None:
        """Adopt another instance's index changes on read.

        Owner + degraded second instance share one index;
        without this the stale instance kept listing (and
        injecting against) a credential the owner deleted,
        and never saw its lockout. Only when memory matches
        the merge baseline: unsaved local divergence is
        merged on the next save, never dropped by a read."""
        path = self._index_path
        if path is None or self._index_baseline is None:
            return
        if self._sig_of(path) == self._index_sig:
            return
        with self._lock:
            if self._sig_of(path) == self._index_sig:
                return
            if self._index_snapshot() != self._index_baseline:
                return
            # Heal a linked/wrong-type swap before the
            # per-file lock (prod30-a): the lock refuses
            # a hardlinked leaf, so recovery inside it
            # never ran and handles wedged in memory.
            try:
                _healed = self._recover_index_wrong_type()
            except Exception as exc:  # noqa: BLE001
                self.last_error = (
                    "credential index is not a regular "
                    "file and could not be quarantined "
                    f"({type(exc).__name__}); handles "
                    "kept in memory")
                log.warning("%s", self.last_error)
                self._index_sig = self._sig_of(path)
                return
            if _healed is not None:
                self._index_baseline = ({}, {})
                self._index_sig = None
                self._save_index_safe()
                return
            from friday.atomic_io import interprocess_lock
            with interprocess_lock(path):
                if self._sig_of(path) == self._index_sig:
                    return
                # Mid-run wrong-type swap (prod20-a):
                # reading it as absent silently cleared
                # every handle in memory. Quarantine the
                # blocker and re-persist memory instead.
                try:
                    dest = self._recover_index_wrong_type()
                except Exception as exc:  # noqa: BLE001
                    self.last_error = (
                        "credential index is not a regular "
                        "file and could not be quarantined "
                        f"({type(exc).__name__}); handles "
                        "kept in memory")
                    log.warning("%s", self.last_error)
                    self._index_sig = self._sig_of(path)
                    return
                if dest is not None:
                    self._index_baseline = ({}, {})
                    self._index_sig = None
                    self._save_index_safe()
                    return
                from friday.atomic_io import (
                    is_hardlinked_file)
                if path.is_symlink() \
                        or is_hardlinked_file(path) or (
                        path.exists() and not path.is_file()):
                    # Wrong-type entry still standing after
                    # recovery moved nothing (suite57):
                    # keep memory, never parse through it
                    # or read it as a peer deleting handles.
                    self.last_error = (
                        "credential index is not a regular "
                        "file and could not be quarantined; "
                        "handles kept in memory")
                    log.warning("%s", self.last_error)
                    self._index_sig = self._sig_of(path)
                    return
                if not path.is_file():
                    self._handles = {}
                    self._attempts = {}
                    self._index_baseline = ({}, {})
                    self._index_sig = None
                    return
                try:
                    handles, attempts = self._parse_index(path)
                except Exception as exc:  # noqa: BLE001
                    self.last_error = (
                        "credential index unreadable: "
                        f"{type(exc).__name__}")
                    log.warning("%s", self.last_error)
                    self._index_sig = self._sig_of(path)
                    return
                self._handles = handles
                self._attempts = attempts
                self._index_baseline = self._index_snapshot()
                self._index_sig = self._sig_of(path)

    def _save_index_safe(self) -> bool:
        """Persist metadata; failure is recorded, not raised
        over an already-verified secret store (raising would
        report failure while the credential is live)."""
        try:
            self._save_index()
            return True
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"credential index save failed: "
                               f"{type(exc).__name__}")
            log.warning("%s", self.last_error)
            return False

    def _save_index(self) -> None:
        if self._index_path is None:
            return
        import json
        from friday.atomic_io import (
            interprocess_lock, write_text_atomic)
        # Heal a linked/wrong-type swap before the
        # per-file lock refuses the alias (prod30-a).
        if self._recover_index_wrong_type() is not None:
            self._index_baseline = ({}, {})
        # Serialised three-way merge (prod7-a): a stale
        # instance saving its boot snapshot whole resurrected
        # deleted credentials and reset lockout attempts the
        # other instance had recorded. Disk changes since
        # our baseline win where we did not change the same
        # entry; our deletions win outright; concurrent
        # lockout changes keep the stronger lockout.
        with interprocess_lock(self._index_path):
            # Wrong-type swap since attach/refresh
            # (prod20-a): quarantine the blocker and
            # persist our snapshot whole -- the merge
            # below would otherwise read the absent disk
            # index as a peer deleting every handle.
            if self._recover_index_wrong_type() is not None:
                self._index_baseline = ({}, {})
            disk_handles, disk_attempts = {}, {}
            disk_ok = True
            from friday.atomic_io import is_hardlinked_file
            if self._index_path.is_file() \
                    and not self._index_path.is_symlink() \
                    and not is_hardlinked_file(
                        self._index_path):
                try:
                    disk_handles, disk_attempts = \
                        self._parse_index(self._index_path)
                except Exception as exc:  # noqa: BLE001
                    disk_ok = False
                    self.last_error = (
                        "credential index unreadable: "
                        f"{type(exc).__name__}")
                    log.warning("%s", self.last_error)
                    self._backup_corrupt_index()
            if disk_ok and self._index_baseline is not None:
                base_h, base_a = self._index_baseline
                our_h, our_a = self._index_snapshot()
                disk_h, disk_a = self._index_snapshot(
                    disk_handles, disk_attempts)
                merged_h = {}
                for hid in set(base_h) | set(our_h) | set(disk_h):
                    if hid in base_h and hid not in our_h:
                        continue  # we deleted it: stays deleted
                    if hid in our_h and our_h[hid] != base_h.get(hid):
                        merged_h[hid] = self._handles[hid]
                    elif hid in disk_h:
                        merged_h[hid] = disk_handles[hid]
                    elif hid in base_h:
                        continue  # disk deleted, we unchanged
                    elif hid in our_h:
                        merged_h[hid] = self._handles[hid]
                if len(merged_h) > 512:
                    # Reload validation caps at 512: keep our
                    # changed entries, then disk entries.
                    keep = [hid for hid in merged_h
                            if our_h.get(hid) != base_h.get(hid)]
                    keep += [hid for hid in merged_h
                             if hid not in keep]
                    merged_h = {hid: merged_h[hid]
                                for hid in keep[:512]}
                    self.last_error = (
                        "credential index over 512 handles; "
                        "excess handles not persisted")
                    log.warning("%s", self.last_error)
                merged_a = {}
                for hid in set(base_a) | set(our_a) | set(disk_a):
                    if hid in base_h and hid not in merged_h:
                        continue  # handle deleted: attempts go
                    base, our, disk = (base_a.get(hid),
                                       our_a.get(hid),
                                       disk_a.get(hid))
                    if our == base:
                        chosen = disk
                    elif disk == base:
                        chosen = our
                    elif our is None:
                        chosen = disk  # reset vs new failure: lock
                    elif disk is None:
                        chosen = our
                    else:
                        chosen = {
                            "failures": max(our["failures"],
                                            disk["failures"]),
                            "locked_until": max(
                                our["locked_until"],
                                disk["locked_until"])}
                    if chosen is not None:
                        merged_a[hid] = dict(chosen)
                self._handles = merged_h
                self._attempts = merged_a
            write_text_atomic(self._index_path, json.dumps({
                "handles": [h.to_dict()
                            for h in self._handles.values()],
                "attempts": self._attempts}), mode=0o600)
            self._index_baseline = self._index_snapshot()
            self._index_sig = self._sig_of(self._index_path)

    # -- CRUD -------------------------------------------------------------
    def store(self, service: str, username: str, secret: str,
              origin: str = "", label: str = "",
              kind: str = "") -> CredentialHandle:
        for value, limit, name in (
                (service, 200, "service"),
                (username, 320, "username"),
                (secret, 10000, "secret"),
                (origin, 1000, "origin"), (label, 200, "label"),
                (kind, 32, "kind")):
            if not isinstance(value, str) or len(value) > limit:
                raise ValueError(f"{name} must be short text")
        if not secret:
            raise ValueError("secret must not be empty")
        if not service.strip() or not username.strip():
            raise ValueError("service and username must not be empty")
        from friday.secrets_text import contains_secret
        if contains_secret(label) or contains_secret(username) \
                or contains_secret(service):
            raise ValueError(
                "service/label/username must not contain "
                "a secret value")
        kind = kind or ("api_key" if service.startswith(
            API_KEY_SERVICE_PREFIXES) else "password")
        if kind not in ("password", "api_key"):
            raise ValueError(f"unknown credential kind {kind!r}")
        if kind == "api_key" and not service.startswith(
                API_KEY_SERVICE_PREFIXES):
            raise ValueError(
                "api_key kind is only for provider/cloud secrets; "
                "web logins are passwords and stay origin-bound")
        if kind == "api_key":
            from friday.placeholder_keys import is_placeholder_key
            if is_placeholder_key(secret):
                raise ValueError(
                    "placeholder key is not a real key; "
                    "paste the actual key")
        if origin:
            origin = validate_origin_set(origin)
        with self._lock:
            existing = self.find(service, username)
            if existing is None and len(self._handles) >= 512:
                raise ValueError("too many credential handles")
            if existing is not None and origin and existing.origin:
                old_hosts = origin_hosts(existing.origin)
                if any(not any(h == o or h.endswith("." + o)
                               for o in old_hosts)
                       for h in origin_hosts(origin)):
                    raise ValueError(
                        "refusing to widen the bound origin on "
                        "re-store; delete and re-add the login")
            self._set_verified(self._scoped(service), username,
                               secret)
            # Verified purge: rotation/re-store must not leave
            # the old value alive under a legacy key.
            self._purge_legacy(service, username)
            if existing is not None:
                handle = CredentialHandle(
                    existing.id, service, username,
                    origin or existing.origin, self.profile_slug,
                    label or existing.label, kind)
                self._handles[handle.id] = handle
                self._attempts.pop(handle.id, None)  # fresh value
                self._save_index_safe()
                self._audit("rotate", handle)
                return handle
            handle = CredentialHandle(uuid.uuid4().hex[:12], service,
                                      username, origin,
                                      self.profile_slug, label, kind)
            self._handles[handle.id] = handle
            self._save_index_safe()
            self._audit("store", handle)
            return handle

    def rotate(self, handle: CredentialHandle,
               new_secret: str) -> CredentialHandle:
        """Replace the value write-only; clears lockout (fresh value)."""
        if not isinstance(new_secret, str) or not new_secret \
                or len(new_secret) > 10000:
            raise ValueError("secret must be non-empty text")
        with self._lock:
            entry = self._require_own(handle)
            if entry.kind == "api_key":
                from friday.placeholder_keys import \
                    is_placeholder_key
                if is_placeholder_key(new_secret):
                    raise ValueError(
                        "placeholder key is not a real key")
            self._set_verified(self._scoped(entry.service),
                               entry.username, new_secret)
            self._purge_legacy(entry.service, entry.username)
            self._attempts.pop(entry.id, None)
            rotated = CredentialHandle(
                entry.id, entry.service, entry.username, entry.origin,
                self.profile_slug, entry.label, entry.kind)
            self._handles[entry.id] = rotated
            self._save_index_safe()
            self._audit("rotate", rotated)
            return rotated

    def handle_for(self, service: str, username: str) -> CredentialHandle:
        """Re-attach to an existing keychain entry without reading it.
        Only internal api_key services; password logins use store()
        so no phantom password handles appear."""
        if not isinstance(service, str) or not service.strip() \
                or len(service) > 200 \
                or not isinstance(username, str) \
                or not username.strip() or len(username) > 320:
            raise ValueError("service/username must be short text")
        existing = self.find(service, username)
        if existing is not None:
            return existing
        if len(self._handles) >= 512:
            raise ValueError("too many credential handles")
        if not service.startswith(API_KEY_SERVICE_PREFIXES):
            raise ValueError(
                "handle_for is only for provider/cloud api_key "
                "services; save web logins via store()")
        handle = CredentialHandle(uuid.uuid4().hex[:12], service,
                                  username, "", self.profile_slug,
                                  "", "api_key")
        self._handles[handle.id] = handle
        self._save_index_safe()
        return handle

    def find(self, service: str,
             username: str = "") -> Optional[CredentialHandle]:
        if not isinstance(service, str) \
                or not isinstance(username, str):
            return None
        self._refresh_index()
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
        # Empty/non-text backend values are not a saved key:
        # no phantom handle for them.
        value = self._backend.get(self._scoped(service),
                                  username)
        if not isinstance(value, str) or not value:
            return None
        return self.handle_for(service, username)

    def get_handle(self, handle_id: str) -> Optional[CredentialHandle]:
        if not isinstance(handle_id, str):
            return None
        self._refresh_index()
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
                if isinstance(vetted_hosts, (str, bytes)) or \
                        vetted_hosts is None:
                    raise ValueError(
                        "vetted_hosts must be a list of hosts")
                from itertools import islice
                vetted = {h.lower()[:253]
                          for h in islice(vetted_hosts, 512)
                          if isinstance(h, str)}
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
            self._save_index_safe()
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
        except Exception as exc:  # noqa: BLE001
            # Unknown presence is not absent: reporting False
            # reads as "no key saved" and invites re-entry /
            # overwrite over a live credential.
            self.last_error = (f"presence check failed: "
                               f"{type(exc).__name__}")
            raise CredentialBackendUnavailable(
                f"credential presence unknown "
                f"({type(exc).__name__})") from exc

    def handles(self) -> List[CredentialHandle]:
        """This profile's opaque handles only. Never values."""
        self._refresh_index()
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
                was_present = self._backend_present(
                    entry.service, entry.username)
                self._purge_key_verified(
                    self._scoped(entry.service), entry.username)
                self._purge_legacy(entry.service, entry.username)
                if self._backend_present(entry.service,
                                         entry.username):
                    # Delete did not take (keychain error): the
                    # secret is still live. Keep the handle so
                    # the state stays visible and retryable
                    # instead of reporting a deletion that never
                    # happened and orphaning the value.
                    self._audit("delete_failed", entry,
                                reason="keychain entry still "
                                       "present after delete")
                    return False
                ok = was_present
            self._handles.pop(entry.id, None)
            self._attempts.pop(entry.id, None)
            self._save_index_safe()
            self._audit("delete", entry)
            return ok

    # -- lockout ----------------------------------------------------------
    def locked_seconds(self, handle: CredentialHandle) -> float:
        if self._registered(handle) is None:
            return 0.0
        att = self._attempts.get(handle.id) or {}
        locked = att.get("locked_until", 0.0)
        try:
            now = float(self._clock())
            locked = float(locked)
        except (TypeError, ValueError, OverflowError):
            return LOCKOUT_MAX_SECONDS
        if not math.isfinite(now) or not math.isfinite(locked):
            # Corrupt clock/lockout fails closed, never open.
            return LOCKOUT_MAX_SECONDS
        # A corrupt far-future lockout is still bounded by
        # the maximum backoff the broker ever imposes.
        return min(float(LOCKOUT_MAX_SECONDS),
                   max(0.0, locked - now))

    def record_auth_result(self, handle: CredentialHandle,
                           success: bool) -> dict:
        """Executor reports the page outcome. Failure backs off and
        locks injection; success clears the counter."""
        if not isinstance(success, bool):
            raise ValueError("success must be a boolean")
        with self._lock:
            entry = self._require_own(handle)
            if success:
                self._attempts.pop(entry.id, None)
                self._save_index_safe()
                self._audit("auth_ok", entry)
                return {"failures": 0, "locked_seconds": 0.0}
            att = self._attempts.setdefault(
                entry.id, {"failures": 0.0, "locked_until": 0.0})
            failures = att.get("failures", 0.0)
            try:
                failures = float(failures)
                if isinstance(att.get("failures"), bool) or not \
                        math.isfinite(failures):
                    failures = 0.0
            except (TypeError, ValueError, OverflowError):
                failures = 0.0
            att["failures"] = min(max(failures, 0.0), 1000.0) + 1
            backoff = LOCKOUT_BACKOFF.get(int(att["failures"]),
                                          LOCKOUT_MAX_SECONDS)
            try:
                _now = float(self._clock())
            except (TypeError, ValueError, OverflowError):
                _now = float("nan")
            if not math.isfinite(_now):
                # A corrupt clock must not persist NaN lockout
                # state (invalid JSON, never-expiring/never-
                # locking on reload): fall back to wall time.
                _now = time.time()
            att["locked_until"] = _now + backoff
            self._save_index_safe()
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
            return "unknown toggle"
        if not enabled:
            return f"toggle {toggle} is off"
        if level == AutonomyLevel.ASK and approved is not True:
            return f"toggle {toggle} needs approval"
        if self.locked_seconds(handle) > 0:
            return ("locked after failed sign-in attempts; "
                    f"retry in {int(self.locked_seconds(handle))}s "
                    "or rotate the password in settings")
        if entry.kind not in ("password", "api_key"):
            return "credential kind unknown; refusing"
        if entry.kind not in ("password", "api_key"):
            return "credential kind unknown; refusing"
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
            if not isinstance(secret, str) or not secret:
                self._audit("refused", handle, toggle,
                            "no value in keychain for this handle")
                return False
            try:
                delivered = sink(secret)
            except Exception:
                # The secret may have reached the field before
                # the failure; the audit must not claim either
                # a clean inject or a clean refusal.
                self._audit("inject_failed", handle, toggle,
                            "sink raised during injection")
                raise
            def _sink_failed(value) -> bool:
                if value is False:
                    return True
                if isinstance(value, (int, float)) \
                        and not isinstance(value, bool):
                    return value == 0 or value != value
                if isinstance(value, str):
                    return value.strip().lower() in (
                        "false", "error", "failed", "refused")
                if isinstance(value, dict):
                    status = value.get("status")

                    def _true(item):
                        if item is True:
                            return True
                        if isinstance(item, (int, float)) \
                                and not isinstance(item, bool):
                            return item == item and item != 0
                        return isinstance(item, str) and \
                            item.strip().lower() in (
                                "true", "yes", "1", "on")
                    return any(
                        value.get(key) is False or (
                            isinstance(value.get(key), str)
                            and value[key].strip().lower()
                            in ("false", "failed", "error",
                                "no", "off", "0", "pending",
                                "partial", "unknown"))
                        for key in ("ok", "success", "done",
                                    "complete", "completed",
                                    "handled", "verified")) \
                        or bool(value.get("error")) \
                        or bool(value.get("errors")) \
                        or any(_true(value.get(key))
                               for key in (
                                   "truncated", "partial",
                                   "failed", "failure",
                                   "refused", "denied",
                                   "cancelled", "killed",
                                   "incomplete", "pending")) \
                        or any(isinstance(value.get(key), str)
                               and value[key].strip()
                               and value[key].strip().lower()
                               not in ("done", "completed",
                                       "complete", "success",
                                       "ok", "injected",
                                       "delivered")
                               for key in ("state", "outcome",
                                           "verdict")) \
                        or (isinstance(status, str)
                            and bool(status.strip())
                            and status.strip().lower() not in (
                                "done", "completed", "complete",
                                "success", "ok", "injected",
                                "delivered"))
                if value is None or isinstance(
                        value, (bool, list, tuple)):
                    return False
                return any(
                    getattr(value, key, None) is False
                    for key in ("ok", "success", "done",
                                "complete", "handled",
                                "verified")) or bool(
                    getattr(value, "error", None))
            if _sink_failed(delivered):
                self._audit("inject_failed", handle, toggle,
                            "sink reported refusal")
                return False
            self._audit("inject", handle, toggle)
            return True
