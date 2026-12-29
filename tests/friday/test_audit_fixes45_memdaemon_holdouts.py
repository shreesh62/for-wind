"""memdaemon45 holdouts: smallest-residual audit.

VM/fakes only. Each test fails on base 7df0951.
"""
import json
import time
from pathlib import Path
from types import SimpleNamespace


SECRET = "hunter2secretvalue"


def _daemon(tmp_path, **over):
    from friday.daemon.core import JarvisDaemon
    panel = SimpleNamespace(
        profile_dir=str(tmp_path), paused=False,
        kill=SimpleNamespace(tripped=False,
                             trip=lambda: False,
                             reset=lambda: None),
        scheduler=SimpleNamespace(
            run_due=lambda: [{"job": "j", "status": "failed",
                              "error": "x"}],
            notifications=lambda unread_only=True: [],
            add_notification=lambda t, b: False,
            list=lambda: [SimpleNamespace(kind="cron",
                                          next_run=1)] * 10001),
        tasks={}, approvals={},
        orb_state=SimpleNamespace(value="idle"),
        heartbeat=SimpleNamespace(beat=lambda: None),
        progress=None, voice_loop=None, daemon=None)
    for key, value in over.items():
        setattr(panel, key, value)
    return JarvisDaemon(panel, state_dir=Path(tmp_path) / "daemon")


# ------------------------------------------------ explicit failure


def test_supervisor_dict_failure_tick_trips_breaker():
    from friday.daemon.supervisor import (
        LoopSupervisor, RestartPolicy)
    sup = LoopSupervisor()
    loop = sup.add(
        "x", lambda: {"ok": False, "error": "boom"}, 0.05,
        policy=RestartPolicy(initial_backoff_s=0.01,
                             max_backoff_s=0.01, max_restarts=1,
                             window_s=60))
    sup.start(first_tick_delay=False)
    deadline = time.time() + 5
    while time.time() < deadline and loop.state != "tripped":
        time.sleep(0.02)
    sup.stop()
    assert loop.state == "tripped"
    assert loop.failures >= 1


def test_supervisor_mutated_interval_revalidated():
    from friday.daemon.supervisor import LoopSupervisor
    calls = []
    sup = LoopSupervisor()
    loop = sup.add("x", lambda: calls.append(1), 60)
    loop.interval_s = float("nan")
    loop.policy.max_restarts = "corrupt"
    sup.start(first_tick_delay=False)
    deadline = time.time() + 5
    while time.time() < deadline and not calls:
        time.sleep(0.02)
    time.sleep(0.15)
    sup.stop()
    # Sanitised to the 60s default: one tick, no busy-spin.
    assert len(calls) == 1
    assert loop.interval_s == 60.0


def test_daemon_kill_trip_refusal_not_killed_event(tmp_path):
    daemon = _daemon(tmp_path)
    status = daemon.kill()
    assert status["killed"] is False
    assert daemon.events[-1]["event"] == "kill_failed"


def test_daemon_notify_and_scheduler_failure_honest(tmp_path):
    from friday.daemon.core import _NOTIFY_FAILED
    daemon = _daemon(tmp_path)
    assert daemon._notify_once("t", "b") is _NOTIFY_FAILED
    daemon._scheduler_tick()
    assert "scheduler" in daemon._tick_errors


def test_daemon_cloud_duplicate_and_ok_false_and_settle(tmp_path):
    daemon = _daemon(tmp_path)
    daemon.panel.kill.tripped = False
    submits, settled = [], []
    daemon.panel.conversation = SimpleNamespace(
        submit_task=lambda goal: (
            submits.append(goal),
            {"id": "1", "status": "completed", "ok": False,
             "error": "boom"})[1])
    queue = SimpleNamespace(
        claim_ready_gui=lambda allow_local: [
            SimpleNamespace(goal="g", idempotency_key="k1"),
            SimpleNamespace(goal="g", idempotency_key="k1")],
        complete=lambda k, v: settled.append(("complete", k)),
        fail=lambda k, v: (settled.append(("fail", k)), False)[1])
    claimed = daemon._claim_cloud_tasks(queue)
    assert submits == ["g"]            # duplicate submitted once
    assert settled == [("fail", "k1")]  # ok:False never completes
    assert claimed[0]["status"] == "settle_error"
    assert claimed[1]["status"] == "duplicate"


def test_daemon_maintenance_step_failure_and_jobs_unknown(tmp_path):
    daemon = _daemon(tmp_path)
    daemon.panel.kill.tripped = False
    daemon._idle_decision = lambda: {"defer": False, "reasons": []}
    daemon.panel.memory_brain = SimpleNamespace(
        sleep_consolidate=lambda: {"ok": False, "error": "x"},
        due_prospective=lambda: [])
    daemon.panel.hardening = None
    daemon.panel.lifecycle_poller = None
    daemon.panel.cloud_queue = None
    daemon.panel.cloud_client = None
    daemon.panel.agents = None
    daemon._sync_memory_state = lambda: {"ok": True}
    daemon._maintenance_tick()
    assert "maintenance" in daemon._tick_errors
    status = daemon.status()
    assert status["jobs"] is None  # >10000: unknown, not exact
    assert status["degraded_reasons_truncated"] is False


def test_daemon_resume_duplicate_and_failure_not_counted(tmp_path):
    daemon = _daemon(tmp_path)
    daemon.panel.agents = SimpleNamespace(
        store=SimpleNamespace(incomplete=lambda: [
            {"id": "a", "stage": "plan", "state": {},
             "identity_match": True}]),
        resume_incomplete=lambda: _async_results())
    out = daemon._resume_agents()
    assert out["resumed"] == 1  # dup id once, ok:False excluded


async def _async_results():
    return [{"id": "a", "status": "resumed"},
            {"id": "a", "status": "resumed"},
            {"id": "b", "status": "completed", "ok": False}]


def test_autostart_installed_beside_error_exits_1(
        tmp_path, monkeypatch, capsys):
    import friday.daemon.autostart as autostart
    from friday.daemon.__main__ import main
    monkeypatch.setattr(
        autostart, "AutostartManager",
        lambda: SimpleNamespace(
            install=lambda spec, path: {
                "installed": True, "ok": False,
                "error": f"password={SECRET}"}))
    monkeypatch.setattr(
        autostart, "default_spec",
        lambda root, profile_dir=None: object())
    code = main(["install-autostart", "--root", str(tmp_path),
                 "--profile-dir", str(tmp_path)])
    assert code == 1
    assert SECRET not in capsys.readouterr().out


# ------------------------------------------------ secrets/truncation
def test_preview_redacts_titles_and_bounds_lists():
    from friday.memory_import.parsers import (
        CanonicalConversation, CanonicalMessage, ParseResult)
    result = ParseResult(
        "chatgpt", "fp",
        [CanonicalConversation(
            "c", f"password={SECRET}",
            [CanonicalMessage("m", "user", "x")])],
        skipped=[f"password={SECRET}"] * 60)
    preview = result.preview()
    assert SECRET not in json.dumps(preview)
    assert preview["skipped_truncated"] is True
    assert len(preview["skipped"]) == 50


def test_clipped_message_flagged_and_not_memory_bearing():
    from friday.memory_import.parsers import parse_jsonl
    result = parse_jsonl(json.dumps(
        {"role": "user", "content": "x" * 300000}))
    message = result.conversations[0].messages[0]
    assert len(message.text) == 200000
    assert message.truncated is True
    assert message.memory_bearing is False
    assert result.preview()["messages_truncated"] == 1


def test_duplicate_json_keys_and_nan_refused():
    from friday.memory_import.parsers import parse_bytes
    dup = parse_bytes(
        b'[{"role":"user","content":"first","content":"second"}]',
        "x.json")
    assert dup.source == "unknown"
    assert dup.quarantined
    nan = parse_bytes(
        b'{"turns":[{"role":"user","content":"hi",'
        b'"created_at":NaN}]}', "x.json")
    assert nan.source == "unknown"
    assert nan.quarantined


def test_future_and_negative_timestamps_clamped():
    from friday.memory_import.parsers import _parse_ts
    assert _parse_ts(time.time() + 10 ** 9) <= time.time() + 300
    assert _parse_ts(-10 ** 12) == 0.0
    assert _parse_ts("2999-01-01T00:00:00Z") <= time.time() + 300


def test_clean_metadata_redacts_values_and_key_collisions():
    from friday.memory.interfaces import clean_metadata
    cleaned = clean_metadata({"note": f"password={SECRET}"})
    assert SECRET not in json.dumps(cleaned)
    collided = clean_metadata({"a" * 201 + "X": 1,
                               "a" * 201 + "Y": 2})
    assert sorted(collided.values()) == [1, 2]


def test_store_nested_metadata_copy_and_expired_count(tmp_path):
    from friday.memory.interfaces import MemoryEntry, MemoryTier
    from friday.memory.stores import JSONFileStore
    store = JSONFileStore(str(tmp_path / "m.json"))
    entry_id = store.store(MemoryEntry(
        "hello world", MemoryTier.SEMANTIC,
        metadata={"nested": {"items": [1]}}))
    got = store.get_by_id(entry_id)
    got.metadata["nested"]["items"].append(999)
    assert store.get_by_id(entry_id).metadata == {
        "nested": {"items": [1]}}
    store.store(MemoryEntry("old", MemoryTier.SEMANTIC,
                            expires_at=1.0))
    assert store.count() == 1


# ------------------------------------------------ import store/knowledge
def _parsed(text, title="Chat", ts=1000):
    from friday.memory_import.parsers import (
        CanonicalConversation, CanonicalMessage, ParseResult)
    return ParseResult("chatgpt", "fp", [CanonicalConversation(
        "c1", title, [CanonicalMessage("m1", "user", text, ts=ts)])])


def test_superseded_message_facts_die(tmp_path):
    from friday.memory_import.store import MemoryImportStore
    store = MemoryImportStore(tmp_path)
    store.import_parsed(_parsed("my name is Alice Example"))
    assert [c["value"] for c in store.candidates()] == [
        "Alice Example"]
    store.import_parsed(_parsed("my name is Bob Example"))
    values = [c["value"] for c in store.candidates()]
    assert values == ["Bob Example"]


def test_forget_nothing_matched_not_erasure_complete(tmp_path):
    from friday.memory_import.store import MemoryImportStore
    store = MemoryImportStore(tmp_path)
    out = store.forget(source="nope")
    assert out["tombstoned"] is False
    assert out["erasure_complete"] is False
    assert store.search(["alice"]) == []
    assert store.candidates(status=123) == []
    assert store.review_candidate(123, "approve") == {
        "status": "not_found"}


def test_import_future_ts_and_provenance_bounded(tmp_path):
    from friday.memory_import.store import MemoryImportStore
    store = MemoryImportStore(tmp_path)
    store.import_parsed(_parsed(
        "my name is Alice Example", title="T" * 100000,
        ts=time.time() + 10 ** 9))
    row = store._conn.execute(
        "SELECT ts FROM source_messages").fetchone()
    assert row[0] <= time.time() + 300
    assert len(store.candidates()[0]["provenance"]) < 300
    view = store.status_view()
    assert view["review_queue_truncated"] is False


def test_knowledge_redacts_identity_and_reattributes_edit(tmp_path):
    from friday.memory_import.knowledge import PeopleKnowledge
    from friday.memory_import.parsers import (
        CanonicalConversation, CanonicalMessage)
    knowledge = PeopleKnowledge(tmp_path)
    conv = CanonicalConversation(
        "c", f"password={SECRET}",
        [CanonicalMessage("m1", "other", "hello world", ts=1000,
                          sender=f"token={SECRET}")], kind="dm")
    knowledge.import_conversation(conv, "whatsapp", consent=True)
    row = knowledge._conn.execute(
        "SELECT speaker,audience,chat_title FROM told_whom"
    ).fetchone()
    assert all(SECRET not in str(value) for value in row)
    people = knowledge._conn.execute(
        "SELECT display_name FROM people").fetchall()
    assert all(SECRET not in str(r[0]) for r in people)
    edited = CanonicalConversation(
        "c", f"password={SECRET}",
        [CanonicalMessage("m1", "other", "different claim",
                          ts=2000, sender="Mallory")], kind="dm")
    knowledge.import_conversation(edited, "whatsapp", consent=True)
    told = knowledge.told_whom()
    assert told[0]["speaker"] == "Mallory"
    assert told[0]["claim"] == "different claim"


def test_knowledge_forget_person_and_platform_both(tmp_path):
    from friday.memory_import.knowledge import PeopleKnowledge
    from friday.memory_import.parsers import (
        CanonicalConversation, CanonicalMessage)
    knowledge = PeopleKnowledge(tmp_path)
    conv = CanonicalConversation(
        "c", "Chat",
        [CanonicalMessage("m1", "other", "hello world", ts=1000,
                          sender="Alice")], kind="dm")
    knowledge.import_conversation(conv, "whatsapp", consent=True)
    out = knowledge.forget(person="Nobody", platform="whatsapp")
    assert out["deleted"] == 1
    assert knowledge.told_whom() == []
