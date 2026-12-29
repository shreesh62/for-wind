"""crazy221 shopping/checkout round7: unseen holdouts.

Round7 probes past crazy165/183/202: wallet withdraw/
freeze, auto-pay pause/mandate cancel, default-card and
card-expiry, delete-address (which forgot a memory),
delivery instructions, coupon removal/code, GSTIN add,
warranty claim/extend, gift message/note (which drafted
or clarified), gift-card send, refund-mode change,
size/quantity identity, price/stock alerts (which read
as price questions), subscription rok-do and their
EN/HI/MR/Devanagari shapes ran ungated, unparsed or in
the wrong lane; reported/past/question/negation frames
around them queued; a price-threshold conditional lost
its constraint; the autonomy floor and CTA/consequential
lanes missed withdraw/mandate/default-card/GSTIN/
warranty-claim/gift-message/refund-mode/alert/freeze
commits while a warranty-claim-status topic read as a
CTA; executor failure read-backs for the new kinds
passed on layout change, pause-autopay and quantity-3
successes failed, and silent wallet-use beside pay-by-
card, a delivery charge beside add-to-cart, a charged-
twice banner, a wrong colour and a wrong size/amount
read-back all passed.  Form/messaging neighbours
(address form, coupon-code form, message mom, gift-card
code to mom) keep their own lanes.  Fakes only.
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


# -- parser: round7 shopping shapes gated ---------------------------

@pytest.mark.parametrize("text", [
    "withdraw my wallet balance to bank",
    "freeze my wallet",
    "pause auto-pay for this month",
    "cancel the UPI mandate",
    "set office card as default card",
    "delete my old address",
    "add delivery instructions gate par chodo",
    "remove the coupon",
    "apply coupon code SAVE10",
    "add my GSTIN to profile",
    "claim the warranty",
    "extend the warranty by one year",
    "add a gift message",
    "send this gift card to mom",
    "change refund mode to bank",
    "change quantity to 3 in cart",
    "set a price drop alert for shoes",
    "notify me when shoes are back in stock",
    "add shoes to wishlist",
    "increase wallet limit",
    "pause the subscription for two months",
    "wallet se paise nikalo bank me",
    "auto pay band karo",
    "default card badal do",
    "purana address delete karo",
    "delivery instructions jodo",
    "coupon hatao cart se",
    "coupon code dalo SAVE10",
    "gstin jodo",
    "warranty claim karo",
    "gift message likho happy birthday",
    "gift card mom ko bhej do",
    "refund mode badal do bank me",
    "size badal do 10 number",
    "price alert lagao shoes par",
    "stock alert lagao",
    "stock aaye to batao",
    "wallet freeze karo",
    "subscription do mahine rok do",
    "wallet cha balance banket pathva",
    "auto pay thambva ya mahinyasathi",
    "card chi expiry update kara",
    "juna patta kadha",
    "coupon kadha cart madhun",
    "gstin taka profile madhe",
    "warranty claim kara",
    "warranty vadva ek varsh",
    "gift note joda",
    "gift message liha",
    "refund cha mode badla banket",
    "size badla 10",
    "price alert lava shoes var",
    "stock aala ki sanga",
    "shoes wishlist madhe taka",
    "wallet limit vadva",
    "वॉलेट से पैसे निकालो बैंक में",
    "ऑटो पे बंद करो",
    "सेव्ड एड्रेस हटाओ",
    "जीएसटी नंबर जोड़ो",
    "जीएसटीआईएन जोड़ो",
    "वारंटी क्लेम करो",
    "गिफ्ट मैसेज लिखो",
    "गिफ्ट नोट जोड़ो",
    "रिफंड मोड बदलो बैंक में",
    "प्राइस अलर्ट लगाओ",
    "स्टॉक अलर्ट लगाओ",
    "वॉलेट फ्रीज़ करो",
    "सब्सक्रिप्शन दो महीने रोको",
    "वॉलेटमधून पैसे काढा बँकेत",
    "ऑटो पे थांबवा",
    "जुना पत्ता काढा",
    "कूपन काढा",
    "वॉरंटी वाढवा",
    "गिफ्ट संदेश लिहा",
    "शूज विशलिस्टमध्ये टाका",
    # form neighbours: filling/submitting a checkout
    # form is the same gated commit.
    "address form bhar do",
    "checkout form submit karo",
    "form madhe patta bhara",
    "फॉर्म में पता भरो",
    "coupon code form me dalo",
    "delivery address form me bharo",
    # messaging neighbours: a send stays a send.
    "mom ko hi message bhejo",
    "gift card ka code mom ko bhejo",
])
def test_round7_shopping_is_gated_operator_work(text):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.consequential is True, (text, p.slots)


@pytest.mark.parametrize("text", [
    "mummy boli wallet bank me transfer karo",
    "auto pay band kar diya tha",
    "coupon hataya tha kal",
    "warranty claim kaise karu",
    "gift message kya likhu soch raha hu",
    "gift note kya hai",
    "refund mode kab badlega",
    "quantity kitni hai cart me",
    "wishlist me kya hai",
    "price alert laga hai kya",
    "wallet limit kitni hai",
    "abhi coupon mat hatao",
    "auto pay band mat karo",
    "price alert mat lagao",
    "wallet freeze mat karo",
    "size change karu ya nahi soch raha hu",
    "bhai bola size badal do",
    "size badal diya tha",
    "warranty extend karu ya nahi",
    "gst number kya hai mera",
    "address delete karu ya nahi soch raha hu",
    "mom ko gift card mat bhejo",
    "gift card bhej diya tha mom ko",
    "mummy boli gift card bhej do",
    "form submit mat karo",
    "address form bhar diya tha",
    "checkout form kaise bharu",
    "tai mhanali coupon kadh",
    "coupon kadhla hota kal",
    "wishlist madhe kay aahe",
    "वॉलेट बैंक में ट्रांसफर कर दिया था",
    "कूपन हटाया था",
    "अभी कूपन मत हटाओ",
    "ताई म्हणाली कूपन काढ",
    "दादा म्हणाला साईज बदला",
    "साइज़ बदल दिया था",
])
def test_reported_question_round7_inert(text):
    p = parse(text)
    assert p.intent != "operator_task" or \
        p.consequential is False, (text, p.intent, p.slots)
    assert p.consequential is False, (text, p.slots)
    assert p.intent != "toggle_set", (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "jo size 10 ho wohi cart me dalo",
    "rating 4 se upar ho tabhi le lo",
    "coupon se total kam ho tabhi lagao",
    "warranty sasti ho tabhi jodo",
    "gift wrap free ho tabhi lagao",
    "refund bank me mile tabhi cancel karo",
    "size 10 mile tabhi order karo",
    "price 400 se kam ho tabhi le lo",
    "stock aaye tabhi order karo",
    "jo size 10 asel toch cart madhe taka",
    "coupon ne total kami hot asel tarach lava",
    "size 10 milala tarach order kara",
    "kimmat 400 peksha kami asel tarach ghe",
    "जो साइज़ 10 हो वही डालो",
    "कूपन से टोटल कम हो तभी लगाओ",
    "साइज़ 10 मिले तभी ऑर्डर करो",
    "जो साईज 10 असेल तोच टाका",
    "किंमत 400 पेक्षा कमी असेल तरच घे",
    "buy only if rating is above 4",
    "apply coupon only if total goes down",
    "order only when back in stock",
    "buy only if price drops below 400",
    "checkout pe jao lekin pay mat karo",
    "cart dekho lekin order mat karo",
])
def test_conditional_round7_keeps_its_condition(text):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.slots.get("constraints"), (text, p.intent, p.slots)
    assert p.consequential is True, (text, p.slots)


# -- autonomy floor ---------------------------------------------------

@pytest.mark.parametrize("label,kind", [
    ("Withdraw wallet balance", "payment"),
    ("Pause auto-pay", "payment"),
    ("Cancel mandate", "payment"),
    ("Set default card", "payment"),
    ("Update card expiry", "payment"),
    ("Delete address", "delete"),
    ("Add delivery instructions", "payment"),
    ("Remove coupon", "delete"),
    ("Apply coupon code", "payment"),
    ("Add GSTIN", "payment"),
    ("Claim warranty", "payment"),
    ("Extend warranty", "payment"),
    ("Add gift message", "payment"),
    ("Send gift card", "send"),
    ("Change refund mode", "payment"),
    ("Change quantity", "payment"),
    ("Set price alert", "payment"),
    ("Notify when in stock", "payment"),
    ("Add to wishlist", "payment"),
    ("Freeze wallet", "payment"),
    ("Increase wallet limit", "payment"),
    ("Pause subscription", "payment"),
])
def test_round7_money_floor(label, kind):
    goal = f"operator-step:click {label}"
    assert hard_floor_kind("browser", goal) == kind, goal


@pytest.mark.parametrize("goal,kind", [
    ("operator:wallet balance bank me transfer karo", "payment"),
    ("operator:coupon hatao", "delete"),
    ("operator:warranty claim karo", "payment"),
    ("operator:gift message likho", "payment"),
    ("operator:juna patta kadha", "payment"),
    ("operator:subscription rok do", "payment"),
])
def test_round7_operator_goal_floor(goal, kind):
    assert hard_floor_kind("browser", goal) == kind, goal


@pytest.mark.parametrize("goal", [
    "operator-step:click Wallet history",
    "operator-step:click Coupon details",
    "operator-step:click Warranty claim status",
    "operator-step:click Wishlist",
    "operator-step:click Price alerts",
    "operator-step:click Refund mode details",
    "operator-step:click GSTIN details",
    "operator-step:click Delivery instructions",
    "operator:track order 123",
])
def test_readonly_round7_not_floored(goal):
    assert hard_floor_kind("browser", goal) is None, goal


def test_standing_rule_binds_withdraw_amount_method():
    profile = Profile()
    profile.set_level("shopping_payments", AutonomyLevel.FREE)
    profile.standing_rules = [StandingRule(
        toggle="shopping_payments",
        action_pattern="operator:withdraw wallet 500 bank",
        cap=500)]
    gate = ProfileGate(profile)
    assert gate.check(
        "shopping_payments",
        "operator:withdraw wallet 500 bank",
        amount=500).allowed is True
    for changed, amount in (
            ("operator:withdraw wallet 500 upi", 500),
            ("operator:withdraw wallet 1500 bank", 1500),
            ("operator:top up wallet 500 bank", 500)):
        d = ProfileGate(profile).check(
            "shopping_payments", changed, amount=amount)
        assert d.allowed is False and d.needs_approval is True, changed


# -- labels -----------------------------------------------------------

@pytest.mark.parametrize("label", [
    "Withdraw wallet balance", "Pause auto-pay",
    "Cancel mandate", "Set default card",
    "Update card expiry", "Delete address",
    "Add delivery instructions", "Remove coupon",
    "Apply coupon code", "Add GSTIN", "Claim warranty",
    "Extend warranty", "Add gift message",
    "Send gift card", "Change refund mode",
    "Change quantity", "Set price alert",
    "Notify when in stock", "Freeze wallet",
    "Increase wallet limit", "Pause subscription",
])
def test_round7_purchase_cta(label):
    assert is_purchase_cta(label) is True, label
    assert is_consequential_label(label) is True, label


@pytest.mark.parametrize("label", [
    "Wallet history", "Coupon details",
    "Warranty claim status", "Wishlist", "Price alerts",
    "Refund mode details", "GSTIN details",
    "Delivery instructions",
])
def test_round7_readonly_labels(label):
    assert is_purchase_cta(label) is False, label
    assert is_consequential_label(label) is False, label


# -- executor verify: round7 read-backs -------------------------------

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
    ("Withdraw wallet balance", "Wallet withdrawal failed"),
    ("Withdraw wallet balance ₹500",
     "₹200 transferred to your bank account"),
    ("Pause auto-pay", "Auto-pay could not be paused"),
    ("Cancel mandate", "Mandate could not be cancelled"),
    ("Set default card", "Default card could not be changed"),
    ("Update card expiry", "Card expiry could not be updated"),
    ("Delete address", "Address could not be deleted"),
    ("Add delivery instructions",
     "Delivery instructions could not be saved"),
    ("Remove coupon", "Coupon could not be removed"),
    ("Add GSTIN", "GSTIN could not be saved"),
    ("Claim warranty", "Warranty claim rejected"),
    ("Extend warranty", "Warranty could not be extended"),
    ("Add gift message", "Gift message could not be saved"),
    ("Send gift card", "Gift card could not be sent"),
    ("Change refund mode", "Refund mode could not be changed"),
    ("Change refund mode to bank", "Refund will go to wallet"),
    ("Change quantity to 3", "Quantity updated to 2"),
    ("Change size to 10", "Size changed to 9"),
    ("Set price alert", "Price alert could not be set"),
    ("Notify when in stock", "Notification could not be set"),
    ("Freeze wallet", "Wallet could not be frozen"),
    ("Increase wallet limit", "Wallet limit could not be increased"),
    ("Pause subscription", "Subscription could not be paused"),
    ("Add to Cart", "Added to cart: Red Shoes size 9, total ₹499"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. Delivery charge added ₹79"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. EMI plan added ₹99/month"),
    ("Add to Cart",
     "Added to cart: Blue Shoes size 9. Subscription created"),
    ("Pay with card",
     "Payment successful. Wallet balance used ₹499"),
    ("Pay now", "Payment successful. Card charged twice"),
    ("Apply Coupon",
     "Coupon applied. Delivery charge added ₹79, total ₹578"),
    ("Remove coupon", "Coupon removed. Total ₹499. Enter OTP to confirm"),
])
def test_round7_failure_readback_is_failure(target, after_text):
    assert verify(RoutineStep("click", target), after_text) is False, \
        (target, after_text)


@pytest.mark.parametrize("target,after_text", [
    ("Withdraw wallet balance",
     "₹500 transferred to your bank account"),
    ("Pause auto-pay", "Auto-pay paused for this month"),
    ("Cancel mandate", "UPI mandate cancelled"),
    ("Set default card", "Office card is now your default card"),
    ("Update card expiry", "Card expiry updated"),
    ("Delete address", "Old address deleted"),
    ("Add delivery instructions", "Delivery instructions saved"),
    ("Remove coupon", "Coupon removed, total ₹499"),
    ("Add GSTIN", "GSTIN saved to your profile"),
    ("Claim warranty", "Warranty claim filed successfully"),
    ("Extend warranty", "Warranty extended by one year"),
    ("Add gift message", "Gift message added"),
    ("Send gift card", "Gift card sent to mom"),
    ("Change refund mode", "Refund mode changed to bank"),
    ("Change quantity to 3", "Quantity updated to 3"),
    ("Change size to 10", "Size changed to 10"),
    ("Set price alert", "Price alert set for Blue Shoes"),
    ("Notify when in stock",
     "You will be notified when back in stock"),
    ("Freeze wallet", "Wallet frozen"),
    ("Increase wallet limit", "Wallet limit increased"),
    ("Pause subscription", "Subscription paused for 2 months"),
    ("Add to wishlist", "Added to wishlist: Blue Shoes"),
    ("Pay with card", "Payment successful via card"),
    ("Apply Coupon", "Coupon applied. Total ₹449"),
])
def test_round7_success_readback_passes(target, after_text):
    assert verify(RoutineStep("click", target), after_text) is True, \
        (target, after_text)


def test_wrong_address_expect_never_passes():
    step = RoutineStep("click", "Place Order",
                       expect="Delivery to Home")
    assert verify(
        step, "Order confirmed. Delivery to Office") is False


def test_otp_expect_never_passes_round7():
    step = RoutineStep("click", "Withdraw wallet balance",
                       expect="Transferred to bank")
    assert verify(
        step, "Transferred to bank. Enter OTP to confirm") is False


# -- dialogs never click the round7 commit ----------------------------

@pytest.mark.parametrize("title,texts,buttons,goal,commit", [
    ("Wallet", ["Withdraw wallet balance to bank?"],
     ["Withdraw", "Cancel"], "cart dekho", "withdraw"),
    ("Mandate", ["Cancel UPI mandate?"],
     ["Cancel mandate", "Keep"], "order dekho", "cancel mandate"),
    ("Coupon", ["Remove coupon and pay ₹499?"],
     ["Remove coupon", "Cancel"], "cart dekho", "remove coupon"),
    ("Warranty", ["Extend warranty for ₹299?"],
     ["Extend warranty", "No thanks"], "shoes dekho",
     "extend warranty"),
    ("Gift", ["Send gift card to mom?"],
     ["Send gift card", "Cancel"], "offers dekho", "send gift card"),
    ("Refund", ["Change refund to wallet instead of bank?"],
     ["Refund to wallet", "Cancel"], "return dekho",
     "refund to wallet"),
    ("Quantity", ["Increase quantity to 3?"],
     ["Increase quantity", "Cancel"], "cart dekho",
     "increase quantity"),
    ("EMI", ["Add EMI plan ₹99/month?"],
     ["Add EMI", "No thanks"], "shoes dekho", "add emi"),
    ("Delete address", ["Delete saved address?"],
     ["Delete address", "Cancel"], "address dekho",
     "delete address"),
    ("Freeze", ["Freeze wallet?"],
     ["Freeze wallet", "Cancel"], "wallet dekho", "freeze wallet"),
    ("Gift message", ["Add gift message for ₹30?"],
     ["Add gift message", "No thanks"], "shoes dekho",
     "add gift message"),
    ("GSTIN", ["Save GSTIN to profile?"],
     ["Save GSTIN", "Cancel"], "profile dekho", "save gstin"),
    ("Price alert",
     ["Set price alert and enable notifications?"],
     ["Set alert", "Cancel"], "shoes dekho", "set alert"),
    ("Default card", ["Make this your default card?"],
     ["Set default card", "Cancel"], "cards dekho",
     "set default card"),
])
def test_dialog_never_clicks_round7_commit(
        title, texts, buttons, goal, commit):
    d = classify_dialog(
        DialogSnapshot(title=title, texts=texts, buttons=buttons),
        goal=goal)
    assert not (d.action == "click" and d.button == commit), \
        (title, d)
