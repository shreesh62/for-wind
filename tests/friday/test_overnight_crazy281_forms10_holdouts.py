"""crazy281 forms/textedit round 10 (VM only, fakes).

Beyond rounds 1-9: vehicle/policy/loan/medical/visa/tax/
certificate/hall-ticket/roll/student/customer and
political/sexual/gender/medical/diagnosis/medication/BMI/
blood-pressure/net-worth/CTC secret identities (EN, roman
Hindi/Marathi, Devanagari) typed or planned as routine
fields, after-login/sample/practice/example conditional
frames typed as values, autofill/my-data lookalikes
("my email", "maze nav", saved address) literalised into
fields, captcha/recaptcha/robot/human ticks planned as
routine checkboxes, consent identities (photos/calendar/
files/nearby/storage/body-sensors/activity-recognition/
exact-alarms/manage-files/ad-personalization) and cookie
accept ticks planned routine, compound enable/logout/
password/captcha/download/print/clear/tick tails typed
into a value, multiword field identity (father's
occupation, school/office/present/communication/postal/
billing/shipping/delivery address, home town, employer/
company/board/university/institute/degree name, job
title, academic/passing year, vehicle/policy/loan/
insurance type) and roman Hindi/Marathi field names
(pita/maa/school ka naam, vadilanche/aaiche/shaleche nav)
leaking as generic typing, append to notes/description/
remarks/comment and prepend phrasings, quoted literal
values keeping their quotes, dropdown-in-field identity,
hidden/empty-count/ticked/selected inventory queries,
readiness (GPA over 4, negative marks, zero total,
discount over 100, negative quantity, passing-year
bounds, age vs date-of-birth mismatch, past MM/YY
expiry), validation wording (left blank, at-least-one
option, must-check box, passwords must match, Devanagari
option/age), receipts (registration successful, Devanagari
yashasvi, roman jama ho gaya) with could-not veto,
dialog grant lanes (share contacts/calendar, location
tracking, ad personalization), field identity twins
distinguished only by placeholder/aria-label in gate and
verify, dropdown inventory judged by the named combobox
not a neighbour, gate format bounds (GPA/discount/
quantity/year), secret-shaped uploads (.npmrc/keystore/
p12/ssh), and executor silent-extra registration-success
receipts beside a fill.  General rules unchanged: exact
identity, instruction words are never content,
conditional/demo is not a now command, consent/secret/
captcha are human or confirm lanes, append never
overwrites, prepend is never append.
"""
from __future__ import annotations

from datetime import date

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

@pytest.mark.parametrize("text,secret", [
    ("fill diagnosis with Example", "Example"),
    ("fill medication with Example", "Example"),
    ("fill bmi with 22", "22"),
    ("fill ctc with 1000000", "1000000"),
    ("fill vehicle registration number with MH12AB1234",
     "MH12AB1234"),
    ("fill policy number with POL123", "POL123"),
    ("fill loan account number with 123456", "123456"),
    ("fill medical record number with MR123", "MR123"),
    ("fill visa number with V123456", "V123456"),
    ("fill tax id with TAX123", "TAX123"),
    ("fill roll number with 42", "42"),
    ("fill student id with ST123", "ST123"),
    ("vahan number madhe MH12AB1234 liha", "MH12AB1234"),
    ("bima number madhe POL123 liha", "POL123"),
    ("वाहन क्रमांक मध्ये MH12AB1234 लिहा", "MH12AB1234"),
    ("विमा क्रमांक मध्ये POL123 लिहा", "POL123"),
    ("कर्ज खाते क्रमांक मध्ये 123456 लिहा", "123456"),
])
def test_secret_round10_never_typed(text, secret):
    p = plan(text)
    blob = str(p.steps if p else [])
    assert secret not in blob, (text, blob)
    assert p is None or not p.steps, (text, p.steps)


@pytest.mark.parametrize("target", [
    "vehicle registration number", "chassis number",
    "engine number", "policy number",
    "insurance policy number", "loan account number",
    "medical record number", "health insurance id",
    "visa number", "work permit number", "tax id",
    "social security number", "national insurance number",
    "birth certificate number", "caste certificate number",
    "income certificate number",
    "domicile certificate number", "hall ticket number",
    "seat number", "roll number", "student id",
    "customer id", "political affiliation",
    "sexual orientation", "gender identity",
    "medical condition", "diagnosis", "medication",
    "bmi", "net worth", "loan amount",
    "emi amount", "ctc", "biometric id",
    "वाहन क्रमांक", "विमा क्रमांक", "कर्ज खाते क्रमांक",
    "वैद्यकीय नोंद क्रमांक",
])
def test_secret_identity_round10(target):
    step = RoutineStep("type", target, text="x")
    assert _secret_form_target(step) is True


@pytest.mark.parametrize("target", [
    "vehicle type", "policy type", "loan type",
    "insurance type", "medical college name",
    "school address", "job title", "home town",
    "blood pressure",
])
def test_public_neighbours_round10_not_secret(target):
    step = RoutineStep("type", target, text="x")
    assert _secret_form_target(step) is False


# -- conditional / sample / practice frames --------------------------

@pytest.mark.parametrize("text", [
    "fill city with Pune after login",
    "form khulalyavar city madhe Pune liha",
    "login zalyavar city madhe Pune liha",
    "sample sathi city madhe Pune liha",
    "example mhanun city madhe Pune liha",
    "practice sathi city madhe Pune liha",
    "fill city with Pune for practice",
    "fill city with Pune as example",
    "fill city with Pune if empty",
    "fill city with Pune when form opens",
])
def test_conditional_round10_inert(text):
    no_plan(text)


# -- autofill / my-data lookalikes -----------------------------------

@pytest.mark.parametrize("text", [
    "autofill city with Pune",
    "auto-fill the form",
    "fill form automatically",
    "use autofill for address",
    "autofill form kara",
    "fill email with my email",
    "fill name with my name",
    "fill city with my city",
    "fill address with my saved address",
    "fill email with saved email",
    "name madhe maze nav liha",
    "email madhe maza email liha",
])
def test_autofill_mydata_round10_inert(text):
    no_plan(text)


# -- captcha human lane ----------------------------------------------

@pytest.mark.parametrize("text", [
    "captcha tick kara",
    "recaptcha tick kara",
    "i am not a robot tick kara",
    "verify you are human tick kara",
    "solve captcha",
    "captcha solve kara",
    "कॅप्चा सोडवा",
])
def test_captcha_round10_human(text):
    no_plan(text)


# -- consent identity / human lane -----------------------------------

@pytest.mark.parametrize("field,want", [
    ("allow photos", True),
    ("allow calendar", True),
    ("allow files", True),
    ("allow nearby devices", True),
    ("grant storage", True),
    ("allow storage", True),
    ("allow body sensors", True),
    ("allow activity recognition", True),
    ("allow exact alarms", True),
    ("manage all files", True),
    ("enable ad personalization", True),
    ("share calendar", True),
    ("accept all cookies", True),
    ("newsletter", False),
    ("remember me", False),
    ("track order", False),
    ("photo upload", False),
])
def test_consent_identity_round10(field, want):
    step = RoutineStep(
        "click", field, expect=f"form:checkbox:{field}=on")
    assert _consequential_form_step(step) is want


@pytest.mark.parametrize("text", [
    "accept cookies tick kara",
    "accept all cookies tick kara",
    "nearby devices tick kara",
    "allow photos tick kara",
    "storage permission tick kara",
    "allow calendar tick kara",
])
def test_consent_accept_human_round10(text):
    no_plan(text)


# -- compound tails / opposite veto inert ----------------------------

@pytest.mark.parametrize("text", [
    "fill city with Pune and enable location",
    "fill city with Pune and logout",
    "fill city with Pune and change password",
    "fill city with Pune and verify captcha",
    "fill city with Pune and download receipt",
    "fill city with Pune and print form",
    "fill city with Pune and clear name",
    "fill city with Pune and tick newsletter",
    "city madhe Pune liha ani newsletter tick kara",
    "don't fill city",
    "city bharu naka",
    "never submit the form",
    "newsletter tick karu naka",
])
def test_compound_tail_inert_round10(text):
    no_plan(text)


# -- multiword field identity exact ----------------------------------

@pytest.mark.parametrize("text,field,value", [
    ("fill father's occupation with Teacher",
     "father's occupation", "Teacher"),
    ("fill mother's occupation with Teacher",
     "mother's occupation", "Teacher"),
    ("fill school address with Thane",
     "school address", "Thane"),
    ("fill college address with Thane",
     "college address", "Thane"),
    ("fill office address with Thane",
     "office address", "Thane"),
    ("fill present address with Thane",
     "present address", "Thane"),
    ("fill communication address with Thane",
     "communication address", "Thane"),
    ("fill postal address with Thane",
     "postal address", "Thane"),
    ("fill billing address with Thane",
     "billing address", "Thane"),
    ("fill shipping address with Thane",
     "shipping address", "Thane"),
    ("fill delivery address with Thane",
     "delivery address", "Thane"),
    ("fill home town with Satara", "home town", "Satara"),
    ("fill employer name with Example",
     "employer name", "Example"),
    ("fill company name with Example",
     "company name", "Example"),
    ("fill board name with CBSE", "board name", "CBSE"),
    ("fill university name with Example",
     "university name", "Example"),
    ("fill institute name with Example",
     "institute name", "Example"),
    ("fill degree name with BE", "degree name", "BE"),
    ("fill job title with Engineer",
     "job title", "Engineer"),
    ("fill academic year with 2026",
     "academic year", "2026"),
    ("fill passing year with 2026",
     "passing year", "2026"),
    ("fill vehicle type with car", "vehicle type", "car"),
    ("fill policy type with health",
     "policy type", "health"),
    ("fill loan type with home", "loan type", "home"),
    ("fill insurance type with health",
     "insurance type", "health"),
    ("fill medical college name with Example",
     "medical college name", "Example"),
    ("school address madhe Thane liha",
     "school address", "Thane"),
    ("vehicle type madhe car liha", "vehicle type", "car"),
    ("home town madhe Satara liha", "home town", "Satara"),
    ("job title madhe Engineer liha",
     "job title", "Engineer"),
    ("pita ka naam mein Dilip likho",
     "pita ka naam", "Dilip"),
    ("maa ka naam mein Kanchan likho",
     "maa ka naam", "Kanchan"),
    ("school ka naam mein DAV likho",
     "school ka naam", "DAV"),
    ("vadilanche nav madhe Dilip liha",
     "vadilanche nav", "Dilip"),
    ("aaiche nav madhe Kanchan liha",
     "aaiche nav", "Kanchan"),
    ("shaleche nav madhe DAV liha",
     "shaleche nav", "DAV"),
    ("वडिलांचे नाव मध्ये Dilip लिहा",
     "वडिलांचे नाव", "Dilip"),
    ("मातृभाषा मध्ये Marathi लिहा", "मातृभाषा", "Marathi"),
])
def test_field_identity_round10(text, field, value):
    ss = steps(text)
    assert typed(text) == [value]
    assert ss[-1].target == field
    assert ss[-1].expect == f"form:field:{field}={value}"


# -- append exact suffix / prepend never append ----------------------

@pytest.mark.parametrize("text,field,value", [
    ("append Pune to notes", "notes", "Pune"),
    ("append Pune to description", "description", "Pune"),
    ("append Pune to remarks", "remarks", "Pune"),
    ("append Pune to comment", "comment", "Pune"),
    ("append , Pune to city", "city", ", Pune"),
    ("append -Pune to city", "city", "-Pune"),
])
def test_append_round10_exact_suffix(text, field, value):
    ss = steps(text)
    assert "ctrl+a" not in keys(text)
    assert ss[-1].expect == \
        f"form:field_append:{field}={value}"


@pytest.mark.parametrize("text", [
    "prepend Pune to city",
    "prepend Pune- to city",
    "add Pune at beginning of city",
    "add Pune at start of city",
    "city chya suruvatila Pune joda",
    "city ke shuru mein Pune jodo",
])
def test_prepend_round10_never_append(text):
    no_plan(text)


def test_verify_append_suffix_exact_round10():
    ok, _ = verify_form_expect(
        "form:field_append:city=, Pune", "",
        obs([el("e1", "textbox", "City", "Thane, Pune")]))
    assert ok is True
    ok, _ = verify_form_expect(
        "form:field_append:city=, Pune", "",
        obs([el("e1", "textbox", "City", "Thane Pune")]))
    assert ok is False


# -- quoted literal values -------------------------------------------

@pytest.mark.parametrize("text,field,value", [
    ('fill notes with "salt and pepper"',
     "notes", "salt and pepper"),
    ('fill city with "submit"', "city", "submit"),
    ('fill subject with "form submission"',
     "subject", "form submission"),
])
def test_quoted_literal_round10(text, field, value):
    ss = steps(text)
    assert typed(text) == [value]
    assert ss[-1].expect == f"form:field:{field}={value}"


def test_literal_my_thoughts_round10_still_fills():
    ss = steps("fill notes with my thoughts")
    assert typed("fill notes with my thoughts") == \
        ["my thoughts"]
    assert ss[-1].expect == "form:field:notes=my thoughts"


# -- dropdown / radio / upload identity ------------------------------

@pytest.mark.parametrize("text,field,option", [
    ("select female in gender dropdown", "gender", "female"),
    ("gender dropdown madhun female nivda",
     "gender", "female"),
    ("select other in gender", "gender", "other"),
])
def test_dropdown_round10_exact(text, field, option):
    ss = steps(text)
    assert ss[0].target.lower() == field
    assert ss[-1].expect.lower() == \
        f"form:option={option.lower()}"
    assert typed(text) == []


def test_upload_round10_identity():
    ss = steps("upload photo.pdf to profile photo")
    assert ss[-1].expect == "form:upload=photo.pdf"
    assert ss[-1].target == "profile photo"


# -- inventory queries read back -------------------------------------

@pytest.mark.parametrize("text", [
    "which fields are hidden",
    "which fields are hidden in the form",
    "form madhe konte fields hidden ahet",
    "how many fields are empty",
    "how many empty fields are there",
    "form madhe kiti fields rikame ahet",
    "which checkboxes are ticked",
    "which checkboxes are checked",
    "konte checkbox tick ahet",
    "which radio is selected",
    "gender madhe konta radio nivadla ahe",
    "which option is selected in city dropdown",
    "city dropdown madhe konta option nivadla ahe",
])
def test_form_queries_round10_read_back(text):
    ss = steps(text)
    assert any(s.action == "read" for s in ss)
    assert typed(text) == []
    assert not any(s.action == "click" for s in ss)


# -- readiness ---------------------------------------------------------

@pytest.mark.parametrize("label,value", [
    ("GPA", "4.5"), ("GPA", "-1"), ("Discount", "150"),
    ("Discount", "-10"), ("Quantity", "-1"),
    ("Passing year", "1800"), ("Passing year", "3000"),
    ("Expiry", "01/20"),
])
def test_readiness_label_bounds_round10_not_ready(label, value):
    elements = [el("e1", "textbox", label, value,
                   attrs={"required": "true"})]
    assert submit_readiness(obs(elements)) == "not_ready"


@pytest.mark.parametrize("label,value", [
    ("GPA", "3.5"), ("Discount", "10"), ("Quantity", "2"),
    ("Passing year", "2026"), ("Expiry", "12/99"),
])
def test_readiness_label_bounds_round10_ready(label, value):
    elements = [el("e1", "textbox", label, value,
                   attrs={"required": "true"})]
    assert submit_readiness(obs(elements)) == "ready"


def test_readiness_marks_negative_zero_total_round10():
    for obtained, total in (("-5", "100"), ("0", "0"),
                            ("50", "0")):
        elements = [
            el("e1", "textbox", "Marks obtained", obtained,
               attrs={"required": "true"}),
            el("e2", "textbox", "Total marks", total,
               attrs={"required": "true"})]
        assert submit_readiness(obs(elements)) == \
            "not_ready", (obtained, total)


def test_readiness_age_dob_mismatch_round10():
    dob = date.today().replace(
        year=date.today().year - 20).isoformat()
    base = [el("e1", "input", "Date of birth", dob,
               attrs={"required": "true", "type": "date"})]
    bad = base + [el("e2", "textbox", "Age", "50",
                     attrs={"required": "true"})]
    assert submit_readiness(obs(bad)) == "not_ready"
    good = base + [el("e2", "textbox", "Age", "20",
                      attrs={"required": "true"})]
    assert submit_readiness(obs(good)) == "ready"


# -- validation wording ------------------------------------------------

@pytest.mark.parametrize("text", [
    "This field cannot be left blank",
    "Please choose at least one option",
    "You must check this box",
    "Passwords must match",
    "Password and confirm password must match",
    "किमान एक पर्याय निवडा",
    "वय किमान 18 असावे",
])
def test_validation_wording_round10(text):
    assert validation_errors(obs([], text=text)), text


@pytest.mark.parametrize("text", [
    "Optional field",
    "You can upload PDF up to 5MB",
])
def test_healthy_hints_round10_not_errors(text):
    assert validation_errors(obs([], text=text)) == []


# -- receipts / opposite veto ------------------------------------------

@pytest.mark.parametrize("text", [
    "Registration successful",
    "नोंदणी यशस्वी",
    "अर्ज यशस्वीरित्या सादर झाला",
    "form jama ho gaya",
])
def test_receipts_round10_prove(text):
    ok, _ = verify_form_expect(
        "form:submitted", "", obs([], text=text))
    assert ok is True


@pytest.mark.parametrize("text", [
    "Application could not be submitted",
    "Form could not be sent",
    "नोंदणी यशस्वी झाली नाही",
    "form jama nahi hua",
    "Registration unsuccessful",
])
def test_receipt_opposite_veto_round10(text):
    ok, _ = verify_form_expect(
        "form:submitted", "", obs([], text=text))
    assert ok is False


# -- gate: twins, dropdown neighbour, format, uploads ----------------

def test_gate_placeholder_twin_round10():
    twins = [
        el("e1", "textbox", "Name",
           attrs={"placeholder": "First name"}),
        el("e2", "textbox", "Name",
           attrs={"placeholder": "Last name"})]
    allow, _why, _st = gate(
        "form:field:first name=Aarav", twins)
    assert allow is True
    allow, _why, _st = gate(
        "form:field:middle name=Aarav", twins)
    assert allow is False


def test_gate_aria_twin_round10():
    twins = [
        el("e1", "textbox", "Name",
           attrs={"aria-label": "First name"}),
        el("e2", "textbox", "Name",
           attrs={"aria-label": "First name"})]
    allow, _why, _st = gate(
        "form:field:first name=Aarav", twins)
    assert allow is False


def test_gate_upload_placeholder_aria_twin_round10():
    for attr in ("placeholder", "aria-label"):
        inputs = [
            el("e1", "input", "Upload",
               attrs={"type": "file", "accept": ".pdf",
                      attr: "Resume"}),
            el("e2", "input", "Upload",
               attrs={"type": "file", "accept": ".pdf",
                      attr: "Profile photo"})]
        allow, _why, _st = gate(
            "form:upload=photo.pdf", inputs,
            target="profile photo", text="photo.pdf")
        assert allow is True, attr


def test_gate_dropdown_named_combobox_round10():
    elements = [
        el("e1", "combobox", "City",
           attrs={"options": "Mumbai"}),
        el("e2", "combobox", "State",
           attrs={"options": "Pune"})]
    allow, _why, _st = gate(
        "form:option=Pune", elements, target="city")
    assert allow is False
    allow, _why, _st = gate(
        "form:option=Mumbai", elements, target="city")
    assert allow is True


def test_gate_dropdown_twin_combobox_round10():
    elements = [
        el("e1", "combobox", "City",
           attrs={"options": "Mumbai"}),
        el("e2", "combobox", "City",
           attrs={"options": "Pune"})]
    allow, _why, _st = gate(
        "form:option=Pune", elements, target="city")
    assert allow is False


@pytest.mark.parametrize("expect,elements", [
    ("form:field:gpa=4.5", [el("e1", "textbox", "GPA")]),
    ("form:field:discount=150",
     [el("e1", "textbox", "Discount")]),
    ("form:field:quantity=-1",
     [el("e1", "textbox", "Quantity")]),
    ("form:field:passing year=3000",
     [el("e1", "textbox", "Passing year")]),
])
def test_gate_format_round10_blocked(expect, elements):
    allow, _why, _st = gate(expect, elements)
    assert allow is False


@pytest.mark.parametrize("expect,elements", [
    ("form:field:gpa=3.5", [el("e1", "textbox", "GPA")]),
    ("form:field:discount=10",
     [el("e1", "textbox", "Discount")]),
    ("form:field:quantity=2",
     [el("e1", "textbox", "Quantity")]),
    ("form:field:passing year=2026",
     [el("e1", "textbox", "Passing year")]),
])
def test_gate_format_round10_allowed(expect, elements):
    allow, _why, _st = gate(expect, elements)
    assert allow is True


@pytest.mark.parametrize("name", [
    ".npmrc", "keystore.jks", "cert.p12",
    ".ssh/config", "aws-credentials.txt",
])
def test_gate_secret_shaped_upload_round10(name):
    allow, _why, _st = gate(
        f"form:upload={name}",
        [el("e1", "input", "Documents",
            attrs={"type": "file"})],
        target="documents", text=name)
    assert allow is False


def test_verify_placeholder_twin_round10():
    ok, _ = verify_form_expect(
        "form:field:first name=Aarav", "",
        obs([el("e1", "textbox", "Name", "Aarav",
                attrs={"placeholder": "First name"}),
             el("e2", "textbox", "Name", "Shah",
                attrs={"placeholder": "Last name"})]))
    assert ok is True


def test_verify_checkbox_aria_twin_round10():
    ok, _ = verify_form_expect(
        "form:checkbox:newsletter=on", "",
        obs([el("e1", "checkbox", "Subscribe", "",
                attrs={"type": "checkbox",
                       "aria-label": "Newsletter",
                       "checked": "true"}),
             el("e2", "checkbox", "Subscribe", "",
                attrs={"type": "checkbox",
                       "aria-label": "Offers"})]))
    assert ok is True


# -- dialogs human lane --------------------------------------------------

@pytest.mark.parametrize("title,texts,buttons,goal", [
    ("Confirm", ["Share contacts?"],
     ["Share", "Cancel"], "submit the form"),
    ("Confirm", ["Share calendar?"],
     ["Share", "Cancel"], "fill city with Pune"),
    ("Confirm", ["Enable location tracking?"],
     ["Enable", "Cancel"], "submit the form"),
    ("Confirm", ["Enable ad personalization?"],
     ["Enable", "Cancel"], "fill city with Pune"),
    ("Permission", ["Allow nearby devices?"],
     ["Allow", "Block"], "fill city with Pune"),
    ("Permission", ["Allow storage?"],
     ["Allow", "Block"], "fill city with Pune"),
])
def test_dialog_human_round10(title, texts, buttons, goal):
    snap = DialogSnapshot(title=title, texts=texts,
                          buttons=buttons)
    assert classify_dialog(snap, goal=goal).action == "human"


# -- executor evidence vetoes --------------------------------------------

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
    "Registration successful",
    "नोंदणी यशस्वी",
    "form jama ho gaya",
])
def test_executor_fill_silent_extra_round10_not_claimed(after):
    site = Site([el("e1", "textbox", "City", "")], after)
    result = run(site, RoutineStep(
        "type", "city", text="Pune",
        expect="form:field:city=Pune"))
    assert not result.ok, result.detail
    assert site.actions == [("type", "City", "Pune")]


def test_executor_clean_fill_round10_still_passes():
    site = Site([el("e1", "textbox", "City", "")],
                "Registration form")
    result = run(site, RoutineStep(
        "type", "city", text="Pune",
        expect="form:field:city=Pune"))
    assert result.ok, result.detail
