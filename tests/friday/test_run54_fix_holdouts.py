"""run54 fix holdouts: Windows signature + device which.

(1) Same-size in-place rewrite with mtime restored was
    stat-invisible on Windows (st_ctime is creation time);
    file_signature must move via NT ChangeTime, or via the
    bounded content digest when that query is unavailable.
(2) Device-namespace spellings of a real PATHEXT program
    resolve to the plain path; UNC spellings refuse; a
    missing spelled program refuses where existence is
    decidable.
Synthetic tmp data only; voice off, no secrets.
"""
from __future__ import annotations

import os

from friday import atomic_io
from friday.bounded_subprocess import acceptable_which_hit


def _rewrite_same_size(path, text):
    st = path.stat()
    assert len(text.encode("utf-8")) == st.st_size
    path.write_bytes(text.encode("utf-8"))
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    st2 = path.stat()
    assert (st2.st_ino, st2.st_mtime_ns, st2.st_size) == \
        (st.st_ino, st.st_mtime_ns, st.st_size)


def test_signature_moves_on_windows_change_time(
        tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    path.write_bytes(b'{"goal": "alpha panel"}\n')
    ticks = iter([111_000_000, 222_000_000])
    monkeypatch.setattr(atomic_io, "_WINDOWS", True)
    monkeypatch.setattr(
        atomic_io, "_windows_change_time_ns",
        lambda p: next(ticks))
    before = atomic_io.file_signature(path)
    _rewrite_same_size(path, '{"goal": "omega panel"}\n')
    assert atomic_io.file_signature(path) != before


def test_signature_digest_fallback_without_change_time(
        tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    path.write_bytes(b'{"goal": "alpha panel"}\n')
    monkeypatch.setattr(atomic_io, "_WINDOWS", True)
    monkeypatch.setattr(
        atomic_io, "_windows_change_time_ns", lambda p: None)
    before = atomic_io.file_signature(path)
    assert atomic_io.file_signature(path) == before
    _rewrite_same_size(path, '{"goal": "omega panel"}\n')
    assert atomic_io.file_signature(path) != before


def test_signature_absent_and_stable(tmp_path):
    assert atomic_io.file_signature(
        tmp_path / "missing.json") is None
    path = tmp_path / "state.json"
    path.write_bytes(b"{}\n")
    assert atomic_io.file_signature(path) == \
        atomic_io.file_signature(path)


def test_device_spellings_real_program_resolve(tmp_path):
    tools = tmp_path / "Tools"
    tools.mkdir()
    (tools / "tool.bat").write_bytes(b"@echo off\r\n")
    plain = str(tools / "tool.bat")
    spellings = ["\\??\\" + plain,
                 "\\\\?\\" + plain,
                 "\\\\.\\" + plain]
    if os.name == "nt":
        spellings += ["//?/" + plain.replace("\\", "/"),
                      "//./" + plain.replace("\\", "/")]
    for found in spellings:
        assert acceptable_which_hit(found, "tool") == plain, found
    # UNC device spellings never resolve, real name or not.
    for found in (r"\\srv\share\tool.bat",
                  r"\\?\UNC\srv\share\tool.bat",
                  "//?/UNC/srv/share/tool.bat"):
        assert acceptable_which_hit(found, "tool") is None, found
