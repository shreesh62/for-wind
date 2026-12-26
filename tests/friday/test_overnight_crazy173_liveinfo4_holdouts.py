"""crazy173 live-info round4 holdouts (unseen, fakes only).

Round3 (crazy144) pinned reported/conditional inert, place
exactness, sponsored/wrong-entity/past vetoes, query
minimisation and own-tab identity.  This round probes the
next seams: thinking/opinion speech, Devanagari reported and
negated shapes (incl. mixed-script canonicalisation), bare
"kal" disambiguation by category, same-name city qualifiers
(Cambridge UK vs Massachusetts), train/flight number identity
in evidence, SEO/prediction/target lines, stale-in-text and
partial-snippet honesty, pronoun follow-up binding
(uski price / waha ka weather) without inventing an entity,
unit/timezone conversion labelling (IST, per-gram, duration),
and executor failure read-backs (no results, sign-in wall).
"""
from __future__ import annotations

from types import SimpleNamespace
from urllib.parse import unquote_plus

import pytest

from friday.conversation.live_info import (
    classify_live_info, compose_live_answer)
from friday.conversation.live_lookup import (
    LiveLookupLane, LiveLookupUnavailable, extract_results,
    minimise_query)
from friday.conversation.parser import parse

NOW = 1_800_000_000.0
SEARCH = "https://www.google.com/search?q=x"


class FakeSurface:
    def __init__(self, text="", url=None):
        self.text = text
        self.url = url
        self.opened = []

    def open(self, target):
        self.opened.append(target)
        if self.url is None:
            self.url = target
        return "evidence: navigated"

    def observe(self):
        return SimpleNamespace(text=self.text,
                               url=self.url or "",
                               title="Search")


def lane(surface, *, enabled=True, clock=lambda: NOW):
    return LiveLookupLane(
        surface_provider=lambda: surface,
        enabled_provider=lambda: enabled, clock=clock,
        private_terms_provider=lambda: (), timeout_s=5.0)


def _panel(tmp_path, surface=None):
    from friday.api.routes.panel import PanelState
    from friday.profile import (CredentialBroker, InMemoryBackend,
                                Profile, ProfileStore)
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()),
        surface=surface)
    calls = []
    panel.conversation.model_answer = (
        lambda text, **kw: calls.append(text) or "model guess 99")
    panel.conversation.clock = lambda: NOW
    return panel, calls


# -- A. new live shapes EN/HI/MR/Devanagari ---------------------------

@pytest.mark.parametrize("text,cat", [
    ("flight AI202 delayed hai kya", "transit"),
    ("AI202 flight ka status kya hai", "transit"),
    ("flight kab land hogi", "transit"),
    ("train 12951 kitni late hai", "transit"),
    ("12951 train running status", "transit"),
    ("metro chal rahi hai kya abhi", "transit"),
    ("bus late hai kya abhi", "transit"),
    ("who is winning the match right now", "score"),
    ("aaj sona kitne ka hai", "price"),
    ("chandi ka bhav batao", "price"),
    ("sensex kitne points par hai abhi", "price"),
    ("news mein kya chal raha hai abhi", "news"),
    ("aaj ki badi khabar kya hai", "news"),
    ("मुंबई लोकल चालू आहे का", "transit"),
    ("क्रिकेट स्कोअर किती आहे", "score"),
    ("सामना कोण जिंकत आहे", "score"),
    ("ठाण्यात आज पाऊस पडेल का", "weather"),
    ("आजची बातमी काय आहे", "news"),
    ("ठाण्यात ट्रॅफिक कसे आहे", "traffic"),
    ("उद्या हवामान कसे असेल", "weather"),
])
def test_new_live_shapes(text, cat):
    got = classify_live_info(text)
    assert got and got["category"] == cat, (text, got)
    assert parse(text).slots.get("needs_live_check") is True


# -- B. thinking / opinion / reported / conditional inert ------------

@pytest.mark.parametrize("text", [
    "soch raha hu gold price check karu",
    "soch raha hu kal mausam dekh lu",
    "main soch raha tha score dekhu",
    "i think gold price will rise tomorrow",
    "mere khayal se kal baarish hogi",
    "lagta hai kal traffic zyada hoga",
    "shayad aaj baarish ho jaye",
    "khayal aaya mausam kaisa hoga kal",
    "माँ ने कहा आज मौसम कैसा है",
    "आई म्हणाली आज हवामान कसे आहे",
    "त्याने विचारले स्कोअर किती आहे",
    "जर उद्या पाऊस पडला तर प्लॅन बदलू",
    "मौसम मत बताओ",
    "स्कोअर सांगू नको",
    "score nahi chahiye mujhe",
])
def test_thinking_reported_inert(text):
    assert classify_live_info(text) is None, text
    assert not parse(text).slots.get("needs_live_check"), text


@pytest.mark.parametrize("text,cat", [
    ("soch raha tha, ab batao gold price kya hai", "price"),
    ("i was wondering, what is the weather today", "weather"),
    ("mom ne pucha, mujhe batao aaj mausam kaisa hai",
     "weather"),
])
def test_direct_ask_after_thinking_still_live(text, cat):
    got = classify_live_info(text)
    assert got and got["category"] == cat, (text, got)


# -- C. kal / relative date disambiguation ----------------------------

@pytest.mark.parametrize("text,offset", [
    ("kal ka score batao", -1),
    ("kal ki news batao", -1),
    ("kal match hoga score batao", 1),
    ("kal ka mausam kaisa hoga", 1),
    ("kal baarish hui thi kya", -1),
    ("kal train late hogi kya", 1),
    ("parso score kya raha", -2),
    ("parso mausam kaisa hoga", 2),
    ("yesterday gold price kya tha", -1),
    ("aaj raat mausam kaisa hoga", 0),
])
def test_kal_disambiguation(text, offset):
    got = classify_live_info(text)
    assert got and got["date_offset_days"] == offset, (text, got)
    assert parse(text).slots.get("date_offset_days") == offset


# -- D. same-name place identity --------------------------------------

@pytest.mark.parametrize("text,place", [
    ("weather in Cambridge UK today", "Cambridge UK"),
    ("weather in Cambridge, UK today", "Cambridge UK"),
    ("weather in Cambridge, Massachusetts today",
     "Cambridge Massachusetts"),
    ("weather in Cambridge Massachusetts today",
     "Cambridge Massachusetts"),
    ("Hyderabad, Pakistan mein mausam kaisa hai",
     "Hyderabad Pakistan"),
    ("weather in York UK today", "York UK"),
    ("weather in New York USA today", "New York USA"),
    ("cambridge uk mein mausam kaisa hai", "Cambridge UK"),
    ("subah ka mausam kaisa tha aaj", None),
    ("wahan ka mausam batao", None),
])
def test_place_qualifier_exact(text, place):
    got = classify_live_info(text)
    assert got and got["place"] == place, (text, got)


# -- E. pronoun follow-up binding -------------------------------------

@pytest.mark.parametrize("text,cat", [
    ("uski price kya hai", "price"),
    ("waha ka weather kaisa hai", "weather"),
    ("wahan ka mausam batao", "weather"),
    ("tyachi kimmat kiti aahe", "price"),
    ("titla hawaman kasa aahe", "weather"),
    ("उसकी कीमत किती है", "price"),
    ("तिथलं हवामान कसं आहे", "weather"),
])
def test_pronoun_followup_marked(text, cat):
    p = parse(text)
    assert p.slots.get("live_followup") is True, (text, p.slots)
    assert p.slots.get("live_info") == cat, (text, p.slots)


def test_followup_binds_previous_entity(tmp_path):
    surface = FakeSurface("Reliance share price 2450 rupees\n")
    panel, calls = _panel(tmp_path, surface)
    panel.conversation.handle(
        "reliance share price kya hai", session="f1")
    out = panel.conversation.handle(
        "uski price kya hai", session="f1")
    assert calls == []
    # Bound to Reliance (literal pronoun search would find
    # no matching evidence); freshness cache may reuse.
    assert "2450" in out["answer"]
    assert "reliance" in unquote_plus(
        surface.opened[-1]).lower()


def test_followup_binds_previous_place(tmp_path):
    surface = FakeSurface("Thane weather today 29 degrees\n")
    panel, calls = _panel(tmp_path, surface)
    panel.conversation.handle(
        "Thane mein mausam kaisa hai", session="f2")
    out = panel.conversation.handle(
        "waha ka weather kaisa hai", session="f2")
    assert calls == []
    assert "29" in out["answer"]
    assert "thane" in unquote_plus(surface.opened[-1]).lower()


def test_followup_without_context_clarifies_no_search(tmp_path):
    surface = FakeSurface("Reliance share price 2450 rupees\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "uski price kya hai", session="f3")
    assert surface.opened == [] and calls == []
    assert out["status"] == "clarify"
    assert "2450" not in out["answer"]


def test_followup_category_mismatch_clarifies(tmp_path):
    surface = FakeSurface("Thane weather today 29 degrees\n")
    panel, calls = _panel(tmp_path, surface)
    panel.conversation.handle(
        "Thane mein mausam kaisa hai", session="f4")
    opened = len(surface.opened)
    out = panel.conversation.handle(
        "uski price kya hai", session="f4")
    assert len(surface.opened) == opened and calls == []
    assert out["status"] == "clarify"


# -- F. extract: identity / SEO / stale / wall ------------------------

def _extract(text, cat, query):
    return extract_results(text, url=SEARCH, category=cat,
                           query=query, fetched_at=NOW)


@pytest.mark.parametrize("text,cat,query,figure", [
    ("Cambridge UK weather today 18 degrees\n"
     "Cambridge Massachusetts weather today 24 degrees\n",
     "weather", "cambridge uk weather today", "18"),
    ("Hyderabad Pakistan weather today 38 degrees\n"
     "Hyderabad India weather today 33 degrees\n",
     "weather", "hyderabad india weather today", "33"),
    ("Flight AI202 delayed 2 hours lands 18:40 IST\n",
     "transit", "flight ai202 status", "18:40"),
    ("Train 12951 running late 40 minutes\n",
     "transit", "train 12951 status", "40"),
])
def test_extract_identity_kept(text, cat, query, figure):
    got = _extract(text, cat, query)
    joined = " ".join(r["text"] for r in got)
    assert figure in joined
    for wrong in ("24 degrees", "38 degrees"):
        if wrong not in text.split(figure)[0]:
            assert wrong not in joined


@pytest.mark.parametrize("text,cat,query", [
    ("Cambridge Massachusetts weather today 24 degrees\n",
     "weather", "cambridge uk weather today"),
    ("Hyderabad Pakistan weather today 38 degrees\n",
     "weather", "hyderabad india weather today"),
    ("Flight AI203 delayed 2 hours lands 18:40\n",
     "transit", "flight ai202 status"),
    ("Train 12952 running late 40 minutes\n",
     "transit", "train 12951 status"),
    ("Reliance share price target 3000 rupees by 2027 "
     "analysts say\n", "price", "reliance share price today"),
    ("Reliance share price prediction 9999 rupees\n",
     "price", "reliance share price today"),
    ("Best weather app download Thane 99 degrees\n",
     "weather", "thane weather today"),
    ("Thane weather top 10 places to visit 29 degrees\n",
     "weather", "thane weather today"),
    ("Thane weather 29 degrees updated 3 days ago\n",
     "weather", "thane weather today"),
    ("No results found for latest news\n",
     "news", "latest news"),
])
def test_extract_wrong_or_seo_or_stale_rejected(text, cat, query):
    with pytest.raises(LiveLookupUnavailable):
        _extract(text, cat, query)


def test_extract_seo_line_demoted_real_kept():
    got = _extract(
        "Reliance share price prediction 9999 rupees target\n"
        "Reliance share price 2450 rupees today\n",
        "price", "reliance share price today")
    joined = " ".join(r["text"] for r in got)
    assert "2450" in joined and "9999" not in joined


@pytest.mark.parametrize("text,cat,query", [
    ("Sign in to view Thane weather 29 degrees\n",
     "weather", "thane weather today"),
    ("Subscribe to read gold price 72500 rupees\n",
     "price", "gold price today"),
    ("Log in to view India score 300/5\n",
     "score", "india live score"),
])
def test_extract_wall_is_human_lane(text, cat, query):
    with pytest.raises(LiveLookupUnavailable) as err:
        _extract(text, cat, query)
    msg = err.value.user_message.lower()
    assert "wall" in msg or "sign" in msg or "subscribe" in msg
    assert "guess" in msg


# -- G. compose: units / IST / conflict / stale-in-text ---------------

def _res(text, source="Example", age=60, **kw):
    return {"text": text, "source": source,
            "fetched_at": NOW - age, **kw}


def test_compose_ist_conversion_labelled():
    ans, st = compose_live_answer(
        [_res("Match starts at 19:00 GMT")], category="score",
        query="match IST mein kab shuru hoga", now=NOW)
    assert st == "done"
    assert "00:30" in ans and "IST" in ans
    assert "agle din" in ans.lower()


def test_compose_ist_conversion_no_rollover():
    ans, _ = compose_live_answer(
        [_res("Flight lands 14:30 UTC")], category="transit",
        query="flight IST mein kab land hogi", now=NOW)
    assert "20:00" in ans and "IST" in ans
    assert "agle din" not in ans.lower()


def test_compose_per_gram_equivalent_not_conflict():
    ans, _ = compose_live_answer(
        [_res("Gold 72500 rupees per 10 gram", "A"),
         _res("Gold 7250 rupees per gram", "B")],
        category="price", query="gold price", now=NOW)
    assert "alag" not in ans.lower()


def test_compose_duration_equivalent_not_conflict():
    ans, _ = compose_live_answer(
        [_res("Train 12951 late by 60 minutes", "A"),
         _res("Train 12951 late by 1 hour", "B")],
        category="transit", query="train 12951 status", now=NOW)
    assert "alag" not in ans.lower()


def test_compose_duration_conflict_side_by_side():
    ans, _ = compose_live_answer(
        [_res("Train 12951 late by 40 minutes", "A"),
         _res("Train 12951 late by 2 hours", "B")],
        category="transit", query="train 12951 status", now=NOW)
    assert "40" in ans and "2 hours" in ans
    assert "alag" in ans.lower()


def test_compose_mph_to_kmph_labelled():
    ans, _ = compose_live_answer(
        [_res("Speed limit 60 mph on this road")],
        category="traffic", query="speed kmph mein kitni",
        now=NOW)
    assert "96.6" in ans or "97" in ans
    assert "km" in ans.lower()


def test_compose_inch_to_mm_labelled():
    ans, _ = compose_live_answer(
        [_res("Rainfall 1 inch expected today")],
        category="weather", query="baarish mm mein kitni",
        now=NOW)
    assert "25.4" in ans and "mm" in ans.lower()


def test_compose_bare_degrees_unit_not_assumed():
    ans, _ = compose_live_answer(
        [_res("Thane temperature 29 degrees")],
        category="weather",
        query="temperature fahrenheit mein kitna hai", now=NOW)
    assert "84.2" not in ans
    assert "unit" in ans.lower()


@pytest.mark.parametrize("text,cat,query", [
    ("Score 300/5 as of yesterday", "score",
     "india live score today"),
    ("Thane weather 29 degrees updated 2 hours ago",
     "weather", "thane weather today"),
    ("Headline monsoon arrives 2 days ago", "news",
     "latest news"),
])
def test_compose_stale_in_text_labelled(text, cat, query):
    ans, _ = compose_live_answer(
        [_res(text)], category=cat, query=query, now=NOW)
    low = ans.lower()
    assert "stale" in low or "purana" in low, ans


def test_compose_partial_snippet_labelled():
    ans, _ = compose_live_answer(
        [_res("Thane weather today 29 degrees partial...")],
        category="weather", query="thane weather today",
        now=NOW)
    assert "29" in ans
    assert "partial" in ans.lower() or "adhoora" in ans.lower()


def test_compose_currency_conflict_no_invented_rate():
    ans, _ = compose_live_answer(
        [_res("Bitcoin 100000 dollars", "A"),
         _res("Bitcoin 8300000 rupees", "B")],
        category="price", query="bitcoin price rupees mein",
        now=NOW)
    assert "100000" in ans and "8300000" in ans
    assert "guess nahi" in ans.lower()


# -- H. query minimisation ---------------------------------------------

@pytest.mark.parametrize("query,cat,leak", [
    ("weather at home address 12 Rosewood Heights Thane",
     "weather", "rosewood"),
    ("weather near 12 Rosewood Heights Thane",
     "weather", "rosewood"),
    ("score batao mera otp 482913 hai", "score", "482913"),
    ("news batao mera upi id user@okbank hai", "news",
     "okbank"),
    ("train status pnr 8527419630", "transit", "8527419630"),
    ("gold price mera demat account 12345678 hai", "price",
     "12345678"),
])
def test_minimise_strips_more_pii(query, cat, leak):
    got = minimise_query(query, category=cat, place="Thane")
    assert got is None or leak not in got.lower(), got


def test_minimise_keeps_train_number_and_qualifier():
    got = minimise_query("train 12951 status", category="transit")
    assert got and "12951" in got
    got = minimise_query("weather in Cambridge UK today",
                         category="weather", place="Cambridge UK")
    assert got and "uk" in got.lower()


def test_lane_url_no_address_leak():
    surface = FakeSurface("Thane weather today 29 degrees\n")
    lane(surface)(
        "weather at home address 12 Rosewood Heights Thane",
        category="weather", place="Thane")
    url = unquote_plus(surface.opened[0]).lower()
    assert "rosewood" not in url


# -- I. executor failure read-backs ------------------------------------

@pytest.mark.parametrize("page", [
    "No results found\n",
    "Sign in to view Thane weather 29 degrees\n",
    "Subscribe to read Thane weather 29 degrees\n",
    "Delhi weather today 35 degrees\n",
])
def test_engine_failure_pages_honest(tmp_path, page):
    panel, calls = _panel(tmp_path, FakeSurface(page))
    out = panel.conversation.handle(
        "aaj Thane mein mausam kaisa hai", session="e1")
    assert calls == []
    assert out["status"] == "needs_live_check"
    assert "29" not in out["answer"]
    assert "35" not in out["answer"]


def test_engine_partial_snippet_honesty(tmp_path):
    panel, calls = _panel(tmp_path, FakeSurface(
        "Thane weather today 29 degrees partial...\n"))
    out = panel.conversation.handle(
        "aaj Thane mein mausam kaisa hai", session="e2")
    assert calls == [] and "29" in out["answer"]
    low = out["answer"].lower()
    assert "partial" in low or "adhoora" in low
