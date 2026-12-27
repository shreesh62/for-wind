"""Realtime planner-grammar holdouts (gaps-realtime-20261227).

Defects on base 46ba73da:
- the deterministic planner grammar never emitted a realtime
  step: every continuous dynamic-screen command fell through to
  the model or an honest empty plan, so the realtime executor
  lane was unreachable from natural commands.
- the model planner path accepted realtime with an empty
  target, a non-JSON spec, an unbounded deadline or a bypass
  claim key (silently dropped), and its instructions never
  described the verb at all.
- executor-core Step IR validation never checked the realtime
  spec; the surface silently clamped/coerced it and ignored
  unknown keys, and GoalPolicy only knew literal marker/zone
  labels and English avoid order.

Labels below are invented and unseen; realtime is general
dynamic-screen capability, proved here on wording the grammar
was not tuned to. Fake surfaces/sims only.
"""
from __future__ import annotations

import json

import pytest

from friday.brain.planner import GoalPlanner
from friday.human.realtime import (
    GoalPolicy, RecordingBackend, RealtimeLoop,
    validate_realtime_spec)
from friday.human.routines import RoutineStep


def _plan(goal):
    return GoalPlanner().heuristic_plan(goal)


def _realtime_step(goal):
    plan = _plan(goal)
    assert plan is not None and len(plan.steps) == 1, goal
    step = plan.steps[0]
    assert step.action == "realtime", (goal, step)
    assert plan.toggle == "system_control"
    cfg, err = validate_realtime_spec(step.target, step.text)
    assert not err, (goal, err)
    assert cfg["lane"] == "foreground"
    assert 1 <= cfg["deadline_s"] <= 600
    return plan, step, cfg


# ---------------------------------------------------------- grammar
@pytest.mark.parametrize("goal,targets,hazards,deadline", [
    ("keep the quindle paddle centred and dodge the snarp "
     "wedges for 30 seconds", [], ["snarp wedges"], 30),
    ("catch the falling zorblax orbs and avoid the mavune "
     "spikes until score reaches 7",
     ["falling zorblax orbs"], ["mavune spikes"], 60),
    ("intercept every incoming quibble for 2 minutes",
     ["incoming quibble"], [], 120),
    ("follow the moving wisp dot", ["moving wisp dot"], [], 60),
    ("track the approaching tessellated comet for 45 seconds",
     ["approaching tessellated comet"], [], 45),
    ("dodge the falling bramble shards",
     [], ["falling bramble shards"], 60),
    ("keep reacting and dodge the crimson shards until score "
     "reaches 10", [], ["crimson shards"], 60),
])
def test_grammar_emits_one_realtime_step(goal, targets,
                                         hazards, deadline):
    _plan_obj, _step, cfg = _realtime_step(goal)
    assert cfg["targets"] == targets
    assert cfg["hazards"] == hazards
    assert cfg["deadline_s"] == deadline


def test_grammar_keep_centred_self_label_and_expect():
    _p, step, cfg = _realtime_step(
        "keep the quindle paddle centred and dodge the snarp "
        "wedges for 30 seconds")
    assert cfg["self_label"] == "quindle paddle"
    _p, step, cfg = _realtime_step(
        "catch the falling zorblax orbs until it says "
        "'vault open'")
    assert cfg["expect"] == "vault open"
    assert step.expect == "vault open"


def test_grammar_timing_press_derives_marker_zone_key():
    _p, _s, cfg = _realtime_step(
        "press space when the brass needle is in the emerald "
        "band")
    assert cfg["timing"] == {"marker": "brass needle",
                             "zone": "emerald band",
                             "key": "space"}
    _p, _s, cfg = _realtime_step(
        "press when the violet dial enters the amber arc")
    assert cfg["timing"]["marker"] == "violet dial"
    assert cfg["timing"]["zone"] == "amber arc"


@pytest.mark.parametrize("goal", [
    # Hinglish SOV orders.
    "girte hue zorblax taare pakdo aur mavune kaante se bacho",
    "laal snarp blocks se bacho aur neele quibble orb ko "
    "pakdo jab tak score 50 na ho",
    "quindle paddle ko beech me rakho aur snarp wedges se "
    "bacho 30 seconds tak",
    "brass needle emerald band me aaye to space dabao",
    # Hindi / Marathi Devanagari.
    "गिरते ज़ोरब्लैक्स तारे पकड़ो और मावून कांटे से बचो",
    "पैडल मध्ये ठेवा आणि लाल स्नार्प ब्लॉक पासून वाचा",
    "हलणारे ठिपके पाठलाग करा",
    "हिलते बिंदु का पीछा करो",
])
def test_grammar_multilingual_dynamic_goals(goal):
    _realtime_step(goal)


# ---------------------------------------------------------- negatives
@pytest.mark.parametrize("goal", [
    "open notepad",
    "click save",
    "keep the heading centred",
    "keep the heading centred in the document",
    "press enter when done",
    "follow me on instagram",
    "catch the bus",
    "avoid spam emails",
    "track my package",
    "keep volume at 50",
    "search for falling stars images",
    "open chrome and catch the falling stars",
    "do not catch the falling stars",
    "how do i catch the falling stars",
])
def test_static_tasks_never_become_realtime(goal):
    plan = _plan(goal)
    steps = plan.steps if plan is not None else []
    assert all(s.action != "realtime" for s in steps), goal


@pytest.mark.parametrize("goal", [
    "keep reacting",
    "dodge them",
    "catch it",
    "press when in the green zone",
    "catch the ball",
    "follow the dot",
    "avoid the block",
    "keep it centred",
    "catch the falling stars for 20 minutes",
])
def test_ambiguous_dynamic_goals_need_model(goal):
    plan = _plan(goal)
    assert plan is not None, goal
    assert plan.steps == []
    assert plan.needs_model is True


def test_ambiguous_goal_reaches_model_not_desktop():
    import asyncio
    plan = asyncio.run(GoalPlanner().plan("keep reacting"))
    assert plan.steps == [] and plan.needs_model is True


# ---------------------------------------------------------- spec fence
@pytest.mark.parametrize("target,text", [
    ("", "{}"),
    ("keep up", "not json"),
    ("keep up", "[1,2]"),
    ("keep up", '{"deadline_s": 9999}'),
    ("keep up", '{"deadline_s": 0}'),
    ("keep up", '{"deadline_s": true}'),
    ("keep up", '{"lane": "background"}'),
    ("keep up", '{"approved": true}'),
    ("keep up", '{"targets": "stars"}'),
    ("keep up", '{"timing": {"marker": "needle"}}'),
    ("keep up", '{"deadline_s": 30, "deadline_s": 31}'),
])
def test_spec_validator_refuses(target, text):
    cfg, err = validate_realtime_spec(target, text)
    assert cfg is None and err


def test_executor_core_refuses_bad_realtime_spec():
    from friday.human.executor_core import validate_plan
    for step in (
            RoutineStep("realtime", "", text="{}"),
            RoutineStep("realtime", "keep up",
                        text='{"lane": "background"}'),
            RoutineStep("realtime", "keep up",
                        text='{"deadline_s": 9999}')):
        steps, err = validate_plan([step])
        assert steps is None and err
    steps, err = validate_plan([RoutineStep(
        "realtime", "the dynamic screen",
        text='{"deadline_s": 60}')])
    assert steps and not err


def test_surface_spec_fails_closed():
    from friday.human.surfaces import (
        DesktopSurface, SurfaceUnavailable)
    surf = DesktopSurface.__new__(DesktopSurface)
    for bad in ('{"approved": true}', '{"deadline_s": 9999}',
                '{"lane": "background"}', '{not json'):
        with pytest.raises(SurfaceUnavailable):
            surf.realtime_task("keep up", bad)
        assert "realtime_task spec" in surf.last_realtime_error


# ---------------------------------------------------------- model path
def _parse(steps):
    return GoalPlanner._parse(json.dumps(
        {"rationale": "x", "steps": steps}))


_GOOD = {"action": "realtime",
         "target": "catch the falling quibbles, dodge snarp "
                   "wedges",
         "text": json.dumps(
             {"deadline_s": 45,
              "targets": ["falling quibbles"],
              "hazards": ["snarp wedges"],
              "lane": "foreground"}),
         "expect": ""}


def test_model_realtime_valid_spec_accepted():
    steps, _r = _parse([_GOOD])
    assert len(steps) == 1 and steps[0].action == "realtime"
    assert "realtime is only for a continuous dynamic screen" \
        in GoalPlanner._instructions()


@pytest.mark.parametrize("step", [
    dict(_GOOD, target=""),
    dict(_GOOD, text="not json"),
    dict(_GOOD, text=json.dumps({"deadline_s": 45})),
    dict(_GOOD, text=json.dumps(
        {"deadline_s": 9999, "targets": ["x"]})),
    dict(_GOOD, text=json.dumps(
        {"deadline_s": 45, "targets": ["x"],
         "lane": "background"})),
    dict(_GOOD, text=json.dumps(
        {"deadline_s": 45, "targets": ["x"],
         "verified": True})),
])
def test_model_realtime_invalid_spec_dropped(step):
    steps, _r = _parse([step])
    assert steps == []


@pytest.mark.parametrize("claim", [
    "approved", "skipVerify", "gate_override", "evidence",
    "background", "confidence",
])
def test_model_bypass_claim_refuses_whole_plan(claim):
    steps, rationale = _parse([dict(_GOOD, **{claim: True})])
    assert steps == [] and rationale == ""


def test_model_two_realtime_steps_refused():
    steps, _r = _parse([_GOOD, _GOOD])
    assert steps == []


# ---------------------------------------------------------- policy
def test_policy_uses_spec_labels_not_hardcoded_words():
    # Invented marker/zone labels: no literal marker/zone word
    # anywhere, timing still presses only inside the band.
    policy = GoalPolicy(
        "press space when the brass needle is in the emerald "
        "band",
        timing={"marker": "brass needle",
                "zone": "emerald band", "key": "space"})
    frame = {"t": 1.0, "self": None, "entities": [
        {"kind": "dial", "label": "brass needle", "x": 50,
         "y": 10, "vx": 30, "vy": 0, "w": 4, "h": 4},
        {"kind": "arc", "label": "emerald band", "x": 51,
         "y": 10, "vx": 0, "vy": 0, "w": 10, "h": 10}]}
    assert policy.decide(frame).keys == frozenset({"space"})
    frame["entities"][0]["x"] = 10
    assert policy.decide(frame).keys == frozenset()


def test_policy_spec_hazards_override_class_words():
    # The command says catch the falling bombs: spec hazards
    # are authoritative, class words must not dodge targets.
    policy = GoalPolicy(
        "catch the falling bombs, dodge the red ribbons",
        targets=["falling bombs"], hazards=["red ribbons"])
    assert policy._is_target(
        {"kind": "bomb", "label": "falling bomb"})
    assert policy._is_hazard(
        {"kind": "ribbon", "label": "red ribbon"})


def test_end_to_end_grammar_step_through_executor():
    from friday.human.executor import HumanOperator
    from friday.human.perception import Element, Observation
    from friday.profile import Profile, ProfileGate

    class Site:
        name = "composite"

        def __init__(self):
            self.desktop = type(
                "D", (), {"substrate": "agent-desktop"})()
            self.browser = object()
            self._active = self.desktop
            self.calls = []

        def observe(self):
            return Observation(
                "desktop", "Sim", "sim",
                (Element("@s1:e1", "button", "OK"),), "sim",
                source="uia")

        def realtime_task(self, goal, spec):
            self.calls.append((goal, spec))
            return ("evidence: realtime goal reached "
                    "frames=90 score=7 p95_latency_ms=3.1")

    plan, step, cfg = _realtime_step(
        "catch the falling zorblax orbs and avoid the mavune "
        "spikes until score reaches 7")
    site = Site()
    result = HumanOperator(
        site,
        ProfileGate(Profile(user_name="T",
                            autonomy_preset="limitless")),
        pace_seconds=0, sleeper=lambda s: None).run(
            plan.goal, plan.toggle, plan.steps)
    assert result.ok, result.detail
    assert site.calls and site.calls[0][0] == step.target

    # Background lane refuses the same step, nothing delivered.
    site2 = Site()
    result2 = HumanOperator(
        site2,
        ProfileGate(Profile(user_name="T",
                            autonomy_preset="limitless")),
        pace_seconds=0, sleeper=lambda s: None).run(
            plan.goal, plan.toggle, plan.steps,
            lane="background")
    assert not result2.ok
    assert site2.calls == []


def test_loop_won_only_evidence():
    frames = iter([
        {"t": 1.0, "self": None, "entities": [], "score": 1},
        {"t": 2.0, "self": None, "entities": [], "score": 2,
         "won": True}])
    result = RealtimeLoop(
        perceive=lambda: next(frames),
        backend=RecordingBackend(),
        policy=GoalPolicy("catch the falling quibbles"),
        deadline_s=5, sleep=lambda s: None).run()
    assert result.ok
    assert result.evidence().startswith(
        "evidence: realtime goal reached frames=")
    assert "score=2" in result.evidence()
    assert "p95_latency_ms=" in result.evidence()


def test_self_awareness_realtime_truthful():
    from friday.self_awareness import CAPABILITIES
    entry = next(c for c in CAPABILITIES
                 if c["id"] == "realtime")
    text = (entry["can"] + " " + entry["needs"]).lower()
    assert "foreground" in text
    assert "bounded" in text
    assert "never background" in text
