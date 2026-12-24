"""Round26 fix holdouts: round25 adversarial bugs + gaps.

Neighbour phrasings/values (not the round25 strings) so the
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


# -- 1: wynk/gaana/hungama are music surfaces ------------------

@pytest.mark.parametrize("text", [
    "follow the vocalist on wynk",
    "unfollow the creator on hungama",
    "gaana par band ko follow kar do",
    "follow karo hungama par",
    "wynk par singer ko unfollow karo",
    "create a playlist on wynk",
    "hungama par playlist banao",
])
def test_new_music_surface_follow_gated(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is True, text


@pytest.mark.parametrize("text", [
    "wynk par track like karo",
    "hungama par gaana dislike karo",
    "wynk par artist dekho",
    "hungama par members check karo",
])
def test_new_music_surface_player_viewing_not_gated(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is False, text


# -- 2: bell-on / notification-on / viewing compound -----------

@pytest.mark.parametrize("text", [
    "bell on kar do twitch par",
    "notifications on karo instagram par",
    "channel ke liye bell icon dabao",
    "subscribers dekho aur bell dabao twitch par",
    "members check karo aur notification on karo youtube par",
    "turn on notifications for the channel on youtube",
    "bell chalu karo youtube par",
])
def test_bell_on_gated(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is True, text
    assert p.slots.get("read_only") is not True, text


@pytest.mark.parametrize("text", [
    "youtube par bell icon dekho",
    "instagram par notifications dekho",
    "ghar ki bell dabao",
])
def test_bell_viewing_and_physical_not_gated(text):
    p = _parse(text)
    assert p.consequential is False, text


# -- 3: hamara-family possessive secrets ------------------------

@pytest.mark.parametrize("text,value", [
    ("api key hamari hai Kx82mdPq77", "Kx82mdPq77"),
    ("otp hai hamara 731905", "731905"),
    ("pin hamari hai 9052", "9052"),
    ("token hai humara Qw77zx12", "Qw77zx12"),
    ("password hamare wala hai Tr55bn98", "Tr55bn98"),
    ("secret hamara hai Mn44vc76", "Mn44vc76"),
    ("hamari passwordZx81qw", "Zx81qw"),
    ("token unka hai plokmijn", "plokmijn"),
])
def test_hamara_secret_detected_and_redacted(text, value):
    from friday.overlay.privacy import safe_goal
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(text) is True, text
    assert value not in redact(text), text
    assert value not in safe_goal(text), text


@pytest.mark.parametrize("text", [
    "password hamara hai",
    "token hamari wali hai",
    "otp hamara kab aayega",
    "hamara token economy wala plan",
])
def test_hamara_no_value_not_secret(text):
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(text) is False, text
    assert redact(text) == text, text


# -- gaps: youtube-music player save ----------------------------

@pytest.mark.parametrize("text", [
    "youtube music par track save kar do",
    "song save karo youtube par",
    "youtube par gaana dislike karo",
    "save the track on youtube music",
    "like this song on hungama",
])
def test_youtube_music_player_not_gated(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is False, text


@pytest.mark.parametrize("text", [
    # "youtube par video save karo" moved to the player
    # lane in round30 (round29 over-gate gap).
    "instagram par gaana save karo",
    "youtube music par gaana save karo aur artist follow karo",
])
def test_social_save_still_gated(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is True, text


# -- gaps: vision Save / Mute / Join-date shapes ----------------

@pytest.mark.parametrize("label", [
    "Save as", "Save file", "Save changes",
    "Save document", "Save copy", "Save as PDF",
    "Save a copy", "Mute site", "Mute page",
    "Unmute website", "Join date", "Joined date",
])
def test_vision_document_browser_noun_labels_not_gated(label):
    from friday.human.vision_loop import is_consequential_label
    assert is_consequential_label(label) is False, label


@pytest.mark.parametrize("label", [
    "Save post", "Save playlist", "Save password",
    "Save video", "Mute notifications", "Pin page",
    "Join meeting", "Join group",
])
def test_vision_qualified_labels_still_gated(label):
    from friday.human.vision_loop import is_consequential_label
    assert is_consequential_label(label) is True, label


# -- gaps: possessive-ring volume -------------------------------

@pytest.mark.parametrize("text,action,value", [
    ("hamara sound tez karo", "up", "10"),
    ("tumhari awaaz kam karo", "down", "10"),
    ("uski volume band karo", "mute", ""),
    ("aapka volume 62 karo", "set", "62"),
    ("their volume badhao", "up", "10"),
    ("hamare sound ko kam karo", "down", "10"),
])
def test_possessive_ring_volume(text, action, value):
    plan = _plan(text)
    assert plan is not None, text
    assert plan.routine == "volume", text
    assert plan.args.get("action") == action, text
    assert plan.args.get("value") == value, text
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is False, text


@pytest.mark.parametrize("text", [
    "hamara volume kitna hai",
    "tumhari awaaz kaisi hai",
])
def test_possessive_ring_statement_not_command(text):
    p = _parse(text)
    assert p.intent != "operator_task", text
    assert _plan(text) is None, text


def test_possessive_ring_volume_negation_noop():
    p = _parse("hamara volume mat badhao")
    assert p.intent == "answer"
    assert p.slots.get("answer_intent") == "negated_noop"
    assert _plan("hamara volume mat badhao") is None


# -- gaps: plan/routine instruction-following -------------------

@pytest.mark.parametrize("text", [
    "workout plan follow kar do",
    "timetable follow karo",
    "follow the routine",
    "schedule ko follow karo",
    "diet routine follow karo",
])
def test_plan_follow_is_ordinary_task(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is False, text


@pytest.mark.parametrize("text", [
    "creator ko follow karo",
    "follow the artist on wynk",
])
def test_person_follow_still_gated(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is True, text
