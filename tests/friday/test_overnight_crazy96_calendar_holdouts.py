"""Overnight crazy96 calendar/scheduling holdouts (2026-12-25).

No calendar subsystem exists: events are schedule jobs (or
operator GUI work for a real calendar app).  These pin exact
end states through parser + engine with fake surfaces only:
event shapes EN/Hinglish/Marathi/Devanagari, ranges/duration,
recurrence, invite/send gating, negation/deferral/reported
speech, cancel/reschedule/skip-one vs series, conflicts,
dedupe, corrupt times, honest calendar reads.  Voice off,
T21 gated, no sends, no PC.
"""
from __future__ import annotations

import datetime
import os
from zoneinfo import ZoneInfo

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

IST = ZoneInfo("Asia/Kolkata")
# Friday 2026-12-25 10:00 IST.
NOW = datetime.datetime(2026, 12, 25, 10, 0, tzinfo=IST).timestamp()


def _parse(text, now=NOW):
    from friday.conversation.parser import parse
    return parse(text, now=now, tz="Asia/Kolkata")


def _at(year, month, day, hour=9, minute=0):
    return datetime.datetime(
        year, month, day, hour, minute, tzinfo=IST).timestamp()


def _panel(tmp_path, now=NOW):
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile, ProfileStore)
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    panel.conversation.clock = lambda: now
    panel.scheduler.clock = lambda: now
    return panel


# ---------- A. event-create shapes ----------
@pytest.mark.parametrize("text,run_at,goal_part", [
    ("schedule a dentist appointment tomorrow at 3 pm",
     _at(2026, 12, 26, 15), "dentist"),
    ("add meeting to calendar tomorrow 3 pm",
     _at(2026, 12, 26, 15), "meeting"),
    ("create an event tomorrow 3pm dentist",
     _at(2026, 12, 26, 15), "dentist"),
    ("add to calendar: dentist tomorrow 3 pm",
     _at(2026, 12, 26, 15), "dentist"),
    ("put a meeting on my calendar tomorrow 3 pm",
     _at(2026, 12, 26, 15), "meeting"),
    ("calendar me kal dopahar 3 baje meeting daal do",
     _at(2026, 12, 26, 15), "meeting"),
    ("calendar mein kal dopahar 3 baje dentist appointment add karo",
     _at(2026, 12, 26, 15), "dentist"),
    ("kal dopahar 3 baje meeting fix karo",
     _at(2026, 12, 26, 15), "meeting"),
    ("kal dopahar 3 baje meeting set kar do",
     _at(2026, 12, 26, 15), "meeting"),
    ("parso shaam 5 baje call rakho Rahul ke saath",
     _at(2026, 12, 27, 17), "Rahul"),
    ("next monday 9 am standup rakho",
     _at(2026, 12, 28, 9), "standup"),
    ("कल दोपहर 3 बजे मीटिंग रखो",
     _at(2026, 12, 26, 15), "मीटिंग"),
    ("उद्या दुपारी 3 वाजता मीटिंग ठेव",
     _at(2026, 12, 26, 15), "मीटिंग"),
    ("schedule meeting parso 3 baje dopahar",
     _at(2026, 12, 27, 15), "meeting"),
    ("schedule meeting month end 3 pm",
     _at(2026, 12, 31, 15), "meeting"),
    ("schedule dentist appointment 29 feb 2028 10 am",
     _at(2028, 2, 29, 10), "dentist"),
])
def test_event_create_shapes(text, run_at, goal_part):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"]["kind"] == "once", (text, p.slots)
    assert p.slots["when"]["run_at"] == run_at, (text, p.slots)
    assert goal_part in p.slots["goal"], (text, p.slots)
    assert not p.needs and not p.ambiguous, (text, p.needs)


@pytest.mark.parametrize("text", [
    "kal 3 baje meeting rakho",          # AM/PM unknown: clarify
    "schedule meeting tomorrow",          # no time
    "meeting rakho",                      # no day/time
    "kal meeting rakho",                  # day, no time
    "schedule an event",                  # nothing else
    "event banao kal",
    "schedule meeting at 3",              # bare hour, no day/meridiem
    "schedule meeting parso 3 baje",      # AM/PM unknown
])
def test_event_missing_time_clarifies(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.needs or p.ambiguous, (text, p.slots)


def test_event_engine_creates_exact_job(tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(
        "calendar me kal dopahar 3 baje meeting daal do", session="s")
    jobs = panel.scheduler.list()
    assert out["status"] == "done", out
    assert len(jobs) == 1 and jobs[0].next_run == _at(2026, 12, 26, 15)
    assert "meeting" in jobs[0].goal


# ---------- B. ranges / duration / fields preserved ----------
@pytest.mark.parametrize("text,start,end", [
    ("schedule meeting tomorrow 3 pm to 4 pm",
     _at(2026, 12, 26, 15), _at(2026, 12, 26, 16)),
    ("schedule meeting tomorrow 3-4 pm",
     _at(2026, 12, 26, 15), _at(2026, 12, 26, 16)),
    ("schedule meeting tomorrow 3:30-4:15 pm",
     _at(2026, 12, 26, 15, 30), _at(2026, 12, 26, 16, 15)),
    ("schedule meeting tomorrow from 3 pm to 4 pm",
     _at(2026, 12, 26, 15), _at(2026, 12, 26, 16)),
    ("schedule meeting tomorrow 11 pm to 12 am",
     _at(2026, 12, 26, 23), _at(2026, 12, 27, 0)),
    ("remind me call 3-4 pm tomorrow",
     _at(2026, 12, 26, 15), _at(2026, 12, 26, 16)),
])
def test_event_range_start_and_end(text, start, end):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"]["run_at"] == start, (text, p.slots)
    assert p.slots["when"].get("end_at") == end, (text, p.slots)


@pytest.mark.parametrize("text", [
    "schedule meeting tomorrow 4 pm to 3 pm",
    "schedule meeting tomorrow 3 pm to 3 pm",
    "schedule meeting tomorrow 3 pm for 0 minutes",
    "schedule meeting tomorrow 3 pm for -30 minutes",
])
def test_event_bad_range_or_duration_clarifies(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.needs or p.ambiguous, (text, p.slots)
    assert p.slots["when"]["kind"] == "ambiguous", (text, p.slots)


def test_event_range_goal_keeps_people_place(tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(
        "schedule meeting tomorrow 3 pm to 4 pm with Rahul "
        "at office", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, out
    assert jobs[0].next_run == _at(2026, 12, 26, 15)
    assert "Rahul" in jobs[0].goal and "office" in jobs[0].goal
    assert "16:00" in jobs[0].goal, out


@pytest.mark.parametrize("text,token", [
    ("schedule meeting tomorrow 3 pm at "
     "https://meet.google.com/abc-defg-hij",
     "https://meet.google.com/abc-defg-hij"),
    ("schedule call tomorrow 3 pm description budget review Q3",
     "budget review Q3"),
    ("schedule a dentist appointment tomorrow at 3 pm "
     "for 1 hour", "1 hour"),
    ("schedule meeting tomorrow 3 pm duration 45 minutes",
     "45 minutes"),
])
def test_event_fields_preserved_exactly(text, token):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert token in p.slots["goal"], (text, p.slots)


@pytest.mark.parametrize("text", [
    "all day event tomorrow holiday",
    "schedule holiday tomorrow all day",
    "tomorrow all-day holiday schedule karo",
    "kal pura din holiday hai calendar me dalo",
])
def test_all_day_event_clarifies_not_date_answer(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.needs or p.ambiguous, (text, p.slots)


# ---------- C. invite / send gating ----------
@pytest.mark.parametrize("text", [
    "schedule meeting tomorrow 3 pm and invite rahul@example.com",
    "schedule meeting tomorrow 3 pm and invite Rahul and Priya",
    "schedule meeting and email Rahul the invite tomorrow 3 pm",
    "schedule meeting tomorrow 3 pm and whatsapp Rahul",
    "schedule meeting tomorrow 3pm and message Rahul about it",
])
def test_invite_compound_is_consequential(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.consequential, (text, p.slots)


def test_invite_engine_confirm_gate_then_yes(tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(
        "schedule meeting tomorrow 3 pm and invite "
        "rahul@example.com", session="s")
    assert out["status"] == "confirm", out
    assert panel.scheduler.list() == [], out
    out2 = panel.conversation.handle("haan", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, out2
    assert "rahul@example.com" in jobs[0].goal


def test_invite_engine_confirm_gate_no_creates_nothing(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "schedule meeting and email Rahul the invite "
        "tomorrow 3 pm", session="s")
    panel.conversation.handle("nahi", session="s")
    assert panel.scheduler.list() == []


def test_remind_to_invite_is_self_reminder_not_send(tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(
        "remind me tomorrow 3 pm to invite Rahul to meeting",
        session="s")
    assert out["status"] == "done", out
    assert len(panel.scheduler.list()) == 1


def test_invite_negated_constraint_not_gated(tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(
        "schedule meeting tomorrow 3 pm, Rahul ko invite "
        "mat bhejna", session="s")
    assert out["status"] == "done", out
    jobs = panel.scheduler.list()
    assert len(jobs) == 1 and "invite" not in jobs[0].goal


@pytest.mark.parametrize("text", [
    "send calendar invite to Rahul for tomorrow 3 pm meeting",
    "Rahul ko kal 3 baje meeting ka invite bhejo",
    "invite Rahul to meeting tomorrow 3 pm",
])
def test_bare_invite_is_consequential(text):
    p = _parse(text)
    assert p.consequential, (text, p.intent, p.slots)
    assert p.intent != "schedule_create" or p.consequential


# ---------- D. negation / deferral / reported / maybe ----------
@pytest.mark.parametrize("text", [
    "meeting mat rakho kal",
    "calendar me mat dalo meeting",
    "don't schedule a meeting tomorrow",
    "meeting schedule mat karo",
    "kal meeting nahi rakhni hai",
    "abhi meeting mat rakho, baad me bataunga",
])
def test_negated_event_creates_nothing(tmp_path, text):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(text, session="s")
    assert panel.scheduler.list() == [], (text, out)
    assert out["intent"] != "operator_task", (text, out)


@pytest.mark.parametrize("text", [
    "baad me schedule karo meeting",
    "maybe schedule a meeting tomorrow 3 pm",
    "maybe remind me tomorrow 3 pm gym",
    "perhaps schedule meeting tomorrow 3 pm",
    "shayad kal meeting rakho 3 baje",
    "he said schedule a meeting tomorrow 3 pm",
    "mom said remind me tomorrow 3 pm dawai",
    "Rahul ne kaha kal 3 baje meeting rakho",
    "'schedule a meeting tomorrow 3 pm' ye likha tha",
    "agar kal meeting rakhi to bata dena",
    "if I say schedule meeting tomorrow then do it",
])
def test_deferred_maybe_reported_creates_nothing(tmp_path, text):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(text, session="s")
    assert panel.scheduler.list() == [], (text, out)
    assert out["status"] != "done" or \
        out["intent"] == "answer", (text, out)


# ---------- E. recurrence / skip / cancel / reschedule ----------
@pytest.mark.parametrize("text,kind,goal_part", [
    ("schedule team meeting every monday 9 am", "weekly", "team"),
    ("har somvaar subah 9 baje team meeting rakho", "weekly", "team"),
    ("roz subah 9 baje standup rakho", "daily", "standup"),
    ("schedule monthly review on 1st 10 am", "monthly", "review"),
    ("schedule birthday event every year 5 jan 9 am",
     "yearly", "birthday"),
])
def test_recurring_event_shapes(text, kind, goal_part):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"]["kind"] == kind, (text, p.slots)
    assert goal_part in p.slots["goal"], (text, p.slots)


def test_skip_one_meeting_gated_operator(tmp_path):
    # A meeting lives on the real calendar (crazy45 pin):
    # skip-one is confirm-gated operator work, and the
    # local series job is never silently mutated.
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "schedule team meeting every monday 9 am", session="s")
    before = panel.scheduler.list()[0]
    out = panel.conversation.handle(
        "skip next monday's meeting", session="s")
    assert out["intent"] == "operator_task", out
    assert out["status"] == "confirm", out
    jobs = panel.scheduler.list()
    assert len(jobs) == 1 and jobs[0].id == before.id
    assert jobs[0].next_run == before.next_run


@pytest.mark.parametrize("text", [
    "cancel every monday meeting",
    "cancel tomorrow's meeting",
    "reschedule tomorrow's meeting to 5 pm",
    "kal wali meeting cancel karo",
    "meeting cancel kar do kal ki",
    "delete the meeting from calendar",
    "har somvaar wali meeting cancel karo",
    "kal ki meeting 5 baje kar do",
])
def test_event_mutation_gated_operator(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.consequential, (text, p.slots)
    assert p.slots["goal"], (text, p.slots)


def test_cancel_meeting_no_job_honest(tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(
        "cancel tomorrow's meeting", session="s")
    assert out["status"] == "confirm", out
    assert panel.scheduler.list() == []
    out2 = panel.conversation.handle("nahi", session="s")
    assert panel.scheduler.list() == [], out2


# ---------- F. compound remind-before / conflict / dedupe ----------
def test_event_plus_remind_before_two_jobs(tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(
        "schedule meeting tomorrow 3pm and remind me "
        "30 minutes before", session="s")
    jobs = sorted(panel.scheduler.list(),
                  key=lambda j: j.next_run)
    assert len(jobs) == 2, out
    assert jobs[0].next_run == _at(2026, 12, 26, 14, 30)
    assert jobs[1].next_run == _at(2026, 12, 26, 15)
    assert "meeting" in jobs[1].goal


def test_remind_before_event_only_reminder(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "remind me 30 minutes before meeting tomorrow 3 pm",
        session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1
    assert jobs[0].next_run == _at(2026, 12, 26, 14, 30)


def test_conflict_warning_same_time(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "schedule meeting tomorrow 3 pm", session="s")
    out = panel.conversation.handle(
        "schedule dentist tomorrow 3 pm", session="s")
    assert len(panel.scheduler.list()) == 2, out
    assert out.get("conflicts"), out
    assert "meeting" in out["answer"], out


def test_duplicate_event_deduped(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "schedule meeting tomorrow 3 pm", session="s")
    out = panel.conversation.handle(
        "schedule meeting tomorrow 3 pm", session="s")
    assert len(panel.scheduler.list()) == 1, out
    assert out.get("duplicate"), out


def test_event_vs_reminder_vs_timer_distinct(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "set a timer for 30 minutes", session="s")
    panel.conversation.handle(
        "remind me in 30 minutes to call mom", session="s")
    panel.conversation.handle(
        "schedule meeting tomorrow 3 pm to 4 pm with Rahul",
        session="s")
    goals = [j.goal for j in panel.scheduler.list()]
    assert any("timer" in g for g in goals), goals
    assert any("call mom" in g for g in goals), goals
    assert any("Rahul" in g for g in goals), goals


# ---------- G. corrupt / invalid / timezone ----------
@pytest.mark.parametrize("text", [
    "schedule meeting on 31 feb at 3 pm",
    "schedule meeting 29 feb 2027 10 am",
    "schedule meeting 32 jan 3 pm",
    "schedule meeting 31 april 3 pm",
    "schedule meeting tomorrow 25 pm",
    "schedule meeting tomorrow 3:99 pm",
    "schedule meeting yesterday 3 pm",
])
def test_invalid_event_datetime_clarifies(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"]["kind"] == "ambiguous", (text, p.slots)
    assert p.needs or p.ambiguous, (text, p.slots)


def test_slash_date_is_day_month_consistent():
    # Indian locale DMY: 3/4 = 3 April, 13/4 valid, 4/13 invalid.
    p = _parse("schedule meeting on 3/4/2027 at 5 pm")
    assert p.slots["when"]["run_at"] == _at(2027, 4, 3, 17), p.slots
    p = _parse("schedule meeting on 4/13/2027 at 5 pm")
    assert p.slots["when"]["kind"] == "ambiguous", p.slots


@pytest.mark.parametrize("text,run_at,tz_name", [
    ("schedule meeting tomorrow 3 pm london time",
     datetime.datetime(2026, 12, 26, 15,
                       tzinfo=ZoneInfo("Europe/London")).timestamp(),
     "Europe/London"),
    ("schedule meeting tomorrow 9 am new york time",
     datetime.datetime(2026, 12, 26, 9,
                       tzinfo=ZoneInfo("America/New_York")).timestamp(),
     "America/New_York"),
])
def test_event_explicit_timezone(text, run_at, tz_name):
    p = _parse(text)
    assert p.slots["when"]["run_at"] == run_at, (text, p.slots)
    assert p.slots["when"].get("tz_name") == tz_name, p.slots


def test_event_default_timezone_is_profile_ist():
    p = _parse("schedule meeting tomorrow 3 pm")
    assert p.slots["when"]["run_at"] == _at(2026, 12, 26, 15)


# ---------- H. calendar reads honest, never invented ----------
@pytest.mark.parametrize("text", [
    "what is on my calendar tomorrow",
    "show my calendar for today",
    "calendar check karo kal ka",
    "show tomorrow's meetings",
    "list my events this week",
    "kal kya kya hai calendar me",
    "aaj ke events dikhao",
    "do I have any meeting tomorrow",
    "am I free tomorrow at 3 pm",
])
def test_calendar_read_not_memory_or_invented(tmp_path, text):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(text, session="s")
    assert out["intent"] in ("operator_task", "schedule_list"), \
        (text, out)
    assert panel.scheduler.list() == [], (text, out)


def test_schedule_list_shows_only_real_jobs(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "schedule meeting tomorrow 3 pm", session="s")
    out = panel.conversation.handle(
        "mere reminders dikhao", session="s")
    assert out["intent"] == "schedule_list", out
    assert "meeting" in out["answer"], out
    assert "dentist" not in out["answer"], out
