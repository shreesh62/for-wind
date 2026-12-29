"""Overnight crazy126 speed/lightweight round-3 holdouts.

Exact equivalence first: each optimisation is pinned against
a reference implementation of the original behaviour on
adversarial corpora (unicode, huge, corrupt, boundary), plus
operation-shape pins where they are stable.  No wall-clock
asserts except order-of-magnitude medians on the paths that
were quadratic (seconds -> milliseconds), which cannot flake
under sibling load at these margins.
"""
from __future__ import annotations

import base64
import os
import random
import re
import statistics
import time
import unicodedata
from collections import Counter
from difflib import SequenceMatcher

import pytest


def _median_ms(fn, n=5):
    ts = []
    for _ in range(n):
        # Pure-CPU lanes: thread_time, so shard load /
        # preemption is not charged to the parse (suite19).
        t0 = time.thread_time()
        fn()
        ts.append((time.thread_time() - t0) * 1000)
    return statistics.median(ts)


# ----------------------------------------------------- dialogs
def _ref_missing_path(text):
    raw = str(text or "")[:20000]
    match = re.search(
        r"\\\\[^\"'<>|\r\n]+?\.[A-Za-z0-9]{1,8}"
        r"(?=$|[\s\"'.,;:)\]])", raw)
    if match:
        return match.group(0).rstrip(".,;:)")
    match = re.search(
        r"[A-Za-z]:\\[^\"'<>|\r\n]+?\.[A-Za-z0-9]{1,8}"
        r"(?=$|[\s\"'.,;:)\]])", raw)
    if match:
        return match.group(0).rstrip(".,;:)")
    match = re.search(r"[A-Za-z]:\\[^\s\"'<>|]+", raw)
    if match:
        return match.group(0).rstrip(".,;:)")
    match = re.search(
        r"(?<![\w.])/[\w.\-/ ]+?\.[A-Za-z0-9]{1,8}"
        r"(?=$|[\s\"'.,;:)\]])", raw)
    if match:
        return match.group(0).strip().rstrip(".,;:)")
    match = re.search(r"['\"]([^'\"]+\.[A-Za-z0-9]{1,8})['\"]",
                      raw)
    if match:
        return match.group(1)
    match = re.search(
        r"(?<![\w.\-])([\w][\w.\- ]*?\.[A-Za-z0-9]{1,8})"
        r"(?=$|[\s\"'.,;:)\]])", raw)
    return match.group(1).strip() if match else ""


_MISSING_CASES = [
    "Cannot find C:\\Users\\Shreesh\\My Documents\\note.txt please",
    "missing \\\\server\\share\\file.pdf.",
    "see /home/user/docs/report.docx now",
    "open 'archive.tar.gz' please",
    'say "hello.world" ok',
    "note-abc123.txt missing",
    "C:\\.txt", "\\\\.txt", "/.txt", "'.txt'", "a.txt",
    "a.123456789", "a.12345678 ", "file.txt.", "file.txt,",
    "x /a/b c.txt y", "word! file.txt", "C:\\Users\\x\\file",
    "no path here at all", "...", "a.b.c.d", "'a.b'c.d",
    '"unclosed.txt', "\\\\a\\b.txt and C:\\c.txt",
    "pre C:\\dir with space\\f.txt post",
    "tab\tfile.txt", "new\nline.txt", "under_score-1.txt",
    "कृपया file.txt खोलो", "file.टेक्स्ट",
    "a" * 100 + ".txt", "/a" * 50 + ".txt",
    "x " * 100 + "! file.txt", "", None, 42,
    "word " * 500 + "! file.txt",
    "lorem ipsum " * 100,
]


def test_missing_path_matches_regex_reference():
    from friday.human.dialogs import missing_path_in
    for case in _MISSING_CASES:
        assert missing_path_in(case) == _ref_missing_path(case), \
            repr(case)


def test_missing_path_fuzz_matches_reference():
    from friday.human.dialogs import missing_path_in
    rng = random.Random(126)
    alphabet = list("abcXYZ019 ._-/\\:'\"<>|()[];,!\t\n") + [
        "txt", "file", "C:", "\\\\", ".txt", "क"]
    for _ in range(3000):
        case = "".join(rng.choice(alphabet)
                       for _ in range(rng.randrange(0, 60)))
        assert missing_path_in(case) == _ref_missing_path(case), \
            repr(case)


def test_missing_path_long_dotless_is_not_quadratic():
    from friday.human.dialogs import missing_path_in
    text = ("lorem ipsum dolor sit amet " * 800)[:20000]
    assert missing_path_in(text) == ""
    # Was ~350ms (quadratic lazy expansion); linear sweep
    # is sub-millisecond.  50ms median cannot flake.
    assert _median_ms(lambda: missing_path_in(text)) < 50


def _ref_fold(text):
    from friday.human.dialogs import _CONFUSABLES
    cleaned = "".join(
        c for c in unicodedata.normalize("NFKC", text)
        if unicodedata.category(c) != "Cf")
    return cleaned.translate(_CONFUSABLES)


@pytest.mark.parametrize("text", [
    "Close", "  Buy  Now ", "Ｃｌｏｓｅ", "Cl\u043ese",
    "zero\u200bwidth", "कृपया", "", "OK (Esc)", "a" * 5000,
])
def test_fold_text_matches_reference(text):
    from friday.human.dialogs import _fold_text
    assert _fold_text(text) == _ref_fold(text)


def test_dialog_duplicate_buttons_still_ambiguous():
    from friday.human.dialogs import (
        DialogSnapshot, classify_dialog, safe_dismiss_button)
    assert safe_dismiss_button(["Close", "Close"]) == ""
    assert safe_dismiss_button(["Close", "Cancel"]) == "close"
    assert safe_dismiss_button(
        ["Button %d" % i for i in range(127)] + ["Dismiss"]
    ) == "dismiss"
    snap = DialogSnapshot(
        title="Notice", texts=["lorem ipsum " * 150] * 64,
        buttons=["Close", "Cancel", "OK", "Buy now"])
    decision = classify_dialog(snap, goal="open chrome")
    assert decision.kind == "promo_upsell"
    # Was ~410ms at max inventory; now ~20ms.
    assert _median_ms(
        lambda: classify_dialog(snap, goal="open chrome"),
        n=3) < 150


# ----------------------------------------------------- secrets
_ID_CASES = [
    ("my upi is shreesh@okhdfcbank ok", True),
    ("pan ABCDE1234F here", True),
    ("aadhaar 1234 5678 9012", True),
    ("passport A1234567", True),
    ("account number 123456789012", True),
    ("iban DE89 3704 0044 0532 0130 00", True),
    ("ssn 123-45-6789", True),
    ("voter epic ABC1234567", True),
    ("dl MH12 20110012345", True),
    ("ifsc HDFC0001234", True),
    ("paſſport A1234567", True),   # long-s folds to s
    ("pan fry recipe", False),
    ("account settings page", False),
    ("upi accepted here", False),
    ("hello world this is fine", False),
    ("0123456789abcdef" * 625, False),
    ("1234567890" * 1000, False),
]


def test_id_gates_preserve_verdicts_and_redaction():
    from friday.secrets_text import (
        contains_sensitive_id, redact)
    for text, expected in _ID_CASES:
        assert contains_sensitive_id(text) is expected, text
        if expected:
            assert "[redacted]" in redact(text), text


def test_secret_scan_long_hex_not_quadratic():
    from friday.secrets_text import contains_secret, redact
    text = "0123456789abcdef" * 625
    assert contains_secret(text) is False
    assert redact(text) == text
    # Was ~230ms (UPI-handle shape rescanning a word run
    # with no "@"); gated scan is single-digit ms.
    assert _median_ms(lambda: contains_secret(text)) < 60


def test_blob_decode_still_catches_encoded_secret():
    from friday.secrets_text import contains_secret, redact
    blob = base64.b64encode(
        b"password is hunter2secret").decode()
    assert contains_secret(blob) is True
    assert blob not in redact(blob)
    # Same blob twice + glued segment form: memoised
    # verdicts must not lose a span.
    text = f"backup-{blob}.txt and {blob} again"
    assert contains_secret(text) is True
    assert blob not in redact(text)
    # Innocent long blob stays innocent.
    innocent = base64.b64encode(b"hello world " * 40).decode()
    assert contains_secret(innocent) is False
    assert _median_ms(
        lambda: contains_secret("QUJD" * 2500)) < 60


# ------------------------------------------------------ parser
_SEG_VERBS = (
    r"(?:kar\s+do|khol\s+do|bhej\s+do|band\s+karo|"
    r"chalu\s+karo|delete\s+karo|search\s+karo|"
    r"play\s+karo|le\s+lo|karo|kholo|bhejo|chalao|"
    r"bajao|lagao|likho|hatao|rakho|badhao|ghatao|"
    r"lo|kheecho|banao|dikhao|sunao)")


def _ref_verb_segments(clean):
    if not re.search(r"\b" + _SEG_VERBS, clean, re.IGNORECASE):
        return []
    return re.findall(
        r"[^,;]+?\b" + _SEG_VERBS + r"(?:\s+mat)?\b",
        clean, flags=re.IGNORECASE)


def test_verb_segments_matches_findall_reference():
    from friday.conversation.parser import _verb_segments
    cases = [
        "paint kholo notepad mat kholo calculator kholo",
        "kholo kholo", "band karo", "chrome kholo mat",
        "a lo b lo c lo", "kar do kar do", "KHOLO Chrome KHOLO",
        "xkholo chrome kholo", "chrome kholodo",
        "hello, chrome kholo; paint kholo", "chrome kholo,",
        ";chrome kholo", "le lo le lo",
        "search karo play mat karo",
        "chrome kholo matx paint kholo",
        "chrome kholo mat paint kholo", "",
    ]
    rng = random.Random(126)
    words = ["chrome", "kholo", "karo", "mat", "paint", "lo",
             "lorem", "band", "kar", "do", "search", "play",
             "hello", ",", ";", "xkholo", "KHOLO", "le",
             "bhejo", "notepad"]
    for _ in range(3000):
        cases.append(" ".join(
            rng.choice(words)
            for _ in range(rng.randrange(0, 14))))
    for case in cases:
        assert _verb_segments(case) == \
            _ref_verb_segments(case), repr(case)


def test_parse_long_paste_not_quadratic():
    from friday.conversation.parser import parse
    text = "lorem ipsum " * 500
    assert parse(text).intent == "operator_task"
    # Was ~1.4s (verb-segmentation findall); now tens of ms.
    assert _median_ms(lambda: parse(text), n=3) < 400
    assert parse("open chrome").intent == "operator_task"
    assert parse(
        "paint kholo notepad mat kholo calculator kholo"
    ).intent == "operator_task"


@pytest.mark.parametrize("text", [
    "kal meeting rakho 5 baje",
    "meeting cancel karo",
    "what's on my calendar",
    "am i free tomorrow",
    "invite rahul to the meeting",
    "all day event dalo kal",
    "standup skip karo",
    "मीटिंग रखो कल",
    "call rakho kal shaam ko",
])
def test_calendar_gate_keeps_lane(text):
    from friday.conversation.parser import parse
    result = parse(text)
    assert result.intent in (
        "schedule_create", "operator_task", "answer"), text


@pytest.mark.parametrize("text,category", [
    ("aaj ka mausam kaisa hai", "weather"),
    ("weather tomorrow", "weather"),
    ("how hot is it today", "weather"),
    ("live score kya hai", "score"),
    ("match ka result kya raha", "score"),
    ("news batao", "news"),
    ("headlines batao", "news"),
    ("traffic jam hai kya", "traffic"),
    ("train kab aayegi", "transit"),
    ("pnr status", "transit"),
    ("bus kab aayegi", "transit"),
    ("share price kya hai", "price"),
    ("gold rate today", "price"),
    ("petrol price today", "price"),
    ("मौसम आज कैसा है", "weather"),
    ("ट्रेन कधी आहे", "transit"),
])
def test_live_info_gate_keeps_categories(text, category):
    from friday.conversation.live_info import classify_live_info
    result = classify_live_info(text)
    assert result is not None and \
        result["category"] == category, text
    assert classify_live_info("lorem ipsum " * 100) is None


# -------------------------------------------------- perception
def test_fuzzy_ratio_prune_is_exact():
    from friday.human.perception import _fuzzy_ratio
    rng = random.Random(126)
    alphabet = "abcdefg hij"
    for _ in range(2000):
        q = "".join(rng.choice(alphabet)
                    for _ in range(rng.randrange(1, 20)))
        label = "".join(rng.choice(alphabet)
                        for _ in range(rng.randrange(0, 30)))
        threshold = rng.choice([0.4, 0.6, 0.6 - 1e-9])
        matcher = SequenceMatcher(None, q, "")
        got = _fuzzy_ratio(
            matcher, Counter(q), len(q), label, threshold)
        exact = SequenceMatcher(None, q, label).ratio()
        if got is None:
            assert exact < threshold, (q, label, exact)
        else:
            assert got == exact, (q, label)


def _obs(rows):
    from friday.human.perception import Element, Observation
    return Observation(surface="fake", title="T", elements=[
        Element(ref=f"e{i}", role="button", name=name, text=text,
                bounds=(0, i * 10, 10, 10), enabled=True,
                attrs=attrs)
        for i, (name, text, attrs) in enumerate(rows)])


def test_candidates_fuzzy_sponsored_identity_unchanged():
    obs = _obs([
        ("Send message", "", {}),
        ("Send", "", {}),
        ("Sponsored Send", "", {}),
        ("Send all", "", {}),
        ("Resend", "", {}),
        ("Other thing", "", {}),
        ("Sendd", "", {}),
    ])
    got = obs.candidates("send", limit=10)
    assert [c["label"] for c in got][0] == "Send"
    assert "Send all" in [c["label"] for c in got]
    # Fuzzy-only query over a big snapshot still resolves
    # the near neighbour and prunes the rest.
    big = _obs([(f"Button number {i} xyz", "", {})
                for i in range(999)]
               + [("Send mesage", "", {})])
    got = big.candidates("send message", limit=5)
    assert got and got[0]["label"] == "Send mesage"
    assert _median_ms(
        lambda: big.candidates("send message", limit=5),
        n=3) < 60


def test_find_fuzzy_tie_and_top_unchanged():
    obs = _obs([("Send mesage", "", {}),
                ("Send mesage", "", {}),
                ("Other", "", {})])
    with pytest.raises(LookupError) as exc:
        obs.find("send message", fuzzy=True)
    assert "matches 3 elements equally" in str(exc.value)
    obs = _obs([("Send mesage", "", {}), ("Other", "", {})])
    found = obs.find("send message", fuzzy=True)
    assert found is not None and found.label == "Send mesage"
    obs = _obs([(f"Button {i}", "", {}) for i in range(500)])
    assert obs.find("send message", fuzzy=True) is None


def test_sponsored_token_search_matches_tokeniser():
    from friday.human.perception import (
        _SPONSORED_TOKENS, _WORD_TOKEN_RE, _sponsored_normed)
    cases = ["sponsored", "ad", "ads", "xad", "ad1", "1ad",
             "ad_hoc", "प्रायोजित", "विज्ञापन है", "promoted!",
             "sponsored-content", "a d", "button sponsored x"]
    rng = random.Random(7)
    alphabet = list("adsporedvtiemn_19 -") + [
        "प्रायोजित", "विज्ञापन", "क", "́", "ः", "é"]
    for _ in range(3000):
        cases.append("".join(
            rng.choice(alphabet)
            for _ in range(rng.randrange(0, 25))))
    for case in cases:
        expected = bool(
            set(_WORD_TOKEN_RE.findall(case))
            & _SPONSORED_TOKENS)
        assert _sponsored_normed(case) is expected, repr(case)


# -------------------------------------------------------- files
def test_recent_files_tied_mtimes_exact_order(tmp_path):
    from friday.human.file_ops import recent_files
    home = tmp_path / "home"
    home.mkdir()
    names = []
    for d in range(5):
        folder = home / f"dir{d}"
        folder.mkdir()
        for f in range(20):
            path = folder / f"file_{f:02d}.txt"
            path.write_text("x", encoding="utf-8")
            # Three mtime buckets: heavy ties at the limit
            # boundary exercise the selection path.
            stamp = 1_700_000_000 + (f % 3) * 100
            os.utime(path, ns=(stamp * 10**9, stamp * 10**9))
            names.append(path)
    got = recent_files(str(home), home=str(home), limit=20)
    assert len(got["files"]) == 20
    assert got["scanned"] == 100
    mtimes = [row["mtime"] for row in got["files"]]
    assert mtimes == sorted(mtimes, reverse=True)
    # Exact reference order: (-mtime, display) over all rows.
    from friday.human.file_mutation import _display
    rows = [(p, p.stat()) for p in names]
    rows.sort(key=lambda row: (-row[1].st_mtime_ns,
                               _display(row[0], home)))
    expected = [_display(p, home) for p, _st in rows[:20]]
    assert [row["path"] for row in got["files"]] == expected


def test_search_and_denied_names_unchanged(tmp_path):
    from friday.human.file_mutation import _denied_name
    from friday.human.file_ops import search_files
    from pathlib import Path
    assert _denied_name(Path("/home/x/.ssh/id_rsa")) is not None
    assert _denied_name(Path("/home/x/.env")) is not None
    assert _denied_name(Path("/home/x/docs/notes.txt")) is None
    assert _denied_name(Path("/home/x/con.txt")) is not None
    assert _denied_name(
        Path("/home/x/.config/gh/hosts.yml")) is not None
    home = tmp_path / "home"
    home.mkdir()
    for d in range(3):
        folder = home / f"dir{d}"
        folder.mkdir()
        (folder / "Report.PDF").write_text("hello", encoding="utf-8")
        (folder / "notes.txt").write_text("needle here", encoding="utf-8")
    got = search_files(str(home), ".pdf", home=str(home))
    assert len(got["matches"]) == 3
    got = search_files(str(home), "needle", home=str(home),
                       mode="content")
    assert len(got["matches"]) == 3


def test_redact_non_ascii_currency_no_crash():
    # Coordinator merge catch: ID-shape loop left low=None
    # for non-ASCII text and the bare-shape gate crashed,
    # so spoken rendering fell back to "redaction
    # unavailable" for any rupee amount.
    from friday.secrets_text import contains_secret, redact
    from friday.voice.interfaces import verbalize_for_speech
    assert redact("Price ₹999/- only") == "Price ₹999/- only"
    assert contains_secret("Budget ₹2.5 lakh hai") is False
    assert "rupees 999" in verbalize_for_speech(
        "Price ₹999/- only")
    # Fail-open still scans: a bare secret beside
    # non-ASCII text is redacted, never echoed.
    out = redact("कीमत sk-" + "a" * 24)
    assert "sk-" not in out and "[redacted]" in out
