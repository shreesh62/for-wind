"""Prod15-c holdouts (2026-12-31 live free-key audit).

Mocked/offline only: recorded-output replay, no real keys,
no network, zero quota. Live evidence (base f21fb67f,
NVIDIA lightning thinking-off via the actual adapter,
super-vl/qwen vision, OpenRouter gemma :free): planner
strict-usable EN 3.0s / Hinglish 2.9s / Hindi-Dev 8.5s /
Marathi-roman 2.8s / Marathi-Dev 2.6s model latency, but
Marathi queries carried purpose/count filler; post-read
replan grounded exact findings 7.6s; classifier Indic
11/12 (adjustment imperative missed); repair correct fix
refused twice (hunk omitted untouched lines); escalation
verify passed only via a plain restatement (LaTeX/word
forms uncovered); vision super-vl 503 + qwen 45s timeout
unproven, no guessed click; OpenRouter :free 1x429
stopped. Cold race: first goal 16.6s vs 4.0s cold alone
(warmup resumed mid-compile), 6.6s vs 5.2s after the
heartbeat lease. Fixes are general; unseen wordings.
"""
from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

from friday.brain.planner import GoalPlanner

_MODEL = "model"


def _plan(goal, raw_text):
    class _Stub:
        async def complete(self, prompt, *, privacy,
                           capability, system_prompt=None):
            return SimpleNamespace(text=raw_text)
    return asyncio.run(
        GoalPlanner(privacy_router=_Stub()).plan(goal))


def _steps_json(steps):
    return json.dumps({"rationale": "plan", "steps": steps})


def _research(browser, query, filename, label):
    return [
        {"action": "open", "target": browser, "text": "",
         "expect": "browser open"},
        {"action": "type", "target": "search box",
         "text": query, "expect": "query typed"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "results loaded"},
        {"action": "read", "target": "results", "text": "",
         "expect": "tips visible"},
        {"action": "write_file", "target": filename,
         "text": label, "expect": "file saved"},
    ]


def _typed(plan):
    return [s.text for s in plan.steps
            if s.action == "type"][0]


# ---- (1) observed planner shapes, strict-usable -------------

def test_observed_shapes_all_languages_usable():
    cases = [
        ("open brave, compare three ways to keep balcony "
         "herbs from overwatering in monsoon and save a "
         "summary to herb-water.md",
         "brave", "balcony herbs overwatering monsoon",
         "herb-water.md", "herb water", "herbs"),
        ("chrome kholo, barsaat mein lohe ke gate par jung "
         "rokne ke teen tareeke dhundho aur summary "
         "gate-jung.md mein save karo",
         "chrome", "barsaat lohe gate jung rokne",
         "gate-jung.md", "gate jung", "jung"),
        ("क्रोम खोलो, गर्मी में मिट्टी के घड़े का पानी ठंडा "
         "रखने के तीन उपाय खोजो और सारांश ghada-paani.md "
         "में सहेजो",
         "chrome", "मिट्टी के घड़े का पानी ठंडा रखने के उपाय",
         "ghada-paani.md", "ghada paani", "घड़े"),
    ]
    for goal, browser, query, filename, label, topic in cases:
        plan = _plan(goal, _steps_json(_research(
            browser, query, filename, label)))
        assert plan.source == _MODEL, plan.rationale
        assert plan.steps[-1].target == filename
        assert topic in _typed(plan)


def test_marathi_roman_query_purpose_filler_stripped():
    goal = ("firefox ughad, unhalyat kairi pikatana kharab "
            "hou naye mhanun teen upay shodha ani summary "
            "kairi-pik.md madhe jatan kara")
    plan = _plan(goal, _steps_json(_research(
        "firefox", "kairi pikatana kharab upay summary",
        "kairi-pik.md", "kairi pik")))
    assert plan.source == _MODEL, plan.rationale
    assert _typed(plan) == "kairi pikatana kharab upay"


def test_marathi_dev_query_count_purpose_stripped():
    goal = ("फायरफॉक्स उघडा, उन्हाळ्यात आंबे पिकताना खराब "
            "होऊ नयेत म्हणून तीन उपाय शोधा आणि सारांश "
            "ambe-pik.md मध्ये जतन करा")
    plan = _plan(goal, _steps_json(_research(
        "firefox", "तीन तरीके आंबे पिकताना खराब होऊ नये",
        "ambe-pik.md", "ambe pik")))
    assert plan.source == _MODEL, plan.rationale
    typed = _typed(plan)
    assert "आंबे" in typed and "पिकताना" in typed
    assert "तीन" not in typed and "नये" not in typed


def test_summary_topic_query_kept():
    goal = ("open brave, search summary writing techniques "
            "and save notes to writing.md")
    plan = _plan(goal, _steps_json(_research(
        "brave", "summary writing techniques",
        "writing.md", "writing")))
    assert plan.source == _MODEL, plan.rationale
    assert _typed(plan) == "summary writing techniques"


def test_post_read_replan_grounded_replay():
    goal = ("open brave, compare three ways to keep balcony "
            "herbs from overwatering in monsoon and save a "
            "summary to herb-water.md")
    findings = (
        "Finding one: raise pots on feet so drainage holes "
        "stay clear. Finding two: empty saucers within an "
        "hour after rain. Finding three: use a gritty mix "
        "with perlite for herbs.")
    body = ("Balcony herb monsoon care: raise pots on feet "
            "for drainage; empty saucers within an hour "
            "after rain; use gritty mix with perlite.")
    raw = _steps_json([
        {"action": "write_file", "target": "herb-water.md",
         "text": body, "expect": "file saved"}])

    class _Stub:
        async def complete(self, prompt, *, privacy,
                           capability, system_prompt=None):
            assert "perlite" in prompt
            return SimpleNamespace(text=raw)
    obs = SimpleNamespace(
        source="read-evidence", title="", url="",
        elements=[], text=findings, truncated=False)
    steps = GoalPlanner(
        privacy_router=_Stub()).replan_steps(goal, obs)
    assert len(steps) == 1
    assert steps[0].target == "herb-water.md"
    assert "perlite" in steps[0].text
    assert "saucers" in steps[0].text


# ---- (2) warmup foreground lease ----------------------------

def test_lease_honoured_past_quiet_cap(monkeypatch):
    from friday import warmup
    monkeypatch.setattr(
        warmup, "_FOREGROUND_MAX_YIELD_S", 0.05)
    warmup._foreground_lease_until = 0.0
    warmup.note_foreground_activity(lease_s=0.35)
    start = time.monotonic()
    warmup._yield_to_foreground(time.sleep)
    assert time.monotonic() - start >= 0.3


def test_plain_note_yield_still_bounded(monkeypatch):
    from friday import warmup
    monkeypatch.setattr(
        warmup, "_FOREGROUND_MAX_YIELD_S", 0.05)
    warmup._foreground_lease_until = 0.0
    warmup.note_foreground_activity()
    start = time.monotonic()
    warmup._yield_to_foreground(
        lambda s: (time.sleep(0.01),
                   warmup.note_foreground_activity()))
    assert time.monotonic() - start < 1.0


def test_heartbeat_lease_and_warmup_self_exempt():
    from friday import warmup
    warmup._foreground_lease_until = 0.0
    with warmup.foreground_lease(max_s=2.0, interval_s=0.05):
        assert warmup._foreground_lease_until \
            > time.monotonic()
    warmup._foreground_lease_until = 0.0
    warmup._in_warmup.active = True
    try:
        with warmup.foreground_lease():
            pass
    finally:
        warmup._in_warmup.active = False
    assert warmup._foreground_lease_until == 0.0


def test_planner_plan_takes_lease(monkeypatch):
    from friday import warmup
    taken = []

    class _Lease:
        def __enter__(self):
            taken.append(1)
            return self

        def __exit__(self, *exc):
            return False
    monkeypatch.setattr(
        warmup, "foreground_lease", lambda: _Lease())
    goal = ("open brave, compare ways to stop window "
            "condensation and save a summary to window.md")
    plan = _plan(goal, _steps_json(_research(
        "brave", "window condensation", "window.md",
        "window")))
    assert plan.source == _MODEL, plan.rationale
    assert taken


# ---- (3) classifier adjustment imperatives ------------------

def test_classifier_adjustment_indic():
    from friday.router.classifier import (
        RequestClassifier, RequestMode)
    c = RequestClassifier()
    for goal in ("volume kami kara", "awaz ghatao",
                 "brightness badhao", "आवाज कमी करा",
                 "व्हॉल्यूम वाढवा", "screen ujala karo"):
        assert c.classify(goal).mode is RequestMode.FRIDAY, goal
    for goal in ("volume kami ka aahe?",
                 "awaz kami kyun hai?",
                 "आवाज कमी का आहे?"):
        assert c.classify(goal).mode is RequestMode.JARVIS, goal


# ---- (4) repair omitted untouched lines ---------------------

_CLAMP_SRC = {"pkg/clampmod.py": (
    "def clamp(value, low, high):\n"
    "    if value < low:\n"
    "        return low\n"
    "    if value > high:\n"
    "        return low\n"
    "    return value\n")}


def test_repair_omitted_untouched_lines_applies():
    from friday.repair.model_lane import _apply_diff
    diff = (
        "--- a/pkg/clampmod.py\n+++ b/pkg/clampmod.py\n"
        "@@ -1,4 +1,4 @@\n"
        " def clamp(value, low, high):\n"
        "-    if value > high:\n"
        "-        return low\n"
        "+    if value > high:\n"
        "+        return high\n"
        "     return value\n")
    patched, problem = _apply_diff(_CLAMP_SRC, diff)
    assert not problem, problem
    assert "return high" in patched["pkg/clampmod.py"]
    assert "if value < low:" in patched["pkg/clampmod.py"]


def test_repair_wrong_start_unique_old_side_applies():
    from friday.repair.model_lane import _apply_diff
    diff = (
        "--- a/pkg/clampmod.py\n+++ b/pkg/clampmod.py\n"
        "@@ -1,3 +1,3 @@\n"
        "     if value > high:\n"
        "-        return low\n"
        "+        return high\n"
        "     return value\n")
    patched, problem = _apply_diff(_CLAMP_SRC, diff)
    assert not problem, problem
    assert "return high" in patched["pkg/clampmod.py"]


def test_repair_ambiguous_suffix_refused():
    from friday.repair.model_lane import _apply_diff
    src = {"pkg/m.py": (
        "def f():\n    a = 1\n    return low\n"
        "    b = 2\n    return low\n")}
    diff = (
        "--- a/pkg/m.py\n+++ b/pkg/m.py\n"
        "@@ -1,2 +1,2 @@\n"
        " def f():\n"
        "-    return low\n"
        "+    return high\n")
    patched, problem = _apply_diff(src, diff)
    assert patched is None and problem


# ---- (5) escalation LaTeX / compound word forms -------------

def _verify(text):
    from friday.escalation.core import (
        AdapterResult, EscalationRequest, verify_result)
    req = EscalationRequest(
        kind="critical_reasoning", goal="pipe",
        difficulty=80, verify_terms=["1/24", "24 hours"])
    return verify_result(
        req, AdapterResult(status="ok", text=text))


def test_verify_latex_forms_covered():
    text = (r"Net rate $\frac{1}{24}$ of the tank per "
            r"hour, so it fills in $24 \text{ hours}$ from "
            r"empty with both pipes open together now. " * 4)
    assert _verify(text).ok
    text = (r"Net rate \dfrac{1}{24} and time 24\,hours "
            r"with both pipes open together filling the "
            r"empty tank steadily now today here. " * 4)
    assert _verify(text).ok


def test_verify_compound_word_forms_covered():
    text = ("Net rate one twenty-fourth of the tank per "
            "hour, fills in twenty-four hours from empty "
            "with both pipes open together now today. " * 4)
    assert _verify(text).ok


def test_verify_latex_negated_or_wrong_fails():
    text = (r"The rate is not $\frac{1}{24}$ and not "
            r"$24 \text{ hours}$; something else happens "
            r"with these pipes entirely instead here. " * 4)
    assert not _verify(text).ok
    text = ("Net rate one twenty-fifth of the tank per "
            "hour, fills in twenty-five hours from empty "
            "with both pipes open together now today. " * 4)
    assert not _verify(text).ok


# ---- (6) vision / openrouter honest refusal shapes ----------

def test_vision_failed_response_no_guessed_point():
    from PIL import Image

    from friday.perception.screen import Screenshot
    from friday.perception.vision import VisionPerception
    img = Image.new("RGB", (80, 50), (245, 245, 245))
    shot = Screenshot(
        image=img, width=80, height=50,
        pixel_hash="a" * 64, timestamp=time.time())

    class _Router:
        def get_models_for_capability(self, cap):
            return ["vision-model"]

        async def complete(self, prompt, *, capability,
                           max_tokens, temperature, image_url):
            return SimpleNamespace(text="", ok=False)
    vp = VisionPerception(model_router=_Router())
    coords = asyncio.run(
        vp.locate_element(shot, "the blue button"))
    assert coords is None
    assert vp.last_error


def test_openrouter_adapter_refuses_locally():
    from friday.router.adapter import OpenAIAdapter
    from friday.router.providers import SEED_PROVIDERS, Role
    orp = next(p for p in SEED_PROVIDERS
               if p.id == "openrouter")
    sent = []

    def handler(*args):
        sent.append(args)
        raise AssertionError("transport must not run")
    adapter = OpenAIAdapter(
        orp, orp.base_url, handler,
        headers_fn=lambda: {"Authorization": "Bearer fake"})
    for model in ("nvidia/nemotron-3.5-lightning:free",
                  "google/gemma-4-26b-a4b-it"):
        try:
            adapter.chat(
                model,
                [{"role": "user", "content": "hi"}],
                role=Role.CLASSIFIER)
        except ValueError:
            pass
        else:
            raise AssertionError(model)
    assert sent == []
