"""fix95: deterministic arithmetic mechanism (unseen EN/Hinglish/
Hindi/Marathi). Base defects: a squared/root second operand was
silently dropped by the parser regex chain ("square root of 144
plus 3 squared" answered 15, not 21); Hindi/Marathi number words
and operators, Devanagari digits, hyphenated word numbers and
half/aadha/nimma forms fell to clarify/model; calculator goals in
Hinglish did not plan."""
from __future__ import annotations

import pytest

from friday.brain.planner import GoalPlanner
from friday.conversation.parser import parse
from friday.human.arithmetic import verbal_arithmetic


@pytest.mark.parametrize("text,expected", [
    # Second operand is itself squared/cubed/rooted: never dropped.
    ("Square root of 144 plus 3 squared", 21.0),
    ("What is 5 squared plus 2 cubed?", 33.0),
    ("9 squared minus 1 squared", 80.0),
    ("144 ka vargmul plus 3 ka varg", 21.0),
    ("What is twenty-five times four?", 100.0),
    ("forty-two plus eight", 50.0),
    # Hindi number words + operators.
    ("Sattrah guna chhah kitna hota hai?", 102.0),
    ("Baarah jod paanch", 17.0),
    ("Bees ghata aath", 12.0),
    ("Pachchees guna chaar", 100.0),
    ("Ek sau pachchees jod pachchees", 150.0),
    # Marathi number words + operators.
    ("Satara gunile saha kiti?", 102.0),
    ("Pachvis gunile chaar", 100.0),
    ("Baara adhik paach", 17.0),
    ("Veess vaja aath", 12.0),
    ("Nav bhagile teen", 3.0),
    ("Daha gunile daha", 100.0),
    # Devanagari digits + operator words.
    ("२५ गुणिले ४", 100.0),
    ("१२ अधिक ५", 17.0),
    ("१७ गुणिले ६ किती?", 102.0),
    # Half forms in three languages.
    ("What is half of 73?", 36.5),
    ("73 ka aadha kitna?", 36.5),
    ("73 cha nimma kiti?", 36.5),
    ("Saha cha nimma kiti?", 3.0),
    # Percent-of in Hindi/Marathi word order.
    ("240 ka 15 percent kitna?", 36.0),
    ("240 cha 15 takke kiti?", 36.0),
    ("800 var 25 takke sut, kiti dyave lagtil?", 600.0),
    ("500 rupayanvar 10 takke sut, antim kimmat kiti?", 450.0),
])
def test_parser_arithmetic_unseen(text, expected):
    p = parse(text)
    assert p.slots.get("answer_intent") == "arithmetic", (
        text, p.intent, p.slots)
    assert p.slots.get("result") == pytest.approx(expected), (
        text, p.slots)


@pytest.mark.parametrize("text,expected", [
    ("sattrah guna chhah", "102"),
    ("satara gunile saha", "102"),
    ("twenty-five times four", "100"),
    ("half of 73", "36.5"),
    ("73 ka aadha", "36.5"),
    ("73 cha nimma", "36.5"),
    ("144 ka vargmul plus 3 ka varg", "21"),
    ("240 cha 15 takke", "36"),
    ("२५ गुणिले ४", "100"),
])
def test_verbal_arithmetic_unseen(text, expected):
    converted = verbal_arithmetic(text)
    assert converted is not None, text
    assert converted[1] == expected, converted


@pytest.mark.parametrize("text", [
    "guna chhah", "satara gunile", "half of", "73 cha",
    "square root of minus 9 plus 1",
])
def test_verbal_arithmetic_still_refuses(text):
    assert verbal_arithmetic(text) is None, text


def test_discount_and_units_not_hijacked_by_verbal():
    # Legacy semantic shapes keep their meaning.
    p = parse("800 rupees par 25% off, kitna dena padega?")
    assert p.slots.get("result") == pytest.approx(600.0), p.slots
    p = parse("How many minutes in 2.5 hours?")
    assert p.slots.get("result") == pytest.approx(150.0), p.slots
    p = parse("Convert 5 km to miles")
    assert p.slots.get("result") == pytest.approx(3.10686, abs=1e-4)


@pytest.mark.parametrize("text,expected", [
    ("Calculator kholo aur 45 guna 12 karo", "540"),
    ("Calculator ughda ani 45 gunile 12 kara", "540"),
    ("Open Calculator and work out satara gunile saha", "102"),
])
def test_calculator_goal_multilingual(text, expected):
    plan = GoalPlanner().heuristic_plan(text)
    assert plan is not None and plan.steps, text
    assert any(s.action == "key" and s.expect == expected
               for s in plan.steps), plan.steps
