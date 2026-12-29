"""Overnight crazy212 memory round-8 holdouts.

Beyond crazy194: identity asks that mention knowing/
remembering the name, Marathi relation-name facts,
address-me rename (bulao/mhna/call-me-from-now) vs other
nickname, clear-yes barobar/sahi-hai confirm replies,
self-correction heads (galti/chuk/matlab), scoped forget
query normalisation (wali baat / chi mahiti / visarun ja),
standing reply-shape rules (jab-bhi/har-baar/nehmi/
pratyek-veli) vs language settings in MR/Devanagari/EN,
year/digit-week/Marathi-until/daypart temporal windows,
bare and trailing provenance, health negation as a
correction and X-ki-bimari conditions, relation negation
and behen-nahi-dost correction, jab-tab conditional and
kadachit uncertainty inert, language-ability canonical
recall, memory download/backup/restore lanes.
Mechanisms, not phrases.  Fakes only; voice off.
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


# -- identity ask: knowing/remembering the name ---------------
@pytest.mark.parametrize("ask", [
    "tumhe mera naam yaad hai",
    "do you know my name",
    "tula maza naav mahit ahe ka",
    "tumhe pata hai mera naam kya hai",
    "माझं नाव माहीत आहे का",
])
def test_identity_know_ask_answers_name(panel, ask):
    out = _say(panel, ask)
    assert out["intent"] != "operator_task", out
    assert out["status"] != "no_model", out
    assert "test user" in out["answer"].lower(), out


@pytest.mark.parametrize("text,ask,want", [
    ("majhya vadilanche naav Ramesh ahe",
     "majhya vadilanche naav kay ahe", "ramesh"),
    ("majhe vadil Ramesh ahet", "majhe vadil kon ahet",
     "ramesh"),
    ("majhya aaiche naav Sunita ahe",
     "majhya aaiche naav kay ahe", "sunita"),
    ("माझ्या वडिलांचे नाव रमेश आहे",
     "majhya vadilanche naav kay ahe", "रमेश"),
])
def test_marathi_relation_name_fact(panel, text, ask, want):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert want in _ans(panel, ask)
    # A relation's name is never the owner's identity.
    assert want not in _ans(panel, "mera naam kya hai")


# -- rename by address-me; other nickname is not owner --------
@pytest.mark.parametrize("text", [
    "mujhe Aarav bulao",
    "mala Aarav mhna",
    "मला आरव म्हण",
    "aaj se mujhe Aarav bulao",
    "from now on call me Aarav",
    "mujhe Aarav keh ke bulao",
])
def test_address_me_rename(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "settings_set", out
    ans = _ans(panel, "mera naam kya hai")
    assert "aarav" in ans, ans


@pytest.mark.parametrize("text", [
    "kal mujhe Aarav bulao",
    "usne kaha mujhe Aarav bulao",
])
def test_deferred_reported_address_rename_inert(panel, text):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert "aarav" not in _ans(panel, "mera naam kya hai")


def test_other_nickname_not_owner(panel):
    out = _say(panel, "Priya ko Piu bulao")
    assert out["intent"] == "memory_remember", out
    assert "piu" not in _ans(panel, "mera naam kya hai")
    assert "piu" in _ans(panel, "Priya ko kya bulaun")


# -- confirm replies: barobar / sahi hai ----------------------
@pytest.mark.parametrize("yes", [
    "barobar", "barobar ahe", "sahi hai", "बरोबर", "thik ahe",
])
def test_clear_yes_variants_confirm_forget(panel, yes):
    _say(panel, "mera sheher Pune hai")
    out = _say(panel, "sab bhool jao")
    assert out["status"] == "confirm", out
    out = _say(panel, yes)
    assert out["intent"] == "memory_forget", out
    assert _facts(panel) == [], _facts(panel)


@pytest.mark.parametrize("no", ["nahi nako", "nako re"])
def test_clear_no_variants_cancel_forget(panel, no):
    _say(panel, "mera sheher Pune hai")
    _say(panel, "sab bhool jao")
    _say(panel, no)
    assert "pune" in _ans(panel, "mera sheher kya hai")


# -- self-correction heads ------------------------------------
@pytest.mark.parametrize("update", [
    "galti se bola mera sheher Mumbai hai",
    "galti ho gayi mera sheher Mumbai hai",
    "chuk zali maza shahar Mumbai ahe",
    "matlab mera sheher Mumbai hai",
    "correction mera sheher Mumbai hai",
    "चूक झाली माझं शहर मुंबई आहे",
])
def test_self_correction_head_replaces(panel, update):
    _say(panel, "mera sheher Pune hai")
    out = _say(panel, update)
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "mera sheher kya hai")
    assert "mumbai" in ans and "pune" not in ans, ans
    assert len(_facts(panel)) == 1, _facts(panel)


# -- scoped forget query normalisation ------------------------
def test_forget_wali_baat_scoped_yes(panel):
    _say(panel, "mera sheher Pune hai")
    _say(panel, "Priya ka sheher Paris hai")
    out = _say(panel, "Priya wali baat bhool jao")
    assert out["intent"] == "memory_forget", out
    if out["status"] == "confirm":
        _say(panel, "yes")
    assert "paris" not in _ans(panel, "Priya ka sheher kya hai")
    assert "pune" in _ans(panel, "mera sheher kya hai")


@pytest.mark.parametrize("forget", [
    "diabetes chi mahiti visar",
    "diabetes ki jaankari bhool jao",
    "diabetes wali baat hata do",
])
def test_forget_health_query_normalised(panel, forget):
    _say(panel, "mujhe diabetes hai")
    _say(panel, "Priya ko asthma hai")
    out = _say(panel, forget)
    assert out["intent"] == "memory_forget", out
    if out["status"] == "confirm":
        _say(panel, "yes")
    assert "diabetes" not in _ans(panel, "mujhe kya bimari hai")
    assert "asthma" in _ans(panel, "Priya ko kya bimari hai")


@pytest.mark.parametrize("forget", [
    "visarun ja mera sheher",
    "mera sheher visarun ja",
    "coffee wali pasand hata do",
])
def test_forget_visarun_and_wali_pasand(panel, forget):
    _say(panel, "mera sheher Pune hai")
    _say(panel, "mujhe coffee pasand hai")
    _say(panel, "mujhe chai pasand hai")
    out = _say(panel, forget)
    assert out["intent"] == "memory_forget", out
    assert out["status"] in ("confirm", "done"), out
    if out["status"] == "confirm":
        _say(panel, "yes")
    if "sheher" in forget:
        assert "pune" not in _ans(panel, "mera sheher kya hai")
        assert "coffee" in _ans(panel, "mujhe kya pasand hai")
    else:
        ans = _ans(panel, "mujhe kya pasand hai")
        assert "coffee" not in ans and "chai" in ans, ans


# -- standing reply-shape rules vs language setting -----------
@pytest.mark.parametrize("rule,word", [
    ("jab bhi main bolun short me jawab do", "short"),
    ("har baar bullet me jawab do", "bullet"),
    ("kabhi lambe jawab mat do", "lambe"),
    ("every time answer in short", "short"),
    ("nehmi chhote uttar de", "chhote"),
    ("प्रत्येक वेळी छोटे उत्तर दे", "chhote"),
])
def test_standing_reply_shape_rule(panel, rule, word):
    out = _say(panel, rule)
    assert out["intent"] == "memory_remember", out
    assert word in _ans(panel, "maine kya rule banaya tha")


@pytest.mark.parametrize("text", [
    "nehmi Marathi madhe uttar de",
    "प्रत्येक वेळी मराठीत उत्तर दे",
    "मराठीत बोल",
    "speak in Marathi",
    "roz subah hindi me jawab do",
])
def test_standing_language_setting_variants(panel, text):
    out = _say(panel, text)
    assert out["intent"] in ("settings_set",
                             "memory_remember"), out
    if out["intent"] == "settings_set":
        assert out.get("value") in ("mr", "hi"), out
    else:
        ans = _ans(panel, "maine kya rule banaya tha")
        assert "marathi" in ans or "hindi" in ans, ans


def test_negated_language_neighbour_still_rule(panel):
    out = _say(panel, "kabhi marathi me jawab mat do")
    assert not (out["intent"] == "settings_set"
                and out.get("value") == "mr"), out
    assert "marathi" in _ans(panel, "maine kya rule banaya tha")


# -- temporal: year / digit-week / MR until / daypart ---------
@pytest.mark.parametrize("text,current_days,gone_days", [
    ("ek saal ke liye mujhe coffee pasand hai", 200, 400),
    ("do saal ke liye mujhe coffee pasand hai", 400, 800),
    ("2 weeks ke liye mujhe coffee pasand hai", 10, 20),
    ("3 mahine ke liye mujhe coffee pasand hai", 60, 120),
    ("for two years i like coffee", 400, 800),
    ("ek varsha sathi mala coffee avadte", 200, 400),
])
def test_year_digit_duration_pref(panel, text, current_days,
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
    ("pudhchya aathavdyaparyant mala coffee avadte", 21),
    ("पुढच्या आठवड्यापर्यंत मला कॉफी आवडते", 21),
    ("aaj raat tak mujhe coffee pasand hai", 3),
    ("kal subah tak mujhe coffee pasand hai", 5),
    ("is saal ke liye mujhe coffee pasand hai", 400),
])
def test_until_daypart_pref_current_now(panel, text, gone_days):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert "coffee" in _ans(panel, "mujhe kya pasand hai")
    panel.conversation.clock = lambda: NOW + gone_days * DAY
    ans = _ans(panel, "mujhe kya pasand hai")
    assert "coffee" not in ans or "beet" in ans, ans


# -- provenance: bare / malum / kuthun / trailing -------------
@pytest.mark.parametrize("ask", [
    "ye tumhe kaise pata",
    "tumhe kaise malum mera sheher Pune hai",
    "kuthun kalala tula maza shahar",
    "mera sheher Pune hai ye kisne kaha tha",
    "कुठून कळलं तुला माझं शहर",
])
def test_provenance_variants(panel, ask):
    _say(panel, "mera sheher Pune hai")
    out = _say(panel, ask)
    assert out["intent"] == "memory_ask", out
    ans = out["answer"].lower()
    assert "pune" in ans, ans
    assert any(w in ans for w in
               ("tumne", "bataya", "told", "kaha")), ans


def test_provenance_bare_unknown_honest(panel):
    out = _say(panel, "ye tumhe kaise pata")
    assert out["intent"] == "memory_ask", out
    assert "pune" not in out["answer"].lower()


# -- health negation is a correction; X ki bimari -------------
def test_health_negation_replaces_positive(panel):
    _say(panel, "mujhe diabetes hai")
    out = _say(panel, "ab mujhe diabetes nahi hai")
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "mujhe kya bimari hai")
    assert "nahi" in ans, ans
    assert len(_facts(panel)) == 1, _facts(panel)


def test_health_negation_scoped_other_kept(panel):
    _say(panel, "mujhe diabetes hai")
    _say(panel, "Priya ko asthma hai")
    _say(panel, "mujhe diabetes nahi hai")
    assert "asthma" in _ans(panel, "Priya ko kya bimari hai")


@pytest.mark.parametrize("text,ask,want,other_ask", [
    ("mujhe sugar ki bimari hai", "mujhe kya bimari hai",
     "sugar", "Priya ko kya bimari hai"),
    ("Priya ko sugar ki bimari hai", "Priya ko kya bimari hai",
     "sugar", "mujhe kya bimari hai"),
    ("mala sakharechi bimari ahe", "mujhe kya bimari hai",
     "sakharechi", "Priya ko kya bimari hai"),
])
def test_x_ki_bimari_health_fact(panel, text, ask, want,
                                 other_ask):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert want in _ans(panel, ask)
    assert want not in _ans(panel, other_ask)


def test_allergy_negation_replaces(panel):
    _say(panel, "mujhe peanut se allergy hai")
    out = _say(panel, "ab mujhe peanut se allergy nahi hai")
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "mujhe kis cheez se allergy hai")
    assert "nahi" in ans, ans
    assert len(_facts(panel)) == 1, _facts(panel)


# -- relation negation / correction ---------------------------
def test_relation_negation_replaces(panel):
    _say(panel, "Rahul mera dost hai")
    out = _say(panel, "Rahul mera dost nahi hai")
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "mera dost kaun hai")
    assert "rahul" not in ans, ans
    assert "nahi" in _ans(panel, "Rahul kaun hai")


@pytest.mark.parametrize("update,want,old", [
    ("Priya meri behen nahi dost hai", "dost", "behen"),
    ("Priya meri behen nahi, dost hai", "dost", "behen"),
])
def test_relation_nahi_new_relation(panel, update, want, old):
    _say(panel, "Priya meri behen hai")
    out = _say(panel, update)
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "Priya kaun hai")
    assert want in ans and old not in ans, ans
    assert len(_facts(panel)) == 1, _facts(panel)


# -- conditional jab-tab / uncertainty kadachit inert ---------
@pytest.mark.parametrize("text", [
    "jab baarish ho tab yaad rakho mera sheher Paris hai",
    "jevha paus padel tevha lakshat thev maza shahar Paris ahe",
    "kadachit maza shahar Paris ahe",
    "कदाचित माझं शहर पेरिस आहे",
    "perhaps my city is Paris",
    "ho sakta hai mera sheher Paris hai",
])
def test_conditional_uncertainty_inert(panel, text):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert out["status"] != "no_model", out
    assert _facts(panel) == [], _facts(panel)
    assert "paris" not in _ans(panel, "mera sheher kya hai")


# -- language ability canonical recall ------------------------
@pytest.mark.parametrize("text,want", [
    ("main Hindi bol sakta hun", "hindi"),
    ("i can speak Marathi", "marathi"),
    ("mi Marathi bolu shakto", "marathi"),
])
def test_language_ability_recall(panel, text, want):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert want in _ans(panel, "mujhe kaunsi bhasha aati hai")


# -- import / export download-backup-restore ------------------
@pytest.mark.parametrize("ask", [
    "memory download karo",
    "meri memory ka backup banao",
    "mazi memory download kar",
])
def test_export_download_backup_lists(panel, ask):
    _say(panel, "mera sheher Pune hai")
    _say(panel, "Priya ka sheher Paris hai")
    out = _say(panel, ask)
    assert out["intent"] in ("memory_ask", "memory_list"), out
    ans = out["answer"].lower()
    assert "pune" in ans and "paris" in ans, ans


@pytest.mark.parametrize("ask", [
    "memory restore karo",
    "dusri jagah se memory lao",
    "memory wapas lao",
])
def test_import_restore_guidance(panel, ask):
    out = _say(panel, ask)
    assert out["intent"] != "operator_task", out
    assert _facts(panel) == [], _facts(panel)
