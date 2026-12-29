"""Fix94 holdouts: reopen conclusive claim through every layer.

PC smoke 20261224-231440: T10 reopened-file end state PASS,
JARVIS answer 'That did not work: close and reopen saved
file'.  Fix93 bracketed auxiliary failure wording so the
executor's _verify judged the conclusive main segment, but
StepResult/TaskResult serialisation (_failure_evidence)
still scanned the whole string, flipped ok to False, the
agents verifier then read unverified, its detail fell back
to the plan rationale, and the harness merged that as the
error answer.  Every claim layer must judge the same main
segment: exact file tab selected + editor content exact
against disk + no blocking dialog, or an honest error.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from friday.brain.agents import AgentRuntime
from friday.human.executor import (
    HumanOperator, StepResult, TaskResult, _failure_evidence)
from friday.human.routines import RoutineStep
from friday.human.surfaces import Observation, SurfaceUnavailable
from friday.profile.autonomy import ProfileGate
from friday.profile.model import Profile
from tests.friday.test_fix93_volume_reopen_holdouts import (
    reopen_surface)

OBS = Observation("desktop", "", "", (), "")


def conclusive(name="harbour-notes-9z.txt", diag=""):
    text = (f"evidence: closed tab and reopened {name} from "
            f"D:\\notes\\{name}; close verified (exact tab "
            "gone), reopen verified (exact tab selected), "
            "brought to foreground, editor content exact "
            "against disk, no blocking dialog")
    return text + (f" [attempts: {diag}]" if diag else "")


def step_for(name="harbour-notes-9z.txt"):
    return RoutineStep("close_reopen_file",
                       f"D:\\notes\\{name}", expect=name)


# ------------------------------------------------- bracket is history
@pytest.mark.parametrize("diag", [
    "pre-reopen awareness failed: timeout",
    "overlay state unverified",
    "visual proof failed: capture error: blank crop",
    "could not verify modal scan; error: inconclusive",
    "transient verify error: reopened but could not verify",
    "retry [inner] failed: still unverified",
])
def test_bracketed_diag_never_overturns_at_any_layer(diag):
    evidence = conclusive(diag=diag)
    step = step_for()
    ok, _ = HumanOperator._verify(step, OBS, OBS, evidence)
    assert ok is True
    assert not _failure_evidence(evidence)
    step_result = StepResult(step, True, evidence, 1,
                             effect="confirmed")
    assert step_result.to_dict()["ok"] is True
    task = TaskResult("reopen it", True, [step_result])
    assert task._honest_ok() is True
    assert task.to_dict()["ok"] is True
    assert AgentRuntime._default_verify(
        {}, task.to_dict()) is True


@pytest.mark.parametrize("main_failure", [
    "error: failed",
    "editor state unverified",
    "could not verify the tab",
    "timed out waiting",
])
def test_main_segment_failure_still_fails_every_layer(
        main_failure):
    evidence = conclusive().replace(
        "no blocking dialog",
        f"no blocking dialog; {main_failure}")
    step = step_for()
    ok, _ = HumanOperator._verify(step, OBS, OBS, evidence)
    assert ok is False
    assert _failure_evidence(evidence)
    step_result = StepResult(step, True, evidence, 1,
                             effect="confirmed")
    assert step_result.to_dict()["ok"] is False
    task = TaskResult("reopen it", True, [step_result])
    assert task.to_dict()["ok"] is False
    assert AgentRuntime._default_verify(
        {}, task.to_dict()) is False


def test_failure_wording_after_bracket_is_main_again():
    evidence = conclusive(diag="awareness failed") \
        + "; error: failed"
    assert _failure_evidence(evidence)
    ok, _ = HumanOperator._verify(
        step_for(), OBS, OBS, evidence)
    assert ok is False


# ------------------------------------------- conclusive bundle or error
@pytest.mark.parametrize("evidence", [
    # Bare reopen claim: no bundle at all.
    "evidence: closed tab and reopened harbour-notes-9z.txt",
    # Bundle only inside the attempts bracket.
    "evidence: reopened harbour-notes-9z.txt [attempts: "
    "exact tab selected, editor content exact against "
    "disk, no blocking dialog]",
    # Wrong file named in the main segment.
    conclusive(name="someone-elses-diary.txt"),
    # Each bundle leg missing in turn.
    conclusive().replace("exact tab selected",
                         "tab shown"),
    conclusive().replace(
        "editor content exact against disk",
        "disk content verified"),
    conclusive().replace("no blocking dialog",
                         "modal state unknown"),
    # No evidence read-back prefix.
    conclusive().replace("evidence: ", "", 1),
    "",
])
def test_weak_reopen_evidence_never_claimed(evidence):
    ok, detail = HumanOperator._verify(
        step_for(), OBS, OBS, evidence)
    assert ok is False
    assert "not proven" in detail


@pytest.mark.parametrize("name", [
    "quarterly ledger (final).csv",
    "notes-üñïcode.md",
    "a.txt",
    # Failure words inside a filename are a name, not a
    # verdict, at verify and serialisation alike.
    "error-log.txt",
    "failed-notes.md",
    "unverified-draft.txt",
    "timeout-report.log",
])
def test_conclusive_bundle_varied_filenames(name):
    evidence = conclusive(name=name,
                          diag="awareness failed: timeout")
    ok, _ = HumanOperator._verify(
        step_for(name), OBS, OBS, evidence)
    assert ok is True
    assert not _failure_evidence(evidence)
    assert not HumanOperator._explicit_failure_text(evidence)


def test_rescue_and_inconclusive_modal_wordings_claim():
    # End-state rescue grammar (fix93) and the dismissed-
    # stale-dialog grammar both carry the full bundle.
    for evidence in (
            "evidence: reopened harbour-notes-9z.txt from "
            "D:\\notes\\harbour-notes-9z.txt; end state "
            "verified; exact tab selected, foreground, "
            "editor content exact against disk; modal scan "
            "inconclusive, no dialog found [attempts: "
            "transient verify error: budget exceeded]",
            conclusive().replace(
                "no blocking dialog",
                "stale dialog dismissed and verified gone, "
                "no dialog found")):
        ok, _ = HumanOperator._verify(
            step_for(), OBS, OBS, evidence)
        assert ok is True, evidence


# --------------------------------------------- full operator/agents chain
class _ReopenSurface:
    name = "desktop"

    def __init__(self, evidence):
        self.evidence = evidence
        self.last_target_rect = (100.0, 100.0, 800.0, 600.0)
        self.last_target_title = "harbour-notes-9z.txt - Notepad"

    def observe(self):
        return Observation(surface="desktop", title="Desktop")

    def close_and_reopen_file(self, path):
        return self.evidence


def _operator(surface):
    return HumanOperator(
        surface,
        ProfileGate(Profile(user_name="Test",
                            autonomy_preset="limitless")),
        pace_seconds=0, sleeper=lambda s: None)


def test_operator_claim_survives_serialisation():
    evidence = conclusive(
        diag="pre-reopen awareness failed: timeout; "
             "visual proof unverified")
    result = _operator(_ReopenSurface(evidence)).run(
        "close that file and open it again", "files",
        [step_for()])
    assert result.ok is True, result.detail
    assert result.to_dict()["ok"] is True
    assert result.steps[0].to_dict()["ok"] is True


def test_agents_detail_is_evidence_never_rationale(tmp_path):
    evidence = conclusive(diag="awareness failed: timeout")
    result = _operator(_ReopenSurface(evidence)).run(
        "close that file and open it again", "files",
        [step_for()])
    assert result.ok is True, result.detail

    async def planner(goal):
        return {"goal": goal, "toggle": "files",
                "rationale": "close and reopen saved file",
                "steps": [{"action": "close_reopen_file",
                           "target": "D:\\notes\\"
                                     "harbour-notes-9z.txt",
                           "expect": "harbour-notes-9z.txt"}]}

    async def executor(plan):
        return result.to_dict()

    runtime = AgentRuntime(tmp_path, planner=planner,
                           executor=executor)
    outcome = asyncio.run(runtime.run_goal(
        "close that file and open it again"))
    assert outcome["status"] == "done", outcome
    assert outcome["verified"] is True
    assert "reopened harbour-notes-9z.txt" in outcome["detail"]
    assert outcome["detail"] != "close and reopen saved file"


def test_agents_unverified_detail_is_honest_not_rationale(
        tmp_path):
    async def planner(goal):
        return {"goal": goal, "toggle": "files",
                "rationale": "close and reopen saved file",
                "steps": [{"action": "close_reopen_file",
                           "target": "D:\\notes\\x.txt"}]}

    async def executor(plan):
        return {"ok": False, "status": "done", "detail": "",
                "steps": []}

    runtime = AgentRuntime(tmp_path, planner=planner,
                           executor=executor)
    outcome = asyncio.run(runtime.run_goal("reopen x"))
    assert outcome["verified"] is False
    assert outcome["status"] == "unverified"
    assert "without conclusive evidence" in outcome["detail"]
    assert "close and reopen" not in outcome["detail"]


# ------------------------------------------- surface inner bundle honesty
def _inner_surface(tmp_path, editor_value):
    surface, target = reopen_surface(
        tmp_path, editor_value=editor_value)
    surface.dismiss_stale_file_dialogs = (
        lambda keep_path="", budget_s=6.0: [])
    surface.desktop_awareness_pass = lambda **k: {
        "dismissed": 0}
    surface._find_file_tab = lambda filename, budget_s=2.0: (
        SimpleNamespace(element_info=SimpleNamespace(
            handle=88)), object())
    surface._close_tab_by_name = (
        lambda filename, keep_path="", budget_s=8.0,
        known=None: True)
    surface._editor_modal_recovery = lambda **k: None
    surface.open = lambda raw, _recover_dialogs=True: (
        "evidence: opened; overlay state unverified")
    surface._vision_verify_editor = lambda filename, win: (
        "; editor visual proof unverified (structured "
        "exact-file proof stands)")
    return surface, target


def test_inner_reopen_claims_full_bundle(tmp_path):
    surface, target = _inner_surface(
        tmp_path, "alpha line\nbeta\n")
    out = surface.close_and_reopen_file(str(target))
    step = RoutineStep("close_reopen_file", str(target),
                       expect=target.name)
    ok, _ = HumanOperator._verify(step, OBS, OBS, out)
    assert ok is True, out
    assert not _failure_evidence(out), out


@pytest.mark.parametrize("editor_value", [
    "alpha line\nbeta\ngamma\n",   # extra unsaved line
    "alpha line",                   # truncated buffer
    None,                           # unreadable value
])
def test_inner_content_not_exact_is_honest_error(
        tmp_path, editor_value):
    surface, target = _inner_surface(tmp_path, editor_value)
    with pytest.raises(SurfaceUnavailable):
        surface.close_and_reopen_file(str(target))


@pytest.mark.parametrize("content,editor_value", [
    ("alpha\r\nbeta\r\n", "alpha\nbeta\n"),
    ("\ufeffalpha\nbeta\n", "alpha\nbeta"),
    ("alpha\nbeta", "alpha\nbeta\n\n"),
    ("", ""),
])
def test_editor_content_exact_normalisations(
        tmp_path, content, editor_value):
    surface, target = reopen_surface(
        tmp_path, content=content, editor_value=editor_value)
    win, _tab, selected = surface._select_exact_file_tab(
        target.name)
    assert selected is True
    assert surface._editor_content_exact(win, str(target))
