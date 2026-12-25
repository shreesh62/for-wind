"""Overnight crazy134 scheduler/proactive round 4 holdouts.

Unseen shapes beyond crazy17/45/78/96/110/125: named
next-fire questions answered from the store (never a
create-clarify/memory/model guess), duration-ba/aage
snooze edits instead of duplicate one-shots, skip-twice,
snooze-all, selector pollution in skip/edit-time shapes,
zero timers and invalid clock hours clarifying, quiet
hours honest absence for night-suppression phrasing
(never cancelling a live job), future consequential
imperatives scheduling gated instead of running now,
Marathi athavan/count/list, fraction durations in
Devanagari, aadhi-raat daily midnight, plus core pins
(restart recovery, ends/max_runs boundaries, paused
snooze, skip-once, terminal-state inertness).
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


# ---------- A. named next-fire questions ----------
@pytest.mark.parametrize("text,sel,scope", [
    ("gym reminder kab hai", "gym", "reminder"),
    ("gym reminder kitne baje hai", "gym", "reminder"),
    ("dawai reminder kab aayega", "dawai", "reminder"),
    ("when is the gym reminder", "gym", "reminder"),
    ("what time is the gym reminder", "gym", "reminder"),
    ("when does the gym reminder fire", "gym", "reminder"),
    ("mera gym reminder kab hai", "gym", "reminder"),
    ("जिम रिमाइंडर कब है", "जिम", "reminder"),
    ("gym cha reminder kadhi aahe", "gym", "reminder"),
    ("alarm kab bajega", "", "alarm"),
    ("mera alarm kab bajega", "", "alarm"),
    ("pasta timer kab khatam hoga", "pasta", "timer"),
    ("timer kab khatam hoga", "", "timer"),
])
def test_named_next_fire_parse(text, sel, scope):
    p = _parse(text)
    assert p.intent == "schedule_list", (text, p.intent,
                                         p.slots)
    assert p.slots.get("speech_act") == "next_job", p.slots
    assert p.slots.get("selector") == sel, (text, p.slots)
    assert p.slots.get("scope") == scope, (text, p.slots)


def test_named_next_fire_exact_from_store(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 10 am dawai", session="s")
    say("remind me tomorrow 9 am gym", session="s")
    out = say("dawai reminder kab hai", session="s")
    assert "dawai" in out["answer"], out
    assert "10:00" in out["answer"], out
    assert "gym" not in out["answer"], out
    assert len(panel.scheduler.list()) == 2


def test_named_next_fire_missing_honest(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    out = say("dawai reminder kab hai", session="s")
    assert out["status"] == "clarify", out
    assert "09:00" not in out["answer"], out
    assert len(panel.scheduler.list()) == 1


def test_named_next_fire_paused_honest(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("gym reminder pause kar do", session="s")
    out = say("gym reminder kab hai", session="s")
    assert "paused" in out["answer"].lower(), out


def test_named_next_fire_ambiguous_clarifies(tmp_path):
    from friday.brain.scheduler import Job
    panel = _panel(tmp_path)
    for goal, when in (("gym subah", "09:00"),
                       ("gym shaam", "18:00")):
        panel.scheduler.create(Job(
            goal=goal, kind="daily", daily_time=when,
            toggle="proactive_scheduled"))
    out = panel.conversation.handle(
        "gym reminder kab hai", session="s")
    assert out["status"] == "clarify", out
    assert "subah" in out["answer"], out
    assert "shaam" in out["answer"], out


def test_alarm_kab_bajega_exact(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("set an alarm for tomorrow 6 am", session="s")
    out = say("alarm kab bajega", session="s")
    assert "alarm" in out["answer"], out
    assert "06:00" in out["answer"], out


# ---------- B. duration baad/aage snooze edits ----------
@pytest.mark.parametrize("text,sel,secs", [
    ("gym reminder 20 minute baad kar do", "gym", 1200),
    ("dawai alarm 10 minute baad kar do", "dawai", 600),
    ("gym reminder ko 20 minute aage kar do", "gym", 1200),
    ("gym reminder aadhe ghante baad kar do", "gym", 1800),
    ("push gym reminder 20 minutes", "gym", 1200),
    ("push the gym reminder 20 minutes", "gym", 1200),
])
def test_baad_aage_snooze_parse(text, sel, secs):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent,
                                         p.slots)
    assert p.slots.get("selector") == sel, (text, p.slots)
    assert p.slots.get("snooze_seconds") == secs, p.slots


def test_baad_snooze_edits_not_duplicates(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me roz 9 am gym", session="s")
    say("gym reminder 20 minute baad kar do", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, jobs
    assert jobs[0].kind == "daily", jobs
    assert jobs[0].next_run == _at(2026, 12, 26, 9, 20), jobs


def test_baad_snooze_no_existing_clarifies(tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(
        "gym reminder 20 minute baad kar do", session="s")
    assert out["status"] == "clarify", out
    assert panel.scheduler.list() == []


# ---------- C. skip selector / skip-twice / snooze-all --
@pytest.mark.parametrize("text,sel", [
    ("kal ka gym reminder skip karo", "gym"),
    ("aaj ka gym reminder skip karo", "gym"),
    ("tomorrow's gym reminder skip karo", "gym"),
])
def test_skip_day_prefix_not_selector(text, sel):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.slots)
    assert p.slots.get("action") == "skip_next", p.slots
    assert p.slots.get("selector") == sel, p.slots


@pytest.mark.parametrize("text,count", [
    ("skip gym reminder twice", 2),
    ("gym reminder do baar skip karo", 2),
    ("skip gym reminder thrice", 3),
])
def test_skip_twice_parse(text, count):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent,
                                         p.slots)
    assert p.slots.get("action") == "skip_next", p.slots
    assert p.slots.get("skip_count") == count, p.slots
    assert p.slots.get("selector") == "gym", p.slots


def test_skip_twice_exact(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me roz 9 am gym", session="s")
    say("gym reminder do baar skip karo", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1 and jobs[0].kind == "daily"
    assert jobs[0].next_run == _at(2026, 12, 28), jobs


@pytest.mark.parametrize("text", [
    "snooze all reminders 10 minute",
    "saare reminders 10 minute snooze karo",
])
def test_snooze_all_parse(text):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent,
                                         p.slots)
    assert p.slots.get("all") is True, p.slots
    assert p.slots.get("snooze_seconds") == 600, p.slots
    assert p.slots.get("scope") == "reminder", p.slots


def test_snooze_all_exact_scope(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am dawai", session="s")
    say("set an alarm for tomorrow 6 am", session="s")
    say("snooze all reminders 10 minute", session="s")
    by_goal = {j.goal: j for j in panel.scheduler.list()}
    assert by_goal["gym"].next_run == _at(2026, 12, 26, 9, 10)
    assert by_goal["dawai"].next_run == \
        _at(2026, 12, 26, 10, 10)
    assert by_goal["alarm"].next_run == _at(2026, 12, 26, 6)


# ---------- D. edit-time selector pollution ----------
@pytest.mark.parametrize("text", [
    "gym reminder ka time 10 am kar do",
    "gym reminder ka time badal ke 10 am kar do",
    "gym reminder time change karo 10 am",
    "gym reminder ka time change karke 10 am kar do",
    "change the time of gym reminder to 10 am",
    "change time of gym reminder to 10 am",
    "set gym reminder time to 10 am",
    "set the gym reminder for 10 am",
])
def test_edit_time_selector_clean(text):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent,
                                         p.slots)
    assert p.slots.get("selector") == "gym", (text, p.slots)


def test_edit_time_edits_existing_no_duplicate(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("gym reminder ka time 10 am kar do", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, jobs
    assert jobs[0].next_run == _at(2026, 12, 26, 10), jobs


# ---------- E. zero / invalid times clarify ----------
@pytest.mark.parametrize("text", [
    "0 minute ka timer lagao",
    "set timer for 0 seconds",
    "set a timer for zero minutes",
    "timer lagao 0 minute ka",
])
def test_zero_timer_ambiguous(text):
    p = _parse(text)
    assert p.slots["when"]["kind"] == "ambiguous", \
        (text, p.slots)


def test_zero_timer_creates_nothing(tmp_path):
    panel = _panel(tmp_path)
    panel.conversation.handle(
        "0 minute ka timer lagao", session="s")
    assert panel.scheduler.list() == []


@pytest.mark.parametrize("text", [
    "remind me at 25 baje gym",
    "remind me at 99 baje gym",
    "kal 25 baje gym remind karo",
])
def test_invalid_baje_hour_ambiguous(text):
    p = _parse(text)
    assert p.slots["when"]["kind"] == "ambiguous", \
        (text, p.slots)
    assert "valid" in p.slots["when"]["question"] or \
        "sahi" in p.slots["when"]["question"].lower(), p.slots


# ---------- F. quiet-hours honest absence ----------
@pytest.mark.parametrize("text", [
    "raat me disturb mat karo",
    "night me reminders band karo",
    "raat ko reminders band karo",
    "dont disturb me at night reminders",
    "raat me reminders mat bhejna",
])
def test_quiet_hours_shapes_honest(text):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == \
        "quiet_hours_unavailable", (text, p.slots)


def test_quiet_hours_never_cancels_live_job(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    out = say("night me reminders band karo", session="s")
    assert out["status"] != "confirm", out
    assert [j.goal for j in panel.scheduler.list()] == ["gym"]


# ---------- G. future consequential schedules gated ----
@pytest.mark.parametrize("text", [
    "tomorrow 9 am delete the file report",
    "kal subah 9 baje file delete karna",
    "next week file delete karna",
    "agle hafte payment kar dena",
    "kal 9 baje payment karna",
    "every friday 5 pm report bhejna",
    "har shukravar 5 pm report bhejna",
])
def test_future_consequential_not_operator_now(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent,
                                           p.slots)
    assert p.slots.get("send_consequential") is True, p.slots
    assert p.consequential is True, p.slots


def test_future_delete_confirm_gated_no_job_yet(tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(
        "tomorrow 9 am delete the file report", session="s")
    assert out["status"] == "confirm", out
    assert panel.scheduler.list() == [], out
    panel.conversation.handle("haan", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, jobs
    assert jobs[0].next_run == _at(2026, 12, 26), jobs
    assert "delete" in jobs[0].goal, jobs


def test_future_consequential_decline_creates_nothing(
        tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("tomorrow 9 am delete the file report", session="s")
    say("nahi", session="s")
    assert panel.scheduler.list() == []


@pytest.mark.parametrize("text", [
    "kal file delete karna chahiye kya",
    "if it rains kal file delete karna",
    "usne kaha kal file delete karna",
])
def test_future_consequential_inert_frames(text):
    p = _parse(text)
    assert p.intent != "schedule_create" or \
        p.slots.get("when", {}).get("kind") in (
            "none", "ambiguous"), (text, p.intent, p.slots)
    assert p.intent != "operator_task", (text, p.intent)


# ---------- H. Marathi / Devanagari create+count+list --
@pytest.mark.parametrize("text,goal,kind", [
    ("udya sakali 9 vajta gym athavan kar", "gym", "once"),
    ("darroj sakali 9 vajta dawai athavan kar", "dawai",
     "daily"),
    ("roz sakali 9 vajta dawai athavan kar", "dawai",
     "daily"),
])
def test_marathi_athavan_create(text, goal, kind):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent,
                                           p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)
    assert p.slots["when"]["kind"] == kind, p.slots
    if kind == "once":
        assert p.slots["when"]["run_at"] == \
            _at(2026, 12, 26), p.slots


@pytest.mark.parametrize("text,scope", [
    ("किती रिमाइंडर आहेत", "reminder"),
    ("किती अलार्म आहेत", "alarm"),
])
def test_marathi_devanagari_count(text, scope):
    p = _parse(text)
    assert p.intent == "schedule_list", (text, p.intent,
                                         p.slots)
    assert p.slots.get("speech_act") == "count_jobs", p.slots
    assert p.slots.get("scope") == scope, p.slots


@pytest.mark.parametrize("text,scope", [
    ("majhe reminder dakhva", "reminder"),
    ("माझे रिमाइंडर दाखव", "reminder"),
    ("माझे अलार्म दाखव", "alarm"),
])
def test_marathi_list(text, scope):
    p = _parse(text)
    assert p.intent == "schedule_list", (text, p.intent,
                                         p.slots)
    assert p.slots.get("scope") == scope, p.slots


def test_marathi_count_exact(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("set an alarm for tomorrow 6 am", session="s")
    out = say("किती रिमाइंडर आहेत", session="s")
    assert out["answer"].startswith("1 "), out
    assert "gym" in out["answer"], out


# ---------- I. fractions / midnight / goal hygiene ------
@pytest.mark.parametrize("text,secs", [
    ("पौने दो घंटे बाद जिम याद दिलाना", 6300),
    ("सवा घंटे में अलार्म लगाओ", 4500),
    ("sava ghante me alarm lagao", 4500),
])
def test_fraction_duration_goal_clean(text, secs):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": NOW + secs}, p.slots
    assert "me " not in p.slots["goal"], p.slots
    assert "paune" not in p.slots["goal"], p.slots


@pytest.mark.parametrize("text", [
    "roz aadhi raat ko dawai remind karo",
    "roz aadhi raat dawai remind karo",
    "har raat 12 baje dawai remind karo",
])
def test_aadhi_raat_daily_midnight(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    assert p.slots["when"]["kind"] == "daily", (text, p.slots)
    assert p.slots["when"]["daily_time"] == "00:00", p.slots
    assert p.slots["goal"] == "dawai", (text, p.slots)


# ---------- J. core scheduler pins ----------
def test_restart_recovery_exact(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path)
    s.create(Job(goal="gym", kind="once",
                 run_at=_at(2026, 12, 26),
                 toggle="proactive_scheduled"))
    s.close()
    s2 = _sched(tmp_path)
    jobs = s2.list()
    assert [(j.goal, j.next_run) for j in jobs] == \
        [("gym", _at(2026, 12, 26))]


def test_ends_at_boundary_last_occurrence_fires(tmp_path):
    from friday.brain.scheduler import Job
    runs = []
    s = _sched(tmp_path, runner=lambda j:
               runs.append(j.goal) or {"status": "done"})
    j = s.create(Job(goal="dawai", kind="daily",
                     daily_time="09:00",
                     toggle="proactive_scheduled",
                     ends_at=_at(2026, 12, 27)))
    s.run_due(_at(2026, 12, 26, 9, 1))
    assert s.get(j.id).next_run == _at(2026, 12, 27)
    s.run_due(_at(2026, 12, 27, 9, 1))
    assert runs == ["dawai", "dawai"]
    assert s.list() == []


def test_max_runs_exact_count(tmp_path):
    from friday.brain.scheduler import Job
    runs = []
    s = _sched(tmp_path, runner=lambda j:
               runs.append(j.goal) or {"status": "done"})
    s.create(Job(goal="dawai", kind="daily",
                 daily_time="09:00",
                 toggle="proactive_scheduled", max_runs=2))
    for day in (26, 27, 28):
        s.run_due(_at(2026, 12, day, 9, 1))
    assert runs == ["dawai", "dawai"]
    assert s.list() == []


def test_snooze_paused_then_resume_keeps_delay(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path)
    j = s.create(Job(goal="gym", kind="once",
                     run_at=NOW + 3600,
                     toggle="proactive_scheduled"))
    s.pause(j.id)
    snoozed = s.snooze(j.id, 600)
    assert snoozed.status == "paused"
    resumed = s.resume(j.id)
    assert resumed.status == "active"
    # Same fake clock: remaining 3600 + snooze 600.
    assert resumed.next_run == NOW + 4200


def test_skip_once_job_ends_it(tmp_path):
    from friday.brain.scheduler import Job
    runs = []
    s = _sched(tmp_path, runner=lambda j:
               runs.append(j.goal) or {"status": "done"})
    j = s.create(Job(goal="gym", kind="once",
                     run_at=_at(2026, 12, 26),
                     toggle="proactive_scheduled"))
    s.skip_next(j.id)
    assert s.list() == []
    s.run_due(_at(2026, 12, 26, 9, 1))
    assert runs == []


def test_terminal_state_controls_inert(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path)
    j = s.create(Job(goal="gym", kind="once",
                     run_at=NOW + 60,
                     toggle="proactive_scheduled"))
    assert s.resume(j.id) is None  # already active
    s.run_due(NOW + 120)
    assert s.pause(j.id) is None
    assert s.resume(j.id) is None
    assert s.cancel(j.id) is False
    assert s.list() == []


@pytest.mark.parametrize("delay", [0, -600])
def test_snooze_nonpositive_rejected(tmp_path, delay):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path)
    j = s.create(Job(goal="gym", kind="once",
                     run_at=NOW + 3600,
                     toggle="proactive_scheduled"))
    with pytest.raises(ValueError):
        s.snooze(j.id, delay)
    assert s.get(j.id).next_run == NOW + 3600


def test_max_runs_zero_rejected_core(tmp_path):
    from friday.brain.scheduler import Job
    s = _sched(tmp_path)
    with pytest.raises(ValueError):
        s.create(Job(goal="x", kind="daily",
                     daily_time="09:00",
                     toggle="proactive_scheduled",
                     max_runs=0))
    assert s.list() == []


# ---------- K. neighbours keep their lanes ----------
@pytest.mark.parametrize("text", [
    "agla song kab hai",
    "gym kab hai",
    "meeting kal tak taal do",
    "pause the song",
    "cancel the meeting tomorrow",
    "quiet please",
])
def test_neighbours_not_hijacked(text):
    p = _parse(text)
    assert p.slots.get("speech_act") != "next_job", \
        (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") != \
        "quiet_hours_unavailable", (text, p.intent, p.slots)
    if text in ("pause the song",
                "cancel the meeting tomorrow"):
        assert p.intent not in ("schedule_edit",
                                "schedule_list",
                                "schedule_cancel"), \
            (text, p.intent, p.slots)
