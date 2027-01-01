"""prod23-a holdouts: boot/state final-output audit.

Reproduced on a798f27f first:
(1) Kernel JSON tiers (failure/capability/preference
    memory) quarantined corrupt files on load but no
    panel degraded notice ever surfaced: they are built
    after PanelState, wrap the JSON store one level
    down, and collection only scanned direct panel
    attributes. Silent empty restart.
(2) Notice dedupe was substring-based: a second
    distinct unmovable store was suppressed (both
    labelled "unmovable"), as was any quarantine name
    that was a substring of an earlier notice.
(3) Unmovable wording lied: "quarantined as
    unmovable and recreated empty (corrupt copy kept)"
    when nothing was moved, copied, or recreated.
    Copy-salvage (readable rows kept) was likewise
    reported as recreated-empty.
(4) Wrong-type sweep missed kernel-memory/: a folder
    over events.jsonl / a kernel JSON tier was never
    quarantined at boot.
(5) Toast queue accepted duplicate JSON keys
    (last-wins rewrote held toasts) and version=true.

Synthetic tmp data only; voice off, no PC, no sends,
no secrets.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest


@pytest.fixture(autouse=True)
def _local_env(monkeypatch):
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_NO_SURFACE", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("JARVIS_PROFILE_DIR", raising=False)


def _panel():
    from friday.api.routes.panel import PanelState
    panel = PanelState.__new__(PanelState)
    panel.degraded_notices = []
    return panel


def test_kernel_json_quarantine_surfaces_exactly_once(tmp_path):
    from friday.memory.capability_memory import (
        CapabilityMemory)
    from friday.memory.failure_memory import FailureMemory
    from friday.memory.preference_memory import (
        PreferenceMemory)
    kd = tmp_path / "kernel-memory"
    kd.mkdir()
    (kd / "failure_memory.json").write_bytes(b"{corrupt!!")
    (kd / "capability_memory.json").write_text(
        '{"not": "a list"}', encoding="utf-8")
    # Editor-encoded valid state is not corrupt.
    (kd / "preference_memory.json").write_bytes(
        "[]".encode("utf-16"))
    tiers = [
        FailureMemory(
            store_path=str(kd / "failure_memory.json")),
        CapabilityMemory(
            store_path=str(kd / "capability_memory.json")),
        PreferenceMemory(
            store_path=str(kd / "preference_memory.json")),
    ]
    panel = _panel()
    panel._collect_quarantine_notices(extra=tiers)
    panel._collect_quarantine_notices(extra=tiers)
    notices = panel.degraded_notices
    assert len(notices) == 2, notices
    joined = "\n".join(notices)
    assert "failure_memory.json was corrupt" in joined
    assert "capability_memory.json was corrupt" in joined
    assert "preference_memory" not in joined
    # Contents preserved byte-exact beside the store.
    kept = {p.name: p.read_bytes()
            for p in kd.glob("*.corrupt-*")}
    assert b"{corrupt!!" in kept.values()
    assert b'{"not": "a list"}' in kept.values()


def test_kernel_json_copy_salvage_wording_keeps_rows(tmp_path):
    from friday.memory.stores import JSONFileStore
    path = tmp_path / "salv.json"
    path.write_text(
        '[{"content": "ok", "tier": "working"},'
        ' {"content": 123}]', encoding="utf-8")
    store = JSONFileStore(str(path))
    assert store.count() == 1
    assert store.quarantine_kind == "copy"
    panel = _panel()
    panel._collect_quarantine_notices(extra=[store])
    assert len(panel.degraded_notices) == 1
    notice = panel.degraded_notices[0]
    assert "readable entries were kept" in notice
    assert "recreated empty" not in notice
    assert path.exists()  # original not moved away


def test_kernel_json_unmovable_honest_and_preserved(
        tmp_path, monkeypatch):
    import friday.atomic_io as atomic_io
    from friday.memory.stores import JSONFileStore

    def _refuse(*args, **kwargs):
        raise OSError("locked")

    monkeypatch.setattr(
        atomic_io, "quarantine_move", _refuse)
    path = tmp_path / "failure_memory.json"
    path.write_bytes(b"{corrupt!!")
    store = JSONFileStore(str(path))
    assert store.quarantined == "unmovable"
    assert path.read_bytes() == b"{corrupt!!"
    panel = _panel()
    panel._collect_quarantine_notices(extra=[store])
    panel._collect_quarantine_notices(extra=[store])
    assert len(panel.degraded_notices) == 1
    notice = panel.degraded_notices[0]
    assert "could not be moved aside" in notice
    assert "not quarantined or recreated empty" in notice
    assert "quarantined as unmovable" not in notice
    # Saves still refuse to overwrite the only copy.
    from friday.memory.interfaces import (
        MemoryEntry, MemoryTier)
    with pytest.raises(OSError):
        store.store(MemoryEntry(
            content="x", tier=MemoryTier.WORKING))


def test_notice_dedupe_distinct_stores_never_suppressed(
        tmp_path):
    panel = _panel()
    panel.degraded_notices = [
        "earlier: xother.db.corrupt-2-bbbb2 mentioned"]
    a = SimpleNamespace(quarantined="unmovable")
    b = SimpleNamespace(quarantined="unmovable")
    c = SimpleNamespace(
        quarantined=str(tmp_path / "memory.db.corrupt-1-aaaa"))
    d = SimpleNamespace(
        quarantined=str(
            tmp_path / "memory.db.corrupt-1-aaaa2"))
    e = SimpleNamespace(
        quarantined=str(tmp_path / "other.db.corrupt-2-bbbb"))
    nested = SimpleNamespace(_store=SimpleNamespace(
        quarantined=str(
            tmp_path / "nested.db.corrupt-3-cccc")))
    panel.__dict__.update(
        a=a, b=b, c=c, d=d, e=e, nested=nested)
    panel._collect_quarantine_notices()
    panel._collect_quarantine_notices()
    # 1 pre-existing + 2 unmovable + c + d + e + nested.
    assert len(panel.degraded_notices) == 7, \
        panel.degraded_notices
    unmovable = [n for n in panel.degraded_notices
                 if "could not be moved aside" in n]
    assert len(unmovable) == 2
    assert all("recreated empty; the corrupt original"
               in n or "not quarantined or recreated empty"
               in n for n in unmovable)


def test_boot_scan_named_dest_not_duplicated(tmp_path):
    panel = _panel()
    dest = str(tmp_path / "memory.db.corrupt-9-zzzz")
    panel.degraded_notices = [
        "memory/memory.db was corrupt; quarantined as "
        "memory.db.corrupt-9-zzzz and recreated empty"]
    panel.memory = SimpleNamespace(quarantined=dest)
    panel._collect_quarantine_notices()
    assert len(panel.degraded_notices) == 1


def test_corrupt_db_scan_unmovable_wording(monkeypatch,
                                           tmp_path):
    import friday.sqlite_guard as guard
    monkeypatch.setattr(
        guard, "quarantine_corrupt_dbs",
        lambda root: [("memory/memory.db", "unmovable"),
                      ("scheduler.db",
                       str(tmp_path / "s.db.corrupt-1-aa"))])
    panel = _panel()
    panel._quarantine_corrupt_dbs(tmp_path)
    panel._quarantine_corrupt_dbs(tmp_path)
    assert len(panel.degraded_notices) == 2
    unmovable = panel.degraded_notices[0]
    assert "could not be moved aside" in unmovable
    assert "not quarantined or recreated empty" in unmovable
    assert "quarantined as could not" not in unmovable


def test_wrong_type_sweep_covers_kernel_memory(tmp_path):
    prof = tmp_path / "prof"
    kd = prof / "kernel-memory"
    (kd / "events.jsonl").mkdir(parents=True)
    (kd / "events.jsonl" / "keep.txt").write_text(
        "keepme", encoding="utf-8")
    (kd / "failure_memory.json").mkdir()
    (prof / "daemon").write_text(
        "not a folder", encoding="utf-8")
    (prof / "kill-switch.state").mkdir()
    panel = _panel()
    panel._recover_wrong_type_state(prof)
    panel._recover_wrong_type_state(prof)
    joined = "\n".join(panel.degraded_notices)
    assert "events.jsonl was not a regular file" in joined
    assert "failure_memory.json was not a regular" in joined
    assert "daemon was not a folder" in joined
    assert not (kd / "events.jsonl").exists()
    assert not (kd / "failure_memory.json").exists()
    kept = [p for p in kd.glob("events.jsonl.corrupt-*")
            if (p / "keep.txt").exists()]
    assert kept and kept[0].joinpath(
        "keep.txt").read_text(encoding="utf-8") == "keepme"
    assert (prof / "daemon").is_dir()
    # Safety marker never swept into a silent un-kill.
    assert (prof / "kill-switch.state").is_dir()
    assert len(panel.degraded_notices) == 3


def test_toast_duplicate_keys_and_bool_version_quarantine(
        tmp_path):
    from friday.toast import ToastLane
    queue = tmp_path / "deferred-toasts.json"
    valid = {"version": 1, "entries": [["hi", "there"]],
             "overflow": 0}
    queue.write_bytes(json.dumps(valid).encode("utf-16"))
    lane = ToastLane(queue_path=queue)
    assert lane.persistence_error == ""
    assert lane._deferred == [("hi", "there")]
    for payload in (
            b'{"version":1,"entries":[["a","b"]],'
            b'"entries":[["c","d"]]}',
            json.dumps({**valid, "version": True}).encode()):
        for old in tmp_path.glob("deferred-toasts.json*"):
            if old.is_file():
                old.unlink()
        queue.write_bytes(payload)
        lane = ToastLane(queue_path=queue)
        assert "corrupt" in lane.persistence_error
        assert lane._deferred == []
        assert list(tmp_path.glob(
            "deferred-toasts.json.corrupt-*"))


def test_ledger_editor_encodings_still_append(tmp_path):
    from friday.mechanisms import TaskLedger
    for label, encode in (
            ("bom", lambda r: b"\xef\xbb\xbf" + r),
            ("crlf", lambda r: r.replace(b"\n", b"\r\n")),
            ("utf16", lambda r: r.decode().encode("utf-16"))):
        folder = tmp_path / label
        folder.mkdir()
        path = folder / "task-ledger.jsonl"
        TaskLedger(path).record("task1", "done")
        path.write_bytes(encode(path.read_bytes()))
        ledger = TaskLedger(path)
        assert ledger.record("task2", "done")["task"] == \
            "task2", label


def test_memory_and_scheduler_corrupt_db_notice(tmp_path):
    from friday.brain.memory import ProfileMemory
    prof = tmp_path / "prof"
    (prof / "memory").mkdir(parents=True)
    (prof / "memory" / "memory.db").write_bytes(
        b"not sqlite at all")
    memory = ProfileMemory(prof)
    panel = _panel()
    panel.memory = memory
    panel._collect_quarantine_notices()
    panel._collect_quarantine_notices()
    assert len(panel.degraded_notices) == 1, \
        panel.degraded_notices
    assert "memory.db was corrupt" in \
        panel.degraded_notices[0]
    kept = list((prof / "memory").glob("*.corrupt-*"))
    assert kept and kept[0].read_bytes() == \
        b"not sqlite at all"
