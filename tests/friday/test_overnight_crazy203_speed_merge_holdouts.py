"""Crazy203 speed-merge regression holdouts: a nested
alternation group of span alternatives (crazy202 shopping
round6) must not disable the span gate; gates/chains may
skip work, never a verdict; shopping-trigger long pastes
stay linear."""
from __future__ import annotations

import itertools
import re as _re
import statistics
import time


def _median_ms(fn, n=9):
    ts = []
    for _ in range(n):
        t0 = time.process_time()
        fn()
        ts.append((time.process_time() - t0) * 1000)
    return statistics.median(ts)


# ------------------------------------------------- derivation
def test_span_gate_survives_nested_alternation_group():
    from friday.conversation import parser as P
    derived = P._derive_span_gate(P._CONSEQUENTIAL)
    assert derived is not None
    span, nonspan, nonspan_gate = derived
    assert len(span) > 100 and nonspan_gate
    # The crazy202 nested group expanded into entries:
    # wallet top-up / advance / saved-card shapes are
    # span entries with chains, not a derivation refusal.
    assert any(chain for _l, _r, chain in span)
    text = "opem karo " * 1000
    assert P._consequential_search(text) is None
    assert P._CONSEQUENTIAL.search(text) is None


def test_span_gate_factored_prefix_pattern():
    # The AST factors the common \b out of the
    # alternatives; derivation must classify from source.
    from friday.re_gate import derive_span_gate, \
        evaluate_span_gate
    pattern = (r"\b(?:save|remove|delete)\b[^.]*\bcard\b"
               r"|\bcard\b[^.]*\b(?:save|kadha|hatao)\b"
               r"|\bsaved\s+card\b[^.]*"
               r"\b(?:kadha|hatao|remove)\b")
    derived = derive_span_gate(pattern)
    assert derived is not None
    assert evaluate_span_gate(
        derived, "remove blah " * 200)[0] is False
    assert evaluate_span_gate(
        derived, "save blah " * 200 + "card")[0] is True
    assert evaluate_span_gate(
        derived, "saved card remove karo")[0] is True


# ------------------------------------------------- equivalence
_PATTERNS = [
    (r"\b(?:save|remove)\b[^.]*\bcard\b"
     r"|\bcard\b[^.]*\bsave\b", 0),
    (r"\b(?:wallet\s+recharge|top[-\s]?up\b[^.]*\bwallet"
     r"|advance\b[^.]*\bde\b|auto[-\s]?pay)", 0),
    (r"(?:a[^.]*b|c[^.]*d)x", 0),
    (r"(a)[^.]*\1", 0),
    (r"\bcard\w*[^.]*\bsave\b", 0),
    (r"(?:ab|a)[^.]*b", 0),
    (r"\bsaved\s+card\b[^.]*\bremove\b", 0),
    (r"\bbadal\w*\b[^.]*\bkaro\b", 0),
    (r"a.*b", 0),
    (r"a.*b", _re.DOTALL),
    (r"a[^.]+b", 0),
    (r"(?>a|ab)[^.]*c", 0),
    (r"a(?![^.]*b)[^.]*c", 0),
    (r"\bsave\b[^.]*\bcard\b", _re.IGNORECASE),
    (r"(?i)\bsave\b[^.]*\bcard\b|\bwallet\b", 0),
    (r"(?:ऑफर|वॉलेट)[^.]*\blagao\b", _re.IGNORECASE),
    (r"\bcafé\b[^.]*\bkholo\b", _re.IGNORECASE),
    (r"^(?:mera|my)?\s*(.+?)\s+\S+\s+nahi,?\s+(.+?)\s+"
     r"(?:hai|hain|is)\s*$", _re.IGNORECASE),
    (r"\bquantity\b[^.]*\b(?:badhao|\d+)\b", 0),
    (r"foo-*\b[^.]*bar", 0),
    (r"\bcoupons?\b[^.]*\blagao\b", 0),
]

_FRAG = ["save", "remove", "card", "saved card", "wallet",
         "top up", "advance de", "auto pay", "a", "b",
         "ab", "cardsave", "badal karo", "ऑफर lagao",
         "café kholo", "CAFÉ KHOLO", "nahi", "hai",
         "mera number 7 nahi 9 hai", "quantity 5",
         "foo-bar", "coupons lagao", "blah", ".",
         "save. card", "ſave card", "SAVE CARD", "a\nb"]


def _texts():
    texts = list(_FRAG)
    for a, b in itertools.product(_FRAG, repeat=2):
        texts.append(f"{a} {b}")
    long_texts = []
    for text in texts[::101]:
        long_texts.append((text + " ") * 30)
        long_texts.append("blah " * 150 + text)
        long_texts.append("save blah " * 80 + text)
    return texts + long_texts


def test_gated_re_equals_plain_re_span_shapes():
    from friday.re_gate import GatedRe
    gated = GatedRe(_re)
    for pattern, flags in _PATTERNS:
        for text in _texts():
            for name in ("search", "match", "fullmatch"):
                got = getattr(gated, name)(
                    pattern, text, flags)
                want = getattr(_re, name)(
                    pattern, text, flags)
                assert bool(got) == bool(want), (
                    name, pattern, text[:60])
                if want is not None:
                    assert got.group(0) == want.group(0)


def test_quantified_span_group_stays_exact():
    # Span inside a quantified group cannot be chained;
    # derivation must stay conservative, never wrong.
    # Short texts only: the plain regex itself is
    # exponential on long trigger-dense pastes.
    from friday.re_gate import GatedRe
    gated = GatedRe(_re)
    pattern = r"(?:a[^.]*b)+c"
    for text in ("abc", "a b a b c", "a b", "ac", "blah",
                 "a. b c", "a b c " * 3):
        assert bool(gated.search(pattern, text)) == \
            bool(_re.search(pattern, text)), text


def test_consequential_gate_equals_full_pattern():
    from friday.conversation import parser as P
    from friday.re_gate import evaluate_span_gate
    derived = P._derive_span_gate_impl(P._CONSEQUENTIAL)
    assert derived is not None
    frag = ["wallet recharge karo", "card save karo",
            "advance de do", "offer lagao", "karo", "blah",
            "ऑफर लगाओ", "quantity 5", "account band karo",
            "पासवर्ड दिखाओ", "gift card khareedo",
            "top up wallet", "auto pay chalu karo"]
    texts = list(frag)
    for a, b in itertools.product(frag, repeat=2):
        texts.append(f"{a} {b}")
    for text in list(texts[::29]):
        texts.append((text + " ") * 50)
        texts.append("opem karo " * 100 + text)
    for text in texts:
        low = P.normalise(text).lower()
        want = bool(P._CONSEQUENTIAL.search(low))
        verdict, _match = evaluate_span_gate(derived, low)
        if verdict is not None:
            assert verdict == want, text[:80]
        assert bool(P._consequential_search(low)) == want, \
            text[:80]


def test_mandatory_sets_gate_on_every_marker():
    from friday.re_gate import GatedRe
    gated = GatedRe(_re)
    pattern = (r"^(?:mera|my)?\s*(.+?)\s+\S+\s+nahi,?\s+"
               r"(.+?)\s+(?:hai|hain|is)\s*$")
    # nahi present but no hai/hain/is: gate closed, the
    # quadratic match never runs; verdict unchanged.
    text = "sponsored nahi chahiye " * 100
    assert gated.match(
        pattern, text, _re.IGNORECASE) is None
    assert _re.match(pattern, text, _re.IGNORECASE) is None
    good = "mera number 7 nahi 9 hai"
    assert gated.match(
        pattern, good, _re.IGNORECASE).group(2) == "9"


# ------------------------------------------------- semantics
def test_parse_verdicts_neighbours():
    from friday.conversation.parser import parse
    cases = {
        "wallet recharge karo": True,
        "save this card for later": True,
        "remove my saved card": True,
        "advance de do": True,
        "auto pay chalu karo": True,
        "opem karo " * 1000: False,
        "remove blah " * 700: False,
        "sponsored nahi chahiye " * 400: False,
    }
    for text, consequential in cases.items():
        assert parse(text).consequential is consequential, \
            text[:50]
    assert parse(
        "mera lucky number 7 nahi 9 hai").intent == \
        "memory_remember"


# ------------------------------------------------- perf budgets
def test_long_parse_latency_budgets_crazy203():
    from friday.conversation.parser import parse
    parse("open chrome")  # warm lanes/caches/gates
    # The regression shape (crazy201 budget, unchanged).
    assert _median_ms(lambda: parse("opem karo " * 1000)) \
        < 160
    assert _median_ms(lambda: parse(
        "aur tum blah " * 700)) < 160
    assert _median_ms(lambda: parse(
        "करो खोलो " * 700)) < 160
    # Shopping triggers repeated with no counterpart:
    # were 200-980ms before crazy203.
    for text in ("remove blah " * 700,
                 "save blah " * 700,
                 "card blah " * 700,
                 "refund blah " * 700,
                 "wallet blah " * 700,
                 "basket blah " * 700,
                 "gift card blah " * 500,
                 "sponsored nahi chahiye " * 400,
                 "save blah " * 700 + "cardx",
                 "refund blah " * 700 + "bankx"):
        assert _median_ms(
            lambda t=text: parse(t)) < 160, text[:40]
    assert _median_ms(
        lambda: parse("open chrome and play music")) < 10
