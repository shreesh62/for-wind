"""Overnight crazy357 scheduler round 16 holdouts.

Beyond rounds 6-15: roman-Marathi pavne/savva fraction
clocks and afternoon quarter-to, minute-kam/kami and
vajun/bajkar word-minute clocks, bhor/pahat/savere dawn
and shaam-dhale/sandhya-samayi dusk clocks, bare
dawn/dusk/sunrise/sunset/suryoday/suryast clarifies with
a clean goal, din-ke-baarah and bhar-dupari noon,
ardhi-ratri/madhyaratra midnight in both scripts,
fraction hundred relatives (sava-dhai-paune-sadhe sau/
she compounds computed, shopping amounts never
scheduling), savva/pavne/adich tasanni and deed-
divasanni relatives, fraction tasacha timers and
timer-for-dhai-ghanta, ek-divas-sodun alternate days,
only/sirf/fakt weekday/weekend sets with clean goals,
pratidin/dar-divas/rojchya-roj daily, pratyek-
aathvadyat and dar-dusrya-aathvadyala weekly/biweekly,
fifth/dusre nth-weekday clarifies, prepone/adhi/tal/
pull-forward/move-up edits with exact gym-vs-gym-bag
identity, postpone selector identity, fraction-ghanta/
tas snooze amounts, kadhun-tak cancel identity, vague
sometime/soon/thodi-der/kuch-der/lavkar/jaldi creates
clarifying with a clean goal, missed/late/due-today/
due-tomorrow/evening/dawn/parso and pahateche/
sandhyakalche list scope, hypothetical/dream inert
frames, Marathi night-disturb and no-reminders-at-night
quiet-hours absence with the DND toggle staying
distinct, ani-mag/aur-fir/tyanantar/and-also/sobat
compound tails confirm-gated, indian/bharatiya and
eastern/pacific/central/mountain zone words, and
narso/pudhchya-aathavdyat/pudhchya-mahinyat/agle-
mahine/next-month-fifth/pudhchya-varshi/agle-saal date
words.  Snooze/shift preserves recurrence, vague
snooze clarifies and leaves the panel untouched.
Fakes/tmp only; voice off, T21 gated, nothing sent.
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


# ---------- A. fraction / dawn / dusk / noon clocks ----
@pytest.mark.parametrize("text,run_at,goal", [
    ("kal dopahar paune teen baje gym remind karo",
     _at(2026, 12, 26, 14, 45), "gym"),
    ("kal subah sava chaar baje gym remind karo",
     _at(2026, 12, 26, 4, 15), "gym"),
    ("kal shaam sadhe saat baje gym remind karo",
     _at(2026, 12, 26, 19, 30), "gym"),
    ("kal subah saade paanch baje gym remind karo",
     _at(2026, 12, 26, 5, 30), "gym"),
    ("udya dupari pavne teen vajta gym athavan kar",
     _at(2026, 12, 26, 14, 45), "gym"),
    ("udya sakali savva chaar vajta gym athavan kar",
     _at(2026, 12, 26, 4, 15), "gym"),
    ("udya sandhyakali sadhe saat vajta gym athavan kar",
     _at(2026, 12, 26, 19, 30), "gym"),
    ("उद्या दुपारी पावणे तीन वाजता जिम आठवण कर",
     _at(2026, 12, 26, 14, 45), "जिम"),
    ("कल शाम साढ़े सात बजे जिम याद दिलाना",
     _at(2026, 12, 26, 19, 30), "जिम"),
    ("remind me tomorrow afternoon quarter to three gym",
     _at(2026, 12, 26, 14, 45), "gym"),
    ("remind me tomorrow evening ten to six gym",
     _at(2026, 12, 26, 17, 50), "gym"),
    ("kal dopahar teen bajne me paanch minute kam gym "
     "remind karo", _at(2026, 12, 26, 14, 55), "gym"),
    ("udya dupari teen vajayla paach minita kami gym "
     "athavan kar", _at(2026, 12, 26, 14, 55), "gym"),
    ("udya dupari teen vajun paach minita gym athavan "
     "kar", _at(2026, 12, 26, 15, 5), "gym"),
    ("kal dopahar teen bajkar paanch minute gym remind "
     "karo", _at(2026, 12, 26, 15, 5), "gym"),
    ("kal bhor paanch baje gym remind karo",
     _at(2026, 12, 26, 5), "gym"),
    ("udya pahat paach vajta gym athavan kar",
     _at(2026, 12, 26, 5), "gym"),
    ("kal savere paanch baje gym remind karo",
     _at(2026, 12, 26, 5), "gym"),
    ("udya sakali lavkar paach vajta gym athavan kar",
     _at(2026, 12, 26, 5), "gym"),
    ("kal shaam dhale saat baje gym remind karo",
     _at(2026, 12, 26, 19), "gym"),
    ("udya sandhya samayi saat vajta gym athavan kar",
     _at(2026, 12, 26, 19), "gym"),
    ("kal din ke baarah baje gym remind karo",
     _at(2026, 12, 26, 12), "gym"),
    ("udya bhar dupari bara vajta gym athavan kar",
     _at(2026, 12, 26, 12), "gym"),
    ("udya bhar duparche bara vajta gym athavan kar",
     _at(2026, 12, 26, 12), "gym"),
    ("aaj ardhi ratri gym athavan kar",
     _at(2026, 12, 26, 0), "gym"),
    ("aaj madhyaratra gym athavan kar",
     _at(2026, 12, 26, 0), "gym"),
    ("आज आधी रात जिम याद दिलाना",
     _at(2026, 12, 26, 0), "जिम"),
    ("आज अर्ध्या रात्री जिम आठवण कर",
     _at(2026, 12, 26, 0), "जिम"),
    ("remind me tomorrow at mid noon gym",
     _at(2026, 12, 26, 12), "gym"),
])
def test_word_clocks16(text, run_at, goal):
    _once(text, run_at, goal)


@pytest.mark.parametrize("text,goal", [
    ("remind me tomorrow at dawn gym", "gym"),
    ("remind me tomorrow at dusk gym", "gym"),
    ("remind me tomorrow at sunrise gym", "gym"),
    ("remind me tomorrow at sunset gym", "gym"),
    ("kal suryoday ke samay gym remind karo", "gym"),
    ("udya suryastachya veli gym athavan kar", "gym"),
    ("remind me tonight at dead of night gym", "gym"),
    ("every day at dawn gym remind me", "gym"),
    ("darroj pahate gym athavan kar", "gym"),
])
def test_bare_dawn_dusk_clarifies_clean16(text, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    assert p.slots["when"]["kind"] == "ambiguous", p.slots
    assert p.slots["goal"] == goal, (text, p.slots)


# ---------- B. relatives / timers ----------
@pytest.mark.parametrize("text,secs,goal", [
    ("teen sau pachas minute baad dawai yaad dilana",
     21000, "dawai"),
    ("char sau minute baad dawai yaad dilana", 24000,
     "dawai"),
    ("paach she minitanni dawai athavan kar", 30000,
     "dawai"),
    ("teen she pannas minitanni dawai athavan kar",
     21000, "dawai"),
    ("sava do sau minute baad dawai yaad dilana", 13500,
     "dawai"),
    ("dhai sau minute baad dawai yaad dilana", 15000,
     "dawai"),
    ("paune do sau minute baad dawai yaad dilana", 10500,
     "dawai"),
    ("sadhe teen sau minute baad dawai yaad dilana",
     21000, "dawai"),
    ("pavne don she minitanni dawai athavan kar", 10500,
     "dawai"),
    ("savva don she minitanni dawai athavan kar", 13500,
     "dawai"),
    ("dhai ghanta baad dawai yaad dilana", 9000, "dawai"),
    ("paune do ghante baad dawai yaad dilana", 6300,
     "dawai"),
    ("sava ghanta baad dawai yaad dilana", 4500, "dawai"),
    ("sadhe teen ghante baad dawai yaad dilana", 12600,
     "dawai"),
    ("savva tasanni dawai athavan kar", 4500, "dawai"),
    ("pavne tasanni dawai athavan kar", 2700, "dawai"),
    ("adich tasanni dawai athavan kar", 9000, "dawai"),
    ("deed divasanni dawai athavan kar", 129600, "dawai"),
    ("paune ghante baad dawai yaad dilana", 2700,
     "dawai"),
    ("timer for dhai ghanta", 9000, "timer"),
    ("adich tasacha timer lav", 9000, "timer"),
    ("pavne tasacha timer lav", 2700, "timer"),
    ("savva tasacha timer lav", 4500, "timer"),
])
def test_word_relatives16(text, secs, goal):
    _once(text, NOW + secs, goal)


@pytest.mark.parametrize("text", [
    "sava do sau rupaye ka doodh lao",
    "dhai sau rupaye ka doodh lao",
    "pavne don she rupayache doodh aan",
    "sadhe teen sau rupaye ka doodh lao",
])
def test_shopping_amount_never_schedules16(text):
    p = _parse(text)
    assert p.intent not in (
        "schedule_create", "schedule_edit",
        "schedule_cancel"), (text, p.intent, p.slots)


# ---------- C. recurrence ----------
@pytest.mark.parametrize("text,when,goal", [
    ("ek divas sodun sakali 9 vajta gym athavan kar",
     {"kind": "interval", "interval_seconds": 172800,
      "daily_time": "09:00"}, "gym"),
    ("only weekdays 9 am remind me gym",
     {"kind": "weekly", "weekdays": [0, 1, 2, 3, 4],
      "daily_time": "09:00"}, "gym"),
    ("sirf weekdays subah 9 baje gym remind karo",
     {"kind": "weekly", "weekdays": [0, 1, 2, 3, 4],
      "daily_time": "09:00"}, "gym"),
    ("fakt weekdays sakali 9 vajta gym athavan kar",
     {"kind": "weekly", "weekdays": [0, 1, 2, 3, 4],
      "daily_time": "09:00"}, "gym"),
    ("only weekends 9 am remind me gym",
     {"kind": "weekly", "weekdays": [5, 6],
      "daily_time": "09:00"}, "gym"),
    ("sirf weekend subah 9 baje gym remind karo",
     {"kind": "weekly", "weekdays": [5, 6],
      "daily_time": "09:00"}, "gym"),
    ("fakt weekend la sakali 9 vajta gym athavan kar",
     {"kind": "weekly", "weekdays": [5, 6],
      "daily_time": "09:00"}, "gym"),
    ("pratidin sakali 9 vajta gym athavan kar",
     {"kind": "daily", "daily_time": "09:00"}, "gym"),
    ("dar divas sakali 9 vajta gym athavan kar",
     {"kind": "daily", "daily_time": "09:00"}, "gym"),
    ("rojchya roj sakali 9 vajta gym athavan kar",
     {"kind": "daily", "daily_time": "09:00"}, "gym"),
    ("pratyek aathvadyat somvari sakali 9 vajta gym "
     "athavan kar",
     {"kind": "weekly", "weekday": 0,
      "daily_time": "09:00"}, "gym"),
    ("dar dusrya aathvadyala somvari sakali 9 vajta gym "
     "athavan kar",
     {"kind": "interval", "interval_seconds": 1209600,
      "daily_time": "09:00", "weekday": 0}, "gym"),
])
def test_recurrence16(text, when, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    for k, v in when.items():
        assert p.slots["when"].get(k) == v, (text, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text,goal", [
    ("every month fifth monday 9 am remind me gym", "gym"),
    ("har mahine ke dusre somvar subah 9 baje gym "
     "remind karo", "gym"),
    ("dar mahinyachya dusrya somvari sakali 9 vajta gym "
     "athavan kar", "gym"),
])
def test_nth_weekday_clarifies16(text, goal):
    p = _parse(text)
    assert p.slots["when"]["kind"] == "ambiguous", p.slots
    assert p.slots["goal"] == goal, (text, p.slots)


# ---------- D. snooze / advance / cancel identity ----
@pytest.mark.parametrize("text,selector,secs", [
    ("prepone gym reminder by 10 minutes", "gym", -600),
    ("prepone gym bag reminder by 10 minutes",
     "gym bag", -600),
    ("gym reminder 10 minute prepone karo", "gym", -600),
    ("gym bag reminder 10 minute prepone karo",
     "gym bag", -600),
    ("gym reminder daha minute adhi kar", "gym", -600),
    ("gym bag reminder daha minute adhi kar",
     "gym bag", -600),
    ("tal do gym reminder 10 minute", "gym", 600),
    ("gym reminder daha minute tal", "gym", 600),
    ("gym bag reminder daha minute tal", "gym bag", 600),
    ("postpone gym bag reminder by 10 minutes",
     "gym bag", 600),
    ("pull forward gym reminder by 10 minutes", "gym",
     -600),
    ("pull forward gym bag reminder by 10 minutes",
     "gym bag", -600),
    ("move up gym reminder by 10 minutes", "gym", -600),
    ("snooze gym reminder by dhai ghanta", "gym", 9000),
    ("snooze gym reminder by paune ghanta", "gym", 2700),
    ("snooze gym reminder by sava ghanta", "gym", 4500),
    ("snooze gym reminder by adich tas", "gym", 9000),
    ("gym reminder adich tas pudhe kar", "gym", 9000),
    ("gym bag reminder adich tas pudhe kar", "gym bag",
     9000),
])
def test_shift_snooze_exact16(text, selector, secs):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent,
                                         p.slots)
    assert p.slots.get("selector") == selector, p.slots
    assert p.slots.get("snooze_seconds") == secs, p.slots


@pytest.mark.parametrize("text,selector", [
    ("gym reminder kadhun tak", "gym"),
    ("gym bag reminder kadhun tak", "gym bag"),
    ("cancel gym reminder kadhun tak", "gym"),
])
def test_cancel_kadhun_tak16(text, selector):
    p = _parse(text)
    assert p.intent == "schedule_cancel", (text, p.intent,
                                           p.slots)
    assert p.slots.get("selector") == selector, p.slots


def test_prepone_preserves_recurrence16(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("every day 9 am remind me gym", session="s")
    say("every day 10 am remind me gym bag", session="s")
    say("prepone gym bag reminder by 10 minutes",
        session="s")
    jobs = {j.goal: j for j in panel.scheduler.list()}
    assert jobs["gym"].kind == "daily"
    assert jobs["gym"].next_run == _at(2026, 12, 26)
    assert jobs["gym bag"].kind == "daily"
    assert jobs["gym bag"].next_run == \
        _at(2026, 12, 26, 9, 50)


def test_tal_preserves_recurrence16(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("every day 9 am remind me gym", session="s")
    say("gym reminder daha minute tal", session="s")
    job = panel.scheduler.list()[0]
    assert job.kind == "daily", job.to_dict()
    assert job.next_run == _at(2026, 12, 26, 9, 10)


# ---------- E. vague clarifies ----------
@pytest.mark.parametrize("text", [
    "remind me sometime later gym",
    "remind me soon gym",
    "thodi der baad gym yaad dilana",
    "thodya velane gym athavan kar",
    "kuch der baad gym yaad dilana",
    "lavkar gym athavan kar",
    "jaldi gym yaad dilana",
])
def test_vague_create_clarifies_clean16(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent,
                                           p.slots)
    assert p.slots["when"]["kind"] == "ambiguous", p.slots
    assert p.slots["goal"] == "gym", (text, p.slots)


@pytest.mark.parametrize("text,selector", [
    ("snooze gym reminder sometime", "gym"),
    ("snooze gym bag reminder by thodi der", "gym bag"),
])
def test_vague_edit_clarifies16(text, selector):
    p = _parse(text)
    assert p.intent == "schedule_edit", (text, p.intent,
                                         p.slots)
    assert p.slots.get("selector") == selector, p.slots
    assert not p.slots.get("snooze_seconds"), p.slots
    assert p.slots.get("when", {}).get("kind") == \
        "ambiguous", p.slots


def test_vague_snooze_panel_untouched16(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    out = say("snooze gym reminder sometime", session="s")
    assert out["status"] != "done", out
    jobs = panel.scheduler.list()
    assert len(jobs) == 1
    assert jobs[0].next_run == _at(2026, 12, 26)


# ---------- F. list scope ----------
@pytest.mark.parametrize("text,slots", [
    ("show missed reminders",
     {"scope": "reminder", "status": "overdue"}),
    ("show late reminders",
     {"scope": "reminder", "status": "overdue"}),
    ("show reminders due today",
     {"scope": "reminder", "day_offset": 0}),
    ("show reminders due tomorrow",
     {"scope": "reminder", "day_offset": 1}),
    ("aaj due aslele reminder dakhva",
     {"scope": "reminder", "day_offset": 0}),
    ("show this evening reminders",
     {"scope": "reminder", "day_offset": 0,
      "day_part": "evening"}),
    ("show evening reminders",
     {"scope": "reminder", "day_part": "evening"}),
    ("show tomorrow dawn reminders",
     {"scope": "reminder", "day_offset": 1,
      "day_part": "morning"}),
    ("show dawn reminders",
     {"scope": "reminder", "day_part": "morning"}),
    ("show parso reminders",
     {"scope": "reminder", "day_offset": 2}),
    ("udya pahateche reminder dakhva",
     {"scope": "reminder", "day_offset": 1,
      "day_part": "morning"}),
    ("aaj sandhyakalche reminder dakhva",
     {"scope": "reminder", "day_offset": 0,
      "day_part": "evening"}),
    ("show overdue alarms",
     {"scope": "alarm", "status": "overdue"}),
])
def test_list_scope16(text, slots):
    p = _parse(text)
    assert p.intent == "schedule_list", (text, p.intent,
                                         p.slots)
    for k, v in slots.items():
        assert p.slots.get(k) == v, (text, p.slots)


def test_list_scope_panel16(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tonight 7 pm gym", session="s")
    say("remind me tomorrow 9 am bill", session="s")
    out = say("show this evening reminders", session="s")
    assert "gym" in out["answer"], out
    assert "bill" not in out["answer"], out
    out = say("show reminders due today", session="s")
    assert "gym" in out["answer"], out
    assert "bill" not in out["answer"], out


# ---------- G. inert hypothetical / dream ----------
@pytest.mark.parametrize("text", [
    "hypothetically remind me tomorrow 9 am gym",
    "in my dream remind me tomorrow 9 am gym",
    "dream me kal gym yaad dilana",
    "sapnat udya sakali 9 vajta gym athavan keli hoti",
    "usne kaha ki kal subah 9 baje gym yaad dilana",
    "tyane sangitla ki udya sakali 9 vajta gym athavan "
    "kar",
    "jar pavus padla tar chhatri athavan kar",
    "yadi barish ho to chhata yaad dilana",
])
def test_inert16(text):
    p = _parse(text)
    assert p.intent not in (
        "schedule_create", "schedule_edit",
        "schedule_cancel", "operator_task"), \
        (text, p.intent, p.slots)


def test_inert_creates_nothing16(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("hypothetically remind me tomorrow 9 am gym",
        session="s")
    say("9 am", session="s")
    assert panel.scheduler.list() == []


# ---------- H. quiet hours vs DND ----------
@pytest.mark.parametrize("text", [
    "ratri disturb karu nako",
    "no reminders at night",
    "ratri reminder pathvu nako",
    "quiet hours band karo",
])
def test_quiet_hours_honest_absence16(text):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == \
        "quiet_hours_unavailable", p.slots


def test_dnd_toggle_distinct16():
    p = _parse("dnd band karo")
    assert p.intent == "operator_task", p.slots
    assert p.slots.get("toggle") == "do_not_disturb"
    assert p.slots.get("enabled") is False


def test_quiet_hours_panel_untouched16(tmp_path):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    say("remind me tomorrow 9 am gym", session="s")
    say("no reminders at night", session="s")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1
    assert jobs[0].next_run == _at(2026, 12, 26)


# ---------- I. compound tails gated ----------
@pytest.mark.parametrize("text", [
    "remind me tomorrow 9 am gym ani mag chrome ughad",
    "kal subah 9 baje gym yaad dilana aur fir chrome "
    "kholo",
    "udya sakali 9 vajta gym athavan kar tyanantar "
    "chrome ughad",
    "remind me tomorrow 9 am gym and also open chrome",
    "remind me tomorrow 9 am gym sobat chrome ughad",
])
def test_compound_tail_gated16(tmp_path, text):
    panel = _panel(tmp_path)
    say = panel.conversation.handle
    out = say(text, session="s")
    assert out["status"] == "confirm", (text, out)
    assert panel.scheduler.list() == [], text
    say("nahi", session="s")
    assert panel.scheduler.list() == [], text


# ---------- J. timezone words ----------
@pytest.mark.parametrize("text,run_at", [
    ("remind me tomorrow 9 am indian time gym",
     _at(2026, 12, 26, 9)),
    ("kal subah 9 baje bharatiya samay gym remind karo",
     _at(2026, 12, 26, 9)),
    ("remind me tomorrow 9 am eastern time gym",
     _at(2026, 12, 26, 19, 30)),
    ("remind me tomorrow 9 am central time gym",
     _at(2026, 12, 26, 20, 30)),
    ("remind me tomorrow 9 am mountain time gym",
     _at(2026, 12, 26, 21, 30)),
    ("remind me tomorrow 9 am pacific time gym",
     _at(2026, 12, 26, 22, 30)),
])
def test_zone_words16(text, run_at):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.slots)
    assert p.slots["when"]["kind"] == "once", p.slots
    assert p.slots["when"]["run_at"] == run_at, p.slots
    assert p.slots["goal"] == "gym", (text, p.slots)


# ---------- K. date words ----------
@pytest.mark.parametrize("text,run_at,goal", [
    ("parso subah 9 baje gym remind karo",
     _at(2026, 12, 27), "gym"),
    ("narso subah 9 baje gym remind karo",
     _at(2026, 12, 28), "gym"),
    ("pudhchya aathavdyat somvari sakali 9 vajta gym "
     "athavan kar", _at(2026, 12, 28), "gym"),
    ("pudhchya mahinyat paach tarkhela sakali 9 vajta "
     "bill athavan kar", _at(2027, 1, 5), "bill"),
    ("agle mahine ki paanch tarikh subah 9 baje bill "
     "remind karo", _at(2027, 1, 5), "bill"),
    ("next month on the fifth 9 am remind me bill",
     _at(2027, 1, 5), "bill"),
    ("pudhchya varshi 15 august la sakali 9 vajta flag "
     "athavan kar", _at(2027, 8, 15), "flag"),
    ("agle saal 15 august subah 9 baje flag remind karo",
     _at(2027, 8, 15), "flag"),
])
def test_date_words16(text, run_at, goal):
    _once(text, run_at, goal)
