"""suite55 fix holdouts.

Base dfae4a37: prod18-d's marker word-boundary rule
left a digit-bearing sensitive family at the core
head unstripped when an ordinary word followed the
digits (Spo2Level/Form16Copy rode a cross-origin
redirect), and its token additions duplicated 30
existing sensitive tokens.  Variants below are
unseen spellings; benign neighbours must stay.
Fakes only; voice off; T21 gated.
"""
from __future__ import annotations

import pytest

V = "fake55" + "value99"


def _kept(headers):
    from friday.safety.web_fetch import _redirect_next
    _url, _m, _b, kept = _redirect_next(
        "https://example.com/a", "GET", None, headers,
        302, "https://evil.example/x")
    return kept


@pytest.mark.parametrize("header", [
    # Digit family at the core head, ordinary word
    # glued after the digits.
    "Spo2Reading", "XSpo2Reading", "Spo2LevelValue",
    "Form16Document", "XForm16Document",
    "Form16Copy2", "2faBackup", "X2faRecovery",
    # Separator spellings already token-judged.
    "X-Spo2-Reading", "X-Form16-Document",
])
def test_digit_family_head_word_tail_stripped(header):
    assert _kept({header: V, "Accept": "text/html"}) == \
        {"Accept": "text/html"}, header


@pytest.mark.parametrize("header", [
    # The digits are what make the family sensitive;
    # neighbouring numbers/words stay.
    "X-Form17Copy", "X-Spo3Level", "X-Format",
    "X-Platform", "X-Platform-Copy", "X-Transform",
    "Accept", "Content-Type", "X-Request-Id",
])
def test_digit_family_benign_neighbours_stay(header):
    assert _kept({header: V}) == {header: V}, header
