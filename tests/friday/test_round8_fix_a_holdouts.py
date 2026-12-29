"""Round8 fix A holdouts: unseen variants of round7 adversarial
bugs 1-2, 8-9 and the Fix-A gaps.  General behaviour only -- the
implementation must not special-case these phrasings."""
from datetime import datetime, timezone

import pytest

from friday.conversation.parser import parse, parse_when
from friday.human.desktop_routines import match_desktop_command

NOW = datetime(2026, 12, 22, 10, 0,
               tzinfo=timezone.utc).timestamp()


def p(text):
    return parse(text, now=NOW, tz="UTC")


# ------------------------------------------------ bug 1: close != toggle
@pytest.mark.parametrize("text", [
    "chrome ka current tab band karo",
    "brave ki ye wali tab close kar do",
    "sab apps band karo",
    "saare apps close kar do",
    "chrome band karo",
    "whatsapp band kar do",
    "gmail ki window band karo",
    "close all the apps",
    "close the current tab in chrome",
])
def test_closing_things_never_flips_a_toggle(text):
    parsed = p(text)
    assert parsed.intent != "toggle_set", parsed.to_dict()
    assert parsed.intent == "operator_task", parsed.to_dict()


@pytest.mark.parametrize("text,toggle", [
    ("browser band karo", "browser"),
    ("email band karo", "email"),
    ("voice band karo", "voice_listening"),
    ("system control band karo", "system_control"),
    ("browser access band karo", "browser"),
    ("chrome use karna band karo", "browser"),
    ("turn off browser", "browser"),
])
def test_capability_off_still_toggles(text, toggle):
    parsed = p(text)
    assert parsed.intent == "toggle_set", parsed.to_dict()
    assert parsed.slots["toggle"] == toggle
    assert parsed.slots["enabled"] is False


@pytest.mark.parametrize("text", [
    "agar chrome band hai to kholo",
    "agar spotify band hai toh chalu kar do",
    "if chrome is closed, open it",
])
def test_conditional_open_is_a_task_not_status(text):
    parsed = p(text)
    assert parsed.intent == "operator_task", parsed.to_dict()


def test_toggle_status_question_still_status():
    assert p("browser band hai kya").intent == "toggle_status"


# ------------------------------------------------ bug 2: retraction/meaning
@pytest.mark.parametrize("text", [
    "open chrome, actually don't",
    "chrome kholo, nahi rehne do",
    "spotify chalao, actually never mind",
    "notepad kholo, wait mat karo",
    "delete that file, actually don't do it",
])
def test_trailing_retraction_cancels_whole_command(text):
    parsed = p(text)
    assert parsed.intent == "answer", parsed.to_dict()
    assert parsed.slots.get("answer_intent") == "negated_noop"
    assert not parsed.consequential


@pytest.mark.parametrize("text", [
    "'delete everything' ka matlab kya hai",
    "what does 'send the money' mean",
    "paytm karna ka meaning batao",
    "\"book a flight\" ka matlab samjhao",
])
def test_meaning_question_never_acts(text):
    parsed = p(text)
    assert parsed.intent == "answer", parsed.to_dict()
    assert parsed.slots.get("answer_intent") == "meaning"
    assert not parsed.consequential


def test_draft_no_send_is_draft_lane():
    parsed = p("draft email likho boss ko, bhejo mat")
    assert parsed.intent == "answer"
    assert parsed.slots.get("answer_intent") == "draft"
    assert parsed.slots["constraints"] == ["bhejo mat"]
    assert not parsed.consequential
    parsed2 = p("boss ko email draft karo, send mat karna")
    assert parsed2.slots["constraints"] == ["send mat karna"]
    assert parsed2.slots.get("answer_intent") == "draft"
    assert not parsed2.consequential


# ------------------------------------------------ bug 8/9: scheduler
@pytest.mark.parametrize("text,weekday", [
    ("har somvaar subah 9 baje gym yaad dilana", 0),
    ("har mangalvaar shaam 6 baje class yaad dilana", 1),
    ("har shukravaar subah 8 baje report yaad dilana", 4),
    ("dar somvari sakali 9 vajta gym athvan kar", 0),
    ("every friday at 6pm remind me gym", 4),
])
def test_weekly_hinglish_recurrence(text, weekday):
    parsed = p(text)
    assert parsed.intent == "schedule_create", parsed.to_dict()
    when = parsed.slots["when"]
    assert when["kind"] == "weekly", when
    assert when["weekday"] == weekday
    assert "somvaar" not in parsed.slots["goal"]
    assert "mangalvaar" not in parsed.slots["goal"]


def test_parso_goal_is_not_a_postposition():
    parsed = p("parso shaam ko yaad dilana")
    assert parsed.intent == "schedule_create"
    assert parsed.slots["goal"] == ""
    assert parsed.needs == ["when", "goal"]
    assert parsed.slots["toggle"] == "proactive_scheduled"
    parsed2 = p("parso shaam 5 baje dentist yaad dilana")
    assert parsed2.slots["goal"] == "dentist"
    assert parsed2.slots["when"]["kind"] == "once"
    assert not parsed2.needs


@pytest.mark.parametrize("text,kind", [
    ("kal subah chhe baje utha dena", "once"),
    ("mala udya sakali sahaa vajta uthav", "once"),
    ("मला उद्या सकाळी सहा वाजता उठव", "once"),
    ("roz subah saat baje uthana", "daily"),
    ("tomorrow at six in the morning wake me up", "once"),
])
def test_word_number_wake_schedules(text, kind):
    parsed = p(text)
    assert parsed.intent == "schedule_create", parsed.to_dict()
    assert parsed.slots["when"]["kind"] == kind
    assert parsed.slots["goal"] == "wake up"
    assert not parsed.needs, parsed.to_dict()


def test_wake_time_is_word_number_value():
    when = parse_when("kal subah chhe baje", now=NOW, tz="UTC")
    dt = datetime.fromtimestamp(when["run_at"], timezone.utc)
    assert (dt.day, dt.hour) == (23, 6)


def test_ek_hafte_baad_is_a_week_later():
    when = parse_when("ek hafte baad", now=NOW, tz="UTC")
    assert when["kind"] == "once"
    assert when["run_at"] == NOW + 7 * 86400
    when2 = parse_when("do hafte baad subah 9 baje",
                       now=NOW, tz="UTC")
    dt = datetime.fromtimestamp(when2["run_at"], timezone.utc)
    assert dt.day == 5 and dt.hour == 9  # 22 Dec + 14d = 5 Jan
    parsed = p("ek hafte baad passport renew yaad dilana")
    assert parsed.slots["when"]["kind"] == "once"
    assert parsed.slots["goal"] == "passport renew"


def test_29_february_rolls_to_leap_year_and_asks_time():
    when = parse_when("29 february ko subah 9 baje",
                      now=NOW, tz="UTC")
    assert when["kind"] == "once"
    dt = datetime.fromtimestamp(when["run_at"], timezone.utc)
    assert (dt.year, dt.month, dt.day, dt.hour) == (2028, 2, 29, 9)
    bare = parse_when("29 february ko", now=NOW, tz="UTC")
    assert bare["kind"] == "ambiguous"
    bad = parse_when("31 april ko subah 9 baje", now=NOW, tz="UTC")
    assert bad["kind"] == "ambiguous"


def test_duplicate_jobs_normalised_and_run_once(tmp_path):
    from friday.brain.scheduler import Job, Scheduler
    from friday.profile.autonomy import ProfileGate
    from friday.profile.model import Profile

    runs = []
    sched = Scheduler(
        tmp_path, ProfileGate(Profile(
            user_name="T", autonomy_preset="limitless")),
        runner=lambda job: runs.append(job.goal) or
        {"status": "done"},
        clock=lambda: NOW)
    a = sched.create(Job(goal="Remind me", kind="once",
                         run_at=NOW - 10, toggle="browser"))
    b = sched.create(Job(goal="remind  me.", kind="once",
                         run_at=NOW - 10, toggle="browser"))
    assert b.id == a.id
    assert b.duplicate is True
    assert len(sched.list()) == 1
    # Legacy duplicates already in the DB still fire only once.
    sched._conn.execute(
        "INSERT INTO jobs (id,goal,toggle,kind,run_at,"
        "interval_seconds,daily_time,watch_path,missed_policy,"
        "next_run,last_run,last_status,status,watch_state,"
        "created_at,weekday,retry_count,retry_after) VALUES "
        "('legacydupe01','remind me','browser','once',?,NULL,'',"
        "'','run_once',?,NULL,'','active','',?,NULL,0,NULL)",
        (NOW - 10, NOW - 10, NOW))
    sched._conn.commit()
    results = sched.run_due(now=NOW)
    assert len(runs) == 1, results
    assert sorted(r["status"] for r in results) == [
        "done", "duplicate_skipped"]


# ------------------------------------------------ media gaps
@pytest.mark.parametrize("text,action,value", [
    ("volume das percent badhao", "up", "10"),
    ("volume 25 percent kam karo", "down", "25"),
    ("awaaz bees percent badha do", "up", "20"),
    ("increase the volume by fifteen percent", "up", "15"),
    ("volume paanch percent ghatao", "down", "5"),
])
def test_relative_volume_word_numbers(text, action, value):
    plan = match_desktop_command(text)
    assert plan is not None and plan.routine == "volume"
    assert plan.args == {"action": action, "value": value}


@pytest.mark.parametrize("text,action,secs", [
    ("30 second peeche karo gaana", "seek_back", "30"),
    ("gaana das second aage karo", "seek_forward", "10"),
    ("seek back 15 seconds", "seek_back", "15"),
    ("skip forward 45 seconds", "seek_forward", "45"),
    ("spotify pe 20 second peeche karo", "seek_back", "20"),
])
def test_seek_relative(text, action, secs):
    plan = match_desktop_command(text)
    assert plan is not None, text
    step = plan.steps[-1]
    assert (step.action, step.target, step.text) == \
        ("media", action, secs)
    assert p(text).intent == "operator_task"


@pytest.mark.parametrize("text", [
    "is gaane ko like kar do spotify pe",
    "shuffle band karo spotify ka",
    "spotify pe shuffle chalu karo",
    "ye gaana unlike kar do",
    "turn shuffle off on spotify",
])
def test_like_shuffle_route_to_operator(text):
    parsed = p(text)
    assert parsed.intent == "operator_task", parsed.to_dict()
    assert not parsed.consequential


def test_pause_compound_keeps_pause_drops_resume():
    parsed = p("pause karo, phir resume mat karo")
    assert parsed.intent == "operator_task", parsed.to_dict()
    plan = match_desktop_command("gaana pause karo, resume mat karo")
    assert plan is not None and plan.args.get("action") == "pause"
    plan2 = match_desktop_command("pause the song, don't resume it")
    assert plan2 is not None and plan2.args.get("action") == "pause"


# ------------------------------------------------ desktop phrasing gaps
@pytest.mark.parametrize("text,app", [
    ("😀 chrome kholo", "chrome"),
    ("chrome\u200bkholo", "chrome"),
    ("chrome khol doge kya", "chrome"),
    ("kya chrome khol doge", "chrome"),
    ("notepad khol dijiye", "notepad"),
    ("🔥🔥 spotify kholo please", "spotify"),
])
def test_emoji_zwsp_polite_open(text, app):
    plan = match_desktop_command(text)
    assert plan is not None, text
    assert plan.routine == "open_app"
    assert plan.args == {"app": app}
    assert [(st.action, st.target) for st in plan.steps] == [
        ("open", app)]
    assert p(text).intent == "operator_task", p(text).to_dict()


def test_mat_kholna_is_negated_hinglish():
    parsed = p("chrome mat kholna")
    assert parsed.slots.get("answer_intent") == "negated_noop"
    assert parsed.language == "hinglish"


def test_marathi_name_question_is_memory():
    assert p("माझं नाव काय आहे").intent == "memory_ask"
    assert p("maza naav kay ahe").intent == "memory_ask"


def test_explorer_preference_applies_to_explicit_name():
    pref = {"file_manager": "RustyFiles"}
    plan = match_desktop_command("file explorer kholo",
                                 preferred_apps=pref)
    assert plan is not None
    assert plan.steps[0].target == "rustyfiles"
    assert plan.args.get("requested") == "explorer"
    # No preference: literal Explorer, nothing personal hardcoded.
    plain = match_desktop_command("file explorer kholo")
    assert plain.steps[0].target == "explorer"
    # A different user's preference wins, not RustyFiles.
    other = match_desktop_command(
        "open file explorer",
        preferred_apps={"file_manager": "Files"})
    assert other.steps[0].target == "files"


# ------------------------------------------ integration probe holes
def test_weekly_reminder_lagao_is_schedule_not_song():
    parsed = p("har shukravaar shaam 6 baje dawai ka reminder lagao")
    assert parsed.intent == "schedule_create", parsed.to_dict()
    assert parsed.slots["when"]["kind"] == "weekly"
    assert parsed.slots["when"]["weekday"] == 4
    # Neighbour: possessive song request still acts.
    assert p("arijit ka gaana lagao").intent == "operator_task"


def test_app_message_draft_is_draft_not_send():
    parsed = p("instagram message draft karo, bhejna mat")
    assert parsed.intent == "answer", parsed.to_dict()
    assert parsed.slots.get("answer_intent") == "draft"
    assert not parsed.consequential
    # Neighbour: an actual send still acts consequentially.
    send = p("whatsapp pe message bhejo dost ko")
    assert send.intent == "operator_task" and send.consequential


@pytest.mark.parametrize("text", [
    "notepad kholo, nahi ruko mat kholna",
    "spotify chalao, wait mat chalana",
    "dost ko message bhejo, ruk jao mat bhejna",
])
def test_retraction_with_filler_and_infinitive_cancels(text):
    parsed = p(text)
    assert parsed.slots.get("answer_intent") == "negated_noop", \
        parsed.to_dict()
    assert not parsed.consequential


@pytest.mark.parametrize("text,action,secs", [
    ("seek ahead 20", "seek_forward", "20"),
    ("seek back 15", "seek_back", "15"),
    ("rewind 12", "seek_back", "12"),
    ("fast forward 30 seconds", "seek_forward", "30"),
])
def test_bare_english_seek_has_desktop_plan(text, action, secs):
    plan = match_desktop_command(text)
    assert plan is not None, text
    assert plan.steps[0].target == action
    assert plan.steps[0].text == secs
    # Neighbour: no amount, no invented seek.
    assert match_desktop_command("seek back") is None
