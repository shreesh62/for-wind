"""Overnight crazy247 scheduler round 10 holdouts.

Beyond rounds 1-9: dupari/dopahar paune-bara noon (never
23:45) and ratri/raat saade-bara midnight (never noon),
English quarter/half past-to noon/midnight, word-number
25 and hour+minute word clocks, alternate-day goal
identity, multi-month-last and nth-weekday clarify with
clean goals, zero/negative snooze never defaults/flips,
mage-dhakal earlier edit, ordinal move identity, month
list scope EN/MR/alarm, past/conditional frames inert
(never a time clarify that a reply completes), compound
reminder+consequential-action tails confirm-gated, and
exact identity among similar goals (gym vs gym bag).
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


# ---------- A. noon/midnight fractions ----------
@pytest.mark.parametrize("text,run_at,goal", [
    ("udya dupari paune bara vajta gym athavan kar",
     _at(2026, 12, 26, 11, 45), "gym"),
    ("kal dopahar paune baarah baje gym remind karo",
     _at(2026, 12, 26, 11, 45), "gym"),
    ("दुपारी पावणे बारा वाजता जिम आठवण कर",
     _at(2026, 12, 25, 11, 45), "जिम"),
    ("aaj ratri saade bara vajta gym athavan kar",
     _at(2026, 12, 26, 0, 30), "gym"),
    ("udya ratri saade bara vajta gym athavan kar",
     _at(2026, 12, 27, 0, 30), "gym"),
    ("kal raat saade baarah baje gym remind karo",
     _at(2026, 12, 27, 0, 30), "gym"),
    ("remind me tomorrow at quarter to noon gym",
     _at(2026, 12, 26, 11, 45), "gym"),
    ("remind me tomorrow at half past noon gym",
     _at(2026, 12, 26, 12, 30), "gym"),
    ("remind me tomorrow at quarter past noon gym",
     _at(2026, 12, 26, 12, 15), "gym"),
    ("remind me tonight at quarter past midnight gym",
     _at(2026, 12, 26, 0, 15), "gym"),
    ("remind me tonight at half past midnight gym",
     _at(2026, 12, 26, 0, 30), "gym"),
])
def test_noon_midnight_fractions(text, run_at, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent,
                                           p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": run_at}, p.slots
    assert p.slots["goal"] == goal, (text, p.slots)


def test_monthly_last_midnight_daily_time():
    p = _parse("dar mahinyachya shevatchya divshi ratri "
               "saade bara vajta bill athavan kar")
    assert p.slots["when"]["kind"] == "monthly", p.slots
    assert p.slots["when"]["month_day"] == 31, p.slots
    assert p.slots["when"]["daily_time"] == "00:30", p.slots
    assert p.slots["goal"] == "bill", p.slots


def test_alternate_day_midnight_interval():
    p = _parse("dar dusrya divshi madhyaratri gym "
               "athavan kar")
    assert p.slots["when"]["kind"] == "interval", p.slots
    assert p.slots["when"]["interval_seconds"] == 172800
    assert p.slots["when"]["daily_time"] == "00:00", p.slots
    assert p.slots["when"]["run_at"] == _at(2026, 12, 26, 0)
    assert p.slots["goal"] == "gym", p.slots


# ---------- B. word-number times ----------
@pytest.mark.parametrize("text,secs,goal", [
    ("remind me in twenty five minutes dawai", 1500,
     "dawai"),
    ("remind me in twenty-five minutes dawai", 1500,
     "dawai"),
    ("panchvis minitanni dawai athavan kar", 1500, "dawai"),
    ("pachchis minute baad dawai yaad dilana", 1500,
     "dawai"),
    ("पंचवीस मिनिटांनी औषध आठवण कर", 1500, "औषध"),
    ("पच्चीस मिनट बाद दवाई याद दिलाना", 1500, "दवाई"),
])
def test_word_number_25_relative(text, secs, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": NOW + secs}, p.slots
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text,goal", [
    ("remind me tomorrow at eleven forty five am gym",
     "gym"),
    ("udya sakali akra panchtalis vajta gym athavan kar",
     "gym"),
    ("kal subah gyarah paintalis baje gym remind karo",
     "gym"),
])
def test_word_hour_minute_clock(text, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    assert p.slots["when"] == {
        "kind": "once",
        "run_at": _at(2026, 12, 26, 11, 45)}, p.slots
    assert p.slots["goal"] == goal, (text, p.slots)


# ---------- C. recurrence honesty / identity ----------
def test_alternate_day_goal_clean():
    p = _parse("ek divas aad dusrya divshi sakali 9 vajta "
               "gym athavan kar")
    assert p.slots["when"]["kind"] == "interval", p.slots
    assert p.slots["when"]["interval_seconds"] == 172800
    assert p.slots["goal"] == "gym", p.slots


@pytest.mark.parametrize("text,goal", [
    ("dar dusrya mahinyachya shevatchya divshi sakali 9 "
     "vajta bill athavan kar", "bill"),
    ("every month on the second friday 9 am remind me "
     "gym", "gym"),
    ("har mahine ke dusre shukravar subah 9 baje gym "
     "remind karo", "gym"),
    ("last friday of every month 9 am remind me gym",
     "gym"),
    ("dar mahinyachya shevatchya shukravari sakali 9 "
     "vajta gym athavan kar", "gym"),
])
def test_unsupported_recurrence_clean_goal(text, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    assert p.slots["when"]["kind"] == "ambiguous", p.slots
    assert p.slots["goal"] == goal, (text, p.slots)


def test_yearly_feb29_engine_clamp_chain(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path)
    j = s.create(Job(goal="leap", kind="yearly", month=2,
                     month_day=29, daily_time="09:00",
                     toggle="proactive_scheduled"))
    got = datetime.datetime.fromtimestamp(j.next_run, IST)
    assert (got.year, got.month, got.day) == (2027, 2, 28)
    s.skip_next(j.id)
    got = datetime.datetime.fromtimestamp(
        s.get(j.id).next_run, IST)
    assert (got.year, got.month, got.day) == (2028, 2, 29)


def test_monthly31_month_end_chain(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path)
    j = s.create(Job(goal="bill", kind="monthly",
                     month_day=31, daily_time="09:00",
                     toggle="proactive_scheduled"))
    seen = []
    for _ in range(3):
        got = datetime.datetime.fromtimestamp(
            s.get(j.id).next_run, IST)
        seen.append((got.year, got.month, got.day))
        s.skip_next(j.id)
    assert seen == [(2026, 12, 31), (2027, 1, 31),
                    (2027, 2, 28)], seen


# ---------- D. snooze positive-only ----------
@pytest.mark.parametrize("text", [
    "snooze gym reminder by 0 minutes",
    "snooze gym reminder by -15 minutes",
    "snooze gym reminder by zero minutes",
    "gym reminder shunya minit pudhe dhakal",
    "gym reminder zero minute snooze karo",
])
def test_snooze_nonpositive_never_defaults(text):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent,
                                         p.slots)
    assert not p.slots.get("snooze_seconds"), (text, p.slots)
    assert p.slots.get("when", {}).get("kind") == \
        "ambiguous", (text, p.slots)


@pytest.mark.parametrize("text", [
    "snooze gym reminder by 0 minutes",
    "snooze gym reminder by -15 minutes",
])
def test_snooze_nonpositive_panel_unchanged(tmp_path, text):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    out = say(text, session="s")
    assert out["status"] == "clarify", out
    jobs = panel.scheduler.list()
    assert len(jobs) == 1
    assert jobs[0].next_run == _at(2026, 12, 26), jobs


def test_mage_dhakal_earlier_edit(tmp_path):
    p = _parse("gym reminder mage dhakal 15 minit")
    assert p.intent == "schedule_edit", p.slots
    assert p.slots.get("selector") == "gym", p.slots
    assert p.slots.get("snooze_seconds") == -900, p.slots
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("gym reminder mage dhakal 15 minit", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1
    assert jobs[0].next_run == _at(2026, 12, 26, 8, 45)


def test_snooze_recurring_preserves_cadence(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("every day 9 am remind me gym", session="s")
    say("snooze gym reminder by 15 minutes", session="s")
    job = panel.scheduler.list()[0]
    assert job.kind == "daily", job
    assert job.next_run == _at(2026, 12, 26, 9, 15), job
    panel.scheduler.skip_next(job.id)
    job = panel.scheduler.get(job.id)
    assert job.kind == "daily", job
    assert job.next_run == _at(2026, 12, 27, 9), job


# ---------- E. move / ordinal identity ----------
def test_move_second_ordinal_exact(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am aaa", session="s")
    say("remind me tomorrow 10 am bbb", session="s")
    out = say("move the second reminder to tomorrow "
              "11 am", session="s")
    assert out["status"] != "clarify", out
    jobs = {j.goal: j for j in panel.scheduler.list()}
    assert jobs["aaa"].next_run == _at(2026, 12, 26), jobs
    assert jobs["bbb"].next_run == _at(2026, 12, 26, 11)


def test_move_dusra_marathi_exact(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am aaa", session="s")
    say("remind me tomorrow 10 am bbb", session="s")
    say("dusra reminder udya sakali akra vajta halav",
        session="s")
    jobs = {j.goal: j for j in panel.scheduler.list()}
    assert jobs["aaa"].next_run == _at(2026, 12, 26), jobs
    assert jobs["bbb"].next_run == _at(2026, 12, 26, 11)


def test_reschedule_named_identity_pin(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am dawai", session="s")
    say("dawai reminder chi vel udya sakali akra vajta kar",
        session="s")
    jobs = {j.goal: j for j in panel.scheduler.list()}
    assert jobs["gym"].next_run == _at(2026, 12, 26), jobs
    assert jobs["dawai"].next_run == _at(2026, 12, 26, 11)


# ---------- F. list scope / ordinal cancel ----------
@pytest.mark.parametrize("text,slots", [
    ("show reminders this month",
     {"scope": "reminder", "month_offset": 0}),
    ("show alarms next month",
     {"scope": "alarm", "month_offset": 1}),
    ("pudhchya mahinyache reminder dakhva",
     {"scope": "reminder", "month_offset": 1}),
    ("ya mahinyache reminder dakhva",
     {"scope": "reminder", "month_offset": 0}),
    ("is mahine ke reminder dikhao",
     {"scope": "reminder", "month_offset": 0}),
])
def test_list_month_scope_parse(text, slots):
    p = _parse(text)
    assert p.intent == "schedule_list", (text, p.intent,
                                         p.slots)
    for k, v in slots.items():
        assert p.slots.get(k) == v, (text, p.slots)


def test_list_month_exact_panel(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me in 20 days dawai", session="s")
    out = say("show reminders this month", session="s")
    assert "gym" in out["answer"], out
    assert "dawai" not in out["answer"], out
    out = say("pudhchya mahinyache reminder dakhva",
              session="s")
    assert "dawai" in out["answer"], out
    assert "gym" not in out["answer"], out


def test_cancel_third_ordinal_exact(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am aaa", session="s")
    say("remind me tomorrow 10 am bbb", session="s")
    say("remind me tomorrow 11 am ccc", session="s")
    out = say("cancel the third reminder", session="s")
    assert out["status"] == "confirm", out
    assert "ccc" in out["answer"], out
    say("haan", session="s")
    assert sorted(j.goal for j in
                  panel.scheduler.list()) == ["aaa", "bbb"]


# ---------- G. inert past / conditional ----------
@pytest.mark.parametrize("text", [
    "kal gym yaad dilana tha",
    "udya gym athavan karaycha hota",
    "baarish hui to kal gym yaad dilana",
    "paus padla tar udya gym athavan kar",
    "kal jo beet gaya gym yaad dilana",
    "काल जिम आठवण करायची होती",
])
def test_inert_past_conditional10(text):
    p = _parse(text)
    assert p.intent not in (
        "schedule_create", "schedule_edit",
        "schedule_cancel", "operator_task"), \
        (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "kal gym yaad dilana tha",
    "baarish hui to kal gym yaad dilana",
])
def test_inert_reply_creates_nothing(tmp_path, text):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say(text, session="s")
    say("9 am", session="s")
    assert panel.scheduler.list() == []


# ---------- H. compound gated tails ----------
@pytest.mark.parametrize("text", [
    "remind me tomorrow 9 am gym and pay electricity bill",
    "udya sakali 9 vajta gym athavan kar aani veej bill "
    "bhar",
    "kal subah 9 baje gym yaad dilana aur bijli bill "
    "bhar dena",
    "remind me tomorrow 9 am gym and send email to boss",
])
def test_compound_action_tail_gated(tmp_path, text):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    out = say(text, session="s")
    assert out["status"] == "confirm", (text, out)
    assert panel.scheduler.list() == [], text
    say("nahi", session="s")
    assert panel.scheduler.list() == [], text


def test_reminder_about_pay_not_gated_pin(tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(
        "remind me tomorrow 9 am to pay bill", session="s")
    assert out["status"] != "confirm", out
    assert len(panel.scheduler.list()) == 1


# ---------- I. similar-goal identity ----------
def test_cancel_exact_wins_over_similar(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am gym bag", session="s")
    out = say("cancel gym reminder", session="s")
    assert out["status"] == "confirm", out
    say("haan", session="s")
    assert [j.goal for j in panel.scheduler.list()] == \
        ["gym bag"]


def test_cancel_similar_only_no_wrong_target(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym bag", session="s")
    out = say("cancel gym reminder", session="s")
    assert out["status"] == "clarify", out
    say("haan", session="s")
    assert [j.goal for j in panel.scheduler.list()] == \
        ["gym bag"]


def test_snooze_exact_wins_over_similar(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am gym bag", session="s")
    say("snooze gym reminder by 15 minutes", session="s")
    jobs = {j.goal: j for j in panel.scheduler.list()}
    assert jobs["gym"].next_run == _at(2026, 12, 26, 9, 15)
    assert jobs["gym bag"].next_run == _at(2026, 12, 26, 10)


def test_move_exact_wins_over_similar(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am gym bag", session="s")
    say("move gym reminder to tomorrow 11 am", session="s")
    jobs = {j.goal: j for j in panel.scheduler.list()}
    assert jobs["gym"].next_run == _at(2026, 12, 26, 11)
    assert jobs["gym bag"].next_run == _at(2026, 12, 26, 10)


# ---------- J. tz / leap pins ----------
@pytest.mark.parametrize("text,run_at", [
    ("remind me tomorrow 9 am Karachi time gym",
     _at(2026, 12, 26, 9, 30)),
    ("remind me tomorrow 9 am Kathmandu time gym",
     _at(2026, 12, 26, 8, 45)),
    ("remind me 29 february 2028 9 am bill",
     _at(2028, 2, 29)),
])
def test_tz_leap_pins(text, run_at):
    p = _parse(text)
    assert p.slots["when"]["run_at"] == run_at, p.slots
    assert p.slots["goal"] in ("gym", "bill"), p.slots


def test_feb29_nonleap_clarifies():
    p = _parse("remind me 29 february 2027 9 am bill")
    assert p.slots["when"]["kind"] == "ambiguous", p.slots
