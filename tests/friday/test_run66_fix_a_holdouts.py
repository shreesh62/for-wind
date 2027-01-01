"""Run66 fix lane A holdouts (unseen shapes).

Quarantine of the wrong-type link shapes Windows
MoveFileEx/MOVEFILE_REPLACE_EXISTING (os.replace) refuses
even onto an absent destination -- broken symlink,
directory symlink, junction -- must move the entry itself
by no-clobber rename, target untouched, and a generated
destination name that already stands there (or springs up
in the race) is regenerated around, never clobbered.
Transient sharing holds still retry; replace_atomic keeps
its clobbering semantics for the atomic writers. The
lstat identity of one entry must not depend on whether
Windows readlink spells the target with the device
prefix. Tmp/fakes only; no PC/network.
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import time
import uuid
from types import SimpleNamespace

import pytest

import friday.atomic_io as atomic_io
from friday.atomic_io import (
    _lstat_identity, quarantine_move,
    recover_wrong_type_state_file, replace_atomic)


def _symlink(link, target, *, directory=False):
    try:
        os.symlink(target, link,
                   target_is_directory=directory)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")


def _same_target(link, target):
    # Windows readlink may spell the target with the
    # device prefix; compare resolved spellings.
    return os.path.normcase(os.path.realpath(link)) == \
        os.path.normcase(os.path.realpath(target))


def _forbid_replace(monkeypatch):
    def _boom(src, dst):
        raise AssertionError(
            "quarantine must rename, never replace")
    monkeypatch.setattr(atomic_io, "_os_replace", _boom)


# -- broken / directory link shapes -------------------------

def test_quarantine_broken_symlink_moves_link_itself(
        tmp_path, monkeypatch):
    _forbid_replace(monkeypatch)
    missing = tmp_path / "gone" / "state.json"
    path = tmp_path / "state.json"
    _symlink(path, missing)
    dest = quarantine_move(path, allow_symlink=True)
    assert dest is not None and dest != path
    assert not os.path.lexists(path)
    assert dest.is_symlink()
    assert _same_target(dest, missing)
    assert not missing.exists()  # target never created


def test_recover_directory_symlink_target_untouched(
        tmp_path, monkeypatch):
    _forbid_replace(monkeypatch)
    target = tmp_path / "real-dir"
    target.mkdir()
    (target / "keep.txt").write_text(
        "keep", encoding="utf-8")
    path = tmp_path / "state.json"
    _symlink(path, target, directory=True)
    dest = recover_wrong_type_state_file(path)
    assert dest is not None and dest != path
    assert not os.path.lexists(path)
    assert dest.is_symlink()
    assert _same_target(dest, target)
    # The directory the link named was not moved/emptied.
    assert (target / "keep.txt").read_text(
        encoding="utf-8") == "keep"


def test_recover_broken_symlink_via_wrong_type_path(
        tmp_path, monkeypatch):
    _forbid_replace(monkeypatch)
    path = tmp_path / "ledger.jsonl"
    _symlink(path, tmp_path / "nope.jsonl")
    dest = recover_wrong_type_state_file(path)
    assert dest is not None and dest.is_symlink()
    assert not os.path.lexists(path)
    assert _same_target(dest, tmp_path / "nope.jsonl")


def test_quarantine_junction_moves_junction_itself(
        tmp_path, monkeypatch):
    if os.name != "nt" or not shutil.which("cmd"):
        pytest.skip("mklink junction unavailable")
    _forbid_replace(monkeypatch)
    target = tmp_path / "real-dir"
    target.mkdir()
    (target / "keep.txt").write_text(
        "keep", encoding="utf-8")
    path = tmp_path / "state.json"
    made = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(path),
         str(target)],
        capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=30)
    if made.returncode != 0 or not os.path.lexists(path):
        pytest.skip("mklink /J unavailable")
    dest = recover_wrong_type_state_file(path)
    try:
        assert dest is not None and dest != path
        assert not os.path.lexists(path)
        assert os.path.lexists(dest)
        # Junction preserved as a link-like entry naming
        # the same target; the target itself never moved.
        assert atomic_io.is_link_like(dest)
        assert (target / "keep.txt").read_text(
            encoding="utf-8") == "keep"
    finally:
        if dest is not None and os.path.lexists(dest):
            os.rmdir(dest)  # the junction, not its target


# -- destination collision: sentinel untouched --------------

def test_quarantine_preexisting_dest_name_regenerated(
        tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    path.write_text("corrupt", encoding="utf-8")
    stamp = 1700000000
    sentinel = tmp_path / (
        f"state.json.corrupt-{stamp}-aaaaaaaa")
    sentinel.write_text("sentinel", encoding="utf-8")
    names = iter(["aaaaaaaa" + "0" * 24,
                  "bbbbbbbb" + "0" * 24])
    monkeypatch.setattr(
        uuid, "uuid4",
        lambda: SimpleNamespace(hex=next(names)))
    monkeypatch.setattr(time, "time", lambda: float(stamp))
    dest = quarantine_move(path)
    assert dest == tmp_path / (
        f"state.json.corrupt-{stamp}-bbbbbbbb")
    assert dest.read_text(encoding="utf-8") == "corrupt"
    assert sentinel.read_text(
        encoding="utf-8") == "sentinel"
    assert not os.path.lexists(path)


def test_quarantine_dest_springing_up_race_regenerated(
        tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    path.write_text("corrupt", encoding="utf-8")
    real_rename = os.rename
    planted = []

    def racing_rename(src, dst):
        if not planted:
            # A peer's preserved state lands at the exact
            # generated name between lexists and rename.
            with open(dst, "w", encoding="utf-8") as fh:
                fh.write("sentinel")
            planted.append(dst)
            raise FileExistsError(17, "exists", str(dst))
        return real_rename(src, dst)

    monkeypatch.setattr(
        atomic_io, "_os_rename", racing_rename)
    dest = quarantine_move(path)
    assert dest is not None and dest != planted[0]
    assert dest.read_text(encoding="utf-8") == "corrupt"
    with open(planted[0], encoding="utf-8") as fh:
        assert fh.read() == "sentinel"
    assert not os.path.lexists(path)


def test_quarantine_broken_link_dest_sentinel_untouched(
        tmp_path, monkeypatch):
    # The collision sentinel may itself be a broken link:
    # lexists (not exists) must see it and step around.
    stamp = 1700000000
    sentinel = tmp_path / (
        f"state.json.corrupt-{stamp}-aaaaaaaa")
    _symlink(sentinel, tmp_path / "sentinel-target")
    names = iter(["aaaaaaaa" + "0" * 24,
                  "bbbbbbbb" + "0" * 24])
    monkeypatch.setattr(
        uuid, "uuid4",
        lambda: SimpleNamespace(hex=next(names)))
    monkeypatch.setattr(time, "time", lambda: float(stamp))
    path = tmp_path / "state.json"
    path.write_text("corrupt", encoding="utf-8")
    dest = quarantine_move(path)
    assert dest.name.endswith("-bbbbbbbb")
    assert sentinel.is_symlink()
    assert _same_target(
        sentinel, tmp_path / "sentinel-target")


# -- transient retry kept; replace_atomic unchanged ---------

def test_quarantine_transient_winerror_retried(
        tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    path.write_text("corrupt", encoding="utf-8")
    real_rename = os.rename
    calls = {"n": 0}

    def flaky_rename(src, dst):
        calls["n"] += 1
        if calls["n"] == 1:
            exc = OSError(32, "sharing violation")
            exc.winerror = 32
            raise exc
        return real_rename(src, dst)

    monkeypatch.setattr(atomic_io, "_os_rename", flaky_rename)
    monkeypatch.setattr(atomic_io, "_sleep", lambda s: None)
    dest = quarantine_move(path)
    assert calls["n"] == 2
    assert dest.read_text(encoding="utf-8") == "corrupt"
    assert not os.path.lexists(path)


def test_replace_atomic_still_clobbers_for_writers(tmp_path):
    src = tmp_path / "new.tmp"
    dst = tmp_path / "state.json"
    src.write_text("new", encoding="utf-8")
    dst.write_text("old", encoding="utf-8")
    assert replace_atomic(src, dst) == dst
    assert dst.read_text(encoding="utf-8") == "new"
    assert not os.path.lexists(src)


# -- identity device-prefix normalisation -------------------

def _fake_link_stat():
    return SimpleNamespace(
        st_dev=7, st_ino=11,
        st_mode=stat.S_IFLNK | 0o777, st_size=42,
        st_mtime_ns=123456789,
        st_file_attributes=0, st_reparse_tag=0)


@pytest.mark.parametrize("spelled,plain", [
    (r"\\?\C:\profile\state.json", r"C:\profile\state.json"),
    (r"\\?\UNC\server\share\state.json",
     r"\\server\share\state.json"),
    (r"C:\profile\state.json", r"C:\profile\state.json"),
    (r"relative\state.json", r"relative\state.json"),
])
def test_lstat_identity_device_prefix_normalised(
        tmp_path, monkeypatch, spelled, plain):
    monkeypatch.setattr(atomic_io, "_WINDOWS", True)
    path = tmp_path / "state.json"
    monkeypatch.setattr(
        os, "readlink", lambda p: spelled)
    prefixed = _lstat_identity(path, _fake_link_stat())
    monkeypatch.setattr(os, "readlink", lambda p: plain)
    unprefixed = _lstat_identity(path, _fake_link_stat())
    assert prefixed == unprefixed
    assert prefixed[-1] == plain


def test_lstat_identity_posix_backslash_target_literal(
        tmp_path, monkeypatch):
    # Off Windows the prefix is a literal relative name;
    # stripping it would conflate distinct links.
    monkeypatch.setattr(atomic_io, "_WINDOWS", False)
    path = tmp_path / "state.json"
    monkeypatch.setattr(
        os, "readlink", lambda p: r"\\?\odd-name")
    identity = _lstat_identity(path, _fake_link_stat())
    assert identity[-1] == r"\\?\odd-name"
