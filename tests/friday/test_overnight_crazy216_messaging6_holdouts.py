"""Crazy216 messaging/send round 6 (VM only, fakes).

Deeper holdouts past crazy198: title/kinship/numeric-group/
group-chat identity, app prepositions and body-app words,
channel/community/my-contacts broadcast, preview-only and
lihun-thev drafts, Indic clock/event deferral tails,
parenthesised/benign-compound/traversal attachments,
forward caption/photo, unpin/clear/mark-unread management,
Indic reply binding, executor manual broadcast/system-path
attachments, account/identity/paywall/composer wall evidence,
and compound/browser neighbours (send+delete, open-chrome,
cc tail, search-then-her). Invented recipients only;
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


# ---- identity: titles, kinship, numeric and group-chat ----
@pytest.mark.parametrize("text,who,body,app", [
    ("message Mr Sharma saying hi", "Mr Sharma", "hi", ""),
    ("message Mrs Sharma saying hi", "Mrs Sharma", "hi", ""),
    ("message Dada saying hi", "Dada", "hi", ""),
    ("message Tai saying hi", "Tai", "hi", ""),
    ("message Aaji saying hi", "Aaji", "hi", ""),
    ("message Bhaiya saying hi", "Bhaiya", "hi", ""),
    ("message Priya S. saying hi", "Priya S.", "hi", ""),
    ("message Mary-Jane Watson saying hi",
     "Mary-Jane Watson", "hi", ""),
    ("message Priya D'Souza saying hi", "Priya D'Souza",
     "hi", ""),
    ("message Class 12 group saying hi", "Class 12 group",
     "hi", ""),
    ("message Batch 2027 group saying hi", "Batch 2027 group",
     "hi", ""),
    ("Class 12 group la message pathav: hi",
     "Class 12 group", "hi", ""),
    ("message Family group chat saying hi",
     "Family group chat", "hi", ""),
    ("message group chat Family saying hi",
     "Family group chat", "hi", ""),
    ("message Family chat saying hi", "Family chat", "hi", ""),
    ("Family group chat la message pathav: hi",
     "Family group chat", "hi", ""),
    ("whatsapp group chat Family saying hi",
     "Family group chat", "hi", "whatsapp"),
    ("message College Friends whatsapp group saying hi",
     "College Friends group", "hi", "whatsapp"),
    ("message Priya cha group saying hi", "Priya cha group",
     "hi", ""),
    ("message Priya ka group saying hi", "Priya ka group",
     "hi", ""),
    ("message Priya in whatsapp saying hi", "Priya", "hi",
     "whatsapp"),
    ("message Priya via whatsapp saying hi", "Priya", "hi",
     "whatsapp"),
    ("message Priya through whatsapp saying hi", "Priya",
     "hi", "whatsapp"),
    ("message Priya on whatsapp web saying hi", "Priya",
     "hi", "whatsapp"),
    ("Priya la telegram var message pathav: hi", "Priya",
     "hi", "telegram"),
    ("प्रिया ला टेलिग्राम वर संदेश पाठव: हाय", "प्रिया",
     "हाय", "telegram"),
])
def test_identity_exact_round6(text, who, body, app):
    plan = plan_for(text)
    got = sends(plan)
    assert len(got) == 1, (text, [s.capability for s in plan.steps])
    assert got[0].target == who, text
    assert got[0].parameters.get("recipient") == who, text
    assert got[0].parameters.get("body") == body, text
    assert got[0].parameters.get("app", "") == app, text
    assert plan.incomplete is False, text


@pytest.mark.parametrize("text,body", [
    ("message Priya saying whatsapp var hi pathav",
     "whatsapp var hi pathav"),
    ("message Priya saying check https://example.com/a?b=1 "
     "please", "check https://example.com/a?b=1 please"),
    ("message Priya saying mail me at priya@example.com",
     "mail me at priya@example.com"),
    ("message Priya saying weekend la bhetu",
     "weekend la bhetu"),
    ("message Priya saying free zalyavar call kar",
     "free zalyavar call kar"),
    ("message Priya saying lunch nantar bhetu",
     "lunch nantar bhetu"),
    ("message Priya saying somvari bhetu", "somvari bhetu"),
])
def test_body_words_not_stolen_round6(text, body):
    got = sends(plan_for(text))
    assert len(got) == 1, text
    assert got[0].parameters.get("body") == body, text
    assert got[0].parameters.get("app", "") == "", text


# ---- broadcast sets are never a named thread ---------------
@pytest.mark.parametrize("text", [
    "message my contacts saying hi",
    "message mailing list saying hi",
    "message Family channel saying hi",
    "message Family community saying hi",
    "message all friends saying hi",
    "message Priya on signal saying hi",
    "message Priya (work) saying hi",
])
def test_broadcast_sets_no_send(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text", [
    "message my contacts on whatsapp saying hi",
    "message mailing list on whatsapp saying hi",
    "message Family channel on whatsapp saying hi",
])
def test_fast_dm_broadcast_sets_refuse(text):
    assert parse_dm_command(text) is None, text


# ---- preview-only / lihun-thev drafts: exact, never sent ---
@pytest.mark.parametrize("text", [
    "message Priya saying hi, preview only",
    "message Priya saying hi, only preview",
    "message Priya saying hi, fakt dakhav",
    "message Priya saying hi, sirf dikhao",
    "draft message to Priya: hi, do not send",
    "Priya sathi message lihun thev: hi, pathvu nako",
    "Priya ke liye message likh kar rakho: hi, bhejo mat",
    "प्रिया साठी संदेश लिहून ठेव: हाय, पाठवू नको",
])
def test_draft_preview_round6_no_send(text):
    plan = plan_for(text)
    assert sends(plan) == [], text
    gen = [s for s in plan.steps
           if s.capability is Cap.GENERATE_TEXT]
    assert gen and gen[0].parameters.get("no_send") is True, text
    executor, delivery = make()
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert result.final_content == (
        "हाय" if "हाय" in text else "hi"), text
    assert delivery.sent == [] and delivery.previews == []


@pytest.mark.parametrize("text", [
    "message Priya on whatsapp saying hi, preview only",
    "message Priya on whatsapp saying hi, only preview",
    "message Priya on whatsapp saying hi, fakt dakhav",
])
def test_fast_dm_preview_refuses(text):
    assert parse_dm_command(text) is None, text


# ---- deferral: clock/event tails in EN/HI/MR ---------------
@pytest.mark.parametrize("text", [
    "message Priya saying hi after college",
    "message Priya saying hi when free",
    "message Priya saying hi in an hour",
    "message Priya saying hi weekend la",
    "message Priya saying hi, daha minitani pathav",
    "message Priya saying hi, dus minute baad bhejo",
    "message Priya saying hi, ek taasane pathav",
    "message Priya saying hi, college zalyavar pathav",
    "message Priya saying hi, jevlyanantar pathav",
    "message Priya saying hi, free zalyavar pathav",
])
def test_deferred_round6_no_send(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text", [
    "message Priya on whatsapp saying hi, daha minitani pathav",
    "message Priya on whatsapp saying hi, dus minute baad bhejo",
    "message Priya on whatsapp saying hi after college",
    "message Priya on whatsapp saying hi weekend la",
])
def test_fast_dm_deferred_round6_refuses(text):
    assert parse_dm_command(text) is None, text


def test_fast_dm_body_event_content_literal():
    dm = parse_dm_command(
        "message Priya on whatsapp saying weekend la bhetu")
    assert dm is not None and dm.message == "weekend la bhetu"


# ---- attachments: paren/benign/secret/traversal ------------
@pytest.mark.parametrize("text,body,atts", [
    ("email Priya saying hi, attach report (final).pdf",
     "hi", ["report (final).pdf"]),
    ("email Priya saying hi, attach report (1).pdf",
     "hi", ["report (1).pdf"]),
    ("email Priya saying hi, attach password-reset-guide.pdf",
     "hi", ["password-reset-guide.pdf"]),
    ("email Priya saying hi, attach token-economics.pdf",
     "hi", ["token-economics.pdf"]),
    ("email Priya saying hi, attach credentials-guide.pdf",
     "hi", ["credentials-guide.pdf"]),
    ("message Priya saying hi, attach report.pdf and send it",
     "hi", ["report.pdf"]),
])
def test_attachment_identity_round6(text, body, atts):
    got = sends(plan_for(text))
    assert len(got) == 1, text
    assert got[0].parameters.get("body") == body, text
    assert got[0].parameters.get("attachments") == atts, text


@pytest.mark.parametrize("text,atts", [
    # Traversal/secret-named files bind exact identity
    # (crazy180 pin): preview-bound and existence-gated at
    # the executor, never silently renamed or dropped.
    ("email Priya saying hi, attach secret.txt",
     ["secret.txt"]),
    ("email Priya saying hi, attach ../report.pdf",
     ["../report.pdf"]),
    ("email Priya saying hi, attach ../../report.pdf",
     ["../../report.pdf"]),
])
def test_traversal_attachment_exact_identity(text, atts):
    got = sends(plan_for(text))
    assert len(got) == 1, text
    assert got[0].parameters.get("attachments") == atts, text
    executor, delivery = make()
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, text  # missing on disk
    assert delivery.sent == [] and delivery.previews == []


# ---- forward caption/photo gated, multi refused ------------
@pytest.mark.parametrize("text,who", [
    ("forward Priya's message to Rahul saying see this",
     "Rahul"),
    ("forward Priya's photo to Rahul", "Rahul"),
    ("Priya cha message Rahul la forward karun sang see this",
     "Rahul"),
])
def test_forward_caption_photo_gated(text, who):
    plan = plan_for(text)
    got = sends(plan)
    assert len(got) == 1, (text, [s.capability for s in plan.steps])
    assert got[0].target == who, text
    assert got[0].parameters.get("body_source") == \
        "forward_source", text
    assert plan.incomplete is True, text
    executor, delivery = make()
    assert executor.execute_plan(plan, text).success is False
    assert delivery.sent == [] and delivery.previews == []


def test_forward_multiple_recipients_refused():
    text = "forward Priya's message to Rahul and Sneha"
    plan = plan_for(text)
    assert sends(plan) == [], text
    assert plan.incomplete is True, text


# ---- management / reply / inert ----------------------------
@pytest.mark.parametrize("text", [
    "unpin Priya's message",
    "clear Priya's chat",
    "mark Priya's chat unread",
    "Priya cha chat unread mark kar",
    "block Priya on whatsapp",
    "Priya cha chat mute kar",
    "प्रिया चा चॅट म्यूट कर",
    "प्रिया ला ब्लॉक कर",
    "Priya online ahe ka",
    "Priya last seen kadhi",
    "is Priya online",
])
def test_management_never_sends_round6(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert not [s for s in plan.steps
                if s.capability is Cap.DELETE_FILE], text
    assert plan.incomplete is True, text


def test_indic_reply_binds_exact():
    text = "Priya chya message la reply kar: hi"
    got = sends(plan_for(text))
    assert len(got) == 1, text
    assert got[0].target == "Priya", text
    assert got[0].parameters.get("body") == "hi", text


@pytest.mark.parametrize("text", [
    "clear Priya's chat",
    "mark Priya's chat unread",
    "Priya cha chat unread mark kar",
    "प्रिया चा चॅट म्यूट कर",
    "प्रिया ला ब्लॉक कर",
    "Priya la report.pdf pathav",
    "unpin Priya's message",
])
def test_parser_management_consequential_round6(text):
    assert parse(text).consequential is True, text


@pytest.mark.parametrize("text", [
    "Priya online ahe ka",
    "Priya last seen kadhi",
    "is Priya online",
    "Priya typing ahe ka",
])
def test_parser_presence_questions_not_commits(text):
    assert parse(text).consequential is False, text


# ---- compound / browser neighbours -------------------------
def test_compound_send_delete_refused():
    text = "message Priya saying hi and delete notes.txt"
    plan = plan_for(text)
    assert sends(plan) == [], text
    assert not [s for s in plan.steps
                if s.capability is Cap.DELETE_FILE], text
    assert plan.incomplete is True, text


def test_open_chrome_then_message_binds_exact():
    text = "open chrome and message Priya on whatsapp saying hi"
    plan = plan_for(text)
    got = sends(plan)
    assert len(got) == 1, (text, [s.capability for s in plan.steps])
    assert got[0].target == "Priya", text
    assert got[0].parameters.get("body") == "hi", text
    assert got[0].parameters.get("app") == "whatsapp", text
    assert not [s for s in plan.steps
                if s.capability is Cap.NAVIGATE_URL], text


@pytest.mark.parametrize("text", [
    "email Priya saying hi and cc Rahul",
    "search whatsapp for Priya and message her saying hi",
])
def test_compound_cc_and_pronoun_refused(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


# ---- executor wall: manual broadcast / system attachments --
@pytest.mark.parametrize("who", [
    "my contacts", "mailing list", "Family channel",
    "Family community",
])
def test_executor_manual_broadcast_gated(who):
    step = OperatorStep(
        Cap.SEND_MESSAGE, "t", who, "send",
        parameters={"recipient": who, "body": "hi"})
    executor, delivery = make()
    result = executor.execute_plan(
        OperatorPlan(goal_text="x", steps=[step]), "x")
    assert result.success is False, who
    assert delivery.sent == [] and delivery.previews == []


@pytest.mark.parametrize("att", [
    "../report.pdf", "secret.txt",
])
def test_executor_manual_missing_attachment_gated(att):
    step = OperatorStep(
        Cap.SEND_EMAIL, "t", "Priya", "send",
        parameters={"recipient": "Priya", "body": "hi",
                    "attachments": [att]})
    executor, delivery = make()
    result = executor.execute_plan(
        OperatorPlan(goal_text="x", steps=[step]), "x")
    assert result.success is False, att
    assert delivery.sent == [] and delivery.previews == []


def test_executor_benign_compound_not_secret_blocked():
    step = OperatorStep(
        Cap.SEND_EMAIL, "t", "Priya", "send",
        parameters={"recipient": "Priya", "body": "hi",
                    "attachments": ["password-reset-guide.pdf"]})
    executor, delivery = make()
    result = executor.execute_plan(
        OperatorPlan(goal_text="x", steps=[step]), "x")
    assert result.success is False  # missing on disk, gated
    assert "secret-shaped" not in " ".join(result.step_log)
    assert delivery.sent == []


@pytest.mark.parametrize("verify", [
    "account restricted: Priya Sharma hi there exact",
    "verify your identity: Priya Sharma hi there exact",
    "paywall: Priya Sharma hi there exact",
    "composer still holds: hi there exact Priya Sharma",
    "subscription required: Priya Sharma hi there exact",
])
def test_bad_verify_wall_round6_never_delivered(verify):
    text = "message Priya Sharma saying hi there exact"
    delivery = FakeDelivery(verify=verify)
    executor, _ = make(delivery)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, verify
    assert len(delivery.sent) == 1
    assert "Delivered" not in " ".join(result.step_log)


def test_executor_exact_group_chat_delivers_with_readback():
    text = ("message Family group chat on whatsapp "
            "saying hi there exact")
    executor, delivery = make()
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert delivery.sent[0].recipient == "Family group chat"
    assert delivery.sent[0].body == "hi there exact"
