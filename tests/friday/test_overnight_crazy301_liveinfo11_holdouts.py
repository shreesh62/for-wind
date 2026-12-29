"""crazy301 live-info round11 holdouts (unseen, fakes only).

Beyond rounds 1-10: loo/thandi-hawa/paus-padato/suraj/
aadhrata weather, akhbar news, penalty/set score,
railway-usheera/bus-aali transit, chauk/naaka/tunnel
traffic, bazaar/library/hospital/petrol-pump/vachanalay
band holiday questions, personal bazaar and video-frame
inert, traffic/hawaman sodun compounds, ilake/bhagat/
yahin pronoun places, Devanagari agle/pichhle weekday
offsets and paris/berlin/cet/jst/dhaka/colombo clock
asks, dost-ke-hisaab/instagram-reel hearsay vetoes,
swiss-franc identity, pound/sq-km/tb unit agreement,
do-hafte/pichhli-raat stale labels, instagram-reel fake
provenance, saas/sasur/tuition minimisation, and
conflict tolerance boundaries (0.6 abs / 1.5%).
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
    ("aaj loo chalegi kya", "weather"),
    ("thandi hawa chalegi kya aaj", "weather"),
    ("paus padto aahe ka aata", "weather"),
    ("पाऊस पडतो आहे का आता", "weather"),
    ("suraj nikla hai kya aaj", "weather"),
    ("hawet aadhrata kiti aahe", "weather"),
    ("aaj ke akhbar mein kya hai", "news"),
    ("penalty koni dili aaj", "score"),
    ("set koni jinkla aaj", "score"),
    ("रेल्वे उशिरा आहे का", "transit"),
    ("bus aali ka aata", "transit"),
    ("चौकात गर्दी आहे का", "traffic"),
    ("naaka var kondi aahe ka", "traffic"),
    ("tunnel band hai kya aaj", "traffic"),
    ("kal bazaar band hai kya", "holiday"),
    ("udya bazaar band aahe ka", "holiday"),
    ("aaj library band hai kya", "holiday"),
    ("kal petrol pump band hai kya", "holiday"),
    ("aaj hospital band hai kya", "holiday"),
    ("udya vachanalay band aahe ka", "holiday"),
])
def test_new_live_shapes(text, cat):
    got = classify_live_info(text)
    assert got and got["category"] == cat, (text, got)
    assert parse(text).slots.get("needs_live_check") is True


def test_bazaar_band_holiday_engine_labelled(tmp_path):
    surface = FakeSurface("Kal bazaar band hai holiday\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "kal bazaar band hai kya", session="bz1")
    assert calls == [], out
    assert "source:" in out["answer"].lower(), out
    assert "holiday" in unquote_plus(
        surface.opened[-1]).lower(), surface.opened


# -- B. inert personal / declarative ---------------------------------

@pytest.mark.parametrize("text", [
    "mera bazaar kal band hai",
    "video mein traffic dikh raha hai",
    "meri train kal late hai",
    "mujhe kal chhutti chahiye",
    "मला उद्या रजा पाहिजे",
    "dost ne bola score 300 hai",
    "kal mausam garam tha",
])
def test_inert_frames(text):
    assert classify_live_info(text) is None, text
    assert not parse(text).slots.get("needs_live_check"), text


def test_personal_bazaar_engine_never_searches(tmp_path):
    surface = FakeSurface("Kal bazaar band hai holiday\n")
    panel, calls = _panel(tmp_path, surface)
    panel.conversation.handle(
        "mera bazaar kal band hai", session="pb1")
    assert surface.opened == []


# -- C. sodun negated compound ---------------------------------------

@pytest.mark.parametrize("text,cat", [
    ("traffic sodun hawaman sanga", "weather"),
    ("hawaman sodun traffic sanga", "traffic"),
    ("batmi sodun score sanga", "score"),
    ("ट्रॅफिक सोडून हवामान सांग", "weather"),
    ("हवामान सोडून ट्रॅफिक सांग", "traffic"),
    ("news sodun chhutti sanga", "holiday"),
])
def test_sodun_category_never_wins(text, cat):
    got = classify_live_info(text)
    assert got and got["category"] == cat, (text, got)


def test_sodun_devanagari_engine_answers_score_only(tmp_path):
    surface = FakeSurface(
        "Thane traffic jam 2 hours today\n"
        "India score 300/5 today\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "ट्रॅफिक सोडून स्कोअर सांग", session="sd11")
    assert calls == [], out
    assert "300/5" in out["answer"], out
    assert "jam" not in out["answer"].lower(), out


def test_minimise_sodun_devanagari_clause_not_searched():
    got = minimise_query("ट्रॅफिक सोडून हवामान सांग",
                         category="weather")
    assert got and "ट्रॅफिक" not in got, got


# -- D. pronoun place bind-or-clarify --------------------------------

@pytest.mark.parametrize("text", [
    "us ilake ka mausam kaisa hai",
    "त्या भागात हवामान कसे आहे",
    "yahin ka mausam kaisa hai",
    "us shahar ka mausam kaisa hai",
    "tya shaharat hawaman kase aahe",
    "is shahar mein traffic kaisa hai",
])
def test_pronoun_place_not_a_city(text):
    got = classify_live_info(text)
    assert got and got["place"] is None, (text, got)
    assert parse(text).slots.get("pronoun_followup") is True, text


def test_pronoun_us_ilake_binds_previous_place(tmp_path):
    surface = FakeSurface("Thane weather today 29 degrees\n")
    panel, calls = _panel(tmp_path, surface)
    panel.conversation.handle(
        "Thane mein mausam kaisa hai", session="pi1")
    out = panel.conversation.handle(
        "us ilake ka mausam kaisa hai", session="pi1")
    assert calls == [] and "29" in out["answer"], out
    assert "thane" in unquote_plus(
        surface.opened[-1]).lower(), surface.opened


def test_pronoun_yahin_without_context_clarifies(tmp_path):
    surface = FakeSurface("Thane weather today 29 degrees\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "yahin ka mausam kaisa hai", session="pi2")
    assert surface.opened == [] and calls == []
    assert out["status"] == "clarify", out


# -- E. weekday offset / zone clock ----------------------------------

def test_devanagari_agle_weekday_weather_offset():
    today = datetime.date.today().weekday()
    ahead = (1 - today) % 7 or 7
    got = classify_live_info(
        "अगले मंगलवार को मौसम कैसा होगा")
    assert got and got["category"] == "weather", got
    assert got["date_offset_days"] == ahead, got


def test_devanagari_pichhle_weekday_score_offset():
    today = datetime.date.today().weekday()
    behind = (today - 2) % 7 or 7
    got = classify_live_info(
        "पिछले बुधवार का स्कोर क्या था")
    assert got and got["category"] == "score", got
    assert got["date_offset_days"] == -behind, got


def test_agle_guruvaar_holiday_offset():
    today = datetime.date.today().weekday()
    ahead = (3 - today) % 7 or 7
    got = classify_live_info("agle guruvaar ko chhutti hai kya")
    assert got and got["category"] == "holiday", got
    assert got["date_offset_days"] == ahead, got


@pytest.mark.parametrize("text,needle", [
    ("paris mein abhi time kya hai", "Europe/Paris"),
    ("berlin mein abhi time kya hai", "Europe/Berlin"),
    ("cet mein abhi time kya hai", "Etc/GMT-1"),
    ("jst mein abhi time kya hai", "Asia/Tokyo"),
    ("dhaka mein abhi time kya hai", "Asia/Dhaka"),
    ("colombo mein abhi time kya hai", "Asia/Colombo"),
])
def test_clock_asks_not_memory(tmp_path, text, needle):
    panel, calls = _panel(tmp_path, FakeSurface(""))
    out = panel.conversation.handle(text, session="ck11")
    assert calls == [], out
    assert needle in out["answer"], out
    assert "Yaad rakh" not in out["answer"], out


# -- F. extract hearsay / identity / wrong-kind ----------------------

def _extract(text, cat, query):
    return extract_results(text, url=SEARCH, category=cat,
                           query=query, fetched_at=NOW)


@pytest.mark.parametrize("text,cat,query", [
    ("Dost ke hisaab se gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("Instagram reel gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("Swiss franc rate today 95 rupees\n",
     "price", "french franc rate today"),
    ("New Zealand dollar rate today 50 rupees\n",
     "price", "australian dollar rate today"),
    ("Gold 18k price today 54000 rupees\n",
     "price", "gold 22k price today"),
    ("Tata Motors share price today 700 rupees\n",
     "price", "tata steel share price today"),
    ("Thane weather 29 degrees today\n",
     "score", "india score today"),
])
def test_extract_vetoed(text, cat, query):
    with pytest.raises(LiveLookupUnavailable):
        _extract(text, cat, query)


@pytest.mark.parametrize("text,cat,query,figure", [
    ("Swiss franc rate today 95 rupees\n",
     "price", "swiss franc rate today", "95"),
    ("Gold 22k price today 66500 rupees\n",
     "price", "gold 22k price today", "66500"),
])
def test_extract_kept(text, cat, query, figure):
    got = _extract(text, cat, query)
    assert figure in " ".join(r["text"] for r in got)


# -- G. compose units / stale / tolerance ----------------------------

def _res(text, source="A"):
    return {"text": text, "source": source,
            "fetched_at": NOW - 60}


@pytest.mark.parametrize("a,b,cat,query", [
    ("Temp 86 fahrenheit", "Temp 30 celsius",
     "weather", "temperature"),
    ("Length 1 mile", "Length 1.609 km", "traffic", "length"),
    ("Weight 2 pound", "Weight 0.907 kg", "price", "weight"),
    ("Volume 1 gallon", "Volume 3.785 litre",
     "price", "volume"),
    ("Area 1 sq km", "Area 100 hectare", "price", "area"),
    ("Speed 60 mph", "Speed 96.56 kmph", "traffic", "speed"),
    ("Data 1 tb", "Data 1024 gb", "price", "data"),
    ("Time 90 minute", "Time 1.5 hours", "transit", "time"),
    ("Length 12 inch", "Length 30.48 cm", "price", "length"),
])
def test_compose_unit_equivalent_not_conflict(a, b, cat, query):
    ans, _ = compose_live_answer(
        [_res(a), _res(b, "B")], category=cat,
        query=query, now=NOW)
    assert "alag" not in ans.lower(), ans
    assert "source: A" in ans and "source: B" in ans, ans


@pytest.mark.parametrize("text,cat,query", [
    ("Gold price 72500 rupees do hafte purana hai",
     "price", "gold price today"),
    ("News headline xyz pichhli raat ki hai",
     "news", "latest news today"),
    ("Gold price 72500 rupees pichhle mahine ka hai",
     "price", "gold price today"),
    ("India score 300/5 kal raat ka hai",
     "score", "india live score"),
    ("Thane weather 29 degrees do din purana hai",
     "weather", "thane weather today"),
])
def test_compose_stale_labelled(text, cat, query):
    ans, _ = compose_live_answer(
        [_res(text)], category=cat, query=query, now=NOW)
    assert "stale" in ans.lower(), ans


@pytest.mark.parametrize("a,b,cat,query,conflict", [
    ("Temperature 29 degrees today",
     "Temperature 29.5 degrees today",
     "weather", "temperature today", False),
    ("Temperature 29 degrees today",
     "Temperature 29.7 degrees today",
     "weather", "temperature today", True),
    ("Gold price 72500 rupees today",
     "Gold price 73225 rupees today",
     "price", "gold price today", False),
    ("Gold price 72500 rupees today",
     "Gold price 74000 rupees today",
     "price", "gold price today", True),
])
def test_compose_conflict_tolerance(a, b, cat, query, conflict):
    ans, _ = compose_live_answer(
        [_res(a), _res(b, "B")], category=cat,
        query=query, now=NOW)
    assert ("alag" in ans.lower()) is conflict, ans


# -- H. invented figure fake provenance ------------------------------

@pytest.mark.parametrize("answer", [
    "Mausam 29 degree hai source: instagram reel",
    "Mausam 29 degree hai source: dost",
    "Mausam 29 degree hai source: forwarded message",
    "Mausam 29 degree hai source: suna hai",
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
    ("traffic batao saas ke ghar ke paas", "traffic", "saas"),
    ("weather batao sasur ke ghar ke paas", "weather", "sasur"),
    ("weather batao mere tuition ke paas", "weather", "tuition"),
    ("traffic batao dadi ke ghar ke paas", "traffic", "dadi"),
    ("weather batao dada ke ghar ke paas", "weather", "dada"),
    ("traffic batao dost ke hostel ke paas", "traffic", "hostel"),
    ("score batao behen ke college ke paas", "score", "behen"),
    ("traffic batao bhai ke office ke paas", "traffic", "bhai"),
])
def test_minimise_strips_personal_context(query, cat, leak):
    got = minimise_query(query, category=cat, place="Thane",
                         private_terms=())
    assert got is None or leak not in got.lower(), got


def test_minimise_keeps_bazaar_holiday_entity():
    got = minimise_query("kal bazaar band hai kya",
                         category="holiday", date_offset_days=1)
    assert got and "bazaar" in got.lower(), got
    assert "holiday" in got.lower(), got
