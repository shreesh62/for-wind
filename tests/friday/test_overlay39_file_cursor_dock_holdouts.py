"""Overlay39 unseen holdouts: file-step cursor honesty.

A write/close-reopen step points at the real editor window
showing that file; before/without such a window it docks as
labelled status on JARVIS's own progress card (work-area
corner, delivery none, reason recorded) instead of inventing
a journey to the screen centre.  Holdouts use other files,
editor rects and monitor layouts than the original regressions.
"""
from __future__ import annotations

import pytest

from friday.human.executor import HumanOperator
from friday.human.perception import Observation
from friday.human.routines import RoutineStep
from friday.overlay.cursor import VirtualCursor
from friday.overlay.geometry import Monitor, Rect
from friday.overlay.progress import ProgressTracker
from friday.profile import Profile, ProfileGate


class _Desktop:
    name = "desktop"

    def __init__(self, editor_rect=None, appears=False,
                 fail=False):
        self.editor_rect = editor_rect
        self.appears = appears
        self.fail = fail
        self.last_target_rect = None
        self.last_target_title = ""
        self._open = editor_rect is not None and not appears

    def observe(self):
        return Observation(surface="desktop", title="Desktop")

    def window_rect_for_title(self, fragment):
        return self.editor_rect if self._open else None

    def foreground_window_rect(self):
        return self.editor_rect if self._open else None

    def write_file(self, path, content):
        if self.fail:
            exc = RuntimeError("editor never appeared")
            exc.retryable = False
            raise exc
        if self.appears:
            self._open = True
        return "evidence: wrote exactly"

    def close_and_reopen_file(self, path):
        if self.appears:
            self._open = True
        name = str(path).replace("\\", "/").rsplit("/", 1)[-1]
        return (f"evidence: closed tab and reopened {name}; "
                "exact tab selected, editor content exact "
                "against disk, no blocking dialog")


def _run(surface, monitors, step, lane="foreground"):
    tracker = ProgressTracker()
    cursor = VirtualCursor(monitors=monitors)
    operator = HumanOperator(
        surface, ProfileGate(Profile(
            user_name="Test", autonomy_preset="limitless")),
        pace_seconds=0, sleeper=lambda s: None,
        progress=tracker, cursor=cursor)
    result = operator.run("file job", "files", [step], lane=lane)
    intents = [e["data"] for e in tracker.events_since(0)["events"]
               if e["kind"] == "cursor_intent"]
    return result, intents


def _centre(monitor):
    rect = monitor.work_rect or monitor.rect
    return {"x": rect.center[0], "y": rect.center[1]}


@pytest.mark.parametrize("monitors", [
    # Offset primary beside a secondary on the left.
    [Monitor(Rect(-1600, 0, 1600, 900), primary=False),
     Monitor(Rect(0, 0, 2560, 1440),
             work_rect=Rect(0, 0, 2560, 1400), primary=True)],
    # Portrait primary.
    [Monitor(Rect(300, -200, 1080, 1920),
             work_rect=Rect(300, -200, 1080, 1880), primary=True)],
    # Small work area: dock must stay inside and off-centre.
    [Monitor(Rect(100, 50, 320, 240),
             work_rect=Rect(100, 50, 320, 200), primary=True)],
])
def test_no_window_docks_on_card_never_centre(monitors):
    primary = next(m for m in monitors if m.primary)
    work = primary.work_rect or primary.rect
    result, intents = _run(
        _Desktop(), monitors,
        RoutineStep("write_file", r"E:\notes\field-journal.md",
                    text="entry", expect="field-journal.md"))
    assert result.ok is True, result.detail
    visible = [i for i in intents if i["visible"]]
    assert len(visible) >= 2, intents
    assert all(i["target"] != _centre(primary) for i in visible)
    # Docked status is labelled as such, never a type claim.
    assert all(i["delivery"] == "none" and
               "progress card" in i["reason"] for i in visible)
    assert all(work.contains((i["target"]["x"], i["target"]["y"]))
               for i in visible)
    # The honest invisible type intent still lands.
    assert any(i["phase"] == "type" and not i["visible"] and
               i["reason"] for i in intents)
    assert visible[-1]["phase"] == "success"


def test_editor_appearing_moves_cursor_dock_to_editor():
    monitors = [Monitor(Rect(0, 0, 1920, 1200),
                        work_rect=Rect(0, 0, 1920, 1160),
                        primary=True)]
    editor = (80.0, 760.0, 720.0, 340.0)  # centre (440, 930)
    result, intents = _run(
        _Desktop(editor_rect=editor, appears=True), monitors,
        RoutineStep("write_file", "/home/u/trip-plan.txt",
                    text="legs", expect="trip-plan.txt"))
    assert result.ok is True, result.detail
    visible = [i for i in intents if i["visible"]]
    assert all(i["target"] != {"x": 960.0, "y": 580.0}
               for i in visible)
    # First the docked status, then the real editor anchor:
    # same phase/label at a new target is its own event.
    assert visible[0]["delivery"] == "none"
    assert any(i["phase"] == "type" and
               i["target"] == {"x": 440.0, "y": 930.0} and
               i["delivery"] == "foreground" for i in visible)
    assert visible[-1]["phase"] == "success"
    assert visible[-1]["target"] == {"x": 440.0, "y": 930.0}


def test_close_reopen_without_window_is_honest():
    monitors = [Monitor(Rect(0, 0, 1366, 768),
                        work_rect=Rect(0, 0, 1366, 728),
                        primary=True)]
    result, intents = _run(
        _Desktop(), monitors,
        RoutineStep("close_reopen_file", r"C:\docs\ledger.csv",
                    expect="ledger.csv"))
    assert result.ok is True, result.detail
    visible = [i for i in intents if i["visible"]]
    assert all(i["target"] != {"x": 683.0, "y": 364.0}
               for i in visible)
    assert all(i["delivery"] == "none" for i in visible)
    assert any(i["phase"] == "click" and not i["visible"] and
               i["reason"] for i in intents)


def test_failing_write_labels_dock_then_problem():
    monitors = [Monitor(Rect(0, 0, 1920, 1080),
                        work_rect=Rect(0, 0, 1920, 1040),
                        primary=True)]
    result, intents = _run(
        _Desktop(fail=True), monitors,
        RoutineStep("write_file", r"D:\x\morning-pages.txt",
                    text="hi", expect="morning-pages.txt"))
    assert result.ok is False
    visible = [i for i in intents if i["visible"]]
    assert [(i["phase"], i["label"], i["target"])
            for i in visible] == [
        ("type", "Writing morning-pages.txt",
         {"x": 1872.0, "y": 992.0}),
        ("error", "Problem: Writing morning-pages.txt",
         {"x": 1872.0, "y": 992.0})]
    assert visible[-1]["delivery"] == "none"


@pytest.mark.parametrize("monitors,lane", [
    ([Monitor(Rect(0, 0, 1920, 1080), primary=True)],
     "background"),
    ([], "foreground"),
])
def test_no_dock_without_foreground_monitor(monitors, lane):
    # Background work and unknown monitors never invent a
    # journey: progress-only intents with reasons.
    result, intents = _run(
        _Desktop(), monitors,
        RoutineStep("write_file", r"D:\x\quiet-note.txt",
                    text="hi", expect="quiet-note.txt"),
        lane=lane)
    # Exact per lane (an ok-or-refused disjunction let either
    # lane silently flip): background is refused outright,
    # foreground/no-monitor completes progress-only.
    if lane == "background":
        assert result.ok is False
        assert result.detail == (
            "background_unavailable: send_input is never "
            "background (SendInput/foreground input steals "
            "focus/cursor); queued for the announced "
            "foreground lane when free")
        assert [(i["phase"], i["visible"], i["reason"])
                for i in intents] == [
            ("error", False,
             "no visible target for this step; progress only")]
    else:
        assert result.ok is True, result.detail
        assert [(i["phase"], i["visible"], i["reason"])
                for i in intents] == [
            ("type", False,
             "no visible target for this step; progress only"),
            ("type", False,
             "resulting window rect unknown; progress only"),
            ("success", False,
             "no visible target for this step; progress only")]


def test_progress_dedupe_keeps_target_moves():
    tracker = ProgressTracker()
    tid = tracker.create_task("write note")
    tracker.task_started(tid)
    base = {"visible": True, "phase": "type",
            "label": "Writing note.txt", "reason": "docked",
            "delivery": "none",
            "target": {"x": 1800.0, "y": 900.0},
            "highlight": None}
    tracker.cursor_intent(tid, dict(base))
    tracker.cursor_intent(tid, dict(base))  # identical: deduped
    moved = dict(base, reason="", delivery="foreground",
                 target={"x": 440.0, "y": 930.0})
    tracker.cursor_intent(tid, moved)       # new target: kept
    events = [e for e in tracker.events_since(0)["events"]
              if e["kind"] == "cursor_intent"]
    assert len(events) == 2
    assert events[-1]["data"]["target"] == {
        "x": 440.0, "y": 930.0}
