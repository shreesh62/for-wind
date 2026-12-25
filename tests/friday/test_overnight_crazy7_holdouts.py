"""Overnight crazy round 7 holdouts (2026-12-25).

Fresh unseen: clock-word past/to + numeric/bare-ordinal dates +
article durations, million/dozen/Hindi-fraction/mod arithmetic,
timer/photo/memory-label parser lanes, planner file-op
fake-complete + read/send prohibition shapes, progress
approval/re-plan/next-step honesty. Mechanisms, not phrases.
Fakes only; voice off, T21 gated.
"""
from __future__ import annotations

import datetime
import os

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
# Friday 2026-12-25 10:00 IST.
NOW = datetime.datetime(2026, 12, 25, 10, 0, tzinfo=IST).timestamp()


def _parse(text, **kw):
    from friday.conversation.parser import parse
    kw.setdefault("now", NOW)
    kw.setdefault("tz", "Asia/Kolkata")
    return parse(text, **kw)


def _ist(ts):
    return datetime.datetime.fromtimestamp(ts, IST)


# ------------- A. clock words / dates / article durations
@pytest.mark.parametrize("text,expected,goal", [
    ("remind me at half past 5 pm to call mom",
     (2026, 12, 25, 17, 30), "call mom"),
    ("remind me at quarter to 6 pm to call mom",
     (2026, 12, 25, 17, 45), "call mom"),
    ("remind me at quarter past 5 pm to call mom",
     (2026, 12, 25, 17, 15), "call mom"),
    ("remind me at twenty past five pm to call mom",
     (2026, 12, 25, 17, 20), "call mom"),
    ("remind me at ten to six pm to call mom",
     (2026, 12, 25, 17, 50), "call mom"),
    ("remind me on the 15th at 9am to pay rent",
     (2027, 1, 15, 9, 0), "pay rent"),
    ("remind me on 15/01 at 9am to pay rent",
     (2027, 1, 15, 9, 0), "pay rent"),
    ("remind me on 15-01-2027 at 9am to pay rent",
     (2027, 1, 15, 9, 0), "pay rent"),
    ("remind me on 28/12/2026 at 9am to pay rent",
     (2026, 12, 28, 9, 0), "pay rent"),
])
def test_clock_word_and_numeric_date_exact(text, expected, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    when = p.slots["when"]
    assert when["kind"] == "once", (text, p.slots)
    got = _ist(when["run_at"])
    assert (got.year, got.month, got.day, got.hour,
            got.minute) == expected, (text, got, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text,hour,minute", [
    ("remind me at half past five to call mom", 5, 30),
    ("remind me at quarter to six to call mom", 5, 45),
    ("remind me at quarter past five to call mom", 5, 15),
])
def test_clock_word_without_meridiem_asks_ampm(text, hour, minute):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    when = p.slots["when"]
    assert when["kind"] == "ambiguous", (text, p.slots)
    assert when["hour"] == hour and when["minute"] == minute, \
        (text, p.slots)
    assert p.slots["goal"] == "call mom", (text, p.slots)


@pytest.mark.parametrize("text", [
    "remind me on 31/02/2027 at 9am to pay rent",
    "remind me on 32/01/2027 at 9am to pay rent",
])
def test_numeric_nonexistent_date_asks_never_schedules(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"]["kind"] == "ambiguous", (text, p.slots)
    assert "run_at" not in p.slots["when"], (text, p.slots)


@pytest.mark.parametrize("text,seconds,goal", [
    ("remind me in a week to pay bill", 7 * 86400, "pay bill"),
    ("remind me in a day to call mom", 86400, "call mom"),
    ("remind me in one and a half hours to call mom", 5400,
     "call mom"),
    ("remind me in two and a half hours to call mom", 9000,
     "call mom"),
    ("remind me in three quarters of an hour to call mom", 2700,
     "call mom"),
])
def test_article_and_mixed_word_durations_exact(text, seconds, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    when = p.slots["when"]
    assert when["kind"] == "once", (text, p.slots)
    assert when["run_at"] == NOW + seconds, (text, when)
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text,when,goal", [
    ("remind me hourly to drink water",
     {"kind": "interval", "interval_seconds": 3600},
     "drink water"),
    ("remind me weekly on monday at 9am to backup",
     {"kind": "weekly", "weekday": 0, "daily_time": "09:00"},
     "backup"),
    ("remind me on 1st of every month at 9am to pay rent",
     {"kind": "monthly", "month_day": 1, "daily_time": "09:00"},
     "pay rent"),
])
def test_recurrence_goal_has_no_timing_leak(text, when, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"] == when, (text, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


# ------------- B. arithmetic scales / fractions / mod / units
@pytest.mark.parametrize("text,result", [
    ("2 million plus 3 million", 5000000.0),
    ("one million plus two million", 3000000.0),
    ("5 billion plus 5 billion", 10000000000.0),
    ("ek arab plus ek crore", 1010000000.0),
    ("5 dozen plus 2 dozen", 84.0),
    ("aadha dozen kitna", 6.0),
    ("saadhe paanch plus saadhe paanch", 11.0),
    ("dhaai plus dhaai", 5.0),
    ("paune do plus paune do", 3.5),
    ("sava do plus sava do", 4.5),
    ("dedh plus dedh", 3.0),
    ("aadha plus aadha", 1.0),
    ("10 mod 3", 1.0),
    ("10 mod 3 kitna", 1.0),
    ("how many seconds in an hour", 3600.0),
    ("how many minutes in a day", 1440.0),
    ("how many hours in a week", 168.0),
    ("how many days in a week", 7.0),
])
def test_scale_fraction_mod_unit_arithmetic(text, result):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "arithmetic", \
        (text, p.slots)
    assert p.slots.get("result") == result, (text, p.slots)


def test_mod_neighbour_word_is_not_operator():
    p = _parse("modern art kya hai")
    assert p.intent == "answer", (p.intent, p.slots)
    assert p.slots.get("answer_intent") == "question", p.slots


# ------------- C. timer / photo / memory label lanes
@pytest.mark.parametrize("text,seconds", [
    ("set a timer for 10 minutes", 600),
    ("set timer 5 minutes", 300),
    ("timer lagao 10 minute ka", 600),
    ("10 minute ka timer lagao", 600),
])
def test_timer_is_scheduled_once_exact(text, seconds):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": NOW + seconds}, \
        (text, p.slots)
    assert p.slots["goal"] == "timer", (text, p.slots)


def test_timer_question_neighbour_stays_question():
    p = _parse("timer kya hota hai")
    assert p.intent == "answer", (p.intent, p.slots)
    assert p.slots.get("answer_intent") == "question", p.slots


@pytest.mark.parametrize("text", [
    "photo khicho", "tasveer lo", "selfie lo",
    "photo kheecho", "tasveer kheecho",
])
def test_capture_variants_are_operator(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.slots.get("goal") == text, (text, p.slots)


@pytest.mark.parametrize("text,stored", [
    ("mera naam yaad rakho shreesh hai", "mera naam shreesh hai"),
    ("mera birthday yaad rakho 1 january hai",
     "mera birthday 1 january hai"),
    ("mera pin code yaad rakho 400601",
     "mera pin code 400601 hai"),
])
def test_memory_label_value_never_doubles_copula(text, stored):
    p = _parse(text)
    assert p.intent == "memory_remember", (text, p.intent, p.slots)
    assert p.slots.get("text") == stored, (text, p.slots)


def test_note_down_is_memory_remember():
    p = _parse("note down meeting tomorrow")
    assert p.intent == "memory_remember", (p.intent, p.slots)
    assert p.slots.get("text") == "meeting tomorrow", p.slots


# ------------- D. planner file-op fake-complete
def _caps(goal):
    from friday.planner.operator_planner import OperatorPlanner
    plan = OperatorPlanner().plan(goal)
    return plan, [(s.capability, s.target) for s in plan.steps]


@pytest.mark.parametrize("goal", [
    "Compress report.pdf into a zip",
    "Print report.pdf",
    "Convert report.docx to pdf",
    "Split report.pdf into pages",
    "Unzip backup.zip",
    "Merge a.pdf and b.pdf",
    "Backup photos folder to drive",
])
def test_file_op_without_capability_is_incomplete_never_generate(
        goal):
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(goal)
    assert not any(c is ToolCapability.GENERATE_TEXT
                   for c, _ in caps), (goal, caps)
    assert plan.incomplete is True, (goal, caps)


def test_upload_file_is_upload_capability():
    from friday.tools.registry import ToolCapability
    _plan, caps = _caps("Upload report.pdf to drive")
    assert any(c is ToolCapability.UPLOAD_FILE
               for c, _ in caps), caps
    assert not any(c is ToolCapability.GENERATE_TEXT
                   for c, _ in caps), caps


def test_send_file_attachment_is_not_generate_text():
    from friday.tools.registry import ToolCapability
    _plan, caps = _caps("Send report.pdf on whatsapp to mom")
    assert any(c is ToolCapability.SEND_MESSAGE
               for c, _ in caps), caps
    assert not any(c is ToolCapability.GENERATE_TEXT
                   for c, _ in caps), caps


def test_write_report_neighbour_still_generates():
    from friday.tools.registry import ToolCapability
    _plan, caps = _caps("Write a report on rainfall")
    assert any(c is ToolCapability.GENERATE_TEXT
               for c, _ in caps), caps


# ------------- E. planner read / prohibition shapes
def test_read_emails_is_never_send():
    from friday.tools.registry import ToolCapability
    plan, caps = _caps("Read my emails")
    assert not any(c in (ToolCapability.SEND_MESSAGE,
                         ToolCapability.SEND_EMAIL)
                   for c, _ in caps), caps
    assert plan.incomplete is True, caps


def test_search_files_is_not_web_search():
    from friday.tools.registry import ToolCapability
    plan, caps = _caps("Search files for report")
    assert not any(c in (ToolCapability.SEARCH_WEB,
                         ToolCapability.EXTRACT_WEB_CONTENT,
                         ToolCapability.GENERATE_TEXT)
                   for c, _ in caps), caps
    assert plan.incomplete is True, caps


def test_open_downloads_folder_is_not_download():
    from friday.tools.registry import ToolCapability
    _plan, caps = _caps("Open downloads folder")
    assert not any(c in (ToolCapability.DOWNLOAD_FILE,
                         ToolCapability.NAVIGATE_URL)
                   for c, _ in caps), caps


def test_email_do_not_send_is_draft_never_send():
    from friday.tools.registry import ToolCapability
    _plan, caps = _caps("Email mom do not send yet just draft")
    assert any(c is ToolCapability.GENERATE_TEXT
               for c, _ in caps), caps
    assert not any(c in (ToolCapability.SEND_MESSAGE,
                         ToolCapability.SEND_EMAIL)
                   for c, _ in caps), caps


def test_open_app_and_play_is_not_navigate_url():
    from friday.tools.registry import ToolCapability
    plan, caps = _caps("Open spotify and play yellow")
    assert not any(c is ToolCapability.NAVIGATE_URL
                   for c, _ in caps), caps
    assert plan.incomplete is True, caps


def test_search_web_neighbour_still_searches():
    from friday.tools.registry import ToolCapability
    _plan, caps = _caps("Search cats on the web")
    assert any(c is ToolCapability.SEARCH_WEB
               for c, _ in caps), caps


# ------------- F. progress approval / re-plan / next step
def _tracker():
    from friday.overlay.progress import ProgressTracker
    tracker = ProgressTracker(clock=lambda: 1000.0)
    tracker.create_task("goal", task_id="a")
    tracker.task_started("a")
    return tracker


def test_approval_rejected_detail_is_not_waiting():
    tracker = _tracker()
    tracker.waiting_approval("a", approval_id="ap1")
    tracker.approval_decided("a", approved=False)
    view = tracker.get("a")
    assert view["state"] == "denied", view
    assert view["detail"] == "Approval denied", view
    assert view["finished_at"] == 1000.0, view
    assert view["approval_id"] == "", view


def test_approval_approved_detail_is_not_waiting():
    tracker = _tracker()
    tracker.waiting_approval("a", approval_id="ap1")
    tracker.approval_decided("a", approved=True)
    view = tracker.get("a")
    assert view["state"] == "running", view
    assert "Waiting" not in view["detail"], view


def test_replan_replacing_current_step_clears_stale_detail():
    tracker = _tracker()
    tracker.plan_ready("a", [{"action": "click", "target": "x"}])
    tracker.step_started("a", 0)
    tracker.plan_ready("a", [{"action": "type", "target": "y"}])
    view = tracker.get("a")
    assert view["steps"][0]["label"] == "Typing in y", view
    assert view["steps"][0]["status"] == "pending", view
    assert view["detail"] != "Clicking x", view
    assert view["current_step"] is None, view
    assert view["next_step"]["label"] == "Typing in y", view


def test_next_step_is_first_pending_before_any_start():
    tracker = _tracker()
    tracker.plan_ready("a", [{"action": "click", "target": "x"},
                             {"action": "type", "target": "y"}])
    view = tracker.get("a")
    assert view["current_step"] is None, view
    assert view["next_step"]["label"] == "Clicking x", view


def test_oob_step_start_keeps_next_step_honest():
    tracker = _tracker()
    tracker.plan_ready("a", [{"action": "click", "target": "x"},
                             {"action": "type", "target": "y"}])
    tracker.step_started("a", 5)
    tracker.step_started("a", -1)
    view = tracker.get("a")
    assert [s["status"] for s in view["steps"]] == \
        ["pending", "pending"], view
    assert view["current_step"] is None, view
    assert view["next_step"]["label"] == "Clicking x", view
