"""Prod7-c holdouts (2026-12-30 live free-key audit defects).

Mocked/offline only: no real keys, no network, zero quota.
Live evidence (base d7ab2f88, NVIDIA 12 chat / OpenRouter
1x429): (1) "compare two ways to descale a kettle in
firefox, not chrome, save safer steps to kettle7.md" was
accepted as open google.com/search URL (default browser,
not firefox) + read + write_file body invented before the
read; (2) classifier called "brave kholo aur ... search
karo" an answer; (3) a Marathi-Devanagari why-question got
a Hindi-marked garble ("नहीं, समुद्रातील पाणी ...") with
quality []; (4) a synthetic JPEG vision image upgraded
personal vision to secret at the router scan (base64
scanned as prose), so no model was eligible. Fixes are
general; holdouts use unseen wordings.
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
from types import SimpleNamespace

from friday.brain.planner import GoalPlanner
from friday.conversation.answers import check_answer_quality
from friday.conversation.engine import model_classifier
from friday.router.routing import (_messages_contain_personal,
                                   _messages_contain_secret)


class _Router:
    def __init__(self, text):
        self.text = text

    def get_available_providers(self):
        return ["nvidia"]

    async def complete(self, prompt, **kwargs):
        return SimpleNamespace(text=self.text)


def _plan(goal, steps):
    text = json.dumps({"rationale": "ok", "steps": steps})
    gp = GoalPlanner(privacy_router=_Router(text))
    return asyncio.run(gp.plan(goal))


# ---- (1) URL open bypasses named browser / compare body ---------

def test_url_open_without_named_browser_declined():
    for goal, browser in (
            ("compare two helmet sizes in brave, not edge, "
             "and save the better fit to helmet.md", "brave"),
            ("check train timings in edge madhe ani "
             "timing.md madhe save kar", "edge")):
        plan = _plan(goal, [
            {"action": "open",
             "target": "https://www.google.com/search?q=x"},
            {"action": "write_file",
             "target": goal.split()[-1].rstrip(","),
             "text": "note"}])
        assert plan.source == "none" and plan.steps == [], \
            (goal, plan.rationale)


def test_named_browser_opened_first_then_url_passes():
    plan = _plan(
        "compare two helmet sizes in brave, not edge, and "
        "save the better fit to helmet.md",
        [{"action": "open", "target": "brave"},
         {"action": "open",
          "target": "https://www.google.com/search?q=helmet"},
         {"action": "write_file", "target": "helmet.md",
          "text": "note"}])
    assert plan.source == "model", plan.rationale


def test_unnamed_browser_url_open_still_passes():
    plan = _plan(
        "search helmet sizing and save steps to helmet.md",
        [{"action": "open",
          "target": "https://www.google.com/search?q=helmet"},
         {"action": "write_file", "target": "helmet.md",
          "text": "steps"}])
    assert plan.source == "model", plan.rationale


def test_compare_read_then_invented_body_declined():
    for verb in ("compare", "verify", "investigate"):
        plan = _plan(
            f"{verb} two ways to clean a chain and save "
            "the safer steps to chain.md",
            [{"action": "open", "target": "firefox"},
             {"action": "read", "expect": "two methods"},
             {"action": "write_file", "target": "chain.md",
              "text": "Safer steps: degrease the chain, "
                      "scrub each link, rinse, dry fully, "
                      "then lubricate lightly."}])
        assert plan.source == "none" and plan.steps == [], \
            (verb, plan.rationale)


# ---- (2) classifier action evidence ------------------------------

class _AnswerAdapter:
    def complete_text(self, *args, **kwargs):
        return SimpleNamespace(
            ok=True, text='{"intent": "answer"}')


def test_classifier_action_compound_is_operator_task():
    classify = model_classifier(_AnswerAdapter())
    for text in (
            "edge ughad ani udyache train timing shodha",
            "notepad kholo aur hello likho",
            "monsoon me cycle chalane ke tips search karo"):
        assert classify(text) == {"intent": "operator_task"}, text


def test_classifier_question_still_reaches_model():
    class _Adapter:
        def complete_text(self, *args, **kwargs):
            return SimpleNamespace(
                ok=True, text='{"intent": "answer"}')

    classify = model_classifier(_Adapter())
    assert classify("chrome kholo to kya hoga, kyun?") == \
        {"intent": "answer"}


# ---- (3) Devanagari exclusive markers ----------------------------

def test_hindi_markers_in_marathi_answer_flagged():
    problems = check_answer_quality(
        "नहीं, यह पाणी थंड राहते कारण बाष्पीभवन होते।",
        "mr-devanagari",
        question="माठातील पाणी थंड का राहते?")
    assert "wrong_language" in problems


def test_marathi_markers_in_hindi_answer_flagged():
    problems = check_answer_quality(
        "नाही, घड़े का पानी माझे कारण से ठंडा रहता है।",
        "hi-devanagari",
        question="घड़े का पानी ठंडा क्यों रहता है?")
    assert "wrong_language" in problems


def test_clean_devanagari_answers_pass():
    assert check_answer_quality(
        "माठातील पाणी थंड राहते कारण मातीच्या छिद्रांतून "
        "पाणी झिरपते आणि बाष्पीभवन होताना उष्णता शोषली "
        "जाते.",
        "mr-devanagari",
        question="माठातील पाणी थंड का राहते?") == []
    assert check_answer_quality(
        "घड़े का पानी ठंडा रहता है क्योंकि मिट्टी के "
        "छेदों से पानी रिसता है और वाष्पीकरण में गर्मी "
        "सोखी जाती है।",
        "hi-devanagari",
        question="घड़े का पानी ठंडा क्यों रहता है?") == []


# ---- (4) image payload is not prose ------------------------------

def _jpeg_data_url():
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (640, 400), (245, 245, 245))
    draw = ImageDraw.Draw(img)
    draw.rectangle([440, 320, 600, 370], fill=(20, 160, 60))
    draw.text((480, 338), "Save", fill=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=82)
    return ("data:image/jpeg;base64,"
            + base64.b64encode(buf.getvalue()).decode())


def test_image_payload_not_secret_or_personal_prose():
    messages = [{"role": "user", "content": [
        {"type": "text", "text": "Is the green Save button "
                                 "visible?"},
        {"type": "image_url",
         "image_url": {"url": _jpeg_data_url()}}]}]
    assert _messages_contain_secret(messages) is False
    assert _messages_contain_personal(messages) is False


def test_remote_url_and_text_secrets_still_scan():
    assert _messages_contain_secret(
        [{"role": "user",
          "content": "see https://x.example/?password="
                     "hunter2secret"}]) is True
    assert _messages_contain_secret(
        [{"role": "user", "content": [
            {"type": "text",
             "text": "my password is hunter2secret"},
            {"type": "image_url",
             "image_url": {"url": _jpeg_data_url()}}]}]) is True
