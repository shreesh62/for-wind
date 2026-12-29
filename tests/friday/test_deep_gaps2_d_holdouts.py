"""Deep-gaps2 lane D holdouts: speed fixes must not change
semantics.  Differential/property checks for the LCS fuzzy
bound, candidates top-k pruning, recall caches/screen order,
row-JSON cache, gate presence memo, parser memos, live-info
gate, broadcast serialisation and cold-import laziness."""
import asyncio
import json
import random
import re
import subprocess
import sys
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

import pytest


# ---------------------------------------------------------- perception
def test_fuzzy_bound_is_exact_upper_bound():
    from friday.human.perception import (
        _fuzzy_bound, _fuzzy_ratio, _lcs_masks)
    rng = random.Random(20261228)
    alphabet = "abcdefg hij"
    for _ in range(3000):
        q = "".join(rng.choice(alphabet)
                    for _ in range(rng.randrange(1, 22)))
        label = "".join(rng.choice(alphabet)
                        for _ in range(rng.randrange(0, 32)))
        exact = SequenceMatcher(None, q, label).ratio()
        bound = _fuzzy_bound(_lcs_masks(q), len(q), label)
        assert bound >= exact, (q, label, bound, exact)
        for threshold in (0.4, 0.6, 0.6 - 1e-9):
            got = _fuzzy_ratio(
                SequenceMatcher(None, q, ""), Counter(q),
                len(q), label, threshold)
            assert got is None and exact < threshold \
                or got == exact, (q, label, threshold)


def _obs(rows):
    from friday.human.perception import Element, Observation
    return Observation(surface="fake", title="T", elements=[
        Element(ref=f"e{i}", role="button", name=name, text=text,
                bounds=(0, i * 10, 10, 10), enabled=True,
                attrs=attrs)
        for i, (name, text, attrs) in enumerate(rows)])


def test_candidates_fuzzy_matches_naive_scoring():
    # Fuzzy-only snapshot: no label is exact/prefix/substring
    # of the query, so every score is the plain ratio (less
    # sponsored demotion), and the returned slice must be the
    # naive top-limit by (-score, label, bounds).
    rng = random.Random(7)
    words = ["settings", "panel", "window", "button", "search",
             "profile", "folder", "general", "display", "sound"]
    rows = []
    for i in range(120):
        label = " ".join(rng.choice(words) for _ in range(3)) \
            + f" {i}"
        attrs = {"sponsored": True} if i % 17 == 0 else {}
        rows.append((label, "", attrs))
    obs = _obs(rows)
    for query in ("setings panl", "zzqq nonexistent thing",
                  "profil acount", "generel displai"):
        got = obs.candidates(query, limit=5)
        naive = []
        for i, (label, _text, attrs) in enumerate(rows):
            ratio = SequenceMatcher(
                None, query, label.lower()).ratio()
            if attrs:
                ratio = max(0.0, ratio - 0.2)
            if ratio >= 0.4:
                naive.append((round(ratio, 3), label, i))
        naive.sort(key=lambda r: (-r[0], r[1], r[2] * 10, 0))
        expected = [(score, label)
                    for score, label, _i in naive[:5]]
        assert [(c["score"], c["label"]) for c in got] == \
            expected, query


def test_candidates_duplicate_labels_stable():
    obs = _obs([("Same label", "", {})] * 10
               + [("Other thing", "", {})])
    got = obs.candidates("same labe", limit=5)
    assert [c["bounds"][1] for c in got] == \
        [0.0, 10.0, 20.0, 30.0, 40.0]


def test_dom_conversion_hidden_state_sponsored():
    from friday.human.perception import observation_from_dom
    dom = {"title": "T", "url": "https://x/", "text": "hi",
           "elements": [
               {"ref": "a", "role": "button", "name": "Visible",
                "text": "", "enabled": True,
                "bounds": [0, 0, 10, 10], "selector": "#a",
                "aria-pressed": "true"},
               {"ref": "b", "role": "button", "name": "Hidden",
                "text": "", "enabled": True,
                "bounds": [0, 20, 10, 10], "selector": "#b",
                "aria-hidden": "true"},
               {"ref": "c", "role": "button", "name": "Ad thing",
                "text": "", "enabled": True,
                "bounds": [0, 40, 10, 10], "selector": "#c",
                "sponsored": True},
               {"ref": "d", "role": "textbox", "name": "Password",
                "text": "", "value": "hunter2secret",
                "type": "password", "enabled": True,
                "bounds": [0, 60, 10, 10], "selector": "#d"},
           ]}
    obs = observation_from_dom(dom)
    by_ref = {e.ref.split(":")[-1]: e for e in obs.elements}
    assert by_ref["a"].enabled is True
    assert by_ref["a"].state == {"aria-pressed": "true"}
    assert by_ref["b"].enabled is False
    assert by_ref["d"].value == ""
    assert obs.candidates("visible")[0]["label"] == "Visible"


def test_compact_key_homoglyph_and_cache():
    from friday.human.perception import (
        _compact_key, _hidden_indicated)
    assert _compact_key("aria-hidden") == "ariahidden"
    assert _compact_key("aria-hidden") == "ariahidden"
    # Cyrillic а renders as Latin a: same judgement.
    assert _hidden_indicated({"аria-hidden": "true"}) is True
    assert _hidden_indicated({"selector": "#x"}) is False
    assert _hidden_indicated({"opacity": "0"}) is True
    assert _hidden_indicated({"width": 0}) is True
    assert _hidden_indicated({"enabled": "false"}) is True
    assert _hidden_indicated({"enabled": True}) is False


# ---------------------------------------------------------- recall
def test_recall_repeated_and_secret_row_excluded(tmp_path):
    from friday.memory_brain.core import MemoryBrain
    brain = MemoryBrain(tmp_path / "p")
    try:
        for i in range(80):
            brain.remember(
                f"User fact {i}: likes topic {i % 8} and "
                f"city number {i}", domain="personal")
        first = brain.recall("topic 3 city")
        second = brain.recall("topic 3 city")
        strip = lambda r: {k: v for k, v in r.items()
                           if k != "elapsed_ms"}
        assert strip(first) == strip(second)
        assert first["items"]
        # Legacy secret row planted directly in the DB must
        # never surface, however relevant.
        brain._conn.execute(
            "INSERT INTO brain_items (id,tier,domain,subject,"
            "predicate,text,ts,importance,confidence,source,"
            "provenance,person_id,thread,status,expires_at,"
            "hash,vector,embedder) VALUES "
            "('secretrow','semantic','personal','','',"
            "'topic 3 city password is hunter2secretvalue',"
            "9999999999,1,1,'user','','','','active',NULL,"
            "'','[]','')")
        brain._conn.commit()
        got = brain.recall("topic 3 city password")
        assert all("hunter2" not in item["text"]
                   for item in got["items"])
        assert brain.recall("zzqq nonexistent")["items"] == []
    finally:
        brain.close()


def test_recall_cache_invalidation_on_row_change(tmp_path):
    from friday.memory_brain.core import MemoryBrain
    brain = MemoryBrain(tmp_path / "p")
    try:
        brain.remember("alpha bravo charlie fact",
                       domain="personal")
        assert brain.recall("alpha bravo")["items"]
        brain._conn.execute(
            "UPDATE brain_items SET text='delta echo foxtrot'")
        brain._conn.commit()
        # Token/vector caches validate against exact row
        # text, so the changed row is judged on new text.
        assert brain.recall("delta echo")["items"]
    finally:
        brain.close()


def test_cosine_fast_path_bit_identical():
    from operator import mul

    from friday.memory_brain.core import _vec_norm, cosine
    rng = random.Random(3)
    for _ in range(500):
        a = [rng.uniform(-1, 1) for _ in range(96)]
        b = [rng.uniform(-1, 1) for _ in range(96)]
        qa, vb = _vec_norm(a), _vec_norm(b)
        fast = sum(map(mul, qa[0], vb[0])) / (qa[1] * vb[1])
        assert fast == cosine(a, b)
    assert _vec_norm([]) is None
    assert _vec_norm([0.0, 0.0]) is None
    assert _vec_norm(["1", 2.0]) is None
    assert _vec_norm([True, 2.0]) is None
    assert _vec_norm([float("nan"), 1.0]) is None
    assert _vec_norm([1e200, 1.0]) is None


def test_scan_cache_covers_recall_candidate_bound():
    from friday import secrets_text
    assert secrets_text._SCAN_CACHE_MAX > 600
    for i in range(700):
        assert secrets_text.contains_secret(
            f"ordinary fact number {i}") is False
    assert secrets_text.contains_secret(
        "password is hunter2secretvalue") is True
    assert secrets_text.contains_secret(
        "ordinary fact number 3") is False


# ---------------------------------------------------------- stores
def test_store_row_json_cache_and_mutation(tmp_path):
    from friday.memory.interfaces import MemoryEntry, MemoryTier
    from friday.memory.stores import JSONFileStore
    path = tmp_path / "s.json"
    store = JSONFileStore(str(path))
    store.store_many([
        MemoryEntry(content=f"fact {i}", tier=MemoryTier.WORKING,
                    tags=["t"], metadata={"n": i, "nest": {"x": 1}})
        for i in range(20)])
    raw = path.read_text(encoding="utf-8")
    rows = json.loads(raw)
    assert raw == json.dumps(rows, separators=(",", ":"),
                              ensure_ascii=False)
    # In-place nested metadata mutation by a matcher must be
    # reflected in the next save (cache fingerprint misses).
    def mutate(entry):
        entry.metadata["nest"]["x"] = 99
        return False
    store.upsert_matching(
        MemoryEntry(content="new fact", tier=MemoryTier.WORKING),
        mutate)
    rows = json.loads(path.read_text(encoding="utf-8"))
    assert all(r["metadata"].get("nest", {}).get("x") == 99
               for r in rows if r["content"].startswith("fact"))
    assert store.retrieve("fact 3")


def test_atomic_write_creates_parent_and_rejects_file_parent(
        tmp_path):
    from friday.atomic_io import write_text_atomic
    target = tmp_path / "a" / "b" / "f.txt"
    write_text_atomic(target, "hello", mode=0o600)
    assert target.read_text(encoding="utf-8") == "hello"
    write_text_atomic(target, "again", mode=0o600)
    assert target.read_text(encoding="utf-8") == "again"
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(OSError):
        write_text_atomic(blocker / "f.txt", "nope")


# ---------------------------------------------------------- parser
def test_re_gate_matches_plain_re_on_long_text():
    from friday.re_gate import GatedRe
    gated = GatedRe()
    rng = random.Random(11)
    patterns = [
        r"\b(delete|send)\b.*\b(file|email)\b",
        r"open\s+(chrome|notepad)",
        r"(?i)password\s*[:=]\s*\S+",
        r"\b(karo|kholo|band)\b",
        r"volume\s+(up|down|\d+)",
        r"[^.]*\bremind\b[^.]*\btomorrow\b",
    ]
    texts = [
        "the quick brown fox jumps over the lazy dog. " * 60,
        "please delete the file and send the email " * 40,
        "open chrome and set volume up " * 40,
        "lorem ipsum dolor sit amet " * 80 + " remind me tomorrow",
        "PASSWORD: hunter2 " + "filler words here " * 60,
    ]
    for pattern in patterns:
        for text in texts:
            for flags in (0, re.IGNORECASE):
                plain = re.search(pattern, text, flags)
                got = gated.search(pattern, text, flags)
                assert (plain is None) == (got is None), \
                    (pattern, text[:40], flags)
                if plain is not None:
                    assert plain.span() == got.span()
                plain_m = re.match(pattern, text, flags)
                got_m = gated.match(pattern, text, flags)
                assert (plain_m is None) == (got_m is None)


def test_parser_memos_do_not_change_results():
    from friday.conversation.parser import (
        _arith_gate_open, normalise, parse)
    paste = "The quick brown fox jumps over the lazy dog. " * 60
    assert normalise(paste) == normalise(paste)
    assert normalise(paste + " open chrome") != normalise(paste)
    assert _arith_gate_open(paste.lower()) is False
    assert _arith_gate_open(paste.lower()) is False
    assert _arith_gate_open(
        (paste + " what is 12 plus 7").lower()) is True
    first = parse(paste + " please open chrome").to_dict()
    second = parse(paste + " please open chrome").to_dict()
    assert first == second


def test_language_scores_scale_with_repetition():
    from friday.conversation.parser import language_scores
    one = language_scores("band kara chalu kara")
    many = language_scores("band kara chalu kara " * 10)
    assert many["mr-roman"] >= one["mr-roman"] * 5
    assert language_scores("hello world this is english")["en"] \
        >= language_scores("band kara")["en"]


def test_live_info_gate_categories_and_paste():
    from friday.conversation.live_info import classify_live_info
    assert classify_live_info("weather kaisa hai") is not None
    assert classify_live_info("cricket score batao") is not None
    assert classify_live_info("मौसम कैसा है") is not None
    assert classify_live_info(
        "the quick brown fox jumps over the lazy dog " * 60) \
        is None
    assert classify_live_info("open chrome") is None


def test_word_caches_preserve_canonicalisation():
    from friday.conversation.parser import (
        canonicalise_command_tokens, normalise)
    for text in ("openchrome please", "chrome-kholo",
                 "the quick brown fox " * 20,
                 "wifi band karo", "gaana chalao"):
        assert canonicalise_command_tokens(text) == \
            canonicalise_command_tokens(text)
    assert normalise("openchrome please") == "open chrome please"


# ---------------------------------------------------------- broadcast
def test_broadcast_serialises_once_and_fallbacks():
    from friday.api.routes.commands import _broadcast

    class TextWS:
        def __init__(self):
            self.sent = []

        async def send_text(self, payload):
            self.sent.append(payload)

    class JsonWS:
        def __init__(self):
            self.sent = []

        async def send_json(self, message):
            self.sent.append(message)

    class HungWS:
        async def send_text(self, payload):
            await asyncio.sleep(10)

    class Ctx:
        pass

    ctx = Ctx()
    text_ws, json_ws, hung = TextWS(), JsonWS(), HungWS()
    ctx.ws_clients = [text_ws, json_ws, hung]
    message = {"type": "command_completed",
               "data": {"ok": True, "text": "héllo"}}
    asyncio.run(_broadcast(ctx, message, timeout=0.05))
    assert json.loads(text_ws.sent[0]) == message
    assert json_ws.sent == [message]
    assert hung not in ctx.ws_clients  # dropped
    # Unserialisable message: per-client path, clients dropped.
    ctx.ws_clients = [text_ws, json_ws]
    asyncio.run(_broadcast(
        ctx, {"bad": object()}, timeout=0.05))
    # TextWS has no send_json fallback and is dropped;
    # the fake JsonWS accepts the dict as-is.
    assert ctx.ws_clients == [json_ws]


# ---------------------------------------------------------- cold import
def test_memory_brain_import_does_not_drag_heavy_lanes():
    code = (
        "import sys; import friday.memory_brain.core; "
        "print('friday.escalation.core' in sys.modules, "
        "'friday.secrets_text' in sys.modules)")
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True,
        text=True, encoding="utf-8", timeout=60,
        cwd=str(Path(__file__).resolve().parents[2]))
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "False False"
