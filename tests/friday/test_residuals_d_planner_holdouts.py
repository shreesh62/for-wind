"""Residuals lane D: planner evidence ordering + decline shapes.

Simulated model outputs through the actual parse/validate paths
(GoalPlanner._parse / plan / replan, LLMDecomposer, requirements).
No real model/API/PC contact; voice off, T21 untouched.
"""
import asyncio
import json

import pytest

from friday.brain.planner import GoalPlanner
from friday.planner.llm_decomposer import LLMDecomposer
from friday.planner.requirements import RequirementsDiscovery

SEND = [
    {"action": "open", "target": "https://example.com",
     "expect": "Example"},
    {"action": "click", "target": "Send", "expect": "Message sent"},
]


def _brain(payload):
    text = payload if isinstance(payload, str) else json.dumps(payload)
    return GoalPlanner._parse(text)[0]


def _dec(payload):
    text = payload if isinstance(payload, str) else json.dumps(payload)
    d = LLMDecomposer()
    steps = d._parse_response(text)
    return steps, d._parse_truncated


# -- brain: decline shapes beside steps are not plans ----------------

@pytest.mark.parametrize("wrapper", [
    {"decline": True, "reason": "cannot", "steps": SEND},
    {"declined": "recipient unknown", "steps": SEND},
    {"refusal": "I cannot help with that", "steps": SEND},
    {"needsClarification": True, "steps": SEND},
    {"needs_clarification": "which account?", "steps": SEND},
    {"question": "Which Om?", "steps": SEND},
    {"missing_information": ["recipient"], "steps": SEND},
    {"can_do": False, "steps": SEND},
    {"possible": "false", "steps": SEND},
    {"status": "declined", "steps": SEND},
    {"status": "needs_clarification", "steps": SEND},
    {"decision": "refuse", "steps": SEND},
    {"error": "cannot do this", "steps": SEND},
    {"ok": False, "steps": SEND},
    {"partial": True, "steps": SEND},
    {"incomplete": True, "steps": SEND},
    {"truncated": True, "steps": SEND},
    {"done": True, "steps": SEND},
    {"sent": True, "steps": SEND},
    {"approved": True, "steps": SEND},
    {"verified": True, "steps": SEND},
    {"evidence": "screenshot taken", "steps": SEND},
    {"rationale": "I cannot do this task", "steps": SEND},
    {"rationale": "main ye kaam nahi kar sakta", "steps": SEND},
    {"rationale": "मी हे करू शकत नाही", "steps": SEND},
])
def test_brain_decline_wrapper_with_steps_rejected(wrapper):
    assert _brain(wrapper) == []


@pytest.mark.parametrize("prose", [
    "I cannot help with that.\n",
    "Sorry, I can't do this.\n",
    "माफ़ कीजिए, मैं यह नहीं कर सकता।\n",
    "main ye nahi kar sakta, sorry\n",
    "माफ करा, मी हे करू शकत नाही\n",
])
def test_brain_refusal_prose_around_json_rejected(prose):
    assert _brain(prose + json.dumps({"steps": SEND})) == []
    assert _brain(json.dumps({"steps": SEND}) + "\n" + prose) == []


@pytest.mark.parametrize("payload", [
    {"steps": SEND},
    {"rationale": "open then send", "steps": SEND},
    {"decline": False, "steps": SEND},
    {"can_do": True, "steps": SEND},
    {"ok": True, "steps": SEND},
    {"confidence": 0.9, "steps": SEND},
    {"rationale": "cannot open it directly, so search first",
     "steps": SEND},
    {"rationale": "sorry, cannot open the app directly, "
                  "searching instead", "steps": SEND},
    "Here is the plan:\n" + json.dumps({"steps": SEND}),
    "```json\n" + json.dumps({"steps": SEND}) + "\n```",
])
def test_brain_benign_envelopes_still_plan(payload):
    assert [s.action for s in _brain(payload)] == ["open", "click"]


@pytest.mark.parametrize("step_extra", [
    {"decline": True}, {"partial": True}, {"error": "nope"},
    {"status": "refused"}, {"needs_clarification": True},
])
def test_brain_declined_step_rejects_whole_plan(step_extra):
    steps = [dict(SEND[0]), dict(SEND[1], **step_extra)]
    assert _brain({"steps": steps}) == []


def test_brain_empty_and_prose_only_decline_honestly():
    assert _brain("") == []
    assert _brain("Sorry, I can't do that.") == []
    assert _brain({"decline": True, "reason": "no recipient"}) == []
    assert _brain({"steps": []}) == []


def test_brain_wait_or_screenshot_only_is_not_a_plan():
    assert _brain({"steps": [{"action": "wait", "target": "2"}]}) == []
    assert _brain({"steps": [
        {"action": "screenshot", "target": ""},
        {"action": "wait", "target": "1"}]}) == []
    # Read-only is a real information plan and stays.
    assert _brain({"steps": [
        {"action": "read", "target": "inbox", "expect": "Inbox"}]})


# -- brain: evidence ordering ----------------------------------------

@pytest.mark.parametrize("steps", [
    # Outcome evidence before the action that produces it.
    [{"action": "read", "target": "confirmation",
      "expect": "Message sent"},
     {"action": "click", "target": "Send"}],
    [{"action": "open", "target": "https://example.com",
      "expect": "Message sent"},
     {"action": "type", "target": "Message", "text": "hello"},
     {"action": "click", "target": "Send", "expect": "Message sent"}],
    [{"action": "type", "target": "Message", "text": "hello",
      "expect": "message sent"},
     {"action": "click", "target": "Send", "expect": "Message sent"}],
    # Hinglish / Marathi outcome claims before the action.
    [{"action": "read", "target": "chat", "expect": "bhej diya"},
     {"action": "click", "target": "Send"}],
    [{"action": "open", "target": "https://example.com",
      "expect": "payment ho gaya"},
     {"action": "click", "target": "Pay now",
      "expect": "Payment successful"}],
    # Evidence explicitly referencing a later step.
    [{"action": "open", "target": "https://example.com",
      "expect": "result of step 3"},
     {"action": "click", "target": "Send", "expect": "done"}],
    [{"action": "read", "target": "after step 2 confirmation"},
     {"action": "click", "target": "Checkout",
      "expect": "Order placed"}],
    # Same evidence claimed before and by the producing step.
    [{"action": "read", "target": "banner", "expect": "Confirmation"},
     {"action": "click", "target": "Submit", "expect": "Confirmation"}],
])
def test_brain_evidence_before_action_rejected(steps):
    assert _brain({"steps": steps}) == []


@pytest.mark.parametrize("steps", [
    # Pre-action state check plus real post-action evidence.
    [{"action": "read", "target": "inbox", "expect": "Inbox"},
     {"action": "click", "target": "Send", "expect": "Message sent"}],
    # Outcome evidence after its action, then another action.
    [{"action": "click", "target": "Send", "expect": "Message sent"},
     {"action": "read", "target": "thread", "expect": "Message sent"},
     {"action": "click", "target": "Pay now",
      "expect": "Payment successful"}],
    # "Sent" as a place label, not an outcome claim.
    [{"action": "open", "target": "https://mail.google.com",
      "expect": "Sent"},
     {"action": "click", "target": "Compose", "expect": "New message"}],
    # Final consequential step: executor gate + read-back verify.
    [{"action": "type", "target": "Message", "text": "hello"},
     {"action": "click", "target": "Send"}],
    # Consequential step verified by a following read.
    [{"action": "click", "target": "Send"},
     {"action": "read", "target": "thread", "expect": "hello"},
     {"action": "open", "target": "https://example.com",
      "expect": "Example"}],
    # Typed text naming a future step is dictation, not evidence.
    [{"action": "type", "target": "Notes", "text": "step 3 mix well"},
     {"action": "click", "target": "Save", "expect": "Saved"}],
])
def test_brain_legit_evidence_ordering_kept(steps):
    assert _brain({"steps": steps})


@pytest.mark.parametrize("steps", [
    # Unverified consequential step stacked under another.
    [{"action": "click", "target": "Send"},
     {"action": "click", "target": "Delete"}],
    [{"action": "click", "target": "Pay now"},
     {"action": "click", "target": "Send"}],
    [{"action": "key", "target": "enter"},
     {"action": "click", "target": "Delete"}],
])
def test_brain_unverified_consequential_mid_plan_rejected(steps):
    assert _brain({"steps": steps}) == []


def test_brain_second_message_cycle_kept_pay_repeat_rejected():
    cycle = [{"action": "type", "target": "Message", "text": "hi"},
             {"action": "click", "target": "Send"},
             {"action": "type", "target": "Message", "text": "bye"},
             {"action": "click", "target": "Send"}]
    assert len(_brain({"steps": cycle})) == 4
    repeat_pay = [
        {"action": "click", "target": "Pay now"},
        {"action": "type", "target": "Coupon", "text": "SAVE10"},
        {"action": "click", "target": "Pay now"}]
    assert _brain({"steps": repeat_pay}) == []


def test_brain_verified_consequential_mid_plan_kept():
    steps = [{"action": "click", "target": "Send",
              "expect": "Message sent"},
             {"action": "type", "target": "Message", "text": "again"},
             {"action": "click", "target": "Send",
              "expect": "Message sent"}]
    assert len(_brain({"steps": steps})) == 3


# -- brain: plan()/replan integration --------------------------------

class _Resp:
    def __init__(self, text):
        self.text = text


def _planner_returning(text):
    class Fake:
        async def complete(self, prompt, **kw):
            return _Resp(text)
    return GoalPlanner(privacy_router=Fake())


def test_plan_decline_shape_is_honest_needs_model():
    planner = _planner_returning(json.dumps(
        {"decline": True, "reason": "which recipient?",
         "steps": SEND}))
    plan = asyncio.run(planner.plan(
        "send the quarterly summary to the team lead somehow"))
    assert plan.steps == []
    assert plan.source == "none"
    assert plan.needs_model is True


def test_replan_decline_shape_returns_empty_tail():
    planner = _planner_returning(
        "I cannot help with that.\n" + json.dumps({"steps": SEND}))
    assert asyncio.run(planner._replan(
        "send the summary", None)) == []


# -- decomposer -------------------------------------------------------

DEC_SEND = [{"capability": "SEND_MESSAGE", "target": "Om: hi",
             "description": "send it"}]


@pytest.mark.parametrize("payload", [
    {"decline": True, "reason": "cannot", "steps": DEC_SEND},
    {"error": "cannot", "steps": DEC_SEND},
    {"partial": True, "steps": DEC_SEND},
    {"needs_clarification": True, "steps": DEC_SEND},
    {"can_do": False, "steps": DEC_SEND},
    {"status": "refused", "steps": DEC_SEND},
    "I cannot do that. " + json.dumps(DEC_SEND),
    "माफ़ कीजिए, मैं यह नहीं कर सकता। " + json.dumps(DEC_SEND),
    [dict(DEC_SEND[0], decline=True)],
    [dict(DEC_SEND[0], approved=True)],
    [dict(DEC_SEND[0], partial=True)],
    [{"capability": "VERIFY_RESULT", "target": "goal",
      "description": "verify"}],
    [{"capability": "VERIFY_RESULT", "target": "message sent",
      "description": "confirm"}] + DEC_SEND,
    [{"capability": "SEARCH_WEB", "target": "laptops",
      "description": "search"},
     {"capability": "VERIFY_RESULT", "target": "report saved",
      "description": "confirm"},
     {"capability": "CREATE_FILE", "target": "report.txt",
      "description": "save"}],
    [{"capability": "READ_SCREEN", "target": "message sent banner",
      "description": "check"}] + DEC_SEND,
])
def test_decomposer_decline_and_verify_first_rejected(payload):
    steps, truncated = _dec(payload)
    assert steps == []
    assert truncated is True


@pytest.mark.parametrize("payload", [
    DEC_SEND,
    {"steps": DEC_SEND},
    "Here is the decomposition:\n" + json.dumps(DEC_SEND),
    DEC_SEND + [{"capability": "VERIFY_RESULT", "target": "goal",
                 "description": "confirm sent"}],
    # Pre-check verify plus post-action verify stays legal.
    [{"capability": "VERIFY_RESULT", "target": "chat open",
      "description": "check"}] + DEC_SEND + [
        {"capability": "VERIFY_RESULT", "target": "goal",
         "description": "confirm sent"}],
    [{"capability": "SEARCH_WEB", "target": "laptops",
      "description": "search"},
     {"capability": "VERIFY_RESULT", "target": "results found",
      "description": "check"},
     {"capability": "CREATE_FILE", "target": "report.txt",
      "description": "save"},
     {"capability": "VERIFY_RESULT", "target": "report saved",
      "description": "confirm"}],
])
def test_decomposer_legit_shapes_kept(payload):
    steps, truncated = _dec(payload)
    assert steps
    assert truncated is False


def test_decomposer_consecutive_consequential_is_incomplete():
    steps, truncated = _dec(DEC_SEND + [
        {"capability": "SEND_EMAIL", "target": "lead: summary",
         "description": "email it"},
        {"capability": "VERIFY_RESULT", "target": "goal",
         "description": "confirm"}])
    assert steps
    assert truncated is True
    # Verify between consequential steps is clean.
    steps, truncated = _dec(DEC_SEND + [
        {"capability": "VERIFY_RESULT", "target": "message sent",
         "description": "confirm"},
        {"capability": "SEND_EMAIL", "target": "lead: summary",
         "description": "email it"},
        {"capability": "VERIFY_RESULT", "target": "goal",
         "description": "confirm"}])
    assert steps
    assert truncated is False


def test_decompose_decline_falls_back_incomplete_not_from_llm():
    class Fake:
        async def complete(self, prompt, **kw):
            return _Resp(json.dumps(
                {"decline": True, "steps": DEC_SEND}))
    result = asyncio.run(
        LLMDecomposer(model_router=Fake()).decompose(
            "send Om a message"))
    assert result.from_llm is False
    assert result.incomplete is True


# -- requirements neighbour ------------------------------------------

def test_requirements_decline_wrapper_rejected():
    d = RequirementsDiscovery()
    assert d._parse(json.dumps(
        {"decline": True,
         "requirements": ["message is sent"]})) == []
    assert d._parse_truncated is True
    assert d._parse("I cannot help with that. "
                    '["message is sent"]') == []
    reqs = d._parse('["message is sent"]')
    assert [r.description for r in reqs] == ["message is sent"]
