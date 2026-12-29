"""Overnight crazy154 scheduler/proactive round 5 holdouts.

Unseen shapes beyond crazy78/110/125/134: Marathi/Devanagari
relative units (minitant/tasaanantar), colon clocks with
baje/vajta, invalid am/pm hours, midnight-tonight, Marathi
weekday sets and monthly/last-day recurrence, timezone-city
clarify context, next-fire/list day scope, sagle all-scope,
skip-all, duration-taal/pudhe-dhakal edits, Devanagari
radda/snooze selectors, ordinal noun scope, two-named
pause/cancel exact identity, move from-to target clock,
Marathi conditional/trailing negation inertness, compound
reminder+work and timer+reminder, Marathi future
consequential gating, secret echo refusal, missed-fire
coalescing and month-end clamping.  Fakes/tmp only; voice
off, T21 gated, nothing sent.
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


def _at(y, m, d, h=9, mi=0):
    return datetime.datetime(y, m, d, h, mi,
                             tzinfo=IST).timestamp()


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


# ---------- A. relative EN/HI/MR/Devanagari ----------
@pytest.mark.parametrize("text,secs,goal", [
    ("45 minitant stretch athavan kar", 2700, "stretch"),
    ("pachtalis minitant stretch athavan kar", 2700,
     "stretch"),
    ("deed tasaanantar aai la call athavan kar", 5400,
     "aai la call"),
    ("did tasaanantar dawai athavan kar", 5400, "dawai"),
    ("पैंतालीस मिनट में स्ट्रेच याद दिलाना", 2700, "स्ट्रेच"),
    ("दीड तासानंतर आईला कॉल करण्याची आठवण कर", 5400,
     "aai la call करण्याची"),
    ("45 मिनिटांत स्ट्रेचची आठवण कर", 2700, "स्ट्रेचची"),
    ("ande ke liye dedh minute ka timer lagao", 90, "ande"),
    ("dedh minute ka timer lagao ande ke liye", 90, "ande"),
])
def test_relative_marathi_devanagari(text, secs, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent,
                                           p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": NOW + secs}, p.slots
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text,goal", [
    ("set timer for 1 hour 30 minutes pasta", "pasta"),
    ("set a timer for 90 minutes pasta", "pasta"),
    ("pasta ke liye 90 minute ka timer lagao", "pasta"),
])
def test_timer_purpose_exact(text, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    assert p.slots["when"]["run_at"] == NOW + 5400, p.slots
    assert p.slots["goal"] == goal, (text, p.slots)


# ---------- B. colon clocks / invalid / midnight ----------
@pytest.mark.parametrize("text,run_at,goal", [
    ("shaam 6:45 baje nikalne yaad dilana",
     _at(2026, 12, 25, 18, 45), "nikalne"),
    ("udya ratri 9:30 vajta dawai athavan kar",
     _at(2026, 12, 26, 21, 30), "dawai"),
    ("संध्याकाळी ६:४५ वाजता निघण्याची आठवण कर",
     _at(2026, 12, 25, 18, 45), "निघण्याची"),
    ("remind me at midnight tonight dawai",
     _at(2026, 12, 26, 0), "dawai"),
    ("aaj aadhi raat dawai remind karo",
     _at(2026, 12, 26, 0), "dawai"),
])
def test_colon_baje_vajta_midnight(text, run_at, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": run_at}, p.slots
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text", [
    "remind me at 13 pm gym",
    "remind me at 0 am gym",
    "remind me at 25:30 gym",
    "kal 6:75 baje gym remind karo",
])
def test_invalid_clock_clarifies(text):
    p = _parse(text)
    assert p.slots["when"]["kind"] == "ambiguous", \
        (text, p.slots)
    assert "valid" in p.slots["when"]["question"], p.slots


def test_invalid_clock_creates_nothing(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "remind me at 13 pm gym", session="s")
    assert panel.scheduler.list() == []


# ---------- C. weekday / monthly / month-end ----------
@pytest.mark.parametrize("text,when,goal", [
    ("parwa sakali 7 vajta gym athavan kar",
     {"kind": "once", "run_at": _at(2026, 12, 27, 7)},
     "gym"),
    ("pudhchya somvari sakali 9 vajta dentist athavan kar",
     {"kind": "once", "run_at": _at(2026, 12, 28)}, "dentist"),
    ("dar somvari ani guruvari sakali 9 vajta gym athavan kar",
     {"kind": "weekly", "weekday": 0, "weekdays": [0, 3],
      "daily_time": "09:00"}, "gym"),
    ("dar mahinyachya 1 tarkhela sakali 9 vajta bhade "
     "athavan kar",
     {"kind": "monthly", "month_day": 1,
      "daily_time": "09:00"}, "bhade"),
    ("dar mahinyachya shevatchya divashi sakali 9 vajta "
     "bill athavan kar",
     {"kind": "monthly", "month_day": 31,
      "daily_time": "09:00"}, "bill"),
    ("har mahine ke aakhri din subah 9 baje bill remind karo",
     {"kind": "monthly", "month_day": 31,
      "daily_time": "09:00"}, "bill"),
    ("last day of every month 9 am remind me bill",
     {"kind": "monthly", "month_day": 31,
      "daily_time": "09:00"}, "bill"),
    ("every month on the last day 9 am remind me bill",
     {"kind": "monthly", "month_day": 31,
      "daily_time": "09:00"}, "bill"),
    ("on the 1st of every month 9 am remind me rent",
     {"kind": "monthly", "month_day": 1,
      "daily_time": "09:00"}, "rent"),
    ("29 february 9 am remind me leap",
     {"kind": "once", "run_at": _at(2028, 2, 29)}, "leap"),
])
def test_calendar_recurrence_exact(text, when, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    assert p.slots["when"] == when, (text, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text", [
    "31 april 9 am remind me xyz",
    "30 february 2028 9 am remind me xyz",
    "29 february 2027 9 am remind me xyz",
])
def test_nonexistent_date_clarifies(text):
    p = _parse(text)
    assert p.slots["when"]["kind"] == "ambiguous", p.slots
    assert "does not exist" in p.slots["when"]["question"]


def test_monthly_last_day_clamps_feb(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("last day of every month 9 am remind me bill",
        session="s")
    job = panel.scheduler.list()[0]
    assert job.next_run == _at(2026, 12, 31), job
    panel.scheduler.skip_next(job.id)
    assert panel.scheduler.get(job.id).next_run == \
        _at(2027, 1, 31)
    panel.scheduler.skip_next(job.id)
    assert panel.scheduler.get(job.id).next_run == \
        _at(2027, 2, 28)


def test_yearly_feb29_clamps_then_leap_year(tmp_path):
    # Established yearly semantics: Feb 29 clamps to
    # Feb 28 in non-leap years, returns to Feb 29 in
    # leap years -- never skipped, never Mar 1.
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "every year 29 february 9 am remind me leap",
        session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, jobs
    assert jobs[0].next_run == _at(2027, 2, 28), jobs
    panel.scheduler.skip_next(jobs[0].id)
    assert panel.scheduler.get(jobs[0].id).next_run == \
        _at(2028, 2, 29)


# ---------- D. timezone city ----------
@pytest.mark.parametrize("text,run_at,tz_name", [
    ("kal subah 9 baje Dubai time gym remind karo",
     _at(2026, 12, 26, 10, 30), "Asia/Dubai"),
    ("udya sakali 9 vajta London velenusar gym athavan kar",
     _at(2026, 12, 26, 14, 30), "Europe/London"),
    ("remind me tomorrow 9 am Tokyo time gym",
     _at(2026, 12, 26, 5, 30), "Asia/Tokyo"),
])
def test_timezone_city_wall_time(text, run_at, tz_name):
    p = _parse(text)
    assert p.slots["when"]["run_at"] == run_at, (text, p.slots)
    assert p.slots["when"]["tz_name"] == tz_name, p.slots
    assert p.slots["goal"] == "gym", p.slots


def test_timezone_survives_ampm_clarify(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    out = say("kal 9 baje Dubai time gym remind karo",
              session="s")
    assert out["status"] == "clarify", out
    say("subah", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, jobs
    assert jobs[0].next_run == _at(2026, 12, 26, 10, 30), jobs
    assert jobs[0].tz_name == "Asia/Dubai", jobs


# ---------- E. next / list / count exact scope ----------
@pytest.mark.parametrize("text,scope", [
    ("what is my next reminder", "reminder"),
    ("what's my next alarm", "alarm"),
    ("pudhcha alarm kadhi vajel", "alarm"),
    ("पुढचा अलार्म कधी वाजेल", "alarm"),
    ("agla timer kab khatam hoga", "timer"),
])
def test_next_job_shapes(text, scope):
    p = _parse(text)
    assert p.intent == "schedule_list", (text, p.intent,
                                         p.slots)
    assert p.slots.get("speech_act") == "next_job", p.slots
    assert p.slots.get("scope") == scope, p.slots


def test_next_reminder_exact_from_store(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("set an alarm for tomorrow 6 am", session="s")
    say("remind me tomorrow 9 am gym", session="s")
    out = say("what is my next reminder", session="s")
    assert "gym" in out["answer"], out
    assert "alarm" not in out["answer"], out


@pytest.mark.parametrize("text,scope,offset", [
    ("show reminders for tomorrow", "reminder", 1),
    ("show reminders for today", "reminder", 0),
    ("aaj ke reminder dikhao", "reminder", 0),
    ("kal ke alarm dikhao", "alarm", 1),
    ("show alarms for tomorrow", "alarm", 1),
    ("udyache reminder dakhva", "reminder", 1),
    ("udyache alarm dakhva", "alarm", 1),
    ("parso ke reminder dikhao", "reminder", 2),
])
def test_list_day_scope_parse(text, scope, offset):
    p = _parse(text)
    assert p.intent == "schedule_list", (text, p.intent,
                                         p.slots)
    assert p.slots.get("scope") == scope, p.slots
    assert p.slots.get("day_offset") == offset, p.slots


def test_list_tomorrow_exact_filter(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me day after tomorrow 9 am dawai",
        session="s")
    say("set an alarm for tomorrow 6 am", session="s")
    out = say("show reminders for tomorrow", session="s")
    assert "gym" in out["answer"], out
    assert "dawai" not in out["answer"], out
    assert "alarm" not in out["answer"], out
    assert len(out["jobs"]) == 1, out


def test_list_day_empty_honest(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    out = say("show reminders for today", session="s")
    assert "gym" not in out["answer"], out
    assert out["jobs"] == [], out


# ---------- F. edits exact identity ----------
@pytest.mark.parametrize("text,action,scope", [
    ("sagle reminder pause kar", "pause", "reminder"),
    ("sagle reminder resume kar", "resume", "reminder"),
    ("सगळे रिमाइंडर पॉज कर", "pause", "reminder"),
])
def test_sagle_pause_resume_all(text, action, scope):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.slots)
    assert p.slots.get("action") == action, p.slots
    assert p.slots.get("all") is True, p.slots
    assert p.slots.get("scope") == scope, p.slots


@pytest.mark.parametrize("text,scope", [
    ("skip all reminders", "reminder"),
    ("skip all reminders tomorrow", "reminder"),
    ("saare reminder skip karo", "reminder"),
    ("sagle reminder skip kar", "reminder"),
    ("skip all alarms tomorrow", "alarm"),
    ("kal ke saare reminder skip karo", "reminder"),
])
def test_skip_all_parse(text, scope):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent,
                                         p.slots)
    assert p.slots.get("action") == "skip_next", p.slots
    assert p.slots.get("all") is True, p.slots
    assert p.slots.get("scope") == scope, p.slots


def test_skip_all_exact_scope(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me roz 9 am gym", session="s")
    say("remind me roz 10 am dawai", session="s")
    say("set an alarm for tomorrow 6 am", session="s")
    say("skip all reminders tomorrow", session="s")
    by_goal = {j.goal: j for j in panel.scheduler.list()}
    assert by_goal["gym"].next_run == _at(2026, 12, 27)
    assert by_goal["dawai"].next_run == _at(2026, 12, 27, 10)
    assert by_goal["alarm"].next_run == _at(2026, 12, 26, 6)


def test_sagle_pause_all_exact_scope(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("set an alarm for tomorrow 6 am", session="s")
    say("sagle reminder pause kar", session="s")
    by_goal = {j.goal: j for j in panel.scheduler.list()}
    assert by_goal["gym"].status == "paused"
    assert by_goal["alarm"].status == "active"


@pytest.mark.parametrize("text,sel,secs", [
    ("dawai alarm 15 minute taal do", "dawai", 900),
    ("gym reminder 15 minute taal do", "gym", 900),
    ("gym cha reminder 5 minite pudhe dhakal", "gym", 300),
    ("gym reminder 5 minite pudhe dhakal", "gym", 300),
    ("जिम रिमाइंडर स्नूझ कर ५ मिनिट", "जिम", 300),
    ("जिम रिमाइंडर ५ मिनिट स्नूझ कर", "जिम", 300),
])
def test_duration_taal_pudhe_snooze_edit(text, sel, secs):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent,
                                         p.slots)
    assert p.slots.get("selector") == sel, (text, p.slots)
    assert p.slots.get("snooze_seconds") == secs, p.slots


def test_duration_taal_edits_not_duplicates(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me roz 9 am gym", session="s")
    say("gym reminder 15 minute taal do", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1 and jobs[0].kind == "daily"
    assert jobs[0].next_run == _at(2026, 12, 26, 9, 15)


@pytest.mark.parametrize("text,sel", [
    ("जिम रिमाइंडर रद्द कर", "जिम"),
    ("दुसरा रिमाइंडर रद्द कर", "dusra"),
    ("पहिला रिमाइंडर रद्द कर", "pahila"),
    ("sagle alarm radda kar", ""),
])
def test_radda_selector_clean(text, sel):
    p = _parse(text)
    assert p.intent == "schedule_cancel", (text, p.slots)
    assert p.slots.get("selector") == sel, (text, p.slots)
    if not sel:
        assert p.slots.get("all") is True, p.slots
        assert p.slots.get("scope") == "alarm", p.slots


def test_ordinal_alarm_scope_exact(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 8 am gym", session="s")
    say("set an alarm for tomorrow 6 am", session="s")
    say("remind me tomorrow 10 am dawai", session="s")
    out = say("dusra alarm band karo", session="s")
    # Only one alarm: second alarm does not exist, so
    # nothing is confirm-cancelled by position among all.
    assert out["status"] == "clarify", out
    assert len(panel.scheduler.list()) == 3


def test_ordinal_reminder_scope_exact(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("set an alarm for tomorrow 6 am", session="s")
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am dawai", session="s")
    out = say("dusra reminder cancel karo", session="s")
    assert "dawai" in out["answer"], out
    say("haan", session="s")
    assert sorted(j.goal for j in panel.scheduler.list()) \
        == ["alarm", "gym"]


@pytest.mark.parametrize("text,action", [
    ("pause gym reminder and dawai reminder", "pause"),
    ("gym reminder aur dawai reminder pause karo", "pause"),
])
def test_pause_two_named_parse(text, action):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.slots)
    assert p.slots.get("action") == action, p.slots
    assert p.slots.get("selectors") == ["gym", "dawai"], \
        p.slots


def test_pause_two_named_exact(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am dawai", session="s")
    say("remind me tomorrow 11 am call", session="s")
    say("pause gym reminder and dawai reminder", session="s")
    by_goal = {j.goal: j for j in panel.scheduler.list()}
    assert by_goal["gym"].status == "paused"
    assert by_goal["dawai"].status == "paused"
    assert by_goal["call"].status == "active"


def test_pause_two_named_missing_no_partial(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    out = say("pause gym reminder and dawai reminder",
              session="s")
    assert out["status"] == "clarify", out
    assert panel.scheduler.list()[0].status == "active"


def test_cancel_two_named_confirm_exact(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am dawai", session="s")
    say("remind me tomorrow 11 am call", session="s")
    out = say("cancel gym reminder and dawai reminder",
              session="s")
    assert out["status"] == "confirm", out
    assert len(panel.scheduler.list()) == 3
    say("haan", session="s")
    assert [j.goal for j in panel.scheduler.list()] == \
        ["call"]


@pytest.mark.parametrize("text", [
    "move gym reminder from 9 am to 11 am",
    "gym reminder 9 am se 11 am kar do",
    "gym reminder udya sakali 11 vajta kar",
])
def test_move_target_clock_exact(text):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent,
                                         p.slots)
    assert p.slots.get("selector") == "gym", p.slots
    assert p.slots["when"]["kind"] == "once", p.slots
    assert p.slots["when"]["run_at"] in (
        _at(2026, 12, 25, 11), _at(2026, 12, 26, 11)), p.slots


def test_move_from_to_edits_existing(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("move gym reminder from 9 am to 11 am", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, jobs
    assert jobs[0].next_run == _at(2026, 12, 26, 11), jobs


# ---------- G. conditional / negation inert ----------
@pytest.mark.parametrize("text", [
    "jar mi lavkar uthlo tar udya sakali 9 vajta gym "
    "athavan kar",
    "remind me tomorrow 9 am gym nahi",
    "kal gym remind karna nahi",
])
def test_conditional_negated_inert(text):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") in (
        "conditional_schedule", "negated_noop"), p.slots


def test_conditional_creates_nothing(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "jar mi lavkar uthlo tar udya sakali 9 vajta gym "
        "athavan kar", session="s")
    assert panel.scheduler.list() == []


# ---------- H. compound reminder + work ----------
def test_compound_remind_then_open_both(tmp_path):
    panel = _panel(tmp_path)
    # Ambiguous scope (open now or tomorrow?) confirms
    # first (crazy286); nothing is created ungated.
    out = panel.conversation.handle(
        "remind me tomorrow 9 am gym and open spotify",
        session="s")
    assert out["status"] == "confirm", out
    assert panel.scheduler.list() == []


def test_compound_timer_and_reminder_both(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "set timer 10 minute and remind me tomorrow 9 am gym",
        session="s")
    jobs = panel.scheduler.list()
    assert sorted(j.goal for j in jobs) == ["gym", "timer"]
    assert sorted(j.next_run for j in jobs) == [
        NOW + 600, _at(2026, 12, 26)]


def test_compound_scoped_content_stays_one(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "remind me tomorrow 9 am to open spotify and "
        "play song", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, jobs
    assert jobs[0].goal == "open spotify and play song"


def test_compound_two_reminders_both(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "remind me in 10 minutes gym then remind me in "
        "20 minutes dawai", session="s")
    jobs = panel.scheduler.list()
    assert sorted(j.goal for j in jobs) == ["dawai", "gym"]
    assert sorted(j.next_run for j in jobs) == [
        NOW + 600, NOW + 1200]


# ---------- I. future consequential Marathi gated ----------
@pytest.mark.parametrize("text", [
    "udya sakali 9 vajta boss la email pathav",
    "udya 9 vajta file delete kar",
    "darroj sakali 9 vajta report pathav",
])
def test_future_consequential_marathi_gated(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent,
                                           p.slots)
    assert p.slots.get("send_consequential") is True, p.slots
    assert p.consequential is True, p.slots


def test_future_marathi_confirm_then_job(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    out = say("udya sakali 9 vajta boss la email pathav",
              session="s")
    assert out["status"] == "confirm", out
    assert panel.scheduler.list() == []
    say("haan", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, jobs
    assert jobs[0].next_run == _at(2026, 12, 26), jobs


def test_future_marathi_decline_no_job(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("udya 9 vajta file delete kar", session="s")
    say("nahi", session="s")
    assert panel.scheduler.list() == []


# ---------- J. secret echo refusal ----------
@pytest.mark.parametrize("text,secret", [
    ("remind me tomorrow 9 am my password is hunter2",
     "hunter2"),
    ("remind me tomorrow 9 am api key abc123secret",
     "abc123secret"),
    ("kal subah 9 baje mera otp 123456 yaad dilana",
     "123456"),
])
def test_secret_reminder_refused_no_echo(tmp_path, text,
                                         secret):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(text, session="s")
    assert secret not in str(out), out
    assert panel.scheduler.list() == [], out


def test_secret_neighbour_rotate_still_schedules(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "remind me tomorrow 9 am api key rotate karna",
        session="s")
    assert len(panel.scheduler.list()) == 1


# ---------- K. core: dedupe / missed / pause ----------
def test_duplicate_cross_language_dedupes(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    out = say("kal subah 9 baje gym remind karo", session="s")
    assert out.get("duplicate") is True, out
    assert len(panel.scheduler.list()) == 1


def test_missed_daily_coalesces_one_run(tmp_path):
    from friday.brain.scheduler import Job
    runs = []
    s = _sched(tmp_path, runner=lambda j:
               runs.append(j.goal) or {"status": "done"})
    j = s.create(Job(goal="dawai", kind="daily",
                     daily_time="09:00",
                     toggle="proactive_scheduled"))
    s.run_due(NOW + 40 * 86400)
    assert runs == ["dawai"]
    assert s.get(j.id).next_run == _at(2027, 2, 4)


def test_missed_monthly31_coalesces_clamps(tmp_path):
    from friday.brain.scheduler import Job
    runs = []
    s = _sched(tmp_path, runner=lambda j:
               runs.append(j.goal) or {"status": "done"})
    j = s.create(Job(goal="bill", kind="monthly",
                     month_day=31, daily_time="09:00",
                     toggle="proactive_scheduled"))
    s.run_due(NOW + 40 * 86400)
    assert runs == ["bill"]
    assert s.get(j.id).next_run == _at(2027, 2, 28)


def test_paused_job_never_fires(tmp_path):
    from friday.brain.scheduler import Job
    runs = []
    s = _sched(tmp_path, runner=lambda j:
               runs.append(j.goal) or {"status": "done"})
    j = s.create(Job(goal="gym", kind="once",
                     run_at=NOW + 600,
                     toggle="proactive_scheduled"))
    s.pause(j.id)
    s.run_due(NOW + 3600)
    assert runs == []
    assert s.get(j.id).status == "paused"


def test_missed_skip_policy_no_run(tmp_path):
    from friday.brain.scheduler import Job
    runs = []
    s = _sched(tmp_path, runner=lambda j:
               runs.append(j.goal) or {"status": "done"})
    s.create(Job(goal="gym", kind="once", run_at=NOW - 3600,
                 toggle="proactive_scheduled",
                 missed_policy="skip"))
    s.run_due(NOW)
    assert runs == []
    assert s.list() == []


# ---------- L. neighbours keep lanes ----------
@pytest.mark.parametrize("text", [
    "cancel my meeting tomorrow",
    "pause spotify",
    "what time is it in London",
    "buy an alarm clock",
    "gym kab hai",
    "agla song kab hai",
])
def test_neighbours_not_hijacked(text):
    p = _parse(text)
    assert p.intent not in (
        "schedule_create", "schedule_edit",
        "schedule_cancel"), (text, p.intent, p.slots)
    assert p.slots.get("speech_act") != "next_job", p.slots
