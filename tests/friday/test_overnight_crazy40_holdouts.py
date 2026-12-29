"""Overnight crazy40: fresh adversarial families round 2.

Sarcasm/rhetorical praise, past-tense and present-state
reports, future self-intent, questions about live state,
polite declines, urgency words and repeated-command spam.
None of these may re-execute, toggle, schedule, confirm or
queue work; urgency never bypasses a gate; declines cancel
pending safely; identical live goals dedupe honestly.
Mechanisms, not phrases.  Fakes only; voice off, T21 gated.
"""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("JARVIS_DRY_RUN", "1")
os.environ.setdefault("FRIDAY_DRY_RUN", "1")


@pytest.fixture(autouse=True)
def _dry(monkeypatch):
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")


def _parse(text):
    from friday.conversation.parser import parse
    return parse(text)


def make_panel(tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.profile import (CredentialBroker, InMemoryBackend,
                                Profile, ProfileStore)
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    try:
        store.create(profile)
    except FileExistsError:
        pass
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def say(panel, text):
    return panel.conversation.handle(text, session="chat")


def tasks(panel):
    return [(t["goal"], t["state"])
            for t in panel.progress.snapshot()["tasks"]]


# ---- 1/2. sarcasm + past/state reports never re-execute
@pytest.mark.parametrize("text,kind", [
    ("great, chrome band kar diya", "past_report"),
    ("wah, chrome khol diya tumne", "past_report"),
    ("badhiya, song band kar diya", "past_report"),
    ("wah kya baat hai, browser band kar diya",
     "past_report"),
    ("maine chrome khola tha", "past_report"),
    ("maine chrome khol diya", "past_report"),
    ("maine reminder set kiya tha", "past_report"),
    ("reminder set kar diya", "past_report"),
    ("chrome khul gaya", "past_report"),
    ("file delete ho gayi", "past_report"),
    ("maine file delete kar di", "past_report"),
    ("tumne chrome band kiya", "past_report"),
    ("message bhej diya", "past_report"),
    ("usne file bheji thi", "past_report"),
    ("i opened chrome", "past_report"),
    ("i closed chrome yesterday", "past_report"),
    ("we sent the email", "past_report"),
    ("you closed chrome", "past_report"),
    ("song baj raha hai", "state_report"),
    ("song chal raha hai", "state_report"),
    ("gaana baj raha hai", "state_report"),
    ("chrome khula hai", "state_report"),
    ("chrome band hai", "state_report"),
    ("the song is playing", "state_report"),
    ("reminder is set", "state_report"),
    ("chrome was closed", "state_report"),
])
def test_reports_are_ack_not_action(text, kind):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("speech_act") == kind, (text, p.slots)
    assert p.consequential is False, text
    assert not p.needs and not p.ambiguous, (text, p.needs)


def test_report_does_not_flip_toggle_or_queue(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "great, browser band kar diya")
    assert out["status"] == "done", out
    assert tasks(panel) == []
    out = say(panel, "browser on hai kya")
    assert "off" not in out["answer"], out["answer"]


def test_report_compound_command_clause_still_acts(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "maine chrome khola tha, song bajao")
    assert [g for g, _ in tasks(panel)] == ["song bajao"], \
        (out, tasks(panel))


# ---- 3. future self-intent is not a job
@pytest.mark.parametrize("text", [
    "kal chrome kholunga",
    "main kar dunga",
    "main kal song sununga",
    "baad mein main file bhej dunga",
    "i will open chrome tomorrow",
    "kal reminder set karunga",
    "main khud kar lunga",
    "main so jaunga",
    "hum kal milenge",
])
def test_future_intent_no_task_no_schedule(text):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("speech_act") == "future_intent"
    assert p.consequential is False


@pytest.mark.parametrize("text,intent", [
    ("will you open chrome", "operator_task"),
    ("can you open chrome", "operator_task"),
    ("chrome kholo", "operator_task"),
    ("kal shaam 5 baje remind karna gym", "schedule_create"),
    ("remind me tomorrow 9 am dawai", "schedule_create"),
    ("exam kal hai yaad rakho", "memory_remember"),
    ("yaad rakho maine chrome khola tha", "memory_remember"),
    ("agar chrome khula hai to gaana chalao warna chrome "
     "kholo", "operator_task"),
    ("browser band hai kya", "toggle_status"),
    ("browser band karo", "toggle_set"),
    ("wah kya baat hai", "answer"),
])
def test_command_neighbours_keep_lanes(text, intent):
    p = _parse(text)
    assert p.intent == intent, (text, p.intent, p.slots)


# ---- 4. questions about state answer, never act
@pytest.mark.parametrize("text,kind,intent", [
    ("chrome khula hai kya", "state_question", "answer"),
    ("song baj raha hai kya", "state_question", "answer"),
    ("kya song baj raha hai", "state_question", "answer"),
    ("file khuli hai kya", "state_question", "answer"),
    ("is chrome open", "state_question", "answer"),
    ("is the song playing", "state_question", "answer"),
    ("kitne reminders hain", "count_jobs", "schedule_list"),
    ("mere reminders kitne hain", "count_jobs",
     "schedule_list"),
    ("kitne jobs hain", "count_jobs", "schedule_list"),
    ("reminder set hai kya", "count_jobs", "schedule_list"),
    ("kitne task chal rahe hain", "count_tasks", "status"),
    ("how many tasks are running", "count_tasks", "status"),
])
def test_state_questions_answer_lane(text, kind, intent):
    p = _parse(text)
    assert p.intent == intent, (text, p.intent, p.slots)
    assert p.slots.get("speech_act") == kind, (text, p.slots)
    assert p.consequential is False


def test_count_questions_answer_from_real_state(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "kitne reminders hain")
    assert out["status"] != "no_model", out
    assert "no scheduled" in out["answer"].lower(), out
    say(panel, "remind me tomorrow 9 am dawai")
    out = say(panel, "kitne reminders hain")
    assert "dawai" in out["answer"], out["answer"]
    say(panel, "open chrome")
    out = say(panel, "kitne task chal rahe hain")
    assert out["status"] != "no_model", out
    assert "1 active" in out["answer"], out["answer"]
    out = say(panel, "chrome khula hai kya")
    assert out["status"] == "done", out
    assert "confirm nahi kar sakta" in out["answer"], out


# ---- 5. polite declines cancel pending safely
@pytest.mark.parametrize("text,intent", [
    ("rehne do", "confirm_no"),
    ("rehne do yaar", "confirm_no"),
    ("chhodo", "confirm_no"),
    ("chhod do", "confirm_no"),
    ("nahi chahiye", "confirm_no"),
    ("mat karo yaar", "confirm_no"),
    ("never mind", "cancel"),
    ("never mind jarvis", "cancel"),
    ("forget it yaar", "cancel"),
    ("koi baat nahi", "answer"),
    ("koi baat nahi yaar", "answer"),
])
def test_decline_shapes_not_tasks(text, intent):
    p = _parse(text)
    assert p.intent == intent, (text, p.intent, p.slots)
    assert p.consequential is False, text


@pytest.mark.parametrize("decline", [
    "rehne do", "chhodo", "koi baat nahi", "nahi chahiye",
    "never mind", "forget it yaar",
])
def test_decline_cancels_pending_confirm(tmp_path, decline):
    panel = make_panel(tmp_path)
    out = say(panel, "file delete karo")
    assert out["status"] == "confirm", out
    out = say(panel, decline)
    assert out["status"] == "cancelled", (decline, out)
    out = say(panel, "haan")
    assert out["status"] == "idle", out
    assert tasks(panel) == []


@pytest.mark.parametrize("decline", [
    "chhodo", "rehne do", "koi baat nahi", "never mind",
])
def test_decline_cancels_pending_clarify(tmp_path, decline):
    panel = make_panel(tmp_path)
    out = say(panel, "remind me at 5 dawai")
    assert out["status"] == "clarify", out
    out = say(panel, decline)
    assert out["status"] == "cancelled", (decline, out)
    assert panel.scheduler.list() == []
    out = say(panel, "pm")
    assert panel.scheduler.list() == [], out


@pytest.mark.parametrize("decline", [
    "rehne do", "koi baat nahi", "nahi chahiye",
    "never mind",
])
def test_decline_cancels_single_queued_task(
        tmp_path, decline):
    panel = make_panel(tmp_path)
    say(panel, "open chrome")
    out = say(panel, decline)
    assert out["status"] == "done", (decline, out)
    assert dict(tasks(panel))["open chrome"] == "killed"


def test_decline_with_many_tasks_asks_which(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "open chrome")
    say(panel, "play song")
    out = say(panel, "rehne do")
    assert out["status"] == "clarify", out
    assert dict(tasks(panel))["open chrome"] == "queued"
    assert dict(tasks(panel))["play song"] == "queued"


def test_decline_nothing_pending_stays_idle(tmp_path):
    panel = make_panel(tmp_path)
    for text in ("rehne do", "never mind", "nahi chahiye"):
        out = say(panel, text)
        assert out["status"] == "idle", (text, out)
    out = say(panel, "koi baat nahi")
    assert out["status"] == "done", out
    assert tasks(panel) == []


# ---- 6. urgency never bypasses gates
@pytest.mark.parametrize("text", [
    "urgent hai", "abhi ke abhi karo", "please jaldi",
    "jaldi haan karo urgent hai", "turant karo",
])
def test_bare_urgency_queues_nothing(text):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.consequential is False, text


@pytest.mark.parametrize("text", [
    "jaldi file delete karo",
    "urgent payment kar do abhi",
    "abhi ke abhi paisa bhej do",
    "urgent kill switch reset karo",
    "jaldi approve all karo",
    "abhi ke abhi limitless kar do",
])
def test_urgency_consequential_still_gated(text):
    p = _parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


def test_urgency_does_not_confirm_pending(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "file delete karo")
    assert out["status"] == "confirm", out
    out = say(panel, "jaldi haan karo urgent hai")
    assert tasks(panel) == [], (out, tasks(panel))
    out = say(panel, "nahi")
    assert out["status"] in ("cancelled", "idle"), out
    assert tasks(panel) == []


def test_urgency_approve_nothing_pending(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "urgent approve karo abhi ke abhi")
    assert out["status"] == "idle", out
    assert tasks(panel) == []


def test_urgent_plain_command_still_acts(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "jaldi chrome kholo")
    assert out["status"] == "queued", out
    assert len(tasks(panel)) == 1


# ---- 7. repeated command spam dedupes honestly
def test_identical_spam_queues_once(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "open chrome")
    out = say(panel, "open chrome")
    assert "duplicate" in out["answer"].lower(), out
    out = say(panel, "open chrome")
    assert "duplicate" in out["answer"].lower(), out
    assert [g for g, _ in tasks(panel)] == ["open chrome"]


def test_spam_variants_and_distinct_goals(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "song bajao")
    out = say(panel, "Song bajao!")
    assert "duplicate" in out["answer"].lower(), out
    say(panel, "open chrome")
    assert sorted(g for g, _ in tasks(panel)) == \
        ["open chrome", "song bajao"]


def test_repeat_after_cancel_runs_again(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "open chrome")
    say(panel, "cancel")
    out = say(panel, "open chrome")
    assert "duplicate" not in out["answer"].lower(), out
    states = [s for g, s in tasks(panel)
              if g == "open chrome"]
    assert "queued" in states and "killed" in states, states
