"""Overnight crazy46 memory/language round 2 holdouts.

Fresh shapes: preference polarity/strength (bilkul nahi,
kabhi-kabhi chalti hai, Marathi avdat nahi, English hate /
sometimes), temporal facts anchored + expiry honesty,
relation chains owner-scoped (dost ka bhai != mera bhai),
list facts recall-one/all + membership, change-of-mind
superseding opposite polarity, sarcastic preference never
stored, Hinglish/Marathi question forms (konta, maza naav
kay).  Mechanisms, not phrases.  Fakes only; voice off.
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


# -- 1. preference polarity / strength -------------------------
@pytest.mark.parametrize("text", [
    "mujhe chai bilkul pasand nahi",
    "mujhe chai pasand nahi hai",
    "mujhe chai bilkul pasand nahi hai",
    "mujhe coffee zyada pasand nahi hai",
    "mujhe baingan achha nahi lagta",
    "mala chaha ajibat avdat nahi",
    "mala coffee avdat nahi",
    "i really hate coffee",
    "i dislike baingan",
    "i don't like chai at all",
    "kabhi kabhi coffee chalti hai",
    "kabhi kabhar chai chalti hai",
    "sometimes i like coffee",
    "i occasionally like chai",
    "mujhe coffee bahut pasand hai",
    "mala coffee khup avadte",
    "mala chaha avadto",
    "mujhe thoda sa meetha pasand hai",
])
def test_preference_statement_stores(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    assert _facts(panel), out


def test_dislike_not_reported_as_like(panel):
    _say(panel, "mujhe chai bilkul pasand nahi")
    _say(panel, "mujhe coffee bahut pasand hai")
    out = _say(panel, "mujhe kya pasand hai")
    ans = out["answer"].lower()
    assert "coffee" in ans
    # chai only under a negation label, never as a like
    assert "pasand nahi" in ans or "nahi pasand" in ans
    like_part = ans.split("pasand nahi")[0]
    assert "chai" not in like_part, out


def test_only_dislike_recall_honest(panel):
    _say(panel, "mujhe chai bilkul pasand nahi")
    out = _say(panel, "mujhe kya pasand hai")
    ans = out["answer"].lower()
    assert "chai" in ans and "nahi" in ans, out


def test_occasional_recall_labelled(panel):
    _say(panel, "kabhi kabhi coffee chalti hai")
    out = _say(panel, "mujhe kya pasand hai")
    ans = out["answer"].lower()
    assert "coffee" in ans and "kabhi" in ans, out


@pytest.mark.parametrize("store,ask,expect", [
    ("mujhe chai bilkul pasand nahi",
     "mujhe chai pasand hai kya", "nahi"),
    ("mujhe coffee bahut pasand hai",
     "mujhe coffee pasand hai kya", "haan"),
    ("kabhi kabhi coffee chalti hai",
     "mujhe coffee pasand hai kya", "kabhi"),
    ("mujhe chai pasand hai",
     "kya mujhe chai pasand hai", "haan"),
    ("i really hate coffee", "do i like coffee", "nahi"),
    ("mala chaha ajibat avdat nahi",
     "mala chaha avadto ka", "nahi"),
    ("mujhe chai pasand hai",
     "mujhe coffee pasand hai kya", "yaad nahi"),
])
def test_preference_yes_no(panel, store, ask, expect):
    _say(panel, store)
    out = _say(panel, ask)
    assert out["intent"] == "memory_ask", out
    assert expect in out["answer"].lower(), out


# -- 5. change of mind + sarcasm -------------------------------
def test_change_of_mind_replaces_like(panel):
    _say(panel, "mujhe chai pasand hai")
    out = _say(panel, "ab mujhe chai pasand nahi hai")
    assert out["intent"] == "memory_remember", out
    facts = _facts(panel)
    assert len(facts) == 1 and "nahi" in facts[0], facts
    ask = _say(panel, "mujhe chai pasand hai kya")
    assert "nahi" in ask["answer"].lower(), ask


def test_change_of_mind_reverse(panel):
    _say(panel, "mujhe chai bilkul pasand nahi")
    _say(panel, "ab mujhe chai pasand hai")
    facts = _facts(panel)
    assert len(facts) == 1 and "nahi" not in facts[0], facts


def test_change_of_mind_pehle_ab(panel):
    _say(panel, "mujhe coffee pasand hai")
    out = _say(panel, "pehle coffee pasand thi ab nahi hai")
    assert out["intent"] == "memory_remember", out
    ask = _say(panel, "mujhe coffee pasand hai kya")
    assert "nahi" in ask["answer"].lower(), ask


def test_change_of_mind_english(panel):
    _say(panel, "i like coffee")
    out = _say(panel, "i no longer like coffee")
    assert out["intent"] == "memory_remember", out
    ask = _say(panel, "do i like coffee")
    assert "nahi" in ask["answer"].lower(), ask


def test_strength_update_same_object(panel):
    _say(panel, "mujhe coffee pasand hai")
    _say(panel, "mujhe coffee bahut pasand hai")
    assert len(_facts(panel)) == 1, _facts(panel)


def test_other_object_preference_kept(panel):
    _say(panel, "mujhe chai pasand hai")
    _say(panel, "mujhe coffee pasand nahi hai")
    assert len(_facts(panel)) == 2, _facts(panel)


@pytest.mark.parametrize("text", [
    "wah mujhe to exam bilkul pasand hai 🙄",
    "haan haan mujhe homework bahut pasand hai 🙄",
    "yeah right i just love homework /s",
    "mujhe subah uthna bahut pasand hai 😒",
])
def test_sarcastic_preference_not_stored(panel, text):
    out = _say(panel, text)
    assert out["intent"] != "operator_task", out
    assert _facts(panel) == [], _facts(panel)
    ask = _say(panel, "mujhe kya pasand hai")
    assert "exam" not in ask["answer"].lower()
    assert "homework" not in ask["answer"].lower()


def test_genuine_wah_preference_stored(panel):
    out = _say(panel, "wah mujhe biryani bahut pasand hai")
    assert out["intent"] == "memory_remember", out
    assert _facts(panel)


# -- 2. temporal facts + expiry --------------------------------
@pytest.mark.parametrize("text", [
    "kal exam hai",
    "parso interview hai",
    "agle hafte trip hai",
    "is hafte test hai",
    "agle mahine shaadi hai",
    "meri trip agle hafte hai",
    "tomorrow i have an exam",
    "next week i have a trip",
])
def test_temporal_statement_stores_anchored(panel, text):
    out = _say(panel, text)
    assert out["intent"] == "memory_remember", out
    facts = _facts(panel)
    assert facts and "2026" in facts[0] or "2027" in facts[0], facts


def test_temporal_recall(panel):
    _say(panel, "agle hafte trip hai")
    out = _say(panel, "meri trip kab hai")
    assert out["intent"] == "memory_ask", out
    assert "trip" in out["answer"].lower(), out
    assert "2027" in out["answer"] or "jan" in \
        out["answer"].lower() or "dec" in out["answer"].lower()


def test_expired_temporal_recall_honest(panel):
    _say(panel, "kal exam hai")
    panel.conversation.clock = lambda: NOW + 5 * DAY
    out = _say(panel, "mera exam kab hai")
    ans = out["answer"].lower()
    assert "exam" in ans, out
    assert any(w in ans for w in
               ("beet", "ho gaya", "ho chuka", "past", "guzar")), out


def test_future_temporal_not_called_past(panel):
    _say(panel, "agle hafte trip hai")
    out = _say(panel, "meri trip kab hai")
    ans = out["answer"].lower()
    assert "beet" not in ans and "ho gaya" not in ans, out


def test_temporal_update_supersedes(panel):
    _say(panel, "kal exam hai")
    _say(panel, "parso exam hai")
    exam_facts = [f for f in _facts(panel) if "exam" in f]
    assert len(exam_facts) == 1, _facts(panel)
    assert "27" in exam_facts[0], exam_facts


# -- 3. relation chains -----------------------------------------
@pytest.mark.parametrize("store,ask,expect", [
    ("mere dost ka bhai Rahul hai",
     "mere dost ka bhai kaun hai", "rahul"),
    ("mom ki behen Sunita hai",
     "mom ki behen kaun hai", "sunita"),
    ("meri mom ki behen Sunita hai",
     "meri mom ki behen kaun hai", "sunita"),
    ("mere papa ke bhai Ramesh hain",
     "mere papa ke bhai kaun hain", "ramesh"),
    ("my friend's brother is Rahul",
     "who is my friend's brother", "rahul"),
    ("my mom's sister is Sunita",
     "who is my mom's sister", "sunita"),
])
def test_relation_chain_store_recall(panel, store, ask, expect):
    out = _say(panel, store)
    assert out["intent"] == "memory_remember", out
    ans = _say(panel, ask)
    assert expect in ans["answer"].lower(), ans


@pytest.mark.parametrize("store,ask,absent", [
    ("mere dost ka bhai Rahul hai", "mera bhai kaun hai", "rahul"),
    ("mom ki behen Sunita hai", "meri behen kaun hai", "sunita"),
    ("mere papa ke bhai Ramesh hain",
     "mera bhai kaun hai", "ramesh"),
    ("my friend's brother is Rahul",
     "who is my brother", "rahul"),
    ("my mom's sister is Sunita",
     "who is my sister", "sunita"),
    ("mere dost ka bhai Rahul hai",
     "mere dost ka naam kya hai", "rahul"),
    ("mera bhai Rahul hai",
     "mere dost ka bhai kaun hai", "rahul"),
])
def test_relation_chain_not_self(panel, store, ask, absent):
    _say(panel, store)
    ans = _say(panel, ask)
    assert absent not in ans["answer"].lower(), ans


def test_self_and_chain_both_kept_apart(panel):
    _say(panel, "mera bhai Aman hai")
    _say(panel, "mere dost ka bhai Rahul hai")
    ans = _say(panel, "mera bhai kaun hai")
    assert "aman" in ans["answer"].lower(), ans
    assert "rahul" not in ans["answer"].lower(), ans
    ans2 = _say(panel, "mere dost ka bhai kaun hai")
    assert "rahul" in ans2["answer"].lower(), ans2


# -- 4. list facts ----------------------------------------------
@pytest.mark.parametrize("store", [
    "mere subjects physics chemistry maths hain",
    "my subjects are physics chemistry and maths",
    "mere vishay physics chemistry maths hain",
    "maze subjects physics chemistry maths ahet",
])
def test_list_store_recall_all(panel, store):
    out = _say(panel, store)
    assert out["intent"] == "memory_remember", out
    ans = _say(panel, "mere subjects kya hain")
    low = ans["answer"].lower()
    assert ans["intent"] == "memory_ask", ans
    assert "physics" in low and "maths" in low, ans


@pytest.mark.parametrize("ask,expect", [
    ("kya physics mera subject hai", "haan"),
    ("physics mera subject hai kya", "haan"),
    ("kya biology mera subject hai", "nahi"),
    ("is physics one of my subjects", "haan"),
    ("mere subjects me kya kya hai", "chemistry"),
    ("mere subjects batao", "physics"),
    ("what are my subjects", "physics"),
])
def test_list_membership_and_forms(panel, ask, expect):
    _say(panel, "mere subjects physics chemistry maths hain")
    ans = _say(panel, ask)
    assert ans["intent"] == "memory_ask", ans
    assert expect in ans["answer"].lower(), ans


def test_list_membership_unknown_without_list(panel):
    ans = _say(panel, "kya physics mera subject hai")
    assert "yaad nahi" in ans["answer"].lower(), ans


def test_list_replacement(panel):
    _say(panel, "mere subjects physics chemistry maths hain")
    _say(panel, "ab mere subjects physics aur biology hain")
    ans = _say(panel, "mere subjects kya hain")
    low = ans["answer"].lower()
    assert "biology" in low and "chemistry" not in low, ans


def test_hobbies_list_recall(panel):
    _say(panel, "mere hobbies cricket aur music hain")
    ans = _say(panel, "mere hobbies kya hain")
    low = ans["answer"].lower()
    assert "cricket" in low and "music" in low, ans


# -- 6. Hinglish / Marathi question forms -----------------------
def test_konta_recall(panel):
    _say(panel, "mera favourite rang neela hai")
    for ask in ("mera favourite rang konta",
                "mera favourite rang konta hai",
                "maza favourite rang konta ahe"):
        ans = _say(panel, ask)
        assert "neela" in ans["answer"].lower(), (ask, ans)


def test_marathi_statement_and_recall(panel):
    out = _say(panel, "maza favourite rang nila ahe")
    assert out["intent"] == "memory_remember", out
    ans = _say(panel, "maza favourite rang konta ahe")
    assert "nila" in ans["answer"].lower(), ans


@pytest.mark.parametrize("ask", [
    "maza naav kay", "maza naav kay ahe",
    "majha naav kay ahe", "mera naam kya hai",
])
def test_name_question_forms(panel, ask):
    ans = _say(panel, ask)
    assert "test user" in ans["answer"].lower(), ans


def test_marathi_name_statement(panel):
    out = _say(panel, "maza naav Rohan ahe")
    assert out["intent"] != "operator_task", out
    ans = _say(panel, "maza naav kay")
    assert "rohan" in ans["answer"].lower(), ans


def test_mala_kay_avadta(panel):
    _say(panel, "mala coffee khup avadte")
    ans = _say(panel, "mala kay avadta")
    assert ans["intent"] == "memory_ask", ans
    assert "coffee" in ans["answer"].lower(), ans


def test_mujhe_kya_nahi_pasand(panel):
    _say(panel, "mujhe chai bilkul pasand nahi")
    _say(panel, "mujhe coffee pasand hai")
    ans = _say(panel, "mujhe kya pasand nahi hai")
    low = ans["answer"].lower()
    assert "chai" in low and "coffee" not in low, ans
