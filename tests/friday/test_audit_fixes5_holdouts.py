"""Audit fixes5 holdouts: approve-to-test repair gate, bounded
sandbox runner, FileTool roots wired from profile settings."""
import os

from friday.repair import PatchProposal, RepairPipeline, TestResult
from friday.repair.core import _job_limit_flags, default_test_runner

TB = 'Traceback (most recent call last):\n  File "x.py", line 1\nValueError: boom'


def _tree(tmp_path):
    src = tmp_path / "src"
    (src / "friday").mkdir(parents=True)
    (src / "friday" / "mod.py").write_text("X = 1\n", encoding="utf-8")
    (src / "friday" / "safety_gate.py").write_text(
        "X = 1\n", encoding="utf-8")
    (src / "tests").mkdir()
    (src / "tests" / "test_golden.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8")
    return src


def _pipe(tmp_path, src, **kw):
    kw.setdefault("golden_tests", ["tests/test_golden.py"])
    return RepairPipeline(src, tmp_path / "work", **kw)


def test_consequential_patch_never_executes_before_approval(tmp_path):
    src = _tree(tmp_path)
    ran = []
    pipe = _pipe(tmp_path, src,
                 test_runner=lambda c, t: ran.append(t)
                 or TestResult(3, 0))
    patch = PatchProposal({"friday/safety_gate.py": "X = 2\n"})
    out = pipe.repair(TB, patch)
    assert out.status == "needs_approval"
    assert ran == []  # tests (executing the patch) never ran
    assert (src / "friday" / "safety_gate.py").read_text(
        encoding="utf-8") == "X = 1\n"
    events = [e for e in pipe.audit.entries()
              if e.get("event") == "needs_approval"]
    assert events and events[-1].get("phase") == "test"


def test_approval_consulted_test_then_promote(tmp_path):
    src = _tree(tmp_path)
    phases = []
    pipe = _pipe(
        tmp_path, src,
        test_runner=lambda c, t: TestResult(3, 0),
        approve=lambda info: phases.append(info.get("phase"))
        or True)
    patch = PatchProposal({"friday/safety_gate.py": "X = 2\n"})
    out = pipe.repair(TB, patch)
    assert out.status == "promoted"
    assert phases == ["test", "promote"]
    assert (src / "friday" / "safety_gate.py").read_text(
        encoding="utf-8") == "X = 2\n"


def test_approve_error_fails_closed_without_executing(tmp_path):
    src = _tree(tmp_path)
    ran = []

    def boom(info):
        raise RuntimeError("inbox down")

    pipe = _pipe(tmp_path, src,
                 test_runner=lambda c, t: ran.append(t)
                 or TestResult(3, 0),
                 approve=boom)
    out = pipe.repair(
        TB, PatchProposal({"friday/safety_gate.py": "X = 2\n"}))
    assert out.status == "needs_approval" and ran == []


def test_nonconsequential_patch_needs_no_approval(tmp_path):
    src = _tree(tmp_path)
    pipe = _pipe(tmp_path, src,
                 test_runner=lambda c, t: TestResult(3, 0))
    out = pipe.repair(TB, PatchProposal({"friday/mod.py": "X = 2\n"}))
    assert out.status == "promoted"


def test_job_limit_flags_cover_kill_caps():
    flags = _job_limit_flags()
    assert flags & 0x2000  # kill on close
    assert flags & 0x8     # active process limit
    assert flags & 0x100   # process memory
    assert flags & 0x200   # job memory


def test_runner_scrubs_env_and_bounds_output(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_TEST_SECRET_MARKER", "leak-me")
    (tmp_path / "test_probe.py").write_text(
        "import os\n"
        "def test_env():\n"
        "    assert 'JARVIS_TEST_SECRET_MARKER' not in os.environ\n"
        "    print('x' * 2_000_000)\n", encoding="utf-8")
    result = default_test_runner(tmp_path, ["test_probe.py"],
                                 timeout=120)
    assert result.ok, result.output[-500:]
    assert len(result.output) <= 512 * 1024


def test_executor_file_tool_roots_from_settings(tmp_path):
    from friday.executor import GoalExecutor
    workspace = tmp_path / "ws"
    workspace.mkdir()
    out_dir = tmp_path / "out"
    settings = {"files.output_dir": str(out_dir),
                "files.workspace_roots": str(workspace)}
    ex = GoalExecutor(settings_provider=lambda: settings)
    tool = ex._file_tool_for()
    inside = tool.create_file(str(workspace / "note.txt"), "hi")
    assert inside.is_success, inside.error
    outside = tool.create_file(
        str(tmp_path / "elsewhere.txt"), "hi")
    assert not outside.is_success
    # live settings change applies without rebuilding executor
    settings["files.workspace_roots"] = ""
    tool2 = ex._file_tool_for()
    assert tool2 is not tool
    refused = tool2.create_file(
        str(workspace / "note2.txt"), "hi")
    assert not refused.is_success


def test_executor_terminal_root_counts_as_workspace(tmp_path):
    from friday.executor import GoalExecutor
    root = tmp_path / "term"
    root.mkdir()
    ex = GoalExecutor(settings={
        "files.output_dir": str(tmp_path / "out"),
        "terminal.root": str(root)})
    result = ex._file_tool_for().create_file(
        str(root / "a.txt"), "x")
    assert result.is_success, result.error


def test_files_settings_registered():
    from friday.profile.registry import core_registry
    keys = set(core_registry().keys())
    assert "files.output_dir" in keys
    assert "files.workspace_roots" in keys
