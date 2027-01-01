"""Run62 fix holdouts (Windows-simulated on any host).

Run62 (proof65) failed exactly one test the Linux VM did
not: generated content feeds a file, then the file is read
back through FileTool by the path in ``created_files``.
On the Windows runner the temp root is spelled through
the 8.3 alias of the profile (``RUNNER~1`` under TEMP),
and the executor keeps the configured root spelling in
``created_files`` (run61).  FileTool refused *any* 8.3
component in a raw path, including that root-prefix
spelling, so JARVIS could create a file it then could
not read, edit, append to or recycle through its own
file tool.  A literal short-name directory stands in for
the Windows alias here: create succeeds (relative name),
the created spelling carries the short component, and
read-back must succeed -- while a short component
*inside* the root (aliasing an object the secret checks
cannot see) stays refused, and confinement/secret
checks on the resolved candidate are unchanged.

Unseen shapes: different profile/root spellings, deep
subdirs, root whose own final component is short,
allowed-roots (not output-dir) spelling, forward-slash
spelling, append/revise/recycle by the created path,
planted secret names under a short ancestor, and
inside-root aliases in relative, absolute and
dot-dot spellings.
"""
from __future__ import annotations

import os
from unittest.mock import MagicMock

import pytest

os.environ["FRIDAY_DRY_RUN"] = "1"


def _short_root(tmp_path, *parts):
    root = tmp_path.joinpath(*parts)
    root.mkdir(parents=True)
    return root


def _executor_plan(ft, content, filename):
    from friday.executor import GoalExecutor
    from friday.planner.operator_planner import (
        OperatorPlan, OperatorStep)
    from friday.tools.registry import ToolCapability
    router = MagicMock()

    async def fake_complete(prompt, **kwargs):
        from friday.models.router import ModelResponse
        return ModelResponse(
            text=content, model_used="m", provider="p")
    router.complete = fake_complete
    executor = GoalExecutor(model_router=router, file_tool=ft)
    plan = OperatorPlan(goal_text="test goal")
    for i, (cap, target, desc) in enumerate([
            (ToolCapability.GENERATE_TEXT, "draft", "Draft"),
            (ToolCapability.CREATE_FILE, filename, "Save")]):
        plan.steps.append(OperatorStep(
            capability=cap, tool_name="x", target=target,
            description=desc, order=i))
    return executor.execute_plan(plan, "Draft and save it")


@pytest.mark.parametrize("parts,filename,content", [
    (("SHREES~1", "AppData", "Local", "Temp", "tmpzz9"),
     "summary.md", "holdout body alpha 731"),
    (("PROFIL~2", "scratch"), "notes.txt",
     "second unseen body"),
    (("EXPORT~1",), "report.txt", "root itself is short"),
])
def test_generated_file_readable_by_created_spelling(
        tmp_path, parts, filename, content):
    from friday.actions.file_tool import FileTool
    root = _short_root(tmp_path, *parts)
    ft = FileTool(output_dir=str(root))
    result = _executor_plan(ft, content, filename)
    assert result.success is True, result.step_log
    assert len(result.created_files) == 1, result.step_log
    created = result.created_files[0]
    # The configured (short) spelling is kept, and the
    # file tool can read its own created file by it.
    assert parts[0] in created.replace("\\", "/").split("/")
    read = ft.read_file(created)
    assert read.is_success is True, read.error
    assert content in read.message


def test_created_path_append_revise_recycle(tmp_path):
    from friday.actions.file_tool import FileTool
    root = _short_root(
        tmp_path, "RUNNER~1", "Temp", "tmpq7", "exports")
    ft = FileTool(output_dir=str(root))
    made = ft.create_file("deep/inner/ledger.txt", "first")
    assert made.is_success is True, made.error
    created = str(root / "deep" / "inner" / "ledger.txt")
    assert ft.read_file(created).message == "first"
    # Forward-slash spelling of the same created path.
    slashed = created.replace("\\", "/")
    assert ft.read_file(slashed).is_success is True
    appended = ft.append_file(created, " second")
    assert appended.is_success is True, appended.error
    assert "second" in ft.read_file(created).message
    revised = ft.write_file(created, "revised body")
    assert revised.is_success is True, revised.error
    assert ft.read_file(created).message == "revised body"
    recycled = ft.delete_file(created, approved=True)
    assert recycled.is_success is True, recycled.error
    assert not os.path.exists(created)


def test_allowed_root_short_spelling_readable(tmp_path):
    from friday.actions.file_tool import FileTool
    plain = _short_root(tmp_path, "plain-output")
    shared = _short_root(
        tmp_path, "DOCUME~1", "shared", "team")
    planted = shared / "brief.txt"
    planted.write_text("shared brief body", encoding="utf-8")
    ft = FileTool(output_dir=str(plain),
                  allowed_roots=[str(shared)])
    read = ft.read_file(str(planted))
    assert read.is_success is True, read.error
    assert read.message == "shared brief body"


@pytest.mark.parametrize("name", [
    "PASSWO~1.txt",
    "CREDEN~1.json",
    "DOCUME~1/notes.txt",
    "sub/SECRET~1.md",
    "sub/../PASSWO~1.txt",
])
def test_inside_root_short_alias_still_refused(
        tmp_path, name):
    from friday.actions.file_tool import FileTool
    root = _short_root(
        tmp_path, "RUNNER~1", "Temp", "tmpalias")
    ft = FileTool(output_dir=str(root))
    out = ft.create_file(name, "x")
    assert out.is_success is False, name
    assert "8.3" in (out.error or ""), out.error


def test_absolute_inside_root_short_alias_refused(tmp_path):
    from friday.actions.file_tool import FileTool
    root = _short_root(
        tmp_path, "RUNNER~1", "Temp", "tmpabs")
    # Planted literal short-name file inside the root:
    # naming it by its alias spelling stays refused even
    # though the short ancestor spelling is allowed.
    planted = root / "CREDEN~1.json"
    planted.write_text("planted", encoding="utf-8")
    ft = FileTool(output_dir=str(root))
    read = ft.read_file(str(planted))
    assert read.is_success is False
    assert "8.3" in (read.error or ""), read.error
    made = ft.create_file(
        str(root / "DOCUME~1" / "notes.txt"), "x")
    assert made.is_success is False
    assert "8.3" in (made.error or ""), made.error


def test_short_ancestor_does_not_widen_confinement(tmp_path):
    from friday.actions.file_tool import FileTool
    root = _short_root(
        tmp_path, "RUNNER~1", "Temp", "tmpinside")
    outside = tmp_path / "RUNNER~1" / "elsewhere.txt"
    outside.write_text("outside body", encoding="utf-8")
    ft = FileTool(output_dir=str(root))
    read = ft.read_file(str(outside))
    assert read.is_success is False
    assert "outside" in (read.error or ""), read.error


def test_short_ancestor_secret_names_still_refused(tmp_path):
    from friday.actions.file_tool import FileTool
    root = _short_root(
        tmp_path, "RUNNER~1", "Temp", "tmpsecret")
    (root / "credentials.txt").write_text(
        "planted", encoding="utf-8")
    sub = root / "credentials"
    sub.mkdir()
    (sub / "notes.txt").write_text(
        "planted", encoding="utf-8")
    ft = FileTool(output_dir=str(root))
    for target in (root / "credentials.txt",
                   sub / "notes.txt"):
        read = ft.read_file(str(target))
        assert read.is_success is False, target
        assert "secret" in (read.error or ""), read.error
