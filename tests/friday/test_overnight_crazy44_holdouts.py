"""Overnight crazy44: arithmetic/language round 3.

Money (lakh/crore, EMI/interest word shapes, discount+GST,
currency live-rate honesty), dates (age, days between, date
arithmetic Hinglish), units (acre/hectare/guntha, litre/ml,
dozen/pair/score), mixed fractions, percent-of-percent, ratio
simplification/sharing, simple word problems (train/work),
Marathi number words + Devanagari digits/words.  Holdouts
first; mechanisms (grammar/vocabulary/semantic shapes), never
phrase training.  Fakes only; voice off, T21 gated.
"""
from __future__ import annotations

import datetime
import os

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
NOW = datetime.datetime(2026, 12, 25, 10, 0, tzinfo=IST).timestamp()


def _parse(text):
    from friday.conversation.parser import parse
    return parse(text, now=NOW, tz="Asia/Kolkata")


def _arith(text, result):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "arithmetic", \
        (text, p.slots)
    assert p.slots.get("result") == pytest.approx(
        result, abs=1e-3), (text, p.slots)
    return p


# ---- 1. money: lakh/crore, EMI/interest, discount+GST
@pytest.mark.parametrize("text,result", [
    ("75 lakh kitne crore", 0.75),
    ("500 thousand kitne lakh", 5.0),
    ("2.75 crore kitne lakh", 275.0),
    ("40 lakh kitne hazaar", 4000.0),
    ("3 million kitne lakh", 30.0),
    ("aadha lakh plus paune lakh", 125000.0),
    ("sava crore minus dedh lakh", 12350000.0),
    ("saadhe teen lakh plus sava lakh", 475000.0),
    ("paune do lakh minus aadha lakh", 125000.0),
    ("10 lakh mein kitne zero", 6.0),
    ("2 lakh 50 thousand rupees mein kitne zero", 4.0),
    ("5 lakh loan 10 percent interest 5 saal emi kitni",
     10623.52),
    ("emi kitni hogi 3 lakh par 9 percent 3 years", 9539.92),
    ("10 lakh par 1 percent monthly interest kitna", 10000.0),
    ("50000 par 2 percent mahina byaj kitna", 1000.0),
    ("successive discount 20 percent and 10 percent on 1000",
     720.0),
    ("1180 gst samet hai 18 percent gst alag karo base kitna",
     1000.0),
    ("30 thousand salary ka saal bhar kitna", 360000.0),
])
def test_money_shapes(text, result):
    _arith(text, result)


@pytest.mark.parametrize("text", [
    "100 dollars in rupees",
    "convert 50 usd to inr",
    "1 euro kitne rupees",
    "dollar ka rate kya hai",
    "usd to inr rate",
    "100 pound rupees mein",
    "50 dirham kitne rupee",
    "rupees ko dollar mein badlo 8300",
])
def test_currency_needs_live_rate_never_fake(text):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("live_rate_needed") is True, \
        (text, p.slots)
    assert p.slots.get("result") is None, (text, p.slots)
    assert "live" in (p.slots.get("answer_text") or ""), \
        (text, p.slots)


# ---- 2. dates: age, days between, date arithmetic
@pytest.mark.parametrize("text,result", [
    ("age if born on 15 august 2008", 18.0),
    ("meri umar kitni hogi agar janam 3 march 2009 hai", 17.0),
    ("how old is someone born 25 december 2000 on "
     "25 december 2026", 26.0),
    ("janam tithi 10 june 2010 umar batao", 16.0),
    ("born 29 february 2008 age kitni hai", 18.0),
    ("days between 1 january 2026 and 31 january 2026", 30.0),
    ("1 jan 2026 se 1 feb 2026 tak kitne din", 31.0),
    ("days between 25/12/2026 and 25/01/2027", 31.0),
    ("kitne din bache hain 25 december 2026 se "
     "1 january 2027 tak", 7.0),
    ("15 august 1947 se 15 august 2026 kitne saal", 79.0),
    ("2026 mein kitne din hain", 365.0),
    ("2028 mein kitne din hain", 366.0),
])
def test_age_and_days_between(text, result):
    _arith(text, result)


@pytest.mark.parametrize("text,fragment", [
    ("25 december 2026 ke 40 din baad kaunsi date",
     "03 February 2027"),
    ("what date is 90 days after 25 december 2026",
     "25 March 2027"),
    ("3 hafte baad date kya hogi", "15 January 2027"),
    ("6 mahine baad kaunsi date", "25 June 2027"),
    ("aaj se 6 mahine baad date", "25 June 2027"),
    ("2 saal baad kaunsi date hogi", "25 December 2028"),
    ("31 january 2027 ke 1 mahine baad date",
     "28 February 2027"),
])
def test_date_arithmetic(text, fragment):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert fragment in (p.slots.get("answer_text") or ""), \
        (text, p.slots)


# ---- 3. units
@pytest.mark.parametrize("text,result", [
    ("1 hectare kitne acre", 2.4711),
    ("5 acre mein kitne hectare", 2.0234),
    ("1 acre kitne guntha", 40.0),
    ("40 guntha kitne acre", 1.0),
    ("1 guntha kitne square feet", 1089.0),
    ("1 hectare mein kitne square metre", 10000.0),
    ("2 hectare square feet mein", 215278.2083),
    ("1 litre kitne glass 250 ml wale", 4.0),
    ("do litre paani kitne ml", 2000.0),
    ("aadha litre kitna ml", 500.0),
    ("do dozen ande kitne hote hain", 24.0),
    ("teen dozen kitne hote hain", 36.0),
    ("ek dozen kele aur aadha dozen aur kul kitne", 18.0),
    ("4 pair shoes kitne shoes", 8.0),
    ("3 jodi jute kitne jute", 6.0),
    ("6 pair socks kitne socks", 12.0),
    ("ek jodi mein kitne", 2.0),
    ("score kitna hota hai", 20.0),
    ("2 score kitne", 40.0),
    ("3 score years kitne saal", 60.0),
    ("four score and seven", 87.0),
])
def test_unit_shapes(text, result):
    _arith(text, result)


# ---- 4. fractions, percent-of-percent, ratio
@pytest.mark.parametrize("text,result", [
    ("2 and a half plus 1 and a quarter", 3.75),
    ("one and three quarters times 2", 3.5),
    ("5 and one third minus 2 and one sixth", 3.1667),
    ("three quarters of 240", 180.0),
    ("10 percent ka 10 percent", 1.0),
    ("50 percent ka 50 percent kitna", 25.0),
    ("20 percent of 30 percent of 10000", 600.0),
])
def test_fraction_percent_shapes(text, result):
    _arith(text, result)


def test_ratio_three_part_simplify():
    p = _arith("18:24:30 ratio simplify karo", 3.0)
    assert "3:4:5" in (p.slots.get("answer_text") or "")


def test_ratio_share_baanto():
    p = _arith("ratio 2:3 mein 500 baanto", 200.0)
    assert "300" in (p.slots.get("answer_text") or "")


# ---- 5. word problems
@pytest.mark.parametrize("text,result", [
    ("a can do work in 6 days b in 3 days together "
     "kitne din", 2.0),
    ("ram 10 days mein kaam karta hai shyam 15 days mein "
     "dono milkar kitne din", 6.0),
    ("5 workers 10 din mein kaam karein to 10 workers "
     "kitne din", 5.0),
    ("8 aadmi 6 din mein kaam to 4 aadmi kitne din", 12.0),
    ("train 240 km in 3 hours speed kitni", 80.0),
    ("bus 300 km 5 ghante mein speed", 60.0),
])
def test_word_problems(text, result):
    _arith(text, result)


# ---- 6. Marathi words + Devanagari
@pytest.mark.parametrize("text,result", [
    ("panchvis gunile char kitna", 100.0),
    ("bavis vaja akra", 11.0),
    ("sattavis gunile don", 54.0),
    ("ekonhattar adhik ek", 70.0),
    ("१२३ अधिक ७७", 200.0),
    ("४५ गुणिले २", 90.0),
    ("शंभर वजा पंचवीस", 75.0),
    ("पंचवीस गुणिले चार", 100.0),
    ("बारा अधिक अठरा किती", 30.0),
    ("शंभर भागिले चार", 25.0),
    ("५०० चा १० टक्के किती", 50.0),
    ("दोन लाख अधिक पन्नास हजार", 250000.0),
    ("दहा गुणिले दहा किती", 100.0),
])
def test_marathi_devanagari(text, result):
    _arith(text, result)


# ---- neighbours: not arithmetic / not live-rate
@pytest.mark.parametrize("text", [
    "score kya hai match ka",
    "pair of shoes kharido",
    "age kya hai tumhari",
    "hectare mein zameen kharidni hai",
    "ratio samjhao",
    "train late hai kya",
    "100 dollars bhej do",
    "dozen bhar kele le aao",
])
def test_neighbours_not_arithmetic(text):
    p = _parse(text)
    assert p.slots.get("answer_intent") != "arithmetic" \
        and not p.slots.get("live_rate_needed"), \
        (text, p.intent, p.slots)


def test_reminder_date_not_age():
    p = _parse("remind me 15 august 2027 ko subah 9 baje rent")
    assert p.intent == "schedule_create", (p.intent, p.slots)
