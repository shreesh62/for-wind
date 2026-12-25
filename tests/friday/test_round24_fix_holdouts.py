"""Round24 fix holdouts: round23 adversarial bugs + gaps.

Neighbour phrasings/values (not the round23 strings) so the
fixes prove general behaviour, plus benign neighbours that
must keep working.  VM-only, no network, voice off.
"""
from __future__ import annotations

import pytest


def _parse(text):
    from friday.conversation.parser import parse
    return parse(text)


def _plan(text):
    from friday.human.desktop_routines import (
        match_desktop_command)
    return match_desktop_command(text)


# -- 1: music-surface follow is social, player verbs are not --

@pytest.mark.parametrize("text", [
    "soundcloud par singer ko unfollow kar do",
    "jiosaavn par band ko follow karo",
    "amazon music par creator follow kar do",
    "follow the band on soundcloud",
    "unfollow karo apple music par",
    "spotify par gaana dekho aur follow",
    "artist ko follow karo",
    "playlist follow kar do",
    "channel ko unfollow karo",
])
def test_music_follow_gated(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is True, text


@pytest.mark.parametrize("text", [
    "soundcloud par gaana like karo",
    "spotify par track save karo",
    "apple music par gaana dislike karo",
    "steps follow karo",
    "instructions follow karo",
    "spotify par playlist dekho",
    "spotify par artist dekho",
])
def test_player_and_viewing_not_gated(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is False, text


# -- 2: vision label class aligns with the parser gate ---------

@pytest.mark.parametrize("label", [
    "Follow artist", "Unfollow", "Join server",
    "Join community", "Leave channel", "Pin this post",
    "Unpin", "Save to playlist", "Save video",
    "Like this video", "Dislike", "React with heart",
    "Upvote", "Downvote", "Mute notifications",
    "Unmute", "Leave", "Join meeting",
])
def test_vision_social_labels_gated(label):
    from friday.human.vision_loop import is_consequential_label
    assert is_consequential_label(label) is True, label


@pytest.mark.parametrize("label", [
    # Document/browser/player-shape exceptions and nouns.
    "Save", "Save draft", "Mute tab", "Pin tab",
    "Unpin tab", "Mute window", "Followers", "Following",
    "Members", "Liked Songs", "Morning Pages",
    "Continue reading", "Close tab", "Play", "Next",
])
def test_vision_ordinary_labels_not_gated(label):
    from friday.human.vision_loop import is_consequential_label
    assert is_consequential_label(label) is False, label


# -- 3: volume negation is a noop, scoped negation survives ----

@pytest.mark.parametrize("text", [
    "chrome ka volume mat ghatao",
    "awaaz mat dhire karo",
    "sound mat tez karo",
    "youtube ki awaaz mat badha do",
    "volume mat set karo",
    "spotify ka volume badhao mat",
    "awaaz ghatao mat",
])
def test_volume_negation_noop(text):
    p = _parse(text)
    assert p.intent == "answer", text
    assert p.slots.get("answer_intent") == "negated_noop", text
    assert p.consequential is False, text
    assert _plan(text) is None, text


@pytest.mark.parametrize("text,goal,constraint", [
    ("gaana chalao, awaaz mat badhao", "gaana chalao",
     "awaaz mat badhao"),
    ("volume badhao, gaana mat chalao", "volume badhao",
     "gaana mat chalao"),
    ("gaana chalao volume mat ghatao", "gaana chalao",
     "volume mat ghatao"),
])
def test_scoped_volume_negation_keeps_main(text, goal,
                                           constraint):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.slots.get("goal") == goal, text
    assert p.slots.get("constraints") == [constraint], text


# -- gaps: create surfaces/objects, bell, members viewing ------

@pytest.mark.parametrize("text", [
    "make a group on whatsapp",
    "create a channel on discord",
    "apple music par playlist banao",
    "soundcloud par playlist create karo",
    "server create karo discord par",
    "group create karo whatsapp par",
    "playlist bana do spotify par",
    "bell icon press karo subscribe ke liye",
    "notification bell enable karo",
    "twitch par bell dabao",
    "subscribe ke liye bell dabao youtube par",
])
def test_create_and_bell_gated(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is True, text


@pytest.mark.parametrize("text", [
    "whatsapp par participants dekho",
    "telegram par admins dekho",
    "discord par groups dekho",
    "discord par server dekho",
    "youtube par bell icon check karo",
    "kick par members check karo",
])
def test_members_viewing_read_only(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is False, text
    assert p.slots.get("read_only") is True, text


def test_members_viewing_compound_still_gates():
    p = _parse("discord par members dekho aur follow karo")
    assert p.intent == "operator_task"
    assert p.consequential is True


# -- gaps: feminine/video/sunao media transport ----------------

@pytest.mark.parametrize("text,action", [
    ("agli wali ko bajao", "next"),
    ("pichli wali ko sunao", "previous"),
    ("agle video ko dikhao", "next"),
    ("pichli video ko chalao", "previous"),
    ("youtube par agla video chalao", "next"),
    ("spotify par pichli wali chalao", "previous"),
    ("pichli wali spotify par chalao", "previous"),
    ("agle track ko sunao", "next"),
    ("pichla track sunao", "previous"),
])
def test_media_direction_neighbours_plan(text, action):
    plan = _plan(text)
    assert plan.args.get("action") == action, text
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is False, text


@pytest.mark.parametrize("text", [
    "agli kahani sunao",
    "pichla safar sunao",
    "agle pyaar ko sunao",
])
def test_media_title_traps_no_transport_plan(text):
    assert _plan(text) is None, text
    assert _parse(text).intent == "answer", text


# -- gaps: person-possessive volume ----------------------------

@pytest.mark.parametrize("text,action,value", [
    ("mera volume full karo", "set", "100"),
    ("apni awaaz band karo", "mute", ""),
    ("mere sound ko kam karo", "down", "10"),
    ("my sound badhao", "up", "10"),
    ("apna volume 55 karo", "set", "55"),
    ("meri awaaz tez karo", "up", "10"),
])
def test_person_possessive_volume(text, action, value):
    plan = _plan(text)
    assert plan.routine == "volume", text
    assert plan.args.get("action") == action, text
    assert plan.args.get("value") == value, text
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is False, text


@pytest.mark.parametrize("text,intent", [
    ("mera volume kitna hai", "memory_ask"),
    ("meri awaaz kaisi hai", "memory_remember"),
])
def test_possessive_volume_statement_not_command(text,
                                                 intent):
    p = _parse(text)
    assert p.intent == intent, text
    assert _plan(text) is None, text
