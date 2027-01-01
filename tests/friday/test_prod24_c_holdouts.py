"""Prod24-c holdouts (2027-01-02 live free-key audit).

Mocked/offline only: recorded-output replay, no real keys,
no network, zero quota. Live evidence (base 6f5a8d16,
NVIDIA lightning thinking-off via the actual OpenAIAdapter
payload/parse path with a surrogate-header transport,
super-vl vision, OpenRouter gemma :free): planner
strict-usable 5/5 EN total 6.8s (model 2.9s, process-cold)
warm repeat 2.3s (model 2.2s) / Hinglish 3.1s (2.5s) /
Hindi-Dev 4.6s (4.5s) / Marathi-roman 6.6s (6.6s, typed
into address bar, accepted routine shape) / Marathi-Dev
3.3s (3.3s); post-read replan grounded exact findings
2.1s, no research repeat; repair exact first try 1.6s
(shipping >=500 boundary, both sides executed);
escalation verify 1/12 + 12 score 1.0 in 5.8s; vision
super-vl 503 in 0.6s, honest None, no guessed click;
OpenRouter :free exactly 1 attempt, 429 upstream
rate-limited, stopped. NVIDIA 10 chat (9 lightning +
1 vision), OpenRouter 1. Defect fixed generally: vision
failure classification read every non-string status as
failure, so an adapter-shaped success (ok=True,
status=200) was discarded as "truncated/failed", and a
503 outage was labelled truncation instead of naming
the provider status.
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
              type_target="search box"):
    return [
        {"action": "open", "target": browser, "text": "",
         "expect": "browser open"},
        {"action": "type", "target": type_target,
         "text": query, "expect": "query typed"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "results loaded"},
        {"action": "read", "target": "results", "text": "",
         "expect": "tips visible"},
        {"action": "write_file", "target": filename,
         "text": label, "expect": "file saved"},
    ]


# ---- (1) observed live shapes, unseen topics --------------

def test_observed_live_shapes_usable():
    cases = [
        ("open brave, compare three ways to keep mushrooms "
         "fresh longer and save a summary to "
         "mushroom-fresh.md", "brave",
         "keep mushrooms fresh longer",
         "mushroom-fresh.md", "mushroom", "search box"),
        ("chrome kholo, kheera taaza rakhne ke teen "
         "tareeke dhundho aur summary kheera-taaza.md "
         "mein save karo", "chrome",
         "kheera taaza tareeke",
         "kheera-taaza.md", "kheera", "search box"),
        ("फ़ायरफ़ॉक्स खोलो, टमाटर ताज़ा रखने के तीन उपाय "
         "खोजो और सारांश tamatar-taaza.md में सहेजो",
         "firefox", "टमाटर ताज़ा रखने के उपाय",
         "tamatar-taaza.md", "टमाटर", "search box"),
        # Live Marathi-roman typed into the address bar:
        # an accepted routine shape, query still grounded.
        ("firefox ughad, bhendi taaji thevnyache teen "
         "upay shodha ani summary bhendi-taaji.md "
         "madhe jatan kara", "firefox",
         "bhendi taaji thevnyache",
         "bhendi-taaji.md", "bhendi", "address bar"),
        ("क्रोम उघडा, कोबी ताजी ठेवण्याचे तीन उपाय "
         "शोधा आणि सारांश kobi-taaji.md मध्ये जतन करा",
         "chrome", "कोबी ताजी ठेवण्याचे",
         "kobi-taaji.md", "कोबी", "search box"),
    ]
    for goal, browser, query, filename, topic, target in cases:
        plan = _plan(goal, _steps_json(_research(
            browser, query, filename, "label", target)))
        assert plan.source == _MODEL, plan.rationale
        assert plan.steps[-1].target == filename
        typed = [s.text for s in plan.steps
                 if s.action == "type"][0]
        assert topic in typed
        assert "recipe" not in typed


# ---- (2) replan / repair / escalation replay --------------

def test_post_read_replan_grounded_replay():
    goal = ("open brave, compare three ways to keep "
            "mushrooms fresh longer and save a summary to "
            "mushroom-fresh.md")
    findings = (
        "Store mushrooms in a paper bag in the fridge so "
        "moisture escapes. Keep mushrooms unwashed until "
        "cooking; brush dirt off dry. Saute and freeze "
        "mushrooms in a sealed container for long storage.")
    raw = _steps_json([
        {"action": "write_file",
         "target": "mushroom-fresh.md",
         "text": findings, "expect": "file saved"}])

    class _Stub:
        async def complete(self, prompt, *, privacy,
                           capability, system_prompt=None):
            assert "paper bag" in prompt
            return SimpleNamespace(text=raw)
    obs = SimpleNamespace(
        source="read-evidence", title="", url="",
        elements=[], text=findings, truncated=False)
    steps = GoalPlanner(
        privacy_router=_Stub()).replan_steps(goal, obs)
    assert len(steps) == 1
    assert steps[0].action == "write_file"
    assert steps[0].target == "mushroom-fresh.md"
    assert "unwashed" in steps[0].text
    assert "freeze" in steps[0].text


def test_repair_exact_boundary_replay(tmp_path):
    from friday.repair.model_lane import propose_model_patch
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "shipping.py").write_text(
        "def shipping(total):\n"
        "    if total > 500:\n"
        "        return 0\n"
        "    return 49\n", encoding="utf-8")
    diff = ("--- a/pkg/shipping.py\n"
            "+++ b/pkg/shipping.py\n"
            "@@ -1,4 +1,4 @@\n"
            " def shipping(total):\n"
            "-    if total > 500:\n"
            "+    if total >= 500:\n"
            "         return 0\n"
            "     return 49\n")
    reply = json.dumps({"rationale": "fix", "diff": diff})
    outcome = propose_model_patch(
        "AssertionError: shipping(500) == 49, expected 0 "
        "in pkg/shipping.py",
        source_root=tmp_path,
        model_complete=lambda messages: SimpleNamespace(
            ok=True, text=reply, provider="nvidia",
            model="nvidia/nemotron-3.5-lightning-30b-a3b",
            error=""),
        target_paths=["pkg/shipping.py"])
    assert outcome.status == "proposed", outcome.detail
    patched = outcome.proposal.files["pkg/shipping.py"]
    ns = {}
    exec(patched, ns)
    assert ns["shipping"](499) == 49
    assert ns["shipping"](500) == 0
    assert ns["shipping"](501) == 0


def test_escalation_fraction_verify():
    from friday.escalation.core import (
        AdapterResult, EscalationRequest, verify_result)
    req = EscalationRequest(
        kind="critical_reasoning", goal="tank pipes",
        difficulty=80, verify_terms=["1/12", "12"])
    text = ("Pipe A fills 1/20 and pipe B 1/30 of the "
            "tank per minute; together 1/20 + 1/30 = 1/12 "
            "of the tank per minute, so filling from empty "
            "takes 12 minutes with both pipes open. " * 3)
    assert verify_result(
        req, AdapterResult(status="ok", text=text)).ok
    wrong = text.replace("1/12", "1/10").replace(
        "12 minutes", "10 minutes")
    assert not verify_result(
        req, AdapterResult(status="ok", text=wrong)).ok


# ---- (3) vision numeric-status classification -------------

def _shot():
    from PIL import Image, ImageDraw

    from friday.perception.screen import Screenshot
    img = Image.new("RGB", (800, 500), (245, 245, 245))
    draw = ImageDraw.Draw(img)
    draw.rectangle([560, 400, 720, 460], fill=(30, 90, 220))
    draw.text((600, 422), "SAVE", fill=(255, 255, 255))
    return Screenshot(image=img, width=800, height=500,
                      pixel_hash="d" * 64,
                      timestamp=time.time())


def _vision(response):
    from friday.perception.vision import VisionPerception

    class _Router:
        def get_models_for_capability(self, cap):
            return ["vision-model"]

        async def complete(self, prompt, *, capability,
                           max_tokens, temperature, image_url):
            return response
    return VisionPerception(model_router=_Router())


def test_vision_adapter_shaped_success_grounds():
    # Adapter ChatResult shape: ok=True beside numeric
    # HTTP 200 is success, not truncation.  Discarding it
    # would make vision grounding impossible on that
    # wiring even when the provider answers.
    vp = _vision(SimpleNamespace(
        text="x=0.80 y=0.86", ok=True, status=200))
    coords = asyncio.run(
        vp.locate_element(_shot(), "the blue SAVE button"))
    assert coords == (0.80, 0.86)
    assert vp.last_error == ""


def test_vision_503_names_status_no_guessed_point():
    vp = _vision(SimpleNamespace(
        text="", ok=False, status=503))
    coords = asyncio.run(
        vp.locate_element(_shot(), "the blue SAVE button"))
    assert coords is None
    assert "503" in vp.last_error
    assert "truncated" not in vp.last_error


def test_vision_failure_shapes_still_fail_closed():
    from friday.perception.vision import _response_failed
    for response in (
            SimpleNamespace(text="x=0.8 y=0.86", ok=True,
                            status=404),
            SimpleNamespace(text="x=0.8 y=0.86", ok=True,
                            status=200,
                            error_kind="rate_limit"),
            SimpleNamespace(text="x=0.8 y=0.86", ok=True,
                            status=True),
            SimpleNamespace(text="x=0.8 y=0.86", ok=False,
                            status=200),
            SimpleNamespace(text="x=0.8 y=0.86",
                            status="error")):
        assert _response_failed(response) is True, response
    for response in (
            SimpleNamespace(text="x", ok=True, status=200),
            SimpleNamespace(text="x", ok=True, status="200"),
            SimpleNamespace(text="x", status="ok"),
            SimpleNamespace(text="x", cached=False)):
        assert _response_failed(response) is False, response


def test_vision_analyze_503_names_status():
    vp = _vision(SimpleNamespace(
        text="", ok=False, status=503))
    analysis = asyncio.run(vp.analyze(_shot()))
    assert "503" in analysis.error
    assert analysis.confidence == 0.0
    assert analysis.is_login is False
