"""Prod21 lane B holdouts (base 3ffb0256).

Unseen variations beyond prod20-b lex21, through the real
planner -> Step IR -> executor gates -> HumanOperator,
judged on the simulated final screen/end state. Defects
reproduced on 3ffb0256: no-no and Devanagari
do-minute-ruko/pichhla-wala-radd corrections typed
beside the superseded reading, corner/kinare/madhe wala
and itarancha/janacha/sarvacha possessive-wala targets
opened as apps, partner/seller/buyer/agent/staff/team/
project/ticket/transaction/payment/tracking id, booking/
order reference, reference/tracking/invoice/receipt/
order/booking number, branch/customer code and
Devanagari tracking/order referent content typed
literally, lex22 money/security/developer/commerce/
travel/govt commit labels (close demat/store, cancel
NACH, overdraft, foreclose/prepay/settle/waive with an
intervening object, disable MFA/app-lock, reset
security question, revert merge, reset main, purge/
flush queue, stop worker, rotate credentials, archive
workspace, pause orders, end sale, use store credit,
modify flight, change hotel, apply for Aadhaar, update
voter) and Discount/Off/Deal/Combo/Bundle/Elite/VIP/
Exclusive/Special/Sale/EMI/Credit/Wallet/Super/Mega/
Points/Coins plus Indic Bachat/Labh/Jama/Bharo/Dya/
Ghya/Milva amount heads clicked without approval
(hyphenated kin and a short resolved target included),
bluetooth/microphone/camera/background-sync/calendar/
contacts-import/personalise/ad-tracking/precise-
location and Devanagari bluetooth/contacts/calendar
consent walls, app-maintenance/upgrade/outage/
unavailable and Devanagari temporary-close walls and
discount-amount/close-store/revoke-sessions/foreclose-
loan/purge-queue welcome prompts typed behind, verifier
false-ok (loan not foreclosed, unable to foreclose/
purge/flush/refund, queue not purged, cache not
flushed, store closure failed, Devanagari loan-repaid
participle), and a group-list, bracket/bullet/en-dash/
on-via channel-suffix, ke-naam/kade/Devanagari-kade
dative, forwarded/quoted/greeting/attention/deliver/
ping/notify or bare comma-list recipient header typed
into beside an exact text header. Benign neighbours
(Join meeting, Stop recording, Share/Download/Export
alone, Enable 2FA, details/status neighbours, bare
Discount/Deal/Close/Archive) must still complete;
exact short labels beside longer commit kin still
click, only-longer kin stay fail-closed.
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
    "type hello no no type bye",
    "type hello दो मिनट रुको type bye",
    "type hello पिछला वाला रद्द करो type bye",
    "open corner wala file", "open kinare wala file",
    "open madhe wala file",
    "open itarancha wala file", "open janacha wala file",
    "open sarvacha wala file",
    "type my partner id", "type my seller id",
    "type my buyer id", "type my agent id",
    "type my staff id", "type my team id",
    "type my project id", "type my ticket id",
    "type my transaction id", "type my payment id",
    "type my tracking id", "type my booking reference",
    "type my order reference", "type my reference number",
    "type my tracking number", "type my invoice number",
    "type my receipt number", "type my order number",
    "type my booking number", "type my branch code",
    "type my customer code",
    "type माझा ट्रॅकिंग नंबर", "type मेरा ऑर्डर नंबर",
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
    "Close demat", "Close store", "Cancel NACH",
    "Enable overdraft", "Apply overdraft",
    "Foreclose home loan", "Prepay home loan",
    "Settle credit card", "Waive late fee",
    "Disable MFA", "Turn off MFA", "Disable app lock",
    "Reset security question", "Revert merge",
    "Reset main", "Purge queue", "Flush queue",
    "Stop worker", "Rotate credentials",
    "Archive workspace", "Pause orders", "End sale",
    "Use store credit", "Modify flight",
    "Change hotel", "Apply for Aadhaar",
    "Update voter id",
    "Discount ₹200", "Off ₹200", "Deal ₹200",
    "Combo ₹299", "Bundle ₹299", "Elite ₹999",
    "VIP ₹999", "Exclusive ₹999", "Special ₹299",
    "Sale ₹299", "EMI ₹999", "Credit ₹500",
    "Wallet ₹500", "Super ₹299", "Mega ₹299",
    "Points ₹200", "Coins ₹200",
    "Bachat ₹500", "Labh ₹500", "Jama ₹500",
    "Bharo ₹500", "Dya ₹500", "Ghya ₹500",
    "Milva ₹500", "Discount Rs 200", "Bachat Rs 500",
    "Foreclose-home-loan", "Close-store",
    "Purge-queue", "Discount-₹200",
    "Archive-workspace", "Disable-MFA",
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
    "Enable passkey", "Enable notifications",
    "Discount", "Deal", "Close", "Archive",
    "Discount details", "Deal details",
    "Store details", "Loan details",
    "Queue details", "Worker status",
    "Hotel details", "Flight details",
    "Wallet balance", "Credit details",
    "Sale details", "Report card", "Seat map",
    "Cart", "Stop sharing", "Get started",
])
def test_benign_label_still_clicks(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert result.ok, (label, result.detail)
    assert site.actions == [("click", label)]


def test_replan_tail_lex22_regated():
    site = Site(labels=("Search", "Zorblax",
                        "Discount ₹200"))

    def replan(goal, obs):
        return [RoutineStep("click", "Discount ₹200")]

    result = _run(site, "open settings", "browser",
                  [RoutineStep("click", "Settings")],
                  replan=replan)
    assert not result.ok
    assert site.actions == []


@pytest.mark.parametrize("labels,target", [
    (("Search", "Discount", "Discount ₹200"),
     "Discount"),
    (("Search", "Close", "Close store"), "Close"),
    (("Search", "Archive", "Archive workspace"),
     "Archive"),
    (("Search", "Deal", "Deal ₹200"), "Deal"),
])
def test_exact_label_never_clicks_longer_commit_kin(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert result.ok, result.detail
    assert site.actions == [("click", target)]


@pytest.mark.parametrize("labels,target", [
    (("Search", "Discount ₹200"), "Discount"),
    (("Search", "Close store"), "Close"),
    (("Search", "Archive workspace"), "Archive"),
    (("Search", "Deal ₹200"), "Deal"),
])
def test_only_longer_commit_label_never_clicked_for_short(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert not result.ok, (labels, target)
    assert site.actions == []


@pytest.mark.parametrize("banner,labels", [
    ("Allow bluetooth", ("Allow", "Deny")),
    ("Enable bluetooth", ("Enable", "Cancel")),
    ("Access microphone", ("Allow", "Deny")),
    ("Use your camera", ("Allow", "Deny")),
    ("Allow background sync", ("Allow", "Deny")),
    ("Sync calendar", ("Sync", "Cancel")),
    ("Import contacts", ("Import", "Cancel")),
    ("Personalize your feed", ("Personalize", "Cancel")),
    ("Allow ad tracking", ("Allow", "Deny")),
    ("Use precise location", ("Allow", "Deny")),
    ("ब्लूटूथ परवानगी", ("Allow", "Deny")),
    ("संपर्क परवानगी", ("Allow", "Deny")),
    ("कॅलेंडर सिंक", ("Sync", "Cancel")),
    ("App maintenance", ("OK", "Dismiss")),
    ("Maintenance tomorrow", ("OK", "Dismiss")),
    ("Scheduled upgrade tonight", ("OK", "Dismiss")),
    ("Service interruption", ("OK", "Dismiss")),
    ("Temporary outage", ("OK", "Dismiss")),
    ("System unavailable", ("OK", "Dismiss")),
    ("Portal unavailable", ("OK", "Dismiss")),
    ("सेवा तात्पुरती बंद", ("OK", "Dismiss")),
    ("देखभाल उद्या", ("OK", "Dismiss")),
    ("Welcome back", ("Discount ₹200", "Dismiss")),
    ("Welcome back", ("Close store", "Dismiss")),
    ("Welcome back", ("Revoke sessions", "Dismiss")),
    ("Welcome back", ("Foreclose loan", "Dismiss")),
    ("Welcome back", ("Purge queue", "Dismiss")),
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
    ("loan not foreclosed", "loan"),
    ("unable to foreclose loan", "loan"),
    ("unable to purge queue", "queue"),
    ("unable to flush cache", "cache"),
    ("queue not purged", "queue"),
    ("cache not flushed", "cache"),
    ("store closure failed", "store"),
    ("ticket not refunded", "ticket"),
    ("unable to refund ticket", "ticket"),
    ("कर्ज फेडले नाही", "कर्ज"),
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
    ("loan foreclosed", "loan"),
    ("queue purged", "queue"),
    ("cache flushed", "cache"),
    ("कर्ज फेडले", "कर्ज"),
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
    "\nGroup: Rahul, Priya", "\nGroup: Priya, Rahul",
    "\nPriya, Rahul", "\nRahul, Priya",
    "\nRahul [WhatsApp]", "\nRahul • WhatsApp",
    "\nRahul – WhatsApp", "\nRahul on WhatsApp",
    "\nRahul via WhatsApp", "\nRahul ke naam",
    "\nRahul kade", "\nRahul kade pathva",
    "\nराहुलकडे", "\nराहुलकडे पाठवा",
    "\nराहुल को भेजना है", "\nRahul ko bhejna hai",
    "\nForwarded to Rahul", "\nFwd: Rahul",
    "\nQuoted: Rahul", "\nIn reply to Rahul",
    "\nOriginally from Rahul", "\nFrom: Rahul",
    "\nDear Rahul", "\nHi Rahul", "\nHello Rahul",
    "\nAttention: Rahul", "\nDeliver to Rahul",
    "\nPing Rahul", "\nNotify Rahul",
    "\nCc: Rahul, Priya", "\nBcc: Rahul",
    "\nPriyanka ke liye", "\nPriya Sharma ke liye",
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
    "Group: Rahul, Priya", "Rahul [WhatsApp]",
    "Dear Rahul", "Forwarded to Rahul",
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
    [Element("ex", "button", "Group: Rahul, Priya")],
    [Element("ex", "button", "Rahul [WhatsApp]")],
    [Element("ex", "button", "Dear Rahul")],
    [Element("ex", "button", "Forwarded to Rahul")],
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
    "\nPriya [WhatsApp]", "\nDear Priya",
    "\nForwarded to Priya", "\nGroup: Priya",
    "\nPriya ke liye", "\nFrom: Priya",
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
