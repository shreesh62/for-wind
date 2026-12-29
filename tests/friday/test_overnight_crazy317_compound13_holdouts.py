"""Overnight crazy317: compound round13 holdouts.

Beyond crazy283/300: ordinal-list sequencing (pehla/dusra/
teesra, pahila/dusra/tisra, Devanagari ordinals) collapsed
into one blob, Devanagari aadhi polluted the first goal, and
trailing pehle/phir/aakhir-me and aadhi/nantar/shevti order
words polluted goals or deferred the middle clause; vel-
milala-ki conditional queued live beside siblings (shakya-
asel/mumkin-ho/jab-time-mile/jamla-tar/if-possible and gated
jamel-tar neighbours stay inert); chrome-chhodo/sod, chuki-
zali/jhali, galat-ho-gaya and maaf-karo/Devanagari-maaf-kar
corrections kept the superseded clause in the goal name;
kholna-mat became a constraint collapsing the compound and
Devanagari ughadu/vajavu-naka collapsed it whole; roman
nahitar dropped one alternative as conditional instead of
asking and konta-tari-ek queued as work; zara-rukna/rukna-
zara, wait-for-a-second, Devanagari ek-sekand-thamb, bas-
ruko, just-wait and minute-bhar-thamb pause-first queued
siblings, while ek-second-ruko/hold-on-a-minute held them
but named them polluted (pause-first holds siblings named,
unqueued); dheere-awaaz, quietly, halu-awaazat, low-volume
and incognito-me/madhe constraints stayed inside the goal;
Devanagari-digit word arithmetic and athra-bhagile-teen
dependent tyat-milav fell to the model lane (comma plain
operators stay one arithmetic goal answering each);
aaji-mhanalya reported aur-split leaked live (didi/bhaiya/
teacher/Devanagari-ajoba neighbours inert, comma sibling
only; the no-comma reported split stays ambiguous and is
not claimed here); fakt-single approval (fakt-dusra/
shevatcha-ho) kept asking the rest instead of declining
them like fakt-list does, while dusra-ho-pehla-aur-teesra-
nahi, digit confirm/cancel lists, aakhri-do and Devanagari
ordinals bind, and pahila/teesra-sodun-sagle excepted
clauses still ask; Devanagari digit cancel range queued as
work (2-te-3, dusre-se-teesre-tak, pehle-se-aakhri-tak,
1-ani-3 lists bind); gated ordinal-list/sabse-pehle/
tyanantar/finally/semicolon tails must resolve in order.

Fakes/tmp only; voice off, T21 gated, no sends/payments/
deletes executed (gated clauses reach confirm/waiting only).
"""
from __future__ import annotations

import os
import re

import pytest

os.environ.setdefault("JARVIS_DRY_RUN", "1")
os.environ.setdefault("FRIDAY_DRY_RUN", "1")


@pytest.fixture(autouse=True)
def _dry(monkeypatch):
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")


def make_panel(tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.profile import (CredentialBroker, InMemoryBackend,
                                Profile, ProfileStore)
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    try:
        store.create(profile)
    except FileExistsError:
        pass
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def say(panel, text, session="chat"):
    return panel.conversation.handle(text, session=session)


def tasks(panel):
    return [(t["goal"], t["state"])
            for t in panel.progress.snapshot()["tasks"]]


def goals(panel):
    return [g for g, _ in tasks(panel)]


def base_goals(panel):
    return [g.split(" (constraint")[0] for g in goals(panel)]


# ---- 1. sequencing -------------------------------------------
@pytest.mark.parametrize("text,want", [
    ("pehla chrome kholo dusra gaana bajao teesra calculator "
     "kholo", ["chrome kholo", "gaana bajao", "calculator kholo"]),
    ("pahila chrome ughad dusra gaana vajav tisra calculator "
     "ughad", ["chrome kholo", "gaana vajav", "calculator kholo"]),
    ("पहिला क्रोम उघड दुसरा गाणे वाजव तिसरा कॅल्क्युलेटर उघड",
     ["chrome kholo", "gaane bajao", "कॅल्क्युलेटर kholo"]),
    ("आधी क्रोम उघड मग गाणे वाजव शेवटी कॅल्क्युलेटर उघड",
     ["chrome kholo", "gaane bajao", "कॅल्क्युलेटर kholo"]),
    ("chrome kholo pehle, gaana bajao phir, calculator kholo "
     "aakhir me",
     ["chrome kholo", "gaana bajao", "calculator kholo"]),
    ("chrome ughad aadhi, gaana vajav nantar, calculator "
     "ughad shevti",
     ["chrome kholo", "gaana vajav", "calculator kholo"]),
    ("sabse pehle chrome kholo phir gaana bajao aakhir me "
     "calculator kholo",
     ["chrome kholo", "gaana bajao", "calculator kholo"]),
    ("chrome kholo; gaana bajao; calculator kholo",
     ["chrome kholo", "gaana bajao", "calculator kholo"]),
])
def test_sequencing_exact_order(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert base_goals(panel) == want, (out, tasks(panel))


# ---- 2. conditional inert, siblings run ----------------------
@pytest.mark.parametrize("text,want", [
    ("vel milala ki chrome ughad, gaana vajav ani calculator "
     "ughad", ["gaana vajav", "calculator kholo"]),
    ("shakya asel tar chrome ughad, gaana vajav ani calculator "
     "ughad", ["gaana vajav", "calculator kholo"]),
    ("mumkin ho toh chrome kholo, gaana bajao aur calculator "
     "kholo", ["gaana bajao", "calculator kholo"]),
    ("chrome kholo jab time mile, gaana bajao aur calculator "
     "kholo", ["gaana bajao", "calculator kholo"]),
    ("jamla tar chrome ughad, gaana vajav ani calculator "
     "ughad", ["gaana vajav", "calculator kholo"]),
    ("if possible open chrome, play song and open calculator",
     ["play song", "open calculator"]),
])
def test_conditional_inert_siblings_run(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert base_goals(panel) == want, (out, tasks(panel))


def test_conditional_gated_head_never_gates(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "jamel tar delete notes.txt, gaana vajav "
                     "ani chrome ughad")
    assert out["status"] != "confirm", out
    assert not any("delete" in g for g in goals(panel)), \
        (out, tasks(panel))
    assert base_goals(panel) == ["gaana vajav", "chrome kholo"], \
        (out, tasks(panel))


# ---- 3. correction supersedes --------------------------------
@pytest.mark.parametrize("text,want", [
    ("chrome chhodo calculator kholo aur gaana bajao",
     ["calculator kholo", "gaana bajao"]),
    ("chrome sod calculator ughad ani gaana vajav",
     ["calculator kholo", "gaana vajav"]),
    ("chuki zali calculator ughad ani gaana vajav",
     ["calculator kholo", "gaana vajav"]),
    ("chuki jhali calculator ughad ani gaana vajav",
     ["calculator kholo", "gaana vajav"]),
    ("galat ho gaya calculator kholo aur gaana bajao",
     ["calculator kholo", "gaana bajao"]),
    ("maaf karo calculator kholo aur gaana bajao",
     ["calculator kholo", "gaana bajao"]),
    ("माफ कर कॅल्क्युलेटर उघड आणि गाणे वाजव",
     ["कॅल्क्युलेटर kholo", "gaane bajao"]),
    ("sorry yaar calculator kholo aur gaana bajao",
     ["calculator kholo", "gaana bajao"]),
])
def test_correction_supersedes(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert base_goals(panel) == want, (out, tasks(panel))


# ---- 4. negation scope ---------------------------------------
@pytest.mark.parametrize("text,want", [
    ("chrome kholna mat, gaana bajao aur calculator kholo",
     ["gaana bajao", "calculator kholo"]),
    ("क्रोम उघडू नका, गाणे वाजव आणि कॅल्क्युलेटर उघड",
     ["gaane bajao", "कॅल्क्युलेटर kholo"]),
    ("गाणे वाजवू नका, क्रोम उघड आणि कॅल्क्युलेटर उघड",
     ["chrome kholo", "कॅल्क्युलेटर kholo"]),
    ("gaana mat bajao, chrome kholo aur calculator kholo",
     ["chrome kholo", "calculator kholo"]),
])
def test_negation_scope_siblings(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert base_goals(panel) == want, (out, tasks(panel))
    assert not any("constraint" in g for g in goals(panel)), \
        tasks(panel)


# ---- 5. alternatives ask -------------------------------------
@pytest.mark.parametrize("text,sibling", [
    ("chrome nahitar calculator ughad ani gaana vajav",
     "gaana vajav"),
    ("chrome kiva calculator, konta tari ek ughad ani gaana "
     "vajav", "gaana vajav"),
    ("chrome nahitar calculator, konta tari ughad ani gaana "
     "vajav", "gaana vajav"),
    ("chrome ya phir calculator kholo aur gaana bajao",
     "gaana bajao"),
])
def test_alternative_asks_sibling_runs(tmp_path, text, sibling):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert base_goals(panel) == [sibling], (out, tasks(panel))
    assert "chrome" in out["answer"].lower(), out["answer"]
    assert "calculator" in out["answer"].lower(), out["answer"]


# ---- 6. pause-first holds siblings named, unqueued -----------
@pytest.mark.parametrize("text,names,polluted", [
    ("zara rukna chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"], ["rukna chrome"]),
    ("rukna zara chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"], ["rukna zara"]),
    ("wait for a second open chrome and play song",
     ["open chrome", "play song"], ["for a second open"]),
    ("एक सेकंद थांब क्रोम उघड आणि गाणे वाजव",
     ["chrome kholo", "gaane bajao"], ["सेकंद thamb"]),
    ("bas ruko chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"], ["ruko chrome"]),
    ("just wait open chrome and play song",
     ["open chrome", "play song"], ["just wait open"]),
    ("minute bhar thamb chrome ughad ani gaana vajav",
     ["chrome kholo", "gaana vajav"], ["bhar thamb"]),
    ("ek second ruko chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"], ["ruko chrome"]),
    ("hold on a minute open chrome and play song",
     ["open chrome", "play song"], ["a minute open"]),
    ("thamb zara chrome ughad ani gaana vajav",
     ["chrome kholo", "gaana vajav"], ["thamb zara chrome"]),
])
def test_pause_first_holds_siblings(tmp_path, text, names,
                                    polluted):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] == "paused", out
    assert goals(panel) == [], (out, tasks(panel))
    for name in names:
        assert name in out["answer"], out["answer"]
    for bad in polluted:
        assert bad not in out["answer"], out["answer"]


# ---- 7. constraints bind -------------------------------------
@pytest.mark.parametrize("text,want,cons", [
    ("gaana bajao dheere awaaz me aur chrome kholo",
     ["gaana bajao", "chrome kholo"], "dheere"),
    ("play song quietly and open chrome",
     ["play song", "open chrome"], "quietly"),
    ("gaana vajav halu awaazat ani chrome ughad",
     ["gaana vajav", "chrome kholo"], "halu"),
    ("play song at low volume and open chrome",
     ["play song", "open chrome"], "low volume"),
    ("chrome kholo incognito me aur gaana bajao",
     ["chrome kholo", "gaana bajao"], "incognito"),
    ("chrome ughad incognito madhe ani gaana vajav",
     ["chrome kholo", "gaana vajav"], "incognito"),
    ("gaana vajav fakta marathi gaane ani chrome ughad",
     ["gaana vajav", "chrome kholo"], "marathi"),
])
def test_constraint_binds_not_own_goal(tmp_path, text, want,
                                       cons):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert base_goals(panel) == want, (out, tasks(panel))
    assert cons in out["answer"] or \
        any(cons in g for g in goals(panel)), (out, tasks(panel))


# ---- 8. arithmetic compound ----------------------------------
@pytest.mark.parametrize("text,nums,sibling", [
    ("१०० मधून २५ वजा किती आणि गाणे वाजव",
     ["75"], "gaane bajao"),
    ("athra bhagile teen kiti tyat bara milav ani gaana vajav",
     ["6", "18"], "gaana vajav"),
    ("9+9, 10+10 aur gaana bajao", ["18", "20"], "gaana bajao"),
    ("bara guna teen kiti ani gaana vajav",
     ["36"], "gaana vajav"),
    ("sau me se pachas ghatao bache hue ka paanchva hissa "
     "karo aur gaana bajao", ["50", "10"], "gaana bajao"),
])
def test_dependent_arithmetic_chain(tmp_path, text, nums,
                                    sibling):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    for num in nums:
        assert re.search(
            r"(?<![0-9])" + num + r"(?![0-9])",
            re.sub(r"(?<=\d),(?=\d)", "",
                   out["answer"])), out["answer"]
    assert sibling in base_goals(panel), (out, tasks(panel))
    assert not any(
        re.search(r"\b(?:bhagile|milav|guna|hissa)\b", g)
        for g in goals(panel)), tasks(panel)


# ---- 9. reported aur-split is inert --------------------------
@pytest.mark.parametrize("text,want", [
    ("aaji mhanalya chrome ughad ani gaana vajav, calculator "
     "ughad", ["calculator kholo"]),
    ("didi boli chrome kholo aur gaana bajao, calculator "
     "kholo", ["calculator kholo"]),
    ("bhaiya ne kaha chrome kholo aur gaana bajao, calculator "
     "kholo", ["calculator kholo"]),
    ("teacher mhanale chrome ughad ani gaana vajav, calculator "
     "ughad", ["calculator kholo"]),
    ("आजोबा म्हणाले क्रोम उघड आणि गाणे वाजव, कॅल्क्युलेटर उघड",
     ["कॅल्क्युलेटर kholo"]),
])
def test_reported_aur_split_inert(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert base_goals(panel) == want, (out, tasks(panel))


def test_reported_gated_aur_split_never_gates(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "didi boli delete notes.txt aur pay 100 "
                     "rupees, gaana bajao")
    assert out["status"] != "confirm", out
    assert base_goals(panel) == ["gaana bajao"], \
        (out, tasks(panel))


# ---- 10. approval identity over three gated ------------------
def _three_gated(panel):
    out = say(panel, "delete notes.txt, pay 100 rupees, "
                     "send hi to mom, gaana bajao")
    assert out["status"] == "confirm", out


@pytest.mark.parametrize("reply,kept,dead", [
    ("dusra ho pehla aur teesra nahi", ["pay"],
     ["delete", "send"]),
    ("2 confirm 1 aur 3 cancel", ["pay"], ["delete", "send"]),
    ("fakt dusra ho", ["pay"], ["delete", "send"]),
    ("fakt shevatcha ho", ["send"], ["delete", "pay"]),
    ("aakhri do ho pehla nahi", ["pay", "send"], ["delete"]),
    ("दुसरा हो पहिला आणि तिसरा नाही", ["pay"],
     ["delete", "send"]),
])
def test_approval_identity_three(tmp_path, reply, kept, dead):
    panel = make_panel(tmp_path)
    _three_gated(panel)
    out = say(panel, reply)
    assert out["status"] != "confirm", out
    for name in kept:
        assert any(name in g for g in goals(panel)), \
            (out, tasks(panel))
    for name in dead:
        assert not any(name in g for g in goals(panel)), \
            (out, tasks(panel))
    assert "Previous confirm cancelled" not in out["answer"], out
    out = say(panel, "haan")
    for name in dead:
        assert not any(name in g for g in goals(panel)), \
            (out, tasks(panel))


@pytest.mark.parametrize("reply,kept,excepted", [
    ("pahila sodun sagle ho", ["pay", "send"], "delete notes"),
    ("teesra sodun sagle ho", ["delete", "pay"], "send hi"),
])
def test_except_approval_still_asks(tmp_path, reply, kept,
                                    excepted):
    panel = make_panel(tmp_path)
    _three_gated(panel)
    out = say(panel, reply)
    for name in kept:
        assert any(name in g for g in goals(panel)), \
            (out, tasks(panel))
    assert "Previous confirm cancelled" not in out["answer"], out
    assert out["status"] == "confirm", out
    assert excepted in out["answer"], out["answer"]
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out


# ---- 11. cancel identity ranges ------------------------------
def _three(panel):
    say(panel, "gaana bajao aur chrome kholo aur calculator kholo")


@pytest.mark.parametrize("reply,killed,kept", [
    ("१ ते ३ cancel kara",
     ["gaana bajao", "chrome kholo", "calculator kholo"], []),
    ("2 te 3 cancel kara",
     ["chrome kholo", "calculator kholo"], ["gaana bajao"]),
    ("dusre se teesre tak cancel karo",
     ["chrome kholo", "calculator kholo"], ["gaana bajao"]),
    ("pehle se aakhri tak cancel karo",
     ["gaana bajao", "chrome kholo", "calculator kholo"], []),
    ("1 ani 3 cancel kara",
     ["gaana bajao", "calculator kholo"], ["chrome kholo"]),
    ("fakt pahila ani shevatcha cancel kara",
     ["gaana bajao", "calculator kholo"], ["chrome kholo"]),
])
def test_cancel_identity_ranges(tmp_path, reply, killed, kept):
    panel = make_panel(tmp_path)
    _three(panel)
    out = say(panel, reply)
    assert out["status"] != "confirm", out
    states = dict(tasks(panel))
    for goal in killed:
        assert states.get(goal) == "killed", (out, tasks(panel))
    for goal in kept:
        assert states.get(goal) == "queued", (out, tasks(panel))
    assert len(tasks(panel)) == 3, tasks(panel)


# ---- 12. gated tails resolve in order ------------------------
def test_gated_ordinal_list_tail_pair_order(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "pahila gaana vajav dusra delete notes.txt "
                     "tisra pay 100 rupees")
    assert out["status"] == "confirm", out
    assert "delete notes" in out["answer"], out["answer"]
    assert base_goals(panel) == ["gaana vajav"], tasks(panel)
    out = say(panel, "nahi")
    assert out["status"] == "confirm", out
    assert "pay 100" in out["answer"], out["answer"]
    assert not any("delete" in g for g in goals(panel)), \
        tasks(panel)
    out = say(panel, "haan")
    assert any("pay 100" in g for g in goals(panel)), \
        (out, tasks(panel))


def test_gated_sabse_pehle_tail_pair_order(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "sabse pehle gaana bajao phir delete "
                     "notes.txt aakhir me pay 100 rupees")
    assert out["status"] == "confirm", out
    assert "delete notes" in out["answer"], out["answer"]
    assert base_goals(panel) == ["gaana bajao"], tasks(panel)
    out = say(panel, "nahi")
    assert out["status"] == "confirm", out
    assert "pay 100" in out["answer"], out["answer"]
    out = say(panel, "haan")
    assert any("pay 100" in g for g in goals(panel)), \
        (out, tasks(panel))


def test_gated_tyanantar_middle_tail_runs(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "chrome ughad tyanantar delete notes.txt "
                     "tyanantar gaana vajav")
    assert out["status"] == "confirm", out
    assert "delete notes" in out["answer"], out["answer"]
    assert base_goals(panel) == ["chrome kholo", "gaana vajav"], \
        tasks(panel)
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert not any("delete" in g for g in goals(panel)), \
        tasks(panel)


def test_gated_finally_tail_pair_order(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "open chrome, then delete notes.txt, "
                     "finally pay 100 rupees")
    assert out["status"] == "confirm", out
    assert "delete notes" in out["answer"], out["answer"]
    assert base_goals(panel) == ["open chrome"], tasks(panel)
    out = say(panel, "haan")
    assert out["status"] == "confirm", out
    assert "pay 100" in out["answer"], out["answer"]
    assert any("delete" in g for g in goals(panel)), tasks(panel)
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert not any("pay" in g for g in goals(panel)), tasks(panel)
