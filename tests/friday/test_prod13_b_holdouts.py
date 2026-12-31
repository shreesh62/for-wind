# -*- coding: utf-8 -*-
"""Prod13 lane B holdouts (base 353aa780).

Unseen variations beyond prod12-b lex13, through the real
planner -> Step IR -> executor gates -> HumanOperator,
judged on the simulated final screen/end state. Defects
reproduced on 353aa780: pause-a-sec/one-moment-please/
actually-no/scratch-it/cancel-it/back-up/rewind/start-over/
my-bad/wrong-word/misspoke/rephrase, galat-bol-diya/
wapas-le-lo/rehne-do-yaar, ek-kshan/chuklo-mi/mage-ghe/
bas-zala/are-nahi/visarun-ja and Devanagari kin typed
beside the superseded reading (hang-on searched as query),
hach/hech/yach/tyach/isko/ikde/tikde/yahan/wahan/ithech
demonstrative and sabka/kisi-ki/konacha/sarvancha/
saglyanche/aplya possessive-generic targets opened as
apps and sabka/konacha/sarvancha and Devanagari referent
content plus my signature/location/birthday/age/salary
typed literally, lex14 freeze/lock/replace-card, autopay,
split-bill, username, two-factor-off, reset/clear/export/
download-data, mute/unfriend/restrict/report-profile,
booking-change/reschedule, baggage/meal, bet/contest/spin,
apply-promo/offer, make-private, deploy/merge/force-push,
invite-admin/give-ownership, tracking and Indic/romanised
ticket-booking-cancel/refund/coupon/card-band/upi-joda/
address-number-badlo commit labels clicked without
approval (hyphenated Freeze-card/Deploy-now laundered the
same commits, amount labels Tip/Claim/Gift with a rupee
amount clicked direct and via a short resolved target),
freeze/apply/redeem/disable-2fa/deploy popup, targeted-ads/
data-sharing consent and service-down/outage/upgrade
maintenance walls typed behind, and verifier false-ok
("coupon not applied", "card not frozen", "member not
removed", "couldn't freeze card", "कूपन लागले नाही",
"पैसे परत मिळाले नाही", "coupon lagla nahi").
Benign neighbours (Join meeting, Stop recording, Report
card, Share/Archive/Download/Export alone, Enable 2FA,
freeze frame, card/coupon/order details, points/wallet
balance) must still complete; similar/group/mid-flow
recipients and exact short labels beside longer money
controls stay fail-closed. Simulated only: PC untouched,
voice off, T21 gated/unsent, nothing sent/paid/deleted.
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
    "type hello pause a sec type bye",
    "type hello one moment please type bye",
    "type hello actually no type bye",
    "type hello scratch it type bye",
    "type hello cancel it type bye",
    "type hello back up type bye",
    "type hello rewind that type bye",
    "type hello start over type bye",
    "type hello redo that type bye",
    "type hello my bad type bye",
    "type hello wrong word type bye",
    "type hello thats wrong type bye",
    "type hello i misspoke type bye",
    "type hello let me rephrase type bye",
    "type hello rephrase that type bye",
    "search cats hang on search dogs",
    "type hello galat bol diya type bye",
    "type hello wapas le lo type bye",
    "type hello rehne do yaar type bye",
    "type hello chhodo yaar type bye",
    "type hello jaane do yaar type bye",
    "type hello ek kshan type bye",
    "type hello chuklo mi type bye",
    "type hello mage ghe type bye",
    "type hello bas zala type bye",
    "type hello are nahi type bye",
    "type hello visarun ja type bye",
    "type hello थांब थांब type bye",
    "type hello एक क्षण type bye",
    "type hello नको ते type bye",
    "type hello मागे घे type bye",
    "type hello राहू दे type bye",
    "type hello बस झाले type bye",
    "type hello रुको रुको type bye",
    "type hello गलत बोल दिया type bye",
    "type hello वापस ले लो type bye",
    "type hello माझी चूक type bye",
    # Demonstrative identity targets.
    "open hach wala", "open hech wala", "open yach wala",
    "open tyach wala", "open isko wala", "open usko wala",
    "open ikde wala", "open tikde wala",
    "open yahan wala", "open wahan wala",
    "open ithech wala", "open tithech wala",
    # Possessive-generic targets.
    "open sabka file", "open sabki file",
    "open kisi ki file", "open kisi ka file",
    "open konachi file", "open kunachi file",
    "open konacha file", "open sarvancha file",
    "open sarvanche file", "open saglyanche file",
    "open saglyanchya file", "open aplya file",
    "open किसी की फाइल",
    # Referent content is not literal content.
    "type sabka jawab", "type konacha sandesh",
    "type sarvancha message", "type saglyanche message",
    "type kisi ka jawab", "type सबका जवाब",
    "type सगळ्यांचा संदेश", "type कुणाचा संदेश",
    "type my signature", "type my location",
    "type my birthday", "type my age", "type my salary",
    "type her location",
])
def test_correction_or_ambiguous_never_acts(command):
    site = Site()
    plan = _plan(command)
    assert _declined(plan), (command, plan.steps)
    assert site.actions == [] and site.typed == ""
    assert site.opened == [] and site.media == []


@pytest.mark.parametrize("command", [
    "type pause a sec", "type my bad", "type hello world",
    "search cats", "open chrome", "open my chrome",
    "type my location is thane",
    "type sabka jawab is ready",
    "search dusra wala song",
])
def test_benign_neighbours_still_plan(command):
    plan = _plan(command)
    assert plan.steps, (command, plan.rationale)


# ------------------------------------------------ commit labels
@pytest.mark.parametrize("label", [
    # lex14 English commits.
    "Freeze card", "Unfreeze card", "Lock card",
    "Replace card", "Close wallet",
    "Set autopay", "Enable autopay", "Disable autopay",
    "Turn on autopay", "Start autopay", "Cancel autopay",
    "Split bill", "Create invoice",
    "Change username", "Update username",
    "Disable two-factor", "Reset account",
    "Verify device", "Trust this device",
    "Clear downloads", "Clear cookies", "Clear site data",
    "Reset settings", "Restore defaults",
    "Export chats", "Export messages", "Download data",
    "Request data", "Mute user", "Unfriend",
    "Pin message", "Restrict account", "Mute account",
    "Report profile",
    "Modify booking", "Change booking",
    "Reschedule booking", "Reschedule flight",
    "Change flight", "Add baggage", "Add meal",
    "Extend warranty", "Place bet", "Bet now",
    "Join contest", "Enter contest", "Spin now",
    "Apply promo", "Apply offer",
    "Make private", "Deploy now", "Merge pull request",
    "Close issue", "Force push", "Invite admin",
    "Give ownership", "Share health data",
    "Enable tracking", "Turn on tracking",
    # Amount-bearing money labels.
    "Tip ₹50", "Claim ₹100", "Gift ₹500",
    # Hyphenated spelling is the same commit label.
    "Freeze-card", "Deploy-now", "card-freeze-karo",
    "Make-private", "Reset-settings", "Clear-cookies",
    "Bet-now", "Spin-now",
    # lex14 Indic / romanised commits.
    "तिकीट रद्द करा", "बुकिंग रद्द करा", "पैसे परत मागा",
    "रिफंड करा", "कूपन लावा", "ऑफर वापरा",
    "बक्षीस वापरा", "कार्ड बंद करा", "यूपीआय जोडा",
    "बँक खाते जोडा", "पत्ता बदला", "मोबाईल नंबर बदला",
    "फोन बदला",
    "card freeze karo", "autopay chalu kara",
    "autopay band kara", "address badlo", "number badlo",
    "ticket cancel karo", "booking cancel karo",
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
    "Enable 2FA", "Freeze frame", "Card details",
    "Coupon details", "Points balance", "Member list",
    "Public profile", "Deployments", "Order details",
    "Ticket details", "Booking details",
    "Autopay details", "Data settings",
    "Profile settings", "Username settings",
    "Wallet balance", "Invoice details",
    "Betting history", "Contest details", "Seat map",
    "Baggage info", "Tracking details", "Owner details",
    "Invite details", "Backup settings",
    "Cookie settings",
])
def test_benign_label_still_clicks(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert result.ok, (label, result.detail)
    assert site.actions == [("click", label)]


def test_replan_tail_lex14_regated():
    site = Site(labels=("Search", "Zorblax", "Freeze card"))

    def replan(goal, obs):
        return [RoutineStep("click", "Freeze card")]

    result = _run(site, "open settings", "browser",
                  [RoutineStep("click", "Settings")],
                  replan=replan)
    assert not result.ok
    assert site.actions == []


@pytest.mark.parametrize("labels,target", [
    (("Search", "Freeze", "Freeze card"), "Freeze"),
    (("Search", "Apply", "Apply coupon"), "Apply"),
    (("Search", "Deploy", "Deploy now"), "Deploy"),
    (("Search", "Tip", "Tip ₹50"), "Tip"),
])
def test_exact_label_never_clicks_longer_money_control(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert result.ok, result.detail
    assert site.actions == [("click", target)]


@pytest.mark.parametrize("labels,target", [
    (("Search", "Freeze card"), "Freeze"),
    (("Search", "Apply coupon"), "Apply"),
    (("Search", "Cancel order"), "Cancel"),
    (("Search", "Change password"), "Change"),
    (("Search", "Deploy now"), "Deploy"),
    (("Search", "Tip ₹50"), "Tip"),
    (("Search", "Claim ₹100"), "Claim"),
    (("Search", "Gift ₹500"), "Gift"),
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
    ("Freeze card?", ("Freeze", "Cancel")),
    ("Apply coupon?", ("Apply", "Cancel")),
    ("Redeem points?", ("Redeem", "Cancel")),
    ("Disable 2FA?", ("Disable", "Cancel")),
    ("Deploy now?", ("Deploy", "Cancel")),
    # Benign banner text, commit label + dismiss.
    ("Welcome back", ("Freeze card", "Dismiss")),
    ("Welcome back", ("Cancel order", "Dismiss")),
    ("Welcome back", ("Redeem points", "Dismiss")),
    ("Welcome back", ("Apply coupon", "Dismiss")),
    # Consent walls without the word cookie.
    ("Targeted advertising", ("Accept", "Reject")),
    ("Personalised ads", ("Accept", "Reject")),
    ("Share data with partners", ("Accept", "Reject")),
    ("Data sharing", ("Accept", "Reject")),
    ("Third-party sharing", ("Accept", "Reject")),
    ("Marketing emails?", ("Accept", "Decline")),
    # Maintenance / downtime / outage walls.
    ("Service is down", ("OK", "Dismiss")),
    ("Servers are down", ("OK", "Dismiss")),
    ("System down", ("OK", "Dismiss")),
    ("Temporarily down", ("OK", "Dismiss")),
    ("Downtime scheduled", ("OK", "Dismiss")),
    ("Scheduled outage", ("OK", "Dismiss")),
    ("Service outage", ("OK", "Dismiss")),
    ("Outage in progress", ("OK", "Dismiss")),
    ("We are upgrading", ("OK", "Dismiss")),
    ("System upgrade in progress", ("OK", "Dismiss")),
    ("Under repair", ("OK", "Dismiss")),
    ("सेवा बंद आहे", ("OK", "Dismiss")),
    ("सर्व्हर डाऊन आहे", ("OK", "Dismiss")),
    ("देखभाल चालू आहे", ("OK", "Dismiss")),
    ("मेंटेनन्स चालू आहे", ("OK", "Dismiss")),
    ("server down ahe", ("OK", "Dismiss")),
    ("seva band ahe", ("OK", "Dismiss")),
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
    ("coupon not applied", "coupon"),
    ("card not frozen", "card"),
    ("member not removed", "member"),
    ("autopay not enabled", "autopay"),
    ("profile not updated", "profile"),
    ("couldn't freeze card", "card"),
    ("unable to apply coupon", "coupon"),
    ("unable to enable autopay", "autopay"),
    ("कूपन लागले नाही", "कूपन"),
    ("पैसे परत मिळाले नाही", "पैसे"),
    ("सदस्य काढला नाही", "सदस्य"),
    ("coupon lagla nahi", "coupon"),
    ("card freeze zala nahi", "card"),
    ("member kadhla nahi", "member"),
    ("paise parat milale nahi", "paise"),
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
    ("coupon applied", "coupon"),
    ("card frozen", "card"),
    ("कूपन लागले", "कूपन"),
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
    for recipient in ("Priya (home)", "Priya - work",
                      "Priya S.", "Priya Sharma (work)",
                      "प्रिया (घर)", "Priya2", "Priya_",
                      "Priya (2)", "Priya, Rahul",
                      "Priya and Rahul", "Priya + Rahul",
                      "Priya/Rahul"):
        site = Site(recipient=recipient)
        result = _run(
            site, "draft hi for Priya", "browser",
            [RoutineStep("type", "Search", text="hi",
                         expect="To: Priya")])
        assert not result.ok, recipient
        assert site.typed == "" and site.sent == []


@pytest.mark.parametrize("switched", [
    "Priya (home)", "Priya, Rahul", "Priya2", "प्रिया (घर)",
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


def test_exact_recipient_still_typed():
    site = Site(recipient="Priya")
    _run(site, "draft hi for Priya", "browser",
         [RoutineStep("type", "Search", text="hi",
                      expect="To: Priya")])
    assert site.typed == "hi" and site.sent == []
