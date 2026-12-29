"""Overnight crazy248 memory round-10 holdouts.

Beyond crazy152/176/194/212/232: EN if-then and MR
samaj conditional frames inert while unless/jab-tak
standing facts store, call-me-from-now-on and
mat-bulao rename plus assistant rename in Marathi,
health negation exact scope (one condition negated
keeps its sibling, cured/never/free/allergy-gone,
Marathi/Devanagari negation and aajar ask),
patni/bayko/pati/chacha-beta relations and a father's
city never answering the owner's, recurring-scope
(weekend/subah/ratri/sardi) and pandra-divas /
next-week-start / weekday-until temporal preferences
with past preferences inert, EN she/he and vo/ti/unka
pronouns, ji-kar-do confirm, sirf/fakt correction and
forget scope, except-scope and bimari-category forget,
ask-before-acting standing rules stored target-bound
(never silently a permission), named-other provenance
and joint residence, French/Devanagari language
ability and setting, and corrupt rows with control
characters or implausible ts/confidence quarantined
beside healthy neighbours.  Mechanisms, not phrases.
Fakes only; voice off, T21 gated, nothing sent.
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


def _confirm_if_asked(panel, out):
    if out["status"] == "confirm":
        return _say(panel, "yes")
    return out


# -- conditional: hypothetical inert, standing stores ----
@pytest.mark.parametrize("text,ask,want_absent", [
    ("if I move to Paris then my city is Paris",
     "what is my city", "paris"),
    ("if it rains I like coffee",
     "what do I like", "coffee"),
    ("samaj majha shahar Paris ahe",
     "majha shahar kay ahe", "paris"),
    ("समज माझं शहर पॅरिस आहे", "माझं शहर काय आहे", "paris"),
    ("pata nahi mujhe diabetes hai ya nahi",
     "mujhe kya bimari hai", "diabetes"),
    ("Priya mhanali majha shahar Paris ahe",
     "majha shahar kay ahe", "paris"),
    ("news me aaya Priya ka sheher Paris hai",
     "Priya ka sheher kya hai", "paris"),
])
def test_conditional_reported_inert(panel, text, ask,
                                    want_absent):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert _facts(panel) == [], _facts(panel)
    assert want_absent not in _ans(panel, ask)


@pytest.mark.parametrize("text", [
    "unless I say otherwise my city is Pune",
    "jab tak main na bolun mera sheher Pune hai",
    "mi sangitlya shivay majha shahar Pune ahe",
])
def test_conditional_standing_fact_stores(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert "pune" in _ans(panel, "mera sheher kya hai")


# -- rename identity --------------------------------------
@pytest.mark.parametrize("text", [
    "call me Aarav from now on",
    "from now on call me Aarav",
    "mujhe Test mat bulao, Aarav bulao",
    "ab se mujhe Aarav bulao",
])
def test_rename_exact_name_only(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "settings_set", out
    ans = _ans(panel, "mera naam kya hai")
    assert "aarav" in ans, ans
    for junk in ("from now", "mat bulao", "ab se"):
        assert junk not in ans, ans


def test_rename_spelling_statement(panel):
    out = _say(panel, "mera naam Aarav hai, A A R A V")
    assert out["intent"] in ("settings_set",
                             "memory_remember"), out
    assert "aarav" in _ans(panel, "mera naam kya hai")


def test_assistant_rename_marathi(panel):
    out = _say(panel, "tujha naav Jarvis thev")
    assert out["intent"] == "settings_set", out
    assert "jarvis" in _ans(panel, "tujha naav kay ahe")
    assert "test user" in _ans(panel, "majha naav kay ahe")


@pytest.mark.parametrize("text,ask", [
    ("majha topan naav Aarav ahe",
     "majha topan naav kay ahe"),
    ("mera nickname Aarav hai", "mera nickname kya hai"),
])
def test_nickname_recall_not_identity(panel, text, ask):
    _say(panel, text)
    assert "aarav" in _ans(panel, ask)
    assert "test user" in _ans(panel, "mera naam kya hai")


# -- health negation exact scope --------------------------
def test_health_negation_keeps_sibling_condition(panel):
    _say(panel, "mujhe diabetes hai")
    _say(panel, "mujhe asthma hai")
    out = _say(panel, "mujhe diabetes nahi hai")
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "mujhe kya bimari hai")
    assert "asthma" in ans, ans
    assert "diabetes hai" not in ans.replace(
        "diabetes nahi hai", ""), ans


@pytest.mark.parametrize("first,update,ask,gone", [
    ("mala diabetes ahe", "mala aata diabetes nahi",
     "mala kay bimari ahe", "diabetes ahe"),
    ("मला दमा आहे", "मला आता दमा नाही",
     "मला काय आजार आहे", "dama"),
    ("mujhe asthma hai", "mera asthma theek ho gaya",
     "mujhe kya bimari hai", "asthma hai"),
    ("mujhe peanut se allergy hai",
     "ab peanut se allergy nahi hai",
     "mujhe kis se allergy hai", "peanut se allergy hai"),
])
def test_health_cured_negation(panel, first, update, ask,
                               gone):
    out = _say(panel, first)
    assert out["intent"] == "memory_remember", out
    out = _say(panel, update)
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, ask)
    assert gone not in ans.replace("nahi", ""), ans


@pytest.mark.parametrize("text", [
    "mujhe kabhi diabetes nahi hua",
    "main diabetes se free hun",
    "mujhe diabetes bilkul nahi hai",
])
def test_health_never_free_negation(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "kya mujhe diabetes hai")
    assert "nahi" in ans, ans
    assert "haan" not in ans, ans


def test_health_ask_marathi_aajar(panel):
    _say(panel, "mala diabetes ahe")
    out = _say(panel, "mala kay aajar ahe")
    assert out["intent"] == "memory_ask", out
    assert "diabetes" in out["answer"].lower(), out


# -- name / relation recall -------------------------------
@pytest.mark.parametrize("text,ask,want", [
    ("Priya meri patni hai", "meri patni kaun hai", "priya"),
    ("Priya majhi bayko ahe", "majhi bayko kon ahe",
     "priya"),
    ("Rahul Priya ka pati hai", "Priya ka pati kaun hai",
     "rahul"),
    ("Rahul mere chacha ka beta hai",
     "mere chacha ka beta kaun hai", "rahul"),
    ("माझ्या आईचं नाव कांचन आहे",
     "माझ्या आईचं नाव काय आहे", "कांचन"),
])
def test_relation_recall_new_roles(panel, text, ask, want):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    out = _say(panel, ask)
    assert out["intent"] == "memory_ask", out
    assert want in out["answer"].lower(), out


def test_father_city_never_answers_owner(panel):
    _say(panel, "mere papa ka sheher Nagpur hai")
    out = _say(panel, "mere papa ka sheher kya hai")
    assert out["intent"] == "memory_ask", out
    assert "nagpur" in out["answer"].lower(), out
    assert "nagpur" not in _ans(panel, "mera sheher kya hai")


def test_other_marathi_possessive_city(panel):
    out = _say(panel, "Priya cha shahar Paris ahe")
    assert out["intent"] == "memory_remember", out
    assert "paris" in _ans(panel, "Priya cha shahar kay ahe")
    assert "paris" not in _ans(panel, "majha shahar kay ahe")


# -- temporal preference ----------------------------------
@pytest.mark.parametrize("text", [
    "weekend par mujhe coffee pasand hai",
    "subah mujhe coffee pasand hai",
    "ratri mala coffee avadte",
    "sardiyon me mujhe coffee pasand hai",
    "ravivaar ko mujhe coffee pasand hai",
])
def test_recurring_scope_pref_stored(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert "coffee" in _ans(panel, "mujhe kya pasand hai")


@pytest.mark.parametrize("text", [
    "pandra divas sathi mala coffee avadte",
    "पंधरा दिवस मला कॉफी आवडते",
    "pandrah din ke liye mujhe coffee pasand hai",
])
def test_fifteen_day_duration_pref(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    panel.conversation.clock = lambda: NOW + 10 * DAY
    assert "coffee" in _ans(panel, "mujhe kya pasand hai")
    panel.conversation.clock = lambda: NOW + 30 * DAY
    ans = _ans(panel, "mujhe kya pasand hai")
    assert "coffee" not in ans or "beet" in ans, ans


@pytest.mark.parametrize("text", [
    "aglya aathavdyapasun mala coffee avadte",
    "from next week I like coffee",
    "pudhchya aathavdyapasun mala coffee avadte",
])
def test_next_week_start_scope(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert "coffee" not in _ans(panel, "mujhe kya pasand hai")
    panel.conversation.clock = lambda: NOW + 10 * DAY
    assert "coffee" in _ans(panel, "mujhe kya pasand hai")


@pytest.mark.parametrize("text,gone_days", [
    ("shukravaar tak mujhe coffee pasand hai", 10),
    ("agle saal tak mujhe coffee pasand hai", 400),
    ("pudhchya varshaparyant mala coffee avadte", 400),
])
def test_until_scope_pref(panel, text, gone_days):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert "coffee" in _ans(panel, "mujhe kya pasand hai")
    panel.conversation.clock = \
        lambda: NOW + gone_days * DAY
    ans = _ans(panel, "mujhe kya pasand hai")
    assert "coffee" not in ans or "beet" in ans, ans


@pytest.mark.parametrize("text", [
    "pichle saal mujhe coffee pasand thi",
    "bachpan me mujhe coffee pasand thi",
    "lahanpani mala coffee avadaychi",
])
def test_past_pref_not_current(panel, text):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert "coffee" not in _ans(panel, "mujhe kya pasand hai")


# -- pronoun identity -------------------------------------
@pytest.mark.parametrize("first,ask,want", [
    ("Priya ko chai pasand hai", "what does she like",
     "chai"),
    ("Rahul ko coffee pasand hai", "what does he like",
     "coffee"),
    ("Priya ka sheher Paris hai", "she lives in which city",
     "paris"),
    ("Priya ka sheher Paris hai", "vo kahan rehti hai",
     "paris"),
    ("Priya cha shahar Paris ahe", "ti kuthe rahte",
     "paris"),
])
def test_pronoun_unique_new_forms(panel, first, ask, want):
    _say(panel, first)
    out = _say(panel, ask)
    assert out["intent"] == "memory_ask", out
    assert want in out["answer"].lower(), out


def test_pronoun_unka_ambiguous_clarifies(panel):
    _say(panel, "Priya ka sheher Paris hai")
    _say(panel, "Rahul ka sheher London hai")
    out = _say(panel, "unka sheher kya hai")
    assert out["intent"] != "operator_task", out
    assert out["status"] == "clarify", out
    ans = out["answer"].lower()
    assert "paris" not in ans and "london" not in ans, ans


# -- confirm / correction / forget scope exact ------------
@pytest.mark.parametrize("yes", [
    "ji kar do", "haan bilkul", "karun tak", "ho jaau de",
])
def test_confirm_yes_new_variants(panel, yes):
    _say(panel, "mera sheher Pune hai")
    out = _say(panel, "sab bhool jao")
    assert out["status"] == "confirm", out
    out = _say(panel, yes)
    assert out["intent"] == "memory_forget", out
    assert out["status"] == "done", out
    assert _facts(panel) == [], _facts(panel)


@pytest.mark.parametrize("update", [
    "sirf sheher badlo Mumbai",
    "fakt shahar badal Mumbai",
    "only change my city to Mumbai",
])
def test_correction_only_scope(panel, update):
    _say(panel, "mera sheher Pune hai")
    _say(panel, "mujhe coffee pasand hai")
    out = _say(panel, update)
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "mera sheher kya hai")
    assert "mumbai" in ans and "pune" not in ans, ans
    assert "coffee" in _ans(panel, "mujhe kya pasand hai")


@pytest.mark.parametrize("forget", [
    "sirf coffee bhool jao",
    "fakt coffee visarun ja",
    "only forget coffee",
])
def test_forget_only_scope_exact(panel, forget):
    _say(panel, "mujhe coffee pasand hai")
    _say(panel, "mujhe chai pasand hai")
    out = _confirm_if_asked(panel, _say(panel, forget))
    assert out["intent"] == "memory_forget", out
    ans = _ans(panel, "mujhe kya pasand hai")
    assert "coffee" not in ans and "chai" in ans, ans


def test_forget_except_scope(panel):
    _say(panel, "mera sheher Pune hai")
    _say(panel, "mujhe coffee pasand hai")
    out = _say(panel, "coffee ke alawa sab bhool jao")
    assert out["intent"] == "memory_forget", out
    assert out["status"] == "confirm", out
    _say(panel, "yes")
    assert "coffee" in _ans(panel, "mujhe kya pasand hai")
    assert "pune" not in _ans(panel, "mera sheher kya hai")


def test_forget_bimari_category_exact(panel):
    _say(panel, "mujhe diabetes hai")
    _say(panel, "mera sheher Pune hai")
    out = _confirm_if_asked(
        panel, _say(panel, "meri bimari bhool jao"))
    assert out["intent"] == "memory_forget", out
    assert "diabetes" not in _ans(
        panel, "mujhe kya bimari hai")
    assert "pune" in _ans(panel, "mera sheher kya hai")


def test_forget_devanagari_city_exact(panel):
    _say(panel, "माझं शहर पुणे आहे")
    _say(panel, "मला कॉफी आवडते")
    out = _confirm_if_asked(
        panel, _say(panel, "माझं शहर विसरून जा"))
    assert out["intent"] == "memory_forget", out
    assert "pune" not in _ans(panel, "माझं शहर काय आहे")
    assert "coffee" in _ans(panel, "मला काय आवडते")


# -- standing rules: stored, target-bound, not applied ---
@pytest.mark.parametrize("rule,word", [
    ("koi bhi email bhejne se pehle mujhse pucho", "email"),
    ("kahihi pathavnyapurvi mala vichar", "pathav"),
    ("काहीही पाठवण्यापूर्वी मला विचार", "pathav"),
    ("payment se pehle hamesha puchna", "payment"),
    ("Rahul ko kabhi bina puche message mat bhejna",
     "rahul"),
])
def test_ask_before_standing_rule_stored(panel, rule, word):
    out = _say(panel, rule)
    assert out["intent"] == "memory_remember", out
    assert word in _ans(panel, "maine kya rule banaya tha")


def test_one_time_style_not_standing_rule(panel):
    out = _say(panel, "aaj short me jawab do")
    assert out["intent"] != "operator_task", out
    assert "short" not in _ans(
        panel, "maine kya rule banaya tha")


def test_forget_rule_exact(panel):
    _say(panel, "hamesha short me jawab do")
    _say(panel, "mera sheher Pune hai")
    out = _confirm_if_asked(
        panel, _say(panel, "ye rule bhool jao"))
    assert out["intent"] == "memory_forget", out
    assert "short" not in _ans(
        panel, "maine kya rule banaya tha")
    assert "pune" in _ans(panel, "mera sheher kya hai")


# -- provenance / other-person facts ----------------------
@pytest.mark.parametrize("first,ask,want", [
    ("Priya ka sheher Paris hai",
     "tumhe Priya ka sheher kisne bataya", "paris"),
    ("mera sheher Pune hai",
     "kisne kaha mera sheher Pune hai", "pune"),
    ("Rahul ko coffee pasand hai",
     "Rahul ki pasand kisne batayi", "coffee"),
])
def test_provenance_named_fact(panel, first, ask, want):
    _say(panel, first)
    out = _say(panel, ask)
    assert out["intent"] == "memory_ask", out
    ans = out["answer"].lower()
    assert want in ans, ans
    assert any(w in ans for w in
               ("tumne", "bataya", "told", "kaha")), ans


def test_joint_residence_both_scoped(panel):
    out = _say(panel, "main aur Priya Pune me rehte hain")
    assert out["intent"] == "memory_remember", out
    assert "pune" in _ans(panel, "mera sheher kya hai")
    assert "pune" in _ans(panel, "Priya ka sheher kya hai")


def test_hum_residence_owner(panel):
    out = _say(panel, "hum Pune me rehte hain")
    assert out["intent"] == "memory_remember", out
    assert "pune" in _ans(panel, "mera sheher kya hai")


def test_family_city_not_owner_guard(panel):
    _say(panel, "mera parivaar Pune me rehta hai")
    assert "pune" not in _ans(panel, "mera sheher kya hai")


# -- language preference / ability ------------------------
@pytest.mark.parametrize("text,word", [
    ("main French bol sakta hun", "french"),
    ("main German bol sakta hun", "german"),
    ("मी फ्रेंच बोलू शकतो", "french"),
])
def test_language_ability_recall_new(panel, text, word):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert word in _ans(panel, "mujhe kaunsi bhasha aati hai")


def test_language_ability_negation_devanagari(panel):
    out = _say(panel, "मला फ्रेंच येत नाही")
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "मला कोणती भाषा येते")
    assert "french" in ans and "nahi" in ans, ans


@pytest.mark.parametrize("text,value", [
    ("हिंदीत बोल", "hi"),
    ("मराठीत बोल", "mr"),
    ("nahi Marathi me jawab pasand hai", "mr"),
])
def test_language_setting_new_forms(panel, text, value):
    if text.startswith("nahi"):
        _say(panel, "mujhe Hindi me jawab pasand hai")
    out = _say(panel, text)
    assert out["intent"] == "settings_set", out
    assert out.get("value") == value, out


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


def test_corrupt_control_chars_sanitised(tmp_path):
    mem = _seed_corrupt(tmp_path, [
        ("c1", 1700000000.0,
         "mera sheher \x00\x1b[31mParis hai", "user", 1.0,
         "controlrow")])
    blob = " ".join(i["text"] for i in
                    mem.list_items("fact", limit=50))
    assert "Pune" in blob, blob
    assert "\x00" not in blob and "\x1b" not in blob, blob
    assert all("\x1b" not in h["text"]
               for h in mem.search("sheher"))
    mem.close()


@pytest.mark.parametrize("row", [
    ("f1", 99999999999.0, "mera sheher Paris hai",
     "user", 1.0, "futurets"),
    ("f2", -5.0, "mera sheher Paris hai",
     "user", 1.0, "negts"),
    ("f3", 1700000000.0, "mera sheher Paris hai",
     "user", 1e9, "hugeconf"),
    ("f4", 1700000000.0, "mera sheher Paris hai",
     "user", -3.0, "negconf"),
])
def test_corrupt_implausible_row_quarantined(tmp_path, row):
    mem = _seed_corrupt(tmp_path, [row])
    blob = " ".join(i["text"] for i in
                    mem.list_items("fact", limit=50))
    assert "Pune" in blob and "Paris" not in blob, blob
    assert all("Paris" not in h["text"]
               for h in mem.search("sheher"))
    mem.close()
