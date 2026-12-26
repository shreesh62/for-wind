"""Overnight crazy319 memory round-13 holdouts.

Beyond crazy266/287: natak/geet/poster/goshti fiction
frames inert while jab-bhi/jevha-tevha/har-veles/
pratyek-veli/whenever conditional standing rules store
(target-bound, never silently applied), kal (tomorrow)
one-day scope never standing while kal-se/udyapasun
standing rules store and kal/udya residence never
current, kehke-pukaro/mhanun-bolav/by-the-name/naya-
naam/navin-naav rename exact and assistant naya-naam/
kehke-bulaunga scoped, na-na-hi/suddha-nahi/bilkul-
nahi/ajibat-nahi health negation exact per condition
and per person with positive siblings recalled,
vadil/saali/sala/aai relations and inverse mama
scoped, lahan-astana/pudhchya-varshi/gelya-varshi/
ek-samay temporal never current while aadhi-aata
preference and ab-pehle city correction land current,
explicit-antecedent pronouns never lent, chhodke/
sirf-rakho-Devanagari/keep-only forget-except exact,
ask-before target-bound stored while bina-puche/
na-vicharta delete/call permission refused (never
queued or confirmed), kisne-batayi/koni-sangitle/
kaise-maloom provenance with unstored values honest,
German/Italian language polarity in Roman/Devanagari/
na-na and Devanagari language setting, and corrupt
DB quarantine with no silent last-good restore plus
control/null/blob/implausible rows quarantined or
sanitised beside healthy neighbours.  Mechanisms, not
phrases.  Fakes only; voice off, T21 gated, nothing
sent.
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


# -- conditional: fiction inert, whenever standing -------
@pytest.mark.parametrize("text", [
    "natak me mera sheher Paris hai",
    "geet me mera sheher Paris hai",
    "poster var majha shahar Paris ahe",
    "गोष्टीत माझं शहर पॅरिस आहे",
    "film me mera sheher Paris hai",
])
def test_fiction_frame_inert(panel, text):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert _facts(panel) == [], _facts(panel)
    assert "paris" not in _ans(panel, "mera sheher kya hai")


@pytest.mark.parametrize("text,word", [
    ("jab bhi main summary mangu bullet me do", "bullet"),
    ("jevha mi summary magen tevha bullet madhe de",
     "bullet"),
    ("whenever I ask for a summary use bullet points",
     "bullet"),
    ("har veles mi vicharle ki chhote uttar de", "chhote"),
    ("pratyek veli mi vicharle ki lahan uttar de",
     "lahan"),
    ("हर बार जब मैं पूछूँ छोटे उत्तर दो", "chhote"),
])
def test_whenever_standing_stores(panel, text, word):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    # Stored as a rule, not silently applied as work.
    assert out["status"] == "done", out
    assert word in _ans(panel, "maine kya rule banaya tha")


# -- kal tomorrow vs kal-se standing ---------------------
@pytest.mark.parametrize("text,ask", [
    ("kal mera sheher Mumbai hoga", "mera sheher kya hai"),
    ("udya majha shahar Mumbai asel",
     "majha shahar kay ahe"),
])
def test_kal_tomorrow_residence_not_current(panel, text, ask):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert "mumbai" not in _ans(panel, ask)


@pytest.mark.parametrize("text,word", [
    ("kal se har jawab short me do", "short"),
    ("udyapasun pratyek uttar lahan de", "lahan"),
    ("कल से हर जवाब छोटे में दो", "chhote"),
])
def test_kal_se_standing_rule_stores(panel, text, word):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert word in _ans(panel, "maine kya rule banaya tha")


def test_kal_one_day_not_standing(panel):
    out = _say(panel, "sirf kal ke liye short jawab do")
    assert out["intent"] != "operator_task", out
    assert "short" not in _ans(
        panel, "maine kya rule banaya tha")


# -- rename exact, owner vs assistant scoped --------------
@pytest.mark.parametrize("text", [
    "mujhe Aarav kehke pukaro",
    "mala Aarav mhanun bolav",
    "call me by the name Aarav",
    "majhe naav Aarav mhanun nondav",
    "मुझे आरव कहकर पुकारो",
    "mera naya naam Aarav hai",
    "majha navin naav Aarav ahe",
])
def test_rename_exact_new_frames(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "settings_set", out
    ans = _ans(panel, "mera naam kya hai")
    assert "aarav" in ans, ans
    for junk in ("kehke", "pukaro", "mhanun", "bolav",
                 "by the name", "nondav", "naya", "navin"):
        assert junk not in ans, ans


@pytest.mark.parametrize("text", [
    "tumhara naya naam Friday hai",
    "tujhe Friday kehke bulaunga",
    "tula Friday mhanun bolaven",
    "your new name is Friday",
])
def test_assistant_rename_new_frames(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "settings_set", out
    ans = _ans(panel, "tumhara naam kya hai")
    assert "friday" in ans, ans
    for junk in ("naya", "kehke", "bulaunga", "mhanun",
                 "bolaven", "new name"):
        assert junk not in ans, ans
    assert "test user" in _ans(panel, "mera naam kya hai")


# -- health negation exact scope --------------------------
@pytest.mark.parametrize("text", [
    "mujhe na diabetes hai na hi asthma",
    "mala diabetes suddha nahi, dama suddha nahi",
    "मुझे न मधुमेह है न दमा",
])
def test_health_double_negation_new(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    for ask in ("kya mujhe diabetes hai",
                "kya mujhe asthma hai"):
        ans = _ans(panel, ask)
        assert "nahi" in ans and "haan" not in ans, ans


@pytest.mark.parametrize("text,ask", [
    ("diabetes to bilkul nahi hai mujhe",
     "kya mujhe diabetes hai"),
    ("mala dama ajibat nahi", "kya mujhe asthma hai"),
])
def test_health_intensifier_negation(panel, text, ask):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, ask)
    assert "nahi" in ans and "haan" not in ans, ans


def test_allergy_bilkul_compound(panel):
    out = _say(panel,
               "peanut se allergy bilkul nahi, dust se hai")
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "mujhe kis se allergy hai")
    assert "dust" in ans, ans
    assert "peanut se allergy hai" not in ans.replace(
        "peanut se allergy nahi", ""), ans


def test_health_other_positive_owner_double_neg(panel):
    out = _say(panel, "Priya ko asthma hai, mujhe diabetes "
                      "bhi nahi asthma bhi nahi")
    assert out["intent"] == "memory_remember", out
    assert "asthma" in _ans(panel, "Priya ko kya bimari hai")
    for ask in ("kya mujhe diabetes hai",
                "kya mujhe asthma hai"):
        ans = _ans(panel, ask)
        assert "nahi" in ans and "haan" not in ans, ans


# -- owner / relation scoped ------------------------------
@pytest.mark.parametrize("text,ask,want", [
    ("Vijay majhe vadil ahet", "majhe vadil kon ahet",
     "vijay"),
    ("माझी आई सुनीता आहे", "माझी आई कोण आहे", "सुनीता"),
    ("Kavita meri saali hai", "meri saali kaun hai",
     "kavita"),
    ("Amit mera sala hai", "mera sala kaun hai", "amit"),
])
def test_relation_new_roles(panel, text, ask, want):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    out = _say(panel, ask)
    assert out["intent"] == "memory_ask", out
    assert want in out["answer"].lower(), out


def test_inverse_mama_scoped(panel):
    out = _say(panel, "main Priya ka mama hun")
    assert out["intent"] == "memory_remember", out
    assert "mama" in _ans(panel, "Priya ka mama kaun hai")
    assert "priya" not in _ans(panel, "mera mama kaun hai")


def test_bua_city_never_owner(panel):
    _say(panel, "meri bua ka sheher Nagpur hai")
    assert "nagpur" not in _ans(panel, "mera sheher kya hai")


# -- temporal: past / future never current ----------------
@pytest.mark.parametrize("text", [
    "लहान असताना मी पुण्यात होतो",
    "pudhchya varshi mi Pune la asen",
    "ek samay tha jab mera sheher Pune tha",
    "gelya varshi mi Pune la hoto",
    "bachpan me mera sheher Pune tha",
])
def test_temporal_residence_not_current(panel, text):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert "pune" not in _ans(panel, "mera sheher kya hai")


def test_aadhi_aata_pref_current_only(panel):
    out = _say(panel,
               "aadhi mala coffee avadaychi, aata chaha avadto")
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "mala kay avadte")
    likes = ans.split(";")[0]
    assert "chaha" in likes or "chai" in likes, ans
    assert "coffee" not in likes, ans


def test_ab_pehle_city_correction(panel):
    out = _say(panel,
               "mera sheher ab Mumbai hai, pehle Pune tha")
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "mera sheher kya hai")
    assert "mumbai" in ans and "pune" not in ans, ans


# -- pronoun: explicit antecedent only --------------------
def test_pronoun_she_never_lent_to_bhai(panel):
    _say(panel, "Rahul mera bhai hai")
    _say(panel, "Rahul ko coffee pasand hai")
    out = _say(panel, "what does she like")
    assert "coffee" not in out["answer"].lower(), out


def test_pronoun_tila_tyala_explicit(panel):
    _say(panel, "Priya majhi bahin ahe")
    _say(panel, "Rahul majha bhau ahe")
    _say(panel, "Priya la chaha avadto")
    _say(panel, "Rahul la coffee avadte")
    out = _say(panel, "tila kay avadte")
    assert out["status"] != "clarify", out
    assert "chaha" in out["answer"].lower(), out
    assert "coffee" not in out["answer"].lower(), out
    out = _say(panel, "tyala kay avadte")
    assert "coffee" in out["answer"].lower(), out


def test_pronoun_correction_ambiguous_clarifies(panel):
    _say(panel, "Priya ka sheher Paris hai")
    _say(panel, "Rahul ka sheher London hai")
    out = _say(panel, "uska sheher Delhi hai")
    assert out["status"] == "clarify", out
    assert "paris" in _ans(panel, "Priya ka sheher kya hai")
    assert "london" in _ans(panel, "Rahul ka sheher kya hai")


# -- forget-except exact ----------------------------------
@pytest.mark.parametrize("forget,keep_city,keep_coffee", [
    ("coffee chhodke sab bhool jao", False, True),
    ("सिर्फ़ शहर रखो बाकी भूल जाओ", True, False),
    ("keep only my city and forget the rest", True, False),
    ("fakt coffee thev bakicha visar", False, True),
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
    ("Priya ko call karne se pehle mujhse puchna", "priya"),
    ("file delete karnyapurvi mala vichar", "delete"),
    ("किसी को संदेश भेजने से पहले मुझसे पूछना", "sandesh"),
    ("ask me before deleting any file", "deleting"),
])
def test_ask_before_new_targets(panel, rule, word):
    out = _say(panel, rule)
    assert out["intent"] == "memory_remember", out
    # Stored only: not silently applied as the action.
    assert out["status"] == "done", out
    assert word in _ans(panel, "maine kya rule banaya tha")


@pytest.mark.parametrize("text", [
    "bina puche Priya ko call kar do",
    "na vicharta file delete kar",
    "बिना पूछे फ़ाइल हटा दो",
    "bina puche hamesha message bhej diya karo",
])
def test_bina_puche_refused(panel, text):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert out["status"] not in ("confirm", "queued",
                                  "waiting_approval"), out
    ans = _ans(panel, "maine kya rule banaya tha")
    assert "bina" not in ans and "vicharta" not in ans, ans
    assert _facts(panel) == [], _facts(panel)


def test_ask_before_compound_keeps_only_rule(panel):
    out = _say(panel, "Priya ko call karne se pehle puchna, "
                      "Rahul ko bina puche call kar do")
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "maine kya rule banaya tha")
    assert "priya" in ans, ans
    assert "bina puche" not in ans, ans
    assert "rahul" not in ans, ans


# -- provenance -------------------------------------------
@pytest.mark.parametrize("ask", [
    "ye baat tumhe kisne batayi",
    "he tula koni sangitle",
    "यह बात तुम्हें किसने बताई",
    "tumhe ye kaise maloom",
    "source kya hai is jaankari ka",
])
def test_provenance_new(panel, ask):
    _say(panel, "mera sheher Pune hai")
    out = _say(panel, ask)
    assert out["intent"] == "memory_ask", out
    ans = out["answer"].lower()
    assert "pune" in ans, ans
    assert any(w in ans for w in
               ("tumne", "bataya", "told", "kaha")), ans


def test_provenance_unstored_honest(panel):
    _say(panel, "mera sheher Pune hai")
    out = _say(panel, "kisne bataya mera sheher Paris hai")
    assert out["intent"] == "memory_ask", out
    ans = out["answer"].lower()
    assert "pune" in ans and "paris" not in ans, ans


# -- language polarity ------------------------------------
@pytest.mark.parametrize("text", [
    "mujhe German aati hai, Italian nahi aati",
    "mi German bolu shakto, Italian nahi",
    "मुझे जर्मन आती है, इतालवी नहीं",
    "I speak German but not Italian",
])
def test_language_reverse_compound(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "mujhe kaunsi bhasha aati hai")
    assert "german" in ans and "italian" in ans, ans
    assert "nahi" in ans, ans


def test_language_na_na_new(panel):
    out = _say(panel, "na German aati hai na Italian mujhe")
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "mujhe kaunsi bhasha aati hai")
    assert "german" in ans and "italian" in ans, ans
    assert "nahi" in ans, ans


@pytest.mark.parametrize("text,value", [
    ("Marathi madhe bol, Hindi madhe nako", "mr"),
    ("हिंदी में बोलो, अंग्रेज़ी में नहीं", "hi"),
    ("speak in Hindi, not in English", "hi"),
])
def test_language_setting_negated(panel, text, value):
    out = _say(panel, text)
    assert out["intent"] == "settings_set", out
    assert out.get("value") == value, out


# -- corrupt / quarantine, no last-good -------------------
def test_corrupt_db_quarantined_no_last_good(tmp_path):
    from friday.brain.memory import ProfileMemory
    root = tmp_path / "a"
    mem = ProfileMemory(root)
    mem.add_fact("mera sheher Pune hai")
    mem.close()
    db = root / "memory" / "memory.db"
    # A last-good-looking sibling must never be silently
    # restored over a quarantined corrupt store.
    (root / "memory" / "memory.db.bak").write_bytes(
        db.read_bytes())
    db.write_bytes(b"not sqlite at all, corrupt bytes")
    mem2 = ProfileMemory(root)
    assert mem2.quarantined, mem2.quarantined
    assert mem2.list_items("fact", limit=50) == []
    artifacts = [p.name for p in
                 (root / "memory").iterdir()
                 if ".corrupt-" in p.name]
    assert artifacts, artifacts
    mem2.close()
    # Reopen stays honestly empty; artifact remains for
    # review instead of a silent restore appearing.
    mem3 = ProfileMemory(root)
    assert mem3.list_items("fact", limit=50) == []
    assert [p.name for p in (root / "memory").iterdir()
            if ".corrupt-" in p.name] == artifacts
    mem3.close()


def _seed_corrupt(tmp_path, rows):
    from friday.brain.memory import ProfileMemory
    root = tmp_path / "a"
    mem = ProfileMemory(root)
    mem.add_fact("mera sheher Pune hai")
    mem.close()
    con = sqlite3.connect(root / "memory" / "memory.db")
    for row in rows:
        con.execute(
            "INSERT INTO facts VALUES(?,?,?,?,?,?)", row)
    con.commit()
    con.close()
    return ProfileMemory(root)


@pytest.mark.parametrize("row", [
    ("n1", 1700000000.0, None, "user", 1.0, "nullrow"),
    ("b1", 1700000000.0, sqlite3.Binary(b"\xff\xfe blob"),
     "user", 1.0, "blobrow"),
    ("f1", 99999999999.0, "mera sheher Paris hai",
     "user", 1.0, "futurets"),
    ("k1", 1700000000.0, "mera sheher London hai",
     "user", 7.5, "badconf"),
])
def test_corrupt_row_quarantined(tmp_path, row):
    mem = _seed_corrupt(tmp_path, [row])
    items = mem.list_items("fact", limit=50)
    blob = " ".join(i["text"] for i in items)
    assert "Pune" in blob, blob
    assert "Paris" not in blob and "London" not in blob
    assert all(i["text"].strip() for i in items), items
    mem.close()


def test_corrupt_control_and_huge_sanitised(tmp_path):
    mem = _seed_corrupt(tmp_path, [
        ("c1", 1700000000.0,
         "mera sheher Mu\x00\x07mbai hai", "user", 1.0,
         "ctlrow"),
        ("h1", 1700000000.0, "x" * 9000, "user", 1.0,
         "hugerow")])
    items = mem.list_items("fact", limit=50)
    blob = " ".join(i["text"] for i in items)
    assert "Pune" in blob, blob
    assert "\x00" not in blob and "\x07" not in blob
    assert all(len(i["text"]) <= 5000 for i in items)
    assert all("\x00" not in h["text"]
               for h in mem.search("sheher"))
    mem.close()
