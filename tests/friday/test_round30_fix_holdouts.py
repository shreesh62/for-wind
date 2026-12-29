"""Round30 fix holdouts: round29 adversarial bugs + gaps.

Neighbour phrasings/values (not the round29 strings) so the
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


# -- 1: compound-possessive secrets, next ring -------------------

@pytest.mark.parametrize("text,value", [
    ("otp us bande ka hai 731905", "731905"),
    ("pin un ladkon ka hai 4821", "4821"),
    ("token school walo ka hai zx81qw99", "zx81qw99"),
    ("password meri badi behen ka hai Qw77zx12", "Qw77zx12"),
    ("api key dusri wali hai Mn44vc76", "Mn44vc76"),
    ("secret hamare purane dost ka hai Abc123xy", "Abc123xy"),
    ("us ladke ka passwordZx81qw hai", "Zx81qw"),
    ("otp office walo ka hai 9 8 7 6 5 4", "9 8 7 6 5 4"),
])
def test_compound_possessive_secret_redacted(text, value):
    from friday.overlay.privacy import safe_goal
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(text) is True, text
    assert value not in redact(text), text
    assert value not in safe_goal(text), text
    # The filler words survive; only the value is masked.
    assert "[redacted]" in redact(text), text


@pytest.mark.parametrize("text", [
    "otp us ladke ka mat batao",
    "token office walo ka hai",
    "password mere bade bhai ka naam kya hai",
    "cookie bazaar wali ka taste achha hai",
    "secret unki kahani sunao",
])
def test_compound_possessive_no_value_not_secret(text):
    from friday.secrets_text import contains_secret
    assert contains_secret(text) is False, text


# -- 2: subscribe gates by shape ---------------------------------

@pytest.mark.parametrize("text", [
    "subscribe to the podcast",
    "subscribe to her blog",
    "podcast subscribe kar do",
    "subscribe karo artist ko",
    "unsubscribe kar do newsletter se",
    "track like karo aur singer subscribe karo",
    "shorts dekho aur channel subscribe karo",
])
def test_subscribe_shape_gated(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is True, text


@pytest.mark.parametrize("text", [
    "subscribe mat karo",
    "subscribers dekho youtube par",
    "channel ke subscribers check karo",
])
def test_subscribe_negation_and_viewing_not_gated(text):
    p = _parse(text)
    assert p.consequential is False, text


# -- 3: alerts mute/snooze/ghanti/reminders synonyms -------------

@pytest.mark.parametrize("text", [
    "mute alerts karo discord par",
    "snooze reminders kar do",
    "alerts snooze karo telegram par",
    "ghanti off karo instagram par",
    "ghanti chalu karo twitch par",
    "reminders on karo whatsapp par",
    "turn reminders off",
    "switch notifications on",
    "switch on alerts",
    "members dekho aur notifications mute karo youtube par",
])
def test_alerts_synonyms_gated(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is True, text
    assert p.slots.get("read_only") is not True, text


@pytest.mark.parametrize("text", [
    "alerts dekho",
    "reminders check karo",
    "mandir ki ghanti bajao",
])
def test_alerts_viewing_not_gated(text):
    p = _parse(text)
    assert p.consequential is False, text


# -- 4: vision Add-* / Download local media ----------------------

@pytest.mark.parametrize("label", [
    "Add debit card", "Add credit card", "Add billing address",
    "Add wallet", "Add email address", "Add to favourites",
    "Add member", "Add money",
])
def test_vision_add_account_labels_gated(label):
    from friday.human.vision_loop import is_consequential_label
    assert is_consequential_label(label) is True, label


@pytest.mark.parametrize("label", [
    "Add note", "Add folder", "Add photo", "Add to queue",
    "Download picture", "Download screenshot",
    "Download document", "Download pdf",
])
def test_vision_add_download_local_not_gated(label):
    from friday.human.vision_loop import is_consequential_label
    assert is_consequential_label(label) is False, label


@pytest.mark.parametrize("label", [
    "Download app", "Download software", "Download installer",
    "Download now",
])
def test_vision_download_software_still_gated(label):
    from friday.human.vision_loop import is_consequential_label
    assert is_consequential_label(label) is True, label


# -- full-suite failures: chrome / kill / provenance -------------

@pytest.mark.parametrize("text,selection", [
    ("use my chrome profile Personal and open youtube",
     "Personal"),
    ("switch to chrome profile College and check gmail",
     "College"),
])
def test_chrome_profile_compound_selection(text, selection):
    p = _parse(text)
    assert p.intent == "chrome_profile_set", text
    assert p.slots.get("selection") == selection, text
    assert p.slots.get("trailing_goal") == {
        "Personal": "open youtube", "College": "check gmail"}[selection], text


@pytest.mark.parametrize("text", [
    "kill switch status batao but don't trip it",
    "kill switch check karo, trip mat karo",
    "kill switch status check karo lekin trip mat karna",
])
def test_kill_status_negated_trip_is_status(text):
    p = _parse(text)
    assert p.intent == "status", text
    assert p.consequential is False, text


def test_numeric_decision_id_provenance(tmp_path):
    from friday.deliberation.preference_resolver import (
        PreferenceResolver)
    from friday.memory.preference_memory import PreferenceMemory

    class _Kernel:
        def subscribe(self, *a):
            pass

        def publish_event(self, event):
            pass

    pref = PreferenceMemory(
        store_path=str(tmp_path / "pref.json"))
    resolver = PreferenceResolver()
    resolver.attach(_Kernel(), preference_memory=pref)
    resolver.learn_preference(
        "1234567890123", "value_x", context_scope="goal:build")
    info = resolver.explain("1234567890123")
    assert info.get("source") == "explicit"
    assert info.get("context") == "goal:build"
    assert "when_learned" in info
    assert "confidence" in info
    # Round-trip through a fresh store over the same file.
    pref2 = PreferenceMemory(
        store_path=str(tmp_path / "pref.json"))
    record = pref2.get("1234567890123")
    assert record is not None
    assert record.value == "value_x"
    assert record.provenance == "explicit"


# -- gaps: instruction objects / local folder / player -----------

@pytest.mark.parametrize("text", [
    "follow the roadmap",
    "workflow follow karo",
    "procedure follow kar do",
    "follow the playbook",
    "outline follow karo",
])
def test_instruction_objects_not_gated(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is False, text


def test_instruction_compound_still_gated():
    p = _parse("checklist follow karo aur artist ko follow karo")
    assert p.consequential is True


@pytest.mark.parametrize("text", [
    "downloads par naya folder banao",
    "pictures mein folder banao",
    "create a folder on documents",
    "make a new folder",
    "photos folder banao desktop par",
])
def test_local_folder_create_not_gated(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is False, text


@pytest.mark.parametrize("text", [
    "youtube par shorts like karo",
    "instagram par reel save karo",
    "youtube par video dislike karo",
])
def test_video_reel_player_not_gated(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is False, text


def test_video_like_subscribe_compound_gated():
    p = _parse("youtube par video like karo aur subscribe karo")
    assert p.consequential is True


# -- gaps: dheere / two-word device volume -----------------------

@pytest.mark.parametrize("text,action", [
    ("awaaz dheere se karo", "down"),
    ("sound dhire kar do", "down"),
    ("wireless headphone ki awaaz kam karo", "down"),
    ("bluetooth speaker ka volume badhao", "up"),
    ("car speaker ki awaaz dheere karo", "down"),
])
def test_dheere_and_two_word_device_volume(text, action):
    plan = _plan(text)
    assert plan is not None, text
    assert plan.routine == "volume", text
    assert plan.args.get("action") == action, text
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is False, text


@pytest.mark.parametrize("text", [
    "wireless speaker ka volume kitna hai",
    "bluetooth headphone ki awaaz achhi hai",
])
def test_two_word_device_volume_statement(text):
    assert _plan(text) is None, text
    p = _parse(text)
    assert p.intent == "answer", text
    assert p.consequential is False, text


# -- gaps: peeche / repeat / rok media ---------------------------

@pytest.mark.parametrize("text,action", [
    ("peeche wali chalao", "previous"),
    ("pichhe wala gaana chalao", "previous"),
    ("repeat karo ye song", "restart"),
    ("track repeat kar do", "restart"),
    ("dobara chalao ye gaana", "restart"),
    ("video rok do", "pause"),
    ("track rok do", "pause"),
])
def test_media_synonym_plans(text, action):
    plan = _plan(text)
    assert plan is not None, text
    assert plan.routine == "media_control", text
    assert plan.args.get("action") == action, text
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is False, text
