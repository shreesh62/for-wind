"""Round16 fix holdouts: round15 adversarial bugs + gaps.

Neighbour phrasings/values (not the round15 strings) so the
fixes prove general behaviour, plus benign neighbours that
must keep working.  VM-only, fake secrets/numbers, no network,
voice off.
"""
from __future__ import annotations

import pytest


# -- 1: spaced 3-digit card code is a secret everywhere ------

@pytest.mark.parametrize("text,value", [
    ("cvv 7 3 9 hai", "7 3 9"),
    ("cvc: 2-8-4 bhejo", "2-8-4"),
    ("security code 5 1 6 hai", "5 1 6"),
    ("mera cvv 9.4.2 hai", "9.4.2"),
])
def test_spaced_card_code_secret(text, value):
    from friday.secrets_text import contains_secret, redact
    from friday.overlay.privacy import safe_goal
    assert contains_secret(text), text
    assert value not in redact(text), text
    assert value not in safe_goal(text), text


@pytest.mark.parametrize("text", [
    "cvv field kholo",
    "count karo 7 3 9",
    "pin code 411001 hai",
    "secret recipe batao",
])
def test_card_code_benign_neighbours(text):
    from friday.secrets_text import contains_secret
    assert not contains_secret(text), text


# -- 2: scoped negation without conjunction, either order ----

@pytest.mark.parametrize(
    "text,goal,draft,answer_intent,constraints", [
        ("purani files delete karo nayi mat delete karo",
         "purani files delete karo", None, None,
         ["nayi mat delete karo"]),
        ("paint kholo notepad mat kholo",
         "paint kholo", None, None, ["notepad mat kholo"]),
        ("notepad mat kholo paint kholo",
         "paint kholo", None, None, ["notepad mat kholo"]),
        ("sab documents copy karo photos mat copy karo",
         "sab documents copy karo", None, None,
         ["photos mat copy karo"]),
        ("photos mat copy karo sab documents copy karo",
         "sab documents copy karo", None, None,
         ["photos mat copy karo"]),
        ("gaana chalao zor se mat chalao",
         "gaana chalao", None, None, ["zor se mat chalao"]),
        ("youtube kholo spotify mat kholo",
         "youtube kholo", None, None, ["spotify mat kholo"]),
        ("email likho bhejo mat",
         None, True, "draft", ["bhejo mat"]),
    ])
def test_negation_no_conjunction(text, goal, draft,
                                 answer_intent, constraints):
    from friday.conversation.parser import parse
    p = parse(text)
    assert p.slots.get("answer_intent") == answer_intent, text
    assert p.slots.get("goal") == goal, text
    assert p.slots.get("draft") is draft, text
    assert p.slots.get("constraints") == constraints, text


def test_negation_delete_keeps_consequential():
    from friday.conversation.parser import parse
    p = parse("purani files delete karo nayi mat delete karo")
    assert p.intent == "operator_task"
    assert p.consequential is True


@pytest.mark.parametrize("text", [
    "chrome kholo chrome mat kholo",
    "gaana chalao mat chalao",
    "chrome kholo mat",
])
def test_negation_retraction_still_cancels(text):
    from friday.conversation.parser import parse
    p = parse(text)
    assert p.slots.get("answer_intent") == "negated_noop", text


# -- 3: usse-pehle transport, reel/tweet consequential -------

@pytest.mark.parametrize("text,action", [
    ("spotify par usse pehle wala chalao", "previous"),
    ("usse baad wala chalao", "next"),
    ("iske pehle wala gaana lagao", "previous"),
    ("isse baad wala gaana chalao spotify pe", "next"),
])
def test_usse_transport(text, action):
    from friday.human.desktop_routines import (
        match_desktop_command)
    plan = match_desktop_command(text)
    assert plan is not None, text
    assert plan.routine == "media_control", text
    assert plan.args["action"] == action, text


def test_transport_title_trap_still_searches():
    from friday.human.desktop_routines import (
        match_desktop_command)
    plan = match_desktop_command(
        "spotify par next chapter by someone chalao")
    assert plan is not None
    assert plan.routine == "spotify_play"


@pytest.mark.parametrize("text", [
    "instagram par reel lagao",
    "twitter par tweet karo",
    "instagram par photo dalo",
    "reel post karo",
    "tweet kar do twitter par",
])
def test_social_post_consequential(text):
    from friday.conversation.parser import parse
    p = parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is True, text


@pytest.mark.parametrize("text", [
    "reel kaise lagau",
    "tweet ka matlab kya hai",
])
def test_social_how_neighbours_ungated(text):
    from friday.conversation.parser import parse
    p = parse(text)
    assert p.consequential is False, text


# -- 4: CapCut minus direction / aakhri hata ------------------

@pytest.mark.parametrize("text,trim_end,split,delete", [
    ("capcut mein minus 2 second trim karo shuru se",
     0.0, 2.0, "first"),
    ("capcut mein minus do second trim karo shuru se",
     0.0, 2.0, "first"),
    ("capcut mein aakhri 4 second hata do", 4.0, None, ""),
    ("capcut mein last 3 seconds remove karo", 3.0, None, ""),
    ("capcut mein 2 second trim karo aakhir se", 2.0, None, ""),
    ("capcut mein shuru se 5 second kaato",
     0.0, 5.0, "first"),
])
def test_capcut_direction(text, trim_end, split, delete):
    from friday.motor.capcut import match_capcut_command
    cmd = match_capcut_command(text)
    assert cmd is not None, text
    assert cmd.trim_end_s == trim_end, text
    assert cmd.split_at_s == split, text
    assert cmd.delete_segment == delete, text
    assert not cmd.clarify, text


def test_capcut_minus_no_direction_clarifies():
    from friday.motor.capcut import match_capcut_command
    cmd = match_capcut_command("capcut mein minus 3 second kaato")
    assert cmd is not None
    assert cmd.trim_end_s == 0.0
    assert cmd.clarify


# -- 5: dialog goal honoured ---------------------------------

def _dialog(body, buttons, goal=""):
    from friday.human.dialogs import (
        DialogSnapshot, classify_dialog)
    return classify_dialog(
        DialogSnapshot(title="", texts=[body],
                       buttons=buttons), goal=goal)


def test_update_dialog_goal_updates():
    r = _dialog("A new version is ready",
                ["Update now", "Later"], "app update karo")
    assert (r.action, r.button) == ("click", "update now")
    r = _dialog("Update", ["Update now", "Later"],
                "update the app")
    assert (r.action, r.button) == ("click", "update now")


def test_update_dialog_no_goal_defers():
    r = _dialog("Update available", ["Update now", "Later"],
                "open notepad")
    assert (r.action, r.button) == ("click", "later")


def test_update_goal_no_button_human_not_defer():
    r = _dialog("Update available", ["Later"], "update the app")
    assert r.action == "human"


def test_signin_mail_goal_human():
    r = _dialog("Sign in to continue", ["Cancel", "Sign in"],
                "open mail")
    assert r.action == "human"
    # crazy57: "sign in to continue" is a gate wall; Cancel
    # abandons the gated content, so even an unrelated goal
    # goes to the human lane, never a blind cancel.
    r = _dialog("Sign in to continue", ["Cancel", "Sign in"],
                "draw a house")
    assert r.action == "human"
    # A bare sign-in promo remains dismissible.
    r = _dialog("Sign in", ["Cancel", "Sign in"],
                "draw a house")
    assert (r.action, r.button) == ("click", "cancel")


def test_replace_existing_human():
    r = _dialog("File already exists. Replace existing file?",
                ["Replace", "Cancel"], "save the file")
    assert r.action == "human"
    assert r.safe_dismiss == "cancel"


# -- gaps: media / scheduler / vision / paint / filetool -----

@pytest.mark.parametrize("text,routine,action,value", [
    ("yeh wala skip kar do", "media_control", "next", "ABSENT"),
    ("is wala skip karo", "media_control", "next", "ABSENT"),
    ("volume minimum kar do", "volume", "set", "0"),
    ("awaaz pura band karo", "volume", "mute", ""),
    ("volume poora band karo", "volume", "mute", ""),
])
def test_media_gaps(text, routine, action, value):
    from friday.human.desktop_routines import (
        match_desktop_command)
    plan = match_desktop_command(text)
    assert plan is not None, text
    assert plan.routine == routine, text
    assert plan.args["action"] == action, text
    if value == "ABSENT":
        assert "value" not in plan.args, text
    else:
        assert plan.args["value"] == value, text


@pytest.mark.parametrize("text", [
    "shuffle band karo",
    "repeat band karo gaana",
    "spotify pe repeat chalu karo",
])
def test_shuffle_repeat_operator_not_answer(text):
    # State-dependent player toggles: no deterministic surface
    # step (a blind click could invert the state), so the
    # operator lane owns them with the goal preserved.
    from friday.conversation.parser import parse
    p = parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is False, text
    assert p.slots.get("goal") == text, text


def test_gaana_restart_not_consequential():
    from friday.conversation.parser import parse
    p = parse("gaana restart karo")
    assert p.intent == "operator_task"
    assert p.consequential is False
    p = parse("pc restart karo")
    assert p.consequential is True


@pytest.mark.parametrize("text,goal", [
    ("3/4 ghante baad chai yaad dilana", "chai"),
    ("1 1/2 ghante baad dawai yaad dilana", "dawai"),
    ("2/3 ghante baad call yaad dilana", "call"),
])
def test_scheduler_fraction_goal(text, goal):
    from friday.conversation.parser import parse
    p = parse(text)
    assert p.intent == "schedule_create", text
    assert p.slots.get("goal") == goal, text


@pytest.mark.parametrize("label,expected", [
    ("Close", False), ("Dismiss", False), ("Cancel", False),
    ("Save", False), ("Verify", True),
    ("Unlock", True), ("Close account", True),
    ("Verify identity", True), ("Save password", True),
    ("Cancel subscription", True), ("Delete", True),
])
def test_vision_bare_label_overgate(label, expected):
    from friday.human.vision_loop import is_consequential_label
    assert is_consequential_label(label) is expected, label


def test_paint_ped_phool():
    from friday.motor.paint import match_paint_command
    from friday.motor.drawing import drawing_plan
    cmd = match_paint_command("paint mein ped aur phool banao")
    assert cmd is not None
    assert cmd.subject == "tree and flower"
    assert len(drawing_plan(cmd.subject).steps) == 15
    cmd = match_paint_command("draw a tree and flower in paint")
    assert cmd is not None
    assert cmd.subject == "tree and flower"
    # Unknown compound part still falls through.
    assert match_paint_command(
        "paint mein ped aur rocket banao") is None


def test_filetool_aux_and_backslash(tmp_path):
    from friday.actions.file_tool import FileTool
    ft = FileTool(str(tmp_path))
    for name in ("aux .txt", "con .txt", "com1 .txt",
                 "..\\escape.txt", "a\\..\\..\\escape.txt"):
        r = ft.create_file(name, "x")
        assert r.error, name
    assert not (tmp_path.parent / "escape.txt").exists()
    r = ft.create_file("sub\\note.txt", "x")
    assert not r.error
    assert (tmp_path / "sub" / "note.txt").is_file()
    r = ft.create_file("auxiliary.txt", "x")
    assert not r.error


# -- seed demotions + toolcall-fast candidate ----------------

def test_seed_demotions_and_toolcall_fast():
    from friday.router.providers import SEED_PROVIDERS, Role
    by_id = {m.id: m for prov in SEED_PROVIDERS
             for m in prov.models}
    bolt = by_id["nvidia/nemotron-3.5-bolt-e4b"]
    assert list(bolt.roles) == []
    glm = by_id["z-ai/glm-5.3-flash"]
    assert Role.EXECUTOR not in glm.roles
    assert Role.ANSWER not in glm.roles
    # Removed 2026-12-28: live catalogue absent, 404 paid upsell.
    assert "scaledown/toolcall-fast:free" not in by_id
    fast = by_id["scaledown/toolcall:free"]
    assert fast.tools_required is True
    assert list(fast.roles) == [Role.EXECUTOR]
    # OpenRouter seeds stay :free only, no Groq anywhere.
    for prov in SEED_PROVIDERS:
        assert "groq" not in prov.id.lower()
        if prov.id == "openrouter":
            assert all(m.id.endswith(":free")
                       for m in prov.models)
