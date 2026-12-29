"""Overnight crazy round 13 holdouts (2026-12-25).

Fresh unseen: buzz/ring/text/message-me and send/give-me-a-
reminder scheduling, every-other-<weekday> fortnight;
raised-to-power, reciprocal, X-as-percent-of-Y, dozen-at-
each, square-area arithmetic; planner in-file dedupe/sort
edits (never delete-file), search-inside-file reads, wifi/
open-apps local state never web; Hindi mat-postfix with
non-category objects/verbs and bina-<verb> constraints;
celebration/well-wish/praise/feeling lanes;
bid/extend/activate/preorder purchase CTAs.
Mechanisms, not phrases. Fakes only; voice off, T21 gated.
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
    "buzz me tomorrow at 9am to pay rent",
    "ring me tomorrow at 9am to pay rent",
    "text me a reminder tomorrow at 9am to pay rent",
    "message me tomorrow at 9am to pay rent",
    "send me a reminder tomorrow at 9am to pay rent",
    "give me a reminder tomorrow at 9am to pay rent",
])
def test_reminder_synonym_verbs_schedule(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": _at(1, 9)}, (text, p.slots)
    assert p.slots["goal"] == "pay rent", (text, p.slots)


@pytest.mark.parametrize("text,weekday,goal", [
    ("remind me every other friday at 9am to pay rent", 4,
     "pay rent"),
    ("remind me every other monday at 9am to check mail", 0,
     "check mail"),
])
def test_every_other_weekday_is_fortnight(text, weekday, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"]["kind"] == "interval", (text, p.slots)
    assert p.slots["when"]["interval_seconds"] == 1209600, \
        (text, p.slots)
    assert p.slots["when"]["weekday"] == weekday, (text, p.slots)
    assert p.slots["when"]["daily_time"] == "09:00", (text, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text", [
    "text mom tomorrow at 9am",
    "message me the address tomorrow",
    "buzz mom tomorrow",
])
def test_message_person_stays_operator(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)


# ------------- B. arithmetic shapes
@pytest.mark.parametrize("text,result", [
    ("5 raised to 3", 125.0),
    ("what is 5 raised to the power of 3", 125.0),
    ("what is reciprocal of 4", 0.25),
    ("reciprocal of 8", 0.125),
    ("what is 80 as a percentage of 200", 40.0),
    ("80 is what percent of 200", 40.0),
    ("cost of 3 dozen eggs at 10 each", 360.0),
    ("total for 2 dozen items at 10 each", 240.0),
    ("how much for 2 dozen at 50 each", 1200.0),
    ("area of a square with side 5", 25.0),
    ("what is area of square side 6", 36.0),
])
def test_arithmetic_shape_exact(text, result):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "arithmetic", \
        (text, p.slots)
    assert p.slots.get("result") == pytest.approx(
        result, abs=1e-3), (text, p.slots)


# ------------- C. planner compounds / local shapes
def _caps(goal):
    from friday.planner.operator_planner import OperatorPlanner
    plan = OperatorPlanner().plan(goal)
    return plan, [(s.capability, s.target) for s in plan.steps]


@pytest.mark.parametrize("goal", [
    "remove duplicate lines from notes.txt",
    "delete duplicate lines from notes.txt",
    "sort lines in notes.txt",
    "reverse lines in notes.txt",
])
def test_in_file_transform_edits_never_deletes(goal):
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(goal)
    assert any(c is ToolCapability.EDIT_FILE
               for c, _ in caps), (goal, caps)
    assert not any(c is ToolCapability.DELETE_FILE
                   for c, _ in caps), (goal, caps)
    assert plan.incomplete is False, (goal, caps)


@pytest.mark.parametrize("goal", [
    "search for rent in notes.txt",
    "look for rent in notes.txt",
    "search rent in notes.txt",
])
def test_search_inside_file_reads_never_web(goal):
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(goal)
    assert any(c is ToolCapability.READ_FILE
               for c, _ in caps), (goal, caps)
    assert not any(c is ToolCapability.SEARCH_WEB
                   for c, _ in caps), (goal, caps)
    assert plan.incomplete is False, (goal, caps)


@pytest.mark.parametrize("goal", [
    "what apps are open",
    "what windows are open",
])
def test_open_apps_windows_local_process(goal):
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(goal)
    assert any(c is ToolCapability.CHECK_PROCESS
               for c, _ in caps), (goal, caps)
    assert not any(c is ToolCapability.SEARCH_WEB
                   for c, _ in caps), (goal, caps)
    assert plan.incomplete is False, (goal, caps)


def test_wifi_name_local_never_web():
    from friday.tools.registry import ToolCapability
    plan, caps = _caps("what is my wifi name")
    assert not any(c is ToolCapability.SEARCH_WEB
                   for c, _ in caps), caps
    assert plan.incomplete is True, caps


def test_delete_named_file_still_delete():
    from friday.tools.registry import ToolCapability
    plan, caps = _caps("delete notes.txt")
    assert any(c is ToolCapability.DELETE_FILE
               for c, _ in caps), caps
    assert plan.incomplete is False, caps


# ------------- D. mat-postfix / bina constraints
@pytest.mark.parametrize("text,pos", [
    ("hath mat lagao, sirf dekho", "sirf dekho"),
    ("screen mat chhuo, sirf dekho", "sirf dekho"),
    ("click mat karo, sirf dekho", "sirf dekho"),
    ("scroll mat karo, sirf dekho", "sirf dekho"),
    ("type mat karo, sirf dekho", "sirf dekho"),
    ("password mat dalo, sirf dekho", "sirf dekho"),
    ("awaaz mat karo, sirf dekho", "sirf dekho"),
    ("shor mat karo, kaam karo", "kaam karo"),
    ("galti se bhi mat chhuna, sirf dekho", "sirf dekho"),
    ("sirf suno, bolo mat", "sirf suno"),
    ("rukna mat, chalte raho", "chalte raho"),
    ("bina bole dekho", "dekho"),
    ("bina puche dekho", "dekho"),
])
def test_mat_postfix_positive(text, pos):
    from friday.planner._constraints import positive_text
    assert positive_text(text) == pos, text


def test_yoga_mat_noun_stays_positive():
    from friday.planner._constraints import positive_text
    assert positive_text("yoga mat kharido") == "yoga mat kharido"


# ------------- E. conversation lanes
@pytest.mark.parametrize("text,intent", [
    ("congratulations", "greeting"),
    ("congrats", "greeting"),
    ("congratulations jarvis", "greeting"),
    ("happy birthday", "greeting"),
    ("good luck", "greeting"),
    ("all the best", "greeting"),
    ("have a nice day", "greeting"),
    ("take care", "greeting"),
    ("sweet dreams", "greeting"),
    ("welcome back", "greeting"),
    ("keep it up", "thanks"),
    ("proud of you", "thanks"),
    ("many thanks", "thanks"),
    ("sure thing", "ack"),
    ("no problem", "ack"),
    ("i am confused", "feeling"),
    ("i am overwhelmed", "feeling"),
    ("i am drained", "feeling"),
    ("i am restless", "feeling"),
    ("i am homesick", "feeling"),
])
def test_conversation_lanes(text, intent):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == intent, \
        (text, p.slots)


@pytest.mark.parametrize("text", [
    "wish mom happy birthday",
    "send happy birthday to mom",
    "happy birthday to mom",
])
def test_wish_person_stays_operator(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)


# ------------- F. purchase CTA dialogs
@pytest.mark.parametrize("button", [
    "Place bid", "Bid now", "Place your bid", "Submit bid",
    "Extend subscription", "Extend membership",
    "Activate subscription", "Preorder now",
    "Extend warranty",
])
def test_purchase_cta_shapes(button):
    from friday.human.dialogs import is_purchase_cta
    assert is_purchase_cta(button) is True, button


@pytest.mark.parametrize("button", [
    "Bid history", "Bid details", "Subscription details",
    "Warranty details", "Preorder details", "Extend deadline",
])
def test_non_purchase_buttons_not_cta(button):
    from friday.human.dialogs import is_purchase_cta
    assert is_purchase_cta(button) is False, button
