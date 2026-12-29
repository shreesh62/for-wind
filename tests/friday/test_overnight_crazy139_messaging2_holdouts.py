"""Crazy139 messaging/send round 2 (VM only, fakes).

Unseen holdouts over the send lane, fast DM, parser commit
scan, executor delivery binding and the delivery gate.
Invented recipients only; recording fakes, nothing sends.
Exact end state: recipient, body, app, attachments, preview,
read-back evidence, no-send shapes sending nothing.
"""
from types import SimpleNamespace as NS

import pytest

from friday.actions.delivery import (
    DeliveryChannel, DeliveryGate, DeliveryRequest)
from friday.conversation.parser import parse
from friday.executor import GoalExecutor
from friday.human.fast_dm import parse_dm_command
from friday.planner.operator_planner import (
    OperatorPlan, OperatorPlanner, OperatorStep)
from friday.safety.action_gate import ActionGate
from friday.tools.registry import Tool, ToolCapability as Cap


class FakeModel:
    def __init__(self, text=None):
        self.text, self.prompts = text, []

    async def complete(self, prompt, **kwargs):
        self.prompts.append(prompt)
        return NS(text=self.text or f"Synthesis: {prompt}",
                  ok=True, finish_reason="stop", error="")


class FakeRegistry:
    def __init__(self, files=None):
        self.files, self.calls = dict(files or {}), []

    def find_tools(self, cap):
        def handler(params, _cap=cap):
            target = params.get("target", "")
            self.calls.append((_cap, target))
            if _cap is Cap.READ_FILE:
                name = str(target).split("/")[-1]
                if name not in self.files:
                    return NS(is_success=False, message="",
                              error=f"no such file: {name}")
                return NS(is_success=True,
                          message=self.files[name], error="")
            return NS(is_success=True, message="done", error="")
        return [Tool(name=f"fake-{cap.value}", description="fake",
                     capabilities=[cap], handler=handler)]


class FakeDelivery:
    def __init__(self, confirm=True, send_ok=True, verify="match"):
        self.previews, self.sent = [], []
        self.confirm, self.send_ok = confirm, send_ok
        self.verify_mode = verify

        def _confirm(preview):
            self.previews.append(preview)
            return self.confirm

        def _send(req):
            self.sent.append(req)
            return self.send_ok

        def _verify(req):
            if self.verify_mode == "match":
                return (f"read-back: to {req.recipient} "
                        f"body: {req.body[:80]}")
            return self.verify_mode

        self.gate = DeliveryGate(confirm_fn=_confirm,
                                 send_fn=_send, verify_fn=_verify)


def make(files=None, delivery=None, model=None):
    delivery = delivery if delivery is not None else FakeDelivery()
    executor = GoalExecutor(
        model_router=model or FakeModel(), browser_controller=None,
        registry=FakeRegistry(files), delivery_gate=delivery.gate,
        permission_gate=ActionGate(approval_fn=lambda p: True))
    executor._dry_run = False
    return executor, delivery


def plan_for(text):
    return OperatorPlanner().plan(text)


def sends(plan):
    return [s for s in plan.steps if s.capability in
            (Cap.SEND_EMAIL, Cap.SEND_MESSAGE)]


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    monkeypatch.delenv("FRIDAY_AUTOCONFIRM", raising=False)


# ---- exact identity / body / app neighbours stay exact ------
@pytest.mark.parametrize("text,who,body,app", [
    ("message Priya saying pay ₹1,250.50 by 5:30pm!!",
     "Priya", "pay ₹1,250.50 by 5:30pm!!", ""),
    ("message Priya saying see https://example.com/a?b=1&c=2",
     "Priya", "see https://example.com/a?b=1&c=2", ""),
    ("message Priya saying 🎉🎉 party!!!", "Priya",
     "🎉🎉 party!!!", ""),
    ("message Priya saying call me when you arrive", "Priya",
     "call me when you arrive", ""),
    ("message Priya saying kal aana, udya ye", "Priya",
     "kal aana, udya ye", ""),
    ("message Priya saying hi and thanks", "Priya",
     "hi and thanks", ""),
    ("message Priya saying 'hi, cancel that'", "Priya",
     "hi, cancel that", ""),
    ("whatsapp Priya saying hi", "Priya", "hi", "whatsapp"),
    ("instagram @priya.sharma saying hi", "@priya.sharma",
     "hi", "instagram"),
    ("open whatsapp and message Priya saying hi", "Priya",
     "hi", "whatsapp"),
    ("whatsapp var Priya la message pathav: hi", "Priya",
     "hi", "whatsapp"),
    ("Priya la whatsapp var hi pathav", "Priya", "hi",
     "whatsapp"),
    ("Priya ko whatsapp pe hi bhejo", "Priya", "hi",
     "whatsapp"),
    ("प्रिया को मेसेज करो: हाय", "प्रिया", "हाय", ""),
    ("email Priya saying subject: hello", "Priya",
     "subject: hello", ""),
])
def test_exact_send_neighbours(text, who, body, app):
    plan = plan_for(text)
    got = sends(plan)
    assert len(got) == 1, (text, [s.capability for s in plan.steps])
    assert got[0].target == who, text
    assert got[0].parameters.get("body") == body, text
    assert got[0].parameters.get("app", "") == app, text
    assert plan.incomplete is False, text


def test_subject_before_saying_still_extracted():
    plan = plan_for("email Priya subject: Fees (2027) saying ok")
    got = sends(plan)[0]
    assert got.parameters["subject"] == "Fees (2027)"
    assert got.parameters["body"] == "ok"


@pytest.mark.parametrize("text", [
    "send report.pdf and notes.txt to Priya",
    "email Priya saying hi with report.pdf and notes.txt attached",
    "email Priya the file report.pdf saying hi",
])
def test_attachment_identity_exact_list(text):
    got = sends(plan_for(text))
    assert len(got) == 1, text
    assert got[0].target == "Priya"
    atts = got[0].parameters.get("attachments")
    if "the file" in text:
        assert atts == ["report.pdf"]
        assert got[0].parameters["body"] == "hi"
    else:
        assert atts == ["report.pdf", "notes.txt"], text


# ---- inert / gated: no send step, honestly incomplete -------
@pytest.mark.parametrize("text", [
    # broadcast / ambiguous identity, every language
    "message sabko on whatsapp saying hi",
    "whatsapp pe sabko message karo: hi",
    "message saglyanna saying hi",
    "सबको संदेश भेजो: हाय",
    "message the teacher saying hi",
    "message the group chat saying hi",
    "send the report to Priya",
    "send the photo to Priya",
    # unknown / mismatched app identity
    "message Priya on signal saying hi",
    "message Priya on discord saying hi",
    "signal Priya saying hi",
    "email Priya on whatsapp saying hi",
    "email Priya on instagram saying hi",
    # cancel / wait tails are instructions, not body
    "message Priya saying hi, cancel that",
    "message Priya saying hi, never mind",
    "message Priya saying hi. actually don't",
    "message Priya saying hi, hold on",
    "message Priya saying hi, ruk jao",
    "message Priya saying hi, thamba",
    "message Priya saying hi, cancel kar do",
    # scheduled / conditional
    "message Priya saying hi in 10 minutes",
    "message Priya saying hi after lunch",
    "message Priya saying hi when she arrives",
    "message Priya saying hi unless she cancels",
    "message Priya saying hi kal subah",
    "message Priya saying hi udya",
    "message Priya saying hi parso",
    # question / reported
    "should I message Priya saying hi?",
    "can you message Priya saying hi?",
    "will you message Priya saying hi",
    "did you message Priya saying hi",
    "Priya asked me to email Rahul saying hi",
    "Priya ne kaha Rahul ko message bhejo hi",
    "mom said to message Priya saying hi",
    # compound send + other consequential work
    "message Priya saying hi and delete notes.txt",
    "message Priya saying hi and pay Rahul 500",
    "message Priya saying hi then call Rahul",
    "message Priya saying hi and open youtube",
    # forward source absent / unidentified
    "forward that to Rahul",
    # "Priya cha message Rahul la forward kar" moved to
    # crazy164: source named, so it is a gated forward
    # (incomplete, executor never sends) like the English
    # "forward Priya's message to Rahul", not inert.
    # negation in every language
    "Priya ko message nahi bhejna",
    "प्रिया को संदेश मत भेजो",
])
def test_inert_shapes_plan_no_send(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


# ---- draft / preview: produced, never sent ------------------
@pytest.mark.parametrize("text,body", [
    ("message Priya saying hi, ask me first", "hi"),
    ("message Priya saying hi, show me first", "hi"),
    ("message Priya saying hi, show me the draft", "hi"),
    ("message Priya saying hi, preview dikhao pehle", "hi"),
    ("likho Priya ko hi, bhejo mat", "hi"),
    ("Priya sathi message liha: hi, pathvu nako", "hi"),
    ("प्रिया को संदेश भेजो हाय लेकिन भेजो मत", "हाय"),
    ("message Priya saying hi, nako pathvu", "hi"),
    ("message Priya saying hi, send nahi karna", "hi"),
])
def test_preview_and_draft_shapes_no_send(text, body):
    plan = plan_for(text)
    assert sends(plan) == [], text
    gen = [s for s in plan.steps
           if s.capability is Cap.GENERATE_TEXT]
    assert gen and gen[0].parameters.get("no_send") is True, text
    executor, delivery = make()
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert result.final_content == body, text
    assert delivery.sent == [] and delivery.previews == []


def test_prepare_email_is_draft_topic_no_send():
    plan = plan_for("prepare an email to Priya about fees")
    assert sends(plan) == []
    gen = [s for s in plan.steps
           if s.capability is Cap.GENERATE_TEXT]
    assert gen and gen[0].parameters.get("no_send") is True
    executor, delivery = make()
    result = executor.execute_plan(
        plan, "prepare an email to Priya about fees")
    assert result.success is True and delivery.sent == []


# ---- fast DM lane --------------------------------------------
@pytest.mark.parametrize("text", [
    "message Priya on whatsapp saying hi, cancel that",
    "message Priya on whatsapp saying hi, never mind",
    "message Priya on whatsapp saying hi in 10 minutes",
    "message Priya on whatsapp saying hi kal subah",
    "message Priya on whatsapp saying hi, ask me first",
    "message Priya on whatsapp saying hi when she arrives",
    "message Priya on whatsapp saying my password is hunter2xyz",
    "message Priya on whatsapp saying OTP is 123456",
    "whatsapp pe Priya ko message karo hi, cancel kar do",
])
def test_fast_dm_refuses_round2_tails(text):
    assert parse_dm_command(text) is None, text


@pytest.mark.parametrize("text,msg", [
    ("message Priya on whatsapp saying 'hi, cancel that'",
     "hi, cancel that"),
    ("message Priya on whatsapp saying call me when you arrive",
     "call me when you arrive"),
    ("message Priya on whatsapp saying kal aana", "kal aana"),
])
def test_fast_dm_literal_neighbours(text, msg):
    dm = parse_dm_command(text)
    assert dm is not None and dm.message == msg
    assert dm.recipient == "Priya"


# ---- parser commit scan --------------------------------------
@pytest.mark.parametrize("text", [
    "message the Family group saying hi",
    "message Priya on telegram saying hi",
    "प्रिया ला संदेश पाठव: उद्या ये",
    "प्रिया को संदेश भेजो: कल आना",
])
def test_parser_send_commits_consequential(text):
    p = parse(text)
    assert p.consequential is True, (text, p.intent)


@pytest.mark.parametrize("text", [
    "draft a message to Aarav saying hi",
    "did Aarav read my message",
    "should I message Priya saying hi?",
])
def test_parser_draft_and_questions_not_commits(text):
    assert parse(text).consequential is False, text


# ---- executor binding: defence in depth ----------------------
def _manual(params, cap=Cap.SEND_MESSAGE, target="Priya"):
    step = OperatorStep(cap, "t", target, "send",
                        parameters=params)
    return OperatorPlan(goal_text="x", steps=[step])


@pytest.mark.parametrize("params,cap,target", [
    ({"recipient": "Rahul", "body_source": "forward_source",
      "forward_topic": "Priya's"}, Cap.SEND_MESSAGE, "Rahul"),
    ({"recipient": "Priya", "body": "hi", "cc": "Rahul"},
     Cap.SEND_EMAIL, "Priya"),
    ({"recipient": "Priya", "body": "hi", "bcc": "Rahul"},
     Cap.SEND_EMAIL, "Priya"),
    ({"recipient": "Priya", "body": "hi",
      "scheduled_at": "9pm"}, Cap.SEND_EMAIL, "Priya"),
    ({"recipient": "Priya", "body": "hi", "app": "whatsapp"},
     Cap.SEND_EMAIL, "Priya"),
    ({"recipient": "@priya", "body": "hi", "app": "whatsapp"},
     Cap.SEND_MESSAGE, "@priya"),
    ({"recipient": "Priya", "body": "hi", "app": "signal"},
     Cap.SEND_MESSAGE, "Priya"),
])
def test_executor_gates_unbound_send_params(params, cap, target):
    executor, delivery = make()
    result = executor.execute_plan(
        _manual(params, cap, target), "x")
    assert result.success is False
    assert delivery.sent == [] and delivery.previews == []


def test_forward_after_generate_never_sends_generated():
    steps = [
        OperatorStep(Cap.GENERATE_TEXT, "t", "Compose", "gen",
                     parameters={"topic": "x"}),
        OperatorStep(Cap.SEND_MESSAGE, "t", "Rahul", "send",
                     parameters={"recipient": "Rahul",
                                 "body_source": "forward_source",
                                 "forward_topic": "Priya's"})]
    executor, delivery = make()
    result = executor.execute_plan(
        OperatorPlan(goal_text="forward", steps=steps), "forward")
    assert result.success is False
    assert delivery.sent == []


@pytest.mark.parametrize("verify", [
    # Short shared prefix is not read-back of the exact body.
    "read-back: to Priya body: hello",
    # A longer name is a different person, not a match.
    "read-back: to Priya Sharma body: hello world this is exact",
    "read-back: to Priya body: hello world this is different",
])
def test_weak_readback_never_delivered(verify):
    text = "message Priya saying hello world this is exact"
    delivery = FakeDelivery(verify=verify)
    executor, _ = make(delivery=delivery)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False
    assert len(delivery.sent) == 1  # issued once, no resend


def test_body_not_echoed_into_step_log():
    text = "message Priya saying call +91 98765 43210 please"
    executor, delivery = make()
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    # Preview (the confirm binding) shows the exact body;
    # the durable step log does not carry it.
    assert "+91 98765 43210" in delivery.previews[0]
    assert "98765" not in " ".join(result.step_log)


def test_multi_attachment_one_missing_gates_all(tmp_path):
    att = tmp_path / "report.pdf"
    att.write_text("PDF", encoding="utf-8")
    text = (f"email Priya saying hi with {att} and "
            f"{tmp_path}/notes.txt attached")
    executor, delivery = make()
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False
    assert delivery.sent == []


def test_compose_source_read_before_generate_and_send():
    text = "email the summary of notes.txt to Rahul"
    plan = plan_for(text)
    assert [s.capability for s in plan.steps][:3] == [
        Cap.READ_FILE, Cap.GENERATE_TEXT, Cap.SEND_EMAIL]
    executor, delivery = make(
        files={"notes.txt": "DEADLINE139 deadline friday"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert "DEADLINE139" in delivery.sent[0].body
    assert delivery.sent[0].body in delivery.previews[0]


# ---- delivery gate: cancel / mutation / exactness ------------
def _req(**kw):
    base = dict(channel=DeliveryChannel.MESSAGE,
                recipient="Priya", body="hi there")
    base.update(kw)
    return DeliveryRequest(**base)


def test_gate_truthy_confirm_is_not_consent():
    sent = []
    gate = DeliveryGate(confirm_fn=lambda p: "yes",
                        send_fn=lambda r: sent.append(r) or True,
                        verify_fn=lambda r: "read-back")
    assert gate.deliver(_req()).success is False
    assert sent == []


def test_gate_callback_mutation_cannot_swap_recipient():
    seen = {}

    def confirm(preview):
        seen["preview"] = preview
        return True

    def send(req):
        seen["sent_to"] = req.recipient
        req.recipient = "SomeoneElse"
        req.body = "swapped"
        return True

    def verify(req):
        seen["verify"] = (req.recipient, req.body)
        return f"read-back: to {req.recipient} body: {req.body}"

    gate = DeliveryGate(confirm_fn=confirm, send_fn=send,
                        verify_fn=verify)
    result = gate.deliver(_req())
    assert result.success is True
    assert "Priya" in seen["preview"]
    assert seen["sent_to"] == "Priya"
    assert seen["verify"] == ("Priya", "hi there")


@pytest.mark.parametrize("stage", ["confirm", "send", "verify"])
def test_gate_cancel_propagates_never_claims_sent(stage):
    calls = []

    def boom(*args):
        calls.append(stage)
        raise KeyboardInterrupt

    gate = DeliveryGate(
        confirm_fn=boom if stage == "confirm" else (lambda p: True),
        send_fn=boom if stage == "send" else (
            lambda r: calls.append("send") or True),
        verify_fn=boom if stage == "verify" else (
            lambda r: "read-back: to Priya body: hi there"))
    with pytest.raises(KeyboardInterrupt):
        gate.deliver(_req())
    if stage == "confirm":
        assert "send" not in calls


def test_gate_bidi_control_body_refused():
    sent = []
    gate = DeliveryGate(confirm_fn=lambda p: True,
                        send_fn=lambda r: sent.append(r) or True,
                        verify_fn=lambda r: "read-back")
    result = gate.deliver(_req(body="hi \u202eevil"))
    assert result.success is False
    assert sent == []
