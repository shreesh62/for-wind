"""prod22-a holdouts: boot/state/TinyASR beyond prod21-a.

Unseen shapes reproduced first on aa234bdc, final end
states only:

(1) TinyASR status called empty/non-executable pieces
    installed and ready, so voice autostart could open
    the mic against an engine that cannot load; a corrupt
    unpacked pack shadowed a good .gz forever; a pack
    path restored as a folder made ensure_pack delete
    the good .gz; wrong-hash/swapped packs decoded
    silently; a missing VAD was never named; a shim that
    stopped being executable raised raw PermissionError
    out of transcribe(). No fallback engine anywhere.
(2) Scheduler corrupt backoff: inf/text/negative
    retry_after quarantined and cancelled the whole job
    (finite absurd already reset and ran, prod21-a), and
    a watcher with absurd finite backoff stranded
    silently forever.
(3) Ledger/audit duplicated or swapped tail rows
    (restore/merge artefacts) verified False and refused
    every append with no boot notice.

Synthetic tmp data only; voice off, no PC, no sends,
no secrets.
"""
from __future__ import annotations

import gzip
import os
import sqlite3
import struct
from types import SimpleNamespace

import pytest


@pytest.fixture(autouse=True)
def _local_env(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.setenv("JARVIS_NO_SURFACE", "1")
    monkeypatch.delenv("JARVIS_PROFILE_DIR", raising=False)
    monkeypatch.delenv("JARVIS_STT_ENGINE", raising=False)
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


LOUD = struct.pack("<h", 8000) * 16000


def _fake_models(tmp_path, *, shim=b"x", packs=True):
    for name in ("hey_jarvis.onnx", "silero_vad.onnx",
                 "kokoro-v1.0.onnx", "voices-v1.0.bin"):
        (tmp_path / name).write_bytes(b"x")
    shim_dir = tmp_path / "tinyasr"
    shim_dir.mkdir(exist_ok=True)
    shim_path = shim_dir / "tinyasr-shim"
    shim_path.write_bytes(shim)
    shim_path.chmod(0o755)
    if packs:
        for name in ("en-ru-uk.tzf.gz", "hi-mr-ur.tzf.gz"):
            (tmp_path / name).write_bytes(gzip.compress(b"pack"))
    return tmp_path


def _profile():
    return SimpleNamespace(language="hinglish", settings={})


# -- TinyASR honest readiness --------------------------------

@pytest.mark.parametrize("shape", (
    "empty_shim", "empty_vad", "empty_pack_gz",
    "empty_unpacked", "garbage_gz", "pack_is_dir"))
def test_tinyasr_unusable_piece_not_ready(tmp_path, shape):
    from friday.voice.interfaces import build_voice_components
    from friday.voice.tinyasr import tinyasr_status
    _fake_models(tmp_path)
    if shape == "empty_shim":
        (tmp_path / "tinyasr" / "tinyasr-shim").write_bytes(b"")
    elif shape == "empty_vad":
        (tmp_path / "silero_vad.onnx").write_bytes(b"")
    elif shape == "empty_pack_gz":
        (tmp_path / "en-ru-uk.tzf.gz").write_bytes(b"")
    elif shape == "empty_unpacked":
        (tmp_path / "en-ru-uk.tzf.gz").unlink()
        (tmp_path / "en-ru-uk.tzf").write_bytes(b"")
    elif shape == "garbage_gz":
        (tmp_path / "en-ru-uk.tzf.gz").write_bytes(b"not gzip")
    elif shape == "pack_is_dir":
        (tmp_path / "en-ru-uk.tzf").mkdir()
    status = tinyasr_status(tmp_path)
    assert status["ready"] is False
    out = build_voice_components(
        _profile(), tmp_path, specs={"cpus": 8, "ram_gb": 16})
    assert out["ready"] is False
    assert out["components"]["stt"] is None
    assert out["stt_engine"] == "missing"
    assert "No fallback" in out["stt_notice"]


@pytest.mark.skipif(os.name == "nt",
                    reason="POSIX exec bit")
def test_tinyasr_nonexec_shim_missing_not_raw_error(tmp_path):
    from friday.voice.interfaces import VoiceDependencyError
    from friday.voice.tinyasr import (
        TinyAsrSTT, resolve_tinyasr_shim, tinyasr_status)
    _fake_models(tmp_path)
    shim = tmp_path / "tinyasr" / "tinyasr-shim"
    shim.chmod(0o644)
    assert resolve_tinyasr_shim(tmp_path) is None
    assert tinyasr_status(tmp_path)["shim"] == "missing"
    assert tinyasr_status(tmp_path)["ready"] is False
    stt = TinyAsrSTT(tmp_path)
    with pytest.raises(VoiceDependencyError,
                       match="shim not installed"):
        stt.transcribe(LOUD)
    # Explicitly handed a shim that cannot exec: typed
    # dependency failure, never raw PermissionError.
    stt = TinyAsrSTT(tmp_path, shim=str(shim))
    with pytest.raises(VoiceDependencyError,
                       match="could not start"):
        stt.transcribe(LOUD)


def test_tinyasr_corrupt_unpacked_healed_from_gz(tmp_path):
    from friday.voice.tinyasr import ensure_pack
    (tmp_path / "en-ru-uk.tzf").write_bytes(b"GARBAGE")
    (tmp_path / "en-ru-uk.tzf.gz").write_bytes(
        gzip.compress(b"real-pack"))
    pack = ensure_pack(tmp_path, "en-ru-uk.tzf")
    assert pack is not None
    assert pack.read_bytes() == b"real-pack"
    # Second call is stable (verified pack already landed).
    assert ensure_pack(
        tmp_path, "en-ru-uk.tzf").read_bytes() == b"real-pack"


def test_tinyasr_pack_dir_keeps_good_gz(tmp_path):
    from friday.voice.tinyasr import ensure_pack
    (tmp_path / "en-ru-uk.tzf").mkdir()
    gz = tmp_path / "en-ru-uk.tzf.gz"
    gz.write_bytes(gzip.compress(b"real-pack"))
    assert ensure_pack(tmp_path, "en-ru-uk.tzf") is None
    # Destination-side failure must not destroy the only
    # good copy; removing the blocker lets it land.
    assert gz.is_file()
    (tmp_path / "en-ru-uk.tzf").rmdir()
    pack = ensure_pack(tmp_path, "en-ru-uk.tzf")
    assert pack is not None
    assert pack.read_bytes() == b"real-pack"


def _pinned_size(filename):
    from friday.onboarding.models import MANIFEST
    return next(s.exact_bytes for s in MANIFEST
                if s.filename == filename)


def test_tinyasr_wrong_hash_pack_refused(tmp_path):
    from friday.voice.tinyasr import ensure_pack
    # Exact pinned size, wrong bytes: hash must refuse it,
    # remove it for re-download, and quarantine the
    # unpacked copy that may have come from it.
    gz = tmp_path / "en-ru-uk.tzf.gz"
    with gz.open("wb") as fh:
        fh.write(b"\x1f\x8b")
        fh.truncate(_pinned_size("en-ru-uk.tzf.gz"))
    (tmp_path / "en-ru-uk.tzf").write_bytes(b"old-pack")
    assert ensure_pack(tmp_path, "en-ru-uk.tzf") is None
    assert not gz.exists()
    assert not (tmp_path / "en-ru-uk.tzf").exists()
    assert list(tmp_path.glob("en-ru-uk.tzf.corrupt-*"))


def test_tinyasr_swapped_pack_refused(tmp_path):
    from friday.voice.tinyasr import (
        ensure_pack, tinyasr_status)
    # The Hindi pack sitting under the English name:
    # its size is the other pack's pin, so it is that
    # pack misplaced, never English recognition.
    gz = tmp_path / "en-ru-uk.tzf.gz"
    with gz.open("wb") as fh:
        fh.write(b"\x1f\x8b")
        fh.truncate(_pinned_size("hi-mr-ur.tzf.gz"))
    assert tinyasr_status(tmp_path)["en-ru-uk.tzf"] == "missing"
    assert ensure_pack(tmp_path, "en-ru-uk.tzf") is None
    assert not gz.exists()


def test_tinyasr_missing_vad_named(tmp_path):
    from friday.voice.interfaces import VoiceDependencyError
    from friday.voice.tinyasr import TinyAsrSTT
    _fake_models(tmp_path)
    (tmp_path / "silero_vad.onnx").unlink()
    stt = TinyAsrSTT(tmp_path)
    with pytest.raises(VoiceDependencyError,
                       match="silero_vad"):
        stt.command()


def test_voice_off_and_unready_never_autostarts(
        tmp_path, monkeypatch):
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile,
        ProfileStore)
    from friday.voice.interfaces import build_voice_components
    models = tmp_path / "models"
    models.mkdir()
    _fake_models(models)
    (models / "en-ru-uk.tzf.gz").write_bytes(b"")  # truncated
    built = build_voice_components(
        _profile(), models, specs={"cpus": 8, "ram_gb": 16})
    assert built["ready"] is False
    profile = Profile(
        user_name="Test User", autonomy_preset="limitless")
    store = ProfileStore(tmp_path / "profiles")
    store.create(profile)
    monkeypatch.delenv(
        "JARVIS_DISABLE_VOICE_AUTOSTART", raising=False)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()),
        production=True)
    try:
        # Voice off by default: no autostart, no mic.
        assert panel.voice_autostart == {"status": "toggle_off"}
        assert panel.voice_loop.status()["running"] is False
        # Even opted in, unready TinyASR keeps listening
        # off; start is never called.
        profile.set_enabled("voice_listening", True)
        panel.voice_components = built
        started = []
        monkeypatch.setattr(
            panel.voice_loop, "start",
            lambda: started.append(True) or {"status": "started"})
        assert panel._maybe_autostart_voice() == {
            "status": "models_missing"}
        assert started == []
        assert panel.voice_loop.status()["running"] is False
    finally:
        panel.close()


# -- concurrent writers --------------------------------------

def test_toast_boot_load_peer_write_not_erased(
        tmp_path, monkeypatch):
    # Peer persists between this lane's boot parse and its
    # signature capture: the lane must not claim the newer
    # file as seen, or its next persist erases the peer's
    # held toast (the prod21 concurrent-writers flake).
    import json as _json
    from friday.toast import ToastLane
    queue = tmp_path / "q.json"

    def lane(paused):
        return ToastLane(
            enabled_fn=lambda: True,
            paused_fn=lambda: paused,
            backend=lambda t, b, a: (True, "ok"),
            queue_path=queue)

    lane(True).send("T1", "body")
    original = ToastLane._parse_queue
    fired = []

    def peer_writes_mid_load(self):
        parsed = original(self)
        if not fired:
            fired.append(True)
            data = _json.loads(queue.read_text(
                encoding="utf-8"))
            data["entries"].append(["T2", "body"])
            queue.write_text(
                _json.dumps(data), encoding="utf-8")
        return parsed

    monkeypatch.setattr(
        ToastLane, "_parse_queue", peer_writes_mid_load)
    booted = lane(True)
    monkeypatch.undo()
    booted.send("T3", "body")
    assert booted.deferred_count == 3
    sent = []
    flush = ToastLane(
        enabled_fn=lambda: True, paused_fn=lambda: False,
        backend=lambda t, b, a: sent.append(t) or (True, "ok"),
        queue_path=queue)
    flush.flush_deferred()
    assert sorted(sent) == ["T1", "T2", "T3"]


# -- scheduler corrupt backoff -------------------------------

def _scheduler(tmp_path, now, ran):
    from friday.brain.scheduler import Scheduler
    from friday.profile import ProfileGate
    from friday.profile.model import Profile
    gate = ProfileGate(Profile(
        user_name="T", autonomy_preset="limitless"))
    return Scheduler(
        tmp_path, gate,
        runner=lambda job: ran.append(job.goal)
        or {"status": "done"},
        clock=lambda: now[0])


def _edit_jobs(tmp_path, sql, params=()):
    con = sqlite3.connect(tmp_path / "brain.db")
    con.execute(sql, params)
    con.commit()
    con.close()


def _notifications(tmp_path):
    con = sqlite3.connect(tmp_path / "brain.db")
    rows = con.execute(
        "SELECT title FROM notifications").fetchall()
    con.close()
    return [row[0] for row in rows]


@pytest.mark.parametrize("sql", (
    "UPDATE jobs SET retry_after=9e999",
    "UPDATE jobs SET retry_after='soon'",
    "UPDATE jobs SET retry_after=-5",
    "UPDATE jobs SET retry_after=1",
))
def test_scheduler_corrupt_retry_after_runs_once(
        tmp_path, sql):
    from friday.brain.scheduler import Job
    now, ran = [1_700_000_000.0], []
    sched = _scheduler(tmp_path, now, ran)
    sched.create(Job(goal="once", kind="once",
                     run_at=now[0] + 60))
    sched.close()
    _edit_jobs(tmp_path, sql)
    now[0] += 61
    sched = _scheduler(tmp_path, now, ran)
    results = sched.run_due(now[0])
    assert ran == ["once"]
    assert results[0]["status"] == "done"
    assert any("backoff reset" in title
               for title in _notifications(tmp_path))
    assert sched.run_due(now[0] + 1000) == []
    assert ran == ["once"]
    sched.close()


def test_scheduler_watcher_absurd_retry_after_runs(tmp_path):
    from friday.brain.scheduler import Job
    now, ran = [1_700_000_000.0], []
    watched = tmp_path / "w.txt"
    watched.write_text("v1", encoding="utf-8")
    sched = _scheduler(tmp_path, now, ran)
    sched.create(Job(goal="watch", kind="watch_file",
                     watch_path=str(watched)))
    sched.run_due(now[0])
    sched.close()
    watched.write_text("v2 changed", encoding="utf-8")
    _edit_jobs(
        tmp_path, "UPDATE jobs SET retry_after=?",
        (now[0] + 10 * 365 * 86400,))
    sched = _scheduler(tmp_path, now, ran)
    results = sched.run_due(now[0] + 10)
    assert ran == ["watch"]
    assert [r["status"] for r in results] == ["done"]
    assert any("backoff reset" in title
               for title in _notifications(tmp_path))
    # Exactly once: no refire, no second reset notice.
    assert sched.run_due(now[0] + 20) == []
    assert ran == ["watch"]
    sched.close()


def test_scheduler_watcher_plausible_backoff_waits(tmp_path):
    from friday.brain.scheduler import Job
    now, ran = [1_700_000_000.0], []
    watched = tmp_path / "w.txt"
    watched.write_text("v1", encoding="utf-8")
    sched = _scheduler(tmp_path, now, ran)
    sched.create(Job(goal="watch", kind="watch_file",
                     watch_path=str(watched)))
    sched.run_due(now[0])
    sched.close()
    watched.write_text("v2 changed", encoding="utf-8")
    _edit_jobs(
        tmp_path, "UPDATE jobs SET retry_after=?",
        (now[0] + 3600,))
    sched = _scheduler(tmp_path, now, ran)
    assert sched.run_due(now[0] + 10) == []
    assert ran == []
    sched.run_due(now[0] + 3601)
    assert ran == ["watch"]
    sched.close()


# -- chain tail duplication / swap ---------------------------

@pytest.mark.parametrize("shape", ("dup_tail", "swap_tail",
                                   "dup_whole"))
def test_ledger_tail_artefact_boot_notice(tmp_path, shape):
    from friday.mechanisms import TaskLedger
    path = tmp_path / "ledger.jsonl"
    ledger = TaskLedger(path)
    ledger.record("t1", "done")
    ledger.record("t2", "done")
    lines = path.read_text(encoding="utf-8").splitlines()
    if shape == "dup_tail":
        lines = lines + [lines[-1]]
    elif shape == "swap_tail":
        lines = list(reversed(lines))
    else:
        lines = lines + lines
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    ledger = TaskLedger(path)
    assert ledger.verify() is False
    assert "forked or duplicated" in ledger.recovered
    with pytest.raises(ValueError):
        ledger.record("t3", "done")


def test_audit_tail_artefact_boot_notice(tmp_path):
    from friday.repair.core import AuditTrail
    path = tmp_path / "repair-audit.jsonl"
    trail = AuditTrail(path)
    trail.record("boot")
    trail.record("again")
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text(
        "\n".join(lines + [lines[-1]]) + "\n",
        encoding="utf-8")
    trail = AuditTrail(path)
    assert trail.verify() is False
    assert "forked or duplicated" in trail.recovered


def test_panel_corrupt_ledger_tail_boot_notice(tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    store.save(Profile(
        user_name="Hal", autonomy_preset="limitless"))
    folder = store.profile_dir("Hal")
    panel = PanelState(store=ProfileStore(root))
    panel.task_ledger.record("t1", "done")
    panel.task_ledger.record("t2", "done")
    panel.close()
    ledger_path = folder / "task-ledger.jsonl"
    lines = ledger_path.read_text(
        encoding="utf-8").splitlines()
    ledger_path.write_text(
        "\n".join(lines + [lines[-1]]) + "\n",
        encoding="utf-8")
    panel = PanelState(store=ProfileStore(root))
    try:
        assert any("forked or duplicated" in note
                   for note in panel.degraded_notices)
    finally:
        panel.close()
