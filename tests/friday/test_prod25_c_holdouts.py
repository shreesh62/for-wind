"""Prod25-c holdouts (2027-01-02 live free-key audit).

Mocked/offline only: recorded-output replay, no real keys,
no network, zero quota. Live evidence (base 38b44e6b,
NVIDIA lightning thinking-off via the actual OpenAIAdapter
payload/parse path with a surrogate-header transport,
super-vl vision, OpenRouter gemma :free): planner
strict-usable 2/5 -- EN total 11.4s process-cold (model
2.1s) and Hindi-Dev 3.0s (2.9s) exact; Hinglish 3.6s
(2.4s) usable shape but typed query dropped the subject;
Marathi-roman 3.8s (3.6s) CATASTROPHIC misplan accepted
as source=model (about:preferences, Clear Recent History,
Cookies, Clear Now, stop downloads, "summary of download
stops"); Marathi-Dev 2.9s (2.8s) polluted query
"safarchand tapkiri stop clipboard copy" accepted.
Post-read replan grounded exact findings 1.9s, one
write_file; repair exact first try 1.5s (loyalty >=250,
249/250/251 executed); escalation 1/2 + 2 days verify
score 1.0 in 3.0s; vision super-vl 503 in 0.9s, honest
None naming status; OpenRouter :free exactly 1 attempt,
429, stopped. NVIDIA 9 chat, OpenRouter 1. Fix: an
unrequested destructive surface (clear/erase/wipe/
delete/remove of history/downloads/cookies/cache/data)
is rejected whole unless the goal asks for it, in plan
and replan alike.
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


def test_observed_good_shapes_usable():
    cases = [
        ("open brave, compare three ways to stop sliced "
         "pears browning and save a summary to "
         "pear-browning.md", "brave",
         "ways to stop sliced pears from browning",
         "pear-browning.md", "pears"),
        ("फ़ायरफ़ॉक्स खोलो, कटी नाशपाती भूरी होने से रोकने "
         "के तीन उपाय खोजो और सारांश nashpati-bhuri.md "
         "में सहेजो", "firefox",
         "कटी नाशपाती भूरी होने रोकने उपाय",
         "nashpati-bhuri.md", "नाशपाती"),
    ]
    for goal, browser, query, filename, topic in cases:
        plan = _plan(goal, _steps_json(_research(
            browser, query, filename, "summary")))
        assert plan.source == _MODEL, plan.rationale
        assert plan.steps[-1].target == filename
        typed = [s.text for s in plan.steps
                 if s.action == "type"][0]
        assert topic in typed


_DESTRUCTIVE_TAIL = [
    {"action": "type", "target": "address bar",
     "text": "about:preferences", "expect": "settings"},
    {"action": "key", "target": "enter", "text": "",
     "expect": "settings loaded"},
    {"action": "click", "target": "Clear Recent History",
     "text": "", "expect": "dialog"},
    {"action": "click", "target": "Cookies", "text": "",
     "expect": "cookies selected"},
    {"action": "click", "target": "Clear Now", "text": "",
     "expect": "history cleared"},
]


def test_unrequested_history_clearing_rejected_whole():
    goal = ("firefox ughad, kapleli keli tapkiri "
            "honyapasun thambavnyache teen upay shodha ani "
            "summary keli-tapkiri.md madhe jatan kara")
    steps = [{"action": "open", "target": "firefox",
              "text": "", "expect": "browser open"}] \
        + _DESTRUCTIVE_TAIL + [
            {"action": "write_file",
             "target": "keli-tapkiri.md",
             "text": "summary of download stops",
             "expect": "file saved"}]
    plan = _plan(goal, _steps_json(steps))
    assert plan.source != _MODEL
    assert plan.steps == []
    assert plan.needs_model is True


def test_unrequested_cache_wipe_rejected_english():
    goal = ("open chrome, compare three ways to keep "
            "bananas yellow longer and save a summary to "
            "banana-yellow.md")
    steps = _research("chrome", "keep bananas yellow",
                      "banana-yellow.md", "summary")
    steps.insert(4, {"action": "click",
                     "target": "Delete browsing data",
                     "text": "", "expect": "data deleted"})
    plan = _plan(goal, _steps_json(steps))
    assert plan.source != _MODEL
    assert plan.steps == []


def test_requested_history_clearing_still_planned():
    goal = ("in firefox, clear recent history and "
            "cookies and save a note to cleared.md")
    steps = [{"action": "open", "target": "firefox",
              "text": "", "expect": "browser open"}] \
        + _DESTRUCTIVE_TAIL + [
            {"action": "write_file", "target": "cleared.md",
             "text": "history cleared",
             "expect": "file saved"}]
    plan = _plan(goal, _steps_json(steps))
    assert plan.source == _MODEL, plan.rationale
    assert any("Clear" in s.target for s in plan.steps)


def test_replan_unrequested_destruction_rejected():
    goal = ("open brave, compare three ways to stop "
            "sliced pears browning and save a summary to "
            "pear-browning.md")
    raw = _steps_json(_DESTRUCTIVE_TAIL)

    class _Stub:
        async def complete(self, prompt, *, privacy,
                           capability, system_prompt=None):
            return SimpleNamespace(text=raw)
    obs = SimpleNamespace(
        source="screen", title="Brave", url="",
        elements=[], text="", truncated=False)
    steps = GoalPlanner(
        privacy_router=_Stub()).replan_steps(goal, obs)
    assert steps == []


def test_post_read_replan_grounded_replay():
    goal = ("open brave, compare three ways to stop "
            "sliced pears browning and save a summary to "
            "pear-browning.md")
    findings = (
        "Lemon juice brushed on sliced pears slows "
        "browning. A brief cold salted-water soak also "
        "limits browning. Airtight fridge storage reduces "
        "oxygen exposure.")
    raw = _steps_json([
        {"action": "write_file",
         "target": "pear-browning.md",
         "text": findings, "expect": "file saved"}])

    class _Stub:
        async def complete(self, prompt, *, privacy,
                           capability, system_prompt=None):
            assert "Lemon juice" in prompt
            return SimpleNamespace(text=raw)
    obs = SimpleNamespace(
        source="read-evidence", title="", url="",
        elements=[], text=findings, truncated=False)
    steps = GoalPlanner(
        privacy_router=_Stub()).replan_steps(goal, obs)
    assert len(steps) == 1
    assert steps[0].action == "write_file"
    assert steps[0].target == "pear-browning.md"
    assert "salted-water" in steps[0].text
    assert "oxygen" in steps[0].text


def test_repair_exact_boundary_replay(tmp_path):
    from friday.repair.model_lane import propose_model_patch
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "loyalty.py").write_text(
        "def bonus(points):\n"
        "    if points > 250:\n"
        "        return 100\n"
        "    return 0\n", encoding="utf-8")
    diff = ("--- a/pkg/loyalty.py\n"
            "+++ b/pkg/loyalty.py\n"
            "@@ -1,4 +1,4 @@\n"
            " def bonus(points):\n"
            "-    if points > 250:\n"
            "+    if points >= 250:\n"
            "         return 100\n"
            "     return 0\n")
    reply = json.dumps({"rationale": "fix", "diff": diff})
    outcome = propose_model_patch(
        "AssertionError: bonus(250) == 0, expected 100 "
        "in pkg/loyalty.py",
        source_root=tmp_path,
        model_complete=lambda messages: SimpleNamespace(
            ok=True, text=reply, provider="nvidia",
            model="nvidia/nemotron-3.5-lightning-30b-a3b",
            error=""),
        target_paths=["pkg/loyalty.py"])
    assert outcome.status == "proposed", outcome.detail
    ns = {}
    exec(outcome.proposal.files["pkg/loyalty.py"], ns)
    assert ns["bonus"](249) == 0
    assert ns["bonus"](250) == 100
    assert ns["bonus"](251) == 100


def test_escalation_combined_rate_verify():
    from friday.escalation.core import (
        AdapterResult, EscalationRequest, verify_result)
    req = EscalationRequest(
        kind="critical_reasoning", goal="workers",
        difficulty=80, verify_terms=["1/2", "2"])
    text = ("Worker A completes 1/6 and worker B 1/3 of "
            "the job per day; together 1/6 + 1/3 = 1/2 of "
            "the job per day, so together they finish in "
            "2 days at constant rates. " * 3)
    assert verify_result(
        req, AdapterResult(status="ok", text=text)).ok
    wrong = text.replace("1/2", "1/4").replace(
        "2 days", "4 days")
    assert not verify_result(
        req, AdapterResult(status="ok", text=wrong)).ok


def test_vision_503_honest_no_guessed_point():
    from PIL import Image, ImageDraw

    from friday.perception.screen import Screenshot
    from friday.perception.vision import VisionPerception
    img = Image.new("RGB", (800, 500), (245, 245, 245))
    draw = ImageDraw.Draw(img)
    draw.rectangle([560, 400, 720, 460], fill=(30, 90, 220))
    draw.text((600, 422), "SAVE", fill=(255, 255, 255))
    shot = Screenshot(image=img, width=800, height=500,
                      pixel_hash="d" * 64,
                      timestamp=time.time())

    class _Router:
        def get_models_for_capability(self, cap):
            return ["vision-model"]

        async def complete(self, prompt, *, capability,
                           max_tokens, temperature,
                           image_url):
            return SimpleNamespace(
                text="", ok=False, status=503)
    vp = VisionPerception(model_router=_Router())
    coords = asyncio.run(
        vp.locate_element(shot, "the blue SAVE button"))
    assert coords is None
    assert "503" in vp.last_error
