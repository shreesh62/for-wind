"""Excessive scenarios: timing, resize/minimise mid-task, theft
checks, frame budget, soak, panel queue."""
import statistics
import time

from friday.human import HumanOperator, RoutineStep, RoutineStore
from friday.overlay import (
    OverlaySettings, ProgressTracker, VirtualCursor)
from friday.overlay.geometry import Monitor, Rect
from friday.overlay.render import draw_commands
from friday.profile import Profile, ProfileGate
from tests.friday.overlay.test_operator_integration import (
    DOM_GEO, STEPS, Site, make_op)

MON = [Monitor(Rect(0, 0, 1920, 1080), primary=True)]


def test_cursor_arrives_before_click_lands(tmp_path):
    """Order proof: the operator waits for cursor travel, then the
    surface click happens.  Recorded via the injected sleeper."""
    events = []
    tracker = ProgressTracker()
    cursor = VirtualCursor(
        OverlaySettings(max_arrival_wait_ms=650), monitors=MON)
    site = Site()
    profile = Profile(user_name="T", autonomy_preset="limitless")

    def sleeper(seconds):
        events.append(("sleep", round(seconds, 3)))

    op = HumanOperator(site, ProfileGate(profile),
                       routines=RoutineStore(tmp_path),
                       pace_seconds=0, sleeper=sleeper,
                       progress=tracker, cursor=cursor)
    orig_click = site.click

    def click(element):
        events.append(("click", element.label))
        orig_click(element)

    site.click = click
    result = op.run("mail", "email", list(STEPS), lane="background",
                    preapproved=True)  # Send click: exact approval
    assert result.ok is True
    click_at = next(i for i, e in enumerate(events)
                    if e == ("click", "Compose"))
    waits_before = [e for e in events[:click_at]
                    if e[0] == "sleep" and e[1] > 0.05]
    assert waits_before, events  # cursor travelled first
    sleeps = [e[1] for e in events if e[0] == "sleep"]
    assert sleeps and max(sleeps) <= 0.65


def test_fast_routine_arrival_cap(tmp_path):
    tracker = ProgressTracker()
    cursor = VirtualCursor(monitors=MON)
    op = make_op(Site(), tracker, cursor, tmp_path)
    assert op.run("mail", "email", list(STEPS[:3])).ok
    # Second run replays the learned routine: fast cursor.
    cursor2 = VirtualCursor(monitors=MON)
    op.cursor = cursor2
    op.surface = Site()
    op.progress = ProgressTracker()
    assert op.run("mail", "email", None).ok
    assert cursor2.arrival_wait_ms() <= 240


def test_resize_and_minimise_mid_task_refuse_pointing(tmp_path):
    class Resizing(Site):
        def observe(self):
            obs = super().observe()
            if self.url == "mail/compose":
                # Window minimised between steps.
                object.__setattr__(
                    obs, "geometry",
                    dict(DOM_GEO, window_minimized=True,
                         page_visible=False))
            return obs

    tracker, cursor = ProgressTracker(), VirtualCursor(monitors=MON)
    op = make_op(Resizing(), tracker, cursor, tmp_path)
    result = op.run("mail", "email", list(STEPS), lane="background",
                    preapproved=True)  # Send click: exact approval
    assert result.ok  # action unaffected
    intents = [e["data"] for e in tracker.events_since(0)["events"]
               if e["kind"] == "cursor_intent"]
    compose = [i for i in intents if i["label"] == "Clicking Compose"]
    send = [i for i in intents if i["label"] == "Clicking Send"]
    assert compose and compose[0]["visible"]
    assert send and not send[0]["visible"]


def test_background_never_touches_real_cursor_or_focus():
    """Source audit: overlay code contains no real-cursor/focus
    calls; background delivery is virtual-only by construction."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[3]
    for path in (root / "friday" / "overlay").glob("*.py"):
        text = path.read_text(encoding="utf-8")
        for forbidden in ("SetCursorPos(", "SetForegroundWindow(",
                          "SetFocus(", "mouse_event(",
                          "SendInput("):
            assert forbidden not in text, (path, forbidden)


def test_frame_budget_and_idle_cost():
    cursor = VirtualCursor(monitors=MON)
    cursor.intent("t", "click", Rect(900, 500, 120, 40),
                  label="Clicking OK")
    times = []
    for _ in range(240):
        t0 = time.perf_counter()
        frame = cursor.tick()
        draw_commands(frame, bounds=Rect(0, 0, 1920, 1080))
        times.append((time.perf_counter() - t0) * 1000)
    median = statistics.median(times)
    p95 = sorted(times)[int(len(times) * 0.95)]
    assert median < 2.0, median          # 60fps budget is 16.7ms
    assert p95 < 8.0, p95
    cursor.hide()
    t0 = time.perf_counter()
    for _ in range(20000):
        assert cursor.tick()["visible"] is False
    assert (time.perf_counter() - t0) < 0.5


def test_soak_bounded_memory_and_seq():
    tracker = ProgressTracker()
    for i in range(3000):
        tid = tracker.create_task(f"soak {i}", lane="background")
        tracker.task_started(tid)
        tracker.plan_ready(tid, [{"action": "click",
                                  "target": "OK"}])
        tracker.step_done(tid, 0, evidence="ok")
        tracker.task_done(tid)
    assert len(tracker._events) <= 2000
    assert len(tracker._tasks) <= 31
    snap = tracker.snapshot()
    assert snap["active"] == 0 and len(snap["tasks"]) <= 8


def test_many_concurrent_lanes_snapshot_order():
    tracker = ProgressTracker()
    lanes = ["foreground", "background", "scheduled", "terminal",
             "signin", "messaging", "files", "system"]
    for lane in lanes:
        tid = tracker.create_task(f"{lane} job", lane=lane)
        tracker.task_started(tid)
    snap = tracker.snapshot()
    assert snap["active"] == len(lanes)
    assert [t["lane"] for t in snap["tasks"]] == lanes
    assert snap["orb_state"] == "acting"


def test_blocked_needs_choice(tmp_path):
    class Ambiguous(Site):
        def observe(self):
            from friday.human.perception import Element, Observation
            els = (Element(ref="e1", role="button", name="Send",
                           bounds=(0, 0, 80, 30)),
                   Element(ref="e2", role="button", name="Send",
                           bounds=(100, 0, 80, 30)))
            return Observation("browser", "Mail",
                               "https://mail.example", els,
                               "Send Send", source="dom",
                               geometry=dict(DOM_GEO))

    tracker, cursor = ProgressTracker(), VirtualCursor(monitors=MON)
    op = make_op(Ambiguous(), tracker, cursor, tmp_path)
    result = op.run("send it", "email",
                    [RoutineStep("click", "Send")],
                    preapproved=True)  # ambiguity is under test
    assert not result.ok
    task = tracker.snapshot()["tasks"][0]
    assert task["state"] == "blocked"
