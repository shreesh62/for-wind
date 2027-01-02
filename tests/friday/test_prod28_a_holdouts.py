"""prod28-a holdouts: boot/scheduler/memory/offline audit.

Next ring after prod27 (CR/mixed endings, duplicate keys,
broken chains), reproduced on 9c0718bf first:
(1) Wrong-type/linked memory store: a FIFO at the memory
    path hung boot in open() forever standalone, a symlink
    imported another profile's memories and wedged every
    save against the link with no notice, a hardlink did
    the same against the lock. Every bounded reader shared
    the FIFO hang when it had no is_file() pre-check.
(2) Unicode-heavy BOM-less UTF-16/32 state text: the
    NUL-parity sniffs assume ASCII-dominated values, so a
    profile/memory file whose values are mostly
    Devanagari read as corrupt and quarantined; a copy
    truncated mid-unit (final UTF-8 sequence / UTF-16
    unit cut in half) did the same.
(3) Truncated/huge JSON state: a memory array or routines
    object cut mid-entry quarantined every complete row
    before the cut; a >4300-digit int in one row did the
    same via json.loads; and preparing every row of a
    huge restored memory store before trimming to the cap
    made boot O(file) in secret scans (~10s at 20k rows).

Plus unseen shapes: concurrent ledger/scheduler
exactly-once, truncated scheduler DB recovery, doctor
honesty over a FIFO audit trail, real panel+kernel
offline boot twice over the combined damage.

Synthetic tmp data only; voice off, no PC, no sends,
no secrets.
"""
from __future__ import annotations

import json
import os

import pytest


@pytest.fixture(autouse=True)
def _local_env(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_NO_SURFACE", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("JARVIS_PROFILE_DIR", raising=False)
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def _fifo(path):
    if not hasattr(os, "mkfifo"):
        pytest.skip("no mkfifo on this platform")
    os.mkfifo(path)


def _link(src, dst):
    try:
        os.symlink(src, dst)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")


# -- bounded readers: wrong-type must refuse, never hang --

def test_bounded_readers_refuse_fifo(tmp_path):
    from friday.bounded_io import (
        iter_lines_capped, read_bytes_capped, read_prefix,
        read_text_capped, tail_lines)
    path = tmp_path / "state.json"
    _fifo(path)
    for read in (
            lambda: read_bytes_capped(path, 100),
            lambda: read_text_capped(path, 100),
            lambda: read_prefix(path, 100),
            lambda: tail_lines(path, 5),
            lambda: list(iter_lines_capped(path))):
        with pytest.raises(OSError):
            read()


def test_bounded_readers_still_read_regular_and_link(tmp_path):
    from friday.bounded_io import read_bytes_capped, tail_lines
    path = tmp_path / "state.jsonl"
    path.write_bytes(b'{"a": 1}\n{"b": 2}\n')
    assert read_bytes_capped(path, 100).startswith(b"{")
    assert tail_lines(path, 1) == ['{"b": 2}']
    link = tmp_path / "link.jsonl"
    _link(path, link)
    # Per-store contracts judge links; the bounded reader
    # itself still follows a link to a regular file.
    assert read_bytes_capped(link, 100).startswith(b"{")


# -- unicode-heavy / truncated-unit decode salvage --

_HINDI = "श्रीश" * 200


@pytest.mark.parametrize("codec", [
    "utf-16-le", "utf-16-be", "utf-32-le", "utf-32-be"])
def test_decode_unicode_heavy_bomless(codec):
    from friday.bounded_io import decode_state_text
    profile = ('[identity]\nuser_name = "' + _HINDI
               + '"\nautonomy_preset = "limitless"\n')
    assert decode_state_text(profile.encode(codec)) == profile
    memory = ('[{"content": "' + "श्रीश " * 300
              + '", "tier": "working"}]')
    assert decode_state_text(memory.encode(codec)) == memory


def test_decode_binary_still_fails_closed():
    import random
    from friday.bounded_io import decode_state_text
    rng = random.Random(28)
    for _trial in range(20):
        raw = bytes(rng.randrange(256) for _ in range(512))
        with pytest.raises(UnicodeDecodeError):
            decode_state_text(raw)


@pytest.mark.parametrize("codec", [
    "utf-16", "utf-32", "utf-16-le", "utf-32-be"])
def test_decode_truncated_final_unit(codec):
    from friday.bounded_io import decode_state_text
    text = '[identity]\nuser_name = "Hal"\n'
    raw = text.encode(codec)
    # Cut the final newline's unit in half: every complete
    # character survives, the parse still judges the rest.
    assert decode_state_text(raw[:-1]).rstrip("\n") \
        == text.rstrip("\n")


def test_decode_truncated_utf8_sequence_and_corrupt_middle():
    from friday.bounded_io import decode_state_text, loads_state_toml
    text = '[identity]\nuser_name = "श्रीश"\n'
    raw = text.encode()
    # Final newline intact, cut inside the last Hindi
    # sequence before the closing quote: TOML must stay
    # corrupt, not silently join.
    cut = raw[:-4]
    with pytest.raises(Exception):
        loads_state_toml(cut)
    # A truncated sequence at EOF after a complete value
    # salvages the complete prefix.
    assert decode_state_text(b'{"a": 1}\xe0\xa4') == '{"a": 1}'
    with pytest.raises(UnicodeDecodeError):
        decode_state_text(b'{"a": \xff\xfe}')


def _saved_profile(tmp_path, name="Hal"):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    store.save(Profile(user_name=name,
                       autonomy_preset="limitless"))
    return root, store.profile_dir(name) / "profile.toml"


def test_profile_unicode_heavy_bomless_utf16_boots(tmp_path):
    from friday.profile.store import ProfileStore
    root, toml = _saved_profile(tmp_path)
    text = toml.read_text(encoding="utf-8")
    assert '"Hal"' in text
    text = text.replace('"Hal"', '"' + _HINDI + '"')
    toml.write_bytes(text.encode("utf-16-le"))
    for _boot in (1, 2):
        loaded = ProfileStore(root).load(toml.parent.name)
        assert loaded.user_name == _HINDI
        assert loaded.autonomy_preset == "limitless"
    assert not list(toml.parent.glob("profile.toml.corrupt-*"))


def test_doctor_sees_unicode_heavy_profile(tmp_path):
    from friday.hardening.doctor import _profile_facts
    _root, toml = _saved_profile(tmp_path)
    text = toml.read_text(encoding="utf-8").replace(
        '"Hal"', '"' + _HINDI + '"')
    toml.write_bytes(text.encode("utf-32-be"))
    facts = _profile_facts(toml.parent)
    assert facts.get("toggles"), facts
    assert not [n for n in facts.get(
        "install", {}).get("degraded_notices", [])
        if "profile.toml" in n], facts


# -- memory store: wrong-type / link / hardlink --

def _memory_store(path):
    from friday.memory.stores import JSONFileStore
    return JSONFileStore(str(path))


def _store_row(store, content):
    from friday.memory.interfaces import MemoryEntry, MemoryTier
    return store.store(MemoryEntry(
        content=content, tier=MemoryTier.WORKING))


def test_memory_fifo_recovers_and_persists(tmp_path):
    path = tmp_path / "mem.json"
    _fifo(path)
    store = _memory_store(path)
    assert store._entries == []
    assert store.quarantined and store.quarantine_kind == "moved"
    assert _store_row(store, "mine")
    assert [e.content for e in _memory_store(path)._entries] \
        == ["mine"]


def test_memory_symlink_foreign_not_imported(tmp_path):
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps(
        [{"content": "foreign memory", "tier": "working"}]), encoding="utf-8")
    path = tmp_path / "mem.json"
    _link(outside, path)
    store = _memory_store(path)
    assert store._entries == []
    assert store.quarantined
    assert _store_row(store, "mine")
    # Target untouched, live store is a real file now.
    assert "foreign memory" in outside.read_text(encoding="utf-8")
    assert not path.is_symlink()
    assert [e.content for e in _memory_store(path)._entries] \
        == ["mine"]


def test_memory_hardlink_foreign_not_imported(tmp_path):
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps(
        [{"content": "foreign memory", "tier": "working"}]), encoding="utf-8")
    path = tmp_path / "mem.json"
    try:
        os.link(outside, path)
    except OSError:
        pytest.skip("hardlinks unavailable")
    store = _memory_store(path)
    assert store._entries == []
    assert "hardlinked" in store.last_recovery
    assert _store_row(store, "mine")
    assert "foreign memory" in outside.read_text(encoding="utf-8")
    assert [e.content for e in _memory_store(path)._entries] \
        == ["mine"]


def test_memory_midrun_symlink_swap_keeps_rows(tmp_path):
    path = tmp_path / "mem.json"
    store = _memory_store(path)
    _store_row(store, "keep me")
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps(
        [{"content": "foreign memory", "tier": "working"}]), encoding="utf-8")
    path.unlink()
    _link(outside, path)
    assert store.count() == 1
    assert [e.content for e in store._entries] == ["keep me"]
    assert [e.content for e in _memory_store(path)._entries] \
        == ["keep me"]


# -- memory store: truncated / huge / poisoned rows --

def test_memory_truncated_array_salvages_prefix_once(tmp_path):
    path = tmp_path / "mem.json"
    rows = [{"content": f"m{i}", "tier": "working",
             "entry_id": str(i)} for i in range(10)]
    raw = json.dumps(rows)
    path.write_text(raw[:-25], encoding="utf-8")
    store = _memory_store(path)
    contents = [e.content for e in store._entries]
    assert contents == [f"m{i}" for i in range(len(contents))]
    assert 8 <= len(contents) < 10
    assert store.quarantine_kind == "copy"
    copies = list(tmp_path.glob("mem.json.corrupt-*"))
    assert len(copies) == 1
    # Healed live file: second boot is clean, no new copy.
    again = _memory_store(path)
    assert [e.content for e in again._entries] == contents
    assert not again.quarantined
    assert list(tmp_path.glob("mem.json.corrupt-*")) == copies


def test_memory_huge_int_and_deep_rows_drop_only_poisoned(tmp_path):
    path = tmp_path / "mem.json"
    deep = "[" * 2000 + "]" * 2000
    path.write_text(
        '[{"content": "good", "tier": "working"},'
        '{"content": "bad-int", "tier": "working",'
        ' "timestamp": ' + "9" * 5000 + '},'
        '{"content": "bad-deep", "tier": "working",'
        ' "metadata": {"a": ' + deep + '}},'
        '{"content": "good2", "tier": "working",'
        ' "timestamp": 1e9999}]', encoding="utf-8")
    store = _memory_store(path)
    assert [e.content for e in store._entries] == ["good"]


def test_memory_huge_store_keeps_newest_cap(tmp_path):
    path = tmp_path / "mem.json"
    rows = [{"content": f"m{i}", "tier": "working",
             "entry_id": str(i)} for i in range(20000)]
    path.write_text(json.dumps(rows), encoding="utf-8")
    from friday.memory.stores import JSONFileStore
    store = JSONFileStore(str(path), max_entries=100)
    assert len(store._entries) == 100
    assert store._entries[0].content == "m19900"
    assert store._entries[-1].content == "m19999"
    assert store.quarantine_kind == "copy"


def test_memory_newest_duplicate_and_invalid_shadow(tmp_path):
    path = tmp_path / "mem.json"
    path.write_text(json.dumps([
        {"content": "old", "tier": "working", "entry_id": "x"},
        {"content": "new", "tier": "working", "entry_id": "x"},
        {"content": "", "tier": "working", "entry_id": "y"},
        {"content": "y-old", "tier": "working",
         "entry_id": "y"},
    ]), encoding="utf-8")
    # Invalid newest y row is after y-old in file order
    # only if listed last; here y-old is last and wins.
    store = _memory_store(path)
    by_id = {e.entry_id: e.content for e in store._entries}
    assert by_id == {"x": "new", "y": "y-old"}


# -- routines: truncated / huge-int prefix salvage --

def _routines_with_two(tmp_path):
    from friday.human.routines import RoutineStep, RoutineStore
    store = RoutineStore(tmp_path)
    store.record("open mail", "browser",
                 [RoutineStep(action="click", target="inbox")])
    store.record("open news", "browser",
                 [RoutineStep(action="click", target="news")])
    return store


def test_routines_truncated_salvages_prefix_once(tmp_path):
    from friday.human.routines import RoutineStore
    store = _routines_with_two(tmp_path)
    raw = store.path.read_text(encoding="utf-8")
    store.path.write_text(raw[:-30], encoding="utf-8")
    loaded = RoutineStore(tmp_path)
    assert [r.goal_key for r in loaded.list()] == ["open mail"]
    assert "truncated" in loaded.load_error
    copies = list(tmp_path.glob("routines.json.corrupt-*"))
    assert len(copies) == 1
    again = RoutineStore(tmp_path)
    assert [r.goal_key for r in again.list()] == ["open mail"]
    assert not again.load_error
    assert list(tmp_path.glob("routines.json.corrupt-*")) == copies


def test_routines_huge_int_drops_only_poisoned(tmp_path):
    from friday.human.routines import RoutineStore
    store = _routines_with_two(tmp_path)
    data = json.loads(store.path.read_bytes())
    text = ('{"open mail": ' + json.dumps(data["open mail"])
            + ', "open news": '
            + json.dumps(data["open news"])[:-1]
            + ', "uses": ' + "9" * 5000 + '}}')
    store.path.write_text(text, encoding="utf-8")
    loaded = RoutineStore(tmp_path)
    assert [r.goal_key for r in loaded.list()] == ["open mail"]
    assert loaded.load_error


def test_routines_truncated_duplicate_key_still_dropped(tmp_path):
    from friday.human.routines import RoutineStore
    store = _routines_with_two(tmp_path)
    data = json.loads(store.path.read_bytes())
    mail = json.dumps(data["open mail"])
    # Duplicate top-level key inside a truncated object:
    # ambiguous entry drops, the complete sibling stands.
    text = ('{"open mail": ' + mail + ', "open mail": ' + mail
            + ', "open news": '
            + json.dumps(data["open news"]) + ', "torn": {')
    store.path.write_text(text, encoding="utf-8")
    loaded = RoutineStore(tmp_path)
    assert [r.goal_key for r in loaded.list()] == ["open news"]
    assert loaded.load_error


# -- scheduler / ledger concurrency + truncated DB --

def _scheduler(folder, ran, now):
    from friday.brain.scheduler import Scheduler
    from friday.profile import ProfileGate
    from friday.profile.model import Profile
    gate = ProfileGate(Profile(
        user_name="T", autonomy_preset="limitless"))
    return Scheduler(
        folder, gate,
        runner=lambda job: ran.append(job.goal)
        or {"status": "done"},
        clock=lambda: now[0])


def test_scheduler_concurrent_instances_exactly_once(tmp_path):
    import threading
    from friday.brain.scheduler import Job
    now = [1700000000.0]
    ran = []
    sched = _scheduler(tmp_path / "sched", ran, now)
    sched.create(Job(goal="once job", kind="once",
                     run_at=now[0] + 10))
    sched.close()
    now[0] += 100
    outs = []

    def worker():
        instance = _scheduler(tmp_path / "sched", ran, now)
        try:
            outs.append(instance.run_due(now[0]))
        finally:
            instance.close()

    threads = [threading.Thread(target=worker)
               for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert ran == ["once job"]
    assert sum(1 for out in outs for row in out
               if row.get("status") == "done") == 1


def test_scheduler_truncated_db_recovers_and_runs(tmp_path):
    from friday.brain.scheduler import Job
    now = [1700000000.0]
    ran = []
    sched = _scheduler(tmp_path / "sched", ran, now)
    sched.create(Job(goal="before", kind="once",
                     run_at=now[0] + 10000))
    sched.close()
    db = tmp_path / "sched" / "brain.db"
    raw = db.read_bytes()
    db.write_bytes(raw[:len(raw) // 2])
    for suffix in ("-wal", "-shm"):
        sidecar = tmp_path / "sched" / ("brain.db" + suffix)
        if sidecar.exists():
            sidecar.unlink()
    sched = _scheduler(tmp_path / "sched", ran, now)
    try:
        assert sched.list() == []
        assert list((tmp_path / "sched").glob("brain.corrupt-*.db"))
        sched.create(Job(goal="after", kind="once",
                         run_at=now[0] + 10))
    finally:
        sched.close()
    now[0] += 100
    sched = _scheduler(tmp_path / "sched", ran, now)
    try:
        out = sched.run_due(now[0])
    finally:
        sched.close()
    assert ran == ["after"]
    assert out and out[0]["status"] == "done"


def test_ledger_concurrent_instances_verify(tmp_path):
    import threading
    from friday.mechanisms import TaskLedger
    path = tmp_path / "ledger.jsonl"
    errors = []

    def worker(number):
        ledger = TaskLedger(path)
        for i in range(20):
            try:
                ledger.record(f"t{number}-{i}", "done", "x")
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

    threads = [threading.Thread(target=worker, args=(n,))
               for n in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    assert len(path.read_bytes().splitlines()) == 80
    assert TaskLedger(path).verify() is True


# -- doctor / toast honesty over wrong-type state --

def test_doctor_fifo_audit_fails_honest_not_hang(tmp_path):
    from friday.hardening.doctor import doctor_report
    audit = tmp_path / "audit.jsonl"
    _fifo(audit)
    report = doctor_report(
        local_model=False, audit_path=audit,
        install={"kind": "source", "profile_writable": True,
                 "degraded_notices": []})
    checks = {c["name"]: c for c in report["checks"]}
    assert checks["audit_chain"]["status"] == "fail"
    json.dumps(report, ensure_ascii=False).encode("utf-8")


def test_toast_fifo_queue_recovers(tmp_path):
    from friday.toast import ToastLane
    queue = tmp_path / "deferred-toasts.json"
    _fifo(queue)
    lane = ToastLane(queue_path=queue, platform="linux",
                     paused_fn=lambda: True)
    assert lane.deferred_count == 0
    assert "quarantined" in lane.persistence_error
    result = lane.send("held title", "held body")
    assert result.status == "deferred"
    assert lane.deferred_count == 1
    again = ToastLane(queue_path=queue, platform="linux",
                      paused_fn=lambda: True)
    assert again.deferred_count == 1


# -- real panel + kernel boot over combined damage --

def test_real_panel_kernel_boot_combined_damage_offline(tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.api.server import _build_kernel
    from friday.profile.store import ProfileStore
    root, toml = _saved_profile(tmp_path)
    folder = toml.parent
    panel = PanelState(store=ProfileStore(root))
    assert panel.persist_inbox() is True
    panel.close()
    # Combined restore damage: unicode-heavy BOM-less
    # UTF-16 profile, symlinked kernel memory tier,
    # truncated routines, FIFO toast queue.
    text = toml.read_text(encoding="utf-8").replace(
        '"Hal"', '"' + _HINDI + '"')
    toml.write_bytes(text.encode("utf-16-le"))
    kernel_dir = folder / "kernel-memory"
    kernel_dir.mkdir(exist_ok=True)
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps(
        [{"content": "foreign memory", "tier": "working"}]), encoding="utf-8")
    failure = kernel_dir / "failure_memory.json"
    if failure.exists() or failure.is_symlink():
        failure.unlink()
    _link(outside, failure)
    routines = folder / "routines.json"
    if routines.is_file():
        raw = routines.read_text(encoding="utf-8")
        if len(raw) > 40:
            routines.write_text(raw[:-20], encoding="utf-8")
    toast = folder / "deferred-toasts.json"
    if toast.exists() or toast.is_symlink():
        toast.unlink()
    _fifo(toast)
    quarantine_counts = []
    for _boot in (1, 2):
        panel = PanelState(store=ProfileStore(root))
        kernel = None
        try:
            kernel = _build_kernel(panel, panel.memory)
            assert kernel.health()["status"] == "ok", \
                kernel.health()
            assert panel.profile.user_name == _HINDI
            json.dumps(panel.doctor_view(),
                       ensure_ascii=False).encode("utf-8")
            kernel.submit_goal("after combined restore")
            quarantine_counts.append(len(list(
                folder.rglob("*.corrupt-*"))))
        finally:
            if kernel is not None:
                kernel.shutdown()
            panel.close()
    # Foreign memory never imported; the tier is a real
    # file (or absent) after recovery, target untouched.
    assert "foreign memory" in outside.read_text(encoding="utf-8")
    assert not failure.is_symlink()
    if failure.is_file():
        assert "foreign memory" not in failure.read_text(
            errors="replace", encoding="utf-8")
    # Recovery is exactly-once: boot two mints no fresh
    # quarantine copies for the same damage.
    assert quarantine_counts[1] == quarantine_counts[0]
