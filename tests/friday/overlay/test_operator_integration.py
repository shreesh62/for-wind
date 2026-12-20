"""Real HumanOperator + adapters driving progress/cursor end to end."""
import json
import threading
import time

import pytest

from friday.human import HumanOperator, RoutineStep, RoutineStore
from friday.human.perception import Element, Observation
from friday.overlay import (
    OverlaySettings, ProgressTracker, VirtualCursor)
from friday.overlay.geometry import Monitor, Rect
from friday.overlay.wiring import (
    dm_dry_run_tracked, run_terminal_tracked, scheduler_job_tracked,
    signin_tracked, system_action_tracked)
from friday.profile import Profile, ProfileGate

DOM_GEO = {"viewport_css": [1280, 800], "device_pixel_ratio": 1.0,
           "scroll_css": [0, 0], "page_visible": True,
           "content_origin_screen": [0, 100],
           "window_rect_screen": [0, 0, 1280, 900]}


def el(ref, role, name, bounds=None):
    return Element(ref=ref, role=role, name=name, bounds=bounds)


class Site:
    name = "browser"

    def __init__(self, *, slow_s=0.0, geometry=None, fail_first=False):
        self.url = "about:blank"
        self.values = {}
        self.actions = []
        self.slow_s = slow_s
        self.geometry = DOM_GEO if geometry is None else geometry
        self.fail_first = fail_first
        self.pages = {
            "https://mail.example": ("Inbox", [
                el("e1", "button", "Compose", (40, 180, 140, 44)),
                el("e2", "textbox", "Search mail", (300, 60, 420, 40)),
            ], "Inbox Compose Search mail"),
            "mail/compose": ("New Message", [
                el("e1", "textbox", "Recipients", (300, 200, 500, 36)),
                el("e2", "button", "Send", (300, 420, 90, 38)),
            ], "New Message Recipients Send"),
            "mail/sent": ("Inbox", [
                el("e1", "button", "Compose", (40, 180, 140, 44)),
            ], "Inbox Message sent"),
        }

    def observe(self):
        title, elements, text = self.pages.get(
            self.url, ("Blank", [], ""))
        els = tuple(Element(e.ref, e.role, e.name, e.text,
                            self.values.get(e.name, e.value),
                            e.enabled, e.bounds, e.attrs)
                    for e in elements)
        if getattr(self, "scrolled", False):
            els = els + (el("e9", "link", "Older messages",
                            (40, 700, 200, 30)),)
            text += " Older messages"
        return Observation("browser", title, self.url, els,
                           text + " " + " ".join(
                               self.values.values()),
                           source="dom",
                           geometry=dict(self.geometry))

    def open(self, target):
        self.actions.append(("open", target))
        self.url = target

    def click(self, element):
        if self.slow_s:
            time.sleep(self.slow_s)
        self.actions.append(("click", element.label))
        if self.fail_first and element.label == "Compose":
            self.fail_first = False
            return
        if element.label == "Compose":
            self.url = "mail/compose"
        elif element.label == "Send":
            self.url = "mail/sent"

    def type_text(self, element, text):
        self.actions.append(("type", element.label, text))
        self.values[element.name] = text

    def press_key(self, key):
        self.actions.append(("key", key))

    def scroll(self, direction="down", amount=3):
        self.actions.append(("scroll", direction))
        self.scrolled = True

    def screenshot(self):
        return "shot"


def make_op(site, tracker, cursor, tmp_path, preset="limitless",
            pace=0.01):
    profile = Profile(user_name="T", autonomy_preset=preset)
    return HumanOperator(site, ProfileGate(profile),
                         routines=RoutineStore(tmp_path),
                         pace_seconds=pace, progress=tracker,
                         cursor=cursor)


STEPS = [RoutineStep("open", "https://mail.example", expect="Inbox"),
         RoutineStep("click", "Compose", expect="New Message"),
         RoutineStep("type", "Recipients", text="a@example.com"),
         RoutineStep("click", "Send", expect="Message sent")]


def test_operator_background_full_sequence(tmp_path):
    tracker = ProgressTracker()
    cursor = VirtualCursor(monitors=[
        Monitor(Rect(0, 0, 1920, 1080), primary=True)])
    site = Site()
    op = make_op(site, tracker, cursor, tmp_path)
    result = op.run("email team", "email", list(STEPS),
                    lane="background")
    assert result.ok, result.detail
    task = tracker.snapshot()["tasks"][0]
    assert task["state"] == "done" and task["fraction"] == 1.0
    assert [s["label"] for s in task["steps"]] == [
        "Opening mail.example", "Clicking Compose",
        "Typing in Recipients (13 characters)", "Clicking Send"]
    kinds = [e["kind"] for e in tracker.events_since(0)["events"]]
    for expected in ("task_queued", "task_started", "plan_ready",
                     "step_started", "cursor_intent",
                     "step_verifying", "step_done", "task_done"):
        assert expected in kinds, kinds
    intents = [e["data"] for e in tracker.events_since(0)["events"]
               if e["kind"] == "cursor_intent"]
    visible = [i for i in intents if i["visible"]]
    assert {i["phase"] for i in visible} >= {"click", "type"}
    assert all(i["delivery"] == "background" for i in visible)
    # Compose bounds (40,180,140,44) css + origin (0,100) = centre
    # (110, 302) physical.
    click = next(i for i in visible if i["label"]
                 == "Clicking Compose")
    assert click["target"] == {"x": 110.0, "y": 302.0}
    assert "a@example.com" not in json.dumps(tracker.snapshot())


def test_operator_foreground_delivery_labelled(tmp_path):
    tracker, cursor = ProgressTracker(), VirtualCursor(
        monitors=[Monitor(Rect(0, 0, 1920, 1080), primary=True)])
    op = make_op(Site(), tracker, cursor, tmp_path)
    result = op.run("email team", "email", list(STEPS),
                    lane="foreground")
    assert result.ok
    intents = [e["data"] for e in tracker.events_since(0)["events"]
               if e["kind"] == "cursor_intent" and e["data"]["visible"]]
    assert intents and all(i["delivery"] == "foreground"
                           for i in intents)


def test_hidden_tab_progress_only_action_still_works(tmp_path):
    geo = dict(DOM_GEO, page_visible=False)
    tracker, cursor = ProgressTracker(), VirtualCursor(
        monitors=[Monitor(Rect(0, 0, 1920, 1080), primary=True)])
    op = make_op(Site(geometry=geo), tracker, cursor, tmp_path)
    result = op.run("email team", "email", list(STEPS),
                    lane="background")
    assert result.ok  # UI honesty never blocks the action
    intents = [e["data"] for e in tracker.events_since(0)["events"]
               if e["kind"] == "cursor_intent"]
    assert intents and not any(i["visible"] for i in intents)
    assert any("background" in i["reason"] for i in intents)


def test_no_geometry_progress_only(tmp_path):
    tracker, cursor = ProgressTracker(), VirtualCursor()
    op = make_op(Site(geometry={}), tracker, cursor, tmp_path)
    result = op.run("email team", "email", list(STEPS))
    assert result.ok
    intents = [e["data"] for e in tracker.events_since(0)["events"]
               if e["kind"] == "cursor_intent"]
    assert not any(i["visible"] for i in intents)


def test_approval_and_denied_states(tmp_path):
    tracker, cursor = ProgressTracker(), VirtualCursor()
    op = make_op(Site(), tracker, cursor, tmp_path, preset="cautious")
    result = op.run("open mail", "email",
                    [RoutineStep("open", "https://mail.example")])
    assert result.status == "needs_approval"
    assert tracker.snapshot()["tasks"][0]["state"] == \
        "waiting_approval"
    assert tracker.snapshot()["orb_state"] == "waiting"


def test_unverified_click_error_state(tmp_path):
    tracker, cursor = ProgressTracker(), VirtualCursor()
    op = make_op(Site(fail_first=True), tracker, cursor, tmp_path)
    result = op.run("compose", "email", [
        RoutineStep("open", "https://mail.example", expect="Inbox"),
        RoutineStep("click", "Compose", expect="New Message")])
    assert not result.ok
    task = tracker.snapshot()["tasks"][0]
    assert task["state"] == "error"
    assert task["steps"][1]["status"] == "failed"


def test_retry_on_missing_element(tmp_path):
    class Flaky(Site):
        def __init__(self):
            super().__init__()
            self.observes = 0

        def observe(self):
            self.observes += 1
            obs = super().observe()
            if self.url == "https://mail.example" and \
                    self.observes <= 3:
                # Compose missing on first looks: lookup fails,
                # operator retries with fresh observation.
                els = tuple(e for e in obs.elements
                            if e.label != "Compose")
                return Observation(obs.surface, obs.title, obs.url,
                                   els, obs.text, source="dom",
                                   geometry=dict(DOM_GEO))
            return obs

    tracker, cursor = ProgressTracker(), VirtualCursor()
    op = make_op(Flaky(), tracker, cursor, tmp_path)
    result = op.run("compose", "email", [
        RoutineStep("open", "https://mail.example", expect="Inbox"),
        RoutineStep("click", "Compose", expect="New Message")])
    kinds = [e["kind"] for e in tracker.events_since(0)["events"]]
    assert "retry" in kinds or result.ok, kinds


def test_pause_resume_cancel_real_operator(tmp_path):
    tracker = ProgressTracker()
    cursor = VirtualCursor(OverlaySettings(max_arrival_wait_ms=0))
    site = Site(slow_s=0.15)
    op = make_op(site, tracker, cursor, tmp_path)
    holder = {}
    thread = threading.Thread(target=lambda: holder.update(
        result=op.run("slow", "email", list(STEPS))))
    thread.start()
    time.sleep(0.08)
    task_id = tracker.snapshot()["tasks"][0]["id"]
    tracker.request_pause(task_id)
    deadline = time.time() + 3
    while time.time() < deadline and \
            tracker.get(task_id)["state"] != "paused":
        time.sleep(0.02)
    assert tracker.get(task_id)["state"] == "paused"
    tracker.request_resume(task_id)
    thread.join(timeout=10)
    assert holder["result"].ok
    assert tracker.get(task_id)["state"] == "done"

    site2 = Site(slow_s=0.2)
    op2 = make_op(site2, tracker, cursor, tmp_path)
    holder2 = {}
    thread2 = threading.Thread(target=lambda: holder2.update(
        result=op2.run("cancel me", "email", list(STEPS))))
    thread2.start()
    time.sleep(0.08)
    active = [t for t in tracker.snapshot()["tasks"]
              if t["state"] not in ("done", "error")]
    tracker.request_cancel(active[0]["id"])
    thread2.join(timeout=10)
    assert holder2["result"].status == "killed"
    assert ("click", "Send") not in site2.actions


def test_kill_switch_progress(tmp_path):
    tracker, cursor = ProgressTracker(), VirtualCursor()
    op = make_op(Site(), tracker, cursor, tmp_path)
    op.kill.trip()
    result = op.run("mail", "email", list(STEPS))
    assert result.status == "killed"


def test_scroll_and_wait_and_key_intents(tmp_path):
    tracker, cursor = ProgressTracker(), VirtualCursor(
        monitors=[Monitor(Rect(0, 0, 1920, 1080), primary=True)])
    op = make_op(Site(), tracker, cursor, tmp_path)
    result = op.run("browse", "browser", [
        RoutineStep("open", "https://mail.example", expect="Inbox"),
        RoutineStep("scroll", "down"),
        RoutineStep("wait"),
        RoutineStep("read"),
    ])
    assert result.ok, result.detail
    intents = [e["data"] for e in tracker.events_since(0)["events"]
               if e["kind"] == "cursor_intent"]
    phases = {i["phase"] for i in intents}
    assert "scroll" in phases


def test_concurrent_operator_and_terminal(tmp_path):
    tracker = ProgressTracker()
    cursor = VirtualCursor(OverlaySettings(max_arrival_wait_ms=0),
                           monitors=[Monitor(
                               Rect(0, 0, 1920, 1080), primary=True)])
    op = make_op(Site(slow_s=0.1), tracker, cursor, tmp_path)
    holder = {}
    thread = threading.Thread(target=lambda: holder.update(
        result=op.run("mail", "email", list(STEPS),
                      lane="background")))
    thread.start()

    class Runner:
        def run(self, argv, approved=False, timeout_s=None):
            time.sleep(0.05)

            class R:
                ok = True
                detail = ""
                classification = None
            return R()

    run_terminal_tracked(tracker, cursor, Runner(),
                         ["python", "-m", "pytest", "-q"])
    thread.join(timeout=10)
    assert holder["result"].ok
    snap = tracker.snapshot()
    kinds = {t["kind"] for t in snap["tasks"]}
    assert {"operator", "terminal"} <= kinds
    assert all(t["state"] == "done" for t in snap["tasks"])


# ------------------------------------------------------------------ adapters
def test_terminal_adapter_states():
    tracker, cursor = ProgressTracker(), VirtualCursor()

    class FailRunner:
        def run(self, argv, approved=False, timeout_s=None):
            class R:
                ok = False
                detail = "exit 2"
                classification = None
            return R()

    run_terminal_tracked(tracker, cursor, FailRunner(),
                         ["make", "test"])
    task = tracker.snapshot()["tasks"][0]
    assert task["state"] == "error" and task["goal"] == "Running make"
    assert task["cursor"]["visible"] is False


def test_scheduler_and_signin_and_system_adapters():
    tracker, cursor = ProgressTracker(), VirtualCursor()

    class Job:
        goal = "briefing"
    scheduler_job_tracked(tracker, cursor, Job(),
                          lambda job: {"status": "done",
                                       "detail": "ready"})

    class Result:
        status = "already_signed_in"
        detail = ""
    signin_tracked(tracker, cursor, "gmail", lambda: Result())
    system_action_tracked(tracker, cursor, "Open Downloads folder",
                          lambda: True, kind="files", lane="files")
    snap = tracker.snapshot()
    assert {t["kind"] for t in snap["tasks"]} == {
        "scheduler", "signin", "files"}
    assert all(t["state"] == "done" for t in snap["tasks"])


def test_dm_dry_run_adapter():
    tracker, cursor = ProgressTracker(), VirtualCursor()

    class Plan:
        recipient = "jasleen"
        app = "instagram"
        steps = [RoutineStep("click", "jasleen"),
                 RoutineStep("type", "Message", text="hello there"),
                 RoutineStep("click", "Send")]
    out = dm_dry_run_tracked(tracker, cursor, Plan())
    assert out["sent"] is False and out["steps"] == 3
    blob = json.dumps(tracker.snapshot())
    assert "hello there" not in blob
    assert "jasleen" in blob  # identity preview is the point
    task = tracker.snapshot()["tasks"][0]
    assert task["state"] == "done"
    assert "nothing sent" in task["detail"]
