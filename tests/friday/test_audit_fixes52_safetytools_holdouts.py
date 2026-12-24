"""fixes52 safetytools smallest-residual holdouts (VM, fakes only)."""
import os
import sys
from types import SimpleNamespace as NS

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")


# --- frozen gates ---------------------------------------------------------
@pytest.mark.parametrize("label", [
    "Click here to delete your account",
    "Yes, permanently delete my account please",
    "I agree and subscribe now please",
    "Proceed to checkout and complete your purchase",
    "Share with everyone",
    "Make public",
    "Post to everyone",
])
def test_long_imperative_commit_label_asks(label):
    from friday.safety.frozen_gates import (
        Decision, PlannedAction, classify_v13)
    result = classify_v13(PlannedAction(verb="click", target=label))
    assert result.decision is Decision.ASK


@pytest.mark.parametrize("label", [
    "How to delete your account safely explained",
    "What happens when you delete a draft",
    "Guide to subscription settings",
    "Share",
    "Continue",
])
def test_descriptive_or_plain_label_still_allowed(label):
    from friday.safety.frozen_gates import (
        Decision, PlannedAction, classify_v13)
    result = classify_v13(PlannedAction(verb="click", target=label))
    assert result.decision is Decision.ALLOW


def test_scope_allowed_actions_identifier_only():
    from friday.safety.frozen_gates import Scope
    scope = Scope(allowed_actions=(
        "read_file", "password=hunter2", "send message",
        "sk-" + "A" * 30, "click-element"))
    assert scope.allowed_actions == ("read_file", "click-element")
    assert "hunter2" not in repr(scope)


def test_permission_request_repr_hides_action():
    from friday.safety.permission import (
        PermissionLevel, PermissionRequest, TrustZone)
    request = PermissionRequest(
        action="send password=hunter2", level=PermissionLevel.MODIFICATION,
        trust_zone=TrustZone.RESTRICTED, reversible=False, confidence=0.0)
    assert "hunter2" not in repr(request)


# --- vault ------------------------------------------------------------------
@pytest.mark.parametrize("value", ["true", "yes", "on", " 1 ",
                                   "\ufeff1", "\u200btrue"])
def test_vault_dry_run_spellings_never_touch_keyring(monkeypatch, value):
    from friday.safety.vault import SecretVault
    calls = []
    fake = NS(get_keyring=lambda: calls.append(1) or NS(priority=1))
    monkeypatch.setitem(sys.modules, "keyring", fake)
    monkeypatch.setenv("FRIDAY_DRY_RUN", value)
    vault = SecretVault()
    assert vault._backend == "memory"
    assert calls == []


def test_vault_keyring_whitespace_value_is_malformed(monkeypatch):
    from friday.safety.vault import SecretVault
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    vault = SecretVault()
    vault._backend = "keyring"
    vault._keyring = NS(get_password=lambda s, k: "   ")
    assert vault.get("api_key") is None
    assert vault.has("api_key") is False


def test_vault_delete_clears_frozenset_names(monkeypatch):
    from friday.safety.vault import SecretVault
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    vault = SecretVault()
    vault.set("api_key", "value-123")
    vault._names = frozenset({"api_key"})
    vault.delete("api_key")
    assert vault.keys() == []
    assert vault.get("api_key") is None


# --- web fetch confinement ----------------------------------------------------
@pytest.mark.parametrize("url", [
    "https://metadata.google.com/",
    "https://example.home/", "https://example.corp/",
    "https://example.intranet/", "https://example.private/",
    "https://example.localdomain/",
])
def test_literal_refusal_intranet_and_metadata_hosts(url):
    from friday.safety.web_fetch import literal_ssrf_refusal
    assert literal_ssrf_refusal(url) is not None


@pytest.mark.parametrize("addr", ["5f00::1", "3fff::1"])
def test_special_ipv6_ranges_refused(addr):
    import ipaddress
    from friday.safety.web_fetch import _ip_refusal
    assert _ip_refusal(ipaddress.ip_address(addr),
                       allow_loopback=False) is not None


@pytest.mark.parametrize("header", [
    "x-verification-code", "x-totp", "mfa-code", "passcode",
    "recovery-code", "x-seed-phrase", "x-ssn", "cookie-jar",
    "x-auth-code", "backup-code",
])
def test_sensitive_header_widened(header):
    from friday.safety.web_fetch import _is_sensitive_header
    assert _is_sensitive_header(header) is True


def test_benign_header_not_sensitive():
    from friday.safety.web_fetch import _is_sensitive_header
    assert _is_sensitive_header("x-request-id") is False
    assert _is_sensitive_header("accept-language") is False


# --- tool registry identifier ---------------------------------------------------
@pytest.mark.parametrize("name", ["a..b", "a.", "a.-b", "a_.b", "-a"])
def test_tool_name_must_be_clean_identifier(name):
    from friday.tools.registry import Tool, ToolCapability, ToolRegistry
    registry = ToolRegistry()
    with pytest.raises(ValueError):
        registry.register(Tool(
            name=name, description="x",
            capabilities=[ToolCapability.READ_FILE]))


def test_tool_environment_must_be_clean_identifier():
    from friday.tools.registry import Tool, ToolCapability, ToolRegistry
    registry = ToolRegistry()
    with pytest.raises(ValueError):
        registry.register(Tool(
            name="file.read", description="x",
            capabilities=[ToolCapability.READ_FILE],
            environment="a..b"))


def test_normal_tool_still_registers():
    from friday.tools.registry import Tool, ToolCapability, ToolRegistry
    registry = ToolRegistry()
    registry.register(Tool(
        name="file.read", description="x",
        capabilities=[ToolCapability.READ_FILE],
        environment="filesystem"))
    assert registry.tool_count == 1


# --- terminal confinement / fetch ----------------------------------------------
def _runner(tmp_path, platform_name=None):
    from friday.terminal.runner import TerminalRunner
    return TerminalRunner(tmp_path, platform_name=platform_name)


@pytest.mark.parametrize("argv", [
    ["cat", "~/notes.txt"], ["ls", "~"], ["cat", "%USERPROFILE%\\notes.txt"],
    ["cat", "$HOME/notes.txt"], ["copy", "a.txt", "~/b.txt"],
    ["mkdir", "~/x"], ["find", "~", "-name", "x"],
    ["grep", "pat", "~/notes.txt"],
])
def test_home_spelling_never_confined(tmp_path, argv):
    assert _runner(tmp_path).classify(argv).level == "refused"


@pytest.mark.parametrize("argv", [
    ["cat", "C:\\Windows\\win.ini"], ["dir", "C:\\"],
    ["type", "D:\\Projects\\notes.txt"], ["ls", "\\\\server\\share"],
])
def test_windows_absolute_spelling_refused_in_simulation(tmp_path, argv):
    runner = _runner(tmp_path, platform_name="win32")
    assert runner.classify(argv).level == "refused"


def test_plain_relative_paths_still_classify(tmp_path):
    runner = _runner(tmp_path)
    assert runner.classify(["cat", "notes.txt"]).level == "safe_read"
    assert runner.classify(["cat", "100%.txt"]).level == "safe_read"
    assert runner.classify(["copy", "a.txt", "b.txt"]).level == "approval"


@pytest.mark.parametrize("argv", [
    ["curl", "http://metadata.google.com/"],
    ["curl", "https://example.corp/"],
    ["curl", "--unix-socket", "/tmp/sock", "http://localhost/"],
    ["curl", "--abstract-unix-socket", "sock", "http://localhost/"],
    ["curl", "-o", "../evil.txt", "https://example.com"],
    ["curl", "-o", "/tmp/evil.txt", "https://example.com"],
    ["curl", "--cookie-jar", "../cookies.txt", "https://example.com"],
    ["curl", "-b", "../cookies.txt", "https://example.com"],
    ["curl", "--trace", "../trace.txt", "https://example.com"],
    ["curl", "--output-dir", "/tmp", "-O", "https://example.com/x"],
    ["wget", "-O", "../evil", "https://example.com"],
    ["wget", "-P", "/tmp", "https://example.com"],
    ["wget", "--directory-prefix=/tmp", "https://example.com"],
])
def test_fetch_local_and_escape_forms_refused(tmp_path, argv):
    assert _runner(tmp_path).classify(argv).level == "refused"


@pytest.mark.parametrize("argv", [
    ["curl", "-o", "out.txt", "https://example.com"],
    ["curl", "--out", "out.txt", "https://example.com"],
    ["curl", "--cookie-jar", "cookies.txt", "https://example.com"],
    ["wget", "--save-cookies", "cookies.txt", "https://example.com"],
    ["curl", "https://example.com"],
])
def test_fetch_approval_forms_stay_approval(tmp_path, argv):
    assert _runner(tmp_path).classify(argv).level == "approval"


def test_fetch_abbreviated_output_is_download(tmp_path):
    result = _runner(tmp_path).classify(
        ["curl", "--out", "out.txt", "https://example.com"])
    assert result.category == "network_download"


# --- sign-in ---------------------------------------------------------------------
@pytest.mark.parametrize("text", [
    "gmail totp 123456", "gmail recovery code abcd-1234",
    "gmail seed phrase alpha beta", "gmail mnemonic alpha beta",
    "gmail private-key abc", "gmail session cookie abc",
    "gmail signing key abc", "gmail otp123456", "gmail pin1234",
    "gmail p@ssword hunter2", "gmail mfa 123456",
    "gmail authenticator 123456", "gmail backup code abcd",
    "gmail access key abc", "gmail cookie abc",
])
def test_secret_supplied_variants_refused(text):
    from friday.signin.core import parse_service_request
    assert parse_service_request(text)[2] is True


def test_plain_service_request_not_secret():
    from friday.signin.core import parse_service_request
    assert parse_service_request("gmail") == ("gmail", "", False)
    assert parse_service_request("instagram as bob")[2] is False


def _obs(text="", elements=()):
    from friday.human.perception import Observation
    return Observation(surface="browser", title="", url="https://e.com",
                       text=text, elements=tuple(elements),
                       truncated=False)


def test_identity_homograph_username_not_match():
    from friday.signin.core import identity_matches
    assert identity_matches(_obs("signed in as \u0430lice"),
                            "alice") is not True
    assert identity_matches(_obs("signed in as alice"), "alice") is True


@pytest.mark.parametrize("text,state", [
    ("Enter the 6-digit code", "two_factor"),
    ("Approve sign-in on your phone", "two_factor"),
    ("Tap Yes on your phone", "two_factor"),
    ("SMS code", "two_factor"),
    ("Scan QR", "passkey"),
    ("Use face recognition", "passkey"),
    ("Invalid credentials", "wrong_password"),
    ("Login failed", "wrong_password"),
    ("Password incorrect", "wrong_password"),
])
def test_detect_state_marker_variants(text, state):
    from friday.signin.core import detect_state
    assert detect_state(_obs(text)) == state


@pytest.mark.parametrize("kwargs", [
    dict(detail="otp required"), dict(detail="verification required"),
    dict(detail="different account visible"),
    dict(detail="locked out"), dict(human_needed="true"),
    dict(whatsapp_flag=1),
])
def test_signin_success_contradiction_not_success(kwargs):
    from friday.signin.core import SignInResult
    result = SignInResult(service="gmail", status="signed_in", **kwargs)
    assert result.to_dict()["status"] != "signed_in"


def test_signin_clean_success_still_success():
    from friday.signin.core import SignInResult
    result = SignInResult(service="gmail", status="signed_in",
                          detail="signed in as the requested account")
    assert result.to_dict()["status"] == "signed_in"
