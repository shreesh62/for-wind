"""crazy124 engine/task-control round2 holdouts.

Probed red at base 6e53927d: verb-first/numeric/Devanagari/
oblique/feminine/Marathi ordinal control clarified or queued
as operator work; skip/retry queued as work; negated control
queued; compound control+work queued whole or cancelled the
wrong task; approve-after-cancel approved a killed task;
resume-after-pause reported unknown while actually resuming;
progress questions went to the model lane instead of task
truth; 'kill all tasks' generic-clarified.  Mechanisms, not
phrases.  Fakes/tmp only; voice off, T21 gated, no sends.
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


def cards(panel):
    return panel.progress.snapshot()["tasks"]


def states(panel):
    return {c["goal"]: c["state"] for c in cards(panel)}


def seed(panel, goal, state="queued"):
    tid = panel.progress.create_task(
        goal, kind="operator", state="queued")
    assert tid
    if state != "queued":
        panel.progress._tasks[tid].state = state
    return tid


def seed3(panel):
    seed(panel, "open chrome")
    seed(panel, "play song")
    seed(panel, "download report", "running")


# -- A. ordinal control: verb-first, numeric, Devanagari,
#       oblique, feminine, Marathi verbs ---------------------
@pytest.mark.parametrize("text,dead", [
    ("cancel the second task", "play song"),
    ("cancel karo dusra task", "play song"),
    ("cancel dusra task", "play song"),
    ("cancel the last task", "download report"),
    ("cancel task number 2", "play song"),
    ("task 2 cancel karo", "play song"),
    ("2nd task cancel karo", "play song"),
    ("dusre task ko cancel karo", "play song"),
    ("dusre ko cancel karo", "play song"),
    ("dusre wala cancel karo", "play song"),
    ("dusri task cancel karo", "play song"),
    ("pehli task cancel karo", "open chrome"),
    ("teesri task cancel karo", "download report"),
    ("chautha task cancel karo", None),
    ("दूसरा task cancel karo", "play song"),
    ("दुसरा काम बंद करो", "play song"),
    ("दुसरं काम बंद कर", "play song"),
    ("दुसरे काम रद्द कर", "play song"),
    ("dusra kaam radd karo", "play song"),
    ("dusra task bandh karo", "play song"),
    ("dusra task stop karo", "play song"),
    ("stop the second task", "play song"),
    ("stop dusra task", "play song"),
])
def test_ordinal_cancel_shapes(tmp_path, text, dead):
    panel = make_panel(tmp_path)
    seed3(panel)
    out = say(panel, text)
    if dead is None:  # ordinal beyond live count: clarify
        assert out["status"] == "clarify", out
        assert len(cards(panel)) == 3
        assert "killed" not in states(panel).values()
        return
    assert out["status"] == "done", (text, out)
    assert dead in out["answer"], out
    assert len(cards(panel)) == 3, cards(panel)
    assert states(panel)[dead] in ("killed", "cancelling")
    for goal, state in states(panel).items():
        if goal != dead:
            assert state in ("queued", "running"), states(panel)


@pytest.mark.parametrize("text", [
    "pause the first task", "pehle task ko pause karo",
    "पहिलं काम थांबव", "pehla kaam thambav",
    "dusra task thambav",
])
def test_ordinal_pause_shapes(tmp_path, text):
    panel = make_panel(tmp_path)
    seed(panel, "open chrome", "running")
    seed(panel, "play song", "running")
    out = say(panel, text)
    assert out["status"] == "done", (text, out)
    assert len(cards(panel)) == 2
    paused = [c["goal"] for c in cards(panel)
              if c["pause_requested"]]
    assert len(paused) == 1, cards(panel)


@pytest.mark.parametrize("text", [
    "resume dusra task", "dusra task firse chalu karo",
    "dusra task dobara chalu karo",
])
def test_ordinal_resume_shapes(tmp_path, text):
    panel = make_panel(tmp_path)
    seed(panel, "open chrome")
    tid = seed(panel, "play song")
    panel.progress._tasks[tid].pause_requested = True
    out = say(panel, text)
    assert out["status"] == "done", (text, out)
    assert len(cards(panel)) == 2
    card = [c for c in cards(panel)
            if c["goal"] == "play song"][0]
    assert card["pause_requested"] is False, card


def test_sixth_task_beyond_count_clarifies(tmp_path):
    panel = make_panel(tmp_path)
    seed3(panel)
    for text in ("chhatha task cancel karo",
                 "sixth task cancel karo"):
        out = say(panel, text)
        assert out["status"] == "clarify", (text, out)
    assert len(cards(panel)) == 3
    assert "killed" not in states(panel).values()


# -- B. skip/retry: absent mechanism, honest clarify --------
@pytest.mark.parametrize("text", [
    "dusra task skip karo", "skip the second task",
    "skip dusra task", "dusra task retry karo",
    "retry dusra task", "phir se try karo dusra task",
    "skip karo", "retry karo",
])
def test_skip_retry_never_queues_as_work(tmp_path, text):
    panel = make_panel(tmp_path)
    seed3(panel)
    out = say(panel, text)
    assert out["status"] == "clarify", (text, out)
    assert len(cards(panel)) == 3, cards(panel)
    assert "killed" not in states(panel).values()


# -- C. negated control is a no-op ack, never queued --------
@pytest.mark.parametrize("text", [
    "dusra task mat cancel karo",
    "dusra task mat roko",
    "cancel nahi karna dusra task",
    "dusra task cancel nahi karna",
    "mat cancel karo dusra task",
])
def test_negated_control_acks_noop(tmp_path, text):
    panel = make_panel(tmp_path)
    seed3(panel)
    out = say(panel, text)
    assert out["status"] == "done", (text, out)
    assert len(cards(panel)) == 3, cards(panel)
    assert states(panel) == {
        "open chrome": "queued", "play song": "queued",
        "download report": "running"}


# -- D. compound control + work, multi-ordinal --------------
@pytest.mark.parametrize("text", [
    "dusra task cancel karo aur calculator kholo",
    "calculator kholo aur dusra task cancel karo",
    "sab tasks cancel karo aur calculator kholo",
])
def test_compound_control_and_work_both_run(tmp_path, text):
    panel = make_panel(tmp_path)
    seed3(panel)
    out = say(panel, text)
    goals = states(panel)
    assert any("calculator" in g for g in goals), goals
    if text.startswith("sab"):
        assert goals["open chrome"] == "killed", goals
        assert goals["play song"] == "killed", goals
    else:
        # dusra = play song, never the sibling clause's task
        assert goals["play song"] == "killed", goals
        assert goals["open chrome"] == "queued", goals
    assert out["status"] in ("done", "queued", "partial"), out


def test_compound_work_clause_not_wrong_task(tmp_path):
    panel = make_panel(tmp_path)
    seed3(panel)
    say(panel, "open chrome aur dusra task cancel karo")
    goals = states(panel)
    assert goals["play song"] == "killed", goals
    assert goals["open chrome"] == "queued", goals


@pytest.mark.parametrize("text", [
    "pehla aur dusra task cancel karo",
    "cancel first and second task",
    "dusra task cancel karo, pehla bhi cancel karo",
])
def test_multi_ordinal_cancel(tmp_path, text):
    panel = make_panel(tmp_path)
    seed3(panel)
    out = say(panel, text)
    goals = states(panel)
    assert goals["open chrome"] == "killed", (text, goals)
    assert goals["play song"] == "killed", (text, goals)
    assert goals["download report"] == "running", goals
    assert len(cards(panel)) == 3, cards(panel)
    assert out["status"] in ("done", "partial"), out


# -- E. approvals: orphan never approves --------------------
def _gated(panel):
    assert say(panel, "500 rupaye bhej do Aarav ko")[
        "status"] == "confirm"
    assert say(panel, "haan")["status"] == "waiting_approval"


def test_approve_after_cancel_refused(tmp_path):
    panel = make_panel(tmp_path)
    _gated(panel)
    say(panel, "sab tasks cancel karo")
    out = say(panel, "approve first")
    assert out["status"] in ("refused", "unknown", "idle",
                             "clarify"), out
    if out["status"] == "confirm":
        out = say(panel, "haan")
        assert out["status"] != "done", out
    assert list(states(panel).values()) == ["killed"]
    assert all(a.status != "approved"
               for a in panel.approvals.values())


def test_approve_confirm_then_cancel_then_haan(tmp_path):
    panel = make_panel(tmp_path)
    _gated(panel)
    assert say(panel, "approve first")["status"] == "confirm"
    say(panel, "sab tasks cancel karo")
    out = say(panel, "haan")
    assert not (out["status"] == "done"
                and "Approved" in out["answer"]), out
    assert list(states(panel).values()) == ["killed"]
    assert all(a.status != "approved"
               for a in panel.approvals.values())


def test_double_approve_second_idle(tmp_path):
    panel = make_panel(tmp_path)
    _gated(panel)
    assert say(panel, "approve first")["status"] == "confirm"
    assert say(panel, "haan")["status"] == "done"
    out = say(panel, "approve first")
    assert out["status"] == "idle", out
    out = say(panel, "haan")
    assert out["status"] == "idle", out


def test_reject_then_approve_idle(tmp_path):
    panel = make_panel(tmp_path)
    _gated(panel)
    assert say(panel, "reject first")["status"] == "confirm"
    assert say(panel, "haan")["status"] == "done"
    out = say(panel, "approve first")
    assert out["status"] == "idle", out
    assert list(states(panel).values()) == ["denied"]


def test_concurrent_haan_approves_once(tmp_path):
    panel = make_panel(tmp_path)
    _gated(panel)
    assert say(panel, "approve first")["status"] == "confirm"
    outs = {}
    barrier = threading.Barrier(3)

    def work(i):
        barrier.wait(timeout=10)
        outs[i] = say(panel, "haan")
    threads = [threading.Thread(target=work, args=(i,))
               for i in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    approved = [o for o in outs.values()
                if o["status"] == "done"
                and "Approved" in o["answer"]]
    assert len(approved) == 1, outs


# -- F. pause/resume truth + restart durability -------------
def test_pause_then_resume_reports_resumed(tmp_path):
    panel = make_panel(tmp_path)
    assert say(panel, "pause karo")["status"] == "done"
    out = say(panel, "open chrome")
    assert out["status"] == "paused", out
    out = say(panel, "resume karo")
    assert out["status"] == "done", out
    assert out.get("paused") is False, out
    assert say(panel, "open chrome")["status"] == "queued"


def test_restart_pause_durable_then_resume(tmp_path):
    panel = make_panel(tmp_path)
    assert say(panel, "pause karo")["status"] == "done"
    panel2 = make_panel(tmp_path)
    assert say(panel2, "open chrome")["status"] == "paused"
    out = say(panel2, "resume karo")
    assert out["status"] == "done", out
    assert say(panel2, "open chrome")["status"] == "queued"


def test_restart_kill_durable_confirm_lost_honest(tmp_path):
    panel = make_panel(tmp_path)
    assert say(panel, "500 rupaye bhej do Aarav ko")[
        "status"] == "confirm"
    say(panel, "kill switch")
    panel2 = make_panel(tmp_path)
    # Queued confirm is in-memory only: haan releases nothing.
    assert say(panel2, "haan")["status"] == "idle"
    assert say(panel2, "open chrome")["status"] == "killed"
    assert cards(panel2) == []


def test_kill_then_approve_blocked(tmp_path):
    panel = make_panel(tmp_path)
    _gated(panel)
    say(panel, "kill switch")
    out = say(panel, "approve first")
    assert out["status"] == "killed", out
    assert all(a.status != "approved"
               for a in panel.approvals.values())


# -- G. progress truth from snapshot, no model lane ---------
@pytest.mark.parametrize("text,fragment", [
    ("progress batao", "play song"),
    ("kitna hua", "open chrome"),
    ("tasks ka progress batao", "download report"),
    ("dusra task kitna hua", "play song"),
    ("play song kitna complete hua", "play song"),
])
def test_progress_answers_task_truth(tmp_path, text, fragment):
    panel = make_panel(tmp_path)
    seed3(panel)
    out = say(panel, text)
    assert out["status"] == "done", (text, out)
    assert fragment in out["answer"], out
    assert "model" not in out["answer"].lower(), out
    assert len(cards(panel)) == 3


def test_progress_no_tasks_honest(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "progress batao")
    assert out["status"] in ("done", "idle"), out
    assert "koi" in out["answer"].lower() or \
        "no " in out["answer"].lower(), out
    assert cards(panel) == []


# -- H. duplicates: politeness dedupes, constraint differs --
def test_duplicate_please_suffix_dedupes(tmp_path):
    panel = make_panel(tmp_path)
    seed(panel, "open chrome")
    out = say(panel, "open chrome please")
    assert out.get("duplicate") is True, out
    assert len(cards(panel)) == 1


@pytest.mark.parametrize("new", [
    "open chrome in incognito mode",
    "chrome kholo jaldi",
    "download report pdf me",
])
def test_constraint_differing_not_duplicate(tmp_path, new):
    panel = make_panel(tmp_path)
    seed(panel, "open chrome")
    seed(panel, "chrome kholo")
    seed(panel, "download report")
    out = say(panel, new)
    assert not out.get("duplicate"), out
    assert out["status"] == "queued", out


def test_gated_duplicate_never_bypasses_confirm(tmp_path):
    panel = make_panel(tmp_path)
    _gated(panel)
    out = say(panel, "500 rupaye bhej do Aarav ko")
    assert out["status"] == "confirm", out
    assert not out.get("duplicate"), out
    assert say(panel, "nahi")["status"] == "cancelled"
    assert list(states(panel).values()) == [
        "waiting_approval"]


# -- I. supersede: jagah / instead --------------------------
@pytest.mark.parametrize("text", [
    "chrome ki jagah calculator kholo",
    "actually calculator kholo instead",
])
def test_supersede_replaces_live_task(tmp_path, text):
    panel = make_panel(tmp_path)
    seed(panel, "open chrome")
    out = say(panel, text)
    goals = states(panel)
    assert goals["open chrome"] == "killed", goals
    assert any("calculator" in g and s == "queued"
               for g, s in goals.items()), goals
    assert out["status"] == "queued", out


# -- J. paused-state selector resume ------------------------
@pytest.mark.parametrize("text", [
    "paused wala resume karo",
    "jo pause hai use resume karo",
    "ruka hua task chalu karo",
])
def test_paused_selector_resumes_held(tmp_path, text):
    panel = make_panel(tmp_path)
    seed(panel, "open chrome")
    tid = seed(panel, "play song")
    panel.progress._tasks[tid].pause_requested = True
    out = say(panel, text)
    assert out["status"] == "done", (text, out)
    assert len(cards(panel)) == 2
    card = [c for c in cards(panel)
            if c["goal"] == "play song"][0]
    assert card["pause_requested"] is False, card


def test_paused_selector_none_held_clarifies(tmp_path):
    panel = make_panel(tmp_path)
    seed3(panel)
    out = say(panel, "paused wala resume karo")
    assert out["status"] in ("clarify", "idle"), out
    assert len(cards(panel)) == 3


# -- K. kill-all, wrong/unknown/already-done ----------------
def test_kill_all_tasks_cancels_not_killswitch(tmp_path):
    panel = make_panel(tmp_path)
    seed3(panel)
    out = say(panel, "kill all tasks")
    assert out["status"] == "done", out
    assert states(panel)["open chrome"] == "killed"
    assert states(panel)["play song"] == "killed"
    # Kill switch itself not tripped: new work still queues.
    assert say(panel, "calculator kholo")["status"] == "queued"


def test_already_done_named_cancel_honest(tmp_path):
    panel = make_panel(tmp_path)
    seed(panel, "open chrome", "done")
    out = say(panel, "open chrome task cancel karo")
    assert out["status"] in ("clarify", "idle"), out
    assert states(panel) == {"open chrome": "done"}


def test_unknown_named_cancel_clarifies(tmp_path):
    panel = make_panel(tmp_path)
    seed3(panel)
    out = say(panel, "spotify task cancel karo")
    assert out["status"] == "clarify", out
    assert len(cards(panel)) == 3
    assert "killed" not in states(panel).values()


def test_ambiguous_named_cancel_clarifies(tmp_path):
    panel = make_panel(tmp_path)
    seed(panel, "open chrome")
    seed(panel, "open chrome settings")
    out = say(panel, "chrome task cancel karo")
    assert out["status"] == "clarify", out
    assert "killed" not in states(panel).values()


# -- L. priority truth pin: urgency retained, not claimed ---
@pytest.mark.parametrize("text", [
    "urgent calculator kholo", "calculator kholo jaldi",
])
def test_urgency_retained_in_goal_not_reordered(
        tmp_path, text):
    panel = make_panel(tmp_path)
    seed(panel, "open chrome")
    out = say(panel, text)
    assert out["status"] == "queued", out
    goals = [c["goal"] for c in cards(panel)]
    assert goals[0] == "open chrome", goals
    assert any("calculator" in g for g in goals), goals
    assert "priority" not in out["answer"].lower() or \
        "nahi" in out["answer"].lower(), out
