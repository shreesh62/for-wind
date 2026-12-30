"""Suite40 fix lane A holdouts (base 7ffbf443).

Prod3-b widened the referential-target decline to generic
list nouns (result/link/video/...), which also killed
explicit search-then-open-first compounds: the ordinal
there indexes the results list the same plan's search
navigation just opened. Unseen variants throughout:
different browsers, sites, queries, counts and nouns than
the suite40 failures. Genuine referential ambiguity
(same one / wahi wala / dusri file / standalone first
result) and corrections must still decline, never act.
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


# ------------------------------------------- anchored: must plan
@pytest.mark.parametrize("text,click,query", [
    ("search for esp32 and open the first result",
     "first result", "esp32"),
    ("google esp32 projects and open the first result",
     "first result", "esp32"),
    ("open gmail and search for invoice, open the first result",
     "first result", "invoice"),
    ("in chrome open wikipedia, search for monsoon, "
     "open the first link", "first link", "monsoon"),
    # "wait" as search subject is content, not a correction.
    ("in brave, search for wait times in thane and "
     "open the first result", "first result", "wait"),
    ("search for monsoon treks and open the first item",
     "first item", "monsoon"),
])
def test_search_then_first_plans_with_anchor(text, click, query):
    steps = _steps(text)
    clicks = [i for i, (a, t, _x) in enumerate(steps)
              if a == "click" and t == click]
    assert clicks, steps
    # The search navigation precedes the positional click and
    # carries the ordered query, so the ordinal indexes a
    # list this plan created.
    before = " ".join(t + " " + x
                      for _a, t, x in steps[:clicks[0]]).lower()
    assert "search" in before and query in before, steps


def test_site_search_first_video_unseen():
    steps = _steps("In Brave, open YouTube, search for tabla "
                   "practice and open the first video")
    assert any(t == "brave" for _a, t, _x in steps), steps
    assert any("search_query=tabla" in (t + x)
               for _a, t, x in steps), steps
    assert ("click", "first video", "") in steps, steps
    assert not any(a == "open" and t.startswith("http")
                   for a, t, _x in steps), steps


def test_profile_search_new_tab_switch_back_unseen():
    steps = _steps("Open Chrome with my Profile 1, search for "
                   "hackathons, open the first result in a new "
                   "tab, then switch back to the search tab")
    assert any("--profile-directory=Profile 1" in x
               for _a, _t, x in steps), steps
    assert any(a == "click" and t == "first result"
               for a, t, _x in steps), steps
    assert ("key", "ctrl+shift+tab", "") in steps, steps


@pytest.mark.parametrize("text,clicks,waits", [
    ("In Brave, search for lofi beats, then open the first "
     "two links in separate tabs waiting three seconds "
     "between each tab",
     ["first link", "second link"], 1),
    ("In Chrome, search for visa rules, then open the first "
     "five results in separate tabs",
     ["first result", "second result", "third result",
      "fourth result", "fifth result"], None),
])
def test_first_n_in_tabs_unseen(text, clicks, waits):
    steps = _steps(text)
    assert [t for a, t, _x in steps if a == "click"] == clicks, \
        steps
    if waits is not None:
        long_waits = [t for a, t, _x in steps
                      if a == "wait" and float(t) >= 3]
        assert len(long_waits) == waits, steps


# --------------------------------------- genuine ambiguity: decline
@pytest.mark.parametrize("text", [
    "open the same one again",
    "wahi wala kholo",
    "teech ughad",
    "dusri file kholo",
    "dusra folder kholo",
    "upar wali file kholo",
    "open the same file again",
    "wahi file kholo",
    # Standalone positional: no search ordered, none planned.
    "click the first result",
    "open the first video",
    "open the first file",
    # Same/other/another point at a prior screen or an
    # exclusion, even after a search in the same goal.
    "search for cats and open the same result again",
    "in chrome search for dogs then open wahi wala",
    "search for monsoon and open the other result",
    "search for monsoon and open another result",
    # Corrections supersede the first reading whole.
    "search for cats, ruko dogs search karo",
    "search for cats, wait, open the first result",
    "open notepad, wait calculator",
    "type hello, ruko bye type karo",
])
def test_referential_and_correction_still_decline(text):
    assert _declined(text), text


def test_prohibition_search_plans_no_click():
    steps = _steps("search for cats, do not open the "
                   "first result")
    assert not any(a == "click" for a, _t, _x in steps), steps


# ------------------------------------- guard shapes (model plans too)
def _reason(goal, steps):
    return _polluted_step_reason(goal, steps)


_SEARCH_STEP = RoutineStep(
    "open", "https://www.google.com/search?q=monsoon")


def test_guard_allows_search_anchored_positional_click():
    steps = [_SEARCH_STEP, RoutineStep("click", "first result"),
             RoutineStep("click", "third link")]
    assert _reason(
        "search for monsoon, open the first result and "
        "the third link", steps) == ""


@pytest.mark.parametrize("goal,steps", [
    # No search step before the click.
    ("search for monsoon, open the first result",
     [RoutineStep("click", "first result")]),
    # Search step invented: the goal never ordered a search.
    ("open the first result",
     [_SEARCH_STEP, RoutineStep("click", "first result")]),
    # Same/other referents are never positional anchors.
    ("search for monsoon, open the same result again",
     [_SEARCH_STEP, RoutineStep("click", "same result again")]),
    ("search for monsoon, open the other result",
     [_SEARCH_STEP, RoutineStep("click", "other result")]),
    # An open (app launch) is not a list click.
    ("search for monsoon, open the first result",
     [_SEARCH_STEP, RoutineStep("open", "first result")]),
    # Correction between search and ordinal.
    ("search for monsoon, wait, open the first result",
     [_SEARCH_STEP, RoutineStep("click", "first result")]),
    # Search ordered only after the ordinal.
    ("open the first result, then search for monsoon",
     [_SEARCH_STEP, RoutineStep("click", "first result")]),
])
def test_guard_declines_unanchored_or_referential(goal, steps):
    assert _reason(goal, steps), goal
