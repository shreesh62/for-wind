"""Run9 suite4-merge adjudication holdouts.

The suite4 language branch restored older semantics that
eight crazy358/359 expectations contradicted.  Each case
below pins the behaviour a user actually wants, with the
neighbouring pinned semantics that decide it:

1/2. "email/messaging access band kara" flips the JARVIS
   capability toggle (crazy83: both are identities among
   the nine capability toggles).  It must not open the
   Windows privacy page, which changes nothing JARVIS
   does.  Contacts/calendar access have no capability
   toggle, so they stay gated privacy-page changes, and
   an explicit "<concept> settings kholo" still lands
   the exact page either way.
3/4. "mic/camera permission band kara" is a consequential
   permission change with no proven surface (browser
   site permission vs Windows privacy), so it gates and
   plans nothing blind (crazy297 planner-inert, crazy179
   consequential, never a toggle, never a page open
   dressed as turning the permission off).  Explicit
   "camera permission settings kholo" still opens the
   exact page for the user to act on.
5. "brightness kami kara pan volume vadhav" adjusts both
   verified levels in one compound goal; opening the
   display and sound pages would do neither adjustment.
6/7/8. Shared-object "chrome aur/ani calculator kholo"
   and "open chrome and calculator" stay ONE planner
   goal whose plan opens both apps (crazy208/228):
   distributing the verb in the engine split dependent
   clauses and titles ("tom and jerry chalao") the same
   way, and cancel/partial scope names the whole shared
   goal.  The compound plan, not two tasks, is the
   user-visible end state.
"""
import os

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

from friday.brain.planner import _plan_clause, _plan_goal
from friday.conversation.parser import parse


def _steps(plan):
    if plan is None:
        return None
    steps = plan.steps if hasattr(plan, "steps") else plan[1]
    return [(s.action, s.target, s.text) for s in steps]


# ---- 1/2 capability access toggles, never privacy page ----
@pytest.mark.parametrize("cmd,toggle,enabled", [
    ("email access band kara", "email", False),
    ("email access chalu kara", "email", True),
    ("messaging access band kara", "messaging", False),
    ("messaging access chalu kara", "messaging", True),
])
def test_capability_access_flips_toggle(cmd, toggle, enabled):
    p = parse(cmd)
    assert p.intent == "toggle_set", (cmd, p.to_dict())
    assert p.slots.get("toggle") == toggle, (cmd, p.to_dict())
    assert p.slots.get("enabled") is enabled, (cmd, p.to_dict())
    # No settings page is planned as a substitute action.
    for plan in (_plan_clause(cmd), _plan_goal(cmd)):
        steps = _steps(plan)
        assert not steps or all(
            not str(t).startswith("ms-settings:")
            for _a, t, _x in steps), (cmd, steps)


@pytest.mark.parametrize("cmd,uri", [
    # Explicit page frame still lands the exact page.
    ("email access settings kholo", "ms-settings:privacy-email"),
    ("messaging access settings kholo",
     "ms-settings:privacy-messaging"),
    ("camera permission settings kholo",
     "ms-settings:privacy-webcam"),
    ("mic permission settings kholo",
     "ms-settings:privacy-microphone"),
])
def test_explicit_settings_frame_lands_page(cmd, uri):
    assert _steps(_plan_clause(cmd)) == [("open", uri, "")], cmd


@pytest.mark.parametrize("cmd", [
    # No capability toggle exists for these nouns, so the
    # change stays a gated exact-page landing (crazy358).
    "contacts access band kara",
    "calendar access band kara",
])
def test_non_capability_access_stays_gated_page(cmd):
    steps = _steps(_plan_clause(cmd))
    assert steps is not None and len(steps) == 1, (cmd, steps)
    assert steps[0][0] == "open", (cmd, steps)
    assert steps[0][1].startswith("ms-settings:privacy-"), steps
    p = parse(cmd)
    assert p.intent != "toggle_set", (cmd, p.to_dict())
    assert p.consequential is True, (cmd, p.to_dict())


# ---- 3/4 permission change gates, plans nothing blind ----
@pytest.mark.parametrize("cmd", [
    "mic permission band kara",
    "camera permission band kara",
    "microphone permission band karo",
    "location permission band kara",
])
def test_bare_permission_change_gated_no_plan(cmd):
    p = parse(cmd)
    assert p.consequential is True, (cmd, p.to_dict())
    assert p.intent != "toggle_set", (cmd, p.to_dict())
    for plan in (_plan_clause(cmd), _plan_goal(cmd)):
        steps = _steps(plan)
        assert not steps, (cmd, steps)


# ---- 5 pan compound adjusts both levels ----
def test_brightness_pan_volume_adjusts_both_levels():
    cmd = "brightness kami kara pan volume vadhav"
    got = [s for s in (_steps(_plan_goal(cmd)) or [])
           if s[0] != "wait"]
    assert got == [("brightness", "down", ""),
                   ("volume", "up", "")], (cmd, got)
    p = parse(cmd)
    assert p.consequential is False, (cmd, p.to_dict())


# ---- 6/7/8 shared object: one goal, both apps in plan ----
@pytest.mark.parametrize("cmd", [
    "chrome aur calculator kholo",
    "chrome ani calculator ughad",
    "open chrome and calculator",
])
def test_shared_object_one_goal_opens_both(cmd):
    steps = [s for s in (_steps(_plan_goal(cmd)) or [])
             if s[0] != "wait"]
    targets = " ".join(
        f"{a} {t} {x}".lower() for a, t, x in steps)
    assert "chrome" in targets, (cmd, steps)
    # Calculator's canonical launch target is "calc".
    assert "calc" in targets, (cmd, steps)
    assert len([s for s in steps if s[0] == "open"]) == 2, (
        cmd, steps)
    p = parse(cmd)
    assert p.intent == "operator_task", (cmd, p.to_dict())
    assert p.consequential is False, (cmd, p.to_dict())
