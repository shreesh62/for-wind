"""crazy142 forms/textedit round 3 (VM only, fakes).

Base defects probed at 35e1d9cb: "form not submitted" and
"thank you for visiting" verified as submitted; a backup-email
field satisfied the email field, phone 012345 read back as
12345, two selected options passed, upload text matched a
substring/rejected file; the pre-act gate allowed quantity/
slider/date out of bounds, disabled/duplicate checkbox and
duplicate/readonly/secret-typed fields; submit readiness
ignored min/max/minlength/placeholder select codes and
counted form hints as validation errors; secret gate missed
mpin/cvv2/totp/expiry/credit-card/recovery-code/Devanagari
spellings and the expect-carried field name, while postal
"pin code" gated as a secret; ordinal/any options and radio
labels were literalised, "sab checkbox"/"sab field" became a
field named sab, two checkboxes became one field, field-fill
values swallowed "and submit"/the second field, save-as
filenames swallowed "but do not overwrite", type content
swallowed exactly/only/caps/twice instruction tails, an OTP
dialog was cancelled under a submit goal, and a trailing
asterisk dirty marker read as saved.

General rules: exact field identity, exact read-back, opposite
state vetoes, ambiguous/ordinal/quantifier scope clarifies or
declines, instruction words are never content, secrets are
exact-approval in every spelling.
"""
from __future__ import annotations

import pytest

from friday.brain.planner import GoalPlanner
from friday.human.dialogs import DialogSnapshot, classify_dialog
from friday.human.executor import (
    HumanOperator, _consequential_form_step, _secret_form_target)
from friday.human.forms import (
    find_in_page, form_step_gate, judge_radio_group,
    match_option, parse_form_date, parse_form_time,
    submit_readiness, upload_accepted, validation_errors,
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


# -- submitted / upload opposite-state veto -------------------------

@pytest.mark.parametrize("text", [
    "Form not submitted",
    "Thank you, but your form was not submitted",
    "Not submitted yet",
    "Thank you for visiting",
    "Already submitted earlier",
    "Submission failed, please try again",
])
def test_submitted_negation_never_verified(text):
    ok, _ = verify_form_expect(
        "form:submitted", "", obs([], text=text))
    assert ok is False


@pytest.mark.parametrize("text", [
    "Thank you for submitting your application",
    "Your response was received",
    "Confirmation number: ABC123",
])
def test_submitted_exact_success_verified(text):
    ok, _ = verify_form_expect(
        "form:submitted", "", obs([], text=text))
    assert ok is True


@pytest.mark.parametrize("text", [
    "myreport.pdf selected",
    "report.pdf was rejected, selected another file",
    "Previously uploaded: report.pdf",
    "report.pdf selected for deletion",
])
def test_upload_text_substring_or_rejected_not_proof(text):
    ok, _ = verify_form_expect(
        "form:upload=report.pdf", "", obs([], text=text))
    assert ok is False


def test_upload_text_exact_name_selected_proof():
    ok, _ = verify_form_expect(
        "form:upload=report.pdf", "",
        obs([], text="report.pdf selected"))
    assert ok is True


# -- field identity / duplicates / exact values ---------------------

@pytest.mark.parametrize("expect,elements", [
    ("form:field:email=a@b.co",
     [el("e1", "textbox", "Backup email", "a@b.co")]),
    ("form:field:email=a@b.co",
     [el("e1", "textbox", "Email", "x@y.co"),
      el("e2", "textbox", "Email", "a@b.co")]),
    ("form:field:phone=012345",
     [el("e1", "textbox", "Phone", "12345")]),
    ("form:field:amount=1000",
     [el("e1", "textbox", "Amount", "1000%")]),
    ("form:field:email=",
     [el("e1", "textbox", "Backup email", ""),
      el("e2", "textbox", "Email", "a@b.co")]),
    ("form:checkbox:terms=on",
     [el("e1", "checkbox", "Newsletter terms",
         attrs={"checked": "true"}),
      el("e2", "checkbox", "Terms",
         attrs={"checked": "false"})]),
    ("form:option=India",
     [el("e1", "option", "India",
         attrs={"aria-selected": "true"}),
      el("e2", "option", "Indiana",
         attrs={"aria-selected": "true"})]),
])
def test_verify_wrong_or_duplicate_field_not_proof(expect,
                                                   elements):
    ok, _ = verify_form_expect(expect, "", obs(elements))
    assert ok is False


@pytest.mark.parametrize("expect,elements", [
    ("form:field:email=a@b.co",
     [el("e1", "textbox", "Email address", "a@b.co")]),
    ("form:field:name=Aarav",
     [el("e1", "textbox", "Full name", "Aarav")]),
    ("form:field:amount=1000",
     [el("e1", "textbox", "Amount", "₹1,000.00")]),
    ("form:checkbox:terms=on",
     [el("e1", "checkbox", "Terms and conditions",
         attrs={"checked": "true"})]),
])
def test_verify_exact_field_identity_proof(expect, elements):
    ok, _ = verify_form_expect(expect, "", obs(elements))
    assert ok is True


def test_radio_duplicate_label_identity_unknown():
    group = [("Female", "true", True),
             ("Female", "false", True),
             ("Male", "false", True)]
    assert judge_radio_group("Female", group) == "unknown"


def test_option_enabled_truthy_spellings():
    assert match_option("India", [("India", 1)]) == \
        ("exact", "India")
    assert match_option("India", [("India", "true")]) == \
        ("exact", "India")


@pytest.mark.parametrize("name,accept,want", [
    ("x.pdf", "*.pdf", "accepted"),
    ("x.jpg", "image/jpg", "accepted"),
    ("x.exe", "*.pdf", "rejected_type"),
])
def test_upload_accept_spellings(name, accept, want):
    assert upload_accepted(name, accept) == want


def test_find_overlapping_exact_count():
    assert find_in_page("ana", "banana") == (2, "found")


# -- validation hints vs errors / submit readiness ------------------

def test_form_hints_are_not_validation_errors():
    after = obs([
        el("e1", "textbox", "Email", "a@b.co",
           attrs={"required": "true", "type": "email"}),
        el("e2", "text", "Please select a country"),
    ], text="Please select a country. Maximum size is 2 MB")
    assert validation_errors(after) == []
    assert submit_readiness(after) == "ready"


def test_weak_validation_text_in_alert_still_error():
    after = obs([
        el("e1", "alert", "Please select a country"),
        el("e2", "textbox", "Email", "a@b.co",
           attrs={"required": "true", "type": "email"}),
    ])
    assert validation_errors(after)
    assert submit_readiness(after) == "not_ready"


@pytest.mark.parametrize("element", [
    el("e1", "select", "Country", "0",
       attrs={"required": "true", "type": "select-one",
              "selected_text": "Select country"}),
    el("e1", "select", "Country", "-1",
       attrs={"required": "true", "type": "select-one"}),
    el("e1", "input", "Age", "200",
       attrs={"required": "true", "type": "number",
              "max": "120"}),
    el("e1", "input", "Qty", "0",
       attrs={"required": "true", "type": "number",
              "min": "1"}),
    el("e1", "input", "Date", "2020-01-01",
       attrs={"required": "true", "type": "date",
              "min": "2027-01-01"}),
    el("e1", "input", "Phone", "abcdef",
       attrs={"required": "true", "type": "tel"}),
    el("e1", "input", "Code", "abc",
       attrs={"required": "true", "type": "text",
              "minlength": "8"}),
])
def test_submit_readiness_bounds_and_placeholder(element):
    assert submit_readiness(obs([element])) == "not_ready"


@pytest.mark.parametrize("element", [
    el("e1", "input", "Token", "",
       attrs={"required": "true", "type": "hidden"}),
    el("e1", "textbox", "Code", "", enabled=False,
       attrs={"required": "true"}),
])
def test_submit_readiness_hidden_disabled_not_blocking(element):
    # Barred from constraint validation: neither blocks a
    # submit, and alone neither proves readiness.
    assert submit_readiness(obs([element])) == "unknown"


# -- pre-act gate: bounds / identity / state ------------------------

def gate(expect, elements, target="", text=""):
    step = RoutineStep("click", target, text=text,
                       expect=expect)
    return form_step_gate(step, obs(elements))


@pytest.mark.parametrize("expect,elements", [
    ("form:quantity=10",
     [el("e1", "spinbutton", "Quantity", "2",
         attrs={"max": "3", "aria-valuemax": "3"})]),
    ("form:slider=90",
     [el("e1", "slider", "Zoom", "10",
         attrs={"aria-valuemax": "50"})]),
    ("form:date=2020-01-01",
     [el("e1", "input", "Date", "",
         attrs={"type": "date", "min": "2027-01-01"})]),
    ("form:checkbox:terms=on",
     [el("e1", "checkbox", "Terms", enabled=False,
         attrs={"checked": "false"})]),
    ("form:checkbox:terms=on",
     [el("e1", "checkbox", "Terms",
         attrs={"checked": "false"}),
      el("e2", "checkbox", "Terms",
         attrs={"checked": "false"})]),
    ("form:field:email=a@b.co",
     [el("e1", "textbox", "Email", ""),
      el("e2", "textbox", "Email", "")]),
    ("form:field:email=a@b.co",
     [el("e1", "textbox", "Email", "x@y.co",
         attrs={"readonly": "true"})]),
    ("form:field:email=a@b.co",
     [el("e1", "textbox", "Email", "", enabled=False)]),
    ("form:field:email=a@b.co",
     [el("e1", "textbox", "Email", "",
         attrs={"type": "password"})]),
])
def test_gate_blocks_bounds_duplicate_disabled(expect, elements):
    allow, _why, _status = gate(expect, elements)
    assert allow is False


@pytest.mark.parametrize("expect,elements", [
    ("form:quantity=3",
     [el("e1", "spinbutton", "Quantity", "2",
         attrs={"max": "3"})]),
    ("form:field:email=a@b.co",
     [el("e1", "textbox", "Email address", "")]),
    ("form:checkbox:terms=on",
     [el("e1", "checkbox", "Terms and conditions",
         attrs={"checked": "false"})]),
])
def test_gate_allows_exact_in_bounds(expect, elements):
    allow, _why, _status = gate(expect, elements)
    assert allow is True


# -- secret gate spellings ------------------------------------------

@pytest.mark.parametrize("action,target,aria,expect", [
    ("type", "mpin", "", ""),
    ("type", "tpin", "", ""),
    ("type", "cvv2", "", ""),
    ("type", "cvc2", "", ""),
    ("type", "expiry", "", ""),
    ("type", "credit card", "", ""),
    ("type", "account number", "", ""),
    ("type", "secret key", "", ""),
    ("type", "api key", "", ""),
    ("type", "access token", "", ""),
    ("type", "recovery code", "", ""),
    ("type", "backup code", "", ""),
    ("type", "auth code", "", ""),
    ("type", "login code", "", ""),
    ("type", "totp", "", ""),
    ("type", "2fa", "", ""),
    ("type", "पासवर्ड", "", ""),
    ("type", "ओटीपी", "", ""),
    ("type", "field", "", "form:field:password=x"),
    ("type", "field", "", "form:field:otp=123456"),
    ("click", "Confirm PIN", "", ""),
    ("click", "Verify code", "", ""),
    ("click", "Submit CVV", "", ""),
    ("key", "ctrl+v", "mpin", ""),
])
def test_secret_gate_every_spelling(action, target, aria,
                                    expect):
    step = RoutineStep(action, target, aria_label=aria,
                       expect=expect)
    assert _secret_form_target(step) is True


@pytest.mark.parametrize("target", [
    "pin code", "postal pin", "pincode", "search query",
    "email", "city",
])
def test_postal_pin_and_plain_fields_not_secret(target):
    step = RoutineStep("type", target, text="411001")
    assert _secret_form_target(step) is False


@pytest.mark.parametrize("expect,want", [
    ("form:field:quantity=3", True),
    ("form:field:discount=50", True),
    ("form:checkbox:terms=on", True),
    ("form:checkbox:newsletter=on", False),
    ("form:field:email=a@b.co", False),
])
def test_consequential_form_steps(expect, want):
    step = RoutineStep("type", "x", expect=expect)
    assert _consequential_form_step(step) is want


# -- date/time Devanagari + meridiem --------------------------------

@pytest.mark.parametrize("raw,iso", [
    ("15 अगस्त 2027", "2027-08-15"),
    ("१५ अगस्त २०२७", "2027-08-15"),
    ("15 ऑगस्ट 2027", "2027-08-15"),
    ("१५ जानेवारी २०२७", "2027-01-15"),
    ("15 जनवरी 2027", "2027-01-15"),
])
def test_devanagari_month_dates(raw, iso):
    assert parse_form_date(raw) == (iso, "ok")


@pytest.mark.parametrize("raw,want", [
    ("7pm", ("19:00", "ok")),
    ("7 pm", ("19:00", "ok")),
    ("shaam 7:30", ("19:30", "ok")),
    ("subah 7:30", ("07:30", "ok")),
    ("शाम 7:30", ("19:30", "ok")),
    ("सकाळ ७:३०", ("07:30", "ok")),
    ("19:30:00", ("19:30", "ok")),
    ("19:30:45", (None, "invalid")),
    ("7:30 baje", (None, "ambiguous_meridiem")),
])
def test_time_meridiem_shapes(raw, want):
    assert parse_form_time(raw) == want


# -- planner: option identity / quantifier scope --------------------

@pytest.mark.parametrize("text", [
    "select the second option from the dropdown",
    "choose any option from the dropdown",
    "radio me dusra option select karo",
    "pehla radio select karo",
    "sab checkbox uncheck karo",
    "sab field clear karo",
    "clear all fields",
    "uncheck all checkboxes",
    "autofill password karo",
    "address autofill karo",
    "type hello twice",
    "hello do baar likho",
    "type karke save karo hello",
    "save karo aur hello likho",
    "kal form submit karna",
    "agar sab sahi hai to form submit karo",
    "mummy ne kaha form submit karo",
    "form submit mat karo",
])
def test_ordinal_quantifier_deferred_reported_decline(text):
    no_plan(text)


@pytest.mark.parametrize("text,field,option", [
    ("select Thane from the city dropdown", "city", "Thane"),
    ("choose Thane in the city dropdown", "city", "Thane"),
    ("city dropdown se Thane chuno", "city", "Thane"),
    ("shahar dropdown madhun Thane nivda", "shahar", "Thane"),
    ("select Maharashtra from the state dropdown",
     "state", "Maharashtra"),
])
def test_named_dropdown_field_exact_option(text, field, option):
    ss = steps(text)
    assert ss[0].action == "click"
    assert ss[0].target.lower() == field
    assert ss[-1].target == option
    assert ss[-1].expect == f"form:option={option}"


def test_two_checkboxes_are_two_steps():
    ss = steps("terms aur newsletter checkbox tick karo")
    expects = [s.expect for s in ss]
    assert expects == ["form:checkbox:terms=on",
                       "form:checkbox:newsletter=on"]


@pytest.mark.parametrize("text,expect", [
    ("set the date to 15 August 2027", "form:date=2027-08-15"),
    ("date ko 15 august 2027 set karo", "form:date=2027-08-15"),
    ("15 august 2027 ko date set karo", "form:date=2027-08-15"),
    ("15 अगस्त 2027 date select karo", "form:date=2027-08-15"),
    ("set time to 7 pm", "form:time=19:00"),
    ("time shaam 7:30 set karo", "form:time=19:30"),
    ("slider pachas karo", "form:slider=50"),
    ("quantity 3 pieces karo", "form:quantity=3"),
    ("3 quantity karo", "form:quantity=3"),
])
def test_form_planner_more_shapes(text, expect):
    assert steps(text)[-1].expect == expect


def test_birth_date_field_identity_kept():
    ss = steps("birth date 15 august 2009 daal do")
    assert ss[-1].expect == "form:date=2009-08-15"
    assert "birth" in ss[-1].target.lower()


# -- planner: compound submit / multi-field -------------------------

@pytest.mark.parametrize("text", [
    "tick the agree checkbox and submit the form",
    "terms checkbox tick karke form submit karo",
    "upload resume.pdf and submit the form",
    "resume.pdf upload karke submit karo",
    "select Male radio button and submit",
])
def test_form_compound_submit_exact_steps(text):
    ss = steps(text)
    assert ss[-1].expect == "form:submitted"
    assert len(ss) >= 2


def test_fill_and_submit_value_not_swallowed():
    text = "fill email field with test@example.com and submit"
    ss = steps(text)
    assert typed(text) == ["test@example.com"]
    assert ss[-1].expect == "form:submitted"


def test_fill_name_and_submit_form_value_exact():
    text = ("fill the name field with Aarav Sharma "
            "and submit the form")
    assert typed(text) == ["Aarav Sharma"]
    assert steps(text)[-1].expect == "form:submitted"


@pytest.mark.parametrize("text,want", [
    ("fill name with Aarav and city with Thane",
     ["Aarav", "Thane"]),
    ("name me Aarav aur city me Thane likho",
     ["Aarav", "Thane"]),
])
def test_multi_field_fill_exact_values(text, want):
    ss = steps(text)
    assert typed(text) == want
    assert [s.expect for s in ss if s.action == "type"] == [
        "form:field:name=Aarav", "form:field:city=Thane"]


# -- planner: typed literal / instruction tails ---------------------

@pytest.mark.parametrize("text,want", [
    ("type hello 🙏🎉 exactly", "hello 🙏🎉"),
    ("type hello exactly as written", "hello"),
    ("type hello only, nothing else", "hello"),
    ("only type hello", "hello"),
    ("sirf hello likho", "hello"),
    ("bas hello likho", "hello"),
    ("type hello in caps", "HELLO"),
    ("type HELLO in small letters", "hello"),
    ("hello bade aksharon me likho", "HELLO"),
    ("hello chhote aksharon me likho", "hello"),
    ("type 1,00,000 rupees exactly", "1,00,000 rupees"),
])
def test_type_instruction_tails_not_typed(text, want):
    assert typed(text) == [want]


@pytest.mark.parametrize("text,want_keys", [
    ("select next word", ["ctrl+shift+right"]),
    ("agla word select karo", ["ctrl+shift+right"]),
    ("select previous word", ["ctrl+shift+left"]),
    ("pichla word select karo", ["ctrl+shift+left"]),
    ("move cursor up", ["up"]),
    ("ek line neeche jao", ["down"]),
])
def test_cursor_word_line_shapes(text, want_keys):
    assert keys(text) == want_keys
    assert typed(text) == []


def test_go_to_line_exact_number():
    text = "go to line 5 in the document"
    assert keys(text) == ["ctrl+g", "enter"]
    assert typed(text) == ["5"]


@pytest.mark.parametrize("text", [
    "save as notes.txt but do not overwrite",
    "save as notes.txt without overwriting",
    "save as notes.txt and do not close",
])
def test_save_as_constraint_tail_not_filename(text):
    assert typed(text) == ["notes.txt"]
    assert not any(s.action == "click" and s.target == "Yes"
                   for s in steps(text))


# -- dialogs / dirty marker -----------------------------------------

def test_otp_dialog_under_submit_goal_is_human():
    snap = DialogSnapshot(
        title="OTP", texts=["Enter the 6-digit OTP"],
        buttons=["Verify", "Cancel"])
    d = classify_dialog(snap, goal="submit the form")
    assert d.action == "human"


@pytest.mark.parametrize("goal,button", [
    ("save karke band karo", "save"),
    ("bina save kiye band karo", "don't save"),
    ("changes rakho save mat karo", "cancel"),
])
def test_save_dialog_choices_exact(goal, button):
    snap = DialogSnapshot(
        title="Notepad",
        texts=["Do you want to save changes to notes.txt?"],
        buttons=["Save", "Don't Save", "Cancel"])
    d = classify_dialog(snap, goal=goal, purpose="close")
    assert d.action == "click" and d.button == button


@pytest.mark.parametrize("text,want", [
    ("hello mat likho lekin world likho", ["world"]),
    ("alpha likho nayi line beta likho", ["alpha", "beta"]),
])
def test_negation_and_newline_compound_exact(text, want):
    assert typed(text) == want


def test_select_last_word_and_occurrence_count():
    assert keys("select last word") == [
        "ctrl+end", "ctrl+shift+left"]
    text = "hello document me kitni baar hai"
    assert typed(text) == ["hello"]
    assert "ctrl+f" in keys(text)
    assert any(s.action == "read" for s in steps(text))


def test_save_trailing_asterisk_dirty_not_saved():
    same = Observation(
        "desktop", "notes.txt* - Notepad", "",
        (el("e1", "textbox", "editor", "hi"),), "hi")
    ok, _why = HumanOperator._verify(
        RoutineStep("key", "ctrl+s"), same, same, "key sent")
    assert ok is False
