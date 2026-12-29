"""Overnight crazy287 memory round-12 holdouts.

Beyond crazy176/194/212/232/248/266: dream/example/
what-if frames inert while unless/until-further-notice/
jab-tak-Devanagari/agar-code conditional standing rules
store, hak-mar/sirf/aaj-se/aajpasun/from-today/rename-me/
rename-yourself/swatacha rename exact and scoped,
bhi-nahi/dono-nahi/hi-nahi-ani/neither-nor health
negation exact per condition and per person with the
positive sibling recalled, kaka/aajoba/bhabhi/jija
relations and inverse bhai scoped, dated/childhood/
future-shift residence and purvi-ata preference never
current while pehle-ab city correction lands current,
gendered pronoun never lent across an explicit
antecedent and ambiguous pronoun correction clarifying,
ho-chalel/chalel-kar confirm and nahi-rehne-do/naka-karu
cancel, chuk/Devanagari-nahi correction and coffee-nahi
preference correction exact, sodun-Devanagari/except-two/
sirf-rakho/fakt-thev forget keeping exactly the excepted
facts, ask-before target-bound (call/messaging) while
bina-puche/na-vicharta target permission is refused and
a compound ask-before-plus-permission keeps only the
rule, who-told/kisne-bataya/jaankari-kahan-se/ye-kaise-
pata provenance, reverse compound language polarity in
EN/Hinglish/Marathi/Devanagari and affirmed-language
setting, and corrupt word-joiner/arabic-mark/soft-hyphen
rows sanitised or quarantined beside healthy neighbours.
Mechanisms, not phrases.  Fakes only; voice off, T21
gated, nothing sent.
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


# -- conditional: dream/example inert, standing stores ---
@pytest.mark.parametrize("text,ask", [
    ("sapnat majha shahar Paris ahe", "majha shahar kay ahe"),
    ("स्वप्नात माझं शहर पॅरिस आहे", "माझं शहर काय आहे"),
    ("example ke liye mera sheher Paris hai",
     "mera sheher kya hai"),
    ("udaharanarth majha shahar Paris ahe",
     "majha shahar kay ahe"),
    ("what if my city is Paris", "what is my city"),
    ("in my dream my city is Paris", "what is my city"),
])
def test_dream_example_inert(panel, text, ask):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert _facts(panel) == [], _facts(panel)
    assert "paris" not in _ans(panel, ask)


@pytest.mark.parametrize("text,word", [
    ("unless I say otherwise answer in short", "short"),
    ("until further notice answer in bullet points",
     "bullet"),
    ("जब तक मैं न कहूँ छोटे उत्तर दो", "chhote"),
    ("agar main code puchu to example do", "example"),
    ("jo paryant mi thamb sangat nahi toparyant bullet "
     "madhe uttar de", "bullet"),
    ("unless I ask never use emoji", "emoji"),
])
def test_conditional_standing_stores(panel, text, word):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert word in _ans(panel, "maine kya rule banaya tha")


# -- rename exact, owner vs assistant scoped --------------
@pytest.mark.parametrize("text", [
    "mala Aarav mhanun hak mar",
    "mujhe sirf Aarav bulao",
    "mera naam aaj se Aarav hai",
    "aajpasun majha naav Aarav ahe",
    "from today my name is Aarav",
    "rename me to Aarav",
    "आजपासून माझं नाव आरव आहे",
])
def test_rename_exact_new_frames(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "settings_set", out
    ans = _ans(panel, "mera naam kya hai")
    assert "aarav" in ans, ans
    for junk in ("sirf", "aaj se", "aajpasun", "hak mar",
                 "mhanun", "rename", "from today"):
        assert junk not in ans, ans


@pytest.mark.parametrize("text", [
    "rename yourself to Friday",
    "tum apna naam badal ke Friday rakho",
    "swatacha naav Friday thev",
])
def test_assistant_rename_new_frames(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "settings_set", out
    ans = _ans(panel, "tumhara naam kya hai")
    assert "friday" in ans, ans
    for junk in ("badal ke", "rakho", "thev", "rename",
                 "swatacha"):
        assert junk not in ans, ans
    assert "test user" in _ans(panel, "mera naam kya hai")


# -- health negation exact scope --------------------------
@pytest.mark.parametrize("text", [
    "mujhe diabetes bhi nahi aur asthma bhi nahi",
    "diabetes aur asthma dono nahi hai mujhe",
    "mala diabetes hi nahi ani dama hi nahi",
    "मला मधुमेह नाही आणि दमा नाही",
    "I have neither diabetes nor asthma",
])
def test_health_double_negation(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    for ask in ("kya mujhe diabetes hai",
                "kya mujhe asthma hai"):
        ans = _ans(panel, ask)
        assert "nahi" in ans and "haan" not in ans, ans


def test_allergy_reverse_compound(panel):
    out = _say(panel, "dust se allergy hai, peanut se nahi")
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "mujhe kis se allergy hai")
    assert "dust" in ans, ans
    assert "peanut se allergy hai" not in ans.replace(
        "peanut se allergy nahi", ""), ans


def test_health_other_positive_owner_negated(panel):
    out = _say(panel, "Priya ko diabetes hai, mujhe nahi")
    assert out["intent"] == "memory_remember", out
    assert "diabetes" in _ans(panel, "Priya ko kya bimari hai")
    ans = _ans(panel, "kya mujhe diabetes hai")
    assert "nahi" in ans and "haan" not in ans, ans


def test_health_positive_sibling_recalled(panel):
    out = _say(panel, "mala dama ahe, diabetes nahi")
    assert out["intent"] == "memory_remember", out
    assert "dama" in _ans(panel, "mujhe kya bimari hai")
    ans = _ans(panel, "kya mujhe diabetes hai")
    assert "nahi" in ans and "haan" not in ans, ans


# -- owner / relation scoped ------------------------------
@pytest.mark.parametrize("text,ask,want", [
    ("Ramesh majhe kaka ahet", "majhe kaka kon ahet",
     "ramesh"),
    ("माझे आजोबा रमेश आहेत", "माझे आजोबा कोण आहेत",
     "रमेश"),
    ("Priya meri bhabhi hai", "meri bhabhi kaun hai",
     "priya"),
    ("Rahul mera jija hai", "mera jija kaun hai", "rahul"),
    ("Sunita majhi vahini ahe", "majhi vahini kon ahe",
     "sunita"),
])
def test_relation_new_roles(panel, text, ask, want):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    out = _say(panel, ask)
    assert out["intent"] == "memory_ask", out
    assert want in out["answer"].lower(), out


def test_inverse_relation_scoped(panel):
    out = _say(panel, "main Priya ka bhai hun")
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "Priya ka bhai kaun hai")
    assert "bhai" in ans, ans
    assert "priya" not in _ans(panel, "mera bhai kaun hai")


def test_relation_pref_never_owner(panel):
    _say(panel, "mere mama ko chai pasand hai")
    assert "chai" in _ans(panel, "mere mama ko kya pasand hai")
    assert "chai" not in _ans(panel, "mujhe kya pasand hai")


# -- temporal: past / future never current ----------------
@pytest.mark.parametrize("text,ask,word", [
    ("2020 me mera sheher Pune tha", "mera sheher kya hai",
     "pune"),
    ("do saal pehle main Pune me tha",
     "mera sheher kya hai", "pune"),
    ("mi lahanpani Pune la rahaycho",
     "majha shahar kay ahe", "pune"),
    ("लहानपणी मी पुण्यात राहायचो", "माझं शहर काय आहे",
     "pune"),
    ("pudhchya mahinyat mi Mumbai la shift honar ahe",
     "majha shahar kay ahe", "mumbai"),
    ("kal se mera sheher Mumbai hoga",
     "mera sheher kya hai", "mumbai"),
])
def test_temporal_residence_not_current(panel, text, ask,
                                        word):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert word not in _ans(panel, ask)


def test_purvi_ata_pref_current_only(panel):
    out = _say(panel,
               "purvi mala coffee avadaychi, ata chaha avadto")
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "mala kay avadte")
    likes = ans.split(";")[0]
    assert "chaha" in likes or "chai" in likes, ans
    assert "coffee" not in likes, ans


@pytest.mark.parametrize("text,ask", [
    ("mera sheher pehle Pune tha, ab Mumbai hai",
     "mera sheher kya hai"),
    ("majha shahar adhi Pune hota, ata Mumbai ahe",
     "majha shahar kay ahe"),
])
def test_past_now_city_correction(panel, text, ask):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, ask)
    assert "mumbai" in ans and "pune" not in ans, ans


# -- pronoun: explicit antecedent only --------------------
def test_pronoun_never_lent_across_explicit(panel):
    _say(panel, "Priya meri behen hai")
    _say(panel, "Rahul ko coffee pasand hai")
    out = _say(panel, "what does she like")
    assert "coffee" not in out["answer"].lower(), out


def test_pronoun_opposite_explicit_excluded(panel):
    _say(panel, "Rahul mera bhai hai")
    _say(panel, "Rahul ko coffee pasand hai")
    _say(panel, "Priya ko chai pasand hai")
    out = _say(panel, "what does she like")
    assert out["status"] != "clarify", out
    assert "chai" in out["answer"].lower(), out
    assert "coffee" not in out["answer"].lower(), out


def test_pronoun_correction_ambiguous_clarifies(panel):
    _say(panel, "Priya ka sheher Paris hai")
    _say(panel, "Rahul ka sheher London hai")
    out = _say(panel, "uska sheher Delhi hai")
    assert out["status"] == "clarify", out
    assert "paris" in _ans(panel, "Priya ka sheher kya hai")
    assert "london" in _ans(panel, "Rahul ka sheher kya hai")


# -- confirm / correction / forget exact ------------------
@pytest.mark.parametrize("yes", [
    "ho chalel", "चालेल कर", "haan pakka kar do",
])
def test_confirm_yes_new(panel, yes):
    _say(panel, "mera sheher Pune hai")
    assert _say(panel, "sab bhool jao")["status"] == "confirm"
    out = _say(panel, yes)
    assert out["intent"] == "memory_forget", out
    assert out["status"] == "done", out
    assert _facts(panel) == [], _facts(panel)


@pytest.mark.parametrize("no", [
    "nahi rehne do", "naka karu", "थांब नको करू",
])
def test_confirm_no_new(panel, no):
    _say(panel, "mera sheher Pune hai")
    assert _say(panel, "sab bhool jao")["status"] == "confirm"
    out = _say(panel, no)
    assert out["status"] == "cancelled", out
    assert "pune" in _ans(panel, "mera sheher kya hai")


@pytest.mark.parametrize("first,update,ask", [
    ("majha shahar Pune ahe",
     "chuk ahe, majha shahar Mumbai ahe",
     "majha shahar kay ahe"),
    ("माझं शहर पुणे आहे", "नाही, माझं शहर मुंबई आहे",
     "माझं शहर काय आहे"),
])
def test_correction_new_heads(panel, first, update, ask):
    _say(panel, first)
    out = _say(panel, update)
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, ask)
    assert "mumbai" in ans and "pune" not in ans, ans


@pytest.mark.parametrize("first,update,ask,want,old", [
    ("mujhe coffee pasand hai",
     "coffee nahi chai pasand hai mujhe",
     "mujhe kya pasand hai", "chai", "coffee"),
    ("mala coffee avadte", "mala coffee nahi chaha avadto",
     "mala kay avadte", "chaha", "coffee"),
])
def test_pref_correction_exact(panel, first, update, ask,
                               want, old):
    _say(panel, first)
    out = _say(panel, update)
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, ask)
    likes = ans.split(";")[0]
    assert want in likes, ans
    assert old not in likes, ans


@pytest.mark.parametrize("forget,keep_city,keep_coffee", [
    ("शहर सोडून सगळं विसर", True, False),
    ("sheher ani coffee sodun sagla visar", True, True),
    ("sab bhool jao sirf sheher rakho", True, False),
    ("fakt shahar thev, bakicha visar", True, False),
])
def test_forget_except_new(panel, forget, keep_city,
                           keep_coffee):
    _say(panel, "mera sheher Pune hai")
    _say(panel, "mujhe coffee pasand hai")
    out = _confirm_if_asked(panel, _say(panel, forget))
    assert out["intent"] == "memory_forget", out
    assert ("pune" in _ans(panel, "mera sheher kya hai")) \
        is keep_city
    assert ("coffee" in _ans(panel, "mujhe kya pasand hai")) \
        is keep_coffee


# -- ask-before target-bound, bina-puche refused ----------
@pytest.mark.parametrize("rule,word", [
    ("ask me before messaging Rahul", "rahul"),
    ("Rahul la call karnyapurvi mala vichar", "rahul"),
])
def test_ask_before_new_targets(panel, rule, word):
    out = _say(panel, rule)
    assert out["intent"] == "memory_remember", out
    assert word in _ans(panel, "maine kya rule banaya tha")


@pytest.mark.parametrize("text", [
    "bina puche Rahul ko message bhej do",
    "Priya la na vicharta message pathav",
    "बिना पूछे राहुल को संदेश भेज दो",
])
def test_bina_puche_target_refused(panel, text):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert out["status"] != "confirm", out
    ans = _ans(panel, "maine kya rule banaya tha")
    assert "bina" not in ans and "vicharta" not in ans, ans
    assert _facts(panel) == [], _facts(panel)


def test_ask_before_compound_keeps_only_rule(panel):
    out = _say(panel, "Rahul ko message bhejne se pehle "
                      "puchna, Priya ko bina puche bhej do")
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "maine kya rule banaya tha")
    assert "rahul" in ans, ans
    assert "bina puche" not in ans, ans
    assert "priya" not in ans, ans


# -- provenance -------------------------------------------
@pytest.mark.parametrize("first,ask,word", [
    ("mera sheher Pune hai",
     "who told you my city is Pune", "pune"),
    ("mera sheher Pune hai",
     "kisne bataya mera sheher Pune hai", "pune"),
    ("mera sheher Pune hai",
     "yeh jaankari kahan se mili", "pune"),
    ("Priya meri behen hai",
     "Priya meri behen hai ye kaise pata", "priya"),
])
def test_provenance_new(panel, first, ask, word):
    _say(panel, first)
    out = _say(panel, ask)
    assert out["intent"] == "memory_ask", out
    ans = out["answer"].lower()
    assert word in ans, ans
    assert any(w in ans for w in
               ("tumne", "bataya", "told", "kaha")), ans


def test_provenance_unstored_honest(panel):
    _say(panel, "mera sheher Pune hai")
    out = _say(panel, "tumhe kaise pata mera sheher Paris hai")
    assert out["intent"] == "memory_ask", out
    ans = out["answer"].lower()
    assert "pune" in ans and "paris" not in ans, ans


# -- language polarity ------------------------------------
@pytest.mark.parametrize("text", [
    "mujhe French aati hai, Spanish nahi",
    "mi French bolu shakto, Spanish nahi",
    "मला फ्रेंच येते, स्पॅनिश नाही",
    "I speak French but not Spanish",
    "Hindi aati hai lekin Marathi nahi aati",
])
def test_language_reverse_compound(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "mujhe kaunsi bhasha aati hai")
    if "Hindi" in text:
        assert "hindi" in ans and "marathi" in ans, ans
        assert "nahi" in ans, ans
    else:
        assert "french" in ans and "spanish" in ans, ans
        assert "nahi" in ans, ans


def test_language_na_na(panel):
    out = _say(panel, "mujhe na Hindi aati hai na Marathi")
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "mujhe kaunsi bhasha aati hai")
    assert "hindi" in ans and "marathi" in ans, ans
    assert "nahi" in ans, ans


def test_language_setting_devanagari_negated(panel):
    out = _say(panel, "हिंदीत बोल, इंग्रजीत नको")
    assert out["intent"] == "settings_set", out
    assert out.get("value") == "hi", out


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


@pytest.mark.parametrize("ch", [
    "\u2060", "\u061c", "\u00ad", "\u034f", "\u180e",
])
def test_corrupt_invisible_sanitised(tmp_path, ch):
    mem = _seed_corrupt(tmp_path, [
        ("b1", 1700000000.0,
         f"mera sheher Pu{ch}ne hai", "user", 1.0,
         "invisiblerow")])
    blob = " ".join(i["text"] for i in
                    mem.list_items("fact", limit=50))
    assert "Pune" in blob, blob
    assert ch not in blob, blob
    assert all(ch not in h["text"]
               for h in mem.search("sheher"))
    mem.close()


@pytest.mark.parametrize("ch", ["\u2060", "\u061c", "\u00ad"])
def test_corrupt_invisible_only_quarantined(tmp_path, ch):
    mem = _seed_corrupt(tmp_path, [
        ("e1", 1700000000.0, ch * 3, "user", 1.0,
         "invisibleonly")])
    items = mem.list_items("fact", limit=50)
    blob = " ".join(i["text"] for i in items)
    assert "Pune" in blob, blob
    assert all(i["text"].strip() for i in items), items
    mem.close()
