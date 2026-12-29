"""Suite37 fix lane B holdouts: secret-scan latency.

The speed28 budget (redact/contains_secret median <4ms on
~5k clean chars, unique suffix defeating the result cache)
failed at 4.08ms under 8-shard load.  The fix is exact
necessary-condition gates only -- a gate may skip work,
never a verdict -- so these holdouts pin the semantics the
new gates must not change, on inputs the gates judge:
spaced/split labels (including tab/newline joins), bare ID
shapes behind their digit/literal gates, card runs behind
the 13-digit gate, encoded blobs, hostname labels, and
long code-word phrases whose tail must not leak.
"""
from __future__ import annotations

import itertools
import statistics
import time

import pytest

from friday.secrets_text import (
    _any_literal, _ascii_digit_count, _bare_gate_open,
    _id_gate_open, contains_secret, contains_sensitive_id,
    redact)

_CLEAN = (
    "the office meeting moved to monday morning and the "
    "report is ready for review by the whole team ")


def _median_ms(fn, n=9):
    ts = []
    for _ in range(n):
        t0 = time.process_time()
        fn()
        ts.append((time.process_time() - t0) * 1000)
    return statistics.median(ts)


# ------------------------------------------------- latency
def test_long_clean_scan_latency_budget_unseen_prose():
    long_clean = _CLEAN * 55
    contains_secret(long_clean)
    counter = itertools.count()
    assert _median_ms(lambda: contains_secret(
        long_clean + str(next(counter)))) < 4
    assert _median_ms(lambda: redact(
        long_clean + str(next(counter)))) < 4


@pytest.mark.parametrize("text", [
    _CLEAN * 55,
    _CLEAN * 55 + "7",
    "kal subah office jana hai aur meeting hai " * 110,
    "word " * 900,
    "the password manager is installed and working " * 80,
    "token count report for the session today " * 90,
    "digits scattered 1 and 2 and 3 in prose here " * 60,
])
def test_long_clean_prose_stays_verbatim(text):
    assert contains_secret(text) is False
    assert redact(text) == text


def test_secret_inside_long_clean_prose_still_masks():
    text = _CLEAN * 30 + "mera password hunter2value hai " \
        + _CLEAN * 30
    assert contains_secret(text) is True
    out = redact(text)
    assert "hunter2value" not in out
    assert "[redacted]" in out


# ------------------------------------------------- gate units
def test_gate_helpers_are_exact():
    assert _ascii_digit_count("a1b22c333") == 6
    assert _ascii_digit_count("no digits") == 0
    assert _any_literal("my password", ("pass", "otp"))
    assert not _any_literal("nothing here", ("pass", "otp"))
    assert not _any_literal("nothing", ())
    # Card gate: 13 digits anywhere opens, fewer closes,
    # non-ASCII (unicode digits possible) fails open.
    assert _bare_gate_open(("<digits13>",), "1" * 13)
    assert not _bare_gate_open(("<digits13>",), "fox 7")
    assert _bare_gate_open(("<digits13>",), "कृपया १")
    # ID gates: four digits for grouped Aadhaar/PAN, the
    # literal 0 for IFSC, colon/hyphen for MAC notation;
    # low=None (non-ASCII) always fails open.
    assert _id_gate_open((("<digits4>",),), "x", "a1234")
    assert not _id_gate_open((("<digits4>",),), "x", "a123")
    assert _id_gate_open((("0",),), "x", "hdfc0")
    assert not _id_gate_open((("0",),), "x", "hdfc1")
    assert _id_gate_open(((":", "-"),), "x", "aa:bb")
    assert not _id_gate_open(((":", "-"),), "x", "aabb")
    assert _id_gate_open((("<digits4>",),), "१२३४", None)


# --------------------------------------- spaced/split labels
@pytest.mark.parametrize("text,value", [
    ("o t p 482910", "482910"),
    ("o\tt\tp 482910", "482910"),
    ("o\nt\np 482910", "482910"),
    ("o.t.p. 482910", "482910"),
    ("p i n 4821", "4821"),
    ("p\ti\tn 4821", "4821"),
    ("c v v 381", "381"),
    ("pass word hunter2value", "hunter2value"),
    ("p a s s w o r d hunter2value", "hunter2value"),
    ("p.a.s.s.w.o.r.d hunter2value", "hunter2value"),
    ("p a s s w o r d: hunter2value", "hunter2value"),
    ("password h u n t e r 2 v a l u e", "h u n t e r"),
    ("password hunt er2fake288 hai", "er2fake288"),
])
def test_spaced_and_split_labels_still_mask(text, value):
    assert contains_secret(text) is True
    assert value not in redact(text)


@pytest.mark.parametrize("text", [
    "pass word game night with friends",
    "o t p wala page kholo",
    "the top pin in the map marks the office",
])
def test_spaced_label_concepts_stay_verbatim(text):
    assert contains_secret(text) is False
    assert redact(text) == text


# --------------------------------------------- hostname labels
def test_hostname_label_is_not_a_value():
    for text in ("https://pin.example.com/login",
                 "otp.example.org",
                 "https://otpa.example.com/"):
        assert contains_secret(text) is False
        assert redact(text) == text
    # A stated value that merely looks like a host masks.
    assert contains_secret("pin: example.com") is True
    assert "example.com" not in redact("pin: example.com")
    assert "hunter.example.com" not in redact(
        "password is hunter.example.com")


# ------------------------------------------------- bare ID/card
@pytest.mark.parametrize("text", [
    "1234 5678 9012",                 # grouped Aadhaar
    "१२३४ ५६७८ ९०१२",                 # unicode digits
    "ABCDE1234F",                     # PAN
    "IFSC HDFC0123456",               # IFSC literal 0
    "AA:BB:CC:DD:EE:FF",              # MAC, no digits at all
    "AA-BB-CC-DD-EE-FF",
    "4111111111111",                  # 13-digit card run
    "card 4111 1111 1111 1111 ok",
])
def test_bare_id_and_card_shapes_still_mask(text):
    assert contains_secret(text) is True
    assert "[redacted]" in redact(text)


@pytest.mark.parametrize("text", [
    "411111111111",                   # 12 digits: below card
    "digits scattered 1 and 2 and 3 and 4 in prose",
    "call me at 5 or 6 or 7 or 8 or 9 or 10 or 11 or 12",
    "the meeting is at 1230 in room 4",
])
def test_digit_prose_below_shapes_stays_verbatim(text):
    assert contains_secret(text) is False
    assert redact(text) == text


def test_sensitive_id_gate_shapes():
    assert contains_sensitive_id("AA:BB:CC:DD:EE:FF")
    assert contains_sensitive_id("HDFC0123456")
    assert contains_sensitive_id("१२३४ ५६७८ ९०१२")
    assert not contains_sensitive_id(_CLEAN * 20)
    assert not contains_sensitive_id(
        "the quick brown fox jumps over the lazy dog 7")


# ------------------------------------------------- encoded blobs
def test_encoded_blobs_judged_decoded():
    # base64 / hex of "password: hunter2value"
    for blob in ("cGFzc3dvcmQ6IGh1bnRlcjJ2YWx1ZQ==",
                 "70617373776f72643a2068756e7465723276616c7565"):
        assert contains_secret(blob) is True
        assert blob not in redact(blob)
    clean = "aGVsbG8gd29ybGQgdGhpcyBpcyBjbGVhbiB0ZXh0"
    assert contains_secret(clean) is False
    assert redact(clean) == clean


# ------------------------------------------- code-word phrases
def test_long_code_word_phrase_tail_does_not_leak():
    phrase = ("alpha bravo charlie delta echo foxtrot golf "
              "hotel india juliet kilo lima mike november")
    out = redact(f"code word is {phrase}")
    for word in phrase.split():
        assert word not in out
    out = redact(f"{phrase} is my code word")
    for word in phrase.split():
        assert word not in out
    # Concept frames state no value.
    assert redact("code word game puzzle discussion") == \
        "code word game puzzle discussion"


# ---------------------------------------------- script frames
def test_script_and_fullwidth_labels_still_mask():
    assert "4821" not in redact("पिन 4821 है")
    assert contains_secret("पिन 4821 है") is True
    assert "hunter2value" not in redact(
        "ｐａｓｓｗｏｒｄ hunter2value")
    assert "hunter2value" not in redact(
        "password%3A hunter2value")
    assert "hunter2value" not in redact(
        "password&#58; hunter2value")
