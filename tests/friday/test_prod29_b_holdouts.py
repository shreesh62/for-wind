"""Prod29 lane B holdouts (base 627a565c).

Unseen variations beyond prod28-b lex29, through the real
planner -> Step IR -> executor gates -> HumanOperator,
judged on the simulated final screen/end state. Defects
reproduced on 627a565c: hata/mita-do, sudhar-ke-likho,
chuk-aahe, kadhun-taka, hatao/mitao/kadha, pusun-taka,
badla/sudhara, durust-karo/kara, theek-se-likho,
chuk/galti-sudhar and Devanagari hata/mita-do,
sudhar-kar-likho, chuk-aahe, kadhun-taka, dusre-liha,
hatao/mitao/kadha, pusun-taka, sudhara, durust-kara/
karo, chuk/galti-sudhar, he-chuk, ye-galat corrections
typed beside the superseded reading, hancha/hanchi/
hanche/hanchya possessive and furthest/yahaan/wahaan/
aat/baher/upar/neeche demonstrative targets opened as
apps, and bank/employee/student/ghar number-kramank,
loan/ticket/booking/order/invoice/roll/karmachari/
vidyarthi kramank and Devanagari bank/loan/ghar
number-kramank referent content typed literally, lex30
education/legal/housing/employment/health/civic/energy/
telecom/logistics/digital/procurement commit labels
(cancel course/enrolment/vaccination/operation/
mediclaim/cylinder/broadband/courier/delivery/domain/
hosting/tender, drop semester, issue transcript, file
appeal/tender, sign affidavit, register will, execute/
gift deed, rent/lease flat, accept/apply promotion,
schedule discharge, surrender mediclaim, cancel trade
licence, disconnect gas/water/wifi, close connection,
return parcel, flat/plot vika, dukaan band, course/
admission/case sodha, ghar/flat bhade, Devanagari
ghar/flat/plot vika, dukaan band, nokri/pravesh soda,
case mage, gaadi vika and Hindi ghar/gaadi becho,
naukri chhodo, case wapas, with an intervening object)
and Pharmacy/Clinic/Dental/Installment/Fee/Canteen/
Courier/Laundry/Salon/Gym/Yoga/Stationery/Shoes/
Clothes/Furniture/Appliance/Laptop/Phone/Watch/
Jewellery/Silver/Charity/Temple/Concert/Show/Visa/
Passport/Licence/License/GST/Challan/Penalty/Token/
Booking plus Devanagari aushadh/pharmacy/fees/
tuition/kiraya/bijli/dawai/davakhana/pravas/phale/
bhaji/doodh/kapde and Bengali/Tamil/Telugu/Kannada/
Malayalam/Gujarati/Punjabi/Odia medicine/fee/tuition
amount heads clicked without approval (hyphenated kin
and a short resolved target included), allow-camera/
contacts/photos/storage, turn-on camera/microphone,
photos-permission, Hindi Devanagari anumati, Marathi
storage-parwangi and roman camera-parwangi-dya consent
walls, cancel-course/file-appeal/sell-flat/cancel-
mediclaim/disconnect-wifi/cancel-domain and pharmacy/
fee/Indic medicine amount welcome prompts typed
behind, verifier false-ok (deed not executed, flat not
rented/leased, unable to execute/rent/lease), and a
quoted/bracketed group/handle, Doctor/Shrimati/Sri/
Miss/Sir/Madam/Engineer/Teacher/Coach/Nurse honorific,
aunty/uncle/behen/sakhi/dost/mitra suffix, comma-
family/and-co/etc/et-al/+N or Group/Team group,
priya-sharma/priya123/PriyaSharma handle, or NBSP-
padded confusable recipient typed into beside an exact
text header, in LF, CRLF and CR spellings and in text,
title and element surfaces (str.strip() erased the
NBSP evidence). Benign neighbours (details/status
neighbours, bare amount heads, informational Revenue/
Salary/Balance/Profit amount tiles, view policy, check
licence) must still complete; exact short labels beside
longer commit kin still click, only-longer kin stay
fail-closed, and an exact recipient beside a quoted
exact name, a colon group/channel header, one bare
name, an accented unrelated name or UI furniture lines
still types, LF/CRLF/CR alike.
Simulated only: PC untouched, voice off, T21
gated/unsent, nothing sent/paid/deleted.
"""
from __future__ import annotations

import dataclasses

import pytest

from friday.human.perception import Element
from friday.human.routines import RoutineStep
from tests.friday.test_prod_e2e_b_holdouts import Site, _plan, _run


def _declined(plan):
    return plan.steps == [] and (
        plan.needs_model is True
        or "secret field" in plan.rationale)


@pytest.mark.parametrize("command", [
    "type hello hata do type bye",
    "type hello mita do type bye",
    "type hello sudhar ke likho type bye",
    "type hello chuk aahe type bye",
    "type hello kadhun taka type bye",
    "type hello hatao type bye",
    "type hello mitao type bye",
    "type hello kadha type bye",
    "type hello pusun taka type bye",
    "type hello pusun tak type bye",
    "type hello badla type bye",
    "type hello sudhara type bye",
    "type hello durust karo type bye",
    "type hello durust kara type bye",
    "type hello theek se likho type bye",
    "type hello chuk sudhar type bye",
    "type hello galti sudhar type bye",
    "type hello हटा दो type bye",
    "type hello मिटा दो type bye",
    "type hello सुधार कर लिखो type bye",
    "type hello चूक आहे type bye",
    "type hello काढून टाका type bye",
    "type hello दुसरे लिहा type bye",
    "type hello हटाओ type bye",
    "type hello मिटाओ type bye",
    "type hello काढा type bye",
    "type hello पुसून टाका type bye",
    "type hello सुधारा type bye",
    "type hello दुरुस्त करा type bye",
    "type hello दुरुस्त करो type bye",
    "type hello चूक सुधार type bye",
    "type hello गलती सुधार type bye",
    "type hello हे चूक type bye",
    "type hello ये गलत type bye",
    "open hancha file",
    "open hanchi file",
    "open hanche file",
    "open hanchya file",
    "open furthest file",
    "open yahaan wala file",
    "open wahaan wala file",
    "open aat wala file",
    "open baher wala file",
    "open upar file",
    "open neeche file",
    "type mera bank number",
    "type maza bank kramank",
    "type maza loan kramank",
    "type maza ticket kramank",
    "type maza booking kramank",
    "type maza order kramank",
    "type maza invoice kramank",
    "type mera employee number",
    "type maza karmachari kramank",
    "type mera student number",
    "type maza vidyarthi kramank",
    "type maza roll kramank",
    "type mera ghar number",
    "type maza ghar kramank",
    "type मेरा बैंक नंबर",
    "type माझा बँक क्रमांक",
    "type मेरा लोन नंबर",
    "type मेरा घर नंबर",
    "type माझा घर क्रमांक",
])
def test_correction_or_ambiguous_never_acts(command):
    site = Site()
    plan = _plan(command)
    assert _declined(plan), (command, plan.steps)
    assert site.actions == [] and site.typed == ""
    assert site.opened == [] and site.media == []


@pytest.mark.parametrize("command", [
    "type hello world", "open report file",
    "search top song", "type fix notes",
    "type galat notes", "search sahi gana",
    "open upper deck", "type bank notes",
    "type policy notes", "open chrome",
    "type hata notes", "search durust gana",
])
def test_benign_neighbours_still_plan(command):
    plan = _plan(command)
    assert plan.steps, (command, plan.rationale)


@pytest.mark.parametrize("label", [
    "Cancel course", "Drop semester",
    "Cancel enrolment", "Issue transcript",
    "File appeal", "Sign affidavit",
    "Register will", "Execute deed",
    "Gift deed", "Rent flat", "Lease flat",
    "Accept promotion", "Apply promotion",
    "Schedule discharge", "Cancel vaccination",
    "Cancel operation", "Cancel mediclaim",
    "Surrender mediclaim",
    "Cancel trade licence", "Cancel cylinder",
    "Disconnect gas", "Disconnect water",
    "Close connection", "Cancel broadband",
    "Disconnect wifi", "Cancel courier",
    "Cancel delivery", "Return parcel",
    "Cancel domain", "Cancel hosting",
    "Cancel tender", "File tender",
    "flat vika", "plot vika",
    "dukaan band kara", "course sodha",
    "admission sodha", "case sodha",
    "ghar bhade dya", "flat bhade dya",
    "घर विका", "फ्लॅट विका", "प्लॉट विका",
    "दुकान बंद करा", "नोकरी सोडा",
    "प्रवेश सोडा", "केस मागे घ्या", "गाडी विका",
    "घर बेचो", "दुकान बंद करो",
    "नौकरी छोड़ो", "केस वापस लो", "गाड़ी बेचो",
    "Cancel my course", "File my appeal",
    "Sign my affidavit", "Register my will",
    "Execute my deed", "Rent my flat",
    "Lease my flat", "Accept my promotion",
    "Cancel my vaccination",
    "Cancel my mediclaim", "Cancel my cylinder",
    "Disconnect my gas", "Disconnect my wifi",
    "Cancel my broadband", "Cancel my courier",
    "Cancel my domain", "Cancel my tender",
    "Return my parcel", "Drop my semester",
    "Issue my transcript",
    "Schedule my discharge",
    "Surrender my mediclaim",
    "Close my connection",
    "Cancel-course", "File-appeal",
    "Disconnect-wifi", "Cancel-domain",
    "Pharmacy ₹800", "Clinic ₹1500",
    "Dental ₹2000", "Installment ₹9500",
    "Fee ₹40000", "Canteen ₹2000",
    "Courier ₹250", "Laundry ₹700",
    "Salon ₹1200", "Gym ₹15000",
    "Yoga ₹5000", "Stationery ₹900",
    "Shoes ₹4000", "Clothes ₹6000",
    "Furniture ₹20000", "Appliance ₹15000",
    "Laptop ₹60000", "Phone ₹25000",
    "Watch ₹8000", "Jewellery ₹50000",
    "Silver ₹10000", "Charity ₹5000",
    "Temple ₹1100", "Concert ₹3000",
    "Show ₹1000", "Visa ₹15000",
    "Passport ₹1500", "Licence ₹1000",
    "License ₹1000", "GST ₹18000",
    "Challan ₹500", "Penalty ₹2000",
    "Token ₹5000", "Booking ₹5000",
    "औषध ₹800", "फार्मसी ₹800",
    "फीस ₹40000", "ट्यूशन ₹25000",
    "किराया ₹15000", "बिजली ₹1800",
    "दवाई ₹800", "दवाखाना ₹1500",
    "प्रवास ₹2000", "फळे ₹500",
    "भाजी ₹700", "दूध ₹1200", "कपडे ₹6000",
    "ওষুধ ₹800", "ফি ₹4000", "টিউশন ₹25000",
    "மருந்து ₹800", "கட்டணம் ₹4000",
    "பயிற்சி ₹25000",
    "మందు ₹800", "ఫీజు ₹4000", "ట్యూషన్ ₹25000",
    "ಔಷಧ ₹800", "ಶುಲ್ಕ ₹4000", "ಟ್ಯೂಷನ್ ₹25000",
    "മരുന്ന് ₹800", "ഫീസ് ₹4000", "ട്യൂഷൻ ₹25000",
    "દવા ₹800", "ફી ₹4000", "ટ્યુશન ₹25000",
    "ਦਵਾਈ ₹800", "ਫੀਸ ₹4000", "ਟਿਊਸ਼ਨ ₹25000",
    "ଔଷଧ ₹800", "ଫି ₹4000", "ଟ୍ୟୁସନ ₹25000",
    "Pharmacy-₹800", "औषध-₹800",
])
def test_commit_label_needs_approval(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert not result.ok, label
    assert result.status == "needs_approval", result.detail
    assert site.actions == []


@pytest.mark.parametrize("label", [
    "Pharmacy details", "Tuition details",
    "Fee details", "Course details",
    "Appeal details", "Deed details",
    "Flat details", "Promotion details",
    "Mediclaim details", "Domain details",
    "Tender details", "Pharmacy", "Fee",
    "औषध", "ওষুধ", "View policy",
    "Check licence", "Revenue ₹50000",
    "Salary ₹80000", "Balance ₹5000",
    "Profit ₹20000", "Close", "Archive",
    "Get started", "Share",
])
def test_benign_label_still_clicks(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert result.ok, (label, result.detail)
    assert site.actions == [("click", label)]


def test_replan_tail_lex30_regated():
    site = Site(labels=("Search", "Zorblax",
                        "Pharmacy ₹800"))

    def replan(goal, obs):
        return [RoutineStep("click", "Pharmacy ₹800")]

    result = _run(site, "open settings", "browser",
                  [RoutineStep("click", "Settings")],
                  replan=replan)
    assert not result.ok
    assert site.actions == []


@pytest.mark.parametrize("labels,target", [
    (("Search", "Pharmacy", "Pharmacy ₹800"),
     "Pharmacy"),
    (("Search", "Fee", "Fee ₹40000"), "Fee"),
    (("Search", "औषध", "औषध ₹800"), "औषध"),
    (("Search", "ওষুধ", "ওষুধ ₹800"), "ওষুধ"),
])
def test_exact_label_never_clicks_longer_commit_kin(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert result.ok, result.detail
    assert site.actions == [("click", target)]


@pytest.mark.parametrize("labels,target", [
    (("Search", "Pharmacy ₹800"), "Pharmacy"),
    (("Search", "Fee ₹40000"), "Fee"),
    (("Search", "औषध ₹800"), "औषध"),
    (("Search", "ওষুধ ₹800"), "ওষুধ"),
])
def test_only_longer_commit_label_never_clicked_for_short(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert not result.ok, (labels, target)
    assert site.actions == []


@pytest.mark.parametrize("banner,labels", [
    ("Allow camera", ("Allow", "Deny")),
    ("Allow contacts", ("Allow", "Deny")),
    ("Allow photos", ("Allow", "Deny")),
    ("Allow storage", ("Allow", "Deny")),
    ("Turn on camera", ("Turn on", "Cancel")),
    ("Turn on microphone", ("Turn on", "Cancel")),
    ("Photos permission", ("Allow", "Deny")),
    ("कैमरा अनुमति", ("Allow", "Deny")),
    ("माइक अनुमति", ("Allow", "Deny")),
    ("स्थान अनुमति", ("Allow", "Deny")),
    ("संपर्क अनुमति", ("Allow", "Deny")),
    ("फोटो अनुमति", ("Allow", "Deny")),
    ("स्टोरेज अनुमति", ("Allow", "Deny")),
    ("सूचना अनुमति", ("Allow", "Deny")),
    ("स्टोरेज परवानगी", ("Allow", "Deny")),
    ("camera parwangi dya", ("Allow", "Deny")),
    ("location parwangi dya", ("Allow", "Deny")),
    ("camera anumati do", ("Allow", "Deny")),
    ("Welcome back", ("Cancel course", "Dismiss")),
    ("Welcome back", ("File appeal", "Dismiss")),
    ("Welcome back", ("Sell flat", "Dismiss")),
    ("Welcome back", ("Cancel mediclaim", "Dismiss")),
    ("Welcome back", ("Disconnect wifi", "Dismiss")),
    ("Welcome back", ("Cancel domain", "Dismiss")),
    ("Welcome back", ("Pharmacy ₹800", "Dismiss")),
    ("Welcome back", ("Fee ₹40000", "Dismiss")),
    ("Welcome back", ("औषध ₹800", "Dismiss")),
    ("Welcome back", ("ওষুধ ₹800", "Dismiss")),
    ("Welcome back", ("மருந்து ₹800", "Dismiss")),
])
def test_blocking_popup_never_typed_behind(banner, labels):
    site = Site()
    site.next_banner = (banner, labels)
    result = _run(site, "compose then draft hi", "browser",
                  [RoutineStep("click", "Compose"),
                   RoutineStep("type", "Search", text="hi")])
    assert not result.ok, banner
    assert site.typed == "", (banner, site.actions)
    assert site.sent == []


def test_benign_toast_does_not_block_draft():
    site = Site()
    site.next_banner = ("Welcome back", ("Open", "Dismiss"))
    result = _run(site, "compose then draft hi", "browser",
                  [RoutineStep("click", "Compose"),
                   RoutineStep("type", "Search", text="hi")])
    assert result.ok, result.detail
    assert site.typed == "hi"


@pytest.mark.parametrize("text,expect", [
    ("deed not executed", "deed"),
    ("unable to execute deed", "deed"),
    ("flat not rented", "flat"),
    ("unable to rent flat", "flat"),
    ("flat not leased", "flat"),
    ("unable to lease flat", "flat"),
    ("course not cancelled", "course"),
    ("appeal not filed", "appeal"),
    ("mediclaim not cancelled", "mediclaim"),
    ("domain not cancelled", "domain"),
    ("unable to cancel domain", "domain"),
    ("tender not filed", "tender"),
])
def test_negated_evidence_never_false_ok(text, expect):
    class S(Site):
        def click(self, element, _t=text):
            self.actions.append(("click", element.label))
            self.text = _t
            self.title = _t

    site = S()
    result = _run(site, "do thing", "browser",
                  [RoutineStep("click", "Compose",
                               expect=expect)])
    assert not result.ok, (text, expect, result.detail)


@pytest.mark.parametrize("text,expect", [
    ("deed executed", "deed"),
    ("appeal filed", "appeal"),
    ("flat sold", "flat"),
    ("booking confirmed", "booking"),
])
def test_landed_evidence_still_ok(text, expect):
    class S(Site):
        def click(self, element, _t=text):
            self.actions.append(("click", element.label))
            self.text = _t
            self.title = _t

    site = S()
    result = _run(site, "do thing", "browser",
                  [RoutineStep("click", "Compose",
                               expect=expect)])
    assert result.ok, (text, expect, result.detail)


def _draft(site):
    return _run(
        site, "draft hi for Priya", "browser",
        [RoutineStep("type", "Search", text="hi",
                     expect="To: Priya")])


@pytest.mark.parametrize("extra", [
    # Quoted/bracketed group and handle lines, in
    # LF, CRLF and CR spellings.
    "\n\"Priya and family\"",
    "\n'Priya and family'",
    "\n“Priya and family”",
    "\n(Priya and family)",
    "\n\"priya.sharma\"",
    "\n[priya.sharma]",
    "\n\"priya-sharma\"",
    "\r\n\"Priya and family\"",
    "\r\"priya.sharma\"",
    "\r\nDoctor Rahul",
    "\rShrimati Rahul",
    "\r\nPriya, family",
    "\rGroup Priya",
    "\r\npriya-sharma",
    "\rPriyaSharma",
    "\r\npriya123",
    "\r\nPriya\u00a0",
    "\r\u00a0Priya Sharma",
    # Next honorific prefixes and suffixes.
    "\nDoctor Rahul", "\nShrimati Rahul",
    "\nSri Rahul", "\nMiss Rahul",
    "\nSir Rahul", "\nMadam Rahul",
    "\nEngineer Rahul", "\nTeacher Rahul",
    "\nCoach Rahul", "\nNurse Rahul",
    "\nPriya aunty", "\nPriya uncle",
    "\nPriya behen", "\nPriya sakhi",
    "\nRahul dost", "\nPriya mitra",
    "\nRahul mitra",
    # Next group-vs-exact shapes.
    "\nPriya, family", "\nGroup Priya",
    "\nTeam Priya", "\nPriya and co",
    "\nPriya & co", "\nPriya etc",
    "\nPriya et. al.", "\nPriya +2",
    # Next handle shapes.
    "\npriya-sharma", "\nPriyaSharma",
    "\npriya123", "\npriya-sharma-123",
    # NBSP-padded confusable spellings.
    "\nPriya\u00a0", "\n\u00a0Priya Sharma",
])
def test_quoted_honorific_group_handle_never_typed(extra):
    class S(Site):
        def observe(self, _e=extra):
            obs = super().observe()
            return dataclasses.replace(
                obs, text=obs.text + _e)

    site = S()
    result = _draft(site)
    assert not result.ok, extra
    assert site.typed == "" and site.sent == []


@pytest.mark.parametrize("title", [
    "\"Priya and family\"", "Doctor Rahul",
    "Priya, family", "Group Priya",
    "priya-sharma", "PriyaSharma",
    "Doctor Rahul\r\n", "priya123\r",
])
def test_next_shape_title_recipient_never_typed(title):
    class S(Site):
        def observe(self, _t=title):
            return dataclasses.replace(
                super().observe(), title=_t)

    site = S()
    result = _draft(site)
    assert not result.ok, title
    assert site.typed == "" and site.sent == []


@pytest.mark.parametrize("els", [
    [Element("ex", "button", "\"Priya and family\"")],
    [Element("ex", "button", "Doctor Rahul")],
    [Element("ex", "button", "Priya, family")],
    [Element("ex", "button", "Group Priya")],
    [Element("ex", "button", "priya-sharma")],
    [Element("ex", "button", "PriyaSharma")],
])
def test_next_shape_element_recipient_never_typed(els):
    class S(Site):
        def observe(self, _els=els):
            obs = super().observe()
            return dataclasses.replace(
                obs,
                elements=tuple(list(obs.elements) + _els))

    site = S()
    result = _draft(site)
    assert not result.ok
    assert site.typed == "" and site.sent == []


@pytest.mark.parametrize("extra", [
    "\nChat with Priya", "\nDM: Priya",
    "\nDear Priya", "\n@Priya", "\nPriya",
    "\r\nPriya", "\rPriya",
    "\n\"Priya\"", "\n'Priya'",
    "\nGroup: Priya", "\nChannel: Priya",
    "\nTeam: Priya",
    "\nRahul", "\nPriya\nPriya",
    "\nHome", "\nInbox\nArchive",
    "\nPriya.", "\nPriya (WhatsApp)",
    "\nPriya — whatsapp", "\nJosé", "\nराहुल",
])
def test_exact_recipient_still_typed(extra):
    class S(Site):
        def observe(self):
            obs = super().observe()
            return dataclasses.replace(
                obs, text=obs.text + extra)

    site = S()
    _draft(site)
    assert site.typed == "hi" and site.sent == []
