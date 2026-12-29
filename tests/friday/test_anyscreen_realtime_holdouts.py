"""Any-screen + realtime holdouts (anyscreen-20261227).

Defects on base e3bd11e2:
- agent-desktop observe() only ever sees the focused window, so a
  target in any other window/app/screen is invisible to the
  planner even though snapshot-by-window-id can read it headless.
- background lane classifies every desktop click/type as
  send_input and refuses it, so the headless UIA-pattern
  substrate can never work in background (scheduled jobs).
- composite click/type always goes to the last-active hand, so an
  element observed on the desktop hand is clicked on the browser
  hand (wrong screen) when Chrome acted last.
- no realtime perceive-decide-act realtime loop: no key hold/release,
  no predictive intercept/timing policy for an unknown dynamic screen.
Fake surfaces/sims only; nothing real is opened or sent.
"""
from __future__ import annotations

import json

import pytest

from friday.human.agent_desktop import (
    AgentDesktopClient, AgentDesktopSurface, PINNED_VERSION)
from friday.human.perception import Element, Observation
from friday.human.routines import RoutineStep
from friday.profile import Profile, ProfileGate


def gate():
    return ProfileGate(Profile(user_name="T",
                               autonomy_preset="limitless"))


# ---------------------------------------------------------- multi-window
class FakeFallback:
    name = "desktop"

    def __init__(self):
        self.clicked = []
        self.observed = 0

    def observe(self):
        self.observed += 1
        return Observation(surface="desktop", title="fallback",
                           elements=(Element(ref="e1", role="button",
                                             name="OK"),))

    def click(self, element):
        self.clicked.append(element.name)

    def type_text(self, element, text, *, allow_submit_keys=False):
        self.clicked.append(text)

    def press_key(self, key):
        self.clicked.append(key)

    def scroll(self, direction="down", amount=3):
        self.clicked.append(("scroll", direction))

    def open(self, target):
        self.clicked.append(target)

    def screenshot(self):
        return ""

    def status(self):
        return "pywinauto"


def _client(handlers):
    calls = []

    def runner(argv, stdin_text=None):
        calls.append((argv, stdin_text))
        cmd = argv[1]
        data = handlers[cmd](argv, stdin_text) \
            if callable(handlers.get(cmd)) else handlers[cmd]
        return 0, json.dumps({"ok": True, "data": data}), ""

    return AgentDesktopClient(binary="agent-desktop",
                              runner=runner), calls


WINDOWS = [
    {"id": "w1", "title": "Notes - Editor", "app_name": "editor",
     "is_focused": True, "accessible": True},
    {"id": "w2", "title": "Chat - Messages", "app_name": "chat",
     "is_focused": False, "accessible": True},
    {"id": "w3", "title": "Settings", "app_name": "settings",
     "is_focused": False, "accessible": True},
]
SNAPS = {
    "w1": {"window_id": "w1", "tree": {"children": [
        {"ref_id": "@s1:e1", "role": "textbox", "name": "Document",
         "enabled": True}]}},
    "w2": {"window_id": "w2", "tree": {"children": [
        {"ref_id": "@s2:e1", "role": "button", "name": "Mute thread",
         "enabled": True},
        {"ref_id": "@s2:e2", "role": "textbox", "name": "Message",
         "enabled": True}]}},
    "w3": {"window_id": "w3", "tree": {"children": [
        {"ref_id": "@s3:e1", "role": "button", "name": "Wi-Fi",
         "enabled": True}]}},
}


def _surface(windows=WINDOWS, snaps=SNAPS):
    def snapshot(argv, _stdin):
        wid = argv[argv.index("--window-id") + 1]
        return snaps[wid]

    client, calls = _client({
        "version": {"version": PINNED_VERSION},
        "list-windows": windows,
        "snapshot": snapshot,
        "click": {},
        "type": {},
        "scroll": {},
    })
    return AgentDesktopSurface(FakeFallback(), client=client,
                               env={}), calls


def test_observe_sees_every_window_not_only_focused():
    surf, _calls = _surface()
    obs = surf.observe()
    names = {e.name for e in obs.elements}
    assert {"Document", "Mute thread", "Message", "Wi-Fi"} <= names
    by_name = {e.name: e for e in obs.elements}
    # Window identity rides on the element: same label in two
    # windows stays distinguishable, never a guessed twin.
    assert by_name["Mute thread"].attrs.get("window_id") == "w2"
    assert by_name["Wi-Fi"].attrs.get("window_title") == "Settings"
    assert by_name["Document"].attrs.get("window_focused") is True
    assert by_name["Mute thread"].attrs.get(
        "window_focused") is False
    # Focused window still names the observation.
    assert obs.title == "Notes - Editor"


def test_background_window_ref_clicks_headless():
    surf, calls = _surface()
    obs = surf.observe()
    target = next(e for e in obs.elements
                  if e.name == "Mute thread")
    surf.click(target)
    clicked = [a for a, _ in calls if a[1] == "click"]
    assert clicked and clicked[0][2] == "@s2:e1"
    assert surf._fallback.clicked == []  # no foreground fallback


def test_no_focused_window_still_observes_all():
    windows = [dict(w, is_focused=False) for w in WINDOWS]
    surf, _ = _surface(windows=windows)
    obs = surf.observe()
    assert surf.substrate == "agent-desktop"
    assert {e.name for e in obs.elements} >= {"Document", "Wi-Fi"}


def test_one_dead_window_does_not_blind_the_rest():
    snaps = dict(SNAPS)

    def snapshot(argv, _stdin):
        wid = argv[argv.index("--window-id") + 1]
        if wid == "w2":
            raise RuntimeError("window died mid-scan")
        return snaps[wid]

    client, _ = _client({
        "version": {"version": PINNED_VERSION},
        "list-windows": WINDOWS, "snapshot": snapshot})
    surf = AgentDesktopSurface(FakeFallback(), client=client,
                               env={})
    obs = surf.observe()
    assert {e.name for e in obs.elements} >= {"Document", "Wi-Fi"}
    assert obs.truncated is True  # partial scan is honest


# ---------------------------------------------------------- background lane
class DesktopSite:
    """Composite-shaped fake: desktop hand is agent-desktop."""

    name = "composite"

    def __init__(self, substrate="agent-desktop"):
        self.actions = []
        self.desktop = type("D", (), {"substrate": substrate})()
        self.browser = object()
        self._active = self.desktop
        self.title = "Chat"
        self.text = "Chat"

    def observe(self):
        els = (Element("@s2:e1", "button", "Mute thread",
                       attrs={"agent_desktop_ref": "@s2:e1",
                              "substrate": "agent-desktop"}),)
        return Observation("desktop", self.title, "chat", els,
                           self.text, source="uia")

    def click(self, element):
        self.actions.append(("click", element.label))
        self.text = "Thread muted"
        self.title = "Thread muted"

    def type_text(self, element, text, **kw):
        self.actions.append(("type", text))
        self.text = "typed " + text

    def press_key(self, key):
        self.actions.append(("key", key))
        return "sent"

    def scroll(self, direction="down", amount=3):
        self.actions.append(("scroll", direction))

    def open(self, target, argument=""):
        self.actions.append(("open", target))
        return "evidence: opened"

    def screenshot(self):
        return ""


def _operator(site):
    from friday.human.executor import HumanOperator
    return HumanOperator(site, gate(), pace_seconds=0,
                         sleeper=lambda s: None)


def test_background_desktop_click_via_agent_desktop_allowed():
    site = DesktopSite()
    result = _operator(site).run(
        "mute the thread", "messaging",
        [RoutineStep("click", "Mute thread",
                     expect="Thread muted")],
        lane="background")
    assert result.ok, result.detail
    assert site.actions == [("click", "Mute thread")]


def test_background_desktop_click_pywinauto_only_refused():
    site = DesktopSite(substrate="pywinauto")
    result = _operator(site).run(
        "mute the thread", "messaging",
        [RoutineStep("click", "Mute thread")],
        lane="background")
    assert not result.ok
    assert site.actions == []  # never SendInput in background


def test_background_global_key_still_refused():
    site = DesktopSite()
    result = _operator(site).run(
        "press enter", "messaging",
        [RoutineStep("key", "enter")], lane="background")
    assert not result.ok
    assert site.actions == []


# ---------------------------------------------------------- composite routing
def test_composite_click_routes_by_element_origin():
    from friday.wiring import CompositeSurface

    class Hand:
        def __init__(self, name):
            self.name = name
            self.clicked = []

        def click(self, element):
            self.clicked.append(element.name)

        def type_text(self, element, text, **kw):
            self.clicked.append(text)

    browser, desktop = Hand("browser"), Hand("desktop")
    comp = CompositeSurface(browser, desktop)
    comp._active = browser  # Chrome acted last
    el = Element("@s2:e1", "button", "Mute thread",
                 attrs={"agent_desktop_ref": "@s2:e1",
                        "substrate": "agent-desktop"})
    comp.click(el)
    assert desktop.clicked == ["Mute thread"]
    assert browser.clicked == []
    comp.type_text(el, "hello")
    assert desktop.clicked[-1] == "hello"


# ---------------------------------------------------------- dynamic-screen loop
from friday.human.realtime import (  # noqa: E402
    RealtimeLoop, GoalPolicy, RecordingBackend)


class CatchSim:
    """Unseen sim 1: paddle, falling orbs to catch, spikes to dodge.
    Labels are invented; only the goal text names them."""

    def __init__(self):
        self.t = 0.0
        self.paddle_x = 50.0
        self.held = set()
        self.score = 0
        self.dead = False
        self.orbs = [(20.0, 10.0), (80.0, 0.0), (45.0, -30.0)]
        self.spikes = [(80.0, 40.0), (20.0, -10.0)]

    def perceive(self):
        dt = 0.05
        self.t += dt
        if "left" in self.held:
            self.paddle_x = max(0.0, self.paddle_x - 90 * dt)
        if "right" in self.held:
            self.paddle_x = min(100.0, self.paddle_x + 90 * dt)
        ents = []
        for i, (x, y) in enumerate(self.orbs):
            y += 45 * dt
            self.orbs[i] = (x, y)
            if y >= 92:
                if abs(x - self.paddle_x) <= 9:
                    self.score += 1
                self.orbs[i] = (x, -200.0)
            ents.append({"id": f"orb{i}", "kind": "zorblax",
                         "label": "zorblax", "x": x, "y": y,
                         "vx": 0.0, "vy": 45.0, "w": 6, "h": 6})
        for i, (x, y) in enumerate(self.spikes):
            y += 45 * dt
            self.spikes[i] = (x, y)
            if y >= 92:
                if abs(x - self.paddle_x) <= 9:
                    self.dead = True
                self.spikes[i] = (x, -200.0)
            ents.append({"id": f"spk{i}", "kind": "mavune",
                         "label": "mavune", "x": x, "y": y,
                         "vx": 0.0, "vy": 45.0, "w": 6, "h": 6})
        return {"t": self.t,
                "self": {"x": self.paddle_x, "y": 95.0,
                         "w": 18, "h": 4},
                "entities": ents, "score": self.score,
                "done": self.dead or self.score >= 3,
                "won": self.score >= 3 and not self.dead}


def test_realtime_catch_and_dodge_unknown_labels():
    game = CatchSim()
    backend = RecordingBackend(held_sink=game.held)
    loop = RealtimeLoop(perceive=game.perceive, backend=backend,
                    policy=GoalPolicy(
                        "catch every zorblax, avoid mavune"),
                    fps=20, deadline_s=30,
                    clock=lambda: game.t, sleep=lambda s: None)
    result = loop.run()
    assert result.ok, result.detail
    assert game.score >= 3 and not game.dead
    assert backend.held_keys == set()  # released on exit
    assert result.frames > 10
    assert result.p95_latency_ms >= 0


class ClickSim:
    """Unseen sim 2: moving discs, mouse intercept + click timing."""

    def __init__(self):
        self.t = 0.0
        self.cursor = (0.0, 0.0)
        self.hits = 0
        self.discs = [[20.0, 20.0, 55.0, 30.0],
                      [80.0, 70.0, -48.0, -36.0],
                      [50.0, 10.0, 20.0, 62.0]]

    def perceive(self):
        dt = 0.033
        self.t += dt
        ents = []
        for i, d in enumerate(self.discs):
            d[0] += d[2] * dt
            d[1] += d[3] * dt
            for ax in (0, 1):
                if d[ax] < 5 or d[ax] > 95:
                    d[ax + 2] = -d[ax + 2]
                    d[ax] = min(95.0, max(5.0, d[ax]))
            ents.append({"id": f"d{i}", "kind": "target",
                         "label": "target disc", "x": d[0],
                         "y": d[1], "vx": d[2], "vy": d[3],
                         "w": 12, "h": 12})
        return {"t": self.t, "self": None, "entities": ents,
                "score": self.hits, "done": self.hits >= 3,
                "won": self.hits >= 3,
                "cursor": self.cursor}

    def click(self, x, y):
        for d in self.discs:
            if abs(d[0] - x) <= 7 and abs(d[1] - y) <= 7:
                self.hits += 1
                d[0], d[1] = -500.0, -500.0
                d[2] = d[3] = 0.0
                return


def test_realtime_mouse_intercept_moving_targets():
    game = ClickSim()
    backend = RecordingBackend(
        on_move=lambda x, y: setattr(game, "cursor", (x, y)),
        on_click=game.click)
    loop = RealtimeLoop(perceive=game.perceive, backend=backend,
                    policy=GoalPolicy("click every target disc"),
                    fps=30, deadline_s=20,
                    clock=lambda: game.t, sleep=lambda s: None)
    result = loop.run()
    assert result.ok, result.detail
    assert game.hits >= 3


class TimingSim:
    """Unseen sim 3: press when the marker crosses the zone."""

    def __init__(self):
        self.t = 0.0
        self.x = 0.0
        self.vx = 70.0
        self.hits = 0
        self.misses = 0
        self._cool = 0.0

    def perceive(self):
        dt = 0.033
        self.t += dt
        self.x += self.vx * dt
        if self.x > 100 or self.x < 0:
            self.vx = -self.vx
            self.x = min(100.0, max(0.0, self.x))
        self._cool = max(0.0, self._cool - dt)
        return {"t": self.t, "self": None,
                "entities": [
                    {"id": "m", "kind": "marker", "label": "marker",
                     "x": self.x, "y": 50.0, "vx": self.vx,
                     "vy": 0.0, "w": 4, "h": 4},
                    {"id": "z", "kind": "zone", "label": "zone",
                     "x": 50.0, "y": 50.0, "vx": 0.0, "vy": 0.0,
                     "w": 16, "h": 20}],
                "score": self.hits, "done": self.hits >= 3,
                "won": self.hits >= 3 and self.misses == 0,
                "controls": {"action": "space"}}

    def press(self, key):
        if key != "space" or self._cool > 0:
            return
        self._cool = 0.5
        if abs(self.x - 50.0) <= 8:
            self.hits += 1
        else:
            self.misses += 1


def test_realtime_timing_press_in_zone():
    game = TimingSim()
    backend = RecordingBackend(on_key_down=game.press)
    loop = RealtimeLoop(
        perceive=game.perceive, backend=backend,
        policy=GoalPolicy("press space when the marker is "
                          "in the zone"),
        fps=30, deadline_s=20,
        clock=lambda: game.t, sleep=lambda s: None)
    result = loop.run()
    assert result.ok, result.detail
    assert game.hits >= 3 and game.misses == 0


def test_realtime_yields_to_user_and_releases_everything():
    game = CatchSim()
    backend = RecordingBackend(held_sink=game.held)
    frames = {"n": 0}

    def perceive():
        frames["n"] += 1
        return game.perceive()

    loop = RealtimeLoop(perceive=perceive, backend=backend,
                    policy=GoalPolicy("catch zorblax"),
                    fps=20, deadline_s=30,
                    clock=lambda: game.t, sleep=lambda s: None,
                    user_active=lambda: frames["n"] > 5)
    result = loop.run()
    assert not result.ok
    assert "yield" in result.detail.lower() or \
        "user" in result.detail.lower()
    assert backend.held_keys == set()
    assert game.held == set()


def test_realtime_stale_frame_and_deadline_are_honest():
    backend = RecordingBackend()
    frozen = {"t": 1.0, "self": {"x": 50, "y": 95},
              "entities": [], "done": False, "won": False}
    loop = RealtimeLoop(perceive=lambda: dict(frozen),
                    backend=backend,
                    policy=GoalPolicy("catch zorblax"),
                    fps=20, deadline_s=5,
                    clock=lambda: 0.0, sleep=lambda s: None,
                    max_frames=50)
    result = loop.run()
    assert not result.ok  # never a fabricated win


def test_realtime_task_action_wired_through_executor():
    site = DesktopSite()

    def realtime_task(goal, spec):
        return ("evidence: realtime goal reached frames=120 score=3 "
                "p95_latency_ms=4.2")

    site.realtime_task = realtime_task
    result = _operator(site).run(
        "keep up with the dynamic screen", "system_control",
        [RoutineStep("realtime", "the dynamic screen",
                     text='{"deadline_s": 60}')])
    assert result.ok, result.detail


def test_realtime_task_background_lane_refused():
    site = DesktopSite()
    site.realtime_task = lambda goal, spec: "evidence: realtime goal reached"
    result = _operator(site).run(
        "keep up with the dynamic screen", "system_control",
        [RoutineStep("realtime", "the dynamic screen")],
        lane="background")
    assert not result.ok  # realtime input is foreground, labelled


def test_realtime_task_malformed_spec_fails_closed():
    # Suite6: malformed spec must not silently run on
    # defaults; typed error recorded, nothing delivered.
    from friday.human.surfaces import (
        DesktopSurface, SurfaceUnavailable)
    surf = DesktopSurface.__new__(DesktopSurface)
    for bad in ("{not json", "[1,2]", '"text"'):
        with pytest.raises(SurfaceUnavailable):
            surf.realtime_task("keep up", bad)
        assert "realtime_task spec" in surf.last_realtime_error
