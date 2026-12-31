"""Run50 fix lane C holdouts (unseen variations).

Class: Windows-host semantics the POSIX simulation missed
(case-insensitive directory identity, missing synthetic
drive paths, ``..`` cwd shadows) and probe truthfulness
(substrate_status=windows_failed / trial_ok=false beside
a bare desktop ``verdict.ok=true``, exit 1, no lane named).
Voice off, no PC, no network, dry-run via conftest.
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]


def _module(name, rel):
    spec = importlib.util.spec_from_file_location(
        name, ROOT / rel)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MOD = _module("windows_substrate_trial_run50c",
              "scripts/windows_substrate_trial.py")


def _env_ok(data=None):
    return json.dumps({"ok": True, "data": data or {}})


def _env_err(code):
    return json.dumps({"ok": False, "error": {"code": code}})


SNAPSHOT = {
    "window_id": "w-1", "complete": True,
    "elements": [
        {"ref_id": "@sabc123:e1", "role": "button",
         "name": "Secret Window Title",
         "native_id": "btn-1", "description": "go"},
        {"ref_id": "@sabc123:e2", "role": "textbox",
         "name": "Search", "native_id": "box-1"}]}
WINDOWS = [{"id": "w-1", "title": "Secret Window Title",
            "app_name": "app.exe", "is_focused": True,
            "accessible": True}]


class FakeRunner:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def __call__(self, argv, **kwargs):
        assert kwargs.get("shell") is False
        self.calls.append(list(argv))
        returncode, stdout = self.handler(list(argv))
        return SimpleNamespace(
            returncode=returncode, stdout=stdout, stderr="")


def _handler(snapshot=SNAPSHOT, windows=WINDOWS,
             version="1.4.1"):
    def handle(argv):
        args = argv[1:]
        if args == ["version"]:
            return 0, _env_ok({"version": version})
        if args == ["status"]:
            return 0, _env_ok({"platform": "windows"})
        if args == ["list-windows"]:
            return 0, _env_ok(windows)
        if args[:1] == ["snapshot"] and "--root" in args:
            root = args[args.index("--root") + 1]
            if root == "@e8":
                return 1, _env_err("INVALID_ARGS")
            if root.rsplit(":e", 1)[-1] in (
                    "999999", "999998", "999997",
                    "999996", "999995"):
                return 1, _env_err("SNAPSHOT_NOT_FOUND")
            return 0, _env_ok({"elements": []})
        if args[:1] == ["snapshot"]:
            return 0, _env_ok(snapshot)
        raise AssertionError(f"unexpected argv {argv}")
    return handle


def _windows_result(runner, which=None, environ=None,
                    children=3, **kwargs):
    which = which or (
        lambda name: "/fake/agent-desktop"
        if name == "agent-desktop" else None)
    original = MOD._builtin_lane
    MOD._builtin_lane = lambda platform: {
        "substrate": {
            "uiautomation": {"imported": True},
            "pywinauto": {"imported": True}},
        "desktop_children": children}
    try:
        return MOD.build_result(
            "win32", runner=runner, which=which,
            environ={} if environ is None else environ,
            **kwargs)
    finally:
        MOD._builtin_lane = original


def _assert_coherent(result):
    assert result["ok"] is result["trial_ok"]
    assert "verdict" not in result
    assert "verdict_ok" not in result
    assert bool(result["failure_reasons"]) is (
        not result["trial_ok"]), result
    if result["trial_ok"]:
        assert result["substrate_status"] in (
            "windows_cli_ok", "windows_ok_cli_unavailable")
    else:
        assert result["substrate_status"] in (
            "windows_failed", "not_windows")
    assert "Secret Window Title" not in json.dumps(result)


# ------------------------------------------------ probe coherence
def test_probe_failure_names_lane_beside_desktop_verdict():
    # Run50 shape: desktop snapshot fine, CLI lane broken.
    result = _windows_result(
        FakeRunner(_handler(version="1.4.0")),
        environ={"JARVIS_REQUIRE_AGENT_DESKTOP": "1"})
    _assert_coherent(result)
    assert result["trial_ok"] is False
    assert result["substrate_status"] == "windows_failed"
    # The desktop evidence is scoped by name, not overall.
    assert result["desktop_verdict"]["ok"] is True
    assert result["desktop_verdict_ok"] is True
    assert any(reason.startswith("cli_version_failed")
               for reason in result["failure_reasons"])
    assert any(
        reason.startswith("agent_desktop_client_failed")
        for reason in result["failure_reasons"])


def test_probe_success_and_builtin_only_limitations():
    result = _windows_result(
        FakeRunner(_handler()),
        environ={"JARVIS_REQUIRE_AGENT_DESKTOP": "1"})
    _assert_coherent(result)
    assert result["trial_ok"] is True
    assert result["failure_reasons"] == []
    assert result["limitations"] == []

    builtin = _windows_result(
        FakeRunner(_handler()), which=lambda name: None)
    _assert_coherent(builtin)
    assert builtin["trial_ok"] is True
    assert builtin["cli_status"] == "unavailable"
    assert builtin["limitations"] == [
        "cli_unavailable_builtin_lane_only"]

    required = _windows_result(
        FakeRunner(_handler()), which=lambda name: None,
        require_cli=True)
    _assert_coherent(required)
    assert required["trial_ok"] is False
    assert "agent_desktop_not_discovered" in \
        required["failure_reasons"] or \
        "cli_not_discovered" in required["failure_reasons"]


def test_probe_no_window_and_off_windows_reasons():
    result = _windows_result(
        FakeRunner(_handler(windows=[])),
        environ={"JARVIS_REQUIRE_AGENT_DESKTOP": "1"})
    _assert_coherent(result)
    assert result["trial_ok"] is False
    assert any("WINDOW_NOT_FOUND" in reason
               for reason in result["failure_reasons"])

    off = MOD.build_result(
        "linux", runner=FakeRunner(_handler()),
        which=lambda name: "/fake/agent-desktop",
        environ={})
    _assert_coherent(off)
    assert off["failure_reasons"] == ["not_windows"]
    assert MOD.main([], platform="linux",
                    runner=FakeRunner(_handler()),
                    environ={}) == MOD.EXIT_NOT_WINDOWS


def test_probe_import_failure_reason_despite_desktop_ok():
    original = MOD._builtin_lane
    MOD._builtin_lane = lambda platform: {
        "substrate": {
            "uiautomation": {"imported": True},
            "pywinauto": {"imported": False,
                           "error": "ImportError"}},
        "desktop_children": 2}
    try:
        result = MOD.build_result(
            "win32", runner=FakeRunner(_handler()),
            which=lambda name: None, environ={})
    finally:
        MOD._builtin_lane = original
    _assert_coherent(result)
    assert result["desktop_verdict_ok"] is True
    assert result["trial_ok"] is False
    assert "pywinauto_import_failed" in \
        result["failure_reasons"]


# ------------------------------------------- bounded default runner
def test_bounded_runner_real_child_and_spawn_failure(
        tmp_path):
    script = tmp_path / "agent-desktop"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "print(json.dumps({'ok': True, 'data': "
        "{'version': '1.4.1', 'argv': sys.argv[1:]}}))\n",
        encoding="utf-8")
    script.chmod(0o755)
    proc = MOD._bounded_runner(
        [str(script), "version"], shell=False,
        capture_output=True, text=True, errors="replace",
        timeout=10)
    assert proc.returncode == 0
    assert json.loads(proc.stdout)["data"]["version"] == \
        "1.4.1"
    try:
        MOD._bounded_runner(
            [str(tmp_path / "missing.exe")], timeout=5)
    except OSError:
        pass
    else:
        raise AssertionError("missing binary must not spawn")
    try:
        MOD._bounded_runner([str(script)], shell=True,
                            timeout=5)
    except ValueError:
        pass
    else:
        raise AssertionError("shell must refuse")


def test_bounded_runner_timeout_is_typed(tmp_path):
    script = tmp_path / "sleeper"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import time; time.sleep(30)\n", encoding="utf-8")
    script.chmod(0o755)
    try:
        MOD._bounded_runner([str(script)], timeout=1)
    except subprocess.TimeoutExpired:
        pass
    else:
        raise AssertionError("timeout must be typed")


def test_discover_default_skips_cwd_plant(
        tmp_path, monkeypatch):
    # Default discovery is the absolute-PATH resolver:
    # a cwd plant never wins over the real PATH entry.
    cwd = tmp_path / "cwd"
    real = tmp_path / "realbin"
    for directory in (cwd, real):
        directory.mkdir()
        for name in ("agent-desktop", "agent-desktop.exe",
                     "agent-desktop.cmd"):
            path = directory / name
            path.write_text("#!/bin/sh\necho real\n",
                            encoding="utf-8")
            path.chmod(0o755)
    monkeypatch.chdir(cwd)
    env = {"PATH": str(real),
           "PATHEXT": ".COM;.EXE;.BAT;.CMD"}
    found = MOD.discover(environ=env)
    assert found["agent-desktop"] is not None
    assert Path(found["agent-desktop"]).parent == real
    # PATH naming only cwd (relative/empty entries) finds
    # nothing rather than the plant.
    found = MOD.discover(environ={"PATH": ".",
                                  "PATHEXT": ".EXE;.CMD"})
    assert found["agent-desktop"] is None


# ------------------------------------------------ workflow honesty
def test_workflow_probe_steps_exit_truthfully():
    text = (ROOT / ".github" / "workflows"
            / "windows-proof.yml").read_text(encoding="utf-8")
    probe = text.split("test-shards:")[0]
    # Pinned, integrity-verified installer; no npm shim.
    assert "scripts/install_agent_desktop.py" in probe
    assert "npm install -g agent-desktop" not in probe
    for step_name in ("Windows host probe",
                      "Panel boot probe (voice off)",
                      "Substrate trial behind executor_core",
                      "Collect tests"):
        step = probe.split(step_name, 1)[1]
        step = step.split("- name:", 1)[0]
        assert "continue-on-error" not in step, step_name
        assert "exit $code" in step, step_name
    substrate = probe.split(
        "Substrate trial behind executor_core", 1)[1]
    substrate = substrate.split("- name:", 1)[0]
    # JSON stdout and stderr are separate artifacts.
    assert "> substrate-trial.json 2>" in substrate
    assert "substrate-trial.json 2>&1" not in substrate


# ------------------------------------------- windows spelling shadows
def test_windows_spelling_dotdot_shadow_on_posix(monkeypatch):
    from friday.bounded_subprocess import acceptable_which_hit
    monkeypatch.setattr(os, "getcwd", lambda: r"C:\Repo")
    if os.name != "nt":
        # Unstatable here, but cwd identity is lexical.
        assert acceptable_which_hit(
            r"C:\Tools\..\Repo\NPM.CMD", "npm") is None
        assert acceptable_which_hit(
            r"C:\Repo\.\NPM.CMD", "npm") is None
        assert acceptable_which_hit(
            r"c:\repo\NPM.CMD", "npm") is None
        # Outside cwd, right name: the verdict available,
        # returned under the one canonical spelling
        # (prod13-d: ./../duplicate separators and
        # trailing dots/spaces resolve lexically in
        # every component, not just the leaf).
        assert acceptable_which_hit(
            r"C:\Tools\..\Tools\NPM.CMD", "npm") == \
            r"C:\Tools\NPM.CMD"
