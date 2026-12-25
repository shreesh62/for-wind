"""Overnight crazy round 45 holdouts (2026-12-25).

Scheduling round 3, fresh unseen shapes: festival /
birthday / holiday-relative dates clarify instead of
guessing tomorrow; sunrise/sunset/fajr-relative asks an
exact clock; har-dusre-din alternate days and
hafte-mein-teen-baar frequency (named days build the
weekly set, unnamed days ask); timer pause/resume/extend
edit the existing job; reminder list / delete-all confirm
scoping (all means all, named means named); city timezone
names convert honestly (incl. current-time and conversion
questions); aadhe-ghante-pehle before-event offsets
subtract from the event, never add to now.  Mechanisms,
not phrases.  Fakes only; voice off, T21 gated.
"""
from __future__ import annotations

import datetime
import os
from zoneinfo import ZoneInfo

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
NOW = datetime.datetime(2026, 12, 25, 10, 0, tzinfo=IST).timestamp()


def _parse(text, **kw):
    from friday.conversation.parser import parse
    kw.setdefault("now", NOW)
    kw.setdefault("tz", "Asia/Kolkata")
    return parse(text, **kw)


def _at(day, hour=9, minute=0, month=12, year=2026):
    return datetime.datetime(
        year, month, day, hour, minute, tzinfo=IST).timestamp()


# ------------- A. festival / birthday / holiday relative
@pytest.mark.parametrize("text", [
    "remind me Diwali ke agle din subah 9 baje mithaas baantna",
    "remind me Diwali par subah 9 baje puja",
    "remind me Holi ke agle din 9 am rang saaf karna",
    "remind me Eid ke din 9 am dost ko call",
    "remind me Christmas par 9 am gift dena",
    "remind me birthday par subah 9 baje cake lana",
    "remind me mere birthday par 9 am party",
    "remind me mom ke birthday par 9 am phool",
    "remind me anniversary par 9 am dinner book karna",
    "remind me chhutti wale din 9 am sona",
    "remind me holiday par 9 am trip plan",
    "remind me Diwali se ek din pehle 9 am safai",
    "remind me rakhi par 9 am behen ko call",
    "remind me new year par 9 am resolution",
    "remind me janamdin par 9 am cake",
    "remind me shaadi par 9 am taiyaar hona",
])
def test_festival_relative_asks_date_not_guess(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"]["kind"] == "ambiguous", (text, p.slots)
    assert "date" in p.slots["when"]["question"].lower(), \
        (text, p.slots)
    assert "when" in p.needs, (text, p.needs)


@pytest.mark.parametrize("text,run_at", [
    # An explicit calendar date settles it: no re-ask.
    ("remind me 1 january new year par 9 am resolution",
     _at(1, month=1, year=2027)),
    ("remind me birthday 12 january ko 9 am cake",
     _at(12, month=1, year=2027)),
    ("remind me kal 9 am birthday cake lana", _at(26)),
    ("remind me tomorrow 9 am diwali shopping", _at(26)),
])
def test_festival_with_explicit_date_schedules(text, run_at):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": run_at}, (text, p.slots)


# ------------- B. sunrise / sunset / prayer relative
@pytest.mark.parametrize("text", [
    "remind me sunrise par walk",
    "remind me sunset par walk",
    "remind me fajr par uthna",
    "remind me suraj nikalte hi walk",
    "remind me suraj doobne par ghar aana",
    "remind me maghrib par namaz",
    "remind me dawn par uthna",
    "remind me dusk par walk",
    "remind me subah suraj ugte hi yoga",
    "remind me kal sunrise par walk",
    "alarm lagao sunrise se pehle",
])
def test_sun_relative_asks_exact_clock(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"]["kind"] == "ambiguous", (text, p.slots)
    q = p.slots["when"]["question"].lower()
    assert "time" in q or "baje" in q, (text, p.slots)
    assert "when" in p.needs, (text, p.needs)


@pytest.mark.parametrize("text,run_at", [
    ("remind me kal 6:30 am sunrise par walk",
     _at(26, 6, 30)),
    ("remind me tomorrow 9 am sunrise photo edit", _at(26)),
])
def test_sun_with_explicit_clock_schedules(text, run_at):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": run_at}, (text, p.slots)


# ------------- C. alternate days / weekly frequency
@pytest.mark.parametrize("text,days", [
    ("remind me har dusre din subah 9 baje dawai", 2),
    ("remind me every other day 9 am medicine", 2),
    ("remind me alternate days 9 am medicine", 2),
    ("remind me ek din chhod ke 9 am dawai", 2),
    ("remind me har teesre din 9 am dawai", 3),
    ("remind me every third day 9 am medicine", 3),
    ("remind me har chauthe din 9 am dawai", 4),
    ("remind me every fourth day 9 am medicine", 4),
    ("remind me har paanchve din 9 am dawai", 5),
])
def test_alternate_days_interval(text, days):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    w = p.slots["when"]
    assert w["kind"] == "interval", (text, p.slots)
    assert w["interval_seconds"] == days * 86400, (text, p.slots)
    assert w["daily_time"] == "09:00", (text, p.slots)


@pytest.mark.parametrize("text,n", [
    ("remind me hafte mein teen baar subah 9 baje gym", 3),
    ("remind me hafte mein do baar 9 am gym", 2),
    ("remind me three times a week 9 am gym", 3),
    ("remind me twice a week 9 am gym", 2),
    ("remind me hafte mein chaar baar 9 am gym", 4),
])
def test_frequency_without_days_asks_days(text, n):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    w = p.slots["when"]
    assert w["kind"] == "ambiguous", (text, p.slots)
    assert w.get("frequency_per_week") == n, (text, p.slots)
    assert "when" in p.needs, (text, p.needs)


def test_frequency_with_named_days_builds_weekly_set():
    p = _parse(
        "remind me hafte mein teen baar monday wednesday "
        "friday 9 am gym")
    assert p.intent == "schedule_create", (p.intent, p.slots)
    assert p.slots["when"] == {
        "kind": "weekly", "weekday": 0,
        "weekdays": [0, 2, 4], "daily_time": "09:00"}, p.slots
    assert p.slots["goal"] == "gym", p.slots


def test_frequency_day_count_mismatch_asks():
    p = _parse(
        "remind me hafte mein teen baar monday friday 9 am gym")
    assert p.slots["when"]["kind"] == "ambiguous", p.slots
    assert p.slots["when"].get("frequency_per_week") == 3, p.slots


def test_frequency_named_days_no_time_asks_time_only():
    p = _parse(
        "remind me hafte mein teen baar monday wednesday "
        "friday gym")
    w = p.slots["when"]
    assert w["kind"] == "ambiguous", p.slots
    assert w.get("weekdays") == [0, 2, 4], p.slots
    assert "time" in w["question"].lower(), p.slots


def test_roz_plus_alternate_is_contradiction_ask():
    p = _parse("remind me roz dusre din 9 am dawai")
    assert p.slots["when"]["kind"] == "ambiguous", p.slots


# ------------- D. timer pause / resume / extend
@pytest.mark.parametrize("text,action", [
    ("pause the timer", "pause"),
    ("timer pause karo", "pause"),
    ("timer rok do", "pause"),
    ("pause reminder", "pause"),
    ("resume the timer", "resume"),
    ("timer resume karo", "resume"),
    ("timer phir se chalu karo", "resume"),
    ("resume reminder", "resume"),
])
def test_timer_pause_resume_is_edit_not_create(text, action):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent, p.slots)
    assert p.slots.get("action") == action, (text, p.slots)


@pytest.mark.parametrize("text,secs", [
    ("extend the timer by 5 minutes", 300),
    ("timer 5 minute badha do", 300),
    ("timer mein 5 minute aur add karo", 300),
    ("add 5 minutes to the timer", 300),
    ("extend reminder by 10 minutes", 600),
    ("reminder 1 ghanta badha do", 3600),
])
def test_timer_extend_is_snooze_edit_not_new_timer(text, secs):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent, p.slots)
    assert p.slots.get("snooze_seconds") == secs, (text, p.slots)


@pytest.mark.parametrize("text", [
    "pause the song",
    "extend the deadline by 5 days",
    "resume the video",
])
def test_pause_extend_neighbours_not_schedule_edit(text):
    p = _parse(text)
    assert p.intent != "schedule_edit", (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "timer kitna bacha hai",
    "how much time left on the timer",
])
def test_timer_remaining_is_schedule_list(text):
    p = _parse(text)
    assert p.intent == "schedule_list", (text, p.intent, p.slots)
    assert p.slots.get("speech_act") == "timer_remaining", \
        (text, p.slots)


# ------------- E. list / delete-all scoping
@pytest.mark.parametrize("text", [
    "mere reminders dikhao",
    "show my reminders",
    "list all reminders",
    "reminders list karo",
    "alarm list dikhao",
    "saare reminders batao",
    "upcoming reminders kya hain",
    "mere scheduled jobs dikhao",
])
def test_reminder_list_shapes(text):
    p = _parse(text)
    assert p.intent == "schedule_list", (text, p.intent, p.slots)


@pytest.mark.parametrize("text,scope", [
    ("delete all reminders", "all"),
    ("clear all reminders", "all"),
    ("saare reminders delete kar do", "all"),
    ("sab reminders hata do", "all"),
    ("reminders saare delete karo", "all"),
    ("delete all alarms", "alarm"),
    ("saare alarm band kar do", "alarm"),
    ("cancel all timers", "timer"),
])
def test_delete_all_scoping(text, scope):
    p = _parse(text)
    assert p.intent == "schedule_cancel", (text, p.intent, p.slots)
    assert p.slots.get("all") is True, (text, p.slots)
    assert p.slots.get("scope") == scope, (text, p.slots)
    assert p.slots.get("selector") == "", (text, p.slots)
    assert p.consequential is True, (text, p.slots)


@pytest.mark.parametrize("text,selector", [
    ("delete the gym reminder", "gym"),
    ("gym reminder delete karo", "gym"),
    ("cancel the gym alarm", "gym"),
    ("dawai wala reminder hata do", "dawai"),
])
def test_delete_named_reminder_selector(text, selector):
    p = _parse(text)
    assert p.intent == "schedule_cancel", (text, p.intent, p.slots)
    assert p.slots.get("selector") == selector, (text, p.slots)
    assert not p.slots.get("all"), (text, p.slots)


@pytest.mark.parametrize("text", [
    "delete all files",
    "cancel the meeting",
    "delete notes.txt",
])
def test_delete_neighbours_not_schedule_cancel(text):
    p = _parse(text)
    assert p.intent != "schedule_cancel", (text, p.intent, p.slots)


# ------------- F. timezone city names
@pytest.mark.parametrize("city,zone", [
    ("London", "Europe/London"),
    ("Dubai", "Asia/Dubai"),
    ("Kathmandu", "Asia/Kathmandu"),
    ("Karachi", "Asia/Karachi"),
    ("Dhaka", "Asia/Dhaka"),
    ("Bangkok", "Asia/Bangkok"),
    ("Hong Kong", "Asia/Hong_Kong"),
    ("Seoul", "Asia/Seoul"),
    ("Auckland", "Pacific/Auckland"),
    ("Madrid", "Europe/Madrid"),
    ("Moscow", "Europe/Moscow"),
    ("Nairobi", "Africa/Nairobi"),
])
def test_city_timezone_wall_time(city, zone):
    p = _parse(f"remind me tomorrow 9 am {city} time call")
    assert p.intent == "schedule_create", (city, p.intent, p.slots)
    expected = datetime.datetime(
        2026, 12, 26, 9, 0, tzinfo=ZoneInfo(zone)).timestamp()
    assert p.slots["when"] == {
        "kind": "once", "run_at": expected,
        "tz_name": zone}, (city, p.slots)
    assert p.slots["goal"] == "call", (city, p.slots)


def test_city_without_time_suffix_is_goal_not_zone():
    p = _parse("remind me tomorrow 9 am london trip plan")
    assert p.slots["when"] == {"kind": "once",
                               "run_at": _at(26)}, p.slots


def test_current_time_in_city_names_that_zone():
    p = _parse("what time is it in London")
    assert p.intent == "answer", (p.intent, p.slots)
    assert p.slots.get("answer_intent") == "time", p.slots
    assert p.slots.get("timezone") == "Europe/London", p.slots
    p = _parse("Dubai mein abhi kitne baje hain")
    assert p.slots.get("timezone") == "Asia/Dubai", p.slots


@pytest.mark.parametrize("text,fragment", [
    ("9 am London time matlab India mein kitne baje",
     "2:30 PM"),
    ("convert 9 am Dubai time to IST", "10:30 AM"),
    ("9 am IST matlab London mein kitne baje", "3:30 AM"),
])
def test_time_conversion_deterministic(text, fragment):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "time_convert", \
        (text, p.slots)
    assert fragment in p.slots.get("answer_text", ""), \
        (text, p.slots)


# ------------- G. before-event offset
@pytest.mark.parametrize("text,run_at", [
    ("remind me tomorrow 10 am meeting se 30 minute pehle",
     _at(26, 9, 30)),
    ("remind me 30 minutes before the meeting tomorrow 10 am",
     _at(26, 9, 30)),
    ("remind me kal subah 9 baje meeting se aadhe ghante "
     "pehle taiyaar hona", _at(26, 8, 30)),
    ("remind me kal dopahar 12 baje flight se do ghante "
     "pehle airport", _at(26, 10)),
    ("remind me ek ghanta pehle kal subah 10 baje class",
     _at(26, 9)),
])
def test_before_event_offset_subtracts(text, run_at):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": run_at}, (text, p.slots)


def test_before_event_recurring_daily_offset():
    p = _parse(
        "remind me roz subah 9 baje class se aadhe ghante "
        "pehle taiyaar hona")
    assert p.slots["when"] == {"kind": "daily",
                               "daily_time": "08:30"}, p.slots


@pytest.mark.parametrize("text", [
    "remind me aadhe ghante pehle meeting",
    "remind me meeting se aadha ghanta pehle",
    "remind me train se 15 minute pehle",
    "remind me kal subah 9 baje meeting se pehle",
])
def test_before_event_without_event_time_asks(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"]["kind"] == "ambiguous", (text, p.slots)
    assert "when" in p.needs, (text, p.needs)


def test_before_offset_neighbour_baad_still_adds():
    p = _parse("remind me aadhe ghante baad chai")
    assert p.slots["when"] == {"kind": "once",
                               "run_at": NOW + 1800}, p.slots


# ------------- H. engine end-to-end (fakes only)
def _panel(tmp_path):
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
    panel.conversation.clock = lambda: NOW
    panel.scheduler.clock = lambda: NOW
    return panel


def test_engine_timer_pause_resume_extend(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    out = say("set a timer for 10 minutes", session="s")
    assert out["intent"] == "schedule_create", out
    out = say("pause the timer", session="s")
    assert out["intent"] == "schedule_edit", out
    jobs = panel.scheduler.list()
    assert len(jobs) == 1 and jobs[0].status == "paused", jobs
    assert panel.scheduler.due(NOW + 3600) == []
    out = say("timer kitna bacha hai", session="s")
    assert "10" in out["answer"], out
    out = say("extend the timer by 5 minutes", session="s")
    assert out["intent"] == "schedule_edit", out
    out = say("resume the timer", session="s")
    assert out["intent"] == "schedule_edit", out
    jobs = panel.scheduler.list()
    assert jobs[0].status == "active", jobs
    # 10 min remaining + 5 min extension from resume (NOW).
    assert jobs[0].next_run == NOW + 900, jobs[0].next_run


def test_engine_delete_all_confirms_all_not_one(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am dawai", session="s")
    assert len(panel.scheduler.list()) == 2
    out = say("saare reminders delete kar do", session="s")
    assert out["status"] == "confirm", out
    assert "2" in out["answer"], out
    assert len(panel.scheduler.list()) == 2
    out = say("haan", session="s")
    assert panel.scheduler.list() == [], out


def test_engine_delete_all_alarms_scoped(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("set an alarm for tomorrow 6 am", session="s")
    assert len(panel.scheduler.list()) == 2
    out = say("delete all alarms", session="s")
    assert out["status"] == "confirm", out
    say("haan", session="s")
    goals = [j.goal for j in panel.scheduler.list()]
    assert goals == ["gym"], goals


def test_engine_festival_clarify_then_date_answer(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    out = say("remind me birthday par 9 am cake lana",
              session="s")
    assert out["status"] == "clarify", out
    assert panel.scheduler.list() == []
    out = say("12 january 9 am", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, out
    assert jobs[0].next_run == _at(12, month=1, year=2027), jobs
