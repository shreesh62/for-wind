"""VM fix stream A regressions (smoke 20261221-055334).

T10 file exact/reopened but virtual_cursor_shown/label FAIL,
progress card stale 0/1, harness poll_count=1 with the operator
task still running at command_done, and cleanup "Pause any
music" dying on RuntimeError: asyncio.Lock bound to a different
event loop.  Holdouts use other files/apps/goals than T10 so the
fixes stay general.
"""
from __future__ import annotations

import asyncio
import importlib.util
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from friday.brain.agents import AgentRuntime
from friday.human.executor import HumanOperator
from friday.human.perception import Observation
from friday.human.routines import RoutineStep
from friday.human.surfaces import DesktopSurface
from friday.overlay.cursor import VirtualCursor
from friday.overlay.geometry import Monitor, Rect
from friday.overlay.progress import ProgressTracker
from friday.profile import Profile, ProfileGate
from friday.windows.app_launch import WindowInfoLite

ROOT = Path(__file__).resolve().parents[2]


# ------------------------------------------------- asyncio lock loops
def _runtime(tmp_path, executor):
    async def planner(goal):
        return {"goal": goal, "steps": [{"action": "open"}]}
    return AgentRuntime(tmp_path, planner=planner,
                        executor=executor)


def test_gui_lock_survives_fresh_event_loops_under_contention(
        tmp_path):
    """Each panel task runs asyncio.run() on its own thread.
    A contended shared asyncio.Lock bound to the first waiting
    loop and killed later goals; the GUI lock must serialise
    across loops instead."""
    entered = []
    release = threading.Event()

    async def executor(plan):
        entered.append(plan["goal"])
        if plan["goal"] == "first":
            # Hold the GUI while a second goal queues on it from
            # another loop (the contention that bound the lock).
            await asyncio.to_thread(release.wait, 5)
        return {"ok": True, "status": "done",
                "steps": [{"ok": True}]}

    runtime = _runtime(tmp_path, executor)
    results = {}

    def run(goal):
        results[goal] = asyncio.run(runtime.run_goal(goal))

    t1 = threading.Thread(target=run, args=("first",))
    t1.start()
    deadline = time.time() + 5
    while entered != ["first"] and time.time() < deadline:
        time.sleep(0.01)
    t2 = threading.Thread(target=run, args=("second",))
    t2.start()
    time.sleep(0.3)  # second goal is parked on the GUI lock
    assert entered == ["first"]  # serialised, not concurrent
    release.set()
    t1.join(10)
    t2.join(10)
    assert results["first"]["status"] == "done"
    assert results["second"]["status"] == "done"
    # A third goal on yet another fresh loop (the cleanup shape)
    # must not raise "bound to a different event loop".
    third = asyncio.run(runtime.run_goal("third"))
    assert third["status"] == "done"
    assert entered == ["first", "second", "third"]


def test_gui_lock_cancelled_waiter_does_not_leak(tmp_path):
    async def executor(plan):
        return {"ok": True, "status": "done",
                "steps": [{"ok": True}]}
    runtime = _runtime(tmp_path, executor)

    async def scenario():
        async with runtime._gui_lock:
            waiter = asyncio.ensure_future(
                runtime._gui_lock.__aenter__())
            await asyncio.sleep(0.1)
            waiter.cancel()
            try:
                await waiter
            except asyncio.CancelledError:
                pass
        # Lock is free again despite the cancelled waiter.
        async with runtime._gui_lock:
            assert runtime._gui_lock.locked
    asyncio.run(scenario())
    assert runtime._gui_lock.locked is False


# ------------------------------------------- cursor anchored to window
class _FileDesktop:
    """Deterministic file surface.  ``recorded`` controls whether
    it records last_target_rect; the editor window is always in
    the window list at a non-centre rect."""
    name = "desktop"
    EDITOR = (1400.0, 120.0, 460.0, 700.0)  # right side, not centre

    def __init__(self, recorded=True, editor_open=True):
        self.actions = []
        self.last_target_rect = self.EDITOR if recorded else None
        self.last_target_title = "shopping-list.txt - Notepad"
        self._editor_open = editor_open

    def observe(self):
        return Observation(surface="desktop", title="Desktop")

    def window_rect_for_title(self, fragment):
        if self._editor_open and fragment.lower() in \
                "shopping-list.txt - notepad":
            return self.EDITOR
        return None

    def foreground_window_rect(self):
        return self.EDITOR if self._editor_open else None

    def write_file(self, path, content):
        self.actions.append(("write_file", path))
        self._editor_open = True
        return ("evidence: wrote "
                + path.replace("\\", "/").rsplit("/", 1)[-1]
                + " exactly; Notepad window is open")

    def close_and_reopen_file(self, path):
        self.actions.append(("close_reopen_file", path))
        name = path.replace("\\", "/").rsplit("/", 1)[-1]
        return (f"evidence: closed tab and reopened {name}; "
                "exact tab selected, editor content exact "
                "against disk, no blocking dialog")


def _operator(surface, tracker, cursor):
    profile = Profile(user_name="Test",
                      autonomy_preset="limitless")
    return HumanOperator(
        surface, ProfileGate(profile), pace_seconds=0,
        sleeper=lambda s: None, progress=tracker, cursor=cursor)


def _intents(tracker):
    return [e["data"] for e in tracker.events_since(0)["events"]
            if e["kind"] == "cursor_intent"]


def _monitors():
    return [Monitor(Rect(0, 0, 1920, 1080),
                    work_rect=Rect(0, 0, 1920, 1040), primary=True)]


def test_write_file_cursor_anchored_to_editor_not_screen_centre():
    tracker = ProgressTracker()
    cursor = VirtualCursor(monitors=_monitors())
    surface = _FileDesktop(recorded=False, editor_open=False)
    result = _operator(surface, tracker, cursor).run(
        "write my shopping list", "files",
        [RoutineStep("write_file", r"D:\lists\shopping-list.txt",
                     text="milk\neggs", expect="shopping-list.txt")])
    assert result.ok is True
    assert result.detail == ""
    visible = [i for i in _intents(tracker) if i["visible"]]
    # Docked status first, then editor centre (1630, 470),
    # never the fake 960,540 centre.
    assert [(i["phase"], i["label"], i["target"], i["delivery"])
            for i in visible] == [
        ("type", "Writing shopping-list.txt",
         {"x": 1872.0, "y": 992.0}, "none"),
        ("type", "Writing shopping-list.txt",
         {"x": 1630.0, "y": 470.0}, "foreground"),
        ("success", "Done", {"x": 1630.0, "y": 470.0},
         "foreground")]
    assert visible[0]["reason"] == (
        "editor window not visible yet; status docked on "
        "progress card, not pointing at a document")
    task = tracker.get(result.task_id)
    assert task["state"] == "done"
    assert task["steps_done"] == task["steps_total"] == 1


def test_close_reopen_cursor_phases_observable():
    tracker = ProgressTracker()
    cursor = VirtualCursor(monitors=_monitors())
    surface = _FileDesktop(recorded=False, editor_open=True)
    result = _operator(surface, tracker, cursor).run(
        "close and reopen my list", "files",
        [RoutineStep("close_reopen_file",
                     r"D:\lists\shopping-list.txt",
                     expect="shopping-list.txt")])
    assert result.ok is True
    assert result.detail == ""
    visible = [i for i in _intents(tracker) if i["visible"]]
    assert [(i["phase"], i["label"], i["target"])
            for i in visible] == [
        ("click", "Reopening shopping-list.txt",
         {"x": 1630.0, "y": 470.0}),
        ("success", "Done", {"x": 1630.0, "y": 470.0})]
    task = tracker.get(result.task_id)
    assert task["state"] == "done"
    assert task["steps_done"] == task["steps_total"] == 1


def test_file_step_without_any_window_is_honest_not_fake():
    tracker = ProgressTracker()
    cursor = VirtualCursor(monitors=_monitors())
    surface = _FileDesktop(recorded=False, editor_open=False)
    surface.write_file = lambda path, content: (
        "evidence: wrote "
        + path.replace("\\", "/").rsplit("/", 1)[-1]
        + " exactly; Notepad window is open")
    result = _operator(surface, tracker, cursor).run(
        "write note", "files",
        [RoutineStep("write_file", r"D:\lists\shopping-list.txt",
                     text="milk", expect="shopping-list.txt")])
    assert result.ok is True
    intents = _intents(tracker)
    # No fabricated centre journey; docked status + an invisible
    # type phase with the honest reason, exact sequence.
    assert [(i["visible"], i["phase"], i["target"], i["reason"])
            for i in intents] == [
        (True, "type", {"x": 1872.0, "y": 992.0},
         "editor window not visible yet; status docked on "
         "progress card, not pointing at a document"),
        (False, "type", None,
         "resulting window rect unknown; progress only"),
        (True, "success", {"x": 1872.0, "y": 992.0},
         "editor window not visible; status docked on progress "
         "card, not pointing at a document")]


def test_desktop_surface_window_rect_lookups():
    windows = [
        WindowInfoLite(title="budget.xlsx - Excel", pid=1,
                       hwnd=11, foreground=False,
                       rect=(0, 0, 900, 700)),
        WindowInfoLite(title="shopping-list.txt - Notepad", pid=2,
                       hwnd=12, foreground=True,
                       rect=(1400, 120, 460, 700)),
        WindowInfoLite(title="minimised.txt - Notepad", pid=3,
                       hwnd=13, foreground=False,
                       rect=(-32000, -32000, 160, 28)),
    ]
    surface = DesktopSurface(window_lister=lambda: windows)
    assert surface.window_rect_for_title(
        "shopping-list.txt") == (1400.0, 120.0, 460.0, 700.0)
    assert surface.window_rect_for_title("minimised.txt") is None
    assert surface.window_rect_for_title("absent.txt") is None
    assert surface.foreground_window_rect() == (
        1400.0, 120.0, 460.0, 700.0)


# ------------------------------------------------ terminal lifecycle
def test_operator_card_terminal_on_failure_and_kill():
    # Surface failure: card ends error with final counts, never
    # stuck running.
    tracker = ProgressTracker()
    cursor = VirtualCursor(monitors=_monitors())
    surface = _FileDesktop()

    def boom(path, content):
        exc = RuntimeError("editor vanished")
        exc.retryable = False
        raise exc
    surface.write_file = boom
    result = _operator(surface, tracker, cursor).run(
        "write note", "files",
        [RoutineStep("write_file", r"D:\x\note.txt", text="hi",
                     expect="note.txt")])
    assert result.ok is False
    card = tracker.get(result.task_id)
    assert card["state"] == "error"
    assert card["steps_done"] == 0
    assert card["steps_total"] == 1
    assert card["finished_at"] is not None
    # Kill switch tripped before the step: card ends killed.
    from friday.human.executor import KillSwitch
    tracker2 = ProgressTracker()
    kill = KillSwitch()
    kill.trip()
    profile = Profile(user_name="Test",
                      autonomy_preset="limitless")
    operator = HumanOperator(
        _FileDesktop(), ProfileGate(profile), pace_seconds=0,
        sleeper=lambda s: None, progress=tracker2, cursor=cursor,
        kill=kill)
    result2 = operator.run(
        "write note", "files",
        [RoutineStep("write_file", r"D:\x\note.txt", text="hi")])
    assert tracker2.get(result2.task_id)["state"] == "killed"


def test_cancel_of_queued_or_waiting_task_is_terminal():
    for park in ("queued", "waiting_approval", "blocked"):
        tracker = ProgressTracker()
        tid = tracker.create_task("parked job")
        if park == "waiting_approval":
            tracker.waiting_approval(tid, detail="needs you")
        elif park == "blocked":
            tracker.blocked(tid, detail="which one?")
        assert tracker.request_cancel(tid) is True
        card = tracker.get(tid)
        assert card["state"] == "killed", park
        assert card["finished_at"] is not None
    # A running task still cancels cooperatively.
    tracker = ProgressTracker()
    tid = tracker.create_task("running job")
    tracker.task_started(tid)
    assert tracker.request_cancel(tid) is True
    assert tracker.get(tid)["state"] == "cancelling"


def test_terminal_card_counts_final_after_fast_routine():
    tracker = ProgressTracker()
    cursor = VirtualCursor(monitors=_monitors())
    result = _operator(_FileDesktop(), tracker, cursor).run(
        "write then reopen", "files",
        [RoutineStep("write_file", r"D:\lists\shopping-list.txt",
                     text="milk", expect="shopping-list.txt"),
         RoutineStep("close_reopen_file",
                     r"D:\lists\shopping-list.txt",
                     expect="shopping-list.txt")])
    assert result.ok is True
    card = tracker.get(result.task_id)
    assert card["state"] == "done"
    assert card["steps_done"] == card["steps_total"] == 2
    assert card["fraction"] == 1.0
    assert card["current_step"] is None


# ------------------------------------------------------ harness polling
def _load_harness():
    spec = importlib.util.spec_from_file_location(
        "pc_text20_tasks_stream_a", ROOT / "pc_text20_tasks.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["pc_text20_tasks_stream_a"] = module
    spec.loader.exec_module(module)
    return module


def test_harness_polls_until_operator_task_terminal():
    """POST returns instantly with a progress_id while the task
    runs in the background: submit must keep polling (not break
    after one poll) until the task is terminal, observing the
    cursor on the way."""
    h = _load_harness()
    h.POLL_S = 0.01
    h.windows = lambda cache=None: []
    h.endpoint_volume = lambda: None
    h.real_cursor_pos = lambda: None
    polls = {"n": 0}

    class Panel:
        def command(self, text, timeout=0):
            return 200, {"path": "operator", "status": "running",
                         "progress_id": "task-42"}

        def request(self, path, method="GET", payload=None,
                    timeout=30):
            if path == "/api/panel/progress":
                polls["n"] += 1
                state = "running" if polls["n"] < 6 else "done"
                return 200, {"tasks": [{
                    "id": "task-42", "goal": "write note",
                    "state": state, "steps_done": 0 if
                    state == "running" else 1,
                    "steps_total": 1,
                    "current_step": {"label": "Writing note.txt"}
                    if state == "running" else None,
                    "steps": [{"label": "Writing note.txt"}]}]}
            if path == "/api/panel/progress/task-42":
                state = "running" if polls["n"] < 6 else "done"
                return 200, {"task": {"id": "task-42",
                                      "state": state,
                                      "steps_done": 1 if
                                      state == "done" else 0,
                                      "steps_total": 1}}
            if path == "/api/panel/overlay":
                return 200, {
                    "cursor": {"visible": True, "phase": "type",
                               "label": "Writing note.txt",
                               "position": [1630, 470]},
                    "service": {"running": True,
                                "frames_rendered": 100 + polls["n"]}}
            if path.startswith("/api/panel/voice"):
                return 200, {"running": False}
            return 200, {}

    harness = h.Harness.__new__(h.Harness)
    harness.panel = Panel()
    harness.args = SimpleNamespace(timeout_scale=1.0)
    harness._lock = threading.Lock()
    harness._exe_cache = {}
    import tempfile
    harness.out = Path(tempfile.mkdtemp())
    harness.events_path = harness.out / "events.jsonl"
    harness.shots = harness.out
    harness.shots_taken = []
    harness.orig_volume = None
    harness.shot = lambda name: None
    res = harness.submit("T99", "write note", timeout=30,
                         settle_s=0)
    assert res.poll_count == 5
    assert res.final_states == {"task-42": "done"}
    assert res.cursor_seen is True
    assert res.cursor_phases == ["type"]
    assert res.progress_ids == ["task-42"]


def test_harness_response_progress_ids_all_keys():
    h = _load_harness()
    ids = h.Harness.response_progress_ids
    assert ids({"progress_id": "a"}) == ["a"]
    assert ids({"task_id": "b"}) == ["b"]
    assert ids({"task": {"id": "c"}}) == ["c"]
    assert ids({"progress_id": "a", "task": {"id": "a"}}) == ["a"]
    assert ids({"answer": "hi"}) == []
    assert ids(None) == []
