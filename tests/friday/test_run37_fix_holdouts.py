"""Run37 exact-6 regressions, unseen variants.

Windows run37 (candidate c920d775) failed: Marathi
"<field> madhe <value> liha" fills declined by the
locative-write guard (a form field is not an app surface
to open), a repair fixture whose text-mode write became
CRLF on Windows, and a normal create-file read-back
reporting the just-created file missing. Production
semantics: field-bound fills act, app locatives still
never type wherever focus is, repair preserves the
file's own line endings, and a home-redacted evidence
path resolves against the real profile roots even when
$HOME names a different root.
"""
from __future__ import annotations

import json
import os
import pathlib

os.environ["FRIDAY_DRY_RUN"] = "1"

import pytest

from friday.actions.file_tool import FileTool
from friday.brain.planner import GoalPlanner
from friday.executor import ExecutionContext, GoalExecutor
from friday.planner.decomposer import TaskStatus
from friday.planner.operator_planner import OperatorStep
from friday.repair.model_lane import propose_model_patch
from friday.tools.registry import ToolCapability


def _plan(text):
    return GoalPlanner().heuristic_plan(text)


@pytest.mark.parametrize("text,field,value", [
    ("pincode madhe 411001 liha", "pincode", "411001"),
    ("district madhe Satara liha", "district", "Satara"),
    ("taluka madhe Karad liha", "taluka", "Karad"),
])
def test_unseen_marathi_field_fill_acts(text, field, value):
    plan = _plan(text)
    assert plan.steps, (text, plan.rationale)
    assert [s.text for s in plan.steps
            if s.action == "type"] == [value]
    assert plan.steps[-1].target == field
    assert plan.steps[-1].expect == \
        f"form:field:{field}={value}"


def test_unseen_two_marathi_fills_act():
    plan = _plan(
        "district madhe Satara liha ani "
        "taluka madhe Karad liha")
    assert plan.steps, plan.rationale
    typed = [(s.target, s.text) for s in plan.steps
             if s.action == "type"]
    assert typed == [("district", "Satara"),
                     ("taluka", "Karad")]


@pytest.mark.parametrize("text", [
    "notepad madhe hello liha",
    "chrome madhe hello liha",
])
def test_app_locative_still_never_types_where_focus_is(text):
    plan = _plan(text)
    if not plan.steps:
        return  # honest decline to the model lane
    # Either the surface is opened, or every type step is
    # bound to an exact field identity the executor must
    # resolve on screen. An unbound type step would land
    # wherever focus happens to be.
    opened = [s for s in plan.steps if s.action in
              ("open", "write_file", "close_reopen_file")]
    unbound = [s for s in plan.steps
               if s.action == "type" and not str(
                   getattr(s, "expect", "") or "")
               .startswith("form:field:")]
    assert opened or not unbound, (text, plan.steps)


def test_repair_preserves_crlf_line_endings(tmp_path):
    (tmp_path / "calc.py").write_bytes(
        b"def total(items):\r\n"
        b"    return sum(items[1:])\r\n")

    def model_complete(messages):
        return {"text": json.dumps({
            "rationale": "include first element",
            "diff": "--- a/calc.py\n+++ b/calc.py\n"
                    "@@ -1,2 +1,2 @@\n"
                    " def total(items):\n"
                    "-    return sum(items[1:])\n"
                    "+    return sum(items)\n"}),
            "provider": "nvidia", "model": "m"}

    out = propose_model_patch(
        "AssertionError: total([1,2,3]) == 5 in calc.py",
        source_root=tmp_path, model_complete=model_complete,
        target_paths=["calc.py"])
    assert out.status == "proposed", out.detail
    assert out.proposal.files["calc.py"] == \
        "def total(items):\r\n    return sum(items)\r\n"


class _RedactedEvidenceTool(FileTool):
    """Real writer whose evidence path is home-redacted
    to ~/sub/<name>, as ActionEvidence cleaning does for
    a file under the user profile on Windows."""

    def create_file(self, filename, content="",
                    approved=False):
        result = super().create_file(
            filename, content, approved)
        if result.is_success:
            result.evidence.raw["path"] = \
                "~/sub/" + pathlib.Path(filename).name
            result.target = result.evidence.raw["path"]
        return result


def test_create_readback_when_home_env_names_other_root(
        tmp_path, monkeypatch):
    # $HOME points at a root that does not contain the
    # file (Git-Bash-style HOME on Windows); the real
    # profile root is USERPROFILE. The created file must
    # still verify, not report missing on read-back.
    monkeypatch.setenv("HOME", str(tmp_path / "elsewhere"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("HOMEDRIVE", raising=False)
    monkeypatch.delenv("HOMEPATH", raising=False)
    tool = _RedactedEvidenceTool(
        output_dir=str(tmp_path / "sub"))
    ex = GoalExecutor(file_tool=tool)
    ctx = ExecutionContext(goal="make a file")
    ctx.generated_content = "hello world content"
    step = OperatorStep(
        capability=ToolCapability.CREATE_FILE, tool_name="t",
        target="notes.txt", description="step",
        status=TaskStatus.PENDING, order=0)
    out = ex._execute_step(step, ctx)
    assert out.startswith("Created file:"), out
    assert pathlib.Path(ctx.created_files[0]).read_text(
        encoding="utf-8") == "hello world content"
