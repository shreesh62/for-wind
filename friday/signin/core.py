"""Sign-in planner/executor: log in like a human, broker holds secrets.

Preference order, exactly like a person who is already set up:
1. existing Chrome session (already signed in -> do nothing),
2. Google one-click / account chooser (no password touched),
3. username+password form, password injected by the credential broker
   straight into the field (never through the planner/LLM/logs),
4. human lane for CAPTCHA / 2FA / passkey / biometric prompts, flagged
   for WhatsApp notification to the owner. Never bypassed.

Safety floor:
- Origin binding + phishing refusal: a credential is only injected on
  the service's real hosts (Gmail binds mail.google.com AND
  accounts.google.com, where the password form actually lives) over
  https. Lookalike/punycode/http pages are refused before anything is
  clicked or typed; the username is typed only after the broker
  preflight proves the password would be injectable on this origin.
- Identity verification: already-signed-in, one-click and chooser
  paths must match the requested/saved account exactly. A different
  visible account is reported as wrong_account, never success;
  ambiguous choices ask instead of guessing.
- Wrong password / any submitted-but-not-signed-in outcome: stop
  immediately, never retry the same password, broker lockout backs
  off further attempts.
- Broad toggles govern: Gmail under Email, Instagram under Messaging,
  generic sites under Browser. ASK level needs approval.
- Passwords supplied in chat text are refused and never echoed back
  in the service slot, plan, steps or result.
- Evidence steps carry labels/states only, never values.
"""

from __future__ import annotations

import logging
import math
import re
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlparse

from friday.exc_note import exc_note
from friday.human.perception import Element, Observation
from friday.secrets_text import redact as _redact
from friday.profile.credentials import (
    CredentialBroker, origin_hosts, origin_matches)
from friday.profile.model import AutonomyLevel, Profile

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ServiceSpec:
    id: str
    aliases: tuple
    toggle: str
    start_url: str = field(repr=False)
    hosts: tuple = field(repr=False)  # credential hosts
    signed_in_markers: tuple = field(default=(), repr=False)
    username_hint: str = field(default="username", repr=False)

    def __post_init__(self) -> None:
        # A spec is origin-binding evidence: a malformed one must
        # fail at construction, never bind a credential to a
        # host/start pair nobody reviewed.
        def _tuple_of_str(value, cap, limit):
            return isinstance(value, (list, tuple)) \
                and len(value) <= cap and all(
                    isinstance(v, str) and v.strip()
                    and len(v) <= limit for v in value)
        def _host_ok(h):
            return h == h.strip().lower().rstrip(".") \
                and h.isascii() and "%" not in h \
                and not any(c in h for c in "/\\:@#?[] \t") \
                and ".." not in h \
                and not h.startswith((".", "-")) \
                and all(label and len(label) <= 63
                        and not label.startswith("-")
                        and not label.endswith("-")
                        and all(c.isalnum() or c == "-"
                                for c in label)
                        for label in h.split("."))
        hosts_ok = _tuple_of_str(self.hosts, 20, 253) \
            and bool(self.hosts) and all(
                _host_ok(h) for h in self.hosts)
        parsed = urlparse(self.start_url) if isinstance(
            self.start_url, str) and len(self.start_url) <= 2048 \
            else None
        start_host = (parsed.hostname or "").lower().rstrip(".") \
            if parsed else ""
        if not isinstance(self.id, str) \
                or not re.fullmatch(r"[a-z0-9_-]{1,50}", self.id) \
                or not _tuple_of_str(self.aliases, 20, 100) \
                or not isinstance(self.toggle, str) \
                or not re.fullmatch(r"[a-z0-9_-]{1,50}", self.toggle) \
                or not hosts_ok \
                or not _tuple_of_str(
                    self.signed_in_markers, 20, 200) \
                or not isinstance(self.username_hint, str) \
                or len(self.username_hint) > 200 \
                or parsed is None \
                or parsed.scheme.lower() != "https" \
                or parsed.username or parsed.password \
                or not any(start_host in (h, "www." + h)
                           for h in self.hosts):
            raise ValueError("malformed service spec")
        object.__setattr__(self, "aliases", tuple(
            a.strip().lower() for a in self.aliases))
        object.__setattr__(self, "hosts", tuple(self.hosts))
        object.__setattr__(self, "signed_in_markers", tuple(
            self.signed_in_markers))


SERVICES: Dict[str, ServiceSpec] = {
    "gmail": ServiceSpec(
        "gmail", ("gmail", "google mail", "google", "mail",
         "जीमेल", "जिमेल", "mail.google.com", "gmail.com"),
        "email", "https://mail.google.com/",
        # No bare google.com: any *.google.com page (Docs form etc.)
        # must not count as a Gmail origin.
        ("mail.google.com", "accounts.google.com"),
        ("compose", "inbox", "search mail"), "Google email address"),
    "instagram": ServiceSpec(
        "instagram", ("instagram", "insta", "ig", "इंस्टाग्राम",
         "इन्स्टाग्राम", "इंस्टा", "इन्स्टा",
         "instagram.com"),
        "messaging", "https://www.instagram.com/",
        ("instagram.com",),
        ("home", "search", "explore", "messages", "profile"),
        "Instagram username"),
    "whatsapp": ServiceSpec(
        "whatsapp", ("whatsapp", "whatsapp web", "wa web",
         "व्हाट्सएप",
         "व्हॉट्सअॅप", "व्हाट्सऐप",
         "web.whatsapp.com", "whatsapp.com"),
        "messaging", "https://web.whatsapp.com/",
        ("web.whatsapp.com",), ("chats", "search or start new chat"),
        "phone number (QR/passkey on phone)"),
    "chatgpt": ServiceSpec(
        "chatgpt", ("chatgpt", "openai", "gpt chat",
         "चैटजीपीटी",
         "चॅटजीपीटी", "chatgpt.com", "chat.openai.com"),
        "browser", "https://chatgpt.com/",
        ("chatgpt.com", "auth.openai.com"),
        ("new chat", "search chats"), "email address"),
    "github": ServiceSpec(
        "github", ("github", "गिटहब", "github.com"),
        "coding", "https://github.com/login",
        ("github.com",), ("dashboard", "pull requests", "issues"),
        "GitHub username or email"),
}

# Legitimate SSO redirect hosts for generic services. Landing here is
# not phishing; a password is still only injected if the handle is
# bound to that host (or it is a known service host).
SSO_HOSTS = ("accounts.google.com", "login.microsoftonline.com",
             "login.live.com", "appleid.apple.com", "auth.openai.com",
             "login.salesforce.com", "id.atlassian.com",
             "auth.atlassian.com")

_LOOKALIKE_WORDS = ("google", "gmail", "instagram", "whatsapp",
                    "facebook", "chatgpt", "openai", "github",
                    "microsoft", "apple", "amazon", "paypal")

_SECRET_WORDS = ("password", "passwd", "pwd", "passcode", "secret",
                 "api key", "api_key", "api-key", "apikey",
                 "token is", "otp is", "one-time code",
                 "one time code", "verification code is",
                 "security code", "auth code", "passphrase",
                 "pass phrase", "private key", "private-key",
                 "2fa", "mfa code", "totp", "recovery code",
                 "backup code", "seed phrase", "mnemonic",
                 "session cookie", "signing key",
                 "encryption key", "ssh key", "access key",
                 "authenticator code")
# Whole-word secret labels: "gmail otp 123456" supplies a secret
# even without "is". Word boundaries keep "tokenizer"/"pinboard"
# style service names from false-flagging. Glued digit forms
# ("otp123456") and bare cookie/bearer/authenticator/mfa labels
# supply one too.
_SECRET_WORD_RE = re.compile(
    r"\b(otp|pin|cvv|token|credential|credentials|cookie|"
    r"bearer|authenticator|mfa)\b|\b(otp|pin|cvv)\d{3,}")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def resolve_service(name: str) -> Optional[ServiceSpec]:
    if not isinstance(name, str) or len(name) > 500:
        return None
    cleaned = unicodedata.normalize("NFKC", name)
    cleaned = "".join(c for c in cleaned
                      if unicodedata.category(c) != "Cf")
    key = " ".join(cleaned.strip().lower().split())
    if not key:
        return None
    # Crazy285: a trailing-dot host spelling (gmail.) and
    # a signin prefix/suffix word name the same service;
    # the remaining identity must still match exactly, so
    # gmail..com and gmail-signin.example stay unknown.
    if key.endswith(".") and ".." not in key:
        key = key[:-1]
    for _affix in ("signin ", "sign in ", "login "):
        if key.startswith(_affix):
            key = key[len(_affix):]
            break
    for _affix in (" signin", " sign in", " login"):
        if key.endswith(_affix):
            key = key[:-len(_affix)]
            break
    if not key:
        return None
    spec = SERVICES.get(key)
    if isinstance(spec, ServiceSpec):
        return spec
    # URL spellings of a known host are the same identity
    # (crazy246): www.gmail.com and
    # https://mail.google.com/ name Gmail exactly, while
    # a userinfo or lookalike host (gmail.com@evil,
    # gmail.com.evil) stays unknown. Identity only: the
    # start URL and credential hosts stay the spec's.
    if "://" in key or key.startswith("www."):
        parsed = urlparse(
            key if "://" in key else "https://" + key)
        host = (parsed.hostname or "").lower().rstrip(".")
        if parsed.username or parsed.password or not host:
            return None
        for spec in SERVICES.values():
            if isinstance(spec, ServiceSpec) and isinstance(
                    spec.aliases, tuple) and any(
                    host in (alias, "www." + alias)
                    for alias in spec.aliases
                    if isinstance(alias, str)
                    and "." in alias):
                return spec
        return None
    # Separator spellings of one service name are the same
    # identity (crazy230): chat-gpt / git hub / whats app /
    # google_mail fold to the alias they spell. Folding is
    # exact after separator removal, so lookalikes
    # (gmaill, instagran, gmail.evil.example) stay unknown.
    folded = re.sub(r"[-_ ]+", "", key)
    for spec in SERVICES.values():
        # A mutated aliases string would substring-match; only a
        # real tuple of alias strings is identity evidence.
        if isinstance(spec, ServiceSpec) and isinstance(
                spec.aliases, tuple) and (
                key in spec.aliases or folded in {
                    re.sub(r"[-_ ]+", "", alias)
                    for alias in spec.aliases
                    if isinstance(alias, str)}):
            return spec
    # Truncated host alias (crazy264): mail.google /
    # chat.openai / web.whatsapp name the same service
    # as their full host alias; the remaining dotted
    # stem is still exact, so lookalikes stay unknown.
    if "." in key:
        for spec in SERVICES.values():
            if isinstance(spec, ServiceSpec) and isinstance(
                    spec.aliases, tuple) and any(
                    isinstance(alias, str)
                    and alias.count(".") >= 2
                    and key == alias.rsplit(".", 1)[0]
                    for alias in spec.aliases):
                return spec
    return None


def parse_service_request(text: str) -> Tuple[str, str, bool]:
    """(service, username, secret_supplied) from a raw service slot.

    Chat text like "gmail with password X" must never be echoed: the
    secret flag tells the caller to refuse, and only the recognised
    service id (or a short sanitised generic name) survives.
    "instagram as bob" yields the username slot."""
    if not isinstance(text, str):
        return "", "", False
    if len(text) > 20000:
        # The secret scan is bounded; a secret past the cap must
        # not read as "no secret supplied".
        return "", "", True
    raw = " ".join(text[:2000].strip().split())
    low = raw.lower()
    # Scan a normalised copy: fullwidth/Cf-hidden spellings of
    # a secret label are the same supplied secret.
    _scan_raw = unicodedata.normalize(
        "NFKC", " ".join(text[:20000].strip().split()))
    _unfolded = re.sub(
        r"(?<=[a-z])@(?=[a-z])", "a", "".join(
            c for c in _scan_raw
            if unicodedata.category(c) != "Cf").lower().translate(
                _CONFUSABLES))
    _scan = _leet_fold(_unfolded)
    # Both copies: leet folding turns "otp123456" into letters,
    # hiding the glued-digit form from the label scan.
    from friday.secrets_text import contains_secret
    secret = contains_secret(raw) or any(
        w in _scan for w in _SECRET_WORDS) or bool(
        _SECRET_WORD_RE.search(_scan)) or bool(
        _SECRET_WORD_RE.search(_unfolded)) or bool(re.search(
            r"\b(code|passcode|otp|pin)\b\s*(is|:|=)?\s*\d{4,}",
            _scan))
    spec = resolve_service(raw)
    if spec:
        return spec.id, "", secret
    username = ""
    m = re.match(r"^(.+?)\s+as\s+(\S+)$", raw, re.IGNORECASE)
    if m and not secret:
        username = m.group(2).strip(".,")[:200]
        raw, low = m.group(1).strip(), m.group(1).strip().lower()
        spec = resolve_service(raw)
        if spec:
            return spec.id, username, secret
    # Known alias as a whole word inside longer text --
    # only with benign request words around it (crazy230):
    # "login to gmail" / "my gmail account" is Gmail, but
    # "evil-gmail" / "gmail.evil.example" laundered a
    # lookalike into the real service identity. A secret-
    # bearing text keeps the alias so the caller refuses
    # it as secret-supplied, never as an unknown service.
    _benign = {"please", "login", "log", "in", "sign",
               "into", "to", "the", "my", "account", "open",
               "on", "for", "me", "karo", "kar", "do",
               # crazy246: "gmail app" / "github website"
               # name the same service surface.
               "app", "website", "site", "web", "page",
               # crazy264: "openai chat" names ChatGPT.
               "chat"}
    # Benign surface suffix after a separator spelling
    # (crazy264): "g-mail app" / "chat-gpt app" /
    # "git-hub app" resolve once the suffix is lifted;
    # the stem still folds exactly, lookalikes do not.
    _stem = re.sub(
        r"(?:\s+(?:app|website|site|web|page|chat))+$",
        "", low)
    if _stem != low and not secret:
        spec = resolve_service(_stem)
        if spec:
            return spec.id, username, secret
    for spec in sorted(SERVICES.values(),
                       key=lambda s: -max(len(a) for a in s.aliases)):
        for alias in sorted(spec.aliases, key=len, reverse=True):
            # Not hyphen/dot-glued (crazy246): benign
            # words around a separate alias name the
            # service, but "gmail-login-page" is a
            # lookalike identity, not gmail + benign.
            match = re.search(
                rf"(?<![\w.-]){re.escape(alias)}"
                rf"(?![\w.-])", low)
            if not match:
                continue
            rest = (low[:match.start()] + " "
                    + low[match.end():])
            rest_words = re.findall(r"[a-z0-9]+", rest)
            if secret or all(
                    w in _benign for w in rest_words):
                return spec.id, username, secret
    if secret:
        return "", username, True
    # Generic service: keep at most three plain words, nothing else.
    words = [w for w in re.findall(r"[A-Za-z0-9._-]+", raw)
             if w.lower() not in ("please", "login", "log", "in",
                                  "sign", "into", "to", "the")]
    return " ".join(words[:3]).lower(), username, secret


def clean_service_name(text: str) -> str:
    return parse_service_request(text)[0]


def host_of(url: str) -> str:
    if not isinstance(url, str) or len(url) > 4096:
        return ""
    return (urlparse(url).hostname or "").lower().rstrip(".")


def _is_punycode(host: str) -> bool:
    return any(label.startswith("xn--") for label in host.split("."))


def is_phishing_host(host: str, allowed_hosts: Sequence[str]) -> bool:
    """A host that impersonates a known service but is not one of its
    real hosts, including punycode homographs."""
    if not isinstance(host, str) or len(host) > 500:
        return True
    host = host.strip().lower().rstrip(".")
    if not host:
        # No host is unknown, never a clean non-phishing host.
        return True
    allowed = [h.strip().lower().rstrip(".")
               for h in allowed_hosts
               if isinstance(h, str) and h.strip()] \
        if isinstance(allowed_hosts, (list, tuple)) else []
    if any(host == h or host == "www." + h for h in allowed):
        return False
    if any(host.endswith("." + h) for h in allowed):
        # A subdomain that is itself a known real host (a
        # service spec's credential host or a legitimate SSO
        # host, e.g. mail/accounts under google.com) is that
        # service, not impersonation.  An arbitrary unlisted
        # subdomain (evil.<allowed>) is impersonation-shaped,
        # not automatically that service.
        _known = set(SSO_HOSTS)
        for _spec in SERVICES.values():
            _known.update(_spec.hosts)
        return host not in _known
    if _is_punycode(host):
        return True
    if not host.isascii():
        # A non-ASCII host that is not an allowed host is a
        # homograph risk; unknown never reads as safe here.
        return True
    decoded = host
    try:
        decoded = host.encode("ascii").decode("idna")
    except Exception as exc:  # noqa: BLE001
        logger.warning("signin idna decode failed (%s)",
                       type(exc).__name__)
    folded = host.translate(str.maketrans({
        "0": "o", "1": "l", "3": "e", "4": "a", "5": "s",
        "7": "t", "8": "b"})).replace("rn", "m").replace(
            "vv", "w")
    return any(word in host or word in decoded or word in folded
               for word in _LOOKALIKE_WORDS)


# -- page state detection ---------------------------------------------------
# Bare captcha words are NOT a challenge by themselves: login
# forms carry "Protected by reCAPTCHA" footer badges, help pages
# discuss captchas, settings pages say "security check", and a
# "Robotics Club" nav label contains "robot".  Tiered detection:
# interactive robot/captcha elements and challenge-shaped
# phrases always human-lane; bare markers only when corroborated
# (password field, title interstitial, or no other state).
CAPTCHA_MARKERS = ("captcha", "recaptcha", "hcaptcha",
                   "security check")
_ROBOT_LABEL_RE = re.compile(
    r"(i'?m not a robot|i am not a robot|are you a robot"
    r"|confirm you('re| are) not a bot|not a bot)")
_CAPTCHA_ELEMENT_RE = re.compile(
    r"\b(captcha|recaptcha|hcaptcha|turnstile)\b")
# Invisible-captcha footer badge: meant to be submitted through;
# a real challenge then appears post-submit and is caught then.
_CAPTCHA_BADGE_RE = re.compile(
    r"protected by (re)?captcha[^.]*"
    r"(privacy|terms)?|protected by hcaptcha[^.]*"
    r"(privacy|terms)?")
TWO_FACTOR_MARKERS = ("verification code", "two-factor", "two factor",
                      "2-step verification", "authenticator",
                      "enter the code", "enter code", "check your phone",
                      "approve the sign-in", "approve sign-in",
                      "security code", "one-time code",
                      "digit code", "tap yes", "sms code",
                      "text message code", "verify it's you",
                      "verify it\u2019s you", "confirm your identity")
WRONG_PASSWORD_MARKERS = ("wrong password", "incorrect password",
                          "password is incorrect", "invalid password",
                          "couldn't sign you in", "could not sign you in",
                          "username or password is incorrect",
                          "incorrect username or password",
                          "login details are incorrect",
                          "sorry, your password was incorrect",
                          "invalid credentials", "login failed",
                          "authentication failed",
                          "password incorrect",
                          "password isn't right",
                          "password doesn't match",
                          "password does not match")
EXPIRED_MARKERS = ("session expired", "session has expired",
                   "you've been signed out", "you have been signed out",
                   "sign in again", "please log in again",
                   "your session timed out")
CHOOSER_MARKERS = ("choose an account", "choose account",
                   "select an account", "use another account")
GOOGLE_BUTTON_MARKERS = ("continue as", "sign in with google",
                         "log in with google", "continue with google")
PASSKEY_MARKERS = ("passkey", "use your fingerprint", "face id",
                   "touch id", "biometric", "security key", "webauthn",
                   "scan the qr code", "scan qr code", "scan qr",
                   "face recognition")
SIGNED_OUT_MARKERS = ("log in", "sign in", "log into", "sign into")


_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0455": "s", "\u04bb": "h", "\u03b1": "a", "\u03bf": "o",
    "\u03c1": "p", "\u03c4": "t", "\u03bd": "v", "\u03b9": "i",
    "\u03b5": "e", "\u03c5": "u", "\u03c7": "x", "\u03ba": "k",
    "\u03b7": "n", "\u03c9": "w", "\u03b3": "r", "\u03bc": "u",
    "\u043a": "k", "\u043c": "m", "\u043d": "h", "\u0442": "t",
    "\u0432": "b", "\u0458": "j",
})
_LEET = str.maketrans({"0": "o", "1": "l", "3": "e", "4": "a",
                       "5": "s", "7": "t", "8": "b"})


def _leet_fold(text: str) -> str:
    def _fold(match):
        tok = match.group(0)
        if any(c.isalpha() for c in tok) and any(
                c.isdigit() for c in tok):
            return tok.translate(_LEET)
        return tok
    return re.sub(r"[^\W_]+", _fold, text)


def _normalise_page_text(value: str) -> str:
    """NFKC + format-char strip + confusable fold, so a
    fullwidth/ZWSP/homoglyph spelling of a challenge marker
    ("ｃａｐｔｃｈａ", "verification<ZWSP> code", "p<cy-a>sskey")
    is the marker it renders as, never a form to inject into."""
    text = unicodedata.normalize("NFKC", value)
    text = "".join(c for c in text
                   if unicodedata.category(c) != "Cf")
    return _leet_fold(text.lower().translate(_CONFUSABLES))


def _text(obs: Observation) -> str:
    title = obs.title if isinstance(getattr(obs, "title", None),
                                     str) else ""
    text = obs.text if isinstance(getattr(obs, "text", None),
                                  str) else ""
    parts = [title[:2000], text[:50000]]
    parts += [_elabel(e)[:500] for e in _elements(obs)]
    return _normalise_page_text(
        " \n ".join(parts))[:100000]


def _has(text: str, markers: Sequence[str]) -> bool:
    return any(m in text for m in markers)


def _etype(e) -> str:
    attrs = getattr(e, "attrs", None)
    value = attrs.get("type") if isinstance(attrs, dict) else None
    return value.strip().lower() if isinstance(value, str) else ""


def _erole(e) -> str:
    role = getattr(e, "role", "")
    return role.strip().lower() if isinstance(role, str) else ""


def _elabel(e) -> str:
    label = getattr(e, "label", "")
    return label[:5000] if isinstance(label, str) else ""


def _elements(obs) -> list:
    elements = getattr(obs, "elements", ())
    if not isinstance(elements, (list, tuple)):
        return []
    return list(elements)[:1000]


def _field_attr(e, name: str) -> str:
    attrs = getattr(e, "attrs", None)
    value = attrs.get(name) if isinstance(attrs, dict) else None
    return value.strip().lower() if isinstance(value, str) else ""


def _field_usable(e) -> bool:
    """Disabled/readonly fields never receive a credential:
    typing into one either fails silently or lands the secret
    in a field the user cannot see or clear."""
    if getattr(e, "enabled", True) is False:
        return False
    attrs = getattr(e, "attrs", None)
    if isinstance(attrs, dict):
        for name in ("disabled", "readonly", "aria-disabled"):
            if name in attrs and attrs[name] not in (
                    False, None, "false"):
                return False
    return True


def _field_identity(e) -> str:
    parts = [_elabel(e)]
    # Title attribute too (crazy305): a field titled PIN/
    # PAN is that qualified field whatever its label says.
    for name in ("autocomplete", "name", "id", "placeholder",
                 "aria-label", "title"):
        parts.append(_field_attr(e, name))
    # Separator spellings name the same field (crazy161):
    # wifi_password / app-password / current-password in a
    # name/id/autocomplete attribute is the qualified (or
    # current) password its spaced label spelling is.
    return re.sub(r"[_-]+", " ",
                  _normalise_page_text(" ".join(parts)))


def _autocomplete_field(e) -> str:
    """The autocomplete field name: per spec the last token
    (section-*/shipping/billing modifiers precede it), so
    "section-blue current-password" names current-password
    and "cc-number" names a card field, whatever the label
    says (crazy249)."""
    tokens = _field_attr(e, "autocomplete").split()
    return tokens[-1] if tokens else ""


def _password_field(obs: Observation) -> Optional[Element]:
    """The current-password field, or None. A new/confirm/
    one-time-code field is the wrong field: injecting the
    saved password there can set it as a new password or burn
    a 2FA attempt. A page carrying new/confirm fields is a
    set/change-password form, not a sign-in form, so no field
    on it receives the credential."""
    candidates = [e for e in _elements(obs)
                  if _etype(e) == "password" and _field_usable(e)]
    if not candidates:
        return None
    wrong = ("new password", "confirm",
             "repeat password", "re enter", "reenter",
             "one time", "verification code",
             "security code", "authenticator", "otp", "totp",
             # Recovery/backup codes and API keys are other
             # secrets' fields, never the password's (crazy106).
             "recovery code", "backup code", "api key",
             "secret key", "access token",
             # Qualified passwords are other credentials
             # (crazy129): the account password typed into a
             # Wi-Fi/app/router field leaks it to that form,
             # and a visibility toggle is not a field at all.
             # Temporary/hint/PIN/passcode fields and the
             # Devanagari new-password label are the same
             # wrong field (crazy161).
             "wi fi password", "wifi password", "app password",
             "router password", "router pass", "device password",
             "temporary password", "temp password",
             "password hint", "hint",
             # crazy177: old/master/vault/encryption/admin/
             # shared/recovery passwords are other credentials
             # exactly like Wi-Fi/app ones; "password for X"
             # names someone/something else's field.
             "old password", "master password",
             "vault password", "encryption password",
             "admin password", "shared password",
             "recovery password", "password for",
             # crazy195: create/choose/set-password and an
             # optional password are account-creation fields;
             # the saved credential typed there becomes a new
             # password on a site it was never saved for.
             "create password", "create a password",
             "choose password", "choose a password",
             "set password", "set a password",
             "password optional", "optional password",
             "(optional)",
             "नया पासवर्ड", "नई पासवर्ड", "अस्थायी पासवर्ड",
             "कन्फर्म", "पासवर्ड हिंट",
             # crazy233: Marathi/Hindi new/old/create/repeat
             # password labels are the same wrong field.
             "नवीन पासवर्ड", "जुना पासवर्ड", "पुराना पासवर्ड",
             "पासवर्ड तयार", "पासवर्ड बनवा", "पासवर्ड बनाएं",
             "पासवर्ड पुन्हा", "पासवर्ड फिर", "नवीन गुप्तशब्द",
             "visibility", "show password",
             # crazy267: card-number/CVV fields are payment
             # secrets' fields, never the password's, even
             # when masked as type=password.
             "card number", "card code", "cvv", "cvc",
             # crazy272: MPIN/Aadhaar/account-number and
             # username/email fields are other identifiers'
             # fields, never the password's.
             "aadhaar", "aadhar", "account number",
             "username", "user name", "email", "e mail",
             # crazy288: expiry/passport/account-holder and
             # recovery/backup contact fields are other
             # identifiers' fields, never the password's,
             # even when masked as type=password.
             "expiry", "passport", "account holder",
             "backup", "recovery",
             # crazy305: finance/identity/security-answer
             # fields are other identifiers' fields, never
             # the password's, even masked as type=password.
             "salary", "bank balance", "credit score",
             "pnr", "employee id", "roll number", "uan",
             "demat", "folio", "cheque", "passbook",
             "insurance policy", "student id",
             "hall ticket", "latitude", "longitude",
             "billing address", "delivery address",
             "place of birth", "first school", "pet name",
             "favourite teacher", "favorite teacher",
             "mother maiden", "security answer",
             "date of birth", "ssh key", "locker",
             "marksheet",
             # crazy323: payroll/identity/vehicle/legal/
             # education/travel/health/contact/finance/
             # credential/security-question fields are other
             # identifiers' fields, never the credential's,
             # even masked or labelled as the login field.
             "ctc", "voter", "ration", "driving licence",
             "driving license", "imei", "mac address",
             "offer letter", "bank account", "flat number",
             "permanent address", "github token",
             "database url", "refresh token", "puk",
             "payroll", "live location", "exam score",
             "boarding pass", "electricity bill",
             "insurance claim", "blood pressure", "therapy",
             "emergency contact", "hra", "chassis",
             "transcript", "report card", "school name",
             "college id", "hostel", "postal address",
             "primary phone", "azure key", "stripe key",
             "redis", "esim", "train ticket",
             "amazon order", "gate pass", "gas bill", "bsb",
             "timesheet", "leave balance", "gratuity",
             "current account", "ppf", "home loan",
             "rent agreement", "fir number",
             "birth certificate", "farmer", "mother name",
             "father name", "nominee", "heart rate",
             "sleep data", "diagnosis", "warranty",
             "claim number", "library card", "society name",
             "landline", "discord", "password question",
             "secret question", "first pet", "birth city",
             "childhood street",
             # crazy341: admit/fee/scholarship/pmjay/
             # hotel/metro/fastag/health-report/netbanking/
             # premium/gst/udyam/family-name/signal/apple/
             # google/native/resignation/form16/puc/meter/
             # wallet/loyalty/tuition/flyer fields are other
             # identifiers' fields, never the credential's.
             "admit card", "bonafide", "fee receipt",
             "scholarship", "pmjay", "hotel booking",
             "metro card", "fastag", "vaccination",
             "blood sugar", "spo2", "cholesterol",
             "ultrasound", "ct scan", "netbanking",
             "insurance premium", "gst", "udyam",
             "wife name", "husband name", "signal number",
             "apple id", "google account", "native place",
             "resignation", "form 16", "puc", "meter number",
             "wallet balance", "loyalty", "tuition fee",
             "frequent flyer")
    plain = []
    for e in candidates:
        # A qualified autocomplete names another field's
        # secret (cc-number/cc-csc/tel/one-time-code): the
        # saved password never goes there, label or not.
        if _autocomplete_field(e) not in (
                "", "off", "on", "current-password"):
            continue
        identity = _field_identity(e)
        if any(marker in identity for marker in wrong) or \
                re.search(r"\b(?:pin|mpin|passcode|pan)\b", identity):
            if any(marker in identity for marker in (
                    "confirm", "repeat password")):
                # Confirm/repeat means a set/change-password
                # form: submitting it is never a sign-in.
                # A lone new-password field beside an explicit
                # current-password field (split login/signup
                # page) only excludes itself.
                return None
            continue
        plain.append(e)
    if not plain:
        return None
    for e in plain:
        if "current password" in _field_identity(e):
            return e
    return plain[0]


def _username_field(obs: Observation) -> Optional[Element]:
    """The account-identifier field. Search/newsletter/coupon
    boxes also say "account"/"email"; typing the username into
    one leaks it to the wrong form and starves the real login."""
    excluded = ("search", "newsletter", "subscribe",
                "subscription", "coupon", "promo", "referral",
                "invite", "gift", "discount",
                # Qualified emails are not the account
                # identifier (crazy129); another person's
                # email and an OTP phone are not either
                # (crazy161).
                "recovery email", "recovery e mail",
                "for receipts", "receipt email",
                "billing email", "notification email",
                "alternate email", "alternative email",
                "parent email", "guardian email",
                "spouse email", "partner email",
                "manager email", "for otp", "otp phone",
                "phone for otp",
                # crazy177: backup/admin identifiers are not
                # the account's own login identifier.
                "backup email", "admin email",
                "admin username", "admin user name",
                # crazy213: a new/choose-username field is
                # account creation, and an email/username
                # qualified by its purpose (for recovery /
                # receipts / admin) is not the login id.
                "new username", "choose username",
                "create username", "for recovery",
                "for receipts", "for admin", "for billing",
                "for notifications",
                # crazy233: Devanagari new-username is the
                # same account-creation field.
                "नवीन वापरकर्ता", "नया उपयोगकर्ता",
                "नवीन ईमेल", "नया ईमेल",
                # crazy267: OTP/code/card fields are other
                # secrets' fields, never the username's --
                # the unlabelled-field fallback offered the
                # vault username to a lone OTP/PIN box.
                "otp", "one time code", "verification code",
                "card number", "card code", "cvv", "cvc",
                "passcode",
                # crazy272: Aadhaar/account-number/password
                # fields are other secrets' fields, never
                # the username's.
                "aadhaar", "aadhar", "account number",
                "password",
                # crazy288: passport and recovery/backup
                # code/contact fields are other secrets'
                # fields, never the username's.
                "passport", "recovery", "backup",
                # crazy305: finance/identity/security-
                # answer fields are never the username's.
                "salary", "bank balance", "credit score",
                "pnr", "employee id", "roll number", "uan",
                "demat", "folio", "cheque", "passbook",
                "insurance policy", "student id",
                "hall ticket", "latitude", "longitude",
                "billing address", "delivery address",
                "place of birth", "first school",
                "pet name", "favourite teacher",
                "favorite teacher", "mother maiden",
                "security answer", "date of birth",
                "ssh key", "locker", "marksheet",
                # crazy323: payroll/identity/vehicle/legal/
                # education/travel/health/contact/finance/
                # credential/security-question fields are other
                # identifiers' fields, never the credential's,
                # even masked or labelled as the login field.
                "ctc", "voter", "ration", "driving licence",
                "driving license", "imei", "mac address",
                "offer letter", "bank account", "flat number",
                "permanent address", "github token",
                "database url", "refresh token", "puk",
                "payroll", "live location", "exam score",
                "boarding pass", "electricity bill",
                "insurance claim", "blood pressure", "therapy",
                "emergency contact", "hra", "chassis",
                "transcript", "report card", "school name",
                "college id", "hostel", "postal address",
                "primary phone", "azure key", "stripe key",
                "redis", "esim", "train ticket",
                "amazon order", "gate pass", "gas bill", "bsb",
                "timesheet", "leave balance", "gratuity",
                "current account", "ppf", "home loan",
                "rent agreement", "fir number",
                "birth certificate", "farmer", "mother name",
                "father name", "nominee", "heart rate",
                "sleep data", "diagnosis", "warranty",
                "claim number", "library card", "society name",
                "landline", "discord", "password question",
                "secret question", "first pet", "birth city",
                "childhood street",
             # crazy341: admit/fee/scholarship/pmjay/
                # hotel/metro/fastag/health-report/netbanking/
                # premium/gst/udyam/family-name/signal/apple/
                # google/native/resignation/form16/puc/meter/
                # wallet/loyalty/tuition/flyer fields are other
                # identifiers' fields, never the credential's.
             "admit card", "bonafide", "fee receipt",
                "scholarship", "pmjay", "hotel booking",
                "metro card", "fastag", "vaccination",
                "blood sugar", "spo2", "cholesterol",
                "ultrasound", "ct scan", "netbanking",
                "insurance premium", "gst", "udyam",
                "wife name", "husband name", "signal number",
                "apple id", "google account", "native place",
                "resignation", "form 16", "puc", "meter number",
                "wallet balance", "loyalty", "tuition fee",
                "frequent flyer")
    scored = []
    for index, e in enumerate(_elements(obs)):
        if _etype(e) not in ("email", "text", "tel", "") or \
                _erole(e) not in ("input", "textbox", "") or \
                not _field_usable(e):
            continue
        label = _normalise_page_text(_elabel(e))
        identity = _field_identity(e)
        if any(word in identity for word in excluded) or \
                re.search(r"\b(?:pin|mpin|pan)\b", identity):
            continue
        # A qualified autocomplete names another field
        # (one-time-code/new-password/cc-name/current-
        # password): the vault username never goes there.
        # tel is the phone-login identifier only when the
        # label itself says phone/mobile.
        _ac = _autocomplete_field(e)
        if _ac not in ("", "off", "on", "username",
                       "email") and not (
                _ac == "tel" and any(
                    w in label for w in ("phone", "mobile"))):
            continue
        score = None
        for rank, words in enumerate((
                ("username", "user name", "login id",
                 "account id", "customer id"),
                ("email", "e-mail"),
                ("phone", "mobile"),
                ("login", "account"))):
            if any(w in label for w in words):
                score = rank
                break
        if score is None and _etype(e) == "email":
            score = 1
        if score is not None:
            scored.append((score, index, e))
    if scored:
        scored.sort(key=lambda item: (item[0], item[1]))
        return scored[0][2]
    pw = _password_field(obs)
    for e in _elements(obs):
        if e is not pw and _etype(e) in ("email", "text") \
                and _erole(e) in ("input", "textbox") \
                and _field_usable(e) and not any(
                    word in _field_identity(e)
                    for word in excluded) and not re.search(
                    r"\b(?:pin|mpin|pan)\b",
                    _field_identity(e)) and \
                _autocomplete_field(e) in (
                    "", "off", "on", "username", "email"):
            return e
    return None


def _clickable(obs: Observation) -> List[Element]:
    return [e for e in _elements(obs)
            if _erole(e) in ("button", "link", "submit", "a")
            or _etype(e) == "submit"]


def _button(obs: Observation, words: Sequence[str]) -> Optional[Element]:
    clickable = _clickable(obs)
    # Exact identity across every word first: a substring hit
    # ("Log in with Google") must not beat an exact label
    # ("Sign in") later in the word list.
    for word in words:
        for e in clickable:
            if _normalise_page_text(_elabel(e)).strip() == word:
                return e
    for word in words:
        for e in clickable:
            if word in _normalise_page_text(_elabel(e)).strip():
                return e
    return None


def _buttons(obs: Observation, words: Sequence[str]) -> List[Element]:
    out = []
    for e in _clickable(obs):
        label = _normalise_page_text(_elabel(e)).strip()
        if any(w in label for w in words) and e not in out:
            out.append(e)
    return out[:50]


def account_choices(obs: Observation) -> List[Element]:
    """Account-chooser entries (labels only; usernames are not secrets)."""
    out = []
    for e in _elements(obs):
        label = _elabel(e).strip()[:500]
        if "@" in label and _erole(e) in (
                "button", "link", "a", "li", "div", "option", ""):
            if label.lower() not in ("use another account",):
                out.append(e)
    seen, uniq = set(), []
    for e in out:
        if _elabel(e) not in seen:
            seen.add(_elabel(e))
            uniq.append(e)
    return uniq[:50]


def visible_emails(obs: Observation) -> List[str]:
    # Raw text, no confusable fold: a homograph email rendering
    # as the expected account is not that account.
    title = obs.title if isinstance(getattr(obs, "title", None),
                                     str) else ""
    text = obs.text if isinstance(getattr(obs, "text", None),
                                   str) else ""
    raw = unicodedata.normalize(
        "NFKC", " \n ".join(
            [title[:2000], text[:50000]]
            + [_elabel(e)[:500] for e in _elements(obs)]))
    raw = "".join(c for c in raw
                  if unicodedata.category(c) != "Cf")
    seen, out = set(), []
    for email in _EMAIL_RE.findall(raw):
        email = email.lower()[:320]
        if email not in seen:
            seen.add(email)
            out.append(email)
            if len(out) >= 50:
                break
    return out


def identity_matches(obs: Observation, expected: str) -> Optional[bool]:
    """True: expected account visibly present. False: a different
    account is visible. None: no identity visible on the page."""
    if not isinstance(expected, str) or not expected.strip() \
            or len(expected) > 500:
        return None
    exp = expected.strip().lower()
    emails = visible_emails(obs)
    # Absence past a cap is unknown, not a different account:
    # only a complete observation can prove wrong-account.
    raw_elements = getattr(obs, "elements", ())
    incomplete = getattr(obs, "truncated", False) is not False \
        or (isinstance(raw_elements, (list, tuple))
            and len(raw_elements) > 1000) \
        or (isinstance(getattr(obs, "text", None), str)
            and len(obs.text) >= 20000) \
        or len(emails) >= 50
    if "@" in exp:
        if exp in emails:
            return True
        return None if incomplete or not emails else False
    # Raw text, no confusable/leet fold (same rule as
    # visible_emails): a homograph username rendering as the
    # expected account is not that account.
    title = obs.title if isinstance(getattr(obs, "title", None),
                                     str) else ""
    body = obs.text if isinstance(getattr(obs, "text", None),
                                  str) else ""
    raw = unicodedata.normalize(
        "NFKC", " \n ".join(
            [title[:2000], body[:50000]]
            + [_elabel(e)[:500] for e in _elements(obs)]))
    raw = "".join(c for c in raw
                  if unicodedata.category(c) != "Cf").lower()
    exp = unicodedata.normalize("NFKC", exp)
    if re.search(rf"(?<![A-Za-z0-9._%+-]){re.escape(exp)}"
                 rf"(?![A-Za-z0-9._%+-])", raw):
        return True
    return None if incomplete or not emails else False


def _exact_account_element(elements: Sequence[Element],
                           expected: str) -> Optional[Element]:
    """Element whose label names exactly this account (full email or
    exact token), never a substring of another account."""
    if not isinstance(expected, str) or not expected.strip():
        return None
    exp = expected.strip().lower()[:500]
    matches = []
    if not isinstance(elements, (list, tuple)) \
            or len(elements) > 1000:
        # A duplicate past the scan cap would make a guessed
        # pick look unique: overflow is unknown, never a pick.
        return None
    for e in elements:
        label = _elabel(e).strip().lower()
        emails = [m.lower() for m in _EMAIL_RE.findall(label)]
        if "@" in exp:
            if exp in emails:
                matches.append(e)
        elif label == exp or re.search(
                rf"(?<![A-Za-z0-9._%+-]){re.escape(exp)}"
                rf"(?![A-Za-z0-9._%+-])", label):
            matches.append(e)
    return matches[0] if len(matches) == 1 else None


def _captcha_evidence(obs: Observation, text: str) -> str:
    """'strong' | 'bare' | '' captcha evidence on the page.

    Strong = interactive robot/captcha element, challenge
    phrase, or challenge URL segment (shared with the
    verification-wall detector so the two never drift).
    Bare = a captcha word mentioned somewhere (footer badge
    sentences stripped first)."""
    from friday.capabilities.verification_wall import (
        _url_is_wall)
    normalized = text.replace("\u2019", "'")
    # Challenge phrases, mirroring verification_wall but
    # without its "enter the verification code" alternative:
    # in sign-in that is 2FA, not captcha.
    if re.search(
            r"verify (that )?you('re| are) (a )?human"
            r"|prove you('re| are) (a )?human"
            r"|are you a robot|are you human"
            r"|i'?m not a robot|i am not a robot"
            r"|confirm you('re| are) not a bot"
            r"|(complete|solve|finish|pass|enter|type) the "
            r"(captcha|recaptcha|hcaptcha|security check)"
            r"|captcha verification"
            r"|security check (is )?required"
            r"|checking your browser|unusual traffic"
            r"|automated queries"
            r"|please verify (your identity|you are human)"
            r"|(prove|verify|confirm) you('re| are) not a (robot|bot)"
            r"|human verification( required)?"
            r"|press and hold[^.]{0,60}(human|robot|verify|confirm)"
            r"|select all (images|squares|photos)"
            r"|enter the characters (shown|in the image)"
            r"|type the (code|characters) (in|from) the image"
            r"|(turnstile|hcaptcha|recaptcha) (verification|challenge)"
            r"|checking if the site connection is secure"
            r"|verify you are not a (robot|bot)",
            normalized):
        return "strong"
    url = getattr(obs, "url", "")
    if isinstance(url, str) and url and _url_is_wall(url[:4096]):
        return "strong"
    for e in _elements(obs):
        label = _normalise_page_text(
            _elabel(e)).replace("\u2019", "'")
        if _ROBOT_LABEL_RE.search(label):
            return "strong"
        role = _erole(e)
        etype = _etype(e)
        if _CAPTCHA_ELEMENT_RE.search(label) and (
                role in ("checkbox", "input", "textbox",
                         "button", "submit")
                or etype in ("checkbox", "text", "submit")):
            return "strong"
        if etype == "checkbox" and re.search(r"\brobot\b", label):
            return "strong"
    stripped = _CAPTCHA_BADGE_RE.sub(" ", normalized)
    if _has(stripped, CAPTCHA_MARKERS):
        return "bare"
    return ""


def detect_state(obs: Observation,
                 spec: Optional[ServiceSpec] = None) -> str:
    state = _detect_state(obs, spec)
    if state in ("form", "google_oneclick", "account_chooser"):
        # Actionable states are absence inferences too (no
        # challenge past the truncation point): a truncated or
        # overflowed observation never proves a page is safe to
        # click/type on. Human-lane and wrong-password
        # detections stand.
        raw_elements = getattr(obs, "elements", ())
        overflow = (isinstance(raw_elements, (list, tuple))
                    and len(raw_elements) > 1000) or (
            isinstance(getattr(obs, "text", None), str)
            # Observation caps text at 20000 without flagging
            # truncation: at-cap text is truncation-unknown.
            and len(obs.text) >= 20000) or (
            isinstance(getattr(obs, "title", None), str)
            and len(obs.title) > 2000)
        if getattr(obs, "truncated", False) is not False or overflow:
            return "unknown"
    return state


def _detect_state(obs: Observation,
                  spec: Optional[ServiceSpec] = None) -> str:
    """signed_in | form | google_oneclick | account_chooser |
    two_factor | captcha | passkey | wrong_password |
    session_expired | logged_out | unknown"""
    text = _text(obs)
    pw = _password_field(obs)
    markers = spec.signed_in_markers if spec else ()
    if not isinstance(markers, (list, tuple)):
        markers = ()
    markers = tuple(m for m in markers[:20] if isinstance(m, str) and m)
    # Signed-in is an absence inference: an observation that is
    # truncated, or whose truncation state is unknown, or that
    # overflowed the element/text caps (a password field or
    # challenge may sit past them) never proves signed-in.
    _raw_elements = getattr(obs, "elements", ())
    _overflow = (isinstance(_raw_elements, (list, tuple))
                 and len(_raw_elements) > 1000) or (
        isinstance(getattr(obs, "text", None), str)
        and len(obs.text) >= 20000) or (
        isinstance(getattr(obs, "title", None), str)
        and len(obs.title) > 2000)
    truncated_unknown = getattr(obs, "truncated", False) is not False \
        or _overflow
    sign_out = _button(obs, ("sign out", "log out", "logout"))
    strong_signed_in = pw is None and sign_out is not None and \
        markers and sum(1 for m in markers if m in text) >= 2
    # Interactive captcha / challenge phrase beats everything,
    # even a strongly signed-in page (overlay challenge).  A
    # bare mention (footer badge, help text, "Robotics" label,
    # settings "security check") does not: it only counts when
    # corroborated -- password field present with no signed-in
    # evidence, title-shaped interstitial, or no other
    # recognisable state on a near-empty page
    # (widget-only, fail-safe pause; prose discussing
    # captchas is content, not a challenge).
    captcha = _captcha_evidence(obs, text)
    # Spaced/dotted spellings ("c a p t c h a", "p.a.s.s.k.e.y")
    # render as the marker: scan a compacted copy for the
    # human-lane words too.
    compact = re.sub(r"[^a-z0-9]", "",
                     _CAPTCHA_BADGE_RE.sub(" ", text))
    if not captcha and "captcha" in compact:
        captcha = "bare"
    signed_in_evidence = pw is None and (
        sign_out is not None
        or (markers and sum(1 for m in markers if m in text) >= 2))
    if captcha == "strong":
        return "captcha"
    if captcha == "bare" and not signed_in_evidence and (
            pw is not None
            or _has((obs.title if isinstance(
                getattr(obs, "title", None), str) else "").lower(),
                CAPTCHA_MARKERS)
            or (len(text.split()) <= 6
                and not (_has(text, TWO_FACTOR_MARKERS)
                    or _has(text, WRONG_PASSWORD_MARKERS)
                    or _has(text, PASSKEY_MARKERS)
                    or _has(text, CHOOSER_MARKERS)
                    or _button(obs, GOOGLE_BUTTON_MARKERS)
                    is not None))):
        return "captcha"
    two_factor = _has(text, TWO_FACTOR_MARKERS) or \
        re.search(r"\b(otp|totp|2fa|mfa)\b", text) is not None \
        or any(m in compact for m in (
            "verificationcode", "authenticator", "securitycode",
            "onetimecode", "twofactor", "twofactorauthentication"))
    if two_factor and not strong_signed_in:
        # Even with a password field present: never inject into 2FA.
        return "two_factor"
    if _has(text, WRONG_PASSWORD_MARKERS):
        return "wrong_password"
    # Passkey/biometric outranks chooser, one-click and form: a
    # passkey page that also shows a Google button or a password
    # field is still a human-lane challenge. Never click one-click
    # or inject a password on a passkey page. A strongly signed-in
    # page merely mentioning passkeys in settings/footer is exempt.
    if (_has(text, PASSKEY_MARKERS) or any(
            m in compact for m in (
                "passkey", "fingerprint", "biometric",
                "securitykey", "webauthn"))) \
            and not strong_signed_in:
        return "passkey"
    if _has(text, CHOOSER_MARKERS) and len(account_choices(obs)) >= 1:
        return "account_chooser"
    google_btn = _button(obs, GOOGLE_BUTTON_MARKERS)
    if google_btn is not None and pw is None:
        return "google_oneclick"
    if _has(text, EXPIRED_MARKERS):
        return "session_expired" if pw is not None or \
            _username_field(obs) is not None else "logged_out"
    if pw is not None:
        return "form"
    if strong_signed_in or sign_out is not None:
        # Signed-in is an absence inference (no password field):
        # a truncated observation may have dropped it, so it
        # never proves signed-in.
        return "unknown" if truncated_unknown else "signed_in"
    if markers and sum(1 for m in markers if m in text) >= 2:
        return "unknown" if truncated_unknown else "signed_in"
    if _username_field(obs) is not None and \
            _button(obs, SIGNED_OUT_MARKERS) is not None:
        return "form"  # username-first step (Google style)
    if _has(text, SIGNED_OUT_MARKERS):
        return "logged_out"
    return "unknown"


def plan_sign_in(service: str, state: str = "unknown",
                 profile_label: str = "") -> List[str]:
    """Human-readable plan; the executor follows the same order.
    The service name is sanitised so chat-supplied secrets in the
    service slot are never echoed."""
    name = clean_service_name(service) or "that service"
    where = _redact(
        " ".join(profile_label.split())[:5000])[:200] \
        if isinstance(profile_label, str) and profile_label.strip() \
        else "the real Chrome profile"
    base = [f"open {name} in {where} (background lane "
            "when busy)",
            "check whether the existing session is already signed in "
            "as the requested account"]
    if state == "signed_in":
        return base + ["already signed in: do nothing, touch no password"]
    if state == "google_oneclick":
        return base + ["click the Google one-click button for the "
                       "exact requested account",
                       "verify signed-in identity; no password used"]
    if state == "account_chooser":
        return base + ["pick the exact requested account in the chooser",
                       "verify signed-in identity; no password used"]
    if state in ("captcha", "two_factor", "passkey"):
        return base + [f"{state} challenge: pause for the human, "
                       "flag on WhatsApp, never bypass"]
    return base + [
        "prefer Google one-click / account chooser if offered",
        "otherwise verify the origin, then fill username and let the "
        "broker inject the password into the field",
        "submit once; any failure stops (no retry, lockout backoff)",
        "CAPTCHA/2FA/passkey pauses for the human (WhatsApp flag)",
        "verify signed-in identity before reporting success"]


@dataclass
class SignInResult:
    service: str
    status: str   # signed_in|already_signed_in|human_lane|wrong_password|
    # wrong_account|needs_credential|needs_approval|needs_choice|
    # refused|phishing|locked|logged_out|unknown|toggle_off|killed
    detail: str = field(default="", repr=False)
    steps: List[Dict[str, Any]] = field(
        default_factory=list, repr=False)
    human_needed: bool = False
    whatsapp_flag: bool = False
    attempts: int = 0
    lane: str = "foreground"
    accounts: List[str] = field(default_factory=list, repr=False)
    elapsed_s: float = 0.0

    def to_dict(self) -> dict:
        attempts = self.attempts if isinstance(self.attempts, int) \
            and not isinstance(self.attempts, bool) else 0
        elapsed = self.elapsed_s if isinstance(
            self.elapsed_s, (int, float)) and not isinstance(
            self.elapsed_s, bool) and 0 <= self.elapsed_s <= 86400 \
            and (not isinstance(self.elapsed_s, float)
                 or math.isfinite(self.elapsed_s)) else 0.0
        steps = self.steps if isinstance(self.steps, list) else []
        accounts = self.accounts if isinstance(
            self.accounts, list) else []
        _statuses = (
            "signed_in", "already_signed_in", "human_lane",
            "wrong_password", "wrong_account", "needs_credential",
            "needs_approval", "needs_choice", "refused",
            "phishing", "locked", "logged_out", "unknown",
            "toggle_off", "killed")
        _status = self.status if self.status in _statuses \
            else "unknown"
        _detail_low = self.detail.strip().lower() \
            if isinstance(self.detail, str) else ""
        if _status in ("signed_in", "already_signed_in") and (
                self.human_needed is not False
                or self.whatsapp_flag is not False
                or self.lane in ("human", "refused")
                or _detail_low.startswith((
                    "failed", "failure", "error", "refused",
                    "wrong", "could not", "paused", "captcha",
                    "two-factor", "two factor", "passkey",
                    "human lane", "not signed in",
                    "login unsuccessful", "account mismatch",
                    "session expired", "verification code",
                    "verification required", "otp", "2fa",
                    "different account", "locked", "toggle off",
                    "needs approval", "needs credential",
                    "phishing", "unsuccessful", "not verified",
                    "identity mismatch"))):
            # Explicit failure/human-lane beside a success
            # spelling is a contradiction, never success.
            _status = "unknown"
        return {
            "service": _redact(self.service[:5000])[:200]
            if isinstance(self.service, str) else "unknown",
            # An unknown status is unknown, never a success
            # spelling a caller might pattern-match loosely.
            "status": _status,
            "detail": _redact(self.detail[:5000])[:1000]
            if isinstance(self.detail, str) else "",
            "steps": [
                {_redact(k[:80]): (_redact(v[:1000])[:300]
                          if isinstance(v, str)
                          else v if v is None or isinstance(v, bool)
                          or (isinstance(v, int)
                              and abs(v) <= 10 ** 12)
                          else "[withheld]")
                 for k, v in list(step.items())[:20]
                 if isinstance(k, str)}
                if isinstance(step, dict) else {}
                for step in steps[:50]],
            "human_needed": self.human_needed is True,
            "whatsapp_flag": self.whatsapp_flag is True,
            "attempts": max(0, min(attempts, 100)),
            "lane": self.lane if self.lane in (
                "foreground", "background", "human", "refused",
                "unknown")
            else "unknown",
            "accounts": [_redact(a[:320]) for a in accounts[:50]
                         if isinstance(a, str)],
            "truncated": len(steps) > 50 or len(accounts) > 50
            or any(isinstance(st, dict) and len(st) > 20
                   for st in steps[:50])
            or (isinstance(self.service, str)
                and len(self.service) > 200)
            or (isinstance(self.detail, str)
                and len(self.detail) > 1000)
            or any(isinstance(a, str) and len(a) > 320
                   for a in accounts[:50])
            or any(isinstance(st, dict) and any(
                isinstance(v, str) and len(v) > 300
                for v in st.values()) for st in steps[:50]),
            "elapsed_s": round(float(elapsed), 3)}


class SignInExecutor:
    """Drives a Surface (real Chrome via CDP on the PC; fixture browser
    in VM tests). ``extra_allowed_hosts`` exists only so tests can point
    a service at a local fixture origin; production passes none."""

    def __init__(self, surface: Any, broker: CredentialBroker,
                 profile: Profile, *, kill: Any = None,
                 extra_allowed_hosts: Sequence[str] = (),
                 settle_seconds: float = 0.35) -> None:
        self.surface = surface
        self.broker = broker
        self.profile = profile
        self.kill = kill
        self.extra_allowed = tuple(
            h.strip().lower().rstrip(".")
            for h in list(extra_allowed_hosts)[:50]
            if isinstance(h, str) and h.strip()
            and len(h) <= 253
            and not any(c in h for c in " /\\@#?[]:")
            and all(ord(c) >= 33 and ord(c) != 127 for c in h)) \
            if isinstance(extra_allowed_hosts, (list, tuple)) else ()
        # Settle budget: now the deadline for polling the
        # post-action page state (audit signin14), not a fixed
        # sleep.  Worst case per action is unchanged.
        if isinstance(settle_seconds, bool) or not isinstance(
                settle_seconds, (int, float)) or settle_seconds < 0 or (
                    isinstance(settle_seconds, float)
                    and not math.isfinite(settle_seconds)):
            settle_seconds = 0.35
        # Clamp by comparison first: float(huge) would overflow.
        self.settle = 30.0 if settle_seconds > 30 else float(
            settle_seconds)
        self.last_lane_error: str = ""

    # -- helpers ---------------------------------------------------------
    def _settle_poll(self, predicate) -> Observation:
        """Poll observe() until ``predicate(obs)`` or the settle
        deadline, replacing sleep-then-recheck-once (audit
        signin14: all 11 former fixed settle sleeps were
        settle-then-assume, none legit pacing).

        Check-first: an already-transitioned page costs no sleep.
        Timeout returns the last observation so the caller's
        existing classification decides honestly (unknown /
        not-yet / human-lane / wrong-password); a timeout never
        fabricates signed-in or cleared.  Where the legitimate
        result can look identical to the pre-action page (e.g.
        re-opening the service redirects back to the same account
        chooser), the predicate stays unmet and the full settle
        elapses before that page is classified -- the old timing,
        so an in-flight navigation's stale chooser is not clicked
        sooner than before.

        A transient observe() failure mid-navigation is not-met,
        not success; if no observation ever succeeds the last
        error re-raises, as the old unguarded observe() did.
        Predicate errors propagate.  ``sleep=time.sleep`` keeps
        the module-level monkeypatch injection point.
        """
        from friday.polling import poll_until
        last_exc: Optional[BaseException] = None
        last_obs: Optional[Observation] = None

        def check():
            nonlocal last_exc, last_obs
            try:
                obs = self.surface.observe()
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                return False, last_obs
            last_obs = obs
            return predicate(obs) is True, obs

        timeout = self.settle if isinstance(self.settle, float) \
            and math.isfinite(self.settle) else 0.35
        outcome = poll_until(
            check, timeout_s=timeout,
            interval_s=min(0.05, timeout) if timeout > 0 else 0.05,
            sleep=time.sleep)
        if outcome.value is None:
            if last_exc is not None:
                raise last_exc
            raise RuntimeError("sign-in observe produced no page")
        return outcome.value

    @staticmethod
    def _transitioned(before, spec):
        """Met when a classifiable page differs from ``before``
        by state or URL (open/navigation sites).  Same state at
        the same URL -- stale page or redirect back to an
        identical chooser -- is not met, so the full settle
        elapses first.  Unknown (loading/blank) is never met."""
        before_state = detect_state(before, spec) \
            if before is not None else None
        before_url = (before.url or "") if before is not None else None

        def predicate(obs) -> bool:
            state = detect_state(obs, spec)
            if state == "unknown":
                return False
            if before is None:
                return True
            return state != before_state or \
                (obs.url or "") != before_url

        return predicate

    @staticmethod
    def _state_changed(before, spec):
        """Met when the classifiable state differs from before
        the click (chooser/one-click/open-login sites): the
        stale pre-click page can never satisfy this, so it is
        not re-clicked or misread as the outcome."""
        before_state = detect_state(before, spec)

        def predicate(obs) -> bool:
            state = detect_state(obs, spec)
            return state != "unknown" and state != before_state

        return predicate

    def _lane(self, background: bool) -> str:
        if background is not True:
            return "foreground"
        try:
            from friday.human.lanes import LaneRouter
            decision = LaneRouter().route("cdp_input", app="chrome")
            lane = getattr(decision, "lane", None)
            return lane[:80] if isinstance(lane, str) and lane \
                else "unknown"
        except Exception as exc:  # noqa: BLE001
            self.last_lane_error = exc_note(exc)
            logger.warning("signin lane routing failed: %s",
                           self.last_lane_error)
            return "unknown"

    def _allowed_hosts(self, spec: Optional[ServiceSpec],
                       handle: Any) -> List[str]:
        hosts = list(spec.hosts) if spec else []
        hosts += list(self.extra_allowed)
        origin = getattr(handle, "origin", None)
        if isinstance(origin, str) and origin:
            hosts += origin_hosts(origin)
        return [h.lower().rstrip(".")
                for h in dict.fromkeys(hosts)
                if isinstance(h, str) and h.strip()][:50]

    def _url_allowed(self, url: str, spec, handle,
                     allow_sso: bool = True) -> bool:
        """https (loopback/extra fixture hosts excepted) on an allowed
        host, a bound-origin host, or a vetted SSO host. Punycode and
        http downgrades are never allowed."""
        if not isinstance(url, str) or len(url) > 4096:
            return False
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower().rstrip(".")
        if not host or _is_punycode(host) or not host.isascii():
            return False
        if parsed.username or parsed.password:
            return False
        loopback = host in ("localhost", "127.0.0.1", "::1") or \
            host in self.extra_allowed
        if parsed.scheme.lower() == "http" and not loopback:
            return False
        if parsed.scheme.lower() not in ("https", "http"):
            return False
        try:
            port = parsed.port
        except ValueError:
            return False
        if port not in (None, 443) and not loopback:
            return False
        allowed = self._allowed_hosts(spec, handle)
        if any(host in (h, "www." + h) for h in allowed):
            # Bound-origin port/scheme still enforced by broker
            # preflight before anything is typed.
            return True
        if allow_sso is True and host in SSO_HOSTS:
            return True
        return False

    def _candidates(self, spec, service: str, username: str) -> list:
        candidates = []
        handles = self.broker.handles()
        if not isinstance(handles, (list, tuple)):
            return []
        overflow = len(handles) > 200
        for handle in list(handles)[:200]:
            if getattr(handle, "kind", None) != "password":
                continue
            handle_user = getattr(handle, "username", None)
            if username and (not isinstance(handle_user, str)
                             or handle_user.lower()
                             != username.lower()):
                continue
            handle_service = getattr(handle, "service", None)
            handle_origin = getattr(handle, "origin", None)
            if spec and (handle_service == spec.id or
                         handle_service in spec.aliases):
                candidates.append(handle)
            elif handle_service == service:
                candidates.append(handle)
            elif spec and isinstance(handle_origin, str) \
                    and handle_origin and any(
                        origin_matches(f"https://{h}", handle_origin)
                        or h in origin_hosts(handle_origin)
                        for h in spec.hosts):
                candidates.append(handle)
        if overflow and candidates:
            # A second matching login may sit past the cap:
            # uniqueness is unproven, so force needs_choice
            # instead of silently picking the first.
            candidates.append(candidates[0])
        return candidates

    def _gate(self, spec: Optional[ServiceSpec], approved: bool,
              result: SignInResult) -> bool:
        toggle = spec.toggle if spec else "browser"
        # Canonical: only exactly False is "not tripped";
        # corrupt kill flag fails closed (unwired clear).
        from friday.kill_control import kill_value_blocked
        if kill_value_blocked(self.kill):
            result.status = "killed"
            result.detail = "kill switch is tripped"
            return False
        try:
            level = self.profile.level(toggle)
        except Exception as exc:  # noqa: BLE001
            result.status = "refused"
            result.detail = ("autonomy level unreadable: "
                             + exc_note(exc))
            result.human_needed = True
            return False
        if not isinstance(level, AutonomyLevel):
            result.status = "refused"
            result.detail = "autonomy level corrupt; refusing"
            result.human_needed = True
            return False
        if level == AutonomyLevel.OFF:
            result.status = "toggle_off"
            result.detail = (f"{toggle} toggle is off; turn it on in "
                             "JARVIS settings to allow sign-in")
            return False
        if level == AutonomyLevel.ASK and approved is not True:
            result.status = "needs_approval"
            result.detail = (f"{toggle} is set to ask first; approve "
                             "this sign-in once (or set it to notify/free)")
            result.human_needed = True
            return False
        return True

    @staticmethod
    def _safe_target(url: str) -> str:
        parsed = urlparse(url or "")
        if parsed.scheme and parsed.hostname:
            host = parsed.hostname
            try:
                port = parsed.port
            except ValueError:
                port = None
            shown = f"[{host}]" if ":" in host else host
            if port:
                shown = f"{shown}:{port}"
            # Userinfo/query never ride into steps/logs; the
            # path is redacted (token-shaped segments).
            return (f"{parsed.scheme}://{shown}"
                    f"{_redact(parsed.path[:500])}")
        return _redact((parsed.path or "")[:500])

    def _validate_start_url(self, url: str, spec, handle,
                            result: SignInResult,
                            *, allow_sso: bool = True) -> bool:
        """A caller-supplied start_url is checked BEFORE it is
        opened in the real profile: navigating to a lookalike and
        only then refusing still lands the user on the phishing
        page. Known services / bound handles may only start on
        their real origins (or a vetted SSO host); a generic site
        may start anywhere https that is not a lookalike."""
        if not url:
            return True
        if not isinstance(url, str) or len(url) > 4096:
            result.status = "refused"
            result.human_needed = True
            result.detail = "refusing malformed start URL"
            return False
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower().rstrip(".")
        loopback = host in ("localhost", "127.0.0.1", "::1") or \
            host in self.extra_allowed
        bad = (not host or _is_punycode(host) or not host.isascii()
               or parsed.username or parsed.password
               or parsed.scheme.lower() not in ("https", "http")
               or (parsed.scheme.lower() == "http"
                   and not loopback))
        if not bad:
            try:
                port = parsed.port
            except ValueError:
                bad = True
            else:
                bad = port not in (None, 443) and not loopback
        if not bad and self._url_allowed(url, spec, handle,
                                         allow_sso=allow_sso):
            return True
        if not bad and spec is None and handle is None and \
                not is_phishing_host(host, []):
            return True   # generic https site, no credential bound yet
        allowed = self._allowed_hosts(spec, handle)
        result.status = "phishing" if is_phishing_host(
            host, allowed) else "refused"
        result.human_needed = True
        result.whatsapp_flag = True
        result.detail = (f"refusing to open {host or 'that URL'} for "
                         f"{result.service} sign-in: not a real "
                         f"{result.service} origin "
                         f"({', '.join(allowed) or 'none bound'}); "
                         "nothing was opened, clicked or typed")
        result.steps.append({"action": "refuse_origin", "host": host})
        return False

    def _oauth_flow_check(self, obs, spec, handle, *,
                          initiated: bool, target: str) -> str:
        """Relying-party identity for chooser/one-click clicks.

        Returns "" (may click), "reinitiate" (plain SSO sign-in page
        JARVIS did not open: navigate to the service start first so
        the chooser that follows is JARVIS's own flow), or a refusal
        reason. Verifying the exact account is not enough: on a
        vetted SSO host an OAuth flow JARVIS did not initiate may
        belong to a different relying party (consent-phishing
        shape), so its client/redirect must match the requested
        service or the click is refused."""
        from urllib.parse import parse_qs
        obs_url = obs.url if isinstance(
            getattr(obs, "url", None), str) else ""
        parsed = urlparse(obs_url)
        host = (parsed.hostname or "").lower().rstrip(".")
        allowed = self._allowed_hosts(spec, handle)
        on_service_host = any(
            host == h or host.endswith("." + h) for h in allowed)
        if host not in SSO_HOSTS and on_service_host:
            return ""          # the service's own page/button
        if host not in SSO_HOSTS and host in self.extra_allowed:
            return ""          # local fixture origin (tests only)
        params = {k.lower(): v for k, v in
                  parse_qs(parsed.query).items()}
        oauth_keys = ("client_id", "redirect_uri", "continue",
                      "response_type", "scope", "service")
        present = [k for k in oauth_keys if params.get(k)]
        expected = list(allowed)
        target_host = host_of(target)
        if target_host:
            expected.append(target_host)
        for key in ("redirect_uri", "continue"):
            for value in params.get(key, []):
                rhost = host_of(value)
                if not rhost:
                    continue
                if not any(rhost == h or rhost.endswith("." + h)
                           for h in expected):
                    return (f"OAuth {key} points at {rhost}, which "
                            f"is not a {spec.id if spec else 'bound'} "
                            "host; refusing to click an account "
                            "chooser for a different relying party")
        if initiated is True:
            return ""
        if "client_id" in present:
            # Third-party OAuth client JARVIS did not start:
            # never consent-click it, even for the exact account.
            return ("this SSO sign-in flow was not started by "
                    "JARVIS and names an OAuth client "
                    f"({', '.join(present)}); refusing to click "
                    "its account chooser/one-click. Ask JARVIS to "
                    "sign in from the service itself instead.")
        # First-party SSO page (plain sign-in, or continue/service
        # params whose redirect already matched the service):
        # start JARVIS's own flow from the service instead of
        # clicking this page or refusing in a loop.
        return "reinitiate"

    # -- main -------------------------------------------------------------
    def sign_in(self, service: str, *, username: str = "",
                approved: bool = False, background: bool = False,
                start_url: str = "") -> SignInResult:
        started = time.time()
        name, parsed_user, secret_supplied = \
            parse_service_request(service)
        spec = resolve_service(name)
        result = SignInResult(service=spec.id if spec else
                              (name or "unknown"), status="unknown",
                              lane=self._lane(background))
        try:
            if secret_supplied:
                result.status = "refused"
                result.human_needed = True
                result.detail = (
                    "passwords in chat are never accepted or echoed; "
                    "save the login once in JARVIS Settings > "
                    "Credentials, then ask me to sign in")
                return result
            if not isinstance(username, str) \
                    or len(username) > 500 \
                    or any(ord(c) < 0x20 or ord(c) == 0x7F
                           or unicodedata.category(c) == "Cf"
                           for c in username):
                result.status = "refused"
                result.human_needed = True
                result.detail = "refusing malformed username"
                return result
            if not isinstance(start_url, str) \
                    or len(start_url) > 4096:
                result.status = "refused"
                result.human_needed = True
                result.detail = "refusing malformed start URL"
                return result
            return self._sign_in(spec, name, username or parsed_user,
                                 approved, start_url, result)
        except Exception as exc:  # noqa: BLE001
            # After a submit/choose/one-click the failure is
            # landed-unknown and propagates (signin14 frozen
            # semantics: raise, never fake a result a caller
            # might blind-retry from).
            if result.attempts or any(
                    step.get("action") in (
                        "submit", "inject_password",
                        "choose_account", "google_oneclick",
                        "submit_username", "open_login")
                    for step in result.steps
                    if isinstance(step, dict)):
                raise
            # Before any action: report unknown with a redacted
            # typed note instead of crashing the caller.
            result.status = "unknown"
            result.human_needed = True
            result.whatsapp_flag = True
            result.detail = (
                "sign-in stopped on an unexpected failure ("
                + exc_note(exc) + "); outcome unknown, check "
                "Chrome before retrying")
            result.steps.append(
                {"action": "error", "error": exc_note(exc)})
            return result
        finally:
            result.elapsed_s = max(0.0, time.time() - started)

    def _sign_in(self, spec, service, username, approved, start_url,
                 result: SignInResult) -> SignInResult:
        if not self._gate(spec, approved, result):
            return result
        candidates = self._candidates(spec, service, username)
        handle = candidates[0] if len(candidates) == 1 else None
        expected = username or (handle.username if handle else "")
        toggle = spec.toggle if spec else "browser"
        recorded_failure = False

        def record_failure() -> dict:
            nonlocal recorded_failure
            if handle is not None and result.attempts \
                    and not recorded_failure:
                recorded_failure = True
                lock = self.broker.record_auth_result(handle, False)
                seconds = lock.get("locked_seconds") \
                    if isinstance(lock, dict) else None
                if isinstance(seconds, bool) or not isinstance(
                        seconds, (int, float)) or seconds < 0 or (
                            isinstance(seconds, float)
                            and not math.isfinite(seconds)):
                    seconds = 0
                return {"locked_seconds": 86400 if seconds > 86400
                        else int(seconds)}
            return {"locked_seconds": 0}

        try:
            obs = self.surface.observe()
        except Exception as exc:  # noqa: BLE001
            obs = None
            result.steps.append(
                {"action": "observe_failed",
                 "error": exc_note(exc)})
            logger.warning("signin initial observe failed: %s",
                           exc_note(exc))
        on_allowed = obs is not None and self._url_allowed(
            obs.url, spec, handle, allow_sso=False)
        target = start_url or (spec.start_url if spec else
                               (handle.origin.split()[0]
                                if handle and isinstance(
                                    handle.origin, str)
                                and handle.origin.split() else ""))
        # A chooser/one-click may only be clicked in a flow JARVIS
        # itself started (opened the service, or clicked through
        # from its page) -- see _oauth_flow_check.
        initiated = False
        if start_url or not on_allowed:
            if not target:
                result.status = "needs_credential"
                result.detail = (f"no saved login or known site for "
                                 f"{result.service!r}; add it in JARVIS "
                                 "Settings > Credentials (service, "
                                 "username, password, https site origin)")
                result.human_needed = True
                result.whatsapp_flag = True
                return result
            if not self._validate_start_url(
                    target, spec, handle, result):
                # Bound-handle origins are validated too:
                # navigating to a lookalike and only then
                # refusing still lands the user on it.
                return result
            self.surface.open(target)
            initiated = True
            result.steps.append(
                {"action": "open",
                 "target": self._safe_target(target),
                 "lane": result.lane})
            obs = self._settle_poll(self._transitioned(obs, spec))

        for _round in range(8):
            if not self._gate(spec, approved, result):
                return result
            host = host_of(obs.url)
            if host and not self._url_allowed(obs.url, spec, handle):
                allowed = self._allowed_hosts(spec, handle)
                result.status = "phishing" if is_phishing_host(
                    host, allowed) else "refused"
                result.detail = (f"refusing to sign in on {host}: "
                                 "not a real "
                                 f"{result.service} origin "
                                 f"({', '.join(allowed) or 'none bound'}); "
                                 "nothing was clicked or typed")
                result.human_needed = True
                result.whatsapp_flag = True
                result.steps.append({"action": "refuse_origin",
                                     "host": host})
                return result
            state = detect_state(obs, spec)
            result.steps.append({"action": "observe", "state": state,
                                 "url_host": host})
            if state == "signed_in":
                acted = result.attempts or any(
                    step.get("action") in ("choose_account",
                                           "google_oneclick",
                                           "submit_username")
                    for step in result.steps)
                match = identity_matches(obs, expected) \
                    if expected else None
                if expected and match is False:
                    result.status = "wrong_account"
                    result.human_needed = True
                    result.whatsapp_flag = True
                    result.accounts = visible_emails(obs)
                    result.detail = (
                        f"{result.service} is signed in as a "
                        "different account than requested; not "
                        "acting in the wrong account. Sign out or "
                        "tell JARVIS which account to use.")
                    return result
                if expected and match is None and not acted:
                    result.status = "wrong_account"
                    result.human_needed = True
                    result.whatsapp_flag = True
                    result.detail = (
                        f"{result.service} looks signed in but the "
                        "account identity is not visible, so JARVIS "
                        "cannot verify it is the requested account; "
                        "not reporting success blind")
                    return result
                if expected and match is None and acted:
                    # Acted, page looks signed in, but the account
                    # identity is not visible: that is not verified
                    # success (it could be another account entirely).
                    result.status = "unknown"
                    result.human_needed = True
                    result.whatsapp_flag = True
                    result.detail = (
                        f"{result.service} looks signed in after "
                        "acting, but the account identity is not "
                        "visible, so JARVIS cannot verify it is "
                        "the requested account; check Chrome "
                        "before relying on this session")
                    return result
                if acted:
                    if handle is not None:
                        self.broker.record_auth_result(handle, True)
                    result.status = "signed_in"
                    result.detail = f"signed in to {result.service}"
                else:
                    result.status = "already_signed_in"
                    result.detail = (f"existing session already signed "
                                     f"in to {result.service}; no "
                                     "password used")
                return result
            if state in ("captcha", "two_factor", "passkey"):
                lock = record_failure()
                result.status = "human_lane"
                result.human_needed = True
                result.whatsapp_flag = True
                label = {"captcha": "a CAPTCHA",
                         "two_factor": "a 2FA / verification code",
                         "passkey": "a passkey / biometric check"}[state]
                result.detail = (
                    f"{result.service} is asking for {label}; paused "
                    "for you to complete it in Chrome (flagged for "
                    "WhatsApp). JARVIS never bypasses these checks."
                    + (f" Submitted attempt counted toward lockout "
                       f"({int(lock['locked_seconds'])}s) so the same "
                       "password is not resubmitted."
                       if lock["locked_seconds"] else ""))
                return result
            if state == "wrong_password":
                if handle is not None and result.attempts:
                    lock = record_failure()
                    result.detail = (
                        "the site rejected the saved password; stopped "
                        "without retrying (lockout protection, "
                        f"next attempt locked "
                        f"{int(lock['locked_seconds'])}s). Update the "
                        "password in JARVIS Settings > Credentials, "
                        "then ask again.")
                else:
                    result.detail = ("site shows a wrong-password error "
                                     "from an earlier attempt; not "
                                     "retrying automatically")
                result.status = "wrong_password"
                result.human_needed = True
                result.whatsapp_flag = True
                return result
            if state in ("account_chooser", "google_oneclick"):
                verdict = self._oauth_flow_check(
                    obs, spec, handle, initiated=initiated,
                    target=target)
                if verdict == "reinitiate" and target:
                    # Plain SSO page JARVIS did not open: start the
                    # flow from the service itself, then only the
                    # chooser that follows may be clicked.
                    self.surface.open(target)
                    initiated = True
                    result.steps.append(
                        {"action": "open",
                         "target": self._safe_target(target),
                         "lane": result.lane,
                         "reason": "initiate own sign-in flow"})
                    obs = self._settle_poll(
                        self._transitioned(obs, spec))
                    continue
                if verdict:
                    result.status = "refused"
                    result.human_needed = True
                    result.whatsapp_flag = True
                    result.detail = verdict + "; nothing was clicked"
                    result.steps.append(
                        {"action": "refuse_oauth_flow", "host": host})
                    return result
            if state == "account_chooser":
                choices = account_choices(obs)
                result.accounts = [_elabel(c)[:320]
                                   for c in choices]
                pick = None
                if expected:
                    pick = _exact_account_element(choices, expected)
                elif len(choices) == 1:
                    pick = choices[0]
                if pick is None:
                    result.status = "needs_choice"
                    result.human_needed = True
                    result.detail = (
                        "account chooser does not contain an exact "
                        "match for the requested account; tell JARVIS "
                        "which one: " + ", ".join(result.accounts))
                    return result
                result.steps.append({"action": "choose_account"})
                self.surface.click(pick)
                initiated = True
                obs = self._settle_poll(
                    self._state_changed(obs, spec))
                continue
            if state == "google_oneclick":
                if sum(1 for step in result.steps
                       if step.get("action") == "google_oneclick") >= 2:
                    break
                buttons = _buttons(obs, GOOGLE_BUTTON_MARKERS)
                identity_buttons = [b for b in buttons
                                    if _EMAIL_RE.search(b.label)]
                pick = None
                if expected:
                    pick = _exact_account_element(buttons, expected)
                    if pick is None and identity_buttons:
                        result.status = "needs_choice"
                        result.human_needed = True
                        result.accounts = [_elabel(b)[:320]
                                           for b in
                                           identity_buttons]
                        result.detail = (
                            "one-click is offered for a different "
                            "account than requested; not clicking it")
                        return result
                    if pick is None:
                        generic = [b for b in buttons
                                   if b not in identity_buttons]
                        pick = generic[0] if generic else None
                elif len(identity_buttons) > 1:
                    result.status = "needs_choice"
                    result.human_needed = True
                    result.accounts = [_elabel(b)[:320]
                                       for b in identity_buttons]
                    result.detail = ("multiple one-click accounts; "
                                     "tell JARVIS which one")
                    return result
                else:
                    pick = buttons[0] if buttons else None
                if pick is None:
                    break
                result.steps.append({"action": "google_oneclick"})
                self.surface.click(pick)
                initiated = True
                obs = self._settle_poll(
                    self._state_changed(obs, spec))
                continue
            if state in ("form", "session_expired", "logged_out"):
                if state == "logged_out" and \
                        _password_field(obs) is None and \
                        _username_field(obs) is None:
                    if any(s.get("action") == "open_login"
                           for s in result.steps):
                        break
                    btn = _button(obs, SIGNED_OUT_MARKERS)
                    if btn is not None:
                        result.steps.append({"action": "open_login"})
                        self.surface.click(btn)
                        initiated = True
                        obs = self._settle_poll(
                            self._state_changed(obs, spec))
                        continue
                if result.attempts >= 1:
                    record_failure()
                    result.status = "wrong_password"
                    result.human_needed = True
                    result.whatsapp_flag = True
                    result.detail = ("sign-in did not complete and the "
                                     "form came back; stopped without "
                                     "retrying the same password")
                    return result
                if len(candidates) > 1 and handle is None:
                    result.status = "needs_choice"
                    result.human_needed = True
                    result.accounts = [
                        c.username[:320] for c in candidates
                        if isinstance(getattr(c, "username", None),
                                      str)]
                    result.detail = ("multiple saved logins for "
                                     f"{result.service}; tell JARVIS "
                                     "which username")
                    return result
                if handle is None:
                    result.status = "needs_credential"
                    result.human_needed = True
                    result.whatsapp_flag = True
                    hint = spec.username_hint if spec else "username"
                    hosts = ", ".join(spec.hosts) if spec else \
                        "the site's https origin"
                    result.detail = (
                        f"no saved {result.service} login in this "
                        f"profile. Add it once in JARVIS Settings > "
                        f"Credentials: service={result.service}, "
                        f"username=your {hint}, password (write-only, "
                        "stored in Windows Credential Manager), "
                        f"origin hosts: {hosts}")
                    return result
                # Bind / upgrade to the known service host set
                # (Gmail: mail + accounts) before any typing.
                if spec and (not handle.origin or
                             set(origin_hosts(handle.origin))
                             <= set(spec.hosts)):
                    want = " ".join(f"https://{h}" for h in spec.hosts)
                    if handle.origin != want:
                        handle = self.broker.bind_origin(
                            handle, want, vetted_hosts=spec.hosts)
                approved_inject = approved is True or \
                    self.profile.level(toggle) != AutonomyLevel.ASK
                # Preflight BEFORE typing the username anywhere.
                reason = self.broker.preflight(
                    handle, toggle=toggle, approved=approved_inject,
                    origin=obs.url)
                if reason:
                    reason = _redact(reason)[:300] \
                        if isinstance(reason, str) else "refused"
                    result.status = "locked" if reason.startswith(
                        "locked") else "refused"
                    result.detail = f"credential broker refused: {reason}"
                    result.human_needed = True
                    return result
                pw_field = _password_field(obs)
                if pw_field is None and any(
                        s.get("action") == "submit_username"
                        for s in result.steps):
                    # Username-first flow: submit once only. A second
                    # username page means unknown account / error;
                    # do not re-type or click Next again.
                    result.status = "unknown"
                    result.human_needed = True
                    result.whatsapp_flag = True
                    result.detail = (
                        "username step did not lead to a password "
                        "page (unknown account?); stopped instead "
                        "of clicking Next repeatedly")
                    return result
                user_field = _username_field(obs)
                if user_field is not None and \
                        (user_field.value
                         if isinstance(user_field.value, str)
                         else "") != handle.username:
                    self.surface.type_text(user_field, handle.username)
                    result.steps.append({"action": "type_username"})
                if pw_field is None:
                    nxt = _button(obs, ("next", "continue", "log in",
                                        "sign in"))
                    if nxt is None:
                        break
                    self.surface.click(nxt)
                    result.steps.append({"action": "submit_username"})
                    initiated = True
                    obs = self._settle_poll(
                        lambda o: _password_field(o) is not None
                        or detect_state(o, spec) not in (
                            "form", "unknown", "logged_out",
                            "session_expired"))
                    continue
                # Re-observe right before injection (TOCTOU): host and
                # password field must still be what preflight saw.
                fresh_error = ""
                try:
                    fresh = self.surface.observe()
                except Exception as exc:  # noqa: BLE001
                    fresh = None
                    fresh_error = exc_note(exc)
                if fresh is None or host_of(fresh.url) != host or \
                        not self._url_allowed(fresh.url, spec, handle):
                    result.status = "refused"
                    result.human_needed = True
                    result.detail = (
                        "page changed before password injection"
                        + (f" (re-observe failed: {fresh_error})"
                           if fresh_error else "")
                        + "; refusing")
                    return result
                fresh_pw = _password_field(fresh)
                if fresh_pw is None or \
                        detect_state(fresh, spec) in (
                            "captcha", "two_factor", "passkey"):
                    result.status = "unknown"
                    result.human_needed = True
                    result.detail = ("password field vanished or a "
                                     "challenge appeared; paused")
                    return result
                obs, pw_field = fresh, fresh_pw
                if not self._gate(spec, approved, result):
                    return result
                # Count the attempt before injecting: an inject
                # that raises mid-type is landed-unknown and
                # must propagate, never read as retryable.
                result.attempts += 1
                injected = self.broker.inject(
                    handle, toggle=toggle,
                    sink=lambda secret, _field=pw_field:
                        self.surface.type_text(_field, secret),
                    approved=approved_inject, origin=obs.url)
                if injected is not True:
                    result.attempts -= 1  # clean refusal, not typed
                    audit = getattr(self.broker, "audit", None)
                    reason = ""
                    if isinstance(audit, list) and audit:
                        raw_reason = getattr(audit[-1], "reason", "")
                        reason = _redact(raw_reason)[:300] \
                            if isinstance(raw_reason, str) else ""
                    result.status = "refused"
                    result.detail = f"credential broker refused: {reason}"
                    result.human_needed = True
                    return result
                result.steps.append({"action": "inject_password",
                                     "via": "credential broker",
                                     "origin_host": host})
                submit = _button(obs, ("log in", "sign in", "login",
                                       "next", "continue", "submit"))
                if submit is not None:
                    self.surface.click(submit)
                    result.steps.append({"action": "submit"})
                else:
                    self.surface.press_key("Enter")
                    result.steps.append({"action": "submit",
                                         "button": "Enter"})
                obs = self._settle_poll(
                    lambda o: detect_state(o, spec) not in (
                        "form", "unknown", "logged_out",
                        "session_expired"))
                continue
            break  # unknown
        record_failure()
        result.status = "unknown"
        result.human_needed = True
        result.detail = ("could not recognise the sign-in state of "
                         f"{result.service}; paused instead of guessing"
                         + ("; submitted attempt counted toward "
                            "lockout" if result.attempts else ""))
        return result

    def sign_out(self, service: str, *, username: str = "",
                 approved: bool = False,
                 start_url: str = "") -> SignInResult:
        started = time.time()
        name, parsed_user, secret_supplied = \
            parse_service_request(service)
        spec = resolve_service(name)
        result = SignInResult(service=spec.id if spec else
                              (name or "unknown"), status="unknown")
        try:
            if secret_supplied:
                result.status = "refused"
                result.detail = ("passwords in chat are never "
                                 "accepted or echoed")
                return result
            if not self._gate(spec, approved, result):
                return result
            candidates = self._candidates(
                spec, name, username or parsed_user)
            handle = candidates[0] if len(candidates) == 1 else None
            expected = username or parsed_user or \
                (handle.username if handle else "")
            if start_url and not self._validate_start_url(
                    start_url, spec, handle, result,
                    allow_sso=False):
                return result
            if start_url:
                self.surface.open(start_url)
                result.steps.append(
                    {"action": "open",
                     "target": self._safe_target(start_url)})
                obs = self._settle_poll(
                    lambda o: self._url_allowed(
                        o.url, spec, handle, allow_sso=False))
            else:
                obs = self.surface.observe()
            if not self._url_allowed(obs.url, spec, handle,
                                     allow_sso=False):
                # Not on the service: navigate there first (unless the
                # caller pinned a start_url, which we then refuse).
                target = "" if start_url else (
                    spec.start_url if spec else
                    (handle.origin.split()[0]
                     if handle and isinstance(handle.origin, str)
                     and handle.origin.split() else ""))
                if not target:
                    result.status = "phishing" if is_phishing_host(
                        host_of(obs.url),
                        self._allowed_hosts(spec, handle)) \
                        else "refused"
                    result.human_needed = True
                    result.detail = (
                        f"refusing to sign out on {host_of(obs.url)}: "
                        f"not a real {result.service} origin; "
                        "nothing was clicked")
                    return result
                if not self._validate_start_url(
                        target, spec, handle, result,
                        allow_sso=False):
                    return result
                self.surface.open(target)
                result.steps.append(
                    {"action": "open",
                     "target": self._safe_target(target)})
                obs = self._settle_poll(
                    lambda o: self._url_allowed(
                        o.url, spec, handle, allow_sso=False))
                if not self._url_allowed(obs.url, spec, handle,
                                         allow_sso=False):
                    result.status = "refused"
                    result.human_needed = True
                    result.detail = (
                        f"refusing to sign out on {host_of(obs.url)}: "
                        f"not a real {result.service} origin; "
                        "nothing was clicked")
                    return result
            if detect_state(obs, spec) != "signed_in":
                result.status = "logged_out"
                result.detail = f"{result.service} is not signed in"
                return result
            if expected and identity_matches(obs, expected) is not True:
                # Different OR unverifiable identity: never sign
                # out an account that may not be the requested one.
                result.status = "wrong_account"
                result.human_needed = True
                result.accounts = visible_emails(obs)
                result.detail = (f"{result.service} is signed in as "
                                 "a different or unverifiable "
                                 "account; not signing that "
                                 "account out")
                return result
            btn = _button(obs, ("sign out", "log out", "logout"))
            if btn is None:
                menu = _button(obs, ("profile", "account", "menu",
                                     "settings"))
                if menu is not None:
                    self.surface.click(menu)
                    obs = self._settle_poll(
                        lambda o: _button(
                            o, ("sign out", "log out", "logout"))
                        is not None)
                    if not self._url_allowed(obs.url, spec, handle,
                                             allow_sso=False):
                        result.status = "refused"
                        result.human_needed = True
                        result.detail = ("page left the service origin "
                                         "before sign-out; refusing")
                        return result
                    btn = _button(obs, ("sign out", "log out", "logout"))
            if btn is None:
                result.status = "unknown"
                result.human_needed = True
                result.detail = "no sign-out control found; not guessing"
                return result
            result.steps.append({"action": "sign_out"})
            self.surface.click(btn)
            obs = self._settle_poll(
                lambda o: detect_state(o, spec) in (
                    "form", "logged_out", "google_oneclick",
                    "account_chooser"))
            state = detect_state(obs, spec)
            result.steps.append({"action": "observe", "state": state})
            if state in ("form", "logged_out", "google_oneclick",
                         "account_chooser"):
                result.status = "logged_out"
                result.detail = f"signed out of {result.service}"
            else:
                result.status = "unknown"
                result.human_needed = True
                result.detail = ("clicked sign out but the page still "
                                 f"looks like {state}; verify manually")
            return result
        except Exception as exc:  # noqa: BLE001
            if any(step.get("action") == "sign_out"
                   for step in result.steps
                   if isinstance(step, dict)):
                raise  # landed-unknown propagates, never faked
            result.status = "unknown"
            result.human_needed = True
            result.detail = (
                "sign-out stopped on an unexpected failure ("
                + exc_note(exc) + "); outcome unknown, check "
                "Chrome before retrying")
            result.steps.append(
                {"action": "error", "error": exc_note(exc)})
            return result
        finally:
            result.elapsed_s = max(0.0, time.time() - started)
