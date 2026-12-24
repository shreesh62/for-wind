"""Audit memstores25 holdouts: memory/event store defects.

Each test pins a general mechanism (atomic upsert, salvage,
bounded growth, strict-bool outcomes, finite numbers, honest
failure) rather than any specific phrase or task.
"""
import json
import math

import pytest

from friday.events.event import make_event
from friday.events.store import EventStore
from friday.kernel.memory_sink import MemorySink
from friday.memory.capability_memory import CapabilityMemory
from friday.memory.episodic import EpisodicMemory
from friday.memory.failure_memory import FailureMemory
from friday.memory.interfaces import MemoryEntry, MemoryTier
from friday.memory.preference_memory import PreferenceMemory
from friday.memory.procedural import (
    ActionPattern, ProceduralMemory, RepairOutcome)
from friday.memory.retrieval_router import RetrievalRouter
from friday.memory.semantic import Fact, SemanticMemory
from friday.memory.stores import JSONFileStore
from friday.memory.working import WorkingMemory


def _entry(content, **kw):
    return MemoryEntry(content=content, tier=MemoryTier.EPISODIC, **kw)


# ---- JSONFileStore -------------------------------------------------

def test_empty_query_returns_nothing(tmp_path):
    store = JSONFileStore(str(tmp_path / "s.json"))
    store.store(_entry("alpha beta"))
    assert store.retrieve("") == []
    assert store.retrieve("   ") == []


def test_bad_metadata_row_never_half_applies(tmp_path):
    store = JSONFileStore(str(tmp_path / "s.json"), max_entries=2)
    store.store(_entry("keep one"))
    store.store(_entry("keep two"))
    with pytest.raises(TypeError):
        store.store(_entry("bad", metadata={"o": object()}))
    assert [e.content for e in store.list_recent(5)] == [
        "keep two", "keep one"]
    on_disk = json.loads((tmp_path / "s.json").read_text(encoding="utf-8"))
    assert [r["content"] for r in on_disk] == ["keep one", "keep two"]


def test_nan_metadata_rejected_not_written_as_invalid_json(tmp_path):
    store = JSONFileStore(str(tmp_path / "s.json"))
    with pytest.raises(ValueError):
        store.store(_entry("nan row", metadata={"c": float("nan")}))
    assert store.count() == 0


def test_duplicate_id_replaces_not_accumulates(tmp_path):
    store = JSONFileStore(str(tmp_path / "s.json"))
    store.store(_entry("first version", entry_id="x"))
    store.store(_entry("second version", entry_id="x"))
    assert store.count() == 1
    assert store.get_by_id("x").content == "second version"


def test_one_bad_row_salvages_good_rows_with_quarantine(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps([
        {"content": "good one", "tier": "episodic",
         "timestamp": 1, "entry_id": "g"},
        {"content": "bad", "tier": "no-such-tier"},
        "not-a-row",
    ]), encoding="utf-8")
    store = JSONFileStore(str(path))
    assert [e.content for e in store.list_recent(5)] == ["good one"]
    assert store.quarantined


def test_unknown_schema_quarantined_not_overwritten(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"future": "schema"}), encoding="utf-8")
    store = JSONFileStore(str(path))
    assert store.count() == 0
    assert store.quarantined
    store.store(_entry("new row"))
    quarantined = json.loads(
        open(store.quarantined, encoding="utf-8").read())
    assert quarantined == {"future": "schema"}


def test_two_instances_do_not_lose_each_others_rows(tmp_path):
    path = str(tmp_path / "s.json")
    a = JSONFileStore(path)
    b = JSONFileStore(path)
    a.store(_entry("from a"))
    b.store(_entry("from b"))
    assert {e.content for e in a.list_recent(5)} == {
        "from a", "from b"}
    assert JSONFileStore(path).count() == 2


def test_expired_and_nan_expiry_not_current(tmp_path):
    store = JSONFileStore(str(tmp_path / "s.json"))
    old = store.store(_entry("old fact", expires_at=1))
    assert store.get_by_id(old) is None
    store.store(_entry("nan expiry fact",
                       expires_at=float("nan")))
    assert store.retrieve("nan expiry") == []
    text = (tmp_path / "s.json").read_text(encoding="utf-8")
    assert "NaN" not in text


def test_retrieved_entry_mutation_does_not_rewrite_store(tmp_path):
    store = JSONFileStore(str(tmp_path / "s.json"))
    store.store(_entry("original", metadata={"k": "v"}))
    got = store.retrieve("original")[0]
    got.content = "tampered"
    got.metadata["k"] = "tampered"
    again = store.retrieve("original")[0]
    assert again.content == "original"
    assert again.metadata["k"] == "v"


def test_caller_mutation_after_store_does_not_rewrite(tmp_path):
    store = JSONFileStore(str(tmp_path / "s.json"))
    entry = _entry("stored text", metadata={"k": "v"})
    store.store(entry)
    entry.content = "changed later"
    entry.metadata["k"] = "changed"
    got = store.retrieve("stored")[0]
    assert got.content == "stored text"
    assert got.metadata["k"] == "v"


def test_load_enforces_cap_and_dedupes_ids(tmp_path):
    path = tmp_path / "s.json"
    rows = [{"content": f"row {i}", "tier": "episodic",
             "timestamp": i, "entry_id": f"id{i}"}
            for i in range(10)]
    rows.append({"content": "row 9 newer", "tier": "episodic",
                 "timestamp": 99, "entry_id": "id9"})
    path.write_text(json.dumps(rows), encoding="utf-8")
    store = JSONFileStore(str(path), max_entries=3)
    assert store.count() == 3
    assert store.get_by_id("id9").content == "row 9 newer"


def test_zero_cap_store_claims_no_id(tmp_path):
    store = JSONFileStore(str(tmp_path / "s.json"), max_entries=0)
    assert store.store(_entry("x", entry_id="given")) == ""
    assert store.count() == 0


def test_delete_empty_id_is_not_mass_delete(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps([
        {"content": "a", "tier": "episodic", "entry_id": ""},
        {"content": "b", "tier": "episodic", "entry_id": ""},
    ]), encoding="utf-8")
    store = JSONFileStore(str(path))
    assert store.delete("") is False
    assert store.count() == 2


def test_future_timestamp_score_bounded(tmp_path):
    store = JSONFileStore(str(tmp_path / "s.json"))
    store.store(_entry("match future", timestamp=9e12))
    store.store(_entry("match extra"))
    results = store.retrieve("match extra")
    assert results[0].content == "match extra"


# ---- working / episodic -------------------------------------------

def test_working_context_zero_and_negative_turns(tmp_path):
    wm = WorkingMemory()
    wm.add_turn("u1", "a1")
    wm.add_turn("u2", "a2")
    assert wm.get_context_for_llm(0) == ""
    assert wm.get_context_for_llm(-1) == ""


def test_working_context_vars_bounded():
    wm = WorkingMemory()
    for i in range(1000):
        wm.set_context(f"k{i}", i)
    assert wm.get_context("k999") == 999
    assert wm.get_context("k0") is None


def test_episodic_string_false_is_not_success(tmp_path):
    em = EpisodicMemory(str(tmp_path / "e.json"))
    em._store.store(_entry(
        "x", metadata={"action_success": "false",
                       "action_type": "click"}))
    assert em.get_success_rate() == 0.0
    assert em.get_frequent_commands(limit=-1) == []


# ---- semantic / procedural -----------------------------------------

def test_fact_validity_window():
    future = Fact(content="x", valid_at=9e12)
    assert future.is_currently_valid is False
    expiring = Fact(content="y", invalid_at=9e12)
    assert expiring.is_currently_valid is True
    corrupt = Fact(content="z", invalid_at=float("nan"))
    assert corrupt.is_currently_valid is False


def test_fact_confidence_and_embedding_sanitized(tmp_path):
    fact = Fact(content="x", confidence=float("nan"),
                embedding=[1.0, float("inf")])
    assert math.isfinite(fact.confidence)
    assert fact.embedding is None
    sem = SemanticMemory(str(tmp_path / "sem.json"))
    sem.add_fact(Fact(content="chai fact", confidence=7.5))
    assert sem.search("chai")[0].confidence == 1.0
    assert sem.search("chai", top_k=-1) == []
    assert sem.search("chai", top_k=float("nan")) == []


def test_semantic_search_finds_valid_below_invalid_run(tmp_path):
    sem = SemanticMemory(str(tmp_path / "sem.json"))
    sem.add_fact(Fact(content="browser is chrome"))
    for i in range(10):
        sem.add_fact(Fact(content=f"browser old {i}"))
    sem.invalidate("browser old")
    results = sem.search("browser", top_k=1)
    assert [f.content for f in results] == ["browser is chrome"]


def test_update_fact_bad_replacement_keeps_old(tmp_path):
    sem = SemanticMemory(str(tmp_path / "sem.json"))
    sem.add_fact(Fact(content="browser is chrome"))
    with pytest.raises(ValueError):
        sem.update_fact("browser is chrome",
                        "password is hunter2x")
    assert [f.content for f in sem.search("browser")] == [
        "browser is chrome"]


def test_procedural_repair_log_bounded_and_steps_updated(tmp_path):
    proc = ProceduralMemory(str(tmp_path / "p.json"))
    for i in range(1100):
        proc.record_repair(RepairOutcome(
            failure_type="t", repair_strategy=f"s{i}",
            succeeded=True, action_type="click"))
    assert len(proc._repair_log) <= 1000
    proc.record_success(ActionPattern(
        action_type="click", target_description="btn",
        context_hash="h", steps=["old step"]))
    proc.record_success(ActionPattern(
        action_type="click", target_description="btn",
        context_hash="h", steps=["new step"]))
    assert proc.suggest_strategy("click", "h") == ["new step"]


def test_procedural_pattern_beyond_top20_found(tmp_path):
    proc = ProceduralMemory(str(tmp_path / "p.json"))
    proc.record_success(ActionPattern(
        action_type="click", target_description="target",
        context_hash="wanted", steps=["do it"]))
    for i in range(30):
        proc.record_success(ActionPattern(
            action_type="click", target_description=f"other {i}",
            context_hash=f"h{i}", steps=["other"]))
    assert proc.suggest_strategy("click", "wanted") == ["do it"]


# ---- capability / preference / failure ------------------------------

def test_capability_upsert_removes_all_duplicates(tmp_path):
    cm = CapabilityMemory(str(tmp_path / "c.json"))
    cm._store.store(_entry("cap", metadata={
        "capability": "x", "environment": "", "confidence": 0.1,
        "attempts": 1, "summary": "stale"}))
    cm._store.store(_entry("cap2", metadata={
        "capability": "x", "environment": "", "confidence": 0.2,
        "attempts": 2, "summary": "staler"}))
    cm.record_capability(capability="x", confidence=0.9, attempts=3)
    records = cm.recall(capability="x")
    assert len(records) == 1
    assert records[0].confidence == 0.9
    assert cm.recall(limit=0) == []


def test_capability_nan_confidence_not_stored(tmp_path):
    cm = CapabilityMemory(str(tmp_path / "c.json"))
    cm.record_capability(capability="x",
                         confidence=float("nan"), attempts=-3)
    record = cm.recall(capability="x")[0]
    assert math.isfinite(record.confidence)
    assert record.attempts == 0
    assert "NaN" not in (tmp_path / "c.json").read_text(encoding="utf-8")


def test_preference_bad_new_value_keeps_old(tmp_path):
    pm = PreferenceMemory(str(tmp_path / "p.json"))
    pm.record_preference("browser", "chrome")
    with pytest.raises(TypeError):
        pm.record_preference("browser", object())
    assert pm.get("browser").value == "chrome"
    with pytest.raises(ValueError):
        pm.record_preference("", "x")


def test_preference_corrupt_row_fields_do_not_crash(tmp_path):
    pm = PreferenceMemory(str(tmp_path / "p.json"))
    pm.record_preference("browser", "chrome")
    entry = pm._store.list_recent(1)[0]
    entry.metadata["confidence"] = None
    entry.metadata["reuse_count"] = "junk"
    pm._store.update(entry)
    record = pm.get("browser")
    assert record.value == "chrome"
    assert math.isfinite(record.confidence)


def test_failure_string_false_satisfied_still_recorded(tmp_path):
    fm = FailureMemory(str(tmp_path / "f.json"))

    class Event:
        payload = {"satisfied": "false", "requirement": "r1",
                   "goal_id": "g1"}
    fm._on_verification(Event())
    assert fm.failure_count() == 1
    assert fm.recall(limit=0) == []
    assert fm.has_failed_before("r1") is True
    assert fm.has_failed_before("") is False


def test_failure_older_than_window_still_found(tmp_path):
    fm = FailureMemory(str(tmp_path / "f.json"))
    fm.record_failure(requirement="ancient failure")
    for i in range(600):
        fm.record_failure(requirement=f"newer {i}")
    assert fm.has_failed_before("ancient failure") is True


# ---- router / controller / runtime / sink ---------------------------

def test_router_never_raises_on_weird_counts_and_sources():
    router = RetrievalRouter()

    class Gen:
        def retrieve(self, q, k):
            return (e for e in [_entry("gen fact", entry_id="g")])
    router.register_source("gen", MemoryTier.EPISODIC, Gen(),
                           weight=float("inf"))
    results = router.route("gen", top_k=1.5, per_source_k=2.5)
    assert len(results) == 1
    assert math.isfinite(results[0].score)
    assert router.route("gen", top_k=float("nan")) == []


def test_router_weird_entry_shapes_degrade_not_crash():
    router = RetrievalRouter()

    class Src:
        def retrieve(self, q, k):
            return [type("E", (), {
                "content": None, "tier": MemoryTier.EPISODIC,
                "entry_id": 42, "timestamp": float("nan"),
                "metadata": ["not", "a", "dict"]})()]
    router.register_source("a", MemoryTier.EPISODIC, Src())
    results = router.route("x")
    assert len(results) == 1
    assert results[0].content == ""
    assert results[0].metadata == {}
    json.dumps(results[0].to_dict())


def test_router_error_redacted():
    router = RetrievalRouter()

    class Bad:
        def retrieve(self, q, k):
            raise RuntimeError("password is hunter2x")
    router.register_source("bad", MemoryTier.EPISODIC, Bad())
    assert router.route("x") == []
    assert "hunter2x" not in str(router.last_errors)


def test_sink_explicit_false_is_failure():
    class Backend:
        def record_episode(self, episode):
            return False
    sink = MemorySink(Backend())
    assert sink.record_episode({}) is False
    assert sink.last_error
    empty = MemorySink(None)
    assert empty.record_episode({}) is False
    assert empty.last_error


def test_sink_error_redacted():
    class Backend:
        def record_episode(self, episode):
            raise RuntimeError("password is hunter2x")
    sink = MemorySink(Backend())
    assert sink.record_episode({}) is False
    assert "hunter2x" not in sink.last_error


# ---- event store -----------------------------------------------------

def test_event_replay_skips_torn_line_and_counts(tmp_path):
    store = EventStore(str(tmp_path / "ev.jsonl"))
    store.append(make_event("t", "s", 1))
    with open(tmp_path / "ev.jsonl", "a", encoding="utf-8") as fh:
        fh.write('{"id": "torn"')
    store.append(make_event("t", "s", 2))
    assert [e.logical_time for e in store.replay()] == [1, 2]
    assert store.last_replay_skipped == 1


def test_event_replay_dedupes_and_rejects_tampered(tmp_path):
    store = EventStore(str(tmp_path / "ev.jsonl"))
    event = make_event("t", "s", 1, payload={"a": 1})
    store.append(event)
    store.append(event)
    tampered = make_event("t", "s", 2, payload={"a": 1})
    row = tampered.to_dict()
    row["payload"] = {"a": 999}
    with open(tmp_path / "ev.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")
    replayed = list(store.replay())
    assert [e.logical_time for e in replayed] == [1]
    assert store.last_replay_skipped == 2


def test_event_append_rejects_nan_payload(tmp_path):
    store = EventStore(str(tmp_path / "ev.jsonl"))
    with pytest.raises(ValueError):
        store.append(make_event("t", "s", 1,
                                payload={"x": float("nan")}))
    assert list(store.replay()) == []


def test_checkpoint_latest_by_logical_time_not_mtime(tmp_path):
    import os
    import time
    store = EventStore(str(tmp_path / "ev.jsonl"))
    old = store.checkpoint({"n": 1}, at_logical_time=1)
    new = store.checkpoint({"n": 2}, at_logical_time=2)
    future = time.time() + 10000
    os.utime(old, (future, future))
    assert store.latest_checkpoint() == new
    state, logical = store.load_checkpoint(new)
    assert state == {"n": 2} and logical == 2


def test_load_checkpoint_rejects_bad_shapes(tmp_path):
    store = EventStore(str(tmp_path / "ev.jsonl"))
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"state": [1], "logical_time": 1}), encoding="utf-8")
    with pytest.raises(ValueError):
        store.load_checkpoint(str(bad))
    bad.write_text(json.dumps({"state": {}, "logical_time": True}), encoding="utf-8")
    with pytest.raises(ValueError):
        store.load_checkpoint(str(bad))
