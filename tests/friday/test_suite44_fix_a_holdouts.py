"""Suite44 fix lane A holdouts (base bf452b59).

The prod7 named-browser guard declines any plan that opens
a URL without first opening the browser the goal named.
The planner only built that vehicle for comma-led
chrome/brave, so "in chrome open wikipedia, search for
monsoon, open the first link" planned a bare search URL
and declined whole (steps 0, needs_model). Planner and
guard now share one browser table: every named browser is
a vehicle, comma or not, and launch aliases (msedge) are
the same browser in the guard. Unseen browsers, sites,
queries and nouns throughout; wrong/negated browsers and
genuine referential ambiguity must still decline.
Planner-level only: PC untouched, voice off, T21 gated.
"""
from __future__ import annotations

import pytest

from friday.brain.planner import GoalPlanner, _polluted_step_reason
from friday.human.routines import RoutineStep
from friday.profile.fastpath import FastPathRouter


def _plan(text):
    planner = GoalPlanner(
        fastpath=FastPathRouter(), routines=None,
        privacy_router=None,
        preferred_apps={"file_manager": "RustyFiles"})
    return planner.heuristic_plan(text)


def _steps(text):
    plan = _plan(text)
    assert plan is not None and plan.steps, text
    return [(s.action, s.target, s.text) for s in plan.steps]


def _declined(text):
    plan = _plan(text)
    return plan is None or (plan.steps == []
                            and plan.needs_model is True)


def _assert_vehicle_search(text, browser, query, click):
    steps = _steps(text)
    opens = [i for i, (a, t, _x) in enumerate(steps)
             if a == "open" and t == browser]
    clicks = [i for i, (a, t, _x) in enumerate(steps)
              if a == "click" and t == click]
    assert opens and clicks, steps
    # The named browser opens before the positional click,
    # and the search navigation between them carries the
    # ordered query inside that vehicle (typed address-bar
    # navigation or a URL open after the browser opened),
    # never a bare URL open for the default browser.
    before = steps[:clicks[0]]
    assert opens[0] < clicks[0], steps
    assert any(query in (t + x) and (
        "search" in (t + x) or "/s?" in (t + x)
        or "results" in (t + x))
        for _a, t, x in before), steps
    assert not any(
        a == "open" and t.startswith("http")
        and i < opens[0]
        for i, (a, t, _x) in enumerate(steps)), steps
    assert not any(a == "key" and t == "ctrl+f"
                   for a, t, _x in steps), steps


# ------------------------- comma-less leading vehicle: must plan
@pytest.mark.parametrize("text,browser,query,click", [
    ("in firefox open stackoverflow, search for recursion, "
     "open the first result", "firefox", "recursion",
     "first result"),
    ("in edge open quora, search for monsoon, "
     "open the first result", "edge", "monsoon",
     "first result"),
    ("in brave open wikipedia and search for photosynthesis "
     "and open the first link", "brave", "photosynthesis",
     "first link"),
    ("in microsoft edge search for visa rules, "
     "open the first result", "edge", "visa",
     "first result"),
    ("in google chrome search for hackathons, "
     "open the first result", "chrome", "hackathons",
     "first result"),
    ("in chrome search for esp32 projects, "
     "open the first item", "chrome", "esp32",
     "first item"),
    ("search in firefox for tabla practice, "
     "open the first video", "firefox", "tabla",
     "first video"),
    ("in firefox, open youtube, search for tabla, "
     "open the first video", "firefox", "tabla",
     "first video"),
    ("in edge, open gmail, search for invoice, "
     "open the first result", "edge", "invoice",
     "first result"),
    ("launch firefox and search for cats, "
     "open the first result", "firefox", "cats",
     "first result"),
    ("in chrome search amazon for shoes, "
     "open the first result", "chrome", "shoes",
     "first result"),
    ("search for monsoon treks in brave, "
     "open the first result", "brave", "monsoon",
     "first result"),
    ("search for extensions on firefox, "
     "open the first result", "firefox", "extensions",
     "first result"),
])
def test_named_browser_vehicle_search_plans(
        text, browser, query, click):
    _assert_vehicle_search(text, browser, query, click)


@pytest.mark.parametrize("text,browser", [
    ("open firefox search for cats", "firefox"),
    ("open microsoft edge search for cats", "edge"),
    ("open brave browser search for cats", "brave"),
])
def test_open_browser_search_is_navigation_not_find(
        text, browser):
    steps = _steps(text)
    assert ("open", browser, "") in steps, steps
    assert any("search?q=cats" in x for _a, _t, x in steps), \
        steps
    assert not any(t == "ctrl+f" for _a, t, _x in steps), steps


def test_two_browser_search_unseen_browsers():
    steps = _steps("search cats in firefox and dogs in edge")
    assert ("open", "firefox", "") in steps, steps
    assert ("open", "edge", "") in steps, steps
    assert any("q=cats" in x for _a, _t, x in steps), steps
    assert any("q=dogs" in x for _a, _t, x in steps), steps


# ------------------------- guard alias shapes (model plans too)
def _reason(goal, steps):
    return _polluted_step_reason(goal, steps)


_URL = RoutineStep(
    "open", "https://www.google.com/search?q=monsoon")


@pytest.mark.parametrize("goal,steps", [
    # msedge is Edge: it satisfies an Edge goal before a URL.
    ("in microsoft edge search for monsoon",
     [RoutineStep("open", "msedge"), _URL]),
    ("in edge search for monsoon",
     [RoutineStep("open", "edge"), _URL]),
    ("in google chrome search for monsoon",
     [RoutineStep("open", "chrome"), _URL]),
])
def test_guard_alias_browser_satisfies_named_goal(goal, steps):
    assert _reason(goal, steps) == ""


@pytest.mark.parametrize("goal,steps", [
    # msedge is Edge: it violates a Chrome goal, and a URL
    # after it still never opened the named browser.
    ("in chrome search for monsoon",
     [RoutineStep("open", "msedge"), _URL]),
    ("in microsoft edge, not chrome, search for monsoon",
     [RoutineStep("open", "chrome"), _URL]),
    ("in firefox, not microsoft edge, search for monsoon",
     [RoutineStep("open", "msedge"), _URL]),
    # Bare URL with a named browser still declines whole.
    ("in firefox open wikipedia, search for monsoon",
     [_URL]),
])
def test_guard_wrong_or_missing_browser_still_declines(
        goal, steps):
    assert _reason(goal, steps), goal


# ------------------------- neighbours: content/ambiguity unchanged
@pytest.mark.parametrize("text", [
    # A bare noun after the browser is content, not a
    # vehicle clause: no invented plan for these.
    "in chrome settings turn on dark mode",
    "in edge cases search for cats",
    # Standalone positional / correction shapes stay
    # declined even with a named browser in front.
    "in chrome open the first result",
    "in firefox search for cats, wait, open the first result",
    "in chrome search for cats and open the same result again",
])
def test_neighbours_still_decline(text):
    assert _declined(text), text


def test_comma_vehicle_settings_neighbour_unchanged():
    steps = _steps("in chrome, turn on dark mode")
    assert steps == [("settings_toggle", "dark_mode", "on")], \
        steps
