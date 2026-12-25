"""Overnight crazy round 11 holdouts (2026-12-25).

Fresh unseen: set/create-reminder + from-now/from-today +
next-week/next-month-on-the + every-second-weekday +
fortnightly scheduling, a-third/a-fifth + lakh-thousand
scale conversion + GST-total + even/odd arithmetic,
planner read-explain/fix-spelling/summarize-save/
translate-save/site-search/disk-space/translate-text,
instead-of/rather-than + paise-mat-bhejo + read-only/
no-login constraints, my-X-is-Y fact + greeting/ack/
feeling lanes, purchase-CTA tip/book-object/finish-
booking/payment-continue shapes. Mechanisms, not phrases.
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
@pytest.mark.parametrize("text,run_at,goal", [
    ("set a reminder for tomorrow 9am to pay rent",
     _at(1, 9), "pay rent"),
    ("create a reminder to pay rent tomorrow at 9am",
     _at(1, 9), "pay rent"),
    ("add a reminder to pay rent tomorrow at 9am",
     _at(1, 9), "pay rent"),
    ("remind me 2 days from now at 9am to pay rent",
     _at(2, 9), "pay rent"),
    ("remind me a week from today at 9am to pay rent",
     _at(7, 9), "pay rent"),
    ("remind me next week at 9am to pay rent",
     _at(7, 9), "pay rent"),
    ("remind me next month on the 5th at 9am to pay rent",
     _at(11, 9), "pay rent"),
    ("wake me up at 6 tomorrow morning", _at(1, 6), "wake up"),
])
def test_schedule_shape_exact(text, run_at, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": run_at}, (text, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text,goal", [
    ("remind me every second monday at 9am to exercise",
     "exercise"),
    ("remind me every alternate monday at 9am to exercise",
     "exercise"),
    ("remind me fortnightly at 9am to pay rent", "pay rent"),
])
def test_fortnightly_recurrence_is_interval(text, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    when = p.slots["when"]
    assert when["kind"] == "interval", (text, p.slots)
    assert when["interval_seconds"] == 14 * 86400, (text, p.slots)
    assert when["daily_time"] == "09:00", (text, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


def test_abbreviated_weekday_list_goal_clean():
    p = _parse("remind me every mon, wed and fri at 9am "
               "to exercise")
    assert p.intent == "schedule_create", p.slots
    assert p.slots["when"] == {
        "kind": "weekly", "weekday": 0,
        "weekdays": [0, 2, 4], "daily_time": "09:00"}, p.slots
    assert p.slots["goal"] == "exercise", p.slots


# ------------- B. arithmetic shapes
@pytest.mark.parametrize("text,result", [
    ("what is a third of 90", 30.0),
    ("what is a fifth of 100", 20.0),
    ("what is a sixth of 60", 10.0),
    ("what is 1 lakh in thousands", 100.0),
    ("what is 3 lakh in thousand", 300.0),
    ("how many thousands in 1 lakh", 100.0),
    ("what is 50 thousand in lakh", 0.5),
    ("what is 2 crore in thousands", 20000.0),
    ("what is 500 with 18% gst", 590.0),
    ("add 18% gst to 500", 590.0),
    ("what is 500 plus 18% gst", 590.0),
    ("is 20 even", 1.0),
    ("is 7 odd", 1.0),
    ("is 7 even", 0.0),
    ("is 20 odd", 0.0),
])
def test_arithmetic_shape_exact(text, result):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "arithmetic", \
        (text, p.slots)
    assert p.slots.get("result") == pytest.approx(
        result, abs=1e-4), (text, p.slots)


@pytest.mark.parametrize("text", [
    "a third person view",
    "add gst to the invoice",
])
def test_arithmetic_neighbour_stays_operator(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)


# ------------- C. planner compounds / local shapes
def _caps(goal):
    from friday.planner.operator_planner import OperatorPlanner
    plan = OperatorPlanner().plan(goal)
    return plan, [(s.capability, s.target) for s in plan.steps]


def test_read_and_explain_generates():
    from friday.tools.registry import ToolCapability
    plan, caps = _caps("read notes.txt and explain it")
    assert any(c is ToolCapability.READ_FILE
               for c, _ in caps), caps
    assert any(c is ToolCapability.GENERATE_TEXT
               for c, _ in caps), caps
    assert plan.incomplete is False, caps


def test_open_and_fix_spelling_edits():
    from friday.tools.registry import ToolCapability
    plan, caps = _caps("open notes.txt and fix spelling")
    assert any(c is ToolCapability.EDIT_FILE
               for c, _ in caps), caps
    assert plan.incomplete is False, caps


def test_summarize_and_save_reads_summarizes_creates():
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(
        "summarize report.pdf and save summary to summary.txt")
    for want in (ToolCapability.READ_FILE,
                 ToolCapability.SUMMARIZE,
                 ToolCapability.CREATE_FILE):
        assert any(c is want for c, _ in caps), caps
    assert plan.incomplete is False, caps


def test_translate_file_and_save_reads_generates_creates():
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(
        "translate notes.txt to hindi and save it")
    for want in (ToolCapability.READ_FILE,
                 ToolCapability.GENERATE_TEXT,
                 ToolCapability.CREATE_FILE):
        assert any(c is want for c, _ in caps), caps
    assert plan.incomplete is False, caps


@pytest.mark.parametrize("goal", [
    "search youtube for cricket highlights",
    "search spotify for yellow",
    "open youtube and search for cricket",
])
def test_site_search_never_web_search(goal):
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(goal)
    assert not any(c is ToolCapability.SEARCH_WEB
                   for c, _ in caps), (goal, caps)
    assert any(c in (ToolCapability.OPERATE_WEBSITE,
                     ToolCapability.NAVIGATE_URL,
                     ToolCapability.OPEN_APPLICATION)
               for c, _ in caps), (goal, caps)


def test_disk_space_left_never_web():
    from friday.tools.registry import ToolCapability
    plan, caps = _caps("how much space is left on disk")
    assert not any(c is ToolCapability.SEARCH_WEB
                   for c, _ in caps), caps
    assert plan.incomplete is True, caps


def test_translate_bare_text_generates():
    from friday.tools.registry import ToolCapability
    plan, caps = _caps("translate hello to hindi")
    assert any(c is ToolCapability.GENERATE_TEXT
               for c, _ in caps), caps
    assert plan.incomplete is False, caps


# ------------- D. instead-of / read-only constraints
@pytest.mark.parametrize("text,pos,cat", [
    ("instead of downloading, stream it", "stream it", "file"),
    ("stream it instead of downloading", "stream it", "file"),
    ("rather than calling, message mom", "message mom",
     "call"),
    ("message mom rather than calling her", "message mom",
     "call"),
    ("paise mat bhejo, sirf dekho", "sirf dekho", "payment"),
    ("phone mat lagao, message karo", "message karo", "call"),
    ("read only, no edits", "read only", "file"),
    ("view only, do not edit", "view only", "file"),
    ("don't log in, just browse", "just browse", "open"),
    ("do not sign in, browse as guest", "browse as guest",
     "open"),
])
def test_instead_readonly_login_constraints(text, pos, cat):
    from friday.planner._constraints import (
        positive_text, prohibited_categories)
    assert positive_text(text) == pos, text
    assert cat in prohibited_categories(text), text


def test_planner_never_downloads_when_instead_of():
    from friday.tools.registry import ToolCapability
    _plan, caps = _caps("instead of downloading, stream it")
    assert not any(c is ToolCapability.DOWNLOAD_FILE
                   for c, _ in caps), caps


# ------------- E. fact + greeting lanes
@pytest.mark.parametrize("text", [
    "my mother's name is kanchan",
    "my father's name is dilip",
    "my best friend is rahul",
    "my pet dog is called bruno",
    "my school name is dav",
    "i know hindi and english",
    "i live with my parents",
    "i go to dav school",
    "i am a student",
])
def test_my_x_is_y_fact_is_remember(text):
    p = _parse(text)
    assert p.intent == "memory_remember", (text, p.intent, p.slots)
    assert p.slots.get("text") == text, (text, p.slots)


@pytest.mark.parametrize("text,intent", [
    ("hello there", "greeting"),
    ("my bad", "ack"),
    ("i am hungry", "feeling"),
    ("i am thirsty", "feeling"),
])
def test_greeting_ack_feeling_lanes(text, intent):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == intent, \
        (text, p.slots)


def test_forget_it_is_cancel_not_memory_forget():
    p = _parse("forget it")
    assert p.intent == "cancel", (p.intent, p.slots)


def test_sure_is_confirm_yes():
    p = _parse("sure")
    assert p.intent == "confirm_yes", (p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "my phone is ringing",
    "i know the answer",
    "hello jarvis open chrome",
])
def test_fact_neighbour_unchanged(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)


# ------------- F. purchase CTA dialogs
@pytest.mark.parametrize("button", [
    "Tip now", "Add tip", "Leave a tip", "Book flight",
    "Book a seat", "Reserve a table", "Finish booking",
    "Continue to payment", "Activate plan", "Settle bill",
    "Clear dues", "Cash out", "Enroll now", "Sign up now",
])
def test_purchase_cta_shapes(button):
    from friday.human.dialogs import is_purchase_cta
    assert is_purchase_cta(button) is True, button


@pytest.mark.parametrize("button", [
    "Tip of the day", "Book club", "Flight details",
    "View plans", "Table of contents", "Seat map",
])
def test_non_purchase_buttons_not_cta(button):
    from friday.human.dialogs import is_purchase_cta
    assert is_purchase_cta(button) is False, button
