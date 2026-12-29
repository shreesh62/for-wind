"""Run25 exact-10 neighbours: general fixes, unseen shapes."""
import os

import pytest


def test_background_send_input_wording_without_read_only_assertion():
    from friday.human.lanes import LaneRouter
    router = LaneRouter()
    for kind in ("write_file", "send_input", "sendInput"):
        decision = router.route(kind)
        assert decision.lane == "foreground", (kind, decision)
        assert "queued for the announced foreground lane" in \
            decision.reason, (kind, decision)
    # The read_only assertion itself is still refused, any
    # respelling, including type/press.
    for kind in ("send_input", "type", "press", "setForeground"):
        decision = router.route(kind, read_only=True)
        assert decision.lane == "foreground", (kind, decision)
        assert "read_only assertion cannot authorise" in \
            decision.reason, (kind, decision)


@pytest.mark.parametrize("key", [
    "pin_guide", "otp_guide", "cvv_guide", "totp_guide",
    "pin_tutorial", "otp_help", "pin_manual",
    "password_guide", "token_guide", "api_key_guide",
])
def test_document_tail_keys_stay_benign(key):
    from friday.secrets_text import is_secret_key, redact_obj
    assert is_secret_key(key) is False
    assert redact_obj({key: "guide267"}) == {key: "guide267"}


@pytest.mark.parametrize("key", [
    "pin", "otp", "pin_value", "otp_code", "my_pin", "pin2",
    "passwords", "tokens", "api_keys", "ssh_key_data",
])
def test_credential_container_keys_stay_secret(key):
    from friday.secrets_text import is_secret_key, redact_obj
    assert is_secret_key(key) is True
    assert redact_obj({key: "hunter2secret"}) == {
        key: "[redacted]"}


@pytest.mark.parametrize("text", [
    "password is hunter2secret",
    "api_key=abc123secret",
    "otp is 482910",
    "seed phrase alpha bravo charlie",
    "passwords: hunter2secret",
    "ssh_key_data: abc123secret",
])
def test_redaction_is_idempotent_and_scan_clean(text):
    from friday.secrets_text import contains_secret, redact
    once = redact(text)
    assert contains_secret(text) is True
    assert contains_secret(once) is False, once
    assert redact(once) == once


@pytest.mark.parametrize("text", [
    "password is [redacted]",
    "password=[redacted]",
    "otp is [redacted]",
    "api_key=[redacted]",
    "passwords: [redacted]",
    "seed phrase [redacted]",
    "password is [redacted-key]",
    "Bearer [redacted]",
    "password is [redacted] correct",
])
def test_placeholder_alone_is_benign(text):
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(text) is False, text
    assert redact(text) == text


@pytest.mark.parametrize("text,leak", [
    ("password is [redacted] hunter2secret", "hunter2secret"),
    ("api_key=[redacted] abc123secret", "abc123secret"),
    ("token: [redacted] abc123secret", "abc123secret"),
    ("seed phrase [redacted] alpha bravo", "alpha"),
])
def test_placeholder_does_not_shield_follower(text, leak):
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(text) is True, text
    assert leak not in redact(text)


def test_escalation_packet_spelling_and_leak_scan():
    from friday.escalation.core import (
        EscalationRequest, build_packet, leak_scan, redact)
    packet = build_packet(EscalationRequest(
        goal="fix bug, password is hunter2secret",
        sensitivity="public"), "gemini")
    # Suite35 fix-A adjudication: prod2-c (a60ed7f5, live
    # free-key audit) deliberately drops the redacted
    # credential-assignment clause from packets -- retaining
    # "password=[redacted]" made the external model refuse
    # the whole task and revealed a secret exists.  The old
    # retained-placeholder expectation was stale; the topic
    # survives and neither secret nor mention rides.
    assert "fix bug" in packet.prompt
    assert "hunter2secret" not in packet.prompt
    assert "password" not in packet.prompt
    assert "[redacted]" not in packet.prompt
    assert leak_scan(packet.prompt) == []
    # redact() itself is not weakened: it still spells the
    # placeholder, and that spelling scans clean.
    assert redact("password is hunter2secret") == \
        "password=[redacted]"
    assert leak_scan(redact(
        "password is hunter2secret")) == []
    # A real unredacted leak still flags.
    assert leak_scan("password is hunter2secret") != []


def test_watcher_windows_ctime_semantics_rehash(tmp_path,
                                                monkeypatch):
    import friday.brain.scheduler as scheduler
    path = tmp_path / "watched.bin"
    data = bytearray(b"A" * 300000)
    path.write_bytes(bytes(data))
    first = scheduler._fingerprint(str(path))
    stat = path.stat()
    data[150000] = ord("B")
    path.write_bytes(bytes(data))
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    # Simulate Windows: ctime is creation time and does not
    # move, so the stat cache must not be trusted.
    monkeypatch.setattr(
        scheduler, "_ctime_is_change_time", lambda: False)
    assert scheduler._fingerprint(str(path)) != first
    # Unchanged content still compares equal (no self-fire).
    assert scheduler._fingerprint(str(path)) == \
        scheduler._fingerprint(str(path))


def test_web_agent_first_step_done_still_unverified():
    from tests.friday.test_audit_callers11_holdouts import (
        _AgentBrowser, _run_agent)
    result, _router = _run_agent(_AgentBrowser(), [
        {"action": "done", "why": "observed"}])
    assert result.achieved is False


def test_realtime_release_errors_force_not_ok():
    from friday.human.realtime import RealtimeResult
    result = RealtimeResult(
        ok=True, detail="goal reached",
        release_errors=("key stuck", "", 123))
    assert result.ok is False
    assert result.release_errors == ("key stuck",)
    assert "release failed: key stuck" in result.detail
    assert "release failed: key stuck" in result.evidence()


def test_panel_paused_always_and_nontask_held_deny_clears(
        tmp_path):
    from tests.friday.test_overnight_crazy128_panel_holdouts \
        import H, _binding, _mk
    from friday.api.routes.panel import Approval, PanelTask
    panel, client = _mk(tmp_path)
    act, det = "task:pay 5 to alice", "pay 5 to alice"
    panel.tasks["taskA"] = PanelTask(
        id="taskA", goal=det, status="waiting_approval",
        approval_id="apA", toggle="shopping_payments")
    panel._add_approval(Approval(
        "apA", "shopping_payments", act, det, 5.0,
        task_id="taskA",
        binding=_binding(act, 5.0, det, "shopping_payments")))
    panel.progress.create_task(det, task_id="taskA")
    panel.progress.waiting_approval("taskA", approval_id="apA")
    client.post("/api/panel/daemon/pause", headers=H)
    resp = client.post("/api/panel/approvals/apA/decide",
                       headers=H, json={"decision": "always"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["ok"] is False
    assert panel.approvals["apA"].status == "pending"
    assert panel.tasks["taskA"].status == "waiting_approval"
    assert panel.profile.standing_rules == []
    # Deny still clears under pause.
    resp = client.post("/api/panel/approvals/apA/decide",
                       headers=H, json={"decision": "deny"})
    assert resp.status_code == 200, resp.text
    assert panel.approvals["apA"].status == "denied"
