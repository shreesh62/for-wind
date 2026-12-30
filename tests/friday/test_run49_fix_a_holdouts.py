"""Run49 fix lane A holdouts (unseen variations).

Class: Windows case-insensitive paths/extensions, PATHEXT
resolution and probe naming. The seven run49 failures were
one class: PATHEXT's uppercase spellings (npm.CMD,
notepad.EXE) returned instead of the on-disk name, the
System32 system-tool preference preempting test fakes that
only controlled PATH, a which() fallback accepting a
missing drive-letter path on Windows itself, and probe
fakes at surfaces production no longer uses. Windows
semantics are simulated on this host with os.name="nt"
plus real files in mixed case; voice off, no PC, no
network, dry-run via conftest.

Run50: three fixtures here passed that simulation and
failed on real Windows -- SYSTEM32/System32 are one
directory there, and a synthetic C:\\Tools hit is a
missing file there.  Fixtures now use real files and
on-disk spellings that mean the same on either host.
"""
from __future__ import annotations

import importlib.util
import io
import os
import subprocess
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _exe(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\necho real\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _win(monkeypatch):
    monkeypatch.setattr(os, "name", "nt")


# ------------------------------------------------------- PATHEXT case
def test_pathext_returns_ondisk_case_for_mixed_extensions(
        tmp_path, monkeypatch):
    from friday.bounded_subprocess import resolve_executable
    tools = tmp_path / "tools"
    for name in ("npm.CmD", "Tool.Exe", "mix.BaT", "plain.COM"):
        _exe(tools / name)
    _exe(tools / "npm")  # extensionless must not beat npm.CmD
    env = {"PATH": str(tools),
           "PATHEXT": ".COM;.EXE;.BAT;.CMD"}
    _win(monkeypatch)
    assert resolve_executable("npm", env=env) == \
        str(tools / "npm.CmD")
    assert resolve_executable("NPM.CMD", env=env) == \
        str(tools / "npm.CmD")
    assert resolve_executable("tool", env=env) == \
        str(tools / "Tool.Exe")
    assert resolve_executable("TOOL.EXE", env=env) == \
        str(tools / "Tool.Exe")
    assert resolve_executable("mix", env=env) == \
        str(tools / "mix.BaT")
    assert resolve_executable("plain", env=env) == \
        str(tools / "plain.COM")
    # Explicit path in the wrong case resolves to on-disk case.
    assert resolve_executable(
        str(tools / "TOOL.EXE"), env=env) == \
        str(tools / "Tool.Exe")


def test_pathext_order_and_disallowed_extensions(
        tmp_path, monkeypatch):
    from friday.bounded_subprocess import resolve_executable
    tools = tmp_path / "tools"
    _exe(tools / "tool.bat")
    _exe(tools / "tool.cmd")
    _exe(tools / "script.ps1")
    _exe(tools / "script.py")
    _win(monkeypatch)
    assert resolve_executable("tool", env={
        "PATH": str(tools), "PATHEXT": ".CMD;.BAT"}) == \
        str(tools / "tool.cmd")
    assert resolve_executable("tool", env={
        "PATH": str(tools), "PATHEXT": ".BAT;.CMD"}) == \
        str(tools / "tool.bat")
    # Dotless PATHEXT entries still mean extensions.
    assert resolve_executable("tool", env={
        "PATH": str(tools), "PATHEXT": "EXE;CMD"}) == \
        str(tools / "tool.cmd")
    # Script associations never ride PATHEXT into a spawn.
    assert resolve_executable("script", env={
        "PATH": str(tools),
        "PATHEXT": ".PS1;.PY;.EXE;.CMD"}) is None


def test_installer_tool_resolution_ondisk_case(
        tmp_path, monkeypatch):
    bi = _load("bi_run49a", "scripts/build_installer.py")
    tools = tmp_path / "tools"
    _exe(tools / "npm.cmd")
    _exe(tmp_path / "npm.cmd")  # planted cwd shadow
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tools))
    monkeypatch.setenv("PATHEXT", ".COM;.EXE;.BAT;.CMD")
    _win(monkeypatch)
    assert bi._resolve_tool("npm") == str(tools / "npm.cmd")


# ------------------------------------------------- System32 / SysWOW64
def test_system_tools_prefer_system32_then_syswow64(
        tmp_path, monkeypatch):
    from friday.bounded_subprocess import resolve_executable
    planted = tmp_path / "planted"
    _exe(planted / "tasklist.exe")
    _exe(planted / "powershell.exe")
    win = tmp_path / "Windows"
    wow_task = _exe(win / "SysWOW64" / "tasklist.exe")
    env = {"PATH": str(planted), "SYSTEMROOT": str(win),
           "WINDIR": str(win),
           "PATHEXT": ".COM;.EXE;.BAT;.CMD"}
    _win(monkeypatch)
    # SysWOW64 system tool beats a planted PATH shadow.
    assert resolve_executable("tasklist.exe", env=env) == \
        str(wow_task)
    assert resolve_executable("TASKLIST", env=env) == \
        str(wow_task)
    # System32 (in any on-disk case) beats SysWOW64.
    sys_task = _exe(win / "SYSTEM32" / "TaskList.EXE")
    assert resolve_executable("tasklist", env=env) == \
        str(sys_task)
    # Bare and .exe spellings both mean the system PowerShell.
    # The directory is the SYSTEM32 created above: on a real
    # case-insensitive filesystem "System32" is that same
    # directory and keeps its on-disk spelling, so the
    # expected path must spell it as created (run50: this
    # fixture passed on POSIX, where SYSTEM32 and System32
    # coexist, and failed on Windows, where they are one).
    ps = _exe(win / "SYSTEM32" / "WindowsPowerShell" / "v1.0"
              / "PowerShell.EXE")
    assert resolve_executable("powershell", env=env) == str(ps)
    assert resolve_executable("POWERSHELL.EXE", env=env) == \
        str(ps)
    # An explicit other extension is not silently substituted
    # with the system .exe.
    assert resolve_executable("powershell.cmd", env=env) is None


def test_missing_powershell_typed_despite_cwd_plant(
        tmp_path, monkeypatch):
    from friday import presence, toast
    _exe(tmp_path / "powershell.exe")  # cwd plant only
    fake_root = tmp_path / "Windows"
    fake_root.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setenv("SYSTEMROOT", str(fake_root))
    monkeypatch.setenv("WINDIR", str(fake_root))
    spawned = []
    monkeypatch.setattr(
        subprocess, "Popen", lambda *a, **k: spawned.append(a))
    out, err = presence._powershell_text("script", None, 2.0)
    assert out == ""
    assert "FileNotFoundError" in err
    ok, detail = toast._windows_backend("t", "b", "app", 5.0)
    assert ok is False
    assert "FileNotFoundError" in detail
    assert spawned == []


# ------------------------------------------------------- chrome naming
def test_chrome_executable_naming_case_variants():
    from friday.actions.chrome_profiles import (
        is_real_chrome_executable)
    assert is_real_chrome_executable(
        r"C:\Program Files\Google\Chrome\Application\CHROME.EXE")
    assert is_real_chrome_executable(
        r"C:\Program Files\Google\Chrome\Application\Chrome.Exe")
    assert is_real_chrome_executable("/usr/bin/google-chrome")
    assert is_real_chrome_executable(
        r"C:\Tools\Google-Chrome.EXE")
    assert not is_real_chrome_executable(
        r"C:\Program Files\Chromium\Application\chrome.exe")
    assert not is_real_chrome_executable(
        r"C:\Tools\CHROMIUM.EXE")


class _ProbeProc:
    pid = 4242

    def __init__(self, stdout, returncode=0):
        self.returncode = returncode
        self.stdin = io.StringIO()
        self.stdout = io.BytesIO(stdout)
        self.stderr = io.BytesIO(b"")

    def wait(self, timeout=None):
        return self.returncode

    def poll(self):
        return self.returncode


def test_chrome_probe_naming_windows_vs_posix(
        tmp_path, monkeypatch):
    from friday.actions import chrome_launcher as cl
    bindir = tmp_path / "bin"
    for name in ("tasklist.exe", "pgrep"):
        _exe(bindir / name)
    fake_root = tmp_path / "Windows"
    fake_root.mkdir()
    monkeypatch.setenv("PATH", str(bindir))
    monkeypatch.setenv("SYSTEMROOT", str(fake_root))
    monkeypatch.setenv("WINDIR", str(fake_root))
    monkeypatch.setattr(cl, "cdp_reachable", lambda port, **k: False)
    seen = {}

    def make(stdout):
        def fake_popen(argv, **kwargs):
            seen["argv"] = argv
            return _ProbeProc(stdout)
        return fake_popen

    # Windows: tasklist filter names chrome.exe; output case
    # variants still count as running.
    monkeypatch.setattr(cl.sys, "platform", "win32")
    monkeypatch.setattr(
        subprocess, "Popen",
        make(b"Chrome.EXE  1234 Console  1  100,000 K\r\n"))
    assert cl.chrome_running_without_debug(9222) is True
    assert cl.last_chrome_probe_error == ""
    assert "IMAGENAME eq chrome.exe" in seen["argv"]
    assert "google-chrome" not in " ".join(seen["argv"])
    monkeypatch.setattr(
        subprocess, "Popen",
        make(b"INFO: No tasks are running\r\n"))
    assert cl.chrome_running_without_debug(9222) is False
    assert cl.last_chrome_probe_error == ""

    # POSIX: pgrep pattern is the google-chrome spelling.
    monkeypatch.setattr(cl.sys, "platform", "linux")
    monkeypatch.setattr(subprocess, "Popen", make(b"1234\n"))
    assert cl.chrome_running_without_debug(9222) is True
    assert seen["argv"][1:] == ["-f", "google-chrome"]


# ------------------------------------------------------- cwd shadows
def test_resolver_skips_cwd_path_entry_in_any_case(
        tmp_path, monkeypatch):
    from friday.bounded_subprocess import resolve_executable
    work = tmp_path / "Work"
    _exe(work / "tool.exe")
    real = tmp_path / "realbin"
    _exe(real / "tool.exe")
    monkeypatch.chdir(work)
    _win(monkeypatch)
    # PATH entry spelling the cwd in different case is cwd.
    env = {"PATH": os.pathsep.join(
        [str(tmp_path / "WORK"), str(work), str(real)]),
        "PATHEXT": ".EXE;.CMD"}
    assert resolve_executable("tool", env=env) == \
        str(real / "tool.exe")


def test_which_hit_cwd_shadow_case_variants(
        tmp_path, monkeypatch):
    # Real files on either host (run50): the old fixture
    # accepted a synthetic C:\Tools\NPM.CMD, which is a real
    # hit only where it cannot be stat'ed -- on Windows
    # itself that file is missing and must refuse, exactly
    # as the installer missing-variant test asserts.  Case
    # variants here name real files and must return the
    # on-disk spelling.
    from friday.bounded_subprocess import acceptable_which_hit
    repo = tmp_path / "Repo"
    tools = tmp_path / "Tools"
    sys32 = tmp_path / "Windows" / "System32"
    _exe(repo / "NPM.CMD")
    _exe(repo / "npm.exe")
    _exe(tools / "npm.cmd")
    _exe(tools / "evil.exe")
    _exe(tools / "npm.ps1")
    _exe(sys32 / "notepad.exe")
    _win(monkeypatch)
    monkeypatch.setattr(os, "getcwd", lambda: str(repo))
    variant = lambda path: str(path).swapcase()  # noqa: E731
    assert acceptable_which_hit(
        variant(repo / "NPM.CMD"), "npm") is None
    assert acceptable_which_hit(
        variant(repo / "npm.exe"), "npm") is None
    # A .. spelling into cwd is the cwd shadow too.
    assert acceptable_which_hit(
        str(tools / ".." / "Repo" / "NPM.CMD"),
        "npm") is None
    assert acceptable_which_hit(
        variant(tools / "NPM.CMD"), "npm") == \
        str(tools / "npm.cmd")
    assert acceptable_which_hit(
        str(tools / "NPM.CMD"), "npm") == \
        str(tools / "npm.cmd")
    assert acceptable_which_hit(
        str(sys32 / "notepad.EXE"), "notepad") == \
        str(sys32 / "notepad.exe")
    # Wrong program name is not the wanted tool.
    assert acceptable_which_hit(
        str(tools / "evil.exe"), "npm") is None
    assert acceptable_which_hit(
        str(tools / "npm.ps1"), "npm") is None
    # A case variant of a missing file is still missing.
    assert acceptable_which_hit(
        str(tmp_path / "Empty" / "NPM.CMD"), "npm") is None
    assert acceptable_which_hit("npm.cmd", "npm") is None
    assert acceptable_which_hit(None, "npm") is None


def test_installer_which_fallback_case_and_missing_variants(
        tmp_path, monkeypatch):
    bi = _load("bi_run49a_fallback", "scripts/build_installer.py")
    broken = types.ModuleType("friday.bounded_subprocess")

    def _boom(name, env=None):
        raise ImportError("resolver unavailable")

    broken.resolve_executable = _boom
    monkeypatch.setitem(
        sys.modules, "friday.bounded_subprocess", broken)
    # Real files on either host (run50, as the which-hit
    # test above): a synthetic C:\Tools hit is missing on
    # Windows itself and must refuse there.
    repo = tmp_path / "Repo"
    tools = tmp_path / "Tools"
    _exe(repo / "NPM.CMD")
    _exe(tools / "npm.cmd")
    _exe(tools / "evil.exe")
    monkeypatch.chdir(tmp_path)
    _win(monkeypatch)
    # Cwd shadow in any case spelling, judged as a Windows
    # path, is still the shadow; a .. spelling into cwd too.
    monkeypatch.setattr(os, "getcwd", lambda: str(repo))
    variant = lambda path: str(path).swapcase()  # noqa: E731
    monkeypatch.setattr(
        bi.shutil, "which",
        lambda name: variant(repo / "NPM.CMD"))
    assert bi._resolve_tool("npm") is None
    monkeypatch.setattr(
        bi.shutil, "which",
        lambda name: str(tools / ".." / "Repo" / "NPM.CMD"))
    assert bi._resolve_tool("npm") is None
    monkeypatch.setattr(
        bi.shutil, "which",
        lambda name: variant(tools / "NPM.CMD"))
    assert bi._resolve_tool("npm") == str(tools / "npm.cmd")
    monkeypatch.setattr(
        bi.shutil, "which",
        lambda name: str(tools / "evil.exe"))
    assert bi._resolve_tool("npm") is None
    # On Windows itself a missing drive-letter hit is
    # missing, not an unstatable spelling to accept.
    monkeypatch.setattr(
        bi.shutil, "which",
        lambda name: str(tmp_path / "missing-tools"
                         / "npm.cmd"))
    assert bi._resolve_tool("npm") is None
    monkeypatch.setattr(
        bi.shutil, "which", lambda name: r"C:\tools\npm.cmd")
    assert bi._resolve_tool("npm") is None
    real = _exe(tmp_path / "missing-tools" / "NPM.CMD")
    monkeypatch.setattr(
        bi.shutil, "which", lambda name: str(real))
    assert bi._resolve_tool("npm") == str(real)
    monkeypatch.setattr(
        bi.shutil, "which", lambda name: variant(real))
    assert bi._resolve_tool("npm") == str(real)


def test_system_launch_notepad_ondisk_case(
        tmp_path, monkeypatch):
    from friday.actions.system import SystemActions
    tools = tmp_path / "System32"
    _exe(tools / "notepad.exe")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tools))
    monkeypatch.setenv("PATHEXT", ".COM;.EXE;.BAT;.CMD")
    _win(monkeypatch)
    seen = {}

    class Proc:
        pid = 1234

        def poll(self):
            return None

    def fake_popen(argv, **kwargs):
        seen["argv"] = argv
        seen.update(kwargs)
        return Proc()

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    actions = SystemActions()
    proc = actions._spawn("notepad")
    assert proc is not None
    assert seen["argv"] == [str(tools / "notepad.exe")]
    assert seen["shell"] is False


def test_system_launch_which_cwd_shadow_case_refused(
        tmp_path, monkeypatch):
    from friday.actions import system as sysmod
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setenv("SYSTEMROOT", str(tmp_path / "Windows"))
    monkeypatch.setenv("WINDIR", str(tmp_path / "Windows"))
    planted = _exe(tmp_path / "spotify.exe")
    monkeypatch.setattr(
        sysmod.shutil, "which", lambda name: str(planted))
    spawned = []
    monkeypatch.setattr(
        subprocess, "Popen", lambda *a, **k: spawned.append(a))
    started = []
    monkeypatch.setattr(
        sysmod.os, "startfile",
        lambda target: started.append(target), raising=False)
    actions = sysmod.SystemActions()
    assert actions._spawn("spotify") is None
    assert spawned == []
    assert started == ["spotify"]
