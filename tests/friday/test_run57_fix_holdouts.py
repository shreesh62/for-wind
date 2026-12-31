"""Run57 fix holdouts (Windows-simulated on Linux).

1. Routines mtime-restored rewrite: NT ChangeTime ticks at
   coarse granularity, so same-tick rewrite compared equal
   when digest was fallback-only. Windows signature now
   always carries the bounded digest.
2. Credential/whitespace dir create: reconstructed landing
   used the resolved allowed root, expanding 8.3/case/
   symlink spellings, so created_files named a different
   spelling than the configured output dir (run57 x4).
"""
from __future__ import annotations

import json
import os
import pathlib
import tempfile

os.environ["FRIDAY_DRY_RUN"] = "1"


def test_windows_signature_same_tick_rewrite_differs(
        tmp_path, monkeypatch):
    import friday.atomic_io as atomic
    path = tmp_path / "state.json"
    path.write_bytes(b'{"goal": "alpha panel"}')
    st = path.stat()
    monkeypatch.setattr(atomic, "_WINDOWS", True)
    # Same ChangeTime tick before and after (run57).
    monkeypatch.setattr(
        atomic, "_windows_change_time_ns",
        lambda p: 133000000000000000 * 100)
    before = atomic.file_signature(path)
    path.write_bytes(b'{"goal": "omega panel"}')
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    after = atomic.file_signature(path)
    assert before != after
    # Unchanged file: signature stable, no false refresh.
    assert atomic.file_signature(path) == after


def test_windows_signature_changetime_unavailable_still_digest(
        tmp_path, monkeypatch):
    import friday.atomic_io as atomic
    path = tmp_path / "state.json"
    path.write_bytes(b"alpha-content-here")
    st = path.stat()
    monkeypatch.setattr(atomic, "_WINDOWS", True)
    monkeypatch.setattr(
        atomic, "_windows_change_time_ns", lambda p: None)
    before = atomic.file_signature(path)
    path.write_bytes(b"omega-content-here")
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert atomic.file_signature(path) != before


def test_routines_rewrite_seen_windows_simulated(
        tmp_path, monkeypatch):
    import friday.atomic_io as atomic
    from friday.human.routines import (
        RoutineStep, RoutineStore)
    monkeypatch.setattr(atomic, "_WINDOWS", True)
    monkeypatch.setattr(
        atomic, "_windows_change_time_ns",
        lambda p: 133000000000000000 * 100)
    store = RoutineStore(tmp_path)
    step = [RoutineStep(action="click", target="ok",
                        text="", expect="done")]
    store.record("open alpha panel", "browser", step)
    path = tmp_path / "routines.json"
    st = path.stat()
    text = path.read_text(encoding="utf-8").replace(
        "open alpha panel", "open omega panel")
    path.write_bytes(text.encode("utf-8"))
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert store.get("open omega panel") is not None
    assert store.get("open alpha panel") is None
    assert sorted(json.loads(
        path.read_text(encoding="utf-8"))) == [
            "open omega panel"]


def _run(tool, target="notes.txt",
         content="hello world content"):
    from friday.executor import (
        ExecutionContext, GoalExecutor)
    from friday.planner.decomposer import TaskStatus
    from friday.planner.operator_planner import OperatorStep
    from friday.tools.registry import ToolCapability
    ex = GoalExecutor(file_tool=tool)
    ctx = ExecutionContext(goal="make a file")
    ctx.generated_content = content
    step = OperatorStep(
        capability=ToolCapability.CREATE_FILE, tool_name="t",
        target=target, description="step",
        status=TaskStatus.PENDING, order=0)
    return ex._execute_step(step, ctx), ctx


def test_masked_dir_symlink_spelling_preserved(tmp_path):
    # Symlink spelling stands in for Windows 8.3/case
    # expansion: resolved root differs from configured
    # output dir, created_files must keep the configured
    # spelling of the verified landing.
    from friday.actions.file_tool import FileTool
    real = tmp_path / "realbase"
    d = real / "tmpv0yb4y2l"
    d.mkdir(parents=True)
    link = tmp_path / "linkbase"
    try:
        os.symlink(real, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        import pytest
        pytest.skip("symlinks unavailable")
    spelled = link / "tmpv0yb4y2l"
    tool = FileTool(output_dir=str(spelled))
    out, ctx = _run(tool)
    assert out.startswith("Created file:"), out
    assert ctx.created_files == [str(spelled / "notes.txt")]
    assert (d / "notes.txt").read_text(
        encoding="utf-8") == "hello world content"


def test_spaced_dir_symlink_spelling_preserved(tmp_path):
    from friday.actions.file_tool import FileTool
    real = tmp_path / "realbase2"
    d = real / "my  exports"
    d.mkdir(parents=True)
    link = tmp_path / "linkbase2"
    try:
        os.symlink(real, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        import pytest
        pytest.skip("symlinks unavailable")
    spelled = link / "my  exports"
    tool = FileTool(output_dir=str(spelled))
    out, ctx = _run(tool, target="report.md",
                    content="quarterly summary")
    assert out.startswith("Created file:"), out
    assert ctx.created_files == [str(spelled / "report.md")]
