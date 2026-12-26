"""Overnight crazy228: compound round8 holdouts.

Beyond crazy189/208: tasech/uske-baad/tyanantar/va/evam/plus/
dash/newline/aakhir-me/shevti/finally connectors (EN/HI/MR/
Devanagari) collapsed clauses into one goal; warna/nahitar/
else, paus-nasel-tar, yeiparyant and trailing-jab conditionals
queued as live work beside siblings; balki/aivaji/ke-bajaye/
rather corrections kept the superseded clause/amount, and a
trailing recipient/file negation polluted the confirm;
bina/shivay, zaroorat/garaj-nahi and a no-comma mat-head
swallowed siblings; ya/kinva alternatives queued instead of
asking; quoted message bodies split on their inner aur and
swallowed the live sibling, song titles split on and; and
approval replies mixing named yes+no, tisra/shevatcha/aakhri/
numbered wala, Devanagari named, donhi/sarva/doghe/kahi,
keval/only, haan-haan and named-yes-plus-new-clause cancelled
or clarified instead of binding their own confirm.  Cancel
identity: shevatcha/donhi named tasks.

Fakes/tmp only; voice off, T21 gated, no sends/payments/
deletes executed (gated clauses reach confirm/waiting only).
"""
from __future__ import annotations

import os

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


# ---- 1. new connectors / separators --------------------------
@pytest.mark.parametrize("text,want", [
    ("gaana bajao tasech chrome ughad tasech calculator ughad",
     ["gaana bajao", "chrome kholo", "calculator kholo"]),
    ("gaana bajao uske baad chrome kholo uske baad "
     "calculator kholo",
     ["gaana bajao", "chrome kholo", "calculator kholo"]),
    ("gaana vajav tyanantar chrome ughad tyanantar "
     "calculator ughad",
     ["gaana vajav", "chrome kholo", "calculator kholo"]),
    ("gaana bajao - chrome kholo - calculator kholo",
     ["gaana bajao", "chrome kholo", "calculator kholo"]),
    ("gaana bajao\nchrome kholo\ncalculator kholo",
     ["gaana bajao", "chrome kholo", "calculator kholo"]),
    ("play song plus open chrome plus open calculator",
     ["play song", "open chrome", "open calculator"]),
    ("gaana bajao va chrome kholo va calculator kholo",
     ["gaana bajao", "chrome kholo", "calculator kholo"]),
    ("gaana bajao evam chrome kholo evam calculator kholo",
     ["gaana bajao", "chrome kholo", "calculator kholo"]),
    ("pehle gaana bajao phir chrome kholo aakhir me "
     "calculator kholo",
     ["gaana bajao", "chrome kholo", "calculator kholo"]),
    ("aadhi gaana vajav mag chrome ughad shevti "
     "calculator ughad",
     ["gaana vajav", "chrome kholo", "calculator kholo"]),
    ("first play song then open chrome finally open calculator",
     ["play song", "open chrome", "open calculator"]),
    ("गाना बजाओ तसेच क्रोम उघड तसेच कैलकुलेटर उघड",
     ["gaana bajao", "chrome kholo", "कैलकुलेटर kholo"]),
    ("गाना बजाओ उसके बाद क्रोम खोलो उसके बाद कैलकुलेटर खोलो",
     ["gaana bajao", "chrome kholo", "कैलकुलेटर kholo"]),
    ("गाना वाजव त्यानंतर क्रोम उघड त्यानंतर कॅल्क्युलेटर उघड",
     ["gaana bajao", "chrome kholo", "कॅल्क्युलेटर kholo"]),
    ("gaana bajao, uske saath chrome kholo, calculator kholo",
     ["gaana bajao", "chrome kholo", "calculator kholo"]),
    ("gaana vajav, tyasobat chrome ughad, calculator ughad",
     ["gaana vajav", "chrome kholo", "calculator kholo"]),
    ("gaana bajao aur bhi chrome kholo aur calculator kholo",
     ["gaana bajao", "chrome kholo", "calculator kholo"]),
    ("screenshot lo aur gaana bajao aur chrome kholo",
     ["screenshot lo", "gaana bajao", "chrome kholo"]),
])
def test_new_connectors_keep_identities(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert goals(panel) == want, (out, tasks(panel))


def test_quoted_message_body_not_split_sibling_survives(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, 'mom ko "gaana bajao aur chrome kholo" '
                     'bhejo aur calculator kholo')
    assert out["status"] == "confirm", out
    assert "gaana bajao aur chrome kholo" in out["answer"]
    assert "calculator kholo" in goals(panel), tasks(panel)
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert goals(panel) == ["calculator kholo"], tasks(panel)


@pytest.mark.parametrize("text,want", [
    ("rock and roll bajao aur chrome kholo",
     ["rock and roll bajao", "chrome kholo"]),
    ("tom and jerry chalao aur gaana bajao aur chrome kholo",
     ["tom and jerry chalao", "gaana bajao", "chrome kholo"]),
    # shared-object neighbour stays one goal
    ("chrome aur calculator kholo", None),
])
def test_title_and_shared_object(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    if want is None:
        assert len(goals(panel)) == 1, (out, tasks(panel))
    else:
        assert goals(panel) == want, (out, tasks(panel))


# ---- 2. conditional else / trailing / until ------------------
@pytest.mark.parametrize("text,want", [
    ("agar barish ho toh chrome kholo warna gaana bajao "
     "aur calculator kholo", ["calculator kholo"]),
    ("jar paus ala tar chrome ughad nahitar gaana vajav "
     "ani calculator ughad", ["calculator kholo"]),
    ("if it rains open chrome else play song and open "
     "calculator", ["open calculator"]),
    ("paus nasel tar gaana vajav ani chrome ughad",
     ["chrome kholo"]),
    ("mom yeiparyant gaana vajav ani chrome ughad",
     ["chrome kholo"]),
    ("chrome kholo jab mom aaye aur gaana bajao",
     ["gaana bajao"]),
    ("jab tak mom nahi aati gaana bajao aur chrome kholo",
     ["chrome kholo"]),
])
def test_conditional_branches_inert_sibling_runs(
        tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] not in ("confirm",), out
    assert goals(panel) == want, (out, tasks(panel))


@pytest.mark.parametrize("text", [
    "agar barish ho toh chrome kholo warna gaana bajao",
    "jar paus ala tar chrome ughad nahitar gaana vajav",
    "paus nasel tar gaana vajav",
    "mom yeiparyant gaana vajav",
])
def test_conditional_alone_no_goal(tmp_path, text):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert goals(panel) == [], (out, tasks(panel))
    assert out["status"] in ("clarify", "done"), out


# ---- 3. correction connectors --------------------------------
@pytest.mark.parametrize("text,want,dead", [
    ("chrome kholo balki calculator kholo aur gaana bajao",
     ["calculator kholo", "gaana bajao"], "chrome"),
    ("chrome ughad tya aivaji calculator ughad ani gaana vajav",
     ["calculator kholo", "gaana vajav"], "chrome"),
    ("open chrome rather open calculator and play song",
     ["open calculator", "play song"], "chrome"),
    ("chrome kholo nahi nahi calculator kholo aur gaana bajao",
     ["calculator kholo", "gaana bajao"], "chrome"),
])
def test_correction_connectors_live(tmp_path, text, want, dead):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert goals(panel) == want, (out, tasks(panel))
    assert not any(dead in g for g in goals(panel))


@pytest.mark.parametrize("text,kept,dead", [
    ("pay 100 rupees ke bajaye 200 rupees aur gaana bajao",
     "200", "100"),
    ("delete notes.txt balki report.txt aur gaana bajao",
     "report.txt", "notes.txt"),
    # trailing negation names the rejected one; kept binds
    ("mom ko hi bhejo dad ko nahi aur gaana bajao",
     "mom", "dad"),
    ("delete report.txt notes.txt nahi aur gaana bajao",
     "report.txt", "notes.txt"),
])
def test_correction_connectors_gated(tmp_path, text, kept, dead):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] == "confirm", out
    assert kept in out["answer"], out["answer"]
    assert dead not in out["answer"].split("Queued")[0], \
        out["answer"]
    assert "gaana bajao" in goals(panel), tasks(panel)
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out


# ---- 4. negation scope ---------------------------------------
@pytest.mark.parametrize("text,want", [
    ("bina chrome khole gaana bajao aur calculator kholo",
     ["gaana bajao", "calculator kholo"]),
    ("chrome ughadlyashivay gaana vajav ani calculator ughad",
     ["gaana vajav", "calculator kholo"]),
    ("mujhe gaana ki zaroorat nahi hai, chrome kholo, "
     "calculator kholo", ["chrome kholo", "calculator kholo"]),
    ("mala gaanyachi garaj nahi, chrome ughad, "
     "calculator ughad", ["chrome kholo", "calculator kholo"]),
    ("chrome mat kholo gaana bajao calculator kholo",
     ["gaana bajao", "calculator kholo"]),
    ("gaana bajao lekin chrome bilkul mat kholo aur "
     "calculator kholo", ["gaana bajao", "calculator kholo"]),
])
def test_negation_scope_siblings(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    got = [g.split(" (constraint")[0] for g in goals(panel)]
    assert got == want, (out, tasks(panel))
    assert not any(g == "chrome kholo" for g in got
                   if "chrome kholo" not in want)


# ---- 5. alternatives ask, never queue ------------------------
@pytest.mark.parametrize("text,sibling", [
    ("chrome kholo ya calculator kholo aur gaana bajao",
     "gaana bajao"),
    ("chrome ughad kinva calculator ughad ani gaana vajav",
     "gaana vajav"),
    ("ya toh chrome kholo ya calculator kholo aur gaana bajao",
     "gaana bajao"),
    ("ek tar chrome ughad kinva calculator ughad ani "
     "gaana vajav", "gaana vajav"),
    ("chrome kholo athava calculator kholo aur gaana bajao",
     "gaana bajao"),
])
def test_alternative_asks_sibling_runs(tmp_path, text, sibling):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert goals(panel) == [sibling], (out, tasks(panel))
    assert "chrome" in out["answer"].lower(), out["answer"]
    assert "calculator" in out["answer"].lower(), out["answer"]


# ---- 6. approval identity ------------------------------------
def _two_gated(panel):
    out = say(panel, "delete notes.txt, pay 100 rupees, gaana bajao")
    assert out["status"] == "confirm", out


@pytest.mark.parametrize("reply", [
    "pay wala haan delete wala nahi",
    "delete wala nahi pay wala haan",
    "pay wala haan, delete wala nahi",
])
def test_mixed_named_yes_no(tmp_path, reply):
    panel = make_panel(tmp_path)
    _two_gated(panel)
    out = say(panel, reply)
    assert any("pay 100" in g for g in goals(panel)), \
        (out, tasks(panel))
    assert not any("delete" in g for g in goals(panel))
    assert "Previous confirm cancelled" not in out["answer"]
    # nothing left pending: a bare haan approves nothing new
    out = say(panel, "haan")
    assert not any("delete" in g for g in goals(panel)), \
        (out, tasks(panel))


@pytest.mark.parametrize("reply,approved", [
    ("shevatcha wala haan", "pay 100"),
    ("aakhri wala haan", "pay 100"),
    ("2 wala haan", "pay 100"),
    ("1 wala haan", "delete notes.txt"),
    ("tisra wala haan", None),
    ("पे वाला हां", "pay 100"),
    ("keval pay wala haan", "pay 100"),
    ("only pay yes", "pay 100"),
    ("pay only yes", "pay 100"),
])
def test_ordinal_named_yes(tmp_path, reply, approved):
    panel = make_panel(tmp_path)
    _two_gated(panel)
    out = say(panel, reply)
    assert "Previous confirm cancelled" not in out["answer"], out
    if approved is None:
        assert not any("pay" in g or "delete" in g
                       for g in goals(panel)), (out, tasks(panel))
        assert out["status"] in ("confirm", "clarify"), out
    else:
        assert any(approved in g for g in goals(panel)), \
            (out, tasks(panel))


def test_devanagari_named_no(tmp_path):
    panel = make_panel(tmp_path)
    _two_gated(panel)
    out = say(panel, "डिलीट वाला नहीं")
    assert out["status"] == "confirm", out
    assert "pay 100" in out["answer"], out["answer"]
    assert "Previous confirm cancelled" not in out["answer"]


@pytest.mark.parametrize("reply", ["donhi ho", "sarva ho",
                                   "haan haan"])
def test_both_yes_new_forms(tmp_path, reply):
    panel = make_panel(tmp_path)
    _two_gated(panel)
    out = say(panel, reply)
    assert any("delete" in g for g in goals(panel)), \
        (out, tasks(panel))
    assert any("pay 100" in g for g in goals(panel)), tasks(panel)


@pytest.mark.parametrize("reply", ["doghe nako", "kahi nako",
                                   "donhi nako"])
def test_none_no_new_forms(tmp_path, reply):
    panel = make_panel(tmp_path)
    _two_gated(panel)
    out = say(panel, reply)
    assert goals(panel) == ["gaana bajao"], (out, tasks(panel))
    out = say(panel, "nahi")
    assert "pay 100" not in out["answer"], out["answer"]
    assert "delete notes" not in out["answer"], out["answer"]


def test_named_yes_plus_new_clause(tmp_path):
    panel = make_panel(tmp_path)
    _two_gated(panel)
    out = say(panel, "pay wala haan aur calculator kholo")
    assert any("pay 100" in g for g in goals(panel)), \
        (out, tasks(panel))
    assert "calculator kholo" in goals(panel), tasks(panel)
    assert not any("delete" in g for g in goals(panel))
    # delete confirm still asks, untouched
    assert out["status"] == "confirm", out
    assert "delete notes" in out["answer"], out["answer"]
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out


def test_yes_plus_new_gated_clause_queue_survives(tmp_path):
    panel = make_panel(tmp_path)
    _two_gated(panel)
    out = say(panel, "haan aur delete report.txt")
    assert ("delete notes.txt", "waiting_approval") in \
        tasks(panel), (out, tasks(panel))
    assert "pay 100" in out["answer"], out["answer"]
    assert "report.txt" in out["answer"], out["answer"]
    out = say(panel, "nahi")
    assert "report.txt" in out["answer"], out["answer"]
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert not any("report" in g or "pay" in g
                   for g in goals(panel)), tasks(panel)


# ---- 7. cancel identity --------------------------------------
def _three(panel):
    say(panel, "gaana bajao aur chrome kholo aur calculator kholo")


def test_cancel_shevatcha(tmp_path):
    panel = make_panel(tmp_path)
    _three(panel)
    out = say(panel, "shevatcha wala cancel karo")
    assert out["status"] == "done", out
    states = dict(tasks(panel))
    assert states.get("calculator kholo") == "killed", tasks(panel)
    assert states.get("gaana bajao") == "queued"
    assert states.get("chrome kholo") == "queued"


def test_cancel_donhi_two(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "gaana bajao aur chrome kholo")
    out = say(panel, "donhi cancel kara")
    assert out["status"] == "done", out
    assert all(s == "killed" for _, s in tasks(panel)), \
        tasks(panel)


def test_cancel_donhi_three_asks_not_queues(tmp_path):
    panel = make_panel(tmp_path)
    _three(panel)
    out = say(panel, "donhi cancel kara")
    assert out["status"] in ("clarify", "confirm"), out
    assert not any("donhi" in g for g in goals(panel)), \
        tasks(panel)
    assert all(s == "queued" for _, s in tasks(panel)), \
        tasks(panel)
