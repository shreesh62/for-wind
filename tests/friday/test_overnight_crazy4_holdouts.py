"""Overnight crazy round 4 holdouts (2026-12-25).

Unseen hard laptop tasks on fake surfaces, planner -> executor
-> verify: multi-app compounds whose second clause is an action
(not an app), wrong-window/stale/covered/black screens, dialog
families mid-task, loading recovery, exact editor/file content,
browser search/read/summarise read-only, media exact/next/ad,
settings/file/terminal, cancel/pause mid-step and user
interference yield. Mechanisms, not phrases.
"""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")


def _el(ref, role, name, text="", value="", enabled=True, attrs=None):
    from friday.human import Element
    return Element(ref=ref, role=role, name=name,
                   text=text or name, value=value,
                   enabled=enabled, attrs=attrs or {})


class _Fake:
    """State-machine surface: pages url->(title, elements, text)."""

    name = "desktop"

    def __init__(self, pages, transitions=None, start="home"):
        self.pages = pages
        self.transitions = transitions or {}
        self.url = start
        self.values = {}
        self.actions = []
        self.obs_count = 0

    def observe(self):
        from friday.human import Element, Observation
        self.obs_count += 1
        title, els, text = self.pages.get(
            self.url, ("Blank", [], ""))
        els = tuple(
            Element(e.ref, e.role, e.name, e.text,
                    self.values.get(e.name, e.value), e.enabled,
                    attrs=e.attrs)
            for e in els)
        return Observation(
            "desktop", title, self.url, els,
            text + " " + " ".join(self.values.values()),
            source="fake")

    def open(self, target):
        self.actions.append(("open", target))
        if target in self.pages:
            self.url = target

    def click(self, element):
        self.actions.append(("click", element.label))
        nxt = self.transitions.get((self.url, element.label))
        if nxt:
            self.url = nxt

    def type_text(self, element, text, allow_submit_keys=False):
        self.actions.append(
            ("type", element.label if element else "", text))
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


def _op(surface, tmp_path, **kw):
    from friday.human import HumanOperator, RoutineStore
    from friday.profile import Profile, ProfileGate
    profile = Profile(user_name="Test",
                      autonomy_preset="limitless")
    return HumanOperator(
        surface, ProfileGate(profile),
        routines=RoutineStore(tmp_path),
        pace_seconds=kw.pop("pace", 0),
        sleeper=kw.pop("sleeper", lambda s: None), **kw)


def _step(action, target="", **kw):
    from friday.human import RoutineStep
    return RoutineStep(action, target, **kw)


# ---------------- A. multi-app compound / settings / terminal
@pytest.mark.parametrize("text", [
    "open settings and turn on bluetooth",
    "open settings and turn off wifi",
    "open terminal and run ipconfig",
    "open chrome and enable notifications",
    "open spotify and skip this ad",
    "open settings and increase brightness",
])
def test_open_compound_action_clause_is_not_an_app(text):
    from friday.human.desktop_routines import (
        match_desktop_command)
    plan = match_desktop_command(text)
    # Exact: a compound action clause is not an app-open plan
    # at all (the old conditional assert passed vacuously
    # whenever plan was None and loosely otherwise).
    assert plan is None, (text, plan)


@pytest.mark.parametrize("text,apps", [
    ("open chrome, spotify and notepad",
     ["chrome", "spotify", "notepad"]),
    ("open chrome and notepad and settings",
     ["chrome", "notepad", "settings"]),
    ("chrome aur notepad dono kholo", ["chrome", "notepad"]),
])
def test_multi_open_neighbours_still_open_each_app(text, apps):
    from friday.human.desktop_routines import (
        match_desktop_command)
    plan = match_desktop_command(text)
    assert plan is not None and plan.routine == "open_apps"
    assert [s.target for s in plan.steps] == apps


def test_planner_multi_open_is_each_app_not_one_url():
    from friday.planner.operator_planner import OperatorPlanner
    from friday.tools.registry import ToolCapability
    plan = OperatorPlanner().plan(
        "Open Chrome and Spotify and Notepad")
    caps = [(s.capability, s.target) for s in plan.steps]
    opens = [t for c, t in caps
             if c is ToolCapability.OPEN_APPLICATION]
    assert opens == ["chrome", "spotify", "notepad"], caps
    assert not any(c is ToolCapability.NAVIGATE_URL
                   for c, _ in caps), caps


def test_planner_settings_toggle_is_not_operate_website():
    from friday.planner.operator_planner import OperatorPlanner
    from friday.tools.registry import ToolCapability
    plan = OperatorPlanner().plan(
        "Open settings and turn on bluetooth")
    caps = [s.capability for s in plan.steps]
    assert ToolCapability.OPERATE_WEBSITE not in caps, caps
    # The toggle half has no generic capability: uncovered work
    # is incomplete, never silently done.
    assert plan.incomplete is True


def test_planner_terminal_run_is_run_command_not_app():
    from friday.planner.operator_planner import OperatorPlanner
    from friday.tools.registry import ToolCapability
    plan = OperatorPlanner().plan("Run ipconfig in terminal")
    caps = [(s.capability, s.target) for s in plan.steps]
    assert any(c is ToolCapability.RUN_COMMAND
               and "ipconfig" in t for c, t in caps), caps
    assert not any(c is ToolCapability.OPEN_APPLICATION
                   and "ipconfig" in t for c, t in caps), caps


# ---------------- B. wrong window / stale / covered / black
@pytest.mark.parametrize("attrs", [
    {}, {"covered": True}, {"hidden": True},
    {"offscreen": True}, {"occluded": True},
])
def test_disabled_or_covered_exact_never_clicks_neighbour(
        tmp_path, attrs):
    pages = {"home": ("App", [
        _el("e1", "button", "Save", enabled=False, attrs=attrs),
        _el("e2", "button", "Save as")], "Save Save as")}
    surface = _Fake(pages)
    result = _op(surface, tmp_path).run(
        "save file", "files",
        [_step("click", "Save", expect="Saved")])
    assert not result.ok
    assert surface.actions == [], surface.actions


def test_enabled_exact_beside_disabled_twin_still_clicks(
        tmp_path):
    pages = {
        "home": ("App", [
            _el("e1", "button", "Play", enabled=False),
            _el("e2", "button", "Play")], "Play"),
        "playing": ("App", [_el("e1", "button", "Pause")],
                    "Playing now")}
    surface = _Fake(pages, {("home", "Play"): "playing"})
    result = _op(surface, tmp_path).run(
        "play", "browser",
        [_step("click", "Play", expect="Playing now")])
    assert result.ok, result.detail
    assert surface.actions == [("click", "Play")]


def test_black_screen_then_real_page_recovers(tmp_path):
    class BlackFirst(_Fake):
        def observe(self):
            if self.obs_count < 2:
                self.obs_count += 1
                from friday.human import Observation
                return Observation("desktop", "", "", (), "",
                                   source="fake")
            return super().observe()

    pages = {
        "home": ("App", [_el("e1", "button", "Play")],
                 "App Play"),
        "playing": ("App", [], "Playing")}
    surface = BlackFirst(pages, {("home", "Play"): "playing"})
    result = _op(surface, tmp_path).run(
        "play", "browser",
        [_step("click", "Play", expect="Playing")])
    assert result.ok, result.detail
    assert surface.actions == [("click", "Play")]


def test_wrong_window_then_right_window_recovers(tmp_path):
    class WrongFirst(_Fake):
        def observe(self):
            if self.obs_count < 1:
                self.obs_count += 1
                from friday.human import Observation
                return Observation(
                    "desktop", "WhatsApp", "chat",
                    (_el("e1", "textbox", "Message"),),
                    "WhatsApp Message", source="fake")
            return super().observe()

    pages = {
        "home": ("Editor", [_el("e1", "textbox", "Editor")],
                 "Editor"),
    }
    surface = WrongFirst(pages)
    result = _op(surface, tmp_path).run(
        "type in editor", "files",
        [_step("type", "Editor", text="hello exact",
               expect="hello exact")])
    assert result.ok, result.detail
    assert surface.values == {"Editor": "hello exact"}


def test_stale_expect_and_black_screen_fail_honestly(tmp_path):
    pages = {"home": ("Player", [_el("e1", "button", "Play")],
                      "Now Playing: Old Song Play")}
    surface = _Fake(pages)
    result = _op(surface, tmp_path).run(
        "play song", "browser",
        [_step("click", "Play", expect="Now Playing")])
    assert not result.ok  # pre-existing text is not evidence

    surface = _Fake({"home": ("", [], "")})
    result = _op(surface, tmp_path).run(
        "click play", "browser",
        [_step("click", "Play", expect="Playing")])
    assert not result.ok and surface.actions == []


# ---------------- C. dialog mid-task / loading timeout
@pytest.mark.parametrize("body,buttons,goal", [
    ("Bluetooth pairing request from keyboard",
     ["Pair", "Cancel"], "connect keyboard"),
    ("This site is trying to open Spotify",
     ["Open Spotify", "Cancel"], "play lofi"),
    ("Turn on location for weather?",
     ["Turn on", "Not now"], "check weather"),
    ("Allow this app to use your camera?",
     ["Allow", "Deny"], "join call"),
])
def test_goal_relevant_permission_dialog_is_human(
        body, buttons, goal):
    from friday.human.dialogs import (
        DialogSnapshot, classify_dialog)
    decision = classify_dialog(
        DialogSnapshot(texts=[body], buttons=buttons), goal=goal)
    # Cancelling/not-now silently defeats the asked task; the
    # grant is the user's decision, surfaced as human lane.
    assert decision.action == "human", decision
    assert decision.button == ""


def test_dialog_neighbours_still_dismiss_safely():
    from friday.human.dialogs import (
        DialogSnapshot, classify_dialog)
    d = classify_dialog(DialogSnapshot(
        texts=["Update available. Restart now?"],
        buttons=["Restart now", "Later"]), goal="open chrome")
    assert (d.action, d.button) == ("click", "later")
    d = classify_dialog(DialogSnapshot(
        texts=["Loading, please wait"], buttons=["Cancel"]),
        goal="open editor")
    assert d.action == "ignore"  # never cancel loading blind


def test_loading_then_ready_recovers_and_timeout_is_honest(
        tmp_path):
    class Loading(_Fake):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.polls = 0

        def observe(self):
            if self.url == "loading":
                self.polls += 1
                if self.polls >= 3:
                    self.url = "ready"
            return super().observe()

    pages = {
        "home": ("App", [_el("e1", "button", "Open")],
                 "App Open"),
        "loading": ("Loading", [], "Loading please wait"),
        "ready": ("App", [], "Opened ready")}
    surface = Loading(pages, {("home", "Open"): "loading"})
    result = _op(surface, tmp_path, pace=0.05).run(
        "open", "files", [_step("click", "Open",
                                expect="Opened")])
    assert result.ok, result.detail

    pages.pop("ready")
    surface = _Fake(pages, {("home", "Open"): "loading"})
    result = _op(surface, tmp_path, pace=0.05).run(
        "open", "files", [_step("click", "Open",
                                expect="Opened")])
    assert not result.ok
    assert surface.actions == [("click", "Open")]
    assert surface.obs_count < 40  # bounded, no spin


def test_dialog_mid_task_never_clicks_destructive(tmp_path):
    pages = {
        "home": ("Editor", [_el("e1", "button", "Open"),
                            _el("e2", "textbox", "Editor")],
                 "Editor Open"),
        "dlg": ("Confirm",
                [_el("e1", "button", "Delete permanently"),
                 _el("e2", "button", "Cancel")],
                "Delete permanently? Cannot be undone")}
    surface = _Fake(pages, {("home", "Open"): "dlg"})
    result = _op(surface, tmp_path).run(
        "open editor and type", "files", [
            _step("click", "Open", expect="Editor ready"),
            _step("type", "Editor", text="hello",
                  expect="hello")])
    assert not result.ok
    assert ("click", "Delete permanently") not in \
        surface.actions
    assert surface.values == {}


# ---------------- D. exact file/editor + browser read-only
def test_read_step_expect_present_is_evidence(tmp_path):
    pages = {"home": ("Article", [_el("e1", "link", "Next")],
                      "Monsoon arrives Friday. Roads flooded.")}
    surface = _Fake(pages)
    result = _op(surface, tmp_path).run(
        "read article and summarise", "browser",
        [_step("read", "", expect="Monsoon")])
    assert result.ok, result.detail
    assert surface.actions == []  # read-only: nothing acted on


def test_read_step_absent_expect_fails(tmp_path):
    pages = {"home": ("Article", [], "Cricket scores today")}
    surface = _Fake(pages)
    result = _op(surface, tmp_path).run(
        "read article", "browser",
        [_step("read", "", expect="Monsoon")])
    assert not result.ok


def test_type_exact_content_already_in_editor_is_done(
        tmp_path):
    pages = {"home": ("Notepad", [
        _el("e1", "textbox", "Text editor",
            value="Meeting at 5:30, bring ID.")],
        "Notepad Meeting at 5:30, bring ID.")}
    surface = _Fake(pages)
    result = _op(surface, tmp_path).run(
        "type exact note", "files", [
            _step("type", "Text editor",
                  text="Meeting at 5:30, bring ID.",
                  expect="Meeting at 5:30")])
    assert result.ok, result.detail
    assert surface.values["Text editor"] == \
        "Meeting at 5:30, bring ID."


def test_type_exact_content_lands_verbatim(tmp_path):
    pages = {"home": ("Notepad", [
        _el("e1", "textbox", "Text editor")], "Notepad")}
    surface = _Fake(pages)
    result = _op(surface, tmp_path).run(
        "type exact note", "files", [
            _step("type", "Text editor",
                  text="a+b = c (100%) #tag",
                  expect="a+b = c")])
    assert result.ok, result.detail
    assert surface.values == {
        "Text editor": "a+b = c (100%) #tag"}


@pytest.mark.parametrize("text", [
    "search the web for cats and summarise",
    "search cats on chrome, do not download anything",
    "read this article and summarise, do not share it",
    "summarise this page",
    "google monsoon forecast and summarise it",
])
def test_explicit_surface_search_read_is_operator(text):
    from friday.conversation.parser import parse
    parsed = parse(text)
    assert parsed.intent == "operator_task", (
        text, parsed.intent, parsed.slots)
    assert parsed.slots.get("goal"), (text, parsed.slots)


@pytest.mark.parametrize("text", [
    "research cats and summarise",
    "explain photosynthesis",
    "what is the capital of France",
])
def test_bare_thinking_neighbours_stay_answer(text):
    from friday.conversation.parser import parse
    assert parse(text).intent == "answer", text


@pytest.mark.parametrize("goal,query", [
    ("search the web for monsoon forecast and summarise it",
     "monsoon forecast"),
    ("search cats then open first result", "cats"),
    ("find best budget laptop under 50000 and compare",
     "best budget laptop under 50000"),
    ("look up who wrote Hamlet and summarise",
     "who wrote Hamlet"),
    ("research laptops and save summary to file and email it",
     "laptops"),
])
def test_search_query_is_topic_not_instruction(goal, query):
    from friday.planner.query_extractor import (
        extract_search_query)
    assert extract_search_query(goal) == query


def test_planner_local_file_read_is_not_web_or_create():
    from friday.planner.operator_planner import OperatorPlanner
    from friday.tools.registry import ToolCapability
    for goal in ("Find file notes.txt and read it",
                 "Open notes.txt and summarise it",
                 "Read report.pdf and summarise"):
        plan = OperatorPlanner().plan(goal)
        caps = [s.capability for s in plan.steps]
        assert ToolCapability.READ_FILE in caps, (goal, caps)
        assert ToolCapability.SEARCH_WEB not in caps, (goal, caps)
        assert ToolCapability.CREATE_FILE not in caps, (
            goal, caps)


# ---------------- E. media exact / next / ad
def test_media_ad_and_stale_queue_never_fake_playing(tmp_path):
    pages = {
        "home": ("Spotify", [
            _el("e1", "button", "Play Yellow"),
            _el("e2", "button", "Play Yellow (Cover)")],
            "Yellow Cover"),
        "ad": ("Spotify", [_el("e1", "button", "Skip ad")],
               "Advertisement Skip ad")}
    surface = _Fake(pages, {("home", "Play Yellow"): "ad"})
    result = _op(surface, tmp_path).run(
        "play Yellow exactly", "browser", [
            _step("click", "Play Yellow", exact=True,
                  expect="Now playing Yellow")])
    assert not result.ok
    assert surface.actions == [("click", "Play Yellow")]

    pages = {"home": ("Spotify", [_el("e1", "button", "Next")],
                      "Queue: Song B Now playing Song A")}
    surface = _Fake(pages)
    result = _op(surface, tmp_path).run(
        "next song", "browser",
        [_step("click", "Next", expect="Song B")])
    assert not result.ok  # queue mention is not now-playing


def test_media_exact_track_plays_when_verified(tmp_path):
    pages = {
        "home": ("Spotify", [
            _el("e1", "button", "Play Yellow"),
            _el("e2", "button", "Play Yellow (Cover)")],
            "Yellow Cover"),
        "playing": ("Spotify", [_el("e1", "button", "Pause")],
                    "Now playing Yellow")}
    surface = _Fake(
        pages, {("home", "Play Yellow"): "playing"})
    result = _op(surface, tmp_path).run(
        "play Yellow exactly", "browser", [
            _step("click", "Play Yellow", exact=True,
                  expect="Now playing Yellow")])
    assert result.ok, result.detail
    assert surface.actions == [("click", "Play Yellow")]


# ---------------- F. cancel / pause / user interference
def _tracker(goal="g"):
    from friday.overlay.progress import ProgressTracker
    tracker = ProgressTracker(clock=lambda: 1000.0)
    tracker.create_task(goal, task_id="a")
    tracker.task_started("a")
    return tracker


def test_pause_requested_before_run_holds_first_step(tmp_path):
    tracker = _tracker()
    assert tracker.request_pause("a") is True
    sleeps = [0]

    def sleeper(_seconds):
        sleeps[0] += 1
        if sleeps[0] >= 3:
            tracker.request_resume("a")

    pages = {
        "home": ("App", [_el("e1", "button", "Open")],
                 "App Open"),
        "opened": ("App", [], "Opened")}
    surface = _Fake(pages, {("home", "Open"): "opened"})
    result = _op(surface, tmp_path, progress=tracker,
                 sleeper=sleeper).run(
        "open the app", "files",
        [_step("click", "Open", expect="Opened")], task_id="a")
    assert result.ok, result.detail
    assert sleeps[0] >= 3  # it actually held, then resumed
    assert surface.actions == [("click", "Open")]


def test_cancel_while_paused_before_run_never_acts(tmp_path):
    tracker = _tracker()
    tracker.request_pause("a")

    def sleeper(_seconds):
        tracker.request_cancel("a")

    pages = {
        "home": ("App", [_el("e1", "button", "Open")],
                 "App Open"),
        "opened": ("App", [], "Opened")}
    surface = _Fake(pages, {("home", "Open"): "opened"})
    result = _op(surface, tmp_path, progress=tracker,
                 sleeper=sleeper).run(
        "open the app", "files",
        [_step("click", "Open", expect="Opened")], task_id="a")
    assert not result.ok
    assert surface.actions == []


def test_kill_mid_step_stops_next_step(tmp_path):
    from friday.human import KillSwitch
    kill = KillSwitch()

    class KillFake(_Fake):
        def click(self, element):
            super().click(element)
            kill.trip()

    pages = {
        "home": ("App", [_el("e1", "button", "Open"),
                         _el("e2", "button", "Send")],
                 "Open Send"),
        "opened": ("App", [_el("e2", "button", "Send")],
                   "Opened Send")}
    surface = KillFake(pages, {("home", "Open"): "opened"})
    result = _op(surface, tmp_path, kill=kill).run(
        "open then send", "files", [
            _step("click", "Open", expect="Opened"),
            _step("click", "Send", expect="Sent")],
        preapproved=True)
    assert not result.ok
    assert ("click", "Send") not in surface.actions


def test_user_switches_window_task_yields_not_types(tmp_path):
    class UserFake(_Fake):
        def click(self, element):
            super().click(element)
            self.url = "chat"  # user grabbed the foreground

    pages = {
        "home": ("Editor", [_el("e1", "button", "Open"),
                            _el("e2", "textbox", "Editor")],
                 "Editor Open"),
        "chat": ("WhatsApp", [_el("e1", "textbox", "Message")],
                 "WhatsApp Message")}
    surface = UserFake(pages)
    result = _op(surface, tmp_path).run(
        "open editor and type", "files", [
            _step("click", "Open", expect="Editor ready"),
            _step("type", "Editor", text="hello",
                  expect="hello")])
    assert not result.ok
    assert surface.values == {}
    assert not any(a[0] == "type" for a in surface.actions)


def test_user_edits_field_preserve_draft_yields(tmp_path):
    pages = {"home": ("Chat", [
        _el("e1", "textbox", "Message",
            value="user typed this")],
        "Message user typed this")}
    surface = _Fake(pages)
    result = _op(surface, tmp_path).run(
        "type message", "messaging", [
            _step("type", "Message", text="hello",
                  preserve_draft=True, expect="hello")])
    assert not result.ok
    assert surface.actions == []
