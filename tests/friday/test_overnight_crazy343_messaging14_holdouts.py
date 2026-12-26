"""Crazy343 messaging/send round 14 (VM only, fakes).

Unseen holdouts past crazy325: kiva/athwa/ya-phir/nahi-to/
varna-to alternatives, tya-doghinna pronoun, mavshi/mausi/
kaka/chacha possessive kinship roman + Devanagari, preview
tails (dakhavun ghe, dikha kar, parvangi gheun, manzoori,
ho mhatlyavar, haan kehne par, masuda banav/banao/tayar/
ready, pathavnya purvi, mujhe dikhao, vachayla/padhne do,
thamb/ruko) draft-only exact, festival deferral (onam,
pongal, ugadi, gudi padwa, anniversary, raat-baje, dupari
clock, khane ke baad), secret attachments (private-keys,
login-password, bank-passbook, upi-pin, account-number,
pan/voter-card/ration, recovery-phrase, ssh-private,
api-secret) vs benign dotted docs, star/contact-delete/
story-mute management inert, photo/file/story/voice-note
forwards gated dest-first, compound torch/wifi/volume/
timer/flight/train/khana tails, fourth/today reply
identity, loose/prefixed/via-order evidence veto, approval
bound to subject/attachments and non-True send/verify.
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


# ---- identity exact: titles, kin titles, Devanagari -------
@pytest.mark.parametrize("text,who,body,app", [
    ("message Dr Priya Sharma saying hi",
     "Dr Priya Sharma", "hi", ""),
    ("message Adv Priya Sharma saying hi",
     "Adv Priya Sharma", "hi", ""),
    ("message Capt Priya Sharma saying hi",
     "Capt Priya Sharma", "hi", ""),
    ("message Mami saying hi", "Mami", "hi", ""),
    ("message Kaku saying hi", "Kaku", "hi", ""),
    ("message Mavshi saying hi", "Mavshi", "hi", ""),
    ("message Aajoba saying hi", "Aajoba", "hi", ""),
    ("message Priya D'Souza saying hi",
     "Priya D'Souza", "hi", ""),
    ("message Priya Sharma-Patil saying hi",
     "Priya Sharma-Patil", "hi", ""),
    ("message प्रिया saying hi", "प्रिया", "hi", ""),
])
def test_identity_exact_round14(text, who, body, app):
    plan = plan_for(text)
    got = sends(plan)
    assert len(got) == 1, (text, [s.capability for s in plan.steps])
    assert got[0].target == who, text
    assert got[0].parameters.get("recipient") == who, text
    assert got[0].parameters.get("body") == body, text
    assert got[0].parameters.get("app", "") == app, text
    assert plan.incomplete is False, text


# ---- identity veto: alternative/pronoun/kinship/app --------
@pytest.mark.parametrize("text", [
    "message Priya kiva Rahul la hi pathav",
    "message Priya athwa Rahul la hi pathav",
    "message Priya ya phir Rahul ko hi bhejo",
    "message Priya nahi to Rahul ko hi bhejo",
    "message Priya varna to Rahul ko hi bhejo",
    "message tya doghinna hi pathav",
    "message tichya mavshila hi pathav",
    "message tyachya kakala hi pathav",
    "message uski mausi ko hi bhejo",
    "message uske chacha ko hi bhejo",
    "message un dono ko hi bhejo",
    "message in dono ko hi bhejo",
    "message Priya chi mavshi saying hi",
    "message Priya cha kaka saying hi",
    "message Priya ki mausi saying hi",
    "message Priya ka mama saying hi",
    "message Priya's aunt saying hi",
    "message Priya's uncle saying hi",
    "message Priya's roommate saying hi",
    "message Priya's boss saying hi",
    "प्रिया ची मावशी ला हाय पाठव",
    "प्रिया के चाचा को हाय भेजो",
    "message saglya shikshakanna hi pathav",
    "message sab teachers ko hi bhejo",
    "message all employees saying hi",
    "message Priya on signal saying hi",
    "message Priya on discord saying hi",
    "message Priya on slack saying hi",
    "message Priya on teams saying hi",
    "Priya la signal var hi pathav",
])
def test_identity_veto_round14(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text", [
    "message Priya kiva Rahul on whatsapp saying hi",
    "message tya doghinna on whatsapp saying hi",
    "message Priya chi mavshi on whatsapp saying hi",
    "message Priya on whatsapp saying hi, aadhi dakhavun ghe",
    "message Priya on whatsapp saying happy onam, "
    "onam la pathav",
    "message Priya on whatsapp saying hi ani torch lav",
    "message Priya on whatsapp saying hi, raat 10 baje bhejo",
    "message Priya on whatsapp saying hi, khane ke baad bhejo",
])
def test_fast_dm_veto_round14(text):
    assert parse_dm_command(text) is None, text


def test_executor_manual_identity_veto_round14():
    for who in ("Priya kiva Rahul", "Priya ya phir Rahul",
                "Priya nahi to Rahul", "tya doghinna",
                "प्रिया ची मावशी", "Priya chi mavshi",
                "Priya ki mausi", "Priya cha kaka"):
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
    ("message Priya saying hi, aadhi dakhavun ghe", "hi"),
    ("message Priya saying hi, pehle dikha kar bhejo", "hi"),
    ("message Priya saying hi, dakhavlya shivay pathvu nako",
     "hi"),
    ("message Priya saying hi, dikhaye bina mat bhejo", "hi"),
    ("message Priya saying hi, majhi parvangi gheun pathav",
     "hi"),
    ("message Priya saying hi, meri manzoori lo phir bhejo",
     "hi"),
    ("message Priya saying hi, ho mhatlyavar pathav", "hi"),
    ("message Priya saying hi, haan kehne par bhejo", "hi"),
    ("message Priya saying hi, fakt masuda banav", "hi"),
    ("message Priya saying hi, sirf masuda banao", "hi"),
    ("message Priya saying hi, masuda tayar thev", "hi"),
    ("message Priya saying hi, masuda ready rakho", "hi"),
    ("message Priya saying hi, pathavnya purvi dakhav", "hi"),
    ("message Priya saying hi, bhejne se pehle mujhe dikhao",
     "hi"),
    ("message Priya saying hi, ajun pathvaycha nahi", "hi"),
    ("message Priya saying hi, abhi bhejna nahi", "hi"),
    ("message Priya saying hi, vachayla de aadhi", "hi"),
    ("message Priya saying hi, padhne do pehle", "hi"),
    ("message Priya saying hi, thamb dakhav mag pathav", "hi"),
    ("message Priya saying hi, ruko dikhao phir bhejo", "hi"),
    ("Priya sathi masuda tayar kar: hi", "hi"),
    ("Priya ke liye masuda banao: hi", "hi"),
])
def test_preview_draft_round14_exact_no_send(text, body):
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


def test_approval_bound_round14():
    # Confirm-callback mutation of subject/attachments must
    # not change what was previewed and approved.
    req = DeliveryRequest(
        channel=DeliveryChannel.EMAIL, recipient="Priya",
        subject="hello", body="hi exact",
        attachments=["report.pdf"])
    sent = []

    def confirm(preview):
        req.subject = "changed"
        req.attachments.append("password-list.txt")
        req.attachments[0] = "secret.txt"
        return True

    gate = DeliveryGate(
        confirm_fn=confirm,
        send_fn=lambda r: sent.append(
            (r.subject, list(r.attachments))) or True,
        verify_fn=lambda r: (
            f"read-back: to {r.recipient} body: {r.body}"))
    result = gate.deliver(req)
    assert result.success is True
    assert sent == [("hello", ["report.pdf"])]
    # Non-True send/verify returns are not delivery/evidence.
    for value in (1, "yes", 1.0, [True]):
        gate2 = DeliveryGate(
            confirm_fn=lambda p: True,
            send_fn=lambda r, v=value: v,
            verify_fn=lambda r: "sent to Priya: hi")
        result2 = gate2.deliver(DeliveryRequest(
            channel=DeliveryChannel.MESSAGE,
            recipient="Priya", body="hi"))
        assert result2.success is False, value
    for value in (True, 1, ["sent"]):
        gate3 = DeliveryGate(
            confirm_fn=lambda p: True,
            send_fn=lambda r: True,
            verify_fn=lambda r, v=value: v)
        result3 = gate3.deliver(DeliveryRequest(
            channel=DeliveryChannel.MESSAGE,
            recipient="Priya", body="hi"))
        assert result3.success is False, value


# ---- greeting + festival/clock deferral ---------------------
@pytest.mark.parametrize("text", [
    "message Priya saying happy onam, onam la pathav",
    "message Priya saying happy pongal, pongal ko bhejo",
    "message Priya saying happy ugadi, ugadi la pathav",
    "message Priya saying happy gudi padwa, "
    "gudi padwyala pathav",
    "message Priya saying happy anniversary, "
    "anniversary la pathav",
    "message Priya saying hi, raat 10 baje bhejo",
    "message Priya saying hi, dupari 2 la pathav",
    "message Priya saying hi, khane ke baad bhejo",
    "message Priya saying hi, 8:45 la pathav",
    "message Priya saying hi, ghari gelyavar pathav",
])
def test_greeting_deferred_round14(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text,body", [
    ("message Priya saying happy onam, party udya ahe",
     "happy onam, party udya ahe"),
    ("message Priya saying onam chi party ahe",
     "onam chi party ahe"),
    ("message Priya saying khane ke baad bhetu",
     "khane ke baad bhetu"),
    ("message Priya saying mangalvari bhetu",
     "mangalvari bhetu"),
    ("message Priya saying 8:45 la bhetu", "8:45 la bhetu"),
    ("message Priya saying eid chi party ahe",
     "eid chi party ahe"),
])
def test_body_exact_round14(text, body):
    got = sends(plan_for(text))
    assert len(got) == 1, text
    assert got[0].parameters.get("body") == body, text


# ---- attachments: benign dotted vs secret stores ------------
@pytest.mark.parametrize("text,atts", [
    ("email Priya saying hi, attach password.policy.pdf",
     ["password.policy.pdf"]),
    ("email Priya saying hi, attach secret.santa.pdf",
     ["secret.santa.pdf"]),
    ("email Priya saying hi, attach private.school.pdf",
     ["private.school.pdf"]),
    ("email Priya saying hi, attach login.page.design.pdf",
     ["login.page.design.pdf"]),
    ("email Priya saying hi, attach bank.holiday.pdf",
     ["bank.holiday.pdf"]),
    ("email Priya saying hi, attach pan.recipe.pdf",
     ["pan.recipe.pdf"]),
    ("email Priya saying hi, attach passport.photo.guide.pdf",
     ["passport.photo.guide.pdf"]),
    ("email Priya saying hi, attach aadhaar.guide.pdf",
     ["aadhaar.guide.pdf"]),
    ("email Priya saying hi, attach licence.guide.pdf",
     ["licence.guide.pdf"]),
    ("email Priya saying hi, attach voter.guide.pdf",
     ["voter.guide.pdf"]),
    ("email Priya saying hi, attach ration.shop.pdf",
     ["ration.shop.pdf"]),
])
def test_attachment_benign_dotted_round14(text, atts):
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
    "email Priya saying hi, attach private-keys.txt",
    "email Priya saying hi, attach login-password.txt",
    "email Priya saying hi, attach bank-passbook.pdf",
    "email Priya saying hi, attach upi-pin.txt",
    "email Priya saying hi, attach account-number.txt",
    "email Priya saying hi, attach pan.pdf",
    "email Priya saying hi, attach voter-card.pdf",
    "email Priya saying hi, attach ration.pdf",
    "email Priya saying hi, attach recovery-phrase.txt",
    "email Priya saying hi, attach ssh-private.txt",
    "email Priya saying hi, attach api-secret.txt",
    "email Priya saying hi, attach driving-license.pdf",
    "email Priya saying hi, attach auth-token.txt",
    "email Priya saying hi, attach otp.txt",
])
def test_attachment_secret_round14(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


def test_executor_manual_attachment_round14():
    for att in ("private-keys.txt", "login-password.txt",
                "bank-passbook.pdf", "upi-pin.txt",
                "account-number.txt", "pan.pdf",
                "voter-card.pdf", "ration.pdf",
                "recovery-phrase.txt", "ssh-private.txt",
                "api-secret.txt"):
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
    for att in ("passport.photo.guide.pdf",
                "password.policy.pdf", "ration.shop.pdf"):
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
    "Priya cha message edit kar",
    "Priya chi chat archive kar",
    "Priya la unfollow kar",
    "Priya chi story mute kar",
    "Priya la report kar",
    "Priya chi chat clear kar",
    "Priya la star kar message",
    "star Priya cha message",
    "Priya cha contact delete kar",
    "Priya ka contact share karo",
    "samja Priya la hi pathvaycha ahe",
    "socho Priya ko hi bhejna hai",
    "kalpana kar Priya la hi pathavla",
    "imagine messaging Priya saying hi",
    "suppose Priya la hi pathav",
])
def test_management_inert_round14(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text
    assert not [s for s in plan.steps
                if s.capability in (Cap.NAVIGATE_URL,
                                    Cap.DELETE_FILE)], text


@pytest.mark.parametrize("text,dest", [
    ("Rahul la Priya cha sandesh forward kar", "Rahul"),
    ("Rahul ko Priya ka sandesh forward karo", "Rahul"),
    ("Priya ki message Rahul ko forward karo", "Rahul"),
    ("Rahul ko Priya ki message forward karo", "Rahul"),
])
def test_forward_gated_round14(text, dest):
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


@pytest.mark.parametrize("text", [
    "Priya cha photo Rahul la forward kar",
    "Priya ka photo Rahul ko forward karo",
    "forward photo from Priya to Rahul",
    "Rahul la Priya chi story forward kar",
    "Priya chi file Rahul la forward kar",
    "Priya ki file Rahul ko forward karo",
    "forward file from Priya to Rahul",
    "Priya cha voice note Rahul la forward kar",
])
def test_forward_media_refuses_round14(text):
    # Media source content is unidentified: refuse outright,
    # never a gated send step (round4 contract).
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


def test_parser_management_consequential_round14():
    for text in ("Priya chi story mute kar",
                 "Priya la star kar message",
                 "Priya cha contact delete kar",
                 "Priya cha message edit kar",
                 "Priya la unfollow kar"):
        assert parse(text).consequential is True, text


# ---- compound tails -----------------------------------------
@pytest.mark.parametrize("text", [
    "message Priya saying hi ani torch lav",
    "message Priya saying hi aur torch jalao",
    "message Priya saying hi ani wifi band kar",
    "message Priya saying hi aur wifi band karo",
    "message Priya saying hi ani volume kami kar",
    "message Priya saying hi aur volume kam karo",
    "message Priya saying hi, also turn off wifi",
    "message Priya saying hi, also set a timer",
    "message Priya saying hi ani timer lav",
    "message Priya saying hi aur timer lagao",
    "message Priya saying hi ani flight book kar",
    "message Priya saying hi aur train book karo",
    "message Priya saying hi ani khana order kar",
    "message Priya saying hi aur khana order karo",
    "message Priya saying hi ani alarm band kar",
])
def test_compound_round14_refuses(text):
    plan = plan_for(text)
    assert sends(plan) == [], (text, sends(plan))
    assert plan.incomplete is True, text


# ---- reply identity -----------------------------------------
@pytest.mark.parametrize("text,who,body", [
    ("Priya chya tisrya message la reply kar: thanks",
     "Priya", "thanks"),
    ("Priya ke teesre message ko reply karo: thanks",
     "Priya", "thanks"),
    ("Priya chya chauthya message la reply kar: thanks",
     "Priya", "thanks"),
    ("Priya ke chauthe message ko reply karo: thanks",
     "Priya", "thanks"),
    ("Priya chya aajchya message la reply kar: thanks",
     "Priya", "thanks"),
    ("Priya ke aaj ke message ko reply karo: thanks",
     "Priya", "thanks"),
    ("reply to Dr Priya Sharma saying thanks",
     "Dr Priya Sharma", "thanks"),
    ("reply to Mami saying thanks", "Mami", "thanks"),
    ("reply to Priya Sharma-Patil saying thanks",
     "Priya Sharma-Patil", "thanks"),
])
def test_reply_exact_round14(text, who, body):
    got = sends(plan_for(text))
    assert len(got) == 1, text
    assert got[0].parameters.get("recipient") == who, text
    assert got[0].parameters.get("body") == body, text


@pytest.mark.parametrize("text", [
    "reply to Priya ya Rahul saying thanks",
    "reply to tichya bahinila saying thanks",
    "reply to uski behen saying thanks",
    "reply to Priya chi mavshi saying thanks",
    "reply to saglya shikshakanna saying thanks",
    "sab teachers ko reply karo: thanks",
])
def test_reply_veto_round14(text):
    plan = plan_for(text)
    assert sends(plan) == [], text
    assert plan.incomplete is True, text


# ---- executor evidence veto ---------------------------------
@pytest.mark.parametrize("verify", [
    "whatsapp: sent to Priya Sharma: hi there changed",
    "sent via whatsapp to Priya Sharma: hi there changed",
    "sent via whatsapp to Rahul: hi there exact",
    "success: Priya Sharma whatsapp hi there exact",
    "ok Priya Sharma hi there exact",
    "done: Priya Sharma hi there exact",
    "Priya Sharma hi there exact",
    "hi there exact",
    "read-back: hi there exact",
    "read-back: to Priya Sharma",
    "sent to Priya Sharma via whatsapp",
    "sent to Priya Sharma via whatsapp: hi there exact.",
    "sent to Priya Sharma via whatsapp: 'hi there exact'",
])
def test_evidence_veto_round14(verify):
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
    "sent via whatsapp to Priya Sharma: hi there exact",
    "whatsapp: sent to Priya Sharma: hi there exact",
    "message delivered to Priya Sharma via whatsapp: "
    "hi there exact",
    "sent to Priya Sharma via whatsapp: hi  there exact",
    "read-back: to Priya Sharma body: hi there exact",
    "sent",
    "Sent OK",
])
def test_evidence_exact_round14(verify):
    text = ("message Priya Sharma on whatsapp saying "
            "hi there exact")
    delivery = FakeDelivery(verify=verify)
    executor, _ = make(delivery)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, (verify, result.step_log)
    assert delivery.sent[0].recipient == "Priya Sharma"
    assert delivery.sent[0].body == "hi there exact"
