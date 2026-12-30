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

# Run7 real envelope shape: element rows carry ref_id, the
# snapshot data carries window_id/complete, windows come
# from list-windows.  The drill false-failed this shape
# (ref_count 0 / NO_REFS) before cluster C.
REAL_SNAPSHOT = {
    "window_id": "w-1", "complete": True,
    "elements": [
        {"ref_id": "@sabc123:e1", "role": "button",
         "name": "Secret Window Title",
         "native_id": "btn-1", "description": "go"},
        {"ref_id": "@sabc123:e2", "role": "textbox",
         "name": "Search", "native_id": "box-1"}]}
WINDOWS = [{"id": "w-1", "title": "Secret Window Title",
            "app_name": "app.exe", "is_focused": True,
            "accessible": True}]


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
                  drill=(0, None), windows=WINDOWS,
                  snapshot_by_window=None, drill_by_ref=None):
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
        if args == ["list-windows"]:
            if isinstance(windows, tuple):
                return windows
            return 0, _env_ok(windows)
        if args[:1] == ["snapshot"] and "--root" in args:
            root = args[args.index("--root") + 1]
            if root == "@e8":
                return bare
            if root.rsplit(":e", 1)[-1] in (
                    "999999", "999998", "999997",
                    "999996", "999995"):
                return stale
            if drill_by_ref and root in drill_by_ref:
                return drill_by_ref[root]
            return drill
        if args[:1] == ["snapshot"]:
            if snapshot_by_window is not None:
                key = ""
                for flag in ("--window-id", "--app"):
                    if flag in args:
                        key = args[args.index(flag) + 1]
                if key in snapshot_by_window:
                    outcome = snapshot_by_window[key]
                    if isinstance(outcome, tuple):
                        return outcome
                    return 0, _env_ok(outcome)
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


def windows_result(runner, which=None, environ=None,
                   **kwargs):
    which = which or (
        lambda name: "/fake/agent-desktop"
        if name == "agent-desktop" else None)
    with builtin_ok():
        return MOD.build_result(
            "win32", runner=runner, which=which,
            environ={} if environ is None else environ,
            **kwargs)


def test_linux_never_false_green_and_never_invokes():
    runner = FakeRunner(agent_handler())
    result = MOD.build_result(
        "linux", runner=runner,
        which=lambda name: "/fake/agent-desktop",
        environ={})
    assert result["substrate_status"] == "not_windows"
    assert result["trial_ok"] is False
    assert result["desktop_verdict_ok"] is False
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
        # No ref drill was attempted on refused refs: only
        # the stale probe (inside the observed snapshot id
        # when one was parseable) and the bare probe.
        roots = [call[call.index("--root") + 1]
                 for call in runner.calls if "--root" in call]
        assert len(roots) == 2 and roots[1] == "@e8"
        assert roots[0].endswith(":e999999")
        claimed = {row["ref"]
                   for row in snapshot["elements"]}
        assert not claimed.intersection(roots)


def test_twin_identity_cli_ambiguous_refusal_not_green():
    # Twin rows: the read-only drill is attempted (the CLI
    # identity may resolve one), the CLI refuses both as
    # AMBIGUOUS_TARGET, and that honest refusal is recorded
    # -- but a drill that never succeeds is not a pass.
    twins = {"elements": [
        {"ref_id": "@sabc123:e1", "role": "button",
         "name": "Delete"},
        {"ref_id": "@sabc123:e2", "role": "button",
         "name": "Delete"}]}
    runner = FakeRunner(agent_handler(
        snapshot=twins,
        drill=(1, _env_err("AMBIGUOUS_TARGET"))))
    result = windows_result(runner)
    assert result["cli"]["snapshot_ok"] is True
    assert result["cli"]["ref_read_ok"] is False
    assert result["cli"]["ref_read_code"] == \
        "AMBIGUOUS_TARGET"
    assert result["cli"]["ambiguous_refused"] is True
    assert result["cli"]["drill_attempts"] == 2
    assert result["trial_ok"] is False
    assert "Delete" not in json.dumps(result)


def test_twin_names_cli_can_resolve_do_not_false_fail():
    # Same role/name but distinct native ids: the CLI
    # resolves the drill, so harness twin suspicion must
    # not pre-refuse a working substrate.
    twins = {"elements": [
        {"ref_id": "@sabc123:e1", "role": "button",
         "name": "Delete", "native_id": "del-1"},
        {"ref_id": "@sabc123:e2", "role": "button",
         "name": "Delete", "native_id": "del-2"}]}
    result = windows_result(FakeRunner(
        agent_handler(snapshot=twins)))
    assert result["cli"]["ref_read_ok"] is True
    assert result["cli_ok"] is True
    assert result["trial_ok"] is True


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
    assert result["desktop_verdict_ok"] is True
    assert "0 children" in result["desktop_verdict"]["evidence"]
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
    assert broken["desktop_verdict_ok"] is False
    assert broken["trial_ok"] is False


# --- cluster C (run7): real CLI contract -------------------
# Run7 probe: client lane ok (snapshot 21 elements, 1.4.1),
# drill cli_ok false, snapshot_code NO_REFS, ref_count 0,
# stale SNAPSHOT_NOT_FOUND.  These fakes pin the real shapes
# so the drill cannot false-fail them again, and pin the
# refusals so it cannot false-green either.


def test_run7_real_envelope_window_discovery_passes():
    # No --app/--window-id (the CI invocation): discover an
    # accessible window, snapshot it the proven client way,
    # read ref_id rows, drill --root, probe stale in-snapshot.
    runner = FakeRunner(agent_handler(
        snapshot=REAL_SNAPSHOT,
        windows={"windows": WINDOWS},
        stale=(1, _env_err("SNAPSHOT_NOT_FOUND")),
        bare=(1, _env_err("SNAPSHOT_NOT_FOUND"))))
    result = windows_result(
        runner,
        environ={"JARVIS_REQUIRE_AGENT_DESKTOP": "1"})
    assert result["substrate_status"] == "windows_cli_ok"
    assert result["cli_ok"] is True
    assert result["cli"]["ref_count"] == 2
    assert result["cli"]["windows_seen"] == 1
    assert result["cli"]["windows_tried"] == 1
    assert result["cli"]["snapshot_complete"] is True
    assert result["cli"]["stale_code"] == \
        "SNAPSHOT_NOT_FOUND"
    assert result["cli"]["stale_refused"] is True
    assert result["cli"]["bare_ref_refused"] is True
    assert result["agent_desktop"]["ok"] is True
    assert result["agent_desktop"]["snapshot_elements"] == 2
    assert result["agent_desktop"]["version"] == "1.4.1"
    assert "Secret Window Title" not in json.dumps(result)
    snapshots = [call[1:] for call in runner.calls
                 if call[1:2] == ["snapshot"]]
    assert snapshots, runner.calls
    for args in snapshots:
        # Proven arg order, always targeted: never a bare
        # snapshot the CLI must guess a window for.
        assert args[:3] == ["snapshot", "-i", "--compact"]
        assert any(flag in args for flag in
                   ("--window-id", "--app", "--root"))
    roots = [args[args.index("--root") + 1]
             for args in snapshots if "--root" in args]
    assert "@sabc123:e1" in roots  # the drill itself
    assert "@sabc123:e999999" in roots  # in-snapshot stale
    assert "@e8" in roots  # bare probe
    flat = [arg for call in runner.calls for arg in call]
    for forbidden in ("click", "type", "key", "--headed",
                      "set-value", "toggle"):
        assert forbidden not in flat


def test_extract_refs_real_and_legacy_shapes():
    real = {"tree": {"children": [
        {"ref_id": "@s1:e1", "role": "button",
         "name": "Go", "children": [
             {"ref_id": "@s1:e2", "type": "textbox",
              "label": "Search"}]}]}}
    refs, identities, truncated = MOD.extract_refs(
        real, "agent-desktop")
    assert refs == ["@s1:e1", "@s1:e2"] or \
        sorted(refs) == ["@s1:e1", "@s1:e2"]
    assert not truncated and len(identities) == 2
    both_same = {"elements": [
        {"ref_id": "@s1:e1", "ref": "@s1:e1"}]}
    refs, _i, _t = MOD.extract_refs(both_same,
                                    "agent-desktop")
    assert refs == ["@s1:e1"]
    both_differ = {"elements": [
        {"ref_id": "@s1:e1", "ref": "@s1:e2"}]}
    refs, _i, _t = MOD.extract_refs(both_differ,
                                    "agent-desktop")
    # One row claiming two refs is a contradiction the
    # validation fence must refuse, not two elements.
    from friday.human.executor_core import (
        validate_snapshot_refs)
    assert validate_snapshot_refs(refs) == (
        None, "AMBIGUOUS_TARGET")
    deep = {"ref_id": "@s1:e1", "role": "button"}
    for _ in range(20):  # past the old depth-16 cap
        deep = {"children": [deep]}
    refs, _i, truncated = MOD.extract_refs(
        deep, "agent-desktop")
    assert refs == ["@s1:e1"] and not truncated
    cua = {"elements": [{"element_token": "snap1:1",
                         "ref_id": "@s1:e9"}]}
    refs, _i, _t = MOD.extract_refs(cua, "cua-driver")
    assert refs == ["snap1:1"]


def test_empty_first_window_routes_to_next_window():
    windows = [
        {"id": "w-empty", "is_focused": True,
         "accessible": True},
        {"id": "w-1", "accessible": True}]
    runner = FakeRunner(agent_handler(
        snapshot=REAL_SNAPSHOT, windows=windows,
        snapshot_by_window={
            "w-empty": {"window_id": "w-empty",
                        "elements": []},
            "w-1": REAL_SNAPSHOT}))
    result = windows_result(runner)
    assert result["cli"]["windows_tried"] == 2
    assert result["cli"]["ref_count"] == 2
    assert result["cli_ok"] is True
    assert result["agent_desktop"]["ok"] is True
    assert result["trial_ok"] is True


def test_focused_window_is_tried_first():
    windows = [{"id": "w-1", "accessible": True},
               {"id": "w-2", "is_focused": True,
                "accessible": True},
               {"id": "w-3", "accessible": False}]
    runner = FakeRunner(agent_handler(
        snapshot=REAL_SNAPSHOT, windows=windows))
    result = windows_result(runner)
    assert result["cli_ok"] is True
    assert result["cli"]["windows_seen"] == 2
    first_snapshot = next(
        call for call in runner.calls
        if call[1:2] == ["snapshot"]
        and "--window-id" in call)
    assert first_snapshot[
        first_snapshot.index("--window-id") + 1] == "w-2"


def test_ambiguous_first_ref_tries_next_ref():
    runner = FakeRunner(agent_handler(
        snapshot=REAL_SNAPSHOT,
        drill_by_ref={
            "@sabc123:e1": (1, _env_err(
                "AMBIGUOUS_TARGET"))}))
    result = windows_result(runner)
    assert result["cli"]["drill_attempts"] == 2
    assert result["cli"]["ref_read_ok"] is True
    assert result["cli"]["ambiguous_refused"] is True
    assert result["trial_ok"] is True


def test_twin_only_window_routes_to_next_window():
    twins = {"window_id": "w-twins", "elements": [
        {"ref_id": "@stwin:e1", "role": "button",
         "name": "Delete"},
        {"ref_id": "@stwin:e2", "role": "button",
         "name": "Delete"}]}
    windows = [{"id": "w-twins", "is_focused": True,
                "accessible": True},
               {"id": "w-1", "accessible": True}]
    runner = FakeRunner(agent_handler(
        snapshot=REAL_SNAPSHOT, windows=windows,
        snapshot_by_window={"w-twins": twins,
                            "w-1": REAL_SNAPSHOT},
        drill_by_ref={
            "@stwin:e1": (1, _env_err("AMBIGUOUS_TARGET")),
            "@stwin:e2": (1, _env_err("AMBIGUOUS_TARGET"))}))
    result = windows_result(runner)
    assert result["cli"]["windows_tried"] == 2
    assert result["cli"]["ref_read_ok"] is True
    assert result["cli_ok"] is True
    assert result["trial_ok"] is True


def test_corrupt_refs_do_not_window_shop():
    duplicate = {"elements": [
        {"ref_id": "@sdup:e1"}, {"ref_id": "@sdup:e1"}]}
    windows = [{"id": "w-dup", "is_focused": True,
                "accessible": True},
               {"id": "w-1", "accessible": True}]
    runner = FakeRunner(agent_handler(
        snapshot=REAL_SNAPSHOT, windows=windows,
        snapshot_by_window={"w-dup": duplicate,
                            "w-1": REAL_SNAPSHOT}))
    result = windows_result(runner)
    assert result["cli"]["windows_tried"] == 1
    assert result["cli"]["snapshot_code"] == \
        "AMBIGUOUS_TARGET"
    assert result["trial_ok"] is False


def test_drill_attempts_are_bounded():
    many = {"elements": [
        {"ref_id": f"@smany:e{i}", "role": "button",
         "name": f"B{i}"} for i in range(1, 21)]}
    runner = FakeRunner(agent_handler(
        snapshot=many,
        drill=(1, _env_err("AMBIGUOUS_TARGET"))))
    result = windows_result(runner)
    assert result["cli"]["drill_attempts"] == \
        MOD.MAX_DRILL_ATTEMPTS
    assert result["cli"]["ref_read_ok"] is False
    assert result["trial_ok"] is False


def test_stale_and_bare_generic_failures_do_not_count():
    for kwargs in (
            {"stale": (1, _env_err("ACTION_FAILED"))},
            {"stale": (1, _env_err("WINDOW_NOT_FOUND"))},
            {"bare": (1, _env_err("ACTION_FAILED"))},
            {"bare": (1, _env_err("AMBIGUOUS_TARGET"))}):
        result = windows_result(FakeRunner(agent_handler(
            snapshot=REAL_SNAPSHOT, **kwargs)))
        assert result["cli"]["stale_refused"] is False, kwargs
        assert result["trial_ok"] is False, kwargs
    # The codes the real CLI actually uses do count.
    for stale_code in ("STALE_REF", "SNAPSHOT_NOT_FOUND"):
        for bare_code in ("INVALID_ARGS", "STALE_REF",
                          "SNAPSHOT_NOT_FOUND"):
            result = windows_result(FakeRunner(agent_handler(
                snapshot=REAL_SNAPSHOT,
                stale=(1, _env_err(stale_code)),
                bare=(1, _env_err(bare_code)))))
            assert result["cli"]["stale_refused"] is True, \
                (stale_code, bare_code)
            assert result["trial_ok"] is True


def test_wrong_version_is_not_the_pinned_substrate():
    runner = FakeRunner(agent_handler(
        snapshot=REAL_SNAPSHOT,
        version=(0, _env_ok({"version": "1.4.0"}))))
    result = windows_result(runner)
    assert result["cli"]["version"] == "1.4.0"
    assert result["cli"]["version_ok"] is False
    assert result["cli"]["snapshot_code"] == \
        "VERSION_MISMATCH"
    assert result["agent_desktop"]["ok"] is False
    assert result["trial_ok"] is False
    assert all(call[1:2] != ["snapshot"]
               for call in runner.calls)


def test_require_env_forces_agent_desktop_specifically():
    # Cua present, agent-desktop absent, required: the
    # report names agent-desktop unavailable and fails --
    # no Cua/builtin substitution, no Cua invocation.
    runner = FakeRunner(agent_handler(
        snapshot=REAL_SNAPSHOT))
    result = windows_result(
        runner,
        which=lambda name: "/fake/cua-driver"
        if name == "cua-driver" else None,
        environ={"JARVIS_REQUIRE_AGENT_DESKTOP": "1"})
    assert result["require_agent_desktop"] is True
    assert result["cli"]["name"] == "agent-desktop"
    assert result["cli"]["discovered"] is False
    assert result["cli_ok"] is False
    assert result["substrate_status"] == "windows_failed"
    assert result["trial_ok"] is False
    assert runner.calls == []
    # --cli none under require fails even though the client
    # lane itself is healthy.
    result = windows_result(
        FakeRunner(agent_handler(snapshot=REAL_SNAPSHOT)),
        cli_choice="none",
        environ={"JARVIS_REQUIRE_AGENT_DESKTOP": "1"})
    assert result["agent_desktop"]["ok"] is True
    assert result["cli_status"] == "disabled"
    assert result["trial_ok"] is False


def test_require_env_needs_client_lane_snapshot():
    # Drill by --app passes, but list-windows finds no
    # accessible window: status alone is not a proof, so
    # the required lane fails while the unrequired trial
    # still reports the drill honestly.
    handler = agent_handler(snapshot=REAL_SNAPSHOT,
                            windows=[])
    result = windows_result(FakeRunner(handler),
                            app="Explorer")
    assert result["cli_ok"] is True
    assert result["agent_desktop"]["ok"] is False
    required = windows_result(
        FakeRunner(handler), app="Explorer",
        environ={"JARVIS_REQUIRE_AGENT_DESKTOP": "1"})
    assert required["cli_ok"] is True
    assert required["trial_ok"] is False
    assert required["substrate_status"] == "windows_failed"


def test_no_accessible_window_is_honest_failure():
    for windows in ([], [{"id": "w-1",
                           "accessible": False}],
                    (1, _env_err("ACTION_FAILED"))):
        result = windows_result(FakeRunner(agent_handler(
            snapshot=REAL_SNAPSHOT, windows=windows)))
        assert result["cli"]["snapshot_ok"] is False
        assert result["cli"]["snapshot_code"] in (
            "WINDOW_NOT_FOUND", "ACTION_FAILED")
        assert result["trial_ok"] is False


def test_window_id_wins_over_app_like_client_lane():
    runner = FakeRunner(agent_handler(
        snapshot=REAL_SNAPSHOT,
        snapshot_by_window={"w-9": REAL_SNAPSHOT}))
    result = windows_result(runner, app="Explorer",
                            window_id="w-9")
    assert result["cli_ok"] is True
    drill_snapshots = [
        call for call in runner.calls
        if call[1:2] == ["snapshot"]
        and "--window-id" in call
        and call[call.index("--window-id") + 1] == "w-9"]
    assert drill_snapshots
    assert all("--app" not in call
               for call in runner.calls)


def test_incomplete_snapshot_recorded_not_false_failed():
    snapshot = dict(REAL_SNAPSHOT, complete=False)
    result = windows_result(FakeRunner(
        agent_handler(snapshot=snapshot)))
    assert result["cli"]["snapshot_complete"] is False
    assert result["cli_ok"] is True
    assert result["trial_ok"] is True


def test_bin_env_binary_is_the_trialled_binary(tmp_path):
    exe = tmp_path / "agent-desktop.exe"
    exe.write_bytes(b"x")
    runner = FakeRunner(agent_handler(
        snapshot=REAL_SNAPSHOT))
    result = windows_result(
        runner, which=lambda name: None,
        environ={"JARVIS_AGENT_DESKTOP_BIN": str(exe),
                 "JARVIS_REQUIRE_AGENT_DESKTOP": "1"})
    assert result["cli_discovery"]["agent-desktop"] is True
    assert result["cli"]["exe"] == "agent-desktop.exe"
    assert result["agent_desktop"]["binary"] == \
        "agent-desktop.exe"
    assert result["trial_ok"] is True
    assert all(call[0] == str(exe) for call in runner.calls)


def test_vanished_first_window_routes_in_both_lanes():
    windows = [
        {"id": "w-gone", "is_focused": True,
         "accessible": True},
        {"id": "w-1", "accessible": True}]
    runner = FakeRunner(agent_handler(
        snapshot=REAL_SNAPSHOT, windows=windows,
        snapshot_by_window={
            "w-gone": (1, _env_err("WINDOW_NOT_FOUND")),
            "w-1": REAL_SNAPSHOT}))
    result = windows_result(
        runner,
        environ={"JARVIS_REQUIRE_AGENT_DESKTOP": "1"})
    assert result["cli"]["windows_tried"] == 2
    assert result["agent_desktop"]["ok"] is True
    assert result["agent_desktop"]["snapshot_error"] == \
        "WINDOW_NOT_FOUND"
    assert result["trial_ok"] is True
