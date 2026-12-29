"""Prod3 lane D holdouts (2026-12-30): latency/security/
packaging subprocess final-output probes.

Defects reproduced on 02cd665d before the fix, with real
child processes (synthetic fixtures, split secret shapes):
- capture_output buffered unbounded output before any cap:
  agent-desktop 20MB envelope, escalation CLI 20MB answer,
  ffmpeg 10MB stderr, presence/autostart 8MB, import-health
  10MB all landed in RAM first; abilities probe stalled the
  full 5s timeout on a spewing version command;
- every helper child inherited the daemon environment,
  provider API keys included (agent-desktop, escalation CLI,
  ffmpeg, abilities probe, PowerShell probes);
- a child that exited after spawning a pipe-holding helper
  read as TIMEOUT (agent-desktop, valid envelope delivered)
  or lost its completed answer past the deadline
  (escalation CLI, helper orphaned);
- bare helper names resolve through cwd first on Windows
  (powershell/tasklist/claude/agent-desktop/build tools);
- installer dist scan waved keys in binary/no-extension/
  .jsonl payloads and browser-store/bare credential files,
  and flagged placeholder assignments in shipped docs;
- thermal/agent-version/ability probes stampeded under
  concurrent callers; ffmpeg fontconfig used a predictable
  temp path written through symlinks.
"""
import importlib.util
import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")
os.environ.setdefault("JARVIS_DRY_RUN", "1")
ROOT = Path(__file__).resolve().parents[2]
FAKE_KEY = "nvapi-" + "A" * 40


def _fake_bin(tmp_path, name, body):
    path = tmp_path / name
    path.write_text("#!/usr/bin/env python3\n" + body,
                    encoding="utf-8")
    path.chmod(0o755)
    return str(path)


@pytest.fixture(autouse=True)
def _dummy_keys(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", FAKE_KEY)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-" + "B" * 40)


# ------------------------------------------------ bounded runner core
def test_bounded_spew_capped_and_env_scrubbed():
    from friday.bounded_subprocess import run_bounded
    result = run_bounded(
        [sys.executable, "-c",
         "import os,sys;print(sorted(k for k in os.environ "
         "if 'API_KEY' in k));sys.stdout.write('x'*5_000_000)"],
        timeout_s=10, max_stdout_chars=100_000,
        max_stderr_chars=1000)
    assert result.returncode == 0
    assert len(result.stdout) == 100_000
    assert result.stdout_total > 5_000_000
    assert result.overflow is True
    assert result.stdout.startswith("[]")


def test_bounded_completed_child_pipe_holding_helper():
    from friday.bounded_subprocess import run_bounded
    started = time.monotonic()
    result = run_bounded(
        [sys.executable, "-c",
         "import subprocess,sys;"
         "subprocess.Popen([sys.executable,'-c',"
         "'import time;time.sleep(4)']);"
         "print('final answer', flush=True)"],
        timeout_s=3, eof_grace_s=0.1)
    elapsed = time.monotonic() - started
    assert result.returncode == 0
    assert result.stdout == "final answer\n"
    assert result.pipe_open is True
    assert elapsed < 2.0


def test_bounded_timeout_reaps_helper_tree(tmp_path):
    from friday.bounded_subprocess import run_bounded
    marker = tmp_path / "helper-ran.txt"
    code = (
        "import subprocess,sys,time;"
        "subprocess.Popen([sys.executable,'-c',"
        f"\"import time;time.sleep(1.2);"
        f"open({str(marker)!r},'w').write('x')\"]);"
        "time.sleep(30)")
    result = run_bounded([sys.executable, "-c", code],
                         timeout_s=0.5, eof_grace_s=0.1)
    assert result.timed_out is True
    assert result.kill_failed is False
    time.sleep(1.6)
    assert not marker.exists(), "helper survived tree kill"


def test_resolve_executable_skips_cwd_and_relative(
        tmp_path, monkeypatch):
    from friday.bounded_subprocess import resolve_executable
    planted = tmp_path / "claude"
    planted.write_text("#!/bin/sh\necho planted\n", encoding="utf-8")
    planted.chmod(0o755)
    real_dir = tmp_path / "realbin"
    real_dir.mkdir()
    real = real_dir / "claude"
    real.write_text("#!/bin/sh\necho real\n", encoding="utf-8")
    real.chmod(0o755)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(
        "PATH", os.pathsep.join([".", "relative", str(real_dir)]))
    assert resolve_executable("claude") == str(real)
    monkeypatch.setenv("PATH", ".")
    assert resolve_executable("claude") is None


def test_scrubbed_env_allowlist_case_insensitive():
    from friday.bounded_subprocess import scrubbed_env
    env = scrubbed_env(
        {"Path": "/usr/bin", "NVIDIA_API_KEY": FAKE_KEY,
         "LC_TIME": "en_IN", "LD_PRELOAD": "/tmp/evil.so",
         "HOME": "/home/x"},
        extra_keep=("CARGO_HOME",),
        overrides={"CI": "1"})
    assert env["Path"] == "/usr/bin"
    assert "NVIDIA_API_KEY" not in env
    assert "LD_PRELOAD" not in env
    assert env["LC_TIME"] == "en_IN"
    assert env["CI"] == "1"


# ------------------------------------------------ agent-desktop lane
def test_agent_desktop_spew_env_and_pipe_helper(tmp_path):
    from friday.human.agent_desktop import (
        AgentDesktopClient, AgentDesktopError)
    spew = _fake_bin(
        tmp_path, "agent-desktop",
        "import sys;sys.stdout.write('x'*10_000_000)\n")
    started = time.monotonic()
    with pytest.raises(AgentDesktopError) as caught:
        AgentDesktopClient(binary=spew, timeout_s=10).call("status")
    assert caught.value.code == "OUTPUT_TOO_LARGE"
    assert time.monotonic() - started < 5

    env_bin = _fake_bin(
        tmp_path, "agent-desktop-env",
        "import os,json;print(json.dumps({'ok':True,'data':"
        "sorted(k for k in os.environ if 'API_KEY' in k)}))\n")
    assert AgentDesktopClient(binary=env_bin).call("status") == []

    helper = _fake_bin(
        tmp_path, "agent-desktop-helper",
        "import subprocess,sys,json;"
        "subprocess.Popen([sys.executable,'-c',"
        "'import time;time.sleep(4)']);"
        "print(json.dumps({'ok':True,'data':'done'}),flush=True)\n")
    started = time.monotonic()
    assert AgentDesktopClient(
        binary=helper, timeout_s=3).call("status") == "done"
    assert time.monotonic() - started < 2


def test_agent_version_single_flight(tmp_path):
    from friday.human.agent_desktop import AgentDesktopClient
    counter = tmp_path / "count.txt"
    binary = _fake_bin(
        tmp_path, "agent-desktop-ver",
        "import json,pathlib;"
        f"p=pathlib.Path({str(counter)!r});"
        "p.write_text(str(int(p.read_text() or 0)+1) "
        "if p.exists() else '1');"
        "import time;time.sleep(0.3);"
        "print(json.dumps({'ok':True,'data':"
        "{'version':'1.4.1'}}))\n")
    client = AgentDesktopClient(binary=binary)
    threads = [threading.Thread(target=client.ensure_pinned)
               for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert counter.read_text(encoding="utf-8") == "1"


# ------------------------------------------------ escalation CLI lane
def test_escalation_spew_env_pipe_and_overflow():
    from friday.escalation.core import CliDelegationAdapter
    out, code = CliDelegationAdapter._run_cli(
        [sys.executable, "-c",
         "import os;print([k for k in os.environ "
         "if 'API_KEY' in k])"], "prompt", 10, None)
    assert (out.strip(), code) == ("[]", 0)

    started = time.monotonic()
    out, code = CliDelegationAdapter._run_cli(
        [sys.executable, "-c",
         "import subprocess,sys;"
         "subprocess.Popen([sys.executable,'-c',"
         "'import time;time.sleep(4)']);"
         "print('completed answer', flush=True)"],
        "prompt", 3, None)
    assert (out, code) == ("completed answer\n", 0)
    assert time.monotonic() - started < 2

    out, code = CliDelegationAdapter._run_cli(
        [sys.executable, "-c",
         "import sys;sys.stdout.write('y'*5_000_000)"],
        "prompt", 10, None)
    assert (out, code) == ("", "overflow")


# ------------------------------------------------ probes / ffmpeg
def test_abilities_probe_spew_fast_and_scrubbed():
    from friday.abilities.registry import AbilityRegistry
    started = time.monotonic()
    code, out = AbilityRegistry._default_runner(
        [sys.executable, "-c",
         "import os,sys;print([k for k in os.environ "
         "if 'API_KEY' in k]);sys.stdout.write('q'*3_000_000)"])
    assert code is None
    assert len(out) <= 65536
    assert out.startswith("[]")
    assert time.monotonic() - started < 3


def test_ffmpeg_env_scrubbed_and_runner_tail():
    from friday.motor.video_verify import (
        _default_runner, ffmpeg_env)
    assert not [k for k in ffmpeg_env() if "API_KEY" in k]
    code, _out, err = _default_runner(
        [sys.executable, "-c",
         "import sys;sys.stderr.write('z'*3_000_000);"
         "sys.stderr.write('TAIL-MARKER')"])
    assert code == 0
    assert len(err) <= 262144
    assert err.endswith("TAIL-MARKER")


def test_thermal_single_flight():
    from friday import presence
    presence._thermal_cache.clear()
    calls = []

    def producer():
        calls.append(1)
        time.sleep(0.3)
        return {"thermal_throttling": None,
                "thermal_celsius": None,
                "unavailable": ("thermal",), "degraded": []}

    threads = [threading.Thread(
        target=presence._cached_thermal,
        args=("prod3d-test", producer)) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert len(calls) == 1
    presence._thermal_cache.clear()


def test_import_health_spew_bounded(tmp_path):
    from friday.hardening.import_health import check_import_health
    (tmp_path / "chattymod.py").write_text(
        "import sys;sys.stdout.write('w'*5_000_000)\n",
        encoding="utf-8")
    started = time.monotonic()
    result = check_import_health(
        ["chattymod"], base=tmp_path, timeout_s=10, workers=1)
    assert result["ok"] == 1
    assert time.monotonic() - started < 5


# ------------------------------------------------ packaging dist scan
def _build_installer():
    spec = importlib.util.spec_from_file_location(
        "build_installer_prod3d", ROOT / "scripts"
        / "build_installer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("rel", [
    ("Cookies",), ("Local State",), ("Web Data",),
    ("secrets",), ("credentials",), (".git", "config"),
    (".ssh", "known_hosts"), (".aws", "credentials"),
    ("session.json",), ("wallet.json",),
])
def test_dist_forbidden_browser_and_bare_credential_files(rel):
    assert _build_installer()._forbidden_shipped(rel) is True


@pytest.mark.parametrize("name", [
    "notes.bin", "payload", "lib.dll", "mod.pyc",
    "data.jsonl", "archive.zip", "image.png",
])
def test_dist_binary_payload_key_scanned(tmp_path, name):
    path = tmp_path / name
    path.write_bytes(b"\x00\x01" + FAKE_KEY.encode() + b"\x00")
    assert _build_installer()._content_has_secret(path) is True


def test_dist_placeholder_assignment_not_flagged(tmp_path):
    bi = _build_installer()
    for text in ("api_key = your-key-here\n",
                 "password: changeme\n",
                 "token = <insert-token>\n",
                 "api_key: ${NVIDIA_API_KEY}\n"):
        path = tmp_path / "notes.txt"
        path.write_text(text, encoding="utf-8")
        assert bi._content_has_secret(path) is False, text
    # A real key beside a placeholder still fails.
    path = tmp_path / "notes.txt"
    path.write_text(
        f"api_key = your-key-here\nbackup = {FAKE_KEY}\n",
        encoding="utf-8")
    assert bi._content_has_secret(path) is True


def test_dist_inventory_hashes_clean_binary(tmp_path, monkeypatch):
    bi = _build_installer()
    dist = tmp_path / "dist" / "jarvis-daemon"
    dist.mkdir(parents=True)
    (dist / "jarvis-daemon.exe").write_bytes(b"MZ-clean")
    (dist / "payload.bin").write_bytes(b"\x00clean\x00")
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    hashes, forbidden, symlinks = bi._dist_inventory()
    assert forbidden == [] and symlinks == []
    assert set(hashes) == {"jarvis-daemon.exe", "payload.bin"}


def test_build_tool_resolution_skips_cwd_shadow(
        tmp_path, monkeypatch):
    bi = _build_installer()
    planted = tmp_path / "npm"
    planted.write_text("#!/bin/sh\necho planted\n", encoding="utf-8")
    planted.chmod(0o755)
    real_dir = tmp_path / "realbin"
    real_dir.mkdir()
    real = real_dir / "npm"
    real.write_text("#!/bin/sh\necho real\n", encoding="utf-8")
    real.chmod(0o755)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(
        "PATH", os.pathsep.join([".", str(real_dir)]))
    assert bi._resolve_tool("npm") == str(real)
