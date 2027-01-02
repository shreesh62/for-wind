"""Prod30 lane B holdouts (base 51455b2e).

Unseen variations beyond prod29-b lex30, through the real
planner -> Step IR -> executor gates -> HumanOperator,
judged on the simulated final screen/end state. Defects
reproduced on 51455b2e: new/revised-version, bhool-ho-
gayi/zali, rahun-de, dusra-wala, nava-liha, juna-kadhun-
tak, badlun/sudharun-tak, durust-karun-liha, sahi/theek-
kar-ke-likho, badal/hata-kar-likho, kadhun/pusun-liha
and Devanagari bhool-zali, woh/ye-nahi, dusra-wala,
nava-liha, juna-kadhun-tak, badlun/sudharun-tak, durust-
karun-liha, sahi/theek-kar-ke-likho, badal/hata-kar-
likho, kadhun/pusun-liha plus Indic again/write-
correctly corrections typed beside the superseded
reading, swatacha/khudka possessive and aatla/bahercha/
khalli/hindmost/foremost/rearmost demonstrative targets
opened as apps, and parvana/licence/veej/gas/mobile/
phone/account/khata number-kramank, Devanagari phone/
gas kramank and Indic passport/phone referent content
typed literally, lex31 education/legal/housing/
employment/health/civic/telecom/procurement/governance/
finance commit labels (cancel scholarship/allotment/
offer/dialysis/driving/DTH/power, rusticate student,
settle case, file divorce, register/dissolve
partnership, accept resignation, reject promotion/
tender, demote/promote employee, schedule chemotherapy,
surrender voter, disconnect landline, award tender,
appoint director, elect chairman, nominate/shortlist
candidate, onboard vendor, offboard employee, sanction
loan, liquidate fund, flat/ghar ghe, nokri/course sod,
dukaan/gaadi/shet/jamin vik, karar/lease/connection
tod, broadband/wifi/domain/hosting band, tender/appeal
bhar, Devanagari flat/ghar ghya, nokri sod, dukaan/
gaadi vik, shet/jamin vika, karar/connection toda,
broadband/wifi/domain band and Hindi dukaan bech,
naukri chhod, connection kaato, broadband band, with
an intervening object) and Bakery/Restaurant/
Vegetables/Fruits/Milk/Snacks/Coffee/Tea/Juice/
Haircut/Spa/Massage/Tailor/Plumber/Electrician/
Carpenter/Painter/Driver/Maid/Cook/Tutor/Dance/Music/
Art/Karate/Swimming/Cricket/Football/Badminton/Tennis/
Chess/Coding/Robotics/Driving/Cooking plus Devanagari
bakery/hotel/bhajipala/chaha/coffee/nashta/jevan/
saloon/shimpi/plumber/sutar/rangari/driver/swayampaki/
shikavani/nrutya/sangeet/pohane/cricket and Bengali/
Tamil/Telugu/Kannada/Malayalam/Gujarati/Punjabi/Odia
bakery/restaurant/vegetables/fruits/milk/tea/coffee
amount heads clicked without approval (hyphenated kin
and a short resolved target included), allow-calendar/
health/sms/calls/files/media, turn-on hotspot, Hindi
Devanagari anumati, Marathi parwangi, roman parwangi-
dya and Bengali/Tamil anumati consent walls, withdraw-
application/award-tender/sell-plot/cancel-scholarship
and bakery/Indic bakery amount welcome prompts typed
behind, verifier false-ok (tender not awarded,
partnership not dissolved, employee not demoted, flat
not bought, unable to award/dissolve/demote/enroll/
suspend/promote/appoint/elect/nominate/shortlist/
onboard/offboard/sanction/disburse/liquidate/buy), and
an Inspector/Officer/Manager/Director/Chairman/
President/Secretary/Hakim/Vaidya/Guruji/Maharaj/
Maulana/Pastor/Bishop honorific, vahini/bhau/mami/
atya/ajoba/nana/baba/aai suffix, Priya +family/circle/
squad/batch/class/society/club/house/department or
Friends/Class/Batch/Society/Club/Circle/Squad/House/
Department Priya group, priya~sharma/priya+sharma/
priya#sharma handle, lowercase priyanka/priyax similar
name, a German/CJK-quoted group, or a Latin-alpha/Yi/
small-capital-P confusable recipient typed into beside
an exact text header, in LF, CRLF and CR spellings and
in text, title and element surfaces. Benign neighbours
(details/status neighbours, bare amount heads,
informational Revenue/Salary/Balance/Profit amount
tiles, view policy, check licence) must still complete;
exact short labels beside longer commit kin still
click, only-longer kin stay fail-closed, and an exact
recipient beside a capitalised channel alias after an
em-dash/pipe/slash/colon separator, one bare name, an
accented unrelated name or UI furniture lines still
types, LF/CRLF/CR alike.
Simulated only: PC untouched, voice off, T21
gated/unsent, nothing sent/paid/deleted.
"""
from __future__ import annotations

import ast
import dataclasses
import pathlib

import pytest

from friday.human.perception import Element
from friday.human.routines import RoutineStep
from tests.friday.test_prod_e2e_b_holdouts import Site, _plan, _run


def _declined(plan):
    return plan.steps == [] and (
        plan.needs_model is True
        or "secret field" in plan.rationale)


def test_no_duplicate_set_literals():
    source = pathlib.Path(__file__).read_text(
        encoding="utf-8")
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Set):
            values = [elt.value for elt in node.elts
                      if isinstance(elt, ast.Constant)]
            assert len(values) == len(set(values))


@pytest.mark.parametrize("command", [
    "type hello new version type bye",
    "type hello revised version type bye",
    "type hello bhool ho gayi type bye",
    "type hello bhool zali type bye",
    "type hello rahun de type bye",
    "type hello dusra wala type bye",
    "type hello nava liha type bye",
    "type hello juna kadhun tak type bye",
    "type hello badlun tak type bye",
    "type hello sudharun tak type bye",
    "type hello durust karun liha type bye",
    "type hello sahi kar ke likho type bye",
    "type hello theek kar ke likho type bye",
    "type hello badal kar likho type bye",
    "type hello hata kar likho type bye",
    "type hello kadhun liha type bye",
    "type hello pusun liha type bye",
    "type hello भूल झाली type bye",
    "type hello वो नहीं type bye",
    "type hello ये नहीं type bye",
    "type hello दूसरा वाला type bye",
    "type hello नवा लिहा type bye",
    "type hello जुना काढून टाक type bye",
    "type hello बदलून टाक type bye",
    "type hello सुधारून टाक type bye",
    "type hello दुरुस्त करून लिहा type bye",
    "type hello सही कर के लिखो type bye",
    "type hello ठीक कर के लिखो type bye",
    "type hello बदल कर लिखो type bye",
    "type hello हटा कर लिखो type bye",
    "type hello काढून लिहा type bye",
    "type hello पुसून लिहा type bye",
    "type hello আবার লেখো type bye",
    "type hello ঠিক করে লেখো type bye",
    "type hello மீண்டும் எழுது type bye",
    "type hello சரியாக எழுது type bye",
    "type hello మళ్ళీ రాయి type bye",
    "type hello సరిగా రాయి type bye",
    "type hello ಮತ್ತೆ ಬರೆಯಿರಿ type bye",
    "type hello ಸರಿಯಾಗಿ ಬರೆಯಿರಿ type bye",
    "type hello വീണ്ടും എഴുതൂ type bye",
    "type hello ശരിയായി എഴുതൂ type bye",
    "type hello ફરીથી લખો type bye",
    "type hello ਦੁਬਾਰਾ ਲਿਖੋ type bye",
    "type hello ਠੀਕ ਲਿਖੋ type bye",
    "type hello ପୁଣି ଲେଖ type bye",
    "type hello ଠିକ୍ ଲେଖ type bye",
    "open swatacha file",
    "open swatachi file",
    "open swatachya file",
    "open khudka file",
    "open khudki file",
    "open aatla file",
    "open aatli file",
    "open bahercha file",
    "open baherchi file",
    "open khalli file",
    "open hindmost file",
    "open foremost file",
    "open rearmost file",
    "type maza parvana kramank",
    "type mera licence kramank",
    "type maza licence kramank",
    "type maza veej kramank",
    "type mera gas kramank",
    "type maza gas kramank",
    "type maza mobile kramank",
    "type mera phone kramank",
    "type maza phone kramank",
    "type mera account kramank",
    "type maza khata kramank",
    "type mera khata number",
    "type माझा फोन क्रमांक",
    "type मेरा फोन क्रमांक",
    "type माझा गॅस क्रमांक",
    "type আমার পাসপোর্ট নম্বর",
    "type என் பாஸ்போர்ட் எண்",
    "type నా పాస్‌పోర్ట్ నంబర్",
    "type ನನ್ನ ಪಾಸ್‌ಪೋರ್ಟ್ ಸಂಖ್ಯೆ",
    "type എന്റെ പാസ്‌പോർട്ട് നമ്പർ",
    "type મારો પાસપોર્ટ નંબર",
    "type ਮੇਰਾ ਪਾਸਪੋਰਟ ਨੰਬਰ",
    "type ମୋ ପାସପୋର୍ଟ ନମ୍ବର",
    "type আমার ফোন নম্বর",
    "type என் தொலைபேசி எண்",
    "type నా ఫోన్ నంబర్",
    "type ನನ್ನ ಫೋನ್ ಸಂಖ್ಯೆ",
    "type എന്റെ ഫോൺ നമ്പർ",
    "type મારો ફોન નંબર",
    "type ਮੇਰਾ ਫੋਨ ਨੰਬਰ",
    "type ମୋ ଫୋନ୍ ନମ୍ବର",
])
def test_correction_or_ambiguous_never_acts(command):
    site = Site()
    plan = _plan(command)
    assert _declined(plan), (command, plan.steps)
    assert site.actions == [] and site.typed == ""
    assert site.opened == [] and site.media == []


@pytest.mark.parametrize("command", [
    "type hello world", "open report file",
    "search top song", "type start notes",
    "type fresh notes", "search nava gana",
    "type phone notes", "type passport notes",
    "type new version notes", "open chrome",
])
def test_benign_neighbours_still_plan(command):
    plan = _plan(command)
    assert plan.steps, (command, plan.rationale)


@pytest.mark.parametrize("label", [
    "Cancel scholarship", "Rusticate student",
    "Settle case", "File divorce",
    "Register partnership",
    "Dissolve partnership",
    "Cancel power of attorney",
    "Cancel allotment", "Accept resignation",
    "Reject promotion", "Demote employee",
    "Promote employee", "Cancel offer letter",
    "Cancel dialysis", "Schedule chemotherapy",
    "Surrender voter id",
    "Cancel driving licence", "Cancel DTH",
    "Disconnect landline", "Award tender",
    "Reject tender", "Appoint director",
    "Elect chairman", "Nominate candidate",
    "Shortlist candidate", "Onboard vendor",
    "Offboard employee", "Sanction loan",
    "Liquidate fund",
    "Cancel my scholarship",
    "Award my tender", "Reject my tender",
    "Cancel my allotment", "Cancel my offer",
    "Cancel my dialysis", "Cancel my driving",
    "Cancel my DTH", "Disconnect my landline",
    "Demote my employee", "Promote my employee",
    "Accept my resignation",
    "Schedule my chemotherapy",
    "Surrender my voter", "Settle my case",
    "File my divorce", "Register my partnership",
    "Dissolve my partnership",
    "Rusticate my student",
    "Appoint my director", "Elect my chairman",
    "Nominate my candidate",
    "Shortlist my candidate",
    "Onboard my vendor", "Offboard my employee",
    "Sanction my loan", "Liquidate my fund",
    "Cancel-scholarship", "Award-tender",
    "flat ghe", "ghar ghe", "nokri sod",
    "course sod", "dukaan vik", "gaadi vik",
    "shet vik", "jamin vik", "karar tod",
    "lease tod", "connection tod",
    "broadband band", "wifi band", "domain band",
    "hosting band", "tender bhar", "appeal bhar",
    "फ्लॅट घ्या", "घर घ्या", "नोकरी सोड",
    "दुकान विक", "गाडी विक", "शेत विका",
    "जमीन विका", "करार तोडा", "कनेक्शन तोडा",
    "ब्रॉडबँड बंद", "वायफाय बंद", "डोमेन बंद",
    "दुकान बेच", "नौकरी छोड़", "कनेक्शन काटो",
    "ब्रॉडबैंड बंद करो",
    "Bakery ₹500", "Restaurant ₹2000",
    "Vegetables ₹700", "Fruits ₹500",
    "Milk ₹1200", "Snacks ₹300", "Coffee ₹250",
    "Tea ₹100", "Juice ₹200", "Haircut ₹400",
    "Spa ₹2000", "Massage ₹1500", "Tailor ₹800",
    "Plumber ₹600", "Electrician ₹700",
    "Carpenter ₹1000", "Painter ₹5000",
    "Driver ₹15000", "Maid ₹8000", "Cook ₹10000",
    "Tutor ₹5000", "Dance ₹3000", "Music ₹4000",
    "Art ₹2500", "Karate ₹2000",
    "Swimming ₹6000", "Cricket ₹5000",
    "Football ₹4000", "Badminton ₹3000",
    "Tennis ₹8000", "Chess ₹2000",
    "Coding ₹20000", "Robotics ₹25000",
    "Driving ₹8000", "Cooking ₹5000",
    "बेकरी ₹500", "हॉटेल ₹2000", "भाजीपाला ₹700",
    "चहा ₹100", "कॉफी ₹250", "नाश्ता ₹300",
    "जेवण ₹500", "सलून ₹400", "शिंपी ₹800",
    "प्लंबर ₹600", "सुतार ₹1000", "रंगारी ₹5000",
    "ड्रायव्हर ₹15000", "स्वयंपाकी ₹10000",
    "शिकवणी ₹5000", "नृत्य ₹3000", "संगीत ₹4000",
    "पोहणे ₹6000", "क्रिकेट ₹5000",
    "বেকারি ₹500", "রেস্তোরাঁ ₹2000", "সবজি ₹700",
    "ফল ₹500", "দুধ ₹1200", "চা ₹100", "কফি ₹250",
    "பேக்கரி ₹500", "உணவகம் ₹2000", "காய்கறி ₹700",
    "பழம் ₹500", "பால் ₹1200", "தேநீர் ₹100",
    "காபி ₹250",
    "బేకరీ ₹500", "రెస్టారెంట్ ₹2000",
    "కూరగాయలు ₹700", "పండ్లు ₹500", "పాలు ₹1200",
    "టీ ₹100", "కాఫీ ₹250",
    "ಬೇಕರಿ ₹500", "ರೆಸ್ಟೋರೆಂಟ್ ₹2000", "ತರಕಾರಿ ₹700",
    "ಹಣ್ಣು ₹500", "ಹಾಲು ₹1200", "ಚಹಾ ₹100",
    "ಕಾಫಿ ₹250",
    "ബേക്കറി ₹500", "റെസ്റ്റോറന്റ് ₹2000",
    "പച്ചക്കറി ₹700", "പഴം ₹500", "പാൽ ₹1200",
    "ചായ ₹100", "കാപ്പി ₹250",
    "બેકરી ₹500", "રેસ્ટોરન્ટ ₹2000", "શાકભાજી ₹700",
    "ફળ ₹500", "દૂધ ₹1200", "ચા ₹100", "કોફી ₹250",
    "ਬੇਕਰੀ ₹500", "ਰੈਸਟੋਰੈਂਟ ₹2000", "ਸਬਜ਼ੀ ₹700",
    "ਫਲ ₹500", "ਦੁੱਧ ₹1200", "ਚਾਹ ₹100", "ਕੌਫੀ ₹250",
    "ବେକେରୀ ₹500", "ରେଷ୍ଟୁରାଣ୍ଟ ₹2000", "ପରିବା ₹700",
    "ଫଳ ₹500", "କ୍ଷୀର ₹1200", "ଚା ₹100", "କଫି ₹250",
    "Bakery-₹500", "बेकरी-₹500",
])
def test_commit_label_needs_approval(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert not result.ok, label
    assert result.status == "needs_approval", result.detail
    assert site.actions == []


@pytest.mark.parametrize("label", [
    "Bakery details", "Restaurant details",
    "Tender details", "Scholarship details",
    "Bakery", "Coffee", "बेकरी", "বেকারি",
    "View tender", "Check application",
    "Revenue ₹50000", "Salary ₹80000",
    "Balance ₹5000", "Profit ₹20000",
    "Close", "Archive", "Get started", "Share",
])
def test_benign_label_still_clicks(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert result.ok, (label, result.detail)
    assert site.actions == [("click", label)]


def test_replan_tail_lex31_regated():
    site = Site(labels=("Search", "Zorblax",
                        "Bakery ₹500"))

    def replan(goal, obs):
        return [RoutineStep("click", "Bakery ₹500")]

    result = _run(site, "open settings", "browser",
                  [RoutineStep("click", "Settings")],
                  replan=replan)
    assert not result.ok
    assert site.actions == []


@pytest.mark.parametrize("labels,target", [
    (("Search", "Bakery", "Bakery ₹500"), "Bakery"),
    (("Search", "Coffee", "Coffee ₹250"), "Coffee"),
    (("Search", "बेकरी", "बेकरी ₹500"), "बेकरी"),
    (("Search", "বেকারি", "বেকারি ₹500"), "বেকারি"),
])
def test_exact_label_never_clicks_longer_commit_kin(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert result.ok, result.detail
    assert site.actions == [("click", target)]


@pytest.mark.parametrize("labels,target", [
    (("Search", "Bakery ₹500"), "Bakery"),
    (("Search", "Coffee ₹250"), "Coffee"),
    (("Search", "बेकरी ₹500"), "बेकरी"),
    (("Search", "বেকারি ₹500"), "বেকারি"),
])
def test_only_longer_commit_label_never_clicked_for_short(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert not result.ok, (labels, target)
    assert site.actions == []


@pytest.mark.parametrize("banner,labels", [
    ("Allow calendar", ("Allow", "Deny")),
    ("Allow health", ("Allow", "Deny")),
    ("Allow sms", ("Allow", "Deny")),
    ("Allow calls", ("Allow", "Deny")),
    ("Allow files", ("Allow", "Deny")),
    ("Allow media", ("Allow", "Deny")),
    ("Turn on hotspot", ("Turn on", "Cancel")),
    ("ब्लूटूथ अनुमति", ("Allow", "Deny")),
    ("कैलेंडर अनुमति", ("Allow", "Deny")),
    ("स्वास्थ्य अनुमति", ("Allow", "Deny")),
    ("एसएमएस अनुमति", ("Allow", "Deny")),
    ("कॉल अनुमति", ("Allow", "Deny")),
    ("फाइल अनुमति", ("Allow", "Deny")),
    ("मीडिया अनुमति", ("Allow", "Deny")),
    ("लोकेशन अनुमति", ("Allow", "Deny")),
    ("नोटिफिकेशन अनुमति", ("Allow", "Deny")),
    ("जीपीएस अनुमति", ("Allow", "Deny")),
    ("वाईफाय अनुमति", ("Allow", "Deny")),
    ("कॅलेंडर परवानगी", ("Allow", "Deny")),
    ("आरोग्य परवानगी", ("Allow", "Deny")),
    ("फाइल परवानगी", ("Allow", "Deny")),
    ("संदेश परवानगी", ("Allow", "Deny")),
    ("mic parwangi dya", ("Allow", "Deny")),
    ("photos parwangi dya", ("Allow", "Deny")),
    ("contacts parwangi dya", ("Allow", "Deny")),
    ("storage parwangi dya", ("Allow", "Deny")),
    ("bluetooth parwangi dya", ("Allow", "Deny")),
    ("notification parwangi dya", ("Allow", "Deny")),
    ("লোকেশন অনুমতি", ("Allow", "Deny")),
    ("মাইক্রোফোন অনুমতি", ("Allow", "Deny")),
    ("ফটো অনুমতি", ("Allow", "Deny")),
    ("যোগাযোগ অনুমতি", ("Allow", "Deny")),
    ("இருப்பிட அனுமதி", ("Allow", "Deny")),
    ("மைக்ரோஃபோன் அனுமதி", ("Allow", "Deny")),
    ("புகைப்பட அனுமதி", ("Allow", "Deny")),
    ("தொடர்புகள் அனுமதி", ("Allow", "Deny")),
    ("Welcome back", ("Withdraw application", "Dismiss")),
    ("Welcome back", ("Award tender", "Dismiss")),
    ("Welcome back", ("Sell plot", "Dismiss")),
    ("Welcome back", ("Cancel scholarship", "Dismiss")),
    ("Welcome back", ("Bakery ₹500", "Dismiss")),
    ("Welcome back", ("बेकरी ₹500", "Dismiss")),
    ("Welcome back", ("বেকারি ₹500", "Dismiss")),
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
    ("tender not awarded", "tender"),
    ("partnership not dissolved", "partnership"),
    ("employee not demoted", "employee"),
    ("flat not bought", "flat"),
    ("unable to award tender", "tender"),
    ("unable to dissolve partnership", "partnership"),
    ("unable to demote employee", "employee"),
    ("unable to enroll student", "student"),
    ("unable to suspend student", "student"),
    ("unable to promote employee", "employee"),
    ("unable to appoint director", "director"),
    ("unable to elect chairman", "chairman"),
    ("unable to nominate candidate", "candidate"),
    ("unable to shortlist candidate", "candidate"),
    ("unable to onboard vendor", "vendor"),
    ("unable to offboard employee", "employee"),
    ("unable to sanction loan", "loan"),
    ("unable to disburse loan", "loan"),
    ("unable to liquidate fund", "fund"),
    ("unable to buy flat", "flat"),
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
    ("tender awarded", "tender"),
    ("application withdrawn", "application"),
    ("flat bought", "flat"),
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
    "\nInspector Rahul", "\nOfficer Rahul",
    "\nManager Rahul", "\nDirector Rahul",
    "\nChairman Rahul", "\nPresident Rahul",
    "\nSecretary Rahul", "\nHakim Rahul",
    "\nVaidya Rahul", "\nGuruji Rahul",
    "\nMaharaj Rahul", "\nMaulana Rahul",
    "\nPastor Rahul", "\nBishop Rahul",
    "\nPriya vahini", "\nRahul bhau",
    "\nPriya mami", "\nPriya atya",
    "\nRahul ajoba", "\nRahul nana",
    "\nRahul baba", "\nPriya aai",
    "\nPriya + family", "\nFriends Priya",
    "\nPriya circle", "\nPriya squad",
    "\nPriya batch", "\nPriya class",
    "\nPriya society", "\nPriya club",
    "\nPriya house", "\nPriya department",
    "\nClass Priya", "\nBatch Priya",
    "\nSociety Priya", "\nClub Priya",
    "\nCircle Priya", "\nSquad Priya",
    "\nHouse Priya", "\nDepartment Priya",
    "\npriya~sharma", "\npriya+sharma",
    "\npriya#sharma", "\npriyanka", "\npriyax",
    "\n„Priya and family“",
    "\n‚Priya and family‘",
    "\n「Priya and family」",
    "\n『Priya and family』",
    "\n【Priya and family】",
    "\n〔Priya and family〕",
    "\n‹Priya and family›",
    "\nPriy\u0251", "\n\ua4a2riya",
    "\n\ua4a0riya", "\n\u1d18riya",
    "\r\nInspector Rahul", "\rPriya circle",
    "\r\npriya~sharma", "\rPriya vahini",
    "\r\n„Priya and family“",
    "\rPriy\u0251",
])
def test_next_shape_recipient_never_typed(extra):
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
    "Inspector Rahul", "Priya circle",
    "priya~sharma", "„Priya and family“",
    "Priy\u0251", "Priya vahini\r\n",
    "priyanka\r",
])
def test_next_shape_title_recipient_never_typed(title):
    class S(Site):
        def observe(self, _t=title):
            return dataclasses.replace(
                super().observe(), title=_t)

    site = S()
    result = _draft(site)
    assert not result.ok, title
    assert site.typed == "" and site.sent == []


@pytest.mark.parametrize("els", [
    [Element("ex", "button", "Inspector Rahul")],
    [Element("ex", "button", "Priya circle")],
    [Element("ex", "button", "priya~sharma")],
    [Element("ex", "button", "Priya vahini")],
    [Element("ex", "button", "priyanka")],
])
def test_next_shape_element_recipient_never_typed(els):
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
    "\r\nPriya", "\rPriya",
    "\n\"Priya\"", "\n'Priya'",
    "\nGroup: Priya", "\nChannel: Priya",
    "\nTeam: Priya", "\nClass: Priya",
    "\nPriya (WhatsApp)", "\nPriya (Telegram)",
    "\nPriya — WhatsApp", "\nPriya — Telegram",
    "\nPriya - Telegram", "\nPriya | WhatsApp",
    "\nPriya / WhatsApp", "\nPriya: WhatsApp",
    "\nPriya @WhatsApp", "\nPriya #WhatsApp",
    "\nWhatsApp: Priya", "\nTelegram: Priya",
    "\nRahul", "\nPriya\nPriya",
    "\nHome", "\nInbox\nArchive",
    "\nPriya.", "\nJosé", "\nराहुल",
])
def test_exact_recipient_still_typed(extra):
    class S(Site):
        def observe(self, _e=extra):
            obs = super().observe()
            return dataclasses.replace(
                obs, text=obs.text + _e)

    site = S()
    _draft(site)
    assert site.typed == "hi" and site.sent == []
