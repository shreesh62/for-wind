"""fixes49 safetytools smallest-residual holdouts (VM, fakes only)."""
import os
from types import SimpleNamespace as NS

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")


# --- action gate / permission -------------------------------------------
def test_gate_to_dict_mutated_reason_control_stripped():
    from friday.safety.action_gate import GateDecision
    from friday.safety.permission import Decision, PermissionLevel
    d = GateDecision(True, Decision.ALLOW, PermissionLevel.OBSERVATION,
                     "ok", capability="read_file")
    object.__setattr__(d, "reason", "bad\x1b[31m\u202espoof")
    reason = d.to_dict()["reason"]
    assert "\x1b" not in reason and "\u202e" not in reason


@pytest.mark.parametrize("ret", ["notsubscribed", "falsey",
                                 "nonexistent", "unsubscribed",
                                 "nosubscription"])
def test_permission_attach_glued_failure_id(ret):
    from friday.safety.permission import PermissionManager

    class Kernel:
        def subscribe(self, pattern, handler):
            return ret
    manager = PermissionManager()
    assert manager.attach(Kernel()) is False
    assert manager._kernel is None


def test_permission_attach_real_id_still_works():
    from friday.safety.permission import PermissionManager

    class Kernel:
        def subscribe(self, pattern, handler):
            return "sub-1"
    assert PermissionManager().attach(Kernel()) is True


def test_permission_event_secret_straddling_cap_redacted():
    from friday.safety.permission import PermissionManager
    events = []

    class Kernel:
        def subscribe(self, pattern, handler):
            return "sub-1"

        def health(self):
            return {"tick": 1}

        def publish_event(self, event):
            events.append(event)
    manager = PermissionManager()
    assert manager.attach(Kernel()) is True
    manager._on_action_requested(NS(payload={
        "action": "x" * 190 + " sk-" + "A" * 40,
        "level": 0, "trust_zone": "trusted",
        "reversible": True, "confidence": 1}))
    assert len(events) == 1
    assert "sk-AAA" not in events[0].payload["action"]


# --- frozen gates ---------------------------------------------------------
@pytest.mark.parametrize("target", ["de1ete account", "se\u03b7d message",
                                    "DeIete account", "p0st update",
                                    "withdr\u03b1w funds"])
def test_frozen_obfuscated_commit_label_asks(target):
    from friday.safety.frozen_gates import (Decision, PlannedAction,
                                            classify_v13)
    result = classify_v13(PlannedAction("click", target))
    assert result.decision is Decision.ASK, target


def test_frozen_benign_neighbour_still_allows():
    from friday.safety.frozen_gates import PlannedAction, classify_v13
    assert classify_v13(PlannedAction("click", "open report")).allowed is True
    assert classify_v13(PlannedAction(
        "select", "insurance",
        detail="without the extra insurance")).allowed
    assert classify_v13(PlannedAction(
        "select", "insurance",
        detail="exclude insurance, do not add insurance")).allowed


def test_frozen_mixed_exclusion_affirmation_asks():
    from friday.safety.frozen_gates import (Decision, PlannedAction,
                                            classify_v13)
    result = classify_v13(PlannedAction(
        "select", "insurance",
        detail="without insurance, add insurance"))
    assert result.decision is Decision.ASK


def test_frozen_scope_negation_forms():
    from friday.safety.frozen_gates import scope_from_goal
    assert scope_from_goal("cannot use defaults").defaults_authorized \
        is False
    assert scope_from_goal(
        "use defaults in this task please do not"
    ).defaults_authorized is False
    assert scope_from_goal(
        "checkout with extras excluded").authorized_extras is False
    assert scope_from_goal("use defaults").defaults_authorized is True


# --- vault ------------------------------------------------------------------
def test_vault_service_identifier_and_whitespace_value(monkeypatch):
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    from friday.safety.vault import SecretVault
    assert SecretVault(service="frid\u0430y")._service == "friday"
    assert SecretVault(service="password=hunter2")._service == "friday"
    vault = SecretVault()
    with pytest.raises(ValueError):
        vault.set("api_key", "   ")


def test_vault_corrupt_internal_shapes_do_not_crash(monkeypatch):
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    from friday.safety.vault import SecretVault
    vault = SecretVault()
    vault.set("api_key", "value-one")
    vault._store = ["api_key"]
    assert vault.get("api_key") is None
    assert vault.has("api_key") is False
    vault._names = ["api_key"]
    vault._persisted = ["api_key"]
    vault.delete("api_key")  # no crash
    vault.set("other_key", "value-two")
    assert vault.get("other_key") == "value-two"


# --- web fetch ----------------------------------------------------------------
@pytest.mark.parametrize("host", ["example_.com", "-example.com",
                                  "a" * 64 + ".com",
                                  "exa\u200bmple.com", "127_0_0_1"])
def test_literal_ssrf_malformed_host_labels(host):
    from friday.safety.web_fetch import literal_ssrf_refusal
    assert literal_ssrf_refusal(f"https://{host}/") is not None
    assert literal_ssrf_refusal("https://example.com/") is None


@pytest.mark.parametrize("url", ["https://[::ffff:0:7f00:1]/",
                                 "https://[::7f00:1]/",
                                 "https://[fec0::1]/"])
def test_literal_ssrf_embedded_and_sitelocal_ipv6(url):
    from friday.safety.web_fetch import literal_ssrf_refusal
    assert literal_ssrf_refusal(url) is not None


def test_sensitive_header_variants():
    from friday.safety.web_fetch import _is_sensitive_header
    for name in ("x-csrf", "x-jwt", "x-signature", "authentication",
                 "x-hmac", "cookie2"):
        assert _is_sensitive_header(name) is True, name
    assert _is_sensitive_header("x-request-id") is False


def test_capped_read_malformed_chunk_not_eof():
    # capped_read retired (suite68): every fetch lane goes
    # through pinned_fetch/pinned_stream now; the live
    # capped-stream judge keeps the malformed-chunk refusal.
    from friday.safety.web_fetch import (FetchError,
                                         read_capped_stream)
    with pytest.raises(FetchError):
        read_capped_stream([b"abc", 0], cap=100)
    assert read_capped_stream([b""], cap=100)[0] == b""


def test_fetch_result_contradictory_flags():
    from friday.safety.web_fetch import FetchResult
    assert FetchResult(0, {}, b"", "https://example.com/").truncated is True
    result = FetchResult(200, {"password=x": "y", "x-ok": "1"},
                         b"", "https://example.com/",
                         pinned_ip="not-an-ip")
    assert result.truncated is True
    assert "password=x" not in result.headers


# --- tool registry --------------------------------------------------------------
def test_registry_environment_identifier_only():
    from friday.tools.registry import Tool, ToolCapability, ToolRegistry
    registry = ToolRegistry()
    with pytest.raises(ValueError):
        registry.register(Tool(
            "file.read", "d", [ToolCapability.READ_FILE],
            environment="password=hunter2secret"))
    registry.register(Tool("file.read", "d",
                           [ToolCapability.READ_FILE],
                           environment="filesystem"))
    assert registry.tool_count == 1


def test_registry_corrupt_snapshot_content_and_count():
    from friday.tools.registry import Tool, ToolCapability, ToolRegistry
    registry = ToolRegistry()
    registry.register(Tool("file.read", "d",
                           [ToolCapability.READ_FILE]))
    registry._snapshots["file.read"] = (
        "file.read", "password=hunter2secret",
        (ToolCapability.READ_FILE,), None,
        "password=hunter2secret", ("x" * 5000,), 5)
    assert registry.find_by_name("file.read") is None
    assert registry.tool_count == 0


# --- terminal ---------------------------------------------------------------------
@pytest.fixture()
def runner(tmp_path):
    from friday.terminal.runner import TerminalRunner
    return TerminalRunner(tmp_path)


@pytest.mark.parametrize("argv,level", [
    (["pip", "list", "--pref", "/etc"], "approval"),
    (["pip", "list", "--outd"], "approval"),
    (["cargo", "tree", "--manifest-p", "/etc/Cargo.toml"], "approval"),
    (["npm", "list", "--pref", "/etc"], "approval"),
    (["npm", "list", "-g"], "approval"),
    (["git", "branch", "--delete=feature"], "approval"),
    (["git", "tag", "--delete=v1"], "approval"),
    (["git", "remote", "--verb"], "approval"),
    (["git", "diff", "--ext"], "approval"),
    (["gitleaks", "detect", "-c=evil.toml"], "refused"),
    (["gitleaks", "detect", "-cevil.toml"], "refused"),
    (["ping", "-c", "1", "::ffff:0:c0a8:101"], "approval"),
    (["systeminfo", "/S", "remote", "/U", "u", "/P", "p"], "approval"),
    (["tasklist", "/S", "remote"], "approval"),
    (["curl", "--conf", "evil.cfg", "https://example.com/"], "refused"),
    (["curl", "-sK", "evil.cfg", "https://example.com/"], "refused"),
])
def test_terminal_abbreviation_and_remote_residuals(runner, argv, level):
    assert runner.classify(argv).level == level


def test_terminal_benign_neighbours_stay_safe(runner):
    assert runner.classify(["pip", "list"]).level == "safe_read"
    assert runner.classify(["npm", "list"]).level == "safe_read"
    assert runner.classify(["git", "branch", "--list"]).level \
        == "safe_read"
    assert runner.classify(["git", "tag", "--list"]).level == "safe_read"
    assert runner.classify(["ping", "-c", "1", "127.1"]).level \
        == "safe_read"
    assert runner.classify(["tasklist"]).level == "safe_read"


def test_command_result_contradiction_and_truncation():
    from friday.terminal.runner import CommandResult
    result = CommandResult(["echo"], True, 0, stdout="x" * 300000,
                           detail="audit failed: disk",
                           truncated=True)
    out = result.to_dict()
    assert out["ok"] is False
    assert out["truncated"] is True


# --- signin -----------------------------------------------------------------------
def _obs(text, elements=()):
    return NS(url="https://example.com/", title="", text=text,
              elements=list(elements), truncated=False)


@pytest.mark.parametrize("text,state", [
    ("v\u03b5rification code", "two_factor"),
    ("passk\u03b5y", "passkey"),
    ("enter 2fa code", "two_factor"),
    ("enter totp", "two_factor"),
    ("c a p t c h a", "captcha"),
    ("p a s s k e y", "passkey"),
    ("authenticat0r app", "two_factor"),
])
def test_signin_obfuscated_challenge_residuals(text, state):
    from friday.signin.core import detect_state
    pw = NS(label="Password", role="input",
            attrs={"type": "password"}, value="")
    assert detect_state(_obs(text, [pw])) == state


def test_signin_plain_form_still_form():
    from friday.signin.core import detect_state
    pw = NS(label="Password", role="input",
            attrs={"type": "password"}, value="")
    assert detect_state(_obs("password", [pw])) == "form"


def test_signin_secret_scan_and_phishing_leet():
    from friday.signin.core import is_phishing_host, parse_service_request
    assert parse_service_request(
        "gmail p\u0430ssword hunter2")[2] is True
    assert parse_service_request("gmail passw0rd hunter2")[2] is True
    for host in ("g00gle.com", "paypa1.com", "instagrarn.com"):
        assert is_phishing_host(host, []) is True, host
    assert is_phishing_host("example.com", []) is False


def test_signin_homograph_email_not_identity():
    from friday.signin.core import visible_emails
    obs = _obs("user@gm\u0430il.com compose inbox")
    assert visible_emails(obs) == []


def test_signin_result_contradiction_and_truncation():
    from friday.signin.core import SignInResult
    result = SignInResult("gmail", "signed_in",
                          detail="captcha challenge required",
                          whatsapp_flag=True)
    assert result.to_dict()["status"] == "unknown"
    long_result = SignInResult("gmail", "unknown", detail="x" * 2000)
    assert long_result.to_dict()["truncated"] is True


def test_signin_spec_host_labels():
    from friday.signin.core import ServiceSpec
    with pytest.raises(ValueError):
        ServiceSpec("svc", ("svc",), "browser",
                    "https://exam_ple.com/", ("exam_ple.com",))
