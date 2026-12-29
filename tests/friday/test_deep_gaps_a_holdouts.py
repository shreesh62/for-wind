"""Deep-gaps lane A holdouts: reproduced defects, general fixes.

Dry-run fakes only; voice off; no PC, no specific features.
"""
from __future__ import annotations

import json
import math
from types import SimpleNamespace as NS

import pytest


# ---------------------------------------------------------- 1/2 realtime
from friday.human.realtime import (  # noqa: E402
    GoalPolicy, Intent, RealtimeLoop, RealtimeResult,
    RecordingBackend)


def _loop(perceive, backend, goal="catch zorblax", **kw):
    kw.setdefault("clock", lambda: 0.0)
    kw.setdefault("sleep", lambda s: None)
    return RealtimeLoop(perceive=perceive, backend=backend,
                        policy=GoalPolicy(goal), **kw)


def test_release_errors_force_not_ok_in_detail_and_evidence():
    result = RealtimeResult(
        ok=True, detail="goal reached", frames=3,
        release_errors=("key left release failed: boom",))
    assert result.ok is False
    assert "release failed" in result.detail
    assert "not reached" in result.evidence()
    assert "goal reached frames" not in result.evidence()


def test_release_failure_after_win_voids_ok():
    class Backend(RecordingBackend):
        def key_up(self, key):
            raise RuntimeError("stuck")

    frames = iter([
        {"t": 1.0, "self": {"x": 0, "y": 95, "w": 10},
         "entities": [{"kind": "zorblax", "label": "zorblax",
                       "x": 90, "y": 90, "vx": 0, "vy": 10,
                       "w": 6, "h": 6}]},
        {"t": 2.0, "won": True, "entities": []},
    ])
    result = _loop(lambda: next(frames), Backend()).run()
    assert result.ok is False
    assert result.release_errors
    assert "release failed" in result.detail
    assert "not reached" in result.evidence()


def test_press_then_raise_still_releases_key_and_button():
    class Backend(RecordingBackend):
        def key_down(self, key):
            self.held_keys.add(key)  # pressed, then raises
            raise RuntimeError("press landed then failed")

        def button_down(self, button="left"):
            self.buttons_held.add(button)
            raise RuntimeError("press landed then failed")

    frame = {"t": 1.0, "self": {"x": 0, "y": 95, "w": 10},
             "entities": [{"kind": "zorblax", "label": "zorblax",
                           "x": 90, "y": 90, "vx": 0, "vy": 10,
                           "w": 6, "h": 6}]}
    backend = Backend()
    result = _loop(lambda: dict(frame), backend,
                   max_frames=5).run()
    assert not result.ok
    assert backend.held_keys == set()  # release was attempted

    click_frame = {"t": 1.0, "cursor": (50, 50),
                   "entities": [{"kind": "zorblax",
                                 "label": "zorblax", "x": 50,
                                 "y": 50, "vx": 0, "vy": 0,
                                 "w": 20, "h": 20}]}
    backend2 = Backend()
    result2 = _loop(lambda: dict(click_frame), backend2,
                    goal="click zorblax", max_frames=5).run()
    assert not result2.ok
    assert backend2.buttons_held == set()


@pytest.mark.parametrize("bad_t", [None, "now", float("nan"),
                                   float("inf"), True])
def test_missing_or_nonfinite_t_counts_stale(bad_t):
    frame = {"self": {"x": 50, "y": 95},
             "entities": [{"kind": "zorblax", "label": "zorblax",
                           "x": 90, "y": 90, "vy": 10}]}
    if bad_t is not None:
        frame["t"] = bad_t
    backend = RecordingBackend()
    result = _loop(lambda: dict(frame), backend,
                   stale_after=3, max_frames=50).run()
    assert not result.ok
    assert "stale" in result.detail
    assert result.frames <= 3


def test_non_advancing_t_counts_stale():
    frame = {"t": 1.0, "entities": []}
    result = _loop(lambda: dict(frame), RecordingBackend(),
                   stale_after=3, max_frames=50).run()
    assert "stale" in result.detail and result.frames <= 4


def test_click_cooldown_and_frame_change_no_spray():
    policy = GoalPolicy("click zorblax")
    frame = {"t": 1.0, "cursor": (50, 50),
             "entities": [{"kind": "zorblax", "label": "zorblax",
                           "x": 50, "y": 50, "vx": 0, "vy": 0,
                           "w": 20, "h": 20}]}
    assert policy.decide(frame).click is True
    # Same frame again: move only, never a second click.
    assert policy.decide(frame).click is False
    # Advancing frames inside the cooldown: still no spray.
    for i in range(2, 6):
        nxt = dict(frame, t=float(i) / 30)
        assert policy.decide(nxt).click is False
    # After cooldown on an advanced frame, clicking resumes.
    later = dict(frame, t=2.0)
    for _ in range(10):
        intent = policy.decide(later)
        later = dict(frame, t=later["t"] + 1 / 30)
        if intent.click:
            break
    assert intent.click is True


def test_empty_target_tokens_no_intent():
    frame = {"t": 1.0, "cursor": (0, 0),
             "entities": [{"kind": "thing", "label": "thing",
                           "x": 10, "y": 10, "w": 20, "h": 20}]}
    assert GoalPolicy("play").decide(frame) == Intent()
    assert GoalPolicy("catch the").decide(frame) == Intent()
    assert GoalPolicy("catch it", targets=["the"]).decide(
        frame) == Intent()


def test_velocity_and_size_bounded():
    policy = GoalPolicy("click zorblax")
    frame = {"t": 1.0, "cursor": (0, 0),
             "entities": [{"kind": "zorblax", "label": "zorblax",
                           "x": 100, "y": 100, "vx": 10 ** 12,
                           "vy": -10 ** 12, "w": 10 ** 12,
                           "h": 10 ** 12}]}
    intent = policy.decide(frame)
    assert intent.mouse is not None
    assert abs(intent.mouse[0]) < 100000
    assert abs(intent.mouse[1]) < 100000


@pytest.mark.parametrize("bad", ["30", None, float("nan"),
                                 float("inf"), True, 0, -5])
def test_fps_typed_refusal_not_crash(bad):
    with pytest.raises((TypeError, ValueError)):
        _loop(lambda: {}, RecordingBackend(), fps=bad)


@pytest.mark.parametrize("bad", ["x", None, float("nan"),
                                 float("inf"), True, 0, 2])
def test_frame_dt_typed_refusal_not_crash(bad):
    with pytest.raises((TypeError, ValueError)):
        GoalPolicy("catch zorblax", frame_dt=bad)


# ------------------------------------------------- 3 executor background
def _operator(site):
    from friday.human.executor import HumanOperator
    from friday.human.perception import Element, Observation
    from friday.profile import Profile, ProfileGate
    return HumanOperator(
        site, ProfileGate(Profile(
            user_name="T", autonomy_preset="limitless")),
        pace_seconds=0, sleeper=lambda s: None)


class _Site:
    name = "composite"

    def __init__(self, substrate="pywinauto"):
        from friday.human.perception import Element, Observation
        self._Element, self._Observation = Element, Observation
        self.actions = []
        self.desktop = NS(substrate=substrate)
        self.browser = object()
        self._active = self.browser  # stale: Chrome acted last
        self.text = "Home Compose"
        self.title = "Home"

    def observe(self):
        return self._Observation(
            "browser", self.title, "https://x.test",
            (self._Element("e1", "button", "Compose"),),
            self.text, source="dom")

    def click(self, element):
        self.actions.append(("click", element.label))
        self.text = "New Message"

    def open(self, target, argument=""):
        self.actions.append(("open", target))
        return "evidence: opened"

    def media_control(self, action, text=""):
        self.actions.append(("media", action))
        return "evidence: media paused"

    def volume_control(self, action, value=""):
        self.actions.append(("volume", action))
        return "evidence: volume 30%"

    def set_brightness(self, level):
        self.actions.append(("brightness", level))
        return "evidence: brightness 50%"

    def screenshot(self):
        return ""


@pytest.mark.parametrize("action,target", [
    ("media", "pause"), ("volume", "30"), ("brightness", "50")])
def test_media_volume_brightness_never_background(action, target):
    from friday.human.routines import RoutineStep
    site = _Site()
    result = _operator(site).run(
        "transport", "system_control",
        [RoutineStep(action, target)], lane="background")
    assert not result.ok
    assert "background_unavailable" in result.detail
    assert site.actions == []


@pytest.mark.parametrize("target", [
    "notepad", "file:///etc/passwd", "chrome://settings",
    "javascript:alert(1)", "ms-settings:display"])
def test_open_background_only_http(target):
    from friday.human.routines import RoutineStep
    site = _Site()
    result = _operator(site).run(
        "open it", "browser", [RoutineStep("open", target)],
        lane="background")
    assert not result.ok and site.actions == []


def test_open_background_https_allowed():
    from friday.human.routines import RoutineStep
    site = _Site()
    result = _operator(site).run(
        "open site", "browser",
        [RoutineStep("open", "https://example.com/",
                     expect="Compose")], lane="background")
    assert result.ok, result.detail
    assert site.actions == [("open", "https://example.com/")]


def test_stale_active_hand_does_not_classify_desktop_click():
    from friday.human.routines import RoutineStep
    site = _Site(substrate="pywinauto")  # _active is browser
    result = _operator(site).run(
        "compose", "browser",
        [RoutineStep("click", "Compose", expect="New Message")],
        lane="background")
    assert not result.ok
    assert site.actions == []


# ---------------------------------------------------- 4 agent-desktop
def _ad_surface(windows, snaps):
    from friday.human.agent_desktop import (
        AgentDesktopClient, AgentDesktopSurface, PINNED_VERSION)

    class Fallback:
        name = "desktop"

        def __init__(self):
            self.clicked = []

        def scroll(self, direction="down", amount=3):
            self.clicked.append(("scroll", direction))

        def observe(self):  # pragma: no cover
            raise AssertionError

    def snapshot(argv, _stdin):
        return snaps[argv[argv.index("--window-id") + 1]]

    calls = []

    def runner(argv, stdin_text=None):
        calls.append(argv)
        handlers = {"version": {"version": PINNED_VERSION},
                    "list-windows": windows,
                    "snapshot": snapshot, "scroll": {}}
        data = handlers[argv[1]]
        if callable(data):
            data = data(argv, stdin_text)
        return 0, json.dumps({"ok": True, "data": data}), ""

    client = AgentDesktopClient(binary="agent-desktop",
                                runner=runner)
    return AgentDesktopSurface(Fallback(), client=client,
                               env={}), calls


_AD_WINDOWS = [
    {"id": "w1", "title": "Other", "app_name": "other",
     "is_focused": False, "accessible": True},
    {"id": "w2", "title": "Focused", "app_name": "app",
     "is_focused": True, "accessible": True},
]
_AD_SNAPS = {
    "w1": {"window_id": "w1", "tree": {"children": [
        {"ref_id": "@s1:e1", "role": "textbox", "name": "Doc",
         "enabled": True}]}},
    "w2": {"window_id": "w2", "tree": {"children": [
        {"ref_id": "@s2:e1", "role": "textbox", "name": "Main",
         "enabled": True}]}},
}


def test_scroll_uses_focused_window_ref_only():
    surf, calls = _ad_surface(_AD_WINDOWS, _AD_SNAPS)
    surf.observe()
    surf.scroll("down", 3)
    scrolls = [a for a in calls if a[1] == "scroll"]
    assert scrolls and scrolls[0][2] == "@s2:e1"
    assert surf._fallback.clicked == []


def test_scroll_refuses_no_focused_window():
    from friday.human.agent_desktop import AgentDesktopError
    windows = [dict(w, is_focused=False) for w in _AD_WINDOWS]
    surf, calls = _ad_surface(windows, _AD_SNAPS)
    surf.observe()
    with pytest.raises(AgentDesktopError):
        surf.scroll("down", 3)
    assert [a for a in calls if a[1] == "scroll"] == []
    assert surf._fallback.clicked == []  # no wheel fallback


def test_scroll_refuses_ambiguous_focus():
    from friday.human.agent_desktop import AgentDesktopError
    windows = [dict(w, is_focused=True) for w in _AD_WINDOWS]
    surf, _calls = _ad_surface(windows, _AD_SNAPS)
    surf.observe()
    with pytest.raises(AgentDesktopError):
        surf.scroll("down", 3)


# ------------------------------------------------------- 5 web_agent
class _Browser:
    available = True

    def __init__(self, elements):
        self._elements = elements
        self.actions = []
        self._url = "https://site.test/"

    def observe_interactive(self, limit=60):
        return {"ok": True, "url": self._url, "title": "Page",
                "elements": self._elements}

    def read_text(self, n=1500):
        return "page text"

    def click_index(self, index, elements):
        self.actions.append(("click", index, len(elements)))
        return {"ok": True}

    def fill_index(self, index, value, elements):
        self.actions.append(("type", index, len(elements)))
        return {"ok": True, "verified": True}

    def current_url(self):
        return self._url


class _Router:
    def __init__(self, decisions):
        self._decisions = decisions
        self._i = 0

    async def complete(self, prompt, **kwargs):
        from friday.models.router import ModelResponse
        d = self._decisions[min(self._i,
                                len(self._decisions) - 1)]
        self._i += 1
        return ModelResponse(text=json.dumps(d),
                             model_used="fake", provider="fake")


def _els(n):
    return [{"index": i, "role": "button", "tag": "button",
             "text": f"item {i}", "editable": False}
            for i in range(n)]


def test_web_agent_index_validated_against_shown_100():
    from friday.capabilities.web_agent import WebAgent
    browser = _Browser(_els(150))
    agent = WebAgent(browser, _Router([
        {"action": "click", "index": 120, "why": "unseen"}]),
        max_steps=3)
    result = agent.run("click the thing")
    assert result.achieved is False
    assert browser.actions == []  # never dispatched unseen index


def test_web_agent_done_without_readback_unverified():
    from friday.capabilities.web_agent import WebAgent
    browser = _Browser(_els(3))
    agent = WebAgent(browser, _Router([
        {"action": "done", "why": "already done"}]), max_steps=3)
    result = agent.run("do the thing")
    assert result.achieved is False
    assert "read-back" in result.stuck_reason
    assert "unverified" in result.stuck_reason


def test_web_agent_done_after_action_readback_achieved():
    from friday.capabilities.web_agent import WebAgent
    browser = _Browser(_els(3))
    agent = WebAgent(browser, _Router([
        {"action": "click", "index": 0, "why": "go"},
        {"action": "done", "why": "read back the result"}]),
        max_steps=4)
    result = agent.run("do the thing")
    assert result.achieved is True


# ------------------------------------------- 6 self-awareness / help
def test_registry_kill_tripped_and_no_profile_not_ready():
    from friday.self_awareness import capability_registry
    reg = capability_registry(
        None, [], True, {"kill_tripped": True,
                         "voice_ready": True,
                         "cloud_configured": True})
    assert reg["kill_tripped"] is True
    assert all(c["ready"] is False for c in reg["capabilities"])
    reg2 = capability_registry(None, [], True, {})
    ready = {c["id"]: c["ready"] for c in reg2["capabilities"]}
    for cap in ("browser", "desktop", "signin", "schedule",
                "voice", "background", "realtime"):
        assert ready[cap] is False, cap


def test_how_to_question_answers_not_acts():
    from friday.self_awareness import decide
    for text in ("how do I open chrome?",
                 "how to send an email",
                 "how can I download this file?"):
        d = decide(text)
        assert d.mode == "answer", text
        assert d.intent == "question"


def test_remember_is_memory_write_not_recall():
    from friday.self_awareness import decide
    d = decide("remember my exam is on Friday")
    assert d.intent == "memory_remember"
    assert d.intent != "memory_self"
    recall = decide("what do you remember about me")
    assert recall.intent == "memory_self"


def test_help_lists_registry_ready_state():
    from friday.conversation.engine import ConversationEngine
    engine = ConversationEngine.__new__(ConversationEngine)
    engine.panel = NS(
        profile=None, operator=None,
        router_adapter=NS(keyed_providers=lambda: []))
    engine._killed = lambda: True
    answer = engine._capabilities_answer()
    assert "Kill switch is tripped" in answer
    assert "[not ready yet]" in answer
    assert "[ready]" not in answer


# ------------------------------------------------- 7 executor_core
def test_unexpected_topic_nouns_do_not_disarm_walls():
    from friday.human.executor_core import unexpected_screen as u
    assert u("log in to continue",
             goal="show login history page") == "login_wall"
    assert u("confirm payment, enter card details",
             goal="check payment history") == "payment_dialog"
    assert u("update available",
             goal="show update history") == "update_restart"
    assert u("we use cookies, accept all",
             goal="read the cookie policy") == "cookie_consent"
    # Verb phrases still bind the asked-for screen.
    assert u("log in to continue",
             goal="log in and message mom") == ""
    assert u("update available", goal="update the app") == ""
    assert u("confirm payment, enter card details",
             goal="pay the bill") == ""
    # Word boundary: paypal is not pay.
    assert u("confirm payment, enter card details",
             goal="open paypal history") == "payment_dialog"


def test_deep_claim_walk_iterative_budget_refuses_overflow():
    from friday.human.executor_core import bypass_claim
    deep = {}
    node = deep
    for _ in range(30):
        node["nested"] = {}
        node = node["nested"]
    node["approved"] = True
    step = NS(action="click", target="x", parameters=deep)
    assert bypass_claim(step, human=True) is not None
    huge = {"items": [{"a": i} for i in range(30000)]}
    step2 = NS(action="click", target="x", parameters=huge)
    assert bypass_claim(step2, human=True) is not None
    clean = NS(action="click", target="x",
               parameters={"a": {"b": [1, 2, {"c": "d"}]}})
    assert bypass_claim(clean, human=True) is None


def test_source_lane_type_check_no_crash():
    from friday.human.executor_core import (
        validate_capability_steps, validate_plan,
        validate_planner_output, validate_snapshot_refs)
    for bad in (["planner"], {"x": 1}, None, 42):
        assert validate_plan([], source=bad)[0] is None
        assert validate_capability_steps([], source=bad)[0] is None
        assert validate_planner_output([], lane=bad)[0] is None
    assert validate_snapshot_refs(["@s:e1"], cli=["x"])[0] is None


# ------------------------------------------------------------ 8 lanes
@pytest.mark.parametrize("kind", [
    "sendinput", "send_input", "SendInput", "set_foreground",
    "setForegroundWindow", "type", "press", "press_key"])
def test_read_only_assertion_cannot_authorise_input(kind):
    from friday.human.lanes import LaneRouter
    assert LaneRouter().route(
        kind, read_only=True).lane == "foreground"


def test_read_only_unknown_kind_still_background():
    from friday.human.lanes import LaneRouter
    assert LaneRouter().route(
        "mystery_action", read_only=True).lane == "background"
    # type without the assertion keeps its CDP-candidate lane;
    # the executor re-checks the surface before delivery.
    assert LaneRouter().route("type").lane == "background"


# ---------------------------------------------- 9 perception / motor
def test_contains_excludes_hidden_elements():
    from friday.human.perception import Element, Observation
    obs = Observation(
        "browser", "Page", "https://x.test",
        (Element("e1", "button", "Sent",
                 attrs={"display": "none"}),
         Element("e2", "button", "Draft",
                 attrs={"aria-hidden": "true"}),
         Element("e3", "button", "Visible", enabled=False)),
        "", source="dom")
    assert obs.contains("Sent") is False
    assert obs.contains("Draft") is False
    # Disabled but visible is present on screen.
    assert obs.contains("Visible") is True


def test_motor_observe_without_hook_not_silently_done():
    from friday.motor.executor import MotorExecutor, RecordingBackend
    from friday.motor.plan import MotorPlan, MotorStep

    plan = MotorPlan("check",
                     steps=[MotorStep("observe", label="check")])
    result = MotorExecutor(
        RecordingBackend(), sleeper=lambda s: None).execute(plan)
    assert result.ok is False
    assert "observe" in result.error
    assert result.steps_done == 0
