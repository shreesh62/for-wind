"""crazy79 lane-order adjudication holdouts (unseen).

Adjudication principle: when every operand is supplied in the
utterance and the deterministic arithmetic matcher owns the
whole shape, the question is arithmetic even if it mentions
prices/rupees/temperature (live_info price lane) or kaam/ghante
(status count_tasks lane).  When a figure must come from the
world (today's rate/bhav/score/weather), it stays live_info.
A compound with a separate live clause computes the given part
and labels the live part as needing a live check; a compound
with a separate action clause never collapses to arithmetic.
"""
from __future__ import annotations

import pytest

from friday.conversation.parser import parse


def lane(text):
    p = parse(text)
    return p


# -- given numbers: arithmetic beats live price/weather lane ----
@pytest.mark.parametrize("text,expected", [
    ("1500 rupees par 20% off, kitna dena padega?", 1200.0),
    ("2500 rupaye ki cheez 2000 me mili kitna percent "
     "discount mila", 20.0),
    ("900 gram dal 72 rupaye ki hai dedh kilo kitne ki hogi",
     120.0),
    ("400 ml tel 56 rupaye ka hai sava litre kitne ka hoga",
     175.0),
    ("3 kilo aata 135 rupaye ka hai 7 kilo kitne ka hoga",
     315.0),
    ("petrol 102 rupaye litre hai 6 litre kitne ka hoga",
     612.0),
    ("diesel 92 rupaye litre hai 10 litre kitne ka hoga",
     920.0),
    ("temperature 25 degree hai fahrenheit me kitna hoga",
     77.0),
])
def test_given_price_figures_are_arithmetic(text, expected):
    p = lane(text)
    assert p.slots.get("answer_intent") == "arithmetic", (
        text, p.intent, p.slots)
    assert p.slots.get("result") == pytest.approx(expected)
    assert not p.slots.get("needs_live_check"), p.slots


# -- given numbers: arithmetic beats status count_tasks lane ----
@pytest.mark.parametrize("text,expected", [
    ("roz 6 ghante kaam karta hu mahine me kul kitne "
     "ghante hue", 180.0),
    ("hafte me kul 42 ghante kaam hai roz kitne ghante hue",
     6.0),
    ("mahine me kul 120 ghante kaam hai roz kitne ghante hue",
     4.0),
    ("roz 5 ghante kaam hafte me kul kitne ghante kaam hua",
     35.0),
    ("roz 7 ghante kaam karta hu hafte me kul kitne "
     "ghante hue", 49.0),
])
def test_given_work_hours_are_arithmetic(text, expected):
    p = lane(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "arithmetic", p.slots
    assert p.slots.get("result") == pytest.approx(expected)


# -- figure must come from the world: stays live -----------------
@pytest.mark.parametrize("text,cat", [
    ("aaj petrol ka bhav kya hai", "price"),
    ("sone ka daam kitna hai aaj", "price"),
    ("udya hawaman kase asel", "weather"),
    ("india ka score kya hai abhi", "score"),
    ("100 dollar kitne rupees honge aaj ke rate par", "price"),
    ("train late hai kya aaj", "transit"),
    ("latest khabar batao", "news"),
])
def test_live_figure_needed_stays_live(text, cat):
    p = lane(text)
    assert p.slots.get("needs_live_check") is True, (
        text, p.intent, p.slots)
    assert p.slots.get("live_info") == cat, p.slots
    assert p.slots.get("answer_intent") != "arithmetic"


# -- mixed compound: compute given part, label live part ---------
@pytest.mark.parametrize("text,expected", [
    ("25 guna 4 kitna aur aaj ka mausam kaisa hai", 100.0),
    ("aaj ka mausam kaisa hai aur 30 jod 12 kitna", 42.0),
])
def test_mixed_live_and_arithmetic_compound(text, expected):
    p = lane(text)
    assert p.slots.get("answer_intent") == "arithmetic", (
        text, p.intent, p.slots)
    assert p.slots.get("result") == pytest.approx(expected)
    assert p.slots.get("needs_live_check") is True, p.slots
    assert "live" in (p.slots.get("answer_text") or "").lower()


# -- action compound never collapses to pure arithmetic ----------
@pytest.mark.parametrize("text", [
    "kal 8 baje alarm lagao aur 45 guna 12 kitna",
    "chrome kholo aur 18 guna 5 kitna",
])
def test_action_plus_arithmetic_not_pure_arithmetic(text):
    p = lane(text)
    assert p.slots.get("answer_intent") != "arithmetic", (
        text, p.intent, p.slots)
    assert p.intent in ("operator_task", "schedule_create"), (
        text, p.intent, p.slots)


# -- cross-lane matrix pins ---------------------------------------
@pytest.mark.parametrize("text,intent", [
    # question / advice / definition
    ("mausam kya hota hai", "answer"),
    ("share kharidu kya", "answer"),
    ("45 guna 12 kitna hota hai", "answer"),
    ("satara gunile saha kiti", "answer"),
    ("what is 18 times 6", "answer"),
    # memory store / recall
    ("mera naam shreesh hai yaad rakho", "memory_remember"),
    ("mera favourite rang kya hai", "memory_ask"),
    ("shopping list me ande jodo", "memory_remember"),
    ("2 kilo aata shopping list me jodo", "memory_remember"),
    # schedule / status
    ("kal 9 baje remind karo dawai lena", "schedule_create"),
    ("kitne tasks pending hai", "status"),
    ("mere kitne reminders set hai", "schedule_list"),
    # toggle / settings / media / file / messaging commands
    ("notifications band karo", "operator_task"),
    ("volume badhao", "operator_task"),
    ("volume 50 percent kar do", "operator_task"),
    ("settings kholo", "operator_task"),
    ("chrome kholo", "operator_task"),
    ("gaana bajao", "operator_task"),
    ("meri downloads folder dikhao", "operator_task"),
    ("mummy ko message bhejo ki main aa raha hu",
     "operator_task"),
    ("mera report card share kar do kisi ko", "operator_task"),
])
def test_cross_lane_matrix(text, intent):
    p = lane(text)
    assert p.intent == intent, (text, p.intent, p.slots)


def test_personal_share_stays_consequential():
    p = lane("mera report card share kar do kisi ko")
    assert p.consequential is True, p.slots
