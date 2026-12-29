"""Overnight crazy84: compound/concurrent round 2 holdouts.

Unseen shapes building on crazy33 (not repeating it):
Marathi connectors (mag/nantar/ani), semicolon/period
compounds, operator+operator+answer/draft mixing, negation
scoped to one clause, duplicate-clause dedupe, long-compound
bounds, dependency (then) failure skipping, named/ordinal
exact-clause cancel/pause/resume, pause-all->resume-all,
correction/cancel/pause mid-compound exactness, concurrent
same-goal dedupe race, and aggregate-status honesty
(clarify+failed, draft-failed+queued).  Mechanisms, not
phrases.  Fakes only; voice off, T21 gated, no sends.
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


def jobs(panel):
    return [j.goal for j in panel.scheduler.list()]


# ---- 1. Marathi/Hinglish connectors, mixed lanes
@pytest.mark.parametrize("text", [
    "play song mag remind me tomorrow 9 am dawai",
    "play song nantar remind me tomorrow 9 am dawai",
    "gaana bajao phir remind me tomorrow 9 am dawai",
    "gaana bajao aur remind me tomorrow 9 am dawai",
])
def test_connector_media_plus_reminder_both_run(tmp_path, text):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert jobs(panel) == ["dawai"], (text, out, jobs(panel))
    assert [g for g, _ in tasks(panel)] == [
        g for g, _ in tasks(panel) if "song" in g
        or "gaana" in g], tasks(panel)
    assert len(tasks(panel)) == 1, tasks(panel)


@pytest.mark.parametrize("text", [
    "what is 2+2 mag open notes.txt",
    "what is 2+2 nantar open notes.txt",
    "open notes.txt ani what is 2+2",
    "what is 2+2 ani open notes.txt",
])
def test_connector_answer_plus_file_both_run(tmp_path, text):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert "4" in out["answer"], (text, out)
    assert [g for g, _ in tasks(panel)] == ["open notes.txt"], \
        tasks(panel)


def test_reminder_first_mag_clause_escapes_scope(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "remind me tomorrow 9 am dawai mag play song")
    assert jobs(panel) == ["dawai"], jobs(panel)
    assert [g for g, _ in tasks(panel)] == ["play song"]


def test_reminder_content_mag_stays_scoped(tmp_path):
    # Neighbour: compound content under a "to" infinitive is
    # still ONE reminder, mag inside it is not a now-clause.
    panel = make_panel(tmp_path)
    say(panel, "remind me tomorrow 9 am to open chrome mag "
               "play a song")
    assert len(jobs(panel)) == 1, jobs(panel)
    assert tasks(panel) == []


# ---- 2. semicolon / period compounds
@pytest.mark.parametrize("text", [
    "open chrome; play song; what is 2+2",
    "open chrome. play song. what is 2+2",
    "open chrome; remind me tomorrow 9 am dawai",
])
def test_punctuation_compound_not_swallowed(tmp_path, text):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    goals = [g for g, _ in tasks(panel)]
    assert "open chrome" in goals, (text, out, goals)
    if "dawai" in text:
        assert jobs(panel) == ["dawai"], jobs(panel)
    else:
        assert "play song" in goals, goals
        assert "4" in out["answer"], out


# ---- 3. operator+operator+answer/draft mixing
def test_two_operator_plus_answer_all_accounted(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "open notes.txt, play song, and what is 2+2")
    assert [g for g, _ in tasks(panel)] == [
        "open notes.txt", "play song"], tasks(panel)
    assert "4" in out["answer"], out


def test_draft_file_answer_partial_honesty(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "open notes.txt, draft email to teacher "
                     "about leave, and what is 3+3")
    assert [g for g, _ in tasks(panel)] == ["open notes.txt"], \
        tasks(panel)
    assert "6" in out["answer"], out
    # Draft lane failed honestly (no model in VM): aggregate
    # must read partial, never queued/done for the whole.
    assert out["status"] == "partial", out


def test_clause_crash_isolated_in_operator_compound(tmp_path):
    panel = make_panel(tmp_path)
    orig = panel.conversation._dispatch

    def boom(parsed, **kw):
        if "notes" in (kw.get("original") or ""):
            raise RuntimeError("executor crash")
        return orig(parsed, **kw)
    panel.conversation._dispatch = boom
    out = say(panel, "open notes.txt, play song, and what is 2+2")
    assert out["status"] == "partial", out
    assert "fail" in out["answer"].lower(), out
    assert "4" in out["answer"], out
    assert [g for g, _ in tasks(panel)] == ["play song"]


# ---- 4. negation scoped to one clause only
def test_negated_middle_clause_others_run(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "play song, chrome mat kholo, and "
                     "what is 2+2")
    assert [g for g, _ in tasks(panel)] == ["play song"], \
        tasks(panel)
    assert "4" in out["answer"], out
    assert "nahi" in out["answer"].lower(), out


def test_only_plus_negation_fragment(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "sirf gaana bajao, chrome nahi")
    assert [g for g, _ in tasks(panel)] == ["gaana bajao"], \
        (out, tasks(panel))
    assert out["status"] == "queued", out


def test_negated_first_clause_others_run(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "song nako, notes.txt kholo ani what is 2+2")
    assert [g for g, _ in tasks(panel)] == ["notes.txt kholo"], \
        tasks(panel)
    assert "4" in out["answer"], out


# ---- 5. duplicate clause dedupe + long bounds
def test_duplicate_answer_clause_deduped(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "what is 2+2, what is 2+2, and open chrome")
    assert out["answer"].count("(2+2) = 4") == 1, out["answer"]
    assert "duplicate" in out["answer"].lower(), out["answer"]
    assert [g for g, _ in tasks(panel)] == ["open chrome"]


def test_answer_only_long_compound_all_computed(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, " and ".join(
        f"what is {i}+{i}" for i in range(5)))
    for i in range(5):
        assert f"{i}+{i}" in out["answer"], out["answer"]
    assert out["status"] == "done", out


def test_long_mixed_compound_all_accounted(tmp_path):
    panel = make_panel(tmp_path)
    text = ", ".join([f"open app{i}" for i in range(6)]
                     + [f"what is {i}+{i}" for i in range(6)])
    out = say(panel, text)
    assert len(tasks(panel)) == 6, tasks(panel)
    for i in range(6):
        assert f"{i}+{i}" in out["answer"], out["answer"]


def test_very_long_compound_bounded_honestly(tmp_path):
    panel = make_panel(tmp_path)
    text = " and ".join(f"what is {i}+1" for i in range(40))
    out = say(panel, text)
    assert out["status"] == "partial", out["status"]
    assert "nahi chalaye" in out["answer"], out["answer"][-300:]


# ---- 6. dependency ordering
def test_then_dependent_skipped_on_failure(tmp_path):
    panel = make_panel(tmp_path)
    orig = panel.conversation._dispatch

    def boom(parsed, **kw):
        if "chrome" in (kw.get("original") or ""):
            raise RuntimeError("executor crash")
        return orig(parsed, **kw)
    panel.conversation._dispatch = boom
    out = say(panel, "open chrome, then remind me tomorrow "
                     "9 am dawai, and what is 2+2")
    assert jobs(panel) == [], jobs(panel)
    assert "4" in out["answer"], out
    assert "skip" in out["answer"].lower(), out["answer"]
    assert out["status"] == "partial", out


def test_then_dependent_runs_after_success_in_order(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "open notes.txt, then remind me tomorrow "
               "9 am dawai, and what is 2+2")
    assert [g for g, _ in tasks(panel)] == ["open notes.txt"]
    assert jobs(panel) == ["dawai"]


def test_conditional_fallback_stays_one_goal(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "open notes.txt, if that fails play song instead")
    goals = [g for g, _ in tasks(panel)]
    assert len(goals) == 1 and "if that fails" in goals[0], goals


# ---- 7. named / ordinal exact-clause control
@pytest.mark.parametrize("ctrl,dead,alive", [
    ("play song wala task cancel karo", "play song",
     "open chrome"),
    ("cancel the play song task", "play song", "open chrome"),
    ("dusra task cancel karo", "play song", "open chrome"),
    ("pehla task cancel karo", "open chrome", "play song"),
])
def test_named_ordinal_cancel_exact_clause(
        tmp_path, ctrl, dead, alive):
    panel = make_panel(tmp_path)
    say(panel, "open chrome, play song, and what is 2+2")
    out = say(panel, ctrl)
    assert out["status"] == "done", (ctrl, out)
    states = dict(tasks(panel))
    assert states[dead] == "killed", states
    assert states[alive] == "queued", states
    assert len(states) == 2, states


def test_named_cancel_goal_with_verb(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "gaana bajao, open notes.txt, and what is 2+2")
    out = say(panel, "gaana bajao wala task cancel karo")
    assert out["status"] == "done", out
    states = dict(tasks(panel))
    assert states["gaana bajao"] == "killed", states
    assert states["open notes.txt"] == "queued", states


def test_named_pause_then_resume_exact(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "open chrome, play song, and what is 2+2")
    out = say(panel, "notes.txt wala task roko")
    assert out["status"] == "clarify", out
    out = say(panel, "play song wala task roko")
    assert out["status"] == "done", out
    snap = {t["goal"]: t
            for t in panel.progress.snapshot()["tasks"]}
    assert snap["play song"]["pause_requested"] is True, snap
    assert snap["open chrome"]["pause_requested"] is False, snap
    out = say(panel, "play song task resume karo")
    assert out["status"] == "done", out
    snap = {t["goal"]: t
            for t in panel.progress.snapshot()["tasks"]}
    assert snap["play song"]["pause_requested"] is False, snap


def test_named_cancel_no_match_clarifies_never_queues(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "open chrome")
    out = say(panel, "play song wala task cancel karo")
    assert out["status"] == "clarify", out
    assert tasks(panel) == [("open chrome", "queued")]


def test_named_cancel_ambiguous_clarifies(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "open chrome")
    say(panel, "open chrome settings")
    out = say(panel, "chrome task cancel karo")
    assert out["status"] == "clarify", out
    assert all(s == "queued" for _, s in tasks(panel)), \
        tasks(panel)
    assert len(tasks(panel)) == 2


# ---- 8. pause/resume compound
def test_pause_all_then_resume_all(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "open chrome, play song, and what is 2+2")
    out = say(panel, "sab tasks pause karo")
    assert out["status"] == "done", out
    out = say(panel, "sab tasks resume karo")
    assert out["status"] == "done", out
    snap = panel.progress.snapshot()["tasks"]
    assert all(t["pause_requested"] is False for t in snap), snap


def test_pause_all_then_bare_resume_resumes_tasks(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "open chrome, play song, and what is 2+2")
    say(panel, "sab tasks pause karo")
    out = say(panel, "resume karo")
    assert out["status"] == "done", out
    snap = panel.progress.snapshot()["tasks"]
    assert all(t["pause_requested"] is False for t in snap), snap


def test_dono_tasks_pause_resume(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "open chrome, play song, and what is 2+2")
    out = say(panel, "dono tasks pause karo")
    assert out["status"] == "done", out
    snap = panel.progress.snapshot()["tasks"]
    assert all(t["pause_requested"] is True for t in snap), snap
    out = say(panel, "dono tasks resume karo")
    assert out["status"] == "done", out
    snap = panel.progress.snapshot()["tasks"]
    assert all(t["pause_requested"] is False for t in snap), snap
    assert len(snap) == 2, snap


# ---- 9. mid-compound control exactness
def _slow_compound(panel, control_text):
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
            "open chrome, play song, and what is 2+2",
            session="chat")))
    thread.start()
    assert started.wait(10)
    control = panel.conversation.handle(control_text,
                                        session="chat")
    release.set()
    thread.join(10)
    assert not thread.is_alive()
    return control, out


def test_correction_mid_compound_supersedes(tmp_path):
    panel = make_panel(tmp_path)
    _ctrl, out = _slow_compound(panel, "nahi firefox kholo")
    states = dict(tasks(panel))
    assert "play song" not in states, states
    assert states.get("open chrome") == "killed", states
    assert any("firefox" in g and s == "queued"
               for g, s in states.items()), states
    assert out["status"] in ("cancelled", "partial"), out


def test_cancel_mid_compound_kills_started_clause(tmp_path):
    panel = make_panel(tmp_path)
    _ctrl, out = _slow_compound(panel, "cancel task")
    states = dict(tasks(panel))
    assert "play song" not in states, states
    assert states.get("open chrome") == "killed", states
    assert out["status"] in ("cancelled", "partial"), out


def test_pause_mid_compound_holds_started_clause(tmp_path):
    panel = make_panel(tmp_path)
    _ctrl, out = _slow_compound(panel, "ruk jao")
    snap = panel.progress.snapshot()["tasks"]
    goals = [t["goal"] for t in snap]
    assert "play song" not in goals, goals
    # Global pause deliberately does not queue the in-flight
    # clause ("queue nahi kiya taaki surprise na ho"): it is
    # either absent with that honest note, or held with
    # pause_requested -- never killed, never silently queued
    # to run on resume.
    chrome = [t for t in snap if t["goal"] == "open chrome"]
    if chrome:
        assert chrome[0]["pause_requested"] is True, snap
        assert chrome[0]["state"] != "killed", snap
    else:
        assert "queue nahi kiya" in out["answer"], out
    assert out["status"] in ("paused", "partial"), out
    # Resume afterwards must not silently run the clauses
    # that were stopped mid-compound.
    say(panel, "resume karo")
    assert "play song" not in [g for g, _ in tasks(panel)]


def test_named_cancel_mid_compound_stops_clause(tmp_path):
    panel = make_panel(tmp_path)
    _ctrl, out = _slow_compound(
        panel, "play song wala task cancel karo")
    goals = [g for g, _ in tasks(panel)]
    assert "play song" not in goals, goals
    assert out["status"] in ("cancelled", "partial"), out


# ---- 10. concurrency
def test_concurrent_same_goal_deduped_once(tmp_path):
    panel = make_panel(tmp_path)
    outs = {}

    def work(i):
        outs[i] = panel.conversation.handle(
            "open chrome", session=f"s{i}")
    threads = [threading.Thread(target=work, args=(i,))
               for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        # 60s: a compound handle takes ~9s isolated and
        # far longer under full-suite load (suite10 shard0
        # exceeded 15s); this guards deadlock, not latency.
        t.join(60)
    assert all(not t.is_alive() for t in threads)
    assert tasks(panel) == [("open chrome", "queued")], \
        tasks(panel)
    assert all(o["status"] == "queued" for o in outs.values())


def test_concurrent_same_app_conflicting_goals_both_queued(
        tmp_path):
    panel = make_panel(tmp_path)
    outs = {}

    def work(text, sess):
        outs[text] = panel.conversation.handle(
            text, session=sess)
    threads = [threading.Thread(
        target=work, args=(t, s)) for t, s in (
            ("open chrome", "a"), ("close chrome", "b"))]
    for t in threads:
        t.start()
    for t in threads:
        # 60s: a compound handle takes ~9s isolated and
        # far longer under full-suite load (suite10 shard0
        # exceeded 15s); this guards deadlock, not latency.
        t.join(60)
    assert sorted(g for g, _ in tasks(panel)) == [
        "close chrome", "open chrome"], tasks(panel)
    assert all(o["status"] == "queued" for o in outs.values())


def test_concurrent_compounds_both_truthful(tmp_path):
    panel = make_panel(tmp_path)
    outs = {}

    def work(text, sess):
        outs[sess] = panel.conversation.handle(
            text, session=sess)
    threads = [threading.Thread(
        target=work, args=(t, s)) for t, s in (
            ("open notes.txt, play song, and what is 2+2", "a"),
            ("remind me tomorrow 9 am dawai mag open calculator",
             "b"))]
    for t in threads:
        t.start()
    for t in threads:
        # 60s: a compound handle takes ~9s isolated and
        # far longer under full-suite load (suite10 shard0
        # exceeded 15s); this guards deadlock, not latency.
        t.join(60)
    assert all(not t.is_alive() for t in threads)
    assert "4" in outs["a"]["answer"], outs["a"]
    assert jobs(panel) == ["dawai"], jobs(panel)
    assert sorted(g for g, _ in tasks(panel)) == [
        "open calculator", "open notes.txt", "play song"], \
        tasks(panel)


# ---- 11. aggregate honesty
def test_clarify_plus_failed_is_partial_and_answerable(tmp_path):
    panel = make_panel(tmp_path)
    orig = panel.conversation._dispatch

    def boom(parsed, **kw):
        if "chrome" in (kw.get("original") or ""):
            raise RuntimeError("executor crash")
        return orig(parsed, **kw)
    panel.conversation._dispatch = boom
    out = say(panel, "open chrome, remind me at 5 dawai, and "
                     "what is 2+2")
    assert out["status"] == "partial", out
    assert "fail" in out["answer"].lower(), out
    assert "4" in out["answer"], out
    out = say(panel, "pm")
    assert out["status"] == "done", out
    assert jobs(panel) == ["dawai"], jobs(panel)
