"""Route planner: latency choice, fallback, background cursor,
human/computer mode switching mid-task."""
from friday.human.route_planner import (
    RouteCandidate, RouteLatencyLearner, RoutePlanner,
    terminal_allowed,
)
from friday.memory_brain import MemoryBrain


def test_machine_task_fastest_computer_route_wins():
    planner = RoutePlanner()
    plan = planner.plan("set volume to 40", task_class="machine",
                        app="windows")
    assert plan.mode == "computer"
    assert plan.chosen in ("windows_api", "shortcut")
    assert plan.estimates_ms["gui_clicks"] > \
        plan.estimates_ms[plan.chosen]
    assert "faster computer route wins" in plan.reason


def test_service_task_stays_human_gui_direct_inside():
    planner = RoutePlanner()
    plan = planner.plan("send mail in Gmail", task_class="service",
                        app="gmail")
    assert plan.chosen in ("dom_cdp", "shortcut")  # direct, no clicks
    assert plan.fallbacks[-1] == "gui_clicks"
    assert "terminal" not in plan.estimates_ms
    assert "human GUI" in plan.reason
    for reason in ("captcha", "two_factor", "payment", "uac"):
        plan2 = planner.plan("checkout", task_class="service",
                             human_reason=reason)
        assert plan2.chosen == "human_lane" and plan2.mode == "human"


def test_learned_latency_changes_choice_and_persists(tmp_path):
    brain = MemoryBrain(tmp_path)
    learner = RouteLatencyLearner(brain=brain)
    planner = RoutePlanner(learner=learner)
    for _ in range(6):
        learner.record("windows", "windows_api", 4000, True)
        learner.record("windows", "shortcut", 90, True)
    plan = planner.plan("snap window", task_class="machine",
                        app="windows")
    assert plan.chosen == "shortcut"
    items = brain.recall("route latency shortcut windows")["items"]
    assert items and items[0]["tier"] == "procedural"


def test_fallback_when_fast_route_fails_verification():
    planner = RoutePlanner()
    calls = []

    def runner(route):
        calls.append(route)
        if route == "windows_api":
            return {"verified": False, "evidence": "value unchanged",
                    "elapsed_ms": 50}
        return {"verified": True, "evidence": "read-back matches",
                "elapsed_ms": 120}

    out = planner.execute("change setting", task_class="machine",
                          app="windows", runner=runner)
    assert out["status"] == "done"
    assert out["route"] != "windows_api"
    assert calls[0] == "windows_api" and len(calls) >= 2
    # Failure learned: windows_api verification rate dropped.
    assert planner.learner.verification_rate("windows",
                                             "windows_api") < 0.9


def test_background_routes_no_cursor_movement():
    planner = RoutePlanner()
    plan = planner.plan("open tab and scroll", task_class="service",
                        app="chrome", background=True)
    assert plan.chosen in ("dom_cdp",)
    assert "gui_clicks" not in plan.estimates_ms
    cursor = {"pos": (10, 10)}

    def runner(route):
        cursor["pos"] = (99, 99)  # misbehaving route moves cursor
        return {"verified": True, "evidence": "done", "elapsed_ms": 10}

    out = planner.execute(
        "background scroll", task_class="machine", app="chrome",
        background=True, runner=runner, cursor_before=(10, 10),
        cursor_after=lambda: cursor["pos"],
        candidates=[RouteCandidate("dom_cdp", "chrome")])
    assert out["status"] == "all_routes_failed"
    assert out["attempts"][0]["cursor_moved"] is True


def test_mode_switch_mid_task_to_human():
    planner = RoutePlanner()

    def runner(route):
        return {"verified": False, "evidence": "challenge shown",
                "human_reason": "captcha", "elapsed_ms": 200}

    out = planner.execute("login to site", task_class="service",
                          app="site", runner=runner)
    assert out["status"] == "human_lane"
    assert out["mode_switches"][0]["to"] == "human"
    assert out["mode_switches"][0]["reason"] == "captcha"


def test_terminal_allowlist():
    assert not terminal_allowed("Get-Process | Select-Object Name")["allowed"]  # chaining refused (QA)
    assert terminal_allowed("winget list")["allowed"]
    assert not terminal_allowed("Remove-Item C:\\important")["allowed"]
    assert not terminal_allowed("iex (DownloadString evil)")["allowed"]
    assert not terminal_allowed("some-random-tool --force")["allowed"]
    planner = RoutePlanner()
    plan = planner.plan(
        "query processes", task_class="machine", app="windows",
        candidates=[
            RouteCandidate("terminal", "windows",
                           detail="cmd:Remove-Item everything"),
            RouteCandidate("windows_api", "windows")])
    assert plan.chosen == "windows_api"
    assert "terminal" not in plan.estimates_ms


def test_all_routes_fail_never_pretends_done():
    planner = RoutePlanner()
    out = planner.execute(
        "impossible thing", task_class="machine", app="x",
        runner=lambda route: {"verified": False,
                              "evidence": "nope", "elapsed_ms": 10})
    assert out["status"] == "all_routes_failed"
    assert out["attempts"]
