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

import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlparse

from friday.human.perception import Element, Observation
from friday.profile.credentials import (
    CredentialBroker, origin_hosts, origin_matches)
from friday.profile.model import AutonomyLevel, Profile


@dataclass(frozen=True)
class ServiceSpec:
    id: str
    aliases: tuple
    toggle: str
    start_url: str
    hosts: tuple                 # real hosts a credential may go to
    signed_in_markers: tuple = ()
    username_hint: str = "username"


SERVICES: Dict[str, ServiceSpec] = {
    "gmail": ServiceSpec(
        "gmail", ("gmail", "google mail", "google", "mail"),
        "email", "https://mail.google.com/",
        # No bare google.com: any *.google.com page (Docs form etc.)
        # must not count as a Gmail origin.
        ("mail.google.com", "accounts.google.com"),
        ("compose", "inbox", "search mail"), "Google email address"),
    "instagram": ServiceSpec(
        "instagram", ("instagram", "insta", "ig"),
        "messaging", "https://www.instagram.com/",
        ("instagram.com",),
        ("home", "search", "explore", "messages", "profile"),
        "Instagram username"),
    "whatsapp": ServiceSpec(
        "whatsapp", ("whatsapp", "whatsapp web"),
        "messaging", "https://web.whatsapp.com/",
        ("web.whatsapp.com",), ("chats", "search or start new chat"),
        "phone number (QR/passkey on phone)"),
    "chatgpt": ServiceSpec(
        "chatgpt", ("chatgpt", "openai"),
        "browser", "https://chatgpt.com/",
        ("chatgpt.com", "auth.openai.com"),
        ("new chat", "search chats"), "email address"),
    "github": ServiceSpec(
        "github", ("github",),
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
                 "api key", "api_key", "token is", "otp is")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def resolve_service(name: str) -> Optional[ServiceSpec]:
    key = " ".join((name or "").strip().lower().split())
    if key in SERVICES:
        return SERVICES[key]
    for spec in SERVICES.values():
        if key in spec.aliases:
            return spec
    return None


def parse_service_request(text: str) -> Tuple[str, str, bool]:
    """(service, username, secret_supplied) from a raw service slot.

    Chat text like "gmail with password X" must never be echoed: the
    secret flag tells the caller to refuse, and only the recognised
    service id (or a short sanitised generic name) survives.
    "instagram as bob" yields the username slot."""
    raw = " ".join((text or "").strip().split())
    low = raw.lower()
    secret = any(w in low for w in _SECRET_WORDS)
    spec = resolve_service(raw)
    if spec:
        return spec.id, "", secret
    username = ""
    m = re.match(r"^(.+?)\s+as\s+(\S+)$", raw, re.IGNORECASE)
    if m and not secret:
        username = m.group(2).strip(".,")
        raw, low = m.group(1).strip(), m.group(1).strip().lower()
        spec = resolve_service(raw)
        if spec:
            return spec.id, username, secret
    # Known alias as a whole word inside longer text.
    for spec in sorted(SERVICES.values(),
                       key=lambda s: -max(len(a) for a in s.aliases)):
        for alias in sorted(spec.aliases, key=len, reverse=True):
            if re.search(rf"\b{re.escape(alias)}\b", low):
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
    return (urlparse(url or "").hostname or "").lower()


def _is_punycode(host: str) -> bool:
    return any(label.startswith("xn--") for label in host.split("."))


def is_phishing_host(host: str, allowed_hosts: Sequence[str]) -> bool:
    """A host that impersonates a known service but is not one of its
    real hosts, including punycode homographs."""
    host = (host or "").lower()
    if not host:
        return False
    if any(host == h or host.endswith("." + h) for h in allowed_hosts):
        return False
    if _is_punycode(host):
        return True
    decoded = host
    try:
        decoded = host.encode("ascii").decode("idna")
    except Exception:
        pass
    return any(word in host or word in decoded
               for word in _LOOKALIKE_WORDS)


# -- page state detection ---------------------------------------------------
CAPTCHA_MARKERS = ("captcha", "i'm not a robot", "im not a robot",
                   "verify you are human", "verify you're human",
                   "recaptcha", "hcaptcha", "security check")
TWO_FACTOR_MARKERS = ("verification code", "two-factor", "two factor",
                      "2-step verification", "authenticator",
                      "enter the code", "enter code", "check your phone",
                      "approve the sign-in", "security code",
                      "one-time code")
WRONG_PASSWORD_MARKERS = ("wrong password", "incorrect password",
                          "password is incorrect", "invalid password",
                          "couldn't sign you in", "could not sign you in",
                          "username or password is incorrect",
                          "incorrect username or password",
                          "login details are incorrect",
                          "sorry, your password was incorrect")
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
                   "scan the qr code", "scan qr code")
SIGNED_OUT_MARKERS = ("log in", "sign in", "log into", "sign into")


def _text(obs: Observation) -> str:
    parts = [obs.title or "", obs.text or ""]
    parts += [e.label for e in obs.elements]
    return " \n ".join(parts).lower()


def _has(text: str, markers: Sequence[str]) -> bool:
    return any(m in text for m in markers)


def _password_field(obs: Observation) -> Optional[Element]:
    for e in obs.elements:
        if e.attrs.get("type") == "password":
            return e
    return None


def _username_field(obs: Observation) -> Optional[Element]:
    for e in obs.elements:
        if e.attrs.get("type") in ("email", "text", "tel", "") and \
                e.role in ("input", "textbox", ""):
            label = e.label.lower()
            if any(w in label for w in ("email", "username", "user name",
                                        "phone", "mobile", "login",
                                        "account")):
                return e
    pw = _password_field(obs)
    for e in obs.elements:
        if e is not pw and e.attrs.get("type") in ("email", "text") \
                and e.role in ("input", "textbox"):
            return e
    return None


def _clickable(obs: Observation) -> List[Element]:
    return [e for e in obs.elements
            if e.role in ("button", "link", "submit", "a")
            or e.attrs.get("type") == "submit"]


def _button(obs: Observation, words: Sequence[str]) -> Optional[Element]:
    clickable = _clickable(obs)
    for word in words:
        for e in clickable:
            if e.label.strip().lower() == word:
                return e
        for e in clickable:
            if word in e.label.strip().lower():
                return e
    return None


def _buttons(obs: Observation, words: Sequence[str]) -> List[Element]:
    out = []
    for e in _clickable(obs):
        label = e.label.strip().lower()
        if any(w in label for w in words) and e not in out:
            out.append(e)
    return out


def account_choices(obs: Observation) -> List[Element]:
    """Account-chooser entries (labels only; usernames are not secrets)."""
    out = []
    for e in obs.elements:
        label = e.label.strip()
        if "@" in label and e.role in ("button", "link", "a", "li",
                                       "div", "option", ""):
            if label.lower() not in ("use another account",):
                out.append(e)
    seen, uniq = set(), []
    for e in out:
        if e.label not in seen:
            seen.add(e.label)
            uniq.append(e)
    return uniq


def visible_emails(obs: Observation) -> List[str]:
    seen, out = set(), []
    for email in _EMAIL_RE.findall(_text(obs)):
        email = email.lower()
        if email not in seen:
            seen.add(email)
            out.append(email)
    return out


def identity_matches(obs: Observation, expected: str) -> Optional[bool]:
    """True: expected account visibly present. False: a different
    account is visible. None: no identity visible on the page."""
    if not expected:
        return None
    exp = expected.strip().lower()
    emails = visible_emails(obs)
    if "@" in exp:
        if exp in emails:
            return True
        return False if emails else None
    text = _text(obs)
    if re.search(rf"(?<![A-Za-z0-9._%+-]){re.escape(exp)}"
                 rf"(?![A-Za-z0-9._%+-])", text):
        return True
    return False if emails else None


def _exact_account_element(elements: Sequence[Element],
                           expected: str) -> Optional[Element]:
    """Element whose label names exactly this account (full email or
    exact token), never a substring of another account."""
    exp = expected.strip().lower()
    matches = []
    for e in elements:
        label = e.label.strip().lower()
        emails = [m.lower() for m in _EMAIL_RE.findall(label)]
        if "@" in exp:
            if exp in emails:
                matches.append(e)
        elif label == exp or re.search(
                rf"(?<![A-Za-z0-9._%+-]){re.escape(exp)}"
                rf"(?![A-Za-z0-9._%+-])", label):
            matches.append(e)
    return matches[0] if len(matches) == 1 else None


def detect_state(obs: Observation,
                 spec: Optional[ServiceSpec] = None) -> str:
    """signed_in | form | google_oneclick | account_chooser |
    two_factor | captcha | passkey | wrong_password |
    session_expired | logged_out | unknown"""
    text = _text(obs)
    pw = _password_field(obs)
    markers = spec.signed_in_markers if spec else ()
    sign_out = _button(obs, ("sign out", "log out", "logout"))
    strong_signed_in = pw is None and sign_out is not None and \
        markers and sum(1 for m in markers if m in text) >= 2
    # Interactive captcha (checkbox / robot prompt) beats everything;
    # a mere footer mention on a signed-in page does not.
    robot = any("robot" in e.label.lower() for e in obs.elements)
    if robot or (_has(text, CAPTCHA_MARKERS) and not strong_signed_in):
        return "captcha"
    two_factor = _has(text, TWO_FACTOR_MARKERS) or \
        re.search(r"\botp\b", text) is not None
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
    if _has(text, PASSKEY_MARKERS) and not strong_signed_in:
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
        return "signed_in"
    if markers and sum(1 for m in markers if m in text) >= 2:
        return "signed_in"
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
    where = profile_label or "the real Chrome profile"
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
    detail: str = ""
    steps: List[Dict[str, Any]] = field(default_factory=list)
    human_needed: bool = False
    whatsapp_flag: bool = False
    attempts: int = 0
    lane: str = "foreground"
    accounts: List[str] = field(default_factory=list)
    elapsed_s: float = 0.0

    def to_dict(self) -> dict:
        return {"service": self.service, "status": self.status,
                "detail": self.detail, "steps": self.steps,
                "human_needed": self.human_needed,
                "whatsapp_flag": self.whatsapp_flag,
                "attempts": self.attempts, "lane": self.lane,
                "accounts": self.accounts,
                "elapsed_s": round(self.elapsed_s, 3)}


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
        self.extra_allowed = tuple(h.lower() for h in extra_allowed_hosts)
        self.settle = settle_seconds

    # -- helpers ---------------------------------------------------------
    def _lane(self, background: bool) -> str:
        if not background:
            return "foreground"
        try:
            from friday.human.lanes import LaneRouter
            decision = LaneRouter().route("cdp_input", app="chrome")
            return decision.lane
        except Exception:
            return "background"

    def _allowed_hosts(self, spec: Optional[ServiceSpec],
                       handle: Any) -> List[str]:
        hosts = list(spec.hosts) if spec else []
        hosts += list(self.extra_allowed)
        if handle is not None and handle.origin:
            hosts += origin_hosts(handle.origin)
        return [h for h in dict.fromkeys(hosts) if h]

    def _url_allowed(self, url: str, spec, handle,
                     allow_sso: bool = True) -> bool:
        """https (loopback/extra fixture hosts excepted) on an allowed
        host, a bound-origin host, or a vetted SSO host. Punycode and
        http downgrades are never allowed."""
        parsed = urlparse(url or "")
        host = (parsed.hostname or "").lower()
        if not host or _is_punycode(host):
            return False
        if parsed.username or parsed.password:
            return False
        loopback = host in ("localhost", "127.0.0.1", "::1") or \
            host in self.extra_allowed
        if parsed.scheme == "http" and not loopback:
            return False
        if parsed.scheme not in ("https", "http"):
            return False
        try:
            port = parsed.port
        except ValueError:
            return False
        if port not in (None, 443) and not loopback:
            return False
        allowed = self._allowed_hosts(spec, handle)
        if any(host == h or host.endswith("." + h) for h in allowed):
            # Bound-origin port/scheme still enforced by broker
            # preflight before anything is typed.
            return True
        if allow_sso and host in SSO_HOSTS:
            return True
        return False

    def _candidates(self, spec, service: str, username: str) -> list:
        candidates = []
        for handle in self.broker.handles():
            if handle.kind != "password":
                continue
            if username and handle.username.lower() != username.lower():
                continue
            if spec and (handle.service == spec.id or
                         handle.service in spec.aliases):
                candidates.append(handle)
            elif handle.service == service:
                candidates.append(handle)
            elif spec and handle.origin and any(
                    origin_matches(f"https://{h}", handle.origin)
                    or h in origin_hosts(handle.origin)
                    for h in spec.hosts):
                candidates.append(handle)
        return candidates

    def _gate(self, spec: Optional[ServiceSpec], approved: bool,
              result: SignInResult) -> bool:
        toggle = spec.toggle if spec else "browser"
        if self.kill is not None and getattr(self.kill, "tripped", False):
            result.status = "killed"
            result.detail = "kill switch is tripped"
            return False
        level = self.profile.level(toggle)
        if level == AutonomyLevel.OFF:
            result.status = "toggle_off"
            result.detail = (f"{toggle} toggle is off; turn it on in "
                             "JARVIS settings to allow sign-in")
            return False
        if level == AutonomyLevel.ASK and not approved:
            result.status = "needs_approval"
            result.detail = (f"{toggle} is set to ask first; approve "
                             "this sign-in once (or set it to notify/free)")
            result.human_needed = True
            return False
        return True

    @staticmethod
    def _safe_target(url: str) -> str:
        parsed = urlparse(url or "")
        if parsed.scheme and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
        return parsed.path or ""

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
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        loopback = host in ("localhost", "127.0.0.1", "::1") or \
            host in self.extra_allowed
        bad = (not host or _is_punycode(host)
               or parsed.username or parsed.password
               or parsed.scheme not in ("https", "http")
               or (parsed.scheme == "http" and not loopback))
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
        result.detail = (f"refusing to open {host or url!r} for "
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
        parsed = urlparse(obs.url or "")
        host = (parsed.hostname or "").lower()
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
        if initiated:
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
            return self._sign_in(spec, name, username or parsed_user,
                                 approved, start_url, result)
        finally:
            result.elapsed_s = time.time() - started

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
                return self.broker.record_auth_result(handle, False)
            return {"locked_seconds": 0}

        try:
            obs = self.surface.observe()
        except Exception:
            obs = None
        on_allowed = bool(obs) and self._url_allowed(
            obs.url, spec, handle, allow_sso=False)
        target = start_url or (spec.start_url if spec else
                               (handle.origin.split()[0]
                                if handle and handle.origin else ""))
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
            if start_url and not self._validate_start_url(
                    start_url, spec, handle, result):
                return result
            self.surface.open(target)
            initiated = True
            result.steps.append(
                {"action": "open",
                 "target": self._safe_target(target),
                 "lane": result.lane})
            time.sleep(self.settle)
            obs = self.surface.observe()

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
                    time.sleep(self.settle)
                    obs = self.surface.observe()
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
                result.accounts = [c.label for c in choices]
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
                self.surface.click(pick)
                result.steps.append({"action": "choose_account"})
                initiated = True
                time.sleep(self.settle)
                obs = self.surface.observe()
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
                        result.accounts = [b.label for b in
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
                    result.accounts = [b.label for b in identity_buttons]
                    result.detail = ("multiple one-click accounts; "
                                     "tell JARVIS which one")
                    return result
                else:
                    pick = buttons[0] if buttons else None
                if pick is None:
                    break
                self.surface.click(pick)
                result.steps.append({"action": "google_oneclick"})
                initiated = True
                time.sleep(self.settle)
                obs = self.surface.observe()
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
                        self.surface.click(btn)
                        result.steps.append({"action": "open_login"})
                        initiated = True
                        time.sleep(self.settle)
                        obs = self.surface.observe()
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
                    result.accounts = [c.username for c in candidates]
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
                approved_inject = approved or \
                    self.profile.level(toggle) != AutonomyLevel.ASK
                # Preflight BEFORE typing the username anywhere.
                reason = self.broker.preflight(
                    handle, toggle=toggle, approved=approved_inject,
                    origin=obs.url)
                if reason:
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
                        (user_field.value or "") != handle.username:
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
                    time.sleep(self.settle)
                    obs = self.surface.observe()
                    continue
                # Re-observe right before injection (TOCTOU): host and
                # password field must still be what preflight saw.
                try:
                    fresh = self.surface.observe()
                except Exception:
                    fresh = None
                if fresh is None or host_of(fresh.url) != host or \
                        not self._url_allowed(fresh.url, spec, handle):
                    result.status = "refused"
                    result.human_needed = True
                    result.detail = ("page changed before password "
                                     "injection; refusing")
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
                injected = self.broker.inject(
                    handle, toggle=toggle,
                    sink=lambda secret: self.surface.type_text(
                        pw_field, secret),
                    approved=approved_inject, origin=obs.url)
                if not injected:
                    reason = (self.broker.audit[-1].reason
                              if self.broker.audit else "")
                    result.status = "refused"
                    result.detail = f"credential broker refused: {reason}"
                    result.human_needed = True
                    return result
                result.attempts += 1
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
                time.sleep(self.settle)
                obs = self.surface.observe()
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
                time.sleep(self.settle)
            obs = self.surface.observe()
            if not self._url_allowed(obs.url, spec, handle,
                                     allow_sso=False):
                # Not on the service: navigate there first (unless the
                # caller pinned a start_url, which we then refuse).
                target = "" if start_url else (
                    spec.start_url if spec else
                    (handle.origin.split()[0]
                     if handle and handle.origin else ""))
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
                self.surface.open(target)
                result.steps.append(
                    {"action": "open",
                     "target": self._safe_target(target)})
                time.sleep(self.settle)
                obs = self.surface.observe()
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
            if expected and identity_matches(obs, expected) is False:
                result.status = "wrong_account"
                result.human_needed = True
                result.accounts = visible_emails(obs)
                result.detail = (f"{result.service} is signed in as "
                                 "a different account; not signing "
                                 "that account out")
                return result
            btn = _button(obs, ("sign out", "log out", "logout"))
            if btn is None:
                menu = _button(obs, ("profile", "account", "menu",
                                     "settings"))
                if menu is not None:
                    self.surface.click(menu)
                    time.sleep(self.settle)
                    obs = self.surface.observe()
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
            self.surface.click(btn)
            result.steps.append({"action": "sign_out"})
            time.sleep(self.settle)
            obs = self.surface.observe()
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
        finally:
            result.elapsed_s = time.time() - started
