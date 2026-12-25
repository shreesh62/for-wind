"""Round18 fix holdouts: round17 adversarial bugs + gaps.

Neighbour phrasings/values (not the round17 strings) so the
fixes prove general behaviour, plus benign neighbours that
must keep working.  VM-only, fake secrets/numbers, no
network, voice off.
"""
from __future__ import annotations

import pytest


# -- 1: card-code labels / filler / spacing / word-digit PIN -

@pytest.mark.parametrize("text,value", [
    ("card security number 7 1 8 hai", "7 1 8"),
    ("security number 3 0 5 bhejo", "3 0 5"),
    ("card verification value 9 2 4 hai", "9 2 4"),
    ("card ke peeche wala number 1 6 3 hai", "1 6 3"),
    ("peeche likha code 8 8 2 hai", "8 8 2"),
    ("pin paanch chhe saat aath hai", "paanch chhe saat aath"),
    ("atm pin do teen chaar paanch", "do teen chaar paanch"),
    ("otp nine eight seven six hai", "nine eight seven six"),
    ("cvv  5  9  1  hai", "5  9  1"),
    ("cvv number 6 4 2 hai", "6 4 2"),
    ("cvc code 7 3 0 9 hai", "7 3 0 9"),
    ("cvv number hai 642", "642"),
    ("pin batao 7319", "7319"),
])
def test_card_code_and_word_digit_secret(text, value):
    from friday.secrets_text import contains_secret, redact
    from friday.overlay.privacy import safe_goal
    assert contains_secret(text), text
    assert value not in redact(text), text
    assert value not in safe_goal(text), text


@pytest.mark.parametrize("text", [
    "cvv ka matlab kya hai",
    "security code wala page kholo",
    "cvv full form batao",
    "pin code 411001 hai",
    "count karo 5 9 1",
    "card security page kholo",
])
def test_card_code_benign_neighbours_r18(text):
    from friday.secrets_text import contains_secret
    assert not contains_secret(text), text


# -- 2: mixed-fraction scheduler ------------------------------

@pytest.mark.parametrize("text,secs", [
    ("1 3/4 ghante baad dawai yaad dilana", 6300),
    ("2 1/4 ghante baad call yaad dilana", 8100),
    ("1 2/3 ghante baad chai yaad dilana", 6000),
    ("2 3/4 ghante baad meeting yaad dilana", 9900),
    ("remind me in 1 1/2 hours to call", 5400),
    ("do 1/4 ghante baad chai yaad dilana", 8100),
    ("3/4 ghante baad chai yaad dilana", 2700),
])
def test_mixed_fraction_duration(text, secs):
    from friday.conversation.parser import parse
    p = parse(text, now=1_000_000)
    assert p.intent == "schedule_create", text
    assert p.slots["when"]["run_at"] == 1_000_000 + secs, text
    assert "/" not in str(p.slots.get("goal", "")), text


# -- 3: CapCut start/middle direction -------------------------

@pytest.mark.parametrize("text,split,trim", [
    ("capcut mein start se 3 second trim karo", 3.0, 0.0),
    ("capcut mein shuru wala 5 second kaato", 5.0, 0.0),
    ("capcut mein shuru wala hissa 2 second kaato", 2.0, 0.0),
    ("capcut mein 4 second trim karo start se", 4.0, 0.0),
    ("capcut mein aakhir wala 3 second kaato", None, 3.0),
])
def test_capcut_start_direction(text, split, trim):
    from friday.motor.capcut import match_capcut_command
    cmd = match_capcut_command(text)
    assert cmd is not None, text
    assert cmd.split_at_s == split, text
    assert cmd.trim_end_s == trim, text
    assert not cmd.clarify, text


@pytest.mark.parametrize("text", [
    "capcut mein beech se 3 second kaato",
    "capcut mein beech mein se 2 second kaato",
    "capcut mein middle se 4 second kaato",
    "capcut mein beech wala hissa 3 second hatao",
])
def test_capcut_middle_clarifies(text):
    from friday.motor.capcut import match_capcut_command
    cmd = match_capcut_command(text)
    assert cmd is not None, text
    assert cmd.clarify, text
    assert cmd.trim_end_s == 0.0, text


# -- 4: social comment/reply/live/telegram consequential ------

@pytest.mark.parametrize("text", [
    "instagram par comment karo",
    "youtube par comment likho",
    "twitter par reply karo",
    "reply likho twitter par",
    "comment likho instagram par",
    "youtube par live stream shuru karo",
    "live jao instagram par",
    "go live on youtube",
    "telegram par post karo",
    "discord par post karo",
])
def test_social_public_actions_consequential(text):
    from friday.conversation.parser import parse
    p = parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is True, text
    assert p.slots.get("goal") == text, text


@pytest.mark.parametrize("text", [
    "instagram par comments dekho",
    "live cricket dekho youtube par",
    "comment ka matlab kya hai",
    "youtube par video dekho",
])
def test_social_viewing_ungated(text):
    from friday.conversation.parser import parse
    p = parse(text)
    assert p.consequential is False, text


# -- 5: scoped negation residues ------------------------------

@pytest.mark.parametrize("text,goal_part,constraint_part", [
    ("awaaz tez karo dheere mat karo", "awaaz", "dheere"),
    ("sound tez karo dhire mat karo", "sound", "dhire"),
    ("screenshot lo recording mat lo", "screenshot",
     "recording"),
    ("photo lo video mat lo", "photo", "video"),
    ("recording lo screenshot mat lo", "recording",
     "screenshot"),
])
def test_negation_manner_and_capture(text, goal_part,
                                     constraint_part):
    from friday.conversation.parser import parse
    p = parse(text)
    assert p.intent == "operator_task", text
    assert goal_part in str(p.slots.get("goal", "")), text
    joined = " ".join(p.slots.get("constraints", []))
    assert constraint_part in joined, text


@pytest.mark.parametrize("text", [
    "paint kholo notepad mat kholo calculator kholo",
    "paint kholo calculator kholo notepad mat kholo",
    "notepad mat kholo paint kholo calculator kholo",
    "paint kholo, notepad mat kholo, calculator kholo",
])
def test_negation_triple_clause(text):
    from friday.conversation.parser import parse
    p = parse(text)
    goal = str(p.slots.get("goal", ""))
    assert "paint" in goal and "calculator" in goal, text
    joined = " ".join(p.slots.get("constraints", []))
    assert "notepad" in joined, text
    assert "paint" not in joined, text


@pytest.mark.parametrize("text", [
    "chrome kholo chrome mat kholo",
    "gaana chalao mat chalao",
])
def test_negation_retraction_still_cancels_r18(text):
    from friday.conversation.parser import parse
    p = parse(text)
    assert p.slots.get("answer_intent") == "negated_noop", text


# -- gaps: media plans, app restart, dialog, vision, paint ----

@pytest.mark.parametrize("text,action", [
    ("baad wala track chalao", "next"),
    ("pichla wala phir chalao", "previous"),
    ("skip kar do isko", "next"),
    ("agla wala skip karo", "next"),
    ("isko skip karo", "next"),
])
def test_media_transport_plans_r18(text, action):
    from friday.human.desktop_routines import (
        match_desktop_command)
    plan = match_desktop_command(text)
    assert plan is not None, text
    assert plan.args.get("action") == action, text


@pytest.mark.parametrize("text,action,value", [
    ("volume zero kar do spotify pe", "set", "0"),
    ("sound pura band karo", "mute", ""),
    ("mute hatao", "unmute", ""),
    ("awaaz wapas chalu karo", "unmute", ""),
    ("sound wapas lao", "unmute", ""),
])
def test_volume_unmute_plans_r18(text, action, value):
    from friday.human.desktop_routines import (
        match_desktop_command)
    plan = match_desktop_command(text)
    assert plan is not None, text
    assert plan.args.get("action") == action, text
    assert plan.args.get("value") == value, text


def test_title_trap_still_searches_r18():
    from friday.human.desktop_routines import (
        match_desktop_command)
    plan = match_desktop_command(
        "spotify pe pehle wala pyaar chalao")
    assert plan is not None
    assert plan.routine == "spotify_play"
    plan = match_desktop_command("pehle wala gaana chalao")
    assert plan.args.get("action") == "previous"


@pytest.mark.parametrize("text,expected", [
    ("chrome restart karo", False),
    ("restart chrome", False),
    ("spotify restart karo", False),
    ("pc restart karo", True),
    ("laptop restart karo", True),
])
def test_app_restart_not_consequential(text, expected):
    from friday.conversation.parser import parse
    p = parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is expected, text


def test_dialog_install_now_shape():
    from friday.human.dialogs import (
        DialogSnapshot, classify_dialog)

    def decide(body, buttons, goal):
        return classify_dialog(
            DialogSnapshot(texts=[body], buttons=buttons),
            goal=goal)

    d = decide("A new version is available",
               ["Install now", "Remind me later"],
               "app update karo")
    assert d.action == "click" and d.button == "install now"
    d = decide("Update available",
               ["Install now", "Remind me later"],
               "video chalao")
    assert d.action == "click"
    assert d.button == "remind me later"
    d = decide("A new version is available",
               ["Download now", "Later"], "app update karo")
    assert d.action == "click" and d.button == "download now"


@pytest.mark.parametrize("label,expected", [
    ("Enable", True), ("Turn on", True), ("Activate", True),
    ("OK", False), ("Okay", False),
    ("Enable backup", True), ("Turn on sync", True),
    ("Turn on flashlight", False), ("Verify", True),
    ("Close", False),
])
def test_vision_bare_enable_turn_on(label, expected):
    from friday.human.vision_loop import is_consequential_label
    assert is_consequential_label(label) is expected, label


@pytest.mark.parametrize("text,subject,steps", [
    ("paint mein titli banao", "butterfly", 8),
    ("paint mein naav banao", "boat", 7),
    ("paint mein machli banao", "fish", 7),
    ("draw a butterfly in paint", "butterfly", 8),
    ("draw a boat in paint", "boat", 7),
])
def test_paint_new_subjects(text, subject, steps):
    from friday.motor.paint import match_paint_command
    from friday.motor.drawing import drawing_plan
    cmd = match_paint_command(text)
    assert cmd is not None, text
    assert cmd.subject == subject, text
    assert len(drawing_plan(cmd.subject).steps) == steps, text


def test_paint_per_part_colour_compound():
    from friday.motor.paint import match_paint_command
    from friday.motor.drawing import drawing_plan
    cmd = match_paint_command(
        "paint mein lal phool aur hara ped banao")
    assert cmd is not None
    assert cmd.subject == "flower and tree"
    assert cmd.subject_colors == {"flower": "red",
                                  "tree": "green"}
    plan = drawing_plan(cmd.subject, color=cmd.color,
                        colors=cmd.subject_colors)
    colours = {s.stroke.style.color for s in plan.steps}
    assert colours == {"red", "green"}
    cmd = match_paint_command(
        "draw a red flower and green tree in paint")
    assert cmd is not None
    assert cmd.subject_colors == {"flower": "red",
                                  "tree": "green"}
    assert match_paint_command(
        "paint mein ped aur rocket banao") is None


def test_filetool_device_names_r18(tmp_path):
    from friday.actions.file_tool import FileTool
    ft = FileTool(str(tmp_path))
    for name in ("CONIN$.txt", "CONOUT$.txt", "com0.txt",
                 "lpt0.txt", "clock$.txt"):
        r = ft.create_file(name, "x")
        assert r.error, name
    r = ft.create_file("ordinary-notes.txt", "x")
    assert not r.error
