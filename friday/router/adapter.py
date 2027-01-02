"""OpenAI-compatible adapter with quirk flags (slice 6).

Every provider in the registry speaks (a dialect of) the OpenAI
chat/embeddings shape, including Gemini's OpenAI-compatible
endpoint and local llama.cpp/Ollama on localhost. One adapter,
thin quirk layer:

- ``named_tool_choice_unenforced``: some serves ignore a named
  tool_choice; downgrade to "auto" and validate the returned tool
  JSON locally instead of trusting enforcement.
- ``reasoning_effort_per_model``: send reasoning_effort only to
  models that accept it; a 400 naming an unsupported parameter
  strips that parameter once and records the quirk.
- ``max_completion_tokens``: rename max_tokens.
- ``input_type_embeddings``: embeddings need input_type
  query/passage.
- auth styles: bearer, x-api-key, none-local (header only;
  a key in a URL query leaks into logs, so query auth and
  credential-shaped query params are refused).

The transport is injectable. Tests use a fake transport: no real
keys, no network. The real transport is the pinned fetcher
(friday.safety.web_fetch), imported lazily, and receives headers already built by the key vault -- the
adapter itself never holds a key value as an attribute, never logs
headers, and error messages never echo request payloads.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Protocol

from friday.router.providers import (ProviderConfigError,
                                     ProviderSpec, Role,
                                     ROLE_BUDGETS, is_free_model_id,
                                     model_id_is_groq, parse_bool,
                                     provider_identity_has)

_CREDENTIAL_QUERY_KEYS = frozenset({
    "api_key", "apikey", "api-key", "key", "token",
    "access_token", "auth_token", "authorization", "auth",
    "secret", "password", "credential", "credentials",
    "session", "sig", "signature", "x-api-key",
    # Prod32-d exact spellings: a bare pass/psk
    # param is the password/pre-shared key; the
    # token rule below would also claim
    # pass-through kin, so these stay exact.
    "pass", "psk"})
# Prod30-d: credential query names under their
# camel/snake/kebab spellings (apiKey, access-token,
# client_secret, refresh_token, private_key,
# subscription_key, csrf_token, otp_code,
# recovery_code and kin) put a key in the URL
# exactly like api_key; normalised token identity
# judges them, while pagination/identity params
# (page, cursor, user_id, session_id) stay usable.
_CREDENTIAL_QUERY_TOKENS = frozenset({
    "key", "token", "secret", "password", "passwd",
    "pwd", "passphrase", "credential", "credentials",
    "auth", "authorization", "bearer", "jwt", "otp",
    "pin", "cvv", "totp", "mfa", "assertion", "saml",
    "ticket", "mnemonic", "seed", "wallet", "cert",
    "certificate", "private", "signature", "sig",
    "sessiontoken", "apikey", "accesstoken",
    "authtoken", "refreshtoken", "idtoken",
    "clientsecret", "privatekey", "signingkey",
    "encryptionkey", "masterkey", "servicekey",
    "accountkey", "subscriptionkey", "secretkey",
    "accesskey", "sshkey", "gpgkey", "otpcode",
    "recoverycode", "backupcode", "invitecode",
    "verificationcode", "confirmationcode",
    "resetcode", "activationcode", "unlockcode",
    "licensekey", "productkey", "serialkey",
    "registrationkey", "membershipkey", "partnerkey",
    "vendorkey", "merchantkey", "gatewaykey",
    "paymentkey", "checkoutkey", "storekey",
    "shopkey", "sitekey", "domainkey", "hostkey",
    "serverkey", "nodekey", "clusterkey",
    "tenantkey", "orgkey", "workspacekey",
    "projectkey", "teamkey", "groupkey", "rolekey",
    "permissionkey", "policykey", "appkey",
    "appsecret", "consumerkey", "consumersecret",
    "webhooksecret", "sharedsecret", "keyid",
    # Prod31-d credential query nouns next:
    # passcode/cookie/webhook/nonce/salt/hmac/
    # fingerprint/pem/keystore/truststore and
    # magic-link spellings put a credential in
    # the URL exactly like token above.
    "passcode", "cookie", "webhook", "nonce",
    "salt", "hmac", "fingerprint", "pem",
    "keystore", "truststore", "magiclink",
    "webhookurl", "2fa", "twofactor",
    # Prod32-d: two-factor/verify/login/
    # security/confirm/access/sms/email/
    # one-time code spellings and recovery/
    # backup phrase, db-pass compact forms
    # put a credential in the URL exactly
    # like the otp/recovery code forms above;
    # scale_factor/factor/two stay usable.
    "twofactorcode", "verifycode", "logincode",
    "securitycode", "confirmcode", "accesscode",
    "smscode", "emailcode", "onetimecode",
    "recoveryphrase", "backupphrase", "dbpass"})
# Pagination continuation names are the one ``*token``
# family that is not a credential (suite67-a): the
# catalogue pager itself emits pageToken/page_token/
# next_token (Google/AWS shapes), and provider next
# links carry the same names, so the token-noun rule
# above broke every token-paginated catalogue while
# claiming pagination names stay usable. Exact
# normalised names only -- access/csrf/session/auth/
# refresh/id token and any decorated kin
# (page_auth_token, my_token) still refuse, and a
# credential param beside a page token still refuses
# the whole query. The value only ever travels back
# to the same catalogue endpoint that issued it.
_PAGINATION_TOKEN_KEYS = frozenset({
    "pagetoken", "nextpagetoken", "nexttoken",
    "continuationtoken", "cursortoken",
    "paginationtoken", "skiptoken"})


def _credential_query_key(query_or_key) -> bool:
    """True when a query string/key names a credential.

    Provider next-links and caller pagination params are the
    one place a query reaches a provider URL; a credential
    param there would put a key in logs/history even though
    auth itself is header-only."""
    if not isinstance(query_or_key, str):
        return True
    from urllib.parse import parse_qsl, unquote_plus
    text = query_or_key
    names = [k for k, _v in parse_qsl(text, keep_blank_values=True)] \
        if "=" in text or "&" in text else [text]
    for name in names:
        norm = unquote_plus(name).strip().lower()
        if norm in _CREDENTIAL_QUERY_KEYS:
            return True
        # Camel/snake/kebab spellings tokenise to
        # the same credential nouns (prod30-d):
        # apiKey/access-token/client_secret and
        # kin; a bare *_id identity param and
        # pagination names carry none of them.
        spaced = re.sub(
            r"(?<=[a-z0-9])(?=[A-Z])", " ",
            unquote_plus(name).strip())
        tokens = [tok for tok in re.split(
            r"[^A-Za-z0-9]+", spaced.lower()) if tok]
        compact = "".join(tokens)
        if compact in _PAGINATION_TOKEN_KEYS:
            continue
        if compact in _CREDENTIAL_QUERY_TOKENS \
                or any(tok in _CREDENTIAL_QUERY_TOKENS
                       for tok in tokens):
            return True
    return False


_MAX_MESSAGES = 1000
_MAX_MESSAGE_CHARS = 4_000_000
_MAX_TOOLS = 128
_MAX_TOOL_CALLS = 64


from friday.verdict import FAILURE_STATUSES as _FAILURE_STATUSES  # noqa: F401  re-exported
from friday.verdict import canon as _canon
from friday.verdict import claim_ok as _claim_ok  # noqa: F401  re-exported
from friday.verdict import flag_set as _flag_set  # noqa: F401  re-exported
from friday.verdict import record_failure as _record_failure
from friday.verdict import is_finite_number as _is_finite_number


def _clean_timeout(value, default: float) -> float:
    """Finite bounded timeout. NaN/inf passed straight to
    a socket hangs forever; negative/zero is not a deadline."""
    if not _is_finite_number(value) or value <= 0:
        return float(default)
    return max(0.1, min(float(value), 600.0))


def _clean_count(value, cap: int = 10_000_000) -> int:
    if not _is_finite_number(value):
        return 0
    return max(0, min(int(value), cap))


def _identity_has(spec, token: str, base_url=None) -> bool:
    # Alias-aware: groq2, my-groq-proxy, openrouter2 and
    # open-router are the same identity as the canonical
    # name; exact-token checks fail open on a suffix. A proxy
    # path segment (decoded) carries the identity too.
    return provider_identity_has(
        token, getattr(spec, "id", ""), getattr(spec, "name", ""),
        base_url if isinstance(base_url, str)
        else getattr(spec, "base_url", ""))


def _is_groq_spec(spec, base_url=None) -> bool:
    return _identity_has(spec, "groq", base_url)


def _is_openrouter_spec(spec, base_url=None) -> bool:
    return _identity_has(spec, "openrouter", base_url)


def _clean_answer_text(text: str) -> str:
    """Provider text is untrusted display/speech input: C0/C1
    controls, DEL and bidi/format overrides (except ZWJ/ZWNJ,
    which Indic/emoji shaping needs) never reach panel/TTS."""
    import unicodedata as _ud
    return "".join(
        ch for ch in text
        if ch in "\n\t\u200c\u200d"
        or (_ud.category(ch) not in ("Cc", "Cf")
            and ord(ch) != 0x7f))


def _clean_model_id(model_id) -> str:
    if not isinstance(model_id, str) or not model_id.strip() \
            or len(model_id) > 256 or any(
                c.isspace() or ord(c) < 0x20 or ord(c) == 0x7f
                for c in model_id):
        raise ValueError("invalid model id; no request was sent")
    return model_id.strip()


def _validate_messages(messages) -> List[dict]:
    """Bounded prompt: count + total chars. An unbounded
    message list is unbounded quota/memory at the provider."""
    if not isinstance(messages, (list, tuple)) \
            or len(messages) > _MAX_MESSAGES:
        raise ValueError("messages must be a bounded list")
    total = 0
    out = []
    for message in messages:
        if not isinstance(message, dict):
            raise ValueError("each message must be an object")
        try:
            total += len(json.dumps(message, default=str))
        except (TypeError, ValueError):
            raise ValueError("message is not serialisable")
        if total > _MAX_MESSAGE_CHARS:
            raise ValueError("prompt too large; compact first")
        out.append(message)
    return out


def _validate_tools(tools):
    if tools is None:
        return None
    if not isinstance(tools, (list, tuple)) \
            or len(tools) > _MAX_TOOLS:
        raise ValueError("tools must be a bounded list")
    if len(json.dumps(list(tools), default=str)) > 1_000_000:
        raise ValueError("tools payload too large")
    return list(tools)


_SECRET_HEADER_PARTS = (
    "authorization", "cookie", "apikey", "authtoken",
    "accesstoken", "refreshtoken", "session", "secret",
    "password", "passwd", "credential", "bearer", "privatekey",
    "accesskey", "signingkey", "verificationcode",
    "recoverycode", "passkey", "seedphrase", "mnemonic")
_SECRET_HEADER_SEGMENTS = frozenset({
    "auth", "token", "csrf", "xsrf", "otp", "pin", "jwt",
    "signature", "secret", "password", "passwd", "cookie",
    "credential", "credentials", "bearer", "session"})


def _is_secret_header(name: str) -> bool:
    import re as _re
    import unicodedata as _ud
    folded = "".join(
        ch for ch in _ud.normalize("NFKC", name)
        if _ud.category(ch) != "Cf").lower()
    compact = _re.sub(r"[^a-z0-9]", "", folded)
    segments = [seg for seg in _re.split(r"[^a-z0-9]+", folded)
                if seg]
    return compact in ("auth", "token", "key", "xauth") or any(
        part in compact for part in _SECRET_HEADER_PARTS) or any(
        seg in _SECRET_HEADER_SEGMENTS for seg in segments)


def _sanitize_headers(headers: Any) -> Dict[str, str]:
    """Response headers safe to carry/log: secret-named headers
    (apikey/session/auth-token spellings included, whose plain
    values redact() cannot recognise) are dropped, values are
    redacted over a wider window than shown, and duplicate
    case-insensitive names with conflicting values are
    ambiguous evidence, so neither wins."""
    if not isinstance(headers, dict):
        return {}
    if len(headers) > 512:
        # A conflicting duplicate past the scan bound would
        # make the kept set fabricated evidence.
        return {}
    out: Dict[str, str] = {}
    seen: Dict[str, str] = {}
    ambiguous = set()
    for key, value in list(headers.items())[:512]:
        if not isinstance(key, str) or not isinstance(value, str) \
                or not key.strip() or len(key.strip()) > 128 \
                or any(ch.isspace() or ord(ch) < 0x20
                       or ord(ch) == 0x7F or ch == ":"
                       for ch in key.strip()) \
                or any(ord(ch) < 0x20 or ord(ch) == 0x7F
                       for ch in value):
            continue
        name = key.strip()
        lowered = _canon(name)
        if _is_secret_header(name):
            continue
        clean = redact(value[:20000])[:300]
        if lowered in seen and seen[lowered] != clean:
            ambiguous.add(lowered)
            continue
        seen[lowered] = clean
        out.setdefault(name, clean)
    return {k: v for k, v in out.items()
            if _canon(k) not in ambiguous}


@dataclass
class TransportResponse:
    status: int
    headers: Dict[str, str] = field(default_factory=dict)
    body: Any = None                # parsed JSON or None
    text: str = ""
    latency_s: float = 0.0

    def __repr__(self) -> str:
        # Body/text/headers are provider payload: a repr in a
        # log must never carry them verbatim.
        return (f"TransportResponse(status={self.status!r}, "
                f"headers={sorted(_sanitize_headers(self.headers))!r}, "
                f"body={'set' if self.body is not None else None}, "
                f"text_len={len(self.text) if isinstance(self.text, str) else 0}, "
                f"latency_s={self.latency_s!r})")

    def header(self, name: str) -> Optional[str]:
        if not isinstance(self.headers, dict) \
                or not isinstance(name, str):
            return None
        values = [v for k, v in self.headers.items()
                  if isinstance(k, str)
                  and _canon(k) == _canon(name)
                  and isinstance(v, str)]
        if not values or len(set(values)) > 1:
            return None  # absent or ambiguous duplicate
        return values[0]


class Transport(Protocol):
    def __call__(self, method: str, url: str,
                 headers: Dict[str, str],
                 payload: Optional[Dict[str, Any]],
                 timeout_s: float) -> TransportResponse: ...


def _pinned_lane(url):
    """(allow_loopback, refusal) for a provider endpoint URL.

    Provider traffic carries API keys and personal payloads, so
    it goes through resolve+validate+pin (DNS rebinding cannot
    steer it to LAN/metadata) and plain http is loopback-only.
    Loopback hosts pin without DNS: localhost resolves to
    127.0.0.1 inside the guard, never via a poisoned hosts file.
    """
    from urllib.parse import urlparse
    if not isinstance(url, str) or not url.strip():
        return False, "empty provider url"
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower().rstrip(".")
    loopback = host in ("localhost", "::1") or host.endswith(
        ".localhost") or host.startswith("127.")
    if parsed.scheme == "http" and not loopback:
        return False, "plain http provider url refused (https or loopback only)"
    if parsed.scheme not in ("http", "https") or not host:
        return False, "provider url must be http(s) with a host"
    return loopback, ""


def urllib_transport(method: str, url: str,
                     headers: Dict[str, str],
                     payload: Optional[Dict[str, Any]],
                     timeout_s: float) -> TransportResponse:
    """Real transport: pinned fetch (resolve+validate+pin per
    hop), never a re-resolving generic client. A hostname that
    rebinds to a private/metadata address is refused before
    connecting, and credential headers never ride a cross-host
    redirect. Never used in tests (fake transport injected)."""
    from friday.safety.web_fetch import FetchError, pinned_fetch
    data = (json.dumps(payload).encode("utf-8")
            if payload is not None else None)
    send_headers = dict(headers or {})
    if data is not None:
        send_headers.setdefault("Content-Type", "application/json")
    started = time.monotonic()
    allow_loopback, refusal = _pinned_lane(url)
    if refusal:
        return TransportResponse(
            status=0, headers={}, body=None,
            text=f"transport error: {refusal}",
            latency_s=time.monotonic() - started)
    try:
        result = pinned_fetch(
            method, url, headers=send_headers, body=data,
            timeout=max(0.1, min(_clean_timeout(timeout_s, 30.0),
                                 300.0)),
            max_bytes=4_000_000, allow_loopback=allow_loopback)
    except (FetchError, ValueError, OSError) as exc:
        return TransportResponse(
            status=0, headers={}, body=None,
            text=f"transport error: {type(exc).__name__}",
            latency_s=time.monotonic() - started)
    raw = result.body.decode("utf-8", "replace")
    return TransportResponse(
        status=result.status, headers=dict(result.headers),
        body=_maybe_json(raw), text=raw,
        latency_s=time.monotonic() - started)


class StreamError(RuntimeError):
    """Stream failure carrying HTTP status/detail/headers so the
    router classifies it exactly like a sync failure (breaker
    quarantine, ledger, lifecycle) instead of a generic string."""

    def __init__(self, detail: str, *, status: int = 0,
                 headers: Optional[Dict[str, str]] = None):
        detail = redact(detail[:20000])[:300] \
            if isinstance(detail, str) else "stream error"
        super().__init__(detail)
        self.detail = detail
        self.status = status if isinstance(status, int) \
            and not isinstance(status, bool) \
            and 0 <= status <= 999 else 0
        self.headers = _sanitize_headers(headers)


def parse_strict_json(text):
    """Strict JSON: Python's json accepts NaN/Infinity and
    silently keeps the last duplicate key -- neither is the
    JSON the provider was asked for, and a duplicated key in
    tool arguments is ambiguous evidence of what to execute.
    Raises ValueError on any of those shapes."""
    def _no_constant(value):
        raise ValueError(f"non-strict JSON constant {value}")

    def _no_duplicates(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError("duplicate JSON object key")
            obj[key] = value
        return obj

    def _finite_float(value):
        number = float(value)
        if not _is_finite_number(number):
            raise ValueError("non-finite JSON number")
        return number

    return json.loads(
        text, parse_constant=_no_constant,
        parse_float=_finite_float,
        object_pairs_hook=_no_duplicates)


def _json_depth_ok(value, depth=0) -> bool:
    """Bounded nesting: a 60-deep tool argument is not an
    argument shape any offered tool declared, and unbounded
    nesting is a stack/memory hazard for every consumer."""
    if depth > 32:
        return False
    if isinstance(value, dict):
        return all(_json_depth_ok(v, depth + 1)
                   for v in value.values())
    if isinstance(value, (list, tuple)):
        return all(_json_depth_ok(v, depth + 1) for v in value)
    return True


_COST_KEYS = frozenset({
    "cost", "total_cost", "cost_usd", "price", "charge",
    "amount_charged", "billed", "billing_amount",
    "credits", "credits_used", "total_credits", "fee", "fees",
    "spent", "debit", "deducted", "amount_due", "balance_due",
    "usd", "dollars", "inr", "rupees", "eur", "gbp",
    "invoice_total", "grand_total", "subtotal", "net_total",
    "gross_total", "spend", "outlay", "disbursement",
    "remittance", "expenditure", "arrears", "dues",
    "overdraft", "liability", "emi", "instalment",
    "installment", "mortgage", "penalty", "commission",
    "royalty", "tuition", "fare", "toll",
    "rent", "lease", "deposit", "advance", "retainer",
    "interest", "principal", "dividend", "fine",
    "damages", "compensation", "payout", "wages",
    "salary", "bonus", "stipend", "allowance",
    "honorarium", "gratuity", "severance", "pension",
    "annuity", "deductible", "copay", "downpayment"})

_COST_CONTAINERS = frozenset({
    "usage", "billing", "pricing", "meta", "metadata",
    "invoice", "data", "result", "payment", "charges",
    "receipt", "transaction", "ledger", "statement",
    "checkout", "order", "billing_details",
    "payment_details", "charges_breakdown", "wallet",
    "subscription", "tariff", "metering", "settlement",
    "expenditure", "finance", "cashier", "purse", "till",
    "account", "response", "escrow", "tab", "folio",
    "chargeback", "debit_note", "credit_note", "arrears",
    "dues", "overdraft", "liability", "emi", "instalment",
    "installment", "mortgage", "penalty", "commission",
    "royalty", "tuition", "fare", "toll",
    "rent", "lease", "deposit", "advance", "retainer",
    "interest", "principal", "dividend", "fine",
    "damages", "compensation", "payout", "wages",
    "salary", "bonus", "stipend", "allowance",
    "honorarium", "gratuity", "severance", "pension",
    "annuity", "deductible", "copay", "downpayment"})

# Compound containers (billing_summary, invoice_details,
# usage_details, price_details) carry the same billing fact:
# a money token anywhere in the container name counts.
_MONEY_TOKENS = frozenset({
    "billing", "invoice", "payment", "usage", "cost",
    "price", "charge", "charges", "wallet", "tariff",
    "receipt", "ledger", "checkout", "subscription",
    "metering", "settlement", "expenditure", "escrow",
    "chargeback", "folio", "spend", "outlay", "arrears",
    "dues", "overdraft", "liability", "emi", "instalment",
    "installment", "mortgage", "penalty", "commission",
    "royalty", "tuition", "fare", "toll",
    "rent", "lease", "deposit", "advance", "retainer",
    "interest", "principal", "dividend", "fine",
    "damages", "compensation", "payout", "wages",
    "salary", "bonus", "stipend", "allowance",
    "honorarium", "gratuity", "severance", "pension",
    "annuity", "deductible", "copay", "downpayment"})


def _cost_container(canon) -> bool:
    return canon in _COST_CONTAINERS or bool(
        set(canon.split("_")) & _MONEY_TOKENS)


def _money_container(canon) -> bool:
    # Bare numeric leaves are money inside these, token
    # counts inside usage/meta/data wrappers.
    return canon not in ("usage", "meta", "metadata",
                         "data", "result", "account",
                         "response") and \
        _cost_container(canon)


def _cost_key(key) -> bool:
    canon = _canon(key)
    # A remaining balance is not a charge: credits_remaining
    # beside a free answer is account state, not reroute proof.
    if canon.endswith(("_remaining", "_balance")):
        return False
    return canon in _COST_KEYS or canon.startswith((
        "cost_", "price_", "charge_", "charged_", "billed_",
        "billing_", "usd_", "credits_", "fee_", "spent_",
        "spend_", "outlay_", "debit_", "deducted_",
        "amount_", "wallet_debit")) \
        or canon.endswith((
            "_cost", "_price", "_usd", "_charged", "_charge",
            "_credits", "_fee", "_due", "_spent", "_spend",
            "_debit", "_deducted", "_amount", "_billed",
            "_outlay", "_expenditure")) \
        or canon in ("charged", "amount", "total", "tax",
                     "vat", "gst", "surcharge", "gross",
                     "net", "payable", "owed", "outstanding",
                     "premium", "tariff", "levy", "cess",
                     "charges", "chargeback") \
        or bool(set(canon.split("_")) & {
            "payable", "owed", "outstanding", "premium",
            "tariff", "levy", "cess", "spend", "outlay",
            "disbursement", "remittance", "arrears", "dues",
            "overdraft", "liability", "emi", "instalment",
            "installment", "mortgage", "penalty",
            "commission", "royalty", "tuition", "fare",
            "toll", "rent", "lease", "deposit", "advance",
            "retainer", "interest", "principal", "dividend",
            "fine", "damages", "compensation", "payout",
            "wages",
            "salary", "bonus", "stipend", "allowance",
            "honorarium", "gratuity", "severance",
            "pension", "annuity", "deductible",
            "copay", "downpayment"})


def _positive_number(value, depth=0) -> bool:
    if depth > 4:
        return False
    if isinstance(value, str):
        import re as _re
        match = _re.search(
            r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?",
            value.strip().lstrip("$")[:64])
        if not match:
            return False
        try:
            value = float(match.group(0))
        except ValueError:
            return False
    if isinstance(value, (int, float)) \
            and not isinstance(value, bool):
        # A non-finite cost is corrupt paid evidence, not a
        # zero: Infinity/NaN beside a free answer must not
        # read as "nothing charged".
        return not _is_finite_number(value) or value > 0
    if isinstance(value, dict):
        # A nested remaining/balance leaf is account state,
        # not a charge (credits:{remaining:5}).
        return any(_positive_number(item, depth + 1)
                   for key, item in list(value.items())[:64]
                   if not _canon(key).endswith(
                       ("_remaining", "_balance"))
                   and _canon(key) not in (
                       "remaining", "balance"))
    if isinstance(value, (list, tuple)):
        return any(_positive_number(item, depth + 1)
                   for item in list(value)[:64])
    return False


def _positive_cost(value, depth=0, _in_container=False,
                   _money=False) -> bool:
    """True when a usage/body fragment reports money charged.
    A free request that comes back with a positive cost was
    rerouted to a paid lane, whatever model name it claims.
    Cost evidence is read only from billing-shaped containers
    (usage/billing/pricing/meta) or top-level cost keys, so a
    tool argument literally named ``cost`` -- caller data --
    is not billing evidence."""
    if depth > 5:
        return False
    if isinstance(value, (list, tuple)):
        # A list of billing fragments (extra:[{wallet:{...}}])
        # carries the same fact; each element is judged on
        # its own container/cost keys, so a choices list
        # (message/tool data) is not billing evidence.
        return any(
            _positive_cost(item, depth + 1, _in_container,
                           _money)
            for item in list(value)[:64])
    if not isinstance(value, dict):
        # Bare numeric leaf inside a pricing/billing
        # container (pricing:{prompt:0.1}) is money; a bare
        # leaf inside usage is a token count, not money.
        return _money and _positive_number(value, depth + 1)
    for key, item in list(value.items())[:64]:
        canon = _canon(key)
        if _cost_container(canon) and isinstance(
                item, (dict, list, tuple)):
            if _positive_cost(
                    item, depth + 1, True,
                    _money or _money_container(canon)):
                return True
        elif _cost_key(key) and (
                _in_container or canon in _COST_KEYS
                or canon.startswith("cost_")
                # A compound money key at the top level
                # (interest_charged) is billing evidence;
                # deeper caller data is not judged so.
                or depth == 0 and bool(
                    set(canon.split("_")) & _MONEY_TOKENS)):
            # Leaf depth is relative to the leaf: wrapper
            # depth already bounded above must not eat the
            # number check (a:{b:{c:{billing:{total:5}}}}).
            if _positive_number(item):
                return True
        elif _in_container and isinstance(
                item, (dict, list, tuple)):
            if _positive_cost(item, depth + 1, True, _money):
                return True
        elif isinstance(item, (list, tuple)):
            if _positive_cost(item, depth + 1, False, False):
                return True
        elif isinstance(item, dict):
            # A billing container nested under plain
            # envelope keys (extra:{deep:{wallet:...}}) is
            # the same paid fact with extra wrappers.
            if _positive_cost(item, depth + 1, False, False):
                return True
        elif _money and _positive_number(item):
            return True
    return False


_IDENTITY_KEYS = frozenset({
    "name", "id", "provider", "upstream", "served_by",
    "host", "vendor", "slug", "provider_name",
    "upstream_name", "company", "organization",
    "organisation", "hosted_by", "powered_by", "engine",
    "backend", "partner", "via", "endpoint", "url",
    "base_url", "owner", "owned_by", "operator",
    "platform", "deployment", "gateway", "runtime",
    "cluster", "provider_id", "display_name", "label",
    "title", "served_via", "routed_via", "relay",
    "processor", "supplier", "reseller", "aggregator",
    "origin", "source", "channel", "route", "routing",
    "inference", "hosting", "server", "selected", "target",
    "chosen", "carrier", "distributor", "intermediary",
    "broker", "proxy", "mirror", "node", "instance",
    "worker", "runner", "compute", "agent", "delegate",
    "dispatcher", "router", "bridge", "pipeline",
    "conduit", "orchestrator", "coordinator", "handler",
    "executor", "steward", "custodian", "foreman",
    "envoy", "liaison", "emissary", "caretaker",
    "gatekeeper", "concierge", "attendant", "usher",
    "porter"})


def _identity_key(canon) -> bool:
    # actual_provider / effective_provider / x_provider and
    # every other *_provider spelling is the same identity
    # fact as provider itself; a provider token anywhere in
    # the key (x_provider_name) and *_engine spellings
    # (serving_engine) carry the same upstream fact.
    if canon in _IDENTITY_KEYS or \
            canon.endswith(("_provider", "_engine")) or \
            "provider" in canon.split("_"):
        return True
    # vendor_name / served_by_name / model_name spell the
    # same identity fact with a _name suffix.
    return canon.endswith("_name") and \
        canon[:-5] in _IDENTITY_KEYS | {"model"}


def _provider_is_groq(value, depth=0) -> bool:
    """Upstream provider identity in a response body: a Groq
    answer is a Groq answer whoever relayed it, however
    deeply the relay nests it (upstream/provider lists)."""
    if depth > 5:
        return False
    if isinstance(value, str):
        return "groq" in _canon(value).replace("_", "")
    if isinstance(value, dict):
        return any(
            _provider_is_groq(item, depth + 1)
            for key, item in list(value.items())[:32]
            if _identity_key(_canon(key)))
    if isinstance(value, (list, tuple)):
        return any(_provider_is_groq(item, depth + 1)
                   for item in list(value)[:32])
    return False


def _body_provider_is_groq(body) -> bool:
    if not isinstance(body, dict):
        return False
    if model_id_is_groq(body.get("model")):
        return True
    # Identity keys match by canon, so x-provider / servedBy
    # spellings count; gateway/runtime/inference/deployment
    # containers carry the same upstream fact.
    if any(_provider_is_groq(value)
           for key, value in list(body.items())[:64]
           if _identity_key(_canon(key))):
        return True
    # Identity nested under envelope wrappers (meta/data/
    # result/response/headers, doubly wrapped included) is
    # the same upstream fact with extra envelopes.
    def _wrapped(value, depth=0):
        if depth > 4 or not isinstance(value, dict):
            return False
        for key, item in list(value.items())[:64]:
            if _identity_key(_canon(key)) and \
                    _provider_is_groq(item):
                return True
            if _canon(key) in ("meta", "metadata", "data",
                               "result", "response",
                               "headers", "envelope",
                               "payload", "output",
                               "completion", "trace",
                               "debug", "wrapper",
                               "context", "info", "details",
                               "attributes", "extra", "inner",
                               "body", "record", "event",
                               "shell", "packet", "bundle",
                               "container", "layer", "module",
                               "component", "segment", "section",
                               "frame", "capsule", "parcel",
                               "pouch", "crate", "carton",
                               "basket", "hamper", "tray",
                               "drawer", "locker",
                               "cabinet") and \
                    _wrapped(item, depth + 1):
                return True
        return False

    return _wrapped(body)


def _headers_reroute(headers, *, free_requested) -> bool:
    """Reroute evidence rides response headers too: an
    x-provider naming Groq, or a positive x-cost beside a
    free request, is the paid/refused upstream telling the
    truth outside the body. Rate-limit/request-id headers
    are account state, not reroute proof."""
    if not isinstance(headers, dict):
        return False
    for key, value in list(headers.items())[:128]:
        if not isinstance(key, str) or \
                not isinstance(value, (str, int, float)):
            continue
        canon = _canon(key)
        name = canon[2:] if canon.startswith("x_") else canon
        if _identity_key(name) and isinstance(value, str) \
                and "groq" in _canon(value).replace("_", ""):
            return True
        if free_requested and _cost_key(name) and \
                _positive_number(value):
            return True
    return False


def parse_sse_lines(lines, requested_model=""):
    """OpenAI SSE -> content deltas. Reasoning deltas dropped
    (thinking-off quirks already set; never speak reasoning)."""
    _count = 0
    _total_chars = 0
    _finished = False
    _event_error = False
    _pending = None
    for line in lines:
        _count += 1
        if _count > 100000:
            raise StreamError("stream too many events", status=0)
        if not isinstance(line, (str, bytes)):
            raise StreamError("stream malformed event", status=0)
        if isinstance(line, bytes):
            line = line.decode("utf-8", "replace")
        if len(line) > 1_000_000:
            raise StreamError("stream event too large", status=0)
        line = line.strip().lstrip("\ufeff").strip()
        if not line:
            if _pending is not None:
                raise StreamError(
                    "stream malformed event", status=0)
            continue
        if line.startswith("event:"):
            if _pending is not None:
                raise StreamError(
                    "stream malformed event", status=0)
            # An explicit error event is a failed stream even
            # when its data payload carries no error object.
            _event_error = _canon(line[6:]) == "error"
            continue
        if not line.startswith("data:"):
            continue
        # A BOM riding inside the data payload is the same
        # stream-start marker, not payload corruption.
        data = line[5:].strip().lstrip("\ufeff").strip()
        if _event_error:
            raise StreamError("stream error event", status=0)
        if data == "[DONE]":
            if _pending is not None:
                raise StreamError(
                    "stream malformed event", status=0)
            return
        # SSE allows one event split over consecutive data:
        # lines; join until the payload parses as strict
        # JSON (duplicate keys / Infinity / NaN never parse,
        # so corrupt evidence cannot hide behind a twin).
        # A payload still unparseable at [DONE]/blank/EOF is
        # malformed, never a partial complete stream.
        candidate = data if _pending is None else \
            _pending + "\n" + data
        if len(candidate) > 1_000_000:
            raise StreamError("stream event too large", status=0)
        try:
            obj = parse_strict_json(candidate)
        except (ValueError, TypeError, RecursionError):
            _pending = candidate
            continue
        _pending = None
        if not isinstance(obj, dict):
            raise StreamError("stream malformed event", status=0)
        _err_value = next(
            (v for k, v in obj.items() if _canon(k) == "error"),
            None)
        if _err_value:
            err = _err_value
            msg = err.get("message", "") if isinstance(err, dict) \
                else ""
            code = err.get("code", 0) if isinstance(err, dict) else 0
            if isinstance(code, str) and code.strip().isdigit():
                code = int(code.strip())
            try:
                status = int(code) if not isinstance(code, bool) \
                    and _is_finite_number(code) else 0
            except (TypeError, ValueError, OverflowError):
                status = 0
            raise StreamError(redact(str(msg))[:300], status=status)
        if _record_failure(obj):
            raise StreamError("stream explicit failure", status=0)
        # Reroute evidence rides the chunks too: a free
        # request answered by a paid/Groq identity, or with
        # money charged, is rejected however clean the text.
        _chunk_model = obj.get("model")
        if isinstance(_chunk_model, str) and _chunk_model and (
                model_id_is_groq(_chunk_model)
                or (is_free_model_id(requested_model)
                    and not is_free_model_id(_chunk_model))):
            raise StreamError(
                "stream silent reroute detected", status=0)
        if _body_provider_is_groq(obj):
            raise StreamError(
                "stream silent reroute detected", status=0)
        if is_free_model_id(requested_model) \
                and _positive_cost(obj):
            raise StreamError(
                "stream silent reroute detected", status=0)
        if "choices" not in obj:
            continue  # usage-only chunk
        choices = obj.get("choices")
        if not isinstance(choices, list) or len(choices) > 1:
            # A corrupt choices shape, or several alternative
            # choices in one event (concatenating them counts
            # duplicate evidence as one answer), is malformed
            # -- never a complete stream.
            raise StreamError("stream malformed event", status=0)
        for choice in choices:
            if not isinstance(choice, dict):
                raise StreamError("stream malformed event",
                                  status=0)
            index = choice.get("index", 0)
            if isinstance(index, bool) or index != 0:
                raise StreamError("stream malformed event",
                                  status=0)
            finish = next(
                (v for k, v in choice.items()
                 if _canon(k) == "finish_reason"), None)
            if finish is not None and not (
                    isinstance(finish, str)
                    and _canon(finish) in (
                        "stop", "tool_calls", "function_call")):
                # Truncated/filtered/unknown/corrupt finish is
                # not a complete answer, however much text
                # already arrived. Missing finish stays allowed.
                raise StreamError(
                    "stream ended incomplete", status=0)
            if isinstance(finish, str) and _canon(finish) in (
                    "tool_calls", "function_call"):
                # A tool-call finish is not a text answer,
                # even when no call delta rode along.
                raise StreamError(
                    "stream tool call not representable",
                    status=0)
            _was_finished = _finished
            if finish is not None:
                _finished = True
            if "message" in choice:
                # A non-stream message shape inside a stream
                # (forged system/assistant turn included) is
                # not a delta; never splice it into the answer
                # or read it as an empty complete stream.
                raise StreamError(
                    "stream malformed event", status=0)
            delta = choice.get("delta")
            if delta is None:
                continue
            if not isinstance(delta, dict):
                raise StreamError("stream malformed event",
                                  status=0)
            if any(_canon(k) == "refusal" and v
                   for k, v in delta.items()):
                raise StreamError("stream refused", status=0)
            if delta.get("tool_calls") or delta.get("function_call"):
                # This parser yields text only; presenting a
                # tool-call stream as a complete text answer
                # drops the requested action.
                raise StreamError(
                    "stream tool call not representable", status=0)
            role = delta.get("role")
            if role is not None and role != "assistant":
                # A system/developer/tool delta is a forged
                # turn inside the answer stream.
                raise StreamError("stream malformed event",
                                  status=0)
            content = delta.get("content")
            if isinstance(content, list):
                # Text-parts delta, same shape the non-stream
                # parser accepts; non-text parts are corrupt.
                if len(content) > 64 or any(
                        not isinstance(part, dict)
                        or part.get("type") not in (
                            None, "text", "output_text")
                        or not isinstance(
                            part.get("text"), str)
                        for part in content):
                    raise StreamError(
                        "stream malformed event", status=0)
                content = "".join(
                    part["text"] for part in content)
            if content is not None \
                    and not isinstance(content, str):
                raise StreamError("stream malformed event",
                                  status=0)
            if _was_finished and isinstance(content, str) \
                    and content:
                # Text after a stop finish is a second answer
                # spliced onto the first, not a completion.
                # (A usage-only chunk after finish stays fine.)
                raise StreamError(
                    "stream content after finish", status=0)
            if isinstance(content, str) and content:
                if len(content) > 100000:
                    raise StreamError(
                        "stream delta too large", status=0)
                _total_chars += len(content)
                if _total_chars > 1000000:
                    raise StreamError(
                        "stream answer too large", status=0)
                cleaned = _clean_answer_text(content)
                if cleaned:
                    yield cleaned
    # EOF without [DONE] is a truncated stream, not a
    # complete answer however much text already arrived.
    raise StreamError("stream ended without [DONE]", status=0)


def _capped_lines(chunks, *, total_cap=8_000_000,
                  line_cap=1_000_000):
    """SSE line iteration over body chunks under total+per-line
    hard caps: a hostile/broken provider stream cannot buffer
    unbounded, and an overlong line is truncated, never held."""
    total = 0
    pending = bytearray()
    for chunk in chunks:
        if not isinstance(chunk, (bytes, bytearray)):
            raise StreamError("stream malformed event", status=0)
        total += len(chunk)
        if total > total_cap:
            return
        pending += chunk
        while b"\n" in pending:
            line, _, rest = bytes(pending).partition(b"\n")
            pending = bytearray(rest)
            yield line[:line_cap]
        if len(pending) > line_cap:
            yield bytes(pending[:line_cap])
            pending = bytearray()
    if pending:
        yield bytes(pending[:line_cap])


def urllib_stream_transport(url, headers, payload, timeout_s):
    """Streaming provider transport over pinned_stream: same
    resolve+validate+pin as the sync lane, body yielded as SSE
    lines under caps. Redirects are not followed for a POST
    stream (a 3xx is an error status, never a replay)."""
    from friday.safety.web_fetch import FetchError, pinned_stream
    send_headers = dict(headers or {})
    send_headers.setdefault("Content-Type", "application/json")
    send_headers.setdefault("Accept", "text/event-stream")
    allow_loopback, refusal = _pinned_lane(url)
    if refusal:
        raise StreamError(f"stream transport refused: {refusal}",
                          status=0)
    try:
        with pinned_stream(
                "POST", url, headers=send_headers,
                body=json.dumps(payload).encode("utf-8"),
                timeout=max(0.1, min(
                    _clean_timeout(timeout_s, 60.0), 300.0)),
                max_bytes=8_000_000,
                allow_loopback=allow_loopback,
                max_redirects=0) as resp:
            if resp.status != 200:
                # Read the error body: "data policy" in it is
                # what lets the router quarantine the model
                # instead of retrying the dead route forever.
                raw = b""
                try:
                    for chunk in resp.chunks:
                        raw += chunk[:65536 - len(raw)]
                        if len(raw) >= 65536:
                            break
                except Exception:
                    raw = raw or b""
                raise StreamError(
                    _error_detail(TransportResponse(
                        status=resp.status,
                        body=_maybe_json(
                            raw.decode("utf-8", "replace")),
                        text=raw.decode("utf-8", "replace")))
                    or f"stream HTTP {resp.status}",
                    status=resp.status,
                    headers=dict(resp.headers or {}))
            yield from parse_sse_lines(
                _capped_lines(resp.chunks),
                requested_model=payload.get("model", "")
                if isinstance(payload, dict) else "")
    except StreamError:
        raise
    except (FetchError, ValueError, OSError) as exc:
        raise StreamError(
            f"stream transport {type(exc).__name__}",
            status=0) from None


def _maybe_json(raw: str) -> Any:
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return None


@dataclass
class ChatResult:
    ok: bool
    status: int
    text: str = ""
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    tool_json_valid: bool = True
    tokens_in: int = 0
    tokens_out: int = 0
    latency_s: float = 0.0
    headers: Dict[str, str] = field(default_factory=dict)
    error_kind: str = ""        # taxonomy label, set by lifecycle
    detail: str = ""            # plain language, never payload/keys
    stripped_params: List[str] = field(default_factory=list)
    response_model: str = ""
    degraded: bool = False
    # Provider requests actually sent for this result (a
    # strip-and-retry 400 burns two, not one): quota
    # accounting must count every request that left.
    requests_made: int = 1

    def __post_init__(self) -> None:
        # Corrupt/mutated fields fail closed: ok="false"/1, an
        # error_kind beside ok, or an HTTP error status beside
        # ok is a failed call, never a success to act on.
        self.status = self.status if isinstance(self.status, int) \
            and not isinstance(self.status, bool) \
            and 0 <= self.status <= 999 else 0
        self.text = _clean_answer_text(self.text) \
            if isinstance(self.text, str) \
            and len(self.text) <= 1_000_000 else ""
        if not isinstance(self.tool_calls, list) \
                or len(self.tool_calls) > _MAX_TOOL_CALLS \
                or not all(isinstance(c, dict)
                           for c in self.tool_calls):
            self.tool_calls = []
            self.tool_json_valid = False
        self.tool_json_valid = self.tool_json_valid is True
        self.tokens_in = _clean_count(self.tokens_in)
        self.tokens_out = _clean_count(self.tokens_out)
        self.latency_s = max(0.0, min(float(self.latency_s), 3600.0)) \
            if _is_finite_number(self.latency_s) else 0.0
        self.headers = _sanitize_headers(self.headers)
        self.error_kind = self.error_kind.strip()[:64] \
            if isinstance(self.error_kind, str) else "malformed"
        self.detail = redact(self.detail[:20000])[:300] \
            if isinstance(self.detail, str) else ""
        self.stripped_params = [
            redact(p[:20000])[:64] for p in self.stripped_params[:8]
            if isinstance(p, str)] \
            if isinstance(self.stripped_params, (list, tuple)) else []
        self.response_model = redact(
            self.response_model[:20000])[:256] \
            if isinstance(self.response_model, str) else ""
        self.degraded = self.degraded is True
        self.requests_made = max(1, min(int(self.requests_made), 8)) \
            if isinstance(self.requests_made, int) \
            and not isinstance(self.requests_made, bool) else 1
        _detail_canon = _canon(self.detail)
        detail_failure = _detail_canon.startswith((
            "error_", "failed", "failure", "not_completed",
            "incomplete", "unknown", "refused")) and \
            not _detail_canon.startswith((
                "error_free", "failure_free", "no_error",
                "not_failed"))
        if _canon(self.error_kind) in (
                "", "none", "error_free", "no_error",
                "not_failed", "failure_free"):
            self.error_kind = ""
        self.ok = self.ok is True and not self.error_kind \
            and 200 <= self.status < 300 \
            and self.tool_json_valid \
            and bool(self.text.strip() or self.tool_calls) \
            and not detail_failure

    def __repr__(self) -> str:
        return (f"ChatResult(ok={self.ok!r}, "
                f"status={self.status!r}, "
                f"text_len={len(self.text) if isinstance(self.text, str) else 0}, "
                f"tool_calls={len(self.tool_calls) if isinstance(self.tool_calls, list) else 0}, "
                f"error_kind={self.error_kind!r}, "
                f"detail={redact(self.detail[:20000])[:120]!r})"
                if isinstance(self.detail, str) else
                f"ChatResult(ok={self.ok!r}, status={self.status!r})")


# Parameters a 400 may name as unsupported; stripped once, recorded.
# Only semantically-neutral params may be stripped for the
# one retry. Dropping tools/tool_choice/response_format
# changes what was asked and a plain answer then masquerades
# as the tool/structured result (landed-unknown duplicate).
_STRIPPABLE = ("reasoning_effort", "temperature", "max_tokens",
               "max_completion_tokens", "input_type")


class OpenAIAdapter:
    """Speaks to one provider. ``headers_fn`` is supplied by the
    key vault: it builds auth headers inside the broker sink so the
    key value never becomes an adapter attribute or return value.
    """

    def __init__(self, spec: ProviderSpec, base_url: str,
                 transport: Transport,
                 headers_fn: Optional[Callable[[], Dict[str, str]]]
                 = None, stream_transport=None) -> None:
        self.spec = spec
        # Defence in depth behind the registry: no request is
        # ever built on an unresolved template, however the
        # adapter was constructed (direct spec.base_url
        # included).  The configured value is never echoed.
        if not isinstance(base_url, str) or not base_url.strip() \
                or "{" in base_url or "}" in base_url:
            raise ProviderConfigError(
                "unresolved_url_template",
                f"{spec.name} is not ready: its endpoint URL "
                "template is unresolved (a required account id "
                "or similar value is missing/invalid); no "
                "request was sent",
                provider_id=spec.id)
        # Defence in depth behind the registry, however the
        # adapter was constructed: https (http loopback only),
        # no embedded credentials/query, never Groq.
        from friday.router.providers import _validate_base_url
        try:
            _parsed, _host = _validate_base_url(base_url)
        except ValueError:
            raise ProviderConfigError(
                "invalid_base_url",
                f"{spec.name} is not ready: its endpoint URL "
                "was refused; no request was sent",
                provider_id=spec.id)
        if _host == "groq.com" or _host.endswith(".groq.com") \
                or _is_groq_spec(spec, base_url):
            raise ProviderConfigError(
                "unsupported_provider",
                "groq is not a JARVIS provider; no request "
                "was sent", provider_id=spec.id)
        self._host = _host
        self.base_url = base_url.strip().rstrip("/")
        self._transport = transport
        self._headers_fn = headers_fn or (lambda: {})
        self.learned_quirks: List[str] = []
        self._stream_transport = stream_transport

    # -- request building --------------------------------------------
    def _headers(self, *, require_auth: bool = False) -> Dict[str, str]:
        headers = {"Accept": "application/json"}
        supplied = self._headers_fn()
        _seen_headers = {}
        if isinstance(supplied, dict):
            import re as _re
            for k, v in list(supplied.items())[:32]:
                # Header injection / request smuggling shapes
                # never reach the transport: CRLF in a NAME
                # was carried verbatim, and Host/Content-Length
                # overrides desync the real request.
                if not isinstance(k, str) or not isinstance(v, str):
                    continue
                if not _re.fullmatch(r"[A-Za-z0-9!#$%&'*+.^_`|~-]{1,64}", k):
                    continue
                if k.lower() in ("host", "content-length",
                                 "transfer-encoding", "connection"):
                    continue
                if len(v) > 8192 or any(
                        ord(c) < 0x20 or ord(c) == 0x7f for c in v):
                    continue
                _identity = _canon(k)
                if _identity in _seen_headers and \
                        _seen_headers[_identity] != v:
                    # Duplicate header identity with conflicting
                    # values is ambiguous: neither wins.
                    for _existing in list(headers):
                        if _canon(_existing) == _identity:
                            del headers[_existing]
                    _seen_headers[_identity] = None
                    continue
                if _seen_headers.get(_identity) is None and \
                        _identity in _seen_headers:
                    continue
                _seen_headers[_identity] = v
                headers[k] = v
        if require_auth and self.spec.needs_key is True \
                and self.spec.auth != "none-local" and not any(
                    k.lower() in ("authorization", "x-api-key")
                    and v.strip() for k, v in headers.items()):
            # Key vanished / toggle off between routing and
            # the call: never send the prompt payload to a
            # cloud endpoint unauthenticated.
            raise RuntimeError(
                "no key available for this provider; "
                "payload not sent")
        return headers

    def _revalidate_base_url(self) -> str:
        """Re-check base_url at request time: a mutated
        attribute must not carry auth headers to a host the
        constructor would have refused (Groq included), and
        _host must describe the URL actually used."""
        base_url = getattr(self, "base_url", "")
        if not isinstance(base_url, str) or not base_url.strip() \
                or "{" in base_url or "}" in base_url:
            raise ProviderConfigError(
                "unresolved_url_template",
                f"{self.spec.name} is not ready: its endpoint "
                "URL template is unresolved; no request was "
                "sent", provider_id=self.spec.id)
        from friday.router.providers import _validate_base_url
        try:
            _parsed, host = _validate_base_url(base_url)
        except ValueError:
            raise ProviderConfigError(
                "invalid_base_url",
                f"{self.spec.name} is not ready: its endpoint "
                "URL was refused; no request was sent",
                provider_id=self.spec.id)
        if host == "groq.com" or host.endswith(".groq.com") \
                or _is_groq_spec(self.spec, base_url):
            raise ProviderConfigError(
                "unsupported_provider",
                "groq is not a JARVIS provider; no request "
                "was sent", provider_id=self.spec.id)
        self._host = host
        self.base_url = base_url.strip().rstrip("/")
        quirks = getattr(self.spec, "quirks", ())
        if not isinstance(quirks, (tuple, list, set, frozenset)):
            # A corrupt string quirks value substring-matches
            # quirk names; it is not a quirk set.
            try:
                object.__setattr__(self.spec, "quirks", ())
            except Exception:
                pass
        return host

    def _url(self, path: str) -> str:
        self._revalidate_base_url()
        if not isinstance(path, str) or "?" in path \
                or "#" in path or "\\" in path:
            raise ProviderConfigError(
                "invalid_request_path",
                f"{self.spec.name} is not ready: its request "
                "path carries a query/fragment; keys travel "
                "in headers only, no request was sent",
                provider_id=self.spec.id)
        if "{" in path or "}" in path:
            raise ProviderConfigError(
                "unresolved_url_template",
                f"{self.spec.name} is not ready: its request "
                "path template is unresolved; no request was "
                "sent", provider_id=self.spec.id)
        return self.base_url + path

    def build_chat_payload(self, model_id: str, messages: List[dict],
                           *, role: Role = Role.EXECUTOR,
                           stream: bool = False,
                           tools: Optional[List[dict]] = None,
                           tool_choice: Any = None,
                           max_tokens: Optional[int] = None,
                           reasoning: Optional[str] = None,
                           structured: bool = False) -> Dict[str, Any]:
        # HARD free guard (owner rule: always free models).
        # OpenRouter paid ids never leave this process.
        model_id = _clean_model_id(model_id)
        messages = _validate_messages(messages)
        tools = _validate_tools(tools)
        if not isinstance(role, Role):
            try:
                role = Role(str(role).strip().lower())
            except ValueError:
                raise ValueError(f"unknown role {role!r}")
        if model_id_is_groq(model_id):
            raise ValueError(
                "groq is not a JARVIS provider; no request "
                "was sent")
        _host = self._revalidate_base_url()
        _is_openrouter = _host == "openrouter.ai" \
            or _host.endswith(".openrouter.ai") \
            or _is_openrouter_spec(self.spec, self.base_url)
        if (_is_openrouter
                or "free_suffix_models" in self.spec.quirks) and \
                not is_free_model_id(model_id):
            raise ValueError(
                f"refused non-free model for {self.spec.id}: "
                f"{model_id}")
        _model_spec = self.spec.model(model_id)
        if (_is_openrouter
                or "data_collection_deny" in self.spec.quirks) and \
                (_model_spec is None
                 or _model_spec.deny_compatible is not True):
            # Defense in depth behind routing: a deny
            # provider only ever sends models measured
            # deny-compatible.  Unknown/unprobed ids fail
            # closed locally instead of burning quota on a
            # 404, and deny is never dropped to retry.
            raise ValueError(
                f"refused non-deny-compatible model for "
                f"{self.spec.id}: {model_id}")
        if _model_spec is not None \
                and _model_spec.tools_required is True \
                and not tools:
            # Tool-only endpoint: refuse locally instead of
            # burning quota on a guaranteed 400 plain-chat call.
            raise ValueError(
                f"refused tool-less request to tool-only model "
                f"{self.spec.id}: {model_id}")
        if "paid_frontier_blocklist" in self.spec.quirks:
            from friday.router.providers import (
                CLOUDFLARE_PAID_BLOCKLIST)
            if any(b in model_id.lower()
                   for b in CLOUDFLARE_PAID_BLOCKLIST):
                raise ValueError(
                    f"refused paid-billing model for "
                    f"{self.spec.id}: {model_id}")
        budget = ROLE_BUDGETS[role]
        payload: Dict[str, Any] = {
            "model": model_id,
            "messages": messages,
            "stream": parse_bool(stream, default=False,
                                 field_name="stream"),
        }
        # Short factual answers at provider-default temperature
        # (~1.0) garble low-resource languages (measured live:
        # Hinglish/Marathi word salad). Answer/classifier roles
        # sample cool; planner/coder keep provider defaults.
        if role in (Role.ANSWER, Role.CLASSIFIER):
            payload["temperature"] = 0.2
        if isinstance(max_tokens, bool) or not isinstance(
                max_tokens, (int, float)) \
                or not _is_finite_number(max_tokens) \
                or max_tokens <= 0:
            cap = int(budget["max_tokens"])
        else:
            cap = max(1, min(int(max_tokens), 32768))
        effort = reasoning if reasoning in (
            "none", "low", "medium", "high") \
            else str(budget["reasoning"])
        # Reasoning-token headroom: on reasoning models the
        # hidden reasoning tokens are charged against
        # max_tokens, so a small caller cap (or a short role
        # budget) can be eaten whole and content comes back
        # null (measured live: 64/64 reasoning tokens, empty
        # answer).  Short roles on a provider known to burn
        # reasoning tokens reserve a floor cap; the cap is a
        # ceiling, not consumption, so headroom costs
        # nothing when thinking-off is honoured.
        if role in (Role.ANSWER, Role.CLASSIFIER,
                    Role.EXECUTOR) and (
                "chat_template_thinking_off" in self.spec.quirks
                or "openrouter_reasoning_none"
                in self.spec.quirks
                or "reasoning_effort_per_model"
                in self.spec.quirks):
            cap = max(cap, 512)
        if cap > 0:
            if "max_completion_tokens" in self.spec.quirks:
                payload["max_completion_tokens"] = cap
            else:
                payload["max_tokens"] = cap
        # NV Qwen 400s on reasoning_effort (real test): never send.
        if ("reasoning_effort_per_model" in self.spec.quirks
                and "qwen" not in model_id.lower()):
            payload["reasoning_effort"] = effort
        # Real NVIDIA test 2026-12-20: reasoning_effort=low was
        # ignored and reasoning tokens ate max_tokens, returning
        # content=null. chat_template_kwargs enable_thinking=false
        # fixed it (classifier 0.51s, correct label).
        # Thinking-off also at planner/coder medium: reasoning
        # tokens ate max_tokens and returned empty content.
        # An explicit reasoning="none" is the strongest form
        # of the same request, so it maps to thinking-off
        # too (reasoning_effort=none alone is ignored the
        # same way low was).
        if ("chat_template_thinking_off" in self.spec.quirks
                and effort in ("none", "low", "medium")):
            payload["chat_template_kwargs"] = {
                "enable_thinking": False}
        # Real OpenRouter test 2026-12-20: NVIDIA Lightning via
        # OpenRouter ignored reasoning exclude/low and reasoning
        # tokens ate max_tokens (content empty). reasoning
        # effort=none fixed it: classifier 0.54s correct.
        if "openrouter_reasoning_none" in self.spec.quirks:
            if _model_spec is not None and \
                    _model_spec.reasoning_mandatory:
                # Reasoning-mandatory endpoint (400 on
                # effort=none, measured live): send a real
                # effort at the role's level instead.
                payload["reasoning"] = {"effort": (
                    "low" if effort in ("none", "low")
                    else effort)}
            elif effort in ("none", "low", "medium"):
                payload["reasoning"] = {"effort": "none"}
        if _is_openrouter \
                or "data_collection_deny" in self.spec.quirks:
            payload["provider"] = {"data_collection": "deny"}
        if tools:
            payload["tools"] = tools
            if tool_choice is not None:
                if ("named_tool_choice_unenforced" in self.spec.quirks
                        and isinstance(tool_choice, dict)):
                    # Serve may ignore the name; validate locally.
                    payload["tool_choice"] = "auto"
                else:
                    payload["tool_choice"] = tool_choice
        if parse_bool(structured, default=False,
                      field_name="structured"):
            payload["response_format"] = {"type": "json_object"}
        return payload

    # -- calls ---------------------------------------------------------
    def _catalogue_url(self, *, query=None, url=None) -> str:
        """Catalogue endpoint URL for one page.

        ``query`` adds/replaces pagination params on the seeded
        catalogue path. ``url`` is a provider-supplied next-page
        link (Link header / body): it is followed only when it
        resolves to the exact catalogue endpoint on the exact
        base origin, so a hostile/broken catalogue can never
        redirect the auth header to another host, scheme, port
        or path. Anything else raises ValueError before any
        request is sent; the caller treats that as an
        incomplete catalogue, never as removals."""
        from urllib.parse import (parse_qsl, quote, urlencode,
                                  urljoin, urlsplit, urlunsplit)
        endpoint = self._url(self.spec.catalogue_path)
        if url is not None:
            if not isinstance(url, str) or not url.strip() \
                    or len(url) > 4096 or any(
                        c <= " " or c == "\x7f" for c in url):
                raise ValueError("invalid catalogue next link")
            resolved = urljoin(endpoint, url.strip())
            base = urlsplit(self.base_url)
            want = urlsplit(endpoint)
            got = urlsplit(resolved)
            if got.scheme != base.scheme \
                    or got.hostname != base.hostname \
                    or got.port != base.port \
                    or got.username or got.password \
                    or got.path != want.path \
                    or _credential_query_key(got.query):
                raise ValueError(
                    "catalogue next link leaves the provider "
                    "catalogue endpoint; not followed")
            return urlunsplit((got.scheme, got.netloc, got.path,
                               got.query, ""))
        if not query:
            return endpoint
        parts = urlsplit(endpoint)
        params = dict(parse_qsl(parts.query,
                                keep_blank_values=True))
        for key, value in query.items():
            if not isinstance(key, str) or not key \
                    or len(key) > 64 or any(
                        c <= " " or c == "\x7f" for c in key) \
                    or not isinstance(value, str) \
                    or len(value) > 2048 or any(
                        c < " " or c == "\x7f" for c in value):
                raise ValueError("invalid catalogue page query")
            if _credential_query_key(key):
                raise ValueError(
                    "catalogue query must not carry credentials; "
                    "keys travel in headers only")
            params[key] = value
        return urlunsplit((parts.scheme, parts.netloc, parts.path,
                           urlencode(params, quote_via=quote), ""))

    def list_models(self, timeout_s: float = 10.0, *,
                    query=None, url=None) -> TransportResponse:
        return self._transport(
            "GET", self._catalogue_url(query=query, url=url),
            self._headers(), None, _clean_timeout(timeout_s, 10.0))

    def probe_model(self, model_id: str,
                    timeout_s: float = 10.0) -> TransportResponse:
        # Slash in the id is part of the path, not encoded --
        # but dot segments/query/fragment would walk the auth
        # header to a different endpoint on the host.
        model_id = _clean_model_id(model_id)
        if model_id_is_groq(model_id):
            raise ValueError(
                "groq is not a JARVIS provider; no request "
                "was sent")
        if any(seg in (".", "..") for seg in model_id.split("/")) \
                or any(c in model_id for c in "?#\\%"):
            raise ValueError(
                "invalid model id; no request was sent")
        return self._transport(
            "GET", self._url(f"/models/{model_id}"),
            self._headers(), None, _clean_timeout(timeout_s, 10.0))

    def chat(self, model_id: str, messages: List[dict], *,
             role: Role = Role.EXECUTOR,
             tools: Optional[List[dict]] = None,
             tool_choice: Any = None,
             max_tokens: Optional[int] = None,
             reasoning: Optional[str] = None,
             structured: bool = False,
             timeout_s: Optional[float] = None) -> ChatResult:
        if not isinstance(role, Role):
            try:
                role = Role(str(role).strip().lower())
            except ValueError:
                raise ValueError(f"unknown role {role!r}")
        deadline = _clean_timeout(
            timeout_s, float(ROLE_BUDGETS[role]["deadline_s"]))
        payload = self.build_chat_payload(
            model_id, messages, role=role, tools=tools,
            tool_choice=tool_choice, max_tokens=max_tokens,
            reasoning=reasoning, structured=structured)
        _started = time.monotonic()
        resp = self._transport(
            "POST", self._url("/chat/completions"),
            self._headers(require_auth=True), payload, deadline)
        stripped: List[str] = []
        _retry_sent = False
        _detail = _error_detail(resp).lower() if resp.status == 400 \
            else ""
        if resp.status == 400 and "degraded" not in _detail \
                and not any(phrase in _detail for phrase in (
                    "context length", "context_length",
                    "too many tokens", "maximum context",
                    "token limit", "prompt is too long",
                    # Credits/payment 400 is a paywall, not a
                    # param quirk: resending stripped hits it
                    # again and burns the attempt.
                    "insufficient credits", "insufficient_credits",
                    "payment required", "payment_required",
                    "insufficient quota", "quota exceeded",
                    "billing required")):
            # A context-too-long 400 is request-shaped, not a
            # param quirk: stripping and resending the same
            # oversized prompt burns quota for the same refusal.
            # Strip named param; NV Qwen 400 often does not name
            # reasoning_effort, so strip it unnamed once too.
            param = _unsupported_param(resp)
            if param is None and "reasoning_effort" in payload \
                    and not any(name in _detail for name in (
                        "tools", "tool_choice", "response_format")):
                # Unnamed-400 fallback only when the provider
                # did not name a semantic param we must keep.
                param = "reasoning_effort"
            _spec = self.spec.model(model_id)
            if param and param in payload and param != "model" \
                    and not (param == "tools" and _spec is not None
                             and _spec.tools_required):
                payload = {k: v for k, v in payload.items()
                           if k != param}
                stripped.append(param)
                # Dedupe on the stored form: checking the bare
                # param grew the list with one duplicate per
                # call, unbounded.
                learned = f"strip:{param}"
                if learned not in self.learned_quirks \
                        and len(self.learned_quirks) < 64:
                    self.learned_quirks.append(learned)
                _remaining = deadline - (time.monotonic() - _started)
                if _remaining > 0.25:
                    resp = self._transport(
                        "POST", self._url("/chat/completions"),
                        self._headers(require_auth=True), payload,
                        _remaining)
                    _retry_sent = True
        result = _parse_chat(
            resp, stripped, requested_model=model_id,
            detect_reroute=(
                "silent_reroute_detect" in self.spec.quirks),
            expect_tool=(tool_choice == "required"
                         or isinstance(tool_choice, dict)),
            structured=parse_bool(structured, default=False,
                                  field_name="structured"),
            tools=tools, tool_choice=tool_choice)
        # A stripped-param retry actually sent is a second
        # provider request: quota accounting counts both
        # (see ChatResult). A retry the deadline suppressed
        # never left the machine and must not be counted.
        result.requests_made = 1 + (1 if _retry_sent else 0)
        if result.ok:
            # Missing/zero usage is not free usage: TPM and
            # neuron budgets would read a large call as 0.
            # Estimate from what actually crossed the wire.
            if not result.tokens_in:
                prompt_chars = len(json.dumps(
                    payload.get("messages") or [],
                    default=str))
                result.tokens_in = max(1, prompt_chars // 4)
            if not result.tokens_out:
                out_chars = len(result.text) + len(json.dumps(
                    result.tool_calls, default=str))
                result.tokens_out = max(1, out_chars // 4)
        return result

    def chat_stream(self, model_id: str, messages: List[dict], *,
                    role: Role = Role.EXECUTOR,
                    timeout_s: Optional[float] = None):
        """Yield content deltas (SSE). Raises RuntimeError with a
        plain detail on HTTP/transport failure before/without
        tokens; caller falls back only if nothing was yielded."""
        if not isinstance(role, Role):
            try:
                role = Role(str(role).strip().lower())
            except ValueError:
                raise ValueError(f"unknown role {role!r}")
        deadline = _clean_timeout(
            timeout_s, float(ROLE_BUDGETS[role]["deadline_s"]))
        payload = self.build_chat_payload(
            model_id, messages, role=role, stream=True)
        transport = self._stream_transport or urllib_stream_transport
        yield from transport(
            self._url("/chat/completions"),
            self._headers(require_auth=True), payload, deadline)

    def embeddings(self, model_id: str, inputs: List[str], *,
                   input_type: str = "passage",
                   timeout_s: float = 10.0) -> ChatResult:
        model_id = _clean_model_id(model_id)
        # Revalidate at request time like chat: a mutated
        # base_url must not carry embeddings (often personal
        # memory text) to a host the stale _host never saw,
        # bypassing the free/deny hard rules.
        if model_id_is_groq(model_id):
            raise ValueError(
                "groq is not a JARVIS provider; no request "
                "was sent")
        _host = self._revalidate_base_url()
        _is_openrouter = _host == "openrouter.ai" \
            or _host.endswith(".openrouter.ai") \
            or _is_openrouter_spec(self.spec, self.base_url)
        if (_is_openrouter
                or "free_suffix_models" in self.spec.quirks) and \
                not is_free_model_id(model_id):
            raise ValueError(
                f"refused non-free model for {self.spec.id}: "
                f"{model_id}")
        if _is_openrouter \
                or "data_collection_deny" in self.spec.quirks:
            _model_spec = self.spec.model(model_id)
            if _model_spec is None \
                    or _model_spec.deny_compatible is not True:
                raise ValueError(
                    f"refused non-deny-compatible model for "
                    f"{self.spec.id}: {model_id}")
        if not isinstance(inputs, (list, tuple)) or not inputs \
                or len(inputs) > 256 or not all(
                    isinstance(i, str) and len(i) <= 100000
                    for i in inputs):
            raise ValueError("embedding inputs must be bounded text")
        if input_type not in ("passage", "query"):
            input_type = "passage"
        payload: Dict[str, Any] = {"model": model_id,
                                   "input": list(inputs)}
        if _is_openrouter \
                or "data_collection_deny" in self.spec.quirks:
            payload["provider"] = {"data_collection": "deny"}
        if "input_type_embeddings" in self.spec.quirks:
            payload["input_type"] = input_type
        resp = self._transport(
            "POST", self._url("/embeddings"),
            self._headers(require_auth=True),
            payload, _clean_timeout(timeout_s, 10.0))
        headers = dict(resp.headers) \
            if isinstance(resp.headers, dict) else {}
        latency = resp.latency_s if isinstance(
            resp.latency_s, (int, float)) \
            and not isinstance(resp.latency_s, bool) \
            and _is_finite_number(resp.latency_s) else 0.0
        result = ChatResult(ok=False, status=resp.status,
                            latency_s=max(0.0, float(latency)),
                            headers=headers)
        if resp.status == 200 and isinstance(resp.body, dict) \
                and not resp.body.get("error"):
            data = resp.body.get("data")
            vectors = []
            if isinstance(data, list) and len(data) == len(inputs):
                # Rows carry their input index: a shuffled or
                # duplicate-index response zipped positionally
                # pairs vectors with the wrong texts.
                indexes = [row.get("index") if isinstance(
                    row, dict) else None for row in data]
                if all(isinstance(i, int)
                       and not isinstance(i, bool)
                       for i in indexes):
                    if sorted(indexes) != list(range(len(data))):
                        data = []
                    else:
                        data = [row for _, row in sorted(
                            zip(indexes, data),
                            key=lambda pair: pair[0])]
                elif any(i is not None for i in indexes):
                    data = []
                dims = None
                for row in data:
                    vec = row.get("embedding") \
                        if isinstance(row, dict) else None
                    if not isinstance(vec, list) or not vec \
                            or len(vec) > 65536 or not all(
                                _is_finite_number(v) for v in vec):
                        vectors = []
                        break
                    if dims is None:
                        dims = len(vec)
                    elif len(vec) != dims:
                        vectors = []
                        break
                    vectors.append(row)
            usage = resp.body.get("usage")
            if isinstance(usage, dict):
                result.tokens_in, _ = _parse_usage(usage)
            if vectors and not result.tokens_in:
                result.tokens_in = max(
                    1, sum(len(i) for i in inputs) // 4)
            if vectors:
                result.ok = True
                result.text = f"{len(vectors)} vectors"
            else:
                # 200 with partial/NaN vectors is not success:
                # callers zip inputs to vectors positionally.
                result.detail = "incomplete embeddings response"
        else:
            result.detail = _error_detail(resp)
        return result

def _unsupported_param(resp: TransportResponse) -> Optional[str]:
    blob = ""
    if isinstance(resp.body, dict):
        err = resp.body.get("error") or {}
        if isinstance(err, dict):
            blob = " ".join(str(err.get(k, "")) for k in
                            ("message", "param", "code"))
    blob = (blob + " " + (resp.text or "")).lower()
    if "unsupported" not in blob and "unknown" not in blob \
            and "not supported" not in blob and "invalid" not in blob:
        return None
    for param in _STRIPPABLE:
        if param in blob:
            return param
    return None


def _error_detail(resp: TransportResponse) -> str:
    """Plain-language detail from an error body, truncated. Error
    bodies come from the provider; they are never echoed with the
    request, and anything key-shaped is redacted defensively."""
    detail = ""
    if isinstance(resp.body, dict):
        err = resp.body.get("error")
        if isinstance(err, dict):
            # Only real strings: str()-ing a corrupt message
            # object echoes whatever its repr carries.
            msg = err.get("message", "")
            detail = msg if isinstance(msg, str) else ""
            meta = err.get("metadata") or {}
            raw = meta.get("raw") if isinstance(meta, dict) else ""
            if isinstance(raw, str) and raw:
                # OpenRouter wraps upstream errors in metadata.raw
                # (e.g. DEGRADED); surface it, redacted.
                detail = (detail + " | " + raw[:20000]).strip(" |")
        elif isinstance(err, str):
            detail = err
        if not detail:
            body_detail = resp.body.get("detail", "")
            detail = body_detail if isinstance(
                body_detail, str) else ""
    if not detail:
        detail = resp.text if isinstance(resp.text, str) else ""
    # Redact a wider window than shown so a secret split by
    # the display cap does not leak its first half.
    return redact(detail[:20000])[:300]


def redact(text: str) -> str:
    """Defensive redaction of key-shaped strings in any text that
    might reach logs, panel or prompts.

    Every pattern below is gated on a cheap necessary-condition
    substring check, and the label-prefix repetitions are
    bounded: the compound/glued label patterns otherwise
    backtrack quadratically over a long alphanumeric run with
    no label in it (20k chars took ~21s; a 1000-notification
    burst of 1k-char texts took ~1 minute), which is exactly
    the shape of provider error bodies and command output.
    The guards cannot skip a real match -- each is a literal
    the pattern itself requires -- and a glued label can
    always match starting within 64 chars of the label, so
    bounding its prefix loses no redaction.

    Key shapes are not the whole story (prod2-d): a provider
    error echoing the prompt ("my code word is ...",
    "locker code is ...", "password is ...") rode verbatim
    into panel detail, vault status at rest and logs because
    this lane never ran the prose redactor.  The strong
    secrets_text redactor therefore runs last; it is bounded
    (~10ms at the 20k detail cap, ~0.07ms on short status
    strings) and leaves benign provider errors verbatim."""
    import re
    if not isinstance(text, str):
        text = str(text or "")
    if "-----BEGIN" in text:
        text = re.sub(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?"
                      r"-----END [A-Z ]*PRIVATE KEY-----",
                      "[redacted]", text, flags=re.S)
    if any(m in text for m in ("nvapi", "gsk", "sk", "AIza")):
        text = re.sub(r"(nvapi|gsk|sk-or|sk|AIza)[-_A-Za-z0-9]{8,}",
                      r"\1-[redacted]", text)
    if any(m in text for m in
           ("AKIA", "ghp_", "github_pat_", "xox", "eyJ")):
        text = re.sub(r"\b(AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,}|"
                      r"github_pat_[A-Za-z0-9_]{20,}|"
                      r"xox[baprs]-[A-Za-z0-9-]{10,}|"
                      r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\."
                      r"[A-Za-z0-9_-]{8,})\b", "[redacted]", text)
    # URL userinfo + secret query params leak in error text.
    if "://" in text and "@" in text:
        text = re.sub(r"(://)[^/@\s:]+(?::[^/@\s]*)?@",
                      r"\1[redacted]@", text)
    if ("?" in text or "&" in text) and "=" in text:
        text = re.sub(
            r"(?i)([?&](?:api[_-]?key|access[_-]?token|token|secret|"
            r"password|passwd|auth|session|key|sig|signature)=)"
            r"[^&\s\"']+", r"\1[redacted]", text)
    lower = text.lower()
    if any(m in lower for m in ("bearer", "basic", "digest")):
        text = re.sub(r"(?i)\b(Bearer|Basic|Digest)\s+\S+",
                      r"\1 [redacted]", text)
        lower = text.lower()
    if "cookie" in lower:
        text = re.sub(r"(?i)\b(set-cookie|cookie)\s*:\s*[^\r\n]+",
                      r"\1: [redacted]", text)
        lower = text.lower()
    if "cookie" in lower or "session" in lower:
        text = re.sub(r"(?i)\b(cookie|session)\s*=\s*[^;\s,]+",
                      r"\1=[redacted]", text)
    if ":" in text or "=" in text:
        text = re.sub(r'(?i)("?(?:user_id|account_id|api_key|token|'
                      r'password|passwd|secret|authorization|'
                      r'x-api-key)"?\s*[:=]\s*"?)[^"\s,}]+',
                      r"\1[redacted]", text)
        # Compound/variant key names: apikey, api-key,
        # client_secret, refresh_token, otp, pin, cvv, auth...
        # Prefix segments are bounded (real compound labels
        # are short; the glued pattern below still catches a
        # label glued behind a longer run).
        text = re.sub(
            r"(?i)(\b(?:[a-z0-9]{1,64}[_-]){0,6}(?:api[_-]?key|apikey|"
            r"client[_-]?secret|secret(?:[_-]?key)?|"
            r"(?:access|refresh|auth|bearer|id)[_-]?token|token\d*|"
            r"password|passwd|otp|pin|cvv|cvc|private[_-]?key|"
            r"session(?:[_-]?id)?|cookie\d*|auth)"
            r"(?:[_-][a-z0-9]{1,64})?\s*[:=]\s*['\"]?)"
            r"[^'\"\s,}]+", r"\1[redacted]", text)
        # Glued camelCase / fullwidth / zero-width labels:
        # xApiKey=, tokenValue:, secretKey=, fullwidth apikey=.
        text = re.sub(
            r"(?i)((?:[A-Za-z0-9_\u200b-]{0,64}?"
            r"(?:api[_\u200b-]?key|secret[_\u200b-]?key|"
            r"access[_\u200b-]?token|refresh[_\u200b-]?token|"
            r"auth[_\u200b-]?token|token|password|passwd|"
            r"credential|private[_\u200b-]?key)"
            r"(?:value|hash)?)\s*[:=]\s*['\"]?)"
            r"[^'\"\s,}]+", r"\1[redacted]", text)
        text = re.sub(
            r"((?:\uff41\uff50\uff49\uff4b\uff45\uff59|"
            r"\uff54\uff4f\uff4b\uff45\uff4e|"
            r"\uff50\uff41\uff53\uff53\uff57\uff4f\uff52\uff44)"
            r"\s*[:=]\s*['\"]?)[^'\"\s,}\]]+",
            r"\1[redacted]", text)
    try:
        from friday.secrets_text import redact as _strong
        return _strong(text)
    except Exception as exc:  # noqa: BLE001 - fail closed
        # The prose layer is the one that knows code-word /
        # locker / password prose; presenting the key-shape
        # pass alone as safe would leak exactly those.
        return f"[redaction unavailable: {type(exc).__name__}]"

def _usage_count(value) -> int:
    """One usage field: ints, integral floats and numeric
    strings count; bool/negative/NaN/garbage is unknown (0)."""
    if isinstance(value, str) and value.strip().isdigit() \
            and len(value.strip()) <= 12:
        value = int(value.strip())
    return _clean_count(value)


def _parse_usage(usage) -> tuple:
    """(tokens_in, tokens_out) across provider dialects.

    prompt/completion_tokens and input/output_tokens are the
    same accounting in different dialects; a total-only usage
    still sums exactly (remainder lands on the missing side)
    instead of recording a landed call as zero tokens."""
    if not isinstance(usage, dict):
        return 0, 0
    folded = {_canon(k): v for k, v in usage.items()
              if isinstance(k, str)}
    tokens_in = _usage_count(folded.get(
        "prompt_tokens", folded.get("input_tokens", 0)))
    tokens_out = _usage_count(folded.get(
        "completion_tokens", folded.get("output_tokens", 0)))
    total = _usage_count(folded.get("total_tokens", 0))
    if total > tokens_in + tokens_out:
        remainder = total - tokens_in - tokens_out
        if not tokens_in and not tokens_out:
            # Total-only: split so the sum stays exact and
            # neither side reads as zero/free.
            tokens_in = total // 2
            tokens_out = total - tokens_in
        elif not tokens_out:
            tokens_out = remainder
        elif not tokens_in:
            tokens_in = remainder
        else:
            tokens_out += remainder
    return tokens_in, tokens_out


def named_tool_choice(tool_choice) -> str:
    if isinstance(tool_choice, dict):
        fn = tool_choice.get("function")
        name = fn.get("name") if isinstance(fn, dict) \
            else tool_choice.get("name")
        if isinstance(name, str) and name.strip():
            return name.strip()
    return ""


def _schema_type_ok(value, type_name) -> bool:
    if type_name == "string":
        return isinstance(value, str)
    if type_name == "integer":
        return isinstance(value, int) \
            and not isinstance(value, bool)
    if type_name == "number":
        return isinstance(value, (int, float)) \
            and not isinstance(value, bool) \
            and _is_finite_number(value)
    if type_name == "boolean":
        return isinstance(value, bool)
    if type_name == "object":
        return isinstance(value, dict)
    if type_name == "array":
        return isinstance(value, list)
    if type_name == "null":
        return value is None
    return False  # unknown declared type: fail closed


def _args_match_schema(value, schema, depth=0, root=None) -> bool:
    """Bounded JSON-Schema subset for tool arguments.

    The offered schema is the caller's contract for what may
    execute: a model returning count="three", a missing
    required field, an enum violation or an undeclared extra
    property has not made the call that was offered. Unknown
    annotation keywords (description/format/examples) are
    ignored; a corrupt schema shape fails closed."""
    if depth > 16:
        return False
    if schema is None:
        return True
    if isinstance(schema, bool):
        return schema
    if not isinstance(schema, dict):
        return False
    def _strict_equal(left, right):
        # JSON true is not the number 1 (Python == says it
        # is): a bool/int swap is a different argument, at
        # any nesting depth. Numbers compare numerically.
        if isinstance(left, bool) or isinstance(right, bool):
            return type(left) is type(right) and left == right
        if isinstance(left, dict) and isinstance(right, dict):
            return set(left) == set(right) and all(
                _strict_equal(left[k], right[k]) for k in left)
        if isinstance(left, (list, tuple)) and isinstance(
                right, (list, tuple)):
            return len(left) == len(right) and all(
                _strict_equal(a, b)
                for a, b in zip(left, right))
        if isinstance(left, (dict, list, tuple)) or isinstance(
                right, (dict, list, tuple)):
            return False
        return left == right

    if root is None:
        root = schema
    if "$ref" in schema:
        # Only a local pointer into the offered schema can
        # be honoured; an external/unresolvable ref is a
        # contract we cannot check, so it fails closed.
        ref = schema["$ref"]
        target = root
        if not isinstance(ref, str) or not ref.startswith("#/"):
            return False
        for part in ref[2:].split("/"):
            part = part.replace("~1", "/").replace("~0", "~")
            if isinstance(target, dict) and part in target:
                target = target[part]
            elif isinstance(target, (list, tuple)) and \
                    part.isdigit() and int(part) < len(target):
                target = target[int(part)]
            else:
                return False
        if not _args_match_schema(value, target, depth + 1, root):
            return False

    if "const" in schema and not _strict_equal(
            value, schema["const"]):
        return False
    enum = schema.get("enum")
    if enum is not None:
        if not isinstance(enum, (list, tuple)) or not any(
                _strict_equal(value, option)
                for option in enum[:1024]):
            return False
    if "if" in schema:
        branch = "then" if _args_match_schema(
            value, schema["if"], depth + 1, root) else "else"
        if branch in schema and not _args_match_schema(
                value, schema[branch], depth + 1, root):
            return False
    for key, combiner in (("allOf", all), ("anyOf", any)):
        subs = schema.get(key)
        if subs is not None:
            if not isinstance(subs, (list, tuple)) or not subs \
                    or not combiner(
                        _args_match_schema(value, sub, depth + 1, root)
                        for sub in subs[:32]):
                return False
    one_of = schema.get("oneOf")
    if one_of is not None:
        if not isinstance(one_of, (list, tuple)) or sum(
                1 for sub in one_of[:32]
                if _args_match_schema(value, sub, depth + 1, root)) != 1:
            return False
    if "not" in schema and _args_match_schema(
            value, schema["not"], depth + 1, root):
        return False
    declared = schema.get("type")
    if declared is not None:
        types = declared if isinstance(
            declared, (list, tuple)) else [declared]
        if not types or not all(
                isinstance(t, str) for t in types) or not any(
                _schema_type_ok(value, t) for t in types):
            return False
    if isinstance(value, (int, float)) \
            and not isinstance(value, bool):
        for key, check in (
                ("minimum", lambda v, b: v >= b),
                ("maximum", lambda v, b: v <= b),
                ("exclusiveMinimum", lambda v, b: v > b),
                ("exclusiveMaximum", lambda v, b: v < b)):
            bound = schema.get(key)
            if bound is not None:
                if not _is_finite_number(bound) \
                        or not check(float(value), float(bound)):
                    return False
        multiple = schema.get("multipleOf")
        if multiple is not None:
            if not _is_finite_number(multiple) \
                    or float(multiple) <= 0:
                return False
            quotient = float(value) / float(multiple)
            if abs(quotient - round(quotient)) > 1e-9:
                return False
    if isinstance(value, str):
        for key, check in (
                ("minLength", lambda v, b: len(v) >= b),
                ("maxLength", lambda v, b: len(v) <= b)):
            bound = schema.get(key)
            if bound is not None:
                if not isinstance(bound, int) \
                        or isinstance(bound, bool) or bound < 0 \
                        or not check(value, bound):
                    return False
        pattern = schema.get("pattern")
        if pattern is not None:
            if not isinstance(pattern, str) \
                    or len(pattern) > 512:
                return False
            import re as _re
            try:
                if not _re.search(pattern, value[:100000]):
                    return False
            except _re.error:
                return False
        _decoded = None
        encoding = schema.get("contentEncoding")
        if isinstance(encoding, str):
            # Encoding names are case-insensitive spellings
            # of one contract (BASE64 is base64).
            encoding = encoding.strip().lower().replace(
                "_", "-")
            # MIME alias spellings are the same contract.
            encoding = {"base-64": "base64",
                        "x-base64": "base64",
                        "x-base-64": "base64",
                        "b64": "base64",
                        "base64-url": "base64url",
                        "urlsafe-base64": "base64url",
                        "base-32": "base32",
                        "base32-hex": "base32hex",
                        "base-16": "base16",
                        "7-bit": "7bit",
                        "8-bit": "8bit"}.get(
                            encoding, encoding)
        if isinstance(encoding, str) and encoding in (
                "base64", "base32", "base16", "base64url",
                "quoted-printable", "7bit", "8bit",
                "binary", "base32hex", "uuencode",
                "x-uuencode", "x-uue"):
            # Declared content encoding is part of the
            # contract: undecodable bytes were not the
            # offered call.
            import base64 as _b64
            import binascii as _binascii
            try:
                # contentMediaType/contentSchema judge the
                # decoded content, so keep the decoded text.
                if encoding == "base64":
                    _decoded = _b64.b64decode(
                        value, validate=True)
                elif encoding == "base64url":
                    import re as _re_enc
                    if not _re_enc.fullmatch(
                            r"[A-Za-z0-9_-]*={0,2}", value):
                        return False
                    _decoded = _b64.b64decode(
                        value + "=" * (-len(value) % 4),
                        altchars=b"-_", validate=True)
                elif encoding == "quoted-printable":
                    import quopri as _quopri
                    import re as _re_enc
                    if _re_enc.search(
                            r"=(?![0-9A-Fa-f]{2})", value):
                        return False
                    _decoded = _quopri.decodestring(
                        value.encode("ascii"))
                elif encoding in ("7bit", "8bit", "binary"):
                    _decoded = value.encode(
                        "ascii" if encoding == "7bit"
                        else "latin-1")
                elif encoding == "base32":
                    _decoded = _b64.b32decode(value)
                elif encoding == "base32hex":
                    _decoded = _b64.b32hexdecode(value)
                elif encoding in ("uuencode", "x-uuencode",
                                  "x-uue"):
                    _decoded = _binascii.a2b_uu(
                        value.encode("ascii"))
                else:
                    _decoded = _b64.b16decode(value)
            except (_binascii.Error, ValueError,
                    UnicodeEncodeError, UnicodeDecodeError):
                return False
        media = schema.get("contentMediaType")
        if isinstance(media, str):
            # Declared media type is part of the contract: a
            # JSON-typed argument that is not JSON (strict:
            # no duplicate keys / non-finite numbers) was not
            # the offered call. Other media stay annotations.
            media = media.split(";")[0].strip().lower()
            if media in ("application/json", "text/json",
                         "application/x-json",
                         "text/x-json") or \
                    media.endswith("+json") or \
                    schema.get("contentSchema") is not None:
                try:
                    parsed = parse_strict_json(
                        _decoded.decode("utf-8")
                        if isinstance(_decoded, bytes)
                        else value)
                except (ValueError, TypeError,
                        RecursionError, UnicodeDecodeError):
                    return False
                # contentSchema is the contract for the
                # decoded JSON value, not an annotation: a
                # JSON string decoding to the wrong shape
                # was not the offered call.
                content_schema = schema.get("contentSchema")
                if content_schema is not None and not \
                        _args_match_schema(
                            parsed, content_schema,
                            depth + 1, root):
                    return False
        elif schema.get("contentSchema") is not None:
            # A declared contentSchema is the contract for
            # the decoded content even when no media type
            # rides along: decoded non-JSON, or JSON of the
            # wrong shape, was not the offered call.
            try:
                parsed = parse_strict_json(
                    _decoded.decode("utf-8")
                    if isinstance(_decoded, bytes) else value)
            except (ValueError, TypeError,
                    RecursionError, UnicodeDecodeError):
                return False
            if not _args_match_schema(
                    parsed, schema["contentSchema"],
                    depth + 1, root):
                return False
        fmt = schema.get("format")
        if isinstance(fmt, str):
            # Format names are case/underscore spellings of
            # one contract (Email, DATE, date_time).
            fmt = fmt.strip().lower().replace("_", "-")
        if isinstance(fmt, str) and fmt in (
                "email", "idn-email", "date", "date-time",
                "time", "uri", "url", "uri-reference",
                "uri-template", "uuid", "ipv4", "ipv6",
                "hostname", "duration", "regex",
                "json-pointer", "relative-json-pointer",
                "byte"):
            # A declared format is part of the contract: an
            # email argument that is not an email has not
            # made the offered call. Unknown formats stay
            # annotations.
            import re as _re2
            ok = False
            if fmt in ("email", "idn-email"):
                ok = bool(_re2.fullmatch(
                    r"[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}",
                    value))
            elif fmt == "date":
                import datetime as _dt
                try:
                    ok = bool(_re2.fullmatch(
                        r"\d{4}-\d{2}-\d{2}", value)) and \
                        _dt.date.fromisoformat(value) is not None
                except ValueError:
                    ok = False
            elif fmt == "date-time":
                import datetime as _dt
                try:
                    ok = "T" in value and _dt.datetime.fromisoformat(
                        value.replace("Z", "+00:00")) is not None
                except ValueError:
                    ok = False
            elif fmt == "time":
                ok = bool(_re2.fullmatch(
                    r"([01]\d|2[0-3]):[0-5]\d"
                    r"(:[0-5]\d(\.\d+)?)?"
                    r"([zZ]|[+-]\d{2}:?\d{2})?", value))
            elif fmt in ("uri", "url"):
                from urllib.parse import urlparse as _up
                parsed = _up(value)
                ok = bool(parsed.scheme and parsed.netloc) \
                    and not any(c.isspace() for c in value)
            elif fmt == "uuid":
                import uuid as _uuid
                try:
                    ok = str(_uuid.UUID(value)) == value.lower()
                except (ValueError, AttributeError):
                    ok = False
            elif fmt in ("ipv4", "ipv6"):
                import ipaddress as _ip
                try:
                    addr = _ip.ip_address(value)
                    ok = addr.version == (4 if fmt == "ipv4" else 6)
                except ValueError:
                    ok = False
            elif fmt == "duration":
                # ISO 8601 duration: P..Y..M..DT..H..M..S /
                # P..W, at least one component, T needs one.
                ok = bool(_re2.fullmatch(
                    r"P(?:\d+(?:[.,]\d+)?Y)?"
                    r"(?:\d+(?:[.,]\d+)?M)?"
                    r"(?:\d+(?:[.,]\d+)?W)?"
                    r"(?:\d+(?:[.,]\d+)?D)?"
                    r"(?:T(?:\d+(?:[.,]\d+)?H)?"
                    r"(?:\d+(?:[.,]\d+)?M)?"
                    r"(?:\d+(?:[.,]\d+)?S)?)?", value)) \
                    and any(c.isdigit() for c in value) \
                    and not value.endswith("T")
            elif fmt == "regex":
                try:
                    ok = len(value) <= 512 and \
                        _re2.compile(value) is not None
                except _re2.error:
                    ok = False
            elif fmt == "json-pointer":
                # RFC 6901: empty, or /-separated reference
                # tokens with ~0/~1 escapes only.
                ok = value == "" or (
                    value.startswith("/")
                    and not _re2.search(r"~(?![01])", value))
            elif fmt == "uri-reference":
                from urllib.parse import urlparse as _up2
                try:
                    _up2(value)
                    ok = bool(value) and not any(
                        c.isspace() or c in '<>"{}|\\^`'
                        for c in value)
                except ValueError:
                    ok = False
            elif fmt == "uri-template":
                # RFC 6570: balanced {...} expressions, no
                # bare braces/spaces outside them.
                ok = bool(value) and not any(
                    c.isspace() for c in value)
                _depth = 0
                for _ch in value:
                    if _ch == "{":
                        _depth += 1
                    elif _ch == "}":
                        _depth -= 1
                    if _depth < 0 or _depth > 1:
                        ok = False
                        break
                ok = ok and _depth == 0 and "{}" not in value
            elif fmt == "relative-json-pointer":
                ok = bool(_re2.fullmatch(
                    r"(?:0|[1-9]\d*)(?:#|(?:/(?:[^~/]|~[01])*)*)?",
                    value))
            elif fmt == "byte":
                import base64 as _b64f
                import binascii as _binf
                try:
                    _b64f.b64decode(value, validate=True)
                    ok = True
                except (_binf.Error, ValueError):
                    ok = False
            elif fmt == "hostname":
                ok = bool(_re2.fullmatch(
                    r"[A-Za-z0-9]([A-Za-z0-9-]{0,61}"
                    r"[A-Za-z0-9])?(\.[A-Za-z0-9]"
                    r"([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*",
                    value)) and len(value) <= 253
            if not ok:
                return False
    if isinstance(value, list):
        for key, check in (
                ("minItems", lambda v, b: len(v) >= b),
                ("maxItems", lambda v, b: len(v) <= b)):
            bound = schema.get(key)
            if bound is not None:
                if not isinstance(bound, int) \
                        or isinstance(bound, bool) or bound < 0 \
                        or not check(value, bound):
                    return False
        if schema.get("uniqueItems") is True:
            def _marker(item):
                # JSON numbers are one type (1 == 1.0 is a
                # duplicate); true is not 1.
                if isinstance(item, bool):
                    return ("bool", item)
                if isinstance(item, (int, float)):
                    return ("num", float(item))
                if isinstance(item, dict):
                    return ("obj", tuple(sorted(
                        (k, _marker(v))
                        for k, v in item.items())))
                if isinstance(item, (list, tuple)):
                    return ("arr", tuple(
                        _marker(v) for v in item))
                return ("val", json.dumps(item, default=str))

            seen = []
            for item in value[:1024]:
                marker = _marker(item)
                if marker in seen:
                    return False
                seen.append(marker)
        contains = schema.get("contains")
        if contains is not None:
            matches = sum(
                1 for item in value[:1024]
                if _args_match_schema(item, contains, depth + 1, root))
            min_contains = schema.get("minContains", 1)
            max_contains = schema.get("maxContains")
            if not isinstance(min_contains, int) \
                    or isinstance(min_contains, bool) \
                    or min_contains < 0 \
                    or matches < min_contains:
                return False
            if max_contains is not None and (
                    not isinstance(max_contains, int)
                    or isinstance(max_contains, bool)
                    or matches > max_contains):
                return False
        prefix = schema.get("prefixItems")
        prefix_len = 0
        if prefix is not None:
            if not isinstance(prefix, (list, tuple)):
                return False
            prefix_len = min(len(prefix), 1024)
            for item, sub in zip(value, prefix):
                if not _args_match_schema(item, sub, depth + 1, root):
                    return False
        items = schema.get("items")
        if isinstance(items, (list, tuple)):
            # Legacy tuple form of prefixItems.
            for item, sub in zip(value[prefix_len:], items):
                if not _args_match_schema(item, sub, depth + 1, root):
                    return False
        elif items is not None and not all(
                _args_match_schema(item, items, depth + 1, root)
                for item in value[prefix_len:1024]):
            return False
    if isinstance(value, dict):
        required = schema.get("required")
        if required is not None:
            if not isinstance(required, (list, tuple)) \
                    or not all(isinstance(r, str)
                               for r in required) \
                    or not set(required) <= set(value):
                return False
        for key, check in (
                ("minProperties", lambda v, b: len(v) >= b),
                ("maxProperties", lambda v, b: len(v) <= b)):
            bound = schema.get(key)
            if bound is not None:
                if not isinstance(bound, int) \
                        or isinstance(bound, bool) or bound < 0 \
                        or not check(value, bound):
                    return False
        dependent = schema.get("dependentRequired")
        if dependent is not None:
            if not isinstance(dependent, dict):
                return False
            for key, needs in list(dependent.items())[:64]:
                if key in value and (
                        not isinstance(needs, (list, tuple))
                        or not all(isinstance(n, str)
                                   for n in needs)
                        or not set(needs) <= set(value)):
                    return False
        dependent_schemas = schema.get("dependentSchemas")
        if dependent_schemas is not None:
            if not isinstance(dependent_schemas, dict):
                return False
            for key, sub_schema in list(
                    dependent_schemas.items())[:64]:
                if key in value and not _args_match_schema(
                        value, sub_schema, depth + 1, root):
                    return False
        names_schema = schema.get("propertyNames")
        if names_schema is not None and not all(
                _args_match_schema(key, names_schema, depth + 1, root)
                for key in value):
            return False
        properties = schema.get("properties")
        if properties is not None \
                and not isinstance(properties, dict):
            return False
        properties = properties or {}
        patterns = schema.get("patternProperties")
        if patterns is not None \
                and not isinstance(patterns, dict):
            return False
        patterns = patterns or {}
        import re as _re
        compiled = []
        for pattern, sub in list(patterns.items())[:64]:
            if not isinstance(pattern, str) \
                    or len(pattern) > 512:
                return False
            try:
                compiled.append((_re.compile(pattern), sub))
            except _re.error:
                return False
        for key, item in value.items():
            matched = False
            if key in properties:
                matched = True
                if not _args_match_schema(
                        item, properties[key], depth + 1, root):
                    return False
            for regex, sub in compiled:
                if regex.search(key):
                    matched = True
                    if not _args_match_schema(
                            item, sub, depth + 1, root):
                        return False
            if not matched:
                additional = schema.get("additionalProperties")
                if additional is None and schema.get(
                        "unevaluatedProperties") is False:
                    additional = False
                if additional is False:
                    return False
                if isinstance(additional, (dict, bool)) \
                        and not _args_match_schema(
                            item, additional, depth + 1, root):
                    return False
    return True


def _offered_tool_schemas(tools) -> dict:
    """name -> [parameter schemas]; None schema = undeclared
    (any arguments), a corrupt declared schema stays in the
    list so validation fails closed on it."""
    schemas: dict = {}
    if isinstance(tools, (list, tuple)):
        for tool in tools[:128]:
            if not isinstance(tool, dict):
                continue
            fn = tool.get("function")
            if isinstance(fn, dict):
                name, params = fn.get("name"), \
                    fn.get("parameters")
            else:
                name, params = tool.get("name"), \
                    tool.get("parameters")
            if isinstance(name, str) and name.strip():
                schemas.setdefault(name.strip(), []).append(params)
    return schemas


def tool_calls_allowed(calls, tools, tool_choice) -> bool:
    """Returned calls must be tools that were offered (and the
    named one, when a name was forced), with arguments
    matching the offered schema. A model inventing an
    unoffered tool -- or the right tool with wrong-shaped
    arguments -- is injection-shaped output, not an action
    the caller authorised. tool_choice="none" forbids calls
    outright."""
    if not calls:
        return True
    if isinstance(tool_choice, str) \
            and _canon(tool_choice) == "none":
        return False
    if isinstance(tool_choice, dict) and _canon(
            tool_choice.get("type")) == "none":
        return False
    if tool_choice is not None and not isinstance(
            tool_choice, (str, dict)):
        # A corrupt choice shape is not permission to call.
        return False
    offered = _offered_tool_schemas(tools)
    named = named_tool_choice(tool_choice)
    seen_calls = set()
    for call in calls:
        # Identical duplicate calls in one response would
        # execute the same action twice; distinct parallel
        # calls (different arguments) stay allowed.
        marker = json.dumps(call, sort_keys=True, default=str) \
            if isinstance(call, dict) else ""
        if marker and marker in seen_calls:
            return False
        seen_calls.add(marker)
        name = call.get("name") if isinstance(call, dict) else None
        if not isinstance(name, str) or name not in offered:
            return False
        if named and name != named:
            return False
        arguments = call.get("arguments")
        if not isinstance(arguments, dict) \
                or not _json_depth_ok(arguments):
            return False
        if not any(_args_match_schema(arguments, schema)
                   for schema in offered[name]):
            return False
    return True


def _parse_chat(resp: TransportResponse,
                stripped: List[str], *,
                requested_model: str = "",
                detect_reroute: bool = False,
                expect_tool: bool = False,
                structured: bool = False,
                tools=None, tool_choice=None) -> ChatResult:
    """Provider body is untrusted: every field is type-checked.
    Malformed shapes are a failed result, never a crash after
    a landed call and never fabricated ok."""
    headers = dict(resp.headers) \
        if isinstance(resp.headers, dict) else {}
    latency = resp.latency_s if isinstance(
        resp.latency_s, (int, float)) \
        and not isinstance(resp.latency_s, bool) \
        and _is_finite_number(resp.latency_s) else 0.0
    status = resp.status if isinstance(resp.status, int) \
        and not isinstance(resp.status, bool) else 0
    result = ChatResult(ok=False, status=status,
                        latency_s=max(0.0, float(latency)),
                        headers=headers,
                        stripped_params=list(stripped or [])[:8])
    if status != 200 or not isinstance(resp.body, dict):
        result.detail = _error_detail(resp)
        return result
    if _record_failure(resp.body):
        result.detail = "provider returned an explicit failure"
        result.error_kind = "provider_error"
        return result
    if any(_canon(k) == "error" and v
           for k, v in resp.body.items()):
        # A 200 carrying a top-level error is a failed call,
        # whatever partial choices ride along.
        result.detail = _error_detail(resp)
        result.error_kind = "provider_error"
        return result
    model_value = resp.body.get("model")
    result.response_model = model_value[:256] \
        if isinstance(model_value, str) else ""
    try:
        blob = json.dumps(resp.body, default=str)[:200000].lower()
    except (TypeError, ValueError):
        blob = ""
    result.degraded = "degraded" in blob
    if result.response_model and (
            model_id_is_groq(result.response_model)
            or (is_free_model_id(requested_model)
                and not is_free_model_id(result.response_model))):
        # A free request answered by a paid (or Groq) model
        # identity is a reroute we never authorised, quirk
        # flag or not.
        result.detail = (
            "silent reroute detected: requested "
            f"{requested_model}, provider answered as "
            f"{result.response_model}; result rejected")
        result.error_kind = "silent_reroute"
        return result
    if detect_reroute and requested_model and \
            result.response_model and \
            result.response_model != requested_model:
        result.detail = (
            f"silent reroute detected: requested "
            f"{requested_model}, provider answered as "
            f"{result.response_model}; result rejected")
        result.error_kind = "silent_reroute"
        return result
    if _body_provider_is_groq(resp.body) or (
            is_free_model_id(requested_model)
            and _positive_cost(resp.body)) or \
            _headers_reroute(
                headers,
                free_requested=is_free_model_id(
                    requested_model)):
        # The model name can claim :free while the upstream
        # identity / charged cost tells the truth: a Groq or
        # paid answer to a free request is a reroute we never
        # authorised, and accepting it would spend money /
        # use a refused provider silently.
        result.detail = (
            "silent reroute detected: free request answered "
            "by a paid or refused upstream; result rejected")
        result.error_kind = "silent_reroute"
        return result
    choices = resp.body.get("choices")
    if not isinstance(choices, list) or not choices \
            or not isinstance(choices[0], dict):
        result.detail = "empty response (no choices)"
        return result
    if len(choices) > 1:
        # We never request n>1: extra choices are duplicate
        # alternatives, not one answer to merge or ignore.
        result.detail = "malformed response (multiple choices)"
        result.error_kind = "malformed_response"
        return result
    choice_index = choices[0].get("index", 0)
    if isinstance(choice_index, bool) or choice_index != 0:
        result.detail = "malformed response (choice index)"
        result.error_kind = "malformed_response"
        return result
    message = choices[0].get("message")
    if not isinstance(message, dict):
        result.detail = "empty response (no message)"
        return result
    role = message.get("role")
    if role is not None and role != "assistant":
        result.detail = "malformed response (message role)"
        result.error_kind = "malformed_response"
        return result
    refusal = next(
        (v for k, v in message.items()
         if _canon(k) == "refusal"), None)
    if refusal is not None and refusal != "":
        # An explicit refusal beside content is a refusal,
        # not a successful answer.
        result.detail = "provider refused the request"
        result.error_kind = "provider_refusal"
        return result
    if message.get("function_call"):
        # Legacy function_call shape: this adapter speaks
        # tool_calls only. Ignoring it beside text presented
        # a requested action as a plain answer (and an
        # unoffered legacy call must never slip through).
        result.detail = "malformed tool call in response"
        result.error_kind = "malformed_tool_call"
        result.tool_json_valid = False
        return result
    content = message.get("content")
    _oversized = False
    if isinstance(content, str):
        if len(content) > 1000000:
            _oversized = True
        else:
            result.text = content
    elif isinstance(content, list):
        if len(content) > 64 or any(
                not isinstance(part, dict)
                or part.get("type") not in (
                    None, "text", "output_text")
                or not isinstance(part.get("text"), str)
                for part in content):
            _oversized = True
        else:
            joined = "".join(part["text"] for part in content)
            if len(joined) > 1000000:
                _oversized = True
            else:
                result.text = joined
    if _oversized:
        result.detail = "response too large; not truncated"
        result.error_kind = "oversized_response"
        return result
    calls = message.get("tool_calls")
    parsed: List[Dict[str, Any]] = []
    valid = True
    if calls is not None and not isinstance(calls, list):
        valid = False
        calls = []
    seen_call_ids = set()
    for call in (calls or [])[:_MAX_TOOL_CALLS]:
        if not isinstance(call, dict):
            valid = False
            continue
        call_id = call.get("id")
        if isinstance(call_id, str) and call_id.strip():
            if call_id in seen_call_ids:
                # Duplicate call identity counted twice could
                # execute the same action twice.
                valid = False
                continue
            seen_call_ids.add(call_id)
        fn = call.get("function")
        if not isinstance(fn, dict):
            valid = False
            continue
        name = fn.get("name")
        if not isinstance(name, str) or not name.strip() \
                or len(name) > 128:
            valid = False
            continue
        args_raw = fn.get("arguments", "{}")
        if isinstance(args_raw, str) and len(args_raw) > 100000:
            valid = False
            continue
        try:
            args = (parse_strict_json(args_raw)
                    if isinstance(args_raw, str) else args_raw)
        except (ValueError, TypeError, RecursionError):
            valid = False
            continue
        if not isinstance(args, dict) \
                or not _json_depth_ok(args):
            valid = False
            continue
        entry = {"name": name.strip(), "arguments": args}
        if entry in parsed:
            # Identical duplicate call (id or not): executing
            # both would run the same action twice.
            valid = False
            continue
        # An invalid call is never repaired into an
        # executable empty-argument call.
        parsed.append(entry)
    if isinstance(calls, list) and len(calls) > _MAX_TOOL_CALLS:
        valid = False
    result.tool_calls = parsed
    result.tool_json_valid = valid
    result.tokens_in, result.tokens_out = _parse_usage(
        resp.body.get("usage"))
    finish_raw = next(
        (v for k, v in choices[0].items()
         if _canon(k) == "finish_reason"), None)
    if finish_raw is not None and not isinstance(finish_raw, str):
        # Present-but-corrupt finish is not the pinned
        # missing-finish case.
        result.ok = False
        result.detail = "incomplete response (bad finish_reason)"
        result.error_kind = "incomplete"
        return result
    finish = _canon(finish_raw)
    if isinstance(finish_raw, str) and not finish:
        result.ok = False
        result.detail = "incomplete response (bad finish_reason)"
        result.error_kind = "incomplete"
        return result
    if finish and finish not in ("stop", "tool_calls",
                                 "function_call", "end_turn",
                                 "stop_sequence"):
        # Unknown finish reasons are not clean completion.
        result.ok = False
        result.detail = f"incomplete response ({finish[:64]})"
        result.error_kind = "incomplete"
        return result
    if finish in ("length", "content_filter", "error",
                  "max_tokens"):
        # Partial/filtered output must not read as a complete
        # answer or a finished tool call.
        result.ok = False
        result.detail = f"incomplete response ({finish})"
        result.error_kind = "incomplete"
        return result
    if not valid:
        # Malformed tool evidence beside good text is still
        # a failed call: the caller must not execute (or
        # present) a partially invented action.
        result.ok = False
        result.detail = "malformed tool call in response"
        result.error_kind = "malformed_tool_call"
        return result
    result.text = _clean_answer_text(result.text)
    if structured and result.text.strip() and not parsed:
        # json_object was requested: a markdown fence around
        # the JSON is transport dressing, not the answer.
        # Unwrap only when the inner text really is JSON.
        _fenced = result.text.strip()
        if _fenced.startswith("```") and \
                _fenced.endswith("```") and len(_fenced) > 6:
            _inner = _fenced[3:-3].strip()
            if _inner.lower().startswith("json"):
                _inner = _inner[4:].strip()
            try:
                parse_strict_json(_inner)
            except (ValueError, TypeError, RecursionError):
                pass
            else:
                result.text = _inner
    if expect_tool and not parsed and result.text.strip():
        # A required/named tool call answered as tool-call
        # JSON in plain text is not a tool call and not a
        # final answer: executing or presenting it would
        # fabricate the action. Fail so routing falls back.
        _candidate = result.text.strip()
        if _candidate.startswith("```") and \
                _candidate.endswith("```"):
            _candidate = _candidate[3:-3].strip()
            if _candidate.lower().startswith("json"):
                _candidate = _candidate[4:].strip()
        try:
            _shape = parse_strict_json(_candidate)
        except (ValueError, TypeError, RecursionError):
            _shape = None
        if isinstance(_shape, dict) and (
                "tool_calls" in _shape or (
                    isinstance(_shape.get("name"), str)
                    and "arguments" in _shape) or (
                    isinstance(_shape.get("function"), dict))):
            result.ok = False
            result.detail = ("tool call returned as text, "
                             "not as a tool call")
            result.error_kind = "malformed_tool_call"
            return result
    if parsed and not tool_calls_allowed(
            parsed, tools, tool_choice):
        result.ok = False
        result.detail = ("tool call for a tool that was not "
                         "offered; not executable")
        result.error_kind = "malformed_tool_call"
        result.tool_json_valid = False
        return result
    if structured and result.text.strip() and not parsed:
        # json_object was requested: prose, a JSON array or
        # trailing text is not the structured result, however
        # confident it reads. Fail so routing falls back.
        try:
            shape = parse_strict_json(result.text.strip())
        except (ValueError, TypeError, RecursionError):
            shape = None
        if not isinstance(shape, dict) \
                or not _json_depth_ok(shape):
            result.ok = False
            result.detail = ("structured output was not a "
                             "JSON object")
            result.error_kind = "malformed_structured"
            return result
    result.ok = bool(result.text.strip() or parsed)
    if not result.ok:
        result.detail = ("degraded upstream: empty response"
                         if result.degraded else "empty response")
    return result
