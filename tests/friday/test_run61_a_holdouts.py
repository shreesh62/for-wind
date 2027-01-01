"""Run61 lane A holdouts (Windows-simulated on any host).

Run61 (proof64) failed five which tests on real Windows
while Linux passed.  Two host semantics differ:

- ``os.DirEntry.stat()`` on Windows always reports
  ``st_ino``/``st_dev``/``st_nlink`` as zero (documented;
  only ``os.stat()`` reports them), so a cwd inode set
  built from scandir entries is empty there and a trusted
  hardlink to the planted cwd file resolved clean.
  Simulated here by wrapping scandir entries so their
  ``stat()`` zeroes those fields exactly as Windows does.
- A ``C:\\Tools\\...`` positive neighbour is existence-
  decidable on Windows (missing file, refused) and
  undecidable on POSIX (lexical verdict only), so the
  positive neighbour must be a real file to mean the
  same thing on both hosts.

Unseen shapes: nested plant, ``.cmd`` spelling, candidate
link count unreported, cwd identity unreportable even via
``os.stat`` (content identity must decide, and a clean
same-size/same-mtime neighbour must still resolve), and
reserved-device neighbours that are real files.
"""
from __future__ import annotations

import os
import types

os.environ["FRIDAY_DRY_RUN"] = "1"


class _WindowsEntry:
    """DirEntry as Windows scandir yields it: the cached
    stat carries no inode, device or link count."""

    def __init__(self, entry):
        self._entry = entry
        self.path = entry.path
        self.name = entry.name

    def is_dir(self, *, follow_symlinks=True):
        return self._entry.is_dir(
            follow_symlinks=follow_symlinks)

    def is_file(self, *, follow_symlinks=True):
        return self._entry.is_file(
            follow_symlinks=follow_symlinks)

    def stat(self, *, follow_symlinks=True):
        result = self._entry.stat(
            follow_symlinks=follow_symlinks)
        fields = {
            name: getattr(result, name)
            for name in dir(result)
            if name.startswith("st_")}
        fields.update(st_ino=0, st_dev=0, st_nlink=0)
        return types.SimpleNamespace(**fields)


def _windows_scandir(monkeypatch):
    real_scandir = os.scandir

    class _Scan:
        def __init__(self, path):
            self._scan = real_scandir(path)

        def __enter__(self):
            return (_WindowsEntry(entry)
                    for entry in self._scan.__enter__())

        def __exit__(self, *exc):
            return self._scan.__exit__(*exc)

        def __iter__(self):
            return (_WindowsEntry(entry)
                    for entry in self._scan)

        def close(self):
            self._scan.close()

    monkeypatch.setattr(os, "scandir", _Scan)


def _planted(tmp_path, monkeypatch):
    cwd = tmp_path / "cwd"
    tools = tmp_path / "tools"
    nested = cwd / "a" / "b"
    nested.mkdir(parents=True)
    tools.mkdir()
    planted = nested / "planted.bin"
    planted.write_text("planted-body", encoding="utf-8")
    planted.chmod(0o755)
    os.link(planted, tools / "real.cmd")
    clean = tools / "clean.cmd"
    clean.write_text("clean-body!!", encoding="utf-8")
    clean.chmod(0o755)
    monkeypatch.chdir(cwd)
    return cwd, tools, planted, clean


def test_hardlink_refused_when_scandir_reports_no_inode(
        tmp_path, monkeypatch):
    from friday.bounded_subprocess import (
        acceptable_which_hit, resolve_executable)
    _cwd, tools, _planted_path, clean = _planted(
        tmp_path, monkeypatch)
    _windows_scandir(monkeypatch)
    assert acceptable_which_hit(
        str(tools / "real.cmd"), "real") is None
    assert resolve_executable(
        "real.cmd", env={"PATH": str(tools)}) is None
    assert resolve_executable(
        "clean.cmd", env={"PATH": str(tools)}) == str(clean)


def test_hardlink_refused_when_cwd_identity_unreportable(
        tmp_path, monkeypatch):
    from friday.bounded_subprocess import (
        acceptable_which_hit, resolve_executable)
    _cwd, tools, planted, clean = _planted(
        tmp_path, monkeypatch)
    # Clean neighbour indistinguishable by size/mtime:
    # only content separates it from the plant.
    stamp = planted.stat()
    os.utime(clean, ns=(stamp.st_atime_ns,
                        stamp.st_mtime_ns))
    _windows_scandir(monkeypatch)
    real_stat = os.stat

    def spoof(path, *args, **kwargs):
        result = real_stat(path, *args, **kwargs)
        if os.path.basename(str(path)) in (
                "planted.bin", "real.cmd"):
            fields = {
                name: getattr(result, name)
                for name in dir(result)
                if name.startswith("st_")}
            # Candidate: link count unreported, inode real.
            # Plant: identity unreportable by any stat.
            if str(path).endswith("planted.bin"):
                fields.update(st_ino=0, st_dev=0)
            fields.update(st_nlink=1)
            return types.SimpleNamespace(**fields)
        return result

    monkeypatch.setattr(os, "stat", spoof)
    assert acceptable_which_hit(
        str(tools / "real.cmd"), "real") is None
    assert resolve_executable(
        "real.cmd", env={"PATH": str(tools)}) is None
    assert resolve_executable(
        "clean.cmd", env={"PATH": str(tools)}) == str(clean)


def test_reserved_neighbours_are_real_files(
        tmp_path, monkeypatch):
    from friday.bounded_subprocess import (
        acceptable_which_hit, resolve_executable)
    tools = tmp_path / "tools"
    tools.mkdir()
    for name in ("com10.exe", "lpt10.cmd", "my tool.cmd"):
        path = tools / name
        path.write_text("x", encoding="utf-8")
        path.chmod(0o755)
    monkeypatch.chdir(tmp_path)
    assert acceptable_which_hit(
        str(tools / "com10.exe"), "com10") == str(
            tools / "com10.exe")
    assert resolve_executable(
        "lpt10.cmd", env={"PATH": str(tools)}) == str(
            tools / "lpt10.cmd")
    assert acceptable_which_hit(
        str(tools / "my tool.cmd"), "my tool") == str(
            tools / "my tool.cmd")
    for found, name in (
            ("C:\\Tools\\aux .cmd", "aux .cmd"),
            ("C:\\Tools\\lpt9 .exe", "lpt9 .exe"),
            ("C:\\Tools\\\uff4e\uff55\uff4c.exe",
             "\uff4e\uff55\uff4c"),
            ("C:\\Tools\\com\u00b2.exe", "com\u00b2")):
        assert acceptable_which_hit(found, name) is None, \
            repr(found)
    # A missing Windows-spelled hit: refused where its
    # existence is decidable, lexical-only elsewhere.
    missing = acceptable_which_hit(
        "C:\\Tools\\my tool.cmd", "my tool")
    if os.name == "nt":
        assert missing is None
    else:
        assert missing is not None
