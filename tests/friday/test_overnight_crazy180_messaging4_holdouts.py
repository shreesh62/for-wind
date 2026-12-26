"""Crazy180 messaging/send round 4 (VM only, fakes).

Deeper holdouts past crazy164: same-name multiword identity
in EN/HI/MR/Devanagari, qualifier/broadcast identity never
guessed, exact body preservation (quotes/emoji/numbers),
draft tails vs send-a-draft, greeting+clock/weekday deferral
in Indic forms, group identity binding, attachment identity
(repeated clauses, duplicates, traversal/exe lookalikes),
forward source identity, edit/delete/react/read-receipt
shapes never inventing a send, conditional/reported/thinking
inert, executor wrong-chat/login-wall/CAPTCHA evidence never
delivered. Invented recipients only; nothing sends (T21 gated).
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
    def __init__(self, confirm=True, send_ok=True,
                 verify="match", send_exc=None, verify_exc=None):
        self.previews, self.sent = [], []
        self.confirm, self.send_ok = confirm, send_ok
        self.verify_mode = verify
        self.send_exc, self.verify_exc = send_exc, verify_exc

        def _confirm(preview):
            self.previews.append(preview)
            return self.confirm

        def _send(req):
            self.sent.append(req)
            if self.send_exc:
                raise self.send_exc
            return self.send_ok

        def _verify(req):
            if self.verify_exc:
                raise self.verify_exc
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


# ---- same-name identity: multiword exact in every frame ----
@pytest.mark.parametrize("text,who,body,app", [
    ("Priya Sharma ko message bhejo: hi", "Priya Sharma",
     "hi", ""),
    ("Priya Sharma la message pathav: hi", "Priya Sharma",
     "hi", ""),
    ("Priya Sharma Verma ko message bhejo: hi",
     "Priya Sharma Verma", "hi", ""),
    ("राहुल वर्मा को संदेश भेजो: हाय", "राहुल वर्मा", "हाय", ""),
    ("राहुल वर्मा ला संदेश पाठव: हाय", "राहुल वर्मा", "हाय", ""),
    ("प्रिया शर्मा ला संदेश पाठव: हाय", "प्रिया शर्मा", "हाय",
     ""),
    ("reply to Priya Sharma saying thanks", "Priya Sharma",
     "thanks", ""),
    ("Priya Sharma la reply kar: dhanyavaad", "Priya Sharma",
     "dhanyavaad", ""),
    ("message Priya-Sharma saying hi", "Priya-Sharma", "hi", ""),
    ("message PRIYA saying hi", "PRIYA", "hi", ""),
    ("message mom saying hi", "mom", "hi", ""),
    ("message mummy saying hi", "mummy", "hi", ""),
    ("instagram @priya.sharma_2 saying hi",
     "@priya.sharma_2", "hi", "instagram"),
    # Named group is one exact thread, app bound, never a
    # person named "Family" with the group word in the body.
    ("message Family group on whatsapp saying hi",
     "Family group", "hi", "whatsapp"),
    ("whatsapp group Family saying hi", "Family group",
     "hi", "whatsapp"),
    ("Family group la message pathav: hi", "Family group",
     "hi", ""),
    ("फॅमिली ग्रुप ला संदेश पाठव: हाय", "फॅमिली ग्रुप", "हाय",
     ""),
])
def test_same_name_identity_exact(text, who, body, app):
    plan = plan_for(text)
    got = sends(plan)
    assert len(got) == 1, (text, [s.capability for s in plan.steps])
    assert got[0].target == who, text
    assert got[0].parameters.get("recipient") == who, text
    assert got[0].parameters.get("body") == body, text
    assert got[0].parameters.get("app", "") == app, text
    assert plan.incomplete is False, text


# ---- qualifier / broadcast identity is never guessed -------
@pytest.mark.parametrize("text", [
    "message Priya from college saying hi",
    "message Priya's mom saying hi",
    "message the other Priya saying hi",
    "message Priya Sharma (college) saying hi",
    "message Priya, not Priya Sharma, saying hi",
    "message all Priyas saying hi",
    "message both Priyas saying hi",
    "message Priya and Rahul saying hi",
    "message Priya/Rahul saying hi",
    "message Priya & Rahul saying hi",
    "group me message bhejo: hi",
    "message +919876543210 saying hi",
    "message @priya.sharma on whatsapp saying hi",
])
def test_ambiguous_identity_no_send(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text", [
    "message Priya from college on whatsapp saying hi",
    "message all Priyas on whatsapp saying hi",
    "message both Priyas on whatsapp saying hi",
])
def test_fast_dm_ambiguous_identity_refuses(text):
    assert parse_dm_command(text) is None, text


def test_fast_dm_named_group_exact():
    dm = parse_dm_command(
        "message Family group on whatsapp saying hi")
    assert dm is not None
    assert dm.recipient == "Family group" and dm.message == "hi"


# ---- exact body preservation -------------------------------
@pytest.mark.parametrize("text,body", [
    ('message Priya saying "hi \'there\'"', "hi 'there'"),
    ("message Priya saying 'hi \"there\"'", 'hi "there"'),
    ("message Priya saying hi   there", "hi   there"),
    ("message Priya saying '  hi  '", "  hi  "),
    ("message Priya saying “hi there”", "hi there"),
    ("message Priya saying «hi»", "«hi»"),
    ("message Priya saying 👨‍👩‍👧‍👦 family ❤️",
     "👨‍👩‍👧‍👦 family ❤️"),
    ("message Priya saying café naïve résumé",
     "café naïve résumé"),
    ("message Priya saying 1,000.00 rupees (50% off) "
     "#sale @home", "1,000.00 rupees (50% off) #sale @home"),
    ("message Priya saying 12:30:45", "12:30:45"),
    ("message Priya saying a+b=c; x<y & y>z",
     "a+b=c; x<y & y>z"),
    ("message Priya saying report.pdf is ready",
     "report.pdf is ready"),
    ("message Priya saying don't cc Rahul, schedule it "
     "later, forward it",
     "don't cc Rahul, schedule it later, forward it"),
    ("message Priya saying meet 9 baje", "meet 9 baje"),
    ("message Priya saying call monday ko", "call monday ko"),
    ("message Priya saying delete that file please",
     "delete that file please"),
    ("message Priya saying did you read it",
     "did you read it"),
    ("message Priya saying maybe we meet soon",
     "maybe we meet soon"),
    ("message Priya saying 'hi 9 baje'", "hi 9 baje"),
])
def test_body_preserved_exact(text, body):
    got = sends(plan_for(text))
    assert len(got) == 1, text
    assert got[0].parameters.get("body") == body, text


def test_body_newline_preserved_end_to_end():
    text = "message Priya saying hi\nthere friend"
    executor, delivery = make()
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert delivery.sent[0].body == "hi\nthere friend"
    assert delivery.sent[0].recipient == "Priya"


# ---- draft tails: produced exact, never sent ---------------
@pytest.mark.parametrize("text,body", [
    ("message Priya saying hi, draft it first", "hi"),
    ("message Priya saying hi, save as draft", "hi"),
    ("message Priya saying hi, draft dikhao", "hi"),
    ("message Priya saying hi draft first", "hi"),
    ("message Priya saying hi, pehle draft dikhao phir bhejo",
     "hi"),
    ("save a draft to Priya saying hi", "hi"),
    ("save draft message to Priya saying hi", "hi"),
    ("draft rakho Priya ko hi", "hi"),
])
def test_draft_tails_no_send_exact(text, body):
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


@pytest.mark.parametrize("text", [
    "message Priya on whatsapp saying hi, draft it first",
    "message Priya on whatsapp saying hi, save as draft",
])
def test_fast_dm_draft_tails_refuse(text):
    assert parse_dm_command(text) is None, text


# Send-a-draft (noun) is a consequential send of unidentified
# content: gated, never an immediate send of the word "hi".
@pytest.mark.parametrize("text", [
    "Priya ko draft bhejo: hi",
    "Priya la draft pathav: hi",
    "प्रिया ला मसुदा पाठव: हाय",
    "send draft to Priya saying hi",
])
def test_send_a_draft_gated_no_send(text):
    plan = plan_for(text)
    assert sends(plan) == [], text
    assert plan.incomplete is True, text
    assert parse(text).consequential is True, text


# ---- greeting + clock/weekday deferral, Indic forms --------
@pytest.mark.parametrize("text", [
    "message Priya saying hi at 9",
    "message Priya saying hi 9 baje",
    "message Priya saying hi 9 vajta",
    "message Priya saying hello 9:30 la",
    "message Priya saying hi after 5 minutes",
    "message Priya saying hi monday",
    "message Priya saying hi monday ko",
    "message Priya saying hi next monday",
    "message Priya saying hi somvari",
    "message Priya saying hi mangalvari",
    "message Priya saying hi budhvari",
    "message Priya saying hi shukravari",
    "Priya ko 9 baje message bhejo: hi",
    "Priya la 9 vajta message pathav: hi",
    "प्रिया ला ९ वाजता संदेश पाठव: हाय",
])
def test_deferred_greeting_no_send(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text", [
    "message Priya on whatsapp saying hi at 9",
    "message Priya on whatsapp saying hi 9 vajta",
    "message Priya on whatsapp saying hi somvari",
    "message Priya on whatsapp saying hi monday ko",
    "message Priya on whatsapp saying hi next monday",
    "message Priya on whatsapp saying hi after 5 minutes",
])
def test_fast_dm_deferred_greeting_refuses(text):
    assert parse_dm_command(text) is None, text


def test_fast_dm_quoted_deferral_literal():
    dm = parse_dm_command(
        "message Priya on whatsapp saying 'hi 9 baje'")
    assert dm is not None and dm.message == "hi 9 baje"


# ---- attachment identity ------------------------------------
@pytest.mark.parametrize("text,body,atts", [
    ("email Priya saying hi with report.pdf attached and "
     "notes.txt attached", "hi", ["report.pdf", "notes.txt"]),
    ("email Priya saying hi with report.pdf attached, "
     "notes.txt attached", "hi", ["report.pdf", "notes.txt"]),
    ("email Priya saying hi, attach report.pdf and "
     "report.pdf", "hi", ["report.pdf"]),
    ("send notes.txt to Priya saying bagh", "bagh",
     ["notes.txt"]),
    ("send notes.txt to Priya on whatsapp saying bagh",
     "bagh", ["notes.txt"]),
    ("email Priya saying hi, attachment: report.pdf", "hi",
     ["report.pdf"]),
    ("attach report.pdf and email Priya saying hi", "hi",
     ["report.pdf"]),
    ("email Priya saying hi with ../secret.txt attached",
     "hi", ["../secret.txt"]),
])
def test_attachment_identity_round4(text, body, atts):
    got = sends(plan_for(text))
    assert len(got) == 1, text
    assert got[0].target == "Priya", text
    assert got[0].parameters.get("body") == body, text
    assert got[0].parameters.get("attachments") == atts, text


def test_attachment_exe_lookalike_refused():
    text = "email Priya saying hi with report.pdf.exe attached"
    plan = plan_for(text)
    assert sends(plan) == [], text
    assert plan.incomplete is True, text


def test_traversal_attachment_missing_gates_executor():
    text = "email Priya saying hi with ../secret.txt attached"
    executor, delivery = make()
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False
    assert delivery.sent == [] and delivery.previews == []


# ---- forward source identity --------------------------------
@pytest.mark.parametrize("text", [
    "forward that message to Rahul",
    "forward this message to Rahul",
    "forward the message to Rahul",
    "forward my message to Priya",
    "forward the photo from Priya to Rahul",
    "Priya cha photo Rahul la forward kar",
])
def test_forward_unidentified_source_no_send(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text
    assert parse(text).consequential is True, text


def test_forward_devanagari_first_gated():
    text = "फॉरवर्ड कर प्रिया चा संदेश राहुल ला"
    plan = plan_for(text)
    got = sends(plan)
    assert len(got) == 1 and got[0].target == "राहुल"
    assert got[0].parameters.get("body_source") == \
        "forward_source"
    assert plan.incomplete is True
    assert parse(text).consequential is True
    executor, delivery = make()
    assert executor.execute_plan(plan, text).success is False
    assert delivery.sent == [] and delivery.previews == []


def test_forward_same_name_source_gated():
    text = "forward Priya Sharma's message to Rahul Verma"
    plan = plan_for(text)
    got = sends(plan)
    assert len(got) == 1 and got[0].target == "Rahul Verma"
    assert got[0].parameters.get("body_source") == \
        "forward_source"
    assert plan.incomplete is True
    executor, delivery = make()
    result = executor.execute_plan(plan, text)
    assert result.success is False
    assert delivery.sent == [] and delivery.previews == []


# ---- edit/delete/react/read: never invent a send ------------
@pytest.mark.parametrize("text", [
    "edit my last message to Priya saying hello",
    "edit message to Priya: hello",
    "delete my last message to Priya",
    "delete message sent to Priya saying hi",
    "delete Priya's message",
    "delete chat with Priya",
    "unsend message to Priya",
    "Priya la pathavlela message delete kar",
    "प्रिया ला पाठवलेला संदेश डिलीट कर",
    "Priya cha message delete kar",
    "Priya ka message delete karo",
    "message delete karo Priya ka",
    "प्रिया का संदेश डिलीट करो",
    "react ❤️ to Priya's message",
    "react to Priya's message with heart",
    "react with 👍 to Rahul's message",
    "Priya chya message la heart react kar",
    "Rahul chya message var react kar",
    "did Priya read my message",
    "has Priya seen my message",
    "Priya ne message vachla ka",
    "प्रिया ने संदेश वाचला का",
    "Priya la message pathavla ka",
    "check read receipt for Priya",
    "mark Priya's chat as read",
    "archive Priya's chat",
    "pin Priya's message",
    "star Priya's message",
])
def test_message_management_never_sends(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert not [s for s in plan.steps
                if s.capability is Cap.DELETE_FILE], text
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text", [
    "react ❤️ to Priya's message",
    "Priya chya message la heart react kar",
    "edit my last message to Priya saying hello",
    "delete my last message to Priya",
])
def test_parser_management_commits_consequential(text):
    assert parse(text).consequential is True, text


@pytest.mark.parametrize("text", [
    "did Priya read my message",
    "has Priya seen my message",
    "Priya ne message vachla ka",
])
def test_parser_read_questions_not_commits(text):
    assert parse(text).consequential is False, text


# ---- conditional / reported / thinking inert ----------------
@pytest.mark.parametrize("text", [
    "thinking of messaging Priya saying hi",
    "I might message Priya saying hi",
    "maybe message Priya saying hi",
    "Priya reply keli tar Rahul la message pathav: hi",
    "Priya ne reply kiya to Rahul ko message bhejo: hi",
    "Rahul mhanala ki Priya la message pathav hi",
    "सोच रहा हूं प्रिया को संदेश भेजूं हाय",
    "विचार करतोय प्रिया ला संदेश पाठवायचा हाय",
])
def test_conditional_reported_thinking_inert(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


# ---- executor failure honesty: wrong chat / login wall -----
@pytest.mark.parametrize("verify", [
    "read-back: to Rahul Verma body: hi there exact",
    "read-back: to Priya body: hi there exact",
    "login required: sign in to whatsapp to continue",
    "wrong chat open: Rahul Verma",
    "captcha challenge: verify you are human",
    "session expired, please log in again",
])
def test_bad_verify_evidence_never_delivered(verify):
    text = "message Priya Sharma saying hi there exact"
    delivery = FakeDelivery(verify=verify)
    executor, _ = make(delivery)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, verify
    assert len(delivery.sent) == 1  # issued once, no resend
    assert "Delivered" not in " ".join(result.step_log)


@pytest.mark.parametrize("kwargs,sent_count", [
    ({"send_ok": False}, 1),
    ({"send_exc": RuntimeError("login wall")}, 1),
    ({"verify_exc": RuntimeError("boom")}, 1),
    ({"confirm": False}, 0),
])
def test_executor_failure_modes_no_resend(kwargs, sent_count):
    text = "message Priya Sharma saying hi there exact"
    delivery = FakeDelivery(**kwargs)
    executor, _ = make(delivery)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False
    assert len(delivery.sent) == sent_count


def test_executor_manual_broadcast_prefix_gated():
    step = OperatorStep(
        Cap.SEND_MESSAGE, "t", "all Priyas", "send",
        parameters={"recipient": "all Priyas", "body": "hi"})
    executor, delivery = make()
    result = executor.execute_plan(
        OperatorPlan(goal_text="x", steps=[step]), "x")
    assert result.success is False
    assert delivery.sent == [] and delivery.previews == []
