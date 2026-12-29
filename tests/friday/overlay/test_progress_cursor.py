"""Progress contract, cursor controller, privacy, concurrency."""
import json
import random
import threading

import pytest

from friday.overlay import (
    OverlaySettings, ProgressTracker, VirtualCursor)
from friday.overlay.geometry import Monitor, Rect, TargetGeometry
from friday.overlay.privacy import (
    command_label, safe_goal, safe_text, step_label)

MON = [Monitor(Rect(0, 0, 1920, 1080), primary=True)]


# ------------------------------------------------------------------ contract


def test_no_fake_percent_without_plan():
    tracker = ProgressTracker()
    tid = tracker.create_task("think about it")
    tracker.task_started(tid)
    task = tracker.get(tid)
    assert task["fraction"] is None
    assert task["steps_total"] is None
    tracker.note(tid, "still working")
    assert tracker.get(tid)["fraction"] is None


def test_fraction_counts_verified_steps_only():
    tracker = ProgressTracker()
    tid = tracker.create_task("three steps")
    tracker.plan_ready(tid, [{"action": "click", "target": "A"},
                             {"action": "click", "target": "B"},
                             {"action": "click", "target": "C"}])
    assert tracker.get(tid)["fraction"] == 0.0
    tracker.step_started(tid, 0, action="click", target="A")
    assert tracker.get(tid)["fraction"] == 0.0  # started != done
    tracker.step_done(tid, 0, evidence="seen")
    assert tracker.get(tid)["fraction"] == 0.3333
    tracker.step_started(tid, 1, action="click", target="B")
    tracker.step_failed(tid, 1, evidence="nope")
    assert tracker.get(tid)["fraction"] == 0.3333
    task = tracker.get(tid)
    assert task["current_step"]["label"] == "Clicking B"
    assert task["next_step"]["label"] == "Clicking C"
    assert [s["label"] for s in task["completed_steps"]] == [
        "Clicking A", "Clicking B"]


def test_terminal_states_sticky():
    tracker = ProgressTracker()
    tid = tracker.create_task("job")
    tracker.task_done(tid)
    tracker.task_error(tid, error="late error")
    tracker.note(tid, "late note", state="running")
    assert tracker.get(tid)["state"] == "done"


def test_all_states_reachable():
    tracker = ProgressTracker()
    seen = set()
    for state in ("waiting_approval", "blocked", "paused"):
        tid = tracker.create_task(state)
        tracker.task_started(tid)
        if state == "waiting_approval":
            tracker.waiting_approval(tid, detail="ask")
        elif state == "blocked":
            tracker.blocked(tid, detail="stuck")
        else:
            tracker.request_pause(tid)
            tracker.mark_paused(tid)
        seen.add(tracker.get(tid)["state"])
    assert seen == {"waiting_approval", "blocked", "paused"}
    tid = tracker.create_task("retry")
    tracker.plan_ready(tid, [{"action": "click", "target": "A"}])
    tracker.step_started(tid, 0, action="click", target="A")
    tracker.step_failed(tid, 0, evidence="x", will_retry=True)
    assert tracker.get(tid)["state"] == "retrying"
    tracker.step_failed(tid, 0, evidence="x", repairing=True)
    assert tracker.get(tid)["state"] == "repairing"
    tracker.step_verifying(tid, 0)
    assert tracker.get(tid)["state"] == "verifying"


def test_cancel_pause_resume_flags():
    tracker = ProgressTracker()
    tid = tracker.create_task("job")
    tracker.task_started(tid)
    assert tracker.request_pause(tid) is True
    assert tracker.control_flags(tid)["pause"] is True
    assert tracker.request_resume(tid) is True
    assert tracker.control_flags(tid)["pause"] is False
    assert tracker.request_cancel(tid) is True
    task = tracker.get(tid)
    assert task["state"] == "cancelling"
    assert task["can_cancel"] is False
    tracker.task_error(tid, error="cancelled", state="killed")
    assert tracker.request_cancel(tid) is False


def test_concurrent_tasks_queue_and_snapshot_cap():
    tracker = ProgressTracker()
    ids = [tracker.create_task(f"task {i}", lane="background")
           for i in range(20)]
    snap = tracker.snapshot()
    assert snap["active"] == 20 and snap["queued"] == 20
    positions = [t["queue_position"] for t in snap["tasks"]]
    assert positions == list(range(1, 21))
    for tid in ids:
        tracker.task_done(tid)
    snap = tracker.snapshot()
    assert snap["active"] == 0
    assert len(snap["tasks"]) == 8  # finished history capped


def test_concurrent_emitters_thread_safe():
    tracker = ProgressTracker()
    errors = []

    def worker(n):
        try:
            for i in range(100):
                tid = tracker.create_task(f"w{n}-{i}")
                tracker.task_started(tid)
                tracker.plan_ready(
                    tid, [{"action": "click", "target": "OK"}])
                tracker.step_started(tid, 0, action="click",
                                     target="OK")
                tracker.step_done(tid, 0, evidence="ok")
                tracker.task_done(tid)
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(n,))
               for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert errors == []
    batch = tracker.events_since(0, limit=10000)
    seqs = [e["seq"] for e in batch["events"]]
    assert seqs == list(range(seqs[0], seqs[0] + len(seqs)))
    assert batch["latest_seq"] == seqs[-1]
    assert len(seqs) > 0


def test_event_ring_gap_detection():
    tracker = ProgressTracker(max_events=100)
    for i in range(60):
        tid = tracker.create_task(f"t{i}")
        tracker.task_done(tid)
    batch = tracker.events_since(1)
    assert batch["gap"] is True
    assert batch["events"][0]["seq"] > 2
    assert tracker.events_since(batch["latest_seq"])["events"] == []
    assert tracker.events_since(batch["latest_seq"])["gap"] is False


def test_restart_restore_states():
    tracker = ProgressTracker()
    running = tracker.create_task("running job")
    tracker.task_started(running)
    queued = tracker.create_task("queued job")
    waiting = tracker.create_task("waiting job")
    tracker.waiting_approval(waiting, approval_id="a1")
    done = tracker.create_task("done job")
    tracker.task_done(done)
    restored = ProgressTracker()
    assert restored.restore_state(tracker.export_state()) == 4
    assert restored.get(running)["state"] == "interrupted"
    assert restored.get(queued)["state"] == "queued"
    assert restored.get(waiting)["state"] == "waiting_approval"
    assert restored.get(done)["state"] == "done"


def test_random_event_fuzz_invariants():
    rng = random.Random(20261220)
    tracker = ProgressTracker()
    ids = [tracker.create_task(f"fuzz {i}") for i in range(10)]
    for tid in ids:
        tracker.plan_ready(tid, [{"action": "click",
                                  "target": "OK"}] * 3)
    for _ in range(2000):
        tid = rng.choice(ids)
        op = rng.randrange(8)
        if op == 0:
            tracker.step_started(tid, rng.randrange(3),
                                 action="click", target="OK")
        elif op == 1:
            tracker.step_done(tid, rng.randrange(3), evidence="ok")
        elif op == 2:
            tracker.step_failed(tid, rng.randrange(3),
                                evidence="no",
                                will_retry=rng.random() < 0.5)
        elif op == 3:
            tracker.note(tid, "note")
        elif op == 4:
            tracker.request_pause(tid)
        elif op == 5:
            tracker.request_resume(tid)
        elif op == 6:
            tracker.blocked(tid, detail="blocked")
        else:
            tracker.cursor_intent(tid, {"visible": False,
                                        "reason": "test"})
        task = tracker.get(tid)
        if task["fraction"] is not None:
            assert 0.0 <= task["fraction"] <= 1.0
            # Real step fraction, capped below 1.0 until the
            # task itself is verified done (crazy71).
            expected = round(task["steps_done"] / 3, 4)
            if task["steps_done"] == 3 \
                    and task["state"] != "done":
                expected = 0.99
            assert task["fraction"] == expected
        assert task["steps_done"] in (0, 1, 2, 3)
        assert task["steps_total"] == 3
    seqs = [e["seq"] for e in
            tracker.events_since(0, limit=10000)["events"]]
    assert seqs == list(range(seqs[0], seqs[0] + len(seqs)))


def test_elapsed_uses_clock():
    now = [1000.0]
    tracker = ProgressTracker(clock=lambda: now[0])
    tid = tracker.create_task("timed")
    tracker.task_started(tid)
    now[0] += 65
    assert tracker.get(tid)["elapsed_s"] == 65
    tracker.task_done(tid)
    now[0] += 100
    assert tracker.get(tid)["elapsed_s"] == 65  # frozen at finish


# ------------------------------------------------------------------- privacy
@pytest.mark.parametrize("raw", [
    "password is hunter2secret",
    "otp: 482913",
    "api key = sk-1234567890abcdef",
    "mail me at shreesh.karande@example.com please",
    "call +91 98765 43210 now",
    "open https://example.com/reset?token=abcdef123456",
    "read C:\\Users\\Shreesh\\Documents\\private.txt",
    "token abcdef1234567890abcdef1234567890",
])
def test_safe_text_redacts(raw):
    out = safe_text(raw)
    for secret in ("hunter2secret", "482913", "sk-1234",
                   "shreesh.karande@example.com", "98765",
                   "abcdef123456", "private.txt"):
        assert secret not in out, (raw, out)


def test_step_labels_never_include_typed_text():
    assert step_label("type", "Password", typed_chars=12) == \
        "Typing in a password field"
    assert step_label("type", "Search mail", typed_chars=7) == \
        "Typing in Search mail (7 characters)"
    assert step_label("click", "Compose") == "Clicking Compose"
    assert step_label("open", "https://mail.google.com/inbox?x=1") \
        == "Opening mail.google.com"
    assert step_label("scroll", "down") == "Scrolling down"
    assert command_label(["git", "commit", "-m", "secret msg"]) == \
        "Running git"
    assert command_label([r"C:\tools\ffmpeg.exe", "-i", "x"]) == \
        "Running ffmpeg"
    assert safe_goal("password is hunter2secret") == \
        "[redacted secret-bearing task]"


def test_tracker_redacts_goals_and_evidence():
    tracker = ProgressTracker()
    tid = tracker.create_task("email a@b.example password is xyzsecret")
    tracker.plan_ready(tid, [{"action": "type", "target": "Password",
                              "typed_chars": 9}])
    tracker.step_done(tid, 0,
                      evidence="typed xyzsecret into a@b.example")
    blob = json.dumps(tracker.snapshot())
    assert "xyzsecret" not in blob
    assert "a@b.example" not in blob


# -------------------------------------------------------------------- cursor
def test_cursor_travels_and_settles():
    now = [0.0]
    cursor = VirtualCursor(monitors=MON, clock=lambda: now[0])
    intent = cursor.intent("t", "click", Rect(900, 500, 120, 40),
                           label="Clicking OK")
    assert intent.visible is True
    frame = cursor.tick(now=0.0)
    assert frame["visible"] is True and frame["phase"] == "moving"
    now[0] += 2.0
    frame = cursor.tick()
    assert frame["phase"] == "click"
    assert (frame["x"], frame["y"]) == (960, 520)
    assert frame["highlight"]["w"] == 120
    assert frame["label"] == "Clicking OK"


def test_cursor_idle_hides_and_costs_nothing():
    now = [0.0]
    cursor = VirtualCursor(OverlaySettings(idle_hide_s=1.0),
                           monitors=MON, clock=lambda: now[0])
    assert cursor.active is False
    assert cursor.tick()["visible"] is False
    cursor.intent("t", "hover", Rect(100, 100, 50, 30), label="Hi")
    now[0] += 0.5
    cursor.tick()
    now[0] += 2.0
    assert cursor.tick()["visible"] is False
    assert cursor.active is False


def test_cursor_toggle_off_and_no_target():
    cursor = VirtualCursor(OverlaySettings(enabled=False),
                           monitors=MON)
    intent = cursor.intent("t", "click", Rect(0, 0, 10, 10))
    assert intent.visible is False
    assert intent.reason == "cursor overlay is off"
    cursor.settings.enabled = True
    intent = cursor.intent("t", "click", None)
    assert intent.visible is False
    assert intent.reason == (
        "no visible target for this step; progress only")
    assert cursor.tick()["visible"] is False


def test_cursor_reduced_motion_and_labels_off():
    cursor = VirtualCursor(
        OverlaySettings(reduced_motion=True, show_labels=False,
                        show_trail=False, show_highlight=False),
        monitors=MON)
    cursor.intent("t", "click", Rect(500, 400, 100, 40),
                  label="Clicking OK")
    frame = cursor.tick()
    assert (frame["x"], frame["y"]) == (550, 420)
    assert frame["label"] == "" and frame["trail"] == []
    assert frame["highlight"] is None
    assert cursor.arrival_wait_ms() == 60.0


def test_cursor_geometry_refusals_recorded():
    cursor = VirtualCursor(monitors=MON)
    # Fixed wall clock: age is exactly 90s however loaded
    # the suite is (a wall-clock taken_at flaked past the
    # asserted window under load).
    stale = TargetGeometry(space="uia_screen",
                           bounds=Rect(10, 10, 50, 20),
                           taken_at=1000.0)
    intent = cursor.intent_for_geometry(
        "t", "click", stale, action="click", target="OK",
        now_wall=1090.0)
    assert intent.visible is False
    assert intent.reason.startswith("observation is 9")
    assert intent.reason.endswith(
        "s old; re-observe before pointing")
    age = float(intent.reason.split()[2].rstrip("s"))
    assert 89.0 < age < 92.0
    intent = cursor.intent_for_geometry(
        "t", "click", None, action="click", target="OK")
    assert intent.visible is False
    assert intent.reason == (
        "no visible target for this step; progress only")
    fresh = TargetGeometry(space="uia_screen",
                           bounds=Rect(100, 100, 80, 30))
    intent = cursor.intent_for_geometry(
        "t", "type", fresh, action="type", target="Password")
    assert intent.visible is True
    assert intent.label == "Typing in a password field"


def test_cursor_first_appearance_near_target():
    cursor = VirtualCursor(monitors=MON)
    cursor.intent("t", "hover", Rect(1500, 800, 100, 40))
    frame = cursor.tick(now=cursor._started_at)
    assert (frame["x"], frame["y"]) == (1370.0, 700.0)


def test_settings_round_trip_and_clamps():
    settings = OverlaySettings.from_dict(
        {"enabled": False, "fps": 9999, "idle_hide_s": -5,
         "bogus": 1})
    assert settings.enabled is False
    assert settings.fps == 120
    assert settings.idle_hide_s == 0.5
    assert OverlaySettings.from_dict(settings.to_dict()) == settings



def test_glide_progress_is_eased_like_position():
    # Holdout (tests6): glide progress was linear t while the
    # position followed minimum-jerk, so trail/opacity shaping
    # disagreed with where the cursor actually was.
    from friday.overlay.animation import glide_path, minimum_jerk
    frames = glide_path((0, 0), (100, 0))
    assert [f.progress for f in frames] == [
        minimum_jerk(i / (len(frames) - 1))
        for i in range(len(frames))]
    assert frames[-1].x == 100.0 and frames[-1].progress == 1.0
