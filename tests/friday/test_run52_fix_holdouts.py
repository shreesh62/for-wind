"""Run52 fix holdouts (unseen variations).

Windows run52 at fc7d0f02: 11 failed, 4 already fixed by
suite45. Remaining classes, fixed generally:

1. Operator file goal met 1/2 on loaded Windows: a
   transient sharing-violation from the writer (AV/indexer
   holding the just-claimed file) failed the create with
   no retry. Bounded transient-only retry + read-back poll.
2. Plain directory (DIRECTORY|ARCHIVE, no reparse bit)
   refused as junction: isjunction read only the tag
   field. One lstat decides; reparse bit is the gate,
   link-like/unknown tags refuse, known non-redirecting
   tags (cloud placeholder, dedup/WOF) work.
3-5. Short-dir which/resolver/installer returned None on
   real Windows: expansion of a drive root lost the root
   ("C:" names the drive cwd), so the listing walk hid
   every real file. Root/drive must survive expansion;
   raw spelling is a fallback search/walk; leaf respell
   from the parent listing when the whole walk fails.
6. Repeated "docker login -p " redaction 2.65s > 2.0 on
   loaded Windows: overlapping 64-token windows re-judged
   every flag/value. Per-call seen/value caches, deduped
   spans, contains-secret early limit. Budget unchanged.
7. Repair proposal CRLF vs LF: original newline style
   is preserved (dominant style generally); the exact
   test helper now writes stated bytes on every host.

PC untouched, voice off, T21 gated. No network, no keys.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import time
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load(rel, name):
    spec = importlib.util.spec_from_file_location(
        name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _exe(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\necho real\n",
                    encoding="utf-8", newline="")
    path.chmod(0o755)
    return path


# ---- 3-5: expansion root preservation + raw fallback ----

def test_expansion_losing_root_rejected(monkeypatch):
    from friday import bounded_subprocess as bs
    monkeypatch.setattr(os, "name", "nt")
    for bogus in ("C:", "C:Users", "Users\\runneradmin",
                  "D:\\Users\\runneradmin", ""):
        monkeypatch.setattr(
            bs, "_long_path_name", lambda p, b=bogus: b)
        assert bs._expanded_path("C:\\") == "C:\\", bogus
        assert bs._expanded_path(
            "C:\\Users\\RUNNER~1") == \
            "C:\\Users\\RUNNER~1", bogus
    monkeypatch.setattr(
        bs, "_long_path_name",
        lambda p: "C:\\Users\\runneradmin")
    assert bs._expanded_path("C:\\Users\\RUNNER~1") == \
        "C:\\Users\\runneradmin"


def test_installer_expansion_losing_root_rejected(
        monkeypatch):
    bi = _load("scripts/build_installer.py", "bi_run52")
    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.setattr(bi, "_long_path_name",
                        lambda p: "C:")
    assert bi._expanded_path("C:\\") == "C:\\"
    assert bi._expanded_path("C:\\Tools\\RUNNER~1") == \
        "C:\\Tools\\RUNNER~1"


def test_resolver_raw_entry_fallback_when_expansion_bogus(
        tmp_path, monkeypatch):
    from friday import bounded_subprocess as bs
    tools = tmp_path / "Tools"
    _exe(tools / "npm.cmd")
    _exe(tools / "python.exe")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(os, "name", "nt")
    # Seam expands every entry to a directory that does
    # not exist: the raw entry still names the real one.
    monkeypatch.setattr(
        bs, "_long_path_name",
        lambda p: str(tmp_path / "no-such-dir-xyz")
        if p.rstrip("/\\").endswith("Tools") else None)
    env = {"PATH": str(tools),
           "PATHEXT": ".COM;.EXE;.BAT;.CMD"}
    assert bs.resolve_executable("npm", env=env) == \
        str(tools / "npm.cmd")
    assert bs.resolve_executable("PYTHON", env=env) == \
        str(tools / "python.exe")
    assert bs.resolve_executable("missing", env=env) is None


def test_which_hit_leaf_respell_when_walk_fails(
        tmp_path, monkeypatch):
    from friday import bounded_subprocess as bs
    tools = tmp_path / "Tools"
    _exe(tools / "npm.cmd")
    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.setattr(bs, "_long_path_name",
                        lambda p: None)
    monkeypatch.setattr(bs, "_casefold_path",
                        lambda p, _c=None: None)
    monkeypatch.setattr(os, "getcwd", lambda: str(tmp_path))
    assert bs.acceptable_which_hit(
        str(tools / "NPM.CMD"), "npm") == \
        str(tools / "npm.cmd")
    assert bs.acceptable_which_hit(
        str(tools / "missing.exe"), "missing") is None


def test_installer_walk_raw_fallback(tmp_path, monkeypatch):
    bi = _load("scripts/build_installer.py", "bi_run52_walk")
    tools = tmp_path / "Tools"
    _exe(tools / "npm.cmd")
    monkeypatch.setattr(os, "name", "nt")
    # Expansion of the root is unlistable; raw walk works.
    monkeypatch.setattr(
        bi, "_long_path_name",
        lambda p: "/no-such-root-xyz"
        if p in ("/", "\\") else None)
    assert bi._ondisk_case_path(
        str(tools / "NPM.CMD")) == str(tools / "npm.cmd")


# ---- 2: reparse tag classes ----

def _fake_attrs(monkeypatch, target, attrs, tag):
    real_lstat = os.lstat
    wanted = {str(target)}

    def fake(path, *args, **kwargs):
        result = real_lstat(path, *args, **kwargs)
        if str(path) not in wanted:
            return result
        return SimpleNamespace(
            st_mode=result.st_mode, st_ino=result.st_ino,
            st_dev=result.st_dev, st_nlink=result.st_nlink,
            st_uid=result.st_uid, st_gid=result.st_gid,
            st_size=result.st_size, st_atime=result.st_atime,
            st_mtime=result.st_mtime, st_ctime=result.st_ctime,
            st_file_attributes=attrs, st_reparse_tag=tag)

    monkeypatch.setattr(os, "lstat", fake)


@pytest.mark.parametrize("attrs,tag,refused", [
    (0x10 | 0x20, 0xA0000003, False),   # plain dir, stale tag
    (0x10, 0, False),                    # plain directory
    (0x10 | 0x400, 0x9000001A, False),   # OneDrive placeholder
    (0x10 | 0x400, 0x9000301A, False),   # cloud variant
    (0x20 | 0x400, 0x80000013, False),   # dedup file
    (0x20 | 0x400, 0x80000017, False),   # WOF file
    (0x10 | 0x400, 0xA0000003, True),    # junction
    (0x20 | 0x400, 0xA000000C, True),    # symlink
    (0x10 | 0x400, 0xA000001D, True),    # WSL symlink
    (0x10 | 0x400, 0xDEADBEEF, True),    # unknown tag
    (0x10 | 0x400, 0, True),             # reparse, no tag
])
def test_first_run_reparse_tag_classes(
        tmp_path, monkeypatch, attrs, tag, refused):
    fr = _load("packaging/first_run.py", "fr_run52")
    plain = tmp_path / "plain"
    plain.mkdir()
    _fake_attrs(monkeypatch, plain, attrs, tag)
    monkeypatch.setattr(fr, "ROOT", plain)
    if refused:
        with pytest.raises(OSError):
            fr.ensure_env()
        assert list(plain.iterdir()) == []
    else:
        assert fr.ensure_env().is_file()


# ---- 7: repair newline preservation ----

def _propose(tmp_path, name, content_bytes, diff):
    (tmp_path / name).write_bytes(content_bytes)
    from friday.repair.model_lane import propose_model_patch
    return propose_model_patch(
        f"AssertionError in {name}: guard missing",
        source_root=tmp_path,
        model_complete=lambda messages: SimpleNamespace(
            ok=True, provider="nvidia", model="m",
            text=json.dumps(
                {"rationale": "add guard", "diff": diff})),
        target_paths=[name])


_DIFF = ("--- a/top.py\n+++ b/top.py\n"
         "@@ -1,1 +1,2 @@\n"
         " VALUE = 1\n"
         "+EXTRA = 3")


@pytest.mark.parametrize("original,expected", [
    (b"VALUE = 1\nOTHER = 2\n",
     "VALUE = 1\nEXTRA = 3\nOTHER = 2\n"),
    (b"VALUE = 1\r\nOTHER = 2\r\n",
     "VALUE = 1\r\nEXTRA = 3\r\nOTHER = 2\r\n"),
    (b"VALUE = 1\rOTHER = 2\r",
     "VALUE = 1\rEXTRA = 3\rOTHER = 2\r"),
    # Dominant LF with one stray CRLF stays LF.
    (b"VALUE = 1\nOTHER = 2\r\nTHIRD = 3\n",
     "VALUE = 1\nEXTRA = 3\nOTHER = 2\nTHIRD = 3\n"),
    # Dominant CRLF with one stray LF stays CRLF.
    (b"VALUE = 1\r\nOTHER = 2\nTHIRD = 3\r\n",
     "VALUE = 1\r\nEXTRA = 3\r\nOTHER = 2\r\n"
     "THIRD = 3\r\n"),
])
def test_repair_preserves_dominant_newline(
        tmp_path, original, expected):
    out = _propose(tmp_path, "top.py", original, _DIFF)
    assert out.status == "proposed", out.detail
    assert out.proposal.files["top.py"] == expected


# ---- 6: repeated CLI credential redaction ----

def test_repeated_docker_login_redaction_fast_and_exact():
    from friday.secrets_text import contains_secret, redact
    text = "docker login -p " * 2500
    started = time.perf_counter()
    assert contains_secret(text)
    out = redact(text)
    assert time.perf_counter() - started < 2.0
    assert out.count("[redacted]") >= 2499
    # Distinct values in overlapping windows all masked.
    text = "".join(
        f"docker login -p secret{i}value "
        for i in range(50))
    out = redact(text)
    assert "secret" not in out.replace("[redacted]", "")
    assert contains_secret(text)
    # Prompt form states no value.
    assert "docker login -p" in redact("docker login -p")


# ---- 1: operator file goal transient writer failure ----

def test_operator_file_goal_survives_transient_lock(
        tmp_path):
    from friday.actions.file_tool import FileTool
    from friday.actions.result import ActionResult
    from friday.executor import GoalExecutor
    from friday.operator import Operator

    real = FileTool(output_dir=str(tmp_path))
    calls = {"n": 0}

    class FlakyTool:
        def create_file(self, filename, content="",
                        approved=False):
            calls["n"] += 1
            if calls["n"] <= 2:
                return ActionResult.failed(
                    action="create_file",
                    error=("[WinError 32] The process "
                           "cannot access the file because "
                           "it is being used by another "
                           "process (sharing violation)"),
                    target=filename,
                    error_category="file_error")
            return real.create_file(
                filename, content, approved=approved)

        def __getattr__(self, name):
            return getattr(real, name)

    def make_router():
        from unittest.mock import MagicMock
        router = MagicMock()

        async def fake_complete(prompt, **kwargs):
            from friday.models.router import ModelResponse
            sys_prompt = kwargs.get("system_prompt", "")
            if "requirements-reasoning" in sys_prompt:
                return ModelResponse(
                    text='["Content must be produced", '
                         '"Content must be saved to a file"]',
                    model_used="m", provider="p")
            if "task decomposition" in sys_prompt:
                return ModelResponse(
                    text='[{"capability": "GENERATE_TEXT", '
                         '"target": "content", '
                         '"description": "Generate"}, '
                         '{"capability": "CREATE_FILE", '
                         '"target": "out.txt", '
                         '"description": "Save"}]',
                    model_used="m", provider="p")
            return ModelResponse(
                text="A full report about the topic.",
                model_used="m", provider="p")

        router.complete = fake_complete
        return router

    router = make_router()
    operator = Operator(model_router=router,
                        max_iterations=2)
    operator._executor = GoalExecutor(
        model_router=router, browser_controller=None,
        file_tool=FlakyTool())
    outcome = operator.run(
        "Write a summary and save it to a file")
    assert outcome.requirements_total == 2
    assert outcome.requirements_met == 2, outcome.trace
    assert outcome.completed is True
    assert len(outcome.created_files) == 1
    assert outcome.created_files[0].endswith("out.txt")
    assert calls["n"] >= 3


def test_operator_file_goal_no_retry_on_refusal(tmp_path):
    # A confinement/needs-approval refusal is not transient:
    # exactly one writer call, honest unmet requirement.
    from friday.actions.result import ActionResult
    from friday.executor import (
        ExecutionContext, GoalExecutor)
    from friday.tools.registry import ToolCapability

    calls = {"n": 0}

    class RefusingTool:
        def create_file(self, filename, content="",
                        approved=False):
            calls["n"] += 1
            return ActionResult.failed(
                action="create_file",
                error="path outside the allowed JARVIS roots",
                target=filename,
                error_category="file_error")

    executor = GoalExecutor(
        model_router=None, browser_controller=None,
        file_tool=RefusingTool())
    ctx = ExecutionContext(goal="save")
    ctx.generated_content = "content here"
    result = executor._dispatch_create_file(
        "out.txt", ToolCapability.CREATE_FILE, ctx)
    assert "failed" in result.lower()
    assert calls["n"] == 1
    assert ctx.created_files == []
