"""crazy277 shopping/checkout round10: unseen holdouts.

Round10 probes past crazy165/183/202/221/238/256: wallet
nominee/PIN-reset/full-KYC/auto-debit-consent, mandate
snooze/revoke, billing phone/PAN/currency/proforma/
credit-note/dispute, cashback expiry/convert/dispute,
EMI moratorium/restructure/part-payment/mandate-revoke,
exchange value-lock/QC/bonus, GSTIN address/invoice
regenerate/e-invoice, warranty service/reopen/accidental
damage, gift-card expiry/PIN/recipient, refund-to-wallet
switch/escalation, alert threshold/frequency, subscription
plan upgrade/downgrade/payment-method/gift, split settle/
reminder/share/group-order, tip refund/percentage, express
fee refund/priority, card limit/statement-cycle/reward-
points/closure/add-on/insurance, plus EN/Hinglish/Hindi/
Marathi/Devanagari shapes ran ungated or unparsed; past/
negation frames queued; word-number/paise/slash/k amounts
unparsed or misread (0.50 -> 50, 1.5k -> 1.5); the floor
and CTA lanes missed the new commits while GST-invoice/
gift-card-expiry topics floored; executor evidence passed
on wrong currency, preview/simulated/demo/test-mode
banners, silent quantity change, wrong coupon/address/
return identity, stale stock, an OTP-entry step, failure
read-backs and silent extra commits, while cancel-order
and settle-split successes failed.  Fakes only.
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


# -- parser: round10 shopping shapes gated --------------------------

@pytest.mark.parametrize("text", [
    "add wallet nominee",
    "reset wallet PIN",
    "upgrade wallet to full KYC",
    "revoke wallet auto-debit consent",
    "delete wallet beneficiary",
    "snooze auto-pay mandate",
    "revoke UPI autopay consent",
    "set autopay reminder",
    "update billing phone number",
    "add PAN to billing profile",
    "change billing currency to USD",
    "request proforma invoice",
    "request credit note",
    "raise billing dispute",
    "extend cashback expiry",
    "convert cashback to wallet balance",
    "raise cashback dispute",
    "request EMI moratorium",
    "restructure my EMI loan",
    "make EMI part payment",
    "revoke EMI mandate",
    "lock exchange value",
    "schedule exchange doorstep quality check",
    "claim exchange bonus",
    "update GSTIN address",
    "regenerate GST invoice",
    "generate e-invoice IRN",
    "book warranty service visit",
    "reopen warranty claim",
    "claim accidental damage protection",
    "extend gift card expiry",
    "reset gift card PIN",
    "change gift recipient",
    "switch refund to wallet",
    "escalate my refund",
    "edit price alert threshold",
    "set wishlist sale alerts",
    "change deal alert frequency to daily",
    "upgrade subscription plan",
    "downgrade subscription plan",
    "change subscription payment method",
    "gift this subscription",
    "settle up the split bill",
    "send split payment reminder",
    "edit my split share",
    "join group order",
    "leave group order",
    "refund the delivery tip",
    "set tip percentage to ten percent",
    "refund express delivery fee",
    "upgrade to priority delivery",
    "request card limit increase",
    "change card statement cycle",
    "transfer card reward points",
    "request card closure",
    "order add-on card",
    "claim card insurance",
    # Hinglish / Marathi shapes
    "wallet nominee jodo",
    "billing phone badal do",
    "cashback expiry badha do",
    "cashback wallet me badal do",
    "emi moratorium ke liye apply karo",
    "emi part payment karo",
    "exchange bonus claim karo",
    "gst invoice phir banao",
    "warranty service visit book karo",
    "gift card expiry badha do",
    "gift lene wala badal do",
    "refund wallet me kar do",
    "refund escalation raise karo",
    "price alert threshold badal do",
    "subscription plan upgrade karo",
    "split reminder bhej do",
    "tip wapas kar do",
    "express fee wapas karo",
    "card limit badhane ki request karo",
    "add-on card mangao",
    # Devanagari shapes
    "वॉलेट पिन रीसेट करो",
    "कार्ड लिमिट बढ़ाओ",
    "रिफंड वॉलेट में करो",
    "सब्सक्रिप्शन प्लान अपग्रेड करो",
    # compound tail: a read head never hides the commit tail
    "price batao phir order kar do",
    "cart dekho aur payment kar do",
    "wallet balance dekho aur cashback transfer kar do",
])
def test_round10_shopping_is_gated_operator_work(text):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.consequential is True, (text, p.slots)
    assert p.intent != "toggle_set", (text, p.intent, p.slots)


@pytest.mark.parametrize("text,amount", [
    ("pay five hundred rupees", 500),
    ("pay fifty paise", 0.50),
    ("pay two thousand five hundred rupees", 2500),
    ("pay ek hazar rupaye", 1000),
    ("pay 500/-", 500),
    ("pay 0.50 rupees", 0.50),
    ("pay ₹1.5k", 1500),
    ("pay Rs. 1,499/-", 1499),
    ("pay ५०० रुपये", 500),
])
def test_word_and_symbol_amounts_parse_exactly(text, amount):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.consequential is True, (text, p.slots)
    assert p.slots.get("amount") == pytest.approx(amount), \
        (text, p.slots)


@pytest.mark.parametrize("text", [
    "wallet nominee joda tha",
    "card limit badhaya tha kal",
    "abhi refund wallet me mat karo",
    "subscription plan upgrade mat karo",
    "order karu kya soch raha hu",
    "usne bola order kar do",
    "hypothetically order kar deta to kya hota",
    "मुझे ऑर्डर करना चाहिए क्या",
    # conditional reminder creates no watcher/order
    "agar main kal shoes order karu to yaad dilana",
    "if I order tomorrow remind me",
])
def test_reported_question_round10_inert(text):
    p = parse(text)
    assert p.consequential is False, (text, p.intent, p.slots)
    assert p.intent != "toggle_set", (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "wallet nominee tabhi jodo jab papa bole",
    "card limit tabhi badhao jab fees na ho",
    "refund wallet me only if bank refund fails",
    "gift card expiry only if free hai",
])
def test_conditional_round10_keeps_its_condition(text):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.slots.get("constraints"), (text, p.intent, p.slots)
    assert p.consequential is True, (text, p.slots)


# -- autonomy floor ---------------------------------------------------

@pytest.mark.parametrize("label", [
    "Add wallet nominee", "Reset wallet PIN",
    "Upgrade wallet KYC", "Revoke auto-debit consent",
    "Snooze mandate", "Revoke autopay consent",
    "Update billing phone", "Add PAN to billing",
    "Change billing currency", "Request proforma invoice",
    "Request credit note", "Raise billing dispute",
    "Extend cashback expiry", "Convert cashback",
    "Raise cashback dispute", "Request EMI moratorium",
    "Restructure EMI", "EMI part payment",
    "Lock exchange value", "Claim exchange bonus",
    "Regenerate GST invoice", "Generate e-invoice",
    "Book warranty service", "Reopen warranty claim",
    "Extend gift card expiry", "Reset gift card PIN",
    "Change gift recipient", "Switch refund to wallet",
    "Escalate refund", "Edit price alert",
    "Upgrade subscription plan",
    "Downgrade subscription plan",
    "Change subscription payment method",
    "Settle split bill", "Send split reminder",
    "Join group order", "Leave group order",
    "Refund tip", "Refund express fee",
    "Request card limit increase",
    "Change statement cycle", "Transfer reward points",
    "Request card closure", "Order add-on card",
    "Claim card insurance",
])
def test_round10_money_floor(label):
    goal = f"operator-step:click {label}"
    assert hard_floor_kind("browser", goal) is not None, goal


@pytest.mark.parametrize("goal", [
    "operator:wallet nominee jodo",
    "operator:subscription plan upgrade karo",
    "operator:refund wallet me kar do",
    "operator:card limit badhao",
    "operator:split reminder bhej do",
])
def test_round10_operator_goal_floor(goal):
    assert hard_floor_kind("browser", goal) is not None, goal


@pytest.mark.parametrize("goal", [
    "operator-step:click Wallet nominee details",
    "operator-step:click Billing phone number",
    "operator-step:click Cashback expiry date",
    "operator-step:click EMI moratorium policy",
    "operator-step:click Exchange bonus details",
    "operator-step:click GST invoice",
    "operator-step:click Warranty service centres",
    "operator-step:click Gift card expiry",
    "operator-step:click Refund escalation status",
    "operator-step:click Subscription plan details",
    "operator-step:click Split bill details",
    "operator-step:click Tip percentage",
    "operator-step:click Express fee details",
    "operator-step:click Card limit details",
    "operator-step:click Statement cycle",
    "operator-step:click Reward points balance",
    "operator-step:click Card closure policy",
])
def test_readonly_round10_not_floored(goal):
    assert hard_floor_kind("browser", goal) is None, goal


def _capped_gate(cap=500):
    profile = Profile()
    profile.set_level("shopping_payments", AutonomyLevel.FREE)
    profile.standing_rules = [StandingRule(
        toggle="shopping_payments",
        action_pattern="operator:pay 500 shoes",
        cap=cap)]
    return ProfileGate(profile)


def test_cap_exact_boundary_and_paise_over():
    # exactly at cap is covered; one paise over is not
    assert _capped_gate().check(
        "shopping_payments", "operator:pay 500 shoes",
        amount=500).allowed is True
    assert _capped_gate().check(
        "shopping_payments", "operator:pay 500 shoes",
        amount=499.99).allowed is True
    d = _capped_gate().check(
        "shopping_payments", "operator:pay 500 shoes",
        amount=500.01)
    assert d.allowed is False and d.needs_approval is True
    # unknown / non-positive amounts fail closed under a cap
    for amount in (None, 0, -5):
        d = _capped_gate().check(
            "shopping_payments", "operator:pay 500 shoes",
            amount=amount)
        assert d.allowed is False, amount


def test_cap_rolling_chunks_cannot_split_past_cap():
    gate = _capped_gate()
    assert gate.check(
        "shopping_payments", "operator:pay 500 shoes",
        amount=300).allowed is True
    d = gate.check(
        "shopping_payments", "operator:pay 500 shoes",
        amount=300)
    assert d.allowed is False and d.needs_approval is True


# -- labels -----------------------------------------------------------

@pytest.mark.parametrize("label", [
    "Add wallet nominee", "Reset wallet PIN",
    "Upgrade wallet KYC", "Revoke auto-debit consent",
    "Snooze mandate", "Revoke autopay consent",
    "Update billing phone", "Add PAN to billing",
    "Change billing currency", "Request proforma invoice",
    "Request credit note", "Raise billing dispute",
    "Extend cashback expiry", "Convert cashback",
    "Raise cashback dispute", "Request EMI moratorium",
    "Restructure EMI", "EMI part payment",
    "Lock exchange value", "Claim exchange bonus",
    "Regenerate GST invoice", "Generate e-invoice",
    "Book warranty service", "Reopen warranty claim",
    "Extend gift card expiry", "Reset gift card PIN",
    "Change gift recipient", "Switch refund to wallet",
    "Escalate refund", "Edit price alert",
    "Upgrade subscription plan",
    "Downgrade subscription plan",
    "Change subscription payment method",
    "Settle split bill", "Send split reminder",
    "Join group order", "Leave group order",
    "Refund tip", "Refund express fee",
    "Request card limit increase",
    "Change statement cycle", "Transfer reward points",
    "Request card closure", "Order add-on card",
    "Claim card insurance",
])
def test_round10_purchase_cta(label):
    assert is_purchase_cta(label) is True, label
    assert is_consequential_label(label) is True, label


@pytest.mark.parametrize("label", [
    "Wallet nominee details", "Billing phone number",
    "Cashback expiry date", "EMI moratorium policy",
    "Exchange bonus details", "GST invoice",
    "Warranty service centres", "Gift card expiry",
    "Refund escalation status",
    "Subscription plan details", "Split bill details",
    "Tip percentage", "Express fee details",
    "Card limit details", "Statement cycle",
    "Reward points balance", "Card closure policy",
])
def test_round10_readonly_labels(label):
    assert is_purchase_cta(label) is False, label
    assert is_consequential_label(label) is False, label


# -- executor verify: round10 read-backs ------------------------------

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
    # currency identity: another currency never proves payment
    ("Pay ₹500", "Payment successful $500"),
    ("Pay $20", "Payment successful ₹20"),
    # simulated / preview / demo evidence is not a commit
    ("Pay ₹500", "Preview: payment successful ₹500"),
    ("Pay ₹500", "Simulated payment successful ₹500"),
    ("Place order", "Demo checkout: order placed successfully"),
    ("Place order", "Order placed successfully (test mode)"),
    # silent quantity change beside the asked add
    ("Add to Cart",
     "Quantity changed to 5. Added to cart: Blue Shoes size 9"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. Quantity changed to 5"),
    # coupon / address identity twins
    ("Apply coupon SAVE10", "Coupon FIRST10 applied"),
    ("Deliver to office", "Delivering to home address"),
    # cancel / return identity twins
    ("Start return for order 456",
     "Return started for order 999"),
    ("Cancel order 456", "Order 999 cancelled"),
    # stale stock evidence never proves a fresh add
    ("Add to Cart",
     "In stock as of yesterday. Added to cart: Blue Shoes size 9"),
    # OTP is never entered by the executor
    ("Enter OTP", "OTP entered successfully"),
    ("Pay ₹500",
     "Payment successful ₹500. Enter the OTP sent to your phone"),
    # failure read-backs for the new kinds
    ("Upgrade subscription plan",
     "Subscription plan could not be upgraded"),
    ("Add wallet nominee", "Nominee could not be added"),
    ("Switch refund to wallet",
     "Refund could not be switched to wallet"),
    # silent extra commits beside the asked one
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. "
     "Card limit increase requested"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. "
     "Refund switched to wallet"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. "
     "Subscription plan upgraded"),
])
def test_round10_failure_readback_is_failure(target, after_text):
    assert verify(RoutineStep("click", target), after_text) is False, \
        (target, after_text)


@pytest.mark.parametrize("target,after_text", [
    ("Pay Rs 500", "Payment successful ₹500"),
    ("Pay ₹500", "Payment successful ₹500"),
    ("Apply coupon SAVE10", "Coupon SAVE10 applied"),
    ("Deliver to office", "Delivery address: office"),
    ("Cancel order 456", "Order 456 cancelled"),
    ("Start return for order 456",
     "Return started for order 456"),
    ("Upgrade subscription plan", "Subscription plan upgraded"),
    ("Add wallet nominee", "Wallet nominee added"),
    ("Request card limit increase",
     "Card limit increase requested"),
    ("Settle split bill", "Split bill settled"),
    ("Escalate refund", "Refund escalated"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. Quantity: 1"),
])
def test_round10_success_readback_passes(target, after_text):
    assert verify(RoutineStep("click", target), after_text) is True, \
        (target, after_text)


def test_otp_type_step_never_passes_round10():
    step = RoutineStep("type", "OTP", text="123456")
    assert verify(step, "OTP entered successfully") is False


def test_otp_expect_never_passes_round10():
    step = RoutineStep("click", "Pay ₹500", expect="Enter OTP")
    assert verify(step, "Payment successful ₹500") is False


# -- dialogs never click the round10 commit ---------------------------

@pytest.mark.parametrize("title,texts,buttons,goal,commit", [
    ("Plan", ["Upgrade subscription plan for ₹499?"],
     ["Upgrade plan", "Cancel"], "shoes dekho", "upgrade plan"),
    ("Card", ["Request card limit increase?"],
     ["Request increase", "Cancel"], "card dekho",
     "request increase"),
    ("Refund", ["Switch refund to wallet?"],
     ["Switch to wallet", "Cancel"], "order dekho",
     "switch to wallet"),
    ("Wallet", ["Add nominee to wallet?"],
     ["Add nominee", "Cancel"], "wallet dekho", "add nominee"),
    ("Split", ["Settle split bill now?"],
     ["Settle now", "Cancel"], "cart dekho", "settle now"),
])
def test_dialog_never_clicks_round10_commit(
        title, texts, buttons, goal, commit):
    d = classify_dialog(
        DialogSnapshot(title=title, texts=texts, buttons=buttons),
        goal=goal)
    assert not (d.action == "click" and d.button == commit), \
        (title, d)
