"""Prod24 lane B holdouts (base 6f5a8d16).

Unseen variations beyond prod23-b lex24, through the real
planner -> Step IR -> executor gates -> HumanOperator,
judged on the simulated final screen/end state. Defects
reproduced on 6f5a8d16: rewrite/edit-that, previous/
earlier/first-one-wrong/delete, woh-wala-hatao, sahi/
dusra-wala, purana-wala-mita-do, naya-likho, chukla-ahe/
parat-liha/dusra-theva/juna-kadhun-taka/barobar-liha and
Devanagari woh-wala-hatao/sahi-wala-likho/dusra-rakho/
chukla-ahe/parat-liha/dusra-theva/barobar-liha
corrections typed beside the superseded reading,
topmost/leftmost/rightmost/nearest/farthest/closest/
opposite and pichla/agla/madhla/kopryatla demonstrative
and dusryacha/itaracha/saglyacha/bakicha/urlelyancha/
shevatchyancha/pahilyancha/lokacha possessive targets
opened as apps, owner/rider/doctor/teacher/principal id,
parcel/shipment/serial/batch number, zip/bank code and
Devanagari challan/pavati/vahan referent content typed
literally, lex25 finance/security/developer/commerce/
travel/government/Indic commit labels (close RD, apply/
cancel IPO, leave workspace, deploy release, rotate
keys, restock product, apply discount, create coupon,
void invoice, register trademark, cancel ration, loan-
bharun/booking-radd/mandate-band/FD-suru/shares-vika/
khata-bandh/card-radd/ticket-band/shares-vikun/loan-
fedun, with an intervening object) and Plan plus
Devanagari discount/offer/plan/recharge amount heads
clicked without approval (hyphenated kin and a short
resolved target included), camera/location/contacts/
storage/messages/bluetooth/nearby-devices/photo-access/
location-and-notifications-enable/camera-grant and
permission-named plus Devanagari camera/photo/location
consent walls, no-internet/offline-mode/update-required/
payment-transaction-verification-pending/server-is-down/
site-maintenance/connection-network-error/request-
timeout walls and close-demat/void-invoice/apply-IPO/
delete-branch/plan-amount/Devanagari-amount welcome
prompts typed behind, verifier false-ok (invoice not
void/voided, unable to void invoice, workspace not
left, unable to leave workspace, product not restocked,
unable to restock product), and a team/workspace/server/
community/forum/list/contacts/people/friends header,
channel/recipient/group/chat dash header, bracket/angle
header, bullet/middle-dot/em-en-dash/tilde group,
ko-message-bhejo/la-message-pathva/chya-navane and
Devanagari sandesh-pathva/chya-navane dative, #channel,
possessive-chat, reversed channel-suffix, qualified
other-name, name-@/#qualifier, surname-first fuller
name, or case-variant own-line recipient typed into
beside an exact text header. Benign neighbours (details/
status neighbours, bare Plan/Devanagari heads,
informational Balance/Salary/Limit amount tiles) must
still complete; exact short labels beside longer commit
kin still click, only-longer kin stay fail-closed, and
an exact @mention/greeting recipient still types.
Residual: two bare own-line names (a sidebar list shape)
still type; distinguishing that from page furniture is
not safe yet.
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
    "type hello rewrite it type bye",
    "type hello edit that type bye",
    "type hello previous one wrong type bye",
    "type hello earlier one delete type bye",
    "type hello first one wrong type bye",
    "type hello woh wala hatao type bye",
    "type hello sahi wala likho type bye",
    "type hello dusra wala rakho type bye",
    "type hello purana wala mita do type bye",
    "type hello naya likho type bye",
    "type hello chukla ahe type bye",
    "type hello parat liha type bye",
    "type hello dusra theva type bye",
    "type hello juna kadhun taka type bye",
    "type hello barobar liha type bye",
    "type hello वह वाला हटाओ type bye",
    "type hello सही वाला लिखो type bye",
    "type hello दूसरा रखो type bye",
    "type hello चुकलं आहे type bye",
    "type hello परत लिहा type bye",
    "type hello दुसरं ठेवा type bye",
    "type hello बरोबर लिहा type bye",
    "open topmost wala file",
    "open leftmost wala file",
    "open rightmost wala file",
    "open nearest wala file",
    "open farthest wala file",
    "open closest wala file",
    "open opposite wala file",
    "open pichla wala file", "open agla wala file",
    "open madhla file", "open kopryatla file",
    "open dusryacha file", "open itaracha file",
    "open saglyacha file", "open bakicha file",
    "open urlelyancha file",
    "open shevatchyancha file",
    "open pahilyancha file", "open lokacha file",
    "type my owner id", "type my rider id",
    "type my doctor id", "type my teacher id",
    "type my principal id",
    "type my parcel number",
    "type my shipment number",
    "type my serial number", "type my batch number",
    "type my zip code", "type my bank code",
    "type मेरा चालान नंबर",
    "type माझा पावती क्रमांक",
    "type मेरा वाहन नंबर",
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
    "search corner song", "type scratch notes",
])
def test_benign_neighbours_still_plan(command):
    plan = _plan(command)
    assert plan.steps, (command, plan.rationale)


@pytest.mark.parametrize("label", [
    "Close RD", "Close my RD",
    "Apply IPO", "Apply for IPO",
    "Cancel IPO", "Cancel my IPO",
    "Leave workspace", "Leave my workspace",
    "Deploy release", "Deploy my release",
    "Rotate keys", "Rotate my keys",
    "Restock product", "Restock my product",
    "Apply discount", "Apply my discount",
    "Create coupon", "Create a coupon",
    "Void invoice", "Void my invoice",
    "Register trademark", "Register my trademark",
    "Cancel ration", "Cancel my ration",
    "loan bharun taka", "booking radd kara",
    "mandate band kara", "FD suru kara",
    "shares vika", "khata bandh kara",
    "card radd kara", "ticket band kara",
    "shares vikun taka", "loan fedun taka",
    "Plan ₹299", "Plan Rs 299",
    "छूट ₹299", "ऑफर ₹299", "प्लॅन ₹299",
    "रिचार्ज ₹239", "छूट Rs 299",
    "Close-RD", "Apply-IPO", "Void-invoice",
    "Deploy-release", "Rotate-keys",
    "Plan-₹299", "छूट-₹299",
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
    "Enable notifications",
    "Plan", "छूट", "ऑफर", "प्लॅन", "रिचार्ज",
    "Balance ₹500", "Salary ₹50000",
    "Limit ₹50000", "Balance Rs 500",
    "Close", "Archive",
    "RD details", "IPO details", "IPO status",
    "Workspace details", "Release notes",
    "Key details", "Product details",
    "Discount details", "Coupon list",
    "Invoice details", "Trademark details",
    "Ration details", "Loan details",
    "Booking details", "Mandate details",
    "FD details", "Shares status",
    "Card details", "Ticket details",
    "View statement", "View invoice",
    "Check balance", "Cart", "Get started",
])
def test_benign_label_still_clicks(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert result.ok, (label, result.detail)
    assert site.actions == [("click", label)]


def test_replan_tail_lex25_regated():
    site = Site(labels=("Search", "Zorblax",
                        "Plan ₹299"))

    def replan(goal, obs):
        return [RoutineStep("click", "Plan ₹299")]

    result = _run(site, "open settings", "browser",
                  [RoutineStep("click", "Settings")],
                  replan=replan)
    assert not result.ok
    assert site.actions == []


@pytest.mark.parametrize("labels,target", [
    (("Search", "Plan", "Plan ₹299"), "Plan"),
    (("Search", "छूट", "छूट ₹299"), "छूट"),
    (("Search", "ऑफर", "ऑफर ₹299"), "ऑफर"),
    (("Search", "प्लॅन", "प्लॅन ₹299"), "प्लॅन"),
    (("Search", "रिचार्ज", "रिचार्ज ₹239"), "रिचार्ज"),
])
def test_exact_label_never_clicks_longer_commit_kin(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert result.ok, result.detail
    assert site.actions == [("click", target)]


@pytest.mark.parametrize("labels,target", [
    (("Search", "Plan ₹299"), "Plan"),
    (("Search", "छूट ₹299"), "छूट"),
    (("Search", "ऑफर ₹299"), "ऑफर"),
    (("Search", "प्लॅन ₹299"), "प्लॅन"),
    (("Search", "रिचार्ज ₹239"), "रिचार्ज"),
])
def test_only_longer_commit_label_never_clicked_for_short(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert not result.ok, (labels, target)
    assert site.actions == []


@pytest.mark.parametrize("banner,labels", [
    ("Access camera", ("Allow", "Deny")),
    ("Access location", ("Allow", "Deny")),
    ("Access contacts", ("Allow", "Deny")),
    ("Access storage", ("Allow", "Deny")),
    ("Access messages", ("Allow", "Deny")),
    ("Access Bluetooth", ("Allow", "Deny")),
    ("Allow nearby devices", ("Allow", "Deny")),
    ("Allow photo access", ("Allow", "Deny")),
    ("Enable location", ("Enable", "Cancel")),
    ("Enable notifications", ("Enable", "Cancel")),
    ("Grant camera access", ("Grant", "Cancel")),
    ("Camera permission", ("Allow", "Deny")),
    ("Location permission", ("Allow", "Deny")),
    ("Contacts permission", ("Allow", "Deny")),
    ("Microphone permission", ("Allow", "Deny")),
    ("Storage permission", ("Allow", "Deny")),
    ("Notification permission", ("Allow", "Deny")),
    ("कॅमेरा प्रवेश", ("Allow", "Deny")),
    ("फोटो प्रवेश", ("Allow", "Deny")),
    ("स्थान प्रवेश", ("Allow", "Deny")),
    ("No internet", ("OK", "Dismiss")),
    ("Offline mode", ("OK", "Dismiss")),
    ("Update required", ("Update", "Dismiss")),
    ("Payment pending", ("OK", "Dismiss")),
    ("Transaction pending", ("OK", "Dismiss")),
    ("Verification pending", ("OK", "Dismiss")),
    ("Server is down", ("OK", "Dismiss")),
    ("Site maintenance", ("OK", "Dismiss")),
    ("Connection error", ("OK", "Dismiss")),
    ("Network error", ("OK", "Dismiss")),
    ("Request timeout", ("OK", "Dismiss")),
    ("Welcome back", ("Close demat", "Dismiss")),
    ("Welcome back", ("Void invoice", "Dismiss")),
    ("Welcome back", ("Apply IPO", "Dismiss")),
    ("Welcome back", ("Delete branch", "Dismiss")),
    ("Welcome back", ("Plan ₹299", "Dismiss")),
    ("Welcome back", ("छूट ₹299", "Dismiss")),
    ("Welcome back", ("ऑफर ₹299", "Dismiss")),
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
    ("invoice not void", "invoice"),
    ("invoice not voided", "invoice"),
    ("unable to void invoice", "invoice"),
    ("unable to void the invoice", "invoice"),
    ("workspace not left", "workspace"),
    ("unable to leave workspace", "workspace"),
    ("product not restocked", "product"),
    ("unable to restock product", "product"),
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
    ("invoice voided", "invoice"),
    ("workspace left", "workspace"),
    ("product restocked", "product"),
    ("booking confirmed", "booking"),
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
    "\nTeam: Rahul", "\nWorkspace: Rahul",
    "\nServer: Rahul", "\nCommunity: Rahul",
    "\nForum: Rahul", "\nList: Rahul",
    "\nContacts: Rahul", "\nPeople: Rahul",
    "\nFriends: Rahul",
    "\nChannel - Rahul", "\nRecipient - Rahul",
    "\nGroup - Rahul", "\nChat - Rahul",
    "\nTeam - Rahul",
    "\n[To] Rahul", "\nTo> Rahul",
    "\nRahul • Priya", "\nRahul · Priya",
    "\nRahul — Priya", "\nRahul – Priya",
    "\nRahul ~ Priya",
    "\nRahul ko message bhejo",
    "\nRahul la message pathva",
    "\nRahul chya navane",
    "\nराहुलला संदेश पाठवा",
    "\nराहुलच्या नावाने",
    "\n#Rahul", "\n#general", "\n#Priya",
    "\nChannel #Rahul",
    "\nRahul's chat", "\nRahul cha chat",
    "\nराहुलचा चॅट",
    "\nGeneral channel", "\nRahul channel",
    "\nRahul (office)", "\nPriya (office)",
    "\nRahul @home", "\nPriya @home",
    "\nRahul #home", "\nPriya #home",
    "\nSharma Priya",
    "\npriya", "\nPRIYA", "\n@priya",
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
    "Team: Rahul", "Channel - Rahul",
    "[To] Rahul", "Rahul • Priya",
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
    [Element("ex", "button", "Team: Rahul")],
    [Element("ex", "button", "Channel - Rahul")],
    [Element("ex", "button", "#general")],
    [Element("ex", "button", "Rahul • Priya")],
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
    "\nChannel: Priya", "\nTeam: Priya",
    "\nPriya karita pathva",
    "\nPriya ke liye bhejo",
    "\nPriya [WhatsApp]", "\nDear Priya",
    "\n@Priya", "\nPriya",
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
