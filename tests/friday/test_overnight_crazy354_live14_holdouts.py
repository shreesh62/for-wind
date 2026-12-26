"""crazy354 live-info round14 holdouts (unseen, fakes only).

Beyond rounds 1-13: pavsachi-shakyata/vijancha/dhagala/
olawrishti weather, no-ball/wide/chauka/sahaa/run-out/
stumping/drs/dhavsankhya score, vruttapatra/dainik news,
auto/cab samp-strike, boat, mahamarg/sadak/pul traffic,
granthalaya/mahavidyalaya/anganwadi/pathshala closures,
yen/dirham/riyal/franc rate-kiti price, cuet/ssc/hsc exam
score floor, mhanat/bolat/sangat + forward reported inert,
sakali/parva past declarative, vagalta/siva/vagalata/
alawa/vyatirikt/except-for/other-than/aside refused nouns
(whole token, minimise + engine), chowkat/chauraha/nukkad/
nakyavar/vastit/basti/mohallyat pronoun places, new zone
cities/abbreviations + Devanagari city clocks, threads/
linkedin/instagram-story/watchman/doodh-paper-sabzi-auto
wala/group-chat/viral-video hearsay, qualified-currency
identity for a generic ask, fathom/chatak/masha/fluid-
ounce/cubic-foot/span/nibble/petabyte/calorie/btu/psi/
horsepower/sq-mile/sq-cm/long-short-ton/fortnight/decade/
gross/rankine/dunam/cubic-inch unit agreement, nav/akra
divas, solah/bees din, seven/ten/a-day/two-hours old,
don-aathvade/mahine, magchya/gelya/kalcha stale labels,
zero/negative tolerance boundaries, mess/canteen/library/
studio/centre/javal/mohalle/gaon/badminton-court
minimisation, and weather+news / score+price compounds.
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
    ("aaj pavsachi shakyata kiti aahe", "weather"),
    ("आज पावसाची शक्यता किती आहे", "weather"),
    ("आज विजांचा कडकडाट आहे का", "weather"),
    ("aaj dhagala aahe ka", "weather"),
    ("aaj olawrishti hogi kya", "weather"),
    ("aaj pavsacha andaz kay aahe", "weather"),
    ("aaj no-ball kiti zalya", "score"),
    ("wide kiti dile aaj", "score"),
    ("aaj cha chauka koni marla", "score"),
    ("sahaa koni marla aaj", "score"),
    ("aaj run-out kon zala", "score"),
    ("stumping koni keli aaj", "score"),
    ("aaj drs koni ghetla", "score"),
    ("aaj chi dhavsankhya kay aahe", "score"),
    ("aaj vruttapatrat kay aahe", "news"),
    ("aaj che vrutt kay aahe", "news"),
    ("दैनिकात आज काय आहे", "news"),
    ("auto samp aahe ka aaj", "traffic"),
    ("cab strike hai kya aaj", "traffic"),
    ("boat nighali ka aaj", "transit"),
    ("रिक्षा संप आहे का आज", "traffic"),
    ("aaj mahamarg band aahe ka", "traffic"),
    ("sadak band hai kya aaj", "traffic"),
    ("pul band hai kya aaj", "traffic"),
    ("आज महामार्ग बंद आहे का", "traffic"),
    ("aaj granthalaya band aahe ka", "holiday"),
    ("kal mahavidyalaya band aahe ka", "holiday"),
    ("आज ग्रंथालय बंद आहे का", "holiday"),
    ("उद्या महाविद्यालय बंद आहे का", "holiday"),
    ("aaj anganwadi band aahe ka", "holiday"),
    ("kal pathshala band hai kya", "holiday"),
    ("aaj yen cha rate kiti aahe", "price"),
    ("dirham cha rate kiti aahe", "price"),
    ("riyal cha rate kiti aahe", "price"),
    ("franc cha rate kiti aahe", "price"),
])
def test_new_live_shapes(text, cat):
    got = classify_live_info(text)
    assert got and got["category"] == cat, (text, got)
    assert parse(text).slots.get("needs_live_check") is True


def test_granthalaya_band_engine_labelled(tmp_path):
    surface = FakeSurface("Aaj granthalaya band aahe holiday\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "aaj granthalaya band aahe ka", session="gr14")
    assert calls == [], out
    assert "source:" in out["answer"].lower(), out
    assert "holiday" in unquote_plus(
        surface.opened[-1]).lower(), surface.opened


# -- B. inert reported / past / exam score ---------------------------

@pytest.mark.parametrize("text", [
    "cuet score batao mera",
    "ssc score batao mera",
    "hsc score batao mera",
    "aaji mhanat hotya paus padel ka",
    "आई म्हणत होती पाऊस पडेल का",
    "baba sangat hote hawaman kase aahe",
    "tai bolat hoti score kay aahe",
    "dost ne forward kiya score kya hai",
    "group var forward aala score kay aahe",
    "parva paus padla",
    "aaj sakali paus padla",
    "aaj sakali traffic khup hota",
])
def test_inert_frames(text):
    assert classify_live_info(text) is None, text
    assert not parse(text).slots.get("needs_live_check"), text


# -- C. vagalta / siva / alawa / aside refused noun ------------------

@pytest.mark.parametrize("text,cat", [
    ("hawaman vagalta score sanga", "score"),
    ("mausam ke siva score batao", "score"),
    ("हवामान वगळता स्कोअर सांग", "score"),
    ("except for weather score batao", "score"),
    ("other than weather score batao", "score"),
    ("weather aside score batao", "score"),
    ("leaving weather aside score batao", "score"),
    ("news ke alawa score batao", "score"),
])
def test_refused_category_never_wins(text, cat):
    got = classify_live_info(text)
    assert got and got["category"] == cat, (text, got)


@pytest.mark.parametrize("query,cat,leak", [
    ("news ke alawa score batao", "score", "news"),
    ("batmi vyatirikt score sanga", "score", "batmi"),
    ("score ke alawa hawaman batao", "weather", "score"),
    ("except for weather score batao", "score", "weather"),
    ("other than weather score batao", "score", "weather"),
    ("weather aside score batao", "score", "weather"),
    ("हवामान वगळता स्कोअर सांग", "score", "हवामान"),
    ("खबर के अलावा स्कोर बताओ", "score", "खबर"),
])
def test_minimise_refused_clause_not_searched(query, cat, leak):
    got = minimise_query(query, category=cat)
    assert got and leak not in got.lower(), got


@pytest.mark.parametrize("text,forbidden", [
    ("hawaman vagalta score sanga", "29"),
    ("news ke alawa score batao", "500"),
])
def test_except_engine_answers_score_only(tmp_path, text,
                                          forbidden):
    surface = FakeSurface(
        "Thane weather today 29 degrees\n"
        "India news headline today market up 500 points\n"
        "India score 300/5 today\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(text, session="ex14")
    assert calls == [], out
    assert "300/5" in out["answer"], out
    assert forbidden not in out["answer"], out


# -- D. pronoun place bind-or-clarify --------------------------------

@pytest.mark.parametrize("text", [
    "tya chowkat traffic kase aahe",
    "hya chowkat paus aahe ka",
    "us chauraha par traffic kaisa hai",
    "is nukkad par mausam kaisa hai",
    "tya nakyavar traffic kase aahe",
    "aaplya vastit paus aahe ka",
    "hamari basti mein mausam kaisa hai",
    "us basti mein traffic kaisa hai",
    "tya mohallyat hawaman kase aahe",
    "mere ilaake ka mausam kaisa hai",
    "त्या चौकात वाहतूक कशी आहे",
    "आपल्या वस्तीत पाऊस आहे का",
])
def test_pronoun_place_not_a_city(text):
    got = classify_live_info(text)
    assert got and got["place"] is None, (text, got)
    assert parse(text).slots.get("pronoun_followup") is True, text


def test_pronoun_basti_binds_previous_place(tmp_path):
    surface = FakeSurface("Thane traffic jam today 2 hours\n")
    panel, calls = _panel(tmp_path, surface)
    panel.conversation.handle(
        "Thane mein traffic kaisa hai", session="pb14")
    out = panel.conversation.handle(
        "us basti mein traffic kaisa hai", session="pb14")
    assert calls == [] and "jam" in out["answer"].lower(), out
    assert "thane" in unquote_plus(
        surface.opened[-1]).lower(), surface.opened


def test_pronoun_vastit_without_context_clarifies(tmp_path):
    surface = FakeSurface("Thane weather today 29 degrees\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "aaplya vastit paus aahe ka", session="pv14")
    assert surface.opened == [] and calls == []
    assert out["status"] == "clarify", out


# -- E. zone clock: new cities / abbreviations / Devanagari ----------

@pytest.mark.parametrize("text,needle", [
    ("kuala lumpur madhe aata kiti vajle",
     "Asia/Kuala_Lumpur"),
    ("taipei madhe aata vel kay aahe", "Asia/Taipei"),
    ("kuwait madhe aata kiti vajle", "Asia/Kuwait"),
    ("tehran madhe aata kiti vajle", "Asia/Tehran"),
    ("osaka madhe aata vel kay aahe", "Asia/Tokyo"),
    ("wellington madhe aata kiti vajle",
     "Pacific/Auckland"),
    ("kst mein abhi time kya hai", "Asia/Seoul"),
    ("hkt mein abhi time kya hai", "Asia/Hong_Kong"),
    ("msk mein abhi time kya hai", "Europe/Moscow"),
    ("sast mein abhi time kya hai", "Africa/Johannesburg"),
    ("nzst mein abhi time kya hai", "Pacific/Auckland"),
    ("awst mein abhi time kya hai", "Australia/Perth"),
    ("अमस्टरडॅममध्ये आत्ता किती वाजले", "Europe/Amsterdam"),
    ("स्टॉकहोममध्ये आत्ता किती वाजले", "Europe/Stockholm"),
    ("ऑकलंडमध्ये आत्ता किती वाजले", "Pacific/Auckland"),
    ("मेलबर्नमध्ये आत्ता वेळ काय आहे", "Australia/Melbourne"),
])
def test_clock_asks_not_memory(tmp_path, text, needle):
    panel, calls = _panel(tmp_path, FakeSurface(""))
    out = panel.conversation.handle(text, session="ck14")
    assert calls == [], out
    assert needle in out["answer"], out
    assert "Yaad rakh" not in out["answer"], out


# -- F. extract hearsay / identity / stale ---------------------------

def _extract(text, cat, query):
    return extract_results(text, url=SEARCH, category=cat,
                           query=query, fetched_at=NOW)


@pytest.mark.parametrize("text,cat,query", [
    ("Threads post gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("LinkedIn post gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("Instagram story gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("Watchman ne bola gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("Doodh wala ne bola gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("Paper wala ne kaha gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("Sabzi wale ne bataya gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("Auto wale ne kaha gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("Bazaar mein suna gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("Group chat mein aaya gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("Viral video gold price 72500 rupees today\n",
     "price", "gold price today"),
    # A qualified currency never answers a generic ask.
    ("Brunei dollar rate today 62 rupees\n",
     "price", "dollar rate today"),
    ("Egyptian pound rate today 2 rupees\n",
     "price", "pound rate today"),
    ("Gold price 72500 rupees seven days old today\n",
     "price", "gold price today"),
])
def test_extract_vetoed(text, cat, query):
    with pytest.raises(LiveLookupUnavailable):
        _extract(text, cat, query)


@pytest.mark.parametrize("text,cat,query,figure", [
    ("Brunei dollar rate today 62 rupees\n",
     "price", "brunei dollar rate today", "62"),
    ("Egyptian pound rate today 2 rupees\n",
     "price", "egyptian pound rate today", "2"),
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
    ("Length 1 fathom", "Length 1.8288 metre"),
    ("Weight 1 chatak", "Weight 58.32 gram"),
    ("Weight 1 masha", "Weight 0.972 gram"),
    ("Volume 10 fluid ounce", "Volume 0.296 litre"),
    ("Volume 1 cubic foot", "Volume 28.317 litre"),
    ("Length 1 span", "Length 0.2286 metre"),
    ("Data 8 nibble", "Data 4 byte"),
    ("Data 1 petabyte", "Data 1024 tb"),
    ("Energy 1000000 calorie", "Energy 4184000 joule"),
    ("Energy 1000 btu", "Energy 1055000 joule"),
    ("Pressure 10 psi", "Pressure 68.95 kilopascal"),
    ("Power 10 horsepower", "Power 7.457 kw"),
    ("Area 1 sq mile", "Area 2589988 sq m"),
    ("Area 10000 sq cm", "Area 1 sq m"),
    ("Weight 1 long ton", "Weight 1016 kg"),
    ("Weight 1 short ton", "Weight 907 kg"),
    ("Time 1 fortnight", "Time 14 days"),
    ("Time 2 decade", "Time 20 years"),
    ("Count 1 gross", "Count 144"),
    ("Temperature 527.67 rankine", "Temperature 20 degrees"),
    ("Area 1 dunam", "Area 1000 sq m"),
    ("Volume 1 cubic inch", "Volume 16.387 ml"),
])
def test_compose_unit_equivalent_not_conflict(a, b):
    ans, _ = compose_live_answer(
        [_res(a), _res(b, "B")], category="price",
        query="x", now=NOW)
    assert "alag" not in ans.lower(), ans
    assert "source: A" in ans and "source: B" in ans, ans


@pytest.mark.parametrize("text", [
    "Gold price 72500 rupees nav divas juna aahe",
    "Gold price 72500 rupees akra divas juna aahe",
    "Gold price 72500 rupees solah din purana hai",
    "Gold price 72500 rupees bees din purana hai",
    "Gold price 72500 rupees seven days old hai",
    "Gold price 72500 rupees ten days old hai",
    "Gold price 72500 rupees a day old hai",
    "Gold price 72500 rupees two hours old hai",
    "Gold price 72500 rupees don aathvade june aahet",
    "Gold price 72500 rupees don mahine june aahet",
    "Gold price 72500 rupees magchya mahinyacha aahe",
    "Gold price 72500 rupees gelya varshacha aahe",
    "Gold price 72500 rupees kalcha aahe",
])
def test_compose_stale_labelled(text):
    ans, _ = compose_live_answer(
        [_res(text)], category="price",
        query="gold price today", now=NOW)
    assert "stale" in ans.lower(), ans


@pytest.mark.parametrize("a,b,conflict", [
    ("Temperature 0 degrees today",
     "Temperature 0.6 degrees today", False),
    ("Temperature 0 degrees today",
     "Temperature 0.61 degrees today", True),
    ("Temperature -0.3 degrees today",
     "Temperature 0.3 degrees today", False),
    ("Temperature -0.3 degrees today",
     "Temperature 0.31 degrees today", True),
    ("Gold price 40 rupees today",
     "Gold price 40.6 rupees today", False),
    ("Gold price 1000 rupees today",
     "Gold price 1015 rupees today", False),
    ("Gold price 1000 rupees today",
     "Gold price 1015.01 rupees today", True),
    ("Temperature -1000 degrees today",
     "Temperature -1015 degrees today", False),
])
def test_compose_conflict_tolerance(a, b, conflict):
    ans, _ = compose_live_answer(
        [_res(a), _res(b, "B")], category="weather",
        query="x today", now=NOW)
    assert ("alag" in ans.lower()) is conflict, ans


# -- H. invented figure fake / search-lane provenance ----------------

@pytest.mark.parametrize("answer", [
    "Mausam 29 degree hai source: threads",
    "Mausam 29 degree hai source: linkedin",
    "Mausam 29 degree hai source: watchman",
    "Mausam 29 degree hai source: doodh wala",
    "Mausam 29 degree hai source: paper wala",
    "Mausam 29 degree hai source: group chat",
    "Threads ke hisaab se 29 degree hai",
])
def test_invented_figure_fake_provenance(answer):
    assert invented_live_figure(
        "aaj mausam kaisa hai", answer) is True


@pytest.mark.parametrize("answer", [
    "Mausam 29 degree hai (source: www.google.co.uk "
    "search results, abhi-abhi)",
    "Mausam 29 degree hai (source: search.example.org "
    "search results, abhi-abhi)",
])
def test_search_lane_source_labelled_not_invented(answer):
    assert invented_live_figure(
        "aaj mausam kaisa hai", answer) is False


# -- I. minimisation --------------------------------------------------

@pytest.mark.parametrize("query,cat,leak", [
    ("weather batao mere mess ke paas", "weather", "mess"),
    ("traffic batao mere canteen ke paas",
     "traffic", "canteen"),
    ("weather batao meri library ke paas",
     "weather", "library"),
    ("weather batao mere yoga studio ke paas",
     "weather", "studio"),
    ("traffic batao mere tuition centre ke paas",
     "traffic", "centre"),
    ("hawaman sanga majhya ghara javal", "weather", "ghara"),
    ("traffic sanga majhya shala javal", "traffic", "shala"),
    ("weather batao hamare mohalle ke paas",
     "weather", "mohalle"),
    ("traffic batao apne area ke paas", "traffic", "area"),
    ("weather batao mere gaon ke paas", "weather", "gaon"),
    ("traffic batao mere badminton court ke paas",
     "traffic", "badminton"),
])
def test_minimise_strips_personal_context(query, cat, leak):
    got = minimise_query(query, category=cat, place="Thane",
                         private_terms=())
    assert got is None or leak not in got.lower(), got


# -- J. compound tail: both clauses answered --------------------------

@pytest.mark.parametrize("text,evidence,needles", [
    ("Thane madhe hawaman kase aahe ani batmi kay aahe",
     "Thane weather today 29 degrees\n"
     "India news headline today market up 500 points\n",
     ("29", "500")),
    ("batmi kay aahe ani Thane madhe hawaman kase aahe",
     "Thane weather today 29 degrees\n"
     "India news headline today market up 500 points\n",
     ("29", "500")),
    ("score kay aahe ani sone cha dar kay aahe aaj",
     "India score 300/5 today\n"
     "Gold price 72500 rupees today\n",
     ("300/5", "72500")),
])
def test_compound_both_figures(tmp_path, text, evidence,
                               needles):
    surface = FakeSurface(evidence)
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(text, session="cp14")
    assert calls == [], out
    for needle in needles:
        assert needle in out["answer"], out
