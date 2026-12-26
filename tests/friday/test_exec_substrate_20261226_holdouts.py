"""exec-substrate-20261226 holdouts: substrate trial honesty.

Fakes only -- no CLI is downloaded, installed or clicked.
Unseen combinations: fabricated verdicts, truthy checks,
contradictory envelopes, duplicate/twin/mixed/bare refs,
a CLI that accepts a stale ref, timeouts, oversized output,
env-override pointing at another program, Cua prep that
must not claim a pass, and Linux never false-greening.
"""
import importlib.util
import json
import subprocess
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]


def _module():
    spec = importlib.util.spec_from_file_location(
        "windows_substrate_trial",
        ROOT / "scripts" / "windows_substrate_trial.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MOD = _module()


def _env_ok(data=None):
    return json.dumps({"ok": True, "data": data or {}})


def _env_err(code):
    return json.dumps(
        {"ok": False, "error": {"code": code}})


SNAPSHOT = {"elements": [
    {"ref": "@sabc123:e1", "role": "button",
     "name": "Secret Window Title"},
    {"ref": "@sabc123:e2", "role": "textbox",
     "name": "Search"}]}


class FakeRunner:
    """argv-dispatch fake; records every invocation."""

    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def __call__(self, argv, **kwargs):
        assert kwargs.get("shell") is False
        assert kwargs.get("timeout", 0) > 0
        self.calls.append(list(argv))
        outcome = self.handler(list(argv))
        if isinstance(outcome, Exception):
            raise outcome
        returncode, stdout = outcome
        return SimpleNamespace(
            returncode=returncode, stdout=stdout, stderr="")


def agent_handler(snapshot=SNAPSHOT, stale=(1, None),
                  bare=(1, None), version=(0, None),
                  drill=(0, None)):
    stale = stale if stale[1] is not None else (
        stale[0], _env_err("STALE_REF"))
    bare = bare if bare[1] is not None else (
        bare[0], _env_err("INVALID_ARGS"))
    version = version if version[1] is not None else (
        version[0], _env_ok({"version": "1.4.1"}))
    drill = drill if drill[1] is not None else (
        drill[0], _env_ok({"elements": []}))

    def handle(argv):
        args = argv[1:]
        if args == ["version"]:
            return version
        if args == ["status"]:
            return 0, _env_ok({"platform": "windows"})
        if args[:1] == ["snapshot"] and "--root" in args:
            root = args[args.index("--root") + 1]
            if root == "@s000000000000:e999999":
                return stale
            if root == "@e8":
                return bare
            return drill
        if args[:1] == ["snapshot"]:
            if isinstance(snapshot, tuple):
                return snapshot
            return 0, _env_ok(snapshot)
        raise AssertionError(f"unexpected argv {argv}")
    return handle


@contextmanager
def builtin_ok(children=3):
    original = MOD._builtin_lane
    MOD._builtin_lane = lambda platform: {
        "substrate": {
            "uiautomation": {"imported": True},
            "pywinauto": {"imported": True}},
        "desktop_children": children}
    try:
        yield
    finally:
        MOD._builtin_lane = original


def windows_result(runner, which=None, **kwargs):
    which = which or (
        lambda name: "/fake/agent-desktop"
        if name == "agent-desktop" else None)
    with builtin_ok():
        return MOD.build_result(
            "win32", runner=runner, which=which,
            environ={}, **kwargs)


def test_linux_never_false_green_and_never_invokes():
    runner = FakeRunner(agent_handler())
    result = MOD.build_result(
        "linux", runner=runner,
        which=lambda name: "/fake/agent-desktop",
        environ={})
    assert result["substrate_status"] == "not_windows"
    assert result["trial_ok"] is False
    assert result["verdict_ok"] is False
    assert result["cli"]["discovered"] is False
    assert runner.calls == []
    assert MOD.main([], platform="linux", runner=runner,
                    environ={}) == MOD.EXIT_NOT_WINDOWS
    assert runner.calls == []


def test_windows_agent_desktop_full_readonly_trial_passes():
    runner = FakeRunner(agent_handler())
    result = windows_result(runner, app="Explorer",
                            require_cli=True)
    assert result["substrate_status"] == "windows_cli_ok"
    assert result["cli_ok"] is True
    assert result["cli"]["version"] == "1.4.1"
    assert result["cli"]["ref_count"] == 2
    assert result["cli"]["stale_refused"] is True
    assert result["cli"]["ambiguous_refused"] is True
    # Privacy: element names never reach the report.
    assert "Secret Window Title" not in json.dumps(result)
    # Safety: no actuation verbs, no headed/physical input.
    flat = [arg for call in runner.calls for arg in call]
    for forbidden in ("click", "type", "key", "--headed",
                      "set-value", "toggle"):
        assert forbidden not in flat


def test_windows_cli_absent_is_unavailable_not_pass():
    runner = FakeRunner(agent_handler())
    result = windows_result(runner, which=lambda name: None)
    assert result["substrate_status"] == \
        "windows_ok_cli_unavailable"
    assert result["cli_status"] == "unavailable"
    assert result["cli_ok"] is False
    assert result["trial_ok"] is True  # builtin lane only
    assert runner.calls == []
    required = windows_result(
        runner, which=lambda name: None, require_cli=True)
    assert required["trial_ok"] is False


def test_present_but_broken_cli_fails_whole_trial():
    for handler in (
            agent_handler(version=(1, _env_ok(
                {"version": "1.4.1"}))),
            agent_handler(snapshot=(0, "not json")),
            agent_handler(snapshot={"elements": []}),
            agent_handler(drill=(1, _env_err("STALE_REF")))):
        result = windows_result(FakeRunner(handler))
        assert result["trial_ok"] is False, result
        assert result["substrate_status"] == "windows_failed"
        assert result["cli_ok"] is False


def test_cli_accepting_stale_or_bare_ref_fails():
    accepted = (0, _env_ok({"elements": []}))
    for kwargs in ({"stale": accepted}, {"bare": accepted},
                   {"stale": (1, _env_err("INVALID_ARGS"))}):
        result = windows_result(
            FakeRunner(agent_handler(**kwargs)))
        assert result["cli"]["stale_refused"] is False
        assert result["trial_ok"] is False


def test_duplicate_mixed_and_bare_snapshot_refs_refuse():
    cases = [
        ({"elements": [
            {"ref": "@sabc123:e1"}, {"ref": "@sabc123:e1"}]},
         "AMBIGUOUS_TARGET"),
        ({"elements": [
            {"ref": "@sabc123:e1"}, {"ref": "@sxyz999:e2"}]},
         "STALE_REF"),
        ({"elements": [{"ref": "@e1"}]}, "STALE_REF"),
        ({"elements": [{"ref": "@sabc123:e1;rm"}]},
         "STALE_REF"),
        ({"elements": [{"ref": "@sabc123:e1 $(x)"}]},
         "STALE_REF"),
    ]
    for snapshot, code in cases:
        runner = FakeRunner(agent_handler(snapshot=snapshot))
        result = windows_result(runner)
        assert result["cli"]["snapshot_ok"] is False
        assert result["cli"]["snapshot_code"] == code
        assert result["trial_ok"] is False
        # No ref drill was attempted on refused refs.
        roots = [call[call.index("--root") + 1]
                 for call in runner.calls if "--root" in call]
        assert roots == ["@s000000000000:e999999", "@e8"]


def test_twin_identity_refuses_ref_drill():
    twins = {"elements": [
        {"ref": "@sabc123:e1", "role": "button",
         "name": "Delete"},
        {"ref": "@sabc123:e2", "role": "button",
         "name": "Delete"}]}
    runner = FakeRunner(agent_handler(snapshot=twins))
    result = windows_result(runner)
    assert result["cli"]["ref_read_ok"] is False
    assert result["cli"]["ref_read_code"] == \
        "AMBIGUOUS_TARGET"
    assert result["cli"]["ambiguous_refused"] is True
    assert result["trial_ok"] is False
    assert "Delete" not in json.dumps(result)


def test_ambiguous_snapshot_is_refusal_not_pass():
    runner = FakeRunner(agent_handler(
        snapshot=(1, _env_err("AMBIGUOUS_TARGET"))))
    result = windows_result(runner)
    assert result["cli"]["snapshot_ok"] is False
    assert result["cli"]["ambiguous_refused"] is True
    assert result["trial_ok"] is False


def test_timeout_and_oversized_output_fail_closed():
    def timeout_handler(argv):
        if argv[1:] == ["version"]:
            return subprocess.TimeoutExpired(argv, 15)
        return agent_handler()(argv)
    result = windows_result(FakeRunner(timeout_handler))
    assert result["cli"]["version_ok"] is False
    assert result["trial_ok"] is False
    huge = agent_handler(version=(
        0, "x" * (MOD.MAX_OUTPUT_CHARS + 1)))
    result = windows_result(FakeRunner(huge))
    assert result["cli"]["version"] == ""
    assert result["trial_ok"] is False


def test_assess_strict_types_never_truthy_green():
    base = {"plan_ok": True, "verdict_ok": True,
            "substrate": {
                "uiautomation": {"imported": True},
                "pywinauto": {"imported": True}},
            "desktop_children": 3}
    for poison in (
            {"plan_ok": "yes"}, {"verdict_ok": 1},
            {"desktop_children": True},
            {"desktop_children": "3"},
            {"desktop_children": -1},
            {"substrate": {
                "uiautomation": {"imported": 1},
                "pywinauto": {"imported": True}}},
            {"desktop_error": "OSError"}):
        result = dict(base, **poison)
        assert MOD.assess(result, "win32") is False, poison
    assert MOD.assess(dict(base), "win32") is True
    assert MOD.assess(dict(base), "win32",
                      require_cli=True) is False
    assert MOD.assess("not a dict", "win32") is False


def test_envelope_classifier_contradictions():
    from friday.human.executor_core import (
        classify_substrate_envelope)
    assert classify_substrate_envelope(
        {"ok": True, "data": {}}, 0) == (True, "")
    for payload, rc in (
            ({"ok": True}, 1),
            ({"ok": True, "error": {"code": "X"}}, 0),
            ({"ok": "true"}, 0),
            ({"data": {}}, 0),
            (["ok"], 0),
            ({"ok": True}, True),
            ({"ok": False, "error": {"code": "stale ref"}}, 1),
            ({"ok": False}, 1)):
        ok, _code = classify_substrate_envelope(payload, rc)
        assert ok is False, (payload, rc)
    assert classify_substrate_envelope(
        {"ok": False, "error": {"code": "STALE_REF"}},
        1) == (False, "STALE_REF")


def test_env_override_must_name_the_expected_binary():
    found = MOD.discover(
        which=lambda name: "/path/agent-desktop",
        environ={"JARVIS_AGENT_DESKTOP_PATH":
                 "/tmp/evil.exe"})
    assert found["agent-desktop"] is None
    found = MOD.discover(
        which=lambda name: None,
        environ={"JARVIS_AGENT_DESKTOP_PATH":
                 "C:/tools/agent-desktop.exe"})
    assert found["agent-desktop"] == \
        "C:/tools/agent-desktop.exe"


def test_cua_prep_never_claims_pass_without_ref_verb():
    def handle(argv):
        args = argv[1:]
        if args == ["--version"]:
            return 0, "cua-driver 0.23.2"
        if args == ["list-tools"]:
            return 0, "get_window_state click"
        if args[:1] == ["describe"]:
            return 0, '{"schema": {}}'
        if args[:1] == ["get_window_state"]:
            payload = json.loads(args[1])
            assert payload["include_screenshot"] is False
            return 0, json.dumps({"elements": [
                {"element_token": "snap1:1",
                 "role": "button", "name": "OK"}]})
        raise AssertionError(argv)
    runner = FakeRunner(handle)
    result = windows_result(
        runner,
        which=lambda name: "/fake/cua-driver"
        if name == "cua-driver" else None,
        cli_choice="cua-driver", pid=4242, window_id="99")
    assert result["cli"]["version"] == "0.23.2"
    assert result["cli"]["snapshot_ok"] is True
    assert result["cli"]["ref_read_ok"] is False
    assert result["cli_ok"] is False
    assert result["trial_ok"] is False
    # "click" is only ever described, never invoked.
    assert all(call[1] != "click" for call in runner.calls)


def test_cua_without_target_is_incomplete_not_green():
    cli = MOD.trial_cua_driver(
        "/fake/cua-driver",
        FakeRunner(lambda argv: (
            (0, "cua-driver 0.23.2") if argv[1] == "--version"
            else (0, "get_window_state"))),
        timeout=5)
    assert cli["snapshot_code"] == "TARGET_NOT_CONFIGURED"
    assert cli["snapshot_ok"] is False


def test_verdict_evidence_tied_to_real_snapshot():
    with builtin_ok(children=0):
        result = MOD.build_result(
            "win32", runner=FakeRunner(agent_handler()),
            which=lambda name: None, environ={})
    assert result["verdict_ok"] is True
    assert "0 children" in result["verdict"]["evidence"]
    original = MOD._builtin_lane
    MOD._builtin_lane = lambda platform: {
        "substrate": {
            "uiautomation": {"imported": True},
            "pywinauto": {"imported": True}},
        "desktop_error": "OSError"}
    try:
        broken = MOD.build_result(
            "win32", runner=FakeRunner(agent_handler()),
            which=lambda name: None, environ={})
    finally:
        MOD._builtin_lane = original
    assert broken["verdict_ok"] is False
    assert broken["trial_ok"] is False
