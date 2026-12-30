"""Suite40 fix lane B holdouts (unseen variations).

Class: prod3-d bounded subprocess / scrubbed env / absolute
PATH resolution and installer tool resolution. The eight
suite40 failures were stale fakes intercepting lanes that
no longer exist (subprocess.run / shutil.which / bare-name
Popen); these probes pin the stronger semantics at the real
surfaces and the production gaps found auditing the class:
an absolute PATH entry that IS cwd, a bare taskkill
fallback in the kill lane, a bare chrome.exe launch plan,
and the installer which() fallback accepting a cwd shadow.
Voice off, no PC, no network.
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FAKE_KEY = "nvapi-" + "A" * 40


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


# ------------------------------------------------ resolver
def test_resolve_skips_cwd_spelled_absolute_and_symlink(
        tmp_path, monkeypatch):
    from friday.bounded_subprocess import resolve_executable
    planted = _exe(tmp_path / "claude")
    real = _exe(tmp_path / "realbin" / "claude")
    link = tmp_path / "cwdlink"
    try:
        link.symlink_to(tmp_path, target_is_directory=True)
    except OSError:
        link = tmp_path
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", os.pathsep.join(
        [str(tmp_path), str(link), str(real.parent)]))
    assert resolve_executable("claude") == str(real)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert resolve_executable("claude") is None
    assert planted.exists()  # never the winner


def test_run_bounded_planted_cwd_cli_never_spawns(
        tmp_path, monkeypatch):
    from friday.bounded_subprocess import run_bounded
    marker = tmp_path / "planted-ran.txt"
    planted = tmp_path / "vendor-cli"
    planted.write_text(
        f"#!/bin/sh\ntouch {marker}\n", encoding="utf-8")
    planted.chmod(0o755)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(
        "PATH", os.pathsep.join([".", str(tmp_path)]))
    spawned = []
    monkeypatch.setattr(
        subprocess, "Popen",
        lambda *a, **k: spawned.append(a))
    with pytest.raises(FileNotFoundError):
        run_bounded(["vendor-cli"], timeout_s=2)
    assert spawned == []
    assert not marker.exists()


def test_escalation_availability_ignores_planted_cwd(
        tmp_path, monkeypatch):
    from friday.escalation.core import CliDelegationAdapter
    _exe(tmp_path / "claude")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert CliDelegationAdapter().available("claude") is False
    real = _exe(tmp_path / "bin" / "claude")
    monkeypatch.setenv(
        "PATH", os.pathsep.join([str(tmp_path), str(real.parent)]))
    assert CliDelegationAdapter().available("claude") is True


def test_gui_env_keep_scrubs_keys_keeps_display():
    from friday.bounded_subprocess import GUI_ENV_KEEP, scrubbed_env
    env = scrubbed_env(
        {"PATH": "/usr/bin", "DISPLAY": ":0",
         "NVIDIA_API_KEY": FAKE_KEY, "LD_PRELOAD": "/tmp/x.so"},
        extra_keep=GUI_ENV_KEEP)
    assert env["DISPLAY"] == ":0"
    assert "NVIDIA_API_KEY" not in env
    assert "LD_PRELOAD" not in env


# ------------------------------------------------ kill lane
class _Proc:
    pid = 424242

    def __init__(self):
        self.returncode = None
        self.kills = 0

    def poll(self):
        return self.returncode

    def kill(self):
        self.kills += 1
        self.returncode = -9


def test_taskkill_never_bare_and_env_scrubbed(
        tmp_path, monkeypatch):
    from friday import process_kill
    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.setenv("NVIDIA_API_KEY", FAKE_KEY)
    # No taskkill.exe anywhere on absolute PATH: the tree
    # step must refuse typed, never spawn bare "taskkill"
    # (cwd-first on Windows); direct kill still lands.
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.delenv("SYSTEMROOT", raising=False)
    monkeypatch.delenv("WINDIR", raising=False)
    runs = []
    monkeypatch.setattr(
        subprocess, "run",
        lambda *a, **k: runs.append((a, k)))
    proc = _Proc()
    outcome = process_kill.hard_kill_tree(proc)
    assert runs == []
    assert proc.kills == 1
    assert outcome.delivered is True
    assert outcome.tree is False
    assert any("taskkill" in e for e in outcome.errors)

    # Present on absolute PATH: spawned by absolute path
    # with a scrubbed env.
    bindir = tmp_path / "bin"
    taskkill = _exe(bindir / "taskkill.exe")
    monkeypatch.setenv("PATH", str(bindir))
    seen = {}

    def fake_run(argv, **kwargs):
        seen["argv"] = argv
        seen.update(kwargs)
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    proc2 = _Proc()
    outcome2 = process_kill.hard_kill_tree(proc2)
    assert outcome2.tree is True
    assert seen["argv"][0] == str(taskkill)
    assert "NVIDIA_API_KEY" not in seen["env"]
    assert seen["stdin"] is subprocess.DEVNULL


# ------------------------------------------------ chrome launch
def test_dedicated_chrome_bare_plan_refused_no_spawn(
        tmp_path, monkeypatch):
    import friday.actions.chrome_launcher as launcher
    import friday.actions.chrome_profiles as profiles
    import friday.human.lanes as lanes
    from friday.windows.chrome import ChromeBridge
    from friday.windows.uia import SurfaceUnavailable
    monkeypatch.setattr(
        profiles, "find_chrome_executable", lambda: "chrome.exe")
    monkeypatch.setattr(
        profiles, "devtools_active_port", lambda path: None)
    monkeypatch.setattr(launcher, "cdp_reachable", lambda port: False)
    monkeypatch.setattr(
        lanes, "dedicated_chrome_command",
        lambda chrome, profile, explicit_fallback: {
            "status": "ok", "args": ["chrome.exe"]})
    spawned = []
    monkeypatch.setattr(
        subprocess, "Popen", lambda *a, **k: spawned.append(a))
    bridge = ChromeBridge(profile_dir=tmp_path)
    with pytest.raises(SurfaceUnavailable, match="absolute"):
        bridge.connect_dedicated_profile(explicit_fallback=True)
    assert spawned == []


def test_presence_powershell_missing_typed_not_spawned(
        tmp_path, monkeypatch):
    from friday import presence
    monkeypatch.setenv("PATH", str(tmp_path))
    # Missing must mean missing on Windows too: the resolver
    # rightly prefers System32\\WindowsPowerShell\\v1.0\\
    # powershell.exe over PATH, so an empty fake SYSTEMROOT
    # is what makes this a genuine absence, not a spawn of
    # the real system PowerShell.
    fake_root = tmp_path / "Windows"
    fake_root.mkdir()
    monkeypatch.setenv("SYSTEMROOT", str(fake_root))
    monkeypatch.setenv("WINDIR", str(fake_root))
    monkeypatch.chdir(tmp_path)
    spawned = []
    monkeypatch.setattr(
        subprocess, "Popen", lambda *a, **k: spawned.append(a))
    out, err = presence._powershell_text("script", None, 2.0)
    assert out == ""
    assert "FileNotFoundError" in err
    assert spawned == []


# ------------------------------------------------ installer
def test_installer_which_fallback_rejects_cwd_shadow(
        tmp_path, monkeypatch):
    bi = _load("bi_suite40b", "scripts/build_installer.py")
    planted = _exe(tmp_path / "npm")
    real = _exe(tmp_path / "tools" / "npm")
    monkeypatch.chdir(tmp_path)
    # Force the fallback lane: primary resolver unavailable.
    broken = types.ModuleType("friday.bounded_subprocess")

    def _boom(name, env=None):
        raise ImportError("resolver unavailable")

    broken.resolve_executable = _boom
    monkeypatch.setitem(
        sys.modules, "friday.bounded_subprocess", broken)
    monkeypatch.setattr(bi.shutil, "which", lambda name: str(planted))
    assert bi._resolve_tool("npm") is None
    monkeypatch.setattr(bi.shutil, "which", lambda name: str(real))
    assert bi._resolve_tool("npm") == str(real)
    monkeypatch.setattr(
        bi.shutil, "which",
        lambda name: str(tmp_path / "tools" / "missing"))
    assert bi._resolve_tool("npm") is None
    monkeypatch.setattr(bi.shutil, "which", lambda name: "./npm")
    assert bi._resolve_tool("npm") is None
