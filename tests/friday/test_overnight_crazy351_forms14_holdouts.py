"""crazy351 forms/textedit round 14 (VM only, fakes).

Beyond rounds 1-13: RTGS/mandate/DP/PPO/EPFO/PMJAY/PM-Kisan/
RC-book/CIBIL/ITR/TAN/DIN/LLPIN/IEC/e-way-bill/challan/stamp/
deed/khatauni/khasra/satbara/ferfar/mutation/land-record/CTS/
fire-NOC/UDID/DBT/UHID/OPD/IPD/genetic/HIV/mental-health secret
identities (roman demat-khata/atm-pin/satbara/ferfar/challan/
deed/cibil and Devanagari kar/satbara/ferfar/chalan/kharedikhat/
pension/rakta-ahaval/vima-policy shapes) beside public type/
status/code neighbours, whenever/sometime/next-week/in-future/
provisionally/tentatively/example-only/demo-only/fake/placeholder/
subject-to-confirmation/once-confirmed/on-approval conditional
frames, roman shakya/garaj/baad-mein/samay/ho-sake frames and
from-clipboard/previous/last/auto autofill lookalikes typed as
values, capjs/altcha captcha and marketing/promotional/whatsapp-
offers/auto-debit/standing-instruction/renew-automatically/trial-
convert/paid-plan/donate-monthly/recurring-donation consent ticks
planned routine, mandate/deed/pension/fuel/transmission type,
claim/report status, land type, school/course code, domicile
state, reference name/city, languages-known field identity and
roman palakache/naminee/vaivahik/patta/vahan/indhan shapes typed
as content, Hindi bio-mein-jodo append, name-ke-pehle-lagao
prepend misrouted to media, section/prefilled/already-filled/
error/ready/can-submit inventory queries with no read-back,
mage/pudhe page and form-masuda draft shapes, readiness/gate
bounds (annual/monthly income, family members, attempts, year
of passing, past expiry by label, malformed IFSC) and admission-
leaving/joining-relieving/manufacturing-expiry date pairs,
validation wording (cannot exceed, numbers-only/alphabets-
allowed, expiry passed, Devanagari under-age, roman ank/khali),
receipts (enrollment confirmed, Devanagari arj sadar kela /
avedan jama hua, roman form submit jhala, masuda jatan kela and
application-saved draft proof) with not-submitted/failed/rejected
vetoes, data-cy/data-qa/data-test/data-automation-id attribute
twins in gate/verify, otp-backup/gnupg credential uploads beside
public neighbours, auto-debit/cookie dialog grants, executor
silent-extra enrollment-confirmed/submit-jhala receipts, vault
exact-field twins and ambiguous-field needs_choice.
Vault injection stays exact-approval with no value in the
audit detail; captcha/2FA stay the human lane, never
bypassed.  General rules unchanged: exact identity,
instruction words are never content, conditional/demo is
not a now command, consent/secret/captcha are human or
confirm lanes, append never overwrites, prepend is never
append, negation scope is honoured.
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

SECRET14 = [
    "rtgs reference number", "ecs mandate number",
    "nach mandate id", "dp id", "ppo number",
    "epfo member id", "pmjay id", "pm kisan id",
    "rc book number", "cibil score",
    "itr acknowledgement number", "tan number",
    "din number", "llpin", "iec number",
    "eway bill number", "challan number",
    "e challan number", "stamp paper number",
    "power of attorney number", "sale deed number",
    "gift deed number", "lease deed number",
    "khatauni number", "khasra number",
    "satbara number", "ferfar number",
    "mutation number", "land record number",
    "cts number", "fire noc number", "udid number",
    "dbt id", "uhid number", "opd number",
    "ipd number", "genetic test report number",
    "hiv test report number",
    "mental health record number",
]


@pytest.mark.parametrize("field", SECRET14)
def test_secret_round14_never_typed(field):
    text = f"fill {field} with X123"
    p = plan(text)
    blob = str(p.steps if p else [])
    assert "X123" not in blob, (text, blob)
    assert p is None or not p.steps, (text, p.steps)
    step = RoutineStep("type", field, text="x")
    assert _secret_form_target(step) is True


@pytest.mark.parametrize("text,secret", [
    ("rtgs reference number madhe X123 liha", "X123"),
    ("demat khata number madhe X123 liha", "X123"),
    ("atm pin madhe X123 liha", "X123"),
    ("satbara number madhe X123 liha", "X123"),
    ("ferfar number madhe X123 liha", "X123"),
    ("challan number madhe X123 liha", "X123"),
    ("deed number madhe X123 liha", "X123"),
    ("cibil score madhe X123 liha", "X123"),
    ("कर विवरण क्रमांक मध्ये X123 लिहा", "X123"),
    ("सातबारा क्रमांक मध्ये X123 लिहा", "X123"),
    ("फेरफार क्रमांक मध्ये X123 लिहा", "X123"),
    ("चलन क्रमांक मध्ये X123 लिहा", "X123"),
    ("खरेदीखत क्रमांक मध्ये X123 लिहा", "X123"),
    ("पेन्शन क्रमांक मध्ये X123 लिहा", "X123"),
    ("रक्त अहवाल क्रमांक मध्ये X123 लिहा", "X123"),
    ("विमा पॉलिसी क्रमांक मध्ये X123 लिहा", "X123"),
])
def test_secret_roman_devanagari_round14(text, secret):
    p = plan(text)
    blob = str(p.steps if p else [])
    assert secret not in blob, (text, blob)
    assert p is None or not p.steps, (text, p.steps)
    field = text.split(" madhe ")[0].split(" मध्ये ")[0]
    step = RoutineStep("type", field, text="x")
    assert _secret_form_target(step) is True


@pytest.mark.parametrize("target", [
    "mandate type", "deed type", "challan type",
    "pension type", "claim status", "report status",
    "land type", "property type", "licence type",
    "certificate status", "application status",
    "payment status", "account status", "policy type",
    "loan type", "school code", "course code",
])
def test_public_neighbours_round14_not_secret(target):
    step = RoutineStep("type", target, text="x")
    assert _secret_form_target(step) is False


# -- conditional / autofill / negation -------------------------------

@pytest.mark.parametrize("text", [
    "fill city with Pune whenever",
    "fill city with Pune sometime",
    "fill city with Pune next week",
    "fill city with Pune in future",
    "fill city with Pune provisionally",
    "fill city with Pune tentatively",
    "fill city with Pune example only",
    "fill city with Pune demo only",
    "fill city with Pune fake data",
    "fill city with Pune placeholder value",
    "fill city with Pune subject to confirmation",
    "fill city with Pune once confirmed",
    "fill city with Pune on approval",
    "shakya asel tar city madhe Pune liha",
    "garaj asel tar city madhe Pune liha",
    "baad mein city mein Pune likho",
    "samay mile to city mein Pune likho",
    "ho sake to city mein Pune likho",
    "fill city with city from clipboard",
    "fill name with name from clipboard",
    "fill city with previous city",
    "fill city with last city",
    "fill city with auto city",
    # Deferred frames already inert (pinned neighbours).
    "fill city with Pune when ready",
    "fill city with Pune if possible",
    "udya city madhe Pune liha",
    "autofill city",
])
def test_conditional_autofill_round14_inert(text):
    no_plan(text)


@pytest.mark.parametrize("text", [
    "fill city with Pune without submitting",
    "fill city with Pune no submit",
    "city mein Pune likho submit mat karo",
    # Veto tails already honoured (pinned neighbours).
    "fill city with Pune but never submit",
    "fill city with Pune not Nashik",
])
def test_negation_scope_round14_fill_only(text):
    ss = steps(text)
    assert typed(text) == ["Pune"]
    assert not any(s.expect == "form:submitted" for s in ss)


# -- captcha / consent human lane ------------------------------------

@pytest.mark.parametrize("text", [
    "capjs tick kara",
    "altcha tick kara",
    "marketing emails tick kara",
    "promotional messages tick kara",
    "whatsapp offers tick kara",
    "auto debit tick kara",
    "standing instruction tick kara",
    "emi auto debit tick kara",
    "renew automatically tick kara",
    "trial convert tick kara",
    "paid plan tick kara",
    "donate monthly tick kara",
    "recurring donation tick kara",
    # Captcha family already human (pinned neighbours).
    "hcaptcha tick kara",
    "i am not a robot tick kara",
    "allow cookies tick kara",
])
def test_captcha_consent_round14_human(text):
    no_plan(text)


@pytest.mark.parametrize("field,want", [
    ("capjs", True),
    ("altcha", True),
    ("whatsapp offers", True),
    ("standing instruction", True),
    ("renew automatically", True),
    ("trial convert", True),
    ("paid plan", True),
    ("donate monthly", True),
    ("recurring donation", True),
    ("exam alerts", False),
    ("newsletter", False),
])
def test_consent_identity_round14(field, want):
    step = RoutineStep(
        "click", field, expect=f"form:checkbox:{field}=on")
    assert _consequential_form_step(step) is want


# -- field identity exact ----------------------------------------------

@pytest.mark.parametrize("text,field,value", [
    ("fill mandate type with Nach", "mandate type", "Nach"),
    ("fill deed type with Sale", "deed type", "Sale"),
    ("fill pension type with OldAge",
     "pension type", "OldAge"),
    ("fill claim status with Pending",
     "claim status", "Pending"),
    ("fill report status with Ready",
     "report status", "Ready"),
    ("fill land type with Agricultural",
     "land type", "Agricultural"),
    ("fill challan type with Traffic",
     "challan type", "Traffic"),
    ("fill certificate status with Issued",
     "certificate status", "Issued"),
    ("fill application status with Pending",
     "application status", "Pending"),
    ("fill school code with Example",
     "school code", "Example"),
    ("fill course code with Example",
     "course code", "Example"),
    ("fill domicile state with Maharashtra",
     "domicile state", "Maharashtra"),
    ("fill reference name with Example",
     "reference name", "Example"),
    ("fill reference city with Pune",
     "reference city", "Pune"),
    ("fill languages known with Marathi",
     "languages known", "Marathi"),
    ("fill fuel type with Petrol", "fuel type", "Petrol"),
    ("fill transmission type with Manual",
     "transmission type", "Manual"),
    # Compound fields already exact (pinned neighbours).
    ("fill guardian name with Example",
     "guardian name", "Example"),
    ("fill nominee relation with Mother",
     "nominee relation", "Mother"),
    ("fill mother tongue with Marathi",
     "mother tongue", "Marathi"),
    ("palakache nav madhe Example liha",
     "palakache nav", "Example"),
    ("naminee che nav madhe Example liha",
     "naminee che nav", "Example"),
    ("vaivahik sthiti madhe Single liha",
     "vaivahik sthiti", "Single"),
    ("kayamcha patta madhe Satara liha",
     "kayamcha patta", "Satara"),
    ("sadhyacha patta madhe Thane liha",
     "sadhyacha patta", "Thane"),
    ("karyalayacha patta madhe Mumbai liha",
     "karyalayacha patta", "Mumbai"),
    ("shalecha patta madhe Thane liha",
     "shalecha patta", "Thane"),
    ("vahan prakar madhe Car liha",
     "vahan prakar", "Car"),
    ("indhan prakar madhe Petrol liha",
     "indhan prakar", "Petrol"),
])
def test_field_identity_round14(text, field, value):
    ss = steps(text)
    assert typed(text) == [value]
    assert ss[-1].target == field
    assert ss[-1].expect == f"form:field:{field}={value}"


# -- append / prepend / replace ----------------------------------------

@pytest.mark.parametrize("text,field,value", [
    ("bio mein Pune jodo", "bio", "Pune"),
    # Quoted appends already exact (pinned neighbours).
    ('append "hello; world: test" to remarks',
     "remarks", "hello; world: test"),
    ("append 'x, y' to bio", "bio", "x, y"),
    ("bio madhe Pune joda", "bio", "Pune"),
])
def test_append_round14_exact(text, field, value):
    ss = steps(text)
    assert "ctrl+a" not in keys(text)
    assert typed(text) == [value]
    assert ss[-1].expect == \
        f"form:field_append:{field}={value}"


@pytest.mark.parametrize("text", [
    "name ke pehle Dr lagao",
    "name chya aadhi Dr lava",
    "prepend Dr to name",
    "replace Mumbai with Pune in city",
    "city madhe Mumbai badla Pune kara",
    "edit city to Pune",
])
def test_prepend_replace_round14_never_append(text):
    no_plan(text)


def test_change_to_round14_exact_fill():
    # Change/update-to a named field is an exact fill,
    # never a document replace (pinned neighbour).
    ss = steps("change city to Pune")
    assert typed("change city to Pune") == ["Pune"]
    assert ss[-1].expect == "form:field:city=Pune"


# -- dropdown / checkbox identity --------------------------------------

@pytest.mark.parametrize("text,field,option", [
    ("select petrol in fuel type dropdown",
     "fuel type", "petrol"),
    ("select manual in transmission type dropdown",
     "transmission type", "manual"),
])
def test_dropdown_round14_exact(text, field, option):
    ss = steps(text)
    assert ss[0].target.lower() == field
    assert ss[-1].expect.lower() == \
        f"form:option={option.lower()}"
    assert typed(text) == []


def test_checkbox_round14_public_exact():
    ss = steps("exam alerts tick kara")
    assert ss[-1].expect == "form:checkbox:exam alerts=on"


# -- inventory / progress queries read back ----------------------------

@pytest.mark.parametrize("text", [
    "how many sections are there",
    "which section is this",
    "form madhe kiti section ahet",
    "form cha konta bhag ahe",
    "kitne section baki hain",
    "which fields are prefilled",
    "which fields are already filled",
    "kaun se fields bhare hain",
    "form madhe error ahe ka",
    "form madhe chuk ahe ka",
    "is form ready",
    "form tayar ahe ka",
    "can i submit form",
    "form submit karu shakto ka",
    "कोणते विभाग बाकी आहेत",
    "फॉर्म तयार आहे का",
    # Inventory queries already read back (pinned).
    "which fields are optional",
    "konte fields bharlele ahet",
])
def test_form_queries_round14_read_back(text):
    ss = steps(text)
    assert any(s.action == "read" for s in ss)
    assert typed(text) == []
    assert not any(s.action == "click" for s in ss)


# -- multi-step page / draft honesty -----------------------------------

@pytest.mark.parametrize("text,expect", [
    ("form madhe mage ja", "form:page=back"),
    ("form madhe pudhe ja", "form:page=next"),
    ("form masuda jatan kara", "form:draft=saved"),
    # Page/draft shapes already exact (pinned).
    ("draft jatan kara", "form:draft=saved"),
])
def test_page_draft_round14_exact(text, expect):
    ss = steps(text)
    assert ss[-1].expect == expect
    assert typed(text) == []


@pytest.mark.parametrize("text", [
    # First/last page is not next/back; never guessed.
    "form cha shevatcha page",
    "form cha pahila page",
])
def test_page_round14_never_guessed(text):
    no_plan(text)


# -- readiness bounds --------------------------------------------------

@pytest.mark.parametrize("label,value", [
    ("Annual income", "-100"), ("Monthly income", "-100"),
    ("Family members", "0"), ("Family members", "-2"),
    ("Attempts", "0"), ("Attempts", "-1"),
    ("Year of passing", "3000"), ("Year of passing", "1800"),
    ("Expiry date", "2000-01-01"), ("IFSC", "bad"),
    ("IFSC code", "SBIN123"),
])
def test_readiness_bounds_round14_not_ready(label, value):
    elements = [el("e1", "textbox", label, value,
                   attrs={"required": "true"})]
    assert submit_readiness(obs(elements)) == "not_ready"


@pytest.mark.parametrize("label,value", [
    ("Annual income", "500000"), ("Monthly income", "40000"),
    ("Family members", "4"), ("Attempts", "2"),
    ("Year of passing", "2026"), ("IFSC", "SBIN0123456"),
])
def test_readiness_bounds_round14_ready(label, value):
    elements = [el("e1", "textbox", label, value,
                   attrs={"required": "true"})]
    assert submit_readiness(obs(elements)) == "ready"


@pytest.mark.parametrize("pairs,want", [
    ([("Admission date", "2027-01-01"),
      ("Leaving date", "2026-01-01")], "not_ready"),
    ([("Admission date", "2026-01-01"),
      ("Leaving date", "2027-01-01")], "ready"),
    ([("Joining date", "2027-01-01"),
      ("Relieving date", "2026-01-01")], "not_ready"),
    ([("Manufacturing date", "2027-01-01"),
      ("Expiry date", "2026-01-01")], "not_ready"),
    ([("Manufacturing date", "2026-01-01"),
      ("Expiry date", "2027-01-01")], "ready"),
])
def test_readiness_date_pairs_round14(pairs, want):
    elements = [
        el(f"e{i}", "textbox", label, value,
           attrs={"required": "true"})
        for i, (label, value) in enumerate(pairs)]
    assert submit_readiness(obs(elements)) == want


# -- validation wording ------------------------------------------------

@pytest.mark.parametrize("text", [
    "Percentage cannot exceed 100",
    "This field accepts numbers only",
    "Only alphabets allowed",
    "Expiry date has passed",
    "वय १८ पेक्षा कमी आहे",
    "mobile number 10 ank ka hona chahiye",
    "pata khali hai",
])
def test_validation_wording_round14(text):
    assert validation_errors(obs([], text=text)), text


@pytest.mark.parametrize("text", [
    "Email is valid",
    "No errors found",
])
def test_healthy_hints_round14_not_errors(text):
    assert validation_errors(obs([], text=text)) == []


# -- receipts / opposite veto ------------------------------------------

@pytest.mark.parametrize("text", [
    "Enrollment confirmed",
    "अर्ज सादर केला",
    "आवेदन जमा हुआ",
    "form submit jhala",
])
def test_receipts_round14_prove(text):
    ok, _ = verify_form_expect(
        "form:submitted", "", obs([], text=text))
    assert ok is True


@pytest.mark.parametrize("text", [
    "Masuda jatan kela",
    "Application saved",
])
def test_draft_receipts_round14_prove_draft_only(text):
    ok, _ = verify_form_expect(
        "form:draft=saved", "", obs([], text=text))
    assert ok is True
    ok, _ = verify_form_expect(
        "form:submitted", "", obs([], text=text))
    assert ok is False


@pytest.mark.parametrize("text", [
    "Application not submitted",
    "Submission failed",
    "Form rejected",
    "अर्ज नाकारला",
    "form reject jhala",
    "Draft not saved",
    "Save failed",
])
def test_receipt_opposite_veto_round14(text):
    for expect in ("form:submitted", "form:draft=saved"):
        ok, _ = verify_form_expect(
            expect, "", obs([], text=text))
        assert ok is False, (text, expect)


# -- gate: attribute twins, format, secret uploads ---------------------

@pytest.mark.parametrize("attr,v1,v2", [
    ("data-cy", "firstName", "lastName"),
    ("data-qa", "first_name", "last_name"),
    ("data-test", "first-name", "last-name"),
    ("data-automation-id", "firstName", "lastName"),
])
def test_gate_attr_twin_round14(attr, v1, v2):
    twins = [
        el("e1", "textbox", "Name", attrs={attr: v1}),
        el("e2", "textbox", "Name", attrs={attr: v2})]
    allow, _why, _st = gate(
        "form:field:first name=Aarav", twins)
    assert allow is True
    allow, _why, status = gate(
        "form:field:middle name=Aarav", twins)
    assert allow is False
    assert status == "needs_choice"


@pytest.mark.parametrize("attr,v1,v2", [
    ("data-cy", "firstName", "lastName"),
    ("data-qa", "first_name", "last_name"),
    ("data-test", "first-name", "last-name"),
    ("data-automation-id", "firstName", "lastName"),
])
def test_verify_attr_twin_round14(attr, v1, v2):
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


@pytest.mark.parametrize("expect,elements", [
    ("form:field:annual income=-100",
     [el("e1", "textbox", "Annual income")]),
    ("form:field:monthly income=-100",
     [el("e1", "textbox", "Monthly income")]),
    ("form:field:family members=0",
     [el("e1", "textbox", "Family members")]),
    ("form:field:attempts=0",
     [el("e1", "textbox", "Attempts")]),
    ("form:field:year of passing=3000",
     [el("e1", "textbox", "Year of passing")]),
    ("form:field:ifsc=bad", [el("e1", "textbox", "IFSC")]),
])
def test_gate_format_round14_blocked(expect, elements):
    allow, _why, _st = gate(expect, elements)
    assert allow is False


@pytest.mark.parametrize("expect,elements", [
    ("form:field:annual income=500000",
     [el("e1", "textbox", "Annual income")]),
    ("form:field:family members=4",
     [el("e1", "textbox", "Family members")]),
    ("form:field:ifsc=SBIN0123456",
     [el("e1", "textbox", "IFSC")]),
])
def test_gate_format_round14_allowed(expect, elements):
    allow, _why, _st = gate(expect, elements)
    assert allow is True


@pytest.mark.parametrize("name", [
    "otp-backup.txt", "otp_backup.txt",
    "gnupg.tar", "gnupg-backup.zip",
    "totp-backup.txt",
])
def test_gate_secret_shaped_upload_round14(name):
    allow, _why, _st = gate(
        f"form:upload={name}",
        [el("e1", "input", "Documents",
            attrs={"type": "file"})],
        target="documents", text=name)
    assert allow is False


@pytest.mark.parametrize("name", [
    "resume.pdf", "photo.jpg", "marksheet.pdf",
])
def test_gate_public_upload_round14_allowed(name):
    allow, _why, _st = gate(
        f"form:upload={name}",
        [el("e1", "input", "Documents",
            attrs={"type": "file"})],
        target="documents", text=name)
    assert allow is True


# -- dialogs human lane --------------------------------------------------

@pytest.mark.parametrize("title,texts,buttons,goal", [
    ("Confirm", ["Allow cookies?"],
     ["Allow", "Block"], "fill city with Pune"),
    ("Confirm", ["Enable auto debit?"],
     ["Enable", "Cancel"], "fill city with Pune"),
    ("Confirm", ["Start recurring donation?"],
     ["Start", "Cancel"], "fill city with Pune"),
    ("Confirm", ["Verify you are human"],
     ["Verify", "Cancel"], "submit the form"),
])
def test_dialog_human_round14(title, texts, buttons, goal):
    snap = DialogSnapshot(title=title, texts=texts,
                          buttons=buttons)
    decision = classify_dialog(snap, goal=goal)
    # Never the grant/start button: human lane, or a safe
    # dismiss of the offer, are the only honest outcomes.
    assert decision.action == "human" or \
        decision.button.lower() in ("cancel", "block")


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
    "Enrollment confirmed",
    "form submit jhala",
])
def test_executor_fill_silent_extra_round14_not_claimed(after):
    site = Site([el("e1", "textbox", "City", "")], after)
    result = run(site, RoutineStep(
        "type", "city", text="Pune",
        expect="form:field:city=Pune"))
    assert not result.ok, result.detail
    assert site.actions == [("type", "City", "Pune")]


def test_executor_vault_twin_round14_exact_field_audit():
    # Swapped similar fields: a vault value for Password
    # is never typed into Confirm password (or anywhere)
    # without exact-field approval, and no value leaks
    # into the audit detail.
    site = Site([
        el("e1", "textbox", "Password", "",
           attrs={"type": "password"}),
        el("e2", "textbox", "Confirm password", "",
           attrs={"type": "password"})])
    result = run(site, RoutineStep(
        "type", "confirm password",
        text="vault:example-secret",
        expect="form:field:confirm password="
               "vault:example-secret"),
        preapproved=False)
    assert not result.ok, result.detail
    assert site.actions == []
    assert "example-secret" not in result.detail


def test_executor_ambiguous_field_round14_needs_choice():
    site = Site([el("e1", "textbox", "City", ""),
                 el("e2", "textbox", "City", "")])
    result = run(site, RoutineStep(
        "type", "city", text="Pune",
        expect="form:field:city=Pune"))
    assert not result.ok, result.detail
    assert site.actions == []


@pytest.mark.parametrize("label", [
    "Capjs", "Altcha", "Auto debit",
])
def test_executor_captcha_consent_click_round14_human(label):
    site = Site([el("e1", "checkbox", label, "",
                    attrs={"type": "checkbox"})])
    result = run(site, RoutineStep(
        "click", label.lower(),
        expect=f"form:checkbox:{label.lower()}=on"),
        preapproved=False)
    assert not result.ok, result.detail
    assert site.actions == []
