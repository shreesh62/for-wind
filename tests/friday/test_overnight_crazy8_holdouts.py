"""Overnight crazy round 8 holdouts (2026-12-25).

Fresh unseen: fortnight/article/compound-timer scheduling +
frequency-with-explicit-time + goal leaks, percent-change /
list / fraction-word / scale-compound / imperative arithmetic,
planner app-open vs navigate + edit-file + local-state-not-web
+ switch/scroll/click/type + compound send, Hindi negation
constraints (mat/bina), personal-fact + control parser lanes,
purchase-CTA dialog shapes. Mechanisms, not phrases.
Fakes only; voice off, T21 gated.
"""
from __future__ import annotations

import datetime
import os

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
NOW = datetime.datetime(2026, 12, 25, 10, 0, tzinfo=IST).timestamp()


def _parse(text, **kw):
    from friday.conversation.parser import parse
    kw.setdefault("now", NOW)
    kw.setdefault("tz", "Asia/Kolkata")
    return parse(text, **kw)


# ------------- A. scheduling: fortnight/article/timer/frequency
@pytest.mark.parametrize("text,seconds,goal", [
    ("remind me in a fortnight to pay rent", 14 * 86400,
     "pay rent"),
    ("remind me in an hour to call mom", 3600, "call mom"),
    ("remind me in a minute to call mom", 60, "call mom"),
    ("remind me in half hour to call mom", 1800, "call mom"),
    ("remind me in an hour and a half to call mom", 5400,
     "call mom"),
    ("remind me in two weeks to pay rent", 14 * 86400,
     "pay rent"),
    ("set a timer for 1 hour 30 minutes", 5400, "timer"),
    ("set timer 1 hour 30 minutes", 5400, "timer"),
    ("set a timer for an hour and a half", 5400, "timer"),
])
def test_relative_duration_exact_goal_clean(text, seconds, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    when = p.slots["when"]
    assert when["kind"] == "once", (text, p.slots)
    assert when["run_at"] == NOW + seconds, (text, when)
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text,interval,goal", [
    ("remind me every fortnight to pay rent", 14 * 86400,
     "pay rent"),
    ("remind me every two hours to drink water", 7200,
     "drink water"),
    ("remind me every 2 weeks to backup", 14 * 86400, "backup"),
])
def test_interval_goal_has_no_timing_leak(text, interval, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    when = p.slots["when"]
    assert when["kind"] == "interval", (text, p.slots)
    assert when["interval_seconds"] == interval, (text, when)
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text,freq,goal", [
    ("remind me twice a day to take medicine", 2,
     "take medicine"),
    ("remind me thrice a day to take medicine", 3,
     "take medicine"),
    ("remind me every 3 days to exercise", None, "exercise"),
])
def test_frequency_asks_but_goal_clean(text, freq, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    when = p.slots["when"]
    assert when["kind"] == "ambiguous", (text, p.slots)
    if freq is not None:
        assert when["frequency_per_day"] == freq, (text, when)
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text,when,goal", [
    ("remind me once a day at 9am to exercise",
     {"kind": "daily", "daily_time": "09:00"}, "exercise"),
    ("remind me once a day at 6pm to exercise",
     {"kind": "daily", "daily_time": "18:00"}, "exercise"),
    ("remind me once a week on monday at 9am to backup",
     {"kind": "weekly", "weekday": 0, "daily_time": "09:00"},
     "backup"),
])
def test_once_frequency_with_explicit_time_resolves(
        text, when, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"] == when, (text, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


# ------------- B. arithmetic shapes
@pytest.mark.parametrize("text,result", [
    ("increase 200 by 15 percent", 230.0),
    ("decrease 200 by 15 percent", 170.0),
    ("reduce 500 by 10%", 450.0),
    ("what is 500 increased by 10 percent", 550.0),
    ("what is sum of 10, 20 and 30", 60.0),
    ("what is product of 3, 4 and 5", 60.0),
    ("what is total of 10, 20 and 30", 60.0),
    ("what is sum of 10 and 20", 30.0),
    ("what is two thirds of 90", 60.0),
    ("what is one fourth of 100", 25.0),
    ("what is five sixths of 60", 50.0),
    ("what is three fourths of 100", 75.0),
    ("what is 2 lakh", 200000.0),
    ("what is 2 lakh 50 thousand", 250000.0),
    ("what is two hundred and fifty plus fifty", 300.0),
    ("what is one hundred and twenty plus five", 125.0),
    ("add 12 and 13", 25.0),
    ("subtract 5 from 20", 15.0),
    ("divide 100 by 4", 25.0),
    ("multiply 12 by 12", 144.0),
    ("12 x 12", 144.0),
    ("12 into 12", 144.0),
    ("1000 split between 4 people", 250.0),
    ("500 with 20% discount", 400.0),
])
def test_arithmetic_shape_exact(text, result):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "arithmetic", \
        (text, p.slots)
    assert p.slots.get("result") == result, (text, p.slots)


@pytest.mark.parametrize("text", [
    "add milk to the shopping list",
    "increase the volume",
    "divide the cake among 4 kids",
])
def test_arithmetic_neighbour_stays_operator(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)


# ------------- C. planner capabilities
def _caps(goal):
    from friday.planner.operator_planner import OperatorPlanner
    plan = OperatorPlanner().plan(goal)
    return plan, [(s.capability, s.target) for s in plan.steps]


@pytest.mark.parametrize("goal,app", [
    ("open spotify", "spotify"),
    ("open notepad", "notepad"),
    ("open vlc", "vlc"),
    ("open calculator", "calculator"),
    ("open settings", "settings"),
    ("open task manager", "task manager"),
])
def test_open_known_app_is_open_application(goal, app):
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(goal)
    assert caps[0] == (ToolCapability.OPEN_APPLICATION, app), caps
    assert not any(c is ToolCapability.NAVIGATE_URL
                   for c, _ in caps), caps
    assert plan.incomplete is False, caps


@pytest.mark.parametrize("goal", [
    "open youtube", "open gmail", "open example.com",
])
def test_open_site_stays_navigate(goal):
    from friday.tools.registry import ToolCapability
    _plan, caps = _caps(goal)
    assert any(c is ToolCapability.NAVIGATE_URL
               for c, _ in caps), caps
    assert not any(c is ToolCapability.OPEN_APPLICATION
                   for c, _ in caps), caps


@pytest.mark.parametrize("goal", [
    "append hello to notes.txt",
    "edit notes.txt",
    "update notes.txt with hello",
])
def test_edit_named_file_is_edit_file(goal):
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(goal)
    assert any(c is ToolCapability.EDIT_FILE
               for c, _ in caps), caps
    assert plan.incomplete is False, caps


@pytest.mark.parametrize("goal", [
    "what is my ip address",
    "how much storage is free",
    "check battery percentage",
    "what is on my screen",
    "is chrome running",
])
def test_local_state_never_web_search(goal):
    from friday.tools.registry import ToolCapability
    _plan, caps = _caps(goal)
    assert not any(c in (ToolCapability.SEARCH_WEB,
                         ToolCapability.EXTRACT_WEB_CONTENT)
                   for c, _ in caps), (goal, caps)


def test_screen_and_process_capabilities():
    from friday.tools.registry import ToolCapability
    _p, caps = _caps("read the screen")
    assert any(c is ToolCapability.READ_SCREEN
               for c, _ in caps), caps
    _p, caps = _caps("show running processes")
    assert any(c is ToolCapability.CHECK_PROCESS
               for c, _ in caps), caps


@pytest.mark.parametrize("goal,cap", [
    ("switch to chrome window", "SWITCH_WINDOW"),
    ("scroll down", "SCROLL"),
    ("click the submit button", "CLICK_ELEMENT"),
    ("type hello in the search box", "TYPE_TEXT"),
])
def test_interaction_capabilities(goal, cap):
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(goal)
    assert any(c is getattr(ToolCapability, cap)
               for c, _ in caps), (goal, caps)
    assert not any(c is ToolCapability.SEARCH_WEB
                   for c, _ in caps), (goal, caps)
    assert plan.incomplete is False, (goal, caps)


def test_research_and_email_compound_not_fake_complete():
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(
        "research laptops and email the report to mom")
    assert any(c is ToolCapability.SEARCH_WEB
               for c, _ in caps), caps
    assert any(c in (ToolCapability.SEND_MESSAGE,
                     ToolCapability.SEND_EMAIL)
               for c, _ in caps) or plan.incomplete is True, caps


def test_prohibition_never_leaks_into_nav_target():
    from friday.tools.registry import ToolCapability
    _plan, caps = _caps("open instagram do not like anything")
    nav = [t for c, t in caps
           if c is ToolCapability.NAVIGATE_URL]
    assert nav == ["instagram"], caps


# ------------- D. Hindi negation constraints
def test_mat_bhejo_keeps_positive_clause():
    from friday.planner._constraints import (
        positive_text, prohibited_categories)
    text = "mat bhejo, sirf draft banao"
    assert positive_text(text) == "sirf draft banao"
    assert "communicate" in prohibited_categories(text)


def test_action_mat_karna_is_prohibited():
    from friday.planner._constraints import (
        positive_text, prohibited_categories)
    text = "download mat karna, sirf dekho"
    assert "download" not in positive_text(text)
    assert "sirf dekho" in positive_text(text)
    assert "file" in prohibited_categories(text)


def test_bina_download_kiye_is_prohibited():
    from friday.planner._constraints import (
        positive_text, prohibited_categories)
    text = "bina download kiye search karo"
    assert "download" not in positive_text(text)
    assert "search" in positive_text(text)
    assert "file" in prohibited_categories(text)


@pytest.mark.parametrize("text,cat", [
    ("mat kholo", "open"),
    ("mat kharido", "payment"),
    ("mat hatao", "delete"),
    ("mat chalao", "run"),
])
def test_hindi_verb_categories(text, cat):
    from friday.planner._constraints import prohibited_categories
    assert cat in prohibited_categories(text), text


def test_planner_never_downloads_when_mat_karna():
    from friday.tools.registry import ToolCapability
    _plan, caps = _caps("download mat karna, sirf dekho")
    assert not any(c is ToolCapability.DOWNLOAD_FILE
                   for c, _ in caps), caps


# ------------- E. personal-fact + control lanes
@pytest.mark.parametrize("text", [
    "i live in Pune",
    "my birthday is 5 january",
    "i don't like pizza",
    "i hate coriander",
    "i prefer tea over coffee",
    "i am vegetarian",
    "i am allergic to peanuts",
    "my dog is named Bruno",
    "my school is in thane",
    "i study electronics",
    "i speak hindi and marathi",
    "note that i live in pune",
])
def test_personal_fact_is_memory_remember(text):
    p = _parse(text)
    assert p.intent == "memory_remember", (text, p.intent, p.slots)
    assert p.slots.get("text"), (text, p.slots)


@pytest.mark.parametrize("text,intent", [
    ("cancel that", "cancel"),
    ("stop it", "cancel"),
    ("abort", "cancel"),
    ("louder", "operator_task"),
    ("quieter", "operator_task"),
])
def test_control_lane_exact(text, intent):
    p = _parse(text)
    assert p.intent == intent, (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "i am happy",
    "i am going to school",
    "cancel the meeting",
    "stop the song",
])
def test_fact_control_neighbours_unchanged(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)


# ------------- F. purchase CTA dialogs
@pytest.mark.parametrize("button", [
    "Add to cart", "Confirm payment", "Book now", "Order now",
    "Make payment", "Start subscription", "Confirm booking",
    "Send money", "Renew now", "Reserve now",
])
def test_purchase_cta_shapes(button):
    from friday.human.dialogs import is_purchase_cta
    assert is_purchase_cta(button) is True, button


@pytest.mark.parametrize("button", [
    "Continue", "Confirm", "OK", "Add note", "Order history",
    "Pay attention", "No thanks", "Later",
])
def test_non_purchase_buttons_not_cta(button):
    from friday.human.dialogs import is_purchase_cta
    assert is_purchase_cta(button) is False, button
