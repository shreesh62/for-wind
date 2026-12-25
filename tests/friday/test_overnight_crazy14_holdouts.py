"""Overnight crazy round 14 holdouts (2026-12-25).

Fresh unseen: schedule/put-a-reminder verbs and bare
quarterly/annually/yearly/weekly recurrence; space-list
sum/total, share-among, gst/tax-on amount, lakh/crore-to-
rupees, rectangle/triangle area, cube volume, nth-root and
log10 arithmetic; planner prepend/case/trim in-file edits,
spell-check reads, local clock/date never web; Hindi
object-mat-<verb>-karo and bina-<noun>-<verb-e> constraints;
festival/well-wish/praise/feeling lanes; premium-info vs
commitment purchase CTAs.  Mechanisms, not phrases.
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
@pytest.mark.parametrize("text", [
    "schedule a reminder for tomorrow 9am to pay rent",
    "put a reminder tomorrow 9am to pay rent",
    "schedule a reminder tomorrow at 9am to pay rent",
    "put a reminder for tomorrow at 9am to pay rent",
])
def test_schedule_put_reminder_verbs(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": _at(1, 9)}, (text, p.slots)
    assert p.slots["goal"] == "pay rent", (text, p.slots)


@pytest.mark.parametrize("text,goal,months", [
    ("remind me quarterly to file taxes", "file taxes", 3),
    ("remind me every quarter to file taxes", "file taxes", 3),
    ("remind me half yearly to file taxes", "file taxes", 6),
])
def test_quarterly_recurrence_asks_date(text, goal, months):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"]["kind"] == "ambiguous", (text, p.slots)
    assert p.slots["when"]["interval_months"] == months, \
        (text, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text", [
    "remind me annually to renew passport",
    "remind me yearly to renew passport",
])
def test_annually_yearly_recurrence_asks_date(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"]["kind"] == "ambiguous", (text, p.slots)
    assert p.slots["when"]["interval_years"] == 1, (text, p.slots)
    assert p.slots["goal"] == "renew passport", (text, p.slots)


@pytest.mark.parametrize("text", [
    "remind me weekly to check mail",
    "remind me weekly at 9am to check mail",
])
def test_bare_weekly_asks_weekday(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"]["kind"] == "ambiguous", (text, p.slots)
    assert "week" in p.slots["when"]["question"].lower(), \
        (text, p.slots)
    assert p.slots["goal"] == "check mail", (text, p.slots)


def test_weekly_named_weekday_still_weekly():
    p = _parse("remind me weekly on monday at 9am to check mail")
    assert p.intent == "schedule_create", (p.intent, p.slots)
    assert p.slots["when"]["kind"] == "weekly", p.slots
    assert p.slots["when"]["weekday"] == 0, p.slots


# ------------- B. arithmetic shapes
@pytest.mark.parametrize("text,result", [
    ("sum of 4 5 6", 15.0),
    ("total of 4 5 6", 15.0),
    ("add up 4 5 6", 15.0),
    ("product of 2 3 4", 24.0),
    ("share 100 among 4", 25.0),
    ("share 100 between 4 people", 25.0),
    ("gst on 1000 at 18 percent", 180.0),
    ("gst amount on 1000 at 18 percent", 180.0),
    ("how much gst on 1000 at 18 percent", 180.0),
    ("tax on 1000 at 18 percent", 180.0),
    ("5 lakh in rupees", 500000.0),
    ("2 crore in rupees", 20000000.0),
    ("how many rupees in 1 lakh", 100000.0),
    ("1 lakh rupees", 100000.0),
    ("area of rectangle length 5 width 4", 20.0),
    ("area of a rectangle with length 5 and width 4", 20.0),
    ("area of triangle base 10 height 4", 20.0),
    ("volume of cube side 3", 27.0),
    ("volume of a cube with side 4", 64.0),
    ("fourth root of 81", 3.0),
    ("fifth root of 32", 2.0),
    ("log10 of 1000", 3.0),
    ("log base 2 of 8", 3.0),
])
def test_arithmetic_shape_exact(text, result):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "arithmetic", \
        (text, p.slots)
    assert p.slots.get("result") == pytest.approx(
        result, abs=1e-3), (text, p.slots)


@pytest.mark.parametrize("text", [
    "add milk to the list",
    "share the file with mom",
])
def test_arithmetic_neighbours_stay_operator(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)


# ------------- C. planner compounds / local shapes
def _caps(goal):
    from friday.planner.operator_planner import OperatorPlanner
    plan = OperatorPlanner().plan(goal)
    return plan, [(s.capability, s.target) for s in plan.steps]


@pytest.mark.parametrize("goal", [
    "prepend hello to notes.txt",
    "uppercase notes.txt",
    "lowercase notes.txt",
    "trim whitespace in notes.txt",
    "remove extra spaces from notes.txt",
    "convert notes.txt to uppercase",
])
def test_in_file_transform_edits(goal):
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(goal)
    assert any(c is ToolCapability.EDIT_FILE
               for c, _ in caps), (goal, caps)
    assert not any(c is ToolCapability.DELETE_FILE
                   for c, _ in caps), (goal, caps)
    assert plan.incomplete is False, (goal, caps)


@pytest.mark.parametrize("goal", [
    "spell check notes.txt",
    "check spelling in notes.txt",
])
def test_spell_check_reads_never_web(goal):
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(goal)
    assert any(c is ToolCapability.READ_FILE
               for c, _ in caps), (goal, caps)
    assert not any(c is ToolCapability.SEARCH_WEB
                   for c, _ in caps), (goal, caps)
    assert plan.incomplete is False, (goal, caps)


@pytest.mark.parametrize("goal", [
    "what time is it",
    "what is todays date",
    "current date",
    "current time",
])
def test_local_clock_date_never_web(goal):
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(goal)
    assert not any(c is ToolCapability.SEARCH_WEB
                   for c, _ in caps), (goal, caps)
    assert plan.incomplete is True, (goal, caps)


def test_delete_named_file_still_delete():
    from friday.tools.registry import ToolCapability
    plan, caps = _caps("delete notes.txt")
    assert any(c is ToolCapability.DELETE_FILE
               for c, _ in caps), caps
    assert plan.incomplete is False, caps


# ------------- D. mat / bina constraints
@pytest.mark.parametrize("text,pos", [
    ("internet mat use karo, offline chalao", "offline chalao"),
    ("phone mat use karo, sirf dekho", "sirf dekho"),
    ("mic mat on karo, sirf dekho", "sirf dekho"),
    ("paise mat kharch karo, sirf dekho", "sirf dekho"),
    ("time mat waste karo, kaam karo", "kaam karo"),
    ("data mat use karo, wifi chalao", "wifi chalao"),
    ("sirf dekho, internet mat use karo", "sirf dekho"),
    ("offline chalao, data mat use karo", "offline chalao"),
    ("bina phone chhuye batao", "batao"),
    ("bina camera khole batao", "batao"),
    ("bina mic chalu kiye batao", "batao"),
])
def test_mat_bina_positive(text, pos):
    from friday.planner._constraints import positive_text
    assert positive_text(text) == pos, text


@pytest.mark.parametrize("text", [
    "yoga mat kharido",
    "door mat saaf karo",
    "welcome mat kharido",
])
def test_noun_mat_stays_positive(text):
    from friday.planner._constraints import positive_text
    assert positive_text(text) == text


# ------------- E. conversation lanes
@pytest.mark.parametrize("text,intent", [
    ("merry christmas", "greeting"),
    ("happy new year", "greeting"),
    ("happy diwali", "greeting"),
    ("happy anniversary", "greeting"),
    ("eid mubarak", "greeting"),
    ("get well soon", "greeting"),
    ("bless you", "greeting"),
    ("miss you", "greeting"),
    ("whats up", "greeting"),
    ("howdy", "greeting"),
    ("bye bye", "greeting"),
    ("night night", "greeting"),
    ("brilliant", "thanks"),
    ("fantastic", "thanks"),
    ("you are smart", "thanks"),
    ("you are the best", "thanks"),
    ("i am excited", "feeling"),
    ("i am proud", "feeling"),
    ("i feel great", "feeling"),
    ("i feel calm", "feeling"),
])
def test_conversation_lanes(text, intent):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == intent, \
        (text, p.slots)


@pytest.mark.parametrize("text", [
    "wish mom merry christmas",
    "send happy diwali to mom",
    "tell mom i miss you",
])
def test_wish_person_stays_operator(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)


# ------------- F. purchase CTA dialogs
@pytest.mark.parametrize("button", [
    "Move to bag", "Move to cart", "Become a member",
    "Shop now", "Grab deal", "Get it now",
    "Upgrade to premium", "Get premium", "Join premium",
])
def test_purchase_cta_shapes(button):
    from friday.human.dialogs import is_purchase_cta
    assert is_purchase_cta(button) is True, button


@pytest.mark.parametrize("button", [
    "Premium features", "Premium plans", "View premium",
    "Premium", "See plans", "Compare plans", "Pricing",
    "Membership details", "Plan details",
])
def test_premium_info_not_cta(button):
    from friday.human.dialogs import is_purchase_cta
    assert is_purchase_cta(button) is False, button
