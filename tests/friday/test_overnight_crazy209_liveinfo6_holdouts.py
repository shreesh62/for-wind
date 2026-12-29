"""crazy209 live-info round6 holdouts (unseen, fakes only).

Beyond crazy144/173/191: everyday EN/HI/MR/Devanagari
weather/news/price/score/train/place/time/date vocabulary,
reported/conditional/history/stale/pronoun/units/
minimisation/evidence/source labelling, quoted/past/inert
frames, compound live asks and executor read-back honesty.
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
    def __init__(self, text="", url=None, sticky_url=False):
        self.text = text
        self.url = url
        self.sticky_url = sticky_url
        self.opened = []

    def open(self, target):
        self.opened.append(target)
        if not self.sticky_url:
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
        private_terms_provider=lambda: ())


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
    ("aaj dhup kaisi hai", "weather"),
    ("barsaat hogi kya aaj", "weather"),
    ("आज धूप कैसी है", "weather"),
    ("aaj sardi kitni pad rahi hai", "weather"),
    ("loo chal rahi hai kya aaj", "weather"),
    ("udya hawamanacha andaj kay aahe", "weather"),
    ("aaj paavs padel ka", "weather"),
    ("pavas kiti padnar aahe udya", "weather"),
    ("cng ka rate aaj kitna hai", "price"),
    ("mahangai dar aaj kitni hai", "price"),
    ("share bazaar aaj kaisa band hua", "price"),
    ("tamatar kitne rupaye kilo hai aaj", "price"),
    ("doodh ka rate kitna hai", "price"),
    ("धावसंख्या किती आहे", "score"),
    ("overs kitne hue hain", "score"),
    ("kaun batting kar raha hai abhi", "score"),
    ("target kitna mila hai team ko", "score"),
    ("match kab shuru hoga aaj", "score"),
    ("match kitne baje hai aaj", "score"),
    ("bus kitne baje aayegi", "transit"),
    ("local band hai kya aaj", "transit"),
    ("गाडी किती वाजता येईल", "transit"),
    ("rasta khula hai kya abhi", "traffic"),
    ("road khuli hai kya aaj", "traffic"),
])
def test_new_live_shapes(text, cat):
    got = classify_live_info(text)
    assert got and got["category"] == cat, (text, got)
    assert parse(text).slots.get("needs_live_check") is True


@pytest.mark.parametrize("text,needle", [
    ("aaj kaunsi tarikh hai", "15 January 2027"),
    ("आज तारीख काय आहे", "15 January 2027"),
    ("tokyo mein abhi time kya hai", "Asia/Tokyo"),
    ("london mein abhi time kya hai", "Europe/London"),
    ("abhi kitne baje hain", "Asia/Kolkata"),
])
def test_time_date_from_clock_not_memory(tmp_path, text, needle):
    panel, calls = _panel(
        tmp_path, FakeSurface("Thane weather today 29 degrees\n"))
    out = panel.conversation.handle(text, session="td1")
    assert calls == [], out
    assert needle in out["answer"], out
    assert "Yaad rakh" not in out["answer"], out


def test_tokyo_time_is_not_ist_time(tmp_path):
    panel, calls = _panel(tmp_path, FakeSurface(""))
    out = panel.conversation.handle(
        "tokyo mein abhi time kya hai", session="td2")
    # NOW is 13:30 IST; Tokyo is 17:00 the same day.
    assert "05:00 PM" in out["answer"], out
    assert calls == []


# -- B. reported / conditional / quoted / history inert --------------

@pytest.mark.parametrize("text", [
    "if it rains tomorrow we cancel weather plan",
    "unless train late ho tab tak wait karenge",
    "kadachit udya train late hoil",
    "woh keh raha hai price badhega",
    "\"aaj mausam kaisa hai\" ye likho",
    "'score kya hai' translate karo",
    "'score kya hai' ye message aaya tha",
    "example: weather kaisa hai aaj",
    "gelya aathvadyat paus padla hota",
    "batmya sangu naka",
    "news mat sunao",
    "ti mhanali hawaman changla aahe",
])
def test_inert_frames(text):
    assert classify_live_info(text) is None, text
    assert not parse(text).slots.get("needs_live_check"), text


@pytest.mark.parametrize("text,cat", [
    ("if it rains tomorrow, weather kaisa hoga batao",
     "weather"),
    ("woh keh raha tha, ab score batao", "score"),
    ("kal mausam kaisa tha batao", "weather"),
    ("parso train late thi kya", "transit"),
])
def test_live_neighbours_of_inert(text, cat):
    got = classify_live_info(text)
    assert got and got["category"] == cat, (text, got)


def test_quoted_engine_never_searches(tmp_path):
    surface = FakeSurface("India score 300/5 today\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "'score kya hai' ye message aaya tha", session="q1")
    assert surface.opened == [], surface.opened
    assert out["status"] != "needs_live_check", out
    assert "300" not in out["answer"], out


# -- C. place / date / pronoun identity ------------------------------

@pytest.mark.parametrize("text,place", [
    ("Thane West mein mausam kaisa hai", "Thane West"),
    ("weather in Bandra West today", "Bandra West"),
    ("ठाण्याचं हवामान कसं आहे", "ठाणे"),
    ("गोव्यामध्ये पाऊस पडेल का", "गोवा"),
    ("train kitni der mein aayegi", None),
    ("aadhe ghante mein train aayegi kya", None),
])
def test_place_identity(text, place):
    got = classify_live_info(text)
    assert got and got["place"] == place, (text, got)


@pytest.mark.parametrize("text,offset", [
    ("kal subah ka score batao", -1),
    ("kal subah mausam kaisa hoga", 1),
    ("teen din baad mausam kaisa hoga", 3),
    ("3 din pehle score kya tha", -3),
])
def test_date_offsets(text, offset):
    got = classify_live_info(text)
    assert got and got["date_offset_days"] == offset, (text, got)


def test_last_weekday_offset():
    import datetime
    behind = (datetime.date.today().weekday() - 0) % 7 or 7
    got = classify_live_info("gelya somvari score kiti hota")
    assert got and got["date_offset_days"] == -behind, got


@pytest.mark.parametrize("text,cat", [
    ("tichi kimmat kiti aahe", "price"),
    ("tyacha score kiti aahe", "score"),
    ("tithla hawaman kase aahe", "weather"),
])
def test_pronoun_shapes_marked(text, cat):
    p = parse(text)
    assert p.slots.get("pronoun_followup") is True, p.slots
    assert p.slots.get("live_info") == cat, p.slots


def test_pronoun_tichi_binds_previous_entity(tmp_path):
    surface = FakeSurface(
        "Reliance share price 2450 rupees today\n")
    panel, calls = _panel(tmp_path, surface)
    panel.conversation.handle(
        "reliance share price kya hai", session="pr1")
    out = panel.conversation.handle(
        "tichi kimmat kiti aahe", session="pr1")
    assert calls == [] and "2450" in out["answer"], out
    assert "reliance" in unquote_plus(
        surface.opened[-1]).lower(), surface.opened


def test_pronoun_without_context_clarifies(tmp_path):
    surface = FakeSurface(
        "Reliance share price 2450 rupees today\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "tichi kimmat kiti aahe", session="pr2")
    assert surface.opened == [] and calls == []
    assert out["status"] == "clarify", out


# -- D. extract: ads / prediction / identity -------------------------

def _extract(text, cat, query):
    return extract_results(text, url=SEARCH, category=cat,
                           query=query, fetched_at=NOW)


@pytest.mark.parametrize("text,cat,query", [
    ("Thane weather today 29 degrees (advertisement)\n",
     "weather", "thane weather today"),
    ("[Ad] Thane weather today 29 degrees\n",
     "weather", "thane weather today"),
    ("Thane weather today 29 degrees - ad\n",
     "weather", "thane weather today"),
    ("Analysts say gold price will reach 80000 rupees\n",
     "price", "gold price today"),
    ("India will score 300 runs today experts say\n",
     "score", "india live score today"),
    ("Gold price today 72500 rupees forecast for "
     "tomorrow 73000\n", "price", "gold price today"),
])
def test_extract_vetoed(text, cat, query):
    with pytest.raises(LiveLookupUnavailable):
        _extract(text, cat, query)


@pytest.mark.parametrize("text,cat,query,figure", [
    ("Pune weather today 27 degrees\n"
     "Thane weather today 29 degrees\n",
     "weather", "thane weather today", "29"),
    ("Thane West weather today 29 degrees\n",
     "weather", "thane west weather today", "29"),
    ("सोन्याचा भाव आज ७२५०० रुपये\n",
     "price", "gold price today", "७२५००"),
    ("ठाणे हवामान आज २९ डिग्री\n",
     "weather", "thane weather today", "२९"),
    ("Flight AI202 on time\n",
     "transit", "flight ai202 status", "AI202"),
])
def test_extract_kept(text, cat, query, figure):
    got = _extract(text, cat, query)
    assert figure in " ".join(r["text"] for r in got)
    assert all(r["source"] for r in got)


def test_extract_source_is_search_page_not_publisher():
    got = _extract("Thane weather today 29 degrees\n",
                   "weather", "thane weather today")
    assert "search results" in got[0]["source"]


# -- E. compose: units / stale / conflict tolerance ------------------

def _res(text, source="A", age=60, **kw):
    return {"text": text, "source": source,
            "fetched_at": NOW - age, **kw}


@pytest.mark.parametrize("a,b,cat,query", [
    ("Distance 5 km", "Distance 3.1 miles",
     "traffic", "distance"),
    ("Temp 29 degrees celsius", "Temp 84 degrees fahrenheit",
     "weather", "weather"),
    ("Rain 25.4 mm", "Rain 1 inch", "weather", "rain"),
    ("Weight 70 kg", "Weight 154 lb", "price", "weight"),
    ("Speed 60 kmph", "Speed 37 mph", "traffic", "speed"),
    ("Gold 7250 rupees per gram",
     "Gold 72500 rupees per 10 gram", "price", "gold price"),
])
def test_compose_unit_equivalent_not_conflict(a, b, cat, query):
    ans, _ = compose_live_answer(
        [_res(a, "A"), _res(b, "B")], category=cat,
        query=query, now=NOW)
    assert "alag" not in ans.lower(), ans
    assert "source: A" in ans and "source: B" in ans, ans


@pytest.mark.parametrize("text,cat,query,kw", [
    ("Thane weather today 29 degrees", "weather",
     "thane weather yesterday", {"date_offset_days": -1}),
    ("Thane weather tomorrow 31 degrees", "weather",
     "thane weather yesterday", {"date_offset_days": -1}),
    ("India score 300/5 updated 20 minutes ago", "score",
     "india live score", {}),
    ("Gold price 72500 rupees yesterday", "price",
     "gold price today", {}),
])
def test_compose_stale_labelled(text, cat, query, kw):
    ans, _ = compose_live_answer(
        [_res(text)], category=cat, query=query, now=NOW, **kw)
    low = ans.lower()
    assert "stale" in low or "purana" in low, ans


def test_compose_real_conflict_still_surfaced():
    ans, _ = compose_live_answer(
        [_res("Thane weather today 29 degrees", "A"),
         _res("Thane weather today 35 degrees", "B")],
        category="weather", query="thane weather today",
        now=NOW)
    assert "alag" in ans.lower(), ans
    assert "29" in ans and "35" in ans, ans


def test_compose_source_and_age_always_labelled():
    ans, status = compose_live_answer(
        [_res("Thane weather today 29 degrees",
              source="Example News", age=120)],
        category="weather", query="thane weather today",
        now=NOW)
    assert status == "done"
    assert "source: Example News" in ans, ans
    assert "minute pehle" in ans, ans


# -- F. query minimisation -------------------------------------------

@pytest.mark.parametrize("query,cat,leak", [
    ("weather near home", "weather", "home"),
    ("traffic near office", "traffic", "office"),
    ("weather batao main Rosewood Heights mein rehta hu",
     "weather", "rosewood"),
    ("gold price batao meri umar 17 saal hai", "price", "umar"),
    ("score batao mera naam Shreesh hai", "score", "shreesh"),
    ("weather at home Thane", "weather", "home"),
])
def test_minimise_strips_personal_context(query, cat, leak):
    got = minimise_query(query, category=cat, place="Thane",
                         private_terms=("Shreesh",))
    assert got is None or leak not in got.lower(), got


def test_minimise_keeps_entity_and_place():
    got = minimise_query("thane west weather today",
                         category="weather", place="Thane West")
    assert got and "thane west" in got.lower(), got


# -- G. executor read-back / compound --------------------------------

def test_lane_toggle_off_never_opens():
    surface = FakeSurface("Thane weather today 29 degrees\n")
    with pytest.raises(LiveLookupUnavailable) as err:
        lane(surface, enabled=False)(
            "thane weather today", category="weather",
            place="Thane")
    assert surface.opened == []
    assert "guess" in err.value.user_message.lower()


def test_lane_wrong_tab_host_rejected():
    surface = FakeSurface(
        "Thane weather today 29 degrees\n",
        url="https://mail.example.com/inbox",
        sticky_url=True)
    with pytest.raises(LiveLookupUnavailable):
        lane(surface)("thane weather today",
                      category="weather", place="Thane")


def test_lane_cache_expires_and_refetches():
    clock = {"now": NOW}
    surface = FakeSurface("Thane weather today 29 degrees\n")
    lookup = lane(surface, clock=lambda: clock["now"])
    lookup("thane weather today", category="weather",
           place="Thane")
    lookup("thane weather today", category="weather",
           place="Thane")
    assert len(surface.opened) == 1
    clock["now"] = NOW + 7200
    surface.text = "Thane weather today 31 degrees\n"
    got = lookup("thane weather today", category="weather",
                 place="Thane")
    assert len(surface.opened) == 2
    assert "31" in got[0]["text"]


def test_lane_empty_page_honest():
    surface = FakeSurface("")
    with pytest.raises(LiveLookupUnavailable) as err:
        lane(surface)("thane weather today",
                      category="weather", place="Thane")
    assert "guess" in err.value.user_message.lower()


def test_compound_two_categories_both_answered(tmp_path):
    surface = FakeSurface(
        "Thane weather today 29 degrees\n"
        "India score 300/5 today\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "Thane mein mausam kaisa hai aur India ka score "
        "kya hai", session="c1")
    assert calls == [], out
    assert "29" in out["answer"] and "300/5" in out["answer"], out
    assert len(surface.opened) >= 2, surface.opened


def test_compound_two_places_both_answered(tmp_path):
    surface = FakeSurface(
        "Thane weather today 29 degrees\n"
        "Pune weather today 27 degrees\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "Thane mein mausam kaisa hai aur Pune mein mausam "
        "kaisa hai", session="c2")
    assert calls == [], out
    assert "29" in out["answer"] and "27" in out["answer"], out


def test_engine_answer_labels_source(tmp_path):
    surface = FakeSurface("Thane weather today 29 degrees\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "aaj Thane mein mausam kaisa hai", session="s1")
    assert calls == []
    assert "29" in out["answer"], out
    assert "source:" in out["answer"].lower(), out
