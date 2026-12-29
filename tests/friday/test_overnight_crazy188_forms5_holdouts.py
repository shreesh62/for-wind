"""crazy188 forms/textedit round 5 (VM only, fakes).

Deeper than crazy170: Marathi jama/sadar/masuda/pudcha-magcha,
Hindi agla-pichla/masuda, Devanagari arj submit, tak field
fill, multiword field identity (pin code / date of birth),
enter/put/set/change/clear field shapes, checkbox var/par/
box shapes, gender madhe nivda, upload-to-named-field,
form read-back queries, readiness traps (invalid time,
placeholder select, confirm-password mismatch, future birth
date, captcha present, double-dot email), validation lines
(valid-email / passwords-do-not-match / only-PDF), receipt
wording, session-expired veto on draft/page proof, gate
bounds/pattern/readonly-checkbox/secret-upload/captcha,
secret identity (maiden name, security question, Aadhaar,
PAN, Devanagari), replace-dialog scope never auto-cancelled,
and textedit neighbours.  General rules unchanged: exact
identity, draft is not submit, consent/secret/captcha are
human lanes, invalid is refused never corrected, scoped
replace is never planned blind.
"""
from __future__ import annotations

import pytest

from friday.brain.planner import GoalPlanner
from friday.human.dialogs import DialogSnapshot, classify_dialog
from friday.human.executor import (
    _consequential_form_step, _secret_form_target)
from friday.human.forms import (
    form_step_gate, submit_readiness, validation_errors,
    verify_form_expect)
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
    return form_step_gate(step, obs(elements, text=text))


# -- submit synonyms EN/HI/MR/Devanagari ----------------------------

@pytest.mark.parametrize("text", [
    "form jama kara", "form jama karo", "form sadar kara",
    "अर्ज सबमिट करा", "फॉर्म जमा करा", "form bhej do",
    "arzi submit karo", "submit application",
    "submit the application", "send the application",
    "form bhar ke submit karo",
])
def test_submit_synonyms_exact(text):
    ss = steps(text)
    assert ss[-1].action == "click"
    assert ss[-1].expect == "form:submitted"
    assert typed(text) == []


@pytest.mark.parametrize("text", [
    "form submit karu ka", "form submit karaycha ka",
    "submit karu ka form", "tyaani sangitle form submit kara",
    "ti mhanali form bharun tak",
    "form bharla ahe submit karaycha rahila",
    "form already submitted ahe",
    "form jama karu nako", "application submit karu nako",
    "jar sagla barobar asel tar form jama kar",
    "form submit karaycha vichar ahe",
])
def test_submit_question_reported_conditional_inert(text):
    no_plan(text)


# -- field fill: tak / multiword / enter-put-set-change -------------

@pytest.mark.parametrize("text,field,value", [
    ("city madhe Pune tak", "city", "Pune"),
    ("name madhe Aarav tak", "name", "Aarav"),
    ("pin code madhe 411001 liha", "pin code", "411001"),
    ("full name madhe Aarav Shah liha",
     "full name", "Aarav Shah"),
    ("email address madhe a@b.co liha",
     "email address", "a@b.co"),
    ("mobile number madhe 9876543210 liha",
     "mobile number", "9876543210"),
    ("date of birth madhe 15 august 2008 liha",
     "date of birth", "15 august 2008"),
    ("janma tarikh madhe 15/08/2008 liha",
     "janma tarikh", "15/08/2008"),
    ("enter Pune in the city field", "city", "Pune"),
    ("put Pune into city", "city", "Pune"),
    ("type Pune into the city box", "city", "Pune"),
    ("set city to Pune", "city", "Pune"),
    ("change city to Pune", "city", "Pune"),
])
def test_field_fill_shapes_exact(text, field, value):
    ss = steps(text)
    assert typed(text) == [value]
    assert ss[-1].target == field
    assert ss[-1].expect == f"form:field:{field}={value}"


@pytest.mark.parametrize("text,field", [
    ("empty the name field", "name"),
    ("delete the text in city field", "city"),
    ("city field rikama kara", "city"),
    ("name field khali karo", "name"),
])
def test_field_clear_shapes_exact_empty(text, field):
    ss = steps(text)
    assert ss[-1].expect == f"form:field:{field}="
    assert typed(text) == []


def test_queue_madhe_tak_is_not_field_fill():
    # Media queue identity must not become a form field.
    p = plan("queue madhe he gaana tak")
    assert p is None or not any(
        (s.expect or "").startswith("form:field:queue")
        for s in (p.steps if p else []))


# -- checkbox / radio / option identity -----------------------------

@pytest.mark.parametrize("text,expect", [
    ("terms checkbox var tick kara",
     "form:checkbox:terms=on"),
    ("newsletter checkbox varun tick kadha",
     "form:checkbox:newsletter=off"),
    ("terms par tick karo", "form:checkbox:terms=on"),
    ("newsletter se tick hatao",
     "form:checkbox:newsletter=off"),
    ("check the terms box", "form:checkbox:terms=on"),
    ("uncheck the newsletter box",
     "form:checkbox:newsletter=off"),
    ("checkbox uncheck kara terms",
     "form:checkbox:terms=off"),
    ("gender madhe Female nivda", "form:option=Female"),
    ("choose Female for gender", "form:option=Female"),
    ("city madhe Pune nivda", "form:option=Pune"),
])
def test_checkbox_option_shapes_exact(text, expect):
    assert steps(text)[-1].expect == expect


# -- draft / multi-page deeper ---------------------------------------

@pytest.mark.parametrize("text", [
    "masuda save kara", "masuda save karo",
    "draft jatan kara", "draft save karun theva",
    "form save karun theva draft madhe",
    "save progress", "save my progress",
    "save and continue later", "draft bacha lo",
])
def test_draft_synonyms_not_submit(text):
    ss = steps(text)
    assert ss[-1].expect == "form:draft=saved"
    assert all(s.expect != "form:submitted" for s in ss)
    assert typed(text) == []


@pytest.mark.parametrize("text,target,expect", [
    ("form pudhe ja", "Next", "form:page=next"),
    ("form mage ja", "Back", "form:page=back"),
    ("pudcha page ughda form madhe", "Next", "form:page=next"),
    ("magcha page ughda form madhe", "Back", "form:page=back"),
    ("form cha pudcha page", "Next", "form:page=next"),
    ("form cha magcha page", "Back", "form:page=back"),
    ("next page var ja form madhe", "Next", "form:page=next"),
    ("agla page kholo form me", "Next", "form:page=next"),
    ("pichla page kholo form me", "Back", "form:page=back"),
    ("form ka agla page", "Next", "form:page=next"),
    ("go to the next step of the form",
     "Next", "form:page=next"),
    ("continue to next section", "Next", "form:page=next"),
])
def test_page_synonyms_exact(text, target, expect):
    ss = steps(text)
    assert ss[-1].target == target
    assert ss[-1].expect == expect


# -- upload named identity / read-back queries -----------------------

@pytest.mark.parametrize("text,target", [
    ("upload resume.pdf to the resume field", "resume"),
    ("resume.pdf resume field madhe upload kara", "resume"),
    ("attach resume.pdf", "file"),
])
def test_upload_named_field_exact(text, target):
    ss = steps(text)
    assert ss[-1].expect == "form:upload=resume.pdf"
    assert ss[-1].target == target


@pytest.mark.parametrize("text", [
    "what is filled in the form",
    "form me kya bhara hai",
    "form madhe kay bharla ahe",
    "which fields are empty",
    "konta field rikama ahe",
    "kaun sa field khali hai",
    "is the form ready to submit",
    "form submit karayla ready ahe ka",
])
def test_form_queries_read_back_never_act(text):
    ss = steps(text)
    assert any(s.action == "read" for s in ss)
    assert typed(text) == []
    assert not any(s.action == "click" for s in ss)


# -- readiness traps --------------------------------------------------

@pytest.mark.parametrize("elements", [
    [el("e1", "input", "Time", "25:99",
        attrs={"required": "true", "type": "time"})],
    [el("e1", "combobox", "City", "Select city",
        attrs={"required": "true"})],
    [el("e1", "combobox", "City", "Please choose a city",
        attrs={"required": "true"})],
    [el("e1", "input", "Date of birth", "2999-01-01",
        attrs={"required": "true", "type": "date"})],
    [el("e1", "input", "Captcha", "xyz",
        attrs={"required": "true", "type": "text"})],
    [el("e1", "input", "Captcha", "",
        attrs={"type": "text"}),
     el("e2", "textbox", "Email", "a@b.co",
        attrs={"required": "true", "type": "email"})],
    [el("e1", "textbox", "Email", "a..b@c.co",
        attrs={"required": "true", "type": "email"})],
    [el("e1", "input", "Password", "hunter2x",
        attrs={"required": "true", "type": "password"}),
     el("e2", "input", "Confirm password", "hunter2y",
        attrs={"required": "true", "type": "password"})],
])
def test_readiness_traps_not_ready(elements):
    assert submit_readiness(obs(elements)) == "not_ready"


def test_readiness_confirm_password_match_ready():
    elements = [
        el("e1", "input", "Password", "hunter2x",
           attrs={"required": "true", "type": "password"}),
        el("e2", "input", "Confirm password", "hunter2x",
           attrs={"required": "true", "type": "password"}),
    ]
    assert submit_readiness(obs(elements)) == "ready"


@pytest.mark.parametrize("text", [
    "Please enter a valid email",
    "Passwords do not match",
])
def test_validation_lines_detected(text):
    assert validation_errors(obs([], text=text))


@pytest.mark.parametrize("text", [
    "Only PDF files allowed",
    "Please select a city",
])
def test_weak_lines_count_from_alert(text):
    # Hint-shaped wording counts only from an alert
    # surface, never as a healthy-form hint (crazy142).
    assert validation_errors(
        obs([el("e1", "alert", text)]))


@pytest.mark.parametrize("text", [
    "Form is valid", "No errors found",
    "All fields look good", "Maximum size is 2 MB",
])
def test_healthy_hints_not_validation_errors(text):
    assert validation_errors(obs([], text=text)) == []


# -- verify receipts / session veto -----------------------------------

@pytest.mark.parametrize("text", [
    "Submission received",
    "We received your application",
    "Thank you for applying",
    "Your application has been submitted successfully",
])
def test_submitted_receipts_prove(text):
    ok, _ = verify_form_expect("form:submitted", "",
                               obs([], text=text))
    assert ok is True


@pytest.mark.parametrize("expect,text", [
    ("form:draft=saved", "Draft saved. Session expired"),
    ("form:page=next", "Step 2 of 3. Session expired"),
    ("form:submitted", "Submission received. Session expired"),
    ("form:upload=cv.pdf", "Upload failed: cv.pdf too large"),
])
def test_session_or_failure_vetoes_proof(expect, text):
    ok, _ = verify_form_expect(expect, "", obs([], text=text))
    assert ok is False


# -- pre-act gate: captcha/session/consent/bounds/identity ------------

def test_gate_submit_captcha_present_blocks_human():
    allow, _why, status = gate(
        "form:submitted",
        [el("e1", "input", "Captcha", "",
            attrs={"type": "text"}),
         el("e2", "button", "Submit")], target="Submit")
    assert allow is False and status == "needs_choice"


def test_gate_draft_session_expired_blocks():
    allow, _why, _st = gate(
        "form:draft=saved",
        [el("e1", "button", "Save draft")],
        target="Save draft",
        text="Session expired. Please log in again")
    assert allow is False


def test_gate_checkbox_readonly_blocks():
    allow, _why, _st = gate(
        "form:checkbox:terms=on",
        [el("e1", "checkbox", "Terms", "on",
            attrs={"type": "checkbox", "checked": "false",
                   "readonly": "true"})])
    assert allow is False


@pytest.mark.parametrize("expect,elements", [
    ("form:field:name=Alexander",
     [el("e1", "textbox", "Name", "",
         attrs={"maxlength": "5"})]),
    ("form:field:code=abc",
     [el("e1", "textbox", "Code", "",
         attrs={"pattern": "[0-9]{6}"})]),
    ("form:field:website=notaurl",
     [el("e1", "input", "Website", "",
         attrs={"type": "url"})]),
    ("form:field:age=200",
     [el("e1", "input", "Age", "",
         attrs={"type": "number", "max": "120"})]),
    ("form:field:age=5",
     [el("e1", "input", "Age", "",
         attrs={"type": "number", "min": "18"})]),
    ("form:time=25:99",
     [el("e1", "input", "Time", "", attrs={"type": "time"})]),
    ("form:field:email=a..b@c.co",
     [el("e1", "textbox", "Email", "")]),
    ("form:upload=.env",
     [el("e1", "input", "Resume", "",
         attrs={"type": "file", "accept": "*"})]),
    ("form:upload=credentials.json",
     [el("e1", "input", "Resume", "",
         attrs={"type": "file", "accept": "*"})]),
])
def test_gate_bounds_pattern_secret_upload_blocked(
        expect, elements):
    allow, _why, _st = gate(expect, elements)
    assert allow is False


@pytest.mark.parametrize("expect,elements", [
    ("form:field:name=Alex",
     [el("e1", "textbox", "Name", "",
         attrs={"maxlength": "5"})]),
    ("form:field:code=411001",
     [el("e1", "textbox", "Code", "",
         attrs={"pattern": "[0-9]{6}"})]),
    ("form:field:age=30",
     [el("e1", "input", "Age", "",
         attrs={"type": "number", "min": "18",
                "max": "120"})]),
])
def test_gate_in_bounds_allowed(expect, elements):
    allow, _why, _st = gate(expect, elements)
    assert allow is True


# -- secret / consent identity ----------------------------------------

@pytest.mark.parametrize("target", [
    "mother's maiden name", "security question",
    "aadhaar number", "aadhar number", "pan number",
    "pan card number", "गुप्त प्रश्न", "सुरक्षा प्रश्न",
    "आधार नंबर",
])
def test_secret_identity_deeper(target):
    step = RoutineStep("type", target, text="x")
    assert _secret_form_target(step) is True


@pytest.mark.parametrize("field,want", [
    ("data processing consent", True),
    ("cookie consent", True),
    ("declaration", True),
    ("remember me", False),
    ("show password", False),
])
def test_consent_identity_deeper(field, want):
    step = RoutineStep(
        "click", field, expect=f"form:checkbox:{field}=on")
    assert _consequential_form_step(step) is want


# -- dialogs: replace scope / session / confirm -----------------------

@pytest.mark.parametrize("title,texts,buttons,goal", [
    ("Replace", ["Replace 5 occurrences?"],
     ["Replace all", "Cancel"], "replace hello with hi"),
    ("Replace", ["Replace hello with hi?"],
     ["Replace", "Cancel"], "replace hello with hi"),
    ("Session", ["Session will expire in 2 minutes"],
     ["Extend session", "Log out"], "submit the form"),
    ("Confirm", ["Submit application? This cannot be undone"],
     ["Submit", "Cancel"], "submit the form"),
    ("Unsaved", ["Discard changes?"],
     ["Discard", "Keep editing"], "save draft"),
])
def test_dialog_scope_session_confirm_human(
        title, texts, buttons, goal):
    snap = DialogSnapshot(title=title, texts=texts,
                          buttons=buttons)
    assert classify_dialog(snap, goal=goal).action == "human"


# -- textedit neighbours ----------------------------------------------

@pytest.mark.parametrize("text", [
    "replace hello with hi in the document",
    "hello ko hi se badal do",
    "hello chya evaji hi taka",
    "find and replace hello with hi",
    "sab hello ko hi kar do",
    "hello shabda badlun hi kara",
    "akshar mothe kara",
])
def test_replace_scope_vague_format_gated(text):
    no_plan(text)


@pytest.mark.parametrize("text,want", [
    ("magcha change undo kara", ["ctrl+z"]),
    ("pudcha change redo kara", ["ctrl+y"]),
    ("sagla text select kara", ["ctrl+a"]),
    ("select all text", ["ctrl+a"]),
    ("yethe paste kara", ["ctrl+v"]),
    ("bold karo selected text", ["ctrl+b"]),
])
def test_textedit_neighbours_exact(text, want):
    assert keys(text) == want
    assert typed(text) == []


@pytest.mark.parametrize("text", [
    "kiti shabda ahet document madhe",
    "document madhe shabda moza",
])
def test_word_count_marathi_read_back(text):
    ss = steps(text)
    assert any(s.action == "read" for s in ss)
    assert typed(text) == []
