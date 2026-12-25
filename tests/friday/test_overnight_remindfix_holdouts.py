"""Overnight remind-compound holdouts (2026-12-25).

A reminder head scopes its whole content, however compound
and wherever the time sits ("remind me tomorrow 9am to open
chrome and play a song" is one job, not schedule+queue);
a bare trailing "don't forget / mat bhoolna" is emphasis on
that reminder; and "don't forget (to) X" / "mat bhoolna X"
is itself a reminder request, never a negated no-op.
Genuine compounds still decompose: a substantive clause
before the head, or a new lane ("and remember...") after it.
"""
from __future__ import annotations

import pytest


def _parse(text, **kw):
    from friday.conversation.parser import parse
    return parse(text, **kw)


@pytest.fixture()
def panel(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile, ProfileStore)
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


@pytest.mark.parametrize("text", [
    "remind me tomorrow 9am to open chrome and play a song",
    "remind me at 9am tomorrow to open chrome and play a song",
    "tomorrow 9am remind me to open chrome and play a song",
    "don't forget to open chrome and play a song tomorrow 9am",
    "tomorrow 9am don't forget to open chrome and play a song",
    "kal subah 9 baje yaad dilana ki chrome kholo aur "
    "gaana bajao",
    "mat bhoolna kal 9am chrome kholna aur gaana bajana",
    "remind me every monday and friday at 6pm to backup "
    "and check mail",
])
def test_reminder_scope_compound_content_not_split(panel, text):
    out = panel.conversation.handle(text)
    jobs = panel.scheduler.list()
    assert not out.get("multi"), out
    assert out["intent"] == "schedule_create", out
    assert jobs, out
    assert " and " in jobs[0].goal or " aur " in jobs[0].goal, \
        jobs[0].goal


@pytest.mark.parametrize("text", [
    "remind me tomorrow at 9am to call mom, don't forget",
    "remind me tomorrow 9am to call mom and don't forget",
    "remind me tomorrow 9am to call mom, mat bhoolna",
])
def test_bare_dont_forget_tail_is_emphasis(panel, text):
    out = panel.conversation.handle(text)
    assert out["intent"] == "schedule_create", out
    assert not out.get("multi"), out
    jobs = panel.scheduler.list()
    assert len(jobs) == 1 and jobs[0].goal == "call mom", out


def test_dont_forget_tail_adds_to_same_reminder(panel):
    out = panel.conversation.handle(
        "remind me tomorrow 9am to call mom, "
        "don't forget to buy milk")
    assert out["intent"] == "schedule_create", out
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, out
    assert "call mom" in jobs[0].goal
    assert "buy milk" in jobs[0].goal


@pytest.mark.parametrize("text,goal", [
    ("don't forget to call mom tomorrow at 9am", "call mom"),
    ("do not forget to submit the form tomorrow 9am",
     "submit the form"),
    ("never forget my keys tomorrow 9am", "my keys"),
    ("please don't forget to call mom tomorrow 9am",
     "call mom"),
    ("kal 9am mat bhoolna mom ko call karna", "mom ko call"),
    ("bhoolna mat kal 9am mom ko call karna", "mom ko call"),
])
def test_dont_forget_head_creates_reminder(text, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert goal in p.slots["goal"], p.slots
    assert p.slots["when"]["kind"] == "once", p.slots


def test_dont_forget_without_time_asks_when(panel):
    out = panel.conversation.handle("don't forget to call mom")
    assert out["intent"] == "schedule_create", out
    assert out["status"] == "clarify", out
    assert panel.scheduler.list() == []


@pytest.mark.parametrize("text", [
    "don't forget",
    "don't forget it",
    "don't organise my downloads",
    "gmail mat kholo",
])
def test_bare_negation_still_noop(text):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "negated_noop", p.slots


def test_clause_before_reminder_still_splits(panel):
    out = panel.conversation.handle(
        "open chrome and remind me tomorrow 9am to play a song")
    assert out.get("multi") is True, out
    jobs = panel.scheduler.list()
    assert len(jobs) == 1 and jobs[0].goal == "play a song", out
    assert "open chrome" in out["answer"], out


def test_embedded_dont_forget_with_time_splits(panel):
    out = panel.conversation.handle(
        "open chrome, don't forget to call mom tomorrow 9am")
    assert out.get("multi") is True, out
    jobs = panel.scheduler.list()
    assert len(jobs) == 1 and jobs[0].goal == "call mom", out
    assert "open chrome" in out["answer"], out


def test_remind_plus_remember_still_splits(panel):
    out = panel.conversation.handle(
        "remind me in 75 seconds to drink water, and remember "
        "that my code word is mango")
    assert out.get("multi") is True, out
    jobs = panel.scheduler.list()
    assert len(jobs) == 1 and jobs[0].goal == "drink water", out
    assert "mango" in out["answer"], out


def test_remember_plus_dont_forget_still_splits(panel):
    out = panel.conversation.handle(
        "remember that my code word is mango and don't forget "
        "to drink water tomorrow 9am")
    assert out.get("multi") is True, out
    jobs = panel.scheduler.list()
    assert len(jobs) == 1 and jobs[0].goal == "drink water", out
    assert "mango" in out["answer"], out


def test_dont_forget_constraint_without_time_stays_scoped(panel):
    out = panel.conversation.handle(
        "draft an email, don't forget to attach the file")
    assert out["intent"] == "answer", out
    assert not out.get("multi"), out
    assert panel.scheduler.list() == []
