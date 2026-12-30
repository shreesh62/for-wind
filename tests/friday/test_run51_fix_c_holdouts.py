"""Run51 fix lane C holdouts: first-run reparse refusal.

Windows run51 failed test_first_run_parent_symlink_refused
with a raw Errno 22: symlink creation is denied without
privilege/developer mode, so production was never reached,
and Path.is_symlink() alone also misses junctions (mount
-point reparse tag, not symlink tag). Production now
refuses symlink/junction/any reparse point via lstat
st_file_attributes (FILE_ATTRIBUTE_REPARSE_POINT) before
creating .env or .env.lock. Junction/reparse parents are
simulated here through that same lstat attribute, exactly
as win32 reports them; real symlinks run where creatable.
PC untouched, voice off, T21 gated.
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]

_REPARSE = 0x400        # FILE_ATTRIBUTE_REPARSE_POINT
_DIRECTORY = 0x10       # FILE_ATTRIBUTE_DIRECTORY
_ARCHIVE = 0x20         # FILE_ATTRIBUTE_ARCHIVE
_MOUNT_POINT_TAG = 0xA0000003


def _load(name="run51_fix_c_first"):
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "packaging/first_run.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _fake_attrs(monkeypatch, targets, attrs):
    """Report win32 st_file_attributes for targets via lstat,
    delegating everything else to the real lstat. This is
    the exact attribute production reads on Windows, so a
    junction-like parent is exercised through the genuine
    detection path, not a test-only seam."""
    real_lstat = os.lstat
    wanted = {str(t) for t in targets}

    def fake(path, *args, **kwargs):
        result = real_lstat(path, *args, **kwargs)
        if str(path) not in wanted:
            return result
        return SimpleNamespace(
            st_mode=result.st_mode, st_ino=result.st_ino,
            st_dev=result.st_dev, st_nlink=result.st_nlink,
            st_uid=result.st_uid, st_gid=result.st_gid,
            st_size=result.st_size, st_atime=result.st_atime,
            st_mtime=result.st_mtime, st_ctime=result.st_ctime,
            st_file_attributes=attrs,
            st_reparse_tag=_MOUNT_POINT_TAG)

    monkeypatch.setattr(os, "lstat", fake)


def _assert_clean_refusal(excinfo):
    text = str(excinfo.value)
    assert "refusing" in text, text
    assert "Errno" not in text, text


def test_junction_like_reparse_parent_refused_no_writes(
        tmp_path, monkeypatch):
    fr = _load()
    real = tmp_path / "real"
    real.mkdir()
    junction = tmp_path / "junction"
    junction.mkdir()
    _fake_attrs(monkeypatch, [junction],
                _REPARSE | _DIRECTORY)
    monkeypatch.setattr(fr, "ROOT", junction)
    with pytest.raises(OSError) as excinfo:
        fr.ensure_env()
    _assert_clean_refusal(excinfo)
    assert list(junction.iterdir()) == []
    assert list(real.iterdir()) == []
    assert not (junction / ".env.lock").exists()


def test_reparse_ancestor_chain_refused(tmp_path, monkeypatch):
    fr = _load()
    junction = tmp_path / "junction"
    sub = junction / "sub"
    sub.mkdir(parents=True)
    _fake_attrs(monkeypatch, [junction],
                _REPARSE | _DIRECTORY)
    monkeypatch.setattr(fr, "ROOT", sub)
    with pytest.raises(OSError) as excinfo:
        fr.ensure_env()
    _assert_clean_refusal(excinfo)
    assert list(sub.iterdir()) == []


def test_real_symlink_ancestor_chain_refused(
        tmp_path, monkeypatch):
    fr = _load()
    real = tmp_path / "real"
    (real / "sub").mkdir(parents=True)
    link = tmp_path / "link"
    try:
        link.symlink_to(real, target_is_directory=True)
    except OSError:
        # Creation denied (Windows privilege): simulate the
        # reparse ancestor through lstat attributes instead;
        # refusal semantics asserted identically below.
        link.mkdir()
        (link / "sub").mkdir()
        _fake_attrs(monkeypatch, [link],
                    _REPARSE | _DIRECTORY)
    monkeypatch.setattr(fr, "ROOT", link / "sub")
    with pytest.raises(OSError) as excinfo:
        fr.ensure_env()
    _assert_clean_refusal(excinfo)
    assert list((real / "sub").iterdir()) == []
    assert not (link / "sub" / ".env.lock").exists()


def test_reparse_env_leaf_left_untouched(tmp_path, monkeypatch):
    fr = _load()
    env = tmp_path / ".env"
    env.write_text("REMOTE_API_KEY=placeholder\n",
                   encoding="utf-8")
    _fake_attrs(monkeypatch, [env], _REPARSE | _ARCHIVE)
    monkeypatch.setattr(fr, "ROOT", tmp_path)
    # Settled-but-refused: returned untouched, never locked,
    # never read as configured, never written through.
    assert fr.ensure_env() == env
    assert env.read_text(encoding="utf-8") == \
        "REMOTE_API_KEY=placeholder\n"
    assert not (tmp_path / ".env.lock").exists()
    assert fr.prompt_keys(env, interactive=False) is False
    assert fr.test_connectivity()["any_provider"] is False
    with pytest.raises(OSError) as excinfo:
        fr._set_env_value(env, "REMOTE_API_KEY", "x" * 24)
    _assert_clean_refusal(excinfo)
    assert not (tmp_path / ".env.lock").exists()


def test_symlink_env_leaf_write_refused(tmp_path, monkeypatch):
    fr = _load()
    target = tmp_path / "target.txt"
    target.write_text("OTHER=keep\n", encoding="utf-8")
    env = tmp_path / ".env"
    try:
        env.symlink_to(target)
    except OSError:
        env.write_text("OTHER=keep\n", encoding="utf-8")
        _fake_attrs(monkeypatch, [env], _REPARSE | _ARCHIVE)
    with pytest.raises(OSError) as excinfo:
        fr._set_env_value(env, "REMOTE_API_KEY", "x" * 24)
    _assert_clean_refusal(excinfo)
    assert target.read_text(encoding="utf-8") == "OTHER=keep\n"
    assert not (tmp_path / ".env.lock").exists()


def test_reparse_example_leaf_refused_before_lock(
        tmp_path, monkeypatch):
    fr = _load()
    example = tmp_path / ".env.example"
    example.write_text("# cfg\n", encoding="utf-8")
    _fake_attrs(monkeypatch, [example], _REPARSE | _ARCHIVE)
    monkeypatch.setattr(fr, "ROOT", tmp_path)
    with pytest.raises(OSError) as excinfo:
        fr.ensure_env()
    _assert_clean_refusal(excinfo)
    assert not (tmp_path / ".env").exists()
    assert not (tmp_path / ".env.lock").exists()


def test_set_env_value_through_junction_parent_refused(
        tmp_path, monkeypatch):
    fr = _load()
    junction = tmp_path / "junction"
    junction.mkdir()
    env = junction / ".env"
    env.write_text("OTHER=keep\n", encoding="utf-8")
    _fake_attrs(monkeypatch, [junction],
                _REPARSE | _DIRECTORY)
    with pytest.raises(OSError) as excinfo:
        fr._set_env_value(env, "REMOTE_API_KEY", "x" * 24)
    _assert_clean_refusal(excinfo)
    assert env.read_text(encoding="utf-8") == "OTHER=keep\n"
    assert not (junction / ".env.lock").exists()


def test_normal_parent_still_works(tmp_path, monkeypatch):
    fr = _load()
    monkeypatch.setattr(fr, "ROOT", tmp_path)
    env = fr.ensure_env()
    assert env == tmp_path / ".env"
    assert env.is_file()


def test_directory_attribute_without_reparse_still_works(
        tmp_path, monkeypatch):
    # A plain win32 directory reports FILE_ATTRIBUTE_
    # DIRECTORY (and maybe ARCHIVE) with no reparse bit:
    # that must not be refused.
    fr = _load()
    plain = tmp_path / "plain"
    plain.mkdir()
    _fake_attrs(monkeypatch, [plain], _DIRECTORY | _ARCHIVE)
    monkeypatch.setattr(fr, "ROOT", plain)
    env = fr.ensure_env()
    assert env.is_file()


def test_unstatable_parent_refused_without_errno_leak(
        tmp_path, monkeypatch):
    fr = _load()
    odd = tmp_path / "odd"
    odd.mkdir()
    real_lstat = os.lstat

    def fake(path, *args, **kwargs):
        if str(path) == str(odd):
            raise OSError(22, "Invalid argument")
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(os, "lstat", fake)
    monkeypatch.setattr(fr, "ROOT", odd)
    with pytest.raises(OSError) as excinfo:
        fr.ensure_env()
    _assert_clean_refusal(excinfo)
    assert list(odd.iterdir()) == []


def test_link_detection_identity(tmp_path):
    fr = _load()
    plain_dir = tmp_path / "plain"
    plain_dir.mkdir()
    plain_file = tmp_path / "plain.txt"
    plain_file.write_text("x", encoding="utf-8")
    assert fr._is_link_or_reparse(plain_dir) is False
    assert fr._is_link_or_reparse(plain_file) is False
    assert fr._is_link_or_reparse(
        tmp_path / "missing") is False
    assert fr._has_link_ancestor(plain_dir / ".env") is False
