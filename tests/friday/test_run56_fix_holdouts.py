"""Run56 fix holdouts: Windows peer-quarantine evidence
and which trailing-dot canonicalisation.

Run56 (proof59, exact 353aa780, 69798/6): four peer
quarantine tests returned None instead of the peer's
evidence path on Windows, and the trailing-dot which
test expected a canonical hit for a file absent on the
runner. Root causes: file_signature's change field is
FILETIME-based ns on Windows, which the since derivation
discarded as out-of-range, and Windows st_ctime is
creation time, which a rename does not move. A missing
spelled program refusing where existence is decidable
is pinned semantics (run54), so the which proof uses a
real file on Windows and the lexical spelling on POSIX.

Windows shapes are simulated here so the class is pinned
on either host. Synthetic tmp data only.
"""
from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace

import friday.sqlite_guard as guard
from friday.atomic_io import file_signature

RAW = b"\xff\xfe not a database \x80\x81" * 64
_FILETIME_OFFSET_S = 11644473600


def _filetime_ns(unix_seconds):
    return int((unix_seconds + _FILETIME_OFFSET_S) * 1e9)


def _windows_signature(path, judged_at=None):
    """file_signature as Windows spells it: NT ChangeTime
    (FILETIME ns) in the change field, no digest."""
    sig = list(file_signature(path))
    sig[4] = _filetime_ns(
        time.time() if judged_at is None else judged_at)
    sig[5] = None
    return tuple(sig)


def _peer_fresh(path, rows=(7,)):
    evidence = path.with_name(
        f"{path.stem}.corrupt-1700000000-peer1234"
        f"{path.suffix}")
    path.replace(evidence)
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE t (x INTEGER)")
    for row in rows:
        conn.execute("INSERT INTO t VALUES (?)", (row,))
    conn.commit()
    conn.close()
    return evidence


# -- signature change-field conversion ----------------------

def test_signature_since_both_spellings():
    now = time.time()
    assert abs(guard._signature_since(int(now * 1e9))
               - now) < 1
    assert abs(guard._signature_since(_filetime_ns(now))
               - now) < 1
    for bad in (None, 0, -5, "now", 1.5):
        assert guard._signature_since(bad) is None


def test_rename_time_windows_change_not_creation(monkeypatch):
    import friday.atomic_io as atomic_io
    renamed_at = time.time()
    monkeypatch.setattr(
        atomic_io, "_windows_change_time_ns",
        lambda path: _filetime_ns(renamed_at))
    monkeypatch.setattr(guard.os, "name", "nt")
    ancient_creation = SimpleNamespace(
        st_ctime=renamed_at - 86400 * 30)
    assert abs(guard._rename_time(
        "s.corrupt-1-peer.db", ancient_creation)
        - renamed_at) < 1


# -- peer evidence under a Windows-spelled signature --------

def test_peer_fresh_evidence_windows_signature(tmp_path):
    path = tmp_path / "s.db"
    path.write_bytes(RAW)
    sig = _windows_signature(path)
    evidence = _peer_fresh(path)
    assert guard.quarantine_db_files(path, sig) \
        == str(evidence)
    assert evidence.read_bytes() == RAW
    conn = sqlite3.connect(str(path))
    try:
        assert conn.execute(
            "SELECT x FROM t").fetchall() == [(7,)]
    finally:
        conn.close()


def test_peer_absent_evidence_windows_signature(tmp_path):
    path = tmp_path / "s.db"
    path.write_bytes(RAW)
    sig = _windows_signature(path)
    evidence = path.with_name("s.corrupt-1700000000-peer1234.db")
    path.replace(evidence)
    assert guard.quarantine_db_files(path, sig) \
        == str(evidence)
    assert evidence.read_bytes() == RAW


def test_peer_empty_fresh_evidence_windows_signature(tmp_path):
    path = tmp_path / "s.db"
    path.write_bytes(RAW)
    sig = _windows_signature(path)
    evidence = path.with_name("s.corrupt-1700000000-peer1234.db")
    path.replace(evidence)
    path.write_bytes(b"")
    assert guard.quarantine_db_files(path, sig) \
        == str(evidence)
    assert path.read_bytes() == b""


def test_old_artifact_not_attributed_windows_signature(
        tmp_path):
    # Judged an hour after the artifact was renamed into
    # place: it predates the judgement, so it is some
    # earlier incident's copy, never this peer's evidence.
    path = tmp_path / "s.db"
    path.write_bytes(RAW)
    sig = _windows_signature(
        path, judged_at=time.time() + 3600)
    evidence = _peer_fresh(path)
    assert guard.quarantine_db_files(path, sig) is None
    assert evidence.read_bytes() == RAW
    conn = sqlite3.connect(str(path))
    try:
        assert conn.execute(
            "SELECT x FROM t").fetchall() == [(7,)]
    finally:
        conn.close()


# -- which trailing dot/space, unseen spellings -------------

def test_which_trailing_dot_space_unseen(tmp_path):
    from friday.bounded_subprocess import acceptable_which_hit
    tools = tmp_path / "Tools"
    tools.mkdir()
    (tools / "npm.cmd").write_bytes(b"@echo off\r\n")
    plain = str(tools / "npm.cmd")
    if os.name == "nt":
        # Directory-component and repeated trailing
        # dot/space spellings of the real program.
        assert acceptable_which_hit(
            str(tools) + ".\\npm.cmd", "npm") == plain
        assert acceptable_which_hit(
            str(tools) + " \\npm.cmd..", "npm") == plain
        assert acceptable_which_hit(
            plain + ". ", "npm") == plain
        # Missing stays missing however spelled.
        assert acceptable_which_hit(
            str(tools / "gone.cmd") + ".", "gone") is None
    else:
        for found in (r"C:\Tools.\npm.cmd",
                      r"C:\Tools \npm.cmd..",
                      r"C:\Tools\npm.cmd. ",
                      r"C:\Tools\npm.cmd ."):
            assert acceptable_which_hit(found, "npm") == \
                r"C:\Tools\npm.cmd", found
    assert acceptable_which_hit(
        r"C:\Tools\npm.cmd::$DATA", "npm") is None
