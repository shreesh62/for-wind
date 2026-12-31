"""suite48 fix B holdouts: corrupt-quarantine identity.

Suite48 (69524/16) lost six corrupt-store tests with
quarantined=None / recovered-sibling paths. Root cause:
prod11-a made quarantine signature-checked under the lock,
but the signature is metadata (dev/ino/size/mtime/ctime)
and merely reading the corrupt file moves ctime on
relatime filesystems (btrfs/overlayfs atime update), as do
chmod/utime. The mismatch was read as "peer already
recovered", the retry failed on the same corrupt file,
and the one-shot quarantine budget was already spent.

Contract pinned here, final end states only: corrupt
bytes are preserved byte-exact in quarantine, the store
recovers fresh at the same path, the quarantined
attribute/path is honest, and a race loser reloads the
peer's fresh store without moving it and without losing
the quarantine evidence. Synthetic tmp data only.
"""
from __future__ import annotations

import os
import sqlite3
import threading
import time
from pathlib import Path

import friday.sqlite_guard as guard
from friday.atomic_io import file_signature

RAW = b"\xff\xfe not a database \x80\x81" * 64


def _init(conn):
    conn.execute(
        "CREATE TABLE IF NOT EXISTS t (x INTEGER)")


def _peer_quarantine_and_fresh(path, rows=(7,)):
    """Peer instance: quarantine the corrupt DB byte-exact
    and create a fresh store with rows, in the window
    between the loser's judgement and its quarantine."""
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


# -- metadata-only signature moves are not a peer recovery

def test_chmod_utime_touch_still_quarantines_byte_exact(
        tmp_path):
    path = tmp_path / "s.db"
    path.write_bytes(RAW)
    (tmp_path / "s.db-wal").write_bytes(b"wal-bytes")
    sig = file_signature(path)
    os.chmod(path, 0o640)
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns,
                       st.st_mtime_ns + 1_000_000))
    assert file_signature(path) != sig
    dest = guard.quarantine_db_files(path, sig)
    assert dest and dest != "unmovable"
    assert Path(dest).read_bytes() == RAW
    assert Path(dest + "-wal").read_bytes() == b"wal-bytes"
    assert not path.exists()


def test_open_resilient_metadata_touch_recovers_same_path(
        tmp_path):
    path = tmp_path / "s.db"
    path.write_bytes(RAW)

    def touching_init(conn):
        # Simulates the relatime ctime bump the open itself
        # causes on btrfs/overlayfs (suite48), plus a
        # permission tightening by another tool.
        os.chmod(path, 0o600)
        _init(conn)

    conn, quarantined, effective = guard.open_resilient(
        path, touching_init)
    try:
        assert effective == path
        assert quarantined and quarantined != "unmovable"
        assert Path(quarantined).read_bytes() == RAW
        conn.execute("INSERT INTO t VALUES (1)")
        conn.commit()
        assert conn.execute(
            "SELECT x FROM t").fetchall() == [(1,)]
    finally:
        conn.close()


def test_old_atime_store_quarantines_on_any_filesystem(
        tmp_path):
    # atime/mtime far in the past: the first read is
    # exactly the relatime shape that bumps ctime.
    from friday.brain.memory import ProfileMemory
    (tmp_path / "memory").mkdir()
    target = tmp_path / "memory" / "memory.db"
    target.write_bytes(RAW)
    old = time.time() - 86400 * 30
    os.utime(target, (old, old))
    pm = ProfileMemory(tmp_path)
    try:
        assert pm.quarantined
        assert pm.quarantined != "unmovable"
        assert Path(pm.quarantined).read_bytes() == RAW
        assert pm.path == target
        pm.add_fact("recovered fact alpha")
        assert pm.search("alpha")
    finally:
        pm.close()


def test_integrity_corrupt_metadata_touch_quarantines(
        tmp_path):
    # Valid header, garbage body: integrity-proven
    # corruption, not header-proven.
    path = tmp_path / "s.db"
    raw = b"SQLite format 3\x00" + b"\xde\xad" * 500
    path.write_bytes(raw)
    sig = file_signature(path)
    os.chmod(path, 0o640)
    dest = guard.quarantine_if_corrupt(path)
    assert dest and dest != "unmovable"
    assert Path(dest).read_bytes() == raw
    assert not path.exists()
    assert sig != file_signature(path)


# -- race loser: peer fresh preserved, evidence reported

def test_peer_fresh_evidence_reported_not_moved(tmp_path):
    path = tmp_path / "s.db"
    path.write_bytes(RAW)
    sig = file_signature(path)
    evidence = _peer_quarantine_and_fresh(path)
    dest = guard.quarantine_db_files(path, sig)
    assert dest == str(evidence)
    assert evidence.read_bytes() == RAW
    conn = sqlite3.connect(str(path))
    try:
        assert conn.execute(
            "SELECT x FROM t").fetchall() == [(7,)]
    finally:
        conn.close()


def test_peer_absent_evidence_reported(tmp_path):
    path = tmp_path / "s.db"
    path.write_bytes(RAW)
    sig = file_signature(path)
    evidence = path.with_name("s.corrupt-1700000000-peer1234.db")
    path.replace(evidence)
    assert guard.quarantine_db_files(path, sig) \
        == str(evidence)
    assert evidence.read_bytes() == RAW


def test_peer_empty_fresh_not_moved_evidence_reported(
        tmp_path):
    path = tmp_path / "s.db"
    path.write_bytes(RAW)
    sig = file_signature(path)
    evidence = path.with_name("s.corrupt-1700000000-peer1234.db")
    path.replace(evidence)
    path.write_bytes(b"")  # peer created, not yet written
    assert guard.quarantine_db_files(path, sig) \
        == str(evidence)
    assert path.read_bytes() == b""


def test_peer_same_size_fresh_mtime_restored_not_moved(
        tmp_path):
    # Adversarial peer replacement: fresh valid DB padded
    # to the corrupt size, mtime restored. Metadata cannot
    # tell them apart; content state must.
    fresh_src = tmp_path / "fresh.db"
    conn = sqlite3.connect(str(fresh_src))
    conn.execute("CREATE TABLE t (x INTEGER)")
    conn.execute("INSERT INTO t VALUES (9)")
    conn.commit()
    conn.close()
    fresh = fresh_src.read_bytes()
    raw = b"z" * len(fresh)
    path = tmp_path / "s.db"
    path.write_bytes(raw)
    st = path.stat()
    sig = file_signature(path)
    evidence = path.with_name("s.corrupt-1700000000-peer1234.db")
    path.replace(evidence)
    path.write_bytes(fresh)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    dest = guard.quarantine_db_files(path, sig)
    assert dest == str(evidence)
    assert path.read_bytes() == fresh


def test_open_resilient_peer_race_reloads_fresh_with_evidence(
        tmp_path, monkeypatch):
    path = tmp_path / "brain.db"
    path.write_bytes(RAW)
    real = guard.quarantine_db_files
    evidence_holder = {}

    def peer(p, expected=None):
        # Old-style two-argument wrapper: the content
        # identity rides on the signature it forwards.
        evidence_holder["evidence"] = \
            _peer_quarantine_and_fresh(Path(p), rows=(3, 4))
        return real(p, expected)

    monkeypatch.setattr(guard, "quarantine_db_files", peer)
    conn, quarantined, effective = guard.open_resilient(
        path, _init)
    try:
        assert effective == path
        assert quarantined == str(
            evidence_holder["evidence"])
        assert Path(quarantined).read_bytes() == RAW
        assert conn.execute(
            "SELECT x FROM t ORDER BY x").fetchall() \
            == [(3,), (4,)]
    finally:
        conn.close()
    assert not list(tmp_path.glob("*.recovered-*.db"))


def test_quarantine_if_corrupt_peer_race_reports_evidence(
        tmp_path, monkeypatch):
    path = tmp_path / "brain.db"
    path.write_bytes(RAW)
    real = guard.quarantine_db_files
    holder = {}

    def peer(p, expected=None):
        holder["evidence"] = _peer_quarantine_and_fresh(
            Path(p))
        return real(p, expected)

    monkeypatch.setattr(guard, "quarantine_db_files", peer)
    dest = guard.quarantine_if_corrupt(path)
    assert dest == str(holder["evidence"])
    assert Path(dest).read_bytes() == RAW


def test_old_unrelated_artifact_never_attributed(tmp_path):
    path = tmp_path / "s.db"
    path.write_bytes(RAW)
    sig = file_signature(path)
    # An artifact from a previous incident, same size, but
    # the peer this time left no evidence at all.
    old = tmp_path / "s.corrupt-1600000000-oldold12.db"
    old.write_bytes(b"y" * len(RAW))
    evidence = _peer_quarantine_and_fresh(path)
    evidence.unlink()
    dest = guard.quarantine_db_files(
        path, sig, expected_digest=b"\x00" * 16,
        expected_size=len(RAW),
        since=time.time() + 3600)
    assert dest is None
    conn = sqlite3.connect(str(path))
    try:
        assert conn.execute(
            "SELECT x FROM t").fetchall() == [(7,)]
    finally:
        conn.close()


def test_absent_then_malformed_mid_init_quarantines_created(
        tmp_path):
    # No file at capture: init creates and commits, then
    # reports malformed. The created DB is quarantined
    # (committed batch preserved), recovery is fresh at
    # the same path -- not a peer-race reload of it.
    path = tmp_path / "s.db"
    calls = {"n": 0}

    def init(conn):
        calls["n"] += 1
        conn.execute("CREATE TABLE batch_one (id TEXT)")
        conn.commit()
        if calls["n"] == 1:
            raise sqlite3.DatabaseError(
                "database disk image is malformed")
        conn.execute("CREATE TABLE batch_two (id TEXT)")
        conn.commit()

    conn, quarantined, effective = guard.open_resilient(
        path, init)
    try:
        assert effective == path
        assert quarantined and quarantined != "unmovable"
        tables = {r[0] for r in sqlite3.connect(
            quarantined).execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='table'")}
        assert tables == {"batch_one"}
        assert conn.execute(
            "SELECT count(*) FROM batch_two"
        ).fetchone() == (0,)
    finally:
        conn.close()


# -- repeated / concurrent corruption

def test_repeated_corruption_unique_byte_exact_artifacts(
        tmp_path):
    path = tmp_path / "s.db"
    seen = set()
    for raw in (RAW, RAW + b"second", b"third" * 100):
        path.write_bytes(raw)
        old = time.time() - 86400
        os.utime(path, (old, old))
        conn, quarantined, effective = \
            guard.open_resilient(path, _init)
        try:
            assert effective == path
            assert quarantined not in seen
            assert Path(quarantined).read_bytes() == raw
            seen.add(quarantined)
        finally:
            conn.close()


def test_concurrent_openers_one_corrupt_file(tmp_path):
    path = tmp_path / "s.db"
    path.write_bytes(RAW)
    results = {}
    errors = {}

    def opener(name):
        try:
            conn, quarantined, effective = \
                guard.open_resilient(path, _init)
            results[name] = (conn, quarantined, effective)
        except BaseException as exc:  # noqa: BLE001
            errors[name] = exc

    threads = [threading.Thread(target=opener, args=(n,))
               for n in ("a", "b")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert not errors
    try:
        for conn, quarantined, effective in \
                results.values():
            assert effective == path
            assert quarantined != "unmovable"
        artifacts = list(tmp_path.glob("s.corrupt-*.db"))
        assert artifacts
        assert any(a.read_bytes() == RAW
                   for a in artifacts)
        assert not list(tmp_path.glob("*.recovered-*.db"))
        conn = results["a"][0]
        conn.execute("INSERT INTO t VALUES (5)")
        conn.commit()
        assert results["b"][0].execute(
            "SELECT x FROM t").fetchall() == [(5,)]
    finally:
        for conn, _q, _e in results.values():
            conn.close()
