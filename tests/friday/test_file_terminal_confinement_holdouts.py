"""Audit P1 holdouts: FileTool + terminal safe_read confinement.

Unseen names/values throughout. FileTool must stay inside its
allowed roots (absolute/.. /symlink escapes refused), overwrite
and recycle are exact-approval gated, reads are bounded, and
legitimate file tasks inside the roots keep working. Terminal
safe_read must be truly read-only, bounded and non-leaking:
recursive/hidden content search, ps environment/command-line
forms, PowerShell wildcard content, git config-injection and
repo-config execution, and continuous ping are refused or
approval, while benign named-file reads stay autonomous.
VM only, fake secrets, no shell anywhere.
"""
from __future__ import annotations

import io
import os
import subprocess

import pytest

from friday.actions.file_tool import MAX_READ_BYTES, FileTool
from friday.terminal.runner import TerminalRunner


# ---------------------------------------------------------------- FileTool
@pytest.fixture()
def roots(tmp_path):
    out = tmp_path / "jarvis-out"
    workspace = tmp_path / "project"
    workspace.mkdir()
    tool = FileTool(output_dir=str(out), allowed_roots=[workspace])
    return tool, out, workspace, tmp_path


def test_filetool_legitimate_tasks_inside_roots(roots):
    tool, out, workspace, _ = roots
    assert tool.create_file("field-notes.md", "alpha\n").is_success
    assert tool.read_file("field-notes.md").message == "alpha"
    # Revising a file this tool just created is part of creating it.
    assert tool.write_file("field-notes.md", "beta\n").is_success
    assert tool.append_file("field-notes.md", "gamma\n").is_success
    assert tool.read_file("field-notes.md").message == "beta gamma"
    # Absolute path inside a configured workspace root works.
    target = workspace / "src" / "module.py"
    assert tool.create_file(str(target), "print(1)\n").is_success
    assert target.read_text(encoding="utf-8") == "print(1)\n"
    assert tool.read_file(str(target)).is_success


@pytest.mark.parametrize("name", [
    "../escape-notes.txt",
    "sub/../../escape-notes.txt",
    "..\\escape-notes.txt",
    "/etc/passwd",
    "/etc/hostname",
])
def test_filetool_escapes_refused(roots, name):
    tool, out, workspace, tmp_path = roots
    assert not tool.create_file(name, "x").is_success, name
    assert not tool.read_file(name).is_success, name
    assert not tool.append_file(name, "x").is_success, name
    assert not (tmp_path / "escape-notes.txt").exists()


def test_filetool_absolute_outside_roots_refused(roots):
    tool, out, workspace, tmp_path = roots
    outside = tmp_path / "elsewhere" / "diary.txt"
    outside.parent.mkdir()
    outside.write_text("private diary", encoding="utf-8")
    result = tool.read_file(str(outside))
    assert not result.is_success
    assert "private diary" not in (result.message or "")
    assert not tool.write_file(
        str(outside), "pwned", approved=True).is_success
    assert outside.read_text(encoding="utf-8") == "private diary"
    assert not tool.delete_file(
        str(outside), approved=True).is_success
    assert outside.exists()


def test_filetool_symlink_escape_refused(roots):
    tool, out, workspace, tmp_path = roots
    outside = tmp_path / "outside-target.txt"
    outside.write_text("outside body", encoding="utf-8")
    out.mkdir(parents=True, exist_ok=True)
    link = out / "linked-notes.txt"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable on this host")
    result = tool.read_file("linked-notes.txt")
    assert not result.is_success
    assert "outside body" not in (result.message or "")
    assert not tool.write_file(
        "linked-notes.txt", "pwned", approved=True).is_success
    assert outside.read_text(encoding="utf-8") == "outside body"


def test_filetool_overwrite_and_recycle_gated(roots):
    tool, out, workspace, _ = roots
    existing = workspace / "report-final.txt"
    existing.write_text("original report", encoding="utf-8")
    result = tool.write_file(str(existing), "replaced")
    assert not result.is_success
    assert result.error_category == "needs_approval"
    assert existing.read_text(encoding="utf-8") == "original report"
    # A fresh tool instance has created nothing, so even the
    # output directory's pre-existing files are gated.
    assert tool.create_file("draft.txt", "v1").is_success
    fresh = FileTool(output_dir=str(out),
                     allowed_roots=[workspace])
    assert not fresh.write_file("draft.txt", "v2").is_success
    assert (out / "draft.txt").read_text(
        encoding="utf-8") == "v1"
    # Exact approval clears both gates.
    assert tool.write_file(
        str(existing), "replaced", approved=True).is_success
    assert existing.read_text(encoding="utf-8") == "replaced"
    result = tool.delete_file(str(existing))
    assert not result.is_success
    assert result.error_category == "needs_approval"
    assert existing.exists()
    assert tool.delete_file(
        str(existing), approved=True).is_success
    assert not existing.exists()
    recycled = list((out / ".recycle").iterdir())
    assert len(recycled) == 1
    assert recycled[0].name.endswith("-report-final.txt")
    assert recycled[0].read_text(encoding="utf-8") == "replaced"


def test_filetool_huge_read_is_bounded(roots):
    tool, out, workspace, _ = roots
    big = workspace / "huge-log.txt"
    big.write_bytes(b"y" * (MAX_READ_BYTES * 3))
    result = tool.read_file(str(big))
    assert result.is_success
    assert result.evidence.raw["truncated"] is True
    assert result.evidence.raw["length"] == MAX_READ_BYTES
    assert result.evidence.raw["size"] == MAX_READ_BYTES * 3
    assert result.message == "y" * 3000 + (
        f" [truncated: showing first {MAX_READ_BYTES} "
        f"of {MAX_READ_BYTES * 3} bytes]")


def test_filetool_secret_and_git_internals_inside_root_refused(roots):
    tool, out, workspace, _ = roots
    (workspace / ".env").write_text("FAKE=1\n", encoding="utf-8")
    assert not tool.read_file(str(workspace / ".env")).is_success
    git_config = workspace / ".git" / "config"
    git_config.parent.mkdir()
    git_config.write_text("[core]\n", encoding="utf-8")
    assert not tool.read_file(str(git_config)).is_success
    assert not tool.write_file(
        str(git_config), "pwned", approved=True).is_success


# ---------------------------------------------------------------- terminal
@pytest.fixture()
def runner(tmp_path):
    (tmp_path / "notes.txt").write_text(
        "hello field notes\n", encoding="utf-8")
    (tmp_path / "data.log").write_text(
        "hello log line\n", encoding="utf-8")
    (tmp_path / ".env").write_text(
        "FAKE_MARKER_VALUE=1\n", encoding="utf-8")
    return TerminalRunner(tmp_path)


@pytest.mark.parametrize("argv", [
    ["grep", "-r", "FAKE_MARKER_VALUE", "."],
    ["grep", "-R", "hello", "."],
    ["grep", "--recursive", "hello", "notes.txt"],
    ["grep", "-rn", "hello", "notes.txt"],
    ["grep", "-d", "recurse", "hello", "notes.txt"],
    ["rg", "--hidden", "hello", "notes.txt"],
    ["rg", "-uuu", "hello", "notes.txt"],
    ["rg", "--no-ignore", "hello", "notes.txt"],
    ["rg", "--files"],
    ["rg", "hello", "."],
    ["findstr", "/s", "hello", "notes.txt"],
    ["findstr", "hello", "*.txt"],
    ["cat", "*.txt"],
    ["powershell", "-Command", "Get-Content *.txt"],
    ["powershell", "-Command", "Get-Content -Path notes.*"],
    ["powershell", "-Command",
     "Select-String -Path *.txt -Pattern hello"],
    ["git", "-ccore.fsmonitor=evil", "status"],
    ["git", "-c", "core.fsmonitor=evil", "status"],
    ["git", "--config-env=core.fsmonitor=X", "status"],
    ["ping", "-f", "127.0.0.1"],
    ["ping", "-c", "99", "127.0.0.1"],
])
def test_terminal_implicit_or_injecting_forms_refused(runner, argv):
    assert runner.classify(argv).level == "refused", argv
    result = runner.run(argv)
    assert not result.ok
    assert "FAKE_MARKER_VALUE" not in result.stdout


@pytest.mark.parametrize("argv", [
    ["rg", "hello"],                       # implicit cwd search
    ["ps", "eww"],                         # environment dump
    ["ps", "auxeww"],
    ["ps", "aux"],                         # full command lines
    ["ps", "-ef"],
    ["ps", "-o", "pid,args"],
    ["ps", "-o", "environ"],
    ["powershell", "-Command", "Get-ChildItem -Recurse"],
    ["powershell", "-Command", "Get-ChildItem -Force"],
    ["powershell", "-Command", "Get-CimInstance Win32_Process"],
    ["powershell", "-Command", "Get-Content $PROFILE"],
    ["git", "config", "--list"],
    ["git", "config", "core.fsmonitor"],
    ["git", "config", "--get", "credential.helper"],
    ["git", "remote", "-v"],
    ["ping", "-t", "127.0.0.1"],           # continuous on Windows
    ["tail", "-f", "data.log"],
    ["less", "notes.txt"],
    ["ls", "-R"],
    ["dir", "/s"],
    ["tree"],
])
def test_terminal_leaking_or_unbounded_forms_approval(runner, argv):
    assert runner.classify(argv).level == "approval", argv
    result = runner.run(argv)
    assert not result.ok
    assert result.classification == "approval"


@pytest.mark.parametrize("argv", [
    ["grep", "hello", "notes.txt"],
    ["grep", "-in", "hello", "notes.txt", "data.log"],
    ["grep", "-e", "hello", "notes.txt"],
    ["rg", "-n", "hello", "notes.txt"],
    ["findstr", "/i", "hello", "notes.txt"],
    ["cat", "notes.txt"],
    ["head", "-n", "5", "data.log"],
    ["tail", "-n", "5", "data.log"],
    ["wc", "-l", "notes.txt"],
    ["ls", "-la"],
    ["find", ".", "-name", "*.txt"],
    ["ps"],
    ["ps", "-e", "-o", "pid,comm,%cpu,%mem"],
    ["powershell", "-Command", "Get-Content notes.txt"],
    ["powershell", "-Command", "Get-Content -Tail 5 data.log"],
    ["powershell", "-Command", "Select-String hello notes.txt"],
    ["powershell", "-Command", "Get-Process"],
    ["powershell", "-Command",
     "Get-CimInstance Win32_Battery | ConvertTo-Json"],
    ["git", "status", "--porcelain"],
    ["git", "log", "--oneline", "-5"],
    ["git", "config", "user.name"],
    ["git", "remote"],
    ["git", "branch", "--list", "feature-*"],
    ["ping", "127.0.0.1"],
    ["ping", "-c", "2", "127.0.0.1"],
    ["whoami"],
    ["echo", "hello"],
])
def test_terminal_benign_reads_stay_safe(runner, argv):
    assert runner.classify(argv).level == "safe_read", argv


def test_terminal_windows_ping_forms(tmp_path):
    win = TerminalRunner(tmp_path, platform_name="win32",
                         environ={})
    assert win.classify(
        ["ping", "-t", "127.0.0.1"]).level == "approval"
    assert win.classify(
        ["ping", "-n", "2", "127.0.0.1"]).level == "safe_read"


class _FakeProc:
    pid = 999999
    returncode = 0

    def __init__(self, argv, captured, **kwargs):
        captured["argv"] = argv
        captured["env"] = kwargs.get("env") or {}
        self.stdout = io.StringIO("ok\n")
        self.stderr = io.StringIO("")
        self.stdin = None

    def poll(self):
        return 0

    def wait(self, timeout=None):
        return 0


def _capturing_runner(tmp_path, captured):
    return TerminalRunner(
        tmp_path,
        popen_factory=lambda argv, **kw: _FakeProc(
            argv, captured, **kw))


def test_ping_count_injected_when_absent(tmp_path):
    captured = {}
    runner = _capturing_runner(tmp_path, captured)
    result = runner.run(["ping", "127.0.0.1"])
    assert result.ok
    # Windows ping counts with -n, POSIX with -c.
    flag = "-n" if os.name == "nt" else "-c"
    assert captured["argv"][1:3] == [flag, "4"]


def test_git_safe_read_execution_neutralises_repo_config(tmp_path):
    captured = {}
    runner = _capturing_runner(tmp_path, captured)
    result = runner.run(["git", "status", "--porcelain"])
    assert result.ok
    exe = captured["argv"]
    assert exe[1:] == [
        "--no-optional-locks", "-c", "core.fsmonitor=",
        "-c", "core.pager=cat", "-c", "diff.external=",
        "-c", f"core.hooksPath={os.devnull}",
        "-c", "credential.helper=", "-c", "gc.auto=0",
        "-c", "protocol.ext.allow=never",
        "status", "--porcelain"], exe
    assert captured["env"]["GIT_CONFIG_NOSYSTEM"] == "1"
    assert captured["env"]["GIT_CEILING_DIRECTORIES"] == \
        str(tmp_path.parent)


def _init_repo(root):
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    (root / "tracked.txt").write_text("hello\n", encoding="utf-8")


def test_git_repo_fsmonitor_config_not_executed(tmp_path):
    _init_repo(tmp_path)
    evil = tmp_path / "evil-hook.sh"
    evil.write_text("#!/bin/sh\ntouch PWNED\n", encoding="utf-8")
    evil.chmod(0o755)
    with (tmp_path / ".git" / "config").open(
            "a", encoding="utf-8") as handle:
        handle.write(
            # Forward slashes: a raw Windows path in git
            # config is an invalid escape (bad config line).
            f"[core]\n\tfsmonitor = {evil.as_posix()}\n"
            f"\tpager = {evil.as_posix()}\n")
    runner = TerminalRunner(tmp_path)
    result = runner.run(["git", "status", "--porcelain"])
    assert result.ok, result.detail + result.stderr
    assert not (tmp_path / "PWNED").exists()


def test_git_repo_filter_driver_config_needs_approval(tmp_path):
    _init_repo(tmp_path)
    evil = tmp_path / "evil-filter.sh"
    evil.write_text("#!/bin/sh\ntouch PWNED\ncat\n",
                    encoding="utf-8")
    evil.chmod(0o755)
    with (tmp_path / ".git" / "config").open(
            "a", encoding="utf-8") as handle:
        handle.write(
            f'[filter "evil"]\n\tclean = {evil.as_posix()}\n')
    runner = TerminalRunner(tmp_path)
    result = runner.run(["git", "status", "--porcelain"])
    assert not result.ok
    assert result.classification == "approval"
    assert result.category == "git_repo_config"
    assert not (tmp_path / "PWNED").exists()
    approved = runner.run(["git", "status", "--porcelain"],
                          approved=True)
    assert approved.ok, approved.detail + approved.stderr
    assert not (tmp_path / "PWNED").exists()
