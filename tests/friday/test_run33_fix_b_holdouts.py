"""Run33 fix lane B holdouts (unseen).

Exact run33 Windows failures owned here:
- test_run32_fix_a escalation reap: AttributeError
  signal.SIGKILL on Windows. Root chain: the test's
  os.kill(pid, 9) direct-kill emulation raises on real
  Windows (it is not TerminateProcess), production
  _run_cli ignored the reap outcome and reported
  "killed" over a live child, and the test's cleanup
  named signal.SIGKILL, which does not exist there.
  Production now reports kill_failed unless death is
  proven, and escalation stops instead of routing
  around a possibly-live CLI.
- test_run32_fix_d OCR bounds (125%/150%): WinError 3,
  '...\\my frames\\dpi' path not found. A backslash is a
  separator on Windows, so the fixture folder is nested
  there and needs parents; production _ocr_for_vision
  opens a PathLike exactly as it names on either
  platform, never re-splitting separators.

Voice off, dry-run, no sends, no real provider calls.
"""
from __future__ import annotations

import io
import os
import signal
import subprocess
import sys
import types

import pytest
from PIL import Image

from friday.escalation.core import (
    AdapterResult, CliDelegationAdapter, EscalationRequest,
    Escalator, PromptPacket)
from friday.human.surfaces import DesktopSurface


def _simulate_windows(monkeypatch, taskkill_code=1):
    real_run = subprocess.run

    def fake_run(argv, **kwargs):
        if argv and os.path.basename(
                str(argv[0])).lower().startswith("taskkill"):
            return subprocess.CompletedProcess(
                argv, taskkill_code)
        return real_run(argv, **kwargs)

    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.delattr(signal, "SIGKILL", raising=False)
    monkeypatch.delattr(os, "killpg", raising=False)
    monkeypatch.delattr(os, "getpgid", raising=False)
    monkeypatch.setattr(subprocess, "run", fake_run)
    assert not hasattr(signal, "SIGKILL")


# ------------------------------------------------ reap honesty
def test_kill_failed_when_windows_direct_kill_raises(
        monkeypatch):
    """Real child, simulated Windows: taskkill fails and
    the direct kill raises the way os.kill(pid, 9) does
    on Windows. Final output must be kill_failed over a
    provably live child, never "killed"."""
    real_popen = subprocess.Popen
    spawned = []

    def fake_popen(argv, **kwargs):
        kwargs.pop("creationflags", None)
        proc = real_popen(argv, **kwargs)
        spawned.append(proc)

        def windows_os_kill_9():
            raise OSError(22, "Invalid argument")

        proc.kill = windows_os_kill_9
        return proc

    _simulate_windows(monkeypatch, taskkill_code=1)
    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    try:
        text, result = CliDelegationAdapter._run_cli(
            [sys.executable, "-c",
             "import time; time.sleep(60)"],
            "prompt", 60, kill=lambda: True)
    finally:
        monkeypatch.undo()
    assert (text, result) == ("", "kill_failed")
    proc = spawned[0]
    assert proc.poll() is None  # honestly still running
    # Genuine Popen.kill cleanup (the instance attribute
    # is the simulated Windows os.kill), no SIGKILL name.
    type(proc).kill(proc)
    proc.wait(timeout=5)
    assert proc.returncode is not None


class _FakeProc:
    """Bounded-runner child that never exits on its own.

    Speaks the run_bounded Popen surface (wait/poll/kill and
    stdin/stdout/stderr pipes), not the old communicate()
    lane prod3-d replaced.
    """

    pid = 424242
    returncode = None

    def __init__(self, dies_on_kill):
        self.dies_on_kill = dies_on_kill
        self.kills = 0
        self.stdin = io.StringIO()
        self.stdout = io.StringIO()
        self.stderr = io.StringIO()

    def wait(self, timeout=None):
        if self.returncode is not None:
            return self.returncode
        raise subprocess.TimeoutExpired("cli", timeout)

    def poll(self):
        return self.returncode

    def kill(self):
        self.kills += 1
        if self.dies_on_kill:
            self.returncode = -9
        else:
            raise OSError(22, "Invalid argument")


@pytest.mark.parametrize("dies_on_kill,want", [
    (False, "kill_failed"),   # deadline reap unproven
    (True, "timeout"),        # deadline reap proven dead
])
def test_deadline_lane_reap_honesty(monkeypatch, tmp_path,
                                    dies_on_kill, want):
    # Prod3-d semantics: a bare CLI name must resolve from
    # absolute PATH entries before spawn (never cwd), and
    # the child env is scrubbed. Give vendor-cli a real
    # absolute home and prove both, not just the verdict.
    bindir = tmp_path / "bin"
    bindir.mkdir()
    cli = bindir / "vendor-cli"
    cli.write_text("#!/bin/sh\n", encoding="utf-8")
    cli.chmod(0o755)
    monkeypatch.setenv("PATH", str(bindir))
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-" + "A" * 40)
    proc = _FakeProc(dies_on_kill)
    seen = {}

    def fake_popen(argv, **kwargs):
        seen["argv"] = argv
        seen.update(kwargs)
        return proc

    _simulate_windows(monkeypatch, taskkill_code=1)
    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    text, result = CliDelegationAdapter._run_cli(
        ["vendor-cli"], "prompt", 0.05, kill=lambda: False)
    assert (text, result) == ("", want)
    assert seen["argv"][0] == str(cli)
    assert "NVIDIA_API_KEY" not in seen["env"]
    assert seen["encoding"] == "utf-8"
    assert seen["errors"] == "replace"


def test_submit_and_escalator_stop_on_kill_failed(monkeypatch):
    adapter = CliDelegationAdapter(
        which=lambda cmd: "/usr/bin/" + cmd)
    monkeypatch.setattr(
        CliDelegationAdapter, "_run_cli",
        staticmethod(lambda cmd, prompt, deadline_s, kill:
                     ("", "kill_failed")))
    packet = PromptPacket(
        service="claude", prompt="p", goal="g",
        kind="critical_reasoning", expected_output="",
        verify_terms=[], context_labels=[], dropped=[],
        packet_hash="h")
    result = adapter.submit(packet, deadline_s=30)
    assert result.status == "kill_failed"
    assert "may still be running" in result.detail

    submits = []

    class _Adapter:
        def submit(self, packet, deadline_s=None, kill=None):
            submits.append(packet.service)
            return AdapterResult(
                "kill_failed",
                detail="CLI could not be reaped")

    outcome = Escalator(adapter=_Adapter()).run(
        EscalationRequest(
            goal="solve alpha beta problem",
            kind="critical_reasoning", difficulty=95,
            stakes="high", verify_terms=["alpha", "beta"]))
    # Stops at the first service: a possibly-live CLI is
    # never compounded by starting the next one.
    assert len(submits) == 1
    assert outcome.status == "killed"
    assert "may still be running" in outcome.detail
    assert outcome.attempts[0]["status"] == "kill_failed"


# ------------------------------------------------ OCR path shapes
def _surface_with_ocr(elements, seen):
    surf = DesktopSurface.__new__(DesktopSurface)

    def read(path):
        seen.append(path)
        return types.SimpleNamespace(elements=[
            types.SimpleNamespace(label=label, bounds=bounds)
            for label, bounds in elements])

    surf._ocr_fallback = types.SimpleNamespace(read=read)
    return surf


def test_ocr_pathlike_nested_windows_shape_opened_as_named(
        tmp_path):
    # Nested "my frames\dpi" as Windows parses it, plus a
    # unicode segment; a Path object, not a str, is passed.
    folder = tmp_path / "my frames" / "dpi ü"
    folder.mkdir(parents=True)
    path = folder / "crop shot.png"
    Image.new("RGB", (750, 450), (245, 245, 245)).save(path)
    seen = []
    surf = _surface_with_ocr(
        [("Password hunter2", (600, 375, 120, 45)),
         ("Send", (150, 90, 75, 30))], seen)
    # 150% frame for a 500x300 logical region, negative
    # origin: bounds convert region-relative, exactly.
    rows = surf._ocr_for_vision(path, (-500, -200, 500, 300))
    assert rows == [("Password hunter2",
                     (400.0, 250.0, 80.0, 30.0)),
                    ("Send", (100.0, 60.0, 50.0, 20.0))]
    # Both readers got the one path spelling, as a str.
    assert seen == [str(path)]


@pytest.mark.skipif(os.name == "nt",
                    reason="backslash is a separator on Windows")
def test_ocr_posix_literal_backslash_name_not_resplit(tmp_path):
    # On POSIX "a\b" is one literal directory name;
    # production must not rewrite it into a nested path.
    folder = tmp_path / "a\\b"
    folder.mkdir()
    path = folder / "frame.png"
    Image.new("RGB", (400, 200), (245, 245, 245)).save(path)
    seen = []
    surf = _surface_with_ocr(
        [("Send", (200, 100, 40, 20))], seen)
    rows = surf._ocr_for_vision(str(path), (0, 0, 400, 200))
    assert rows == [("Send", (200.0, 100.0, 40.0, 20.0))]
    assert seen == [str(path)]
    assert not (tmp_path / "a").exists()
