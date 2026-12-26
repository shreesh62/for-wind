"""Overnight crazy143: compound/concurrent round4.

Probed red at base f57a93c6: a conditional/hypothetical
clause queued as unconditional work ("if it rains open
chrome, and play song" one whole goal; "suppose delete
notes.txt" confirm-gated a hypothetical); two Hindi
lekin constraints in one compound were acked away instead
of binding their clauses (whole parse stops being an
operator goal, so no bound-constraint list existed); a
correction clause inside a compound folded into a
constraint on the superseded clause ("open chrome, nahi
calculator kholo, gaana bajao"); a correction reply to a
pending confirm kept "nahi" in the goal and for delete
lost the approval gate; dependent arithmetic "triple
that" / "uska double karo" / "usko 2 se divide karo"
queued as laptop work or fell to the model lane.
Mechanisms, not phrases.  Fakes only; voice off, T21
gated, no sends/payments/deletes actually executed.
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


# ---- 1. connectors, order, arithmetic/action mixed exact
@pytest.mark.parametrize("text,want,ans", [
    ("what is 5*5 aur chrome kholo aur gaana bajao",
     ["chrome kholo", "gaana bajao"], "(5*5) = 25"),
    ("chrome kholo phir gaana bajao phir what is 9-4",
     ["chrome kholo", "gaana bajao"], "(9-4) = 5"),
    ("gaana bajao, mag chrome kholo, nantar what is 6/2",
     ["gaana bajao", "chrome kholo"], "(6/2) = 3"),
    ("open chrome then play song then what is 8-3",
     ["open chrome", "play song"], "(8-3) = 5"),
    ("क्रोम खोलो, गाना बजाओ, 3+3 कितना है",
     ["chrome kholo", "gaana bajao"], "(3+3) = 6"),
    ("what is 100/4, open chrome, what is 7*7, play song",
     ["open chrome", "play song"], "(7*7) = 49"),
    ("chrome kholo aur what is 12+8 aur gaana bajao "
     "aur what is 1+1",
     ["chrome kholo", "gaana bajao"], "(12+8) = 20"),
    ("pehle gaana bajao, phir chrome kholo, what is 2+2",
     ["gaana bajao", "chrome kholo"], "(2+2) = 4"),
])
def test_connector_order_exact(tmp_path, text, want, ans):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert goals(panel) == want, tasks(panel)
    assert ans in out["answer"], out["answer"]


def test_live_and_arith_labels_exact(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "what is 2+2 and what time is it "
                     "and open chrome")
    assert goals(panel) == ["open chrome"]
    assert "(2+2) = 4" in out["answer"]
    assert "Asia/Kolkata" in out["answer"], out["answer"]


# ---- 2. gated scope: one haan never covers a sibling
@pytest.mark.parametrize("text,innocent,first,second", [
    ("pay 300 rupees, send hi to mom, and open chrome",
     "open chrome", "pay 300", "send hi"),
    ("send hi to mom and pay 300 rupees and open chrome",
     "open chrome", "send hi", "pay 300"),
    ("delete notes.txt and pay 200 rupees and play song",
     "play song", "delete notes", "pay 200"),
    ("pay 200 rupees and pay 300 rupees and open chrome",
     "open chrome", "pay 200", "pay 300"),
    ("send hi to mom, send bye to dad, and open chrome",
     "open chrome", "send hi", "send bye"),
])
def test_two_gated_each_own_haan(tmp_path, text, innocent,
                                 first, second):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] == "confirm", out
    assert goals(panel) == [innocent], tasks(panel)
    out = say(panel, "haan")
    # First haan queues only the first gated clause.
    assert out["status"] == "confirm", out
    assert any(first in g for g in goals(panel)), goals(panel)
    assert not any(second in g for g in goals(panel)), \
        goals(panel)
    out = say(panel, "haan")
    # Stricter post-crazy142 semantics: a queued gated
    # clause may land waiting_approval instead of confirm;
    # goal identity/scope assertions below are the pin.
    assert out["status"] in ("confirm", "waiting_approval",
                             "queued"), out
    assert any(second in g for g in goals(panel)), goals(panel)
    assert innocent in goals(panel)


def test_gated_decline_second_keeps_first_and_innocent(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "delete notes.txt, pay 200 rupees, "
               "and open chrome")
    say(panel, "haan")
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert "open chrome" in goals(panel)
    assert any("delete notes" in g for g in goals(panel))
    assert not any("pay 200" in g for g in goals(panel))


def test_duplicate_gated_clause_once_beside_operator(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "delete notes.txt and delete notes.txt "
                     "and open chrome")
    assert out["answer"].count("Confirm karo") == 1, out
    say(panel, "haan")
    assert goals(panel).count("delete notes.txt") == 1
    assert "open chrome" in goals(panel)


def test_cancel_pending_gated_haan_after_idle(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "delete notes.txt and open chrome")
    out = say(panel, "cancel karo")
    assert out["status"] == "cancelled", out
    out = say(panel, "haan")
    assert out["status"] == "idle", out
    assert goals(panel) == ["open chrome"]


# ---- 3. conditional / hypothetical / reported inert
@pytest.mark.parametrize("text,want", [
    ("if it rains open chrome, and play song", ["play song"]),
    ("play song, if it rains open chrome", ["play song"]),
    ("agar barish ho to chrome kholo, gaana bajao",
     ["gaana bajao"]),
    ("agar time mile to chrome kholo, gaana bajao",
     ["gaana bajao"]),
    ("suppose delete notes.txt, and open chrome",
     ["open chrome"]),
    ("suppose we delete notes.txt, open chrome",
     ["open chrome"]),
    ("imagine pay 500 rupees, and play song", ["play song"]),
    ("mano ki chrome kholo, gaana bajao", ["gaana bajao"]),
    ("mom said pay 500 rupees, and open chrome",
     ["open chrome"]),
    ("he said send hi to mom, and play song", ["play song"]),
])
def test_conditional_clause_inert_sibling_runs(tmp_path, text,
                                               want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert goals(panel) == want, tasks(panel)


@pytest.mark.parametrize("text", [
    "if it rains open chrome",
    "agar time mile to chrome kholo",
    "suppose delete notes.txt",
])
def test_lone_conditional_never_queues_or_gates(tmp_path, text):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] in ("clarify", "done"), out
    assert tasks(panel) == [], tasks(panel)
    out = say(panel, "haan")
    assert tasks(panel) == [], tasks(panel)


# ---- 4. constraint / exception / negation per clause
def test_two_hindi_constraints_bind_own_clauses(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "chrome kholo lekin history mat kholo, "
                     "gaana bajao lekin loud mat bajao")
    gs = goals(panel)
    assert len(gs) == 2, (out, gs)
    assert gs[0].startswith("chrome kholo"), gs
    assert "history mat kholo" in gs[0], gs
    assert gs[1].startswith("gaana bajao"), gs
    assert "loud mat bajao" in gs[1], gs
    assert "loud" not in gs[0] and "history" not in gs[1], gs


@pytest.mark.parametrize("text,first,cons,second", [
    ("gaana bajao par loud mat bajao, chrome kholo",
     "gaana bajao", "loud mat bajao", "chrome kholo"),
    ("open chrome but not incognito, play song but not loud, "
     "what is 2+2", "open chrome", "not incognito",
     "play song"),
])
def test_constraint_binds_its_clause(tmp_path, text, first,
                                     cons, second):
    panel = make_panel(tmp_path)
    say(panel, text)
    gs = goals(panel)
    assert gs[0].startswith(first) and cons in gs[0], gs
    assert gs[1].startswith(second), gs
    assert cons not in gs[1], gs


@pytest.mark.parametrize("text,want", [
    # Different-verb negation stays an independent no,
    # never smeared as a constraint on the sibling.
    ("chrome kholo lekin gaana mat bajao, what is 2+2",
     ["chrome kholo"]),
    ("open chrome but do not play song, what is 2+2",
     ["open chrome"]),
    ("gaana bajao, chrome mat kholo, calculator kholo",
     ["gaana bajao", "calculator kholo"]),
    ("play song, do not open chrome, and what is 3+3",
     ["play song"]),
    ("chrome kholo, gaana mat bajao, what is 4+4",
     ["chrome kholo"]),
])
def test_negated_clause_independent(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert goals(panel) == want, tasks(panel)
    assert all("constraint" not in g for g in goals(panel)), \
        goals(panel)
    assert out["status"] == "queued", out


def test_constraint_differing_duplicate_not_deduped(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "open chrome, open chrome but not incognito, "
               "and what is 2+2")
    gs = goals(panel)
    assert len(gs) == 2, gs
    assert any("constraint" in g for g in gs), gs


def test_hindi_constraint_differing_not_deduped(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "chrome kholo, chrome kholo lekin incognito "
               "mat kholo, what is 2+2")
    gs = goals(panel)
    assert sum(g.startswith("chrome kholo") for g in gs) == 2, gs
    assert any("incognito" in g for g in gs), gs


def test_exception_named_in_goal_not_dropped(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "open chrome except settings, and play song")
    gs = goals(panel)
    assert gs and "except settings" in gs[0], gs
    assert "play song" in gs[0] or "play song" in gs, gs


# ---- 5. correction supersede, in compound and vs pending
@pytest.mark.parametrize("text,want,dead", [
    ("open chrome, nahi calculator kholo, gaana bajao",
     ["calculator kholo", "gaana bajao"], "open chrome"),
    ("calculator kholo, nahi chrome kholo, gaana bajao",
     ["chrome kholo", "gaana bajao"], "calculator"),
    ("open calculator, actually open chrome, play song",
     ["open chrome", "play song"], "calculator"),
    ("chrome kholo, actually gaana bajao, what is 2+2",
     ["gaana bajao"], "chrome"),
    ("play song, actually open chrome, and what is 2+2",
     ["open chrome"], "play song"),
])
def test_correction_clause_supersedes_previous(
        tmp_path, text, want, dead):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert goals(panel) == want, tasks(panel)
    assert dead in out["answer"], out["answer"]
    assert "supersede" in out["answer"], out["answer"]


@pytest.mark.parametrize("setup,corr,queued", [
    ("delete notes.txt and open chrome",
     "nahi report.txt delete karo", "report.txt delete karo"),
    ("pay 500 rupees and open chrome",
     "nahi 300 rupees pay karo", "300 rupees pay karo"),
])
def test_correction_reply_to_pending_gates_clean(
        tmp_path, setup, corr, queued):
    panel = make_panel(tmp_path)
    say(panel, setup)
    out = say(panel, corr)
    assert out["status"] == "confirm", out
    assert ("'nahi " not in out["answer"]), out["answer"]
    out = say(panel, "haan")
    # Gated correction lands in waiting_approval, never
    # queued straight past the gate, goal without "nahi".
    assert (queued, "waiting_approval") in tasks(panel), \
        tasks(panel)
    assert all(not g.startswith("nahi") for g in goals(panel))


def test_correction_reply_plain_goal_clean(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "delete notes.txt and open chrome")
    out = say(panel, "nahi calculator kholo")
    assert out["status"] == "queued", out
    assert goals(panel) == ["open chrome", "calculator kholo"]


# ---- 6. dependent arithmetic exact, never queued
@pytest.mark.parametrize("text,expect", [
    ("what is 6*6, usme 4 jodo, and open chrome", "= 40"),
    ("what is 20-5, usko 5 se divide karo, and open chrome",
     "= 3"),
    ("what is 3*3, square that, and open chrome", "= 81"),
    ("what is 10+10, half that, and open chrome", "= 10"),
    ("what is 5+5, triple that, and open chrome", "= 30"),
    ("2+2 kitna hai, uska double karo, chrome kholo", "= 8"),
    ("what is 4+4, uska triple karo, chrome kholo", "= 24"),
    ("what is 9+1, usko 2 se multiply karo, chrome kholo",
     "= 20"),
    ("what is 9+1, iska aadha karo, chrome kholo", "= 5"),
    ("what is 3+3, uska square karo, chrome kholo", "= 36"),
])
def test_dependent_arithmetic_compound(tmp_path, text, expect):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert expect in out["answer"], out["answer"]
    assert len(goals(panel)) == 1, tasks(panel)
    assert "chrome" in goals(panel)[0], goals(panel)


@pytest.mark.parametrize("text", [
    "triple that", "uska double karo", "usko 2 se divide karo",
])
def test_dependent_arithmetic_no_referent_clarifies(
        tmp_path, text):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] == "clarify", out
    assert tasks(panel) == []


# ---- 7. task-control compound, wrong-task refusal, priority
def test_control_compound_each_target(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "open chrome")
    say(panel, "play song")
    out = say(panel, "pehla pause karo aur dusra cancel karo")
    assert out["status"] == "done", out
    snap = {t["goal"]: t
            for t in panel.progress.snapshot()["tasks"]}
    assert snap["open chrome"]["pause_requested"] is True
    assert snap["play song"]["state"] == "killed"


def test_control_compound_with_arithmetic(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "open chrome")
    say(panel, "play song")
    out = say(panel, "dono pause karo aur what is 2+2")
    assert out["status"] == "done", out
    assert "(2+2) = 4" in out["answer"]
    snap = panel.progress.snapshot()["tasks"]
    assert all(t["pause_requested"] for t in snap), snap


@pytest.mark.parametrize("ctrl", [
    "teesra pause karo", "calculator wala cancel karo",
    "teesra cancel karo",
])
def test_wrong_task_control_refused(tmp_path, ctrl):
    panel = make_panel(tmp_path)
    say(panel, "open chrome")
    say(panel, "play song")
    out = say(panel, ctrl)
    assert out["status"] == "clarify", out
    assert tasks(panel) == [("open chrome", "queued"),
                            ("play song", "queued")]


def test_priority_word_order_honest_no_jump_claim(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "urgent open chrome, play song, "
                     "what is 2+2")
    gs = goals(panel)
    assert gs[0].endswith("open chrome"), gs
    assert gs[1] == "play song", gs
    assert "(2+2) = 4" in out["answer"]


# ---- 8. reminder/gated/arithmetic aggregate exact
@pytest.mark.parametrize("text", [
    "remind me at 5pm dawai, delete notes.txt, what is 2+2",
    "delete notes.txt, remind me at 5pm dawai, what is 2+2",
])
def test_reminder_gated_arith_aggregate(tmp_path, text):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] == "confirm", out
    assert "(2+2) = 4" in out["answer"]
    assert [j.goal for j in panel.scheduler.list()] == ["dawai"]
    out = say(panel, "haan")
    assert tasks(panel) == [("delete notes.txt",
                             "waiting_approval")], tasks(panel)


def test_haan_after_plain_compound_idle(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "open chrome, what is 2+2")
    out = say(panel, "haan")
    assert out["status"] == "idle", out
    assert goals(panel) == ["open chrome"]


# ---- 9. concurrency / mid-compound / partial aggregate
def test_concurrent_duplicate_compound_once(tmp_path):
    panel = make_panel(tmp_path)
    threads = [threading.Thread(
        target=lambda i=i: panel.conversation.handle(
            "open chrome, play song, and what is 2+2",
            session=f"s{i}")) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert all(not t.is_alive() for t in threads)
    assert sorted(goals(panel)) == ["open chrome", "play song"]


def test_concurrent_two_gated_haan_once_each(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "delete notes.txt, pay 200 rupees, "
               "and open chrome")
    threads = [threading.Thread(
        target=lambda: panel.conversation.handle(
            "haan", session="chat")) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert all(not t.is_alive() for t in threads)
    gs = goals(panel)
    # Concurrent haans resolve each queued confirm at most
    # once; no duplicate gated task is created.
    assert gs.count("delete notes.txt") <= 1, gs
    assert sum("pay 200" in g for g in gs) <= 1, gs
    assert "open chrome" in gs


def _slow_first(panel, compound, control_text):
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
        panel.conversation.handle(compound, session="chat")))
    thread.start()
    assert started.wait(10)
    panel.conversation.handle(control_text, session="chat")
    release.set()
    thread.join(10)
    assert not thread.is_alive()
    return out


def test_cancel_mid_compound_stops_remaining(tmp_path):
    panel = make_panel(tmp_path)
    out = _slow_first(
        panel, "open chrome, play song, and what is 2+2",
        "cancel task")
    assert "play song" not in goals(panel), tasks(panel)
    assert out["status"] in ("cancelled", "partial"), out


def test_partial_aggregate_names_every_clause(tmp_path):
    panel = make_panel(tmp_path)
    orig = panel.conversation._dispatch

    def boom(parsed, **kw):
        if "notes" in (kw.get("original") or ""):
            raise RuntimeError("executor crash")
        return orig(parsed, **kw)
    panel.conversation._dispatch = boom
    out = say(panel, "open notes.txt, play song, open chrome, "
                     "and what is 2+2")
    assert out["status"] == "partial", out
    for name in ("notes.txt", "play song", "open chrome",
                 "(2+2) = 4"):
        assert name in out["answer"], out["answer"]
    assert sorted(goals(panel)) == ["open chrome", "play song"]
