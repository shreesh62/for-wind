"""Suite53 fix lane A holdouts (unseen): explicit age target
year governs over the current year in both birth-year
handlers, bare-year weather is a year outlook not a live
figure unless a near marker pins it, and the sensitive
header token set carries no duplicate entries."""
import ast
import datetime
from pathlib import Path

import pytest

_IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
_YEAR = datetime.datetime.now(_IST).year


# -- age: explicit distinct target year governs ----------------

@pytest.mark.parametrize("text,expected", [
    ("mera janam 2011 me hua, 2040 me meri umar kitni hogi",
     29.0),
    ("janam 2008 hai, 2031 me umar kitni hogi", 23.0),
    ("2013 me paida hua tha, 2024 me umar kitni thi", 11.0),
    ("2042 me meri umar kitni hogi agar janam 2016 me "
     "hua tha", 26.0),
    ("birth year 2012 hai, 2035 me age kitni hogi", 23.0),
    ("birth year 2007 hai to 2030 me kitni age hogi", 23.0),
    ("meri age 2010 me born hu to 2033 me kitni hogi",
     23.0),
    # A repeated birth year is itself the target (age 0),
    # never silently replaced by the current year.
    ("janam 2009, 2009 me umar kitni thi", 0.0),
])
def test_age_explicit_target_year_governs(text, expected):
    from friday.conversation.parser import parse
    p = parse(text)
    assert p.intent == "answer", text
    assert p.slots.get("result") == expected, text


@pytest.mark.parametrize("text,born", [
    ("mera janam 2010 me hua meri umar kitni hai approx",
     2010),
    ("birth year 2010 hai age kitni hai", 2010),
])
def test_age_no_target_year_stays_current(text, born):
    from friday.conversation.parser import parse
    p = parse(text)
    assert p.intent == "answer", text
    assert p.slots.get("result") == float(_YEAR - born), text


def test_age_target_before_birth_not_current_year():
    from friday.conversation.parser import parse
    p = parse("janam 2009, 2005 me umar kitni thi")
    # Never the current-year age dressed as the answer.
    assert p.slots.get("result") != float(_YEAR - 2009)


# -- weather: bare year inert, near markers live ---------------

@pytest.mark.parametrize("text", [
    f"{_YEAR} ka mausam kaisa hai",
    f"{_YEAR} me mausam kaisa rahega",
    f"weather kaisa hai {_YEAR} me",
    f"january {_YEAR} ka mausam kaisa hoga",
    f"{_YEAR - 1} ka mausam kaisa tha",
    f"{_YEAR + 1} ka mausam kaisa hoga",
])
def test_bare_year_weather_not_live(text):
    from friday.conversation.live_info import (
        classify_live_info)
    assert classify_live_info(text) is None, text


@pytest.mark.parametrize("text,offset", [
    (f"aaj ka mausam {_YEAR} me kaisa hai", 0),
    (f"kal ka mausam {_YEAR} me kaisa hoga", 1),
    (f"abhi mausam kaisa hai {_YEAR}", 0),
    (f"latest weather {_YEAR} kaisa hai", 0),
    (f"is hafte ka mausam kaisa hai {_YEAR}", 0),
    ("mausam kaisa hai", 0),
    ("aaj ka mausam kaisa hai", 0),
])
def test_near_marker_weather_stays_live(text, offset):
    from friday.conversation.live_info import (
        classify_live_info)
    got = classify_live_info(text)
    assert got is not None, text
    assert got["category"] == "weather", text
    assert got["date_offset_days"] == offset, text


@pytest.mark.parametrize("text,category", [
    # Neighbours: this year's price/news stay live figures.
    (f"{_YEAR} me gold price kya hai", "price"),
    (f"{_YEAR} ki news batao", "news"),
])
def test_bare_current_year_other_categories_live(
        text, category):
    from friday.conversation.live_info import (
        classify_live_info)
    got = classify_live_info(text)
    assert got is not None, text
    assert got["category"] == category, text


# -- web_fetch: no duplicate sensitive tokens ------------------

def test_sensitive_header_tokens_have_no_duplicates():
    src = Path("friday/safety/web_fetch.py").read_text(
        encoding="utf-8")
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Assign) and getattr(
                node.targets[0], "id", "") == \
                "_SENSITIVE_HEADER_TOKENS":
            vals = [e.value for e in node.value.args[0].elts
                    if isinstance(e, ast.Constant)]
            assert len(vals) == len(set(vals)), [
                v for v in set(vals) if vals.count(v) > 1]
            break
    else:
        raise AssertionError("token set not found")


@pytest.mark.parametrize("name", [
    "X-Contact", "X-Flat", "X-Method",
    "X-Emergency-Contact", "X-Home-Flat",
])
def test_deduped_tokens_still_sensitive(name):
    from friday.safety.web_fetch import _is_sensitive_header
    assert _is_sensitive_header(name) is True, name


@pytest.mark.parametrize("name", [
    "X-Request-Id", "X-Client-Version", "User-Agent",
])
def test_benign_headers_still_stay(name):
    from friday.safety.web_fetch import _is_sensitive_header
    assert _is_sensitive_header(name) is False, name
