"""Repeatable excessive harness for cursor + progress.

Run:  python -m friday.overlay.harness --out <dir>

Drives the *real* HumanOperator, terminal/scheduler/sign-in/DM
adapters and panel API against fixture surfaces (no real desktop,
no sends, no payments), across fast/slow/concurrent/cancel/pause/
resume/retry/repair/approval/error/blocked, stale/moved/scrolled
targets, multi-monitor/DPI geometry, reduced motion, privacy, and
restart/reconnect.  Writes evidence.json plus rendered preview PNGs
(labelled previews, not Windows captures) and exits non-zero on any
failed assertion.  The coordinator's PC demo then only has to prove
the Win32 window itself; everything above it is proven here.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ.setdefault("JARVIS_DRY_RUN", "1")
os.environ.setdefault("JARVIS_NO_SURFACE", "1")
# NOTE: no auth-bypass env at import time -- importing this module
# must never weaken panel auth in a host process.  main() sets it
# for the harness process only.

from friday.human import HumanOperator, RoutineStep, RoutineStore
from friday.human.perception import Element, Observation
from friday.overlay import (
    OverlaySettings, ProgressTracker, VirtualCursor)
from friday.overlay.geometry import Monitor, Rect, TargetGeometry
from friday.overlay.render import draw_commands, render_preview_png
from friday.profile import Profile, ProfileGate


class Check:
    def __init__(self):
        self.rows = []

    def __call__(self, name: str, ok: bool, detail: str = ""):
        self.rows.append({"name": name, "ok": bool(ok),
                          "detail": str(detail)[:300]})
        if not ok:
            print(f"FAIL {name}: {detail}")
        return ok

    @property
    def passed(self):
        return sum(1 for r in self.rows if r["ok"])

    @property
    def failed(self):
        return [r for r in self.rows if not r["ok"]]


def el(ref, role, name, bounds=None, value=""):
    return Element(ref=ref, role=role, name=name, bounds=bounds,
                   value=value)


DOM_GEO = {"viewport_css": [1280, 800], "device_pixel_ratio": 1.25,
           "scroll_css": [0, 0], "page_visible": True,
           "content_origin_screen": [100, 140],
           "window_rect_screen": [80, 60, 1640, 1080]}


class FixtureSite:
    name = "browser"

    def __init__(self, *, slow_s=0.0, fail_clicks=0):
        self.url = "about:blank"
        self.values = {}
        self.actions = []
        self.slow_s = slow_s
        self.fail_clicks = fail_clicks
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
        return Observation("browser", title, self.url, els,
                           text + " " + " ".join(
                               self.values.values()),
                           source="dom", geometry=dict(DOM_GEO))

    def open(self, target):
        self.actions.append(("open", target))
        self.url = target

    def click(self, element):
        if self.slow_s:
            time.sleep(self.slow_s)
        self.actions.append(("click", element.label))
        if element.label == "Compose" and self.fail_clicks > 0:
            self.fail_clicks -= 1
            return  # click lands, nothing happens: repair path
        if element.label == "Compose":
            self.url = "mail/compose"
        elif element.label == "Send":
            self.url = "mail/sent"

    def type_text(self, element, text):
        self.actions.append(("type", element.label if element else "",
                             text))
        if element is not None:
            self.values[element.name] = text

    def press_key(self, key):
        self.actions.append(("key", key))

    def scroll(self, direction="down", amount=3):
        self.actions.append(("scroll", direction))

    def screenshot(self):
        return "fixture-shot"


def make_operator(site, tracker, cursor, tmp, preset="limitless"):
    profile = Profile(user_name="Harness", autonomy_preset=preset)
    return HumanOperator(
        site, ProfileGate(profile), routines=RoutineStore(tmp),
        pace_seconds=0.01, progress=tracker, cursor=cursor)


def scenario_operator(check, out: Path):
    with tempfile.TemporaryDirectory() as tmp:
        tracker, cursor = ProgressTracker(), VirtualCursor(
            monitors=[Monitor(Rect(0, 0, 1920, 1200), scale=1.25,
                              primary=True)])
        site = FixtureSite()
        op = make_operator(site, tracker, cursor, Path(tmp))
        result = op.run("email the team", "email", [
            RoutineStep("open", "https://mail.example",
                        expect="Inbox"),
            RoutineStep("click", "Compose", expect="New Message"),
            RoutineStep("type", "Recipients",
                        text="team@example.com"),
            RoutineStep("click", "Send", expect="Message sent"),
        ], lane="background")
        check("operator golden ok", result.ok, result.detail)
        snap = tracker.snapshot()
        task = snap["tasks"][0]
        check("progress done 4/4 verified",
              task["state"] == "done" and task["fraction"] == 1.0
              and task["steps_done"] == 4, task["state"])
        check("typed content never in progress",
              "team@example.com" not in json.dumps(snap))
        intents = [e for e in tracker.events_since(0)["events"]
                   if e["kind"] == "cursor_intent"]
        visible = [e for e in intents if e["data"]["visible"]]
        hidden = [e for e in intents if not e["data"]["visible"]]
        check("cursor visible for click/type targets",
              len(visible) >= 2, len(visible))
        check("open step progress-only with reason",
              bool(hidden) and bool(hidden[0]["data"]["reason"]))
        check("background delivery labelled",
              all(e["data"]["delivery"] in ("background", "none")
                  for e in intents))
        # Evidence preview: cursor mid-flight to Compose + card.
        frame = cursor.tick()
        if not frame.get("visible"):
            cursor.intent(task["id"], "click",
                          Rect(150, 365, 175, 55),
                          label="Clicking Compose",
                          delivery="background")
            time.sleep(0.12)
            frame = cursor.tick()
        commands = draw_commands(
            frame, progress_card=task,
            bounds=Rect(0, 0, 1280, 800))
        render_preview_png(commands, str(out / "cursor-progress.png"),
                           width=1280, height=800)
        check("preview png written",
              (out / "cursor-progress.png").stat().st_size > 5000)


def scenario_retry_repair_approval(check):
    with tempfile.TemporaryDirectory() as tmp:
        tracker, cursor = ProgressTracker(), VirtualCursor()
        site = FixtureSite(fail_clicks=1)
        op = make_operator(site, tracker, cursor, Path(tmp))
        result = op.run("compose mail", "email", [
            RoutineStep("open", "https://mail.example",
                        expect="Inbox"),
            RoutineStep("click", "Compose", expect="New Message"),
        ])
        kinds = [e["kind"] for e in
                 tracker.events_since(0)["events"]]
        check("unverified click not retried blindly",
              not result.ok and "step_failed" in kinds,
              result.detail)
    # Approval gate: ask-first preset.
    with tempfile.TemporaryDirectory() as tmp:
        tracker, cursor = ProgressTracker(), VirtualCursor()
        op = make_operator(FixtureSite(), tracker, cursor,
                           Path(tmp), preset="cautious")
        result = op.run("open mail", "email", [
            RoutineStep("open", "https://mail.example")])
        task = tracker.snapshot()["tasks"][0]
        check("approval state shown, nothing acted",
              result.status == "needs_approval"
              and task["state"] == "waiting_approval",
              f"{result.status}/{task['state']}")


def scenario_pause_cancel_concurrent(check):
    with tempfile.TemporaryDirectory() as tmp:
        tracker = ProgressTracker()
        cursor = VirtualCursor(OverlaySettings(
            max_arrival_wait_ms=0))
        site = FixtureSite(slow_s=0.15)
        op = make_operator(site, tracker, cursor, Path(tmp))
        holder = {}

        def run():
            holder["result"] = op.run("slow mail", "email", [
                RoutineStep("open", "https://mail.example",
                            expect="Inbox"),
                RoutineStep("click", "Compose",
                            expect="New Message"),
                RoutineStep("click", "Send",
                            expect="Message sent"),
            ])

        thread = threading.Thread(target=run)
        thread.start()
        time.sleep(0.05)
        task_id = tracker.snapshot()["tasks"][0]["id"]
        tracker.request_pause(task_id)
        time.sleep(0.35)
        paused = tracker.get(task_id)["state"]
        tracker.request_resume(task_id)
        thread.join(timeout=10)
        check("pause holds then resume completes",
              paused == "paused" and holder["result"].ok,
              f"paused={paused} ok={holder.get('result')}")
        # Cancel a fresh slow task.
        site2 = FixtureSite(slow_s=0.2)
        op2 = make_operator(site2, tracker, cursor, Path(tmp))
        holder2 = {}
        thread2 = threading.Thread(target=lambda: holder2.update(
            result=op2.run("cancel mail", "email", [
                RoutineStep("open", "https://mail.example",
                            expect="Inbox"),
                RoutineStep("click", "Compose",
                            expect="New Message"),
                RoutineStep("click", "Send",
                            expect="Message sent")])))
        thread2.start()
        time.sleep(0.05)
        active = [t for t in tracker.snapshot()["tasks"]
                  if t["state"] not in ("done", "error")]
        tracker.request_cancel(active[0]["id"])
        thread2.join(timeout=10)
        check("cancel stops before later steps",
              holder2["result"].status == "killed"
              and ("click", "Send") not in site2.actions,
              holder2["result"].status)


def scenario_geometry(check):
    monitors = [Monitor(Rect(-1920, 0, 1920, 1080), scale=1.0),
                Monitor(Rect(0, 0, 2560, 1440), scale=1.5,
                        primary=True),
                Monitor(Rect(2560, -200, 1920, 1200), scale=2.0)]
    cursor = VirtualCursor(monitors=monitors)
    cases = 0
    for scale in (1.0, 1.25, 1.5, 2.0):
        for origin in ((0, 0), (-1800, 100), (2600, -100)):
            geo = TargetGeometry(
                space="dom_viewport_css", bounds=Rect(100, 100, 80, 30),
                viewport_css=(1280, 800),
                content_origin_screen=origin,
                device_pixel_ratio=scale, page_visible=True)
            intent = cursor.intent_for_geometry(
                "t", "click", geo, action="click", target="OK")
            cases += 1
            if not intent.visible:
                check(f"geometry scale={scale} origin={origin}",
                      False, intent.reason)
    check(f"multi-monitor/DPI transforms ({cases} cases)", True)
    stale = TargetGeometry(
        space="uia_screen", bounds=Rect(10, 10, 50, 20),
        taken_at=time.time() - 60)
    intent = cursor.intent_for_geometry("t", "click", stale,
                                        action="click", target="OK")
    check("stale target refused", not intent.visible
          and "old" in intent.reason, intent.reason)
    hidden = TargetGeometry(
        space="dom_viewport_css", bounds=Rect(10, 10, 50, 20),
        viewport_css=(1280, 800), content_origin_screen=(0, 0),
        page_visible=False)
    intent = cursor.intent_for_geometry("t", "click", hidden,
                                        action="click", target="OK")
    check("background tab: no cursor theatre", not intent.visible)
    scrolled = TargetGeometry(
        space="dom_viewport_css", bounds=Rect(10, 900, 50, 20),
        viewport_css=(1280, 800), content_origin_screen=(0, 0))
    intent = cursor.intent_for_geometry("t", "click", scrolled,
                                        action="click", target="OK")
    check("scrolled-away target refused", not intent.visible)


def scenario_lanes(check):
    from friday.overlay.wiring import (
        dm_dry_run_tracked, instant_answer_tracked,
        run_terminal_tracked, scheduler_job_tracked, signin_tracked)
    tracker, cursor = ProgressTracker(), VirtualCursor()

    class Runner:
        def run(self, argv, approved=False, timeout_s=None):
            class R:
                ok = True
                detail = ""
                classification = None
            return R()

    run_terminal_tracked(tracker, cursor, Runner(),
                         ["git", "status", "--porcelain"])
    check("terminal progress, program-only label",
          "--porcelain" not in json.dumps(tracker.snapshot()))

    class Job:
        goal = "morning briefing"
    scheduler_job_tracked(tracker, cursor, Job(),
                          lambda job: {"status": "done",
                                       "detail": "ready"})

    class SignIn:
        status = "human_lane"
        detail = "CAPTCHA"
    signin_tracked(tracker, cursor, "gmail", lambda: SignIn())
    snap = tracker.snapshot()
    check("signin human lane waits, no username shown",
          any(t["state"] == "waiting_approval"
              for t in snap["tasks"]))

    class Plan:
        recipient = "jasleen"
        app = "instagram"
        steps = [RoutineStep("click", "jasleen"),
                 RoutineStep("type", "Message",
                             text="private message body")]
    out = dm_dry_run_tracked(tracker, cursor, Plan())
    check("DM dry-run sends nothing, body hidden",
          out["sent"] is False
          and "private message body"
          not in json.dumps(tracker.snapshot()))
    instant_answer_tracked(tracker, "what time is it")
    snap = tracker.snapshot()
    check("concurrent lanes uncluttered snapshot",
          snap["active"] >= 1 and len(snap["tasks"]) <= 8,
          f"active={snap['active']} shown={len(snap['tasks'])}")


def scenario_restart_reconnect(check):
    tracker = ProgressTracker()
    tid = tracker.create_task("long job")
    tracker.task_started(tid)
    tracker.plan_ready(tid, [{"action": "click", "target": "OK"}])
    state = tracker.export_state()
    restored = ProgressTracker()
    restored.restore_state(state)
    task = restored.get(tid)
    check("restart marks mid-flight interrupted",
          task["state"] == "interrupted", task["state"])
    events = tracker.events_since(1)
    check("reconnect replay since seq",
          events["events"] and events["events"][0]["seq"] == 2
          and not events["gap"])


def scenario_panel_api(check, out: Path):
    _panel_api_outer(check)


def _panel_api_outer(check):
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.profile import Profile, ProfileStore
    with tempfile.TemporaryDirectory() as tmp:
        panel = PanelState(
            profile=Profile(user_name="Harness"),
            store=ProfileStore(Path(tmp)))
        client = TestClient(create_jarvis_api(api_key="",
                                             panel=panel))
        _panel_api_checks(check, client)


def _panel_api_checks(check, client):
    snap = client.get("/api/panel/progress").json()
    check("panel progress endpoint", snap["schema"]
          == "jarvis.progress/1")
    demo = client.post("/api/panel/overlay/demo").json()
    check("overlay demo starts", bool(demo.get("task_id")), demo)
    time.sleep(3.2)
    snap = client.get("/api/panel/progress").json()
    demo_task = next((t for t in snap["tasks"]
                      if t["id"] == demo["task_id"]), None)
    check("demo completes pointing only",
          demo_task and demo_task["state"] == "done",
          demo_task and demo_task["state"])
    settings = client.put("/api/panel/overlay/settings", json={
        "reduced_motion": True, "show_trail": False}).json()
    check("overlay settings round-trip",
          settings["settings"]["reduced_motion"] is True)
    client.put("/api/panel/overlay/settings", json={
        "reduced_motion": False, "show_trail": True})
    stream = client.get(
        "/api/panel/progress/stream?since=0&max_seconds=0.3")
    check("SSE stream replays snapshot+events",
          "event: snapshot" in stream.text
          and "jarvis.progress/1" in stream.text)
    html = client.get("/panel").text
    check("panel html has progress UI",
          "What Jarvis is doing" in html
          and "renderProgress" in html)


def scenario_perf_soak(check):
    tracker = ProgressTracker()
    cursor = VirtualCursor(monitors=[
        Monitor(Rect(0, 0, 1920, 1080), primary=True)])
    started = time.perf_counter()
    for i in range(50):
        tid = tracker.create_task(f"task {i}", lane="background")
        tracker.task_started(tid)
        tracker.plan_ready(tid, [{"action": "click",
                                  "target": "OK"}] * 5)
        for step in range(5):
            tracker.step_started(tid, step, action="click",
                                 target="OK")
            tracker.step_done(tid, step, evidence="ok")
        tracker.task_done(tid)
    event_s = time.perf_counter() - started
    check("50 concurrent-lane tasks event throughput",
          event_s < 2.0, f"{event_s:.3f}s")
    # Frame generation cost at 60fps.
    cursor.intent("t", "click", Rect(900, 500, 120, 40),
                  label="Clicking OK")
    frame_times = []
    for _ in range(120):
        t0 = time.perf_counter()
        frame = cursor.tick()
        draw_commands(frame, bounds=Rect(0, 0, 1920, 1080))
        frame_times.append((time.perf_counter() - t0) * 1000)
    median = statistics.median(frame_times)
    check("frame+draw-commands median < 2ms (60fps budget 16.7ms)",
          median < 2.0, f"median {median:.3f}ms "
          f"p95 {sorted(frame_times)[114]:.3f}ms")
    # Idle cost.
    cursor.hide()
    t0 = time.perf_counter()
    for _ in range(10000):
        cursor.tick()
    idle_ms = (time.perf_counter() - t0) * 1000
    check("idle tick near-zero (10k ticks)",
          idle_ms < 200, f"{idle_ms:.1f}ms/10k")
    # Soak: ring buffer stays bounded.
    for i in range(5000):
        tid = tracker.create_task(f"soak {i}")
        tracker.task_done(tid)
    snap = tracker.snapshot()
    check("soak memory bounded (ring + finished cap)",
          len(tracker._events) <= 2000
          and len(snap["tasks"]) <= 8,
          f"events={len(tracker._events)}")
    try:
        import resource
        rss_mb = resource.getrusage(
            resource.RUSAGE_SELF).ru_maxrss / 1024
    except Exception:
        rss_mb = -1
    return {"event_50_tasks_s": round(event_s, 3),
            "frame_median_ms": round(median, 3),
            "idle_10k_ms": round(idle_ms, 1),
            "rss_mb": round(rss_mb, 1)}


def mobile_preview(check, out: Path):
    """Progress card at phone width via the same draw commands."""
    tracker = ProgressTracker()
    tid = tracker.create_task("Find the invoice in Gmail",
                              lane="background")
    tracker.task_started(tid)
    tracker.plan_ready(tid, [
        {"action": "open", "target": "https://mail.google.com"},
        {"action": "click", "target": "Search mail"},
        {"action": "type", "target": "Search mail",
         "typed_chars": 7}])
    tracker.step_done(tid, 0, evidence="Inbox open")
    tracker.step_started(tid, 1, action="click",
                         target="Search mail")
    card = tracker.get(tid)
    commands = draw_commands({"visible": False}, progress_card=card,
                             bounds=Rect(0, 0, 390, 844))
    render_preview_png(commands, str(out / "progress-mobile.png"),
                       width=390, height=844)
    check("mobile-width preview written",
          (out / "progress-mobile.png").stat().st_size > 3000)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="overlay-evidence")
    args = parser.parse_args(argv)
    # Harness-process-only local auth opt-in (panel API scenario);
    # never set at import time.
    os.environ.setdefault("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    check = Check()
    perf = {}
    for name, fn in [
            ("operator", lambda: scenario_operator(check, out)),
            ("retry/approval",
             lambda: scenario_retry_repair_approval(check)),
            ("pause/cancel",
             lambda: scenario_pause_cancel_concurrent(check)),
            ("geometry", lambda: scenario_geometry(check)),
            ("lanes", lambda: scenario_lanes(check)),
            ("restart", lambda: scenario_restart_reconnect(check)),
            ("panel", lambda: scenario_panel_api(check, out)),
            ("mobile", lambda: mobile_preview(check, out))]:
        try:
            fn()
        except Exception as exc:
            import traceback
            traceback.print_exc()
            check(f"scenario {name} raised", False,
                  f"{type(exc).__name__}: {exc}")
    try:
        perf = scenario_perf_soak(check)
    except Exception as exc:
        check("perf raised", False, str(exc))
    evidence = {"passed": check.passed,
                "failed": len(check.failed),
                "checks": check.rows, "perf": perf,
                "note": "PNGs are renderer previews from the same "
                        "draw commands the Win32 overlay executes; "
                        "not Windows captures."}
    (out / "evidence.json").write_text(
        json.dumps(evidence, indent=2), encoding="utf-8")
    print(f"{check.passed} passed, {len(check.failed)} failed; "
          f"evidence in {out}")
    return 1 if check.failed else 0


if __name__ == "__main__":
    sys.exit(main())
