"""Run51 fix lane B holdouts (unseen variations).

Class: Windows 8.3 short paths (``RUNNER~1`` for
``runneradmin``) meeting case-insensitive which/resolver
canonicalisation. Run51 on Windows: a which hit under a
short directory fell through the on-disk-case listing walk
-- ``runner~1`` is not a case variant of ``runneradmin`` --
and returned the raw short/upper spelling instead of the
canonical path. Worse, a cwd shadow spelled short did not
compare equal to the long cwd, so the fence could be
walked past by spelling.

Windows semantics are simulated here with ``os.name="nt"``,
real files under long directory names, and the
``_long_path_name`` seam monkeypatched with a short->long
component mapping (the real seam is GetLongPathNameW on
win32 only). Canonical return keeps the short alias in its
stored uppercase form -- the spelling PATH/TEMP supplied,
as the existing exact tests expect -- with every long
component respelled to on-disk case; identity comparisons
expand short to long. Voice off, no PC, no network.
"""
from __future__ import annotations

import importlib.util
import os
import re
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

_SHORT_TO_LONG = {
    "runner~1": "runneradmin",
    "reposi~1": "repository",
    "python~1.exe": "python.exe",
}


def _exe(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\necho real\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def _expand(path):
    """Seam fake: short components expand to long names."""
    if not isinstance(path, str):
        return None
    prefix = "/" if path.startswith(("/", "\\")) else ""
    parts = [part for part in re.split(r"[\\/]+", path) if part]
    parts = [_SHORT_TO_LONG.get(part.casefold(), part)
             for part in parts]
    return prefix + "/".join(parts)


def _win(monkeypatch, module=None):
    monkeypatch.setattr(os, "name", "nt")
    if module is not None:
        monkeypatch.setattr(module, "_long_path_name", _expand)


def _tree(tmp_path):
    home = tmp_path / "runneradmin"
    tools = home / "Tools"
    repo = home / "repository"
    _exe(tools / "npm.cmd")
    _exe(tools / "Tool.Exe")
    _exe(tools / "mix.BaT")
    _exe(tools / "python.exe")
    _exe(tools / "evil.exe")
    _exe(tools / "npm.ps1")
    _exe(repo / "NPM.CMD")
    _exe(repo / "python.exe")
    short = tmp_path / "RUNNER~1"
    return home, tools, repo, short


# ------------------------------------------------- which-hit canonical
def test_which_hit_short_dir_case_variants(tmp_path, monkeypatch):
    from friday import bounded_subprocess as bs
    _home, tools, _repo, short = _tree(tmp_path)
    _win(monkeypatch, bs)
    monkeypatch.setattr(os, "getcwd", lambda: str(tmp_path))
    expected = str(short / "Tools" / "npm.cmd")
    # Short dir in any case + exe in any case canonicalises
    # to uppercase short alias + on-disk long-component case.
    for found in (
            str(tmp_path / "runner~1" / "Tools" / "NPM.CMD"),
            str(tmp_path / "RuNnEr~1" / "tOOLS" / "NpM.CmD"),
            str(short / "TOOLS" / "npm.cmd")):
        assert bs.acceptable_which_hit(found, "npm") == expected
        assert bs.acceptable_which_hit(found, "NPM.CMD") == \
            expected
    # Long spelling of the same file returns long spelling.
    assert bs.acceptable_which_hit(
        str(tools / "NPM.CMD"), "npm") == str(tools / "npm.cmd")
    # PATHEXT family under a short dir, on-disk case kept.
    assert bs.acceptable_which_hit(
        str(tmp_path / "runner~1" / "Tools" / "TOOL.EXE"),
        "tool") == str(short / "Tools" / "Tool.Exe")
    assert bs.acceptable_which_hit(
        str(tmp_path / "runner~1" / "Tools" / "MIX.BAT"),
        "mix") == str(short / "Tools" / "mix.BaT")
    # Short filename alias is named for its long expansion.
    assert bs.acceptable_which_hit(
        str(tools / "python~1.exe"), "python") == \
        str(tools / "PYTHON~1.EXE")
    assert bs.acceptable_which_hit(
        str(tmp_path / "runner~1" / "Tools" / "PYTHON~1.EXE"),
        "python.exe") == str(short / "Tools" / "PYTHON~1.EXE")


def test_which_hit_short_cwd_shadow_refused(tmp_path, monkeypatch):
    from friday import bounded_subprocess as bs
    _home, _tools, repo, short = _tree(tmp_path)
    _win(monkeypatch, bs)
    # Cwd long, hit short: still the shadow.
    monkeypatch.setattr(os, "getcwd", lambda: str(repo))
    assert bs.acceptable_which_hit(
        str(short / "REPOSI~1" / "NPM.CMD"), "npm") is None
    assert bs.acceptable_which_hit(
        str(tmp_path / "runner~1" / "repository" / "npm.cmd"),
        "npm") is None
    # .. spelling into the short cwd is the shadow too.
    assert bs.acceptable_which_hit(
        str(short / "Tools" / ".." / "REPOSI~1" / "NPM.CMD"),
        "npm") is None
    # Cwd short, hit long: same directory, refused.
    monkeypatch.setattr(
        os, "getcwd", lambda: str(short / "REPOSI~1"))
    assert bs.acceptable_which_hit(
        str(repo / "NPM.CMD"), "npm") is None
    assert bs.acceptable_which_hit(
        str(short / "Tools" / "npm.cmd"), "npm") == \
        str(short / "Tools" / "npm.cmd")


def test_which_hit_short_missing_and_disallowed(
        tmp_path, monkeypatch):
    from friday import bounded_subprocess as bs
    _home, tools, _repo, short = _tree(tmp_path)
    _win(monkeypatch, bs)
    monkeypatch.setattr(os, "getcwd", lambda: str(tmp_path))
    # Missing file under a real short dir is missing.
    assert bs.acceptable_which_hit(
        str(short / "Tools" / "missing.exe"), "missing") is None
    assert bs.acceptable_which_hit(
        str(short / "NoSuchDir" / "npm.cmd"), "npm") is None
    # Wrong program / disallowed extension, short or not.
    assert bs.acceptable_which_hit(
        str(short / "Tools" / "evil.exe"), "npm") is None
    assert bs.acceptable_which_hit(
        str(short / "Tools" / "NPM.PS1"), "npm") is None
    assert bs.acceptable_which_hit(
        str(tools / "npm.ps1"), "npm") is None
    assert bs.acceptable_which_hit(None, "npm") is None


def test_windows_spelling_short_shadow_on_posix(monkeypatch):
    # Unstatable here, but cwd identity expands 8.3 first:
    # a short-spelled shadow must not slip past on POSIX
    # judgement either.
    from friday import bounded_subprocess as bs
    if os.name == "nt":
        return
    monkeypatch.setattr(bs, "_long_path_name", _expand)
    monkeypatch.setattr(
        os, "getcwd",
        lambda: r"C:\Users\runneradmin\repository")
    assert bs.acceptable_which_hit(
        r"C:\Users\RUNNER~1\REPOSI~1\NPM.CMD", "npm") is None
    assert bs.acceptable_which_hit(
        r"c:\users\runner~1\repository\npm.cmd", "npm") is None
    # Outside cwd, right name: the verdict available here.
    assert bs.acceptable_which_hit(
        r"C:\Users\RUNNER~1\Tools\NPM.CMD", "npm") == \
        r"C:\Users\RUNNER~1\Tools\NPM.CMD"


# ------------------------------------------------------- resolver lanes
def test_resolver_short_path_entry_and_pathext(
        tmp_path, monkeypatch):
    from friday import bounded_subprocess as bs
    _home, _tools, _repo, short = _tree(tmp_path)
    monkeypatch.chdir(tmp_path)
    _win(monkeypatch, bs)
    env = {"PATH": str(tmp_path / "runner~1" / "Tools"),
           "PATHEXT": ".COM;.EXE;.BAT;.CMD"}
    # Short PATH entry searches the long directory and
    # returns canonical short + on-disk filename case.
    assert bs.resolve_executable("npm", env=env) == \
        str(short / "Tools" / "npm.cmd")
    assert bs.resolve_executable("TOOL.EXE", env=env) == \
        str(short / "Tools" / "Tool.Exe")
    assert bs.resolve_executable("mix", env=env) == \
        str(short / "Tools" / "mix.BaT")
    assert bs.resolve_executable("python", env=env) == \
        str(short / "Tools" / "python.exe")
    assert bs.resolve_executable("missing", env=env) is None
    # Script associations never ride PATHEXT into a spawn,
    # short PATH entry or not (existing policy).
    _exe(_tools / "script.ps1")
    assert bs.resolve_executable("script", env={
        "PATH": env["PATH"], "PATHEXT": ".PS1;.PY"}) is None
    # Explicit short/upper path canonicalises the same way.
    assert bs.resolve_executable(
        str(tmp_path / "runner~1" / "tOOLS" / "NPM.CMD"),
        env=env) == str(short / "Tools" / "npm.cmd")
    assert bs.resolve_executable(
        str(short / "Tools" / "missing.exe"), env=env) is None


def test_resolver_skips_short_cwd_path_entry(
        tmp_path, monkeypatch):
    from friday import bounded_subprocess as bs
    _home, tools, repo, short = _tree(tmp_path)
    _exe(tools / "shadowtool.exe")
    _exe(repo / "shadowtool.exe")
    monkeypatch.chdir(repo)
    _win(monkeypatch, bs)
    env = {"PATH": os.pathsep.join([
               str(short / "REPOSI~1"),
               str(tmp_path / "runner~1" / "repository"),
               str(short / "Tools")]),
           "PATHEXT": ".EXE;.CMD"}
    # Both short spellings of cwd are skipped; real entry wins.
    assert bs.resolve_executable("shadowtool", env=env) == \
        str(short / "Tools" / "shadowtool.exe")
    env["PATH"] = str(short / "REPOSI~1")
    assert bs.resolve_executable("shadowtool", env=env) is None


def test_path_key_and_env_dedupe_short_long(tmp_path, monkeypatch):
    from friday import bounded_subprocess as bs
    _home, tools, _repo, short = _tree(tmp_path)
    _win(monkeypatch, bs)
    assert bs._path_key(str(short / "Tools")) == \
        bs._path_key(str(tools))
    assert bs._path_key(str(tmp_path / "runner~1")) == \
        bs._path_key(str(tmp_path / "RUNNERADMIN"))
    env = bs.scrubbed_env({"PATH": os.pathsep.join([
        str(short / "Tools"), str(tools)])})
    assert env["PATH"] == str(short / "Tools")


def test_seam_failure_falls_back_gracefully(tmp_path, monkeypatch):
    from friday import bounded_subprocess as bs
    _home, tools, _repo, _short = _tree(tmp_path)
    monkeypatch.chdir(tmp_path)
    _win(monkeypatch)

    def _boom(path):
        raise OSError("kernel32 unavailable")

    monkeypatch.setattr(bs, "_long_path_name", _boom)
    # Long paths keep working exactly as before the seam.
    assert bs.acceptable_which_hit(
        str(tools / "NPM.CMD"), "npm") == str(tools / "npm.cmd")
    assert bs.resolve_executable("npm", env={
        "PATH": str(tools), "PATHEXT": ".EXE;.CMD"}) == \
        str(tools / "npm.cmd")
    monkeypatch.setattr(bs, "_long_path_name", lambda path: None)
    assert bs.acceptable_which_hit(
        str(tools / "NPM.CMD"), "npm") == str(tools / "npm.cmd")
    assert bs.acceptable_which_hit(
        str(tools / "missing.exe"), "missing") is None


# --------------------------------------------------- installer fallback
def _load_installer(name):
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "scripts/build_installer.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_installer_fallback_short_and_case(tmp_path, monkeypatch):
    bi = _load_installer("bi_run51b")
    broken = types.ModuleType("friday.bounded_subprocess")

    def _boom(name, env=None):
        raise ImportError("resolver unavailable")

    broken.resolve_executable = _boom
    monkeypatch.setitem(
        sys.modules, "friday.bounded_subprocess", broken)
    _home, _tools, repo, short = _tree(tmp_path)
    monkeypatch.chdir(tmp_path)
    _win(monkeypatch, bi)
    monkeypatch.setattr(os, "getcwd", lambda: str(repo))
    # Short cwd shadow refused in the standalone fallback.
    monkeypatch.setattr(
        bi.shutil, "which",
        lambda name: str(short / "REPOSI~1" / "NPM.CMD"))
    assert bi._resolve_tool("npm") is None
    # Non-cwd short + upper canonicalises.
    monkeypatch.setattr(
        bi.shutil, "which",
        lambda name: str(
            tmp_path / "runner~1" / "tOOLS" / "NPM.CMD"))
    assert bi._resolve_tool("npm") == \
        str(short / "Tools" / "npm.cmd")
    monkeypatch.setattr(
        bi.shutil, "which",
        lambda name: str(short / "Tools" / "MIX.BAT"))
    assert bi._resolve_tool("mix") == \
        str(short / "Tools" / "mix.BaT")
    # Missing / wrong name under a short dir refused.
    monkeypatch.setattr(
        bi.shutil, "which",
        lambda name: str(short / "Tools" / "missing.exe"))
    assert bi._resolve_tool("missing") is None
    monkeypatch.setattr(
        bi.shutil, "which",
        lambda name: str(short / "Tools" / "evil.exe"))
    assert bi._resolve_tool("npm") is None
    monkeypatch.setattr(
        bi.shutil, "which",
        lambda name: str(short / "Tools" / "NPM.PS1"))
    assert bi._resolve_tool("npm") is None
