"""crazy191 live-info round5 holdouts (unseen, fakes only).

Round4 (crazy173) pinned thinking speech, bare-kal, same-name
qualifiers, train/flight numbers, SEO/wall vetoes, pronoun
binding, IST/unit labels and address/OTP minimisation.  This
round goes deeper on the same seams: Devanagari category
vocabulary (batmya/thandi/garmi/match/traffic/daam), thinking
and reported variants in three scripts, declarative statements
that are not questions, kal-raat/parso/Devanagari-kal and
din-baad/pehle offsets, region-qualified and Devanagari places,
pronoun binding across an intervening ack (never across
sessions), sponsored/affiliate/commerce and prediction lines,
date-word identity in evidence, spaced service numbers,
lb/miles/zone conversions and lakh/per-kg equivalence,
plate/handle/url/salary/health query minimisation, and
executor stale-tab/timeout/cache-separation honesty.
"""
from __future__ import annotations

import datetime
import time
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
    def __init__(self, text="", url=None, sticky_url=False):
        self.text = text
        self.url = url
        self.sticky_url = sticky_url
        self.opened = []

    def open(self, target):
        self.opened.append(target)
        if not self.sticky_url:
            # A real surface navigates to the opened page;
            # sticky_url models a leftover stale tab.
            self.url = target
        return "evidence: navigated"

    def observe(self):
        return SimpleNamespace(text=self.text,
                               url=self.url or "",
                               title="Search")


def lane(surface, *, enabled=True, clock=lambda: NOW,
         timeout_s=5.0):
    return LiveLookupLane(
        surface_provider=lambda: surface,
        enabled_provider=lambda: enabled, clock=clock,
        private_terms_provider=lambda: (),
        timeout_s=timeout_s)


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
    ("आजची ठळक बातम्या काय आहेत", "news"),
    ("आज की सुर्खियाँ क्या हैं", "news"),
    ("उद्या थंडी किती असेल", "weather"),
    ("आज उकाडा किती आहे", "weather"),
    ("आज गर्मी कितनी है", "weather"),
    ("आज ठंड कितनी है", "weather"),
    ("आज मैच कौन जीत रहा है", "score"),
    ("आज सामना चालू आहे का", "score"),
    ("आज ट्रैफिक कैसा है", "traffic"),
    ("रस्ता बंद आहे का", "traffic"),
    ("चांदी का दाम कितना है", "price"),
    ("Rajdhani Express late hai kya", "transit"),
    ("Vande Bharat kab aayegi", "transit"),
    ("flight 6E234 kab land hogi", "transit"),
    ("udya paus padel ka Thane madhe", "weather"),
    ("chhata gheu ka udya", "weather"),
    ("nifty aaj kitne points par band hua", "price"),
    ("dusri team ko kitne runs chahiye", "score"),
    ("aaj dilli mein kitni garmi hai", "weather"),
    ("petrol ka daam aaj kitna hai", "price"),
])
def test_new_live_shapes(text, cat):
    got = classify_live_info(text)
    assert got and got["category"] == cat, (text, got)
    assert parse(text).slots.get("needs_live_check") is True


# -- B. thinking / reported / negated / declarative inert ------------

@pytest.mark.parametrize("text", [
    "sochta hu kal score dekh lunga",
    "mann kar raha hai score dekhne ka",
    "khayal hai ki kal baarish hogi",
    "mujhe lag raha hai kal traffic hoga",
    "umeed hai kal mausam achha hoga",
    "वाटतं उद्या पाऊस पडेल",
    "कदाचित उद्या पाऊस पडेल",
    "मुझे लगता है कल ट्रैफिक होगा",
    "सोच रहा हूँ आज सोने का भाव देख लूँ",
    "माँ पूछ रही थी स्कोर कितना है",
    "आई विचारत होती हवामान कसे आहे",
    "त्याने सांगितले स्कोअर किती आहे",
    "dost keh raha tha gold price badhega",
    "woh bol raha tha mausam kaisa hai",
    "kal baarish hui to match cancel hoga",
    "aaj ka score nahi dekhna hai",
    "price mat dikhao",
    "मौसम नहीं जानना है",
    "स्कोअर नको आहे",
    "kal baarish hui thi",
    "kal baarish hogi",
    "उद्या पाऊस पडेल",
    "kal train late hogi",
    "score barabar hai abhi",
])
def test_thinking_reported_declarative_inert(text):
    assert classify_live_info(text) is None, text
    assert not parse(text).slots.get("needs_live_check"), text


@pytest.mark.parametrize("text,cat", [
    ("kal baarish hogi kya", "weather"),
    ("उद्या पाऊस पडेल का", "weather"),
    ("kal train late hogi kya", "transit"),
    ("soch raha tha, ab batao score kya hai", "score"),
    ("वाटतं, उद्या हवामान कसे असेल सांग", "weather"),
])
def test_question_neighbours_still_live(text, cat):
    got = classify_live_info(text)
    assert got and got["category"] == cat, (text, got)


# -- C. kal / relative date disambiguation, deeper -------------------

@pytest.mark.parametrize("text,offset", [
    ("kal raat mausam kaisa hoga", 1),
    ("kal raat baarish hogi kya", 1),
    ("kal raat ka score kya tha", -1),
    ("parso ki news batao", -2),
    ("parso ka score batao", -2),
    ("parso mausam kaisa hoga", 2),
    ("कालचा स्कोअर किती होता", -1),
    ("कल का मौसम कैसा होगा", 1),
    ("कल का स्कोर बताओ", -1),
    ("परसों का स्कोर बताओ", -2),
    ("परसों मौसम कैसा होगा", 2),
    ("परवा हवामान कसे असेल", 2),
    ("परवाचा स्कोअर किती होता", -2),
    ("kalcha score kiti hota", -1),
    ("parvacha score kiti hota", -2),
    ("parva hawaman kase asel", 2),
    ("do din baad ka mausam kaisa hoga", 2),
    ("do din pehle score kya raha", -2),
    ("day before yesterday score kya raha", -2),
    ("aaj raat ka score kya hoga", 0),
])
def test_relative_date_offsets(text, offset):
    got = classify_live_info(text)
    assert got and got["date_offset_days"] == offset, (text, got)
    assert parse(text).slots.get("date_offset_days") == offset


def test_next_weekday_offset_and_no_place_garbage():
    today = datetime.date.today()
    expected = (0 - today.weekday()) % 7 or 7
    got = classify_live_info("next monday ka mausam kaisa hoga")
    assert got and got["date_offset_days"] == expected, got
    assert got["place"] is None, got
    got = classify_live_info("do din baad ka mausam kaisa hoga")
    assert got["place"] is None, got


# -- D. place identity: region qualifier + Devanagari ----------------

@pytest.mark.parametrize("text,place", [
    ("Aurangabad Maharashtra mein mausam kaisa hai",
     "Aurangabad Maharashtra"),
    ("patna bihar mein mausam kaisa hai", "Patna Bihar"),
    ("Cambridge England mein mausam kaisa hai",
     "Cambridge England"),
    ("hyderabad telangana mein mausam kaisa hai",
     "Hyderabad Telangana"),
    ("springfield illinois mein mausam kaisa hai",
     "Springfield Illinois"),
    ("weather in Springfield Missouri today",
     "Springfield Missouri"),
    ("ठाण्यात आज पाऊस पडेल का", "ठाणे"),
    ("मुंबईमध्ये आज पाऊस पडेल का", "मुंबई"),
    ("दिल्ली में आज मौसम कैसा है", "दिल्ली"),
    ("पुणे मध्ये हवामान कसे आहे", "पुणे"),
])
def test_place_identity_exact(text, place):
    got = classify_live_info(text)
    assert got and got["place"] == place, (text, got)


# -- E. pronoun follow-up binding, deeper ----------------------------

@pytest.mark.parametrize("text,cat", [
    ("uska score kya hai", "score"),
    ("wahan traffic kaisa hai", "traffic"),
    ("aur uski price", "price"),
    ("ani tyachi kimmat kiti", "price"),
    ("उसका स्कोर कितना है", "score"),
    ("वहाँ ट्रैफिक कैसा है", "traffic"),
])
def test_pronoun_followup_marked(text, cat):
    p = parse(text)
    assert p.slots.get("live_followup") is True, (text, p.slots)
    assert p.slots.get("pronoun_followup") is True, (text, p.slots)
    assert p.slots.get("live_info") == cat, (text, p.slots)


def test_named_entity_is_not_pronoun_followup():
    p = parse("reliance ki price kya hai")
    assert not p.slots.get("pronoun_followup"), p.slots


def test_pronoun_binds_across_intervening_ack(tmp_path):
    surface = FakeSurface("Thane weather today 29 degrees\n")
    panel, calls = _panel(tmp_path, surface)
    panel.conversation.handle(
        "Thane mein mausam kaisa hai", session="p1")
    panel.conversation.handle("thanks", session="p1")
    out = panel.conversation.handle(
        "waha ka weather kaisa hai", session="p1")
    assert calls == []
    assert "29" in out["answer"], out


def test_pronoun_never_binds_across_sessions(tmp_path):
    surface = FakeSurface("Thane weather today 29 degrees\n")
    panel, calls = _panel(tmp_path, surface)
    panel.conversation.handle(
        "Thane mein mausam kaisa hai", session="p2a")
    opened = len(surface.opened)
    out = panel.conversation.handle(
        "waha ka weather kaisa hai", session="p2b")
    assert len(surface.opened) == opened and calls == []
    assert out["status"] == "clarify"


def test_pronoun_date_shift_searches_tomorrow(tmp_path):
    surface = FakeSurface(
        "Reliance share price 2450 rupees today\n")
    panel, calls = _panel(tmp_path, surface)
    panel.conversation.handle(
        "reliance share price kya hai", session="p3")
    surface.text = "Reliance share price 2500 rupees tomorrow\n"
    out = panel.conversation.handle(
        "uski price kal kya hogi", session="p3")
    assert calls == [] and "2500" in out["answer"], out
    assert "tomorrow" in unquote_plus(
        surface.opened[-1]).lower()


def test_elliptical_parva_binds_with_offset(tmp_path):
    surface = FakeSurface("Thane weather today 29 degrees\n")
    panel, calls = _panel(tmp_path, surface)
    panel.conversation.handle(
        "Thane mein mausam kaisa hai", session="p4")
    surface.text = "Thane weather day after tomorrow 31 degrees\n"
    out = panel.conversation.handle("ani parva", session="p4")
    assert calls == [] and "31" in out["answer"], out
    assert "day after tomorrow" in unquote_plus(
        surface.opened[-1]).lower()


# -- F. extract: sponsored / prediction / wall / identity ------------

def _extract(text, cat, query):
    return extract_results(text, url=SEARCH, category=cat,
                           query=query, fetched_at=NOW)


@pytest.mark.parametrize("text,cat,query", [
    ("Ad · Thane weather today 29 degrees\n",
     "weather", "thane weather today"),
    ("Affiliate link: gold price 72500 rupees today\n",
     "price", "gold price today"),
    ("Buy now gold price 72500 rupees offer today\n",
     "price", "gold price today"),
    ("Reliance share price expected to reach 3000 rupees\n",
     "price", "reliance share price today"),
    ("Gold price may rise to 80000 rupees\n",
     "price", "gold price today"),
    ("India expected to score 300 runs today\n",
     "score", "india live score"),
    ("0 results for Thane weather today\n",
     "weather", "thane weather today"),
    ("Thane weather tomorrow 31 degrees\n",
     "weather", "thane weather today"),
    ("India score today 300/5\n",
     "score", "india score yesterday"),
    ("Reliance Power share price 45 rupees today\n",
     "price", "reliance industries share price today"),
    ("Flight AI203 delayed 2 hours\n",
     "transit", "flight ai 202 status"),
    ("Train 5622 running late 40 minutes\n",
     "transit", "train 5621 status"),
    ("Mumbai vs Delhi score 300/5\n",
     "score", "mumbai vs chennai score"),
    ("Springfield Illinois weather today 20 degrees\n",
     "weather", "springfield missouri weather today"),
    ("Paris France weather today 18 degrees\n",
     "weather", "paris texas weather today"),
    ("प्रायोजित: ठाणे मौसम आज 29 डिग्री\n",
     "weather", "thane weather today"),
    ("कोई परिणाम नहीं मिला ठाणे मौसम 29\n",
     "weather", "thane weather today"),
])
def test_extract_vetoed_or_wrong_identity(text, cat, query):
    with pytest.raises(LiveLookupUnavailable):
        _extract(text, cat, query)


@pytest.mark.parametrize("text,cat,query,figure", [
    ("Gold price rose to 72500 rupees today\n",
     "price", "gold price today", "72500"),
    ("Thane weather expected 29 degrees tomorrow\n",
     "weather", "thane weather tomorrow", "29"),
    ("Thane weather today 29 degrees tomorrow 31 degrees\n",
     "weather", "thane weather tomorrow", "31"),
    ("Flight AI 202 delayed 2 hours\n",
     "transit", "flight ai202 status", "2 hours"),
    ("Train 5621 running late 40 minutes\n",
     "transit", "train 5621 status", "40"),
    ("Mumbai vs Chennai score 300/5\n",
     "score", "mumbai vs chennai score", "300/5"),
    ("Springfield Missouri weather today 22 degrees\n",
     "weather", "springfield missouri weather today", "22"),
])
def test_extract_neighbours_kept(text, cat, query, figure):
    got = _extract(text, cat, query)
    assert figure in " ".join(r["text"] for r in got)


@pytest.mark.parametrize("text,cat,query", [
    ("Members only: Thane weather today 29 degrees\n",
     "weather", "thane weather today"),
    ("Create free account to view India score 300/5\n",
     "score", "india live score"),
    ("Premium content gold price 72500 rupees today\n",
     "price", "gold price today"),
])
def test_extract_wall_variants_human_lane(text, cat, query):
    with pytest.raises(LiveLookupUnavailable) as err:
        _extract(text, cat, query)
    msg = err.value.user_message.lower()
    assert "wall" in msg or "sign" in msg or "subscribe" in msg
    assert "guess" in msg


# -- G. compose: units / zones / equivalence / stale / partial -------

def _res(text, source="Example", age=60, **kw):
    return {"text": text, "source": source,
            "fetched_at": NOW - age, **kw}


def test_compose_lb_to_kg_labelled():
    ans, _ = compose_live_answer(
        [_res("Weight 70 lb")], category="price",
        query="weight kg mein kitna hai", now=NOW)
    assert "31.8" in ans and "kg" in ans.lower()


def test_compose_miles_to_km_labelled():
    ans, _ = compose_live_answer(
        [_res("Distance 10 miles")], category="traffic",
        query="distance km mein kitni hai", now=NOW)
    assert "16.1" in ans and "km" in ans.lower()


def test_compose_ist_to_gmt_labelled():
    ans, _ = compose_live_answer(
        [_res("Flight lands 20:00 IST")], category="transit",
        query="flight GMT mein kab land hogi", now=NOW)
    assert "14:30" in ans and "GMT" in ans


def test_compose_est_to_ist_rollover_labelled():
    ans, _ = compose_live_answer(
        [_res("Match starts 7:00 pm EST")], category="score",
        query="match IST mein kab shuru hoga", now=NOW)
    assert "05:30" in ans and "IST" in ans
    assert "agle din" in ans.lower()


def test_compose_bare_time_zone_not_assumed():
    ans, _ = compose_live_answer(
        [_res("Match starts 7:00 pm")], category="score",
        query="match IST mein kab shuru hoga", now=NOW)
    assert "05:30" not in ans and "00:30" not in ans
    low = ans.lower()
    assert "timezone" in low or "zone" in low
    assert "guess" in low


def test_compose_euro_rupees_no_invented_rate():
    ans, _ = compose_live_answer(
        [_res("Bitcoin 90000 euros")], category="price",
        query="bitcoin price rupees mein", now=NOW)
    assert "90000" in ans
    assert "guess nahi" in ans.lower()


@pytest.mark.parametrize("a,b,cat,query", [
    ("Silver 90000 rupees per kg",
     "Silver 9000 rupees per 100 gram", "price", "silver price"),
    ("Car price 1.5 lakh rupees",
     "Car price 150000 rupees", "price", "car price"),
    ("Train late by 3600 seconds",
     "Train late by 1 hour", "transit", "train status"),
])
def test_compose_unit_equivalent_not_conflict(a, b, cat, query):
    ans, _ = compose_live_answer(
        [_res(a, "A"), _res(b, "B")], category=cat,
        query=query, now=NOW)
    assert "alag" not in ans.lower(), ans


def test_compose_minutes_ago_stale_for_score():
    ans, _ = compose_live_answer(
        [_res("India score 300/5 updated 30 minutes ago")],
        category="score", query="india live score today",
        now=NOW)
    low = ans.lower()
    assert "stale" in low or "purana" in low, ans


def test_compose_today_snippet_for_tomorrow_labelled_stale():
    ans, _ = compose_live_answer(
        [_res("Thane weather today 29 degrees")],
        category="weather", query="thane weather tomorrow",
        date_offset_days=1, now=NOW)
    assert "29" in ans
    low = ans.lower()
    assert "stale" in low or "purana" in low, ans


def test_compose_leading_partial_snippet_labelled():
    ans, _ = compose_live_answer(
        [_res("...Thane weather today 29 degrees")],
        category="weather", query="thane weather today",
        now=NOW)
    assert "29" in ans
    assert "partial" in ans.lower() or "adhoora" in ans.lower()


# -- H. query minimisation, deeper ------------------------------------

@pytest.mark.parametrize("query,cat,leak", [
    ("traffic kaisa hai meri car MH12AB1234 hai",
     "traffic", "mh12ab1234"),
    ("score batao @shreesh.1201 ke liye", "score", "shreesh"),
    ("weather batao https://example.com/private page",
     "weather", "example.com"),
    ("gold price batao meri salary 50000 hai",
     "price", "50000"),
    ("score batao mujhe diabetes hai", "score", "diabetes"),
    ("मेरा पता 12 रोज़वुड हाइट्स ठाणे मौसम कैसा है",
     "weather", "रोज़वुड"),
    ("weather near my office in Hinjewadi", "weather", "office"),
    ("mom ke ghar ke paas weather kaisa hai Pune mein",
     "weather", "mom"),
    ("weather at 8FW4V75V+8F Thane", "weather", "8fw4v75v"),
])
def test_minimise_strips_more_personal(query, cat, leak):
    got = minimise_query(query, category=cat, place="Thane")
    assert got is None or leak not in got.lower(), got


def test_minimise_keeps_service_identity():
    got = minimise_query("flight ai 202 status",
                         category="transit")
    assert got and "202" in got
    got = minimise_query(
        "weather in Springfield Missouri today",
        category="weather", place="Springfield Missouri")
    assert got and "missouri" in got.lower()


# -- I. executor: stale tab / timeout / cache / failure honesty ------

def test_lane_stale_tab_wrong_entity_rejected():
    # Leftover tab showing another city's evidence: entity
    # identity vetoes it however fresh the fetch is.
    surface = FakeSurface(
        "Delhi weather today 35 degrees\n",
        url="https://www.google.com/search?q=delhi+weather",
        sticky_url=True)
    with pytest.raises(LiveLookupUnavailable) as err:
        lane(surface)("thane weather today", category="weather",
                      place="Thane")
    assert "guess" in err.value.user_message.lower()


def test_lane_matching_tab_query_kept():
    surface = FakeSurface(
        "Thane weather today 29 degrees\n",
        url="https://www.google.com/search?q="
            "thane+weather+today")
    got = lane(surface)("thane weather today",
                        category="weather", place="Thane")
    assert "29" in got[0]["text"]


def test_lane_timeout_late_result_not_cached():
    state = {"slow": True, "opened": 0}

    class SlowSurface(FakeSurface):
        def open(self, target):
            state["opened"] += 1
            if state["slow"]:
                time.sleep(0.4)
            return super().open(target)

    surface = SlowSurface("Thane weather today 29 degrees\n")
    lookup = lane(surface, timeout_s=0.05)
    with pytest.raises(LiveLookupUnavailable) as err:
        lookup("thane weather today", category="weather",
               place="Thane")
    assert "guess" in err.value.user_message.lower()
    state["slow"] = False
    got = lookup("thane weather today", category="weather",
                 place="Thane")
    assert "29" in got[0]["text"]
    assert state["opened"] == 2


def test_lane_cache_separated_by_place_and_date():
    surface = FakeSurface("Thane weather today 29 degrees\n")
    lookup = lane(surface)
    lookup("weather today", category="weather", place="Thane")
    surface.text = "Pune weather today 27 degrees\n"
    lookup("weather today", category="weather", place="Pune")
    surface.text = "Thane weather tomorrow 31 degrees\n"
    lookup("weather today", category="weather", place="Thane",
           date_offset_days=1)
    assert len(surface.opened) == 3, surface.opened


def test_lane_status_carries_no_query_text():
    surface = FakeSurface(
        "Reliance share price 2450 rupees today\n")
    lookup = lane(surface)
    lookup("reliance share price kya hai", category="price")
    assert "reliance" not in str(lookup.last_status).lower()


@pytest.mark.parametrize("page", [
    "Members only: Thane weather today 29 degrees\n",
    "0 results for Thane weather today\n",
    "Thane weather tomorrow 31 degrees\n",
])
def test_engine_failure_pages_honest(tmp_path, page):
    panel, calls = _panel(tmp_path, FakeSurface(page))
    out = panel.conversation.handle(
        "aaj Thane mein mausam kaisa hai", session="e1")
    assert calls == []
    assert out["status"] == "needs_live_check"
    assert "29" not in out["answer"]
    assert "31" not in out["answer"]


def test_engine_lookup_exception_pii_never_shipped(tmp_path):
    panel, calls = _panel(
        tmp_path, FakeSurface("Thane weather today 29 degrees\n"))

    def boom(query, **kw):
        raise RuntimeError("failed for user@example.com token")

    panel.live_lookup = boom
    panel.conversation.live_lookup = boom
    out = panel.conversation.handle(
        "aaj Thane mein mausam kaisa hai", session="e2")
    assert calls == []
    assert out["status"] == "needs_live_check"
    assert "example.com" not in out["answer"]
    assert "29" not in out["answer"]


@pytest.mark.parametrize("results", [
    [],
    [{"text": "Thane weather today 29 degrees"}],
    [{"text": "Thane weather today 29 degrees",
      "source": "", "fetched_at": NOW}],
])
def test_engine_unprovenanced_results_honest(tmp_path, results):
    panel, calls = _panel(
        tmp_path, FakeSurface("Thane weather today 29 degrees\n"))
    fake = lambda query, **kw: results  # noqa: E731
    panel.live_lookup = fake
    panel.conversation.live_lookup = fake
    out = panel.conversation.handle(
        "aaj Thane mein mausam kaisa hai", session="e3")
    assert calls == []
    assert out["status"] == "needs_live_check"
    assert "29" not in out["answer"]

