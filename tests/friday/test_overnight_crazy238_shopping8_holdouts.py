"""crazy238 shopping/checkout round8: unseen holdouts.

Round8 probes past crazy202/221: wallet unfreeze/close,
auto-pay date/limit/skip, billing address/pincode/
landmark, cashback/points/coins/bank-offer/scratch-card
redeem, EMI conversion, old-phone exchange/trade-in,
GSTIN edit/remove, warranty register, gift wrap/hide-
price, refund-to-source/expedite, price/restock/deal
alert removal, subscription skip/frequency, split/
remaining/COD-to-prepaid/payment-method/retry, tip/
donation round-up, express upgrade, replacement
mangwao, price-protection/match, card block/unblock/
activate/link-bank/international/spending-limit and
their EN/HI/MR/Devanagari shapes ran ungated, unparsed
or in the wrong lane; reported/past/question/negation
frames around them queued; EMI/cashback conditionals
lost their constraint; the autonomy floor and CTA/
consequential lanes missed unfreeze/close/exchange/
trade-in/register/hide-price/refund-source/alert-
removal/split/prepaid/donation/price-protection/card
commits while gift-wrap-options/payment-methods topics
floored; executor failure read-backs for the new kinds
passed on layout change, cashback/points/tip/express
successes failed, and silent points/cashback beside
add-to-cart and a silent EMI beside pay-now passed.
Form/messaging neighbours (billing/EMI/card-details
forms, gift message/cashback screenshot to mom) keep
their own lanes.  Fakes only, no real purchase.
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


# -- parser: round8 shopping shapes gated ---------------------------

@pytest.mark.parametrize("text", [
    "unfreeze my wallet",
    "close my wallet account",
    "disable wallet auto recharge",
    "change auto-pay date to 5th",
    "increase auto-pay limit",
    "skip next auto-pay",
    "set billing address",
    "change pincode in address",
    "add landmark to address",
    "claim cashback",
    "redeem my loyalty points",
    "redeem coins in cart",
    "apply bank offer",
    "convert payment to EMI",
    "exchange my old phone",
    "trade in old phone for discount",
    "edit my GSTIN",
    "remove GSTIN from profile",
    "register the warranty",
    "add gift wrap",
    "remove gift wrap",
    "hide price on gift",
    "refund to source account",
    "expedite my refund",
    "remove price alert",
    "cancel restock alert",
    "skip next subscription delivery",
    "change subscription frequency to monthly",
    "split payment between card and wallet",
    "pay remaining balance",
    "switch COD to prepaid",
    "change payment method to UPI",
    "retry the failed payment",
    "add a tip for delivery",
    "round up for donation",
    "upgrade to express delivery",
    "request replacement for damaged shoes",
    "claim price protection",
    "apply scratch card",
    "block my card",
    "unblock my card",
    "activate my new card",
    "link bank account to wallet",
    "enable international transactions on card",
    "set spending limit on card",
    "set deal alert for shoes",
    "wallet unfreeze karo",
    "auto pay ki date badal do",
    "billing address badal do",
    "cashback claim karo",
    "points redeem karo",
    "coins lagao cart me",
    "bank offer lagao",
    "emi me badal do payment",
    "gstin badal do",
    "warranty register karo",
    "gift wrap lagao",
    "refund jaldi karwao",
    "refund source account me bhejo",
    "price alert hatao",
    "deal alert lagao",
    "subscription ki agli delivery skip karo",
    "baki payment kar do",
    "payment method badal do upi",
    "tip jodo delivery ke liye",
    "donation jodo bill me",
    "express delivery lagao",
    "size exchange karo",
    "replacement mangwao",
    "price match karo dusri site se",
    "scratch card redeem karo",
    "card block karo",
    "card activate karo",
    "bank account jodo wallet se",
    "card par international transaction chalu karo",
    "auto pay limit vadva",
    "pin code badla pattyat",
    "juna phone exchange kara",
    "gstin kadha profile madhun",
    "gift wrap kadha",
    "price alert kadha",
    "subscription frequency badla",
    "card unblock kara",
    "ऑटो पे की तारीख बदलो",
    "बिलिंग पता बदलो",
    "कैशबैक क्लेम करो",
    "पॉइंट्स रिडीम करो",
    "ईएमआई में बदलो",
    "गिफ्ट रैप लगाओ",
    "कार्ड ब्लॉक करो",
    # form neighbours: filling/submitting a checkout
    # form is the same gated commit.
    "billing address form bhar do",
    "emi form submit karo",
    "card details form me dalo",
    # messaging neighbours: a send stays a send.
    "gift message mom ko bhejo",
    "cashback ka screenshot mom ko bhejo",
])
def test_round8_shopping_is_gated_operator_work(text):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.consequential is True, (text, p.slots)


@pytest.mark.parametrize("text", [
    "mummy boli cashback claim karo",
    "cashback claim kar diya tha",
    "points redeem karu ya nahi soch raha hu",
    "emi me badlu ya nahi",
    "gift wrap kitne ka hai",
    "refund jaldi kab aayega",
    "abhi tip mat jodo",
    "card block mat karo",
    "wallet unfreeze kar diya tha",
    "tai mhanali points redeem kar",
    "cashback kitna milega",
    "points kitne hai mere",
    "exchange me kitna milega purane phone ka",
    "warranty register karu ya nahi soch raha hu",
    "price alert hata diya tha",
    "deal alert laga hai kya",
    "bhai bola card block kar do",
    "card block kar diya tha",
    "gstin badal diya tha",
    "donation mat jodo bill me",
    "express delivery kitne ki hai",
    "replacement kab aayega",
    "billing address kya hai mera",
    "auto pay ki date kab hai",
    "wallet close karu ya nahi soch raha hu",
    "कैशबैक क्लेम कर दिया था",
    "अभी कार्ड ब्लॉक मत करो",
    "ताई म्हणाली पॉइंट्स रिडीम कर",
    "कैशबैक कितना मिलेगा",
])
def test_reported_question_round8_inert(text):
    p = parse(text)
    assert p.intent != "operator_task" or \
        p.consequential is False, (text, p.intent, p.slots)
    assert p.consequential is False, (text, p.slots)
    assert p.intent != "toggle_set", (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "cashback mile tabhi le lo",
    "points se sasta pade tabhi redeem karo",
    "emi bina interest ho tabhi lagao",
    "gift wrap free ho tabhi lagao",
    "express delivery kal mile tabhi upgrade karo",
    "exchange me size 10 mile tabhi exchange karo",
    "jo cashback zyada de woh offer lagao",
    "jo points zyada de woh offer lagao",
    "tip tabhi jodo jab delivery time par ho",
    "donation tabhi jodo jab total round ho",
    "purana phone exchange tabhi karo jab 2000 mile",
    "price protection mile tabhi claim karo",
    "redeem points only if price drops",
    "convert to EMI only if no interest",
    "claim cashback only if it is above 100",
    "exchange the old phone only if discount is 2000",
    "cashback milala tarach ghe",
    "emi var vyaj nasel tarach lava",
    "जो कैशबैक ज़्यादा दे वही ऑफर लगाओ",
    "ईएमआई बिना इंटरेस्ट हो तभी लगाओ",
    "checkout pe jao lekin tip mat jodo",
    "cart dekho lekin points redeem mat karo",
])
def test_conditional_round8_keeps_its_condition(text):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.slots.get("constraints"), (text, p.intent, p.slots)
    assert p.consequential is True, (text, p.slots)


# -- autonomy floor ---------------------------------------------------

@pytest.mark.parametrize("label,kind", [
    ("Unfreeze wallet", "payment"),
    ("Close wallet", "payment"),
    ("Claim cashback", "payment"),
    ("Redeem points", "payment"),
    ("Redeem coins", "payment"),
    ("Convert to EMI", "payment"),
    ("Exchange old phone", "payment"),
    ("Trade in phone", "payment"),
    ("Register warranty", "payment"),
    ("Hide price", "payment"),
    ("Add gift wrap", "payment"),
    ("Remove gift wrap", "payment"),
    ("Refund to source", "payment"),
    ("Expedite refund", "payment"),
    ("Cancel restock alert", "payment"),
    ("Remove price alert", "delete"),
    ("Skip next delivery", "payment"),
    ("Split payment", "payment"),
    ("Switch to prepaid", "payment"),
    ("Round up donation", "payment"),
    ("Add tip", "payment"),
    ("Upgrade to express delivery", "payment"),
    ("Request replacement", "payment"),
    ("Claim price protection", "payment"),
    ("Price match", "payment"),
    ("Apply scratch card", "payment"),
    ("Block card", "payment"),
    ("Unblock card", "payment"),
    ("Activate card", "payment"),
    ("Link bank account", "payment"),
    ("Enable international transactions", "payment"),
    ("Set spending limit", "payment"),
    ("Change auto-pay date", "payment"),
    ("Increase auto-pay limit", "payment"),
    ("Skip auto-pay", "payment"),
    ("Set billing address", "payment"),
    ("Edit GSTIN", "payment"),
    ("Remove GSTIN", "delete"),
    ("Set deal alert", "payment"),
    ("Pay remaining balance", "payment"),
    ("Retry payment", "payment"),
    ("Change payment method", "payment"),
])
def test_round8_money_floor(label, kind):
    goal = f"operator-step:click {label}"
    assert hard_floor_kind("browser", goal) == kind, goal


@pytest.mark.parametrize("goal,kind", [
    ("operator:wallet unfreeze karo", "payment"),
    ("operator:cashback claim karo", "payment"),
    ("operator:points redeem karo", "payment"),
    ("operator:emi me badal do", "payment"),
    ("operator:juna phone exchange kara", "payment"),
    ("operator:gift wrap lagao", "payment"),
    ("operator:price alert hatao", "delete"),
    ("operator:card block karo", "payment"),
    ("operator:tip jodo", "payment"),
    ("operator:replacement mangwao", "payment"),
    ("operator:deal alert lagao", "payment"),
    ("operator:refund source account me bhejo", "payment"),
])
def test_round8_operator_goal_floor(goal, kind):
    assert hard_floor_kind("browser", goal) == kind, goal


@pytest.mark.parametrize("goal", [
    "operator-step:click Cashback history",
    "operator-step:click Points balance",
    "operator-step:click EMI details",
    "operator-step:click Exchange offers",
    "operator-step:click Warranty registration status",
    "operator-step:click Gift wrap options",
    "operator-step:click Refund timeline",
    "operator-step:click Price alert settings",
    "operator-step:click Card details",
    "operator-step:click International transactions",
    "operator-step:click Spending limit details",
    "operator-step:click Billing address",
    "operator-step:click GSTIN details",
    "operator-step:click Deal alerts",
    "operator-step:click Payment methods",
    "operator:track order 123",
])
def test_readonly_round8_not_floored(goal):
    assert hard_floor_kind("browser", goal) is None, goal


def test_standing_rule_binds_cashback_amount_method():
    profile = Profile()
    profile.set_level("shopping_payments", AutonomyLevel.FREE)
    profile.standing_rules = [StandingRule(
        toggle="shopping_payments",
        action_pattern="operator:claim cashback 100 wallet",
        cap=100)]
    gate = ProfileGate(profile)
    assert gate.check(
        "shopping_payments",
        "operator:claim cashback 100 wallet",
        amount=100).allowed is True
    for changed, amount in (
            ("operator:claim cashback 100 bank", 100),
            ("operator:claim cashback 500 wallet", 500),
            ("operator:redeem points 100 wallet", 100)):
        d = ProfileGate(profile).check(
            "shopping_payments", changed, amount=amount)
        assert d.allowed is False and d.needs_approval is True, changed


# -- labels -----------------------------------------------------------

@pytest.mark.parametrize("label", [
    "Unfreeze wallet", "Close wallet", "Claim cashback",
    "Redeem points", "Redeem coins", "Convert to EMI",
    "Exchange old phone", "Trade in phone",
    "Register warranty", "Hide price", "Add gift wrap",
    "Remove gift wrap", "Refund to source",
    "Expedite refund", "Cancel restock alert",
    "Remove price alert", "Skip next delivery",
    "Split payment", "Switch to prepaid",
    "Round up donation", "Add tip",
    "Upgrade to express delivery", "Request replacement",
    "Claim price protection", "Price match",
    "Apply scratch card", "Block card", "Unblock card",
    "Activate card", "Link bank account",
    "Enable international transactions",
    "Set spending limit", "Change auto-pay date",
    "Increase auto-pay limit", "Skip auto-pay",
    "Set billing address", "Edit GSTIN", "Remove GSTIN",
    "Set deal alert", "Pay remaining balance",
    "Retry payment", "Change payment method",
])
def test_round8_purchase_cta(label):
    assert is_purchase_cta(label) is True, label
    assert is_consequential_label(label) is True, label


@pytest.mark.parametrize("label", [
    "Cashback history", "Points balance", "EMI details",
    "Exchange offers", "Warranty registration status",
    "Gift wrap options", "Refund timeline",
    "Price alert settings", "Card details",
    "International transactions", "Spending limit details",
    "Billing address", "GSTIN details", "Deal alerts",
    "Payment methods",
])
def test_round8_readonly_labels(label):
    assert is_purchase_cta(label) is False, label
    assert is_consequential_label(label) is False, label


# -- executor verify: round8 read-backs -------------------------------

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
    ("Unfreeze wallet", "Wallet could not be unfrozen"),
    ("Close wallet", "Wallet could not be closed"),
    ("Claim cashback", "Cashback claim rejected"),
    ("Redeem points", "Points could not be redeemed"),
    ("Convert to EMI", "EMI conversion failed"),
    ("Exchange old phone", "Exchange could not be applied"),
    ("Register warranty", "Warranty registration failed"),
    ("Add gift wrap", "Gift wrap could not be added"),
    ("Refund to source", "Refund to source failed"),
    ("Remove price alert", "Price alert could not be removed"),
    ("Skip next delivery", "Delivery could not be skipped"),
    ("Split payment", "Split payment failed"),
    ("Switch to prepaid", "Could not switch to prepaid"),
    ("Add tip", "Tip could not be added"),
    ("Upgrade to express delivery", "Express upgrade failed"),
    ("Request replacement", "Replacement request rejected"),
    ("Claim price protection",
     "Price protection claim rejected"),
    ("Block card", "Card could not be blocked"),
    ("Link bank account", "Bank account could not be linked"),
    ("Set billing address", "Billing address could not be saved"),
    ("Remove GSTIN", "GSTIN could not be removed"),
    ("Set deal alert", "Deal alert could not be set"),
    ("Redeem points 500", "200 points redeemed"),
    ("Claim cashback ₹100", "Cashback of ₹20 credited"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. Gift wrap added ₹30"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. Tip added ₹20"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. Donation added ₹10"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. Points redeemed"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. Cashback claimed"),
    ("Pay now", "Payment successful. EMI plan created"),
    ("Apply Coupon",
     "Coupon applied. Total ₹449. Gift wrap added ₹30"),
    ("Claim cashback",
     "Cashback credited. Enter OTP to confirm"),
])
def test_round8_failure_readback_is_failure(target, after_text):
    assert verify(RoutineStep("click", target), after_text) is False, \
        (target, after_text)


@pytest.mark.parametrize("target,after_text", [
    ("Unfreeze wallet", "Wallet unfrozen"),
    ("Close wallet", "Wallet account closed"),
    ("Claim cashback", "Cashback of ₹100 credited"),
    ("Redeem points", "500 points redeemed"),
    ("Convert to EMI", "Converted to EMI, ₹99/month"),
    ("Exchange old phone",
     "Exchange discount of ₹2000 applied"),
    ("Register warranty", "Warranty registered"),
    ("Add gift wrap", "Gift wrap added"),
    ("Refund to source", "Refund will go to source account"),
    ("Remove price alert", "Price alert removed"),
    ("Skip next delivery", "Next delivery skipped"),
    ("Split payment", "Payment split between card and wallet"),
    ("Switch to prepaid", "Switched to prepaid"),
    ("Add tip", "Tip of ₹20 added"),
    ("Upgrade to express delivery",
     "Upgraded to express delivery"),
    ("Request replacement", "Replacement requested"),
    ("Claim price protection", "Price protection claim filed"),
    ("Block card", "Card blocked"),
    ("Link bank account", "Bank account linked"),
    ("Set billing address", "Billing address saved"),
    ("Remove GSTIN", "GSTIN removed"),
    ("Set deal alert", "Deal alert set"),
    ("Add to Cart", "Added to cart: Blue Shoes size 9, total ₹499"),
])
def test_round8_success_readback_passes(target, after_text):
    assert verify(RoutineStep("click", target), after_text) is True, \
        (target, after_text)


def test_wrong_billing_expect_never_passes():
    step = RoutineStep("click", "Set billing address",
                       expect="Billing address Home")
    assert verify(
        step, "Billing address saved: Office") is False


def test_otp_expect_never_passes_round8():
    step = RoutineStep("click", "Claim cashback",
                       expect="Cashback credited")
    assert verify(
        step, "Cashback credited. Enter OTP to confirm") is False


# -- dialogs never click the round8 commit ----------------------------

@pytest.mark.parametrize("title,texts,buttons,goal,commit", [
    ("Cashback", ["Claim cashback ₹100?"],
     ["Claim cashback", "Cancel"], "offers dekho",
     "claim cashback"),
    ("EMI", ["Convert to EMI ₹99/month?"],
     ["Convert to EMI", "No thanks"], "shoes dekho",
     "convert to emi"),
    ("Gift wrap", ["Add gift wrap for ₹30?"],
     ["Add gift wrap", "No thanks"], "shoes dekho",
     "add gift wrap"),
    ("Tip", ["Add tip ₹20?"],
     ["Add tip", "No thanks"], "cart dekho", "add tip"),
    ("Points", ["Redeem 500 points?"],
     ["Redeem points", "Cancel"], "cart dekho",
     "redeem points"),
    ("Exchange", ["Exchange old phone for ₹2000?"],
     ["Apply exchange", "Cancel"], "phone dekho",
     "apply exchange"),
    ("Express", ["Upgrade to express for ₹99?"],
     ["Upgrade express", "No thanks"], "shoes dekho",
     "upgrade express"),
    ("Card", ["Block your card?"],
     ["Block card", "Cancel"], "card dekho", "block card"),
    ("Donation", ["Round up ₹10 for donation?"],
     ["Add donation", "No thanks"], "cart dekho",
     "add donation"),
    ("Alert", ["Set deal alert?"],
     ["Set deal alert", "Cancel"], "shoes dekho",
     "set deal alert"),
    ("Wallet", ["Close wallet account?"],
     ["Close wallet", "Cancel"], "wallet dekho",
     "close wallet"),
    ("Prepaid", ["Switch COD to prepaid and pay now?"],
     ["Switch to prepaid", "Cancel"], "order dekho",
     "switch to prepaid"),
])
def test_dialog_never_clicks_round8_commit(
        title, texts, buttons, goal, commit):
    d = classify_dialog(
        DialogSnapshot(title=title, texts=texts, buttons=buttons),
        goal=goal)
    assert not (d.action == "click" and d.button == commit), \
        (title, d)
