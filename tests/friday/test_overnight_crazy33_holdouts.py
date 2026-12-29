"""Overnight crazy33: compound/concurrent/cancel/recovery e2e.

Fresh shapes through conversation engine + panel/progress
fakes: reminder-first 3+ clause compounds, clause-crash
isolation, bare/demonstrative cancel at queued stage,
correction superseding a live task, cancel/pause arriving
mid-compound, and recovery pins (corrupt pending, clock
jump, restart restore, cancel at every progress stage).
Mechanisms, not phrases.  Fakes only; voice off, T21 gated.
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


# ---- 1. compound 3+ clauses, mixed lanes, ordering
def test_reminder_first_compound_not_swallowed(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "remind me tomorrow 9 am dawai, "
                     "play song, and open notes.txt")
    assert [j.goal for j in panel.scheduler.list()] == ["dawai"]
    goals = [g for g, _ in tasks(panel)]
    assert goals == ["play song", "open notes.txt"], goals
    assert out["status"] != "done" or "play song" in out["answer"]


def test_reminder_first_ambiguous_others_still_run(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "remind me at 5 dawai, what is 2+2, "
                     "and open chrome")
    assert out["status"] == "clarify", out
    assert "4" in out["answer"], out["answer"]
    assert [g for g, _ in tasks(panel)] == ["open chrome"]
    out = say(panel, "pm")
    assert out["status"] == "done", out
    assert [j.goal for j in panel.scheduler.list()] == ["dawai"]


@pytest.mark.parametrize("text,goal", [
    # Reminder content is compound under a "to" infinitive:
    # one job, nothing queued for now.
    ("remind me tomorrow 9 am to open chrome and play a song",
     "open chrome and play a song"),
    # Comma noun list is reminder content, not new clauses.
    ("remind me tomorrow 9 am dawai, gym aur paani",
     None),
])
def test_reminder_scoped_neighbours_stay_one_job(
        tmp_path, text, goal):
    panel = make_panel(tmp_path)
    say(panel, text)
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, [j.goal for j in jobs]
    if goal:
        assert jobs[0].goal == goal, jobs[0].goal
    assert tasks(panel) == []


def test_clause_crash_isolated_partial_truth(tmp_path):
    panel = make_panel(tmp_path)
    orig = panel.conversation._dispatch

    def boom(parsed, **kw):
        if "chrome" in (kw.get("original") or ""):
            raise RuntimeError("executor crash")
        return orig(parsed, **kw)
    panel.conversation._dispatch = boom
    out = say(panel, "open chrome, play song, and what is 2+2")
    assert out["status"] not in ("done", "queued"), out
    assert "4" in out["answer"], out["answer"]
    assert "fail" in out["answer"].lower(), out["answer"]
    assert [g for g, _ in tasks(panel)] == ["play song"]


def test_compound_goal_has_no_leading_conjunction(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "what is 2+3, open chrome, and close tab")
    goals = [g for g, _ in tasks(panel)]
    assert goals == ["open chrome", "close tab"], goals


def test_compound_denied_clause_partial_truth(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "browser band karo")
    out = say(panel, "open chrome, remind me tomorrow 9 am "
                     "dawai, and what is 2+2")
    assert out["status"] == "denied", out
    assert [j.goal for j in panel.scheduler.list()] == ["dawai"]
    assert "4" in out["answer"]


# ---- 2/3. concurrent + cancel at stages
def test_bare_cancel_with_live_tasks_asks_which(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "open chrome")
    say(panel, "play song")
    out = say(panel, "cancel")
    assert out["status"] == "clarify", out
    out = say(panel, "nahi dusra wala")
    assert out["status"] == "done", out
    states = dict(tasks(panel))
    assert states["open chrome"] == "killed", states
    assert states["play song"] == "queued", states


def test_bare_cancel_single_live_task_cancels_it(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "open chrome")
    out = say(panel, "cancel")
    assert out["status"] == "done", out
    assert dict(tasks(panel))["open chrome"] == "killed"


def test_bare_cancel_nothing_live_stays_idle(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "cancel")
    assert out["status"] == "idle", out
    assert tasks(panel) == []


@pytest.mark.parametrize("text", [
    "ye task cancel karo",
    "wo task band karo",
    "is task ko cancel karo",
])
def test_demonstrative_task_control_not_queued(tmp_path, text):
    panel = make_panel(tmp_path)
    say(panel, "open chrome")
    out = say(panel, text)
    assert out["status"] == "done", (text, out)
    assert [g for g, _ in tasks(panel)] == ["open chrome"]
    assert dict(tasks(panel))["open chrome"] == "killed"


@pytest.mark.parametrize("text", ["task roko",
                                  "ye wala task roko"])
def test_demonstrative_task_pause_not_queued(tmp_path, text):
    panel = make_panel(tmp_path)
    say(panel, "open chrome")
    out = say(panel, text)
    assert out["status"] == "done", (text, out)
    snap = panel.progress.snapshot()["tasks"]
    assert [t["goal"] for t in snap] == ["open chrome"]
    assert snap[0]["pause_requested"] is True, snap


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


def test_cancel_mid_compound_stops_remaining_clauses(tmp_path):
    panel = make_panel(tmp_path)
    _control, out = _slow_compound(panel, "cancel task")
    goals = [g for g, _ in tasks(panel)]
    assert "play song" not in goals, goals
    assert out["status"] in ("cancelled", "partial"), out
    assert "cancel" in out["answer"].lower(), out["answer"]


def test_pause_mid_compound_stops_remaining_clauses(tmp_path):
    panel = make_panel(tmp_path)
    _control, out = _slow_compound(panel, "ruk jao")
    goals = [g for g, _ in tasks(panel)]
    assert "play song" not in goals, goals
    assert out["status"] in ("paused", "partial",
                             "cancelled"), out


def test_concurrent_commands_all_truthful(tmp_path):
    panel = make_panel(tmp_path)
    outs = {}

    def work(text):
        outs[text] = panel.conversation.handle(
            text, session="chat")
    threads = [threading.Thread(target=work, args=(t,))
               for t in ("open chrome, play song, and "
                         "what is 2+2",
                         "status",
                         "remind me tomorrow 9 am dawai",
                         "what is 3+3")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(15)
    assert all(not t.is_alive() for t in threads)
    assert outs["what is 3+3"]["status"] == "done"
    assert [j.goal for j in panel.scheduler.list()] == ["dawai"]
    assert sorted(g for g, _ in tasks(panel)) == \
        ["open chrome", "play song"]


# ---- 5. correction mid-task
def test_correction_supersedes_live_task(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "open chrome")
    out = say(panel, "nahi firefox kholo")
    states = dict(tasks(panel))
    assert states["open chrome"] == "killed", states
    assert any("firefox" in g and s == "queued"
               for g, s in states.items()), states
    assert "chrome" in out["answer"], out["answer"]


def test_correction_without_live_task_just_acts(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "nahi firefox kholo")
    assert out["status"] == "queued", out
    assert len(tasks(panel)) == 1


def test_vague_correction_clarifies_never_queues(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "open chrome")
    out = say(panel, "wo wala nahi ye wala kholo")
    assert out["status"] == "clarify", out
    assert [g for g, _ in tasks(panel)] == ["open chrome"]


def test_bare_dusra_wala_without_choice_clarifies(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "open chrome")
    out = say(panel, "nahi dusra wala")
    assert out["status"] == "clarify", out
    assert dict(tasks(panel))["open chrome"] == "queued"


# ---- 4. recovery pins
def test_cancel_at_every_progress_stage_terminal():
    from friday.overlay.progress import ProgressTracker
    for stage in ("queued", "planning", "running",
                  "verifying", "waiting_approval", "paused"):
        tr = ProgressTracker()
        tid = tr.create_task("goal x")
        if stage != "queued":
            tr.task_started(tid)
        if stage in ("planning", "running", "verifying"):
            tr.plan_ready(tid, ["a", "b"])
        if stage in ("running", "verifying"):
            tr.step_started(tid, 0)
        if stage == "verifying":
            tr.step_verifying(tid, 0)
        if stage == "waiting_approval":
            tr.waiting_approval(tid, detail="pay?")
        if stage == "paused":
            tr.request_pause(tid)
            tr.mark_paused(tid)
        assert tr.request_cancel(tid) is True, stage
        assert tr.control_flags(tid)["cancel"] is True
        tr.task_done(tid, detail="late done")
        assert tr.get(tid)["state"] == "killed", stage


def test_restart_restore_running_is_interrupted_not_done():
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker()
    tid = tr.create_task("compound goal")
    tr.task_started(tid)
    tr.plan_ready(tid, ["a", "b"])
    tr.step_started(tid, 0)
    tr.step_done(tid, 0)
    tr.step_started(tid, 1)
    tr2 = ProgressTracker()
    assert tr2.restore_state(tr.export_state()) == 1
    assert tr2.snapshot()["tasks"][0]["state"] == "interrupted"
    assert tr2.restore_state({"tasks": "junk"}) == 0
    assert tr2.restore_state(None) == 0


def test_corrupt_pending_and_clock_jump_honest(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "remind me at 5 dawai")
    for f in tmp_path.rglob("*pending*"):
        f.write_text("{corrupt!!!", encoding="utf-8")
    panel2 = make_panel(tmp_path)
    out = say(panel2, "pm")
    assert out["status"] == "clarify", out
    assert panel2.scheduler.list() == []

    panel3 = make_panel(tmp_path / "b")
    say(panel3, "remind me at 5 dawai")
    import time
    panel3.conversation.clock = lambda: time.time() - 86400
    out = say(panel3, "pm")
    assert "expired" in out["answer"], out
    assert panel3.scheduler.list() == []
