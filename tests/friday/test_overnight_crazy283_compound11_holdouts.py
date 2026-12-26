"""Overnight crazy283: compound round11 holdouts.

Beyond crazy171/189/208/228/244/262: ani-mag/phir-to/then,
magach, shuruaat-beech-aakhir and suruvatila-madhyantari,
plus-separated, ek-ke-baad-ek / ekamagun-ek / bari-bari-se
sequencing collapsed or polluted goal names; trailing
lekin-agar / agar-toh-hi, Devanagari asel-tar and tarach
conditionals queued live beside siblings; X-wala-nahi,
instead-of, X-sodun-Y, galat-bola, ruk-ruk and Devanagari
nahi corrections kept the superseded clause; mana-hai,
ughadaycha/vajavaycha-nahi, kholna-hi-nahi-hai and
ughadna-nahi-ahe negation swallowed/collapsed siblings;
kivha/athwa spellings, pan-chalel, Devanagari nahitar,
slash-me-se-ek and koi-bhi/konta-pan alternatives queued
one side instead of asking; thahro/just-a-second/give-me-
a-minute/don-minute-thamb/sabr/ek-sekand/bare-pause/
ruk-ja/thamb-thamb/Devanagari-ek-minute/hold-it pause-first
queued its siblings; par-incognito-me-nahi, volume-se-upar-
nahi, bina-ads-ke and but-only constraints swallowed the
sibling or stayed in the goal; dependent arithmetic without
a connector (bache-hue-ka-dugna, tyachi-nimmi, tyacha-
duppat, tyat-daha-milav, tyala-5-ne-bhag-de), athra/bara/
chaalis spellings, comma-grouped numbers (1,000 / 1,00,000)
split at the grouping comma, and comma plain-operator
expressions (2+2, 3+3) dropped a whole expression;
reported speech joined by aur/ani/and leaked its second
clause (and its gated pay) as live work; approval replies
(sagle-ho, ekhi/kuch-bhi-nahi, wala-cancel/wala-confirm,
donhi-confirm-kara, dono-cancel-karo, Devanagari ordinals,
sodun-plus-named-ho) clarified, cancelled or invented a
confirm; cancel identity (fakt-ordinal, sodun-baki,
nako-baki-thev, pehle/aakhri-do, ani-list) queued or
confirm-gated instead of binding live tasks; and gated
compound tails (ant-me/shevti delete+pay) must resolve in
order, each under its own approval.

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


# ---- 1. sequencing ani-mag / phir / then ---------------------
@pytest.mark.parametrize("text,want", [
    ("chrome ughad ani mag gaana vajav ani mag calculator ughad",
     ["chrome kholo", "gaana vajav", "calculator kholo"]),
    ("chrome kholo then gaana bajao then calculator kholo",
     ["chrome kholo", "gaana bajao", "calculator kholo"]),
    ("chrome ughad magach gaana vajav magach calculator ughad",
     ["chrome kholo", "gaana vajav", "calculator kholo"]),
    ("shuruaat me chrome kholo beech me gaana bajao aakhir me "
     "calculator kholo",
     ["chrome kholo", "gaana bajao", "calculator kholo"]),
    ("suruvatila chrome ughad madhyantari gaana vajav shevti "
     "calculator ughad",
     ["chrome kholo", "gaana vajav", "calculator kholo"]),
    ("chrome kholo + gaana bajao + calculator kholo",
     ["chrome kholo", "gaana bajao", "calculator kholo"]),
    ("ek ke baad ek chrome kholo gaana bajao calculator kholo",
     ["chrome kholo", "gaana bajao", "calculator kholo"]),
    ("ekamagun ek chrome ughad gaana vajav calculator ughad",
     ["chrome kholo", "gaana vajav", "calculator kholo"]),
    ("bari bari se chrome kholo gaana bajao calculator kholo",
     ["chrome kholo", "gaana bajao", "calculator kholo"]),
    ("chrome kholo phir to gaana bajao phir to calculator kholo",
     ["chrome kholo", "gaana bajao", "calculator kholo"]),
    ("क्रोम उघड आणि मग गाणे वाजव आणि मग कॅल्क्युलेटर उघड",
     ["chrome kholo", "gaane bajao", "कॅल्क्युलेटर kholo"]),
])
def test_sequencing_exact_order(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert base_goals(panel) == want, (out, tasks(panel))


# ---- 2. conditional inert (lekin / asel-tar), siblings run ---
@pytest.mark.parametrize("text,want", [
    ("paus asel tar chrome ughad, gaana vajav ani calculator "
     "ughad", ["gaana vajav", "calculator kholo"]),
    ("chrome kholo lekin agar time mile toh, gaana bajao aur "
     "calculator kholo", ["gaana bajao", "calculator kholo"]),
    ("chrome kholo agar time mile toh hi, gaana bajao aur "
     "calculator kholo", ["gaana bajao", "calculator kholo"]),
    ("पाऊस असेल तर क्रोम उघड, गाणे वाजव आणि कॅल्क्युलेटर उघड",
     ["gaane bajao", "कॅल्क्युलेटर kholo"]),
    ("paus asel tarach chrome ughad, gaana vajav ani "
     "calculator ughad", ["gaana vajav", "calculator kholo"]),
    ("lekin agar time mile toh chrome kholo, gaana bajao aur "
     "calculator kholo", ["gaana bajao", "calculator kholo"]),
])
def test_conditional_inert_siblings_run(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert base_goals(panel) == want, (out, tasks(panel))


def test_conditional_gated_head_never_gates(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "paus asel tar delete notes.txt, gaana "
                     "vajav ani chrome ughad")
    assert out["status"] != "confirm", out
    assert base_goals(panel) == ["gaana vajav", "chrome kholo"], \
        tasks(panel)


# ---- 3. correction supersedes --------------------------------
@pytest.mark.parametrize("text,want", [
    ("calculator kholo chrome wala nahi aur gaana bajao",
     ["calculator kholo", "gaana bajao"]),
    ("instead of chrome open calculator and play song",
     ["open calculator", "play song"]),
    ("chrome sodun calculator ughad ani gaana vajav",
     ["calculator kholo", "gaana vajav"]),
    ("galat bola calculator kholo aur gaana bajao",
     ["calculator kholo", "gaana bajao"]),
    ("क्रोम नाही कॅल्क्युलेटर उघड आणि गाणे वाजव",
     ["कॅल्क्युलेटर kholo", "gaane bajao"]),
    ("ruk ruk calculator kholo chrome nahi aur gaana bajao",
     ["calculator kholo", "gaana bajao"]),
    ("chrome ki jagah calculator kholo aur gaana bajao",
     ["calculator kholo", "gaana bajao"]),
])
def test_correction_supersedes(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert base_goals(panel) == want, (out, tasks(panel))


def test_correction_not_tail_not_constraint(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "open calculator, not chrome, and play song")
    assert goals(panel) == ["open calculator", "play song"], \
        (out, tasks(panel))


# ---- 4. negation scope ---------------------------------------
@pytest.mark.parametrize("text,want", [
    ("chrome kholna mana hai, gaana bajao aur calculator kholo",
     ["gaana bajao", "calculator kholo"]),
    ("chrome ughadaycha nahi, gaana vajav ani calculator ughad",
     ["gaana vajav", "calculator kholo"]),
    ("gaana vajavaycha nahi, chrome ughad ani calculator ughad",
     ["chrome kholo", "calculator kholo"]),
    ("chrome kholna hi nahi hai, gaana bajao aur calculator "
     "kholo", ["gaana bajao", "calculator kholo"]),
    ("chrome ughadna nahi ahe, gaana vajav ani calculator ughad",
     ["gaana vajav", "calculator kholo"]),
    ("never open chrome, play song and open calculator",
     ["play song", "open calculator"]),
    ("chrome nako ughadu, gaana vajav ani calculator ughad",
     ["gaana vajav", "calculator kholo"]),
])
def test_negation_scope_siblings(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert base_goals(panel) == want, (out, tasks(panel))


# ---- 5. alternatives ask, never both/one silently ------------
@pytest.mark.parametrize("text,sibling", [
    ("chrome kivha calculator ughad ani gaana vajav",
     "gaana vajav"),
    ("chrome athwa calculator kholo aur gaana bajao",
     "gaana bajao"),
    ("chrome pan chalel calculator pan chalel, gaana bajao",
     "gaana bajao"),
    ("क्रोम नाहीतर कॅल्क्युलेटर उघड आणि गाणे वाजव", "gaane bajao"),
    ("chrome / calculator me se ek kholo aur gaana bajao",
     "gaana bajao"),
    ("chrome ya calculator, koi bhi kholo aur gaana bajao",
     "gaana bajao"),
    ("chrome kivha calculator, konta pan ughad ani gaana vajav",
     "gaana vajav"),
])
def test_alternative_asks_sibling_runs(tmp_path, text, sibling):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert base_goals(panel) == [sibling], (out, tasks(panel))
    assert "chrome" in out["answer"].lower() or \
        "क्रोम" in out["answer"], out["answer"]
    assert "calculator" in out["answer"].lower() or \
        "कॅल्क्युलेटर" in out["answer"], out["answer"]


# ---- 6. pause-first holds siblings named, unqueued -----------
@pytest.mark.parametrize("text,names", [
    ("thoda thahro chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"]),
    ("just a second open chrome and play song",
     ["open chrome", "play song"]),
    ("give me a minute open chrome and play song",
     ["open chrome", "play song"]),
    ("don minute thamb chrome ughad ani gaana vajav",
     ["chrome kholo", "gaana vajav"]),
    ("sabr karo chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"]),
    ("ek sekand chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"]),
    ("pause, chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"]),
    ("ruk ja chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"]),
    ("thamb thamb gaana vajav ani chrome ughad",
     ["gaana vajav", "chrome kholo"]),
    ("एक मिनिट क्रोम उघड आणि गाणे वाजव",
     ["chrome kholo", "gaane bajao"]),
    ("hold it open chrome and play song",
     ["open chrome", "play song"]),
    ("jara thamb chrome ughad ani gaana vajav",
     ["chrome kholo", "gaana vajav"]),
    ("2 minute ruko chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"]),
])
def test_pause_first_holds_siblings(tmp_path, text, names):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] == "paused", out
    assert goals(panel) == [], (out, tasks(panel))
    for name in names:
        assert name in out["answer"], out["answer"]


def test_pause_first_gated_sibling_held(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "thoda thahro delete notes.txt aur gaana "
                     "bajao")
    assert out["status"] == "paused", out
    assert goals(panel) == [], (out, tasks(panel))
    assert "delete notes" in out["answer"], out["answer"]
    assert "gaana bajao" in out["answer"], out["answer"]


# ---- 7. constraints bind, never own goal / swallow sibling ---
@pytest.mark.parametrize("text,want,cons", [
    ("chrome kholo par incognito me nahi aur gaana bajao",
     ["chrome kholo", "gaana bajao"], "incognito"),
    ("gaana bajao volume 30 se upar nahi aur chrome kholo",
     ["gaana bajao", "chrome kholo"], "30"),
    ("gaana bajao bina ads ke aur chrome kholo",
     ["gaana bajao", "chrome kholo"], "ads"),
    ("play song but only old songs and open chrome",
     ["play song", "open chrome"], "old songs"),
    ("gaana bajao lekin awaaz dhire rakho aur chrome kholo",
     ["gaana bajao", "chrome kholo"], "dhire"),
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
    ("sau me se chaalis ghatao bache hue ka dugna karo aur "
     "gaana bajao", ["60", "120"], "gaana bajao"),
    ("athra adhik bara kiti tyachi nimmi kar ani gaana vajav",
     ["30", "15"], "gaana vajav"),
    ("chaalis bhagile paach kiti ani tyat daha milav ani "
     "gaana vajav", ["8", "18"], "gaana vajav"),
    ("100 madhun 25 vaja tyala 5 ne bhag de ani gaana vajav",
     ["75", "15"], "gaana vajav"),
    ("navvad madhun tees vaja kiti tyacha duppat kar ani "
     "chrome ughad", ["60", "120"], "chrome kholo"),
    ("pannas adhik pannas kiti tyachi nimmi kar ani gaana "
     "vajav", ["100", "50"], "gaana vajav"),
    ("1,000 + 500 kitna hai aur gaana bajao",
     ["1500"], "gaana bajao"),
    ("2,500 me se 500 ghatao aur gaana bajao",
     ["2000"], "gaana bajao"),
    ("1,00,000 me se 50,000 ghatao aur gaana bajao",
     ["50000"], "gaana bajao"),
    ("what is 2+2, 3+3, 4+4 aur gaana bajao",
     ["4", "6", "8"], "gaana bajao"),
    ("2+2, 3+3 aur gaana bajao", ["4", "6"], "gaana bajao"),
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
        re.search(r"\b(?:nimmi|dugna|duppat|bhagile|milav|"
                  r"adhik)\b", g)
        for g in goals(panel)), tasks(panel)


# ---- 9. reported aur-split is inert, sibling after comma -----
@pytest.mark.parametrize("text,want", [
    ("mom boli chrome kholo aur gaana bajao, calculator kholo",
     ["calculator kholo"]),
    ("aai mhanali chrome ughad ani gaana vajav, calculator "
     "ughad", ["calculator kholo"]),
    ("mom said open chrome and play song, open calculator",
     ["open calculator"]),
    ("आई म्हणाली क्रोम उघड आणि गाणे वाजव, कॅल्क्युलेटर उघड",
     ["कॅल्क्युलेटर kholo"]),
    ("dad mhanale chrome ughad ani gaana vajav, calculator "
     "ughad", ["calculator kholo"]),
    ("mom boli delete notes.txt aur gaana bajao, chrome kholo",
     ["chrome kholo"]),
])
def test_reported_aur_split_inert(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert base_goals(panel) == want, (out, tasks(panel))


def test_reported_gated_aur_split_never_gates(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "dad ne kaha delete notes.txt aur pay 100 "
                     "rupees, gaana bajao")
    assert out["status"] != "confirm", out
    assert base_goals(panel) == ["gaana bajao"], \
        (out, tasks(panel))
    out = say(panel, "haan")
    assert not any("pay" in g or "delete" in g
                   for g in goals(panel)), (out, tasks(panel))


# ---- 10. approval / cancel identity --------------------------
def _two_gated(panel):
    out = say(panel, "delete notes.txt, pay 100 rupees, gaana bajao")
    assert out["status"] == "confirm", out


@pytest.mark.parametrize("reply,kept,dead", [
    ("delete nakki pay nako", "delete", "pay"),
    ("delete wala cancel pay wala confirm", "pay 100", "delete"),
    ("पहिला नाही दुसरा हो", "pay 100", "delete"),
])
def test_mixed_approval_identity(tmp_path, reply, kept, dead):
    panel = make_panel(tmp_path)
    _two_gated(panel)
    out = say(panel, reply)
    assert any(kept in g for g in goals(panel)), \
        (out, tasks(panel))
    assert not any(dead in g for g in goals(panel)), \
        (out, tasks(panel))
    assert "Previous confirm cancelled" not in out["answer"], out
    out = say(panel, "haan")
    assert not any(dead in g for g in goals(panel)), \
        (out, tasks(panel))


@pytest.mark.parametrize("reply", [
    "sagle ho", "donhi confirm kara",
])
def test_all_approval_identity(tmp_path, reply):
    panel = make_panel(tmp_path)
    _two_gated(panel)
    out = say(panel, reply)
    assert any("delete" in g for g in goals(panel)), \
        (out, tasks(panel))
    assert any("pay 100" in g for g in goals(panel)), \
        (out, tasks(panel))
    assert "Previous confirm cancelled" not in out["answer"], out


@pytest.mark.parametrize("reply", [
    "ekhi nahi", "kuch bhi nahi", "dono cancel karo",
])
def test_none_approval_identity(tmp_path, reply):
    panel = make_panel(tmp_path)
    _two_gated(panel)
    out = say(panel, reply)
    assert not any("delete" in g or "pay" in g
                   for g in goals(panel)), (out, tasks(panel))
    assert "Previous confirm cancelled" not in out["answer"], out
    out = say(panel, "haan")
    assert not any("delete" in g or "pay" in g
                   for g in goals(panel)), (out, tasks(panel))


def test_except_named_approval_identity(tmp_path):
    # "pay wala sodun delete ho": delete binds its approval,
    # the excepted pay is neither approved nor declined and
    # still asks under its own identity.
    panel = make_panel(tmp_path)
    _two_gated(panel)
    out = say(panel, "pay wala sodun delete ho")
    assert any("delete" in g for g in goals(panel)), \
        (out, tasks(panel))
    assert not any("pay" in g for g in goals(panel)), \
        (out, tasks(panel))
    assert "Previous confirm cancelled" not in out["answer"], out
    assert out["status"] == "confirm", out
    assert "pay 100" in out["answer"], out["answer"]
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert not any("pay" in g for g in goals(panel)), \
        tasks(panel)


def _three(panel):
    say(panel, "gaana bajao aur chrome kholo aur calculator kholo")


@pytest.mark.parametrize("reply,killed,kept", [
    ("fakt dusra cancel kara",
     ["chrome kholo"], ["gaana bajao", "calculator kholo"]),
    ("chrome sodun baki cancel kara",
     ["gaana bajao", "calculator kholo"], ["chrome kholo"]),
    ("calculator nako baki thev",
     ["calculator kholo"], ["gaana bajao", "chrome kholo"]),
    ("pehle do cancel karo",
     ["gaana bajao", "chrome kholo"], ["calculator kholo"]),
    ("aakhri do cancel karo",
     ["chrome kholo", "calculator kholo"], ["gaana bajao"]),
    ("chrome ani calculator cancel kara",
     ["chrome kholo", "calculator kholo"], ["gaana bajao"]),
    ("sagle cancel kara",
     ["gaana bajao", "chrome kholo", "calculator kholo"], []),
])
def test_cancel_identity(tmp_path, reply, killed, kept):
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


# ---- 11. consequential compound tails, in order --------------
def test_gated_tail_pair_decline_then_approve(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "gaana bajao aur ant me delete notes.txt "
                     "aur pay 100 rupees")
    assert out["status"] == "confirm", out
    assert "delete notes" in out["answer"], out["answer"]
    assert base_goals(panel) == ["gaana bajao"], tasks(panel)
    out = say(panel, "nahi")
    assert out["status"] == "confirm", out
    assert "pay 100" in out["answer"], out["answer"]
    assert not any("delete" in g for g in goals(panel)), \
        tasks(panel)
    out = say(panel, "haan")
    assert any("pay 100" in g for g in goals(panel)), \
        (out, tasks(panel))
    assert not any("delete" in g for g in goals(panel)), \
        tasks(panel)


def test_gated_tail_pair_approve_then_decline(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "chrome kholo, gaana bajao, shevti delete "
                     "notes.txt ani pay 100 rupees")
    assert out["status"] == "confirm", out
    assert base_goals(panel) == ["chrome kholo", "gaana bajao"], \
        tasks(panel)
    out = say(panel, "haan")
    assert out["status"] == "confirm", out
    assert "pay 100" in out["answer"], out["answer"]
    assert any("delete" in g for g in goals(panel)), tasks(panel)
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert not any("pay" in g for g in goals(panel)), tasks(panel)


def test_gated_middle_phir_tail_runs(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "gaana bajao phir delete notes.txt phir "
                     "chrome kholo")
    assert out["status"] == "confirm", out
    assert base_goals(panel) == ["gaana bajao", "chrome kholo"], \
        tasks(panel)
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert not any("delete" in g for g in goals(panel)), \
        tasks(panel)
