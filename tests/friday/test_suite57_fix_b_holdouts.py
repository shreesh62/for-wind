"""Suite57 fix lane B holdouts (unseen variations).

Three classes: (1) locale text IO -- subprocess text mode
without an explicit encoding, in spellings the prod20 site
did not use; (2) the executable resolver's cwd fence, where
the casefolded comparison key for a mixed-case cwd was also
used as a filesystem path, so the cwd identity scan read as
unprovable and every clean candidate refused; the fence
must still refuse real cwd shadows (hardlink/symlink/case
spellings) while clean tools resolve; (3) planner overhead
measurement -- per-delay overhead carries the harness's
least-contended-batch basis like every other lane, pooled
stats retained, budget unchanged.  Dry-run, voice off.
"""
from __future__ import annotations

import ast
import os
from pathlib import Path

import pytest


def _exe(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\necho real\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def _win(monkeypatch):
    monkeypatch.setattr(os, "name", "nt")


# ------------------------------------------------------- encoding
@pytest.mark.parametrize("source", [
    "subprocess.Popen(cmd, stdout=PIPE, text=True)",
    "subprocess.run(cmd, universal_newlines=True)",
    "subprocess.check_output(cmd, text=flag)",
])
def test_scanner_flags_subprocess_text_without_encoding(source):
    from tests.friday.test_overlay62_encoding_holdouts import (
        _violations_in)
    kinds = [kind for _p, _l, kind
             in _violations_in(ast.parse(source))]
    assert kinds == ["subprocess-text"], source


@pytest.mark.parametrize("source", [
    "subprocess.Popen(cmd, stdout=PIPE, encoding='utf-8',"
    " errors='replace')",
    "subprocess.run(cmd, text=True, encoding='utf-8')",
    "subprocess.check_output(cmd)",  # bytes: no locale decode
])
def test_scanner_clean_subprocess_explicit_encoding(source):
    from tests.friday.test_overlay62_encoding_holdouts import (
        _violations_in)
    assert _violations_in(ast.parse(source)) == [], source


# ------------------------------------------------------- resolver
def test_clean_tool_resolves_from_mixed_case_cwd(
        tmp_path, monkeypatch):
    from friday.bounded_subprocess import resolve_executable
    work = tmp_path / "MyWorkSpace"
    _exe(work / "tool.exe")
    real = tmp_path / "RealBin"
    _exe(real / "tool.exe")
    monkeypatch.chdir(work)
    _win(monkeypatch)
    env = {"PATH": os.pathsep.join(
        [str(tmp_path / "MYWORKSPACE"), str(real)]),
        "PATHEXT": ".EXE;.CMD"}
    assert resolve_executable("tool", env=env) == \
        str(real / "tool.exe")
    # Only cwd spellings on PATH: the shadow never wins.
    env_cwd_only = {"PATH": os.pathsep.join(
        [str(tmp_path / "myworkspace"), str(work)]),
        "PATHEXT": ".EXE;.CMD"}
    assert resolve_executable("tool", env=env_cwd_only) is None


def test_hardlinked_cwd_shadow_still_refused_mixed_case(
        tmp_path, monkeypatch):
    from friday.bounded_subprocess import (
        acceptable_which_hit, resolve_executable)
    work = tmp_path / "WorkDir"
    plant = _exe(work / "planted.exe")
    trusted = tmp_path / "TrustedBin"
    trusted.mkdir()
    try:
        os.link(plant, trusted / "tool.exe")
    except OSError:
        pytest.skip("hardlinks unavailable")
    monkeypatch.chdir(work)
    _win(monkeypatch)
    env = {"PATH": str(trusted), "PATHEXT": ".EXE;.CMD"}
    assert resolve_executable("tool", env=env) is None
    assert acceptable_which_hit(
        str(trusted / "tool.exe"), "tool") is None


def test_which_hit_clean_tool_mixed_case_cwd(
        tmp_path, monkeypatch):
    from friday.bounded_subprocess import acceptable_which_hit
    work = tmp_path / "RepoWork"
    _exe(work / "npm.cmd")
    tools = tmp_path / "ToolBox"
    _exe(tools / "npm.cmd")
    monkeypatch.chdir(work)
    _win(monkeypatch)
    assert acceptable_which_hit(
        str(tools / "NPM.CMD"), "npm") == str(tools / "npm.cmd")
    assert acceptable_which_hit(
        str(work / "NPM.CMD"), "npm") is None


def test_symlinked_cwd_shadow_still_refused_mixed_case(
        tmp_path, monkeypatch):
    from friday.bounded_subprocess import resolve_executable
    work = tmp_path / "ShadowHome"
    plant = _exe(work / "tool.exe")
    trusted = tmp_path / "LinkBin"
    trusted.mkdir()
    try:
        os.symlink(plant, trusted / "tool.exe")
    except OSError:
        pytest.skip("symlinks unavailable")
    monkeypatch.chdir(work)
    _win(monkeypatch)
    env = {"PATH": str(trusted), "PATHEXT": ".EXE;.CMD"}
    assert resolve_executable("tool", env=env) is None


# ------------------------------------------------------- latency
def test_batch_stats_least_contended_basis_pooled_visible():
    from friday.benchmarks.first_action import _batch_stats
    stats = _batch_stats([[4.0] * 8, [400.0] * 8, [500.0] * 8])
    assert stats["batch_p95_ms"] == 4.0
    assert stats["batches"] == 3
    assert stats["p50_ms"] >= 400.0  # pooled tail not hidden
    assert stats["max_ms"] == 500.0


def test_planner_per_delay_overhead_batch_basis():
    from friday.benchmarks.first_action import (
        DECISION_BUDGETS_MS, bench_planner)
    entry = bench_planner(reps=4, batches=3, delays_ms=(0, 20))
    assert entry["invalid_samples"] == 0
    overhead = entry["delay_20ms"]["overhead_excl_delay"]
    assert overhead["batches"] == 3
    assert overhead["n"] == 14
    assert overhead["batch_p95_ms"] < \
        DECISION_BUDGETS_MS["planner_overhead"]
    # The stub delay is really in the total, excluded above.
    assert entry["delay_20ms"]["total"]["p50_ms"] >= 20.0
    assert entry["overhead_verdict"]["ok"], entry["overhead"]


def test_stub_model_records_actual_delay_window():
    import asyncio

    from friday.benchmarks.first_action import _StubModel
    stub = _StubModel(0.02)
    resp = asyncio.run(stub.complete("goal"))
    assert resp.text
    assert stub.called_at is not None
    assert stub.returned_at is not None
    # Actual window covers at least the nominal delay, so
    # excluding it never bills sleep overshoot to overhead.
    assert (stub.returned_at - stub.called_at) >= 0.02
