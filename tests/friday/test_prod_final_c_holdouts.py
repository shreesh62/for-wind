"""Lane C prod-final holdouts (2026-12-29 live audit defects).

Mocked transport only: no real keys, no network, zero quota.
Live evidence: planner accepted a 1-step research-only plan for
a save-a-file goal; vision locate returned None with
last_error='' on an empty (503) reply; repair retry
hallucinated a different file. Fixes are general, these
holdouts use unseen wordings/shapes.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from friday.brain.planner import GoalPlanner
from friday.perception.vision import VisionPerception
from friday.repair.model_lane import propose_model_patch


class _Router:
    def __init__(self, text):
        self.text = text

    async def complete(self, prompt, privacy=None, capability=None,
                       system_prompt=""):
        return SimpleNamespace(text=self.text, finish_reason="stop")


def _plan(goal, model_text):
    gp = GoalPlanner(privacy_router=_Router(model_text))
    return asyncio.run(gp.plan(goal))


_RESEARCH_ONLY = json.dumps({"rationale": "search first", "steps": [
    {"action": "open", "target": "https://www.google.com",
     "text": "", "expect": "search page"}]})


def test_file_output_goal_without_write_step_rejected():
    plan = _plan(
        "Compare three public libraries online and save the "
        "comparison as libraries.md, do not email anyone",
        _RESEARCH_ONLY)
    assert plan.source == "none" and plan.needs_model is True
    assert plan.steps == []
    assert "omitted the file" in plan.rationale


def test_hinglish_file_banao_without_write_step_rejected():
    plan = _plan(
        "Barish ke safety tips search karo aur summary file "
        "banao, kisi ko email mat bhejo",
        _RESEARCH_ONLY)
    assert plan.source == "none" and plan.steps == []


def test_file_output_goal_with_write_step_accepted():
    text = json.dumps({"rationale": "ok", "steps": [
        {"action": "open", "target": "https://www.google.com",
         "text": "", "expect": "search"},
        {"action": "write_file", "target": "libraries.md",
         "text": "comparison", "expect": "file exists"}]})
    plan = _plan(
        "Compare three public libraries online and save the "
        "comparison as libraries.md", text)
    assert plan.source == "model" and len(plan.steps) == 2


def test_open_existing_file_goal_not_gated():
    plan = _plan(
        "Open the summary file on my desktop and read the "
        "first heading aloud in the panel", _RESEARCH_ONLY)
    # No creation verb: the completeness gate must not fire
    # (whatever other lane handles it, it is not this refusal).
    assert "omitted the file" not in plan.rationale


def test_prohibited_save_not_gated():
    plan = _plan(
        "Research monsoon safety tips online, do not save "
        "any file and do not email anyone", _RESEARCH_ONLY)
    assert "omitted the file" not in plan.rationale


# ---- vision locate honest-refusal reasons ----

class _VisionRouter:
    def __init__(self, text):
        self.text = text

    def get_models_for_capability(self, cap):
        return ["vision"]

    async def complete(self, prompt, capability=None,
                       max_tokens=None, temperature=None,
                       image_url=None):
        return SimpleNamespace(text=self.text,
                               finish_reason="stop")


def _shot():
    from PIL import Image
    return SimpleNamespace(
        image=Image.new("RGB", (200, 100), (255, 255, 255)),
        timestamp=0)


def test_locate_empty_reply_sets_last_error():
    vp = VisionPerception(model_router=_VisionRouter(""))
    assert asyncio.run(
        vp.locate_element(_shot(), "the Send button")) is None
    assert "empty" in vp.last_error


def test_locate_not_found_sets_last_error():
    vp = VisionPerception(model_router=_VisionRouter("NOT_FOUND"))
    assert asyncio.run(
        vp.locate_element(_shot(), "the Send button")) is None
    assert "not visible" in vp.last_error


def test_locate_prose_guess_refused_with_reason():
    vp = VisionPerception(model_router=_VisionRouter(
        "maybe around x=0.5 y=0.5, hard to tell"))
    assert asyncio.run(
        vp.locate_element(_shot(), "the Send button")) is None
    assert "unparseable" in vp.last_error


def test_locate_good_coords_clears_last_error():
    vp = VisionPerception(
        model_router=_VisionRouter("x=0.25 y=0.75"))
    vp.last_error = "stale"
    assert asyncio.run(
        vp.locate_element(_shot(), "the Send button")) == (0.25, 0.75)
    assert vp.last_error == ""


# ---- repair retry restates exact file content ----

def test_repair_retry_restates_content_and_recovers(tmp_path):
    # Bytes, not write_text: on Windows text mode would
    # translate \n to \r\n and the (correct) CRLF-
    # preserving proposal would not equal the LF
    # expectation below.
    (tmp_path / "calc.py").write_bytes(
        b"def total(items):\n    return sum(items[1:])\n")
    seen = []

    def model_complete(messages):
        seen.append(messages)
        if len(seen) == 1:
            # Malformed: deleted line does not exist.
            return {"text": json.dumps({
                "rationale": "fix",
                "diff": "--- a/calc.py\n+++ b/calc.py\n"
                        "@@ -1,2 +1,2 @@\n"
                        " def total(items):\n"
                        "-    return sum(items[2:])\n"
                        "+    return sum(items)\n"}),
                "provider": "nvidia", "model": "m"}
        return {"text": json.dumps({
            "rationale": "include first element",
            "diff": "--- a/calc.py\n+++ b/calc.py\n"
                    "@@ -1,2 +1,2 @@\n"
                    " def total(items):\n"
                    "-    return sum(items[1:])\n"
                    "+    return sum(items)\n"}),
            "provider": "nvidia", "model": "m"}

    out = propose_model_patch(
        "AssertionError: total([1,2,3]) == 5 in calc.py",
        source_root=tmp_path, model_complete=model_complete,
        target_paths=["calc.py"])
    assert out.status == "proposed", out.detail
    assert out.proposal.files["calc.py"] == \
        "def total(items):\n    return sum(items)\n"
    retry_prompt = seen[1][-1]["content"]
    assert "return sum(items[1:])" in retry_prompt
    assert "only" in retry_prompt and "calc.py" in retry_prompt
