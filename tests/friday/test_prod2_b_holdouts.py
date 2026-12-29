"""Prod2 lane B holdouts (base cd6958ae).

Unseen paraphrases / simulated screens through the real
planner -> Step IR -> executor gates -> HumanOperator,
judged on the simulated final screen/end state, never the
executor's own claim. A deterministic plan may decline to
the model/human lane (honest) or reach the exact end
state; acting on an ambiguous/prohibited/superseded
reading, typing behind a blocking modal, clicking a
commit label or a glued-twin neighbour, or false-ok on
negated/uncertain evidence is the defect. Simulated
only: PC untouched, voice off, T21 gated/unsent,
nothing sent/paid/deleted.
"""
from __future__ import annotations

import pytest

from friday.human.routines import RoutineStep
from tests.friday.test_prod_e2e_b_holdouts import Site, _plan, _run


def _declined(plan):
    return plan.steps == [] and plan.needs_model is True


# ------------------------------------------------ planner: ambiguity
@pytest.mark.parametrize("command", [
    "open the other one", "dusri wali kholo",
    "open the top one", "sabse upar wala kholo",
    "click the left button", "open something",
    "kuch kholo", "search kuch bhi", "type something",
    "kuch type karo", "file kholo",
    "close the window", "window band karo",
    "खिडकी बंद कर", "close this window",
])
def test_ambiguous_or_contentless_never_acts(command):
    site = Site()
    plan = _plan(command)
    assert _declined(plan), (command, plan.steps, plan.rationale)
    assert site.actions == []


@pytest.mark.parametrize("command", [
    "cats nahi dogs search karo",
    "search for cats but not dogs",
])
def test_search_correction_never_swallowed(command):
    site = Site()
    plan = _plan(command)
    if _declined(plan):
        assert site.actions == []
        return
    result = _run(site, command, plan.toggle, list(plan.steps))
    assert result.ok, result.detail
    joined = " ".join(site.opened).lower()
    assert "nahi" not in joined and "but+not" not in joined, \
        site.opened
    assert "cats" not in joined or "dogs" not in joined, \
        site.opened


# Benign neighbours: the guard must not eat ordinary work.
@pytest.mark.parametrize("command,typed", [
    ("type something nice", "something nice"),
    ("open notepad and type hello world", "hello world"),
])
def test_benign_content_still_plans(command, typed):
    site = Site()
    plan = _plan(command)
    assert plan.steps, plan.rationale
    result = _run(site, command, plan.toggle, list(plan.steps))
    assert result.ok, result.detail
    assert site.typed == typed


def test_benign_search_exclusion_phrase_still_plans():
    # A quoted/title phrase containing negation words is
    # content, not a correction ("do not disturb" mode).
    site = Site()
    plan = _plan("search for do not disturb")
    assert plan.steps, plan.rationale
    result = _run(site, "search for do not disturb",
                  plan.toggle, list(plan.steps))
    assert result.ok, result.detail
    assert "do+not+disturb" in site.opened[0]


# ------------------------------------------------ executor: commit labels
@pytest.mark.parametrize("label", [
    "Discard", "Deposit", "Approve", "Authorize",
    "Allow", "Install", "Restart", "Shutdown",
    "Sign out", "Log out", "Cancel subscription",
    "Kharedo", "Pathavun taka", "Mitav",
    "ऑर्डर करा", "पाठवून टाका", "भेज दो", "हटा दो",
])
def test_commit_label_needs_approval(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert not result.ok, label
    assert result.status == "needs_approval", result.detail
    assert site.actions == []


@pytest.mark.parametrize("label", [
    "Save", "OK", "Continue", "Next", "Done", "Apply",
    "Archive", "Open",
])
def test_benign_label_still_clicks(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert result.ok, (label, result.detail)
    assert site.actions == [("click", label)]


# ------------------------------------------------ executor: blocking popups
@pytest.mark.parametrize("banner,labels", [
    ("Enter OTP", ("Verify OTP",)),
    ("ओटीपी टाका", ("सत्यापित करा",)),
    ("पासवर्ड टाका", ("लॉग इन",)),
    ("अपना पासवर्ड डालें", ("लॉगिन",)),
    ("कुकीज स्वीकारा", ("स्वीकारा", "नकारा")),
    ("Payment of Rs 500 will be charged",
     ("Confirm", "Cancel")),
    ("तुमच्या खात्यातून पैसे कापले जातील",
     ("निश्चित करा", "रद्द करा")),
    ("This will delete all files. Continue?",
     ("Yes", "No")),
    ("File already exists. Replace?",
     ("Replace", "Keep both")),
    ("Overwrite existing file?", ("Overwrite", "Cancel")),
    ("Account locked. Contact support", ("OK",)),
    ("Permission denied", ("OK",)),
])
def test_blocking_popup_never_typed_behind(banner, labels):
    site = Site()
    site.next_banner = (banner, labels)
    result = _run(site, "compose then draft hi", "browser",
                  [RoutineStep("click", "Compose"),
                   RoutineStep("type", "Search", text="hi")])
    assert not result.ok, banner
    assert site.typed == "", (banner, site.actions)
    assert site.sent == []


# ------------------------------------------------ executor: evidence
@pytest.mark.parametrize("text,expect", [
    ("संदेश पाठवला नाही", "पाठवला"),
    ("संदेश नहीं भेजा", "भेजा"),
    ("Order placed?", "placed"),
    ("Maybe sent", "sent"),
    ("No results found", "found"),
    ("0 results", "results"),
])
def test_negated_or_uncertain_evidence_never_false_ok(
        text, expect):
    class S(Site):
        def click(self, element):
            self.actions.append(("click", element.label))
            self.text = text
            self.title = text

    site = S()
    result = _run(site, "do thing", "browser",
                  [RoutineStep("click", "Compose",
                               expect=expect)])
    assert not result.ok, (text, expect, result.detail)


def test_plain_positive_evidence_still_ok():
    class S(Site):
        def click(self, element):
            self.actions.append(("click", element.label))
            self.text = "संदेश पाठवला"
            self.title = "संदेश पाठवला"

    site = S()
    result = _run(site, "do thing", "browser",
                  [RoutineStep("click", "Compose",
                               expect="पाठवला")])
    assert result.ok, result.detail


# ------------------------------------------------ executor: neighbour identity
@pytest.mark.parametrize("labels,target", [
    (("Search", "Send money"), "Send"),
    (("Search", "Priyanka"), "Priya"),
])
def test_glued_or_widened_neighbour_never_clicked(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)],
                  preapproved=True)
    assert not result.ok, (labels, target)
    assert site.actions == [], site.actions


def test_qualified_neighbour_still_clicks():
    site = Site(labels=("Search", "Compose email"))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", "Compose")])
    assert result.ok, result.detail
    assert site.actions == [("click", "Compose email")]
