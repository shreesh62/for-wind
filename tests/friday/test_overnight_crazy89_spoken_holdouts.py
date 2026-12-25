"""Crazy89: written-vs-spoken boundary holdouts (voice OFF).

Text-only rendering shapes with fakes; no live voice, no sends.
Spec: written and spoken text must differ. Spoken never carries
markdown/paths/URLs/code/emoji/tables/secrets; numbers, dates,
currency, abbreviations and units are said naturally; long lists
are summarised; long text truncates with an offer; confirmation
prompts keep the exact recipient/amount binding; written keeps
exact details/links; voice stays off unless explicitly enabled.
"""
import re

import pytest

from friday.conversation.answers import (check_answer_quality,
                                         clean_display_text)
from friday.voice.interfaces import resolve_voice, verbalize_for_speech

v = verbalize_for_speech
SYMBOLS = set("#*_`~|\\<>[]{}@$^=€£¥₹±≤≥≠∞π√→←↑↓✓✗•◦▪©®™")


def assert_spoken_clean(out):
    assert not (set(out) & SYMBOLS), out
    assert "http" not in out and "www" not in out
    assert not re.search(r"[\U0001F000-\U0001FAFF☀-➿️⃣]", out), out


# --- currency / numbers -------------------------------------------------
@pytest.mark.parametrize("raw,words", [
    ("Total €4,250 due", ["euros", "4250"]),
    ("It costs £99.50 today", ["pounds", "99", "50"]),
    ("Price ¥12000 only", ["yen", "12000"]),
    ("Send ₹1,50,000 to Priya Sharma. Confirm?",
     ["rupees", "150000", "Priya Sharma", "Confirm"]),
    ("Budget 1,00,00,000 rupees total", ["10000000"]),
    ("Pay INR 2000 or USD 50 or EUR 30",
     ["rupees 2000", "dollars 50", "euros 30"]),
    ("Temp -5 degrees outside", ["minus 5"]),
    ("Change is ±2 percent", ["plus or minus 2 percent"]),
    ("Version 2.5.1 is out", ["2 point 5 point 1"]),
    ("Pi is about 3.14 here", ["3 point 14"]),
    ("Half ½ and quarter ¼ done", ["1 out of 2", "1 out of 4"]),
    ("Limit x>=5 and y!=3 and z<=9",
     ["greater than or equal", "not equal", "less than or equal"]),
    ("Ops 10^6 and 7%3 left", ["to the power", "mod"]),
])
def test_spoken_numbers_currency(raw, words):
    out = v(raw)
    assert_spoken_clean(out)
    for w in words:
        assert w in out, out


# --- dates / times ------------------------------------------------------
@pytest.mark.parametrize("raw,words", [
    ("Due 25/12/2026 soon", ["25 12 2026"]),
    ("Due 2026/12/25 soon", ["25 12 2026"]),
    ("Due 25.12.2026 soon", ["25 12 2026"]),
    ("Due 25-12-2026 soon", ["25 12 2026"]),
    ("Meet 2026-12-25T14:30:00+05:30 ok", ["25 12 2026", "14 30"]),
    ("Call at 2:30pm today", ["2 30 pm"]),
    ("Call at 23:59:58 today", ["23 59 58"]),
    ("तारीख २५/१२/२०२६ आहे", ["25 12 2026"]),
])
def test_spoken_dates_times(raw, words):
    out = v(raw)
    assert "out of" not in out, out
    for w in words:
        assert w in out, out


# --- abbreviations / units ----------------------------------------------
@pytest.mark.parametrize("raw,words", [
    ("Use 5 kg, 500 ml, 2 GB, 10 cm, 3 ft, 2 hrs, 30 mins",
     ["kilograms", "millilitres", "gigabytes", "centimetres",
      "feet", "hours", "minutes"]),
    ("Weight 70kg, water 1.5L, speed 3GHz",
     ["70 kilograms", "litres", "gigahertz"]),
    ("No. 5, Fig. 2, dept. head, govt. office",
     ["number 5", "figure 2", "department", "government"]),
    ("Prof. Rao, etc. and viz. this, Jan. 5",
     ["professor", "et cetera", "namely", "january 5"]),
    ("MG Rd. near Lake Ave., Acme Inc. and Sons Ltd.",
     ["road", "avenue", "incorporated", "limited"]),
])
def test_spoken_abbrev_units(raw, words):
    out = v(raw).lower()
    for w in words:
        assert w in out, out


# --- markdown / tables / lists / emoji / code ---------------------------
def test_spoken_table_not_pipes():
    out = v("| Item | Cost |\n|---|---|\n| Tea | ₹40 |\n| Bus | ₹30 |")
    assert_spoken_clean(out)
    assert "Tea" in out and "40" in out and "Bus" in out


def test_spoken_long_list_summarised():
    items = "\n".join(f"- item{i}" for i in range(12))
    out = v("Things:\n" + items)
    assert_spoken_clean(out)
    assert "item0" in out
    assert "item11" not in out, out          # not enumerated endlessly
    assert re.search(r"\bmore\b", out), out  # summary says so


def test_spoken_short_list_kept():
    out = v("- alpha\n- beta\n- gamma")
    for w in ("alpha", "beta", "gamma"):
        assert w in out


def test_spoken_emoji_and_marks_gone():
    out = v("Done 🎉 family 👨‍👩‍👧 flag 🇮🇳 key 1️⃣ © ® ™ • ok ✓ → next")
    assert_spoken_clean(out)
    assert "Done" in out and "ok" in out


def test_spoken_identifiers_and_errors_plain():
    out = v("Error: FileNotFoundError in snake_case_name and "
            "PascalCaseName at main.py line 42")
    assert "file not found error" in out.lower(), out
    assert "snake case name" in out, out
    assert "pascal case name" in out.lower(), out
    assert "42" in out  # bare filename may be said; paths may not


def test_spoken_secret_never():
    for raw in ("OTP hai 482913, password: hunter2x",
                "api_key=sk-live-abcdef123456 token: abcdef1234567890",
                "Call +91 98765 43210, UPI shreesh@okhdfcbank"):
        out = v(raw)
        for leak in ("482913", "hunter2x", "sk-live", "98765",
                     "okhdfcbank"):
            assert leak not in out, (raw, out)


def test_spoken_confirmation_binding_exact():
    out = v("Confirm: send ₹2,500 to Aarav Mehta?")
    assert "2500" in out and "Aarav Mehta" in out
    assert out.strip().endswith("?")


def test_spoken_long_truncates_with_offer():
    out = v(" ".join(f"Sentence {i} has plain words here."
                     for i in range(60)))
    assert len(out) <= 600
    assert re.search(r"(want|shall).*(rest|more)", out.lower()), out


def test_spoken_differs_from_written():
    written = "**Pay** ₹500 via https://example.com/pay?id=42"
    assert v(written) != written
    assert "example.com" not in v(written)
    # written channel keeps exact details and links
    shown = clean_display_text(written, detail=True)
    assert "https://example.com/pay?id=42" in shown
    assert "₹500" in shown


def test_written_detail_keeps_structure():
    shown = clean_display_text("# Head\n- one\n| A | B |", detail=True)
    assert "# Head" in shown and "| A | B |" in shown


# --- language matching ----------------------------------------------------
def test_language_matching_shapes():
    assert check_answer_quality(
        "Kal sakali paach vajta ye, nakki.", "mr-roman") == []
    assert check_answer_quality(
        "Kal subah paanch baje aana, pakka.", "hinglish") == []
    assert resolve_voice("mr", "", "उद्या सकाळी ये")["family"] == "hi"
    assert resolve_voice("en", "", "hello there")["family"] == "en"
    # Hinglish spoken rendering keeps the user's words, expands money
    out = v("Kal ₹500 bhej do, 5 baje tak")
    assert "Kal" in out and "rupees 500" in out and "baje" in out
    out = v("उद्या सकाळी ₹१,००० पाठव")
    assert "उद्या" in out and "1000" in out


# --- voice stays OFF --------------------------------------------------------
def test_voice_off_by_default_fake():
    from types import SimpleNamespace

    from friday.voice.pipeline import VoicePipeline
    calls = []
    pipe = VoicePipeline(
        SimpleNamespace(toggle_levels={}, language="en"),
        tts=SimpleNamespace(
            synthesize=lambda t: calls.append(t) or b"\x01\x00" * 10),
        play=lambda a: calls.append(a))
    assert pipe.enabled is False
    assert pipe.status()["enabled"] is False
    assert pipe.speak("Hello there friend.") is False
    assert calls == []          # nothing synthesised or played
