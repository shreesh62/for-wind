"""Overnight crazy round 23 holdouts (2026-12-25).

Fresh unseen phrasing families: Devanagari script commands
mixed with roman names, Marathi-roman neighbours vs Hindi,
typos/transpositions in command verbs (fuzzy verb tolerance
without false positives on names), ALL-CAPS / shouting /
extra punctuation / emoji / no-space compounds, indirect
requests vs ability questions, multi-step then/phir/uske
baad sequences and if-then-else conditionals, and Hinglish
number words (fractions included) mixed with digits.
Mechanisms, not phrases.  Fakes only; voice off, T21 gated.
"""
from __future__ import annotations

import datetime
import os

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
NOW = datetime.datetime(2026, 12, 25, 10, 0, tzinfo=IST).timestamp()


def _parse(text, **kw):
    from friday.conversation.parser import parse
    kw.setdefault("now", NOW)
    kw.setdefault("tz", "Asia/Kolkata")
    return parse(text, **kw)


def _at(day, hour=9, month=12, year=2026):
    return datetime.datetime(
        year, month, day, hour, 0, tzinfo=IST).timestamp()


# ------------- A. Devanagari script commands
@pytest.mark.parametrize("text,goal", [
    ("Chrome खोलो", "Chrome kholo"),
    ("क्रोम खोलो", "chrome kholo"),
    ("खोलो Chrome", "kholo Chrome"),
    ("Chrome खोल दो", "Chrome kholo"),
    ("Chrome खोलिए", "Chrome kholo"),
    ("नोटपैड खोलो", "notepad kholo"),
    ("टैब बंद करो", "tab band karo"),
    ("ब्राउज़र खोलो", "browser kholo"),
    ("Spotify पर गाना चलाओ", "Spotify par gaana chalao"),
    ("गाना बंद करो", "gaana band karo"),
    ("आवाज़ बढ़ाओ", "awaaz badhao"),
])
def test_devanagari_command_canonical_goal(text, goal):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text,run_at,goal", [
    ("पाँच मिनट बाद याद दिलाओ दवाई", NOW + 300, "दवाई"),
    ("मुझे पाँच मिनट बाद याद दिलाओ दवाई", NOW + 300, "दवाई"),
    ("दस मिनट बाद Chrome खोलो", NOW + 600, "Chrome kholo"),
    ("कल सुबह 9 बजे याद दिलाना दवाई", _at(26), "दवाई"),
    ("कल सुबह नौ बजे दवाई याद दिलाओ", _at(26), "दवाई"),
    ("मला उद्या सकाळी ९ वाजता आठवण करून दे दवाई",
     _at(26), "दवाई"),
])
def test_devanagari_schedule_exact(text, run_at, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": run_at}, (text, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


# ------------- B. Marathi roman neighbours
@pytest.mark.parametrize("text,goal", [
    ("awaj vadhav", "awaaz badhao"),
    ("awaj badhav", "awaaz badhao"),
    ("awaj motha kar", "awaaz tez karo"),
    ("awaj lahan kar", "awaaz kam karo"),
    ("gaana thambva", "gaana thambav"),
    ("gaana chalav", "gaana chalao"),
    ("gaana lavun de", "gaana lagao"),
    ("chrome kholun de", "chrome kholo"),
    ("gaana aikav", "gaana sunao"),
    ("chrome ughad", "chrome kholo"),
    ("gaana lav", "gaana lagao"),
])
def test_marathi_roman_canonical_goal(text, goal):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text,run_at", [
    ("paach minitaani aathvan kar dawai", NOW + 300),
    ("dahaa minitaani aathvan kar dawai", NOW + 600),
    ("5 minitaani aathvan kar dawai", NOW + 300),
    ("ardha tasani aathvan kar dawai", NOW + 1800),
    ("don tasani aathvan kar dawai", NOW + 7200),
    ("udya sakali 9 vajta aathvan kar dawai", _at(26)),
])
def test_marathi_roman_schedule_exact(text, run_at):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": run_at}, (text, p.slots)
    assert p.slots["goal"] == "dawai", (text, p.slots)


# ------------- C. typos in command verbs
@pytest.mark.parametrize("text,goal", [
    ("opem chrome", "open chrome"),
    ("opne chrome", "open chrome"),
    ("clsoe tab", "close tab"),
    ("cloes tab", "close tab"),
    ("clos chrome", "close chrome"),
    ("plaay song", "play song"),
    ("seach cats", "search cats"),
    ("serach cats", "search cats"),
    ("googel cats", "google cats"),
    ("volme badhao", "volume badhao"),
    ("zara opem chrome", "zara open chrome"),
    # Crazy56 decision: vocative address is stripped from
    # goals consistently, typo verb or not.
    ("bhai opem chrome", "open chrome"),
    ("can you opem chrome", "can you open chrome"),
    ("chrome opem karo", "chrome open karo"),
    ("tab clsoe karo", "tab close karo"),
])
def test_typo_verb_canonical_goal(text, goal):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


def test_typo_remind_is_schedule():
    p = _parse("remidn me tomorrow 9 am dawai")
    assert p.intent == "schedule_create", (p.intent, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": _at(26)}, p.slots
    assert p.slots["goal"] == "dawai", p.slots


@pytest.mark.parametrize("text,goal", [
    # A typo-shaped name in object position is a name,
    # never rewritten into a verb.
    ("play opem song", "play opem song"),
    ("search opem", "search opem"),
    ("open opem", "open opem"),
])
def test_typo_shape_name_untouched(text, goal):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


def test_typo_shape_name_in_schedule_goal_untouched():
    p = _parse("remind me opem tomorrow 9 am")
    assert p.intent == "schedule_create", (p.intent, p.slots)
    assert p.slots["goal"] == "opem", p.slots


def test_typo_shape_declared_name_untouched():
    p = _parse("mera naam opem hai")
    assert p.intent == "settings_set", (p.intent, p.slots)
    assert p.slots["value"] == "Opem", p.slots


# ------------- D. caps / punctuation / emoji / no-space
@pytest.mark.parametrize("text", [
    "OPEN CHROME",
    "OPEN CHROME NOW!!!",
    "Open Chrome!!!",
    "open chrome 😀",
    "🔥 open chrome 🔥",
    "chrome 🔥 kholo",
    "CHROME KHOLO",
    "GaAnA ChAlAo",
])
def test_shouting_emoji_still_operator(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert "!" not in p.slots["goal"], (text, p.slots)


@pytest.mark.parametrize("text,goal", [
    ("openchrome", "open chrome"),
    ("closechrome", "close chrome"),
    ("openchrome please", "open chrome please"),
    ("pleaseopen chrome", "please open chrome"),
    ("gaanachalao", "gaana chalao"),
    ("chromekholo", "chrome kholo"),
    ("chrome-kholo", "chrome kholo"),
    ("open-chrome", "open chrome"),
    ("chrome,kholo", "chrome kholo"),
    ("open_chrome", "open chrome"),
])
def test_no_space_compound_split(text, goal):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


def test_no_space_bandkaro_normalises():
    from friday.conversation.parser import normalise
    assert normalise("bandkaro chrome") == "band karo chrome"


def test_no_space_remindme_is_schedule():
    p = _parse("remindme tomorrow 9 am dawai")
    assert p.intent == "schedule_create", (p.intent, p.slots)
    assert p.slots["goal"] == "dawai", p.slots
    assert p.slots["when"]["run_at"] == _at(26), p.slots


@pytest.mark.parametrize("text,goal", [
    # Ordinary words / names that merely contain a verb
    # shape are never split.
    ("closet kholo", "closet kholo"),
    ("playback band karo", "playback band karo"),
    ("my-file kholo", "my-file kholo"),
    ("hello-world search karo", "hello-world search karo"),
    ("open notes.txt", "open notes.txt"),
])
def test_compound_neighbours_unsplit(text, goal):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text", [
    "open chrome?",
    "open chrome??",
    "chrome kholo?",
    "chrome kholo??",
    "gaana chalao!!",
])
def test_imperative_punctuation_still_acts(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert not p.slots["goal"].endswith(("!", "?")), (text, p.slots)


def test_schedule_shouting_punctuation_goal_clean():
    p = _parse("remind me tomorrow 9 am dawai!!!")
    assert p.intent == "schedule_create", (p.intent, p.slots)
    assert p.slots["goal"] == "dawai", p.slots
    p = _parse("REMIND ME TOMORROW 9 AM DAWAI")
    assert p.intent == "schedule_create", (p.intent, p.slots)
    assert p.slots["goal"].lower() == "dawai", p.slots
    assert p.slots["when"]["run_at"] == _at(26), p.slots


@pytest.mark.parametrize("text", [
    "kya chrome khula hai??",
    "what is 2+2??",
])
def test_question_punctuation_neighbours_stay_answer(text):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)


# ------------- E. indirect requests vs ability questions
@pytest.mark.parametrize("text", [
    "can you open chrome",
    "can you open chrome?",
    "could you please open chrome",
    "could you open chrome please",
    "will you open chrome",
    "would you open chrome",
    "zara chrome khol do",
    "bhai chrome khol de",
    "yaar chrome khol de",
    "kya tum gaana chala sakte ho",
    "gaana chala sakte ho kya",
    "tum gaana chala sakte ho",
    "chrome kholna",
    "zara chrome kholna",
    "gaana rokna",
    "gaana chala dijiye",
    "chrome kholiye",
])
def test_indirect_request_acts(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "can you remind me tomorrow 9 am dawai",
    "could you please remind me tomorrow 9 am dawai",
    "zara remind kar do kal subah 9 baje dawai",
    "bhai remind kar de kal subah 9 baje dawai",
])
def test_indirect_schedule_goal_clean(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": _at(26)}, (text, p.slots)
    assert p.slots["goal"] == "dawai", (text, p.slots)


@pytest.mark.parametrize("text,intent", [
    ("can you speak hindi", "answer"),
    ("can you speak marathi", "answer"),
    ("kya tum hindi bol sakte ho", "answer"),
    ("kya tum marathi bol sakte ho", "answer"),
    ("what can you do", "answer"),
    ("tum kya kar sakte ho", "answer"),
    ("can chrome open pdf", "answer"),
    ("does chrome open pdf", "answer"),
])
def test_ability_question_stays_answer(text, intent):
    p = _parse(text)
    assert p.intent == intent, (text, p.intent, p.slots)


# ------------- F. multi-step sequences and conditionals
@pytest.mark.parametrize("text,first,second", [
    ("open chrome then play song", "open chrome", "play song"),
    ("chrome kholo phir gaana chalao", "chrome kholo",
     "gaana chalao"),
    ("chrome kholo uske baad gaana chalao", "chrome kholo",
     "gaana chalao"),
    ("pehle chrome kholo phir gaana chalao", "chrome kholo",
     "gaana chalao"),
    ("first open chrome then play song", "open chrome",
     "play song"),
    ("open chrome, then play song, then close tab",
     "open chrome", "close tab"),
    ("chrome kholo uske baad band karo phir kholo",
     "chrome kholo", "band karo"),
])
def test_sequence_operator_order_preserved(text, first, second):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    goal = p.slots["goal"].lower()
    assert goal.index(first) < goal.index(second), (text, p.slots)


@pytest.mark.parametrize("clauses", [
    ("open chrome", "remind me tomorrow 9 am dawai"),
    ("chrome kholo", "remind me kal subah 9 baje dawai"),
])
def test_sequence_schedule_clauses_parse_independently(clauses):
    # The engine's multi lane decomposes a sequence joining
    # an immediate step and a schedule step; each clause
    # must parse cleanly on its own (operator + schedule
    # with a clean goal) for that split to work, and the
    # whole must not collapse to a toggle flip.
    first, second = (_parse(c) for c in clauses)
    assert first.intent == "operator_task", first.slots
    assert second.intent == "schedule_create", second.slots
    assert second.slots["goal"] == "dawai", second.slots
    whole = _parse(" then ".join(clauses))
    assert whole.intent != "toggle_set", whole.slots


@pytest.mark.parametrize("text", [
    "if chrome is open then play song else open chrome",
    "if chrome is open, play song",
    "if song is playing then pause it else play it",
    "agar chrome khula hai to gaana chalao warna chrome kholo",
    "agar chrome band hai to kholo warna gaana chalao",
])
def test_conditional_action_is_operator(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert not p.slots.get("read_only"), (text, p.slots)


@pytest.mark.parametrize("text,intent", [
    ("if chrome is open", "toggle_status"),
    ("agar chrome khula hai to kya hoga", "answer"),
    # Future-event conditionals have no deterministic
    # now-action (crazy168): inert answer, never queued.
    ("jab chrome khul jaye tab gaana chalao", "answer"),
    ("when chrome opens play song", "answer"),
    ("when song ends close tab", "answer"),
    ("when is the meeting", "memory_ask"),
    ("phir se gaana chalao", "operator_task"),
])
def test_conditional_neighbours_keep_lanes(text, intent):
    p = _parse(text)
    assert p.intent == intent, (text, p.intent, p.slots)


# ------------- G. Hinglish number words and fractions
@pytest.mark.parametrize("text,secs", [
    ("remind me ek minute baad dawai", 60),
    ("remind me do minute baad dawai", 120),
    ("remind me teen minute baad dawai", 180),
    ("remind me paanch minute baad dawai", 300),
    ("remind me 5 minute baad dawai", 300),
    ("remind me paanch min baad dawai", 300),
    ("remind me in paanch minutes dawai", 300),
    ("remind me five minutes baad dawai", 300),
    ("remind me aadha ghanta baad dawai", 1800),
    ("remind me dedh ghante baad dawai", 5400),
    ("remind me dhai ghante baad dawai", 9000),
    ("remind me dhai minute baad dawai", 150),
    ("remind me sadhe teen ghante baad dawai", 12600),
    ("remind me sadhe chaar ghante baad dawai", 16200),
    ("remind me paune do ghante baad dawai", 6300),
    ("remind me paune teen ghante baad dawai", 9900),
    ("remind me sava do ghante baad dawai", 8100),
    ("remind me sava teen ghante baad dawai", 11700),
    ("remind me paune ghante baad dawai", 2700),
    ("remind me sava ghanta baad dawai", 4500),
    ("paanch minute baad chrome kholo", 300),
])
def test_number_word_duration_exact(text, secs):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": NOW + secs}, (text, p.slots)
    assert p.slots["goal"] in ("dawai", "chrome kholo"), \
        (text, p.slots)


@pytest.mark.parametrize("text,hour,minute", [
    # Fraction clock neighbours: the same words before
    # baje are a wall time, never a duration.
    ("remind me kal paune do baje dawai", 1, 45),
    ("remind me kal sava do baje dawai", 2, 15),
    ("remind me kal dhai baje dawai", 2, 30),
    ("remind me kal sadhe teen baje dawai", 3, 30),
])
def test_fraction_clock_neighbours(text, hour, minute):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    when = p.slots["when"]
    assert when["kind"] == "ambiguous", (text, p.slots)
    assert (when["hour"], when["minute"]) == (hour, minute), \
        (text, p.slots)
    assert p.slots["goal"] == "dawai", (text, p.slots)
