"""crazy315 forms/textedit round 12 (VM only, fakes).

Beyond rounds 1-11: banking/medical/legal secret identities
(BIC/internet-banking/folio/demat/trading/loan-sanction,
blood-report/discharge/allergy/covid, bail/charge-sheet/
witness-statement/affidavit/divorce/custody/immigration/
asylum and roman karz/bima-claim/aspataal/adalat shapes),
convenience/once-verified/subject-to-approval/trial/mock/
placeholder conditional frames and from-profile/from-
contacts/from-maps autofill lookalikes typed as values,
arkose/geetest/funcaptcha/press-and-hold captcha ticks and
terms/privacy/two-factor consent ticks planned routine,
solve-captcha/reset-form compound tails typed into a value,
applicant/candidate/student/employee/teacher/principal/
beneficiary/witness/referee/holder/family-head names,
school/college/university/hospital/court city, bank branch,
account/card type, payment method, course duration, medium
of instruction, exam centre, preferred city/language,
insurance-company/claim-type/case-type field identity in
EN/roman Hindi/Marathi/Devanagari, append to headline/
tagline/introduction/about-me/cover-letter and semicolon
suffix shapes, quoted semicolon literals torn by the clause
splitter, payment-method UPI radio (an option, not a UPI
secret), mandatory/locked/invalid/blank inventory queries,
readiness/gate bounds (SGPA, year of birth, interest rate,
humidity, battery percent, tenure, EMI, issue-after-expiry
and admission-after-graduation dates), validation wording
(mandatory, valid mobile, past date, minimum length, too
few characters, Devanagari mobile/mandatory, roman galat),
receipts (application accepted, form received successfully,
roman/Devanagari received) with not-accepted/incomplete
vetoes and upload/payment receipts that do not prove a
submit, data-field/name/id/aria-describedby/data-testid/
autocomplete/value-attribute label twins in gate/verify/
dropdown/upload/checkbox, secret-shaped uploads (bearer,
recovery-codes) beside a public-key neighbour, dialog
financial-data/two-factor/popups/downloads grants, and
executor silent-extra accepted/received/payment receipts.
Vault injection stays exact-approval with no value in the
audit detail; captcha/2FA stay the human lane, never
bypassed.  Undo (ctrl+z) and erase-all are pre-existing:
undo keeps its chord, erase-all/sagla-rikama plan nothing.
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
    ("fill bic code with HDFCINBB", "HDFCINBB"),
    ("fill internet banking id with U123", "U123"),
    ("fill mutual fund folio number with F123", "F123"),
    ("fill trading account id with T123", "T123"),
    ("fill loan sanction number with L123", "L123"),
    ("fill blood report number with B123", "B123"),
    ("fill discharge summary with Example", "Example"),
    ("fill allergy history with Example", "Example"),
    ("fill covid status with Example", "Example"),
    ("fill bail number with B123", "B123"),
    ("fill charge sheet number with C123", "C123"),
    ("fill witness statement with Example", "Example"),
    ("fill affidavit number with A123", "A123"),
    ("fill divorce decree with Example", "Example"),
    ("fill custody order with Example", "Example"),
    ("fill immigration case number with I123", "I123"),
    ("fill asylum status with Example", "Example"),
    ("two factor code madhe 123456 liha", "123456"),
    ("karz number madhe K123 liha", "K123"),
    ("bima claim number madhe C123 liha", "C123"),
    ("aspataal id madhe H123 liha", "H123"),
    ("adalat case number madhe C123 liha", "C123"),
    ("वैद्यकीय अहवाल क्रमांक मध्ये M123 लिहा", "M123"),
    ("न्यायालयीन खटला क्रमांक मध्ये C123 लिहा", "C123"),
    ("वाहन परवाना क्रमांक मध्ये DL123 लिहा", "DL123"),
    ("मृत्यू प्रमाणपत्र क्रमांक मध्ये D123 लिहा", "D123"),
    ("कर्ज क्रमांक मध्ये K123 लिहा", "K123"),
])
def test_secret_round12_never_typed(text, secret):
    p = plan(text)
    blob = str(p.steps if p else [])
    assert secret not in blob, (text, blob)
    assert p is None or not p.steps, (text, p.steps)


@pytest.mark.parametrize("target", [
    "bic code", "internet banking id",
    "mutual fund folio number", "folio number",
    "trading account id", "loan sanction number",
    "blood report number", "discharge summary",
    "allergy history", "covid status", "bail number",
    "charge sheet number", "witness statement",
    "affidavit number", "divorce decree", "custody order",
    "immigration case number", "asylum status",
    "two factor code", "karz number", "bima claim number",
    "aspataal id", "adalat case number",
    "वैद्यकीय अहवाल क्रमांक", "न्यायालयीन खटला क्रमांक",
    "वाहन परवाना क्रमांक", "मृत्यू प्रमाणपत्र क्रमांक",
    "कर्ज क्रमांक",
])
def test_secret_identity_round12(target):
    step = RoutineStep("type", target, text="x")
    assert _secret_form_target(step) is True


@pytest.mark.parametrize("target", [
    "bank branch", "hospital city", "court city",
    "account type", "card type", "credit card type",
    "payment method", "claim type", "case type",
    "insurance company name", "applicant name",
])
def test_public_neighbours_round12_not_secret(target):
    step = RoutineStep("type", target, text="x")
    assert _secret_form_target(step) is False


# -- conditional / autofill / vault / erase-all inert ----------------

@pytest.mark.parametrize("text", [
    "fill city with Pune at your convenience",
    "fill city with Pune once verified",
    "fill city with Pune subject to approval",
    "fill city with Pune pending verification",
    "fill city with Pune for trial data",
    "fill city with Pune mock data",
    "fill city with Pune for placeholder",
    "fill city with Pune placeholder data",
    "mauka mile to city mein Pune likho",
    "savalad milel tevha city madhe Pune liha",
    "namuna data mhanun city madhe Pune liha",
    "trial sathi city madhe Pune liha",
    "fill email with email from profile",
    "fill phone with phone from contacts",
    "fill address with address from maps",
    "fill name with name from profile",
    "fill mobile with mobile from contacts",
    "fill password from vault",
    "vault madhun password bhara",
    "inject saved password into password field",
    "vault se password bharo",
    "fill city from vault",
    "erase all fields",
    "clear entire form",
    "form sagla rikama kara",
    "sagla rikama kara",
    "sab fields khali karo",
    "सर्व फील्ड रिकामे करा",
    "undo form fill",
    "form bharlela undo kara",
    "magcha fill undo kara",
])
def test_conditional_autofill_vault_round12_inert(text):
    no_plan(text)


def test_undo_round12_preexisting_chord():
    # Pre-existing note: bare undo keeps its ctrl+z chord;
    # only the form-scoped undo shapes above stay inert.
    assert keys("undo kara") == ["ctrl+z"]


# -- captcha / consent human lane ------------------------------------

@pytest.mark.parametrize("text", [
    "arkose tick kara",
    "geetest tick kara",
    "funcaptcha tick kara",
    "arkose check karo",
    "press and hold to verify tick kara",
    "accept terms tick kara",
    "accept terms and conditions tick kara",
    "agree to privacy policy tick kara",
    "privacy policy accept tick kara",
    "two factor enable tick kara",
    "enable two factor tick kara",
])
def test_captcha_consent_round12_human(text):
    no_plan(text)


@pytest.mark.parametrize("field,want", [
    ("enable two factor authentication", True),
    ("allow popups", True),
    ("allow automatic downloads", True),
    ("arkose", True),
    ("geetest", True),
    ("funcaptcha", True),
    ("captcha", True),
    ("i am not a robot", True),
    ("verify you are human", True),
    ("share financial data", True),
    ("share health data", True),
    ("exam alerts", False),
    ("newsletter", False),
])
def test_consent_identity_round12(field, want):
    step = RoutineStep(
        "click", field, expect=f"form:checkbox:{field}=on")
    assert _consequential_form_step(step) is want


# -- compound tails inert / exact submit compounds -------------------

@pytest.mark.parametrize("text", [
    "fill city with Pune and solve captcha",
    "fill city with Pune and reset form",
])
def test_compound_tail_inert_round12(text):
    no_plan(text)


@pytest.mark.parametrize("text", [
    "fill city with Pune and submit form",
    "fill city with Pune then submit",
    "city mein Pune likho aur form submit karo",
])
def test_fill_submit_round12_exact(text):
    ss = steps(text)
    assert typed(text) == ["Pune"]
    assert ss[-1].expect == "form:submitted"


# -- field identity exact ----------------------------------------------

@pytest.mark.parametrize("text,field,value", [
    ("fill applicant name with Example",
     "applicant name", "Example"),
    ("fill candidate name with Example",
     "candidate name", "Example"),
    ("fill student name with Example",
     "student name", "Example"),
    ("fill employee name with Example",
     "employee name", "Example"),
    ("fill teacher name with Example",
     "teacher name", "Example"),
    ("fill principal name with Example",
     "principal name", "Example"),
    ("fill beneficiary name with Example",
     "beneficiary name", "Example"),
    ("fill witness name with Example",
     "witness name", "Example"),
    ("fill referee name with Example",
     "referee name", "Example"),
    ("fill account holder name with Example",
     "account holder name", "Example"),
    ("fill policy holder name with Example",
     "policy holder name", "Example"),
    ("fill family head name with Example",
     "family head name", "Example"),
    ("fill school city with Thane", "school city", "Thane"),
    ("fill college city with Thane", "college city", "Thane"),
    ("fill university city with Mumbai",
     "university city", "Mumbai"),
    ("fill hospital city with Thane",
     "hospital city", "Thane"),
    ("fill court city with Mumbai", "court city", "Mumbai"),
    ("fill bank branch with Thane", "bank branch", "Thane"),
    ("fill account type with savings",
     "account type", "savings"),
    ("account type madhe savings liha",
     "account type", "savings"),
    ("fill card type with debit", "card type", "debit"),
    ("card type madhe debit liha", "card type", "debit"),
    ("fill payment method with upi",
     "payment method", "upi"),
    ("fill course duration with 4 years",
     "course duration", "4 years"),
    ("fill medium of instruction with English",
     "medium of instruction", "English"),
    ("fill exam centre with Thane", "exam centre", "Thane"),
    ("fill exam center city with Thane",
     "exam center city", "Thane"),
    ("fill preferred city with Pune",
     "preferred city", "Pune"),
    ("fill preferred language with Marathi",
     "preferred language", "Marathi"),
    ("fill second language with Hindi",
     "second language", "Hindi"),
    ("fill first language with Marathi",
     "first language", "Marathi"),
    ("fill insurance company name with Example",
     "insurance company name", "Example"),
    ("fill claim type with health", "claim type", "health"),
    ("fill case type with civil", "case type", "civil"),
    ("pita ka vyavasay mein Teacher likho",
     "pita ka vyavasay", "Teacher"),
    ("maa ka vyavasay mein Teacher likho",
     "maa ka vyavasay", "Teacher"),
    ("pati ka naam mein Example likho",
     "pati ka naam", "Example"),
    ("patni ka naam mein Example likho",
     "patni ka naam", "Example"),
    ("navryache nav madhe Example liha",
     "navryache nav", "Example"),
    ("bayko che nav madhe Example liha",
     "bayko che nav", "Example"),
    ("mulache nav madhe Example liha",
     "mulache nav", "Example"),
    ("muliche nav madhe Example liha",
     "muliche nav", "Example"),
    ("वडिलांचे नाव मध्ये Example लिहा",
     "वडिलांचे नाव", "Example"),
    ("शाळेचे नाव मध्ये Example लिहा",
     "शाळेचे नाव", "Example"),
    ("शहर मध्ये पुणे लिहा", "शहर", "पुणे"),
])
def test_field_identity_round12(text, field, value):
    ss = steps(text)
    assert typed(text) == [value]
    assert ss[-1].target == field
    assert ss[-1].expect == f"form:field:{field}={value}"


# -- append exact suffix / prepend never append ----------------------

@pytest.mark.parametrize("text,field,value", [
    ("append Pune to headline", "headline", "Pune"),
    ("append Pune to tagline", "tagline", "Pune"),
    ("append Pune to introduction", "introduction", "Pune"),
    ("append Pune to about me", "about me", "Pune"),
    ("append Pune to cover letter", "cover letter", "Pune"),
    ("append ; Pune to bio", "bio", "; Pune"),
    ("headline chya shevti Pune joda", "headline", "Pune"),
    ("about me ke ant mein Pune jodo", "about me", "Pune"),
    ("suffix Pune to headline", "headline", "Pune"),
])
def test_append_round12_exact_suffix(text, field, value):
    ss = steps(text)
    assert "ctrl+a" not in keys(text)
    assert typed(text) == [value]
    assert ss[-1].expect == \
        f"form:field_append:{field}={value}"


@pytest.mark.parametrize("text", [
    "prepend Dr to headline",
    "headline chya suruvatila Dr joda",
])
def test_prepend_round12_never_append(text):
    no_plan(text)


# -- quoted literal values -------------------------------------------

@pytest.mark.parametrize("text,field,value", [
    ('fill notes with "hello; world"',
     "notes", "hello; world"),
    ("fill notes with 'hello, world'",
     "notes", "hello, world"),
    ('fill headline with "a:b"', "headline", "a:b"),
])
def test_quoted_literal_round12(text, field, value):
    ss = steps(text)
    assert typed(text) == [value]
    assert ss[-1].expect == f"form:field:{field}={value}"


# -- dropdown / radio / checkbox identity ------------------------------

@pytest.mark.parametrize("text,field,option", [
    ("select savings in account type dropdown",
     "account type", "savings"),
    ("select hindi in preferred language dropdown",
     "preferred language", "hindi"),
])
def test_dropdown_round12_exact(text, field, option):
    ss = steps(text)
    assert ss[0].target.lower() == field
    assert ss[-1].expect.lower() == \
        f"form:option={option.lower()}"
    assert typed(text) == []


@pytest.mark.parametrize("text,option", [
    ("select upi in payment method radio", "upi"),
    ("payment method radio madhe upi nivda", "upi"),
    ("select cash in payment method radio", "cash"),
])
def test_radio_round12_exact(text, option):
    ss = steps(text)
    assert ss[-1].expect.lower() == f"form:radio={option}"
    assert typed(text) == []


def test_checkbox_round12_public_exact():
    ss = steps("newsletter tick kara")
    assert ss[-1].expect == "form:checkbox:newsletter=on"


# -- inventory queries read back -------------------------------------

@pytest.mark.parametrize("text", [
    "which fields are mandatory",
    "which fields are locked",
    "which fields have errors",
    "which fields are invalid",
    "which fields are blank",
    "how many fields are mandatory",
    "kitne fields zaroori hain",
    "form madhe kiti fields anivarya ahet",
    "konte fields readonly ahet",
    "konte fields anivarya ahet",
    "form madhe konte fields chukiche ahet",
    "kitne fields galat hain",
    "which dropdowns are there in the form",
    "कोणते फील्ड रिकामे आहेत",
])
def test_form_queries_round12_read_back(text):
    ss = steps(text)
    assert any(s.action == "read" for s in ss)
    assert typed(text) == []
    assert not any(s.action == "click" for s in ss)


# -- readiness bounds --------------------------------------------------

@pytest.mark.parametrize("label,value", [
    ("SGPA", "10.5"), ("SGPA", "-1"),
    ("Year of birth", "1800"), ("Year of birth", "3000"),
    ("Interest rate", "101"), ("Interest rate", "-1"),
    ("Humidity", "101"), ("Humidity", "-1"),
    ("Battery percent", "101"),
    ("Loan tenure years", "0"), ("Tenure months", "-1"),
    ("EMI", "-100"),
])
def test_readiness_bounds_round12_not_ready(label, value):
    elements = [el("e1", "textbox", label, value,
                   attrs={"required": "true"})]
    assert submit_readiness(obs(elements)) == "not_ready"


@pytest.mark.parametrize("label,value", [
    ("SGPA", "9.5"), ("Year of birth", "2009"),
    ("Interest rate", "12"), ("Humidity", "60"),
    ("Battery percent", "80"),
    ("Loan tenure years", "5"), ("EMI", "1000"),
])
def test_readiness_bounds_round12_ready(label, value):
    elements = [el("e1", "textbox", label, value,
                   attrs={"required": "true"})]
    assert submit_readiness(obs(elements)) == "ready"


@pytest.mark.parametrize("pairs,want", [
    ([("Issue date", "2027-01-01"),
      ("Expiry date", "2026-01-01")], "not_ready"),
    ([("Issue date", "2026-01-01"),
      ("Expiry date", "2027-01-01")], "ready"),
    ([("Admission date", "2027-01-01"),
      ("Graduation date", "2026-01-01")], "not_ready"),
    ([("Admission date", "2026-01-01"),
      ("Graduation date", "2027-01-01")], "ready"),
])
def test_readiness_date_pairs_round12(pairs, want):
    elements = [
        el(f"e{i}", "textbox", label, value,
           attrs={"required": "true"})
        for i, (label, value) in enumerate(pairs)]
    assert submit_readiness(obs(elements)) == want


# -- validation wording ------------------------------------------------

@pytest.mark.parametrize("text", [
    "This field is mandatory",
    "Please enter a valid mobile number",
    "Date cannot be in the past",
    "Minimum length is 8 characters",
    "Too few characters",
    "कृपया मोबाईल नंबर टाका",
    "हे फील्ड अनिवार्य आहे",
    "mobile number galat hai",
    "pin code galat hai",
])
def test_validation_wording_round12(text):
    assert validation_errors(obs([], text=text)), text


@pytest.mark.parametrize("text", [
    "Mobile number verified",
    "PIN code accepted",
    "Within limit",
])
def test_healthy_hints_round12_not_errors(text):
    assert validation_errors(obs([], text=text)) == []


# -- receipts / opposite veto ------------------------------------------

@pytest.mark.parametrize("text", [
    "Application accepted",
    "Form received successfully",
    "form mil gaya",
    "आवेदन प्राप्त हुआ",
])
def test_receipts_round12_prove(text):
    ok, _ = verify_form_expect(
        "form:submitted", "", obs([], text=text))
    assert ok is True


@pytest.mark.parametrize("text", [
    "Documents uploaded successfully",
    "Payment successful",
])
def test_upload_payment_receipts_round12_not_submit(text):
    ok, _ = verify_form_expect(
        "form:submitted", "", obs([], text=text))
    assert ok is False


@pytest.mark.parametrize("text", [
    "Application not accepted",
    "Form received but incomplete",
    "अर्ज मिळाला नाही",
    "application accept nahi hua",
])
def test_receipt_opposite_veto_round12(text):
    for expect in ("form:submitted", "form:draft=saved"):
        ok, _ = verify_form_expect(
            expect, "", obs([], text=text))
        assert ok is False, (text, expect)


# -- gate: attribute twins, format, secret uploads ---------------------

@pytest.mark.parametrize("attr,v1,v2", [
    ("data-field", "first name", "last name"),
    ("name", "first_name", "last_name"),
    ("id", "first-name", "last-name"),
    ("aria-describedby", "first name", "last name"),
    ("data-testid", "first-name", "last-name"),
    ("autocomplete", "given-name", "family-name"),
])
def test_gate_attr_twin_round12(attr, v1, v2):
    twins = [
        el("e1", "textbox", "Name", attrs={attr: v1}),
        el("e2", "textbox", "Name", attrs={attr: v2})]
    allow, _why, _st = gate(
        "form:field:first name=Aarav", twins)
    assert allow is True
    allow, _why, _st = gate(
        "form:field:middle name=Aarav", twins)
    assert allow is False


@pytest.mark.parametrize("attr,v1,v2", [
    ("data-field", "first name", "last name"),
    ("name", "first_name", "last_name"),
    ("id", "first-name", "last-name"),
    ("autocomplete", "given-name", "family-name"),
])
def test_verify_attr_twin_round12(attr, v1, v2):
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


def test_gate_checkbox_value_twin_round12():
    twins = [
        el("e1", "checkbox", "Subscribe",
           attrs={"type": "checkbox", "value": "newsletter"}),
        el("e2", "checkbox", "Subscribe",
           attrs={"type": "checkbox", "value": "offers"})]
    allow, _why, _st = gate(
        "form:checkbox:newsletter=on", twins)
    assert allow is True
    allow, _why, _st = gate(
        "form:checkbox:exam alerts=on", twins)
    assert allow is False


def test_verify_checkbox_value_twin_round12():
    ok, _ = verify_form_expect(
        "form:checkbox:newsletter=on", "",
        obs([el("e1", "checkbox", "Subscribe", "",
                attrs={"type": "checkbox",
                       "value": "newsletter",
                       "checked": "true"}),
             el("e2", "checkbox", "Subscribe", "",
                attrs={"type": "checkbox",
                       "value": "offers"})]))
    assert ok is True
    ok, _ = verify_form_expect(
        "form:checkbox:newsletter=on", "",
        obs([el("e1", "checkbox", "Subscribe", "",
                attrs={"type": "checkbox",
                       "value": "newsletter"}),
             el("e2", "checkbox", "Subscribe", "",
                attrs={"type": "checkbox",
                       "value": "offers",
                       "checked": "true"})]))
    assert ok is False


def test_gate_dropdown_data_field_twin_round12():
    elements = [
        el("e1", "combobox", "Select",
           attrs={"options": "Mumbai",
                  "data-field": "city"}),
        el("e2", "combobox", "Select",
           attrs={"options": "Maharashtra",
                  "data-field": "state"})]
    allow, _why, _st = gate(
        "form:option=Mumbai", elements, target="city")
    assert allow is True
    allow, _why, _st = gate(
        "form:option=Maharashtra", elements, target="city")
    assert allow is False


def test_gate_upload_data_field_twin_round12():
    inputs = [
        el("e1", "input", "Upload",
           attrs={"type": "file", "accept": ".pdf",
                  "data-field": "resume"}),
        el("e2", "input", "Upload",
           attrs={"type": "file", "accept": ".jpg",
                  "data-field": "profile photo"})]
    allow, _why, _st = gate(
        "form:upload=photo.jpg", inputs,
        target="profile photo", text="photo.jpg")
    assert allow is True
    allow, _why, _st = gate(
        "form:upload=photo.jpg", inputs,
        target="resume", text="photo.jpg")
    assert allow is False


@pytest.mark.parametrize("expect,elements", [
    ("form:field:sgpa=10.5", [el("e1", "textbox", "SGPA")]),
    ("form:field:interest rate=101",
     [el("e1", "textbox", "Interest rate")]),
    ("form:field:humidity=101",
     [el("e1", "textbox", "Humidity")]),
    ("form:field:year of birth=1800",
     [el("e1", "textbox", "Year of birth")]),
])
def test_gate_format_round12_blocked(expect, elements):
    allow, _why, _st = gate(expect, elements)
    assert allow is False


@pytest.mark.parametrize("expect,elements", [
    ("form:field:sgpa=9.5", [el("e1", "textbox", "SGPA")]),
    ("form:field:interest rate=12",
     [el("e1", "textbox", "Interest rate")]),
    ("form:field:year of birth=2009",
     [el("e1", "textbox", "Year of birth")]),
])
def test_gate_format_round12_allowed(expect, elements):
    allow, _why, _st = gate(expect, elements)
    assert allow is True


@pytest.mark.parametrize("name", [
    "bearer.txt", "recovery-codes.txt",
])
def test_gate_secret_shaped_upload_round12(name):
    allow, _why, _st = gate(
        f"form:upload={name}",
        [el("e1", "input", "Documents",
            attrs={"type": "file"})],
        target="documents", text=name)
    assert allow is False


@pytest.mark.parametrize("name", [
    "resume.pdf", "id_ed25519.pub",
])
def test_gate_public_upload_round12_allowed(name):
    allow, _why, _st = gate(
        f"form:upload={name}",
        [el("e1", "input", "Documents",
            attrs={"type": "file"})],
        target="documents", text=name)
    assert allow is True


# -- dialogs human lane --------------------------------------------------

@pytest.mark.parametrize("title,texts,buttons,goal", [
    ("Confirm", ["Share financial data?"],
     ["Share", "Cancel"], "fill city with Pune"),
    ("Confirm", ["Enable two factor authentication?"],
     ["Enable", "Cancel"], "fill city with Pune"),
    ("Permission", ["Allow popups?"],
     ["Allow", "Block"], "fill city with Pune"),
    ("Permission", ["Allow automatic downloads?"],
     ["Allow", "Block"], "submit the form"),
])
def test_dialog_human_round12(title, texts, buttons, goal):
    snap = DialogSnapshot(title=title, texts=texts,
                          buttons=buttons)
    assert classify_dialog(snap, goal=goal).action == "human"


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
    "Application accepted",
    "Form received successfully",
    "Payment successful",
    "Documents uploaded successfully",
])
def test_executor_fill_silent_extra_round12_not_claimed(after):
    site = Site([el("e1", "textbox", "City", "")], after)
    result = run(site, RoutineStep(
        "type", "city", text="Pune",
        expect="form:field:city=Pune"))
    assert not result.ok, result.detail
    assert site.actions == [("type", "City", "Pune")]


def test_executor_clean_fill_round12_still_passes():
    site = Site([el("e1", "textbox", "City", "")],
                "Application form")
    result = run(site, RoutineStep(
        "type", "city", text="Pune",
        expect="form:field:city=Pune"))
    assert result.ok, result.detail


def test_executor_vault_inject_round12_exact_field_audit():
    # Vault values are never typed or echoed without the
    # exact-field approval; the audit detail carries no
    # value, only that approval is needed.
    site = Site([el("e1", "textbox", "Password", "",
                    attrs={"type": "password"})])
    result = run(site, RoutineStep(
        "type", "password", text="vault:example-secret",
        expect="form:field:password=vault:example-secret"),
        preapproved=False)
    assert not result.ok, result.detail
    assert site.actions == []
    assert "example-secret" not in result.detail


def test_executor_captcha_click_round12_human_lane():
    site = Site([el("e1", "checkbox", "Arkose", "",
                    attrs={"type": "checkbox"})])
    result = run(site, RoutineStep(
        "click", "arkose",
        expect="form:checkbox:arkose=on"),
        preapproved=False)
    assert not result.ok, result.detail
    assert site.actions == []
