"""Prod19-c holdouts (2027-01-01 live free-key audit).

Mocked/offline only: recorded-output replay, no real keys,
no network, zero quota. Live evidence (base dfae4a37,
NVIDIA lightning thinking-off via the actual adapter,
super-vl/qwen vision, OpenRouter gemma :free): planner
strict-usable 4/5 EN 3.1s / Hinglish 4.1s / Hindi-Dev
2.9s / Marathi-roman 2.7s declined whole (invented
"karic pickle manufacturer" topic, near-miss filename
karic-pikavne.md) / Marathi-Dev 2.5s rescued; Marathi-
roman recheck after fix usable 4.7s. Post-read replan
grounded exact findings 1.8s; repair first proposed a
degenerate always-100 patch 2.3s, exact patch on recheck
1.7s; escalation verify 1.0 in 8.7s; vision super-vl and
qwen both 503 content-safety, honest None, no guessed
click; OpenRouter :free 1x429 stopped. NVIDIA 12 chat
calls, OpenRouter 1. Cold first goal 21.0s under load /
4.1s quieter, warmup race 10.7s / 4.8s, warm repeat
0.01-0.08s, full warmup warmed=77. Classifier Indic
probe 34/35 then gerundive how-to miss. Fixes general;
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


# ---- (1) three-word invented topic + near-miss filename --

def test_three_word_invented_topic_rescued():
    goal = ("firefox ughad, unhalyat kairi lavkar "
            "pikavnyache teen upay shodha ani summary "
            "kairi-pikavne.md madhe jatan kara")
    plan = _plan(goal, _steps_json(_research(
        "firefox", "karic pickle manufacturer",
        "karic-pikavne.md",
        "summary of karic pickle manufacturers")))
    assert plan.source == _MODEL, plan.rationale
    typed = [s.text for s in plan.steps
             if s.action == "type"][0]
    assert "kairi" in typed and "pickle" not in typed
    assert plan.steps[-1].target == "kairi-pikavne.md"
    assert "karic" not in plan.steps[-1].text


def test_invented_topic_unseen_wording():
    goal = ("chrome kholo, sardiyon mein adrak wali chai "
            "banane ke teen tareeke dhundho aur summary "
            "adrak-chai.md mein save karo")
    plan = _plan(goal, _steps_json(_research(
        "chrome", "ginger export prices",
        "adrakk-chai.md", "ginger export summary")))
    assert plan.source == _MODEL, plan.rationale
    typed = [s.text for s in plan.steps
             if s.action == "type"][0]
    assert "adrak" in typed and "export" not in typed
    assert plan.steps[-1].target == "adrak-chai.md"


def test_wrong_file_without_rescue_still_declines():
    goal = ("open brave, compare three ways to stop "
            "sliced apples browning and save a summary "
            "to apple-brown.md")
    plan = _plan(goal, _steps_json(_research(
        "brave", "stop sliced apples browning ways",
        "apple-notes.md", "apple notes")))
    assert plan.source == "none" and plan.steps == []


def test_observed_shapes_usable():
    cases = [
        ("open brave, compare three ways to stop sliced "
         "apples browning in a lunchbox and save a "
         "summary to apple-brown.md",
         "brave", "ways to stop sliced apples browning",
         "apple-brown.md", "apple"),
        ("chrome kholo, barsaat mein kapdon se seelan ki "
         "boo hatane ke teen tareeke dhundho aur summary "
         "kapde-seelan.md mein save karo",
         "chrome", "barsaat mein kapdon se seelan hataye",
         "kapde-seelan.md", "seelan"),
        ("क्रोम खोलो, सर्दी में होंठ फटने से रोकने के तीन "
         "उपाय खोजो और सारांश honth-phatna.md में सहेजो",
         "chrome", "sardi mein honth phatne ke upay",
         "honth-phatna.md", "honth"),
        ("फायरफॉक्स उघडा, पावसाळ्यात भिंतीवर ओलावा येऊ "
         "नये म्हणून तीन उपाय शोधा आणि सारांश "
         "bhint-olava.md मध्ये जतन करा",
         "firefox", "मॉनसून ड्राइविंग सेफ्टी टिप्स",
         "bhint-olava.md", "ओलावा"),
    ]
    for goal, browser, query, filename, topic in cases:
        plan = _plan(goal, _steps_json(_research(
            browser, query, filename, "label")))
        assert plan.source == _MODEL, plan.rationale
        assert plan.steps[-1].target == filename
        typed = [s.text for s in plan.steps
                 if s.action == "type"][0]
        assert topic in typed


# ---- (2) classifier gerundive how-to tails ----------------

def test_classifier_gerundive_how_to():
    from friday.router.classifier import (
        RequestClassifier, RequestMode)
    c = RequestClassifier()
    for goal in ("screenshot kasa ghyaycha",
                 "photo kasa pathvaycha",
                 "gana kasa lavaycha",
                 "folder kase banvayche",
                 "file kashi ughadaychi",
                 "स्क्रीनशॉट कसा घ्यायचा",
                 "फोटो कसा पाठवायचा",
                 "screenshot kaise lena hai",
                 "photo kaise bhejna hai",
                 "स्क्रीनशॉट कैसे लेना है"):
        assert c.classify(goal).mode is RequestMode.JARVIS, goal
    for goal in ("screenshot ghe", "photo pathav",
                 "gana lava, screenshot kasa ghyaycha",
                 "screenshot kasa ghyaycha? gana lava"):
        assert c.classify(goal).mode is RequestMode.FRIDAY, goal


# ---- (3) repair degenerate constant-return patch ----------

def _repair(tmp_path, replies, error=None):
    from friday.repair.model_lane import propose_model_patch
    pkg = tmp_path / "pkg"
    pkg.mkdir(exist_ok=True)
    (pkg / "discount.py").write_text(
        "def discount(total):\n"
        "    if total > 1000:\n"
        "        return 100\n"
        "    return 0\n", encoding="utf-8")
    calls = []

    def model_complete(messages):
        calls.append(messages)
        return SimpleNamespace(
            ok=True, text=replies[min(
                len(calls) - 1, len(replies) - 1)],
            provider="nvidia",
            model="nvidia/nemotron-3.5-lightning-30b-a3b",
            error="")
    outcome = propose_model_patch(
        error or "AssertionError: discount(1000) == 0, "
                 "expected 100 in pkg/discount.py",
        source_root=tmp_path, model_complete=model_complete,
        target_paths=["pkg/discount.py"])
    return outcome, calls


def _diff(old, new):
    body = ("--- a/pkg/discount.py\n"
            "+++ b/pkg/discount.py\n"
            "@@ -1,4 +1,4 @@\n"
            " def discount(total):\n")
    for line in old:
        body += f"-{line}\n"
    for line in new:
        body += f"+{line}\n"
    return json.dumps({"rationale": "fix", "diff": body})


def test_repair_degenerate_patch_retried_then_exact(tmp_path):
    degenerate = _diff(
        ["    if total > 1000:", "        return 100",
         "    return 0"],
        ["    if total < 1000:", "        return 100",
         "    return 100"])
    exact = _diff(
        ["    if total > 1000:"],
        ["    if total >= 1000:"])
    outcome, calls = _repair(tmp_path, [degenerate, exact])
    assert len(calls) == 2
    assert outcome.status == "proposed", outcome.detail
    assert ">= 1000" in outcome.proposal.files[
        "pkg/discount.py"]
    assert "return 0" in outcome.proposal.files[
        "pkg/discount.py"]


def test_repair_degenerate_patch_refused_after_retry(tmp_path):
    degenerate = _diff(
        ["    if total > 1000:", "        return 100",
         "    return 0"],
        ["    if total < 1000:", "        return 100",
         "    return 100"])
    outcome, calls = _repair(
        tmp_path, [degenerate, degenerate])
    assert len(calls) == 2
    assert outcome.status == "refused"
    assert "degenerate patch" in outcome.detail


def test_repair_always_constant_not_degenerate(tmp_path):
    always = _diff(
        ["    if total > 1000:", "        return 100",
         "    return 0"],
        ["    if total < 1000:", "        return 100",
         "    return 100"])
    outcome, calls = _repair(
        tmp_path, [always],
        error="AssertionError: discount must always "
              "return 100 in pkg/discount.py")
    assert len(calls) == 1
    assert outcome.status == "proposed", outcome.detail


# ---- (4) warmup research shapes early, counts unchanged ---

def test_warmup_early_planner_shapes():
    from friday import warmup
    assert warmup._EARLY_PLANNER_SHAPES == \
        warmup._PLANNER_SHAPES[-2:]
    assert all(".md" in s
               for s in warmup._EARLY_PLANNER_SHAPES)
    assert warmup._PARSE_SHAPES[0] == "status"
    assert 0 < warmup._EARLY_AFTER_PARSE \
        < len(warmup._PARSE_SHAPES)


# ---- (5) replan / escalation / vision replay --------------

def test_post_read_replan_grounded_replay():
    goal = ("open brave, compare three ways to stop "
            "sliced apples browning and save a summary "
            "to apple-brown.md")
    findings = (
        "Brush sliced apples with lemon juice diluted "
        "in water. Soak slices briefly in lightly "
        "salted water then rinse. Wrap slices tightly "
        "to limit air exposure.")
    raw = _steps_json([
        {"action": "write_file",
         "target": "apple-brown.md",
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
    assert steps[0].target == "apple-brown.md"
    assert "lemon juice" in steps[0].text


def test_escalation_fraction_verify():
    from friday.escalation.core import (
        AdapterResult, EscalationRequest, verify_result)
    req = EscalationRequest(
        kind="critical_reasoning", goal="tank pipe",
        difficulty=80, verify_terms=["1/60", "60 minutes"])
    text = ("Net rate is 1/20 - 1/30 = 1/60 of the tank "
            "per minute, so filling takes 60 minutes "
            "from empty with both pipes open. " * 3)
    assert verify_result(
        req, AdapterResult(status="ok", text=text)).ok
    wrong = text.replace("1/60", "1/50").replace(
        "60 minutes", "50 minutes")
    assert not verify_result(
        req, AdapterResult(status="ok", text=wrong)).ok


def test_vision_503_no_guessed_point():
    from PIL import Image

    from friday.perception.screen import Screenshot
    from friday.perception.vision import VisionPerception
    img = Image.new("RGB", (80, 50), (245, 245, 245))
    shot = Screenshot(
        image=img, width=80, height=50,
        pixel_hash="e" * 64, timestamp=time.time())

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
        headers_fn=lambda: {"Authorization": "Bearer <redacted>"})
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
