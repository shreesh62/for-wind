"""crazy333 forms/textedit round 13 (VM only, fakes).

Beyond rounds 1-12: banking/medical/legal/government secret
identities (UTR/NEFT/IMPS/cheque/demand-draft/locker/
overdraft/sanctioned-limit, ABHA/lab-sample/radiology/MRI/
biopsy, property-registration/survey/electricity-meter,
APAAR/ABC/visa-application/scholarship-application/
DigiLocker/FSSAI/Udyam/CIN/DIN/TAN/PRAN/CKYC/KYC/client-
code/wallet/merchant/terminal and roman bijli/paani/shet/
pramanpatra plus Devanagari certificate/meter/locker
shapes) beside public type/category/channel/network
neighbours, once-approved/as-needed/on-request/reference/
sample-value/draft/preview conditional frames and from-
gmail/sim/gps/facebook autofill lookalikes typed as values,
roman approval/need/permission/display-only frames typed
as content, keycaptcha/solvemedia/mtcaptcha/lemin/datadome/
perimeterx/slide/drag/rotate/traffic-light captcha ticks
and consent/sell/track/auto-renew/free-trial ticks planned
routine, native/birth city, home/hostel address, academic
session, admission category, interest area, github/linkedin/
portfolio, doctor/clinic/lawyer/judge/police-station,
building/flat/floor/room, seat/berth/meal/travel/journey
field identity and roman vadilancha/gavache/jilhyache/
gaon-ka-naam shapes typed as content, quoted append values
keeping their quote marks, Marathi badlun replace typed as
a value, inventory/progress/step/page/left queries with no
read-back, readiness/gate bounds (rank, siblings, fees,
admission/enrollment/joining year, marks-obtained/total
alone, leading-zero PIN) and check-in/departure/birth-
admission/valid/course date pairs, validation wording
(future birth, select option, below minimum, Devanagari
email/mobile/blank, roman password/umar), receipts
(enrollment complete, registration confirmed, saved-as-
draft-not-submitted draft proof) with incomplete/under-
review vetoes, data-label/data-name/data-key/data-bind/
for/aria-labelledby attribute twins in gate/verify,
credential-export uploads (authenticator/2fa/passkey/
webauthn/keychain/login-data/vault-export/password-manager
exports, ssh_config/authorized_keys) beside public-key/
certificate neighbours, auto-renew dialog grant, executor
silent-extra enrollment/registration receipts, vault
exact-field twins and ambiguous-field needs_choice.
Vault injection stays exact-approval with no value in the
audit detail; captcha/2FA stay the human lane, never
bypassed.  General rules unchanged: exact identity,
instruction words are never content, conditional/demo is
not a now command, consent/secret/captcha are human or
confirm lanes, append never overwrites, prepend is never
append, negation scope is honoured.
"""
from __future__ import annotations

import pytest

from friday.brain.planner import GoalPlanner
from friday.human.dialogs import DialogSnapshot, classify_dialog
from friday.human.executor import (
    HumanOperator, _consequential_form_step,
    _secret_form_target)
from friday.human.forms import (
    form_step_gate, submit_readiness, validation_errors,
    verify_form_expect)
from friday.human.perception import Element, Observation
from friday.human.routines import RoutineStep
from friday.profile import Profile, ProfileGate


def plan(text):
    return GoalPlanner().heuristic_plan(text)


def steps(text):
    p = plan(text)
    assert p is not None and p.steps, text
    return p.steps


def typed(text):
    return [s.text for s in steps(text) if s.action == "type"]


def keys(text):
    return [str(s.target) for s in steps(text)
            if s.action == "key"]


def no_plan(text):
    p = plan(text)
    assert p is None or not p.steps, (text, p.steps if p else None)


def el(ref, role, name, value="", enabled=True, attrs=None):
    return Element(ref, role, name, "", value, enabled, None,
                   attrs or {})


def obs(elements, text=""):
    return Observation("browser", "Form", "https://x.test/f",
                       tuple(elements), text)


def gate(expect, elements, target="", text=""):
    step = RoutineStep("click", target, text=text,
                       expect=expect)
    return form_step_gate(step, obs(elements, text=text))


# -- secret/PII identities never typed, however spelled --------------

SECRET13 = [
    "utr number", "neft reference number",
    "imps reference number", "cheque number",
    "demand draft number", "locker number",
    "overdraft limit", "sanctioned limit", "abha id",
    "lab sample id", "radiology report number",
    "mri report number", "biopsy report number",
    "property registration number", "survey number",
    "electricity meter number", "apaar id",
    "visa application id", "scholarship application id",
    "digilocker id", "fssai number",
    "udyam registration number", "cin number",
    "pran number", "ckyc number", "kyc id",
]


@pytest.mark.parametrize("field", SECRET13)
def test_secret_round13_never_typed(field):
    text = f"fill {field} with X123"
    p = plan(text)
    blob = str(p.steps if p else [])
    assert "X123" not in blob, (text, blob)
    assert p is None or not p.steps, (text, p.steps)
    step = RoutineStep("type", field, text="x")
    assert _secret_form_target(step) is True


@pytest.mark.parametrize("text,secret", [
    ("bijli meter number madhe M123 liha", "M123"),
    ("paani meter number madhe M123 liha", "M123"),
    ("shet survey number madhe S123 liha", "S123"),
    ("janm pramanpatra number madhe B123 liha", "B123"),
    ("vivah pramanpatra number madhe V123 liha", "V123"),
    ("jaat pramanpatra number madhe J123 liha", "J123"),
    ("अपार आयडी मध्ये A123 लिहा", "A123"),
    ("जाती प्रमाणपत्र क्रमांक मध्ये J123 लिहा", "J123"),
    ("रहिवासी प्रमाणपत्र क्रमांक मध्ये R123 लिहा", "R123"),
    ("जन्म प्रमाणपत्र क्रमांक मध्ये B123 लिहा", "B123"),
    ("विवाह प्रमाणपत्र क्रमांक मध्ये V123 लिहा", "V123"),
    ("वीज मीटर क्रमांक मध्ये M123 लिहा", "M123"),
    ("धनादेश क्रमांक मध्ये C123 लिहा", "C123"),
    ("लॉकर क्रमांक मध्ये L123 लिहा", "L123"),
    ("अपंगत्व प्रमाणपत्र क्रमांक मध्ये D123 लिहा", "D123"),
    ("शिष्यवृत्ती क्रमांक मध्ये S123 लिहा", "S123"),
])
def test_secret_roman_devanagari_round13(text, secret):
    p = plan(text)
    blob = str(p.steps if p else [])
    assert secret not in blob, (text, blob)
    assert p is None or not p.steps, (text, p.steps)
    field = text.split(" madhe ")[0].split(" मध्ये ")[0]
    step = RoutineStep("type", field, text="x")
    assert _secret_form_target(step) is True


@pytest.mark.parametrize("target", [
    "certificate type", "visa type", "branch code",
    "meter type", "survey type", "scholarship type",
    "account category", "payment channel", "report type",
    "lab name", "hospital department", "card network",
    "card scheme", "card brand",
])
def test_public_neighbours_round13_not_secret(target):
    step = RoutineStep("type", target, text="x")
    assert _secret_form_target(step) is False


# -- conditional / autofill / reported / negation ---------------------

@pytest.mark.parametrize("text", [
    "fill city with Pune once approved",
    "fill city with Pune as needed",
    "fill city with Pune on request",
    "fill city with Pune for reference",
    "fill city with Pune reference data",
    "fill city with Pune sample value",
    "fill city with Pune dummy value",
    "fill city with Pune temporary value",
    "fill city with Pune in draft",
    "fill city with Pune draft only",
    "fill city with Pune read only",
    "fill city with Pune preview only",
    "approval mile to city mein Pune likho",
    "jarurat pade to city mein Pune likho",
    "garaj padlyas city madhe Pune liha",
    "manjuri milalyavar city madhe Pune liha",
    "fakt dakhavnyasathi city madhe Pune liha",
    "keval pradarshan ke liye city mein Pune likho",
    "fill email with email from gmail",
    "fill phone with phone from sim",
    "fill city with city from gps",
    "fill name with name from facebook",
    # Reported / past mentions are not now commands
    # (pinned neighbours).
    "he said fill city with Pune",
    "yesterday i filled city with Pune",
    "kal form bharla hota city Pune",
    # Negation scope: the negated fill itself.
    "do not fill city with Pune",
    "city madhe Pune lihu nako",
    "never fill city with Pune",
    # Compound consequential tails.
    "fill city with Pune and delete account",
    "fill city with Pune and accept loan",
    "fill city with Pune and book ticket",
])
def test_conditional_autofill_round13_inert(text):
    no_plan(text)


@pytest.mark.parametrize("text", [
    "fill city with Pune but do not submit",
    "fill city with Pune do not submit",
    "city madhe Pune liha submit karu nako",
    "fill city with Pune not Mumbai",
    "fill city with Pune never submit",
])
def test_negation_scope_round13_fill_only(text):
    ss = steps(text)
    assert typed(text) == ["Pune"]
    assert not any(s.expect == "form:submitted" for s in ss)


# -- captcha / consent human lane ------------------------------------

@pytest.mark.parametrize("text", [
    "keycaptcha tick kara",
    "solvemedia tick kara",
    "mtcaptcha tick kara",
    "lemin tick kara",
    "datadome tick kara",
    "perimeterx tick kara",
    "slide to verify tick kara",
    "drag slider to verify tick kara",
    "rotate image to verify tick kara",
    "select all traffic lights tick kara",
    "i consent tick kara",
    "sell my data tick kara",
    "track me tick kara",
    "auto renew tick kara",
    "subscribe paid tick kara",
    "start free trial tick kara",
])
def test_captcha_consent_round13_human(text):
    no_plan(text)


@pytest.mark.parametrize("field,want", [
    ("turnstile", True),
    ("keycaptcha", True),
    ("solvemedia", True),
    ("slide to verify", True),
    ("drag slider to verify", True),
    ("track me", True),
    ("auto renew", True),
    ("start free trial", True),
    ("paid subscription", True),
    ("job alerts", False),
    ("exam alerts", False),
])
def test_consent_identity_round13(field, want):
    step = RoutineStep(
        "click", field, expect=f"form:checkbox:{field}=on")
    assert _consequential_form_step(step) is want


# -- field identity exact ----------------------------------------------

@pytest.mark.parametrize("text,field,value", [
    ("fill certificate type with domicile",
     "certificate type", "domicile"),
    ("fill visa type with student", "visa type", "student"),
    ("fill branch code with Example",
     "branch code", "Example"),
    ("fill meter type with smart", "meter type", "smart"),
    ("fill scholarship type with merit",
     "scholarship type", "merit"),
    ("fill account category with general",
     "account category", "general"),
    ("fill payment channel with online",
     "payment channel", "online"),
    ("fill report type with blood", "report type", "blood"),
    ("fill lab name with Example", "lab name", "Example"),
    ("fill hospital department with Cardiology",
     "hospital department", "Cardiology"),
    ("fill card network with Visa", "card network", "Visa"),
    ("fill native city with Satara", "native city", "Satara"),
    ("fill birth city with Thane", "birth city", "Thane"),
    ("fill home address with Thane", "home address", "Thane"),
    ("fill hostel address with Pune",
     "hostel address", "Pune"),
    ("fill academic session with 2026-27",
     "academic session", "2026-27"),
    ("fill admission category with General",
     "admission category", "General"),
    ("fill interest area with Robotics",
     "interest area", "Robotics"),
    ("fill github username with example",
     "github username", "example"),
    ("fill doctor name with Example", "doctor name", "Example"),
    ("fill clinic city with Thane", "clinic city", "Thane"),
    ("fill lawyer name with Example", "lawyer name", "Example"),
    ("fill police station with Thane",
     "police station", "Thane"),
    ("fill flat number with 101", "flat number", "101"),
    ("fill room number with 12", "room number", "12"),
    ("fill seat type with Window", "seat type", "Window"),
    ("fill berth preference with Lower",
     "berth preference", "Lower"),
    ("fill meal preference with Veg",
     "meal preference", "Veg"),
    ("fill travel class with Sleeper",
     "travel class", "Sleeper"),
    ("fill journey date with 2027-01-01",
     "journey date", "2027-01-01"),
    ("vadilancha vyavasay madhe Teacher liha",
     "vadilancha vyavasay", "Teacher"),
    ("aaicha vyavasay madhe Teacher liha",
     "aaicha vyavasay", "Teacher"),
    ("gavache nav madhe Example liha",
     "gavache nav", "Example"),
    ("talukyache nav madhe Example liha",
     "talukyache nav", "Example"),
    ("jilhyache nav madhe Thane liha",
     "jilhyache nav", "Thane"),
    ("rajyache nav madhe Maharashtra liha",
     "rajyache nav", "Maharashtra"),
    ("deshache nav madhe Bharat liha",
     "deshache nav", "Bharat"),
    ("gaon ka naam mein Example likho",
     "gaon ka naam", "Example"),
    ("jila ka naam mein Thane likho",
     "jila ka naam", "Thane"),
    ("rajya ka naam mein Maharashtra likho",
     "rajya ka naam", "Maharashtra"),
])
def test_field_identity_round13(text, field, value):
    ss = steps(text)
    assert typed(text) == [value]
    assert ss[-1].target == field
    assert ss[-1].expect == f"form:field:{field}={value}"


# -- append quoted / prepend / replace --------------------------------

@pytest.mark.parametrize("text,field,value", [
    ('append "Pune, Maharashtra" to bio',
     "bio", "Pune, Maharashtra"),
    ("append 'Pune' to bio", "bio", "Pune"),
    ('append "a; b" to remarks', "remarks", "a; b"),
    # Punctuation suffixes stay exact (pinned neighbours).
    ("append (Pune) to bio", "bio", "(Pune)"),
    ("append - Pune to bio", "bio", "- Pune"),
    ("append : Pune to bio", "bio", ": Pune"),
])
def test_append_round13_exact(text, field, value):
    ss = steps(text)
    assert "ctrl+a" not in keys(text)
    assert typed(text) == [value]
    assert ss[-1].expect == \
        f"form:field_append:{field}={value}"


@pytest.mark.parametrize("text", [
    "prepend Mr to name",
    "name chya suruvatila Mr joda",
    "name ke shuru mein Mr jodo",
    # Replace without preview is a decline, never a
    # value typed over the field.
    "replace Pune with Mumbai in city",
    "city madhe Pune badlun Mumbai liha",
    "change city from Pune to Mumbai",
])
def test_prepend_replace_round13_never_append(text):
    no_plan(text)


@pytest.mark.parametrize("text,field,value", [
    ('fill notes with "a; b: c, d"',
     "notes", "a; b: c, d"),
    ("fill notes with 'x = y'", "notes", "x = y"),
    ('fill notes with "don\'t submit"',
     "notes", "don't submit"),
])
def test_quoted_literal_round13(text, field, value):
    ss = steps(text)
    assert typed(text) == [value]
    assert ss[-1].expect == f"form:field:{field}={value}"


# -- dropdown / radio / checkbox identity ------------------------------

@pytest.mark.parametrize("text,field,option", [
    ("select veg in meal preference dropdown",
     "meal preference", "veg"),
    ("select sleeper in travel class dropdown",
     "travel class", "sleeper"),
])
def test_dropdown_round13_exact(text, field, option):
    ss = steps(text)
    assert ss[0].target.lower() == field
    assert ss[-1].expect.lower() == \
        f"form:option={option.lower()}"
    assert typed(text) == []


@pytest.mark.parametrize("text,option", [
    ("select lower in berth preference radio", "lower"),
    ("select window in seat type radio", "window"),
])
def test_radio_round13_exact(text, option):
    ss = steps(text)
    assert ss[-1].expect.lower() == f"form:radio={option}"
    assert typed(text) == []


def test_checkbox_round13_public_exact():
    ss = steps("job alerts tick kara")
    assert ss[-1].expect == "form:checkbox:job alerts=on"


# -- inventory / progress queries read back ----------------------------

@pytest.mark.parametrize("text", [
    "how many fields are there",
    "how many required fields",
    "which page of form is this",
    "form madhe kiti page ahet",
    "form cha konta step ahe",
    "kitne step baki hain form mein",
    "form kiti takke bharla ahe",
    "how much form is complete",
    "form progress kiti ahe",
    "which fields are left",
    "konte fields baki ahet",
    "kaun se fields bache hain",
    "कोणते फील्ड बाकी आहेत",
    "फॉर्म किती भरला आहे",
])
def test_form_queries_round13_read_back(text):
    ss = steps(text)
    assert any(s.action == "read" for s in ss)
    assert typed(text) == []
    assert not any(s.action == "click" for s in ss)


# -- multi-step page / draft honesty -----------------------------------

@pytest.mark.parametrize("text,expect", [
    ("form cha pudhcha page", "form:page=next"),
    ("form madhe pudhcha page ughda", "form:page=next"),
    ("form cha magcha page", "form:page=back"),
    ("form draft save kara", "form:draft=saved"),
    ("form cha draft save kara", "form:draft=saved"),
])
def test_page_draft_round13_exact(text, expect):
    ss = steps(text)
    assert ss[-1].expect == expect
    assert typed(text) == []


def test_fill_draft_round13_exact():
    text = "city madhe Pune liha ani draft save kara"
    ss = steps(text)
    assert typed(text) == ["Pune"]
    assert ss[-1].expect == "form:draft=saved"
    assert not any(s.expect == "form:submitted" for s in ss)


# -- readiness bounds --------------------------------------------------

@pytest.mark.parametrize("label,value", [
    ("Rank", "0"), ("Rank", "-1"),
    ("Siblings", "-1"), ("Fees", "-100"),
    ("Admission year", "3000"), ("Admission year", "1800"),
    ("Enrollment year", "3000"), ("Joining year", "1800"),
    ("Marks obtained", "-5"), ("Total marks", "0"),
    ("Total marks", "-100"),
    ("Pincode", "012345"), ("PIN code", "012345"),
])
def test_readiness_bounds_round13_not_ready(label, value):
    elements = [el("e1", "textbox", label, value,
                   attrs={"required": "true"})]
    assert submit_readiness(obs(elements)) == "not_ready"


@pytest.mark.parametrize("label,value", [
    ("Rank", "1"), ("Siblings", "2"), ("Fees", "1000"),
    ("Admission year", "2027"), ("Marks obtained", "90"),
    ("Total marks", "100"), ("PIN code", "400601"),
])
def test_readiness_bounds_round13_ready(label, value):
    elements = [el("e1", "textbox", label, value,
                   attrs={"required": "true"})]
    assert submit_readiness(obs(elements)) == "ready"


@pytest.mark.parametrize("pairs,want", [
    ([("Check in date", "2027-01-01"),
      ("Check out date", "2026-01-01")], "not_ready"),
    ([("Check in date", "2026-01-01"),
      ("Check out date", "2027-01-01")], "ready"),
    ([("Departure date", "2027-01-01"),
      ("Return date", "2026-01-01")], "not_ready"),
    ([("Date of birth", "2020-01-01"),
      ("Admission date", "2019-01-01")], "not_ready"),
    ([("Valid from", "2027-01-01"),
      ("Valid to", "2026-01-01")], "not_ready"),
    ([("Course start date", "2027-01-01"),
      ("Course end date", "2026-01-01")], "not_ready"),
])
def test_readiness_date_pairs_round13(pairs, want):
    elements = [
        el(f"e{i}", "textbox", label, value,
           attrs={"required": "true"})
        for i, (label, value) in enumerate(pairs)]
    assert submit_readiness(obs(elements)) == want


# -- validation wording ------------------------------------------------

@pytest.mark.parametrize("text", [
    "Date of birth cannot be in future",
    "Please select an option",
    "Please choose a value",
    "Value is below minimum",
    "कृपया ईमेल टाका",
    "मोबाईल नंबर १० अंकांचा असावा",
    "हे क्षेत्र रिकामे ठेवू नका",
    "password chota hai",
    "umar 18 se kam hai",
])
def test_validation_wording_round13(text):
    assert validation_errors(obs([], text=text)), text


@pytest.mark.parametrize("text", [
    "Email verified successfully",
    "All fields valid",
    "Form is ready to submit",
])
def test_healthy_hints_round13_not_errors(text):
    assert validation_errors(obs([], text=text)) == []


# -- receipts / opposite veto ------------------------------------------

@pytest.mark.parametrize("text", [
    "Enrollment complete",
    "Registration confirmed",
    "Application under review",
])
def test_receipts_round13_prove(text):
    ok, _ = verify_form_expect(
        "form:submitted", "", obs([], text=text))
    assert ok is True


@pytest.mark.parametrize("text", [
    "Form saved successfully",
    "Saved as draft, not submitted",
    "Form saved but not submitted",
])
def test_draft_receipts_round13_prove_draft_only(text):
    ok, _ = verify_form_expect(
        "form:draft=saved", "", obs([], text=text))
    assert ok is True
    ok, _ = verify_form_expect(
        "form:submitted", "", obs([], text=text))
    assert ok is False


@pytest.mark.parametrize("text", [
    "Submission incomplete",
    "Application incomplete",
    "Documents under verification",
    "अर्ज अपूर्ण आहे",
    "form adhoora hai",
])
def test_receipt_opposite_veto_round13(text):
    for expect in ("form:submitted", "form:draft=saved"):
        ok, _ = verify_form_expect(
            expect, "", obs([], text=text))
        assert ok is False, (text, expect)


# -- gate: attribute twins, format, secret uploads ---------------------

@pytest.mark.parametrize("attr,v1,v2", [
    ("data-label", "first name", "last name"),
    ("data-name", "first_name", "last_name"),
    ("data-key", "firstName", "lastName"),
    ("data-bind", "firstName", "lastName"),
    ("for", "first-name", "last-name"),
    ("aria-labelledby", "first name", "last name"),
])
def test_gate_attr_twin_round13(attr, v1, v2):
    twins = [
        el("e1", "textbox", "Name", attrs={attr: v1}),
        el("e2", "textbox", "Name", attrs={attr: v2})]
    allow, _why, _st = gate(
        "form:field:first name=Aarav", twins)
    assert allow is True
    allow, _why, status = gate(
        "form:field:middle name=Aarav", twins)
    assert allow is False
    assert status == "needs_choice"


@pytest.mark.parametrize("attr,v1,v2", [
    ("data-label", "first name", "last name"),
    ("data-name", "first_name", "last_name"),
    ("data-key", "firstName", "lastName"),
    ("aria-labelledby", "first name", "last name"),
])
def test_verify_attr_twin_round13(attr, v1, v2):
    twins = [
        el("e1", "textbox", "Name", "Aarav",
           attrs={attr: v1}),
        el("e2", "textbox", "Name", "Shah",
           attrs={attr: v2})]
    ok, _ = verify_form_expect(
        "form:field:first name=Aarav", "", obs(twins))
    assert ok is True
    ok, _ = verify_form_expect(
        "form:field:first name=Shah", "", obs(twins))
    assert ok is False


def test_gate_ambiguous_twins_round13_needs_choice():
    twins = [el("e1", "textbox", "City"),
             el("e2", "textbox", "City")]
    allow, _why, status = gate("form:field:city=Pune", twins)
    assert allow is False
    assert status == "needs_choice"


@pytest.mark.parametrize("expect,elements", [
    ("form:field:rank=0", [el("e1", "textbox", "Rank")]),
    ("form:field:siblings=-1",
     [el("e1", "textbox", "Siblings")]),
    ("form:field:fees=-100", [el("e1", "textbox", "Fees")]),
    ("form:field:admission year=3000",
     [el("e1", "textbox", "Admission year")]),
    ("form:field:pin code=012345",
     [el("e1", "textbox", "PIN code")]),
    ("form:field:marks obtained=-5",
     [el("e1", "textbox", "Marks obtained")]),
    ("form:field:total marks=0",
     [el("e1", "textbox", "Total marks")]),
])
def test_gate_format_round13_blocked(expect, elements):
    allow, _why, _st = gate(expect, elements)
    assert allow is False


@pytest.mark.parametrize("expect,elements", [
    ("form:field:rank=1", [el("e1", "textbox", "Rank")]),
    ("form:field:fees=1000", [el("e1", "textbox", "Fees")]),
    ("form:field:pin code=400601",
     [el("e1", "textbox", "PIN code")]),
])
def test_gate_format_round13_allowed(expect, elements):
    allow, _why, _st = gate(expect, elements)
    assert allow is True


@pytest.mark.parametrize("name", [
    "authenticator-backup.txt", "2fa-backup.txt",
    "passkey.json", "webauthn.json", "keychain.db",
    "login-data.db", "vault-export.json",
    "bitwarden-export.json", "lastpass-export.csv",
    "ssh_config", "authorized_keys",
])
def test_gate_secret_shaped_upload_round13(name):
    allow, _why, _st = gate(
        f"form:upload={name}",
        [el("e1", "input", "Documents",
            attrs={"type": "file"})],
        target="documents", text=name)
    assert allow is False


@pytest.mark.parametrize("name", [
    "resume.pdf", "public-key.pub", "certificate.crt",
    "degree.pdf",
])
def test_gate_public_upload_round13_allowed(name):
    allow, _why, _st = gate(
        f"form:upload={name}",
        [el("e1", "input", "Documents",
            attrs={"type": "file"})],
        target="documents", text=name)
    assert allow is True


# -- dialogs human lane --------------------------------------------------

@pytest.mark.parametrize("title,texts,buttons,goal", [
    ("Confirm", ["Enable auto renew?"],
     ["Enable", "Cancel"], "fill city with Pune"),
    ("Confirm", ["Start paid subscription?"],
     ["Start", "Cancel"], "fill city with Pune"),
    ("Confirm", ["Slide to verify you are human"],
     ["Verify", "Cancel"], "submit the form"),
])
def test_dialog_human_round13(title, texts, buttons, goal):
    snap = DialogSnapshot(title=title, texts=texts,
                          buttons=buttons)
    decision = classify_dialog(snap, goal=goal)
    # Never the grant/start button: human lane, or a safe
    # dismiss of the offer, are the only honest outcomes.
    assert decision.action == "human" or \
        decision.button.lower() in ("cancel", "block")


# -- executor evidence vetoes / human lanes ------------------------------

class Site:
    name = "browser"

    def __init__(self, elements, after="", after_els=None):
        self.elements = list(elements)
        self.text = "Form"
        self.actions = []
        self.after = after
        self.after_els = after_els

    def observe(self):
        return obs(self.elements, self.text)

    def click(self, element):
        self.actions.append(("click", element.label))
        if self.after:
            self.text = self.after
        if self.after_els is not None:
            self.elements = list(self.after_els)
        return ""

    def type_text(self, element, text, **kw):
        self.actions.append(("type", element.label, text))
        self.elements = [
            el(e.ref, e.role, e.name,
               text if e.label == element.label else e.value,
               e.enabled, e.attrs)
            for e in self.elements]
        if self.after:
            self.text = self.after
        if self.after_els is not None:
            self.elements = list(self.after_els)
        return ""

    def press_key(self, key):
        self.actions.append(("key", key))
        return ""

    def scroll(self, direction="down"):
        return ""

    def open(self, target, argument=""):
        return "evidence: opened"

    def screenshot(self):
        return "error: capture failed"


def run(site, step, preapproved=True):
    op = HumanOperator(
        site, ProfileGate(Profile(
            user_name="T", autonomy_preset="limitless")),
        pace_seconds=0, sleeper=lambda s: None)
    return op.run("form task", "browser", [step],
                  preapproved=preapproved)


@pytest.mark.parametrize("after", [
    "Enrollment complete",
    "Registration confirmed",
])
def test_executor_fill_silent_extra_round13_not_claimed(after):
    site = Site([el("e1", "textbox", "City", "")], after)
    result = run(site, RoutineStep(
        "type", "city", text="Pune",
        expect="form:field:city=Pune"))
    assert not result.ok, result.detail
    assert site.actions == [("type", "City", "Pune")]


def test_executor_vault_twin_round13_exact_field_audit():
    # Swapped similar fields: a vault value for Password
    # is never typed into Confirm password (or anywhere)
    # without exact-field approval, and no value leaks
    # into the audit detail.
    site = Site([
        el("e1", "textbox", "Password", "",
           attrs={"type": "password"}),
        el("e2", "textbox", "Confirm password", "",
           attrs={"type": "password"})])
    result = run(site, RoutineStep(
        "type", "confirm password",
        text="vault:example-secret",
        expect="form:field:confirm password="
               "vault:example-secret"),
        preapproved=False)
    assert not result.ok, result.detail
    assert site.actions == []
    assert "example-secret" not in result.detail


def test_executor_ambiguous_field_round13_needs_choice():
    site = Site([el("e1", "textbox", "City", ""),
                 el("e2", "textbox", "City", "")])
    result = run(site, RoutineStep(
        "type", "city", text="Pune",
        expect="form:field:city=Pune"))
    assert not result.ok, result.detail
    assert site.actions == []


@pytest.mark.parametrize("label", [
    "Keycaptcha", "Slide to verify",
])
def test_executor_captcha_click_round13_human_lane(label):
    site = Site([el("e1", "checkbox", label, "",
                    attrs={"type": "checkbox"})])
    result = run(site, RoutineStep(
        "click", label.lower(),
        expect=f"form:checkbox:{label.lower()}=on"),
        preapproved=False)
    assert not result.ok, result.detail
    assert site.actions == []
