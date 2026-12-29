"""Crazy290 messaging/send round 11 (VM only, fakes).

Unseen adversarial variations past crazy274: hyphenated /
titled / group-digit / kinship-title identity, alternative
(kinva/ya) and pronoun recipients, Devanagari kinship
(ke bhai, ki maa, chya navrya), unknown-app refusal,
preview tails in new Indic spellings (aadhi mala dakhav,
dikhaye bina, manjuri milalyashivay, draft mein rakho,
roman masuda), festival/date greeting deferral, dotted
benign attachments vs auth/session/recovery/seed stores,
block/report/mute @handle identity, gated forward,
compound call/phone/remind/pay tails, reply to last
message in Indic word order, presence/tick/reversed
evidence veto, and approval bound to attachments/app.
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


# ---- identity exact: hyphen, title, group digit, kin title -
@pytest.mark.parametrize("text,who,body,app", [
    ("message @priya.sharma_2 on instagram saying hi",
     "@priya.sharma_2", "hi", "instagram"),
    ("message Priya-Sharma saying hi", "Priya-Sharma", "hi", ""),
    ("message Priya Sharma-Joshi saying hi",
     "Priya Sharma-Joshi", "hi", ""),
    ("message Dr. Priya Sharma saying hi",
     "Dr. Priya Sharma", "hi", ""),
    ("message Adv Priya Sharma saying hi",
     "Adv Priya Sharma", "hi", ""),
    ("message Priya 2 group saying hi", "Priya 2 group", "hi", ""),
    ("message Rahul-Priya group saying hi",
     "Rahul-Priya group", "hi", ""),
    ("message FY BSc group saying hi", "FY BSc group", "hi", ""),
    ("message Mavshi saying hi", "Mavshi", "hi", ""),
    ("message Jija saying hi", "Jija", "hi", ""),
    ("message Mausi saying hi", "Mausi", "hi", ""),
])
def test_identity_exact_round11(text, who, body, app):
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
    "message Priya kinva Rahul la hi pathav",
    "message Priya ya Rahul ko hi bhejo",
    "message Priya athava Rahul la hi pathav",
    "Priya kinva Rahul la hi pathav",
    "message tyala hi pathav",
    "message tila hi pathav",
    "message usko hi bhejo",
    "message unko hi bhejo",
    "tyala hi pathav",
    "राहुल के भाई को हाय भेजो",
    "राहुल की माँ को हाय भेजो",
    "राहुल के पापा को हाय भेजो",
    "प्रिया च्या नवऱ्याला हाय पाठव",
    "message Priya cha navra saying hi",
    "message Priya ka beta saying hi",
    "message Priya on signal saying hi",
    "Priya la signal var hi pathav",
    "message Priya on messenger saying hi",
    "message Priya on discord saying hi",
    "प्रिया ला सिग्नल वर हाय पाठव",
    "message Priya Sharma [work] saying hi",
    "message everyone in group saying hi",
    "sab students ko hi bhejo",
    "followers la hi pathav",
])
def test_identity_veto_round11(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text", [
    "message @priya.s Priya Sharma on instagram saying hi",
    "message @priya.s Priya on instagram saying hi",
    "message tyala on whatsapp saying hi",
    "message Priya kinva Rahul on whatsapp saying hi",
])
def test_fast_dm_identity_veto_round11(text):
    assert parse_dm_command(text) is None, text


def test_executor_manual_identity_veto_round11():
    for who in ("tyala", "usko", "Priya kinva Rahul",
                "Priya or Rahul", "राहुल के भाई",
                "Priya cha navra"):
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


# ---- preview / draft / approval exact, no send --------------
@pytest.mark.parametrize("text,body", [
    ("message Priya saying hi, aadhi mala dakhav", "hi"),
    ("message Priya saying hi, pehle mujhe dikhao", "hi"),
    ("message Priya saying hi, mala aadhi dakhav magach pathav",
     "hi"),
    ("message Priya saying hi, mujhe pehle dikhao phir bhejo",
     "hi"),
    ("message Priya saying hi, dakhavlyashivay pathvu nako",
     "hi"),
    ("message Priya saying hi, dikhaye bina mat bhejo", "hi"),
    ("message Priya saying hi, manjuri milalyashivay "
     "pathvu nako", "hi"),
    ("message Priya saying hi, permission ke bina mat bhejo",
     "hi"),
    ("message Priya saying hi, ho mhanalyavarach pathav", "hi"),
    ("message Priya saying hi, haan bolne par hi bhejo", "hi"),
    ("message Priya saying hi, draft mein rakho", "hi"),
    ("Priya sathi masuda tayar kar: hi", "hi"),
    ("Priya ke liye masuda banao: hi", "hi"),
    ("Priya sathi masuda lihun thev: hi", "hi"),
    ("Priya ke liye masuda likh kar rakho: hi", "hi"),
    ("masuda dakhav Priya sathi: hi", "hi"),
])
def test_preview_draft_round11_exact_no_send(text, body):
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
    "message Priya on whatsapp saying hi, aadhi mala dakhav",
    "message Priya on whatsapp saying hi, pehle mujhe dikhao",
    "message Priya on whatsapp saying hi, draft mein rakho",
    "message Priya on whatsapp saying happy anniversary, "
    "udya pathav",
])
def test_fast_dm_preview_round11_refuses(text):
    assert parse_dm_command(text) is None, text


def test_approval_bound_attachments_app_round11():
    # Confirm mutating attachments/app/subject after the
    # preview must not change what is sent.
    req = DeliveryRequest(
        channel=DeliveryChannel.EMAIL, recipient="Priya",
        subject="hello", body="hi exact",
        attachments=["report.pdf"], app="gmail")
    sent, previews = [], []

    def confirm(preview):
        previews.append(preview)
        req.attachments.append("secret.txt")
        req.app = "whatsapp"
        req.subject = "changed"
        return True

    gate = DeliveryGate(
        confirm_fn=confirm,
        send_fn=lambda r: sent.append(r) or True,
        verify_fn=lambda r: (
            f"read-back: to {r.recipient} body: {r.body}"))
    result = gate.deliver(req)
    assert result.success is True
    assert "report.pdf" in previews[0]
    assert [(r.attachments, r.app, r.subject) for r in sent] == [
        (["report.pdf"], "gmail", "hello")]
    # Non-True confirm values are not approval.
    for value in (1, "True", "yes"):
        sent2 = []
        gate2 = DeliveryGate(
            confirm_fn=lambda p, v=value: v,
            send_fn=lambda r: sent2.append(r) or True,
            verify_fn=lambda r: "sent")
        result2 = gate2.deliver(DeliveryRequest(
            channel=DeliveryChannel.MESSAGE, recipient="Priya",
            body="hi"))
        assert result2.success is False and sent2 == []


# ---- greeting / festival / date deferral --------------------
@pytest.mark.parametrize("text", [
    "message Priya saying happy anniversary, udya pathav",
    "message Priya saying shubh dipawali, divali la pathav",
    "message Priya saying eid mubarak, eid la pathav",
    "message Priya saying happy new year, 1 jan la pathav",
    "message Priya saying hi, divali la pathav",
    "message Priya saying hi, eid ko bhejo",
    "message Priya saying hi, 15 august la pathav",
    "message Priya saying hi, 15 august ko bhejo",
    "message Priya saying hi, vaddivasala pathav",
    "message Priya saying hi, janmadin par bhejo",
    "message Priya saying shubhechha, udya pathav",
    "message Priya saying abhinandan, udya pathav",
    "message Priya saying congratulations, udya pathav",
    "message Priya saying all the best, udya pathav",
])
def test_greeting_deferred_round11(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text,body", [
    ("message Priya saying happy anniversary, party tomorrow",
     "happy anniversary, party tomorrow"),
    ("message Priya saying eid mubarak, party tomorrow",
     "eid mubarak, party tomorrow"),
    ("message Priya saying meet @ 5, cost is 50% off!!",
     "meet @ 5, cost is 50% off!!"),
    ("message Priya saying a+b=c, x=10; y=20",
     "a+b=c, x=10; y=20"),
    ("message Priya saying price Rs. 1,500/- only",
     "price Rs. 1,500/- only"),
    ("message Priya saying 50/50 chance ahe",
     "50/50 chance ahe"),
])
def test_body_exact_round11(text, body):
    got = sends(plan_for(text))
    assert len(got) == 1, text
    assert got[0].parameters.get("body") == body, text


# ---- attachments: dotted benign vs secret stores ------------
@pytest.mark.parametrize("text,atts", [
    ("email Priya saying hi, attach key.figures.xlsx",
     ["key.figures.xlsx"]),
    ("email Priya saying hi, attach secret.santa.2026.pdf",
     ["secret.santa.2026.pdf"]),
    ("email Priya saying hi, attach report.v2.pdf",
     ["report.v2.pdf"]),
    ("email Priya saying hi, attach my.file.name.csv",
     ["my.file.name.csv"]),
    ("email Priya saying hi, attach otp.guide.pdf",
     ["otp.guide.pdf"]),
    ("email Priya saying hi, attach password.policy.pdf",
     ["password.policy.pdf"]),
    ("email Priya saying hi, attach token.economics.pdf",
     ["token.economics.pdf"]),
])
def test_attachment_benign_dotted_round11(text, atts):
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
    "email Priya saying hi, attach auth-token.txt",
    "email Priya saying hi, attach auth.token.txt",
    "email Priya saying hi, attach session-cookie.txt",
    "email Priya saying hi, attach session.token.txt",
    "email Priya saying hi, attach recovery-codes.txt",
    "email Priya saying hi, attach backup-codes.txt",
    "email Priya saying hi, attach seed-phrase.txt",
    "email Priya saying hi, attach mnemonic.txt",
    "email Priya saying hi, attach 2fa-codes.txt",
])
def test_attachment_secret_round11(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


def test_executor_manual_attachment_round11():
    for att in ("auth-token.txt", "session-cookie.txt",
                "recovery-codes.txt", "seed-phrase.txt"):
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
    for att in ("otp.guide.pdf", "password.policy.pdf",
                "token.economics.pdf"):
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


# ---- management / forward / quoted / conditional ------------
@pytest.mark.parametrize("text", [
    "block @priya.sharma on instagram",
    "report @priya.sharma on instagram",
    "mute @priya.sharma on instagram",
    "unpin Priya cha message",
    "star Priya cha message",
    "archive Priya chi chat",
    "Priya ki chat archive karo",
    "unblock Priya on whatsapp",
    "Priya ka message Rahul ko forward karo: see this",
    "Rahul ne kaha Priya ko hi bhejo",
    "jar Priya ne call kela tar Rahul la hi pathav",
    "agar Priya call kare to Rahul ko hi bhejo",
    "kadachit Priya la hi pathav",
    "shayad Priya ko hi bhejo",
    "Priya la hi pathvu ka?",
    "Priya ko hi bheju kya?",
])
def test_management_inert_round11(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text
    assert not [s for s in plan.steps
                if s.capability is Cap.NAVIGATE_URL], text


@pytest.mark.parametrize("text,dest", [
    ("Priya ka message Rahul ko forward karo", "Rahul"),
    ("प्रिया चा संदेश राहुल ला फॉरवर्ड कर", "राहुल"),
    ("Priya cha message Rahul la forward kar", "Rahul"),
])
def test_forward_gated_round11(text, dest):
    # Forward binds the named source/destination but the
    # source content is unidentified: gated, incomplete,
    # never an immediate body send.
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


def test_parser_management_consequential_round11():
    for text in ("block @priya.sharma on instagram",
                 "mute @priya.sharma on instagram",
                 "unpin Priya cha message"):
        assert parse(text).consequential is True, text


# ---- compound tails: call / phone / remind / pay -------------
@pytest.mark.parametrize("text", [
    "message Priya saying hi ani Rahul la call kar",
    "message Priya saying hi aur Rahul ko call karo",
    "message Priya saying hi ani Rahul la phone kar",
    "message Priya saying hi aur Rahul ko phone karo",
    "message Priya saying hi, also call Rahul",
    "message Priya saying hi ani Rahul la 500 pathav",
    "message Priya saying hi, also remind me tomorrow",
    "message Priya saying hi ani udya remind kar",
    "message Priya saying hi aur kal remind karo",
])
def test_compound_round11_refuses(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text", [
    "message Priya on whatsapp saying hi ani Rahul la call kar",
    "message Priya on whatsapp saying hi, also call Rahul",
    "message Priya on whatsapp saying hi ani udya remind kar",
])
def test_fast_dm_compound_round11_refuses(text):
    assert parse_dm_command(text) is None, text


# ---- reply identity -----------------------------------------
@pytest.mark.parametrize("text,who,body", [
    ("reply to @priya.sharma on instagram saying thanks",
     "@priya.sharma", "thanks"),
    ("Priya chya last message la reply kar: thanks",
     "Priya", "thanks"),
    ("Priya ke last message ko reply karo: thanks",
     "Priya", "thanks"),
    ("Priya chya shevatchya message la reply kar: thanks",
     "Priya", "thanks"),
    ("Priya ke aakhri message ko reply karo: thanks",
     "Priya", "thanks"),
])
def test_reply_exact_round11(text, who, body):
    got = sends(plan_for(text))
    assert len(got) == 1, text
    assert got[0].parameters.get("recipient") == who, text
    assert got[0].parameters.get("body") == body, text


@pytest.mark.parametrize("text", [
    "reply to @priya.sharma saying thanks",
    "reply to Rahul cha message saying thanks",
    "reply to everyone saying thanks",
])
def test_reply_veto_round11(text):
    plan = plan_for(text)
    assert sends(plan) == [], text
    assert plan.incomplete is True, text


# ---- executor evidence veto ---------------------------------
@pytest.mark.parametrize("verify", [
    "Priya Sharma: hi there exact - seen",
    "read by Priya Sharma: hi there exact",
    "message to Priya Sharma delivered: hi there exact",
    "hi there exact - sent to Priya Sharma",
    "to Priya Sharma: hi there exact (sent)",
    "sent: Priya Sharma hi there exact",
    "✓ Priya Sharma hi there exact",
    "double tick Priya Sharma: hi there exact",
    "delivered to Priya Sharma: hi there exact (edited)",
    "forwarded to Priya Sharma: hi there exact",
])
def test_evidence_veto_round11(verify):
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
def test_evidence_exact_round11(verify):
    text = "message Priya Sharma saying hi there exact"
    delivery = FakeDelivery(verify=verify)
    executor, _ = make(delivery)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, (verify, result.step_log)
    assert delivery.sent[0].recipient == "Priya Sharma"
    assert delivery.sent[0].body == "hi there exact"
