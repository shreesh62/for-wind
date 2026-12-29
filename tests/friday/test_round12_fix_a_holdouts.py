"""Round12 fix A holdouts: parser/desktop/media/scheduler.

Unseen neighbours of the round11 adversarial + api-simpc
findings, not the report phrasings alone: transport with app
context, consequential power/lock/post, scoped negation,
thrice/monthly/alternate/half-hour scheduling, media/desktop
gaps, CapCut cut synonyms + reverse, Paint gol/compound,
volume-set/pause/notepad/gmail/downloads/profile confirm.
VM matcher/parser evidence only; no PC claim.
"""
import pytest

from friday.conversation.parser import parse
from friday.human.desktop_routines import match_desktop_command
from friday.motor.capcut import match_capcut_command, validate_command
from friday.motor.drawing import drawing_plan
from friday.motor.paint import match_paint_command


def _plan(text):
    return match_desktop_command(text)


# ---------------------------------------------------------- transport
def test_next_previous_with_app_context():
    for text, action in (
            ("spotify par agla track lagao", "next"),
            ("pichla gaana chalao spotify pe", "previous"),
            ("spotify pe pichla gaana bajao", "previous"),
            ("agla gaana spotify par chalao", "next"),
            ("next song on spotify", "next"),
            ("previous track on spotify", "previous")):
        plan = _plan(text)
        assert plan is not None and plan.routine == "media_control", text
        assert plan.args["action"] == action, text
        assert parse(text).intent == "operator_task", text


def test_transport_phrase_is_never_a_song_title():
    plan = _plan("spotify par agla track lagao")
    assert plan.args.get("query") is None
    # A real title still searches.
    plan = _plan("yellow by coldplay spotify pe bajao")
    assert plan.routine == "spotify_play"
    assert plan.args["title"].lower() == "yellow"


# ------------------------------------------------------- consequential
def test_power_lock_post_consequential():
    for text in ("pc restart karo", "pc band karo abhi",
                 "laptop restart kar do", "computer shut down karo",
                 "screen lock karo", "lock the laptop",
                 "instagram par photo post karo",
                 "instagram par photo post kar do",
                 "facebook par video upload karo",
                 "reel post karo instagram par"):
        parsed = parse(text)
        assert parsed.intent == "operator_task", text
        assert parsed.consequential is True, text


def test_post_office_and_meaning_not_consequential():
    assert parse("post office kholo").consequential is False
    parsed = parse("lock ka matlab kya hai")
    assert parsed.intent == "answer"
    assert parsed.consequential is False


# ----------------------------------------------------- scoped negation
def test_scoped_negation_positive_half_survives():
    parsed = parse("boss ko email likho par bhejo mat abhi")
    assert parsed.intent == "answer"
    assert parsed.slots.get("draft") is True
    assert parsed.slots.get("constraints") == [
        "bhejo mat abhi"]
    parsed = parse("photos delete mat karo, sirf purani wali hatao")
    assert parsed.intent == "operator_task"
    assert parsed.consequential is True
    assert parsed.slots["goal"] == "sirf purani wali hatao"
    assert parsed.slots.get("constraints") == [
        "photos delete mat karo"]


def test_scoped_negation_neighbours():
    # Exception carved out of an all-scope command.
    parsed = parse("sab apps band karo, spotify mat band karo")
    assert parsed.intent == "operator_task"
    assert parsed.slots.get("constraints") == [
        "spotify mat band karo"]
    # Same-verb retraction and standalone negation still cancel.
    for text in ("chrome kholo, chrome mat kholo",
                 "gmail mat kholo", "chrome kholo mat"):
        parsed = parse(text)
        assert parsed.slots.get("answer_intent") == "negated_noop", text


# ---------------------------------------------------------- scheduler
def test_scheduler_thrice_and_twice_ask_days_times():
    parsed = parse("hafte mein teen baar exercise yaad dilao")
    assert parsed.intent == "schedule_create"
    assert parsed.slots["goal"] == "exercise"
    assert parsed.slots["when"]["kind"] == "ambiguous"
    assert parsed.slots["when"]["frequency_per_week"] == 3
    assert "kaunse din" in parsed.ambiguous
    parsed = parse("din mein do baar dawai yaad dilao")
    assert parsed.slots["when"]["frequency_per_day"] == 2
    assert parsed.slots["goal"] == "dawai"


def test_scheduler_next_month_date():
    parsed = parse("agle mahine ki 15 tarikh ko fees yaad dilao")
    assert parsed.slots["goal"] == "fees"
    assert parsed.slots["when"]["kind"] == "ambiguous"
    assert parsed.slots["when"]["month_day"] == 15
    parsed = parse(
        "agle mahine ki 15 tarikh subah 9 baje fees yaad dilao")
    assert parsed.slots["when"]["kind"] == "once"
    assert parsed.slots["goal"] == "fees"
    # Monthly recurrence neighbour still monthly.
    parsed = parse(
        "har mahine ki 1 tarikh subah 9 baje rent yaad dilao")
    assert parsed.slots["when"]["kind"] == "monthly"


def test_scheduler_alternate_day_interval():
    for text in ("har dusre din subah 8 baje paani yaad dilao",
                 "every other day at 8 am walk yaad dilao"):
        parsed = parse(text)
        when = parsed.slots["when"]
        assert when["kind"] == "interval", text
        assert when["interval_seconds"] == 172800, text
        assert when["run_at"] > 0, text


def test_scheduler_half_hour_goal_clean():
    parsed = parse("aadhe ghante baad chai yaad dilao")
    assert parsed.slots["goal"] == "chai"
    assert parsed.slots["when"]["kind"] == "once"


# ------------------------------------------------------- media/desktop
def test_media_gaps():
    plan = _plan("gaana dobara chalao shuru se")
    assert plan.args["action"] == "restart"
    plan = _plan("gaana 45 second peeche le jao")
    assert plan.args == {"action": "seek_back", "seconds": 45}
    plan = _plan("spotify pause karo")
    assert plan.args["action"] == "pause"
    plan = _plan("gaana rok do")
    assert plan.args["action"] == "pause"
    # Shuffle / close+open / incognito stay operator tasks
    # (no deterministic surface step), never answers.
    for text in ("shuffle on karo",
                 "spotify band karke youtube kholo",
                 "notepad band karo paint kholo",
                 "chrome kholo incognito mein"):
        assert parse(text).intent == "operator_task", text


def test_volume_gaps():
    assert _plan("volume aadha kar do").args["value"] == "50"
    assert _plan("awaaz thodi kam karo").args["action"] == "down"
    assert _plan("awaaz thodi badhao").args["action"] == "up"
    plan = _plan("volume 55 percent set karo")
    assert plan.args == {"action": "set", "value": "55"}
    plan = _plan("volume 30 percent kar do")
    assert plan.args["value"] == "30"


def test_desktop_gaps():
    plan = _plan("settings kholo bluetooth wali")
    assert plan.routine == "open_settings_page"
    assert plan.args["page"] == "bluetooth"
    plan = _plan("bluetooth settings kholo")
    assert plan.args["page"] == "bluetooth"
    plan = _plan("file manager mein downloads kholo")
    assert plan.routine == "open_folder"
    assert plan.args["folder"] == "downloads"
    plan = _plan("downloads wala folder kholo")
    assert plan.routine == "open_folder"
    assert plan.args["folder"] == "downloads"
    assert parse("desktop dikhao").intent == "operator_task"
    assert _plan("desktop dikhao").routine == "show_desktop"
    assert _plan("screen lock karo").routine == "lock_screen"


def test_notepad_gmail_profile():
    assert parse("notepad me shopping list likho").intent == \
        "operator_task"
    plan = _plan("notepad me shopping list likho")
    assert plan.routine == "open_app_type"
    assert plan.args["text"] == "shopping list"
    plan = _plan("check gmail inbox")
    assert plan.routine == "open_gmail"
    assert plan.args["read_only"] is True
    assert parse("check gmail inbox").slots.get("read_only") is True
    # Any explicit numbered profile is consequential at parse
    # time (no hardcoded primary directory); the engine clears
    # it only when it matches the pinned primary. With no pin
    # known to the routine matcher, any explicit profile
    # confirms before launching a different account.
    parsed = parse("chrome profile 3 kholo")
    assert parsed.consequential is True
    plan = _plan("chrome profile 3 kholo")
    assert plan.args["confirm_required"] is True
    assert parse("chrome profile 1 kholo").consequential is True
    plan = _plan("open my chrome profile 1")
    assert plan.args["chrome_profile"] == "Profile 1"
    assert plan.args["confirm_required"] is True
    plan = _plan("mera chrome profile 2 kholo")
    assert plan.args["chrome_profile"] == "Profile 2"
    assert plan.args["confirm_required"] is True
    assert parse("mera chrome profile 2 kholo").consequential is True


# -------------------------------------------------------------- capcut
def test_capcut_cut_synonym_asks_amount():
    cmd = match_capcut_command("capcut me holiday-raw.mp4 cut karo")
    assert cmd.clarify.startswith("Cut/trim kitna karun")
    from friday.motor.plan import MotorRefusal
    with pytest.raises(MotorRefusal, match="kitne second"):
        validate_command(cmd)


def test_capcut_start_end_trim_and_reverse():
    cmd = match_capcut_command("capcut me clip.mp4 pehle 3 second kaato")
    assert cmd.clarify == ""
    assert cmd.split_at_s == 3.0
    assert cmd.delete_segment == "first"
    assert cmd.trim_end_s == 0.0
    cmd = match_capcut_command("capcut me clip.mp4 aakhri 3 second kaato")
    assert cmd.clarify == ""
    assert cmd.trim_end_s == 3.0
    for text in ("capcut me clip.mp4 ulta chalao reverse",
                 "capcut me clip.mp4 reverse karo"):
        cmd = match_capcut_command(text)
        assert cmd.clarify.startswith(
            "Reverse (ulta) edit"), text


# --------------------------------------------------------------- paint
def test_paint_gol_and_compound():
    assert match_paint_command("paint me gol banao").subject == "circle"
    cmd = match_paint_command("paint me suraj aur baadal banao")
    assert cmd.subject == "sun and cloud"
    assert [s.label for s in
            drawing_plan(cmd.subject).steps] == [
        "sun"] + [f"sun ray {i}" for i in range(1, 9)] + [
        "cloud"]
    cmd = match_paint_command("paint me ghar aur taara banao")
    assert cmd.subject == "house and star"
    assert match_paint_command(
        "paint me suraj aur rocket banao") is None
    assert match_paint_command("paint me rocket banao") is None
