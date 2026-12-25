"""Overnight crazy112: compound/concurrent/cancel/recovery r3.

Unseen shapes building on crazy33/84/94/96/101/103, probed
red at base 1edd360f: two consequential clauses in one
compound showed two confirms but only the last pending
survived, so one "haan" silently dropped the first delete;
a consequential clause beside a plain operator clause
("pay 500 and open chrome") confirmed/declined as one
goal, holding the innocent clause hostage; reported/quoted
clauses ("mom said delete notes.txt, and play song")
confirm-gated as if commanded; anaphoric arithmetic
("what is 2+2, multiply that by 3") queued as laptop work;
a constraint beside a second operator clause was acked
away instead of binding its task; ordinal/dono/both/wala
task control without the word "task" queued as operator
work; Devanagari connectors never split; aggregate status
read "queued" while a confirm was pending.  Mechanisms,
not phrases.  Fakes only; voice off, T21 gated, no sends.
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


# ---- 1. connectors incl Devanagari, answer order = command order
@pytest.mark.parametrize("text,goals", [
    ("क्रोम खोलो और गाना बजाओ और 2+2 कितना है",
     ["chrome kholo", "gaana bajao"]),
    ("chrome kholo; gaana bajao; what is 2+2",
     ["chrome kholo", "gaana bajao"]),
    ("gaana bajao mag chrome kholo nantar what is 2+2",
     ["gaana bajao", "chrome kholo"]),
])
def test_connector_compound_order(tmp_path, text, goals):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert [g for g, _ in tasks(panel)] == goals, tasks(panel)
    assert "4" in out["answer"], out
    # Answer segments appear in command order.
    positions = [out["answer"].index(g) for g in goals]
    assert positions == sorted(positions), out["answer"]


def test_answer_order_matches_command_order(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "what is 3+3, open chrome, and what is 2+2")
    assert out["answer"].index("(3+3) = 6") < \
        out["answer"].index("open chrome") < \
        out["answer"].index("(2+2) = 4"), out["answer"]


# ---- 2. dependent clause: result of first feeds second
@pytest.mark.parametrize("text,expect", [
    ("what is 2+2, multiply that by 3, and open chrome", "12"),
    ("what is 10+5, then divide it by 3, and open chrome", "5"),
    ("what is 7+1, add 2 to that, and open chrome", "10"),
    ("what is 9+1, subtract 4 from it, and open chrome", "6"),
    ("what is 3+3, double that, and open chrome", "12"),
])
def test_anaphoric_arithmetic_clause_computes(
        tmp_path, text, expect):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert [g for g, _ in tasks(panel)] == ["open chrome"], \
        tasks(panel)
    assert f"= {expect}" in out["answer"], out["answer"]


@pytest.mark.parametrize("text,expect", [
    ("multiply that by 3", "12"),
    ("divide it by 2", "2"),
    ("add 5 to that", "9"),
    ("double that", "8"),
])
def test_anaphoric_arithmetic_followup(tmp_path, text, expect):
    panel = make_panel(tmp_path)
    say(panel, "what is 2+2")
    out = say(panel, text)
    assert out["status"] == "done", out
    assert f"= {expect}" in out["answer"], out["answer"]
    assert tasks(panel) == []


def test_anaphoric_without_result_clarifies(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "multiply that by 3")
    assert out["status"] == "clarify", out
    assert tasks(panel) == []


def test_anaphoric_divide_by_zero_honest(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "what is 2+2, divide it by 0, and open chrome")
    assert [g for g, _ in tasks(panel)] == ["open chrome"]
    assert "undefined" in out["answer"].lower() or \
        "zero" in out["answer"].lower(), out["answer"]


# ---- 3. consequential clause gated, siblings proceed
@pytest.mark.parametrize("text,innocent,gated", [
    ("pay 500 rupees and open chrome",
     "open chrome", "pay 500 rupees"),
    ("delete notes.txt and open chrome",
     "open chrome", "delete notes.txt"),
    ("open chrome and delete notes.txt",
     "open chrome", "delete notes.txt"),
])
def test_consequential_beside_operator_split(
        tmp_path, text, innocent, gated):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] == "confirm", out
    assert [g for g, _ in tasks(panel)] == [innocent], \
        tasks(panel)
    assert gated in out["answer"], out["answer"]
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    # Declining the gated clause never kills the innocent one.
    assert tasks(panel) == [(innocent, "queued")], tasks(panel)


def test_consequential_approve_queues_only_gated(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "pay 500 rupees and open chrome")
    out = say(panel, "haan")
    assert out["status"] == "waiting_approval", out
    goals = [g for g, _ in tasks(panel)]
    assert "open chrome" in goals, goals
    assert any("pay 500" in g for g in goals), goals
    assert not any("pay" in g and "chrome" in g for g in goals), \
        goals


def test_aggregate_status_confirm_not_queued(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "open chrome, delete notes.txt, "
                     "and what is 2+2")
    assert out["status"] == "confirm", out
    assert "4" in out["answer"], out


# ---- 4. two gated clauses: approval for one never approves other
def test_two_confirms_both_survive_sequential(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "delete notes.txt, delete report.txt, "
                     "and what is 2+2")
    assert out["status"] == "confirm", out
    assert "notes.txt" in out["answer"]
    assert "report.txt" in out["answer"]
    out = say(panel, "haan")
    # First approval queues only the first; second re-asked.
    goals = [g for g, _ in tasks(panel)]
    assert goals == ["delete notes.txt"], goals
    assert "report.txt" in out["answer"], out
    assert out["status"] == "confirm", out
    out = say(panel, "haan")
    assert sorted(g for g, _ in tasks(panel)) == [
        "delete notes.txt", "delete report.txt"], tasks(panel)


def test_two_confirms_decline_first_second_still_asked(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "delete notes.txt, delete report.txt, "
               "and what is 2+2")
    out = say(panel, "nahi")
    assert tasks(panel) == [], tasks(panel)
    assert "report.txt" in out["answer"], out
    out = say(panel, "haan")
    assert [g for g, _ in tasks(panel)] == ["delete report.txt"]


def test_confirm_plus_clarify_both_survive(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "delete notes.txt, remind me at 5 dawai, "
                     "and what is 2+2")
    assert "4" in out["answer"], out
    out = say(panel, "haan")
    assert [g for g, _ in tasks(panel)] == ["delete notes.txt"], \
        (out, tasks(panel))
    # The clarify is presented next, not silently dropped.
    assert out["status"] == "clarify", out
    out = say(panel, "pm")
    assert out["status"] == "done", out
    assert jobs(panel) == ["dawai"], jobs(panel)


def test_clarify_plus_confirm_both_survive(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "remind me at 5 dawai, delete notes.txt, "
               "and what is 2+2")
    out = say(panel, "pm")
    assert jobs(panel) == ["dawai"], (out, jobs(panel))
    assert "notes.txt" in out["answer"], out
    out = say(panel, "haan")
    assert [g for g, _ in tasks(panel)] == ["delete notes.txt"]


def test_duplicate_consequential_clause_once(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "delete notes.txt, delete notes.txt, "
                     "and what is 2+2")
    assert out["answer"].count("Confirm karo") == 1, out["answer"]
    assert "duplicate" in out["answer"].lower(), out["answer"]
    say(panel, "haan")
    assert [g for g, _ in tasks(panel)] == ["delete notes.txt"]


# ---- 5. constraint scope across clauses (crazy94 neighbours)
@pytest.mark.parametrize("text,first,second", [
    ("chrome kholo lekin incognito mat kholo, gaana bajao",
     "chrome kholo", "gaana bajao"),
    ("open chrome but not incognito, and play song",
     "open chrome", "play song"),
    ("play song but not loud, and open chrome",
     "play song", "open chrome"),
])
def test_constraint_binds_its_clause_only(
        tmp_path, text, first, second):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    goals = [g for g, _ in tasks(panel)]
    assert len(goals) == 2, (out, goals)
    assert goals[0].startswith(first), goals
    assert goals[1] == second, goals
    # Constraint binds the first card's goal, not the second.
    assert "constraint" in goals[0], goals
    assert "constraint" not in goals[1], goals
    # Constraint named on its own clause, not acked away and
    # not smeared onto the sibling.
    assert "constraint" in out["answer"].lower() or \
        "incognito" in out["answer"] or \
        "loud" in out["answer"], out["answer"]


def test_constrained_clause_not_deduped_by_plain_sibling(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "chrome kholo")
    out = say(panel, "chrome kholo lekin incognito mat kholo, "
                     "gaana bajao")
    goals = [g for g, _ in tasks(panel)]
    assert sum(g.startswith("chrome kholo")
               for g in goals) == 2, (out, goals)
    assert any("constraint" in g for g in goals), goals
    assert "gaana bajao" in goals, goals


def test_negated_independent_clause_still_acked(tmp_path):
    # Neighbour: a full negated action is not a constraint on
    # the previous clause (crazy84 shape, new objects).
    panel = make_panel(tmp_path)
    out = say(panel, "gaana bajao, chrome mat kholo, "
                     "and what is 2+2")
    assert [g for g, _ in tasks(panel)] == ["gaana bajao"]
    assert "4" in out["answer"], out


# ---- 6. quoted / reported clause inert inside compound
@pytest.mark.parametrize("text,goal", [
    ('he said "open chrome", and play song', "play song"),
    ('usne bola "chrome kholo", gaana bajao', "gaana bajao"),
    ('"open chrome" aisa usne bola, gaana bajao', "gaana bajao"),
    ("mom said delete notes.txt, and play song", "play song"),
    ('she told me "delete notes.txt" and what is 2+2', None),
])
def test_reported_clause_inert_sibling_runs(tmp_path, text, goal):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    if goal:
        assert [g for g, _ in tasks(panel)] == [goal], \
            (out, tasks(panel))
    else:
        assert tasks(panel) == [], tasks(panel)
        assert "4" in out["answer"], out


@pytest.mark.parametrize("text", [
    "mom said delete notes.txt",
    'he said "delete notes.txt"',
    "he asked me to delete notes.txt and play song",
])
def test_reported_only_never_gates_or_queues(tmp_path, text):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] not in ("confirm", "queued"), out
    assert tasks(panel) == [], tasks(panel)


# ---- 7. task control without the word "task"
@pytest.mark.parametrize("ctrl,dead,alive", [
    ("pehla pause karo", None, None),
    ("dusra pause karo", None, None),
    ("last pause karo", None, None),
    ("previous task cancel karo", "open chrome", "play song"),
    ("pichla task cancel karo", "open chrome", "play song"),
    ("play song wala cancel karo", "play song", "open chrome"),
])
def test_control_without_task_noun(tmp_path, ctrl, dead, alive):
    panel = make_panel(tmp_path)
    say(panel, "open chrome")
    say(panel, "play song")
    out = say(panel, ctrl)
    assert out["status"] == "done", (ctrl, out)
    snap = {t["goal"]: t
            for t in panel.progress.snapshot()["tasks"]}
    assert len(snap) == 2, snap
    if dead:
        assert snap[dead]["state"] == "killed", snap
        assert snap[alive]["state"] == "queued", snap
    else:
        target = {"pehla": "open chrome"}.get(
            ctrl.split()[0], "play song")
        assert snap[target]["pause_requested"] is True, snap
        other = "play song" if target == "open chrome" \
            else "open chrome"
        assert snap[other]["pause_requested"] is False, snap


@pytest.mark.parametrize("ctrl", [
    "dono cancel karo", "both cancel karo",
    "sabko cancel karo", "dono pause karo",
])
def test_both_all_control_without_task_noun(tmp_path, ctrl):
    panel = make_panel(tmp_path)
    say(panel, "open chrome")
    say(panel, "play song")
    out = say(panel, ctrl)
    assert out["status"] == "done", (ctrl, out)
    snap = panel.progress.snapshot()["tasks"]
    assert len(snap) == 2, snap
    if "pause" in ctrl:
        assert all(t["pause_requested"] for t in snap), snap
    else:
        assert all(t["state"] == "killed" for t in snap), snap


def test_dono_with_three_tasks_clarifies(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "open chrome")
    say(panel, "play song")
    say(panel, "open notes.txt")
    out = say(panel, "dono cancel karo")
    assert out["status"] == "clarify", out
    assert all(s == "queued" for _, s in tasks(panel)), \
        tasks(panel)
    assert len(tasks(panel)) == 3


def test_named_wala_ambiguous_clarifies(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "open chrome")
    say(panel, "open chrome settings")
    out = say(panel, "chrome wala cancel karo")
    assert out["status"] == "clarify", out
    assert len(tasks(panel)) == 2
    assert all(s == "queued" for _, s in tasks(panel))


def test_ordinal_resume_without_task_noun(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "open chrome")
    say(panel, "play song")
    say(panel, "pehla pause karo")
    out = say(panel, "pehla resume karo")
    assert out["status"] == "done", out
    snap = {t["goal"]: t
            for t in panel.progress.snapshot()["tasks"]}
    assert snap["open chrome"]["pause_requested"] is False, snap
    assert len(snap) == 2, snap


def test_terminal_task_control_honest(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "open chrome")
    say(panel, "cancel karo")
    out = say(panel, "pehla resume karo")
    assert out["status"] in ("clarify", "idle"), out
    assert tasks(panel) == [("open chrome", "killed")]


# ---- 8. concurrency / mid-compound control / recovery
def test_concurrent_duplicate_compound_once(tmp_path):
    panel = make_panel(tmp_path)
    outs = {}

    def work(i):
        outs[i] = panel.conversation.handle(
            "open chrome, play song, and what is 2+2",
            session=f"s{i}")
    threads = [threading.Thread(target=work, args=(i,))
               for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert all(not t.is_alive() for t in threads)
    assert sorted(g for g, _ in tasks(panel)) == [
        "open chrome", "play song"], tasks(panel)


def test_concurrent_confirm_haan_once(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "delete notes.txt, and what is 2+2")
    outs = {}

    def work(i):
        outs[i] = panel.conversation.handle("haan", session="chat")
    threads = [threading.Thread(target=work, args=(i,))
               for i in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert all(not t.is_alive() for t in threads)
    assert [g for g, _ in tasks(panel)] == ["delete notes.txt"], \
        tasks(panel)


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
    control = panel.conversation.handle(control_text,
                                        session="chat")
    release.set()
    thread.join(10)
    assert not thread.is_alive()
    return control, out


def test_kill_mid_compound_stops_rest(tmp_path):
    panel = make_panel(tmp_path)
    _c, out = _slow_first(
        panel, "open chrome, play song, and what is 2+2",
        "cancel task")
    assert "play song" not in [g for g, _ in tasks(panel)]
    assert out["status"] in ("cancelled", "partial"), out


def test_correction_mid_compound_new_goal_only(tmp_path):
    panel = make_panel(tmp_path)
    _c, out = _slow_first(
        panel, "open chrome, play song, and what is 2+2",
        "nahi calculator kholo")
    goals = [g for g, _ in tasks(panel)]
    assert "play song" not in goals, goals
    assert any("calculator" in g for g in goals), goals
    assert out["status"] in ("cancelled", "partial"), out


def test_clause_crash_dependent_skip_independent_runs(tmp_path):
    panel = make_panel(tmp_path)
    orig = panel.conversation._dispatch

    def boom(parsed, **kw):
        if "chrome" in (kw.get("original") or ""):
            raise RuntimeError("executor crash")
        return orig(parsed, **kw)
    panel.conversation._dispatch = boom
    out = say(panel, "open chrome, then play song, "
                     "and what is 2+2")
    assert out["status"] == "partial", out
    assert "skip" in out["answer"].lower(), out["answer"]
    assert "4" in out["answer"], out


def test_partial_names_failed_clause(tmp_path):
    panel = make_panel(tmp_path)
    orig = panel.conversation._dispatch

    def boom(parsed, **kw):
        if "notes" in (kw.get("original") or ""):
            raise RuntimeError("executor crash")
        return orig(parsed, **kw)
    panel.conversation._dispatch = boom
    out = say(panel, "open notes.txt, play song, "
                     "and what is 2+2")
    assert out["status"] == "partial", out
    assert "notes.txt" in out["answer"], out["answer"]
    assert [g for g, _ in tasks(panel)] == ["play song"]


# ---- 9. tracker recovery: corrupt quarantine, resume truth
def test_restore_corrupt_entries_quarantined():
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker()
    tid = tr.create_task("compound goal")
    tr.task_started(tid)
    tr.plan_ready(tid, ["a", "b"])
    tr.step_started(tid, 0)
    tr.step_done(tid, 0)
    state = tr.export_state()
    state["tasks"].append({"id": 123, "goal": None})
    state["tasks"].append("junk")
    state["tasks"].append({"goal": "no id"})
    tr2 = ProgressTracker()
    assert tr2.restore_state(state) == 1
    snap = tr2.snapshot()["tasks"]
    assert len(snap) == 1, snap
    assert snap[0]["state"] == "interrupted", snap


def test_resume_never_redoes_completed_step():
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker()
    tid = tr.create_task("compound goal")
    tr.task_started(tid)
    tr.plan_ready(tid, ["a", "b"])
    tr.step_started(tid, 0)
    tr.step_done(tid, 0)
    tr.request_pause(tid)
    tr.mark_paused(tid)
    assert tr.request_resume(tid) is True
    snap = tr.snapshot()["tasks"][0]
    steps = snap.get("steps") or []
    done = [s for s in steps
            if isinstance(s, dict) and s.get("status") == "done"]
    assert len(done) == 1, snap


def test_cancel_terminal_task_honest():
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker()
    tid = tr.create_task("goal x")
    tr.task_started(tid)
    tr.task_done(tid, detail="done")
    assert tr.request_cancel(tid) is False
    assert tr.get(tid)["state"] != "killed"


# ---- 10. more neighbours: gates, reported, control, recovery
@pytest.mark.parametrize("text,goal", [
    ("teacher said submit homework, and open chrome",
     "open chrome"),
    ('didi boli "gaana bajao", chrome kholo', "chrome kholo"),
    ("he said that delete notes.txt, and play song",
     "play song"),
])
def test_reported_variants_inert(tmp_path, text, goal):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert [g for g, _ in tasks(panel)] == [goal], tasks(panel)


def test_anaphoric_send_result_stays_one_goal(tmp_path):
    # Dependent consequential clause naming the sibling's
    # result must not gate separately before it exists.
    panel = make_panel(tmp_path)
    out = say(panel, "search cats and send the result to mom")
    assert out["status"] == "confirm", out
    assert tasks(panel) == [], tasks(panel)


def test_two_plain_operator_stays_one_planner_goal(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "open chrome, play song")
    assert len(tasks(panel)) == 1, tasks(panel)


@pytest.mark.parametrize("ctrl", [
    "sab pause karo", "all pause karo", "dono resume karo",
])
def test_all_control_variants(tmp_path, ctrl):
    panel = make_panel(tmp_path)
    say(panel, "open chrome")
    say(panel, "play song")
    if "resume" in ctrl:
        say(panel, "dono pause karo")
    out = say(panel, ctrl)
    assert out["status"] == "done", (ctrl, out)
    snap = panel.progress.snapshot()["tasks"]
    assert len(snap) == 2, snap
    if "pause" in ctrl:
        assert all(t["pause_requested"] for t in snap), snap
    else:
        assert not any(t["pause_requested"] for t in snap), snap


def test_dono_nothing_live_honest(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "dono cancel karo")
    assert out["status"] in ("clarify", "idle"), out
    assert tasks(panel) == []


def test_confirm_queue_new_command_drops_queued_named(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "delete notes.txt, delete report.txt, "
               "and what is 2+2")
    out = say(panel, "open calculator")
    # Superseding command runs; both confirms die named,
    # neither resurfaces on the next haan.
    assert "report.txt" in out["answer"], out
    out = say(panel, "haan")
    assert out["status"] == "idle", out
    assert [g for g, _ in tasks(panel)] == ["open calculator"]


def test_restart_confirm_not_resurrected(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "delete notes.txt, delete report.txt, "
               "and what is 2+2")
    panel2 = make_panel(tmp_path)
    out = say(panel2, "haan")
    assert out["status"] == "idle", out
    assert tasks(panel2) == [], tasks(panel2)


def test_corrupt_pending_file_quarantined(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "remind me at 5 dawai, delete notes.txt, "
               "and what is 2+2")
    for f in tmp_path.rglob("*pending*"):
        f.write_text("{corrupt!!!", encoding="utf-8")
    panel2 = make_panel(tmp_path)
    out = say(panel2, "pm")
    assert out["status"] == "clarify", out
    assert jobs(panel2) == []
    assert tasks(panel2) == []


@pytest.mark.parametrize("text", [
    "what is 2+2, usko 3 se guna karo, and open chrome",
    "what is 2+2, that times 3, and open chrome",
])
def test_anaphoric_variants_compound(tmp_path, text):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert "= 12" in out["answer"], out["answer"]
    assert [g for g, _ in tasks(panel)] == ["open chrome"]


def test_progress_exact_after_partial(tmp_path):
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
    assert sorted(g for g, _ in tasks(panel)) == [
        "open chrome", "play song"], tasks(panel)
    # Every clause accounted in the aggregate answer.
    for name in ("notes.txt", "play song", "open chrome",
                 "(2+2) = 4"):
        assert name in out["answer"], out["answer"]
