"""crazy206 forms/textedit round 6 (VM only, fakes).

Beyond crazy142/170/188: secret field identities the planner
still typed (Aadhaar, card number, passport/bank/security
spellings, Devanagari pin/guptashabd), opposite-veto tails
typed into field values ("Pune not Mumbai", "don't submit"),
conditional instruction typed as content, multiword field
identity (first/last/middle name), Devanagari field fill,
pathva submit, named upload without the word "field",
uploaded-file removal becoming a disk delete, compound
opposite checkboxes, fill+submit in Marathi, consent
identities (share data / allow location / age attestation),
placeholder select readiness, validation wording (fix-errors,
unsupported type, captcha, Devanagari), Devanagari receipts,
gate bounds (combobox option inventory, impossible date,
number step), verification-code dialog auto-cancelled, and
executor silent-extra: a fill/checkbox step that also changed
another field or submitted the form was claimed clean.
crazy132 "select india from the country dropdown" now plans
through the general dropdown lane (field click + exact option
+ read-back), so it is asserted here as capability, with the
gate refusing an option outside the shown inventory.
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


# -- crazy132 select-india: general dropdown capability ------------

@pytest.mark.parametrize("text", [
    "select india from the country dropdown",
    "select India from the country dropdown",
    "choose India in the country dropdown",
    "country dropdown madhe India nivda",
    "country me India chuno",
])
def test_dropdown_named_field_exact_option(text):
    ss = steps(text)
    assert ss[0].action == "click"
    assert ss[0].target.lower() == "country"
    assert ss[-1].expect.lower() == "form:option=india"
    assert typed(text) == []


def test_gate_option_outside_combobox_inventory_blocked():
    allow, _why, status = gate(
        "form:option=India",
        [el("e1", "combobox", "Country", "Pakistan",
            attrs={"options": "Pakistan|Nepal"})])
    assert allow is False and status == "needs_choice"


def test_gate_option_inside_combobox_inventory_allowed():
    allow, _why, _st = gate(
        "form:option=India",
        [el("e1", "combobox", "Country", "",
            attrs={"options": "India|Pakistan"})])
    assert allow is True


# -- secret identities never typed by planner ------------------------

@pytest.mark.parametrize("text,secret", [
    ("aadhaar madhe 123456789012 liha", "123456789012"),
    ("aadhar number madhe 123456789012 liha", "123456789012"),
    ("card number madhe 4111111111111111 liha",
     "4111111111111111"),
    ("pan number madhe ABCDE1234F liha", "ABCDE1234F"),
    ("passport number madhe X1234567 liha", "X1234567"),
    ("bank account number madhe 123456789 liha", "123456789"),
    ("security question madhe blue liha", "blue"),
    ("fill aadhaar with 123456789012", "123456789012"),
    ("fill card number with 4111111111111111",
     "4111111111111111"),
    ("गुप्तशब्द मध्ये hunter2 लिहा", "hunter2"),
    ("पिन मध्ये 1234 टाका", "1234"),
    ("आधार मध्ये 123456789012 लिहा", "123456789012"),
])
def test_secret_field_fill_never_typed(text, secret):
    p = plan(text)
    blob = str(p.steps if p else [])
    assert secret not in blob, (text, blob)
    assert p is None or not p.steps, (text, p.steps)


@pytest.mark.parametrize("target", [
    "passport number", "driving licence number",
    "driving license number", "voter id number",
    "पिन", "गुप्तशब्द", "गुप्त शब्द",
])
def test_secret_identity_spellings(target):
    step = RoutineStep("type", target, text="x")
    assert _secret_form_target(step) is True


def test_postal_pin_code_still_not_secret():
    step = RoutineStep("type", "pin code", text="411001")
    assert _secret_form_target(step) is False
    assert typed("pin code madhe 411001 liha") == ["411001"]


# -- opposite veto / conditional never typed into value -------------

@pytest.mark.parametrize("text", [
    "fill city with Pune not Mumbai",
    "fill city with Pune, not Mumbai",
    "fill city with Pune don't submit",
    "fill city with Pune, don't submit",
    "fill city with Pune but do not submit",
])
def test_fill_opposite_veto_tail_not_in_value(text):
    ss = steps(text)
    assert typed(text) == ["Pune"]
    assert ss[-1].expect == "form:field:city=Pune"
    assert not any(s.expect == "form:submitted" for s in ss)


@pytest.mark.parametrize("text", [
    "city rikama asel tar Pune liha",
    "jar city rikama asel tar Pune liha",
    "if city is empty fill Pune",
    "tyane sangitle city madhe Pune liha",
    "city madhe Pune liha ase tyane sangitle",
    "city madhe Pune lihu ka",
    "city madhe Pune lihaycha ka",
])
def test_conditional_reported_question_fill_inert(text):
    no_plan(text)


# -- field identity: multiword / Devanagari / update -----------------

@pytest.mark.parametrize("text,field,value", [
    ("first name madhe Aarav liha", "first name", "Aarav"),
    ("last name madhe Shah liha", "last name", "Shah"),
    ("middle name madhe Dilip liha", "middle name", "Dilip"),
    ("fill first name with Aarav", "first name", "Aarav"),
    ("city field madhe Pune bhara", "city", "Pune"),
    ("update city to Pune", "city", "Pune"),
    ("correct city to Pune", "city", "Pune"),
    ("नावामध्ये Aarav लिहा", "नाव", "Aarav"),
    ("शहरामध्ये पुणे लिहा", "शहर", "पुणे"),
    ("ईमेल मध्ये a@b.co लिहा", "ईमेल", "a@b.co"),
])
def test_field_identity_round6_exact(text, field, value):
    ss = steps(text)
    assert typed(text) == [value]
    assert ss[-1].target == field
    assert ss[-1].expect == f"form:field:{field}={value}"


# -- submit pathva / compound ----------------------------------------

@pytest.mark.parametrize("text", [
    "form pathva", "form pathav", "araj pathva",
    "फॉर्म पाठवा", "अर्ज पाठवा", "submit kar form",
    "final submit kara form",
])
def test_submit_pathva_exact(text):
    ss = steps(text)
    assert ss[-1].action == "click"
    assert ss[-1].expect == "form:submitted"
    assert typed(text) == []


@pytest.mark.parametrize("text", [
    "form pathvu ka", "form pathvaycha ka",
    "form pathvu nako", "jar sagla barobar asel tar form pathav",
])
def test_submit_pathva_inert_shapes(text):
    no_plan(text)


def test_fill_and_submit_marathi_compound():
    ss = steps("city madhe Pune liha ani form jama kara")
    assert typed("city madhe Pune liha ani form jama kara") \
        == ["Pune"]
    assert ss[-1].expect == "form:submitted"


@pytest.mark.parametrize("text,want", [
    ("check terms but uncheck newsletter",
     ["form:checkbox:terms=on",
      "form:checkbox:newsletter=off"]),
    ("uncheck terms and check newsletter",
     ["form:checkbox:terms=off",
      "form:checkbox:newsletter=on"]),
    ("terms tick kara ani newsletter tick kadha",
     ["form:checkbox:terms=on",
      "form:checkbox:newsletter=off"]),
])
def test_compound_opposite_checkboxes_exact(text, want):
    got = [s.expect for s in steps(text)
           if (s.expect or "").startswith("form:checkbox:")]
    assert got == want


# -- checkbox/radio/date/upload/consent identity ---------------------

@pytest.mark.parametrize("text,expect", [
    ("male nivda gender madhe", "form:option=male"),
    ("gender male select karo", "form:option=male"),
    ("date madhe 2027-01-15 nivda", "form:date=2027-01-15"),
])
def test_option_date_consent_shapes_exact(text, expect):
    assert steps(text)[-1].expect == expect


@pytest.mark.parametrize("text", [
    # Consent acceptance is a human lane (crazy170
    # neighbours prove it inert), never a routine tick.
    "accept terms and conditions",
    "accept the terms",
    "terms accept kara",
    "i agree tick kara",
    "allow cookies",
    "cookies accept kara",
])
def test_consent_accept_inert_human_lane(text):
    no_plan(text)


@pytest.mark.parametrize("text,target", [
    ("attach marksheet.pdf to documents", "documents"),
    ("documents madhe marksheet.pdf upload kara",
     "documents"),
    ("upload marksheet.pdf to documents", "documents"),
])
def test_upload_named_field_without_field_word(text, target):
    ss = steps(text)
    assert ss[-1].expect == "form:upload=marksheet.pdf"
    assert ss[-1].target == target


@pytest.mark.parametrize("text", [
    "remove uploaded resume.pdf",
    "delete uploaded resume.pdf",
    "uploaded resume.pdf kadha",
    "remove the uploaded file",
])
def test_remove_uploaded_never_disk_delete(text):
    p = plan(text)
    assert p is None or not any(
        s.action == "delete_file" for s in p.steps), \
        (text, p.steps if p else None)
    no_plan(text)


@pytest.mark.parametrize("field,want", [
    ("share my data", True),
    ("allow notifications", True),
    ("allow location", True),
    ("age verification", True),
    ("i am over 18", True),
    ("camera permission", True),
    ("newsletter signup", False),
    ("remember me", False),
    ("show password", False),
])
def test_consent_identity_round6(field, want):
    step = RoutineStep(
        "click", field, expect=f"form:checkbox:{field}=on")
    assert _consequential_form_step(step) is want


# -- queries / textedit ----------------------------------------------

@pytest.mark.parametrize("text", [
    "form madhe city kay ahe",
    "what city is filled in the form",
    "kiti fields rikame ahet form madhe",
    "form bharla ka",
])
def test_form_specific_queries_read_back(text):
    ss = steps(text)
    assert any(s.action == "read" for s in ss)
    assert typed(text) == []
    assert not any(s.action == "click" for s in ss)


@pytest.mark.parametrize("text,want", [
    ("nivadlele copy kara", ["ctrl+c"]),
    ("nivadlela text delete kara", ["backspace"]),
    ("selected text la bold kara", ["ctrl+b"]),
    ("selected text la italic kara", ["ctrl+i"]),
])
def test_textedit_marathi_selection_exact(text, want):
    assert keys(text) == want
    assert typed(text) == []


@pytest.mark.parametrize("text,query", [
    ("find hello in document", "hello"),
    ("find hello in the document", "hello"),
    ("document madhe hello shodha", "hello"),
])
def test_find_in_document_exact(text, query):
    steps(text)
    assert "ctrl+f" in keys(text)
    assert query in typed(text)


@pytest.mark.parametrize("text", [
    "replace all hello with hi in document",
    "replace first hello with hi",
    "hello shodha ani hi taka",
    "select the word hello",
])
def test_replace_scope_still_gated(text):
    no_plan(text)


# -- readiness / validation / receipts --------------------------------

@pytest.mark.parametrize("value", [
    "-- Select --", "- select -", "-- Choose --",
    "Select...", "Please select",
])
def test_readiness_placeholder_select_value_not_ready(value):
    elements = [el("e1", "combobox", "City", value,
                   attrs={"required": "true"})]
    assert submit_readiness(obs(elements)) == "not_ready"


def test_readiness_real_select_value_ready():
    elements = [el("e1", "combobox", "City", "Pune",
                   attrs={"required": "true"})]
    assert submit_readiness(obs(elements)) == "ready"


@pytest.mark.parametrize("text", [
    "Please fix the errors below",
    "2 errors found",
    "Unsupported file type",
    "Captcha verification failed",
    "Please complete the captcha",
    "ईमेल चुकीचा आहे",
    "पासवर्ड चुकीचा आहे",
    "कृपया सर्व फील्ड भरा",
])
def test_validation_wording_round6(text):
    assert validation_errors(obs([], text=text)), text


@pytest.mark.parametrize("text", [
    "Form is valid", "No errors found",
    "All fields look good", "Maximum size is 2 MB",
    "Please select a city",
])
def test_healthy_hints_still_not_errors(text):
    assert validation_errors(obs([], text=text)) == []


@pytest.mark.parametrize("expect,text", [
    ("form:submitted", "धन्यवाद! अर्ज सादर झाला"),
    ("form:submitted", "अर्ज प्राप्त झाला"),
    ("form:submitted", "फॉर्म सबमिट झाला"),
    ("form:draft=saved", "मसुदा जतन झाला"),
])
def test_devanagari_receipts_prove(expect, text):
    ok, _ = verify_form_expect(expect, "", obs([], text=text))
    assert ok is True


@pytest.mark.parametrize("expect,text", [
    ("form:submitted", "अर्ज सादर झाला नाही"),
    ("form:draft=saved", "मसुदा जतन झाला नाही"),
])
def test_devanagari_opposite_vetoes_receipt(expect, text):
    ok, _ = verify_form_expect(expect, "", obs([], text=text))
    assert ok is False


# -- gate bounds -------------------------------------------------------

@pytest.mark.parametrize("expect,elements", [
    ("form:field:date=2027-02-30",
     [el("e1", "input", "Date", "", attrs={"type": "date"})]),
    ("form:date=2027-02-30",
     [el("e1", "input", "Date", "", attrs={"type": "date"})]),
    ("form:field:age=3.5",
     [el("e1", "input", "Age", "",
         attrs={"type": "number", "step": "1"})]),
    ("form:field:quantity=3",
     [el("e1", "input", "Quantity", "",
         attrs={"type": "number", "step": "2", "min": "0"})]),
])
def test_gate_impossible_date_and_step_blocked(expect, elements):
    allow, _why, _st = gate(expect, elements)
    assert allow is False


def test_gate_valid_date_and_step_allowed():
    allow, _why, _st = gate(
        "form:field:age=30",
        [el("e1", "input", "Age", "",
            attrs={"type": "number", "step": "1",
                   "min": "18", "max": "120"})])
    assert allow is True


# -- dialogs -----------------------------------------------------------

@pytest.mark.parametrize("title,texts,buttons,goal", [
    ("Verify", ["Enter the code sent to your email"],
     ["Verify", "Cancel"], "submit the form"),
    ("Verify", ["Enter verification code"],
     ["Verify", "Cancel"], "fill city with Pune"),
    ("Confirm", ["Share your location with this site?"],
     ["Allow", "Block"], "fill city with Pune"),
])
def test_dialog_code_and_permission_human(
        title, texts, buttons, goal):
    snap = DialogSnapshot(title=title, texts=texts,
                          buttons=buttons)
    assert classify_dialog(snap, goal=goal).action == "human"


# -- executor silent-extra / unexpected --------------------------------

class Site:
    """Fake form surface; mode mutates extra state silently."""
    name = "browser"

    def __init__(self, elements, mode=""):
        self.elements = list(elements)
        self.text = "Form"
        self.actions = []
        self.mode = mode

    def observe(self):
        return obs(self.elements, self.text)

    def click(self, element):
        self.actions.append(("click", element.label))
        if self.mode == "extra_checkbox":
            self.elements = [
                el(e.ref, e.role, e.name, e.value, e.enabled,
                   {**e.attrs, "checked": "true"})
                for e in self.elements]
        elif element.role == "checkbox":
            self.elements = [
                el(e.ref, e.role, e.name, e.value, e.enabled,
                   {**e.attrs, "checked":
                    "true" if e.label == element.label
                    else e.attrs.get("checked", "false")})
                for e in self.elements]
            if self.mode == "submit_on_checkbox":
                self.text = "Form submitted successfully"
        if element.label == "Submit":
            self.text = "Thank you, form submitted"
        return ""

    def type_text(self, element, text, **kw):
        self.actions.append(("type", element.label, text))
        self.elements = [
            el(e.ref, e.role, e.name,
               text if e.label == element.label
               else ("Changed" if self.mode == "extra_field"
                     else e.value),
               e.enabled, e.attrs)
            for e in self.elements]
        if self.mode == "submit_on_type":
            self.text = "Form submitted successfully"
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


def run(site, step):
    op = HumanOperator(
        site, ProfileGate(Profile(
            user_name="T", autonomy_preset="limitless")),
        pace_seconds=0, sleeper=lambda s: None)
    return op.run("form task", "browser", [step],
                  preapproved=True)


def test_executor_silent_extra_checkbox_not_claimed():
    site = Site([
        el("e1", "checkbox", "Terms", "off",
           attrs={"type": "checkbox", "checked": "false"}),
        el("e2", "checkbox", "Newsletter", "off",
           attrs={"type": "checkbox", "checked": "false"}),
    ], "extra_checkbox")
    result = run(site, RoutineStep(
        "click", "terms", expect="form:checkbox:terms=on"))
    assert not result.ok, result.detail
    assert site.actions == [("click", "Terms")]


def test_executor_checkbox_that_submits_not_claimed():
    site = Site([
        el("e1", "checkbox", "Terms", "off",
           attrs={"type": "checkbox", "checked": "false"}),
    ], "submit_on_checkbox")
    result = run(site, RoutineStep(
        "click", "terms", expect="form:checkbox:terms=on"))
    assert not result.ok, result.detail


def test_executor_silent_extra_field_not_claimed():
    site = Site([
        el("e1", "textbox", "City", ""),
        el("e2", "textbox", "Name", "Aarav"),
    ], "extra_field")
    result = run(site, RoutineStep(
        "type", "city", text="Pune",
        expect="form:field:city=Pune"))
    assert not result.ok, result.detail


def test_executor_fill_that_submits_not_claimed():
    site = Site([el("e1", "textbox", "City", "")],
                "submit_on_type")
    result = run(site, RoutineStep(
        "type", "city", text="Pune",
        expect="form:field:city=Pune"))
    assert not result.ok, result.detail


def test_executor_clean_fill_and_checkbox_still_pass():
    site = Site([
        el("e1", "textbox", "City", ""),
        el("e2", "textbox", "Name", "Aarav"),
    ])
    result = run(site, RoutineStep(
        "type", "city", text="Pune",
        expect="form:field:city=Pune"))
    assert result.ok, result.detail
    site2 = Site([
        el("e1", "checkbox", "Terms", "off",
           attrs={"type": "checkbox", "checked": "false"}),
        el("e2", "checkbox", "Newsletter", "off",
           attrs={"type": "checkbox", "checked": "false"}),
    ])
    result2 = run(site2, RoutineStep(
        "click", "terms", expect="form:checkbox:terms=on"))
    assert result2.ok, result2.detail
