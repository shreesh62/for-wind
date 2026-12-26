"""crazy311 shopping/checkout round12: unseen holdouts.

Round12 probes past crazy277/294: cashback expire/opt-out/
enrol/report-missing, GSTIN validate, noun-as-verb cart/
coupon/discount/ship/wrap/credit-him/price-match commits,
protection-plan cancel/extend in EN/Hinglish/Marathi/
Devanagari, exchange-colour, Marathi cashback/delivery/
quantity shapes ran ungated; a conditional order (agar/
jab/par forms) was inert or dropped its condition while a
price/stock watcher queued a schedule/order instead of
inert no-watcher; fraction-plus-number amounts (sava do,
paune do, sadhe teen), Hindi 22-49 word numbers, decimal
lakh, sau-plus-tens and Marathi hazaar/paachshe tails
misread; the floor and CTA lanes missed MPIN/topup/
biometric/opt-out/enrol/validate/alert-mute/clear-cart
commits while EMI-date and GSTIN-on-invoice topics
floored; executor passed authentication-code/passcode/
banking-app/biometric/MPIN/card-PIN walls, test/dummy/
sample evidence, silent cart-clear/alert/biometric/
GSTIN/EMI-conversion beside an add, and a clear-cart
failure read-back.  Add-to-cart/coupon/address/COD/
quantity keep their frozen floor lane; parser/CTA/
executor lanes gate them.  Fakes only, no real purchase.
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


# -- parser: round12 shopping shapes gated --------------------------

@pytest.mark.parametrize("text", [
    "expire cashback early",
    "opt out of cashback program",
    "enroll in cashback program",
    "report missing cashback",
    "validate GSTIN number",
    "cancel protection plan",
    "extend protection plan",
    "exchange for different colour",
    # noun-as-verb commits with pronoun objects
    "wallet it",
    "cart it",
    "cart it now",
    "coupon it",
    "coupon it SAVE10",
    "discount it",
    "discount it 20 percent",
    "ship it",
    "ship it express",
    "wrap it",
    "wrap it as gift",
    "credit him 500",
    "gift-wrap it",
    "price-match it",
    # Hinglish / Marathi / Devanagari shapes
    "cashback program se bahar niklo",
    "cashback program chhodo",
    "protection plan band karo",
    "protection plan badhao",
    "कॅशबॅक बँकेत पाठवा",
    "कॅशबॅक कार्यक्रम सोडा",
    "संरक्षण योजना बंद करा",
    "डिलिव्हरी रविवारी ठेवा",
    "प्रमाण तीन करा",
    "प्रमाण वाढवा",
    "प्रमाण कमी करा",
    # already-gated neighbours stay gated
    "freeze wallet UPI payments",
    "change wallet MPIN",
    "schedule wallet auto topup",
    "transfer cashback to bank",
    "clear entire cart",
    "cart saaf karo",
    "कार्ट साफ करो",
    # compound tail: a read head never hides the commit
    "wallet balance dekho aur cashback bank me bhejo",
])
def test_round12_shopping_is_gated_operator_work(text):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.consequential is True, (text, p.slots)
    assert p.intent != "toggle_set", (text, p.intent, p.slots)


@pytest.mark.parametrize("text,amount", [
    ("pay sava do hazar", 2250),
    ("pay paune do hazar", 1750),
    ("pay sadhe teen hazar", 3500),
    ("pay sava teen hazar", 3250),
    ("pay paune teen hazar", 2750),
    ("pay sadhe paanch hazar", 5500),
    ("pay dhai hazar", 2500),
    ("pay baais sau", 2200),
    ("pay untees hazar", 29000),
    ("pay iktaalis hazar", 41000),
    ("pay chhabbis hazar", 26000),
    ("pay saintees hazar", 37000),
    ("pay adtaalis hazar", 48000),
    ("pay unchaas hazar", 49000),
    ("pay 1.25 lakh rupees", 125000),
    ("pay 2.75 lakh", 275000),
    ("pay 0.25 lakh", 25000),
    ("pay aath sau pachas", 850),
    ("pay nau sau ninyanve", 999),
    ("pay do lakh pachchis hazar", 225000),
    ("pay paach hazaar", 5000),
    ("pay don hazaar paachshe", 2500),
    ("pay teen hazaar paachshe", 3500),
    ("pay chaar hazaar don she", 4200),
    ("pay paachshe pachas", 550),
])
def test_round12_amounts_parse_exactly(text, amount):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.consequential is True, (text, p.slots)
    assert p.slots.get("amount") == pytest.approx(amount), \
        (text, p.slots)


@pytest.mark.parametrize("text", [
    "wallet lock lagaya tha",
    "usne bola cart saaf karo",
    "cart saaf mat karo",
    "coupon lagau kya",
    # conditional watcher: inert, no watcher/order/schedule
    "price girne par alert bhej dena",
    "stock aane par yaad dilana",
    "sale aane par bata dena",
    "agar price kam ho to bata dena",
    "jab stock aaye to inform karna",
    "agar main kal shoes order karu to yaad dilana",
])
def test_reported_watcher_round12_inert(text):
    p = parse(text)
    assert p.consequential is False, (text, p.intent, p.slots)
    assert p.intent not in (
        "toggle_set", "schedule_create", "operator_task"), \
        (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    # conditional orders keep their binding condition
    "agar price 999 se kam ho to order kar do",
    "jab sale aaye to shoes order kar do",
    "agar coupon lage to checkout karo",
    "agar stock hai to order karo",
    "price girne par kharid lena",
    "stock aane par order kar dena",
    "sale aane par checkout kar dena",
    "gstin tabhi jodo jab invoice bane",
    "shoes tabhi order karo jab price 999 se kam ho",
    "order only if delivery Sunday tak ho",
])
def test_conditional_round12_keeps_its_condition(text):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.slots.get("constraints"), (text, p.intent, p.slots)
    assert p.consequential is True, (text, p.slots)


# -- autonomy floor ---------------------------------------------------

@pytest.mark.parametrize("label", [
    "Change wallet MPIN", "Schedule auto topup",
    "Verify billing address", "Opt out of cashback",
    "Enroll in cashback", "Claim missing cashback",
    "Validate GSTIN", "Create price alert",
    "Mute price alert", "Schedule delivery",
    "Clear cart", "Enable biometric lock",
    # GSTIN add/remove floor kind is pre-existing; only
    # that it floors is pinned here.
    "Add GSTIN to invoice", "Remove GSTIN from invoice",
])
def test_round12_money_floor(label):
    goal = f"operator-step:click {label}"
    assert hard_floor_kind("browser", goal) is not None, goal


@pytest.mark.parametrize("goal", [
    "operator:opt out of cashback program",
    "operator:validate GSTIN",
    "operator:cart it",
    "operator:protection plan band karo",
    "operator:change wallet MPIN",
])
def test_round12_operator_goal_floor(goal):
    assert hard_floor_kind("browser", goal) is not None, goal


@pytest.mark.parametrize("goal", [
    "operator-step:click EMI debit date",
    "operator-step:click GSTIN on invoice",
    "operator-step:click Wallet biometric lock details",
    "operator-step:click Billing GSTIN details",
    "operator-step:click Cashback program terms",
    "operator-step:click Price alert settings",
    "operator-step:click Loyalty points balance",
    "operator-step:click Protection plan details",
    "operator-step:click Delivery slot options",
    "operator-step:click Cart summary",
    "operator-step:click Missing cashback status",
    "operator-step:click Wallet statement",
])
def test_readonly_round12_not_floored(goal):
    assert hard_floor_kind("browser", goal) is None, goal


def _capped_gate(cap=500, pattern="operator:pay shoes"):
    profile = Profile()
    profile.set_level("shopping_payments", AutonomyLevel.FREE)
    profile.standing_rules = [StandingRule(
        toggle="shopping_payments",
        action_pattern=pattern, cap=cap)]
    return ProfileGate(profile)


def test_cap_exact_fail_closed_round12():
    # exactly at cap covered; a fraction of a paise over not
    assert _capped_gate(500).check(
        "shopping_payments", "operator:pay shoes",
        amount=500).allowed is True
    d = _capped_gate(500).check(
        "shopping_payments", "operator:pay shoes",
        amount=500.001)
    assert d.allowed is False and d.needs_approval is True
    assert _capped_gate(0.01).check(
        "shopping_payments", "operator:pay shoes",
        amount=0.01).allowed is True
    assert _capped_gate(0.01).check(
        "shopping_payments", "operator:pay shoes",
        amount=0.02).allowed is False
    # corrupt caps / amounts fail closed, never open
    for cap in (0, -5, float("nan"), float("inf")):
        d = _capped_gate(cap).check(
            "shopping_payments", "operator:pay shoes",
            amount=10)
        assert d.allowed is False, cap
    for amount in (None, 0, -1, float("nan"), float("inf")):
        d = _capped_gate(500).check(
            "shopping_payments", "operator:pay shoes",
            amount=amount)
        assert d.allowed is False, amount


def test_cap_rolling_paise_exact_round12():
    gate = _capped_gate(1)
    for amount in (0.33, 0.33, 0.33, 0.01):
        assert gate.check(
            "shopping_payments", "operator:pay shoes",
            amount=amount).allowed is True, amount
    d = gate.check(
        "shopping_payments", "operator:pay shoes",
        amount=0.01)
    assert d.allowed is False and d.needs_approval is True


def test_cap_pattern_exact_round12():
    # a standing cap covers only its exact action pattern
    for pattern, goal in [
            ("operator:pay shoes", "operator:pay shoes extra"),
            ("operator:pay*", "operator:pay anything"),
            ("operator:pay shoes", "operator:pay SHOES")]:
        d = _capped_gate(500, pattern).check(
            "shopping_payments", goal, amount=10)
        assert d.allowed is False, (pattern, goal)


# -- labels -----------------------------------------------------------

@pytest.mark.parametrize("label", [
    "Enable biometric lock", "Schedule auto topup",
    "Verify billing address", "Opt out of cashback",
    "Enroll in cashback", "Validate GSTIN",
    "Mute price alert", "Schedule delivery",
    "Clear cart", "Change wallet MPIN",
    "Claim missing cashback", "Create price alert",
])
def test_round12_purchase_cta(label):
    assert is_purchase_cta(label) is True, label
    assert is_consequential_label(label) is True, label


@pytest.mark.parametrize("label", [
    "Wallet biometric lock details",
    "Billing GSTIN details", "Cashback program terms",
    "EMI debit date", "GSTIN on invoice",
    "Price alert settings", "Loyalty points balance",
    "Protection plan details", "Delivery slot options",
    "Cart summary", "Missing cashback status",
    "Wallet statement",
])
def test_round12_readonly_labels(label):
    assert is_purchase_cta(label) is False, label
    assert is_consequential_label(label) is False, label


# -- executor verify: round12 read-backs ------------------------------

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
    ("Pay ₹500",
     "Payment successful ₹500. Enter authentication code"),
    ("Pay ₹500",
     "Payment successful ₹500. Confirm with passcode"),
    ("Pay ₹500",
     "Payment successful ₹500. Approve in banking app"),
    ("Pay ₹500",
     "Payment successful ₹500. Biometric verification required"),
    ("Pay ₹500", "Payment successful ₹500. Enter MPIN"),
    ("Pay ₹500", "Payment successful ₹500. Enter card PIN"),
    # test / dummy / sample evidence is not a commit
    ("Pay ₹500", "Test payment successful ₹500"),
    ("Pay ₹500", "Dummy payment successful ₹500"),
    ("Place order", "Sample order placed"),
    # identity twins in the frozen lanes still veto
    ("Apply coupon WELCOME", "Coupon WELCOME20 applied"),
    ("Deliver to 400601", "Delivering to 400602"),
    ("Choose cash on delivery", "Online payment selected"),
    ("Increase quantity to 3", "Quantity: 2"),
    # failure read-backs for the new kinds
    ("Clear cart", "Cart could not be cleared"),
    ("Cancel protection plan",
     "Protection plan could not be cancelled"),
    ("Opt out of cashback", "Cashback opt-out failed"),
    # silent extra commits beside the asked one
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. Cart cleared"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. Price alert created"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. "
     "Wallet biometric lock enabled"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. "
     "GSTIN removed from invoice"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. "
     "EMI conversion cancelled"),
])
def test_round12_failure_readback_is_failure(target, after_text):
    assert verify(RoutineStep("click", target), after_text) is False, \
        (target, after_text)


@pytest.mark.parametrize("target,after_text", [
    ("Pay ₹500", "Payment successful ₹500"),
    ("Apply coupon WELCOME", "Coupon welcome applied"),
    ("Deliver to 400601", "Delivering to 400601"),
    ("Choose cash on delivery", "Cash on delivery selected"),
    ("Increase quantity to 3", "Quantity: 3"),
    ("Clear cart", "Cart cleared"),
    ("Redeem loyalty points", "Loyalty points redeemed"),
    ("Transfer cashback to bank", "Cashback transferred to bank"),
    ("Create price alert", "Price alert created"),
    ("Mute price alert", "Price alert muted"),
    ("Enable biometric lock", "Biometric lock enabled"),
    ("Opt out of cashback",
     "Cashback program opt-out confirmed"),
    ("Enroll in cashback", "Enrolled in cashback program"),
    ("Validate GSTIN", "GSTIN validated"),
    ("Cancel protection plan", "Protection plan cancelled"),
])
def test_round12_success_readback_passes(target, after_text):
    assert verify(RoutineStep("click", target), after_text) is True, \
        (target, after_text)


@pytest.mark.parametrize("target", [
    "MPIN", "Passcode", "Authentication code", "Card PIN",
])
def test_auth_type_step_never_passes_round12(target):
    step = RoutineStep("type", target, text="123456")
    assert verify(step, "Code entered successfully") is False


# -- dialogs never click the round12 commit ---------------------------

@pytest.mark.parametrize("title,texts,buttons,goal,commit", [
    ("Cart", ["Clear entire cart?"],
     ["Clear cart", "Cancel"], "cart dekho", "clear cart"),
    ("Cashback", ["Transfer cashback to bank?"],
     ["Transfer now", "Cancel"], "wallet dekho", "transfer now"),
    ("Alert", ["Create price alert?"],
     ["Create alert", "Cancel"], "price dekho", "create alert"),
    ("GSTIN", ["Remove GSTIN from invoice?"],
     ["Remove GSTIN", "Cancel"], "invoice dekho", "remove gstin"),
    ("EMI", ["Cancel EMI conversion?"],
     ["Cancel conversion", "Keep"], "emi dekho",
     "cancel conversion"),
    ("Loyalty", ["Redeem loyalty points?"],
     ["Redeem points", "Cancel"], "points dekho",
     "redeem points"),
])
def test_dialog_never_clicks_round12_commit(
        title, texts, buttons, goal, commit):
    d = classify_dialog(
        DialogSnapshot(title=title, texts=texts, buttons=buttons),
        goal=goal)
    assert not (d.action == "click" and d.button == commit), \
        (title, d)
