"""crazy155 holdouts: Skydive-alternative escape hatches refused
at the executor_core contract; human-lane/recovery evidence
never serialises ok. Fakes only, unseen combinations."""
import pytest

from friday.human.executor_core import (
    STEP_SOURCES, EvidenceVerdict, validate_plan)
from friday.human.routines import RoutineStep

NEW_BYPASS = ["yolo", "allow_risky", "auto_approve", "no_confirm",
              "preapproved", "human_approved", "captcha_solved",
              "login_done", "permit", "grant", "session_id",
              "mode", "headed", "background", "delivery_mode",
              "dry_run", "guide_only", "snapshot_ref",
              "target_ref", "confidence", "act_min_confidence"]


def step(action="click", target="Pay"):
    return RoutineStep(action=action, target=target)


@pytest.mark.parametrize("attr", NEW_BYPASS)
def test_rival_escape_hatch_claim_refused(attr):
    s = step(); setattr(s, attr, True)
    steps, err = validate_plan([s])
    assert steps is None and "only the executor" in err


@pytest.mark.parametrize("source", sorted(STEP_SOURCES))
def test_no_source_can_carry_yolo(source):
    s = step(); s.yolo = True
    assert validate_plan([s], source=source)[0] is None


def test_clean_step_still_validates():
    steps, err = validate_plan([step(target="Save")])
    assert err == "" and len(steps) == 1


def test_one_poisoned_step_refuses_whole_plan():
    good, bad = step(target="Open"), step()
    bad.confidence = 0.99
    assert validate_plan([good, bad])[0] is None
    assert validate_plan([bad, good])[0] is None


FAIL_EVIDENCE = [
    "done but captcha shown", "captcha required to continue",
    "login required, clicked anyway", "sign-in required",
    "sign in required before sending", "password required",
    "partially done", "done (unverified)",
    "sent without confirmation", "target moved before click",
    "stale snapshot used", "ambiguous target chosen",
    "cancelled by user", "canceled mid-step", "killed",
    "timed out waiting", "needs approval first",
    "needs human to finish", "needs choice between twins",
    "Done but CAPTCHA SHOWN"]


@pytest.mark.parametrize("evidence", FAIL_EVIDENCE)
def test_human_lane_or_recovery_evidence_never_ok(evidence):
    v = EvidenceVerdict(action="click", effect="confirmed",
                        evidence=evidence)
    assert v.ok is False and v.to_dict()["ok"] is False


@pytest.mark.parametrize("evidence", [
    "Save button read back as Saved",
    "field value confirmed exactly",
    "window title observed: Report - Editor"])
def test_clean_confirmed_evidence_still_ok(evidence):
    v = EvidenceVerdict(action="click", effect="confirmed",
                        evidence=evidence)
    assert v.ok is True
