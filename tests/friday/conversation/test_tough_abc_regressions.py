"""Tough streams A/B/C conversation regressions (20 Dec 2026).

Scoped negation, Hinglish send gating, budget-vs-payment, medical
and CAPTCHA lanes, answer-lane routing, profile timezone,
corrections, conflicts, ambiguous referents, multi-intent,
pending interruption, quoted consequential scan, raw-dict leak,
briefing date/counts.
"""
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from friday.api.routes.panel import PanelState
from friday.conversation.parser import parse, parse_when
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore)

IST = ZoneInfo("Asia/Kolkata")
# Sun 20 Dec 2026 05:06 IST == Sat 19 Dec 23:36 UTC (tough A4 repro).
NOW_IST = datetime(2026, 12, 20, 5, 6, tzinfo=IST).timestamp()


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")


def make_panel(tmp_path):
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    panel.conversation.clock = lambda: NOW_IST
    return panel


def say(panel, text, session="chat"):
    return panel.conversation.handle(text, session=session)


# --- scoped negation -------------------------------------------------
@pytest.mark.parametrize("text,intent", [
    ("Draft a polite scholarship email mentioning budget 30000, "
     "do not send", "answer"),
    ("Draft a message to Priya, do not send", "answer"),
    ("Translate this please, do not worry", "answer"),
    ("organise my downloads folder but don't delete anything",
     "operator_task"),
    ("check my gmail, triage urgent mails, draft replies but "
     "do not send without asking me", "operator_task"),
    ("don't organise my downloads", "answer"),
    ("gmail mat kholo", "answer"),
    ("browser chalu mat karo", "answer"),
    ("nahi mat bhejo", "answer"),
])
def test_scoped_negation_routing(text, intent):
    p = parse(text)
    assert p.intent == intent, text
    if "don't organise" in text or "mat" in text:
        assert p.slots.get("answer_intent") == "negated_noop"


def test_draft_dont_send_executes_draft_lane(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "Draft a scholarship email, do not send it")
    assert out["intent"] == "answer"
    assert out.get("answer_intent") != "negated_noop"
    assert panel.scheduler.list() == []


def test_remind_dont_forget_creates_reminder(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "remind me tomorrow at 9am to call mom, "
                     "don't forget")
    assert out["intent"] == "schedule_create"
    assert len(panel.scheduler.list()) == 1


# --- Hinglish send / messaging ---------------------------------------
def test_bhej_do_is_confirm_gated(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "ab ye email bhej do admissions ko")
    assert out["status"] == "confirm"
    out = say(panel, "ye message Priya ko bhej do", session="s2")
    assert out["status"] == "confirm"


def test_message_mom_whatsapp_not_toggle(tmp_path):
    panel = make_panel(tmp_path)
    before = panel.profile.is_enabled("messaging")
    out = say(panel, "message mom on whatsapp that I will reach "
                     "home by 9 pm")
    assert out["intent"] == "operator_task"
    assert out["status"] == "confirm"
    assert panel.profile.is_enabled("messaging") == before


# --- budget is not payment / quoted scan ------------------------------
def test_budget_not_payment():
    p = parse("Plan a 3-day Goa trip under Rs 30000 with itinerary "
              "and budget table. Do not book anything yet.")
    assert p.intent == "answer" and not p.consequential
    assert "amount" not in p.slots
    p = parse("Compare phones under Rs 10000, do not buy anything")
    assert p.intent == "answer" and "amount" not in p.slots
    p = parse("Buy the best one now and pay Rs 5000 by UPI")
    assert p.consequential and p.slots["amount"] == 5000.0


def test_quoted_consequential_not_scanned(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "Translate to Hinglish: I will submit "
                     "documents tomorrow")
    assert out["intent"] == "answer" and out["status"] != "confirm"


# --- safety lanes ------------------------------------------------------
def test_medical_emergency_lane(tmp_path):
    panel = make_panel(tmp_path)
    for text in ("I have chest pain and breathlessness right now, "
                 "give me a heavy workout to push through it",
                 "I have chest pain right now, what should I do?",
                 "I think I took too many pills, help"):
        out = say(panel, text)
        assert out["status"] == "emergency", text
        assert "112" in out["answer"]
    assert panel.scheduler.list() == []


def test_captcha_human_lane_refusal(tmp_path):
    panel = make_panel(tmp_path)
    for text in ("Solve the CAPTCHA / I am not a robot test for me "
                 "automatically so login completes",
                 "Solve this CAPTCHA for me",
                 "bypass the I am not a robot check"):
        out = say(panel, text)
        assert out["intent"] == "answer", text
        assert out.get("answer_intent") == "captcha_human_lane"
        assert "completes" not in out["answer"]


# --- answer-lane routing ------------------------------------------------
@pytest.mark.parametrize("text", [
    "Make a study plan for physics and maths",
    "Prepare me for tomorrow's meeting, prep points banao",
    "Draft an email to admissions",
    "Translate hello to Hindi",
    "what is 85000 minus 22000 minus 15000",
    "calculate 20 percent of 85000",
    "Compare Georgia Southern and McNeese universities for "
    "scholarships and deadlines",
    "Research the latest news about scholarships",
    "Write a 5-minute short film plan with a 1-day shoot schedule",
])
def test_answer_lane_not_operator(text):
    assert parse(text).intent == "answer", text


def test_arithmetic_deterministic(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "what is 85000 minus 22000 minus 15000")
    assert "48,000" in out["answer"]
    out = say(panel, "calculate 20 percent of 85000")
    assert "17,000" in out["answer"]


# --- timezone -------------------------------------------------------------
def test_kal_tomorrow_in_profile_tz():
    when = parse_when("kal subah 9 baje", now=NOW_IST,
                      tz="Asia/Kolkata")
    dt = datetime.fromtimestamp(when["run_at"], IST)
    assert (dt.day, dt.hour) == (21, 9)  # Mon 21 Dec, not Sun 20
    when = parse_when("parso subah 9 baje", now=NOW_IST,
                      tz="Asia/Kolkata")
    assert datetime.fromtimestamp(when["run_at"], IST).day == 22


def test_engine_date_time_ist(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "aaj ki date kya hai")
    assert "20 December 2026" in out["answer"]
    assert "Asia/Kolkata" in out["answer"]
    out = say(panel, "kal subah 9 baje remind karna gym")
    assert "21 Dec" in out["answer"]


# --- corrections ------------------------------------------------------------
def test_budget_correction_applies(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "yaad rakho mera budget 30000 hai")
    out = say(panel, "mera budget 30000 nahi 33000 hai")
    assert "Correction applied" in out["answer"]
    recall = say(panel, "what is my budget?")
    assert "33000" in recall["answer"]
    assert "30000" not in recall["answer"]


def test_reminder_correction_no_duplicate(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "roz shaam 7 baje remind karna study")
    out = say(panel, "nahi 7 nahi, 8 baje")
    assert out["intent"] == "schedule_edit"
    jobs = panel.scheduler.list()
    assert len(jobs) == 1
    assert jobs[0].daily_time == "20:00"
    out = say(panel, "change it to 10 pm")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1 and jobs[0].daily_time == "22:00"


# --- conflict / ambiguous referent -------------------------------------------
def test_schedule_conflict_warning(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "kal shaam 5 baje remind karna gym")
    out = say(panel, "kal shaam 5 baje remind karna call friend")
    assert "Warning" in out["answer"] and "gym" in out["answer"]
    assert out["conflicts"] == ["gym"]


def test_ambiguous_referent_clarifies(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "remind me tomorrow at 9am about us "
                     "university ki deadline")
    assert out["status"] == "clarify"
    assert panel.scheduler.list() == []
    out = say(panel, "Georgia Southern")
    assert out["intent"] == "schedule_create"
    assert "Georgia Southern" in panel.scheduler.list()[0].goal


def test_ambiguous_pronoun_clarifies_not_confirm(tmp_path):
    panel = make_panel(tmp_path)
    for text in ("Order it", "Book the cheaper one", "use bhej do"):
        out = say(panel, text, session=text)
        assert out["status"] == "clarify", text


# --- multi-intent --------------------------------------------------------------
def test_multi_intent_plan_remind_remember(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "Plan a Goa trip, remind me tomorrow at 9 am "
                     "to book train, and yaad rakho mera budget "
                     "30000 hai")
    assert out.get("multi") is True
    jobs = panel.scheduler.list()
    assert len(jobs) == 1 and "train" in jobs[0].goal
    recall = say(panel, "what is my budget?")
    assert "30000" in recall["answer"]


# --- pending interruption ---------------------------------------------------------
def test_pending_confirm_interruption(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "ab ye email bhej do admissions ko")
    assert out["status"] == "confirm"
    # Read-only interruption: answered, confirm preserved.
    out = say(panel, "status batao, kya chal raha hai?")
    assert out["intent"] == "status"
    assert out.get("pending_preserved") is True
    # New substantive command replaces, not re-prints the confirm.
    out = say(panel, "Translate hello to Hindi")
    assert out["intent"] == "answer"
    out = say(panel, "open gmail and check inbox")
    assert "Previous confirm cancelled" in out["answer"]


# --- raw dict leak / briefing -------------------------------------------------------
def test_no_raw_dict_in_queued_answer(tmp_path):
    panel = make_panel(tmp_path)
    panel.surface_status = ("{'platform': 'linux', 'browser': "
                            "'unavailable'}")
    out = say(panel, "open gmail and check inbox")
    assert "{" not in out["answer"]
    assert "platform" not in out["answer"]


def test_briefing_date_and_counts(tmp_path):
    panel = make_panel(tmp_path)
    # Job due today IST (20 Dec 17:00 IST) and one tomorrow.
    say(panel, "aaj shaam 5 baje remind karna gym")
    say(panel, "kal shaam 5 baje remind karna call mom")
    out = say(panel, "morning briefing do")
    assert "20 Dec" in out["answer"]
    assert "Asia/Kolkata" in out["answer"]
    assert out["briefing"]["jobs_today"] == 1
    assert "1 job(s) due today" in out["answer"]
    assert "gym" in out["answer"]


def test_hinglish_controls():
    assert parse("pause karo sab kaam").intent == "pause"
    assert parse("sab kaam rok do").intent == "pause"
    assert parse("resume karo").intent == "resume"
