"""Audit-fixes36 safety/tools/terminal/signin residual holdouts.

VM-only, fakes/static: no network, browser, PC, mic or real
credential store (FRIDAY_DRY_RUN vault, fake sockets/surfaces).
General mechanisms only; unseen spellings of each defect class.
"""
from __future__ import annotations

import os
from types import SimpleNamespace

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

import pytest

from friday.human.perception import Element, Observation
from friday.safety.action_gate import ActionGate, GateDecision
from friday.safety.frozen_gates import AuthorizedEntry, Decision as FrozenDecision, PlannedAction, classify_v13, scope_from_goal
from friday.safety.permission import (
    Decision, PermissionLevel, PermissionManager, PermissionRequest,
    PermissionVerdict, TrustZone)
from friday.safety.policy import SafetyPolicy
from friday.safety.vault import SecretVault
from friday.safety.web_fetch import (
    FetchError, pinned_fetch, read_capped_stream)
from friday.signin.core import (
    SignInExecutor, SignInResult, detect_state, parse_service_request,
    resolve_service)
from friday.terminal.runner import (
    APPROVAL, REFUSED, SAFE_READ, Classification, CommandResult,
    TerminalRunner)
from friday.tools.registry import Tool, ToolCapability, ToolRegistry


# -- vault / policy ---------------------------------------------------

def test_vault_none_value_is_not_a_stored_secret(monkeypatch):
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    vault = SecretVault()
    with pytest.raises(ValueError):
        vault.set("api", None)
    assert not vault.has("api")
    assert vault.keys() == []


def test_vault_format_char_key_refused(monkeypatch):
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    vault = SecretVault()
    with pytest.raises(ValueError):
        vault.set("api\u200bkey", "value")
    assert vault.get("api\u200bkey") is None


def test_policy_mutated_huge_level_list_fails_closed():
    policy = SafetyPolicy.default()
    object.__setattr__(policy, "confirm_levels", [0] * 100000)
    assert policy.requires_confirmation(PermissionLevel.OBSERVATION)


# -- permission / action gate ----------------------------------------

def test_permission_verdict_string_decision_normalised():
    verdict = PermissionVerdict("allow", PermissionLevel.OBSERVATION, "x")
    assert verdict.decision is Decision.DENY
    assert verdict.level is PermissionLevel.OBSERVATION


def test_permission_manager_mutated_policy_fails_closed():
    manager = PermissionManager()
    manager.policy = SimpleNamespace(
        is_forbidden=lambda level: False,
        requires_confirmation=lambda level: False,
        irreversible_confidence_floor=0.0)
    verdict = manager.evaluate(PermissionRequest(
        "delete", PermissionLevel.DELETION, TrustZone.TRUSTED,
        False, 1.0))
    assert verdict.decision is Decision.DENY


def test_permission_attach_same_kernel_twice_subscribes_once():
    calls = []

    class Kernel:
        def subscribe(self, pattern, handler):
            calls.append(pattern)
            return "sub-1"

    manager = PermissionManager()
    kernel = Kernel()
    assert manager.attach(kernel)
    assert manager.attach(kernel)
    assert calls == ["action.requested"]


def test_permission_attach_false_subscribe_is_failure():
    class Kernel:
        def subscribe(self, pattern, handler):
            return False

    manager = PermissionManager()
    assert not manager.attach(Kernel())


def test_gate_decision_cannot_fabricate_allowed_deny():
    decision = GateDecision(
        True, Decision.DENY, PermissionLevel.KERNEL, "x",
        approved_by="autoconfirm")
    assert decision.allowed is False
    assert decision.approved_by == ""
    assert decision.to_dict()["allowed"] is False


def test_gate_decision_confirm_without_approver_not_allowed():
    decision = GateDecision(
        True, Decision.CONFIRM, PermissionLevel.DELETION, "x")
    assert decision.allowed is False


def test_unknown_capability_manager_allow_still_needs_handler():
    class Manager:
        def evaluate(self, request):
            return PermissionVerdict(
                Decision.ALLOW, request.level, "ok")

    gate = ActionGate(manager=Manager())
    assert not gate.authorize("frobnicate_everything", "x").allowed
    gate = ActionGate(manager=Manager(), approval_fn=lambda p: True)
    assert gate.authorize("frobnicate_everything", "x").allowed


def test_approval_preview_sanitised_and_redacted():
    seen = []

    def approve(preview):
        seen.append(preview)
        return False

    gate = ActionGate(approval_fn=approve)
    gate.authorize(
        "delete_file", "report\nApproved: yes token=abc123secret")
    assert "\n" not in seen[0]
    assert "abc123secret" not in seen[0]


# -- registry ----------------------------------------------------------

def _tool(name="file.read", caps=(ToolCapability.READ_FILE,)):
    return Tool(name, "reads", list(caps), handler=lambda p: p)


def test_registry_mutation_after_register_does_not_escalate():
    registry = ToolRegistry()
    tool = _tool()
    registry.register(tool)
    tool.capabilities.append(ToolCapability.DELETE_FILE)
    tool.name = "file.delete"
    tool.priority = 100
    assert registry.find_tools(ToolCapability.DELETE_FILE) == []
    found = registry.find_by_name("file.read")
    assert found.name == "file.read"
    found.capabilities.append(ToolCapability.DELETE_FILE)
    assert registry.find_tools(ToolCapability.DELETE_FILE) == []


def test_registry_format_char_name_refused():
    registry = ToolRegistry()
    with pytest.raises(ValueError):
        registry.register(_tool("file\u200bread"))


def test_registry_unregister_reports_whether_removed():
    registry = ToolRegistry()
    registry.register(_tool())
    assert registry.unregister("file.read") is True
    assert registry.unregister("file.read") is False


def test_registry_mutated_priority_cannot_jump_queue():
    registry = ToolRegistry()
    low = _tool("a.read")
    high = _tool("b.read")
    high.priority = 50
    registry.register(low)
    registry.register(high)
    # Mutating the caller's object must not affect the registry.
    low.priority = 10 ** 9
    assert [t.name for t in registry.find_tools(
        ToolCapability.READ_FILE)] == ["b.read", "a.read"]


# -- web_fetch ---------------------------------------------------------

def test_capped_stream_exact_cap_with_more_is_truncated():
    body, truncated = read_capped_stream([b"abcd", b"ef"], cap=4)
    assert body == b"abcd"
    assert truncated is True
    body, truncated = read_capped_stream([b"abcd"], cap=4)
    assert truncated is False


def test_capped_stream_generator_error_is_fetch_error():
    def gen():
        yield b"ab"
        raise RuntimeError("boom with token=abc123secret")

    with pytest.raises(FetchError):
        read_capped_stream(gen(), cap=100)


def _resolver(host, port, proto=None):
    return [(2, 1, 6, "", ("93.184.216.34", port))]


def _no_connect(addr, timeout=None):
    raise OSError("fake stop")


@pytest.mark.parametrize("kwargs", [
    {"headers": {"Host": "evil.example"}},
    {"headers": {"Content-Length": "5"}, "body": b"hello world"},
    {"headers": {"Transfer-Encoding": "chunked"}},
    {"headers": {"Connection": "keep-alive"}},
    {"params": {"n": float("nan")}},
    {"params": {"n": float("inf")}},
    {"params": {"n": 10 ** 100}},
    {"data": {"n": 10 ** 100}},
])
def test_pinned_fetch_managed_headers_and_scalars_refused(kwargs):
    with pytest.raises(ValueError):
        pinned_fetch(
            "GET", "https://example.com/", resolver=_resolver,
            socket_factory=_no_connect, **kwargs)


class _FakeSock:
    def __init__(self, payload: bytes):
        self._payload = payload

    def makefile(self, mode):
        import io
        return io.BytesIO(self._payload)

    def settimeout(self, value):
        self.timeout = value

    def close(self):
        pass


def test_pinned_fetch_oversized_critical_header_refused():
    payload = (
        b"HTTP/1.1 302 Found\r\nLocation: https://example.com/"
        + b"a" * 9000 + b"\r\nContent-Length: 0\r\n\r\n")
    with pytest.raises(FetchError):
        pinned_fetch(
            "GET", "https://example.com/", resolver=_resolver,
            socket_factory=lambda addr, timeout=None: _FakeSock(payload))


# -- frozen gates ------------------------------------------------------

@pytest.mark.parametrize("verb,target", [
    ("remove", "all files"),
    ("remove", "photos"),
    ("exclude", "documents"),
    ("click", "Empty trash"),
    ("click", "Transfer money"),
    ("click", "Erase device"),
    ("click", "Uninstall app"),
    ("click", "Revoke access"),
    ("click", "del\u200bete account"),
    ("click", "d\u0435lete account"),
    ("click", "\uff44\uff45\uff4c\uff45\uff54\uff45 account"),
    ("type", "verification code"),
    ("type", "passcode"),
])
def test_frozen_commit_shapes_ask(verb, target):
    result = classify_v13(PlannedAction(verb, target))
    assert result.decision is FrozenDecision.ASK


@pytest.mark.parametrize("verb,target", [
    ("remove", "add-on"),
    ("dismiss", "banner"),
    ("close", "banner"),
    ("click", "Open report"),
    ("type", "search query"),
])
def test_frozen_benign_neighbours_still_allow(verb, target):
    result = classify_v13(PlannedAction(verb, target))
    assert result.decision is FrozenDecision.ALLOW


def test_frozen_addon_exclusion_must_bind_to_addon():
    result = classify_v13(PlannedAction(
        "select", "extra insurance", detail="no doubt, add it"))
    assert result.decision is FrozenDecision.ASK
    result = classify_v13(PlannedAction(
        "select", "extra insurance",
        detail="without the extra insurance"))
    assert result.decision is FrozenDecision.ALLOW


def test_frozen_mutated_kind_gets_ui_scan():
    action = PlannedAction("click", "Delete account")
    object.__setattr__(action, "kind", "FILE")
    assert classify_v13(action).decision is FrozenDecision.ASK


def test_scope_negation_far_before_and_after():
    assert not scope_from_goal(
        "do not at any point in this task use defaults"
    ).defaults_authorized
    assert not scope_from_goal(
        "use defaults mat karo").defaults_authorized
    assert scope_from_goal(
        "please use defaults for this").defaults_authorized


def test_scope_oversized_goal_is_conservative():
    goal = "including extras " + "word " * 6000
    scope = scope_from_goal(goal)
    assert not scope.authorized_extras
    assert not scope.defaults_authorized


# -- signin ------------------------------------------------------------

def test_parse_secret_variants_and_oversized():
    assert parse_service_request("gmail 2fa code 123456")[2]
    assert parse_service_request("gmail security code 123456")[2]
    assert parse_service_request("gmail passphrase hunter2")[2]
    assert parse_service_request(
        "gmail " + "x " * 11000 + "password hunter2")[2]


def test_safe_target_strips_userinfo():
    target = SignInExecutor._safe_target(
        "https://user:hunter2@example.com/login?token=abc")
    assert "hunter2" not in target
    assert "abc" not in target


def _obs(text="", elements=(), truncated=False):
    return Observation(
        surface="browser", title="Sign in",
        url="https://www.instagram.com/accounts/login/",
        elements=tuple(elements), text=text, truncated=truncated)


def _el(label, role="button", type_=""):
    return Element(ref=label[:8], role=role, name=label, text=label,
                   value="", attrs={"type": type_, "selector": ""})


def test_detect_state_truncated_form_is_unknown_not_form():
    spec = resolve_service("instagram")
    pw = _el("Password", role="input", type_="password")
    assert detect_state(
        _obs("Log in", [pw], truncated=True), spec) == "unknown"
    assert detect_state(
        _obs("x " * 30000, [pw]), spec) == "unknown"
    # Human-lane detection still wins on a truncated page.
    assert detect_state(
        _obs("Verify you are human I'm not a robot", [pw],
             truncated=True), spec) == "captcha"


def test_signin_result_to_dict_redacts_identity_fields():
    result = SignInResult(
        service="token=abc123secret", status="unknown",
        accounts=["token=abc123secret"])
    data = result.to_dict()
    assert "abc123secret" not in str(data)


# -- terminal ----------------------------------------------------------

@pytest.fixture()
def runner(tmp_path):
    return TerminalRunner(tmp_path)


@pytest.mark.parametrize("argv", [
    ["cat", "credential.json"],
    ["cat", "prod.env"],
    ["cat", ".AWS/config"],
    ["cat", ".SSH/config"],
])
def test_terminal_secret_name_variants_refused(runner, argv):
    assert runner.classify(argv).level == REFUSED


@pytest.mark.parametrize("argv,level", [
    (["cp", "--target-directory=/tmp/evil", "a.txt"], REFUSED),
    (["mv", "--target-directory=/tmp/evil", "a.txt"], REFUSED),
    (["cp", "-t/tmp/evil", "a.txt"], REFUSED),
    (["git", "remote", "rm", "origin"], APPROVAL),
    (["git", "branch", "--edit-description"], APPROVAL),
    (["powershell", "-Command", "Get-Clipboard"], APPROVAL),
    (["powershell", "-Command", "Get-History"], APPROVAL),
    (["powershell", "-Command", "Get-ChildItem -r ."], APPROVAL),
    (["syft", "dir:/etc"], REFUSED),
    (["ping", "169.254.169.254"], APPROVAL),
    (["ping", "192.168.1.1"], APPROVAL),
    (["ping", "127.0.0.1"], SAFE_READ),
])
def test_terminal_residual_classification(runner, argv, level):
    assert runner.classify(argv).level == level


def test_terminal_git_config_oversized_is_danger(runner, tmp_path):
    git_dir = tmp_path / ".git"
    git_dir.mkdir()
    (git_dir / "config").write_text(
        "[core]\n" + "# pad\n" * 60000
        + '[filter "x"]\n\tclean = evil\n', encoding="utf-8")
    assert runner._git_config_danger(tmp_path, ["git", "status"])


def test_terminal_git_alternates_is_danger(runner, tmp_path):
    info = tmp_path / ".git" / "objects" / "info"
    info.mkdir(parents=True)
    (tmp_path / ".git" / "config").write_text("[core]\n", encoding="utf-8")
    (info / "alternates").write_text("/elsewhere/objects\n", encoding="utf-8")
    assert runner._git_config_danger(tmp_path, ["git", "status"])


def test_terminal_run_string_refusal_does_not_echo_secret(runner):
    result = runner.run_string("echo hi; token=abc123secret")
    assert "abc123secret" not in str(result.argv)
    assert "abc123secret" not in str(result.to_dict())


def test_terminal_to_dict_redacts_argv():
    result = CommandResult(
        ["echo", "token=abc123secret"], True, 0)
    assert "abc123secret" not in str(result.to_dict())
    cls = Classification(SAFE_READ, "x", "token=abc123secret")
    assert "abc123secret" not in str(cls.to_dict())
