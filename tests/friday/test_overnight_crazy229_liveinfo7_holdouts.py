"""crazy229 live-info round7 holdouts (unseen, fakes only).

Beyond crazy191/209: hail/thunder/fog/storm weather, breaking
news, fund NAV / rupee move, run-rate/innings/century score,
Devanagari departure/arrival transit, flyover/signal traffic,
film/suppose/negated inert frames, genitive/locative places,
hyacha/udhar pronouns, partner-content/rumour evidence veto,
litre/feet/paise/dozen/metre/week unit agreement, last-evening
stale labels, school/office/gali minimisation, negated and
date-separated compounds, weekday-from-clock.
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
    ("aaj ola padel ka", "weather"),
    ("garaj padegi kya aaj", "weather"),
    ("bijli kadkegi kya aaj", "weather"),
    ("aaj aandhi aayegi kya", "weather"),
    ("aaj kohra hai kya", "weather"),
    ("os pad rahi hai kya aaj", "weather"),
    ("dhuke aahe ka aaj", "weather"),
    ("गारपीट होईल का आज", "weather"),
    ("वीज चमकेल का आज", "weather"),
    ("वादळ येईल का आज", "weather"),
    ("taajya ghadamodi kay aahet", "news"),
    ("breaking kay aahe aata", "news"),
    ("mutual fund cha nav aaj kiti aahe", "price"),
    ("rupee aaj kitna gira", "price"),
    ("run rate kya hai abhi", "score"),
    ("required run rate kitna hai", "score"),
    ("innings khatam hui kya", "score"),
    ("century kisne maari aaj", "score"),
    ("match draw hua kya", "score"),
    ("गाडी सुटली का", "transit"),
    ("विमान उतरलं का", "transit"),
    ("flyover band hai kya aaj", "traffic"),
    ("signal var gardi aahe ka", "traffic"),
    ("wahatuk kondi aahe ka aata", "traffic"),
])
def test_new_live_shapes(text, cat):
    got = classify_live_info(text)
    assert got and got["category"] == cat, (text, got)
    assert parse(text).slots.get("needs_live_check") is True


@pytest.mark.parametrize("text,needle", [
    ("आज वार कोणता आहे", "15 January 2027"),
    ("aaj kaunsa din hai", "15 January 2027"),
    ("आज कौनसा दिन है", "15 January 2027"),
    ("aaj konta vaar aahe", "15 January 2027"),
])
def test_weekday_from_clock_not_memory(tmp_path, text, needle):
    panel, calls = _panel(tmp_path, FakeSurface(""))
    out = panel.conversation.handle(text, session="wd1")
    assert calls == [], out
    assert needle in out["answer"], out
    assert "Yaad rakh" not in out["answer"], out


# -- B. inert frames + live neighbours -------------------------------

@pytest.mark.parametrize("text", [
    "film mein baarish thi kal",
    "suppose train late hai to kya karu",
    "batmi nako aaj mala",
    "score mat pucho mujhse",
    "sapne mein mausam dekha tha",
    "maan lo baarish hui to kya hoga",
])
def test_inert_frames(text):
    assert classify_live_info(text) is None, text
    assert not parse(text).slots.get("needs_live_check"), text


@pytest.mark.parametrize("text,cat", [
    ("batmi nako, score sanga", "score"),
    ("film nahi, aaj baarish hogi kya batao", "weather"),
    ("score batao news mat batao", "score"),
    ("news mat batao score batao", "score"),
])
def test_live_neighbours_of_inert(text, cat):
    got = classify_live_info(text)
    assert got and got["category"] == cat, (text, got)


def test_negated_compound_answers_only_positive(tmp_path):
    surface = FakeSurface(
        "India score 300/5 today\n"
        "Latest news headline xyz today\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "score batao news mat batao", session="nc1")
    assert calls == [], out
    assert "300/5" in out["answer"], out
    assert "headline xyz" not in out["answer"], out


def test_inert_engine_never_searches(tmp_path):
    surface = FakeSurface("Film weather yesterday 29 degrees\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "film mein baarish thi kal", session="ie1")
    assert surface.opened == [], surface.opened
    assert "29" not in out["answer"], out


# -- C. place / pronoun identity -------------------------------------

@pytest.mark.parametrize("text,place", [
    ("नाशिकचं हवामान कसं आहे", "नाशिक"),
    ("कोल्हापूरचं हवामान कसं आहे", "कोल्हापूर"),
    ("nagpurat hawaman kase aahe", "Nagpur"),
    ("thane (west) mein mausam kaisa hai", "Thane West"),
    ("Kalyan Dombivli mein paus padel ka", "Kalyan Dombivli"),
    ("Thane mausam batao", "Thane"),
    ("udhar ka mausam kaisa hai", None),
])
def test_place_identity(text, place):
    got = classify_live_info(text)
    assert got and got["place"] == place, (text, got)


@pytest.mark.parametrize("text,cat", [
    ("hyacha bhav kiti aahe", "price"),
    ("yacha score kiti aahe", "score"),
    ("udhar ka mausam kaisa hai", "weather"),
    ("तिकडचं हवामान कसं आहे", "weather"),
])
def test_pronoun_shapes_marked(text, cat):
    p = parse(text)
    assert p.slots.get("pronoun_followup") is True, p.slots
    assert p.slots.get("live_info") == cat, p.slots


def test_pronoun_hyacha_binds_previous_entity(tmp_path):
    surface = FakeSurface(
        "Reliance share price 2450 rupees today\n")
    panel, calls = _panel(tmp_path, surface)
    panel.conversation.handle(
        "reliance share price kya hai", session="pr1")
    out = panel.conversation.handle(
        "hyacha bhav kiti aahe", session="pr1")
    assert calls == [] and "2450" in out["answer"], out
    assert "reliance" in unquote_plus(
        surface.opened[-1]).lower(), surface.opened


def test_pronoun_udhar_binds_previous_place(tmp_path):
    surface = FakeSurface("Thane weather today 29 degrees\n")
    panel, calls = _panel(tmp_path, surface)
    panel.conversation.handle(
        "Thane mein mausam kaisa hai", session="pr2")
    out = panel.conversation.handle(
        "udhar ka mausam kaisa hai", session="pr2")
    assert calls == [] and "29" in out["answer"], out
    assert "thane" in unquote_plus(
        surface.opened[-1]).lower(), surface.opened


def test_pronoun_without_context_clarifies(tmp_path):
    surface = FakeSurface("Thane weather today 29 degrees\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "udhar ka mausam kaisa hai", session="pr3")
    assert surface.opened == [] and calls == []
    assert out["status"] == "clarify", out


# -- D. extract veto / kept ------------------------------------------

def _extract(text, cat, query):
    return extract_results(text, url=SEARCH, category=cat,
                           query=query, fetched_at=NOW)


@pytest.mark.parametrize("text,cat,query", [
    ("Partner content: Thane weather today 29 degrees\n",
     "weather", "thane weather today"),
    ("Paid post Thane weather today 29 degrees\n",
     "weather", "thane weather today"),
    ("Advertorial gold price today 72500 rupees\n",
     "price", "gold price today"),
    ("Gold price likely to reach 80000 rupees today\n",
     "price", "gold price today"),
    ("India set to score 300 runs today\n",
     "score", "india live score today"),
    ("Unconfirmed report India score 300/5 today\n",
     "score", "india live score today"),
    ("Rumour gold price today 72500 rupees\n",
     "price", "gold price today"),
])
def test_extract_vetoed(text, cat, query):
    with pytest.raises(LiveLookupUnavailable):
        _extract(text, cat, query)


@pytest.mark.parametrize("text,cat,query,figure", [
    ("Thane weather today 29 degrees, partner schools "
     "closed\n", "weather", "thane weather today", "29"),
    ("Gold price today 72500 rupees, rain likely "
     "tomorrow\n", "price", "gold price today", "72500"),
    ("India score 300/5 today confirmed by board\n",
     "score", "india live score today", "300/5"),
])
def test_extract_kept(text, cat, query, figure):
    got = _extract(text, cat, query)
    assert figure in " ".join(r["text"] for r in got)


# -- E. compose units / stale / date-separated -----------------------

def _res(text, source="A"):
    return {"text": text, "source": source,
            "fetched_at": NOW - 60}


@pytest.mark.parametrize("a,b,cat,query", [
    ("Petrol 5 litres", "Petrol 1.32 gallons",
     "price", "petrol"),
    ("Height 6 feet", "Height 1.83 metres", "price", "height"),
    ("Price 500 paise", "Price 5 rupees", "price", "price"),
    ("Eggs 12 eggs", "Eggs 1 dozen", "price", "eggs"),
    ("Distance 5000 metres", "Distance 5 km",
     "traffic", "distance"),
    ("Length 100 cm", "Length 1 metre", "price", "length"),
    ("Wait 1 week", "Wait 7 days", "transit", "wait"),
])
def test_compose_unit_equivalent_not_conflict(a, b, cat, query):
    ans, _ = compose_live_answer(
        [_res(a), _res(b, "B")], category=cat,
        query=query, now=NOW)
    assert "alag" not in ans.lower(), ans
    assert "source: A" in ans and "source: B" in ans, ans


@pytest.mark.parametrize("text,cat,query", [
    ("Gold price 72500 rupees as of last evening",
     "price", "gold price today"),
    ("India score 300/5 an hour ago",
     "score", "india live score"),
    ("Gold price 72500 rupees kal shaam ka hai",
     "price", "gold price today"),
    ("Thane weather 29 degrees subah ka hai",
     "weather", "thane weather today"),
])
def test_compose_stale_labelled(text, cat, query):
    ans, _ = compose_live_answer(
        [_res(text)], category=cat, query=query, now=NOW)
    low = ans.lower()
    assert "stale" in low or "purana" in low, ans


def test_compose_date_separated_not_conflict():
    ans, _ = compose_live_answer(
        [_res("Thane weather today 29 degrees"),
         _res("Thane weather tomorrow 31 degrees", "B")],
        category="weather", query="thane weather today",
        now=NOW)
    assert "alag" not in ans.lower(), ans
    assert "29" in ans and "31" in ans, ans


def test_compose_real_conflict_still_surfaced():
    ans, _ = compose_live_answer(
        [_res("Thane weather today 29 degrees"),
         _res("Thane weather today 35 degrees", "B")],
        category="weather", query="thane weather today",
        now=NOW)
    assert "alag" in ans.lower(), ans


# -- F. minimisation --------------------------------------------------

@pytest.mark.parametrize("query,cat,leak", [
    ("weather near school", "weather", "school"),
    ("traffic near college", "traffic", "college"),
    ("bachche ke school ke paas traffic batao",
     "traffic", "school"),
    ("weather batao wife ke office ke paas",
     "weather", "office"),
    ("traffic batao mere ghar ke samne wali gali mein",
     "traffic", "gali"),
])
def test_minimise_strips_personal_context(query, cat, leak):
    got = minimise_query(query, category=cat, place="Thane",
                         private_terms=())
    assert got is None or leak not in got.lower(), got


def test_minimise_keeps_entity_and_place():
    got = minimise_query("thane west weather today",
                         category="weather", place="Thane West")
    assert got and "thane west" in got.lower(), got


# -- G. compound / invented figure ------------------------------------

def test_compound_today_tomorrow_both_answered(tmp_path):
    surface = FakeSurface(
        "Thane weather today 29 degrees\n"
        "Thane weather tomorrow 31 degrees\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "aaj aur kal ka mausam batao Thane mein", session="c1")
    assert calls == [], out
    assert "29" in out["answer"] and "31" in out["answer"], out
    assert "alag" not in out["answer"].lower(), out


def test_compound_three_categories_all_answered(tmp_path):
    surface = FakeSurface(
        "Thane weather today 29 degrees\n"
        "Gold price today 72500 rupees\n"
        "India score 300/5 today\n")
    panel, calls = _panel(tmp_path, surface)
    out = panel.conversation.handle(
        "Thane mein mausam kaisa hai aur gold price kya hai "
        "aur India ka score kya hai", session="c2")
    assert calls == [], out
    for figure in ("29", "72500", "300/5"):
        assert figure in out["answer"], out


@pytest.mark.parametrize("question,answer", [
    ("aaj mausam kaisa hai",
     "Mausam 31 degree hai, source: internet"),
    ("aaj mausam kaisa hai", "Lagbhag iktis degree hoga"),
    ("gold price kya hai",
     "Sona 72500 rupaye hai, kisi ne bataya tha"),
])
def test_invented_figure_guard(question, answer):
    assert invented_live_figure(question, answer) is True


def test_provenanced_figure_not_invented():
    assert invented_live_figure(
        "aaj mausam kaisa hai",
        "Thane weather 29 degrees (source: Example News, "
        "2 minute pehle).") is False
