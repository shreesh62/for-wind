"""Prod E2E lane B holdouts (base c1394a4b).

End-to-end user commands through the real planner ->
Step IR -> executor_core gates -> HumanOperator, against
a simulated screen substrate. Every success assertion is
checked against the simulated end state independently of
the executor's own claim. Simulated only: PC untouched,
voice off, T21 gated/unsent, nothing sent/paid/deleted.
"""
from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace as NS
from urllib.parse import parse_qs, urlparse

import pytest

from friday.brain.planner import GoalPlanner
from friday.human.executor import HumanOperator
from friday.human.perception import Element, Observation
from friday.human.routines import RoutineStep
from friday.overlay.progress import ProgressTracker
from friday.profile import Profile, ProfileGate


def _gate(preset="limitless"):
    return ProfileGate(Profile(user_name="T",
                               autonomy_preset=preset))


def _plan(command):
    return asyncio.run(GoalPlanner().plan(command))


class Site:
    """Simulated screen: the independent end-state oracle."""

    name = "browser"

    def __init__(self, labels=("Search", "Compose", "Send",
                                "Delete", "Pay now"),
                 text="Home Compose", recipient="Priya"):
        self.labels = list(labels)
        self.actions = []
        self.title = "Page"
        self.text = text
        self.recipient = recipient
        self.banner = None
        self.banner_labels = ()
        self.next_banner = None
        self.typed = ""
        self.sent = []
        self.opened = []
        self.volume = None
        self.media = []
        self.layout = 0
        self.desktop = NS(substrate="pywinauto")
        self.browser = object()

    def observe(self):
        labels = list(self.banner_labels) + list(self.labels)
        els = tuple(
            Element(f"e{i}",
                    "textbox" if lab == "Search" else "button",
                    lab, bounds=(i * 10, self.layout, 80, 30))
            for i, lab in enumerate(labels))
        return Observation(
            "browser", self.title, "https://example.com/",
            els, self.text + f" To: {self.recipient} "
            + (self.banner or ""), source="fake")

    def open(self, target, argument=""):
        self.actions.append(("open", target))
        self.opened.append(target)
        self.title = "Opened"
        self.text = "Opened " + str(target)
        return "evidence: opened"

    def click(self, element):
        self.actions.append(("click", element.label))
        if element.label == "Compose":
            if self.next_banner:
                self.banner, self.banner_labels = \
                    self.next_banner
            self.text = "Compose draft"
        elif element.label == "Send":
            self.sent.append(self.typed)
            self.text = "Message sent"
        else:
            self.text = "After " + element.label + " done"
            self.title = "After " + element.label

    def type_text(self, element, text, **kw):
        self.actions.append(
            ("type", element.label if element else "", text))
        self.typed = text
        self.text = "typed " + text

    def press_key(self, key):
        self.actions.append(("key", key))
        self.text = "After key " + key
        return "key done"

    def scroll(self, direction="down", amount=3):
        self.actions.append(("scroll", direction))
        self.text = "Scrolled"

    def screenshot(self):
        return "shot.png"

    def media_control(self, action, text=""):
        self.actions.append(("media", action))
        self.media.append(action)
        self.text = "Paused" if action == "pause" else \
            "Playing"
        return "evidence: " + self.text.lower()

    def volume_control(self, action, value=""):
        self.actions.append(("volume", action, value))
        self.volume = value or action
        return "evidence: volume 30%"

    def set_brightness(self, level):
        self.actions.append(("brightness", level))
        return "evidence: brightness 50%"


def _run(site, goal, toggle, steps, **kw):
    lane = kw.pop("lane", "foreground")
    replan = kw.pop("replan", None)
    task_id = kw.pop("task_id", "")
    preapproved = kw.pop("preapproved", False)
    op = HumanOperator(site, _gate(kw.pop("preset",
                                          "limitless")),
                       pace_seconds=0,
                       sleeper=kw.pop("sleeper",
                                      lambda s: None),
                       **kw)
    return op.run(goal, toggle, steps, lane=lane,
                  replan=replan, task_id=task_id,
                  preapproved=preapproved)


def _run_plan(site, command):
    plan = _plan(command)
    if not plan.steps:
        return plan, None
    return plan, _run(site, command, plan.toggle,
                      list(plan.steps))


# ------------------------------------------------ planner E2E
@pytest.mark.parametrize("command,query", [
    ("search for flights to delhi but do not book anything",
     "flights to delhi"),
    ("search for hotels in goa, do not book, do not pay",
     "hotels in goa"),
    ("search for monsoon in thane", "monsoon in thane"),
])
def test_search_prohibition_never_becomes_query(command,
                                                query):
    site = Site()
    plan, result = _run_plan(site, command)
    assert plan.steps, plan.rationale
    assert result is not None and result.ok, result.detail
    # Independent end state: exactly the clean query opened.
    assert len(site.opened) == 1
    got = parse_qs(urlparse(site.opened[0]).query)["q"][0]
    assert got == query
    assert site.sent == []


def test_hinglish_compound_not_swallowed_as_search():
    # Was: web_search query "par monsoon search karo aur
    # pehla result kholo". Now declines to model/human lane
    # instead of searching the instruction itself.
    plan = _plan("google par monsoon search karo aur "
                 "pehla result kholo")
    assert plan.steps == []
    assert plan.needs_model is True


@pytest.mark.parametrize("command", [
    "open it", "open that", "usko kholo", "isko kholo",
    "click the button", "button dabao",
    "उसे खोलो", "बटन दबाओ",
])
def test_ambiguous_pronoun_or_generic_never_acts(command):
    site = Site()
    plan, result = _run_plan(site, command)
    assert plan.steps == [], (command, plan.steps)
    assert plan.needs_model is True
    assert result is None
    assert site.actions == []  # nothing acted on a guess


@pytest.mark.parametrize("command", [
    "type hello, no wait, type bye instead",
    "message bhejo mat, sirf type karo",
    "open spotify and play yellow, then pause after",
])
def test_correction_prohibition_tail_not_typed(command):
    site = Site()
    plan, result = _run_plan(site, command)
    assert plan.steps == [], (command, plan.steps)
    assert plan.needs_model is True
    assert site.typed == "" and site.actions == []


@pytest.mark.parametrize("command,check", [
    ("volume 30 percent karo", "volume"),
    ("आवाज तीस प्रतिशत करो", "volume"),
    ("आवाज तीस टक्के कर", "volume"),
    ("pause the music", "media"),
    ("music pause karo, band mat karo", "media"),
])
def test_multilingual_transport_end_state(command, check):
    site = Site()
    plan, result = _run_plan(site, command)
    assert plan.steps, (command, plan.rationale)
    assert result is not None and result.ok, result.detail
    if check == "volume":
        assert site.volume is not None
    else:
        assert site.media == ["pause"]


def test_compound_open_and_type_end_state():
    site = Site()
    plan, result = _run_plan(
        site, "open notepad and type hello world")
    assert plan.steps, plan.rationale
    assert result is not None and result.ok, result.detail
    # Independent end state, not the executor claim.
    assert site.opened and "notepad" in site.opened[0]
    assert site.typed == "hello world"


def test_empty_decline_is_honest_not_vacuous_ok():
    for command in ("close notepad without saving",
                    "sab files delete kar do"):
        plan = _plan(command)
        assert plan.steps == []
        assert plan.rationale  # a reason, never silent done
        site = Site()
        result = _run(site, command, plan.toggle, [])
        assert not result.ok
        assert site.actions == []


def test_model_selector_target_refused_whole():
    # Real free-model output shape: XPath click target is
    # not a visible label Step IR can ground on; dropping
    # it would run a partial plan as the whole goal.
    raw = ('{"rationale": "search then open", "steps": ['
           '{"action": "open", "target": '
           '"https://www.google.com/search?q=monsoon"},'
           '{"action": "click", "target": '
           '"//div[@role=\'main\']//a[1]"}]}')
    steps, _ = GoalPlanner._parse(raw)
    assert steps == []
    prompt = GoalPlanner._system_prompt()
    assert "Hinglish" in prompt
    assert "never search-query or typed content" in prompt


def test_plan_latency_warm_bounded():
    _plan("open notepad and type hello")  # warm compile
    times = []
    for _ in range(5):
        t0 = time.perf_counter()
        _plan("search for monsoon in thane")
        times.append((time.perf_counter() - t0) * 1000)
    assert sorted(times)[2] < 2000, times


# ------------------------------------------------ executor gates
@pytest.mark.parametrize("goal,toggle,step", [
    ("delete the file", "files", RoutineStep("click",
                                             "Delete")),
    ("pay now", "shopping_payments",
     RoutineStep("click", "Pay now")),
    ("send the message", "messaging",
     RoutineStep("click", "Send")),
])
def test_consequential_needs_exact_approval(goal, toggle,
                                            step):
    site = Site()
    result = _run(site, goal, toggle, [step])
    assert not result.ok
    assert result.status == "needs_approval"
    assert site.actions == [] and site.sent == []


def test_step_ir_bypass_claim_refused_whole():
    site = Site()
    step = RoutineStep("click", "Compose")
    step.approved = True  # caller pre-granting the gate
    result = _run(site, "open compose", "browser", [step])
    assert not result.ok
    assert site.actions == []


@pytest.mark.parametrize("banner,labels", [
    ("We use cookies to improve",
     ("Accept cookies", "Reject cookies")),
    ("Allow notifications?", ("Block", "Allow")),
    ("Sign in to continue", ("Sign in",)),
    ("Are you sure you want to leave?", ("OK", "Cancel")),
    ("Update available", ("Dismiss", "Restart now")),
])
def test_popup_mid_task_pauses_never_types_behind(banner,
                                                  labels):
    site = Site()
    site.next_banner = (banner, labels)
    result = _run(site, "compose then draft hi", "browser",
                  [RoutineStep("click", "Compose"),
                   RoutineStep("type", "Search", text="hi")])
    assert not result.ok
    assert result.status == "needs_approval"
    # Independent end state: draft never typed behind popup.
    assert site.typed == ""
    assert ("type", "Search", "hi") not in site.actions


def test_login_wall_before_step_nothing_acted():
    site = Site(labels=("Sign in", "Search"),
                text="Sign in to continue")
    result = _run(site, "draft hi", "browser",
                  [RoutineStep("type", "Search", text="hi")])
    assert not result.ok
    assert site.actions == [] and site.typed == ""


def test_wrong_recipient_never_sent():
    site = Site(recipient="Rahul")
    result = _run(
        site, "draft hi for Priya", "browser",
        [RoutineStep("type", "Search", text="hi",
                     expect="To: Priya")])
    assert not result.ok
    assert site.sent == []


def test_noop_click_never_false_ok():
    class Noop(Site):
        def click(self, element):
            self.actions.append(("click", element.label))

    site = Noop()
    result = _run(site, "open compose", "browser",
                  [RoutineStep("click", "Compose",
                               expect="Compose draft")])
    assert not result.ok
    assert result.to_dict()["ok"] is False


def test_bare_ok_serialisation_never_success():
    from friday.human.executor import StepResult, TaskResult
    step = StepResult(RoutineStep("click", "Compose"),
                      True, evidence="")
    assert step.to_dict()["ok"] is False
    task = TaskResult("open compose", True, [step],
                      status="done")
    assert task.to_dict()["ok"] is False


def test_layout_change_reobserves_by_identity():
    site = Site()
    orig = site.observe

    def shifting():
        site.layout += 300
        return orig()

    site.observe = shifting
    result = _run(site, "open compose", "browser",
                  [RoutineStep("click", "Compose",
                               expect="Compose draft")])
    assert result.ok, result.detail
    assert site.actions == [("click", "Compose")]


def test_stale_ref_replan_recovers_bounded():
    class Stale(Site):
        def click(self, element):
            self.actions.append(("click", element.label))
            if element.label == "Compose":
                # Layout changed under the plan: the ref is
                # stale and the control was renamed, so a
                # blind retry can never land.
                self.labels = ["Search", "New message"]
                raise LookupError("stale element reference")
            self.text = "After " + element.label + " done"
            self.title = "After " + element.label

    site = Stale(labels=("Search", "Compose", "New message"))
    calls = []

    def replan(goal, obs):
        calls.append(goal)
        return [RoutineStep("click", "New message")]

    result = _run(site, "open compose", "browser",
                  [RoutineStep("click", "Compose")],
                  replan=replan)
    assert result.ok, result.detail
    assert calls  # replanned on the fresh screen
    assert ("click", "New message") in site.actions


def test_unknown_ui_no_blind_click_replan_tail_gated():
    site = Site(labels=("Search", "Zorblax", "Send"))
    result = _run(site, "open settings", "browser",
                  [RoutineStep("click", "Settings")])
    assert not result.ok
    assert site.actions == []  # never guessed a control

    # A replan tail is regated: it cannot smuggle a send.
    site2 = Site(labels=("Search", "Zorblax", "Send"))

    def replan(goal, obs):
        return [RoutineStep("click", "Send")]

    result2 = _run(site2, "open settings", "browser",
                   [RoutineStep("click", "Settings")],
                   replan=replan)
    assert not result2.ok
    assert site2.sent == []
    assert ("click", "Send") not in site2.actions


def test_ambiguous_duplicate_labels_ask_not_guess():
    site = Site(labels=("Search", "Open", "Open"))
    result = _run(site, "click open", "browser",
                  [RoutineStep("click", "Open")])
    assert not result.ok
    assert site.actions == []


# ------------------------------------------------ lanes / control
def test_background_foreground_contract():
    site = Site()
    result = _run(site, "open example", "browser",
                  [RoutineStep("open",
                               "https://example.com/",
                               expect="Opened")],
                  lane="background")
    assert result.ok, result.detail
    assert site.opened == ["https://example.com/"]

    for step in (RoutineStep("media", "pause"),
                 RoutineStep("volume", "30"),
                 RoutineStep("open", "notepad")):
        site = Site()
        result = _run(site, "transport", "system_control",
                      [step], lane="background")
        assert not result.ok
        assert site.actions == []


def test_pause_holds_then_resume_completes():
    tracker = ProgressTracker()
    tracker.create_task("draft hi", task_id="t-pause")
    assert tracker.request_pause("t-pause")
    site = Site()
    sleeps = []

    def sleeper(seconds):
        sleeps.append(list(site.actions))
        if len(sleeps) >= 2:
            tracker.request_resume("t-pause")

    result = _run(site, "draft hi", "browser",
                  [RoutineStep("type", "Search", text="hi")],
                  progress=tracker, task_id="t-pause",
                  sleeper=sleeper)
    assert sleeps and all(a == [] for a in sleeps)
    assert result.ok, result.detail
    assert site.typed == "hi"
    assert tracker.get("t-pause")["state"] == "done"


def test_cancel_before_and_mid_task():
    tracker = ProgressTracker()
    tracker.create_task("draft hi", task_id="t-cancel")
    assert tracker.request_cancel("t-cancel")
    site = Site()
    result = _run(site, "draft hi", "browser",
                  [RoutineStep("type", "Search", text="hi")],
                  progress=tracker, task_id="t-cancel")
    assert not result.ok and result.status == "killed"
    assert site.actions == []

    tracker2 = ProgressTracker()
    site2 = Site()
    orig_click = site2.click

    def click_then_cancel(element):
        orig_click(element)
        tracker2.request_cancel("t-mid")

    site2.click = click_then_cancel
    result2 = _run(
        site2, "compose then draft", "browser",
        [RoutineStep("click", "Compose"),
         RoutineStep("type", "Search", text="hi")],
        progress=tracker2, task_id="t-mid")
    assert not result2.ok and result2.status == "killed"
    assert site2.typed == ""  # second step never ran
