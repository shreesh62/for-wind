"""Overnight sched53 remind-verb parse holdouts (2026-12-25).

Regression: a day-led utterance ending in the copula "hai"
("kal shaam 5 baje remind karna gym jana hai", Devanagari
equivalent) parsed as memory_remember via the temporal-fact
lane, swallowing the explicit remind verb.  Mechanism: an
explicit reminder/schedule head (remind karna/karo/kar do,
yaad dilana/dilao/dila do, remember karna, alarm/schedule
frames, mat bhoolna) is a request wherever the time sits and
whatever copula the goal content ends in; a bare temporal
statement with no such head stays a stored fact.  Devanagari
रिमाइंड is the same command word as roman "remind".
Fakes only; voice off; T21 gated.
"""
from __future__ import annotations

from datetime import datetime

import pytest

from friday.conversation.parser import parse

NOW = datetime(2026, 12, 20, 10, 0).timestamp()


def _parse(text):
    return parse(text, now=NOW)


def _hour(p):
    return datetime.fromtimestamp(p.slots["when"]["run_at"]).hour


# -- 1. remind verb + daypart time + hai-ending goal ----------
@pytest.mark.parametrize("text,goal,hour", [
    ("kal shaam 5 baje remind karna gym jana hai",
     "gym jana hai", 17),
    ("kal shaam 5 baje remind karo gym jana hai",
     "gym jana hai", 17),
    ("kal shaam 5 baje remind kar do gym jana hai",
     "gym jana hai", 17),
    ("kal shaam 5 baje remind kar dena gym jana hai",
     "gym jana hai", 17),
    ("kal subah 7 baje yaad dilana dawai leni hai",
     "dawai leni hai", 7),
    ("kal subah 7 baje yaad dilao dawai leni hai",
     "dawai leni hai", 7),
    ("kal raat 9 baje yaad dila dena dawai leni hai",
     "dawai leni hai", 21),
    ("kal raat 9 baje yaad dila do dawai leni hai",
     "dawai leni hai", 21),
    ("aaj shaam 5 baje remind karna gym jana hai",
     "gym jana hai", 17),
    ("parso subah 8 baje remind karna meeting hai",
     "meeting hai", 8),
    ("kal dopahar 2 baje yaad dilana khana khana hai",
     "khana khana hai", 14),
    ("tomorrow remind me gym jana hai", "gym jana hai", None),
    ("kal remind karna gym jana hai", "gym jana hai", None),
    ("agle hafte monday subah 9 baje remind karna "
     "meeting hai", "meeting hai", 9),
    ("kal shaam 5 baje remember karna gym jana hai",
     "gym jana hai", 17),
    ("kal shaam 5 baje alarm lagao gym jana hai",
     "gym jana hai", 17),
    ("kal shaam 5 baje schedule karo gym jana hai",
     "gym jana hai", 17),
    ("kal shaam 5 baje mat bhoolna gym jana hai",
     "gym jana hai", 17),
    ("remember karna gym kal shaam 5 baje", "gym", 17),
    ("please kal shaam 5 baje remind kar do gym jana hai",
     "gym jana hai", 17),
])
def test_remind_head_beats_temporal_fact(text, goal, hour):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)
    if hour is not None:
        assert p.slots["when"]["kind"] == "once", p.slots
        assert _hour(p) == hour, (text, p.slots)


# -- 2. verb-final / obligation frames -------------------------
@pytest.mark.parametrize("text,goal", [
    ("kal shaam 5 baje gym remind karna hai", "gym"),
    ("kal shaam 5 baje remind karna hai ki gym jana hai",
     "gym jana hai"),
    ("kal subah 7 baje yaad dilana hai ki dawai leni hai",
     "dawai leni hai"),
    ("mujhe kal shaam 5 baje remind karna hai gym jana hai",
     "gym jana hai"),
    ("remind karna hai kal shaam 5 baje gym jana hai",
     "gym jana hai"),
    ("gym jana hai kal shaam 5 baje remind karna",
     "gym jana hai"),
])
def test_remind_obligation_frame_goal_clean(text, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)
    assert _hour(p) == 17 or _hour(p) == 7, (text, p.slots)


# -- 3. Devanagari ---------------------------------------------
@pytest.mark.parametrize("text,goal_part,hour", [
    ("कल सुबह 7 बजे याद दिलाना दवाई लेनी है", "दवाई", 7),
    ("कल शाम 5 बजे याद दिलाओ जिम जाना है", "जिम", 17),
    ("कल रात 9 बजे रिमाइंड करना दवाई लेनी है", "दवाई", 21),
    ("कल शाम 5 बजे रिमाइंड करो जिम जाना है", "जिम", 17),
    ("कल शाम 5 बजे रिमाइंड कर दो जिम जाना है", "जिम", 17),
    ("आज शाम 5 बजे रिमाइंड करना जिम जाना है", "जिम", 17),
    ("कल शाम पाँच बजे रिमाइंड करना जिम जाना है", "जिम", 17),
    ("कल शाम 5 बजे जिम रिमाइंड करना है", "जिम", 17),
    ("परसों सुबह 8 बजे याद दिलाना मीटिंग है", "मीटिंग", 8),
])
def test_devanagari_remind_head(text, goal_part, hour):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert goal_part in p.slots["goal"], (text, p.slots)
    assert "रिमाइंड" not in p.slots["goal"], (text, p.slots)
    assert "परसों" not in p.slots["goal"], (text, p.slots)
    assert _hour(p) == hour, (text, p.slots)


def test_devanagari_daily_remind():
    p = _parse("रोज़ शाम 6 बजे याद दिलाना वॉक पर जाना है")
    assert p.intent == "schedule_create", (p.intent, p.slots)
    assert p.slots["when"] == {"kind": "daily",
                                "daily_time": "18:00"}, p.slots
    assert "वॉक" in p.slots["goal"], p.slots


# -- 4. neighbours: bare temporal facts stay memory ------------
@pytest.mark.parametrize("text", [
    "kal exam hai",
    "kal shaam 5 baje exam hai",
    "aaj meeting hai",
    "parso trip hai",
    "yaad rakho kal shaam 5 baje exam hai",
    "kal shaam 5 baje exam hai yaad rakho",
    "yaad rakho mera exam Friday hai",
    "mera exam kal hai",
    "kal mera exam hai",
    "tomorrow i have an exam",
    "remember that my exam is friday",
    "remember my exam is friday",
    "परसों मीटिंग है",
])
def test_temporal_fact_without_remind_head_stays_memory(text):
    p = _parse(text)
    assert p.intent == "memory_remember", (text, p.intent, p.slots)


# -- 5. neighbours: bare remind forms unchanged ----------------
@pytest.mark.parametrize("text,goal,hour", [
    ("kal shaam 5 baje remind karna gym", "gym", 17),
    ("kal subah 7 baje remind karna dawai", "dawai", 7),
    ("कल सुबह 7 बजे याद दिलाना दवाई", "दवाई", 7),
    ("roz shaam 6 baje remind karna walk", "walk", None),
])
def test_bare_remind_unchanged(text, goal, hour):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)
    if hour is not None:
        assert _hour(p) == hour, (text, p.slots)
