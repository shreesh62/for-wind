"""Provider registry: paste a free key, it works (slice 6).

One generic OpenAI-compatible adapter (adapter.py) plus config. A
provider is data, not code: base URL, auth style, privacy class,
quota envelope, quirk flags and seed models per role. Adding a
provider is a registry entry; a custom OpenAI-compatible endpoint
the user finds later is a form, defaulting to public-only until the
user classifies it.

Privacy defaults are honest about free tiers (research 2026-12-20):
NVIDIA hosted endpoints are trial/prototyping and record input and
output to improve NVIDIA products; Gemini free tier may train on
inputs. Both are therefore PUBLIC-ONLY by default. Personal data
defaults to local models or Cloudflare Workers AI (no-train). The
user can explicitly allow personal data to a named provider in
profile settings (``router.allow_personal_<provider>`` or
``router.allow_personal_providers`` list); the router then obeys,
after the panel has shown the warning. Secret data never leaves
the machine, toggle or not.

Seed model ids are only a starting point: catalogues churn weekly,
so the lifecycle engine (lifecycle.py) owns truth after install --
catalogue diff, probes, canary, promotion. A hard-coded model id
that is never re-checked would be a bug waiting for a date.

Nothing personal is hard-coded here: no names, paths or keys.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Dict, List, Optional, Sequence
from urllib.parse import urlparse

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_TRUE_WORDS = frozenset({"true", "yes", "on", "1"})
_FALSE_WORDS = frozenset({"false", "no", "off", "0", ""})
_KNOWN_MODALITIES = frozenset({"text", "image", "video", "audio"})
_PROVIDER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_ACCOUNT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
_TEMPLATE_RE = re.compile(r"\{([A-Za-z0-9_]+)\}")
# A template value becomes one URL path segment (e.g. a
# Cloudflare account id).  Real account ids are short; the cap
# refuses paste accidents/oversize values instead of building
# a kilometre-long request URL.
MAX_TEMPLATE_VALUE_CHARS = 64


from friday.verdict import FAILURE_STATUSES as _FAILURE_STATUSES  # noqa: F401  re-exported
from friday.verdict import canon as _canon
from friday.verdict import claim_ok as _claim_ok  # noqa: F401  re-exported
from friday.verdict import flag_set as _flag_set  # noqa: F401  re-exported
from friday.verdict import record_failure as _record_failure  # noqa: F401  re-exported


def _identity_text_uncached(*values) -> str:
    """Compact canonical identity over id/name/URL parts.

    A proxy base URL carries the upstream identity in its path
    (``https://proxy.example/groq/v1``, percent-encoded or
    not): identity rules follow the decoded path as well as
    the host, so a proxy cannot rebrand a refused or
    hard-blocked provider as a generic endpoint."""
    from urllib.parse import unquote, urlparse as _urlparse
    parts = []
    for value in values:
        if not isinstance(value, str) or not value:
            continue
        text = value
        if "://" in text:
            parsed = _urlparse(text)
            # Query/fragment/userinfo carry upstream
            # identity too (crazy293):
            # proxy.example/v1?provider=groq and
            # groq@proxy.example are Groq routes however
            # clean the host/path look.
            text = " ".join((
                parsed.hostname or "", parsed.path or "",
                parsed.query or "", parsed.fragment or "",
                parsed.username or ""))
        for _ in range(3):
            decoded = unquote(text)
            if decoded == text:
                break
            text = decoded
        parts.append(text)
    # Homoglyph fold (crazy293): a Cyrillic lookalike id
    # is the same identity a reviewer reads.
    _conf = {"\u0430": "a", "\u0435": "e", "\u043e": "o",
             "\u0440": "p", "\u0441": "c", "\u0445": "x",
             "\u0456": "i", "\u0458": "j", "\u04bb": "h",
             "\u0455": "s", "\u0442": "t", "\u043c": "m",
             "\u043d": "h", "\u043a": "k", "\u0432": "b",
             "\u0433": "r", "\u0443": "y"}
    folded = "".join(
        _conf.get(c, c) for c in " ".join(parts).lower())
    return _canon(folded).replace("_", "")


# Identity folding is pure and route() re-derives it for
# every candidate on every decision; memoise the bounded
# common case (short id/name/URL tuples).  Oversize or
# non-string inputs compute directly, never retained.
from functools import lru_cache as _lru_cache


@_lru_cache(maxsize=512)
def _identity_text_cached(values: tuple) -> str:
    return _identity_text_uncached(*values)


def _identity_text(*values) -> str:
    if all(v is None or isinstance(v, str) for v in values) \
            and sum(len(v or "") for v in values) <= 1024:
        return _identity_text_cached(tuple(values))
    return _identity_text_uncached(*values)


def provider_identity_has(token: str, *values) -> bool:
    return token in _identity_text(*values)


def model_id_is_groq(model_id) -> bool:
    """Groq in any model-id segment/spelling is Groq, whoever
    hosts the endpoint (catalogue ids are untrusted)."""
    return isinstance(model_id, str) and \
        "groq" in _identity_text(model_id)


def is_free_model_id(model_id) -> bool:
    """Exact ``vendor/model:free`` shape, nothing else.

    A bare endswith check admits ``model::free``,
    ``model:free:free`` and ``vendor/:free`` -- variant
    spellings the free catalogue never issued. One colon,
    a non-empty model path with no empty segment, and the
    literal lowercase ``:free`` suffix are the whole rule."""
    if not isinstance(model_id, str) \
            or not model_id.endswith(":free") \
            or model_id.count(":") != 1:
        return False
    prefix = model_id[:-len(":free")]
    if not prefix or prefix.startswith("/") \
            or prefix.endswith("/") or "//" in prefix \
            or "%" in prefix:
        return False
    # Dot-edged segments (``model.:free``, ``.model:free``)
    # and format/control characters are spellings the free
    # catalogue never issued, same class as ``::free``. The
    # charset is an allowlist: backslash, query/fragment,
    # ``@``/``~``/``+`` variant spellings are not catalogue
    # ids either, however a proxy might normalise them.
    if any(not (ch.isascii() and (ch.isalnum()
                                  or ch in "._-/"))
           for ch in prefix):
        return False
    return all(segment and not segment.startswith(".")
               and not segment.endswith(".")
               for segment in prefix.split("/"))


class ProviderConfigError(ValueError):
    """Typed provider-configuration refusal.

    ``code`` is the stable machine-readable reason surfaced in
    routing rejections, key status, setup and panel views; the
    message is plain language for the user.  Neither ever echoes
    the offending configured value (an account id pasted with
    URL characters must not bounce back into logs/panel HTML).
    """

    def __init__(self, code: str, message: str, *,
                 provider_id: str = "",
                 placeholder: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.provider_id = provider_id
        self.placeholder = placeholder

    def to_dict(self) -> dict:
        return {"code": self.code, "detail": str(self),
                "provider": self.provider_id,
                "placeholder": self.placeholder}


def valid_template_value(value: Any) -> bool:
    """One safe URL path segment: no whitespace (not even
    surrounding -- a padded paste is malformed, not trimmed
    into trust), slashes, URL punctuation or oversize."""
    return isinstance(value, str) \
        and 1 <= len(value) <= MAX_TEMPLATE_VALUE_CHARS \
        and bool(_ACCOUNT_ID_RE.fullmatch(value))


def template_placeholders(url: Any) -> tuple:
    """Placeholder names in a base-URL template, in order."""
    if not isinstance(url, str):
        return ()
    return tuple(dict.fromkeys(_TEMPLATE_RE.findall(url)))


def parse_bool(value: Any, *, default: Optional[bool] = None,
               field_name: str = "value") -> bool:
    """Strict bool for config values.

    Stored settings round-trip through TOML/JSON/panel forms, so
    a toggle can arrive as the string ``"false"`` -- which plain
    ``bool()`` reads as True.  That must never turn a privacy
    toggle on, a tool-less model tool-capable, or a training
    provider no-train.  Unrecognised shapes raise unless a
    fail-closed ``default`` is supplied.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        word = _canon(value)
        if word in _TRUE_WORDS:
            return True
        if word in _FALSE_WORDS:
            return False
    if default is not None:
        return default
    raise ValueError(f"{field_name} must be a boolean")


def _validate_base_url(url: Any, *, field_name: str = "base_url"):
    """Parse + validate a provider base URL, or raise ValueError.

    A base URL carries a cloud key (Authorization header) or
    secret/personal payloads, so embedded credentials, query
    strings (keys leak into logs), fragments, whitespace/control
    characters, template braces and dot-segment paths are all
    refused rather than silently carried.  Plain http is
    loopback-only.
    """
    if not isinstance(url, str) or not url.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    text = url.strip()
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7f for ch in text) \
            or "\\" in text or "{" in text or "}" in text:
        raise ValueError(f"{field_name} contains illegal characters")
    parsed = urlparse(text)
    # FQDN trailing dot is the same host: normalise so
    # groq.com. / nvidia.com. / openrouter.ai. cannot slip
    # past exact-host hard blocks.
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme not in ("https", "http") or not host \
            or host.startswith(".") or ".." in host:
        raise ValueError(
            f"{field_name} must be an http(s) URL with a host")
    if parsed.username or parsed.password:
        raise ValueError(
            f"{field_name} must not embed credentials")
    if parsed.query or parsed.fragment:
        raise ValueError(
            f"{field_name} must not carry a query or fragment")
    try:
        _port = parsed.port
    except ValueError:
        raise ValueError(f"{field_name} has an invalid port")
    if parsed.scheme == "http" and host not in _LOOPBACK_HOSTS:
        raise ValueError(
            f"{field_name} must be https (http only for loopback)")
    path = parsed.path or ""
    lowered = path.lower()
    if "%2f" in lowered or "%5c" in lowered or any(
            seg in (".", "..") for seg in path.split("/")):
        raise ValueError(f"{field_name} path is not clean")
    # A key in the path is still a key in the URL
    # (prod30-d): a credential-label segment with a
    # value after it (/api_key/<value>, /token/<v>),
    # a semicolon param (;api_key=<value>) or an
    # encoded query (%3Fapi_key%3D<value>) leaks
    # into logs exactly like a query string.  Plain
    # endpoint segments (/v1, /auth/v1, an account
    # id segment) stay usable.
    # Prod31-d: hyphen/camel credential labels
    # (session-token, access-key, private-key)
    # and the next credential nouns (pwd,
    # passcode, pin, otp, totp, mfa, session,
    # cookie, authorization, webhook, signature,
    # hmac, private, key) name the same key in
    # the path; judge the compact spelling so
    # separator variants cannot slip past.
    _cred_labels = {
        "apikey", "accesstoken", "authtoken",
        "refreshtoken", "idtoken", "token",
        "secret", "password", "passwd", "pwd",
        "passcode", "pin", "otp", "totp", "mfa",
        "credential", "credentials", "bearer",
        "jwt", "privatekey", "clientsecret",
        "sessiontoken", "session", "cookie",
        "authorization", "webhook", "signature",
        "hmac", "private", "key", "accesskey",
        "secretkey", "signingkey", "encryptionkey",
        "masterkey", "licensekey", "activationkey",
        "webhooksecret", "sharedsecret", "appsecret",
        "consumersecret", "subscriptionkey",
        "csrf", "xsrf", "nonce", "salt", "seed",
        "mnemonic", "recoverycode", "backupcode",
        "verificationcode", "otpcode",
        # Prod32-d: two-factor/code, app/api/
        # signing-secret, ssh/gpg/jwt/bearer/
        # csrf, magic-link/reset/verify/invite
        # token, passphrase/seed/recovery
        # phrase, keystore/truststore/
        # certificate/pfx/pkcs12, cookie-value/
        # set-cookie, private-token/wallet-seed,
        # database/db/smtp/wifi password and
        # totp/otp/mfa/authenticator secret,
        # shared-key labels name the same key
        # in the path.
        "twofactor", "twofactorcode", "2facode",
        "totpcode", "authcode", "logincode",
        "securitycode", "resetcode", "onetimecode",
        "apppassword", "apisecret", "signingsecret",
        "sshkey", "gpgkey", "jwttoken",
        "bearertoken", "csrftoken", "magiclink",
        "resettoken", "verifytoken", "invitetoken",
        "passphrase", "seedphrase", "recoveryphrase",
        "keystore", "truststore", "certificate",
        "pfx", "pkcs12", "cookievalue", "setcookie",
        "privatetoken", "walletseed",
        "databasepassword", "dbpassword",
        "smtppassword", "wifipassword",
        "totpsecret", "otpsecret", "mfasecret",
        "authenticatorsecret", "sharedkey"}
    _cred_labels = {
        _label.replace("_", "").replace("-", "")
        for _label in _cred_labels}
    _segments = [seg for seg in path.split("/") if seg]
    for _i, _seg in enumerate(_segments):
        _low = _seg.lower().replace(
            "_", "").replace("-", "")
        # Prod32-d tokenisation: a hyphen/
        # underscore/camel credential label
        # (database-password, totpSecret,
        # magic-link) tokenises to a credential
        # noun exactly like the compact
        # spellings above; a bare endpoint
        # segment (/auth/v1, /models, /token
        # with no value after it) stays usable.
        _seg_tokens = {
            _tok for _tok in re.split(
                r"[^a-z0-9]+",
                re.sub(r"(?<=[a-z0-9])(?=[A-Z])",
                       "-", _seg).lower()) if _tok}
        if _i + 1 < len(_segments) and (
                _low in _cred_labels
                or _seg_tokens & {
                    "password", "passwd", "secret",
                    "token", "key", "code", "phrase",
                    "seed", "cookie", "credential",
                    "credentials", "passphrase",
                    "keystore", "truststore",
                    "certificate", "pfx", "pkcs12",
                    "magiclink", "twofactor",
                    "authenticator"}):
            raise ValueError(
                f"{field_name} path carries a credential")
        if ";" in _seg and any(
                part.split("=", 1)[0].lower()
                .replace("_", "").replace("-", "")
                in _cred_labels
                for part in _seg.split(";")[1:]):
            raise ValueError(
                f"{field_name} path carries a credential")
        if "=" in _seg and _low.split("=", 1)[0] \
                in _cred_labels:
            raise ValueError(
                f"{field_name} path carries a credential")
    # urlparse splits a trailing ;param off the
    # path into .params, so judge it too.
    if parsed.params and any(
            part.split("=", 1)[0].lower()
            .replace("_", "").replace("-", "")
            in _cred_labels
            for part in parsed.params.split(";")):
        raise ValueError(
            f"{field_name} path carries a credential")
    _decoded = lowered.replace("%3f", "?").replace(
        "%3d", "=").replace("%26", "&")
    if "?" in _decoded and any(
            part.split("=", 1)[0].replace(
                "_", "").replace("-", "")
            in _cred_labels
            for part in _decoded.split("?", 1)[1]
            .split("&")):
        raise ValueError(
            f"{field_name} path carries a credential")
    return parsed, host


def _clean_url_text(url: str) -> str:
    return url.strip().rstrip("/")


def _parse_context(value: Any) -> int:
    """Model context window: a real, bounded positive integer.

    NaN would make every ``est > context`` comparison False
    (any prompt "fits"), a negative/zero context makes the
    model unroutable-but-listed, and bool is not a size."""
    if isinstance(value, bool):
        raise ValueError("bad context")
    if isinstance(value, str) and value.strip().isdigit() \
            and len(value.strip()) <= 10:
        value = int(value.strip())
    if isinstance(value, float) and value.is_integer() \
            and abs(value) <= 2 ** 24:
        value = int(value)
    if not isinstance(value, int) or not 1 <= value <= 2 ** 24:
        raise ValueError("bad context")
    return value


def _parse_quality(value: Any) -> float:
    """Quality prior, documented 0..1.  NaN/inf/out-of-range
    values poison candidate sort order (a NaN score can sort
    anywhere), so they are refused at the registry door."""
    if isinstance(value, bool):
        raise ValueError("bad quality")
    try:
        quality = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("bad quality")
    if not math.isfinite(quality) or not 0.0 <= quality <= 1.0:
        raise ValueError("bad quality")
    return quality


class Role(str, Enum):
    PLANNER = "planner"
    EXECUTOR = "executor"
    ANSWER = "answer"
    CODER = "coder"
    VISION = "vision"
    CLASSIFIER = "classifier"
    EMBEDDINGS = "embeddings"


class Sensitivity(str, Enum):
    """How private the prompt payload is."""

    SECRET = "secret"        # passwords, OTPs, keys: local only, ever
    PERSONAL = "personal"    # screen, files, mail, memory, messages
    PUBLIC = "public"        # research, general knowledge, synthetic


class PrivacyClass(str, Enum):
    """What a provider may be trusted with by default."""

    LOCAL = "local"                  # on this machine
    PERSONAL_OK = "personal-ok"      # no-train / ZDR class cloud
    PUBLIC_ONLY = "public"           # trains or trial terms


# Per-role execution budgets: deadline, output cap, reasoning effort.
# Reasoning stays low for steps; planner medium; high only when a
# caller explicitly asks for a hard task.
ROLE_BUDGETS: Dict[Role, Dict[str, Any]] = {
    Role.PLANNER: {"deadline_s": 60.0, "max_tokens": 2048,
                   "reasoning": "medium", "quality_weight": 1.0},
    Role.EXECUTOR: {"deadline_s": 30.0, "max_tokens": 1024,
                    "reasoning": "low", "quality_weight": 0.8},
    # Spoken/typed Q&A: short answer, fast. The cap reserves
    # reasoning-token headroom (adapter.py also floors short
    # roles on reasoning providers): reasoning-on free models
    # eat a small cap whole and return empty content
    # (verified live 2026-12-20 and again 2026-12-22, where
    # 64 tokens were all reasoning and content was null).
    Role.ANSWER: {"deadline_s": 15.0, "max_tokens": 512,
                  "reasoning": "low", "quality_weight": 0.8},
    Role.CODER: {"deadline_s": 180.0, "max_tokens": 4096,
                 "reasoning": "medium", "quality_weight": 1.0},
    Role.VISION: {"deadline_s": 30.0, "max_tokens": 1024,
                  "reasoning": "low", "quality_weight": 0.9},
    Role.CLASSIFIER: {"deadline_s": 5.0, "max_tokens": 256,
                      "reasoning": "low", "quality_weight": 0.4},
    Role.EMBEDDINGS: {"deadline_s": 10.0, "max_tokens": 0,
                      "reasoning": "low", "quality_weight": 0.6},
}

# Fraction of a provider's daily quota held back for these roles, so
# classifier spam can never starve planning. Other roles may only
# spend the unreserved slice; reserve roles may spend everything.
ROLE_RESERVES: Dict[Role, float] = {
    Role.PLANNER: 0.25,
    Role.CODER: 0.10,
}


@dataclass(frozen=True)
class ModelSpec:
    id: str
    roles: Sequence[Role] = ()
    context: int = 32768
    modalities: Sequence[str] = ("text",)
    tools: bool = True
    # Tool-only endpoint: refuses plain chat (400 without a
    # non-empty tools array).  Routing/adapter must never send
    # it a tool-less request; see scaledown/toolcall:free.
    tools_required: bool = False
    # OpenRouter data_collection=deny compatibility,
    # measured live per model: True = an endpoint served
    # (or rate-limited) under deny, False = deny refused
    # it (404 data policy), None = unprobed.  Routing and
    # the adapter fail closed on anything but True for a
    # deny provider, so an unprobed catalogue model can
    # never burn quota on a guaranteed 404 -- and deny is
    # never weakened to make it serve.
    deny_compatible: Optional[bool] = None
    # Endpoint refuses reasoning effort=none (400
    # reasoning mandatory, measured live): the adapter
    # sends a real effort instead of none for these.
    reasoning_mandatory: bool = False
    structured: bool = True
    quality: float = 0.5        # prior 0..1, canary scores update it
    seed: bool = True           # shipped seed; lifecycle verifies live
    # Per-model free quota (Gemini/SambaNova per-model, Dec 2026).
    rpm: Optional[int] = None
    rpd: Optional[int] = None
    tpm: Optional[int] = None
    tokens_per_day: Optional[int] = None
    neurons_per_1k_in: float = 0.0
    neurons_per_1k_out: float = 0.0

    def __post_init__(self):
        # Direct construction is a trust boundary too: a bare
        # string roles/modalities char-split, "false" tools and
        # NaN quality must not enter routing/to_dict.
        setf = object.__setattr__
        setf(self, "id", self.id.strip()[:256]
             if isinstance(self.id, str) else "")
        raw_roles = (self.roles,) if isinstance(
            self.roles, (str, Role)) else self.roles
        roles = []
        if isinstance(raw_roles, (list, tuple, set, frozenset)):
            for role in list(raw_roles)[:16]:
                try:
                    parsed = role if isinstance(role, Role) else Role(
                        str(role).strip().lower())
                except ValueError:
                    continue
                if parsed not in roles:
                    roles.append(parsed)
        setf(self, "roles", tuple(roles))
        try:
            setf(self, "context", _parse_context(self.context))
        except ValueError:
            # Keep the invalid value: routing excludes invalid
            # context/quality outright (pinned), and to_dict
            # sanitises for display. Substituting a plausible
            # value would let a corrupt model win routes.
            pass
        raw_mods = (self.modalities,) if isinstance(
            self.modalities, str) else self.modalities
        mods = []
        if isinstance(raw_mods, (list, tuple, set, frozenset)):
            for mod in list(raw_mods)[:8]:
                if isinstance(mod, str) and \
                        mod.strip().lower() in _KNOWN_MODALITIES and \
                        mod.strip().lower() not in mods:
                    mods.append(mod.strip().lower())
        setf(self, "modalities", tuple(mods) or ("text",))
        for name, default in (("tools", False),
                              ("tools_required", True),
                              ("reasoning_mandatory", False),
                              ("structured", False),
                              ("seed", False)):
            setf(self, name, parse_bool(
                getattr(self, name), default=default, field_name=name))
        deny = self.deny_compatible
        setf(self, "deny_compatible",
             deny if isinstance(deny, bool) else
             parse_bool(deny, default=None, field_name="deny")
             if isinstance(deny, (int, str)) and
             str(deny).strip().lower() in _TRUE_WORDS | _FALSE_WORDS
             else None)
        try:
            setf(self, "quality", _parse_quality(self.quality))
        except ValueError:
            pass  # invalid quality stays invalid; see context
        for name in ("rpm", "rpd", "tpm", "tokens_per_day"):
            value = getattr(self, name)
            # Invalid quota stays invalid (-1 sentinel) so
            # headroom fails closed, never unlimited.
            if value is not None and not (
                    isinstance(value, int)
                    and not isinstance(value, bool)
                    and 0 < value <= 10 ** 9):
                setf(self, name, -1)
        for name in ("neurons_per_1k_in", "neurons_per_1k_out"):
            value = getattr(self, name)
            try:
                rate = float(value)
            except (TypeError, ValueError, OverflowError):
                rate = -1.0
            setf(self, name, rate if math.isfinite(rate)
                 and 0.0 <= rate <= 1e9 else -1.0)

    def to_dict(self) -> dict:
        # Re-sanitise: a frozen spec mutated after
        # construction must not echo corrupt fields.
        self.__post_init__()
        try:
            context = _parse_context(self.context)
        except ValueError:
            context = 1
        try:
            quality = _parse_quality(self.quality)
        except ValueError:
            quality = 0.0
        return {"id": self.id, "roles": [r.value for r in self.roles],
                "context": context,
                "modalities": list(self.modalities),
                "tools": self.tools,
                "tools_required": self.tools_required,
                "deny_compatible": self.deny_compatible,
                "reasoning_mandatory": self.reasoning_mandatory,
                "structured": self.structured,
                "quality": quality, "seed": self.seed,
                "rpm": self.rpm, "rpd": self.rpd, "tpm": self.tpm,
                "tokens_per_day": self.tokens_per_day}


@dataclass(frozen=True)
class QuotaSpec:
    rpm: Optional[int] = None
    rpd: Optional[int] = None
    tpm: Optional[int] = None
    reset_tz: str = "UTC"       # IANA zone the daily window resets in
    failed_counts: bool = True  # failed attempts burn quota here?
    concurrency: int = 2
    neurons_per_day: Optional[int] = None  # Cloudflare Workers AI

    def __post_init__(self):
        setf = object.__setattr__
        for name in ("rpm", "rpd", "tpm", "neurons_per_day"):
            value = getattr(self, name)
            if value is not None and not (
                    isinstance(value, int)
                    and not isinstance(value, bool)
                    and 0 < value <= 10 ** 9):
                setf(self, name, -1)  # invalid stays fail-closed
        setf(self, "reset_tz", self.reset_tz.strip()[:64]
             if isinstance(self.reset_tz, str)
             and self.reset_tz.strip() else "UTC")
        # "false" must not count failed attempts as quota burn
        # by truthiness; corrupt defaults to counting (safe).
        setf(self, "failed_counts", parse_bool(
            self.failed_counts, default=True,
            field_name="failed_counts"))
        setf(self, "concurrency",
             max(1, min(self.concurrency, 64))
             if isinstance(self.concurrency, int)
             and not isinstance(self.concurrency, bool) else 2)


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    name: str
    base_url: str               # may contain {account_id} template
    auth: str = "bearer"        # bearer | x-api-key | none-local
    # API keys travel in headers only, never URL query (logs).
    key_hint: str = ""          # expected prefix, warning only
    privacy: PrivacyClass = PrivacyClass.PUBLIC_ONLY
    trains_on_data: bool = False
    terms_note: str = ""
    quota: QuotaSpec = field(default_factory=QuotaSpec)
    quirks: Sequence[str] = ()
    models: Sequence[ModelSpec] = ()
    needs_key: bool = True
    catalogue_path: str = "/models"
    poll_hours: int = 24

    def __post_init__(self):
        setf = object.__setattr__
        setf(self, "id", self.id.strip().lower()[:128]
             if isinstance(self.id, str) else "")
        setf(self, "name", self.name.strip()[:128]
             if isinstance(self.name, str) and self.name.strip()
             else self.id)
        # Panel-safe base_url: userinfo/query/fragment never
        # survive construction (template path placeholders do).
        url = self.base_url.strip()[:2048] \
            if isinstance(self.base_url, str) else ""
        parsed = urlparse(url)
        if parsed.scheme in ("https", "http") and parsed.hostname:
            host = parsed.hostname.lower().rstrip(".")
            try:
                port = parsed.port
            except ValueError:
                port = None
            netloc = f"[{host}]" if ":" in host else host
            if port:
                netloc += f":{port}"
            url = f"{parsed.scheme}://{netloc}{parsed.path or ''}"
        else:
            url = ""
        setf(self, "base_url", url.rstrip("/"))
        _auth = self.auth.strip().lower() \
            if isinstance(self.auth, str) else ""
        # Legacy "query" auth meant key-in-URL: never honoured.
        # It maps to the x-api-key header form providers accept.
        if _auth == "query":
            _auth = "x-api-key"
        setf(self, "auth", _auth if _auth in
             ("bearer", "x-api-key", "none-local") else "bearer")
        setf(self, "key_hint", self.key_hint.strip()[:64]
             if isinstance(self.key_hint, str) else "")
        privacy = self.privacy
        if isinstance(privacy, str) and not isinstance(
                privacy, PrivacyClass):
            try:
                privacy = PrivacyClass(privacy.strip().lower())
            except ValueError:
                privacy = PrivacyClass.PUBLIC_ONLY
        elif not isinstance(privacy, PrivacyClass):
            privacy = PrivacyClass.PUBLIC_ONLY
        setf(self, "privacy", privacy)
        setf(self, "trains_on_data", parse_bool(
            self.trains_on_data, default=True,
            field_name="trains_on_data"))
        setf(self, "terms_note", self.terms_note[:1000]
             if isinstance(self.terms_note, str) else "")
        if not isinstance(self.quota, QuotaSpec):
            setf(self, "quota", QuotaSpec())
        raw_quirks = (self.quirks,) if isinstance(
            self.quirks, str) else self.quirks
        quirks = []
        if isinstance(raw_quirks, (list, tuple, set, frozenset)):
            for quirk in list(raw_quirks)[:128]:
                if isinstance(quirk, str) and quirk.strip() \
                        and quirk.strip()[:64] not in quirks:
                    quirks.append(quirk.strip()[:64])
        if len(quirks) > 32:
            # Hard-rule quirks are never the ones truncated
            # away: 32 junk quirks ahead of the OpenRouter
            # free/deny pair used to silently drop the pair
            # and with it the routing-side hard rules.
            hard = [q for q in quirks if q in (
                "free_suffix_models", "data_collection_deny")]
            rest = [q for q in quirks if q not in hard]
            quirks = (hard + rest)[:32]
        setf(self, "quirks", tuple(quirks))
        models = []
        if isinstance(self.models, (list, tuple)):
            seen = set()
            for model in list(self.models)[:10000]:
                if isinstance(model, ModelSpec) and model.id \
                        and model.id not in seen:
                    seen.add(model.id)
                    models.append(model)
        setf(self, "models", tuple(models))
        setf(self, "needs_key", parse_bool(
            self.needs_key, default=True, field_name="needs_key"))
        setf(self, "catalogue_path",
             self.catalogue_path[:256]
             if isinstance(self.catalogue_path, str)
             and self.catalogue_path.startswith("/")
             and not self.catalogue_path.startswith("//")
             and ".." not in self.catalogue_path
             and "\\" not in self.catalogue_path
             and "%" not in self.catalogue_path
             and not any(ord(c) <= 0x20 for c in self.catalogue_path)
             and "?" not in self.catalogue_path
             and "#" not in self.catalogue_path else "/models")
        setf(self, "poll_hours",
             max(1, min(self.poll_hours, 720))
             if isinstance(self.poll_hours, int)
             and not isinstance(self.poll_hours, bool) else 24)

    def model(self, model_id: str) -> Optional[ModelSpec]:
        for m in self.models:
            if m.id == model_id:
                return m
        return None

    def models_for(self, role: Role) -> List[ModelSpec]:
        # ANSWER rides executor-capable models with its own
        # deadline/token budget; no separate seed list to rot.
        if role is Role.ANSWER:
            # ANSWER is plain chat: a tool-only executor model
            # must never ride this list into an answer route.
            return [m for m in self.models
                    if m.tools_required is not True
                    and (Role.EXECUTOR in m.roles
                         or Role.ANSWER in m.roles)]
        return [m for m in self.models if role in m.roles]

    def resolve_base_url(self, config: Optional[Dict[str, str]] = None) -> str:
        """Resolve every ``{placeholder}`` or refuse typed.

        A provider whose template cannot be fully resolved is
        not ready: returning the literal ``{account_id}`` URL
        made it look keyed/routable and would have sent the
        key + payload to a nonsense path.  This is general --
        any provider template, not one provider's quirk."""
        url = self.base_url if isinstance(self.base_url, str) \
            else ""
        placeholders = template_placeholders(url)
        # Stray/malformed braces are a template too, just a
        # broken one: never let them reach a request URL.
        _stripped = _TEMPLATE_RE.sub("", url)
        if "{" in _stripped or "}" in _stripped:
            raise ProviderConfigError(
                "malformed_url_template",
                f"{self.name} is not ready: its endpoint URL "
                "template is malformed; no request was sent",
                provider_id=self.id)
        config = config or {}
        for key in placeholders:
            value = config.get(key)
            if value is None or value == "":
                if key == "account_id":
                    raise ProviderConfigError(
                        "missing_account_id",
                        f"{self.name} is not ready: an API key "
                        "alone is not enough, the account id is "
                        "missing. Set router.cloudflare_account_id "
                        "in Settings, then run Test; no request "
                        "was sent",
                        provider_id=self.id, placeholder=key)
                raise ProviderConfigError(
                    "unresolved_url_template",
                    f"{self.name} is not ready: its endpoint "
                    f"needs a {{{key}}} value that is not "
                    "configured; no request was sent",
                    provider_id=self.id, placeholder=key)
            if not valid_template_value(value):
                if key == "account_id":
                    raise ProviderConfigError(
                        "invalid_account_id",
                        f"{self.name} is not ready: the "
                        "configured account id is malformed "
                        "(letters, digits, '-' and '_' only, "
                        f"max {MAX_TEMPLATE_VALUE_CHARS} chars, "
                        "no spaces or URL characters). Fix "
                        "router.cloudflare_account_id in "
                        "Settings, then run Test; no request "
                        "was sent",
                        provider_id=self.id, placeholder=key)
                raise ProviderConfigError(
                    "invalid_url_template_value",
                    f"{self.name} is not ready: the configured "
                    f"{{{key}}} value is malformed; no request "
                    "was sent",
                    provider_id=self.id, placeholder=key)
            url = url.replace("{" + key + "}", value)
        if "{" in url or "}" in url:  # defence in depth
            raise ProviderConfigError(
                "unresolved_url_template",
                f"{self.name} is not ready: its endpoint URL "
                "template is unresolved; no request was sent",
                provider_id=self.id)
        return url.rstrip("/")

    def to_dict(self) -> dict:
        """Panel-safe view: no keys, ever (there are none here)."""
        self.__post_init__()
        if isinstance(self.quota, QuotaSpec):
            self.quota.__post_init__()
        return {
            "id": self.id, "name": self.name,
            "base_url": self.base_url, "auth": self.auth,
            "privacy": self.privacy.value,
            "trains_on_data": self.trains_on_data,
            "terms_note": self.terms_note,
            "needs_key": self.needs_key,
            "quirks": list(self.quirks),
            "quota": {"rpm": self.quota.rpm, "rpd": self.quota.rpd,
                      "tpm": self.quota.tpm,
                      "reset_tz": self.quota.reset_tz,
                      "failed_counts": self.quota.failed_counts,
                      "concurrency": self.quota.concurrency,
                      "neurons_per_day": self.quota.neurons_per_day},
            "models": [m.to_dict() for m in self.models],
        }


# Roles that can answer chat. Embeddings (and rerankers, which
# are never registered as models) help memory search; their
# presence must never count as chat/keyed-chat availability.
CHAT_ROLES = frozenset({
    Role.PLANNER, Role.EXECUTOR, Role.ANSWER, Role.CODER,
    Role.CLASSIFIER, Role.VISION})


def _model_role_values(model: Any) -> set:
    roles = (_row_get(model, "roles") if isinstance(model, dict)
             else getattr(model, "roles", None)) or ()
    if isinstance(roles, (str, Role)):
        roles = (roles,)
    if not isinstance(roles, (list, tuple, set, frozenset)):
        return set()
    values = set()
    for role in list(roles)[:32]:
        if isinstance(role, Role):
            values.add(role.value)
        elif isinstance(role, str) and len(role) <= 64:
            values.add(role.strip().lower())
        # Non-string role objects are never str()-ified into
        # evidence (or into a log via a secret-bearing repr).
    return values


def _row_get(row, name, default=None):
    if not isinstance(row, dict):
        return default
    for key, value in row.items():
        if _canon(key) == _canon(name):
            return value
    return default


def _row_has(row, name) -> bool:
    return isinstance(row, dict) and any(
        _canon(k) == _canon(name) for k in row)


def _row_blocked(row: dict) -> bool:
    """Config-error / not-ready rows are never available,
    however good their model list looks."""
    if _row_get(row, "config_error"):
        return True
    if _row_has(row, "ready") and _row_get(row, "ready") is not True:
        return True
    return False


def _flag_corrupt(row: dict, name: str) -> bool:
    value = _row_get(row, name)
    return value is not None and not isinstance(value, bool)


def model_has_chat_role(model: Any) -> bool:
    return bool(_model_role_values(model)
                & {r.value for r in CHAT_ROLES})


def model_has_embedding_role(model: Any) -> bool:
    return Role.EMBEDDINGS.value in _model_role_values(model)


def spec_has_chat_model(spec: Any) -> bool:
    return any(model_has_chat_role(m)
               for m in getattr(spec, "models", ()) or ())


def spec_has_embedding_model(spec: Any) -> bool:
    return any(model_has_embedding_role(m)
               for m in getattr(spec, "models", ()) or ())


def row_is_local(row: Any) -> bool:
    if not isinstance(row, dict):
        return False
    pid = str(_row_get(row, "id") or "")
    key = _row_get(row, "key") if isinstance(
        _row_get(row, "key"), dict) else {}
    return (pid.startswith("local-")
            or _row_get(row, "needs_key") is False
            or _row_get(key, "state") in ("local", "local_absent"))


def _row_probing(row: Any) -> bool:
    status = _row_get(row, "status") if isinstance(row, dict) else None
    return isinstance(status, str) and status.strip().lower() \
        in ("probing", "not_probed", "error")


def _model_is_seed(model: Any) -> bool:
    if isinstance(model, dict):
        # A missing seed flag on a legacy row is a listed
        # model, not a placeholder; only an explicit seed
        # marker makes it placeholder evidence.
        return _row_get(model, "seed") is True
    return getattr(model, "seed", True) is True


def row_chat_available(row: Any) -> bool:
    """Chat evidence in a provider view row.

    Model evidence decides whenever a models list is present:
    an explicit ``chat_available`` flag cannot upgrade an
    embed/rerank-only, empty, or seed-placeholder-only list,
    and ``chat_available is False`` is never upgraded. A
    local row needs a non-seed (detected/configured) chat
    model; a bare ``local_present is True`` presence claim
    with no chat-model evidence is unknown, not chat-ready
    (audit-probe23 -- the legacy doctor-row contract that
    trusted presence alone is retired). Probing/not-probed/
    error rows are unknown likewise. Only a row with no
    models list at all may rely on an explicit
    ``chat_available is True`` producer assertion (e.g. a
    row synthesised from an already chat-filtered keyed
    list); presence alone never suffices."""
    if not isinstance(row, dict) or _row_probing(row) \
            or _row_blocked(row) \
            or _flag_corrupt(row, "chat_available"):
        return False
    if _row_get(row, "chat_available") is False:
        return False
    models = _row_get(row, "models")
    if isinstance(models, list):
        chat = [m for m in models[:10000]
                if model_has_chat_role(m)]
        if not chat:
            return False
        if row_is_local(row):
            if _row_get(row, "local_present") is not None \
                    and _row_get(row, "local_present") is not True:
                return False
            # Seed placeholders are not detection: presence
            # plus a placeholder is still no chat evidence.
            return any(not _model_is_seed(m) for m in chat)
        return True
    if _row_get(row, "chat_available") is True:
        return not (row_is_local(row)
                    and _row_get(row, "local_present") is not None
                    and _row_get(row, "local_present") is not True)
    return False


def row_keyed_chat(row: Any) -> bool:
    """Row counts as a keyed/detected CHAT provider.

    Local: chat-detected only (embed/rerank/unknown never).
    Cloud: a saved key, unless the row's own evidence says
    chat is unavailable or its models are embed-only."""
    if not isinstance(row, dict) or not _row_get(row, "id"):
        return False
    # Saved-but-not-ready (unresolved endpoint template, e.g.
    # Cloudflare without account id) is never keyed chat.
    if _row_blocked(row) or _flag_corrupt(row, "chat_available"):
        return False
    _key = _row_get(row, "key") if isinstance(
        _row_get(row, "key"), dict) else {}
    if _row_get(_key, "state") == "not_ready":
        return False
    if row_is_local(row):
        return row_chat_available(row)
    key = _row_get(row, "key") if isinstance(
        _row_get(row, "key"), dict) else {}
    if _row_get(key, "saved") is not True:
        return False
    if _row_get(row, "chat_available") is not True \
            and not isinstance(_row_get(row, "models"), list):
        # "false"/missing availability with no model evidence
        # is unknown, not keyed chat.
        return False
    if _row_get(row, "chat_available") is False:
        return False
    models = _row_get(row, "models")
    if isinstance(models, list):
        return any(model_has_chat_role(m) for m in models)
    return True


def _m(mid, roles, ctx=131072, modalities=("text",), quality=0.6,
       tools=True, tools_required=False, deny_compatible=None,
       reasoning_mandatory=False, rpm=None, rpd=None,
       tpm=None, tokens_per_day=None,
       neurons_in=0.0, neurons_out=0.0):
    return ModelSpec(mid, tuple(roles), ctx, tuple(modalities),
                     tools=tools, tools_required=tools_required,
                     deny_compatible=deny_compatible,
                     reasoning_mandatory=reasoning_mandatory,
                     quality=quality, rpm=rpm, rpd=rpd,
                     tpm=tpm, tokens_per_day=tokens_per_day,
                     neurons_per_1k_in=neurons_in,
                     neurons_per_1k_out=neurons_out)


# Cloudflare frontier models requiring paid billing: hard blocklist.
CLOUDFLARE_PAID_BLOCKLIST = ("glm-5.3", "deepseek-v4", "kimi",
                             "inkling-2")
LOCAL_MODEL_TIERS = (
    (32, "qwen3.8:27b", 32768), (24, "gemma4:26b", 32768),
    (16, "qwen3.5:9b", 16384), (8, "qwen3.5:4b", 8192))
LOCAL_EMBEDDING_MODELS = ("embeddinggemma-2", "qwen3-embedding",
                          "bge-m3")
LOCAL_RERANKER = "qwen3-reranker"
# P0: personal data NEVER goes to NVIDIA (trial terms + recording),
# no toggle can unlock it. Same for secret everywhere cloud.
PERSONAL_HARD_BLOCK = frozenset({"nvidia"})


# Groq is intentionally not a JARVIS provider (owner decision
# 2026-12-20): no seed, no key UI, existing groq config ignored.
# Seed registry. NVIDIA role winners are the verified free-endpoint
# probe of 2026-12-17/18; other providers carry conservative seeds
# that the lifecycle engine re-verifies against the live catalogue
# before trusting. Local slots ship empty of model ids: the model
# is whatever onboarding/hardware tuning installed, discovered via
# the local catalogue endpoint.
SEED_PROVIDERS: List[ProviderSpec] = [
    ProviderSpec(
        id="nvidia", name="NVIDIA NIM (free trial)",
        base_url="https://integrate.api.nvidia.com/v1",
        auth="bearer", key_hint="nvapi-",
        privacy=PrivacyClass.PUBLIC_ONLY, trains_on_data=True,
        terms_note=("Trial/prototyping only. Input and output are "
                    "recorded to improve NVIDIA products, so personal "
                    "data stays off NVIDIA unless you allow it."),
        quota=QuotaSpec(rpm=40, rpd=None, reset_tz="UTC",  # no published daily cap
                        failed_counts=True, concurrency=2),
        quirks=("reasoning_effort_per_model",
                "named_tool_choice_unenforced",
                "input_type_embeddings",
                "catalogue_overreports",
                "chat_template_thinking_off", "degraded_400"),
        models=[
            # Verified live 2026-12-20 with a real key (see
            # research real-nvidia-test): lightning is the fast
            # winner, ultra was DEGRADED, bolt/minimax/kimi timed
            # out >120s, GLM/Qwen correct but 64-77s queue.
            _m("nvidia/nemotron-3.5-lightning-30b-a3b",
               [Role.CLASSIFIER, Role.EXECUTOR, Role.PLANNER,
                Role.CODER],
               1048576, quality=0.9),
            # Image 503 live, text ok. Measured 2026-12-20
            # language eval: Super-VL is the only fast free
            # route that answers Hinglish/Marathi (both
            # scripts) correctly; Lightning garbles them.
            # ANSWER role + router Indic bonus use it there.
            _m("nvidia/nemotron-3.5-super-vl-120b-a12b",
               [Role.VISION, Role.ANSWER], 1048576,
               ("text", "image", "video"), 0.85),
            _m("qwen/qwen4-35b-a3b",
               [Role.CODER, Role.PLANNER, Role.VISION,
                Role.ANSWER],
               1048576, ("text", "image"), quality=0.88),
            # Demoted 2026-12-22 (round15 live probe): exact
            # answer but 49s latency -- outside executor/
            # answer deadlines, so planner/coder only (their
            # budgets can absorb the queue), quality cut.
            _m("z-ai/glm-5.3-flash",
               [Role.PLANNER, Role.CODER], 1048576,
               ("text", "image"), 0.45),
            _m("nvidia/nemotron-3-ultra-550b-a55b",
               [Role.PLANNER], 1048576, quality=0.4),
            _m("minimaxai/minimax-m3.1-flash",
               [Role.CODER, Role.VISION], 1048576,
               ("text", "image"), 0.5),
            _m("moonshotai/kimi-k3.1-pro",
               [Role.CODER, Role.PLANNER], 1048576, quality=0.5),
            # Demoted 2026-12-22: timed out >90s on an exact-
            # word probe (and >120s in the earlier probe) --
            # no interactive role can use it, so it carries
            # no roles until a live canary proves otherwise.
            _m("nvidia/nemotron-3.5-bolt-e4b",
               [], 65536, quality=0.1),
            _m("poolside/laguna-xs-2.1", [Role.CODER], 262144,
               quality=0.7),
            # No EMBEDDINGS role: live 2026-12-28 rerun,
            # embed-1b/8b 400 DEGRADED, embed-qa-4 and
            # arctic-embed-l 404 for this account. Seeding
            # the role made public-embeddings select a dead
            # function; local/Cloudflare embeddings carry
            # until a live canary proves an NVIDIA route.
            _m("nvidia/nemotron-3.5-embed-1b", [],
               10240, ("text", "image"), 0.1, tools=False),
        ]),
    ProviderSpec(
        id="gemini", name="Google Gemini (free tier)",
        base_url=("https://generativelanguage.googleapis.com"
                  "/v1beta/openai"),
        auth="bearer",
        privacy=PrivacyClass.PUBLIC_ONLY, trains_on_data=True,
        terms_note=("Unpaid tier may improve Google products and "
                    "human reviewers may read it; public only. "
                    "Never link billing. Per-model quotas, reset "
                    "midnight Pacific (Dec 2026 report)."),
        quota=QuotaSpec(rpm=None, rpd=None,
                        reset_tz="America/Los_Angeles",
                        failed_counts=True, concurrency=2),
        quirks=("reasoning_effort_per_model",
                "silent_reroute_detect"),
        models=[
            _m("gemini-3.5-flash-lite",
               [Role.EXECUTOR, Role.CLASSIFIER, Role.VISION],
               1048576, ("text", "image"), quality=0.85,
               rpm=15, rpd=500, tpm=250000),
            _m("gemini-helium", [Role.PLANNER, Role.CODER],
               1048576, ("text", "image"), quality=0.92,
               rpm=5, rpd=20, tpm=250000),
            _m("gemini-3.8-flash",
               [Role.PLANNER, Role.CODER, Role.EXECUTOR],
               1048576, ("text", "image"), quality=0.88,
               rpm=5, rpd=20, tpm=250000),
            _m("gemma-4-31b-it", [Role.CLASSIFIER, Role.EXECUTOR],
               262144, ("text", "image"), quality=0.72,
               rpm=30, rpd=14400, tpm=16000),
            _m("gemma-4-26b-a4b-it",
               [Role.CLASSIFIER, Role.EXECUTOR],
               262144, ("text", "image"), quality=0.70,
               rpm=30, rpd=14400, tpm=16000),
        ]),
    ProviderSpec(
        id="cloudflare", name="Cloudflare Workers AI",
        base_url=("https://api.cloudflare.com/client/v4/accounts"
                  "/{account_id}/ai/v1"),
        auth="bearer",
        privacy=PrivacyClass.PERSONAL_OK, trains_on_data=False,
        terms_note=("No training on Customer Content, zero "
                    "retention standard inference. No AI Gateway "
                    "(logs prompts). Account id + API token. "
                    "Paid frontier models blocklisted."),
        quota=QuotaSpec(rpm=300, rpd=None, reset_tz="UTC",
                        failed_counts=False, concurrency=2,
                        neurons_per_day=10000),
        quirks=("account_id_in_url", "neuron_ledger",
                "paid_frontier_blocklist"),
        models=[
            _m("@cf/google/gemma-4-26b-a4b-it",
               [Role.PLANNER, Role.EXECUTOR, Role.VISION],
               262144, ("text", "image"), quality=0.84,
               neurons_in=4.0, neurons_out=25.0),
            _m("@cf/zai-org/glm-4.7-flash",
               [Role.EXECUTOR, Role.CLASSIFIER],
               131072, quality=0.78,
               neurons_in=4.5, neurons_out=27.0),
            _m("@cf/openai/gpt-oss-120b",
               [Role.PLANNER, Role.CODER],
               131072, quality=0.82,
               neurons_in=12.0, neurons_out=75.0),
            _m("@cf/meta/llama-3.1-8b-instruct-fp8-fast",
               [Role.CLASSIFIER], quality=0.62,
               neurons_in=4.0, neurons_out=24.0),
            _m("@cf/meta/llama-3.3-70b-instruct-fp8-fast",
               [Role.PLANNER], 24576, quality=0.45,
               neurons_in=26.0, neurons_out=204.0),
            _m("@cf/google/embeddinggemma-2", [Role.EMBEDDINGS],
               8192, ("text", "image"), quality=0.8, tools=False,
               neurons_in=0.154),
            _m("@cf/baai/bge-m3", [Role.EMBEDDINGS], 8192,
               quality=0.75, tools=False, neurons_in=1.075),
        ]),
    ProviderSpec(
        id="openrouter", name="OpenRouter (free models)",
        base_url="https://openrouter.ai/api/v1",
        auth="bearer", key_hint="sk-or-",
        privacy=PrivacyClass.PUBLIC_ONLY, trains_on_data=True,
        terms_note=("Upstream free hosts may retain/train "
                    "(privacy unknown): public-only, "
                    "data_collection=deny on every request. "
                    "Failed attempts count against 50/day."),
        quota=QuotaSpec(rpm=20, rpd=50, reset_tz="UTC",
                        failed_counts=True, concurrency=1),
        quirks=("free_suffix_models", "data_collection_deny",
                "openrouter_reasoning_none"),
        models=[
            # Deny compatibility measured live under the
            # exact JARVIS payload (data_collection=deny):
            # NVIDIA-hosted and Intellect endpoints refuse
            # deny (404 data policy, re-verified 2026-12-22
            # on lightning:free), so they are seeded
            # deny_compatible=False and routing/adapter
            # refuse them fail-closed -- selecting one
            # would only burn the 50/day quota on a 404.
            # Google/Gemma endpoints pass deny (429 shared
            # pool under deny = endpoint matched, rate
            # limited), Z-AI/GLM passes deny but refuses
            # reasoning=none (reasoning mandatory), and
            # ScaleDown toolcall below served under deny.
            # Their non-OR routes (NVIDIA direct) are
            # unaffected; deny is never weakened.
            _m("nvidia/nemotron-3.5-lightning:free",
               [Role.CLASSIFIER, Role.EXECUTOR, Role.PLANNER,
                Role.CODER], 1048576, quality=0.9,
               deny_compatible=False),
            _m("nvidia/nemotron-3.5-super-vl:free",
               [Role.VISION, Role.ANSWER], 1048576,
               ("text", "image"), 0.85, deny_compatible=False),
            _m("nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
               [Role.CLASSIFIER], quality=0.35,
               deny_compatible=False),
            _m("google/gemma-4-26b-a4b-it:free",
               [Role.EXECUTOR, Role.CLASSIFIER], 262144,
               ("text", "image"), quality=0.72,
               deny_compatible=True),
            _m("prime-intellect/intellect-4:free",
               [Role.PLANNER, Role.CODER], 262144, quality=0.6,
               deny_compatible=False),
            _m("z-ai/glm-5.3:free",
               [Role.CODER, Role.PLANNER], quality=0.6,
               deny_compatible=True, reasoning_mandatory=True),
            _m("google/gemma-4-31b-it:free",
               [Role.PLANNER, Role.EXECUTOR], quality=0.6,
               deny_compatible=True),
            _m("nvidia/nemotron-3-ultra-550b-a55b:free",
               [Role.PLANNER], 1048576, quality=0.4,
               deny_compatible=False),
            # Verified live 2026-12-22: first
            # data_collection=deny success on OpenRouter.
            # Tool-role only by construction -- without a
            # tools array it 400s, with one it returned an
            # exact tool call in 0.81s at cost 0.  Seeded
            # EXECUTOR + tools_required so routing, ANSWER
            # lists, key probes and the adapter all refuse
            # to send it plain chat.  Context unprobed, so
            # seeded conservatively.
            # Round15 live probe: with tools present but no
            # call needed it forced a call and invented an
            # argument -- only ever send it a request where a
            # tool call is truly required.
            _m("scaledown/toolcall:free",
               [Role.EXECUTOR], 32768, quality=0.65,
               tools_required=True, deny_compatible=True),
            # scaledown/toolcall-fast:free removed 2026-12-28:
            # absent from live free catalogue, 404 "unavailable
            # for free, paid version available" -- seeding it
            # would burn quota on a paid upsell.
        ]),
    ProviderSpec(
        id="sambanova", name="SambaNova (free, no card linked)",
        base_url="https://api.sambanova.ai/v1",
        auth="bearer",
        privacy=PrivacyClass.PUBLIC_ONLY, trains_on_data=True,
        terms_note=("Free table only, never link a card. Preview "
                    "models. DPA 30-day retention: public-only. "
                    "20 RPD per model."),
        quota=QuotaSpec(rpm=20, rpd=None, reset_tz="UTC",
                        failed_counts=True, concurrency=1),
        quirks=("no_payment_method_guard",),
        models=[
            _m("gpt-oss-120b", [Role.PLANNER, Role.CODER],
               131072, quality=0.8, rpm=20, rpd=20,
               tokens_per_day=200000),
            _m("gemma-4-31B-it", [Role.VISION, Role.EXECUTOR],
               262144, ("text", "image"), quality=0.74,
               rpm=20, rpd=20, tokens_per_day=200000),
        ]),
    ProviderSpec(
        id="local-llamacpp", name="Local model (llama.cpp)",
        base_url="http://127.0.0.1:8080/v1",
        auth="none-local", needs_key=False,
        privacy=PrivacyClass.LOCAL, trains_on_data=False,
        terms_note=("On this machine. Personal and secret data "
                    "default here. Model is picked by hardware "
                    "tuning and discovered from the local server."),
        quota=QuotaSpec(concurrency=1),
        quirks=("sleep_idle_unload",),
        models=[
            _m("local", [Role.PLANNER, Role.EXECUTOR, Role.CODER,
                         Role.CLASSIFIER], 32768, quality=0.7),
            _m("local-embed", [Role.EMBEDDINGS], 8192, quality=0.7,
               tools=False),
        ]),
    ProviderSpec(
        id="local-ollama", name="Local model (Ollama)",
        base_url="http://127.0.0.1:11434/v1",
        auth="none-local", needs_key=False,
        privacy=PrivacyClass.LOCAL, trains_on_data=False,
        terms_note=("On this machine, day-1 local runtime. Context "
                    "is raised above Ollama's small default by the "
                    "runtime config, not assumed here."),
        quota=QuotaSpec(concurrency=1),
        quirks=("keep_alive_short", "max_loaded_1"),
        models=[
            _m("local", [Role.PLANNER, Role.EXECUTOR, Role.CODER,
                         Role.CLASSIFIER, Role.VISION], 32768,
               ("text", "image"), 0.7),
            _m("local-embed", [Role.EMBEDDINGS], 8192, quality=0.7,
               tools=False),
        ]),
]


class ProviderRegistry:
    """Config-driven registry; profile settings can add custom
    providers and override base URLs / account ids, never keys."""

    def __init__(self, providers: Optional[Sequence[ProviderSpec]] = None,
                 settings: Optional[Dict[str, Any]] = None) -> None:
        self._providers: Dict[str, ProviderSpec] = {}
        for p in list(providers if providers is not None
                      else SEED_PROVIDERS)[:128]:
            if not isinstance(p, ProviderSpec) \
                    or not isinstance(p.id, str):
                continue
            _host = (urlparse(p.base_url).hostname or "") \
                .lower().rstrip(".") \
                if isinstance(p.base_url, str) else ""
            if provider_identity_has(
                    "groq", p.id, getattr(p, "name", ""),
                    p.base_url if isinstance(p.base_url, str)
                    else "") or _host == "groq.com" \
                    or _host.endswith(".groq.com"):
                continue  # removed provider: ignore legacy config
            if p.id in self._providers:
                # A duplicate id must never silently replace an
                # earlier (seed) provider's host/privacy class
                # with a later spec of the same name.
                continue
            self._providers[p.id] = p
        # Migration-safe: strip any existing groq settings/pins so
        # an old profile loads cleanly without resurrecting it.
        raw_settings = settings if isinstance(settings, dict) \
            else {}
        def _setting_ok(k, v):
            key = _canon(k)
            if key == "router_allow_personal_nvidia":
                return False
            if "groq" in key.replace("_", ""):
                return False
            values = v if isinstance(v, (list, tuple, set)) else [v]
            for item in values:
                if isinstance(item, str):
                    folded = _canon(item)
                    if folded == "groq" or folded.startswith(
                            "groq_"):
                        return False
            return True
        self.settings = {k: v for k, v in raw_settings.items()
                         if _setting_ok(k, v)}
        customs = self.settings.get("router.custom_providers",
                                    []) or []
        if isinstance(customs, (list, tuple)):
            for custom in list(customs)[:64]:
                if not isinstance(custom, dict):
                    continue
                if str(custom.get("id", "")).strip().lower() \
                        == "groq":
                    continue
                try:
                    self.add_custom(custom)
                except (ValueError, KeyError, TypeError):
                    continue  # invalid stored custom never blocks boot

    def add_custom(self, cfg: Dict[str, Any]) -> ProviderSpec:
        """User-added OpenAI-compatible endpoint. Defaults to
        public-only until the user classifies it otherwise.

        The spec is validated strictly: a corrupt stored custom
        provider must fail here (and be skipped at boot), never
        enter routing with a NaN quality poisoning scores, a
        bare-string modality char-split into nonsense, a
        ``"false"`` string read as True, duplicate model ids
        shadowing each other, or a base URL smuggling
        credentials/query past the host checks."""
        if not isinstance(cfg, dict):
            raise ValueError("custom provider config must be a dict")
        # Canonical config-key identity: trainsOnData /
        # baseUrl / needsKey spellings carry the same meaning
        # as their snake_case forms, never silently default.
        cfg = {_canon(k): v for k, v in cfg.items()
               if isinstance(k, str)}
        raw_id = cfg.get("id")
        if not isinstance(raw_id, str):
            raise ValueError("bad provider id")
        pid = raw_id.strip().lower()
        if provider_identity_has(
                "groq", pid, str(cfg.get("name", "")),
                cfg.get("base_url", "")
                if isinstance(cfg.get("base_url", ""), str)
                else ""):
            raise ValueError("groq is not a JARVIS provider")
        if not _PROVIDER_ID_RE.match(pid) or pid == "local" \
                or pid.startswith("local-"):
            # "local"/"local-*" are reserved: routing, pins and
            # presence checks read that prefix as an on-machine
            # server, so a cloud endpoint must not claim it.
            raise ValueError(f"bad provider id: {pid!r}")
        if pid in self._providers:
            raise ValueError(f"duplicate provider id: {pid!r}")
        raw_privacy = cfg.get("privacy", "public")
        privacy = raw_privacy if isinstance(
            raw_privacy, PrivacyClass) else PrivacyClass(
                str(raw_privacy).strip().lower())
        parsed, host = _validate_base_url(cfg.get("base_url", ""))
        if host == "groq.com" or host.endswith(".groq.com"):
            raise ValueError("groq is not a JARVIS provider")
        trains = parse_bool(cfg.get("trains_on_data", False),
                            field_name="trains_on_data")
        if privacy is PrivacyClass.LOCAL \
                and host not in _LOOPBACK_HOSTS:
            privacy = PrivacyClass.PUBLIC_ONLY
        if host == "nvidia.com" or host.endswith(".nvidia.com") \
                or provider_identity_has(
                    "nvidia", pid, str(cfg.get("name", "")),
                    str(cfg.get("base_url", ""))):
            # Personal data never goes to NVIDIA, whatever the
            # custom entry is called or classified as. The
            # root host counts too, not only subdomains, and a
            # proxy path/name claiming NVIDIA is NVIDIA.
            privacy = PrivacyClass.PUBLIC_ONLY
            trains = True
        if trains and privacy is PrivacyClass.PERSONAL_OK:
            # A provider that trains on data cannot also be
            # classified no-train/personal-ok; the training
            # fact wins and personal needs an explicit toggle.
            privacy = PrivacyClass.PUBLIC_ONLY
        quirks_raw = cfg.get("quirks", []) or []
        if isinstance(quirks_raw, str):
            quirks_raw = [quirks_raw]
        if not isinstance(quirks_raw, (list, tuple)) or not all(
                isinstance(q, str) and q.strip()
                for q in quirks_raw):
            raise ValueError("quirks must be a list of strings")
        if len(quirks_raw) > 32:
            raise ValueError("too many quirks")
        quirks = list(dict.fromkeys(
            q.strip()[:64] for q in quirks_raw))
        if host == "openrouter.ai" \
                or host.endswith(".openrouter.ai") \
                or provider_identity_has(
                    "openrouter", pid, str(cfg.get("name", "")),
                    str(cfg.get("base_url", ""))):
            # OpenRouter under any custom name keeps the hard
            # rules: :free models only, data_collection=deny
            # fail-closed, public-only by default.
            privacy = PrivacyClass.PUBLIC_ONLY
            for quirk in ("free_suffix_models",
                          "data_collection_deny"):
                if quirk not in quirks:
                    quirks.append(quirk)
        auth = str(cfg.get("auth", "bearer")).strip().lower()
        if auth == "query":
            raise ValueError(
                "query auth refused: API keys go in the "
                "Authorization/x-api-key header, never the URL")
        if auth not in ("bearer", "x-api-key", "none-local"):
            raise ValueError(f"unsupported auth style: {auth!r}")
        if auth == "none-local" and host not in _LOOPBACK_HOSTS:
            raise ValueError(
                "none-local auth is loopback-only")
        models_raw = cfg.get("models", []) or []
        if not isinstance(models_raw, (list, tuple)) \
                or len(models_raw) > 256:
            raise ValueError("models must be a bounded list")
        models = []
        seen_models = set()
        for m in models_raw:
            if not isinstance(m, dict):
                raise ValueError("each model must be a dict")
            m = {_canon(k): v for k, v in m.items()
                 if isinstance(k, str)}
            raw_mid = m.get("id")
            if not isinstance(raw_mid, str) \
                    or not raw_mid.strip() \
                    or len(raw_mid.strip()) > 256 \
                    or any(ch.isspace() or ord(ch) < 0x20
                           for ch in raw_mid.strip()):
                raise ValueError("bad model id")
            mid = raw_mid.strip()
            if model_id_is_groq(mid):
                raise ValueError("groq is not a JARVIS provider")
            if mid in seen_models:
                raise ValueError(f"duplicate model id: {mid!r}")
            seen_models.add(mid)
            roles_raw = m.get("roles", ["executor"])
            if isinstance(roles_raw, (str, Role)):
                roles_raw = [roles_raw]
            if not isinstance(roles_raw, (list, tuple)):
                raise ValueError("roles must be a list")
            roles = list(dict.fromkeys(
                r if isinstance(r, Role)
                else Role(str(r).strip().lower())
                for r in roles_raw))
            context = _parse_context(m.get("context", 32768))
            quality = _parse_quality(m.get("quality", 0.5))
            modalities_raw = m.get("modalities", ["text"])
            if isinstance(modalities_raw, str):
                modalities_raw = [modalities_raw]
            if not isinstance(modalities_raw, (list, tuple)) \
                    or not modalities_raw:
                raise ValueError(
                    "modalities must be a non-empty list")
            modalities = list(dict.fromkeys(
                str(x).strip().lower() for x in modalities_raw))
            if not set(modalities) <= _KNOWN_MODALITIES:
                raise ValueError(
                    f"unknown modalities: {modalities!r}")
            deny = m.get("deny_compatible")
            if deny is not None:
                deny = parse_bool(deny,
                                  field_name="deny_compatible")
            models.append(ModelSpec(
                id=mid, roles=tuple(roles), context=context,
                modalities=tuple(modalities),
                tools=parse_bool(m.get("tools", True),
                                 field_name="tools"),
                tools_required=parse_bool(
                    m.get("tools_required", False),
                    field_name="tools_required"),
                deny_compatible=deny,
                reasoning_mandatory=parse_bool(
                    m.get("reasoning_mandatory", False),
                    field_name="reasoning_mandatory"),
                quality=quality, seed=False))
        spec = ProviderSpec(
            id=pid, name=str(cfg.get("name", pid))[:128],
            base_url=_clean_url_text(str(cfg["base_url"])),
            auth=auth, privacy=privacy, trains_on_data=trains,
            terms_note=str(cfg.get(
                "terms_note",
                "Custom provider added by you."))[:1000],
            quirks=tuple(quirks), models=tuple(models),
            needs_key=parse_bool(cfg.get("needs_key", True),
                                 field_name="needs_key"))
        self._providers[pid] = spec
        return spec

    def get(self, provider_id: str) -> ProviderSpec:
        try:
            return self._providers[provider_id]
        except KeyError:
            raise KeyError(f"unknown provider: {provider_id!r}")

    def all(self) -> List[ProviderSpec]:
        return list(self._providers.values())

    def ids(self) -> List[str]:
        return list(self._providers)

    def replace_models(self, provider_id: str,
                       models: Sequence[ModelSpec], *,
                       verified_complete: bool = False) -> bool:
        """Lifecycle catalogue truth replaces seed models.
        Duplicate ids keep the first entry: a later duplicate
        must not shadow the catalogue's own spec, and routing
        must never offer the same model as its own fallback.

        Returns True only when the catalogue was applied.
        An empty list clears the catalogue only when the
        caller explicitly asserts a complete/verified source
        (``verified_complete is True``): a plain/corrupt empty
        (failed poll, truncated page, "true"/1 flag) must
        never wipe the seed catalogue into a phantom absence.
        The flag never blesses a corrupt shape: non-list,
        oversized, or any invalid entry is refused whole,
        because applying the valid subset would read an
        incomplete catalogue as complete."""
        spec = self.get(provider_id)
        if not isinstance(models, (list, tuple)) \
                or len(models) > 10000:
            return False
        if not models:
            if verified_complete is not True:
                return False
            self._providers[provider_id] = replace(
                spec, models=())
            return True
        seen, unique = set(), []
        # Auto-update must not smuggle a refused/paid route
        # into the registry: catalogue ids are untrusted, so
        # malformed, Groq and (for OpenRouter/free-suffix
        # providers) non-:free ids refuse the whole replace,
        # leaving the previous catalogue intact.
        _identity = _identity_text(
            spec.id, spec.name,
            spec.base_url if isinstance(spec.base_url, str)
            else "")
        _host = (urlparse(spec.base_url).hostname or "") \
            .lower().rstrip(".") \
            if isinstance(spec.base_url, str) else ""
        _free_only = ("openrouter" in _identity
                      or _host == "openrouter.ai"
                      or _host.endswith(".openrouter.ai")
                      or "free_suffix_models" in (
                          spec.quirks if isinstance(
                              spec.quirks, (tuple, list)) else ()))
        for model in list(models):
            if not isinstance(model, ModelSpec) \
                    or not isinstance(model.id, str) \
                    or not model.id.strip() \
                    or len(model.id) > 256 \
                    or any(c.isspace() or ord(c) < 0x20
                           or ord(c) == 0x7f for c in model.id):
                return False
            if model_id_is_groq(model.id):
                return False
            if _free_only and not is_free_model_id(model.id):
                return False
            if model.id in seen:
                continue
            seen.add(model.id)
            unique.append(model)
        if not unique:
            return False
        self._providers[provider_id] = replace(
            spec, models=tuple(unique))
        return True

    def url_config(self, provider_id: str) -> Dict[str, str]:
        cfg: Dict[str, str] = {}
        account = self.settings.get("router.cloudflare_account_id")
        if account is not None and account != "":
            # Pass the raw value through: resolve_base_url
            # validates it typed (missing vs malformed are
            # different user fixes).  "../", "?", whitespace or
            # oversize shapes are refused there, never trimmed
            # or silently dropped into an unresolved template.
            cfg["account_id"] = account
        override = self.settings.get(
            f"router.{provider_id}_base_url")
        if isinstance(override, str) and override.strip():
            cfg["__base_url__"] = override.strip()
        elif override:
            # A non-string override is corrupt config, not a
            # URL to stringify and trust.
            cfg["__base_url__"] = "\x00invalid"
        return cfg

    def base_url(self, provider_id: str) -> str:
        cfg = self.url_config(provider_id)
        spec = self.get(provider_id)
        if "__base_url__" not in cfg:
            return spec.resolve_base_url(cfg)
        override = cfg["__base_url__"]
        parsed, host = _validate_base_url(
            override, field_name="base_url override")
        seed = urlparse(spec.base_url)
        seed_host = (seed.hostname or "").lower().rstrip(".")
        is_local = provider_id.startswith("local-") \
            or seed_host in _LOOPBACK_HOSTS
        if is_local:
            # Local endpoint may move port/path (a different
            # llama.cpp/Ollama port is legitimate) but must
            # stay loopback: secret data defaults here.
            if host not in _LOOPBACK_HOSTS:
                raise ValueError(
                    "local model endpoint must be loopback-only; "
                    "llama.cpp socket exposure is disabled")
            return _clean_url_text(override)
        # Cloud key must never be pointed at an arbitrary host,
        # a downgraded scheme (key in plaintext), or a
        # nonstandard port on the provider host (a different
        # service may answer there).  A clean path change on
        # the same https host is the only override honoured.
        try:
            seed_port = seed.port
        except ValueError:
            seed_port = None
        default_port = 443 if seed.scheme == "https" else 80
        if host != seed_host or parsed.scheme != seed.scheme \
                or (parsed.port or default_port) \
                != (seed_port or default_port):
            # Never echo the configured override: it may carry
            # a pasted key/credentials into logs and panel.
            raise ValueError(
                "base_url override does not match the provider "
                f"endpoint {seed.scheme}://{seed_host}; "
                "refusing to send key")
        return _clean_url_text(override)

    def config_error(
            self, provider_id: str) -> Optional[ProviderConfigError]:
        """Typed not-ready reason for this provider's endpoint
        configuration, or None when a request URL can be built.

        The single determination every surface shares (routing,
        keyed/ready lists, key status, setup, catalogue poll):
        a saved key with an unresolved/invalid URL template is
        saved-but-not-ready, never keyed-ready.  A clean
        base-url override that needs no template is ready even
        without the templated setting."""
        try:
            self.base_url(provider_id)
        except Exception as exc:
            return self._config_error_for(provider_id, exc)
        return None

    def _config_error_for(self, provider_id, exc):
        if isinstance(exc, ProviderConfigError):
            return exc
        # Other base-url refusals (override host/scheme
        # guards, unknown provider) are config errors too;
        # do not echo the configured value into status
        # surfaces.
        spec = self._providers.get(provider_id)
        if spec is None:
            return ProviderConfigError(
                "unknown_provider",
                "that provider is not configured; no "
                "request was sent",
                provider_id=str(provider_id))
        return ProviderConfigError(
            "invalid_base_url",
            f"{spec.name} is not ready: its configured "
            "endpoint URL was refused; no request was sent",
            provider_id=provider_id)

    def gate(self, provider_id: str,
             sensitivity: Sensitivity):
        """(config_error, privacy_ok) from ONE base-url
        resolution, for the per-decision routing loop.

        config_error() + privacy_allows() + vault.has_key()
        each re-resolved the endpoint URL (19 resolutions
        per decision, suite7 routing flake).  This is the
        same two verdicts computed over a single resolved
        URL -- no gate is skipped or weakened, and nothing
        is cached across decisions, so a settings change
        still takes effect on the next route."""
        if any(name in self.__dict__ for name in (
                "config_error", "privacy_allows", "base_url")):
            # An overridden check is the contract (a config
            # check that explodes must fail closed, never be
            # bypassed by the fused path): delegate to the
            # separate verdicts, same order as routing.
            error = self.config_error(provider_id)
            if error is not None:
                return error, False
            return None, self.privacy_allows(
                provider_id, sensitivity)
        try:
            resolved_url = self.base_url(provider_id)
        except Exception as exc:
            return self._config_error_for(provider_id, exc), \
                False
        return None, self.privacy_allows(
            provider_id, sensitivity,
            _resolved_url=resolved_url)

    def personal_allowed(self, provider_id: str) -> bool:
        """Explicit profile toggle allowing personal data to a
        provider that is public-only by default.  Fail-closed:
        only an unmistakable true (bool True, 1, "true"/"yes"/
        "on"/"1") counts -- the string "false" from a form or
        TOML round-trip must never allow personal data."""
        if provider_id in PERSONAL_HARD_BLOCK or \
                provider_identity_has("nvidia", provider_id):
            return False  # P0 hard block, toggle removed
        _spec = self._providers.get(provider_id) \
            if isinstance(provider_id, str) else None
        if _spec is not None and provider_identity_has(
                "nvidia", _spec.id, _spec.name, _spec.base_url):
            return False
        _wanted = _canon(f"router.allow_personal_{provider_id}")
        _toggle = next(
            (v for k, v in self.settings.items()
             if _canon(k) == _wanted), False)
        if parse_bool(_toggle, default=False,
                      field_name="allow_personal"):
            return True
        allowed = next(
            (v for k, v in self.settings.items()
             if _canon(k) == "router_allow_personal_providers"),
            []) or []
        if isinstance(allowed, str):
            allowed = allowed.split(",")
        if not isinstance(allowed, (list, tuple, set)):
            return False
        names = {_canon(a) for a in allowed
                 if isinstance(a, str)}
        return isinstance(provider_id, str) \
            and _canon(provider_id) in names

    def privacy_allows(self, provider_id: str,
                       sensitivity: Sensitivity,
                       _resolved_url: Optional[str] = None
                       ) -> bool:
        # String sensitivity ("secret" from a panel/API shape)
        # must parse or fail closed: identity checks against
        # the enum let "secret" fall through to personal
        # logic and reach a personal-ok cloud provider.
        if isinstance(sensitivity, str):
            try:
                sensitivity = Sensitivity(_canon(sensitivity))
            except ValueError:
                return False
        if not isinstance(sensitivity, Sensitivity):
            return False
        if provider_id not in self._providers:
            return False
        spec = self.get(provider_id)
        privacy = spec.privacy
        if isinstance(privacy, str):
            try:
                privacy = PrivacyClass(privacy.strip().lower())
            except ValueError:
                privacy = PrivacyClass.PUBLIC_ONLY
        # Mutated/corrupt trains flag: recognised true and
        # unknown both count as trains (fail closed); only a
        # recognised false clears it.
        trains = parse_bool(spec.trains_on_data, default=True,
                            field_name="trains_on_data")
        # Host-bound hard blocks, not id spelling (C-C9).
        try:
            if _resolved_url is None:
                _resolved_url = self.base_url(provider_id)
            host = (urlparse(_resolved_url).hostname
                    or "").lower().rstrip(".")
        except Exception:
            # Unknown host is not a safe host for any class:
            # base_url() raising can be the key-exfiltration
            # guard itself.
            return False
        if provider_identity_has(
                "groq", spec.id, spec.name, _resolved_url) \
                or host == "groq.com" \
                or host.endswith(".groq.com"):
            return False  # refused provider, every class
        if sensitivity is Sensitivity.SECRET:
            return host in _LOOPBACK_HOSTS
        if sensitivity is Sensitivity.PUBLIC:
            return True
        # personal from here on.
        if host == "nvidia.com" or host.endswith(".nvidia.com") \
                or provider_id in PERSONAL_HARD_BLOCK \
                or provider_identity_has(
                    "nvidia", spec.id, spec.name, _resolved_url):
            return False  # never NVIDIA, no toggle unlocks it
        if privacy is PrivacyClass.LOCAL:
            # "Local" classification only counts on loopback;
            # a remote host wearing the label is public-only.
            return host in _LOOPBACK_HOSTS \
                or self.personal_allowed(provider_id)
        if privacy is PrivacyClass.PERSONAL_OK and not trains:
            return True
        # Public-only, or a contradictory personal-ok label on
        # a trains-on-data provider: explicit toggle or nothing.
        return self.personal_allowed(provider_id)
