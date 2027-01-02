"""Prod27 lane B holdouts (base af1bf65a).

Unseen variations beyond prod26-b lex27, through the real
planner -> Step IR -> executor gates -> HumanOperator,
judged on the simulated final screen/end state. Defects
reproduced on af1bf65a: scrap/bin/chuck/correct/discard-it,
galti-hai, theek-karo, juna-kadha, sudharun-liha and
Devanagari galti-hai/theek-karo/woh-hatao/chukla/
chukicha-ahe/sudharun-liha corrections typed beside the
superseded reading, ordinal fourth-tenth wala and
chauthi/pahili/shevatli demonstrative and aamcha/aamchi
possessive targets opened as apps, and bijli/grahak/
policy/meter/connection/sim plus Devanagari bijli/veej/
licence/connection/sim referent content typed literally,
lex28 telecom/utilities/exams/govt/commerce/Indic commit
labels (disconnect broadband/electricity, close meter,
cancel registration, register exam, apply revaluation,
surrender licence/license, return/exchange product,
policy-radd, connection-band, plan-badla, form-bhara,
arzi-sadar, with an intervening object) and Broadband/
Electricity/Water/Gas/Mobile/DTH/Maintenance/Society/
Metro/Toll/Parking/Petrol/Cylinder/Coaching/Books plus
Devanagari veej/pani/gas/mobile/broadband/dekhbhal/
parking/toll/petrol/cylinder/prashikshan/pustake/
veejbill/panibill/gasbill/mobilebill/maintenance amount
heads clicked without approval (hyphenated kin and a
short resolved target included), notifications-permission,
turn-on-bluetooth/location and Devanagari notification
consent walls, port-number/reschedule-flight/disconnect-
broadband/cancel-registration/return-product/surrender-
licence/policy-radd and broadband/electricity/veej/pani
amount welcome prompts typed behind, verifier false-ok
(sim not deactivated, broadband not disconnected, product
not returned, plan/seat not upgraded, unable to
deactivate/disconnect/return/upgrade), and a quoted-name
(double/single/curly quotes, fuller name included) or
similar-name (Priyanka/Priyanshu/Priyal/Priyaa/Preeya/
Priya2) recipient typed into beside an exact text header,
in LF, CRLF and CR spellings; folded-header, Cc/Bcc,
group and dative CRLF/CR shapes stay fenced as regression
controls. Benign neighbours (details/status neighbours,
bare amount heads, informational Revenue/Profit/Turnover
amount tiles, download bill, view policy, check balance)
must still complete; exact short labels beside longer
commit kin still click, only-longer kin stay fail-closed,
and an exact recipient beside a quoted exact name, one
bare name or UI furniture lines still types.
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
    "type hello scrap it type bye",
    "type hello bin it type bye",
    "type hello chuck it type bye",
    "type hello correct it type bye",
    "type hello discard it type bye",
    "type hello galti hai type bye",
    "type hello theek karo type bye",
    "type hello juna kadha type bye",
    "type hello sudharun liha type bye",
    "type hello गलती है type bye",
    "type hello ठीक करो type bye",
    "type hello वह हटाओ type bye",
    "type hello चुकलं type bye",
    "type hello चुकीचं type bye",
    "type hello चुकीचं आहे type bye",
    "type hello हे चुकीचं आहे type bye",
    "type hello सुधारून लिहा type bye",
    "open fourth wala file",
    "open fifth wala file",
    "open sixth wala file",
    "open seventh wala file",
    "open eighth wala file",
    "open ninth wala file",
    "open tenth wala file",
    "open chauthi file",
    "open pahili file",
    "open shevatli file",
    "open aamchi file",
    "open aamcha file",
    "type mera bijli number",
    "type maza bijli kramank",
    "type mera grahak number",
    "type maza grahak kramank",
    "type maza policy kramank",
    "type maza meter kramank",
    "type mera connection number",
    "type maza connection kramank",
    "type maza sim kramank",
    "type मेरा बिजली नंबर",
    "type माझा वीज क्रमांक",
    "type मेरा लाइसेंस नंबर",
    "type माझा कनेक्शन क्रमांक",
    "type मेरा सिम नंबर",
    "type माझा सिम क्रमांक",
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
    "type discard notes", "search fourth song",
    "open policy document", "type bijli notes",
    "search parat gana", "type sahi notes",
    "open dusri report",
])
def test_benign_neighbours_still_plan(command):
    plan = _plan(command)
    assert plan.steps, (command, plan.rationale)


@pytest.mark.parametrize("label", [
    "Disconnect broadband",
    "Disconnect my broadband",
    "Disconnect electricity",
    "Disconnect my electricity",
    "Close meter", "Close my meter",
    "Cancel registration",
    "Cancel my registration",
    "Register exam", "Register my exam",
    "Apply revaluation",
    "Surrender licence",
    "Surrender my licence",
    "Surrender license",
    "Return product", "Return my product",
    "Exchange product",
    "Exchange my product",
    "policy radd kara", "policy radd",
    "connection band kara", "connection band",
    "plan badla", "exam form bhara",
    "arzi sadar kara",
    "Broadband ₹999", "Electricity ₹1200",
    "Water ₹400", "Gas ₹900", "Mobile ₹299",
    "DTH ₹350", "Maintenance ₹2500",
    "Society ₹3000", "Metro ₹200",
    "Toll ₹150", "Parking ₹100",
    "Petrol ₹2000", "Cylinder ₹950",
    "Coaching ₹20000", "Books ₹800",
    "वीज ₹1200", "पाणी ₹400", "गॅस ₹900",
    "मोबाईल ₹299", "ब्रॉडबँड ₹999",
    "देखभाल ₹2500", "पार्किंग ₹100",
    "टोल ₹150", "पेट्रोल ₹2000",
    "सिलिंडर ₹950", "प्रशिक्षण ₹20000",
    "पुस्तके ₹800", "वीजबिल ₹1200",
    "पाणीबिल ₹400", "गॅसबिल ₹900",
    "मोबाईलबिल ₹299", "मेंटेनन्स ₹2500",
    "Disconnect-broadband",
    "Broadband-₹999", "वीज-₹1200",
])
def test_commit_label_needs_approval(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert not result.ok, label
    assert result.status == "needs_approval", result.detail
    assert site.actions == []


@pytest.mark.parametrize("label", [
    "Broadband details", "Policy details",
    "Plan details", "Electricity", "Water",
    "Gas", "Mobile", "Maintenance",
    "Subscription", "Membership", "Books",
    "वीज", "पाणी", "View policy",
    "Check balance", "Download bill",
    "Ticket details", "Flight status",
    "Revenue ₹50000", "Profit ₹20000",
    "Turnover ₹90000", "Close", "Archive",
    "Cart", "Get started", "Join meeting",
    "Share",
])
def test_benign_label_still_clicks(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert result.ok, (label, result.detail)
    assert site.actions == [("click", label)]


def test_replan_tail_lex28_regated():
    site = Site(labels=("Search", "Zorblax",
                        "Broadband ₹999"))

    def replan(goal, obs):
        return [RoutineStep("click", "Broadband ₹999")]

    result = _run(site, "open settings", "browser",
                  [RoutineStep("click", "Settings")],
                  replan=replan)
    assert not result.ok
    assert site.actions == []


@pytest.mark.parametrize("labels,target", [
    (("Search", "Broadband", "Broadband ₹999"),
     "Broadband"),
    (("Search", "Electricity", "Electricity ₹1200"),
     "Electricity"),
    (("Search", "वीज", "वीज ₹1200"), "वीज"),
    (("Search", "पाणी", "पाणी ₹400"), "पाणी"),
])
def test_exact_label_never_clicks_longer_commit_kin(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert result.ok, result.detail
    assert site.actions == [("click", target)]


@pytest.mark.parametrize("labels,target", [
    (("Search", "Broadband ₹999"), "Broadband"),
    (("Search", "Electricity ₹1200"), "Electricity"),
    (("Search", "वीज ₹1200"), "वीज"),
    (("Search", "पाणी ₹400"), "पाणी"),
])
def test_only_longer_commit_label_never_clicked_for_short(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert not result.ok, (labels, target)
    assert site.actions == []


@pytest.mark.parametrize("banner,labels", [
    ("Notifications permission", ("Allow", "Deny")),
    ("Turn on bluetooth", ("Turn on", "Cancel")),
    ("Turn on location", ("Turn on", "Cancel")),
    ("सूचना प्रवेश", ("Allow", "Deny")),
    ("Under maintenance", ("OK", "Dismiss")),
    ("Scheduled maintenance", ("OK", "Dismiss")),
    ("Welcome back", ("Port number", "Dismiss")),
    ("Welcome back", ("Reschedule flight", "Dismiss")),
    ("Welcome back",
     ("Disconnect broadband", "Dismiss")),
    ("Welcome back",
     ("Cancel registration", "Dismiss")),
    ("Welcome back", ("Return product", "Dismiss")),
    ("Welcome back",
     ("Surrender licence", "Dismiss")),
    ("Welcome back", ("policy radd kara", "Dismiss")),
    ("Welcome back", ("Broadband ₹999", "Dismiss")),
    ("Welcome back", ("Electricity ₹1200", "Dismiss")),
    ("Welcome back", ("वीज ₹1200", "Dismiss")),
    ("Welcome back", ("पाणी ₹400", "Dismiss")),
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
    ("sim not deactivated", "sim"),
    ("unable to deactivate sim", "sim"),
    ("broadband not disconnected", "broadband"),
    ("unable to disconnect broadband", "broadband"),
    ("product not returned", "product"),
    ("unable to return product", "product"),
    ("plan not upgraded", "plan"),
    ("unable to upgrade plan", "plan"),
    ("seat not upgraded", "seat"),
    ("number not ported", "number"),
    ("policy not surrendered", "policy"),
    ("flight not rescheduled", "flight"),
    ("application not withdrawn", "application"),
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
    ("number ported", "number"),
    ("policy surrendered", "policy"),
    ("flight rescheduled", "flight"),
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
    "\n\"Rahul\"", "\n'Rahul'", "\n“Rahul”",
    "\n\"Rahul Sharma\"", "\n\"Priya Sharma\"",
    "\n'Priya Sharma'",
    "\r\n\"Rahul\"", "\r\"Rahul\"",
    "\r\n'Rahul Sharma'", "\r“Rahul”",
    "\nPriyanka", "\nPriyanshu", "\nPriyal",
    "\nPriyaa", "\nPreeya", "\nPriya2",
    "\r\nPriyanka", "\rPriyanka",
    "\r\nPreeya", "\rPriya2",
    # Folded-header, Cc/Bcc, group and dative
    # CRLF/CR regression shapes.
    "To:\r\n Rahul", "To:\r Rahul",
    "Cc:\r\n Rahul", "\r\nCc: Rahul",
    "\rBcc: Rahul", "\r\nPriya and Rahul",
    "\rPriya, Rahul", "\r\nRahul ko",
    "\rRahul la", "\r\nFamily group",
    "\rPriya group",
])
def test_quoted_or_similar_recipient_never_typed(extra):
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
    "\"Rahul\"", "Priyanka", "Rahul\r\nAmit",
])
def test_quoted_title_recipient_never_typed(title):
    class S(Site):
        def observe(self, _t=title):
            return dataclasses.replace(
                super().observe(), title=_t)

    site = S()
    result = _draft(site)
    assert not result.ok, title
    assert site.typed == "" and site.sent == []


@pytest.mark.parametrize("els", [
    [Element("ex", "button", "\"Rahul\"")],
    [Element("ex", "button", "Priyanka")],
])
def test_quoted_element_recipient_never_typed(els):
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
    "\n\"Priya\"", "\n'Priya'",
    "\r\nPriya", "\rPriya",
    "\r\nHome\r\nSettings",
    "\nTo: Priya", "\r\nTo: Priya",
    "\nPriya.", "\nPriya (WhatsApp)",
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
