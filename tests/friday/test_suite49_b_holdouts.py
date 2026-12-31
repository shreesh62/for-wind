"""Suite49 lane B holdouts.

1. Created-file read-back: evidence paths pass diagnostic
   cleaning, so a credential-shaped directory name (a random
   temp/cache suffix is enough) is masked to "[redacted]"
   and whitespace runs collapse. The executor treated that
   lossy spelling as the real landing, so a verified create
   read back as vanished (suite49: both file failures were
   this, not load -- the file was on disk the whole time).
   The landing is rebuilt from the requested name under the
   tool's confined output root, adopted only on a
   writer-verified size match; masking is unchanged.
2. Repeated flagless command words / PEM headers stay
   linear with masking semantics intact, on shapes other
   than the suite49 ones.
3. explicit_failure's success-contract values keep their
   exact verdicts (including past audit depth) after the
   hot-path fast path.
"""
from __future__ import annotations

import os
import pathlib
import tempfile
import time

os.environ["FRIDAY_DRY_RUN"] = "1"

from friday.actions.file_tool import FileTool
from friday.executor import ExecutionContext, GoalExecutor
from friday.planner.decomposer import TaskStatus
from friday.planner.operator_planner import OperatorStep
from friday.tools.registry import ToolCapability


class _CountingTool(FileTool):
    """Real writer; optionally deletes its own output after
    the first ``vanish`` creations (AV/sync cleaner shape).
    Deletion goes through the known output root, not the
    possibly lossy evidence spelling."""

    def __init__(self, output_dir, vanish=0):
        super().__init__(output_dir=output_dir)
        self._vanish = vanish
        self.calls = 0
        self._out = pathlib.Path(output_dir)

    def create_file(self, filename, content="", approved=False):
        self.calls += 1
        result = super().create_file(filename, content, approved)
        if self.calls <= self._vanish and result.is_success:
            target = self._out / pathlib.Path(filename).name
            target.unlink()
        return result


def _run(tool, target="notes.txt", content="hello world content"):
    ex = GoalExecutor(file_tool=tool)
    ctx = ExecutionContext(goal="make a file")
    ctx.generated_content = content
    step = OperatorStep(
        capability=ToolCapability.CREATE_FILE, tool_name="t",
        target=target, description="step",
        status=TaskStatus.PENDING, order=0)
    return ex._execute_step(step, ctx), ctx


def test_credential_shaped_dir_create_verified_single_call():
    # Unseen random-suffix spellings whose evidence path
    # diagnostic cleaning masks; the create must verify
    # against the real landing, in one call, and
    # created_files must name the real file.
    for name in ("tmpv0yb4y2l", "tmpd05mqatb", "tmpk02ke6j7"):
        with tempfile.TemporaryDirectory() as base:
            d = pathlib.Path(base) / name
            d.mkdir()
            tool = _CountingTool(str(d))
            out, ctx = _run(tool)
            assert out.startswith("Created file:"), (name, out)
            assert tool.calls == 1, name
            assert ctx.created_files == [str(d / "notes.txt")]
            assert (d / "notes.txt").read_text(
                encoding="utf-8") == "hello world content"


def test_whitespace_mangled_dir_create_verified():
    # Diagnostic cleaning collapses whitespace runs, so a
    # double-space directory name also round-trips lossily.
    with tempfile.TemporaryDirectory() as base:
        d = pathlib.Path(base) / "my  exports"
        d.mkdir()
        tool = _CountingTool(str(d))
        out, ctx = _run(tool, target="report.md",
                        content="quarterly summary")
        assert out.startswith("Created file:"), out
        assert tool.calls == 1
        assert ctx.created_files == [str(d / "report.md")]


def test_credential_shaped_subdir_target_verified():
    with tempfile.TemporaryDirectory() as base:
        tool = _CountingTool(base)
        out, ctx = _run(tool, target="tmpb0fntich/notes.txt")
        assert out.startswith("Created file:"), out
        assert tool.calls == 1
        landed = pathlib.Path(base) / "tmpb0fntich" / "notes.txt"
        assert ctx.created_files == [str(landed)]
        assert landed.read_text(
            encoding="utf-8") == "hello world content"


def test_vanish_inside_credential_shaped_dir_recreated():
    # A real vanish inside such a directory still gets the
    # one bounded recreate, and the recreated landing is
    # verified at its real path.
    with tempfile.TemporaryDirectory() as base:
        d = pathlib.Path(base) / "tmpm0iimqib"
        d.mkdir()
        tool = _CountingTool(str(d), vanish=1)
        out, ctx = _run(tool)
        assert out.startswith("Created file:"), out
        assert tool.calls == 2
        assert ctx.created_files == [str(d / "notes.txt")]
        assert (d / "notes.txt").read_text(
            encoding="utf-8") == "hello world content"


def test_vanish_twice_credential_shaped_dir_honest_failure():
    with tempfile.TemporaryDirectory() as base:
        d = pathlib.Path(base) / "tmpv0ttibtl"
        d.mkdir()
        tool = _CountingTool(str(d), vanish=99)
        out, ctx = _run(tool)
        assert out.startswith("File creation failed:")
        assert "not found on read-back" in out
        assert tool.calls == 2  # one recreate, never a loop
        assert ctx.created_files == []


def test_repeated_flagless_commands_linear_and_masking_intact():
    from friday.secrets_text import contains_secret, redact
    contains_secret("zip -P hunter2fake a.zip")  # warm lanes
    redact("zip -P hunter2fake a.zip")
    for text in ("unzip " * 8000, "rar " * 8000,
                 "helm " * 8000, "keytool " * 6000):
        started = time.perf_counter()
        assert not contains_secret(text)
        assert redact(text) == text
        assert time.perf_counter() - started < 2.0, text[:12]
    # The flag form still masks, repeated or not, and
    # flagless repeats before it do not shield it: an
    # earlier command window ending exactly at the flag
    # (value outside its 64 tokens) must not mark the
    # flag judged for the window that contains the value.
    for n in (63, 100, 2000):
        mixed = "zip " * n + "zip -P hunter2fake bundle.zip"
        assert contains_secret(mixed), n
        assert "hunter2fake" not in redact(mixed), n
    mixed = "unzip " * 100 + "unzip -P hunter2fake bundle.zip"
    assert "hunter2fake" not in redact(mixed)
    mixed = "rar " * 100 + "rar -phunter2fake bundle.rar"
    assert "hunter2fake" not in redact(mixed)
    repeated = "docker login -p hunter2fake " * 400
    assert "hunter2fake" not in redact(repeated)


def test_repeated_pem_certificate_headers_linear():
    from friday.secrets_text import contains_secret, redact
    redact("-----BEGIN CERTIFICATE----- abc -----END CERTIFICATE-----")
    s = "-----BEGIN CERTIFICATE----- " * 1103
    started = time.perf_counter()
    redact(s + "z")
    assert time.perf_counter() - started < 2.0
    # A certificate is public material; a private key
    # block after the repeated headers still masks whole.
    block = ("-----BEGIN PRIVATE KEY----- abc123 "
             "-----END PRIVATE KEY-----")
    assert "abc123" not in redact(s + block)
    assert contains_secret(block)


def test_explicit_failure_contract_values_exact():
    from friday.verdict import explicit_failure
    assert explicit_failure(None) is False
    assert explicit_failure(True) is False
    assert explicit_failure(False) is True
    # Past audit depth the unknown verdict still fails
    # closed, fast path or not; a bare False always fails.
    assert explicit_failure(None, 5) is True
    assert explicit_failure(True, 5) is True
    assert explicit_failure(False, 5) is True
    assert explicit_failure(None, strict_success=True) is False
    assert explicit_failure({"ok": True}) is False
    assert explicit_failure({"ok": False}) is True
    assert explicit_failure(0) is True
    assert explicit_failure(1) is False


def test_motor_first_action_house_plan():
    from friday.motor.drawing import drawing_plan
    from friday.motor.executor import (
        MotorExecutor, RecordingBackend)
    from friday.overlay.geometry import Rect
    backend = RecordingBackend()
    executor = MotorExecutor(
        backend, canvas_rect=Rect(0, 0, 1200, 900),
        sleeper=lambda s: None)
    result = executor.execute(drawing_plan("house"))
    assert result.ok, result.error
    assert not backend.buttons_held
    assert result.first_action_ms is not None
    assert result.first_action_ms < 50
