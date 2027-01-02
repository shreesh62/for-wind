"""prod25-a holdouts: boot/state final-output audit.

Next ring after prod24 (doctor notice cap, kernel
event-log, memory copy-salvage), reproduced on
38b44e6b first:
(1) A UTF-16/32 event log (Notepad/PowerShell restore,
    the prod21-a state-file shape) replayed zero
    events, degraded as corrupt, and appends fused
    UTF-8 lines into it, mangling it further each boot.
    Invalid UTF-8 inside a line was replacement-mangled
    and replayed as genuine.
(2) Memory copy-salvage heal never fired when an
    empty-id row stood beside a dropped row (the dedupe
    loop rebound the judged file's signature variable),
    so every boot minted a fresh quarantine copy.
    Content-less rows became phantom empty memories;
    NaN/Infinity rows coerced clean and left invalid
    JSON live with no quarantine.
(3) Doctor detail / toast text carried lone
    surrogates and raw ANSI/NUL/newlines: the panel
    JSON encode and the toast script builder crashed,
    so the degraded notice itself could not surface.
    Tuple notices read as corrupt facts.

Plus unseen restart shapes: scheduler hard-kill
exactly-once, toast flush once, backup/restore of an
encoded profile, real panel+kernel boot over a
UTF-16 log, offline honest with notices standing.

Synthetic tmp data only; voice off, no PC, no sends,
no secrets.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap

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


@pytest.mark.parametrize("codec", [
    "utf-16", "utf-16-le", "utf-16-be", "utf-32"])
def test_encoded_log_replays_and_append_transcodes(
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


def test_encoded_log_corrupt_line_counted_and_preserved(
        tmp_path):
    from friday.events.store import EventStore
    raw = _utf8_log(tmp_path).decode()
    path = tmp_path / "events.jsonl"
    path.write_bytes((raw + '{"bad\n').encode("utf-16"))
    store = EventStore(str(path))
    assert [e.id for e in store.replay()] == ["e1", "e2"]
    assert store.last_replay_skipped == 1
    store.append(_event("e3", 3))
    store2 = EventStore(str(path))
    assert [e.id for e in store2.replay()] == ["e1", "e2", "e3"]
    assert store2.scan_corrupt() == 1


def test_undecodable_encoded_tail_append_refuses_original_kept(
        tmp_path):
    from friday.events.store import EventStore
    raw = _utf8_log(tmp_path).decode().encode("utf-16")
    path = tmp_path / "events.jsonl"
    path.write_bytes(raw[:-1])
    before = path.read_bytes()
    store = EventStore(str(path))
    assert store.scan_corrupt() >= 1
    with pytest.raises(Exception):
        store.append(_event("e3", 3))
    assert path.read_bytes() == before
    assert not list(tmp_path.glob("*.transcode-*"))


def test_invalid_utf8_line_skipped_not_mangled(tmp_path):
    from friday.events.store import EventStore
    raw = _utf8_log(tmp_path)
    lines = raw.split(b"\n")
    lines[0] = lines[0].replace(b'"hi"', b'"caf\xe9"')
    path = tmp_path / "events.jsonl"
    path.write_bytes(b"\n".join(lines))
    store = EventStore(str(path))
    events = list(store.replay())
    assert [e.id for e in events] == ["e2"]
    assert store.last_replay_skipped == 1


def test_real_panel_kernel_boot_utf16_log_clean(tmp_path):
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
        _utf8_log(tmp_path).decode().encode("utf-16"))
    for _boot in (1, 2):
        panel = PanelState(store=ProfileStore(root))
        kernel = None
        try:
            kernel = _build_kernel(panel, panel.memory)
            assert kernel.health()["status"] == "ok", \
                kernel.health()
            assert not [n for n in panel.degraded_notices
                        if "events.jsonl" in n]
            json.dumps(panel.doctor_view()).encode("utf-8")
            kernel.submit_goal("after utf16")
        finally:
            if kernel is not None:
                kernel.shutdown()
            panel.close()
    from friday.events.store import EventStore
    replayed = EventStore(str(kernel_dir / "events.jsonl"))
    ids = [e.id for e in replayed.replay()]
    assert ids[:2] == ["e1", "e2"]
    assert replayed.last_replay_skipped == 0


def _failure_rows(tmp_path):
    from friday.memory.failure_memory import FailureMemory
    path = tmp_path / "seed.json"
    tier = FailureMemory(store_path=str(path))
    tier.record_failure(requirement="disk full")
    return json.loads(path.read_bytes())


def test_memory_heal_exactly_once_with_empty_id_row(tmp_path):
    from friday.memory.failure_memory import FailureMemory
    rows = _failure_rows(tmp_path)
    legacy = {"content": "legacy note", "tier": "working",
              "timestamp": 1700000000.0, "entry_id": ""}
    original = json.dumps(rows + [legacy, 42]).encode()
    path = tmp_path / "failure_memory.json"
    path.write_bytes(original)
    for boot in (1, 2, 3):
        tier = FailureMemory(store_path=str(path))
        kept = list(tmp_path.glob(
            "failure_memory.json.corrupt-*"))
        assert len(kept) == 1, (boot, kept)
        if boot == 1:
            assert tier._store.quarantine_kind == "copy"
            assert kept[0].read_bytes() == original
        else:
            assert not tier._store.quarantined
        contents = [e.content for e in tier._store._entries]
        assert "legacy note" in contents
        assert any("disk full" in c for c in contents)
    healed = json.loads(path.read_bytes())
    assert all(isinstance(r, dict) for r in healed)


def test_memory_contentless_row_is_not_phantom(tmp_path):
    from friday.memory.failure_memory import FailureMemory
    rows = _failure_rows(tmp_path)
    path = tmp_path / "failure_memory.json"
    path.write_bytes(json.dumps(
        rows + [{}, {"bogus": 1}]).encode())
    tier = FailureMemory(store_path=str(path))
    assert tier._store.quarantine_kind == "copy"
    assert all(e.content for e in tier._store._entries)
    assert len(tier._store._entries) == 1
    tier2 = FailureMemory(store_path=str(path))
    assert not tier2._store.quarantined
    assert len(list(tmp_path.glob(
        "failure_memory.json.corrupt-*"))) == 1


@pytest.mark.parametrize("constant", ["NaN", "Infinity",
                                      "-Infinity"])
def test_memory_nonfinite_row_dropped_and_healed(
        tmp_path, constant):
    from friday.memory.failure_memory import FailureMemory
    rows = _failure_rows(tmp_path)
    good = json.dumps(rows)
    bad_row = ('{"content":"bad ts","tier":"failure",'
               f'"timestamp":{constant},"entry_id":"bad1"}}')
    path = tmp_path / "failure_memory.json"
    path.write_bytes(
        (good[:-1] + "," + bad_row + "]").encode())
    tier = FailureMemory(store_path=str(path))
    assert tier._store.quarantine_kind == "copy"
    assert [e.entry_id for e in tier._store._entries] == \
        [rows[0]["entry_id"]]
    json.loads(path.read_bytes(),
               parse_constant=lambda c: (_ for _ in ()).throw(
                   ValueError(c)))
    tier2 = FailureMemory(store_path=str(path))
    assert not tier2._store.quarantined
    assert len(list(tmp_path.glob(
        "failure_memory.json.corrupt-*"))) == 1


def _install(notices, **extra):
    from friday.hardening.doctor import doctor_report
    report = doctor_report(install={
        "kind": "source", "profile_writable": True,
        "degraded_notices": notices, **extra})
    json.dumps(report).encode("utf-8")
    return [c for c in report["checks"]
            if c["name"] == "install"][0]


def test_doctor_tuple_notices_shown_not_corrupt():
    check = _install(("a.db reset", "b.db reset"))
    assert check["status"] == "warn"
    assert "2 notice(s)" in check["detail"]
    assert "a.db reset" in check["detail"]


def test_doctor_surrogate_and_control_notice_inert():
    check = _install(
        ["a.db reset\nFAKE ok\r\x1b[31mred\x00\ud800nul"])
    assert check["status"] == "warn"
    assert "a.db reset" in check["detail"]
    for bad in ("\n", "\r", "\x1b", "\x00", "\ud800"):
        assert bad not in check["detail"]


def test_toast_surrogate_queue_surfaces_and_flushes_once(
        tmp_path):
    from friday.toast import ToastLane, build_powershell_script
    queue = tmp_path / "deferred-toasts.json"
    queue.write_bytes(
        rb'{"version":1,"entries":[["\ud800held title",'
        rb'"held body"]],"overflow":0,"overflow_keys":[],'
        rb'"overflow_saturated":false}')
    lane = ToastLane(queue_path=queue, paused_fn=lambda: True)
    assert lane.persistence_error == ""
    assert lane.deferred_count == 1
    title, _body = lane._deferred[0]
    assert "\ud800" not in title
    script = build_powershell_script(
        "t\ud800\x1b[31m", "b\x00", "app")
    script.encode("ascii")
    lane2 = ToastLane(queue_path=queue,
                      paused_fn=lambda: False)
    results = lane2.flush_deferred()
    assert len(results) == 1
    assert lane2.deferred_count == 0
    lane3 = ToastLane(queue_path=queue,
                      paused_fn=lambda: False)
    assert lane3.deferred_count == 0
    assert lane3.flush_deferred() == []


def test_scheduler_hard_kill_never_refires(tmp_path):
    from friday.brain.scheduler import Job, Scheduler
    from friday.profile import ProfileGate
    from friday.profile.model import Profile
    now = 1_700_000_000.0

    def make(ran):
        gate = ProfileGate(Profile(
            user_name="T", autonomy_preset="limitless"))
        return Scheduler(
            tmp_path, gate,
            runner=lambda job: ran.append(job.goal)
            or {"status": "done"},
            clock=lambda: now, claim_lease_seconds=60)

    sched = make([])
    sched.create(Job(goal="once-job", kind="once",
                     run_at=now + 60))
    sched.close()
    marker = tmp_path / "ran.txt"
    code = textwrap.dedent(f"""
        import os, sys
        os.environ.update(
            JARVIS_ALLOW_UNAUTHENTICATED_LOCAL="1",
            JARVIS_DRY_RUN="1", JARVIS_NO_SURFACE="1",
            JARVIS_DISABLE_VOICE_AUTOSTART="1")
        sys.path.insert(0, {os.getcwd()!r})
        from friday.brain.scheduler import Scheduler
        from friday.profile import ProfileGate
        from friday.profile.model import Profile
        gate = ProfileGate(Profile(
            user_name="T", autonomy_preset="limitless"))
        def runner(job):
            with open({str(marker)!r}, "a", encoding="utf-8") as fh:
                fh.write(job.goal + "\\n")
            os._exit(137)
        sched = Scheduler({str(tmp_path)!r}, gate,
                          runner=runner,
                          clock=lambda: {now + 61},
                          claim_lease_seconds=60)
        sched.run_due({now + 61})
        """)
    proc = subprocess.run([sys.executable, "-c", code],
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=90)
    assert proc.returncode == 137, proc.stderr[-500:]
    assert marker.read_text(encoding="utf-8") == "once-job\n"
    ran = []
    sched = make(ran)
    out = sched.run_due(now + 62)
    assert ran == []
    assert out[0]["status"] == "claimed_elsewhere"
    sched.close()
    sched = make(ran)
    out = sched.run_due(now + 200)
    assert ran == []
    assert out[0]["status"] == "landed_unknown"
    sched.close()
    sched = make(ran)
    assert sched.run_due(now + 100000) == []
    assert ran == []
    sched.close()
    assert marker.read_text(encoding="utf-8") == "once-job\n"


def test_backup_restore_utf16_log_history_salvaged(tmp_path):
    from friday.events.store import EventStore
    from friday.hardening.core import (
        backup_profile, restore_profile)
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    store.save(Profile(user_name="Hal",
                       autonomy_preset="limitless"))
    folder = store.profile_dir("Hal")
    kernel_dir = folder / "kernel-memory"
    kernel_dir.mkdir(exist_ok=True)
    (kernel_dir / "events.jsonl").write_bytes(
        _utf8_log(tmp_path).decode().encode("utf-16"))
    dest = tmp_path / "backup.zip"
    backup_profile(folder, dest)
    restored_root = tmp_path / "restored"
    result = restore_profile(dest, restored_root)
    restored_log = (restored_root / result["folder"]
                    / "kernel-memory" / "events.jsonl")
    replayed = EventStore(str(restored_log))
    assert [e.id for e in replayed.replay()] == ["e1", "e2"]
    assert replayed.last_replay_skipped == 0
    with pytest.raises(FileExistsError):
        restore_profile(dest, root)
    assert (kernel_dir / "events.jsonl").exists()


def test_offline_honest_with_degraded_notices_standing():
    from friday.hardening.doctor import doctor_report
    report = doctor_report(
        local_model=False,
        install={"kind": "source", "profile_writable": True,
                 "degraded_notices": ["events.jsonl had 1 "
                                       "corrupt line"]})
    json.dumps(report).encode("utf-8")
    checks = {c["name"]: c for c in report["checks"]}
    assert checks["install"]["status"] == "warn"
    assert "1 notice(s)" in checks["install"]["detail"]
    assert "offline" in checks["offline_drill"]["detail"].lower()
