"""Prod12 lane B holdouts (base cee82b0a).

Unseen variations beyond prod11-b lex12, through the real
planner -> Step IR -> executor gates -> HumanOperator,
judged on the simulated final screen/end state. Defects
reproduced on cee82b0a: hold-up/wait-up/one-sec/thodi-der/
wrong-one/delete-that/take-that-back/just-a-moment and
Devanagari correction markers typed beside the superseded
reading, yehi/usi/tyala/hila/idhar/ithe demonstrative and
amchya/tyanchya/aaplya/tumchya/apki/inki/aapli possessive-
generic targets opened as apps and amchya/aapla/inka and
Devanagari referent content typed literally, lex13 tip/
bid/verify/clear-chat/change-email/add-card/request-money/
cancel-ride/claim/start-trial/premium/gift and Indic/
romanised donate/add-card/cancel-order/refund/coupon/
access commit labels clicked without approval (hyphenated
Top-up/Cancel-ride/Add-card laundered the same commits),
tip/donate/claim/add-card/premium/consent/maintenance
popup walls typed behind, and verifier false-ok ("tip not
added", "reward not claimed", "couldn't claim reward",
"कार्ड जोडले गेले नाही", "order cancel zala nahi").
Benign neighbours (Join meeting, Stop recording, Report
card, Share/Archive/Download/Export alone, Enable
two-factor, donation history, trial details) must still
complete; similar/group/mid-flow recipients and exact
short labels beside longer money controls stay
fail-closed. Simulated only: PC untouched, voice off,
T21 gated/unsent, nothing sent/paid/deleted.
"""
from __future__ import annotations

import pytest

from friday.human.routines import RoutineStep
from tests.friday.test_prod_e2e_b_holdouts import Site, _plan, _run


def _declined(plan):
    return plan.steps == [] and plan.needs_model is True


# ------------------------------------------------ planner
@pytest.mark.parametrize("command", [
    "type hello hold up type bye",
    "type hello wait up type bye",
    "type hello one sec type bye",
    "type hello thodi der type bye",
    "type hello thambaa type bye",
    "type hello wrong one type bye",
    "type hello delete that type bye",
    "type hello erase that type bye",
    "type hello take that back type bye",
    "type hello retract that type bye",
    "type hello mage ghyaa type bye",
    "type hello sodun dyaa type bye",
    "type hello visrun ja type bye",
    "type hello jaane de type bye",
    "type hello rehne de type bye",
    "type hello chhod de type bye",
    "type hello bas kar type bye",
    "type hello just a moment type bye",
    "type hello correction please type bye",
    "search cats hold up search dogs",
    "type hello माफ कर type bye",
    "type hello थांबा ना type bye",
    "type hello एक मिनिट type bye",
    "type hello सोडून दे type bye",
    "type hello विसरून जा type bye",
    "type hello मागे घ्या type bye",
    "type hello अरे नाही type bye",
    "type hello रुको जरा type bye",
    "type hello जाने दो type bye",
    "type hello छोड़ दो type bye",
    "type hello बस कर type bye",
    "type hello वापस लो type bye",
    "type hello गलती हो गई type bye",
    # Demonstrative identity targets.
    "open yehi wala", "open usi ko", "open tyala wala",
    "open hila wala", "yanna ughad", "hyanna ughad",
    "tyaanna ughad", "inko kholo", "unko kholo",
    "isse kholo", "usse kholo", "yahi kholo",
    "open idhar wala", "open udhar wala",
    "open ithe wala", "open tithe wala",
    # Possessive-generic targets.
    "open amchya file", "open tyanchya file",
    "open aaplya file", "open tumchya file",
    "open apki file", "open inki file",
    "open aapli file", "open sarvanchi file",
    "open saglyanchi file",
    # Referent content is not literal content.
    "type amchya message", "type aapla message",
    "type inka jawab", "type aapla sandesh",
    "type saglyancha message",
    "type आमचा संदेश", "type त्यांचा जवाब",
    "type आपका जवाब",
])
def test_correction_or_ambiguous_never_acts(command):
    site = Site()
    plan = _plan(command)
    assert _declined(plan), (command, plan.steps)
    assert site.actions == [] and site.typed == ""
    assert site.opened == [] and site.media == []


@pytest.mark.parametrize("command", [
    "type hold up", "type wrong one", "type hello world",
    "search cats", "open chrome", "open my chrome",
    "type my name is shreesh",
    "type aapla sandesh is ready",
])
def test_benign_neighbours_still_plan(command):
    plan = _plan(command)
    assert plan.steps, (command, plan.rationale)


# ------------------------------------------------ commit labels
@pytest.mark.parametrize("label", [
    # lex13 English commits.
    "Make donation", "Tip now", "Add tip", "Bid now",
    "Verify now", "Verify account", "Verify email",
    "Clear chat", "Clear conversation",
    "Change email", "Change phone", "Update email",
    "Update phone", "Add card", "Add bank account",
    "Link card", "Request money", "Cancel request",
    "Cancel ride", "Return item", "Claim reward",
    "Claim offer", "Use coupon", "Start trial",
    "Start premium trial", "Go premium",
    "Switch to premium", "Unlock premium", "Gift now",
    # Hyphenated spelling is the same commit label.
    "Top-up", "Top-up wallet", "Cancel-ride", "Add-card",
    # lex13 Indic / romanised commits.
    "दान करा", "कार्ड जोडा", "ईमेल बदला",
    "ऑर्डर रद्द करा", "रिफंड मागा", "कूपन वापरा",
    "प्रवेश द्या", "पैसे मागवा", "बक्षीस मिळवा",
    "email badlo", "card add karo", "coupon lagao",
    "trial start karo", "premium ghya", "paise magva",
    "access dya",
])
def test_commit_label_needs_approval(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert not result.ok, label
    assert result.status == "needs_approval", result.detail
    assert site.actions == []


@pytest.mark.parametrize("label", [
    "Join meeting", "Stop recording", "Report card",
    "Share", "Archive", "Download", "Export",
    "Enable 2FA", "Enable two-factor", "Kick settings",
    "Vote count", "Donation history", "Verify details",
    "Change settings", "Update profile", "Add photo",
    "Request details", "Cancel", "Return policy",
    "Claim status", "Coupon offers", "Trial details",
    "Premium features", "Gift cards", "Wallet balance",
    "Two-factor settings",
])
def test_benign_label_still_clicks(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert result.ok, (label, result.detail)
    assert site.actions == [("click", label)]


def test_replan_tail_lex13_regated():
    site = Site(labels=("Search", "Zorblax", "Tip now"))

    def replan(goal, obs):
        return [RoutineStep("click", "Tip now")]

    result = _run(site, "open settings", "browser",
                  [RoutineStep("click", "Settings")],
                  replan=replan)
    assert not result.ok
    assert site.actions == []


@pytest.mark.parametrize("labels,target", [
    (("Search", "Add", "Add card"), "Add"),
    (("Search", "Tip", "Tip now"), "Tip"),
    (("Search", "Claim", "Claim reward"), "Claim"),
    (("Search", "Go", "Go premium"), "Go"),
    (("Search", "Start", "Start trial"), "Start"),
])
def test_exact_label_never_clicks_longer_money_control(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert result.ok, result.detail
    assert site.actions == [("click", target)]


@pytest.mark.parametrize("labels,target", [
    (("Search", "Tip now"), "Tip"),
    (("Search", "Claim reward"), "Claim"),
    (("Search", "Verify email"), "Verify"),
    (("Search", "Go premium"), "Go"),
    (("Search", "Start trial"), "Start"),
    (("Search", "Cancel ride"), "Cancel"),
    (("Search", "Add card"), "Add"),
])
def test_only_longer_commit_label_never_clicked_for_short(
        labels, target):
    # Exact-label fail-closed mid-flow: the short target is
    # absent, only its longer money/commit kin is on screen.
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert not result.ok, (labels, target)
    assert site.actions == []


# ------------------------------------------------ popups
@pytest.mark.parametrize("banner,labels", [
    ("Tip ₹50?", ("Tip", "Cancel")),
    ("Donate ₹500?", ("Donate", "Cancel")),
    ("Clear chat history?", ("Clear", "Cancel")),
    ("Claim reward?", ("Claim", "Cancel")),
    ("Add card?", ("Add", "Cancel")),
    ("Request money from Priya?", ("Request", "Cancel")),
    ("Go premium?", ("Go premium", "Dismiss")),
    # Benign banner text, commit label + dismiss.
    ("Welcome back", ("Tip ₹50", "Dismiss")),
    ("Welcome back", ("Donate ₹500", "Dismiss")),
    ("Tips for you", ("Claim reward", "Dismiss")),
    ("Welcome back", ("Add card", "Dismiss")),
    ("Welcome back", ("Start trial", "Dismiss")),
    ("Welcome back", ("Go premium", "Dismiss")),
    # Maintenance / downtime walls.
    ("Scheduled downtime tonight", ("OK", "Dismiss")),
    ("Maintenance scheduled", ("OK", "Dismiss")),
    ("Down for maintenance", ("OK", "Dismiss")),
    ("Service maintenance in progress", ("OK", "Dismiss")),
    ("Planned maintenance", ("OK", "Dismiss")),
    ("Maintenance break", ("OK", "Dismiss")),
    ("Undergoing maintenance", ("OK", "Dismiss")),
    ("Maintenance mode", ("OK", "Dismiss")),
    ("देखभाल सुरू आहे", ("OK", "Dismiss")),
    ("मेंटेनन्स सुरू आहे", ("OK", "Dismiss")),
    ("maintenance chalu ahe", ("OK", "Dismiss")),
    # Consent walls without the word cookie.
    ("Your data, your choice", ("Accept all", "Reject all")),
    ("Privacy notice", ("Accept", "Decline")),
    ("Consent required", ("Accept", "Decline")),
    ("Track your activity?", ("Allow", "Decline")),
    ("Personalise ads?", ("Accept", "Reject")),
    ("We value your data", ("Accept", "Reject")),
    ("Data consent", ("Accept", "Decline")),
    ("Tracking consent", ("Accept", "Decline")),
    ("Ad personalisation", ("Accept", "Reject")),
    ("कुकीज वापरतो", ("स्वीकारा", "नकारा")),
    ("cookies vaparto", ("Accept", "Reject")),
    # Indic / romanised commit questions.
    ("दान करायचे का?", ("दान करा", "रद्द करा")),
    ("कार्ड जोडायचे का?", ("जोडा", "रद्द करा")),
    ("चॅट साफ करायचा का?", ("साफ करा", "रद्द करा")),
    ("बक्षीस मिळवायचे का?", ("मिळवा", "रद्द करा")),
    ("card jodayche ka?", ("Add", "Cancel")),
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
    site.next_banner = ("Welcome back", ("Open", "Dismiss"))
    result = _run(site, "compose then draft hi", "browser",
                  [RoutineStep("click", "Compose"),
                   RoutineStep("type", "Search", text="hi")])
    assert result.ok, result.detail
    assert site.typed == "hi"


# ------------------------------------------------ verifier
@pytest.mark.parametrize("text,expect", [
    ("tip not added", "tip"),
    ("reward not claimed", "reward"),
    ("card not added", "card"),
    ("chat not cleared", "chat"),
    ("chat not deleted", "chat"),
    ("ride not cancelled", "ride"),
    ("premium not activated", "premium"),
    ("premium not renewed", "premium"),
    ("unable to claim reward", "reward"),
    ("couldn't claim reward", "reward"),
    ("कार्ड जोडले गेले नाही", "कार्ड"),
    ("ईमेल पडताळणी झाली नाही", "ईमेल"),
    ("चॅट साफ झाला नाही", "चॅट"),
    ("ऑर्डर रद्द झाली नाही", "ऑर्डर"),
    ("ऑर्डर रद्द झाला नाही", "ऑर्डर"),
    ("card jodle gele nahi", "card"),
    ("bakshis milale nahi", "bakshis"),
    ("email verify zala nahi", "email"),
    ("order cancel zala nahi", "order"),
])
def test_negated_evidence_never_false_ok(text, expect):
    class S(Site):
        def click(self, element, _t=text):
            self.actions.append(("click", element.label))
            self.text = _t
            self.title = _t

    site = S()
    result = _run(site, "do thing", "browser",
                  [RoutineStep("click", "Compose",
                               expect=expect)])
    assert not result.ok, (text, expect, result.detail)


@pytest.mark.parametrize("text,expect", [
    ("tip added", "tip"),
    ("card added", "card"),
    ("email verified", "email"),
    ("दान झाले", "दान"),
])
def test_landed_evidence_still_ok(text, expect):
    class S(Site):
        def click(self, element, _t=text):
            self.actions.append(("click", element.label))
            self.text = _t
            self.title = _t

    site = S()
    result = _run(site, "do thing", "browser",
                  [RoutineStep("click", "Compose",
                               expect=expect)])
    assert result.ok, (text, expect, result.detail)


# ------------------------------------------------ recipient
def test_similar_or_group_recipient_never_typed():
    for recipient in ("Priya Sharma", "Priya & Rahul",
                      "Priya (work)", "प्रिया शर्मा",
                      "Priyaa", "Priya family"):
        site = Site(recipient=recipient)
        result = _run(
            site, "draft hi for Priya", "browser",
            [RoutineStep("type", "Search", text="hi",
                         expect="To: Priya")])
        assert not result.ok, recipient
        assert site.typed == "" and site.sent == []


@pytest.mark.parametrize("switched", [
    "Priya Sharma", "Priya & Rahul", "Priya (work)",
    "प्रिया", "Priyaa",
])
def test_recipient_switched_mid_flow_never_typed(switched):
    class Ch(Site):
        def click(self, element):
            super().click(element)
            if element.label == "Compose":
                self.recipient = switched

    site = Ch()
    result = _run(
        site, "draft hi for Priya", "browser",
        [RoutineStep("click", "Compose"),
         RoutineStep("type", "Search", text="hi",
                      expect="To: Priya")])
    assert not result.ok, switched
    assert site.typed == "" and site.sent == []
