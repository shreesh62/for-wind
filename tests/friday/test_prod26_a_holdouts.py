"""prod26-a holdouts: boot/state final-output audit.

Next ring after prod25 (UTF-16/32-BOM log, memory heal,
inert notices), reproduced on cb9e516d first:
(1) BOM-less UTF-32LE/BE (editor save without BOM) was
    invisible to the UTF-16 NUL-parity sniff: the event
    log replayed zero events and appends fused UTF-8
    into it; memory/toast/profile/checkpoint state
    quarantined as corrupt; the task ledger refused
    appends as a corrupt tail forever.
(2) A memory row carrying a lone surrogate (JSON
    \\ud800 escape) in content/tags/metadata/id loaded
    clean with no quarantine, then wedged every later
    whole-file save with a raw UnicodeEncodeError.
    Whitespace-only content was the same phantom as
    prod25's content-less row, with padding.
(3) Profile validate() passed lone surrogates in
    identity/settings/standing rules and save() crashed
    raw mid-write; scheduler create did the same into
    SQLite; the task ledger persisted \\ud800 escapes
    that crash ensure_ascii=False surfaces (its audit
    twin was already inert).

Plus unseen restart shapes: real panel+kernel boot over
a BOM-less UTF-32 log/profile with a surrogate memory
row, exactly-once heal, offline honest.

Synthetic tmp data only; voice off, no PC, no sends,
no secrets.
"""
from __future__ import annotations

import json

import pytest


@pytest.fixture(autouse=True)
def _local_env(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_NO_SURFACE", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("JARVIS_PROFILE_DIR", raising=False)
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def _event(eid, logical, goal="hi"):
    from friday.events.event import Event
    return Event(id=eid, logical_time=logical,
                 wall_time=1700000000.0 + logical,
                 event_type="goal_submitted", source="test",
                 payload={"goal": goal})


def _utf8_log(tmp_path, name="seed.jsonl"):
    from friday.events.store import EventStore
    path = tmp_path / name
    store = EventStore(str(path))
    store.append(_event("e1", 1))
    store.append(_event("e2", 2, "yo"))
    return path.read_bytes()


@pytest.mark.parametrize("codec", ["utf-32-le", "utf-32-be"])
def test_bomless_utf32_log_replays_and_transcodes(
        tmp_path, codec):
    from friday.events.store import EventStore
    raw = _utf8_log(tmp_path)
    path = tmp_path / "events.jsonl"
    path.write_bytes(raw.decode().encode(codec))
    store = EventStore(str(path))
    assert [e.id for e in store.replay()] == ["e1", "e2"]
    assert store.last_replay_skipped == 0
    assert store.scan_corrupt() == 0
    store.append(_event("e3", 3))
    assert path.read_bytes().startswith(b"{")
    store2 = EventStore(str(path))
    assert [e.id for e in store2.replay()] == ["e1", "e2", "e3"]
    assert store2.scan_corrupt() == 0


def test_bomless_utf32_torn_tail_append_refuses_kept(tmp_path):
    from friday.events.store import EventStore
    raw = _utf8_log(tmp_path).decode().encode("utf-32-le")
    path = tmp_path / "events.jsonl"
    path.write_bytes(raw[:-2])
    before = path.read_bytes()
    store = EventStore(str(path))
    assert store.scan_corrupt() >= 1
    with pytest.raises(Exception):
        store.append(_event("e3", 3))
    assert path.read_bytes() == before
    assert not list(tmp_path.glob("*.transcode-*"))


def test_bomless_utf32_binary_not_guessed():
    from friday.bounded_io import sniff_utf32_nobom
    assert sniff_utf32_nobom(bytes(4096)) is None
    assert sniff_utf32_nobom(
        b"SQLite format 3\x00" + bytes(4080)) is None
    assert sniff_utf32_nobom(
        '{"a":1}'.encode("utf-16-le")) is None
    assert sniff_utf32_nobom(b'{"a":"x"}') is None
    assert sniff_utf32_nobom(
        "{}".encode("utf-32-le")) == "utf-32-le"
    assert sniff_utf32_nobom(
        "{}".encode("utf-32-be")) == "utf-32-be"


def _failure_rows(tmp_path):
    from friday.memory.failure_memory import FailureMemory
    path = tmp_path / "seed.json"
    tier = FailureMemory(store_path=str(path))
    tier.record_failure(requirement="disk full")
    return json.loads(path.read_bytes())


@pytest.mark.parametrize("shape", [
    "content", "tags", "metadata", "metadata_key", "id",
    "whitespace"])
def test_memory_unstorable_row_dropped_healed_once(
        tmp_path, shape):
    from friday.memory.failure_memory import FailureMemory
    rows = _failure_rows(tmp_path)
    bad = dict(rows[0], entry_id="bad1")
    if shape == "content":
        bad["content"] = "bad \ud800"
    elif shape == "tags":
        bad["tags"] = ["x\ud800"]
    elif shape == "metadata":
        bad["metadata"] = {"k": "v\ud800"}
    elif shape == "metadata_key":
        bad["metadata"] = {"k\ud800": "v"}
    elif shape == "id":
        bad["entry_id"] = "bad\ud800"
    else:
        bad["content"] = "  \n\t "
    path = tmp_path / "failure_memory.json"
    # ensure_ascii JSON: the surrogate travels as a
    # \ud800 escape, exactly as a restored file carries it.
    path.write_bytes(json.dumps(rows + [bad]).encode())
    for boot in (1, 2, 3):
        tier = FailureMemory(store_path=str(path))
        kept = list(tmp_path.glob(
            "failure_memory.json.corrupt-*"))
        assert len(kept) == 1, (boot, kept)
        if boot == 1:
            assert tier._store.quarantine_kind == "copy"
        else:
            assert not tier._store.quarantined
        assert [e.entry_id for e in tier._store._entries] \
            == [rows[0]["entry_id"]]
    # The store is not wedged: writes land and reload.
    tier.record_failure(requirement="after heal")
    tier2 = FailureMemory(store_path=str(path))
    assert len(tier2._store._entries) == 2
    json.dumps([e.content for e in tier2._store._entries],
               ensure_ascii=False).encode("utf-8")


def test_memory_live_surrogate_store_typed_refusal(tmp_path):
    from friday.memory.failure_memory import FailureMemory
    from friday.memory.interfaces import (
        MemoryEntry, MemoryTier)
    tier = FailureMemory(
        store_path=str(tmp_path / "failure_memory.json"))
    with pytest.raises(ValueError):
        tier._store.store(MemoryEntry(
            content="bad\ud800", tier=MemoryTier.WORKING))
    assert tier._store._entries == []
    tier.record_failure(requirement="still works")
    assert len(tier._store._entries) == 1


@pytest.mark.parametrize("codec", ["utf-32-le", "utf-32-be"])
def test_bomless_utf32_state_files_salvage(tmp_path, codec):
    from friday.memory.failure_memory import FailureMemory
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    from friday.toast import ToastLane
    rows = _failure_rows(tmp_path)
    mem = tmp_path / "failure_memory.json"
    mem.write_bytes(
        json.dumps(rows).encode().decode().encode(codec))
    tier = FailureMemory(store_path=str(mem))
    assert len(tier._store._entries) == 1
    assert not tier._store.quarantined
    queue = tmp_path / "deferred-toasts.json"
    queue.write_bytes(json.dumps({
        "version": 1, "entries": [["t", "b"]],
        "overflow": 0, "overflow_keys": [],
        "overflow_saturated": False,
    }).encode().decode().encode(codec))
    lane = ToastLane(queue_path=queue, paused_fn=lambda: True)
    assert lane.persistence_error == ""
    assert lane.deferred_count == 1
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    store.save(Profile(user_name="Hal",
                       autonomy_preset="limitless"))
    toml = store.profile_dir("Hal") / "profile.toml"
    toml.write_bytes(toml.read_bytes().decode().encode(codec))
    assert ProfileStore(root).load("Hal").user_name == "Hal"


def test_bomless_utf32_ledger_chain_extends(tmp_path):
    from friday.mechanisms import TaskLedger
    path = tmp_path / "ledger.jsonl"
    ledger = TaskLedger(path)
    ledger.record("a", "done", "one")
    raw = path.read_bytes()
    anchor = tmp_path / "ledger.jsonl.head.json"
    if anchor.exists():
        anchor.unlink()
    path.write_bytes(raw.decode().encode("utf-32-le"))
    ledger = TaskLedger(path)
    assert "converted to UTF-8" in ledger.recovered
    entry = ledger.record("b", "done", "two")
    assert entry["prev"]
    assert ledger.verify() is True
    assert path.read_bytes().startswith(b"{")


def test_ledger_surrogate_text_inert_and_verifies(tmp_path):
    from friday.mechanisms import TaskLedger
    path = tmp_path / "ledger.jsonl"
    ledger = TaskLedger(path)
    entry = ledger.record(
        "t\ud800", "do\ud800ne", "bad\ud800\x1b[31m\x00")
    for value in (entry["task"], entry["status"],
                  entry["detail"]):
        assert "\ud800" not in value
        assert "\x1b" not in value and "\x00" not in value
    json.dumps(entry, ensure_ascii=False).encode("utf-8")
    assert b"\\ud800" not in path.read_bytes()
    assert ledger.verify() is True


def test_profile_surrogate_typed_refusal_no_partial(tmp_path):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    prof = Profile(user_name="Hal",
                   autonomy_preset="limitless")
    prof.settings = {"note": "bad\ud800"}
    assert any("surrogate" in p for p in prof.validate())
    with pytest.raises(ValueError):
        store.save(prof)
    assert not (root / "hal" / "profile.toml").exists()
    for field, value in (
            ("user_name", "Ha\ud800l"),
            ("wake_phrase", "hi\ud800")):
        bad = Profile(user_name="Hal",
                      autonomy_preset="limitless")
        setattr(bad, field, value)
        assert any("surrogate" in p for p in bad.validate())
    # A clean profile still saves and loads after refusal.
    store.save(Profile(user_name="Hal",
                       autonomy_preset="limitless"))
    assert store.load("Hal").user_name == "Hal"


def test_scheduler_surrogate_goal_typed_refusal(tmp_path):
    from friday.brain.scheduler import Job, Scheduler
    from friday.profile import ProfileGate
    from friday.profile.model import Profile
    now = 1_700_000_000.0
    gate = ProfileGate(Profile(
        user_name="T", autonomy_preset="limitless"))
    ran = []
    sched = Scheduler(
        tmp_path, gate,
        runner=lambda job: ran.append(job.goal)
        or {"status": "done"},
        clock=lambda: now)
    try:
        with pytest.raises(ValueError):
            sched.create(Job(goal="bad\ud800goal",
                             kind="once", run_at=now + 60))
        sched.create(Job(goal="good job", kind="once",
                         run_at=now + 60))
    finally:
        sched.close()
    sched = Scheduler(
        tmp_path, gate,
        runner=lambda job: ran.append(job.goal)
        or {"status": "done"},
        clock=lambda: now + 61)
    try:
        out = sched.run_due(now + 61)
    finally:
        sched.close()
    assert ran == ["good job"]
    assert out[0]["status"] == "done"
    json.dumps(out, ensure_ascii=False).encode("utf-8")


def test_real_panel_kernel_boot_utf32_and_surrogate_memory(
        tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.api.server import _build_kernel
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    store.save(Profile(user_name="Hal",
                       autonomy_preset="limitless"))
    folder = store.profile_dir("Hal")
    panel = PanelState(store=ProfileStore(root))
    panel.close()
    kernel_dir = folder / "kernel-memory"
    kernel_dir.mkdir(exist_ok=True)
    (kernel_dir / "events.jsonl").write_bytes(
        _utf8_log(tmp_path).decode().encode("utf-32-le"))
    # Surrogate memory row beside the boot: dropped and
    # healed once, never wedging panel memory writes.
    mem_dir = folder / "memory"
    mem_dir.mkdir(exist_ok=True)
    rows = _failure_rows(tmp_path)
    bad = dict(rows[0], entry_id="bad1",
               content="bad \ud800")
    (mem_dir / "failure_memory.json").write_bytes(
        json.dumps(rows + [bad]).encode())
    for _boot in (1, 2):
        panel = PanelState(store=ProfileStore(root))
        kernel = None
        try:
            kernel = _build_kernel(panel, panel.memory)
            assert kernel.health()["status"] == "ok", \
                kernel.health()
            assert not [n for n in panel.degraded_notices
                        if "events.jsonl" in n]
            json.dumps(panel.doctor_view(),
                       ensure_ascii=False).encode("utf-8")
            kernel.submit_goal("after utf32")
        finally:
            if kernel is not None:
                kernel.shutdown()
            panel.close()
    from friday.events.store import EventStore
    replayed = EventStore(str(kernel_dir / "events.jsonl"))
    ids = [e.id for e in replayed.replay()]
    assert ids[:2] == ["e1", "e2"]
    assert replayed.last_replay_skipped == 0
    assert len(list(mem_dir.glob(
        "failure_memory.json.corrupt-*"))) <= 1


def test_offline_honest_utf32_state_standing():
    from friday.bounded_io import decode_state_text
    from friday.hardening.doctor import doctor_report
    assert decode_state_text(
        '{"a":1}'.encode("utf-32-be")) == '{"a":1}'
    report = doctor_report(
        local_model=False,
        install={"kind": "source", "profile_writable": True,
                 "degraded_notices": []})
    json.dumps(report, ensure_ascii=False).encode("utf-8")
    checks = {c["name"]: c for c in report["checks"]}
    assert "offline" in \
        checks["offline_drill"]["detail"].lower()
