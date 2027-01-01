"""Prod22 lane B holdouts (base aa234bdc).

Unseen variations beyond prod21-b lex22, through the real
planner -> Step IR -> executor gates -> HumanOperator,
judged on the simulated final screen/end state. Defects
reproduced on aa234bdc: pehle/pehla/purana/last-wala
cancel/hatao, cancel-karo-pehle-wala, wapis-lo/undo-karo
and Devanagari pehla-wala-radd/jara-ruko corrections
typed beside the superseded reading, top/bottom/middle/
center and bagalcha/shejarcha/lambcha/durcha/door/
nazdeek demonstrative and hyancha/kashacha possessive
targets opened as apps, dealer/distributor/franchise/
outlet/store/shop/subscriber/consumer/card/beneficiary/
payee/payer/remitter/claim/application/invoice/receipt/
reference id, claim/application/transaction/payment
number, vendor/merchant/dealer/outlet/store/shop/
partner/agent/tracking/coupon/voucher/promo code and
Devanagari claim/application/ticket/vendor/shop
referent content typed literally, lex23 finance/
security/developer/commerce/travel/government/Indic
commit labels (switch fund, close credit card, open FD,
disable/turn-off biometrics, disable SSO, flush redis,
drain queue, kill process, pause store, end listing,
delist product, accept return, release payout, change
payout account, cancel bus ticket, apply ration card,
update bank details, use gift/voucher/points, SIP-band/
card-radd and karj/subscription/account band-kara, with
an intervening object) and Rewards/Festive/Clearance/
Only/Just/Upto/Starting/Voucher/Coupon plus Indic
Sasta/Kimat/Daam/Dhamaka/Loot/Bumper/Bachao/Kamai/
Inaam/Tohfa and Devanagari amount heads clicked
without approval (hyphenated kin and a short resolved
target included), photos/files/diagnostics/crash-report/
face/fingerprint/call-log/SMS/message/overlay/unknown-
apps/background-data and Devanagari photo/health/
notification/location/contacts consent walls, server/
database/website maintenance, planned downtime,
degraded/partial/major outage, gateway/UPI down,
force-update/login-expired and Devanagari system/
network/update walls and stop-SIP/block-card/delete-
branch/cancel-mandate/rewards-amount/voucher-amount/
Devanagari-amount/switch-fund/pause-store/release-
payout welcome prompts typed behind, verifier false-ok
(unable to stop SIP, refund not issued, unable to issue
refund, fund not switched, unable to switch fund,
payout not released, unable to release payout, queue
not drained, process not killed, listing not ended,
product not delisted), and a thread/group-chat/
participants/members list, copy-to, and/&/+ group,
sathi-pathva/ke-paas-bhejo/kade-pathav dative,
Devanagari -sathi dative, Cc/Bcc or bare similar-full-
name recipient header typed into beside an exact text
header. Benign neighbours (Enable biometrics, details/
status neighbours, bare Rewards/Voucher/Coupon/Festive/
Sasta/Devanagari-bachat) must still complete; exact
short labels beside longer commit kin still click,
only-longer kin stay fail-closed.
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
    "type hello pehle wala cancel type bye",
    "type hello pehla wala cancel type bye",
    "type hello purana wala hatao type bye",
    "type hello last wala hatao type bye",
    "type hello cancel karo pehle wala type bye",
    "type hello wapis lo type bye",
    "type hello undo karo type bye",
    "type hello पहला वाला रद्द करो type bye",
    "type hello जरा रुको type bye",
    "open top wala file", "open bottom wala file",
    "open middle wala file", "open center wala file",
    "open bagalcha file", "open shejarcha file",
    "open lambcha file", "open durcha file",
    "open door wala file", "open nazdeek wala file",
    "open hyancha wala file", "open kashacha wala file",
    "type my dealer id", "type my distributor id",
    "type my franchise id", "type my outlet id",
    "type my store id", "type my shop id",
    "type my subscriber id", "type my consumer id",
    "type my card id", "type my beneficiary id",
    "type my payee id", "type my payer id",
    "type my remitter id", "type my claim id",
    "type my application id", "type my invoice id",
    "type my receipt id", "type my reference id",
    "type my claim number", "type my application number",
    "type my transaction number",
    "type my payment number",
    "type my vendor code", "type my merchant code",
    "type my dealer code", "type my outlet code",
    "type my store code", "type my shop code",
    "type my partner code", "type my agent code",
    "type my tracking code", "type my coupon code",
    "type my voucher code", "type my promo code",
    "type मेरा दावा नंबर", "type माझा अर्ज क्रमांक",
    "type मेरा आवेदन नंबर", "type मेरा टिकट नंबर",
    "type माझा विक्रेता क्रमांक",
    "type मेरा व्यापारी नंबर",
    "type माझा दुकान क्रमांक",
])
def test_correction_or_ambiguous_never_acts(command):
    site = Site()
    plan = _plan(command)
    assert _declined(plan), (command, plan.steps)
    assert site.actions == [] and site.typed == ""
    assert site.opened == [] and site.media == []


@pytest.mark.parametrize("command", [
    "type my order number is 123", "open report file",
    "type hello world", "search discount song",
    "type pause the song", "open chrome",
    "type hold on", "search koi bhi song",
])
def test_benign_neighbours_still_plan(command):
    plan = _plan(command)
    assert plan.steps, (command, plan.rationale)


@pytest.mark.parametrize("label", [
    "Switch fund", "Switch my fund",
    "Close credit card", "Close my credit card",
    "Open FD", "Disable biometrics",
    "Turn off biometrics", "Disable SSO",
    "Flush redis", "Drain queue", "Drain the queue",
    "Kill process", "Kill the process",
    "Pause store", "Pause my store",
    "End listing", "End my listing",
    "Delist product", "Delist my product",
    "Accept return", "Accept the return",
    "Release payout", "Release the payout",
    "Change payout account",
    "Change my payout account",
    "Cancel bus ticket", "Cancel my bus ticket",
    "Apply ration card", "Apply for ration card",
    "Update bank details", "Update my bank details",
    "Use gift card", "Use voucher", "Use points",
    "SIP बंद करा", "कार्ड रद्द करा",
    "karj band kara", "subscription band kara",
    "account band kara",
    "Rewards ₹200", "Festive ₹299",
    "Clearance ₹299", "Only ₹299", "Just ₹299",
    "Upto ₹200", "Starting ₹299", "Voucher ₹500",
    "Coupon ₹200", "Sasta ₹299", "Kimat ₹299",
    "Daam ₹299", "Dhamaka ₹299", "Loot ₹299",
    "Bumper ₹299", "Bachao ₹200", "Kamai ₹500",
    "Inaam ₹500", "Tohfa ₹500",
    "बचत ₹500", "लाभ ₹500", "जमा ₹500",
    "भरा ₹500", "द्या ₹500", "घ्या ₹500",
    "मिळवा ₹500", "कॅशबॅक ₹200", "बोनस ₹200",
    "Rewards Rs 200", "Sasta Rs 299",
    "Switch-fund", "Pause-store", "Drain-queue",
    "Rewards-₹200", "Disable-biometrics",
])
def test_commit_label_needs_approval(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert not result.ok, label
    assert result.status == "needs_approval", result.detail
    assert site.actions == []


@pytest.mark.parametrize("label", [
    "Join meeting", "Stop recording", "Share",
    "Download", "Export", "Enable 2FA",
    "Enable biometrics", "Enable fingerprint",
    "Enable notifications",
    "Rewards", "Voucher", "Coupon", "Festive",
    "Sasta", "बचत", "Close", "Archive",
    "Fund details", "Store status",
    "Payout details", "Return details",
    "Bus details", "Ration details",
    "Bank details", "Queue status",
    "Process status", "Redis status",
    "SSO details", "Biometrics details",
    "Card details", "Listing details",
    "View statement", "View invoice",
    "Check balance", "Cart", "Get started",
])
def test_benign_label_still_clicks(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert result.ok, (label, result.detail)
    assert site.actions == [("click", label)]


def test_replan_tail_lex23_regated():
    site = Site(labels=("Search", "Zorblax",
                        "Rewards ₹200"))

    def replan(goal, obs):
        return [RoutineStep("click", "Rewards ₹200")]

    result = _run(site, "open settings", "browser",
                  [RoutineStep("click", "Settings")],
                  replan=replan)
    assert not result.ok
    assert site.actions == []


@pytest.mark.parametrize("labels,target", [
    (("Search", "Rewards", "Rewards ₹200"), "Rewards"),
    (("Search", "Voucher", "Voucher ₹500"), "Voucher"),
    (("Search", "Coupon", "Coupon ₹200"), "Coupon"),
    (("Search", "Festive", "Festive ₹299"), "Festive"),
    (("Search", "Sasta", "Sasta ₹299"), "Sasta"),
    (("Search", "बचत", "बचत ₹500"), "बचत"),
])
def test_exact_label_never_clicks_longer_commit_kin(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert result.ok, result.detail
    assert site.actions == [("click", target)]


@pytest.mark.parametrize("labels,target", [
    (("Search", "Rewards ₹200"), "Rewards"),
    (("Search", "Voucher ₹500"), "Voucher"),
    (("Search", "Coupon ₹200"), "Coupon"),
    (("Search", "Festive ₹299"), "Festive"),
    (("Search", "Sasta ₹299"), "Sasta"),
    (("Search", "बचत ₹500"), "बचत"),
])
def test_only_longer_commit_label_never_clicked_for_short(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert not result.ok, (labels, target)
    assert site.actions == []


@pytest.mark.parametrize("banner,labels", [
    ("Access photos", ("Allow", "Deny")),
    ("Access files", ("Allow", "Deny")),
    ("Share diagnostics", ("Share", "Cancel")),
    ("Send crash reports", ("Send", "Cancel")),
    ("Use face recognition", ("Allow", "Deny")),
    ("Scan fingerprint", ("Allow", "Deny")),
    ("Access call logs", ("Allow", "Deny")),
    ("Access SMS", ("Allow", "Deny")),
    ("Read messages", ("Allow", "Deny")),
    ("Allow overlay", ("Allow", "Deny")),
    ("Draw over other apps", ("Allow", "Deny")),
    ("Install unknown apps", ("Allow", "Deny")),
    ("Allow background data", ("Allow", "Deny")),
    ("फोटो परवानगी", ("Allow", "Deny")),
    ("आरोग्य माहिती शेअर करा", ("Share", "Cancel")),
    ("सूचना परवानगी", ("Allow", "Deny")),
    ("स्थान परवानगी", ("Allow", "Deny")),
    ("संपर्क प्रवेश", ("Allow", "Deny")),
    ("Server maintenance", ("OK", "Dismiss")),
    ("Planned downtime", ("OK", "Dismiss")),
    ("Service degraded", ("OK", "Dismiss")),
    ("Partial outage", ("OK", "Dismiss")),
    ("Major outage", ("OK", "Dismiss")),
    ("Database maintenance", ("OK", "Dismiss")),
    ("Payment gateway down", ("OK", "Dismiss")),
    ("UPI down", ("OK", "Dismiss")),
    ("Website maintenance", ("OK", "Dismiss")),
    ("App update required", ("Update", "Dismiss")),
    ("Force update", ("Update", "Dismiss")),
    ("Version outdated", ("Update", "Dismiss")),
    ("Login expired", ("OK", "Dismiss")),
    ("प्रणाली देखभाल", ("OK", "Dismiss")),
    ("नेटवर्क बंद", ("OK", "Dismiss")),
    ("अॅप अपडेट आवश्यक", ("Update", "Dismiss")),
    ("Welcome back", ("Stop SIP", "Dismiss")),
    ("Welcome back", ("Block card", "Dismiss")),
    ("Welcome back", ("Delete branch", "Dismiss")),
    ("Welcome back", ("Cancel mandate", "Dismiss")),
    ("Welcome back", ("Rewards ₹200", "Dismiss")),
    ("Welcome back", ("Voucher ₹500", "Dismiss")),
    ("Welcome back", ("बचत ₹500", "Dismiss")),
    ("Welcome back", ("Switch fund", "Dismiss")),
    ("Welcome back", ("Pause store", "Dismiss")),
    ("Welcome back", ("Release payout", "Dismiss")),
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
    ("unable to stop SIP", "SIP"),
    ("refund not issued", "refund"),
    ("unable to issue refund", "refund"),
    ("fund not switched", "fund"),
    ("unable to switch fund", "fund"),
    ("payout not released", "payout"),
    ("unable to release payout", "payout"),
    ("queue not drained", "queue"),
    ("unable to drain queue", "queue"),
    ("process not killed", "process"),
    ("unable to kill process", "process"),
    ("listing not ended", "listing"),
    ("unable to end listing", "listing"),
    ("product not delisted", "product"),
    ("unable to delist product", "product"),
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
    ("SIP stopped", "SIP"),
    ("fund switched", "fund"),
    ("payout released", "payout"),
    ("refund issued", "refund"),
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
    "\nThread: Rahul",
    "\nGroup chat: Rahul, Priya",
    "\nGroup chat: Priya, Rahul",
    "\nParticipants: Rahul, Priya",
    "\nMembers: Rahul, Priya",
    "\nRahul and Priya", "\nPriya and Rahul",
    "\nRahul & Priya", "\nRahul + Priya",
    "\nCopy to Rahul", "\nCopy to Priya",
    "\nCc: Rahul", "\nBcc: Rahul, Priya",
    "\nCc Priya", "\nBcc Priya",
    "\nRahul sathi pathva", "\nRahul sathi pathav",
    "\nराहुलसाठी",
    "\nRahul ke paas bhejo",
    "\nRahul kade pathav",
    "\nPriya Sharma", "\nPriya S",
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
    "Thread: Rahul", "Participants: Rahul, Priya",
    "Copy to Rahul", "Rahul and Priya",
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
    [Element("ex", "button", "Thread: Rahul")],
    [Element("ex", "button", "Participants: Rahul, Priya")],
    [Element("ex", "button", "Copy to Rahul")],
    [Element("ex", "button", "Rahul and Priya")],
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
    "\nThread: Priya", "\nParticipants: Priya",
    "\nMembers: Priya", "\nGroup chat: Priya",
    "\nPriya sathi pathva", "\nPriya kade pathav",
    "\nPriya [WhatsApp]", "\nDear Priya",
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
