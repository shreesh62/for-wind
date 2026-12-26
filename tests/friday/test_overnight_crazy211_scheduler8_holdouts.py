"""Overnight crazy211 scheduler/proactive round 8 holdouts.

Deeper than crazy193: compound fraction+minutes relatives,
madhyaratri/aaj-ratri-bara/baarah-baje/tonight-12 midnight
(never noon), dar-dusrya-divshi alternate days, weekday-set
goal identity, monthly last-day and dar-varshi yearly in
EN/HI/MR, tin-divasanni clock binding, next-month/end-of-
month dates, fraction snooze (half hour is 1800s, ardha tas
pudhe dhakal edits), Marathi snooze+cancel compound, thinking/
did-I/don't/quoted/ka inert frames, week/next-week/paused/
cancelled list scope and counts, ordinal cancel identity,
punha-suru resume, every-month bill-pay gating, triple
create and timer+reminder compounds, but-not/instead-of
goal identity, DST fall weekly/monthly, missed yearly,
dedupe interval/yearly and month-end clamp chains.
Fakes/tmp only; voice off, T21 gated, nothing sent.
"""
from __future__ import annotations

import datetime
import os
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime.datetime(2026, 12, 25, 10, 0,
                        tzinfo=IST).timestamp()


def _parse(text, now=NOW):
    from friday.conversation.parser import parse
    return parse(text, now=now, tz="Asia/Kolkata")


def _at(y, m, d, h=9, mi=0, tz=IST):
    return datetime.datetime(y, m, d, h, mi,
                             tzinfo=tz).timestamp()


def _panel(tmp_path, now=NOW):
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile,
        ProfileStore)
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


def _sched(tmp_path, now=NOW, runner=None):
    from friday.brain.scheduler import Scheduler
    from friday.profile import Profile
    from friday.profile.autonomy import ProfileGate
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    sched = Scheduler(
        Path(tmp_path), ProfileGate(profile),
        runner=runner or (lambda j: {"status": "done"}),
        clock=lambda: now)
    sched.timezone_name = "Asia/Kolkata"
    return sched


# ---------- A. compound fractions / relatives ----------
@pytest.mark.parametrize("text,secs,goal", [
    ("ardha tas aani pandhra minitanni dawai athavan kar",
     2700, "dawai"),
    ("aadha ghanta aur pandrah minute baad dawai yaad "
     "dilana", 2700, "dawai"),
    ("in half an hour and fifteen minutes remind me dawai",
     2700, "dawai"),
    ("paune don tas aani daha minitanni dawai athavan kar",
     6900, "dawai"),
    ("sava tas aani daha minitanni dawai athavan kar",
     5100, "dawai"),
    ("tin divasanni sakali 9 vajta gym athavan kar",
     None, "gym"),
    ("teen divasanni sakali 9 vajta gym athavan kar",
     None, "gym"),
])
def test_compound_fraction_relatives(text, secs, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent,
                                           p.slots)
    want = NOW + secs if secs else _at(2026, 12, 28)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": want}, p.slots
    assert p.slots["goal"] == goal, (text, p.slots)


# ---------- B. midnight never noon ----------
@pytest.mark.parametrize("text,run_at,goal", [
    ("aaj madhyaratri gym athavan kar",
     _at(2026, 12, 26, 0), "gym"),
    ("udya madhyaratri gym athavan kar",
     _at(2026, 12, 27, 0), "gym"),
    ("aaj ratri bara vajta gym athavan kar",
     _at(2026, 12, 26, 0), "gym"),
    ("आज रात्री बारा वाजता जिम आठवण कर",
     _at(2026, 12, 26, 0), "जिम"),
    ("aaj raat baarah baje gym remind karo",
     _at(2026, 12, 26, 0), "gym"),
    ("remind me tonight 12 gym", _at(2026, 12, 26, 0),
     "gym"),
    ("ratri 12:30 vajta gym athavan kar",
     _at(2026, 12, 26, 0, 30), "gym"),
    ("raat 12:30 baje gym remind karo",
     _at(2026, 12, 26, 0, 30), "gym"),
])
def test_midnight_never_noon(text, run_at, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent,
                                           p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": run_at}, p.slots
    assert p.slots["goal"] == goal, (text, p.slots)


def test_daily_midnight_marathi():
    p = _parse("darroj madhyaratri gym athavan kar")
    assert p.slots["when"] == {"kind": "daily",
                               "daily_time": "00:00"}, p.slots
    assert p.slots["goal"] == "gym", p.slots


def test_midnight_panel_not_noon(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "aaj ratri bara vajta gym athavan kar", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, jobs
    assert jobs[0].next_run == _at(2026, 12, 26, 0), jobs


# ---------- C. recurrence identity ----------
@pytest.mark.parametrize("text,when,goal", [
    ("dar dusrya divshi sakali 9 vajta gym athavan kar",
     {"kind": "interval", "run_at": _at(2026, 12, 26),
      "interval_seconds": 172800, "daily_time": "09:00"},
     "gym"),
    ("दर दुसऱ्या दिवशी सकाळी ९ वाजता व्यायाम आठवण कर",
     {"kind": "interval", "run_at": _at(2026, 12, 26),
      "interval_seconds": 172800, "daily_time": "09:00"},
     "व्यायाम"),
    ("dar aathvadyachya somvari aani budhvari sakali 9 "
     "vajta gym athavan kar",
     {"kind": "weekly", "weekday": 0, "weekdays": [0, 2],
      "daily_time": "09:00"}, "gym"),
    ("dar mahinyachya shevatchya divshi sakali 9 vajta "
     "bill athavan kar",
     {"kind": "monthly", "month_day": 31,
      "daily_time": "09:00"}, "bill"),
    ("dar mahinyachya shevatchya divashi sakali 9 vajta "
     "bill athavan kar",
     {"kind": "monthly", "month_day": 31,
      "daily_time": "09:00"}, "bill"),
    ("every month last day 9 am remind me bill",
     {"kind": "monthly", "month_day": 31,
      "daily_time": "09:00"}, "bill"),
    ("dar varshi 5 janewari sakali 9 vajta birthday "
     "athavan kar",
     {"kind": "yearly", "month": 1, "month_day": 5,
      "daily_time": "09:00"}, "birthday"),
    ("दर वर्षी ५ जानेवारी सकाळी ९ वाजता वाढदिवस आठवण कर",
     {"kind": "yearly", "month": 1, "month_day": 5,
      "daily_time": "09:00"}, "birthday"),
])
def test_recurrence_identity8(text, when, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent,
                                           p.slots)
    assert p.slots["when"] == when, (text, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)
    assert p.consequential is False, (text, p.slots)


@pytest.mark.parametrize("text,run_at,goal", [
    ("remind me next month 5th 9 am bill",
     _at(2027, 1, 5), "bill"),
    ("pudhchya mahinyachya 5 tarkhela sakali 9 vajta bill "
     "athavan kar", _at(2027, 1, 5), "bill"),
    ("mahina akheris sakali 9 vajta bill athavan kar",
     _at(2026, 12, 31), "bill"),
    ("mahinyachya shevti sakali 9 vajta bill athavan kar",
     _at(2026, 12, 31), "bill"),
])
def test_next_month_end_dates(text, run_at, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    assert p.slots["when"]["run_at"] == run_at, p.slots
    assert p.slots["goal"] == goal, (text, p.slots)


# ---------- D. snooze fractions / identity ----------
@pytest.mark.parametrize("text,sel,secs", [
    ("snooze gym reminder by half an hour", "gym", 1800),
    ("gym reminder ardha tas pudhe dhakal", "gym", 1800),
    ("gym reminder aadha ghanta aage badha do", "gym",
     1800),
    ("gym reminder paune tas pudhe dhakal", "gym", 2700),
    ("15 minit snooze kar", "", 900),
    ("pandhra minit snooze kar", "", 900),
])
def test_snooze_fraction_identity(text, sel, secs):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent,
                                         p.slots)
    assert p.slots.get("selector") == sel, (text, p.slots)
    assert p.slots.get("snooze_seconds") == secs, p.slots


def test_snooze_fraction_panel_edits_not_duplicates(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("gym reminder ardha tas pudhe dhakal", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, jobs
    assert jobs[0].next_run == _at(2026, 12, 26, 9, 30), jobs


def test_snooze_cancel_marathi_compound(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am dawai", session="s")
    out = say("gym reminder ek tas pudhe dhakal aani dawai "
              "reminder radda kar", session="s")
    if out["status"] == "confirm":
        say("haan", session="s")
        out = {"status": "done"}
    jobs = {j.goal: j for j in panel.scheduler.list()}
    if out["status"] == "clarify":
        assert sorted(jobs) == ["dawai", "gym"], jobs
        assert jobs["gym"].next_run == _at(2026, 12, 26)
    else:
        assert sorted(jobs) == ["gym"], jobs
        assert jobs["gym"].next_run == _at(2026, 12, 26, 10)


# ---------- E. inert frames ----------
@pytest.mark.parametrize("text", [
    "i was thinking remind me tomorrow 9 am gym",
    "did i ask you to remind me gym",
    "don't remind me tomorrow gym",
    "do not remind me tomorrow gym",
    "'remind me tomorrow 9 am gym' asa mhanala to",
    "remind me tomorrow gym ka",
    "udya gym athavan karaycha ka",
])
def test_inert_frames8(text):
    p = _parse(text)
    assert p.intent not in (
        "schedule_create", "schedule_edit",
        "schedule_cancel", "operator_task"), \
        (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "i was thinking remind me tomorrow 9 am gym",
    "don't remind me tomorrow gym",
])
def test_inert_creates_nothing8(tmp_path, text):
    panel = _panel(tmp_path)
    panel.conversation.handle(text, session="s")
    assert panel.scheduler.list() == []


# ---------- F. list scope ----------
@pytest.mark.parametrize("text,slots", [
    ("how many reminders this week",
     {"speech_act": "count_jobs", "within_days": 7}),
    ("ya aathvadyat kiti reminder ahet",
     {"speech_act": "count_jobs", "within_days": 7}),
    ("show reminders next week", {"week_offset": 1}),
    ("pudhchya aathvadyache reminder dakhva",
     {"week_offset": 1}),
    ("band aslele reminder dakhva", {"status": "paused"}),
    ("show cancelled reminders", {"status": "cancelled"}),
    ("radda kelele reminder dakhva",
     {"status": "cancelled"}),
])
def test_list_scope8_parse(text, slots):
    p = _parse(text)
    assert p.intent == "schedule_list", (text, p.intent,
                                         p.slots)
    for k, v in slots.items():
        assert p.slots.get(k) == v, (text, p.slots)


def _seed_three(panel):
    say = panel.conversation.handle
    say("remind me today 11 am gym", session="s")
    say("remind me tomorrow 9 am dawai", session="s")
    say("remind me in 20 days trainx", session="s")


def test_count_this_week_exact(tmp_path):
    panel = _panel(tmp_path)
    _seed_three(panel)
    out = panel.conversation.handle(
        "how many reminders this week", session="s")
    assert "2 reminder" in out["answer"], out
    assert "trainx" not in out["answer"], out


def test_list_next_week_exact(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me in 10 days dawai", session="s")
    say("remind me in 20 days trainx", session="s")
    out = say("show reminders next week", session="s")
    assert "dawai" in out["answer"], out
    assert "gym" not in out["answer"], out
    assert "trainx" not in out["answer"], out


def test_list_cancelled_exact(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am dawai", session="s")
    out = say("cancel gym reminder", session="s")
    if out["status"] == "confirm":
        say("haan", session="s")
    out = say("show cancelled reminders", session="s")
    assert "gym" in out["answer"], out
    assert "dawai" not in out["answer"], out
    # Listing cancelled must not cancel anything else.
    assert [j.goal for j in panel.scheduler.list()] == \
        ["dawai"]


def test_list_paused_marathi_exact(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am dawai", session="s")
    say("pause gym reminder", session="s")
    out = say("band aslele reminder dakhva", session="s")
    assert "gym" in out["answer"], out
    assert "dawai" not in out["answer"], out


# ---------- G. ordinal / resume identity ----------
@pytest.mark.parametrize("text,sel", [
    ("pahila reminder radda kar", "pahila"),
    ("dusra reminder radda kar", "dusra"),
    ("shevtacha reminder radda kar", "shevtacha"),
    ("gym reminder punha suru kar", "gym"),
])
def test_ordinal_resume_parse(text, sel):
    p = _parse(text)
    assert p.intent in ("schedule_cancel",
                        "schedule_edit"), (text, p.intent,
                                           p.slots)
    assert p.slots.get("selector") == sel, (text, p.slots)


def test_cancel_last_exact(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am dawai", session="s")
    out = say("shevtacha reminder radda kar", session="s")
    if out["status"] == "confirm":
        say("haan", session="s")
    assert [j.goal for j in panel.scheduler.list()] == \
        ["gym"]


def test_cancel_first_exact(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am dawai", session="s")
    out = say("pahila reminder radda kar", session="s")
    if out["status"] == "confirm":
        say("haan", session="s")
    assert [j.goal for j in panel.scheduler.list()] == \
        ["dawai"]


def test_resume_marathi_exact(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("pause gym reminder", session="s")
    say("gym reminder punha suru kar", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, jobs
    assert jobs[0].status == "active", jobs


# ---------- H. bill consequential ----------
def test_every_month_pay_bill_gated_schedule():
    p = _parse("every month pay bill")
    assert p.intent == "schedule_create", (p.intent, p.slots)
    assert p.consequential is True, p.slots
    assert p.slots["when"]["kind"] == "ambiguous", p.slots


def test_monthly_bill_pay_reminder_not_gated():
    p = _parse("dar mahinyachya 5 tarkhela sakali 9 vajta "
               "bill bhar athavan kar")
    assert p.intent == "schedule_create", p.slots
    assert p.consequential is False, p.slots
    assert p.slots["goal"] == "bill bhar", p.slots


# ---------- I. compounds ----------
def test_triple_create_all_bound(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "remind me tomorrow 9 am gym and 10 am dawai and "
        "11 am trainx", session="s")
    jobs = panel.scheduler.list()
    assert sorted(j.goal for j in jobs) == \
        ["dawai", "gym", "trainx"], jobs
    assert sorted(j.next_run for j in jobs) == [
        _at(2026, 12, 26), _at(2026, 12, 26, 10),
        _at(2026, 12, 26, 11)], jobs


def test_timer_and_reminder_compound(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "set timer 10 minutes and remind me gym tomorrow "
        "9 am", session="s")
    jobs = panel.scheduler.list()
    goals = sorted(j.goal for j in jobs)
    assert "gym" in goals, jobs
    assert any(j.next_run == _at(2026, 12, 26)
               for j in jobs if j.goal == "gym"), jobs
    assert any(abs((j.next_run or 0) - (NOW + 600)) < 2
               for j in jobs if j.goal != "gym"), jobs


@pytest.mark.parametrize("text", [
    "remind me tomorrow 9 am gym but not dawai",
    "remind me tomorrow 9 am gym instead of dawai",
])
def test_but_not_instead_goal_clean(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    assert p.slots["goal"] == "gym", (text, p.slots)
    assert p.slots["when"]["run_at"] == _at(2026, 12, 26), \
        p.slots


def test_create_cancel_marathi_compound_inert(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 10 am dawai", session="s")
    out = say("udya sakali 9 vajta gym athavan kar aani "
              "dawai reminder radda kar", session="s")
    if out["status"] == "confirm":
        say("haan", session="s")
    # Either both halves happen or neither; never a
    # garbage-selector cancel alone.
    goals = sorted(j.goal for j in panel.scheduler.list())
    assert goals in (["dawai"], ["gym"]), goals


# ---------- J. engine DST / missed / dedupe / clamp ----
def test_dst_fall_weekly_first_occurrence(tmp_path):
    from friday.brain.scheduler import Job
    ny = ZoneInfo("America/New_York")
    s = _sched(tmp_path, now=_at(2027, 11, 6, 12, tz=ny))
    j = s.create(Job(goal="gym", kind="weekly", weekday=6,
                     daily_time="01:30",
                     toggle="proactive_scheduled",
                     tz_name="America/New_York"))
    got = datetime.datetime.fromtimestamp(j.next_run, ny)
    assert (got.day, got.hour, got.minute) == (7, 1, 30), got
    assert got.utcoffset() == datetime.timedelta(hours=-4), got
    s.skip_next(j.id)
    got = datetime.datetime.fromtimestamp(
        s.get(j.id).next_run, ny)
    assert (got.day, got.hour) == (14, 1), got
    assert got.utcoffset() == datetime.timedelta(hours=-5), got


def test_dst_fall_monthly_first_occurrence(tmp_path):
    from friday.brain.scheduler import Job
    ny = ZoneInfo("America/New_York")
    s = _sched(tmp_path, now=_at(2027, 10, 15, 12, tz=ny))
    j = s.create(Job(goal="bill", kind="monthly",
                     month_day=7, daily_time="01:30",
                     toggle="proactive_scheduled",
                     tz_name="America/New_York"))
    got = datetime.datetime.fromtimestamp(j.next_run, ny)
    assert (got.month, got.day, got.hour) == (11, 7, 1), got
    assert got.utcoffset() == datetime.timedelta(hours=-4), got


def test_missed_yearly_late_one_run(tmp_path):
    from friday.brain.scheduler import Job
    runs = []
    s = _sched(tmp_path, runner=lambda j:
               runs.append(j.goal) or {"status": "done"})
    j = s.create(Job(goal="birthday", kind="yearly", month=1,
                     month_day=5, daily_time="09:00",
                     toggle="proactive_scheduled"))
    out = s.run_due(NOW + 400 * 86400)
    assert runs == ["birthday"]
    blob = str(out) + str(s.notifications())
    assert "missed" in blob or "late" in blob, blob
    assert s.get(j.id).next_run > NOW + 400 * 86400


def test_dedupe_interval_yearly_identity(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path)
    for secs in (900, 1800):
        s.create(Job(goal="dawai", kind="interval",
                     interval_seconds=secs,
                     toggle="proactive_scheduled"))
    assert len(s.list()) == 2
    for mo in (1, 2):
        s.create(Job(goal="birthday", kind="yearly",
                     month=mo, month_day=5,
                     daily_time="09:00",
                     toggle="proactive_scheduled"))
    assert len(s.list()) == 4


def test_monthly31_clamp_chain(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path, now=_at(2027, 1, 15, 10))
    j = s.create(Job(goal="bill", kind="monthly",
                     month_day=31, daily_time="09:00",
                     toggle="proactive_scheduled"))
    want = [_at(2027, 1, 31), _at(2027, 2, 28),
            _at(2027, 3, 31), _at(2027, 4, 30)]
    for w in want:
        assert s.get(j.id).next_run == w
        s.skip_next(j.id)


def test_snooze_paused_then_resume_identity(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path)
    j = s.create(Job(goal="gym", kind="once",
                     run_at=NOW + 3600,
                     toggle="proactive_scheduled"))
    s.pause(j.id)
    s.snooze(j.id, 900)
    got = s.get(j.id)
    assert got.status == "paused", got
    assert got.next_run == NOW + 4500, got
    resumed = s.resume(j.id)
    assert resumed is not None and resumed.status == "active"
    assert s.cancel(j.id) is True
    assert s.resume(j.id) is None
    assert s.cancel(j.id) is False
