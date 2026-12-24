"""Audit fixes33 MEMORY33 holdouts: strict-bool consent/approval,
fabricated success, huge-int crashes, string-as-iterable, secret
leaks, and corrupt/legacy rows resurrecting in the memory tiers.
Each test fails on base f77bad5 (audit-fixes32)."""
from __future__ import annotations

import io
import json
import math
import time
import zipfile

import pytest

HUGE = 10 ** 400


# --------------------------------------------------------------- observer
def test_observer_string_false_is_not_consent():
    from friday.memory_import.observer import plan_observation
    plan = plan_observation(messaging_enabled="false",
                            learning_enabled="false",
                            risk_accepted="false",
                            changed_chats=["Alice"])
    assert plan.allowed is False
    plan = plan_observation(messaging_enabled=True,
                            learning_enabled=True,
                            risk_accepted=1,
                            changed_chats=["Alice"])
    assert plan.allowed is False


def test_observer_string_chat_is_one_chat_not_chars():
    from friday.memory_import.observer import plan_observation
    plan = plan_observation(messaging_enabled=True,
                            learning_enabled=True,
                            risk_accepted=True,
                            changed_chats="Alice",
                            excluded_chats="Bob")
    chats = [s.get("chat") for s in plan.steps if s.get("chat")]
    assert chats == ["Alice"]


def test_observer_invalid_cap_refuses_not_crashes():
    from friday.memory_import.observer import (
        ObservationCaps, plan_observation)
    plan = plan_observation(
        messaging_enabled=True, learning_enabled=True,
        risk_accepted=True,
        caps=ObservationCaps(max_runs_per_day="6"))
    assert plan.allowed is False
    plan = plan_observation(
        messaging_enabled=True, learning_enabled=True,
        risk_accepted=True, runs_today="2")
    assert plan.allowed is False


# -------------------------------------------------------------- knowledge
def _conv(title, messages, kind="dm", cid="c1"):
    from friday.memory_import.parsers import CanonicalConversation
    return CanonicalConversation(provider_conv_id=cid, title=title,
                                 kind=kind, messages=messages)


def _msg(mid, text, sender, ts=0.0):
    from friday.memory_import.parsers import CanonicalMessage
    return CanonicalMessage(provider_msg_id=mid, role="other",
                            text=text, sender=sender, ts=ts)


def test_knowledge_string_false_is_not_consent(tmp_path):
    from friday.memory_import.knowledge import PeopleKnowledge
    k = PeopleKnowledge(tmp_path, self_name="Me")
    out = k.import_conversation(
        _conv("Alice", [_msg("m1", "hello alpha", "Alice")]),
        "whatsapp", consent="false")
    assert out["status"] == "needs_consent"
    assert k.told_whom() == []


def test_knowledge_empty_message_ids_do_not_overwrite(tmp_path):
    from friday.memory_import.knowledge import PeopleKnowledge
    k = PeopleKnowledge(tmp_path, self_name="Me")
    out = k.import_conversation(_conv("Alice", [
        _msg("", "first plan alpha", "Alice"),
        _msg("", "second plan beta", "Alice")]),
        "whatsapp", consent=True)
    assert out["imported"] == 2
    claims = {r["claim"] for r in k.told_whom()}
    assert claims == {"first plan alpha", "second plan beta"}


def test_knowledge_huge_ts_does_not_crash(tmp_path):
    from friday.memory_import.knowledge import PeopleKnowledge
    k = PeopleKnowledge(tmp_path, self_name="Me")
    out = k.import_conversation(
        _conv("Alice", [_msg("m1", "hello alpha", "Alice", ts=HUGE)]),
        "whatsapp", consent=True)
    assert out["imported"] == 1
    assert k.told_whom()[0]["ts"] == 0.0


def test_knowledge_forgotten_audience_not_resurrected(tmp_path):
    from friday.memory_import.knowledge import PeopleKnowledge
    k = PeopleKnowledge(tmp_path, self_name="Me")
    k.import_conversation(
        _conv("Alice", [_msg("m1", "alice note", "Alice")]),
        "whatsapp", consent=True)
    k.forget(person="Alice")
    # Bob speaks in a DM whose other participant is forgotten Alice:
    # her name must not be stored again as the audience.
    k.import_conversation(_conv("Bob", [
        _msg("m2", "bob note gamma", "Bob"),
        _msg("m3", "alice again", "Alice")], cid="c2"),
        "whatsapp", consent=True)
    rows = k.told_whom()
    assert rows and all("alice" not in (r["audience"] or "").lower()
                        for r in rows)


def test_knowledge_forget_chat_scoped_to_platform(tmp_path):
    from friday.memory_import.knowledge import PeopleKnowledge
    k = PeopleKnowledge(tmp_path, self_name="Me")
    k.import_conversation(
        _conv("Team", [_msg("m1", "whatsapp note", "Bob")],
              kind="group", cid="c1"), "whatsapp", consent=True)
    k.import_conversation(
        _conv("Team", [_msg("m2", "instagram note", "Bob")],
              kind="group", cid="c2"), "instagram", consent=True)
    k.forget(platform="whatsapp", chat_title="Team")
    claims = {r["claim"] for r in k.told_whom()}
    assert claims == {"instagram note"}


# ------------------------------------------------------------ import store
def test_import_store_string_false_is_not_consent(tmp_path):
    from friday.memory_import.store import MemoryImportStore
    s = MemoryImportStore(tmp_path)
    out = s.import_bytes(b"hello world this is a chat", "x.txt",
                         consent="false")
    assert out["status"] == "needs_consent"
    assert s.counts()["messages"] == 0


def test_import_store_forget_without_selector_deletes_nothing(tmp_path):
    from friday.memory_import.store import MemoryImportStore
    s = MemoryImportStore(tmp_path)
    s.import_bytes(b"hello world this is a chat", "x.txt",
                   consent=True)
    assert s.counts()["messages"] == 1
    out = s.forget()
    assert out["deleted_messages"] == 0
    assert out["tombstoned"] is False
    assert s.counts()["messages"] == 1


def test_import_store_rejected_candidate_not_resurrected(tmp_path):
    from friday.memory_import.parsers import ParseResult
    from friday.memory_import.store import MemoryImportStore
    s = MemoryImportStore(tmp_path)
    parsed = ParseResult(source="generic", fingerprint="x",
                         conversations=[_conv("t", [
                             _msg("m1", "my name is Zebra Person",
                                  "Me")])])
    # role must be user/other for extraction; _msg uses "other".
    s.import_parsed(parsed, b"raw")
    cands = s.candidates()
    assert cands
    fid = cands[0]["id"]
    assert s.review_candidate(fid, "reject")["status"] == "rejected"
    out = s.review_candidate(fid, "approve")
    assert out["status"] != "approved"
    assert s.counts()["approved_facts"] == 0


def test_import_store_extract_facts_string_false(tmp_path):
    from friday.memory_import.parsers import ParseResult
    from friday.memory_import.store import MemoryImportStore
    s = MemoryImportStore(tmp_path)
    parsed = ParseResult(source="generic", fingerprint="x",
                         conversations=[_conv("t", [
                             _msg("m1", "my name is Zebra Person",
                                  "Me")])])
    out = s.import_parsed(parsed, b"raw", extract_facts="false")
    assert out["candidates"] == 0
    assert s.candidates() == []


def test_import_store_memory_bearing_string_false(tmp_path):
    from friday.memory_import.parsers import ParseResult
    from friday.memory_import.store import MemoryImportStore
    s = MemoryImportStore(tmp_path)
    msg = _msg("m1", "my name is Zebra Person", "Me")
    msg.memory_bearing = "false"
    parsed = ParseResult(source="generic", fingerprint="x",
                         conversations=[_conv("t", [msg])])
    out = s.import_parsed(parsed, b"raw")
    assert out["candidates"] == 0


def test_import_store_empty_message_ids_do_not_supersede(tmp_path):
    from friday.memory_import.parsers import ParseResult
    from friday.memory_import.store import MemoryImportStore
    s = MemoryImportStore(tmp_path)
    parsed = ParseResult(source="generic", fingerprint="x",
                         conversations=[_conv("t", [
                             _msg("", "first alpha note", "Bob"),
                             _msg("", "second beta note", "Bob")])])
    out = s.import_parsed(parsed, b"raw")
    assert out["imported"] == 2
    assert s.counts()["messages"] == 2


def test_zip_invalid_quota_does_not_crash():
    from friday.memory_import.parsers import (
        ParseResult, read_zip_entries)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("a.txt", "hello")
    result = ParseResult(source="generic", fingerprint="x")
    entries = read_zip_entries(buf.getvalue(), result,
                               quotas={"max_members": "5"})
    assert entries == {"a.txt": b"hello"}


# ------------------------------------------------------------- memory brain
def test_brain_correction_string_false_does_not_retract(tmp_path):
    from friday.memory_brain.core import MemoryBrain
    b = MemoryBrain(tmp_path)
    old = b.remember("user lives in Pune", subject="user",
                     predicate="city")
    b.remember("user lives in Mumbai", subject="user",
               predicate="city", correction="false")
    row = b._conn.execute(
        "SELECT status FROM brain_items WHERE id=?",
        (old["id"],)).fetchone()
    # A plain change supersedes; only a real correction retracts.
    assert row[0] == "superseded"


def test_brain_revalidate_string_false_does_not_confirm(tmp_path):
    from friday.memory_brain.core import MemoryBrain
    b = MemoryBrain(tmp_path)
    item = b.remember("user likes filter coffee")
    out = b.revalidate(item["id"], confirmed="false")
    assert out["status"] != "confirmed_fresh"


def test_brain_decide_consolidation_string_false_not_approved(tmp_path):
    from friday.memory_brain.core import MemoryBrain
    b = MemoryBrain(tmp_path)
    item = b.remember("user likes filter coffee")
    diff = b.propose_consolidation()
    b._conn.execute(
        "UPDATE consolidation_diffs SET diff_json=? WHERE id=?",
        (json.dumps({"merges": [], "prunes": [{"id": item["id"]}]}),
         diff["id"]))
    b._conn.commit()
    out = b.decide_consolidation(diff["id"], approved="false")
    assert out["status"] == "rejected"
    assert out["applied"] == 0
    row = b._conn.execute(
        "SELECT status FROM brain_items WHERE id=?",
        (item["id"],)).fetchone()
    assert row[0] == "active"


def test_brain_huge_int_inputs_do_not_crash(tmp_path):
    from friday.memory_brain.core import MemoryBrain, cosine
    assert cosine([HUGE], [1]) == 0.0
    b = MemoryBrain(tmp_path)
    out = b.remember("user likes filter coffee", importance=HUGE,
                     confidence=HUGE)
    assert out["status"] in ("active", "contested", "duplicate")
    with pytest.raises(ValueError):
        b.remember("another fact here", ts=HUGE)
    with pytest.raises(ValueError):
        b.consolidate(episodic_cap=HUGE)


# -------------------------------------------------------------- embeddings
def test_embedding_huge_int_timeout_is_value_error():
    from friday.memory_brain.embeddings import HttpEmbedder
    with pytest.raises(ValueError):
        HttpEmbedder("http://127.0.0.1:11434/v1", "m",
                     timeout_s=HUGE)


def test_rerank_huge_int_score_is_value_error():
    from friday.memory_brain.embeddings import HttpReranker
    r = HttpReranker(
        "http://127.0.0.1:11434/v1", "m",
        transport=lambda url, payload: {
            "results": [{"index": 0, "relevance_score": HUGE}]})
    with pytest.raises(ValueError):
        r.rerank("q", ["a", "b"])


# ---------------------------------------------------------------- semantic
def test_fact_nan_confidence_is_not_perfect():
    from friday.memory.semantic import Fact
    assert Fact(content="x", confidence=float("nan")).confidence == 0.0
    assert Fact(content="x", confidence="false").confidence == 0.0
    assert Fact(content="x", confidence=float("inf")).confidence == 0.0


def test_semantic_include_invalid_string_false(tmp_path):
    from friday.memory.semantic import Fact, SemanticMemory
    sem = SemanticMemory(str(tmp_path / "sem.json"))
    sem.add_fact(Fact(content="sky is blue"))
    sem.invalidate("sky")
    assert sem.search("sky", include_invalid="false") == []


def test_semantic_has_embeddings_string_false(tmp_path):
    from friday.memory.semantic import SemanticMemory

    class Provider:
        available = "false"

        async def embed(self, text):
            return [1.0, 0.0]

    sem = SemanticMemory(str(tmp_path / "sem.json"),
                         embedding_provider=Provider())
    assert sem.has_embeddings is False


def test_semantic_cosine_huge_identical_is_one():
    from friday.memory.semantic import _cosine_similarity
    assert _cosine_similarity([1e308, 1e308],
                              [1e308, 1e308]) == pytest.approx(1.0)


# ----------------------------------------------------------- retrieval router
def test_router_unhashable_tiers_fail_closed():
    from friday.memory.interfaces import MemoryEntry, MemoryTier
    from friday.memory.retrieval_router import RetrievalRouter

    class Source:
        def retrieve(self, query, top_k):
            return [MemoryEntry(content="secret fact",
                                tier=MemoryTier.SEMANTIC,
                                entry_id="1")]

    router = RetrievalRouter()
    router.register_source("sem", MemoryTier.SEMANTIC, Source())
    assert router.route("x", tiers=[{"a": 1}]) == []


def test_router_generator_not_fully_consumed():
    from friday.memory.interfaces import MemoryEntry, MemoryTier
    from friday.memory.retrieval_router import RetrievalRouter
    consumed = [0]

    class Source:
        def retrieve(self, query, top_k):
            for i in range(100000):
                consumed[0] += 1
                yield MemoryEntry(content=f"c{i}",
                                  tier=MemoryTier.WORKING,
                                  entry_id=str(i))

    router = RetrievalRouter()
    router.register_source("g", MemoryTier.WORKING, Source())
    out = router.route("x", top_k=2, per_source_k=2)
    assert len(out) == 2
    assert consumed[0] <= 2


def test_router_string_result_is_not_char_entries():
    from friday.memory.interfaces import MemoryTier
    from friday.memory.retrieval_router import RetrievalRouter

    class Source:
        def retrieve(self, query, top_k):
            return "abc"

    router = RetrievalRouter()
    router.register_source("s", MemoryTier.WORKING, Source())
    assert router.route("x") == []
    assert router.last_errors


# -------------------------------------------------------------- procedural
def test_suggest_repair_filters_by_action_type(tmp_path):
    from friday.memory.procedural import (
        ProceduralMemory, RepairOutcome)
    p = ProceduralMemory(str(tmp_path / "p.json"))
    p.record_repair(RepairOutcome(
        failure_type="click_fail", repair_strategy="scroll",
        succeeded=True, action_type="scroll_action"))
    assert p.suggest_repair("click_fail", "type_action") is None
    assert p.suggest_repair("click_fail", "scroll_action") == "scroll"


def test_suggest_strategy_empty_steps_is_none(tmp_path):
    from friday.memory.procedural import ActionPattern, ProceduralMemory
    p = ProceduralMemory(str(tmp_path / "p.json"))
    p.record_success(ActionPattern(
        action_type="click", target_description="button",
        context_hash="h1", steps=[]))
    assert p.suggest_strategy("click", "h1") is None


# ----------------------------------------------------------------- failure
def test_failure_recovery_chosen_false_not_actionable(tmp_path):
    from friday.memory.failure_memory import FailureMemory

    class Event:
        def __init__(self, payload):
            self.payload = payload

    fm = FailureMemory(str(tmp_path / "f.json"))
    fm._on_verification(Event(
        {"satisfied": False, "requirement": "open app",
         "goal_id": "g1"}))
    fm._on_recovery(Event(
        {"goal_id": "g1", "failure_class": "ui", "chosen": False}))
    assert fm.statistics()["with_actionable_recovery"] == 0


# ------------------------------------------------------------------ working
def test_working_context_redacts_url_credentials_and_query():
    from friday.memory.working import WorkingMemory
    wm = WorkingMemory()
    wm.add_state_snapshot({
        "window": "Browser",
        "browser_url": "https://user:hunter2pw@example.com/p"
                       "?token=abc123secret"})
    ctx = wm.get_context_for_llm()
    assert "hunter2pw" not in ctx
    assert "abc123secret" not in ctx
    assert "example.com" in ctx


# --------------------------------------------------------------- controller


# --------------------------------------------------------------- preference
def test_preference_none_key_rejected_none_description_empty(tmp_path):
    from friday.memory.preference_memory import PreferenceMemory
    pm = PreferenceMemory(str(tmp_path / "pref.json"))
    with pytest.raises(ValueError):
        pm.record_preference(None, "chrome")
    pm.record_preference("browser", "chrome", description=None)
    rec = pm.get("browser")
    assert rec is not None and rec.description == ""


# --------------------------------------------------------------- interfaces
def test_safe_count_nan_cap_and_finite_float_nan_bound():
    from friday.memory.interfaces import finite_float, safe_count
    assert safe_count(5, 0, cap=float("nan")) == 0
    assert math.isfinite(finite_float(5.0, 0.0, hi=float("nan")))
    assert math.isfinite(finite_float(5.0, 0.0, lo=float("nan")))


# ------------------------------------------------------------------- stores
def test_store_tags_string_is_one_tag(tmp_path):
    from friday.memory.interfaces import MemoryEntry, MemoryTier
    from friday.memory.stores import JSONFileStore
    store = JSONFileStore(str(tmp_path / "s.json"))
    entry = MemoryEntry(content="hello world", tier=MemoryTier.WORKING)
    entry.tags = "abc"
    store.store(entry)
    assert store.list_recent()[0].tags == ["abc"]


def test_store_legacy_secret_row_not_retrieved(tmp_path):
    from friday.memory.stores import JSONFileStore
    path = tmp_path / "legacy.json"
    path.write_text(json.dumps([{
        "content": "my password: hunter2secret", "tier": "working",
        "timestamp": time.time(), "tags": [], "metadata": {},
        "entry_id": "x"}]), encoding="utf-8")
    store = JSONFileStore(str(path))
    assert store.retrieve("password") == []
    assert store.list_recent() == []


def test_store_oversized_metadata_rejected(tmp_path):
    from friday.memory.interfaces import MemoryEntry, MemoryTier
    from friday.memory.stores import JSONFileStore
    store = JSONFileStore(str(tmp_path / "s.json"))
    entry = MemoryEntry(content="hello", tier=MemoryTier.WORKING,
                        metadata={"blob": "x" * 5_000_000})
    with pytest.raises(ValueError):
        store.store(entry)
    assert store.count() == 0


# ------------------------------------------------------------------ runtime


