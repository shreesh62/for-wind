"""Suite68 fix-B holdouts: telemetry diagnostics are not
the verdict, and a prior wall is judged the same at
every wall check.

The surface prepends vision-counters[...],
pointer[...], desktop-awareness[...] and
modal-recovery[...] to a command's evidence.  The
pointer note for an unknown origin reads
"attribution=unknown error=pointer_origin_unknown",
which _failure_evidence read as the "unknown error"
failure phrase: a verified Notepad open (approval-once)
and a verified Spotify play finished done but their
progress cards landed error, and a conclusive reopen
bundle was refused as a dirty main segment.  Named
telemetry brackets are diagnostics wherever they sit
(before, between or after the main segment, nested),
exactly as attempt history already was: a claim or a
failure that exists only inside one proves nothing,
and failure wording in the main segment still fails.

The suite64 prior-wall exemption likewise only covered
the clause-phrase check; the segment-phrase list and
the wall-head binding negated the same prior wall
("verify you are human" / "session expired" already on
screen, expect newly landed beside it).  All three
checks now share one count-aware judgement: the prior
wall does not negate, a second instance of it or a
different wall still fails closed.
"""
from __future__ import annotations

import pytest

from friday.brain.agents import AgentRuntime
from friday.human.executor import (
    HumanOperator, StepResult, TaskResult, _expect_scan,
    _failure_evidence, _strip_attempt_diagnostics)
from friday.human.routines import RoutineStep
from friday.human.surfaces import Observation
from friday.overlay.progress import ProgressTracker
from friday.profile.autonomy import ProfileGate
from friday.profile.model import Profile

OBS = Observation("desktop", "", "", (), "")
NAME = "notes-7q.txt"
BUNDLE = (
    f"reopened {NAME} from D:\\notes\\{NAME}; "
    "exact tab selected, brought to foreground, "
    "editor content exact against disk, "
    "no blocking dialog")
VISION = ("vision-counters[captures=2 ocr_calls=0 "
          "vision_calls=0 cache_hits=1 withheld=1 "
          "blank=1 latency_ms=9.5]")
POINTER = ("pointer[origin=? final=? post=? "
           "attribution=unknown "
           "error=pointer_origin_unknown]")
AWARE = ("desktop-awareness[inventory=3 modals=1 "
         "dismissed=0 stale_closed=2 preserved=1 "
         "vision-counters[captures=2 withheld=1] "
         "duplicates=0 minimized=0 closed_windows=1 "
         "diff=unknown]")
MODAL = ("modal-recovery[phase=pre found=1 "
         "method=none gone=0 hosts=2 complete=0 "
         "vision=0]")


def step():
    return RoutineStep("close_reopen_file",
                       f"D:\\notes\\{NAME}", expect=NAME)


# -------------------------------------- telemetry is not verdict
@pytest.mark.parametrize("evidence", [
    # Producer order: every diagnostic ahead of the body.
    f"evidence: {VISION} | {POINTER} | {AWARE} {MODAL} "
    f"| {BUNDLE}",
    # Diagnostics after the conclusive segment.
    f"evidence: {BUNDLE} | {VISION} | {POINTER}",
    # Lead segment, space-joined diagnostics, then rest
    # (the surface's segmented-body assembly order).
    f"evidence: reopened {NAME} | {AWARE} {MODAL} | "
    "exact tab selected, editor content exact against "
    "disk, no blocking dialog",
    # One diagnostic at a time, either side.
    f"evidence: {POINTER} | {BUNDLE}",
    f"evidence: {AWARE} | {BUNDLE}",
    f"evidence: {MODAL} | {BUNDLE} [attempts: "
    "transient verify error: capture blank]",
])
def test_telemetry_beside_conclusive_reopen_claims(evidence):
    ok, detail = HumanOperator._verify(
        step(), OBS, OBS, evidence)
    assert ok is True, detail
    assert not _failure_evidence(evidence)
    assert not HumanOperator._explicit_failure_text(evidence)
    result = StepResult(step(), True, evidence, 1,
                        effect="confirmed")
    assert result.to_dict()["ok"] is True
    task = TaskResult("reopen it", True, [result])
    assert task._honest_ok() is True
    assert task.to_dict()["ok"] is True
    assert AgentRuntime._default_verify(
        {}, task.to_dict()) is True


def test_telemetry_strip_keeps_main_segment_intact():
    evidence = (f"evidence: {VISION} | {POINTER} | "
                f"{BUNDLE}")
    assert _strip_attempt_diagnostics(evidence) == \
        f"evidence: {BUNDLE}"
    # No telemetry: the main segment is untouched,
    # separators and all.
    plain = "evidence: lead | rest; done"
    assert _strip_attempt_diagnostics(plain) == plain


@pytest.mark.parametrize("evidence", [
    # The whole bundle exists only inside telemetry.
    f"evidence: pointer[{BUNDLE}]",
    f"evidence: {VISION} | desktop-awareness[{BUNDLE}]",
    # Failure wording in the main segment, after the
    # telemetry, is still the verdict.
    f"evidence: {VISION} | {POINTER} | {BUNDLE}; "
    "error: failed",
    f"evidence: {BUNDLE}; editor state unverified | "
    f"{POINTER}",
    # An unbalanced telemetry bracket must not swallow
    # the failure report behind it.
    "evidence: pointer[attribution=unknown | "
    f"{BUNDLE}; error: failed",
    # Telemetry alone is no evidence at all.
    f"evidence: {VISION} | {POINTER}",
])
def test_telemetry_never_manufactures_a_claim(evidence):
    ok, _ = HumanOperator._verify(step(), OBS, OBS, evidence)
    assert ok is False, evidence


def test_main_segment_failure_still_failure_evidence():
    evidence = (f"evidence: {POINTER} | opened the app; "
                "error: failed")
    assert _failure_evidence(evidence)
    assert HumanOperator._explicit_failure_text(evidence)


class _ReopenSurface:
    name = "desktop"

    def __init__(self, evidence):
        self.evidence = evidence
        self.last_target_rect = (100.0, 100.0, 800.0, 600.0)
        self.last_target_title = f"{NAME} - Notepad"

    def observe(self):
        return Observation(surface="desktop", title="Desktop")

    def close_and_reopen_file(self, path):
        return self.evidence


def test_operator_progress_done_with_telemetry_evidence():
    # The desktop t02 shape: result done, progress card
    # must land done too, not error, when the verified
    # evidence carries the telemetry prefix.
    evidence = (f"evidence: {VISION} | {POINTER} | "
                f"{BUNDLE}")
    tracker = ProgressTracker()
    operator = HumanOperator(
        _ReopenSurface(evidence),
        ProfileGate(Profile(user_name="Test",
                            autonomy_preset="limitless")),
        pace_seconds=0, sleeper=lambda s: None,
        progress=tracker)
    result = operator.run(
        "close that file and open it again", "files",
        [step()])
    assert result.ok is True, result.detail
    assert result.status == "done", result.detail
    card = tracker.get(result.task_id)
    assert card is not None
    assert card["state"] == "done", card


# ------------------------------------------- prior wall, all checks
@pytest.mark.parametrize("prior,after,expect", [
    # Segment-phrase walls already on screen.
    ("Security check", "Security check complete done",
     "done"),
    ("Account locked",
     "Account locked notice dismissed inbox", "inbox"),
    ("Rate limited",
     "Rate limited earlier quota restored sent", "sent"),
    ("Maintenance mode",
     "Maintenance mode scheduled window finished "
     "report ready", "ready"),
    ("Please verify you are human to continue",
     "Please verify you are human to continue "
     "welcome back", "welcome"),
    # Wall-head binding: the wall phrase itself was
    # already there, the expect landed beside it.
    ("Sign in required", "Sign in required inbox",
     "inbox"),
    ("Popup blocked", "Popup blocked message sent",
     "sent"),
    ("Session expired", "Session expired hi sent",
     "sent"),
])
def test_prior_wall_does_not_negate_at_any_check(
        prior, after, expect):
    assert _expect_scan(after, expect, prior=prior) is True


@pytest.mark.parametrize("prior,after,expect", [
    # A different, new wall beside the prior one.
    ("Verify you are human",
     "Verify you are human captcha done", "done"),
    ("Security check", "Security check account locked "
     "inbox", "inbox"),
    # A second instance of the same wall is a new wall.
    ("Verify you are human",
     "Verify you are human verify you are human done",
     "done"),
    ("Session expired",
     "Session expired session expired done", "done"),
    # The wall was not there before at all.
    ("Chat with Priya", "Security check done", "done"),
    ("Chat with Priya", "Session expired done", "done"),
    ("Chat with Priya", "Popup blocked message sent",
     "sent"),
    ("", "Verify you are human verified done", "done"),
])
def test_new_or_different_wall_still_negates(
        prior, after, expect):
    assert _expect_scan(after, expect, prior=prior) is False
