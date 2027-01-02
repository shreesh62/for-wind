"""suite67 fix B holdouts: pre-save heal notice/refusal.

Reproduced first on 686d89f7: the prod30 pre-lock
linked/wrong-type heal in _save_pending intercepted a
directory that appeared after load before the kind-aware
quarantine lane, so a successful quarantine reported a
bare "not a regular file" (no "directory"), and a failed
quarantine rename bubbled up as a generic "pending save
failed" with no refusing-to-overwrite record. The heal
must name the entry it preserved (directory/link/special
file, judged on the quarantine dest), a quarantine
failure must refuse the save with the entry preserved
and in-memory clarify kept, and a later save must
recover once the holder releases or the blocker is gone.
Synthetic tmp data only.
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import time
from types import SimpleNamespace

import pytest

_NAME = "pending-conversation.json"
_CHILD = "keep.txt"
_PRECIOUS = "precious-sync-artifact"
_SESSION = "chat"
_QUESTION = "which goal exactly?"
_CORRUPT_MARK = ".corrupt-"


def _engine(tmp_path):
    from friday.conversation.engine import ConversationEngine
    from friday.profile import Profile, ProfileGate
    profile = Profile(user_name="Test",
                      autonomy_preset="limitless",
                      language="hinglish")
    panel = SimpleNamespace(
        profile=profile, gate=ProfileGate(profile),
        operator=None, kill=SimpleNamespace(tripped=False),
        paused=False, profile_dir=tmp_path,
        surface_status="attached",
        memory=SimpleNamespace(
            add_event=lambda *a, **k: None))
    return ConversationEngine(panel)


def _seed_pending(tmp_path):
    data = {_SESSION: {
        "kind": "clarify", "question": _QUESTION,
        "created": time.time(), "intent": "answer",
        "slots": {}, "needs": ["goal"], "ambiguous": "",
        "raw": "hi there"}}
    path = tmp_path / _NAME
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _make_dir_state(tmp_path):
    path = tmp_path / _NAME
    path.mkdir()
    (path / _CHILD).write_text(_PRECIOUS, encoding="utf-8")
    return path


def _quarantines(tmp_path):
    return [p for p in tmp_path.iterdir()
            if _CORRUPT_MARK in p.name]


def _refuse_rename(monkeypatch):
    import friday.atomic_io as atomic_io

    def _boom(src, dst):
        raise OSError("rename refused by holder")

    monkeypatch.setattr(atomic_io, "rename_atomic", _boom)


def test_directory_quarantine_failure_then_holder_releases(
        tmp_path, monkeypatch):
    path = _seed_pending(tmp_path)
    engine = _engine(tmp_path)
    path.unlink()
    _make_dir_state(tmp_path)
    _refuse_rename(monkeypatch)
    engine._save_pending()
    engine._save_pending()
    # Repeated refusal: directory whole, no quarantine
    # churn, clarify kept, refusal named both times.
    assert (path / _CHILD).read_text(
        encoding="utf-8") == _PRECIOUS
    assert _quarantines(tmp_path) == []
    assert "directory" in engine.pending_load_error
    assert "refusing to overwrite" in engine.last_error
    assert _SESSION in engine._pending
    # Holder releases: the next save heals without a
    # restart, preserving the directory exactly once.
    monkeypatch.undo()
    engine._save_pending()
    kept = tmp_path / engine.pending_quarantined
    assert (kept / _CHILD).read_text(
        encoding="utf-8") == _PRECIOUS
    assert len(_quarantines(tmp_path)) == 1
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved[_SESSION]["question"] == _QUESTION
    assert "directory" in engine.pending_load_error
    assert "refusing to overwrite" not in engine.last_error


def test_directory_blocker_removed_externally_recovers(
        tmp_path, monkeypatch):
    path = _seed_pending(tmp_path)
    engine = _engine(tmp_path)
    path.unlink()
    _make_dir_state(tmp_path)
    _refuse_rename(monkeypatch)
    engine._save_pending()
    assert "refusing to overwrite" in engine.last_error
    # The user removes the blocker themselves: saving
    # resumes instead of wedging until restart.
    shutil.rmtree(path)
    monkeypatch.undo()
    engine._save_pending()
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved[_SESSION]["question"] == _QUESTION
    assert _quarantines(tmp_path) == []
    assert "refusing to overwrite" not in engine.last_error


def test_directory_replaced_by_corrupt_file_not_overwritten(
        tmp_path, monkeypatch):
    path = _seed_pending(tmp_path)
    engine = _engine(tmp_path)
    path.unlink()
    _make_dir_state(tmp_path)
    _refuse_rename(monkeypatch)
    engine._save_pending()
    assert "refusing to overwrite" in engine.last_error
    # Blocker swapped for a corrupt regular file: the
    # recovery must judge it, not blind-overwrite it
    # just because the earlier refusal cleared.
    shutil.rmtree(path)
    blob = '{"chat": BROKEN-ONLY-COPY'
    path.write_text(blob, encoding="utf-8")
    monkeypatch.undo()
    engine._save_pending()
    kept = tmp_path / engine.pending_quarantined
    assert kept.read_text(encoding="utf-8") == blob
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved[_SESSION]["question"] == _QUESTION


def test_empty_load_directory_quarantine_failure_refuses(
        tmp_path, monkeypatch):
    engine = _engine(tmp_path)
    path = _make_dir_state(tmp_path)
    _refuse_rename(monkeypatch)
    engine._save_pending()
    assert path.is_dir()
    assert (path / _CHILD).read_text(
        encoding="utf-8") == _PRECIOUS
    assert "directory" in engine.pending_load_error
    assert "refusing to overwrite" in engine.last_error
    assert engine._pending == {}


@pytest.mark.skipif(not hasattr(os, "mkfifo"),
                    reason="no FIFO on this platform")
def test_fifo_quarantine_failure_refuses_then_heals(
        tmp_path, monkeypatch):
    path = _seed_pending(tmp_path)
    engine = _engine(tmp_path)
    path.unlink()
    os.mkfifo(path)
    _refuse_rename(monkeypatch)
    engine._save_pending()
    assert stat.S_ISFIFO(path.lstat().st_mode)
    assert "special file" in engine.pending_load_error
    assert "refusing to overwrite" in engine.last_error
    assert _SESSION in engine._pending
    monkeypatch.undo()
    engine._save_pending()
    kept = tmp_path / engine.pending_quarantined
    assert stat.S_ISFIFO(kept.lstat().st_mode)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved[_SESSION]["question"] == _QUESTION
    assert "not a regular file" in engine.pending_load_error


@pytest.mark.parametrize("kind", ["symlink", "hardlink"])
def test_linked_state_quarantine_failure_refuses_then_heals(
        tmp_path, monkeypatch, kind):
    path = _seed_pending(tmp_path)
    engine = _engine(tmp_path)
    path.unlink()
    outside = tmp_path / "outside.json"
    outside.write_text('{"foreign": true}', encoding="utf-8")
    try:
        if kind == "symlink":
            path.symlink_to(outside)
        else:
            os.link(outside, path)
    except OSError:
        pytest.skip(f"{kind} unavailable here")
    _refuse_rename(monkeypatch)
    engine._save_pending()
    # Link and its target/other name stand untouched.
    assert outside.read_text(
        encoding="utf-8") == '{"foreign": true}'
    assert _quarantines(tmp_path) == []
    assert "link" in engine.pending_load_error
    assert "refusing to overwrite" in engine.last_error
    assert _SESSION in engine._pending
    monkeypatch.undo()
    engine._save_pending()
    assert outside.read_text(
        encoding="utf-8") == '{"foreign": true}'
    assert len(_quarantines(tmp_path)) == 1
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved[_SESSION]["question"] == _QUESTION
    assert "link" in engine.pending_load_error
    assert "refusing to overwrite" not in engine.last_error
