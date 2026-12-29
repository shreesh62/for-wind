"""Prod2-c holdouts (2026-12-29 live free-key audit defects).

Mocked transport only: no real keys, no network, zero quota.
Live evidence: a Marathi Devanagari save-to-file goal got a
research-only plan accepted as source=model (file-output gate
read only English/Hinglish verbs, and "ईमेल पाठवू नका" stayed
positive text); an escalation packet retaining "code word is
[redacted] and password=[redacted]" made the model refuse the
whole task. Fixes are general; these holdouts use unseen
wordings/shapes.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from friday.brain.planner import GoalPlanner
from friday.escalation.core import (
    ContextItem, EscalationRequest, build_packet)
from friday.planner._constraints import (
    positive_text, prohibited_categories, prohibited_text)

_RESEARCH_ONLY = json.dumps({"rationale": "search first", "steps": [
    {"action": "open", "target": "https://www.google.com",
     "text": "", "expect": "search page"},
    {"action": "read", "target": "page", "text": "",
     "expect": "tips visible"}]})


class _Router:
    def __init__(self, text):
        self.text = text

    async def complete(self, prompt, privacy=None, capability=None,
                       system_prompt=""):
        return SimpleNamespace(text=self.text, finish_reason="stop")


def _plan(goal, model_text=_RESEARCH_ONLY):
    return asyncio.run(
        GoalPlanner(privacy_router=_Router(model_text)).plan(goal))


# ---- Devanagari negation split -------------------------------------

def test_marathi_naka_prohibition_split_and_categorised():
    goal = "बागकामाच्या टिप्स शोधा आणि कोणालाही संदेश पाठवू नका"
    assert "पाठवू नका" not in positive_text(goal)
    assert "टिप्स शोधा" in positive_text(goal)
    assert "communicate" in prohibited_categories(goal)


def test_hindi_mat_prohibition_split():
    goal = "बागवानी के टिप्स खोजो और किसी को ईमेल मत भेजो"
    assert "मत भेजो" not in positive_text(goal)
    assert "टिप्स खोजो" in positive_text(goal)
    assert "communicate" in prohibited_categories(goal)


def test_hindi_nahi_infinitive_prohibition_split():
    assert positive_text("ईमेल नहीं भेजना") == ""
    assert "communicate" in prohibited_categories(
        "ईमेल नहीं भेजना")


def test_mat_as_opinion_noun_stays_positive():
    assert "मत बताओ" in positive_text("अपना मत बताओ")
    assert "मतदान" in positive_text("मतदान करा")


def test_marathi_nahi_statement_stays_positive():
    # नाही = "is not" (a statement), not a prohibition.
    assert "नाही" in positive_text("फाइल नाही आहे")


def test_devanagari_payment_prohibition_categorised():
    goal = "टिप्स शोधा, पैसे देऊ नका"
    assert "payment" in prohibited_categories(goal)
    assert "पैसे" not in positive_text(goal)


# ---- file-output completeness gate, Indic shapes -------------------

def test_marathi_file_goal_without_write_step_rejected():
    plan = _plan(
        "बागकामाच्या टिप्स ऑनलाइन शोधा आणि सारांश "
        "bagkam.md या फाइलमध्ये जतन करा. कोणालाही ईमेल "
        "पाठवू नका.")
    assert plan.source == "none" and plan.steps == []
    assert "omitted the file" in plan.rationale


def test_hindi_file_goal_without_write_step_rejected():
    plan = _plan(
        "बागवानी के टिप्स खोजो और सारांश bagwani.md फ़ाइल "
        "में सहेजो, किसी को ईमेल मत भेजो")
    assert plan.source == "none" and plan.steps == []


def test_roman_marathi_file_goal_without_write_step_rejected():
    plan = _plan("bagkam tips shodha ani summary file banav, "
                 "email pathvu nako")
    assert plan.source == "none" and plan.steps == []


def test_marathi_prohibited_file_not_gated():
    plan = _plan("टिप्स शोधा, फाइल जतन करू नका")
    assert "omitted the file" not in plan.rationale


def test_hindi_prohibited_file_not_gated():
    plan = _plan("टिप्स खोजो, कोई फ़ाइल मत बनाओ")
    assert "omitted the file" not in plan.rationale


def test_marathi_open_existing_file_not_gated():
    plan = _plan("डेस्कटॉपवरील सारांश फाइल उघडा आणि पहिले "
                 "शीर्षक वाचा")
    assert "omitted the file" not in plan.rationale


def test_marathi_file_goal_with_write_step_accepted():
    text = json.dumps({"rationale": "ok", "steps": [
        {"action": "open", "target": "https://www.google.com",
         "text": "", "expect": "search"},
        {"action": "write_file", "target": "bagkam.md",
         "text": "सारांश", "expect": "file exists"}]})
    plan = _plan(
        "बागकामाच्या टिप्स शोधा आणि सारांश bagkam.md "
        "फाइलमध्ये जतन करा", text)
    assert plan.source == "model" and len(plan.steps) == 2


# ---- escalation packet credential-mention clauses ------------------

def test_packet_drops_credential_mention_clauses():
    req = EscalationRequest(
        goal="Explain why quicksort averages O(n log n); my "
             "code word is blue-falcon-7 and password is "
             "syntheticpass9",
        kind="critical_reasoning", difficulty=90,
        verify_terms=["pivot", "partition"])
    packet = build_packet(req, "claude")
    assert "blue-falcon-7" not in packet.prompt
    assert "syntheticpass9" not in packet.prompt
    assert "code word" not in packet.prompt
    assert "password" not in packet.prompt
    assert "quicksort" in packet.prompt


def test_packet_keeps_password_topic_goal():
    req = EscalationRequest(
        goal="Explain password hashing and salting",
        kind="general")
    packet = build_packet(req, "claude")
    # redact() itself eats "hashing" as a password value
    # (pre-existing over-redaction); the clause-drop must at
    # least keep the topic instead of dropping the clause.
    assert "password" in packet.goal
    assert "salting" in packet.goal


def test_packet_all_credential_goal_stays_redacted():
    req = EscalationRequest(
        goal="My password is syntheticpass9", kind="general")
    packet = build_packet(req, "claude")
    assert "syntheticpass9" not in packet.prompt
    assert "[redacted]" in packet.prompt


def test_packet_context_credential_clause_dropped():
    req = EscalationRequest(
        goal="Explain binary search", kind="general",
        context=[ContextItem(
            "public note",
            "Sorted arrays allow halving. My token is "
            "synthetictoken123456",
            "public", 0.9)])
    packet = build_packet(req, "claude")
    assert "halving" in packet.prompt
    assert "token" not in packet.prompt
    assert "synthetictoken123456" not in packet.prompt


# ---- adapter free/groq guards, unseen ids --------------------------

def test_adapter_guards_refuse_locally():
    from friday.router.adapter import OpenAIAdapter
    from friday.router.providers import ProviderRegistry, Role
    calls = []

    def transport(*args):
        calls.append(args)
        raise AssertionError("transport must not be called")

    reg = ProviderRegistry()
    for pid, model in [
            ("openrouter", "somevendor/model-x"),       # paid
            ("openrouter", "somevendor/model-x:free"),  # unprobed
            ("nvidia", "groq/llama-9-70b")]:            # groq
        spec = reg.get(pid)
        adapter = OpenAIAdapter(
            spec, spec.base_url, transport,
            headers_fn=lambda: {"Authorization": "Bearer x"})
        try:
            adapter.build_chat_payload(
                model, [{"role": "user", "content": "hi"}],
                role=Role.PLANNER)
        except ValueError:
            pass
        else:  # pragma: no cover - failure path
            raise AssertionError(f"guard built payload: {model}")
    assert calls == []
