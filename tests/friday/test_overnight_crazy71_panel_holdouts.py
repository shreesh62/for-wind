"""Overnight crazy71 holdouts: panel/orb state truth.

Unseen shapes probed at base d2513b4d: progress fraction hit
1.0 while running/unverified/error (100% before verified
done), skipped steps counted as "verified", the progress
snapshot hid its finished total so the panel cap note
understated it, a malformed progress/background snapshot
read as a confirmed idle orb, events_since(limit=0) invited
a cursor skip, a kill that tripped in memory but failed to
persist was reported as "did not trip / unknown", approval
cards hid the exact binding and expiry and swallowed
200-with-ok:false refusals, list cap notes used the returned
page length instead of the server totals (jobs/tasks/
notifications/memory), and api() turned a structured error
detail into "[object Object]". Fakes/TestClient/tmp only;
voice off, no sends.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[2]
HTML = (ROOT / "friday/ui/panel.html").read_text(encoding="utf-8")


def _tracker_with_all_steps_done():
    from friday.overlay.progress import ProgressTracker
    tracker = ProgressTracker(clock=lambda: 1000.0)
    tid = tracker.create_task("two step job")
    tracker.plan_ready(tid, [{"action": "click"},
                             {"action": "type"}])
    tracker.step_done(tid, 0)
    tracker.step_done(tid, 1)
    return tracker, tid


def test_fraction_never_100_before_verified_done():
    # All declared steps landed but the task itself is still
    # running/verifying: 100% would claim a finished task.
    tracker, tid = _tracker_with_all_steps_done()
    card = tracker.get(tid)
    assert card["state"] == "running"
    assert card["fraction"] is not None
    assert card["fraction"] < 1.0, card
    # Unverified completion is not verified done either.
    tracker.task_done(tid, verified=False)
    card = tracker.get(tid)
    assert card["state"] == "unverified"
    assert card["fraction"] < 1.0, card


def test_fraction_error_and_killed_not_100_done_is_100():
    tracker, tid = _tracker_with_all_steps_done()
    tracker.task_error(tid, error="boom")
    assert tracker.get(tid)["fraction"] < 1.0
    tracker, tid = _tracker_with_all_steps_done()
    tracker.task_done(tid, verified=True)
    card = tracker.get(tid)
    assert card["state"] == "done" and card["fraction"] == 1.0
    # Partial fractions stay the real step fraction.
    from friday.overlay.progress import ProgressTracker
    t2 = ProgressTracker(clock=lambda: 1000.0)
    tid2 = t2.create_task("half")
    t2.plan_ready(tid2, [{"action": "click"},
                         {"action": "type"}])
    t2.step_done(tid2, 0)
    assert t2.get(tid2)["fraction"] == 0.5


def test_steps_verified_excludes_skipped():
    from friday.overlay.progress import ProgressTracker
    tracker = ProgressTracker(clock=lambda: 1000.0)
    tid = tracker.create_task("skip one")
    tracker.plan_ready(tid, [{"action": "click"},
                             {"action": "type"}])
    tracker.step_skipped(tid, 0)
    tracker.step_done(tid, 1)
    card = tracker.get(tid)
    # Skipped is complete, not verified: the counts differ.
    assert card["steps_done"] == 2
    assert card["steps_verified"] == 1, card
    # Panel wording must not call skipped steps verified.
    assert "steps\n           verified" not in HTML
    assert "steps complete" in HTML


def test_snapshot_reports_exact_totals():
    from friday.overlay.progress import ProgressTracker
    tracker = ProgressTracker(clock=lambda: 1000.0)
    for i in range(25):
        tid = tracker.create_task(f"done {i}")
        tracker.task_done(tid)
    tracker.create_task("still queued")
    snap = tracker.snapshot()
    assert snap["active"] == 1
    assert snap["finished_total"] == 25, snap.keys()
    assert snap["total"] == 26
    assert snap["returned"] == len(snap["tasks"]) == 9
    assert snap["truncated"] is True
    # Panel cap note uses the server total, not the page size.
    assert "snap.total" in HTML


def test_events_since_zero_limit_is_a_gap_not_a_skip():
    from friday.overlay.progress import ProgressTracker
    tracker = ProgressTracker(clock=lambda: 1000.0)
    tid = tracker.create_task("job")
    tracker.task_started(tid)
    page = tracker.events_since(0, limit=0)
    # Nothing delivered but latest_seq advanced: a client
    # trusting gap=False could jump its cursor past events
    # it never saw. It must be told to resnapshot (or get
    # the events).
    assert page["events"] or page["gap"] is True, page
    # Neighbour: a normal page still delivers, no gap.
    page = tracker.events_since(0, limit=10)
    assert page["events"] and page["gap"] is False


def _orb_panel(snap, bg="absent", raw="idle"):
    from friday.api.routes.panel import _orb_aggregate
    panel = NS(
        kill=NS(tripped=False), paused=False,
        orb_state=NS(value=raw),
        progress=NS(snapshot=lambda: snap),
        background=None if bg == "absent"
        else NS(status=lambda: bg))
    return _orb_aggregate(panel)


def test_orb_malformed_snapshot_is_unknown_not_idle():
    # A snapshot that is not a dict / has no usable orb_state
    # is a failed read, exactly like a raising snapshot:
    # never a confirmed idle.
    for snap in ({"tasks": []}, [1, 2], "idle", None,
                 {"orb_state": "banana"},
                 {"orb_state": None}):
        assert _orb_panel(snap) == "unknown", snap
    # A real waiting foreground still outranks the failure.
    assert _orb_panel({"tasks": []}, raw="waiting") == "waiting"
    # Neighbour: a well-formed idle snapshot stays idle.
    assert _orb_panel({"orb_state": "idle"}) == "idle"
    assert _orb_panel({"orb_state": "acting"}) == "acting"


def test_orb_malformed_background_is_unknown_not_idle():
    for bg in ({"busy": "yes"}, {"busy": 1}, "busy", [True],
               {"state": "busy"}):
        assert _orb_panel({"orb_state": "idle"}, bg=bg) \
            == "unknown", bg
    # Neighbours: strict booleans keep their meaning.
    assert _orb_panel({"orb_state": "idle"},
                      bg={"busy": False}) == "idle"
    assert _orb_panel({"orb_state": "idle"},
                      bg={"busy": True}) == "background_busy"


def test_kill_tripped_but_not_durable_says_so(tmp_path,
                                              monkeypatch):
    # KillSwitch.trip() returns False when the durable marker
    # could not be written, but the in-memory trip stands.
    # The route must report killed-now/not-durable, not
    # "did not trip; state unknown" (the panel then showed
    # unknown and never set the killed orb).
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.profile import Profile, ProfileStore
    panel = PanelState(profile=Profile(user_name="T"),
                       store=ProfileStore(tmp_path))

    def trip_not_durable():
        panel.kill._event.set()
        panel.kill.last_persist_error = "OSError: disk full"
        return False
    monkeypatch.setattr(panel.kill, "trip", trip_not_durable)
    client = TestClient(
        create_jarvis_api(panel=panel, api_key="testkey123"),
        raise_server_exceptions=False)
    resp = client.post("/api/panel/kill",
                       headers={"X-API-Key": "testkey123"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["killed"] is True, body
    assert body["durable"] is False, body
    assert "disk full" in str(body), body
    # Panel renders the not-durable truth, orb still killed.
    assert "durable" in HTML and "restart" in HTML


def test_approval_card_shows_binding_amount_and_expiry():
    # The card is what the user approves: exact binding
    # (action+amount+target), amount and expiry must render,
    # not just action + detail-or-toggle.
    assert "a.binding" in HTML
    assert "a.expires_at" in HTML
    assert "a.amount" in HTML


def test_approval_decide_refusal_is_announced():
    # Decide can return 200 with ok:false + detail (left
    # pending, e.g. paused repair). Ignoring the body made
    # the click look like it worked and the card silently
    # reappeared after refresh.
    assert "ok === false" in HTML or "ok !== true" in HTML
    decide = HTML.split("/decide", 1)[1][:1200]
    assert "detail" in decide, decide


def test_list_cap_notes_use_server_totals():
    # Jobs/tasks/notifications endpoints return exact totals;
    # the cap note must use them, not the returned page
    # length (which understates a truncated history).
    assert "unread_total" in HTML
    jobs = HTML.split('api("/api/panel/jobs"', 1)[1][:1600]
    assert "total" in jobs, jobs
    tasks = HTML.split('api("/api/panel/tasks"', 1)[1][:1200]
    assert "total" in tasks, tasks


def test_memory_list_uses_server_totals():
    # Memory list/search are bounded server-side; announcing
    # the returned count as "N found" understates the store.
    mem = HTML.split('api("/api/panel/memory?q="', 1)[1][:2200]
    assert "total" in mem or "truncated" in mem, mem


def test_memory_search_reports_truncation(tmp_path):
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.profile import Profile, ProfileStore
    panel = PanelState(profile=Profile(user_name="T"),
                       store=ProfileStore(tmp_path))
    hits = [{"kind": "fact", "id": str(i), "text": f"hit {i}",
             "source": "user"} for i in range(30)]
    panel.memory = NS(
        search=lambda q, limit=20: hits[:limit],
        counts=lambda: {"fact": 30, "event": 0,
                        "preference": 0})
    client = TestClient(
        create_jarvis_api(panel=panel, api_key="testkey123"),
        raise_server_exceptions=False)
    resp = client.get("/api/panel/memory?q=hit",
                      headers={"X-API-Key": "testkey123"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["returned"] == len(body["results"]) == 20
    assert body["truncated"] is True, body.keys()


def test_api_error_detail_never_object_object():
    # Structured detail (validation list / typed dict) must
    # surface its real message, not "[object Object]".
    # Extract the whole shipped api() function, not a fixed
    # prefix: timeout/caller-signal handling legitimately sits
    # before error-detail handling, and a byte cap would test
    # comment length instead of behaviour.
    api_fn = HTML.split("async function api(", 1)[1].split(
        "\nlet profile", 1)[0]
    assert "Array.isArray(detail" in api_fn, api_fn
    assert "detail.message" in api_fn or \
        'detail["message"]' in api_fn, api_fn


def test_download_percent_head_is_rounded():
    # Head showed the raw float (99.123456%); aria was rounded.
    assert "${pct}%" not in HTML
    assert "Math.round(pct)" in HTML
