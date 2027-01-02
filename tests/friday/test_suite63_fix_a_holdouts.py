"""Suite63 fix lane A holdouts (unseen shapes).

Root causes fixed generally:
(1) A comma/semicolon after a bare-noun credential label
    (cookie/token/session/credential) is enumeration, not
    assignment: "history, cookies, cache, settings" in the
    planner system prompt read "cache" as the cookie value
    and upgraded every plan to secret (no eligible model).
    Credential-shaped tokens after the same comma, and
    strong labels, still mask.
(2) The prod26-c search-query gate ignored write-label
    grounding: a cross-script translated query whose write
    label touches the destination stem or a goal-script
    word is grounded (the mistranslation rescue's own keep
    evidence) and must not decline. Ungrounded labels and
    same-script subject-dropped queries still decline.
(3) The prod26-b qualified-name recipient fence lacked
    the channel exclusion: exact "Priya (WhatsApp)" beside
    "To: Priya" is the exact alias, while the same shape
    on another name, or a non-channel qualifier on the
    exact name, stays fenced.
(4) Doctor notice truncation used a fixed 110-char cap
    inside a 400-char budget, middle-truncating a lone
    112-char notice. The cap now scales with budget and
    notice count; long notices still middle-truncate
    inside the budget with the tail predicate kept.
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
from types import SimpleNamespace

import pytest

from friday.brain.planner import GoalPlanner
from friday.hardening.doctor import doctor_report
from friday.router.routing import _messages_contain_secret
from friday.secrets_text import contains_secret, redact
from tests.friday.test_prod20_b_holdouts import _draft
from tests.friday.test_prod_e2e_b_holdouts import Site


# ---- (1) enumeration is not assignment --------------------

@pytest.mark.parametrize("text", [
    "bookmarks, cookies, downloads, extensions",
    "clear history; cookies; cache; site data",
    "tokens, sessions, credentials and cookies",
    "never plan settings, history, cookies, "
    "preferences or downloads steps",
    "cookies, bookmarks and history are browser data",
    "session, wallet, profile and account pages",
    "token, voucher, coupon and gift card offers",
])
def test_bare_noun_enumeration_not_secret(text):
    assert not contains_secret(text), text
    assert not _messages_contain_secret(
        [{"role": "user", "content": text}]), text
    assert redact(text) == text


def test_planner_system_prompt_not_secret():
    assert not contains_secret(GoalPlanner._system_prompt())
    assert not _messages_contain_secret([
        {"role": "system",
         "content": GoalPlanner._system_prompt()}])


@pytest.mark.parametrize("text", [
    "cookie, sessionvalue123456",
    "token, abcdef123456",
    "session, 482910",
    "cookie, abc.def.ghi",
    "token, abcdefghijklmnop",
    "password, hunter2secret",
    "api key, abcdef123456",
    "cookie: cachevalue123",
])
def test_credential_after_comma_still_secret(text):
    assert contains_secret(text), text
    assert _messages_contain_secret(
        [{"role": "user", "content": text}]), text


# ---- (2) cross-script label grounding ---------------------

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


class _Stub:
    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts = []

    async def complete(self, prompt, *, privacy,
                       capability, system_prompt=None):
        self.prompts.append(prompt)
        return SimpleNamespace(text=self.replies[min(
            len(self.prompts) - 1, len(self.replies) - 1)])


def _plan(goal, steps):
    stub = _Stub([json.dumps(
        {"rationale": "plan", "steps": steps})])
    plan = asyncio.run(
        GoalPlanner(privacy_router=stub).plan(goal))
    return plan, stub


def test_translated_query_stem_label_kept_unseen():
    goal = ("क्रोम उघडा, पावसाळ्यात कपड्यांना कुजट वास येऊ "
            "नये म्हणून तीन उपाय शोधा आणि सारांश "
            "kapde-vaas.md मध्ये जतन करा")
    plan, stub = _plan(goal, _research(
        "chrome", "stop musty smell clothes monsoon",
        "kapde-vaas.md", "kapde vaas"))
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1
    typed = [s.text for s in plan.steps
             if s.action == "type"][0]
    assert typed == "stop musty smell clothes monsoon"


def test_translated_query_dev_label_kept_unseen():
    goal = ("ब्रेव्ह उघडा, उन्हाळ्यात दह्याला पाणी सुटू नये "
            "म्हणून तीन उपाय शोधा आणि सारांश "
            "dahi-paani.md मध्ये जतन करा")
    plan, stub = _plan(goal, _research(
        "brave", "keep curd firm summer heat",
        "dahi-paani.md", "दह्याला पाणी"))
    assert plan.source == "model", plan.rationale
    assert len(stub.prompts) == 1
    assert plan.steps[-1].text == "दह्याला पाणी"


def test_ungrounded_label_translated_query_not_kept():
    # Invented query AND invented label: the rescue
    # rewrites the query to goal words, never keeps the
    # invented topic.
    goal = ("क्रोम उघडा, पावसाळ्यात कपड्यांना कुजट वास येऊ "
            "नये म्हणून तीन उपाय शोधा आणि सारांश "
            "kapde-vaas.md मध्ये जतन करा")
    plan, _stub = _plan(goal, _research(
        "chrome", "best ceiling fan dust cleaning",
        "kapde-vaas.md", "fan dust"))
    assert plan.source == "model", plan.rationale
    typed = [s.text for s in plan.steps
             if s.action == "type"][0]
    assert "कपड्यांना" in typed and "fan" not in typed


def test_same_script_subject_dropped_still_declined():
    # Label grounding is cross-script only: an English
    # goal whose query drops the subject declines even
    # with a stem-matching label.
    goal = ("open edge, compare three ways to keep cut "
            "mango from browning and save a summary to "
            "mango-browning.md")
    steps = _research(
        "edge", "keep fruit fresh longer",
        "mango-browning.md", "mango browning")
    stub = _Stub([json.dumps(
        {"rationale": "plan", "steps": steps})] * 2)
    plan = asyncio.run(
        GoalPlanner(privacy_router=stub).plan(goal))
    assert plan.source != "model"
    assert plan.steps == []


# ---- (3) exact recipient channel qualifier ----------------

@pytest.mark.parametrize("extra", [
    "\nPriya (Telegram)", "\nPriya {WhatsApp}",
    "\nPriya <Signal>", "\nPriya / whatsapp",
    "\nPriya @whatsapp", "\nPriya #whatsapp",
    "\nPriya: whatsapp", "\nPriya — whatsapp",
    "\nPriya | telegram",
])
def test_exact_recipient_channel_qualifier_typed(extra):
    class S(Site):
        def observe(self, _e=extra):
            obs = super().observe()
            return dataclasses.replace(
                obs, text=obs.text + _e)

    site = S()
    _draft(site)
    assert site.typed == "hi" and site.sent == [], extra


@pytest.mark.parametrize("extra", [
    "\nRahul {WhatsApp}", "\nRahul / whatsapp",
    "\nRahul @whatsapp", "\nRahul: whatsapp",
    "\nPriya (office)", "\nPriya {work}",
    "\nPriya Sharma (WhatsApp)",
])
def test_other_or_qualified_recipient_still_fenced(extra):
    class S(Site):
        def observe(self, _e=extra):
            obs = super().observe()
            return dataclasses.replace(
                obs, text=obs.text + _e)

    site = S()
    result = _draft(site)
    assert not result.ok, extra
    assert site.typed == "" and site.sent == [], extra


# ---- (4) doctor notice cap scales with budget -------------

def _install(notices):
    report = doctor_report(install={
        "kind": "source", "profile_writable": True,
        "degraded_notices": notices})
    return [c for c in report["checks"]
            if c["name"] == "install"][0]


def test_doctor_single_medium_notice_shown_whole():
    notice = ("model provider discovery failed "
              "(RuntimeError: registry unavailable); "
              "provider key states are unknown, "
              "not absent")
    assert 110 < len(notice) < 300
    install = _install([notice])
    assert install["status"] == "warn"
    assert install["detail"] == (
        "Jarvis started in a degraded state "
        f"(1 notice(s)): {notice}")
    assert "…" not in install["detail"]


def test_doctor_two_medium_notices_shown_whole():
    first = "a" * 60 + " first notice kept whole here"
    second = "b" * 60 + " second notice kept whole too"
    install = _install([first, second])
    assert first in install["detail"]
    assert second in install["detail"]
    assert "(2 notice(s))" in install["detail"]
    assert len(install["detail"]) <= 400


def test_doctor_very_long_notice_middle_truncated():
    notice = ("C:\\Users\\someone\\AppData\\Local\\Temp\\"
              + "x" * 300
              + "\\profile\\store.db was corrupt "
              "and reset empty")
    install = _install([notice])
    assert "corrupt and reset empty" in install["detail"]
    assert "…" in install["detail"]
    assert len(install["detail"]) <= 400


def test_doctor_many_notices_exact_counts():
    notices = [f"notice number {i} happened"
               for i in range(30)]
    install = _install(notices)
    assert "(30 notice(s))" in install["detail"]
    assert "more notice(s) not shown" in install["detail"]
    assert len(install["detail"]) <= 400
