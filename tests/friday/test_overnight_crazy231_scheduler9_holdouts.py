"""Overnight crazy231 scheduler/proactive round 9 holdouts.

Deeper than crazy193/211: did/pav/pavun fractions (EN/HI/
MR/Devanagari), ratri sava-bara midnight never noon,
madhyaratri-nantar offset, every-15-days and multi-month
recurrence honesty, nth-weekday clarify in English,
move-reminder caveat (halav/shift/from-to target/anaphora/
earlier/rename identity, never a duplicate), samja/maybe/
dilaoge inert frames, existence/next/when/sagle/month
list scope, Devanagari and number-word dates with clean
goals, nahi-correction goal identity, cancel+create inert
and tasech two-create shared frame, DST spring/fall
engine pins, missed daily/interval one late run, duplicate
selector clarify, tz neighbours. Fakes/tmp only; voice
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


# ---------- A. did/pav fractions ----------
@pytest.mark.parametrize("text,secs,goal", [
    ("did tasanni dawai athavan kar", 5400, "dawai"),
    ("pav tasanni dawai athavan kar", 900, "dawai"),
    ("pavun tasanni dawai athavan kar", 2700, "dawai"),
    ("दीड तासांनी औषध आठवण कर", 5400, "औषध"),
    ("पाव तासांनी औषध आठवण कर", 900, "औषध"),
    ("adich tas aani pav tasanni dawai athavan kar",
     9900, "dawai"),
    ("dedh ghanta baad dawai yaad dilana", 5400, "dawai"),
    ("in three quarters of an hour remind me dawai",
     2700, "dawai"),
])
def test_did_pav_fractions(text, secs, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent,
                                           p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": NOW + secs}, p.slots
    assert p.slots["goal"] == goal, (text, p.slots)


# ---------- B. midnight sava-bara, noon distinct ----------
@pytest.mark.parametrize("text,run_at,goal", [
    ("ratri sava bara vajta gym athavan kar",
     _at(2026, 12, 26, 0, 15), "gym"),
    ("raat sava baarah baje gym remind karo",
     _at(2026, 12, 26, 0, 15), "gym"),
    ("रात्री सव्वा बारा वाजता जिम आठवण कर",
     _at(2026, 12, 26, 0, 15), "जिम"),
    ("udya dupari sava bara vajta gym athavan kar",
     _at(2026, 12, 26, 12, 15), "gym"),
    ("madhyaratri nantar ardha tasanni gym athavan kar",
     _at(2026, 12, 26, 0, 30), "gym"),
    ("aaj dupari bara vajta gym athavan kar",
     _at(2026, 12, 25, 12), "gym"),
])
def test_midnight_sava_bara(text, run_at, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent,
                                           p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": run_at}, p.slots
    assert p.slots["goal"] == goal, (text, p.slots)


# ---------- C. recurrence honesty ----------
@pytest.mark.parametrize("text", [
    "dar pandhra divsanni sakali 9 vajta gym athavan kar",
    "har pandrah din subah 9 baje gym remind karo",
])
def test_every_15_days_interval(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    assert p.slots["when"]["kind"] == "interval", p.slots
    assert p.slots["when"]["interval_seconds"] == \
        15 * 86400, p.slots
    assert p.slots["when"]["run_at"] == _at(2027, 1, 9), \
        p.slots
    assert p.slots["goal"] == "gym", (text, p.slots)


@pytest.mark.parametrize("text", [
    "dar don mahinyanni 5 tarkhela sakali 9 vajta bill "
    "athavan kar",
    "dar sahaa mahinyanni 5 janewari sakali 9 vajta bill "
    "athavan kar",
    "every first monday 9 am remind me gym",
    "dar mahinyachya pahilya somvari sakali 9 vajta gym "
    "athavan kar",
])
def test_unsupported_recurrence_clarifies(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent,
                                           p.slots)
    assert p.slots["when"]["kind"] == "ambiguous", p.slots
    assert "dar" not in p.slots["goal"].split(), p.slots
    assert "first" not in p.slots["goal"].split(), p.slots


# ---------- D. move-reminder caveat ----------
@pytest.mark.parametrize("text,sel,run_at", [
    ("move gym reminder from tomorrow 9 am to tomorrow "
     "11 am", "gym", _at(2026, 12, 26, 11)),
    ("gym reminder udya sakali akra vajta halav", "gym",
     _at(2026, 12, 26, 11)),
    ("जिम रिमाइंडर उद्या सकाळी अकरा वाजता हलव", "जिम",
     _at(2026, 12, 26, 11)),
    ("gym reminder shukravari sakali 9 vajta halav",
     "gym", _at(2027, 1, 1)),
    ("te udya sakali akra vajta halav", "",
     _at(2026, 12, 26, 11)),
    ("use kal subah gyarah baje shift kar do", "",
     _at(2026, 12, 26, 11)),
])
def test_move_reminder_parse(text, sel, run_at):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent,
                                         p.slots)
    assert p.slots.get("selector") == sel, (text, p.slots)
    assert p.slots["when"]["run_at"] == run_at, p.slots


@pytest.mark.parametrize("text,sel,secs", [
    ("gym reminder ek tas aadhi kar", "gym", -3600),
    ("gym reminder aadha ghanta pehle kar do", "gym",
     -1800),
    ("gym reminder ek tas mage ghe", "gym", -3600),
    ("snooze gym reminder earlier by one hour", "gym",
     -3600),
    ("gym reminder ek divas aadhi kar", "gym", -86400),
    ("shift gym reminder one day later", "gym", 86400),
    ("gym reminder pav tas pudhe dhakal", "gym", 900),
    ("gym reminder did tas pudhe dhakal", "gym", 5400),
])
def test_move_earlier_later_parse(text, sel, secs):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent,
                                         p.slots)
    assert p.slots.get("selector") == sel, (text, p.slots)
    assert p.slots.get("snooze_seconds") == secs, p.slots


@pytest.mark.parametrize("text", [
    "move gym reminder from tomorrow 9 am to tomorrow "
    "11 am",
    "gym reminder udya sakali akra vajta halav",
    "te udya sakali akra vajta halav",
])
def test_move_edits_not_duplicates(tmp_path, text):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say(text, session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, jobs
    assert jobs[0].goal == "gym", jobs
    assert jobs[0].next_run == _at(2026, 12, 26, 11), jobs


def test_move_earlier_panel(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("gym reminder ek tas aadhi kar", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, jobs
    assert jobs[0].next_run == _at(2026, 12, 26, 8), jobs


@pytest.mark.parametrize("text", [
    "rename gym reminder to vyayam",
    "gym reminder che nav vyayam kar",
])
def test_rename_reminder_identity(tmp_path, text):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am dawai", session="s")
    say(text, session="s")
    jobs = {j.goal: j for j in panel.scheduler.list()}
    assert sorted(jobs) == ["dawai", "vyayam"], jobs
    assert jobs["vyayam"].next_run == _at(2026, 12, 26), \
        jobs


# ---------- E. inert frames ----------
@pytest.mark.parametrize("text", [
    "samja udya gym athavan kela tar kay hoil",
    "remind me tomorrow gym maybe",
    "kal gym yaad dilaoge kya",
    "udya gym athavan karshil ka",
])
def test_inert_frames9(text):
    p = _parse(text)
    assert p.intent not in (
        "schedule_create", "schedule_edit",
        "schedule_cancel", "operator_task"), \
        (text, p.intent, p.slots)


def test_inert_creates_nothing9(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "samja udya gym athavan kela tar kay hoil",
        session="s")
    assert panel.scheduler.list() == []


# ---------- F. list / existence / when scope ----------
@pytest.mark.parametrize("text,slots", [
    ("sagle reminder dakhva", {"scope": "reminder"}),
    ("pudhcha reminder konta ahe",
     {"speech_act": "next_job", "next_only": True}),
    ("gym reminder kadhi ahe",
     {"speech_act": "next_job", "selector": "gym"}),
    ("gym reminder ahe ka check kar",
     {"speech_act": "next_job", "selector": "gym"}),
    ("reminder set kela ahe ka", {"scope": "reminder"}),
    ("udya kiti reminder ahet",
     {"speech_act": "count_jobs", "day_offset": 1}),
])
def test_list_scope9_parse(text, slots):
    p = _parse(text)
    assert p.intent == "schedule_list", (text, p.intent,
                                         p.slots)
    for k, v in slots.items():
        assert p.slots.get(k) == v, (text, p.slots)


def test_list_devanagari_tomorrow_exact(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me in 10 days dawai", session="s")
    out = say("उद्याचे रिमाइंडर दाखव", session="s")
    assert "gym" in out["answer"], out
    assert "dawai" not in out["answer"], out


def test_next_when_existence_exact(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am dawai", session="s")
    for text in ("pudhcha reminder konta ahe",
                 "gym reminder kadhi ahe",
                 "gym reminder ahe ka check kar",
                 "sagle reminder dakhva"):
        out = say(text, session="s")
        assert "gym" in out["answer"], (text, out)
    assert len(panel.scheduler.list()) == 2


def test_count_this_month_exact(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me in 20 days dawai", session="s")
    out = say("ya mahinyat kiti reminder ahet", session="s")
    assert "1 reminder" in out["answer"], out
    assert "dawai" not in out["answer"], out


# ---------- G. dates / goal identity ----------
@pytest.mark.parametrize("text,run_at,goal", [
    ("२६ डिसेंबर सकाळी ९ वाजता जिम आठवण कर",
     _at(2026, 12, 26), "जिम"),
    ("savis december sakali nau vajta gym athavan kar",
     _at(2026, 12, 26), "gym"),
    ("january pach tarkhela sakali nau vajta bill "
     "athavan kar", _at(2027, 1, 5), "bill"),
    ("udya sakali 9 vajta gym nahi dawai athavan kar",
     _at(2026, 12, 26), "dawai"),
    ("remind me tomorrow 9 am not gym but dawai",
     _at(2026, 12, 26), "dawai"),
    ("kal subah 9 baje gym nahi dawai yaad dilana",
     _at(2026, 12, 26), "dawai"),
])
def test_date_goal_identity9(text, run_at, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent,
                                           p.slots)
    assert p.slots["when"]["run_at"] == run_at, p.slots
    assert p.slots["goal"] == goal, (text, p.slots)


# ---------- H. compounds ----------
def test_cancel_create_compound_inert(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    out = say("gym reminder radda kar aani udya sakali "
              "akra vajta gym athavan kar", session="s")
    if out["status"] == "confirm":
        say("haan", session="s")
    jobs = panel.scheduler.list()
    # Both halves or neither; never a garbage duplicate.
    assert len(jobs) == 1, jobs
    assert jobs[0].goal == "gym", jobs
    assert jobs[0].next_run in (
        _at(2026, 12, 26), _at(2026, 12, 26, 11)), jobs


def test_tasech_two_create_shared_frame(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "udya sakali nau vajta gym athavan kar tasech "
        "sakali daha vajta dawai athavan kar", session="s")
    jobs = {j.goal: j for j in panel.scheduler.list()}
    assert sorted(jobs) == ["dawai", "gym"], jobs
    assert jobs["gym"].next_run == _at(2026, 12, 26), jobs
    assert jobs["dawai"].next_run == \
        _at(2026, 12, 26, 10), jobs


def test_duplicate_selector_clarifies(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 11 am gym", session="s")
    out = say("cancel gym reminder", session="s")
    assert out["status"] == "clarify", out
    assert len(panel.scheduler.list()) == 2


# ---------- I. tz neighbours ----------
@pytest.mark.parametrize("text,run_at", [
    ("remind me tomorrow 9 am London time gym",
     _at(2026, 12, 26, 14, 30)),
    ("udya sakali 9 vajta london velenusar gym athavan "
     "kar", _at(2026, 12, 26, 14, 30)),
    ("kal subah 9 baje dubai time gym remind karo",
     _at(2026, 12, 26, 10, 30)),
])
def test_tz_neighbours9(text, run_at):
    p = _parse(text)
    assert p.slots["when"]["run_at"] == run_at, p.slots
    assert p.slots["goal"] == "gym", p.slots


# ---------- J. engine DST / missed ----------
def test_dst_spring_daily_gap(tmp_path):
    from friday.brain.scheduler import Job
    ny = ZoneInfo("America/New_York")
    s = _sched(tmp_path, now=_at(2027, 3, 13, 12, tz=ny))
    j = s.create(Job(goal="gym", kind="daily",
                     daily_time="02:30",
                     toggle="proactive_scheduled",
                     tz_name="America/New_York"))
    got = datetime.datetime.fromtimestamp(j.next_run, ny)
    assert (got.day, got.hour, got.minute) == (14, 3, 0), got
    s.skip_next(j.id)
    got = datetime.datetime.fromtimestamp(
        s.get(j.id).next_run, ny)
    assert (got.day, got.hour, got.minute) == (15, 2, 30), got


def test_dst_london_weekly_gap(tmp_path):
    from friday.brain.scheduler import Job
    lon = ZoneInfo("Europe/London")
    s = _sched(tmp_path, now=_at(2027, 3, 20, 12, tz=lon))
    j = s.create(Job(goal="gym", kind="weekly", weekday=6,
                     daily_time="01:30",
                     toggle="proactive_scheduled",
                     tz_name="Europe/London"))
    s.skip_next(j.id)
    got = datetime.datetime.fromtimestamp(
        s.get(j.id).next_run, lon)
    assert (got.day, got.hour, got.minute) == (28, 2, 0), got
    s.skip_next(j.id)
    got = datetime.datetime.fromtimestamp(
        s.get(j.id).next_run, lon)
    assert (got.month, got.day, got.hour) == (4, 4, 1), got


def test_dst_sydney_fall_daily(tmp_path):
    from friday.brain.scheduler import Job
    syd = ZoneInfo("Australia/Sydney")
    s = _sched(tmp_path, now=_at(2027, 4, 3, 12, tz=syd))
    j = s.create(Job(goal="gym", kind="daily",
                     daily_time="02:30",
                     toggle="proactive_scheduled",
                     tz_name="Australia/Sydney"))
    got = datetime.datetime.fromtimestamp(j.next_run, syd)
    assert (got.day, got.hour) == (4, 2), got
    assert got.utcoffset() == datetime.timedelta(hours=11)
    s.skip_next(j.id)
    got = datetime.datetime.fromtimestamp(
        s.get(j.id).next_run, syd)
    assert (got.day, got.hour) == (5, 2), got
    assert got.utcoffset() == datetime.timedelta(hours=10)


@pytest.mark.parametrize("kind,kw", [
    ("daily", {"daily_time": "09:00"}),
    ("interval", {"interval_seconds": 3600}),
])
def test_missed_one_late_run(tmp_path, kind, kw):
    from friday.brain.scheduler import Job
    runs = []
    s = _sched(tmp_path, runner=lambda j:
               runs.append(j.goal) or {"status": "done"})
    j = s.create(Job(goal="gym", kind=kind,
                     toggle="proactive_scheduled", **kw))
    out = s.run_due(NOW + 10 * 86400)
    assert runs == ["gym"]
    blob = str(out) + str(s.notifications())
    assert "missed" in blob or "late" in blob, blob
    assert s.get(j.id).next_run > NOW + 10 * 86400


def test_shift_earlier_not_into_past(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path)
    j = s.create(Job(goal="gym", kind="once",
                     run_at=NOW + 3600,
                     toggle="proactive_scheduled"))
    got = s.shift_next(j.id, -1800)
    assert got.next_run == NOW + 1800, got
    with pytest.raises(ValueError):
        s.shift_next(j.id, -7200)
    # Snooze itself stays positive-only (crazy134 pin).
    with pytest.raises(ValueError):
        s.snooze(j.id, -600)
    assert s.get(j.id).next_run == NOW + 1800
