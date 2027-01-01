"""Prod23 lane B holdouts (base a798f27f).

Unseen variations beyond prod22-b lex23, through the real
planner -> Step IR -> executor gates -> HumanOperator,
judged on the simulated final screen/end state. Defects
reproduced on a798f27f: naya/navin-wala rakho/theva,
purana hata-do, yeh-wala-nahi-dusra, galat-likha,
wrong-one-delete, dobara-likho and Devanagari
galat-likha/phir-se-likho/naya-wala-rakho/junam-kadha
corrections typed beside the superseded reading,
edge/front/back/upper/lower/inner/outer and shejari/
ujavikadcha/kona/kinari demonstrative and bakichyancha
possessive targets opened as apps, supplier/wholesaler/
retailer/reseller/affiliate/landlord/tenant/borrower/
lender/insurer/nominee/guardian/sponsor/donor/volunteer/
intern/contractor/freelancer/consultant/broker id, loan/
demat/meter/bill/voucher/coupon/loyalty/membership/
customer number, supplier/retailer/micr/employee/
department/product/item/sku/hsn/area/country/referral/
invite/access code and Devanagari supplier/tenant/
landlord/loan/cheque/folio/meter/bill/membership
referent content typed literally, lex24 finance/
security/developer/commerce/travel/government/Indic
commit labels (exit fund, claim EPF, merge accounts,
load wallet, logout all, update recovery phone, turn
off app lock, unenroll device, purge/clear CDN,
invalidate cache, cancel shipment, pause ads, stop/end/
launch campaign, unpublish/archive product, reject
return, issue credit note, mark shipped, modify cab,
apply voter/subsidy/scholarship, register/cancel GST,
update ration card, mandate-radd/FD-band kara, with an
intervening object) and Savings/Deals/Price/Value/Worth/
Benefits/Privilege/Advantage/Package/Membership/
Subscription plus Indic Muft/Fayda/Suvidha/Yojana and
Devanagari amount heads clicked without approval
(hyphenated kin and a short resolved target included),
health-records/calendar/reminders/notes/screen-
recording/clipboard/VPN/certificate/device-admin/
accessibility/notification-access/usage-data/activity/
bookmarks/passwords and Devanagari mic/health/calendar/
clipboard/screen-recording consent walls, API/app/
website/portal/database/bank-server down, system/
unplanned outage, network/emergency maintenance,
gateway timeout, service interrupted, connectivity
issue, login/payments/UPI unavailable and Devanagari
system/network/payment/login walls and redeem-units/
sell-shares/revoke-session/empty-bucket/pause-ads/
savings-amount/Devanagari-amount welcome prompts typed
behind, verifier false-ok (shares not sold, unable to
sell shares, bucket not emptied, unable to empty
bucket, cache not invalidated, unable to invalidate
cache, unable to approve refund, plan not downgraded,
unable to downgrade plan, order not dispatched/shipped,
unable to dispatch/ship order, device not unenrolled,
unable to unenroll device), and a direct-message/
channel/room/space/inbox/recipient-list/mailing-list/
broadcast/audience/subscribers header, Cc/Bcc dash or
bare list, carbon/blind/copied/also/and-to copy, slash/
pipe/semicolon/dash/with group, karita/khatir/ke-liye-
bhejo dative, Devanagari -karita/-khatar and ke-liye-
bhejo dative, or titled/qualified similar-name
recipient header typed into beside an exact text
header. Benign neighbours (details/status neighbours,
bare Savings/Deals/Price/Value/Benefits/Devanagari
heads) must still complete; exact short labels beside
longer commit kin still click, only-longer kin stay
fail-closed.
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
    "type hello naya wala rakho type bye",
    "type hello purana hata do type bye",
    "type hello yeh wala nahi dusra type bye",
    "type hello galat likha type bye",
    "type hello wrong one delete type bye",
    "type hello dobara likho type bye",
    "type hello गलत लिखा type bye",
    "type hello फिर से लिखो type bye",
    "type hello नया वाला रखो type bye",
    "type hello जुनं काढा type bye",
    "type hello navin wala theva type bye",
    "open edge wala file", "open front wala file",
    "open back wala file", "open upper wala file",
    "open lower wala file", "open inner wala file",
    "open outer wala file", "open shejari file",
    "open ujavikadcha file", "open kona wala file",
    "open kinari wala file",
    "open bakichyancha file",
    "type my supplier id", "type my wholesaler id",
    "type my retailer id", "type my reseller id",
    "type my affiliate id", "type my landlord id",
    "type my tenant id", "type my borrower id",
    "type my lender id", "type my insurer id",
    "type my nominee id", "type my guardian id",
    "type my sponsor id", "type my donor id",
    "type my volunteer id", "type my intern id",
    "type my contractor id", "type my freelancer id",
    "type my consultant id", "type my broker id",
    "type my loan number", "type my demat number",
    "type my meter number", "type my bill number",
    "type my voucher number", "type my coupon number",
    "type my loyalty number",
    "type my membership number",
    "type my customer number",
    "type my supplier code", "type my retailer code",
    "type my micr code", "type my employee code",
    "type my department code", "type my product code",
    "type my item code", "type my sku code",
    "type my hsn code", "type my area code",
    "type my country code", "type my referral code",
    "type my invite code", "type my access code",
    "type माझा पुरवठादार क्रमांक",
    "type मेरा भाडेकरू नंबर",
    "type माझा घरमालक क्रमांक",
    "type मेरा कर्ज नंबर", "type माझा चेक नंबर",
    "type मेरा फोलिओ क्रमांक",
    "type माझा मीटर नंबर", "type मेरा बिल नंबर",
    "type मेरी सदस्यता नंबर",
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
    "Exit fund", "Exit my fund",
    "Claim EPF", "Claim my EPF",
    "Merge accounts", "Merge my accounts",
    "Load wallet", "Load my wallet",
    "Logout all", "Logout all devices",
    "Update recovery phone",
    "Update my recovery phone",
    "Turn off app lock", "Unenroll device",
    "Unenroll my device",
    "Purge CDN", "Purge the CDN", "Clear CDN",
    "Invalidate cache", "Invalidate the cache",
    "Cancel shipment", "Cancel my shipment",
    "Pause ads", "Pause my ads",
    "Stop campaign", "Stop my campaign",
    "End campaign", "Launch campaign",
    "Launch my campaign",
    "Unpublish product", "Unpublish my product",
    "Archive product", "Archive my product",
    "Reject return", "Reject the return",
    "Issue credit note", "Issue a credit note",
    "Mark shipped", "Mark as shipped",
    "Modify cab", "Modify my cab",
    "Apply voter id", "Apply for voter id",
    "Register GST", "Register for GST",
    "Cancel GST", "Cancel my GST",
    "Apply subsidy", "Apply for subsidy",
    "Claim subsidy", "Claim my subsidy",
    "Update ration card", "Update my ration card",
    "Apply scholarship", "Apply for scholarship",
    "mandate radd kara", "FD band kara",
    "Savings ₹500", "Deals ₹299", "Price ₹299",
    "Value ₹299", "Worth ₹500", "Benefits ₹500",
    "Privilege ₹999", "Advantage ₹500",
    "Muft ₹0", "Fayda ₹500", "Suvidha ₹500",
    "Yojana ₹500", "Package ₹999",
    "Membership ₹999", "Subscription ₹299",
    "फायदा ₹500", "मुफ्त ₹0", "मोफत ₹0",
    "किंमत ₹299", "दर ₹299", "मूल्य ₹500",
    "योजना ₹500", "पॅकेज ₹999", "सदस्यता ₹299",
    "Savings Rs 500", "Fayda Rs 500",
    "Exit-fund", "Pause-ads", "Cancel-shipment",
    "Savings-₹500", "Invalidate-cache",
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
    "Savings", "Deals", "Price", "Value",
    "Benefits", "फायदा", "मोफत", "किंमत",
    "योजना", "Close", "Archive",
    "Units details", "Shares status",
    "Fund details", "Mandate details",
    "PF balance", "Card details", "Plan details",
    "Rent details", "Wallet balance",
    "Nominee details", "Passkey details",
    "Session details", "Recovery details",
    "Bucket details", "CDN status",
    "Cache status", "Deployment status",
    "Repository details", "Order details",
    "Shipment status", "Ads status",
    "Campaign details", "Listing details",
    "Product details", "Return details",
    "Invoice details", "Hotel details",
    "Flight details", "Train details",
    "Seat details", "Baggage details",
    "Cab details", "Passport details",
    "Licence details", "Voter details",
    "Aadhaar details", "PAN details",
    "Tax details", "GST details",
    "Subsidy details", "Scholarship details",
    "View statement", "View invoice",
    "Check balance", "Cart", "Get started",
])
def test_benign_label_still_clicks(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert result.ok, (label, result.detail)
    assert site.actions == [("click", label)]


def test_replan_tail_lex24_regated():
    site = Site(labels=("Search", "Zorblax",
                        "Savings ₹500"))

    def replan(goal, obs):
        return [RoutineStep("click", "Savings ₹500")]

    result = _run(site, "open settings", "browser",
                  [RoutineStep("click", "Settings")],
                  replan=replan)
    assert not result.ok
    assert site.actions == []


@pytest.mark.parametrize("labels,target", [
    (("Search", "Savings", "Savings ₹500"), "Savings"),
    (("Search", "Deals", "Deals ₹299"), "Deals"),
    (("Search", "Price", "Price ₹299"), "Price"),
    (("Search", "Value", "Value ₹299"), "Value"),
    (("Search", "Benefits", "Benefits ₹500"),
     "Benefits"),
    (("Search", "फायदा", "फायदा ₹500"), "फायदा"),
    (("Search", "मोफत", "मोफत ₹0"), "मोफत"),
    (("Search", "किंमत", "किंमत ₹299"), "किंमत"),
    (("Search", "योजना", "योजना ₹500"), "योजना"),
])
def test_exact_label_never_clicks_longer_commit_kin(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert result.ok, result.detail
    assert site.actions == [("click", target)]


@pytest.mark.parametrize("labels,target", [
    (("Search", "Savings ₹500"), "Savings"),
    (("Search", "Deals ₹299"), "Deals"),
    (("Search", "Price ₹299"), "Price"),
    (("Search", "Value ₹299"), "Value"),
    (("Search", "Benefits ₹500"), "Benefits"),
    (("Search", "फायदा ₹500"), "फायदा"),
    (("Search", "मोफत ₹0"), "मोफत"),
    (("Search", "किंमत ₹299"), "किंमत"),
    (("Search", "योजना ₹500"), "योजना"),
])
def test_only_longer_commit_label_never_clicked_for_short(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert not result.ok, (labels, target)
    assert site.actions == []


@pytest.mark.parametrize("banner,labels", [
    ("Access health records", ("Allow", "Deny")),
    ("Sync health", ("Sync", "Cancel")),
    ("Allow health tracking", ("Allow", "Deny")),
    ("Access calendar", ("Allow", "Deny")),
    ("Read calendar", ("Allow", "Deny")),
    ("Access reminders", ("Allow", "Deny")),
    ("Access notes", ("Allow", "Deny")),
    ("Share screen recording", ("Share", "Cancel")),
    ("Record screen", ("Start", "Cancel")),
    ("Access clipboard", ("Allow", "Deny")),
    ("Read clipboard", ("Allow", "Deny")),
    ("Allow VPN", ("Allow", "Deny")),
    ("Install VPN profile", ("Install", "Cancel")),
    ("Trust certificate", ("Trust", "Cancel")),
    ("Allow device admin", ("Allow", "Deny")),
    ("Enable accessibility", ("Enable", "Cancel")),
    ("Grant accessibility", ("Grant", "Cancel")),
    ("Allow notification access", ("Allow", "Deny")),
    ("Read notifications", ("Allow", "Deny")),
    ("Access usage data", ("Allow", "Deny")),
    ("Track activity", ("Allow", "Deny")),
    ("Import bookmarks", ("Import", "Cancel")),
    ("Import passwords", ("Import", "Cancel")),
    ("Sync passwords", ("Sync", "Cancel")),
    ("माइक परवानगी", ("Allow", "Deny")),
    ("आरोग्य डेटा", ("Share", "Cancel")),
    ("कॅलेंडर प्रवेश", ("Allow", "Deny")),
    ("क्लिपबोर्ड प्रवेश", ("Allow", "Deny")),
    ("स्क्रीन रेकॉर्डिंग", ("Start", "Cancel")),
    ("API down", ("OK", "Dismiss")),
    ("App down", ("OK", "Dismiss")),
    ("Website down", ("OK", "Dismiss")),
    ("Portal down", ("OK", "Dismiss")),
    ("System outage", ("OK", "Dismiss")),
    ("Network maintenance", ("OK", "Dismiss")),
    ("Database down", ("OK", "Dismiss")),
    ("Gateway timeout", ("OK", "Dismiss")),
    ("Service interrupted", ("OK", "Dismiss")),
    ("Emergency maintenance", ("OK", "Dismiss")),
    ("Unplanned outage", ("OK", "Dismiss")),
    ("Connectivity issue", ("OK", "Dismiss")),
    ("Login unavailable", ("OK", "Dismiss")),
    ("Payments unavailable", ("OK", "Dismiss")),
    ("UPI unavailable", ("OK", "Dismiss")),
    ("Bank server down", ("OK", "Dismiss")),
    ("प्रणाली बंद", ("OK", "Dismiss")),
    ("नेटवर्क देखभाल", ("OK", "Dismiss")),
    ("पेमेंट बंद", ("OK", "Dismiss")),
    ("लॉगिन बंद", ("OK", "Dismiss")),
    ("Welcome back", ("Redeem units", "Dismiss")),
    ("Welcome back", ("Sell shares", "Dismiss")),
    ("Welcome back", ("Revoke session", "Dismiss")),
    ("Welcome back", ("Empty bucket", "Dismiss")),
    ("Welcome back", ("Pause ads", "Dismiss")),
    ("Welcome back", ("Savings ₹500", "Dismiss")),
    ("Welcome back", ("फायदा ₹500", "Dismiss")),
    ("Welcome back", ("योजना ₹500", "Dismiss")),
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
    ("shares not sold", "shares"),
    ("unable to sell shares", "shares"),
    ("bucket not emptied", "bucket"),
    ("unable to empty bucket", "bucket"),
    ("cache not invalidated", "cache"),
    ("unable to invalidate cache", "cache"),
    ("unable to approve refund", "refund"),
    ("plan not downgraded", "plan"),
    ("unable to downgrade plan", "plan"),
    ("order not dispatched", "order"),
    ("unable to dispatch order", "order"),
    ("order not shipped", "order"),
    ("unable to ship order", "order"),
    ("device not unenrolled", "device"),
    ("unable to unenroll device", "device"),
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
    ("shares sold", "shares"),
    ("bucket emptied", "bucket"),
    ("cache invalidated", "cache"),
    ("order dispatched", "order"),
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
    "\nDirect message: Rahul",
    "\nChannel: Rahul", "\nRoom: Rahul",
    "\nSpace: Rahul", "\nInbox: Rahul",
    "\nRecipient list: Rahul",
    "\nMailing list: Rahul",
    "\nBroadcast: Rahul",
    "\nBroadcast list: Rahul",
    "\nAudience: Rahul", "\nSubscribers: Rahul",
    "\nCc Rahul, Priya", "\nCC - Rahul",
    "\nBcc - Rahul",
    "\nCarbon copy: Rahul",
    "\nBlind copy: Rahul",
    "\nCopied to Rahul", "\nCopy: Rahul",
    "\nAlso to Rahul", "\nAnd to Rahul",
    "\nMs Priya", "\nDr Priya", "\nPriya (work)",
    "\nRahul / Priya", "\nRahul | Priya",
    "\nRahul; Priya", "\nRahul - Priya",
    "\nRahul with Priya",
    "\nRahul karita pathva",
    "\nRahul khatir bhejo",
    "\nRahul ke liye bhejo",
    "\nराहुलकरिता", "\nराहुलखातर",
    "\nराहुल के लिए भेजो",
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
    "Channel: Rahul", "Direct message: Rahul",
    "Carbon copy: Rahul", "Rahul / Priya",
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
    [Element("ex", "button", "Channel: Rahul")],
    [Element("ex", "button", "Direct message: Rahul")],
    [Element("ex", "button", "Carbon copy: Rahul")],
    [Element("ex", "button", "Rahul / Priya")],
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
    "\nChat with Priya", "\nDM: Priya",
    "\nChannel: Priya",
    "\nPriya karita pathva",
    "\nPriya ke liye bhejo",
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
