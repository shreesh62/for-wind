"""Round6 fix A holdouts: unseen variants of the round5 simpc /
recheck failures.  General behaviour only -- no checkpoint
phrasing is special-cased in the implementation."""
import pytest

from friday.conversation.parser import detect_language, parse
from friday.human.desktop_routines import match_desktop_command
from friday.human.fast_steps import canonical_app, steps_for
from friday.motor.capcut import (
    match_capcut_command, validate_command)
from friday.motor.plan import MotorRefusal
from friday.profile.fastpath import FastPathRouter
from friday.windows.app_launch import near_miss_app


# ------------------------------------------------ chrome profile
@pytest.mark.parametrize("text,directory", [
    ("open chrome profile 3", "Profile 3"),
    ("chrome profile 10 kholo", "Profile 10"),
    ("open google chrome with profile default", "Default"),
    ("mera chrome profile kholo", "primary"),
    ("open chrome with my profile", "primary"),
    ("primary chrome profile kholo", "primary"),
])
def test_chrome_profile_phrase_is_profile_lane(text, directory):
    plan = match_desktop_command(text)
    assert plan is not None and plan.routine == "open_chrome_profile"
    assert plan.args["chrome_profile"] == directory
    step = plan.steps[0]
    assert step.action == "open" and step.target == "chrome"
    if directory not in ("primary",):
        assert step.text == f"--profile-directory={directory}"
    else:
        assert step.text == ""


def test_named_chrome_profile_never_bogus_app():
    plan = match_desktop_command("chrome profile work kholo")
    assert plan is None or all(
        "profile" not in s.target for s in plan.steps)


def test_surface_refuses_non_primary_profile():
    from friday.human.surfaces import (
        DesktopSurface, SurfaceUnavailable)
    from friday.windows.app_launch import LaunchSpec

    class _Profile:
        directory = "Profile 1"
        is_primary = True

    surface = DesktopSurface(
        launcher=lambda *a, **k: "ok",
        window_lister=lambda: [],
        chrome_profile_discoverer=lambda: [_Profile()])
    spec = LaunchSpec("Google Chrome", "chrome.exe", "exe")
    ok = surface._launch_plan(
        spec, "--profile-directory=Profile 1")
    assert ok[2] == "--profile-directory=Profile 1"
    with pytest.raises(SurfaceUnavailable):
        surface._launch_plan(
            spec, "--profile-directory=Profile 2")


def test_shell_launch_profile_argument_allowlist():
    from friday.windows.real_backends import shell_launch
    from friday.windows.uia import SurfaceUnavailable
    seen = {}

    def fake_execute(hwnd, verb, target, params, cwd, show):
        seen.update(target=target, params=params)
        return 42

    shell_launch(
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        shell_execute=fake_execute,
        approved_target=r"C:\Program Files\Google\Chrome"
                        r"\Application\chrome.exe",
        argument="--profile-directory=Profile 1")
    assert seen["params"] == '--profile-directory="Profile 1"'
    with pytest.raises(SurfaceUnavailable):
        shell_launch(
            r"C:\Windows\notepad.exe",
            shell_execute=fake_execute,
            approved_target=r"C:\Windows\notepad.exe",
            argument="--profile-directory=Profile 1")
    with pytest.raises(SurfaceUnavailable):
        shell_launch(
            r"C:\Program Files\Google\Chrome\Application"
            r"\chrome.exe",
            shell_execute=fake_execute,
            approved_target=r"C:\Program Files\Google\Chrome"
                            r"\Application\chrome.exe",
            argument="--profile-directory=../../evil")


# ------------------------------------------------------ typo apps
@pytest.mark.parametrize("text,app", [
    ("open notepd", "notepad"),
    ("chrme kholo", "chrome"),
    ("watsapp kholo", "whatsapp"),
    ("open calculater", "calculator"),
    ("spotfy kholo", "spotify"),
    ("open paintt", "paint"),
    ("discrod kholo", "discord"),
    ("open telegrm", "telegram"),
])
def test_typo_app_corrects_never_shell_guess(text, app):
    plan = match_desktop_command(text)
    assert plan is not None
    assert [s.target for s in plan.steps] == [app]


@pytest.mark.parametrize("text,routine", [
    ("youtub kholo", "open_youtube"),
    ("open gmaill", "open_gmail"),
])
def test_typo_site_resolves_to_site(text, routine):
    plan = match_desktop_command(text)
    assert plan is not None and plan.routine == routine
    assert plan.steps[0].target.startswith("https://")


def test_unknown_real_app_names_not_corrected_away():
    for name in ("notion", "opera", "figma", "canva", "slack",
                 "teams", "zoom", "blender"):
        assert near_miss_app(name) is None, name
        plan = match_desktop_command(f"open {name}")
        assert plan is not None
        assert plan.steps[0].target == name


def test_fast_steps_typo_never_shell_guess():
    assert canonical_app("notepd")[0] == "notepad"
    assert canonical_app("youtub") is None
    toggle, steps = steps_for("open_app", {"app": "chrme"})
    assert steps[0].target == "chrome"


# --------------------------------------------------- multi + dono
@pytest.mark.parametrize("text,apps", [
    ("notepad aur calculator dono kholo",
     ["notepad", "calculator"]),
    ("paint, notepad aur calculator teeno kholo",
     ["paint", "notepad", "calculator"]),
    ("open notepad and paint both", ["notepad", "paint"]),
    ("chrome aur spotify dono kholo", ["chrome", "spotify"]),
    ("open calculater and paint", ["calculator", "paint"]),
])
def test_multi_open_quantifier_and_typo(text, apps):
    plan = match_desktop_command(text)
    assert plan is not None
    assert plan.args["apps"] == apps


# --------------------------------------------------------- capcut
def test_capcut_trim_without_amount_asks():
    cmd = match_capcut_command("capcut me clip-b.mp4 trim karo")
    assert cmd is not None and cmd.clarify
    with pytest.raises(MotorRefusal) as exc:
        validate_command(cmd)
    assert "second" in str(exc.value)
    plan = match_desktop_command("capcut me clip-b.mp4 trim karo")
    assert plan is not None
    assert [s.action for s in plan.steps] == ["video_edit"]


@pytest.mark.parametrize("text,export", [
    ("capcut me a.mp4 ke last 3 second trim karke "
     "reel-final naam se export karo", "reel-final.mp4"),
    ("capcut me a.mp4 trim 2 seconds and export as holiday",
     "holiday.mp4"),
    ("capcut me a.mp4 do second trim karke naam birthday "
     "rakho aur export karo", "birthday.mp4"),
])
def test_capcut_export_name_kept(text, export):
    cmd = match_capcut_command(text)
    assert cmd is not None
    assert cmd.export_path == export
    assert cmd.trim_end_s == 3.0 if "last 3" in str(cmd) else cmd.trim_end_s > 0
    validate_command(cmd)


# -------------------------------------------------------- spotify
@pytest.mark.parametrize("text,title,artist", [
    ("spotify pe Kishore Kumar ka Roop Tera Mastana chalao",
     "Roop Tera Mastana", "Kishore Kumar"),
    ("abba ka dancing queen spotify par bajao",
     "dancing queen", "abba"),
    ("spotfi pe Hotel California by Eagles chalao",
     "Hotel California", "Eagles"),
    ("Lata Mangeshkar ka gaana Lag Ja Gale chalao",
     "Lag Ja Gale", "Lata Mangeshkar"),
])
def test_spotify_hinglish_artist_first(text, title, artist):
    plan = match_desktop_command(text)
    assert plan is not None and plan.routine == "spotify_play"
    assert plan.args["title"] == title
    assert plan.args["artist"] == artist


def test_spotify_title_with_ka_not_split():
    plan = match_desktop_command(
        "spotify pe Dil Ka Jo Haal Hai chalao")
    assert plan is not None
    assert plan.args["artist"] == ""


# ------------------------------------------------ gmail / youtube
@pytest.mark.parametrize("text,routine", [
    ("mera gmail check karo", "open_gmail"),
    ("meri inbox dikhao", "open_gmail"),
    ("gmail kholo", "open_gmail"),
    ("youtube kholo", "open_youtube"),
    ("youtube pe lofi beats chalao", "open_youtube"),
])
def test_hinglish_service_fastpath_and_parse(text, routine):
    assert FastPathRouter().route(text).routine == routine
    parsed = parse(text)
    assert parsed.intent == "operator_task"
    assert parsed.consequential is False


def test_gmail_send_not_read_only_lane():
    parsed = parse("gmail pe message bhejo")
    assert not parsed.slots.get("read_only")


# ---------------------------------------------------------- paint
@pytest.mark.parametrize("text", [
    "paint me ek sunflower banao, HELLO likho",
    "paint me rocketship banao",
    "paint mein ek lighthouse banao",
    "draw a sunflower in paint",
])
def test_paint_unknown_subject_goes_to_planner(text):
    assert match_desktop_command(text) is None
    assert parse(text).intent == "operator_task"


def test_paint_known_subject_still_routine():
    plan = match_desktop_command("paint me star banao")
    assert plan is not None and plan.routine == "paint_draw"


# -------------------------------------------------------- marathi
@pytest.mark.parametrize("text,lang", [
    ("माझं काम झालं का", "mr-devanagari"),
    ("तुझं नाव काय आहे", "mr-devanagari"),
    ("जेवण झालं का", "mr-devanagari"),
    ("तो रोज शाळेत जातो", "mr-devanagari"),
    ("मेरा काम हो गया क्या", "hi-devanagari"),
    ("आपका नाम क्या है", "hi-devanagari"),
    ("खाना हो गया क्या", "hi-devanagari"),
])
def test_devanagari_marathi_vs_hindi(text, lang):
    assert detect_language(text) == lang


# --------------------------------------------------------- cursor
def test_write_file_dock_then_editor_type_phases():
    # Recheck decision: docked status type (delivery none) ->
    # post-step type anchored at the resulting editor window
    # is the intentional observable move.
    from tests.friday.test_text20_fix_desktop import (
        _FakeDesktop, _visible_intents)
    from friday.human.executor import HumanOperator
    from friday.human.routines import RoutineStep
    from friday.overlay.cursor import VirtualCursor
    from friday.overlay.geometry import Monitor, Rect
    from friday.overlay.progress import ProgressTracker
    from friday.profile import Profile, ProfileGate

    tracker = ProgressTracker()
    cursor = VirtualCursor(monitors=[
        Monitor(Rect(0, 0, 1920, 1080), primary=True)])
    operator = HumanOperator(
        _FakeDesktop(),
        ProfileGate(Profile(user_name="Test",
                            autonomy_preset="limitless")),
        pace_seconds=0, sleeper=lambda s: None,
        progress=tracker, cursor=cursor)
    result = operator.run(
        "write note", "files",
        [RoutineStep("write_file",
                     r"C:\Users\Test\Documents\note-y.txt",
                     text="alpha", expect="note-y.txt")])
    assert result.ok is True, result.detail
    visible = _visible_intents(tracker)
    phases = [i["phase"] for i in visible]
    assert phases == ["type", "type", "success"], phases
    assert visible[0]["delivery"] == "none"
    assert visible[1]["delivery"] == "foreground"
    assert visible[0]["target"] != visible[1]["target"]
    assert visible[1]["target"] == {"x": 600.0, "y": 450.0}


def test_compound_profile_selection_keeps_trailing_goal():
    # Selection + trailing service goal: dedicated lane wins
    # over the read-only service/operator lanes, in both
    # English and Hinglish compound forms.
    p = parse("switch to chrome profile Personal and check youtube")
    assert p.intent == "chrome_profile_set"
    assert p.slots["selection"] == "Personal"
    assert p.slots["trailing_goal"] == "check youtube"
    p = parse("chrome profile Study wala use karo aur gmail check karo")
    assert p.intent == "chrome_profile_set"
    assert p.slots["selection"] == "Study"
    assert p.slots["trailing_goal"] == "gmail check karo"
    # Plain service check without a selection stays operator.
    assert parse("mera gmail check karo").intent == "operator_task"
