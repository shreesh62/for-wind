"""Overnight crazy339 scheduler round 15 holdouts.

Beyond rounds 6-14: duparche/ratriche/madhyanhi/
madhyaratri and dopahar/raat-ke-baarah noon-midnight
clocks (ratri/raat bara daily is 00:00, never noon),
bara-vajun/bajkar minute clocks, pahate dawn clocks,
bare daypart clarifies with a clean goal, sava/dedh
sau and savva/deed she hundred fractions, ninety-five/
panchannav/pachanve relatives, tasanni/secondanni
units, pav/ardhya-tasacha and pauna-ghanta timers,
Devanagari teesri tarikh, yearly every-year/dar-varshi/
har-saal Devanagari, third/fourth nth-weekday clarifies
with a clean goal in all scripts, defer/put-off edits
with exact identity, few-minutes/thoda-sa/kahi-minute
vague clarifies, alarm-selector snooze, hundred-compound
snooze, move-to-tonight-midnight, tonight/afternoon/
weekend/this-week/pending/overdue and ratriche/
duparche list scope, next-alarm identity, conditional
gelo-tar/ughadle-tar inert frames, Marathi/Hindi
word-number January dates, darroj-sakali-hindit
language immediate, uske-baad/nantar/afterwards tails
confirm-gated, and quiet-hours shapes stay the honest
absence (never an edit of the recent job).  Snooze/
shift preserves recurrence, absolute move of a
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


# ---------- A. noon/midnight/daypart word clocks ----------
@pytest.mark.parametrize("text,run_at,goal", [
    ("remind me tomorrow at twelve o'clock noon gym",
     _at(2026, 12, 26, 12), "gym"),
    ("remind me tonight at twelve o'clock midnight gym",
     _at(2026, 12, 26, 0), "gym"),
    ("remind me tomorrow at 12 o'clock noon gym",
     _at(2026, 12, 26, 12), "gym"),
    ("udya duparche bara vajta gym athavan kar",
     _at(2026, 12, 26, 12), "gym"),
    ("aaj ratriche bara vajta gym athavan kar",
     _at(2026, 12, 26, 0), "gym"),
    ("udya madhyanhi bara vajta gym athavan kar",
     _at(2026, 12, 26, 12), "gym"),
    ("aaj madhyaratri gym athavan kar",
     _at(2026, 12, 26, 0), "gym"),
    ("udya madhyanhi gym athavan kar",
     _at(2026, 12, 26, 12), "gym"),
    ("kal dopahar ke baarah baje gym remind karo",
     _at(2026, 12, 26, 12), "gym"),
    ("aaj raat ke baarah baje gym remind karo",
     _at(2026, 12, 26, 0), "gym"),
    ("उद्या दुपारचे बारा वाजता जिम आठवण कर",
     _at(2026, 12, 26, 12), "जिम"),
    ("आज रात्रीचे बारा वाजता जिम आठवण कर",
     _at(2026, 12, 26, 0), "जिम"),
    ("आज मध्यरात्री जिम आठवण कर",
     _at(2026, 12, 26, 0), "जिम"),
    ("उद्या मध्यान्ही जिम आठवण कर",
     _at(2026, 12, 26, 12), "जिम"),
    ("कल दोपहर के बारह बजे जिम याद दिलाना",
     _at(2026, 12, 26, 12), "जिम"),
    ("आज रात के बारह बजे जिम याद दिलाना",
     _at(2026, 12, 26, 0), "जिम"),
    ("remind me tomorrow at twenty minutes past noon gym",
     _at(2026, 12, 26, 12, 20), "gym"),
    ("remind me tonight at twenty minutes to midnight "
     "gym", _at(2026, 12, 25, 23, 40), "gym"),
    ("remind me tomorrow at quarter past midday gym",
     _at(2026, 12, 26, 12, 15), "gym"),
    ("remind me tonight at half past midnight gym",
     _at(2026, 12, 26, 0, 30), "gym"),
    ("udya dupari bara vajun vees minitanni gym athavan "
     "kar", _at(2026, 12, 26, 12, 20), "gym"),
    ("kal dopahar baara bajkar bees minute par gym "
     "remind karo", _at(2026, 12, 26, 12, 20), "gym"),
    ("set alarm for tonight midnight sharp",
     _at(2026, 12, 26, 0), "alarm"),
    ("alarm udya duparche bara vajta lav",
     _at(2026, 12, 26, 12), "alarm"),
    ("udya pahate paach vajta gym athavan kar",
     _at(2026, 12, 26, 5), "gym"),
    ("उद्या पहाटे पाच वाजता जिम आठवण कर",
     _at(2026, 12, 26, 5), "जिम"),
    ("kal subah paanch baje gym remind karo",
     _at(2026, 12, 26, 5), "gym"),
    ("udya sandhyakali saat vajta gym athavan kar",
     _at(2026, 12, 26, 19), "gym"),
])
def test_word_clocks15(text, run_at, goal):
    _once(text, run_at, goal)


@pytest.mark.parametrize("text,when,goal", [
    ("every day at midnight gym remind me",
     {"kind": "daily", "daily_time": "00:00"}, "gym"),
    ("darroj ratri bara vajta gym athavan kar",
     {"kind": "daily", "daily_time": "00:00"}, "gym"),
    ("har roz raat baarah baje gym remind karo",
     {"kind": "daily", "daily_time": "00:00"}, "gym"),
    ("darroj duparche bara vajta gym athavan kar",
     {"kind": "daily", "daily_time": "12:00"}, "gym"),
])
def test_daily_midnight_noon15(text, when, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    assert p.slots["when"] == when, (text, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text", [
    "remind me tomorrow early morning gym",
    "remind me tomorrow late evening gym",
    "remind me tomorrow afternoon gym",
    "remind me tomorrow night gym",
])
def test_bare_daypart_clarifies_clean15(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    assert p.slots["when"]["kind"] == "ambiguous", p.slots
    assert p.slots["goal"] == "gym", (text, p.slots)


# ---------- B. word relatives / timers / alarms ----------
@pytest.mark.parametrize("text,secs,goal", [
    ("ek sau pachas minute baad dawai yaad dilana", 9000,
     "dawai"),
    ("shambhar pannas minitanni dawai athavan kar", 9000,
     "dawai"),
    ("don she pannas minitanni dawai athavan kar", 15000,
     "dawai"),
    ("do sau pachas minute baad dawai yaad dilana", 15000,
     "dawai"),
    ("remind me in two hundred fifty minutes dawai",
     15000, "dawai"),
    ("remind me in one hundred fifty minutes dawai",
     9000, "dawai"),
    ("sava sau minute baad dawai yaad dilana", 7500,
     "dawai"),
    ("savva she minitanni dawai athavan kar", 7500,
     "dawai"),
    ("dedh sau minute baad dawai yaad dilana", 9000,
     "dawai"),
    ("deed she minitanni dawai athavan kar", 9000,
     "dawai"),
    ("ninety five minutes baad dawai yaad dilana", 5700,
     "dawai"),
    ("remind me in ninety-five minutes dawai", 5700,
     "dawai"),
    ("panchannav minitanni dawai athavan kar", 5700,
     "dawai"),
    ("pachanve minute baad dawai yaad dilana", 5700,
     "dawai"),
    ("navvad secondanni dawai athavan kar", 90, "dawai"),
    ("nabbe second baad dawai yaad dilana", 90, "dawai"),
    ("don tasanni dawai athavan kar", 7200, "dawai"),
    ("do ghante baad dawai yaad dilana", 7200, "dawai"),
    ("dedh ghanta baad dawai yaad dilana", 5400, "dawai"),
    ("deed tasanni dawai athavan kar", 5400, "dawai"),
    ("एक सौ पचास मिनट बाद दवाई याद दिलाना", 9000, "दवाई"),
    ("शंभर पन्नास मिनिटांनी औषध आठवण कर", 9000, "औषध"),
    ("timer for two hundred fifty minutes", 15000,
     "timer"),
    ("don she pannas minitancha timer lav", 15000,
     "timer"),
    ("pav tasacha timer lav", 900, "timer"),
    ("ardhya tasacha timer lav", 1800, "timer"),
    ("pauna ghanta ka timer lagao", 2700, "timer"),
    ("aadhe ghante ka timer lagao", 1800, "timer"),
    ("set alarm in ninety minutes", 5400, "alarm"),
    ("navvad minitanni alarm lav", 5400, "alarm"),
])
def test_word_relatives15(text, secs, goal):
    _once(text, NOW + secs, goal)


@pytest.mark.parametrize("text", [
    "ek sau pachas rupaye ke aalu lao",
    "don she pannas rupayache doodh aan",
    "sava sau rupaye ka doodh lao",
    "dedh sau rupaye ka doodh lao",
])
def test_shopping_amount_never_schedules15(text):
    p = _parse(text)
    assert p.intent not in (
        "schedule_create", "schedule_edit",
        "schedule_cancel"), (text, p.intent, p.slots)


# ---------- C. recurrence ----------
@pytest.mark.parametrize("text,when,goal", [
    ("har mahine ki teesri tarikh subah 9 baje bill "
     "remind karo",
     {"kind": "monthly", "month_day": 3,
      "daily_time": "09:00"}, "bill"),
    ("har mahine ki chauthi tarikh subah 9 baje bill "
     "remind karo",
     {"kind": "monthly", "month_day": 4,
      "daily_time": "09:00"}, "bill"),
    ("dar mahinyachya tisrya tarkhela sakali 9 vajta "
     "bill athavan kar",
     {"kind": "monthly", "month_day": 3,
      "daily_time": "09:00"}, "bill"),
    ("हर महीने की तीसरी तारीख सुबह 9 बजे बिल याद दिलाना",
     {"kind": "monthly", "month_day": 3,
      "daily_time": "09:00"}, "बिल"),
    ("दर महिन्याच्या तिसऱ्या तारखेला सकाळी ९ वाजता बिल "
     "आठवण कर",
     {"kind": "monthly", "month_day": 3,
      "daily_time": "09:00"}, "बिल"),
    ("har saal 15 august subah 9 baje flag remind karo",
     {"kind": "yearly", "month": 8, "month_day": 15,
      "daily_time": "09:00"}, "flag"),
    ("dar varshi 15 august la sakali 9 vajta flag "
     "athavan kar",
     {"kind": "yearly", "month": 8, "month_day": 15,
      "daily_time": "09:00"}, "flag"),
    ("every year on august 15 at 9 am remind me flag",
     {"kind": "yearly", "month": 8, "month_day": 15,
      "daily_time": "09:00"}, "flag"),
    ("हर साल 15 अगस्त सुबह 9 बजे झंडा याद दिलाना",
     {"kind": "yearly", "month": 8, "month_day": 15,
      "daily_time": "09:00"}, "झंडा"),
    ("दर वर्षी १५ ऑगस्टला सकाळी ९ वाजता झेंडा आठवण कर",
     {"kind": "yearly", "month": 8, "month_day": 15,
      "daily_time": "09:00"}, "झेंडा"),
])
def test_recurrence15(text, when, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    assert p.slots["when"] == when, (text, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text,goal", [
    ("every month third wednesday 9 am remind me gym",
     "gym"),
    ("every month fourth thursday 9 am remind me gym",
     "gym"),
    ("har mahine ke teesre budhvar subah 9 baje gym "
     "remind karo", "gym"),
    ("har mahine ke chauthe guruvar subah 9 baje gym "
     "remind karo", "gym"),
    ("dar mahinyachya tisrya budhvari sakali 9 vajta "
     "gym athavan kar", "gym"),
    ("dar mahinyachya chauthya guruvar i sakali 9 vajta "
     "gym athavan kar", "gym"),
    ("हर महीने के तीसरे बुधवार सुबह 9 बजे जिम याद दिलाना",
     "जिम"),
    ("दर महिन्याच्या तिसऱ्या बुधवारी सकाळी ९ वाजता जिम "
     "आठवण कर", "जिम"),
    ("monthly third wednesday remind me gym", "gym"),
])
def test_nth_weekday_clarifies15(text, goal):
    p = _parse(text)
    assert p.slots["when"]["kind"] == "ambiguous", p.slots
    assert p.slots["goal"] == goal, (text, p.slots)


def test_nth_weekday_panel_creates_nothing15(tmp_path):
    panel = _panel(tmp_path)
    out = panel.conversation.handle(
        "every month third wednesday 9 am remind me gym",
        session="s")
    assert out["status"] != "done", out
    assert panel.scheduler.list() == []


# ---------- D. snooze / shift / move identity ----------
@pytest.mark.parametrize("text,selector,secs", [
    ("delay gym reminder by 10 minutes", "gym", 600),
    ("delay gym bag reminder by 10 minutes",
     "gym bag", 600),
    ("defer gym reminder by 10 minutes", "gym", 600),
    ("defer gym bag reminder by 10 minutes",
     "gym bag", 600),
    ("put off gym reminder by 10 minutes", "gym", 600),
    ("put gym reminder off by 10 minutes", "gym", 600),
    ("put off gym bag reminder by 10 minutes",
     "gym bag", 600),
    ("gym reminder daha minute pudhe kar", "gym", 600),
    ("gym bag reminder daha minute pudhe kar",
     "gym bag", 600),
    ("gym reminder daha minute mage ghe", "gym", -600),
    ("gym reminder dus minute aage dhakel do", "gym",
     600),
    ("snooze alarm by 5 minutes", "alarm", 300),
    ("alarm paach minute pudhe kar", "alarm", 300),
    ("snooze gym reminder by ninety minutes", "gym",
     5400),
    ("snooze gym reminder by ek sau bees minute", "gym",
     7200),
    ("snooze gym bag reminder by ek sau bees minute",
     "gym bag", 7200),
])
def test_shift_snooze_exact15(text, selector, secs):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent,
                                         p.slots)
    assert p.slots.get("selector") == selector, p.slots
    assert p.slots.get("snooze_seconds") == secs, p.slots


@pytest.mark.parametrize("text,selector,run_at", [
    ("move gym reminder to tomorrow noon sharp", "gym",
     _at(2026, 12, 26, 12)),
    ("move gym reminder to tonight midnight sharp",
     "gym", _at(2026, 12, 26, 0)),
    ("move gym bag reminder to tonight midnight sharp",
     "gym bag", _at(2026, 12, 26, 0)),
    ("move gym reminder to tomorrow midday sharp", "gym",
     _at(2026, 12, 26, 12)),
])
def test_absolute_edit15(text, selector, run_at):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent,
                                         p.slots)
    assert p.slots.get("selector") == selector, p.slots
    assert p.slots["when"]["run_at"] == run_at, p.slots


@pytest.mark.parametrize("text,selector", [
    ("snooze gym reminder by a few minutes", "gym"),
    ("snooze gym reminder by few minutes", "gym"),
    ("snooze gym bag reminder by a few minutes",
     "gym bag"),
    ("gym reminder thoda sa aage kar do", "gym"),
    ("gym bag reminder thoda sa aage kar do", "gym bag"),
    ("gym reminder kahi minute pudhe kar", "gym"),
    ("gym bag reminder kahi minute pudhe kar",
     "gym bag"),
])
def test_vague_edit_clarifies15(text, selector):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent,
                                         p.slots)
    assert p.slots.get("selector") == selector, p.slots
    assert not p.slots.get("snooze_seconds"), p.slots
    assert p.slots.get("when", {}).get("kind") == \
        "ambiguous", p.slots


def test_defer_preserves_recurrence15(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("every day 9 am remind me gym", session="s")
    say("every day 10 am remind me gym bag", session="s")
    say("defer gym bag reminder by 10 minutes",
        session="s")
    jobs = {j.goal: j for j in panel.scheduler.list()}
    assert jobs["gym"].kind == "daily"
    assert jobs["gym"].next_run == _at(2026, 12, 26)
    assert jobs["gym bag"].kind == "daily"
    assert jobs["gym bag"].next_run == \
        _at(2026, 12, 26, 10, 10)


def test_absolute_tonight_midnight_recurring_once15(
        tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("every day 9 am remind me gym", session="s")
    say("move gym reminder to tonight midnight sharp",
        session="s")
    job = panel.scheduler.list()[0]
    assert job.kind == "once", job.to_dict()
    assert job.next_run == _at(2026, 12, 26, 0)


def test_vague_few_snooze_panel_untouched15(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    out = say("snooze gym reminder by a few minutes",
              session="s")
    assert out["status"] != "done", out
    jobs = panel.scheduler.list()
    assert len(jobs) == 1
    assert jobs[0].next_run == _at(2026, 12, 26)


# ---------- E. list scope / next identity ----------
@pytest.mark.parametrize("text,slots", [
    ("show tonight reminders",
     {"scope": "reminder", "day_offset": 0,
      "day_part": "night"}),
    ("show tomorrow night reminders",
     {"scope": "reminder", "day_offset": 1,
      "day_part": "night"}),
    ("show tomorrow afternoon reminders",
     {"scope": "reminder", "day_offset": 1,
      "day_part": "afternoon"}),
    ("show afternoon reminders",
     {"scope": "reminder", "day_part": "afternoon"}),
    ("show weekend reminders",
     {"scope": "reminder", "weekend_offset": 0}),
    ("show this week reminders",
     {"scope": "reminder", "within_days": 7}),
    ("show pending reminders",
     {"scope": "reminder", "status": "active"}),
    ("show overdue reminders",
     {"scope": "reminder", "status": "overdue"}),
    ("aaj ratriche reminder dakhva",
     {"scope": "reminder", "day_offset": 0,
      "day_part": "night"}),
    ("udya duparche reminder dakhva",
     {"scope": "reminder", "day_offset": 1,
      "day_part": "afternoon"}),
    ("aaj raat ke reminder dikhao",
     {"scope": "reminder", "day_offset": 0,
      "day_part": "night"}),
    ("kal dopahar ke reminder dikhao",
     {"scope": "reminder", "day_offset": 1,
      "day_part": "afternoon"}),
    ("show alarms tomorrow morning",
     {"scope": "alarm", "day_offset": 1,
      "day_part": "morning"}),
    ("show tomorrow midnight reminders",
     {"scope": "reminder", "day_offset": 1,
      "clock": "00:00"}),
    ("show midnight alarms",
     {"scope": "alarm", "clock": "00:00"}),
])
def test_list_scope15(text, slots):
    p = _parse(text)
    assert p.intent == "schedule_list", (text, p.intent,
                                         p.slots)
    for k, v in slots.items():
        assert p.slots.get(k) == v, (text, p.slots)


@pytest.mark.parametrize("text", [
    "next alarm when is it",
    "pudhcha alarm kadhi aahe",
    "agla alarm kab hai",
])
def test_next_alarm15(text):
    p = _parse(text)
    assert p.intent == "schedule_list", (text, p.intent,
                                         p.slots)
    assert p.slots.get("scope") == "alarm", p.slots


def test_list_scope_panel15(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tonight 9 pm gym", session="s")
    say("remind me tomorrow 9 am bill", session="s")
    say("remind me tomorrow 1 pm dawai", session="s")
    out = say("show tonight reminders", session="s")
    assert "gym" in out["answer"], out
    assert "bill" not in out["answer"], out
    out = say("show afternoon reminders", session="s")
    assert "dawai" in out["answer"], out
    assert "gym" not in out["answer"], out
    assert "bill" not in out["answer"], out
    out = say("show pending reminders", session="s")
    assert "gym" in out["answer"], out
    assert "bill" in out["answer"], out


# ---------- F. inert conditional/reported/past ----------
@pytest.mark.parametrize("text", [
    "if it rains remind me umbrella",
    "pavus padla tar chhatri athavan kar",
    "barish ho to chhata yaad dilana",
    "mom said remind me tomorrow 9 am gym",
    "aai mhanali udya sakali 9 vajta gym athavan kar",
    "mummy ne kaha kal subah 9 baje gym yaad dilana",
    "kal subah 9 baje gym yaad dilaya tha",
    "udya gym la gelo tar bag athavan kar",
    "agar kal gym jaun to bag yaad dilana",
    "jab gym khule tab bag yaad dilana",
    "gym ughadle tar bag athavan kar",
])
def test_inert15(text):
    p = _parse(text)
    assert p.intent not in (
        "schedule_create", "schedule_edit",
        "schedule_cancel", "operator_task"), \
        (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "udya gym la gelo tar bag athavan kar",
    "gym ughadle tar bag athavan kar",
])
def test_inert_creates_nothing15(tmp_path, text):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say(text, session="s")
    say("9 am", session="s")
    assert panel.scheduler.list() == []


def test_yesterday_clarifies15():
    p = _parse("remind me yesterday 9 am gym")
    assert p.slots["when"]["kind"] == "ambiguous", p.slots
    assert p.slots["goal"] == "gym", p.slots


# ---------- G. dates / language / quiet hours ----------
@pytest.mark.parametrize("text,run_at,goal", [
    ("sola january la sakali 9 vajta bill athavan kar",
     _at(2027, 1, 16), "bill"),
    ("solah january ko subah 9 baje bill yaad dilana",
     _at(2027, 1, 16), "bill"),
    ("tis january la sakali 9 vajta bill athavan kar",
     _at(2027, 1, 30), "bill"),
    ("ektees january la sakali 9 vajta bill athavan kar",
     _at(2027, 1, 31), "bill"),
    ("iktees january ko subah 9 baje bill yaad dilana",
     _at(2027, 1, 31), "bill"),
])
def test_word_dates15(text, run_at, goal):
    _once(text, run_at, goal)


@pytest.mark.parametrize("text", [
    "remind me 30 february 2027 9 am bill",
    "remind me 29 february 2027 9 am bill",
])
def test_invalid_dates_clarify15(text):
    p = _parse(text)
    assert p.slots["when"]["kind"] == "ambiguous", p.slots


@pytest.mark.parametrize("text,value", [
    ("roz subah english me jawab do", "en"),
    ("darroj sakali hindit bol", "hi"),
    ("har subah marathi me jawab do", "mr"),
    ("roz sakali marathit bol", "mr"),
    ("har roz subah english me baat karo", "en"),
    ("darroj sakali english madhe uttar de", "en"),
    ("रोज सुबह हिंदी में जवाब दो", "hi"),
    ("दररोज सकाळी मराठीत उत्तर दे", "mr"),
])
def test_roz_subah_language_immediate15(text, value):
    p = _parse(text)
    assert p.intent == "settings_set", (text, p.intent,
                                        p.slots)
    assert p.slots.get("field") == "language", p.slots
    assert p.slots.get("value") == value, p.slots


@pytest.mark.parametrize("text", [
    "ratri 10 nantar reminder nako",
    "raat 10 ke baad reminder mat bhejo",
    "no reminders after 10 pm",
    "quiet hours on karo",
])
def test_quiet_hours_honest_absence15(text):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == \
        "quiet_hours_unavailable", p.slots


def test_quiet_hours_panel_untouched15(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("no reminders after 10 pm", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1
    assert jobs[0].next_run == _at(2026, 12, 26)


# ---------- H. compound tails gated ----------
@pytest.mark.parametrize("text", [
    "remind me tomorrow 9 am gym uske baad chrome kholo",
    "udya sakali 9 vajta gym athavan kar nantar chrome "
    "ughad",
    "remind me tomorrow 9 am gym afterwards open chrome",
    "kal subah 9 baje gym yaad dilana uske baad chrome "
    "khol do",
])
def test_compound_tail_gated15(tmp_path, text):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    out = say(text, session="s")
    assert out["status"] == "confirm", (text, out)
    assert panel.scheduler.list() == [], text
    say("nahi", session="s")
    assert panel.scheduler.list() == [], text
