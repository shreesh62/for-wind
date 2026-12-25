"""crazy72 speed/lightweight holdouts.

Arithmetic gate: a bare digit or a structural connector
("and"/"of"/"ka") is not maths evidence, long pasted prose
needs clustered evidence, and Devanagari gate words match on
script boundaries in long text -- while every shape the
matcher actually answers still reaches it.  Dated/undated
probes share the today-independent legacy result without an
age leaking across days.  Memory search redacts only the
returned slice, evidence extraction redacts only differing
fragments (full fallback where secrets appear), element
labels cache only unchanged redactions within a bound,
watcher fingerprints dedupe per tick, and file_ops keeps
archive codecs lazy.  Timing budgets are order-of-magnitude
medians, not ms-tight.
"""
from __future__ import annotations

import datetime
import itertools
import statistics
import subprocess
import sys
import time


def _median_ms(fn, n=11):
    ts = []
    for _ in range(n):
        t0 = time.process_time()
        fn()
        ts.append((time.process_time() - t0) * 1000)
    return statistics.median(ts)


# ------------------------------------------------- arithmetic gate
_ANSWERED_SHAPES = (
    "7 plus 8", "7+8", "9 - 4", "-9", "25%", "25 percent of 80",
    "6!", "3^4", "9/2", "3:4 ratio mein 700 baanto", "square root of 81",
    "81 ka square root", "sqrt 81", "9 divided by 2",
    "half of 60", "seven plus eight", "nau guna saat",
    "saha cha nimma", "60 lakh kitne crore",
    "mera budget 8000 hai 3500 kharcha kitna bacha",
    "add 9 and 6", "subtract 4 from 15", "divide 20 by 4",
    "multiply 7 by 8", "7 x 8", "7 into 8",
    "120 split between 5 people", "10 less than 30",
    "10 more than 30", "2 raised to 8", "three quarters of 40",
    "average of 10 20 40", "gcd of 18 and 24",
    "convert 10 km to miles", "10 km in miles",
    "reverse hello", "palindrome hai kya madam",
    "vowels in elephant", "is 11 prime",
    "25 december 2026 ke 10 din baad",
    "circle ka vyas 14 hai paridhi kitni hogi",
    "varg ki bhuja 12 hai kshetrafal kitna hoga",
    "2 4 8 16 series ka agla number kya",
    "kis sankhya me 15 jodne par 60 aata hai",
    "roz ki bachat 150 hai mahine ki kitni hogi",
    "52 patto me ikka aane ki probability kitni hai",
)


def test_gate_never_blocks_an_answered_shape():
    from friday.conversation import parser as P
    for text in _ANSWERED_SHAPES:
        impl = P._arithmetic_impl(text)
        assert impl is not None, text
        assert P._arithmetic(text) == impl, text


def test_bare_digit_and_connector_commands_skip_matcher():
    from friday.conversation import parser as P
    for text in ("open chrome tab 3", "play song number 123",
                 "open chrome and play song number 123",
                 "channel 5 lagao", "room 404 kahan hai",
                 "page 42 kholo", "144", "what is 144"):
        assert P._arith_gate_open(text.lower()) is False, text
        assert P._arithmetic(text) is None, text
    # Operator adjacency and real vocabulary still gate.
    for text in ("5+5", "50%", "5 over 2", "volume 40 kar do",
                 "5 plus 5"):
        assert P._arith_gate_open(text.lower()) is True, text


def test_long_paste_needs_clustered_evidence():
    from friday.conversation import parser as P
    dev_prose = ("यह एक लंबा वाक्य है जो बार बार "
                 "दोहराया गया है ") * 200
    fox_digit = ("the quick brown fox jumps over the "
                 "lazy dog ") * 110 + "7"
    assert P._arith_gate_open(dev_prose.lower()) is False
    assert P._arith_gate_open(fox_digit.lower()) is False
    assert P._arithmetic(dev_prose) is None
    assert P._arithmetic(fox_digit) is None
    # Embedded sums cluster their evidence and still gate.
    assert P._arith_gate_open(
        ("note " * 200 + "five plus five").lower()) is True
    assert P._arith_gate_open(
        ("note " * 200 + "5 + 5").lower()) is True
    assert P._arith_gate_open(
        ("blah " * 100 + "sqrt of 144 batao").lower()) is True
    assert P._arithmetic(
        "word " * 100 + "250 plus 175 kitna hota hai"
    )["result"] == 425.0
    # Gate words hundreds of words apart are prose, not a sum.
    far = "five " + "blah " * 200 + "plus " + "blah " * 50
    assert P._arith_gate_open(far.lower()) is False


def test_dated_undated_share_legacy_without_age_leak():
    from friday.conversation import parser as P
    P._arithmetic_cache_clear()
    calls = []
    orig = P._arithmetic_impl

    def counting(clean, today=None):
        calls.append((clean, today))
        return orig(clean, today=today)

    P._arithmetic_impl = counting
    try:
        text = "open chrome and play song number 123 volume 40"
        assert P._arithmetic(text) is None
        assert P._arithmetic(
            text, today=datetime.date(2026, 12, 25)) is None
        # One legacy run serves both probes.
        assert len(calls) == 1
    finally:
        P._arithmetic_impl = orig
        P._arithmetic_cache_clear()
    age = "meri umar kitni hai janam 3 march 2009"
    assert P._arithmetic(age) is None
    assert P._arithmetic(
        age, today=datetime.date(2026, 3, 3))["result"] == 17.0
    assert P._arithmetic(
        age, today=datetime.date(2027, 3, 3))["result"] == 18.0
    assert P._arithmetic(age) is None


def test_parse_latency_budgets():
    from friday.conversation.parser import parse
    parse("open chrome")
    counter = itertools.count(1000)
    # Unique digit-bearing command: was ~6.9ms median when
    # both arithmetic probes ran the full matcher.
    assert _median_ms(lambda: parse(
        f"open chrome and play song number {next(counter)}")
    ) < 25
    dev = "यह एक लंबा वाक्य है जो बार बार दोहराया गया है " * 200
    # Was ~830ms when substring gate words sent Hindi prose
    # through the arithmetic matcher.
    assert _median_ms(lambda: parse(dev), n=7) < 600
    fox_digit = ("the quick brown fox jumps over the "
                 "lazy dog ") * 110 + "7"
    assert _median_ms(lambda: parse(fox_digit), n=7) < 250


# ------------------------------------------------- memory search
def test_memory_search_defers_redaction_not_verdict(tmp_path):
    from friday.brain.memory import ProfileMemory
    mem = ProfileMemory(tmp_path)
    conn = mem._conn
    conn.executemany(
        "INSERT INTO facts VALUES(?,?,?,?,?,?)",
        [(f"f{i}", 1700000000 + i,
          f"bulk fact {i} subject{i % 200} gamma delta",
          "user", 1.0, f"bulk fact {i}") for i in range(10000)])
    conn.execute(
        "INSERT INTO facts VALUES(?,?,?,?,?,?)",
        ("secret1", 1700009999,
         "gamma note password hunter2value hai", "user", 1.0,
         "gamma note"))
    conn.execute(
        "INSERT INTO memory_fts(kind,ref_id,text) "
        "SELECT 'fact',id,text FROM facts")
    conn.commit()
    hits = mem.search("gamma", limit=20)
    assert len(hits) == 20
    assert all("hunter2value" not in h["text"] for h in hits)
    secret_hits = mem.search("gamma note password", limit=20)
    assert secret_hits
    assert all("hunter2value" not in h["text"]
               for h in secret_hits)
    # 10k entries: was ~12-19ms at limit 20 and ~120ms at
    # limit 500 when every candidate paid three secret scans.
    assert _median_ms(lambda: mem.search("gamma"), n=9) < 100
    assert _median_ms(
        lambda: mem.search("gamma", limit=500), n=9) < 400
    mem.close()


# ------------------------------------------------- evidence/labels
def _state(texts):
    from friday.perception.types import BoundingBox, UIElement
    from friday.perception.world_state import WorldState
    return WorldState(timestamp=1, ui_elements=[
        UIElement(text=t, control_type="button",
                  bbox=BoundingBox(i, i, 10, 10))
        for i, t in enumerate(texts)])


def test_evidence_changed_text_exact_and_secret_safe():
    from friday.verification.evidence import collect_evidence
    before = _state([f"button {i}" for i in range(50)])
    after = _state([f"button {i}" for i in range(50)]
                   + ["new dialog appeared here"])
    ev = collect_evidence(before, after)
    assert ev.text_appeared == "new dialog appeared here"
    assert ev.text_disappeared is None
    # Secret-only change: redacted forms are equal, so no
    # text is claimed to have appeared (full fallback path).
    b2 = _state(["status ok"])
    a2 = _state(["status ok"])
    b2.ui_elements[0].text = "password hunter2value"
    a2.ui_elements[0].text = "password other99value"
    ev2 = collect_evidence(b2, a2)
    assert ev2.text_appeared is None
    assert "hunter2value" not in str(ev2)
    assert "other99value" not in str(ev2)


def test_verify_latency_budget_large_state():
    from friday.verification.verifier import ActionVerifier
    before = _state([f"button {i}" for i in range(2000)])
    after = _state([f"button {i}" for i in range(2000)])
    after.ui_elements[0].text = "button 0 clicked"
    verifier = ActionVerifier()
    result = verifier.verify("click", "button 0", before, after)
    assert result.verdict.value == "verified"
    # Was ~190ms when evidence re-redacted every fragment.
    assert _median_ms(
        lambda: verifier.verify("click", "button 0",
                                before, after), n=9) < 150


def test_label_cache_bounded_and_secret_never_cached():
    from friday.perception import types as T
    T._LABEL_CACHE.clear()
    for i in range(T._LABEL_CACHE_MAX + 500):
        assert T._redact_label(f"label number {i}", 256) == \
            f"label number {i}"
    assert len(T._LABEL_CACHE) <= T._LABEL_CACHE_MAX
    secret = "password hunter2value"
    out = T._redact_label(secret, 256)
    assert "hunter2value" not in out
    assert all(secret not in key[0]
               for key in T._LABEL_CACHE)
    assert T._redact_label("", 256) == ""
    assert T._redact_label(None, 256) == ""


# ------------------------------------------------- scheduler/file_ops
def test_watcher_fingerprint_deduped_per_tick(tmp_path):
    from friday.brain import scheduler as S
    from friday.brain.scheduler import Job, Scheduler

    class Gate:
        def check(self, toggle, action):
            return type("D", (), {"allowed": True,
                                  "needs_approval": False,
                                  "reason": ""})()

    watched = tmp_path / "watched.txt"
    watched.write_text("x" * 70000, encoding="utf-8")
    now = 1_700_000_000.0
    sch = Scheduler(tmp_path, Gate(),
                    runner=lambda job: {"status": "ok"},
                    clock=lambda: now)
    for i in range(12):
        sch.create(Job(goal=f"watch goal {i}",
                       kind="watch_file",
                       watch_path=str(watched)))
    calls = []
    orig = S._fingerprint

    def counting(path):
        calls.append(path)
        return orig(path)

    S._fingerprint = counting
    try:
        assert sch.run_due() == []
    finally:
        S._fingerprint = orig
    assert len(calls) == 1


def test_file_ops_archive_codecs_lazy_but_working(tmp_path):
    code = (
        "import sys\n"
        "import friday.human.file_ops\n"
        "print('zipfile' in sys.modules)\n"
        "print('tarfile' in sys.modules)\n")
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True,
        text=True, encoding="utf-8", errors="replace",
        timeout=120)
    assert out.returncode == 0, out.stderr[-1000:]
    assert out.stdout.splitlines() == ["False", "False"]
    import zipfile
    from friday.human.file_ops import extract_archive
    archive = tmp_path / "a.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("hello.txt", "hello")
    result = extract_archive(
        str(archive), str(tmp_path / "out"), home=tmp_path)
    assert result
    assert (tmp_path / "out" / "hello.txt").read_text(encoding="utf-8") == "hello"


def test_warmup_covers_planner_and_new_shapes():
    from friday.warmup import warm_deterministic_lanes
    outcome = warm_deterministic_lanes(sleep=lambda s: None)
    assert outcome["state"] == "done", outcome
    assert outcome["failed"] == []
    assert outcome["warmed"] >= 30
