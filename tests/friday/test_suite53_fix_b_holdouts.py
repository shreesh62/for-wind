"""Suite53 fix B holdouts: prose status vs identity field.

Prod16-d claimed everyday nouns (state/city/location/...)
for the identity assignment lane, so a field dump masks
("STATE: <value>", "city=Thane").  The same noun in
running prose introduces a status or a clause, and
masking its first word ate the diagnostic itself: the
doctor's degraded-state notice lost "model" from "model
provider discovery failed" and the quiet-state deferral
reason lost the OS state it was naming.  Unquoted colon
plus a plain word/enum value after such a noun is prose;
the "=" and quoted spellings, credential-shaped or
numeric values, and a capitalised proper noun standing
as a field still mask.  Synthetic fixtures only.
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from friday.secrets_text import contains_secret, redact  # noqa: E402

V = "Xq7!" + "zebra9Kite"

_PROSE_CLEAN = [
    "OS notification state: busy",
    "OS notification state: presentation",
    "OS notification state: quiet_time",
    "Jarvis started in a degraded state: model provider "
    "discovery failed (KeyError); provider key states are "
    "unknown, not absent",
    "power state: charging",
    "network state: offline, retrying later",
    "window state: minimized",
    "goal state: blocked on approval",
    "notification state: Busy",
    "current location: kitchen",
    "meeting room: occupied",
    "rating: good",
    "attendance: present",
    "vehicle: parked",
    "notification_state: busy",
]

_FIELD_MASKED = [
    ("STATE: " + V, V),
    ("STATE=" + V, V),
    ("FOO_STATE: " + V, V),
    ("FOO_STATE=" + V, V),
    ("state: Maharashtra", "Maharashtra"),
    ("city: Thane", "Thane"),
    ("city=Thane", "Thane"),
    ("state=busy", "busy"),
    ('{"state": "busy"}', "busy"),
    ('"state": "busy"', "busy"),
    ('state="busy"', "busy"),
    ("state: a1b2c3d4e5", "a1b2c3d4e5"),
    ("state: abc123", "abc123"),
    ("home_town: Thane", "Thane"),
    ("district_name: Thane", "Thane"),
    ("gender: female", "female"),
    ("my gender: female", "female"),
    ("age: seventeen", "seventeen"),
    ("email: person@example.invalid",
     "person@example.invalid"),
    ("my email: person@example.invalid",
     "person@example.invalid"),
    ("session: abcdef123", "abcdef123"),
    ("vehicle: KA05MN1234", "KA05MN1234"),
    ("username: alice", "alice"),
]


@pytest.mark.parametrize("text", _PROSE_CLEAN)
def test_prose_status_wording_stays_named(text):
    assert not contains_secret(text), text
    assert redact(text) == text, text


@pytest.mark.parametrize("text,value", _FIELD_MASKED)
def test_identity_field_values_still_masked(text, value):
    assert contains_secret(text), text
    out = redact(text)
    assert value not in out, (text, out)
    assert not contains_secret(out), (text, out)


def test_quiet_state_reason_names_the_state():
    from friday.presence import probe_presence
    from friday.router.buddy import background_decision

    for state in ("busy", "presentation", "quiet_time"):
        raw = dict(user_input_age_s=999.0, fullscreen=False,
                   mic_in_use=False, camera_in_use=False,
                   title_meeting_hint=False,
                   notification_state=state)
        snap = probe_presence(lambda raw=raw: raw)
        assert any(state in line for line in snap.evidence)
        decision = background_decision(snap.to_presence(
            user_cpu_percent=1.0, on_battery=False,
            plugged_in=True))
        assert decision.defer is True
        assert any(state in r for r in decision.reasons)
