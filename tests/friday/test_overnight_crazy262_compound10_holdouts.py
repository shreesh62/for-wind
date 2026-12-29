"""Overnight crazy262: compound round10 holdouts.

Beyond crazy208/228/244: sabse-pehle/ant-me, bullet, pehla-kaam
ordinals, kholne-ke-baad / ughadlyavar / jhalyavar postposed
sequencing, ek-ek-karke and order-me heads collapsed or gated;
bare X-toh / samja-tar conditionals queued live beside siblings;
galti-se-bola / mera-matlab / actually-not / scratch-that /
bhool-jao corrections kept the superseded clause; bilkul-nahi-
kholna, no-need-to, except, chhodke and mat-head negation
swallowed siblings; ya-phir / nahi-toh / Devanagari kinva
shared-verb and warna alternatives queued one side instead of
asking; ek-minute / zara-ruko / hold-on / thamb-zara / pause-karo
/ ruko-ruko pause-first queued its siblings; par/pan constraints
split into their own goals; kal-kiya-tha past ack clarified and
dropped siblings; Marathi word-number vaja+nimmi and teen-sau
dependent arithmetic fell to model/queue; and approval replies
(bare name+haan/nako/ho, Devanagari, fakt, sodun-sagle, nakki,
approved/cancelled, yes-X-no-Y, ordinal nako/ho) crashed,
cancelled or left the declined confirm live, while cancel
identity (fakt, ordinal lists, shevatcha-sodun) clarified.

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


# ---- 1. sequencing connectors / order ------------------------
@pytest.mark.parametrize("text,want", [
    ("sabse pehle chrome kholo uske baad gaana bajao ant me "
     "calculator kholo",
     ["chrome kholo", "gaana bajao", "calculator kholo"]),
    ("chrome kholo • gaana bajao • calculator kholo",
     ["chrome kholo", "gaana bajao", "calculator kholo"]),
    ("pehla kaam chrome kholo dusra kaam gaana bajao tisra "
     "kaam calculator kholo",
     ["chrome kholo", "gaana bajao", "calculator kholo"]),
    ("chrome kholne ke baad gaana bajao aur calculator kholo",
     ["chrome kholo", "gaana bajao", "calculator kholo"]),
    ("chrome ughadlyavar gaana vajav ani calculator ughad",
     ["chrome kholo", "gaana vajav", "calculator kholo"]),
    ("chrome ughad jhalyavar gaana vajav ani calculator ughad",
     ["chrome kholo", "gaana vajav", "calculator kholo"]),
    ("पहिले क्रोम उघड नंतर गाणे वाजव शेवटी कॅल्क्युलेटर उघड",
     ["chrome kholo", "gaane bajao", "कॅल्क्युलेटर kholo"]),
    ("ek ek karke chrome kholo gaana bajao calculator kholo",
     ["chrome kholo", "gaana bajao", "calculator kholo"]),
    ("order me chrome kholo, gaana bajao, calculator kholo",
     ["chrome kholo", "gaana bajao", "calculator kholo"]),
])
def test_sequencing_exact_order(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert base_goals(panel) == want, (out, tasks(panel))


# ---- 2. conditional inert, live siblings ---------------------
@pytest.mark.parametrize("text,want", [
    ("time mila toh chrome kholo, gaana bajao aur "
     "calculator kholo", ["gaana bajao", "calculator kholo"]),
    ("mood hua toh gaana bajao, chrome kholo aur "
     "calculator kholo", ["chrome kholo", "calculator kholo"]),
    ("samja paus ala tar chrome ughad, gaana vajav ani "
     "calculator ughad", ["gaana vajav", "calculator kholo"]),
])
def test_conditional_inert_siblings_run(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert base_goals(panel) == want, (out, tasks(panel))


def test_conditional_gated_head_never_gates(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "time mila toh delete notes.txt, gaana "
                     "bajao aur chrome kholo")
    assert out["status"] != "confirm", out
    assert base_goals(panel) == ["gaana bajao", "chrome kholo"], \
        tasks(panel)


# ---- 3. correction supersedes --------------------------------
@pytest.mark.parametrize("text,want", [
    ("galti se chrome bola calculator kholo aur gaana bajao",
     ["calculator kholo", "gaana bajao"]),
    ("mera matlab calculator kholo chrome nahi aur gaana bajao",
     ["calculator kholo", "gaana bajao"]),
    ("actually open calculator not chrome and play song",
     ["open calculator", "play song"]),
    ("scratch that open calculator and play song",
     ["open calculator", "play song"]),
    ("bhool jao chrome calculator kholo aur gaana bajao",
     ["calculator kholo", "gaana bajao"]),
])
def test_correction_supersedes(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert base_goals(panel) == want, (out, tasks(panel))


def test_correction_gated_recipient_neighbour(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "mom ko nahi dad ko hi bhejo aur gaana bajao")
    assert out["status"] == "confirm", out
    assert "dad" in out["answer"], out["answer"]
    assert "mom" not in out["answer"].split("Queued")[0], \
        out["answer"]
    assert "gaana bajao" in base_goals(panel), tasks(panel)
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out


# ---- 4. negation scope ---------------------------------------
@pytest.mark.parametrize("text,want", [
    ("chrome bilkul nahi kholna, gaana bajao aur "
     "calculator kholo", ["gaana bajao", "calculator kholo"]),
    ("no need to open chrome, play song and open calculator",
     ["play song", "open calculator"]),
    ("except chrome play song and open calculator",
     ["play song", "open calculator"]),
    ("chrome chhodke gaana bajao aur calculator kholo",
     ["gaana bajao", "calculator kholo"]),
    ("gaana mat bajao chrome kholo aur calculator kholo",
     ["chrome kholo", "calculator kholo"]),
])
def test_negation_scope_siblings(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert base_goals(panel) == want, (out, tasks(panel))


# ---- 5. alternatives ask, never both/one silently ------------
@pytest.mark.parametrize("text,sibling", [
    ("chrome ya phir calculator kholo aur gaana bajao",
     "gaana bajao"),
    ("chrome nahi toh calculator kholo aur gaana bajao",
     "gaana bajao"),
    ("क्रोम किंवा कॅल्क्युलेटर उघड आणि गाणे वाजव", "gaane bajao"),
    ("chrome kholo warna calculator kholo aur gaana bajao",
     "gaana bajao"),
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
    ("ek minute chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"]),
    ("zara ruko chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"]),
    ("hold on open chrome and play song",
     ["open chrome", "play song"]),
    ("thamb zara gaana vajav ani chrome ughad",
     ["gaana vajav", "chrome kholo"]),
    ("pause karo chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"]),
    ("ruko ruko chrome kholo gaana bajao",
     ["chrome kholo", "gaana bajao"]),
    ("थांब जरा गाणे वाजव आणि क्रोम उघड", ["gaane bajao"]),
])
def test_pause_first_holds_siblings(tmp_path, text, names):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] == "paused", out
    assert goals(panel) == [], (out, tasks(panel))
    for name in names:
        assert name in out["answer"], out["answer"]


# ---- 7. par/pan constraints bind -----------------------------
@pytest.mark.parametrize("text,want,cons", [
    ("gaana bajao par volume kam rakho aur chrome kholo",
     ["gaana bajao", "chrome kholo"], "volume kam"),
    ("gaana vajav pan halo vajav ani chrome ughad",
     ["gaana vajav", "chrome kholo"], "halo"),
])
def test_constraint_binds_not_own_goal(tmp_path, text, want,
                                       cons):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert base_goals(panel) == want, (out, tasks(panel))
    assert cons in out["answer"] or \
        any(cons in g for g in goals(panel)), (out, tasks(panel))


# ---- 8. quoted / reported / past inert -----------------------
@pytest.mark.parametrize("text,want", [
    ("mom boli thi chrome kholo, gaana bajao aur "
     "calculator kholo", ["gaana bajao", "calculator kholo"]),
    ("dad ne bola tha delete notes.txt, gaana bajao aur "
     "chrome kholo", ["gaana bajao", "chrome kholo"]),
    ("kal delete kiya tha notes.txt, gaana bajao aur "
     "chrome kholo", ["gaana bajao", "chrome kholo"]),
    ("chrome khul gaya hai na, gaana bajao aur calculator kholo",
     ["gaana bajao", "calculator kholo"]),
])
def test_reported_past_siblings_survive(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert base_goals(panel) == want, (out, tasks(panel))


# ---- 9. dependent arithmetic ---------------------------------
@pytest.mark.parametrize("text,nums,sibling", [
    ("sattar madhun vees vaja kiti, tyachi nimmi kar ani "
     "gaana vajav", ["50", "25"], "gaana vajav"),
    ("teen sau me se sau ghatao aur bache hue ka aadha karo "
     "aur chrome kholo", ["200", "100"], "chrome kholo"),
    ("15 guna 4 kitna aur usme 10 jodo aur gaana bajao",
     ["60", "70"], "gaana bajao"),
])
def test_dependent_arithmetic_chain(tmp_path, text, nums,
                                    sibling):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    for num in nums:
        assert num in out["answer"], out["answer"]
    assert sibling in base_goals(panel), (out, tasks(panel))
    assert not any(
        re.search(
            r"\b(?:nimmi|aadha|vaja|ghatao)\b", g)
        for g in goals(panel)), tasks(panel)


# ---- 10. approval identity in mixed segments -----------------
def _two_gated(panel):
    out = say(panel, "delete notes.txt, pay 100 rupees, gaana bajao")
    assert out["status"] == "confirm", out


@pytest.mark.parametrize("reply,kept,dead", [
    ("pay haan delete nako", "pay 100", "delete"),
    ("delete ho pay nako", "delete", "pay"),
    ("पे हां डिलीट नहीं", "pay 100", "delete"),
    ("fakt pay wala ho baaki nako", "pay 100", "delete"),
    ("pay wala nakki delete wala nako", "pay 100", "delete"),
    ("pay approved delete cancelled", "pay 100", "delete"),
    ("yes pay no delete", "pay 100", "delete"),
    ("pay yes delete no", "pay 100", "delete"),
    ("pehla nako dusra ho", "pay 100", "delete"),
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
    # declined confirm must not stay live for a bare haan
    out = say(panel, "haan")
    assert not any(dead in g for g in goals(panel)), \
        (out, tasks(panel))


@pytest.mark.parametrize("reply,kept,excepted", [
    # except/only bind the named confirm; the excepted one
    # is neither approved nor declined, it still asks
    # (same identity rule as sirf/sodun in rounds 7-9).
    ("fakt delete ho", "delete", "pay 100"),
    ("pay sodun sagle nahi", None, "pay 100"),
    ("delete sodun sagla haan", "pay 100", "delete notes"),
])
def test_except_only_approval_identity(tmp_path, reply, kept,
                                       excepted):
    panel = make_panel(tmp_path)
    _two_gated(panel)
    out = say(panel, reply)
    assert "Previous confirm cancelled" not in out["answer"], out
    if kept:
        assert any(kept in g for g in goals(panel)), \
            (out, tasks(panel))
    assert out["status"] == "confirm", out
    assert excepted in out["answer"], out["answer"]
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert not any(excepted.split()[0] in g
                   and (kept is None
                        or excepted.split()[0] not in kept)
                   for g in goals(panel)), tasks(panel)


# ---- 11. cancel identity -------------------------------------
def _three(panel):
    say(panel, "gaana bajao aur chrome kholo aur calculator kholo")


@pytest.mark.parametrize("reply,killed,kept", [
    ("fakt chrome cancel kara baki rehne do",
     ["chrome kholo"], ["gaana bajao", "calculator kholo"]),
    ("pehla aur dusra cancel karo tisra rehne do",
     ["gaana bajao", "chrome kholo"], ["calculator kholo"]),
    ("shevatcha sodun sagle cancel kara",
     ["gaana bajao", "chrome kholo"], ["calculator kholo"]),
    ("dusra wala cancel karo pehla tisra rehne do",
     ["chrome kholo"], ["gaana bajao", "calculator kholo"]),
    ("chrome ani gaana cancel kara calculator rehne do",
     ["chrome kholo", "gaana bajao"], ["calculator kholo"]),
])
def test_cancel_identity(tmp_path, reply, killed, kept):
    panel = make_panel(tmp_path)
    _three(panel)
    out = say(panel, reply)
    states = dict(tasks(panel))
    for goal in killed:
        assert states.get(goal) == "killed", (out, tasks(panel))
    for goal in kept:
        assert states.get(goal) == "queued", (out, tasks(panel))
    assert len(tasks(panel)) == 3, tasks(panel)


# ---- 12. consequential tail order ----------------------------
def test_gated_interleaved_order_approve_then_decline(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "delete notes.txt, gaana bajao, pay 100 "
                     "rupees, chrome kholo")
    assert out["status"] == "confirm", out
    assert "delete notes" in out["answer"], out["answer"]
    assert base_goals(panel) == ["gaana bajao", "chrome kholo"], \
        tasks(panel)
    out = say(panel, "haan")
    assert out["status"] == "confirm", out
    assert "pay 100" in out["answer"], out["answer"]
    assert any("delete" in g for g in goals(panel)), tasks(panel)
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert not any("pay" in g for g in goals(panel)), tasks(panel)


def test_gated_tail_decline_then_approve(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "gaana bajao, pay 100 rupees, chrome kholo, "
                     "delete notes.txt")
    assert out["status"] == "confirm", out
    assert base_goals(panel) == ["gaana bajao", "chrome kholo"], \
        tasks(panel)
    out = say(panel, "nahi")
    assert out["status"] == "confirm", out
    assert "delete notes" in out["answer"], out["answer"]
    assert not any("pay" in g for g in goals(panel)), tasks(panel)
    out = say(panel, "haan")
    assert any("delete" in g for g in goals(panel)), \
        (out, tasks(panel))
    assert not any("pay" in g for g in goals(panel)), tasks(panel)
