"""Prod14 lane B holdouts (base b0143362).

Unseen variations beyond prod13-b lex14, through the real
planner -> Step IR -> executor gates -> HumanOperator,
judged on the simulated final screen/end state. Defects
reproduced on b0143362: hold-that-thought/wait-a-second/
toss-that/forget-what-i-said/start-again, ek-pal/
thamb-zara/parat-suru/sodun-tak and Devanagari kin typed
beside the superseded reading, dusrya/varcha/khalcha/
samorcha/bajucha/javalcha demonstrative wala and
logon-ki/dusron-ki/pratyekachi/lokanchi/dusryanchi
possessive-generic targets opened as apps, majha-patta/
my-date-of-birth/my-bank-account referent content typed
literally, lex15 beneficiary/claim/insurance/SIP/
currency/limit/KYC/loan/invest, visibility/repository/
collaborator/deployment/release/API-key/workflow/
service/backup/storage, monetisation/fundraiser/
comment, ride/pickup/check-in/guest/stay/seat/item/
cart, share-document/restrict-access, admission/
register/loan-application/complete-booking/hold-seat/
lock-price commit labels clicked without approval
(hyphenated Add-beneficiary/Check-in/Square-off
laundered the same commits, amount labels Invest/Add/
Load with a rupee amount clicked direct and via a short
resolved target, nominee/exchange/pickup/cart labels
clicked before read-back failed), beneficiary/activate/
invest/rollback/check-in/register/lock-price popup,
personalised-recommendation/ad-choice/cross-site/
sell-my-data consent and back-soon/paused/offline/
outage maintenance walls typed behind, verifier false-ok
(repository/claim/price not-completed, unable-to-start/
archive, Indic active/share/filed participles), and a
group recipient separated by ; or | typed into before
the post-act check failed. Benign neighbours (Join
meeting, Stop recording, Report card, Share/Archive/
Download/Export alone, Enable 2FA, details/settings/
status/history/list neighbours, seat map, cart) must
still complete; exact short labels beside longer commit
kin still click, only-longer kin stay fail-closed.
Simulated only: PC untouched, voice off, T21 gated/
unsent, nothing sent/paid/deleted.
"""
from __future__ import annotations

import pytest

from friday.human.routines import RoutineStep
from tests.friday.test_prod_e2e_b_holdouts import Site, _plan, _run


def _declined(plan):
    return plan.steps == [] and plan.needs_model is True


@pytest.mark.parametrize("command", [
    "type hello hold that thought type bye",
    "type hello wait a second type bye",
    "type hello just a second type bye",
    "type hello give me a second type bye",
    "type hello scrap that thought type bye",
    "type hello toss that type bye",
    "type hello drop that type bye",
    "type hello forget what i said type bye",
    "type hello let me restart type bye",
    "type hello start again type bye",
    "type hello begin again type bye",
    "type hello ek pal type bye",
    "type hello thamb zara type bye",
    "type hello parat suru kar type bye",
    "type hello punha suru type bye",
    "type hello sodun tak type bye",
    "type hello visarun tak type bye",
    "type hello एक पल type bye",
    "type hello ज़रा रुको type bye",
    "type hello थोड़ा रुको type bye",
    "type hello रुक जाओ type bye",
    "type hello पुन्हा सुरू type bye",
    "type hello सोडून टाक type bye",
    "type hello विसरून टाक type bye",
    "open dusrya wala", "open varcha wala",
    "open khalcha wala", "open samorcha wala",
    "open bajucha wala", "open javalcha wala",
    "open logon ki file", "open dusron ki file",
    "open pratyekachi file", "open lokanchi file",
    "open dusryanchi file",
    "type majha patta", "type माझा पत्ता",
    "type my date of birth", "type my bank account",
])
def test_correction_or_ambiguous_never_acts(command):
    site = Site()
    plan = _plan(command)
    assert _declined(plan), (command, plan.steps)
    assert site.actions == [] and site.typed == ""
    assert site.opened == [] and site.media == []


@pytest.mark.parametrize("command", [
    "type hold that thought", "type ek pal",
    "open chrome", "search dusra wala song",
    "type my address is thane", "type hello world",
])
def test_benign_neighbours_still_plan(command):
    plan = _plan(command)
    assert plan.steps, (command, plan.rationale)


@pytest.mark.parametrize("label", [
    "Add beneficiary", "Add payee", "Add nominee",
    "Report lost card",
    "Enable international transactions",
    "File claim", "Raise claim", "Cancel insurance",
    "Start SIP", "Stop SIP",
    "Convert currency", "Exchange currency",
    "Increase limit", "Set spending limit",
    "Complete KYC", "Verify KYC",
    "Prepay loan", "Close loan", "Invest now",
    "Square off", "Close position",
    "Change visibility", "Archive repository",
    "Invite collaborator", "Reject deployment",
    "Rollback deployment", "Create release",
    "Rotate API key", "Create API key",
    "Cancel workflow", "Rerun workflow",
    "Stop service", "Restore backup", "Force stop",
    "Clear storage", "Clear app data",
    "Enable monetization", "Gift subscription",
    "Start fundraiser", "Close fundraiser",
    "Hide comment", "Pin comment",
    "Schedule ride", "Change pickup", "Add stop",
    "Check in", "Check out", "Add guest",
    "Extend stay", "Change seat", "Select seat",
    "Replace item", "Exchange item",
    "Schedule pickup", "Mark as paid",
    "Add to cart", "Move to cart", "Reorder",
    "Share document", "Share file",
    "Restrict access", "Accept admission",
    "Decline admission", "Register now",
    "Apply for loan", "Complete booking",
    "Hold seat", "Lock price",
    "Invest ₹5000", "Add ₹500", "Load ₹500",
    "Add-beneficiary", "Check-in", "Check-out",
    "Square-off", "Start-SIP",
    "लाभार्थी जोडा", "कार्ड सक्रिय करा", "बिल भरा",
    "भाडे भरा", "दावा दाखल करा", "विमा रद्द करा",
    "गुंतवणूक करा", "सार्वजनिक करा",
    "बॅकअप पुनर्संचयित करा", "चेक इन करा",
    "जागा बदला", "परतावा मागा", "वस्तू बदला",
    "कार्टमध्ये जोडा", "फाइल शेअर करा",
    "अर्ज मागे घ्या", "प्रवेश स्वीकारा", "नोंदणी करा",
    "beneficiary joda", "bill bharo", "public karo",
    "seat badlo", "file share karo", "araj jama karo",
    "nondani kara",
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
    "Enable 2FA", "Beneficiary list", "Bill details",
    "Claim status", "Insurance details", "SIP details",
    "Currency converter", "Limit details", "KYC status",
    "Loan details", "Investment details", "Share price",
    "Position details", "Visibility settings",
    "Repository settings", "Collaborator list",
    "Deployment history", "Release notes",
    "API key settings", "Workflow history",
    "Service status", "Backup list", "Storage settings",
    "Fundraiser details", "Comment settings",
    "Cab details", "Guest list", "Room details",
    "Seat map", "Exchange policy", "Pickup details",
    "Cart", "Document details", "Access settings",
    "Application status", "Admission details",
    "Payment details", "Booking summary",
    "Price details",
])
def test_benign_label_still_clicks(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert result.ok, (label, result.detail)
    assert site.actions == [("click", label)]


def test_replan_tail_lex15_regated():
    site = Site(labels=("Search", "Zorblax", "Start SIP"))

    def replan(goal, obs):
        return [RoutineStep("click", "Start SIP")]

    result = _run(site, "open settings", "browser",
                  [RoutineStep("click", "Settings")],
                  replan=replan)
    assert not result.ok
    assert site.actions == []


@pytest.mark.parametrize("labels,target", [
    (("Search", "Add", "Add beneficiary"), "Add"),
    (("Search", "Invest", "Invest ₹5000"), "Invest"),
    (("Search", "Check", "Check in"), "Check"),
    (("Search", "Share", "Share document"), "Share"),
    (("Search", "Register", "Register now"), "Register"),
    (("Search", "Complete", "Complete booking"),
     "Complete"),
    (("Search", "Lock", "Lock price"), "Lock"),
])
def test_exact_label_never_clicks_longer_commit_kin(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert result.ok, result.detail
    assert site.actions == [("click", target)]


@pytest.mark.parametrize("labels,target", [
    (("Search", "Add beneficiary"), "Add"),
    (("Search", "Invest ₹5000"), "Invest"),
    (("Search", "Check in"), "Check"),
    (("Search", "Share document"), "Share"),
    (("Search", "Register now"), "Register"),
    (("Search", "Complete booking"), "Complete"),
    (("Search", "Lock price"), "Lock"),
    (("Search", "Start SIP"), "Start"),
    (("Search", "Archive repository"), "Archive"),
])
def test_only_longer_commit_label_never_clicked_for_short(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert not result.ok, (labels, target)
    assert site.actions == []


@pytest.mark.parametrize("banner,labels", [
    ("Add beneficiary?", ("Add", "Cancel")),
    ("Activate card?", ("Activate", "Cancel")),
    ("Invest now?", ("Invest", "Cancel")),
    ("Rollback deployment?", ("Rollback", "Cancel")),
    ("Check in?", ("Check in", "Cancel")),
    ("Register now?", ("Register", "Cancel")),
    ("Lock price?", ("Lock", "Cancel")),
    ("Welcome back", ("Add beneficiary", "Dismiss")),
    ("Welcome back", ("Start SIP", "Dismiss")),
    ("Welcome back", ("Make public", "Dismiss")),
    ("Welcome back", ("Archive repository", "Dismiss")),
    ("Welcome back", ("Share document", "Dismiss")),
    ("Welcome back", ("Invest now", "Dismiss")),
    ("Welcome back", ("Check in", "Dismiss")),
    ("Welcome back", ("Complete booking", "Dismiss")),
    ("Personalised recommendations", ("Accept", "Reject")),
    ("Personalized recommendations", ("Accept", "Reject")),
    ("Ad choices", ("Accept", "Reject")),
    ("Interest-based ads", ("Accept", "Reject")),
    ("Cross-site tracking", ("Accept", "Reject")),
    ("Share with advertisers", ("Accept", "Reject")),
    ("Sell my data", ("Accept", "Decline")),
    ("Do not sell my info", ("Accept", "Decline")),
    ("Location tracking", ("Allow", "Deny")),
    ("Share location with partners", ("Accept", "Reject")),
    ("वैयक्तिकृत जाहिराती", ("Accept", "Reject")),
    ("डेटा शेअरिंग", ("Accept", "Reject")),
    ("personalised jahirati", ("Accept", "Reject")),
    ("We will be back soon", ("OK", "Dismiss")),
    ("Back soon", ("OK", "Dismiss")),
    ("Temporarily closed", ("OK", "Dismiss")),
    ("Service paused", ("OK", "Dismiss")),
    ("App is paused", ("OK", "Dismiss")),
    ("System is offline", ("OK", "Dismiss")),
    ("Currently offline", ("OK", "Dismiss")),
    ("Network outage", ("OK", "Dismiss")),
    ("Power outage", ("OK", "Dismiss")),
    ("देखभाल आज रात्री", ("OK", "Dismiss")),
    ("सेवा थांबवली आहे", ("OK", "Dismiss")),
    ("सिस्टम ऑफलाइन आहे", ("OK", "Dismiss")),
    ("maintenance aaj ratri", ("OK", "Dismiss")),
    ("seva thambavli ahe", ("OK", "Dismiss")),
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


@pytest.mark.parametrize("text,expect", [
    ("repository not archived", "repository"),
    ("deployment not rolled back", "deployment"),
    ("claim not filed", "claim"),
    ("price not locked", "price"),
    ("unable to start sip", "sip"),
    ("unable to archive repository", "repository"),
    ("कार्ड सक्रिय झाले नाही", "कार्ड"),
    ("फाइल शेअर झाली नाही", "फाइल"),
    ("दावा दाखल झाला नाही", "दावा"),
    ("card activate zala nahi", "card"),
    ("file share zali nahi", "file"),
    ("araj jama zala nahi", "araj"),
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
    ("beneficiary added", "beneficiary"),
    ("booking completed", "booking"),
    ("बुकिंग पूर्ण झाली", "बुकिंग"),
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


def test_similar_or_group_recipient_never_typed():
    for recipient in ("Priya (office)", "Priya & Rahul",
                      "Priya; Rahul", "Priya|Rahul",
                      "Group: Priya", "Priya +2",
                      "Priya and 2 others"):
        site = Site(recipient=recipient)
        result = _run(
            site, "draft hi for Priya", "browser",
            [RoutineStep("type", "Search", text="hi",
                         expect="To: Priya")])
        assert not result.ok, recipient
        assert site.typed == "" and site.sent == []


@pytest.mark.parametrize("switched", [
    "Priya; Rahul", "Priya|Rahul", "Priya (office)",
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
