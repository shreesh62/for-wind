"""crazy260 forms/textedit round 9 (VM only, fakes).

Beyond rounds 1-8: salary/income/caste/religion/height/
weight/disability/MICR/ESIC/PF/credit-score/bank-balance/
ration-card and Devanagari income/pay/caste/religion/
height/employee secret identities typed as values,
unless/demo/testing conditional frames and only/fakta
scope words typed into values, multiword field identity
(mother's/spouse/nominee name, correspondence/temporary
address, native place, place of birth, school/college/
course/branch/district/village/taluka name, nearest
station, mother tongue, marital status, Devanagari
school-name) leaking as generic typing, Hindi/Devanagari
append (jod do / जोडा / shevti joda) and wipe clear,
dropdown-madhun/list/options and radio-in-field identity,
Hindi tick-lagao/ko-tick and upload lagao/dalo/jodo plus
Devanagari upload, consent identities (bluetooth/
clipboard/accessibility/admin/install/screen-recording/
NFC/VPN/health/track-activity) and enable/grant ticks
planned as routine checkboxes, compound share/allow/
transfer/call/book/order/install tails typed into a
value and submit-then-fill Marathi typed as content,
inventory queries (optional/disabled/readonly/dropdowns/
options/required?/empty?/multiword placeholder/required
count), readiness (age/CGPA/marks-over-total/end-time/
past-expiry/joining-before-birth/website/height/weight/
negative salary, real selected_text beside a coded
value), validation wording (too-many-characters,
character-limit, future-date, unsupported-format,
accept-terms, OTP-incorrect, username-taken, format-
wrong, minimum-characters, Devanagari terms/already-
submitted), gate (backup-email/phone-number/age/CGPA
formats, wallet/backup-codes/auth/cookies/session/.git
uploads), receipts (form-has-been-sent, Devanagari
reached/registration-complete/accepted), dialog human
lanes (admin/health/fingerprint/auto-debit), and
executor silent-extra (fill that moved to step 2, sent
the form, or surfaced pay-now).  General rules unchanged:
exact identity, instruction words are never content,
conditional/demo is not a now command, consent/secret
are human or confirm lanes, append never overwrites.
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
    ("fill salary with 50000", "50000"),
    ("fill annual income with 600000", "600000"),
    ("fill income with 600000", "600000"),
    ("fill micr code with 400240001", "400240001"),
    ("fill esic number with 123456", "123456"),
    ("fill pf number with MH12345", "MH12345"),
    ("fill provident fund number with MH12345", "MH12345"),
    ("fill credit score with 750", "750"),
    ("fill bank balance with 10000", "10000"),
    ("fill caste with Example", "Example"),
    ("fill religion with Example", "Example"),
    ("fill height with 170", "170"),
    ("fill weight with 60", "60"),
    ("fill disability status with none", "none"),
    ("salary madhe 50000 liha", "50000"),
    ("utpanna madhe 600000 liha", "600000"),
    ("pagar madhe 50000 liha", "50000"),
    ("tankhwah mein 50000 likho", "50000"),
    ("उत्पन्न मध्ये 600000 लिहा", "600000"),
    ("पगार मध्ये 50000 लिहा", "50000"),
    ("जात मध्ये Example लिहा", "Example"),
    ("धर्म मध्ये Example लिहा", "Example"),
    ("उंची मध्ये 170 लिहा", "170"),
    ("वजन मध्ये 60 लिहा", "60"),
    ("कर्मचारी क्रमांक मध्ये E123 लिहा", "E123"),
])
def test_secret_round9_never_typed(text, secret):
    p = plan(text)
    blob = str(p.steps if p else [])
    assert secret not in blob, (text, blob)
    assert p is None or not p.steps, (text, p.steps)


@pytest.mark.parametrize("target", [
    "salary", "annual income", "income", "micr code",
    "esic number", "pf number", "provident fund number",
    "credit score", "bank balance", "caste", "religion",
    "height", "weight", "disability status",
    "ration card number", "उत्पन्न", "पगार", "जात",
    "धर्म", "उंची", "वजन", "कर्मचारी क्रमांक",
])
def test_secret_identity_round9(target):
    step = RoutineStep("type", target, text="x")
    assert _secret_form_target(step) is True


@pytest.mark.parametrize("target", [
    "pin code", "school name", "district name",
    "place of birth", "mother tongue", "marital status",
    "course name", "gst rate",
])
def test_public_neighbours_round9_not_secret(target):
    step = RoutineStep("type", target, text="x")
    assert _secret_form_target(step) is False


# -- conditional / demo / only-scope frames --------------------------

@pytest.mark.parametrize("text", [
    "fill city with Pune unless already filled",
    "fill city with Pune unless it is already filled",
    "demo sathi city madhe Pune liha",
    "fill city with Pune for demo",
    "fill city with Pune for testing",
    "testing sathi city madhe Pune liha",
    "agar form khula ho to city mein Pune bharo",
    "jab form khule tab city mein Pune bharna",
])
def test_conditional_demo_inert_round9(text):
    no_plan(text)


@pytest.mark.parametrize("text", [
    "fill only city with Pune",
    "only fill city with Pune",
    "fill city with Pune only",
    "fakta city madhe Pune liha",
])
def test_only_scope_fill_exact(text):
    ss = steps(text)
    assert typed(text) == ["Pune"]
    assert ss[-1].expect == "form:field:city=Pune"


@pytest.mark.parametrize("text", [
    "only clear city",
    "clear city only",
    "city fakta rikama kara",
])
def test_only_scope_clear_exact(text):
    ss = steps(text)
    assert ss[-1].expect == "form:field:city="
    assert typed(text) == []


# -- multiword field identity exact ----------------------------------

@pytest.mark.parametrize("text,field,value", [
    ("fill mother's name with Kanchan",
     "mother's name", "Kanchan"),
    ("mother's name madhe Kanchan liha",
     "mother's name", "Kanchan"),
    ("fill spouse name with Example", "spouse name", "Example"),
    ("fill nominee name with Example",
     "nominee name", "Example"),
    ("fill correspondence address with Thane",
     "correspondence address", "Thane"),
    ("correspondence address madhe Thane liha",
     "correspondence address", "Thane"),
    ("fill temporary address with Thane",
     "temporary address", "Thane"),
    ("fill native place with Satara", "native place", "Satara"),
    ("fill place of birth with Thane",
     "place of birth", "Thane"),
    ("place of birth madhe Thane liha",
     "place of birth", "Thane"),
    ("fill school name with DAV", "school name", "DAV"),
    ("fill college name with SRJC", "college name", "SRJC"),
    ("fill course name with Electronics",
     "course name", "Electronics"),
    ("fill branch name with Electrical",
     "branch name", "Electrical"),
    ("fill district name with Thane", "district name", "Thane"),
    ("fill village name with Example",
     "village name", "Example"),
    ("fill taluka name with Example", "taluka name", "Example"),
    ("fill nearest station with Thane",
     "nearest station", "Thane"),
    ("fill mother tongue with Marathi",
     "mother tongue", "Marathi"),
    ("fill marital status with single",
     "marital status", "single"),
    ("शाळेचे नाव मध्ये DAV लिहा", "शाळेचे नाव", "DAV"),
])
def test_field_identity_round9(text, field, value):
    ss = steps(text)
    assert typed(text) == [value]
    assert ss[-1].target == field
    assert ss[-1].expect == f"form:field:{field}={value}"


# -- append / overwrite / clear semantics ----------------------------

@pytest.mark.parametrize("text", [
    "city mein Pune jod do",
    "शहरामध्ये पुणे जोडा",
    "city chya shevti Pune joda",
])
def test_append_round9_never_overwrites(text):
    ss = steps(text)
    assert "ctrl+a" not in keys(text)
    assert ss[-1].expect.startswith("form:field_append:")
    assert ss[-1].expect.endswith("=Pune") or \
        ss[-1].expect.endswith("=पुणे")


@pytest.mark.parametrize("text", [
    "prepend Pune to city",
    "city chya suruvatila Pune joda",
])
def test_prepend_never_append_or_overwrite(text):
    no_plan(text)


def test_wipe_clear_exact():
    ss = steps("wipe city field")
    assert ss[-1].expect == "form:field:city="
    assert typed("wipe city field") == []


@pytest.mark.parametrize("text,field,value", [
    ("clear correspondence address",
     "correspondence address", None),
    ("append Thane to correspondence address",
     "correspondence address", "Thane"),
    ("overwrite correspondence address with Thane",
     "correspondence address", "Thane"),
])
def test_multiword_clear_append_overwrite(text, field, value):
    ss = steps(text)
    if value is None:
        assert ss[-1].expect == f"form:field:{field}="
    elif text.startswith("append"):
        assert ss[-1].expect == \
            f"form:field_append:{field}={value}"
        assert "ctrl+a" not in keys(text)
    else:
        assert ss[-1].expect == f"form:field:{field}={value}"
        assert "ctrl+a" in keys(text)


# -- dropdown / radio / checkbox / upload identity -------------------

@pytest.mark.parametrize("text,field,option", [
    ("city dropdown madhun Pune select kara", "city", "Pune"),
    ("Pune select kara city dropdown madhun", "city", "Pune"),
    ("dropdown madhun Pune nivda city sathi", "city", "Pune"),
    ("select Pune from city list", "city", "Pune"),
    ("choose Pune from city options", "city", "Pune"),
    ("city list madhun Pune nivda", "city", "Pune"),
])
def test_dropdown_round9_exact(text, field, option):
    ss = steps(text)
    assert ss[0].target.lower() == field
    assert ss[-1].expect.lower() == f"form:option={option.lower()}"
    assert typed(text) == []


@pytest.mark.parametrize("text", [
    "gender madhe male radio nivda",
    "gender madhe male radio button nivda",
    "male radio nivda gender madhe",
])
def test_radio_in_field_exact(text):
    ss = steps(text)
    assert ss[-1].expect.lower() == "form:radio=male"
    assert typed(text) == []


@pytest.mark.parametrize("text,expect", [
    ("newsletter par tick lagao",
     "form:checkbox:newsletter=on"),
    ("newsletter tick lagao", "form:checkbox:newsletter=on"),
    ("newsletter ko tick karo", "form:checkbox:newsletter=on"),
    ("newsletter se tick hatao",
     "form:checkbox:newsletter=off"),
])
def test_checkbox_hindi_round9_exact(text, expect):
    assert steps(text)[-1].expect == expect


@pytest.mark.parametrize("text,target", [
    ("documents mein resume.pdf lagao", "documents"),
    ("documents mein resume.pdf dalo", "documents"),
    ("documents mein resume.pdf jodo", "documents"),
    ("documents madhe resume.pdf joda", "documents"),
    ("दस्तऐवजांमध्ये resume.pdf अपलोड करा", "दस्तऐवज"),
    ("दस्तऐवज मध्ये resume.pdf अपलोड करा", "दस्तऐवज"),
    ("दस्तऐवजांमध्ये resume.pdf जोडा", "दस्तऐवज"),
])
def test_upload_round9_identity(text, target):
    ss = steps(text)
    assert ss[-1].expect == "form:upload=resume.pdf"
    assert ss[-1].target == target


@pytest.mark.parametrize("text,expect", [
    ("agla page kholo form mein", "form:page=next"),
    ("form mein agla page kholo", "form:page=next"),
    ("form madhe pudcha page ughda", "form:page=next"),
    ("pichla page kholo form mein", "form:page=back"),
])
def test_page_round9_exact(text, expect):
    ss = steps(text)
    assert ss[-1].expect == expect
    assert "alt+right" not in keys(text)
    assert "alt+left" not in keys(text)


# -- consent identity / human lane -----------------------------------

@pytest.mark.parametrize("field,want", [
    ("allow bluetooth", True),
    ("allow clipboard", True),
    ("allow accessibility", True),
    ("grant admin rights", True),
    ("allow install unknown apps", True),
    ("allow screen recording", True),
    ("allow nfc", True),
    ("allow vpn", True),
    ("allow health data", True),
    ("track my activity", True),
    ("newsletter", False),
    ("remember me", False),
    ("track order", False),
])
def test_consent_identity_round9(field, want):
    step = RoutineStep(
        "click", field, expect=f"form:checkbox:{field}=on")
    assert _consequential_form_step(step) is want


@pytest.mark.parametrize("text", [
    "allow bluetooth tick kara",
    "share health data tick kara",
    "allow clipboard tick kara",
    "allow accessibility tick kara",
    "grant admin rights tick kara",
    "allow install unknown apps tick kara",
    "allow screen recording tick kara",
    "enable notifications tick kara",
    "enable auto debit tick kara",
    "स्थान परवानगी द्या",
    "संपर्क परवानगी द्या",
])
def test_consent_accept_human_round9(text):
    no_plan(text)


# -- compound tails inert / order ------------------------------------

@pytest.mark.parametrize("text", [
    "fill city with Pune and share my location",
    "fill city with Pune and allow contacts",
    "fill city with Pune and transfer money",
    "fill city with Pune and call mom",
    "fill city with Pune and book a ticket",
    "fill city with Pune and order food",
    "fill city with Pune and install chrome",
    "fill city with Pune and state not Maharashtra",
    "form jama kara ani city madhe Pune liha",
    "submit the form and fill city with Pune",
    "upload resume.pdf and pay now",
    "save draft and delete account",
])
def test_compound_tail_inert_round9(text):
    no_plan(text)


def test_fill_submit_order_still_exact():
    text = "city madhe Pune liha ani form jama kara"
    ss = steps(text)
    assert typed(text) == ["Pune"]
    assert ss[-1].expect == "form:submitted"


# -- inventory / placeholder / required queries read back ------------

@pytest.mark.parametrize("text", [
    "which fields are optional",
    "which fields are optional in the form",
    "konte field optional ahet",
    "form madhe konte fields optional ahet",
    "which fields are disabled",
    "which fields are readonly",
    "list all dropdowns in the form",
    "form madhe konte dropdown ahet",
    "how many dropdowns are in the form",
    "what options are in city dropdown",
    "what are the options in the city dropdown",
    "city dropdown madhe konte options ahet",
    "city dropdown options kay ahet",
    "is city required",
    "is the city field required",
    "city required ahe ka",
    "city field required ahe ka",
    "is city empty",
    "city rikama ahe ka",
    "शहर आवश्यक आहे का",
    "शहरामध्ये पर्याय काय आहेत",
    "what is placeholder of backup email",
    "backup email cha placeholder kay ahe",
    "how many required fields are there",
    "form madhe kiti required fields ahet",
])
def test_form_queries_round9_read_back(text):
    ss = steps(text)
    assert any(s.action == "read" for s in ss)
    assert typed(text) == []
    assert not any(s.action == "click" for s in ss)


# -- readiness ---------------------------------------------------------

@pytest.mark.parametrize("label,value", [
    ("Age", "-5"), ("Age", "150"), ("Age", "abc"),
    ("CGPA", "11"), ("CGPA", "-1"),
    ("Website", "notaurl"), ("Height", "0"),
    ("Weight", "-1"), ("Salary", "-100"),
])
def test_readiness_label_bounds_not_ready(label, value):
    elements = [el("e1", "textbox", label, value,
                   attrs={"required": "true"})]
    assert submit_readiness(obs(elements)) == "not_ready"


@pytest.mark.parametrize("label,value", [
    ("Age", "21"), ("CGPA", "9.5"),
    ("Website", "https://example.com"),
    ("Height", "170"), ("Weight", "60"),
    ("Salary", "50000"),
])
def test_readiness_label_bounds_ready(label, value):
    elements = [el("e1", "textbox", label, value,
                   attrs={"required": "true"})]
    assert submit_readiness(obs(elements)) == "ready"


def test_readiness_marks_over_total_not_ready():
    elements = [
        el("e1", "textbox", "Marks obtained", "120",
           attrs={"required": "true"}),
        el("e2", "textbox", "Total marks", "100",
           attrs={"required": "true"})]
    assert submit_readiness(obs(elements)) == "not_ready"
    elements[0] = el("e1", "textbox", "Marks obtained", "80",
                     attrs={"required": "true"})
    assert submit_readiness(obs(elements)) == "ready"


def test_readiness_end_time_before_start_not_ready():
    elements = [
        el("e1", "input", "Start time", "10:00",
           attrs={"required": "true", "type": "time"}),
        el("e2", "input", "End time", "09:00",
           attrs={"required": "true", "type": "time"})]
    assert submit_readiness(obs(elements)) == "not_ready"
    elements[1] = el("e2", "input", "End time", "11:00",
                     attrs={"required": "true", "type": "time"})
    assert submit_readiness(obs(elements)) == "ready"


def test_readiness_past_expiry_not_ready():
    elements = [el("e1", "input", "Expiry date", "2020-01-01",
                   attrs={"required": "true", "type": "date"})]
    assert submit_readiness(obs(elements)) == "not_ready"


def test_readiness_joining_before_birth_not_ready():
    elements = [
        el("e1", "input", "Date of birth", "2009-01-01",
           attrs={"required": "true", "type": "date"}),
        el("e2", "input", "Joining date", "2005-01-01",
           attrs={"required": "true", "type": "date"})]
    assert submit_readiness(obs(elements)) == "not_ready"


def test_readiness_selected_text_beside_code_ready():
    elements = [el("e1", "combobox", "City", "0",
                   attrs={"required": "true",
                          "type": "select-one",
                          "selected_text": "Pune"})]
    assert submit_readiness(obs(elements)) == "ready"


# -- validation wording ------------------------------------------------

@pytest.mark.parametrize("text", [
    "Too many characters",
    "Character limit exceeded",
    "Date cannot be in the future",
    "Unsupported format",
    "Please accept the terms",
    "OTP is incorrect",
    "This username is taken",
    "Email format is wrong",
    "Minimum 8 characters required",
    "कृपया अटी मान्य करा",
    "अर्ज आधीच सादर केला आहे",
])
def test_validation_wording_round9(text):
    assert validation_errors(obs([], text=text)), text


@pytest.mark.parametrize("text", [
    "Password must contain a number and a symbol",
    "Maximum 100 characters allowed",
    "Only letters are allowed",
    "Your session will expire soon",
    "At least one uppercase letter",
])
def test_healthy_hints_round9_not_errors(text):
    assert validation_errors(obs([], text=text)) == []


# -- receipts / verify ---------------------------------------------------

@pytest.mark.parametrize("text", [
    "Your form has been sent",
    "धन्यवाद, अर्ज पोहोचला",
    "नोंदणी पूर्ण झाली",
    "तुमचा अर्ज स्वीकारला आहे",
])
def test_receipts_round9_prove(text):
    ok, _ = verify_form_expect(
        "form:submitted", "", obs([], text=text))
    assert ok is True


@pytest.mark.parametrize("text", [
    "अर्ज पोहोचला नाही",
    "नोंदणी पूर्ण झाली नाही",
    "Your form has not been sent",
])
def test_receipt_opposite_veto_round9(text):
    ok, _ = verify_form_expect(
        "form:submitted", "", obs([], text=text))
    assert ok is False


# -- gate ----------------------------------------------------------------

@pytest.mark.parametrize("name", [
    "wallet.dat", "backup-codes.txt", "auth.json",
    "cookies.txt", "session.json", ".git/config",
])
def test_gate_secret_shaped_upload_round9(name):
    allow, _why, _st = gate(
        f"form:upload={name}",
        [el("e1", "input", "Documents",
            attrs={"type": "file"})],
        target="documents", text=name)
    assert allow is False


@pytest.mark.parametrize("expect,elements", [
    ("form:field:backup email=notanemail",
     [el("e1", "textbox", "Backup email")]),
    ("form:field:phone number=123",
     [el("e1", "textbox", "Phone number")]),
    ("form:field:age=-5", [el("e1", "textbox", "Age")]),
    ("form:field:age=150", [el("e1", "textbox", "Age")]),
    ("form:field:cgpa=11", [el("e1", "textbox", "CGPA")]),
])
def test_gate_format_round9_blocked(expect, elements):
    allow, _why, _st = gate(expect, elements)
    assert allow is False


@pytest.mark.parametrize("expect,elements", [
    ("form:field:backup email=a@b.com",
     [el("e1", "textbox", "Backup email")]),
    ("form:field:phone number=9876543210",
     [el("e1", "textbox", "Phone number")]),
    ("form:field:age=21", [el("e1", "textbox", "Age")]),
    ("form:field:cgpa=9.5", [el("e1", "textbox", "CGPA")]),
])
def test_gate_format_round9_allowed(expect, elements):
    allow, _why, _st = gate(expect, elements)
    assert allow is True


# -- dialogs human lane --------------------------------------------------

@pytest.mark.parametrize("title,texts,buttons,goal", [
    ("Confirm", ["Grant admin rights?"],
     ["Grant", "Cancel"], "submit the form"),
    ("Confirm", ["Share health data?"],
     ["Share", "Cancel"], "submit the form"),
    ("Verify", ["Use fingerprint to sign in?"],
     ["Use fingerprint", "Cancel"], "submit the form"),
    ("Confirm", ["Enable auto-debit mandate?"],
     ["Enable", "Cancel"], "submit the form"),
    ("Permission", ["Allow Bluetooth?"],
     ["Allow", "Block"], "fill city with Pune"),
    ("Permission", ["Allow clipboard access?"],
     ["Allow", "Block"], "fill city with Pune"),
])
def test_dialog_human_round9(title, texts, buttons, goal):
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
    "Step 2 of 3",
    "Your form has been sent",
    "धन्यवाद, अर्ज पोहोचला",
    "Pay now to continue",
])
def test_executor_fill_silent_extra_round9_not_claimed(after):
    site = Site([el("e1", "textbox", "City", "")], after)
    result = run(site, RoutineStep(
        "type", "city", text="Pune",
        expect="form:field:city=Pune"))
    assert not result.ok, result.detail
    assert site.actions == [("type", "City", "Pune")]


def test_executor_checkbox_pay_now_not_claimed():
    site = Site(
        [el("e1", "checkbox", "Newsletter", "",
            attrs={"type": "checkbox"})],
        "Pay now to continue",
        [el("e1", "checkbox", "Newsletter", "",
            attrs={"type": "checkbox", "checked": "true"})])
    result = run(site, RoutineStep(
        "click", "newsletter",
        expect="form:checkbox:newsletter=on"))
    assert not result.ok, result.detail


def test_executor_clean_fill_round9_still_passes():
    site = Site([el("e1", "textbox", "City", "")],
                "Step 1 of 3")
    result = run(site, RoutineStep(
        "type", "city", text="Pune",
        expect="form:field:city=Pune"))
    assert result.ok, result.detail
