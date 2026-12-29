"""Overnight crazy321 scheduler round 14 holdouts.

Beyond rounds 6-13: midday as noon (bare, quarter/half/
word-minutes past/to, daily, alarm, move/snooze/list),
noon/midnight sharp and barobar/theek exact modifiers
(ratri/raat bara stays midnight, never noon today),
12:00/12:30 noon, hundred-compound word relatives
(ek sau bees, shambhar vees, don she, do sau, two/three
hundred, Devanagari joined donashe) with shopping
amount neighbours never scheduling (shopping dict stays
separate), pehli/dusri/aakhri tarikh and pahilya/
dusrya/shevatchya tarkhela monthly (aakhri/shevatchya
clamps as month_day 31), monthly on the first/fifteenth/
last day, first/last nth-weekday clarify in four
scripts, push-back/bring-earlier/advance/aage-badha/
peeche-kar edits with exact gym-vs-gym-bag identity,
compound-duration snooze, vague a-little/some-minutes/
a-bit clarifies, monthly/yearly/once list kind,
tomorrow morning/evening and noon/midnight list scope,
next-job when-is-it and majha/mera pudhcha/agla
identity, event-conditional inert frames (gym opens,
after lunch, before leaving, unless/once/after-I), and
after-that/mag/phir/plus compound tails confirm-gated.
Snooze/shift preserves recurrence, absolute move of a
recurring job becomes once, bare snooze is 600s, vague
snooze clarifies.  Fakes/tmp only; voice off, T21
gated, nothing sent.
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


def _once(text, run_at, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent,
                                           p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": run_at}, p.slots
    assert p.slots["goal"] == goal, (text, p.slots)


# ---------- A. noon/midnight word clocks ----------
@pytest.mark.parametrize("text,run_at,goal", [
    ("remind me tomorrow at noon sharp gym",
     _at(2026, 12, 26, 12), "gym"),
    ("remind me tonight at midnight sharp gym",
     _at(2026, 12, 26, 0), "gym"),
    ("remind me tomorrow at midday gym",
     _at(2026, 12, 26, 12), "gym"),
    ("remind me tomorrow at quarter to midday gym",
     _at(2026, 12, 26, 11, 45), "gym"),
    ("remind me tomorrow at half past midday gym",
     _at(2026, 12, 26, 12, 30), "gym"),
    ("remind me tomorrow at fifteen minutes past "
     "midday gym", _at(2026, 12, 26, 12, 15), "gym"),
    ("remind me tomorrow at fifteen minutes to "
     "midday gym", _at(2026, 12, 26, 11, 45), "gym"),
    ("remind me tomorrow at 12:00 noon gym",
     _at(2026, 12, 26, 12), "gym"),
    ("remind me tomorrow at 12:30 noon gym",
     _at(2026, 12, 26, 12, 30), "gym"),
    ("udya dupari barobar bara vajta gym athavan kar",
     _at(2026, 12, 26, 12), "gym"),
    ("aaj ratri barobar bara vajta gym athavan kar",
     _at(2026, 12, 26, 0), "gym"),
    ("kal dopahar theek baara baje gym remind karo",
     _at(2026, 12, 26, 12), "gym"),
    ("aaj raat theek baarah baje gym remind karo",
     _at(2026, 12, 26, 0), "gym"),
    ("उद्या दुपारी बरोबर बारा वाजता जिम आठवण कर",
     _at(2026, 12, 26, 12), "जिम"),
    ("आज रात्री बरोबर बारा वाजता जिम आठवण कर",
     _at(2026, 12, 26, 0), "जिम"),
    ("कल दोपहर ठीक बारह बजे जिम याद दिलाना",
     _at(2026, 12, 26, 12), "जिम"),
    ("आज रात ठीक बारह बजे जिम याद दिलाना",
     _at(2026, 12, 26, 0), "जिम"),
    ("set alarm for tomorrow noon sharp",
     _at(2026, 12, 26, 12), "alarm"),
    ("alarm for midday tomorrow",
     _at(2026, 12, 26, 12), "alarm"),
    ("set alarm for tomorrow midday",
     _at(2026, 12, 26, 12), "alarm"),
])
def test_noon_midnight_word_clocks14(text, run_at, goal):
    _once(text, run_at, goal)


@pytest.mark.parametrize("text", [
    "remind me every day at midday gym",
    "remind me every day at noon sharp gym",
    "darroj dupari barobar bara vajta gym athavan kar",
    "har roz dopahar theek baara baje gym remind karo",
])
def test_daily_noon14(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    assert p.slots["when"] == {"kind": "daily",
                               "daily_time": "12:00"}, \
        (text, p.slots)
    assert p.slots["goal"] == "gym", (text, p.slots)


# ---------- B. hundred-compound word relatives ----------
@pytest.mark.parametrize("text,secs,goal", [
    ("ek sau bees minute baad dawai yaad dilana", 7200,
     "dawai"),
    ("shambhar vees minitanni dawai athavan kar", 7200,
     "dawai"),
    ("remind me in one hundred twenty minutes dawai",
     7200, "dawai"),
    ("remind me in a hundred and twenty minutes dawai",
     7200, "dawai"),
    ("remind me in two hundred minutes dawai", 12000,
     "dawai"),
    ("remind me in three hundred minutes dawai", 18000,
     "dawai"),
    ("don she minitanni dawai athavan kar", 12000,
     "dawai"),
    ("do sau minute baad dawai yaad dilana", 12000,
     "dawai"),
    ("teen she minitanni dawai athavan kar", 18000,
     "dawai"),
    ("tin sau minute baad dawai yaad dilana", 18000,
     "dawai"),
    ("एक सौ बीस मिनट बाद दवाई याद दिलाना", 7200, "दवाई"),
    ("शंभर वीस मिनिटांनी औषध आठवण कर", 7200, "औषध"),
    ("दोनशे मिनिटांनी औषध आठवण कर", 12000, "औषध"),
    ("दो सौ मिनट बाद दवाई याद दिलाना", 12000, "दवाई"),
    ("timer for one hundred twenty minutes", 7200,
     "timer"),
    ("ek sau bees minute ka timer lagao", 7200, "timer"),
])
def test_hundred_compound_relatives14(text, secs, goal):
    _once(text, NOW + secs, goal)


@pytest.mark.parametrize("text", [
    "ek sau bees rupaye ke aalu lao",
    "don she rupayache doodh aan",
    "buy milk for two hundred rupees",
    "do sau rupaye ka doodh lao",
])
def test_shopping_amount_never_schedules14(text):
    p = _parse(text)
    assert p.intent not in (
        "schedule_create", "schedule_edit",
        "schedule_cancel"), (text, p.intent, p.slots)


# ---------- C. recurrence tarikh / nth-weekday ----------
@pytest.mark.parametrize("text,when,goal", [
    ("har mahine ki pehli tarikh subah 9 baje bill "
     "remind karo",
     {"kind": "monthly", "month_day": 1,
      "daily_time": "09:00"}, "bill"),
    ("har mahine ki dusri tarikh subah 9 baje bill "
     "remind karo",
     {"kind": "monthly", "month_day": 2,
      "daily_time": "09:00"}, "bill"),
    ("dar mahinyachya pahilya tarkhela sakali 9 vajta "
     "bill athavan kar",
     {"kind": "monthly", "month_day": 1,
      "daily_time": "09:00"}, "bill"),
    ("dar mahinyachya dusrya tarkhela sakali 9 vajta "
     "bill athavan kar",
     {"kind": "monthly", "month_day": 2,
      "daily_time": "09:00"}, "bill"),
    ("har mahine ki aakhri tarikh subah 9 baje bill "
     "remind karo",
     {"kind": "monthly", "month_day": 31,
      "daily_time": "09:00"}, "bill"),
    ("dar mahinyachya shevatchya tarkhela sakali 9 "
     "vajta bill athavan kar",
     {"kind": "monthly", "month_day": 31,
      "daily_time": "09:00"}, "bill"),
    ("monthly on the first at 9 am remind me bill",
     {"kind": "monthly", "month_day": 1,
      "daily_time": "09:00"}, "bill"),
    ("monthly on the fifteenth at 9 am remind me bill",
     {"kind": "monthly", "month_day": 15,
      "daily_time": "09:00"}, "bill"),
    ("monthly on the last day at 9 am remind me bill",
     {"kind": "monthly", "month_day": 31,
      "daily_time": "09:00"}, "bill"),
    ("हर महीने की पहली तारीख सुबह 9 बजे बिल याद दिलाना",
     {"kind": "monthly", "month_day": 1,
      "daily_time": "09:00"}, "बिल"),
    ("दर महिन्याच्या पहिल्या तारखेला सकाळी ९ वाजता बिल "
     "आठवण कर",
     {"kind": "monthly", "month_day": 1,
      "daily_time": "09:00"}, "बिल"),
    ("हर महीने की आखिरी तारीख सुबह 9 बजे बिल याद दिलाना",
     {"kind": "monthly", "month_day": 31,
      "daily_time": "09:00"}, "बिल"),
    ("दर महिन्याच्या शेवटच्या तारखेला सकाळी ९ वाजता बिल "
     "आठवण कर",
     {"kind": "monthly", "month_day": 31,
      "daily_time": "09:00"}, "बिल"),
])
def test_monthly_tarikh14(text, when, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    assert p.slots["when"] == when, (text, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text,goal", [
    ("every month first monday 9 am remind me gym",
     "gym"),
    ("every month last friday 9 am remind me gym",
     "gym"),
    ("har mahine ke pehle somvar subah 9 baje gym "
     "remind karo", "gym"),
    ("har mahine ke aakhri shukravar subah 9 baje gym "
     "remind karo", "gym"),
    ("dar mahinyachya pahilya somvari sakali 9 vajta "
     "gym athavan kar", "gym"),
    ("dar mahinyachya shevatchya shukravari sakali 9 "
     "vajta gym athavan kar", "gym"),
    ("हर महीने के पहले सोमवार सुबह 9 बजे जिम याद दिलाना",
     "जिम"),
    ("दर महिन्याच्या पहिल्या सोमवारी सकाळी ९ वाजता जिम "
     "आठवण कर", "जिम"),
])
def test_nth_weekday_clarifies14(text, goal):
    p = _parse(text)
    assert p.slots["when"]["kind"] == "ambiguous", p.slots
    assert p.slots["goal"] == goal, (text, p.slots)


def test_nth_weekday_panel_creates_nothing14(tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(
        "every month first monday 9 am remind me gym",
        session="s")
    assert out["status"] != "done", out
    assert panel.scheduler.list() == []


# ---------- D. snooze / shift / move identity ----------
@pytest.mark.parametrize("text,selector,secs", [
    ("push gym reminder back by 10 minutes", "gym", 600),
    ("push gym bag reminder back by 10 minutes",
     "gym bag", 600),
    ("push back gym reminder by 10 minutes", "gym", 600),
    ("push back gym bag reminder by 10 minutes",
     "gym bag", 600),
    ("bring gym reminder earlier by 10 minutes",
     "gym", -600),
    ("bring gym bag reminder earlier by 10 minutes",
     "gym bag", -600),
    ("advance gym reminder by 10 minutes", "gym", -600),
    ("advance gym bag reminder by 10 minutes",
     "gym bag", -600),
    ("gym reminder dus minute aage badha do", "gym", 600),
    ("gym bag reminder dus minute aage badha do",
     "gym bag", 600),
    ("gym reminder dus minute peeche kar do", "gym",
     -600),
    ("gym reminder dus minute aage kar do", "gym", 600),
    ("snooze gym reminder by 1 hour 15 minutes",
     "gym", 4500),
    ("snooze gym bag reminder by 1 hour 15 minutes",
     "gym bag", 4500),
    ("snooze gym reminder", "gym", 600),
])
def test_shift_snooze_exact14(text, selector, secs):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent,
                                         p.slots)
    assert p.slots.get("selector") == selector, p.slots
    assert p.slots.get("snooze_seconds") == secs, p.slots


@pytest.mark.parametrize("text,selector,run_at", [
    ("move gym reminder to midday tomorrow", "gym",
     _at(2026, 12, 26, 12)),
    ("move gym bag reminder to midday tomorrow",
     "gym bag", _at(2026, 12, 26, 12)),
    ("snooze gym reminder till midday tomorrow", "gym",
     _at(2026, 12, 26, 12)),
    ("reschedule gym bag reminder for tomorrow midday",
     "gym bag", _at(2026, 12, 26, 12)),
])
def test_absolute_edit14(text, selector, run_at):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent,
                                         p.slots)
    assert p.slots.get("selector") == selector, p.slots
    assert p.slots["when"]["run_at"] == run_at, p.slots


@pytest.mark.parametrize("text", [
    "snooze gym reminder by a little",
    "snooze gym reminder by some minutes",
    "move gym reminder a bit earlier",
    "move gym reminder a bit later",
    "snooze gym reminder by minus 10 minutes",
    "snooze gym reminder by 0 minutes",
])
def test_vague_edit_clarifies14(text):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent,
                                         p.slots)
    assert not p.slots.get("snooze_seconds"), p.slots
    assert p.slots.get("when", {}).get("kind") == \
        "ambiguous", p.slots


def test_push_back_preserves_recurrence14(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("every day 9 am remind me gym", session="s")
    say("every day 10 am remind me gym bag", session="s")
    say("push back gym bag reminder by 10 minutes",
        session="s")
    jobs = {j.goal: j for j in panel.scheduler.list()}
    assert jobs["gym"].kind == "daily"
    assert jobs["gym"].next_run == _at(2026, 12, 26)
    assert jobs["gym bag"].kind == "daily"
    assert jobs["gym bag"].next_run == \
        _at(2026, 12, 26, 10, 10)


def test_advance_preserves_recurrence14(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("every monday 9 am remind me gym", session="s")
    say("advance gym reminder by 10 minutes",
        session="s")
    job = panel.scheduler.list()[0]
    assert job.kind == "weekly", job.to_dict()
    assert job.next_run == _at(2026, 12, 28, 8, 50)


def test_absolute_midday_move_recurring_once14(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("every day 9 am remind me gym", session="s")
    say("move gym reminder to midday tomorrow",
        session="s")
    job = panel.scheduler.list()[0]
    assert job.kind == "once", job.to_dict()
    assert job.next_run == _at(2026, 12, 26, 12)


def test_vague_snooze_panel_untouched14(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    out = say("snooze gym reminder by a little",
              session="s")
    assert out["status"] != "done", out
    jobs = panel.scheduler.list()
    assert len(jobs) == 1
    assert jobs[0].next_run == _at(2026, 12, 26)


# ---------- E. list scope / next identity ----------
@pytest.mark.parametrize("text,slots", [
    ("show monthly reminders",
     {"scope": "reminder", "kind": "monthly"}),
    ("show yearly reminders",
     {"scope": "reminder", "kind": "yearly"}),
    ("show once reminders",
     {"scope": "reminder", "kind": "once"}),
    ("show one-time reminders",
     {"scope": "reminder", "kind": "once"}),
    ("show monthly alarms",
     {"scope": "alarm", "kind": "monthly"}),
    ("mahinyache reminder dakhva",
     {"scope": "reminder", "kind": "monthly"}),
    ("har mahine ke reminder dikhao",
     {"scope": "reminder", "kind": "monthly"}),
    ("varshache reminder dakhva",
     {"scope": "reminder", "kind": "yearly"}),
    ("show reminders tomorrow morning",
     {"scope": "reminder", "day_offset": 1,
      "day_part": "morning"}),
    ("show reminders tomorrow evening",
     {"scope": "reminder", "day_offset": 1,
      "day_part": "evening"}),
    ("show tomorrow morning reminders",
     {"scope": "reminder", "day_offset": 1,
      "day_part": "morning"}),
    ("udya sakalche reminder dakhva",
     {"scope": "reminder", "day_offset": 1,
      "day_part": "morning"}),
    ("kal subah ke reminder dikhao",
     {"scope": "reminder", "day_offset": 1,
      "day_part": "morning"}),
    ("show reminders at noon",
     {"scope": "reminder", "clock": "12:00"}),
    ("show noon reminders",
     {"scope": "reminder", "clock": "12:00"}),
    ("show reminders at midday",
     {"scope": "reminder", "clock": "12:00"}),
    ("show reminders at midnight",
     {"scope": "reminder", "clock": "00:00"}),
    ("dupari bara vajta che reminder dakhva",
     {"scope": "reminder", "clock": "12:00"}),
    ("dopahar baara baje ke reminder dikhao",
     {"scope": "reminder", "clock": "12:00"}),
    ("show reminders tomorrow noon",
     {"scope": "reminder", "day_offset": 1,
      "clock": "12:00"}),
])
def test_list_scope14(text, slots):
    p = _parse(text)
    assert p.intent == "schedule_list", (text, p.intent,
                                         p.slots)
    for k, v in slots.items():
        assert p.slots.get(k) == v, (text, p.slots)


@pytest.mark.parametrize("text,selector", [
    ("next bill reminder when is it", "bill"),
    ("next gym bag reminder when is it", "gym bag"),
    ("majha pudhcha gym reminder kadhi aahe", "gym"),
    ("mera agla gym reminder kab hai", "gym"),
])
def test_next_job_identity14(text, selector):
    p = _parse(text)
    assert p.intent == "schedule_list", (text, p.intent,
                                         p.slots)
    assert p.slots.get("selector") == selector, p.slots


def test_list_scope_panel14(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("remind me tomorrow 6 pm bill", session="s")
    say("every month on the 15th at 9 am remind me rent",
        session="s")
    say("remind me tomorrow noon dawai", session="s")
    out = say("show monthly reminders", session="s")
    assert "rent" in out["answer"], out
    assert "gym" not in out["answer"], out
    out = say("show reminders tomorrow morning",
              session="s")
    assert "gym" in out["answer"], out
    assert "bill" not in out["answer"], out
    assert "dawai" not in out["answer"], out
    assert "rent" not in out["answer"], out
    out = say("show reminders tomorrow evening",
              session="s")
    assert "bill" in out["answer"], out
    assert "gym" not in out["answer"], out
    out = say("show reminders at noon", session="s")
    assert "dawai" in out["answer"], out
    assert "gym" not in out["answer"], out
    out = say("show once reminders", session="s")
    assert "gym" in out["answer"], out
    assert "rent" not in out["answer"], out


# ---------- F. inert conditional ----------
@pytest.mark.parametrize("text", [
    "when gym opens remind me bag",
    "when the gym opens remind me bag",
    "gym ughadlyavar bag athavan kar",
    "gym khulne par bag yaad dilana",
    "gym ughadle ki bag athavan kar",
    "after lunch remind me gym",
    "jevananantar gym athavan kar",
    "khana khane ke baad gym yaad dilana",
    "before leaving home remind me keys",
    "ghar sodnyapurvi chavi athavan kar",
    "ghar chhodne se pehle chabi yaad dilana",
    "unless i call remind me gym",
    "once i reach home remind me gym",
    "after i wake up remind me gym",
    "before i leave remind me keys",
    "mi nighnyapurvi chavi athavan kar",
    "main nikalne se pehle chabi yaad dilana",
])
def test_inert14(text):
    p = _parse(text)
    assert p.intent not in (
        "schedule_create", "schedule_edit",
        "schedule_cancel", "operator_task"), \
        (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "after lunch remind me gym",
    "gym ughadlyavar bag athavan kar",
])
def test_inert_creates_nothing14(tmp_path, text):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say(text, session="s")
    say("9 am", session="s")
    assert panel.scheduler.list() == []


# ---------- G. dates ----------
@pytest.mark.parametrize("text,run_at,goal", [
    ("pandhra january la sakali 9 vajta bill athavan "
     "kar", _at(2027, 1, 15), "bill"),
    ("remind me 29 february 2028 noon bill",
     _at(2028, 2, 29, 12), "bill"),
])
def test_dates14(text, run_at, goal):
    _once(text, run_at, goal)


def test_invalid_date_noon_clarifies14():
    p = _parse("remind me 31 april 2027 noon bill")
    assert p.slots["when"]["kind"] == "ambiguous", p.slots


# ---------- H. compound tails gated ----------
@pytest.mark.parametrize("text", [
    "remind me tomorrow 9 am gym after that open chrome",
    "remind me tomorrow 9 am gym plus open chrome",
    "remind me tomorrow 9 am gym and also open chrome",
    "udya sakali 9 vajta gym athavan kar mag chrome "
    "ughad",
    "kal subah 9 baje gym yaad dilana phir chrome "
    "khol do",
])
def test_compound_tail_gated14(tmp_path, text):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    out = say(text, session="s")
    assert out["status"] == "confirm", (text, out)
    assert panel.scheduler.list() == [], text
    say("nahi", session="s")
    assert panel.scheduler.list() == [], text
