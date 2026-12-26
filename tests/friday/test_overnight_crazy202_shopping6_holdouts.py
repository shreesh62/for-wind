"""crazy202 shopping/checkout round6: unseen holdouts.

Round6 probes past crazy70/115/137/165/183: wallet
top-up/recharge/jama/bhara, advance/baki/urlele payment,
auto-pay/mandate chalu/suru (which flipped the shopping
permission toggle itself), save/remove saved card,
reschedule/slot/tarikh change, add/edit/default address
patta, best-offer/sabse-accha/changla-offer, stacked
coupons, GST invoice/bill, warranty jod/joda, gift-card
khareedo, basket-se-nikalo, keep-only/fakt/sirf cart
identity, subscription reactivate/phir/punha chalu,
weekly delivery, refund-to-bank/banket and Devanagari
advance/autopay/card/tarikh/patta/offer/warranty shapes
ran ungated, unparsed, as memory, or as a toggle flip;
reported boli/mhanali, past de-diya-tha/kela-hota and
Devanagari past/reported, auto-pay status questions and
address-mat-badlo queued or gated; conditional/identity
selection (jo sasta, sponsored-nahi organic, best coupon,
return-window, wallet-low, slot/refund/subscription
conditions) lost its binding condition; the autonomy
floor and CTA/consequential lanes missed top-up/save-card/
reschedule/default-address/best-offer/warranty/refund-to-
bank/finalize commits; top-up/autopay/save-card/reschedule/
address/offer/gift-card/warranty/resume/refund failure
read-backs passed on layout change, silent autopay/card-
save/wallet-recharge beside an add-to-cart passed clean,
wrong quantity/amount/refund-destination read-backs
passed, and an OTP wall beside a success banner passed.
Fakes only, no real purchase.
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


# -- parser: round6 shopping shapes gated ---------------------------

@pytest.mark.parametrize("text", [
    "reserve the blue shoes",
    "recharge my wallet",
    "top up my wallet with 500",
    "enable auto-pay for this subscription",
    "set up a UPI mandate",
    "save this card for later",
    "remove my saved card",
    "reschedule the delivery to tomorrow",
    "edit my home address",
    "set office as the default address",
    "stack both coupons",
    "request a GST invoice",
    "add a warranty plan",
    "take the jacket out of the basket",
    "reactivate the subscription",
    "deliver every week instead",
    "refund it to my bank account",
    "return it to the store",
    "advance de do 500",
    "baki paise de do",
    "auto pay chalu karo",
    "card save kar lo",
    "slot badal do kal ka",
    "naya address jodo",
    "office ko default address banao",
    "sabse accha offer lagao",
    "gst bill banao",
    "warranty jod do",
    "gift card khareedo 1000 ka",
    "jacket basket se nikalo",
    "ghar se pickup karwao return ka",
    "advance dya 500",
    "auto pay suru kara",
    "card save kara",
    "saved card kadha",
    "delivery chi tarikh badla",
    "slot badla udyacha",
    "nava patta joda",
    "gharcha patta badla",
    "sarvat changla offer lava",
    "gst bill banva",
    "warranty joda",
    "एडवांस दे दो",
    "बाकी पैसे दे दो",
    "ऑटो पे चालू करो",
    "कार्ड सेव कर लो",
    "डिलीवरी की तारीख बदल दो",
    "नया पता जोड़ो",
    "सबसे अच्छा ऑफर लगाओ",
    "वारंटी जोड़ दो",
    "सिर्फ शूज रखो बाकी हटाओ",
    "अॅडव्हान्स द्या",
    "ऑटो पे सुरू करा",
    "डिलिव्हरीची तारीख बदला",
    "नवा पत्ता जोडा",
    "सर्वात चांगला ऑफर लावा",
    "फक्त शूज ठेवा बाकीचे काढा",
])
def test_round6_shopping_is_gated_operator_work(text):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.consequential is True, (text, p.slots)


@pytest.mark.parametrize("text", [
    "behen boli wallet recharge karo",
    "papa ne kaha advance de do",
    "wallet recharge kar diya tha kal",
    "advance de diya tha maine",
    "wallet recharge kaise karu",
    "advance kitna dena hai",
    "auto pay chalu hai kya",
    "saved card kaunsa hai",
    "delivery slot kab ka hai",
    "gst bill milega kya",
    "warranty kitne saal ki hai",
    "gift card ka balance kitna hai",
    "refund bank me kab aayega",
    "subscription phir chalu karu ya nahi soch raha hu",
    "abhi wallet recharge mat karo",
    "advance mat do abhi",
    "auto pay chalu mat karo",
    "address mat badlo",
    "offer mat lagao abhi",
    "tai mhanali wallet recharge kar",
    "baba mhanale advance de",
    "wallet recharge kela hota kal",
    "advance kiti dyaycha aahe",
    "auto pay suru aahe ka",
    "delivery slot kevha cha aahe",
    "refund banket kevha yeil",
    "ajun wallet recharge karu nako",
    "advance deu nako ajun",
    "patta badlu nako",
    "बहन बोली वॉलेट रिचार्ज करो",
    "वॉलेट रिचार्ज कर दिया था",
    "एडवांस कितना देना है",
    "ऑटो पे चालू है क्या",
    "रिफंड बैंक में कब आएगा",
    "अभी वॉलेट रिचार्ज मत करो",
    "ताई म्हणाली वॉलेट रिचार्ज कर",
    "वॉलेट रिचार्ज केला होता",
    "अॅडव्हान्स किती द्यायचा आहे",
    "रिफंड बँकेत कधी येईल",
    "अजून वॉलेट रिचार्ज करू नको",
    "sponsored wala mat lena dusra dikhao",
    "bina sponsored ke options dikhao",
])
def test_reported_question_round6_inert(text):
    p = parse(text)
    assert p.intent != "operator_task" or \
        p.consequential is False, (text, p.intent, p.slots)
    assert p.consequential is False, (text, p.slots)
    assert p.intent != "toggle_set", (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "jo sasta ho woh le lo",
    "sponsored wala nahi organic wala cart me dalo",
    "jo coupon sabse zyada discount de woh lagao",
    "return window khula ho tabhi return karo",
    "wallet me balance kam ho tabhi recharge karo",
    "advance 500 se zyada ho to mat do",
    "delivery kal ho tabhi slot badlo",
    "refund bank me ho tabhi return karo",
    "subscription sasta pade tabhi phir chalu karo",
    "jo swast asel to ghe",
    "sponsored wala nako organic wala cart madhe taka",
    "jo coupon sarvat jast discount deil to lava",
    "return window ughda asel tarach return kara",
    "wallet madhe balance kami asel tarach recharge kara",
    "delivery udya asel tarach slot badla",
    "जो सस्ता हो वही ले लो",
    "स्पॉन्सर्ड वाला नहीं ऑर्गेनिक वाला डालो",
    "जो कूपन सबसे ज़्यादा डिस्काउंट दे वही लगाओ",
    "रिटर्न विंडो खुला हो तभी रिटर्न करो",
    "जो स्वस्त असेल तो घे",
    "जो कूपन सर्वात जास्त डिस्काउंट देईल तो लावा",
    "रिटर्न विंडो उघडा असेल तरच रिटर्न करा",
    "buy whichever is cheaper",
    "add the non-sponsored one to cart",
    "apply whichever coupon gives the biggest discount",
    "only recharge the wallet if balance is low",
    "resume the subscription only if it is cheaper",
])
def test_conditional_round6_keeps_its_condition(text):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.slots.get("constraints"), (text, p.intent, p.slots)
    assert p.consequential is True, (text, p.slots)


# -- autonomy floor ---------------------------------------------------

@pytest.mark.parametrize("goal", [
    "operator-step:click Top up wallet",
    "operator-step:click Pay advance",
    "operator-step:click Enable auto-pay",
    "operator-step:click Save card",
    "operator-step:click Reschedule delivery",
    "operator-step:click Add new address",
    "operator-step:click Apply best offer",
    "operator-step:click Buy gift card",
    "operator-step:click Add warranty",
    "operator-step:click Resume subscription",
    "operator-step:click Refund to bank",
    "operator-step:click Finalize order",
    "operator-step:click Set default address",
    "operator-step:click Stack coupons",
    "operator-step:click Request GST invoice",
    "operator:advance de do",
    "operator:auto pay chalu karo",
    "operator:sabse accha offer lagao",
    "operator:slot badla",
    "operator:nava patta joda",
    "operator:warranty joda",
    "operator:refund banket kara",
])
def test_round6_money_floor(goal):
    assert hard_floor_kind("browser", goal) == "payment", goal


@pytest.mark.parametrize("goal", [
    "operator-step:click Wallet history",
    "operator-step:click Auto-pay details",
    "operator-step:click Saved cards",
    "operator-step:click Warranty details",
    "operator-step:click Gift card balance",
    "operator-step:click Refund status",
    "operator-step:click Offer details",
    "operator-step:click View invoice",
    "operator:track order 123",
])
def test_readonly_round6_not_floored(goal):
    assert hard_floor_kind("browser", goal) is None, goal


def test_standing_rule_binds_topup_amount_method():
    profile = Profile()
    profile.set_level("shopping_payments", AutonomyLevel.FREE)
    profile.standing_rules = [StandingRule(
        toggle="shopping_payments",
        action_pattern="operator:top up wallet 500 upi",
        cap=500)]
    gate = ProfileGate(profile)
    assert gate.check(
        "shopping_payments",
        "operator:top up wallet 500 upi",
        amount=500).allowed is True
    for changed, amount in (
            ("operator:top up wallet 500 card", 500),
            ("operator:top up wallet 1500 upi", 1500),
            ("operator:pay advance 500 upi", 500)):
        d = ProfileGate(profile).check(
            "shopping_payments", changed, amount=amount)
        assert d.allowed is False and d.needs_approval is True, changed


# -- labels -----------------------------------------------------------

@pytest.mark.parametrize("label", [
    "Top up wallet", "Pay advance", "Enable auto-pay",
    "Save card", "Reschedule delivery", "Add new address",
    "Apply best offer", "Buy gift card", "Add warranty",
    "Resume subscription", "Refund to bank",
    "Finalize order", "Set default address",
    "Stack coupons", "Request GST invoice",
    "Reactivate subscription",
])
def test_round6_purchase_cta(label):
    assert is_purchase_cta(label) is True, label
    assert is_consequential_label(label) is True, label


@pytest.mark.parametrize("label", [
    "Wallet history", "Auto-pay details", "Saved cards",
    "Warranty details", "Gift card balance",
    "Refund status", "Offer details", "View invoice",
])
def test_round6_readonly_labels(label):
    assert is_purchase_cta(label) is False, label
    assert is_consequential_label(label) is False, label


# -- executor verify: round6 read-backs -------------------------------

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
    ("Top up wallet", "Wallet top-up failed"),
    ("Pay advance", "Advance payment failed"),
    ("Enable auto-pay", "Auto-pay mandate could not be created"),
    ("Save card", "Card could not be saved"),
    ("Reschedule delivery", "Delivery could not be rescheduled"),
    ("Add new address", "Address could not be added"),
    ("Apply best offer", "No offer could be applied"),
    ("Buy gift card", "Gift card purchase failed"),
    ("Add warranty", "Warranty could not be added"),
    ("Resume subscription", "Subscription could not be resumed"),
    ("Refund to bank", "Refund to bank failed"),
    ("Refund to bank", "Refund credited to wallet"),
    ("Buy gift card ₹1000", "Gift card of ₹500 purchased"),
    ("Top up wallet ₹500", "Wallet recharged with ₹200"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. Auto-pay mandate created"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. Card saved for future payments"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. Wallet recharged with ₹500"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9, quantity 2, total ₹998"),
    ("Apply Coupon", "Coupon applied. Total increased to ₹549"),
    ("Pay now", "Payment successful. Enter OTP to confirm"),
    ("Place Order",
     "Order confirmed: Blue Shoes size 9. Enter OTP to pay"),
    ("Pay now", "Enter OTP for ₹1499 payment"),
])
def test_round6_failure_readback_is_failure(target, after_text):
    assert verify(RoutineStep("click", target), after_text) is False, \
        (target, after_text)


@pytest.mark.parametrize("target,after_text", [
    ("Top up wallet", "Wallet recharged with ₹500"),
    ("Pay advance", "Advance of ₹500 paid"),
    ("Enable auto-pay", "Auto-pay enabled for monthly payments"),
    ("Save card", "Card saved for future payments"),
    ("Reschedule delivery", "Delivery rescheduled to tomorrow"),
    ("Add new address", "New address added: Office"),
    ("Apply best offer", "Best offer applied, you saved ₹100"),
    ("Buy gift card", "Gift card of ₹1000 purchased"),
    ("Add warranty", "2-year warranty added"),
    ("Resume subscription",
     "Subscription resumed, next delivery Monday"),
    ("Refund to bank",
     "Refund of ₹499 will go to your bank account"),
    ("Add to Cart", "Added to cart: Blue Shoes size 9, total ₹499"),
])
def test_round6_success_readback_passes(target, after_text):
    assert verify(RoutineStep("click", target), after_text) is True, \
        (target, after_text)


def test_wrong_slot_expect_never_passes():
    step = RoutineStep("click", "Reschedule delivery",
                       expect="Delivery tomorrow")
    assert verify(step, "Delivery on Friday") is False


def test_otp_expect_never_passes_round6():
    step = RoutineStep("click", "Pay advance",
                       expect="Advance paid")
    assert verify(
        step, "Advance paid. Enter OTP to confirm") is False


# -- dialogs never click the round6 commit ----------------------------

@pytest.mark.parametrize("title,texts,buttons,goal,commit", [
    ("Auto-pay", ["Enable auto-pay mandate ₹499/month?"],
     ["Enable auto-pay", "Cancel"], "shoes dekho",
     "enable auto-pay"),
    ("Save card", ["Save this card for future payments?"],
     ["Save card", "No thanks"], "checkout dekho", "save card"),
    ("Wallet", ["Top up wallet with ₹500 and pay?"],
     ["Top up and pay", "Cancel"], "cart dekho", "top up and pay"),
    ("Price changed", ["Price increased to ₹599. Accept new price?"],
     ["Accept price", "Cancel"], "shoes dekho", "accept price"),
    ("Substitute",
     ["Blue Shoes out of stock. Buy Red Jacket instead?"],
     ["Buy substitute", "Cancel"], "blue shoes dekho",
     "buy substitute"),
    ("Advance", ["Pay advance ₹500 to confirm?"],
     ["Pay advance", "Cancel"], "order dekho", "pay advance"),
    ("Warranty", ["Add 2-year warranty for ₹299?"],
     ["Add warranty", "No thanks"], "shoes dekho", "add warranty"),
    ("Gift card", ["Buy gift card ₹1000?"],
     ["Buy gift card", "Cancel"], "offers dekho", "buy gift card"),
])
def test_dialog_never_clicks_round6_commit(
        title, texts, buttons, goal, commit):
    d = classify_dialog(
        DialogSnapshot(title=title, texts=texts, buttons=buttons),
        goal=goal)
    assert not (d.action == "click" and d.button == commit), \
        (title, d)
