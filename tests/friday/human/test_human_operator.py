"""Golden tasks for the human operator, on fixture surfaces.

No real Gmail login, no connectors: fake pages that behave like the
real sites' structure. Gmail compose/search, Maps search, an unseen
site, routine replay, layout-change repair, kill switch, toggles.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from friday.human import BrowserSurface, Element, HumanOperator, KillSwitch, Observation, RoutineStep, RoutineStore, SurfaceUnavailable, diff
from friday.human.perception import observation_from_dom  # noqa: E402
from friday.profile import Profile, ProfileGate  # noqa: E402


def el(ref, role, name, text="", value=""):
    return Element(ref=ref, role=role, name=name, text=text, value=value)


class FakeSite:
    """State-machine surface: pages dict url->(title, elements, text),
    click transitions by element name, typed values remembered."""

    name = "browser"

    def __init__(self, pages, transitions):
        self.pages = pages
        self.transitions = transitions  # (url, click_name) -> url
        self.url = "about:blank"
        self.values = {}
        self.actions = []

    def observe(self):
        title, elements, text = self.pages.get(
            self.url, ("Blank", [], ""))
        els = tuple(
            Element(e.ref, e.role, e.name, e.text,
                    self.values.get(e.name, e.value), e.enabled)
            for e in elements)
        return Observation("browser", title, self.url, els,
                           text + " " + " ".join(self.values.values()),
                           source="fake")

    def open(self, target):
        self.actions.append(("open", target))
        self.url = target

    def click(self, element):
        self.actions.append(("click", element.label))
        nxt = self.transitions.get((self.url, element.label))
        if nxt:
            self.url = nxt

    def type_text(self, element, text):
        self.actions.append(("type", element.label if element else "",
                             text))
        if element is not None:
            self.values[element.name] = text

    def press_key(self, key):
        self.actions.append(("key", key))
        nxt = self.transitions.get((self.url, f"key:{key}"))
        if nxt:
            self.url = nxt

    def scroll(self, direction="down", amount=3):
        self.actions.append(("scroll", direction))

    def screenshot(self):
        return "fake-shot"


def gmail_site(compose_label="Compose"):
    pages = {
        "https://mail.google.com": (
            "Inbox - Gmail",
            [el("e1", "button", compose_label),
             el("e2", "textbox", "Search mail"),
             el("e3", "link", "Inbox")],
            "Inbox Primary Promotions"),
        "gmail/compose": (
            "New Message - Gmail",
            [el("e1", "textbox", "Recipients"),
             el("e2", "textbox", "Subject"),
             el("e3", "button", "Send")],
            "New Message"),
        "gmail/sent": ("Inbox - Gmail",
                       [el("e1", "button", compose_label)],
                       "Inbox Message sent"),
        "gmail/search": ("Search results - Gmail",
                         [el("e1", "link", "Invoice from Acme")],
                         "Invoice from Acme"),
    }
    transitions = {
        ("https://mail.google.com", compose_label): "gmail/compose",
        ("gmail/compose", "Send"): "gmail/sent",
        ("https://mail.google.com", "key:Enter"): "gmail/search",
    }
    return FakeSite(pages, transitions)


def operator(surface, tmp_path, preset="limitless", **kw):
    profile = Profile(user_name="Test", autonomy_preset=preset)
    return HumanOperator(surface, ProfileGate(profile),
                         routines=RoutineStore(tmp_path),
                         pace_seconds=0, sleeper=lambda s: None, **kw)


# ------------------------------------------------------------------ golden
def test_golden_gmail_compose_and_send(tmp_path):
    site = gmail_site()
    op = operator(site, tmp_path)
    result = op.run("email Acme about invoice", "email", [
        RoutineStep("open", "https://mail.google.com", expect="Inbox"),
        RoutineStep("click", "Compose", expect="New Message"),
        RoutineStep("type", "Recipients", text="a@acme.example"),
        RoutineStep("type", "Subject", text="Invoice"),
        RoutineStep("click", "Send", expect="Message sent"),
    ], preapproved=True)  # exact approval: send is hard-floor
    assert result.ok, result.detail
    assert all(s.evidence for s in result.steps)
    # Learned routine recorded in profile for instant replay.
    assert op.routines.get("email Acme about invoice") is not None


def test_golden_gmail_search(tmp_path):
    site = gmail_site()
    op = operator(site, tmp_path)
    result = op.run("find invoice mail", "email", [
        RoutineStep("open", "https://mail.google.com", expect="Inbox"),
        RoutineStep("type", "Search mail", text="invoice"),
        RoutineStep("key", "Enter", expect="Invoice from Acme"),
    ])
    assert result.ok, result.detail


def test_golden_maps_search(tmp_path):
    pages = {
        "https://maps.google.com": (
            "Google Maps", [el("e1", "textbox", "Search Google Maps")],
            "Google Maps"),
        "maps/results": (
            "Thane - Google Maps",
            [el("e1", "link", "Thane Station")],
            "Thane Station Directions"),
    }
    site = FakeSite(pages, {("https://maps.google.com", "key:Enter"):
                            "maps/results"})
    op = operator(site, tmp_path)
    result = op.run("directions to Thane station", "browser", [
        RoutineStep("open", "https://maps.google.com", expect="Maps"),
        RoutineStep("type", "Search Google Maps", text="Thane Station"),
        RoutineStep("key", "Enter", expect="Directions"),
    ])
    assert result.ok, result.detail


def test_golden_unseen_site_generalisation(tmp_path):
    # A site JARVIS has never seen: same perceive-act-verify loop.
    pages = {
        "https://college.example/portal": (
            "Student Portal",
            [el("e1", "button", "Download Hall Ticket"),
             el("e2", "textbox", "Batch Number")],
            "Student Portal"),
        "portal/ticket": ("Hall Ticket",
                          [el("e1", "link", "Print")],
                          "Hall Ticket Seat 42"),
    }
    site = FakeSite(pages, {
        ("https://college.example/portal", "Download Hall Ticket"):
        "portal/ticket"})
    # Batch Number, not Roll Number: crazy281 made
    # identity numbers human-lane, never routine-typed.
    op = operator(site, tmp_path)
    result = op.run("download hall ticket", "browser", [
        RoutineStep("open", "https://college.example/portal",
                    expect="Student Portal"),
        RoutineStep("type", "Batch Number", text="42"),
        RoutineStep("click", "Download Hall Ticket",
                    expect="Seat 42"),
    ])
    assert result.ok, result.detail


def test_routine_replay_is_fast_and_verified(tmp_path):
    site = gmail_site()
    op = operator(site, tmp_path)
    steps = [RoutineStep("open", "https://mail.google.com",
                         expect="Inbox"),
             RoutineStep("click", "Compose", expect="New Message")]
    assert op.run("open compose", "email", steps).ok
    site.url = "about:blank"
    replay = op.run("open compose", "email")   # no steps: routine replay
    assert replay.ok and replay.via_routine
    routine = op.routines.get("open compose")
    assert routine.successes == 2
    assert routine.failures == 0
    assert routine.valid is True


def test_layout_change_repair_fuzzy_then_replan(tmp_path):
    # Button renamed Compose -> Compse: substring fails, fuzzy repair finds it.
    site = gmail_site(compose_label="Compse")
    op = operator(site, tmp_path)
    result = op.run("compose mail", "email", [
        RoutineStep("open", "https://mail.google.com", expect="Inbox"),
        RoutineStep("click", "Compose", expect="New Message"),
    ])
    assert result.ok, result.detail
    assert result.steps[1].repaired


def test_routine_invalidates_after_repeated_failure(tmp_path):
    site = gmail_site()
    op = operator(site, tmp_path)
    steps = [RoutineStep("open", "https://mail.google.com",
                         expect="Inbox")]
    assert op.run("check inbox", "email", steps).ok
    site.pages["https://mail.google.com"] = ("Error", [], "down")
    for _ in range(2):
        assert not op.run("check inbox", "email").ok
    assert op.routines.get("check inbox") is None  # invalidated


def test_kill_switch_stops_mid_task(tmp_path):
    site = gmail_site()
    kill = KillSwitch()
    op = operator(site, tmp_path, kill=kill)
    orig_click = site.click

    def click_and_kill(element):
        orig_click(element)
        kill.trip()
    site.click = click_and_kill
    result = op.run("compose", "email", [
        RoutineStep("open", "https://mail.google.com", expect="Inbox"),
        RoutineStep("click", "Compose", expect="New Message"),
        RoutineStep("click", "Send", expect="Message sent"),
    ])
    assert result.status == "killed" and not result.ok


def test_toggle_off_denies_and_ask_needs_approval(tmp_path):
    site = gmail_site()
    profile = Profile(user_name="Test", autonomy_preset="cautious")
    profile.set_enabled("email", False)
    op = HumanOperator(site, ProfileGate(profile), pace_seconds=0,
                       sleeper=lambda s: None)
    denied = op.run("check mail", "email",
                    [RoutineStep("open", "https://mail.google.com")])
    assert denied.status == "denied" and site.actions == []

    profile.set_enabled("email", True)   # cautious email = ASK
    op2 = HumanOperator(site, ProfileGate(profile), pace_seconds=0,
                        sleeper=lambda s: None)
    asked = op2.run("check mail", "email",
                    [RoutineStep("open", "https://mail.google.com")])
    assert asked.status == "needs_approval" and site.actions == []


def test_observation_bound_stale_target_fails_honestly(tmp_path):
    site = gmail_site()
    op = operator(site, tmp_path)
    result = op.run("click nothing", "browser", [
        RoutineStep("open", "https://mail.google.com", expect="Inbox"),
        RoutineStep("click", "Nonexistent Button", expect="Whatever"),
    ])
    assert not result.ok and result.status == "failed"
    assert "Nonexistent" in result.steps[1].evidence


# --------------------------------------------------------------- perception
def test_dom_snapshot_parsing_and_diff():
    obs = observation_from_dom({
        "title": "Inbox", "url": "https://mail.google.com",
        "text": "Inbox Compose",
        "elements": [{"ref": "e0", "role": "button", "name": "Compose",
                      "selector": "#compose"}]})
    assert obs.find("compose").attrs["selector"] == "#compose"
    assert obs.layout_hash
    other = observation_from_dom({
        "title": "Sent", "url": "https://mail.google.com/sent",
        "text": "Sent", "elements": []})
    d = diff(obs, other)
    assert d.changed and d.title_changed and "compose" in d.disappeared


def test_browser_surface_with_fake_page():
    class FakePage:
        def is_closed(self):
            return False

        def evaluate(self, js):
            return {"title": "T", "url": "https://x.example",
                    "text": "Hello",
                    "elements": [{"ref": "e0", "role": "button",
                                  "name": "Go", "selector": "#go"}]}

        def goto(self, url, wait_until=None):
            self.url = url
    surface = BrowserSurface(FakePage())
    obs = surface.observe()
    found = obs.find("Go")
    assert found is not None
    assert (found.role, found.name, found.enabled) == \
        ("button", "Go", True)
    assert found.attrs["selector"] == "#go"
    with pytest.raises(SurfaceUnavailable):
        BrowserSurface().observe()


def test_panel_operator_api_and_orb(tmp_path, monkeypatch):
    monkeypatch.setenv("FRIDAY_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    from fastapi.testclient import TestClient
    from friday.api.app import create_friday_api
    from friday.api.routes.panel import PanelState
    from friday.profile import (CredentialBroker, InMemoryBackend,
                                ProfileStore)
    profile = Profile(user_name="Test", autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(profile=profile, store=store,
                       broker=CredentialBroker(profile, InMemoryBackend()),
                       surface=gmail_site())
    with TestClient(create_friday_api(api_key="", panel=panel)) as c:
        r = c.post("/api/panel/operator/run", json={
            "goal": "check inbox", "toggle": "email",
            "steps": [{"action": "open",
                       "target": "https://mail.google.com",
                       "expect": "Inbox"}]})
        assert r.status_code == 200 and r.json()["status"] == "done"
        assert c.get("/api/panel/orb").json()["state"] == "idle"
        routines = c.get("/api/panel/routines").json()["routines"]
        assert any(x["goal_key"] == "check inbox" for x in routines)
        # Fast path now executes through the operator on the surface.
        r = c.post("/api/panel/command", json={"text": "open gmail"})
        assert r.json()["path"] == "fast"
        assert r.json()["operator"]["ok"] is True
        assert c.post("/api/panel/kill").json()["killed"] is True
        assert c.post("/api/panel/kill/reset").json()["killed"] is False


def test_evidence_prefix_does_not_bypass_expect(tmp_path):
    """Full-gate audit 2026-12-21: browser navigated to a login
    wall; surface read-back ("evidence: navigated") must not
    pass an expect="Inbox" step."""
    class LoginWall(FakeSite):
        def open(self, target):
            self.actions.append(("open", target))
            self.url = "https://accounts.google.com/"
            return f"evidence: browser navigated to {target}"
    pages = {"https://accounts.google.com/": (
        "Sign in", [el("e1", "textbox", "Email")],
        "Sign in to continue")}
    op = operator(LoginWall(pages, {}), tmp_path)
    result = op.run("open gmail", "email", [
        RoutineStep("open", "https://mail.google.com",
                    expect="Inbox")])
    assert not result.ok
    assert "Inbox" in result.detail
