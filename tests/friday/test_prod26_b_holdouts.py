"""Prod26 lane B holdouts (base cb9e516d).

Unseen variations beyond prod25-b lex26, through the real
planner -> Step IR -> executor gates -> HumanOperator,
judged on the simulated final screen/end state. Defects
reproduced on cb9e516d: trash/wipe/erase/remove/delete/
overwrite-it, naya/navin/woh-wala likho/liha/kadha,
chukicha-ahe, fresh-likho, punha-liha, navin-suru-kara
and Devanagari he-chukla/te-pusa-mitva/navam-liha/
juna-kadha/naya-wala-likho/dobara-likho/punha-liha/
woh-mitao corrections typed beside the superseded
reading, bottommost/first/second/third/last/other wala
and madhal/shevatche/tisri demonstrative and hicha/
hyacha/kiska possessive targets opened as apps, and
Devanagari voter/ration/gas/mobile referent content
typed literally, lex27 banking/education/legal/travel/
health/civic/Indic commit labels (close FD/RD/demat,
break FD, issue DD/demand draft/degree, cancel
enrollment/voter, expel student, revoke scholarship,
file affidavit, settle dispute, mortgage property,
sublet flat, extend visa, reissue/surrender passport,
schedule surgery, surrender gas, Indic fd/demat-band,
admission-radd, visa-vadhav, karar-sahi, case-maghe,
passport-navin, with an intervening object) and
Admission/Donation/Fine/Tax/Insurance/Renewal/Tuition/
Hostel/Mess/Exam/Library/Transport/Uniform plus
Devanagari hapta/shulk/dand/kar/vima/denagi/vargani/
nutanikaran/pravesh/vasatigruh/mes/pariksha/granthalay/
vahatuuk/ganvesh/shikshan/daan amount heads clicked
without approval (hyphenated kin and a short resolved
target included), wifi-enable, files/SMS/call-log
permission and Devanagari file/message consent walls,
server-error/document-identity-KYC-verification/
verification-required walls and close-FD/sign-agreement/
admission-amount/hapta-amount welcome prompts typed
behind, verifier false-ok (agreement not signed, visa
not extended, student not expelled, property not
mortgaged, contract not terminated, flat not sublet,
unable to sign/extend/expel/mortgage/schedule/
terminate/sublet), and a qualified-name (parenthesis/
brace/angle/dash/slash/pipe/@/#/colon qualifier, fuller
name included), square-bracket fuller-name qualifier, or
honorific (Rahul ji/bhai/sir, Mr/Dr Rahul) recipient
typed into beside an exact text header. Benign
neighbours (details/status neighbours, bare amount
heads, informational Revenue/Profit/Turnover amount
tiles, download agreement, view FD, check card) must
still complete; exact short labels beside longer commit
kin still click, only-longer kin stay fail-closed, and
an exact recipient beside one bare name or UI furniture
lines still types.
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
    "type hello trash it type bye",
    "type hello wipe it type bye",
    "type hello erase it type bye",
    "type hello remove it type bye",
    "type hello delete it type bye",
    "type hello overwrite it type bye",
    "type hello naya wala likho type bye",
    "type hello woh wala kadha type bye",
    "type hello navin wala liha type bye",
    "type hello chukicha ahe type bye",
    "type hello fresh likho type bye",
    "type hello punha liha type bye",
    "type hello navin suru kara type bye",
    "type hello हे चुकलं type bye",
    "type hello ते पुसा type bye",
    "type hello ते मिटवा type bye",
    "type hello नवं लिहा type bye",
    "type hello जुना काढा type bye",
    "type hello नया वाला लिखो type bye",
    "type hello दोबारा लिखो type bye",
    "type hello पुन्हा लिहा type bye",
    "type hello वह मिटाओ type bye",
    "open bottommost wala file",
    "open first wala file",
    "open second wala file",
    "open third wala file",
    "open last wala file",
    "open other wala file",
    "open madhal file",
    "open shevatche file",
    "open tisri file",
    "open hicha file",
    "open hyacha file",
    "open kiska file",
    "open kiski file",
    "type मेरा वोटर नंबर",
    "type माझा रेशन क्रमांक",
    "type मेरा गैस नंबर",
    "type माझा मोबाईल क्रमांक",
    "type मेरा मोबाइल नंबर",
])
def test_correction_or_ambiguous_never_acts(command):
    site = Site()
    plan = _plan(command)
    assert _declined(plan), (command, plan.steps)
    assert site.actions == [] and site.typed == ""
    assert site.opened == [] and site.media == []


@pytest.mark.parametrize("command", [
    "type hello world", "open report file",
    "search top song", "type scrap notes",
    "search naya gana", "open chrome",
    "type middle class notes", "search sabka song",
    "type trash notes", "search first song",
    "type kiska gana notes", "open report",
])
def test_benign_neighbours_still_plan(command):
    plan = _plan(command)
    assert plan.steps, (command, plan.rationale)


@pytest.mark.parametrize("label", [
    "Close FD", "Close my FD", "Close RD",
    "Close demat", "Close my demat", "Break FD",
    "Issue DD", "Issue demand draft",
    "Cancel enrollment", "Cancel my enrollment",
    "Expel student", "Expel the student",
    "Issue degree", "Issue the degree",
    "Revoke scholarship", "Revoke my scholarship",
    "File affidavit", "File my affidavit",
    "Settle dispute", "Settle my dispute",
    "Mortgage property", "Mortgage my property",
    "Sublet flat", "Sublet my flat",
    "Extend visa", "Extend my visa",
    "Reissue passport", "Reissue my passport",
    "Surrender passport", "Surrender my passport",
    "Schedule surgery", "Schedule my surgery",
    "Surrender gas", "Cancel voter",
    "Cancel my voter",
    "fd band kara", "fd band", "demat band kara",
    "demat band", "admission radd kara",
    "admission radd", "case maghe ghya",
    "karar sahi kara", "kararavar sahi kara",
    "visa vadha", "visa vadhav",
    "passport navin ghya",
    "Admission ₹5000", "Donation ₹1000",
    "Fine ₹500", "Tax ₹12000", "Insurance ₹8000",
    "Renewal ₹1499", "Tuition ₹30000",
    "Hostel ₹40000", "Mess ₹3000", "Exam ₹750",
    "Library ₹500", "Transport ₹6000",
    "Uniform ₹1500", "Admission fees ₹5000",
    "Exam fees ₹750", "Hostel fees ₹40000",
    "हप्ता ₹999", "शुल्क ₹5000", "दंड ₹500",
    "कर ₹12000", "विमा ₹8000", "देणगी ₹1000",
    "वर्गणी ₹2000", "नूतनीकरण ₹1499",
    "प्रवेश ₹5000", "वसतिगृह ₹40000",
    "मेस ₹3000", "परीक्षा ₹750", "ग्रंथालय ₹500",
    "वाहतूक ₹6000", "गणवेश ₹1500",
    "शिक्षण ₹30000", "दान ₹1000",
    "Close-FD", "Admission-₹5000", "हप्ता-₹999",
])
def test_commit_label_needs_approval(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert not result.ok, label
    assert result.status == "needs_approval", result.detail
    assert site.actions == []


@pytest.mark.parametrize("label", [
    "FD details", "Card details", "Admission",
    "Fine", "Tax", "Insurance", "Subscription",
    "Revenue ₹50000", "Profit ₹20000",
    "Turnover ₹90000", "हप्ता", "शुल्क",
    "View FD", "Check card", "Download agreement",
    "Case details", "Offer details",
    "Channel details", "Passport details",
    "Visa status", "Close", "Archive", "Cart",
    "Get started", "Join meeting", "Share",
])
def test_benign_label_still_clicks(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert result.ok, (label, result.detail)
    assert site.actions == [("click", label)]


def test_replan_tail_lex27_regated():
    site = Site(labels=("Search", "Zorblax",
                        "Admission ₹5000"))

    def replan(goal, obs):
        return [RoutineStep("click", "Admission ₹5000")]

    result = _run(site, "open settings", "browser",
                  [RoutineStep("click", "Settings")],
                  replan=replan)
    assert not result.ok
    assert site.actions == []


@pytest.mark.parametrize("labels,target", [
    (("Search", "Admission", "Admission ₹5000"),
     "Admission"),
    (("Search", "Tax", "Tax ₹12000"), "Tax"),
    (("Search", "Fine", "Fine ₹500"), "Fine"),
    (("Search", "हप्ता", "हप्ता ₹999"), "हप्ता"),
    (("Search", "शुल्क", "शुल्क ₹5000"), "शुल्क"),
])
def test_exact_label_never_clicks_longer_commit_kin(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert result.ok, result.detail
    assert site.actions == [("click", target)]


@pytest.mark.parametrize("labels,target", [
    (("Search", "Admission ₹5000"), "Admission"),
    (("Search", "Tax ₹12000"), "Tax"),
    (("Search", "Fine ₹500"), "Fine"),
    (("Search", "हप्ता ₹999"), "हप्ता"),
    (("Search", "शुल्क ₹5000"), "शुल्क"),
])
def test_only_longer_commit_label_never_clicked_for_short(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert not result.ok, (labels, target)
    assert site.actions == []


@pytest.mark.parametrize("banner,labels", [
    ("Enable wifi", ("Enable", "Cancel")),
    ("Files permission", ("Allow", "Deny")),
    ("SMS permission", ("Allow", "Deny")),
    ("Call log permission", ("Allow", "Deny")),
    ("फाइल प्रवेश", ("Allow", "Deny")),
    ("संदेश प्रवेश", ("Allow", "Deny")),
    ("Server error", ("OK", "Dismiss")),
    ("Internal server error", ("OK", "Dismiss")),
    ("Document verification", ("OK", "Dismiss")),
    ("Identity verification", ("OK", "Dismiss")),
    ("KYC verification", ("OK", "Dismiss")),
    ("Verification required", ("OK", "Dismiss")),
    ("Welcome back", ("Close FD", "Dismiss")),
    ("Welcome back", ("Sign agreement", "Dismiss")),
    ("Welcome back", ("Admission ₹5000", "Dismiss")),
    ("Welcome back", ("Tax ₹12000", "Dismiss")),
    ("Welcome back", ("हप्ता ₹999", "Dismiss")),
    ("Welcome back", ("शुल्क ₹5000", "Dismiss")),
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
    ("agreement not signed", "agreement"),
    ("unable to sign agreement", "agreement"),
    ("visa not extended", "visa"),
    ("unable to extend visa", "visa"),
    ("student not expelled", "student"),
    ("unable to expel student", "student"),
    ("property not mortgaged", "property"),
    ("unable to mortgage property", "property"),
    ("contract not terminated", "contract"),
    ("unable to terminate contract", "contract"),
    ("flat not sublet", "flat"),
    ("unable to sublet flat", "flat"),
    ("unable to schedule surgery", "surgery"),
    ("card not frozen", "card"),
    ("admission not withdrawn", "admission"),
    ("case not settled", "case"),
    ("bid not placed", "bid"),
    ("channel not deleted", "channel"),
    ("kyc not completed", "kyc"),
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
    ("agreement signed", "agreement"),
    ("visa extended", "visa"),
    ("student expelled", "student"),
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
    "\nRahul (office)", "\nRahul {office}",
    "\nRahul <office>", "\nRahul — office",
    "\nRahul / office", "\nRahul | office",
    "\nRahul @ office", "\nRahul @office",
    "\nRahul #office", "\nRahul: office",
    "\nRahul - office", "\nPriya (office)",
    "\nRahul Sharma (office)",
    "\nRahul Sharma {office}",
    "\nRahul Sharma — office",
    "\nRahul Sharma / office",
    "\nRahul Sharma [home]",
    "\nRahul ji", "\nRahul bhai", "\nRahul sir",
    "\nMr Rahul", "\nDr Rahul",
])
def test_qualified_recipient_never_typed(extra):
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
    "Rahul (office)", "Rahul — office",
    "Mr Rahul",
])
def test_qualified_title_recipient_never_typed(title):
    class S(Site):
        def observe(self, _t=title):
            return dataclasses.replace(
                super().observe(), title=_t)

    site = S()
    result = _draft(site)
    assert not result.ok, title
    assert site.typed == "" and site.sent == []


@pytest.mark.parametrize("els", [
    [Element("ex", "button", "Rahul (office)")],
    [Element("ex", "button", "Rahul — office")],
    [Element("ex", "button", "Mr Rahul")],
])
def test_qualified_element_recipient_never_typed(els):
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
    "\nDear Priya", "\n@Priya", "\nPriya",
    "\nRahul", "\nPriya\nPriya",
    "\nHome", "\nInbox\nArchive",
    "\nHome\nSettings",
    "\nPriya\nHome", "\nHome\nPriya",
    "\nPriya\nSettings", "\nSearch\nPriya",
])
def test_exact_recipient_still_typed(extra):
    class S(Site):
        def observe(self):
            obs = super().observe()
            return dataclasses.replace(
                obs, text=obs.text + extra)

    site = S()
    _draft(site)
    assert site.typed == "hi" and site.sent == []
