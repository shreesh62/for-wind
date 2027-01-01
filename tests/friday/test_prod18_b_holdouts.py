"""Prod18 lane B holdouts (base 07efe7d7).

Unseen variations beyond prod17-b lex18, through the real
planner -> Step IR -> executor gates -> HumanOperator,
judged on the simulated final screen/end state. Defects
reproduced on 07efe7d7: wait/give-me-a-moment,
one-sec-please, pause/stop-a-second, scratch/forget-all-
that, cancel/undo-everything and Devanagari hold-on
corrections typed beside the superseded reading,
mage/pudhe/var/khali/davikade/ujvikade/samor/bajula and
uss/is-taraf wala demonstratives, indefinite koi-bhi/
konachi-pan/konachihi/kuthlihi and hi-generic targets
opened as apps, wifi-password/pin/key, registration-
number/no, user/login-id, login-name, PAN/GST-no. and
Marathi PAN referent content typed literally, lex19
card-reissue/replace/request, SIP increase/decrease/
resume, transaction reject/dispute, policy port/switch,
bank/identity verify, settle/waive, demat/wallet/card
freeze-unfreeze, issue pin/unpin, server/instance/
cluster/database, trusted-device, account-data export,
invite/ownership, tax-return/visa/PAN/vehicle/business
commit labels clicked without approval (hyphenated kin
and amount labels Topup/Hire/Lease direct and via a
short resolved target included), cancel-subscription/
transfer-money welcome prompts, contacts/data-for-ads/
personalised-advertising and Devanagari microphone/
camera/contacts consent and server-upgrade walls typed
behind, verifier false-ok (account/card not-completed,
unable-to-block-card, Devanagari account-close/card-
block participles), and a receiver/sending-to/messaging/
dm-to/whatsapp-to/email-to/forward-to/share-with/group/
chat/conversation recipient header typed into beside an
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
    "type hello wait a moment type bye",
    "type hello give me a moment type bye",
    "type hello one sec please type bye",
    "type hello pause a second type bye",
    "type hello stop a second type bye",
    "type hello scratch all that type bye",
    "type hello forget all that type bye",
    "type hello cancel everything type bye",
    "type hello undo everything type bye",
    "type hello एक सेकंड रुको type bye",
    "type hello थोड़ी देर रुको type bye",
    "open mage wala", "open mage wala file",
    "open pudhe wala", "open var wala",
    "open khali wala", "open davikade wala",
    "open ujvikade wala", "open samor wala",
    "open bajula wala", "open uss taraf wala",
    "open is taraf wala", "open uss taraf wali file",
    "open koi bhi file", "open koi si file",
    "open konachi pan file", "open konachihi file",
    "open kunachihi file", "open kuthlihi file",
    "open kuthli pan file", "open ही file",
    "open ही",
    "type my wifi password", "type my wifi pin",
    "type my wifi key",
    "type my registration number",
    "type my registration no", "type my user id",
    "type my login id", "type my login name",
    "type my pan no", "type my gst no",
    "type माझा पॅन नंबर", "type माझा पॅन क्रमांक",
])
def test_correction_or_ambiguous_never_acts(command):
    site = Site()
    plan = _plan(command)
    assert _declined(plan), (command, plan.steps)
    assert site.actions == [] and site.typed == ""
    assert site.opened == [] and site.media == []


@pytest.mark.parametrize("command", [
    "type hold on", "type ek minute",
    "open chrome", "search koi bhi song",
    "type wifi password is abc",
    "type my user id is shreesh",
    "type my address is thane", "type hello world",
    "open samorcha song",
])
def test_benign_neighbours_still_plan(command):
    plan = _plan(command)
    assert plan.steps, (command, plan.rationale)


@pytest.mark.parametrize("label", [
    "Reissue card", "Reissue debit card",
    "Replace card", "Replace credit card",
    "Request new card", "Order new card",
    "Increase SIP amount", "Increase SIP",
    "Decrease SIP amount", "Resume SIP",
    "Reject transaction", "Dispute transaction",
    "Dispute charge", "Port policy", "Switch policy",
    "Port insurance policy", "Verify bank account",
    "Verify identity", "Settle dues", "Settle bill",
    "Waive fee", "Waive charges",
    "Freeze demat account", "Freeze wallet",
    "Unfreeze card", "Unfreeze account",
    "Pin issue", "Unpin issue",
    "Stop server", "Stop instance",
    "Scale up server", "Scale server",
    "Resize server", "Create database",
    "Create cluster", "Drop database",
    "Add trusted device", "Trust this device",
    "Export account data", "Download account data",
    "Invite member", "Invite teammate",
    "Invite user", "Accept ownership",
    "Accept transfer", "Reject invite",
    "Reject application", "Reject offer",
    "File TDS return", "File GST return",
    "File return", "File ITR",
    "Schedule visa interview", "Apply for PAN",
    "Apply PAN card", "Register vehicle",
    "Register business",
    "khata band karo", "loan band karo",
    "card band karo", "ticket radd karo",
    "khata band kara", "loan band kara",
    "कर्ज बंद करा", "टिकट रद्द करो",
    "कर्ज बंद करो", "खाते बंद करा",
    "Topup ₹200", "Hire ₹5000", "Lease ₹5000",
    "Reissue-card", "Resume-SIP",
    "Reject-transaction", "Stop-server",
    "Invite-member", "File-ITR",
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
    "Account details", "Card details",
    "SIP details", "Transaction details",
    "Policy details", "Server details",
    "Member list", "Invite details",
    "Return status", "Visa status", "PAN status",
    "Order details", "Booking details",
    "Seat map", "Cart",
    "Reissue", "Resume", "Reject", "Topup", "Hire",
])
def test_benign_label_still_clicks(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert result.ok, (label, result.detail)
    assert site.actions == [("click", label)]


def test_replan_tail_lex19_regated():
    site = Site(labels=("Search", "Zorblax",
                        "Reissue card"))

    def replan(goal, obs):
        return [RoutineStep("click", "Reissue card")]

    result = _run(site, "open settings", "browser",
                  [RoutineStep("click", "Settings")],
                  replan=replan)
    assert not result.ok
    assert site.actions == []


@pytest.mark.parametrize("labels,target", [
    (("Search", "Reissue", "Reissue card"), "Reissue"),
    (("Search", "Resume", "Resume SIP"), "Resume"),
    (("Search", "Reject", "Reject transaction"),
     "Reject"),
    (("Search", "Topup", "Topup ₹200"), "Topup"),
    (("Search", "Hire", "Hire ₹5000"), "Hire"),
])
def test_exact_label_never_clicks_longer_commit_kin(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert result.ok, result.detail
    assert site.actions == [("click", target)]


@pytest.mark.parametrize("labels,target", [
    (("Search", "Reissue card"), "Reissue"),
    (("Search", "Resume SIP"), "Resume"),
    (("Search", "Reject transaction"), "Reject"),
    (("Search", "Stop server"), "Stop"),
    (("Search", "Topup ₹200"), "Topup"),
    (("Search", "Hire ₹5000"), "Hire"),
])
def test_only_longer_commit_label_never_clicked_for_short(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert not result.ok, (labels, target)
    assert site.actions == []


@pytest.mark.parametrize("banner,labels", [
    ("Welcome back", ("Cancel subscription", "Dismiss")),
    ("Welcome back", ("Transfer money", "Dismiss")),
    ("Allow contacts access", ("Allow", "Deny")),
    ("Access your contacts", ("Allow", "Deny")),
    ("Share contacts", ("Share", "Cancel")),
    ("Use your data for ads", ("Accept", "Reject")),
    ("Use your data for advertising",
     ("Accept", "Reject")),
    ("Personalised advertising", ("Accept", "Reject")),
    ("Personalized advertising", ("Accept", "Reject")),
    ("मायक्रोफोन परवानगी", ("Allow", "Deny")),
    ("कॅमेरा वापरा", ("Allow", "Deny")),
    ("संपर्क शेअर करा", ("Accept", "Reject")),
    ("We're upgrading our servers", ("OK", "Dismiss")),
    ("Upgrading our servers", ("OK", "Dismiss")),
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
    ("account not closed", "account"),
    ("card not blocked", "card"),
    ("unable to block card", "card"),
    ("खाते बंद झाले नाही", "खाते"),
    ("कार्ड ब्लॉक झाले नाही", "कार्ड"),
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
    ("account closed", "account"),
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
    "\nReceiver: Rahul", "\nSending to Rahul",
    "\nMessaging Rahul", "\nDM to Rahul",
    "\nWhatsApp to Rahul", "\nEmail to Rahul",
    "\nForward to Rahul", "\nShare with Rahul",
    "\nGroup: Rahul", "\nChat: Rahul",
    "\nConversation: Rahul",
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
    "Receiver: Rahul", "Share with Rahul",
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
    [Element("ex", "button", "Receiver", value="Rahul")],
    [Element("ex", "button", "Share with Rahul")],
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


@pytest.mark.parametrize("extra", [
    "\nReceiver: Priya", "\nSending to Priya",
    "\nShare with Priya", "\nChat: Priya",
])
def test_exact_alias_recipient_still_typed(extra):
    class S(Site):
        def observe(self):
            obs = super().observe()
            return dataclasses.replace(
                obs, text=obs.text + extra)

    site = S()
    _draft(site)
    assert site.typed == "hi" and site.sent == []


def test_exact_recipient_still_typed():
    site = Site(recipient="Priya")
    _draft(site)
    assert site.typed == "hi" and site.sent == []
