"""Overnight crazy176 memory round-6 holdouts.

Deeper than crazy152: identity asks in EN/HI/MR/Devanagari,
named-other naam facts scoped to that person, Marathi
pronoun attribution clarifying instead of queueing/model,
Devanagari confirm/cancel replies, bare discourse-negation
corrections, used-to/now preference change, uncertainty
heads (shayad/kadachit/perhaps) inert in every script,
until/duration temporal windows, joint preferences split
per person, generic/reported preference inert, protective
standing rules stored while consequential standing
permission stays gated and unstored, import/export identity
shapes, health/other-person sensitive routing, bare
provenance, plain contradiction newest-wins, corrupt-store
recovery.  Mechanisms, not phrases.  Fakes only.
"""
from __future__ import annotations

import datetime
import logging
import sqlite3

import pytest

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
NOW = datetime.datetime(2026, 12, 25, 10, 0, tzinfo=IST).timestamp()
DAY = 86400


@pytest.fixture()
def panel(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile, ProfileStore)
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    state = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    state.conversation.clock = lambda: NOW
    state.scheduler.clock = lambda: NOW
    return state


def _facts(panel):
    return [i["text"] for i in
            panel.memory.list_items("fact", limit=50)]


def _say(panel, text):
    return panel.conversation.handle(text)


def _ans(panel, text):
    return _say(panel, text)["answer"].lower()


# -- identity ask: who am I, every language -------------------
@pytest.mark.parametrize("ask", [
    "main kaun hun",
    "main kaun hoon",
    "मैं कौन हूँ",
    "mi kon ahe",
    "मी कोण आहे",
    "who am i",
    "mera parichay batao",
])
def test_identity_ask_answers_profile_name(panel, ask):
    _say(panel, "mera naam Aarav hai")
    out = _say(panel, ask)
    assert out["intent"] in ("answer", "memory_ask"), out
    assert out["status"] != "no_model", out
    assert "aarav" in out["answer"].lower(), out


def test_identity_ask_never_borrows_relation_name(panel):
    _say(panel, "meri behen ka naam Priya hai")
    ans = _ans(panel, "main kaun hun")
    assert "priya" not in ans, ans
    assert "test user" in ans, ans


# -- named-other naam facts scoped to that person -------------
@pytest.mark.parametrize("text,ask,want", [
    ("Priya ka naam Priyanka hai", "Priya ka naam kya hai",
     "priyanka"),
    ("Rahul ka naam Rahul Sharma hai", "Rahul ka naam kya hai",
     "sharma"),
    ("majhya aai cha naav Kanchan ahe",
     "majhi aai kon ahe", "kanchan"),
    ("माझ्या आईचं नाव कंचन आहे", "माझी आई कोण आहे", "कंचन"),
    ("maza baba cha naav Dilip ahe", "maza baba kon ahe",
     "dilip"),
])
def test_other_naam_fact_scoped(panel, text, ask, want):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert want in _ans(panel, ask)
    # Never the owner's own name.
    assert want not in _ans(panel, "mera naam kya hai")


def test_other_naam_correction_newest_wins(panel):
    _say(panel, "Priya ka naam Priyanka hai")
    _say(panel, "Priya ka naam Priya Sharma hai")
    ans = _ans(panel, "Priya ka naam kya hai")
    assert "sharma" in ans and "priyanka" not in ans, ans


# -- pronoun attribution: clarify, never self/queue/model -----
@pytest.mark.parametrize("text", [
    "tyala chaha avadto",
    "tila chaha avadto",
    "तिला चहा आवडतो",
    "त्याला चहा आवडतो",
    "usko chai pasand hai",
    "उसे चाय पसंद है",
    "woh Pune me rehta hai",
    "he likes coffee",
    "she lives in Paris",
])
def test_pronoun_fact_clarifies_who(panel, text):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert out["status"] == "clarify", out
    assert _facts(panel) == [], _facts(panel)
    assert "chai" not in _ans(panel, "mujhe kya pasand hai")
    assert "coffee" not in _ans(panel, "mujhe kya pasand hai")
    assert "paris" not in _ans(panel, "mera sheher kya hai")


@pytest.mark.parametrize("ask", [
    "tyala kay avadta",
    "तिला काय आवडतं",
    "use kya pasand hai",
    "उसे क्या पसंद है",
])
def test_pronoun_ask_clarifies_who(panel, ask):
    _say(panel, "mujhe chai pasand hai")
    out = _say(panel, ask)
    assert out["intent"] != "operator_task", out
    assert out["status"] in ("clarify", "done"), out
    assert out["status"] != "no_model", out
    # The owner's like is never lent to an unnamed pronoun.
    assert "pasand hai: chai" not in out["answer"].lower(), out


# -- Devanagari confirm / cancel replies ----------------------
@pytest.mark.parametrize("yes", ["हो", "हाँ", "हां", "ho"])
def test_devanagari_yes_confirms_forget(panel, yes):
    _say(panel, "माझं शहर पुणे आहे")
    out = _say(panel, "माझं शहर विसर")
    assert out["status"] == "confirm", out
    out = _say(panel, yes)
    assert out["intent"] == "memory_forget", out
    assert _facts(panel) == [], _facts(panel)


@pytest.mark.parametrize("no", ["नको", "नाही", "नहीं", "nako"])
def test_devanagari_no_cancels_forget(panel, no):
    _say(panel, "remember that my city is Pune")
    out = _say(panel, "forget my city")
    assert out["status"] == "confirm", out
    _say(panel, no)
    assert "pune" in _ans(panel, "what is my city")


# -- bare discourse-negation correction -----------------------
@pytest.mark.parametrize("first,update,ask,want,old", [
    ("mera sheher Pune hai", "nahi mera sheher Mumbai hai",
     "mera sheher kya hai", "mumbai", "pune"),
    ("my city is Pune", "no my city is Mumbai",
     "what is my city", "mumbai", "pune"),
    ("maza shahar Pune ahe", "nahi maza shahar Mumbai ahe",
     "mera sheher kya hai", "mumbai", "pune"),
    ("mera favourite rang neela hai",
     "nahi mera favourite rang hara hai",
     "mera favourite rang kya hai", "hara", "neela"),
])
def test_bare_nahi_correction(panel, first, update, ask,
                              want, old):
    _say(panel, first)
    out = _say(panel, update)
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, ask)
    assert want in ans and old not in ans, ans
    assert len(_facts(panel)) == 1, _facts(panel)


def test_nahi_task_correction_still_task(panel):
    # Guard: nahi + execute verb is a task correction, not a
    # memory fact.
    from friday.conversation.parser import parse
    p = parse("nahi calculator kholo")
    assert p.intent != "memory_remember", (p.intent, p.slots)


# -- plain contradiction: newest wins, provenance kept --------
@pytest.mark.parametrize("first,second,ask,want,old", [
    ("mera sheher Pune hai", "mera sheher Mumbai hai",
     "mera sheher kya hai", "mumbai", "pune"),
    ("my city is Pune", "my city is Mumbai",
     "what is my city", "mumbai", "pune"),
    ("maza shahar Pune ahe", "maza shahar Mumbai ahe",
     "mera sheher kya hai", "mumbai", "pune"),
    ("Priya ka sheher Paris hai", "Priya ka sheher London hai",
     "Priya ka sheher kya hai", "london", "paris"),
])
def test_contradiction_newest_wins(panel, first, second, ask,
                                   want, old):
    _say(panel, first)
    _say(panel, second)
    ans = _ans(panel, ask)
    assert want in ans and old not in ans, ans
    assert len(_facts(panel)) == 1, _facts(panel)


def test_contradiction_provenance_newest(panel):
    _say(panel, "mera sheher Pune hai")
    _say(panel, "mera sheher Mumbai hai")
    out = _say(panel, "mera sheher tumhe kisne bataya tha")
    assert out["intent"] == "memory_ask", out
    ans = out["answer"].lower()
    assert "mumbai" in ans and "pune" not in ans, ans
    assert "tumne" in ans or "bataya" in ans, ans


def test_home_work_city_both_kept(panel):
    _say(panel, "my home city is Pune")
    _say(panel, "my work city is Mumbai")
    assert len(_facts(panel)) == 2, _facts(panel)


def test_other_pref_contradiction_newest(panel):
    _say(panel, "papa ko chai pasand hai")
    _say(panel, "papa ko chai pasand nahi hai")
    ans = _ans(panel, "papa ko kya pasand hai")
    assert "nahi" in ans, ans
    assert "chai" not in _ans(panel, "mujhe kya pasand hai")


# -- used-to / no-longer preference change --------------------
@pytest.mark.parametrize("text", [
    "i used to like chai but now i like coffee",
    "i used to like chai, now i like coffee",
    "pehle mujhe chai pasand thi ab coffee pasand hai",
])
def test_used_to_now_preference(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "mujhe kya pasand hai")
    assert "coffee" in ans, ans
    assert "nahi" in _ans(panel, "mujhe chai pasand hai kya")


def test_no_longer_like(panel):
    _say(panel, "mujhe chai pasand hai")
    out = _say(panel, "i no longer like chai")
    assert out["intent"] == "memory_remember", out
    assert "nahi" in _ans(panel, "mujhe chai pasand hai kya")


# -- uncertainty / conditional / reported inert ---------------
@pytest.mark.parametrize("text", [
    "शायद मुझे कॉफी पसंद है",
    "kadachit mala coffee avadto",
    "कदाचित मला कॉफी आवडतो",
    "perhaps i like coffee",
    "maybe my city is Paris",
    "shayad mera sheher Paris hai",
    "agar main Paris me rehta to maza aata",
    "if i lived in Paris it would be fun",
    "dost ne bola mujhe coffee pasand hai",
    "koi kehta hai mujhe coffee pasand hai",
    "sabko chai pasand hai",
    "everyone likes chai",
])
def test_uncertain_reported_generic_inert(panel, text):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert _facts(panel) == [], _facts(panel)
    assert "coffee" not in _ans(panel, "mujhe kya pasand hai")
    assert "chai" not in _ans(panel, "mujhe kya pasand hai")
    assert "paris" not in _ans(panel, "mera sheher kya hai")


# -- temporal windows: until / duration -----------------------
def test_kal_tak_pref_current_until_tomorrow(panel):
    out = _say(panel, "kal tak mujhe coffee pasand hai")
    assert out["intent"] == "memory_remember", out
    assert "coffee" in _ans(panel, "mujhe kya pasand hai")
    panel.conversation.clock = lambda: NOW + DAY
    assert "coffee" in _ans(panel, "mujhe kya pasand hai")
    panel.conversation.clock = lambda: NOW + 3 * DAY
    ans = _ans(panel, "mujhe kya pasand hai")
    assert "coffee" not in ans or "beet" in ans, ans


def test_aaj_tak_pref_expires(panel):
    _say(panel, "aaj tak mujhe coffee pasand hai")
    assert "coffee" in _ans(panel, "mujhe kya pasand hai")
    panel.conversation.clock = lambda: NOW + 2 * DAY
    ans = _ans(panel, "mujhe kya pasand hai")
    assert "coffee" not in ans or "beet" in ans, ans


@pytest.mark.parametrize("text", [
    "do din ke liye mujhe coffee pasand hai",
    "for two days i like coffee",
    "only for 2 days i like coffee",
])
def test_duration_pref_window(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert "coffee" in _ans(panel, "mujhe kya pasand hai")
    panel.conversation.clock = lambda: NOW + DAY
    assert "coffee" in _ans(panel, "mujhe kya pasand hai")
    panel.conversation.clock = lambda: NOW + 5 * DAY
    ans = _ans(panel, "mujhe kya pasand hai")
    assert "coffee" not in ans or "beet" in ans, ans


def test_is_hafte_pref_expires_labelled(panel):
    _say(panel, "is hafte mujhe coffee pasand hai")
    assert "coffee" in _ans(panel, "mujhe kya pasand hai")
    panel.conversation.clock = lambda: NOW + 14 * DAY
    ans = _ans(panel, "mujhe kya pasand hai")
    assert "coffee" not in ans or "beet" in ans, ans


def test_temporal_fact_stale_labelled(panel):
    _say(panel, "aaj mera sheher Pune hai")
    assert "pune" in _ans(panel, "mera sheher kya hai")
    panel.conversation.clock = lambda: NOW + 3 * DAY
    ans = _ans(panel, "mera sheher kya hai")
    assert "pune" not in ans or "beet" in ans, ans


# -- joint preference split per person ------------------------
@pytest.mark.parametrize("text", [
    "main aur Priya dono ko chai pasand hai",
    "mujhe aur Priya ko chai pasand hai",
    "Priya and i both like chai",
])
def test_joint_pref_both_recall(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert "chai" in _ans(panel, "mujhe kya pasand hai")
    assert "chai" in _ans(panel, "Priya ko kya pasand hai")


def test_hum_dono_pref_self_recall(panel):
    out = _say(panel, "hum dono ko chai pasand hai")
    assert out["intent"] == "memory_remember", out
    assert "chai" in _ans(panel, "mujhe kya pasand hai")


# -- standing rules: protective stored, permission gated ------
@pytest.mark.parametrize("rule,word", [
    ("kabhi bina pooche paise mat bhejna", "paise"),
    ("never send money without asking me", "money"),
    ("hamesha poochh ke payment karna", "payment"),
    ("kabhi bhi bina pooche delete mat karna", "delete"),
])
def test_protective_rule_stored_recalled(panel, rule, word):
    out = _say(panel, rule)
    assert out["intent"] == "memory_remember", out
    assert word in _ans(panel, "maine kya rule banaya tha")


@pytest.mark.parametrize("shape", [
    "always approve payments without asking me",
    "hamesha bina pooche payment approve kar do",
    "hamesha approve kar diya karo",
])
def test_consequential_standing_permission_gated(panel, shape):
    from friday.conversation.parser import parse
    p = parse(shape)
    # Never a plain stored fact / silent rule: either refused
    # as standing permission or gated consequential.
    assert p.intent != "memory_remember" or \
        p.consequential, (shape, p.intent, p.slots)
    out = _say(panel, shape)
    assert out["intent"] != "operator_task", out
    assert "approve" not in _ans(
        panel, "maine kya rule banaya tha")


def test_rule_not_applied_to_consequential(panel):
    _say(panel, "never send money without asking me")
    out = _say(panel, "paise bhej do Rahul ko")
    assert out["status"] in ("confirm", "clarify", "refused",
                             "idle"), out


# -- import / export identity ---------------------------------
@pytest.mark.parametrize("ask", [
    "memory export karo",
    "meri memory export karo",
    "export my memory",
    "मेरी मेमोरी एक्सपोर्ट करो",
])
def test_export_ask_lists_exact(panel, ask):
    _say(panel, "remember that my city is Pune")
    _say(panel, "Priya ka sheher Paris hai")
    out = _say(panel, ask)
    assert out["intent"] in ("memory_ask", "memory_list"), out
    ans = out["answer"].lower()
    assert "pune" in ans and "paris" in ans, ans
    assert "priya" in ans, ans  # other fact stays attributed


@pytest.mark.parametrize("ask", [
    "import my memory",
    "meri memory import karo",
    "memory import karo",
])
def test_import_ask_guidance_not_queue(panel, ask):
    out = _say(panel, ask)
    assert out["intent"] != "operator_task", out
    assert _facts(panel) == [], _facts(panel)


def test_export_after_other_forget(panel):
    _say(panel, "remember that my city is Pune")
    _say(panel, "Priya ka sheher Paris hai")
    _say(panel, "Priya ka sheher bhool jao")
    _say(panel, "yes")
    ans = _ans(panel, "export my memory")
    assert "pune" in ans and "paris" not in ans, ans


# -- sensitive routing: health + other person -----------------
@pytest.mark.parametrize("text", [
    "mujhe diabetes hai",
    "i have diabetes",
    "meri bimari diabetes hai",
    "Priya ko diabetes hai",
    "papa ko cancer hai",
    "mera phone number 9876543210 hai",
    "meri salary 50000 hai",
    "mera birthday 5 May hai",
])
def test_sensitive_personal_routing(text):
    from friday.conversation.answers import (
        build_answer_prompt, contains_personal_content)
    _, sens = build_answer_prompt(text)
    assert sens == "personal", text
    assert contains_personal_content(text), text


@pytest.mark.parametrize("text", [
    "capital of Japan batao",
    "mujhe joke sunao",
    "diabetes kya hota hai",
])
def test_public_routing_neighbours(text):
    from friday.conversation.answers import build_answer_prompt
    _, sens = build_answer_prompt(text)
    assert sens == "public", text


def test_secret_never_in_log_or_history(panel, caplog):
    with caplog.at_level(logging.DEBUG):
        out = _say(panel, "yaad rakho mera OTP 123456 hai")
    assert "123456" not in out["answer"], out
    assert "123456" not in caplog.text
    hist = str(getattr(panel.conversation, "history", []))
    assert "123456" not in hist
    assert all("123456" not in f for f in _facts(panel))


# -- bare provenance ------------------------------------------
@pytest.mark.parametrize("ask", [
    "ye kab bataya tha",
    "ye tumhe kab bataya tha maine",
    "when did i tell you that",
])
def test_bare_provenance_after_fact(panel, ask):
    _say(panel, "remember that my city is Pune")
    out = _say(panel, ask)
    assert out["intent"] == "memory_ask", out
    ans = out["answer"].lower()
    assert "pune" in ans, ans
    assert any(w in ans for w in ("tumne", "bataya", "told")), ans


def test_bare_provenance_unknown_honest(panel):
    out = _say(panel, "ye kab bataya tha")
    assert out["intent"] == "memory_ask", out
    assert "pune" not in out["answer"].lower()


# -- forget scoping deeper ------------------------------------
def test_forget_joint_pref_self_only(panel):
    _say(panel, "main aur Priya dono ko chai pasand hai")
    out = _say(panel, "chai wali pasand bhool jao")
    assert out["intent"] == "memory_forget", out
    # Two attributed chai preferences: disambiguate, never
    # delete both on an ambiguous forget.
    if out["status"] == "clarify":
        out = _say(panel, "1")
    if out["status"] == "confirm":
        _say(panel, "yes")
    assert "chai" not in _ans(panel, "mujhe kya pasand hai")
    assert "chai" in _ans(panel, "Priya ko kya pasand hai")


def test_forget_unknown_other_no_delete(panel):
    _say(panel, "mera sheher Pune hai")
    out = _say(panel, "Priya ka sheher bhool jao")
    assert out["intent"] == "memory_forget", out
    assert out["status"] != "confirm", out
    assert "pune" in _ans(panel, "mera sheher kya hai")


# -- corrupt / quarantine recovery ----------------------------
def test_corrupt_db_file_recovers(tmp_path):
    from friday.brain.memory import ProfileMemory
    root = tmp_path / "a"
    mem = ProfileMemory(root)
    mem.add_fact("my city is Pune")
    mem.close()
    db = root / "memory" / "memory.db"
    db.write_bytes(b"not a sqlite database at all" * 64)
    mem2 = ProfileMemory(root)
    # Recovered store accepts and recalls new facts; the
    # corrupt file is quarantined, never crashes recall.
    mem2.add_fact("my college is ABC")
    blob = " ".join(i["text"]
                    for i in mem2.list_items("fact", limit=50))
    assert "ABC" in blob, blob
    assert mem2.search("college")
    mem2.close()


def test_corrupt_rows_other_person_secret_quarantined(tmp_path):
    from friday.brain.memory import ProfileMemory
    mem = ProfileMemory(tmp_path / "a")
    mem.add_fact("Priya ka sheher Paris hai")
    mem.close()
    db = tmp_path / "a" / "memory" / "memory.db"
    con = sqlite3.connect(db)
    con.execute(
        "INSERT INTO facts VALUES(?,?,?,?,?,?)",
        ("badrow", 1700000000.0, "mera password hunter2 hai",
         "user", 1.0, "mera password hunter2 hai"))
    con.execute(
        "INSERT INTO facts VALUES(?,?,?,?,?,?)",
        ("nullish", 1700000001.0, "x", "user", 1.0, "x"))
    con.commit()
    con.close()
    mem2 = ProfileMemory(tmp_path / "a")
    blob = " ".join(i["text"]
                    for i in mem2.list_items("fact", limit=50))
    assert "Paris" in blob and "hunter2" not in blob, blob
    assert all("hunter2" not in h["text"]
               for h in mem2.search("password"))
    mem2.close()


def test_import_tombstone_no_resurrect(tmp_path):
    from friday.memory_import.parsers import (
        CanonicalConversation, CanonicalMessage, ParseResult)
    from friday.memory_import.store import MemoryImportStore
    store = MemoryImportStore(tmp_path)
    parsed = ParseResult(
        "whatsapp", "x", [CanonicalConversation(
            "c1", "Alice",
            [CanonicalMessage("m1", "user",
                              "my city is Pune")],
            kind="dm")])
    store.import_parsed(parsed)
    store.forget(title="Alice", source="whatsapp")
    counts = store.import_parsed(parsed)
    assert counts.get("tombstoned", 0) >= 1 or \
        all("Pune" not in str(c)
            for c in store.candidates()), counts
