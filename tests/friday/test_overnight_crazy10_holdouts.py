"""Overnight crazy round 10 holdouts (2026-12-25).

Fresh unseen: couple-of durations + tonight/this-evening
meridiem + monthly-of-each-month + weekend-set-no-time
scheduling, spelled GCD/LCM + compound-unit + degrees +
less/more-than + difference/remainder/dozen-noun/quadruple
arithmetic, planner local-file-search/translate-file/
download-open/browser-search compounds, Hindi nahi
postfix/prefix negation + avoid-gerund clause, origin/
moved/actually/update/note-my fact lanes + see-you
greeting, purchase-CTA bag/basket/recharge/book-ticket/
membership shapes. Mechanisms, not phrases.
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


def _at(day_offset, hour, minute=0):
    base = datetime.datetime.fromtimestamp(NOW, IST)
    return (base + datetime.timedelta(days=day_offset)).replace(
        hour=hour, minute=minute, second=0,
        microsecond=0).timestamp()


# ------------- A. scheduling shapes
@pytest.mark.parametrize("text,seconds,goal", [
    ("remind me in a couple of minutes to call mom", 120,
     "call mom"),
    ("remind me in a couple of hours to call mom", 7200,
     "call mom"),
    ("remind me in a couple hours to call mom", 7200,
     "call mom"),
    ("remind me in a couple of days to pay rent", 172800,
     "pay rent"),
    ("remind me in a couple of weeks to pay rent", 1209600,
     "pay rent"),
    ("set a timer for a couple of minutes", 120, "timer"),
])
def test_couple_of_duration_exact(text, seconds, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": NOW + seconds}, \
        (text, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text,run_at,goal", [
    ("remind me tonight at 9 to sleep", _at(0, 21), "sleep"),
    ("remind me tonight at 11 to sleep", _at(0, 23), "sleep"),
    ("remind me this evening at 7 to call mom", _at(0, 19),
     "call mom"),
    ("remind me this morning at 11 to call mom", _at(0, 11),
     "call mom"),
])
def test_daypart_meridiem_and_goal_clean(text, run_at, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": run_at}, (text, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text,when", [
    ("remind me on the 15th of every month at 9am to pay rent",
     {"kind": "monthly", "month_day": 15,
      "daily_time": "09:00"}),
    ("remind me on the 5th of each month at 9am to pay rent",
     {"kind": "monthly", "month_day": 5,
      "daily_time": "09:00"}),
])
def test_monthly_of_each_month_exact(text, when):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"] == when, (text, p.slots)
    assert p.slots["goal"] == "pay rent", (text, p.slots)


def test_monthly_of_every_month_no_time_asks_with_day():
    p = _parse("remind me on the 1st of every month to pay rent")
    assert p.intent == "schedule_create", p.slots
    when = p.slots["when"]
    assert when["kind"] == "ambiguous", p.slots
    assert when["month_day"] == 1, p.slots
    assert p.slots["goal"] == "pay rent", p.slots


@pytest.mark.parametrize("text,weekdays,goal", [
    ("remind me every weekend to clean", [5, 6], "clean"),
    ("remind me on weekends to clean", [5, 6], "clean"),
    ("remind me every weekday to exercise", [0, 1, 2, 3, 4],
     "exercise"),
])
def test_weekday_set_no_time_asks_with_set(text, weekdays, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    when = p.slots["when"]
    assert when["kind"] == "ambiguous", (text, p.slots)
    assert when["weekdays"] == weekdays, (text, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


# ------------- B. arithmetic shapes
@pytest.mark.parametrize("text,result", [
    ("what is greatest common divisor of 12 and 18", 6.0),
    ("what is highest common factor of 12 and 18", 6.0),
    ("what is greatest common factor of 20 and 30", 10.0),
    ("what is least common multiple of 4 and 6", 12.0),
    ("what is lowest common multiple of 6 and 8", 24.0),
    ("what is 2 hours 30 minutes in minutes", 150.0),
    ("what is 2 hours 30 minutes in seconds", 9000.0),
    ("what is 1 hour 15 minutes in minutes", 75.0),
    ("convert 2 kg 500 grams to grams", 2500.0),
    ("what is 50 degrees celsius in fahrenheit", 122.0),
    ("what is 100 degrees fahrenheit in celsius", 37.7778),
    ("what is 37 degrees celsius in fahrenheit", 98.6),
    ("what is 20 less than 50", 30.0),
    ("what is 20 more than 50", 70.0),
    ("what is 100 less 30", 70.0),
    ("what is 50 increased by 20", 70.0),
    ("what is 50 decreased by 20", 30.0),
    ("what is the difference between 50 and 20", 30.0),
    ("difference between 50 and 20", 30.0),
    ("difference of 20 and 50", 30.0),
    ("remainder when 17 is divided by 5", 2.0),
    ("what is the remainder when 20 is divided by 6", 2.0),
    ("what is 3 dozen eggs", 36.0),
    ("what is 2 dozen bananas", 24.0),
    ("quadruple 7", 28.0),
    ("what is quadruple of 9", 36.0),
])
def test_arithmetic_shape_exact(text, result):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "arithmetic", \
        (text, p.slots)
    assert p.slots.get("result") == pytest.approx(
        result, abs=1e-4), (text, p.slots)


@pytest.mark.parametrize("text", [
    "quadruple the recipe",
    "difference between chrome and firefox",
])
def test_arithmetic_neighbour_stays_operator(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)


# ------------- C. planner compounds / local shapes
def _caps(goal):
    from friday.planner.operator_planner import OperatorPlanner
    plan = OperatorPlanner().plan(goal)
    return plan, [(s.capability, s.target) for s in plan.steps]


@pytest.mark.parametrize("goal", [
    "search for report.pdf on my laptop",
    "search my laptop for report.pdf",
    "find report.pdf on my computer",
    "look for notes.txt on my pc",
])
def test_local_file_search_never_web(goal):
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(goal)
    assert not any(c in (ToolCapability.SEARCH_WEB,
                         ToolCapability.EXTRACT_WEB_CONTENT)
                   for c, _ in caps), (goal, caps)
    assert plan.incomplete is True, (goal, caps)


def test_web_search_neighbour_still_web():
    from friday.tools.registry import ToolCapability
    _plan, caps = _caps("search for laptops online")
    assert any(c is ToolCapability.SEARCH_WEB
               for c, _ in caps), caps


@pytest.mark.parametrize("goal", [
    "translate notes.txt to hindi",
    "translate report.pdf into marathi",
])
def test_translate_named_file_reads_and_generates(goal):
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(goal)
    assert any(c is ToolCapability.READ_FILE
               for c, _ in caps), caps
    assert any(c is ToolCapability.GENERATE_TEXT
               for c, _ in caps), caps
    assert not any(c is ToolCapability.SEARCH_WEB
                   for c, _ in caps), caps
    assert plan.incomplete is False, caps


def test_download_and_open_no_junk_navigation():
    from friday.tools.registry import ToolCapability
    plan, caps = _caps("download report.pdf and open it")
    assert any(c is ToolCapability.DOWNLOAD_FILE
               for c, _ in caps), caps
    assert not any(c is ToolCapability.NAVIGATE_URL
                   for c, _ in caps), caps
    assert plan.incomplete is True, caps


def test_open_browser_and_search_plans_search():
    from friday.tools.registry import ToolCapability
    plan, caps = _caps("open chrome and search for laptops")
    assert any(c is ToolCapability.SEARCH_WEB
               and "laptops" in (t or "")
               for c, t in caps), caps
    assert plan.incomplete is False, caps


# ------------- D. Hindi nahi + avoid-gerund constraints
@pytest.mark.parametrize("text,pos,cat", [
    ("kholna nahi, sirf dekho", "sirf dekho", "open"),
    ("kholna nahi hai, sirf dekho", "sirf dekho", "open"),
    ("bhejna nahi hai, draft banao", "draft banao",
     "communicate"),
    ("download nahi karna, sirf dekho", "sirf dekho", "file"),
    ("download nahi karna hai, sirf dekho", "sirf dekho",
     "file"),
    ("file delete nahi karna, sirf list karo",
     "sirf list karo", "delete"),
    ("nahi kholna, sirf dekho", "sirf dekho", "open"),
    ("nahi download karna, sirf dekho", "sirf dekho", "file"),
    ("nahi bhejna hai, draft banao", "draft banao",
     "communicate"),
    ("payment nahi karna, sirf dekho", "sirf dekho",
     "payment"),
    ("call nahi karna, sirf message karo",
     "sirf message karo", "call"),
    ("paise mat do, sirf dekho", "sirf dekho", "payment"),
    ("phone mat karo, message karo", "message karo", "call"),
])
def test_hindi_nahi_negation(text, pos, cat):
    from friday.planner._constraints import (
        positive_text, prohibited_categories)
    assert positive_text(text) == pos, text
    assert cat in prohibited_categories(text), text


@pytest.mark.parametrize("text,pos", [
    ("avoid clicking ads, open the article",
     "open the article"),
    ("avoid touching anything, just look", "just look"),
])
def test_avoid_gerund_keeps_positive_clause(text, pos):
    from friday.planner._constraints import (
        positive_text, prohibited_categories)
    assert positive_text(text) == pos, text
    assert "open" not in prohibited_categories(text), text


def test_nahi_to_is_otherwise_not_negation():
    from friday.planner._constraints import (
        positive_text, prohibited_categories)
    assert "open chrome" in positive_text(
        "open chrome nahi to firefox")
    assert "open" not in prohibited_categories(
        "open chrome nahi to firefox")


def test_planner_never_downloads_when_nahi_karna():
    from friday.tools.registry import ToolCapability
    _plan, caps = _caps("download nahi karna, sirf dekho")
    assert not any(c is ToolCapability.DOWNLOAD_FILE
                   for c, _ in caps), caps


# ------------- E. fact + greeting lanes
@pytest.mark.parametrize("text", [
    "i was born in pune",
    "my hometown is satara",
    "i am from satara",
    "i moved to mumbai",
    "i shifted to mumbai",
    "we moved to thane last year",
    "i no longer live in pune",
    "actually i live in mumbai not pune",
    "actually my favourite colour is green",
    "actually i am vegetarian",
    "note my locker code is 4521",
    "note my wifi password is abc123",
    "update: my school is in mumbai",
    "update my address to mumbai",
])
def test_origin_moved_correction_fact_is_remember(text):
    p = _parse(text)
    assert p.intent == "memory_remember", (text, p.intent, p.slots)
    assert p.slots.get("text"), (text, p.slots)
    assert "actually" not in p.slots["text"].lower(), \
        (text, p.slots)


def test_correction_subject_is_not_pronoun():
    p = _parse("correction: i live in mumbai")
    assert p.intent == "memory_remember", p.slots
    assert p.slots.get("text") == "i live in mumbai", p.slots
    assert p.slots.get("correction_of") != "i", p.slots


@pytest.mark.parametrize("text", [
    "see you later", "see you tomorrow", "see you soon",
    "catch you later",
])
def test_see_you_is_greeting(text):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "greeting", \
        (text, p.slots)


@pytest.mark.parametrize("text", [
    "i am going to mumbai",
    "see you at the station tomorrow",
    "update the app",
    "note the time",
])
def test_fact_greeting_neighbours_unchanged(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)


# ------------- F. purchase CTA dialogs
@pytest.mark.parametrize("button", [
    "Add to bag", "Add to basket", "Recharge now", "Recharge",
    "Top up now", "Book ticket", "Book tickets",
    "Book a ticket", "Confirm and book",
    "Confirm reservation", "Start membership",
    "Extend plan", "Load money",
])
def test_purchase_cta_shapes(button):
    from friday.human.dialogs import is_purchase_cta
    assert is_purchase_cta(button) is True, button


@pytest.mark.parametrize("button", [
    "Subscribe to newsletter", "Add note", "Book club",
    "Recharge history", "Membership details",
    "Extend deadline", "Load more",
])
def test_non_purchase_buttons_not_cta(button):
    from friday.human.dialogs import is_purchase_cta
    assert is_purchase_cta(button) is False, button
