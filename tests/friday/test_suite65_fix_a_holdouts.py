"""Suite65 fix-A holdouts (unseen variants).

Five suite65 failures, each a recent repair over-firing
on a legitimate shape:
1. prod28-c unsubmitted-search gate declined the
   prod11-c type-query -> write-label research plan;
   now submit+read are inserted, while a
   search-then-read shape the repair does not cover
   still declines and an explicit do-not-submit
   instruction is honoured.
2. prod28-a memory wrong-type recovery moved a
   symlinked corrupt store aside; corrupt linked
   state now stands unmovable, a readable foreign
   linked store is still recovered.
3. prod28-a truncated-prefix salvage treated
   "{not json" (zero entries salvaged) as truncated,
   copy+healing over the live file and bypassing the
   quarantine-move refusal; zero-salvage is corrupt
   whole and fail-closed, real truncated prefixes
   still salvage.
4. prod28-d draft-saved verifier wall overturned a
   Save-draft step's own verified end state to task
   error; naming the state as the expect passes,
   other failure wording still fails.
5. run71 installer gates (exists:README.md,
   installer-nsi:declared-files) are genuine checks,
   counted once.
Offline/mocked only, no PC, voice off.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]


# ---- (1) unsubmitted search repair vs gate -------------

def _plan(goal, raw_text):
    from friday.brain.planner import GoalPlanner

    class _Stub:
        async def complete(self, prompt, *, privacy,
                           capability, system_prompt=None):
            return SimpleNamespace(text=raw_text)

    return asyncio.run(
        GoalPlanner(privacy_router=_Stub()).plan(goal))


def _steps_json(steps):
    return json.dumps({"rationale": "plan", "steps": steps})


def test_type_then_write_research_repaired_unseen():
    goal = ("firefox ughad, pavsalyat bhintivaril olepana "
            "kami karayche upay shodha ani summary "
            "olepana-tips.md madhe jatan kara")
    steps = [
        {"action": "type", "target": "search box",
         "text": "bhintivaril olepana kami upay",
         "expect": "query typed"},
        {"action": "write_file", "target": "olepana-tips.md",
         "text": "olepana tips", "expect": "file saved"},
    ]
    plan = _plan(goal, _steps_json(steps))
    assert plan.source == "model", plan.rationale
    assert [s.action for s in plan.steps] == [
        "type", "key", "read", "write_file"]


def test_search_then_read_unsubmitted_still_declines():
    goal = ("open edge, find three ways to keep cut pear "
            "from browning longer and save a summary to "
            "pear-brown.md")
    steps = [
        {"action": "open", "target": "edge", "text": "",
         "expect": "edge open"},
        {"action": "type", "target": "search box",
         "text": "keep cut pear from browning longer",
         "expect": "query typed"},
        {"action": "screenshot", "target": "screen",
         "text": "", "expect": "shot taken"},
        {"action": "read", "target": "results",
         "text": "", "expect": "tips visible"},
        {"action": "write_file", "target": "pear-brown.md",
         "text": "pear brown", "expect": "file saved"},
    ]
    plan = _plan(goal, _steps_json(steps))
    assert plan.source != "model"
    assert plan.steps == []
    assert "never submits" in plan.rationale


def test_explicit_do_not_submit_honoured():
    goal = ("brave kholo, search box me kettle "
            "descaling tips type karo lekin submit mat "
            "karo, phir note kettle-note.md me save karo")
    steps = [
        {"action": "open", "target": "brave", "text": "",
         "expect": "browser open"},
        {"action": "type", "target": "search box",
         "text": "kettle descaling tips",
         "expect": "query typed"},
        {"action": "write_file", "target": "kettle-note.md",
         "text": "kettle note", "expect": "file saved"},
    ]
    plan = _plan(goal, _steps_json(steps))
    assert plan.source == "model", plan.rationale
    assert [s.action for s in plan.steps] == [
        "open", "type", "write_file"]


# ---- (2) symlinked memory: corrupt stands, foreign goes -

def _link(src, dst):
    try:
        os.symlink(src, dst)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")


def test_symlinked_wrong_schema_memory_unmovable(tmp_path):
    from friday.memory.interfaces import (
        MemoryEntry, MemoryTier)
    from friday.memory.stores import JSONFileStore
    target = tmp_path / "real-mem.json"
    target.write_text('{"not": "a list"}', encoding="utf-8")
    mem = tmp_path / "mem.json"
    _link(target, mem)
    store = JSONFileStore(str(mem))
    assert mem.is_symlink()
    assert target.read_text(encoding="utf-8") == \
        '{"not": "a list"}'
    assert store.quarantined == "unmovable"
    assert list(tmp_path.glob("mem.json.corrupt-*")) == []
    with pytest.raises(OSError):
        store.store(MemoryEntry(
            content="mine", tier=MemoryTier.WORKING))
    assert mem.is_symlink()
    assert target.read_text(encoding="utf-8") == \
        '{"not": "a list"}'


def test_symlinked_truncated_memory_unmovable(tmp_path):
    from friday.memory.stores import JSONFileStore
    target = tmp_path / "real-mem.json"
    target.write_text(
        '[{"content": "half a memory", "tier": "work',
        encoding="utf-8")
    mem = tmp_path / "mem.json"
    _link(target, mem)
    store = JSONFileStore(str(mem))
    assert mem.is_symlink()
    assert store.quarantined == "unmovable"
    assert store._entries == []


def test_symlinked_foreign_memory_still_recovered(tmp_path):
    from friday.memory.interfaces import (
        MemoryEntry, MemoryTier)
    from friday.memory.stores import JSONFileStore
    target = tmp_path / "outside.json"
    target.write_text(json.dumps(
        [{"content": "someone elses memory",
          "tier": "working"}]), encoding="utf-8")
    mem = tmp_path / "mem.json"
    _link(target, mem)
    store = JSONFileStore(str(mem))
    assert store._entries == []
    assert not mem.is_symlink()
    assert "someone elses memory" in target.read_text(
        encoding="utf-8")
    assert store.store(MemoryEntry(
        content="mine", tier=MemoryTier.WORKING))
    assert [e.content for e in
            JSONFileStore(str(mem))._entries] == ["mine"]


# ---- (3) zero-salvage is corrupt whole, fail-closed -----

def _rename_boom(monkeypatch):
    def _boom(src, dst):
        raise OSError("sharing violation")
    monkeypatch.setattr(
        "friday.atomic_io.rename_atomic", _boom)


def test_routines_zero_salvage_refuses_overwrite(
        tmp_path, monkeypatch):
    from friday.human.routines import RoutineStep, RoutineStore
    (tmp_path / "routines.json").write_text(
        "{broken entry", encoding="utf-8")
    _rename_boom(monkeypatch)
    store = RoutineStore(tmp_path)
    assert "refusing to overwrite" in store.load_error
    with pytest.raises(OSError):
        store.record("open notes app", "browser",
                     [RoutineStep(action="open",
                                  target="notes")])
    assert (tmp_path / "routines.json").read_text(
        encoding="utf-8") == "{broken entry"


def test_routines_truncated_prefix_still_salvages(
        tmp_path, monkeypatch):
    from friday.human.routines import RoutineStep, RoutineStore
    store = RoutineStore(tmp_path)
    store.record("open mail app", "browser",
                 [RoutineStep(action="open", target="mail")])
    store.record("open news app", "browser",
                 [RoutineStep(action="open", target="news")])
    raw = (tmp_path / "routines.json").read_text(
        encoding="utf-8")
    (tmp_path / "routines.json").write_text(
        raw[:-30], encoding="utf-8")
    _rename_boom(monkeypatch)
    loaded = RoutineStore(tmp_path)
    assert [r.goal_key for r in loaded.list()] == [
        "open mail app"]
    copies = list(tmp_path.glob("routines.json.corrupt-*"))
    assert len(copies) == 1
    assert copies[0].read_text(encoding="utf-8") == raw[:-30]


def test_memory_zero_salvage_refuses_overwrite(
        tmp_path, monkeypatch):
    from friday.memory.interfaces import (
        MemoryEntry, MemoryTier)
    from friday.memory.stores import JSONFileStore
    path = tmp_path / "mem.json"
    path.write_text("[broken row", encoding="utf-8")
    _rename_boom(monkeypatch)
    store = JSONFileStore(str(path))
    assert store.quarantined == "unmovable"
    with pytest.raises(OSError):
        store.store(MemoryEntry(
            content="mine", tier=MemoryTier.WORKING))
    assert path.read_text(encoding="utf-8") == "[broken row"


# ---- (4) named expect is not failure evidence -----------

def _step_result(expect, evidence, target="Save draft"):
    from friday.human.executor import StepResult
    from friday.human.routines import RoutineStep
    return StepResult(
        RoutineStep("click", target, expect=expect),
        True, evidence=evidence, effect="confirmed")


def test_named_pending_expect_serialises_ok():
    result = _step_result(
        "Message scheduled",
        "evidence: 'Message scheduled' present",
        target="Schedule send")
    assert result.to_dict()["ok"] is True


def test_named_expect_beside_real_failure_still_fails():
    result = _step_result(
        "Draft saved",
        "evidence: 'Draft saved' present; "
        "message not sent")
    assert result.to_dict()["ok"] is False
    negated = _step_result(
        "Draft saved", "evidence: not draft saved")
    assert negated.to_dict()["ok"] is False


def test_unnamed_draft_wall_still_fails_send_claim():
    result = _step_result(
        "sent", "evidence: draft saved", target="Send")
    assert result.to_dict()["ok"] is False
    not_sent = _step_result(
        "sent", "evidence: not sent", target="Send")
    assert not_sent.to_dict()["ok"] is False


def test_task_honest_ok_with_draft_saved_step():
    from friday.human.executor import TaskResult
    task = TaskResult(
        "draft a note", True,
        steps=[_step_result(
            "Draft saved",
            "evidence: 'Draft saved' present")],
        status="done")
    assert task._honest_ok() is True
    assert task.to_dict()["ok"] is True


# ---- (5) run71 installer checks counted once ------------

def test_installer_new_checks_present_once():
    spec = importlib.util.spec_from_file_location(
        "bi_suite65", ROOT / "scripts/build_installer.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["bi_suite65"] = mod
    spec.loader.exec_module(mod)
    local = mod.dry_run()
    names = [c["check"] for c in local["checks"]]
    assert names.count("exists:README.md") == 1
    assert names.count("installer-nsi:declared-files") == 1
    assert len(names) == 100
