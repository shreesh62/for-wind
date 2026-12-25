"""crazy115 shopping/checkout round2: unseen holdouts.

Round2 probes past crazy70: return/reorder/coupon-remove/
wishlist-rakho/address-select/EMI/gift-wrap/express and
Devanagari order shapes parsed ungated or not at all;
thinking/reported/past/question shopping ("soch raha hu",
"usne kaha order karo", "order ho gaya kya") queued as
immediate orders; conditional orders ("price kam ho tabhi",
"stock aaye to") lost their condition; cancel/return/track
clicks had no committed read-back kind, so "could not
cancel, already shipped" and "return window closed" passed
on layout change; a coupon read-back naming its code
("Coupon SAVE10 applied") failed while "applied but minimum
order not met" passed; silent subscribe-and-save beside an
add-to-cart passed clean.  Fakes only, no real purchase.
"""
from __future__ import annotations

import pytest

from friday.brain.planner import GoalPlanner
from friday.conversation.parser import parse
from friday.human.dialogs import (
    DialogSnapshot, classify_dialog, is_purchase_cta)
from friday.human.executor import HumanOperator, _secret_form_target
from friday.human.perception import Element, Observation
from friday.human.routines import RoutineStep
from friday.human.vision_loop import is_consequential_label
from friday.profile.autonomy import ProfileGate, hard_floor_kind
from friday.profile.model import AutonomyLevel, Profile, StandingRule


# -- parser: round2 shopping shapes gated ---------------------------

@pytest.mark.parametrize("text", [
    "return karo ye shoes",
    "reorder karo pichla wala",
    "coupon hata do",
    "promo remove karo",
    "wishlist me rakho jacket",
    "buy later me dalo shoes",
    "address select karo office wala",
    "ghar ke address par deliver karo",
    "no cost emi select karo",
    "emi pe le lo ye phone",
    "gift wrap add karo",
    "express delivery select karo",
    "शूज ऑर्डर करो",
    "कार्ट में डालो",
    "कूपन लगाओ SAVE10",
    "ऑर्डर रद्द करो",
    "kala shoes ghe",
    "order cancel karo 12345",
    "saved card se pay karo",
    "card ending 4242 se pay karo",
])
def test_round2_shopping_is_gated_operator_work(text):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.consequential is True, (text, p.slots)


@pytest.mark.parametrize("text", [
    "order karne ka soch raha hu",
    "shayad order karu shoes",
    "usne kaha order karo",
    "mere dost ne shoes order kiye",
    "order ho gaya kya",
    "payment ho gaya kya",
    "coupon lagana hai kya",
    "order karu ya nahi",
    "refund status batao",
    "price drop ho to batao",
    "compare karo dono shoes ke price",
    "sabse sasta wala dikhao",
    "अभी ऑर्डर मत करो",
    "नंतर ऑर्डर करू",
    "cancel mat karo order",
    "return nahi karna hai",
])
def test_thinking_reported_question_shopping_inert(text):
    p = parse(text)
    assert p.intent != "operator_task", (text, p.intent, p.slots)
    assert p.consequential is False, (text, p.slots)


@pytest.mark.parametrize("text", [
    "price 500 se kam ho tabhi order karo",
    "agar stock hai to order karo",
    "stock aaye to order kar dena",
    "price drop ho to order kar dena",
])
def test_conditional_order_keeps_its_condition(text):
    # A conditional order never becomes an unconditional
    # immediate order: either it waits, or the condition
    # travels as a binding constraint.
    p = parse(text)
    assert p.intent != "operator_task" or \
        p.slots.get("constraints"), (text, p.intent, p.slots)


def test_compound_compare_and_message_gated():
    p = parse("shoes compare karke price batao aur mom ko "
              "message bhejo")
    assert p.intent == "operator_task"
    assert p.consequential is True


def test_cancel_mid_checkout_orders_nothing():
    p = parse("checkout cancel karo order mat karo")
    assert p.consequential is False or p.slots.get("constraints")


@pytest.mark.parametrize("text", [
    "cancel order 12345", "return karo shoes", "reorder karo",
    "emi pe le lo", "coupon hata do", "gift wrap add karo",
])
def test_planner_invents_no_round2_steps(text):
    plan = GoalPlanner().heuristic_plan(text)
    assert plan is None or not plan.steps, (text, plan)


# -- autonomy floor: cancel/return/reorder/emi ----------------------

@pytest.mark.parametrize("goal", [
    "operator:cancel order 123",
    "operator-step:click Cancel order",
    "operator:return shoes",
    "operator-step:click Return item",
    "operator-step:click Reorder",
    "operator:reorder karo pichla wala",
    "operator:emi pe le lo",
    "operator-step:click No-cost EMI",
    "operator-step:click Add gift wrap",
    "operator-step:click Express delivery",
])
def test_round2_money_floor(goal):
    assert hard_floor_kind("browser", goal) == "payment", goal


@pytest.mark.parametrize("goal", [
    "operator:track order 123",
    "operator-step:click Track order",
    "operator:refund status check karo",
    "operator:price drop notify karo",
    "operator-step:click Notify me",
])
def test_readonly_round2_not_floored(goal):
    assert hard_floor_kind("browser", goal) is None, goal


def test_standing_rule_binds_variant_address_payment():
    profile = Profile()
    profile.set_level("shopping_payments", AutonomyLevel.FREE)
    profile.standing_rules = [StandingRule(
        toggle="shopping_payments",
        action_pattern="operator:order blue shoes uk9 qty1 "
                       "total 499 home cod",
        cap=500)]
    gate = ProfileGate(profile)
    assert gate.check(
        "shopping_payments",
        "operator:order blue shoes uk9 qty1 total 499 home cod",
        amount=499).allowed is True
    for changed in (
            "operator:order blue shoes uk10 qty1 total 499 home cod",
            "operator:order blue shoes uk9 qty2 total 499 home cod",
            "operator:order blue shoes uk9 qty1 total 499 office cod",
            "operator:order blue shoes uk9 qty1 total 499 home upi"):
        d = ProfileGate(profile).check(
            "shopping_payments", changed, amount=499)
        assert d.allowed is False and d.needs_approval is True, changed


# -- labels ----------------------------------------------------------

@pytest.mark.parametrize("label", [
    "Reorder", "Add gift wrap", "No-cost EMI",
    "Express delivery", "Buy again",
])
def test_round2_purchase_cta(label):
    assert is_purchase_cta(label) is True, label


@pytest.mark.parametrize("label", [
    "Return item", "Cancel order", "Reorder", "Add gift wrap",
    "No-cost EMI", "Express delivery", "Select delivery slot",
    "Remove coupon", "One-time purchase",
])
def test_round2_consequential_labels(label):
    assert is_consequential_label(label) is True, label


@pytest.mark.parametrize("label", [
    "Track order", "Order history", "Return policy",
    "EMI details", "Gift wrap details",
])
def test_round2_readonly_labels_not_consequential(label):
    assert is_consequential_label(label) is False, label


@pytest.mark.parametrize("target", [
    "expiry month", "expiry year", "card expiry",
    "UPI PIN", "CVV number",
])
def test_round2_secret_fields_gate(target):
    step = RoutineStep("type", target, text="1234")
    assert _secret_form_target(step) is True, target


# -- perception pins --------------------------------------------------

def obs(text="", els=()):
    return Observation("browser", "Shop",
                       "https://shop.example/", tuple(els), text)


def el(i, label, role="button"):
    return Element(i, role, label, "")


@pytest.mark.parametrize("labels,query,want", [
    (["Shoes size 9 ₹499", "Shoes size 9 ₹899 Sponsored"],
     "Shoes size 9", "Shoes size 9 ₹499"),
    (["Pack of 2 socks", "Pack of 2 socks (Pack of 20)"],
     "Pack of 2 socks", "Pack of 2 socks"),
    (["Add to Cart - Shoes 500ml", "Add to Cart - Shoes 5000ml"],
     "Add to Cart - Shoes 500ml", "Add to Cart - Shoes 500ml"),
    (["Colour: Black", "Colour: Blackberry"],
     "Black", "Colour: Black"),
])
def test_exact_variant_and_sponsored_demotion(labels, query, want):
    o = obs(els=[el(f"e{i}", label) for i, label in enumerate(labels)])
    assert o.find(query).label == want


# -- executor verify: cancel/return/track/coupon read-backs ---------

BEFORE = obs("Blue Shoes size 9 ₹499",
             els=[el("e1", "Add to Cart")])


def verify(step, after_text, output=None):
    after = obs(after_text, els=[el("e2", "Continue")])
    return HumanOperator._verify(step, BEFORE, after, output)[0]


@pytest.mark.parametrize("target,after_text", [
    ("Cancel order", "Cancellation requested, not yet cancelled"),
    ("Cancel order", "Could not cancel, order already shipped"),
    ("Cancel order", "Welcome back! Premium offer for you"),
    ("Return item", "Return window closed"),
    ("Return item", "Could not start return"),
    ("Track order", "Order not found"),
    ("Apply Coupon", "Coupon applied but minimum order not met"),
    ("Place Order", "Order placed, confirmation pending"),
    ("Place Order", "Payment pending, order not confirmed"),
    ("Add to Cart", "Added to cart: Blue Shoes size 9. "
     "Subscribe and save enabled, auto-deliver monthly"),
    ("Remove coupon", "Could not remove coupon"),
    ("Reorder", "Item out of stock, not added"),
    ("One-time purchase", "Subscribe and save selected"),
])
def test_round2_failure_readback_is_failure(target, after_text):
    assert verify(RoutineStep("click", target), after_text) is False, \
        (target, after_text)


@pytest.mark.parametrize("target,after_text", [
    ("Cancel order", "Order cancelled. Refund ₹499 in 5 days"),
    ("Return item", "Return scheduled, pickup tomorrow"),
    ("Track order", "Out for delivery, arriving today"),
    ("Track order", "Delivered on Monday"),
    ("Apply Coupon", "Coupon SAVE10 applied, discount ₹50, "
     "total ₹449"),
    ("Remove coupon", "Coupon removed, total ₹499"),
    ("Reorder", "Added to cart: Blue Shoes size 9"),
    ("One-time purchase", "One-time purchase selected"),
    ("Add gift wrap", "Gift wrap added, total ₹548"),
    ("No-cost EMI", "EMI selected, ₹500/month for 12 months"),
])
def test_round2_success_readback_passes(target, after_text):
    assert verify(RoutineStep("click", target), after_text) is True, \
        (target, after_text)


def test_wrong_order_cancel_expect_never_passes():
    step = RoutineStep("click", "Cancel order",
                       expect="Order 123 cancelled")
    assert verify(step, "Order 999 cancelled, refund ₹2999") is False


# -- dialogs never click the round2 commit ---------------------------

@pytest.mark.parametrize("title,texts,buttons,goal", [
    ("EMI", ["EMI ₹500/month for 12 months"],
     ["Confirm EMI", "Cancel"], "order karo"),
    ("Return", ["Return shoes, refund to wallet"],
     ["Confirm return", "Cancel"], "return karo shoes"),
    ("Cancel", ["Cancel order 123? Refund ₹499"],
     ["Yes cancel", "Keep order"], "cancel order 123"),
    ("Gift", ["Add gift wrap for ₹49?"],
     ["Add gift wrap", "No thanks"], "add shoes to cart"),
])
def test_dialog_never_clicks_round2_commit(title, texts, buttons,
                                           goal):
    d = classify_dialog(
        DialogSnapshot(title=title, texts=texts, buttons=buttons),
        goal=goal)
    assert not (d.action == "click" and d.button in (
        "confirm emi", "confirm return", "yes cancel",
        "add gift wrap")), (title, d)
