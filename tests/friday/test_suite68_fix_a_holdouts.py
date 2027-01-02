"""suite68 lane A holdouts: event-store link semantics.

Semantics decision (suite68-a): prod31-a deliberately
made the kernel event log heal like the task ledger --
a symlink/hardlink/wrong-type entry at events.jsonl is
quarantined aside exactly once with a notice
(``last_recovery``, kernel degrades health that boot)
and the log restarts at its own path -- instead of
refusing forever. That stands: the event log is kernel
memory, not evidence; the audit trail and toast queue
keep failing closed on a link (suite66) because moving
a linked chain/queue aside would break continuity.
Four pre-prod31 tests pinned refuse-forever and were
updated to this contract.

What must never happen under heal semantics, pinned
here with shapes prod31-a did not use: foreign *valid*
event rows are never imported through a link, appends
and checkpoints never land through a link, a mid-run
swap heals on whichever operation comes first, repeat
damage heals once per incident (not once-ever), an
invalid operation never mutates the swapped entry, and
when the heal cannot land every operation -- checkpoint
included -- refuses typed and visibly instead of
following the link, then recovers once healing works
again (no wedge). Explicit restore through a linked
checkpoint still fails closed.

Synthetic tmp data only; voice off, no PC, no secrets.
"""
from __future__ import annotations

import os

import pytest


@pytest.fixture(autouse=True)
def _local_env(monkeypatch):
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv(
        "JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("JARVIS_PROFILE_DIR", raising=False)


def _link(kind, src, dst):
    try:
        if kind == "symlink":
            os.symlink(src, dst)
        else:
            os.link(src, dst)
    except (OSError, NotImplementedError):
        pytest.skip("links unavailable")


def _quarantines(folder, name):
    return sorted(folder.glob(name + ".corrupt-*"))


def _foreign_log(tmp_path):
    """A real event log with valid signed rows."""
    from friday.events.event import make_event
    from friday.events.store import EventStore
    foreign_dir = tmp_path / "foreign"
    foreign_dir.mkdir()
    foreign = foreign_dir / "events.jsonl"
    store = EventStore(str(foreign))
    store.append(make_event(
        "foreign.secret", "other", 1, {"adopt": "never"}))
    store.append(make_event("foreign.second", "other", 2))
    return foreign, foreign.read_bytes()


@pytest.mark.parametrize("kind", ["symlink", "hardlink"])
def test_valid_foreign_rows_never_imported(tmp_path, kind):
    from friday.events.event import make_event
    from friday.events.store import EventStore
    foreign, before = _foreign_log(tmp_path)
    mine = tmp_path / "mine"
    mine.mkdir()
    path = mine / "events.jsonl"
    _link(kind, foreign, path)
    store = EventStore(str(path))
    assert "not a regular file" in store.last_recovery
    # Valid foreign rows are not this store's history.
    assert store.scan_corrupt() == 0
    assert list(store.replay()) == []
    store.append(make_event("mine.only", "test", 1))
    cp = store.checkpoint({"mine": True}, 1)
    assert store.load_checkpoint(cp) == ({"mine": True}, 1)
    assert [e.event_type for e in store.replay()] == [
        "mine.only"]
    # Nothing was appended through the alias, and no lock
    # sidecar was resolved into the foreign folder.
    assert foreign.read_bytes() == before
    assert sorted(p.name for p in foreign.parent.iterdir()
                  if p.name.endswith(".lock")) == [
        "events.jsonl.lock"]
    # Exactly once: repeated ops and a fresh store move
    # nothing more and raise no second notice.
    assert len(_quarantines(mine, "events.jsonl")) == 1
    again = EventStore(str(path))
    assert again.last_recovery == ""
    assert [e.event_type for e in again.replay()] == [
        "mine.only"]
    assert len(_quarantines(mine, "events.jsonl")) == 1
    assert foreign.read_bytes() == before


def test_midrun_symlink_swap_heals_on_replay(tmp_path):
    from friday.events.event import make_event
    from friday.events.store import EventStore
    foreign, before = _foreign_log(tmp_path)
    path = tmp_path / "events.jsonl"
    store = EventStore(str(path))
    store.append(make_event("mine.before", "test", 1))
    path.unlink()
    _link("symlink", foreign, path)
    # Replay is the first op after the swap: it must not
    # present the foreign rows as this store's history.
    assert list(store.replay()) == []
    assert "not a regular file" in store.last_recovery
    store.append(make_event("mine.after", "test", 2))
    assert [e.event_type for e in store.replay()] == [
        "mine.after"]
    assert foreign.read_bytes() == before
    assert len(_quarantines(tmp_path, "events.jsonl")) == 1


def test_midrun_directory_swap_heals_on_checkpoint(
        tmp_path):
    from friday.events.event import make_event
    from friday.events.store import EventStore
    path = tmp_path / "events.jsonl"
    store = EventStore(str(path))
    store.append(make_event("mine.before", "test", 1))
    path.unlink()
    path.mkdir()
    (path / "inner.txt").write_text(
        "preserved", encoding="utf-8")
    # Checkpoint is the first op after the swap.
    cp = store.checkpoint({"x": 2}, 2)
    assert "not a regular file" in store.last_recovery
    assert store.load_checkpoint(cp) == ({"x": 2}, 2)
    assert list(store.replay()) == []
    kept = _quarantines(tmp_path, "events.jsonl")
    assert len(kept) == 1
    assert (kept[0] / "inner.txt").read_text(
        encoding="utf-8") == "preserved"


def test_repeat_damage_heals_once_per_incident(tmp_path):
    from friday.events.event import make_event
    from friday.events.store import EventStore
    foreign, before = _foreign_log(tmp_path)
    path = tmp_path / "events.jsonl"
    _link("hardlink", foreign, path)
    store = EventStore(str(path))
    store.append(make_event("mine.one", "test", 1))
    assert len(_quarantines(tmp_path, "events.jsonl")) == 1
    # A second, separate swap is a new incident: it heals
    # again (exactly once), it does not wedge on the
    # first recovery or import the foreign rows.
    path.unlink()
    _link("symlink", foreign, path)
    store.append(make_event("mine.two", "test", 2))
    assert [e.event_type for e in store.replay()] == [
        "mine.two"]
    assert len(_quarantines(tmp_path, "events.jsonl")) == 2
    assert foreign.read_bytes() == before
    assert EventStore(str(path)).last_recovery == ""
    assert len(_quarantines(tmp_path, "events.jsonl")) == 2


def test_invalid_ops_do_not_mutate_swapped_link(tmp_path):
    from friday.events.event import make_event
    from friday.events.store import EventStore
    foreign, before = _foreign_log(tmp_path)
    path = tmp_path / "events.jsonl"
    store = EventStore(str(path))
    store.append(make_event("mine.before", "test", 1))
    path.unlink()
    _link("symlink", foreign, path)
    # Refused operations validate before healing, so the
    # swapped entry is left exactly as found.
    with pytest.raises(TypeError):
        store.append(object())
    with pytest.raises(ValueError):
        store.checkpoint({"bad": (1, 2)}, 1)
    with pytest.raises(ValueError):
        list(store.replay(from_logical_time=-1))
    assert path.is_symlink()
    assert store.last_recovery == ""
    assert _quarantines(tmp_path, "events.jsonl") == []
    # The first valid op then heals exactly once.
    assert list(store.replay()) == []
    assert len(_quarantines(tmp_path, "events.jsonl")) == 1
    assert foreign.read_bytes() == before


@pytest.mark.parametrize(
    "kind", ["symlink", "hardlink", "dir"])
def test_unhealable_entry_fails_closed_then_recovers(
        tmp_path, kind, monkeypatch):
    import friday.atomic_io as atomic_io
    from friday.events.event import make_event
    from friday.events.store import EventStore
    foreign, before = _foreign_log(tmp_path)
    mine = tmp_path / "mine"
    mine.mkdir()
    path = mine / "events.jsonl"
    if kind == "dir":
        path.mkdir()
        (path / "inner.txt").write_text(
            "preserved", encoding="utf-8")
    else:
        _link(kind, foreign, path)

    def _cannot_quarantine(_path):
        raise OSError("quarantine unavailable")

    monkeypatch.setattr(
        atomic_io,
        "recover_linked_or_wrong_type_state_file",
        _cannot_quarantine)
    store = EventStore(str(path))
    assert store.last_recovery == ""
    # Every operation refuses typed; none follows the
    # link, imports foreign rows, or mints a checkpoint
    # against a foreign/unusable log.
    with pytest.raises(ValueError):
        store.append(make_event("mine.only", "test", 1))
    with pytest.raises(ValueError):
        list(store.replay())
    with pytest.raises(ValueError):
        store.scan_corrupt()
    with pytest.raises(ValueError):
        store.checkpoint({"mine": True}, 1)
    assert foreign.read_bytes() == before
    assert not list(mine.glob("*.checkpoint.*.json"))
    assert _quarantines(mine, "events.jsonl") == []
    # Healing works again: the next op recovers instead
    # of wedging forever on the earlier failure.
    monkeypatch.undo()
    store.append(make_event("mine.only", "test", 1))
    assert "not a regular file" in store.last_recovery
    assert [e.event_type for e in store.replay()] == [
        "mine.only"]
    assert foreign.read_bytes() == before
    assert len(_quarantines(mine, "events.jsonl")) == 1


def test_linked_checkpoint_restore_still_refused(tmp_path):
    # The log heals; explicit restore does not. A linked
    # checkpoint is never loaded and never presented as
    # the latest, however new its name claims to be.
    from friday.events.event import make_event
    from friday.events.store import EventStore
    store = EventStore(str(tmp_path / "events.jsonl"))
    store.append(make_event("mine.only", "test", 1))
    cp = store.checkpoint({"x": 1}, 1)
    forged = tmp_path / (
        "events.jsonl.checkpoint.99.9999999999999.json")
    _link("symlink", cp, forged)
    with pytest.raises(ValueError, match="linked"):
        store.load_checkpoint(str(forged))
    assert store.latest_checkpoint() == cp
    hard = tmp_path / (
        "events.jsonl.checkpoint.98.9999999999998.json")
    _link("hardlink", cp, hard)
    with pytest.raises(ValueError, match="linked"):
        store.load_checkpoint(str(hard))
    # The alias also makes the original name read as
    # linked, so no checkpoint is presented at all --
    # fail closed, and removing the alias restores the
    # very same checkpoint (audit-shape reversibility).
    assert store.latest_checkpoint() is None
    hard.unlink()
    assert store.latest_checkpoint() == cp
    assert store.load_checkpoint(cp) == ({"x": 1}, 1)
