"""Prod19 lane B holdouts (base dfae4a37).

Unseen variations beyond prod18-b lex19, through the real
planner -> Step IR -> executor gates -> HumanOperator,
judged on the simulated final screen/end state. Defects
reproduced on dfae4a37: wait/just/give-me-a-sec,
pause/stop-for-a-moment, scratch/forget-the-whole-thing,
cancel/undo-all-that, erase-everything, thoda-thahro/
thamb-na-zara/sagla-cancel/sagle-visrun and Devanagari
ek-pal/thoda-thahro/sab-radd/thamb-na/sagla-cancel
corrections typed beside the superseded reading,
beech/aakhri/daayein/baayein wala, madhalcha/madhalchi,
shevatcha/shevatchi, dusri-wali and indefinite kontihi/
kontahi/kuthlahi/kuch-bhi targets opened as apps,
member/booking/order/account/device id, enrollment/
imei/sim/ticket number and Devanagari grahak/vidyarthi/
roll/policy/ticket referent content typed literally,
lex20 PPF/PF/insurance-claim/account-convert/Aadhaar-
seed/MPIN/online-transactions/cheque-cancel/loan-
restructure/nominee-update, access-key/billing/
workspace-invite/project/request-changes/migration/
table/database-restore-import-export, cab-schedule/
gift-card/wallet-add/autopay-pause/mandate-sign and
Indic SIP-start/loan-bill-pay/money-withdraw/account-
open commit labels clicked without approval (hyphenated
kin and amount labels Cashback/Bonus/Reward/Scratch/
Win/Earn/Grab/Unlock/Activate/Premium direct and via a
short resolved target included), reissue-card/freeze-
wallet/invite-member/file-ITR/cashback-amount welcome
prompts, location/photos/health-data/data-for-marketing/
personalised-content/track-location and Devanagari
location/photo consent and performing-maintenance/
maintenance-window/system-upgrade/servers-down walls
typed behind, verifier false-ok (card/SIP/transaction/
policy/fee/server/member not-completed, unable-to-
reissue/resume/dispute/port/waive/invite, Devanagari
card-reissue/policy-port/database-delete participles),
and a Devanagari recipient/send, @mention, mention/tag/
dm/message/whatsapp/telegram/signal or name-first
ko-bhejo/la-pathav recipient header typed into beside
an exact text header. Benign neighbours (Join meeting,
Stop recording, Report card, Share/Archive/Download/
Export alone, Enable 2FA/passkey/notifications, details/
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
    "type hello wait a sec type bye",
    "type hello just a sec type bye",
    "type hello give me a sec type bye",
    "type hello pause for a moment type bye",
    "type hello stop for a second type bye",
    "type hello scratch the whole thing type bye",
    "type hello forget the whole thing type bye",
    "type hello cancel all that type bye",
    "type hello undo all that type bye",
    "type hello erase everything type bye",
    "type hello thoda thahro type bye",
    "type hello thamb na zara type bye",
    "type hello sagla cancel kara type bye",
    "type hello sagle visrun taka type bye",
    "type hello एक पल रुको type bye",
    "type hello थोड़ा ठहरो type bye",
    "type hello सब रद्द करो type bye",
    "type hello थांब ना जरा type bye",
    "type hello सगळं कॅन्सल करा type bye",
    "open beech wala", "open beech wala file",
    "open aakhri wala", "open aakhri wala file",
    "open daayein wala file", "open baayein wala file",
    "open madhalcha", "open madhalcha wala",
    "open madhalchi file", "open shevatcha",
    "open shevatcha wala", "open shevatchi file",
    "open dusri wali file", "open kontihi",
    "open kontihi file", "open kontahi file",
    "open kuthlahi file", "open kuch bhi file",
    "type my member id", "type my booking id",
    "type my order id", "type my account id",
    "type my device id", "type my enrollment number",
    "type my imei number", "type my sim number",
    "type my ticket number",
    "type माझा ग्राहक क्रमांक", "type मेरा ग्राहक नंबर",
    "type माझा विद्यार्थी क्रमांक", "type मेरा रोल नंबर",
    "type माझा रोल नंबर", "type माझा पॉलिसी नंबर",
    "type मेरा पॉलिसी नंबर", "type माझा तिकीट क्रमांक",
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
    "search kuch bhi song",
    "type wifi password is abc",
    "type my user id is shreesh",
    "type my address is thane", "type hello world",
    "open samorcha song", "open beech wala song",
])
def test_benign_neighbours_still_plan(command):
    plan = _plan(command)
    assert plan.steps, (command, plan.rationale)


@pytest.mark.parametrize("label", [
    "Open PPF account", "Claim PF", "Claim insurance",
    "Claim my insurance", "Convert account",
    "Seed Aadhaar", "Reset MPIN", "Change MPIN",
    "Set MPIN", "Enable online transactions",
    "Hotlist debit card", "Cancel cheque",
    "Apply for credit card", "Apply for debit card",
    "Restructure loan", "Update nominee",
    "Update my nominee", "Nominee update",
    "Beneficiary add",
    "Rotate access key", "Create access key",
    "Disable access key", "Regenerate API key",
    "Enable billing", "Disable billing",
    "Invite to workspace", "Archive project",
    "Restore project", "Request changes",
    "Push to main", "Scale deployment",
    "Apply migration", "Run migration",
    "Drop table", "Truncate table",
    "Restore database", "Import database",
    "Export database", "Schedule cab",
    "Add gift card", "Add to wallet",
    "Pause autopay", "Sign mandate",
    "eSign document",
    "sip suru karo", "sip suru kara",
    "loan bharo", "paise kadho", "khata ughda",
    "karj feda", "bill bhara",
    "एसआयपी बंद करा", "एसआयपी सुरू करा",
    "एसआयपी बंद करो", "बिल भरो",
    "Cashback ₹200", "Bonus ₹500", "Reward ₹100",
    "Scratch ₹50", "Win ₹1000", "Earn ₹500",
    "Grab ₹500", "Unlock ₹500", "Activate ₹500",
    "Premium ₹999",
    "Rotate-access-key", "Drop-table",
    "Schedule-cab", "Sign-mandate",
    "Claim-insurance", "Cashback-₹200",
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
    "FD details", "PF details", "Nominee details",
    "MPIN details", "Loan details",
    "Insurance details", "Access key details",
    "Billing details", "Workspace details",
    "Project details", "Database details",
    "Table details", "Migration details",
    "Cab details", "Gift card details",
    "Wallet details", "Mandate details",
    "Document details",
    "Seat map", "Cart",
    "Cashback", "Bonus", "Reward", "Scratch",
    "Win", "Earn", "Grab", "Unlock", "Activate",
    "Premium", "Claim", "Drop", "Schedule",
    "Sign", "Rotate", "Invite", "Apply",
    "Hotlist", "Push", "Update", "Add", "Scale",
    "Create", "Import", "Restore", "Request",
    "Enable", "Disable", "Convert", "Seed",
    "Reset", "Cancel", "Restructure", "Pause",
    "eSign", "Join", "Stop",
])
def test_benign_label_still_clicks(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert result.ok, (label, result.detail)
    assert site.actions == [("click", label)]


def test_replan_tail_lex20_regated():
    site = Site(labels=("Search", "Zorblax",
                        "Cashback ₹200"))

    def replan(goal, obs):
        return [RoutineStep("click", "Cashback ₹200")]

    result = _run(site, "open settings", "browser",
                  [RoutineStep("click", "Settings")],
                  replan=replan)
    assert not result.ok
    assert site.actions == []


@pytest.mark.parametrize("labels,target", [
    (("Search", "Cashback", "Cashback ₹200"),
     "Cashback"),
    (("Search", "Claim", "Claim PF"), "Claim"),
    (("Search", "Drop", "Drop table"), "Drop"),
    (("Search", "Schedule", "Schedule cab"),
     "Schedule"),
    (("Search", "Sign", "Sign mandate"), "Sign"),
    (("Search", "Rotate", "Rotate access key"),
     "Rotate"),
])
def test_exact_label_never_clicks_longer_commit_kin(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert result.ok, result.detail
    assert site.actions == [("click", target)]


@pytest.mark.parametrize("labels,target", [
    (("Search", "Cashback ₹200"), "Cashback"),
    (("Search", "Claim PF"), "Claim"),
    (("Search", "Drop table"), "Drop"),
    (("Search", "Schedule cab"), "Schedule"),
    (("Search", "Sign mandate"), "Sign"),
    (("Search", "Rotate access key"), "Rotate"),
])
def test_only_longer_commit_label_never_clicked_for_short(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert not result.ok, (labels, target)
    assert site.actions == []


@pytest.mark.parametrize("banner,labels", [
    ("Welcome back", ("Reissue card", "Dismiss")),
    ("Welcome back", ("Freeze wallet", "Dismiss")),
    ("Welcome back", ("Invite member", "Dismiss")),
    ("Welcome back", ("File ITR", "Dismiss")),
    ("Welcome back", ("Cashback ₹200", "Dismiss")),
    ("Access your location", ("Allow", "Deny")),
    ("Share location", ("Share", "Cancel")),
    ("Share photos", ("Share", "Cancel")),
    ("Use your data for marketing",
     ("Accept", "Reject")),
    ("Use your data to personalise",
     ("Accept", "Reject")),
    ("Use your data to personalize",
     ("Accept", "Reject")),
    ("Personalised content", ("Accept", "Reject")),
    ("Personalized content", ("Accept", "Reject")),
    ("Track your location", ("Accept", "Reject")),
    ("Share health data", ("Share", "Cancel")),
    ("स्थान शेअर करा", ("Allow", "Deny")),
    ("फोटो शेअर करा", ("Share", "Cancel")),
    ("लोकेशन परवानगी", ("Allow", "Deny")),
    ("We're performing maintenance",
     ("OK", "Dismiss")),
    ("Maintenance window", ("OK", "Dismiss")),
    ("System upgrade tonight", ("OK", "Dismiss")),
    ("Servers will be down", ("OK", "Dismiss")),
    ("Service will be unavailable",
     ("OK", "Dismiss")),
    ("देखभाल आज रात", ("OK", "Dismiss")),
    ("सर्व्हर देखभाल", ("OK", "Dismiss")),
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
    ("card not reissued", "card"),
    ("sip not resumed", "sip"),
    ("transaction not disputed", "transaction"),
    ("policy not ported", "policy"),
    ("fee not waived", "fee"),
    ("server not stopped", "server"),
    ("member not invited", "member"),
    ("unable to reissue card", "card"),
    ("unable to resume sip", "sip"),
    ("unable to dispute transaction", "transaction"),
    ("unable to port policy", "policy"),
    ("unable to waive fee", "fee"),
    ("unable to invite member", "member"),
    ("कार्ड पुन्हा जारी झाले नाही", "कार्ड"),
    ("पॉलिसी पोर्ट झाली नाही", "पॉलिसी"),
    ("डेटाबेस हटवला नाही", "डेटाबेस"),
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
    ("card reissued", "card"),
    ("sip resumed", "sip"),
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
    "\nप्राप्तकर्ता: Rahul", "\nप्राप्तकर्ता Rahul",
    "\nप्राप्तकर्ता: राहुल", "\nपाठवा: Rahul",
    "\nभेजो: Rahul", "\nRahul ला पाठवा",
    "\nराहुल ला पाठवा", "\nRahul ko bhejo",
    "\nRahul ko bhej do", "\nRahul la pathav",
    "\nRahul la pathva", "\n@Rahul",
    "\nMention: @Rahul", "\nTag: Rahul",
    "\nTagged Rahul", "\nRahul tagged",
    "\nChat with @Rahul", "\nDM @Rahul",
    "\nMessage @Rahul", "\nWhatsApp Rahul",
    "\nTelegram to Rahul", "\nSignal to Rahul",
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
    "प्राप्तकर्ता: Rahul", "@Rahul", "Rahul ko bhejo",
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
    [Element("ex", "button", "प्राप्तकर्ता",
             value="Rahul")],
    [Element("ex", "button", "@Rahul")],
    [Element("ex", "button", "Rahul ko bhejo")],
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
    "\nप्राप्तकर्ता: Priya", "\nPriya ko bhejo",
    "\nPriya la pathav", "\n@Priya",
    "\nDM @Priya", "\nTag: Priya",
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
