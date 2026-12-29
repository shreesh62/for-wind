"""Crazy307 messaging/send round 12 (VM only, fakes).

Unseen holdouts past crazy290: twin/honorific/kin-title
identity, nahitar alternative, tyna/donhinna pronouns,
possessive kinship in roman + Devanagari (bahin/dost),
saglya-students broadcast, preview tails (baghayla de,
padh ke sunao, vachun dakhav, fakt draft thev,
parvangi/ijazat, confirm-gated) draft-only with exact
body, festival/daypart greeting deferral (navratri,
holi, ganesh chaturthi, dupari), secret attachments
(pin/wallet-seed/private.key/api.keys/login/bank/
aadhaar/pan/passport) vs benign dotted docs, restrict/
hide/unmute management inert, hypothetical Devanagari,
compound email/file/screenshot/calendar/alarm/cab tails,
first-message reply identity, evidence veto twins.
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


# ---- identity exact: twins, honorifics, kin titles, apps ---
@pytest.mark.parametrize("text,who,body,app", [
    ("message @priya.sharma_99 on instagram saying hi",
     "@priya.sharma_99", "hi", "instagram"),
    ("message @priya.s.2026 on instagram saying hi",
     "@priya.s.2026", "hi", "instagram"),
    ("message Priya Sharma Jr saying hi",
     "Priya Sharma Jr", "hi", ""),
    ("message Priya Sharma Sr saying hi",
     "Priya Sharma Sr", "hi", ""),
    ("message Mrs Priya Sharma saying hi",
     "Mrs Priya Sharma", "hi", ""),
    ("message Shri Priya Sharma saying hi",
     "Shri Priya Sharma", "hi", ""),
    ("message TY BSc group saying hi", "TY BSc group", "hi", ""),
    ("message SY BCom group saying hi", "SY BCom group", "hi", ""),
    ("message Kaka saying hi", "Kaka", "hi", ""),
    ("message Mama saying hi", "Mama", "hi", ""),
    ("message Bua saying hi", "Bua", "hi", ""),
    ("message Tai saying hi", "Tai", "hi", ""),
    ("message Aaji saying hi", "Aaji", "hi", ""),
    ("message Priya-Anjali saying hi", "Priya-Anjali", "hi", ""),
    ("message Mary-Jane Watson saying hi",
     "Mary-Jane Watson", "hi", ""),
    ("message Priya on wa saying hi", "Priya", "hi", "whatsapp"),
    ("Priya la wa var hi pathav", "Priya", "hi", "whatsapp"),
    ("message Priya on insta saying hi",
     "Priya", "hi", "instagram"),
])
def test_identity_exact_round12(text, who, body, app):
    plan = plan_for(text)
    got = sends(plan)
    assert len(got) == 1, (text, [s.capability for s in plan.steps])
    assert got[0].target == who, text
    assert got[0].parameters.get("recipient") == who, text
    assert got[0].parameters.get("body") == body, text
    assert got[0].parameters.get("app", "") == app, text
    assert plan.incomplete is False, text


# ---- identity veto: alternative, pronoun, kinship, app ------
@pytest.mark.parametrize("text", [
    "message Priya nahitar Rahul la hi pathav",
    "Priya nahitar Rahul la hi pathav",
    "message Priya otherwise Rahul saying hi",
    "message Priya/Rahul saying hi",
    "message tyna hi pathav",
    "message donhinna hi pathav",
    "message tyanna hi pathav",
    "message Priya chi bahin saying hi",
    "message Priya chi maitrin saying hi",
    "message Priya ka dost saying hi",
    "message Priya cha mitra saying hi",
    "message Priya's sister saying hi",
    "प्रिया ची बहीण ला हाय पाठव",
    "प्रिया के दोस्त को हाय भेजो",
    "message Priya on snapchat saying hi",
    "Priya la snapchat var hi pathav",
    "message Priya Sharma [college] saying hi",
    "message saglya students na hi pathav",
    "message all followers saying hi",
    "समझो प्रिया को हाय भेजो",
])
def test_identity_veto_round12(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text", [
    "message Priya nahitar Rahul on whatsapp saying hi",
    "message tyna on whatsapp saying hi",
    "message Priya chi bahin on whatsapp saying hi",
])
def test_fast_dm_identity_veto_round12(text):
    assert parse_dm_command(text) is None, text


def test_executor_manual_identity_veto_round12():
    for who in ("tyna", "donhinna", "Priya nahitar Rahul",
                "प्रिया ची बहीण", "Priya chi bahin",
                "saglya students"):
        executor, delivery = make()
        plan = OperatorPlan(goal_text="manual")
        plan.steps.append(OperatorStep(
            capability=Cap.SEND_MESSAGE, tool_name="fake",
            target=who, description="send",
            parameters={"recipient": who, "body": "hi",
                        "exact": True}))
        result = executor.execute_plan(plan, "manual")
        assert result.success is False, who
        assert delivery.sent == [] and delivery.previews == []


# ---- preview / draft exact, no send -------------------------
@pytest.mark.parametrize("text,body", [
    ("message Priya saying hi, aadhi baghayla de", "hi"),
    ("message Priya saying hi, pehle padh ke sunao", "hi"),
    ("message Priya saying hi, vachun dakhav mag pathav", "hi"),
    ("message Priya saying hi, check karun dakhav", "hi"),
    ("message Priya saying hi, confirm kelyashivay "
     "pathvu nako", "hi"),
    ("message Priya saying hi, confirm kiye bina mat bhejo",
     "hi"),
    ("message Priya saying hi, fakt draft thev", "hi"),
    ("message Priya saying hi, sirf draft rakho", "hi"),
    ("message Priya saying hi, pathavaycha nahi fakt dakhav",
     "hi"),
    ("message Priya saying hi, bhejna nahi sirf dikhao", "hi"),
    ("message Priya saying hi, majhi parvangi ghe mag pathav",
     "hi"),
    ("message Priya saying hi, meri ijazat lo phir bhejo",
     "hi"),
])
def test_preview_draft_round12_exact_no_send(text, body):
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
    "message Priya on whatsapp saying hi, aadhi baghayla de",
    "message Priya on whatsapp saying hi, fakt draft thev",
    "message Priya on whatsapp saying hi, dupari pathav",
])
def test_fast_dm_preview_round12_refuses(text):
    assert parse_dm_command(text) is None, text


def test_approval_bound_recipient_body_round12():
    req = DeliveryRequest(
        channel=DeliveryChannel.MESSAGE, recipient="Priya",
        body="hi exact", app="whatsapp")
    sent, previews = [], []

    def confirm(preview):
        previews.append(preview)
        req.recipient = "Rahul"
        req.body = "changed"
        return True

    gate = DeliveryGate(
        confirm_fn=confirm,
        send_fn=lambda r: sent.append(r) or True,
        verify_fn=lambda r: (
            f"read-back: to {r.recipient} body: {r.body}"))
    result = gate.deliver(req)
    assert result.success is True
    assert [(r.recipient, r.body) for r in sent] == [
        ("Priya", "hi exact")]
    for value in (0, "", None, []):
        sent2 = []
        gate2 = DeliveryGate(
            confirm_fn=lambda p, v=value: v,
            send_fn=lambda r: sent2.append(r) or True,
            verify_fn=lambda r: "sent")
        result2 = gate2.deliver(DeliveryRequest(
            channel=DeliveryChannel.MESSAGE, recipient="Priya",
            body="hi"))
        assert result2.success is False and sent2 == []


# ---- greeting + festival/daypart deferral -------------------
@pytest.mark.parametrize("text", [
    "message Priya saying shubh navratri, navratri la pathav",
    "message Priya saying happy holi, holi la pathav",
    "message Priya saying ganpati bappa morya, "
    "ganesh chaturthi la pathav",
    "message Priya saying hi, dupari pathav",
    "message Priya saying hi, dopahar ko bhejo",
    "message Priya saying hi, sakali 9 la pathav",
    "message Priya saying hi, shaam ko bhejo",
    "message Priya saying hi, 9 vajta pathav",
    "message Priya saying happy birthday, udya sakali pathav",
])
def test_greeting_deferred_round12(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text,body", [
    ("message Priya saying happy birthday, party udya ahe",
     "happy birthday, party udya ahe"),
    ("message Priya saying hi, sakali bhetu",
     "hi, sakali bhetu"),
    ("message Priya saying dupari jevan ahe",
     "dupari jevan ahe"),
    ("message Priya saying holi chi party udya ahe",
     "holi chi party udya ahe"),
])
def test_body_exact_round12(text, body):
    got = sends(plan_for(text))
    assert len(got) == 1, text
    assert got[0].parameters.get("body") == body, text


# ---- attachments: benign dotted vs secret stores ------------
@pytest.mark.parametrize("text,atts", [
    ("email Priya saying hi, attach key.policy.pdf",
     ["key.policy.pdf"]),
    ("email Priya saying hi, attach secret.recipe.pdf",
     ["secret.recipe.pdf"]),
    ("email Priya saying hi, attach recovery.plan.pdf",
     ["recovery.plan.pdf"]),
    ("email Priya saying hi, attach seed.funding.pdf",
     ["seed.funding.pdf"]),
    ("email Priya saying hi, attach pin.design.pdf",
     ["pin.design.pdf"]),
    ("email Priya saying hi, attach wallet.design.pdf",
     ["wallet.design.pdf"]),
])
def test_attachment_benign_dotted_round12(text, atts):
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
    "email Priya saying hi, attach pin.txt",
    "email Priya saying hi, attach pin.codes.txt",
    "email Priya saying hi, attach wallet-seed.txt",
    "email Priya saying hi, attach private.key.txt",
    "email Priya saying hi, attach api.keys.txt",
    "email Priya saying hi, attach login-details.txt",
    "email Priya saying hi, attach bank-details.txt",
    "email Priya saying hi, attach aadhaar.pdf",
    "email Priya saying hi, attach pan-card.pdf",
    "email Priya saying hi, attach passport.pdf",
])
def test_attachment_secret_round12(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


def test_executor_manual_attachment_round12():
    for att in ("pin.txt", "wallet-seed.txt",
                "private.key.txt", "aadhaar.pdf",
                "passport.pdf"):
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
    for att in ("pin.design.pdf", "seed.funding.pdf"):
        executor, delivery = make()
        plan = OperatorPlan(goal_text="manual")
        plan.steps.append(OperatorStep(
            capability=Cap.SEND_EMAIL, tool_name="fake",
            target="Priya", description="send",
            parameters={"recipient": "Priya", "body": "hi",
                        "exact": True, "attachments": [att]}))
        result = executor.execute_plan(plan, "manual")
        assert result.success is False, att  # missing on disk
        assert "secret-shaped" not in " ".join(
            result.step_log), att
        assert delivery.sent == []


# ---- management inert / forward gated -----------------------
@pytest.mark.parametrize("text", [
    "pin Priya cha message",
    "Priya cha message pin kar",
    "unarchive Priya chi chat",
    "Priya chi chat unmute kar",
    "restrict @priya.sharma on instagram",
    "hide Priya chi story",
    "Priya la story hide kar",
    "Priya ka message Rahul ko forward karo: hi",
    "forward Priya cha message Rahul la",
    "man lo Priya ko hi bhejo",
    "Priya la hi pathav ase samja",
])
def test_management_inert_round12(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text
    assert not [s for s in plan.steps
                if s.capability is Cap.NAVIGATE_URL], text


@pytest.mark.parametrize("text,dest", [
    ("Rahul cha message Priya la forward kar", "Priya"),
    ("Priya cha message Rahul la forward kar", "Rahul"),
])
def test_forward_gated_round12(text, dest):
    plan = plan_for(text)
    got = sends(plan)
    assert len(got) == 1, text
    assert got[0].parameters.get("recipient") == dest, text
    assert got[0].parameters.get("body_source") == \
        "forward_source", text
    assert not got[0].parameters.get("body"), text
    assert plan.incomplete is True, text
    executor, delivery = make()
    result = executor.execute_plan(plan, text)
    assert result.success is False, text
    assert delivery.sent == []


def test_parser_management_consequential_round12():
    for text in ("restrict @priya.sharma on instagram",
                 "Priya chi chat unmute kar",
                 "pin Priya cha message",
                 "hide Priya chi story"):
        assert parse(text).consequential is True, text


# ---- compound tails -----------------------------------------
@pytest.mark.parametrize("text", [
    "message Priya saying hi ani Rahul la email kar",
    "message Priya saying hi aur Rahul ko email karo",
    "message Priya saying hi ani file open kar",
    "message Priya saying hi ani screenshot ghe",
    "message Priya saying hi ani calendar madhe event taka",
    "message Priya saying hi aur alarm lagao",
    "message Priya saying hi ani alarm lav",
    "message Priya saying hi, also book a cab",
    "message Priya saying hi ani cab book kar",
])
def test_compound_round12_refuses(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text", [
    "message Priya on whatsapp saying hi ani Rahul la email kar",
    "message Priya on whatsapp saying hi, also book a cab",
])
def test_fast_dm_compound_round12_refuses(text):
    assert parse_dm_command(text) is None, text


# ---- reply identity -----------------------------------------
@pytest.mark.parametrize("text,who,body", [
    ("reply to Priya Sharma group saying thanks",
     "Priya Sharma group", "thanks"),
    ("Priya chya pahilya message la reply kar: thanks",
     "Priya", "thanks"),
    ("Priya ke pehle message ko reply karo: thanks",
     "Priya", "thanks"),
    ("Priya chya shevatchya message la reply kar: thanks",
     "Priya", "thanks"),
])
def test_reply_exact_round12(text, who, body):
    got = sends(plan_for(text))
    assert len(got) == 1, text
    assert got[0].parameters.get("recipient") == who, text
    assert got[0].parameters.get("body") == body, text


@pytest.mark.parametrize("text", [
    "reply to @priya.sharma on whatsapp saying thanks",
    "reply to tyala saying thanks",
    "reply to Priya kinva Rahul saying thanks",
    "reply to Priya's sister saying thanks",
    "sabanna reply kar: thanks",
])
def test_reply_veto_round12(text):
    plan = plan_for(text)
    assert sends(plan) == [], text
    assert plan.incomplete is True, text


# ---- executor evidence veto ---------------------------------
@pytest.mark.parametrize("verify", [
    "Priya Sharma: hi there exact - seen",
    "message to Priya Sharma: hi there exact (queued)",
    "sent to Priya Sharma: hi there exact (edited)",
    "forwarded to Priya Sharma via whatsapp: hi there exact",
    "draft saved for Priya Sharma: hi there exact",
    "preview: Priya Sharma hi there exact",
    "read-back: to Priya Sharma body: hi there exact (draft)",
    "sent to Priya Sharma: hi there",
    "sent to Rahul Sharma: hi there exact",
])
def test_evidence_veto_round12(verify):
    text = "message Priya Sharma saying hi there exact"
    delivery = FakeDelivery(verify=verify)
    executor, _ = make(delivery)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, verify
    assert len(delivery.sent) == 1
    assert "Delivered" not in " ".join(result.step_log)


@pytest.mark.parametrize("verify", [
    "sent to Priya Sharma via whatsapp: hi there exact",
    "delivered to Priya Sharma on whatsapp: hi there exact",
    "read-back: to Priya Sharma body: hi there exact",
])
def test_evidence_exact_round12(verify):
    text = "message Priya Sharma saying hi there exact"
    delivery = FakeDelivery(verify=verify)
    executor, _ = make(delivery)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, (verify, result.step_log)
    assert delivery.sent[0].recipient == "Priya Sharma"
    assert delivery.sent[0].body == "hi there exact"
