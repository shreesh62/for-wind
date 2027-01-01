"""Run60 fix lane B holdouts (2027-01-01).

Run60's reported ids (test_memory_store_recovery_windows
invalid-utf8 OSError22, production_bug_hunt_round18
nonfinite nan-vs-NaN x2, ui orb slow-disk persist 4.51s,
windows_native_tray balloon tip) do not exist in candidate
47fb7975: unverified, no phantom fix. Probing the real
mechanisms found genuine defects, pinned here with
Windows shapes simulated so they hold on either host:

- memory store: invalid-UTF-8 original whose quarantine
  move/copy fails (Windows EINVAL 22) was overwritten by
  the next whole-file save; exists() raising EINVAL
  crashed boot.
- payload verdicts: nonfinite numbers in string spelling
  ("nan"/"NaN"/"-Infinity"/"1e999") laundered past
  explicit-failure / stored-reference / nested-status
  checks that the numeric form fails.
- orb/state persist: the inbox merge disk read ran under
  _inbox_lock (also the task-transition lock), stalling
  transitions and orb snapshots for a slow-disk read.
- tray/toast: no tray/balloon is built or claimed; the
  toast lane's held-count read stalled orb/presence
  polls behind a slow persist, a backend detail of
  "nan" read as submitted evidence, and a respelled
  platform ("WIN32") read permanently unavailable.

Synthetic tmp data only; voice off, T21 gated, PC and
master untouched.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest


def _entry(text):
    from friday.memory.interfaces import MemoryEntry, MemoryTier
    return MemoryEntry(content=text, tier=MemoryTier.WORKING)


# ------------------------------------------------ memory store

def test_invalid_utf8_quarantine_einval_not_overwritten(tmp_path):
    from friday.memory.stores import JSONFileStore
    path = tmp_path / "mem.json"
    path.write_bytes(b"\xff\xfe not json \x80")
    with mock.patch(
            "friday.atomic_io.quarantine_move",
            side_effect=OSError(22, "Invalid argument")):
        store = JSONFileStore(str(path))
        assert store.quarantined == "unmovable"
        assert store.count() == 0
        with pytest.raises(OSError):
            store.store(_entry("new memory"))
    # The corrupt original stands byte for byte.
    assert path.read_bytes() == b"\xff\xfe not json \x80"


def test_invalid_utf8_recovers_once_quarantine_works(tmp_path):
    from friday.memory.stores import JSONFileStore
    path = tmp_path / "mem.json"
    path.write_bytes(b"\xff\xfe not json")
    with mock.patch(
            "friday.atomic_io.quarantine_move",
            side_effect=OSError(22, "Invalid argument")):
        store = JSONFileStore(str(path))
        with pytest.raises(OSError):
            store.store(_entry("held"))
    # Storage fixed: the next mutation re-judges, the
    # corrupt file is quarantined, and the store works.
    store.store(_entry("held"))
    assert store.count() == 1
    assert list(tmp_path.glob("mem.json.corrupt-*"))


def test_exists_einval_is_unknown_not_boot_crash(tmp_path):
    from friday.memory.stores import JSONFileStore
    path = tmp_path / "mem.json"
    path.write_bytes(b"\xff\xfe")
    real_exists = Path.exists

    def boom(self, *args, **kwargs):
        if str(self) == str(path):
            raise OSError(22, "Invalid argument")
        return real_exists(self, *args, **kwargs)

    with mock.patch.object(Path, "exists", boom):
        store = JSONFileStore(str(path))
        assert store.count() == 0
        assert store.quarantined == "unmovable"
        with pytest.raises(OSError):
            store.store(_entry("x"))
    assert path.read_bytes() == b"\xff\xfe"


def test_dropped_rows_copy_einval_salvage_stands_save_refuses(
        tmp_path):
    from friday.memory.stores import JSONFileStore
    path = tmp_path / "mem.json"
    original = json.dumps([
        {"content": "good", "tier": "working"},
        {"content": 5, "tier": "nope"}])
    path.write_text(original, encoding="utf-8")
    with mock.patch(
            "friday.atomic_io.quarantine_copy",
            side_effect=OSError(22, "Invalid argument")):
        store = JSONFileStore(str(path))
        # Salvaged row readable; no load crash.
        assert store.count() == 1
        assert store.quarantined == "unmovable"
        with pytest.raises(OSError):
            store.store(_entry("another"))
    assert path.read_text(encoding="utf-8") == original


def test_refresh_to_invalid_utf8_unmovable_not_overwritten(
        tmp_path):
    from friday.memory.stores import JSONFileStore
    path = tmp_path / "mem.json"
    store = JSONFileStore(str(path))
    store.store(_entry("first"))
    path.write_bytes(b"\xff\xfe corrupt")
    with mock.patch(
            "friday.atomic_io.quarantine_move",
            side_effect=OSError(22, "Invalid argument")):
        assert store.count() == 0
        with pytest.raises(OSError):
            store.store(_entry("second"))
    assert path.read_bytes() == b"\xff\xfe corrupt"


# --------------------------------------- nonfinite spellings

@pytest.mark.parametrize("spelling", [
    "nan", "NaN", "NAN", " nan ", "+nan", "-nan",
    "inf", "-inf", "+Infinity", "-Infinity", "1e999",
    "-1e999",
])
def test_nonfinite_string_verdict_is_explicit_failure(spelling):
    from friday.api.dependencies import explicit_failure_value
    assert explicit_failure_value(spelling) is True


@pytest.mark.parametrize("text", [
    "nanometer", "infinite loop", "done", "1", "0.5", "",
])
def test_ordinary_text_is_not_explicit_failure(text):
    from friday.api.dependencies import explicit_failure_value
    assert explicit_failure_value(text) is False


def test_stored_reference_nonfinite_spelling_refused():
    from friday.api.routes.memory import _store_refused
    for ref in ("nan", "NaN", "-Infinity",
                {"ok": "nan"}, {"success": "inf"},
                {"stored": "-Infinity"}):
        assert _store_refused(ref) is True, ref
    assert _store_refused("mem-123") is False
    assert _store_refused({"ok": True}) is False


def test_nested_payload_nonfinite_status_is_failure():
    from friday.memory.interfaces import (
        explicit_failure_payload)
    assert explicit_failure_payload(
        {"result": {"status": "nan"}}) is True
    assert explicit_failure_payload(
        {"result": {"status": "NaN"}}) is True
    assert explicit_failure_payload(
        {"result": {"verified": "nan"}}) is True
    assert explicit_failure_payload(
        {"result": {"status": "running"}}) is False
    assert explicit_failure_payload(
        {"result": {"status": "done", "ok": True}}) is False


def test_json_safe_keeps_ordinary_nan_text():
    # A generic sanitizer must not corrupt real text that
    # merely spells a nonfinite word; only verdict slots
    # judge it. Numeric nonfinite still becomes None.
    from friday.api.dependencies import json_safe_bounded
    out = json_safe_bounded(
        {"name": "Nan", "nested": [{"v": float("nan")}]})
    assert out == {"name": "Nan", "nested": [{"v": None}]}


# ------------------------------------------ orb/persist lock

def _panel(tmp_path):
    from friday.api.routes.panel import PanelState
    panel = object.__new__(PanelState)
    panel.profile_dir = tmp_path
    panel._inbox_lock = threading.RLock()
    panel.approvals = {}
    panel.tasks = {}
    panel._inbox_quarantine_failed = False
    panel._inbox_persist_error = ""
    (tmp_path / "approvals-tasks.json").write_text(
        json.dumps({"approvals": [], "tasks": []}),
        encoding="utf-8")
    return panel


def test_slow_inbox_read_does_not_block_transition(tmp_path):
    import friday.bounded_io as bounded_io
    from friday.api.routes.panel import _claim_task_outcome
    panel = _panel(tmp_path)
    real_read = bounded_io.read_text_capped

    def slow_read(path, cap, *args, **kwargs):
        time.sleep(1.5)
        return real_read(path, cap, *args, **kwargs)

    with mock.patch.object(
            bounded_io, "read_text_capped", slow_read):
        worker = threading.Thread(target=panel.persist_inbox)
        worker.start()
        time.sleep(0.2)
        task = SimpleNamespace(status="running", result="")
        started = time.monotonic()
        assert _claim_task_outcome(
            panel, task, "done", "ok") is True
        assert time.monotonic() - started < 0.75
        started = time.monotonic()
        assert panel._approvals_snapshot() == []
        assert time.monotonic() - started < 0.75
        worker.join(timeout=10)
    assert not worker.is_alive()


def test_persist_still_merges_disk_decided_state(tmp_path):
    panel = _panel(tmp_path)
    (tmp_path / "approvals-tasks.json").write_text(
        json.dumps({
            "approvals": [{
                "id": "a1", "status": "denied",
                "created_at": 1}],
            "tasks": []}), encoding="utf-8")
    approval = SimpleNamespace(
        id="a1", status="pending", result="",
        to_dict=lambda: {"id": "a1", "status": "pending",
                         "created_at": 1})
    panel.approvals = {"a1": approval}
    assert panel.persist_inbox() is True
    # Disk decided state wins over stale pending memory.
    assert approval.status == "denied"
    data = json.loads(
        (tmp_path / "approvals-tasks.json").read_text(
            encoding="utf-8"))
    assert data["approvals"][0]["status"] == "denied"


# ------------------------------------------------------ toast

def _lane(**kwargs):
    from friday.toast import ToastLane
    kwargs.setdefault("enabled_fn", lambda: True)
    kwargs.setdefault("kill_fn", lambda: False)
    kwargs.setdefault("paused_fn", lambda: False)
    return ToastLane(**kwargs)


def test_toast_count_snapshot_prompt_during_slow_persist(
        tmp_path):
    lane = _lane(
        paused_fn=lambda: True,
        queue_path=tmp_path / "deferred-toasts.json",
        platform="linux")
    assert lane.send("held", "one").status == "deferred"
    assert lane.deferred_count == 1
    # Simulate the slow-disk persist holding the lane lock.
    lane._lock.acquire()
    try:
        started = time.monotonic()
        assert lane.deferred_count_snapshot() == 1
        assert time.monotonic() - started < 0.75
    finally:
        lane._lock.release()
    assert lane.deferred_count == 1


@pytest.mark.parametrize("detail", [
    "nan", "NaN", "inf", "-Infinity", "submitted nan",
])
def test_toast_backend_nonfinite_detail_not_submitted(detail):
    lane = _lane(
        platform="win32",
        backend=lambda t, b, a: (True, detail))
    assert lane.send("title", "body").status == "failed"


def test_toast_platform_spelling_is_windows():
    sent = []
    lane = _lane(
        platform=" WIN32 ",
        backend=lambda t, b, a: sent.append(t)
        or (True, "submitted ok"))
    assert lane.platform == "win32"
    assert lane.send("title", "body").status == "submitted"
    assert sent == ["title"]


def test_toast_non_windows_still_unavailable_honest():
    lane = _lane(platform="linux")
    result = lane.send("title", "body")
    assert result.status == "unavailable"
    assert "panel inbox" in result.detail
