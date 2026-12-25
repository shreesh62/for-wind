"""Round20 fix holdouts: round19 adversarial bugs + gaps.

Neighbour phrasings/values (not the round19 strings) so the
fixes prove general behaviour, plus benign neighbours that
must keep working.  VM-only, fake secrets, no network,
voice off.
"""
from __future__ import annotations

import pytest


# -- 1: password possessive filler ----------------------------

@pytest.mark.parametrize("text,value", [
    ("password hai meri wali Zk7!pQ9", "Zk7!pQ9"),
    ("password uska hai Mn4x8Kq", "Mn4x8Kq"),
    ("password is my Qw9zX2p", "Qw9zX2p"),
    ("passwd mera wala hai Rt5yU8i", "Rt5yU8i"),
    ("api key hai mera wala Ab3dE6gH", "Ab3dE6gH"),
    ("secret hai mera wala Kj8hG4f", "Kj8hG4f"),
    ("otp hai mera wala 731942", "731942"),
    ("pin mera hai 4829", "4829"),
])
def test_possessive_filler_secret(text, value):
    from friday.secrets_text import contains_secret, redact
    from friday.overlay.privacy import safe_goal
    assert contains_secret(text), text
    assert value not in redact(text), text
    assert value not in safe_goal(text), text


@pytest.mark.parametrize("text", [
    "password mera wala page kholo",
    "password meri wali file kholo",
    "token mera wala economy",
    "cookie meri wali chocolate",
    "session mera wala kal hai",
    "password wala matlab batao",
    "pin code 411001 hai",
    "password hai mera",
    "my password manager kholo",
])
def test_possessive_filler_benign_neighbours(text):
    from friday.secrets_text import contains_secret
    assert not contains_secret(text), text


# -- 2: CapCut darmiyan / middle direction --------------------

@pytest.mark.parametrize("text", [
    "capcut mein darmiyaan se 4 second hatao",
    "capcut mein darmiyan wala part 2 second trim karo",
    "capcut mein beechon se 3 second kaato",
    "capcut mein madhya se 5 second kaato",
    "capcut mein midway se 3 second cut karo",
    "capcut mein darmiyan wala hissa delete karo",
])
def test_capcut_middle_direction_clarifies(text):
    from friday.motor.capcut import match_capcut_command
    cmd = match_capcut_command(text)
    assert cmd is not None, text
    assert cmd.clarify == (
        "Beech se kaatne ke liye split point batao -- kis second par split karke kaunsa part hataun? Shuru se ya aakhir se trim hai to woh bhi bata do, phir main edit kar dunga."), text
    assert cmd.trim_end_s == 0, text


@pytest.mark.parametrize("text,split,trim", [
    ("capcut mein darmiyan mein 5 second par split karo",
     5.0, 0.0),
    ("capcut mein shuru se 3 second kaato", 3.0, 0.0),
    ("capcut mein aakhir se 3 second kaato", None, 3.0),
])
def test_capcut_direction_neighbours_still_exact(
        text, split, trim):
    from friday.motor.capcut import match_capcut_command
    cmd = match_capcut_command(text)
    assert cmd is not None, text
    assert cmd.clarify == "", text
    assert cmd.split_at_s == split, text
    assert cmd.trim_end_s == trim, text


# -- 3: twitch/kick/pinterest social surface + viewing --------

@pytest.mark.parametrize("text", [
    "kick par live jao",
    "pinterest par post karo",
    "twitch par stream shuru karo",
    "stream chalu karo kick par",
    "twitch par comment likho",
    "comment karo twitch par",
    "instagram par story lagao",
    "threads par post dekho aur comment karo",
    "instagram par post dekho aur delete karo",
])
def test_social_surface_gated(text):
    from friday.conversation.parser import parse
    p = parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is True, text


@pytest.mark.parametrize("text", [
    "twitch par stream dekho",
    "kick par live stream dekho",
    "instagram par comments check karo",
    "reddit par comments padho",
    "youtube par video dekho",
    "twitch par post padho",
    "facebook par story dekho",
])
def test_social_viewing_not_gated(text):
    from friday.conversation.parser import parse
    p = parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is False, text
    assert p.slots.get("read_only") is True, text


# -- gaps: media repeat / skip object / unmute service --------

@pytest.mark.parametrize("text,action", [
    ("pichle wala dobara bajao", "previous"),
    ("previous gaana phir se chalao", "previous"),
    ("pichla track chalao dobara", "previous"),
    ("agla wala phir se chalao", "next"),
    ("baad wala gaana dobara chalao", "next"),
    ("iss gaane ko skip kar do", "next"),
    ("yeh track ko skip karo", "next"),
    ("gaane ko skip karo", "next"),
    ("next gaana skip karo", "next"),
    ("skip kar do is track ko", "next"),
    ("skip karo agla gaana", "next"),
])
def test_media_transport_plans_r20(text, action):
    from friday.conversation.parser import parse
    from friday.human.desktop_routines import (
        match_desktop_command)
    plan = match_desktop_command(text)
    assert plan is not None, text
    assert plan.args.get("action") == action, text
    p = parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is False, text


@pytest.mark.parametrize("text,action", [
    ("spotify unmute", "unmute"),
    ("unmute spotify", "unmute"),
    ("youtube par unmute karo", "unmute"),
    ("mute kar do spotify pe", "mute"),
    ("spotify pe mute hatao", "unmute"),
    ("awaaz wapas chalu karo spotify pe", "unmute"),
])
def test_volume_service_plans_r20(text, action):
    from friday.conversation.parser import parse
    from friday.human.desktop_routines import (
        match_desktop_command)
    plan = match_desktop_command(text)
    assert plan is not None, text
    assert plan.args.get("action") == action, text
    p = parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is False, text


def test_media_title_and_restart_traps_r20():
    from friday.human.desktop_routines import (
        match_desktop_command)
    plan = match_desktop_command(
        "spotify pe pehle wala pyaar chalao")
    assert plan is not None
    assert plan.routine == "spotify_play"
    plan = match_desktop_command(
        "pehle wala ishq spotify pe chalao")
    assert plan is not None
    assert plan.routine == "spotify_play"
    plan = match_desktop_command("gaana dobara chalao")
    assert plan is not None
    assert plan.args.get("action") == "restart"


# -- gaps: vision switch/power/enable/activate ----------------

@pytest.mark.parametrize("label,expected", [
    ("Switch on now", True), ("Power off now", True),
    ("Turn it off", True), ("Switch it on", True),
    ("Enable it", True), ("Activate please", True),
    ("Power on now", True), ("Switch off now", True),
    ("Enable later", False), ("Switch account", False),
    ("Power", False), ("Turn on flashlight now", False),
    ("Enable flashlight", False), ("OK", False),
    ("Okay now", False), ("Continue reading", False),
])
def test_vision_bare_commit_labels_r20(label, expected):
    from friday.human.vision_loop import is_consequential_label
    assert is_consequential_label(label) is expected, label
