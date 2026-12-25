"""Round22 fix holdouts: round21 adversarial bugs + gaps.

Neighbour phrasings/values (not the round21 strings) so the
fixes prove general behaviour, plus benign neighbours that
must keep working.  VM-only, fake secrets, no network,
voice off.
"""
from __future__ import annotations

import pytest


# -- 1: second-person possessive filler leaks ------------------

@pytest.mark.parametrize("text,value", [
    ("password aapki wali hai Xk9!mQ2", "Xk9!mQ2"),
    ("password hai aapka Qw8zX1p", "Qw8zX1p"),
    ("otp aapka hai 552910", "552910"),
    ("cvv tumhari wali 517", "517"),
    ("password is mine Qw8zX1p", "Qw8zX1p"),
    ("password is yours Mn7k2Pq", "Mn7k2Pq"),
    ("password tera wala hai Mn7k2Pq", "Mn7k2Pq"),
    ("pin aapka wala hai 8642", "8642"),
    ("pin tumhari hai 7392", "7392"),
    ("api key tumhara wala hai Ab3dE6gH", "Ab3dE6gH"),
    ("secret aapka hai Kj8hG4f", "Kj8hG4f"),
])
def test_second_person_possessive_secret(text, value):
    from friday.secrets_text import contains_secret, redact
    from friday.overlay.privacy import safe_goal
    assert contains_secret(text), text
    assert value not in redact(text), text
    assert value not in safe_goal(text), text


@pytest.mark.parametrize("text", [
    # Possessive / UI noun with no value states no secret.
    "password hai aapka",
    "otp tumhara hai",
    "password is mine",
    "password aapka wala page kholo",
    "password wala button kahan hai",
    "password tumhara wala option kholo",
    "token tumhara wala economy",
    "cookie aapki wali chocolate",
    "pin code 411001",
])
def test_possessive_no_value_not_secret(text):
    from friday.secrets_text import contains_secret, redact
    assert not contains_secret(text), text
    assert redact(text) == text, text


# -- 2: CapCut central middle ----------------------------------

@pytest.mark.parametrize("text", [
    "capcut central se 2 second hatao",
    "capcut mein central hissa 4 second trim karo",
    "capcut mein midpoint se 4 second cut karo",
])
def test_capcut_central_middle_clarifies(text):
    from friday.motor.capcut import match_capcut_command
    cmd = match_capcut_command(text)
    assert cmd is not None, text
    assert cmd.clarify == (
        "Beech se kaatne ke liye split point batao -- kis second par split karke kaunsa part hataun? Shuru se ya aakhir se trim hai to woh bhi bata do, phir main edit kar dunga."), text
    assert cmd.trim_end_s == 0, text


@pytest.mark.parametrize("text,split,trim", [
    ("capcut beech mein 5 second par split karo", 5.0, 0.0),
    ("capcut shuru se 3 second kaato", 3.0, 0.0),
    ("capcut aakhir se 3 second kaato", None, 3.0),
])
def test_capcut_direction_neighbours_exact_r22(text, split, trim):
    from friday.motor.capcut import match_capcut_command
    cmd = match_capcut_command(text)
    assert cmd is not None, text
    assert cmd.clarify == "", text
    assert cmd.split_at_s == split, text
    assert cmd.trim_end_s == trim, text


# -- 3: social action verbs / viewing compounds / board --------

@pytest.mark.parametrize("text", [
    "kick par follow kar do",
    "follow karo twitch par",
    "youtube channel subscribe kar do",
    "youtube par playlist banao",
    "board banao pinterest par",
    "follow him on twitch",
    "subscribe to the channel on youtube",
    "pin this on pinterest",
    # "like this video on youtube" / reel-like moved to
    # the player lane in round30 (round29 over-gate gap).
    "youtube par video dekho aur subscribe",
    "twitch par stream dekho aur follow kar do",
    "pinterest par pin dekho aur save kar do",
    "reddit par post padho aur downvote karo",
])
def test_social_action_gated_r22(text):
    from friday.conversation.parser import parse
    p = parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is True, text


@pytest.mark.parametrize("text", [
    "pinterest par board dekho",
    "twitch par followers check karo",
    "youtube par likes dekho",
    "instagram par saved post dekho",
    "pinterest par pin dekho",
    "discord par chat padho",
    "kick par chat dekho",
    "twitch par chat kholo",
    "threads par post dekho",
])
def test_social_viewing_not_gated_r22(text):
    from friday.conversation.parser import parse
    p = parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is False, text
    assert p.slots.get("read_only") is True, text


def test_player_like_not_gated():
    from friday.conversation.parser import parse
    for text in ("gaana like karo", "spotify par like karo"):
        p = parse(text)
        assert p.intent == "operator_task", text
        assert p.consequential is False, text


# -- gaps: media oblique / service-possessive volume -----------

@pytest.mark.parametrize("text,action", [
    ("pichle gaane ko bajao", "previous"),
    ("pichle track ko phir se chalao", "previous"),
    ("agle gaane ko chalao", "next"),
    ("agle track ko dobara chalao", "next"),
])
def test_media_oblique_plans(text, action):
    from friday.conversation.parser import parse
    from friday.human.desktop_routines import (
        match_desktop_command)
    plan = match_desktop_command(text)
    assert plan is not None, text
    assert plan.args.get("action") == action, text
    p = parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is False, text


def test_media_restart_neighbour_still_restart():
    from friday.human.desktop_routines import (
        match_desktop_command)
    plan = match_desktop_command("gaana dobara chalao")
    assert plan is not None
    assert plan.args.get("action") == "restart"


@pytest.mark.parametrize("text,action", [
    ("spotify ka volume tez karo", "up"),
    ("chrome ki awaaz kam karo", "down"),
    ("youtube ki awaaz badhao", "up"),
    ("chrome ka volume 40 karo", "set"),
])
def test_service_possessive_volume(text, action):
    from friday.conversation.parser import parse
    from friday.human.desktop_routines import (
        match_desktop_command)
    plan = match_desktop_command(text)
    assert plan is not None, text
    assert plan.routine == "volume", text
    assert plan.args.get("action") == action, text
    p = parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is False, text
