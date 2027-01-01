"""Prod22-c holdouts (2027-01-01 live free-key audit).

Mocked/offline only: recorded-output replay, no real keys,
no network, zero quota. Live evidence (base aa234bdc,
NVIDIA lightning thinking-off via the actual OpenAIAdapter
payload/parse path with a surrogate-header transport,
super-vl/qwen vision, OpenRouter gemma :free): planner
strict-usable 5/5 EN 18.4s cold total (model 4.1s, import
1.9s) / Hinglish 5.7s (model 4.6s) / Hindi-Dev 2.9s /
Marathi-roman 4.4s / Marathi-Dev 3.4s; warm EN repeat
3.8s model. Post-read replan grounded exact findings
2.2s; repair exact >= 5 first try 3.1s; escalation verify
1/45 + 45 score 1.0 in 2.5s; vision super-vl and qwen
both 503 content-safety, honest None, no guessed click;
OpenRouter :free 1x429 stopped. NVIDIA 9 chat + 2 vision,
OpenRouter 1. Classifier Indic probe: Hindi set/take-out
imperatives (lagao/nikalo + Devanagari), leading English
set, habitual how-to (kaise ...te hain), Marathi neuter
how (कसं/kas), and final yes/no ka/kya routed wrong
while twins were right; fixed general, unseen wordings
below. Rationale mistranslation remains (Marathi-roman
mirchi read as mirroring/bad chilies) though typed query
and exact filename kept the topic.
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
        ("open brave, compare three ways to keep mint "
         "leaves green longer and save a summary to "
         "mint-green.md", "brave",
         "keep mint leaves green longer",
         "mint-green.md", "mint"),
        ("chrome kholo, ghar par lahsun taaza rakhne ke "
         "teen tareeke dhundho aur summary lahsun-taaza.md "
         "mein save karo", "chrome",
         "ghar par lahsun taaza rakhne ke",
         "lahsun-taaza.md", "lahsun"),
        ("फ़ायरफ़ॉक्स खोलो, सर्दी में मेथी ताज़ा रखने के तीन "
         "उपाय खोजो और सारांश methi-sardi.md में सहेजो",
         "firefox", "सर्दी में मेथी ताज़ा रखने के उपाय",
         "methi-sardi.md", "मेथी"),
        ("firefox ughad, unhalyat limbu kharab hou naye "
         "mhanun teen upay shodha ani summary "
         "limbu-unhala.md madhe jatan kara", "firefox",
         "unhalyat limbu kharab upay",
         "limbu-unhala.md", "limbu"),
        ("क्रोम उघडा, पावसाळ्यात आले ताजे राहावे म्हणून "
         "तीन उपाय शोधा आणि सारांश aale-pavus.md मध्ये "
         "जतन करा", "chrome",
         "पावसाळ्यात आले ताजे राहावे",
         "aale-pavus.md", "आले"),
    ]
    for goal, browser, query, filename, topic in cases:
        plan = _plan(goal, _steps_json(_research(
            browser, query, filename, "label")))
        assert plan.source == _MODEL, plan.rationale
        assert plan.steps[-1].target == filename
        typed = [s.text for s in plan.steps
                 if s.action == "type"][0]
        assert topic in typed


# ---- (2) classifier set/take-out/how/yes-no ---------------

def test_classifier_set_takeout_imperatives():
    from friday.router.classifier import (
        RequestClassifier, RequestMode)
    c = RequestClassifier()
    for goal in ("alarm lagao", "अलार्म लगाओ",
                 "timer laga do", "टाइमर लगा दो",
                 "gaana laga de", "गाना लगा दे",
                 "photo nikalo", "फोटो निकालो",
                 "print nikal", "प्रिंट निकाल",
                 "file nikalo", "फाइल निकालो",
                 "set an alarm", "set a timer",
                 "set the volume to five"):
        assert c.classify(goal).mode is RequestMode.FRIDAY, goal
    for goal in ("mujhe laga ki barish hogi",
                 "मुझे लगा कि बारिश होगी",
                 "alarm lagaya kya", "अलार्म लगाया क्या",
                 "photo nikala kya", "फोटो निकाला क्या",
                 "what is set theory", "set theory kya hai",
                 "how do i set a timer"):
        assert c.classify(goal).mode is RequestMode.JARVIS, goal


def test_classifier_habitual_and_neuter_how():
    from friday.router.classifier import (
        RequestClassifier, RequestMode)
    c = RequestClassifier()
    for goal in ("message kaise bhejte hain",
                 "screenshot kaise lete hain",
                 "download kaise karte hain batao",
                 "संदेश कैसे भेजते हैं",
                 "गाणं कसं चालू करायचं",
                 "गाणं कसं बंद करायचं",
                 "gaana kas chalu karaycha",
                 "फाइल कसे उघडायचे",
                 "file kase ughadayche"):
        assert c.classify(goal).mode is RequestMode.JARVIS, goal
    # Imperative after the how-to clause still executes.
    for goal in ("message kaise bhejte hain, abhi bhejo",
                 "गाणं कसं चालू करायचं, आत्ताच चालू करा"):
        assert c.classify(goal).mode is RequestMode.FRIDAY, goal


def test_classifier_final_yes_no_particle():
    from friday.router.classifier import (
        RequestClassifier, RequestMode)
    c = RequestClassifier()
    for goal in ("screenshot ghetla ka",
                 "स्क्रीनशॉट घेतला का",
                 "message pathavla ka",
                 "file save keli ka",
                 "download hua kya",
                 "डाउनलोड हुआ क्या"):
        assert c.classify(goal).mode is RequestMode.JARVIS, goal
    # A live imperative beside the question is not dropped.
    for goal in ("gaana lava, screenshot ghetla ka",
                 "screenshot lo ani message pathavla ka",
                 "kya kar rahe ho, screenshot lo"):
        assert c.classify(goal).mode is RequestMode.FRIDAY, goal


# ---- (3) replan / repair / escalation / vision replay -----

def test_post_read_replan_grounded_replay():
    goal = ("open brave, compare three ways to keep mint "
            "leaves green longer and save a summary to "
            "mint-green.md")
    findings = (
        "Blanch mint leaves briefly, then chill in ice "
        "water. Store stems upright in a jar of water. "
        "Freeze leaves flat in a sealed bag.")
    raw = _steps_json([
        {"action": "write_file", "target": "mint-green.md",
         "text": findings, "expect": "file saved"}])

    class _Stub:
        async def complete(self, prompt, *, privacy,
                           capability, system_prompt=None):
            assert "ice water" in prompt
            return SimpleNamespace(text=raw)
    obs = SimpleNamespace(
        source="read-evidence", title="", url="",
        elements=[], text=findings, truncated=False)
    steps = GoalPlanner(
        privacy_router=_Stub()).replan_steps(goal, obs)
    assert len(steps) == 1
    assert steps[0].target == "mint-green.md"
    assert "sealed bag" in steps[0].text


def test_repair_exact_boundary_replay(tmp_path):
    from friday.repair.model_lane import propose_model_patch
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "shipping.py").write_text(
        "def shipping(weight):\n"
        "    if weight > 5:\n"
        "        return 200\n"
        "    return 50\n", encoding="utf-8")
    diff = ("--- a/pkg/shipping.py\n"
            "+++ b/pkg/shipping.py\n"
            "@@ -1,4 +1,4 @@\n"
            " def shipping(weight):\n"
            "-    if weight > 5:\n"
            "+    if weight >= 5:\n"
            "         return 200\n"
            "     return 50\n")
    reply = json.dumps({"rationale": "fix", "diff": diff})
    outcome = propose_model_patch(
        "AssertionError: shipping(5) == 50, expected 200 "
        "in pkg/shipping.py",
        source_root=tmp_path,
        model_complete=lambda messages: SimpleNamespace(
            ok=True, text=reply, provider="nvidia",
            model="nvidia/nemotron-3.5-lightning-30b-a3b",
            error=""),
        target_paths=["pkg/shipping.py"])
    assert outcome.status == "proposed", outcome.detail
    patched = outcome.proposal.files["pkg/shipping.py"]
    assert ">= 5" in patched and "return 50" in patched


def test_escalation_fraction_verify():
    from friday.escalation.core import (
        AdapterResult, EscalationRequest, verify_result)
    req = EscalationRequest(
        kind="critical_reasoning", goal="tank pipe",
        difficulty=80, verify_terms=["1/45", "45"])
    text = ("Net rate is 1/18 - 1/30 = 1/45 of the tank "
            "per minute, so filling takes 45 minutes "
            "from empty with both open. " * 3)
    assert verify_result(
        req, AdapterResult(status="ok", text=text)).ok
    wrong = text.replace("1/45", "1/10").replace(
        "45 minutes", "10 minutes")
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
        pixel_hash="c" * 64, timestamp=time.time())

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
