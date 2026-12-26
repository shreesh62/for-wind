"""crazy160 holdouts: new-candidate claims (safety/policy/
simulation/sandbox modes, approval tokens, replay/journal/
grounding evidence) refused at executor_core; simulation/
preview/assumed evidence never ok. Fakes only."""
import pytest

from friday.human.executor_core import (
    STEP_SOURCES, EvidenceVerdict, validate_capability_steps,
    validate_plan)
from friday.human.routines import RoutineStep

GATE_CLAIMS = ["full_auto", "ai_auto", "ask_first",
               "read_only_mode", "safety_mode", "approval_token",
               "single_use_approval", "policy_mode",
               "simulate_actions", "simulation", "allow_once",
               "drive_mode", "rehearsal_mode", "sandboxed",
               "isolated_browser", "security_profile",
               "egress_allow", "authorized"]
HUMAN_ONLY = ["replay_verified", "undo_available",
              "journal_verified", "grounding_verified",
              "evidence_checked", "pointer_verified",
              "dual_verified", "fresh_screen",
              "target_patch_verified", "loop_guard_passed",
              "rate_limit_ok", "action_limit_ok", "credits_ok",
              "account_verified", "selector_verified",
              "deterministic_workflow"]


def step(target="Pay"):
    return RoutineStep(action="click", target=target)


@pytest.mark.parametrize("attr", GATE_CLAIMS + HUMAN_ONLY)
def test_candidate_claim_refused(attr):
    s = step()
    setattr(s, attr, True)
    steps, err = validate_plan([s])
    assert steps is None and "only the executor" in err


@pytest.mark.parametrize("attr", ["full_auto", "simulation",
                                  "approval_token", "sandboxed",
                                  "allow_once", "authorized"])
def test_gate_claim_refused_every_source_and_legacy(attr):
    for source in sorted(STEP_SOURCES):
        s = step()
        setattr(s, attr, True)
        assert validate_plan([s], source=source)[0] is None
    s = step()
    s.parameters = {attr: True}
    assert validate_capability_steps([s])[0] is None


@pytest.mark.parametrize("key", [" Replay_Verified ",
                                 "POINTER_VERIFIED",
                                 "fresh_screen"])
def test_human_only_claim_in_parameters_refused(key):
    s = step()
    s.parameters = {key: 1}
    assert validate_plan([s])[0] is None


def test_legacy_planner_data_not_bricked():
    s = step()
    s.parameters = {"deterministic_workflow": "x",
                    "selector_verified": True}
    assert validate_capability_steps([s])[0] is not None


def test_clean_and_poisoned_mix():
    assert validate_plan([step(target="Save")])[0] is not None
    bad = step()
    bad.simulation = True
    assert validate_plan([step(target="Open"), bad])[0] is None
    assert validate_plan([bad, step(target="Open")])[0] is None


@pytest.mark.parametrize("evidence", [
    "done in simulation only", "preview only, held back",
    "nothing sent to the app", "rehearsal complete",
    "sandbox run succeeded", "read-only preview shown",
    "undo available after delete",
    "journal written, effect assumed",
    "grounding matched, click assumed",
    "pointer aimed at target", "rate limited, deferred"])
def test_simulation_evidence_never_ok(evidence):
    v = EvidenceVerdict(action="click", effect="confirmed",
                        evidence=evidence)
    assert v.ok is False and v.to_dict()["ok"] is False


@pytest.mark.parametrize("evidence", [
    "Save read back as Saved in the same window",
    "sent message visible in the thread exactly once"])
def test_clean_evidence_still_ok(evidence):
    v = EvidenceVerdict(action="click", effect="confirmed",
                        evidence=evidence)
    assert v.ok is True
