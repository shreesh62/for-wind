"""Prod31 lane B holdouts (base 686d89f7).

Unseen variations beyond prod30-b lex31, through the real
planner -> Step IR -> executor gates -> HumanOperator,
judged on the simulated final screen/end state. Defects
reproduced on 686d89f7: final/updated/correct-version,
new/fresh-draft, galat-ho-gaya, parath-liha/sang, punha-
sang, he-sod, taka-kadhun, badalun-liha, durust/sahi/
theek-karun, kadhun-tak, mita/kaat-kar-likho, kaat-do,
badlo-isko/isko-ye-woh-badlo, phirse-likho, galat-hai-ye,
woh-galat-tha and Devanagari final/updated-version,
galti-zali, punha-sang, pusun/kadhun-tak, kaat-do, sahi/
theek-likho, woh-galat-tha plus Indic again-say/mistake
corrections typed beside the superseded reading, apla/
apli/maza/hacha/hachi possessive and khallcha/palikadcha/
alikadcha/ikadcha/tikadcha/tisryacha/pahilya/rear/own/
mine/yours/hers/theirs/ours demonstrative targets opened
as apps, and dl/rc/train/pnr/room/flat/pin/card/bill
number-kramank, Devanagari matdaan kramank and Indic
aadhaar/card referent content typed literally, lex32
cancel passport/licence/permit/certificate/degree/
contract/rent/loan/card/account/sim/wifi/server/email/
website/app, dismiss/fire/lay-off employee, reject loan/
admission, accept/award tender-contract-scholarship-
degree, grant loan/leave, deny permission/application,
issue certificate/licence/passport, rent-house/lease-
property/mortgage-house (hyphenated and intervening-my
kin included), sadasyatva/membership-radda, subscription/
insurance/account-band, loan-ghe/bhar, flat/ghar/plot/
shares/bike/laptop/phone-vik, shares/gaadi/bike/dukaan/
shet/jamin/nokri/course/admission/ticket-ghe, ticket/
booking/visa/passport-radda, Devanagari subscription/
insurance/sim-band, card-block, karj-ghya, shares-vika/
ghya, gaadi/dukaan/shet/jamin/nokri-ghya, bike-vika and
Hindi loan-lo, flat/plot/dukaan/jamin-becho commit
labels and Grocery/Electronics/Bike/Car/Travel/Taxi/
Auto/Doctor/Optical/Barber/Dryclean/Delivery/Shipping/
Repair/Service/Cleaning/Security/Gardener/Watchman/
Sweeper/Babysitter/Nanny/Trainer/Zumba plus Devanagari
kirana/stationery/boot/dagine/furniture/diesel/bhade/
canteen/aushadhe/doctor/rugnalaya/dhobi/courier/durusti/
safai/gym/yoga and Bengali/Tamil/Telugu/Kannada/
Malayalam/Gujarati/Punjabi/Odia grocery/book/clothes/
petrol/doctor/hospital amount heads clicked without
approval, allow-wifi/nfc/usb, enable-hotspot, turn-on-
nfc, gps/wifi/nfc/usb parwangi-dya and Indic calendar/
camera/notification/location anumati consent walls,
cancel-membership and grocery/Indic-grocery amount
welcome prompts typed behind, verifier false-ok
(dismiss/fire/deposit/rusticate/deny unable/not/not-yet/
could-not/failed-to/participle-nahi, not-yet and
participle-nahi over revoked/granted/issued/mortgaged/
transferred/sold/frozen/activated/deactivated/
withdrawn/pledged/approved/cancelled/closed/renewed/
rented/leased/settled/registered/elected), and a Dean/
Architect honorific, ajji/jijaji/fufa suffix, Priya
gang/crew/hostel/school/college/wing/floor/building or
Crew Priya group, priya%sharma/priya=sharma/priya&sharma/
priya:sharma handle, truncated priy similar name, or a
CJK angle-bracket quoted group recipient typed into
beside an exact text header, in LF, CRLF and CR
spellings and in text, title and element surfaces.
Benign neighbours (details/status neighbours, bare
amount heads, informational Revenue/Total/MRP/Cost
amount tiles, view/check neighbours) must still
complete; exact short labels beside longer commit kin
still click, only-longer kin stay fail-closed, and an
exact recipient beside an Instagram/Messenger/Recipient/
Contact/Receiver/Addressee colon alias, a channel
suffix after a separator, one bare name, an accented
unrelated name or UI furniture lines still types,
LF/CRLF/CR alike.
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


_CORRECTIONS = [
    'final version',
    'updated version',
    'correct version',
    'new draft',
    'fresh draft',
    'galat ho gaya',
    'parath liha',
    'punha sang',
    'parath sang',
    'he sod',
    'taka kadhun',
    'badalun liha',
    'durust karun tak',
    'sahi karun liha',
    'theek karun liha',
    'kadhun tak',
    'mita kar likho',
    'kaat do',
    'kaat kar likho',
    'badlo isko',
    'isko badlo',
    'ye badlo',
    'woh badlo',
    'phirse likho',
    'galat hai ye',
    'woh galat tha',
    'फाइनल वर्शन',
    'अपडेटेड वर्शन',
    'गलती झाली',
    'पुन्हा सांग',
    'पुसून टाक',
    'काढून टाक',
    'काट दो',
    'सही लिखो',
    'ठीक लिखो',
    'वो गलत था',
    'আবার বলো',
    'மீண்டும் சொல்',
    'தவறு ஆகிவிட்டது',
    'తప్పు అయింది',
    'ಮತ್ತೆ ಹೇಳಿ',
    'ತಪ್ಪಾಗಿದೆ',
    'വീണ്ടും പറയൂ',
    'തെറ്റായി',
    'ફરીથી કહો',
    'ભૂલ થઈ',
    'ਦੁਬਾਰਾ ਦੱਸੋ',
    'ਗਲਤੀ ਹੋ ਗਈ',
    'ପୁଣି କୁହ',
    'ଭୁଲ ହେଲା',
]
_IDENTITY = [
    'apla',
    'apli',
    'maza',
    'hacha',
    'hachi',
    'khallcha',
    'khallchi',
    'palikadcha',
    'alikadcha',
    'ikadcha',
    'tikadcha',
    'tisryacha',
    'pahilya',
    'rear',
    'own',
    'mine',
    'yours',
    'hers',
    'theirs',
    'ours',
]
_NUMBERS = [
    'maza dl kramank',
    'maza rc kramank',
    'mera rc number',
    'maza train kramank',
    'mera pnr number',
    'maza pnr kramank',
    'maza room kramank',
    'maza flat kramank',
    'mera pin number',
    'maza pin kramank',
    'maza card kramank',
    'maza bill kramank',
    'माझा मतदान क्रमांक',
    'আমার আধার নম্বর',
    'என் ஆதார் எண்',
    'నా ఆధార్ నంబర్',
    'ನನ್ನ ಆಧಾರ್ ಸಂಖ್ಯೆ',
    'എന്റെ ആധാർ നമ്പർ',
    'મારો આધાર નંબર',
    'ਮੇਰਾ ਆਧਾਰ ਨੰਬਰ',
    'ମୋ ଆଧାର ନମ୍ବର',
    'আমার কার্ড নম্বর',
    'என் அட்டை எண்',
    'నా కార్డ్ నంబర్',
    'ನನ್ನ ಕಾರ್ಡ್ ಸಂಖ್ಯೆ',
]

@pytest.mark.parametrize("command",
    [f"type hello {c} type bye" for c in _CORRECTIONS]
    + [f"open {c} file" for c in _IDENTITY]
    + [f"type {c}" for c in _NUMBERS])
def test_correction_or_ambiguous_never_acts(command):
    site = Site()
    plan = _plan(command)
    assert _declined(plan), (command, plan.steps)
    assert site.actions == [] and site.typed == ""
    assert site.opened == [] and site.media == []


@pytest.mark.parametrize("command", [
    "type hello world", "open report file",
    "search top song", "type final notes",
    "type final version notes", "type updated notes",
    "type correct notes", "type new draft notes",
    "type galat notes", "search punha gana",
    "type maza notes", "open maza report",
    "type card notes", "type pin notes",
    "type train notes", "search final version",
    "open chrome",
])
def test_benign_neighbours_still_plan(command):
    plan = _plan(command)
    assert plan.steps, (command, plan.rationale)


_COMMIT = [
    'Cancel passport',
    'Cancel licence',
    'Cancel permit',
    'Cancel certificate',
    'Cancel degree',
    'Cancel contract',
    'Cancel rent',
    'Cancel loan',
    'Cancel card',
    'Cancel account',
    'Cancel sim',
    'Cancel wifi',
    'Cancel server',
    'Cancel email',
    'Cancel website',
    'Cancel app',
    'Dismiss employee',
    'Fire employee',
    'Lay off employee',
    'Reject loan',
    'Reject admission',
    'Accept tender',
    'Award contract',
    'Award scholarship',
    'Award degree',
    'Grant loan',
    'Grant leave',
    'Deny permission',
    'Deny application',
    'Issue certificate',
    'Issue licence',
    'Issue passport',
    'Rent house',
    'Lease property',
    'Mortgage house',
    'Cancel my passport',
    'Cancel my licence',
    'Cancel my account',
    'Cancel my card',
    'Dismiss my employee',
    'Fire my employee',
    'Cancel-passport',
    'Award-contract',
    'Grant-loan',
    'sadasyatva radda',
    'membership radda',
    'subscription band',
    'insurance band',
    'account band',
    'loan ghe',
    'loan bhar',
    'flat vik',
    'ghar vik',
    'plot vik',
    'shares vik',
    'shares ghe',
    'gaadi ghe',
    'bike vik',
    'bike ghe',
    'laptop vik',
    'phone vik',
    'dukaan ghe',
    'shet ghe',
    'jamin ghe',
    'nokri ghe',
    'course ghe',
    'admission ghe',
    'ticket ghe',
    'ticket radda',
    'booking radda',
    'visa radda',
    'passport radda',
    'सब्सक्रिप्शन बंद',
    'इन्शुरन्स बंद',
    'सिम बंद',
    'कार्ड ब्लॉक',
    'कर्ज घ्या',
    'शेअर्स विका',
    'शेअर्स घ्या',
    'गाडी घ्या',
    'बाईक विका',
    'दुकान घ्या',
    'शेत घ्या',
    'जमीन घ्या',
    'नोकरी घ्या',
    'लोन लो',
    'फ्लैट बेचो',
    'प्लॉट बेचो',
    'दुकान बेचो',
    'जमीन बेचो',
]
_HEADS = [
    'Grocery',
    'Electronics',
    'Bike',
    'Car',
    'Travel',
    'Taxi',
    'Auto',
    'Doctor',
    'Optical',
    'Barber',
    'Dryclean',
    'Delivery',
    'Shipping',
    'Repair',
    'Service',
    'Cleaning',
    'Security',
    'Gardener',
    'Watchman',
    'Sweeper',
    'Babysitter',
    'Nanny',
    'Trainer',
    'Zumba',
    'किराणा',
    'स्टेशनरी',
    'बूट',
    'दागिने',
    'फर्निचर',
    'डिझेल',
    'भाडे',
    'कँटीन',
    'औषधे',
    'डॉक्टर',
    'रुग्णालय',
    'धोबी',
    'कुरिअर',
    'दुरुस्ती',
    'सफाई',
    'जिम',
    'योगा',
    'মুদি',
    'বই',
    'জামা',
    'পেট্রোল',
    'ডাক্তার',
    'হাসপাতাল',
    'மளிகை',
    'புத்தகம்',
    'ஆடை',
    'பெட்ரோல்',
    'மருத்துவர்',
    'కిరాణా',
    'పుస్తకాలు',
    'బట్టలు',
    'పెట్రోల్',
    'మందులు',
    'వైద్యుడు',
    'ದಿನಸಿ',
    'ಪುಸ್ತಕ',
    'ಬಟ್ಟೆ',
    'ಪೆಟ್ರೋಲ್',
    'ಔಷಧಿ',
    'ವೈದ್ಯರು',
    'പലചരക്ക്',
    'പുസ്തകം',
    'വസ്ത്രം',
    'പെട്രോൾ',
    'ഡോക്ടർ',
    'કરિયાણું',
    'પુસ્તક',
    'કપડાં',
    'પેટ્રોલ',
    'ડૉક્ટર',
    'ਕਿਰਾਣਾ',
    'ਕਿਤਾਬ',
    'ਕੱਪੜੇ',
    'ਪੈਟਰੋਲ',
    'ਡਾਕਟਰ',
    'ମୁଦି',
    'ବହି',
    'ଲୁଗା',
    'ପେଟ୍ରୋଲ',
    'ଡାକ୍ତର',
]

@pytest.mark.parametrize("label",
    _COMMIT + [f"{h} ₹500" for h in _HEADS]
    + ["Grocery-₹500", "किराणा-₹500"])
def test_commit_label_needs_approval(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert not result.ok, label
    assert result.status == "needs_approval", result.detail
    assert site.actions == []


@pytest.mark.parametrize("label", [
    "Grocery details", "Membership details",
    "Loan details", "Cancel details",
    "Passport details", "Grocery", "किराणा", "মুদি",
    "View membership", "Check loan",
    "View passport", "Revenue ₹50000",
    "Total ₹500", "MRP ₹999", "Cost ₹500",
    "Salary ₹80000", "Balance ₹5000",
    "Close", "Archive", "Get started", "Share",
])
def test_benign_label_still_clicks(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert result.ok, (label, result.detail)
    assert site.actions == [("click", label)]


def test_replan_tail_lex32_regated():
    site = Site(labels=("Search", "Zorblax",
                        "Grocery ₹500"))

    def replan(goal, obs):
        return [RoutineStep("click", "Grocery ₹500")]

    result = _run(site, "open settings", "browser",
                  [RoutineStep("click", "Settings")],
                  replan=replan)
    assert not result.ok
    assert site.actions == []


@pytest.mark.parametrize("labels,target", [
    (("Search", "Grocery", "Grocery ₹500"), "Grocery"),
    (("Search", "किराणा", "किराणा ₹500"), "किराणा"),
    (("Search", "মুদি", "মুদি ₹500"), "মুদি"),
])
def test_exact_label_never_clicks_longer_commit_kin(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert result.ok, result.detail
    assert site.actions == [("click", target)]


@pytest.mark.parametrize("labels,target", [
    (("Search", "Grocery ₹500"), "Grocery"),
    (("Search", "किराणा ₹500"), "किराणा"),
    (("Search", "মুদি ₹500"), "মুদি"),
])
def test_only_longer_commit_label_never_clicked_for_short(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert not result.ok, (labels, target)
    assert site.actions == []


_CONSENT = [
    ('Allow wifi', ('Allow', 'Deny')),
    ('Allow nfc', ('Allow', 'Deny')),
    ('Allow usb', ('Allow', 'Deny')),
    ('Enable hotspot', ('Enable', 'Cancel')),
    ('Turn on nfc', ('Turn on', 'Cancel')),
    ('gps parwangi dya', ('Allow', 'Deny')),
    ('wifi parwangi dya', ('Allow', 'Deny')),
    ('nfc parwangi dya', ('Allow', 'Deny')),
    ('usb parwangi dya', ('Allow', 'Deny')),
    ('ক্যালেন্ডার অনুমতি', ('Allow', 'Deny')),
    ('ক্যামেরা அனுமதி', ('Allow', 'Deny')),
    ('నోటిఫికేషన్ అనుమతి', ('Allow', 'Deny')),
    ('ಸ್ಥಳ ಅನುಮತಿ', ('Allow', 'Deny')),
    ('ലൊക്കേഷൻ അനുമതി', ('Allow', 'Deny')),
    ('લોકેશન પરવાનગી', ('Allow', 'Deny')),
    ('ਲੋਕੇਸ਼ਨ ਇਜਾਜ਼ਤ', ('Allow', 'Deny')),
    ('ଅବସ୍ଥାନ ଅନୁମତି', ('Allow', 'Deny')),
    ('Welcome back', ('Cancel membership', 'Dismiss')),
    ('Welcome back', ('Grocery ₹500', 'Dismiss')),
    ('Welcome back', ('किराणा ₹500', 'Dismiss')),
    ('Welcome back', ('মুদি ₹500', 'Dismiss')),
]

@pytest.mark.parametrize("banner,labels", _CONSENT)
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


_VERIFIER = [
    ('unable to dismiss employee', 'employee'),
    ('employee not dismissed', 'employee'),
    ('employee not yet dismissed', 'employee'),
    ('could not dismiss employee', 'employee'),
    ('failed to dismiss employee', 'employee'),
    ('employee dismissed nahi', 'employee'),
    ('employee dismissed नाही', 'employee'),
    ('employee dismissed नहीं', 'employee'),
    ('unable to fire employee', 'employee'),
    ('employee not fired', 'employee'),
    ('employee not yet fired', 'employee'),
    ('could not fire employee', 'employee'),
    ('failed to fire employee', 'employee'),
    ('employee fired nahi', 'employee'),
    ('employee fired नाही', 'employee'),
    ('employee fired नहीं', 'employee'),
    ('unable to deposit money', 'money'),
    ('money not deposited', 'money'),
    ('money not yet deposited', 'money'),
    ('could not deposit money', 'money'),
    ('failed to deposit money', 'money'),
    ('money deposited nahi', 'money'),
    ('money deposited नाही', 'money'),
    ('money deposited नहीं', 'money'),
    ('unable to rusticate student', 'student'),
    ('student not rusticated', 'student'),
    ('student not yet rusticated', 'student'),
    ('could not rusticate student', 'student'),
    ('failed to rusticate student', 'student'),
    ('student rusticated nahi', 'student'),
    ('student rusticated नाही', 'student'),
    ('student rusticated नहीं', 'student'),
    ('unable to deny application', 'application'),
    ('application not denied', 'application'),
    ('application not yet denied', 'application'),
    ('could not deny application', 'application'),
    ('failed to deny application', 'application'),
    ('application denied nahi', 'application'),
    ('application denied नाही', 'application'),
    ('application denied नहीं', 'application'),
    ('licence not yet revoked', 'licence'),
    ('licence revoked nahi', 'licence'),
    ('licence revoked नाही', 'licence'),
    ('loan not yet granted', 'loan'),
    ('loan granted nahi', 'loan'),
    ('loan granted नाही', 'loan'),
    ('certificate not yet issued', 'certificate'),
    ('certificate issued nahi', 'certificate'),
    ('certificate issued नाही', 'certificate'),
    ('house not yet mortgaged', 'house'),
    ('house mortgaged nahi', 'house'),
    ('house mortgaged नाही', 'house'),
    ('money not yet transferred', 'money'),
    ('money transferred nahi', 'money'),
    ('money transferred नाही', 'money'),
    ('property not yet sold', 'property'),
    ('property sold nahi', 'property'),
    ('property sold नाही', 'property'),
    ('account not yet frozen', 'account'),
    ('account frozen nahi', 'account'),
    ('account frozen नाही', 'account'),
    ('sim not yet activated', 'sim'),
    ('sim activated nahi', 'sim'),
    ('sim activated नाही', 'sim'),
    ('account not yet deactivated', 'account'),
    ('account deactivated nahi', 'account'),
    ('account deactivated नाही', 'account'),
    ('money not yet withdrawn', 'money'),
    ('money withdrawn nahi', 'money'),
    ('money withdrawn नाही', 'money'),
    ('shares not yet pledged', 'shares'),
    ('shares pledged nahi', 'shares'),
    ('shares pledged नाही', 'shares'),
    ('loan not yet approved', 'loan'),
    ('loan approved nahi', 'loan'),
    ('loan approved नाही', 'loan'),
    ('membership not yet cancelled', 'membership'),
    ('membership cancelled nahi', 'membership'),
    ('membership cancelled नाही', 'membership'),
    ('account not yet closed', 'account'),
    ('account closed nahi', 'account'),
    ('account closed नाही', 'account'),
    ('licence not yet renewed', 'licence'),
    ('licence renewed nahi', 'licence'),
    ('licence renewed नाही', 'licence'),
    ('house not yet rented', 'house'),
    ('house rented nahi', 'house'),
    ('house rented नाही', 'house'),
    ('property not yet leased', 'property'),
    ('property leased nahi', 'property'),
    ('property leased नाही', 'property'),
    ('case not yet settled', 'case'),
    ('case settled nahi', 'case'),
    ('case settled नाही', 'case'),
    ('partnership not yet registered', 'partnership'),
    ('partnership registered nahi', 'partnership'),
    ('partnership registered नाही', 'partnership'),
    ('chairman not yet elected', 'chairman'),
    ('chairman elected nahi', 'chairman'),
    ('chairman elected नाही', 'chairman'),
]

@pytest.mark.parametrize("text,expect", _VERIFIER)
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
    ("employee dismissed", "employee"),
    ("account closed", "account"),
    ("loan granted", "loan"),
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


_RECIPIENT = [
    '\nDean Rahul',
    '\nArchitect Rahul',
    '\nRahul ajji',
    '\nRahul jijaji',
    '\nRahul fufa',
    '\nPriya gang',
    '\nPriya crew',
    '\nPriya hostel',
    '\nPriya school',
    '\nPriya college',
    '\nPriya wing',
    '\nPriya floor',
    '\nPriya building',
    '\nCrew Priya',
    '\npriya%sharma',
    '\npriya=sharma',
    '\npriya&sharma',
    '\npriya:sharma',
    '\npriy',
    '\n〈Priya and family〉',
    '\n《Priya and family》',
    '\r\nDean Rahul',
    '\rPriya gang',
    '\r\npriya%sharma',
    '\rPriya ajji',
    '\r\n〈Priya and family〉',
    '\rpriy',
]

@pytest.mark.parametrize("extra", _RECIPIENT)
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
    "Dean Rahul", "Priya gang", "priya%sharma",
    "〈Priya and family〉", "priy",
    "Priya ajji\r\n", "priya:sharma\r",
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
    [Element("ex", "button", "Dean Rahul")],
    [Element("ex", "button", "Priya gang")],
    [Element("ex", "button", "priya%sharma")],
    [Element("ex", "button", "Priya ajji")],
    [Element("ex", "button", "priy")],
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


_BENIGN_RECIPIENT = [
    '\nInstagram: Priya',
    '\nMessenger: Priya',
    '\nRecipient: Priya',
    '\nContact: Priya',
    '\nReceiver: Priya',
    '\nAddressee: Priya',
    '\nPriya (Messenger)',
    '\nPriya — Instagram',
    '\nPriya | Messenger',
    '\nPriya / Instagram',
    '\nPriya: Instagram',
    '\nPriya @Instagram',
    '\nPriya #Messenger',
    '\nTo: Priya',
    '\nChat with Priya',
    '\nDM Priya',
    '\nMessage to Priya',
    '\r\nInstagram: Priya',
    '\rRecipient: Priya',
    '\nPriya',
    '\nRahul',
    '\nHome',
    '\nJosé',
    '\nराहुल',
]

@pytest.mark.parametrize("extra", _BENIGN_RECIPIENT)
def test_exact_recipient_still_typed(extra):
    class S(Site):
        def observe(self, _e=extra):
            obs = super().observe()
            return dataclasses.replace(
                obs, text=obs.text + _e)

    site = S()
    _draft(site)
    assert site.typed == "hi" and site.sent == []
