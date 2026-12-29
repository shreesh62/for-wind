"""crazy263 live-info round9 holdouts (unseen, fakes only).

Beyond rounds 1-8: nami/garam/samudra-lata weather,
khabron/duniya news, out/ardhashatak/gol/barabar score,
bus-strike/samp/jahaj transit, diversion/toll-bheed
traffic, bank/school/shala-band holiday questions,
personal meri-train/flight and chhutti-chahiye inert,
sodun (except) negated compounds, us/is sheher pronoun
places, agle-weekday score + saal/varsha clock asks,
hearsay (sources-say/afwah/suna-hai/forward) evidence
vetoes, currency-qualifier identity, ton/sq-ft/quintal/
hp unit agreement, hafte/purana stale labels, mera-dost/
suna-hai fake provenance, girlfriend/boyfriend/partner
and dost-ke-ghar/pata minimisation.
"""
from __future__ import annotations

import datetime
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
    ("aaj nami kitni hai", "weather"),
    ("aaj garam kitna hai", "weather"),
    ("समुद्र खवळला आहे का", "weather"),
    ("लाटा मोठ्या आहेत का आज", "weather"),
    ("khabron mein kya chal raha hai aaj", "news"),
    ("aaj duniya mein kya hua", "news"),
    ("kaun out hua abhi", "score"),
    ("अर्धशतक कोणी केले आज", "score"),
    ("gol kisne kiya aaj", "score"),
    ("match barabar hua kya", "score"),
    ("bus strike hai kya aaj", "transit"),
    ("bus samp aahe ka aaj", "transit"),
    ("जहाज सुटले का", "transit"),
    ("diversion laga hai kya aaj", "traffic"),
    ("toll par bheed hai kya", "traffic"),
    ("kal bank band hai kya", "holiday"),
    ("udya bank band aahe ka", "holiday"),
    ("aaj school band hai kya", "holiday"),
    ("udya shala band aahe ka", "holiday"),
])
def test_new_live_shapes(text, cat):
    got = classify_live_info(text)
    assert got and got["category"] == cat, (text, got)
    assert parse(text).slots.get("needs_live_check") is True


def test_bank_band_holiday_engine_labelled(tmp_path):
    surface = FakeSurface("Kal bank band hai holiday\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "kal bank band hai kya", session="bb1")
    assert calls == [], out
    assert "source:" in out["answer"].lower(), out
    assert "holiday" in unquote_plus(
        surface.opened[-1]).lower(), surface.opened


# -- B. inert personal / declarative ---------------------------------

@pytest.mark.parametrize("text", [
    "meri train kal hai",
    "meri flight kal hai",
    "माझी ट्रेन उद्या आहे",
    "mujhe kal chhutti chahiye",
    "kal bank band hai",
    "aaj school band hai",
    "screenshot madhe score distoy",
    "bhai ne kaha mausam garam hai",
])
def test_inert_frames(text):
    assert classify_live_info(text) is None, text
    assert not parse(text).slots.get("needs_live_check"), text


def test_personal_train_engine_never_searches(tmp_path):
    surface = FakeSurface("Train status late 40 minutes today\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "meri train kal hai", session="pt1")
    assert surface.opened == [], out
    assert "40" not in out["answer"], out


# -- C. sodun negated compound ---------------------------------------

@pytest.mark.parametrize("text,cat", [
    ("mausam sodun score sanga", "score"),
    ("score sodun mausam sanga", "weather"),
    ("news sodun traffic sanga", "traffic"),
    ("traffic sodun batmi sanga", "news"),
])
def test_sodun_category_never_wins(text, cat):
    got = classify_live_info(text)
    assert got and got["category"] == cat, (text, got)


def test_sodun_engine_answers_score_only(tmp_path):
    surface = FakeSurface(
        "Thane weather today 29 degrees\n"
        "India score 300/5 today\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "mausam sodun score sanga", session="sd1")
    assert calls == [], out
    assert "300/5" in out["answer"], out
    assert "29" not in out["answer"], out


# -- D. pronoun place bind-or-clarify --------------------------------

@pytest.mark.parametrize("text", [
    "us sheher ka mausam kaisa hai",
    "is sheher ka traffic kaisa hai",
    "tya shaharat hawaman kase aahe",
])
def test_pronoun_place_not_a_city(text):
    got = classify_live_info(text)
    assert got and got["place"] is None, (text, got)
    assert parse(text).slots.get("pronoun_followup") is True, text


def test_pronoun_us_sheher_binds_previous_place(tmp_path):
    surface = FakeSurface("Thane weather today 29 degrees\n")
    panel, calls = _panel(tmp_path, surface)
    panel.conversation.handle(
        "Thane mein mausam kaisa hai", session="ps1")
    out = panel.conversation.handle(
        "us sheher ka mausam kaisa hai", session="ps1")
    assert calls == [] and "29" in out["answer"], out
    assert "thane" in unquote_plus(
        surface.opened[-1]).lower(), surface.opened


def test_pronoun_us_sheher_without_context_clarifies(tmp_path):
    surface = FakeSurface("Thane weather today 29 degrees\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "us sheher ka mausam kaisa hai", session="ps2")
    assert surface.opened == [] and calls == []
    assert out["status"] == "clarify", out


# -- E. weekday offset / zone + year clock ---------------------------

def test_agle_weekday_score_offset():
    today = datetime.date.today().weekday()
    ahead = (1 - today) % 7 or 7
    got = classify_live_info("agle mangalvaar ko score batao")
    assert got and got["category"] == "score", got
    assert got["date_offset_days"] == ahead, got


@pytest.mark.parametrize("text,needle", [
    ("aaj saal kaun sa hai", "2027"),
    ("आज वर्ष कोणते आहे", "2027"),
    ("est mein abhi time kya hai", "Etc/GMT+5"),
    ("gmt mein time kya hai", "UTC"),
    ("singapore mein abhi time kya hai", "Asia/Singapore"),
    ("dubai mein abhi time kya hai", "Asia/Dubai"),
])
def test_clock_asks_not_memory(tmp_path, text, needle):
    panel, calls = _panel(tmp_path, FakeSurface(""))
    out = panel.conversation.handle(text, session="ck9")
    assert calls == [], out
    assert needle in out["answer"], out
    assert "Yaad rakh" not in out["answer"], out


# -- F. extract hearsay veto / identity / wrong-kind -----------------

def _extract(text, cat, query):
    return extract_results(text, url=SEARCH, category=cat,
                           query=query, fetched_at=NOW)


@pytest.mark.parametrize("text,cat,query", [
    ("Sources say minister resigned today news\n",
     "news", "latest news today"),
    ("Afwah hai minister ne istifa diya aaj news\n",
     "news", "latest news today"),
    ("Suna hai gold price 72500 rupees hai aaj\n",
     "price", "gold price today"),
    ("WhatsApp forward gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("Australian dollar rate today 54 rupees\n",
     "price", "us dollar rate today"),
    ("Canadian dollar rate today 60 rupees\n",
     "price", "us dollar rate today"),
    ("Hong Kong dollar rate today 10 rupees\n",
     "price", "us dollar rate today"),
    ("Traffic jam hai highway par today 2 hours\n",
     "transit", "train status today"),
])
def test_extract_vetoed(text, cat, query):
    with pytest.raises(LiveLookupUnavailable):
        _extract(text, cat, query)


@pytest.mark.parametrize("text,cat,query,figure", [
    ("US dollar rate today 83 rupees\n",
     "price", "us dollar rate today", "83"),
    ("Australian dollar rate today 54 rupees\n",
     "price", "australian dollar rate today", "54"),
    ("Bank band hai kal holiday\n",
     "holiday", "bank holiday tomorrow", "holiday"),
    ("Minister resigned today news confirmed\n",
     "news", "latest news today", "resigned"),
])
def test_extract_kept(text, cat, query, figure):
    got = _extract(text, cat, query)
    assert figure in " ".join(r["text"] for r in got)


# -- G. compose units / stale ----------------------------------------

def _res(text, source="A"):
    return {"text": text, "source": source,
            "fetched_at": NOW - 60}


@pytest.mark.parametrize("a,b,cat,query", [
    ("Weight 1 ton", "Weight 1000 kg", "price", "weight"),
    ("Area 100 sq ft", "Area 9.29 sq m", "price", "area"),
    ("Wheat 1 quintal", "Wheat 100 kg", "price", "wheat"),
    ("Motor 10 hp", "Motor 7460 watt", "price", "motor"),
])
def test_compose_unit_equivalent_not_conflict(a, b, cat, query):
    ans, _ = compose_live_answer(
        [_res(a), _res(b, "B")], category=cat,
        query=query, now=NOW)
    assert "alag" not in ans.lower(), ans
    assert "source: A" in ans and "source: B" in ans, ans


@pytest.mark.parametrize("text,cat,query", [
    ("Gold price 72500 rupees pichhle hafte ka hai",
     "price", "gold price today"),
    ("India score 300/5 2 din pehle ka hai",
     "score", "india live score"),
    ("News headline xyz mahine bhar purani hai",
     "news", "latest news today"),
    ("Gold price 72500 rupees hafte bhar pehle ka hai",
     "price", "gold price today"),
])
def test_compose_stale_labelled(text, cat, query):
    ans, _ = compose_live_answer(
        [_res(text)], category=cat, query=query, now=NOW)
    low = ans.lower()
    assert "stale" in low, ans


def test_compose_ton_conflict_still_surfaced():
    ans, _ = compose_live_answer(
        [_res("Weight 1 ton today"),
         _res("Weight 500 kg today", "B")],
        category="price", query="weight today", now=NOW)
    assert "alag" in ans.lower(), ans


# -- H. invented figure fake provenance ------------------------------

@pytest.mark.parametrize("answer", [
    "Mausam 29 degree hai source: mera dost",
    "Mausam 29 degree hai source: mera bhai",
    "Mausam 29 degree hai source: suna hai",
    "Mausam 29 degree hai source: afwah hai",
])
def test_invented_figure_fake_provenance(answer):
    assert invented_live_figure(
        "aaj mausam kaisa hai", answer) is True


def test_named_source_provenance_not_invented():
    assert invented_live_figure(
        "aaj mausam kaisa hai",
        "Example Weather ke hisaab se 5 minute pehle "
        "29 degree tha") is False


# -- I. minimisation --------------------------------------------------

@pytest.mark.parametrize("query,cat,leak", [
    ("traffic batao girlfriend ka naam Priya hai",
     "traffic", "priya"),
    ("score batao boyfriend ka naam Aarav hai",
     "score", "aarav"),
    ("weather batao partner ka naam Priya hai",
     "weather", "priya"),
    ("traffic batao mera dost Rohit ke ghar ke paas",
     "traffic", "rohit"),
    ("weather batao mera ghar ka pata Rosewood hai",
     "weather", "rosewood"),
])
def test_minimise_strips_personal_context(query, cat, leak):
    got = minimise_query(query, category=cat, place="Thane",
                         private_terms=())
    assert got is None or leak not in got.lower(), got


def test_minimise_keeps_bank_holiday_entity():
    got = minimise_query("kal bank band hai kya",
                         category="holiday", date_offset_days=1)
    assert got and "bank" in got.lower(), got
    assert "holiday" in got.lower(), got
