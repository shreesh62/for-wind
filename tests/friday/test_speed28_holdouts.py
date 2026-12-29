"""Speed28 holdouts: literal/span prefilter gates must be
exact (a gate may skip work, never a verdict), secret
lanes keep detecting through their gates, and long-text
latency stays inside generous VM budgets (medians of
process_time, hermetic)."""
from __future__ import annotations

import itertools
import statistics
import subprocess
import sys
import time


def _median_ms(fn, n=9):
    ts = []
    for _ in range(n):
        t0 = time.process_time()
        fn()
        ts.append((time.process_time() - t0) * 1000)
    return statistics.median(ts)


# ------------------------------------------------- gate soundness
def _hitting_sets(pattern):
    """Per-alternative required-literal sets, re-derived
    from the pattern AST exactly as the gates were."""
    from re import _constants as C
    from re import _parser as sre

    def score(lit):
        return len(lit) + (2 if len(lit) >= 2 and any(
            not c.isalpha() for c in lit) else 0)

    def hitting(seq):
        best, run = None, ""

        def consider(s):
            nonlocal best
            if s and (best is None or min(map(score, s))
                      > min(map(score, best))):
                best = s

        for op, arg in seq:
            if op == C.LITERAL:
                run += chr(arg)
                continue
            if run:
                consider({run})
                run = ""
            if op == C.SUBPATTERN:
                consider(hitting(list(arg[-1])))
            elif op == C.BRANCH:
                sets = [hitting(list(b)) for b in arg[1]]
                if all(sets):
                    consider(set().union(*sets))
            elif op in (C.MAX_REPEAT, C.MIN_REPEAT):
                if arg[0] >= 1:
                    consider(hitting(list(arg[2])))
        if run:
            consider({run})
        return best

    top = list(sre.parse(pattern.pattern, pattern.flags))
    if len(top) == 1 and top[0][0] == C.BRANCH:
        branches = [list(b) for b in top[0][1][1]]
    else:
        branches = [top]
    return [hitting(b) for b in branches]


def test_gate_tuples_cover_every_alternative():
    from friday.conversation import parser as P
    for pattern, gate in (
            (P._CONSEQUENTIAL, P._CONSEQUENTIAL_GATE),
            (P._MEDICAL, P._MEDICAL_GATE),
            (P._HEALTH, P._HEALTH_GATE)):
        gate_set = set(gate)
        for hits in _hitting_sets(pattern):
            # Every alternative must guarantee a literal,
            # and the shipped gate must contain it: a
            # pattern edit that outruns its gate fails here
            # instead of silently skipping a verdict.
            assert hits, pattern.pattern[:60]
            assert {h.lower() for h in hits} <= gate_set


_FRAGMENTS = (
    "open chrome", "bill bhar do", "papa ko call karo",
    "subscription cancel", "camera off kar do", "karo",
    "blah blah", "the quick brown fox", "format", "disk",
    "chest pain hai", "sir dard hai", "bukhar hai",
    "recording start", "history saaf", "rm -rf /",
    "खोलो", "क्रोम", "दर्द", "word,", "please",
    "payment kar do", "account band karo", "unlock phone",
    "saans nahi aa rahi", "headache hai", "gaana bajao",
)


def _sample_texts():
    texts = list(_FRAGMENTS)
    for a, b in itertools.combinations(_FRAGMENTS, 2):
        texts.append(f"{a} {b}")
        texts.append(f"{a}. {b}")
    # Long variants exercise the span gate (>512 chars).
    for frag in _FRAGMENTS:
        texts.append((frag + " ") * 60)
        texts.append("blah " * 200 + frag)
        texts.append(frag + " " + "blah " * 200)
    return texts


def test_gated_searches_equal_direct_search():
    from friday.conversation import parser as P
    for text in _sample_texts():
        low = P.normalise(text).lower()
        assert bool(P._consequential_search(low)) == bool(
            P._CONSEQUENTIAL.search(low)), text[:80]
        assert bool(P._gated_search(
            P._MEDICAL, P._MEDICAL_GATE, low)) == bool(
            P._MEDICAL.search(low)), text[:80]
        assert bool(P._gated_search(
            P._HEALTH, P._HEALTH_GATE, low)) == bool(
            P._HEALTH.search(low)), text[:80]


def test_span_gate_derivation_succeeds_and_is_exact():
    from friday.conversation import parser as P
    derived = P._derive_span_gate(P._CONSEQUENTIAL)
    assert derived is not None
    span, nonspan, nonspan_gate = derived
    assert len(span) > 100 and nonspan_gate
    # Trigger with no counterpart anywhere: the quadratic
    # shape must resolve through the non-span remainder.
    text = "opem karo " * 1000
    assert P._consequential_search(text) is None
    assert P._CONSEQUENTIAL.search(text) is None


def test_parse_verdicts_unchanged_on_samples():
    from friday.conversation.parser import parse
    cases = {
        "open chrome": ("operator_task", False),
        "bill bhar do": (None, True),
        "papa ko call kar do": (None, True),
        "chest pain hai": ("answer", False),
        "sir dard hai": ("answer", False),
        "browser band karo": ("toggle_set", None),
        "mic band kar do meeting me": ("operator_task", None),
        "opem chrome": ("operator_task", False),
        "openchrome": ("operator_task", False),
    }
    for text, (intent, consequential) in cases.items():
        p = parse(text)
        if intent is not None:
            assert p.intent == intent, (text, p.intent)
        if consequential is not None:
            assert p.consequential is consequential, text


def test_arithmetic_long_symbol_gate():
    from friday.conversation import parser as P
    calls = []
    orig = P._arithmetic_impl
    P._arithmetic_impl = lambda t, today=None: \
        calls.append(t) or {"r": 1}
    try:
        # Long URL-ish paste: symbol, no digit, <2 maths
        # words -> never reaches the matcher.
        assert P._arithmetic(
            "open https://example.com/" + "a" * 3000) is None
        assert calls == []
        # Long verbal sum still reaches it; short symbol
        # commands unchanged; long digit sums unchanged.
        assert P._arithmetic(
            "note " * 200 + "five plus five") == {"r": 1}
        assert P._arithmetic("5 + 5") == {"r": 1}
        assert P._arithmetic(
            "note " * 200 + "5 + 5") == {"r": 1}
        assert len(calls) == 3
    finally:
        P._arithmetic_impl = orig


# ------------------------------------------------- secret gates
_SECRET_CASES = [
    ("mera password hunter2value hai", True),
    ("wifi key: sunshine42", True),
    ("house key: brass", False),
    ("otp 482910", True),
    ("pin code 411001 hai", False),
    ("token: abcdef123456", True),
    ("token count report", False),
    ("open chrome and play music", False),
    ("the quick brown fox jumps over the lazy dog", False),
    ("seed phrase is alpha bravo charlie", True),
    ("password manager is installed", False),
    ("my aadhaar is 1234 5678 9012", True),
    ("pan fry recipe", False),
    ("curl -u user:passw0rd https://example.com", True),
    ("cookie: session=abcdef123456", True),
    ("sunshine hai mera password", True),
    ("mehnat hai meri kamyabi ki key", False),
    ("cvv number hai 381", True),
    ("api_key = abcdef123456", True),
    ("xtoken=abcdef123456", True),
    ("Authorization: Bearer abcdef123456", True),
    ("word " * 400, False),
    ("karo " * 400, False),
]


def test_secret_gates_keep_detection():
    from friday.secrets_text import contains_secret, redact
    for text, expected in _SECRET_CASES:
        assert contains_secret(text) is expected, text[:60]
        if expected:
            assert "[redacted" in redact(text), text[:60]
        else:
            assert redact(text) == text, text[:60]


def test_bare_gates_cover_every_pattern():
    from friday import secrets_text as S
    assert len(S._BARE_GATES) == len(S._BARE)


# ------------------------------------------------- import/startup
def test_server_import_skips_secrets_text():
    code = (
        "import sys\n"
        "import friday.api.server\n"
        "print('friday.secrets_text' in sys.modules)\n"
        "from friday.exc_note import exc_note\n"
        "print(exc_note(ValueError('password hunter2value')))\n")
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True,
        text=True, encoding="utf-8", errors="replace",
        timeout=120)
    assert out.returncode == 0, out.stderr[-1000:]
    lines = out.stdout.splitlines()
    assert lines[0] == "False"
    assert "hunter2value" not in lines[1]
    assert "ValueError" in lines[1]


def test_daemon_package_import_is_lazy():
    code = (
        "import sys\n"
        "import friday.daemon.logs\n"
        "print('friday.daemon.core' in sys.modules)\n"
        "from friday.daemon import JarvisDaemon\n"
        "print(JarvisDaemon.__name__)\n")
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True,
        text=True, encoding="utf-8", errors="replace",
        timeout=120)
    assert out.returncode == 0, out.stderr[-1000:]
    assert out.stdout.splitlines() == ["False", "JarvisDaemon"]


# ------------------------------------------------- perf budgets
def test_long_parse_latency_budgets():
    from friday.conversation.parser import parse
    parse("open chrome")  # warm lanes/caches
    fox = "the quick brown fox jumps over the lazy dog " * 110
    karo = "opem karo " * 1000
    comma = "word, " * 800
    # Was ~90ms / ~378ms / ~76ms before speed28 on this VM;
    # budgets keep >2x headroom over measured medians.
    assert _median_ms(lambda: parse(fox)) < 70
    assert _median_ms(lambda: parse(karo)) < 160
    assert _median_ms(lambda: parse(comma)) < 60
    assert _median_ms(
        lambda: parse("open chrome and play music")) < 10


def test_secret_scan_latency_budget():
    from friday.secrets_text import contains_secret, redact
    long_clean = "the quick brown fox jumps over the lazy dog " * 110
    contains_secret(long_clean)
    # Was ~6.9ms before speed28; unique suffix defeats the
    # result cache so this measures the scan itself.
    counter = itertools.count()
    assert _median_ms(lambda: contains_secret(
        long_clean + str(next(counter)))) < 4
    assert _median_ms(lambda: redact(
        long_clean + str(next(counter)))) < 4
