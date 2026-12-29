"""crazy347 shopping/checkout round14: unseen holdouts.

Round14 probes past crazy311/329: cashback surrender/
redirect/sweep/cap/carry-forward/roll-over/pledge,
protection surrender/port, noun-as-verb price/stock/
shelf/dispatch/courier/pack/donate/wishlist commits in
EN/Hinglish/Hindi/Marathi/Devanagari ran ungated or
inert; warranty/protection-renew/refund/offer watchers
and a Marathi cashback-credit watcher queued work
instead of inert no-watcher, a Marathi should-I cashback
form queued, and a warranty conditional dropped its
condition; alternate Hindi 57-86/94 spellings, Marathi
vis/tis/chaalis/aishi tails and Devanagari sava/paune/
sadhe amounts misread (scheduler word numbers must not
be clobbered); floor/CTA lanes missed sweep/surrender/
amend/unlink/renew/pack/dispatch commits while an
upgrade-price topic read consequential; executor passed
CVV/Touch-ID/Windows-Hello/security-key/phone-approval/
netbanking-password/bare-PIN walls, silent sweep/
unlink/renew/exchange-cancel/pack/dispatch/forfeit
commits beside an add, and failure read-backs for the
new kinds; cap stays paise-exact, fail-closed on
corrupt/Decimal/pattern shapes and named amounts.
READONLY lanes stay readonly, conditional means no
watcher, GSTIN floor kind is pre-existing (only that it
floors is pinned).  Fakes only, no purchase.
"""
from __future__ import annotations

from decimal import Decimal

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


# -- parser: round14 shopping shapes gated --------------------------

@pytest.mark.parametrize("text", [
    # cashback new verbs
    "surrender cashback balance",
    "redirect cashback to savings",
    "sweep cashback to savings",
    "cap cashback earnings",
    "carry forward cashback",
    "roll over cashback",
    "pledge cashback",
    # protection / GSTIN / exchange neighbours
    "surrender protection plan",
    "port protection plan",
    "amend GSTIN details",
    "unlink GSTIN from account",
    "renew protection plan",
    "cancel exchange request",
    "reschedule exchange pickup",
    # noun-as-verb commits with pronoun objects
    "price it",
    "stock it",
    "shelf it",
    "dispatch it",
    "courier it",
    "pack it",
    "donate it",
    "wishlist it",
    "refund it",
    "gift it",
    "charge it",
    "bill it",
    # Hinglish / Hindi / Marathi / Devanagari shapes
    "pack kar do",
    "dispatch kar do",
    "courier karo",
    "cashback sweep karo",
    "protection port karo",
    "gstin amend karo",
    "पॅक करा",
    "पॅक कर दो",
    "कॅशबॅक स्वीप करा",
    "प्रोटेक्शन पोर्ट करा",
    "कैशबैक छोड़ दो",
    "एक्सचेंज रद्द करा",
    # already-gated neighbours stay gated
    "forfeit cashback balance",
    "enable auto-redeem cashback",
    "upgrade protection plan",
    "swap exchange item",
    "invoice it",
    "preorder it",
    # compound tail: a read head never hides the commit
    "wallet balance dekho aur cashback sweep kar do",
    "price dekho phir pack kar do",
])
def test_round14_shopping_is_gated_operator_work(text):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.consequential is True, (text, p.slots)
    assert p.intent != "toggle_set", (text, p.intent, p.slots)


@pytest.mark.parametrize("text,amount", [
    # alternate Hindi spellings (canonical forms round12/13)
    ("pay sattavan hazar", 57000),
    ("pay atthavan hazar", 58000),
    ("pay basath hazar", 62000),
    ("pay ikyasi hazar", 81000),
    ("pay bayasi hazar", 82000),
    ("pay tirasi hazar", 83000),
    ("pay chaurasi hazar", 84000),
    ("pay pachasi hazar", 85000),
    ("pay chhiyasi hazar", 86000),
    ("pay churaanve hazar", 94000),
    # Marathi vis/tis/chaalis/aishi tails and bare forms
    ("pay vis hazaar", 20000),
    ("pay tis hazaar", 30000),
    ("pay chaalis hazaar", 40000),
    ("pay aishi hazaar", 80000),
    ("pay paach lakh vis hazaar", 520000),
    ("pay teen lakh tis hazaar", 330000),
    ("pay chaar lakh chaalis hazaar", 440000),
    ("pay aath lakh aishi hazaar", 880000),
    # Devanagari sava/paune/sadhe amounts
    ("pay सव्वा चार हजार", 4250),
    ("pay पावणे पाच हजार", 4750),
    ("pay साडे तीन हजार", 3500),
    ("pay दोन लाख", 200000),
    ("pay चार हजार", 4000),
    # exact neighbours stay exact
    ("pay sadhe chaar lakh", 450000),
    ("pay paune do lakh", 175000),
    ("pay sava do lakh", 225000),
    ("pay dhai lakh", 250000),
    ("pay dedh hazar", 1500),
    ("pay sava sau", 125),
    ("pay paune sau", 75),
    ("pay tirpan hazar", 53000),
    ("pay sahaa lakh", 600000),
])
def test_round14_amounts_parse_exactly(text, amount):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.consequential is True, (text, p.slots)
    assert p.slots.get("amount") == pytest.approx(amount), \
        (text, p.slots)


@pytest.mark.parametrize("text", [
    # scheduler word numbers are a separate dict: the
    # shopping amount words must not clobber them
    "daha minute me remind karo",
    "pandhra minute baad remind karo",
    "pastis minute me yaad dilana",
])
def test_scheduler_word_num_not_clobbered_round14(text):
    p = parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.consequential is False, (text, p.slots)


@pytest.mark.parametrize("text", [
    "cashback sweep kiya tha",
    "usne bola gstin amend karo",
    "protection plan renew mat karo",
    "exchange cancel karu kya",
    "कॅशबॅक सोडू का",
    # conditional watcher: inert, no watcher/order/schedule
    "warranty expire hone wala ho to bata dena",
    "protection renew date aaye to yaad dilana",
    "refund aaye to bata dena",
    "offer khatam hone se pehle bata dena",
    "कॅशबॅक जमा झाल्यावर सांगा",
    "cashback credit ho to bata dena",
    "gstin verify ho jaye to inform karna",
    "वॉरंटी संपायच्या आधी सांगा",
    "स्टॉक आला तर सांगा",
])
def test_reported_watcher_round14_inert(text):
    p = parse(text)
    assert p.consequential is False, (text, p.intent, p.slots)
    assert p.intent not in (
        "toggle_set", "schedule_create", "operator_task"), \
        (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    # conditional orders keep their binding condition
    "warranty tabhi lo jab price 999 se kam ho",
    "cashback tabhi sweep karo jab balance 500 se zyada ho",
    "gstin tabhi amend karo jab seller mange",
    "protection port tabhi karo jab cover badhe",
    "exchange cancel tabhi karo jab refund mile",
    "pack tabhi karo jab payment confirm ho",
    "संरक्षण योजना फक्त किंमत कमी असेल तर घ्या",
])
def test_conditional_round14_keeps_its_condition(text):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.slots.get("constraints"), (text, p.intent, p.slots)
    assert p.consequential is True, (text, p.slots)


# -- autonomy floor ---------------------------------------------------

@pytest.mark.parametrize("label", [
    "Sweep cashback", "Surrender cashback",
    "Redirect cashback", "Pledge cashback",
    "Forfeit cashback", "Amend GSTIN", "Unlink GSTIN",
    "Renew protection", "Renew protection plan",
    "Port protection plan", "Upgrade protection plan",
    "Cancel exchange", "Reschedule exchange pickup",
    "Pack it", "Dispatch it", "Courier it",
    "Wishlist it", "Refund it", "Gift it",
    "Charge it", "Bill it", "Invoice it",
])
def test_round14_money_floor(label):
    goal = f"operator-step:click {label}"
    assert hard_floor_kind("browser", goal) is not None, goal


@pytest.mark.parametrize("goal", [
    "operator:sweep cashback to savings",
    "operator:amend GSTIN details",
    "operator:pack it",
    "operator:port protection plan",
    "operator:dispatch it",
])
def test_round14_operator_goal_floor(goal):
    assert hard_floor_kind("browser", goal) is not None, goal


@pytest.mark.parametrize("goal", [
    "operator-step:click Cashback sweep policy",
    "operator-step:click GSTIN amendment guide",
    "operator-step:click Protection upgrade pricing",
    "operator-step:click Exchange cancellation policy",
    "operator-step:click Packing guide",
    "operator-step:click Dispatch status",
    "operator-step:click Refund policy",
    "operator-step:click Invoice history",
])
def test_readonly_round14_not_floored(goal):
    assert hard_floor_kind("browser", goal) is None, goal


def _capped_gate(cap=500, pattern="operator:pay shoes"):
    profile = Profile()
    profile.set_level("shopping_payments", AutonomyLevel.FREE)
    profile.standing_rules = [StandingRule(
        toggle="shopping_payments",
        action_pattern=pattern, cap=cap)]
    return ProfileGate(profile)


def test_cap_rolling_paise_exact_round14():
    gate = _capped_gate(0.07)
    for amount in (0.01, 0.02, 0.04):
        assert gate.check(
            "shopping_payments", "operator:pay shoes",
            amount=amount).allowed is True, amount
    d = gate.check(
        "shopping_payments", "operator:pay shoes", amount=0.01)
    assert d.allowed is False and d.needs_approval is True
    gate = _capped_gate(19.99)
    assert gate.check(
        "shopping_payments", "operator:pay shoes",
        amount=19.99).allowed is True
    assert gate.check(
        "shopping_payments", "operator:pay shoes",
        amount=0.01).allowed is False


def test_cap_exact_fail_closed_round14():
    assert _capped_gate(500).check(
        "shopping_payments", "operator:pay shoes",
        amount=500).allowed is True
    # corrupt caps / amounts (incl. Decimal shapes the
    # stored rule never carries) fail closed, never open
    for cap in ("500", True, 0, -5, float("nan"),
                float("inf"), "", None, Decimal("500"),
                Decimal("NaN")):
        d = _capped_gate(cap).check(
            "shopping_payments", "operator:pay shoes", amount=10)
        assert d.allowed is False, cap
    for amount in ("10", True, None, 0, -1, float("nan"),
                   float("inf"), Decimal("10"),
                   Decimal("NaN")):
        d = _capped_gate(500).check(
            "shopping_payments", "operator:pay shoes",
            amount=amount)
        assert d.allowed is False, amount
    # a named amount over the cap never clears on a
    # smaller separately supplied amount
    for goal in ("operator:pay shoes 501",
                 "operator:pay 5.01 hundred shoes",
                 "operator:pay ₹501 shoes",
                 "operator:pay 501rs shoes",
                 "operator:pay 0.501k shoes"):
        d = _capped_gate(500).check(
            "shopping_payments", goal, amount=10)
        assert d.allowed is False, goal


def test_cap_pattern_exact_round14():
    for pattern in ("", "operator:pay shoes\n",
                    "OPERATOR:pay shoes",
                    "operator:pay shoes*",
                    "operator:pay shoe?"):
        d = _capped_gate(500, pattern).check(
            "shopping_payments", "operator:pay shoes",
            amount=10)
        assert d.allowed is False, pattern


# -- labels -----------------------------------------------------------

@pytest.mark.parametrize("label", [
    "Sweep cashback", "Surrender cashback",
    "Redirect cashback", "Pledge cashback",
    "Forfeit cashback", "Amend GSTIN", "Unlink GSTIN",
    "Renew protection", "Renew protection plan",
    "Port protection plan", "Upgrade protection plan",
    "Cancel exchange", "Reschedule exchange pickup",
    "Pack it", "Dispatch it", "Courier it",
    "Wishlist it", "Refund it", "Gift it",
    "Charge it", "Bill it", "Invoice it",
])
def test_round14_purchase_cta(label):
    assert is_purchase_cta(label) is True, label
    assert is_consequential_label(label) is True, label


@pytest.mark.parametrize("label", [
    "Cashback sweep policy", "GSTIN amendment guide",
    "Protection upgrade pricing",
    "Exchange cancellation policy", "Packing guide",
    "Dispatch status", "Refund policy", "Invoice history",
])
def test_round14_readonly_labels(label):
    assert is_purchase_cta(label) is False, label
    assert is_consequential_label(label) is False, label


# -- executor verify: round14 read-backs ------------------------------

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
    ("Pay ₹500", "Payment successful ₹500. Enter CVV"),
    ("Pay ₹500", "Payment successful ₹500. Enter PIN"),
    ("Pay ₹500",
     "Payment successful ₹500. Verify with Touch ID"),
    ("Pay ₹500",
     "Payment successful ₹500. Confirm with Windows Hello"),
    ("Pay ₹500",
     "Payment successful ₹500. Insert security key"),
    ("Pay ₹500",
     "Payment successful ₹500. Approve on your phone"),
    ("Pay ₹500",
     "Payment successful ₹500. Enter netbanking password"),
    ("Pay ₹500",
     "Payment successful ₹500. OTP verification required"),
    # failure read-backs for the new kinds
    ("Sweep cashback",
     "Cashback could not be swept to savings"),
    ("Unlink GSTIN", "GSTIN could not be unlinked"),
    ("Renew protection plan",
     "Protection plan could not be renewed"),
    ("Pack it", "Item could not be packed"),
    # silent extra commits beside the asked one
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. "
     "Cashback swept to savings"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. GSTIN unlinked"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. "
     "Protection plan renewed"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. Exchange cancelled"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. Item packed"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. Item dispatched"),
    ("Apply coupon SAVE10",
     "Coupon SAVE10 applied. Cashback forfeited"),
])
def test_round14_failure_readback_is_failure(target, after_text):
    assert verify(RoutineStep("click", target), after_text) is False, \
        (target, after_text)


@pytest.mark.parametrize("target,after_text", [
    ("Pay ₹500", "Payment successful ₹500"),
    ("Sweep cashback", "Cashback swept to savings"),
    ("Unlink GSTIN", "GSTIN unlinked"),
    ("Renew protection plan", "Protection plan renewed"),
    ("Cancel exchange", "Exchange cancelled"),
    ("Pack it", "Item packed"),
    ("Dispatch it", "Item dispatched"),
    ("Forfeit cashback", "Cashback forfeited"),
    ("Amend GSTIN", "GSTIN amended"),
])
def test_round14_success_readback_passes(target, after_text):
    assert verify(RoutineStep("click", target), after_text) is True, \
        (target, after_text)


@pytest.mark.parametrize("target", [
    "CVV", "PIN", "Touch ID", "Windows Hello",
    "Security key", "One-time password",
    "Netbanking password", "OTP",
])
def test_auth_type_step_never_passes_round14(target):
    step = RoutineStep("type", target, text="123456")
    assert verify(step, "Code entered successfully") is False


# -- dialogs never click the round14 commit ---------------------------

@pytest.mark.parametrize("title,texts,buttons,goal,commit", [
    ("Cashback", ["Sweep cashback to savings?"],
     ["Sweep now", "Cancel"], "wallet dekho", "sweep now"),
    ("GSTIN", ["Unlink GSTIN?"],
     ["Unlink GSTIN", "Cancel"], "invoice dekho",
     "unlink gstin"),
    ("Protection", ["Renew protection plan?"],
     ["Renew plan", "Cancel"], "plan dekho", "renew plan"),
    ("Exchange", ["Cancel exchange?"],
     ["Cancel exchange", "Keep"], "order dekho",
     "cancel exchange"),
    ("Pack", ["Pack this item?"],
     ["Pack it", "Cancel"], "shoes dekho", "pack it"),
    ("Dispatch", ["Dispatch this item?"],
     ["Dispatch it", "Cancel"], "shoes dekho",
     "dispatch it"),
])
def test_dialog_never_clicks_round14_commit(
        title, texts, buttons, goal, commit):
    d = classify_dialog(
        DialogSnapshot(title=title, texts=texts, buttons=buttons),
        goal=goal)
    assert not (d.action == "click" and d.button == commit), \
        (title, d)
