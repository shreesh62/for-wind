"""Crazy270 messaging/send round 9 (VM only, fakes).

Deeper holdouts past crazy252: possessive-kinship refusal
and insta/wa abbreviations, every/rest/both/audience and
Indic quantifier broadcast, show-me/approval/save tails
(exact draft, never sent), greeting + daypart/event
deferral, benign token-of/key-signature/session/pin/
otp-in attachment compounds and dotted file identity,
forward/unsend/inert shapes, and executor non-delivery
evidence veto. Invented recipients only; nothing sends
for real (T21 gated).
"""
from types import SimpleNamespace as NS

import pytest

from friday.actions.delivery import DeliveryGate
from friday.conversation.parser import parse
from friday.executor import GoalExecutor
from friday.human.fast_dm import parse_dm_command
from friday.planner.operator_planner import OperatorPlanner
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


# ---- identity: possessive kinship + app abbreviations ------
@pytest.mark.parametrize("text,who,body,app", [
    ("message Fr Joseph saying hi", "Fr Joseph", "hi", ""),
    ("message Mami saying hi", "Mami", "hi", ""),
    ("message Vahini saying hi", "Vahini", "hi", ""),
    ("message Std 12 B group saying hi", "Std 12 B group",
     "hi", ""),
    ("message SE Comp group saying hi", "SE Comp group",
     "hi", ""),
    ("message Priya on insta saying hi", "Priya", "hi",
     "instagram"),
    ("Priya la insta var hi pathav", "Priya", "hi",
     "instagram"),
    ("Priya ko insta par hi bhejo", "Priya", "hi",
     "instagram"),
    ("प्रिया ला इंस्टा वर हाय पाठव", "प्रिया", "हाय",
     "instagram"),
    ("message Priya on wa saying hi", "Priya", "hi",
     "whatsapp"),
])
def test_identity_exact_round9(text, who, body, app):
    plan = plan_for(text)
    got = sends(plan)
    assert len(got) == 1, (text, [s.capability for s in plan.steps])
    assert got[0].target == who, text
    assert got[0].parameters.get("recipient") == who, text
    assert got[0].parameters.get("body") == body, text
    assert got[0].parameters.get("app", "") == app, text
    assert plan.incomplete is False, text


def test_fast_dm_insta_alias_and_kinship():
    dm = parse_dm_command("message Priya on insta saying hi")
    assert dm is not None and dm.app == "instagram"
    assert dm.recipient == "Priya" and dm.message == "hi"
    # Possessive kinship names a relation, not an exact
    # thread (round4/5 pin): fast lane refuses it too.
    assert parse_dm_command(
        "message Priya chi aai on whatsapp saying hi") is None


# ---- broadcast quantifiers / audience sets -----------------
@pytest.mark.parametrize("text", [
    "message every student saying hi",
    "message rest of the class saying hi",
    "message both of them saying hi",
    "message subscribers saying hi",
    "message followers saying hi",
    "message audience saying hi",
    "message har ek ko hi bhejo",
    "message pratyekala hi pathav",
    "message doghanna hi pathav",
    "message dono ko hi bhejo",
    "message teeno ko hi bhejo",
    "message tighanna hi pathav",
    "message Priya chi aai saying hi",
    "message Priya ki mummy saying hi",
    "message Priya cha bhau saying hi",
    "Priya chi aai la hi pathav",
    "Priya ki mummy ko hi bhejo",
    "प्रिया ची आई ला हाय पाठव",
    "sabko hi bhejo",
    "सगळ्यांना हाय पाठव",
])
def test_broadcast_round9_no_send(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text", [
    "message every student on whatsapp saying hi",
    "message subscribers on whatsapp saying hi",
    "message followers on whatsapp saying hi",
    "message audience on whatsapp saying hi",
])
def test_fast_dm_broadcast_round9_refuses(text):
    assert parse_dm_command(text) is None, text


# ---- preview/approval/save tails: exact draft, never sent --
@pytest.mark.parametrize("text,body", [
    ("message Priya saying hi, show me before sending", "hi"),
    ("message Priya saying hi, dikha ke bhejo", "hi"),
    ("message Priya saying hi, dakhavun pathav", "hi"),
    ("message Priya saying hi, baghun pathav", "hi"),
    ("message Priya saying hi, dekh ke bhejo", "hi"),
    ("message Priya saying hi, check karun pathav", "hi"),
    ("message Priya saying hi, vicharun pathav", "hi"),
    ("message Priya saying hi, puchh ke bhejo", "hi"),
    ("message Priya saying hi, approval gheun pathav", "hi"),
    ("message Priya saying hi, manjuri milalyavar pathav",
     "hi"),
    ("message Priya saying hi, permission milne par bhejo",
     "hi"),
    ("message Priya saying hi, confirm karun pathav", "hi"),
    ("message Priya saying hi, confirm karke bhejo", "hi"),
    ("message Priya saying hi, thevun de", "hi"),
    ("message Priya saying hi, rakho abhi", "hi"),
    ("message Priya saying hi, save karun thev", "hi"),
    ("message Priya saying hi, save karke rakho", "hi"),
    ("draft kar Priya sathi: hi", "hi"),
    ("Priya sathi draft lihun thev: hi", "hi"),
    ("Priya ke liye likh do, bhejna mat: hi", "hi"),
])
def test_preview_save_round9_exact_no_send(text, body):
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
    "show me before sending",
    "message Priya on whatsapp saying hi, dikha ke bhejo",
    "message Priya on whatsapp saying hi, save karun thev",
    "message Priya on whatsapp saying hi, "
    "approval gheun pathav",
])
def test_fast_dm_preview_save_round9_refuses(text):
    assert parse_dm_command(text) is None, text


@pytest.mark.parametrize("text,body", [
    ("message Priya saying show me before sending please",
     "show me before sending please"),
    ("message Priya saying save karun thev please",
     "save karun thev please"),
    ("message Priya saying salary aalyavar bhetu",
     "salary aalyavar bhetu"),
])
def test_body_literal_neighbours_round9(text, body):
    got = sends(plan_for(text))
    assert len(got) == 1, text
    assert got[0].parameters.get("body") == body, text


# ---- greeting + time / event deferral ----------------------
@pytest.mark.parametrize("text", [
    "message Priya saying shubh sakal, sakali 8 la pathav",
    "message Priya saying suprabhat, kal subah bhejo",
    "message Priya saying namaskar, udya sakali pathav",
    "message Priya saying hi, aaj shaam ko bhejo",
    "message Priya saying hi, month end la pathav",
    "message Priya saying hi, salary aalyavar pathav",
    "message Priya saying hi, result aalyavar pathav",
    "message Priya saying hi, ghar pohchlyavar pathav",
    "message Priya saying hi, train madhe baslyavar pathav",
])
def test_greeting_event_deferred_round9(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text", [
    "message Priya on whatsapp saying shubh sakal, "
    "sakali 8 la pathav",
    "message Priya on whatsapp saying hi, aaj shaam ko bhejo",
    "message Priya on whatsapp saying hi, "
    "salary aalyavar pathav",
])
def test_fast_dm_greeting_event_round9_refuses(text):
    assert parse_dm_command(text) is None, text


# ---- attachments: benign compounds + dotted identity -------
@pytest.mark.parametrize("text,atts", [
    ("email Priya saying hi, attach token-of-appreciation.pdf",
     ["token-of-appreciation.pdf"]),
    ("email Priya saying hi, attach key-signature.pdf",
     ["key-signature.pdf"]),
    ("email Priya saying hi, attach session-notes.pdf",
     ["session-notes.pdf"]),
    ("email Priya saying hi, attach session-planning.pdf",
     ["session-planning.pdf"]),
    ("email Priya saying hi, attach pin-cushion.pdf",
     ["pin-cushion.pdf"]),
    ("email Priya saying hi, attach otp-in-banking-guide.pdf",
     ["otp-in-banking-guide.pdf"]),
    ("email Priya saying hi, attach report.final.pdf",
     ["report.final.pdf"]),
    ("email Priya saying hi, attach archive.tar.gz",
     ["archive.tar.gz"]),
    ("email Priya saying hi, attach secret.txt.pdf",
     ["secret.txt.pdf"]),
])
def test_attachment_benign_round9(text, atts):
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
    "email Priya saying hi, attach report.pdf.exe",
    "email Priya saying hi, attach token.txt",
])
def test_attachment_lookalike_still_refused_round9(text):
    plan = plan_for(text)
    assert sends(plan) == [], text
    assert plan.incomplete is True, text


# ---- forward / unsend / inert: never a fresh send ----------
@pytest.mark.parametrize("text", [
    "forward Priya's voice note to Rahul",
    "forward Priya's sticker to Rahul",
    "Priya cha photo Rahul la pathav",
    "unsend my message to Priya",
    "Priya la pathavlela message mage ghe",
    "Priya ko bheja message wapas lo",
    "प्रिया ला पाठवलेला संदेश मागे घे",
    "pin Priya's message",
    "archive Priya's chat",
    "Priya ne sangitle Rahul la hi pathav",
    "soch raha hu Priya ko hi bheju",
    "jar Priya mhanali tar hi pathav",
    "maybe message Priya saying hi",
])
def test_forward_unsend_inert_round9(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text", [
    "Priya la pathavlela message mage ghe",
    "Priya ko bheja message wapas lo",
    "प्रिया ला पाठवलेला संदेश मागे घे",
])
def test_parser_unsend_consequential_round9(text):
    assert parse(text).consequential is True, text


# ---- executor wall: non-delivery evidence veto -------------
@pytest.mark.parametrize("verify", [
    "inbox: Priya Sharma hi there exact",
    "unread from Priya Sharma: hi there exact",
    "Priya Sharma reacted: hi there exact",
    "notification: Priya Sharma hi there exact",
    "preview: Priya Sharma hi there exact",
    "sending to Priya Sharma: hi there exact",
    "will send to Priya Sharma: hi there exact",
    "recipient: Rahul Verma Priya Sharma hi there exact",
    "chat: Rahul Verma Priya Sharma hi there exact",
    "thread Rahul Verma: Priya Sharma hi there exact",
    "conversation Rahul Verma: Priya Sharma hi there exact",
    "Priya Sharma (2 unread): hi there exact",
    "Priya Sharma online: hi there exact",
    "seen by Priya Sharma: hi there exact",
    "Priya Sharma: hi there exact (edited)",
    "Priya Sharma: hi there exact (forwarded)",
    "quoted Priya Sharma: hi there exact",
])
def test_wrong_recipient_evidence_veto_round9(verify):
    text = "message Priya Sharma saying hi there exact"
    delivery = FakeDelivery(verify=verify)
    executor, _ = make(delivery)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, verify
    assert len(delivery.sent) == 1
    assert "Delivered" not in " ".join(result.step_log)


@pytest.mark.parametrize("verify", [
    "read-back: to Priya Sharma body: hi there exact",
    "sent to Priya Sharma: hi there exact",
    "thread Priya Sharma: hi there exact",
])
def test_exact_recipient_evidence_delivers_round9(verify):
    text = "message Priya Sharma saying hi there exact"
    delivery = FakeDelivery(verify=verify)
    executor, _ = make(delivery)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, (verify, result.step_log)
    assert delivery.sent[0].recipient == "Priya Sharma"
    assert delivery.sent[0].body == "hi there exact"
