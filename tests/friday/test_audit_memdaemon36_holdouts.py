"""memdaemon36 holdouts: residual strict-bool / fabricated-success /
truncation / huge-int / secret / duplicate-execution defects in
memory, memory_brain, memory_import, daemon, cloudqueue.

VM/fakes only. Each test fails on base c7ad906.
"""
import json
import logging
import time
from types import SimpleNamespace

import pytest

SECRET = "sk-live-9f8e7d6c5b4a3210fedcba98"


# --------------------------------------------------------------- memory


def _candidate(payload):
    return SimpleNamespace(payload=payload, logical_time=0, id="e1")


def test_procedural_corrupt_success_count_not_proven(tmp_path):
    from friday.memory.procedural import ActionPattern, ProceduralMemory
    assert ActionPattern(
        action_type="open", target_description="app",
        context_hash="h", steps=["s"],
        success_count="false").success_count == 0
    pm = ProceduralMemory(str(tmp_path / "p.json"))
    pm.record_success(ActionPattern(
        action_type="open", target_description="app",
        context_hash="h", steps=["step one"], success_count=0))
    assert pm.suggest_strategy("open", "h") == ["step one"]


def test_procedural_overlong_steps_not_suggested_truncated(tmp_path):
    from friday.memory.interfaces import MemoryEntry, MemoryTier
    from friday.memory.procedural import ProceduralMemory
    pm = ProceduralMemory(str(tmp_path / "p.json"))
    pm._store.store(MemoryEntry(
        content="Pattern: open on app (3 successes)",
        tier=MemoryTier.PROCEDURAL, tags=["pattern"],
        metadata={"action_type": "open", "context_hash": "h",
                  "success_count": 3,
                  "steps": [f"step {i}" for i in range(250)]}))
    assert pm.suggest_strategy("open", "h") is None


def test_semantic_preferences_exclude_invalid_and_reinvalidate(tmp_path):
    from friday.memory.semantic import Fact, SemanticMemory
    sm = SemanticMemory(str(tmp_path / "s.json"))
    sm.add_fact(Fact(content="user prefers dark mode",
                          category="preference"))
    assert sm.invalidate("dark mode") is True
    assert sm.get_user_preferences() == []
    # Corrupt invalid_at must not make a fact immortal-valid.
    sm.add_fact(Fact(content="user prefers light mode",
                          category="preference"))
    for entry in sm._store.list_recent(limit=10):
        if "light" in entry.content:
            entry.metadata["invalid_at"] = "false"
            sm._store.update(entry)
    assert sm.invalidate("light mode") is True
    assert sm.get_user_preferences() == []


def test_preference_superseded_not_current(tmp_path):
    from friday.memory.preference_memory import PreferenceMemory
    pm = PreferenceMemory(str(tmp_path / "pref.json"))
    pm.record_preference("browser", "chrome")
    pm.record_preference("editor", "code", superseded_by="ide")
    assert pm.get("editor") is None
    assert [r.key for r in pm.all()] == ["browser"]
    assert pm.retrieve("editor code") == []


def test_failure_missing_recoverable_not_fabricated(tmp_path):
    from friday.memory.failure_memory import FailureMemory
    from friday.memory.interfaces import MemoryEntry, MemoryTier
    fm = FailureMemory(str(tmp_path / "f.json"))
    record = fm._entry_to_record(MemoryEntry(
        content="failure: x", tier=MemoryTier.FAILURE,
        metadata={"requirement": "x", "severity": "false"}))
    assert record.recoverable is False
    assert record.severity == 0


def test_attach_twice_subscribes_once(tmp_path):
    from friday.memory.capability_memory import CapabilityMemory
    from friday.memory.failure_memory import FailureMemory
    subs = []
    kernel = SimpleNamespace(
        subscribe=lambda topic, fn: subs.append(topic))
    cm = CapabilityMemory(str(tmp_path / "c.json"))
    cm.attach(kernel)
    cm.attach(kernel)
    fm = FailureMemory(str(tmp_path / "f.json"))
    fm.attach(kernel)
    fm.attach(kernel)
    assert subs.count("competence.updated") == 1
    assert subs.count("verification.completed") == 1
    assert subs.count("recovery.proposed") == 1


def test_router_tier_generator_bounded_and_source_cap():
    from friday.memory.interfaces import MemoryTier
    from friday.memory.retrieval_router import RetrievalRouter
    router = RetrievalRouter()
    src = SimpleNamespace(retrieve=lambda q, k: [])
    router.register_source("s", MemoryTier.SEMANTIC, src)

    def tiers():
        for _ in range(5000):
            yield MemoryTier.SEMANTIC
    assert router.route("q", tiers=tiers()) == []
    with pytest.raises(ValueError):
        for i in range(300):
            router.register_source(f"s{i}", MemoryTier.SEMANTIC, src)
    assert router.source_count <= 200


def test_working_context_url_path_token_and_turn_truncation():
    from friday.memory.working import WorkingMemory
    wm = WorkingMemory()
    wm.add_turn("u" * 9000, "ok")
    wm.add_state_snapshot({
        "window": "Browser",
        "browser_url": f"https://example.com/reset/{SECRET}/done"})
    ctx = wm.get_context_for_llm()
    assert SECRET not in ctx
    assert "[truncated]" in ctx
    assert len(ctx) < 6000


def test_store_load_screens_metadata_tags_id(tmp_path):
    from friday.memory.stores import JSONFileStore
    path = tmp_path / "m.json"
    path.write_text(json.dumps([{
        "content": "ordinary note", "tier": "semantic",
        "timestamp": 1, "relevance_score": 0,
        "tags": [f"password={SECRET}"],
        "metadata": {"note": f"api_key={SECRET}"},
        "entry_id": f"password={SECRET}", "expires_at": None}]), encoding="utf-8")
    store = JSONFileStore(str(path))
    assert SECRET not in json.dumps(
        [e.metadata for e in store.list_recent(limit=5)])
    assert SECRET not in json.dumps(
        [e.tags for e in store.list_recent(limit=5)])
    assert SECRET not in json.dumps(
        [e.entry_id for e in store.list_recent(limit=5)])


def test_upsert_matching_string_false_drops_nothing(tmp_path):
    from friday.memory.interfaces import MemoryEntry, MemoryTier
    from friday.memory.stores import JSONFileStore
    store = JSONFileStore(str(tmp_path / "m.json"))
    store.store(MemoryEntry(content="keep me", tier=MemoryTier.SEMANTIC))
    store.upsert_matching(
        MemoryEntry(content="new note", tier=MemoryTier.SEMANTIC),
        lambda e: "false")
    contents = [e.content for e in store.list_recent(limit=5)]
    assert "keep me" in contents and "new note" in contents


def test_interfaces_bool_bounds_and_error_note_prefix():
    from friday.memory.interfaces import error_note, finite_float, safe_count
    assert finite_float(5.0, 0.0, lo=True) == 5.0
    assert safe_count(3, 0, cap=True) == 0
    assert safe_count(3, 0, cap="5") == 0
    note = error_note(RuntimeError("boom"), f"password={SECRET}" * 50)
    assert SECRET not in note and len(note) <= 450


# ---------------------------------------------------------- memory_brain
def _brain(tmp_path, **kw):
    from friday.memory_brain import MemoryBrain
    return MemoryBrain(tmp_path, **kw)


def test_brain_apply_and_decide_core_block_strict_approval(tmp_path):
    b = _brain(tmp_path)
    out = b.apply_core_block("identity", "Name: Alex", approved="false")
    assert out["status"] == "needs_approval"
    proposal = b.propose_core_block("identity", "Name: Alex")
    out = b.decide_core_block(proposal["id"], approved="false")
    assert out["status"] != "applied"
    assert b.core_context()["blocks"] == []
    # Unknown approval leaves the proposal decidable.
    out = b.decide_core_block(proposal["id"], approved=True)
    assert out["status"] == "applied"


def test_brain_core_block_overlong_not_truncated(tmp_path):
    b = _brain(tmp_path)
    out = b.apply_core_block("identity", "x" * 5000, approved=True)
    assert out["status"] == "rejected"
    assert b.core_context()["blocks"] == []


def test_brain_recall_include_flags_strict(tmp_path):
    now = [1_700_000_000.0]
    b = _brain(tmp_path, clock=lambda: now[0])
    b.remember("temporary parking spot is B2", subject="car",
               predicate="parked at", ttl_s=60)
    b.remember("maybe user moves to Lisbon someday",
               modality="hypothetical")
    now[0] += 3600
    stale = b.recall("car parked", include_stale="false")["items"]
    assert not any("B2" in i["text"] for i in stale)
    hypo = b.recall("Lisbon moves", include_hypothetical="false")["items"]
    assert not any("Lisbon" in i["text"] for i in hypo)


def test_brain_revalidate_unknown_confirmation_no_mutation(tmp_path):
    b = _brain(tmp_path)
    item = b.remember("user likes filter coffee")
    out = b.revalidate(item["id"], confirmed="false",
                       new_text="user likes tea now")
    assert out["status"] not in ("expired", "superseded_with_new",
                                 "confirmed_fresh")
    assert any("filter coffee" in i["text"]
               for i in b.recall("filter coffee")["items"])
    assert not any("tea now" in i["text"]
                   for i in b.recall("tea now")["items"])


def test_brain_remember_overlong_rejected_not_truncated(tmp_path):
    b = _brain(tmp_path)
    out = b.remember("alpha " * 10000)
    assert out["status"] == "rejected"
    assert b.counts()["by_tier_domain"] == {}


# --------------------------------------------------------- memory_import
def test_observer_excluded_beyond_cap_refuses():
    from friday.memory_import.observer import plan_observation
    excluded = [f"chat {i}" for i in range(10000)] + ["secret chat"]
    plan = plan_observation(
        messaging_enabled=True, learning_enabled=True,
        risk_accepted=True,
        changed_chats=["secret chat"], excluded_chats=excluded)
    assert plan.allowed is False


def test_import_search_error_not_empty(tmp_path):
    from friday.memory_import import MemoryImportStore
    store = MemoryImportStore(tmp_path)
    store._conn.execute("DROP TABLE messages_fts")
    store._conn.commit()
    with pytest.raises(RuntimeError):
        store.search("anything")


def test_import_review_approve_supersedes_pending_siblings(tmp_path):
    from friday.memory_import import MemoryImportStore
    store = MemoryImportStore(tmp_path)
    for fid, status in (("a", "contested"), ("b", "candidate"),
                        ("c", "review")):
        store._conn.execute(
            "INSERT INTO candidate_facts VALUES "
            "(?,?,?,?,?,?,?,?,?)",
            (fid, 0, "user", "lives in", f"City {fid}", status,
             "", "", f"hash-{fid}"))
    store._conn.commit()
    assert store.review_candidate("a", "approve")["status"] == "approved"
    rows = dict(store._conn.execute(
        "SELECT id,status FROM candidate_facts").fetchall())
    assert rows == {"a": "approved", "b": "superseded",
                    "c": "superseded"}


def test_import_forget_no_match_blocks_reimport(tmp_path):
    from friday.memory_import import MemoryImportStore
    from friday.memory_import.parsers import (
        CanonicalConversation, CanonicalMessage, ParseResult)
    store = MemoryImportStore(tmp_path)
    out = store.forget(source="whatsapp", title="Secret Chat")
    assert out["tombstoned"] is True
    parsed = ParseResult(
        source="whatsapp", fingerprint="x",
        conversations=[CanonicalConversation(
            provider_conv_id="c1", title="Secret Chat",
            messages=[CanonicalMessage(
                provider_msg_id="m1", role="other",
                text="uniquetokenzz hello", ts=1700000000,
                sender="A")])])
    store.import_parsed(parsed)
    assert store.search("uniquetokenzz") == []


def test_knowledge_confirm_merge_remaps_suggestions(tmp_path):
    from friday.memory_import.knowledge import PeopleKnowledge
    pk = PeopleKnowledge(tmp_path)
    for pid, name in (("p1", "Alex"), ("p2", "Alex"), ("p3", "Alex")):
        pk._conn.execute("INSERT INTO people VALUES (?,?,?)",
                         (pid, name, 0))
    for sid, a, b in (("s1", "p1", "p2"), ("s2", "p2", "p3"),
                      ("s3", "p1", "p3")):
        pk._conn.execute(
            "INSERT INTO merge_suggestions VALUES (?,?,?,?,'pending')",
            (sid, a, b, "same name"))
    pk._conn.commit()
    assert pk.confirm_merge("s1") is True
    pending = pk.people()["merge_suggestions"]
    assert all("p2" not in (s["person_a"], s["person_b"])
               for s in pending)
    # Remapped s2 (p1-p3) may confirm; s3 then points at the
    # deleted p3 and must refuse instead of moving identities.
    assert pk.confirm_merge("s2") is True
    assert pk.confirm_merge("s3") is False


def test_parsers_preview_huge_timestamp():
    from friday.memory_import.parsers import (
        CanonicalConversation, CanonicalMessage, ParseResult)
    result = ParseResult(
        source="whatsapp", fingerprint="x",
        conversations=[CanonicalConversation(
            title="Chat", provider_conv_id="c1",
            messages=[CanonicalMessage(
                provider_msg_id="m1", role="other", sender="A", text="hi",
                ts=1700000000)])])
    result.conversations[0].messages[0].ts = 10 ** 400
    preview = result.preview()
    assert preview["date_range"] == []


# --------------------------------------------------------------- daemon
def test_supervisor_huge_int_clock_typed_error():
    from friday.daemon.supervisor import _finite_clock
    with pytest.raises(RuntimeError):
        _finite_clock(lambda: 10 ** 400)


def test_supervisor_false_result_is_failure():
    from friday.daemon.supervisor import LoopSupervisor
    sup = LoopSupervisor(sleeper=lambda s: sup.stop())
    loop = sup.add("job", lambda: False, 0.05)
    sup.start(first_tick_delay=False)
    deadline = time.time() + 5
    while time.time() < deadline and not loop.last_error:
        time.sleep(0.01)
    sup.stop()
    assert loop.last_error
    assert loop.failures >= 1 or loop.state in ("backoff", "tripped",
                                                "stopped")


def test_supervisor_reset_tripped_never_started_stays_stopped():
    from friday.daemon.supervisor import LoopSupervisor
    ran = []
    sup = LoopSupervisor()
    loop = sup.add("job", lambda: ran.append(1), 0.05)
    loop.state = "tripped"
    assert sup.reset_tripped() == ["job"]
    time.sleep(0.15)
    assert ran == [] and not sup.running


def test_autostart_install_empty_or_disabled_verify_not_installed(tmp_path):
    from friday.daemon.autostart import (
        AutostartManager, default_spec)
    for verify_out in ("", "TaskName: JARVIS\nStatus: Disabled\n"):
        calls = []

        def runner(argv, verify_out=verify_out):
            calls.append(argv)
            return (0, "SUCCESS") if "/Create" in argv \
                else (0, verify_out)
        manager = AutostartManager(runner=runner, platform_name="win32")
        result = manager.install(default_spec(tmp_path),
                                 tmp_path / "task.xml")
        assert result["installed"] is False


def test_daemon_start_unknown_acquire_lock_refuses(tmp_path):
    from friday.daemon.core import JarvisDaemon
    panel = SimpleNamespace(profile_dir=str(tmp_path), paused=False)
    daemon = JarvisDaemon(panel, state_dir=tmp_path / "daemon")
    with pytest.raises(ValueError):
        daemon.start(acquire_lock="false")
    assert not daemon.running


def test_daemon_kill_kills_beyond_first_thousand(tmp_path):
    from friday.daemon.core import JarvisDaemon
    tasks = {str(i): SimpleNamespace(
        id=str(i), status="running", result="") for i in range(1005)}
    panel = SimpleNamespace(
        profile_dir=str(tmp_path), paused=False, tasks=tasks,
        approvals={}, scheduler=SimpleNamespace(list=lambda: []),
        kill=SimpleNamespace(trip=lambda: None, tripped=True),
        task_ledger=SimpleNamespace(record=lambda *a: None),
        orb_state=None)
    daemon = JarvisDaemon(panel, state_dir=tmp_path / "daemon")
    daemon.kill()
    assert all(t.status == "killed" for t in tasks.values())


def test_daemon_safe_value_secret_key_variants_and_truncation():
    from friday.daemon.core import _safe_value
    out = _safe_value({"accessKey": SECRET, "auth": SECRET,
                       "bearer": SECRET, "author": "Alex"})
    assert SECRET not in json.dumps(out)
    assert out["author"] == "Alex"
    listed = _safe_value(list(range(100)))
    assert "[truncated]" in listed
    mapped = _safe_value({f"k{i}": i for i in range(100)})
    assert mapped.get("_truncated") is True


def test_daemon_status_approvals_uncapped_tasks_unknown(tmp_path):
    from friday.daemon.core import JarvisDaemon
    approvals = {str(i): SimpleNamespace(status="pending")
                 for i in range(10005)}
    tasks = {str(i): SimpleNamespace(status="running")
             for i in range(10005)}
    panel = SimpleNamespace(
        profile_dir=str(tmp_path), paused=False, tasks=tasks,
        approvals=approvals,
        scheduler=SimpleNamespace(list=lambda: []),
        kill=SimpleNamespace(tripped=False), orb_state=None)
    daemon = JarvisDaemon(panel, state_dir=tmp_path / "daemon")
    status = daemon.status()
    assert status["pending_approvals"] == 10005
    assert status["active_tasks"] is None


def test_logs_foreign_handler_marker_string_false_kept(tmp_path):
    from friday.daemon.logs import setup_daemon_logging
    logger = logging.getLogger("jarvis.daemon")
    foreign = logging.NullHandler()
    foreign._jarvis_daemon_log = "false"
    logger.addHandler(foreign)
    try:
        setup_daemon_logging(tmp_path)
        assert foreign in logger.handlers
    finally:
        logger.removeHandler(foreign)
        foreign.close()


def test_lock_held_false_after_external_close(tmp_path):
    from friday.daemon.lock import SingleInstanceLock
    lock = SingleInstanceLock(tmp_path / "daemon.lock")
    lock.acquire()
    lock._fh.close()
    assert lock.held is False
    lock._fh = None


# ----------------------------------------------------------- cloudqueue
def _queue(tmp_path, clock=None):
    from friday.cloudqueue.core import LocalQueue
    return LocalQueue(tmp_path, clock=clock or time.time)


def test_cloudqueue_stale_claim_token_cannot_complete(tmp_path):
    from friday.cloudqueue.core import QueueError
    now = [1_700_000_000.0]
    q = _queue(tmp_path, clock=lambda: now[0])
    q.enqueue("do thing", kind="gui", idempotency_key="k1")
    first = q.claim_ready_gui()[0]
    assert first.claim_token
    now[0] += 1000  # lease expires, reclaimed by second executor
    second = q.claim_ready_gui()[0]
    assert second.claim_token != first.claim_token
    with pytest.raises(QueueError):
        q.complete("k1", "stale result", claim_token=first.claim_token)
    with pytest.raises(QueueError):
        q.fail("k1", "stale failure", claim_token=first.claim_token)
    done = q.complete("k1", "real result",
                      claim_token=second.claim_token)
    assert done.status == "done" and done.result == "real result"


def test_cloudqueue_status_view_corrupt_secret_fields_redacted(tmp_path):
    q = _queue(tmp_path)
    q.enqueue("ordinary goal", kind="gui", idempotency_key="k1")
    q._conn.execute(
        "UPDATE tasks SET goal=?, payload=?, prepared_result=?, "
        "result=? WHERE key='k1'",
        (f"password={SECRET}", json.dumps({"note": f"api_key={SECRET}"}),
         f"token={SECRET}", f"secret={SECRET}"))
    q._conn.commit()
    assert SECRET not in json.dumps(q.status_view())
