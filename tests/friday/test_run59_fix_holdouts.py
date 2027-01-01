"""Run59 fix holdouts (Windows-simulated on any host).

Run59 (proof62, exact 8f53a8bf) failed 4: which
reserved/invisible, which hardlink other name,
credential-shaped subdir create, benign neighbours
(suite52-fixed, verified in the merged tree).

- Hardlink: Windows stat does not reliably report
  st_nlink, so the multiply-linked gate let a trusted
  name hardlinked to the planted cwd file resolve.
  Simulated here by reporting st_nlink=1 (and, in the
  second case, st_ino=0) for the candidate: inode
  identity, then samefile, must still refuse.
- Credential subdir: the reconstructed landing joined
  a forward-slash requested name onto a Windows root,
  naming the file with mixed separators.  Simulated
  with the mirror spelling (backslash name on a POSIX
  root): created_files must name the real landing
  with one separator spelling.
- Spaced program names are real programs, proved on
  a file that exists in a spaced directory.
"""
from __future__ import annotations

import os
import pathlib
import tempfile
import types

os.environ["FRIDAY_DRY_RUN"] = "1"

from friday.actions.file_tool import FileTool
from friday.executor import ExecutionContext, GoalExecutor
from friday.planner.decomposer import TaskStatus
from friday.planner.operator_planner import OperatorStep
from friday.tools.registry import ToolCapability


def _planted(tmp_path, monkeypatch, subdir=False):
    cwd = tmp_path / "cwd"
    tools = tmp_path / "tools"
    cwd.mkdir()
    tools.mkdir()
    home = cwd / "nested" if subdir else cwd
    if subdir:
        home.mkdir()
    planted = home / "planted"
    planted.write_text("x", encoding="utf-8")
    planted.chmod(0o755)
    os.link(planted, tools / "real")
    clean = tools / "clean"
    clean.write_text("y", encoding="utf-8")
    clean.chmod(0o755)
    monkeypatch.chdir(cwd)
    return cwd, tools, clean


def _stat_spoof(monkeypatch, candidate, **overrides):
    real_stat = os.stat

    def spoof(path, *args, **kwargs):
        result = real_stat(path, *args, **kwargs)
        if str(path) == str(candidate):
            fields = {
                name: getattr(result, name)
                for name in dir(result)
                if name.startswith("st_")}
            fields.update(overrides)
            return types.SimpleNamespace(**fields)
        return result

    monkeypatch.setattr(os, "stat", spoof)


def test_hardlink_refused_when_nlink_unreported(
        tmp_path, monkeypatch):
    from friday.bounded_subprocess import (
        acceptable_which_hit, resolve_executable)
    _cwd, tools, clean = _planted(tmp_path, monkeypatch)
    _stat_spoof(monkeypatch, tools / "real", st_nlink=1)
    assert acceptable_which_hit(
        str(tools / "real"), "real") is None
    assert resolve_executable(
        "real", env={"PATH": str(tools)}) is None
    assert resolve_executable(
        "clean", env={"PATH": str(tools)}) == str(clean)


def test_hardlink_refused_when_inode_unreported(
        tmp_path, monkeypatch):
    from friday.bounded_subprocess import (
        acceptable_which_hit, resolve_executable)
    _cwd, tools, clean = _planted(
        tmp_path, monkeypatch, subdir=True)
    _stat_spoof(
        monkeypatch, tools / "real",
        st_nlink=1, st_ino=0)
    assert acceptable_which_hit(
        str(tools / "real"), "real") is None
    assert resolve_executable(
        "real", env={"PATH": str(tools)}) is None
    assert resolve_executable(
        "clean", env={"PATH": str(tools)}) == str(clean)


def test_spaced_program_in_spaced_dir_resolves(tmp_path):
    from friday.bounded_subprocess import (
        acceptable_which_hit, resolve_executable)
    spaced_dir = tmp_path / "my tools"
    spaced_dir.mkdir()
    spaced = spaced_dir / "my tool.exe"
    spaced.write_text("x", encoding="utf-8")
    spaced.chmod(0o755)
    assert acceptable_which_hit(
        str(spaced), "my tool") == str(spaced)
    assert resolve_executable(
        "my tool.exe",
        env={"PATH": str(spaced_dir)}) == str(spaced)


class _CountingTool(FileTool):
    def __init__(self, output_dir):
        super().__init__(output_dir=output_dir)
        self.calls = 0

    def create_file(self, filename, content="",
                    approved=False):
        self.calls += 1
        return super().create_file(
            filename, content, approved)


def _run(tool, target):
    ex = GoalExecutor(file_tool=tool)
    ctx = ExecutionContext(goal="make a file")
    ctx.generated_content = "hello world content"
    step = OperatorStep(
        capability=ToolCapability.CREATE_FILE,
        tool_name="t", target=target,
        description="step", status=TaskStatus.PENDING,
        order=0)
    return ex._execute_step(step, ctx), ctx


def test_credential_subdir_backslash_name_one_spelling():
    with tempfile.TemporaryDirectory() as base:
        tool = _CountingTool(base)
        out, ctx = _run(
            tool, target="tmpz9x8y7w6\\notes.txt")
        assert out.startswith("Created file:"), out
        assert tool.calls == 1
        landed = pathlib.Path(base) / "tmpz9x8y7w6" \
            / "notes.txt"
        assert ctx.created_files == [str(landed)]
        other = "\\" if os.sep == "/" else "/"
        assert other not in ctx.created_files[0]
        assert landed.read_text(
            encoding="utf-8") == "hello world content"


def test_credential_deep_subdir_forward_name_one_spelling():
    with tempfile.TemporaryDirectory() as base:
        tool = _CountingTool(base)
        out, ctx = _run(
            tool,
            target="tmpa1b2c3d4/inner/notes.txt")
        assert out.startswith("Created file:"), out
        assert tool.calls == 1
        landed = pathlib.Path(base) / "tmpa1b2c3d4" \
            / "inner" / "notes.txt"
        assert ctx.created_files == [str(landed)]
        other = "\\" if os.sep == "/" else "/"
        assert other not in ctx.created_files[0]
