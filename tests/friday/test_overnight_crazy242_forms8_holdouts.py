"""crazy242 forms/textedit round 8 (VM only, fakes).

Beyond rounds 1-7: UAN/GST/blood-group/recovery-phrase/
refresh-token and Devanagari PAN/passport/bank/voter secret
identities, conditional/deferred/example form frames typed
as values, multiword field identity (backup/work email,
father/guardian name, address line 1, start/joining date,
city/state name, postal pin code) leaking as generic typing,
append/overwrite/clear-then-fill semantics, dropdown
without "the", uncheck-kara, attach-kara/in-field upload,
consent identities (contacts/SMS/calls/biometric/save-card/
auto-debit), compound send/pay/accept tails typed into a
value or made into checkboxes, inventory/placeholder/
required queries, readiness (N/A placeholder, confirm-email/
phone mismatch, start-after-end, pin-code shape, percentage
over 100), validation wording (cannot-be-blank, already-in-
use, too-weak, type-not-allowed, OTP-expired, Devanagari
mismatch), page-next beside a submitted receipt, secret-
shaped upload filenames (token/.pem/.key), and executor
silent-extra receipt variants (response recorded /
registration complete / confirmation number) beside a
non-submit step.  General rules unchanged: exact identity,
instruction words are never content, conditional/deferred
is not a now command, consent/secret/captcha are human or
confirm lanes, append never overwrites.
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
    ("fill uan number with 123456789012", "123456789012"),
    ("fill gst number with 27ABCDE1234F1Z5",
     "27ABCDE1234F1Z5"),
    ("fill gstin with 27ABCDE1234F1Z5", "27ABCDE1234F1Z5"),
    ("fill blood group with O positive", "O positive"),
    ("fill recovery phrase with alpha beta gamma",
     "alpha beta gamma"),
    ("fill refresh token with abc123xyz", "abc123xyz"),
    ("uan number madhe 123456789012 liha", "123456789012"),
    ("blood group madhe O positive liha", "O positive"),
    ("पॅन कार्ड मध्ये ABCDE1234F लिहा", "ABCDE1234F"),
    ("पासपोर्ट क्रमांक मध्ये A1234567 लिहा", "A1234567"),
    ("बँक खाते क्रमांक मध्ये 12345678901 लिहा",
     "12345678901"),
    ("मतदार ओळखपत्र मध्ये ABC1234567 लिहा", "ABC1234567"),
])
def test_secret_round8_never_typed(text, secret):
    p = plan(text)
    blob = str(p.steps if p else [])
    assert secret not in blob, (text, blob)
    assert p is None or not p.steps, (text, p.steps)


@pytest.mark.parametrize("target", [
    "uan number", "gst number", "gstin", "blood group",
    "recovery phrase", "refresh token", "employee id",
    "पॅन कार्ड", "पासपोर्ट क्रमांक", "बँक खाते क्रमांक",
    "खाते क्रमांक", "मतदार ओळखपत्र",
])
def test_secret_identity_round8(target):
    step = RoutineStep("type", target, text="x")
    assert _secret_form_target(step) is True


@pytest.mark.parametrize("target", [
    "pin code", "postal code", "gst rate", "blood pressure",
    "employee name", "recovery email", "school name",
])
def test_public_neighbours_still_not_secret(target):
    step = RoutineStep("type", target, text="x")
    assert _secret_form_target(step) is False


# -- conditional / deferred / example frames are inert ---------------

@pytest.mark.parametrize("text", [
    "fill city with Pune if form is open",
    "fill city with Pune only if required",
    "fill city with Pune when form opens",
    "fill city with Pune later",
    "city madhe Pune liha nantar",
    "shayad form submit karo",
    "example madhe city madhe Pune liha",
    "udaharanarth city madhe Pune liha",
    "jar form ughadla tar city madhe Pune liha",
])
def test_conditional_deferred_example_inert(text):
    no_plan(text)


def test_veto_tail_still_fills_now():
    text = "fill city with Pune not Mumbai"
    assert typed(text) == ["Pune"]
    assert steps(text)[-1].expect == "form:field:city=Pune"


# -- multiword field identity exact ----------------------------------

@pytest.mark.parametrize("text,field,value", [
    ("fill backup email with a@b.com",
     "backup email", "a@b.com"),
    ("backup email madhe a@b.com liha",
     "backup email", "a@b.com"),
    ("fill work email with a@b.com", "work email", "a@b.com"),
    ("work email madhe a@b.com liha", "work email", "a@b.com"),
    ("fill personal email with a@b.com",
     "personal email", "a@b.com"),
    ("fill alternate phone with 9876543210",
     "alternate phone", "9876543210"),
    ("fill emergency contact phone with 9876543210",
     "emergency contact phone", "9876543210"),
    ("fill father name with Dilip", "father name", "Dilip"),
    ("father name madhe Dilip liha", "father name", "Dilip"),
    ("fill guardian name with Dilip",
     "guardian name", "Dilip"),
    ("fill city name with Pune", "city name", "Pune"),
    ("fill state name with Maharashtra",
     "state name", "Maharashtra"),
    ("fill address line 1 with Thane",
     "address line 1", "Thane"),
    ("address line 1 madhe Thane liha",
     "address line 1", "Thane"),
    ("fill address line 2 with Thane",
     "address line 2", "Thane"),
    ("fill postal pin code with 400601",
     "postal pin code", "400601"),
    ("fill start date with 2026-01-01",
     "start date", "2026-01-01"),
    ("start date madhe 2026-01-01 liha",
     "start date", "2026-01-01"),
    ("fill joining date with 2026-01-01",
     "joining date", "2026-01-01"),
    ("fill date of birth with 2009-01-01",
     "date of birth", "2009-01-01"),
])
def test_field_identity_round8(text, field, value):
    ss = steps(text)
    assert typed(text) == [value]
    assert ss[-1].target == field
    assert ss[-1].expect == f"form:field:{field}={value}"


# -- clear / overwrite / append semantics ----------------------------

@pytest.mark.parametrize("text", [
    "append Pune to city",
    "append Pune to city field",
    "city madhe Pune joda",
    "city field madhe Pune joda",
])
def test_append_never_overwrites(text):
    ss = steps(text)
    assert typed(text) == ["Pune"]
    assert "ctrl+a" not in keys(text)
    assert ss[-1].expect == "form:field_append:city=Pune"


@pytest.mark.parametrize("text", [
    "overwrite city with Pune",
    "replace city with Pune",
    "replace city value with Pune",
    "change backup email to a@b.com",
])
def test_overwrite_exact(text):
    ss = steps(text)
    assert "ctrl+a" in keys(text)
    assert ss[-1].expect.startswith("form:field:")
    assert ss[-1].expect.endswith(
        "=Pune" if "Pune" in text else "=a@b.com")


@pytest.mark.parametrize("text", [
    "clear city and fill Pune",
    "city clear karun Pune liha",
    "city rikama karun Pune liha",
])
def test_clear_then_fill_in_order(text):
    ss = steps(text)
    expects = [s.expect for s in ss]
    assert typed(text) == ["Pune"]
    assert expects.index("form:field:city=") < \
        expects.index("form:field:city=Pune")


@pytest.mark.parametrize("text,field", [
    ("erase city field", "city"),
    ("clear backup email", "backup email"),
    ("backup email clear kara", "backup email"),
])
def test_clear_round8_exact(text, field):
    ss = steps(text)
    assert ss[-1].expect == f"form:field:{field}="
    assert typed(text) == []


def test_append_verify_suffix_only():
    ok, _ = verify_form_expect(
        "form:field_append:city=Pune", "",
        obs([el("e1", "textbox", "City", "Old Pune")]))
    assert ok is True
    ok, _ = verify_form_expect(
        "form:field_append:city=Pune", "",
        obs([el("e1", "textbox", "City", "Pune City")]))
    assert ok is False
    ok, _ = verify_form_expect(
        "form:field_append:city=Pune", "",
        obs([el("e1", "textbox", "State", "Old Pune"),
             el("e2", "textbox", "City", "Old")]))
    assert ok is False


# -- dropdown / checkbox / upload identity ---------------------------

@pytest.mark.parametrize("text,field,option", [
    ("select pune from city dropdown", "city", "pune"),
    ("select pune from the city dropdown", "city", "pune"),
])
def test_dropdown_without_the_exact(text, field, option):
    ss = steps(text)
    assert ss[0].target.lower() == field
    assert ss[-1].expect.lower() == f"form:option={option}"
    assert typed(text) == []


@pytest.mark.parametrize("text,expect", [
    ("terms uncheck kara", "form:checkbox:terms=off"),
    ("newsletter uncheck kara",
     "form:checkbox:newsletter=off"),
    ("newsletter check kara", "form:checkbox:newsletter=on"),
])
def test_uncheck_kara_exact(text, expect):
    assert steps(text)[-1].expect == expect


@pytest.mark.parametrize("text,target", [
    ("resume.pdf attach kara", "file"),
    ("resume.pdf documents madhe attach kara", "documents"),
    ("upload resume.pdf in documents", "documents"),
    ("upload resume.pdf in documents field", "documents"),
])
def test_attach_upload_identity(text, target):
    ss = steps(text)
    assert ss[-1].expect == "form:upload=resume.pdf"
    assert ss[-1].target == target


# -- consent identity / human lane -----------------------------------

@pytest.mark.parametrize("field,want", [
    ("allow contacts", True),
    ("allow sms", True),
    ("allow calls", True),
    ("biometric", True),
    ("fingerprint", True),
    ("face id", True),
    ("save card", True),
    ("auto debit", True),
    ("recurring payment", True),
    ("newsletter", False),
    ("remember me", False),
])
def test_consent_identity_round8(field, want):
    step = RoutineStep(
        "click", field, expect=f"form:checkbox:{field}=on")
    assert _consequential_form_step(step) is want


@pytest.mark.parametrize("text", [
    "allow contacts tick kara",
    "allow sms tick kara",
    "fingerprint allow kara",
    "face id allow kara",
    "consent madhe yes nivda",
])
def test_consent_accept_human_round8(text):
    no_plan(text)


def test_save_card_tick_plans_but_gates():
    ss = steps("save card tick kara")
    assert ss[-1].expect == "form:checkbox:save card=on"
    assert _consequential_form_step(ss[-1]) is True


# -- compound tails gated in order -----------------------------------

@pytest.mark.parametrize("text", [
    "fill city with Pune and send email",
    "fill city with Pune and send it",
    "fill city with Pune and pay now",
    "fill city with Pune and accept terms",
    "check newsletter and send email",
    "check newsletter and pay now",
    "check newsletter and delete account",
])
def test_compound_consequential_tail_inert(text):
    no_plan(text)


def test_fill_delete_tail_in_order():
    text = "fill city with Pune and delete resume.pdf"
    ss = steps(text)
    assert typed(text) == ["Pune"]
    actions = [s.action for s in ss]
    assert actions.index("type") < actions.index("delete_file")


def test_checkbox_submit_both_gated_in_order():
    ss = steps("newsletter tick kara ani form jama kara")
    expects = [s.expect for s in ss]
    assert expects.index(
        "form:checkbox:newsletter=on") < \
        expects.index("form:submitted")
    submit = [s for s in ss if s.expect == "form:submitted"][0]
    assert _consequential_form_step(submit) is True


# -- inventory / placeholder / required queries read back ------------

@pytest.mark.parametrize("text", [
    "list empty fields",
    "form madhe konte field rikame ahet",
    "city cha placeholder kay ahe",
    "what is the placeholder in city field",
    "how many fields are there in the form",
    "form madhe kiti fields ahet",
    "form ready ahe ka",
    "is the form ready",
    "which field is required",
    "konte field required ahet",
])
def test_form_queries_round8_read_back(text):
    ss = steps(text)
    assert any(s.action == "read" for s in ss)
    assert typed(text) == []
    assert not any(s.action == "click" for s in ss)


# -- readiness ---------------------------------------------------------

@pytest.mark.parametrize("value", ["N/A", "NA", "--", "-"])
def test_readiness_na_placeholder_not_ready(value):
    elements = [el("e1", "combobox", "City", value,
                   attrs={"required": "true",
                          "type": "select-one"})]
    assert submit_readiness(obs(elements)) == "not_ready"


def test_readiness_real_option_beside_na_ready():
    elements = [el("e1", "combobox", "City", "Pune",
                   attrs={"required": "true",
                          "type": "select-one"})]
    assert submit_readiness(obs(elements)) == "ready"


@pytest.mark.parametrize("label,value,confirm", [
    ("Email", "a@b.com", "c@d.com"),
    ("Phone", "9876543210", "9876543211"),
])
def test_readiness_confirm_pair_mismatch_not_ready(
        label, value, confirm):
    elements = [
        el("e1", "textbox", label, value,
           attrs={"required": "true"}),
        el("e2", "textbox", f"Confirm {label.lower()}",
           confirm, attrs={"required": "true"})]
    assert submit_readiness(obs(elements)) == "not_ready"


def test_readiness_confirm_pair_match_ready():
    elements = [
        el("e1", "textbox", "Email", "a@b.com",
           attrs={"required": "true"}),
        el("e2", "textbox", "Confirm email", "a@b.com",
           attrs={"required": "true"})]
    assert submit_readiness(obs(elements)) == "ready"


def test_readiness_start_after_end_not_ready():
    elements = [
        el("e1", "input", "Start date", "2026-02-01",
           attrs={"required": "true", "type": "date"}),
        el("e2", "input", "End date", "2026-01-01",
           attrs={"required": "true", "type": "date"})]
    assert submit_readiness(obs(elements)) == "not_ready"
    elements[1] = el("e2", "input", "End date", "2026-03-01",
                     attrs={"required": "true",
                            "type": "date"})
    assert submit_readiness(obs(elements)) == "ready"


@pytest.mark.parametrize("value", ["40060", "ABCDEF", "4006011"])
def test_readiness_pin_code_shape_not_ready(value):
    elements = [el("e1", "textbox", "Pin code", value,
                   attrs={"required": "true"})]
    assert submit_readiness(obs(elements)) == "not_ready"


def test_readiness_pin_code_exact_ready():
    elements = [el("e1", "textbox", "Pin code", "400601",
                   attrs={"required": "true"})]
    assert submit_readiness(obs(elements)) == "ready"


@pytest.mark.parametrize("value", ["150", "-5"])
def test_readiness_percentage_bounds_not_ready(value):
    elements = [el("e1", "textbox", "Percentage", value,
                   attrs={"required": "true"})]
    assert submit_readiness(obs(elements)) == "not_ready"


# -- validation wording ------------------------------------------------

@pytest.mark.parametrize("text", [
    "This field cannot be blank",
    "Email already in use",
    "Password too weak",
    "File type not allowed",
    "OTP expired",
    "Verification failed",
    "पासवर्ड जुळत नाही",
    "फाइल प्रकार चालणार नाही",
])
def test_validation_wording_round8(text):
    assert validation_errors(obs([], text=text)), text


@pytest.mark.parametrize("text", [
    "Please enter your name",
    "Only PDF files",
    "Maximum 100 characters",
    "Please choose an option",
    "All fields are valid",
])
def test_healthy_hints_round8_not_errors(text):
    assert validation_errors(obs([], text=text)) == []


# -- receipts / verify ---------------------------------------------------

def test_page_next_beside_submitted_not_proof():
    ok, _ = verify_form_expect(
        "form:page=next", "",
        obs([], text="Step 2 of 3. Form submitted "
                     "successfully"))
    assert ok is False
    ok, _ = verify_form_expect(
        "form:page=next", "", obs([], text="Step 2 of 3"))
    assert ok is True


# -- gate ----------------------------------------------------------------

@pytest.mark.parametrize("name", [
    "token.txt", "api-key.txt", "private.pem", "key.key",
    "mnemonic.txt", "seed.txt",
])
def test_gate_secret_shaped_upload_blocked(name):
    allow, _why, _st = gate(
        f"form:upload={name}",
        [el("e1", "input", "Documents",
            attrs={"type": "file"})],
        target="documents", text=name)
    assert allow is False


def test_gate_plain_upload_allowed():
    allow, _why, _st = gate(
        "form:upload=resume.pdf",
        [el("e1", "input", "Documents",
            attrs={"type": "file", "accept": ".pdf"})],
        target="documents", text="resume.pdf")
    assert allow is True


@pytest.mark.parametrize("expect,elements", [
    ("form:field:pin code=40060",
     [el("e1", "textbox", "Pin code")]),
    ("form:field:percentage=150",
     [el("e1", "textbox", "Percentage")]),
    ("form:field_append:city=Pune",
     [el("e1", "textbox", "City", enabled=False)]),
])
def test_gate_format_and_append_blocked(expect, elements):
    allow, _why, _st = gate(expect, elements)
    assert allow is False


def test_gate_append_enabled_allowed():
    allow, _why, _st = gate(
        "form:field_append:city=Pune",
        [el("e1", "textbox", "City", "Old ")])
    assert allow is True


# -- dialogs human lane --------------------------------------------------

@pytest.mark.parametrize("title,texts,buttons,goal", [
    ("Confirm", ["Delete this attachment?"],
     ["Delete", "Cancel"], "submit the form"),
    ("Confirm", ["Discard changes?"],
     ["Discard", "Keep editing"], "fill city with Pune"),
    ("Permission", ["Allow contacts?"],
     ["Allow", "Block"], "fill city with Pune"),
    ("Verify", ["Enter captcha"], ["Verify", "Cancel"],
     "submit the form"),
    ("Confirm", ["Pay now?"], ["Pay", "Cancel"],
     "submit the form"),
    ("Confirm", ["Replace existing file?"],
     ["Replace", "Cancel"], "upload resume.pdf"),
])
def test_dialog_human_round8(title, texts, buttons, goal):
    snap = DialogSnapshot(title=title, texts=texts,
                          buttons=buttons)
    assert classify_dialog(snap, goal=goal).action == "human"


def test_dialog_save_card_declined_not_accepted():
    snap = DialogSnapshot(
        title="Confirm",
        texts=["Save card for future payments?"],
        buttons=["Save", "Not now"])
    decision = classify_dialog(snap, goal="submit the form")
    assert decision.action != "human"
    assert str(getattr(decision, "button", "")).lower() == \
        "not now"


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
    "Thank you! Your response has been recorded.",
    "Registration complete",
    "Confirmation number: 123",
    "Response recorded",
])
def test_executor_fill_that_submits_variant_not_claimed(after):
    site = Site([el("e1", "textbox", "City", "")], after)
    result = run(site, RoutineStep(
        "type", "city", text="Pune",
        expect="form:field:city=Pune"))
    assert not result.ok, result.detail
    assert site.actions == [("type", "City", "Pune")]


def test_executor_checkbox_that_submits_variant_not_claimed():
    site = Site(
        [el("e1", "checkbox", "Newsletter", "",
            attrs={"type": "checkbox"})],
        "Confirmation number: 123",
        [el("e1", "checkbox", "Newsletter", "",
            attrs={"type": "checkbox", "checked": "true"})])
    result = run(site, RoutineStep(
        "click", "newsletter",
        expect="form:checkbox:newsletter=on"))
    assert not result.ok, result.detail


def test_executor_clean_fill_still_passes():
    site = Site([el("e1", "textbox", "City", "")])
    result = run(site, RoutineStep(
        "type", "city", text="Pune",
        expect="form:field:city=Pune"))
    assert result.ok, result.detail


def test_executor_submit_without_confirmation_not_clicked():
    site = Site([el("e1", "button", "Submit", "")],
                "Form submitted successfully")
    result = run(site, RoutineStep(
        "click", "Submit", expect="form:submitted",
        exact=True), preapproved=False)
    assert not result.ok, result.detail
    assert site.actions == []
