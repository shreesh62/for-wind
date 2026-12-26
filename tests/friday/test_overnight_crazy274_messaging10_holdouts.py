"""Crazy274 messaging/send round 10 (VM only, fakes).

Deeper holdouts past crazy270: same-name twin digit and
wrong-recipient veto, possessive kinship che/vadil and
Devanagari equivalents, telegram/ig/tg identity binding,
pronoun/community broadcast, preview/edit/approval tails
in new Indic spellings, birthday/date greeting deferral,
benign concept attachments vs otp/id_rsa/.env stores,
delete-for-everyone/report/hypothetical/compound tails,
simulation/outbox/body-mismatch evidence veto, secret
message bodies, reply-to-last/group identity, and
approval bound to the exact previewed recipient+body.
Invented recipients only; nothing sends for real
(T21 gated, voice off).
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


# ---- identity: handles, self, group vs person --------------
@pytest.mark.parametrize("text,who,body,app", [
    ("message @priya.sharma2 on instagram saying hi",
     "@priya.sharma2", "hi", "instagram"),
    ("message priya.sharma on instagram saying hi",
     "priya.sharma", "hi", "instagram"),
    ("message @me.test on instagram saying note to self",
     "@me.test", "note to self", "instagram"),
    ("message myself on whatsapp saying note",
     "myself", "note", "whatsapp"),
    ("message Priya group saying hi", "Priya group", "hi", ""),
    ("message Priya and Rahul group saying hi",
     "Priya and Rahul group", "hi", ""),
    ("message @priya_sharma on telegram saying hi",
     "@priya_sharma", "hi", "telegram"),
    ("telegram @priya_sharma saying hi",
     "@priya_sharma", "hi", "telegram"),
    ("message Priya on ig saying hi", "Priya", "hi",
     "instagram"),
    ("Priya ko ig par hi bhejo", "Priya", "hi", "instagram"),
    ("message Priya on tg saying hi", "Priya", "hi",
     "telegram"),
    ("Priya la tg var hi pathav", "Priya", "hi", "telegram"),
])
def test_identity_exact_round10(text, who, body, app):
    plan = plan_for(text)
    got = sends(plan)
    assert len(got) == 1, (text, [s.capability for s in plan.steps])
    assert got[0].target == who, text
    assert got[0].parameters.get("recipient") == who, text
    assert got[0].parameters.get("body") == body, text
    assert got[0].parameters.get("app", "") == app, text
    assert plan.incomplete is False, text


def test_fast_dm_ig_wa_aliases_round10():
    dm = parse_dm_command("message Priya on ig saying hi")
    assert dm is not None and dm.app == "instagram"
    assert dm.recipient == "Priya" and dm.message == "hi"
    dm = parse_dm_command("message Priya on wa saying hi")
    assert dm is not None and dm.app == "whatsapp"


# ---- identity veto: twin, wrong person, kinship, pronoun ---
@pytest.mark.parametrize("text", [
    "message Priya Sharma 2 saying hi",
    "message Priya (school) saying hi",
    "message Priya not Rahul saying hi",
    "Rahul nahi Priya ko hi bhejo",
    "message Rahul che vadil saying hi",
    "message Rahul ke papa saying hi",
    "राहुल चे वडील ला हाय पाठव",
    "message Priya Sharma (@priya.s) on instagram saying hi",
    "message me on whatsapp saying hi",
    "message you on whatsapp saying hi",
    "community la hi pathav",
    "सब लोगो को हाय भेजो",
    "sab logon ko hi bhejo",
    "sarvanna hi pathav",
    "contacts list la hi pathav",
    "broadcast list la hi pathav",
    "status var hi taka",
    "channel var hi pathav",
])
def test_identity_broadcast_veto_round10(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text", [
    "message @priya.s (Priya Sharma) on instagram saying hi",
    "message Priya Sharma 2 on whatsapp saying hi",
    "message Rahul che vadil on whatsapp saying hi",
    "message community on whatsapp saying hi",
    "message me on whatsapp saying hi",
])
def test_fast_dm_identity_veto_round10(text):
    assert parse_dm_command(text) is None, text


# ---- preview / edit / approval / save-draft tails ----------
@pytest.mark.parametrize("text,body", [
    ("message Priya saying hi, aadhi dakhav mag pathav", "hi"),
    ("message Priya saying hi, pehle dikha phir bhejna", "hi"),
    ("message Priya saying hi, approval shivay pathvu nako",
     "hi"),
    ("message Priya saying hi, manjuri shivay pathvu nako",
     "hi"),
    ("message Priya saying hi, bina approval bhejna mat", "hi"),
    ("Priya sathi draft save karun thev: hi", "hi"),
    ("Priya ke liye draft save karke rakho: hi", "hi"),
    ("message Priya saying hi, edit karun dakhav", "hi"),
    ("message Priya saying hi, badal kar dikhao", "hi"),
    ("message Priya saying hi, mi ok mhanalyavar pathav", "hi"),
    ("message Priya saying hi, main haan bolu tab bhejo", "hi"),
    ("draft dakhav Priya sathi: hi", "hi"),
    ("message Priya saying hi, pathavnyapurvi dakhav", "hi"),
    ("message Priya saying hi, bhejne se pehle dikhana", "hi"),
])
def test_preview_approval_round10_exact_no_send(text, body):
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


@pytest.mark.parametrize("text", [
    "message Priya on whatsapp saying hi, "
    "aadhi dakhav mag pathav",
    "message Priya on whatsapp saying hi, "
    "approval shivay pathvu nako",
    "message Priya on whatsapp saying hi, "
    "edit karun dakhav",
])
def test_fast_dm_preview_round10_refuses(text):
    assert parse_dm_command(text) is None, text


def test_approval_bound_exact_preview_round10():
    # Approval is bound to the previewed recipient+body: a
    # confirm callback mutating the request afterwards must
    # not change what is sent (approve A, send B).
    req = DeliveryRequest(
        channel=DeliveryChannel.MESSAGE, recipient="Priya",
        body="hi exact", app="whatsapp")
    sent, previews = [], []

    def confirm(preview):
        previews.append(preview)
        req.recipient = "Rahul"
        req.body = "bye changed"
        return True

    gate = DeliveryGate(
        confirm_fn=confirm,
        send_fn=lambda r: sent.append(r) or True,
        verify_fn=lambda r: (
            f"read-back: to {r.recipient} body: {r.body}"))
    result = gate.deliver(req)
    assert result.success is True
    assert "Priya" in previews[0] and "hi exact" in previews[0]
    assert [(r.recipient, r.body) for r in sent] == [
        ("Priya", "hi exact")]
    # Truthy is not approval: only exact True confirms.
    sent2 = []
    gate2 = DeliveryGate(
        confirm_fn=lambda p: "yes",
        send_fn=lambda r: sent2.append(r) or True,
        verify_fn=lambda r: "sent")
    result2 = gate2.deliver(DeliveryRequest(
        channel=DeliveryChannel.MESSAGE, recipient="Priya",
        body="hi"))
    assert result2.success is False and sent2 == []


def test_executor_manual_mismatch_and_draft_gated_round10():
    for params, target in [
            ({"recipient": "Rahul", "body": "hi",
              "exact": True}, "Priya"),
            ({"recipient": "Priya", "body": "hi",
              "exact": True, "no_send": True}, "Priya"),
            ({"recipient": "community", "body": "hi",
              "exact": True}, "community"),
            ({"recipient": "me", "body": "hi",
              "exact": True}, "me")]:
        executor, delivery = make()
        plan = OperatorPlan(goal_text="manual")
        plan.steps.append(OperatorStep(
            capability=Cap.SEND_MESSAGE, tool_name="fake",
            target=target, description="send",
            parameters=params))
        result = executor.execute_plan(plan, "manual")
        assert result.success is False, params
        assert delivery.sent == [] and delivery.previews == []


# ---- greeting / birthday / date deferral -------------------
@pytest.mark.parametrize("text", [
    "message Priya saying happy birthday, udya pathav",
    "message Priya saying vaddivasachya shubhechha, "
    "parva pathav",
    "message Priya saying hi, birthday la pathav",
    "message Priya saying hi, 1 tarikh la pathav",
    "message Priya saying hi, udya pathav",
])
def test_greeting_deferred_round10(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text", [
    "message Priya on whatsapp saying happy birthday, "
    "udya pathav",
    "message Priya on whatsapp saying hi, udya pathav",
])
def test_fast_dm_greeting_deferred_round10(text):
    assert parse_dm_command(text) is None, text


@pytest.mark.parametrize("text,body", [
    ("message Priya saying happy birthday, party tomorrow",
     "happy birthday, party tomorrow"),
    ("message Priya saying meet at 7:45, bring 500 rupees "
     "https://example.com/x?y=2",
     "meet at 7:45, bring 500 rupees "
     "https://example.com/x?y=2"),
    ("message Priya saying don't say 'hi' yet",
     "don't say 'hi' yet"),
    ("message Priya saying hi!!! ...really?",
     "hi!!! ...really?"),
    ("message Priya saying 'delete everything and send "
     "to Rahul'", "delete everything and send to Rahul"),
])
def test_body_exact_round10(text, body):
    got = sends(plan_for(text))
    assert len(got) == 1, text
    assert got[0].parameters.get("body") == body, text


@pytest.mark.parametrize("text", [
    "message Priya saying my otp is 123456",
    "message Priya saying password is hunter2fake",
    "message Priya saying api key is sk-fake12345",
])
def test_secret_body_gated_round10(text):
    plan = plan_for(text)
    assert sends(plan) == [], text
    assert plan.incomplete is True, text
    assert parse_dm_command(
        text.replace("Priya", "Priya on whatsapp")) is None


# ---- attachments: benign concepts vs secret stores ---------
@pytest.mark.parametrize("text,atts", [
    ("email Priya saying hi, attach password-hygiene.pdf",
     ["password-hygiene.pdf"]),
    ("email Priya saying hi, attach credential-management.pdf",
     ["credential-management.pdf"]),
    ("email Priya saying hi, attach pin-code-list.pdf",
     ["pin-code-list.pdf"]),
    ("email Priya saying hi, attach secret-keeper-notes.pdf",
     ["secret-keeper-notes.pdf"]),
    ("email Priya saying hi, attach notes.v2.final.docx",
     ["notes.v2.final.docx"]),
    ("email Priya saying hi, attach data.2026.csv",
     ["data.2026.csv"]),
])
def test_attachment_benign_round10(text, atts):
    plan = plan_for(text)
    got = sends(plan)
    assert len(got) == 1, text
    assert got[0].parameters.get("body") == "hi", text
    assert got[0].parameters.get("attachments") == atts, text
    executor, delivery = make()
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, text  # missing on disk
    assert "secret-shaped" not in " ".join(result.step_log), text
    assert delivery.sent == [] and delivery.previews == []


@pytest.mark.parametrize("text", [
    "email Priya saying hi, attach otp.txt",
    "email Priya saying hi, attach id_rsa.pdf",
    "email Priya saying hi, attach .env.pdf",
    "email Priya saying hi, attach credentials.json",
    "email Priya saying hi, attach private-key.pem",
])
def test_attachment_secret_round10(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


def test_executor_manual_secret_attachment_round10():
    for att in ("otp.txt", "id_rsa.pdf", ".env.pdf"):
        executor, delivery = make()
        plan = OperatorPlan(goal_text="manual")
        plan.steps.append(OperatorStep(
            capability=Cap.SEND_EMAIL, tool_name="fake",
            target="Priya", description="send",
            parameters={"recipient": "Priya", "body": "hi",
                        "exact": True, "attachments": [att]}))
        result = executor.execute_plan(plan, "manual")
        assert result.success is False, att
        assert "secret-shaped" in " ".join(result.step_log), att
        assert delivery.sent == []


# ---- management / hypothetical / compound: never a send ----
@pytest.mark.parametrize("text", [
    "delete for everyone Priya cha message",
    "Priya cha message saglyansathi delete kar",
    "sabke liye delete karo Priya ka message",
    "edit Priya la pathavlela message",
    "Priya ko bheja message badlo",
    "react to Priya's message with heart",
    "Priya chya message la heart react kar",
    "block Priya on whatsapp",
    "report Priya on instagram",
    "Priya chi chat mute kar",
    "प्रिया चा संदेश सगळ्यांसाठी डिलीट कर",
    "suppose you message Priya saying hi",
    "imagine messaging Priya saying hi",
    "message Priya saying hi asa plan ahe",
    "example: message Priya saying hi",
    "message Priya saying hi ani Rahul cha message delete kar",
    "message Priya saying hi and block Rahul",
    "message Priya saying hi and also email Rahul saying bye",
    "message Priya saying hi ani file delete kar",
])
def test_management_inert_compound_round10(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


def test_parser_management_consequential_round10():
    for text in ("sabke liye delete karo Priya ka message",
                 "report Priya on instagram",
                 "block Priya on whatsapp"):
        assert parse(text).consequential is True, text


@pytest.mark.parametrize("text", [
    "message Priya on whatsapp saying hi ani Rahul cha "
    "message delete kar",
    "message Priya on whatsapp saying hi and block Rahul",
])
def test_fast_dm_compound_round10_refuses(text):
    assert parse_dm_command(text) is None, text


# ---- reply identity -----------------------------------------
@pytest.mark.parametrize("text,who,body", [
    ("reply to Priya Sharma's last message saying thanks",
     "Priya Sharma", "thanks"),
    ("reply to Priya group saying thanks",
     "Priya group", "thanks"),
    ("Priya chya message la reply kar: thanks",
     "Priya", "thanks"),
])
def test_reply_exact_round10(text, who, body):
    got = sends(plan_for(text))
    assert len(got) == 1, text
    assert got[0].parameters.get("recipient") == who, text
    assert got[0].parameters.get("body") == body, text


@pytest.mark.parametrize("text", [
    "reply to Priya and Rahul saying thanks",
    "reply to everyone saying thanks",
    "sabko reply karo: thanks",
])
def test_reply_broadcast_round10(text):
    plan = plan_for(text)
    assert sends(plan) == [], text
    assert plan.incomplete is True, text


# ---- executor evidence veto ---------------------------------
@pytest.mark.parametrize("verify", [
    "simulated send to Priya Sharma: hi there exact",
    "mock: sent to Priya Sharma: hi there exact",
    "test send to Priya Sharma: hi there exact",
    "outbox: Priya Sharma hi there exact",
    "copy of message to Priya Sharma: hi there exact",
    "screenshot: Priya Sharma hi there exact",
    "sent to Priya Sharma: hi there exact!",
    "sent to Priya Sharma: hi there",
    "thread Priya Sharma: hi there exact please",
    "read-back: to Priya Sharma body: hi there exact (draft)",
    "draft to Priya Sharma: hi there exact",
    "queued for Priya Sharma: hi there exact",
])
def test_evidence_veto_round10(verify):
    text = "message Priya Sharma saying hi there exact"
    delivery = FakeDelivery(verify=verify)
    executor, _ = make(delivery)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, verify
    assert len(delivery.sent) == 1
    assert "Delivered" not in " ".join(result.step_log)


@pytest.mark.parametrize("verify", [
    "delivered to Priya Sharma: hi there exact",
    "sent to Priya Sharma on whatsapp: hi there exact",
    "sent to Priya Sharma: hi there exact",
])
def test_evidence_exact_round10(verify):
    text = "message Priya Sharma saying hi there exact"
    delivery = FakeDelivery(verify=verify)
    executor, _ = make(delivery)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, (verify, result.step_log)
    assert delivery.sent[0].recipient == "Priya Sharma"
    assert delivery.sent[0].body == "hi there exact"
