"""suite52 fix B holdouts: directory-as-pending-state.

Reproduced first on 8f53a8bf: pending-conversation.json
as a directory read as absent at load (silent, no load
error) and as absent on save, so the atomic replace onto
the directory died with IsADirectoryError on every save
and clarify state never persisted again. The directory
must be quarantined whole by rename (contents intact) or
refused honestly, never overwritten or destroyed, and
recovery must keep in-memory clarify and save fresh.
Synthetic tmp data only.
"""
from __future__ import annotations

import json
import os
import stat
import time
from types import SimpleNamespace

import pytest

_NAME = "pending-conversation.json"
_CHILD = "keep.txt"
_NESTED = "nested"
_LEAF = "leaf.txt"
_PRECIOUS = "precious-sync-artifact"
_LEAF_TEXT = "nested-only-copy"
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
    nested = path / _NESTED
    nested.mkdir()
    (nested / _LEAF).write_text(_LEAF_TEXT, encoding="utf-8")
    return path


def _assert_dir_preserved(kept):
    assert kept.is_dir()
    assert (kept / _CHILD).read_text(
        encoding="utf-8") == _PRECIOUS
    assert (kept / _NESTED / _LEAF).read_text(
        encoding="utf-8") == _LEAF_TEXT


def _quarantines(tmp_path):
    return [p for p in tmp_path.iterdir()
            if _CORRUPT_MARK in p.name]


def test_directory_state_at_load_quarantined_intact(
        tmp_path):
    path = _make_dir_state(tmp_path)
    engine = _engine(tmp_path)
    assert engine._pending == {}
    assert "directory" in engine.pending_load_error
    assert "corrupt" in engine.pending_load_error
    kept = tmp_path / engine.pending_quarantined
    _assert_dir_preserved(kept)
    assert not path.exists()
    engine._save_pending()
    assert json.loads(path.read_text(
        encoding="utf-8")) == {}
    engine._save_pending()
    assert len(_quarantines(tmp_path)) == 1
    _assert_dir_preserved(kept)
    restarted = _engine(tmp_path)
    assert restarted.pending_load_error == ""
    assert restarted._pending == {}


def test_directory_appearing_after_empty_load(tmp_path):
    engine = _engine(tmp_path)
    path = _make_dir_state(tmp_path)
    engine._save_pending()
    kept = tmp_path / engine.pending_quarantined
    _assert_dir_preserved(kept)
    assert path.is_file()
    assert json.loads(path.read_text(
        encoding="utf-8")) == {}
    assert "directory" in engine.pending_load_error
    engine._save_pending()
    assert len(_quarantines(tmp_path)) == 1


def test_empty_directory_appearing_after_empty_load(
        tmp_path):
    engine = _engine(tmp_path)
    path = tmp_path / _NAME
    path.mkdir()
    engine._save_pending()
    kept = tmp_path / engine.pending_quarantined
    assert kept.is_dir()
    assert list(kept.iterdir()) == []
    assert json.loads(path.read_text(
        encoding="utf-8")) == {}


def test_directory_replacing_loaded_state_keeps_clarify(
        tmp_path):
    path = _seed_pending(tmp_path)
    engine = _engine(tmp_path)
    assert _SESSION in engine._pending
    path.unlink()
    _make_dir_state(tmp_path)
    engine._save_pending()
    kept = tmp_path / engine.pending_quarantined
    _assert_dir_preserved(kept)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved[_SESSION]["question"] == _QUESTION
    assert _SESSION in engine._pending
    restarted = _engine(tmp_path)
    assert restarted._pending[_SESSION].question == _QUESTION
    _assert_dir_preserved(kept)


def test_directory_quarantine_failure_refuses(tmp_path,
                                                monkeypatch):
    path = _seed_pending(tmp_path)
    engine = _engine(tmp_path)
    path.unlink()
    _make_dir_state(tmp_path)
    import friday.atomic_io as atomic_io

    def _boom(src, dst):
        raise OSError("rename refused by holder")

    monkeypatch.setattr(atomic_io, "replace_atomic", _boom)
    engine._save_pending()
    _assert_dir_preserved(path)
    assert "refusing to overwrite" in engine.last_error
    assert "directory" in engine.pending_load_error
    assert _SESSION in engine._pending
    assert _quarantines(tmp_path) == []


def test_corrupt_bytes_after_empty_load_still_quarantined(
        tmp_path):
    engine = _engine(tmp_path)
    path = tmp_path / _NAME
    blob = b"\xff\xfe torn \x00 write"
    path.write_bytes(blob)
    engine._save_pending()
    kept = tmp_path / engine.pending_quarantined
    assert kept.read_bytes() == blob
    assert json.loads(path.read_text(
        encoding="utf-8")) == {}


@pytest.mark.skipif(not hasattr(os, "mkfifo"),
                    reason="no FIFO on this platform")
def test_fifo_appearing_after_empty_load_quarantined(
        tmp_path):
    engine = _engine(tmp_path)
    path = tmp_path / _NAME
    os.mkfifo(path)
    engine._save_pending()
    kept = tmp_path / engine.pending_quarantined
    assert stat.S_ISFIFO(kept.lstat().st_mode)
    assert json.loads(path.read_text(
        encoding="utf-8")) == {}
    assert "not a regular file" in engine.pending_load_error
