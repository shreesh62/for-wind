"""Audit-fixes33 SAFETYTOOLS33 holdouts: smallest-file residuals.

VM-only, no network/PC/browser. Every test here failed on base
f77bad5 (audit-fixes32) unless it is a pinned-neighbour guard.
"""
import math
from types import SimpleNamespace as NS

import pytest

HUGE = 10 ** 400


# --- policy / permission -------------------------------------------------

def test_policy_huge_floor_and_string_levels_fail_closed():
    from friday.safety.permission import PermissionLevel
    from friday.safety.policy import SafetyPolicy

    pol = SafetyPolicy(irreversible_confidence_floor=HUGE)
    assert pol.irreversible_confidence_floor == 1.0
    pol = SafetyPolicy(irreversible_confidence_floor=-HUGE)
    assert pol.irreversible_confidence_floor == 0.0
    # String-as-iterable / unhashable entries must not empty the
    # confirm/forbidden sets (fail-open); defaults take over.
    pol = SafetyPolicy(confirm_levels="deletion",
                       forbidden_levels=[["kernel"]])
    assert pol.requires_confirmation(PermissionLevel.DELETION)
    assert pol.is_forbidden(PermissionLevel.KERNEL)
    # Unknown level spelling is never "no confirmation needed".
    assert pol.requires_confirmation("deletion") is True
    assert pol.is_forbidden([]) is True


def test_permission_huge_confidence_and_fake_policy():
    from friday.safety.permission import (
        Decision, PermissionLevel, PermissionManager, PermissionRequest,
        TrustZone)

    mgr = PermissionManager(policy=object())
    verdict = mgr.evaluate(PermissionRequest(
        "x", PermissionLevel.KERNEL, TrustZone.TRUSTED, True, 1.0))
    assert verdict.decision is Decision.DENY
    verdict = PermissionManager().evaluate(PermissionRequest(
        "x", PermissionLevel.MODIFICATION, TrustZone.TRUSTED, False, HUGE))
    assert verdict.decision in (Decision.NOTIFY, Decision.CONFIRM)
    verdict = PermissionManager().evaluate(PermissionRequest(
        "x", PermissionLevel.MODIFICATION, TrustZone.TRUSTED, False, -HUGE))
    assert verdict.decision is Decision.CONFIRM


def test_permission_mutated_policy_floor_nan_cannot_bypass():
    from friday.safety.permission import (
        Decision, PermissionLevel, PermissionManager, PermissionRequest,
        TrustZone)
    from friday.safety.policy import SafetyPolicy

    pol = SafetyPolicy.default()
    object.__setattr__(pol, "irreversible_confidence_floor", math.nan)
    verdict = PermissionManager(policy=pol).evaluate(PermissionRequest(
        "x", PermissionLevel.MODIFICATION, TrustZone.TRUSTED, False, 0.0))
    assert verdict.decision is Decision.CONFIRM


def test_permission_attach_failure_not_half_attached():
    from friday.safety.permission import PermissionManager

    mgr = PermissionManager()

    class BadKernel:
        def subscribe(self, *a):
            raise RuntimeError("nope")

    assert mgr.attach(BadKernel()) is False
    assert mgr._kernel is None
    assert mgr.last_error


# --- action gate -----------------------------------------------------------

def test_action_gate_huge_confidence_never_raises():
    from friday.safety.action_gate import ActionGate

    # Huge positive clamps like confidence=2 (no OverflowError);
    # huge negative is unknown/low and confirms.
    d = ActionGate().authorize("write_file", "x", confidence=HUGE)
    assert d.allowed is True
    d = ActionGate().authorize("write_file", "x", confidence=-HUGE)
    assert d.allowed is False


def test_action_gate_hard_floor_beats_allow_verdict():
    from friday.safety.action_gate import ActionGate
    from friday.safety.permission import Decision, PermissionVerdict

    class AllowManager:
        def evaluate(self, req):
            return PermissionVerdict(Decision.ALLOW, req.level, "allow")

    gate = ActionGate(manager=AllowManager())
    assert gate.authorize("send_message", "bob").allowed is False
    assert gate.authorize("delete_file", "x").allowed is False
    # Exact handler yes still releases it.
    gate = ActionGate(manager=AllowManager(),
                      approval_fn=lambda preview: True)
    assert gate.authorize("send_message", "bob").allowed is True
    # Non-exact approval never does.
    gate = ActionGate(manager=AllowManager(),
                      approval_fn=lambda preview: 1)
    assert gate.authorize("send_message", "bob").allowed is False


def test_action_gate_unknown_zone_and_unknown_capability_autoconfirm(
        monkeypatch):
    from friday.safety.action_gate import ActionGate
    from friday.safety.permission import TrustZone

    gate = ActionGate(trust_zone=TrustZone.TRUSTED)
    d = gate.authorize("click_element", "x", trust_zone="hostile")
    assert d.allowed is False
    monkeypatch.setenv("FRIDAY_AUTOCONFIRM", "1")
    d = ActionGate().authorize("totally_new_capability", "x")
    assert d.allowed is False


def test_gate_decision_to_dict_bogus_fields():
    from friday.safety.action_gate import GateDecision

    out = GateDecision("false", "allow", "x", object(),
                       approved_by="approval_handler",
                       capability="y" * 500).to_dict()
    assert out["allowed"] is False
    assert out["decision"] == "deny"
    assert out["approved_by"] == ""
    assert len(out["capability"]) <= 100
    assert isinstance(out["level"], int)


# --- vault -----------------------------------------------------------------

def test_vault_invalid_keys_and_service(monkeypatch):
    from friday.safety.vault import SecretVault

    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    vault = SecretVault(service="..")
    assert vault._service == "friday"
    assert vault.has([]) is False
    assert vault.persisted([]) is None
    with pytest.raises(ValueError):
        vault.delete([])
    with pytest.raises(ValueError):
        vault.set("a\nb", "x")
    with pytest.raises(ValueError):
        vault.set("k", "a\x00b")
    vault.set(" key ", "v")
    assert vault.get("key") == "v"
    assert vault.keys() == ["key"]


def test_vault_bad_fallback_path_does_not_crash(monkeypatch):
    from friday.safety.vault import SecretVault

    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    vault = SecretVault(fallback_path=12345)
    assert vault._backend in ("memory", "keyring")


# --- tool registry -----------------------------------------------------------

def test_registry_case_and_environment_normalisation():
    from friday.tools.registry import Tool, ToolCapability, ToolRegistry

    reg = ToolRegistry()
    tool = Tool("File.Delete", "  d  ", [ToolCapability.DELETE_FILE],
                environment="Browser", requires=[" a ", "a"])
    reg.register(tool)
    assert tool.description == "d"
    assert tool.environment == "browser"
    assert tool.requires == ["a"]
    assert reg.find_tools(ToolCapability.DELETE_FILE, "browser")
    assert reg.find_tools(ToolCapability.DELETE_FILE, " BROWSER ")
    assert reg.find_by_name("file.delete") is tool
    assert reg.find_by_name(" File.Delete ") is tool
    with pytest.raises(ValueError):
        reg.register(Tool("file.delete", "other",
                          [ToolCapability.READ_FILE]))


def test_registry_mutated_tool_bounded_and_bidi_rejected():
    from friday.tools.registry import Tool, ToolCapability, ToolRegistry

    reg = ToolRegistry()
    tool = Tool("a.b", "d", [ToolCapability.READ_FILE])
    reg.register(tool)
    tool.capabilities = [ToolCapability.READ_FILE] * 100000
    assert len(tool.capability_names) <= 32
    with pytest.raises(ValueError):
        reg.register(Tool("evil\u202egnp.exe", "d",
                          [ToolCapability.READ_FILE]))


def test_registry_failed_validation_does_not_mutate():
    from friday.tools.registry import Tool, ToolCapability, ToolRegistry

    tool = Tool(" spaced ", "d", [ToolCapability.READ_FILE],
                priority=9999)
    with pytest.raises(ValueError):
        ToolRegistry().register(tool)
    assert tool.name == " spaced "


# --- web fetch ---------------------------------------------------------------

def _resolver_with(private_at=None, total=65):
    def resolve(host, port, proto=None):
        infos = []
        for i in range(total):
            ip = "127.0.0.1" if i == private_at else "93.184.216.34"
            infos.append((2, 1, 6, "", (ip, port)))
        return infos
    return resolve


def test_resolver_answer_beyond_cap_not_ignored():
    from friday.safety.web_fetch import (
        SSRFRefusal, resolve_validated, resolved_private_refusal)

    resolver = _resolver_with(private_at=64, total=65)
    with pytest.raises(SSRFRefusal):
        resolve_validated("example.com", 443, resolver=resolver)
    assert resolved_private_refusal(
        "https://example.com/", resolver=resolver)


def test_resolver_malformed_answer_is_refusal_not_crash():
    from friday.safety.web_fetch import SSRFRefusal, resolve_validated

    for bad in ([123], "93.184.216.34", [(2, 1, 6, "", "x")],
                [(2, 1, 6, "", (12345, 443))]):
        with pytest.raises(SSRFRefusal):
            resolve_validated(
                "example.com", 443,
                resolver=lambda h, p, proto=None, b=bad: b)
    with pytest.raises(SSRFRefusal):
        resolve_validated("exa mple.com", 443,
                          resolver=_resolver_with(total=1))
    with pytest.raises(SSRFRefusal):
        resolve_validated("example.com", HUGE,
                          resolver=_resolver_with(total=1))
    with pytest.raises(SSRFRefusal):
        resolve_validated("example.com", True,
                          resolver=_resolver_with(total=1))


def test_pinned_fetch_huge_timeout_and_header_validation():
    from friday.safety.web_fetch import pinned_fetch

    with pytest.raises(ValueError):
        pinned_fetch("GET", "https://example.com/", timeout=HUGE)
    with pytest.raises(ValueError):
        pinned_fetch("GET", "https://example.com/",
                     headers={"X Bad": "v"})
    with pytest.raises(ValueError):
        pinned_fetch("GET", "https://example.com/",
                     headers={"Authorization": "a",
                              "authorization": "b"})
    with pytest.raises(ValueError):
        pinned_fetch("GET", "https://example.com/",
                     headers={f"X-{i}": "v" for i in range(51)})
    with pytest.raises(ValueError):
        pinned_fetch("POST", "https://example.com/",
                     data={"a": "x" * 200000}, body=b"x")
    with pytest.raises(ValueError):
        pinned_fetch("GET", 12345, params={"a": "b"})


def test_read_capped_stream_malformed_inputs():
    from friday.safety.web_fetch import (
        FetchError, capped_read, read_capped_stream)

    with pytest.raises(FetchError):
        read_capped_stream([b"x"], encoding=123)
    with pytest.raises(FetchError):
        read_capped_stream(b"abc")
    with pytest.raises(FetchError):
        read_capped_stream(iter([b""] * 20000))

    class Greedy:
        def read(self, n):
            return b"x" * (n + 100000)

    assert capped_read(Greedy(), 100) == b"x" * 100


# --- frozen gates --------------------------------------------------------------

def test_frozen_verb_phrase_commit_and_search_submit():
    from friday.safety.frozen_gates import PlannedAction, classify_v13

    assert not classify_v13(
        PlannedAction("click delete", "account")).allowed
    assert not classify_v13(
        PlannedAction("submit", "search payment")).allowed
    assert not classify_v13(
        PlannedAction("remove", "account")).allowed
    # Benign neighbours stay allowed.
    assert classify_v13(PlannedAction("submit", "search")).allowed
    assert classify_v13(PlannedAction("remove", "add-on")).allowed
    assert classify_v13(PlannedAction("click", "details")).allowed


def test_frozen_fake_scope_and_nonstring_action():
    from friday.safety.frozen_gates import PlannedAction, classify_v13

    fake_scope = NS(authorized_extras=True, defaults_authorized=True,
                    compare_only=False)
    result = classify_v13(
        PlannedAction("select", "insurance add-on"), scope=fake_scope)
    assert not result.allowed
    result = classify_v13(NS(verb=123, target=[], detail="",
                             selector="", aria_label="", kind="ui"))
    assert not result.allowed


# --- sign-in -------------------------------------------------------------------

def _obs(text="", title="", elements=(), truncated=False):
    return NS(text=text, title=title, url="https://example.com/",
              elements=list(elements), truncated=truncated)


def _el(label, role="button", typ=""):
    return NS(label=label, role=role, attrs={"type": typ})


def test_signin_secret_words_expanded():
    from friday.signin.core import parse_service_request

    for text in ("gmail otp 123456", "gmail pin 1234",
                 "gmail api-key abc123", "gmail token abc123"):
        service, username, secret = parse_service_request(text)
        assert secret is True, text
        assert "123456" not in service and "abc123" not in service


def test_signin_captcha_variants_human_lane():
    from friday.signin.core import SERVICES, detect_state

    pw = [_el("Password", "input", "password")]
    for text in ("Prove you're not a robot",
                 "Verify you are not a robot",
                 "Human verification required",
                 "Press and hold to confirm you are human",
                 "Select all images with traffic lights",
                 "Enter the characters shown",
                 "Turnstile verification",
                 "Checking if the site connection is secure"):
        assert detect_state(_obs(text, elements=pw),
                            SERVICES["gmail"]) == "captcha", text
    # Footer badge neighbour stays a form.
    assert detect_state(
        _obs("Protected by reCAPTCHA Privacy Terms", elements=pw),
        SERVICES["gmail"]) == "form"


def test_signin_signed_in_truncation_unknown():
    from friday.signin.core import SERVICES, detect_state

    spec = SERVICES["gmail"]
    obs = _obs("compose inbox", elements=[_el("Sign out")],
               truncated="false")
    assert detect_state(obs, spec) == "unknown"
    obs = _obs("compose inbox",
               elements=[_el("Sign out")] + [_el("x")] * 1000)
    assert detect_state(obs, spec) == "unknown"
    # Non-string title must not crash bare-captcha path.
    assert detect_state(_obs("captcha", title=123), spec) == "captcha"


def test_signin_result_to_dict_huge_and_nested():
    from friday.signin.core import SignInResult

    out = SignInResult(
        "gmail", "unknown", elapsed_s=HUGE,
        steps=[{"a": {"nested": "x" * 5000}}, {123: "v"}]).to_dict()
    assert out["elapsed_s"] == 0.0
    assert len(str(out["steps"])) < 2000


# --- terminal --------------------------------------------------------------------

def test_terminal_result_to_dict_strict():
    from friday.terminal.runner import Classification, CommandResult

    out = CommandResult(
        ["echo", "hi"], ok="false", returncode=HUGE,
        stdout="x" * 500000, timed_out="false", truncated=1,
        duration_s=math.nan, classification="safe_read ").to_dict()
    assert out["ok"] is False
    assert out["timed_out"] is False
    assert out["truncated"] is False
    assert out["returncode"] is None
    assert out["duration_s"] == 0.0
    assert out["classification"] == "refused"
    assert len(out["stdout"]) <= 200000
    # Contradictory success is not success.
    out = CommandResult(["echo"], ok=True, returncode=1).to_dict()
    assert out["ok"] is False
    out = Classification("bogus", 123, object()).to_dict()
    assert out["level"] == "refused"
    assert isinstance(out["reason"], str)


def test_terminal_huge_numbers(tmp_path):
    from friday.terminal.runner import TerminalRunner

    runner = TerminalRunner(tmp_path, default_timeout_s=HUGE)
    assert runner.default_timeout_s == 60.0
    result = runner.run(["echo", "hi"], timeout_s=HUGE)
    assert result.ok is False
    assert runner.processes(limit=HUGE) is not None
    cls = runner.classify(["ping", "-i", "1e999", "example.com"])
    assert cls.level == "refused"
