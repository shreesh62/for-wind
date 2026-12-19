"""Sign-in + credential broker hardening tests.

Unit tests use fakes; fixture tests drive a real headless Chromium
against local fixture sites (skipped honestly if playwright/browser
is unavailable). Fixture passwords are random per run and never
asserted into logs -- tests assert their ABSENCE from results/audit.
"""

from __future__ import annotations

import json
import os

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

import pytest

from friday.human.perception import Element, Observation
from friday.profile.credentials import (
    CredentialBroker, InMemoryBackend, origin_matches)
from friday.profile.model import AutonomyLevel, Profile
from friday.signin import (
    SignInExecutor, detect_state, is_phishing_host, plan_sign_in,
    resolve_service)
from friday.signin.core import SERVICES


def obs(text="", elements=(), url="https://www.instagram.com/",
        title="Instagram"):
    return Observation(surface="browser", title=title, url=url,
                       elements=tuple(elements), text=text)


def el(label, role="button", type_="", value=""):
    return Element(ref=label[:8], role=role, name=label, text=label,
                   value=value, attrs={"type": type_, "selector": ""})


PW = el("Password", role="input", type_="password")
USER = el("Username", role="input", type_="text")
LOGIN = el("Log in")


# -- state detection ---------------------------------------------------------
@pytest.mark.parametrize("observation,expected", [
    (obs("Home Search Explore Messages Profile",
         [el("Sign out")]), "signed_in"),
    (obs("Log in", [USER, PW, LOGIN]), "form"),
    (obs("Continue as alice@example.com",
         [el("Continue as alice@example.com")],
         url="https://accounts.google.com/"), "google_oneclick"),
    (obs("Choose an account alice@example.com bob@example.com",
         [el("alice@example.com"), el("bob@example.com")],
         url="https://accounts.google.com/"), "account_chooser"),
    (obs("2-Step Verification Enter the verification code",
         [el("Enter code", role="input", type_="text")]), "two_factor"),
    (obs("Verify you are human I'm not a robot reCAPTCHA",
         [el("I'm not a robot", role="input", type_="checkbox")]),
     "captcha"),
    (obs("Wrong password. Try again", [USER, PW, LOGIN]),
     "wrong_password"),
    (obs("Your session expired. Please sign in again",
         [USER, PW, LOGIN]), "session_expired"),
    (obs("Welcome to some page", [el("About")]), "unknown"),
])
def test_detect_state_matrix(observation, expected):
    spec = resolve_service("instagram")
    assert detect_state(observation, spec) == expected


def test_phishing_hosts():
    allowed = SERVICES["instagram"].hosts
    assert is_phishing_host("instagram-login.example.com", allowed)
    assert is_phishing_host("instagram.com.evil.example", allowed)
    assert is_phishing_host("accounts-google.example.com",
                            SERVICES["gmail"].hosts)
    assert not is_phishing_host("www.instagram.com", allowed)
    assert not is_phishing_host("example.com", allowed)


def test_origin_matches_strict():
    assert origin_matches("https://instagram.com",
                          "https://www.instagram.com/accounts/login")
    assert not origin_matches("instagram.com",
                              "https://instagram.com.evil.example")
    assert not origin_matches("instagram.com",
                              "https://evilinstagram.com")
    assert not origin_matches("", "https://instagram.com")


def test_plan_prefers_session_and_oneclick():
    plan = " ".join(plan_sign_in("gmail"))
    assert "already signed in" in plan
    assert "one-click" in plan
    assert "never" in " ".join(plan_sign_in("gmail", "captcha"))


# -- broker hardening ----------------------------------------------------------
def broker_for(name="Owner", preset="balanced", clock=None):
    profile = Profile(user_name=name, autonomy_preset=preset)
    kwargs = {"clock": clock} if clock else {}
    return profile, CredentialBroker(profile, InMemoryBackend(), **kwargs)


def test_broker_profile_scoping_and_cross_profile_refusal():
    backend = InMemoryBackend()
    p1 = Profile(user_name="Alice", autonomy_preset="limitless")
    p2 = Profile(user_name="Bob", autonomy_preset="limitless")
    b1 = CredentialBroker(p1, backend)
    b2 = CredentialBroker(p2, backend)
    h1 = b1.store("instagram", "alice", "pw-alice-123",
                  origin="https://instagram.com")
    h2 = b2.store("instagram", "alice", "pw-bob-456",
                  origin="https://instagram.com")
    seen = []
    assert b1.inject(h1, toggle="messaging", sink=seen.append,
                     origin="https://www.instagram.com/")
    assert seen == ["pw-alice-123"]          # not Bob's value
    assert not b2.inject(h1, toggle="messaging", sink=seen.append,
                         origin="https://www.instagram.com/")
    assert b2.audit[-1].reason == "handle belongs to another profile"
    assert h1.profile == "alice" and h2.profile == "bob"


def test_broker_unbound_password_refused_on_page():
    _, broker = broker_for(preset="limitless")
    handle = broker.store("somesite", "u", "pw-123456")
    seen = []
    assert not broker.inject(handle, toggle="browser",
                             sink=seen.append,
                             origin="https://somesite.example/")
    assert seen == []
    assert "no bound origin" in broker.audit[-1].reason


def test_broker_rotate_presence_and_no_value_anywhere():
    _, broker = broker_for(preset="limitless")
    handle = broker.store("gmail", "a@example.com", "old-pw-123",
                          origin="https://mail.google.com",
                          label="Gmail personal")
    assert broker.presence(handle) is True
    broker.rotate(handle, "new-pw-456")
    seen = []
    assert broker.inject(handle, toggle="email", sink=seen.append,
                         origin="https://mail.google.com/")
    assert seen == ["new-pw-456"]
    blob = json.dumps({"handles": [h.to_dict() for h in broker.handles()],
                       "audit": [e.to_dict() for e in broker.audit]})
    assert "old-pw-123" not in blob and "new-pw-456" not in blob
    assert broker.delete(handle)
    assert broker.presence(handle) is False


def test_broker_lockout_backoff_and_rotate_clears():
    now = [1000.0]
    _, broker = broker_for(preset="limitless", clock=lambda: now[0])
    handle = broker.store("instagram", "u", "pw-123456",
                          origin="https://instagram.com")
    broker.record_auth_result(handle, False)
    seen = []
    assert not broker.inject(handle, toggle="messaging",
                             sink=seen.append,
                             origin="https://instagram.com/")
    assert "locked" in broker.audit[-1].reason
    now[0] += 31
    assert broker.inject(handle, toggle="messaging", sink=seen.append,
                         origin="https://instagram.com/")
    broker.record_auth_result(handle, False)
    broker.record_auth_result(handle, False)
    assert broker.locked_seconds(handle) > 1000
    broker.rotate(handle, "fresh-pw-789")
    assert broker.locked_seconds(handle) == 0
    broker.record_auth_result(handle, True)
    assert broker.locked_seconds(handle) == 0


def test_broker_ask_toggle_needs_approval_and_off_refused():
    profile, broker = broker_for(preset="cautious")  # messaging ASK
    handle = broker.store("instagram", "u", "pw-123456",
                          origin="https://instagram.com")
    seen = []
    assert not broker.inject(handle, toggle="messaging",
                             sink=seen.append,
                             origin="https://instagram.com/")
    assert broker.inject(handle, toggle="messaging", sink=seen.append,
                         approved=True,
                         origin="https://instagram.com/")
    profile.set_level("messaging", AutonomyLevel.OFF)
    assert not broker.inject(handle, toggle="messaging",
                             sink=seen.append, approved=True,
                             origin="https://instagram.com/")


def test_broker_index_roundtrip_metadata_only(tmp_path):
    _, broker = broker_for(preset="limitless")
    broker.attach_index(tmp_path / "credentials-index.json")
    handle = broker.store("gmail", "a@example.com", "pw-secret-1",
                          origin="https://mail.google.com",
                          label="personal")
    broker.record_auth_result(handle, False)
    text = (tmp_path / "credentials-index.json").read_text()
    assert "pw-secret-1" not in text
    _, broker2 = broker_for(preset="limitless")
    broker2._backend = broker._backend
    broker2.attach_index(tmp_path / "credentials-index.json")
    loaded = broker2.find("gmail", "a@example.com")
    assert loaded is not None and loaded.label == "personal"
    assert broker2.locked_seconds(loaded) > 0  # lockout survives restart


# -- executor with a fake surface ---------------------------------------------
class FakeSurface:
    name = "browser"

    def __init__(self, pages):
        self.pages = list(pages)   # observations, last one repeats
        self.actions = []
        self.typed = {}

    def observe(self):
        return self.pages[0] if len(self.pages) == 1 \
            else self.pages.pop(0)

    def open(self, target):
        self.actions.append(("open", target))

    def click(self, element):
        self.actions.append(("click", element.label))

    def type_text(self, element, text):
        self.actions.append(("type", element.label))
        self.typed[element.label] = text

    def press_key(self, key):
        self.actions.append(("key", key))


def test_executor_already_signed_in_touches_no_password():
    profile, broker = broker_for(preset="limitless")
    broker.store("instagram", "u", "pw-123456",
                 origin="https://instagram.com")
    surface = FakeSurface([obs("Home Search Explore Messages Profile",
                               [el("Sign out")])])
    result = SignInExecutor(surface, broker, profile).sign_in(
        "instagram", background=True)
    assert result.status == "already_signed_in"
    assert result.attempts == 0 and surface.typed == {}
    assert result.lane == "background"


def test_executor_needs_credential_lists_exact_entry():
    profile, broker = broker_for(preset="limitless")
    surface = FakeSurface([obs("Log in", [USER, PW, LOGIN])])
    result = SignInExecutor(surface, broker, profile).sign_in(
        "instagram")
    assert result.status == "needs_credential"
    assert "Settings > Credentials" in result.detail
    assert result.whatsapp_flag is True


def test_executor_toggle_off_and_ask():
    profile, broker = broker_for(preset="cautious")  # messaging ASK
    broker.store("instagram", "u", "pw-123456",
                 origin="https://instagram.com")
    surface = FakeSurface([obs("Log in", [USER, PW, LOGIN])])
    result = SignInExecutor(surface, broker, profile).sign_in(
        "instagram")
    assert result.status == "needs_approval"
    profile.set_level("messaging", AutonomyLevel.OFF)
    result = SignInExecutor(surface, broker, profile).sign_in(
        "instagram", approved=True)
    assert result.status == "toggle_off"


def test_executor_phishing_refusal_types_nothing():
    profile, broker = broker_for(preset="limitless")
    broker.store("instagram", "u", "pw-123456",
                 origin="https://instagram.com")
    surface = FakeSurface([obs(
        "Log in to Instagram", [USER, PW, LOGIN],
        url="https://instagram-login.example.com/")])
    result = SignInExecutor(surface, broker, profile).sign_in(
        "instagram")
    assert result.status == "phishing"
    assert surface.typed == {} and result.whatsapp_flag is True


def test_executor_captcha_and_2fa_human_lane():
    profile, broker = broker_for(preset="limitless")
    for page in (obs("Verify you are human reCAPTCHA", [LOGIN]),
                 obs("Enter the verification code",
                     [el("Enter code", role="input", type_="text")])):
        result = SignInExecutor(FakeSurface([page]), broker,
                                profile).sign_in("instagram")
        assert result.status == "human_lane"
        assert result.human_needed and result.whatsapp_flag


def test_conversation_sign_in_intent_and_secret_screen():
    from friday.conversation.parser import parse
    assert parse("log in to instagram").intent == "sign_in"
    assert parse("sign in to gmail").slots["service"] == "gmail"
    assert parse("log out from instagram").intent == "sign_out"
    assert parse("open gmail and check mail").intent == "operator_task"


# -- real browser against fixture sites ---------------------------------------
playwright = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def fixture_site():
    from friday.signin.fixtures import FixtureSite
    site = FixtureSite().start()
    yield site
    site.stop()


@pytest.fixture()
def browser_surface():
    from friday.human.surfaces import BrowserSurface
    try:
        pw = playwright.sync_playwright().start()
        browser = pw.chromium.launch(headless=True)
    except Exception as exc:  # browser binary unavailable
        pytest.skip(f"chromium unavailable: {exc}")
    page = browser.new_page()
    yield BrowserSurface(page, allow_localhost=True), page
    browser.close()
    pw.stop()


def fixture_executor(site, surface, profile, broker):
    return SignInExecutor(surface, broker, profile,
                          extra_allowed_hosts=["127.0.0.1"],
                          settle_seconds=0.15)


def test_fixture_form_login_logout_relogin(fixture_site, browser_surface):
    surface, _page = browser_surface
    profile, broker = broker_for(preset="limitless")
    user = "alice@example.com"
    broker.store("gmail", user, fixture_site.passwords[user],
                 origin=fixture_site.origin)
    ex = fixture_executor(fixture_site, surface, profile, broker)
    result = ex.sign_in("gmail", start_url=fixture_site.url("/mail"),
                        background=True)
    assert result.status == "signed_in", result.to_dict()
    assert fixture_site.passwords[user] not in json.dumps(
        result.to_dict())
    assert fixture_site.passwords[user] not in json.dumps(
        [e.to_dict() for e in broker.audit])
    again = ex.sign_in("gmail", start_url=fixture_site.url("/mail"))
    assert again.status == "already_signed_in"
    out = ex.sign_out("gmail", start_url=fixture_site.url("/mail"))
    assert out.status == "logged_out", out.to_dict()
    back = ex.sign_in("gmail", start_url=fixture_site.url("/login"))
    assert back.status == "signed_in"


def test_fixture_google_oneclick_and_chooser(fixture_site,
                                             browser_surface):
    surface, _page = browser_surface
    profile, broker = broker_for(preset="limitless")
    ex = fixture_executor(fixture_site, surface, profile, broker)
    result = ex.sign_in(
        "gmail", start_url=fixture_site.url("/login?mode=google"))
    assert result.status == "signed_in" and result.attempts == 0
    ex.sign_out("gmail", start_url=fixture_site.url("/home"))
    chooser = ex.sign_in(
        "gmail", username="bob@example.com",
        start_url=fixture_site.url("/login?mode=chooser"))
    assert chooser.status == "signed_in", chooser.to_dict()
    ex.sign_out("gmail", start_url=fixture_site.url("/home"))
    ambiguous = ex.sign_in(
        "gmail", start_url=fixture_site.url("/login?mode=chooser"))
    assert ambiguous.status == "needs_choice"
    assert set(ambiguous.accounts) == {"alice@example.com",
                                       "bob@example.com"}


def test_fixture_wrong_password_stops_and_locks(fixture_site,
                                                browser_surface):
    surface, _page = browser_surface
    profile, broker = broker_for(preset="limitless")
    handle = broker.store("instagram", "shreesh.fixture",
                          "definitely-wrong-pw",
                          origin=fixture_site.origin)
    before = fixture_site.login_posts
    ex = fixture_executor(fixture_site, surface, profile, broker)
    result = ex.sign_in("instagram",
                        start_url=fixture_site.url("/instagram"))
    assert result.status == "wrong_password", result.to_dict()
    assert result.attempts == 1
    assert fixture_site.login_posts == before + 1  # exactly one try
    assert broker.locked_seconds(handle) > 0
    # Second ask while locked: no further login POST.
    locked = ex.sign_in("instagram",
                        start_url=fixture_site.url("/instagram"))
    assert locked.status in ("locked", "wrong_password")
    assert fixture_site.login_posts == before + 1
    # Rotate to the real fixture password clears lockout; login works.
    broker.rotate(handle,
                  fixture_site.passwords["shreesh.fixture"])
    ok = ex.sign_in("instagram",
                    start_url=fixture_site.url("/instagram"))
    assert ok.status == "signed_in", ok.to_dict()


def test_fixture_2fa_captcha_expired_username_first(fixture_site,
                                                    browser_surface):
    surface, _page = browser_surface
    profile, broker = broker_for(preset="limitless")
    user = "alice@example.com"
    broker.store("gmail", user, fixture_site.passwords[user],
                 origin=fixture_site.origin)
    ex = fixture_executor(fixture_site, surface, profile, broker)
    for mode in ("twofactor", "captcha"):
        result = ex.sign_in(
            "gmail", start_url=fixture_site.url(f"/login?mode={mode}"))
        assert result.status == "human_lane", (mode, result.to_dict())
        assert result.whatsapp_flag is True
    expired = ex.sign_in(
        "gmail", start_url=fixture_site.url("/login?mode=expired"))
    assert expired.status == "signed_in", expired.to_dict()
    ex.sign_out("gmail", start_url=fixture_site.url("/home"))
    first = ex.sign_in(
        "gmail",
        start_url=fixture_site.url("/login?mode=username-first"))
    assert first.status == "signed_in", first.to_dict()


def test_fixture_phishing_page_refused(fixture_site, browser_surface):
    surface, _page = browser_surface
    profile, broker = broker_for(preset="limitless")
    broker.store("instagram", "shreesh.fixture",
                 fixture_site.passwords["shreesh.fixture"],
                 origin="https://instagram.com")
    # No extra_allowed_hosts: fixture origin is not instagram.com.
    ex = SignInExecutor(surface, broker, profile, settle_seconds=0.15)
    before = fixture_site.login_posts
    result = ex.sign_in("instagram",
                        start_url=fixture_site.url("/phish"))
    assert result.status == "phishing", result.to_dict()
    assert fixture_site.login_posts == before


# -- panel API ------------------------------------------------------------------
def test_panel_credential_api_and_signin_plan(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.profile.store import ProfileStore
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(profile=profile, store=store,
                       broker=CredentialBroker(profile,
                                               InMemoryBackend()))
    client = TestClient(create_jarvis_api(panel=panel))
    secret = "panel-fixture-pw-123"
    r = client.post("/api/panel/credentials", json={
        "service": "instagram", "username": "fixture.user",
        "secret": secret, "label": "personal"})
    assert r.status_code == 200, r.text
    handle = r.json()["handle"]
    assert handle["origin"] == "https://instagram.com"  # auto-bound
    assert secret not in r.text
    r = client.get("/api/panel/credentials")
    assert secret not in r.text
    row = r.json()["handles"][0]
    assert row["present"] is True and row["profile"] == "test-user"
    assert any(s["id"] == "gmail" for s in r.json()["services"])
    r = client.get(f"/api/panel/credentials/{handle['id']}/presence")
    assert r.json() == {"present": True, "locked_seconds": 0}
    r = client.post(f"/api/panel/credentials/{handle['id']}/rotate",
                    json={"secret": "rotated-pw-456"})
    assert r.status_code == 200 and "rotated-pw-456" not in r.text
    r = client.get("/api/panel/signin/plan",
                   params={"service": "instagram"})
    assert r.json()["saved_login"] is True
    assert r.json()["username"] == "fixture.user"
    r = client.post("/api/panel/signin",
                    json={"service": "instagram"})
    assert r.json()["status"] == "needs_surface"  # honest, VM no Chrome
    assert r.json()["whatsapp_flag"] is True
    # Conversation route: sign-in intent, no password ever echoed.
    out = panel.conversation.handle("log in to instagram")
    assert out["intent"] == "sign_in", out
    assert "rotated-pw-456" not in json.dumps(out, default=str)
    r = client.delete(f"/api/panel/credentials/{handle['id']}")
    assert r.json()["deleted"] is True


def test_stored_fact_question_routes_to_memory():
    """Defect found by hard task 1: 'when is the scholarship
    deadline?' fell through to a model/operator instead of memory."""
    from friday.conversation.parser import parse
    for text in ("when is the scholarship deadline?",
                 "what is the exam date",
                 "where is my interview"):
        parsed = parse(text)
        assert parsed.intent == "memory_ask", (text, parsed.intent)
    # Action questions still act.
    assert parse("open gmail and check mail").intent == "operator_task"
