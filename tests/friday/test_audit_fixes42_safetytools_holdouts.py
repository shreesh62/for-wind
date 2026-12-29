"""Audit fixes42 safetytools holdouts: smallest-file residuals.

Level-bound gate release, hostile-zone monotonicity, empty-policy
defaults, frozen candidate/slot truncation, terminal serialisation
honesty + secret tails, web-fetch header/redirect/SSRF residuals,
registry/vault identity, signin secret-scan/ambiguity. Fakes only.
"""
import io

import pytest


# --- policy / permission -------------------------------------------------

def test_bare_safety_policy_is_default_not_empty():
    from friday.safety.policy import SafetyPolicy
    pol = SafetyPolicy()
    assert pol.is_forbidden(7) is True
    assert pol.requires_confirmation(4) is True
    # Explicit empty remains the caller's stated choice.
    empty = SafetyPolicy(confirm_levels=set(), forbidden_levels=set())
    assert empty.is_forbidden(7) is False


def test_hostile_deny_not_bypassed_by_early_confirm_reasons():
    from friday.safety.permission import (
        Decision, PermissionLevel, PermissionManager,
        PermissionRequest, TrustZone)
    pm = PermissionManager()
    # Irreversible + low confidence in a hostile zone.
    v = pm.evaluate(PermissionRequest(
        "x", PermissionLevel.MODIFICATION, TrustZone.HOSTILE,
        False, 0.0))
    assert v.decision is Decision.DENY
    # Policy-confirm level in a hostile zone.
    v = pm.evaluate(PermissionRequest(
        "x", PermissionLevel.DELETION, TrustZone.HOSTILE,
        True, 1.0))
    assert v.decision is Decision.DENY
    # Benign neighbours unchanged.
    v = pm.evaluate(PermissionRequest(
        "x", PermissionLevel.DELETION, TrustZone.TRUSTED,
        True, 1.0))
    assert v.decision is Decision.CONFIRM
    v = pm.evaluate(PermissionRequest(
        "x", PermissionLevel.INTERACTION, TrustZone.HOSTILE,
        True, 1.0))
    assert v.decision is Decision.CONFIRM


def test_permission_verdict_allow_above_modification_is_fabricated():
    from friday.safety.permission import (
        Decision, PermissionLevel, PermissionVerdict)
    for level in (PermissionLevel.DELETION, PermissionLevel.KERNEL):
        v = PermissionVerdict(Decision.ALLOW, level, "ok")
        assert v.decision is Decision.DENY
    v = PermissionVerdict(
        Decision.ALLOW, PermissionLevel.OBSERVATION,
        "password=hunter2secret")
    assert "hunter2secret" not in v.reason


def test_permission_attach_second_kernel_refused_first_kept():
    from friday.safety.permission import PermissionManager

    class Kernel:
        def __init__(self):
            self.subs = 0

        def subscribe(self, pattern, handler):
            self.subs += 1
            return "sub-1"

    manager = PermissionManager()
    first, second = Kernel(), Kernel()
    assert manager.attach(first) is True
    assert manager.attach(second) is False
    assert second.subs == 0
    assert manager._kernel is first
    assert manager.attach(first) is True
    assert first.subs == 1


# --- action gate ----------------------------------------------------------

def test_gate_decision_release_bound_to_classified_level():
    from friday.safety.action_gate import GateDecision
    from friday.safety.permission import Decision, PermissionLevel
    cases = [
        ("read_file", Decision.ALLOW, PermissionLevel.KERNEL, ""),
        ("read_file", Decision.ALLOW, PermissionLevel.FINANCIAL, ""),
        ("delete_file", Decision.CONFIRM,
         PermissionLevel.OBSERVATION, "approval_handler"),
        ("write_file", Decision.CONFIRM, PermissionLevel.KERNEL,
         "autoconfirm"),
        ("unknown_cap", Decision.CONFIRM, PermissionLevel.KERNEL,
         "approval_handler"),
    ]
    for cap, dec, level, approver in cases:
        d = GateDecision(True, dec, level, "r", approver, cap)
        assert d.allowed is False, (cap, level)
        assert d.to_dict()["allowed"] is False
    # Mutation to a wrong level does not serialise release either.
    d = GateDecision(True, Decision.ALLOW,
                     PermissionLevel.OBSERVATION, "r", "",
                     "read_file")
    assert d.allowed is True
    object.__setattr__(d, "level", PermissionLevel.KERNEL)
    assert d.to_dict()["allowed"] is False
    object.__setattr__(d, "level", PermissionLevel.OBSERVATION)
    object.__setattr__(d, "capability", "password=hunter2secret")
    out = d.to_dict()
    assert out["allowed"] is False
    assert "hunter2secret" not in out["capability"]


def test_action_gate_approval_preview_binds_whole_target():
    from friday.safety.action_gate import ActionGate
    seen = []
    gate = ActionGate(approval_fn=lambda p: seen.append(p) or True)
    # Tail past the preview cap was never shown: no approval.
    d = gate.authorize("send_message", "a" * 600 + "EVILTAIL")
    assert d.allowed is False
    assert seen == []
    # A target that fits is shown whole and can be approved.
    target = "b" * 500
    d = gate.authorize("send_message", target)
    assert d.allowed is True
    assert seen == ["send_message -> " + target]


# --- registry / vault -----------------------------------------------------

def test_tool_repr_hides_description_and_requires():
    from friday.tools.registry import (
        Tool, ToolCapability, ToolRegistry)
    registry = ToolRegistry()
    tool = Tool("x.tool", "desc password is hunter2secret",
                [ToolCapability.READ_FILE],
                requires=["token abcsecret"])
    registry.register(tool)
    assert "hunter2secret" not in repr(tool)
    assert "abcsecret" not in repr(tool)
    # Mutated capability list overflow/invalid is unknown, not clean.
    tool.capabilities = [ToolCapability.READ_FILE] * 33
    assert tool.capability_names == []
    tool.capabilities = [ToolCapability.READ_FILE, "delete_file"]
    assert tool.capability_names == []


def test_registry_corrupt_entries_not_counted_or_listed():
    from friday.tools.registry import (
        Tool, ToolCapability, ToolRegistry)
    registry = ToolRegistry()
    registry.register(Tool("x.tool", "d",
                           [ToolCapability.READ_FILE]))
    registry._tools["bogus"] = object()
    assert registry.tool_count == 1
    assert len(registry.list_all()) == 1
    assert registry.find_by_name("bogus") is None
    assert [t.name for t in registry.find_tools(
        ToolCapability.READ_FILE)] == ["x.tool"]
    assert registry.find_tools(ToolCapability.DELETE_FILE) == []


def test_vault_key_identity_and_empty_secret():
    from friday.safety.vault import SecretVault
    vault = SecretVault()
    vault.set("api_key", "one")
    for bad in ("\u0430pi_key", "a/b", "a b", "a:b"):
        with pytest.raises(ValueError):
            vault.set(bad, "x")
    with pytest.raises(ValueError):
        vault.set("empty", "")
    assert vault.get("api_key") == "one"
    assert vault.has("empty") is False
    # Mutated session store does not fabricate a secret.
    vault._store["api_key"] = 12345
    assert vault.get("api_key") is None
    assert vault.has("api_key") is False


# --- frozen gates ---------------------------------------------------------


def test_gate_result_stage_and_log_hash_honesty():
    from friday.safety.frozen_gates import (
        Decision, GateResult, PlannedAction, ReasonCode)
    result = GateResult(Decision.ASK, ReasonCode.UNKNOWN_VERB,
                        "password=hunter2secret")
    record = result.log_record(PlannedAction("open", "report"))
    assert "hunter2secret" not in str(record)
    assert record["stage"] == "?"
    # Actions differing only past 8000 chars hash differently.
    a = PlannedAction("open", "x" * 9000 + "a")
    b = PlannedAction("open", "x" * 9000 + "b")
    hash_a = result.log_record(a)["inputs_hash"]
    hash_b = result.log_record(b)["inputs_hash"]
    assert hash_a != hash_b
    assert len(hash_a) == len(hash_b) == 16
    assert all(c in "0123456789abcdef" for c in hash_a + hash_b)


def test_scope_from_goal_far_negation_and_punctuation():
    from friday.safety.frozen_gates import scope_from_goal
    scope = scope_from_goal(
        "do not " + "really " * 45 + "use defaults")
    assert scope.defaults_authorized is False
    assert scope_from_goal(
        "please use defaults.").defaults_authorized is True


# --- terminal -------------------------------------------------------------

def test_command_result_refused_never_ok():
    from friday.terminal.runner import CommandResult
    for classification in ("refused", "bogus"):
        out = CommandResult([], True, 0,
                            classification=classification).to_dict()
        assert out["ok"] is False
        assert out["classification"] == "refused"
    out = CommandResult([], True, 0,
                        stdout="x" * 200001).to_dict()
    assert len(out["stdout"]) == 200000


def test_command_result_secret_tail_not_emitted():
    from friday.terminal.runner import CommandResult
    out = CommandResult(
        [], True, 0, stdout="password=" + "A" * 5000).to_dict()
    assert "A" * 50 not in out["stdout"]
    # Large benign output still serialises whole (to cap).
    benign = ("hello world " * 1000).strip()
    out = CommandResult([], True, 0, stdout=benign).to_dict()
    assert out["stdout"] == benign


def test_classification_serialisation_truncation_flagged():
    from friday.terminal.runner import Classification
    out = Classification("safe_read", "c" * 200,
                         "password=" + "B" * 2000).to_dict()
    assert out["truncated"] is True
    assert "B" * 50 not in out["reason"]


def test_parse_command_string_control_chars_refused():
    from friday.terminal.runner import parse_command_string
    for bad in ("echo a\x00b", "echo a\x0bb", "echo a\x7fb"):
        with pytest.raises(ValueError):
            parse_command_string(bad)
    assert parse_command_string("echo hello") == ["echo", "hello"]


# --- web fetch ------------------------------------------------------------

class _FakeSocket:
    def __init__(self, response):
        self._resp = response
        self.sent = b""

    def sendall(self, data):
        self.sent += data

    def makefile(self, mode):
        return io.BytesIO(self._resp)

    def settimeout(self, timeout):
        pass

    def close(self):
        pass


def _http(status=200, body=b"hello", headers=None):
    lines = [f"HTTP/1.1 {status} X"]
    hdrs = {"Content-Length": str(len(body))}
    hdrs.update(headers or {})
    lines += [f"{k}: {v}" for k, v in hdrs.items()]
    return ("\r\n".join(lines) + "\r\n\r\n").encode() + body


def _resolver(mapping):
    def resolve(host, port, proto=None):
        return [(2, 1, 6, "", (ip, port))
                for ip in mapping.get(host, [])]
    return resolve


def test_fetch_result_truncation_honesty():
    from friday.safety.web_fetch import FetchResult
    result = FetchResult(
        200, headers={f"k{i}": "v" for i in range(101)})
    assert result.truncated is True
    result = FetchResult(
        200, final_url="https://example.com/" + "a" * 9000)
    assert result.truncated is True
    assert result.final_url == ""
    result = FetchResult(200, headers={"Content-Type": "text/html"})
    assert "content-type" in result.headers
    assert result.truncated is False
    body = bytearray(b"hello")
    result = FetchResult(200, body=body)
    body[:] = b"evil!"
    assert result.body == b"hello"


def test_literal_percent_encoded_host_refused():
    from friday.safety.web_fetch import literal_ssrf_refusal
    assert literal_ssrf_refusal("https://%31%32%37.0.0.1/") == \
        "refusing percent-encoded host (SSRF guard)"
    assert literal_ssrf_refusal("https://example.com/") is None


def test_read_capped_stream_peek_empty_overflow_truncated():
    from friday.safety.web_fetch import read_capped_stream

    def gen():
        yield b"x" * 10
        for _ in range(10005):
            yield b""
        yield b"y"

    body, truncated = read_capped_stream(gen(), cap=10)
    assert body == b"x" * 10
    assert truncated is True

    def exact():
        yield b"x" * 10

    assert read_capped_stream(exact(), cap=10) == (b"x" * 10, False)


def test_pinned_fetch_method_allowlist():
    from friday.safety.web_fetch import pinned_fetch
    for method in ("CONNECT", "TRACE", "BREW"):
        with pytest.raises(ValueError):
            pinned_fetch(method, "http://example.com/",
                         resolver=_resolver({}))


def test_redirect_strips_api_key_headers_cross_host():
    from friday.safety.web_fetch import pinned_fetch
    responses = [_http(302, b"", {"Location":
                                  "http://other.example/"}),
                 _http(body=b"ok")]
    sockets = []

    def factory(addr, timeout=None):
        sock = _FakeSocket(responses.pop(0))
        sockets.append(sock)
        return sock

    result = pinned_fetch(
        "GET", "http://example.com/",
        headers={"X-Api-Key": "keysecretvalue",
                 "X-Auth-Token": "tokensecretvalue",
                 "User-Agent": "friday-test"},
        resolver=_resolver({"example.com": ["93.184.216.34"],
                            "other.example": ["93.184.216.35"]}),
        socket_factory=factory)
    assert result.body == b"ok"
    assert b"keysecretvalue" in sockets[0].sent
    assert b"keysecretvalue" not in sockets[1].sent
    assert b"tokensecretvalue" not in sockets[1].sent
    assert b"friday-test" in sockets[1].sent


# --- signin ---------------------------------------------------------------

def test_signin_secret_scan_normalised_spellings():
    from friday.signin.core import parse_service_request
    for text in ("gmail pass\u200bword hunter2",
                 "gmail \uff50\uff41\uff53\uff53\uff57\uff4f"
                 "\uff52\uff44 hunter2",
                 "gmail code 123456"):
        service, username, secret = parse_service_request(text)
        assert secret is True, text
        assert "hunter2" not in service + username
    assert parse_service_request(
        "gmail as bob@example.com") == (
            "gmail", "bob@example.com", False)


def test_signin_phishing_empty_host_and_spec_validation():
    from friday.signin.core import ServiceSpec, is_phishing_host
    assert is_phishing_host("", ["gmail.com"]) is True
    assert is_phishing_host("example.com", ["gmail.com"]) is False
    with pytest.raises(ValueError):
        ServiceSpec("evil", ("evil",), "browser",
                    "https://evil.example/", ("real.example",))
    with pytest.raises(ValueError):
        ServiceSpec("evil", ("evil",), "browser",
                    "http://real.example/", ("real.example",))


def test_signin_exact_account_duplicate_past_cap_unknown():
    from friday.signin.core import _exact_account_element

    class Element:
        def __init__(self, label):
            self.label = label
            self.role = "button"
            self.attrs = {}

    elements = [Element("bob@example.com")] + [
        Element(f"u{i}@example.com") for i in range(50)] + [
        Element("bob@example.com")]
    assert _exact_account_element(
        elements, "bob@example.com") is None
    assert _exact_account_element(
        elements[:1], "bob@example.com") is elements[0]


def test_signin_identity_truncated_observation_unknown():
    from friday.signin.core import identity_matches

    class Obs:
        title = ""
        text = "alice@example.com"
        elements = []
        truncated = True

    assert identity_matches(Obs(), "bob@example.com") is None
    assert identity_matches(Obs(), "alice@example.com") is True
    Obs.truncated = False
    assert identity_matches(Obs(), "bob@example.com") is False
