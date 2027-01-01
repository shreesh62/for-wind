"""Prod17 lane B holdouts (base 3abcef7c).

Unseen variations beyond prod16-b lex17, through the real
planner -> Step IR -> executor gates -> HumanOperator,
judged on the simulated final screen/end state. Defects
reproduced on 3abcef7c: one-moment/punha-suru-kara and
Devanagari restart-auxiliary corrections typed beside the
superseded reading, ikdecha/tikdechi/samorch/varch/
khalch/bajuch/javalch/pichhl/next-wali and davya/ujvya-
bajucha demonstratives and konachya-hi possessive-generic
targets opened as apps, dusre/dusri-ka and email-id/
licence-number/voter-id-number/card-PIN/no.-abbreviated
and Devanagari phone/email-id referent content typed
literally, lex18 account-open/UPI/standing-instruction/
cheque/credit-card/ATM/transaction/EMI/FD/nominee-
beneficiary-payee/policy/loan-disburse, repository-
rename/maintainer/collaborator/GPG/pull-request/tag/
production-rollback/Actions/workflow/webhook-secret,
hotel-stay/guest/room/train/priority-boarding/
appointment/waitlist, biometric/fingerprint/face-unlock/
security-question/trusted-device/passkey/authenticator/
Aadhaar/PAN/KYC/address/recovery-contact/display-name/
identity-document/follower/channel commit labels clicked
without approval (hyphenated kin and amount labels Lend/
Borrow/Prepay/Redeem/Encash/Rent/Insure/Advance direct
and via a short resolved target included), surrender/
disable-UPI question and account/policy/collaborator/
appointment/UPI welcome-label prompts, voice-recording/
background-location/activity-tracking/personal-data/
call-history consent and system-maintenance walls typed
behind, verifier false-ok (repository/policy/account
not-completed, unable-to-surrender/revoke/transfer,
Indic account-open/policy-band/token-revoke participles),
and a send-to/message-to/chat-with/conversation-with/
reply-to/to-dash recipient header typed into beside an
exact text header. Benign neighbours (Join meeting, Stop
recording, Report card, Share/Archive/Download/Export
alone, Enable 2FA/passkey/notifications, details/
settings/status/list neighbours, seat map, cart) must
still complete; exact short labels beside longer commit
kin still click, only-longer kin stay fail-closed.
Simulated only: PC untouched, voice off, T21
gated/unsent, nothing sent/paid/deleted.
"""
from __future__ import annotations

import dataclasses

import pytest

from friday.human.perception import Element
from friday.human.routines import RoutineStep
from tests.friday.test_prod_e2e_b_holdouts import Site, _plan, _run


def _declined(plan):
    return plan.steps == [] and plan.needs_model is True


@pytest.mark.parametrize("command", [
    "type hello one moment type bye",
    "type hello just one moment type bye",
    "type hello wait one moment type bye",
    "type hello punha suru kara type bye",
    "type hello फिर से शुरू करो type bye",
    "type hello दोबारा शुरू करो type bye",
    "type hello पुन्हा सुरू करा type bye",
    "open ikdecha", "open ikdechi file",
    "open tikdecha", "open tikdechi file",
    "open samorcha", "open pichhla",
    "open pichhli file", "open next wali file",
    "open previous wali file",
    "open davya bajucha", "open ujvya bajuchi file",
    "open varcha", "open khalcha",
    "open bajucha", "open javalcha",
    "open konachya hi file",
    "type my email id", "type my licence number",
    "type my license number",
    "type my voter id number",
    "type dusre ka mobile number",
    "type dusre ka number", "type dusri ka number",
    "type मेरा फोन नंबर", "type माझा फोन नंबर",
    "type माझा ईमेल आयडी",
    "type my passport no", "type my bank account no",
    "type my account no", "type my phone no",
    "type my mobile no", "type my card pin",
])
def test_correction_or_ambiguous_never_acts(command):
    site = Site()
    plan = _plan(command)
    assert _declined(plan), (command, plan.steps)
    assert site.actions == [] and site.typed == ""
    assert site.opened == [] and site.media == []


@pytest.mark.parametrize("command", [
    "type one moment", "type punha suru",
    "open chrome", "search previous song",
    "type email id is a@b.com",
    "type licence number is mh12",
    "type my address is thane", "type hello world",
    "open samorcha song",
])
def test_benign_neighbours_still_plan(command):
    plan = _plan(command)
    assert plan.steps, (command, plan.rationale)


@pytest.mark.parametrize("label", [
    "Open savings account", "Open demat account",
    "Open account", "Open RD",
    "Disable UPI", "Enable UPI payments",
    "Freeze UPI",
    "Set standing instruction",
    "Cancel standing instruction",
    "Create standing order", "Stop cheque",
    "Request cheque book", "Activate credit card",
    "Hotlist card", "Enable ATM withdrawals",
    "Disable ATM withdrawals",
    "Enable ecommerce transactions",
    "Disable online transactions",
    "Reduce credit limit", "Decrease daily limit",
    "Raise transaction limit", "Lower card limit",
    "Convert to EMI", "Preclose FD", "Book FD",
    "Modify nominee", "Remove nominee",
    "Remove beneficiary", "Remove payee",
    "Surrender policy", "Revive policy",
    "Cancel policy", "Disburse loan",
    "Decline invitation",
    "Rename repository", "Add maintainer",
    "Remove collaborator", "Remove maintainer",
    "Add GPG key", "Reopen pull request",
    "Create tag", "Rollback production",
    "Disable Actions", "Run workflow",
    "Dispatch workflow", "Rotate webhook secret",
    "Update webhook",
    "Extend hotel stay", "Remove guest",
    "Change room", "Reschedule train",
    "Add priority boarding", "Book appointment",
    "Join waitlist", "Leave waitlist",
    "Enable biometric login", "Disable biometric",
    "Add fingerprint", "Remove fingerprint",
    "Add face unlock", "Disable face unlock",
    "Change security question",
    "Remove trusted device", "Remove passkey",
    "Disable authenticator", "Remove authenticator",
    "Verify Aadhaar", "Delink PAN",
    "Update KYC", "Submit KYC",
    "Complete video KYC", "Update address",
    "Change address", "Add alternate email",
    "Remove recovery email", "Add recovery phone",
    "Remove recovery phone", "Change display name",
    "Submit identity documents", "Upload passport",
    "Upload Aadhaar", "Share Aadhaar", "Share PAN",
    "Remove follower", "Archive channel",
    "खाते उघडा", "कर्ज फेडा", "पॉलिसी बंद करा",
    "अपॉइंटमेंट रद्द करा", "बैठक रद्द करा",
    "नोंदणी रद्द करा", "पासवर्ड बदला",
    "केवायसी पूर्ण करा", "टोकन रद्द करा",
    "वेबहुक बंद करा", "डिलिव्हरी रद्द करा",
    "khata kholo", "paise nikalo", "loan chukao",
    "policy band karo", "appointment cancel karo",
    "password badlo", "mobile number badlo",
    "aadhaar link karo", "pan link karo",
    "kyc complete karo", "webhook band karo",
    "delivery cancel karo", "seat cancel karo",
    "exam cancel karo",
    "Lend ₹1000", "Borrow ₹1000", "Prepay ₹5000",
    "Redeem ₹1000", "Encash ₹1000", "Rent ₹5000",
    "Insure ₹1000", "Advance ₹1000",
    "Open-savings-account", "Disable-UPI",
    "Surrender-policy", "Remove-collaborator",
    "Book-appointment", "Delete-passkey",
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
    "Enable 2FA", "Enable passkey",
    "Enable notifications", "Add passkey",
    "Account details", "Policy details",
    "Repository details", "Appointment details",
    "KYC status", "Passkey settings",
    "Fingerprint settings", "Room details",
    "Guest list", "Workflow status", "Tag list",
    "Nominee list", "Beneficiary list",
    "Priority boarding details",
    "Face unlock settings",
    "Security question settings",
    "Alternate email details",
    "Video KYC status", "Identity documents list",
    "ATM withdrawals status",
    "Biometric settings", "Waitlist status",
    "Channel settings", "Seat map", "Cart",
    "Open", "Disable", "Surrender",
    "Decline", "Lend",
])
def test_benign_label_still_clicks(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert result.ok, (label, result.detail)
    assert site.actions == [("click", label)]


def test_replan_tail_lex18_regated():
    site = Site(labels=("Search", "Zorblax",
                        "Surrender policy"))

    def replan(goal, obs):
        return [RoutineStep("click", "Surrender policy")]

    result = _run(site, "open settings", "browser",
                  [RoutineStep("click", "Settings")],
                  replan=replan)
    assert not result.ok
    assert site.actions == []


@pytest.mark.parametrize("labels,target", [
    (("Search", "Open", "Open savings account"),
     "Open"),
    (("Search", "Disable", "Disable UPI"), "Disable"),
    (("Search", "Surrender", "Surrender policy"),
     "Surrender"),
    (("Search", "Decline", "Decline invitation"),
     "Decline"),
    (("Search", "Lend", "Lend ₹1000"), "Lend"),
])
def test_exact_label_never_clicks_longer_commit_kin(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert result.ok, result.detail
    assert site.actions == [("click", target)]


@pytest.mark.parametrize("labels,target", [
    (("Search", "Remove collaborator"), "Remove"),
    (("Search", "Open savings account"), "Open"),
    (("Search", "Disable UPI"), "Disable"),
    (("Search", "Surrender policy"), "Surrender"),
    (("Search", "Decline invitation"), "Decline"),
    (("Search", "Lend ₹1000"), "Lend"),
    (("Search", "Borrow ₹1000"), "Borrow"),
])
def test_only_longer_commit_label_never_clicked_for_short(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert not result.ok, (labels, target)
    assert site.actions == []


@pytest.mark.parametrize("banner,labels", [
    ("Surrender policy?", ("Surrender", "Cancel")),
    ("Disable UPI?", ("Disable", "Cancel")),
    ("Disable biometric?", ("Disable", "Cancel")),
    ("Welcome back", ("Open savings account", "Dismiss")),
    ("Welcome back", ("Surrender policy", "Dismiss")),
    ("Welcome back", ("Remove collaborator", "Dismiss")),
    ("Welcome back", ("Book appointment", "Dismiss")),
    ("Welcome back", ("Disable UPI", "Dismiss")),
    ("Use voice recordings", ("Accept", "Reject")),
    ("Allow background location", ("Allow", "Deny")),
    ("Track activity across apps", ("Accept", "Reject")),
    ("Sell my personal data", ("Accept", "Reject")),
    ("कॉल इतिहास शेअर करा", ("Accept", "Reject")),
    ("पार्श्वभूमी स्थान", ("Accept", "Reject")),
    ("background location allow karo", ("Allow", "Deny")),
    ("System maintenance", ("OK", "Dismiss")),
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
    ("repository not transferred", "repository"),
    ("policy not surrendered", "policy"),
    ("account not opened", "account"),
    ("unable to surrender policy", "policy"),
    ("unable to revoke token", "token"),
    ("unable to transfer repository", "repository"),
    ("खाते उघडले नाही", "खाते"),
    ("policy band zali nahi", "policy"),
    ("token revoke zala nahi", "token"),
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
    ("repository transferred", "repository"),
    ("policy surrendered", "policy"),
    ("account opened", "account"),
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


def _draft(site):
    return _run(
        site, "draft hi for Priya", "browser",
        [RoutineStep("type", "Search", text="hi",
                     expect="To: Priya")])


@pytest.mark.parametrize("extra", [
    "\nSend to Rahul", "\nMessage to Rahul",
    "\nChat with Rahul", "\nConversation with Rahul",
    "\nReply to Rahul", "\nTo - Rahul",
])
def test_alias_recipient_header_never_typed(extra):
    class S(Site):
        def observe(self, _e=extra):
            obs = super().observe()
            return dataclasses.replace(
                obs, text=obs.text + _e)

    site = S()
    result = _draft(site)
    assert not result.ok, extra
    assert site.typed == "" and site.sent == []


@pytest.mark.parametrize("title", [
    "Chat with Rahul", "Send to Rahul",
])
def test_alias_title_recipient_never_typed(title):
    class S(Site):
        def observe(self, _t=title):
            return dataclasses.replace(
                super().observe(), title=_t)

    site = S()
    result = _draft(site)
    assert not result.ok, title
    assert site.typed == "" and site.sent == []


@pytest.mark.parametrize("els", [
    [Element("ex", "button", "Send to", value="Rahul")],
    [Element("ex", "button", "Chat with Rahul")],
])
def test_alias_element_recipient_never_typed(els):
    class S(Site):
        def observe(self, _els=els):
            obs = super().observe()
            return dataclasses.replace(
                obs,
                elements=tuple(list(obs.elements) + _els))

    site = S()
    result = _draft(site)
    assert not result.ok
    assert site.typed == "" and site.sent == []


def test_exact_alias_recipient_still_typed():
    class S(Site):
        def observe(self):
            obs = super().observe()
            return dataclasses.replace(
                obs, text=obs.text + "\nChat with Priya")

    site = S()
    _draft(site)
    assert site.typed == "hi" and site.sent == []


def test_exact_recipient_still_typed():
    site = Site(recipient="Priya")
    _draft(site)
    assert site.typed == "hi" and site.sent == []
