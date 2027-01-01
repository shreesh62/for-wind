"""Prod17-c holdouts (2027-01-01 live free-key audit).

Mocked/offline only: recorded-output replay, no real keys,
no network, zero quota. Live evidence (base 3abcef7c,
NVIDIA lightning thinking-off via the actual adapter,
super-vl/qwen vision, OpenRouter gemma :free): planner
strict-usable 4/5 before fix EN 3.7s / Hinglish 6.6s
(rejected whole: model researched the goal's topic words
verbatim but wrote the translated mosquito.md for the
goal-named machhar.md) / Hindi-Dev 2.9s / Marathi-roman
3.6s / Marathi-Dev 4.4s model latency; post-read replan
grounded exact findings 1.7s; classifier Indic 30/36
offline probe (stop/show imperatives missed, how-to
question routed FRIDAY); repair refused before any model
call (space-stripped secret scan glued separate
statements into a credential-shaped assignment), exact
patch proposed 2.3s after fix; escalation verify 1.0 in
6.1s; vision super-vl and qwen both 503 content-safety,
honest None, no guessed click; OpenRouter :free 1x429
stopped. Cold first goal 21.5s, warmup race 11.7s,
repeat ~0.1s. Fixes general; unseen wordings below.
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


# ---- (1) translated write filename, grounded research ------

def test_translated_filename_retargeted_when_grounded():
    goal = ("chrome kholo, baarish mein ghar ki deewar par "
            "seelan rokne ke teen tareeke dhundho aur "
            "summary seelan.md mein save karo")
    plan = _plan(goal, _steps_json(_research(
        "chrome", "baarish ghar deewar seelan rokne tareeke",
        "dampness.md", "seelan")))
    assert plan.source == _MODEL, plan.rationale
    assert plan.steps[-1].target == "seelan.md"


def test_wrong_filename_without_research_still_declined():
    goal = ("search for kettle care and save the steps "
            "to kettle.md")
    plan = _plan(goal, _steps_json([
        {"action": "open", "target": "chrome", "text": "",
         "expect": "open"},
        {"action": "write_file", "target": "notes.md",
         "text": "steps", "expect": "saved"}]))
    assert plan.source == "none" and plan.steps == []


def test_wrong_filename_ungrounded_query_declined():
    goal = ("chrome kholo, baarish mein ghar ki deewar par "
            "seelan rokne ke teen tareeke dhundho aur "
            "summary seelan.md mein save karo")
    plan = _plan(goal, _steps_json(_research(
        "chrome", "best laptop cooling pads india",
        "dampness.md", "seelan")))
    assert plan.source == "none" and plan.steps == []


def test_named_input_file_stem_not_retargeted():
    # Model writes a file the goal itself named (an input),
    # not a translation: never retarget over it.
    goal = ("chrome kholo, seelan rokne ke tareeke dhundho, "
            "purani.md padho aur summary seelan.md mein "
            "save karo")
    plan = _plan(goal, _steps_json(_research(
        "chrome", "seelan rokne tareeke",
        "purani.md", "seelan")))
    assert plan.source == "none" and plan.steps == []


# ---- (2) classifier stop/show + how-to question ------------

def test_classifier_stop_show_indic():
    from friday.router.classifier import (
        RequestClassifier, RequestMode)
    c = RequestClassifier()
    for goal in ("video thambav", "gana thambva",
                 "video roko", "screen var dakhav",
                 "गाणं थांबवा", "वीडियो रोको",
                 "स्क्रीनवर दाखव"):
        assert c.classify(goal).mode is RequestMode.FRIDAY, goal
    for goal in ("video ka thambala?", "गाणं का थांबलं?",
                 "video kab roka tha?"):
        assert c.classify(goal).mode is RequestMode.JARVIS, goal


def test_classifier_how_to_question():
    from friday.router.classifier import (
        RequestClassifier, RequestMode)
    c = RequestClassifier()
    for goal in ("awaz kami kasa karaycha",
                 "volume kaise kam karna hai",
                 "आवाज कमी कसा करायचा",
                 "brightness vadhav kasa karaycha"):
        assert c.classify(goal).mode is RequestMode.JARVIS, goal
    # An imperative beside the how-to is still an action.
    for goal in ("gana lava, awaz kami kasa karaycha",
                 "awaz kami kasa karaycha? gana lava",
                 "awaz kami kara"):
        assert c.classify(goal).mode is RequestMode.FRIDAY, goal


# ---- (3) repair secret scan: no manufactured assignments ---

def test_repair_clean_target_not_secret_flagged():
    from friday.repair.core import _content_has_secret
    src = ("def total_with_tax(subtotal, tax_rate):\n"
           "    if tax_rate < 0:\n        tax_rate = 0\n"
           "    return subtotal - subtotal * tax_rate\n")
    assert not _content_has_secret(src)
    src2 = ("def loan_payment(principal, interest_rate):\n"
            "    if interest_rate < 0:\n"
            "        interest_rate = 0\n"
            "    return principal * interest_rate\n")
    assert not _content_has_secret(src2)


def test_repair_split_secret_still_flagged():
    from friday.repair.core import _content_has_secret
    for content in (
            'K = "sk-" "fakefakefakefake1234"\n',
            'K = "sk-" + "fakefakefakefake1234"\n',
            "K = 'sk-' 'fakefakefakefake1234'\n",
            'K = ("sk-"\n     "fakefakefakefake1234")\n'):
        assert _content_has_secret(content), content


def test_repair_exact_patch_replay(tmp_path):
    from friday.repair.model_lane import propose_model_patch
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "cart.py").write_text(
        "def total_with_tax(subtotal, tax_rate):\n"
        "    if tax_rate < 0:\n        tax_rate = 0\n"
        "    return subtotal - subtotal * tax_rate\n",
        encoding="utf-8")
    diff = (
        "--- a/pkg/cart.py\n+++ b/pkg/cart.py\n"
        "@@ -1,4 +1,4 @@\n"
        " def total_with_tax(subtotal, tax_rate):\n"
        "     if tax_rate < 0:\n"
        "         tax_rate = 0\n"
        "-    return subtotal - subtotal * tax_rate\n"
        "+    return subtotal + subtotal * tax_rate\n")
    reply = json.dumps({"rationale": "sign", "diff": diff})

    def model_complete(messages):
        return SimpleNamespace(
            ok=True, text=reply, provider="nvidia",
            model="nvidia/nemotron-3.5-lightning-30b-a3b",
            error="")
    outcome = propose_model_patch(
        "AssertionError: total_with_tax(100, 0.1) == 90.0, "
        "expected 110.0 in pkg/cart.py",
        source_root=tmp_path, model_complete=model_complete,
        target_paths=["pkg/cart.py"])
    assert outcome.status == "proposed", outcome.detail
    assert "+ subtotal * tax_rate" in \
        outcome.proposal.files["pkg/cart.py"]


# ---- (4) observed shapes / replan / escalation / vision -----

def test_observed_shapes_usable():
    cases = [
        ("open brave, compare three ways to keep cut "
         "apples from browning in a lunchbox and save a "
         "summary to apple-brown.md",
         "brave",
         "ways to keep cut apples from browning in a "
         "lunchbox", "apple-brown.md", "apples"),
        ("क्रोम खोलो, सर्दी में होंठ फटने से रोकने के तीन "
         "उपाय खोजो और सारांश honth.md में सहेजो",
         "chrome", "सर्दी में होंठ फटने से रोकने के उपाय",
         "honth.md", "होंठ"),
        ("firefox ughad, unhalyat panyachi tanki garam hou "
         "naye mhanun teen upay shodha ani summary "
         "tanki-garam.md madhe jatan kara",
         "firefox", "unhalyat panyachi tanki garam upay",
         "tanki-garam.md", "tanki"),
        ("फायरफॉक्स उघडा, पावसाळ्यात कपड्यांना कुबट वास "
         "येऊ नये म्हणून तीन उपाय शोधा आणि सारांश "
         "kapde-vaas.md मध्ये जतन करा",
         "firefox", "पावसाळ्यात कपड्यांना कुबट वास येऊ",
         "kapde-vaas.md", "कपड्यांना"),
    ]
    for goal, browser, query, filename, topic in cases:
        plan = _plan(goal, _steps_json(_research(
            browser, query, filename, "label")))
        assert plan.source == _MODEL, plan.rationale
        assert plan.steps[-1].target == filename
        typed = [s.text for s in plan.steps
                 if s.action == "type"][0]
        assert topic in typed


def test_post_read_replan_grounded_replay():
    goal = ("open brave, compare three ways to keep cut "
            "apples from browning and save a summary to "
            "apple-brown.md")
    findings = (
        "Lemon juice brushed on the cut surface slows "
        "browning. A salt-water soak for five minutes then "
        "rinsing works. Keeping slices submerged in cold "
        "water limits oxygen.")
    raw = _steps_json([
        {"action": "write_file", "target": "apple-brown.md",
         "text": findings, "expect": "file saved"}])

    class _Stub:
        async def complete(self, prompt, *, privacy,
                           capability, system_prompt=None):
            assert "Lemon" in prompt
            return SimpleNamespace(text=raw)
    obs = SimpleNamespace(
        source="read-evidence", title="", url="",
        elements=[], text=findings, truncated=False)
    steps = GoalPlanner(
        privacy_router=_Stub()).replan_steps(goal, obs)
    assert len(steps) == 1
    assert steps[0].target == "apple-brown.md"
    assert "Lemon" in steps[0].text


def test_escalation_fraction_verify():
    from friday.escalation.core import (
        AdapterResult, EscalationRequest, verify_result)
    req = EscalationRequest(
        kind="critical_reasoning", goal="pipe",
        difficulty=80, verify_terms=["2/75", "37.5 minutes"])
    text = ("Net rate is 1/15 - 1/25 = 2/75 of the tank "
            "per minute, so filling takes 37.5 minutes "
            "from empty with both pipes open together. " * 3)
    assert verify_result(
        req, AdapterResult(status="ok", text=text)).ok
    wrong = text.replace("2/75", "2/70").replace(
        "37.5", "35.0")
    assert not verify_result(
        req, AdapterResult(status="ok", text=wrong)).ok


def test_vision_503_no_guessed_point():
    from PIL import Image

    from friday.perception.screen import Screenshot
    from friday.perception.vision import VisionPerception
    img = Image.new("RGB", (80, 50), (245, 245, 245))
    shot = Screenshot(
        image=img, width=80, height=50,
        pixel_hash="d" * 64, timestamp=time.time())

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
