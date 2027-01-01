"""suite58 fix-c holdouts: unseen shapes beyond the 4.

(1) BOM'd garbage pointer bytes decode cleanly as
    UTF-16/32 (prod21 editor tolerance) into an
    implausible "slug": boot must call it corrupt
    (visible) and the next pointer write must
    quarantine the exact bytes, never erase them --
    while a genuine editor-encoded pointer, a readable
    missing name, and a resolvable non-ASCII display
    name keep their semantics.
(2) A stale tick whose candidate is superseded during
    validation -- peer pauses or reschedules it -- must
    not fire it; the occurrence-exact claim arbitrates.
    The prod21 stranded-row quarantine (far-future
    recurring) must survive the validate-seam split,
    and a far-future once job stays untouched.

Synthetic tmp data only; voice off, no PC, no sends,
no secrets.
"""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _local_env(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("JARVIS_PROFILE_DIR", raising=False)
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def _store(tmp_path):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    store.create(Profile(user_name="Alice"))
    store.create(Profile(user_name="Bob"))
    store.set_active("Bob")
    return root, store


@pytest.mark.parametrize("corrupt", (
    b"\xff\xfe\x00alice-garbage",      # UTF-16LE BOM + shifted ASCII
    b"\xfe\xffalice-garbage\x00",      # UTF-16BE BOM + shifted ASCII
    b"\xff\xfe\x00\x00alice-garbage",  # UTF-32 BOM + shifted ASCII
    b"folder:alice\x00bob",            # embedded NUL
    b"alice\nbob",                     # multi-line
    "folder:../alice".encode(),        # separator escape
    ("x" * 200).encode(),              # oversized value
))
def test_implausible_pointer_corrupt_quarantined(
        tmp_path, corrupt):
    root, store = _store(tmp_path)
    (root / "active-profile.txt").write_bytes(corrupt)
    assert store.active_profile() is None
    assert "corrupt" in store.active_pointer_error
    assert store.claim_active("alice")
    kept = list(root.glob("active-profile.txt.corrupt-*"))
    assert len(kept) == 1
    assert kept[0].read_bytes() == corrupt
    assert store.active_profile() == "alice"
    assert store.active_pointer_error == ""


@pytest.mark.parametrize("raw", (
    "folder:bob".encode("utf-16"),
    "folder:bob".encode("utf-32"),
    b"\xef\xbb\xbffolder:bob",
    "bob".encode("utf-16-le"),
    "Bob".encode("utf-16"),
))
def test_editor_encoded_pointer_still_honoured(tmp_path, raw):
    root, store = _store(tmp_path)
    (root / "active-profile.txt").write_bytes(raw)
    assert store.active_profile() == "bob"
    assert store.active_pointer_error == ""
    assert not list(root.glob("active-profile.txt.corrupt-*"))


def test_readable_missing_pointer_named_not_corrupt(tmp_path):
    root, store = _store(tmp_path)
    (root / "active-profile.txt").write_bytes(
        "folder:ghost".encode("utf-16"))
    assert store.active_profile() is None
    assert "ghost" in store.active_pointer_error
    assert "corrupt" not in store.active_pointer_error


def test_resolvable_non_ascii_display_name_pointer(tmp_path):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    created = store.create(Profile(user_name="田中"))
    (root / "active-profile.txt").write_bytes(
        "田中".encode("utf-16"))
    assert store.active_profile() == created.name
    assert store.active_pointer_error == ""
    assert not list(root.glob("active-profile.txt.corrupt-*"))


# ------------------------------------------- stale tick, new shapes
def _scheduler(root, now, ran):
    from friday.brain.scheduler import Scheduler
    from friday.profile import ProfileGate
    from friday.profile.model import Profile
    return Scheduler(
        root, ProfileGate(Profile(
            user_name="T", autonomy_preset="limitless")),
        runner=lambda job: ran.append(job.goal)
        or {"status": "done"},
        clock=lambda: now[0])


@pytest.mark.parametrize("mode", ("pause", "reschedule"))
def test_stale_tick_peer_supersedes_during_validate(
        tmp_path, mode):
    from friday.brain.scheduler import Job
    now = [1_700_000_000.0]
    ran = []
    first = _scheduler(tmp_path, now, ran)
    second = _scheduler(tmp_path, now, ran)
    job = first.create(Job(
        goal="once job", kind="once", run_at=now[0] + 60))
    now[0] += 61
    original = second._validate_runnable
    acted = []

    def peer_supersedes(candidate):
        if not acted:
            acted.append(True)
            if mode == "pause":
                first.pause(job.id)
            else:
                first.update(job.id, run_at=now[0] + 3600)
        return original(candidate)

    second._validate_runnable = peer_supersedes
    results = second.run_due(now[0])
    assert ran == []
    assert [r["status"] for r in results] == [
        "claimed_elsewhere"]
    if mode == "pause":
        assert second.run_due(now[0] + 7200) == []
        assert ran == []
    else:
        assert second.run_due(now[0] + 3601)[0][
            "status"] == "done"
        assert ran == ["once job"]
    first.close()
    second.close()


def test_stale_tick_peer_runs_during_claim(tmp_path):
    from friday.brain.scheduler import Job
    now = [1_700_000_000.0]
    ran = []
    first = _scheduler(tmp_path, now, ran)
    second = _scheduler(tmp_path, now, ran)
    job = first.create(Job(
        goal="daily job", kind="daily", daily_time="09:00"))
    now[0] = first.get(job.id).next_run + 10
    original = second._claim
    acted = []

    def peer_runs_first(candidate, when):
        if not acted:
            acted.append(True)
            first.run_due(now[0])
        return original(candidate, when)

    second._claim = peer_runs_first
    results = second.run_due(now[0])
    assert ran == ["daily job"]
    assert [r["status"] for r in results] == [
        "claimed_elsewhere"]
    assert first.get(job.id).next_run > now[0] + 3600
    first.close()
    second.close()


def test_stranded_recurring_still_quarantined(tmp_path):
    import sqlite3
    from friday.brain.scheduler import Job
    now = [1_700_000_000.0]
    ran = []
    sched = _scheduler(tmp_path, now, ran)
    sched.create(Job(goal="iv", kind="interval",
                     interval_seconds=3600,
                     run_at=now[0] + 3600))
    sched.create(Job(goal="far once", kind="once",
                     run_at=now[0] + 10 * 365 * 86400))
    sched.close()
    con = sqlite3.connect(tmp_path / "brain.db")
    con.execute(
        "UPDATE jobs SET next_run=? WHERE goal='iv'",
        (now[0] + 10 * 365 * 86400,))
    con.commit()
    con.close()
    sched = _scheduler(tmp_path, now, ran)
    results = sched.run_due(now[0])
    assert ran == []
    assert [r["status"] for r in results] == ["invalid"]
    assert [j.goal for j in sched.list()] == ["far once"]
    assert sched.run_due(now[0] + 1000) == []
    sched.close()
