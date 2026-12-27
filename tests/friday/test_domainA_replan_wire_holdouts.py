"""Domain A wiring holdouts: planner replan + substrate stale refs.

Production audit (e3bd11e2): HumanOperator's repair-replan lane
existed but no production caller supplied ``replan=``, and
GoalPlanner.plan() short-circuits deterministic layers before the
model ever sees the unexpected screen.  AgentDesktopSurface also
kept snapshot refs live across delegated mutations (open/scroll/
fallback methods), so a pre-mutation element could be clicked on
the new screen.
"""
import json

import pytest

from friday.brain.planner import GoalPlanner
from friday.human.agent_desktop import (
    AgentDesktopClient, AgentDesktopError, AgentDesktopSurface,
    PINNED_VERSION)
from friday.human.perception import Element, Observation
from friday.human.routines import RoutineStep


class FakeRouter:
    def __init__(self, steps):
        self.steps = steps
        self.prompts = []

    async def complete(self, prompt, *, privacy=None,
                       capability=None, system_prompt=None):
        self.prompts.append(prompt)

        class R:
            text = json.dumps(
                {"rationale": "tail", "steps": self.steps})
        return R()


def _obs(title="Settings", elements=()):
    return Observation(surface="desktop", title=title,
                       url="settings.exe",
                       elements=tuple(elements))


def test_replan_tail_from_model_sees_screen_not_values():
    router = FakeRouter([{"action": "click", "target": "Advanced",
                          "expect": "Advanced"}])
    planner = GoalPlanner(privacy_router=router)
    obs = _obs(elements=[
        Element(ref="@s:e1", role="button", name="Advanced"),
        Element(ref="@s:e2", role="textbox", name="Password",
                value="hunter2-secret-value",
                text="hunter2-secret-value"),
    ])
    steps = planner.replan_steps(
        "open advanced settings", obs, toggle="system_control",
        original_steps=[RoutineStep("click", "Options")])
    assert [(s.action, s.target) for s in steps] == [
        ("click", "Advanced")]
    assert router.prompts and "Advanced" in router.prompts[0]
    assert "hunter2-secret-value" not in router.prompts[0]


def test_replan_identical_tail_is_no_correction():
    router = FakeRouter([{"action": "click", "target": "Options"}])
    planner = GoalPlanner(privacy_router=router)
    steps = planner.replan_steps(
        "open options", _obs(), toggle="browser",
        original_steps=[RoutineStep("click", "Options")])
    assert steps == []


def test_replan_toggle_escalation_refused():
    # A browser-toggle task must not replan itself into a
    # payment click under the lower toggle.
    router = FakeRouter([{"action": "click", "target": "Pay now"}])
    planner = GoalPlanner(privacy_router=router)
    steps = planner.replan_steps(
        "check the price", _obs(), toggle="browser",
        original_steps=[RoutineStep("read", "")])
    assert steps == []


def test_replan_human_lane_screen_never_calls_model():
    router = FakeRouter([{"action": "click", "target": "Verify"}])
    planner = GoalPlanner(privacy_router=router)
    obs = _obs(title="Verify you are human", elements=[
        Element(ref="@s:e1", role="checkbox",
                name="I am not a robot CAPTCHA")])
    assert planner.replan_steps(
        "open the site", obs, toggle="browser") == []
    assert router.prompts == []


def test_replan_without_model_is_honest_empty():
    planner = GoalPlanner(privacy_router=None)
    assert planner.replan_steps(
        "open advanced settings", _obs(),
        toggle="system_control") == []


def test_replan_prohibited_category_refused():
    router = FakeRouter([{"action": "click", "target": "Send"}])
    planner = GoalPlanner(privacy_router=router)
    steps = planner.replan_steps(
        "draft the message but do not send it", _obs(),
        toggle="messaging",
        original_steps=[RoutineStep("type", "Message",
                                    text="hi")])
    assert steps == []


# -- agent-desktop stale refs across delegated mutations -----------

BASE = {"version": {"version": PINNED_VERSION}}
WINDOWS = [{"id": "w-1", "title": "App", "app_name": "app.exe",
            "is_focused": True, "accessible": True}]


def _surface():
    calls = []

    def runner(argv, stdin_text=None):
        calls.append(argv[1])
        data = {"list-windows": WINDOWS,
                "snapshot": {"tree": {"children": [
                    {"ref_id": "@s:e1", "role": "button",
                     "name": "Send"}]}},
                "click": {}, "type": {}}.get(argv[1], {})
        if argv[1] == "version":
            data = {"version": PINNED_VERSION}
        return 0, json.dumps({"ok": True, "data": data}), ""

    class Fallback:
        name = "desktop"

        def __init__(self):
            self.acted = []

        def observe(self):
            return Observation(surface="desktop", title="fb")

        def click(self, element):
            self.acted.append("click")

        def open(self, target, argument=""):
            self.acted.append("open")

        def scroll(self, direction="down", amount=3):
            self.acted.append("scroll")

        def media_control(self, action, text=""):
            self.acted.append("media")

        def status(self):
            return "pywinauto"

    client = AgentDesktopClient(binary="agent-desktop",
                                runner=runner)
    return AgentDesktopSurface(Fallback(), client=client,
                               env={}), calls


@pytest.mark.parametrize("mutate", ["open", "scroll", "media"])
def test_refs_stale_after_delegated_mutation(mutate):
    surf, calls = _surface()
    obs = surf.observe()
    if mutate == "open":
        surf.open("notepad")
    elif mutate == "scroll":
        surf.scroll("down")
    else:
        surf.media_control("pause")
    with pytest.raises(AgentDesktopError):
        surf.click(obs.elements[0])
    assert "click" not in calls
    if mutate == "scroll":
        # Anyscreen merge: live-ref scroll is headless via
        # agent-desktop, not the pywinauto fallback; refs still
        # invalidate (click above refused).
        assert "scroll" in calls
        assert surf._fallback.acted == []
    else:
        assert surf._fallback.acted == [
            {"open": "open", "media": "media"}[mutate]]


def test_open_launch_argument_passes_through_wrapper():
    surf, _calls = _surface()
    seen = []
    surf._fallback.open = lambda target, argument="": seen.append(
        (target, argument))
    surf.open("brave", argument="https://example.com/search")
    assert seen == [("brave", "https://example.com/search")]
    # CompositeSurface signature-probes hand.open for
    # "argument"; the wrapper must advertise it.
    import inspect
    assert "argument" in inspect.signature(surf.open).parameters


def test_panel_replan_kw_binds_toggle_and_original():
    from friday.api.routes.panel import PanelState
    panel = object.__new__(PanelState)
    seen = {}

    class Planner:
        def replan_steps(self, goal, obs, *, toggle,
                         original_steps):
            seen.update(goal=goal, toggle=toggle,
                        original=original_steps)
            return [RoutineStep("click", "Advanced")]

    class Operator:
        def run(self, goal, toggle, steps=None, *, replan=None):
            return None

    panel.planner = Planner()
    panel.operator = Operator()
    kw = panel._operator_replan_kw(
        "system_control", [RoutineStep("click", "Options")])
    assert set(kw) == {"replan"}
    steps = kw["replan"]("open advanced settings", _obs())
    assert steps[0].target == "Advanced"
    assert seen["toggle"] == "system_control"
    assert seen["original"][0].target == "Options"


def test_panel_replan_kw_empty_for_duck_operator():
    from friday.api.routes.panel import PanelState
    panel = object.__new__(PanelState)
    panel.planner = GoalPlanner(privacy_router=None)

    class Duck:
        def run(self, goal, toggle, steps=None):
            return None

    panel.operator = Duck()
    assert panel._operator_replan_kw("browser", []) == {}


def test_refs_live_until_mutation():
    surf, calls = _surface()
    obs = surf.observe()
    surf.click(obs.elements[0])
    assert "click" in calls
