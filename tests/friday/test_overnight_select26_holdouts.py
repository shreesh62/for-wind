"""Overnight select26 holdouts (2026-12-25).

Clarify-resume completeness: a multi-match selector clarify
("Kaunsa job edit karun?") was a dead end -- answering with a
number/name did not resume the edit.  Same dead-end class in
the sibling selector clarifies (cancel, approval, forget,
task pause/resume) and the sign-in service clarify.  Every
clarify the engine asks must be answerable by bare number,
ordinal word (English + Hinglish), exact/partial name, or a
"nahi dusra wala" correction; an unrelated new command
abandons the pending clarify cleanly and an expired pending
never hijacks a later bare answer.
"""
from __future__ import annotations

import re

import pytest


@pytest.fixture()
def panel(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile, ProfileStore)
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def _job(panel, goal, daily_time):
    from friday.brain.scheduler import Job
    return panel.scheduler.create(
        Job(goal=goal, kind="daily", daily_time=daily_time))


def _gym_jobs(panel):
    # Interleaved so the matches are NOT the first jobs in the
    # full list: a number pick must index the listed matches,
    # never the whole job list.
    _job(panel, "read book", "06:00")
    _job(panel, "gym alpha", "07:00")
    _job(panel, "gym beta", "18:00")


def _listed(answer):
    """Goals in the order the clarify listed them, numbered."""
    answer = answer.split(". Number ya naam bolo")[0]
    pairs = re.findall(r"(\d+)\.\s*([^;]+)", answer)
    return [g.strip().rstrip(".") for _n, g in
            sorted(pairs, key=lambda p: int(p[0]))]


def _times(panel):
    return {j.goal: j.daily_time
            for j in panel.scheduler.list()}


# -- schedule edit selector -------------------------------------

@pytest.mark.parametrize("answer", [
    "2", "dusra", "dusra wala", "nahi dusra wala",
    "second", "2nd", "number 2",
])
def test_edit_clarify_ordinal_resumes(panel, answer):
    _gym_jobs(panel)
    out = panel.conversation.handle("gym reminder ko 8am kar do")
    assert out["status"] == "clarify", out
    listed = _listed(out["answer"])
    assert len(listed) == 2, out
    out = panel.conversation.handle(answer)
    assert out["status"] == "done", out
    times = _times(panel)
    assert times[listed[1]] == "08:00", times
    assert times[listed[0]] != "08:00", times
    assert times["read book"] == "06:00", times


@pytest.mark.parametrize("answer", [
    "pehla", "pehla wala", "first", "1",
])
def test_edit_clarify_first_resumes(panel, answer):
    _gym_jobs(panel)
    out = panel.conversation.handle("gym reminder ko 8am kar do")
    listed = _listed(out["answer"])
    out = panel.conversation.handle(answer)
    assert out["status"] == "done", out
    times = _times(panel)
    assert times[listed[0]] == "08:00", times
    assert times[listed[1]] != "08:00", times


@pytest.mark.parametrize("answer", [
    "gym beta", "beta", "beta wala", "nahi beta wala",
])
def test_edit_clarify_name_resumes(panel, answer):
    _gym_jobs(panel)
    out = panel.conversation.handle("gym reminder ko 8am kar do")
    assert out["status"] == "clarify", out
    out = panel.conversation.handle(answer)
    assert out["status"] == "done", out
    times = _times(panel)
    assert times["gym beta"] == "08:00", times
    assert times["gym alpha"] == "07:00", times


def test_edit_no_selector_clarify_resumes(panel):
    _gym_jobs(panel)
    out = panel.conversation.handle("reminder ko 8am kar do")
    assert out["status"] == "clarify", out
    assert len(_listed(out["answer"])) == 3, out
    out = panel.conversation.handle("read book")
    assert out["status"] == "done", out
    assert _times(panel)["read book"] == "08:00"


def test_edit_unknown_selector_clarify_resumes(panel):
    _gym_jobs(panel)
    out = panel.conversation.handle(
        "xyzzy reminder ko 8am kar do")
    assert out["status"] == "clarify", out
    out = panel.conversation.handle("gym alpha")
    assert out["status"] == "done", out
    assert _times(panel)["gym alpha"] == "08:00"
    assert _times(panel)["gym beta"] == "18:00"


def test_edit_clarify_out_of_range_reasks(panel):
    _gym_jobs(panel)
    panel.conversation.handle("gym reminder ko 8am kar do")
    out = panel.conversation.handle("9")
    assert out["status"] == "clarify", out
    assert _times(panel)["gym alpha"] == "07:00"
    out = panel.conversation.handle("beta")
    assert out["status"] == "done", out
    assert _times(panel)["gym beta"] == "08:00"


def test_edit_clarify_still_ambiguous_narrows(panel):
    _job(panel, "gym alpha run", "07:00")
    _job(panel, "gym beta run", "18:00")
    _job(panel, "gym gamma walk", "09:00")
    out = panel.conversation.handle("gym reminder ko 8am kar do")
    assert len(_listed(out["answer"])) == 3, out
    out = panel.conversation.handle("run")
    assert out["status"] == "clarify", out
    listed = _listed(out["answer"])
    assert len(listed) == 2, out
    out = panel.conversation.handle("dusra")
    assert out["status"] == "done", out
    times = _times(panel)
    assert times[listed[1]] == "08:00", times
    assert times["gym gamma walk"] == "09:00", times


def test_edit_clarify_unrelated_command_abandons(panel):
    _gym_jobs(panel)
    panel.conversation.handle("gym reminder ko 8am kar do")
    out = panel.conversation.handle(
        "remind me daily 9am to stretch")
    assert out["status"] == "done", out
    # The pending edit is gone: a bare number now edits nothing.
    out = panel.conversation.handle("2")
    assert out["status"] != "done" or \
        out["intent"] != "schedule_edit", out
    times = _times(panel)
    assert times["gym alpha"] == "07:00", times
    assert times["gym beta"] == "18:00", times


def test_edit_clarify_expired_never_hijacks(panel):
    _gym_jobs(panel)
    panel.conversation.handle("gym reminder ko 8am kar do")
    pend = panel.conversation._pending.get("chat")
    assert pend is not None
    pend.created -= 10000
    out = panel.conversation.handle("2")
    assert out["intent"] != "schedule_edit" or \
        out["status"] != "done", out
    times = _times(panel)
    assert times["gym alpha"] == "07:00", times
    assert times["gym beta"] == "18:00", times


# -- schedule cancel selector -----------------------------------

@pytest.mark.parametrize("answer,expect", [
    ("2", 1), ("dusra", 1), ("nahi dusra wala", 1),
    ("pehla", 0), ("1", 0),
])
def test_cancel_clarify_ordinal_resumes(panel, answer, expect):
    _gym_jobs(panel)
    out = panel.conversation.handle("gym reminder cancel karo")
    assert out["status"] == "clarify", out
    listed = _listed(out["answer"])
    assert len(listed) == 2, out
    out = panel.conversation.handle(answer)
    assert out["status"] == "confirm", out
    assert listed[expect] in out["answer"], out
    out = panel.conversation.handle("haan")
    assert out["status"] == "done", out
    goals = [j.goal for j in panel.scheduler.list()]
    assert listed[expect] not in goals, goals
    assert listed[1 - expect] in goals, goals
    assert "read book" in goals, goals


@pytest.mark.parametrize("answer", ["gym beta", "beta"])
def test_cancel_clarify_name_resumes(panel, answer):
    _gym_jobs(panel)
    panel.conversation.handle("gym reminder cancel karo")
    out = panel.conversation.handle(answer)
    assert out["status"] == "confirm", out
    assert "gym beta" in out["answer"], out
    panel.conversation.handle("haan")
    goals = [j.goal for j in panel.scheduler.list()]
    assert "gym beta" not in goals, goals
    assert "gym alpha" in goals, goals


def test_cancel_no_selector_clarify_resumes(panel):
    _gym_jobs(panel)
    out = panel.conversation.handle("reminder cancel karo")
    assert out["status"] == "clarify", out
    assert len(_listed(out["answer"])) == 3, out
    out = panel.conversation.handle("dusra")
    assert out["status"] == "confirm", out


# -- approval selector ------------------------------------------

def _approvals(panel):
    from friday.api.routes.panel import Approval
    from friday.mechanisms import exact_approval_binding
    for i, action in enumerate(
            ["send email to teacher",
             "send message to friend"]):
        approval = Approval(
            chr(ord("a") + i) * 12, "email", action,
            amount=None,
            binding=exact_approval_binding(action, None, "",
                                       toggle="email"))
        panel.approvals[approval.id] = approval


@pytest.mark.parametrize("answer,status_of", [
    ("2", "send message to friend"),
    ("dusra", "send message to friend"),
    ("nahi dusra wala", "send message to friend"),
    ("pehla", "send email to teacher"),
    ("teacher", "send email to teacher"),
    ("send message to friend", "send message to friend"),
])
def test_approval_clarify_resumes(panel, answer, status_of):
    _approvals(panel)
    out = panel.conversation.handle("approve it")
    assert out["status"] == "clarify", out
    out = panel.conversation.handle(answer)
    assert out["status"] == "done", out
    decided = {a.action: a.status
               for a in panel.approvals.values()}
    assert decided[status_of] == "approved", decided
    other = [s for a, s in decided.items() if a != status_of]
    assert other == ["pending"], decided


def test_approval_clarify_unrelated_abandons(panel):
    _approvals(panel)
    panel.conversation.handle("approve it")
    out = panel.conversation.handle(
        "yaad rakho mera city delhi hai")
    assert out["status"] == "done", out
    out = panel.conversation.handle("2")
    assert all(a.status == "pending"
               for a in panel.approvals.values())


# -- forget selector --------------------------------------------

def _facts(panel):
    panel.memory.add_fact("exam alpha friday hai",
                          source="user")
    panel.memory.add_fact("exam beta monday hai",
                          source="user")
    panel.memory.add_fact("mera city delhi hai", source="user")


@pytest.mark.parametrize("answer", ["beta", "exam beta"])
def test_forget_clarify_name_resumes(panel, answer):
    _facts(panel)
    out = panel.conversation.handle("forget exam")
    assert out["status"] == "clarify", out
    assert len(_listed(out["answer"])) == 2, out
    out = panel.conversation.handle(answer)
    assert out["status"] == "confirm", out
    assert "beta" in out["answer"], out
    out = panel.conversation.handle("haan")
    assert out["status"] == "done", out
    texts = [f["text"] for f in
             panel.memory.list_items("fact", limit=50)]
    assert not any("beta" in t for t in texts), texts
    assert any("alpha" in t for t in texts), texts
    assert any("delhi" in t for t in texts), texts


def test_forget_clarify_ordinal_and_all(panel):
    _facts(panel)
    out = panel.conversation.handle("forget exam")
    listed = _listed(out["answer"])
    out = panel.conversation.handle("dusra")
    assert out["status"] == "confirm", out
    assert listed[1].split()[1] in out["answer"], out
    panel.conversation.handle("nahi")
    # "dono" picks every listed match, still confirm-gated.
    out = panel.conversation.handle("forget exam")
    assert out["status"] == "clarify", out
    out = panel.conversation.handle("dono")
    assert out["status"] == "confirm", out
    panel.conversation.handle("haan")
    texts = [f["text"] for f in
             panel.memory.list_items("fact", limit=50)]
    assert not any("exam" in t for t in texts), texts
    assert any("delhi" in t for t in texts), texts


# -- task pause / resume selector -------------------------------

def _tasks(panel):
    ids = []
    for goal in ("download photos archive",
                 "upload video render"):
        tid = panel.progress.create_task(goal)
        panel.progress.task_started(tid)
        ids.append(tid)
    return ids


def test_pause_clarify_resumes(panel):
    ids = _tasks(panel)
    out = panel.conversation.handle("pause the current task")
    assert out["status"] == "clarify", out
    listed = _listed(out["answer"])
    assert len(listed) == 2, out
    out = panel.conversation.handle("dusra")
    assert out["status"] == "done", out
    cards = [panel.progress.get(t) for t in ids]
    paused = [c["goal"] for c in cards
              if c["pause_requested"] is True]
    assert paused == [listed[1]], (paused, listed)


def test_resume_clarify_resumes(panel):
    ids = _tasks(panel)
    for tid in ids:
        panel.progress.request_pause(tid)
    out = panel.conversation.handle("resume that task")
    assert out["status"] == "clarify", out
    out = panel.conversation.handle("download")
    assert out["status"] == "done", out
    cards = {panel.progress.get(t)["goal"]:
             panel.progress.get(t) for t in ids}
    assert cards["download photos archive"][
        "pause_requested"] is False
    assert cards["upload video render"][
        "pause_requested"] is True


# -- sign-in service clarify ------------------------------------

def test_service_clarify_resumes(panel):
    out = panel.conversation.handle("login karo")
    assert out["status"] == "clarify", out
    out = panel.conversation.handle("gmail")
    assert out["intent"] == "sign_in", out
    assert out["status"] != "clarify", out


# -- selector answer shapes (pure) ------------------------------

@pytest.mark.parametrize("text,expect", [
    ("teesra", ("one", 2)),
    ("aakhri wala", ("one", 2)),
    ("last", ("one", 2)),
    ("3", ("one", 2)),
    ("dusra beta", ("one", 1)),
    ("dusra alpha", ("reask", None)),
    ("7", ("reask", None)),
    ("gym", ("narrow", [0, 1])),
    ("alpha", ("one", 0)),
    ("dono", ("all", None)),
    ("open chrome", None),
    ("remind me daily 9am to stretch", None),
    ("status batao", None),
])
def test_selector_answer_shapes(text, expect):
    from friday.conversation.engine import ConversationEngine
    options = [{"id": "a", "label": "gym alpha"},
               {"id": "b", "label": "gym beta"},
               {"id": "c", "label": "read book"}]
    assert ConversationEngine._selector_answer(
        options, text) == expect


def test_approval_clarify_money_pick_still_confirms(panel):
    from friday.api.routes.panel import Approval
    from friday.mechanisms import exact_approval_binding
    for i, (action, amount) in enumerate(
            [("pay invoice", 500), ("pay rent", 900)]):
        approval = Approval(
            chr(ord("a") + i) * 12, "shopping_payments",
            action, amount=amount,
            binding=exact_approval_binding(action, amount, "",
                                       toggle="shopping_payments"))
        panel.approvals[approval.id] = approval
    out = panel.conversation.handle("approve the payment one")
    assert out["status"] == "clarify", out
    out = panel.conversation.handle("dusra")
    # Money pick binds exactly and still confirm-gates.
    assert out["status"] == "confirm", out
    assert "900" in out["answer"], out
    out = panel.conversation.handle("haan")
    assert out["status"] == "done", out
    decided = {a.action: a.status
               for a in panel.approvals.values()}
    assert decided == {"pay invoice": "pending",
                       "pay rent": "approved"}, decided
