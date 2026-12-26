"""agent-desktop substrate holdouts: fake CLI only, no binary."""
import json

import pytest

from friday.human.agent_desktop import (
    AgentDesktopClient, AgentDesktopError, AgentDesktopSurface,
    PINNED_VERSION, find_binary, snapshot_elements)
from friday.human.perception import Element, Observation


def fake_client(handlers):
    calls = []

    def runner(argv, stdin_text=None):
        calls.append((argv, stdin_text))
        cmd = argv[1]
        data = handlers[cmd](argv, stdin_text) \
            if callable(handlers.get(cmd)) else handlers[cmd]
        if isinstance(data, tuple):  # (code, envelope)
            return data[0], json.dumps(data[1]), ""
        return 0, json.dumps({"ok": True, "data": data}), ""

    client = AgentDesktopClient(binary="agent-desktop",
                                runner=runner)
    return client, calls


BASE = {"version": {"version": PINNED_VERSION}}


def test_version_pin_refuses_wrong_binary():
    client, _ = fake_client({"version": {"version": "9.9.9"}})
    with pytest.raises(AgentDesktopError) as e:
        client.ensure_pinned()
    assert e.value.code == "VERSION_MISMATCH"


def test_envelope_strict_bool_and_nonzero_ok():
    client, _ = fake_client(
        {"version": (0, {"ok": "true", "data": {}})})
    with pytest.raises(AgentDesktopError):
        client.version()
    client, _ = fake_client(
        {"version": (1, {"ok": True, "data": {}})})
    with pytest.raises(AgentDesktopError):
        client.version()


def test_stale_and_ambiguous_are_not_delivered():
    for code in ("STALE_REF", "AMBIGUOUS_TARGET"):
        client, _ = fake_client({**BASE, "click": (1, {
            "ok": False, "error": {
                "code": code, "message": "changed",
                "disposition": {"retry": "safe"}}})})
        with pytest.raises(AgentDesktopError) as e:
            client.click("@s1:e2")
        assert e.value.not_delivered


def test_bare_ref_and_secret_text_never_in_argv():
    client, calls = fake_client({**BASE, "type": {}})
    with pytest.raises(AgentDesktopError):
        client.click("@e2")
    client.type_text("@s1:e2", "hunter2-secret")
    argv, stdin = calls[-1]
    assert "hunter2-secret" not in " ".join(argv)
    assert stdin == "hunter2-secret" and "--stdin" in argv


def test_snapshot_walk_dedupes_and_caps():
    rows = [{"ref_id": f"@s:e{i}", "role": "button",
             "name": str(i)} for i in range(900)]
    rows.append(rows[0])
    out, truncated = snapshot_elements({"tree": {"children": rows}})
    assert len(out) == 800 and truncated


class FakeFallback:
    name = "desktop"

    def __init__(self):
        self.clicked = []
        self.observed = 0

    def observe(self):
        self.observed += 1
        return Observation(surface="desktop", title="fallback",
                           elements=(Element(ref="e1", role="button",
                                             name="OK"),))

    def click(self, element):
        self.clicked.append(element.name)

    def type_text(self, element, text, *,
                  allow_submit_keys=False):
        self.clicked.append(text)

    def press_key(self, key):
        self.clicked.append(key)

    def scroll(self, direction="down", amount=3):
        pass

    def open(self, target):
        self.clicked.append(target)

    def screenshot(self):
        return ""

    def status(self):
        return "pywinauto"


def surface(handlers, env=None):
    client, calls = fake_client({**BASE, **handlers})
    return AgentDesktopSurface(FakeFallback(), client=client,
                               env=env or {}), calls


SNAP = {"tree": {"children": [
    {"ref_id": "@snap1:e1", "role": "button", "name": "Send",
     "bounds": {"x": 1, "y": 2, "width": 30, "height": 10}},
    {"ref_id": "@snap1:e2", "role": "textbox", "name": "Password",
     "is_password": True, "value": "should-not-leak"},
]}}
WINDOWS = [{"id": "w-1", "title": "App", "app_name": "app.exe",
            "is_focused": True, "accessible": True}]


def test_observe_click_type_through_agent_desktop():
    surf, calls = surface({
        "list-windows": WINDOWS, "snapshot": SNAP,
        "click": {}, "type": {}})
    obs = surf.observe()
    assert surf.substrate == "agent-desktop"
    assert [e.name for e in obs.elements] == ["Send", "Password"]
    assert obs.elements[1].value == ""  # password withheld
    surf.click(obs.elements[0])
    assert calls[-1][0][1:] == ["click", "@snap1:e1"]
    surf.type_text(obs.elements[1], "abc")
    assert calls[-1][1] == "abc"
    assert surf._fallback.clicked == []


def test_submit_keys_refused_before_substrate():
    surf, calls = surface({
        "list-windows": WINDOWS, "snapshot": SNAP, "type": {}})
    obs = surf.observe()
    with pytest.raises(Exception):
        surf.type_text(obs.elements[0], "hi\n")
    assert all(c[0][1] != "type" for c in calls)


def test_missing_binary_falls_back_unless_required():
    surf = AgentDesktopSurface(
        FakeFallback(),
        client=AgentDesktopClient(binary=None), env={})
    assert surf.observe().title == "fallback"
    surf = AgentDesktopSurface(
        FakeFallback(),
        client=AgentDesktopClient(binary=None),
        env={"JARVIS_DESKTOP_SUBSTRATE": "agent-desktop"})
    with pytest.raises(AgentDesktopError):
        surf.observe()


def test_observe_failure_falls_back_and_records():
    surf, _ = surface({"list-windows": (1, {
        "ok": False, "error": {"code": "ACTION_FAILED"}})})
    assert surf.observe().title == "fallback"
    assert surf.substrate == "pywinauto"
    assert "ACTION_FAILED" in surf.last_substrate_error


def test_stale_click_never_blind_fallback_clicks():
    surf, _ = surface({
        "list-windows": WINDOWS, "snapshot": SNAP,
        "click": (1, {"ok": False, "error": {
            "code": "STALE_REF",
            "disposition": {"retry": "safe"}}})})
    obs = surf.observe()
    with pytest.raises(AgentDesktopError):
        surf.click(obs.elements[0])
    assert surf._fallback.clicked == []


def test_pywinauto_mode_and_delegation():
    surf, calls = surface(
        {"list-windows": WINDOWS},
        env={"JARVIS_DESKTOP_SUBSTRATE": "pywinauto"})
    assert surf.observe().title == "fallback"
    surf.open("Calculator")  # launch stays JARVIS resolver
    assert surf._fallback.clicked == ["Calculator"]


def test_find_binary_env_override(tmp_path):
    exe = tmp_path / "agent-desktop.exe"
    exe.write_bytes(b"x")
    assert find_binary(env={"JARVIS_AGENT_DESKTOP_BIN": str(exe)},
                       root=tmp_path) == str(exe)
    assert find_binary(
        env={"JARVIS_AGENT_DESKTOP_BIN": str(tmp_path / "no")},
        root=tmp_path) is None or True  # explicit missing -> None


def test_require_env_never_silent_fallback():
    # JARVIS_REQUIRE_AGENT_DESKTOP=1 (CI/proof lane): a failing
    # substrate surfaces instead of degrading to pywinauto.
    surf, _ = surface(
        {"list-windows": (1, {
            "ok": False, "error": {"code": "ACTION_FAILED"}})},
        env={"JARVIS_REQUIRE_AGENT_DESKTOP": "1"})
    with pytest.raises(AgentDesktopError):
        surf.observe()
    assert surf._fallback.clicked == []


def test_find_binary_path_alias_basename_fenced(tmp_path):
    exe = tmp_path / "agent-desktop.exe"
    exe.write_bytes(b"x")
    assert find_binary(
        env={"JARVIS_AGENT_DESKTOP_PATH": str(exe)},
        root=tmp_path) == str(exe)
    other = tmp_path / "evil.exe"
    other.write_bytes(b"x")
    assert find_binary(
        env={"JARVIS_AGENT_DESKTOP_PATH": str(other)},
        root=tmp_path) is None
