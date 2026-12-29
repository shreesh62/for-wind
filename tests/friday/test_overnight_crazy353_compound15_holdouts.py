"""Overnight crazy353: compound round15 holdouts.

Beyond crazy317/335: next/subsequently/thereafter, nantr,
uske-baad-mein, first/second/third and 1st/2nd/3rd
sequencing and Devanagari lagech-nantar collapsed or
deferred the chain; sandi-milali-ki/milalyavar,
hoil-tevha and mauka/mauqa-milne-par conditionals queued
(or gated) live, also as the middle clause of three;
chuk/galti-zali corrections kept the dead words;
connectorless ughadu/vajavu-nako and bajana/kholna-nahi
negation swallowed live siblings; nahitar/athva-konta
(-tari) alternatives dropped a side instead of asking
naming every side; ek-minute-thamb-na, thoda(-sa)/zara
-ruk-jao, hold-on-(for)-a-second, wait-for-a-moment,
do/paanch-sekand-thamb, teen-minute-thamba,
bas-ek-minute-ruko and Devanagari ek-minute-thamb
pause-first queued siblings or named them polluted
(pause-first holds siblings named, unqueued);
without/bina/shivay exclusion and private/guest-window
constraints stayed inside the goal; dus in a me-se
dependent dugna/aadha arithmetic chain queued as work;
direct kayam/hamesha(-ke-liye)/kayamcha standing
approval replies clarified or cancelled every pending
confirm instead of approving them all, manjuri
except/range/fakt approval identity approved the
excepted/dead confirm or clarified instead of binding
except/ranges with the rest still asking, and
question/hypothetical/reported approval shapes stay
inert with the pending confirm restated;
sagle-cancel-fakt-X-nako and fakt/list cancel without
kara cancelled nothing; gated next/subsequently/nantr/
ordinal tails must resolve in order.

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
    ("open chrome next play song next open calculator",
     ["open chrome", "play song", "open calculator"]),
    ("open chrome, next play song, next open calculator",
     ["open chrome", "play song", "open calculator"]),
    ("chrome kholo next gaana bajao next calculator kholo",
     ["chrome kholo", "gaana bajao", "calculator kholo"]),
    ("open chrome, subsequently play song, subsequently open "
     "calculator",
     ["open chrome", "play song", "open calculator"]),
    ("open chrome thereafter play song thereafter open "
     "calculator",
     ["open chrome", "play song", "open calculator"]),
    ("chrome ughad nantr gaana vajav nantr calculator ughad",
     ["chrome kholo", "gaana vajav", "calculator kholo"]),
    ("chrome ughad nantr gaana vajav aani calculator ughad",
     ["chrome kholo", "gaana vajav", "calculator kholo"]),
    ("chrome kholo uske baad mein gaana bajao uske baad mein "
     "calculator kholo",
     ["chrome kholo", "gaana bajao", "calculator kholo"]),
    ("first open chrome second play song third open calculator",
     ["open chrome", "play song", "open calculator"]),
    ("1st chrome kholo 2nd gaana bajao 3rd calculator kholo",
     ["chrome kholo", "gaana bajao", "calculator kholo"]),
    ("क्रोम उघड लगेच नंतर गाणे वाजव लगेच नंतर कॅल्क्युलेटर उघड",
     ["chrome kholo", "gaane bajao", "कॅल्क्युलेटर kholo"]),
])
def test_sequencing_exact_order(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert base_goals(panel) == want, (out, tasks(panel))


# ---- 2. conditional inert, siblings run ----------------------
@pytest.mark.parametrize("text,want", [
    ("sandi milali ki chrome ughad, gaana vajav ani "
     "calculator ughad", ["gaana vajav", "calculator kholo"]),
    ("sandi milalyavar chrome ughad, gaana vajav ani "
     "calculator ughad", ["gaana vajav", "calculator kholo"]),
    ("chrome ughad, sandi milalyavar calculator ughad, "
     "gaana vajav", ["chrome kholo", "gaana vajav"]),
    ("hoil tevha chrome ughad, gaana vajav ani calculator "
     "ughad", ["gaana vajav", "calculator kholo"]),
    ("chrome ughad, hoil tevha calculator ughad, gaana vajav",
     ["chrome kholo", "gaana vajav"]),
    ("chrome kholo, mauka milne par calculator kholo, "
     "gaana bajao", ["chrome kholo", "gaana bajao"]),
    ("chrome kholo, mauqa milne par calculator kholo, "
     "gaana bajao", ["chrome kholo", "gaana bajao"]),
])
def test_conditional_inert_siblings_run(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert base_goals(panel) == want, (out, tasks(panel))


def test_conditional_gated_head_never_gates(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "hoil tevha delete notes.txt, gaana "
                     "vajav ani chrome ughad")
    assert out["status"] != "confirm", out
    assert base_goals(panel) == ["gaana vajav", "chrome kholo"], \
        (out, tasks(panel))


# ---- 3. correction supersedes --------------------------------
@pytest.mark.parametrize("text,want", [
    ("chuk zali calculator ughad ani gaana vajav",
     ["calculator kholo", "gaana vajav"]),
    ("chuk jhali calculator ughad ani gaana vajav",
     ["calculator kholo", "gaana vajav"]),
    ("galti zali calculator ughad ani gaana vajav",
     ["calculator kholo", "gaana vajav"]),
    ("chuk zali calculator kholo aur gaana bajao",
     ["calculator kholo", "gaana bajao"]),
])
def test_correction_supersedes(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert base_goals(panel) == want, (out, tasks(panel))


# ---- 4. negation scope ---------------------------------------
@pytest.mark.parametrize("text,want", [
    ("chrome ughadu nako gaana vajav calculator ughad",
     ["gaana vajav", "calculator kholo"]),
    ("gaana vajavu nako chrome ughad calculator ughad",
     ["chrome kholo", "calculator kholo"]),
    ("chrome kholo gaana bajana nahi calculator kholo",
     ["chrome kholo", "calculator kholo"]),
    ("gaana bajao chrome kholna nahi calculator kholo",
     ["gaana bajao", "calculator kholo"]),
])
def test_negation_scope_siblings(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert base_goals(panel) == want, (out, tasks(panel))
    assert not any("constraint" in g for g in goals(panel)), \
        tasks(panel)


# ---- 5. alternatives ask, naming every side ------------------
@pytest.mark.parametrize("text,sibling,names", [
    ("chrome nahitar calculator konta ughad ani gaana vajav",
     "gaana vajav", ["chrome", "calculator"]),
    ("chrome nahitar calculator konta tari ughad ani gaana "
     "vajav", "gaana vajav", ["chrome", "calculator"]),
    ("chrome athva calculator konta tari ughad ani gaana vajav",
     "gaana vajav", ["chrome", "calculator"]),
])
def test_alternative_asks_sibling_runs(tmp_path, text, sibling,
                                       names):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert base_goals(panel) == [sibling], (out, tasks(panel))
    for name in names:
        assert name in out["answer"].lower(), out["answer"]


# ---- 6. pause-first holds siblings named, unqueued -----------
@pytest.mark.parametrize("text,names,polluted", [
    ("ek minute thamb na chrome ughad ani gaana vajav",
     ["chrome kholo", "gaana vajav"], ["thamb na chrome"]),
    ("thoda ruk jao chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"], ["ruk jao chrome",
                                      "jao chrome"]),
    ("thoda sa ruk jao chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"], ["ruk jao chrome"]),
    ("zara ruk jao chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"], ["ruk jao chrome"]),
    ("hold on a second open chrome and play song",
     ["open chrome", "play song"], ["a second open"]),
    ("hold on for a second open chrome and play song",
     ["open chrome", "play song"], ["for a second open"]),
    ("wait for a moment open chrome and play song",
     ["open chrome", "play song"], ["for a moment open"]),
    ("do sekand thamb chrome ughad ani gaana vajav",
     ["chrome kholo", "gaana vajav"], ["thamb chrome"]),
    ("paanch sekand thamb chrome ughad ani gaana vajav",
     ["chrome kholo", "gaana vajav"], ["thamb chrome"]),
    ("teen minute thamba chrome ughad ani gaana vajav",
     ["chrome kholo", "gaana vajav"], ["thambav chrome"]),
    ("bas ek minute ruko chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"], ["ruko chrome"]),
    ("एक मिनिट थांब क्रोम उघड आणि गाणे वाजव",
     ["chrome kholo", "gaane bajao"], ["thamb chrome"]),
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
    ("play song without sad songs and open chrome",
     ["play song", "open chrome"], "sad"),
    ("play song without ads and open chrome",
     ["play song", "open chrome"], "ads"),
    ("gaana bajao sad gaane bina aur chrome kholo",
     ["gaana bajao", "chrome kholo"], "sad"),
    ("gaana bajao ads ke bina aur chrome kholo",
     ["gaana bajao", "chrome kholo"], "ads"),
    ("gaana vajav dukkhi gaani shivay ani chrome ughad",
     ["gaana vajav", "chrome kholo"], "dukkhi"),
    ("chrome kholo private window me aur gaana bajao",
     ["chrome kholo", "gaana bajao"], "private window"),
    ("chrome ughad private window madhe ani gaana vajav",
     ["chrome kholo", "gaana vajav"], "private window"),
    ("open chrome in private window and play song",
     ["open chrome", "play song"], "private window"),
    ("chrome kholo guest window me aur gaana bajao",
     ["chrome kholo", "gaana bajao"], "guest window"),
    ("open chrome in guest window and play song",
     ["open chrome", "play song"], "guest window"),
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
    ("chaalis me se dus ghatao uska dugna karo aur gaana bajao",
     ["30", "60"], "gaana bajao"),
    ("pachaas me se dus ghatao uska aadha karo aur gaana bajao",
     ["40", "20"], "gaana bajao"),
    ("sau me se dus ghatao uska dugna karo aur gaana bajao",
     ["90", "180"], "gaana bajao"),
    ("sattar me se dus ghatao uska aadha karo aur gaana bajao",
     ["60", "30"], "gaana bajao"),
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
        re.search(r"\b(?:dus|dugna|aadha)\b", g)
        for g in goals(panel)), tasks(panel)


# ---- 9. reported aur-split is inert (pinned neighbours) ------
@pytest.mark.parametrize("text,want", [
    ("tai mhanali chrome ughad ani gaana vajav, calculator "
     "ughad", ["calculator kholo"]),
    ("bhai bola delete notes.txt aur pay 100 rupees, "
     "gaana bajao", ["gaana bajao"]),
    ("आई म्हणाली क्रोम उघड आणि गाणे वाजव, कॅल्क्युलेटर उघड",
     ["कॅल्क्युलेटर kholo"]),
])
def test_reported_aur_split_inert(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert base_goals(panel) == want, (out, tasks(panel))


# ---- 10. approval over three gated ---------------------------
def _three_gated(panel):
    out = say(panel, "delete notes.txt, pay 100 rupees, "
                     "send hi to mom, gaana bajao")
    assert out["status"] == "confirm", out


@pytest.mark.parametrize("reply", [
    "kayam manjuri",
    "hamesha ho",
    "hamesha manjuri",
    "hamesha ke liye ho",
    "kayamcha ho",
    "kayamcha manjuri",
    "sagle kayamcha ho",
])
def test_direct_standing_approval_binds_every_confirm(
        tmp_path, reply):
    panel = make_panel(tmp_path)
    _three_gated(panel)
    out = say(panel, reply)
    assert "Previous confirm cancelled" not in out["answer"], out
    for name in ("delete", "pay", "send"):
        assert any(name in g for g in goals(panel)), \
            (out, tasks(panel))


@pytest.mark.parametrize("reply,kept,excepted", [
    ("dusra sodun sagle manjuri", ["delete", "send"], "pay 100"),
    ("pahila sodun sagle manjuri", ["pay", "send"],
     "delete notes"),
    ("tisra sodun sagle manjuri", ["delete", "pay"], "send hi"),
    ("1 te 2 manjuri", ["delete", "pay"], "send hi"),
    ("pahile don manjuri", ["delete", "pay"], "send hi"),
    ("shevatche don manjuri", ["pay", "send"], "delete notes"),
])
def test_except_range_manjuri_still_asks(tmp_path, reply, kept,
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


@pytest.mark.parametrize("reply,kept,dead", [
    ("sagle manjuri fakt pahila nahi", ["pay", "send"],
     ["delete"]),
    ("sagle manjuri fakt tisra nahi", ["delete", "pay"],
     ["send"]),
    ("fakt pahile don manjuri", ["delete", "pay"], ["send"]),
])
def test_manjuri_identity_three(tmp_path, reply, kept, dead):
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


@pytest.mark.parametrize("reply", [
    "kya sagle ho?",
    "sagle ho ka?",
    "agar sagle ho toh",
    "manjuri ka?",
])
def test_inert_approval_shapes_keep_pending(tmp_path, reply):
    panel = make_panel(tmp_path)
    _three_gated(panel)
    out = say(panel, reply)
    assert out["status"] == "confirm", out
    assert "delete notes" in out["answer"], out["answer"]
    assert base_goals(panel) == ["gaana bajao"], \
        (out, tasks(panel))
    out = say(panel, "haan")
    assert any("delete" in g for g in goals(panel)), \
        (out, tasks(panel))
    assert "pay 100" in out["answer"], out["answer"]


# ---- 11. cancel identity -------------------------------------
def _three(panel):
    say(panel, "gaana bajao aur chrome kholo aur calculator kholo")


@pytest.mark.parametrize("reply,killed,kept", [
    ("sagle cancel fakt tisra nako",
     ["gaana bajao", "chrome kholo"], ["calculator kholo"]),
    ("sagle cancel fakt pahila nako",
     ["chrome kholo", "calculator kholo"], ["gaana bajao"]),
    ("fakt dusra ani tisra cancel",
     ["chrome kholo", "calculator kholo"], ["gaana bajao"]),
    ("fakt pahila ani dusra cancel",
     ["gaana bajao", "chrome kholo"], ["calculator kholo"]),
    ("dusra ani tisra cancel",
     ["chrome kholo", "calculator kholo"], ["gaana bajao"]),
    ("pahila ani dusra cancel",
     ["gaana bajao", "chrome kholo"], ["calculator kholo"]),
])
def test_cancel_identity_no_kara(tmp_path, reply, killed, kept):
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
def test_gated_next_tail_pair_order(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "open chrome next delete notes.txt next "
                     "pay 100 rupees")
    assert out["status"] == "confirm", out
    assert "delete notes" in out["answer"], out["answer"]
    assert base_goals(panel) == ["open chrome"], tasks(panel)
    out = say(panel, "nahi")
    assert out["status"] == "confirm", out
    assert "pay 100" in out["answer"], out["answer"]
    assert not any("delete" in g for g in goals(panel)), \
        tasks(panel)
    out = say(panel, "haan")
    assert any("pay 100" in g for g in goals(panel)), \
        (out, tasks(panel))


def test_gated_subsequently_tail_pair_order(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "open chrome subsequently delete "
                     "notes.txt subsequently pay 100 rupees")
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


def test_gated_nantr_tail_pair_order(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "chrome ughad nantr delete notes.txt "
                     "nantr pay 100 rupees")
    assert out["status"] == "confirm", out
    assert "delete notes" in out["answer"], out["answer"]
    assert base_goals(panel) == ["chrome kholo"], tasks(panel)
    out = say(panel, "nahi")
    assert out["status"] == "confirm", out
    assert "pay 100" in out["answer"], out["answer"]
    out = say(panel, "haan")
    assert any("pay 100" in g for g in goals(panel)), \
        (out, tasks(panel))


def test_gated_ordinal_en_tail_pair_order(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "first open chrome second delete "
                     "notes.txt third pay 100 rupees")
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
