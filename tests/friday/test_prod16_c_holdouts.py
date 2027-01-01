"""Prod16-c holdouts (2026-12-31 live free-key audit).

Mocked/offline only: recorded-output replay, no real keys,
no network, zero quota. Live evidence (base 8f53a8bf,
NVIDIA lightning thinking-off via the actual adapter,
super-vl/qwen vision, OpenRouter gemma :free): planner
strict-usable 5/5 EN 5.6s / Hinglish 7.0s / Hindi-Dev
2.9s / Marathi-roman 3.7s / Marathi-Dev 2.1s model
latency, but Hinglish typed a query and read without
Enter and kept count/method tail filler, Marathi-roman
query ended method+repeated token, Marathi-Dev invented
English query (replaced) with invented-topic write label
kept; post-read replan grounded exact findings 2.9s;
classifier Indic 13/16 (play/remove imperatives missed);
repair exact proposed 2.8s despite off hunk counts;
escalation LaTeX verify 1.0 in 6.4s; vision super-vl
and qwen both 503 content-safety, honest None, no
guessed click; OpenRouter :free 1x429 stopped. Cold
first goal 10-15s compile on shared VM, warmup race no
worse than cold alone (heartbeat lease held), warm
replan of same goal ~0.1s. Fixes general; unseen
wordings below.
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


def _research(browser, query, filename, label,
              submit=True):
    steps = [
        {"action": "open", "target": browser, "text": "",
         "expect": "browser open"},
        {"action": "type", "target": "search box",
         "text": query, "expect": "query typed"},
    ]
    if submit:
        steps.append(
            {"action": "key", "target": "enter", "text": "",
             "expect": "results loaded"})
    steps += [
        {"action": "read", "target": "results", "text": "",
         "expect": "tips visible"},
        {"action": "write_file", "target": filename,
         "text": label, "expect": "file saved"},
    ]
    return steps


def _typed(plan):
    return [s.text for s in plan.steps
            if s.action == "type"][0]


# ---- (1) unsubmitted search gains Enter ---------------------

def test_type_then_read_inserts_enter():
    goal = ("chrome kholo, sardi mein kamre ki khidki par "
            "nami jamne rokne ke teen tareeke dhundho aur "
            "summary khidki-nami.md mein save karo")
    plan = _plan(goal, _steps_json(_research(
        "chrome",
        "sardi mein kamre ki khidki par nami jamne rokne "
        "ke teen tareeke",
        "khidki-nami.md", "khidki nami", submit=False)))
    assert plan.source == _MODEL, plan.rationale
    actions = [s.action for s in plan.steps]
    assert actions == ["open", "type", "key", "read",
                       "write_file"], actions
    assert plan.steps[2].target == "enter"


def test_type_click_read_not_double_submitted():
    goal = ("open brave, compare ways to dry wet shoes "
            "fast and save a summary to shoes.md")
    steps = _research("brave", "dry wet shoes fast",
                      "shoes.md", "shoes", submit=False)
    steps.insert(2, {"action": "click",
                     "target": "Search", "text": "",
                     "expect": "results loaded"})
    plan = _plan(goal, _steps_json(steps))
    assert plan.source == _MODEL, plan.rationale
    assert [s.action for s in plan.steps].count("key") == 0


# ---- (2) count/method tail filler + duplicate tail ----------

def test_hinglish_count_method_tail_stripped():
    goal = ("chrome kholo, baarish mein cycle ki chain par "
            "jung rokne ke teen tareeke dhundho aur summary "
            "chain-jung.md mein save karo")
    plan = _plan(goal, _steps_json(_research(
        "chrome",
        "baarish cycle chain jung rokne teen tareeke",
        "chain-jung.md", "chain jung")))
    assert plan.source == _MODEL, plan.rationale
    assert _typed(plan) == "baarish cycle chain jung rokne"


def test_marathi_method_duplicate_tail_stripped():
    goal = ("firefox ughad, pavsalyat anganat chikhal hou "
            "naye mhanun teen upay shodha ani summary "
            "angan-chikhal.md madhe jatan kara")
    plan = _plan(goal, _steps_json(_research(
        "firefox", "pavsalyat anganat chikhal upay angan",
        "angan-chikhal.md", "angan chikhal")))
    assert plan.source == _MODEL, plan.rationale
    assert _typed(plan) == "pavsalyat anganat chikhal"


def test_method_topic_query_kept():
    goal = ("open brave, search ways of seeing art "
            "history and save notes to art.md")
    plan = _plan(goal, _steps_json(_research(
        "brave", "ways of seeing art history",
        "art.md", "art")))
    assert plan.source == _MODEL, plan.rationale
    assert _typed(plan) == "ways of seeing art history"


# ---- (3) cross-script invented label rescued ----------------

def test_marathi_dev_invented_label_rescued():
    goal = ("फायरफॉक्स उघडा, हिवाळ्यात झाडांची पाने गळू "
            "नयेत म्हणून तीन उपाय शोधा आणि सारांश "
            "zhad-pane.md मध्ये जतन करा")
    plan = _plan(goal, _steps_json(_research(
        "firefox", "three ways to extract tree names browser",
        "zhad-pane.md",
        "three ways to extract tree names")))
    assert plan.source == _MODEL, plan.rationale
    assert "झाडांची" in _typed(plan)
    label = plan.steps[-1].text
    assert "extract" not in label
    assert label == "zhad pane"


def test_marathi_dev_topic_label_kept():
    goal = ("फायरफॉक्स उघडा, हिवाळ्यात झाडांची पाने गळू "
            "नयेत म्हणून तीन उपाय शोधा आणि सारांश "
            "zhad-pane.md मध्ये जतन करा")
    plan = _plan(goal, _steps_json(_research(
        "firefox", "three ways to extract tree names browser",
        "zhad-pane.md", "झाडांची पाने")))
    assert plan.source == _MODEL, plan.rationale
    assert plan.steps[-1].text == "झाडांची पाने"


# ---- (4) observed shapes strict-usable + replan -------------

def test_observed_shapes_usable():
    cases = [
        ("open brave, compare three ways to stop bathroom "
         "mirror fogging after hot showers and save a "
         "summary to mirror-fog.md",
         "brave", "stop bathroom mirror fogging",
         "mirror-fog.md", "mirror"),
        ("क्रोम खोलो, बरसात में छत की टंकी का पानी साफ "
         "रखने के तीन उपाय खोजो और सारांश tanki-paani.md "
         "में सहेजो",
         "chrome", "बरसात में छत की टंकी का पानी साफ उपाय",
         "tanki-paani.md", "टंकी"),
    ]
    for goal, browser, query, filename, topic in cases:
        plan = _plan(goal, _steps_json(_research(
            browser, query, filename, "label")))
        assert plan.source == _MODEL, plan.rationale
        assert plan.steps[-1].target == filename
        assert topic in _typed(plan)


def test_post_read_replan_grounded_replay():
    goal = ("open brave, compare three ways to stop "
            "bathroom mirror fogging and save a summary "
            "to mirror-fog.md")
    findings = (
        "Run the exhaust fan ten minutes after showering. "
        "Buff a thin shaving-foam film clear. A heated "
        "demister pad keeps glass above dew point.")
    body = ("Mirror fog: exhaust fan ten minutes; "
            "shaving-foam film buffed clear; demister pad "
            "above dew point.")
    raw = _steps_json([
        {"action": "write_file", "target": "mirror-fog.md",
         "text": body, "expect": "file saved"}])

    class _Stub:
        async def complete(self, prompt, *, privacy,
                           capability, system_prompt=None):
            assert "demister" in prompt
            return SimpleNamespace(text=raw)
    obs = SimpleNamespace(
        source="read-evidence", title="", url="",
        elements=[], text=findings, truncated=False)
    steps = GoalPlanner(
        privacy_router=_Stub()).replan_steps(goal, obs)
    assert len(steps) == 1
    assert steps[0].target == "mirror-fog.md"
    assert "demister" in steps[0].text


# ---- (5) classifier play/remove Indic imperatives -----------

def test_classifier_play_remove_indic():
    from friday.router.classifier import (
        RequestClassifier, RequestMode)
    c = RequestClassifier()
    for goal in ("gana baja do", "gaana bajao",
                 "gane vajva", "गाणं लावा", "गाना बजाओ",
                 "ही फाइल हटवा", "yeh photo hatao",
                 "जुनी फाइल काढा"):
        assert c.classify(goal).mode is RequestMode.FRIDAY, goal
    for goal in ("gana kab baja tha?",
                 "गाणं कधी लावलं होतं?",
                 "file kab hatayi thi?"):
        assert c.classify(goal).mode is RequestMode.JARVIS, goal


# ---- (6) repair exact / escalation / vision / openrouter ----

def test_repair_off_counts_exact_applies():
    from friday.repair.model_lane import _apply_diff
    src = {"pkg/price.py": (
        "def final_price(price, percent):\n"
        "    if percent < 0:\n        percent = 0\n"
        "    if percent > 90:\n        percent = 90\n"
        "    return price + price * percent / 100\n")}
    diff = (
        "--- a/pkg/price.py\n+++ b/pkg/price.py\n"
        "@@ -1,4 +1,4 @@\n"
        " def final_price(price, percent):\n"
        "     if percent < 0:\n"
        "         percent = 0\n"
        "     if percent > 90:\n"
        "         percent = 90\n"
        "-    return price + price * percent / 100\n"
        "+    return price - price * percent / 100\n")
    patched, problem = _apply_diff(src, diff)
    assert not problem, problem
    assert "price - price" in patched["pkg/price.py"]


def test_escalation_latex_paren_verify():
    from friday.escalation.core import (
        AdapterResult, EscalationRequest, verify_result)
    req = EscalationRequest(
        kind="critical_reasoning", goal="pipe",
        difficulty=80, verify_terms=["1/30", "30 minutes"])
    text = (r"Pipe A rate \(\frac{1}{12}\), pipe B rate "
            r"\(\frac{1}{20}\), net \(\frac{1}{30}\) of "
            r"the tank per minute, so filling takes "
            r"\(30 \text{ minutes}\) from empty with both "
            r"pipes open together steadily now. " * 3)
    assert verify_result(
        req, AdapterResult(status="ok", text=text)).ok
    wrong = text.replace("1}{30", "1}{25").replace(
        "30 \\text", "25 \\text")
    assert not verify_result(
        req, AdapterResult(status="ok", text=wrong)).ok


def test_vision_503_no_guessed_point():
    from PIL import Image

    from friday.perception.screen import Screenshot
    from friday.perception.vision import VisionPerception
    img = Image.new("RGB", (80, 50), (245, 245, 245))
    shot = Screenshot(
        image=img, width=80, height=50,
        pixel_hash="c" * 64, timestamp=time.time())

    class _Router:
        def get_models_for_capability(self, cap):
            return ["vision-model"]

        async def complete(self, prompt, *, capability,
                           max_tokens, temperature, image_url):
            return SimpleNamespace(text="", ok=False)
    vp = VisionPerception(model_router=_Router())
    coords = asyncio.run(
        vp.locate_element(shot, "the blue SAVE button"))
    assert coords is None
    assert vp.last_error


def test_openrouter_adapter_refuses_non_free_locally():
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
    try:
        adapter.chat(
            "google/gemma-4-26b-a4b-it",
            [{"role": "user", "content": "hi"}],
            role=Role.CLASSIFIER)
    except ValueError:
        pass
    else:
        raise AssertionError("non-free model sent")
    assert sent == []
