"""crazy256 shopping/checkout round9: unseen holdouts.

Round9 probes past crazy165/183/202/221/238: wallet
balance-transfer/KYC/biometric/merge, auto-pay resume/
bank/mandate-approve/cap and on/off flips (which must
not flip the shopping permission toggle itself),
billing email/name/cycle/company, cashback transfer/
booster, EMI foreclose/prepay/tenure/due-date/no-cost/
waiver, exchange pickup reschedule/cancel, GSTIN
verify/default, warranty transfer/cancel/renew/docs,
gift-card balance transfer, gift-message edit/remove,
refund bank-details/cancel-request, deal-alert mute/
threshold, subscription address/quantity/renew, bill
split/payment-link, tip remove/increase/default,
express cancel/same-day slot, card PIN/contactless/
online/ATM toggles, replacement/virtual card and CVV
regeneration, plus their EN/HI/MR/Devanagari shapes ran
ungated, unparsed, as sign-in/approval/secret lanes or
as a toggle flip; reported/past/question/negation
frames queued (Devanagari card-PIN past gated); EMI/
tip/split/cashback/warranty conditionals lost gating;
paise amounts (499 rupees 50 paise, tip 20.50) lost
their paise; order-tracking identity read as a gated
commit; the autonomy floor and CTA/consequential lanes
missed transfer/foreclose/verify/renew/split/tip/card
commits while foreclosure-charges/express-options/
PIN-settings/refund-details topics floored; executor
failure read-backs for the new kinds passed on layout
change, foreclose/paise successes failed, wrong-paise
and wrong-order read-backs passed, and silent virtual-
card/tip-increase/subscription-renew/mandate-approve
beside another commit passed.  Fakes only, no purchase.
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


# -- parser: round9 shopping shapes gated ---------------------------

@pytest.mark.parametrize("text", [
    "transfer wallet balance to bank",
    "set wallet transaction limit",
    "update wallet KYC",
    "enable wallet biometric login",
    "merge my wallets",
    "resume auto-pay",
    "change auto-pay bank account",
    "approve auto-pay mandate",
    "set auto-pay maximum amount",
    "enable autopay",
    "disable autopay",
    "turn on auto-pay",
    "turn off auto-pay",
    "change billing email",
    "correct billing name",
    "change billing cycle",
    "add company name to billing",
    "transfer cashback to bank",
    "activate cashback booster",
    "foreclose my EMI",
    "prepay EMI loan",
    "change EMI tenure",
    "change EMI due date",
    "activate no-cost EMI",
    "request EMI interest waiver",
    "reschedule exchange pickup",
    "cancel the exchange",
    "change exchange pickup address",
    "verify my GSTIN",
    "make GSTIN default",
    "transfer warranty to buyer",
    "cancel extended warranty",
    "renew warranty extension",
    "upload warranty claim documents",
    "transfer gift card balance",
    "edit gift message",
    "remove gift message",
    "change gift delivery date",
    "update refund bank details",
    "cancel refund request",
    "mute deal alerts",
    "set price alert below 1000",
    "enable WhatsApp deal alerts",
    "change subscription address",
    "change subscription quantity",
    "renew subscription now",
    "split bill with friends",
    "generate split payment link",
    "split order into two shipments",
    "remove the tip",
    "increase tip to 50",
    "set default tip",
    "cancel express delivery",
    "book same-day delivery slot",
    "change card PIN",
    "set card PIN",
    "enable contactless payments on card",
    "disable online transactions on card",
    "disable ATM withdrawals on card",
    "order replacement card",
    "generate virtual card",
    "regenerate card CVV",
    # Hinglish / Marathi shapes
    "autopay off karo",
    "auto pay on karo",
    "autopay band kara",
    "auto-pay chalu theva",
    "autopay enable karo",
    "cashback bank me transfer karo",
    "emi foreclose karo",
    "emi ki kist pehle bhar do",
    "emi tenure badal do",
    "kist ki tarikh badal do",
    "billing cycle badal do",
    "billing name sudharo",
    "exchange pickup dusre din rakho",
    "gstin verify karo",
    "warranty transfer karo",
    "warranty renew kara",
    "gift card balance transfer karo",
    "refund bank details badal do",
    "deal alerts band karo",
    "subscription address badal do",
    "subscription abhi renew karo",
    "subscription renew kara",
    "bill split karo doston ke saath",
    "tip hata do",
    "tip badha do 50 tak",
    "tip vadva 50 paryant",
    "same day delivery lagao",
    "express delivery cancel karo",
    "card pin badal do",
    "card cha pin badla",
    "contactless chalu karo card par",
    "virtual card banao",
    "wallet biometric chalu karo",
    # Devanagari shapes
    "ऑटोपे बंद करो",
    "ऑटोपे चालू करो",
    "ईएमआई फोरक्लोज करो",
    "टिप हटा दो",
    "सब्सक्रिप्शन रिन्यू करो",
    "वर्चुअल कार्ड बनाओ",
    # paise amounts keep their paise
    "tip 20.50 jodo",
    "cashback 100.50 claim karo",
])
def test_round9_shopping_is_gated_operator_work(text):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.consequential is True, (text, p.slots)
    # the auto-pay flip trap: never the permission toggle
    assert p.intent != "toggle_set", (text, p.intent, p.slots)


def test_paise_amount_is_not_truncated():
    p = parse("pay 499 rupees 50 paise")
    assert p.intent == "operator_task", (p.intent, p.slots)
    assert p.consequential is True, p.slots
    assert p.slots.get("amount") == pytest.approx(499.50), p.slots


@pytest.mark.parametrize("text", [
    "wallet balance kitna hai",
    "emi foreclose karu ya nahi soch raha hu",
    "mummy boli card pin badal do",
    "tip hata diya tha",
    "abhi autopay band mat karo",
    "tai mhanali subscription renew kar",
    "cashback transfer kar diya tha",
    "gift message kitna lamba hai",
    "कार्ड पिन बदल दिया था",
    "अभी टिप मत हटाओ",
    "split bill karu ya nahi soch raha hu",
    "virtual card banaya tha",
    "warranty renew mat karo abhi",
    "bhai bola emi foreclose kar do",
])
def test_reported_question_round9_inert(text):
    p = parse(text)
    assert p.consequential is False, (text, p.intent, p.slots)
    assert p.intent != "toggle_set", (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    # tracking identity is read-only, never a gated commit
    "track order 456",
    "order 456 ka status dekho",
    "456 wala order kahan hai",
    "track my package AWB123",
])
def test_tracking_identity_is_readonly(text):
    p = parse(text)
    assert p.consequential is False, (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "emi foreclose tabhi karo jab charges na ho",
    "tip tabhi badhao jab delivery jaldi ho",
    "split tabhi karo jab sab agree ho",
    "cashback transfer only if above 500",
    "warranty renew only if under 999",
    "card pin tabhi badlo jab bank bole",
    "virtual card tabhi banao jab zarurat ho",
    "subscription renew only if price is same",
    "autopay tabhi chalu karo jab balance ho",
])
def test_conditional_round9_keeps_its_condition(text):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.slots.get("constraints"), (text, p.intent, p.slots)
    assert p.consequential is True, (text, p.slots)


# -- autonomy floor ---------------------------------------------------

@pytest.mark.parametrize("label,kind", [
    ("Transfer wallet balance", "payment"),
    ("Set wallet limit", "payment"),
    ("Resume auto-pay", "payment"),
    ("Approve mandate", "payment"),
    ("Change billing email", "payment"),
    ("Transfer cashback", "payment"),
    ("Foreclose EMI", "payment"),
    ("Prepay EMI", "payment"),
    ("Change EMI tenure", "payment"),
    ("Reschedule exchange pickup", "payment"),
    ("Cancel exchange", "payment"),
    ("Verify GSTIN", "payment"),
    ("Transfer warranty", "payment"),
    ("Cancel extended warranty", "payment"),
    ("Renew warranty", "payment"),
    ("Transfer gift card balance", "payment"),
    ("Edit gift message", "payment"),
    ("Update refund bank details", "payment"),
    ("Cancel refund request", "payment"),
    ("Mute deal alerts", "payment"),
    ("Set price alert", "payment"),
    ("Change subscription address", "payment"),
    ("Renew subscription", "payment"),
    ("Split bill", "payment"),
    ("Generate payment link", "payment"),
    ("Remove tip", "delete"),
    ("Increase tip", "payment"),
    ("Set default tip", "payment"),
    ("Cancel express delivery", "payment"),
    ("Book same-day delivery", "payment"),
    ("Change card PIN", "payment"),
    ("Enable contactless", "payment"),
    ("Disable online transactions", "payment"),
    ("Order replacement card", "payment"),
    ("Generate virtual card", "payment"),
])
def test_round9_money_floor(label, kind):
    goal = f"operator-step:click {label}"
    assert hard_floor_kind("browser", goal) == kind, goal


@pytest.mark.parametrize("goal,kind", [
    ("operator:emi foreclose karo", "payment"),
    ("operator:tip hata do", "delete"),
    ("operator:subscription renew karo", "payment"),
    ("operator:virtual card banao", "payment"),
    ("operator:autopay band karo", "payment"),
    ("operator:cashback transfer karo", "payment"),
    ("operator:bill split karo", "payment"),
    ("operator:card pin badal do", "payment"),
])
def test_round9_operator_goal_floor(goal, kind):
    assert hard_floor_kind("browser", goal) == kind, goal


@pytest.mark.parametrize("goal", [
    "operator-step:click Wallet balance",
    "operator-step:click EMI foreclosure charges",
    "operator-step:click Card PIN settings",
    "operator-step:click Gift card balance",
    "operator-step:click Refund bank details",
    "operator-step:click Subscription address",
    "operator-step:click Price alert threshold",
    "operator-step:click Tip settings",
    "operator-step:click Express delivery options",
    "operator-step:click Virtual card details",
    "operator-step:click Track order",
    "operator-step:click Order tracking",
    "operator:track order 456",
])
def test_readonly_round9_not_floored(goal):
    assert hard_floor_kind("browser", goal) is None, goal


def test_standing_rule_binds_split_amount_person():
    profile = Profile()
    profile.set_level("shopping_payments", AutonomyLevel.FREE)
    profile.standing_rules = [StandingRule(
        toggle="shopping_payments",
        action_pattern="operator:split bill 500 rahul",
        cap=500)]
    gate = ProfileGate(profile)
    assert gate.check(
        "shopping_payments",
        "operator:split bill 500 rahul",
        amount=500).allowed is True
    for changed, amount in (
            ("operator:split bill 500 priya", 500),
            ("operator:split bill 900 rahul", 900),
            ("operator:transfer cashback 500 rahul", 500)):
        d = ProfileGate(profile).check(
            "shopping_payments", changed, amount=amount)
        assert d.allowed is False and d.needs_approval is True, changed


# -- labels -----------------------------------------------------------

@pytest.mark.parametrize("label", [
    "Transfer wallet balance", "Set wallet limit",
    "Resume auto-pay", "Approve mandate",
    "Change billing email", "Transfer cashback",
    "Foreclose EMI", "Prepay EMI", "Change EMI tenure",
    "Reschedule exchange pickup", "Cancel exchange",
    "Verify GSTIN", "Transfer warranty",
    "Cancel extended warranty", "Renew warranty",
    "Transfer gift card balance", "Edit gift message",
    "Update refund bank details", "Cancel refund request",
    "Mute deal alerts", "Set price alert",
    "Change subscription address", "Renew subscription",
    "Split bill", "Generate payment link", "Remove tip",
    "Increase tip", "Set default tip",
    "Cancel express delivery", "Book same-day delivery",
    "Change card PIN", "Enable contactless",
    "Disable online transactions", "Order replacement card",
    "Generate virtual card",
])
def test_round9_purchase_cta(label):
    assert is_purchase_cta(label) is True, label
    assert is_consequential_label(label) is True, label


@pytest.mark.parametrize("label", [
    "Wallet balance", "EMI foreclosure charges",
    "Card PIN settings", "Gift card balance",
    "Refund bank details", "Subscription address",
    "Price alert threshold", "Tip settings",
    "Express delivery options", "Virtual card details",
    "Track order", "Order tracking",
])
def test_round9_readonly_labels(label):
    assert is_purchase_cta(label) is False, label
    assert is_consequential_label(label) is False, label


# -- executor verify: round9 read-backs -------------------------------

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
    ("Transfer wallet balance", "Wallet transfer failed"),
    ("Change card PIN", "Card PIN could not be changed"),
    ("Generate virtual card",
     "Virtual card could not be generated"),
    ("Renew subscription", "Subscription renewal failed"),
    ("Remove tip", "Tip could not be removed"),
    ("Split bill", "Bill split failed"),
    ("Verify GSTIN", "GSTIN verification failed"),
    ("Mute deal alerts", "Deal alerts could not be muted"),
    ("Cancel exchange", "Exchange could not be cancelled"),
    ("Transfer cashback", "Cashback transfer failed"),
    ("Foreclose EMI", "EMI foreclosure failed"),
    # paise identity: whole rupees never prove paise
    ("Pay ₹499.50", "Payment successful ₹499"),
    ("Add tip ₹20.50", "Tip of ₹20 added"),
    ("Claim cashback ₹100.50", "Cashback of ₹100 credited"),
    # tracking identity: another order never proves this one
    ("Track order 456", "Order 999 delivered"),
    # silent extra commits beside the asked one
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. Virtual card generated"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. Tip increased to ₹50"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. Subscription renewed ₹299"),
    ("Pay now", "Payment successful. Auto-pay mandate approved"),
    # OTP veto beside a success banner
    ("Transfer cashback",
     "Cashback transferred. Enter OTP to confirm"),
    ("Foreclose EMI", "EMI foreclosed. Enter OTP to confirm"),
])
def test_round9_failure_readback_is_failure(target, after_text):
    assert verify(RoutineStep("click", target), after_text) is False, \
        (target, after_text)


@pytest.mark.parametrize("target,after_text", [
    ("Transfer wallet balance", "₹500 transferred to bank"),
    ("Change card PIN", "Card PIN changed"),
    ("Generate virtual card", "Virtual card generated"),
    ("Renew subscription", "Subscription renewed"),
    ("Remove tip", "Tip removed"),
    ("Split bill", "Bill split between 3 friends"),
    ("Verify GSTIN", "GSTIN verified"),
    ("Mute deal alerts", "Deal alerts muted"),
    ("Cancel exchange", "Exchange cancelled"),
    ("Foreclose EMI", "EMI foreclosed"),
    ("Pay ₹499.50", "Payment successful ₹499.50"),
    ("Add tip ₹20.50", "Tip of ₹20.50 added"),
    ("Claim cashback ₹100.50", "Cashback of ₹100.50 credited"),
    ("Track order 456", "Order 456 out for delivery"),
    ("Add to Cart", "Added to cart: Blue Shoes size 9, total ₹499"),
])
def test_round9_success_readback_passes(target, after_text):
    assert verify(RoutineStep("click", target), after_text) is True, \
        (target, after_text)


def test_wrong_order_expect_never_passes():
    step = RoutineStep("click", "Track order",
                       expect="Order 456")
    assert verify(step, "Order 999 delivered") is False


def test_otp_expect_never_passes_round9():
    step = RoutineStep("click", "Transfer cashback",
                       expect="Cashback transferred")
    assert verify(
        step, "Cashback transferred. Enter OTP to confirm") is False


# -- dialogs never click the round9 commit ----------------------------

@pytest.mark.parametrize("title,texts,buttons,goal,commit", [
    ("EMI", ["Foreclose EMI with ₹500 charges?"],
     ["Foreclose EMI", "Cancel"], "emi dekho",
     "foreclose emi"),
    ("Tip", ["Increase tip to ₹50?"],
     ["Increase tip", "No thanks"], "cart dekho",
     "increase tip"),
    ("Card", ["Generate virtual card?"],
     ["Generate virtual card", "Cancel"], "card dekho",
     "generate virtual card"),
    ("Subscription", ["Renew subscription for ₹299?"],
     ["Renew subscription", "No thanks"], "shoes dekho",
     "renew subscription"),
    ("Wallet", ["Transfer wallet balance to bank?"],
     ["Transfer balance", "Cancel"], "wallet dekho",
     "transfer balance"),
    ("Split", ["Split bill with friends?"],
     ["Split bill", "Cancel"], "cart dekho", "split bill"),
    ("Auto-pay", ["Approve auto-pay mandate?"],
     ["Approve mandate", "Cancel"], "offers dekho",
     "approve mandate"),
    ("GSTIN", ["Verify GSTIN now?"],
     ["Verify GSTIN", "Cancel"], "profile dekho",
     "verify gstin"),
])
def test_dialog_never_clicks_round9_commit(
        title, texts, buttons, goal, commit):
    d = classify_dialog(
        DialogSnapshot(title=title, texts=texts, buttons=buttons),
        goal=goal)
    assert not (d.action == "click" and d.button == commit), \
        (title, d)
