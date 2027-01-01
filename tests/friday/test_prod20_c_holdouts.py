"""Prod20-c holdouts (2027-01-01 live free-key audit).

Mocked/offline only: recorded-output replay, no real keys,
no network, zero quota. Live evidence (base 604be0d9,
NVIDIA lightning thinking-off via the actual adapter,
super-vl/qwen vision, OpenRouter gemma :free): planner
strict-usable 5/5 EN 11.1s incl cold compile (model
4.9s) / Hinglish 2.8s / Hindi-Dev 2.1s / Marathi-roman
6.8s / Marathi-Dev 3.1s; extra Marathi-roman kanda goal
declined whole (model wrote notes.md, the prompt example
filename, for goal-named kanda-pavus.md), Marathi-Dev
twin usable 3.7s; post-fix Marathi-roman recheck usable
5.0s. Post-read replan grounded exact findings 4.3s;
repair exact >= boundary first try 1.7s; escalation
verify 1/30 in 12.3s; vision super-vl and qwen both
503, honest None, no guessed click; OpenRouter :free
1x429 stopped. NVIDIA 11 chat + 2 vision, OpenRouter 1.
Cold first goal 26.3s / warmup race 12.9s / warm repeat
0.01s under load ~9-11, full warmup warmed=77 in 30.0s.
Classifier Indic probe 43/44, English leading imperatives
(mute/restart/print) routed JARVIS. Fixes general;
unseen wordings below.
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


# ---- (1) generic placeholder write target after research --

def test_generic_placeholder_retargets_after_research():
    goal = ("firefox ughad, pavsalyat limbu kujnyapasun "
            "vachavnyache teen upay shodha ani summary "
            "limbu-pavus.md madhe jatan kara")
    for target in ("notes.md", "summary.md", "output.md",
                   "summary-notes.md"):
        plan = _plan(goal, _steps_json(_research(
            "firefox", "lemon storage monsoon rot",
            target, "limbu pavus")))
        assert plan.source == _MODEL, (target, plan.rationale)
        assert plan.steps[-1].target == "limbu-pavus.md"


def test_generic_placeholder_without_research_declines():
    goal = ("search for lemon storage and save the steps "
            "to limbu-pavus.md")
    plan = _plan(goal, _steps_json([
        {"action": "open", "target": "chrome", "text": "",
         "expect": "browser open"},
        {"action": "write_file", "target": "notes.md",
         "text": "steps", "expect": "file saved"}]))
    assert plan.source == "none" and plan.steps == []


def test_specific_wrong_file_after_research_declines():
    goal = ("firefox ughad, pavsalyat limbu kujnyapasun "
            "vachavnyache teen upay shodha ani summary "
            "limbu-pavus.md madhe jatan kara")
    plan = _plan(goal, _steps_json(_research(
        "firefox", "lemon storage monsoon rot",
        "citrus-guide.md", "citrus guide")))
    assert plan.source == "none" and plan.steps == []


def test_prompt_example_is_placeholder_not_a_filename():
    instructions = GoalPlanner._instructions()
    assert "<filename named in the goal>" in instructions
    assert '"target": "notes.md"' not in instructions
    # A model copying the placeholder verbatim is repaired
    # to the goal-named file, never declined as wrong-file.
    goal = ("chrome kholo, garmi mein dahi kharab hone se "
            "bachane ke teen tareeke dhundho aur summary "
            "dahi-garmi.md mein save karo")
    plan = _plan(goal, _steps_json(_research(
        "chrome", "dahi garmi kharab bachaye",
        "<filename named in the goal>", "dahi garmi")))
    assert plan.source == _MODEL, plan.rationale
    assert plan.steps[-1].target == "dahi-garmi.md"


def test_observed_live_shapes_usable():
    cases = [
        ("open brave, compare three ways to keep coriander "
         "leaves fresh longer and save a summary to "
         "coriander-fresh.md", "brave",
         "ways to keep coriander leaves fresh longer",
         "coriander-fresh.md", "coriander"),
        ("chrome kholo, garmi mein dahi jaldi kharab hone "
         "se bachane ke teen tareeke dhundho aur summary "
         "dahi-garmi.md mein save karo", "chrome",
         "dahi garmi mein kharab hone se kaise bachaye",
         "dahi-garmi.md", "dahi"),
        ("क्रोम खोलो, बारिश में जूते गीले होने से बचाने के "
         "तीन उपाय खोजो और सारांश joote-baarish.md में सहेजो",
         "chrome", "बारिश में जूते गीले होने से बचाने के उपाय",
         "joote-baarish.md", "जूते"),
        ("firefox ughad, pavsalyat kanda kujnyapasun "
         "vachavnyache teen upay shodha ani summary "
         "kanda-pavus.md madhe jatan kara", "firefox",
         "pavsalyat kanda kujnyapasun vachavnyache upay",
         "kanda-pavus.md", "kanda"),
    ]
    for goal, browser, query, filename, topic in cases:
        plan = _plan(goal, _steps_json(_research(
            browser, query, filename, "label")))
        assert plan.source == _MODEL, plan.rationale
        assert plan.steps[-1].target == filename
        typed = [s.text for s in plan.steps
                 if s.action == "type"][0]
        assert topic in typed


# ---- (2) classifier leading imperatives -------------------

def test_classifier_leading_imperatives():
    from friday.router.classifier import (
        RequestClassifier, RequestMode)
    c = RequestClassifier()
    for goal in ("mute the microphone",
                 "please restart the laptop",
                 "print this document", "lock the screen",
                 "rotate the photo", "compress this folder",
                 "refresh the page", "enable dark mode",
                 "hide the taskbar", "eject the drive"):
        assert c.classify(goal).mode is RequestMode.FRIDAY, goal
    for goal in ("how do I mute the microphone",
                 "restart kaise karein", "mute kasa karu",
                 "print kasa kadhu", "lock kaise karna hai",
                 "the restart button is broken",
                 "show me a poem",
                 "screenshot kasa ghyaycha",
                 "आवाज़ कितनी है", "उद्या पाऊस पडेल का"):
        assert c.classify(goal).mode is RequestMode.JARVIS, goal
    for goal in ("mic band kara", "mic band karo",
                 "माइक बंद करा", "माइक बंद करो",
                 "download thambav", "डाउनलोड रोको"):
        assert c.classify(goal).mode is RequestMode.FRIDAY, goal


# ---- (3) warmup lease covers the cold-compile burst -------

def test_warmup_lease_covers_cold_burst():
    from friday import warmup
    # Measured cold first goal 26.3s under load; the lease
    # heartbeat must not expire mid-burst and let warmup
    # resume competing, yet stays bounded for soak.
    assert warmup.foreground_lease()._max_s >= 30.0
    assert warmup._FOREGROUND_LEASE_MAX_S >= \
        warmup.foreground_lease()._max_s
    assert warmup._FOREGROUND_LEASE_MAX_S <= 120.0


# ---- (4) replan / repair / escalation / vision replay -----

def test_post_read_replan_grounded_replay():
    goal = ("open brave, compare three ways to keep "
            "coriander leaves fresh longer and save a "
            "summary to coriander-fresh.md")
    findings = (
        "Wrap coriander in a damp paper towel inside a "
        "sealed container in the fridge. Stand stems in a "
        "glass of water with a loose bag over the leaves. "
        "Freeze chopped leaves in ice cubes with water.")
    raw = _steps_json([
        {"action": "write_file",
         "target": "coriander-fresh.md",
         "text": findings, "expect": "file saved"}])

    class _Stub:
        async def complete(self, prompt, *, privacy,
                           capability, system_prompt=None):
            assert "damp paper towel" in prompt
            return SimpleNamespace(text=raw)
    obs = SimpleNamespace(
        source="read-evidence", title="", url="",
        elements=[], text=findings, truncated=False)
    steps = GoalPlanner(
        privacy_router=_Stub()).replan_steps(goal, obs)
    assert len(steps) == 1
    assert steps[0].target == "coriander-fresh.md"
    assert "ice cubes" in steps[0].text


def test_repair_exact_boundary_replay(tmp_path):
    from friday.repair.model_lane import propose_model_patch
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "shipping.py").write_text(
        "def shipping(weight):\n"
        "    if weight > 5:\n"
        "        return 80\n"
        "    return 40\n", encoding="utf-8")
    diff = ("--- a/pkg/shipping.py\n"
            "+++ b/pkg/shipping.py\n"
            "@@ -1,4 +1,4 @@\n"
            " def shipping(weight):\n"
            "-    if weight > 5:\n"
            "+    if weight >= 5:\n"
            "         return 80\n"
            "     return 40\n")
    reply = json.dumps({"rationale": "fix", "diff": diff})
    outcome = propose_model_patch(
        "AssertionError: shipping(5) == 40, expected 80 "
        "in pkg/shipping.py",
        source_root=tmp_path,
        model_complete=lambda messages: SimpleNamespace(
            ok=True, text=reply, provider="nvidia",
            model="nvidia/nemotron-3.5-lightning-30b-a3b",
            error=""),
        target_paths=["pkg/shipping.py"])
    assert outcome.status == "proposed", outcome.detail
    patched = outcome.proposal.files["pkg/shipping.py"]
    assert ">= 5" in patched and "return 40" in patched


def test_escalation_fraction_verify():
    from friday.escalation.core import (
        AdapterResult, EscalationRequest, verify_result)
    req = EscalationRequest(
        kind="critical_reasoning", goal="tank pipe",
        difficulty=80, verify_terms=["1/30", "30 minutes"])
    text = ("Net rate is 1/12 - 1/20 = 1/30 of the tank "
            "per minute, so filling takes 30 minutes "
            "from empty with both pipes open. " * 3)
    assert verify_result(
        req, AdapterResult(status="ok", text=text)).ok
    wrong = text.replace("1/30", "1/8").replace(
        "30 minutes", "8 minutes")
    assert not verify_result(
        req, AdapterResult(status="ok", text=wrong)).ok


def test_vision_503_no_guessed_point():
    from PIL import Image

    from friday.perception.screen import Screenshot
    from friday.perception.vision import VisionPerception
    img = Image.new("RGB", (800, 500), (245, 245, 245))
    shot = Screenshot(
        image=img, width=800, height=500,
        pixel_hash="f" * 64, timestamp=time.time())

    class _Router:
        def get_models_for_capability(self, cap):
            return ["vision-model"]

        async def complete(self, prompt, *, capability,
                           max_tokens, temperature, image_url):
            return SimpleNamespace(text="", ok=False,
                                   status=503)
    vp = VisionPerception(model_router=_Router())
    coords = asyncio.run(
        vp.locate_element(shot, "the blue SAVE button"))
    assert coords is None
    assert vp.last_error
