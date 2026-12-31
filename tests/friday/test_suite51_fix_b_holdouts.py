"""suite51 fix B holdouts: signature stability vs rewrite.

POSIX ctime moves on metadata-only events (relatime atime
update from a read, chmod), so an unchanged file compared
different between calls. Content digest decides equality
when present; mtime-restored same-size rewrites still
move it on both platforms. Synthetic tmp data only.
"""
from __future__ import annotations

import os
import time

from friday import atomic_io


def _rewrite_same_size(path, text):
    st = path.stat()
    assert len(text.encode("utf-8")) == st.st_size
    path.write_bytes(text.encode("utf-8"))
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))


def test_relatime_atime_drift_stable(tmp_path):
    path = tmp_path / "state.json"
    path.write_bytes(b'{"goal": "alpha"}\n')
    before = atomic_io.file_signature(path)
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns + 10**12,
                       st.st_mtime_ns))
    after = atomic_io.file_signature(path)
    assert after == before
    assert hash(after) == hash(before)


def test_metadata_touch_stable(tmp_path):
    path = tmp_path / "state.json"
    path.write_bytes(b'{"goal": "alpha"}\n')
    before = atomic_io.file_signature(path)
    os.chmod(path, 0o600)
    assert atomic_io.file_signature(path) == before


def test_same_size_mtime_restored_rewrite_moves_posix(tmp_path):
    path = tmp_path / "state.json"
    path.write_bytes(b'{"goal": "alpha panel"}\n')
    before = atomic_io.file_signature(path)
    _rewrite_same_size(path, '{"goal": "omega panel"}\n')
    assert atomic_io.file_signature(path) != before


def test_same_size_rewrite_moves_windows_simulated(
        tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    path.write_bytes(b'{"goal": "alpha panel"}\n')
    monkeypatch.setattr(atomic_io, "_WINDOWS", True)
    monkeypatch.setattr(
        atomic_io, "_windows_change_time_ns",
        lambda p: 133_000_000_000_000_000)
    before = atomic_io.file_signature(path)
    assert atomic_io.file_signature(path) == before
    _rewrite_same_size(path, '{"goal": "omega panel"}\n')
    assert atomic_io.file_signature(path) != before


def test_change_field_still_plausible_timestamp(tmp_path):
    from friday.sqlite_guard import _signature_since
    path = tmp_path / "state.json"
    path.write_bytes(b"{}\n")
    sig = atomic_io.file_signature(path)
    since = _signature_since(sig[4])
    assert since is not None
    assert abs(since - time.time()) < 3600


def test_over_cap_and_directory_degrade(tmp_path):
    big = tmp_path / "big.bin"
    big.write_bytes(b"x" * (8388608 + 1))
    sig = atomic_io.file_signature(big)
    assert sig is not None and sig[5] is None
    assert atomic_io.file_signature(big) == sig
    d = tmp_path / "dir"
    d.mkdir()
    dsig = atomic_io.file_signature(d)
    assert dsig is not None and dsig[5] is None


def test_digest_matches_quarantine_digest(tmp_path):
    from friday.sqlite_guard import _digest_file
    path = tmp_path / "state.db"
    path.write_bytes(b"not a database at all\n")
    sig = atomic_io.file_signature(path)
    assert sig[5] == _digest_file(path)[0]
