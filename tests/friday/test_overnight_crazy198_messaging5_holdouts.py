"""Crazy198 messaging/send round 5 (VM only, fakes).

Deeper holdouts past crazy180: ji-honorific identity, greeting
body-before-verb Indic frames, quantifier broadcast groups,
exact body vs trailing time words (content stays literal,
greeting+when defers), Indic draft tails, greeting+daypart/
event deferral, spaced/quoted/secret attachment identity,
forward to a named group/app, edit/unsend/report/star/read
management in EN/HI/MR/Devanagari, maybe/reported/conditional
inert, executor manual broadcast/maybe recipients and
login-wall evidence. Invented recipients only; nothing
sends for real (T21 gated).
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
    async def complete(self, prompt, **kwargs):
        return NS(text=f"Synthesis: {prompt}", ok=True,
                  finish_reason="stop", error="")


class FakeRegistry:
    def find_tools(self, cap):
        return [Tool(
            name=f"fake-{cap.value}", description="fake",
            capabilities=[cap],
            handler=lambda params: NS(
                is_success=True, message="done", error=""))]


class FakeDelivery:
    def __init__(self, verify="match"):
        self.previews, self.sent = [], []
        self.verify_mode = verify

        def _confirm(preview):
            self.previews.append(preview)
            return True

        def _send(req):
            self.sent.append(req)
            return True

        def _verify(req):
            if self.verify_mode == "match":
                return (f"read-back: to {req.recipient} "
                        f"body: {req.body[:80]}")
            return self.verify_mode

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


# ---- ji honorific is recipient identity, never body --------
@pytest.mark.parametrize("text,who,body,app", [
    ("message Priya Sharma ji saying hi", "Priya Sharma ji",
     "hi", ""),
    ("message mummy ji saying hi", "mummy ji", "hi", ""),
    ("message papa ji saying hi", "papa ji", "hi", ""),
    ("Priya Sharma ji la message pathav: hi",
     "Priya Sharma ji", "hi", ""),
    ("mummy ji ko message bhejo: hi", "mummy ji", "hi", ""),
    ("message Priya Sharma ji on whatsapp saying hi",
     "Priya Sharma ji", "hi", "whatsapp"),
    ("message Dr Priya Sharma saying hi", "Dr Priya Sharma",
     "hi", ""),
    ("message Aai saying hi", "Aai", "hi", ""),
    ("आई ला संदेश पाठव: हाय", "आई", "हाय", ""),
    ("message College Friends group on whatsapp saying hi",
     "College Friends group", "hi", "whatsapp"),
    ("College Friends group la message pathav: hi",
     "College Friends group", "hi", ""),
    ("whatsapp group College Friends saying hi",
     "College Friends group", "hi", "whatsapp"),
])
def test_identity_exact_round5(text, who, body, app):
    plan = plan_for(text)
    got = sends(plan)
    assert len(got) == 1, (text, [s.capability for s in plan.steps])
    assert got[0].target == who, text
    assert got[0].parameters.get("recipient") == who, text
    assert got[0].parameters.get("body") == body, text
    assert got[0].parameters.get("app", "") == app, text
    assert plan.incomplete is False, text


@pytest.mark.parametrize("text,who", [
    ("message Priya Sharma ji on whatsapp saying hi",
     "Priya Sharma ji"),
    ("message mummy ji on whatsapp saying hi", "mummy ji"),
    ("message College Friends group on whatsapp saying hi",
     "College Friends group"),
])
def test_fast_dm_identity_exact_round5(text, who):
    dm = parse_dm_command(text)
    assert dm is not None and dm.recipient == who, text
    assert dm.message == "hi", text


# ---- greeting body before the Indic send verb --------------
@pytest.mark.parametrize("text,who,body", [
    ("Priya la hi pathav", "Priya", "hi"),
    ("Priya ko hello bhejo", "Priya", "hello"),
    ("Aai la hi pathav", "Aai", "hi"),
    ("papa ko hi bhejo", "papa", "hi"),
    ("Priya Sharma la namaste pathav", "Priya Sharma",
     "namaste"),
    ("प्रिया ला हाय पाठव", "प्रिया", "हाय"),
    ("आई ला हाय पाठव", "आई", "हाय"),
])
def test_greeting_before_verb_exact(text, who, body):
    got = sends(plan_for(text))
    assert len(got) == 1, text
    assert got[0].target == who, text
    assert got[0].parameters.get("body") == body, text


# ---- quantifier broadcast is never a named group -----------
@pytest.mark.parametrize("text", [
    "message every group saying hi",
    "message each group saying hi",
    "message every contact saying hi",
    "message sare group saying hi",
    "sagle group la message pathav: hi",
    "sarva group la message pathav: hi",
    "सगळ्या ग्रुप ला संदेश पाठव: हाय",
    "सर्व ग्रुप ला संदेश पाठव: हाय",
    "सभी ग्रुप को संदेश भेजो: हाय",
    "message group College Friends saying hi",
    "group Family la message pathav: hi",
    "message Priya's sister saying hi",
    "message Priya Sharma and Rahul Verma saying hi",
])
def test_broadcast_group_no_send(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text", [
    "message group Family on whatsapp saying hi",
    "message group College Friends on whatsapp saying hi",
    "message every group on whatsapp saying hi",
    "message each group on whatsapp saying hi",
    "message sagle group on whatsapp saying hi",
    "message kadachit Priya on whatsapp saying hi",
])
def test_fast_dm_broadcast_group_refuses(text):
    assert parse_dm_command(text) is None, text


# ---- exact body: time/attach words as content stay literal -
@pytest.mark.parametrize("text,body", [
    ("message Priya saying call me later", "call me later"),
    ("message Priya saying call me tomorrow",
     "call me tomorrow"),
    ("message Priya saying see you later", "see you later"),
    ("message Priya saying see you tomorrow",
     "see you tomorrow"),
    ("message Priya saying bhetu udya", "bhetu udya"),
    ("message Priya saying hi, call me later",
     "hi, call me later"),
    ("message Priya saying send it later", "send it later"),
    ("message Priya saying ratri bhetu", "ratri bhetu"),
    ("message Priya saying sakali call kar",
     "sakali call kar"),
    ("message Priya saying jevlyavar call kar",
     "jevlyavar call kar"),
    ("message Priya saying shubh ratri", "shubh ratri"),
    ("message Priya saying good night", "good night"),
    ("message Priya saying attach report.pdf",
     "attach report.pdf"),
    ("message Priya saying attach report.pdf please",
     "attach report.pdf please"),
    ("message Priya saying 'attach report.pdf'",
     "attach report.pdf"),
    ("email Priya saying attach report.pdf",
     "attach report.pdf"),
    ("message Priya saying draft it first please",
     "draft it first please"),
])
def test_body_content_words_literal(text, body):
    got = sends(plan_for(text))
    assert len(got) == 1, text
    assert got[0].parameters.get("body") == body, text
    assert not got[0].parameters.get("attachments"), text


def test_fast_dm_body_time_content_literal():
    dm = parse_dm_command(
        "message Priya on whatsapp saying call me later")
    assert dm is not None and dm.message == "call me later"


# ---- Indic draft tails: produced exact, never sent ---------
@pytest.mark.parametrize("text", [
    "message Priya saying hi, draft madhe thev",
    "message Priya saying hi, draft me rakho",
    "message Priya saying hi, draft karun thev",
    "message Priya saying hi, मसुद्यात ठेव",
    "message Priya saying hi, masudyat thev",
    "message Family group saying hi, draft madhe thev",
])
def test_draft_tails_indic_no_send(text):
    plan = plan_for(text)
    assert sends(plan) == [], text
    gen = [s for s in plan.steps
           if s.capability is Cap.GENERATE_TEXT]
    assert gen and gen[0].parameters.get("no_send") is True, text
    executor, delivery = make()
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert result.final_content == "hi", text
    assert delivery.sent == [] and delivery.previews == []


@pytest.mark.parametrize("text", [
    "message Priya on whatsapp saying hi, draft madhe thev",
    "message Priya on whatsapp saying hi, draft me rakho",
    "message Priya on whatsapp saying hi, मसुद्यात ठेव",
])
def test_fast_dm_draft_tails_indic_refuse(text):
    assert parse_dm_command(text) is None, text


# ---- greeting + daypart/event deferral, Indic forms --------
@pytest.mark.parametrize("text", [
    "message Priya saying hi ratri",
    "message Priya saying hi sakali",
    "message Priya saying hi subah",
    "message Priya saying hi shaam ko",
    "message Priya saying hi aaj sandhyakali",
    "message Priya saying namaste ratri",
    "message Priya saying hello sakali",
    "message Priya saying bye ratri",
    "message Priya saying hi parva",
    "message Priya saying hi pudhchya aathvadyat",
    "message Priya saying hi agle hafte",
    "message Priya saying hi jevlyavar",
    "message Priya saying hi jevan zalyavar",
    "message Priya saying hi khana khane ke baad",
    "message Priya saying hi ghari gelyavar",
    "message Priya saying hi ghar pahuchne par",
    "message Priya saying hi 9 vajlyavar",
    "message Priya saying hi 9 bajne par",
    "message Priya saying hi baad mein",
    "message Priya saying hi, ratri pathav",
    "message Priya saying hi, sakali pathav",
    "message Priya saying hi, jevlyavar pathav",
    "message Priya saying hi, ghari gelyavar pathav",
    "प्रिया को रात को संदेश भेजो: हाय",
    "प्रिया ला रात्री संदेश पाठव: हाय",
    "schedule message to Priya tomorrow saying hi",
    "Priya la udya message schedule kar: hi",
    "प्रिया ला उद्या संदेश शेड्यूल कर: हाय",
])
def test_deferred_indic_no_send(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text", [
    "message Priya on whatsapp saying hi ratri",
    "message Priya on whatsapp saying hi sakali",
    "message Priya on whatsapp saying hi jevlyavar",
    "message Priya on whatsapp saying hi, ratri pathav",
])
def test_fast_dm_deferred_indic_refuses(text):
    assert parse_dm_command(text) is None, text


def test_fast_dm_quoted_daypart_literal():
    dm = parse_dm_command(
        "message Priya on whatsapp saying 'hi ratri'")
    assert dm is not None and dm.message == "hi ratri"


# ---- attachment identity: spaced/quoted/list/secret --------
@pytest.mark.parametrize("text,body,atts", [
    ("email Priya Sharma saying hi with report.pdf attached",
     "hi", ["report.pdf"]),
    ("email Priya saying hi with my report.pdf attached",
     "hi", ["report.pdf"]),
    ("email Priya saying hi with report final.pdf attached",
     "hi", ["report final.pdf"]),
    ("email Priya saying hi with 'report final.pdf' attached",
     "hi", ["report final.pdf"]),
    ('email Priya saying hi with "report final.pdf" attached',
     "hi", ["report final.pdf"]),
    ("email Priya saying hi, attach 'report final.pdf' "
     "and notes.txt", "hi", ["report final.pdf", "notes.txt"]),
    ("send 'report final.pdf' to Priya saying hi",
     "hi", ["report final.pdf"]),
    ("email Priya saying hi, attach report.pdf; notes.txt",
     "hi", ["report.pdf", "notes.txt"]),
    ("message Priya saying hi with report.pdf attached "
     "and notes.txt attached",
     "hi", ["report.pdf", "notes.txt"]),
])
def test_attachment_identity_round5(text, body, atts):
    got = sends(plan_for(text))
    assert len(got) == 1, text
    assert got[0].parameters.get("body") == body, text
    assert got[0].parameters.get("attachments") == atts, text


@pytest.mark.parametrize("text", [
    "email Priya saying hi with credentials.json attached",
    "email Priya saying hi with token.json attached",
    "email Priya saying hi with passwords.txt attached",
    "email Priya saying hi with password.txt attached",
    "send credentials.json to Priya saying hi",
    "Priya la credentials.json pathav: hi",
    "email Priya saying hi with .env attached",
    "email Priya saying hi with id_rsa attached",
])
def test_secret_attachment_refused(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


# ---- forward to named group / app stays gated --------------
@pytest.mark.parametrize("text,who,app", [
    ("forward Priya's message to Family group",
     "Family group", ""),
    ("forward Priya's message to College Friends group",
     "College Friends group", ""),
    ("forward Priya's message to Family group on whatsapp",
     "Family group", "whatsapp"),
    ("forward Priya Sharma's message to Rahul Verma "
     "on whatsapp", "Rahul Verma", "whatsapp"),
    ("Priya cha message Family group la forward kar",
     "Family group", ""),
])
def test_forward_group_app_gated(text, who, app):
    plan = plan_for(text)
    got = sends(plan)
    assert len(got) == 1, (text, [s.capability for s in plan.steps])
    assert got[0].target == who, text
    assert got[0].parameters.get("body_source") == \
        "forward_source", text
    assert got[0].parameters.get("app", "") == app, text
    assert plan.incomplete is True, text
    executor, delivery = make()
    assert executor.execute_plan(plan, text).success is False
    assert delivery.sent == [] and delivery.previews == []


@pytest.mark.parametrize("text", [
    "forward that to Rahul",
    "forward it to Rahul",
    "he Rahul la forward kar",
    "ye Rahul ko forward karo",
    "forward photo to Rahul",
])
def test_forward_unidentified_round5(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


# ---- edit/unsend/report/star/read: never invent a send -----
@pytest.mark.parametrize("text", [
    "Priya la pathavlela message unsend kar",
    "Priya la message unsend kar",
    "Priya cha message unsend kar",
    "Priya ka message unsend karo",
    "message unsend karo Priya ka",
    "report Priya's message",
    "report Priya Sharma's message",
    "Priya cha message report kar",
    "Priya ka message report karo",
    "Priya cha message pin kar",
    "Priya cha message star kar",
    "Priya cha chat archive kar",
    "edit Priya's message saying hello",
    "Priya cha message edit kar: hello",
    "प्रिया चा संदेश एडिट कर: हॅलो",
    "प्रिया चा संदेश अनसेंड कर",
    "प्रिया चा संदेश रिपोर्ट कर",
    "Priya ne message padha kya",
    "Priya ne message dekha kya",
    "Priya ne message pahila ka",
    "Priya la message gela ka",
    "Priya ko message gaya kya",
])
def test_management_never_sends_round5(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert not [s for s in plan.steps
                if s.capability is Cap.DELETE_FILE], text
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text", [
    "Priya cha message edit kar: hello",
    "प्रिया चा संदेश एडिट कर: हॅलो",
    "Priya ka message edit karo: hello",
    "Priya la message unsend kar",
    "report Priya's message",
    "Priya cha message report kar",
    "Priya cha message pin kar",
    "Priya cha message star kar",
])
def test_parser_management_consequential_round5(text):
    assert parse(text).consequential is True, text


@pytest.mark.parametrize("text", [
    "Priya ne message padha kya",
    "Priya ne message dekha kya",
    "Priya ne message pahila ka",
    "प्रिया ने संदेश पढ़ा क्या",
])
def test_parser_read_questions_not_commits_round5(text):
    assert parse(text).consequential is False, text


# ---- conditional / maybe / reported inert ------------------
@pytest.mark.parametrize("text", [
    "kadachit Priya la message pathav hi",
    "shayad Priya ko message bhejo hi",
    "कदाचित प्रिया ला संदेश पाठव हाय",
    "शायद प्रिया को संदेश भेजो हाय",
    "kadachit message Priya saying hi",
    "shayad message Priya saying hi",
    "कदाचित प्रिया को संदेश भेजो हाय",
    "राहुल म्हणाला प्रिया ला संदेश पाठव हाय",
    "message Priya saying hi jar ti reply keli tar",
    "message Priya saying hi jar ti aali tar",
    "message Priya saying hi agar woh aaye to",
    "message Priya saying hi yadi ti aali tar",
    "jar Priya yeil tar Rahul la message pathav: hi",
    "agar Priya aaye to Rahul ko message bhejo: hi",
])
def test_conditional_maybe_reported_inert_round5(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


def test_body_conditional_content_literal():
    text = "message Priya saying jar vel asel tar call kar"
    got = sends(plan_for(text))
    assert len(got) == 1, text
    assert got[0].parameters.get("body") == \
        "jar vel asel tar call kar"


# ---- executor wall: manual recipients + login evidence -----
@pytest.mark.parametrize("who", [
    "sagle group", "sarva group", "every group",
    "each group", "kadachit Priya", "shayad Priya",
    "सगळ्या ग्रुप", "group Family",
])
def test_executor_manual_ambiguous_recipient_gated(who):
    step = OperatorStep(
        Cap.SEND_MESSAGE, "t", who, "send",
        parameters={"recipient": who, "body": "hi"})
    executor, delivery = make()
    result = executor.execute_plan(
        OperatorPlan(goal_text="x", steps=[step]), "x")
    assert result.success is False, who
    assert delivery.sent == [] and delivery.previews == []


@pytest.mark.parametrize("verify", [
    "login wall: Priya Sharma hi there exact",
    "sign-in wall: Priya Sharma hi there exact",
    "auth wall: Priya Sharma hi there exact",
    "read-back: to Priya Sharma body: hi there",
    "wrong thread open: Priya Sharma hi there exact",
])
def test_bad_verify_wall_never_delivered(verify):
    text = "message Priya Sharma saying hi there exact"
    delivery = FakeDelivery(verify=verify)
    executor, _ = make(delivery)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, verify
    assert len(delivery.sent) == 1
    assert "Delivered" not in " ".join(result.step_log)


def test_executor_exact_group_delivers_with_readback():
    text = ("message College Friends group on whatsapp "
            "saying hi there exact")
    executor, delivery = make()
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert delivery.sent[0].recipient == "College Friends group"
    assert delivery.sent[0].body == "hi there exact"
