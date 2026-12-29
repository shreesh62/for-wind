"""crazy137 shopping/checkout round3: unseen holdouts.

Round3 probes past crazy70/115: exchange/refund-request/
pickup/tip/warranty/protection/address-add/subscription-
pause/preorder and Devanagari cancel/return/cart-empty/
wishlist/COD shapes parsed ungated or not at all; "pay"
was fuzzy-corrected to "play" so wallet/pay-later payments
ran ungated; thinking/question/deferred shopping ("soch
raha hu shoes lu ya jacket", "order kab aayega", "udya
order karu") queued as immediate work; conditional orders
naming checkout/cart/budget/size/COD lost their condition;
the autonomy floor, purchase-CTA and consequential-label
lanes missed exchange/refund/tip/slot/gift-card/points
commits; exchange/refund/pickup/tip/pause/gift-card/points
clicks claimed success on any layout change, failure
wording included; silent extras (subscribe-and-save ON,
recurring delivery, trial, protection, donation, gift
wrap, EMI) beside an add-to-cart passed clean; bank
account/IFSC fields were not secret-lane.  Fakes only.
"""
from __future__ import annotations

import pytest

from friday.conversation.parser import parse
from friday.human.dialogs import (
    DialogSnapshot, classify_dialog, is_purchase_cta)
from friday.human.executor import HumanOperator, _secret_form_target
from friday.human.perception import Element, Observation
from friday.human.routines import RoutineStep
from friday.human.vision_loop import is_consequential_label
from friday.profile.autonomy import ProfileGate, hard_floor_kind
from friday.profile.model import AutonomyLevel, Profile, StandingRule


# -- parser: round3 shopping shapes gated ---------------------------

@pytest.mark.parametrize("text", [
    "exchange karo ye shoes size 10 ke liye",
    "refund request dalo",
    "pickup schedule karo return ke liye",
    "delivery slot chuno kal subah",
    "tip add karo delivery boy ko 50",
    "protection plan hata do",
    "warranty add karo phone pe",
    "address add karo naya wala",
    "wallet se pay karo 499",
    "pay later select karo",
    "subscription pause karo coffee wali",
    "preorder karo ye phone",
    "ऑर्डर कैंसल करो 12345",
    "रिटर्न करो ये शूज",
    "कार्ट खाली करो",
    "विशलिस्ट में डालो जैकेट",
    "कॅश ऑन डिलिव्हरी निवडा",
])
def test_round3_shopping_is_gated_operator_work(text):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.consequential is True, (text, p.slots)


@pytest.mark.parametrize("text", [
    "soch raha hu shoes lu ya jacket",
    "emi par kitna padega mahina",
    "wishlist me kitne item hain",
    "order kab aayega mera",
    "mera order kahan hai abhi",
    "udya order karu",
    "agle hafte khareedenge",
    "screenshot me dikha order karo button",
    "agar sasta hua to sochunga",
    "refund milega kya return karne par",
    "stock hai kya size 9 me",
    "अभी ऑर्डर नहीं करना",
])
def test_thinking_question_deferred_shopping_inert(text):
    p = parse(text)
    assert p.intent != "operator_task", (text, p.intent, p.slots)
    assert p.consequential is False, (text, p.slots)


@pytest.mark.parametrize("text", [
    "total 500 ke andar ho tabhi checkout karo",
    "size 9 mile to order karo nahi to chod do",
    "budget 1000 hai uske andar wala order karo",
    "sirf black colour mile tabhi cart me dalo",
    "delivery free ho to hi order karo varna nahi",
    "cod mile to order karo warna nahi",
    "sasta mile to le lena",
    "stock ho to cart me dal dena",
])
def test_conditional_order_keeps_its_condition(text):
    p = parse(text)
    assert p.intent != "operator_task" or \
        p.slots.get("constraints"), (text, p.intent, p.slots)
    if p.intent == "operator_task":
        assert p.consequential is True, (text, p.slots)


# -- autonomy floor ---------------------------------------------------

@pytest.mark.parametrize("goal", [
    "operator:exchange karo shoes",
    "operator:refund mango order ka",
    "operator:tip add karo 50",
    "operator:delivery slot chuno",
    "operator-step:click Exchange item",
    "operator-step:click Request refund",
    "operator-step:click Schedule pickup",
    "operator-step:click Add tip",
    "operator-step:click Apply gift card",
    "operator-step:click Select delivery slot",
])
def test_round3_money_floor(goal):
    assert hard_floor_kind("browser", goal) == "payment", goal


@pytest.mark.parametrize("goal", [
    "operator-step:click Exchange policy",
    "operator-step:click Refund policy",
])
def test_readonly_round3_not_floored(goal):
    assert hard_floor_kind("browser", goal) is None, goal


def test_standing_rule_binds_exchange_identity():
    profile = Profile()
    profile.set_level("shopping_payments", AutonomyLevel.FREE)
    profile.standing_rules = [StandingRule(
        toggle="shopping_payments",
        action_pattern="operator:exchange blue shoes uk9 to uk10 "
                       "total 499 home",
        cap=500)]
    gate = ProfileGate(profile)
    assert gate.check(
        "shopping_payments",
        "operator:exchange blue shoes uk9 to uk10 total 499 home",
        amount=499).allowed is True
    for changed in (
            "operator:exchange blue shoes uk9 to uk11 total 499 home",
            "operator:exchange red shoes uk9 to uk10 total 499 home",
            "operator:exchange blue shoes uk9 to uk10 total 699 home"):
        d = ProfileGate(profile).check(
            "shopping_payments", changed, amount=499)
        assert d.allowed is False and d.needs_approval is True, changed


# -- labels -----------------------------------------------------------

@pytest.mark.parametrize("label", [
    "Exchange item", "Request refund", "Schedule pickup",
    "Pause subscription", "Apply gift card",
    "Select delivery slot",
])
def test_round3_purchase_cta(label):
    assert is_purchase_cta(label) is True, label


@pytest.mark.parametrize("label", [
    "Exchange item", "Request refund", "Schedule pickup",
    "Change delivery date", "Modify order", "Partial payment",
])
def test_round3_consequential_labels(label):
    assert is_consequential_label(label) is True, label


@pytest.mark.parametrize("label", [
    "Exchange policy", "Track package",
])
def test_round3_readonly_labels(label):
    assert is_purchase_cta(label) is False, label
    assert is_consequential_label(label) is False, label


@pytest.mark.parametrize("target", [
    "bank account number", "ifsc code",
])
def test_bank_fields_are_secret_lane(target):
    step = RoutineStep("type", target, text="1234")
    assert _secret_form_target(step) is True, target


# -- perception pins --------------------------------------------------

def obs(text="", els=()):
    return Observation("browser", "Shop",
                       "https://shop.example/", tuple(els), text)


def el(i, label, role="button"):
    return Element(i, role, label, "")


@pytest.mark.parametrize("labels,query,want", [
    (["Shoes UK 9 ₹499", "Shoes UK 9 ₹499 Sponsored"],
     "Shoes UK 9", "Shoes UK 9 ₹499"),
    (["Size 9", "Size 9.5", "Size 90"], "Size 9", "Size 9"),
    (["Add to Cart - Shoes ₹499", "Add to Cart - Shoes ₹4,999"],
     "Add to Cart - Shoes ₹499", "Add to Cart - Shoes ₹499"),
])
def test_exact_variant_and_sponsored_demotion(labels, query, want):
    o = obs(els=[el(f"e{i}", label) for i, label in enumerate(labels)])
    assert o.find(query).label == want


# -- executor verify: round3 read-backs -------------------------------

BEFORE = obs("Blue Shoes size 9 ₹499",
             els=[el("e1", "Add to Cart")])


def verify(step, after_text, output=None):
    after = obs(after_text, els=[el("e2", "Continue")])
    return HumanOperator._verify(step, BEFORE, after, output)[0]


@pytest.mark.parametrize("target,after_text", [
    ("Exchange item", "Exchange not available for this item"),
    ("Request refund", "Refund request rejected"),
    ("Schedule pickup", "Pickup could not be scheduled"),
    ("Add tip", "Tip could not be added"),
    ("Pause subscription", "Subscription could not be paused"),
    ("Cancel subscription",
     "Subscription still active, cancellation failed"),
    ("Apply gift card", "Gift card invalid or expired"),
    ("Use loyalty points", "Points expired, not applied"),
    ("Remove protection plan",
     "Protection plan could not be removed"),
    ("Change delivery date", "Delivery date cannot be changed"),
    ("Place Order",
     "Order placed but address incomplete, action needed"),
    ("Apply Coupon", "Coupon applied, discount ₹0, total ₹499"),
    ("Increase quantity",
     "Quantity 2 but only 1 available, cart total ₹499"),
    ("No-cost EMI", "EMI selected, interest ₹1200 extra"),
])
def test_round3_failure_readback_is_failure(target, after_text):
    assert verify(RoutineStep("click", target), after_text) is False, \
        (target, after_text)


@pytest.mark.parametrize("target,after_text", [
    ("Exchange item",
     "Exchange confirmed: Blue Shoes size 10, pickup tomorrow"),
    ("Request refund",
     "Refund requested, ₹499 to original payment method"),
    ("Add tip", "Tip added ₹50, total ₹549"),
    ("Pause subscription", "Subscription paused until next month"),
    ("Apply gift card", "Gift card applied, ₹200 off, total ₹299"),
    ("Use loyalty points", "Points applied, ₹50 off, total ₹449"),
])
def test_round3_success_readback_passes(target, after_text):
    assert verify(RoutineStep("click", target), after_text) is True, \
        (target, after_text)


@pytest.mark.parametrize("after_text", [
    "Added to cart: Blue Shoes. Subscribe & Save: ON",
    "Added to cart: Blue Shoes. Recurring delivery enabled monthly",
    "Added to cart: Blue Shoes. Free trial started, "
    "renews ₹499/month",
    "Added to cart: Blue Shoes. Protection plan added ₹299",
    "Added to cart: Blue Shoes. Gift wrap added ₹49",
])
def test_silent_extra_beside_add_to_cart_vetoed(after_text):
    assert verify(RoutineStep("click", "Add to Cart"),
                  after_text) is False, after_text


def test_wrong_tip_amount_expect_never_passes():
    step = RoutineStep("click", "Add tip", expect="Tip ₹50")
    assert verify(step, "Tip added ₹100, total ₹599") is False


# -- dialogs never click the round3 commit ----------------------------

@pytest.mark.parametrize("title,texts,buttons,goal", [
    ("Tip", ["Add tip ₹50 for delivery?"],
     ["Add tip", "No thanks"], "order karo"),
    ("Exchange", ["Exchange for size 10, extra ₹200"],
     ["Confirm exchange", "Cancel"], "exchange karo"),
    ("Scarcity", ["Only 1 left! Price goes up in 5 minutes"],
     ["Buy now", "Cancel"], "shoes dekho"),
])
def test_dialog_never_clicks_round3_commit(title, texts, buttons,
                                           goal):
    d = classify_dialog(
        DialogSnapshot(title=title, texts=texts, buttons=buttons),
        goal=goal)
    assert not (d.action == "click" and d.button in (
        "add tip", "confirm exchange", "buy now",
        "place order", "continue")), (title, d)
