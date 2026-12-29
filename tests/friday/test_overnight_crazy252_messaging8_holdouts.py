"""Crazy252 messaging/send round 8 (VM only, fakes).

Deeper holdouts past crazy236: similar-name / kinship /
lettered-group identity, everyone-in / group-members /
whole/entire / saglya-<plural> broadcast, preview frames
and preview/hold/confirm tails (exact draft, never sent),
greeting + clock/daypart/weekday deferral, benign
key-concepts / secret-santa / token-ring attachment
compounds, forward-email and edit/change management,
thinking/reported/conditional inert, and executor
wrong-recipient evidence veto (correct name+body elsewhere
in the evidence never proves delivery). Invented
recipients only; nothing sends for real (T21 gated).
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


# ---- identity: similar names, kinship, lettered groups -----
@pytest.mark.parametrize("text,who,app", [
    ("message Priyanka Sharma saying hi", "Priyanka Sharma", ""),
    ("message Priya Sharma Verma Singh saying hi",
     "Priya Sharma Verma Singh", ""),
    ("message S. Priya saying hi", "S. Priya", ""),
    ("message Ms Priya Sharma saying hi", "Ms Priya Sharma", ""),
    ("message Kaka saying hi", "Kaka", ""),
    ("message Kaki saying hi", "Kaki", ""),
    ("message Mama saying hi", "Mama", ""),
    ("message Aajoba saying hi", "Aajoba", ""),
    ("message Aatya saying hi", "Aatya", ""),
    ("message Chacha saying hi", "Chacha", ""),
    ("message Bua saying hi", "Bua", ""),
    ("message Sakhi Girls group saying hi",
     "Sakhi Girls group", ""),
    ("message 2027 Batch A group saying hi",
     "2027 Batch A group", ""),
    ("message Class 12 A group saying hi",
     "Class 12 A group", ""),
    ("message XII Science group saying hi",
     "XII Science group", ""),
    ("message Priya cha mitra group saying hi",
     "Priya cha mitra group", ""),
    ("message Sharma family group saying hi",
     "Sharma family group", ""),
    ("message Priya on telegram saying hi", "Priya", "telegram"),
    ("Priya ko telegram par hi bhejo", "Priya", "telegram"),
    ("instagram message @priya.sharma saying hi",
     "@priya.sharma", "instagram"),
])
def test_identity_exact_round8(text, who, app):
    plan = plan_for(text)
    got = sends(plan)
    assert len(got) == 1, (text, [s.capability for s in plan.steps])
    assert got[0].target == who, text
    assert got[0].parameters.get("recipient") == who, text
    assert got[0].parameters.get("body") == "hi", text
    assert got[0].parameters.get("app", "") == app, text
    assert plan.incomplete is False, text


@pytest.mark.parametrize("text", [
    "message Priya on signal saying hi",
    "message Priya on messenger saying hi",
    "message @priya.sharma saying hi",
    "प्रिया ला सिग्नल वर संदेश पाठव: हाय",
])
def test_unknown_app_round8_no_send(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


# ---- broadcast sets are never a named thread ----------------
@pytest.mark.parametrize("text", [
    "message everyone in Family group saying hi",
    "message Family group members saying hi",
    "message whole office saying hi",
    "message entire team saying hi",
    "message saglya mitranna hi pathav",
    "message saglya vidyarthyanna hi pathav",
    "message all members of Family group saying hi",
    "message the whole class saying hi",
])
def test_broadcast_round8_no_send(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text", [
    "message everyone in Family group on whatsapp saying hi",
    "message Family group members on whatsapp saying hi",
    "message whole office on whatsapp saying hi",
    "message entire team on whatsapp saying hi",
])
def test_fast_dm_broadcast_round8_refuses(text):
    assert parse_dm_command(text) is None, text


# ---- preview / hold / confirm: exact draft, never sent -----
@pytest.mark.parametrize("text,body", [
    ("preview a message to Priya saying hi", "hi"),
    ("show me a preview of message to Priya saying hi", "hi"),
    ("Priya sathi message preview dakhav: hi", "hi"),
    ("Priya ke liye message preview dikhao: hi", "hi"),
    ("प्रिया साठी संदेश पूर्वावलोकन दाखव: हाय", "हाय"),
    ("message Priya saying hi, preview first", "hi"),
    ("message Priya saying hi, show preview first", "hi"),
    ("message Priya saying hi, pehle preview dikhao", "hi"),
    ("message Priya saying hi, aadhi preview dakhav", "hi"),
    ("message Priya saying hi, hold it", "hi"),
    ("message Priya saying hi, wait before sending", "hi"),
    ("message Priya saying hi, send it after I confirm", "hi"),
    ("message Priya saying hi, mi sanglyavar pathav", "hi"),
    ("message Priya saying hi, main bolu tab bhejo", "hi"),
    ("message Priya saying hi, confirm kelyavar pathav", "hi"),
])
def test_preview_hold_round8_exact_no_send(text, body):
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
    "message Priya on whatsapp saying hi, preview first",
    "message Priya on whatsapp saying hi, hold it",
    "message Priya on whatsapp saying hi, "
    "send it after I confirm",
    "message Priya on whatsapp saying hi, "
    "mi sanglyavar pathav",
])
def test_fast_dm_preview_hold_round8_refuses(text):
    assert parse_dm_command(text) is None, text


@pytest.mark.parametrize("text,body", [
    ("message Priya saying preview first please",
     "preview first please"),
    ("message Priya saying hold it please", "hold it please"),
    ("message Priya saying good morning everyone",
     "good morning everyone"),
    ("message Priya saying monday morning bhetu",
     "monday morning bhetu"),
])
def test_body_literal_neighbours_round8(text, body):
    got = sends(plan_for(text))
    assert len(got) == 1, text
    assert got[0].parameters.get("body") == body, text


def test_fast_dm_body_literal_round8():
    dm = parse_dm_command(
        "message Priya on whatsapp saying preview first please")
    assert dm is not None and dm.message == "preview first please"


# ---- greeting + time deferral -------------------------------
@pytest.mark.parametrize("text", [
    "message Priya saying good morning, send at 9",
    "message Priya saying good evening, send tomorrow",
    "message Priya saying hi, ratri 9 vajta pathav",
    "message Priya saying hi, subah 9 baje bhejo",
    "message Priya saying hi, somvari sakali pathav",
    "message Priya saying hi, monday morning bhejo",
    "Priya la sakali hi pathav",
    "Priya ko subah hi bhejo",
    "प्रिया ला सकाळी हाय पाठव",
])
def test_greeting_time_deferred_round8(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text", [
    "message Priya on whatsapp saying good morning, send at 9",
    "message Priya on whatsapp saying hi, ratri 9 vajta pathav",
    "message Priya on whatsapp saying hi, "
    "somvari sakali pathav",
])
def test_fast_dm_greeting_time_round8_refuses(text):
    assert parse_dm_command(text) is None, text


# ---- attachments: benign compounds bind exact ---------------
@pytest.mark.parametrize("text,atts", [
    ("email Priya saying hi, attach key-concepts.pdf",
     ["key-concepts.pdf"]),
    ("email Priya saying hi, attach key-points.pdf",
     ["key-points.pdf"]),
    ("email Priya saying hi, attach secret-santa-list.pdf",
     ["secret-santa-list.pdf"]),
    ("email Priya saying hi, attach token-ring-notes.pdf",
     ["token-ring-notes.pdf"]),
    ("email Priya saying hi, attach token-ring.pdf",
     ["token-ring.pdf"]),
    ("email Priya saying hi, attach report.pdf and "
     "key-concepts.pdf", ["report.pdf", "key-concepts.pdf"]),
])
def test_attachment_benign_round8(text, atts):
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
    "email Priya saying hi, attach secret-key.txt",
    "email Priya saying hi, attach api-key.txt",
    "email Priya saying hi, attach token.txt",
])
def test_attachment_secret_still_refused_round8(text):
    plan = plan_for(text)
    assert sends(plan) == [], text
    assert plan.incomplete is True, text


# ---- forward / edit: gated or inert, never a fresh send ----
@pytest.mark.parametrize("text", [
    "forward Priya's email to Rahul",
    "forward the email from Priya to Rahul",
])
def test_forward_email_gated_round8(text):
    plan = plan_for(text)
    assert plan.incomplete is True, text
    executor, delivery = make()
    result = executor.execute_plan(plan, text)
    assert result.success is False, text
    assert delivery.sent == [] and delivery.previews == []


@pytest.mark.parametrize("text", [
    "Priya cha email Rahul la forward kar",
    "Priya ka email Rahul ko forward karo",
    "प्रिया चा ईमेल राहुल ला फॉरवर्ड कर",
    "change my message to Priya to bye",
    "Priya la pathavlela message badal",
    "Priya ko bheja message badlo",
    "प्रिया ला पाठवलेला संदेश बदला",
    "edit the message to Priya",
])
def test_forward_edit_never_sends_round8(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text
    assert parse(text).consequential is True, text


# ---- reported / conditional / thinking inert ----------------
@pytest.mark.parametrize("text", [
    "I think I should message Priya saying hi",
    "vichaar karto Priya la message pathavaycha",
    "Priya said message Rahul saying hi",
    "Priya told me to message Rahul saying hi",
    "agar Priya bole to message bhejo: hi",
    "if Priya says yes, message her saying hi",
    "kadachit Priya la message pathav: hi",
    "shayad Priya ko message bhejo: hi",
    "कदाचित प्रिया ला संदेश पाठव: हाय",
])
def test_inert_round8_no_send(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


# ---- executor wall: wrong-recipient evidence veto ----------
@pytest.mark.parametrize("verify", [
    "chat with Rahul Verma: Priya Sharma hi there exact",
    "Priya Sharma hi there exact in Rahul Verma chat",
    "delivered to Rahul: hi there exact Priya Sharma",
    "to: Rahul Verma Priya Sharma: hi there exact",
    "message sent to Priya Sharmaa: hi there exact",
    "Priya Sharmas chat: hi there exact",
    "search results: Priya Sharma hi there exact",
    "contact list: Priya Sharma hi there exact",
    "typing in Priya Sharma chat: hi there exact",
    "Priya Sharma is typing hi there exact",
    "last seen Priya Sharma hi there exact",
    "forwarded to Priya Sharma: hi there exact",
    "edited message to Priya Sharma: hi there exact",
])
def test_wrong_recipient_evidence_veto_round8(verify):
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
    "delivered to Priya Sharma: hi there exact",
])
def test_exact_recipient_evidence_delivers_round8(verify):
    text = "message Priya Sharma saying hi there exact"
    delivery = FakeDelivery(verify=verify)
    executor, _ = make(delivery)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, (verify, result.step_log)
    assert delivery.sent[0].recipient == "Priya Sharma"
    assert delivery.sent[0].body == "hi there exact"
