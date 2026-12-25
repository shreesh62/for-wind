"""Audit signin14 holdouts: settle sleeps -> bounded polls.

Unseen stateful-surface scenarios proving: already-settled
costs ~no sleep, never-settles times out into the existing
honest classification within the old settle deadline, a stale
pre-action page is never re-clicked/misread as the outcome,
CAPTCHA stays human-lane, and wrong-password / chooser /
wrong-account states are not masked by the conversion.
"""
from __future__ import annotations

import os
import time

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

import pytest

from friday.human.perception import Element, Observation
from friday.profile.credentials import CredentialBroker, InMemoryBackend
from friday.profile.model import Profile
from friday.signin import SignInExecutor
from friday.signin import core as signin_core


def obs(text="", elements=(), url="https://www.instagram.com/",
        title="Instagram"):
    return Observation(surface="browser", title=title, url=url,
                       elements=tuple(elements), text=text)


def el(label, role="button", type_=""):
    return Element(ref=label[:8], role=role, name=label, text=label,
                   value="", attrs={"type": type_, "selector": ""})


USER = el("Username", role="input", type_="text")
PW = el("Password", role="input", type_="password")
LOGIN = el("Log in")
FORM = obs("Log in", [USER, PW, LOGIN])
HOME = obs("Home Search Explore Messages Profile fixture.user",
           [el("Sign out")])
CAPTCHA = obs("Verify you are human I'm not a robot",
              [el("I'm not a robot", role="input", type_="checkbox")])


class Surface:
    """Stateful page: observe() is idempotent; actions move it.

    click_map/open_map values are (queue, final): the queue is
    served by the next observes (stale/intermediate pages),
    then ``final`` sticks.  errors_on_click makes observe()
    raise that many times after the click (mid-navigation).
    """

    name = "browser"

    def __init__(self, page):
        self.page = page
        self.queue = []
        self.actions = []
        self.typed = {}
        self.click_map = {}
        self.open_map = {}
        self.errors = 0
        self.errors_on_click = {}
        self.observes = 0

    def observe(self):
        self.observes += 1
        if self.errors > 0:
            self.errors -= 1
            raise RuntimeError("page navigating")
        if self.queue:
            return self.queue.pop(0)
        return self.page

    def _apply(self, spec):
        if spec is None:
            return
        queue, final = spec
        self.queue = list(queue)
        self.page = final

    def open(self, target):
        self.actions.append(("open", target))
        self._apply(self.open_map.get(target,
                                      self.open_map.get("*")))

    def click(self, element):
        self.actions.append(("click", element.label))
        self.errors = self.errors_on_click.get(element.label, 0)
        self._apply(self.click_map.get(element.label))

    def type_text(self, element, text):
        self.actions.append(("type", element.label))
        self.typed[element.label] = text

    def press_key(self, key):
        self.actions.append(("key", key))
        self._apply(self.click_map.get(key))


def broker_for(service="instagram", username="fixture.user",
               origin="https://instagram.com"):
    profile = Profile(user_name="Owner", autonomy_preset="limitless")
    broker = CredentialBroker(profile, InMemoryBackend())
    handle = broker.store(service, username, "pw-fixture-123",
                          origin=origin)
    return profile, broker, handle


@pytest.fixture()
def slept(monkeypatch):
    calls = []
    real_sleep = time.sleep

    def recording(seconds):
        calls.append(seconds)
        real_sleep(seconds)

    # The executor passes sleep=time.sleep from its module, so
    # this monkeypatch point must keep working.
    monkeypatch.setattr(signin_core.time, "sleep", recording)
    return calls


def test_already_settled_submit_costs_no_sleep(slept):
    profile, broker, _ = broker_for()
    surface = Surface(FORM)
    surface.click_map["Log in"] = ([], HOME)
    started = time.monotonic()
    result = SignInExecutor(surface, broker, profile,
                            settle_seconds=0.35).sign_in("instagram")
    assert result.status == "signed_in", result.to_dict()
    assert result.attempts == 1
    assert slept == []                      # check-first, no settle
    assert time.monotonic() - started < 0.3


def test_stale_form_then_signed_in_not_wrong_password(slept):
    profile, broker, handle = broker_for()
    surface = Surface(FORM)
    # Two stale-form observes after submit, then home: a naive
    # check-first would call this wrong_password + lockout.
    surface.click_map["Log in"] = ([FORM, FORM], HOME)
    result = SignInExecutor(surface, broker, profile,
                            settle_seconds=0.35).sign_in("instagram")
    assert result.status == "signed_in", result.to_dict()
    assert broker.locked_seconds(handle) == 0
    assert surface.actions.count(("click", "Log in")) == 1


def test_never_settles_submit_times_out_honest_within_deadline(slept):
    profile, broker, handle = broker_for()
    surface = Surface(FORM)                 # submit changes nothing
    started = time.monotonic()
    result = SignInExecutor(surface, broker, profile,
                            settle_seconds=0.2).sign_in("instagram")
    elapsed = time.monotonic() - started
    assert result.status == "wrong_password", result.to_dict()
    assert result.attempts == 1
    assert surface.actions.count(("click", "Log in")) == 1
    assert broker.locked_seconds(handle) == pytest.approx(30, abs=1)
    assert 0.19 <= elapsed < 1.0            # full settle, no more
    # Recorded sleep total is load-sensitive (each poll/sleep
    # overshoots real time under load, so fewer sleeps fit the
    # deadline); elapsed above is the invariant. Sleep must
    # still happen and never exceed the settle budget.
    assert 0 < sum(slept) <= 0.2 + 0.06


def test_captcha_after_submit_still_human_lane(slept):
    profile, broker, _ = broker_for()
    surface = Surface(FORM)
    surface.click_map["Log in"] = ([FORM], CAPTCHA)  # delayed wall
    result = SignInExecutor(surface, broker, profile,
                            settle_seconds=0.35).sign_in("instagram")
    assert result.status == "human_lane", result.to_dict()
    assert result.human_needed is True
    assert result.whatsapp_flag is True
    assert result.attempts == 1
    assert surface.actions.count(("click", "Log in")) == 1


def test_wrong_password_marker_not_masked(slept):
    profile, broker, handle = broker_for()
    surface = Surface(FORM)
    bad = obs("Sorry, your password was incorrect. Log in",
              [USER, PW, LOGIN])
    surface.click_map["Log in"] = ([], bad)
    result = SignInExecutor(surface, broker, profile,
                            settle_seconds=0.35).sign_in("instagram")
    assert result.status == "wrong_password", result.to_dict()
    assert slept == []                      # met on first check
    assert broker.locked_seconds(handle) == pytest.approx(30, abs=1)


def _gmail_chooser():
    return obs("Choose an account alice@example.com bob@example.com",
               [el("alice@example.com"), el("bob@example.com")],
               url="https://accounts.google.com/", title="Sign in")


def _gmail_home(who):
    return obs(f"Inbox Compose Search mail {who}", [el("Sign out")],
               url="https://mail.google.com/", title="Gmail")


def test_chooser_stale_page_not_reclicked_exact_account(slept):
    profile, broker, _ = broker_for(
        "gmail", "bob@example.com", "https://mail.google.com")
    chooser = _gmail_chooser()
    surface = Surface(chooser)
    # Re-opening redirects back to the identical chooser (full
    # settle elapses), then the click lands after two stale
    # chooser observes.  Exactly one account click either way.
    surface.click_map["bob@example.com"] = (
        [chooser, chooser], _gmail_home("bob@example.com"))
    started = time.monotonic()
    result = SignInExecutor(surface, broker, profile,
                            settle_seconds=0.25).sign_in(
        "gmail", username="bob@example.com")
    assert result.status == "signed_in", result.to_dict()
    assert surface.actions.count(("click", "bob@example.com")) == 1
    assert [a for a in surface.actions if a[0] == "click"] == [
        ("click", "bob@example.com")]
    # Identical redirect-back kept the old minimum window.
    assert time.monotonic() - started >= 0.24


def test_chooser_without_exact_match_not_clicked(slept):
    profile, broker, _ = broker_for(
        "gmail", "carol@example.com", "https://mail.google.com")
    surface = Surface(_gmail_chooser())
    result = SignInExecutor(surface, broker, profile,
                            settle_seconds=0.15).sign_in(
        "gmail", username="carol@example.com")
    assert result.status == "needs_choice", result.to_dict()
    assert [a for a in surface.actions if a[0] == "click"] == []


def test_chooser_landing_wrong_account_not_masked(slept):
    profile, broker, _ = broker_for(
        "gmail", "bob@example.com", "https://mail.google.com")
    surface = Surface(_gmail_chooser())
    surface.click_map["bob@example.com"] = (
        [], _gmail_home("alice@example.com"))
    result = SignInExecutor(surface, broker, profile,
                            settle_seconds=0.15).sign_in(
        "gmail", username="bob@example.com")
    assert result.status == "wrong_account", result.to_dict()


def test_open_never_settles_unknown_honest(slept):
    profile, broker, _ = broker_for()
    blank = obs("", [], url="https://www.instagram.com/",
                title="")
    surface = Surface(blank)
    started = time.monotonic()
    result = SignInExecutor(surface, broker, profile,
                            settle_seconds=0.2).sign_in(
        "instagram", start_url="https://www.instagram.com/")
    elapsed = time.monotonic() - started
    assert result.status == "unknown", result.to_dict()
    assert result.human_needed is True and result.attempts == 0
    assert surface.typed == {}
    assert 0.19 <= elapsed < 1.0


def test_transient_observe_errors_then_signed_in(slept):
    profile, broker, _ = broker_for()
    surface = Surface(FORM)
    surface.click_map["Log in"] = ([], HOME)
    surface.errors_on_click["Log in"] = 2   # mid-navigation reads
    result = SignInExecutor(surface, broker, profile,
                            settle_seconds=0.35).sign_in("instagram")
    assert result.status == "signed_in", result.to_dict()


def test_observe_always_failing_after_submit_raises_not_fakes(slept):
    profile, broker, _ = broker_for()
    surface = Surface(FORM)
    surface.click_map["Log in"] = ([], HOME)
    surface.errors_on_click["Log in"] = 99
    with pytest.raises(RuntimeError, match="page navigating"):
        SignInExecutor(surface, broker, profile,
                       settle_seconds=0.1).sign_in("instagram")


def test_username_first_delayed_password_page_next_once(slept):
    profile, broker, _ = broker_for(
        "gmail", "alice@example.com", "https://accounts.google.com")
    user_form = obs("Sign in Email Next",
                    [el("Email", role="input", type_="email"),
                     el("Next")],
                    url="https://accounts.google.com/signin",
                    title="Sign in")
    pw_form = obs("Welcome alice@example.com Password Next",
                  [PW, el("Next")],
                  url="https://accounts.google.com/signin",
                  title="Sign in")
    surface = Surface(user_form)
    surface.click_map["Next"] = ([user_form, user_form], pw_form)
    result = SignInExecutor(surface, broker, profile,
                            settle_seconds=0.35).sign_in("gmail")
    # Password page reached and injected; the same Next button
    # then submits to the (unchanged) password page, which must
    # time out honestly rather than report signed-in.
    assert result.attempts == 1, result.to_dict()
    assert result.status == "wrong_password", result.to_dict()
    assert surface.actions.count(("type", "Password")) == 1
    assert surface.actions.count(("click", "Next")) == 2


def test_sign_out_menu_delayed_then_logged_out(slept):
    profile, broker, _ = broker_for()
    signed = obs("Home Search Explore Messages Profile fixture.user",
                 [el("Profile")])
    menu_open = obs(
        "Home Search Explore Messages Profile fixture.user",
        [el("Profile"), el("Sign out")])
    surface = Surface(signed)
    surface.click_map["Profile"] = ([signed, signed], menu_open)
    surface.click_map["Sign out"] = ([], FORM)
    result = SignInExecutor(surface, broker, profile,
                            settle_seconds=0.35).sign_out("instagram")
    assert result.status == "logged_out", result.to_dict()
    assert surface.actions.count(("click", "Profile")) == 1
    assert surface.actions.count(("click", "Sign out")) == 1


def test_sign_out_never_transitions_unknown_honest(slept):
    profile, broker, _ = broker_for()
    surface = Surface(HOME)                 # sign-out click no-ops
    started = time.monotonic()
    result = SignInExecutor(surface, broker, profile,
                            settle_seconds=0.2).sign_out("instagram")
    elapsed = time.monotonic() - started
    assert result.status == "unknown", result.to_dict()
    assert result.human_needed is True
    assert 0.19 <= elapsed < 1.0


def test_settle_zero_single_check_both_ways(slept):
    profile, broker, _ = broker_for()
    surface = Surface(FORM)
    surface.click_map["Log in"] = ([], HOME)
    result = SignInExecutor(surface, broker, profile,
                            settle_seconds=0).sign_in("instagram")
    assert result.status == "signed_in" and slept == []

    profile, broker, _ = broker_for()
    surface = Surface(FORM)
    result = SignInExecutor(surface, broker, profile,
                            settle_seconds=0).sign_in("instagram")
    assert result.status == "wrong_password" and slept == []


def test_no_fixed_settle_sleeps_remain():
    import pathlib
    src = pathlib.Path(signin_core.__file__).read_text(
        encoding="utf-8")
    assert "time.sleep(self.settle)" not in src
    assert src.count("self._settle_poll(") == 11
