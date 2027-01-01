"""Prod18-c holdouts (2027-01-01 live free-key audit).

Mocked/offline only: recorded-output replay, no real keys,
no network, zero quota. Live evidence (base 07efe7d7,
NVIDIA lightning thinking-off via the actual adapter,
super-vl/qwen vision, OpenRouter gemma :free): planner
strict-usable 4/5 EN 3.0s / Hinglish 2.4s / Hindi-Dev
16.7s / Marathi-roman 3.0s model latency, Marathi-Dev
4.3s declined whole; one replayed Marathi-Dev raw plan
searched an invented Outlook-attachments topic and the
cross-script rescue replaced it with goal words ending
in the dangling purpose auxiliary होऊ, and the live
Marathi-roman query ended "naye upay". Post-read replan
grounded exact findings 1.8s; repair exact patch 1.5s;
escalation verify 1.0 in 3.8s; vision super-vl failed
fast and qwen 503 content-safety, honest None, no
guessed click; OpenRouter :free 1x429 stopped. NVIDIA
11 chat calls, OpenRouter 1. Cold first goal 16.3s
under load / 5.4-7.1s quieter, warmup race no faster
than cold (yields only between shapes; single shapes
compile/match 1.8-2.5s), warm repeat ~0.01-0.08s,
full warmup 9.6-37s by load. Classifier Indic probe
27/29 then bare-stem misses. Fixes general; unseen
wordings below.
"""
from __future__ import annotations

import asyncio
import json
import threading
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


# ---- (1) Marathi purpose/method query tails ----------------

def test_purpose_auxiliary_not_query_tail():
    # Invented-topic query rescued to goal words; the
    # purpose auxiliary before नये is grammar, not topic.
    goal = ("फायरफॉक्स उघडा, उन्हाळ्यात ताक आंबट होऊ नये "
            "म्हणून तीन उपाय शोधा आणि सारांश taak-aambat.md "
            "मध्ये जतन करा")
    plan = _plan(goal, _steps_json(_research(
        "firefox",
        "three ways to open large attachments in Outlook",
        "taak-aambat.md",
        "Three ways to open large attachments")))
    assert plan.source == _MODEL, plan.rationale
    typed = [s.text for s in plan.steps
             if s.action == "type"][0]
    assert "ताक" in typed
    assert not typed.endswith(("होऊ", "नये", "म्हणून")), typed
    assert plan.steps[-1].target == "taak-aambat.md"


def test_purpose_before_method_tail_stripped():
    goal = ("firefox ughad, pavsalyat chappal olsar rahu "
            "naye mhanun teen upay shodha ani summary "
            "chappal-olsar.md madhe jatan kara")
    plan = _plan(goal, _steps_json(_research(
        "firefox", "chappal olsar naye upay",
        "chappal-olsar.md", "chappal olsar")))
    assert plan.source == _MODEL, plan.rationale
    typed = [s.text for s in plan.steps
             if s.action == "type"][0]
    assert typed == "chappal olsar", typed


def test_topic_before_method_word_kept():
    # Prod15 pin class: a topic word before the method
    # word is not purpose filler; the tail stays.
    goal = ("firefox ughad, aambe pikatana kharab hou naye "
            "mhanun teen upay shodha ani summary "
            "aambe-tips.md madhe jatan kara")
    plan = _plan(goal, _steps_json(_research(
        "firefox", "aambe pikatana kharab upay",
        "aambe-tips.md", "aambe")))
    assert plan.source == _MODEL, plan.rationale
    typed = [s.text for s in plan.steps
             if s.action == "type"][0]
    assert typed.endswith("upay"), typed


def test_observed_shapes_usable():
    cases = [
        ("open brave, compare three ways to keep coriander "
         "leaves fresh for longer in the fridge and save a "
         "summary to coriander-fresh.md",
         "brave", "keep coriander leaves fresh longer fridge",
         "coriander-fresh.md", "coriander"),
        ("chrome kholo, barsaat mein jutoon se badboo "
         "hatane ke teen tareeke dhundho aur summary "
         "jute-badboo.md mein save karo",
         "chrome", "jutoon se badboo hatane tareeke barsaat",
         "jute-badboo.md", "badboo"),
        ("क्रोम खोलो, गर्मी में दही जल्दी खट्टा होने से "
         "रोकने के तीन उपाय खोजो और सारांश dahi-khatta.md "
         "में सहेजो",
         "chrome", "गर्मी में दही जल्दी खट्टा होने से रोकने उपाय",
         "dahi-khatta.md", "दही"),
        ("firefox ughad, pavsalyat chappal olsar rahu naye "
         "mhanun teen upay shodha ani summary "
         "chappal-olsar.md madhe jatan kara",
         "firefox", "chappal olsar naye upay",
         "chappal-olsar.md", "chappal"),
    ]
    for goal, browser, query, filename, topic in cases:
        plan = _plan(goal, _steps_json(_research(
            browser, query, filename, "label")))
        assert plan.source == _MODEL, plan.rationale
        assert plan.steps[-1].target == filename
        typed = [s.text for s in plan.steps
                 if s.action == "type"][0]
        assert topic in typed


# ---- (2) classifier bare stems + how-to clause -------------

def test_classifier_bare_stem_imperatives():
    from friday.router.classifier import (
        RequestClassifier, RequestMode)
    c = RequestClassifier()
    for goal in ("video band kar", "folder banav",
                 "आवाज वाढव", "क्रोम बंद कर", "फोल्डर बनव",
                 "ईमेल पाठव", "गुगलवर शोध", "फाइल डिलीट कर",
                 "notepad band kar", "photo banav"):
        assert c.classify(goal).mode is RequestMode.FRIDAY, goal
    for goal in ("काय करतो आहेस?", "फाइल कशी बनवायची?",
                 "व्हिडिओ बंद का झाला?", "band kasa karaycha",
                 "ईमेल कसा पाठवायचा?"):
        assert c.classify(goal).mode is RequestMode.JARVIS, goal


def test_classifier_how_to_action_inside_clause():
    from friday.router.classifier import (
        RequestClassifier, RequestMode)
    c = RequestClassifier()
    for goal in ("file delete kashi karaychi",
                 "photo edit kasa karaycha",
                 "फाइल डिलीट कशी करायची"):
        assert c.classify(goal).mode is RequestMode.JARVIS, goal
    # An imperative in a separate clause is still live.
    for goal in ("gana lava, awaz kami kasa karaycha",
                 "delete kara ani file kashi karaychi",
                 "awaz kami kasa karaycha? gana lava"):
        assert c.classify(goal).mode is RequestMode.FRIDAY, goal


# ---- (3) warmup mid-shape compile/match yield --------------

def test_compile_yield_hook_parks_warmup_only():
    from friday import re_gate, warmup
    prior_hook = re_gate._compile_yield_hook
    prior_lease = warmup._foreground_lease_until
    try:
        re_gate.set_compile_yield_hook(warmup._compile_yield)
        # Foreground (not warmup thread): never sleeps,
        # even with a live lease.
        warmup._foreground_lease_until = \
            time.monotonic() + 5.0
        t0 = time.monotonic()
        re_gate.GatedRe().search(
            r"prod18c foreground \d+", "prod18c foreground 7")
        assert time.monotonic() - t0 < 0.5
        # Warmup thread: a gated call parks until the
        # lease expires, mid-shape.
        warmup._foreground_lease_until = \
            time.monotonic() + 0.35
        elapsed = {}

        def _warm_call():
            warmup._in_warmup.active = True
            try:
                t1 = time.monotonic()
                re_gate.GatedRe().search(
                    r"prod18c warmup \d+", "prod18c warmup 7")
                elapsed["s"] = time.monotonic() - t1
            finally:
                warmup._in_warmup.active = False

        th = threading.Thread(target=_warm_call)
        th.start()
        th.join(timeout=10)
        assert not th.is_alive()
        assert elapsed["s"] >= 0.3, elapsed
        # No lease: warmup does not park.
        warmup._foreground_lease_until = 0.0
        elapsed.clear()
        th = threading.Thread(target=_warm_call)
        th.start()
        th.join(timeout=10)
        assert elapsed["s"] < 0.5, elapsed
    finally:
        re_gate.set_compile_yield_hook(prior_hook)
        warmup._foreground_lease_until = prior_lease


def test_compile_miss_reuses_foreground_pattern():
    from friday import re_gate
    prior_hook = re_gate._compile_yield_hook
    pattern = r"prod18c reuse \d+ unique"
    re_gate._COMPILED.pop(pattern, None)
    try:
        def _hook():
            # Foreground compiled it while warmup yielded.
            import re as _re
            re_gate._COMPILED[pattern] = _re.compile(pattern)
        re_gate.set_compile_yield_hook(_hook)
        compiled = re_gate._compiled(pattern, 0)
        assert compiled.search("prod18c reuse 42 unique")
    finally:
        re_gate.set_compile_yield_hook(prior_hook)
        re_gate._COMPILED.pop(pattern, None)


# ---- (4) replan / repair / escalation / vision replay ------

def test_post_read_replan_grounded_replay():
    goal = ("open brave, compare three ways to keep "
            "coriander leaves fresh and save a summary to "
            "coriander-fresh.md")
    findings = (
        "Wrap coriander stems in a damp paper towel inside "
        "a sealed box. Stand stems in a jar of water like "
        "flowers. Freeze chopped leaves in oil in a tray.")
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
    assert "damp paper towel" in steps[0].text


def test_repair_exact_patch_replay(tmp_path):
    from friday.repair.model_lane import propose_model_patch
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "ship.py").write_text(
        "def shipping_fee(order_total):\n"
        "    if order_total > 500:\n"
        "        return 0\n"
        "    return 49\n", encoding="utf-8")
    diff = (
        "--- a/pkg/ship.py\n+++ b/pkg/ship.py\n"
        "@@ -1,5 +1,5 @@\n"
        " def shipping_fee(order_total):\n"
        "-    if order_total > 500:\n"
        "+    if order_total >= 500:\n"
        "         return 0\n"
        "     return 49\n")
    reply = json.dumps({"rationale": "boundary", "diff": diff})

    def model_complete(messages):
        return SimpleNamespace(
            ok=True, text=reply, provider="nvidia",
            model="nvidia/nemotron-3.5-lightning-30b-a3b",
            error="")
    outcome = propose_model_patch(
        "AssertionError: shipping_fee(500) == 49, "
        "expected 0 in pkg/ship.py",
        source_root=tmp_path, model_complete=model_complete,
        target_paths=["pkg/ship.py"])
    assert outcome.status == "proposed", outcome.detail
    assert ">= 500" in outcome.proposal.files["pkg/ship.py"]


def test_escalation_fraction_verify():
    from friday.escalation.core import (
        AdapterResult, EscalationRequest, verify_result)
    req = EscalationRequest(
        kind="critical_reasoning", goal="tank pipe",
        difficulty=80, verify_terms=["1/36", "36 minutes"])
    text = ("Net rate is 1/12 - 1/18 = 1/36 of the tank "
            "per minute, so filling takes 36 minutes "
            "from empty with both pipes open. " * 3)
    assert verify_result(
        req, AdapterResult(status="ok", text=text)).ok
    wrong = text.replace("1/36", "1/30").replace(
        "36 minutes", "30 minutes")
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
