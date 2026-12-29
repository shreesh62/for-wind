"""Suite33 fix holdouts (2026-12-29).

Suite33 failed exactly 2: overlay62 encoding (watchdog holdout
subprocess text without explicit encoding) and first-action
safety_gate latency under shard load (102.3ms batch p95 vs 100
budget; isolated 19-27ms).  The latency fix is a general
hot-path speedup in friday/re_gate.py -- bound flag constants,
inlined short-text gate check, identity type checks, subscript
compiled-cache hits -- with identical semantics.  These unseen
holdouts pin that semantics: flags are the real module's,
search/match/fullmatch/sub/findall/split agree with plain re on
short, long, bytes and pre-compiled patterns, and the long-text
gate still proves no-match without changing a verdict.
"""
import re as _re

from friday.re_gate import GatedRe

GATED = GatedRe()


def test_flag_constants_are_the_real_modules():
    for name in ("IGNORECASE", "I", "MULTILINE", "M", "DOTALL",
                 "S", "VERBOSE", "X", "ASCII", "A", "UNICODE",
                 "U"):
        assert getattr(GATED, name) == getattr(_re, name), name
    # Non-flag attributes still delegate unchanged.
    assert GATED.escape("a.b") == _re.escape("a.b")
    assert GATED.compile(r"x+") .pattern == r"x+"


def test_short_text_semantics_match_plain_re():
    cases = [
        (r"delete\s+(\w+)", "delete notes", 0),
        (r"NOTES", "delete notes", _re.IGNORECASE),
        (r"^mom ko", "mom ko message bhejo", 0),
        (r"zebra", "delete notes", 0),
        (r"\d+", "room 42 hai", 0),
    ]
    for pattern, text, flags in cases:
        for meth in ("search", "match", "fullmatch"):
            got = getattr(GATED, meth)(pattern, text, flags)
            want = getattr(_re, meth)(pattern, text, flags)
            assert (got.group(0) if got else None) == \
                (want.group(0) if want else None), (meth, pattern)
    assert GATED.sub(r"\d+", "N", "room 42 hai") == "room N hai"
    assert GATED.findall(r"\w+", "mom ko message") == \
        ["mom", "ko", "message"]
    assert GATED.split(r"\s+", "mom ko  message") == \
        ["mom", "ko", "message"]
    assert GATED.subn(r"o", "0", "mom ko") == ("m0m k0", 2)


def test_bytes_and_compiled_patterns_pass_through():
    assert GATED.search(rb"\d+", b"room 42").group(0) == b"42"
    assert GATED.match(rb"mom", b"mom ko").group(0) == b"mom"
    compiled = _re.compile(r"notes(\d+)")
    assert GATED.search(compiled, "notes7.txt").group(1) == "7"
    assert GATED.fullmatch(compiled, "notes7").group(1) == "7"
    assert GATED.sub(compiled, r"file\1", "notes7") == "file7"


def test_long_text_gate_verdicts_unchanged():
    filler = "lorem ipsum dolor sit amet " * 60  # > _LONG
    # Provably absent literal: gate may skip, verdict is None.
    assert GATED.search(r"zebra crossing", filler) is None
    assert GATED.match(r"zebra", filler) is None
    assert GATED.fullmatch(r"zebra", filler) is None
    # Present literal: real regex runs, real match returned.
    text = filler + "delete notes9.txt please"
    m = GATED.search(r"delete\s+(\w+)", text)
    assert m is not None and m.group(1) == "notes9"
    m2 = GATED.search(r"DELETE\s+(\w+)", text, _re.IGNORECASE)
    assert m2 is not None and m2.group(1) == "notes9"
    assert GATED.match(r"lorem", filler).group(0) == "lorem"
