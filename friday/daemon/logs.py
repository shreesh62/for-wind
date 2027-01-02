"""Rotating daemon logs with secret redaction.

Logs must be useful after a crash and safe to share in a bug
report: API-key-shaped values, bearer tokens and password
assignments are redacted before they hit disk. Rotation is
size-based with bounded backups; total footprint is capped.
"""
from __future__ import annotations

import logging
import re
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path

# Fast whole-window passes run before the strong redactor.
# They cover the shapes a chunked strong pass can split or
# miss when glued/compound (no word boundary for the label):
# xtoken=..., token2=..., label<sk-...>, Authorization/Cookie
# header lines, URL userinfo/query, home paths.  The strong
# pass then runs bounded (below) for prose label shapes.
_PEM_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----"
    r"(?:.*?-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----)?",
    re.DOTALL)
_AUTH_LINE_RE = re.compile(
    r"(?i)\bauthorization\s*[:=]\s*\S[^\r\n]*")
_COOKIE_LINE_RE = re.compile(
    r"(?i)\b(set-cookie|cookie)\s*:\s*\S[^\r\n]*")
_AUTH_SCHEMES = {
    "bearer", "basic", "digest", "negotiate", "ntlm", "token",
    "apikey", "aws4-hmac-sha256", "hmac", "oauth", "signature",
    "sigv4", "aws"}
_PHRASE_RE = re.compile(
    r"(?i)\b(seed phrase|mnemonic(?: phrase)?|recovery phrase|"
    r"passphrase|pass[ _-]?phrase|"
    r"(?:secret|security)[ _-]?answer)"
    r"\s*(?:is|hai|:|=|-)?\s*['\"]?"
    r"([^\s'\".,;!?]{3,}[^\r\n]*)")
_PHRASE_BENIGN = {
    "policy", "field", "fields", "manager", "reset", "page",
    "screen", "box", "input", "required", "forgot", "change",
    "settings", "status", "expired", "invalid", "the", "a",
    "my", "your", "is", "hai"}
_CURL_RE = re.compile(
    r"(?i)\bcurl\b[^\r\n]*?(?:--user(?:=|\s+)|-u\s*)[^\s:]+:[^\s]+")
_SSHPASS_RE = re.compile(r"(?i)\bsshpass\s+-p\s*[^\s]+")
_URL_USERINFO_RE = re.compile(
    r"(\b[a-zA-Z][a-zA-Z0-9+.\-]*://[^/\s:@]+):[^/\s@]+@")
# Glued bare shapes: no \b, so "button<sk-...>" masks too.
_BARE_GLUED_RE = re.compile(
    r"(sk-or|github_pat|nvapi|gsk|xai|AIza|sk|pk|ghp|gho|ghu|"
    r"ghs|ghr|xox[baprs]|glpat|dop_v1|pypi|npm|hf|whsec|"
    r"rk_live|sk_live|pplx|r8)([-_])[A-Za-z0-9_\-]{8,}"
    r"|(AKIA|ASIA)[A-Z0-9]{16}"
    r"|SG\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"
    r"|ya29\.[A-Za-z0-9_\-]{8,}")
_JWT_GLUED_RE = re.compile(
    r"eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,}"
    r"\.[A-Za-z0-9_\-]{4,}")
_BEARER_RE = re.compile(
    r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._\-+/=]{8,}")
_GLUED_LABEL_RE = re.compile(
    r"(?i)(password|passwd|passphrase|secret|token|api[_-]?key|"
    r"apikey)([A-Za-z0-9][A-Za-z0-9!@#$%^&*_\-]{2,})")
_GLUED_CODE_RE = re.compile(r"(?i)\b(otp|cvv|cvc)(\d{3,})")
_HOME_UNIX_RE = re.compile(r"(/(?:home|Users)/)[^/\s:'\"]+")
_HOME_WIN_RE = re.compile(
    r"([A-Za-z]:\\Users\\)[^\\\s:'\"]+", re.IGNORECASE)
_HOME_UNC_RE = re.compile(
    r"(\\\\[^\\\s]+\\Users\\)[^\\\s:'\"]+", re.IGNORECASE)
_HOME_TILDE_RE = re.compile(r"(?<![\w])~[A-Za-z][\w.\-]*(?=/)")
_CARD_RE = re.compile(r"\b(?:\d[ -]?){13,19}\b")
_ID_RE = re.compile(
    r"\b\d{4}[\s-]\d{4}[\s-]\d{4}\b"
    r"|\b[A-Za-z]{5}\d{4}[A-Za-z]\b"
    r"|\b[A-Za-z]{4}0[A-Za-z0-9]{6}\b"
    r"|(?<![\w.\-])[\w.\-]{2,}@(?:ok\w+|paytm|ybl|ibl|axl|upi|apl|fbl|"
    r"jio|freecharge|airtel|axisbank|hdfcbank|icici|sbi|"
    r"kotak|yesbank|idfcbank|indus|boi|cbin|cnrb|mahb|psb|"
    r"uco|unionbank|barodampay|gpay|phonepe)\b",
    re.IGNORECASE)
# Bounded local/domain parts and a lookbehind instead of \b:
# an unbounded local part backtracks quadratically on a huge
# token made only of email-local characters.
_EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]{1,64}@"
    r"[A-Za-z0-9\-]{1,63}(?:\.[A-Za-z0-9\-]{1,63})*"
    r"\.[A-Za-z]{2,24}\b")
# Strong-pass trigger: prose/compound secret shapes all carry
# a label word; bare/URL/header shapes are fast-passed above.
# A chunk with no label word has nothing for the strong pass
# to find, and skipping it is what keeps a 262k unbroken token
# (superlinear for the strong regexes) bounded.
# Boundary-anchored like the strong labels themselves: a
# label buried in a longer word (monkey, shipping, company)
# is not a prose label the strong pass would act on, and
# triggering on it makes every chunk of a long token pay the
# strong cost.  Glued/compound shapes are fast-passed above.
_STRONG_TRIGGER_RE = re.compile(
    r"(?i)(?:(?<![A-Za-z0-9])(?:password|passwd|pwd|passcode|"
    r"passphrase|secret|token|otp|pin|cvv|cvc|cookie|"
    r"session|credential|bearer|authorization|auth|key|"
    r"seed|mnemonic|recovery|aadhaar|aadhar|pan|ifsc|upi|"
    r"vpa|iban|ssn|passport|account|card|private|client|"
    r"access|login|verification|security|totp|2fa|mfa|"
    # Strong-only labels the trigger list missed: a chunk
    # carrying only one of these was skipped whole, so the
    # value the strong pass would have masked leaked.
    r"one[- ]time|sign[- ]?in|peeche|pichhe|"
    r"pass[ _-]?phrase|answer|"
    r"पासवर्ड)|&#\d+;|%[0-9a-f]{2})")
_SENTINEL_RE = re.compile(r"\x00\d+\x00")
# Spellings that hide a label from every ASCII pattern:
# fullwidth letters, zero-width/format chars inside the
# word, Cyrillic/Greek homoglyphs.  Only when one is present
# AND the normalised text carries a label is the line
# normalised, so ordinary non-ASCII logs are untouched.
_UNICODE_SUSPECT_RE = re.compile(
    r"[\u00ad\u200b-\u200f\u2060\ufeff\uff01-\uff5e"
    r"\u0370-\u03ff\u0400-\u04ff]")

# A single log record / redaction input is bounded: an unbounded
# message (huge exception text, dumped payload) must not make
# the redactor or the rotating file do unbounded work per tick.
_MAX_REDACT_CHARS = 262_144
_MAX_RECORD_CHARS = 16_384
# Window past the cap, redacted before truncating, so a secret
# straddling the cap is seen whole and masked, never sliced
# into a leaking prefix.
_REDACT_WINDOW = 4096

_METADATA_SEGMENTS = {
    "count", "length", "limit", "policy", "manager", "field",
    "reset", "required", "status", "settings", "enabled",
    "disabled", "rotation", "management", "generation", "type",
    "name", "expiry", "expires", "attempts", "budget", "usage",
    "window", "age", "days",
    # Document tails (pin_guide/otp_tutorial) name a guide
    # about the label, not its value.
    "guide", "tutorial", "help", "manual", "documentation",
    "tips"}
_SECRET_LABELS = (
    "password", "passwd", "passphrase", "secret", "token",
    "authorization", "credential", "cookie", "session",
    "apikey", "privatekey", "accesskey", "clientsecret",
    "authkey", "signingkey", "encryptionkey",
    "securityanswer", "secretanswer", "sshkey", "gpgkey",
    "pgpkey")
_LABEL_TAILS = {
    "", "value", "hash", "key", "code", "id", "header", "s",
    "data", "text", "string", "material"}


def _is_secret_key(key: str) -> bool:
    """Compound/glued assignment name carrying a credential:
    xtoken, token2, my_token_value, accessToken, clientSecret.
    Metadata names (token_count, password_length) and ordinary
    words containing a label (secretary, tokenizer) stay usable."""
    from friday.secrets_text import secret_key_by_labels
    return secret_key_by_labels(
        key, _SECRET_LABELS,
        metadata_segments=_METADATA_SEGMENTS,
        label_tails=_LABEL_TAILS, credential_compounds=True)


_SEP_RE = re.compile(r"[:=]")
_KEY_TAIL_RE = re.compile(r"([A-Za-z0-9_-]{1,80})[\"']?\s*$")
_PREV_WORD_RE = re.compile(r"([A-Za-z]+)[ _-]$")
_VALUE_RE = re.compile(r"[^\s,;)\]}>\"']+")
# Copula/possessive filler between an assignment separator
# and the value ("password: is my <value>"): masking the
# filler word as the value left the real value visible, and
# the strong pass then saw only "[redacted]" after the label.
_ASSIGN_FILLER = {
    "is", "hai", "hain", "are", "was", "were", "the", "my",
    "your", "mera", "meri", "mere", "uska", "uski", "iska",
    "iski", "tumhara", "tumhari", "aapka", "aapki", "tera",
    "teri", "apna", "apni", "hamara", "hamari", "unka",
    "unki", "inka", "inki", "sabka", "sabki", "kisi", "ka",
    "ki", "ke", "wala", "wali", "wale", "number", "code",
    "value", "batao", "bataiye", "kya"}
_QUERY_VALUE_RE = re.compile(r"[^&\s#\"']+")
_CRED_KEY_CONTEXT = {
    "api", "access", "auth", "client", "private", "secret",
    "session", "wifi", "wi-fi", "vpn", "ssh", "gpg", "pgp",
    "encryption", "signing", "webhook", "security", "login",
    "server", "master", "recovery", "account", "admin",
    "database", "db", "router", "modem", "hotspot",
    "verification"}


def _mask_assignments(out: str) -> str:
    """Mask token=/password=/compound assignments in one scan.

    Separator-driven, so a huge unbroken token costs one regex
    search, and a masked value is skipped whole (separators
    inside it are never rescanned)."""
    pieces = []
    pos = 0
    while True:
        match = _SEP_RE.search(out, pos)
        if match is None:
            pieces.append(out[pos:])
            break
        sep = match.start()
        sep_end = sep + 1
        if out[sep:sep + 2] == ":=":
            sep_end = sep + 2
        window_start = max(pos, sep - 96)
        key_match = _KEY_TAIL_RE.search(out[window_start:sep])
        if key_match is None:
            pieces.append(out[pos:sep_end])
            pos = sep_end
            continue
        key = key_match.group(1)
        key_start = window_start + key_match.start(1)
        secret_key = _is_secret_key(key)
        if not secret_key and key.lower() in ("key", "code"):
            prev = _PREV_WORD_RE.search(
                out[max(pos, key_start - 24):key_start])
            secret_key = bool(prev) and \
                prev.group(1).lower() in _CRED_KEY_CONTEXT
        if not secret_key:
            pieces.append(out[pos:sep_end])
            pos = sep_end
            continue
        value_start = sep_end
        while value_start < len(out) and \
                out[value_start] in " \t":
            value_start += 1
        if value_start >= len(out) or \
                out[value_start] in "\r\n":
            pieces.append(out[pos:sep_end])
            pos = sep_end
            continue
        query = key_start > 0 and out[key_start - 1] in "?&"
        quote = out[value_start]
        if quote in "'\"":
            close = out.find(quote, value_start + 1)
            line_end = out.find("\n", value_start)
            if close < 0 or (0 <= line_end < close):
                close = line_end if line_end >= 0 else len(out)
                pieces.append(out[pos:value_start + 1]
                              + "[redacted]")
                pos = close
            else:
                pieces.append(out[pos:value_start + 1]
                              + "[redacted]" + quote)
                pos = close + 1
            continue
        value_match = (_QUERY_VALUE_RE if query
                       else _VALUE_RE).match(out, value_start)
        if value_match is None:
            pieces.append(out[pos:sep_end])
            pos = sep_end
            continue
        value_end = value_match.end()
        if re.search(r"(?i)connection[_-]?string|dsn", key) \
                and not query:
            line_end = out.find("\n", value_start)
            value_end = len(out) if line_end < 0 else line_end
            pieces.append(out[pos:value_start] + "[redacted]")
            pos = value_end
            continue
        if value_match.group(0).lower() in _ASSIGN_FILLER \
                and not query:
            # Filler, not the value: scan past a short filler
            # run to the token that actually states the value.
            scan_start, scan_end = value_start, value_end
            for _ in range(6):
                nxt = re.match(
                    r"[ \t]+([^\s,;)\]}>\"']+)",
                    out[scan_end:])
                if not nxt:
                    break
                scan_start = scan_end + nxt.start(1)
                scan_end = scan_end + nxt.end(1)
                if nxt.group(1).lower() not in _ASSIGN_FILLER:
                    break
            if scan_start != value_start:
                final = out[scan_start:scan_end]
                if final.lower().strip(",.;:") in \
                        _PROSE_BENIGN or \
                        final.lower() in _ASSIGN_FILLER:
                    # "password: is important" states no
                    # value; leave the judgement to the
                    # strong pass, unmasked.
                    pieces.append(out[pos:value_end])
                    pos = value_end
                    continue
                if final.lower() in ("bearer", "basic"):
                    rest = re.match(
                        r"[ \t]+[^\s,;)\]}>\"']+",
                        out[scan_end:])
                    if rest:
                        scan_end += rest.end()
                pieces.append(out[pos:scan_start] + "[redacted]")
                pos = scan_end
                continue
        if value_match.group(0).lower() in ("bearer", "basic"):
            # token: Bearer <value> -- mask both words.
            rest = re.match(r"[ \t]+[^\s,;)\]}>\"']+",
                            out[value_end:])
            if rest:
                value_end += rest.end()
        if value_match.group(0) == "[redacted]":
            pieces.append(out[pos:value_end])
        else:
            pieces.append(out[pos:value_start] + "[redacted]")
        pos = value_end
    return "".join(pieces)


def _mask_header_lines(out: str, restore: dict) -> str:
    """Authorization/Cookie header lines mask to end of line
    (Digest params, every cookie), via a sentinel the strong
    pass cannot re-mask into a different format."""
    def _sentinel(label: str) -> str:
        token = f"\x00{len(restore)}\x00"
        restore[token] = label
        return token

    def _auth(match: re.Match) -> str:
        rest = match.group(0).split(":", 1)[-1] \
            if ":" in match.group(0) else \
            match.group(0).split("=", 1)[-1]
        words = rest.strip().split(None, 1)
        scheme = words[0].strip(":=,;\"'").lower() if words else ""
        if scheme in _AUTH_SCHEMES and len(words) > 1:
            return _sentinel(
                f"Authorization: {scheme.title()} [redacted]")
        return _sentinel("Authorization=[redacted]")

    def _cookie(match: re.Match) -> str:
        name = "Set-Cookie" if match.group(1).lower() \
            .startswith("set") else "Cookie"
        return _sentinel(f"{name}: [redacted]")

    out = _AUTH_LINE_RE.sub(_auth, out)
    return _COOKIE_LINE_RE.sub(_cookie, out)


def _phrase_sub(match: re.Match) -> str:
    first = match.group(2).split()[0].lower().strip(",.;")
    if first in _PHRASE_BENIGN:
        return match.group(0)
    whole = match.group(0)
    return whole[:len(whole) - len(match.group(2))] + "[redacted]"


def _bare_sub(match: re.Match) -> str:
    if match.group(1):
        return f"{match.group(1)}{match.group(2)}[redacted]"
    if match.group(3):
        return f"{match.group(3)}[redacted]"
    return "[redacted]"


def _glued_label_sub(match: re.Match) -> str:
    label, value = match.group(1), match.group(2)
    low = value.lower()
    if low in ("s", "less", "manager", "field", "fields",
               "reset", "policy", "screen", "page", "box",
               "input", "required", "forgot", "change",
               "status", "length", "strength", "ization",
               "ary", "izer", "ize", "ised", "ized"):
        return match.group(0)
    has_digit = any(c.isdigit() for c in value)
    has_alpha = any(c.isalpha() for c in value)
    mixed = any(c.islower() for c in value) and \
        any(c.isupper() for c in value)
    credential = (
        (len(value) >= 6 and has_digit and has_alpha)
        or (len(value) >= 8 and mixed)
        or (label.lower() in ("password", "passwd")
            and len(value) >= 3 and has_digit))
    return label + "[redacted]" if credential else match.group(0)


# Anchored on the label itself (a lazy prefix before it
# backtracks quadratically on a long label-free token); the
# compound prefix is checked in the callback.
_COMPOUND_PROSE_RE = re.compile(
    r"(?i)(password|passwd|passphrase|secret|token|session|"
    r"cookie)\s+(?:is\s+|hai\s+|are\s+)?([^\s'\"]{3,})")
_PROSE_BENIGN = {
    "field", "fields", "manager", "reset", "page", "screen",
    "box", "input", "required", "policy", "forgot", "change",
    "the", "a", "my", "your", "is", "hai", "correct", "wrong",
    "empty", "saved", "set", "configured", "status", "plan",
    "plans", "mission", "project", "recipe", "count", "limit",
    "budget", "usage", "expired", "invalid", "settings",
    "consent", "important", "missing", "option", "options",
    "[redacted]"}


def _compound_prose_sub(match: re.Match) -> str:
    """Compound label with a spaced value (mypassword
    sunshine): the strong label lane needs a word boundary
    before the label, so it never sees this shape.  A
    standalone label is left to the strong pass, which owns
    the benign-prose judgement for it."""
    label, value = match.groups()
    prefix = re.search(
        r"[A-Za-z0-9_-]*$",
        match.string[max(0, match.start() - 32):match.start()])
    if not prefix or not prefix.group(0):
        return match.group(0)
    if value.lower().strip(",.;:") in _PROSE_BENIGN:
        return match.group(0)
    if label.lower() in ("token", "session", "cookie"):
        credential = any(c.isdigit() for c in value) or \
            len(value) >= 10 or (len(value) >= 8 and any(
                c in value for c in "._-"))
        if not credential:
            return match.group(0)
    return match.group(0)[:len(match.group(0)) - len(value)] \
        + "[redacted]"


_URL_RE = re.compile(r"\b[a-zA-Z][a-zA-Z0-9+.\-]*://[^\s'\"]+")


def _mask_urls(out: str, restore: dict) -> str:
    """URL userinfo/query secrets, sentinel-protected: the
    strong pass would otherwise re-mask the already-redacted
    URL whole and eat benign query params after it."""
    def _sub(match: re.Match) -> str:
        url = match.group(0)
        suffix = ""
        while url and url[-1] in ")]}>.,;":
            suffix = url[-1] + suffix
            url = url[:-1]
        scheme, rest = url.split("://", 1)
        changed = False
        authority_end = len(rest)
        for char in "/?#":
            idx = rest.find(char)
            if 0 <= idx < authority_end:
                authority_end = idx
        authority, tail = rest[:authority_end], rest[authority_end:]
        if "@" in authority:
            userinfo, host = authority.rsplit("@", 1)
            if ":" in userinfo:
                user = userinfo.split(":", 1)[0]
                authority = f"{user}:[redacted]@{host}"
                changed = True
        for marker in ("?", "#"):
            if marker in tail:
                head, query = tail.split(marker, 1)
                params = []
                for param in query.split("&"):
                    if "=" in param:
                        key, _value = param.split("=", 1)
                        if _is_secret_key(key):
                            param = f"{key}=[redacted]"
                            changed = True
                    params.append(param)
                tail = head + marker + "&".join(params)
        if not changed:
            return match.group(0)
        token = f"\x00{len(restore)}\x00"
        restore[token] = f"{scheme}://{authority}{tail}"
        return token + suffix

    return _URL_RE.sub(_sub, out)


def _fast_redact(out: str, restore: dict) -> str:
    out = _PEM_RE.sub("[redacted-private-key]", out)
    out = _mask_header_lines(out, restore)
    out = _PHRASE_RE.sub(_phrase_sub, out)
    out = _CURL_RE.sub("curl [redacted]", out)
    out = _SSHPASS_RE.sub("sshpass [redacted]", out)
    out = _mask_urls(out, restore)
    out = _mask_assignments(out)
    out = _URL_USERINFO_RE.sub(r"\1:[redacted]@", out)
    out = _BARE_GLUED_RE.sub(_bare_sub, out)
    out = _JWT_GLUED_RE.sub("[redacted-jwt]", out)
    out = _BEARER_RE.sub(r"\1 [redacted]", out)
    out = _GLUED_LABEL_RE.sub(_glued_label_sub, out)
    out = _COMPOUND_PROSE_RE.sub(_compound_prose_sub, out)
    out = _GLUED_CODE_RE.sub(r"\1[redacted]", out)
    out = _HOME_UNIX_RE.sub(r"\1[redacted]", out)
    out = _HOME_WIN_RE.sub(r"\1[redacted]", out)
    out = _HOME_UNC_RE.sub(r"\1[redacted]", out)
    out = _HOME_TILDE_RE.sub("~[redacted]", out)
    out = _CARD_RE.sub("[redacted-card]", out)
    out = _ID_RE.sub("[redacted]", out)
    out = _EMAIL_RE.sub("[email]", out)
    return out


def _adjust_boundary(out: str, boundary: int) -> int:
    """Never split a header sentinel across chunks."""
    if boundary >= len(out):
        return len(out)
    for match in _SENTINEL_RE.finditer(
            out[max(0, boundary - 8):boundary + 8]):
        start = max(0, boundary - 8) + match.start()
        end = max(0, boundary - 8) + match.end()
        if start < boundary < end:
            return end
    return boundary


_DANGLING_LABEL_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])(?:passwords?|passwds?|pwd|"
    r"passcode|passphrase|secrets?|tokens?|sessions?|"
    r"cookies?|credentials?|otp|pin|cvv|cvc|key|bearer|"
    r"authorization|seed phrase|mnemonic|recovery|"
    r"pass[ _-]?phrase|(?:secret|security)[ _-]?answer|"
    r"private key|api key|access token|totp|2fa|mfa|"
    r"one[- ]time code|sign[- ]?in code|auth code|"
    r"verification code|peeche|pichhe|card number|iban|"
    r"aadhaar|aadhar|account|upi|vpa|ssn|passport)")
_REVERSE_DANGLING_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])"
    r"([A-Za-z0-9][A-Za-z0-9!@#$%^&*_+.-]{2,})\s+"
    r"(?:is|hai|are|was|were)\s+"
    r"(?:my|your|his|her|our|their|the|mera|meri|mere|"
    r"uska|uski|iska|iski|tumhara|aapka|tera|apna|"
    r"hamara|unka|inka|purani|purana|old|new)\s*$")


def _dangling_start(prefix: str):
    """Start of a secret frame that may extend past the
    commit boundary, or None.  A label near the end of the
    prefix (value absent, incomplete, or complete but with
    its benign/secret judgement depending on following
    text), an unmatched quoted value, a spaced code still
    running, or a reverse frame whose label has not arrived
    yet must be re-examined whole by the next chunk, never
    committed in part."""
    match = _REVERSE_DANGLING_RE.search(prefix)
    if match:
        return match.start(1)
    labels = list(_DANGLING_LABEL_RE.finditer(prefix))
    if not labels:
        return None
    label = labels[-1]
    tail = prefix[label.start():]
    if len(tail.split()) <= 10:
        # Reverse frame: "<value> is my <label>" with the
        # label in the overlap -- backing up only to the
        # label committed the value+copula prefix, which
        # no chunk could then mask (value without label).
        reverse = re.search(
            r"(?i)(?<![A-Za-z0-9])"
            r"([A-Za-z0-9][A-Za-z0-9!@#$%^&*_+.-]{2,})\s+"
            r"(?:is|hai|hain|are|was|were|thi|tha|the)\s+"
            r"(?:[A-Za-z]+\s+){0,4}$",
            prefix[:label.start()])
        if reverse:
            return reverse.start(1)
        return label.start()
    if len(tail) <= 256 and re.search(
            r"(?i)\b(?:is|hai|hain|was|were|are)\s*$", tail):
        # Long forward frame ("password for the office
        # wifi router at home is" + value past the
        # boundary): the copula at the cut means the
        # value is still coming, however many description
        # words intervened.
        return label.start()
    if tail.count('"') % 2 == 1:
        return label.start()
    if re.fullmatch(
            r"(?i)[A-Za-z0-9 _\-]*?(?:otp|pin|cvv|cvc|"
            r"passcode|code)(?:\s+(?:is|hai|are|number|"
            r"code|value|mera|meri|my|the|ka|ki|ke|wala|"
            r"wali|[0-9]+|[0-9]+(?:[ \-][0-9]+)+))*\s*",
            tail):
        return label.start()
    return None


def _strong_bounded(out: str, strong) -> str:
    """Strong redactor in bounded chunks with overlap, the
    memdaemon45 approach: a secret split across a chunk
    boundary is seen whole by one chunk, and label-free
    chunks (where the strong regexes are superlinear on long
    unbroken tokens) are skipped after the fast pass.
    Only the step region of each chunk is ever committed;
    the overlap is always re-examined.  Committing the
    whole chunk when an earlier secret changed it leaked a
    prose secret whose label sat in the overlap with its
    value past the chunk end: invisible to this chunk
    (label, no value) and to the next (value, no label).
    The committed prefix is therefore re-redacted on its
    own, with the boundary backed up out of any token or
    secret frame it would split."""
    if len(out) <= 512:
        return strong(out) if _STRONG_TRIGGER_RE.search(out) \
            else out
    pieces = []
    step, size = 384, 512
    # One trigger scan over the whole text; searching every
    # chunk separately repeats the alternation cost per chunk.
    triggers = [m.start()
                for m in _STRONG_TRIGGER_RE.finditer(out)]
    trigger_idx = 0
    start = 0
    while start < len(out):
        end = _adjust_boundary(out, min(len(out), start + size))
        chunk = out[start:end]
        last = end >= len(out)
        while trigger_idx < len(triggers) and \
                triggers[trigger_idx] < start:
            trigger_idx += 1
        triggered = trigger_idx < len(triggers) and \
            triggers[trigger_idx] < end
        if not triggered:
            keep = end if last else _adjust_boundary(
                out, start + step)
            pieces.append(out[start:keep])
            if last:
                break
            start = keep
            continue
        redacted = strong(chunk)
        if redacted == chunk and not last:
            keep = _adjust_boundary(out, start + step)
            pieces.append(out[start:keep])
            start = keep
            continue
        if last:
            pieces.append(redacted)
            break
        boundary = _adjust_boundary(
            out, start + step) - start
        if boundary < len(chunk) and boundary > 0 and \
                not chunk[boundary - 1].isspace() and \
                not chunk[boundary].isspace():
            # A token split by the boundary (label, value,
            # or reverse-frame value) must not be committed
            # in part: back up to its start.  A token longer
            # than the overlap cannot back up; commit the
            # step prefix and drop a masked token's tail.
            token_start = max(
                chunk.rfind(" ", 0, boundary),
                chunk.rfind("\t", 0, boundary),
                chunk.rfind("\n", 0, boundary),
                chunk.rfind("\r", 0, boundary)) + 1
            if token_start < step - 160 or token_start == 0:
                prefix = strong(chunk[:boundary])
                pieces.append(prefix)
                covered = start + boundary
                if prefix.endswith("[redacted]"):
                    while covered < len(out) and \
                            not out[covered].isspace():
                        covered += 1
                start = covered
                continue
            boundary = token_start
        dangling = _dangling_start(chunk[:boundary])
        if dangling is not None and dangling >= 32:
            boundary = dangling
        pieces.append(strong(chunk[:boundary]))
        start = start + boundary
    return "".join(pieces)


def redact(text: str) -> str:
    if isinstance(text, str):
        raw = text
    else:
        try:
            raw = str(text)
        except Exception:  # noqa: BLE001 - hostile/huge value
            return f"<{type(text).__name__} withheld>"
    truncated = len(raw) > _MAX_REDACT_CHARS
    out = raw[:_MAX_REDACT_CHARS + _REDACT_WINDOW]
    out = out.replace("\x00", "")
    if _UNICODE_SUSPECT_RE.search(out):
        from friday.secrets_text import _normalised_for_scan
        normalised = _normalised_for_scan(out)
        if normalised != out and \
                _STRONG_TRIGGER_RE.search(normalised):
            out = normalised
    restore: dict = {}
    try:
        out = _fast_redact(out, restore)
        from friday.secrets_text import redact as _strong
        out = _strong_bounded(out, _strong)
    except Exception as exc:  # noqa: BLE001
        # The strong redactor is the layer that knows secret
        # shapes the fast pass misses. If it cannot run, the
        # fast pass alone must not be presented as safe to
        # share: fail closed to a placeholder naming only
        # the type.
        return f"[redaction unavailable: {type(exc).__name__}]"
    for token, label in restore.items():
        out = out.replace(token, label)
    if len(out) > _MAX_REDACT_CHARS:
        out = out[:_MAX_REDACT_CHARS]
        truncated = True
    if truncated:
        out += " [truncated]"
    return out



def _cap_record_text(text: str) -> str:
    if len(text) <= _MAX_RECORD_CHARS:
        return text
    head = _MAX_RECORD_CHARS // 3
    tail = _MAX_RECORD_CHARS - head
    return (text[:head] + "\n[truncated]\n" + text[-tail:])


class _CappedRotatingFileHandler(RotatingFileHandler):
    """Rotating handler whose single records cannot exceed
    the rotation cap: RotatingFileHandler happily writes a
    record larger than maxBytes whole into a fresh file, so
    the size cap was a suggestion for huge records."""

    def format(self, record):  # noqa: A003 - logging API
        text = super().format(record)
        cap = max(256, int(self.maxBytes or 0) - 64)
        encoded = text.encode("utf-8", "replace")
        if len(encoded) <= cap:
            return text
        marker = b"\n[truncated]\n"
        head = (cap - len(marker)) // 3
        tail = cap - len(marker) - head
        clipped = encoded[:head] + marker + encoded[-tail:]
        return clipped.decode("utf-8", "ignore")

    def doRollover(self):  # noqa: N802 - logging API
        if self.backupCount > 0:
            super().doRollover()
            return
        # backupCount=0 in the stdlib handler closes and
        # reopens in append mode: the file grows unbounded
        # despite maxBytes. Truncate instead.
        if self.stream:
            self.stream.close()
            self.stream = None
        try:
            with open(self.baseFilename, "w",
                      encoding="utf-8"):
                pass
        except OSError:
            pass
        if not self.delay:
            self.stream = self._open()


def _enforce_log_caps(log_dir: Path, max_bytes: int,
                      backups: int) -> None:
    """Bring pre-existing log files inside the caps.

    Rotation only bounds files this handler writes going
    forward: stale daemon.log.N beyond the backup count (an
    older, larger config) and oversized files from before
    the caps existed otherwise kept the total footprint
    unbounded forever. Oversized kept files keep their tail
    (newest lines); symlinked backups are unlinked, never
    followed/truncated through."""
    import re as _re
    try:
        entries = list(log_dir.iterdir())
    except OSError:
        return
    for entry in entries:
        match = _re.fullmatch(r"daemon\.log\.(\d+)", entry.name)
        if match and int(match.group(1)) > backups:
            try:
                if entry.is_symlink() or entry.is_file():
                    entry.unlink()
            except OSError:
                pass
    keep = [log_dir / "daemon.log"] + [
        log_dir / f"daemon.log.{i}"
        for i in range(1, backups + 1)]
    for path in keep:
        try:
            if path.is_symlink():
                path.unlink()
                continue
            if not path.is_file():
                continue
            if path.stat().st_nlink > 1:
                # Hardlinked log (prod31-a): truncating
                # here rewrites the victim at its other
                # name. Setup quarantines the alias
                # before caps run; never truncate one.
                continue
            size = path.stat().st_size
            if size <= max_bytes:
                continue
            with path.open("r+b") as fh:
                fh.seek(size - max_bytes)
                tail = fh.read(max_bytes)
                # Drop the partial first line.
                cut = tail.find(b"\n")
                if 0 <= cut < len(tail) - 1:
                    tail = tail[cut + 1:]
                fh.seek(0)
                fh.write(tail)
                fh.truncate(len(tail))
        except OSError:
            continue


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = redact(record.getMessage())
            if len(message) > _MAX_RECORD_CHARS:
                message = (message[:_MAX_RECORD_CHARS]
                           + " [truncated]")
            record.msg = message
            record.args = ()
            # %(name)s/%(levelname)s are rendered by the
            # formatter too: a logger (or mutated level)
            # named with a secret shape leaked raw, including
            # a non-string name the formatter would str().
            record.name = redact(record.name)[:200]
            record.levelname = redact(record.levelname)[:200]
            # The formatter renders exc_info AFTER filters run,
            # so redacting only a pre-set exc_text left every
            # logger.exception traceback (exception messages
            # included) unredacted on disk. Render + redact it
            # here and clear exc_info so no handler re-renders
            # the raw traceback.
            if record.exc_info and record.exc_info[0] is not None:
                _full = "".join(traceback.format_exception(
                    *record.exc_info))
                # redact() windows past its cap and marks
                # truncation itself; slicing here first would
                # slice a straddling secret into a prefix.
                # The rendered traceback is capped like the
                # message: redact() alone allows ~256K, so one
                # huge exception blew straight past the
                # rotation size cap. Keep head + tail (the
                # exception line lives at the tail).
                record.exc_text = _cap_record_text(
                    redact(_full))
                record.exc_info = None
            elif record.exc_text:
                record.exc_text = _cap_record_text(
                    redact(record.exc_text))
            if record.stack_info:
                record.stack_info = _cap_record_text(
                    redact(record.stack_info))
        except Exception:
            # Unredacted record must never reach a handler:
            # drop the line rather than leak a secret shape
            # the redactor choked on.
            return False
        return True


def _bounded_int(value, *, default: int, low: int,
                 high: int) -> int:
    # Strict: True/"7"/7.9 are corrupt bounds, not sizes/levels.
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return max(low, min(high, value))


def setup_daemon_logging(log_dir: Path, *, max_bytes: int = 2_000_000,
                         backups: int = 5,
                         level: int = logging.INFO) -> logging.Logger:
    log_dir = Path(log_dir)
    # Wrong-type log folder (prod31-a): a file/FIFO/
    # broken link standing where logs/ belongs raised
    # raw from mkdir and the daemon ran logless;
    # quarantine-preserve the blocker like every other
    # state folder. A symlink to a real folder is the
    # deliberate-relocation shape ensure_state_dir
    # leaves alone.
    from friday.atomic_io import ensure_state_dir
    ensure_state_dir(log_dir)
    # maxBytes=0 means "never rotate" to RotatingFileHandler:
    # an unbounded daemon.log. Clamp every bound to a sane,
    # finite footprint instead of trusting the caller.
    max_bytes = _bounded_int(max_bytes, default=2_000_000,
                             low=1024, high=100_000_000)
    backups = _bounded_int(backups, default=5, low=0, high=20)
    level = _bounded_int(level, default=logging.INFO,
                         low=logging.DEBUG, high=logging.CRITICAL)
    # A linked daemon.log must not redirect log writes
    # into an unrelated file (prod31-a): the symlink
    # form was unlinked, but a hardlink -- the invisible
    # alias -- was appended through, and the oversized
    # cap truncation below rewrote the victim file at
    # its other name; a folder/FIFO/socket raised or
    # hung the handler open forever. Quarantine the
    # entry itself aside exactly once (target/other
    # name untouched, contents preserved), backups
    # included, before caps or the handler touch it.
    from friday.atomic_io import (
        recover_linked_or_wrong_type_state_file)
    _recovered = []
    for _name in ["daemon.log"] + [
            f"daemon.log.{i}"
            for i in range(1, backups + 1)]:
        _dest = recover_linked_or_wrong_type_state_file(
            log_dir / _name)
        if _dest is not None:
            _recovered.append((_name, _dest.name))
    _enforce_log_caps(log_dir, max_bytes, backups)
    logger = logging.getLogger("jarvis.daemon")
    logger.setLevel(level)
    logger.propagate = False
    target = str((log_dir / "daemon.log").resolve())
    parent = logging.getLogger("jarvis")
    handler = None
    if _recovered:
        # A reused handler's stream still points at the
        # quarantined inode; close ours so the fresh
        # log file is the one written.
        close_daemon_logging()
    for existing in list(logger.handlers):
        if isinstance(existing, _CappedRotatingFileHandler) \
                and existing.baseFilename == target and \
                getattr(existing, "stream", None) is not None:
            handler = existing
            break
    # Remove only handlers this setup owns (marked, or a legacy
    # rotating handler for a different daemon.log): closing
    # foreign handlers (test capture, embedding app) or leaving
    # our old handler on the jarvis parent would duplicate
    # writes into the previous profile's log after a re-setup.
    for owner in (logger, parent):
        for existing in list(owner.handlers):
            if existing is handler:
                continue
            ours = getattr(existing, "_jarvis_daemon_log",
                           False) is True
            legacy = isinstance(existing, RotatingFileHandler) \
                and existing.baseFilename.endswith("daemon.log")
            if ours or legacy:
                owner.removeHandler(existing)
                try:
                    existing.close()
                except Exception:  # noqa: BLE001
                    pass
    if handler is None:
        handler = _CappedRotatingFileHandler(
            target, maxBytes=max_bytes, backupCount=backups,
            encoding="utf-8")
        handler.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)s %(name)s %(message)s"))
    else:
        handler.maxBytes = max_bytes
        handler.backupCount = backups
        # Re-assert the format: a mutated formatter could
        # render unredacted record fields (pathname, args).
        handler.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)s %(name)s %(message)s"))
    handler._jarvis_daemon_log = True  # type: ignore[attr-defined]
    logger._jarvis_log_recovery = "; ".join(  # type: ignore[attr-defined]
        f"{name} was not a regular file; quarantined "
        f"to {dest} (contents preserved; a link's "
        "target is untouched)"
        for name, dest in _recovered)
    if not any(isinstance(f, RedactingFilter)
               for f in handler.filters):
        handler.addFilter(RedactingFilter())
    # The daemon file handler is the primary handler on both
    # loggers: foreign handlers (embedding app, test capture
    # attached to non-propagating loggers) are preserved, but
    # they must not displace ours from the head of the list
    # just because a previous setup was closed first.
    if handler in logger.handlers:
        logger.removeHandler(handler)
    logger.handlers.insert(0, handler)
    # Every jarvis.* logger (panel, voice, operator, paint),
    # not just jarvis.daemon: attach the same redacted file
    # handler + filter at the jarvis parent, and a filter on
    # root handlers so console output is redacted too. This
    # wiring is re-asserted on every call: root/parent handlers
    # added after an earlier setup must not stay unredacted
    # just because the file handler already existed.
    parent.setLevel(level)
    if handler in parent.handlers:
        parent.removeHandler(handler)
    parent.handlers.insert(0, handler)
    if not any(isinstance(f, RedactingFilter)
               for f in parent.filters):
        parent.addFilter(RedactingFilter())
    for root_handler in logging.getLogger().handlers:
        if not any(isinstance(f, RedactingFilter)
                   for f in root_handler.filters):
            root_handler.addFilter(RedactingFilter())
    return logger


def close_daemon_logging() -> None:
    """Close and detach the daemon.log file handler.

    Windows cannot delete/rename a profile directory while
    daemon.log is open (WinError 32); POSIX masks that.
    Daemon stop and panel close call this so restart,
    upgrade and temp-profile cleanup work on Windows.
    Foreign handlers are never touched.
    """
    for owner in (logging.getLogger("jarvis.daemon"),
                  logging.getLogger("jarvis")):
        for existing in list(owner.handlers):
            ours = getattr(
                existing, "_jarvis_daemon_log",
                False) is True
            legacy = isinstance(
                existing, RotatingFileHandler) and \
                existing.baseFilename.endswith("daemon.log")
            if ours or legacy:
                owner.removeHandler(existing)
                try:
                    existing.close()
                except Exception:  # noqa: BLE001
                    pass
