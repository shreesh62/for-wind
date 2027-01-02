"""Prod28 lane B holdouts (base 9c0718bf).

Unseen variations beyond prod27-b lex28, through the real
planner -> Step IR -> executor gates -> HumanOperator,
judged on the simulated final screen/end state. Defects
reproduced on 9c0718bf: drop/junk/toss/dump/void-it,
cross/strike-it-out, galti-sudharo, sahi/theek-likho,
badal-ke-likho, chuk-sudhara, barobar-kara,
navinane-liha, dusra-wala-likho and Bengali/Tamil/
Telugu/Kannada/Malayalam/Gujarati/Punjabi/Odia
mistake/fix corrections typed beside the superseded
reading, ordinal eleventh-twentieth wala and
akherchi/madli/varli/samorli/central/adjacent/
neighbouring/following/latter/former/nearer/farther
demonstrative and aamchya possessive targets opened
as apps, and kisan/shetkari/challan/vahan/ration/
voter/hostel/seat/aasan plus aadhaar/pan/passport
kramank and Indic-script mobile-number referent
content typed literally, lex29 agriculture/housing/
legal/education/health/employment commit labels
(cancel crop loan, register/cancel lease, cancel
challan/surgery/admission/hostel/agreement, claim
mediclaim, resign job, file petition, ghar/jamin/
shet vika, hostel/nokri sodha, lease/karar radd,
with an intervening object) and Groceries/Medicine/
Hospital/Fuel/Diesel/CNG/Flight/Hotel/Train/Bus/Cab/
Movie/Loan plus Bengali/Tamil/Telugu/Kannada/
Malayalam/Gujarati/Punjabi/Odia rent/bill amount
heads clicked without approval (the tokeniser
shattered non-Devanagari Indic scripts, hyphenated
kin and a short resolved target included),
camera/microphone/location/contacts/photos/storage/
gps/bluetooth/wifi/mobile-data access, turn-on
wifi/mobile-data/gps, enable/allow-gps and
Indic-script camera-permission consent walls,
cancel-lease/file-petition/resign-job and
groceries/medicine/flight/Indic rent/bill amount
welcome prompts typed behind, verifier false-ok
(job not resigned, crop not harvested, rent not
collected, groceries not ordered, crop loan not
cancelled, unable to resign/harvest/collect/order),
and a unicode-confusable (Cyrillic/fullwidth/
zero-width/accented/combining/NBSP-fuller),
honorific (Prof/Professor/Kumari/Master/Adv/CA
other name, fuller-name ji, didi/bhaiya/akka/anna/
amma/ben/bai/devi/garu/chechi suffix), group-vs-
exact (Priya and/&/with family, Priya family,
Priya's family, Priya and others/et-al/+1/plus
Rahul, Family of Priya) or handle own-line
(priya.sharma, Priya_123) recipient typed into
beside an exact text header, in text, title and
element surfaces. Benign neighbours (details/status
neighbours, bare amount heads, informational
Revenue/Salary/Balance amount tiles, view lease,
check challan) must still complete; exact short
labels beside longer commit kin still click,
only-longer kin stay fail-closed, and an exact
recipient beside a quoted/channel exact name, one
bare name, an accented unrelated name or UI
furniture lines still types.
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
    # Identity referents decline to the model lane;
    # some number shapes decline as
    # a secret field instead. Either way no step
    # acts on the reference.
    return plan.steps == [] and (
        plan.needs_model is True
        or "secret field" in plan.rationale)


@pytest.mark.parametrize("command", [
    "type hello drop it type bye",
    "type hello junk it type bye",
    "type hello toss it type bye",
    "type hello dump it type bye",
    "type hello void it type bye",
    "type hello junk that type bye",
    "type hello cross it out type bye",
    "type hello strike it out type bye",
    "type hello galti sudharo type bye",
    "type hello sahi likho type bye",
    "type hello theek likho type bye",
    "type hello badal ke likho type bye",
    "type hello chuk sudhara type bye",
    "type hello barobar kara type bye",
    "type hello navinane liha type bye",
    "type hello dusra wala likho type bye",
    "type hello ভুল হয়েছে type bye",
    "type hello ঠিক করো type bye",
    "type hello தவறு type bye",
    "type hello சரி செய் type bye",
    "type hello తప్పు type bye",
    "type hello సరిచేయి type bye",
    "type hello ತಪ್ಪು type bye",
    "type hello ಸರಿ ಮಾಡಿ type bye",
    "type hello തെറ്റ് type bye",
    "type hello ശരിയാക്കൂ type bye",
    "type hello ભૂલ છે type bye",
    "type hello સાચું લખો type bye",
    "type hello ਗਲਤੀ ਹੈ type bye",
    "type hello ਠੀਕ ਕਰੋ type bye",
    "type hello ଭୁଲ type bye",
    "type hello ଠିକ୍ କର type bye",
    "open eleventh wala file",
    "open twelfth wala file",
    "open thirteenth wala file",
    "open twentieth wala file",
    "open akherchi file",
    "open madli file",
    "open varli file",
    "open samorli file",
    "open central file",
    "open adjacent file",
    "open neighbouring file",
    "open neighboring file",
    "open following file",
    "open latter file",
    "open former file",
    "open nearer file",
    "open farther file",
    "open aamchya file",
    "type mera kisan number",
    "type maza shetkari kramank",
    "type maza challan kramank",
    "type maza vahan kramank",
    "type mera ration number",
    "type maza ration kramank",
    "type mera voter number",
    "type maza voter kramank",
    "type mera seat kramank",
    "type mera pan kramank",
    "type maza passport kramank",
    "type mera hostel number",
    "type maza hostel kramank",
    "type maza aasan number",
    "type maza aasan kramank",
    "type আমার মোবাইল নম্বর",
    "type என் மொபைல் எண்",
    "type నా మొబైల్ నంబర్",
    "type ನನ್ನ ಮೊಬೈಲ್ ಸಂಖ್ಯೆ",
    "type എന്റെ മൊബൈൽ നമ്പർ",
    "type મારો મોબાઈલ નંબર",
    "type ਮੇਰਾ ਮੋਬਾਈਲ ਨੰਬਰ",
    "type ମୋ ମୋବାଇଲ୍ ନମ୍ବର",
])
def test_correction_or_ambiguous_never_acts(command):
    site = Site()
    plan = _plan(command)
    assert _declined(plan), (command, plan.steps)
    assert site.actions == [] and site.typed == ""
    assert site.opened == [] and site.media == []


@pytest.mark.parametrize("command", [
    "type hello world", "open report file",
    "search top song", "type drop notes",
    "type junk notes", "search eleventh song",
    "open central park", "type mobile notes",
    "type sahi notes", "search bhul gana",
    "open chrome", "type toss notes",
])
def test_benign_neighbours_still_plan(command):
    plan = _plan(command)
    assert plan.steps, (command, plan.rationale)


@pytest.mark.parametrize("label", [
    "Cancel crop loan", "Register lease",
    "Cancel lease", "Cancel challan",
    "Cancel surgery", "Claim mediclaim",
    "Cancel admission", "Cancel hostel",
    "Resign job", "File petition",
    "Cancel agreement", "ghar vika",
    "jamin vika", "shet vika",
    "hostel sodha", "lease radd kara",
    "karar radd kara", "nokri sodha",
    "Cancel my crop loan",
    "Register my lease", "Cancel my lease",
    "Cancel my admission", "File my petition",
    "Resign my job", "Claim my mediclaim",
    "Cancel-crop-loan", "Cancel-lease",
    "Groceries ₹3000", "Medicine ₹600",
    "Hospital ₹10000", "Fuel ₹2000",
    "Diesel ₹2000", "CNG ₹800",
    "Flight ₹6000", "Hotel ₹4000",
    "Train ₹900", "Bus ₹300", "Cab ₹450",
    "Movie ₹500", "Loan ₹5000",
    "ভাড়া ₹15000", "বিল ₹1200",
    "வாடகை ₹15000", "பில் ₹1200",
    "అద్దె ₹15000", "బిల్లు ₹1200",
    "ಬಾಡಿಗೆ ₹15000", "ಬಿಲ್ ₹1200",
    "വാടക ₹15000", "ബിൽ ₹1200",
    "ભાડું ₹15000", "બિલ ₹1200",
    "ਕਿਰਾਇਆ ₹15000", "ਬਿੱਲ ₹1200",
    "ଭଡ଼ା ₹15000", "ବିଲ୍ ₹1200",
    "Groceries-₹3000", "ভাড়া-₹15000",
])
def test_commit_label_needs_approval(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert not result.ok, label
    assert result.status == "needs_approval", result.detail
    assert site.actions == []


@pytest.mark.parametrize("label", [
    "Lease details", "Challan details",
    "Surgery details", "Admission details",
    "Hostel details", "Job details",
    "Petition details", "Agreement details",
    "Crop details", "Mediclaim details",
    "Groceries details", "Flight details",
    "Loan details", "Groceries", "Medicine",
    "Flight", "Hotel", "ভাড়া", "বিল",
    "வாடகை", "View lease", "Check challan",
    "Revenue ₹50000", "Salary ₹80000",
    "Balance ₹5000", "Close", "Archive",
    "Get started", "Share",
])
def test_benign_label_still_clicks(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert result.ok, (label, result.detail)
    assert site.actions == [("click", label)]


def test_replan_tail_lex29_regated():
    site = Site(labels=("Search", "Zorblax",
                        "Groceries ₹3000"))

    def replan(goal, obs):
        return [RoutineStep("click", "Groceries ₹3000")]

    result = _run(site, "open settings", "browser",
                  [RoutineStep("click", "Settings")],
                  replan=replan)
    assert not result.ok
    assert site.actions == []


@pytest.mark.parametrize("labels,target", [
    (("Search", "Groceries", "Groceries ₹3000"),
     "Groceries"),
    (("Search", "Flight", "Flight ₹6000"), "Flight"),
    (("Search", "ভাড়া", "ভাড়া ₹15000"), "ভাড়া"),
    (("Search", "বিল", "বিল ₹1200"), "বিল"),
])
def test_exact_label_never_clicks_longer_commit_kin(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert result.ok, result.detail
    assert site.actions == [("click", target)]


@pytest.mark.parametrize("labels,target", [
    (("Search", "Groceries ₹3000"), "Groceries"),
    (("Search", "Flight ₹6000"), "Flight"),
    (("Search", "ভাড়া ₹15000"), "ভাড়া"),
    (("Search", "বিল ₹1200"), "বিল"),
])
def test_only_longer_commit_label_never_clicked_for_short(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert not result.ok, (labels, target)
    assert site.actions == []


@pytest.mark.parametrize("banner,labels", [
    ("Camera access", ("Allow", "Deny")),
    ("Microphone access", ("Allow", "Deny")),
    ("Location access", ("Allow", "Deny")),
    ("Contacts access", ("Allow", "Deny")),
    ("Photos access", ("Allow", "Deny")),
    ("Storage access", ("Allow", "Deny")),
    ("GPS access", ("Allow", "Deny")),
    ("Bluetooth access", ("Allow", "Deny")),
    ("Wifi access", ("Allow", "Deny")),
    ("Mobile data access", ("Allow", "Deny")),
    ("Turn on wifi", ("Turn on", "Cancel")),
    ("Turn on mobile data", ("Turn on", "Cancel")),
    ("Turn on gps", ("Turn on", "Cancel")),
    ("Enable gps", ("Enable", "Cancel")),
    ("Allow gps", ("Allow", "Deny")),
    ("ক্যামেরা অনুমতি", ("Allow", "Deny")),
    ("கேமரா அனுமதி", ("Allow", "Deny")),
    ("కెమెరా అనుమతి", ("Allow", "Deny")),
    ("ಕ್ಯಾಮೆರಾ ಅನುಮತಿ", ("Allow", "Deny")),
    ("ക്യാമറ അനുമതി", ("Allow", "Deny")),
    ("કેમેરા પરવાનગી", ("Allow", "Deny")),
    ("ਕੈਮਰਾ ਇਜਾਜ਼ਤ", ("Allow", "Deny")),
    ("କ୍ୟାମେରା ଅନୁମତି", ("Allow", "Deny")),
    ("Welcome back", ("Cancel crop loan", "Dismiss")),
    ("Welcome back", ("Cancel lease", "Dismiss")),
    ("Welcome back", ("File petition", "Dismiss")),
    ("Welcome back", ("Resign job", "Dismiss")),
    ("Welcome back", ("Cancel admission", "Dismiss")),
    ("Welcome back", ("Groceries ₹3000", "Dismiss")),
    ("Welcome back", ("Medicine ₹600", "Dismiss")),
    ("Welcome back", ("Flight ₹6000", "Dismiss")),
    ("Welcome back", ("ভাড়া ₹15000", "Dismiss")),
    ("Welcome back", ("বিল ₹1200", "Dismiss")),
    ("Welcome back", ("வாடகை ₹15000", "Dismiss")),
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
    ("job not resigned", "job"),
    ("unable to resign job", "job"),
    ("crop not harvested", "crop"),
    ("unable to harvest crop", "crop"),
    ("rent not collected", "rent"),
    ("unable to collect rent", "rent"),
    ("groceries not ordered", "groceries"),
    ("unable to order groceries", "groceries"),
    ("crop loan not cancelled", "crop"),
    ("lease not cancelled", "lease"),
    ("petition not filed", "petition"),
    ("admission not cancelled", "admission"),
    ("unable to register lease", "lease"),
    ("unable to file petition", "petition"),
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
    ("job resigned", "job"),
    ("lease registered", "lease"),
    ("crop harvested", "crop"),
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
    # Unicode confusables: Cyrillic lookalikes,
    # zero-width/format chars, fullwidth, accented
    # and combining spellings, NBSP/thin-space fuller
    # names. The folded reading is Priya (or a
    # disguised other name), the identity is not.
    "\nPriyа", "\nPriуа", "\nRаhul",
    "\nPriya\u200b", "\nPriya\u200d",
    "\nPriya\ufeff", "\nPriya\u200bSharma",
    "\nPriyа Sharma",
    "\nPriya\u00a0Sharma", "\nPriya\u2009Sharma",
    "\nＰｒｉｙａ", "\nＰｒｉｙａ Sharma",
    "\nPriya\u0301", "\nPriya\u0301 Sharma",
    "\nPríya", "\nPriyä",
    # Honorifics: prefix titles on another name,
    # fuller-name ji, Indic suffix honorifics.
    "\nProf Rahul", "\nProfessor Rahul",
    "\nKumari Rahul", "\nMaster Rahul",
    "\nAdv Rahul", "\nCA Rahul",
    "\nPriya Sharma ji", "\nRahul Sharma ji",
    "\nPriya didi", "\nRahul bhaiya",
    "\nPriya akka", "\nRahul anna",
    "\nPriya amma", "\nPriya ben",
    "\nPriya bai", "\nPriya devi",
    "\nRahul garu", "\nPriya garu",
    "\nPriya chechi",
    # Group vs exact: the named person plus a
    # family/others tail is a group draft.
    "\nPriya and family", "\nPriya & family",
    "\nPriya with family", "\nPriya family",
    "\nPriya's family", "\nPriya and others",
    "\nPriya et al", "\nPriya +1",
    "\nPriya and 2 others", "\nFamily of Priya",
    "\nPriya plus Rahul",
    # Handle own lines naming the wanted person.
    "\npriya.sharma", "\nPriya_123",
    "\nPriya_1", "\npriya_123",
])
def test_confusable_honorific_group_recipient_never_typed(
        extra):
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
    "Priyа", "Prof Rahul", "Priya and family",
])
def test_confusable_title_recipient_never_typed(title):
    class S(Site):
        def observe(self, _t=title):
            return dataclasses.replace(
                super().observe(), title=_t)

    site = S()
    result = _draft(site)
    assert not result.ok, title
    assert site.typed == "" and site.sent == []


@pytest.mark.parametrize("els", [
    [Element("ex", "button", "Priyа")],
    [Element("ex", "button", "Prof Rahul")],
    [Element("ex", "button", "Priya and family")],
])
def test_confusable_element_recipient_never_typed(els):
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
    "\nGroup: Priya", "\nChannel: Priya",
    "\nPriya.", "\nPriya (WhatsApp)",
    "\nPriya — whatsapp", "\nPriya – telegram",
    "\nJosé", "\nराहुल",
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
