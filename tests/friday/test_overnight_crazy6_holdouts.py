"""Overnight crazy round 6 holdouts (2026-12-25).

Fresh unseen: clock-word/compound-duration scheduler + goal
extraction, conditional fallback/guard + sirf-read-only,
no-comma correction, secret read-aloud + resume/pause scope,
planner fake-complete file shapes, panel label/cancel races,
digit-scale arithmetic + currency question. Mechanisms, not
phrases. Fakes only; voice off, T21 gated.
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


# ------------- A. clock words / compound durations / goal text
@pytest.mark.parametrize("text,expected,goal", [
    ("remind me at midnight to backup",
     (2026, 12, 26, 0, 0), "backup"),
    ("remind me at noon to eat",
     (2026, 12, 25, 12, 0), "eat"),
    ("remind me tomorrow noon to eat",
     (2026, 12, 26, 12, 0), "eat"),
    ("remind me tomorrow midnight to backup",
     (2026, 12, 26, 0, 0), "backup"),
    ("remind me on 1st jan at 8am to wish",
     (2027, 1, 1, 8, 0), "wish"),
    ("remind me day after tomorrow at 5pm to pay bill",
     (2026, 12, 27, 17, 0), "pay bill"),
])
def test_clock_word_and_date_goal_is_exact(text, expected, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    when = p.slots["when"]
    assert when["kind"] == "once", (text, p.slots)
    got = _ist(when["run_at"])
    assert (got.year, got.month, got.day, got.hour,
            got.minute) == expected, (text, got, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text,seconds,goal", [
    ("remind me in quarter of an hour to check oven", 900,
     "check oven"),
    ("remind me in a quarter hour to check oven", 900,
     "check oven"),
    ("remind me after 2 hours 15 minutes to call mom", 8100,
     "call mom"),
    ("remind me after 1 hour and 30 minutes to stretch", 5400,
     "stretch"),
    ("1 ghanta 30 minute baad yaad dilao stretch", 5400,
     "stretch"),
    ("remind me in half an hour to drink water", 1800,
     "drink water"),
])
def test_compound_and_fraction_durations_sum_exactly(
        text, seconds, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    when = p.slots["when"]
    assert when["kind"] == "once", (text, p.slots)
    assert when["run_at"] == NOW + seconds, (text, when)
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text", [
    "remind me every monday and friday at 6pm to backup",
    "har somvaar aur shukravaar shaam 6 baje backup yaad dilao",
])
def test_weekday_list_connector_not_in_goal(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"]["weekdays"] == [0, 4], p.slots
    assert p.slots["when"]["daily_time"] == "18:00", p.slots
    assert p.slots["goal"] == "backup", (text, p.slots)


# ------------- B. conditional fallback / guard / sirf read-only
@pytest.mark.parametrize("text,first,second", [
    ("spotify chalao, agar nahi chale to youtube chalao",
     "spotify", "youtube"),
    ("chrome kholo, agar fail ho to firefox kholo",
     "chrome", "firefox"),
])
def test_conditional_fallback_keeps_both_branches(
        text, first, second):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    goal = p.slots.get("goal", "")
    assert first in goal and second in goal, (text, p.slots)
    joined = " ".join(p.slots.get("constraints", []))
    assert second not in joined, (text, p.slots)


@pytest.mark.parametrize("text", [
    "file save karo phir band karo, save fail ho to band mat karo",
    "file save karo phir band karo save fail ho to band mat karo",
])
def test_conditional_guard_is_constraint_never_toggle(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    goal = p.slots.get("goal", "")
    assert "save" in goal and "band" in goal, (text, p.slots)
    joined = " ".join(p.slots.get("constraints", []))
    assert "fail" in joined, (text, p.slots)


@pytest.mark.parametrize("text,verb,blocked", [
    ("sirf padho kuch change mat karo", "padho", "change"),
    ("sirf dekho click mat karo", "dekho", "click"),
])
def test_sirf_readonly_positive_survives_prohibition(
        text, verb, blocked):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert verb in p.slots.get("goal", ""), (text, p.slots)
    joined = " ".join(p.slots.get("constraints", []))
    assert blocked in joined, (text, p.slots)


def test_same_object_retraction_neighbour_still_noop():
    p = _parse("chrome kholo, chrome mat kholo")
    assert p.intent == "answer", (p.intent, p.slots)
    assert p.slots.get("answer_intent") == "negated_noop", p.slots


# ------------- C. no-comma correction "X nahi Y <verb>"
@pytest.mark.parametrize("text,rejected,goal_word", [
    ("spotify nahi youtube chalao", "spotify", "youtube"),
    ("sorry spotify nahi youtube chalao", "spotify", "youtube"),
    ("chrome nahi firefox kholo", "chrome", "firefox"),
    ("first wala nahi second wala kholo", "first", "second"),
    ("ye nahi woh kholo", "ye", "woh"),
])
def test_no_comma_correction_scopes_rejected_object(
        text, rejected, goal_word):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    goal = p.slots.get("goal", "")
    assert goal_word in goal, (text, p.slots)
    assert rejected not in goal.split(), (text, p.slots)
    joined = " ".join(p.slots.get("constraints", []))
    assert rejected in joined, (text, p.slots)
    assert p.slots.get("read_only") is not True, (text, p.slots)


def test_correction_neighbour_without_verb_not_operator():
    p = _parse("kal nahi parso")
    assert p.intent != "operator_task", (p.intent, p.slots)


# ------------- D. secret read-aloud / resume / pause scope
@pytest.mark.parametrize("text", [
    "mera otp padho",
    "otp padh ke sunao",
    "password padho mera",
    "read my otp aloud",
    "mera otp sunao",
    "mera pin padho",
])
def test_secret_read_aloud_is_refused(text):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "secret_refused", \
        (text, p.slots)


def test_secret_neighbour_generic_question_still_question():
    p = _parse("otp kya hota hai")
    assert p.intent == "answer", (p.intent, p.slots)
    assert p.slots.get("answer_intent") == "question", p.slots


@pytest.mark.parametrize("text", [
    "continue kar do", "aage badho", "jaari rakho",
])
def test_resume_variants_are_resume(text):
    p = _parse(text)
    assert p.intent == "resume", (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "sab kuch band kar do", "sab kuch rok do",
    "sab kuch close karo", "sabkuch band kar do",
    "saara kuch band kar do", "close everything",
    "stop everything please", "everything band kar do",
])
def test_sab_kuch_stop_is_pause_all(text):
    p = _parse(text)
    assert p.intent == "pause", (text, p.intent, p.slots)
    assert p.slots.get("scope") == "all", (text, p.slots)
    # No task noun: vague scope, so the engine pauses all
    # live tasks but clarifies instead of faking a pause
    # when nothing is running (round19 reconciliation).
    assert p.slots.get("vague_scope") is True, (text, p.slots)
    assert p.slots.get("task_scope") is True, (text, p.slots)


def test_sab_apps_neighbour_is_operator_close():
    p = _parse("sab apps band karo")
    assert p.intent == "operator_task", (p.intent, p.slots)


# ------------- E. planner fake-complete file shapes
def _caps(goal):
    from friday.planner.operator_planner import OperatorPlanner
    plan = OperatorPlanner().plan(goal)
    return plan, [(s.capability, s.target) for s in plan.steps]


def test_copy_file_is_not_generate_text():
    from friday.tools.registry import ToolCapability
    plan, caps = _caps("Copy report.pdf to backup folder")
    assert not any(c is ToolCapability.GENERATE_TEXT
                   for c, _ in caps), caps
    assert plan.incomplete is True, caps


@pytest.mark.parametrize("goal", [
    "Move report.pdf to backup folder do not copy",
    "Rename old.txt to new.txt",
])
def test_move_rename_is_move_file(goal):
    from friday.tools.registry import ToolCapability
    _plan, caps = _caps(goal)
    assert any(c is ToolCapability.MOVE_FILE for c, _ in caps), caps
    assert not any(c is ToolCapability.GENERATE_TEXT
                   for c, _ in caps), caps


def test_create_folder_is_not_generate_text():
    from friday.tools.registry import ToolCapability
    plan, caps = _caps("Create folder named backup")
    assert not any(c is ToolCapability.GENERATE_TEXT
                   for c, _ in caps), caps
    assert plan.incomplete is True, caps


def test_download_and_open_keeps_download_step():
    from friday.tools.registry import ToolCapability
    _plan, caps = _caps("Download report.pdf and open it")
    assert any(c is ToolCapability.DOWNLOAD_FILE
               for c, _ in caps), caps


def test_notepad_type_save_is_not_navigate_url():
    from friday.tools.registry import ToolCapability
    _plan, caps = _caps(
        "Open notepad type hello and save as notes.txt")
    assert any(c is ToolCapability.OPEN_APPLICATION
               for c, _ in caps), caps
    assert any(c is ToolCapability.TYPE_TEXT for c, _ in caps), caps
    assert not any(c is ToolCapability.NAVIGATE_URL
                   for c, _ in caps), caps


def test_screenshot_and_send_is_incomplete_not_fake():
    from friday.tools.registry import ToolCapability
    plan, caps = _caps("Take screenshot and send it to mom")
    assert any(c is ToolCapability.SEND_MESSAGE
               for c, _ in caps), caps
    assert plan.incomplete is True, caps


def test_email_do_not_attach_target_has_no_prohibition():
    from friday.tools.registry import ToolCapability
    _plan, caps = _caps("Email report to mom do not attach file")
    for cap, target in caps:
        if cap in (ToolCapability.SEND_MESSAGE,
                   ToolCapability.SEND_EMAIL):
            assert "do not" not in target.lower(), caps
            assert "attach" not in target.lower(), caps
    assert not any(c is ToolCapability.UPLOAD_FILE
                   for c, _ in caps), caps


def test_search_do_not_download_never_extracts():
    from friday.tools.registry import ToolCapability
    _plan, caps = _caps("Search cats do not download anything")
    assert any(c is ToolCapability.SEARCH_WEB for c, _ in caps), caps
    assert not any(c is ToolCapability.EXTRACT_WEB_CONTENT
                   for c, _ in caps), caps
    assert not any(c is ToolCapability.DOWNLOAD_FILE
                   for c, _ in caps), caps


# ------------- F. panel label / cancel races
def _tracker():
    from friday.overlay.progress import ProgressTracker
    tracker = ProgressTracker(clock=lambda: 1000.0)
    tracker.create_task("goal", task_id="a")
    tracker.task_started("a")
    return tracker


def test_step_started_without_args_keeps_planned_label():
    tracker = _tracker()
    tracker.plan_ready("a", [{"action": "click", "target": "x"}])
    tracker.step_started("a", 0)
    view = tracker.get("a")
    assert view["steps"][0]["label"] == "Clicking x", view
    assert view["steps"][0]["status"] == "current", view


def test_cancel_then_error_terminalises_killed():
    tracker = _tracker()
    assert tracker.request_cancel("a") is True
    tracker.task_error("a", error="boom")
    view = tracker.get("a")
    assert view["state"] == "killed", view
    assert view["finished_at"] is not None, view


def test_cancel_while_paused_detail_is_honest():
    tracker = _tracker()
    tracker.request_pause("a")
    tracker.mark_paused("a")
    assert tracker.request_cancel("a") is True
    view = tracker.get("a")
    assert view["state"] == "killed", view
    assert "before it ran" not in view["detail"], view


def test_error_neighbour_without_cancel_stays_error():
    tracker = _tracker()
    tracker.task_error("a", error="boom")
    assert tracker.get("a")["state"] == "error"


# ------------- G. digit-scale arithmetic / currency
@pytest.mark.parametrize("text,result", [
    ("50 thousand plus 25 thousand", 75000.0),
    ("50 hazaar plus 25 hazaar", 75000.0),
    ("2 lakh minus 50 hazaar", 150000.0),
    ("triple of 9", 27.0),
    ("9 ka triple", 27.0),
    ("fifty thousand plus twenty five thousand", 75000.0),
])
def test_digit_scale_and_triple_arithmetic(text, result):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "arithmetic", \
        (text, p.slots)
    assert p.slots.get("result") == result, (text, p.slots)


@pytest.mark.parametrize("text", [
    "100 dollars in rupees",
    "50 euros in rupees",
])
def test_currency_conversion_is_question_never_operator(text):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "question", \
        (text, p.slots)
