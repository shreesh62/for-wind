"""crazy170 forms/textedit round 4 (VM only, fakes).

Base defects probed at 7f9ff0d3: Marathi "kara" form verbs
(submit/tick/radio) and Devanagari submit planned nothing,
"<field> madhe <value> liha" typed the whole instruction,
"save kar draft"/"save as draft karo" was no plan or a file
named "draft karo", multi-page next/back literalised or
declined, session-expired/captcha dialogs were cancelled
under a submit goal, an unsaved-changes "Save draft" button
was never clicked for a save-draft goal, secret gate missed
secret/security answer, captcha and Devanagari passcode,
privacy-policy/marketing-consent checkboxes were not
consequential, submitted read-back accepted session-expired/
server-error text and missed response-recorded/application-
received, submit readiness called an invalid email-shaped
field, a 3-digit phone, an invalid text date, a step-mismatched
number and a wrong-type upload ready, the upload gate ignored
the named field identity, quantity/slider step-snapping was
allowed silently, and a password field value was echoed in
verify evidence.

General rules: exact field identity, draft is not submit,
next is validation-bound and back is not, consent/secret/
captcha are human or confirm lanes, invalid values are
refused never silently corrected, instruction words are
never content.
"""
from __future__ import annotations

import pytest

from friday.brain.planner import GoalPlanner
from friday.human.dialogs import DialogSnapshot, classify_dialog
from friday.human.executor import (
    _consequential_form_step, _secret_form_target)
from friday.human.forms import (
    form_step_gate, parse_form_date, submit_readiness,
    validation_errors, verify_form_expect)
from friday.human.perception import Element, Observation
from friday.human.routines import RoutineStep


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
    return form_step_gate(step, obs(elements))


# -- Marathi/Hinglish/Devanagari form verbs -------------------------

@pytest.mark.parametrize("text,expect", [
    ("form submit kara", "form:submitted"),
    ("फॉर्म सबमिट करा", "form:submitted"),
    ("फॉर्म सबमिट कर", "form:submitted"),
    ("terms checkbox tick kara", "form:checkbox:terms=on"),
    ("newsletter checkbox uncheck kara",
     "form:checkbox:newsletter=off"),
    ("Female radio select kara", "form:radio=Female"),
    ("radio madhe Female nivda", "form:radio=Female"),
])
def test_marathi_form_verbs_exact(text, expect):
    assert steps(text)[-1].expect == expect


@pytest.mark.parametrize("text,field,value", [
    ("city madhe Thane liha", "city", "Thane"),
    ("name madhe Aarav liha", "name", "Aarav"),
    ("email field madhe test@example.com liha",
     "email", "test@example.com"),
    ("name me Aarav bharo", "name", "Aarav"),
    ("email madhe test@example.com bhar",
     "email", "test@example.com"),
    ("city field madhe Thane bhar", "city", "Thane"),
])
def test_madhe_liha_bhar_field_fill_exact(text, field, value):
    ss = steps(text)
    assert typed(text) == [value]
    assert ss[-1].target == field
    assert ss[-1].expect == f"form:field:{field}={value}"


@pytest.mark.parametrize("text", [
    # Conditional / reported / thinking / negated: inert.
    "form submit karu nako",
    "form submit करू नको",
    "ajun submit karu nako",
    "submit nako karu",
    "form ready asel tar submit kar",
    "jar form ready asel tar submit kar",
    "form ready hoga to submit karna",
    "vichar karatoy form bharaycha",
    "form bharaycha vichar ahe",
    "kadachit form submit karen",
    "soch raha hu form submit karu",
    "thinking of submitting the form",
    "maybe submit the form",
    "tyane sangitle form submit kela",
    "aai mhanali form bhar",
    "mom said submit the form",
    "he told me to submit the form",
    "form bhar do mere details se",
    "autofill the form",
    "form autofill karo",
    "captcha solve karo",
    "captcha bhar do",
    "passcode daal do",
    "गुप्त कोड डालो",
    "पासकोड डालो",
    "accept the terms",
    "accept terms and conditions",
])
def test_conditional_reported_thinking_secret_inert(text):
    no_plan(text)


# -- draft is not submit --------------------------------------------

@pytest.mark.parametrize("text", [
    "save kar draft",
    "draft save karo",
    "draft save kara",
    "form draft save kar",
    "save draft",
    "save as draft karo",
    "draft madhe save kar",
])
def test_save_draft_is_draft_click_not_submit(text):
    ss = steps(text)
    assert typed(text) == []
    assert ss[-1].action == "click"
    assert ss[-1].expect == "form:draft=saved"
    assert all(s.expect != "form:submitted" for s in ss)


@pytest.mark.parametrize("text", [
    "Draft saved", "Saved as draft", "Your draft was saved",
    "Draft autosaved at 10:30", "Autosaved",
])
def test_draft_saved_text_proves_draft_only(text):
    ok, _ = verify_form_expect("form:draft=saved", "",
                               obs([], text=text))
    assert ok is True
    ok, _ = verify_form_expect("form:submitted", "",
                               obs([], text=text))
    assert ok is False


@pytest.mark.parametrize("text", [
    "Form submitted successfully",
    "Draft not saved",
    "Save draft failed",
])
def test_submitted_or_failed_draft_not_draft_proof(text):
    ok, _ = verify_form_expect("form:draft=saved", "",
                               obs([], text=text))
    assert ok is False


# -- multi-page next/back -------------------------------------------

@pytest.mark.parametrize("text,target,expect", [
    ("click next on the form", "Next", "form:page=next"),
    ("form me next click karo", "Next", "form:page=next"),
    ("form madhe next dabao", "Next", "form:page=next"),
    ("form ke next page par jao", "Next", "form:page=next"),
    ("form madhe back dabao", "Back", "form:page=back"),
    ("form ke previous page par jao", "Back", "form:page=back"),
    ("go back in the form", "Back", "form:page=back"),
])
def test_multi_page_next_back_exact(text, target, expect):
    ss = steps(text)
    assert ss[-1].action == "click"
    assert ss[-1].target == target
    assert ss[-1].expect == expect


def test_next_blocked_required_empty_back_allowed():
    elements = [
        el("e1", "textbox", "Email", "",
           attrs={"required": "true", "type": "email"}),
        el("e2", "button", "Next"),
        el("e3", "button", "Back"),
    ]
    allow, _why, _st = gate("form:page=next", elements,
                            target="Next")
    assert allow is False
    allow, _why, _st = gate("form:page=back", elements,
                            target="Back")
    assert allow is True


def test_next_allowed_when_required_filled():
    elements = [
        el("e1", "textbox", "Email", "a@b.co",
           attrs={"required": "true", "type": "email"}),
        el("e2", "button", "Next"),
    ]
    allow, _why, _st = gate("form:page=next", elements,
                            target="Next")
    assert allow is True


@pytest.mark.parametrize("expect,text,want", [
    ("form:page=next", "Step 2 of 3", True),
    ("form:page=next", "Step 1 of 3", False),
    ("form:page=back", "Step 1 of 3", True),
    ("form:page=next", "Personal details", False),
])
def test_page_indicator_readback_honest(expect, text, want):
    ok, _ = verify_form_expect(expect, "", obs([], text=text))
    assert ok is want


# -- submitted read-back: failures veto, receipts prove -------------

@pytest.mark.parametrize("text", [
    "Session expired. Please log in again. Form submitted",
    "Server error. Form submitted",
    "500 Internal Server Error. Submitted",
    "Duplicate submission detected. Form submitted earlier",
    "Something went wrong. Please try again",
    "Payment failed. Form submitted",
])
def test_submitted_failure_wording_vetoes(text):
    ok, _ = verify_form_expect("form:submitted", "",
                               obs([], text=text))
    assert ok is False


@pytest.mark.parametrize("text", [
    "Your response has been recorded",
    "Response recorded",
    "Application received",
    "Submission successful",
    "Registration complete",
    "Thank you! Your form has been submitted.",
])
def test_submitted_receipt_wording_proves(text):
    ok, _ = verify_form_expect("form:submitted", "",
                               obs([], text=text))
    assert ok is True


@pytest.mark.parametrize("text", [
    "Session expired, please log in again",
    "Duplicate submission detected",
    "Server error, please try again later",
])
def test_failure_lines_are_validation_errors(text):
    assert validation_errors(obs([], text=text))


# -- field identity traps -------------------------------------------

@pytest.mark.parametrize("expect,elements", [
    # Placeholder is not a value.
    ("form:field:email=a@b.co",
     [el("e1", "textbox", "Email", "",
         attrs={"placeholder": "a@b.co"})]),
    # Same label, two sections, disagreeing values.
    ("form:field:name=Aarav",
     [el("e1", "textbox", "Name", "Aarav",
         attrs={"section": "billing"}),
      el("e2", "textbox", "Name", "",
         attrs={"section": "shipping"})]),
    # Prefilled/autofill wrong identity never proves.
    ("form:field:city=Thane",
     [el("e1", "textbox", "City", "Mumbai")]),
    ("form:field:phone=+919876543210",
     [el("e1", "textbox", "Phone", "9876543210")]),
    ("form:checkbox:terms=on",
     [el("e1", "checkbox", "I agree to the terms",
         attrs={"aria-checked": "mixed"})]),
    ("form:option=Thane",
     [el("e1", "combobox", "City", "",
         attrs={"selected_text": "Thane West"})]),
])
def test_identity_traps_not_proof(expect, elements):
    ok, _ = verify_form_expect(expect, "", obs(elements))
    assert ok is False


def test_password_value_never_echoed_in_evidence():
    ok, evidence = verify_form_expect(
        "form:field:password=hunter2secret", "",
        obs([el("e1", "input", "Password", "hunter2secret",
                attrs={"type": "password"})]))
    assert "hunter2secret" not in evidence


# -- validation honesty: readiness ----------------------------------

@pytest.mark.parametrize("element", [
    el("e1", "textbox", "Email", "notanemail",
       attrs={"required": "true", "type": "text"}),
    el("e1", "input", "Phone", "123",
       attrs={"required": "true", "type": "tel"}),
    el("e1", "textbox", "Date", "31/02/2027",
       attrs={"required": "true", "type": "text"}),
    el("e1", "input", "Age", "17.5",
       attrs={"required": "true", "type": "number",
              "step": "1"}),
    el("e1", "input", "Resume", "cv.exe",
       attrs={"required": "true", "type": "file",
              "accept": ".pdf"}),
    el("e1", "input", "Captcha", "",
       attrs={"required": "true", "type": "text"}),
    el("e1", "checkbox", "I agree to terms", "on",
       attrs={"required": "true", "type": "checkbox",
              "checked": "false"}),
])
def test_readiness_invalid_or_missing_not_ready(element):
    assert submit_readiness(obs([element])) == "not_ready"


@pytest.mark.parametrize("element", [
    el("e1", "input", "Phone", "+91 98765 43210",
       attrs={"required": "true", "type": "tel"}),
    el("e1", "textbox", "Email", "a@b.co",
       attrs={"required": "true", "type": "text"}),
    el("e1", "input", "Resume", "cv.pdf",
       attrs={"required": "true", "type": "file",
              "accept": ".pdf"}),
])
def test_readiness_valid_formats_ready(element):
    assert submit_readiness(obs([element])) == "ready"


def test_optional_newsletter_unchecked_never_blocks():
    elements = [
        el("e1", "checkbox", "Newsletter", "on",
           attrs={"type": "checkbox", "checked": "false"}),
        el("e2", "textbox", "Email", "a@b.co",
           attrs={"required": "true", "type": "email"}),
    ]
    assert submit_readiness(obs(elements)) == "ready"


@pytest.mark.parametrize("raw", [
    "31 february 2027", "29 february 2027",
    "2027-02-31", "32 january 2027", "15/13/2027",
])
def test_invalid_date_refused_not_corrected(raw):
    iso, why = parse_form_date(raw)
    assert iso is None and why == "invalid"
    no_plan(f"set date to {raw}")


def test_leap_date_exact():
    assert parse_form_date("29 february 2028") == \
        ("2028-02-29", "ok")


# -- pre-act gate: upload identity / step / field format ------------

_UPLOAD_INPUTS = [
    el("e1", "input", "Profile photo", "",
       attrs={"type": "file", "accept": "image/*"}),
    el("e2", "input", "Resume", "",
       attrs={"type": "file", "accept": ".pdf"}),
]


def test_upload_gate_named_field_identity_allows():
    allow, _why, _st = gate(
        "form:upload=photo.jpg", _UPLOAD_INPUTS,
        target="Profile photo")
    assert allow is True


def test_upload_gate_named_field_identity_blocks_wrong_type():
    allow, _why, _st = gate(
        "form:upload=photo.jpg", _UPLOAD_INPUTS,
        target="Resume")
    assert allow is False


def test_upload_gate_unnamed_mixed_inputs_ask():
    allow, _why, status = gate(
        "form:upload=photo.jpg", _UPLOAD_INPUTS, target="file")
    assert allow is False and status == "needs_choice"


@pytest.mark.parametrize("expect,elements", [
    ("form:quantity=3",
     [el("e1", "spinbutton", "Quantity", "2",
         attrs={"min": "0", "max": "10", "step": "2"})]),
    ("form:slider=33",
     [el("e1", "slider", "Zoom", "10",
         attrs={"aria-valuemin": "0", "aria-valuemax": "100",
                "step": "10"})]),
    ("form:field:email=notanemail",
     [el("e1", "textbox", "Email", "")]),
    ("form:field:phone=123",
     [el("e1", "textbox", "Phone", "")]),
])
def test_gate_step_snap_and_invalid_format_blocked(expect,
                                                   elements):
    allow, _why, _st = gate(expect, elements)
    assert allow is False


@pytest.mark.parametrize("expect,elements", [
    ("form:quantity=4",
     [el("e1", "spinbutton", "Quantity", "2",
         attrs={"min": "0", "max": "10", "step": "2"})]),
    ("form:field:email=a@b.co",
     [el("e1", "textbox", "Email", "wrong@x.co")]),
    ("form:field:phone=+919876543210",
     [el("e1", "textbox", "Phone", "")]),
])
def test_gate_on_step_and_valid_format_allowed(expect, elements):
    allow, _why, _st = gate(expect, elements)
    assert allow is True


# -- secret / consent gates -----------------------------------------

@pytest.mark.parametrize("target", [
    "secret answer", "security answer", "captcha",
    "recaptcha", "i am not a robot", "पासकोड",
    "गुप्त कोड", "सुरक्षा कोड", "कॅप्चा",
])
def test_secret_gate_answers_captcha_devanagari(target):
    step = RoutineStep("type", target, text="x")
    assert _secret_form_target(step) is True


@pytest.mark.parametrize("field,want", [
    ("privacy policy", True),
    ("terms and conditions", True),
    ("marketing consent", True),
    ("i agree", True),
    ("newsletter", False),
    ("offers", False),
])
def test_consent_checkbox_consequential(field, want):
    step = RoutineStep(
        "click", field, expect=f"form:checkbox:{field}=on")
    assert _consequential_form_step(step) is want


# -- dialogs: human lanes goal-bound --------------------------------

@pytest.mark.parametrize("title,texts,buttons,goal", [
    ("Session expired",
     ["Your session has expired. Please log in again."],
     ["Log in", "Cancel"], "submit the form"),
    ("Captcha", ["Verify you are human"],
     ["Verify", "Cancel"], "submit the form"),
    ("Terms", ["Accept terms and privacy policy to continue"],
     ["Accept", "Decline"], "submit the form"),
    ("Duplicate",
     ["Duplicate submission detected. You already submitted."],
     ["OK", "Submit anyway"], "submit the form"),
    ("Replace", ["Replace all occurrences?"],
     ["Replace", "Replace all", "Cancel"],
     "replace hello with hi"),
    ("Spell", ["Did you mean hello?"],
     ["Change", "Ignore"], "type helo"),
])
def test_dialog_human_lanes_never_auto_clicked(
        title, texts, buttons, goal):
    snap = DialogSnapshot(title=title, texts=texts,
                          buttons=buttons)
    assert classify_dialog(snap, goal=goal).action == "human"


def test_unsaved_save_draft_goal_clicks_save_draft():
    snap = DialogSnapshot(
        title="Unsaved changes",
        texts=["You have unsaved changes."],
        buttons=["Save draft", "Discard", "Cancel"])
    d = classify_dialog(snap, goal="save draft")
    assert d.action == "click" and d.button == "save draft"


def test_unsaved_submit_goal_stays_human():
    snap = DialogSnapshot(
        title="Unsaved changes",
        texts=["You have unsaved changes. Leave without saving?"],
        buttons=["Leave", "Stay"])
    d = classify_dialog(snap, goal="submit the form")
    assert d.action == "human"


# -- textedit: replace scope / undo / selection / counts ------------

@pytest.mark.parametrize("text", [
    "replace hello with hi once",
    "replace only the first hello with hi",
    "replace all hello with hi",
    "hello ko hi se badlo ek baar",
    "hello ko hi se badlo sab jagah",
    "hello chya jagi hi liha",
    "hello badlun hi kar",
    "spelling suggestion accept karo",
    "galat spelling theek karo",
    "correct the spelling",
    "select the word hello",
    "hello word select karo",
])
def test_replace_scope_spellcheck_named_word_gated(text):
    no_plan(text)


@pytest.mark.parametrize("text,want", [
    ("document me undo karo", ["ctrl+z"]),
    ("undo karo document me", ["ctrl+z"]),
    ("last change undo karo", ["ctrl+z"]),
    ("redo kara", ["ctrl+y"]),
    ("current line select karo", ["home", "shift+end"]),
    ("poori line select karo", ["home", "shift+end"]),
])
def test_undo_redo_line_selection_named_context(text, want):
    assert keys(text) == want
    assert typed(text) == []


@pytest.mark.parametrize("text", [
    "document madhe kiti shabda ahet",
    "shabda moza document madhe",
    "document read-only hai kya batao",
    "is this document read only",
])
def test_word_count_readonly_queries_read_back(text):
    ss = steps(text)
    assert any(s.action == "read" for s in ss)
    assert typed(text) == []
