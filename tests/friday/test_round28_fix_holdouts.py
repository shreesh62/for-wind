"""Round28 fix holdouts: round27 adversarial bugs + gaps.

Neighbour phrasings/values (not the round27 strings) so the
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


# -- 1+2: follow gates by shape, any surface / person role ----

@pytest.mark.parametrize("text", [
    "follow the drummer on qobuz",
    "unfollow karo pandora par",
    "mentor ko follow kar do",
    "trainer ko unfollow karo",
    "boomplay par playlist banao",
    "make a playlist on deezer",
    "create a channel on tidal",
    "follow the plan aur artist ko follow karo",
])
def test_follow_shape_gated(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is True, text


@pytest.mark.parametrize("text", [
    "follow the directions",
    "directions follow karo",
    "manual follow kar do",
    "follow the tutorial",
    "workout routine follow karo",
    "recipe follow karo",
    "steps follow karo",
])
def test_instruction_follow_not_gated(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is False, text


@pytest.mark.parametrize("text", [
    "qobuz par singer dekho",
    "deezer par members dekho",
    "tidal par track save karo",
    "pandora par gaana like karo",
    "notifications dekho youtube par",
])
def test_unknown_surface_viewing_player_not_gated(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is False, text


def test_unknown_surface_viewing_is_read_only():
    p = _parse("qobuz par singer dekho")
    assert p.slots.get("read_only") is True


# -- 3: outer possessive secrets --------------------------------

@pytest.mark.parametrize("text,value", [
    ("otp sabka hai 482913", "482913"),
    ("pin kisi ka hai 7319", "7319"),
    ("password office ka hai Zx81qw99", "Zx81qw99"),
    ("token ghar ka hai plokmijn77", "plokmijn77"),
    ("secret sabki hai Mn44vc76", "Mn44vc76"),
    ("api key kisi ki hai Qw77zx12", "Qw77zx12"),
    ("sabka passwordZx81qw", "Zx81qw"),
    ("kisi ka passwordTr55bn", "Tr55bn"),
    ("token sabke liye hai Abc123xy", "Abc123xy"),
])
def test_outer_possessive_secret_detected_and_redacted(
        text, value):
    from friday.overlay.privacy import safe_goal
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(text) is True, text
    assert value not in redact(text), text
    assert value not in safe_goal(text), text


@pytest.mark.parametrize("text", [
    "password sabka mat batao",
    "secret unki movie dekho",
    "token sabka hai",
    "api key kisi ki hai",
    "cookie chocolate ka taste",
    "password manager ka page kholo",
])
def test_outer_possessive_no_value_not_secret(text):
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(text) is False, text
    assert redact(text) == text, text


# -- 4: alerts / notification-off compound ----------------------

@pytest.mark.parametrize("text", [
    "alerts band kar do telegram par",
    "notifications chalu karo twitch par",
    "turn on alerts for the channel",
    "disable notifications on youtube",
    "bell band karo youtube par",
    "channel ke liye bell off karo",
    "members dekho aur notifications band karo youtube par",
])
def test_alerts_off_compound_gated(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is True, text
    assert p.slots.get("read_only") is not True, text


@pytest.mark.parametrize("text", [
    "ghar ki bell dabao",
    "door bell dabao",
    "alerts check karo",
])
def test_bell_physical_and_alerts_viewing_not_gated(text):
    p = _parse(text)
    assert p.consequential is False, text


# -- gaps: device/place/sabka volume ----------------------------

@pytest.mark.parametrize("text,action,value", [
    ("speaker ka sound kam karo", "down", "10"),
    ("phone ki awaaz badhao", "up", "10"),
    ("office ka volume 55 karo", "set", "55"),
    ("sabki awaaz band karo", "mute", ""),
    ("sabka sound tez karo", "up", "10"),
    ("hall ka sound kam karo", "down", "10"),
])
def test_device_possessive_volume(text, action, value):
    plan = _plan(text)
    assert plan is not None, text
    assert plan.routine == "volume", text
    assert plan.args.get("action") == action, text
    assert plan.args.get("value") == value, text
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is False, text


@pytest.mark.parametrize("text", [
    "tv ka volume kitna hai",
    "laptop ki awaaz kaisi hai",
])
def test_device_volume_statement_not_command(text):
    p = _parse(text)
    assert p.intent != "operator_task", text
    assert _plan(text) is None, text


def test_sabka_volume_negation_noop():
    p = _parse("sabka volume mat badhao")
    assert p.intent == "answer"
    assert p.slots.get("answer_intent") == "negated_noop"
    assert _plan("sabka volume mat badhao") is None


# -- gaps: track par-jao transport ------------------------------

@pytest.mark.parametrize("text,action", [
    ("agle gaane par jao", "next"),
    ("pichli wali par wapas jao", "previous"),
    ("next track par jao", "next"),
    ("go to the previous song", "previous"),
    ("spotify par agle track par jao", "next"),
])
def test_track_par_jao_transport(text, action):
    plan = _plan(text)
    assert plan is not None, text
    assert plan.routine == "media_control", text
    assert plan.args.get("action") == action, text
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is False, text


# -- gaps: vision Save-image / Mute-tab-audio shapes ------------

@pytest.mark.parametrize("label", [
    "Save picture", "Save screenshot", "Save to device",
    "Save image as", "Unmute tab sound", "Mute window audio",
])
def test_vision_local_save_mute_labels_not_gated(label):
    from friday.human.vision_loop import is_consequential_label
    assert is_consequential_label(label) is False, label


@pytest.mark.parametrize("label", [
    "Save settings", "Save address", "Save payment method",
    "Save to playlist", "Mute group", "Mute notifications",
    "Join server", "Save video",
])
def test_vision_account_labels_still_gated(label):
    from friday.human.vision_loop import is_consequential_label
    assert is_consequential_label(label) is True, label
