"""crazy225 forms/textedit round 7 (VM only, fakes).

Beyond crazy188/206: multiword secret identities typed as
generic content (otp code / cvv number / card expiry / upi),
Devanagari verification/card identities, opposite-veto tails
(not X or Y, instead of, and-do-not-submit, don't press
submit, Mumbai nako, submit karu nako), deferred/maybe
frames typed as content, multiword field identity (phone
number, residential/permanent address, current city, janma
tarikh), multiword/Devanagari clear, untick shapes, choose-
in-field and Devanagari option, karun-taka/sadar submit and
Devanagari draft, named-field upload with taka, attachment
removal becoming a disk delete, Devanagari/Marathi read-back
queries, Marathi selection underline/cut/paste, find-next
typing "occurrence", undo kara, and compounds (two Marathi
fills, fill+pathva, checkbox+submit, upload+submit,
fill-then-submit opening an app named submit, aadhi/mag
sequence, draft+next).  Readiness: placeholder-equal value,
label-identity confirm mismatch.  Validation/receipts:
must-accept, session timed out, size-exceeded, Devanagari
required/wrong/too-large, has-been-received and milala
receipts with veto, masuda sathavla.  Gate: future birth
date.  Consent identity: marketing/promotional/sell-data/
personalized-ads.  Executor silent-extra: Next/Back that
also submitted was claimed clean.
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


# -- secret identities never typed, however spelled ------------------

@pytest.mark.parametrize("text,secret", [
    ("otp code madhe 123456 liha", "123456"),
    ("cvv number madhe 123 liha", "123"),
    ("card expiry madhe 12/28 liha", "12/28"),
    ("upi madhe 1234 liha", "1234"),
    ("fill otp code with 123456", "123456"),
    ("fill verification code with 123456", "123456"),
    ("fill security code with 123", "123"),
    ("fill card cvv with 123", "123"),
    ("fill expiry date with 12/28", "12/28"),
    ("fill upi pin with 1234", "1234"),
    ("fill mother maiden name with Shah", "Shah"),
    ("पडताळणी कोड मध्ये 123456 लिहा", "123456"),
    ("सुरक्षा कोड मध्ये 123 लिहा", "123"),
    ("कार्ड क्रमांक मध्ये 4111111111111111 लिहा",
     "4111111111111111"),
])
def test_secret_multiword_never_typed(text, secret):
    p = plan(text)
    blob = str(p.steps if p else [])
    assert secret not in blob, (text, blob)
    assert p is None or not p.steps, (text, p.steps)


@pytest.mark.parametrize("target", [
    "otp code", "verification code", "security code",
    "card cvv", "cvv number", "card expiry", "expiry date",
    "upi pin", "mother maiden name", "swift code",
    "पडताळणी कोड", "सुरक्षा कोड", "कार्ड क्रमांक",
])
def test_secret_identity_round7(target):
    step = RoutineStep("type", target, text="x")
    assert _secret_form_target(step) is True


@pytest.mark.parametrize("target", [
    "pin code", "postal code", "zip code", "country code",
    "area code",
])
def test_public_codes_still_not_secret(target):
    step = RoutineStep("type", target, text="411001")
    assert _secret_form_target(step) is False


# -- opposite veto / deferred / maybe never typed --------------------

@pytest.mark.parametrize("text", [
    "fill city with Pune not Mumbai or Nashik",
    "fill city with Pune instead of Mumbai",
    "fill city with Pune, Mumbai nako",
    "fill city with Pune and do not submit",
    "fill city with Pune but don't press submit",
    "city madhe Pune liha Mumbai nako",
    "city madhe Pune liha submit karu nako",
])
def test_fill_veto_tail_round7(text):
    ss = steps(text)
    assert typed(text) == ["Pune"]
    assert ss[-1].expect == "form:field:city=Pune"
    assert not any(s.expect == "form:submitted" for s in ss)


@pytest.mark.parametrize("text", [
    "udya city madhe Pune liha",
    "kadachit city madhe Pune liha",
    "fill city with Pune tomorrow",
    "tomorrow fill city with Pune",
    "maybe fill city with Pune",
    "nantar form submit kara",
    "form submit kara udya",
    "should i fill city with Pune",
    "he said submit the form",
    "tyane sangitle form submit kara",
    "for example submit the form",
])
def test_deferred_maybe_reported_inert(text):
    no_plan(text)


# -- field identity / clear ------------------------------------------

@pytest.mark.parametrize("text,field,value", [
    ("fill phone number with 9876543210",
     "phone number", "9876543210"),
    ("phone number madhe 9876543210 liha",
     "phone number", "9876543210"),
    ("fill residential address with Thane",
     "residential address", "Thane"),
    ("residential address madhe Thane liha",
     "residential address", "Thane"),
    ("fill permanent address with Thane",
     "permanent address", "Thane"),
    ("fill current city with Pune", "current city", "Pune"),
    ("current city madhe Pune liha", "current city", "Pune"),
    ("fill janma tarikh with 2009-01-01",
     "janma tarikh", "2009-01-01"),
    ("पत्त्यामध्ये ठाणे लिहा", "पत्ता", "ठाणे"),
])
def test_field_identity_round7(text, field, value):
    ss = steps(text)
    assert typed(text) == [value]
    assert ss[-1].target == field
    assert ss[-1].expect == f"form:field:{field}={value}"


@pytest.mark.parametrize("text,field", [
    ("clear first name", "first name"),
    ("first name clear kara", "first name"),
    ("clear email address", "email address"),
    ("clear pin code", "pin code"),
    ("city rikama kara", "city"),
    ("शहर रिकामा करा", "शहर"),
])
def test_clear_multiword_devanagari_exact(text, field):
    ss = steps(text)
    assert ss[-1].expect == f"form:field:{field}="
    assert typed(text) == []


@pytest.mark.parametrize("text", [
    "clear password", "password clear kara", "clear otp",
    "सर्व फील्ड रिकामे करा", "clear all fields",
])
def test_clear_secret_and_all_inert(text):
    no_plan(text)


# -- checkbox / option / submit / draft / upload ---------------------

@pytest.mark.parametrize("text,expect", [
    ("newsletter var tick kadha",
     "form:checkbox:newsletter=off"),
    ("terms checkbox untick kara",
     "form:checkbox:terms=off"),
    ("terms var tick kara", "form:checkbox:terms=on"),
    ("check the newsletter box",
     "form:checkbox:newsletter=on"),
    ("uncheck the newsletter box",
     "form:checkbox:newsletter=off"),
])
def test_checkbox_untick_round7(text, expect):
    assert steps(text)[-1].expect == expect


@pytest.mark.parametrize("text,field,option", [
    ("choose female in gender", "gender", "female"),
    ("select india in country", "country", "india"),
    ("choose india in country", "country", "india"),
    ("gender मध्ये female निवडा", "gender", "female"),
    ("country madhe india nivda", "country", "india"),
])
def test_choose_in_field_exact(text, field, option):
    ss = steps(text)
    assert ss[0].action == "click"
    assert ss[0].target.lower() == field
    assert ss[-1].expect.lower() == f"form:option={option}"
    assert typed(text) == []


@pytest.mark.parametrize("text", [
    "consent madhe yes nivda",
    "select yes for consent",
    "share my data tick kara",
    "location allow kara",
    "i am over 18 tick kara",
    "camera permission allow kara",
    "microphone allow kara",
    "accept cookies and submit",
    "allow location and submit the form",
])
def test_consent_accept_still_human(text):
    no_plan(text)


@pytest.mark.parametrize("text", [
    "form submit karun taka", "form jama karun taka",
    "araj sadar kara", "अर्ज सादर करा", "फॉर्म जमा करा",
])
def test_submit_round7_exact(text):
    ss = steps(text)
    assert ss[-1].action == "click"
    assert ss[-1].expect == "form:submitted"
    assert typed(text) == []


@pytest.mark.parametrize("text", [
    "मसुदा जतन करा", "masuda jatan kara",
])
def test_draft_devanagari_exact(text):
    ss = steps(text)
    assert ss[-1].expect == "form:draft=saved"
    assert typed(text) == []


@pytest.mark.parametrize("text", [
    "submit karu ka", "form jama karu nako",
    "draft save karu ka",
])
def test_submit_question_negation_inert(text):
    no_plan(text)


def test_upload_named_field_taka_exact():
    ss = steps("documents madhe resume.pdf taka")
    assert ss[-1].expect == "form:upload=resume.pdf"
    assert ss[-1].target == "documents"


@pytest.mark.parametrize("text", [
    "remove the attachment resume.pdf",
    "remove resume.pdf from the form",
    "form madhun resume.pdf kadha",
    "attachment resume.pdf kadha",
])
def test_remove_attachment_never_disk_delete(text):
    p = plan(text)
    assert p is None or not any(
        s.action == "delete_file" for s in p.steps), \
        (text, p.steps if p else None)
    no_plan(text)


@pytest.mark.parametrize("field,want", [
    ("marketing emails", True),
    ("promotional offers", True),
    ("sell my data", True),
    ("personalized ads", True),
    ("share my location", True),
    ("allow microphone", True),
    ("newsletter", False),
    ("remember me", False),
])
def test_consent_identity_round7(field, want):
    step = RoutineStep(
        "click", field, expect=f"form:checkbox:{field}=on")
    assert _consequential_form_step(step) is want


# -- queries / textedit ----------------------------------------------

@pytest.mark.parametrize("text", [
    "konta field rikama ahe form madhe",
    "form ready ahe ka submit karayla",
    "शहरामध्ये काय आहे",
    "फॉर्म भरला का",
    "किती फील्ड रिकामे आहेत",
    "form madhe email kay ahe",
])
def test_form_queries_round7_read_back(text):
    ss = steps(text)
    assert any(s.action == "read" for s in ss)
    assert typed(text) == []
    assert not any(s.action == "click" for s in ss)


@pytest.mark.parametrize("text,want", [
    ("nivadlele underline kara", ["ctrl+u"]),
    ("selected text la underline kara", ["ctrl+u"]),
    ("nivadlele cut kara", ["ctrl+x"]),
    ("nivadlele paste kara", ["ctrl+v"]),
    ("nivadlele copy kara", ["ctrl+c"]),
    ("undo kara", ["ctrl+z"]),
    ("mage ghya", ["ctrl+z"]),
])
def test_textedit_selection_round7(text, want):
    assert keys(text) == want
    assert typed(text) == []


@pytest.mark.parametrize("text,want", [
    ("find next occurrence", "enter"),
    ("find previous occurrence", "shift+enter"),
])
def test_find_next_never_types_occurrence(text, want):
    assert typed(text) == []
    assert want in keys(text)


# -- compounds --------------------------------------------------------

def test_two_marathi_fills_exact():
    text = ("city madhe Pune liha ani "
            "state madhe Maharashtra liha")
    ss = steps(text)
    assert typed(text) == ["Pune", "Maharashtra"]
    assert [s.expect for s in ss if s.action == "type"] == [
        "form:field:city=Pune",
        "form:field:state=Maharashtra"]


@pytest.mark.parametrize("text", [
    "city madhe Pune liha ani form pathva",
    "fill city with Pune, then submit",
    "aadhi city madhe Pune liha nantar form submit kara",
    "pehle city madhe Pune liha mag form jama kara",
])
def test_fill_submit_compound_round7(text):
    ss = steps(text)
    assert typed(text) == ["Pune"]
    assert ss[-1].expect == "form:submitted"
    assert not any(s.action == "open" for s in ss)


@pytest.mark.parametrize("text", [
    "check newsletter and submit the form",
    "newsletter tick kara ani form jama kara",
    "newsletter tick kara ani submit kara",
])
def test_checkbox_submit_compound_exact(text):
    ss = steps(text)
    assert any(
        s.expect == "form:checkbox:newsletter=on" for s in ss)
    assert ss[-1].expect == "form:submitted"


def test_upload_submit_compound_exact():
    text = "documents madhe resume.pdf upload kara ani form jama kara"
    ss = steps(text)
    assert any(s.expect == "form:upload=resume.pdf"
               for s in ss)
    assert ss[-1].expect == "form:submitted"


@pytest.mark.parametrize("text", [
    "save draft and go to next page",
    "draft save kara ani pudcha page ughda",
    "save draft ani pudhe ja",
])
def test_draft_next_compound_exact(text):
    ss = steps(text)
    expects = [s.expect for s in ss]
    assert "form:draft=saved" in expects
    assert expects[-1] == "form:page=next"
    assert "alt+right" not in keys(text)


# -- readiness / validation / receipts / gate -------------------------

def test_readiness_placeholder_equal_value_not_ready():
    elements = [el("e1", "textbox", "City", "Enter city",
                   attrs={"required": "true",
                          "placeholder": "Enter city"})]
    assert submit_readiness(obs(elements)) == "not_ready"


def test_readiness_real_value_beside_placeholder_ready():
    elements = [el("e1", "textbox", "City", "Pune",
                   attrs={"required": "true",
                          "placeholder": "Enter city"})]
    assert submit_readiness(obs(elements)) == "ready"


def test_readiness_confirm_mismatch_by_label_not_ready():
    elements = [
        el("e1", "textbox", "Password", "x",
           attrs={"required": "true"}),
        el("e2", "textbox", "Confirm password", "y",
           attrs={"required": "true"})]
    assert submit_readiness(obs(elements)) == "not_ready"


@pytest.mark.parametrize("text", [
    "You must accept the terms",
    "Session timed out",
    "Maximum file size exceeded",
    "हे फील्ड आवश्यक आहे",
    "ईमेल अचूक नाही",
    "फाइल खूप मोठी आहे",
    "Please fix the errors below",
])
def test_validation_wording_round7(text):
    assert validation_errors(obs([], text=text)), text


@pytest.mark.parametrize("text", [
    "No errors found", "0 errors found",
    "Maximum size is 2 MB", "Please select a city",
    "File uploaded successfully", "Password is strong",
])
def test_healthy_hints_round7_not_errors(text):
    assert validation_errors(obs([], text=text)) == []


@pytest.mark.parametrize("expect,text", [
    ("form:submitted", "Your application has been received"),
    ("form:submitted", "अर्ज मिळाला"),
    ("form:submitted", "फॉर्म मिळाला"),
    ("form:submitted", "धन्यवाद, अर्ज मिळाला आहे"),
    ("form:draft=saved", "मसुदा साठवला"),
])
def test_receipts_round7_prove(expect, text):
    ok, _ = verify_form_expect(expect, "", obs([], text=text))
    assert ok is True


@pytest.mark.parametrize("expect,text", [
    ("form:submitted", "Application not received"),
    ("form:submitted", "अर्ज मिळाला नाही"),
    ("form:draft=saved", "मसुदा साठवला नाही"),
])
def test_receipt_opposite_veto_round7(expect, text):
    ok, _ = verify_form_expect(expect, "", obs([], text=text))
    assert ok is False


@pytest.mark.parametrize("expect,elements", [
    ("form:date=2099-01-01",
     [el("e1", "input", "Date of birth", "",
         attrs={"type": "date"})]),
    ("form:field:date of birth=2099-01-01",
     [el("e1", "input", "Date of birth", "",
         attrs={"type": "date"})]),
    ("form:field:janma tarikh=2099-01-01",
     [el("e1", "input", "Janma tarikh", "",
         attrs={"type": "date"})]),
])
def test_gate_future_birth_blocked(expect, elements):
    allow, _why, _st = gate(expect, elements)
    assert allow is False


def test_gate_past_birth_allowed():
    allow, _why, _st = gate(
        "form:field:date of birth=2009-01-01",
        [el("e1", "input", "Date of birth", "",
            attrs={"type": "date"})])
    assert allow is True


# -- dialogs -----------------------------------------------------------

@pytest.mark.parametrize("title,texts,buttons,goal", [
    ("Permission", ["Allow microphone?"],
     ["Allow", "Block"], "fill city with Pune"),
    ("Verify", ["Enter OTP"], ["Verify", "Cancel"],
     "submit the form"),
    ("Confirm", ["Leave without saving?"],
     ["Leave", "Stay"], "submit the form"),
    ("Confirm",
     ["Submit application? This cannot be undone"],
     ["Submit", "Cancel"], "submit the form"),
])
def test_dialog_human_round7(title, texts, buttons, goal):
    snap = DialogSnapshot(title=title, texts=texts,
                          buttons=buttons)
    assert classify_dialog(snap, goal=goal).action == "human"


# -- executor silent-extra: page step that submits --------------------

class Site:
    name = "browser"

    def __init__(self, elements, after=""):
        self.elements = list(elements)
        self.text = "Form"
        self.actions = []
        self.after = after

    def observe(self):
        return obs(self.elements, self.text)

    def click(self, element):
        self.actions.append(("click", element.label))
        if self.after:
            self.text = self.after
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


@pytest.mark.parametrize("label,expect,after", [
    ("Next", "form:page=next",
     "Step 2 of 3. Form submitted successfully"),
    ("Back", "form:page=back",
     "Step 1 of 3. Form submitted successfully"),
])
def test_executor_page_that_submits_not_claimed(
        label, expect, after):
    site = Site([el("e1", "button", label, "")], after)
    result = run(site, RoutineStep(
        "click", label, expect=expect, exact=True))
    assert not result.ok, result.detail
    assert site.actions == [("click", label)]


@pytest.mark.parametrize("label,expect,after", [
    ("Next", "form:page=next", "Step 2 of 3"),
    ("Back", "form:page=back", "Step 1 of 3"),
])
def test_executor_clean_page_still_passes(label, expect, after):
    site = Site([el("e1", "button", label, "")], after)
    result = run(site, RoutineStep(
        "click", label, expect=expect, exact=True))
    assert result.ok, result.detail
