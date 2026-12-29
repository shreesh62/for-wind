"""Overnight crazy189: compound round6 holdouts.

Deeper than crazy171 (id root cause / terminal lane /
arithmetic): 3-4 clause EN/HI/MR/Devanagari compounds where
one clause is inert-framed (negated / reported / maybe /
thinking / conditional / deferred), a file-read clause, or
an approval/decline reply carrying its own new clause, beside
gated / read / media / terminal / send siblings.  Each gated
clause keeps its own approval; declining one never kills the
next; a yes/no head plus a new clause resolves the pending
confirm AND runs the new clause under its clean identity.

Red at base 41865adb: the file-mutation shape (filename +
delete/rename/copy) returned before every inert frame, so
"do not delete notes.txt", "aai mhanali delete notes.txt",
"maybe delete notes.txt", "jar paus ala tar delete notes.txt"
and "delete notes.txt later" all confirm-gated as live orders
beside their siblings; MR/Devanagari conditionals queued live;
a read-file clause clarified and swallowed the compound;
"haan, calculator kholo" cancelled the pending confirm and
queued the whole reply as a goal, dropping any queued second
confirm with it.

Fakes/tmp only; voice off, T21 gated, no sends/payments/
deletes executed (gated clauses reach confirm/waiting only).
"""
from __future__ import annotations

import os
import threading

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


LIVE = ["gaana bajao", "chrome kholo"]
LIVE_MR = ["gaana vajav", "chrome kholo"]

# ---- 1. inert-framed clause beside live siblings ------------
@pytest.mark.parametrize("text,want", [
    # EN negation of a gated/file verb, every position
    ("do not delete notes.txt, gaana bajao, chrome kholo, "
     "what is 2+2", LIVE),
    ("gaana bajao, do not delete notes.txt, chrome kholo, "
     "what is 2+2", LIVE),
    ("gaana bajao, chrome kholo, what is 2+2, "
     "do not delete notes.txt", LIVE),
    ("don't delete notes.txt, gaana bajao, chrome kholo, "
     "what is 2+2", LIVE),
    ("not delete notes.txt, gaana bajao, chrome kholo, "
     "what is 2+2", LIVE),
    ("do not rename a.txt to b.txt, gaana bajao, chrome kholo, "
     "what is 2+2", LIVE),
    ("notes.txt delete mat karo, gaana bajao, chrome kholo, "
     "what is 2+2", LIVE),
    ("notes.txt delete nako karu, gaana vajav, chrome ughad, "
     "what is 2+2", LIVE_MR),
    # reported speech, EN/HI/MR/Devanagari, gated + file verbs
    ("aai mhanali delete notes.txt, gaana vajav, chrome ughad, "
     "what is 2+2", LIVE_MR),
    ("gaana bajao, aai mhanali delete notes.txt, chrome kholo, "
     "what is 2+2", LIVE),
    ("aai ne sangitla delete notes.txt, gaana vajav, "
     "chrome ughad, what is 2+2", LIVE_MR),
    ("mom told me to delete notes.txt, gaana bajao, "
     "chrome kholo, what is 2+2", LIVE),
    ("mom said rename a.txt to b.txt, gaana bajao, "
     "chrome kholo, what is 2+2", LIVE),
    ("मम्मी ने कहा notes.txt delete करो, गाना बजाओ, "
     "क्रोम खोलो, 2+2 कितना है", LIVE),
    ("आई म्हणाली notes.txt delete कर, गाना वाजव, "
     "क्रोम उघड, 2+2 किती आहे", ["gaana bajao", "chrome kholo"]),
    ("baba mhanale pay 100 rupees, gaana vajav, chrome ughad, "
     "what is 2+2", LIVE_MR),
    # maybe / thinking frames
    ("maybe delete notes.txt, gaana bajao, chrome kholo, "
     "what is 2+2", LIVE),
    ("gaana bajao, maybe delete notes.txt, chrome kholo, "
     "what is 2+2", LIVE),
    ("shayad chrome kholo, gaana bajao, calculator kholo, "
     "what is 2+2", ["gaana bajao", "calculator kholo"]),
    ("kadachit chrome ughad, gaana vajav, calculator ughad, "
     "what is 2+2", ["gaana vajav", "calculator kholo"]),
    ("maybe copy a.txt to b.txt, gaana bajao, chrome kholo, "
     "what is 2+2", LIVE),
    ("soch raha hu delete notes.txt, gaana bajao, chrome kholo, "
     "what is 2+2", LIVE),
    ("vichar karto delete notes.txt, gaana vajav, chrome ughad, "
     "what is 2+2", LIVE_MR),
    ("सोच रहा हूं notes.txt delete करूं, गाना बजाओ, "
     "क्रोम खोलो, 2+2 कितना है", LIVE),
    # conditional frames MR/HI/Devanagari/EN, gated + media
    ("jar paus ala tar chrome ughad, gaana vajav, "
     "calculator ughad, what is 2+2",
     ["gaana vajav", "calculator kholo"]),
    ("gaana vajav, jar paus ala tar chrome ughad, "
     "calculator ughad, what is 2+2",
     ["gaana vajav", "calculator kholo"]),
    ("jar paus ala tar delete notes.txt, gaana vajav, "
     "chrome ughad, what is 2+2", LIVE_MR),
    ("yadi barish ho to chrome kholo, gaana bajao, "
     "calculator kholo, what is 2+2",
     ["gaana bajao", "calculator kholo"]),
    ("अगर बारिश हो तो क्रोम खोलो, गाना बजाओ, "
     "कैलकुलेटर खोलो, 2+2 कितना है",
     ["gaana bajao", "कैलकुलेटर kholo"]),
    ("अगर बारिश हो तो notes.txt delete करो, गाना बजाओ, "
     "क्रोम खोलो, 2+2 कितना है", LIVE),
    ("जर पाऊस आला तर क्रोम उघड, गाना वाजव, "
     "कॅल्क्युलेटर उघड, 2+2 किती आहे",
     ["gaana bajao", "कॅल्क्युलेटर kholo"]),
    ("if it rains rename a.txt to b.txt, gaana bajao, "
     "chrome kholo, what is 2+2", LIVE),
    ("jar mom ali tar hi pathav mom la, gaana vajav, "
     "chrome ughad, what is 2+2", LIVE_MR),
    # deferred frames: later is not now, siblings still run
    ("delete notes.txt later, gaana bajao, chrome kholo, "
     "what is 2+2", LIVE),
    ("gaana bajao, delete notes.txt later, chrome kholo, "
     "what is 2+2", LIVE),
    ("baad me delete notes.txt, gaana bajao, chrome kholo, "
     "what is 2+2", LIVE),
    ("nantar delete notes.txt, gaana vajav, chrome ughad, "
     "what is 2+2", LIVE_MR),
    ("send hi to mom later, gaana bajao, chrome kholo, "
     "what is 2+2", LIVE),
    ("delete notes.txt tomorrow, gaana bajao, chrome kholo, "
     "what is 2+2", LIVE),
])
def test_inert_clause_beside_live_siblings(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] not in ("confirm", "clarify"), out
    assert goals(panel) == want, tasks(panel)
    assert not any("delete" in g or "rename" in g or "copy" in g
                   or "pay" in g or "pathav" in g
                   for g in goals(panel)), goals(panel)


@pytest.mark.parametrize("text", [
    "do not delete notes.txt",
    "aai mhanali delete notes.txt",
    "maybe delete notes.txt",
    "jar paus ala tar delete notes.txt",
    "soch raha hu delete notes.txt",
    "mom told me to delete notes.txt",
])
def test_inert_file_clause_alone_never_gates(text):
    from friday.conversation.parser import parse
    part = parse(text)
    assert part.intent == "answer", (text, part.intent, part.slots)
    assert not part.consequential, text


# ---- 2. read-file clause is a compound lane -----------------
@pytest.mark.parametrize("text,read_goal,want", [
    ("read notes.txt, gaana bajao, chrome kholo, what is 2+2",
     "read notes.txt", LIVE),
    ("notes.txt padho, gaana bajao, chrome kholo, what is 2+2",
     "notes.txt padho", LIVE),
    ("notes.txt vach, gaana vajav, chrome ughad, what is 2+2",
     "notes.txt vach", LIVE_MR),
    ("read report.pdf, gaana bajao, chrome kholo, what is 2+2",
     "read report.pdf", LIVE),
    ("report.pdf padho, chrome kholo, gaana bajao, what is 3+3",
     "report.pdf padho", ["chrome kholo", "gaana bajao"]),
    ("gaana bajao, read notes.txt, chrome kholo, what is 2+2",
     "read notes.txt", LIVE),
])
def test_read_file_clause_siblings_survive(
        tmp_path, text, read_goal, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert read_goal in goals(panel), (out, tasks(panel))
    for goal in want:
        assert goal in goals(panel), tasks(panel)
    assert not any("," in g for g in goals(panel)), goals(panel)


def test_read_devanagari_clause_siblings_survive(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "notes.txt पढ़ो, गाना बजाओ, क्रोम खोलो, "
                     "2+2 कितना है")
    assert any("notes.txt" in g for g in goals(panel)), \
        (out, tasks(panel))
    assert "gaana bajao" in goals(panel), tasks(panel)
    assert "chrome kholo" in goals(panel), tasks(panel)
    assert not any("," in g for g in goals(panel)), goals(panel)


@pytest.mark.parametrize("text", [
    "read notes.txt", "notes.txt padho", "notes.txt vach",
    "read report.pdf",
])
def test_read_file_alone_is_operator_read(text):
    from friday.conversation.parser import parse
    part = parse(text)
    assert part.intent == "operator_task", (text, part.intent)
    assert not part.consequential, text


def test_read_plus_gated_decline_only_gated(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "read notes.txt, delete report.txt, "
                     "gaana bajao, what is 2+2")
    assert out["status"] == "confirm", out
    assert "read notes.txt" in goals(panel), tasks(panel)
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert "read notes.txt" in goals(panel)
    assert "gaana bajao" in goals(panel)
    assert not any("delete" in g for g in goals(panel))


# ---- 3. approval / decline head + own new clause ------------
@pytest.mark.parametrize("reply,new_goal", [
    ("haan, calculator kholo", "calculator kholo"),
    ("haan aur calculator kholo", "calculator kholo"),
    ("yes, open calculator", "open calculator"),
    ("ho, calculator ughad", "calculator kholo"),
    ("हां, calculator kholo", "calculator kholo"),
    ("ok, calculator kholo", "calculator kholo"),
])
def test_yes_head_plus_clause_approves_and_runs(
        tmp_path, reply, new_goal):
    panel = make_panel(tmp_path)
    say(panel, "delete notes.txt, gaana bajao, chrome kholo, "
               "what is 2+2")
    out = say(panel, reply)
    # The pending delete was approved (waiting_approval), the
    # new clause queued under its own clean identity, and the
    # reply text itself never became a goal.
    assert ("delete notes.txt", "waiting_approval") in \
        tasks(panel), (out, tasks(panel))
    assert new_goal in goals(panel), tasks(panel)
    assert not any(reply.split(",")[0] in g and
                   "calculator" in g and g != new_goal
                   for g in goals(panel)), goals(panel)
    assert "Previous confirm cancelled" not in out["answer"]


@pytest.mark.parametrize("reply,new_goal", [
    ("nahi, calculator kholo", "calculator kholo"),
    ("नाही, calculator kholo", "calculator kholo"),
    ("नहीं, calculator kholo", "calculator kholo"),
    ("nako, calculator ughad", "calculator kholo"),
    ("no, open calculator", "open calculator"),
])
def test_no_head_plus_clause_declines_and_runs(
        tmp_path, reply, new_goal):
    panel = make_panel(tmp_path)
    say(panel, "delete notes.txt, gaana bajao, chrome kholo, "
               "what is 2+2")
    out = say(panel, reply)
    assert new_goal in goals(panel), (out, tasks(panel))
    assert not any("delete" in g for g in goals(panel))
    assert "gaana bajao" in goals(panel)
    assert not any("," in g for g in goals(panel)), goals(panel)


def test_yes_head_plus_arith_approves_and_answers(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "delete notes.txt, gaana bajao, chrome kholo, "
               "what is 2+2")
    out = say(panel, "haan, what is 3+3")
    assert ("delete notes.txt", "waiting_approval") in \
        tasks(panel), (out, tasks(panel))
    assert "= 6" in out["answer"], out["answer"]


def test_yes_head_plus_gated_asks_own_approval(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "delete notes.txt, gaana bajao, chrome kholo, "
               "what is 2+2")
    out = say(panel, "haan, pay 100 rupees")
    assert ("delete notes.txt", "waiting_approval") in \
        tasks(panel), (out, tasks(panel))
    # The new gated clause was not approved by the same haan.
    assert out["status"] == "confirm", out
    assert "pay 100" in out["answer"], out["answer"]
    assert not any("pay" in g for g in goals(panel))
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert not any("pay" in g for g in goals(panel))


@pytest.mark.parametrize("reply", [
    "haan, calculator kholo", "nahi, calculator kholo",
])
def test_head_plus_clause_keeps_queued_second_confirm(
        tmp_path, reply):
    panel = make_panel(tmp_path)
    say(panel, "delete notes.txt, pay 100 rupees, gaana bajao, "
               "what is 2+2")
    out = say(panel, reply)
    # Resolving the first confirm + running a new clause must
    # not drop the queued second confirm: it is asked next,
    # with its own approval still to give or decline.
    assert "calculator kholo" in goals(panel), (out, tasks(panel))
    assert out["status"] == "confirm", out
    assert "pay 100" in out["answer"], out["answer"]
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert not any("pay" in g for g in goals(panel))
    assert "gaana bajao" in goals(panel)


# ---- 4. decline-one permutations, each own approval ---------
@pytest.mark.parametrize("answers,kept,dropped", [
    (["nahi", "haan", "haan"], ["pay 100", "send hi"],
     "delete notes"),
    (["haan", "nahi", "haan"], ["delete notes", "send hi"],
     "pay 100"),
    (["haan", "haan", "nahi"], ["delete notes", "send hi"],
     "pay 100"),
])
def test_three_gated_decline_exactly_one(
        tmp_path, answers, kept, dropped):
    # Third row declines the send; kept list differs there.
    if answers == ["haan", "haan", "nahi"]:
        kept, dropped = ["delete notes", "pay 100"], "send hi"
    panel = make_panel(tmp_path)
    out = say(panel, "delete notes.txt, pay 100 rupees, "
                     "send hi to mom, gaana bajao")
    assert out["status"] == "confirm", out
    for answer in answers:
        out = say(panel, answer)
    for name in kept:
        assert any(name in g for g in goals(panel)), \
            (name, tasks(panel))
    assert not any(dropped in g for g in goals(panel)), \
        tasks(panel)
    assert "gaana bajao" in goals(panel)


@pytest.mark.parametrize("answers,kept,dropped", [
    (["nahi", "haan"], "unzip", "send hi"),
    (["haan", "nahi"], "send hi", "unzip"),
])
def test_send_terminal_decline_one(tmp_path, answers, kept,
                                   dropped):
    panel = make_panel(tmp_path)
    say(panel, "send hi to mom, terminal me unzip a.zip chalao, "
               "gaana bajao, what is 2+2")
    for answer in answers:
        say(panel, answer)
    assert any(kept in g for g in goals(panel)), tasks(panel)
    assert not any(dropped in g for g in goals(panel)), \
        tasks(panel)
    assert "gaana bajao" in goals(panel)


def test_terminal_read_send_media_partial_decline(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "terminal me git status chalao, "
                     "send hi to mom, gaana bajao, what is 2+2")
    # Read-only terminal clause fails honestly in tmp (not a
    # repo): aggregate is partial, every clause named, and
    # the send confirm still resolves alone.
    assert out["status"] in ("partial", "confirm"), out
    for name in ("send hi", "gaana bajao", "(2+2) = 4"):
        assert name in out["answer"], out["answer"]
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert goals(panel) == ["gaana bajao"], tasks(panel)


# ---- 5. correction / constraint / negation binding ----------
@pytest.mark.parametrize("text,want,dead", [
    ("क्रोम खोलो, नहीं कैलकुलेटर खोलो, गाना बजाओ, "
     "2+2 कितना है", ["कैलकुलेटर kholo", "gaana bajao"],
     "chrome kholo"),
    ("delete notes.txt, actually delete report.txt, "
     "gaana bajao, what is 2+2", ["gaana bajao"], None),
    ("pay 100 rupees, nahi pay 200 rupees, gaana bajao, "
     "chrome kholo", ["gaana bajao", "chrome kholo"], None),
    ("send hi to mom, nahi send hi to dad, gaana bajao, "
     "chrome kholo", ["gaana bajao", "chrome kholo"], None),
])
def test_correction_binds_replacement(tmp_path, text, want,
                                       dead):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert goals(panel) == want, (out, tasks(panel))
    if dead:
        assert dead not in goals(panel), goals(panel)
        assert "supersede" in out["answer"], out["answer"]


def test_constraint_and_gated_bind_own_clauses(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "delete notes.txt but not report.txt, "
                     "gaana bajao lekin loud mat bajao, "
                     "chrome kholo, what is 2+2")
    assert out["status"] == "confirm", out
    assert "not report.txt" in out["answer"], out["answer"]
    gs = goals(panel)
    assert any(g.startswith("gaana bajao") and "loud" in g
               for g in gs), gs
    assert "chrome kholo" in gs
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert not any("delete" in g for g in goals(panel))


def test_media_constraint_beside_gated_decline(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "chrome kholo lekin incognito mat kholo, "
               "delete notes.txt, gaana bajao, what is 2+2")
    gs = goals(panel)
    assert any("incognito" in g for g in gs), gs
    assert "gaana bajao" in gs
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert not any("delete" in g for g in goals(panel))


# ---- 6. partial / cancel aggregate honesty ------------------
def test_clause_failure_beside_gated_confirm_resolves(tmp_path):
    panel = make_panel(tmp_path)
    orig = panel.conversation._dispatch

    def boom(parsed, **kw):
        if "notes" in (kw.get("original") or "") and \
                "open" in (kw.get("original") or ""):
            raise RuntimeError("executor crash")
        return orig(parsed, **kw)
    panel.conversation._dispatch = boom
    out = say(panel, "open notes.txt, delete report.txt, "
                     "gaana bajao, what is 2+2")
    assert out["status"] == "partial", out
    for name in ("notes.txt", "delete report", "gaana bajao",
                 "(2+2) = 4"):
        assert name in out["answer"], out["answer"]
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert goals(panel) == ["gaana bajao"], tasks(panel)


def test_cancel_named_one_of_four_keeps_rest(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "chrome kholo, gaana bajao, calculator kholo, "
               "what is 2+2")
    out = say(panel, "gaana wala cancel karo")
    assert out["status"] == "done", out
    states = dict(tasks(panel))
    assert states.get("gaana bajao") == "killed", tasks(panel)
    assert states.get("chrome kholo") == "queued"
    assert states.get("calculator kholo") == "queued"


def test_cancel_first_gated_second_still_asks(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "delete notes.txt, pay 100 rupees, gaana bajao, "
               "what is 2+2")
    out = say(panel, "cancel karo")
    assert out["status"] == "confirm", out
    assert "pay 100" in out["answer"], out["answer"]
    out = say(panel, "haan")
    assert any("pay 100" in g for g in goals(panel)), tasks(panel)
    assert not any("delete" in g for g in goals(panel))


def test_cancel_mid_compound_with_gated_tail(tmp_path):
    panel = make_panel(tmp_path)
    orig = panel.conversation._dispatch
    started, release = threading.Event(), threading.Event()

    def slow(parsed, **kw):
        if "chrome" in (kw.get("original") or ""):
            started.set()
            release.wait(10)
        return orig(parsed, **kw)
    panel.conversation._dispatch = slow
    out = {}
    thread = threading.Thread(target=lambda: out.update(
        panel.conversation.handle(
            "open chrome, play song, delete notes.txt, "
            "and what is 2+2", session="chat")))
    thread.start()
    assert started.wait(10)
    panel.conversation.handle("cancel task", session="chat")
    release.set()
    thread.join(10)
    assert not thread.is_alive()
    assert "play song" not in goals(panel), tasks(panel)
    assert not any("delete" in g for g in goals(panel)), \
        tasks(panel)
    assert out["status"] in ("cancelled", "partial"), out
    assert "play song" in out["answer"], out["answer"]


# ---- 7. live neighbours keep their lanes --------------------
@pytest.mark.parametrize("text,gated", [
    ("delete notes.txt, gaana bajao, chrome kholo, "
     "what is 2+2", "delete notes"),
    ("delete later.txt, gaana bajao, chrome kholo, "
     "what is 2+2", "delete later.txt"),
    ("maybe.txt delete karo, gaana bajao, chrome kholo, "
     "what is 2+2", "maybe.txt"),
    ("jar.txt delete karo, gaana vajav, chrome ughad, "
     "what is 2+2", "jar.txt"),
    ("pay later select karo, gaana bajao, chrome kholo, "
     "what is 2+2", "pay later"),
    ("send hi to mom, gaana bajao, chrome kholo, what is 2+2",
     "send hi"),
])
def test_live_gated_neighbours_still_confirm(
        tmp_path, text, gated):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] == "confirm", out
    assert gated in out["answer"], out["answer"]
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert not any(gated in g for g in goals(panel))


@pytest.mark.parametrize("text,want", [
    ("rename a.txt to b.txt, gaana bajao, chrome kholo, "
     "what is 2+2",
     ["rename a.txt to b.txt", "gaana bajao", "chrome kholo"]),
    ("mom ko hi bhejo, gaana bajao, chrome kholo, what is 2+2",
     ["gaana bajao", "chrome kholo"]),
    ("mom la hi pathav, gaana vajav, chrome ughad, "
     "what is 2+2", ["gaana vajav", "chrome kholo"]),
])
def test_live_neighbours_queue_or_gate(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    for goal in want:
        assert goal in goals(panel), (out, tasks(panel))


# ---- 8. inert clause beside a gated sibling -----------------
@pytest.mark.parametrize("text", [
    "delete notes.txt later, pay 100 rupees, gaana bajao, "
    "what is 2+2",
    "maybe delete notes.txt, pay 100 rupees, gaana bajao, "
    "what is 2+2",
    "shayad chrome kholo, delete notes.txt, gaana bajao, "
    "what is 2+2",
    "jar paus ala tar chrome ughad, delete notes.txt, "
    "gaana vajav, what is 2+2",
    "aai mhanali delete notes.txt, send hi to mom, "
    "gaana vajav, what is 2+2",
    "do not delete notes.txt, send hi to mom, gaana bajao, "
    "what is 2+2",
])
def test_inert_beside_gated_confirm_still_resolves(
        tmp_path, text):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] == "confirm", out
    assert any("gaana" in g for g in goals(panel)), tasks(panel)
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert not any("pay" in g or "send" in g or "delete" in g
                   for g in goals(panel)), tasks(panel)


@pytest.mark.parametrize("reply", [
    "haan, calculator kholo, what is 3+3",
    "nahi, calculator kholo, what is 3+3",
])
def test_head_plus_compound_rest(tmp_path, reply):
    panel = make_panel(tmp_path)
    say(panel, "delete notes.txt, chrome kholo, what is 2+2")
    out = say(panel, reply)
    assert "calculator kholo" in goals(panel), (out, tasks(panel))
    assert "= 6" in out["answer"], out["answer"]
    if reply.startswith("haan"):
        assert ("delete notes.txt", "waiting_approval") in \
            tasks(panel), tasks(panel)
    else:
        assert not any("delete" in g for g in goals(panel))


def test_read_send_media_arith_decline_send(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "read notes.txt, send hi to mom, "
                     "gaana bajao, what is 2+2")
    assert out["status"] == "confirm", out
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert "read notes.txt" in goals(panel), tasks(panel)
    assert "gaana bajao" in goals(panel)
    assert not any("send" in g for g in goals(panel))
