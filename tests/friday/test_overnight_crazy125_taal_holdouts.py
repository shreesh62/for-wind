"""Overnight crazy125 taal regression hunt holdouts.

The crazy110 taal lane lost its ``return p`` in the suite95
merge (700fe390) and fell through to schedule_create, so a
postpone created a duplicate instead of editing the existing
job.  These unseen shapes pin the general rule across
EN/HI/MR/Devanagari: a shift/postpone/taal/push naming an
existing reminder/alarm/timer edits it (selector + snooze,
recurrence preserved, never a duplicate), while create
shapes still create and non-schedule nouns keep their lane.
Fakes/tmp only; voice off, T21 gated.
"""
from __future__ import annotations

import datetime
import os
from zoneinfo import ZoneInfo

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime.datetime(2026, 12, 25, 10, 0,
                        tzinfo=IST).timestamp()
DAY = 86400


def _parse(text):
    from friday.conversation.parser import parse
    return parse(text, now=NOW, tz="Asia/Kolkata")


def _at(y, m, d, h=9, mi=0):
    return datetime.datetime(y, m, d, h, mi,
                             tzinfo=IST).timestamp()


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


# ---------- A. taal / period-kar-do suffix shapes ----------
@pytest.mark.parametrize("text,selector,secs", [
    ("dawa reminder ko kal tak taal do", "dawa", DAY),
    ("medicine alarm next week kar do", "medicine", 7 * DAY),
    ("gym reminder agle hafte kar do", "gym", 7 * DAY),
    ("gym reminder ko parso tak taal do", "gym", 2 * DAY),
    ("gym reminder taal do", "gym", DAY),
    ("gym reminder ek hafte aage kar do", "gym", 7 * DAY),
    ("gym reminder do din aage kar do", "gym", 2 * DAY),
    ("rent timer kal tak taal do", "rent", DAY),
    # Marathi roman
    ("gym reminder pudhchya aathvadyat kar", "gym", 7 * DAY),
    ("gym reminder udya var taal", "gym", DAY),
    ("gym reminder udyaparyant pudhe dhakal", "gym", DAY),
    ("gym reminder ek divas pudhe dhakal", "gym", DAY),
    # Devanagari (selector keeps its script; engine
    # matches it cross-script against the stored goal)
    ("जिम रिमाइंडर कल तक टाल दो", "जिम", DAY),
    ("जिम रिमाइंडर अगले हफ्ते कर दो", "जिम", 7 * DAY),
    ("जिम रिमाइंडर एक दिन आगे कर दो", "जिम", DAY),
    ("दवा अलार्म कल तक टाल दो", "दवा", DAY),
    ("जिम रिमाइंडर उद्या वर टाळ", "जिम", DAY),
    ("जिम रिमाइंडर पुढच्या आठवड्यात कर", "जिम", 7 * DAY),
    # Bare noun: no selector, engine scopes/clarifies.
    ("reminder kal tak taal do", "", DAY),
    ("postpone the reminder by a day", "", DAY),
])
def test_taal_suffix_shapes_edit(text, selector, secs):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent, p.slots)
    assert p.slots.get("selector") == selector, (text, p.slots)
    assert p.slots.get("snooze_seconds") == secs, (text, p.slots)


# ---------- B. push/postpone/shift, both word orders ----------
@pytest.mark.parametrize("text,selector,secs", [
    ("push the gym reminder by a day", "gym", DAY),
    ("push gym reminder to tomorrow", "gym", DAY),
    ("postpone the gym reminder by a week", "gym", 7 * DAY),
    ("postpone gym reminder to next week", "gym", 7 * DAY),
    ("shift the gym reminder by 2 days", "gym", 2 * DAY),
    ("shift gym reminder ek din aage kar do", "gym", DAY),
    ("push the dawa alarm by three days", "dawa", 3 * DAY),
    ("gym reminder push kar do by a day", "gym", DAY),
    ("gym reminder ek din push kar do", "gym", DAY),
])
def test_push_postpone_shift_shapes_edit(text, selector, secs):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent, p.slots)
    assert p.slots.get("selector") == selector, (text, p.slots)
    assert p.slots.get("snooze_seconds") == secs, (text, p.slots)


# ---------- C. ordinal selectors ----------
@pytest.mark.parametrize("text,selector,secs", [
    ("first reminder ko kal tak taal do", "first", DAY),
    ("dusra reminder next week kar do", "dusra", 7 * DAY),
    ("push the second reminder by a week", "second", 7 * DAY),
    ("पहला रिमाइंडर कल तक टाल दो", "pehla", DAY),
])
def test_ordinal_taal_parse(text, selector, secs):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent, p.slots)
    assert p.slots.get("selector") == selector, (text, p.slots)
    assert p.slots.get("snooze_seconds") == secs, (text, p.slots)


def test_ordinal_taal_shifts_only_that_job(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am dawai", session="s")
    say("dusra reminder kal tak taal do", session="s")
    jobs = {j.goal: j for j in panel.scheduler.list()}
    assert len(jobs) == 2, jobs
    assert jobs["gym"].next_run == _at(2026, 12, 26, 9), jobs
    assert jobs["dawai"].next_run == _at(2026, 12, 27, 10), jobs


# ---------- D. recurrence preserved, never a duplicate ----------
def test_push_week_preserves_daily_no_duplicate(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me roz 9 am gym", session="s")
    out = say("push the gym reminder by a week", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, (out, jobs)
    assert jobs[0].kind == "daily", jobs
    assert jobs[0].next_run == _at(2027, 1, 2), jobs


def test_devanagari_taal_shifts_roman_goal_job(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me roz 9 am gym", session="s")
    say("जिम रिमाइंडर कल तक टाल दो", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, jobs
    assert jobs[0].kind == "daily", jobs
    assert jobs[0].next_run == _at(2026, 12, 27), jobs


def test_taal_preserves_weekly_kind(tmp_path):
    from friday.brain.scheduler import Job
    panel = _panel(tmp_path)
    job = panel.scheduler.create(Job(
        goal="gym", kind="weekly", weekday=4,
        daily_time="09:00", toggle="proactive_scheduled"))
    before = job.next_run
    panel.conversation.handle(
        "gym reminder ko kal tak taal do", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, jobs
    assert jobs[0].kind == "weekly", jobs
    assert jobs[0].next_run == before + DAY, jobs


# ---------- E. no-existing / ambiguous stay honest ----------
def test_taal_no_existing_job_clarifies_creates_nothing(tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(
        "gym reminder ko kal tak taal do", session="s")
    assert out["status"] == "clarify", out
    assert panel.scheduler.list() == [], out


def test_taal_ambiguous_selector_clarifies_shifts_nothing(tmp_path):
    from friday.brain.scheduler import Job
    panel = _panel(tmp_path)
    for goal, when in (("gym subah", "09:00"),
                       ("gym shaam", "18:00")):
        panel.scheduler.create(Job(
            goal=goal, kind="daily", daily_time=when,
            toggle="proactive_scheduled"))
    before = sorted(j.next_run for j in panel.scheduler.list())
    out = panel.conversation.handle(
        "gym reminder ko kal tak taal do", session="s")
    assert out["status"] == "clarify", out
    after = sorted(j.next_run for j in panel.scheduler.list())
    assert after == before, out
    assert len(panel.scheduler.list()) == 2, out


def test_bare_taal_many_jobs_clarifies_shifts_nothing(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am dawai", session="s")
    before = sorted(j.next_run for j in panel.scheduler.list())
    out = say("reminder kal tak taal do", session="s")
    assert out["status"] == "clarify", out
    assert sorted(j.next_run
                  for j in panel.scheduler.list()) == before, out


# ---------- F. create shapes still create ----------
@pytest.mark.parametrize("text", [
    "kal gym reminder lagao",
    "next week gym reminder lagao",
    "gym reminder kal 9 baje lagao",
    "set a gym reminder for next week",
    "remind me tomorrow 9 am gym",
])
def test_create_shapes_still_create(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "meeting kal tak taal do",
    "postpone the meeting to tomorrow",
    "push notification on karo",
])
def test_non_schedule_nouns_not_schedule_edit(text):
    p = _parse(text)
    assert p.intent != "schedule_edit", (text, p.intent, p.slots)
