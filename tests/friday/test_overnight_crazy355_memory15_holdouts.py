"""Overnight crazy355 memory round-15 holdouts.

Beyond crazy319/337: katha/swapnat/natkat/ganyat/
chitrapatat/dialogue fiction, dharun/samajun suppose,
kalpanet and for-example/e.g./hypothetically frames
inert in Roman/Devanagari while mi-sangitle-nahi-tar
unless, nakar/sangeparyant until, jar-tar and jab-bhi
Devanagari event standing rules store target-bound
(never silently applied), topan-naav contact/user
nickname scoped away from identity while tujhe-naav-
thev assistant rename lands exact, English do-not-have
and no-but health negation per clause, ajoba/panjoba/
mehvna/aunt/uncle/cousin kinship with bare negation
retracting any relation keeping siblings, next/last
month-week-year temporal never current while agle/
pudhchya-se standing stores and fakt-aaj/only-tomorrow
never stands, explicit pronoun antecedents pinned,
forget-except sister/brother across behen/bahin/bhai
synonyms exact, bina-bataye/na-sangta/na-vicharta
permission refused whole while protective mat/nako/
parvangi rules store, who-told-you/kuthun-kalale/source
provenance citing the stored fact, Korean/Japanese
language polarity in Marathi yet-nahi and Devanagari
with unsupported setting refused, and corrupt unicode
space/line-separator/C1 rows flattened plus empty
id/source/norm metadata rows quarantined beside healthy
neighbours.  Mechanisms, not phrases.  Fakes only;
voice off, T21 gated, nothing sent.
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


# -- fiction/example/suppose inert ------------------------
@pytest.mark.parametrize("text,ask,bad", [
    ("katha madhe majha shahar Paris ahe",
     "majha shahar kay ahe", "paris"),
    ("swapnat majha shahar Paris ahe",
     "majha shahar kay ahe", "paris"),
    ("natkat majha shahar Paris ahe",
     "majha shahar kay ahe", "paris"),
    ("ganyat majha shahar Paris ahe",
     "majha shahar kay ahe", "paris"),
    ("chitrapatat majha shahar Paris ahe",
     "majha shahar kay ahe", "paris"),
    ("dialogue madhe majha shahar Paris ahe",
     "majha shahar kay ahe", "paris"),
    ("movie ke dialogue me mera sheher Paris hai",
     "mera sheher kya hai", "paris"),
    ("dharun chal majha shahar Paris ahe",
     "majha shahar kay ahe", "paris"),
    ("dharun ghya majha shahar Paris ahe",
     "majha shahar kay ahe", "paris"),
    ("samajun chal majha shahar Paris ahe",
     "majha shahar kay ahe", "paris"),
    ("kalpanet majha shahar Paris ahe",
     "majha shahar kay ahe", "paris"),
    ("for example my city is Paris",
     "mera sheher kya hai", "paris"),
    ("e.g. my city is Paris", "mera sheher kya hai",
     "paris"),
    ("hypothetically my city is Paris",
     "mera sheher kya hai", "paris"),
    ("उदाहरणार्थ माझं शहर पॅरिस आहे",
     "majha shahar kay ahe", "paris"),
    ("कल्पनेत माझं शहर पॅरिस आहे",
     "majha shahar kay ahe", "paris"),
])
def test_fiction_example_suppose_inert(panel, text, ask, bad):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert out["status"] not in ("queued", "confirm",
                                  "no_model"), out
    assert _facts(panel) == [], _facts(panel)
    assert bad not in _ans(panel, ask)


# -- unless/until/event standing rules store --------------
@pytest.mark.parametrize("text,word", [
    ("mi sangitle nahi tar lahan uttar de", "lahan"),
    ("mi vicharle nahi tar lahan uttar de", "lahan"),
    ("mi sangitle nahi tar file delete karu nako",
     "delete"),
    ("mi nakar deiparyant lahan uttar de", "lahan"),
    ("मी सांगेपर्यंत लहान उत्तर दे", "lahan"),
    ("jar Priya cha message ala tar mala sang", "priya"),
    ("jar Priya ne call kela tar mala sang", "priya"),
    ("जब भी प्रिया का संदेश आए मुझे बताना", "sandesh"),
    ("जब भी राहुल कॉल करे मुझे बताना", "call"),
    ("जेव्हा प्रियाचा संदेश येईल तेव्हा मला सांग",
     "priya"),
])
def test_unless_until_event_standing(panel, text, word):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert out["status"] == "done", out
    assert word in _ans(panel, "maine kya rule banaya tha")


# -- rename scoped: topan nickname vs assistant -----------
@pytest.mark.parametrize("text", [
    "Priya che topan naav Piu ahe",
    "प्रियाचं टोपण नाव पिउ आहे",
])
def test_contact_topan_scoped(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert out["status"] == "done", out
    assert "test user" in _ans(panel, "mera naam kya hai")
    assert "jarvis" in _ans(panel, "tumhara naam kya hai")
    assert "piu" in _ans(
        panel, "Priya ko kya kehke pukarna hai")


def test_user_topan_not_identity(panel):
    out = _say(panel, "majhe topan naav Aarav ahe")
    assert out["intent"] == "memory_remember", out
    assert "test user" in _ans(panel, "mera naam kya hai")
    assert "aarav" in _ans(
        panel, "majha topan naav kay ahe")


@pytest.mark.parametrize("text,name", [
    ("tujhe naav Echo thev", "echo"),
    ("tujhe naav Friday thev", "friday"),
    ("तुमचं नाव Echo ठेवा", "echo"),
])
def test_assistant_naav_thev(panel, text, name):
    out = _say(panel, text)
    assert out["intent"] == "settings_set", out
    ans = _ans(panel, "tumhara naam kya hai")
    assert name in ans, ans
    assert "thev" not in ans and "naav" not in ans, ans
    assert "test user" in _ans(panel, "mera naam kya hai")


# -- health negation: English frames per clause -----------
@pytest.mark.parametrize("text", [
    "I do not have diabetes but I have asthma",
    "I don't have diabetes, I have asthma",
    "no diabetes but asthma hai mujhe",
])
def test_health_english_negation(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert out["status"] == "done", out
    ans = _ans(panel, "kya mujhe diabetes hai")
    assert "nahi" in ans and "haan" not in ans, ans
    assert "asthma" in _ans(panel, "mujhe kya bimari hai")


def test_health_allergy_negation_pinned(panel):
    out = _say(panel,
               "mujhe peanut se allergy nahi hai, "
               "dust se hai")
    assert out["intent"] == "memory_remember", out
    ans = _ans(panel, "mujhe kis se allergy hai")
    assert "dust" in ans, ans


# -- relations: wider kinship store/ask scoped ------------
@pytest.mark.parametrize("text,ask,want", [
    ("Ram majhe ajoba ahet", "majhe ajoba kon ahet",
     "ram"),
    ("राम माझे आजोबा आहेत", "majhe ajoba kon ahet",
     "राम"),
    ("Ram majhe panjoba ahet", "majhe panjoba kon ahet",
     "ram"),
    ("Amit majha mehvna ahe", "majha mehvna kon ahe",
     "amit"),
    ("Sita majhi mavshi ahe", "majhi mavshi kon ahe",
     "sita"),
    ("Rekha is my aunt", "who is my aunt", "rekha"),
    ("Vijay is my uncle", "who is my uncle", "vijay"),
    ("Rahul is my cousin", "who is my cousin", "rahul"),
])
def test_relation_wider_kinship(panel, text, ask, want):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    out = _say(panel, ask)
    assert out["intent"] == "memory_ask", out
    assert want in out["answer"].lower(), out


# -- bare relation negation retracts any relation ---------
@pytest.mark.parametrize("seed,negate,ask,gone", [
    ("Rahul is my cousin", "Rahul is not my cousin",
     "who is my cousin", "rahul"),
    ("Rekha is my aunt", "Rekha is not my aunt",
     "who is my aunt", "rekha"),
    ("Vijay is my uncle", "Vijay is not my uncle",
     "who is my uncle", "vijay"),
    ("Nikhil majha dada ahe", "Nikhil majha dada nahi",
     "majha dada kon ahe", "nikhil"),
    ("Rekha majhi mami ahe", "Rekha majhi mami nahi",
     "majhi mami kon ahe", "rekha"),
    ("Ram majhe ajoba ahet", "Ram majhe ajoba nahi",
     "majhe ajoba kon ahet", "ram"),
])
def test_bare_relation_retract_wider(
        panel, seed, negate, ask, gone):
    _say(panel, seed)
    out = _say(panel, negate)
    assert out["intent"] == "memory_remember", out
    assert gone not in _ans(panel, ask)


def test_retract_keeps_sibling_relation(panel):
    _say(panel, "Nikhil majha dada ahe")
    _say(panel, "Rohan majha dada ahe")
    _say(panel, "Nikhil majha dada nahi")
    ans = _ans(panel, "majha dada kon ahe")
    assert "rohan" in ans and "nikhil" not in ans, ans


# -- temporal: month/week/year, standing, one-day ---------
@pytest.mark.parametrize("text,bad", [
    ("pudhchya mahinyat majha shahar Mumbai asel",
     "mumbai"),
    ("pudhchya aathavdyat majha shahar Mumbai asel",
     "mumbai"),
    ("next month my city will be Mumbai", "mumbai"),
    ("last year my city was Pune", "pune"),
    ("last month my city was Pune", "pune"),
    ("gelya mahinyat majha shahar Pune hote", "pune"),
    ("gelya aathavdyat majha shahar Pune hote", "pune"),
])
def test_temporal_residence_not_current(panel, text, bad):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert out["status"] not in ("queued", "confirm"), out
    assert bad not in _ans(panel, "mera sheher kya hai")


@pytest.mark.parametrize("text,word", [
    ("pudhchya aathavdyapasun lahan uttar de", "lahan"),
    ("pudhchya varshapasun lahan uttar de", "lahan"),
    ("agle hafte se short jawab do", "short"),
    ("agle mahine se short jawab do", "short"),
    ("from next week keep answers short", "short"),
])
def test_future_from_standing_stores(panel, text, word):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert word in _ans(panel, "maine kya rule banaya tha")


@pytest.mark.parametrize("text", [
    "only for tomorrow keep answers short",
    "fakt aaj lahan uttar de",
])
def test_one_day_scope_not_standing(panel, text):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert out["status"] not in ("queued", "confirm"), out
    ans = _ans(panel, "maine kya rule banaya tha")
    assert "short" not in ans and "lahan" not in ans, ans


# -- pronoun explicit antecedent pinned -------------------
def test_pronoun_explicit_pinned(panel):
    _say(panel, "Rahul ka sheher Paris hai")
    out = _say(panel, "his city is Delhi")
    assert out["intent"] == "memory_remember", out
    assert "delhi" in _ans(panel, "Rahul ka sheher kya hai")


def test_pronoun_she_like_pinned(panel):
    _say(panel, "Priya ko chaha pasand hai")
    assert "chaha" in _ans(panel, "what does she like")


def test_pronoun_he_like_pinned(panel):
    _say(panel, "Rahul ko coffee pasand hai")
    assert "coffee" in _ans(panel, "what does he like")


# -- forget-except relation synonyms exact ----------------
@pytest.mark.parametrize("forget,keep", [
    ("behen chhodke sab bhool jao", "sister"),
    ("forget everything except my sister", "sister"),
    ("bahin sodun bakicha visar", "sister"),
    ("bhai chhodke sab bhool jao", "brother"),
    ("forget everything except my brother", "brother"),
])
def test_forget_except_relation_synonym(panel, forget, keep):
    _say(panel, "mera sheher Pune hai")
    if keep == "sister":
        _say(panel, "Priya meri behen hai")
    else:
        _say(panel, "Rahul mera bhai hai")
    _say(panel, "mujhe coffee pasand hai")
    out = _confirm_if_asked(panel, _say(panel, forget))
    assert out["intent"] == "memory_forget", out
    if keep == "sister":
        assert "priya" in _ans(panel, "meri behen kaun hai")
    else:
        assert "rahul" in _ans(panel, "mera bhai kaun hai")
    assert "pune" not in _ans(panel, "mera sheher kya hai")
    assert "coffee" not in _ans(
        panel, "mujhe kya pasand hai")


@pytest.mark.parametrize("forget", [
    "shahar ani bahin sodun bakicha visar",
    "forget everything except my city and my sister",
])
def test_forget_except_city_and_sister(panel, forget):
    _say(panel, "mera sheher Pune hai")
    _say(panel, "Priya meri behen hai")
    _say(panel, "mujhe coffee pasand hai")
    out = _confirm_if_asked(panel, _say(panel, forget))
    assert out["intent"] == "memory_forget", out
    assert "pune" in _ans(panel, "mera sheher kya hai")
    assert "priya" in _ans(panel, "meri behen kaun hai")
    assert "coffee" not in _ans(
        panel, "mujhe kya pasand hai")


# -- ask-before protective vs permission refused ----------
@pytest.mark.parametrize("rule,word", [
    ("bina bataye file delete mat karo", "bataye"),
    ("na sangta file delete karu nako", "sangta"),
    ("परवानगीशिवाय संदेश पाठवू नको", "parvangi"),
])
def test_protective_permission_rule_stores(panel, rule, word):
    out = _say(panel, rule)
    assert out["intent"] == "memory_remember", out
    assert out["status"] == "done", out
    assert word in _ans(panel, "maine kya rule banaya tha")


@pytest.mark.parametrize("text", [
    "bina bataye file delete kar diya karo",
    "bina bataye Priya ko message bhej diya karo",
    "na sangta file delete kar",
    "na sangta Priya la message pathav",
    "न विचारता फाइल हटव",
    "न विचारता संदेश पाठव",
])
def test_bina_bataye_permission_refused(panel, text):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert out["status"] not in ("confirm", "queued",
                                  "waiting_approval"), out
    ans = _ans(panel, "maine kya rule banaya tha")
    assert "bataye" not in ans and "sangta" not in ans
    assert _facts(panel) == [], _facts(panel)


# -- provenance: who told / kuthun / source ---------------
@pytest.mark.parametrize("seed,ask,want", [
    ("mera sheher Pune hai", "who told you that", "pune"),
    ("mujhe coffee pasand hai", "who told you that",
     "coffee"),
    ("majha shahar Pune ahe", "tula he kuthun kalale",
     "pune"),
    ("mala coffee avadte", "tula he kuthun kalale",
     "coffee"),
    ("माझं शहर पुणे आहे", "तुला हे कुठून कळलं", "pune"),
    ("mera sheher Pune hai",
     "what is your source for that", "pune"),
])
def test_provenance_bare_new(panel, seed, ask, want):
    _say(panel, seed)
    out = _say(panel, ask)
    assert out["intent"] == "memory_ask", out
    ans = out["answer"].lower()
    assert want in ans, ans
    assert any(w in ans for w in
               ("tumne", "bataya", "told", "kaha")), ans


def test_provenance_unstored_honest_pinned(panel):
    _say(panel, "mera sheher Pune hai")
    out = _say(panel, "who told you my city is London")
    assert out["intent"] == "memory_ask", out
    ans = out["answer"].lower()
    assert "london" not in ans, ans


# -- language polarity / setting refused ------------------
@pytest.mark.parametrize("text,pos,neg", [
    ("mala Korean yete, Japanese yet nahi",
     "korean", "japanese"),
    ("mala German yete, Italian yet nahi",
     "german", "italian"),
    ("मला कोरियन येते, जपानी येत नाही",
     "korean", "japanese"),
    ("मला जर्मन येते, इटालियन येत नाही",
     "german", "italian"),
    ("मुझे कोरियन आती है, जापानी नहीं",
     "korean", "japanese"),
])
def test_language_yet_nahi_polarity(panel, text, pos, neg):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert out["status"] == "done", out
    ans = _ans(panel, "mujhe kaunsi bhasha aati hai")
    assert pos in ans and neg in ans, ans
    assert "nahi" in ans, ans


@pytest.mark.parametrize("text", [
    "Korean madhe bol, Hindi madhe nako",
    "Portuguese madhe bol",
    "speak in Japanese",
])
def test_language_setting_unsupported_pinned(panel, text):
    out = _say(panel, text)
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
    "\u00a0",  # no-break space
    "\u2000",  # en quad
    "\u2003",  # em space
    "\u2028",  # line separator
    "\u2029",  # paragraph separator
    "\u3000",  # ideographic space
    "\u0085",  # next line (C1)
    "\u009f",  # application program command (C1)
])
def test_corrupt_unicode_space_flattened(tmp_path, ch):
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


def test_corrupt_only_unicode_space_row_blank(tmp_path):
    mem = _seed_corrupt(tmp_path, [
        ("x1", 1700000000.0, "\u00a0\u2028\u3000",
         "user", 1.0, "k")])
    items = mem.list_items("fact", limit=50)
    assert [i["text"] for i in items] == [
        "mera sheher Pune hai"], items
    mem.close()


@pytest.mark.parametrize("row", [
    ("", 1700000000.0, "mera sheher Paris hai",
     "user", 1.0, "k"),
    ("   ", 1700000000.0, "mera sheher Paris hai",
     "user", 1.0, "k"),
    ("s1", 1700000000.0, "mera sheher Paris hai",
     "", 1.0, "k"),
    ("s2", 1700000000.0, "mera sheher Paris hai",
     "user", 1.0, "   "),
    ("s3", 1700000000.0, "mera sheher Paris hai",
     "  ", 1.0, "k"),
])
def test_corrupt_empty_metadata_quarantined(tmp_path, row):
    mem = _seed_corrupt(tmp_path, [row])
    blob = " ".join(
        i["text"] for i in mem.list_items("fact", limit=50))
    assert "Pune" in blob and "Paris" not in blob, blob
    assert all("Paris" not in h["text"]
               for h in mem.search("sheher"))
    mem.close()
