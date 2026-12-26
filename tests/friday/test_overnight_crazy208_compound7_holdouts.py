"""Overnight crazy208: compound round7 holdouts.

Beyond crazy143/171/189: aur/ani/phir/mag compounds with no
comma and no arithmetic tail collapsed pure operator clauses
into one planner goal (no per-clause identity for cancel/
partial/approval), so terminal/media/messaging/shopping/
files/settings clauses swallowed their siblings; a whole
conditional/reported ack swallowed live aur-siblings;
unless/when/jevha conditionals, why/kya/ka question frames,
quoted and past-tense clauses gated/queued as live orders;
a no-comma correction kept the superseded amount/recipient/
file in the confirm; contradictory open+close hijacked to a
settings toggle and dropped siblings; and an approval reply
naming its confirm ("pay wala haan", "sirf delete wala
haan") cancelled the active confirm and invented a new one
for the reply text itself, while dono/sab/koi-nahi clarified.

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


# ---- 1. aur/ani/phir/mag/lekin/parantu, no comma ------------
@pytest.mark.parametrize("text,want", [
    ("gaana bajao aur chrome kholo aur calculator kholo",
     ["gaana bajao", "chrome kholo", "calculator kholo"]),
    ("gaana vajav ani chrome ughad ani calculator ughad",
     ["gaana vajav", "chrome kholo", "calculator kholo"]),
    ("gaana bajao phir chrome kholo phir calculator kholo",
     ["gaana bajao", "chrome kholo", "calculator kholo"]),
    ("gaana vajav mag chrome ughad mag calculator ughad",
     ["gaana vajav", "chrome kholo", "calculator kholo"]),
    ("गाना बजाओ और क्रोम खोलो और कैलकुलेटर खोलो",
     ["gaana bajao", "chrome kholo", "कैलकुलेटर kholo"]),
    ("गाना वाजव आणि क्रोम उघड आणि कॅल्क्युलेटर उघड",
     ["gaana bajao", "chrome kholo", "कॅल्क्युलेटर kholo"]),
    ("गाना बजाओ फिर क्रोम खोलो", ["gaana bajao", "chrome kholo"]),
    ("गाना वाजव मग क्रोम उघड", ["gaana bajao", "chrome kholo"]),
    ("open chrome and play song and open calculator",
     ["open chrome", "play song", "open calculator"]),
    # lane-swallowing neighbours keep separate identities
    ("run ls in terminal, gaana bajao, chrome kholo", None),
    ("volume kam karo, gaana bajao, chrome kholo", None),
    ("brightness badhao aur gaana bajao aur chrome kholo", None),
    ("notes.txt kholo, gaana bajao, chrome kholo", None),
    ("create folder test123, gaana bajao, chrome kholo", None),
    ("spotify par gaana bajao, chrome kholo, calculator kholo",
     None),
    ("youtube par video chalao aur gaana bajao aur chrome kholo",
     None),
    ("weather kaisa hai, gaana bajao, chrome kholo", None),
])
def test_conjunction_clauses_keep_identities(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    if want is not None:
        assert goals(panel) == want, (out, tasks(panel))
    else:
        assert "gaana bajao" in goals(panel), (out, tasks(panel))
        assert "chrome kholo" in goals(panel), tasks(panel)
        # Weather is an answer clause (no goal); the rest
        # are operator clauses with their own identities.
        assert len(goals(panel)) >= (
            2 if text.startswith("weather") else 3), \
            tasks(panel)
    assert not any(" aur " in g or " ani " in g or "," in g
                   for g in goals(panel)), goals(panel)


def test_parantu_negation_binds_not_swallows(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "gaana vajav parantu chrome ughadu nako "
                     "ani calculator ughad")
    assert "gaana vajav" in goals(panel), (out, tasks(panel))
    assert "calculator kholo" in goals(panel), tasks(panel)
    assert not any("chrome" in g and "constraint" not in g
                   for g in goals(panel)), goals(panel)


def test_cancel_named_one_of_aur_compound(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "gaana bajao aur chrome kholo aur calculator kholo")
    out = say(panel, "gaana wala cancel karo")
    assert out["status"] == "done", out
    states = dict(tasks(panel))
    assert states.get("gaana bajao") == "killed", tasks(panel)
    assert states.get("chrome kholo") == "queued"
    assert states.get("calculator kholo") == "queued"


def test_dependent_clause_stays_one_goal(tmp_path):
    # Anaphora/shared object is one planner goal, not split.
    panel = make_panel(tmp_path)
    say(panel, "chrome aur calculator kholo")
    assert len(goals(panel)) == 1, tasks(panel)


# ---- 2. inert frames beside live aur-siblings ---------------
@pytest.mark.parametrize("text,want", [
    ("agar barish ho toh chrome kholo aur gaana bajao",
     ["gaana bajao"]),
    ("jar paus ala tar chrome ughad ani gaana vajav",
     ["gaana vajav"]),
    ("suppose delete notes.txt aur gaana bajao aur chrome kholo",
     ["gaana bajao", "chrome kholo"]),
    ("mom ne kaha delete notes.txt aur gaana bajao aur "
     "chrome kholo", ["gaana bajao", "chrome kholo"]),
    ("unless it rains open chrome, gaana bajao, calculator kholo",
     ["gaana bajao", "calculator kholo"]),
    ("when mom comes send hi to mom, gaana bajao, chrome kholo",
     ["gaana bajao", "chrome kholo"]),
    ("jevha aai yeil tevha hi pathav aai la, gaana vajav, "
     "chrome ughad", ["gaana vajav", "chrome kholo"]),
    ("why delete notes.txt, gaana bajao, chrome kholo",
     ["gaana bajao", "chrome kholo"]),
    ("kya notes.txt delete karu, gaana bajao, chrome kholo",
     ["gaana bajao", "chrome kholo"]),
    ("notes.txt delete karu ka, gaana vajav, chrome ughad",
     ["gaana vajav", "chrome kholo"]),
    ("notes.txt ka delete karaycha, gaana vajav, chrome ughad",
     ["gaana vajav", "chrome kholo"]),
    ('"delete notes.txt" gaana bajao, chrome kholo',
     ["chrome kholo"]),
    ("yesterday I deleted notes.txt, gaana bajao, chrome kholo",
     ["gaana bajao", "chrome kholo"]),
    ("kal maine notes.txt delete kiya, gaana bajao, chrome kholo",
     ["gaana bajao", "chrome kholo"]),
    ("kal mi notes.txt delete kele, gaana vajav, chrome ughad",
     ["gaana vajav", "chrome kholo"]),
    ('he said "delete notes.txt", gaana bajao, chrome kholo',
     ["gaana bajao", "chrome kholo"]),
])
def test_inert_frame_siblings_survive(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] not in ("confirm", "clarify"), out
    for goal in want:
        # Reported-rest two comma operators stay one planner
        # goal (crazy112 pin); both halves must be named in it.
        assert goal in goals(panel) or any(
            goal in g for g in goals(panel)), \
            (out, tasks(panel))
    assert not any("delete" in g or "send hi" in g
                   for g in goals(panel)), goals(panel)


@pytest.mark.parametrize("text", [
    "unless it rains open chrome",
    "when mom comes send hi to mom",
    "jevha aai yeil tevha hi pathav aai la",
    "why delete notes.txt",
    "kya notes.txt delete karu",
    "notes.txt delete karu ka",
    '"delete notes.txt"',
    "yesterday I deleted notes.txt",
    "kal maine notes.txt delete kiya",
    "notes.txt mat delete karo",
    "mujhe gaana nahi chahiye",
])
def test_inert_clause_alone_never_gates(text):
    from friday.conversation.parser import parse
    part = parse(text)
    assert part.intent == "answer", (text, part.intent, part.slots)
    assert not part.consequential, text


# ---- 3. negation scope ---------------------------------------
def test_mat_bhoolna_is_do_it_not_negation(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "gaana bajao, chrome kholo mat bhoolna, "
                     "calculator kholo")
    assert any("chrome" in g for g in goals(panel)), \
        (out, tasks(panel))
    assert "gaana bajao" in goals(panel)
    assert "calculator kholo" in goals(panel)


def test_nahi_chahiye_siblings_split(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "mujhe gaana nahi chahiye, chrome kholo, "
               "calculator kholo")
    assert goals(panel) == ["chrome kholo", "calculator kholo"], \
        tasks(panel)


def test_chrome_nahi_calc_aur_sibling(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "chrome nahi calculator kholo aur gaana bajao")
    assert "calculator kholo" in goals(panel), tasks(panel)
    assert "gaana bajao" in goals(panel), tasks(panel)
    assert not any(g == "chrome kholo" for g in goals(panel))


# ---- 4. no-comma correction binds replacement ----------------
@pytest.mark.parametrize("text,kept,dead", [
    ("pay 100 rupees nahi 200 rupees aur gaana bajao",
     "200", "100"),
    ("mom ko hi bhejo nahi dad ko bhejo aur gaana bajao",
     "dad", "mom"),
    ("delete notes.txt nahi report.txt aur gaana bajao",
     "report.txt", "notes.txt"),
])
def test_correction_no_comma_gated(tmp_path, text, kept, dead):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] == "confirm", out
    assert kept in out["answer"], out["answer"]
    assert dead not in out["answer"].split("Queued")[0], \
        out["answer"]
    assert "gaana bajao" in goals(panel)
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out


@pytest.mark.parametrize("text,want,dead", [
    ("chrome kholo nahi calculator kholo aur gaana bajao",
     ["calculator kholo", "gaana bajao"], "chrome kholo"),
    ("chrome ughad nako calculator ughad ani gaana vajav",
     ["calculator kholo", "gaana vajav"], "chrome kholo"),
    ("open chrome actually open calculator and play song",
     ["open calculator", "play song"], "open chrome"),
])
def test_correction_no_comma_live(tmp_path, text, want, dead):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert goals(panel) == want, (out, tasks(panel))
    assert dead not in goals(panel)


# ---- 5. contradictory halves ---------------------------------
@pytest.mark.parametrize("text", [
    "chrome kholo, chrome band karo, gaana bajao",
    "gaana bajao, gaana band karo, chrome kholo",
    "open chrome and close chrome and play song",
])
def test_contradictory_halves_both_named(tmp_path, text):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert len(goals(panel)) == 3, (out, tasks(panel))
    assert not any("," in g or " and " in g for g in goals(panel))


def test_delete_then_mat_delete_no_second_confirm(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "delete notes.txt, notes.txt mat delete "
                     "karo, gaana bajao")
    assert out["status"] == "confirm", out
    assert out["answer"].count("Confirm karo") == 1, out["answer"]
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert goals(panel) == ["gaana bajao"], tasks(panel)


# ---- 6. approval head identity -------------------------------
def _two_gated(panel):
    out = say(panel, "delete notes.txt, pay 100 rupees, gaana bajao")
    assert out["status"] == "confirm", out


@pytest.mark.parametrize("reply", [
    "pay wala haan", "dusra wala haan", "sirf pay wala haan",
])
def test_named_yes_approves_named_not_active(tmp_path, reply):
    panel = make_panel(tmp_path)
    _two_gated(panel)
    out = say(panel, reply)
    # Pay approved under its own identity; delete still asks.
    assert any("pay 100" in g for g in goals(panel)), \
        (out, tasks(panel))
    assert not any("delete" in g for g in goals(panel))
    assert out["status"] == "confirm", out
    assert "delete notes" in out["answer"], out["answer"]
    assert "Previous confirm cancelled" not in out["answer"]
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert not any("delete" in g for g in goals(panel))


@pytest.mark.parametrize("reply", [
    "delete wala nahi", "pehla wala nahi", "sirf delete wala nahi",
])
def test_named_no_declines_named_queue_survives(tmp_path, reply):
    panel = make_panel(tmp_path)
    _two_gated(panel)
    out = say(panel, reply)
    assert out["status"] == "confirm", out
    assert "pay 100" in out["answer"], out["answer"]
    assert "Previous confirm cancelled" not in out["answer"]
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert goals(panel) == ["gaana bajao"], tasks(panel)


def test_named_yes_active_queue_next(tmp_path):
    panel = make_panel(tmp_path)
    _two_gated(panel)
    out = say(panel, "delete wala haan")
    assert ("delete notes.txt", "waiting_approval") in \
        tasks(panel), (out, tasks(panel))
    assert out["status"] == "confirm", out
    assert "pay 100" in out["answer"], out["answer"]


@pytest.mark.parametrize("reply", ["dono haan", "sab haan"])
def test_both_yes_approves_each(tmp_path, reply):
    panel = make_panel(tmp_path)
    _two_gated(panel)
    out = say(panel, reply)
    assert any("delete" in g for g in goals(panel)), \
        (out, tasks(panel))
    assert any("pay 100" in g for g in goals(panel)), tasks(panel)
    assert "gaana bajao" in goals(panel)


@pytest.mark.parametrize("reply", ["koi nahi", "dono nahi",
                                   "sab nahi"])
def test_none_declines_each(tmp_path, reply):
    panel = make_panel(tmp_path)
    _two_gated(panel)
    out = say(panel, reply)
    assert out["status"] == "cancelled", out
    assert goals(panel) == ["gaana bajao"], tasks(panel)


def test_unknown_named_yes_never_supersedes(tmp_path):
    panel = make_panel(tmp_path)
    _two_gated(panel)
    out = say(panel, "email wala haan")
    assert out["status"] in ("confirm", "clarify"), out
    assert "Previous confirm cancelled" not in out["answer"]
    assert not any("email" in g for g in goals(panel))
    # Active confirm still resolvable afterwards.
    out = say(panel, "nahi")
    assert "pay 100" in out["answer"], out["answer"]


@pytest.mark.parametrize("reply,new_goal", [
    ("haan lekin calculator kholo", "calculator kholo"),
    ("nahi parantu calculator ughad", "calculator kholo"),
    ("haan par calculator kholo", "calculator kholo"),
])
def test_yes_no_contrast_head_plus_clause(tmp_path, reply,
                                          new_goal):
    panel = make_panel(tmp_path)
    say(panel, "delete notes.txt, gaana bajao")
    out = say(panel, reply)
    assert new_goal in goals(panel), (out, tasks(panel))
    assert not any("lekin" in g or "parantu" in g
                   for g in goals(panel)), goals(panel)
    if reply.startswith("haan"):
        assert ("delete notes.txt", "waiting_approval") in \
            tasks(panel), tasks(panel)
    else:
        assert not any("delete" in g for g in goals(panel))


def test_approval_session_isolation(tmp_path):
    panel = make_panel(tmp_path)
    _two_gated(panel)
    out = say(panel, "haan", session="other")
    assert not any("delete" in g for g in goals(panel)), \
        (out, tasks(panel))
    out = say(panel, "nahi")
    assert "pay 100" in out["answer"], out["answer"]


# ---- 7. lane swallowing: reminder/shopping/arith -------------
def test_reminder_clarify_siblings_survive(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "kal 5 baje reminder lagao, gaana bajao, "
                     "chrome kholo")
    assert "gaana bajao" in goals(panel), (out, tasks(panel))
    assert "chrome kholo" in goals(panel), tasks(panel)


def test_shopping_clause_gates_siblings_queue(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "shoes kharido aur gaana bajao aur chrome kholo")
    assert out["status"] == "confirm", out
    assert "shoes" in out["answer"], out["answer"]
    assert "gaana bajao" in goals(panel), tasks(panel)
    assert "chrome kholo" in goals(panel), tasks(panel)
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert not any("shoes" in g for g in goals(panel))


def test_mr_dependent_arithmetic(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "20 cha ardha kar mag tyat 5 milav ani "
                     "gaana vajav")
    assert "= 15" in out["answer"] or "15" in out["answer"], \
        out["answer"]
    assert "gaana vajav" in goals(panel), tasks(panel)


def test_mixed_gated_readonly_aur(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "what is 2+2 aur delete notes.txt aur "
                     "what is 3+3 aur gaana bajao")
    assert out["status"] == "confirm", out
    assert "= 4" in out["answer"] and "= 6" in out["answer"], \
        out["answer"]
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert goals(panel) == ["gaana bajao"], tasks(panel)
