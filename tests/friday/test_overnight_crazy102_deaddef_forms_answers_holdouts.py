"""Overnight crazy102: dead-def guard closure holdouts.

At base 1df2c728 the dead-def guard was red on exactly four
defs with no production caller: forms.match_option,
forms.submit_readiness, forms.upload_accepted and
answers.build_answer_prompt.  They are now wired: the three
form judges govern the executor's pre-act gate
(forms.form_step_gate, judged on the before-observation, so
an ambiguous/disabled option is never clicked, a rejected
upload type is never offered, a not-ready form is never
submitted), and build_answer_prompt is the single-source
builder under build_answer_messages (panel/engine path).

Fake surfaces only; nothing real is sent/uploaded/submitted.
"""
from __future__ import annotations

import pytest

from friday.conversation.answers import (
    build_answer_messages, build_answer_prompt)
from friday.human.desktop_routines import match_desktop_command
from friday.human.executor import HumanOperator
from friday.human.forms import (
    form_step_gate, match_option, submit_readiness,
    upload_accepted)
from friday.human.perception import Element, Observation
from friday.human.routines import RoutineStep
from friday.profile import Profile, ProfileGate


def el(ref, role, name, value="", enabled=True, attrs=None,
       text=""):
    return Element(ref, role, name, text, value, enabled,
                   None, attrs or {})


def obs_of(elements, text="", truncated=False):
    return Observation("browser", "Form", "https://x.test/f",
                       tuple(elements), text,
                       truncated=truncated)


class Site:
    """Fake form surface: records every action it is asked
    to perform, mutates state the way the real control would."""
    name = "browser"

    def __init__(self, elements, text="Form"):
        self.elements = list(elements)
        self.text = text
        self.actions = []

    def observe(self):
        return obs_of(self.elements, self.text)

    def click(self, element):
        self.actions.append(("click", element.label))
        if element.role in ("option", "radio"):
            self.elements = [
                el(e.ref, e.role, e.name, e.value, e.enabled,
                   {**e.attrs,
                    # executor rewrites refs with a snap
                    # prefix; identity here is label+role
                    "aria-selected": "true"
                    if (e.label, e.role) == (element.label,
                                             element.role)
                    else "false",
                    "checked": "true"
                    if (e.label, e.role) == (element.label,
                                             element.role)
                    else "false"})
                for e in self.elements]
        if element.label == "Submit":
            self.text = "Thank you, form submitted"
        return ""

    def type_text(self, element, text, **kw):
        self.actions.append(("type", element.label, text))
        self.elements = [
            el(e.ref, e.role, e.name,
               text if e.label == element.label else e.value,
               e.enabled, e.attrs)
            for e in self.elements]
        return ""

    def press_key(self, key):
        self.actions.append(("key", key))
        return ""

    def scroll(self, direction="down"):
        self.actions.append(("scroll", direction))
        return ""

    def open(self, target, argument=""):
        self.actions.append(("open", target))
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


def option_site(rows):
    return Site([el(f"e{i}", "option", label, enabled=en)
                 for i, (label, en) in enumerate(rows)])


# ------------------------------------------------- match_option gate
@pytest.mark.parametrize("want,rows,allow,needle", [
    ("India", [("India", True), ("Indiana", True)], True, ""),
    ("india", [("India", True)], True, ""),
    ("Ind", [("India", True), ("Indonesia", True)],
     False, "more than one"),
    ("Ind", [("India", True), ("Pakistan", True)],
     False, "prefix"),
    ("Brazil", [("India", True), ("Pakistan", True)],
     False, "not among"),
    ("India", [("India", False), ("Pakistan", True)],
     False, "disabled"),
    ("India", [("India", True), ("India", True)],
     False, "more than one"),
    # hidden/disabled duplicate beside the enabled exact one
    ("India", [("India", False), ("India", True)], True, ""),
    # substring is not a match, never pick the container
    ("India", [("British India", True)], False, "not among"),
    ("New York", [("New York City", True)], False, "prefix"),
    ("", [("India", True)], False, "not among"),
])
def test_option_gate_governs_click(want, rows, allow, needle):
    site = option_site(rows)
    step = RoutineStep("click", want or "India",
                       expect=f"form:option={want}", exact=True)
    result = run(site, step)
    if allow:
        assert result.ok, result.detail
        assert site.actions == [("click", rows[0][0])] or \
            site.actions[0][0] == "click"
    else:
        assert not result.ok
        assert site.actions == []      # never pick first
        assert needle in result.detail


def test_option_gate_unknown_inventory_allows_resolution():
    # Closed dropdown: no option inventory seen. Gate allows;
    # exact surface resolution + read-back still decide.
    step = RoutineStep("click", "India",
                       expect="form:option=India", exact=True)
    allow, why, _ = form_step_gate(step, obs_of([
        el("e1", "button", "Country")]))
    assert allow and why == ""
    allow, _, _ = form_step_gate(
        step, obs_of([el("e1", "option", "Pakistan")],
                     truncated=True))
    assert allow      # truncated: absence may be truncation
    # Nav listitems beside a closed dropdown are not an
    # option inventory and must not false-block.
    allow, _, _ = form_step_gate(step, obs_of([
        el("e1", "listitem", "Home"),
        el("e2", "listitem", "About")]))
    assert allow


def test_radio_gate_duplicate_labels_refuse():
    site = Site([el("e1", "radio", "Yes",
                    attrs={"type": "radio"}),
                 el("e2", "radio", "Yes",
                    attrs={"type": "radio"})])
    step = RoutineStep("click", "Yes", expect="form:radio=Yes",
                       exact=True)
    result = run(site, step)
    assert not result.ok and site.actions == []


def test_radio_gate_exact_clicks_and_verifies():
    site = Site([el("e1", "radio", "Yes",
                    attrs={"type": "radio"}),
                 el("e2", "radio", "No",
                    attrs={"type": "radio"})])
    step = RoutineStep("click", "No", expect="form:radio=No",
                       exact=True)
    result = run(site, step)
    assert result.ok, result.detail
    assert site.actions == [("click", "No")]


def test_match_option_aria_selected_neighbour_not_exact():
    # aria-selected on a neighbour does not make it the want.
    status, label = match_option(
        "India", [("Indiana", True), ("India", True)])
    assert (status, label) == ("exact", "India")
    assert match_option("  India  ",
                        [("India", True)])[0] == "exact"
    assert match_option("India", [])[0] == "no_match"
    assert match_option("India", [("", True),
                                  (None, True)])[0] == "no_match"


# ------------------------------------------------- upload gate
@pytest.mark.parametrize("name,accept,allow", [
    ("report.pdf", ".pdf", True),
    ("report.PDF", ".pdf", True),
    ("photo.jpg", "image/*", True),
    ("photo.png", "image/jpeg", False),
    ("photo.jpeg", "image/jpeg", True),
    ("notes.txt", ".pdf,.docx", False),
    ("archive.tar.gz", ".tar.gz", True),
    ("evil.pdf.exe", ".pdf", False),
    (".pdf", ".pdf", False),
    ("song.mp3", "audio/*", True),
    ("clip.mp4", "audio/*", False),
    ("data.csv", "text/csv", True),
    ("anything.xyz", "*/*", True),
    ("doc.docx", "application/vnd.openxmlformats-"
     "officedocument.wordprocessingml.document", True),
    ("doc.doc", ".DOCX", False),
])
def test_upload_gate_governs_type_step(name, accept, allow):
    site = Site([el("e1", "input", "file",
                    attrs={"type": "file", "accept": accept})])
    step = RoutineStep("type", "file", text=name,
                       expect=f"form:upload={name.lower()}")
    result = run(site, step)
    if allow:
        assert result.ok, result.detail
        assert site.actions and site.actions[0][0] == "type"
    else:
        assert not result.ok
        assert site.actions == []      # never uploaded
        assert "rejected_type" in result.detail


def test_upload_gate_mixed_inputs_ask():
    step = RoutineStep("type", "file", text="a.pdf",
                       expect="form:upload=a.pdf")
    allow, why, status = form_step_gate(step, obs_of([
        el("e1", "input", "Resume",
           attrs={"type": "file", "accept": ".pdf"}),
        el("e2", "input", "Photo",
           attrs={"type": "file", "accept": "image/*"})]))
    assert not allow and status == "needs_choice"
    assert "ask which field" in why


def test_upload_gate_no_input_or_no_accept_allows():
    step = RoutineStep("type", "file", text="a.pdf",
                       expect="form:upload=a.pdf")
    assert form_step_gate(step, obs_of([]))[0]
    # No accept list read = unknown, verify read-back decides.
    assert form_step_gate(step, obs_of([
        el("e1", "input", "file",
           attrs={"type": "file"})]))[0]
    assert upload_accepted("a.pdf", "") == "unknown_accept"
    assert upload_accepted("a.pdf", ".pdf", size=10,
                           max_size=10) == "accepted"
    assert upload_accepted("a.pdf", ".pdf", size=11,
                           max_size=10) == "rejected_size"
    assert upload_accepted("a.pdf", ".pdf", size=-1,
                           max_size=10) == "rejected_size"


# ------------------------------------------------- submit gate
def submit_site(elements, text="Form"):
    return Site(elements + [el("es", "button", "Submit")],
                text=text)


def test_submit_blocked_required_empty():
    site = submit_site([el("e1", "textbox", "Email", "",
                           attrs={"type": "email",
                                  "required": "true"})])
    step = RoutineStep("click", "Submit",
                       expect="form:submitted", exact=True)
    result = run(site, step)
    assert not result.ok and site.actions == []
    assert "not ready" in result.detail


@pytest.mark.parametrize("etype,value", [
    ("email", "not-an-email"),
    ("email", "a@b"),
    ("number", "abc"),
    ("date", "2027-13-40"),
    ("url", "notaurl"),
])
def test_submit_blocked_required_invalid_format(etype, value):
    site = submit_site([el("e1", "textbox", "Field", value,
                           attrs={"type": etype,
                                  "aria-required": "true"})])
    step = RoutineStep("click", "Submit",
                       expect="form:submitted", exact=True)
    result = run(site, step)
    assert not result.ok and site.actions == []


@pytest.mark.parametrize("etype,value", [
    ("email", "a@b.co"),
    ("number", "42"),
    ("date", "2027-08-15"),
    ("url", "https://x.test"),
    ("text", "hello"),
])
def test_submit_ready_clicks_and_verifies(etype, value):
    site = submit_site([el("e1", "textbox", "Field", value,
                           attrs={"type": etype,
                                  "required": "true"})])
    step = RoutineStep("click", "Submit",
                       expect="form:submitted", exact=True)
    result = run(site, step)
    assert result.ok, result.detail
    assert site.actions == [("click", "Submit")]


def test_submit_blocked_validation_error_text():
    site = submit_site(
        [el("e1", "textbox", "Email", "a@b.co",
            attrs={"type": "email", "required": "true"})],
        text="Email is required")
    step = RoutineStep("click", "Submit",
                       expect="form:submitted", exact=True)
    result = run(site, step)
    assert not result.ok and site.actions == []


def test_submit_blocked_disabled_button():
    site = Site([el("es", "button", "Submit", enabled=False)])
    step = RoutineStep("click", "Submit",
                       expect="form:submitted", exact=True)
    result = run(site, step)
    assert not result.ok and site.actions == []
    assert "disabled" in result.detail


def test_submit_unknown_readiness_confirm_approved_allows():
    # No required-field evidence: the confirm-approved submit
    # proceeds; exact success read-back still decides.
    site = submit_site([el("e1", "textbox", "Nickname", "")])
    assert submit_readiness(site.observe()) == "unknown"
    step = RoutineStep("click", "Submit",
                       expect="form:submitted", exact=True)
    result = run(site, step)
    assert result.ok, result.detail


def test_required_checkbox_unchecked_not_ready():
    # DOM value "on" even when unchecked must not count.
    obs = obs_of([el("e1", "checkbox", "Agree", "on",
                     attrs={"type": "checkbox",
                            "required": "true",
                            "checked": "false"})])
    assert submit_readiness(obs) == "not_ready"
    obs = obs_of([el("e1", "checkbox", "Agree", "on",
                     attrs={"type": "checkbox",
                            "required": "true",
                            "checked": "true"})])
    assert submit_readiness(obs) == "ready"


def test_required_radio_group_one_checked_ready():
    obs = obs_of([
        el("e1", "radio", "Yes",
           attrs={"type": "radio", "required": "true",
                  "checked": "false"}),
        el("e2", "radio", "No",
           attrs={"type": "radio", "required": "true",
                  "checked": "true"})])
    assert submit_readiness(obs) == "ready"
    obs = obs_of([
        el("e1", "radio", "Yes",
           attrs={"type": "radio", "required": "true",
                  "checked": "false"})])
    assert submit_readiness(obs) == "not_ready"


def test_required_select_placeholder_not_ready():
    obs = obs_of([el("e1", "combobox", "Country", "",
                     attrs={"required": "true",
                            "selected_text": "Select an option"})])
    assert submit_readiness(obs) == "not_ready"
    obs = obs_of([el("e1", "combobox", "Country", "IN",
                     attrs={"required": "true",
                            "selected_text": "India"})])
    assert submit_readiness(obs) == "ready"


def test_non_form_step_ungated():
    step = RoutineStep("click", "Submit", expect="Done")
    assert form_step_gate(step, obs_of([]))[0]
    step = RoutineStep("click", "India",
                       expect="form:find=India")
    assert form_step_gate(step, obs_of([]))[0]


# ------------------------------------------------- language neighbours
@pytest.mark.parametrize("command,action", [
    ("dropdown se India chuno", "select_option"),
    ("select India from the dropdown", "select_option"),
    ("country dropdown madhe India nivda", "select_option"),
    ("radio mein Yes select karo", "set_radio"),
    ("report.pdf upload karo", "upload_file"),
    ("form submit karo", "submit_form"),
    ("submit the form", "submit_form"),
])
def test_form_commands_plan_gated_steps(command, action):
    plan = match_desktop_command(command)
    assert plan is not None, command
    assert plan.args.get("action") == action
    assert any(s.expect.startswith("form:")
               for s in plan.steps)


@pytest.mark.parametrize("command", [
    "otp 123456 form mein daal do",
    "password type karo form mein",
    "cvv daal ke submit karo",
])
def test_secret_form_commands_plan_nothing(command):
    plan = match_desktop_command(command)
    assert plan is None or not any(
        s.expect.startswith("form:") for s in plan.steps)


# ------------------------------------------------- answers builder
def test_prompt_public_no_memory():
    prompt, sens = build_answer_prompt(
        "what is the capital of Japan")
    assert sens == "public"
    assert prompt.endswith("\n\nUser: what is the capital of Japan")
    assert "Memory:" not in prompt


def test_prompt_memory_forces_personal_and_included():
    # At base this returned public and dropped the memory.
    prompt, sens = build_answer_prompt(
        "what is the capital of Japan",
        memory_context="user lives in Thane")
    assert sens == "personal"
    assert "Memory:\nuser lives in Thane" in prompt


def test_prompt_declarative_personal_content():
    prompt, sens = build_answer_prompt(
        "your exam is on 15 March, confirm karo")
    assert sens == "personal"


def test_prompt_secret_masked_and_personal():
    secret = "sk-" + "a" * 24
    prompt, sens = build_answer_prompt(
        f"mera token {secret} hai kya")
    assert sens == "personal" and secret not in prompt


def test_prompt_corrupt_fields_fail_personal():
    prompt, sens = build_answer_prompt(None, memory_context=42)
    assert sens == "personal"
    assert prompt.endswith("User: ")


def test_prompt_length_bounded():
    prompt, _ = build_answer_prompt("x " * 20000)
    assert len(prompt) < 12000


def test_messages_built_on_prompt_parity():
    for text, memory in [
            ("what is the capital of Japan", ""),
            ("mera exam kab hai", "exam on 15 March"),
            ("why is the sky blue", "user likes cricket")]:
        msgs, msens, lang = build_answer_messages(
            text, memory_context=memory)
        prompt, sens = build_answer_prompt(
            text, language=lang, memory_context=memory)
        assert msens == sens
        system, _, body = prompt.partition("\n\n")
        assert msgs[0] == {"role": "system", "content": system}
        expected_user = body if body.startswith("Memory:\n") \
            else body[len("User: "):]
        assert msgs[-1] == {"role": "user",
                            "content": expected_user}


def test_messages_prev_personal_upgrades_public_base():
    msgs, sens, _ = build_answer_messages(
        "aur batao", prev=("mera exam kab hai",
                           "15 March ko hai", "personal"))
    assert sens == "personal"
    assert msgs[1]["content"] == "mera exam kab hai"


def test_messages_correction_secret_masked_personal():
    secret = "sk-" + "b" * 24
    msgs, sens, _ = build_answer_messages(
        "why is the sky blue", correction=f"token {secret}",
        previous_answer="because scattering")
    assert sens == "personal"
    assert secret not in str(msgs)


def test_prompt_language_and_detail_shapes():
    prompt, sens = build_answer_prompt(
        "explain photosynthesis in detail", language="en")
    assert "thorough" in prompt and sens == "public"
    prompt, _ = build_answer_prompt(
        "aakash nila ka asto", language="mr-roman")
    assert "Marathi" in prompt
