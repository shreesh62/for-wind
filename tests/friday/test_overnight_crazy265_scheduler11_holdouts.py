"""Overnight crazy265 scheduler round 11 holdouts.

Beyond rounds 1-10: Marathi did/adich clock at noon and
midnight (Hindi dedh/dhai already worked), tens word
numbers 35/40/60-90 in EN/HI/MR/Devanagari and word
hour+minute 9:35 clocks, Marathi every-Nth-day and
MR/HI alternate-weekday recurrence (never one-shot with
the recurrence stranded in the goal), minus/negative/
Devanagari-zero snooze positive-only, last-month and
named-month list scope, past-question and if/asel-tar
conditional inert frames, compound call/message/
whatsapp tails confirm-gated, and pause/resume/move
exact identity among similar goals.  Fakes/tmp only;
voice off, T21 gated, nothing sent.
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


# ---------- A. did/adich noon-midnight clocks ----------
@pytest.mark.parametrize("text,run_at,goal", [
    ("udya dupari did vajta gym athavan kar",
     _at(2026, 12, 26, 13, 30), "gym"),
    ("aaj ratri did vajta gym athavan kar",
     _at(2026, 12, 26, 1, 30), "gym"),
    ("उद्या दुपारी दीड वाजता जिम आठवण कर",
     _at(2026, 12, 26, 13, 30), "जिम"),
    ("udya dupari adich vajta gym athavan kar",
     _at(2026, 12, 26, 14, 30), "gym"),
    ("aaj ratri adich vajta gym athavan kar",
     _at(2026, 12, 26, 2, 30), "gym"),
    ("remind me tonight at quarter to midnight gym",
     _at(2026, 12, 25, 23, 45), "gym"),
    ("aaj ratri paune bara vajta gym athavan kar",
     _at(2026, 12, 25, 23, 45), "gym"),
])
def test_did_clock_noon_midnight(text, run_at, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent,
                                           p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": run_at}, p.slots
    assert p.slots["goal"] == goal, (text, p.slots)


# ---------- B. tens word numbers ----------
@pytest.mark.parametrize("text,secs,goal", [
    ("chalis minute baad dawai yaad dilana", 2400, "dawai"),
    ("chalis minitanni dawai athavan kar", 2400, "dawai"),
    ("चाळीस मिनिटांनी औषध आठवण कर", 2400, "औषध"),
    ("चालीस मिनट बाद दवाई याद दिलाना", 2400, "दवाई"),
    ("sath minitanni dawai athavan kar", 3600, "dawai"),
    ("साठ मिनिटांनी औषध आठवण कर", 3600, "औषध"),
    ("remind me in seventy minutes dawai", 4200, "dawai"),
    ("sattar minitanni dawai athavan kar", 4200, "dawai"),
    ("sattar minute baad dawai yaad dilana", 4200, "dawai"),
    ("remind me in eighty minutes dawai", 4800, "dawai"),
    ("ainshi minitanni dawai athavan kar", 4800, "dawai"),
    ("assi minute baad dawai yaad dilana", 4800, "dawai"),
    ("remind me in ninety minutes dawai", 5400, "dawai"),
    ("navvad minitanni dawai athavan kar", 5400, "dawai"),
    ("nabbe minute baad dawai yaad dilana", 5400, "dawai"),
    ("नव्वद मिनिटांनी औषध आठवण कर", 5400, "औषध"),
])
def test_tens_word_relative(text, secs, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": NOW + secs}, p.slots
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text,goal", [
    ("remind me tomorrow at nine thirty five am gym",
     "gym"),
    ("remind me tomorrow at nine forty five am gym",
     "gym"),
    ("udya sakali nau pastis vajta gym athavan kar",
     "gym"),
    ("kal subah nau paintis baje gym remind karo", "gym"),
    ("उद्या सकाळी नऊ पस्तीस वाजता जिम आठवण कर", "जिम"),
])
def test_word_clock_935(text, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    minute = 45 if "forty" in text else 35
    assert p.slots["when"] == {
        "kind": "once",
        "run_at": _at(2026, 12, 26, 9, minute)}, p.slots
    assert p.slots["goal"] == goal, (text, p.slots)


# ---------- C. alternate / nth recurrence ----------
@pytest.mark.parametrize("text,secs,run_at", [
    ("dar tisrya divshi sakali 9 vajta gym athavan kar",
     259200, _at(2026, 12, 26)),
    ("dar chauthya divshi sakali 9 vajta gym athavan kar",
     345600, _at(2026, 12, 26)),
    ("दर तिसऱ्या दिवशी सकाळी ९ वाजता जिम आठवण कर",
     259200, _at(2026, 12, 26)),
    ("dar dusrya shukravari sakali 9 vajta gym athavan kar",
     1209600, _at(2027, 1, 1)),
    ("har dusre shukravar subah 9 baje gym remind karo",
     1209600, _at(2027, 1, 1)),
    ("alternate fridays 9 am remind me gym",
     1209600, _at(2027, 1, 1)),
    ("दर दुसऱ्या शुक्रवारी सकाळी ९ वाजता जिम आठवण कर",
     1209600, _at(2027, 1, 1)),
])
def test_alternate_recurrence11(text, secs, run_at):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    assert p.slots["when"]["kind"] == "interval", p.slots
    assert p.slots["when"]["interval_seconds"] == secs
    assert p.slots["when"]["run_at"] == run_at, p.slots
    assert p.slots["goal"] in ("gym", "जिम"), (text, p.slots)


def test_monthly_last_noon_pin():
    p = _parse("dar mahinyachya shevatchya divshi dupari "
               "bara vajta bill athavan kar")
    assert p.slots["when"] == {"kind": "monthly",
                               "month_day": 31,
                               "daily_time": "12:00"}, p.slots
    assert p.slots["goal"] == "bill", p.slots


def test_first_monday_monthly_clarify_pin():
    p = _parse("dar mahinyachya pahilya somvari sakali 9 "
               "vajta gym athavan kar")
    assert p.slots["when"]["kind"] == "ambiguous", p.slots
    assert p.slots["goal"] == "gym", p.slots


# ---------- D. snooze positive-only ----------
@pytest.mark.parametrize("text", [
    "snooze gym reminder by minus fifteen minutes",
    "snooze gym reminder by minus 15 minutes",
    "snooze gym reminder by negative 15 minutes",
    "gym reminder -15 minit pudhe dhakal",
    "gym reminder minus pandhra minit pudhe dhakal",
    "gym reminder shunya tas pudhe dhakal",
    "जिम रिमाइंडर शून्य मिनिट पुढे ढकल",
])
def test_snooze_minus_never_flips(text):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent,
                                         p.slots)
    assert not p.slots.get("snooze_seconds"), (text, p.slots)
    assert p.slots.get("when", {}).get("kind") == \
        "ambiguous", (text, p.slots)


def test_snooze_minus_panel_unchanged(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    out = say("snooze gym reminder by minus 15 minutes",
              session="s")
    assert out["status"] == "clarify", out
    jobs = panel.scheduler.list()
    assert len(jobs) == 1
    assert jobs[0].next_run == _at(2026, 12, 26), jobs


# ---------- E. list month scope / move identity ----------
@pytest.mark.parametrize("text,slots", [
    ("show reminders last month",
     {"scope": "reminder", "month_offset": -1}),
    ("mageel mahinyache reminder dakhva",
     {"scope": "reminder", "month_offset": -1}),
    ("pichhle mahine ke reminder dikhao",
     {"scope": "reminder", "month_offset": -1}),
    ("show reminders in january",
     {"scope": "reminder", "month_offset": 1}),
    ("janewari mahinyache reminder dakhva",
     {"scope": "reminder", "month_offset": 1}),
    ("january ke reminder dikhao",
     {"scope": "reminder", "month_offset": 1}),
])
def test_list_month_scope11(text, slots):
    p = _parse(text)
    assert p.intent == "schedule_list", (text, p.intent,
                                         p.slots)
    for k, v in slots.items():
        assert p.slots.get(k) == v, (text, p.slots)


def test_list_named_month_exact_panel(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me in 20 days dawai", session="s")
    out = say("show reminders in january", session="s")
    assert "dawai" in out["answer"], out
    assert "gym" not in out["answer"], out
    out = say("show reminders last month", session="s")
    assert "gym" not in out["answer"], out
    assert "dawai" not in out["answer"], out


def test_move_next_month_exact_similar(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am gym bag", session="s")
    say("move gym reminder to next month 5th 9 am",
        session="s")
    jobs = {j.goal: j for j in panel.scheduler.list()}
    assert jobs["gym"].next_run == _at(2027, 1, 5), jobs
    assert jobs["gym bag"].next_run == _at(2026, 12, 26, 10)


# ---------- F. inert past-question / conditional ----------
@pytest.mark.parametrize("text", [
    "gym reminder lavla hota ka",
    "gym reminder lavla hota",
    "reminder set kela hota ka",
    "kya gym reminder lagaya tha",
    "did you remind me gym yesterday",
    "if gym is open tomorrow remind me 9 am",
    "gym ughada asel tar udya sakali 9 vajta athavan kar",
    "gym khula ho to kal subah 9 baje yaad dilana",
])
def test_inert_frames11(text):
    p = _parse(text)
    assert p.intent not in (
        "schedule_create", "schedule_edit",
        "schedule_cancel", "operator_task"), \
        (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "gym reminder lavla hota ka",
    "if gym is open tomorrow remind me 9 am",
])
def test_inert_reply_creates_nothing11(tmp_path, text):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say(text, session="s")
    say("9 am", session="s")
    assert panel.scheduler.list() == []


# ---------- G. compound gated tails ----------
@pytest.mark.parametrize("text", [
    "remind me tomorrow 9 am gym and whatsapp mom hi",
    "remind me tomorrow 9 am gym and call mom",
    "remind me tomorrow 9 am gym and message mom hi",
    "udya sakali 9 vajta gym athavan kar aani aaila "
    "call kar",
    "kal subah 9 baje gym yaad dilana aur mummy ko "
    "call kar do",
    "kal subah 9 baje gym yaad dilana aur mummy ko "
    "whatsapp kar do",
])
def test_compound_contact_tail_gated(tmp_path, text):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    out = say(text, session="s")
    assert out["status"] == "confirm", (text, out)
    assert panel.scheduler.list() == [], text
    say("nahi", session="s")
    assert panel.scheduler.list() == [], text


def test_reminder_about_call_not_gated_pin(tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(
        "remind me tomorrow 9 am to call mom", session="s")
    assert out["status"] != "confirm", out
    assert len(panel.scheduler.list()) == 1


# ---------- H. similar-goal pause/resume ----------
def test_pause_exact_wins_over_similar(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am gym bag", session="s")
    say("pause gym reminder", session="s")
    jobs = {j.goal: j for j in panel.scheduler.list()}
    assert jobs["gym"].status == "paused", jobs
    assert jobs["gym bag"].status == "active", jobs


def test_resume_exact_wins_over_similar(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 10 am gym bag", session="s")
    say("pause gym reminder", session="s")
    say("pause gym bag reminder", session="s")
    say("resume gym reminder", session="s")
    jobs = {j.goal: j for j in panel.scheduler.list()}
    assert jobs["gym"].status == "active", jobs
    assert jobs["gym bag"].status == "paused", jobs


# ---------- I. tz / leap pins ----------
@pytest.mark.parametrize("text,run_at", [
    ("remind me tomorrow 9 am Singapore time gym",
     _at(2026, 12, 26, 6, 30)),
    ("remind me tomorrow 9 am Sydney time gym",
     _at(2026, 12, 26, 3, 30)),
    ("remind me 29 february 2028 9 am Singapore time bill",
     _at(2028, 2, 29, 6, 30)),
    ("remind me tomorrow 9 am New York time gym",
     _at(2026, 12, 26, 19, 30)),
])
def test_tz_leap_pins11(text, run_at):
    p = _parse(text)
    assert p.slots["when"]["run_at"] == run_at, p.slots


def test_april31_clarifies_pin():
    p = _parse("remind me 31 april 2027 9 am bill")
    assert p.slots["when"]["kind"] == "ambiguous", p.slots
