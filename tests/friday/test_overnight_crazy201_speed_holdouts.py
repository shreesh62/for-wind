"""Crazy201 speed/lightweight holdouts: the literal gate
may skip work, never a verdict; span chains answer exactly
what the span regexes answered; long repeated-word pastes
stay inside the speed28 budgets with headroom."""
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


# ------------------------------------------------- gate soundness
_GATE_PATTERNS = [
    (r"\b(?:karo|kholo|chalao)\b", 0),
    (r"\bopen\s+chrome\b", _re.IGNORECASE),
    (r"(?i)\bopen\s+chrome\b", 0),
    (r"\b(?:file|notes)\.(?:txt|md)\b", _re.IGNORECASE),
    (r"a(?i:b)c", 0),
    (r"\b(?:sakte|sakta)\b", _re.IGNORECASE),
    (r"\b\d+\s*(?:rupees?|rs\.?)\b", 0),
    (r"(?:usne|unhone)\s+(?:bola|kaha)\b", 0),
    (r"\b(?:mat|nahi|nahin)\b|मत", 0),
    (r"^(?:fakt|sirf|only)\s+.+?\b(?:karo|kholo)\b", 0),
    (r"\b\w+\s+(?:nako|nakos)\s*$", _re.IGNORECASE),
    (r"[0-9]+", 0),            # no guaranteed literal
    (r"(?:abc)?", 0),          # optional everything
    (r"\bcafé\b", _re.IGNORECASE),  # non-ASCII alpha, icase
]

_GATE_TEXTS = [
    "open chrome", "OPEN CHROME", "opem karo " * 200,
    "the quick brown fox " * 100, "notes.txt kholo",
    "NOTES.TXT", "aBc", "abc", "ſakte hai", "SAKTE",
    "500 rs. bhar do", "usne bola chrome kholo",
    "मत करो", "sirf chrome kholo", "delete karu nako",
    "café kholo", "CAFÉ", "word, " * 300,
    "karo kaha " * 200, "İ" * 600, "ſ" * 600,
    "Karo " * 200, "sakte " * 200,
]


def test_gated_re_equals_plain_re():
    from friday.re_gate import GatedRe
    gated = GatedRe(_re)
    for pattern, flags in _GATE_PATTERNS:
        for text in _GATE_TEXTS:
            for name in ("search", "match", "fullmatch"):
                got = getattr(gated, name)(pattern, text, flags)
                want = getattr(_re, name)(pattern, text, flags)
                assert bool(got) == bool(want), (
                    name, pattern, flags, text[:40])
                if want is not None:
                    assert got.group(0) == want.group(0)


def test_gate_derivation_refuses_inexact():
    from friday.re_gate import derive_literal_gate
    assert derive_literal_gate(r"[0-9]+") is None
    assert derive_literal_gate(r"(?:abc)?") is None
    assert derive_literal_gate(
        r"\bcafé\b", _re.IGNORECASE) is None
    assert derive_literal_gate(r"\bopen chrome\b")
    # Filename shape gates on its extensions (checked
    # against the lowered text under IGNORECASE).
    gate = derive_literal_gate(
        r"\b([\w][\w ._-]*\.(?:py|js|ts))\b", _re.IGNORECASE)
    assert gate and set(gate) == {"py", "js", "ts"}


def test_gate_literals_present_on_match():
    from friday.re_gate import derive_literal_gate
    for pattern, flags in _GATE_PATTERNS:
        gate = derive_literal_gate(pattern, flags)
        if gate is None:
            continue
        for text in _GATE_TEXTS:
            # İ/ı/ſ in the text bypass the lowered check by
            # design (gate opens); literal presence in the
            # lowered text is not claimed there.
            if any(c in text for c in "İıſ"):
                continue
            if _re.search(pattern, text, flags):
                hay = text.lower() if flags & _re.IGNORECASE \
                    or "(?i" in pattern else text
                assert any(lit.lower() in hay for lit in gate), (
                    pattern, text[:40], gate)


# ------------------------------------------------- span chains
_FRAG = ["karo", "kholo", "band karo", "kaha tha", "kaha",
         "tha", "aur", "tum", "and", "blah", ".", "'karo'",
         "mhanali", "said", "hota", "to", "message",
         "500 rs.", "push", "phir", "kya tum",
         "khol sakte", "chalao", "run", "pay"]


def _chain_texts():
    texts = list(_FRAG)
    for a, b in itertools.product(_FRAG, repeat=2):
        texts.append(f"{a} {b}")
    texts += ["karo. kaha tha", "karo kaha. tha",
              "'karo' mhanali", "'karo' blah. said",
              "aur. tum karo", "aur tum. karo",
              "and. message", "tum. khol sakte"]
    return texts


def test_span_chains_equal_span_regexes():
    from friday.conversation import parser as P
    imp = P._IMP123
    checks = [
        (lambda t: _re.search(
            r"\b(?:aur|ani|and)\b[^.]*\b(?:tum|tu|you)\b"
            r"[^.]*\b" + imp + r"\b", t),
         lambda t: P._span_chain(
             t, P._AUR123_RE, P._TUM123_RE, P._IMP123_RE)),
        (lambda t: _re.search(
            r"\b" + imp + r"\b[^.]*\b(?:kaha|bola|sangitla)"
            r"\s+tha\b", t),
         lambda t: P._span_chain(
             t, P._IMP123_RE, P._KAHA_THA123_RE)),
        (lambda t: _re.search(
            r"[\"'][^\"']*\b" + imp + r"\b[^\"']*[\"'][^.]*"
            r"\b(?:mhanali|mhanala|bola|kaha|said|sangitla)\b",
            t),
         lambda t: P._quoted_then(
             t, P._IMP123_RE, P._REPORT_VERB123_RE)),
        (lambda t: _re.search(
            r"\b(?:aur|and|ani|phir|then)\b[^.]*"
            r"\b(?:tum|tu|you)\b[^.]*"
            r"\b(?:chalao|run|bhejo|send|pay|delete)\b", t),
         lambda t: P._span_chain(
             t, P._AUR_PHIR_RE, P._TUM123_RE,
             P._TERMINAL_IMP_RE)),
        (lambda t: _re.search(
            r"\b(?:and|aur|then|phir|also|ani|mag)\b[^.]*"
            r"(?:\b(?:message|send|bhejo|bhej|delete|email|"
            r"forward|upload|post|pay|call|hatao|mitao|push|"
            r"commit|transfer|tests?)\b"
            r"|\b\d[\d,]*\s*(?:rupees?|rupaye|rs\.?|inr)\b)",
            t),
         lambda t: P._span_chain(
             t, P._COMPOUND_A_RE, P._COMPOUND_B_RE)),
        (lambda t: _re.search(
            r"\b(kya tum|tum|aap)\b.*\b(khol|check|bhej|send|"
            r"open|band|chalu|dikha|chala|baja|laga|suna|rok|"
            r"badha|ghata)\w*\s+(sakte|sakta|sakti|sakoge)\b",
            t),
         lambda t: P._span_chain(
             t, P._POLITE_A_RE, P._POLITE_B_RE,
             dot_free=False)),
    ]
    for orig, new in checks:
        for text in _chain_texts():
            assert bool(orig(text)) == new(text), text


# ------------------------------------------------- semantics
def test_parse_verdicts_unchanged_neighbours():
    from friday.conversation.parser import parse
    cases = {
        "open chrome and play music": "operator_task",
        "usne bola chrome kholo": "answer",
        "usne bola chrome kholo aur tum notepad kholo":
            "operator_task",
        "chrome kholo kaha tha usne": "answer",
        "'chrome kholo' aai mhanali": "answer",
        "agar chrome khula hota to gaana bajta": "answer",
        "shayad gaana chalao": "answer",
        "kya tum chrome khol sakte ho": "operator_task",
        "opem karo " * 1000: "operator_task",
        "aur tum blah " * 700: "operator_task",
        "the quick brown fox jumps over the lazy dog " * 110:
            "operator_task",
    }
    for text, intent in cases.items():
        assert parse(text).intent == intent, text[:50]


def test_split_negation_marker_lanes():
    from friday.planner._constraints import (
        positive_text, prohibited_text)
    # Marker-free segments stay positive, join semantics kept.
    assert positive_text("word, word, word") == \
        "word word word"
    assert positive_text("open chrome, play music") == \
        "open chrome play music"
    # Each marker lane still prohibits its clause.
    assert "email" not in positive_text(
        "open chrome, do not email anyone")
    assert "email" in prohibited_text(
        "open chrome, do not email anyone")
    assert "download" not in positive_text(
        "download mat karna, sirf dekho")
    assert "ads" not in positive_text("skip the ads, play song")
    assert positive_text("bina internet ke batao") != ""
    assert "internet" not in positive_text(
        "bina internet ke batao")
    assert "delete" not in positive_text(
        "notes.txt delete karu nako")
    assert "forbidden" not in positive_text(
        "sending email is forbidden, open chrome")


def test_normalize_ascii_identity_and_cf_strip():
    import unicodedata
    from friday.planner._constraints import _normalize
    ascii_text = "".join(chr(i) for i in range(128))
    assert _normalize(ascii_text) == ascii_text
    assert unicodedata.normalize("NFKC", ascii_text) == \
        ascii_text
    assert _normalize("a\u200bb") == "ab"
    assert _normalize("ｅｍaｉｌ") == "email"


# ------------------------------------------------- perf budgets
def test_long_parse_latency_budgets_crazy201():
    from friday.conversation.parser import parse
    parse("open chrome")  # warm lanes/caches/gates
    # speed28 budgets, unchanged: karo was ~236ms before
    # crazy201 (budget 160), fox ~54 (70), comma ~47 (60).
    assert _median_ms(lambda: parse(
        "the quick brown fox jumps over the lazy dog "
        * 110)) < 70
    assert _median_ms(lambda: parse("opem karo " * 1000)) < 160
    assert _median_ms(lambda: parse("word, " * 800)) < 60
    # Trigger-present span shapes that were quadratic:
    # aur/tum with no imperative was ~10.7s, karo+kaha with
    # no tha and quoted imperative with no reporting verb
    # rescanned from every trigger occurrence.
    assert _median_ms(lambda: parse(
        "aur tum blah " * 700)) < 160
    assert _median_ms(lambda: parse(
        "karo kaha " * 800)) < 160
    assert _median_ms(lambda: parse(
        "'karo' blah " * 700)) < 160
    assert _median_ms(lambda: parse(
        "agar " + "hota " * 1500)) < 160
    assert _median_ms(
        lambda: parse("open chrome and play music")) < 10


def test_long_plan_latency_budgets_crazy201():
    from friday.planner.operator_planner import OperatorPlanner
    planner = OperatorPlanner()
    planner.plan("open chrome")
    # Was ~46-48ms per long goal before crazy201.
    for text in ("the quick brown fox jumps over the lazy "
                 "dog " * 110,
                 "opem karo " * 1000,
                 "word, " * 800):
        assert _median_ms(
            lambda t=text: planner.plan(t)) < 60
    assert _median_ms(
        lambda: planner.plan("open chrome and play music")) < 10
