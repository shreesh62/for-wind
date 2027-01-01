"""Shared API dependencies — auth, service accessors.

Uses a simple app-state container so routes can access the
bridge, memory, and model router without globals.

Singular architecture: ``ctx.panel`` (PanelState) is the one
composition root. ``ctx.panel_injected`` distinguishes the
production wiring (panel explicitly passed by
``friday.api.server.create_app``) from compatibility wiring
(tests/tools injecting only a bridge/memory), where legacy
routes keep their old duck-typed behaviour in a threadpool.
Production never takes the compatibility path.
"""

from __future__ import annotations

import hmac
import math
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, List
from urllib.parse import urlparse

from fastapi import Header, HTTPException, Request, WebSocket

from friday.placeholder_keys import real_key_or_empty


@dataclass
class AppContext:
    """Container for shared services, attached to app.state."""

    bridge: Any = None
    memory: Any = None
    model_router: Any = None
    api_key: str = ""
    start_time: float = 0.0
    ws_clients: List[WebSocket] = field(default_factory=list)
    panel: Any = None  # PanelState, set by create_jarvis_api
    panel_injected: bool = False
    cors_origins: List[str] = field(default_factory=list)
    auth_limiter: Any = None
    # Bounded synchronous command execution (REST + WS share
    # it): excess commands get an honest "busy", never an
    # unbounded threadpool queue.
    command_slots: Any = field(
        default_factory=lambda: threading.BoundedSemaphore(8))


# -- strict typed-field helpers -----------------------------------
# Duck-typed producers (bridge/conversation/router/memory) must
# not fabricate truth: "false"/1/"yes" are not booleans, True is
# not an int count, NaN/inf are not measurements.

def strict_bool(value):
    """The bool itself, else None (unknown)."""
    return value if isinstance(value, bool) else None


def strict_int(value, *, lo=None, hi=None):
    """Real int (not bool) clamped to [lo, hi], else None."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    for bound, fn in ((lo, max), (hi, min)):
        if isinstance(bound, bool) or not isinstance(
                bound, (int, float)):
            continue
        try:
            bound = float(bound)
        except OverflowError:
            continue
        if math.isfinite(bound):
            value = fn(int(bound), value)
    return value


def finite_float(value, *, lo=None, hi=None):
    """Finite real number (not bool) clamped, else None."""
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        return None
    try:
        value = float(value)
    except OverflowError:
        return None  # huge int is not a measurement
    if not math.isfinite(value):
        return None
    for bound, fn in ((lo, max), (hi, min)):
        if isinstance(bound, bool) or not isinstance(
                bound, (int, float)):
            continue
        try:
            bound = float(bound)
        except OverflowError:
            continue
        if math.isfinite(bound):
            value = fn(bound, value)
    return value


def clean_str(value, *, limit=2000, default=""):
    if isinstance(limit, bool) or not isinstance(limit, int) \
            or limit < 0:
        limit = 2000
    return value[:limit] if isinstance(value, str) else default


_SECRET_KEY_TOKENS = frozenset((
    "password", "passwd", "passphrase", "passcode", "passkey",
    "secret", "token", "session", "cookie", "otp", "pin",
    "auth", "pwd", "private", "cvv", "cvc", "ssn", "iban",
    "jwt", "totp", "signature", "credential", "credentials",
    "bearer", "mnemonic", "authorization", "passport",
    "aadhaar", "aadhar", "dsn"))
_SECRET_KEY_HINTS = (
    "password", "passwd", "secret", "token", "apikey",
    "credential", "privatekey", "authorization", "cookie",
    "bearer", "passphrase", "passcode", "passkey",
    "mnemonic", "seedphrase", "authcode")
_SECRET_KEY_PAIRS = frozenset((
    ("api", "key"), ("access", "key"), ("signing", "key"),
    ("encryption", "key"), ("master", "key"),
    ("verification", "code"), ("recovery", "code"),
    ("reset", "code"), ("security", "code"), ("mfa", "code"),
    ("totp", "code"), ("backup", "code"), ("time", "code"),
    ("seed", "phrase"), ("card", "number"),
    ("security", "answer"), ("recovery", "phrase"),
    ("two", "factor"), ("factor", "code"),
    ("decryption", "key"), ("recovery", "key"),
    ("security", "key"), ("backup", "key"),
    ("license", "key"), ("ssh", "key"), ("hmac", "key"),
    ("restore", "code"), ("confirmation", "code"),
    ("user", "pass"), ("database", "url"),
    ("connection", "string"),
    ("activation", "code"),
    # deep-gaps2 C: physical/account code family, same
    # judgement as canonical is_secret_key.
    ("unlock", "code"), ("door", "code"),
    ("garage", "code"), ("gate", "code"),
    ("alarm", "code"), ("safe", "code"),
    ("locker", "code"), ("entry", "code"),
    ("pass", "code")))


def secret_key_name(key) -> bool:
    """True when a mapping key names a secret value.

    CamelCase/snake_case/kebab-case spellings count alike
    (sessionId, api-key, signingKey, verificationCode), while
    innocent neighbours (author, pinned, verification_status,
    keyboard) stay readable. Shared by every redaction site so
    one spelling cannot leak through a second copy of the list.
    """
    if not isinstance(key, str):
        return False
    import re as _re
    import unicodedata as _ud
    # NFKC folds fullwidth spellings; Cf strip removes
    # zero-width splitters; a small confusable fold covers
    # Cyrillic/Greek lookalikes (pаssword with Cyrillic а).
    _confusable = str.maketrans({
        "а": "a", "е": "e", "о": "o", "р": "p", "с": "c",
        "у": "y", "х": "x", "і": "i", "ј": "j", "ѕ": "s",
        "һ": "h", "т": "t", "м": "m", "в": "b", "к": "k",
        "н": "h", "ο": "o", "α": "a", "ε": "e", "ι": "i",
        "κ": "k", "ν": "v", "ρ": "p", "τ": "t", "χ": "x",
        "υ": "u", "μ": "u", "η": "n",
        # Uppercase lookalikes (PАSSWORD): fold before the
        # camel split so case information survives.
        "А": "A", "Е": "E", "О": "O", "Р": "P", "С": "C",
        "У": "Y", "Х": "X", "І": "I", "Ј": "J", "Ѕ": "S",
        "Һ": "H", "Т": "T", "М": "M", "В": "B", "К": "K",
        "Н": "H", "Ο": "O", "Α": "A", "Ε": "E", "Ι": "I",
        "Κ": "K", "Ν": "V", "Ρ": "P", "Τ": "T", "Χ": "X",
        "Υ": "U", "Μ": "U", "Η": "N"})
    folded = "".join(
        ch for ch in _ud.normalize("NFKC", key)
        if _ud.category(ch) != "Cf").translate(_confusable)
    # Leet spellings (p455word, t0ken, s3cret) name the same
    # secret; fold digits only for the hint scan below via a
    # second lowered form, keeping token logic untouched.
    _leet = folded.translate(str.maketrans(
        {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s",
         "7": "t", "@": "a", "$": "s"}))
    split = _re.sub(
        r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])",
        "_", folded)
    tokens = _re.findall(r"[a-z]+", split.lower())
    if set(tokens) & _SECRET_KEY_TOKENS:
        return True
    # Plural spellings (backup_codes, signing_keys) name the
    # same secret as the singular pair.
    _vocab = {w for pair in _SECRET_KEY_PAIRS for w in pair}
    singular = [t[:-1] if t.endswith("s")
                and t[:-1] in _vocab else t for t in tokens]
    if any(pair in _SECRET_KEY_PAIRS
           for pair in zip(singular, singular[1:])):
        return True
    lowered = _re.sub(r"[^a-z]", "", _leet.lower())
    if "2fa" in _re.sub(r"[^a-z0-9]", "", folded.lower()) \
            or "twofactor" in lowered:
        return True
    return any(h in lowered for h in _SECRET_KEY_HINTS)


def redact_text_bounded(value, *, limit=2000, default=""):
    """Bounded text with secrets redacted *before* truncation.

    Truncating first let a secret straddling the limit echo
    its first characters (the shape check saw only a partial
    credential). Scan a window past the limit so a secret
    starting inside the kept region is still recognised."""
    if not isinstance(value, str):
        return default
    if isinstance(limit, bool) or not isinstance(limit, int) \
            or limit < 0:
        limit = 2000
    window = value[:limit + 4096]
    from friday.secrets_text import contains_secret
    if contains_secret(window):
        try:
            from friday.escalation.core import redact
            return redact(window)[:limit]
        except Exception:
            return "[redacted]"[:limit] if limit else ""
    return mask_glued_secrets(window)[:limit]


def mask_glued_secrets(text: str) -> str:
    """Mask credential prefixes glued to other characters.

    Boundary-based secret scanners miss ``xxxxsk-...``; every
    bounded copy site shares this mask so one spelling cannot
    leak through a second copy of the pattern."""
    import re as _re
    return _re.sub(
        r"(?:sk-[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9]{8,}"
        r"|AKIA[0-9A-Z]{12,}|xox[baprs]-[A-Za-z0-9-]{8,}"
        r"|nvapi-[A-Za-z0-9_-]{8,}|AIza[0-9A-Za-z_-]{20,}"
        r"|hf_[A-Za-z0-9]{16,}|glpat-[A-Za-z0-9_-]{12,}"
        r"|npm_[A-Za-z0-9]{16,}|pypi-[A-Za-z0-9_-]{16,}"
        r"|xai-[A-Za-z0-9]{16,}|pplx-[A-Za-z0-9]{16,}"
        r"|dop_v1_[a-f0-9]{32,}|shpat_[a-f0-9]{16,}"
        r"|sq0atp-[A-Za-z0-9_-]{16,}|ya29\.[A-Za-z0-9_-]{16,}"
        r"|-----BEGIN [A-Z ]*PRIVATE KEY-----)",
        "[redacted]", text)


def explicit_failure_value(value) -> bool:
    """False in any explicit spelling: False, 0, NaN, "false".

    A nonfinite number in string spelling ("nan"/"NaN"/
    "-Infinity"/"1e999", run60-b) is the same corrupt
    verdict as the float: backends that stringify numbers
    must not launder it past a verdict check that the
    numeric form fails. Ordinary text ("nanometer") is
    not a number and stays clean here.
    """
    if value is False:
        return True
    if isinstance(value, (int, float)) \
            and not isinstance(value, bool):
        return value == 0 or value != value or value in (
            float("inf"), float("-inf"))
    if not isinstance(value, str):
        return False
    text = value.strip().lower()
    if text in (
            "false", "failed", "failure", "error", "refused",
            "denied", "cancelled", "canceled", "killed",
            "not_done", "not-done", "incomplete", "no", "off",
            "0", "pending", "queued", "partial", "unknown"):
        return True
    try:
        return not math.isfinite(float(text))
    except ValueError:
        return False


def explicit_true_value(value) -> bool:
    """True in any explicit spelling: True, 1, "true"/"yes"."""
    if value is True:
        return True
    if isinstance(value, (int, float)) \
            and not isinstance(value, bool):
        # Only a real 1 is an explicit true; 2/-1/inf are
        # corrupt verdicts, not flags.
        return value == 1
    return isinstance(value, str) and \
        value.strip().lower() in ("true", "yes", "1", "on")


def result_is_ok(result) -> bool:
    """Strict ok for a duck-typed result dict.

    ok is True only beside a completed status (or no status,
    the legacy reading), no error container, no explicit
    false verdict field, and no truncated/partial flag."""
    if not isinstance(result, dict):
        return False
    if result.get("ok") is not True:
        return False
    def _benign(v):
        if v in (None, "", [], {}):
            return True
        if isinstance(v, str):
            import re as _re2
            norm = _re2.sub(r"[^a-z0-9]+", "_",
                            v.strip().lower()).strip("_")
            return norm in ("false", "no", "none", "0",
                            "no_error", "no_errors",
                            "error_free", "not_failed",
                            "no_failure", "no_failures")
        return False
    if not _benign(result.get("error")) \
            or not _benign(result.get("errors")):
        return False
    for status_key in ("status", "state", "outcome",
                       "verdict"):
        status = result.get(status_key)
        if isinstance(status, str) and status.strip() and \
                status.strip().lower() not in (
                    "done", "completed", "complete", "success",
                    "ok"):
            return False
        if status is not None and not isinstance(status, str):
            return False
    for key in ("success", "done", "complete", "completed",
                "handled", "verified"):
        if key in result and explicit_failure_value(
                result.get(key)):
            return False
        if key in ("handled", "verified") and key in result \
                and result.get(key) is not None \
                and not isinstance(result.get(key), bool):
            return False
    # A declared failure flag beside ok=True is a
    # contradiction in any explicit-true spelling, as is a
    # truncated/partial flag that is not a real False.
    for key in ("failed", "failure", "refused", "denied",
                "cancelled", "canceled", "killed",
                "incomplete", "pending", "queued",
                "truncated", "partial"):
        if key in result and explicit_true_value(
                result.get(key)):
            return False
    for raw_key, value in result.items():
        if not isinstance(raw_key, str):
            continue
        key = raw_key.strip().lower().replace("-", "_")
        if key in ("ok", "success", "done", "complete",
                   "completed", "handled", "verified"):
            if value is not None and not (
                    value is True or value == 1
                    and not isinstance(value, bool)
                    or isinstance(value, str) and value.strip(
                        ).lower() in ("true", "yes", "1", "on",
                                      "ok", "success", "done")):
                return False
        if key in ("failed", "failure", "refused", "denied",
                   "cancelled", "canceled", "killed",
                   "incomplete", "pending", "queued",
                   "truncated", "partial", "error", "errors"):
            if value not in (None, False, 0, "", "false",
                             "no", "0", "none") \
                    and not _benign(value):
                return False
    return True


def json_safe_bounded(value, *, depth=0):
    """JSON-serializable, finite, size-bounded copy of a
    duck-typed stats/metadata value. Unknown types become
    their type name; long strings/lists/dicts are truncated
    with an explicit marker, never silently whole."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        # A several-thousand-digit int is not a stat; returning
        # it whole breaks JSON encoding (int->str digit cap).
        return value if -10**18 <= value <= 10**18 else \
            "<int truncated>"
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        from friday.secrets_text import contains_secret
        if contains_secret(value):
            try:
                from friday.escalation.core import redact
                value = redact(value)
            except Exception:
                return "[redacted]"
        value = mask_glued_secrets(value)
        return value[:500] + "...[truncated]" \
            if len(value) > 500 else value
    if depth >= 4:
        return "...[truncated]"
    if isinstance(value, dict):
        from itertools import islice
        out = {}
        # islice, never list(...): a duck-typed producer's huge
        # dict/list must not be copied whole to keep 32 rows.
        for key, item in islice(value.items(), 32):
            from friday.secrets_text import contains_secret
            if isinstance(key, str) and contains_secret(key):
                label = "<redacted key>"
            elif isinstance(key, str):
                label = mask_glued_secrets(key)[:100]
            elif isinstance(key, bool):
                label = f"<bool key {key}>"
            elif isinstance(key, int) \
                    and -10**18 <= key <= 10**18:
                label = str(key)
            elif isinstance(key, float) \
                    and math.isfinite(key):
                label = repr(key)
            else:
                label = f"<{type(key).__name__} key>"
            # Distinct keys that normalise to one label (True
            # vs "True", two float keys, a real "..." key vs
            # the truncation marker) must not silently
            # overwrite each other.
            base_label, suffix = label, 2
            while label in out:
                label = f"{base_label}#{suffix}"
                suffix += 1
            if secret_key_name(key):
                out[label] = "[redacted]"
            else:
                out[label] = json_safe_bounded(
                    item, depth=depth + 1)
        if len(value) > 32:
            marker = "..."
            suffix = 2
            while marker in out:
                marker = f"...#{suffix}"
                suffix += 1
            out[marker] = \
                f"{len(value) - 32} more keys truncated"
        return out
    if isinstance(value, (list, tuple)):
        from itertools import islice
        out = [json_safe_bounded(v, depth=depth + 1)
               for v in islice(value, 32)]
        if len(value) > 32:
            out.append(f"...[{len(value) - 32} more truncated]")
        return out
    return f"<{type(value).__name__}>"


def _key_matches(candidate: str, api_key: str) -> bool:
    # compare_digest rejects non-ASCII str: encode first so a
    # weird header is a clean 401, never a 500. The configured
    # key is stored stripped (real_key_or_empty), so surrounding
    # whitespace from a client config is not part of the key.
    if not isinstance(candidate, str):
        return False
    candidate = candidate.strip()
    return bool(candidate) and hmac.compare_digest(
        candidate.encode("utf-8", "replace"),
        str(api_key).encode("utf-8", "replace"))


def _is_loopback_client(host) -> bool:
    """True only for a genuinely local client address.

    "testclient" is Starlette's in-process transport (no
    socket); anything else must parse as a loopback IP.
    Forwarded headers are never consulted."""
    host = str(host or "").strip().lower().rstrip(".")
    if host in ("testclient", "localhost"):
        return True
    import ipaddress
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    mapped = getattr(addr, "ipv4_mapped", None)
    if mapped is not None:
        addr = mapped
    return addr.is_loopback


def _unauthenticated_local_allowed(client_host=None) -> bool:
    """Explicit opt-in for local-only development without a key.

    The opt-in alone is not enough: the request itself must
    come from loopback, so binding beyond localhost (or a
    proxy mistake) cannot turn the dev opt-in into open
    remote access."""
    opted = (os.getenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "")
             == "1"
             or os.getenv("FRIDAY_ALLOW_UNAUTHENTICATED_LOCAL", "")
             == "1")
    if not opted:
        return False
    if client_host is None:
        # Unknown client is not a loopback client: fail closed.
        return False
    return _is_loopback_client(client_host)


class AuthFailureLimiter:
    """Bounded per-IP auth-failure limiter (HTTP + WebSocket).

    The previous dict only pruned an IP when that same IP failed
    again, so scanning from many source IPs grew it without
    bound. This limiter prunes expired entries on every record,
    caps tracked IPs (oldest evicted), and caps hits per IP.
    """

    def __init__(self, *, window_s: float = 60.0, limit: int = 20,
                 max_ips: int = 1024, clock=time.time):
        # Corrupt bounds must not disable or invert the
        # limiter (limit=-1 blocked every IP forever, a NaN
        # window never expired a hit): fall back to defaults.
        window = finite_float(window_s, lo=0.1, hi=86400.0)
        self.window_s = window if window is not None else 60.0
        clean_limit = strict_int(limit, lo=1, hi=100000)
        self.limit = clean_limit if clean_limit is not None else 20
        clean_max = strict_int(max_ips, lo=1, hi=1000000)
        self.max_ips = clean_max if clean_max is not None else 1024
        self.clock = clock if callable(clock) else time.time
        self._failures: dict = {}
        self._lock = threading.Lock()

    def _now(self) -> float:
        try:
            raw = self.clock()
            if isinstance(raw, bool):
                return time.time()
            now = float(raw)
        except (TypeError, ValueError, OverflowError):
            return time.time()
        if not math.isfinite(now):
            return time.time()
        return now

    @staticmethod
    def _ip_key(ip) -> str:
        return ip[:128] if isinstance(ip, str) and ip else "unknown"

    def record_failure(self, ip: str) -> bool:
        """Record one failure; True when the IP is over the limit."""
        ip = self._ip_key(ip)
        now = self._now()
        with self._lock:
            expired = [k for k, hits in self._failures.items()
                       if not hits
                       or now - hits[-1] >= self.window_s]
            for k in expired:
                del self._failures[k]
            hits = [t for t in self._failures.get(ip, [])
                    if now - t < self.window_s] + [now]
            self._failures[ip] = hits[-(self.limit + 1):]
            while len(self._failures) > self.max_ips:
                # Evict oldest-last-hit other IP; under a
                # backwards clock the new IP can itself be the
                # oldest, and breaking there grew the dict
                # without bound.
                others = [k for k in self._failures if k != ip]
                if not others:
                    break
                oldest = min(others,
                             key=lambda k: self._failures[k][-1])
                del self._failures[oldest]
            return len(hits) > self.limit

    def is_blocked(self, ip: str) -> bool:
        """True when this IP already exceeded the failure limit
        inside the window. Checked BEFORE the key compare, so
        the limiter actually limits guessing instead of merely
        relabelling failures 429 while checking every guess."""
        ip = self._ip_key(ip)
        now = self._now()
        with self._lock:
            hits = [t for t in self._failures.get(ip, [])
                    if now - t < self.window_s]
            if hits:
                self._failures[ip] = hits
            else:
                self._failures.pop(ip, None)
            return len(hits) > self.limit

    def clear(self, ip: str) -> None:
        """A successful auth clears the IP's failure history:
        a legitimate client that finally presents the right
        key is not locked out by earlier typos (or by another
        local client's guesses from the same loopback IP)."""
        with self._lock:
            self._failures.pop(self._ip_key(ip), None)

    def tracked_ips(self) -> int:
        with self._lock:
            return len(self._failures)


def make_auth_dependency(api_key: str,
                         limiter: AuthFailureLimiter = None):
    """Create an auth dependency bound to a specific API key.

    Fail closed: with no key configured, requests are rejected
    unless the operator explicitly opts in to unauthenticated
    local use via JARVIS_ALLOW_UNAUTHENTICATED_LOCAL=1.
    """
    limiter = limiter or AuthFailureLimiter()
    # A template placeholder (change-me) is publicly known:
    # it must fail closed exactly like no key, never authenticate.
    api_key = real_key_or_empty(api_key)

    async def verify_api_key(request: Request = None,
                             x_api_key: str = Header(default="")):
        if not api_key:
            _host = (request.client.host if request is not None
                     and request.client else None)
            if _unauthenticated_local_allowed(_host):
                return True
            raise HTTPException(
                status_code=401,
                detail="REMOTE_API_KEY not configured")
        ip = (request.client.host if request is not None
              and request.client else "unknown")
        if limiter.is_blocked(ip):
            raise HTTPException(
                status_code=429,
                detail="too many auth failures; wait a minute")
        if not _key_matches(x_api_key, api_key):
            if limiter.record_failure(ip):
                raise HTTPException(
                    status_code=429,
                    detail="too many auth failures; wait a minute")
            raise HTTPException(status_code=401,
                                detail="Invalid API key")
        limiter.clear(ip)
        return True

    verify_api_key.limiter = limiter
    return verify_api_key


_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1", "tauri.localhost")


def _origin_allowed(origin: str, cors_origins=None) -> bool:
    if cors_origins is not None:
        # Configured origins are the boundary, exactly as for
        # HTTP state changes: any-loopback-port was a softer
        # back door (a page on any local dev port could open
        # the command socket, decisively in unauthenticated-
        # local mode where no token is needed). A corrupt
        # string container must not substring-match.
        return isinstance(cors_origins, (list, tuple, set,
                                         frozenset)) \
            and isinstance(origin, str) \
            and origin in cors_origins
    if not isinstance(origin, str):
        return False
    parsed = urlparse(origin)
    try:
        port = parsed.port  # raises on out-of-range port
    except ValueError:
        return False
    # Exact host match: startswith would accept
    # http://127.0.0.1.evil.example / localhost.evil.example.
    # An Origin is scheme://host[:port] only: a path/query/
    # fragment or an invalid port is not a browser origin.
    return parsed.scheme in ("http", "https", "tauri") and \
        (parsed.hostname or "").rstrip(".") in _LOOPBACK_HOSTS and \
        port != 0 and \
        parsed.path in ("", "/") and \
        not parsed.query and not parsed.fragment and \
        not parsed.username and not parsed.password


def ws_token_candidate(websocket: WebSocket) -> str:
    """Token from the least-leaky channel the client supports.

    Preference: X-API-Key header (non-browser clients), then
    Sec-WebSocket-Protocol (browser clients; token not in URL),
    then the legacy ?token= query parameter (kept for the
    existing Tauri client; URLs land in logs/history, so new
    clients must not use it).
    """
    header = websocket.headers.get("x-api-key", "")
    if header:
        return header
    protocols = websocket.headers.get("sec-websocket-protocol", "")
    for proto in protocols.split(","):
        proto = proto.strip()
        if proto and proto != "jarvis":
            return proto
    return websocket.query_params.get("token", "")


def verify_ws_token(websocket: WebSocket, api_key: str,
                    limiter: AuthFailureLimiter = None,
                    cors_origins=None) -> bool:
    """Validate a WebSocket connection token + origin.

    Origin, when present, must be loopback/Tauri or an
    explicitly configured CORS origin. Absent Origin
    (non-browser client) is accepted only with a valid token.
    Failed attempts feed the same bounded limiter as HTTP
    auth, so WS token guessing is rate-limited too.
    """
    origin = websocket.headers.get("origin", "")
    if origin and not _origin_allowed(origin, cors_origins):
        return False
    api_key = real_key_or_empty(api_key)
    _client = getattr(websocket, "client", None)
    if not api_key:
        _host = _client.host if _client else None
        return _unauthenticated_local_allowed(_host)
    ip = _client.host if _client else "unknown"
    if limiter is not None and limiter.is_blocked(ip):
        return False
    if _key_matches(ws_token_candidate(websocket), api_key):
        if limiter is not None:
            limiter.clear(ip)
        return True
    if limiter is not None:
        limiter.record_failure(ip)
    return False
