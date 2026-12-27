"""Suite10 fix holdouts (2026-12-27).

Preference keys whose chunked-base64 form spelled a secret
label across a chunk boundary (OTP) were masked by the
store screen and silently lost; hex-dot encoding cannot
spell a label.  Legacy pref_ keys still decode.
"""
from __future__ import annotations

import pytest

from friday.memory.preference_memory import (
    PreferenceMemory, _decode_key, _encode_key)
from friday.secrets_text import redact


@pytest.mark.parametrize("key", [
    "𝚡3ௐ",                      # suite10 falsifying example
    "1234567890123",             # numeric decision id
    "browser", "goal:build", "x" * 500,
    "otp", "pin", "password",    # label-shaped keys round-trip
    "कुंजी-१२३", "a.b.c.d", "pref_fake", "prefh_fake",
])
def test_preference_key_round_trips_through_store_screen(
        key, tmp_path):
    encoded = _encode_key(key)
    assert redact(encoded) == encoded
    assert _decode_key(encoded) == key
    mem = PreferenceMemory(
        store_path=str(tmp_path / "p.json"))
    mem.record_preference(
        key=key, value="value_x", provenance="explicit")
    record = mem.get(key)
    assert record is not None
    assert record.key == key
    assert record.provenance == "explicit"


def test_legacy_pref_key_still_decodes():
    # Chunked base64 written before suite10.
    assert _decode_key("pref_YnJv.d3Nl.cg") == "browser"
    assert _decode_key("browser") == "browser"
