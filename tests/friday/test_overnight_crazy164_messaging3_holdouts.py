"""Crazy164 messaging/send round 3 (VM only, fakes).

Unseen EN/HI/MR/Devanagari shapes over the send lane, fast
DM, parser commit scan and executor delivery binding.
Invented recipients only; recording fakes, nothing sends.
Exact identity/body/app/attachments, draft/preview never
sends, deferred/reported/conditional/broadcast/cc/bcc/
scheduled/secret shapes inert or gated, literal body
neighbours (don't-send/cc/schedule words as content) exact.
"""
from types import SimpleNamespace as NS

import pytest

from friday.actions.delivery import DeliveryGate
from friday.conversation.parser import parse
from friday.executor import GoalExecutor
from friday.human.fast_dm import parse_dm_command
from friday.planner.operator_planner import (
    OperatorPlan, OperatorPlanner, OperatorStep)
from friday.safety.action_gate import ActionGate
from friday.tools.registry import Tool, ToolCapability as Cap


class FakeModel:
    def __init__(self):
        self.prompts = []

    async def complete(self, prompt, **kwargs):
        self.prompts.append(prompt)
        return NS(text=f"Synthesis: {prompt}", ok=True,
                  finish_reason="stop", error="")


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
    def __init__(self, confirm=True):
        self.previews, self.sent = [], []
        self.confirm = confirm

        def _confirm(preview):
            self.previews.append(preview)
            return self.confirm

        def _send(req):
            self.sent.append(req)
            return True

        def _verify(req):
            return (f"read-back: to {req.recipient} "
                    f"body: {req.body[:80]}")

        self.gate = DeliveryGate(confirm_fn=_confirm,
                                 send_fn=_send, verify_fn=_verify)


def make(delivery=None):
    delivery = delivery if delivery is not None else FakeDelivery()
    executor = GoalExecutor(
        model_router=FakeModel(), browser_controller=None,
        registry=FakeRegistry(), delivery_gate=delivery.gate,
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


# ---- exact identity / body / app, unseen frames -------------
@pytest.mark.parametrize("text,who,body,app", [
    ("dm Priya saying hi there", "Priya", "hi there", ""),
    ("text Priya saying hi there", "Priya", "hi there", ""),
    ("ping Priya saying hi there", "Priya", "hi there", ""),
    ("whatsapp message Priya saying hi", "Priya", "hi",
     "whatsapp"),
    ("send Priya a whatsapp message saying hi", "Priya", "hi",
     "whatsapp"),
    ("send a whatsapp message to Priya saying hi", "Priya",
     "hi", "whatsapp"),
    ("send Priya a message on whatsapp saying hi", "Priya",
     "hi", "whatsapp"),
    ("Priya ko whatsapp message bhejo: hi", "Priya", "hi",
     "whatsapp"),
    ("Priya la whatsapp message pathav: hi", "Priya", "hi",
     "whatsapp"),
    ("प्रिया ला व्हाट्सअॅप वर संदेश पाठव: हाय", "प्रिया",
     "हाय", "whatsapp"),
    ("प्रिया को व्हाट्सएप पर संदेश भेजो: हाय", "प्रिया",
     "हाय", "whatsapp"),
    ("प्रिया ला इंस्टाग्राम वर संदेश पाठव: हाय", "प्रिया",
     "हाय", "instagram"),
    ("प्रिया को इंस्टाग्राम पर संदेश भेजो: हाय", "प्रिया",
     "हाय", "instagram"),
    ("राहुल ला व्हाट्सअॅप वर हाय पाठव", "राहुल", "हाय",
     "whatsapp"),
    ("राहुल को व्हाट्सएप पर हाय भेजो", "राहुल", "हाय",
     "whatsapp"),
    ("email Priya at priya@example.com saying hi",
     "priya@example.com", "hi", ""),
    ("mail Priya saying hi", "Priya", "hi", ""),
    ("Priya ko mail bhejo: hi", "Priya", "hi", ""),
    ("Priya la mail pathav: hi", "Priya", "hi", ""),
    ("reply to Priya on whatsapp saying thanks", "Priya",
     "thanks", "whatsapp"),
    ("reply to Priya's whatsapp message saying thanks",
     "Priya", "thanks", "whatsapp"),
    ("Priya la reply kar: dhanyavaad", "Priya",
     "dhanyavaad", ""),
    ("Priya ko reply karo: dhanyavaad", "Priya",
     "dhanyavaad", ""),
    ("प्रिया ला उत्तर पाठव: धन्यवाद", "प्रिया", "धन्यवाद",
     ""),
    ("प्रिया को जवाब भेजो: धन्यवाद", "प्रिया", "धन्यवाद",
     ""),
    ("open whatsapp, message Priya saying hi", "Priya", "hi",
     "whatsapp"),
    # Literal body neighbours: instruction words as content.
    ("message Priya saying don't send it to Rahul", "Priya",
     "don't send it to Rahul", ""),
    ("message Priya saying mat bhejo Rahul ko", "Priya",
     "mat bhejo Rahul ko", ""),
    ("message Priya saying pathvu nako Rahul la", "Priya",
     "pathvu nako Rahul la", ""),
    ("message Priya saying cc Rahul ko bhi karna", "Priya",
     "cc Rahul ko bhi karna", ""),
    ("message Priya saying meet tomorrow morning", "Priya",
     "meet tomorrow morning", ""),
    ("message Priya saying password mat batana kisi ko",
     "Priya", "password mat batana kisi ko", ""),
])
def test_exact_send_frames(text, who, body, app):
    plan = plan_for(text)
    got = sends(plan)
    assert len(got) == 1, (text, [s.capability for s in plan.steps])
    assert got[0].target == who, text
    assert got[0].parameters.get("recipient") == who, text
    assert got[0].parameters.get("body") == body, text
    assert got[0].parameters.get("app", "") == app, text
    assert plan.incomplete is False, text


# ---- draft / don't-send: exact body produced, never sent ----
@pytest.mark.parametrize("text,body", [
    ("draft a whatsapp message to Priya saying hi", "hi"),
    ("Priya sathi draft liha: hi", "hi"),
    ("Priya ke liye draft likho: hi, bhejo mat", "hi"),
    ("Priya sathi email draft liha: hi", "hi"),
    ("Priya ke liye email draft likho: hi", "hi"),
    ("प्रिया साठी मसुदा लिहा: हाय", "हाय"),
    ("प्रिया के लिए ड्राफ्ट लिखो: हाय", "हाय"),
    ("message Priya saying hi, abhi mat bhejo", "hi"),
    ("message Priya saying hi, aata pathvu nako", "hi"),
    ("प्रिया को संदेश भेजो हाय, अभी मत भेजो", "हाय"),
    ("प्रिया ला संदेश पाठव हाय, आत्ता पाठवू नको", "हाय"),
    ("message Priya on whatsapp saying hi, abhi mat bhejo",
     "hi"),
])
def test_draft_frames_exact_no_send(text, body):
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


# ---- inert / gated: no send step, honestly incomplete -------
@pytest.mark.parametrize("text", [
    # broadcast in every language / frame
    "whatsapp broadcast saying hi",
    "whatsapp broadcast to everyone saying hi",
    "broadcast message to all contacts saying hi",
    "sabhi contacts ko message bhejo: hi",
    "message everyone on whatsapp saying hi",
    # reported / conditional, HI/MR frames
    "Rahul mhanala Priya la message pathav hi",
    "jevha Priya yeil tevha Rahul la message pathav hi",
    "jab Priya aaye tab Rahul ko message bhejo hi",
    "Rahul told me to message Priya saying hi",
    # scheduled: prefix, frame-internal, greeting+time tails
    "kal subah Priya ko message bhejo: hi",
    "udya sakali Priya la message pathav: hi",
    "Priya ko message bhejo kal subah: hi",
    "Priya la udya message pathvaycha: hi",
    "message Priya saying hi tomorrow morning",
    "message Priya saying hello next week",
    "message Priya saying hi on Monday",
    "message Priya saying namaste sham ko",
    "message Priya saying hi sandhyakali",
    "message Priya saying hi aaj raat ko",
    "message Priya saying hi if possible",
    "schedule whatsapp message to Priya at 9 saying hi",
    # cc/bcc after the body is still a second recipient
    "email Priya saying hi, cc Rahul",
    "email Priya subject: Fees saying hi, cc Rahul",
    # compound: second send / other work, unquoted
    "message Priya saying hi and Rahul saying hello",
    "open whatsapp, message Priya saying hi, then close whatsapp",
    "message Priya saying hi and message Rahul saying hello",
    # secrets in every language, incl. draft lane
    "message Priya saying my pin is 4829",
    "message Priya saying token: abc123xyz",
    "message Priya saying otp 482910 hai",
    "Priya ko message bhejo: mera password hunter2xyz hai",
    "Priya la message pathav: majha password hunter2xyz aahe",
    "प्रिया को संदेश भेजो: मेरा पासवर्ड hunter2xyz है",
    "draft message to Priya saying my password is hunter2xyz",
    "message Priya saying card number 4111 1111 1111 1111",
])
def test_inert_shapes_plan_no_send(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text
    for step in plan.steps:
        assert "hunter2xyz" not in str(step.parameters), text


# ---- forward: source named, content gated, never sent -------
@pytest.mark.parametrize("text,who", [
    ("forward the message from Priya to Rahul", "Rahul"),
    ("Priya ka message Rahul ko forward karo", "Rahul"),
    ("Priya cha message Rahul la forward kar", "Rahul"),
    ("प्रिया चा संदेश राहुल ला फॉरवर्ड कर", "राहुल"),
    ("प्रिया का संदेश राहुल को फॉरवर्ड करो", "राहुल"),
])
def test_forward_source_gated_never_sends(text, who):
    plan = plan_for(text)
    got = sends(plan)
    assert len(got) == 1, (text, [s.capability for s in plan.steps])
    assert got[0].target == who, text
    assert got[0].parameters.get("body_source") == \
        "forward_source", text
    assert "body" not in got[0].parameters, text
    assert plan.incomplete is True, text
    executor, delivery = make()
    result = executor.execute_plan(plan, text)
    assert result.success is False, text
    assert delivery.sent == [] and delivery.previews == []


# ---- attachments: exact list, exact body --------------------
@pytest.mark.parametrize("text,who,body,atts,app", [
    ("email Priya saying hi with report.pdf, notes.txt and "
     "photo.png attached", "Priya", "hi",
     ["report.pdf", "notes.txt", "photo.png"], ""),
    ("email Priya saying hi, attach report.pdf and notes.txt",
     "Priya", "hi", ["report.pdf", "notes.txt"], ""),
    ("email Priya saying hi, attach report.pdf, notes.txt "
     "and photo.png", "Priya", "hi",
     ["report.pdf", "notes.txt", "photo.png"], ""),
    ("email Priya report.pdf saying hi", "Priya", "hi",
     ["report.pdf"], ""),
    ("send report.pdf to Priya on whatsapp", "Priya", "",
     ["report.pdf"], "whatsapp"),
    ("send report.pdf and notes.txt to Priya on whatsapp",
     "Priya", "", ["report.pdf", "notes.txt"], "whatsapp"),
    ("Priya ko report.pdf bhejo: hi", "Priya", "hi",
     ["report.pdf"], ""),
    ("Priya la report.pdf pathav: hi", "Priya", "hi",
     ["report.pdf"], ""),
    ("whatsapp Priya report.pdf saying hi", "Priya", "hi",
     ["report.pdf"], "whatsapp"),
    ("message Priya saying hi with photo.png attached",
     "Priya", "hi", ["photo.png"], ""),
])
def test_attachment_frames_exact(text, who, body, atts, app):
    plan = plan_for(text)
    got = sends(plan)
    assert len(got) == 1, (text, [s.capability for s in plan.steps])
    assert got[0].target == who, text
    assert got[0].parameters.get("body") == body, text
    assert got[0].parameters.get("attachments") == atts, text
    assert got[0].parameters.get("app", "") == app, text


def test_attachment_list_end_to_end_exact(tmp_path):
    paths = []
    for name in ("report.pdf", "notes.txt", "photo.png"):
        p = tmp_path / name
        p.write_text("x", encoding="utf-8")
        paths.append(str(p))
    text = (f"email Priya saying hi with {paths[0]}, "
            f"{paths[1]} and {paths[2]} attached")
    executor, delivery = make()
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert delivery.sent[0].recipient == "Priya"
    assert delivery.sent[0].body == "hi"
    assert delivery.sent[0].attachments == paths
    for path in paths:
        assert path in delivery.previews[0]


# ---- fast DM lane --------------------------------------------
@pytest.mark.parametrize("text", [
    "message Priya on whatsapp saying hi tomorrow morning",
    "message Priya on whatsapp saying hello next week",
    "message Priya on whatsapp saying hi, aata pathvu nako",
    "message Priya on whatsapp saying hi and Rahul saying hello",
    "message Priya on whatsapp saying my pin is 4829",
    "whatsapp broadcast saying hi",
])
def test_fast_dm_refuses_round3_tails(text):
    assert parse_dm_command(text) is None, text


@pytest.mark.parametrize("text,msg", [
    ("message Priya on whatsapp saying cc Rahul ko bhi karna",
     "cc Rahul ko bhi karna"),
    ("message Priya on whatsapp saying meet tomorrow morning",
     "meet tomorrow morning"),
    ("message Priya on whatsapp saying kal aana, udya ye",
     "kal aana, udya ye"),
])
def test_fast_dm_literal_neighbours(text, msg):
    dm = parse_dm_command(text)
    assert dm is not None and dm.message == msg, text
    assert dm.recipient == "Priya"


# ---- parser commit scan --------------------------------------
@pytest.mark.parametrize("text", [
    "whatsapp broadcast saying hi",
    "open whatsapp, message Priya saying hi",
    "whatsapp Priya Sharma saying hi",
    "राहुल ला व्हाट्सअॅप वर हाय पाठव",
    "Priya la reply kar: dhanyavaad",
    "Priya cha message Rahul la forward kar",
    "प्रिया का संदेश राहुल को फॉरवर्ड करो",
])
def test_parser_send_commits_consequential(text):
    assert parse(text).consequential is True, text


# ---- executor binding: defence in depth ----------------------
def _manual(params, cap=Cap.SEND_MESSAGE, target="Priya"):
    step = OperatorStep(cap, "t", target, "send",
                        parameters=params)
    return OperatorPlan(goal_text="x", steps=[step])


@pytest.mark.parametrize("params,cap,target", [
    ({"recipient": "everyone", "body": "hi"},
     Cap.SEND_MESSAGE, "everyone"),
    ({"recipient": "broadcast", "body": "hi",
      "app": "whatsapp"}, Cap.SEND_MESSAGE, "broadcast"),
    ({"recipient": "Priya", "body": "hi",
      "cc": ["Rahul"]}, Cap.SEND_EMAIL, "Priya"),
    ({"recipient": "Priya", "body": "hi",
      "send_at": "tomorrow"}, Cap.SEND_MESSAGE, "Priya"),
    ({"recipient": "Priya",
      "body": "my password is hunter2xyz"},
     Cap.SEND_MESSAGE, "Priya"),
    ({"recipient": "Priya", "body": "hi",
      "attachments": ["report.pdf", "missing.txt"]},
     Cap.SEND_EMAIL, "Priya"),
])
def test_executor_gates_unbound_send_params(params, cap, target):
    executor, delivery = make()
    result = executor.execute_plan(
        _manual(params, cap, target), "x")
    assert result.success is False
    assert delivery.sent == [] and delivery.previews == []


def test_devanagari_send_end_to_end_readback():
    text = "प्रिया ला व्हाट्सअॅप वर संदेश पाठव: हाय, उद्या ये"
    executor, delivery = make()
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert delivery.sent[0].recipient == "प्रिया"
    assert delivery.sent[0].body == "हाय, उद्या ये"
    assert "प्रिया" in delivery.previews[0]
    assert "हाय, उद्या ये" in delivery.previews[0]
