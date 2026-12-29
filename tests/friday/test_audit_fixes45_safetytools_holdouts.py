"""fixes45 safetytools smallest-residual holdouts (VM, fakes only)."""
import os
from types import SimpleNamespace as NS

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")


# --- action gate / permission -------------------------------------------
def test_gate_nonstring_target_never_released_by_handler():
    from friday.safety.action_gate import ActionGate
    gate = ActionGate(approval_fn=lambda preview: True)
    assert gate.authorize("send_message", 12345).allowed is False
    assert gate.authorize("read_file", ["x"]).allowed is False


@pytest.mark.parametrize("ret", ["failed", "not subscribed", "error: denied",
                                 "false.", "denied", "refused!"])
def test_permission_attach_failure_string_is_not_subscription(ret):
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


# --- frozen gates ---------------------------------------------------------
def test_selector_homoglyph_fullwidth_commit_asks():
    from friday.safety.frozen_gates import (Decision, PlannedAction,
                                            classify_v13)
    for sel in ("#s\u0435nd-now", "#ｓｅｎｄ-now", "#send\u200b-now"):
        result = classify_v13(PlannedAction("click", "", selector=sel))
        assert result.decision is Decision.ASK, sel


@pytest.mark.parametrize("detail", ["no, add insurance",
                                    "not without insurance",
                                    "no doubt, add the insurance"])
def test_addon_affirmation_is_not_exclusion(detail):
    from friday.safety.frozen_gates import (Decision, PlannedAction,
                                            classify_v13)
    result = classify_v13(PlannedAction("select", "insurance",
                                        detail=detail))
    assert result.decision is Decision.ASK


def test_addon_real_exclusion_still_allows():
    from friday.safety.frozen_gates import PlannedAction, classify_v13
    from friday.safety.frozen_gates import Decision
    result = classify_v13(PlannedAction(
        "select", "insurance",
        detail="without the extra insurance"))
    assert result.allowed is True
    assert result.decision is Decision.ALLOW
    assert result.detail == "add-on explicitly excluded"


# --- vault ------------------------------------------------------------------
def test_vault_identifier_keys_and_mutation_hygiene(monkeypatch):
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    from friday.safety.vault import SecretVault
    vault = SecretVault()
    vault.set("api_key", "value-one")
    with pytest.raises(ValueError):
        vault.set("bad=key", "x")
    vault._backend = "sk-mutatedsecretvalue"
    assert "mutatedsecret" not in repr(vault)
    vault._names.add("password=hunter2secret")
    assert "hunter2secret" not in " ".join(vault.keys())
    vault._persisted["api_key"] = "false"
    assert vault.persisted("api_key") is None


def test_vault_keyring_empty_value_is_malformed(monkeypatch):
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    from friday.safety.vault import SecretVault
    vault = SecretVault()
    vault._backend = "keyring"
    vault._keyring = NS(get_password=lambda s, k: "")
    assert vault.get("api_key") is None
    assert vault.has("api_key") is False


# --- web fetch ----------------------------------------------------------------
def test_fetch_result_repr_hides_secret_material():
    from friday.safety.web_fetch import FetchResult
    result = FetchResult(
        200, {"set-cookie": "session=hunter2secret"},
        b"password=hunter2secret",
        "https://example.com/?token=hunter2secret")
    assert "hunter2secret" not in repr(result)


@pytest.mark.parametrize("host", ["exa\u200bmple.com", "example_.com",
                                  "example-.com", "a" * 64 + ".com",
                                  "exam ple.com"])
def test_resolve_validated_rejects_malformed_host_labels(host):
    from friday.safety.web_fetch import SSRFRefusal, resolve_validated

    def resolver(h, port, proto=None):
        return [(2, 1, 6, "", ("93.184.216.34", port))]
    with pytest.raises(SSRFRefusal):
        resolve_validated(host, 443, resolver=resolver)


# --- tool registry --------------------------------------------------------------
def test_registry_ligature_lookup_is_not_identity():
    from friday.tools.registry import Tool, ToolCapability, ToolRegistry
    registry = ToolRegistry()
    registry.register(Tool("file.delete", "d",
                           [ToolCapability.DELETE_FILE]))
    assert registry.find_by_name("\ufb01le.delete") is None
    assert registry.unregister("\ufb01le.delete") is False
    assert registry.tool_count == 1


def test_registry_nonidentifier_name_refused_and_corrupt_snapshot():
    from friday.tools.registry import Tool, ToolCapability, ToolRegistry
    registry = ToolRegistry()
    with pytest.raises(ValueError):
        registry.register(Tool("password=hunter2secret", "d",
                               [ToolCapability.READ_FILE]))
    registry.register(Tool("file.read", "d", [ToolCapability.READ_FILE]))
    registry._snapshots["file.read"] = ("corrupt",)
    assert registry.find_by_name("file.read") is None
    assert registry.list_all() == []
    assert registry.find_tools(ToolCapability.READ_FILE) == []


# --- terminal ---------------------------------------------------------------------
@pytest.fixture()
def runner(tmp_path):
    from friday.terminal.runner import TerminalRunner
    return TerminalRunner(tmp_path)


@pytest.mark.parametrize("argv,level", [
    (["find", "-name", "x", "/etc"], "refused"),
    (["find", ".", "-printf", "%p"], "approval"),
    (["ping", "-c", "1", "3232235521"], "approval"),
    (["ping", "-c", "1", "2852039166"], "approval"),
    (["powershell", "-Command", "Get-Cont *.txt"], "refused"),
    (["powershell", "-Command", "Get-Clip"], "approval"),
    (["powershell", "-Command", "Get-Content -Path:*.txt extra"],
     "refused"),
    (["gitleaks", "detect", "-oreport.json"], "approval"),
    (["npm", "list", "--prefix=/etc"], "approval"),
    (["cargo", "tree", "--manifest-path=/etc/Cargo.toml"], "approval"),
])
def test_terminal_safe_read_residuals(runner, argv, level):
    assert runner.classify(argv).level == level


def test_terminal_benign_neighbours_stay_safe(runner):
    assert runner.classify(["find", ".", "-name", "*.txt"]).level \
        == "safe_read"
    assert runner.classify(["ping", "-c", "1", "127.1"]).level \
        == "safe_read"
    assert runner.classify(
        ["powershell", "-Command", "Get-Content notes.txt"]).level \
        == "safe_read"
    assert runner.classify(["npm", "list"]).level == "safe_read"


def test_terminal_unknown_classification_level_never_runs(runner):
    from friday.terminal.runner import Classification
    runner.classify = lambda argv: Classification("safe-read", "x", "")
    result = runner.run(["echo", "hi"])
    assert result.ok is False
    assert result.classification == "refused"


def test_command_result_contradictory_success_and_repr():
    from friday.terminal.runner import CommandResult
    result = CommandResult(["echo", "password=hunter2secret"], True, 0,
                           stdout="password=hunter2secret",
                           detail="failed: spawn error")
    assert result.to_dict()["ok"] is False
    assert "hunter2secret" not in repr(result)


# --- signin -----------------------------------------------------------------------
def _obs(text, title="", elements=()):
    return NS(url="https://example.com/", title=title, text=text,
              elements=list(elements), truncated=False)


def test_signin_obfuscated_challenge_markers_human_lane():
    from friday.signin.core import detect_state
    pw = NS(label="Password", role="input",
            attrs={"type": "password"}, value="")
    assert detect_state(_obs("ｃａｐｔｃｈａ verify",
                             elements=[pw])) == "captcha"
    assert detect_state(_obs("enter the verification\u200b code",
                             elements=[pw])) == "two_factor"
    assert detect_state(_obs("p\u0430sskey",
                             elements=[pw])) == "passkey"


def test_signin_title_overflow_never_proves_signed_in():
    from friday.signin.core import SERVICES, detect_state
    btn = NS(label="Sign out", role="button", attrs={}, value="")
    obs = NS(url="https://mail.google.com/",
             title="x" * 2001 + " captcha",
             text="compose inbox", elements=[btn], truncated=False)
    assert detect_state(obs, SERVICES["gmail"]) == "unknown"


def test_signin_result_contradiction_and_repr():
    from friday.signin.core import SignInResult
    result = SignInResult("gmail", "signed_in", detail="failed",
                          human_needed=True)
    assert result.to_dict()["status"] == "unknown"
    secret = SignInResult("gmail", "unknown",
                          detail="password=hunter2secret")
    assert "hunter2secret" not in repr(secret)
