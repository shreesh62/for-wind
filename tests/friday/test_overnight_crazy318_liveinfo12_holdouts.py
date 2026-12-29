"""crazy318 live-info round12 holdouts (unseen, fakes only).

Beyond rounds 1-11: garpeet/dhuka/veej/samudra weather,
ank/vartaman-patra news, ardhashatak/innings/draw/target
score, ferry/jahaj/flight-udali transit, toll-var-bheed
traffic, bank-Devanagari/ration-dukan/dawakhana/
aushadhalay band holiday, Marathi declarative inert,
mixed-script sodun and sangu-nako refused nouns (whole
token), taraf/bajula/bhagat/mohalle pronoun places,
Marathi/Devanagari zone clocks, whatsapp-status/telegram/
snapchat/bhai-bola hearsay vetoes, currency/company
identity neighbours, tola/maund/guntha/cent/carat/
troy-ounce/cubic-metre/megawatt unit agreement,
chaar-din/hafta-bhar/do-mahine stale labels, telegram/
chai-wala/mummy/snapchat fake provenance with the search
lane source labelled, gym/clinic/society minimisation,
and conflict tolerance boundaries (<=0.6 abs / <=1.5%).
"""
from __future__ import annotations

from types import SimpleNamespace
from urllib.parse import unquote_plus

import pytest

from friday.conversation.live_info import (
    classify_live_info, compose_live_answer,
    invented_live_figure)
from friday.conversation.live_lookup import (
    LiveLookupUnavailable, extract_results, minimise_query)
from friday.conversation.parser import parse

NOW = 1_800_000_000.0
SEARCH = "https://www.google.com/search?q=x"


class FakeSurface:
    def __init__(self, text=""):
        self.text = text
        self.url = None
        self.opened = []

    def open(self, target):
        self.opened.append(target)
        self.url = target
        return "evidence: navigated"

    def observe(self):
        return SimpleNamespace(text=self.text,
                               url=self.url or "",
                               title="Search")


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
    if getattr(panel, "live_lookup", None) is not None:
        panel.live_lookup._clock = lambda: NOW
    return panel, calls


# -- A. new live shapes ----------------------------------------------

@pytest.mark.parametrize("text,cat", [
    ("aaj garpeet padel ka", "weather"),
    ("aaj dhuka padel ka", "weather"),
    ("aaj veej chamkel ka", "weather"),
    ("samudra khavalla aahe ka aaj", "weather"),
    ("aaj lata kiti unch aahet", "weather"),
    ("aaj cha ank kay sangto", "news"),
    ("vartaman patrat aaj kay aahe", "news"),
    ("ardhashatak koni kele aaj", "score"),
    ("innings sampali ka", "score"),
    ("draw hoil ka match", "score"),
    ("target kiti aahe aaj", "score"),
    ("ferry nighali ka", "transit"),
    ("jahaj nighale ka", "transit"),
    ("flight udali ka", "transit"),
    ("विमान उडाले का", "transit"),
    ("toll var bheed aahe ka", "traffic"),
    ("उद्या बँक बंद आहे का", "holiday"),
    ("aaj ration dukan band hai kya", "holiday"),
    ("kal dawakhana band hai kya", "holiday"),
    ("udya aushadhalay band aahe ka", "holiday"),
])
def test_new_live_shapes(text, cat):
    got = classify_live_info(text)
    assert got and got["category"] == cat, (text, got)
    assert parse(text).slots.get("needs_live_check") is True


def test_dawakhana_band_holiday_engine_labelled(tmp_path):
    surface = FakeSurface("Kal dawakhana band hai holiday\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "kal dawakhana band hai kya", session="dw1")
    assert calls == [], out
    assert "source:" in out["answer"].lower(), out
    assert "search results" in out["answer"].lower(), out
    assert "holiday" in unquote_plus(
        surface.opened[-1]).lower(), surface.opened


# -- B. inert personal / declarative ---------------------------------

@pytest.mark.parametrize("text", [
    "mera dawakhana kal band hai",
    "meri dukan kal band hai",
    "video madhe paus disat aahe",
    "mala udya sutti pahije",
    "kal hawaman garam hote",
    "film madhe traffic aahe",
])
def test_inert_frames(text):
    assert classify_live_info(text) is None, text
    assert not parse(text).slots.get("needs_live_check"), text


# -- C. sodun / sangu-nako mixed-script refused noun -----------------

@pytest.mark.parametrize("text,cat", [
    ("traffic sodun हवामान सांग", "weather"),
    ("हवामान sodun traffic sanga", "traffic"),
    ("batmi sodun स्कोअर सांग", "score"),
    ("news सोडून score सांग", "score"),
    ("hawaman sangu nako score sanga", "score"),
    ("हवामान सांगू नको स्कोअर सांग", "score"),
    ("score sangu nako batmi sanga", "news"),
    ("बातमी सांगू नको स्कोअर सांग", "score"),
])
def test_refused_category_never_wins(text, cat):
    got = classify_live_info(text)
    assert got and got["category"] == cat, (text, got)


def test_sangu_nako_engine_answers_score_only(tmp_path):
    surface = FakeSurface(
        "Thane traffic jam 2 hours today\n"
        "India score 300/5 today\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "हवामान सांगू नको स्कोअर सांग", session="sn12")
    assert calls == [], out
    assert "300/5" in out["answer"], out
    assert "jam" not in out["answer"].lower(), out


@pytest.mark.parametrize("query,cat,leak", [
    ("ट्रॅफिक sodun hawaman sanga", "weather", "ट्रॅफिक"),
    ("ट्रॅफिक sodun hawaman sanga", "weather", "ट्रॅफि"),
    ("hawaman sangu nako score sanga", "score", "hawaman"),
    ("हवामान सांगू नको स्कोअर सांग", "score", "हवामान"),
    ("बातमी नको स्कोअर सांग", "score", "बातमी"),
    ("mausam nako score sanga", "score", "mausam"),
])
def test_minimise_refused_clause_not_searched(query, cat, leak):
    got = minimise_query(query, category=cat)
    assert got and leak not in got, got


# -- D. pronoun place bind-or-clarify --------------------------------

@pytest.mark.parametrize("text", [
    "us taraf ka mausam kaisa hai",
    "mere area ka mausam kaisa hai",
    "us mohalle ka mausam kaisa hai",
    "tya bajula hawaman kase aahe",
    "aaplya bhagat hawaman kase aahe",
    "ikde traffic kase aahe",
    "तिकडे पाऊस आहे का",
    "आपल्या भागात हवामान कसे आहे",
    "त्या वस्तीत पाऊस आहे का",
])
def test_pronoun_place_not_a_city(text):
    got = classify_live_info(text)
    assert got and got["place"] is None, (text, got)
    assert parse(text).slots.get("pronoun_followup") is True, text


def test_pronoun_us_taraf_binds_previous_place(tmp_path):
    surface = FakeSurface("Thane weather today 29 degrees\n")
    panel, calls = _panel(tmp_path, surface)
    panel.conversation.handle(
        "Thane mein mausam kaisa hai", session="pt1")
    out = panel.conversation.handle(
        "us taraf ka mausam kaisa hai", session="pt1")
    assert calls == [] and "29" in out["answer"], out
    assert "thane" in unquote_plus(
        surface.opened[-1]).lower(), surface.opened


def test_pronoun_bhagat_without_context_clarifies(tmp_path):
    surface = FakeSurface("Thane weather today 29 degrees\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "aaplya bhagat hawaman kase aahe", session="pt2")
    assert surface.opened == [] and calls == []
    assert out["status"] == "clarify", out


# -- E. zone clock Marathi / Devanagari ------------------------------

@pytest.mark.parametrize("text,needle", [
    ("madrid mein abhi time kya hai", "Europe/Madrid"),
    ("aest mein abhi time kya hai", "Etc/GMT-10"),
    ("pkt mein abhi time kya hai", "Asia/Karachi"),
    ("tokyo madhe aata vel kay aahe", "Asia/Tokyo"),
    ("dubai madhe aata kiti vajle", "Asia/Dubai"),
    ("london madhe aata kiti vajle aahet", "Europe/London"),
    ("टोकियो मध्ये आत्ता वेळ काय आहे", "Asia/Tokyo"),
    ("दुबईत आत्ता किती वाजले", "Asia/Dubai"),
])
def test_clock_asks_not_memory(tmp_path, text, needle):
    panel, calls = _panel(tmp_path, FakeSurface(""))
    out = panel.conversation.handle(text, session="ck12")
    assert calls == [], out
    assert needle in out["answer"], out
    assert "Yaad rakh" not in out["answer"], out


# -- F. extract hearsay / identity / wrong-kind ----------------------

def _extract(text, cat, query):
    return extract_results(text, url=SEARCH, category=cat,
                           query=query, fetched_at=NOW)


@pytest.mark.parametrize("text,cat,query", [
    ("WhatsApp status gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("Telegram channel gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("Snapchat story gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("Bhai ne bola gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("Kisi ne kaha gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("Canadian dollar rate today 61 rupees\n",
     "price", "us dollar rate today"),
    ("Taiwan dollar rate today 3 rupees\n",
     "price", "singapore dollar rate today"),
    ("CFA franc rate today 0.14 rupees\n",
     "price", "swiss franc rate today"),
    ("Nepalese rupee rate today 0.62 rupees\n",
     "price", "pakistani rupee rate today"),
    ("Adani Green share price today 900 rupees\n",
     "price", "adani power share price today"),
    ("Tata Chemicals share price today 900 rupees\n",
     "price", "tata steel share price today"),
    ("Thane traffic jam 2 hours today\n",
     "weather", "thane weather today"),
])
def test_extract_vetoed(text, cat, query):
    with pytest.raises(LiveLookupUnavailable):
        _extract(text, cat, query)


@pytest.mark.parametrize("text,cat,query,figure", [
    ("Canadian dollar rate today 61 rupees\n",
     "price", "canadian dollar rate today", "61"),
    ("CFA franc rate today 0.14 rupees\n",
     "price", "cfa franc rate today", "0.14"),
])
def test_extract_kept(text, cat, query, figure):
    got = _extract(text, cat, query)
    assert figure in " ".join(r["text"] for r in got)
    assert "search results" in got[0]["source"], got


# -- G. compose units / stale / tolerance ----------------------------

def _res(text, source="A"):
    return {"text": text, "source": source,
            "fetched_at": NOW - 60}


@pytest.mark.parametrize("a,b,cat,query", [
    ("Weight 1 tola", "Weight 11.664 gram", "price", "weight"),
    ("Weight 1 maund", "Weight 37.324 kg", "price", "weight"),
    ("Area 1 guntha", "Area 101.17 sq m", "price", "area"),
    ("Area 1 cent", "Area 40.47 sq m", "price", "area"),
    ("Weight 1 carat", "Weight 0.2 gram", "price", "weight"),
    ("Weight 1 troy ounce", "Weight 31.103 gram",
     "price", "weight"),
    ("Volume 1 cubic metre", "Volume 1000 litre",
     "price", "volume"),
    ("Power 1 megawatt", "Power 1000 kw", "price", "power"),
    ("Power 1 gigawatt", "Power 1000000 kw", "price", "power"),
    ("Length 1 furlong", "Length 201.168 metre",
     "price", "length"),
    ("Volume 1 bushel", "Volume 35.239 litre",
     "price", "volume"),
])
def test_compose_unit_equivalent_not_conflict(a, b, cat, query):
    ans, _ = compose_live_answer(
        [_res(a), _res(b, "B")], category=cat,
        query=query, now=NOW)
    assert "alag" not in ans.lower(), ans
    assert "source: A" in ans and "source: B" in ans, ans


@pytest.mark.parametrize("text,cat,query", [
    ("Gold price 72500 rupees chaar din purana hai",
     "price", "gold price today"),
    ("Thane weather 29 degrees hafta bhar purana hai",
     "weather", "thane weather today"),
    ("Gold price 72500 rupees mahina bhar purana hai",
     "price", "gold price today"),
    ("Gold price 72500 rupees do mahine purana hai",
     "price", "gold price today"),
    ("Gold price 72500 rupees pichhle saal ka hai",
     "price", "gold price today"),
])
def test_compose_stale_labelled(text, cat, query):
    ans, _ = compose_live_answer(
        [_res(text)], category=cat, query=query, now=NOW)
    assert "stale" in ans.lower(), ans


@pytest.mark.parametrize("a,b,cat,query,conflict", [
    # Exactly at the tolerance boundary agrees (<=).
    ("Temperature 29 degrees today",
     "Temperature 29.6 degrees today",
     "weather", "temperature today", False),
    ("Temperature 29 degrees today",
     "Temperature 29.61 degrees today",
     "weather", "temperature today", True),
    ("Gold price 100000 rupees today",
     "Gold price 101500 rupees today",
     "price", "gold price today", False),
    ("Gold price 100000 rupees today",
     "Gold price 101501 rupees today",
     "price", "gold price today", True),
    ("Gold price 101500 rupees today",
     "Gold price 100000 rupees today",
     "price", "gold price today", False),
    ("Gold price 101501 rupees today",
     "Gold price 100000 rupees today",
     "price", "gold price today", True),
])
def test_compose_conflict_tolerance(a, b, cat, query, conflict):
    ans, _ = compose_live_answer(
        [_res(a), _res(b, "B")], category=cat,
        query=query, now=NOW)
    assert ("alag" in ans.lower()) is conflict, ans


# -- H. invented figure fake / search-lane provenance ----------------

@pytest.mark.parametrize("answer", [
    "Mausam 29 degree hai source: telegram channel",
    "Mausam 29 degree hai source: chai wala",
    "Mausam 29 degree hai source: mummy",
    "Mausam 29 degree hai source: snapchat",
    "Mausam 29 degree hai source: bazaar ki afwah",
    "Mausam 29 degree hai source: search results",
])
def test_invented_figure_fake_provenance(answer):
    assert invented_live_figure(
        "aaj mausam kaisa hai", answer) is True


@pytest.mark.parametrize("answer", [
    # The search lane is labelled with its host: that is
    # real provenance, never a bare "google/search".
    "Mausam 29 degree hai (source: www.google.com "
    "search results, abhi-abhi)",
    "Mausam 29 degree hai (source: www.bing.com "
    "search results, abhi-abhi)",
    "Mausam 29 degree hai (source: duckduckgo.com "
    "search results, abhi-abhi)",
])
def test_search_lane_source_labelled_not_invented(answer):
    assert invented_live_figure(
        "aaj mausam kaisa hai", answer) is False


# -- I. minimisation --------------------------------------------------

@pytest.mark.parametrize("query,cat,leak", [
    ("traffic batao mere gym ke paas", "traffic", "gym"),
    ("weather batao mere clinic ke paas", "weather", "clinic"),
    ("weather batao meri society ke paas", "weather", "society"),
    ("traffic batao nani ke ghar ke paas", "traffic", "nani"),
    ("weather batao chachi ke ghar ke paas", "weather", "chachi"),
])
def test_minimise_strips_personal_context(query, cat, leak):
    got = minimise_query(query, category=cat, place="Thane",
                         private_terms=())
    assert got is None or leak not in got.lower(), got


def test_minimise_keeps_dawakhana_holiday_entity():
    got = minimise_query("kal dawakhana band hai kya",
                         category="holiday", date_offset_days=1)
    assert got and "dawakhana" in got.lower(), got
    assert "holiday" in got.lower(), got
