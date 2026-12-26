"""crazy284 live-info round10 holdouts (unseen, fakes only).

Beyond rounds 1-9: umas/thandak/pavan/dhag weather,
desh-mein news, shatak/dhawa/goal-koni score,
local-usheera/flight-land transit, rasta-mokla/pool-jam/
highway-kondi traffic, daftar/karyalay/court/post-office
band holiday questions, personal daftar/school and
sutti-pahije inert, Devanagari sodun compounds, gaon/
jagah/gavat/thikani pronoun places, agle/pichhle weekday
offsets and vaar/taarikh + city-zone clock asks,
log-keh-rahe/charcha/viral-post hearsay vetoes, pound/
rupee currency-qualifier and 24k/999 purity identity,
kelvin/acre/kb/days/stone/barrel/mps/nautical-mile/yard
unit agreement, parson/word-number/hafta stale labels,
charcha/viral/padosi fake provenance, and extended
relative-home/coaching minimisation.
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
    ("aaj umas kitni hai", "weather"),
    ("aaj thandak kitni hai", "weather"),
    ("pavan kiti vegane aahe aaj", "weather"),
    ("वारा किती वेगाने आहे आज", "weather"),
    ("aaj garami kiti aahe", "weather"),
    ("dhag alet ka aaj", "weather"),
    ("उन्हं किती आहे आज", "weather"),
    ("desh mein aaj kya chal raha hai", "news"),
    ("aaj kya khaas hua desh mein", "news"),
    ("shatak koni kele aaj", "score"),
    ("शतक कोणी केले आज", "score"),
    ("dhawa kiti zalya aaj", "score"),
    ("goal koni kela aaj", "score"),
    ("local usheera aahe ka aaj", "transit"),
    ("flight land zali ka", "transit"),
    ("विमान निघालं का", "transit"),
    ("rasta mokla aahe ka aaj", "traffic"),
    ("रस्ता मोकळा आहे का", "traffic"),
    ("pool var jam aahe ka", "traffic"),
    ("highway var kondi aahe ka", "traffic"),
    ("kal daftar band hai kya", "holiday"),
    ("udya karyalay band aahe ka", "holiday"),
    ("kal court band hai kya", "holiday"),
    ("aaj post office band hai kya", "holiday"),
])
def test_new_live_shapes(text, cat):
    got = classify_live_info(text)
    assert got and got["category"] == cat, (text, got)
    assert parse(text).slots.get("needs_live_check") is True


def test_daftar_band_holiday_engine_labelled(tmp_path):
    surface = FakeSurface("Kal daftar band hai holiday\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "kal daftar band hai kya", session="db1")
    assert calls == [], out
    assert "source:" in out["answer"].lower(), out
    assert "holiday" in unquote_plus(
        surface.opened[-1]).lower(), surface.opened


# -- B. inert personal / declarative ---------------------------------

@pytest.mark.parametrize("text", [
    "mera daftar kal band hai",
    "kal daftar band hai",
    "meri school kal band hai",
    "mala udya sutti pahije",
    "मला उद्या सुट्टी पाहिजे",
    "bhai ne sangitle mausam garam aahe",
    "screenshot madhe traffic distoy",
    "photo madhe score distoy",
])
def test_inert_frames(text):
    assert classify_live_info(text) is None, text
    assert not parse(text).slots.get("needs_live_check"), text


def test_personal_daftar_engine_never_searches(tmp_path):
    surface = FakeSurface("Kal daftar band hai holiday\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "mera daftar kal band hai", session="pd1")
    assert surface.opened == [], out


# -- C. sodun negated compound ---------------------------------------

@pytest.mark.parametrize("text,cat", [
    ("batmi sodun hawaman sanga", "weather"),
    ("hawaman sodun batmi sanga", "news"),
    ("chhutti sodun score sanga", "score"),
    ("score sodun chhutti sanga", "holiday"),
    ("हवामान सोडून स्कोअर सांग", "score"),
    ("स्कोअर सोडून हवामान सांग", "weather"),
])
def test_sodun_category_never_wins(text, cat):
    got = classify_live_info(text)
    assert got and got["category"] == cat, (text, got)


def test_sodun_devanagari_engine_answers_score_only(tmp_path):
    surface = FakeSurface(
        "Thane weather today 29 degrees\n"
        "India score 300/5 today\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "हवामान सोडून स्कोअर सांग", session="sd10")
    assert calls == [], out
    assert "300/5" in out["answer"], out
    assert "29" not in out["answer"], out


def test_minimise_sodun_devanagari_clause_not_searched():
    got = minimise_query("हवामान सोडून स्कोअर सांग",
                         category="score")
    assert got and "हवामान" not in got, got


# -- D. pronoun place bind-or-clarify --------------------------------

@pytest.mark.parametrize("text", [
    "us gaon ka mausam kaisa hai",
    "us jagah ka mausam kaisa hai",
    "tya gavat hawaman kase aahe",
    "hya gavat traffic kase aahe",
    "tya thikani hawaman kase aahe",
    "तिकडच्या शहरात हवामान कसे आहे",
])
def test_pronoun_place_not_a_city(text):
    got = classify_live_info(text)
    assert got and got["place"] is None, (text, got)
    assert parse(text).slots.get("pronoun_followup") is True, text


def test_pronoun_us_gaon_binds_previous_place(tmp_path):
    surface = FakeSurface("Thane weather today 29 degrees\n")
    panel, calls = _panel(tmp_path, surface)
    panel.conversation.handle(
        "Thane mein mausam kaisa hai", session="pg1")
    out = panel.conversation.handle(
        "us gaon ka mausam kaisa hai", session="pg1")
    assert calls == [] and "29" in out["answer"], out
    assert "thane" in unquote_plus(
        surface.opened[-1]).lower(), surface.opened


def test_pronoun_tya_gavat_without_context_clarifies(tmp_path):
    surface = FakeSurface("Thane weather today 29 degrees\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "tya gavat hawaman kase aahe", session="pg2")
    assert surface.opened == [] and calls == []
    assert out["status"] == "clarify", out


# -- E. weekday offset / zone + vaar/taarikh clock -------------------

def test_agle_weekday_weather_offset():
    today = datetime.date.today().weekday()
    ahead = (4 - today) % 7 or 7
    got = classify_live_info(
        "agle shukravaar ko mausam kaisa hoga")
    assert got and got["category"] == "weather", got
    assert got["date_offset_days"] == ahead, got


def test_pichhle_weekday_score_offset():
    today = datetime.date.today().weekday()
    behind = (today - 6) % 7 or 7
    got = classify_live_info(
        "pichhle ravivaar ka score kya tha")
    assert got and got["category"] == "score", got
    assert got["date_offset_days"] == -behind, got


def test_agle_weekday_holiday_offset():
    today = datetime.date.today().weekday()
    ahead = (0 - today) % 7 or 7
    got = classify_live_info("agle somvaar ko chhutti hai kya")
    assert got and got["category"] == "holiday", got
    assert got["date_offset_days"] == ahead, got


@pytest.mark.parametrize("text,needle", [
    ("tokyo mein abhi time kya hai", "Asia/Tokyo"),
    ("london mein abhi time kya hai", "Europe/London"),
    ("pst mein abhi time kya hai", "Etc/GMT+8"),
    ("new york mein abhi time kya hai", "America/New_York"),
    ("sydney mein abhi time kya hai", "Australia/Sydney"),
    ("kathmandu mein abhi time kya hai", "Asia/Kathmandu"),
    ("aaj vaar kaun sa hai", "Friday"),
    ("aaj taarikh kya hai", "15 January 2027"),
])
def test_clock_asks_not_memory(tmp_path, text, needle):
    panel, calls = _panel(tmp_path, FakeSurface(""))
    out = panel.conversation.handle(text, session="ck10")
    assert calls == [], out
    assert needle in out["answer"], out
    assert "Yaad rakh" not in out["answer"], out


# -- F. extract hearsay / identity / wrong-kind ----------------------

def _extract(text, cat, query):
    return extract_results(text, url=SEARCH, category=cat,
                           query=query, fetched_at=NOW)


@pytest.mark.parametrize("text,cat,query", [
    ("Log keh rahe hain gold price 72500 rupees hai aaj\n",
     "price", "gold price today"),
    ("Charcha hai minister ne istifa diya aaj news\n",
     "news", "latest news today"),
    ("Viral post ke hisaab se gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("Egyptian pound rate today 2 rupees\n",
     "price", "british pound rate today"),
    ("Pakistani rupee rate today 0.3 rupees\n",
     "price", "indian rupee rate today"),
    ("Gold 22k price today 66000 rupees\n",
     "price", "gold 24k price today"),
    ("916 gold price today 66000 rupees\n",
     "price", "999 gold price today"),
    ("Adani Power share price today 600 rupees\n",
     "price", "adani ports share price today"),
    ("Thane score 300 today\n",
     "traffic", "thane traffic today"),
])
def test_extract_vetoed(text, cat, query):
    with pytest.raises(LiveLookupUnavailable):
        _extract(text, cat, query)


@pytest.mark.parametrize("text,cat,query,figure", [
    ("British pound rate today 105 rupees\n",
     "price", "british pound rate today", "105"),
    ("Gold 24k price today 72500 rupees\n",
     "price", "gold 24k price today", "72500"),
    ("999 gold price today 72500 rupees\n",
     "price", "999 gold price today", "72500"),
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
    ("Temperature 302 kelvin", "Temperature 29 celsius",
     "weather", "temperature"),
    ("Area 1 acre", "Area 4047 sq m", "price", "area"),
    ("Data 1024 kb", "Data 1 mb", "price", "data"),
    ("Time 2 days", "Time 48 hours", "transit", "time"),
    ("Weight 1 stone", "Weight 6.35 kg", "price", "weight"),
    ("Volume 1 barrel", "Volume 159 litre", "price", "volume"),
    ("Speed 10 metre per second", "Speed 36 kmph",
     "traffic", "speed"),
    ("Distance 1 nautical mile", "Distance 1.852 km",
     "traffic", "distance"),
    ("Length 100 yard", "Length 91.44 metre",
     "price", "length"),
])
def test_compose_unit_equivalent_not_conflict(a, b, cat, query):
    ans, _ = compose_live_answer(
        [_res(a), _res(b, "B")], category=cat,
        query=query, now=NOW)
    assert "alag" not in ans.lower(), ans
    assert "source: A" in ans and "source: B" in ans, ans


@pytest.mark.parametrize("text,cat,query", [
    ("Gold price 72500 rupees parson ka hai",
     "price", "gold price today"),
    ("Gold price 72500 rupees teen din purana hai",
     "price", "gold price today"),
    ("Gold price 72500 rupees hafta purana hai",
     "price", "gold price today"),
    ("News headline xyz mahina purana hai",
     "news", "latest news today"),
    ("India score 300/5 pichhle somvaar ka hai",
     "score", "india live score"),
])
def test_compose_stale_labelled(text, cat, query):
    ans, _ = compose_live_answer(
        [_res(text)], category=cat, query=query, now=NOW)
    assert "stale" in ans.lower(), ans


def test_compose_kelvin_conflict_still_surfaced():
    ans, _ = compose_live_answer(
        [_res("Temperature 320 kelvin today"),
         _res("Temperature 29 celsius today", "B")],
        category="weather", query="temperature today", now=NOW)
    assert "alag" in ans.lower(), ans


# -- H. invented figure fake provenance ------------------------------

@pytest.mark.parametrize("answer", [
    "Mausam 29 degree hai source: charcha hai",
    "Mausam 29 degree hai source: viral post",
    "Mausam 29 degree hai source: padosi",
    "Mausam 29 degree hai source: taxi driver",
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
    ("traffic batao chacha ke ghar ke paas",
     "traffic", "chacha"),
    ("weather batao mausi ke ghar ke paas",
     "weather", "mausi"),
    ("weather batao nana ke ghar ke paas",
     "weather", "nana"),
    ("score batao mama ke ghar ke paas",
     "score", "mama"),
    ("traffic batao bua ke ghar ke paas",
     "traffic", "bua"),
    ("weather batao fufa ke ghar ke paas",
     "weather", "fufa"),
    ("traffic batao girlfriend ke college ke paas",
     "traffic", "girlfriend"),
    ("traffic batao mere coaching ke paas",
     "traffic", "coaching"),
])
def test_minimise_strips_personal_context(query, cat, leak):
    got = minimise_query(query, category=cat, place="Thane",
                         private_terms=())
    assert got is None or leak not in got.lower(), got


def test_minimise_keeps_daftar_holiday_entity():
    got = minimise_query("kal daftar band hai kya",
                         category="holiday", date_offset_days=1)
    assert got and "daftar" in got.lower(), got
    assert "holiday" in got.lower(), got
