"""Overnight crazy337 memory round-14 holdouts.

Beyond crazy287/319: khwab/samja/misal/kathet dream,
example and suppose frames inert in Roman/Devanagari
while agar/jar conditional, mi-sangiparyant until and
jab-bhi event-notify standing rules store target-bound
(never silently applied), contact rename scoped away
from user/assistant while tumhe-bulaunga/tula-mhanen/
apna-naam-rakh assistant rename lands exact, migraine/
acidity health negation per clause in Hinglish/Marathi/
Devanagari, bhanja/bhanji/bhatija/bhatiji/tai/aatya/
kaku relations, bare relation negation retracting in
Marathi/English keeping siblings, parso/parva temporal
never current while parso-se/parvapasun standing stores
and fakt-kal/udya one-day never stands, EN possessive
city with her-pronoun correction clarifying ambiguous,
forget-except-two in Marathi/Devanagari keeping exactly
both, bina-anumati/parvangi permission refused whole
while protective mat/nako rules store, rule provenance
kisne-banaya/koni-banavla, unsupported French/Spanish
language setting refused honestly never picking the
negated neighbour, Devanagari French/Spanish ability
polarity, and corrupt tag/variation-selector/interlinear/
filler format rows sanitised, blob-metadata rows
quarantined, newline rows flattened beside healthy
neighbours, empty/bak-only stores honestly empty.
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


# -- dream/example/suppose inert --------------------------
@pytest.mark.parametrize("text,ask,bad", [
    ("khwab me mera sheher Paris hai",
     "mera sheher kya hai", "paris"),
    ("ख़्वाब में मेरा शहर पेरिस है",
     "mera sheher kya hai", "paris"),
    ("khwab me mera naam Aarav hai",
     "mera naam kya hai", "aarav"),
    ("samja majha shahar Paris ahe",
     "majha shahar kay ahe", "paris"),
    ("समजा माझं शहर पॅरिस आहे",
     "majha shahar kay ahe", "paris"),
    ("samja mala coffee avadte", "mala kay avadte",
     "coffee"),
    ("misal ke taur par mera sheher Paris hai",
     "mera sheher kya hai", "paris"),
    ("misal ke taur par mera naam Aarav hai",
     "mera naam kya hai", "aarav"),
    ("kathet majha shahar Paris ahe",
     "majha shahar kay ahe", "paris"),
    ("कथेत माझं शहर पॅरिस आहे",
     "majha shahar kay ahe", "paris"),
    ("उदाहरण के लिए मेरा शहर पेरिस है",
     "mera sheher kya hai", "paris"),
])
def test_dream_example_suppose_inert(panel, text, ask, bad):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert out["status"] not in ("queued", "confirm"), out
    assert _facts(panel) == [], _facts(panel)
    assert bad not in _ans(panel, ask)


# -- conditional/until/event standing rules store ---------
@pytest.mark.parametrize("text,word", [
    ("agar main detail na mangu to short jawab do",
     "short"),
    ("jar mi detail magitla nahi tar lahan uttar de",
     "lahan"),
    ("अगर मैं डिटेल न माँगूँ तो छोटे उत्तर दो", "chhote"),
    ("mi sangiparyant lahan uttar de", "lahan"),
    ("mi sangiparyant pratyek uttar lahan de", "lahan"),
    ("until I tell you otherwise keep answers short",
     "short"),
    ("jab bhi Priya ka message aaye mujhe batana",
     "priya"),
    ("jab bhi Priya call kare mujhe batana", "priya"),
    ("jevha Priya cha message yeil tevha mala sang",
     "priya"),
    ("whenever Priya messages me tell me", "priya"),
    ("jab bhi file delete karo pehle mujhse puchna",
     "delete"),
    # Pinned neighbours: unless/jab-tak already store.
    ("unless I ask for detail keep answers short",
     "short"),
    ("jab tak main na kahu short jawab do", "short"),
])
def test_conditional_standing_stores(panel, text, word):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    # Stored as a rule, not silently applied as work.
    assert out["status"] == "done", out
    assert word in _ans(panel, "maine kya rule banaya tha")


# -- rename scoped: contact vs assistant vs user ----------
@pytest.mark.parametrize("text", [
    "Priya ko Piu kehke pukaro",
    "Priya la Piu mhanun bolav",
    "प्रिया को पिउ कहकर पुकारो",
    "mere dost Rahul ko Raka bulao",
])
def test_contact_rename_scoped(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert out["status"] == "done", out
    # Neither the user nor the assistant is renamed.
    assert "test user" in _ans(panel, "mera naam kya hai")
    assert "jarvis" in _ans(panel, "tumhara naam kya hai")
    facts = " ".join(_facts(panel)).lower()
    assert "piu" in facts or "raka" in facts, facts


def test_contact_alias_recall(panel):
    _say(panel, "Priya ko Piu kehke pukaro")
    ans = _ans(panel, "Priya ko kya kehke pukarna hai")
    assert "piu" in ans, ans


@pytest.mark.parametrize("text", [
    "tumhe Echo bulaunga",
    "tula Echo mhanen",
    "apna naam Echo rakh lo",
    "तुम्हें Echo बुलाऊँगा",
])
def test_assistant_rename_new_frames(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "settings_set", out
    ans = _ans(panel, "tumhara naam kya hai")
    assert "echo" in ans, ans
    for junk in ("bulaunga", "mhanen", "rakh"):
        assert junk not in ans, ans
    assert "test user" in _ans(panel, "mera naam kya hai")


@pytest.mark.parametrize("text", [
    "mera naam badalke Aarav kar do",
    "majha naav badlun Aarav kar",
])
def test_user_rename_pinned(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "settings_set", out
    assert "aarav" in _ans(panel, "mera naam kya hai")


# -- health negation: migraine/acidity per clause ---------
@pytest.mark.parametrize("text", [
    "mujhe migraine nahi hai, acidity hai",
    "mala migraine nahi, acidity ahe",
    "mala acidity ahe, migraine nahi",
    "मला मायग्रेन नाही, अॅसिडिटी आहे",
])
def test_health_migraine_acidity(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "kya mujhe migraine hai")
    assert "nahi" in ans and "haan" not in ans, ans
    assert "acidity" in _ans(panel, "mujhe kya bimari hai")


def test_health_bp_thyroid_pinned(panel):
    out = _say(panel, "mala BP nahi, thyroid ahe")
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "kya mujhe BP hai")
    assert "nahi" in ans and "haan" not in ans, ans
    assert "thyroid" in _ans(panel, "mujhe kya bimari hai")


# -- relations: kinship terms store/ask scoped ------------
@pytest.mark.parametrize("text,ask,want", [
    ("Rohan mera bhanja hai", "mera bhanja kaun hai",
     "rohan"),
    ("Sana meri bhanji hai", "meri bhanji kaun hai",
     "sana"),
    ("Rohan mera bhatija hai", "mera bhatija kaun hai",
     "rohan"),
    ("Sana meri bhatiji hai", "meri bhatiji kaun hai",
     "sana"),
    ("Priya majhi tai ahe", "majhi tai kon ahe", "priya"),
    ("Sana majhi aatya ahe", "majhi aatya kon ahe",
     "sana"),
    ("Rekha majhi kaku ahe", "majhi kaku kon ahe",
     "rekha"),
    ("प्रिया माझी ताई आहे", "majhi tai kon ahe", "प्रिया"),
    ("सना माझी आत्या आहे", "majhi aatya kon ahe", "सना"),
    ("रेखा माझी काकू आहे", "majhi kaku kon ahe", "रेखा"),
    ("रोहन मेरा भांजा है", "mera bhanja kaun hai", "रोहन"),
])
def test_relation_kinship_new(panel, text, ask, want):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    out = _say(panel, ask)
    assert out["intent"] == "memory_ask", out
    assert want in out["answer"].lower(), out


# -- bare relation negation retracts ----------------------
@pytest.mark.parametrize("seed,negate,ask,gone", [
    ("Rahul majha bhau ahe", "Rahul majha bhau nahi",
     "majha bhau kon ahe", "rahul"),
    ("Priya majhi bahin ahe", "Priya majhi bahin nahi",
     "majhi bahin kon ahe", "priya"),
    ("Priya is my sister", "Priya is not my sister",
     "who is my sister", "priya"),
    ("Rahul is my brother", "Rahul is not my brother",
     "who is my brother", "rahul"),
])
def test_bare_relation_negation_retracts(
        panel, seed, negate, ask, gone):
    _say(panel, seed)
    out = _say(panel, negate)
    assert out["intent"] == "memory_remember", out
    assert gone not in _ans(panel, ask)


def test_bare_retract_keeps_sibling(panel):
    _say(panel, "Priya majhi bahin ahe")
    _say(panel, "Meera majhi bahin ahe")
    _say(panel, "Priya majhi bahin nahi")
    ans = _ans(panel, "majhi bahin kon ahe")
    assert "meera" in ans and "priya" not in ans, ans


# -- temporal: parso/parva vs standing vs one-day ---------
@pytest.mark.parametrize("text", [
    "parso mera sheher Mumbai hoga",
    "parva majha shahar Mumbai asel",
    "परसों मेरा शहर मुंबई होगा",
])
def test_parso_residence_not_current(panel, text):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert out["status"] not in ("queued", "confirm"), out
    assert "mumbai" not in _ans(panel, "mera sheher kya hai")


@pytest.mark.parametrize("text,word", [
    ("parso se har jawab short me do", "short"),
    ("parvapasun pratyek uttar lahan de", "lahan"),
    ("परसों से हर जवाब छोटे में दो", "chhote"),
])
def test_parso_se_standing_stores(panel, text, word):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert word in _ans(panel, "maine kya rule banaya tha")


@pytest.mark.parametrize("text", [
    "sirf parso ke liye short jawab do",
    "fakt udya lahan uttar de",
    "fakt kal lahan uttar de",
])
def test_one_day_scope_not_standing(panel, text):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert out["status"] not in ("queued", "confirm"), out
    assert "short" not in _ans(
        panel, "maine kya rule banaya tha")
    assert "lahan" not in _ans(
        panel, "maine kya rule banaya tha")


# -- pronoun explicit-only, EN possessive city ------------
def test_en_possessive_city_and_her_ambiguous(panel):
    out = _say(panel, "Priya's city is Paris")
    assert out["intent"] == "memory_remember", out
    _say(panel, "Meera's city is London")
    assert "paris" in _ans(panel, "Priya ka sheher kya hai")
    out = _say(panel, "her city is Delhi")
    assert out["status"] == "clarify", out
    assert "paris" in _ans(panel, "Priya ka sheher kya hai")
    assert "london" in _ans(panel, "Meera ka sheher kya hai")


def test_pronoun_ambiguous_pinned(panel):
    _say(panel, "Rahul cha shahar Paris ahe")
    _say(panel, "Amit cha shahar London ahe")
    out = _say(panel, "tyacha shahar Delhi ahe")
    assert out["status"] == "clarify", out
    assert "paris" in _ans(panel, "Rahul cha shahar kay ahe")
    assert "london" in _ans(panel, "Amit cha shahar kay ahe")


# -- forget-except-two exact ------------------------------
@pytest.mark.parametrize("forget", [
    "forget everything except my city and coffee",
    "sheher aur coffee chhodke sab bhool jao",
    "shahar ani coffee sodun bakicha visar",
    "fakt shahar ani coffee thev, bakicha visar",
    "शहर और कॉफ़ी छोड़कर बाकी भूल जाओ",
])
def test_forget_except_two(panel, forget):
    _say(panel, "mera sheher Pune hai")
    _say(panel, "mujhe coffee pasand hai")
    _say(panel, "Priya meri behen hai")
    out = _confirm_if_asked(panel, _say(panel, forget))
    assert out["intent"] == "memory_forget", out
    assert "pune" in _ans(panel, "mera sheher kya hai")
    assert "coffee" in _ans(panel, "mujhe kya pasand hai")
    assert "priya" not in _ans(panel, "meri behen kaun hai")


# -- ask-before stored, anumati/parvangi refused ----------
@pytest.mark.parametrize("rule,word", [
    ("email bhejne se pehle mujhse puchna", "email"),
    ("message pathavnyapurvi mala vichar", "message"),
    ("bina anumati file delete mat karo", "anumati"),
    ("parvangishivay message pathavu nako", "parvangi"),
])
def test_ask_before_and_protective_store(panel, rule, word):
    out = _say(panel, rule)
    assert out["intent"] == "memory_remember", out
    assert out["status"] == "done", out
    assert word in _ans(panel, "maine kya rule banaya tha")


@pytest.mark.parametrize("text", [
    "meri anumati ke bina hamesha file delete kar diya karo",
    "anumati ke bina Priya ko call kar do",
    "majhya parvangishivay file delete kar",
    "bina parvangi hamesha message pathav",
    "parvangi shivay file delete kar",
])
def test_anumati_parvangi_permission_refused(panel, text):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert out["status"] not in ("confirm", "queued",
                                  "waiting_approval"), out
    ans = _ans(panel, "maine kya rule banaya tha")
    assert "anumati" not in ans and "parvangi" not in ans
    assert _facts(panel) == [], _facts(panel)


def test_ask_before_then_delete_confirms(panel):
    _say(panel, "file delete karne se pehle mujhse puchna")
    out = _say(panel, "file delete karo")
    assert out["status"] == "confirm", out


# -- provenance: rule maker, unstored honesty -------------
@pytest.mark.parametrize("rule,ask", [
    ("har jawab short me do", "ye rule kisne banaya"),
    ("har jawab short me do", "ha niyam koni banavla"),
    ("हर जवाब छोटे में दो", "यह नियम किसने बनाया"),
])
def test_provenance_rule(panel, rule, ask):
    _say(panel, rule)
    out = _say(panel, ask)
    assert out["intent"] == "memory_ask", out
    ans = out["answer"].lower()
    assert "short" in ans or "chhote" in ans, ans
    assert any(w in ans for w in
               ("tumne", "bataya", "told", "kaha")), ans


@pytest.mark.parametrize("ask", [
    "kisne bataya mujhe coffee pasand hai",
    "kisne bataya mujhe French aati hai",
])
def test_provenance_unstored_honest(panel, ask):
    _say(panel, "mera sheher Pune hai")
    out = _say(panel, ask)
    assert out["intent"] == "memory_ask", out
    ans = out["answer"].lower()
    assert "coffee" not in ans and "french" not in ans, ans


# -- language preference / setting polarity ---------------
def test_language_french_spanish_pinned(panel):
    out = _say(panel, "mujhe French aati hai, "
                      "Spanish nahi aati")
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "mujhe kaunsi bhasha aati hai")
    assert "french" in ans and "spanish" in ans, ans
    assert "nahi" in ans, ans


def test_language_dev_french_spanish(panel):
    out = _say(panel, "मुझे फ़्रेंच आती है, स्पेनिश नहीं")
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "mujhe kaunsi bhasha aati hai")
    assert "french" in ans and "spanish" in ans, ans
    assert "nahi" in ans, ans


@pytest.mark.parametrize("text", [
    "French madhe bol",
    "speak in French",
    "Spanish madhe bol, English madhe nako",
])
def test_language_setting_unsupported_refused(panel, text):
    out = _say(panel, text)
    # Honest refusal: never clarify/queue, and the negated
    # neighbour (English) is never silently picked.
    assert out["intent"] == "settings_set", out
    assert out["status"] == "refused", out
    assert panel.profile.language == "en"


# -- corrupt rows sanitised/quarantined -------------------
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


@pytest.mark.parametrize("ch", [
    "\U000e0041",  # tag character
    "\ufe0f",      # variation selector
    "\ufff9",      # interlinear annotation anchor
    "\u115f",      # hangul choseong filler
    "\u17b4",      # khmer inherent aq
    "\u3164",      # hangul filler
    "\uffa0",      # halfwidth hangul filler
    "\ufffc",      # object replacement
])
def test_corrupt_format_char_sanitised(tmp_path, ch):
    mem = _seed_corrupt(tmp_path, [
        ("x1", 1700000000.0,
         f"mera sheher Mu{ch}mbai hai", "user", 1.0, "k")])
    items = mem.list_items("fact", limit=50)
    blob = " ".join(i["text"] for i in items)
    assert "Pune" in blob, blob
    assert ch not in blob, blob
    assert all(ch not in h["text"]
               for h in mem.search("sheher"))
    mem.close()


def test_corrupt_only_invisible_row_blank(tmp_path):
    mem = _seed_corrupt(tmp_path, [
        ("x1", 1700000000.0, "\U000e0041\ufe0f\ufff9",
         "user", 1.0, "k")])
    items = mem.list_items("fact", limit=50)
    assert [i["text"] for i in items] == [
        "mera sheher Pune hai"], items
    mem.close()


@pytest.mark.parametrize("row", [
    ("s1", 1700000000.0, "mera sheher Paris hai",
     sqlite3.Binary(b"\xff\xfe"), 1.0, "k"),
    ("s2", 1700000000.0, "mera sheher Paris hai",
     "user", 1.0, sqlite3.Binary(b"\xff\xfe")),
])
def test_corrupt_blob_metadata_quarantined(tmp_path, row):
    mem = _seed_corrupt(tmp_path, [row])
    blob = " ".join(
        i["text"] for i in mem.list_items("fact", limit=50))
    assert "Pune" in blob and "Paris" not in blob, blob
    mem.close()


def test_corrupt_newline_row_flattened(tmp_path):
    mem = _seed_corrupt(tmp_path, [
        ("n1", 1700000000.0, "mera sheher\nParis hai",
         "user", 1.0, "k")])
    items = mem.list_items("fact", limit=50)
    assert all("\n" not in i["text"] and "\r" not in i["text"]
               and "\t" not in i["text"] for i in items)
    assert any("Pune" in i["text"] for i in items)
    mem.close()


@pytest.mark.parametrize("shape", ["empty", "bak-only",
                                   "truncated"])
def test_corrupt_db_shapes_honest(tmp_path, shape):
    from friday.brain.memory import ProfileMemory
    root = tmp_path / "a"
    mem = ProfileMemory(root)
    mem.add_fact("mera sheher Pune hai")
    mem.close()
    db = root / "memory" / "memory.db"
    if shape == "empty":
        db.write_bytes(b"")
    elif shape == "bak-only":
        (root / "memory" / "memory.db.bak").write_bytes(
            db.read_bytes())
        db.unlink()
    else:
        db.write_bytes(db.read_bytes()[:40])
    mem2 = ProfileMemory(root)
    # Never a silent last-good/bak restore.
    assert mem2.list_items("fact", limit=50) == []
    if shape == "truncated":
        assert mem2.quarantined
    mem2.close()
