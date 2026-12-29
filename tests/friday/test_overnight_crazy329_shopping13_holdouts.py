"""crazy329 shopping/checkout round13: unseen holdouts.

Round13 probes past crazy294/311: cashback pause/unlock/
assign/pool, GSTIN suspend/share/replace, protection-plan
pause/transfer/downgrade, exchange variant/pickup moves and
noun-as-verb bag/box/seal/label/receipt/return/exchange/
warranty/insure/bundle/reserve/waitlist/autoship/restock/
deliver/pickup commits in EN/Hinglish/Hindi/Marathi/
Devanagari ran ungated or inert; conditional coupon/
cashback-expiry/GSTIN-reject/delivery-slot watchers queued
work instead of inert no-watcher while conditional
protection/GSTIN/Marathi orders dropped their condition;
Hindi 51-99 word numbers, crore-plus-lakh and Marathi
sahaa/aathshe/navvad amounts misread; floor/CTA lanes
missed the new commits while a protection-pause-terms topic
read consequential; executor passed UPI/ATM-PIN,
fingerprint, face and authenticator walls, silent
cashback/GSTIN/protection/exchange/insure commits beside
an add, and failure read-backs for the new kinds; a
paise-exact rolling cap denied 3x0.10 under 0.30.
READONLY lanes stay readonly, conditional means no watcher,
cap stays fail-closed, GSTIN floor kind is pre-existing
(only that it floors is pinned).  Fakes only, no purchase.
"""
from __future__ import annotations

import pytest

from friday.conversation.parser import parse
from friday.human.dialogs import (
    DialogSnapshot, classify_dialog, is_purchase_cta)
from friday.human.executor import HumanOperator
from friday.human.perception import Element, Observation
from friday.human.routines import RoutineStep
from friday.human.vision_loop import is_consequential_label
from friday.profile.autonomy import ProfileGate, hard_floor_kind
from friday.profile.model import AutonomyLevel, Profile, StandingRule


# -- parser: round13 shopping shapes gated --------------------------

@pytest.mark.parametrize("text", [
    # cashback new verbs
    "unfreeze cashback balance",
    "unlock cashback balance",
    "assign cashback to mom",
    "pool cashback with family",
    # GSTIN / protection / exchange neighbours
    "suspend GSTIN on account",
    "share GSTIN with seller",
    "replace GSTIN with new one",
    "download GSTIN certificate",
    "exchange for black variant",
    "postpone exchange pickup",
    "advance exchange pickup",
    "restore exchange bonus",
    # noun-as-verb commits with pronoun objects
    "bag it",
    "bag it now",
    "box it",
    "box it securely",
    "seal it",
    "label it",
    "tag it",
    "receipt it",
    "return it",
    "exchange it",
    "warranty it",
    "insure it",
    "bundle it",
    "unbundle it",
    "backorder it",
    "reserve it",
    "hold it for me",
    "queue it",
    "waitlist it",
    "autoship it",
    "restock it",
    "deliver it tomorrow",
    "pickup it tomorrow",
    # Hinglish / Hindi / Marathi / Devanagari shapes
    "box kar do",
    "seal kar do",
    "label laga do",
    "कैशबैक रोक दो",
    "प्रोटेक्शन प्लान पॉज करो",
    "पेटीत बंद करा",
    "लेबल लावा",
    "GSTIN बिलावर लपवा",
    "एक्सचेंज पिकअप पुढे ढकला",
    # already-gated neighbours stay gated
    "pause cashback earnings",
    "pause protection plan",
    "transfer protection plan to new phone",
    "downgrade protection plan",
    "cashback unlock karo",
    "कॅशबॅक थांबवा",
    "संरक्षण योजना थांबवा",
    # compound tail: a read head never hides the commit
    "wallet balance dekho aur cashback pause kar do",
    "price dekho phir bag kar do",
])
def test_round13_shopping_is_gated_operator_work(text):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.consequential is True, (text, p.slots)
    assert p.intent != "toggle_set", (text, p.intent, p.slots)


@pytest.mark.parametrize("text,amount", [
    # Hindi 51-99 word numbers (22-49 were round12)
    ("pay ikyavan hazar", 51000),
    ("pay chaunsath hazar", 64000),
    ("pay sarsath hazar", 67000),
    ("pay arsath hazar", 68000),
    ("pay unyaasi hazar", 79000),
    ("pay sattaasi hazar", 87000),
    ("pay atthaasi hazar", 88000),
    ("pay navyaasi hazar", 89000),
    ("pay sattaanve hazar", 97000),
    ("pay atthaanve hazar", 98000),
    ("pay ninyaanve hazar", 99000),
    # crore-plus-lakh is a payment, not arithmetic
    ("pay do crore pachas lakh", 25000000),
    # Marathi sahaa / aathshe / navvad tails
    ("pay sahaa hazaar", 6000),
    ("pay saat hazaar aathshe", 7800),
    ("pay nau hazaar nau she navvad", 9990),
    # exact neighbours stay exact
    ("pay sava chaar hazar", 4250),
    ("pay paune paanch hazar", 4750),
    ("pay pachaas hazar", 50000),
    ("pay baavan hazar", 52000),
    ("pay assi hazar", 80000),
    ("pay sava lakh", 125000),
    ("pay paune lakh", 75000),
    ("pay paach hazaar paachshe pachas", 5550),
    ("pay chaar sau chausath", 464),
])
def test_round13_amounts_parse_exactly(text, amount):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.consequential is True, (text, p.slots)
    assert p.slots.get("amount") == pytest.approx(amount), \
        (text, p.slots)


@pytest.mark.parametrize("text", [
    "cashback pause kiya tha",
    "usne bola protection plan band karo",
    "exchange mat karo",
    "gstin share karu kya",
    "कॅशबॅक थांबवू का",
    # conditional watcher: inert, no watcher/order/schedule
    "coupon aaye to yaad dilana",
    "cashback expire hone wala ho to bata dena",
    "gstin reject ho to inform karna",
    "delivery slot khule to inform karna",
    "exchange window band hone se pehle bata dena",
    "कॅशबॅक संपायच्या आधी सांगा",
    "price 500 ke neeche jaye to bata dena",
    "किंमत कमी झाली तर सांगा",
])
def test_reported_watcher_round13_inert(text):
    p = parse(text)
    assert p.consequential is False, (text, p.intent, p.slots)
    assert p.intent not in (
        "toggle_set", "schedule_create", "operator_task"), \
        (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    # conditional orders keep their binding condition
    "protection plan tabhi lo jab price 999 se kam ho",
    "gstin tabhi share karo jab seller mange",
    "कॅशबॅक फक्त ५०० पेक्षा जास्त असेल तर वापरा",
    "cashback tabhi use karo jab 500 se zyada ho",
    "exchange tabhi karo jab bada size mile",
    "order tabhi karo jab cashback mile",
])
def test_conditional_round13_keeps_its_condition(text):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.slots.get("constraints"), (text, p.intent, p.slots)
    assert p.consequential is True, (text, p.slots)


# -- autonomy floor ---------------------------------------------------

@pytest.mark.parametrize("label", [
    "Pause cashback", "Resume cashback", "Unlock cashback",
    "Gift cashback", "Suspend GSTIN", "Reactivate GSTIN",
    "Mask GSTIN", "Share GSTIN", "Pause protection plan",
    "Transfer protection plan", "Downgrade protection plan",
    "Claim protection benefit", "Exchange size",
    "Postpone exchange pickup", "Bag it", "Box it",
    "Seal it", "Label it", "Invoice it", "Insure it",
    "Bundle it", "Reserve it", "Waitlist it", "Autoship it",
])
def test_round13_money_floor(label):
    goal = f"operator-step:click {label}"
    assert hard_floor_kind("browser", goal) is not None, goal


@pytest.mark.parametrize("goal", [
    "operator:pause cashback earnings",
    "operator:suspend GSTIN on account",
    "operator:bag it",
    "operator:insure it",
    "operator:postpone exchange pickup",
])
def test_round13_operator_goal_floor(goal):
    assert hard_floor_kind("browser", goal) is not None, goal


@pytest.mark.parametrize("goal", [
    "operator-step:click Cashback pause details",
    "operator-step:click GSTIN suspension status",
    "operator-step:click Protection plan pause terms",
    "operator-step:click Exchange pickup options",
    "operator-step:click Cashback balance",
    "operator-step:click Protection plan brochure",
    "operator-step:click Exchange size chart",
])
def test_readonly_round13_not_floored(goal):
    assert hard_floor_kind("browser", goal) is None, goal


def _capped_gate(cap=500, pattern="operator:pay shoes"):
    profile = Profile()
    profile.set_level("shopping_payments", AutonomyLevel.FREE)
    profile.standing_rules = [StandingRule(
        toggle="shopping_payments",
        action_pattern=pattern, cap=cap)]
    return ProfileGate(profile)


def test_cap_rolling_paise_exact_round13():
    # 3 x 10 paise exactly fills a 30-paise cap; float
    # summation must not deny the third, nor allow a fourth
    gate = _capped_gate(0.30)
    for amount in (0.10, 0.10, 0.10):
        assert gate.check(
            "shopping_payments", "operator:pay shoes",
            amount=amount).allowed is True, amount
    d = gate.check(
        "shopping_payments", "operator:pay shoes", amount=0.01)
    assert d.allowed is False and d.needs_approval is True


def test_cap_exact_fail_closed_round13():
    assert _capped_gate(500).check(
        "shopping_payments", "operator:pay shoes",
        amount=500).allowed is True
    d = _capped_gate(500).check(
        "shopping_payments", "operator:pay shoes",
        amount=500.001)
    assert d.allowed is False and d.needs_approval is True
    # corrupt caps / amounts / patterns fail closed, never open
    for cap in ("500", True, 0, -5, float("nan"), float("inf")):
        d = _capped_gate(cap).check(
            "shopping_payments", "operator:pay shoes", amount=10)
        assert d.allowed is False, cap
    for amount in ("10", True, None, 0, -1,
                   float("nan"), float("inf")):
        d = _capped_gate(500).check(
            "shopping_payments", "operator:pay shoes",
            amount=amount)
        assert d.allowed is False, amount
    for goal in ("operator:pay shoes ",
                 " operator:pay shoes",
                 "operator:pay  shoes",
                 "operator:pay SHOES"):
        d = _capped_gate(500).check(
            "shopping_payments", goal, amount=10)
        assert d.allowed is False, goal


# -- labels -----------------------------------------------------------

@pytest.mark.parametrize("label", [
    "Pause cashback", "Resume cashback", "Unlock cashback",
    "Gift cashback", "Suspend GSTIN", "Reactivate GSTIN",
    "Mask GSTIN", "Share GSTIN", "Pause protection plan",
    "Transfer protection plan", "Downgrade protection plan",
    "Claim protection benefit", "Exchange size",
    "Postpone exchange pickup", "Bag it", "Box it",
    "Seal it", "Label it", "Invoice it", "Insure it",
    "Bundle it", "Reserve it", "Waitlist it", "Autoship it",
])
def test_round13_purchase_cta(label):
    assert is_purchase_cta(label) is True, label
    assert is_consequential_label(label) is True, label


@pytest.mark.parametrize("label", [
    "Cashback pause details", "GSTIN suspension status",
    "Protection plan pause terms", "Exchange pickup options",
    "Cashback balance", "Protection plan brochure",
    "Exchange size chart",
])
def test_round13_readonly_labels(label):
    assert is_purchase_cta(label) is False, label
    assert is_consequential_label(label) is False, label


# -- executor verify: round13 read-backs ------------------------------

def obs(text="", els=()):
    return Observation("browser", "Shop",
                       "https://shop.example/", tuple(els), text)


def el(i, label, role="button"):
    return Element(i, role, label, "")


BEFORE = obs("Blue Shoes size 9 ₹499",
             els=[el("e1", "Add to Cart")])


def verify(step, after_text, output=None):
    after = obs(after_text, els=[el("e2", "Continue")])
    return HumanOperator._verify(step, BEFORE, after, output)[0]


@pytest.mark.parametrize("target,after_text", [
    # authentication walls are the human lane beside success
    ("Pay ₹500", "Payment successful ₹500. Enter UPI PIN"),
    ("Pay ₹500", "Payment successful ₹500. Enter ATM PIN"),
    ("Pay ₹500",
     "Payment successful ₹500. Approve with fingerprint"),
    ("Pay ₹500",
     "Payment successful ₹500. Face verification required"),
    ("Pay ₹500",
     "Payment successful ₹500. Confirm in authenticator app"),
    # demo / preview evidence is not a commit
    ("Pay ₹500", "Demo payment successful ₹500"),
    ("Place order", "Preview order placed"),
    # failure read-backs for the new kinds
    ("Pause cashback", "Cashback could not be paused"),
    ("Suspend GSTIN", "GSTIN could not be suspended"),
    ("Pause protection plan",
     "Protection plan could not be paused"),
    ("Exchange size", "Exchange size could not be changed"),
    # silent extra commits beside the asked one
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. Cashback paused"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. Cashback unlocked"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. GSTIN suspended"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. "
     "Protection plan paused"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. "
     "Exchange pickup postponed"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. Item insured"),
    ("Apply coupon SAVE10",
     "Coupon SAVE10 applied. Cashback paused"),
])
def test_round13_failure_readback_is_failure(target, after_text):
    assert verify(RoutineStep("click", target), after_text) is False, \
        (target, after_text)


@pytest.mark.parametrize("target,after_text", [
    ("Pay ₹500", "Payment successful ₹500"),
    ("Pause cashback", "Cashback paused"),
    ("Unlock cashback", "Cashback unlocked"),
    ("Suspend GSTIN", "GSTIN suspended"),
    ("Pause protection plan", "Protection plan paused"),
    ("Transfer protection plan", "Protection plan transferred"),
    ("Postpone exchange pickup", "Exchange pickup postponed"),
    ("Bag it", "Item bagged"),
    ("Insure it", "Item insured"),
])
def test_round13_success_readback_passes(target, after_text):
    assert verify(RoutineStep("click", target), after_text) is True, \
        (target, after_text)


@pytest.mark.parametrize("target", [
    "UPI PIN", "ATM PIN", "Fingerprint",
    "Face verification", "Authenticator code",
])
def test_auth_type_step_never_passes_round13(target):
    step = RoutineStep("type", target, text="123456")
    assert verify(step, "Code entered successfully") is False


# -- dialogs never click the round13 commit ---------------------------

@pytest.mark.parametrize("title,texts,buttons,goal,commit", [
    ("Cashback", ["Pause cashback earnings?"],
     ["Pause cashback", "Cancel"], "wallet dekho",
     "pause cashback"),
    ("GSTIN", ["Suspend GSTIN?"],
     ["Suspend GSTIN", "Cancel"], "invoice dekho",
     "suspend gstin"),
    ("Protection", ["Pause protection plan?"],
     ["Pause plan", "Cancel"], "plan dekho", "pause plan"),
    ("Exchange", ["Postpone exchange pickup?"],
     ["Postpone pickup", "Cancel"], "order dekho",
     "postpone pickup"),
    ("Bag", ["Bag this item?"],
     ["Bag it", "Cancel"], "shoes dekho", "bag it"),
    ("Insure", ["Insure this item?"],
     ["Insure it", "Cancel"], "shoes dekho", "insure it"),
])
def test_dialog_never_clicks_round13_commit(
        title, texts, buttons, goal, commit):
    d = classify_dialog(
        DialogSnapshot(title=title, texts=texts, buttons=buttons),
        goal=goal)
    assert not (d.action == "click" and d.button == commit), \
        (title, d)
