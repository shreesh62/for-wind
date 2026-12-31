"""Prod12-c holdouts (2026-12-31 live free-key audit defects).

Mocked/offline only: recorded-output replay, no real keys,
no network, zero quota. Live evidence (base cee82b0a,
NVIDIA lightning thinking-off + super-vl, OpenRouter :free):
planner strict-usable 3/5 before fix -- Hinglish and
Devanagari-Marathi plans closed with a stray quote before
the final brace ('...}]"}') and were rejected whole;
Marathi-roman query mistranslated to AC models (query
normalised, but the short write label still carried the
wrong topic); repair diffs dropped context-line indent
twice and the strict parser refused a correct fix;
executor post-read replan trigger was unwired (label-only
file). Classifier 4/4 served correct (1x502 transient),
Marathi answer on lightning garbled but quality checker
caught it and super-vl answered clean, escalation verify
ok, vision super-vl 503 honest, OpenRouter :free served.
Fixes are general; holdouts use unseen wordings.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from friday.brain.planner import GoalPlanner
from friday.brain.providers import PrivacyClass


def _plan(goal, raw_text, **kwargs):
    class _Stub:
        async def complete(self, prompt, *, privacy, capability,
                           system_prompt=None):
            return SimpleNamespace(text=raw_text)
    return asyncio.run(
        GoalPlanner(privacy_router=_Stub()).plan(goal, **kwargs))


def _steps_json(steps):
    return json.dumps({"rationale": "plan", "steps": steps})


_RESEARCH = [
    {"action": "open", "target": "brave", "text": "",
     "expect": "browser open"},
    {"action": "type", "target": "search box",
     "text": "balcony herbs watering schedule",
     "expect": "query typed"},
    {"action": "key", "target": "enter", "text": "",
     "expect": "results loaded"},
    {"action": "read", "target": "results", "text": "",
     "expect": "tips visible"},
    {"action": "write_file", "target": "herb-watering.md",
     "text": "herb watering", "expect": "file saved"},
]
_GOAL = ("brave kholo, balcony herbs watering tips compare "
         "karo aur summary herb-watering.md me save karo")


# ---- (1) stray quote before the closing brace -----------------

def test_stray_quote_before_final_brace_accepted():
    raw = _steps_json(_RESEARCH)[:-1] + '"}'
    plan = _plan(_GOAL, raw)
    assert plan.source == "model", plan.rationale
    assert plan.steps[-1].action == "write_file"


def test_stray_quote_with_refusal_prose_still_rejected():
    raw = _steps_json(_RESEARCH)[:-1] + '"} I cannot do this.'
    plan = _plan(_GOAL, raw)
    assert plan.source == "none", plan.rationale


def test_broken_json_without_stray_quote_still_rejected():
    raw = _steps_json(_RESEARCH)[:-12]
    plan = _plan(_GOAL, raw)
    assert plan.source == "none", plan.rationale


# ---- (2) mistranslated topic label ----------------------------

def test_mistranslated_label_replaced_with_filename_label():
    steps = [dict(s) for s in _RESEARCH]
    steps[0] = dict(steps[0], target="firefox")
    steps[1] = dict(
        steps[1],
        text="gaming laptop cooling fan comparison")
    steps[-1] = dict(steps[-1], target="summary paani-vel.md",
                     text="laptop cooling summary")
    plan = _plan(
        "firefox ughad, unhalyat ropanna paani kevha dyayche "
        "te shodha, teen upay compare kara ani summary "
        "paani-vel.md madhe jatan kara",
        _steps_json(steps))
    assert plan.source == "model", plan.rationale
    written = [s for s in plan.steps
               if s.action == "write_file"]
    assert written[0].target == "paani-vel.md"
    assert "laptop" not in written[0].text
    typed = [s for s in plan.steps if s.action == "type"]
    assert "laptop" not in typed[0].text


def test_overlapping_label_kept_after_query_fix():
    steps = [dict(s) for s in _RESEARCH]
    steps[1] = dict(
        steps[1],
        text="gaming laptop cooling fan comparison")
    steps[-1] = dict(steps[-1], text="herb watering summary")
    plan = _plan(_GOAL, _steps_json(steps))
    assert plan.source == "model", plan.rationale
    written = [s for s in plan.steps
               if s.action == "write_file"]
    assert written[0].text == "herb watering summary"


# ---- (3) repair indent-dropped context/deleted lines ----------

def test_repair_indent_dropped_context_accepted(tmp_path):
    from friday.repair.model_lane import propose_model_patch
    (tmp_path / "fare.py").write_text(
        "def fare_with_fee(price):\n"
        "    fee = price * 5\n"
        "    return price + fee\n", encoding="utf-8")
    diff = ("--- a/fare.py\n+++ b/fare.py\n"
            "@@ -1,3 +1,3 @@\n"
            " def fare_with_fee(price):\n"
            "-fee = price * 5\n"
            "+    fee = price * 0.05\n"
            " return price + fee\n")
    raw = json.dumps({"rationale": "percent", "diff": diff})

    def model_complete(messages):
        return SimpleNamespace(
            text=raw, provider="nvidia_nim",
            model="nvidia/nemotron-3.5-lightning-30b-a3b")

    outcome = propose_model_patch(
        "AssertionError: fare_with_fee(200) returned 1200, "
        "expected 210 (fare.py)",
        source_root=tmp_path, model_complete=model_complete,
        target_paths=["fare.py"])
    assert outcome.status == "proposed", outcome.detail
    patched = outcome.proposal.files["fare.py"]
    assert "fee = price * 0.05" in patched
    assert "    return price + fee" in patched


def test_repair_wrong_context_still_refused(tmp_path):
    from friday.repair.model_lane import propose_model_patch
    (tmp_path / "fare.py").write_text(
        "def fare_with_fee(price):\n"
        "    fee = price * 5\n"
        "    return price + fee\n", encoding="utf-8")
    diff = ("--- a/fare.py\n+++ b/fare.py\n"
            "@@ -1,3 +1,3 @@\n"
            " def fare_with_fee(price):\n"
            "-    fee = price * 5\n"
            "+    fee = price * 0.05\n"
            " return price + tax\n")
    raw = json.dumps({"rationale": "percent", "diff": diff})

    def model_complete(messages):
        return SimpleNamespace(
            text=raw, provider="nvidia_nim",
            model="nvidia/nemotron-3.5-lightning-30b-a3b")

    outcome = propose_model_patch(
        "AssertionError: fare_with_fee(200) wrong (fare.py)",
        source_root=tmp_path, model_complete=model_complete,
        target_paths=["fare.py"])
    assert outcome.status == "refused", outcome.detail


# ---- (4) executor post-read replan trigger --------------------

_FINDINGS = (
    "Vinegar soak removes kettle scale safely and costs "
    "almost nothing. Citric acid works faster on heavy "
    "scale but needs rinsing twice before drinking use.")


def _operator(surface):
    from friday.human import HumanOperator
    from friday.profile import Profile, ProfileGate
    return HumanOperator(
        surface, ProfileGate(Profile(
            user_name="Test", autonomy_preset="limitless")),
        pace_seconds=0, sleeper=lambda s: None)


class _Surface:
    name = "browser"

    def __init__(self):
        self.written = []
        self.saved = False

    def observe(self):
        from friday.human import Observation
        text = _FINDINGS + (" file saved" if self.saved else "")
        return Observation(
            "browser", "Search results",
            "https://example.test", (), text, source="fake")

    def write_file(self, path, content):
        self.written.append((path, content))
        self.saved = True
        return f"evidence: wrote {path}"


def _research_steps():
    from friday.human import RoutineStep
    return [
        RoutineStep("read", "results", expect="Vinegar"),
        RoutineStep("write_file", "kettle-tips.md",
                    text="kettle tips", expect="kettle-tips.md"),
    ]


def test_post_read_replan_fills_findings_body():
    from friday.human import RoutineStep
    surface = _Surface()
    calls = []

    def replan(goal, obs):
        calls.append(obs)
        return [
            RoutineStep("click", "Send", expect="sent"),
            RoutineStep(
                "write_file", "kettle-tips.md",
                text="Vinegar soak removes kettle scale "
                     "safely; citric acid works faster on "
                     "heavy scale, rinse twice.",
                expect="kettle-tips.md"),
        ]

    result = _operator(surface).run(
        "research kettle descaling and save kettle-tips.md",
        "files", _research_steps(), replan=replan)
    assert result.ok, result.detail
    assert len(calls) == 1
    assert calls[0].source == "read-evidence"
    assert "Vinegar" in calls[0].text
    assert surface.written[0][0] == "kettle-tips.md"
    assert "citric acid" in surface.written[0][1].lower()


def test_post_read_replan_label_or_wrong_target_keeps_label():
    from friday.human import RoutineStep
    for tail in (
            [RoutineStep("write_file", "kettle-tips.md",
                         text="kettle tips",
                         expect="kettle-tips.md")],
            [RoutineStep("write_file", "other.md",
                         text="Vinegar soak removes kettle "
                              "scale safely and cheaply.",
                         expect="other.md")]):
        surface = _Surface()
        result = _operator(surface).run(
            "research kettle descaling and save "
            "kettle-tips.md",
            "files", _research_steps(),
            replan=lambda goal, obs, t=tail: t)
        assert result.ok, result.detail
        assert surface.written == [
            ("kettle-tips.md", "kettle tips")]


def test_no_replan_no_trigger_label_written():
    surface = _Surface()
    result = _operator(surface).run(
        "research kettle descaling and save kettle-tips.md",
        "files", _research_steps())
    assert result.ok, result.detail
    assert surface.written == [("kettle-tips.md", "kettle tips")]


# ---- (5) planner read-evidence replan semantics ---------------

def _replan_with(findings, raw_steps):
    from friday.human.perception import Observation
    seen = {}

    class _Stub:
        async def complete(self, prompt, *, privacy, capability,
                           system_prompt=None):
            seen["prompt"] = prompt
            seen["privacy"] = privacy
            return SimpleNamespace(
                text=_steps_json(raw_steps))

    obs = Observation("browser", "results", "", (), findings,
                      source="read-evidence")
    steps = GoalPlanner(privacy_router=_Stub()).replan_steps(
        "brave kholo, kettle descaling tips compare karo aur "
        "summary kettle-tips.md me save karo",
        obs, toggle="files")
    return steps, seen


def test_read_evidence_summary_and_public_route():
    steps, seen = _replan_with(_FINDINGS, [
        {"action": "write_file", "target": "kettle-tips.md",
         "text": "Vinegar soak removes kettle scale safely; "
                 "citric acid works faster on heavy scale, "
                 "rinse twice before use.",
         "expect": "file saved"}])
    assert seen["privacy"] is PrivacyClass.PUBLIC
    assert "read findings:" in seen["prompt"]
    assert "Vinegar" in seen["prompt"]
    assert steps and steps[0].action == "write_file"
    assert "citric acid" in steps[0].text.lower()


def test_read_evidence_personal_findings_route_personal():
    steps, seen = _replan_with(
        "Your exam is on 15 March and your home address "
        "is on file with the college office records.",
        [{"action": "write_file", "target": "kettle-tips.md",
          "text": "exam notes summary for the term ahead",
          "expect": "file saved"}])
    assert seen["privacy"] is PrivacyClass.PERSONAL


def test_raw_screen_summary_carries_no_page_text():
    from friday.human.perception import Observation
    obs = Observation(
        "browser", "Inbox", "https://example.test", (),
        "private message body that must not ride along",
        source="dom")
    summary = GoalPlanner.observation_summary(obs)
    assert "private message" not in summary


# ---- (6) language quality gate on recorded garble -------------

def test_marathi_garble_caught_and_language_detected():
    from friday.conversation.answers import (
        answer_language_for, check_answer_quality)
    assert answer_language_for(
        "Marathi madhe uttar dya: zop changli ka "
        "garajachi ahe?") == "mr-roman"
    problems = check_answer_quality(
        "Marathi maadhe uttar: **नाही, मी एक भाषा मॉडल "
        "आहेत.**", "mr-roman")
    assert "identity_claim" in problems
    assert check_answer_quality(
        "Ho, changli zop garajachi ahe. Sharirala aaram "
        "milto ani man prasanna rahte.", "mr-roman") == []


# ---- (7) escalation assessment shape --------------------------

def test_escalation_assess_hard_vs_easy():
    from friday.escalation.core import EscalationRequest, assess
    hard = assess(EscalationRequest(
        kind="critical_reasoning", goal="barometer",
        difficulty=80))
    easy = assess(EscalationRequest(
        kind="general", goal="capital of France",
        difficulty=20))
    assert hard.escalate is True
    assert easy.escalate is False
