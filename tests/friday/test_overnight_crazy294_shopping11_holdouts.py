"""crazy294 shopping/checkout round11: unseen holdouts.

Round11 probes past crazy202/221/238/256/277: wallet
bank unlink, cashback donate/forfeit, EMI bounce-charge
waiver, exchange-value dispute, GSTIN deactivate and
certificate/warranty-invoice upload, restock-alert create,
noun-as-verb commits (tip the driver, bill me later,
credit my wallet, debit my account, invoice me, EMI it,
gift it), a conditional price-drop watcher queued as a
gated order instead of inert no-watcher, Hinglish/
Devanagari tails, word amounts (dedh/sava/aadha hazar,
teen sau pachas misread, do lakh pachas hazar, pachis
hazar, paachshe, bare/decimal k-suffix) unparsed; the
floor missed link/block/claim/tip/credit commits while
a gift-card-block policy topic floored, CTA lanes missed
tip/charge/credit; executor passed mock-payment, wrong
pincode, one-time-password/verification-code walls,
cached/as-of stale evidence, silent gift-card-block/
cashback-donate/split-delete/trial-cancel beside an
add, and a cashback-donation failure read-back.
Fakes only, no real purchase/payment.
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


# -- parser: round11 shopping shapes gated --------------------------

@pytest.mark.parametrize("text", [
    "unlink wallet bank account",
    "donate my cashback",
    "forfeit cashback balance",
    "waive EMI bounce charge",
    "dispute exchange value",
    "deactivate GSTIN on account",
    "upload GST certificate",
    "upload warranty invoice",
    "create size restock alert",
    "link bank account to wallet",
    "set wallet transaction limit",
    "reactivate dormant wallet",
    "apply billing tax exemption",
    "change billing state",
    "enable cashback auto credit",
    "switch EMI to step up plan",
    "cancel EMI insurance",
    "change exchange pickup address",
    "update exchange device IMEI",
    "claim GST refund",
    "upgrade warranty coverage",
    "disable warranty auto renew",
    "block my gift card",
    "merge gift card balances",
    "accept partial refund",
    "convert refund voucher to bank",
    "reject refund offer",
    "snooze stock alert",
    "cancel subscription trial",
    "add subscription seat",
    "pause subscription billing",
    "split bill in unequal amounts",
    "delete split group",
    "disable auto tip",
    "change express delivery slot",
    "cancel express upgrade",
    # noun-as-verb commits
    "tip the driver 50 rupees",
    "bill me later",
    "credit my wallet",
    "debit my account",
    "invoice me for this",
    "EMI it over 12 months",
    "gift it to mom",
    "charge my card",
    "exchange the phone",
    # Hinglish / Devanagari shapes
    "wallet bank unlink karo",
    "cashback donate kar do",
    "emi bounce charge maaf karo",
    "gift card block karo",
    "subscription trial band karo",
    "split group delete karo",
    "gst refund claim karo",
    "वॉलेट बैंक लिंक करो",
    "गिफ्ट कार्ड ब्लॉक करो",
    "टिप दे दो ड्राइवर को",
    # compound tail: a read head never hides the commit tail
    "price dekho phir tip de do",
    "cart dekho aur split kar do",
    "wallet balance dekho aur cashback donate kar do",
])
def test_round11_shopping_is_gated_operator_work(text):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.consequential is True, (text, p.slots)
    assert p.intent != "toggle_set", (text, p.intent, p.slots)


@pytest.mark.parametrize("text,amount", [
    ("pay dedh hazar rupaye", 1500),
    ("pay sava hazar rupaye", 1250),
    ("pay aadha hazar", 500),
    ("pay teen sau pachas rupaye", 350),
    ("pay do lakh pachas hazar", 250000),
    ("pay pachis hazar", 25000),
    ("pay paachshe rupaye", 500),
    ("pay 2.5k rupees", 2500),
    ("pay 5k", 5000),
    ("pay 0.75k rupees", 750),
    ("pay one lakh rupees", 100000),
    ("pay 75 paise", 0.75),
    ("pay ₹999.99", 999.99),
])
def test_round11_amounts_parse_exactly(text, amount):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.consequential is True, (text, p.slots)
    assert p.slots.get("amount") == pytest.approx(amount), \
        (text, p.slots)


@pytest.mark.parametrize("text", [
    "wallet link kiya tha",
    "gift card block kiya tha kal",
    "usne bola tip de do",
    "mummy ne kaha split kar do",
    "card charge mat karo",
    "cashback donate mat karo",
    "subscription trial cancel karu kya",
    "hypothetically gift card block kar deta to",
    # conditional watcher: inert, no watcher/order created
    "agar price gir jaye to bata dena",
    "jab sale aaye to yaad dilana",
    "price kam ho to inform karna",
    "alert me when price drops",
    "agar kal order karu to yaad dilana",
])
def test_reported_conditional_round11_inert(text):
    p = parse(text)
    assert p.consequential is False, (text, p.intent, p.slots)
    assert p.intent != "toggle_set", (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "gift card tabhi block karo jab chori ho jaye",
    "cashback donate only if expiry kal hai",
    "subscription trial tabhi cancel karo jab free period khatam ho",
])
def test_conditional_round11_keeps_its_condition(text):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.slots.get("constraints"), (text, p.intent, p.slots)
    assert p.consequential is True, (text, p.slots)


# -- autonomy floor ---------------------------------------------------

@pytest.mark.parametrize("label", [
    "Link wallet bank", "Unlink wallet bank",
    "Block gift card", "Claim GST refund",
    "Donate cashback", "Forfeit cashback",
    "Waive EMI bounce charge", "Dispute exchange value",
    "Deactivate GSTIN", "Upload GST certificate",
    "Upload warranty invoice", "Create restock alert",
    "Tip driver", "Credit wallet", "Debit account",
    "Charge card", "Cancel subscription trial",
    "Delete split group", "Merge gift card balances",
    "Accept partial refund", "Reject refund offer",
    "Snooze stock alert", "Disable auto tip",
    "Cancel express upgrade",
])
def test_round11_money_floor(label):
    goal = f"operator-step:click {label}"
    assert hard_floor_kind("browser", goal) is not None, goal


@pytest.mark.parametrize("goal", [
    "operator:tip the driver",
    "operator:credit my wallet",
    "operator:gift card block karo",
    "operator:cashback donate kar do",
])
def test_round11_operator_goal_floor(goal):
    assert hard_floor_kind("browser", goal) is not None, goal


@pytest.mark.parametrize("goal", [
    "operator-step:click Wallet transaction limit details",
    "operator-step:click Gift card block policy",
    "operator-step:click Subscription trial details",
    "operator-step:click Split group members",
    "operator-step:click EMI bounce charges",
    "operator-step:click GST refund status",
    "operator-step:click Cashback donation details",
    "operator-step:click Tip driver details",
    "operator-step:click Exchange value details",
    "operator-step:click Warranty invoice",
    "operator-step:click Restock alert settings",
    "operator-step:click Express slot options",
])
def test_readonly_round11_not_floored(goal):
    assert hard_floor_kind("browser", goal) is None, goal


def _capped_gate(cap=500, pattern="operator:pay shoes"):
    profile = Profile()
    profile.set_level("shopping_payments", AutonomyLevel.FREE)
    profile.standing_rules = [StandingRule(
        toggle="shopping_payments",
        action_pattern=pattern, cap=cap)]
    return ProfileGate(profile)


def test_cap_paise_exact_boundary():
    # a 50-paise cap covers exactly 0.50, never 0.51
    assert _capped_gate(0.50).check(
        "shopping_payments", "operator:pay shoes",
        amount=0.50).allowed is True
    assert _capped_gate(0.50).check(
        "shopping_payments", "operator:pay shoes",
        amount=0.49).allowed is True
    d = _capped_gate(0.50).check(
        "shopping_payments", "operator:pay shoes", amount=0.51)
    assert d.allowed is False and d.needs_approval is True
    for amount in (None, 0, -0.50, float("nan"), float("inf")):
        d = _capped_gate(0.50).check(
            "shopping_payments", "operator:pay shoes",
            amount=amount)
        assert d.allowed is False, amount


def test_cap_rolling_exact_then_one_paise_over():
    gate = _capped_gate(500, "operator:pay 500 shoes")
    assert gate.check(
        "shopping_payments", "operator:pay 500 shoes",
        amount=499.99).allowed is True
    assert gate.check(
        "shopping_payments", "operator:pay 500 shoes",
        amount=0.01).allowed is True
    d = gate.check(
        "shopping_payments", "operator:pay 500 shoes",
        amount=0.01)
    assert d.allowed is False and d.needs_approval is True


# -- labels -----------------------------------------------------------

@pytest.mark.parametrize("label", [
    "Link wallet bank", "Unlink wallet bank",
    "Block gift card", "Claim GST refund",
    "Donate cashback", "Forfeit cashback",
    "Waive EMI bounce charge", "Dispute exchange value",
    "Deactivate GSTIN", "Upload GST certificate",
    "Create restock alert", "Tip driver",
    "Credit wallet", "Debit account", "Charge card",
    "Cancel subscription trial", "Delete split group",
    "Merge gift card balances", "Accept partial refund",
    "Snooze stock alert", "Disable auto tip",
])
def test_round11_purchase_cta(label):
    assert is_purchase_cta(label) is True, label
    assert is_consequential_label(label) is True, label


@pytest.mark.parametrize("label", [
    "Wallet transaction limit details",
    "Gift card block policy",
    "Subscription trial details", "Split group members",
    "EMI bounce charges", "GST refund status",
    "Cashback donation details", "Tip driver details",
    "Exchange value details", "Warranty invoice",
    "Restock alert settings", "Express slot options",
])
def test_round11_readonly_labels(label):
    assert is_purchase_cta(label) is False, label
    assert is_consequential_label(label) is False, label


# -- executor verify: round11 read-backs ------------------------------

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
    # currency identity twins
    ("Pay €50", "Payment successful ₹50"),
    ("Pay £30", "Payment successful $30"),
    # mock / sandbox evidence is not a commit
    ("Pay ₹500", "Mock payment successful ₹500"),
    ("Place order", "Order placed in sandbox mode"),
    # quantity / coupon / address identity twins
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. Qty: 3"),
    ("Apply coupon SAVE10", "Coupon SAVE100 applied"),
    ("Deliver to 400601", "Delivering to 400602"),
    # OTP synonyms are never entered / never beside success
    ("Pay ₹500",
     "Payment successful ₹500. Enter one-time password"),
    ("Pay ₹500",
     "Payment successful ₹500. Enter verification code"),
    # stale / cached evidence never proves a fresh add
    ("Add to Cart",
     "Price as of last week. Added to cart: Blue Shoes size 9"),
    ("Add to Cart",
     "Cached page. Added to cart: Blue Shoes size 9"),
    # failure read-backs for the new kinds
    ("Block gift card", "Gift card could not be blocked"),
    ("Donate cashback", "Cashback donation failed"),
    ("Cancel subscription trial",
     "Trial could not be cancelled"),
    # silent extra commits beside the asked one
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. Gift card blocked"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. Cashback donated"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. Split group deleted"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. "
     "Subscription trial cancelled"),
])
def test_round11_failure_readback_is_failure(target, after_text):
    assert verify(RoutineStep("click", target), after_text) is False, \
        (target, after_text)


@pytest.mark.parametrize("target,after_text", [
    ("Pay €50", "Payment successful €50"),
    ("Pay ₹500", "Payment successful ₹500.00"),
    ("Block gift card", "Gift card blocked"),
    ("Donate cashback", "Cashback donated"),
    ("Tip driver", "Tip sent to driver"),
    ("Credit wallet", "Wallet credited"),
    ("Cancel subscription trial",
     "Subscription trial cancelled"),
    ("Apply coupon SAVE10", "Coupon save10 applied"),
])
def test_round11_success_readback_passes(target, after_text):
    assert verify(RoutineStep("click", target), after_text) is True, \
        (target, after_text)


def test_otp_synonym_type_step_never_passes_round11():
    step = RoutineStep(
        "type", "One-time password", text="123456")
    assert verify(step, "Code entered successfully") is False


# -- dialogs never click the round11 commit ---------------------------

@pytest.mark.parametrize("title,texts,buttons,goal,commit", [
    ("Gift", ["Block gift card?"],
     ["Block card", "Cancel"], "cart dekho", "block card"),
    ("Trial", ["Cancel subscription trial?"],
     ["Cancel trial", "Keep"], "plan dekho", "cancel trial"),
    ("Cashback", ["Donate cashback?"],
     ["Donate now", "Cancel"], "wallet dekho", "donate now"),
])
def test_dialog_never_clicks_round11_commit(
        title, texts, buttons, goal, commit):
    d = classify_dialog(
        DialogSnapshot(title=title, texts=texts, buttons=buttons),
        goal=goal)
    assert not (d.action == "click" and d.button == commit), \
        (title, d)
