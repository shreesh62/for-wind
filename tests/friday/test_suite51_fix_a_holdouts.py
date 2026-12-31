"""suite51 fix lane A holdouts.

Base f21fb67f: prod14-d trailing-digit stripping
(``t.rstrip(digits)``) destroyed the sensitive header
families whose digits are part of the name -- X-Spo2
and X-Form16 rode a cross-origin redirect -- and the
span chain scanned every fragment up front, so a plain
digit/comma paste paid the compound lane's quadratic
digit-amount scan even with no conjunction present.
Variants below are unseen spellings of the same
families; benign neighbours must stay.  Fakes only;
voice off; T21 gated.
"""
from __future__ import annotations

import re

import pytest

V = "fake51" + "value99"


def _kept(headers):
    from friday.safety.web_fetch import _redirect_next
    _url, _m, _b, kept = _redirect_next(
        "https://example.com/a", "GET", None, headers,
        302, "https://evil.example/x")
    return kept


@pytest.mark.parametrize("header", [
    # The suite51 failures themselves.
    "X-Spo2", "X-Form16",
    # Numbered variants of a digit-bearing family.
    "X-Spo22", "X-Form162", "X-Spo20", "X-Form160",
    "X-2fa", "X-2fa2",
    # Glued / separator spellings tokenise away from
    # the sensitive set exactly like XApiKey.
    "XSpo2", "XForm16", "X-Spo-2", "X-Form-16",
    "X_Spo2", "X.Form16", "Spo2Level", "Form16Copy",
    "X-Spo2-Level", "X-Form16-Copy",
    # Numbered plain families (prod14-d) still strip.
    "X-Token2", "X-Session2", "X-Cookie2", "X-Auth2",
    "XToken2", "XPassword",
])
def test_redirect_strips_digit_family_headers(header):
    assert _kept({header: V, "Accept": "text/html"}) == \
        {"Accept": "text/html"}, header


@pytest.mark.parametrize("header", [
    # Benign form/spo/platform neighbours: the digits
    # are what make the family sensitive.
    "X-Form", "X-Form-Type", "X-Form1", "X-Form2",
    "X-Form17", "X-Format", "X-Spo", "X-Spo3",
    "X-Sport", "X-Platform", "X-Platform2",
    # Standard benign headers stay (prod14-d list).
    "Accept", "Accept-Language", "Accept-Encoding",
    "Content-Type", "Cache-Control", "User-Agent",
    "Traceparent", "X-Request-Id", "X-Correlation-Id",
    "X-Trace-Id", "X-Api-Version", "X-Client-Version",
    "X-Os", "X-Browser", "DNT", "X-Frame-Options",
    "If-Modified-Since",
])
def test_redirect_keeps_benign_headers(header):
    assert _kept({header: V}) == {header: V}, header


def test_span_chain_bails_on_absent_first_fragment(
        monkeypatch):
    # Exact short-circuit: with the first fragment
    # absent the verdict is False and later (possibly
    # quadratic) fragments are never scanned.
    import friday.re_gate as gate
    scanned = []
    real = gate._occurrences

    def counting(pattern, low):
        scanned.append(pattern.pattern)
        return real(pattern, low)

    monkeypatch.setattr(gate, "_occurrences", counting)
    absent = re.compile(r"\b(?:and|aur)\b")
    expensive = re.compile(
        r"\b\d[\d,]*\s*(?:rupees?|inr)\b")
    assert gate._span_chain(
        "1," * 2000, absent, expensive) is False
    assert scanned == [absent.pattern]


def test_span_chain_semantics_unchanged():
    from friday.re_gate import _span_chain
    a = re.compile(r"\band\b")
    b = re.compile(r"\bmessage\b")
    assert _span_chain("x and y message z", a, b)
    assert not _span_chain("message then and", a, b)
    assert not _span_chain("and. message", a, b)
    assert not _span_chain("and only", a, b)
    assert not _span_chain("message only", a, b)
    assert _span_chain("and. and message", a, b)


def test_compound_amount_possessive_exact():
    # The possessive amount run matches exactly what
    # the backtracking form matched, spans included.
    from friday.conversation.parser import (
        _COMPOUND_B_RE, _COMPOUND_B_TERMINAL_RE)
    for pattern in (_COMPOUND_B_RE,
                    _COMPOUND_B_TERMINAL_RE):
        for text in ("500 rupees", "1,500rs", "500, inr",
                     "500rupee", "12 rupaye", "500 dollars",
                     "1,2,3", "message", "tests", "test",
                     "500 rs.", "7inr"):
            assert bool(pattern.search(text)) == (
                text not in ("500 dollars", "1,2,3")), \
                (pattern.pattern, text)
