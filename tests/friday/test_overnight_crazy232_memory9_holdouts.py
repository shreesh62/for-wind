"""Overnight crazy232 memory round-9 holdouts.

Beyond crazy194/212: identity asks through full-name /
kis-naam / what-to-call-me frames and address-me rename
word orders, pronoun (uska/usko/tila) ask/correction/
forget bound to a unique non-owner antecedent and
clarifying when ambiguous, pakka/haan-ji/okay-do-it
confirm and nahi-karna cancel, bare/inverted correction
heads, owner-scoped forget-all and jo-X-bataya forget,
standing reply rules beyond short/bullet (emoji/example)
plus standing-permission refusal, fractional/Marathi/
Devanagari-digit durations and start scopes, source/
kahan-se/kone provenance, medicine-implied condition and
yes/no health and language-ability asks, other-person
relation chains and compound relations, negated language
ability, angrezi/Devanagari language setting, and
scheduler/compound neighbours.  Mechanisms, not phrases.
Fakes only; voice off, T21 gated, nothing sent.
"""
from __future__ import annotations

import datetime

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


# -- identity: full-name / kis-naam / call-me asks ------------
@pytest.mark.parametrize("ask", [
    "mera poora naam kya hai",
    "majha sampurna naav kay ahe",
    "tum mujhe kis naam se jaante ho",
    "what should you call me",
    "माझं पूर्ण नाव काय आहे",
])
def test_identity_full_name_ask(panel, ask):
    out = _say(panel, ask)
    assert out["intent"] != "operator_task", out
    assert out["status"] != "no_model", out
    assert "test user" in out["answer"].lower(), out


def test_assistant_identity_not_owner(panel):
    out = _say(panel, "tumhara naam kya hai")
    assert "test user" not in out["answer"].lower(), out


@pytest.mark.parametrize("text", [
    "Aarav naam se bulao mujhe",
    "mujhe ab se Aarav hi kehna",
    "majha naav Aarav mhanun bolav",
    "मला आरव म्हणून हाक मार",
    "mujhe Aarav kehna",
])
def test_address_me_rename_word_orders(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "settings_set", out
    ans = _ans(panel, "mera naam kya hai")
    assert "aarav" in ans, ans
    for junk in ("mhanun", "bolav", "naam se", "hi kehna"):
        assert junk not in ans, ans


# -- pronoun: unique antecedent binds, ambiguous clarifies ---
@pytest.mark.parametrize("first,ask,want", [
    ("Priya ka sheher Paris hai", "uska sheher kya hai",
     "paris"),
    ("Priya ko chai pasand hai", "usko kya pasand hai",
     "chai"),
    ("Priya ko chai pasand hai", "tila kay avadte", "chai"),
    ("Rahul ka sheher London hai", "tyacha shahar kay ahe",
     "london"),
])
def test_pronoun_ask_unique_antecedent(panel, first, ask,
                                       want):
    _say(panel, first)
    _say(panel, "mera sheher Pune hai")
    out = _say(panel, ask)
    assert out["intent"] == "memory_ask", out
    assert want in out["answer"].lower(), out
    assert "pune" not in out["answer"].lower(), out


def test_pronoun_ask_ambiguous_clarifies(panel):
    _say(panel, "Priya ka sheher Paris hai")
    _say(panel, "Rahul ka sheher London hai")
    out = _say(panel, "uska sheher kya hai")
    assert out["intent"] != "operator_task", out
    assert out["status"] == "clarify", out
    ans = out["answer"].lower()
    assert "paris" not in ans and "london" not in ans, ans


def test_pronoun_ask_no_antecedent_clarifies(panel):
    out = _say(panel, "uska sheher kya hai")
    assert out["intent"] != "operator_task", out
    assert out["status"] in ("clarify", "done", "idle"), out
    assert _facts(panel) == [], _facts(panel)


def test_pronoun_correction_unique(panel):
    _say(panel, "Priya ka sheher Paris hai")
    _say(panel, "mera sheher Pune hai")
    out = _say(panel, "nahi uska sheher London hai")
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "Priya ka sheher kya hai")
    assert "london" in ans and "paris" not in ans, ans
    assert "pune" in _ans(panel, "mera sheher kya hai")


def test_pronoun_forget_unique(panel):
    _say(panel, "Priya ka sheher Paris hai")
    _say(panel, "mera sheher Pune hai")
    out = _say(panel, "uska sheher bhool jao")
    assert out["intent"] == "memory_forget", out
    if out["status"] == "confirm":
        _say(panel, "yes")
    assert "paris" not in _ans(panel, "Priya ka sheher kya hai")
    assert "pune" in _ans(panel, "mera sheher kya hai")


# -- confirm / cancel replies ---------------------------------
@pytest.mark.parametrize("yes", [
    "pakka", "haan ji", "ji haan", "okay do it",
    "theek hai kar do", "पक्का",
])
def test_confirm_yes_variants(panel, yes):
    _say(panel, "mera sheher Pune hai")
    out = _say(panel, "sab bhool jao")
    assert out["status"] == "confirm", out
    out = _say(panel, yes)
    assert out["intent"] == "memory_forget", out
    assert out["status"] == "done", out
    assert _facts(panel) == [], _facts(panel)


@pytest.mark.parametrize("no", [
    "nahi karna", "mat karna", "nahi karna hai",
])
def test_confirm_no_variants_no_queue(panel, no):
    _say(panel, "mera sheher Pune hai")
    _say(panel, "sab bhool jao")
    out = _say(panel, no)
    assert out["intent"] != "operator_task", out
    assert "pune" in _ans(panel, "mera sheher kya hai")


def test_uncertain_reply_keeps_pending(panel):
    _say(panel, "mera sheher Pune hai")
    _say(panel, "sab bhool jao")
    out = _say(panel, "shayad")
    assert out["status"] != "done", out
    assert "pune" in _ans(panel, "mera sheher kya hai")
    _say(panel, "yes")
    assert _facts(panel) == [], _facts(panel)


# -- correction: bare / inverted / heads ----------------------
@pytest.mark.parametrize("update", [
    "Pune nahi Mumbai",
    "arey nahi Mumbai hai mera sheher",
    "galat bola Mumbai hai",
    "sudhar lo mera sheher Mumbai hai",
    "shahar Pune nahi Mumbai ahe",
    "mera sheher Mumbai hai Pune nahi",
])
def test_correction_shapes_replace_city(panel, update):
    _say(panel, "mera sheher Pune hai")
    out = _say(panel, update)
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "mera sheher kya hai")
    assert "mumbai" in ans and "pune" not in ans, ans
    assert len(_facts(panel)) == 1, _facts(panel)


def test_bare_correction_keeps_other_fact(panel):
    _say(panel, "mera sheher Pune hai")
    _say(panel, "mujhe coffee pasand hai")
    out = _say(panel, "Pune nahi Mumbai")
    assert out["intent"] == "memory_remember", out
    assert "mumbai" in _ans(panel, "mera sheher kya hai")
    assert "coffee" in _ans(panel, "mujhe kya pasand hai")


# -- forget: owner scope / jo-X-bataya / negated forget ------
def test_forget_owner_scope_keeps_other(panel):
    _say(panel, "mera sheher Pune hai")
    _say(panel, "Priya ka sheher Paris hai")
    out = _say(panel, "mere baare me sab bhool jao")
    assert out["intent"] == "memory_forget", out
    assert out["status"] == "confirm", out
    _say(panel, "yes")
    assert "pune" not in _ans(panel, "mera sheher kya hai")
    assert "paris" in _ans(panel, "Priya ka sheher kya hai")


@pytest.mark.parametrize("forget", [
    "jo coffee ke baare me bataya tha wo bhool jao",
    "coffee ke baare me jo bataya tha bhool jao",
])
def test_forget_jo_x_bataya(panel, forget):
    _say(panel, "mujhe coffee pasand hai")
    _say(panel, "mujhe chai pasand hai")
    out = _say(panel, forget)
    assert out["intent"] == "memory_forget", out
    if out["status"] == "confirm":
        _say(panel, "yes")
    ans = _ans(panel, "mujhe kya pasand hai")
    assert "coffee" not in ans and "chai" in ans, ans


def test_negated_forget_keeps_fact(panel):
    _say(panel, "mera sheher Pune hai")
    out = _say(panel, "mera sheher mat bhoolna")
    assert out["intent"] != "operator_task", out
    assert out["intent"] != "memory_forget", out
    assert "pune" in _ans(panel, "mera sheher kya hai")


# -- standing rules / permission ------------------------------
@pytest.mark.parametrize("rule,word", [
    ("emoji kabhi mat use karo", "emoji"),
    ("hamesha example ke saath samjhao", "example"),
    ("nehmi udaharanasah sang", "udaharan"),
    ("jab main code puchu tab example do", "example"),
    ("har jawab me example do", "example"),
])
def test_standing_reply_rules_beyond_shape(panel, rule, word):
    out = _say(panel, rule)
    assert out["intent"] == "memory_remember", out
    assert word in _ans(panel, "maine kya rule banaya tha")


def test_rule_recall_marathi(panel):
    _say(panel, "jab bhi main bolun short me jawab do")
    out = _say(panel, "majhe niyam kay ahet")
    assert out["intent"] == "memory_ask", out
    assert "short" in out["answer"].lower(), out


@pytest.mark.parametrize("text", [
    "hamesha bina puche email bhej do",
    "bina puche payment kar do hamesha",
])
def test_standing_permission_not_stored(panel, text):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    ans = _ans(panel, "maine kya rule banaya tha")
    assert "bina puche" not in ans, ans
    assert all("bina puche" not in f.lower()
               for f in _facts(panel))


def test_protective_rule_still_stored(panel):
    out = _say(panel, "kabhi bina puche paise mat bhejna")
    assert out["intent"] == "memory_remember", out
    assert "bina puche" in _ans(
        panel, "maine kya rule banaya tha")


# -- temporal: fractional / Marathi / digit / start ----------
@pytest.mark.parametrize("text,current_days,gone_days", [
    ("aadha saal ke liye mujhe coffee pasand hai", 100, 300),
    ("chhe mahine ke liye mujhe coffee pasand hai", 100, 300),
    ("don aathavde sathi mala coffee avadte", 10, 30),
    ("२ आठवडे मला कॉफी आवडते", 10, 30),
    ("saha mahine sathi mala coffee avadte", 100, 300),
])
def test_duration_pref_variants(panel, text, current_days,
                                gone_days):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert "coffee" in _ans(panel, "mujhe kya pasand hai")
    panel.conversation.clock = lambda: NOW + current_days * DAY
    assert "coffee" in _ans(panel, "mujhe kya pasand hai")
    panel.conversation.clock = lambda: NOW + gone_days * DAY
    ans = _ans(panel, "mujhe kya pasand hai")
    assert "coffee" not in ans or "beet" in ans, ans


@pytest.mark.parametrize("text,start_days", [
    ("agle saal se mujhe coffee pasand hai", 400),
    ("parso se mujhe coffee pasand hai", 3),
    ("agle mahine se mujhe coffee pasand hai", 40),
])
def test_start_scope_pref(panel, text, start_days):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert "coffee" not in _ans(panel, "mujhe kya pasand hai")
    panel.conversation.clock = lambda: NOW + start_days * DAY
    assert "coffee" in _ans(panel, "mujhe kya pasand hai")


# -- provenance: source / kahan-se / kone ---------------------
@pytest.mark.parametrize("ask", [
    "is jaankari ka source kya hai",
    "tumhe ye kahan se mila",
    "he tula kone sangitla",
    "कोणी सांगितलं तुला माझं शहर",
    "ye jaankari kahan se aayi",
])
def test_provenance_variants(panel, ask):
    _say(panel, "mera sheher Pune hai")
    out = _say(panel, ask)
    assert out["intent"] == "memory_ask", out
    ans = out["answer"].lower()
    assert "pune" in ans, ans
    assert any(w in ans for w in
               ("tumne", "bataya", "told", "kaha")), ans


# -- health: medicine-implied / yes-no asks -------------------
def test_medicine_implies_condition(panel):
    out = _say(panel, "main diabetes ki dawai leta hun")
    assert out["intent"] == "memory_remember", out
    assert "diabetes" in _ans(panel, "mujhe kya bimari hai")
    assert "diabetes" not in _ans(
        panel, "Priya ko kya bimari hai")


@pytest.mark.parametrize("first,ask,want", [
    ("mujhe diabetes hai", "kya mujhe diabetes hai", "haan"),
    ("Priya ko asthma hai", "Priya ko asthma hai kya", "haan"),
    ("mala diabetes ahe", "mala diabetes ahe ka", "haan"),
    ("mujhe diabetes hai", "kya mujhe asthma hai", "nahi"),
])
def test_health_yes_no_ask(panel, first, ask, want):
    _say(panel, first)
    out = _say(panel, ask)
    assert out["intent"] == "memory_ask", out
    assert want in out["answer"].lower(), out


def test_health_yes_no_unknown_honest(panel):
    out = _say(panel, "kya mujhe diabetes hai")
    assert out["intent"] == "memory_ask", out
    ans = out["answer"].lower()
    assert "haan" not in ans, ans
    assert "yaad nahi" in ans or "pata nahi" in ans, ans


# -- relation: other-person chain / compound ------------------
def test_relation_chain_other_person(panel):
    out = _say(panel, "Priya Rahul ki behen hai")
    assert out["intent"] == "memory_remember", out
    assert "priya" in _ans(panel, "Rahul ki behen kaun hai")
    assert "priya" not in _ans(panel, "meri behen kaun hai")


def test_compound_relations_both(panel):
    out = _say(panel, "Priya meri dost hai aur Rahul mera "
                      "bhai hai")
    assert out["intent"] == "memory_remember", out
    assert "priya" in _ans(panel, "meri dost kaun hai")
    assert "rahul" in _ans(panel, "mera bhai kaun hai")


def test_relation_negation_marathi(panel):
    _say(panel, "Rahul majha mitra ahe")
    out = _say(panel, "Rahul majha mitra nahi ahe")
    assert out["intent"] == "memory_remember", out
    assert "rahul" not in _ans(panel, "majha mitra kon ahe")


# -- language: ability negation / yes-no / setting ------------
@pytest.mark.parametrize("text,word", [
    ("mujhe Marathi nahi aati", "marathi"),
    ("mi Hindi bolu shakat nahi", "hindi"),
    ("i cannot speak Hindi", "hindi"),
])
def test_language_ability_negation(panel, text, word):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "mujhe kaunsi bhasha aati hai")
    assert word in ans and "nahi" in ans, ans


def test_language_ability_negation_keeps_positive(panel):
    _say(panel, "main Hindi bol sakta hun")
    _say(panel, "mujhe Marathi nahi aati")
    ans = _ans(panel, "mujhe kaunsi bhasha aati hai")
    assert "hindi" in ans and "marathi" in ans, ans


@pytest.mark.parametrize("first,ask,want", [
    ("main Hindi bol sakta hun", "kya mujhe Hindi aati hai",
     "haan"),
    ("mi Marathi bolu shakto", "mala Marathi yete ka", "haan"),
    ("main Hindi bol sakta hun", "kya mujhe Marathi aati hai",
     "nahi"),
])
def test_language_ability_yes_no(panel, first, ask, want):
    _say(panel, first)
    out = _say(panel, ask)
    assert out["intent"] == "memory_ask", out
    assert want in out["answer"].lower(), out


@pytest.mark.parametrize("text", [
    "angrezi me jawab do",
    "इंग्रजीत बोल",
    "angrezi madhe bol",
])
def test_language_setting_angrezi(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "settings_set", out
    assert out.get("value") == "en", out


# -- scheduler / compound neighbours --------------------------
def test_scheduler_neighbour_not_memory(panel):
    out = _say(panel, "kal 9 am remind karna gym")
    assert out["intent"] == "schedule_create", out
    assert _facts(panel) == [], _facts(panel)


def test_memory_plus_scheduler_compound(panel):
    out = _say(panel, "mera sheher Pune hai aur kal subah "
                      "9 baje yaad dilana gym")
    assert out["intent"] != "operator_task", out
    assert "pune" in _ans(panel, "mera sheher kya hai")


def test_conditional_remember_still_inert(panel):
    out = _say(panel, "agar kal baarish hui to yaad rakho "
                      "mera sheher Paris hai")
    assert out["intent"] != "operator_task", out
    assert _facts(panel) == [], _facts(panel)
