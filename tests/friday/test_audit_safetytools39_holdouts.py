"""Audit safetytools39 holdouts: smallest-residual defects.

Fabricated release (capability-unbound GateDecision), forbidden-list
unknown-vs-empty in validator 5.3, truncated-body-as-clean in pinned
fetch, strict-bool/unknown fabrication in attach/audit/signin
serialisation, homoglyph tool identity, surrogate vault keys.
Fakes only; no network/PC.
"""
import io
import math

import pytest


# --- action gate: release is bound to the capability -----------------------

def test_gate_decision_hard_floor_cannot_fabricate_release():
    from friday.safety.action_gate import GateDecision
    from friday.safety.permission import Decision, PermissionLevel

    for cap, dec, approver in [
            ("send_message", Decision.ALLOW, ""),
            ("delete_file", Decision.NOTIFY, ""),
            ("operate_website", Decision.ALLOW, ""),
            ("send_email", Decision.CONFIRM, "autoconfirm"),
            ("totally_new_capability", Decision.ALLOW, ""),
            ("totally_new_capability", Decision.CONFIRM, "autoconfirm"),
            ("", Decision.ALLOW, "")]:
        d = GateDecision(True, dec, PermissionLevel.MODIFICATION,
                         "r", approver, cap)
        assert d.allowed is False, (cap, dec, approver)
        assert d.to_dict()["allowed"] is False
        assert d.to_dict()["approved_by"] == ""
    # Legitimate shapes still release.
    ok = GateDecision(True, Decision.ALLOW, PermissionLevel.OBSERVATION,
                      "r", "", "read_file")
    assert ok.allowed is True
    ok = GateDecision(True, Decision.CONFIRM, PermissionLevel.DELETION,
                      "r", "approval_handler", "delete_file")
    assert ok.allowed is True
    ok = GateDecision(True, Decision.CONFIRM, PermissionLevel.MODIFICATION,
                      "r", "autoconfirm", "write_file")
    assert ok.allowed is True


def test_gate_decision_mutated_fields_do_not_serialise_release():
    from friday.safety.action_gate import GateDecision
    from friday.safety.permission import Decision, PermissionLevel

    d = GateDecision(True, Decision.ALLOW, PermissionLevel.OBSERVATION,
                     "r", "", "read_file")
    object.__setattr__(d, "capability", "send_message")
    out = d.to_dict()
    assert out["allowed"] is False
    assert out["decision"] == "deny"


def test_action_gate_verdict_level_must_match_classification():
    from friday.safety.action_gate import ActionGate
    from friday.safety.permission import (
        Decision, PermissionLevel, PermissionVerdict)

    class DowngradingManager:
        def evaluate(self, request):
            return PermissionVerdict(
                Decision.ALLOW, PermissionLevel.OBSERVATION, "ok")

    # run_command classifies ADMINISTRATIVE; a verdict claiming
    # OBSERVATION is not a verdict about this action.
    d = ActionGate(manager=DowngradingManager()).authorize(
        "run_command", "ls")
    assert d.allowed is False
    assert d.level is PermissionLevel.ADMINISTRATIVE


# --- policy: mutated level set with out-of-range entries -------------------

def test_policy_mutated_out_of_range_levels_fail_closed():
    from friday.safety.policy import SafetyPolicy

    policy = SafetyPolicy.default()
    object.__setattr__(policy, "confirm_levels", frozenset({99}))
    assert policy.requires_confirmation(3) is True
    object.__setattr__(policy, "forbidden_levels", frozenset({-1}))
    assert policy.is_forbidden(7) is True


# --- permission attach: only a real subscription id / True -----------------

@pytest.mark.parametrize("ret", ["false", 0, None, "", 1, []])
def test_permission_attach_unproven_subscribe_is_failure(ret):
    from friday.safety.permission import PermissionManager

    class Kernel:
        def subscribe(self, pattern, handler):
            return ret

    manager = PermissionManager()
    assert manager.attach(Kernel()) is False
    assert manager._kernel is None


def test_permission_attach_real_subscription_id():
    from friday.safety.permission import PermissionManager

    class Kernel:
        def subscribe(self, pattern, handler):
            return "sub-1"

    assert PermissionManager().attach(Kernel()) is True


# --- frozen gates: forbidden list unknown is not empty ---------------------


# --- vault: surrogate identity / value refused -----------------------------

def test_vault_surrogate_key_value_service_refused(monkeypatch):
    from friday.safety.vault import SecretVault

    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    vault = SecretVault()
    with pytest.raises(ValueError):
        vault.set("k\ud800", "x")
    with pytest.raises(ValueError):
        vault.set("ok", "v\ud800")
    assert vault.get("k\ud800") is None
    assert vault.keys() == []
    # A surrogate service name falls back to the default identity.
    assert SecretVault(service="svc\ud800")._service == "friday"


# --- registry: homoglyph tool name cannot shadow ---------------------------

def test_registry_homoglyph_name_refused():
    from friday.tools.registry import Tool, ToolCapability, ToolRegistry

    registry = ToolRegistry()
    registry.register(Tool("file.delete", "d",
                           [ToolCapability.DELETE_FILE]))
    with pytest.raises(ValueError):
        registry.register(Tool("file.delet\u0435", "other",
                               [ToolCapability.READ_FILE]))
    assert registry.tool_count == 1


# --- web fetch: truncated body is not clean --------------------------------

class _FakeSock:
    def __init__(self, data):
        self.buf = io.BytesIO(data)

    def makefile(self, mode, *a, **k):
        return self.buf

    def settimeout(self, timeout):
        pass

    def close(self):
        pass

    def sendall(self, data):
        pass


def _fetch(payload, method="GET"):
    from friday.safety.web_fetch import pinned_fetch

    resolver = lambda host, port, proto=None: [
        (2, 1, 6, "", ("93.184.216.34", port))]
    return pinned_fetch(
        method, "http://example.com/", resolver=resolver,
        socket_factory=lambda addr, timeout=None: _FakeSock(payload))


def test_pinned_fetch_content_length_truncation_refused():
    from friday.safety.web_fetch import FetchError

    with pytest.raises(FetchError):
        _fetch(b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\nshort")
    # Exact length and HEAD (no body by definition) stay clean.
    assert _fetch(
        b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhello").body \
        == b"hello"
    head = _fetch(b"HTTP/1.1 200 OK\r\nContent-Length: 10\r\n\r\n",
                  method="HEAD")
    assert head.status == 200 and head.body == b""
    assert _fetch(
        b"HTTP/1.1 304 Not Modified\r\n"
        b"Content-Length: 10\r\n\r\n").status == 304


def test_fetch_result_fields_bounded_and_typed():
    from friday.safety.web_fetch import FetchResult

    result = FetchResult(
        200, headers={"x": "y" * 100000, 5: "z"},
        body=b"z" * 1000, final_url="u" * 20000,
        pinned_ip="not-an-ip")
    assert len(result.headers["x"]) <= 8192
    assert all(isinstance(k, str) for k in result.headers)
    assert len(result.final_url) <= 8192
    assert result.pinned_ip == ""


def test_pinned_fetch_surrogate_param_key_is_value_error():
    from friday.safety.web_fetch import pinned_fetch

    with pytest.raises(ValueError) as excinfo:
        pinned_fetch("GET", "http://example.com/",
                     params={"k\ud800": "v"})
    # A typed refusal, not a codec crash leaking out of urlencode.
    assert not isinstance(excinfo.value, UnicodeEncodeError)


# --- terminal: audit/history + serialisation cannot fabricate --------------

def test_terminal_record_sanitises_contradictory_result(tmp_path):
    from friday.terminal.runner import CommandResult, TerminalRunner

    runner = TerminalRunner(tmp_path)
    runner._record(CommandResult(
        ["echo"], True, 1, timed_out="false",
        classification="bogus", duration_s=math.nan))
    entry = runner.history[-1]
    assert entry["ok"] is False
    assert entry["classification"] == "refused"
    assert entry["timed_out"] is False
    assert entry["duration_s"] == 0.0


def test_terminal_to_dict_redacts_stdout_stderr():
    from friday.terminal.runner import CommandResult

    out = CommandResult(
        ["echo"], True, 0,
        stdout="token=abc123secret hello",
        stderr="password=hunter2secret").to_dict()
    assert "abc123secret" not in out["stdout"]
    assert "hunter2secret" not in out["stderr"]


# --- signin: unknown status/lane never serialise as known ------------------

def test_signin_result_unknown_status_and_lane():
    from friday.signin.core import SignInResult

    out = SignInResult("gmail", "signed_in_typo",
                       lane="background-ish").to_dict()
    assert out["status"] == "unknown"
    assert out["lane"] == "unknown"
    out = SignInResult("gmail", "signed_in",
                       lane="background").to_dict()
    assert out["status"] == "signed_in"
    assert out["lane"] == "background"


def test_terminal_to_dict_large_output_secret_window_redacted():
    from friday.terminal.runner import CommandResult

    stdout = "x" * 50000 + " token=abc123secret " + "y" * 50000
    out = CommandResult(["echo"], True, 0, stdout=stdout).to_dict()
    assert "abc123secret" not in out["stdout"]
    assert len(out["stdout"]) > 90000
