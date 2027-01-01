"""Prod21-c holdouts (2027-01-01 live free-key audit).

Mocked/offline only: recorded-output replay, no real keys,
no network, zero quota. Live evidence (base 3ffb0256,
NVIDIA lightning thinking-off via the actual OpenAIAdapter
payload/parse path with a surrogate-header transport,
super-vl/qwen vision, OpenRouter gemma :free): planner
strict-usable 5/5 EN 22.5s cold total (model 3.2s, import
7.2s) / Hinglish 13.2s (model 11.9s) / Hindi-Dev 3.3s /
Marathi-roman 4.4s / Marathi-Dev 5.7s; warm deterministic
repeat 0.11s. Post-read replan grounded exact findings
2.0s; repair exact >= boundary first try 2.2s; escalation
verify 2/75 + 37.5 score 1.0 in 5.3s; vision super-vl
and qwen both 503 content-safety, honest None, no guessed
click; OpenRouter :free 1x429 stopped. NVIDIA 8 chat +
2 vision, OpenRouter 1. Classifier Indic probe: take/keep
imperatives (ghya/lo/theva/rakho + Devanagari) routed
JARVIS while screenshot twins were FRIDAY; fixed general,
unseen wordings below. Rationale mistranslations remain
(Hinglish seelan-boo read as stains, Marathi-roman milk
rationale garbled) though typed queries kept the topic.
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


# ---- (1) observed live shapes, unseen topics --------------

def test_observed_live_shapes_usable():
    cases = [
        ("open brave, compare three ways to stop cut "
         "peaches browning and save a summary to "
         "peach-brown.md", "brave",
         "ways to stop cut peaches turning brown",
         "peach-brown.md", "peach"),
        ("chrome kholo, barsaat mein jooton se boo hatane "
         "ke teen tareeke dhundho aur summary "
         "joote-boo.md mein save karo", "chrome",
         "barsaat mein jooton se boo hatane ke tareeke",
         "joote-boo.md", "joot"),
        ("फ़ायरफ़ॉक्स खोलो, सर्दी में संतरे ताज़ा रखने के तीन "
         "उपाय खोजो और सारांश santre-sardi.md में सहेजो",
         "firefox", "सर्दी में संतरे ताज़ा रखने के उपाय",
         "santre-sardi.md", "संतरे"),
        ("firefox ughad, unhalyat dahi kharab hou naye "
         "mhanun teen upay shodha ani summary "
         "dahi-unhala.md madhe jatan kara", "firefox",
         "unhalyat dahi kharab upay",
         "dahi-unhala.md", "dahi"),
        ("क्रोम उघडा, पावसाळ्यात साखर ओलसर होऊ नये म्हणून "
         "तीन उपाय शोधा आणि सारांश sakhar-pavus.md मध्ये "
         "जतन करा", "chrome",
         "पावसाळ्यात साखर ओलसर होऊ नये",
         "sakhar-pavus.md", "साखर"),
    ]
    for goal, browser, query, filename, topic in cases:
        plan = _plan(goal, _steps_json(_research(
            browser, query, filename, "label")))
        assert plan.source == _MODEL, plan.rationale
        assert plan.steps[-1].target == filename
        typed = [s.text for s in plan.steps
                 if s.action == "type"][0]
        assert topic in typed


# ---- (2) classifier take/keep imperatives -----------------

def test_classifier_take_keep_imperatives():
    from friday.router.classifier import (
        RequestClassifier, RequestMode)
    c = RequestClassifier()
    for goal in ("photo ghya", "फोटो घ्या", "photo lo",
                 "फोटो लो", "note ghya", "नोट घ्या",
                 "backup ghya", "बॅकअप घ्या", "backup lo",
                 "बैकअप लो", "reminder theva",
                 "रिमाइंडर ठेवा", "reminder rakho",
                 "रिमाइंडर रखो", "स्क्रीनशॉट घ्या",
                 "स्क्रीनशॉट लो", "alarm theva",
                 "अलार्म ठेवा", "copy theva", "कॉपी रखो",
                 "screenshot ghe", "स्क्रीनशॉट घे",
                 "file thev", "फाइल ठेव"):
        assert c.classify(goal).mode is RequestMode.FRIDAY, goal
    for goal in ("photo kasa ghyaycha", "फोटो कसा घ्यायचा",
                 "photo kaise lete hain",
                 "फोटो कैसे लेते हैं", "backup kasa ghyaycha",
                 "बॅकअप कसा घ्यायचा",
                 "reminder kasa thevaycha",
                 "रिमाइंडर कसा ठेवायचा",
                 "reminder kaise rakhein",
                 "रिमाइंडर कैसे रखें", "photo ghetla ka",
                 "फोटो घेतला का",
                 "reminder thevla aahe ka",
                 "रिमाइंडर ठेवला आहे का"):
        assert c.classify(goal).mode is RequestMode.JARVIS, goal


# ---- (3) replan / repair / escalation / vision replay -----

def test_post_read_replan_grounded_replay():
    goal = ("open brave, compare three ways to stop cut "
            "peaches browning and save a summary to "
            "peach-brown.md")
    findings = (
        "Brush cut peach surfaces with lemon juice. "
        "Soak slices briefly in lightly salted cold "
        "water, then drain. Store in an airtight "
        "container in the fridge.")
    raw = _steps_json([
        {"action": "write_file", "target": "peach-brown.md",
         "text": findings, "expect": "file saved"}])

    class _Stub:
        async def complete(self, prompt, *, privacy,
                           capability, system_prompt=None):
            assert "lemon juice" in prompt
            return SimpleNamespace(text=raw)
    obs = SimpleNamespace(
        source="read-evidence", title="", url="",
        elements=[], text=findings, truncated=False)
    steps = GoalPlanner(
        privacy_router=_Stub()).replan_steps(goal, obs)
    assert len(steps) == 1
    assert steps[0].target == "peach-brown.md"
    assert "airtight" in steps[0].text


def test_repair_exact_boundary_replay(tmp_path):
    from friday.repair.model_lane import propose_model_patch
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "discount.py").write_text(
        "def discount(price):\n"
        "    if price > 1000:\n"
        "        return 10\n"
        "    return 0\n", encoding="utf-8")
    diff = ("--- a/pkg/discount.py\n"
            "+++ b/pkg/discount.py\n"
            "@@ -1,4 +1,4 @@\n"
            " def discount(price):\n"
            "-    if price > 1000:\n"
            "+    if price >= 1000:\n"
            "         return 10\n"
            "     return 0\n")
    reply = json.dumps({"rationale": "fix", "diff": diff})
    outcome = propose_model_patch(
        "AssertionError: discount(1000) == 0, expected 10 "
        "in pkg/discount.py",
        source_root=tmp_path,
        model_complete=lambda messages: SimpleNamespace(
            ok=True, text=reply, provider="nvidia",
            model="nvidia/nemotron-3.5-lightning-30b-a3b",
            error=""),
        target_paths=["pkg/discount.py"])
    assert outcome.status == "proposed", outcome.detail
    patched = outcome.proposal.files["pkg/discount.py"]
    assert ">= 1000" in patched and "return 0" in patched


def test_escalation_fraction_verify():
    from friday.escalation.core import (
        AdapterResult, EscalationRequest, verify_result)
    req = EscalationRequest(
        kind="critical_reasoning", goal="tank pipe",
        difficulty=80, verify_terms=["2/75", "37.5"])
    text = ("Net rate is 1/15 - 1/25 = 2/75 of the tank "
            "per minute, so filling takes 37.5 minutes "
            "from empty with both open. " * 3)
    assert verify_result(
        req, AdapterResult(status="ok", text=text)).ok
    wrong = text.replace("2/75", "1/10").replace(
        "37.5", "10")
    assert not verify_result(
        req, AdapterResult(status="ok", text=wrong)).ok


def test_vision_503_no_guessed_point():
    from PIL import Image, ImageDraw

    from friday.perception.screen import Screenshot
    from friday.perception.vision import VisionPerception
    img = Image.new("RGB", (800, 500), (245, 245, 245))
    draw = ImageDraw.Draw(img)
    draw.rectangle([560, 400, 720, 460], fill=(30, 90, 220))
    draw.text((600, 422), "SAVE", fill=(255, 255, 255))
    shot = Screenshot(
        image=img, width=800, height=500,
        pixel_hash="b" * 64, timestamp=time.time())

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
