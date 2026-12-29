"""Suite19 fix holdouts: deep-gaps regressions found by the
full VM suite at f659a243, fixed generally."""
import os

import pytest


@pytest.mark.parametrize("key", [
    "pin_guide", "otp_guide", "cvv_guide", "totp_tutorial",
    "pin_manual", "otp_documentation", "mpin_help",
])
def test_code_label_guide_keys_benign(key):
    from friday.secrets_text import redact_obj
    assert redact_obj({key: "guide267"}) == {key: "guide267"}


@pytest.mark.parametrize("key", [
    "guide_pin", "pin_value", "otp_code", "my_pin", "pin",
])
def test_code_label_value_keys_still_redacted(key):
    from friday.secrets_text import redact_obj
    assert redact_obj({key: "482910"}) == {key: "[redacted]"}


@pytest.mark.parametrize("text", [
    "password is [redacted]",
    "otp is [redacted-code]",
    "password is redacted",
    "api_key=[redacted]",
])
def test_redacted_placeholder_not_secret(text):
    from friday.secrets_text import contains_secret
    assert contains_secret(text) is False


@pytest.mark.parametrize("text", [
    "password is hunter2secret",
    "password is [redacted] and otp is 482910",
])
def test_real_secret_beside_placeholder_still_secret(text):
    from friday.secrets_text import contains_secret
    assert contains_secret(text) is True


def test_escalation_packet_redacted_goal_passes_scan():
    from friday.escalation.core import (
        EscalationRequest, build_packet, leak_scan)
    req = EscalationRequest(
        goal="fix bug, password is hunter2secret",
        sensitivity="public")
    packet = build_packet(req, "gemini")
    assert "hunter2secret" not in packet.prompt
    assert leak_scan(packet.prompt) == []


def test_realtime_release_errors_str_only():
    from friday.human.realtime import RealtimeResult
    r = RealtimeResult(
        ok=True, detail="done",
        release_errors=["stuck key", "", "  ", 42, None])
    assert r.ok is False
    assert r.release_errors == ("stuck key",)
    assert "stuck key" in r.evidence()


def test_watcher_fingerprint_ctime_drift_still_cached(
        tmp_path, monkeypatch):
    # Simulate ctime settling during the first read: the
    # fingerprint must still cache so a later permission-only
    # change keeps the cached value instead of firing.
    from friday.brain import scheduler as sched_mod
    path = tmp_path / "watched.bin"
    path.write_bytes(b"A" * 300000)
    real_stat = type(path).stat
    calls = {"n": 0}

    def drifting_stat(self, *a, **k):
        st = real_stat(self, *a, **k)
        if str(self) == str(path):
            calls["n"] += 1
            if calls["n"] == 2:  # the after-read stat
                class S:
                    pass
                s = S()
                for f in ("st_mtime_ns", "st_ino", "st_size",
                          "st_mode"):
                    setattr(s, f, getattr(st, f))
                s.st_ctime_ns = st.st_ctime_ns + 10**9
                return s
        return st

    monkeypatch.setattr(type(path), "stat", drifting_stat)
    first = sched_mod._fingerprint(str(path))
    monkeypatch.undo()
    path.chmod(0o000)
    try:
        if not os.access(path, os.R_OK):
            assert sched_mod._fingerprint(str(path)) == first
    finally:
        path.chmod(0o644)


def test_send_input_background_detail_established():
    from friday.human.lanes import LaneRouter
    d = LaneRouter().route(
        "send_input", presence="busy", target_state="normal")
    assert d.lane == "foreground"
    assert "queued for the announced foreground lane" in d.reason
    d2 = LaneRouter().route(
        "send_input", presence="busy", target_state="normal",
        read_only=True)
    assert d2.lane == "foreground"
