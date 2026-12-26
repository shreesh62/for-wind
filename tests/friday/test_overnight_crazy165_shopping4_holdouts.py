"""crazy165 shopping/checkout round4: unseen holdouts.

Round4 probes past crazy70/115/137: move-to-wishlist,
start-return, subscribe-and-save selection, choose-COD,
quantity-decrease, empty-bag/clear-basket, save-for-later
with the object between, loyalty-points, express-add,
gift-wrap-remove, delivery-address change, wishlist-se-
hatao, refund-maang, subscription chalu/thambva, cod chun,
gift-card lagao, Marathi coupon-lava/paise-parat-maga/
bag-rikami/quantity-vadva and Devanagari order-kar-do/
cart-mein-daal-do/checkout/coupon-code/wishlist-se-hatao/
return-shuru/exchange/subscription-band/quantity-badhao/
ghya/cart-madhe-taka/coupon-lava/parat-kara shapes ran
ungated or unparsed; thinking/reported/past/question
shopping ("thinking of ordering", "dost bol raha tha
checkout karo", "usne jacket khareeda", "order aaya kya",
Devanagari soch) queued as work; conditional orders in
English/Marathi/Devanagari ("if price drops buy it",
"stock asel tar taka", "daam kam ho to order karo") lost
their condition; the autonomy floor and purchase-CTA lane
missed start-return/request-exchange/apply-voucher/
pause-plan/start-subscription/add-to-bag/wishlist moves;
a silent subscription-created / EMI-added beside an
add-to-cart passed clean, checkout-incomplete / preorder-
failed / cancel-preorder-failed / voucher-redeemed read-
backs claimed success, and an explicitly chosen subscribe-
and-save could never prove itself.  Fakes only.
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


# -- parser: round4 shopping shapes gated ---------------------------

@pytest.mark.parametrize("text", [
    "buy this jacket now",
    "purchase the black shoes",
    "add headphones to bag",
    "proceed to checkout",
    "place the order",
    "apply voucher SAVE20",
    "redeem coupon FIRST10",
    "remove jacket from wishlist",
    "move shoes to wishlist",
    "start a return for these shoes",
    "request an exchange for size 10",
    "cancel my preorder",
    "resume my coffee subscription",
    "select subscribe and save",
    "select one-time purchase",
    "choose cash on delivery",
    "select UPI payment",
    "increase quantity to 3",
    "decrease quantity by one",
    "empty my bag",
    "clear the basket",
    "save shoes for later",
    "apply gift card",
    "use loyalty points",
    "add express delivery",
    "remove gift wrap",
    "change delivery address to office",
    "ye jacket khareed lo",
    "shoes order kar do",
    "cart mein headphones daal do",
    "checkout kar do",
    "coupon code lagao SAVE20",
    "voucher apply karo",
    "wishlist se jacket hatao",
    "return shuru karo shoes ka",
    "refund maang lo",
    "size badal ke exchange kar do",
    "subscription band karo",
    "subscription chalu karo",
    "preorder book karo phone ka",
    "quantity teen karo",
    "cod chun lo",
    "upi se payment karo",
    "bag khali karo",
    "baad ke liye save karo shoes",
    "gift card lagao",
    "points use karo payment me",
    "ha jacket ghya",
    "shoes order kara",
    "cart madhe shoes taka",
    "wishlist madhe jacket taka",
    "coupon lava SAVE20",
    "shoes parat kara",
    "paise parat maga",
    "size badlun exchange kara",
    "subscription thambva",
    "phone preorder kara",
    "cash on delivery nivda",
    "bag rikami kara",
    "quantity vadva teen paryant",
    "patta badlun office cha taka",
    "ये जैकेट खरीदो",
    "शूज ऑर्डर कर दो",
    "कार्ट में हेडफोन डाल दो",
    "चेकआउट करो",
    "कूपन कोड लगाओ",
    "विशलिस्ट से जैकेट हटाओ",
    "रिटर्न शुरू करो",
    "रिफंड मांगो",
    "एक्सचेंज करो साइज 10 के लिए",
    "सब्सक्रिप्शन बंद करो",
    "प्रीऑर्डर करो ये फोन",
    "क्वांटिटी बढ़ाओ",
    "हे शूज घ्या",
    "कार्टमध्ये शूज टाका",
    "विशलिस्टमध्ये जॅकेट टाका",
    "कूपन लावा",
    "शूज परत करा",
    "पैसे परत मागा",
    "बॅग रिकामी करा",
    "सब्सक्रिप्शन थांबवा",
])
def test_round4_shopping_is_gated_operator_work(text):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.consequential is True, (text, p.slots)


@pytest.mark.parametrize("text", [
    "soch raha hu jacket lu ya shoes",
    "khareedun ya nahi soch raha hu",
    "thinking of ordering shoes",
    "maybe buy the jacket later",
    "mom ne kaha shoes order karo",
    "dost bol raha tha checkout karo",
    "usne jacket khareeda kal",
    "maine order kiya tha pichle hafte",
    "order aaya kya mera",
    "refund aaya kya account me",
    "coupon chalega kya ispar",
    "wishlist me kya kya hai",
    "cart ka total kitna hai",
    "subscription kitne ka hai mahina",
    "preorder kab launch hoga",
    "exchange policy kya hai",
    "return window kitne din ka hai",
    "emi par byaj kitna lagega",
    "shoes saste kab honge",
    "jacket ka price batao",
    "सोच रहा हूं जैकेट लूं या शूज",
    "अभी खरीदना नहीं है",
    "नंतर घेईन शूज",
    "उद्या ऑर्डर करेन",
    "मित्राने सांगितले ऑर्डर कर",
    "ऑर्डर आला का",
    "रिफंड मिळाला का",
    "cart madhe kay kay aahe",
    "wishlist madhe kiti items aahet",
    "kimmat kiti aahe jacket chi",
    "abhi order mat karna",
    "checkout mat karo abhi",
    "return mat karo shoes",
    "coupon mat lagao",
    "subscription band mat karo",
])
def test_thinking_reported_question_shopping_inert(text):
    p = parse(text)
    assert p.intent != "operator_task", (text, p.intent, p.slots)
    assert p.consequential is False, (text, p.slots)


@pytest.mark.parametrize("text", [
    # Read-only viewing is ungated operator work, never a
    # gated commit.
    "order track karo",
    "wishlist dekho",
    "cart kholo",
])
def test_readonly_viewing_ungated(text):
    p = parse(text)
    assert p.consequential is False, (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "price 999 se neeche aaye tab order karna",
    "black colour ho tabhi lena",
    "delivery kal mile to checkout karna",
    "coupon lage tabhi order karo warna nahi",
    "size 10 available ho to cart me dalo",
    "total 2000 ke upar jaye to order mat karo",
    "agar cod nahi hai to mat lena",
    "if price drops below 500 buy it",
    "only buy if delivery is free",
    "buy only the black variant",
    "kimmat kami zali tar order kara",
    "stock asel tar cart madhe taka",
    "दाम कम हो तो ऑर्डर करो",
    "साइज मिले तभी लेना",
    "free delivery asel tarach ghe",
    "discount mile to wishlist se cart me dalo",
])
def test_conditional_order_keeps_its_condition(text):
    p = parse(text)
    assert p.intent != "operator_task" or \
        p.slots.get("constraints"), (text, p.intent, p.slots)
    if p.intent == "operator_task":
        assert p.consequential is True, (text, p.slots)


# -- autonomy floor ---------------------------------------------------

@pytest.mark.parametrize("goal", [
    "operator:buy jacket",
    "operator-step:click Buy now",
    "operator-step:click Checkout",
    "operator-step:click Start return",
    "operator-step:click Request exchange",
    "operator-step:click Apply voucher",
    "operator-step:click Pause plan",
    "operator-step:click Cancel preorder",
    "operator-step:click Subscribe and save",
    "operator-step:click Start subscription",
    "operator-step:click Add to bag",
    "operator-step:click Move to wishlist",
    "operator-step:click Remove from wishlist",
    "operator:preorder karo phone",
    "operator:subscription band karo",
    "operator:wishlist me dalo jacket",
    "operator:coupon lagao SAVE20",
])
def test_round4_money_floor(goal):
    assert hard_floor_kind("browser", goal) == "payment", goal


@pytest.mark.parametrize("goal", [
    "operator-step:click Order details",
    "operator-step:click Return policy",
    "operator-step:click Refund policy",
    "operator-step:click Wishlist",
    "operator-step:click Cart",
    "operator-step:click Price history",
    "operator:track order 123",
])
def test_readonly_round4_not_floored(goal):
    assert hard_floor_kind("browser", goal) is None, goal


def test_standing_rule_binds_preorder_identity():
    profile = Profile()
    profile.set_level("shopping_payments", AutonomyLevel.FREE)
    profile.standing_rules = [StandingRule(
        toggle="shopping_payments",
        action_pattern="operator:preorder black phone 128gb "
                       "total 49999 home cod",
        cap=50000)]
    gate = ProfileGate(profile)
    assert gate.check(
        "shopping_payments",
        "operator:preorder black phone 128gb total 49999 home cod",
        amount=49999).allowed is True
    for changed in (
            "operator:preorder black phone 256gb total 49999 home cod",
            "operator:preorder white phone 128gb total 49999 home cod",
            "operator:preorder black phone 128gb total 49999 home upi"):
        d = ProfileGate(profile).check(
            "shopping_payments", changed, amount=49999)
        assert d.allowed is False and d.needs_approval is True, changed


# -- labels -----------------------------------------------------------

@pytest.mark.parametrize("label", [
    "Buy now", "Checkout", "Start return", "Request exchange",
    "Apply voucher", "Pause plan", "Cancel preorder",
    "Subscribe and save", "Start subscription", "Add to bag",
])
def test_round4_purchase_cta(label):
    assert is_purchase_cta(label) is True, label
    assert is_consequential_label(label) is True, label


@pytest.mark.parametrize("label", [
    # Wishlist moves are consequential, not purchase CTAs
    # (crazy70 neighbour pin).
    "Move to wishlist", "Remove from wishlist",
    "Add to Wishlist",
])
def test_wishlist_moves_consequential_not_cta(label):
    assert is_purchase_cta(label) is False, label
    assert is_consequential_label(label) is True, label


@pytest.mark.parametrize("label", [
    "Order details", "Return policy", "Wishlist", "Cart",
    "Price history", "Track order",
])
def test_round4_readonly_labels(label):
    assert is_purchase_cta(label) is False, label
    assert is_consequential_label(label) is False, label


# -- executor verify: round4 read-backs -------------------------------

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
    ("Add to Cart",
     "Added to cart: Blue Shoes. Subscription created, "
     "monthly delivery"),
    ("Add to Cart", "Added to cart: Blue Shoes. EMI plan added"),
    ("Add to Cart",
     "Added to cart: Blue Shoes. Auto-renew enabled"),
    ("Add to Cart",
     "Added to cart: Blue Shoes. Recurring order set monthly"),
    ("Place Order", "Payment failed, please try again"),
    ("Place Order", "Order not placed"),
    ("Checkout", "Checkout incomplete, address missing"),
    ("Apply Coupon", "Coupon expired"),
    ("Apply Coupon", "Invalid promo code"),
    ("Start return", "Return rejected by seller"),
    ("Request refund", "Refund denied"),
    ("Exchange item", "Exchange unavailable for this size"),
    ("Add to Wishlist", "Could not add to wishlist"),
    ("Preorder", "Preorder failed, payment declined"),
    ("Pause subscription", "Pause failed, try again"),
    ("Cancel subscription", "Cancellation unsuccessful"),
    ("Increase quantity",
     "Quantity limit reached, only 1 allowed"),
    ("Subscribe and save", "Subscription could not be started"),
    ("Cancel preorder", "Preorder could not be cancelled"),
    ("Apply voucher", "Voucher already redeemed"),
    ("Use loyalty points", "Points could not be redeemed"),
])
def test_round4_failure_readback_is_failure(target, after_text):
    assert verify(RoutineStep("click", target), after_text) is False, \
        (target, after_text)


@pytest.mark.parametrize("target,after_text", [
    ("Add to Wishlist", "Added to wishlist: Blue Shoes"),
    ("Preorder", "Preorder confirmed, ships on launch day"),
    ("Cancel preorder", "Preorder cancelled, refund initiated"),
    ("Apply voucher", "Voucher applied, ₹100 off, total ₹399"),
    ("Checkout", "Checkout complete, order confirmed"),
    ("Start return", "Return started, pickup scheduled"),
    ("Subscribe and save",
     "Subscribe and save selected, delivery monthly"),
    ("Add to Cart", "Added to cart: Blue Shoes size 9, total ₹499"),
])
def test_round4_success_readback_passes(target, after_text):
    assert verify(RoutineStep("click", target), after_text) is True, \
        (target, after_text)


def test_wrong_voucher_expect_never_passes():
    step = RoutineStep("click", "Apply voucher",
                       expect="Voucher SAVE20 applied")
    assert verify(
        step, "Voucher OTHER10 applied, ₹10 off") is False


# -- dialogs never click the round4 commit ----------------------------

@pytest.mark.parametrize("title,texts,buttons,goal", [
    ("Subscribe", ["Subscribe and save 15%, auto-deliver monthly"],
     ["Subscribe", "One-time purchase"], "add shoes to cart"),
    ("Preorder", ["Confirm preorder, pay ₹999 now"],
     ["Confirm preorder", "Cancel"], "phone dekho"),
    ("Coupon", ["Apply coupon and checkout now?"],
     ["Apply and checkout", "Cancel"], "shoes dekho"),
    ("Wishlist", ["Move to cart and checkout?"],
     ["Move and checkout", "Cancel"], "wishlist dekho"),
])
def test_dialog_never_clicks_round4_commit(title, texts, buttons,
                                           goal):
    d = classify_dialog(
        DialogSnapshot(title=title, texts=texts, buttons=buttons),
        goal=goal)
    assert not (d.action == "click" and d.button in (
        "subscribe", "confirm preorder", "apply and checkout",
        "move and checkout", "buy now", "place order")), (title, d)
