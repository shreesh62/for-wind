"""Overnight crazy335: compound round14 holdouts.

Beyond crazy300/317: lagech(-nantar)/tyanantarach/
afterwards/baad-me sequencing polluted goals, collapsed
or deferred the whole chain; jamel-tevha/vel-milel-tevha/
vel-milalyavar conditionals queued (or gated) live, also
as the middle clause of three; nahi-dusra-wala,
chukicha/chukun-bollo and X-wala-nahi-Y-wala corrections
kept the superseded words or dropped the live clause;
verb-mat negation became a sibling constraint and
connectorless mat clauses swallowed live siblings;
roman athva and triple nahitar/athva alternatives queued
or dropped sides instead of asking naming every side;
wait-a-little/bit, thoda(-sa)-wait-karo, do/paanch-minute
-thamb, zara-thamba, ruk-jao and Devanagari thoda-thamb
pause-first queued siblings, while ek-minute/sekand-ruko
and hold-on-for-a-moment held them but named them
polluted (pause-first holds siblings named, unqueued);
only/except/sodun/chhod-ke and new/nayi/navi-window
constraints stayed inside the goal; sau-me-se dependent
uska-aadha and panchvis tyatun-vaja arithmetic fell to
the model lane or queued as work; direct saglyanna/
manjuri/approve-all and kayam standing approval replies
cancelled every pending confirm instead of approving
them all, fakt-except/bakiche/range/shevatche-don/
trailing-fakt approval identity clarified or queued the
reply, and question/hypothetical/reported approval
shapes lost the pending confirm from the answer instead
of staying inert with it restated; sagle-cancel-fakt-X
-nako, sodun-bakiche and bakiche-cancel-sodun cancel
identity cancelled nothing; gated lagech/baad-me tails
must resolve in order.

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
    ("chrome ughad lagech nantar gaana vajav lagech nantar "
     "calculator ughad",
     ["chrome kholo", "gaana vajav", "calculator kholo"]),
    ("chrome ughad lagech gaana vajav lagech calculator ughad",
     ["chrome kholo", "gaana vajav", "calculator kholo"]),
    ("chrome ughad, tyanantarach gaana vajav, tyanantarach "
     "calculator ughad",
     ["chrome kholo", "gaana vajav", "calculator kholo"]),
    ("open chrome, afterwards play song, afterwards open "
     "calculator",
     ["open chrome", "play song", "open calculator"]),
    ("open chrome then afterwards play song then afterwards "
     "open calculator",
     ["open chrome", "play song", "open calculator"]),
    ("chrome kholo baad me gaana bajao baad me calculator "
     "kholo",
     ["chrome kholo", "gaana bajao", "calculator kholo"]),
    ("क्रोम उघड त्यानंतर गाणे वाजव त्यानंतर कॅल्क्युलेटर उघड",
     ["chrome kholo", "gaane bajao", "कॅल्क्युलेटर kholo"]),
    ("chrome kholo turant baad gaana bajao turant baad "
     "calculator kholo",
     ["chrome kholo", "gaana bajao", "calculator kholo"]),
])
def test_sequencing_exact_order(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert base_goals(panel) == want, (out, tasks(panel))


# ---- 2. conditional inert, siblings run ----------------------
@pytest.mark.parametrize("text,want", [
    ("jamel tevha chrome ughad, gaana vajav ani calculator "
     "ughad", ["gaana vajav", "calculator kholo"]),
    ("vel milel tevha chrome ughad, gaana vajav ani "
     "calculator ughad", ["gaana vajav", "calculator kholo"]),
    ("vel milalyavar chrome ughad, gaana vajav ani "
     "calculator ughad", ["gaana vajav", "calculator kholo"]),
    ("chrome ughad, vel milala ki calculator ughad, gaana "
     "vajav", ["chrome kholo", "gaana vajav"]),
    ("chrome ughad, jamel tevha calculator ughad, gaana "
     "vajav", ["chrome kholo", "gaana vajav"]),
    ("gaana vajav, vel milalyavar chrome ughad, calculator "
     "ughad", ["gaana vajav", "calculator kholo"]),
])
def test_conditional_inert_siblings_run(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert base_goals(panel) == want, (out, tasks(panel))


def test_conditional_gated_head_never_gates(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "jamel tevha delete notes.txt, gaana "
                     "vajav ani chrome ughad")
    assert out["status"] != "confirm", out
    assert base_goals(panel) == ["gaana vajav", "chrome kholo"], \
        (out, tasks(panel))


# ---- 3. correction supersedes --------------------------------
@pytest.mark.parametrize("text,want", [
    ("nahi dusra wala calculator kholo aur gaana bajao",
     ["calculator kholo", "gaana bajao"]),
    ("नाही दुसरा वाला कॅल्क्युलेटर उघड आणि गाणे वाजव",
     ["कॅल्क्युलेटर kholo", "gaane bajao"]),
    ("chukicha bollo calculator ughad ani gaana vajav",
     ["calculator kholo", "gaana vajav"]),
    ("chukun bollo calculator ughad ani gaana vajav",
     ["calculator kholo", "gaana vajav"]),
    ("chrome wala nahi calculator wala kholo aur gaana bajao",
     ["calculator kholo", "gaana bajao"]),
    ("nahi te nako dusra wala calculator kholo aur gaana "
     "bajao", ["calculator kholo", "gaana bajao"]),
    ("sorry chrome nahi calculator kholo aur gaana bajao",
     ["calculator kholo", "gaana bajao"]),
])
def test_correction_supersedes(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert base_goals(panel) == want, (out, tasks(panel))


# ---- 4. negation scope ---------------------------------------
@pytest.mark.parametrize("text,want", [
    ("chrome kholo mat gaana bajao aur calculator kholo",
     ["gaana bajao", "calculator kholo"]),
    ("chrome mat kholna gaana mat bajana, calculator kholo",
     ["calculator kholo"]),
    ("chrome kholo gaana mat bajao calculator kholo",
     ["chrome kholo", "calculator kholo"]),
    ("gaana bajao chrome mat kholo calculator kholo",
     ["gaana bajao", "calculator kholo"]),
    ("chrome kholo gaana mat bajao aur calculator kholo",
     ["chrome kholo", "calculator kholo"]),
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
    ("chrome athva calculator ughad ani gaana vajav",
     "gaana vajav", ["chrome", "calculator"]),
    ("chrome athva calculator athva notepad ughad ani gaana "
     "vajav", "gaana vajav",
     ["chrome", "calculator", "notepad"]),
    ("chrome nahitar calculator nahitar notepad ughad ani "
     "gaana vajav", "gaana vajav",
     ["chrome", "calculator", "notepad"]),
    ("chrome kivha calculator ughad ani gaana vajav",
     "gaana vajav", ["chrome", "calculator"]),
    ("open either chrome or calculator and play song",
     "play song", ["chrome", "calculator"]),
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
    ("wait a little open chrome and play song",
     ["open chrome", "play song"], ["a little open"]),
    ("wait a bit open chrome and play song",
     ["open chrome", "play song"], ["a bit open"]),
    ("thoda wait karo chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"], ["karo chrome"]),
    ("thoda sa wait karo chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"], ["karo chrome"]),
    ("do minute thamb chrome ughad ani gaana vajav",
     ["chrome kholo", "gaana vajav"], ["thamb chrome"]),
    ("paanch minute thamb chrome ughad ani gaana vajav",
     ["chrome kholo", "gaana vajav"], ["thamb chrome"]),
    ("ek minute ruko chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"], ["ruko chrome"]),
    ("ek sekand ruko chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"], ["ruko chrome"]),
    ("hold on for a moment open chrome and play song",
     ["open chrome", "play song"], ["for a moment open"]),
    ("zara thamba chrome ughad ani gaana vajav",
     ["chrome kholo", "gaana vajav"], ["thambav chrome"]),
    ("ruk jao chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"], ["ruk jao chrome"]),
    ("थोडं थांब क्रोम उघड आणि गाणे वाजव",
     ["chrome kholo", "gaane bajao"], ["thamb chrome"]),
    ("ek minute thamba chrome ughad ani gaana vajav",
     ["chrome kholo", "gaana vajav"], ["thambav chrome"]),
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
    ("play song only old songs and open chrome",
     ["play song", "open chrome"], "old songs"),
    ("gaana bajao except sad songs aur chrome kholo",
     ["gaana bajao", "chrome kholo"], "sad"),
    ("play song except sad ones and open chrome",
     ["play song", "open chrome"], "sad"),
    ("gaana vajav dukkhi gaani sodun ani chrome ughad",
     ["gaana vajav", "chrome kholo"], "dukkhi"),
    ("gaana bajao sad gaane chhod ke aur chrome kholo",
     ["gaana bajao", "chrome kholo"], "sad"),
    ("open chrome in a new window and play song",
     ["open chrome", "play song"], "new window"),
    ("chrome kholo nayi window me aur gaana bajao",
     ["chrome kholo", "gaana bajao"], "nayi window"),
    ("chrome ughad navi window madhe ani gaana vajav",
     ["chrome kholo", "gaana vajav"], "navi window"),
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
    ("sau me se chalis ghatao uska aadha karo aur gaana bajao",
     ["60", "30"], "gaana bajao"),
    ("sau me se chalis ghatao uska aadha aur gaana bajao",
     ["60", "30"], "gaana bajao"),
    ("panchvis adhik panchvis kiti tyatun daha vaja ani "
     "gaana vajav", ["50", "40"], "gaana vajav"),
    ("panchvis adhik panchvis kiti tyatun daha vaja kar ani "
     "gaana vajav", ["50", "40"], "gaana vajav"),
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
        re.search(r"\b(?:aadha|tyatun|panchvis)\b", g)
        for g in goals(panel)), tasks(panel)


# ---- 9. reported aur-split is inert --------------------------
@pytest.mark.parametrize("text,want", [
    ("aai mhanali chrome ughad ani gaana vajav, calculator "
     "ughad", ["calculator kholo"]),
    ("mummy boli chrome kholo aur gaana bajao, calculator "
     "kholo", ["calculator kholo"]),
    ("kaka mhanale chrome ughad ani gaana vajav, calculator "
     "ughad", ["calculator kholo"]),
    ("baba mhanale delete notes.txt ani pay 100 rupees, "
     "gaana vajav", ["gaana vajav"]),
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
    "saglyanna manjuri dya",
    "manjuri dya saglyanna",
    "saglyanna ho",
    "kayam manjuri dya",
    "kayam ho",
    "sagle kayam ho",
    "approve all",
    "manjuri dya sagle",
])
def test_direct_all_approval_binds_every_confirm(tmp_path,
                                                 reply):
    panel = make_panel(tmp_path)
    _three_gated(panel)
    out = say(panel, reply)
    assert "Previous confirm cancelled" not in out["answer"], out
    for name in ("delete", "pay", "send"):
        assert any(name in g for g in goals(panel)), \
            (out, tasks(panel))


@pytest.mark.parametrize("reply", [
    "saglyanna nakar dya",
    "nakar dya saglyanna",
])
def test_direct_all_deny_binds_every_confirm(tmp_path, reply):
    panel = make_panel(tmp_path)
    _three_gated(panel)
    out = say(panel, reply)
    assert out["status"] != "confirm", out
    assert base_goals(panel) == ["gaana bajao"], \
        (out, tasks(panel))


@pytest.mark.parametrize("reply,kept,excepted", [
    ("fakt pahila sodun sagle ho", ["pay", "send"],
     "delete notes"),
    ("pahila sodun bakiche ho", ["pay", "send"],
     "delete notes"),
    ("dusra sodun bakiche ho", ["delete", "send"], "pay 100"),
    ("tisra sodun bakiche ho", ["delete", "pay"], "send hi"),
    ("sagle ho dusra sodun", ["delete", "send"], "pay 100"),
    ("bakiche ho pahila sodun", ["pay", "send"],
     "delete notes"),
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


@pytest.mark.parametrize("reply,kept,asks", [
    ("1 te 2 ho", ["delete", "pay"], "send hi"),
    ("2 te 3 ho", ["pay", "send"], "delete notes"),
    ("pahila te dusra ho", ["delete", "pay"], "send hi"),
    ("shevatche don ho", ["pay", "send"], "delete notes"),
])
def test_range_approval_rest_still_asks(tmp_path, reply, kept,
                                        asks):
    panel = make_panel(tmp_path)
    _three_gated(panel)
    out = say(panel, reply)
    for name in kept:
        assert any(name in g for g in goals(panel)), \
            (out, tasks(panel))
    assert "Previous confirm cancelled" not in out["answer"], out
    assert out["status"] == "confirm", out
    assert asks in out["answer"], out["answer"]
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out


@pytest.mark.parametrize("reply,kept,dead", [
    ("fakt shevatche don ho", ["pay", "send"], ["delete"]),
    ("shevatche don confirm pahila cancel", ["pay", "send"],
     ["delete"]),
    ("2 ani 3 fakt ho", ["pay", "send"], ["delete"]),
    ("sagle ho fakt pahila nahi", ["pay", "send"], ["delete"]),
    ("sagle manjuri fakt dusra nahi", ["delete", "send"],
     ["pay"]),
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


@pytest.mark.parametrize("reply", [
    "kya dusra ho?",
    "dusra ho ka?",
    "agar dusra ho toh",
    "didi boli dusra ho",
    "baba mhanale sagle ho",
    "dusra ho tar chalel ka",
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
    ("sagle cancel kara fakt dusra nako",
     ["gaana bajao", "calculator kholo"], ["chrome kholo"]),
    ("sagle cancel kara fakt pahila nako",
     ["chrome kholo", "calculator kholo"], ["gaana bajao"]),
    ("dusra sodun sagle cancel",
     ["gaana bajao", "calculator kholo"], ["chrome kholo"]),
    ("bakiche cancel kara pahila sodun",
     ["chrome kholo", "calculator kholo"], ["gaana bajao"]),
    ("dusra sodun bakiche cancel kara",
     ["gaana bajao", "calculator kholo"], ["chrome kholo"]),
])
def test_cancel_identity_except(tmp_path, reply, killed, kept):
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
def test_gated_lagech_tail_pair_order(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "chrome ughad lagech nantar delete "
                     "notes.txt lagech nantar pay 100 rupees")
    assert out["status"] == "confirm", out
    assert "delete notes" in out["answer"], out["answer"]
    assert base_goals(panel) == ["chrome kholo"], tasks(panel)
    out = say(panel, "nahi")
    assert out["status"] == "confirm", out
    assert "pay 100" in out["answer"], out["answer"]
    assert not any("delete" in g for g in goals(panel)), \
        tasks(panel)
    out = say(panel, "haan")
    assert any("pay 100" in g for g in goals(panel)), \
        (out, tasks(panel))


def test_gated_baad_me_tail_pair_order(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "chrome kholo baad me delete notes.txt "
                     "baad me pay 100 rupees")
    assert out["status"] == "confirm", out
    assert "delete notes" in out["answer"], out["answer"]
    assert base_goals(panel) == ["chrome kholo"], tasks(panel)
    out = say(panel, "nahi")
    assert out["status"] == "confirm", out
    assert "pay 100" in out["answer"], out["answer"]
    out = say(panel, "haan")
    assert any("pay 100" in g for g in goals(panel)), \
        (out, tasks(panel))


def test_gated_afterwards_tail_pair_order(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "open chrome, afterwards delete "
                     "notes.txt, afterwards pay 100 rupees")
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
