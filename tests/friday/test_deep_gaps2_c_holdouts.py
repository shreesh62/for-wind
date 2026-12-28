"""Deep-gaps2 lane C holdouts: code-label family divergence
across canonical/panel/export/backup/escalation lanes, verdict
count/flag/nested shapes, contradictory kill attrs.

Fakes only; no network/browser/PC/voice. PC untouched, T21 gated.
"""
from types import SimpleNamespace as NS

import pytest

CODE_KEYS = (
    "two_factor_code", "twoFactorCode", "confirmation_code",
    "activation_code", "reset_code", "restore_code",
    "unlock_code", "door_code", "garage_code", "gate_code",
    "alarm_code", "safe_code", "locker_code", "entry_code",
    "pass_code", "authcode", "factor_code",
    "confirmation_codes", "door_codes", "unlockCodes",
)
VALUE = "plainvalue123"


def test_code_family_keys_canonical_panel_export():
    from friday.secrets_text import (
        is_secret_key, payload_has_secret, redact_obj)
    from friday.api.dependencies import (
        json_safe_bounded, secret_key_name)
    from friday.profile.store import _strip_secrets
    for key in CODE_KEYS:
        assert is_secret_key(key) is True, key
        assert secret_key_name(key) is True, key
        assert redact_obj({key: VALUE})[key] == "[redacted]", key
        assert payload_has_secret({key: VALUE}) is True, key
        assert json_safe_bounded({key: VALUE})[key] == "[redacted]", key
        assert _strip_secrets({key: VALUE, "author": "a"}) == {
            "author": "a"}, key
    # Metadata neighbours stay usable canonically; panel/
    # export lanes are intentionally broader on guide/count
    # tails (existing fail-closed divergence, not relaxed).
    for key in ("door_code_guide", "alarm_code_status",
                "confirmation_status", "door_number",
                "author", "keyboard"):
        assert is_secret_key(key) is False, key
    for key in ("confirmation_status", "door_number",
                "author", "keyboard"):
        assert secret_key_name(key) is False, key


@pytest.mark.parametrize("text,secret", [
    ("unlock code: 4829", "4829"),
    ("door code 4829 end", "4829"),
    ("garage code is 4829", "4829"),
    ("gate code is 4455", "4455"),
    ("alarm code is 9876", "9876"),
    ("safe code 9911 end", "9911"),
    ("locker code 1234 hai", "1234"),
    ("entry code: 4829", "4829"),
    ("activation code: ABCD1234", "ABCD1234"),
    ("confirmation code: 482910", "482910"),
    ("reset code: 482910", "482910"),
    ("restore code: 482910", "482910"),
    ("safe combination is 12-34-56", "12-34-56"),
    ("locker combination 12-34-56 end", "12-34-56"),
    ("authcode: 731904", "731904"),
    ("pass code: 4829", "4829"),
])
def test_code_family_text_redacted_everywhere(text, secret):
    from friday.secrets_text import contains_secret, redact
    from friday.escalation.core import leak_scan, redact as esc_redact
    from friday.hardening.core import _data_has_secret
    assert contains_secret(text) is True, text
    assert secret not in redact(text), text
    assert secret not in esc_redact(text), text
    assert leak_scan(text), text
    # Backup content scan must not skip these via its trigger
    # prefilter (no classic trigger word in several frames).
    assert _data_has_secret(text.encode()) is True, text
    # Idempotence / placeholder lane must not regress.
    assert contains_secret(redact(text)) is False, text


@pytest.mark.parametrize("text", [
    "how does an alarm code work",
    "what is a locker code",
    "door code guide padho",
    "confirmation code pending hai",
    "activation code expired",
    "gate number 4 open hai",
    "door 4 open hai",
])
def test_code_family_benign_frames_stay(text):
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(text) is False, text
    assert redact(text) == text


def test_backup_member_names_code_family():
    from friday.hardening.core import _member_exclusion
    for name in ("confirmation_code.txt", "door-code.txt",
                 "unlock_code.json", "two_factor_code.txt",
                 "activation-codes.txt", "safe_code.txt",
                 "notes/door_code.txt"):
        assert _member_exclusion(name) is not None, name
    for name in ("notes.txt", "door_guide.txt",
                 "confirmation_status.txt"):
        assert _member_exclusion(name) is None, name


def test_verdict_count_and_flag_shapes():
    from friday.verdict import explicit_failure, record_failure
    for key in ("skipped_count", "pending_count",
                "blocked_count", "denied_count",
                "unverified_count", "incomplete_count",
                "cancelled_count", "timeout_count",
                "not_done_count", "remaining_count"):
        assert explicit_failure({"ok": True, key: 2}) is True, key
        assert explicit_failure({"ok": True, key: 0}) is False, key
    for key in ("crashed", "terminated", "interrupted",
                "halted", "expired", "stale", "missing",
                "offline", "unreachable", "corrupt",
                "unauthorized", "forbidden"):
        assert explicit_failure({"ok": True, key: True}) is True, key
        assert explicit_failure({"ok": True, key: False}) is False, key
    # record_failure: empty error containers are clean, and
    # partial/count/denied evidence beside ok is failure.
    assert record_failure({"ok": True, "errors": []}) is False
    assert record_failure({"ok": True, "error": 0.0}) is False
    assert record_failure({"ok": True, "errors": ["boom"]}) is True
    for extra in ({"partial": True}, {"incomplete": True},
                  {"failed_count": 1}, {"error_count": 2},
                  {"skipped_count": 1}, {"denied": True},
                  {"timed_out": True}, {"killed": True},
                  {"crashed": True}, {"exception": "boom"}):
        assert record_failure({"ok": True, **extra}) is True, extra
    assert record_failure({"ok": True, "failed_count": 0}) is False


def test_verdict_nested_steps_and_partial_status_words():
    from friday.verdict import explicit_failure
    for extra in ({"steps": [{"ok": False}]},
                  {"items": [{"status": "failed"}]},
                  {"results": [{"ok": False}]},
                  {"subtasks": [{"ok": False}]},
                  {"children": [{"error": "boom"}]}):
        assert explicit_failure({"ok": True, **extra}) is True, extra
    assert explicit_failure(
        {"ok": True, "steps": [{"ok": True}]}) is False
    assert explicit_failure({"ok": True, "items": []}) is False
    for status in ("mostly_done", "half_done",
                   "success_but_incomplete",
                   "completed_but_incomplete",
                   "done_but_failed"):
        assert explicit_failure(
            {"ok": True, "status": status}) is True, status
    for status in ("done", "completed", "success",
                   "done_with_warnings"):
        assert explicit_failure(
            {"ok": True, "status": status}) is False, status


def test_kill_contradictory_attrs_block():
    from friday.kill_control import kill_value_blocked
    for attr in ("emergency_stop", "kill_tripped",
                 "is_tripped", "is_paused", "blocked",
                 "disabled", "engaged"):
        assert kill_value_blocked(
            NS(tripped=False, **{attr: True})) is True, attr
    assert kill_value_blocked(NS(tripped=False)) is False
    assert kill_value_blocked(
        NS(tripped=False, emergency_stop=False,
           is_paused=False)) is False
