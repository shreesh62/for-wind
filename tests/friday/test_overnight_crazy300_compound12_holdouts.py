"""Overnight crazy300: compound round12 holdouts.

Beyond crazy208/228/244/262/283: mag-tyanantar, pehle-uske-
baad-sabse-aakhir, ampersand, first-next-last and nantarach
sequencing collapsed or polluted goal names (and gated
nantarach/&/first-next-last tails confirmed as one blob);
shakya-jhalyas, in-case, Devanagari vel-milala-tar and
trailing time-mila-toh / vel-milali-tar conditionals queued
or gated live beside siblings; nahi-re, galti-ho-gayi,
chuko/Devanagari-chuklo, chrome-hatao, replace-with,
mera-matlab-tha, chrome-badlun, galti-se-bola and bhool-gaya
corrections kept the superseded clause (hatao even gated);
no-chrome-please became a constraint on the sibling and
ughadu-naka negation collapsed the compound; Marathi ki/ka,
Devanagari athwa, paiki-ek and me-se-koi-ek alternatives
queued one/both sides instead of asking; thoda-ruk, zara-
thahro, one-sec, hang-on, wait-a-moment, bas-ek-minute,
Devanagari thamba, paanch-minute-ruko, ruka, hold-on-a-sec,
ek-minute-thahro, zara-sa-ruko, thodi-der-ruko and wait-wait
pause-first queued or name-polluted its siblings; pan-halu,
sirf-hindi-gaane, offline-mode, volume-ke-neeche, fakta-
junya and lekin-purane-gaane-hi constraints split, stayed
in the goal or collapsed the compound; dependent tisra/
teesra/chautha-hissa and answer-la-daha-milav arithmetic,
sattar/vis/navvad spellings and do/teen-sau-pachas compounds
fell to the model lane or queued as work; baba/papa-bole
reported aur-splits leaked live; approval identity over
three gated clauses (pehla-aur-teesra-ho-dusra-nahi, 1-aur-3,
pahila-ani-tisra, dusra-sodun-sagle, fakt-pahila-ani-
shevatcha, pehle-do-ho-aakhri-nahi, dusra-ani-tisra,
Devanagari digits) cancelled/clarified/queued the reply;
cancel ranges (1-te-2, pehle-se-dusre-tak, dusre-se-aakhri-
tak, pahila-te-dusra, Devanagari digit list) queued instead
of binding live tasks; gated tails must resolve in order.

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
    ("chrome ughad mag tyanantar gaana vajav mag tyanantar "
     "calculator ughad",
     ["chrome kholo", "gaana vajav", "calculator kholo"]),
    ("pehle chrome kholo uske baad gaana bajao sabse aakhir me "
     "calculator kholo",
     ["chrome kholo", "gaana bajao", "calculator kholo"]),
    ("chrome kholo & gaana bajao & calculator kholo",
     ["chrome kholo", "gaana bajao", "calculator kholo"]),
    ("first chrome kholo next gaana bajao last calculator kholo",
     ["chrome kholo", "gaana bajao", "calculator kholo"]),
    ("chrome ughad nantarach gaana vajav nantarach calculator "
     "ughad",
     ["chrome kholo", "gaana vajav", "calculator kholo"]),
])
def test_sequencing_exact_order(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert base_goals(panel) == want, (out, tasks(panel))


# ---- 2. conditional inert, siblings run ----------------------
@pytest.mark.parametrize("text,want", [
    ("shakya jhalyas chrome ughad, gaana vajav ani calculator "
     "ughad", ["gaana vajav", "calculator kholo"]),
    ("in case time mile chrome kholo, gaana bajao aur "
     "calculator kholo", ["gaana bajao", "calculator kholo"]),
    ("वेळ मिळाला तर क्रोम उघड, गाणे वाजव आणि कॅल्क्युलेटर उघड",
     ["gaane bajao", "कॅल्क्युलेटर kholo"]),
    ("chrome kholo time mila toh, gaana bajao aur calculator "
     "kholo", ["gaana bajao", "calculator kholo"]),
    ("chrome ughad vel milali tar, gaana vajav ani calculator "
     "ughad", ["gaana vajav", "calculator kholo"]),
])
def test_conditional_inert_siblings_run(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert base_goals(panel) == want, (out, tasks(panel))


@pytest.mark.parametrize("text", [
    "shakya jhalyas delete notes.txt, gaana vajav ani chrome "
    "ughad",
    "in case delete notes.txt, gaana bajao aur chrome kholo",
])
def test_conditional_gated_head_never_gates(tmp_path, text):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert not any("delete" in g for g in goals(panel)), \
        (out, tasks(panel))
    assert len(base_goals(panel)) == 2, (out, tasks(panel))


# ---- 3. correction supersedes --------------------------------
@pytest.mark.parametrize("text,want", [
    ("chrome nahi re calculator ughad ani gaana vajav",
     ["calculator kholo", "gaana vajav"]),
    ("galti ho gayi calculator kholo aur gaana bajao",
     ["calculator kholo", "gaana bajao"]),
    ("chuko calculator ughad ani gaana vajav",
     ["calculator kholo", "gaana vajav"]),
    ("chrome hatao calculator kholo aur gaana bajao",
     ["calculator kholo", "gaana bajao"]),
    ("replace chrome with calculator and play song",
     ["calculator kholo", "play song"]),
    ("चुकलो कॅल्क्युलेटर उघड आणि गाणे वाजव",
     ["कॅल्क्युलेटर kholo", "gaane bajao"]),
    ("mera matlab tha calculator kholo aur gaana bajao",
     ["calculator kholo", "gaana bajao"]),
    ("chrome badlun calculator ughad ani gaana vajav",
     ["calculator kholo", "gaana vajav"]),
    ("galti se bola calculator kholo aur gaana bajao",
     ["calculator kholo", "gaana bajao"]),
    ("bhool gaya calculator kholo aur gaana bajao",
     ["calculator kholo", "gaana bajao"]),
])
def test_correction_supersedes(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert base_goals(panel) == want, (out, tasks(panel))


# ---- 4. negation scope ---------------------------------------
@pytest.mark.parametrize("text,want", [
    ("chrome ughadu naka, gaana vajav ani calculator ughad",
     ["gaana vajav", "calculator kholo"]),
])
def test_negation_scope_siblings(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert base_goals(panel) == want, (out, tasks(panel))


def test_negation_not_sibling_constraint(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "no chrome please, play song and open "
                     "calculator")
    assert goals(panel) == ["play song", "open calculator"], \
        (out, tasks(panel))


# ---- 5. alternatives ask -------------------------------------
@pytest.mark.parametrize("text,sibling", [
    ("chrome ki calculator ughad ani gaana vajav",
     "gaana vajav"),
    ("chrome ka calculator ughad ani gaana vajav",
     "gaana vajav"),
    ("क्रोम अथवा कॅल्क्युलेटर उघड आणि गाणे वाजव", "gaane bajao"),
    ("chrome aani calculator paiki ek ughad ani gaana vajav",
     "gaana vajav"),
    ("chrome aur calculator me se koi ek kholo aur gaana "
     "bajao", "gaana bajao"),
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
    ("thoda ruk chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"]),
    ("zara thahro chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"]),
    ("one sec open chrome and play song",
     ["open chrome", "play song"]),
    ("hang on open chrome and play song",
     ["open chrome", "play song"]),
    ("wait a moment open chrome and play song",
     ["open chrome", "play song"]),
    ("bas ek minute chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"]),
    ("थांबा क्रोम उघड आणि गाणे वाजव",
     ["chrome kholo", "gaane bajao"]),
    ("paanch minute ruko chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"]),
    ("ruka chrome ughad ani gaana vajav",
     ["chrome kholo", "gaana vajav"]),
    ("hold on a sec open chrome and play song",
     ["open chrome", "play song"]),
    ("ek minute thahro chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"]),
    ("zara sa ruko chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"]),
    ("thodi der ruko chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"]),
    ("wait wait chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"]),
])
def test_pause_first_holds_siblings(tmp_path, text, names):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] == "paused", out
    assert goals(panel) == [], (out, tasks(panel))
    for name in names:
        assert name in out["answer"], out["answer"]


# ---- 7. constraints bind -------------------------------------
@pytest.mark.parametrize("text,want,cons", [
    ("gaana vajav pan halu vajav ani chrome ughad",
     ["gaana vajav", "chrome kholo"], "halu"),
    ("gaana bajao sirf hindi gaane aur chrome kholo",
     ["gaana bajao", "chrome kholo"], "hindi"),
    ("chrome kholo offline mode me aur gaana bajao",
     ["chrome kholo", "gaana bajao"], "offline"),
    ("gaana bajao volume 50 ke neeche rakho aur chrome kholo",
     ["gaana bajao", "chrome kholo"], "50"),
    ("gaana vajav fakta junya gaanyan madhun ani chrome ughad",
     ["gaana vajav", "chrome kholo"], "junya"),
    ("gaana bajao lekin purane gaane hi aur chrome kholo",
     ["gaana bajao", "chrome kholo"], "purane"),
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
    ("navvad bhagile teen kiti tyacha tisra hissa kar ani "
     "gaana vajav", ["30", "10"], "gaana vajav"),
    ("sau me se das ghatao bache hue ka teesra hissa karo aur "
     "gaana bajao", ["90", "30"], "gaana bajao"),
    ("shambhar bhagile chaar kiti tyacha chautha hissa kar ani "
     "gaana vajav", ["25"], "gaana vajav"),
    ("sau me se bees ghatao bache hue ka chautha hissa karo "
     "aur gaana bajao", ["80", "20"], "gaana bajao"),
    ("sattar madhun vis vaja kiti tyat daha milav ani gaana "
     "vajav", ["50", "60"], "gaana vajav"),
    ("do sau pachas me se pachas ghatao aur gaana bajao",
     ["200"], "gaana bajao"),
    ("teen sau pachas me se pachas ghatao aur gaana bajao",
     ["300"], "gaana bajao"),
    ("navvad madhun vis vaja kiti ani gaana vajav",
     ["70"], "gaana vajav"),
    ("pannas adhik pannas kiti answer la daha milav ani gaana "
     "vajav", ["100", "110"], "gaana vajav"),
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
        re.search(r"\b(?:hissa|tisra|teesra|chautha|milav|"
                  r"sattar|navvad)\b", g)
        for g in goals(panel)), tasks(panel)


# ---- 9. reported aur-split is inert --------------------------
@pytest.mark.parametrize("text,want", [
    ("baba bole chrome kholo aur gaana bajao, calculator "
     "kholo", ["calculator kholo"]),
    ("papa bole chrome kholo aur gaana bajao, calculator "
     "kholo", ["calculator kholo"]),
])
def test_reported_aur_split_inert(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert base_goals(panel) == want, (out, tasks(panel))


# ---- 10. approval identity over three gated ------------------
def _three_gated(panel):
    out = say(panel, "delete notes.txt, pay 100 rupees, "
                     "send hi to mom, gaana bajao")
    assert out["status"] == "confirm", out


@pytest.mark.parametrize("reply,kept,dead", [
    ("pehla aur teesra ho dusra nahi",
     ["delete", "send"], ["pay"]),
    ("1 aur 3 confirm 2 cancel", ["delete", "send"], ["pay"]),
    ("pahila ani tisra ho dusra nako",
     ["delete", "send"], ["pay"]),
    ("fakt pahila ani shevatcha ho",
     ["delete", "send"], ["pay"]),
    ("pehle do ho aakhri nahi", ["delete", "pay"], ["send"]),
    ("dusra ani tisra ho pahila nako",
     ["pay", "send"], ["delete"]),
    ("१ आणि ३ हो २ नाही", ["delete", "send"], ["pay"]),
])
def test_approval_identity_three(tmp_path, reply, kept, dead):
    panel = make_panel(tmp_path)
    _three_gated(panel)
    out = say(panel, reply)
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


def test_except_middle_approval_still_asks(tmp_path):
    panel = make_panel(tmp_path)
    _three_gated(panel)
    out = say(panel, "dusra sodun sagle ho")
    assert any("delete" in g for g in goals(panel)), \
        (out, tasks(panel))
    assert any("send" in g for g in goals(panel)), \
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


# ---- 11. cancel identity ranges ------------------------------
def _three(panel):
    say(panel, "gaana bajao aur chrome kholo aur calculator kholo")


@pytest.mark.parametrize("reply,killed,kept", [
    ("1 te 2 cancel kara",
     ["gaana bajao", "chrome kholo"], ["calculator kholo"]),
    ("pehle se dusre tak cancel karo",
     ["gaana bajao", "chrome kholo"], ["calculator kholo"]),
    ("dusre se aakhri tak cancel karo",
     ["chrome kholo", "calculator kholo"], ["gaana bajao"]),
    ("pahila te dusra cancel kara",
     ["gaana bajao", "chrome kholo"], ["calculator kholo"]),
    ("२ आणि ३ cancel kara",
     ["chrome kholo", "calculator kholo"], ["gaana bajao"]),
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
def test_gated_nantarach_tail_pair_order(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "gaana bajao nantarach delete notes.txt "
                     "nantarach pay 100 rupees")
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


def test_gated_ampersand_middle_tail_runs(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "chrome kholo & delete notes.txt & "
                     "gaana bajao")
    assert out["status"] == "confirm", out
    assert "delete notes" in out["answer"], out["answer"]
    assert base_goals(panel) == ["chrome kholo", "gaana bajao"], \
        tasks(panel)
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert not any("delete" in g for g in goals(panel)), \
        tasks(panel)


def test_gated_first_next_last_order(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "first gaana bajao next delete notes.txt "
                     "last pay 100 rupees")
    assert out["status"] == "confirm", out
    assert "delete notes" in out["answer"], out["answer"]
    assert base_goals(panel) == ["gaana bajao"], tasks(panel)
    out = say(panel, "haan")
    assert out["status"] == "confirm", out
    assert "pay 100" in out["answer"], out["answer"]
    assert any("delete" in g for g in goals(panel)), tasks(panel)
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert not any("pay" in g for g in goals(panel)), tasks(panel)
