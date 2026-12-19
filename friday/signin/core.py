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
  the service's real hosts (or the handle's bound origin). Lookalike
  domains are refused before anything is typed.
- Wrong password: stop immediately, never retry the same password,
  broker lockout backs off further attempts.
- Broad toggles govern: Gmail under Email, Instagram under Messaging,
  generic sites under Browser. ASK level needs approval.
- Evidence steps carry labels/states only, never values.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence
from urllib.parse import urlparse

from friday.human.perception import Element, Observation
from friday.profile.credentials import CredentialBroker, origin_matches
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
        ("mail.google.com", "accounts.google.com", "google.com"),
        ("compose", "inbox", "search mail"), "Google email address"),
    "instagram": ServiceSpec(
        "instagram", ("instagram", "insta", "ig"),
        "messaging", "https://www.instagram.com/",
        ("instagram.com", "www.instagram.com"),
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

# Words that make a host a lookalike when it is not a real service host.
_LOOKALIKE_WORDS = ("google", "gmail", "instagram", "whatsapp",
                    "facebook", "chatgpt", "openai", "github",
                    "microsoft", "apple", "amazon", "paypal")


def resolve_service(name: str) -> Optional[ServiceSpec]:
    key = " ".join((name or "").strip().lower().split())
    if key in SERVICES:
        return SERVICES[key]
    for spec in SERVICES.values():
        if key in spec.aliases:
            return spec
    return None


def host_of(url: str) -> str:
    return (urlparse(url or "").hostname or "").lower()


def is_phishing_host(host: str, allowed_hosts: Sequence[str]) -> bool:
    """A host that impersonates a known service but is not one of its
    real hosts (accounts-google.example, instagram-login.example,
    google.com.evil.example)."""
    host = (host or "").lower()
    if not host:
        return False
    if any(host == h or host.endswith("." + h) for h in allowed_hosts):
        return False
    return any(word in host for word in _LOOKALIKE_WORDS)


# -- page state detection ---------------------------------------------------
CAPTCHA_MARKERS = ("captcha", "i'm not a robot", "im not a robot",
                   "verify you are human", "verify you're human",
                   "recaptcha", "hcaptcha", "security check")
TWO_FACTOR_MARKERS = ("verification code", "two-factor", "two factor",
                      "2-step verification", "authenticator",
                      "enter the code", "enter code", "check your phone",
                      "approve the sign-in", "security code",
                      "one-time code", "otp")
WRONG_PASSWORD_MARKERS = ("wrong password", "incorrect password",
                          "password is incorrect", "invalid password",
                          "couldn't sign you in", "could not sign you in",
                          "username or password", "login details are incorrect",
                          "sorry, your password was incorrect")
EXPIRED_MARKERS = ("session expired", "session has expired",
                   "you've been signed out", "you have been signed out",
                   "sign in again", "please log in again",
                   "your session timed out")
CHOOSER_MARKERS = ("choose an account", "choose account",
                   "select an account", "use another account")
GOOGLE_BUTTON_MARKERS = ("continue as", "sign in with google",
                         "log in with google", "continue with google")
SIGNED_OUT_MARKERS = ("log in", "sign in", "log into", "sign into")


def _text(obs: Observation) -> str:
    parts = [obs.title or "", obs.text or ""]
    parts += [e.label for e in obs.elements]
    return " \n ".join(parts).lower()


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
    # Fallback: first text-like input that is not the password field.
    pw = _password_field(obs)
    for e in obs.elements:
        if e is not pw and e.attrs.get("type") in ("email", "text") \
                and e.role in ("input", "textbox"):
            return e
    return None


def _button(obs: Observation, words: Sequence[str]) -> Optional[Element]:
    # Word priority first ("continue as" beats an exact "sign in with
    # google" elsewhere on the page), exact before substring per word.
    clickable = [e for e in obs.elements
                 if e.role in ("button", "link", "submit", "a")
                 or e.attrs.get("type") == "submit"]
    for word in words:
        for e in clickable:
            if e.label.strip().lower() == word:
                return e
        for e in clickable:
            if word in e.label.strip().lower():
                return e
    return None


def account_choices(obs: Observation) -> List[Element]:
    """Account-chooser entries (labels only; usernames are not secrets)."""
    out = []
    for e in obs.elements:
        label = e.label.strip()
        if "@" in label and e.role in ("button", "link", "a", "li",
                                       "div", "option", ""):
            if label.lower() not in ("use another account",):
                out.append(e)
    # Dedupe by label, keep order.
    seen, uniq = set(), []
    for e in out:
        if e.label not in seen:
            seen.add(e.label)
            uniq.append(e)
    return uniq


def detect_state(obs: Observation,
                 spec: Optional[ServiceSpec] = None) -> str:
    """signed_in | form | google_oneclick | account_chooser |
    two_factor | captcha | wrong_password | session_expired |
    logged_out | unknown"""
    text = _text(obs)
    pw = _password_field(obs)
    if any(m in text for m in CAPTCHA_MARKERS):
        return "captcha"
    if any(m in text for m in TWO_FACTOR_MARKERS) and pw is None:
        return "two_factor"
    if any(m in text for m in WRONG_PASSWORD_MARKERS):
        return "wrong_password"
    if any(m in text for m in CHOOSER_MARKERS) and \
            len(account_choices(obs)) >= 1:
        return "account_chooser"
    google_btn = _button(obs, GOOGLE_BUTTON_MARKERS)
    if google_btn is not None and pw is None:
        return "google_oneclick"
    if any(m in text for m in EXPIRED_MARKERS):
        return "session_expired" if pw is not None or \
            _username_field(obs) is not None else "logged_out"
    if pw is not None:
        return "form"
    markers = spec.signed_in_markers if spec else ()
    sign_out = _button(obs, ("sign out", "log out", "logout"))
    if sign_out is not None:
        return "signed_in"
    if markers and sum(1 for m in markers if m in text) >= 2:
        return "signed_in"
    if _username_field(obs) is not None and \
            _button(obs, SIGNED_OUT_MARKERS) is not None:
        return "form"  # username-first step (Google style)
    if any(m in text for m in SIGNED_OUT_MARKERS):
        return "logged_out"
    return "unknown"


def plan_sign_in(service: str, state: str = "unknown") -> List[str]:
    """Human-readable plan; the executor follows the same order."""
    spec = resolve_service(service)
    name = spec.id if spec else service
    base = [f"open {name} in the real Chrome profile (background lane "
            "when busy)",
            "check whether the existing session is already signed in"]
    if state == "signed_in":
        return base + ["already signed in: do nothing, touch no password"]
    if state == "google_oneclick":
        return base + ["click the Google one-click button",
                       "verify signed-in state; no password used"]
    if state == "account_chooser":
        return base + ["pick the requested account in the chooser",
                       "verify signed-in state; no password used"]
    if state in ("captcha", "two_factor"):
        return base + [f"{state} challenge: pause for the human, "
                       "flag on WhatsApp, never bypass"]
    return base + [
        "prefer Google one-click / account chooser if offered",
        "otherwise fill username, broker injects the password into "
        "the field on the verified origin only",
        "submit once; wrong password stops (no retry, lockout backoff)",
        "CAPTCHA/2FA/passkey pauses for the human (WhatsApp flag)",
        "verify signed-in state before reporting success"]


@dataclass
class SignInResult:
    service: str
    status: str   # signed_in|already_signed_in|human_lane|wrong_password|
    # needs_credential|needs_approval|needs_choice|refused|phishing|
    # locked|logged_out|unknown|toggle_off|killed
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
            hosts.append(host_of(handle.origin) or handle.origin.lower())
        return [h for h in hosts if h]

    def _find_handle(self, spec: Optional[ServiceSpec], service: str,
                     username: str):
        candidates = []
        for handle in self.broker.handles():
            if handle.kind != "password":
                continue
            if username and handle.username != username:
                continue
            if spec and (handle.service == spec.id or
                         handle.service in spec.aliases):
                candidates.append(handle)
            elif handle.service == service:
                candidates.append(handle)
            elif spec and handle.origin and any(
                    origin_matches(h, handle.origin)
                    for h in spec.hosts):
                candidates.append(handle)
        return candidates[0] if candidates else None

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

    # -- main -------------------------------------------------------------
    def sign_in(self, service: str, *, username: str = "",
                approved: bool = False, background: bool = False,
                start_url: str = "") -> SignInResult:
        started = time.time()
        spec = resolve_service(service)
        result = SignInResult(service=spec.id if spec else service,
                              status="unknown",
                              lane=self._lane(background))
        try:
            return self._sign_in(spec, service, username, approved,
                                 start_url, result)
        finally:
            result.elapsed_s = time.time() - started

    def _sign_in(self, spec, service, username, approved, start_url,
                 result: SignInResult) -> SignInResult:
        if not self._gate(spec, approved, result):
            return result
        handle = self._find_handle(spec, service, username)
        allowed = self._allowed_hosts(spec, handle)
        toggle = spec.toggle if spec else "browser"

        # Open the service unless we are already on an allowed page.
        try:
            obs = self.surface.observe()
        except Exception:
            obs = None
        current_host = host_of(obs.url) if obs else ""
        on_allowed = bool(current_host) and any(
            current_host == h or current_host.endswith("." + h)
            for h in allowed)
        target = start_url or (spec.start_url if spec else
                               (handle.origin if handle else ""))
        if start_url or not on_allowed:
            if not target:
                result.status = "needs_credential"
                result.detail = (f"no saved login or known site for "
                                 f"{service!r}; add it in JARVIS "
                                 "Settings > Credentials (service, "
                                 "username, password, site origin)")
                result.human_needed = True
                result.whatsapp_flag = True
                return result
            self.surface.open(target)
            result.steps.append({"action": "open", "target": target,
                                 "lane": result.lane})
            time.sleep(self.settle)
            obs = self.surface.observe()

        for _round in range(8):
            host = host_of(obs.url)
            if host and allowed and not any(
                    host == h or host.endswith("." + h) for h in allowed):
                if is_phishing_host(host, allowed) or handle is not None:
                    result.status = "phishing"
                    result.detail = (f"refusing to sign in on {host}: "
                                     "not a real "
                                     f"{result.service} origin "
                                     f"({', '.join(allowed)}); nothing "
                                     "was typed")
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
            if state in ("captcha", "two_factor"):
                result.status = "human_lane"
                result.human_needed = True
                result.whatsapp_flag = True
                result.detail = (
                    f"{result.service} is asking for "
                    f"{'a CAPTCHA' if state == 'captcha' else 'a 2FA / verification code'}"
                    "; paused for you to complete it in Chrome "
                    "(flagged for WhatsApp). JARVIS never bypasses "
                    "these checks.")
                return result
            if state == "wrong_password":
                if handle is not None and result.attempts:
                    lock = self.broker.record_auth_result(handle, False)
                    result.detail = (
                        "the site rejected the saved password; stopped "
                        "without retrying (lockout protection, "
                        f"next attempt locked {int(lock['locked_seconds'])}s). "
                        "Update the password in JARVIS Settings > "
                        "Credentials, then ask again.")
                else:
                    result.detail = ("site shows a wrong-password error "
                                     "from an earlier attempt; not "
                                     "retrying automatically")
                result.status = "wrong_password"
                result.human_needed = True
                result.whatsapp_flag = True
                return result
            if state == "account_chooser":
                choices = account_choices(obs)
                result.accounts = [c.label for c in choices]
                pick = None
                if username:
                    pick = next((c for c in choices
                                 if username.lower() in c.label.lower()),
                                None)
                elif len(choices) == 1:
                    pick = choices[0]
                if pick is None:
                    result.status = "needs_choice"
                    result.human_needed = True
                    result.detail = ("multiple accounts in the chooser; "
                                     "tell JARVIS which one: " +
                                     ", ".join(result.accounts))
                    return result
                self.surface.click(pick)
                result.steps.append({"action": "choose_account",
                                     "account": pick.label})
                time.sleep(self.settle)
                obs = self.surface.observe()
                continue
            if state == "google_oneclick":
                if sum(1 for step in result.steps
                       if step.get("action") == "google_oneclick") >= 2:
                    break  # clicked twice, page unchanged: human lane
                btn = _button(obs, GOOGLE_BUTTON_MARKERS)
                self.surface.click(btn)
                result.steps.append({"action": "google_oneclick",
                                     "button": btn.label})
                time.sleep(self.settle)
                obs = self.surface.observe()
                continue
            if state in ("form", "session_expired", "logged_out"):
                if state == "logged_out" and \
                        _password_field(obs) is None and \
                        _username_field(obs) is None:
                    btn = _button(obs, SIGNED_OUT_MARKERS)
                    if btn is not None:
                        self.surface.click(btn)
                        result.steps.append({"action": "open_login",
                                             "button": btn.label})
                        time.sleep(self.settle)
                        obs = self.surface.observe()
                        continue
                if result.attempts >= 1:
                    # Submitted once and we are back at a form with no
                    # explicit error: treat as failure, never retry.
                    if handle is not None:
                        self.broker.record_auth_result(handle, False)
                    result.status = "wrong_password"
                    result.human_needed = True
                    result.whatsapp_flag = True
                    result.detail = ("sign-in did not complete and the "
                                     "form came back; stopped without "
                                     "retrying the same password")
                    return result
                if handle is None:
                    result.status = "needs_credential"
                    result.human_needed = True
                    result.whatsapp_flag = True
                    hint = spec.username_hint if spec else "username"
                    result.detail = (
                        f"no saved {result.service} login in this "
                        f"profile. Add it once in JARVIS Settings > "
                        f"Credentials: service={result.service}, "
                        f"username=your {hint}, password (write-only, "
                        "stored in Windows Credential Manager), "
                        "origin=" + (spec.hosts[0] if spec else "site"))
                    return result
                locked = self.broker.locked_seconds(handle)
                if locked > 0:
                    result.status = "locked"
                    result.detail = (f"sign-in locked for "
                                     f"{int(locked)}s after failed "
                                     "attempts; rotate the password in "
                                     "settings if it changed")
                    result.human_needed = True
                    return result
                if not handle.origin and spec:
                    handle = self.broker.bind_origin(
                        handle, f"https://{spec.hosts[0]}")
                user_field = _username_field(obs)
                if user_field is not None and \
                        (user_field.value or "") != handle.username:
                    self.surface.type_text(user_field, handle.username)
                    result.steps.append({"action": "type_username",
                                         "username": handle.username})
                pw_field = _password_field(obs)
                if pw_field is None:
                    # Username-first flow: submit, password page next.
                    nxt = _button(obs, ("next", "continue", "log in",
                                        "sign in"))
                    if nxt is None:
                        break
                    self.surface.click(nxt)
                    result.steps.append({"action": "submit_username"})
                    time.sleep(self.settle)
                    obs = self.surface.observe()
                    continue
                injected = self.broker.inject(
                    handle, toggle=toggle,
                    sink=lambda secret: self.surface.type_text(
                        pw_field, secret),
                    approved=approved or
                    self.profile.level(toggle) != AutonomyLevel.ASK,
                    origin=obs.url)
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
                    result.steps.append({"action": "submit",
                                         "button": submit.label})
                else:
                    self.surface.press_key("Enter")
                    result.steps.append({"action": "submit",
                                         "button": "Enter"})
                time.sleep(self.settle)
                obs = self.surface.observe()
                continue
            # unknown
            break
        result.status = "unknown"
        result.human_needed = True
        result.detail = ("could not recognise the sign-in state of "
                         f"{result.service}; paused instead of guessing")
        return result

    def sign_out(self, service: str, *, approved: bool = False,
                 start_url: str = "") -> SignInResult:
        started = time.time()
        spec = resolve_service(service)
        result = SignInResult(service=spec.id if spec else service,
                              status="unknown")
        try:
            if not self._gate(spec, approved, result):
                return result
            if start_url:
                self.surface.open(start_url)
                time.sleep(self.settle)
            obs = self.surface.observe()
            if detect_state(obs, spec) != "signed_in":
                result.status = "logged_out"
                result.detail = f"{result.service} is not signed in"
                return result
            btn = _button(obs, ("sign out", "log out", "logout"))
            if btn is None:
                menu = _button(obs, ("profile", "account", "menu",
                                     "settings"))
                if menu is not None:
                    self.surface.click(menu)
                    time.sleep(self.settle)
                    obs = self.surface.observe()
                    btn = _button(obs, ("sign out", "log out", "logout"))
            if btn is None:
                result.status = "unknown"
                result.human_needed = True
                result.detail = "no sign-out control found; not guessing"
                return result
            self.surface.click(btn)
            result.steps.append({"action": "sign_out",
                                 "button": btn.label})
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
