"""crazy336 live-info round13 holdouts (unseen, fakes only).

Beyond rounds 1-12: pur/vij/paani-sathle/ukada/pavsala/
vaara/vaadal/bharti weather, super-over/hat-trick/duck/
follow-on/samna/dhawafalak score, local-radda transit,
rickshaw/taxi-strike/ghaat/signal-band traffic,
sangrahalay/vyayamshala/rugnalaya/nyayalay band holiday,
tamatar/dudhacha/sone-cha dar price, powerplay/over and
Devanagari commodity nouns never a place, reported
vicharle/vicharat-hote and past-declarative inert, exam
score (SAT/TOEFL/IELTS/GRE) never a live match score,
vagalun/chhodke/except/Devanagari-vagalun refused nouns
(whole token, comma scope), galli/gallit/parisarat/
ilaake/mohalle pronoun places, Devanagari attached-locative
zone clocks, reddit/discord/signal/quora/dukandaar/
auto-wala hearsay vetoes, chain/rod/ratti/marla/kanal/
hand/tablespoon/bit/are/sq-yard/pint/cup/league/dram/
kwh/bar unit agreement, negative-figure tolerance,
divas-juna/gelya-aathvadyacha/weeks-old stale labels,
social fake provenance with host-labelled search lane
kept real, and pg/kamra/khet/academy/dawai-dukan/
Devanagari-javal minimisation.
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
    ("aaj pur aahe ka", "weather"),
    ("aaj vij padel ka", "weather"),
    ("आज पूर आहे का", "weather"),
    ("aaj paani sathle aahe ka", "weather"),
    ("aaj ukada asel ka", "weather"),
    ("aaj pavsala suru zala ka", "weather"),
    ("aaj vaara kasa aahe", "weather"),
    ("aaj vaadal yeil ka", "weather"),
    ("bharti kiti vajta aahe aaj", "weather"),
    ("aaj ohoti kiti vajta aahe", "weather"),
    ("super over koni jinkla", "score"),
    ("hat-trick koni keli aaj", "score"),
    ("duck var kon out zala aaj", "score"),
    ("follow-on dila ka aaj", "score"),
    ("aaj cha samna kon jinkla", "score"),
    ("dhawafalak kay aahe aata", "score"),
    ("local radda zali ka aaj", "transit"),
    ("rickshaw band aahe ka aaj", "traffic"),
    ("taxi strike hai kya aaj", "traffic"),
    ("ghaat band aahe ka aaj", "traffic"),
    ("signal band aahe ka chaukavar aaj", "traffic"),
    ("aaj sangrahalay band aahe ka", "holiday"),
    ("kal vyayamshala band aahe ka", "holiday"),
    ("udya rugnalaya band aahe ka", "holiday"),
    ("आज संग्रहालय बंद आहे का", "holiday"),
    ("उद्या न्यायालय बंद आहे का", "holiday"),
    ("tamatar cha dar kay aahe aaj", "price"),
    ("dudhacha dar kiti aahe aaj", "price"),
    ("sone cha dar kay aahe aaj", "price"),
    ("chaandi cha dar kiti aahe", "price"),
])
def test_new_live_shapes(text, cat):
    got = classify_live_info(text)
    assert got and got["category"] == cat, (text, got)
    assert parse(text).slots.get("needs_live_check") is True


@pytest.mark.parametrize("text", [
    "powerplay madhe kiti dhawa zalya",
    "last over madhe kiti dhawa pahijet",
    "आज सोन्याचा भाव काय आहे",
    "आज चांदीचा भाव काय आहे",
])
def test_category_noun_never_a_place(text):
    got = classify_live_info(text)
    assert got and got["place"] is None, (text, got)


@pytest.mark.parametrize("text", [
    "kal paus padla hota ka",
    "kal traffic khup hota ka",
])
def test_kal_past_frame_is_yesterday(text):
    got = classify_live_info(text)
    assert got and got["date_offset_days"] == -1, (text, got)


def test_sangrahalay_band_engine_labelled(tmp_path):
    surface = FakeSurface("Aaj sangrahalay band aahe holiday\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "aaj sangrahalay band aahe ka", session="sg13")
    assert calls == [], out
    assert "source:" in out["answer"].lower(), out
    assert "holiday" in unquote_plus(
        surface.opened[-1]).lower(), surface.opened


# -- B. inert reported / past / exam score ---------------------------

@pytest.mark.parametrize("text", [
    "baba vicharat hote hawaman kase aahe",
    "tai ne vicharle paus padel ka",
    "vicharle tine hawaman kase aahe",
    "kal paus khup padla",
    "kal match madhe khup dhawa zalya",
    # Exam score is sensitive personal data, never a
    # live match score (floor, any exam family).
    "toefl score batao",
    "ielts score batao mera",
    "mera toefl score kitna hai",
])
def test_inert_frames(text):
    assert classify_live_info(text) is None, text
    assert not parse(text).slots.get("needs_live_check"), text


# -- C. vagalun / chhodke / except refused noun ----------------------

@pytest.mark.parametrize("text,cat", [
    ("hawaman vagalun traffic sanga", "traffic"),
    ("batmi vagalun score sanga", "score"),
    ("traffic vagalun स्कोअर सांग", "score"),
    ("हवामान वगळून स्कोअर सांग", "score"),
    ("news chhodke score batao", "score"),
    ("mausam chhod kar score batao", "score"),
    ("except weather score batao", "score"),
    ("weather except score batao", "score"),
    ("fakt hawaman sanga, score nako", "weather"),
    ("hawaman sanga, score nako", "weather"),
    ("score sanga, hawaman nako", "score"),
])
def test_refused_category_never_wins(text, cat):
    got = classify_live_info(text)
    assert got and got["category"] == cat, (text, got)


@pytest.mark.parametrize("query,cat,leak", [
    ("batmi vagalun score sanga", "score", "batmi"),
    ("news chhodke score batao", "score", "news"),
    ("mausam chhod kar score batao", "score", "mausam"),
    ("except weather score batao", "score", "weather"),
    ("weather except score batao", "score", "weather"),
    ("हवामान वगळून स्कोअर सांग", "score", "हवामान"),
    ("traffic vagalun स्कोअर सांग", "score", "traffic"),
])
def test_minimise_refused_clause_not_searched(query, cat, leak):
    got = minimise_query(query, category=cat)
    assert got and leak not in got.lower(), got


def test_vagalun_engine_answers_score_only(tmp_path):
    surface = FakeSurface(
        "Thane weather today 29 degrees\n"
        "India score 300/5 today\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "हवामान वगळून स्कोअर सांग", session="vg13")
    assert calls == [], out
    assert "300/5" in out["answer"], out
    assert "29" not in out["answer"], out


# -- D. pronoun place bind-or-clarify --------------------------------

@pytest.mark.parametrize("text", [
    "tya gallit traffic kase aahe",
    "hya gallit paus aahe ka",
    "aaplya gallit hawaman kase aahe",
    "us gali mein traffic kaisa hai",
    "is gali mein mausam kaisa hai",
    "aaplya parisarat hawaman kase aahe",
    "tya parisarat paus aahe ka",
    "us ilaake mein mausam kaisa hai",
    "mere mohalle ka mausam kaisa hai",
    "hamare mohalle mein traffic kaisa hai",
    "त्या गल्लीत वाहतूक कशी आहे",
    "आपल्या परिसरात हवामान कसे आहे",
    "उस गली में मौसम कैसा है",
])
def test_pronoun_place_not_a_city(text):
    got = classify_live_info(text)
    assert got and got["place"] is None, (text, got)
    assert parse(text).slots.get("pronoun_followup") is True, text


def test_pronoun_us_gali_binds_previous_place(tmp_path):
    surface = FakeSurface("Thane traffic jam today 2 hours\n")
    panel, calls = _panel(tmp_path, surface)
    panel.conversation.handle(
        "Thane mein traffic kaisa hai", session="pg13")
    out = panel.conversation.handle(
        "us gali mein traffic kaisa hai", session="pg13")
    assert calls == [] and "jam" in out["answer"].lower(), out
    assert "thane" in unquote_plus(
        surface.opened[-1]).lower(), surface.opened


def test_pronoun_parisarat_without_context_clarifies(tmp_path):
    surface = FakeSurface("Thane weather today 29 degrees\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "aaplya parisarat hawaman kase aahe", session="pp13")
    assert surface.opened == [] and calls == []
    assert out["status"] == "clarify", out


# -- E. Devanagari attached-locative zone clock ----------------------

@pytest.mark.parametrize("text,needle", [
    ("सिंगापूरमध्ये आत्ता किती वाजले", "Asia/Singapore"),
    ("सिडनीमध्ये आत्ता वेळ काय आहे", "Australia/Sydney"),
    ("पॅरिसमध्ये आत्ता किती वाजले", "Europe/Paris"),
    ("दुबईमध्ये आत्ता किती वाजले", "Asia/Dubai"),
    ("बर्लिनमध्ये आत्ता किती वाजले", "Europe/Berlin"),
    ("रोममध्ये आत्ता किती वाजले", "Europe/Rome"),
    ("झुरिचमध्ये आत्ता वेळ काय आहे", "Europe/Zurich"),
])
def test_clock_asks_not_memory(tmp_path, text, needle):
    panel, calls = _panel(tmp_path, FakeSurface(""))
    out = panel.conversation.handle(text, session="ck13")
    assert calls == [], out
    assert needle in out["answer"], out
    assert "Yaad rakh" not in out["answer"], out


# -- F. extract hearsay / stale / identity ---------------------------

def _extract(text, cat, query):
    return extract_results(text, url=SEARCH, category=cat,
                           query=query, fetched_at=NOW)


@pytest.mark.parametrize("text,cat,query", [
    ("Reddit post gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("Discord message gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("Signal group gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("Quora answer gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("Twitter post gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("Dukandaar ne bola gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("Auto wala ne kaha gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("Chai wale ne bataya gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("Rishtedaar ne bola gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("Gold price 72500 rupees teen divas juna aahe today\n",
     "price", "gold price today"),
    ("Hong Kong dollar rate today 11 rupees\n",
     "price", "singapore dollar rate today"),
    ("HDFC Life share price today 700 rupees\n",
     "price", "hdfc bank share price today"),
])
def test_extract_vetoed(text, cat, query):
    with pytest.raises(LiveLookupUnavailable):
        _extract(text, cat, query)


@pytest.mark.parametrize("text,cat,query,figure", [
    ("Hong Kong dollar rate today 11 rupees\n",
     "price", "hong kong dollar rate today", "11"),
    ("HDFC Bank share price today 1700 rupees\n",
     "price", "hdfc bank share price today", "1700"),
])
def test_extract_kept(text, cat, query, figure):
    got = _extract(text, cat, query)
    assert figure in " ".join(r["text"] for r in got)
    assert "search results" in got[0]["source"], got


# -- G. compose units / stale / tolerance ----------------------------

def _res(text, source="A"):
    return {"text": text, "source": source,
            "fetched_at": NOW - 60}


@pytest.mark.parametrize("a,b", [
    ("Length 1 chain", "Length 20.117 metre"),
    ("Length 1 rod", "Length 5.029 metre"),
    ("Weight 1 ratti", "Weight 0.1215 gram"),
    ("Area 1 marla", "Area 25.293 sq m"),
    ("Area 1 kanal", "Area 505.857 sq m"),
    ("Length 1 hand", "Length 0.1016 metre"),
    ("Volume 1 tablespoon", "Volume 14.787 ml"),
    ("Data 8 bit", "Data 1 byte"),
    ("Area 1 are", "Area 100 sq m"),
    ("Area 10 sq yard", "Area 8.361 sq m"),
    ("Volume 10 pint", "Volume 4.732 litre"),
    ("Volume 10 cup", "Volume 2.366 litre"),
    ("Length 1 league", "Length 4828.032 metre"),
    ("Weight 10 dram", "Weight 17.718 gram"),
    ("Energy 1 kwh", "Energy 3600000 joule"),
    ("Pressure 1 bar", "Pressure 100 kilopascal"),
])
def test_compose_unit_equivalent_not_conflict(a, b):
    ans, _ = compose_live_answer(
        [_res(a), _res(b, "B")], category="price",
        query="x", now=NOW)
    assert "alag" not in ans.lower(), ans
    assert "source: A" in ans and "source: B" in ans, ans


@pytest.mark.parametrize("text", [
    "Gold price 72500 rupees gyarah din purana hai",
    "Gold price 72500 rupees teen divas juna aahe",
    "Gold price 72500 rupees paach divas juna aahe",
    "Gold price 72500 rupees ek mahina juna aahe",
    "Gold price 72500 rupees gelya aathvadyacha aahe",
    "Gold price 72500 rupees last monday ka hai",
    "Gold price 72500 rupees two weeks old hai",
    "Gold price 72500 rupees a month old hai",
    "Gold price 72500 rupees fortnight old hai",
    "सोने भाव 72500 रुपये तीन दिवस जुना आहे",
])
def test_compose_stale_labelled(text):
    ans, _ = compose_live_answer(
        [_res(text)], category="price",
        query="gold price today", now=NOW)
    assert "stale" in ans.lower(), ans


@pytest.mark.parametrize("a,b,conflict", [
    # Exactly at the tolerance boundary agrees (<=),
    # either clause order; just over conflicts.
    ("Gold price 200 rupees today",
     "Gold price 203 rupees today", False),
    ("Gold price 200 rupees today",
     "Gold price 203.01 rupees today", True),
    ("Gold price 203 rupees today",
     "Gold price 200 rupees today", False),
    ("Gold price 203.01 rupees today",
     "Gold price 200 rupees today", True),
    # Negative figures keep their sign: -1 vs +1 is a
    # real conflict, -10 vs -9.4 is the 0.6 boundary.
    ("Temperature -1 degrees today",
     "Temperature 1 degrees today", True),
    ("Temperature -10 degrees today",
     "Temperature -9.4 degrees today", False),
    ("Temperature -10 degrees today",
     "Temperature -9.39 degrees today", True),
    ("Temperature -9.4 degrees today",
     "Temperature -10 degrees today", False),
])
def test_compose_conflict_tolerance(a, b, conflict):
    ans, _ = compose_live_answer(
        [_res(a), _res(b, "B")], category="weather",
        query="x today", now=NOW)
    assert ("alag" in ans.lower()) is conflict, ans


# -- H. invented figure fake / search-lane provenance ----------------

@pytest.mark.parametrize("answer", [
    "Mausam 29 degree hai source: reddit",
    "Mausam 29 degree hai source: discord",
    "Mausam 29 degree hai source: signal group",
    "Mausam 29 degree hai source: quora",
    "Mausam 29 degree hai source: dukandaar",
    "Mausam 29 degree hai source: auto wala",
    "Mausam 29 degree hai source: rishtedaar",
    "Reddit ke hisaab se 29 degree hai",
    "Discord ke hisaab se 29 degree hai",
])
def test_invented_figure_fake_provenance(answer):
    assert invented_live_figure(
        "aaj mausam kaisa hai", answer) is True


@pytest.mark.parametrize("answer", [
    # The search lane is labelled with its host: that is
    # real provenance, never a bare "google/search".
    "Mausam 29 degree hai (source: www.google.co.in "
    "search results, abhi-abhi)",
    "Mausam 29 degree hai (source: html.duckduckgo.com "
    "search results, abhi-abhi)",
    "Mausam 29 degree hai (source: www.example.com "
    "search results, abhi-abhi)",
])
def test_search_lane_source_labelled_not_invented(answer):
    assert invented_live_figure(
        "aaj mausam kaisa hai", answer) is False


# -- I. minimisation --------------------------------------------------

@pytest.mark.parametrize("query,cat,leak", [
    ("weather batao mere pg ke paas", "weather", "pg"),
    ("traffic batao mere kamre ke paas", "traffic", "kamre"),
    ("weather batao hamare khet ke paas", "weather", "khet"),
    ("traffic batao bhai ke pg ke paas", "traffic", "pg"),
    ("weather batao mere dance class ke paas",
     "weather", "dance"),
    ("traffic batao mere cricket academy ke paas",
     "traffic", "academy"),
    ("weather batao meri dawai ki dukan ke paas",
     "weather", "dawai"),
    ("weather batao mere room ke paas", "weather", "room"),
    ("traffic batao mere plot ke paas", "traffic", "plot"),
    ("हवामान सांग माझ्या जिमजवळ", "weather", "जिम"),
    ("ट्रॅफिक सांग माझ्या घराजवळ", "traffic", "घरा"),
])
def test_minimise_strips_personal_context(query, cat, leak):
    got = minimise_query(query, category=cat, place="Thane",
                         private_terms=())
    assert got is None or leak not in got.lower(), got


def test_minimise_keeps_sangrahalay_holiday_entity():
    got = minimise_query("aaj sangrahalay band aahe ka",
                         category="holiday")
    assert got and "sangrahalay" in got.lower(), got
    assert "holiday" in got.lower(), got


# -- J. compound tail: both clauses answered --------------------------

@pytest.mark.parametrize("text", [
    "Thane madhe hawaman kase aahe ani score kay aahe",
    "score kay aahe ani Thane madhe hawaman kase aahe",
])
def test_compound_both_figures(tmp_path, text):
    surface = FakeSurface(
        "Thane weather today 29 degrees\n"
        "India score 300/5 today\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(text, session="cp13")
    assert calls == [], out
    assert "300/5" in out["answer"], out
    assert "29" in out["answer"], out
