"""fix88: calculator compound arithmetic, terminal python
write-file, reminder+remember, concurrent tasks, long-task
progress/pause/resume/cancel, recovery attribution.

Unseen variants throughout: different numbers, words, shells,
counts and phrasings than the PC run that exposed these.
"""
from __future__ import annotations

import threading
import time

import pytest

import pc_text20_tasks as harness
from friday.api.routes.panel import PanelState
from friday.brain.planner import GoalPlanner
from friday.conversation.parser import parse
from friday.human.arithmetic import verbal_arithmetic
from friday.human.desktop_routines import match_desktop_command
from friday.overlay.progress import ProgressTracker
from friday.profile import (CredentialBroker, InMemoryBackend,
                            Profile, ProfileStore)


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")


def make_panel(tmp_path):
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def plan(text):
    p = GoalPlanner().heuristic_plan(text)
    assert p is not None and p.steps, text
    return p


def steps_of(text):
    return [(s.action, s.target, s.text, s.expect)
            for s in plan(text).steps]


# ---------------------------------------------------------- calculator
@pytest.mark.parametrize("text,expected", [
    ("12.5 percent of 640 plus the square root of 81", "89"),
    ("Open Calculator and work out 30 percent of 250 "
     "minus the square root of 49", "68"),
    ("calculate 15 percent of 400 plus 7 squared", "109"),
    ("square root of 225 divided by 5 plus 2", "5"),
    ("twenty percent of three hundred", "60"),
    ("(8+4) times 3", "36"),
    ("18% of 50", "9"),
])
def test_verbal_arithmetic_unseen(text, expected):
    expr_text = text.split("work out ", 1)[-1] \
        .removeprefix("calculate ")
    converted = verbal_arithmetic(expr_text)
    assert converted is not None, text
    assert converted[1] == expected, converted


@pytest.mark.parametrize("text", [
    "percent of 80", "5 plus", "hello world",
    "square root of minus 4", "10 divided by 0 plus 1",
])
def test_verbal_arithmetic_refuses_nonsense(text):
    assert verbal_arithmetic(text) is None, text


def test_calculator_goal_plans_gui_with_expected_result():
    steps = steps_of(
        "Open Calculator and work out 12.5 percent of 640 "
        "plus the square root of 81")
    assert steps[0][0] == "open"
    assert any(a == "type" and "12.5/100" in t
               for a, _t, t, _e in steps)
    assert any(a == "key" and tgt == "enter" and exp == "89"
               for a, tgt, _t, exp in steps)
    # Desktop matcher agrees (panel direct path).
    desktop = match_desktop_command(
        "Open Calculator and work out 12.5 percent of 640 "
        "plus the square root of 81")
    assert desktop is not None
    assert any(s.action == "key" and s.expect == "89"
               for s in desktop.steps)


# ------------------------------------------------------------ terminal
def test_terminal_python_write_file_unseen():
    p = plan(
        "Open a terminal and run a Python command that writes "
        "the words mango42 and the number 777 into the file "
        "C:\\Users\\test\\Documents\\out-mango42.txt")
    assert p.toggle == "coding"
    typed = [s.text for s in p.steps if s.action == "type"]
    assert len(typed) == 2
    assert "write_text" in typed[0]
    assert "mango42 777" in typed[0]
    assert "read_text" in typed[1]
    assert any(s.action == "key" and s.expect == "mango42 777"
               for s in p.steps)


def test_terminal_cmd_quoting_and_quoted_content():
    p = plan(
        "Open command prompt and run a python command that "
        "writes \"hello there\" into the file "
        "C:\\Users\\test\\notes.txt")
    typed = [s.text for s in p.steps if s.action == "type"]
    assert typed and typed[0].startswith('python -c "')
    assert "hello there" in typed[0]


def test_terminal_prose_shell_not_assembled():
    # Arbitrary dictated shell from prose is not planned.
    p = GoalPlanner().heuristic_plan(
        "Open a terminal and delete everything in my folder")
    assert p is None or not any(
        "del" in (s.text or "") for s in p.steps)


# ------------------------------------------------- reminder + remember
@pytest.mark.parametrize("text", [
    "Remind me in 45 seconds to stretch, and remember that "
    "my locker code is plum99",
    "Remember that my locker code is plum99 and remind me "
    "in 45 seconds to stretch",
    "Remind me in 2 minutes to call home, and remember that "
    "my dog is called Biscuit",
])
def test_remind_and_remember_both_happen(tmp_path, text):
    # Suite24 fix B semantics: a locker code is a secret
    # (deep-gaps2 C code family), so the remember part is
    # refused and never stored/repeated, but the benign
    # reminder part still happens and the aggregate status
    # is honest partial, not full done. The benign dog fact
    # still does both and reports done.
    panel = make_panel(tmp_path)
    out = panel.conversation.handle(text, session="chat")
    jobs = panel.scheduler.list()
    assert jobs, out
    assert any("stretch" in j.goal or "call home" in j.goal
               for j in jobs), [j.goal for j in jobs]
    if "locker code" in text:
        assert out["status"] == "partial", out
        assert out.get("secret_refused") is True, out
        assert "plum99" not in out["answer"], out
        assert panel.memory.search("plum99") == []
    else:
        assert out["status"] == "done", out
        facts = panel.memory.search("Biscuit")
        assert any(f["kind"] == "fact" for f in facts), facts


def test_relative_seconds_reminder_alone(tmp_path):
    panel = make_panel(tmp_path)
    out = panel.conversation.handle(
        "Remind me in 30 seconds to drink water",
        session="chat")
    assert out["status"] == "done", out
    jobs = panel.scheduler.list()
    assert len(jobs) == 1
    assert "drink water" in jobs[0].goal
    assert jobs[0].next_run is not None
    assert 0 < jobs[0].next_run - time.time() <= 31


def test_memory_recall_after_remember(tmp_path):
    panel = make_panel(tmp_path)
    panel.conversation.handle(
        "Remind me in 60 seconds to stretch, and remember "
        "that my test code word is plum99", session="chat")
    out = panel.conversation.handle(
        "What is my test code word?", session="chat")
    assert "plum99" in out["answer"], out


def test_memory_fact_delta_ignores_command_events():
    token = "text20-deadbeef"
    before = {"results": [
        {"kind": "event", "id": 1,
         "text": f"Command: write {token} in notepad"}]}
    after = {"results": [
        {"kind": "event", "id": 1,
         "text": f"Command: write {token} in notepad"},
        {"kind": "fact", "id": 7,
         "text": f"my test code word is {token}"}]}
    check = harness.memory_fact_delta_check(
        "memory", before, after, token)
    assert check.ok is True, check
    stale = harness.memory_fact_delta_check(
        "memory", after, after, token)
    assert stale.ok is None, stale


# --------------------------------------------------------- concurrency
def test_brave_new_tab_opens_browser_first():
    steps = steps_of(
        "In Brave, open a new tab and search for "
        "Raspberry Pi Pico pinout")
    actions = [(a, t) for a, t, _x, _e in steps]
    open_at = next(i for i, (a, t) in enumerate(actions)
                   if a == "open" and t == "brave")
    tab_at = next(i for i, (a, t) in enumerate(actions)
                  if a == "key" and t == "ctrl+t")
    assert open_at < tab_at, steps


def test_notepad_write_in_it_exact_content():
    p = plan(
        "Open Notepad, write plum99 in it and save it as "
        "C:\\Users\\test\\concurrent-plum99.txt")
    assert any(s.action == "write_file" and s.text == "plum99"
               for s in p.steps), p.steps


def test_progress_note_queued_is_visible():
    tracker = ProgressTracker()
    tid = tracker.create_task("long browser task")
    tracker.note(tid, "Working on it", state="planning")
    tracker.note(tid, "Queued behind another task",
                 state="queued")
    card = tracker.get(tid)
    assert card["state"] == "queued", card
    assert card["queue_position"] == 1


def test_two_tasks_visible_concurrently_and_both_run(tmp_path):
    """Two operator goals submitted at once: both progress
    cards exist while work runs, GUI serialises, both finish.
    A fake operator stands in for the desktop surface."""
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api

    panel = make_panel(tmp_path)
    started = threading.Event()
    release = threading.Event()

    class FakeResult:
        ok = True
        status = "done"
        detail = "done"
        task_id = ""
        steps = []

        def to_dict(self):
            return {"ok": True, "status": "done",
                    "detail": "done", "steps": []}

    class FakeOperator:
        def run(self, goal, toggle, steps, lane="foreground",
                task_id="", preapproved=False):
            started.set()
            release.wait(timeout=10)
            result = FakeResult()
            result.task_id = task_id
            panel.progress.task_done(
                task_id, detail="Done", verified=True)
            return result

    panel.operator = FakeOperator()
    app = create_jarvis_api(panel=panel)
    client = TestClient(app)
    results = {}

    def submit(key, text):
        # One TestClient serialises requests through a single
        # portal; real uvicorn serves them concurrently.
        results[key] = TestClient(app).post(
            "/api/panel/command", json={"text": text})

    threads = [
        threading.Thread(target=submit, args=(
            "a", "In Brave, open a new tab and search for "
                 "Raspberry Pi Pico pinout")),
        threading.Thread(target=submit, args=(
            "b", "Open Calculator and work out 10 percent "
                 "of 500 plus 5")),
    ]
    for t in threads:
        t.start()
    assert started.wait(timeout=10)
    # Both cards visible while the first holds the GUI.
    deadline = time.time() + 10
    max_active = 0
    while time.time() < deadline:
        snap = panel.progress.snapshot()
        active = [t for t in snap["tasks"]
                  if t["state"] not in (
                      "done", "error", "denied", "killed",
                      "unverified")]
        max_active = max(max_active, len(active))
        if max_active >= 2:
            break
        time.sleep(0.1)
    release.set()
    for t in threads:
        t.join(timeout=15)
    assert max_active >= 2, panel.progress.snapshot()
    deadline = time.time() + 10
    while time.time() < deadline:
        states = [t["state"] for t in
                  panel.progress.snapshot()["tasks"]]
        if states and all(st == "done" for st in states):
            break
        time.sleep(0.1)
    assert all(t["state"] == "done" for t in
               panel.progress.snapshot()["tasks"]), \
        panel.progress.snapshot()
    # Instant question answered while/after tasks run.
    out = client.post("/api/panel/command",
                      json={"text": "What is 2 plus 2?"})
    assert "4" in out.json().get("answer", ""), out.json()


# ---------------------------------------------- long task pause/resume
def test_first_n_results_long_plan_with_waits():
    steps = steps_of(
        "In Brave, search for ESP32 projects, then open the "
        "first three results in separate tabs one by one, "
        "waiting five seconds between each tab")
    clicks = [t for a, t, _x, _e in steps if a == "click"]
    assert clicks == ["first result", "second result",
                      "third result"], steps
    waits = [float(t) for a, t, _x, _e in steps
             if a == "wait" and float(t) >= 5]
    assert len(waits) == 2, steps


def test_first_four_links_variant():
    steps = steps_of(
        "In Chrome, search for monsoon treks, then open the "
        "first four links in separate tabs waiting ten "
        "seconds between each tab")
    clicks = [t for a, t, _x, _e in steps if a == "click"]
    assert clicks[-1] == "fourth link", steps


@pytest.mark.parametrize("text,intent", [
    ("Ruko, current task pause karo", "pause"),
    ("pause the running task", "pause"),
    ("Resume that task", "resume"),
    ("continue the paused task", "resume"),
    ("cancel the current task", "cancel"),
    ("task cancel karo", "cancel"),
])
def test_task_scoped_control_parses(text, intent):
    p = parse(text)
    assert p.intent == intent, (text, p.intent)
    assert p.slots.get("task_scope") is True, (text, p.slots)


@pytest.mark.parametrize("text,intent", [
    ("pause", "pause"), ("resume", "resume"),
    ("pause karo sab kaam", "pause"),
])
def test_global_control_unchanged(text, intent):
    p = parse(text)
    assert p.intent == intent
    assert not p.slots.get("task_scope")


def test_task_pause_resume_cancel_via_conversation(tmp_path):
    panel = make_panel(tmp_path)
    tid = panel.progress.create_task(
        "In Brave, search for ESP32 projects, then open the "
        "first three results in separate tabs")
    panel.progress.task_started(tid)
    out = panel.conversation.handle(
        "Ruko, current task pause karo", session="chat")
    assert out["status"] == "done", out
    assert panel.progress.get(tid)["pause_requested"] is True
    # Global pause was not tripped by a task-scoped pause.
    assert panel.paused is False
    out = panel.conversation.handle(
        "Resume that task", session="chat")
    assert out["status"] == "done", out
    assert panel.progress.get(tid)["pause_requested"] is False
    out = panel.conversation.handle(
        "cancel the current task", session="chat")
    assert out["status"] == "done", out
    card = panel.progress.get(tid)
    assert card["cancel_requested"] is True
    assert card["state"] in ("cancelling", "killed"), card


def test_task_control_with_no_task_is_honest(tmp_path):
    panel = make_panel(tmp_path)
    out = panel.conversation.handle(
        "pause the current task", session="chat")
    assert out["status"] == "idle", out
    assert "No running task" in out["answer"]


def test_executor_wait_honours_pause_and_cancel():
    """A long wait step pauses (card shows paused) and a
    cancel during the pause kills it: the long-task control
    path end to end at executor level."""
    from friday.human.executor import HumanOperator
    from friday.human.routines import RoutineStep
    from friday.profile.autonomy import ProfileGate

    tracker = ProgressTracker()
    tid = tracker.create_task("long wait task")

    class Surface:
        def observe(self):
            from friday.human.perception import Observation
            return Observation(surface="fake", title="Fake",
                               elements=[])

    profile = Profile(user_name="Test",
                      autonomy_preset="limitless")
    operator = HumanOperator(
        Surface(), ProfileGate(profile), progress=tracker,
        pace_seconds=0)
    box = {}

    def run():
        box["result"] = operator.run(
            "long wait task", "browser",
            [RoutineStep("wait", "30")], task_id=tid)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    time.sleep(0.5)
    assert tracker.request_pause(tid) is True
    deadline = time.time() + 5
    while time.time() < deadline:
        if tracker.get(tid)["state"] == "paused":
            break
        time.sleep(0.05)
    assert tracker.get(tid)["state"] == "paused"
    assert tracker.request_resume(tid) is True
    time.sleep(0.3)
    assert tracker.request_cancel(tid) is True
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert box["result"].status == "killed", box["result"]
