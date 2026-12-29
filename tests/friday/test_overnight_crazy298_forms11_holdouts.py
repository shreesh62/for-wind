"""crazy298 forms/textedit round 11 (VM only, fakes).

Beyond rounds 1-10: banking/medical/legal secret identities
(IBAN/routing/sort-code/credit-limit/patient/prescription/
consumer/connection/property-tax/court-case/FIR/criminal-
record/genetic/pregnancy/HIV/mental-health/cholesterol and
roman/Devanagari bank/patient/ration shapes), once-loaded/
whenever/next-visit/dummy/test-data conditional frames and
on-file/on-record autofill lookalikes typed as values,
human/bot-check/cloudflare/hcaptcha ticks and personalised-
ads/marketing/tracking-cookie consent ticks planned routine,
upload/sign/logout compound tails typed into a value or
executed, family/address/employer field identity (guardian/
spouse occupation, sibling/grandparent names, emergency/
nominee relation, registered/employer/company address and
city, organisation/department/team/project/client/vendor/
manager, current/previous employer, experience, bank/
hospital/clinic/court name, property/connection/licence
type) in EN/roman Hindi/Marathi/Devanagari, append to
bio/summary/objective/skills and suffix shapes, quoted
comma/equals literals, marital/category dropdowns and
field-named radios, enabled/disabled/filled/uploaded
inventory queries, readiness/gate bounds (attendance,
discount-percent, tax-rate, experience, children/dependents,
height/weight units, BMI, negative amount/price/total,
graduation year, future birth and impossible dates as plain
text, leaving-before-joining), validation wording (file-type
unsupported, upload/sign/verify asks, minimum age, only-
numbers/alphabets, no special characters/spaces, Devanagari
valid-email/age/signature, roman required/valid-email/file-
size), receipts (submission complete, enrollment successful,
roman/Devanagari saved/received) with incomplete/not-saved
vetoes, title-attribute label twins in gate/verify/dropdown/
upload/checkbox, secret-shaped uploads (service-account,
vault, ssh-key, otp/pin/cvv files), dialog marketing-cookie/
diagnostics/usage-data/precise-location grants, and executor
silent-extra submission-complete/enrollment receipts.
General rules unchanged: exact identity, instruction words
are never content, conditional/demo is not a now command,
consent/secret/captcha are human or confirm lanes, append
never overwrites, prepend is never append.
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

@pytest.mark.parametrize("text,secret", [
    ("fill iban with DE89370400440532013000",
     "DE89370400440532013000"),
    ("fill routing number with 021000021", "021000021"),
    ("fill sort code with 12-34-56", "12-34-56"),
    ("fill credit limit with 100000", "100000"),
    ("fill outstanding balance with 5000", "5000"),
    ("fill patient id with P123", "P123"),
    ("fill prescription number with RX123", "RX123"),
    ("fill electricity consumer number with C123", "C123"),
    ("fill property tax number with PT123", "PT123"),
    ("fill court case number with C123", "C123"),
    ("fill fir number with F123", "F123"),
    ("fill criminal record with Example", "Example"),
    ("fill pregnancy status with Example", "Example"),
    ("fill hiv status with Example", "Example"),
    ("fill mental health condition with Example", "Example"),
    ("fill cholesterol with 180", "180"),
    ("fill blood sugar with 120", "120"),
    ("bank khata number madhe 123456 liha", "123456"),
    ("आयएफएससी कोड मध्ये HDFC0001234 लिहा", "HDFC0001234"),
    ("रुग्ण क्रमांक मध्ये P123 लिहा", "P123"),
    ("रेशन कार्ड क्रमांक मध्ये R123 लिहा", "R123"),
])
def test_secret_round11_never_typed(text, secret):
    p = plan(text)
    blob = str(p.steps if p else [])
    assert secret not in blob, (text, blob)
    assert p is None or not p.steps, (text, p.steps)


@pytest.mark.parametrize("target", [
    "iban", "routing number", "sort code", "credit limit",
    "outstanding balance", "debt amount", "pension number",
    "insurance claim number", "hospital id", "patient id",
    "prescription number", "lab report number",
    "vaccination id", "electricity consumer number",
    "gas connection number", "water connection number",
    "property tax number", "trade licence number",
    "court case number", "fir number", "criminal record",
    "arrest record", "genetic data", "fingerprint data",
    "iris scan", "voice print", "face template",
    "dna profile", "pregnancy status", "hiv status",
    "mental health condition", "addiction history",
    "therapy notes", "sexual history", "blood sugar",
    "cholesterol", "oxygen saturation", "pulse rate",
    "bank khata number", "आयएफएससी कोड", "रुग्ण क्रमांक",
    "रेशन कार्ड क्रमांक",
])
def test_secret_identity_round11(target):
    step = RoutineStep("type", target, text="x")
    assert _secret_form_target(step) is True


@pytest.mark.parametrize("target", [
    "bank name", "branch city", "hospital name",
    "clinic name", "court name", "property type",
    "connection type", "licence type", "license type",
])
def test_public_neighbours_round11_not_secret(target):
    step = RoutineStep("type", target, text="x")
    assert _secret_form_target(step) is False


# -- conditional / dummy / on-file frames inert ----------------------

@pytest.mark.parametrize("text", [
    "fill city with Pune once page loads",
    "fill city with Pune whenever possible",
    "fill city with Pune in background",
    "fill city with Pune on next visit",
    "fill city with Pune next time",
    "fill city with Pune for dummy data",
    "fill city with Pune test data",
    "fill city with Pune as dummy",
    "page load zalyavar city madhe Pune liha",
    "vel milel tevha city madhe Pune liha",
    "namuna mhanun city madhe Pune liha",
    "fill email with email on file",
    "fill phone with phone on file",
    "fill name with name on record",
    "fill address with address on file",
])
def test_conditional_autofill_round11_inert(text):
    no_plan(text)


# -- captcha / consent human lane ------------------------------------

@pytest.mark.parametrize("text", [
    "i am human tick kara",
    "bot check tick kara",
    "cloudflare tick kara",
    "hcaptcha tick kara",
    "personalised ads tick kara",
    "personalized ads tick kara",
    "accept marketing cookies tick kara",
    "accept tracking cookies tick kara",
])
def test_captcha_consent_round11_human(text):
    no_plan(text)


@pytest.mark.parametrize("field,want", [
    ("allow precise location", True),
    ("allow background location", True),
    ("share diagnostics", True),
    ("share usage data", True),
    ("personalised ads", True),
    ("accept marketing cookies", True),
    ("accept tracking cookies", True),
    ("allow third party cookies", True),
    ("allow cross app tracking", True),
    ("order updates", False),
    ("delivery updates", False),
    ("exam alerts", False),
])
def test_consent_identity_round11(field, want):
    step = RoutineStep(
        "click", field, expect=f"form:checkbox:{field}=on")
    assert _consequential_form_step(step) is want


# -- compound tails inert / exact submit compound --------------------

@pytest.mark.parametrize("text", [
    "fill city with Pune and upload resume.pdf",
    "fill city with Pune and sign agreement",
    "fill city with Pune then logout",
    "city madhe Pune liha ani otp verify kara",
])
def test_compound_tail_inert_round11(text):
    no_plan(text)


def test_fill_also_submit_round11_exact():
    ss = steps("fill city with Pune and also submit")
    assert typed("fill city with Pune and also submit") == \
        ["Pune"]
    assert ss[-1].expect == "form:submitted"


# -- family / address / employer field identity exact ----------------

@pytest.mark.parametrize("text,field,value", [
    ("fill guardian occupation with Teacher",
     "guardian occupation", "Teacher"),
    ("fill spouse occupation with Teacher",
     "spouse occupation", "Teacher"),
    ("fill sibling name with Example",
     "sibling name", "Example"),
    ("fill brother name with Example",
     "brother name", "Example"),
    ("fill sister name with Example",
     "sister name", "Example"),
    ("fill grandfather name with Example",
     "grandfather name", "Example"),
    ("fill grandmother name with Example",
     "grandmother name", "Example"),
    ("fill guardian relation with Uncle",
     "guardian relation", "Uncle"),
    ("fill emergency contact relation with Father",
     "emergency contact relation", "Father"),
    ("fill nominee relation with Wife",
     "nominee relation", "Wife"),
    ("fill registered address with Thane",
     "registered address", "Thane"),
    ("fill employer address with Thane",
     "employer address", "Thane"),
    ("fill company address with Thane",
     "company address", "Thane"),
    ("fill employer city with Mumbai",
     "employer city", "Mumbai"),
    ("fill office city with Mumbai", "office city", "Mumbai"),
    ("fill temporary city with Pune",
     "temporary city", "Pune"),
    ("fill correspondence city with Thane",
     "correspondence city", "Thane"),
    ("fill organization name with Example",
     "organization name", "Example"),
    ("fill organisation name with Example",
     "organisation name", "Example"),
    ("fill department name with Electrical",
     "department name", "Electrical"),
    ("fill team name with Example", "team name", "Example"),
    ("fill project name with Example",
     "project name", "Example"),
    ("fill client name with Example",
     "client name", "Example"),
    ("fill vendor name with Example",
     "vendor name", "Example"),
    ("fill manager name with Example",
     "manager name", "Example"),
    ("fill reporting manager with Example",
     "reporting manager", "Example"),
    ("fill current employer with Example",
     "current employer", "Example"),
    ("fill previous employer with Example",
     "previous employer", "Example"),
    ("fill work experience with 5 years",
     "work experience", "5 years"),
    ("fill years of experience with 5",
     "years of experience", "5"),
    ("fill bank name with HDFC", "bank name", "HDFC"),
    ("fill hospital name with Example",
     "hospital name", "Example"),
    ("fill clinic name with Example",
     "clinic name", "Example"),
    ("fill court name with Example", "court name", "Example"),
    ("fill property type with flat", "property type", "flat"),
    ("fill connection type with domestic",
     "connection type", "domestic"),
    ("fill licence type with trade", "licence type", "trade"),
    ("guardian occupation madhe Teacher liha",
     "guardian occupation", "Teacher"),
    ("employer address madhe Thane liha",
     "employer address", "Thane"),
    ("department name madhe Electrical liha",
     "department name", "Electrical"),
    ("bhai ka naam mein Example likho",
     "bhai ka naam", "Example"),
    ("behen ka naam mein Example likho",
     "behen ka naam", "Example"),
    ("bhau che nav madhe Example liha",
     "bhau che nav", "Example"),
    ("bahiniche nav madhe Example liha",
     "bahiniche nav", "Example"),
    ("ajobanche nav madhe Example liha",
     "ajobanche nav", "Example"),
    ("आपत्कालीन संपर्क नाव मध्ये Example लिहा",
     "आपत्कालीन संपर्क नाव", "Example"),
])
def test_field_identity_round11(text, field, value):
    ss = steps(text)
    assert typed(text) == [value]
    assert ss[-1].target == field
    assert ss[-1].expect == f"form:field:{field}={value}"


# -- append exact suffix / prepend never append ----------------------

@pytest.mark.parametrize("text,field,value", [
    ("append Pune to bio", "bio", "Pune"),
    ("append Pune to summary", "summary", "Pune"),
    ("append Pune to objective", "objective", "Pune"),
    ("append Pune to skills", "skills", "Pune"),
    ("bio chya shevti Pune joda", "bio", "Pune"),
    ("summary ke ant mein Pune jodo", "summary", "Pune"),
    ("suffix Pune to city", "city", "Pune"),
    ("add Pune at end of bio", "bio", "Pune"),
])
def test_append_round11_exact_suffix(text, field, value):
    ss = steps(text)
    assert "ctrl+a" not in keys(text)
    assert ss[-1].expect == \
        f"form:field_append:{field}={value}"


@pytest.mark.parametrize("text", [
    "prepend Dr to name",
    "add Dr before name",
    "name chya aadhi Dr joda",
    "name ke pehle Dr jodo",
    "prefix Pune to city",
])
def test_prepend_round11_never_append(text):
    no_plan(text)


# -- quoted literal values -------------------------------------------

@pytest.mark.parametrize("text,field,value", [
    ('fill notes with "hello, world"',
     "notes", "hello, world"),
    ('fill notes with "a=b"', "notes", "a=b"),
    ('fill subject with "Re: form"', "subject", "Re: form"),
])
def test_quoted_literal_round11(text, field, value):
    ss = steps(text)
    assert typed(text) == [value]
    assert ss[-1].expect == f"form:field:{field}={value}"


# -- dropdown / radio / upload identity ------------------------------

@pytest.mark.parametrize("text,field,option", [
    ("select married in marital status dropdown",
     "marital status", "married"),
    ("marital status dropdown madhe married nivda",
     "marital status", "married"),
    ("select obc in category dropdown", "category", "obc"),
    ("category dropdown madhe obc nivda", "category", "obc"),
])
def test_dropdown_round11_exact(text, field, option):
    ss = steps(text)
    assert ss[0].target.lower() == field
    assert ss[-1].expect.lower() == \
        f"form:option={option.lower()}"
    assert typed(text) == []


@pytest.mark.parametrize("text,option", [
    ("select male in gender radio", "male"),
    ("gender radio madhe male nivda", "male"),
    ("consent radio madhe yes nivda", "yes"),
    ("select yes in consent radio", "yes"),
])
def test_radio_round11_exact(text, option):
    ss = steps(text)
    assert ss[-1].expect.lower() == f"form:radio={option}"
    assert typed(text) == []


def test_upload_round11_identity():
    ss = steps("upload marksheet.pdf to education documents")
    assert ss[-1].expect == "form:upload=marksheet.pdf"
    assert ss[-1].target == "education documents"
    ss = steps("signature madhe signature.png taka")
    assert ss[-1].expect == "form:upload=signature.png"
    assert ss[-1].target == "signature"


# -- inventory queries read back -------------------------------------

@pytest.mark.parametrize("text", [
    "which fields are enabled",
    "form madhe konte fields disabled ahet",
    "how many checkboxes are there in the form",
    "form madhe kiti checkbox ahet",
    "which fields are filled",
    "konte fields bharlele ahet",
    "which file is uploaded",
    "konti file upload keli ahe",
    "what files are attached to the form",
    "marital status madhe konta option nivadla ahe",
    "which option is selected in marital status dropdown",
])
def test_form_queries_round11_read_back(text):
    ss = steps(text)
    assert any(s.action == "read" for s in ss)
    assert typed(text) == []
    assert not any(s.action == "click" for s in ss)


# -- readiness bounds --------------------------------------------------

@pytest.mark.parametrize("label,value", [
    ("Attendance", "105"), ("Attendance", "-1"),
    ("Discount percent", "101"), ("Tax rate", "101"),
    ("Tax rate", "-1"), ("Experience years", "-1"),
    ("Children", "-1"), ("Dependents", "-1"),
    ("Height cm", "0"), ("Height cm", "-170"),
    ("Weight kg", "0"), ("Weight kg", "-60"),
    ("BMI", "0"), ("BMI", "-22"),
    ("Amount", "-100"), ("Price", "-100"),
    ("Total", "-100"), ("Graduation year", "1800"),
    ("Graduation year", "3000"),
    ("Date of birth", "2099-01-01"),
    ("Start date", "2026-02-30"),
])
def test_readiness_bounds_round11_not_ready(label, value):
    elements = [el("e1", "textbox", label, value,
                   attrs={"required": "true"})]
    assert submit_readiness(obs(elements)) == "not_ready"


@pytest.mark.parametrize("label,value", [
    ("Attendance", "100"), ("Attendance", "0"),
    ("Discount percent", "100"), ("Tax rate", "28"),
    ("Experience years", "5"), ("Children", "2"),
    ("Height cm", "170"), ("Weight kg", "60"),
    ("BMI", "22"), ("Amount", "100"),
    ("Graduation year", "2027"),
    ("Date of birth", "2009-01-01"),
    ("Start date", "2026-02-28"),
])
def test_readiness_bounds_round11_ready(label, value):
    elements = [el("e1", "textbox", label, value,
                   attrs={"required": "true"})]
    assert submit_readiness(obs(elements)) == "ready"


def test_readiness_leaving_before_joining_round11():
    elements = [
        el("e1", "textbox", "Joining date", "2020-01-01",
           attrs={"required": "true"}),
        el("e2", "textbox", "Leaving date", "2019-01-01",
           attrs={"required": "true"})]
    assert submit_readiness(obs(elements)) == "not_ready"
    elements[1] = el("e2", "textbox", "Leaving date",
                     "2021-01-01",
                     attrs={"required": "true"})
    assert submit_readiness(obs(elements)) == "ready"


# -- validation wording ------------------------------------------------

@pytest.mark.parametrize("text", [
    "File type is not supported",
    "Please upload a PDF",
    "Please sign here",
    "Please complete verification",
    "Minimum age is 18",
    "Only numbers are allowed",
    "Only alphabets are allowed",
    "Special characters are not allowed",
    "Spaces are not allowed",
    "कृपया वैध ईमेल टाका",
    "वय 18 पेक्षा जास्त असावे",
    "कृपया स्वाक्षरी करा",
    "ye field zaroori hai",
    "sahi email dalo",
    "file bahut badi hai",
])
def test_validation_wording_round11(text):
    assert validation_errors(obs([], text=text)), text


@pytest.mark.parametrize("text", [
    "Optional",
    "You may upload PDF up to 5MB",
    "Password is strong",
    "All fields look good",
    "18 or older only",
])
def test_healthy_hints_round11_not_errors(text):
    assert validation_errors(obs([], text=text)) == []


# -- receipts / opposite veto ------------------------------------------

@pytest.mark.parametrize("text", [
    "Submission complete",
    "Enrollment successful",
    "application mil gaya",
])
def test_receipts_round11_prove(text):
    ok, _ = verify_form_expect(
        "form:submitted", "", obs([], text=text))
    assert ok is True


@pytest.mark.parametrize("text", [
    "form save ho gaya",
    "फॉर्म जतन झाला",
])
def test_draft_receipts_round11_prove(text):
    ok, _ = verify_form_expect(
        "form:draft=saved", "", obs([], text=text))
    assert ok is True


@pytest.mark.parametrize("text", [
    "Submission incomplete",
    "Form was not saved",
    "Draft not saved",
    "Changes could not be saved",
    "फॉर्म जतन झाला नाही",
    "form save nahi hua",
    "Registration incomplete",
])
def test_receipt_opposite_veto_round11(text):
    for expect in ("form:submitted", "form:draft=saved"):
        ok, _ = verify_form_expect(
            expect, "", obs([], text=text))
        assert ok is False, (text, expect)


# -- gate: title twins, format, secret uploads -------------------------

def test_gate_title_twin_round11():
    twins = [
        el("e1", "textbox", "Name",
           attrs={"title": "First name"}),
        el("e2", "textbox", "Name",
           attrs={"title": "Last name"})]
    allow, _why, _st = gate(
        "form:field:first name=Aarav", twins)
    assert allow is True
    allow, _why, _st = gate(
        "form:field:middle name=Aarav", twins)
    assert allow is False


def test_verify_title_twin_round11():
    ok, _ = verify_form_expect(
        "form:field:first name=Aarav", "",
        obs([el("e1", "textbox", "Name", "Aarav",
                attrs={"title": "First name"}),
             el("e2", "textbox", "Name", "Shah",
                attrs={"title": "Last name"})]))
    assert ok is True


def test_gate_checkbox_title_twin_round11():
    twins = [
        el("e1", "checkbox", "Subscribe",
           attrs={"type": "checkbox", "title": "Newsletter"}),
        el("e2", "checkbox", "Subscribe",
           attrs={"type": "checkbox", "title": "Offers"})]
    allow, _why, _st = gate(
        "form:checkbox:newsletter=on", twins)
    assert allow is True
    twins = [
        el("e1", "checkbox", "Subscribe",
           attrs={"type": "checkbox",
                  "title": "Newsletter alerts"}),
        el("e2", "checkbox", "Subscribe",
           attrs={"type": "checkbox",
                  "title": "Offers alerts"})]
    allow, _why, _st = gate(
        "form:checkbox:exam alerts=on", twins)
    assert allow is False


def test_verify_checkbox_title_twin_round11():
    ok, _ = verify_form_expect(
        "form:checkbox:newsletter=on", "",
        obs([el("e1", "checkbox", "Subscribe", "",
                attrs={"type": "checkbox",
                       "title": "Newsletter",
                       "checked": "true"}),
             el("e2", "checkbox", "Subscribe", "",
                attrs={"type": "checkbox",
                       "title": "Offers"})]))
    assert ok is True


def test_gate_dropdown_title_twin_round11():
    elements = [
        el("e1", "combobox", "Select",
           attrs={"options": "Mumbai", "title": "City"}),
        el("e2", "combobox", "Select",
           attrs={"options": "Maharashtra",
                  "title": "State"})]
    allow, _why, _st = gate(
        "form:option=Mumbai", elements, target="city")
    assert allow is True
    allow, _why, _st = gate(
        "form:option=Maharashtra", elements, target="city")
    assert allow is False


def test_gate_upload_title_twin_round11():
    inputs = [
        el("e1", "input", "Upload",
           attrs={"type": "file", "accept": ".pdf",
                  "title": "Resume"}),
        el("e2", "input", "Upload",
           attrs={"type": "file", "accept": ".jpg",
                  "title": "Profile photo"})]
    allow, _why, _st = gate(
        "form:upload=photo.jpg", inputs,
        target="profile photo", text="photo.jpg")
    assert allow is True


@pytest.mark.parametrize("expect,elements", [
    ("form:field:attendance=105",
     [el("e1", "textbox", "Attendance")]),
    ("form:field:tax rate=101",
     [el("e1", "textbox", "Tax rate")]),
    ("form:field:amount=-100",
     [el("e1", "textbox", "Amount")]),
    ("form:field:graduation year=3000",
     [el("e1", "textbox", "Graduation year")]),
    ("form:field:experience years=-1",
     [el("e1", "textbox", "Experience years")]),
    ("form:field:children=-1",
     [el("e1", "textbox", "Children")]),
])
def test_gate_format_round11_blocked(expect, elements):
    allow, _why, _st = gate(expect, elements)
    assert allow is False


@pytest.mark.parametrize("expect,elements", [
    ("form:field:attendance=100",
     [el("e1", "textbox", "Attendance")]),
    ("form:field:tax rate=28",
     [el("e1", "textbox", "Tax rate")]),
    ("form:field:amount=100",
     [el("e1", "textbox", "Amount")]),
    ("form:field:graduation year=2027",
     [el("e1", "textbox", "Graduation year")]),
])
def test_gate_format_round11_allowed(expect, elements):
    allow, _why, _st = gate(expect, elements)
    assert allow is True


@pytest.mark.parametrize("name", [
    "service-account.json", "vault.kdbx", "ssh-key.txt",
    "otp.txt", "pin.txt", "cvv.txt",
])
def test_gate_secret_shaped_upload_round11(name):
    allow, _why, _st = gate(
        f"form:upload={name}",
        [el("e1", "input", "Documents",
            attrs={"type": "file"})],
        target="documents", text=name)
    assert allow is False


# -- dialogs human lane --------------------------------------------------

@pytest.mark.parametrize("title,texts,buttons,goal", [
    ("Confirm", ["Accept marketing cookies?"],
     ["Accept", "Cancel"], "fill city with Pune"),
    ("Confirm", ["Accept tracking cookies?"],
     ["Accept", "Cancel"], "fill city with Pune"),
    ("Confirm", ["Share diagnostics?"],
     ["Share", "Cancel"], "submit the form"),
    ("Confirm", ["Share usage data?"],
     ["Share", "Cancel"], "fill city with Pune"),
    ("Permission", ["Allow precise location?"],
     ["Allow", "Block"], "fill city with Pune"),
    ("Permission", ["Allow background location?"],
     ["Allow", "Block"], "submit the form"),
])
def test_dialog_human_round11(title, texts, buttons, goal):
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
    "Submission complete",
    "Enrollment successful",
    "application mil gaya",
])
def test_executor_fill_silent_extra_round11_not_claimed(after):
    site = Site([el("e1", "textbox", "City", "")], after)
    result = run(site, RoutineStep(
        "type", "city", text="Pune",
        expect="form:field:city=Pune"))
    assert not result.ok, result.detail
    assert site.actions == [("type", "City", "Pune")]


def test_executor_clean_fill_round11_still_passes():
    site = Site([el("e1", "textbox", "City", "")],
                "Enrollment form")
    result = run(site, RoutineStep(
        "type", "city", text="Pune",
        expect="form:field:city=Pune"))
    assert result.ok, result.detail
