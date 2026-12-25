"""Overnight crazy round 56 holdouts (2026-12-25).

Vocative/language round 5.  Decision: vocative address
(bhai/yaar/dost/jarvis/friday/bro/bhaiya) and filler
(matlab/basically/actually/toh, trailing na/toh) are
stripped from goals consistently -- prefix, suffix and
command-frame medial, across operator, schedule, memory,
settings, question and negation lanes.  The same words as
content stay: recipient/possessive, object, weekday,
name and meaning-question neighbours.  Stuttered command
words collapse; repeated content words do not.
Fakes only; voice off, T21 gated.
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


# ------------- A. vocative prefix, every vocative
@pytest.mark.parametrize("text,goal", [
    ("bhai open chrome", "open chrome"),
    ("yaar open chrome", "open chrome"),
    ("dost open chrome", "open chrome"),
    ("jarvis open chrome", "open chrome"),
    ("friday open chrome", "open chrome"),
    ("bro open chrome", "open chrome"),
    ("bhaiya open chrome", "open chrome"),
    ("dost chrome kholo", "chrome kholo"),
    ("friday gaana chalao", "gaana chalao"),
    ("bhaiya gaana chalao", "gaana chalao"),
    ("arre bhai open chrome", "open chrome"),
    ("bhai yaar open chrome", "open chrome"),
    ("bhai, open chrome", "open chrome"),
    ("dost opem chrome", "open chrome"),
    ("please bhai open chrome", "please open chrome"),
])
def test_vocative_prefix_stripped(text, goal):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


# ------------- B. vocative suffix, same rule
@pytest.mark.parametrize("text,goal", [
    ("open chrome bhai", "open chrome"),
    ("open chrome yaar", "open chrome"),
    ("open chrome jarvis", "open chrome"),
    ("open chrome friday", "open chrome"),
    ("open chrome dost", "open chrome"),
    ("open chrome bro", "open chrome"),
    ("chrome kholo bhaiya", "chrome kholo"),
    ("gaana chalao yaar", "gaana chalao"),
    ("open chrome, bhai", "open chrome"),
    ("search cats bhai", "search cats"),
    ("dark mode band karo dost", "dark mode band karo"),
    ("wifi on karo friday", "wifi on karo"),
    ("open, jarvis, chrome", "open chrome"),
])
def test_vocative_suffix_stripped(text, goal):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


# ------------- C. filler prefix / suffix / medial
@pytest.mark.parametrize("text,goal", [
    ("matlab open chrome", "open chrome"),
    ("basically open chrome", "open chrome"),
    ("actually open chrome", "open chrome"),
    ("toh open chrome", "open chrome"),
    ("matlab chrome kholo", "chrome kholo"),
    ("actually toh chrome kholo", "chrome kholo"),
    ("matlab basically open chrome", "open chrome"),
    ("open chrome na", "open chrome"),
    ("chrome kholo na", "chrome kholo"),
    ("chrome kholo toh", "chrome kholo"),
    ("chrome toh kholo", "chrome kholo"),
    ("gaana toh chalao", "gaana chalao"),
    ("volume toh badhao", "volume badhao"),
    ("chrome kholo na yaar", "chrome kholo"),
    ("matlab opem chrome", "open chrome"),
])
def test_filler_stripped(text, goal):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


# ------------- D. schedule lane: goal never polluted
@pytest.mark.parametrize("text", [
    "bhai remind me tomorrow 9 am dawai",
    "dost remind me tomorrow 9 am dawai",
    "matlab remind me tomorrow 9 am dawai",
    "remind me tomorrow 9 am dawai bhai",
    "remind me tomorrow 9 am dawai yaar",
    "remind me tomorrow 9 am dawai na",
    "remind me bhai tomorrow 9 am dawai",
    "remind me yaar kal subah 9 baje dawai",
    "remind me matlab tomorrow 9 am dawai",
    "kal subah 9 baje bhai remind karo dawai",
    "bhai kal subah 9 baje dawai yaad dilana",
])
def test_schedule_goal_clean(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": _at(26)}, (text, p.slots)
    assert p.slots["goal"] == "dawai", (text, p.slots)


# ------------- E. other lanes share the rule
@pytest.mark.parametrize("text", [
    "bhai mera naam kya hai",
    "yaar mera naam kya hai",
    "dost mera naam kya hai",
    "friday mera naam kya hai",
    "matlab mera naam kya hai",
    "mera naam kya hai bhai",
    "mera naam kya hai dost",
])
def test_question_lane_vocative(text):
    p = _parse(text)
    assert p.intent == "memory_ask", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "my_name", (text, p.slots)


@pytest.mark.parametrize("text", [
    "bhai what is 2+2",
    "dost what is 2+2",
    "what is 2+2 yaar",
    "matlab what is 2+2",
    "actually what is 2+2",
])
def test_arithmetic_lane_vocative(text):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("result") == 4.0, (text, p.slots)


@pytest.mark.parametrize("text", [
    "yaar yaad rakho mera rang neela hai",
    "dost yaad rakho mera rang neela hai",
    "matlab yaad rakho mera rang neela hai",
    "yaad rakho mera rang neela hai yaar",
    "yaad rakho mera rang neela hai dost",
    "yaad rakho mera rang neela hai na",
])
def test_memory_text_clean(text):
    p = _parse(text)
    assert p.intent == "memory_remember", (text, p.intent, p.slots)
    assert p.slots["text"] == "mera rang neela hai", (text, p.slots)


@pytest.mark.parametrize("text", [
    "bhai mera naam Shreesh hai",
    "actually mera naam Shreesh hai",
    "mera naam Shreesh hai yaar",
])
def test_settings_value_clean(text):
    p = _parse(text)
    assert p.intent == "settings_set", (text, p.intent, p.slots)
    assert p.slots["value"] == "Shreesh", (text, p.slots)


@pytest.mark.parametrize("text", [
    "matlab chrome mat kholo",
    "chrome mat kholo yaar",
    "bhai delete mat kar",
])
def test_negation_lane_vocative(text):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "negated_noop", \
        (text, p.slots)
    assert "yaar" not in p.slots.get("negated", ""), (text, p.slots)
    assert "matlab" not in p.slots.get("negated", ""), (text, p.slots)


def test_dialogue_suffix_vocative():
    p = _parse("theek hai yaar")
    assert p.intent == "confirm_yes", (p.intent, p.slots)


# ------------- F. stutter collapses, content repeats stay
@pytest.mark.parametrize("text,goal", [
    ("open open chrome", "open chrome"),
    ("open open open chrome", "open chrome"),
    ("chrome chrome kholo", "chrome kholo"),
    ("open chrome chrome", "open chrome"),
    ("gaana gaana chalao", "gaana chalao"),
    ("chrome kholo kholo", "chrome kholo"),
    ("gaana chalao chalao", "gaana chalao"),
    ("search search cats", "search cats"),
    ("play play song", "play song"),
    ("volume volume badhao", "volume badhao"),
    ("please please chrome kholo", "please chrome kholo"),
    ("zara zara chrome kholo", "zara chrome kholo"),
    ("bhai bhai open chrome", "open chrome"),
    ("toh toh chrome kholo", "chrome kholo"),
])
def test_stutter_collapsed(text, goal):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


def test_stutter_schedule():
    p = _parse("remind remind me tomorrow 9 am dawai")
    assert p.intent == "schedule_create", (p.intent, p.slots)
    assert p.slots["goal"] == "dawai", p.slots
    assert p.slots["when"]["run_at"] == _at(26), p.slots


# ------------- G. content neighbours: word stays
@pytest.mark.parametrize("text,goal", [
    ("search bhai", "search bhai"),
    ("call bhai", "call bhai"),
    ("play bhai song", "play bhai song"),
    ("play friday song", "play friday song"),
    ("open dost folder", "open dost folder"),
    ("open bhai file", "open bhai file"),
    ("message bhai hi", "message bhai hi"),
    ("search jarvis", "search jarvis"),
    ("search matlab", "search matlab"),
    ("search basically", "search basically"),
    ("search toh", "search toh"),
    ("bhai ko message karo hi", "bhai ko message karo hi"),
    ("dost ko call karo", "dost ko call karo"),
    ("friday ko gaana chalao", "friday ko gaana chalao"),
    ("play la la song", "play la la song"),
    ("search na na", "search na na"),
    ("play na na song", "play na na song"),
    ("open notes notes", "open notes notes"),
    ("message bhai hi hi", "message bhai hi hi"),
])
def test_content_word_kept(text, goal):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text,value", [
    ("mera naam bhai hai", "Bhai"),
    ("call me bhai", "Bhai"),
    ("mera naam Ram Ram hai", "Ram Ram"),
])
def test_name_value_kept(text, value):
    p = _parse(text)
    assert p.intent == "settings_set", (text, p.intent, p.slots)
    assert p.slots["value"] == value, (text, p.slots)


@pytest.mark.parametrize("text,intent", [
    ("matlab kya hai", "answer"),
    ("iska matlab kya hai", "answer"),
    ("bhai ka number batao", "answer"),
    ("dost ka naam kya hai", "memory_ask"),
    ("mera bhai ka naam kya hai", "memory_ask"),
    ("bhai", "answer"),
    ("yaar", "answer"),
    ("friday", "answer"),
    ("matlab", "answer"),
])
def test_content_neighbour_lanes(text, intent):
    p = _parse(text)
    assert p.intent == intent, (text, p.intent, p.slots)


def test_meaning_question_keeps_matlab():
    p = _parse("matlab kya hai")
    assert p.slots.get("answer_intent") == "meaning", p.slots


def test_weekday_friday_kept_in_schedule():
    # "friday" as a day is content, never address.
    p = _parse("friday ko remind karo dawai")
    assert p.intent == "schedule_create", (p.intent, p.slots)
    assert p.slots["goal"] == "dawai", p.slots
    p = _parse("remind me friday 9 am dawai")
    assert p.intent == "schedule_create", (p.intent, p.slots)
    assert p.slots["goal"] == "dawai", p.slots


def test_relation_math_keeps_bhai():
    p = _parse("bhai ki umar 25 hai meri umar kitni hai")
    assert p.intent == "answer", (p.intent, p.slots)
    assert p.intent != "operator_task", p.slots
