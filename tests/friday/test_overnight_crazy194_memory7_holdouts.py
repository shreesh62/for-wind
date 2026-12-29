"""Overnight crazy194 memory round-7 holdouts.

Deeper than crazy176: chronic-health/allergy facts stored
and recalled per person (transient symptoms and health
definitions keep their lanes), relation-identity facts,
rename shapes that must not swallow the command words,
negated standing language rules, conditional/hypothetical
remember heads inert, pronoun-denying and other-person
corrections, compound two-owner clauses, other-person
provenance, reported speech about the owner, week/month
duration and until/start temporal windows in EN/HI/MR/
Devanagari, import/export spelling variants, forget-
everything scoping, government-ID/UPI-PIN secret refusal,
corrupt-store variants.  Mechanisms, not phrases.
Fakes only; voice off, nothing sent or queued for real.
"""
from __future__ import annotations

import datetime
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


# -- chronic health / allergy: stored per person --------------
@pytest.mark.parametrize("text,ask,want,other_ask", [
    ("mujhe diabetes hai", "mujhe kya bimari hai", "diabetes",
     "Priya ko kya bimari hai"),
    ("i have asthma", "mujhe kya bimari hai", "asthma",
     "Priya ko kya bimari hai"),
    ("mala diabetes ahe", "mujhe kya bimari hai", "diabetes",
     "Priya ko kya bimari hai"),
    ("मला मधुमेह आहे", "mujhe kya bimari hai", "मधुमेह",
     "Priya ko kya bimari hai"),
    ("mujhe thyroid hai", "mujhe kya bimari hai", "thyroid",
     "papa ko kya bimari hai"),
    ("Priya ko asthma hai", "Priya ko kya bimari hai", "asthma",
     "mujhe kya bimari hai"),
    ("papa ko diabetes hai", "papa ko kya bimari hai",
     "diabetes", "mujhe kya bimari hai"),
    ("papa ko BP hai", "papa ko kya bimari hai", "bp",
     "mujhe kya bimari hai"),
])
def test_health_condition_scoped(panel, text, ask, want,
                                 other_ask):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert want in _ans(panel, ask)
    assert want not in _ans(panel, other_ask)


@pytest.mark.parametrize("text,ask,want,other_ask", [
    ("mujhe peanut se allergy hai",
     "mujhe kis cheez se allergy hai", "peanut",
     "Priya ko kis cheez se allergy hai"),
    ("i am allergic to peanuts", "what am i allergic to",
     "peanut", "Priya ko kis cheez se allergy hai"),
    ("mala shengdanyachi allergy ahe",
     "mujhe kis cheez se allergy hai", "shengdanyachi",
     "Priya ko kis cheez se allergy hai"),
    ("मला शेंगदाण्याची ऍलर्जी आहे",
     "mujhe kis cheez se allergy hai", "शेंगदाण्याची",
     "Priya ko kis cheez se allergy hai"),
    ("Priya ko peanut se allergy hai",
     "Priya ko kis cheez se allergy hai", "peanut",
     "mujhe kis cheez se allergy hai"),
])
def test_allergy_scoped(panel, text, ask, want, other_ask):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert want in _ans(panel, ask)
    assert want not in _ans(panel, other_ask)


@pytest.mark.parametrize("text", [
    "mujhe bukhar hai",
    "aaj mujhe bukhar hai",
    "mala taap ahe",
    "diabetes kya hota hai",
    "allergy ke symptoms kya hain",
])
def test_transient_or_definition_not_stored(panel, text):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert _facts(panel) == [], _facts(panel)


def test_health_correction_newest_only(panel):
    _say(panel, "mujhe diabetes hai")
    out = _say(panel, "nahi mujhe thyroid hai")
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "mujhe kya bimari hai")
    assert "thyroid" in ans and "diabetes" not in ans, ans


def test_health_forget_scoped(panel):
    _say(panel, "mujhe diabetes hai")
    _say(panel, "Priya ko asthma hai")
    out = _say(panel, "diabetes wali baat bhool jao")
    assert out["intent"] == "memory_forget", out
    if out["status"] == "confirm":
        _say(panel, "yes")
    assert "diabetes" not in _ans(panel, "mujhe kya bimari hai")
    assert "asthma" in _ans(panel, "Priya ko kya bimari hai")


# -- relation identity facts ----------------------------------
@pytest.mark.parametrize("text,ask,want", [
    ("Rahul mera dost hai", "mera dost kaun hai", "rahul"),
    ("Rahul mera dost hai", "Rahul kaun hai", "dost"),
    ("Priya meri behen hai", "meri behen kaun hai", "priya"),
    ("Sneha majhi maitrin ahe", "majhi maitrin kon ahe",
     "sneha"),
    ("priya majhi bahin ahe", "majhi bahin kon ahe", "priya"),
    ("Rahul is my friend", "who is my friend", "rahul"),
    ("राहुल माझा मित्र आहे", "माझा मित्र कोण आहे", "राहुल"),
])
def test_relation_fact_recall(panel, text, ask, want):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert want in _ans(panel, ask)
    # A relation's name is never the owner's identity.
    assert want not in _ans(panel, "main kaun hun")


def test_relation_correction_newest(panel):
    _say(panel, "Rahul mera dost hai")
    _say(panel, "Rahul mera bhai hai")
    ans = _ans(panel, "Rahul kaun hai")
    assert "bhai" in ans and "dost" not in ans, ans


# -- rename: command words are not the name -------------------
@pytest.mark.parametrize("text", [
    "mera naam badal ke Aarav kar do",
    "mera naam Aarav kar do",
    "change my name to Aarav",
    "majha naav badlun Aarav kar",
    "मेरा नाम बदलकर आरव कर दो",
    "mera naam badal do Aarav",
    "call me Aarav",
])
def test_rename_extracts_name_only(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "settings_set", out
    ans = _ans(panel, "mera naam kya hai")
    assert "aarav" in ans or "आरव" in ans, ans
    for junk in ("badal", "kar do", "badlun", "बदलकर"):
        assert junk not in ans, ans


@pytest.mark.parametrize("text", [
    "mera naam kal Aarav karna",
    "usne kaha mera naam Aarav kar do",
])
def test_deferred_reported_rename_inert(panel, text):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert "aarav" not in _ans(panel, "mera naam kya hai")


# -- negated standing language rule ---------------------------
@pytest.mark.parametrize("text,word", [
    ("kabhi english me jawab mat do", "english"),
    ("never answer in english", "english"),
    ("english me jawab mat dena", "english"),
    ("kabhi hindi me mat bolo", "hindi"),
    ("कभी अंग्रेजी में जवाब मत दो", "english"),
])
def test_negated_language_rule_not_inverted(panel, text, word):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    # Never sets the very language it forbids.
    assert not (out["intent"] == "settings_set"
                and out.get("value") in ("en", "hi")), out
    assert word in _ans(panel, "maine kya rule banaya tha")


def test_positive_language_rule_still_sets(panel):
    out = _say(panel, "hamesha hindi me jawab do")
    assert out["intent"] == "settings_set", out


# -- conditional / hypothetical remember inert ----------------
@pytest.mark.parametrize("text", [
    "agar kal baarish hui to yaad rakho mera sheher Paris hai",
    "if it rains remember my city is Paris",
    "jar paus padla tar lakshat thev maza shahar Paris ahe",
    "maan lo mera sheher Paris hai",
    "suppose my city is Paris",
    "samjho mera sheher Paris hai",
    "मान लो मेरा शहर पेरिस है",
    "jar mi Pune la gelo tar mala coffee avdel",
])
def test_conditional_hypothetical_inert(panel, text):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert out["status"] != "no_model", out
    assert _facts(panel) == [], _facts(panel)
    assert "paris" not in _ans(panel, "mera sheher kya hai")
    assert "coffee" not in _ans(panel, "mujhe kya pasand hai")


def test_live_remember_neighbour_still_stores(panel):
    out = _say(panel, "yaad rakho mera sheher Pune hai")
    assert out["intent"] == "memory_remember", out
    assert "pune" in _ans(panel, "mera sheher kya hai")


# -- pronoun-denying / other-person correction ----------------
@pytest.mark.parametrize("text,ask,want", [
    ("usko nahi Priya ko chai pasand hai",
     "Priya ko kya pasand hai", "chai"),
    ("tila nahi Priya la chaha avadto",
     "Priya ko kya pasand hai", "chaha"),
    ("not him, Rahul likes chai",
     "Rahul ko kya pasand hai", "chai"),
])
def test_pronoun_denied_named_pref(panel, text, ask, want):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert want in _ans(panel, ask)
    assert want not in _ans(panel, "mujhe kya pasand hai")


@pytest.mark.parametrize("first,update,ask,want,old", [
    ("Priya ka sheher Paris hai", "nahi Priya ka sheher London hai",
     "Priya ka sheher kya hai", "london", "paris"),
    ("papa ko coffee pasand hai", "nahi papa ko chai pasand hai",
     "papa ko kya pasand hai", "chai", "coffee"),
    ("Priya ko chai pasand hai",
     "nahi Priya ko chai pasand nahi hai",
     "Priya ko kya pasand hai", "nahi", None),
])
def test_other_bare_nahi_correction(panel, first, update, ask,
                                    want, old):
    _say(panel, first)
    out = _say(panel, update)
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, ask)
    assert want in ans, ans
    if old:
        assert old not in ans, ans
    assert len(_facts(panel)) == 1, _facts(panel)


@pytest.mark.parametrize("text,ask1,want1,ask2,want2", [
    ("mera sheher Pune hai aur Priya ka sheher Paris hai",
     "mera sheher kya hai", "pune",
     "Priya ka sheher kya hai", "paris"),
    ("mujhe chai pasand hai aur Priya ko coffee pasand hai",
     "mujhe kya pasand hai", "chai",
     "Priya ko kya pasand hai", "coffee"),
    ("Priya ko coffee pasand hai aur mujhe chai pasand hai",
     "Priya ko kya pasand hai", "coffee",
     "mujhe kya pasand hai", "chai"),
])
def test_compound_two_owner_clauses(panel, text, ask1, want1,
                                    ask2, want2):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert want1 in _ans(panel, ask1)
    assert want2 in _ans(panel, ask2)


# -- other-person provenance / reported about owner -----------
@pytest.mark.parametrize("ask", [
    "Priya ka sheher kisne bataya tha",
    "who told you Priya's city",
    "Priya ka sheher kab bataya tha",
])
def test_other_provenance(panel, ask):
    _say(panel, "Priya ka sheher Paris hai")
    out = _say(panel, ask)
    assert out["intent"] == "memory_ask", out
    ans = out["answer"].lower()
    assert "paris" in ans, ans
    assert any(w in ans for w in ("tumne", "bataya", "told")), ans


def test_other_provenance_unknown_honest(panel):
    out = _say(panel, "Priya ka sheher kisne bataya tha")
    assert out["intent"] == "memory_ask", out
    assert "paris" not in out["answer"].lower()


def test_provenance_after_other_correction(panel):
    _say(panel, "Priya ka sheher Paris hai")
    _say(panel, "nahi Priya ka sheher London hai")
    ans = _ans(panel, "Priya ka sheher kisne bataya tha")
    assert "london" in ans and "paris" not in ans, ans


@pytest.mark.parametrize("text", [
    "Priya ne bataya mera sheher Pune hai",
    "mummy ne kaha mera exam kal hai",
    "Rahul ne bola mujhe coffee pasand hai",
])
def test_reported_about_owner_not_fact(panel, text):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert out["status"] != "no_model", out
    assert _facts(panel) == [], _facts(panel)
    assert "pune" not in _ans(panel, "mera sheher kya hai")
    assert "coffee" not in _ans(panel, "mujhe kya pasand hai")


# -- temporal: week/month duration, until, start --------------
@pytest.mark.parametrize("text,current_days,gone_days", [
    ("ek hafte ke liye mujhe coffee pasand hai", 3, 10),
    ("do hafte ke liye mujhe coffee pasand hai", 10, 20),
    ("teen hafte ke liye mujhe coffee pasand hai", 14, 30),
    ("for one week i like coffee", 3, 10),
    ("for three weeks i like coffee", 14, 30),
    ("ek mahine ke liye mujhe coffee pasand hai", 14, 45),
])
def test_week_month_duration_pref(panel, text, current_days,
                                  gone_days):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert "coffee" in _ans(panel, "mujhe kya pasand hai")
    panel.conversation.clock = lambda: NOW + current_days * DAY
    assert "coffee" in _ans(panel, "mujhe kya pasand hai")
    panel.conversation.clock = lambda: NOW + gone_days * DAY
    ans = _ans(panel, "mujhe kya pasand hai")
    assert "coffee" not in ans or "beet" in ans, ans


@pytest.mark.parametrize("text,gone_days", [
    ("agle hafte tak mujhe coffee pasand hai", 21),
    ("parso tak mujhe coffee pasand hai", 5),
    ("उद्यापर्यंत मला कॉफी आवडते", 5),
    ("आजपर्यंत मला कॉफी आवडते", 3),
])
def test_until_pref_current_now(panel, text, gone_days):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert "coffee" in _ans(panel, "mujhe kya pasand hai")
    panel.conversation.clock = lambda: NOW + gone_days * DAY
    ans = _ans(panel, "mujhe kya pasand hai")
    assert "coffee" not in ans or "beet" in ans, ans


def test_start_scope_pref(panel):
    out = _say(panel, "kal se mujhe coffee pasand hai")
    assert out["intent"] == "memory_remember", out
    assert "coffee" not in _ans(panel, "mujhe kya pasand hai")
    panel.conversation.clock = lambda: NOW + DAY
    assert "coffee" in _ans(panel, "mujhe kya pasand hai")
    panel.conversation.clock = lambda: NOW + 30 * DAY
    assert "coffee" in _ans(panel, "mujhe kya pasand hai")


def test_aaj_se_pref_current(panel):
    out = _say(panel, "aaj se mujhe coffee pasand hai")
    assert out["intent"] == "memory_remember", out
    assert "coffee" in _ans(panel, "mujhe kya pasand hai")


# -- import / export variants ---------------------------------
@pytest.mark.parametrize("ask", [
    "मेमोरी इंपोर्ट करो",
    "मेमोरी इम्पोर्ट करो",
])
def test_import_devanagari_variants(panel, ask):
    out = _say(panel, ask)
    assert out["intent"] != "operator_task", out
    assert _facts(panel) == [], _facts(panel)


@pytest.mark.parametrize("ask", [
    "saari memory dikhao",
    "सगळी मेमरी दाखव",
    "meri yaadein export karo",
])
def test_export_variants_list_exact(panel, ask):
    _say(panel, "remember that my city is Pune")
    _say(panel, "Priya ka sheher Paris hai")
    out = _say(panel, ask)
    assert out["intent"] in ("memory_ask", "memory_list"), out
    ans = out["answer"].lower()
    assert "pune" in ans and "paris" in ans, ans


def test_export_newest_only_after_correction(panel):
    _say(panel, "mera sheher Pune hai")
    _say(panel, "nahi mera sheher Mumbai hai")
    ans = _ans(panel, "export my memory")
    assert "mumbai" in ans and "pune" not in ans, ans


def test_export_health_attributed(panel):
    _say(panel, "mujhe diabetes hai")
    _say(panel, "Priya ko asthma hai")
    ans = _ans(panel, "export my memory")
    assert "diabetes" in ans and "asthma" in ans, ans
    assert "priya" in ans, ans


# -- forget everything scoping --------------------------------
@pytest.mark.parametrize("text", [
    "sab bhool jao",
    "सगळं विसर",
    "forget everything",
    "saari memory bhool jao",
])
def test_forget_everything_confirm_then_no(panel, text):
    _say(panel, "mera sheher Pune hai")
    out = _say(panel, text)
    assert out["intent"] == "memory_forget", out
    assert out["status"] == "confirm", out
    _say(panel, "no")
    assert "pune" in _ans(panel, "mera sheher kya hai")


def test_forget_everything_yes_clears(panel):
    _say(panel, "mera sheher Pune hai")
    _say(panel, "Priya ka sheher Paris hai")
    out = _say(panel, "sab kuch bhool jao")
    assert out["status"] == "confirm", out
    _say(panel, "yes")
    assert _facts(panel) == [], _facts(panel)


# -- sensitive identifiers refused, never stored/exported -----
@pytest.mark.parametrize("text,secret", [
    ("mera PAN number ABCDE1234F hai", "abcde1234f"),
    ("yaad rakho mera PAN ABCDE1234F hai", "abcde1234f"),
    ("mera UPI pin 4321 hai", "4321"),
    ("yaad rakho mera UPI pin 4321 hai", "4321"),
])
def test_gov_id_upi_pin_refused(panel, text, secret):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert secret not in out["answer"].lower(), out
    assert all(secret not in f.lower() for f in _facts(panel))
    assert secret not in _ans(panel, "export my memory")


@pytest.mark.parametrize("text", [
    "Priya ki salary 50000 hai",
    "Priya ko diabetes hai",
    "mujhe peanut se allergy hai",
])
def test_sensitive_other_routing_personal(text):
    from friday.conversation.answers import build_answer_prompt
    _, sens = build_answer_prompt(text)
    assert sens == "personal", text


# -- corrupt store variants -----------------------------------
@pytest.mark.parametrize("blob", [
    b"",
    b"SQLite format 3\x00truncated",
    b"\x00" * 512,
])
def test_corrupt_db_variants_recover(tmp_path, blob):
    from friday.brain.memory import ProfileMemory
    root = tmp_path / "a"
    mem = ProfileMemory(root)
    mem.add_fact("my city is Pune")
    mem.close()
    (root / "memory" / "memory.db").write_bytes(blob)
    mem2 = ProfileMemory(root)
    mem2.add_fact("my college is ABC")
    blob_out = " ".join(i["text"]
                        for i in mem2.list_items("fact", limit=50))
    assert "ABC" in blob_out, blob_out
    mem2.close()


def test_wrong_schema_db_recovers(tmp_path):
    from friday.brain.memory import ProfileMemory
    root = tmp_path / "a"
    mem = ProfileMemory(root)
    mem.add_fact("my city is Pune")
    mem.close()
    db = root / "memory" / "memory.db"
    db.unlink()
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE facts (only_col TEXT)")
    con.commit()
    con.close()
    mem2 = ProfileMemory(root)
    mem2.add_fact("my college is ABC")
    blob_out = " ".join(i["text"]
                        for i in mem2.list_items("fact", limit=50))
    assert "ABC" in blob_out, blob_out
    mem2.close()
