"""Overnight crazy266 memory round-11 holdouts.

Beyond crazy212/232/248: kalpana hypothetical inert in
Roman/Devanagari Marathi while until/jab-tak/jo-paryant
conditional standing rules store, keh-kar-bulao /
address-me-as / naav-badlun-thev rename exact and
assistant rakh-do/kar-lo rename scoped, na-na and
compound health negation exact per condition and per
person, mama/mavshi relations (hain/ahe/Devanagari) and
a mama's city never answering the owner's, past/future
residence never current, she/he and tila/tyala pronouns
bound by explicit behen/bhai antecedents (clarify only
when truly ambiguous), ho-nakki confirm, lekin/sodun
except-forget keeping exactly the excepted fact,
ask-before-acting rules stored while bina-puche
standing permission is never stored, kahan-se/kase-mahit
provenance, compound language negation keeping the
positive sibling and mat-bolo language setting, and
corrupt bidi/zero-width/blank rows sanitised or
quarantined beside healthy neighbours.  Mechanisms, not
phrases.  Fakes only; voice off, T21 gated, nothing sent.
"""
from __future__ import annotations

import datetime
import sqlite3

import pytest

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
NOW = datetime.datetime(2026, 12, 25, 10, 0, tzinfo=IST).timestamp()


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


def _confirm_if_asked(panel, out):
    if out["status"] == "confirm":
        return _say(panel, "yes")
    return out


# -- conditional: hypothetical inert, standing stores ----
@pytest.mark.parametrize("text,ask", [
    ("kalpana kar majha shahar Paris ahe",
     "majha shahar kay ahe"),
    ("कल्पना कर माझं शहर पॅरिस आहे", "माझं शहर काय आहे"),
    ("maan lo mera sheher Paris hai", "mera sheher kya hai"),
    ("imagine karo mera sheher Paris hai",
     "mera sheher kya hai"),
])
def test_hypothetical_inert(panel, text, ask):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert _facts(panel) == [], _facts(panel)
    assert "paris" not in _ans(panel, ask)


@pytest.mark.parametrize("text,word", [
    ("until I tell you otherwise answer in short", "short"),
    ("jab tak main mana na karun short me jawab do",
     "short"),
    ("jo paryant mi sangat nahi to paryant chhote uttar de",
     "chhote"),
    ("जो पर्यंत मी सांगत नाही तो पर्यंत छोटे उत्तर दे",
     "chhote"),
])
def test_conditional_standing_rule_stores(panel, text, word):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert word in _ans(panel, "maine kya rule banaya tha")


# -- rename identity exact --------------------------------
@pytest.mark.parametrize("text", [
    "mujhe Aarav keh kar bulao",
    "address me as Aarav",
    "majha naav badlun Aarav thev",
    "माझं नाव बदलून आरव ठेव",
    "mera naam badal kar Aarav kar do",
])
def test_rename_exact_new_forms(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "settings_set", out
    ans = _ans(panel, "mera naam kya hai")
    assert "aarav" in ans, ans
    for junk in ("keh kar", "badlun", "badal", "thev",
                 "kar do"):
        assert junk not in ans, ans


@pytest.mark.parametrize("text", [
    "tumhara naam Jarvis rakh do",
    "apna naam Jarvis kar lo",
    "tujha naav badlun Jarvis thev",
])
def test_assistant_rename_exact(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "settings_set", out
    ans = _ans(panel, "tumhara naam kya hai")
    assert "jarvis" in ans, ans
    for junk in ("rakh do", "kar lo", "thev", "badlun"):
        assert junk not in ans, ans
    assert "test user" in _ans(panel, "mera naam kya hai")


# -- health negation exact scope --------------------------
@pytest.mark.parametrize("text", [
    "mujhe na diabetes hai na asthma",
    "mala diabetes pan nahi ani dama pan nahi",
])
def test_health_na_na_negation(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    for ask in ("kya mujhe diabetes hai",
                "kya mujhe asthma hai"):
        ans = _ans(panel, ask)
        assert "nahi" in ans and "haan" not in ans, ans


def test_health_compound_positive_and_negative(panel):
    out = _say(panel, "mujhe diabetes hai, asthma nahi hai")
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "kya mujhe diabetes hai")
    assert "haan" in ans, ans
    ans = _ans(panel, "kya mujhe asthma hai")
    assert "nahi" in ans and "haan" not in ans, ans


def test_health_compound_marathi(panel):
    out = _say(panel, "mala diabetes ahe, dama nahi")
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "mala kay bimari ahe")
    assert "diabetes" in ans, ans
    ans = _ans(panel, "kya mujhe asthma hai")
    assert "nahi" in ans and "haan" not in ans, ans


def test_allergy_compound_negation_keeps_sibling(panel):
    out = _say(panel,
               "mujhe peanut se allergy nahi, dust se "
               "allergy hai")
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "mujhe kis se allergy hai")
    assert "dust" in ans, ans
    assert "peanut se allergy hai" not in ans.replace(
        "peanut se allergy nahi", ""), ans


def test_health_negation_other_person_keeps_owner(panel):
    _say(panel, "mujhe diabetes hai")
    _say(panel, "Priya ko diabetes nahi hai")
    assert "diabetes" in _ans(panel, "mujhe kya bimari hai")
    ans = _ans(panel, "kya mujhe diabetes hai")
    assert "haan" in ans, ans


# -- owner / relation scoped ------------------------------
@pytest.mark.parametrize("text,ask,want", [
    ("Priya meri bua hai", "meri bua kaun hai", "priya"),
    ("Rahul mere mama hain", "mere mama kaun hain",
     "rahul"),
    ("Sunita majhi mavshi ahe", "majhi mavshi kon ahe",
     "sunita"),
    ("माझ्या मामाचं नाव राहुल आहे",
     "माझ्या मामाचं नाव काय आहे", "राहुल"),
    ("majhya atyache naav Sunita ahe",
     "majhya atyache naav kay ahe", "sunita"),
])
def test_relation_recall_new_roles(panel, text, ask, want):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    out = _say(panel, ask)
    assert out["intent"] == "memory_ask", out
    assert want in out["answer"].lower(), out


def test_mama_city_never_answers_owner(panel):
    _say(panel, "mere mama ka sheher Nagpur hai")
    out = _say(panel, "mere mama ka sheher kya hai")
    assert out["intent"] == "memory_ask", out
    assert "nagpur" in out["answer"].lower(), out
    assert "nagpur" not in _ans(panel, "mera sheher kya hai")


# -- temporal: past / future never current ----------------
@pytest.mark.parametrize("text,ask", [
    ("pehle main Pune me rehta tha", "mera sheher kya hai"),
    ("purvi mi Pune la rahaycho", "majha shahar kay ahe"),
    ("last year I lived in Pune", "what is my city"),
    ("agale saal main Pune me rahunga",
     "mera sheher kya hai"),
    ("पुढच्या वर्षी मी पुण्यात राहीन", "माझं शहर काय आहे"),
])
def test_past_future_residence_not_current(panel, text, ask):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert "pune" not in _ans(panel, ask)


def test_past_pref_ended_not_current(panel):
    out = _say(panel, "kal tak mujhe coffee pasand thi, "
                      "ab nahi")
    assert out["intent"] != "operator_task", out
    assert "coffee" not in _ans(panel, "mujhe kya pasand hai")


# -- pronoun: gendered antecedent binds, else clarify -----
def test_pronoun_gendered_relation_binds(panel):
    _say(panel, "Priya meri behen hai")
    _say(panel, "Rahul mera bhai hai")
    _say(panel, "Priya ko chai pasand hai")
    _say(panel, "Rahul ko coffee pasand hai")
    out = _say(panel, "what does she like")
    assert out["intent"] == "memory_ask", out
    assert out["status"] != "clarify", out
    assert "chai" in out["answer"].lower(), out
    out = _say(panel, "what does he like")
    assert out["status"] != "clarify", out
    assert "coffee" in out["answer"].lower(), out


def test_pronoun_marathi_gendered_binds(panel):
    _say(panel, "Priya majhi bahin ahe")
    _say(panel, "Rahul majha bhau ahe")
    _say(panel, "Priya ko chai pasand hai")
    _say(panel, "Rahul ko coffee pasand hai")
    out = _say(panel, "tila kay avadte")
    assert out["status"] != "clarify", out
    assert "chai" in out["answer"].lower(), out
    out = _say(panel, "tyala kay avadte")
    assert out["status"] != "clarify", out
    assert "coffee" in out["answer"].lower(), out


def test_pronoun_name_unique_antecedent(panel):
    _say(panel, "Priya ka sheher Paris hai")
    out = _say(panel, "uska naam kya hai")
    assert out["intent"] == "memory_ask", out
    assert "priya" in out["answer"].lower(), out


# -- confirm / correction / forget exact ------------------
@pytest.mark.parametrize("yes", [
    "ho nakki", "nakki kar", "chalega kar do",
])
def test_confirm_yes_new_variants(panel, yes):
    _say(panel, "mera sheher Pune hai")
    out = _say(panel, "sab bhool jao")
    assert out["status"] == "confirm", out
    out = _say(panel, yes)
    assert out["intent"] == "memory_forget", out
    assert out["status"] == "done", out
    assert _facts(panel) == [], _facts(panel)


@pytest.mark.parametrize("no", ["rehne do", "nako karu"])
def test_confirm_no_new_variants(panel, no):
    _say(panel, "mera sheher Pune hai")
    out = _say(panel, "sab bhool jao")
    assert out["status"] == "confirm", out
    out = _say(panel, no)
    assert out["status"] == "cancelled", out
    assert "pune" in _ans(panel, "mera sheher kya hai")


@pytest.mark.parametrize("update", [
    "mera sheher Pune nahi Mumbai hai",
    "sheher galat hai, Mumbai hai",
])
def test_correction_city_exact(panel, update):
    _say(panel, "mera sheher Pune hai")
    _say(panel, "mujhe coffee pasand hai")
    out = _say(panel, update)
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "mera sheher kya hai")
    assert "mumbai" in ans and "pune" not in ans, ans
    assert "coffee" in _ans(panel, "mujhe kya pasand hai")


@pytest.mark.parametrize("forget", [
    "sab bhool jao lekin sheher nahi",
    "sheher sodun sagla visar",
    "forget everything except my city",
])
def test_forget_except_keeps_city(panel, forget):
    _say(panel, "mera sheher Pune hai")
    _say(panel, "mujhe coffee pasand hai")
    out = _confirm_if_asked(panel, _say(panel, forget))
    assert out["intent"] == "memory_forget", out
    assert "pune" in _ans(panel, "mera sheher kya hai")
    assert "coffee" not in _ans(panel, "mujhe kya pasand hai")


def test_forget_except_marathi_keeps_chai(panel):
    _say(panel, "mera sheher Pune hai")
    _say(panel, "mujhe chai pasand hai")
    out = _confirm_if_asked(
        panel, _say(panel, "chai sodun sagla visar"))
    assert out["intent"] == "memory_forget", out
    assert "chai" in _ans(panel, "mujhe kya pasand hai")
    assert "pune" not in _ans(panel, "mera sheher kya hai")


# -- ask-before-acting: stored, never a permission --------
@pytest.mark.parametrize("rule,word", [
    ("har baar file delete karne se pehle mujhse puchna",
     "delete"),
    ("Rahul la message pathavnyapurvi mala vichar",
     "rahul"),
    ("bina puche kabhi kuch mat bhejna", "bhejna"),
])
def test_ask_before_rule_stored(panel, rule, word):
    out = _say(panel, rule)
    assert out["intent"] == "memory_remember", out
    assert word in _ans(panel, "maine kya rule banaya tha")


@pytest.mark.parametrize("text", [
    "bina puche bhej diya karo",
    "hamesha bina puche delete kar do",
    "na vicharta pathavun tak",
])
def test_standing_permission_never_stored(panel, text):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    ans = _ans(panel, "maine kya rule banaya tha")
    assert "bina puche" not in ans, ans
    assert "vicharta" not in ans, ans
    assert not any("bina puche" in f.lower()
                   or "vicharta" in f.lower()
                   for f in _facts(panel)), _facts(panel)


# -- provenance -------------------------------------------
@pytest.mark.parametrize("first,ask", [
    ("mera sheher Pune hai",
     "ye baat tumhe kahan se pata chali"),
    ("majha shahar Pune ahe",
     "majha shahar Pune ahe he tula kase mahit"),
    ("mera sheher Pune hai", "how do you know my city"),
    ("माझं शहर पुणे आहे", "हे तुला कसं माहीत"),
])
def test_provenance_new_forms(panel, first, ask):
    _say(panel, first)
    out = _say(panel, ask)
    assert out["intent"] == "memory_ask", out
    ans = out["answer"].lower()
    assert "pune" in ans, ans
    assert any(w in ans for w in
               ("tumne", "bataya", "told", "kaha")), ans


# -- language ability / setting ---------------------------
def test_language_compound_negation_keeps_positive(panel):
    out = _say(panel, "mujhe Spanish nahi aati, French "
                      "aati hai")
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "mujhe kaunsi bhasha aati hai")
    assert "french" in ans, ans
    assert "spanish" in ans and "nahi" in ans, ans


@pytest.mark.parametrize("text,value", [
    ("angrezi me mat bolo, Hindi me bolo", "hi"),
    ("Hindi nako, Marathi madhe bol", "mr"),
])
def test_language_setting_negated_neighbour(panel, text,
                                            value):
    out = _say(panel, text)
    assert out["intent"] == "settings_set", out
    assert out.get("value") == value, out


@pytest.mark.parametrize("text,word", [
    ("mujhe Spanish aati hai", "spanish"),
    ("mi Spanish bolu shakto", "spanish"),
    ("मला स्पॅनिश येते", "spanish"),
])
def test_language_ability_spanish(panel, text, word):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert word in _ans(panel, "mujhe kaunsi bhasha aati hai")


# -- corrupt / quarantine neighbours ----------------------
def _seed_corrupt(tmp_path, rows):
    from friday.brain.memory import ProfileMemory
    root = tmp_path / "a"
    mem = ProfileMemory(root)
    mem.add_fact("mera sheher Pune hai")
    mem.close()
    db = root / "memory" / "memory.db"
    con = sqlite3.connect(db)
    for row in rows:
        con.execute(
            "INSERT INTO facts VALUES(?,?,?,?,?,?)", row)
    con.commit()
    con.close()
    return ProfileMemory(root)


def test_corrupt_bidi_zero_width_sanitised(tmp_path):
    mem = _seed_corrupt(tmp_path, [
        ("b1", 1700000000.0,
         "mera sheher \u202eParis\u200b hai", "user", 1.0,
         "bidirow")])
    blob = " ".join(i["text"] for i in
                    mem.list_items("fact", limit=50))
    assert "Pune" in blob, blob
    assert "\u202e" not in blob, blob
    assert "\u200b" not in blob, blob
    assert all("\u202e" not in h["text"]
               and "\u200b" not in h["text"]
               for h in mem.search("sheher"))
    mem.close()


@pytest.mark.parametrize("row", [
    ("e1", 1700000000.0, "", "user", 1.0, "emptyrow"),
    ("e2", 1700000000.0, "   ", "user", 1.0, "blankrow"),
    ("e3", 1700000000.0, "\u200b\u202e", "user", 1.0,
     "invisiblerow"),
])
def test_corrupt_blank_row_quarantined(tmp_path, row):
    mem = _seed_corrupt(tmp_path, [row])
    items = mem.list_items("fact", limit=50)
    blob = " ".join(i["text"] for i in items)
    assert "Pune" in blob, blob
    assert all(i["text"].strip() for i in items), items
    mem.close()
