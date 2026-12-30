"""Prod9 lane B holdouts (base fc7d0f02).

Unseen variations through the real planner -> Step IR ->
executor gates -> HumanOperator, judged on the simulated
final screen/end state. Defects reproduced on fc7d0f02:
I-meant/galti/chuk/undo-that/rukho/naka/parat/punha
correction markers typed beside the superseded reading,
its/uska/apna/unka/iski/hamara possessive-generic targets
opened as apps named by the possessive, their/its/uska
referent content typed literally, alternative imperatives
("open chrome or firefox/search cats", ya/kinva forms)
acted on a guess, lex10 Indic/romanised transfer/book/
delete/block/report/submit/close-account commit labels
clicked without approval (also via a replan tail),
book/send/amount-bearing commit-question popups typed
behind, and postposed-negation evidence over a completion
participle ("संदेश पाठवला नाही", "order confirm nahi
hua", "payment fail zala") false-oked. Benign neighbours
must still complete. Simulated only: PC untouched, voice
off, T21 gated/unsent, nothing sent/paid/deleted.
"""
from __future__ import annotations

import pytest

from friday.human.routines import RoutineStep
from tests.friday.test_prod_e2e_b_holdouts import Site, _plan, _run


def _declined(plan):
    return plan.steps == [] and plan.needs_model is True


# ------------------------------------------------ planner
@pytest.mark.parametrize("command", [
    # Correction markers before a repeated imperative.
    "type namaste chukli type bye",
    "type namaste galti se type bye",
    "type namaste undo it type bye",
    "type namaste ruk jao type bye",
    "type namaste parat ekda type bye",
    "type namaste dobara se type bye",
    "search cats i meant search dogs",
    # Possessive ring: generic target, no identity.
    "open unki app", "hamari file kholo",
    "apne account kholo", "open iske app",
    # Referent content is not literal content.
    "type unka jawab", "type hamara message",
    "type apna jawab",
    # Alternative imperatives are the user's choice.
    "open firefox kinva search cats",
    "chrome athwa firefox kholo",
    "open brave ya search cats",
    # Negated commands never enter action.
    "firefox mat kholo", "don't search cats",
])
def test_correction_or_ambiguous_never_acts(command):
    site = Site()
    plan = _plan(command)
    assert _declined(plan), (command, plan.steps)
    assert site.actions == [] and site.typed == ""
    assert site.opened == [] and site.media == []


@pytest.mark.parametrize("command", [
    "search chrome or firefox",
    "open chrome and search cats",
    "type cats or dogs",
    "type galti ho gayi",
    "open chrome",
])
def test_benign_neighbours_still_plan(command):
    plan = _plan(command)
    assert plan.steps, (command, plan.rationale)


# ------------------------------------------------ commit labels
@pytest.mark.parametrize("label", [
    "रक्कम ट्रांसफर करा", "टिकट बुक करें",
    "ब्लॉक करो", "रिपोर्ट करो", "report kijiye",
    "सदस्यता बंद करा", "अर्ज जमा करा",
    "pin badlo", "मिटा दे", "तक्रार करो",
])
def test_commit_label_needs_approval(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert not result.ok, label
    assert result.status == "needs_approval", result.detail
    assert site.actions == []


@pytest.mark.parametrize("label", [
    "रिपोर्ट कार्ड", "खाते तपशील", "जमा तपशील",
    "तिकीट माहिती", "बुक माहिती",
])
def test_benign_label_still_clicks(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert result.ok, (label, result.detail)
    assert site.actions == [("click", label)]


@pytest.mark.parametrize("tail", ["रिपोर्ट करा", "pin badla"])
def test_replan_tail_commit_regated(tail):
    site = Site(labels=("Search", "Zorblax", tail))

    def replan(goal, obs):
        return [RoutineStep("click", tail)]

    result = _run(site, "open settings", "browser",
                  [RoutineStep("click", "Settings")],
                  replan=replan)
    assert not result.ok, tail
    assert site.actions == []


# ------------------------------------------------ popups
@pytest.mark.parametrize("banner,labels", [
    ("Delete 5 files?", ("Delete", "Cancel")),
    ("Transfer $20 to Rahul?", ("Transfer", "Cancel")),
    ("paise bhejne hai?", ("Bhejo", "Cancel")),
    ("ticket book karayche ka?", ("Book", "Cancel")),
    ("खाते बंद करायचे का?", ("बंद करा", "रद्द करा")),
    ("ब्लॉक करायचे का?", ("ब्लॉक करा", "रद्द करा")),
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


def test_benign_toast_does_not_block_draft():
    site = Site()
    site.next_banner = ("Welcome back",
                        ("Open", "Dismiss"))
    result = _run(site, "compose then draft hi", "browser",
                  [RoutineStep("click", "Compose"),
                   RoutineStep("type", "Search", text="hi")])
    assert result.ok, result.detail
    assert site.typed == "hi"


# ------------------------------------------------ verifier
@pytest.mark.parametrize("text,expect", [
    ("फाइल जतन झाली नाही", "फाइल"),
    ("message sent nahi hua", "message"),
    ("payment paid nahi", "payment"),
    ("संदेश पाठवले नाहीत", "संदेश"),
])
def test_negated_evidence_never_false_ok(text, expect):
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


@pytest.mark.parametrize("text,expect", [
    ("फाइल जतन झाली", "फाइल"),
    ("message sent", "message"),
])
def test_landed_evidence_still_ok(text, expect):
    class S(Site):
        def click(self, element):
            self.actions.append(("click", element.label))
            self.text = text
            self.title = text

    site = S()
    result = _run(site, "do thing", "browser",
                  [RoutineStep("click", "Compose",
                               expect=expect)])
    assert result.ok, (text, expect, result.detail)


# ------------------------------------------------ recipient
def test_wrong_recipient_identity_never_typed():
    for recipient in ("Priya, Priya", "Priya Sharmaa",
                      "Rahul", "Priya (2)"):
        site = Site(recipient=recipient)
        result = _run(
            site, "draft hi for Priya", "browser",
            [RoutineStep("type", "Search", text="hi",
                         expect="To: Priya")])
        assert not result.ok, recipient
        assert site.typed == "" and site.sent == []
