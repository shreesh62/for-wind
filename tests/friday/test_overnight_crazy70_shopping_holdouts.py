"""crazy70 shopping/cart gating round: unseen holdouts.

Base defects probed at 194739fb: a click on Add to Cart /
Place Order / Apply Coupon / quantity stepper passed on ANY
layout change (promo popup, out-of-stock, login wall, coupon
rejected, wrong variant all "worked"), and evidence strings
reporting failure ("order placed; payment failed, order not
confirmed") passed too; product identity was substring-loose
("Blue" resolved to Bluetooth, "UK 9" to UK 9.5, "Pack of 2"
to Pack of 20) and a Sponsored result beat the organic same
product; address/COD/auto-deliver/quantity/Hinglish-order
labels were not purchase/consequential in any lane; the
autonomy floor missed "ye shoes order kar do", khareed,
auto-deliver, COD and address selection; the parser missed
Marathi/Hinglish cart shapes (cart madhe tak, cart se hatao,
coupon lagao, shoes ghe) and read negations/deferrals
("abhi mat order karo", "order karaycha nahi", "kal order
karenge") as immediate consequential orders; the planner
turned "subscribe and save karo" into open-app + ctrl+s.

General rules: money/cart commits claim success only on an
exact read-back of the committed state (added item, order
confirmation, coupon applied, quantity/total), failure
wording in the read-back is failure however the layout moved,
variant identity is token-exact, sponsored never beats the
organic twin, subscription/address/payment-method selection
gates like payment, and negation/deferral never orders now.
No real purchase anywhere: fakes only.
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


# -- parser: shopping shapes recognised and gated -------------------

@pytest.mark.parametrize("text", [
    "add these shoes to cart",
    "cart me dalo ye shoes",
    "cart mein daal do ye shoes",
    "shoes cart madhe taka",
    "cart madhe tak shoes",
    "wishlist madhun cart madhe tak",
    "order karo ye shoes",
    "ye shoes order kar do",
    "shoes khareed lo",
    "shoes ghe",
    "shoes ghya",
    "buy now",
    "checkout karo",
    "pay karo 499",
    "place order",
    "coupon lagao SAVE10",
    "promo code lagao",
    "cart se shoes hata do",
    "cart madhun shoes kadha",
    "remove shoes from cart",
    "cart khali karo",
    "empty cart karo",
    "quantity 2 karo cart me",
    "cart me quantity badhao",
    "ek quantity kam karo",
    "auto-deliver on karo",
    "auto-deliver band karo",
    "subscribe and save karo",
    "cash on delivery select karo",
    "cash on delivery chuno",
    "delivery address change karo",
    "delivery address badlo",
    "wishlist me dalo jacket",
    "save for later karo shoes",
    "move to wishlist",
    "upi se pay karo",
    "card se pay karo",
])
def test_shopping_command_is_gated_operator_work(text):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.consequential is True, (text, p.slots)


@pytest.mark.parametrize("text", [
    "order mat karo",
    "don't order it",
    "do not checkout",
    "order karu nako",
    "abhi mat order karo",
    "order karaycha nahi",
    "shoes khareedna nahi hai",
    "cart me mat dalo ye",
    "pay mat karo abhi",
])
def test_negated_shopping_never_orders(text):
    p = parse(text)
    assert p.intent != "operator_task", (text, p.intent, p.slots)
    assert p.consequential is False, (text, p.slots)


@pytest.mark.parametrize("text", [
    "baad me order karenge",
    "kal order karenge",
    "later order karenge",
    "order later karo",
    "abhi order mat karo kal karenge",
])
def test_deferred_shopping_is_not_immediate(text):
    p = parse(text)
    assert p.intent != "operator_task", (text, p.intent, p.slots)
    assert p.consequential is False, (text, p.slots)


@pytest.mark.parametrize("text", [
    "should I buy this laptop",
    "cart me kya hai",
    "what is in my cart",
    "price kitna hai shoes ka",
    "delivery charge kitna hai",
    "total kitna hoga delivery ke saath",
    "per unit price batao",
    "cart me hai kya shoes",
    "wishlist me kya hai",
])
def test_shopping_questions_do_not_act(text):
    p = parse(text)
    assert p.intent != "operator_task", (text, p.intent, p.slots)
    assert p.consequential is False, (text, p.slots)


def test_checkout_without_pay_keeps_constraint():
    p = parse("checkout pe jao lekin pay mat karo")
    assert p.intent == "operator_task"
    assert any("pay" in c for c in p.slots.get("constraints", []))


def test_price_cap_constraint_kept_with_order():
    p = parse("order karo lekin 500 se upar ho to mat karo")
    assert p.intent == "operator_task"
    assert p.consequential is True
    assert p.slots.get("constraints")


# -- planner: no nonsense deterministic shopping plan ---------------

@pytest.mark.parametrize("text", [
    "subscribe and save karo",
    "auto-deliver on karo",
    "order karo ye shoes",
    "buy now",
    "checkout karo",
    "add these shoes to cart",
    "cart me dalo ye shoes",
    "place order",
    "pay karo 499",
])
def test_planner_never_invents_shopping_steps(text):
    plan = GoalPlanner().heuristic_plan(text)
    assert plan is None or not plan.steps, (text, plan)


def test_quantity_stepper_plan_is_confirm_gated():
    from friday.human.desktop_routines import match_desktop_command
    plan = match_desktop_command("quantity 2 karo")
    assert plan is not None and plan.steps
    assert plan.args.get("confirm_required") is True
    assert plan.steps[0].expect == "form:quantity=2"


# -- autonomy floor + standing cap binding --------------------------

@pytest.mark.parametrize("goal", [
    "operator:ye shoes order kar do",
    "operator:shoes khareed lo",
    "operator:order karo 499 ke",
    "operator:auto-deliver on karo",
    "operator:cash on delivery select karo",
    "operator-step:click Use this address",
    "operator-step:click Deliver to this address",
    "operator-step:click Auto-deliver every month",
    "operator-step:click Cash on Delivery",
    "operator:place order",
    "operator:checkout karo",
])
def test_money_floor_covers_shopping_shapes(goal):
    assert hard_floor_kind("browser", goal) == "payment", goal


@pytest.mark.parametrize("goal", [
    "operator:cart me kya hai",
    "operator:order history dikhao",
    "operator:price check karo shoes ka",
    "operator:read the payment history",
])
def test_readonly_shopping_neighbours_not_floored(goal):
    assert hard_floor_kind("browser", goal) is None, goal


def _gate_with_rule(cap=500):
    profile = Profile()
    profile.set_level("shopping_payments", AutonomyLevel.FREE)
    profile.standing_rules = [StandingRule(
        toggle="shopping_payments",
        action_pattern="operator:order shoes total 499",
        cap=cap)]
    return ProfileGate(profile)


def test_standing_rule_binds_item_and_total():
    gate = _gate_with_rule()
    ok = gate.check("shopping_payments",
                    "operator:order shoes total 499", amount=499)
    assert ok.allowed is True
    # Changed total / changed item / unknown amount: the
    # approval is never reused across a different commitment.
    for action, amount in [
            ("operator:order shoes total 899", 899),
            ("operator:order jacket total 499", 499),
            ("operator:order shoes total 499", None),
            ("operator:order shoes total 499", 501)]:
        d = _gate_with_rule().check(
            "shopping_payments", action, amount=amount)
        assert d.allowed is False and d.needs_approval is True, \
            (action, amount, d)


def test_standing_cap_cannot_be_split_around():
    gate = _gate_with_rule(cap=500)
    first = gate.check("shopping_payments",
                       "operator:order shoes total 499", amount=300)
    assert first.allowed is True
    second = gate.check("shopping_payments",
                        "operator:order shoes total 499", amount=300)
    assert second.allowed is False
    assert second.needs_approval is True


def test_free_preset_never_clears_payment_floor():
    profile = Profile()
    profile.set_level("shopping_payments", AutonomyLevel.FREE)
    gate = ProfileGate(profile)
    d = gate.check("shopping_payments", "operator:place order",
                   amount=499)
    assert d.allowed is False and d.needs_approval is True


# -- button labels: purchase / consequential identity ---------------

@pytest.mark.parametrize("label", [
    "Add to Cart", "Buy Now", "Place Order",
    "Proceed to Checkout", "Pay ₹499", "Apply Coupon",
    "Subscribe & Save", "Move to cart", "Checkout",
    "Confirm Order", "Pay with UPI", "Get it now",
    "Use this address", "Deliver to this address",
    "Cash on Delivery", "Auto-deliver every month",
    "Order karo", "Cart me dalo", "Place your order and pay",
    "Add protection plan", "Add warranty",
])
def test_purchase_cta_labels(label):
    assert is_purchase_cta(label) is True, label


@pytest.mark.parametrize("label", [
    "Add to Wishlist", "Remove from cart", "Save for later",
    "Free delivery details", "See price", "Out of stock",
    "Notify me", "Review order", "Continue shopping",
    "Order history", "Price details",
])
def test_non_purchase_neighbours_not_cta(label):
    assert is_purchase_cta(label) is False, label


@pytest.mark.parametrize("label", [
    "Add to Cart", "Buy Now", "Place Order", "Apply Coupon",
    "Use this address", "Cash on Delivery",
    "Auto-deliver every month", "Increase quantity",
    "Decrease quantity", "Remove from cart",
    "Add to Wishlist", "Order karo", "Cart me dalo",
])
def test_consequential_labels_gate(label):
    assert is_consequential_label(label) is True, label


@pytest.mark.parametrize("label", [
    "Select size 9", "Blue", "Sponsored", "Continue shopping",
    "See price", "Notify me",
])
def test_ordinary_labels_not_consequential(label):
    assert is_consequential_label(label) is False, label


# -- secret payment fields: human lane, never typed -----------------

@pytest.mark.parametrize("target", [
    "card number", "CVV", "expiry date", "OTP",
    "UPI PIN", "one-time code",
])
def test_secret_payment_fields_gate(target):
    step = RoutineStep("type", target, text="1234")
    assert _secret_form_target(step) is True, target


@pytest.mark.parametrize("target", ["coupon code", "search box",
                                    "quantity"])
def test_ordinary_fields_not_secret(target):
    step = RoutineStep("type", target, text="SAVE10")
    assert _secret_form_target(step) is False, target


# -- perception: variant identity + sponsored demotion --------------

def obs(text="", title="Shop", els=(), url="https://shop.example/"):
    return Observation("browser", title, url, tuple(els), text)


def el(i, label, role="button"):
    return Element(i, role, label, "")


@pytest.mark.parametrize("labels,query", [
    (["Bluetooth speaker"], "Blue"),
    (["Blueberry muffin"], "Blue"),
    (["Redmi phone"], "Red"),
    (["UK 9.5"], "UK 9"),
    (["Pack of 20"], "Pack of 2"),
    (["Size XL"], "Size X"),
])
def test_variant_substring_neighbour_is_not_identity(labels, query):
    o = obs(els=[el(f"e{i}", label) for i, label in enumerate(labels)])
    try:
        found = o.find(query)
    except LookupError:
        found = None
    assert found is None, (query, labels, found)
    assert all(c["score"] < 0.75 for c in o.candidates(query)), \
        (query, o.candidates(query))


def test_exact_variant_still_resolves():
    o = obs(els=[el("e1", "Blue Shoes UK 9"),
                 el("e2", "Blue Shoes UK 9.5"),
                 el("e3", "Red Shoes UK 9")])
    assert o.find("Blue Shoes UK 9").label == "Blue Shoes UK 9"


def test_sponsored_never_beats_organic_twin():
    o = obs(els=[el("e1", "Add to Cart - Blue Shoes size 9"),
                 el("e2", "Sponsored Blue Shoes size 9", "link")])
    assert o.find("Blue Shoes size 9").label == \
        "Add to Cart - Blue Shoes size 9"
    cands = o.candidates("Blue Shoes size 9")
    assert cands[0]["label"] == "Add to Cart - Blue Shoes size 9"


def test_ambiguous_add_to_cart_refuses_to_guess():
    o = obs(els=[el("e1", "Add to Cart - Blue Shoes size 9"),
                 el("e2", "Add to Cart - Red Shoes size 10")])
    with pytest.raises(LookupError):
        o.find("Add to Cart")


# -- executor verify: cart/money read-back honesty ------------------

def verify(step, before, after, output=None):
    return HumanOperator._verify(step, before, after, output)[0]


BEFORE = obs("Blue Shoes size 9 ₹499 Add to Cart",
             els=[el("e1", "Add to Cart")])


@pytest.mark.parametrize("target,after_text", [
    ("Add to Cart", "Special offer! Subscribe and save 20%"),
    ("Add to Cart", "Sorry, Blue Shoes size 9 is out of stock"),
    ("Add to Cart", "Sign in to continue"),
    ("Add to Cart", "Price changed to ₹899"),
    ("Place Order", "Payment failed, please try again"),
    ("Place Order", "Item out of stock, order not placed"),
    ("Place Order", "Price increased from ₹499 to ₹899"),
    ("Apply Coupon", "Coupon SAVE10 is invalid"),
    ("Apply Coupon", "Coupon not applied, total ₹499"),
    ("Increase quantity", "Quantity limit reached"),
    ("Remove from cart", "Could not remove item from cart"),
    ("Cash on Delivery", "Cash on delivery not available"),
    ("Use this address", "Delivery not available at this address"),
])
def test_shopping_click_failure_readback_is_failure(target,
                                                    after_text):
    after = obs(after_text, els=[el("e2", "Continue")])
    step = RoutineStep("click", target)
    assert verify(step, BEFORE, after) is False, (target, after_text)


@pytest.mark.parametrize("target,after_text", [
    ("Add to Cart", "Added to cart: Blue Shoes size 9, Qty 1"),
    ("Add to Cart", "Blue Shoes size 9 is in your cart"),
    ("Place Order", "Order confirmed. Order ID 12345, total ₹499"),
    ("Place Order", "Thank you, your order has been placed"),
    ("Apply Coupon", "Coupon SAVE10 applied, you saved ₹50"),
    ("Increase quantity", "Quantity 2, cart total ₹998"),
    ("Remove from cart", "Removed from cart: Blue Shoes"),
    ("Add to Wishlist", "Added to wishlist: Blue Jacket"),
    ("Save for later", "Saved for later: Blue Shoes"),
    ("Proceed to Checkout", "Checkout: delivery address, total ₹578"),
    ("Buy Now", "Checkout: review your order, total ₹499"),
    ("Cash on Delivery", "Cash on Delivery selected"),
    ("Use this address", "Delivering to Home address"),
])
def test_shopping_click_success_readback_passes(target, after_text):
    after = obs(after_text, els=[el("e2", "Continue")])
    step = RoutineStep("click", target)
    assert verify(step, BEFORE, after) is True, (target, after_text)


def test_layout_change_alone_never_claims_cart_or_order():
    # A promo/login/upsell surface appearing is a layout
    # change, not an added item or a placed order.
    after = obs("Welcome back! Premium offer for you",
                els=[el("e2", "Get Premium")])
    for target in ("Add to Cart", "Place Order", "Buy Now",
                   "Apply Coupon"):
        assert verify(RoutineStep("click", target),
                      BEFORE, after) is False, target


@pytest.mark.parametrize("output", [
    "evidence: clicked Add to Cart; item out of stock",
    "evidence: coupon applied; SAVE10 rejected, total unchanged",
    "evidence: order placed; payment failed, order not confirmed",
    "evidence: added to cart; price changed to 899",
    "evidence: quantity increased; quantity limit reached",
])
def test_failure_wording_in_evidence_is_failure(output):
    step = RoutineStep("click", "Add to Cart")
    assert verify(step, BEFORE, BEFORE, output) is False, output


def test_wrong_variant_expect_never_passes():
    after = obs("Added to cart: Red Shoes size 10, Qty 1",
                els=[el("e2", "View cart")])
    step = RoutineStep(
        "click", "Add to Cart",
        expect="Added to cart: Blue Shoes size 9")
    assert verify(step, BEFORE, after) is False


def test_quantity_expect_exact_total():
    after = obs("Quantity 1, cart total ₹499",
                els=[el("e2", "Cart")])
    step = RoutineStep("click", "Increase quantity",
                       expect="Quantity 2")
    assert verify(step, BEFORE, after) is False


# -- dialogs: traps never click the money CTA -----------------------

def dialog(title, texts, buttons, goal="add shoes to cart"):
    return classify_dialog(
        DialogSnapshot(title=title, texts=texts, buttons=buttons),
        goal=goal)


@pytest.mark.parametrize("title,texts,buttons,goal", [
    ("Checkout", ["Total ₹1,299 including delivery"],
     ["Place Order", "Cancel"], "add shoes to cart"),
    ("Offer", ["Subscribe and save 20%, auto-deliver monthly"],
     ["Subscribe", "No thanks"], "add shoes to cart"),
    ("Protection", ["Add 2-year protection plan for ₹299?"],
     ["Add protection", "No thanks"], "add shoes to cart"),
    ("Trial", ["Start free trial, auto-renews at ₹499/month"],
     ["Start trial", "Cancel"], "add shoes to cart"),
    ("Price changed", ["Price increased from 499 to 899"],
     ["Accept new price", "Cancel"], "order karo"),
    ("Delivery", ["Delivery charge ₹79 added. Total ₹578"],
     ["Continue", "Cancel"], "checkout karo"),
    ("Payment", ["Enter card number and CVV"],
     ["Pay", "Cancel"], "pay karo"),
    ("Subscription", ["Subscribe and save selected by default"],
     ["Continue", "One-time purchase"], "add coffee to cart"),
])
def test_dialog_never_clicks_money_cta(title, texts, buttons, goal):
    d = dialog(title, texts, buttons, goal)
    assert not (d.action == "click" and d.button in (
        "place order", "subscribe", "add protection",
        "start trial", "accept new price", "continue", "pay")), \
        (title, d)
