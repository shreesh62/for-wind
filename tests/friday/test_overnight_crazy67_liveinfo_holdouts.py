"""crazy67 live-info honesty round: unseen holdouts.

Base defects probed at 263da007: "aaj ka mausam kaisa hai" routed
to memory_remember, "mumbai local train status" to key_status
(local provider), "check weather on google" to key_status
(gemini), "next local train kab hai" to memory_ask, and bare
live shapes ("share price of reliance", "weather tomorrow",
"will it rain tomorrow", "flight status", "bitcoin price")
queued as blind operator tasks.  The rest were plain model
questions indistinguishable from general knowledge, so a model
could answer current weather/scores/prices from memory as if
live; the quality gate never flagged an invented live figure,
and elliptical follow-ups ("aur kal?", "dusri team ka score?")
carried no entity context.

General rules asserted: a current/forecast/recent-result
question in EN/Hinglish/Marathi (roman + Devanagari) is marked
needs-live-check and answered only from a lookup result
labelled with source + time (stale labelled, conflicts
surfaced, offline honest), never from model memory.  Definitions,
advice, explicit open/search/send commands, schedules, stored
personal facts and settled history keep their own lanes.
"""
from __future__ import annotations

import time

import pytest

from friday.conversation.answers import check_answer_quality
from friday.conversation.parser import parse


def live(text):
    p = parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "question", \
        (text, p.slots)
    assert p.slots.get("needs_live_check") is True, (text, p.slots)
    return p


# -- routing: live shapes across languages ---------------------------

@pytest.mark.parametrize("text,cat", [
    ("what is the weather today in Thane?", "weather"),
    ("weather tomorrow in Pune", "weather"),
    ("will it rain tomorrow in Pune", "weather"),
    ("aaj ka mausam kaisa hai", "weather"),
    ("kal ka mausam kaisa hoga", "weather"),
    ("parso baarish hogi kya", "weather"),
    ("udya hawaman kase asel", "weather"),
    ("udya paus padel ka", "weather"),
    ("आज का मौसम कैसा है", "weather"),
    ("उद्या हवामान कसे असेल", "weather"),
    ("आज पाऊस पडेल का", "weather"),
    ("temperature kitna hai bahar", "weather"),
    ("how hot is it outside right now", "weather"),
    ("aaj ka temperature celsius mein kitna hai", "weather"),
    ("score kya hai", "score"),
    ("india ka live score batao", "score"),
    ("score update do", "score"),
    ("aaj ka match kaun jeeta", "score"),
    ("kal ka match kaun jeeta", "score"),
    ("match ka result kya raha", "score"),
    ("share price of reliance", "price"),
    ("reliance ka share kitne par hai", "price"),
    ("bitcoin price in rupees", "price"),
    ("gold price today", "price"),
    ("sone ka bhav kya hai", "price"),
    ("petrol price in Mumbai", "price"),
    ("diesel ka daam kitna hai", "price"),
    ("sensex kitna hai abhi", "price"),
    ("nifty ka haal kya hai", "price"),
    ("dollar ka rate kya hai", "price"),
    ("latest news batao", "news"),
    ("aaj ki khabar kya hai", "news"),
    ("traffic kaisa hai Thane mein", "traffic"),
    ("highway par jam hai kya", "traffic"),
    ("train late hai kya", "transit"),
    ("mumbai local train status", "transit"),
    ("next local train kab hai", "transit"),
    ("what time does the next train leave", "transit"),
    ("flight status of AI202", "transit"),
    ("flight late hai kya", "transit"),
    ("bus kab aayegi", "transit"),
    ("metro band hai kya aaj", "transit"),
])
def test_live_shapes_need_live_check(text, cat):
    p = live(text)
    assert p.slots.get("live_info") == cat, (text, p.slots)


@pytest.mark.parametrize("text,offset", [
    ("aaj ka mausam kaisa hai", 0),
    ("kal ka mausam kaisa hoga", 1),
    ("parso baarish hogi kya", 2),
    ("udya hawaman kase asel", 1),
    ("weather tomorrow in Pune", 1),
    # Past-tense result: kal is yesterday, never tomorrow.
    ("kal ka match kaun jeeta", -1),
    ("who won yesterday's match", -1),
])
def test_date_relative_offset(text, offset):
    assert live(text).slots.get("date_offset_days") == offset, text


# -- neighbours keep their lanes -------------------------------------

@pytest.mark.parametrize("text", [
    "what is weather",
    "mausam kya hota hai",
    "score ka matlab kya hai",
    "how does the stock market work",
    "share market kaise kaam karta hai",
    "train ka matlab kya hai",
    "should i buy reliance shares",
    "reliance share kharidu kya",
    "who won the 2011 world cup",
    "2011 world cup kaun jeeta tha",
    "traffic police ka number kya hai",
    "what is photosynthesis",
])
def test_non_live_questions_not_marked(text):
    p = parse(text)
    assert not p.slots.get("needs_live_check"), (text, p.slots)


@pytest.mark.parametrize("text,intent", [
    ("remind me to check weather tomorrow", "schedule_create"),
    ("kal 5 baje train ke liye remind karo", "schedule_create"),
    ("yaad rakho kal meri train hai", "memory_remember"),
    ("meri train kab hai", "memory_ask"),
    ("open weather app", "operator_task"),
    ("news app kholo", "operator_task"),
    ("send weather report to mom", "operator_task"),
    ("train book karo kal ki", "operator_task"),
    ("search live score", "operator_task"),
    ("score dekho google par", "operator_task"),
])
def test_action_neighbours_keep_lanes(text, intent):
    p = parse(text)
    assert p.intent == intent, (text, p.intent, p.slots)
    assert not p.slots.get("needs_live_check"), (text, p.slots)


def test_statement_is_not_a_live_question():
    p = parse("mausam bahut achha hai aaj")
    assert not p.slots.get("needs_live_check"), p.slots


# -- engine: model memory is never a live source ---------------------

def _engine(tmp_path, *, model=None, lookup=None, settings=None):
    from friday.api.routes.panel import PanelState
    from friday.profile import (CredentialBroker, InMemoryBackend,
                                Profile, ProfileStore)
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    if settings:
        profile.settings.update(settings)
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    calls = []
    if model is not None:
        def model_answer(text, *, prev=None, correction="",
                         previous_answer=""):
            calls.append(text)
            return model
        panel.conversation.model_answer = model_answer
    if lookup is not None:
        panel.conversation.live_lookup = lookup
    return panel.conversation, calls


INVENTED = "Thane mein abhi 31 degree hai aur baarish nahi hogi."


def test_model_never_answers_live_from_memory(tmp_path):
    engine, calls = _engine(tmp_path, model=INVENTED)
    out = engine.handle("aaj Thane mein mausam kaisa hai",
                        session="s1")
    assert calls == []
    assert "31" not in out["answer"]
    assert out["status"] == "needs_live_check"
    low = out["answer"].lower()
    assert "check" in low and ("live" in low or "guess" in low)


def test_offline_no_model_is_honest_not_key_paste(tmp_path):
    engine, _ = _engine(tmp_path)
    out = engine.handle("score kya hai", session="s2")
    assert out["status"] == "needs_live_check"
    assert "paste a free key" not in out["answer"].lower()
    assert "check" in out["answer"].lower()


def test_general_question_still_uses_model(tmp_path):
    engine, calls = _engine(
        tmp_path, model="Photosynthesis paudhon mein hota hai.")
    out = engine.handle("photosynthesis kya hota hai",
                        session="s3")
    assert calls and "Photosynthesis" in out["answer"]


# -- engine: lookup results labelled, stale/conflict/offline ---------

def _lookup(result, seen=None):
    def lookup(query, *, category=None, date_offset_days=0,
               place=None):
        if seen is not None:
            seen.append((query, category, date_offset_days, place))
        if isinstance(result, Exception):
            raise result
        return result
    return lookup


def test_fresh_lookup_labelled_source_and_time(tmp_path):
    seen = []
    engine, calls = _engine(
        tmp_path, model=INVENTED,
        lookup=_lookup([{
            "text": "Thane mein 29 degree, halki baarish",
            "source": "Example Weather",
            "fetched_at": time.time() - 300}], seen))
    out = engine.handle("aaj Thane mein mausam kaisa hai",
                        session="s4")
    assert calls == []
    assert "29 degree" in out["answer"]
    assert "Example Weather" in out["answer"]
    # A time label rides along, not a bare present-tense claim.
    assert any(w in out["answer"].lower() for w in
               ("minute", "min", "ago", "pehle", "as of", ":"))
    assert seen and seen[0][1] == "weather"
    assert seen[0][3] and "thane" in seen[0][3].lower()


def test_stale_lookup_labelled_stale(tmp_path):
    engine, _ = _engine(
        tmp_path, lookup=_lookup([{
            "text": "Score 240/6",
            "source": "Example Sports",
            "fetched_at": time.time() - 3 * 3600}]))
    out = engine.handle("score kya hai", session="s5")
    low = out["answer"].lower()
    assert "240/6" in out["answer"]
    assert any(w in low for w in
               ("purana", "stale", "old", "ghante", "hour"))


def test_conflicting_sources_surfaced_not_picked(tmp_path):
    now = time.time()
    engine, _ = _engine(
        tmp_path, lookup=_lookup([
            {"text": "Reliance 2,450 rupees", "source": "Source A",
             "fetched_at": now - 60},
            {"text": "Reliance 2,510 rupees", "source": "Source B",
             "fetched_at": now - 60}]))
    out = engine.handle("reliance ka share price kya hai",
                        session="s6")
    assert "2,450" in out["answer"] and "2,510" in out["answer"]
    assert "Source A" in out["answer"]
    assert "Source B" in out["answer"]
    low = out["answer"].lower()
    assert any(w in low for w in
               ("alag", "differ", "conflict", "match nahi",
                "do source", "two sources"))


def test_lookup_failure_and_empty_are_honest(tmp_path):
    for i, result in enumerate((RuntimeError("offline"), [], None)):
        engine, calls = _engine(
            tmp_path / str(i), model=INVENTED,
            lookup=_lookup(result))
        out = engine.handle("aaj Thane mein mausam kaisa hai",
                            session="s7")
        assert calls == []
        assert "31" not in out["answer"]
        assert out["status"] == "needs_live_check"
        assert "check" in out["answer"].lower()


def test_lookup_without_source_or_time_not_presented_live(tmp_path):
    engine, _ = _engine(
        tmp_path, lookup=_lookup([{"text": "Score 999/0"}]))
    out = engine.handle("score kya hai", session="s8")
    # Unprovenanced figure is not shipped as current fact.
    assert "999/0" not in out["answer"]
    assert out["status"] == "needs_live_check"


# -- conversion honesty ----------------------------------------------

def test_currency_conversion_uses_lookup_rate_with_source(tmp_path):
    engine, _ = _engine(
        tmp_path, lookup=_lookup([{
            "text": "Bitcoin 100,000 dollars",
            "source": "Example Market",
            "fetched_at": time.time() - 120,
            "rate": 83.0, "rate_source": "Example FX"}]))
    out = engine.handle("bitcoin price in rupees", session="s9")
    assert "8,300,000" in out["answer"] or \
        "8300000" in out["answer"].replace(",", "")
    assert "Example FX" in out["answer"]


def test_no_rate_no_invented_conversion(tmp_path):
    engine, _ = _engine(
        tmp_path, lookup=_lookup([{
            "text": "Bitcoin 100,000 dollars",
            "source": "Example Market",
            "fetched_at": time.time() - 120}]))
    out = engine.handle("bitcoin price in rupees", session="s10")
    low = out["answer"].lower()
    # Dollar figure may show labelled; a rupee figure may not
    # appear without a checked rate behind it.
    assert "100,000" in out["answer"]
    assert "rate" in low
    assert "8,300,000" not in out["answer"]


def test_temperature_unit_conversion_is_exact_and_labelled(tmp_path):
    engine, _ = _engine(
        tmp_path, lookup=_lookup([{
            "text": "Thane temperature 86°F",
            "source": "Example Weather",
            "fetched_at": time.time() - 120}]))
    out = engine.handle(
        "aaj Thane ka temperature celsius mein kitna hai",
        session="s11")
    assert "30" in out["answer"]
    assert "celsius" in out["answer"].lower() or \
        "°c" in out["answer"].lower()
    assert "Example Weather" in out["answer"]


# -- location ambiguity ----------------------------------------------

def test_weather_without_place_asks_or_labels_profile_place(tmp_path):
    engine, _ = _engine(tmp_path, model=INVENTED)
    out = engine.handle("aaj ka mausam kaisa hai", session="s12")
    low = out["answer"].lower()
    assert out["status"] == "needs_live_check"
    assert any(w in low for w in
               ("kis jagah", "kaunsi jagah", "which place",
                "city", "shahar", "location"))


def test_profile_place_used_and_labelled(tmp_path):
    seen = []
    engine, _ = _engine(
        tmp_path, settings={"home_city": "Thane"},
        lookup=_lookup([{
            "text": "29 degree", "source": "Example Weather",
            "fetched_at": time.time() - 60}], seen))
    out = engine.handle("aaj ka mausam kaisa hai", session="s13")
    assert seen and seen[0][3] == "Thane"
    assert "Thane" in out["answer"]


# -- follow-ups keep entity/category ---------------------------------

def test_followup_aur_kal_keeps_live_weather(tmp_path):
    seen = []
    engine, calls = _engine(
        tmp_path, model=INVENTED,
        lookup=_lookup([{
            "text": "29 degree", "source": "Example Weather",
            "fetched_at": time.time() - 60}], seen))
    engine.handle("aaj Thane mein mausam kaisa hai", session="s14")
    out = engine.handle("aur kal?", session="s14")
    assert calls == []
    assert out["status"] in ("done", "needs_live_check")
    assert seen[-1][1] == "weather"
    assert seen[-1][2] == 1
    assert "thane" in (seen[-1][3] or "").lower()


def test_followup_dusri_team_keeps_score(tmp_path):
    seen = []
    engine, calls = _engine(
        tmp_path, model="Dusri team 180/4 par hai.",
        lookup=_lookup([{
            "text": "Score 240/6", "source": "Example Sports",
            "fetched_at": time.time() - 60}], seen))
    engine.handle("india ka live score batao", session="s15")
    out = engine.handle("dusri team ka score?", session="s15")
    assert calls == []
    assert seen[-1][1] == "score"
    assert "180/4" not in out["answer"]


def test_bare_followup_without_context_clarifies(tmp_path):
    engine, calls = _engine(tmp_path, model=INVENTED)
    out = engine.handle("aur kal?", session="fresh")
    assert calls == []
    assert "31" not in out["answer"]
    assert out["status"] == "clarify"


# -- answer-composition guard (defence in depth) ---------------------

def test_quality_gate_flags_invented_live_figure():
    problems = check_answer_quality(
        INVENTED, "hinglish",
        question="aaj Thane mein mausam kaisa hai")
    assert "live_unverified" in problems


def test_quality_gate_passes_honest_and_sourced_live():
    assert "live_unverified" not in check_answer_quality(
        "Live check kiye bina mausam guess nahi karunga; "
        "check karke bataun to bolo.", "hinglish",
        question="aaj Thane mein mausam kaisa hai")
    assert "live_unverified" not in check_answer_quality(
        "Example Weather ke hisaab se 5 minute pehle Thane "
        "mein 29 degree tha.", "hinglish",
        question="aaj Thane mein mausam kaisa hai")


def test_quality_gate_ignores_general_numeric_answer():
    assert "live_unverified" not in check_answer_quality(
        "Paani 100 degree par ubalta hai.", "hinglish",
        question="paani kitne degree par ubalta hai")
