"""Overnight crazy58 forms/inputs holdouts.

Probed at 9a668386 with unseen values: every form command
(date/slider/dropdown/checkbox/radio/quantity/upload/find/
submit, EN/Hinglish/Marathi) planned nothing; the executor
accepted any ``evidence:`` string containing the expected
substring even when it reported the opposite end state
(disabled option, unchecked box, clamped slider, rejected
upload, unsubmitted form with a required field); typing into
a "one-time code" field passed the frozen gate as readonly;
the DOM snapshot dropped min/max/required/accept/
indeterminate and polluted a <select> label with every
option; validation / file-picker / date-picker dialogs were
unrecognised or cancelled as "informational", defeating the
very goal that opened them.
"""
from __future__ import annotations

import pytest

from friday.human.desktop_routines import match_desktop_command
from friday.human.dialogs import DialogSnapshot, classify_dialog
from friday.human.executor import HumanOperator
from friday.human.forms import (
    date_in_bounds, find_in_page, judge_check_state,
    judge_numeric_value, judge_radio_group, match_option,
    parse_form_date, parse_form_time, submit_readiness,
    upload_accepted, validation_errors)
from friday.human.perception import (
    DOM_SNAPSHOT_JS, Element, Observation, clean_element_state,
    observation_from_dom)
from friday.human.routines import RoutineStep

OBS = Observation("desktop", "", "", (), "")


def plan(command):
    p = match_desktop_command(command)
    if p is None:
        return None
    return p


def steps(command):
    p = plan(command)
    if p is None:
        return None
    return [(s.action, s.target, s.text, s.expect)
            for s in p.steps]


def el(ref, role, name, value="", enabled=True, attrs=None,
       text=""):
    return Element(ref, role, name, text, value, enabled,
                   None, attrs or {})


def obs_of(elements, text=""):
    return Observation("browser", "Form", "https://x.test/f",
                       tuple(elements), text)


def verify(step, output="", after=OBS, before=OBS):
    return HumanOperator._verify(step, before, after, output)[0]


# ---------------------------------------------------------- date parsing
@pytest.mark.parametrize("raw,iso", [
    ("15 August 2027", "2027-08-15"),
    ("August 15, 2027", "2027-08-15"),
    ("15 Aug 2027", "2027-08-15"),
    ("2027-08-15", "2027-08-15"),
    ("15/08/2027", "2027-08-15"),      # day > 12: unambiguous
    ("08/15/2027", "2027-08-15"),      # month-first, day > 12
    ("29 February 2028", "2028-02-29"),  # leap year
    ("1 jan 2027", "2027-01-01"),
])
def test_date_unambiguous_shapes(raw, iso):
    assert parse_form_date(raw) == (iso, "ok")


@pytest.mark.parametrize("raw,reason", [
    ("03/04/2027", "ambiguous"),   # DD/MM vs MM/DD both real
    ("12/11/2027", "ambiguous"),
    ("31 February 2027", "invalid"),
    ("29 February 2027", "invalid"),   # not a leap year
    ("2027-13-01", "invalid"),
    ("15/15/2027", "invalid"),
    ("next friday", "no_date"),
    ("", "no_date"),
])
def test_date_ambiguous_or_invalid_never_guessed(raw, reason):
    iso, why = parse_form_date(raw)
    assert iso is None and why == reason


def test_date_locale_hint_resolves_ambiguity_only_when_named():
    assert parse_form_date("03/04/2027",
                           locale_hint="en-IN") == (
        "2027-04-03", "ok")
    assert parse_form_date("03/04/2027",
                           locale_hint="en-US") == (
        "2027-03-04", "ok")
    assert parse_form_date("03/04/2027",
                           locale_hint="xx-YY")[1] == "ambiguous"


@pytest.mark.parametrize("iso,lo,hi,want", [
    ("2027-08-15", "2027-01-01", "2027-12-31", "in_bounds"),
    ("2026-12-31", "2027-01-01", "", "before_min"),
    ("2028-01-01", "", "2027-12-31", "after_max"),
    ("2027-08-15", "", "", "in_bounds"),
    ("not-a-date", "2027-01-01", "", "invalid"),
])
def test_date_bounds(iso, lo, hi, want):
    assert date_in_bounds(iso, lo, hi) == want


@pytest.mark.parametrize("raw,want", [
    ("7:30 pm", ("19:30", "ok")),
    ("7:30pm", ("19:30", "ok")),
    ("12:00 am", ("00:00", "ok")),
    ("12:00 pm", ("12:00", "ok")),
    ("19:30", ("19:30", "ok")),
    ("00:45", ("00:45", "ok")),
    ("7:30", (None, "ambiguous_meridiem")),
    ("25:00", (None, "invalid")),
    ("7:60 pm", (None, "invalid")),
])
def test_time_shapes(raw, want):
    assert parse_form_time(raw) == want


# ------------------------------------------------- numeric/slider/stepper
@pytest.mark.parametrize("want,read,kw,verdict", [
    (70, "70", {}, "exact"),
    (70, "70.0", {}, "exact"),
    (70, "50", {"maximum": 50}, "clamped_max"),
    (10, "20", {"minimum": 20}, "clamped_min"),
    (73, "75", {"step": 5}, "step_rounded"),
    (70, "65", {}, "mismatch"),
    (70, "", {}, "unreadable"),
    (70, "seventy", {}, "unreadable"),
    (150, "100", {"maximum": 100}, "clamped_max"),
    (3, "2", {"maximum": 2}, "clamped_max"),   # stock cap
    (0, "0", {"minimum": 0}, "exact"),
])
def test_numeric_readback_judgement(want, read, kw, verdict):
    assert judge_numeric_value(want, read, **kw) == verdict


# ------------------------------------------------------- dropdown options
OPTS = [("India", True), ("Indiana", True), ("Indonesia", True),
        ("Pakistan", True)]


def test_option_exact_beats_similar_neighbours():
    assert match_option("India", OPTS) == ("exact", "India")
    assert match_option("india", OPTS) == ("exact", "India")


def test_option_prefix_is_candidate_not_selection():
    status, label = match_option("Ind", OPTS)
    assert status == "ambiguous" and label is None
    assert match_option("Pak", OPTS) == ("unique_prefix",
                                         "Pakistan")


def test_option_no_match_and_disabled_are_honest():
    assert match_option("Brazil", OPTS) == ("no_match", None)
    assert match_option("India", [("India", False),
                                  ("Indiana", True)]) == (
        "disabled", "India")
    assert match_option("India", [("India", True),
                                  ("India", True)])[0] == \
        "ambiguous"


# ------------------------------------------------------ checkbox / radio
@pytest.mark.parametrize("want,state,verdict", [
    (True, "true", "exact"),
    (False, "false", "exact"),
    (True, "false", "mismatch"),
    (True, "mixed", "indeterminate"),
    (False, "mixed", "indeterminate"),
    (True, "", "unknown"),
    (True, "yes", "unknown"),
])
def test_checkbox_state_judgement(want, state, verdict):
    assert judge_check_state(want, state) == verdict


def test_radio_group_exactly_one():
    group = [("Female", "true", True), ("Male", "false", True),
             ("Other", "false", True)]
    assert judge_radio_group("Female", group) == "exact"
    assert judge_radio_group("Male", group) == "mismatch"
    two = [("Female", "true", True), ("Male", "true", True)]
    assert judge_radio_group("Female", two) == "corrupt"
    none = [("Female", "false", True), ("Male", "false", True)]
    assert judge_radio_group("Female", none) == "mismatch"
    assert judge_radio_group("Female", []) == "unknown"
    dis = [("Female", "false", False), ("Male", "true", True)]
    assert judge_radio_group("Female", dis) == "disabled"


# ------------------------------------------------------------ file upload
@pytest.mark.parametrize("name,accept,kw,verdict", [
    ("report.pdf", ".pdf,.docx", {}, "accepted"),
    ("report.PDF", "application/pdf", {}, "accepted"),
    ("photo.png", "image/*", {}, "accepted"),
    ("photo.png", ".pdf", {}, "rejected_type"),
    ("report.pdf", "image/*", {}, "rejected_type"),
    ("report.pdf", "", {}, "unknown_accept"),
    ("report.pdf", ".pdf", {"size": 5_000_000,
                            "max_size": 2_000_000},
     "rejected_size"),
    ("noext", ".pdf", {}, "rejected_type"),
    ("archive.tar.gz", ".gz", {}, "accepted"),
])
def test_upload_accept_judgement(name, accept, kw, verdict):
    assert upload_accepted(name, accept, **kw) == verdict


# ---------------------------------------------- validation / submit-ready
def test_validation_errors_read_from_alerts_and_invalid_fields():
    after = obs_of([
        el("e1", "textbox", "Email", "",
           attrs={"aria-invalid": "true",
                  "aria-required": "true"}),
        el("e2", "alert", "Email is required"),
        el("e3", "textbox", "Name", "Asha",
           attrs={"aria-required": "true"}),
    ], text="Email is required")
    errors = validation_errors(after)
    assert any("required" in e.lower() for e in errors)
    assert submit_readiness(after) == "not_ready"


def test_submit_readiness_ready_and_unknown():
    ready = obs_of([
        el("e1", "textbox", "Email", "a@b.test",
           attrs={"aria-required": "true",
                  "aria-invalid": "false"}),
        el("e2", "button", "Submit"),
    ])
    assert submit_readiness(ready) == "ready"
    # No required/invalid evidence at all: unknown, not ready.
    bare = obs_of([el("e1", "button", "Submit")])
    assert submit_readiness(bare) == "unknown"
    empty_req = obs_of([
        el("e1", "textbox", "City", "",
           attrs={"required": "true"})])
    assert submit_readiness(empty_req) == "not_ready"


def test_find_in_page_counts_and_truncation_honesty():
    assert find_in_page("refund", "Refund policy. refund here") \
        == (2, "found")
    assert find_in_page("refund", "nothing here") == \
        (0, "not_found")
    assert find_in_page("refund", "nothing", truncated=True) == \
        (0, "unknown_truncated")
    assert find_in_page("", "text") == (0, "not_found")


# ------------------------------------------------------------- planner EN
@pytest.mark.parametrize("command,expect", [
    ("select 15 August 2027 in the date picker",
     "form:date=2027-08-15"),
    ("set the slider to 70", "form:slider=70"),
    ("select India from the dropdown", "form:option=India"),
    ("check the terms checkbox", "form:checkbox:terms=on"),
    ("uncheck the newsletter checkbox",
     "form:checkbox:newsletter=off"),
    ("select the Female radio button", "form:radio=Female"),
    ("set quantity to 3", "form:quantity=3"),
    ("upload report.pdf", "form:upload=report.pdf"),
    ("find refund on this page", "form:find=refund"),
    ("submit the form", "form:submitted"),
    ("set time to 7:30 pm", "form:time=19:30"),
])
def test_planner_english_form_shapes(command, expect):
    got = steps(command)
    assert got is not None, command
    assert got[-1][3] == expect


@pytest.mark.parametrize("command,expect", [
    ("date select karo 15 august 2027", "form:date=2027-08-15"),
    ("15 august 2027 date daal do", "form:date=2027-08-15"),
    ("slider aadha karo", "form:slider_percent=50"),
    ("slider 70 par karo", "form:slider=70"),
    ("dropdown se India chuno", "form:option=India"),
    ("country dropdown me India select karo",
     "form:option=India"),
    ("terms wala checkbox tick karo",
     "form:checkbox:terms=on"),
    ("radio me Female select karo", "form:radio=Female"),
    ("quantity 3 karo", "form:quantity=3"),
    ("cart me quantity badha ke 3 karo", "form:quantity=3"),
    ("file upload karo report.pdf", "form:upload=report.pdf"),
    ("page me refund dhundho", "form:find=refund"),
    ("ctrl f karke refund dhundho", "form:find=refund"),
    ("form submit karo", "form:submitted"),
    ("tarikh 15 august 2027 nivda", "form:date=2027-08-15"),
    ("dropdown madhun India nivda", "form:option=India"),
    ("page var refund shodha", "form:find=refund"),
])
def test_planner_hinglish_marathi_form_shapes(command, expect):
    got = steps(command)
    assert got is not None, command
    assert got[-1][3] == expect


@pytest.mark.parametrize("command", [
    "03/04/2027 date select karo",       # ambiguous locale date
    "31 february 2027 date select karo",  # invalid date
    "time 7:30 set karo",                 # ambiguous meridiem
    "slider 150 par karo",                # out of percent range
    "quantity 0 karo",
    "quantity badhao",                    # relative, no exact end
    "OTP bhar do 123456",                 # secret: human lane
    "enter the OTP",
    "password daal do",
    "upload .env",
    "upload id_rsa",
    "dropdown se chuno",                  # no option named
    "date select karo",                   # no date named
])
def test_planner_refuses_ambiguous_secret_or_valueless(command):
    assert plan(command) is None, command


def test_planner_consequential_form_plans_confirm():
    for command in ("quantity 3 karo", "upload report.pdf",
                    "form submit karo"):
        p = plan(command)
        assert p is not None
        assert p.args.get("confirm_required") is True, command
    p = plan("dropdown se India chuno")
    assert not p.args.get("confirm_required")


def test_planner_named_dropdown_opens_field_then_option():
    got = steps("country dropdown me India select karo")
    assert [s[0] for s in got] == ["click", "click"]
    assert got[0][1].lower() == "country"
    assert got[1][1] == "India"


@pytest.mark.parametrize("command,expect", [
    ("upload report.pdf karo", "form:upload=report.pdf"),
    ("zoom slider 70 karo", "form:slider=70"),
    ("checkbox tick karo", "form:checkbox:=on"),
    ("submit karo", "form:submitted"),
])
def test_planner_more_form_shapes(command, expect):
    got = steps(command)
    assert got is not None, command
    assert got[-1][3] == expect


def test_date_picker_is_not_an_app():
    p = plan("date picker kholo")
    assert p is not None and p.routine == "form_control"
    assert all(s.action != "open" for s in p.steps)


def test_planner_neighbours_not_stolen():
    # Volume/brightness/media lanes keep their commands.
    assert plan("volume 70 karo").routine == "volume"
    assert plan("set volume to 70").routine == "volume"
    assert plan("open chrome") is not None


# ------------------------------------------------ executor verify: forms
def test_verify_date_exact_readback_only():
    step = RoutineStep("type", "date", text="2027-08-15",
                       expect="form:date=2027-08-15")
    good = obs_of([el("e1", "input", "Date", "2027-08-15",
                      attrs={"type": "date"})])
    assert verify(step, after=good) is True
    swapped = obs_of([el("e1", "input", "Date", "2027-15-08",
                         attrs={"type": "date"})])
    assert verify(step, after=swapped) is False
    # Ambiguous display text is not proof of the ISO date.
    display = obs_of([el("e1", "textbox", "Date", "03/04/2027")])
    step2 = RoutineStep("type", "date", text="2027-04-03",
                        expect="form:date=2027-04-03")
    assert verify(step2, after=display) is False
    assert verify(step, output="evidence: date field shows "
                  "08/15/2027 (2027-08-15 requested)") is False
    assert verify(step, output="evidence: form date=2027-08-15 "
                  "read-back verified") is True


def test_verify_slider_clamp_and_exact():
    step = RoutineStep("type", "slider", text="70",
                       expect="form:slider=70")
    good = obs_of([el("e1", "slider", "Volume-ish", "70",
                      attrs={"aria-valuenow": "70",
                             "aria-valuemax": "100"})])
    assert verify(step, after=good) is True
    clamped = obs_of([el("e1", "slider", "Level", "50",
                         attrs={"aria-valuenow": "50",
                                "aria-valuemax": "50"})])
    assert verify(step, after=clamped) is False
    assert verify(step, output="evidence: slider at 50 "
                  "(max 50); 70 requested") is False
    pct = RoutineStep("type", "slider", text="50",
                      expect="form:slider_percent=50")
    half = obs_of([el("e1", "slider", "Level", "25",
                      attrs={"aria-valuenow": "25",
                             "aria-valuemin": "0",
                             "aria-valuemax": "50"})])
    assert verify(pct, after=half) is True
    # Percent without known bounds cannot be claimed.
    nobounds = obs_of([el("e1", "slider", "Level", "50",
                          attrs={"aria-valuenow": "50"})])
    assert verify(pct, after=nobounds) is False


def test_verify_option_exact_selected_only():
    step = RoutineStep("click", "India", expect="form:option=India",
                       exact=True)
    good = obs_of([el("e1", "option", "India",
                      attrs={"aria-selected": "true"}),
                   el("e2", "option", "Indiana",
                      attrs={"aria-selected": "false"})])
    assert verify(step, after=good) is True
    neighbour = obs_of([
        el("e1", "option", "Indiana",
           attrs={"aria-selected": "true"}),
        el("e2", "option", "India",
           attrs={"aria-selected": "false"})])
    assert verify(step, after=neighbour) is False
    # Option merely present in the list is not selected.
    present = obs_of([el("e1", "option", "India")])
    assert verify(step, after=present) is False
    assert verify(step, output="evidence: dropdown still shows "
                  "Pakistan; India is disabled") is False
    # Select element whose selected text is exact proves it;
    # a bare value code does not.
    sel = obs_of([el("e1", "select", "Country", "IN",
                     attrs={"type": "select-one",
                            "selected_text": "India"})])
    assert verify(step, after=sel) is True
    code_only = obs_of([el("e1", "select", "Country", "IN",
                           attrs={"type": "select-one"})])
    assert verify(step, after=code_only) is False


def test_verify_checkbox_and_radio_states():
    step = RoutineStep("click", "terms",
                       expect="form:checkbox:terms=on")
    on = obs_of([el("e1", "checkbox", "I agree to terms",
                    attrs={"checked": "true"})])
    assert verify(step, after=on) is True
    mixed = obs_of([el("e1", "checkbox", "I agree to terms",
                       attrs={"aria-checked": "mixed"})])
    assert verify(step, after=mixed) is False
    off = obs_of([el("e1", "checkbox", "I agree to terms",
                     attrs={"checked": "false"})])
    assert verify(step, after=off) is False
    assert verify(step, output="evidence: checkbox unchecked; "
                  "checked neighbours: 3") is False
    radio = RoutineStep("click", "Female",
                        expect="form:radio=Female", exact=True)
    good = obs_of([
        el("e1", "radio", "Female", attrs={"checked": "true"}),
        el("e2", "radio", "Male", attrs={"checked": "false"})])
    assert verify(radio, after=good) is True
    corrupt = obs_of([
        el("e1", "radio", "Female", attrs={"checked": "true"}),
        el("e2", "radio", "Male", attrs={"checked": "true"})])
    assert verify(radio, after=corrupt) is False
    assert verify(radio, output="evidence: Male selected; "
                  "Female disabled") is False


def test_verify_quantity_upload_find_submit():
    qty = RoutineStep("type", "quantity", text="3",
                      expect="form:quantity=3")
    assert verify(qty, after=obs_of([
        el("e1", "spinbutton", "Quantity", "3",
           attrs={"aria-valuenow": "3"})])) is True
    assert verify(qty, after=obs_of([
        el("e1", "spinbutton", "Quantity", "2",
           attrs={"aria-valuenow": "2",
                  "aria-valuemax": "2"})],
        text="Only 2 left in stock")) is False
    up = RoutineStep("type", "file", text="report.pdf",
                     expect="form:upload=report.pdf")
    assert verify(up, after=obs_of([
        el("e1", "input", "Upload", "C:\\fakepath\\report.pdf",
           attrs={"type": "file"})])) is True
    assert verify(up, output="evidence: report.pdf rejected: "
                  "only PNG allowed") is False
    assert verify(up, after=obs_of([
        el("e1", "input", "Upload", "",
           attrs={"type": "file"})],
        text="Only PNG files are allowed")) is False
    find = RoutineStep("type", "", text="refund",
                       expect="form:find=refund")
    assert verify(find, after=obs_of([], text="Refund policy")
                  ) is True
    assert verify(find, after=obs_of([], text="Shipping policy")
                  ) is False
    sub = RoutineStep("click", "Submit", expect="form:submitted")
    assert verify(sub, after=obs_of(
        [], text="Thank you, your response was submitted")
        ) is True
    assert verify(sub, after=obs_of(
        [el("e1", "alert", "Email is required")],
        text="Email is required")) is False
    assert verify(sub, output="evidence: form not submitted; "
                  "Email is required") is False
    # No success text and no error: unknown, never claimed.
    assert verify(sub, after=obs_of([], text="Form page")
                  ) is False


def test_verify_generic_evidence_opposite_state_vetoed():
    # Even without a form: expect, an evidence string that
    # reports the opposite end state is not proof.
    step = RoutineStep("click", "India", expect="India")
    assert verify(step, output="evidence: dropdown still shows "
                  "Pakistan; India is disabled") is False
    step2 = RoutineStep("click", "Submit", expect="submitted")
    assert verify(step2, output="evidence: form not submitted; "
                  "Email is required") is False


# ------------------------------------------------------- secret-field gate
def test_secret_form_targets_gate_in_executor():
    from friday.human.executor import _secret_form_target
    for target in ("one-time code", "one time password",
                   "authenticator code", "sms code",
                   "2fa code", "verification code", "OTP",
                   "password", "CVV", "security code"):
        step = RoutineStep("type", target, text="123456")
        assert _secret_form_target(step) is True, target
    for target in ("search query", "email", "date", "quantity",
                   "country"):
        step = RoutineStep("type", target, text="x")
        assert _secret_form_target(step) is False, target


def test_consequential_form_steps_gate():
    from friday.human.executor import _consequential_form_step
    for expect in ("form:quantity=3", "form:upload=report.pdf",
                   "form:submitted"):
        assert _consequential_form_step(
            RoutineStep("type", "x", expect=expect)) is True
    for expect in ("form:option=India", "form:date=2027-08-15",
                   "form:find=refund", ""):
        assert _consequential_form_step(
            RoutineStep("type", "x", expect=expect)) is False


def test_partial_fill_field_step_verifies_despite_other_error():
    step = RoutineStep("click", "India",
                       expect="form:option=India", exact=True)
    after = obs_of([
        el("e1", "option", "India",
           attrs={"aria-selected": "true"}),
        el("e2", "alert", "Email is required")],
        text="Email is required")
    assert verify(step, after=after) is True
    # ...but submit beside that error never verifies.
    sub = RoutineStep("click", "Submit", expect="form:submitted")
    assert verify(sub, after=after) is False


# ------------------------------------------------------------ perception
def test_element_state_keeps_form_bounds_and_required():
    state = clean_element_state({
        "aria-valuenow": "70", "aria-valuemin": "0",
        "aria-valuemax": "50", "aria-required": "true",
        "required": True, "aria-readonly": "false",
        "aria-valuemaxx": "9", "aria-checked": "mixed"})
    assert state["aria-valuemax"] == "50"
    assert state["aria-valuemin"] == "0"
    assert state["aria-required"] == "true"
    assert state["required"] == "true"
    assert state["aria-checked"] == "mixed"
    assert "aria-valuemaxx" not in state


def test_dom_row_form_attrs_survive_cleaning():
    obs = observation_from_dom({
        "title": "F", "url": "https://x.test/",
        "elements": [{
            "ref": "e0", "role": "slider", "name": "Level",
            "text": "", "value": "50", "type": "range",
            "enabled": True, "bounds": [0, 0, 100, 20],
            "selector": "#lvl", "aria-valuenow": "50",
            "aria-valuemin": "0", "aria-valuemax": "50",
            "min": "0", "max": "50", "step": "5",
            "required": True, "accept": ".pdf",
            "selected_text": "India", "indeterminate": True,
        }]})
    e = obs.elements[0]
    assert e.state["aria-valuemax"] == "50"
    assert e.attrs["max"] == "50"
    assert e.attrs["step"] == "5"
    assert e.attrs["accept"] == ".pdf"
    assert e.attrs["selected_text"] == "India"
    assert e.state["aria-checked"] == "mixed"


def test_dom_snapshot_script_captures_form_state():
    for token in ("aria-valuemin", "aria-valuemax",
                  "indeterminate", "selectedOptions",
                  "accept", "required", "readOnly"):
        assert token in DOM_SNAPSHOT_JS, token


# ---------------------------------------------------------------- dialogs
def classify(title, texts, buttons, goal):
    return classify_dialog(
        DialogSnapshot(title=title, texts=texts,
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize("title,texts", [
    ("Please fill out this field", ["Email is required"]),
    ("Invalid date", ["Date must be after 1 Jan 2027"]),
    ("File too large", ["Maximum size is 2 MB"]),
    ("Wrong file type", ["Please upload a PDF, not a PNG"]),
    ("Date unavailable", ["That date is fully booked"]),
    ("Required", ["Please select a country"]),
])
def test_validation_dialogs_named_not_unknown(title, texts):
    d = classify(title, texts, ["OK"],
                 "fill the form and submit it")
    assert d.kind == "form_validation"
    assert d.action == "human"


def test_file_and_date_pickers_not_cancelled_against_goal():
    d = classify("Open", ["File name:"], ["Open", "Cancel"],
                 "upload report.pdf")
    assert d.kind == "file_picker" and d.action == "human"
    d = classify("Select a date", ["August 2027"], ["Cancel"],
                 "select 15 August 2027 in the date picker")
    assert d.kind == "date_picker" and d.action == "human"


def test_otp_dialog_human_when_goal_is_the_code():
    d = classify("Enter OTP", ["We sent a 6-digit code"],
                 ["Verify", "Cancel"], "enter the OTP")
    assert d.action == "human"
