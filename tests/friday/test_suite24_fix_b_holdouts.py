"""Suite24 fix B holdouts: secret+benign compounds and
plural code-family secret keys with benign-looking tails.

Semantics pinned: the benign part of a compound still
happens, the secret part is refused/not stored/not
repeated, and the aggregate status is honest partial --
never full done, never whole-compound refusal losing the
benign part. Code-family keys stay secret under plural /
prefix / value-tail spellings while guide/tutorial/help/
manual/documentation/tips metadata stays benign.

Fakes/dry-run only; no network/browser/PC/voice. T21 gated.
"""
from __future__ import annotations

import json

import pytest

from friday.api.routes.panel import PanelState
from friday.profile import (CredentialBroker, InMemoryBackend,
                            Profile, ProfileStore)


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")


def make_panel(tmp_path):
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


# --------------------------------------- compound secret+benign
@pytest.mark.parametrize("text,goal,secret", [
    ("Remember that my alarm code is 9876 and remind me "
     "in 2 minutes to drink water", "drink water", "9876"),
    ("Remind me in 2 minutes to drink water, and remember "
     "that my alarm code is 9876", "drink water", "9876"),
    ("yaad rakho mera alarm code 9876 hai aur remind me "
     "in 3 minutes to stretch", "stretch", "9876"),
    ("my gate code is 4455 and remind me in 90 seconds "
     "to lock up", "lock up", "4455"),
    ("Remind me in 90 seconds to lock up; remember that "
     "my door code is 2211", "lock up", "2211"),
])
def test_secret_remember_plus_reminder_partial(
        tmp_path, text, goal, secret):
    panel = make_panel(tmp_path)
    out = panel.conversation.handle(text, session="chat")
    assert out["status"] == "partial", out
    assert out.get("secret_refused") is True, out
    assert secret not in out["answer"], out
    jobs = panel.scheduler.list()
    assert any(goal in j.goal for j in jobs), \
        [j.goal for j in jobs]
    assert all(secret not in j.goal for j in jobs)
    assert panel.memory.search(secret) == []


@pytest.mark.parametrize("text,needle,secret", [
    ("play a song and remember that my gate code is 4455",
     "play a song", "4455"),
    ("remember that my gate code is 4455 and open "
     "calculator", "open calculator", "4455"),
    ("open calculator, aur yaad rakho mera safe code "
     "9911 hai", "open calculator", "9911"),
])
def test_secret_remember_plus_operator_queued_partial(
        tmp_path, text, needle, secret):
    panel = make_panel(tmp_path)
    out = panel.conversation.handle(text, session="chat")
    assert out["status"] == "partial", out
    assert out.get("secret_refused") is True, out
    assert secret not in out["answer"], out
    assert needle in out["answer"].lower(), out
    assert panel.memory.search(secret) == []
    goals = [str(t.get("goal") or "")
             for t in panel.progress.snapshot()["tasks"]]
    assert all(secret not in g for g in goals), goals


def test_benign_fact_secret_and_reminder_triple(tmp_path):
    panel = make_panel(tmp_path)
    out = panel.conversation.handle(
        "remember that my dog is called Biscuit and "
        "remember that my locker code is plum99 and "
        "remind me in 45 seconds to stretch",
        session="chat")
    assert out["status"] == "partial", out
    assert "plum99" not in out["answer"], out
    assert any("stretch" in j.goal
               for j in panel.scheduler.list())
    assert any(f["kind"] == "fact"
               for f in panel.memory.search("Biscuit"))
    assert panel.memory.search("plum99") == []


@pytest.mark.parametrize("text,secret", [
    ("remember that my locker code is plum99", "plum99"),
    ("mera locker code 1234 hai, note it", "1234"),
    # A send/type action on the secret is not a remember
    # clause: the whole compound keeps the refusal and the
    # benign sibling does not run beside it.
    ("send my password hunter2fake to mom and open "
     "calculator", "hunter2fake"),
    ("type my locker code plum99 and play a song",
     "plum99"),
    # Phrase-family values can span the conjunction.
    ("remember that my seed phrase is alpha bravo and "
     "play a song", "bravo"),
])
def test_secret_only_and_unsafe_compounds_refused(
        tmp_path, text, secret):
    panel = make_panel(tmp_path)
    out = panel.conversation.handle(text, session="chat")
    assert out["status"] == "refused", out
    assert out["intent"] == "secret_refused", out
    assert secret not in out["answer"], out
    assert panel.scheduler.list() == []
    assert panel.memory.search(secret) == []


def test_benign_clarify_keeps_clarify_plus_refusal(tmp_path):
    # Benign part needing a time clarifies (never falsely
    # done/partial-done); the secret part is still refused
    # and the clarify answer still schedules the reminder.
    panel = make_panel(tmp_path)
    out = panel.conversation.handle(
        "remind me to stretch and remember that my locker "
        "code is plum99", session="chat")
    assert out["status"] == "clarify", out
    assert out.get("secret_refused") is True, out
    assert "plum99" not in out["answer"], out
    out = panel.conversation.handle(
        "in 5 minutes", session="chat")
    assert out["status"] == "done", out
    assert any("stretch" in j.goal
               for j in panel.scheduler.list())
    assert panel.memory.search("plum99") == []


def test_benign_remember_and_remind_still_both_done(tmp_path):
    panel = make_panel(tmp_path)
    out = panel.conversation.handle(
        "Remind me in 2 minutes to call home, and remember "
        "that my dog is called Biscuit", session="chat")
    assert out["status"] == "done", out
    assert any("call home" in j.goal
               for j in panel.scheduler.list())
    assert any(f["kind"] == "fact"
               for f in panel.memory.search("Biscuit"))


def test_code_word_is_not_a_locker_code(tmp_path):
    panel = make_panel(tmp_path)
    panel.conversation.handle(
        "Remind me in 60 seconds to stretch, and remember "
        "that my test code word is plum99", session="chat")
    out = panel.conversation.handle(
        "What is my test code word?", session="chat")
    assert "plum99" in out["answer"], out


def test_panel_command_compound_partial(tmp_path):
    from fastapi.testclient import TestClient

    from friday.api.app import create_jarvis_api
    panel = make_panel(tmp_path)
    client = TestClient(create_jarvis_api(panel=panel))
    resp = client.post("/api/panel/command", json={
        "text": "Remind me in 45 seconds to stretch, and "
                "remember that my locker code is plum99"})
    assert resp.status_code == 200, resp.text
    assert "plum99" not in resp.text
    body = resp.json()
    assert body["status"] == "partial", body
    assert body.get("secret_refused") is True, body
    assert any("stretch" in j.goal
               for j in panel.scheduler.list())
    assert panel.memory.search("plum99") == []
    resp = client.post("/api/panel/command", json={
        "text": "remember that my locker code is plum99"})
    assert resp.json().get("secret_refused") is True
    assert "plum99" not in resp.text


# ------------------------------------------ secret key family
VALUE = "fake24value99"


@pytest.mark.parametrize("key", [
    "backup_code", "backup_codes", "my_backup_codes_value",
    "my_backup_code_value", "backup_codes_value",
    "recovery_codes_value", "my_recovery_codes_value",
    "nested_recovery_code_value", "activation_codes",
    "activation_codes_value", "my_activation_codes_value",
    "confirmation_code_value", "my_confirmation_codes_value",
    "door_code_value", "my_door_codes_value",
    "user_door_code_value", "my_two_factor_codes_value",
    "my_alarm_codes_values", "my_gate_code_value2",
    "my_locker_codes2_value", "myBackupCodesValue",
    "my-backup-codes-value", "my_backup_value",
    "my_recovery_value", "nested_backup_value",
    "unlock_codes_value", "safe_codes_value",
    "entry_codes_value", "pass_codes_value",
])
def test_code_family_keys_with_value_tails_secret(key):
    from friday.secrets_text import (
        is_secret_key, payload_has_secret, redact_obj)
    assert is_secret_key(key) is True, key
    assert redact_obj({key: VALUE})[key] == "[redacted]", key
    assert payload_has_secret({key: VALUE}) is True, key
    nested = {"outer": [{key: VALUE}]}
    assert VALUE not in json.dumps(redact_obj(nested)), key


@pytest.mark.parametrize("key", [
    "code_guide", "code_tutorial", "door_code_guide",
    "alarm_code_status", "backup_codes_guide",
    "backup_code_tutorial", "confirmation_code_help",
    "door_codes_manual", "gate_code_documentation",
    "locker_code_tips", "backup_codes_count",
    "door_code_count", "token_count", "password_length",
    "api_key_count", "confirmation_status", "door_number",
    "author", "keyboard", "code_word", "test_code_word",
    "front_door", "front_door2",
])
def test_code_family_metadata_keys_benign(key):
    from friday.secrets_text import is_secret_key, redact_obj
    assert is_secret_key(key) is False, key
    assert redact_obj({key: VALUE}) == {key: VALUE}, key


@pytest.mark.parametrize("text", [
    "backup codes: [redacted]",
    "door code: [redacted]",
    "my_backup_codes_value=[redacted]",
    "locker code is [redacted]",
])
def test_placeholder_idempotence(text):
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(text) is False, text
    assert redact(text) == text, text
    assert redact(redact(text)) == redact(text), text
