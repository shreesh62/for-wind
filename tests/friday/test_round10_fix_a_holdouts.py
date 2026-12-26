"""Round10 fix A holdouts: unseen variants of round9 adversarial
Fix-A bugs (desktop compound/container/file-manager, scheduler
negative/monthly/snooze/goal, media gaps, favourite/wake/alarm,
CapCut quoted/aspect, Paint colour/save).  General behaviour
only -- implementation must not special-case these phrasings."""
from datetime import datetime, timezone

import pytest

from friday.conversation.parser import parse, parse_when
from friday.human.desktop_routines import match_desktop_command
from friday.motor.capcut import match_capcut_command
from friday.motor.paint import match_paint_command

NOW = datetime(2026, 12, 22, 10, 0,
               tzinfo=timezone.utc).timestamp()


def p(text):
    return parse(text, now=NOW, tz="UTC")


def steps(plan):
    return [(s.action, s.target, s.text) for s in plan.steps]


# ------------------------------------------ desktop compound/container
@pytest.mark.parametrize("text", [
    "open chrome and close spotify",
    "open notepad and close paint",
    "chrome kholo aur spotify band karo",
    "open paint, close calculator",
])
def test_open_and_close_never_opens_literal_close_app(text):
    # No single desktop routine: never a literal "close" app.
    assert match_desktop_command(text) is None
    # Parser keeps it an operator task either way.
    assert p(text).intent == "operator_task"


@pytest.mark.parametrize("text,app,url", [
    ("chrome mein youtube kholo", "chrome",
     "https://www.youtube.com"),
    ("brave pe gmail kholo", "brave", "https://mail.google.com"),
    ("youtube chrome mein kholo", "chrome",
     "https://www.youtube.com"),
    ("open youtube in chrome", "chrome",
     "https://www.youtube.com"),
    ("edge mein maps open karo", "edge",
     "https://maps.google.com"),
])
def test_browser_container_site_opens_site_in_browser(text, app,
                                                      url):
    plan = match_desktop_command(text)
    assert plan is not None, text
    assert steps(plan) == [("open", app, url)]


def test_container_unknown_thing_not_literal_app():
    assert match_desktop_command(
        "chrome mein spotify kholo") is None


def test_file_manager_preference_generic_and_explicit():
    pref = {"file_manager": "rustyfiles"}
    for text in ("file manager kholo", "open my file manager",
                 "open explorer", "file explorer kholo"):
        plan = match_desktop_command(text, preferred_apps=pref)
        assert plan is not None, text
        assert [s.target for s in plan.steps] == ["rustyfiles"], \
            (text, steps(plan))
    # No preference: literal explorer, nothing hardcoded.
    plan = match_desktop_command("file manager kholo")
    assert [s.target for s in plan.steps] == ["explorer"]


# ------------------------------------------------------------ scheduler
@pytest.mark.parametrize("text", [
    "-5 minute baad", "-2 ghante baad", "in -10 minutes",
    "0 minute baad", "zero minute baad", "in 0 minutes",
])
def test_negative_or_zero_relative_is_ambiguous(text):
    when = parse_when(text, now=NOW, tz="UTC")
    assert when["kind"] == "ambiguous", (text, when)


def test_negative_schedule_clarifies_not_future_job():
    parsed = p("-5 minute baad paani yaad dilao")
    assert parsed.intent == "schedule_create"
    assert parsed.needs == ["when"]
    assert parsed.slots["when"]["kind"] == "ambiguous"


@pytest.mark.parametrize("text,day", [
    ("har mahine ki 1 tarikh ko subah 9 baje rent yaad dilao", 1),
    ("har mahine 15 tarikh subah 9 baje bill yaad dilao", 15),
    ("monthly on the 5th at 9 am remind me rent", 5),
    ("every month on 20th at 6 pm salary check yaad dilao", 20),
])
def test_monthly_schedule(text, day):
    parsed = p(text)
    assert parsed.intent == "schedule_create", parsed.to_dict()
    when = parsed.slots["when"]
    assert when["kind"] == "monthly", when
    assert when["month_day"] == day
    assert parsed.slots["goal"] in ("rent", "bill", "salary check")


def test_monthly_no_time_asks_time_but_knows_monthly():
    # Round9 phrasing: monthly recognised + time clarified,
    # never kind=none with a mangled goal.
    parsed = p("har mahine ki 1 tarikh ko rent yaad dilao")
    assert parsed.intent == "schedule_create"
    assert parsed.slots["goal"] == "rent"
    assert parsed.needs == ["when"]
    assert parsed.ambiguous == (
        "Har mahine (monthly) kis time? What time each month?")
    when = parse_when("har mahine ki 1 tarikh ko", now=NOW,
                      tz="UTC")
    assert when == {
        "kind": "ambiguous",
        "question": "Har mahine (monthly) kis time? "
                    "What time each month?",
        "month_day": 1}


@pytest.mark.parametrize("text,secs", [
    ("snooze reminder 10 minute", 600),
    ("reminder ko 15 minute snooze karo", 900),
    ("snooze it for 5 minutes", 300),
])
def test_snooze_is_edit_not_new_job(text, secs):
    parsed = p(text)
    assert parsed.intent == "schedule_edit", parsed.to_dict()
    assert parsed.slots.get("snooze_seconds") == secs


@pytest.mark.parametrize("text,goal_part", [
    ("12:30 pm ko meeting yaad dilao", "meeting"),
    ("9:15 am ko gym yaad dilao", "gym"),
    ("shaam 6 baje ko call yaad dilao", "call"),
])
def test_time_leading_goal_has_no_ko_fragment(text, goal_part):
    parsed = p(text)
    assert parsed.intent == "schedule_create"
    assert parsed.slots["goal"] == goal_part, parsed.slots


def test_scheduler_rejects_ancient_run_at(tmp_path):
    from friday.brain.scheduler import Job, Scheduler
    from friday.profile.autonomy import ProfileGate
    from friday.profile.model import Profile
    sched = Scheduler(tmp_path, ProfileGate(Profile()),
                      clock=lambda: NOW)
    for bad in (-5, 0, 123456789):  # negative / epoch / 1973
        with pytest.raises(ValueError):
            sched.create(Job(goal="x", toggle="browser",
                             kind="once", run_at=bad))
    # Slightly past (missed while asleep) still creates.
    job = sched.create(Job(goal="missed", toggle="browser",
                           kind="once", run_at=NOW - 3600))
    assert job.next_run == NOW - 3600


def test_monthly_job_advances_month(tmp_path):
    from friday.brain.scheduler import Job, Scheduler
    from friday.profile.autonomy import ProfileGate
    from friday.profile.model import Profile
    sched = Scheduler(tmp_path, ProfileGate(Profile()),
                      clock=lambda: NOW)
    sched.timezone_name = "UTC"
    job = sched.create(Job(goal="rent", toggle="browser",
                           kind="monthly", month_day=1,
                           daily_time="09:00"))
    nxt = datetime.fromtimestamp(job.next_run, timezone.utc)
    assert (nxt.year, nxt.month, nxt.day, nxt.hour) == \
        (2027, 1, 1, 9)
    # 31st clamps in February, returns to 31 in March.
    job31 = sched.create(Job(goal="rent31", toggle="browser",
                             kind="monthly", month_day=31,
                             daily_time="09:00"))
    feb_now = datetime(2027, 2, 1, tzinfo=timezone.utc).timestamp()
    sched._advance(job31, feb_now, "done")
    nxt = datetime.fromtimestamp(job31.next_run, timezone.utc)
    assert (nxt.month, nxt.day) == (2, 28)


# ---------------------------------------------------------------- media
@pytest.mark.parametrize("text,action,value", [
    ("youtube par volume 45 percent karo", "set", "45"),
    ("volume minus 20 kar do", "down", "20"),
    ("awaaz plus das kar do", "up", "10"),
    ("volume minus fifteen percent karo", "down", "15"),
])
def test_volume_gaps(text, action, value):
    plan = match_desktop_command(text)
    assert plan is not None, text
    assert plan.routine == "volume"
    assert steps(plan)[0][1] == action
    assert steps(plan)[0][2] == value


@pytest.mark.parametrize("text,action,secs", [
    ("gaana 1 minute 30 second aage karo", "seek_forward", "90"),
    ("gaana 2 minute peeche karo", "seek_back", "120"),
    ("seek forward 1 minute 15 seconds", "seek_forward", "75"),
    ("30 second 1 minute aage karo gaana", "seek_forward", "90"),
])
def test_compound_seek(text, action, secs):
    plan = match_desktop_command(text)
    assert plan is not None, text
    assert steps(plan)[0][1] == action
    assert steps(plan)[0][2] == secs


@pytest.mark.parametrize("text,artist", [
    ("gaana chalao arijit ka", "arijit"),
    ("chalao shreya ka gaana", "shreya"),
    ("song bajao coldplay ka", "coldplay"),
])
def test_verb_first_artist(text, artist):
    plan = match_desktop_command(text)
    assert plan is not None, text
    assert plan.routine == "spotify_play"
    assert plan.args["artist"] == artist
    assert plan.args["query"] == artist


def test_search_but_dont_play_keeps_search():
    text = "youtube pe lofi search karo play mat karo"
    parsed = p(text)
    assert parsed.slots.get("answer_intent") != "negated_noop", \
        parsed.to_dict()
    assert parsed.intent == "operator_task"
    plan = match_desktop_command(text)
    assert plan is not None
    assert steps(plan) == [(
        "open",
        "https://www.youtube.com/results?search_query=lofi", "")]
    assert plan.args["constraints"] == ["play mat karo"]


# ---------------------------------------------- favourite / wake / alarm
@pytest.mark.parametrize("text", [
    "mera favourite khana biryani hai",
    "meri favourite movie inception hai",
    "my favourite colour is blue",
    "mujhe masala dosa pasand hai",
])
def test_favourite_statement_is_stored_not_asked(text):
    parsed = p(text)
    assert parsed.intent == "memory_remember", parsed.to_dict()
    assert parsed.slots["text"] == text


@pytest.mark.parametrize("text", [
    "mera favourite khana kya hai",
    "what is my favourite colour",
])
def test_favourite_question_still_asks(text):
    assert p(text).intent == "memory_ask"


@pytest.mark.parametrize("text,goal,secs", [
    ("do ghante baad utha dena", "wake up", 7200),
    ("20 minute baad utha do", "wake up", 1200),
    ("in 30 minutes wake me up", "wake up", 1800),
    ("20 minute baad paani peene ko bolo", "paani peene", 1200),
    ("das minute baad dawai lene ko bolo", "dawai lene", 600),
])
def test_relative_wake_and_bolo_schedule(text, goal, secs):
    parsed = p(text)
    assert parsed.intent == "schedule_create", parsed.to_dict()
    assert parsed.slots["goal"] == goal
    assert parsed.slots["when"] == {
        "kind": "once", "run_at": NOW + secs}


@pytest.mark.parametrize("text", [
    "set alarm for 6 am tomorrow",
    "kal subah 6 baje alarm lagao",
    "alarm set karo 7:30 am",
])
def test_alarm_schedules(text):
    parsed = p(text)
    assert parsed.intent == "schedule_create", parsed.to_dict()
    assert parsed.slots["when"]["kind"] == "once"
    assert parsed.slots["goal"] == "alarm"


# -------------------------------------------------------- capcut / paint
@pytest.mark.parametrize("text,want", [
    ("capcut mein text lagao 'hello world'", "hello world"),
    ("capcut mein 'happy birthday' text lagao", "happy birthday"),
    ('capcut title lagao "my vlog"', "my vlog"),
])
def test_capcut_quoted_text_after_verb(text, want):
    cmd = match_capcut_command(text)
    assert cmd is not None
    assert cmd.text == want, cmd
    assert cmd.clarify == ""


def test_capcut_aspect_only_clarifies_aspect():
    cmd = match_capcut_command("capcut mein 9:16 karo")
    assert cmd is not None
    assert cmd.aspect == "9:16"
    assert (cmd.width, cmd.height) == (720, 1280)
    assert cmd.clarify == (
        "9:16 aspect samajh gaya, lekin kaunsi video par aur "
        "kya edit karun? Input file ke saath split, trim, "
        "transition, text ya volume batao, phir main 9:16 me "
        "edit aur export kar dunga.")


def test_capcut_aspect_with_edit_no_clarify():
    cmd = match_capcut_command(
        "capcut mein clip.mp4 import karo 9:16 karo "
        "text lagao 'hi'")
    assert cmd is not None
    assert cmd.aspect == "9:16" and cmd.text == "hi"
    assert cmd.clarify == ""


@pytest.mark.parametrize("text,subject,color", [
    ("paint mein laal ghar banao", "house", "red"),
    ("paint mein neela star banao", "star", "blue"),
    ("paint mein hara dil banao", "heart", "green"),
    ("paint mein peela gola banao", "circle", "yellow"),
])
def test_paint_hinglish_colour_subject(text, subject, color):
    cmd = match_paint_command(text)
    assert cmd is not None, text
    assert cmd.subject == subject
    assert cmd.color == color


@pytest.mark.parametrize("text,subject", [
    ("paint mein ghar banao aur save karo desktop pe", "house"),
    ("paint mein star banao desktop par save karo", "star"),
    ("draw a house in paint and save it on the desktop", "house"),
])
def test_paint_save_to_desktop(text, subject):
    cmd = match_paint_command(text)
    assert cmd is not None, text
    assert cmd.subject == subject
    # Native separator: Windows save_path uses backslash.
    assert cmd.save_path.replace("\\", "/").endswith(
        f"Desktop/jarvis-{subject}.png")


# anti-overfit neighbours found by fresh-variant probe
def test_search_chalao_mat_tail():
    plan = match_desktop_command(
        "youtube pe jazz search karo chalao mat")
    assert plan is not None
    assert plan.args["constraints"] == ["chalao mat karo"]


def test_favourite_song_statement_not_media():
    assert p("my favourite song is yellow").intent == \
        "memory_remember"
    assert p("favourite gaana chalao").intent == "operator_task"


def test_bare_snooze_defaults_ten_minutes():
    parsed = p("snooze karo")
    assert parsed.intent == "schedule_edit"
    assert parsed.slots["snooze_seconds"] == 600


def test_capcut_caption_text_not_unsupported():
    cmd = match_capcut_command(
        "capcut mein clip.mp4 import karo caption lagao 'yo'")
    assert cmd.text == "yo" and not cmd.clarify
