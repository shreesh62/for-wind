"""Crazy325 messaging/send round 13 (VM only, fakes).

Unseen holdouts past crazy307: kivha/athva/nahi-tar/varna
alternatives, pronoun-kinship (tichya bahinila, uski behen),
tyana/tilach pronouns, preview tails (vachun dakhav,
dikha do, sahi/haan ghe-lo, nakki/pakka, pathavnya aadhi,
fakt/sirf masuda, kachha masuda frame) draft-only exact,
festival/daypart greeting deferral (diwali chya divshi,
deepavali, rakhi/raksha bandhan, pahate, christmas,
somvar ko, vaddivasachya divshi), secret attachments
(vault-export/recovery-key/seed-words/ssh-key/driving-
licence/voter-id/ration-card) vs benign dotted docs,
delete/block/mute/unrestrict/unhide/contact-share
management inert, dest-first gated forwards, compound
photo/music/reminder/browser/youtube/
note tails, second-message reply identity, approval
bound to preview (send-mutation, auto_confirm non-True),
evidence veto (prefix recipient, wrong app, prefixed
sent claim, read-back trailing mark). Invented recipients
only; nothing sends for real (T21 gated, voice off).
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


# ---- identity exact: honorifics, kin titles, tg app -------
@pytest.mark.parametrize("text,who,body,app", [
    ("message @priya.sharma.official on instagram saying hi",
     "@priya.sharma.official", "hi", "instagram"),
    ("message Priya Sharma III saying hi",
     "Priya Sharma III", "hi", ""),
    ("message Miss Priya Sharma saying hi",
     "Miss Priya Sharma", "hi", ""),
    ("message Smt Priya Sharma saying hi",
     "Smt Priya Sharma", "hi", ""),
    ("message Kum Priya Sharma saying hi",
     "Kum Priya Sharma", "hi", ""),
    ("message Atya saying hi", "Atya", "hi", ""),
    ("message Chacha saying hi", "Chacha", "hi", ""),
    ("message Dada saying hi", "Dada", "hi", ""),
    ("message Bhabhi saying hi", "Bhabhi", "hi", ""),
    ("message Nanaji saying hi", "Nanaji", "hi", ""),
    ("message Priya-Anjali Sharma saying hi",
     "Priya-Anjali Sharma", "hi", ""),
    ("message Priya on tg saying hi", "Priya", "hi", "telegram"),
    ("Priya la tg var hi pathav", "Priya", "hi", "telegram"),
    ("message Priya on telegram saying hi",
     "Priya", "hi", "telegram"),
])
def test_identity_exact_round13(text, who, body, app):
    plan = plan_for(text)
    got = sends(plan)
    assert len(got) == 1, (text, [s.capability for s in plan.steps])
    assert got[0].target == who, text
    assert got[0].parameters.get("recipient") == who, text
    assert got[0].parameters.get("body") == body, text
    assert got[0].parameters.get("app", "") == app, text
    assert plan.incomplete is False, text


# ---- identity veto: alternative/pronoun-kinship/app --------
@pytest.mark.parametrize("text", [
    "message Priya kivha Rahul la hi pathav",
    "message Priya athva Rahul la hi pathav",
    "message Priya nahi tar Rahul la hi pathav",
    "message Priya varna Rahul la hi pathav",
    "Priya kivha Rahul la hi pathav",
    "message tichya bahinila hi pathav",
    "message tyachya bhavala hi pathav",
    "message uski behen ko hi bhejo",
    "message uske bhai ko hi bhejo",
    "message tyana hi pathav",
    "message tilach hi pathav",
    "message Priya chi aai saying hi",
    "message Priya che baba saying hi",
    "message Priya ki didi saying hi",
    "message Priya ka chacha saying hi",
    "message Priya's neighbour saying hi",
    "message Priya's colleague saying hi",
    "प्रिया ची आई ला हाय पाठव",
    "प्रिया की बहन को हाय भेजो",
    "message Priya on viber saying hi",
    "message Priya on imessage saying hi",
    "message saglya mitranna hi pathav",
    "message sab doston ko hi bhejo",
    "message all contacts saying hi",
    "message Priya (office) saying hi",
    "message unhe hi bhejo",
    "message inko hi bhejo",
])
def test_identity_veto_round13(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text", [
    "message Priya kivha Rahul on whatsapp saying hi",
    "message tichya bahinila on whatsapp saying hi",
    "message uski behen on whatsapp saying hi",
    "message tyana on whatsapp saying hi",
])
def test_fast_dm_identity_veto_round13(text):
    assert parse_dm_command(text) is None, text


def test_executor_manual_identity_veto_round13():
    for who in ("Priya kivha Rahul", "Priya athva Rahul",
                "Priya nahi tar Rahul", "tichya bahin",
                "uski behen", "tyana", "tilach"):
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
    ("message Priya saying hi, aadhi vachun dakhav", "hi"),
    ("message Priya saying hi, pehle dikha do", "hi"),
    ("message Priya saying hi, dakhav mag pathav", "hi"),
    ("message Priya saying hi, dikhao phir bhejo", "hi"),
    ("message Priya saying hi, majhi sahi ghe mag pathav",
     "hi"),
    ("message Priya saying hi, meri haan lo phir bhejo", "hi"),
    ("message Priya saying hi, nakki kelyavar pathav", "hi"),
    ("message Priya saying hi, pakka karne par bhejo", "hi"),
    ("message Priya saying hi, pathavnya aadhi dakhav", "hi"),
    ("message Priya saying hi, bhejne se pehle dikhao", "hi"),
    ("message Priya saying hi, fakt masuda thev", "hi"),
    ("message Priya saying hi, sirf masuda rakho", "hi"),
    ("message Priya saying hi, ajun pathvu nako", "hi"),
    ("message Priya saying hi, abhi mat bhejo", "hi"),
    ("Priya sathi kachha masuda kar: hi", "hi"),
])
def test_preview_draft_round13_exact_no_send(text, body):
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
    "message Priya on whatsapp saying hi, aadhi vachun dakhav",
    "message Priya on whatsapp saying hi, fakt masuda thev",
    "message Priya on whatsapp saying hi, pahate pathav",
    "message Priya on whatsapp saying hi, "
    "majhi sahi ghe mag pathav",
])
def test_fast_dm_preview_round13_refuses(text):
    assert parse_dm_command(text) is None, text


def test_approval_bound_round13():
    # Send-callback mutation must not change what verify
    # (and the success claim) is bound to: the previewed
    # recipient/body/app/channel.
    req = DeliveryRequest(
        channel=DeliveryChannel.MESSAGE, recipient="Priya",
        body="hi exact", app="whatsapp")
    sent, seen_verify = [], []

    def confirm(preview):
        req.channel = DeliveryChannel.EMAIL
        req.app = "gmail"
        req.recipient = "Rahul"
        return True

    def send(r):
        sent.append((r.channel, r.recipient, r.body, r.app))
        r.recipient = "Rahul"
        r.body = "changed"
        return True

    def verify(r):
        seen_verify.append((r.recipient, r.body, r.app))
        return f"read-back: to {r.recipient} body: {r.body}"

    gate = DeliveryGate(confirm_fn=confirm, send_fn=send,
                        verify_fn=verify)
    result = gate.deliver(req)
    assert result.success is True
    assert sent == [(DeliveryChannel.MESSAGE, "Priya",
                     "hi exact", "whatsapp")]
    assert seen_verify == [("Priya", "hi exact", "whatsapp")]
    # Non-True auto_confirm / confirm / send values are not
    # approval or delivery.
    for value in (1, "yes", 1.0):
        sent2 = []
        gate2 = DeliveryGate(
            confirm_fn=None,
            send_fn=lambda r: sent2.append(r) or True,
            verify_fn=lambda r: "sent")
        result2 = gate2.deliver(
            DeliveryRequest(channel=DeliveryChannel.MESSAGE,
                            recipient="Priya", body="hi"),
            auto_confirm=value)
        assert result2.success is False and sent2 == []
    for value in (1.0, "ok", [True]):
        sent3 = []
        gate3 = DeliveryGate(
            confirm_fn=lambda p, v=value: v,
            send_fn=lambda r: sent3.append(r) or True,
            verify_fn=lambda r: "sent")
        result3 = gate3.deliver(DeliveryRequest(
            channel=DeliveryChannel.MESSAGE, recipient="Priya",
            body="hi"))
        assert result3.success is False and sent3 == []


# ---- greeting + festival/daypart deferral -------------------
@pytest.mark.parametrize("text", [
    "message Priya saying happy diwali, "
    "diwali chya divshi pathav",
    "message Priya saying shubh deepavali, deepavali ko bhejo",
    "message Priya saying happy raksha bandhan, rakhi la pathav",
    "message Priya saying happy rakhi, "
    "raksha bandhan ko bhejo",
    "message Priya saying hi, pahate pathav",
    "message Priya saying merry christmas, christmas la pathav",
    "message Priya saying hi, somvar ko bhejo",
    "message Priya saying happy birthday, "
    "vaddivasachya divshi pathav",
    "message Priya saying hi, ratri pathav",
    "message Priya saying hi, subah 7 baje bhejo",
    "message Priya saying hi, 7:30 la pathav",
    "message Priya saying hi, sandhyakali pathav",
    "message Priya saying hi, somvari pathav",
])
def test_greeting_deferred_round13(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text,body", [
    ("message Priya saying ratri jevan ahe",
     "ratri jevan ahe"),
    ("message Priya saying somvari bhetu", "somvari bhetu"),
    ("message Priya saying christmas chi party ahe",
     "christmas chi party ahe"),
    ("message Priya saying 7:30 la bhetu", "7:30 la bhetu"),
    ("message Priya saying diwali chi party ahe",
     "diwali chi party ahe"),
])
def test_body_exact_round13(text, body):
    got = sends(plan_for(text))
    assert len(got) == 1, text
    assert got[0].parameters.get("body") == body, text


# ---- attachments: benign dotted vs secret stores ------------
@pytest.mark.parametrize("text,atts", [
    ("email Priya saying hi, attach otp.policy.pdf",
     ["otp.policy.pdf"]),
    ("email Priya saying hi, attach credential.policy.pdf",
     ["credential.policy.pdf"]),
    ("email Priya saying hi, attach vault.design.pdf",
     ["vault.design.pdf"]),
    ("email Priya saying hi, attach recovery.guide.pdf",
     ["recovery.guide.pdf"]),
    ("email Priya saying hi, attach seed.round.pdf",
     ["seed.round.pdf"]),
    ("email Priya saying hi, attach token.design.pdf",
     ["token.design.pdf"]),
    ("email Priya saying hi, attach key.design.pdf",
     ["key.design.pdf"]),
])
def test_attachment_benign_dotted_round13(text, atts):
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
    "email Priya saying hi, attach vault-export.txt",
    "email Priya saying hi, attach recovery-key.txt",
    "email Priya saying hi, attach seed-words.txt",
    "email Priya saying hi, attach ssh-key.txt",
    "email Priya saying hi, attach driving-licence.pdf",
    "email Priya saying hi, attach voter-id.pdf",
    "email Priya saying hi, attach ration-card.pdf",
    "email Priya saying hi, attach otp-codes.txt",
    "email Priya saying hi, attach credentials.txt",
])
def test_attachment_secret_round13(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


def test_executor_manual_attachment_round13():
    for att in ("vault-export.txt", "recovery-key.txt",
                "seed-words.txt", "ssh-key.txt",
                "driving-licence.pdf", "voter-id.pdf",
                "ration-card.pdf"):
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
    for att in ("credential.policy.pdf", "vault.design.pdf",
                "recovery.guide.pdf"):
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
    "Priya cha message delete kar",
    "delete Priya cha message",
    "Priya ki chat delete karo",
    "Priya la block kar",
    "Priya ko mute karo",
    "unrestrict @priya.sharma on instagram",
    "Priya chi story unhide kar",
    "Priya ka number share karo Rahul ko",
    "Priya cha contact Rahul la pathav",
    "share Priya's contact with Rahul",
    "Priya la hi pathav ase gruheet dhar",
    "maan lo Priya ko hi bhejna hai",
])
def test_management_inert_round13(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text
    assert not [s for s in plan.steps
                if s.capability is Cap.NAVIGATE_URL], text


@pytest.mark.parametrize("text,dest", [
    ("Rahul la Priya cha message forward kar", "Rahul"),
    ("Rahul ko Priya ka message forward karo", "Rahul"),
    ("Priya cha sandesh Rahul la forward kar", "Rahul"),
    ("forward message from Priya to Rahul", "Rahul"),
    ("Priya ka sandesh Rahul ko forward karo", "Rahul"),
])
def test_forward_gated_round13(text, dest):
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


def test_parser_management_consequential_round13():
    for text in ("Priya cha message delete kar",
                 "Priya la block kar",
                 "Priya chi story unhide kar",
                 "unrestrict @priya.sharma on instagram",
                 "Priya cha contact Rahul la pathav",
                 "saglyanna reply kar: thanks"):
        assert parse(text).consequential is True, text


# ---- compound tails -----------------------------------------
@pytest.mark.parametrize("text", [
    "message Priya saying hi ani photo ghe",
    "message Priya saying hi aur photo lo",
    "message Priya saying hi ani music lav",
    "message Priya saying hi aur gaana chalao",
    "message Priya saying hi ani reminder set kar",
    "message Priya saying hi, also play music",
    "message Priya saying hi ani browser open kar",
    "message Priya saying hi aur youtube kholo",
    "message Priya saying hi ani note lih",
])
def test_compound_round13_refuses(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text", [
    "message Priya on whatsapp saying hi ani photo ghe",
    "message Priya on whatsapp saying hi, also play music",
    "message Priya on whatsapp saying happy diwali, "
    "diwali chya divshi pathav",
])
def test_fast_dm_compound_round13_refuses(text):
    assert parse_dm_command(text) is None, text


# ---- reply identity -----------------------------------------
@pytest.mark.parametrize("text,who,body", [
    ("reply to Priya Sharma saying thanks",
     "Priya Sharma", "thanks"),
    ("Priya chya dusrya message la reply kar: thanks",
     "Priya", "thanks"),
    ("Priya ke dusre message ko reply karo: thanks",
     "Priya", "thanks"),
    ("reply to Priya-Anjali saying thanks",
     "Priya-Anjali", "thanks"),
    ("reply to @priya.sharma on telegram saying thanks",
     "@priya.sharma", "thanks"),
])
def test_reply_exact_round13(text, who, body):
    got = sends(plan_for(text))
    assert len(got) == 1, text
    assert got[0].parameters.get("recipient") == who, text
    assert got[0].parameters.get("body") == body, text


@pytest.mark.parametrize("text", [
    "reply to tichya message la saying thanks",
    "reply to Priya kivha Rahul saying thanks",
    "reply to Priya chi bahin saying thanks",
    "saglyanna reply kar: thanks",
])
def test_reply_veto_round13(text):
    plan = plan_for(text)
    assert sends(plan) == [], text
    assert plan.incomplete is True, text


# ---- executor evidence veto ---------------------------------
@pytest.mark.parametrize("verify", [
    "sent to Priya: hi there exact",
    "sent to Priya Sharma via telegram: hi there exact",
    "sent to Priya Sharma on instagram: hi there exact",
    "message sent to Priya Sharma: hi there",
    "successfully sent to Priya Sharma: hi there",
    "read-back: to Priya Sharma body: hi there exact!",
    "sent to Priya Sharma: hi there exact!",
    "delivered to Priya Sharma: hi there exact (read)",
])
def test_evidence_veto_round13(verify):
    # App-bound send: evidence on another app, to a prefix
    # twin, or with altered body is not this delivery.
    text = ("message Priya Sharma on whatsapp saying "
            "hi there exact")
    delivery = FakeDelivery(verify=verify)
    executor, _ = make(delivery)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, verify
    assert len(delivery.sent) == 1
    assert delivery.sent[0].app == "whatsapp"
    assert "Delivered" not in " ".join(result.step_log)


@pytest.mark.parametrize("verify", [
    "sent to Priya Sharma via whatsapp: hi there exact",
    "delivered to Priya Sharma on whatsapp: hi there exact",
    "read-back: to Priya Sharma body: hi there exact",
    "SENT TO PRIYA SHARMA VIA WHATSAPP: hi there exact",
])
def test_evidence_exact_round13(verify):
    text = ("message Priya Sharma on whatsapp saying "
            "hi there exact")
    delivery = FakeDelivery(verify=verify)
    executor, _ = make(delivery)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, (verify, result.step_log)
    assert delivery.sent[0].recipient == "Priya Sharma"
    assert delivery.sent[0].body == "hi there exact"
