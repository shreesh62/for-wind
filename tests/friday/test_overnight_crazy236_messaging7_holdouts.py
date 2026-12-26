"""Crazy236 messaging/send round 7 (VM only, fakes).

Deeper holdouts past crazy216: multi-initial and
numeric-leading group identity, whatsapp-business /
instagram-dm app clauses, tayar/banao draft frames,
atta/ajun/abhi-nahi no-send tails, next-month /
pudhchya / agle / divsani / in-two-days deferral,
zip/media/windows-path attachment identity, past-tense
and did-I inert shapes, search/open-google compound
neighbours, status/story/poll/voice-note/sticker
broadcast-management, and executor status/poll/
will-be-sent verify walls. Invented recipients only;
nothing sends for real (T21 gated).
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


# ---- identity: initials, numeric groups, app clauses -------
@pytest.mark.parametrize("text,who,body,app", [
    ("message Dr Sharma saying hi", "Dr Sharma", "hi", ""),
    ("message Prof Sharma saying hi", "Prof Sharma", "hi", ""),
    ("message A. P. J. Kalam saying hi",
     "A. P. J. Kalam", "hi", ""),
    ("message J. R. R. Tolkien saying hi",
     "J. R. R. Tolkien", "hi", ""),
    ("message 2027 Batch group saying hi",
     "2027 Batch group", "hi", ""),
    ("message 12th Class group saying hi",
     "12th Class group", "hi", ""),
    ("2027 Batch group la message pathav: hi",
     "2027 Batch group", "hi", ""),
    ("message Priya on whatsapp business saying hi",
     "Priya", "hi", "whatsapp"),
    ("whatsapp business Priya saying hi",
     "Priya", "hi", "whatsapp"),
    ("message Priya on instagram dm saying hi",
     "Priya", "hi", "instagram"),
    ("email priya@example.com saying hi",
     "priya@example.com", "hi", ""),
])
def test_identity_exact_round7(text, who, body, app):
    plan = plan_for(text)
    got = sends(plan)
    assert len(got) == 1, (text, [s.capability for s in plan.steps])
    assert got[0].target == who, text
    assert got[0].parameters.get("recipient") == who, text
    assert got[0].parameters.get("body") == body, text
    assert got[0].parameters.get("app", "") == app, text
    assert plan.incomplete is False, text


@pytest.mark.parametrize("text", [
    "message Priya on sms saying hi",
    "message Priya on discord saying hi",
    "message Priya on slack saying hi",
    "Priya la sms pathav: hi",
    "message +91 98765 43210 saying hi",
])
def test_unknown_app_or_bare_number_no_send(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


# ---- drafts: tayar/banao frames, no-send tails -------------
@pytest.mark.parametrize("text,body", [
    ("Priya sathi draft tayar kar: hi", "hi"),
    ("Priya sathi draft banav: hi", "hi"),
    ("Priya ke liye draft banao: hi", "hi"),
    ("Priya ke liye draft tayar karo: hi", "hi"),
    ("प्रिया साठी ड्राफ्ट तयार कर: हाय", "हाय"),
    ("प्रिया के लिए ड्राफ्ट बनाओ: हाय", "हाय"),
    ("write a draft to Priya: hi", "hi"),
    ("message Priya saying hi, atta pathvu nako", "hi"),
    ("message Priya saying hi, ajun pathvu nako", "hi"),
    ("message Priya saying hi, abhi nahi bhejo", "hi"),
    ("message Priya saying hi, don't send yet", "hi"),
])
def test_draft_round7_exact_no_send(text, body):
    plan = plan_for(text)
    assert sends(plan) == [], text
    gen = [s for s in plan.steps
           if s.capability is Cap.GENERATE_TEXT]
    assert gen and gen[0].parameters.get("no_send") is True, text
    assert gen[0].parameters.get("body") == body, text
    executor, delivery = make()
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert result.final_content == body, text
    assert delivery.sent == [] and delivery.previews == []


# ---- deferral: next/pudhchya/agle/divsani/two-days ---------
@pytest.mark.parametrize("text", [
    "message Priya saying hi, pudhchya athavdyat pathav",
    "message Priya saying hi, pudhchya mahinyat pathav",
    "message Priya saying hi, agle hafte bhejo",
    "message Priya saying hi, next month",
    "message Priya saying hi in two days",
    "message Priya saying hi, do din baad bhejo",
    "message Priya saying hi, don divsani pathav",
    "schedule a message to Priya saying hi for tomorrow",
    "Priya la udya message pathav: hi",
])
def test_deferred_round7_no_send(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text", [
    "message Priya on whatsapp saying hi, pudhchya athavdyat pathav",
    "message Priya on whatsapp saying hi, next month",
    "message Priya on whatsapp saying hi in two days",
    "message Priya on whatsapp saying hi, don divsani pathav",
    "message Priya on whatsapp business saying hi",
])
def test_fast_dm_deferred_round7_refuses(text):
    assert parse_dm_command(text) is None, text


def test_fast_dm_body_next_content_literal():
    dm = parse_dm_command(
        "message Priya on whatsapp saying next month bhetu")
    assert dm is not None and dm.message == "next month bhetu"


# ---- attachments: zip/media/windows path identity ----------
@pytest.mark.parametrize("text,body,atts", [
    ("email Priya saying hi, attach archive.zip",
     "hi", ["archive.zip"]),
    ("email Priya saying hi, attach song.mp3",
     "hi", ["song.mp3"]),
    ("email Priya saying hi, attach video.mp4",
     "hi", ["video.mp4"]),
    ("message Priya saying hi, attach archive.zip",
     "hi", ["archive.zip"]),
    (r"email Priya saying hi, attach C:\Users\x\report.pdf",
     "hi", [r"C:\Users\x\report.pdf"]),
    ("email Priya saying hi, attach C:/Users/x/report.pdf",
     "hi", ["C:/Users/x/report.pdf"]),
    ("email Priya saying hi, attach notes.docx and report.pdf",
     "hi", ["notes.docx", "report.pdf"]),
])
def test_attachment_identity_round7(text, body, atts):
    got = sends(plan_for(text))
    assert len(got) == 1, text
    assert got[0].parameters.get("body") == body, text
    assert got[0].parameters.get("attachments") == atts, text
    executor, delivery = make()
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, text  # missing on disk
    assert delivery.sent == [] and delivery.previews == []


def test_env_attachment_refused_round7():
    text = "email Priya saying hi, attach .env"
    plan = plan_for(text)
    assert sends(plan) == [], text
    assert plan.incomplete is True, text


# ---- inert: past tense / did-I / reported ------------------
@pytest.mark.parametrize("text", [
    "did I message Priya",
    "have I messaged Priya",
    "have you emailed Priya",
    "was Priya messaged",
    "I messaged Priya saying hi",
    "I emailed Priya saying hi",
    "I sent Priya a message saying hi",
    "Priya la message pathavla",
    "Priya la message pathavla ka",
    "should I message Priya",
])
def test_past_question_inert_round7(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text
    assert parse(text).consequential is False, text


# ---- compound / browser neighbours -------------------------
@pytest.mark.parametrize("text", [
    "search for Priya then message Priya saying hi",
    "search whatsapp for Priya then message Priya saying hi",
    "google Priya then message Priya saying hi",
    "open google and message Priya saying hi",
    "message Priya saying hi and message Rahul saying bye",
    "message Priya and Rahul saying hi",
    "message Priya saying hi then call Rahul",
])
def test_compound_round7_refused(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert not [s for s in plan.steps
                if s.capability is Cap.NAVIGATE_URL], text
    assert plan.incomplete is True, text


def test_open_whatsapp_then_message_binds_exact():
    text = "open whatsapp and message Priya saying hi"
    plan = plan_for(text)
    got = sends(plan)
    assert len(got) == 1, text
    assert got[0].target == "Priya", text
    assert got[0].parameters.get("body") == "hi", text
    assert got[0].parameters.get("app") == "whatsapp", text


# ---- status/poll/voice/sticker/edit: never a DM send -------
@pytest.mark.parametrize("text", [
    "post hi on my whatsapp status",
    "post hi on my instagram story",
    "post hi to Family channel",
    "whatsapp status var hi tak",
    "create a poll in Family group: lunch?",
    "Family group madhe poll tak: lunch",
    "send Priya a voice note saying hi",
    "Priya la voice note pathav: hi",
    "send Priya my location",
    "share my contact with Priya",
    "send Priya a sticker",
    "Priya la sticker pathav",
    "edit my last message to Priya to say bye",
    "delete my message to Priya for everyone",
    "react to Priya's message with a heart",
    "forward this to Priya",
])
def test_broadcast_management_never_sends_round7(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert not [s for s in plan.steps
                if s.capability is Cap.OPERATE_WEBSITE], text
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text", [
    "post hi on my whatsapp status",
    "whatsapp status var hi tak",
    "Family group madhe poll tak: lunch",
    "Priya la voice note pathav: hi",
    "Priya la sticker pathav",
    "प्रिया ला एसएमएस पाठव: हाय",
    "प्रिया ला व्हॉइस नोट पाठव: हाय",
    "प्रिया ला स्टिकर पाठव",
])
def test_parser_broadcast_consequential_round7(text):
    assert parse(text).consequential is True, text


# ---- executor walls ----------------------------------------
@pytest.mark.parametrize("att", [
    "archive.zip", r"C:\Users\x\report.pdf",
])
def test_executor_manual_missing_attachment_round7(att):
    step = OperatorStep(
        Cap.SEND_EMAIL, "t", "Priya", "send",
        parameters={"recipient": "Priya", "body": "hi",
                    "attachments": [att]})
    executor, delivery = make()
    result = executor.execute_plan(
        OperatorPlan(goal_text="x", steps=[step]), "x")
    assert result.success is False, att
    assert delivery.sent == [] and delivery.previews == []


@pytest.mark.parametrize("verify", [
    "status posted: Priya Sharma hi there exact",
    "story published: Priya Sharma hi there exact",
    "poll created: Priya Sharma hi there exact",
    "voice note recorded: Priya Sharma hi there exact",
    "message will be sent tomorrow: Priya Sharma hi there exact",
    "scheduled for tomorrow: Priya Sharma hi there exact",
    "draft saved: Priya Sharma hi there exact",
])
def test_bad_verify_wall_round7_never_delivered(verify):
    text = "message Priya Sharma saying hi there exact"
    delivery = FakeDelivery(verify=verify)
    executor, _ = make(delivery)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, verify
    assert len(delivery.sent) == 1
    assert "Delivered" not in " ".join(result.step_log)


def test_executor_exact_numeric_group_delivers():
    text = ("message 2027 Batch group on whatsapp "
            "saying hi there exact")
    executor, delivery = make()
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert delivery.sent[0].recipient == "2027 Batch group"
    assert delivery.sent[0].body == "hi there exact"
