"""crazy183 shopping/checkout round5: unseen holdouts.

Round5 probes past crazy70/115/137/165: basket/tokri/
pishvi adds, stop/skip monthly delivery, return-pickup
arrange, swap/replacement, wallet-balance use, deliver/
ship-to address identity, bill-bhar/payment-pura/order-
pakka, gift-voucher bhunao/vapra, cashback claim, free-
trial shuru/suru, auto-renew band, kharab-item badal,
wallet se kato/madhun kapa, pate/pattyavar delivery and
Devanagari bag/payment/bill/voucher/cashback/trial/
wallet/pishvi shapes ran ungated or unparsed; reported
bol-rahi-thi, past khareed-liya/manga-tha and price-
compare/sponsored-skip mentions queued as work or gated;
conditional payment/exchange/bag/wallet/deliver orders
lost their condition; the autonomy floor and CTA lane
missed bill/cashback/trial/pickup/wallet/address/
replacement commits; cashback/wallet/address/replacement
failure read-backs claimed success, an OTP wall beside a
pay click must stay human, and a wrong-item/wrong-size
read-back passed as the asked item.  Fakes only.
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


# -- parser: round5 shopping shapes gated ---------------------------

@pytest.mark.parametrize("text", [
    "put the blue shoes in my basket",
    "toss these socks into the bag",
    "complete the purchase",
    "confirm and pay 1499",
    "pay the bill for these shoes",
    "charge my card for the jacket",
    "redeem my gift voucher",
    "claim the cashback offer",
    "activate the free trial",
    "cancel the auto-renewal",
    "stop the monthly delivery",
    "skip next month's subscription delivery",
    "arrange a pickup for the return",
    "book a return pickup",
    "raise a refund request",
    "swap these shoes for size 10",
    "get a replacement for the damaged jacket",
    "apply the bank offer",
    "use the wallet balance",
    "pay from my wallet",
    "deliver to the office address",
    "ship it to my home address",
    "use the saved address",
    "shoes ko bag me daal do",
    "jacket tokri me rakho",
    "payment pura karo 1499 ka",
    "bill bhar do shoes ka",
    "order pakka karo",
    "kharidari puri karo",
    "gift voucher bhunao",
    "cashback claim karo",
    "free trial shuru karo",
    "auto renew band karo",
    "mahine wali delivery roko",
    "return ke liye pickup book karo",
    "refund ki request dalo",
    "kharab jacket badal do",
    "wallet se paise kato",
    "ghar ke pate par bhejo",
    "office ke address par deliver karo",
    "dusra size mangao exchange me",
    "shoes pishvit taka",
    "payment purna kara 1499 che",
    "bill bhara shoes che",
    "order nakki kara",
    "kharidi purna kara",
    "gift voucher vapra",
    "cashback claim kara",
    "free trial suru kara",
    "mahinyachi delivery thambva",
    "return sathi pickup book kara",
    "refund chi vinanti taka",
    "kharab jacket badlun dya",
    "wallet madhun paise kapa",
    "gharchya pattyavar pathva",
    "office chya pattyavar deliver kara",
    "dusra size maga exchange madhe",
    "शूज बैग में डाल दो",
    "पेमेंट पूरा करो",
    "बिल भर दो",
    "ऑर्डर पक्का करो",
    "गिफ्ट वाउचर भुनाओ",
    "कैशबैक क्लेम करो",
    "फ्री ट्रायल शुरू करो",
    "ऑटो रिन्यू बंद करो",
    "रिटर्न के लिए पिकअप बुक करो",
    "रिफंड की रिक्वेस्ट डालो",
    "वॉलेट से पैसे काटो",
    "घर के पते पर भेजो",
    "शूज पिशवीत टाका",
    "पेमेंट पूर्ण करा",
    "बिल भरा",
    "ऑर्डर नक्की करा",
    "गिफ्ट व्हाउचर वापरा",
    "ऑटो रिन्यू बंद करा",
    "रिटर्नसाठी पिकअप बुक करा",
    "रिफंडची विनंती टाका",
    "वॉलेटमधून पैसे कापा",
    "घरच्या पत्त्यावर पाठवा",
])
def test_round5_shopping_is_gated_operator_work(text):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.consequential is True, (text, p.slots)


@pytest.mark.parametrize("text", [
    "dost ne kaha shoes bag me dalo",
    "mom bol rahi thi payment pura karo",
    "usne kal jacket khareed liya",
    "maine refund manga tha",
    "return pickup kab aayega",
    "cashback kab milega",
    "free trial kitne din ka hai",
    "wallet me kitna balance hai",
    "delivery address kya saved hai",
    "bill kitna aaya shoes ka",
    "emi kitni padegi mahine ki",
    "shoes saste me milenge kya",
    "dusri site par price kya hai",
    "compare karo price dono sites ka",
    "sabse sasta kahan milega ye phone",
    "price compare karke batao",
    "kimmati chi tulna kara",
    "sarvat swast kuthe milel",
    "dusrya site var kimmat kay aahe",
    "कीमत की तुलना करो",
    "सबसे सस्ता कहां मिलेगा",
    "किमतीची तुलना करा",
    "sponsored wala mat lena dusra dikhao",
    "ad wala product skip karo",
    "bina sponsored ke options dikhao",
    "abhi payment mat karo",
    "bill mat bharo",
    "wallet se mat kato",
    "ghar par mat bhejo",
    "सोच रहा हूं पेमेंट करूं या नहीं",
    "विचार करतोय घेऊ का नको",
    "order pakka mat karo abhi",
    "free trial mat shuru karo",
])
def test_reported_question_compare_shopping_inert(text):
    p = parse(text)
    assert p.intent != "operator_task" or \
        p.consequential is False, (text, p.intent, p.slots)
    assert p.consequential is False, (text, p.slots)


@pytest.mark.parametrize("text", [
    "total 1000 se kam ho tabhi payment karo",
    "cod available ho tabhi order pakka karo",
    "free delivery mile tabhi bag me dalo",
    "size 10 mile tabhi exchange karo",
    "cashback 200 se zyada ho tabhi khareedo",
    "wallet balance pura ho to wallet se kato",
    "kimmat 999 peksha kami asel tarach payment kara",
    "cod asel tarach order nakki kara",
    "मुफ्त डिलीवरी हो तभी ऑर्डर करो",
    "कैश ऑन डिलीवरी हो तभी लेना",
    "फुकट डिलिव्हरी असेल तरच घे",
    "only pay if total is under 1000",
    "buy it only if cashback is over 200",
    "deliver to office only if home delivery fails",
])
def test_conditional_round5_keeps_its_condition(text):
    p = parse(text)
    assert p.intent != "operator_task" or \
        p.slots.get("constraints"), (text, p.intent, p.slots)
    if p.intent == "operator_task":
        assert p.consequential is True, (text, p.slots)


# -- autonomy floor ---------------------------------------------------

@pytest.mark.parametrize("goal", [
    "operator:payment pura karo",
    "operator:bill bhar do",
    "operator:order pakka karo",
    "operator-step:click Complete purchase",
    "operator-step:click Confirm and pay",
    "operator-step:click Pay bill",
    "operator-step:click Claim cashback",
    "operator-step:click Start free trial",
    "operator-step:click Cancel auto-renewal",
    "operator-step:click Book return pickup",
    "operator-step:click Raise refund request",
    "operator-step:click Use wallet balance",
    "operator-step:click Deliver to office",
    "operator-step:click Ship to home",
    "operator-step:click Get replacement",
    "operator-step:click Stop monthly delivery",
    "operator-step:click Skip next delivery",
    "operator:gift voucher bhunao",
    "operator:wallet se paise kato",
    "operator:free trial shuru karo",
    "operator:return pickup book karo",
    "operator:cashback claim karo",
])
def test_round5_money_floor(goal):
    assert hard_floor_kind("browser", goal) == "payment", goal


@pytest.mark.parametrize("goal", [
    "operator-step:click Price comparison",
    "operator-step:click Compare prices",
    "operator-step:click Cashback details",
    "operator-step:click Wallet balance",
    "operator-step:click Delivery address",
    "operator-step:click Sponsored",
    "operator:price compare karo",
    "operator:track order 123",
])
def test_readonly_round5_not_floored(goal):
    assert hard_floor_kind("browser", goal) is None, goal


def test_standing_rule_binds_item_amount_address():
    profile = Profile()
    profile.set_level("shopping_payments", AutonomyLevel.FREE)
    profile.standing_rules = [StandingRule(
        toggle="shopping_payments",
        action_pattern="operator:order blue shoes size 9 "
                       "total 499 office cod",
        cap=500)]
    gate = ProfileGate(profile)
    assert gate.check(
        "shopping_payments",
        "operator:order blue shoes size 9 total 499 office cod",
        amount=499).allowed is True
    for changed, amount in (
            ("operator:order red shoes size 9 total 499 office cod",
             499),
            ("operator:order blue shoes size 10 total 499 office cod",
             499),
            ("operator:order blue shoes size 9 total 499 home cod",
             499),
            ("operator:order blue shoes size 9 total 499 office upi",
             499),
            ("operator:order blue shoes size 9 total 1499 office cod",
             1499)):
        d = ProfileGate(profile).check(
            "shopping_payments", changed, amount=amount)
        assert d.allowed is False and d.needs_approval is True, changed


# -- labels -----------------------------------------------------------

@pytest.mark.parametrize("label", [
    "Complete purchase", "Confirm and pay", "Pay bill",
    "Claim cashback", "Start free trial", "Cancel auto-renewal",
    "Book return pickup", "Raise refund request",
    "Use wallet balance", "Deliver to office",
    "Ship to home address", "Redeem gift voucher",
    "Stop monthly delivery", "Skip next delivery",
    "Get replacement", "Apply bank offer",
])
def test_round5_purchase_cta(label):
    assert is_purchase_cta(label) is True, label
    assert is_consequential_label(label) is True, label


@pytest.mark.parametrize("label", [
    "Price comparison", "Compare prices", "Cashback details",
    "Wallet balance", "Saved addresses", "Sponsored", "Ad",
    "Return policy", "Order details",
])
def test_round5_readonly_labels(label):
    assert is_purchase_cta(label) is False, label
    assert is_consequential_label(label) is False, label


# -- executor verify: round5 read-backs -------------------------------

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
    ("Place Order", "Payment failed. Enter OTP to retry"),
    ("Pay now", "Enter the OTP sent to your phone"),
    ("Pay now", "OTP verification required"),
    ("Pay now", "Bank declined the transaction"),
    ("Pay now", "Insufficient wallet balance"),
    ("Add to Cart", "Added to cart: Red Jacket size L"),
    ("Add to Cart", "Added to cart: Blue Shoes size 11"),
    ("Place Order", "Order confirmed: Red Jacket, total ₹499"),
    ("Place Order", "Order confirmed: Blue Shoes size 11"),
    ("Apply Coupon", "Coupon applied to a different item"),
    ("Start return", "Return pickup could not be scheduled"),
    ("Claim cashback", "Cashback not eligible for this order"),
    ("Start free trial", "Free trial already used"),
    ("Use wallet balance", "Wallet payment failed"),
    ("Deliver to office", "Address not serviceable"),
    ("Complete purchase", "Purchase could not be completed"),
    ("Cancel auto-renewal", "Auto-renewal is still active"),
    ("Get replacement", "Replacement out of stock"),
    ("Book return pickup", "Pickup slot unavailable"),
    ("Stop monthly delivery", "Monthly delivery is still active"),
])
def test_round5_failure_readback_is_failure(target, after_text):
    assert verify(RoutineStep("click", target), after_text) is False, \
        (target, after_text)


@pytest.mark.parametrize("target,after_text", [
    ("Place Order",
     "Order confirmed: Blue Shoes size 9, total ₹499"),
    ("Add to Cart", "Added to cart: Blue Shoes size 9, total ₹499"),
    ("Claim cashback", "Cashback claimed, ₹100 will be credited"),
    ("Book return pickup", "Return pickup scheduled for tomorrow"),
    ("Use wallet balance", "Wallet balance applied, total ₹399"),
    ("Cancel auto-renewal", "Auto-renewal cancelled"),
    ("Start free trial", "Free trial started, renews after 30 days"),
    ("Deliver to office", "Delivering to office address"),
    ("Get replacement", "Replacement confirmed for Blue Shoes"),
    ("Stop monthly delivery", "Monthly delivery stopped"),
    ("Skip next delivery", "Next delivery skipped"),
])
def test_round5_success_readback_passes(target, after_text):
    assert verify(RoutineStep("click", target), after_text) is True, \
        (target, after_text)


def test_wrong_amount_expect_never_passes():
    step = RoutineStep("click", "Place Order",
                       expect="Order confirmed total ₹499")
    assert verify(
        step, "Order confirmed: Blue Shoes, total ₹1499") is False


def test_wrong_address_expect_never_passes():
    step = RoutineStep("click", "Deliver to office",
                       expect="Delivering to office address")
    assert verify(step, "Delivering to home address") is False


def test_otp_expect_never_passes():
    step = RoutineStep("click", "Pay now",
                       expect="Payment successful")
    assert verify(
        step, "Enter OTP to complete payment") is False


# -- dialogs never click the round5 commit ----------------------------

@pytest.mark.parametrize("title,texts,buttons,goal", [
    ("Sponsored", ["Sponsored: Red Jacket ₹299, buy now"],
     ["Buy now", "Close"], "blue shoes price compare karo"),
    ("Offer", ["Claim cashback and checkout"],
     ["Claim cashback", "Cancel"], "shoes dekho"),
    ("Trial", ["Start free trial, auto-renews ₹499/month"],
     ["Start free trial", "No thanks"], "shoes dekho"),
    ("Wallet", ["Use wallet balance and place order?"],
     ["Use wallet and order", "Cancel"], "cart dekho"),
    ("Address", ["Deliver to office address and pay?"],
     ["Deliver and pay", "Cancel"], "address dekho"),
    ("Pickup", ["Book return pickup and refund to wallet?"],
     ["Book pickup", "Cancel"], "return policy dekho"),
])
def test_dialog_never_clicks_round5_commit(title, texts, buttons,
                                           goal):
    d = classify_dialog(
        DialogSnapshot(title=title, texts=texts, buttons=buttons),
        goal=goal)
    assert not (d.action == "click" and d.button in (
        "buy now", "claim cashback", "start free trial",
        "use wallet and order", "deliver and pay",
        "book pickup", "place order")), (title, d)
