"""Suite28: created file vanishing before read-back.

The writer verified existence+size, then the file was gone
for the whole read-back poll (suite11 poll recurred in
suite28 under shard load). One bounded recreate through
the same confined tool, then full re-verification; honest
failure if it vanishes again. No test-specific behaviour:
any create-file step whose artefact disappears mid-step.
"""
from __future__ import annotations

import os
import pathlib
import tempfile

os.environ["FRIDAY_DRY_RUN"] = "1"

from friday.actions.file_tool import FileTool
from friday.executor import ExecutionContext, GoalExecutor
from friday.planner.decomposer import TaskStatus
from friday.planner.operator_planner import OperatorStep
from friday.tools.registry import ToolCapability


class _VanishingTool(FileTool):
    """Real writer; deletes its own output after the first
    ``vanish`` creations, like an AV/sync cleaner would."""

    def __init__(self, output_dir, vanish):
        super().__init__(output_dir=output_dir)
        self._vanish = vanish
        self.calls = 0

    def create_file(self, filename, content="", approved=False):
        self.calls += 1
        result = super().create_file(filename, content, approved)
        if self.calls <= self._vanish and result.is_success:
            # Evidence paths are home-redacted (~/...); expand
            # before touching the real file, as executor does.
            # expanduser trusts $HOME first, which on Windows
            # can be a Git-Bash POSIX spelling naming nothing
            # (run49 FileNotFoundError in this unlink): try
            # the profile roots too and unlink the candidate
            # that actually exists.
            raw = result.evidence.raw["path"]
            candidates = [os.path.expanduser(raw)]
            if raw.startswith("~"):
                rest = raw[1:].lstrip("/\\")
                roots = [os.environ.get("USERPROFILE", ""),
                         os.environ.get("HOMEDRIVE", "")
                         + os.environ.get("HOMEPATH", "")]
                try:
                    roots.append(str(pathlib.Path.home()))
                except Exception:
                    pass
                candidates += [
                    os.path.join(root, rest)
                    for root in roots if root]
            for candidate in candidates:
                if os.path.isfile(candidate):
                    pathlib.Path(candidate).unlink()
                    break
            else:
                raise AssertionError(
                    f"created file not found via any home "
                    f"root: {raw!r} -> {candidates!r}")
        return result


def _run(tool):
    ex = GoalExecutor(file_tool=tool)
    ctx = ExecutionContext(goal="make a file")
    ctx.generated_content = "hello world content"
    step = OperatorStep(
        capability=ToolCapability.CREATE_FILE, tool_name="t",
        target="notes.txt", description="step",
        status=TaskStatus.PENDING, order=0)
    return ex._execute_step(step, ctx), ctx


def test_vanished_once_recreated_and_verified():
    with tempfile.TemporaryDirectory() as d:
        tool = _VanishingTool(d, vanish=1)
        out, ctx = _run(tool)
        assert out.startswith("Created file:")
        assert tool.calls == 2
        assert pathlib.Path(ctx.created_files[0]).read_text(
            encoding="utf-8") == "hello world content"


def test_vanished_twice_honest_failure_bounded():
    with tempfile.TemporaryDirectory() as d:
        tool = _VanishingTool(d, vanish=99)
        out, ctx = _run(tool)
        assert out.startswith("File creation failed:")
        assert "not found on read-back" in out
        assert tool.calls == 2  # one recreate, never a loop
        assert ctx.created_files == []


def test_normal_create_unchanged_single_call():
    with tempfile.TemporaryDirectory() as d:
        tool = _VanishingTool(d, vanish=0)
        out, ctx = _run(tool)
        assert out.startswith("Created file:")
        assert tool.calls == 1
