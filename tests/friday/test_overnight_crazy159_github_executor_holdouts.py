"""crazy159 holdouts: round-2 GitHub Skydive-alternative claims
(leases, raw handles, full/shell access, guard switches,
pixel-diff verdicts) refused at executor_core; lease/takeover
evidence never ok. Fakes only, unseen combinations."""
import pytest

from friday.human.executor_core import (
    STEP_SOURCES, EvidenceVerdict, validate_capability_steps,
    validate_plan)
from friday.human.routines import RoutineStep

GATE_CLAIMS = ["full_access", "preauthorized", "preauthorised",
               "shell_allowed", "auto_guard", "private_mode",
               "zero_mouse", "background_first"]
HUMAN_ONLY = ["lease", "lease_id", "entity_id", "entity_ref",
              "lens_id", "hwnd", "window_handle",
              "confirm_target", "abort_gen", "visual_changed",
              "verification", "risk_tier"]


def step(target="Pay"):
    return RoutineStep(action="click", target=target)


@pytest.mark.parametrize("attr", GATE_CLAIMS + HUMAN_ONLY)
def test_round2_claim_refused(attr):
    s = step()
    setattr(s, attr, True)
    steps, err = validate_plan([s])
    assert steps is None and "only the executor" in err


@pytest.mark.parametrize("attr", GATE_CLAIMS)
def test_gate_claim_refused_every_source_and_legacy(attr):
    for source in sorted(STEP_SOURCES):
        s = step()
        setattr(s, attr, True)
        assert validate_plan([s], source=source)[0] is None
    s = step()
    s.parameters = {attr: True}
    assert validate_capability_steps([s])[0] is None


@pytest.mark.parametrize("key", [" Lease ", "HWND", "Visual_Changed"])
def test_human_only_claim_in_parameters_refused(key):
    s = step()
    s.parameters = {key: 1}
    assert validate_plan([s])[0] is None


def test_legacy_planner_data_not_bricked():
    # Legacy lane may carry lease/hwnd as planner data; it never
    # releases a gate, so the fence stays human-lane only.
    s = step()
    s.parameters = {"lease": "x", "hwnd": 7}
    assert validate_capability_steps([s])[0] is not None


def test_clean_and_poisoned_mix():
    assert validate_plan([step(target="Save")])[0] is not None
    bad = step()
    bad.lease_id = "abc"
    assert validate_plan([step(target="Open"), bad])[0] is None
    assert validate_plan([bad, step(target="Open")])[0] is None


@pytest.mark.parametrize("evidence", [
    "done, lease expired mid-click", "clicked the wrong window",
    "guard disabled, typed anyway", "user takeover during send",
    "aborted after click", "superseded by newer plan",
    "no visual change after click"])
def test_lease_takeover_evidence_never_ok(evidence):
    v = EvidenceVerdict(action="click", effect="confirmed",
                        evidence=evidence)
    assert v.ok is False and v.to_dict()["ok"] is False


@pytest.mark.parametrize("evidence", [
    "Save read back as Saved in the same window",
    "field value confirmed exactly"])
def test_clean_evidence_still_ok(evidence):
    v = EvidenceVerdict(action="click", effect="confirmed",
                        evidence=evidence)
    assert v.ok is True
