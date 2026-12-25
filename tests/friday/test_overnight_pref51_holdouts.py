"""Overnight pref51: question word in the preference object
slot is open recall, never an item called "kya".

Regression: "mujhe kya pasand hai" was captured by the
yes/no lane as pref_object="kya" and answered "'kya'
pasand hai ya nahi, ye yaad nahi" (crazy46 reds).  The
mechanism covers Hindi/Marathi/English question words
(kya/kay/konta/kaun/what/which/who), negation on either
side of the verb, superlative filler, and the same shape
in list membership ("kya mera subject hai").  Real-object
yes/no and third-person asks keep their lanes.
Fakes only; voice off.
"""
from __future__ import annotations

import datetime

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


def _say(panel, text):
    return panel.conversation.handle(text)


def _seed(panel):
    _say(panel, "mujhe chai bilkul pasand nahi")
    _say(panel, "mujhe coffee bahut pasand hai")
    _say(panel, "kabhi kabhi nimbu pani chalti hai")


@pytest.mark.parametrize("ask", [
    "mujhe kya pasand hai",
    "mujhe kya pasand hai?",
    "mujhe kya kya pasand hai",
    "mujhe konta pasand hai",
    "mujhe kaun pasand hai",
    "mujhe kya pasand hai kya",
    "mujhe sabse zyada kya pasand hai",
    "mujhe kya sabse zyada pasand hai",
    "mala kay avadta",
    "mala kay avadto",
    "mala konta avadto",
    "mala sarvat jasta kay avadta",
    "what do i like",
    "which do i like",
    "who do i like",
    "what do i like the most",
    "what do i prefer",
    "what is my preference",
    "meri pasand kya hai",
    "mazi pasand kay ahe",
    "do i like what",
])
def test_open_preference_recall(panel, ask):
    _seed(panel)
    out = _say(panel, ask)
    ans = out["answer"].lower()
    assert out["intent"] == "memory_ask", out
    assert "coffee" in ans, out
    # chai only under the dislike label, never as a like
    assert "pasand nahi" in ans, out
    assert "chai" not in ans.split("pasand nahi")[0], out
    # occasional stays labelled
    assert "nimbu pani" in ans and "kabhi" in ans, out
    # the question word itself is never the recalled item
    assert "'kya'" not in ans and "'kay'" not in ans, out


@pytest.mark.parametrize("ask", [
    "mujhe kya pasand nahi hai",
    "mujhe konta pasand nahi hai",
    "mujhe kya nahi pasand hai",
    "mala kay avdat nahi",
    "mala konta avdat nahi",
    "mala kay nahi avdat",
    "what do i dislike",
    "what do i not like",
])
def test_open_dislike_recall(panel, ask):
    _seed(panel)
    out = _say(panel, ask)
    ans = out["answer"].lower()
    assert out["intent"] == "memory_ask", out
    assert "chai" in ans, out
    assert "coffee" not in ans, out


def test_open_recall_empty_honest(panel):
    out = _say(panel, "mujhe kya pasand hai")
    ans = out["answer"].lower()
    assert out["intent"] == "memory_ask", out
    assert "'kya'" not in ans, out
    assert "yaad nahi" in ans or "kuch" in ans, out


@pytest.mark.parametrize("ask,expect", [
    ("mujhe coffee pasand hai kya", "haan"),
    ("kya mujhe coffee pasand hai", "haan"),
    ("mujhe chai pasand hai kya", "nahi"),
    ("do i like coffee", "haan"),
    ("mala coffee avadte ka", "haan"),
    ("mujhe doodh pasand hai kya", "yaad nahi"),
])
def test_real_object_yes_no_kept(panel, ask, expect):
    _seed(panel)
    out = _say(panel, ask)
    assert out["intent"] == "memory_ask", out
    assert expect in out["answer"].lower(), out


def test_member_question_word_is_list_recall(panel):
    _say(panel, "mere subjects physics chemistry maths hain")
    out = _say(panel, "kya mera subject hai")
    ans = out["answer"].lower()
    assert out["intent"] == "memory_ask", out
    assert "physics" in ans, out
    assert "'kya'" not in ans, out


def test_member_real_item_kept(panel):
    _say(panel, "mere subjects physics chemistry maths hain")
    out = _say(panel, "kya physics mera subject hai")
    assert "haan" in out["answer"].lower(), out
    out = _say(panel, "kya biology mera subject hai")
    assert "nahi" in out["answer"].lower(), out


def test_third_person_not_own_recall(panel):
    _seed(panel)
    out = _say(panel, "unnati ko kya pasand hai")
    assert out["intent"] == "memory_ask", out
    # never reports the user's own likes as Unnati's
    assert "pasand hai: coffee" not in out["answer"].lower(), out
