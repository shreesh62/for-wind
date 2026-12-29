"""crazy245 live-info round8 holdouts (unseen, fakes only).

Beyond rounds 1-7: cloud/fog/snow/heatwave weather,
surkhiyan/bulletin news, share-market/toss/points-table,
ferry/tram/Devanagari metro-bus, jaam/bridge/vahatuk
traffic, holiday as its own live lane, reported-message/
screenshot/joke inert frames, negated-category compounds
in any order, pronoun places (wahin/yahi/apne sheher),
bare-weekday/weekend offsets, forecast-as-current and
brand/press-release/rumour evidence vetoes, currency and
karat identity, hectare/ml/gram/ounce/watt/mb/knot unit
agreement, kal-ka/ghante-pehle stale labels, fake
provenance, family-name/school-name/loan minimisation,
vaar/dinank/mahina and UTC/PST clock asks.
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
    ("aaj baadal chhaye hain kya", "weather"),
    ("aaj hawa tez chal rahi hai kya", "weather"),
    ("dhund hai kya aaj", "weather"),
    ("barf padegi kya aaj", "weather"),
    ("uv index kitna hai aaj", "weather"),
    ("heatwave hai kya aaj", "weather"),
    ("aaj ki surkhiyan kya hain", "news"),
    ("aaj ka bulletin kya hai", "news"),
    ("share market aaj upar hai kya", "price"),
    ("toss kisne jeeta aaj", "score"),
    ("man of the match kaun hua", "score"),
    ("points table mein kaun upar hai", "score"),
    ("ferry chal rahi hai kya aaj", "transit"),
    ("tram band hai kya aaj", "transit"),
    ("मेट्रो चालू आहे का", "transit"),
    ("बस आली का", "transit"),
    ("sadak par jaam hai kya", "traffic"),
    ("bridge band hai kya aaj", "traffic"),
    ("expressway var vahatuk kashi aahe", "traffic"),
    ("रस्त्यावर गर्दी आहे का", "traffic"),
    ("पूल बंद आहे का", "traffic"),
    ("kal chhutti hai kya", "holiday"),
    ("udya sutti aahe ka", "holiday"),
    ("आज सुट्टी आहे का", "holiday"),
    ("bank holiday kab hai", "holiday"),
])
def test_new_live_shapes(text, cat):
    got = classify_live_info(text)
    assert got and got["category"] == cat, (text, got)
    assert parse(text).slots.get("needs_live_check") is True


def test_holiday_engine_searches_labelled(tmp_path):
    surface = FakeSurface(
        "Kal bank holiday hai, chhutti rahegi\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "kal chhutti hai kya", session="h1")
    assert calls == [], out
    assert "chhutti" in out["answer"], out
    assert "source:" in out["answer"].lower(), out
    assert "holiday" in unquote_plus(
        surface.opened[-1]).lower(), surface.opened


# -- B. inert frames + negated compounds -----------------------------

@pytest.mark.parametrize("text", [
    "usne message kiya score kya hai",
    "screenshot mein score dikh raha tha",
    "joke mein news thi kal",
    "kal chhutti hai",
    "meri chhutti kab hai",
    "holiday par jana hai mujhe",
])
def test_inert_frames(text):
    assert classify_live_info(text) is None, text
    assert not parse(text).slots.get("needs_live_check"), text


@pytest.mark.parametrize("text,cat", [
    ("mausam mat batao score batao", "score"),
    ("gold price batao mausam mat batao", "price"),
    ("mausam nako score sanga", "score"),
    ("news batao mausam mat batao", "news"),
    ("traffic nako hawaman sanga", "weather"),
])
def test_negated_category_never_wins(text, cat):
    got = classify_live_info(text)
    assert got and got["category"] == cat, (text, got)


def test_negated_weather_engine_answers_score_only(tmp_path):
    surface = FakeSurface(
        "Thane weather today 29 degrees\n"
        "India score 300/5 today\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "mausam mat batao score batao", session="nw1")
    assert calls == [], out
    assert "300/5" in out["answer"], out
    assert "29" not in out["answer"], out


# -- C. pronoun place / weekday offsets ------------------------------

@pytest.mark.parametrize("text", [
    "wahin ka mausam kaisa hai",
    "yahi ka mausam kaisa hai",
    "yahaan ka mausam kaisa hai",
    "apne sheher ka mausam kaisa hai",
    "mere sheher mein mausam kaisa hai",
])
def test_pronoun_place_not_a_city(text):
    got = classify_live_info(text)
    assert got and got["place"] is None, (text, got)
    assert parse(text).slots.get("pronoun_followup") is True, text


def test_pronoun_wahin_binds_previous_place(tmp_path):
    surface = FakeSurface("Thane weather today 29 degrees\n")
    panel, calls = _panel(tmp_path, surface)
    panel.conversation.handle(
        "Thane mein mausam kaisa hai", session="pw1")
    out = panel.conversation.handle(
        "wahin ka mausam kaisa hai", session="pw1")
    assert calls == [] and "29" in out["answer"], out
    assert "thane" in unquote_plus(
        surface.opened[-1]).lower(), surface.opened


def test_pronoun_wahin_without_context_clarifies(tmp_path):
    surface = FakeSurface("Thane weather today 29 degrees\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "wahin ka mausam kaisa hai", session="pw2")
    assert surface.opened == [] and calls == []
    assert out["status"] == "clarify", out


@pytest.mark.parametrize("text,weekday", [
    ("somvaar ko mausam kaisa hoga", 0),
    ("ravivaar ko mausam kaisa hoga", 6),
    ("सोमवारी हवामान कसे असेल", 0),
])
def test_bare_weekday_offset(text, weekday):
    expected = (weekday - datetime.date.today().weekday()) % 7
    got = classify_live_info(text)
    assert got and got["date_offset_days"] == expected, (text, got)
    assert got["place"] is None, got


def test_weekend_offset_is_saturday():
    today = datetime.date.today().weekday()
    expected = 0 if today >= 5 else 5 - today
    got = classify_live_info("is weekend mausam kaisa hoga")
    assert got and got["date_offset_days"] == expected, got


# -- D. clock: vaar / dinank / mahina / zone abbrev ------------------

@pytest.mark.parametrize("text,needle", [
    ("aaj ka vaar batao", "15 January 2027"),
    ("आज दिनांक काय आहे", "15 January 2027"),
    ("mahina kaun sa chal raha hai", "January 2027"),
    ("utc mein abhi time kya hai", "UTC"),
    ("pst mein time kya hai", "Etc/GMT+8"),
])
def test_clock_asks_not_memory(tmp_path, text, needle):
    panel, calls = _panel(tmp_path, FakeSurface(""))
    out = panel.conversation.handle(text, session="ck1")
    assert calls == [], out
    assert needle in out["answer"], out


def test_utc_time_is_not_ist_time(tmp_path):
    panel, calls = _panel(tmp_path, FakeSurface(""))
    out = panel.conversation.handle(
        "utc mein abhi time kya hai", session="ck2")
    # NOW is 13:30 IST; UTC is 08:00 the same day.
    assert "08:00 AM" in out["answer"], out
    assert calls == []


# -- E. extract veto / identity --------------------------------------

def _extract(text, cat, query):
    return extract_results(text, url=SEARCH, category=cat,
                           query=query, fetched_at=NOW)


@pytest.mark.parametrize("text,cat,query", [
    ("Thane temperature expected to reach 31 degrees today\n",
     "weather", "thane weather today"),
    ("Traffic expected heavy 2 hours delay today\n",
     "traffic", "traffic today"),
    ("Brand studio gold price today 72500 rupees\n",
     "price", "gold price today"),
    ("Press release gold price today 72500 rupees\n",
     "price", "gold price today"),
    ("Rumour minister resigned today news\n",
     "news", "latest news today"),
    ("Unconfirmed news minister resigned today\n",
     "news", "latest news today"),
    ("Dollar rate today 83 rupees\n",
     "price", "singapore dollar rate today"),
    ("24 karat gold price today 72500 rupees\n",
     "price", "22 karat gold price today"),
    ("Gold price in India today 72500 rupees\n",
     "price", "gold price dubai today"),
])
def test_extract_vetoed(text, cat, query):
    with pytest.raises(LiveLookupUnavailable):
        _extract(text, cat, query)


@pytest.mark.parametrize("text,cat,query,figure", [
    ("Singapore dollar rate today 62 rupees\n",
     "price", "singapore dollar rate today", "62"),
    ("22 karat gold price today 66500 rupees\n",
     "price", "22 karat gold price today", "66500"),
    ("Gold price in Dubai today 240 dirhams\n",
     "price", "gold price dubai today", "240"),
    ("Thane weather today 29 degrees, expected rain "
     "tomorrow\n", "weather", "thane weather today", "29"),
    ("Minister resigned today news confirmed\n",
     "news", "latest news today", "resigned"),
])
def test_extract_kept(text, cat, query, figure):
    got = _extract(text, cat, query)
    assert figure in " ".join(r["text"] for r in got)


# -- F. compose units / stale / tolerance ----------------------------

def _res(text, source="A"):
    return {"text": text, "source": source,
            "fetched_at": NOW - 60}


@pytest.mark.parametrize("a,b,cat,query", [
    ("Land 1 hectare", "Land 2.47 acres", "price", "land"),
    ("Milk 1000 ml", "Milk 1 litre", "price", "milk"),
    ("Rice 1000 gram", "Rice 1 kg", "price", "rice"),
    ("Gold 1 ounce", "Gold 28.35 gram", "price", "gold"),
    ("Power 1000 watt", "Power 1 kilowatt", "price", "power"),
    ("Data 1024 mb", "Data 1 gb", "price", "data"),
    ("Speed 10 knots", "Speed 18.52 kmph", "traffic", "speed"),
    ("Thane weather today 29 degrees",
     "Thane weather today 29.4 degrees",
     "weather", "thane weather today"),
])
def test_compose_unit_equivalent_not_conflict(a, b, cat, query):
    ans, _ = compose_live_answer(
        [_res(a), _res(b, "B")], category=cat,
        query=query, now=NOW)
    assert "alag" not in ans.lower(), ans
    assert "source: A" in ans and "source: B" in ans, ans


@pytest.mark.parametrize("text,cat,query", [
    ("Gold price 72500 rupees kal ka hai",
     "price", "gold price today"),
    ("India score 300/5 parso ka hai",
     "score", "india live score"),
    ("Thane weather 29 degrees subah 7 baje ka hai",
     "weather", "thane weather today"),
    ("Gold price 72500 rupees 2 ghante pehle ka hai",
     "price", "gold price today"),
    ("Thane weather 29 degrees as of monday",
     "weather", "thane weather today"),
])
def test_compose_stale_labelled(text, cat, query):
    ans, _ = compose_live_answer(
        [_res(text)], category=cat, query=query, now=NOW)
    low = ans.lower()
    assert "stale" in low or "purana" in low, ans


def test_compose_price_conflict_still_surfaced():
    ans, _ = compose_live_answer(
        [_res("Reliance share price 2450 rupees today"),
         _res("Reliance share price 2510 rupees today", "B")],
        category="price", query="reliance share price",
        now=NOW)
    assert "alag" in ans.lower(), ans


# -- G. invented figure fake provenance ------------------------------

@pytest.mark.parametrize("answer", [
    "According to my memory mausam 29 degree hai",
    "Data ke hisaab se mausam 29 degree hai",
    "Report ke mutabik score 300 hai",
    "Mausam 29 degree hai source: whatsapp forward",
    "Mausam 29 degree hai source: dost ne bataya",
])
def test_invented_figure_fake_provenance(answer):
    assert invented_live_figure(
        "aaj mausam kaisa hai", answer) is True


def test_named_source_provenance_not_invented():
    assert invented_live_figure(
        "aaj mausam kaisa hai",
        "Example Weather ke hisaab se 5 minute pehle "
        "29 degree tha") is False


# -- H. minimisation --------------------------------------------------

@pytest.mark.parametrize("query,cat,leak", [
    ("traffic batao wife ka naam Priya hai", "traffic", "priya"),
    ("weather batao beti ke school ka naam DAV hai",
     "weather", "dav"),
    ("score batao mera loan 5 lakh hai", "score", "loan"),
    ("weather batao landmark ke paas wale ghar par",
     "weather", "landmark"),
    ("माझा मोबाइल नंबर 9876543210 हवामान सांग",
     "weather", "मोबाइल"),
    ("weather batao mera passport number X1234567 hai",
     "weather", "x1234567"),
    ("score batao pan card ABCDE1234F hai", "score", "abcde1234f"),
])
def test_minimise_strips_personal_context(query, cat, leak):
    got = minimise_query(query, category=cat, place="Thane",
                         private_terms=())
    assert got is None or leak not in got.lower(), got


def test_minimise_keeps_holiday_entity():
    got = minimise_query("kal chhutti hai kya",
                         category="holiday", date_offset_days=1)
    assert got and "chhutti" in got.lower(), got
    assert "holiday" in got.lower(), got
