"""crazy359: agent-desktop unexpected-screen holdouts (fake CLI)."""
import json

import pytest

from friday.human.agent_desktop import (
    AgentDesktopClient, AgentDesktopError, AgentDesktopSurface,
    PINNED_VERSION, snapshot_elements)
from friday.human.perception import Element, Observation

BASE = {"version": {"version": PINNED_VERSION}}
WINDOWS = [{"id": "w-1", "title": "App", "app_name": "app.exe",
            "is_focused": True, "accessible": True}]


def fake_client(handlers):
    calls = []

    def runner(argv, stdin_text=None):
        calls.append((argv, stdin_text))
        cmd = argv[1]
        data = handlers[cmd](argv, stdin_text) \
            if callable(handlers.get(cmd)) else handlers[cmd]
        if isinstance(data, tuple):
            return data[0], json.dumps(data[1]), ""
        return 0, json.dumps({"ok": True, "data": data}), ""

    return AgentDesktopClient(binary="agent-desktop",
                              runner=runner), calls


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
        self.clicked.append(("click", element.name))

    def type_text(self, element, text, *, allow_submit_keys=False):
        self.clicked.append(("type", text))

    def press_key(self, key):
        self.clicked.append(("press", key))

    def scroll(self, direction="down", amount=3):
        self.clicked.append(("scroll", direction))

    def open(self, target):
        self.clicked.append(("open", target))

    def screenshot(self):
        return ""

    def status(self):
        return "pywinauto"


def surface(handlers, env=None):
    client, calls = fake_client({**BASE, **handlers})
    return AgentDesktopSurface(FakeFallback(), client=client,
                               env=env or {}), calls


def snap(rows, **extra):
    return {"tree": {"children": rows}, **extra}


def test_password_text_and_value_both_withheld():
    surf, _ = surface({"list-windows": WINDOWS, "snapshot": snap([
        {"ref_id": "@s:e1", "role": "textbox", "name": "Password",
         "is_password": True, "value": "hunter2", "text": "hunter2"},
        {"ref_id": "@s:e2", "role": "textbox", "name": "PIN code",
         "value": "1234", "text": "1234"},
    ])})
    obs = surf.observe()
    assert obs.elements[0].value == "" and obs.elements[0].text == ""
    assert "1234" not in (obs.elements[1].value + obs.elements[1].text)


def test_string_false_enabled_never_enables():
    surf, _ = surface({"list-windows": WINDOWS, "snapshot": snap([
        {"ref_id": "@s:e1", "role": "button", "name": "Send",
         "enabled": "false"},
        {"ref_id": "@s:e2", "role": "button", "name": "Delete",
         "disabled": "true"},
    ])})
    obs = surf.observe()
    assert [e.enabled for e in obs.elements] == [False, False]


def test_duplicate_ref_twins_dropped_not_first_wins():
    rows = [
        {"ref_id": "@s:e1", "role": "button", "name": "Send"},
        {"ref_id": "@s:e1", "role": "button", "name": "Delete"},
        {"ref_id": "@s:e2", "role": "button", "name": "Cancel"},
    ]
    out, _ = snapshot_elements(snap(rows))
    assert [r["name"] for r in out] == ["Cancel"]


def test_exactly_cap_elements_not_truncated():
    rows = [{"ref_id": f"@s:e{i}", "role": "button", "name": str(i)}
            for i in range(800)]
    out, truncated = snapshot_elements(snap(rows))
    assert len(out) == 800 and not truncated


def test_deeply_nested_snapshot_does_not_crash():
    node = {"ref_id": "@s:e1", "role": "button", "name": "Deep"}
    for _ in range(5000):
        node = {"children": [node]}
    out, truncated = snapshot_elements(node)
    assert out == [] or out[0]["name"] == "Deep"
    assert truncated  # depth cap reported honestly


def test_empty_snapshot_falls_back_not_blank_screen():
    surf, _ = surface({"list-windows": WINDOWS,
                       "snapshot": snap([])})
    assert surf.observe().title == "fallback"
    assert surf.substrate == "pywinauto"


def test_snapshot_for_other_window_refused():
    surf, _ = surface({"list-windows": WINDOWS, "snapshot": snap(
        [{"ref_id": "@s:e1", "role": "button", "name": "Send"}],
        window_id="w-OTHER")})
    assert surf.observe().title == "fallback"


def test_multiple_focused_windows_ambiguous_fallback():
    # Anywhere semantics (suite6 adjudication): every window
    # stays observable by exact ref, but ambiguous focus
    # never guesses a foreground title/process.
    wins = [dict(WINDOWS[0]),
            {"id": "w-2", "title": "Popup", "app_name": "x.exe",
             "is_focused": True, "accessible": True}]
    surf, _ = surface({"list-windows": wins, "snapshot": snap([
        {"ref_id": "@s:e1", "role": "button", "name": "Send"}])})
    obs = surf.observe()
    assert obs.title == "" and obs.process == ""
    assert obs.elements
    assert surf.substrate == "agent-desktop"


def test_no_focused_window_does_not_guess_first():
    wins = [{"id": "w-1", "title": "A", "app_name": "a.exe",
             "is_focused": False, "accessible": True},
            {"id": "w-2", "title": "B", "app_name": "b.exe",
             "accessible": True}]
    surf, _ = surface({"list-windows": wins, "snapshot": snap([
        {"ref_id": "@s:e1", "role": "button", "name": "Send"}])})
    obs = surf.observe()
    assert obs.title == "" and obs.process == ""
    assert obs.elements
    assert surf.substrate == "agent-desktop"


def test_unsafe_retry_disposition_beats_stale_code():
    client, _ = fake_client({**BASE, "click": (1, {
        "ok": False, "error": {"code": "STALE_REF",
                               "disposition": {"retry": "unsafe"}}})})
    with pytest.raises(AgentDesktopError) as e:
        client.click("@s:e1")
    assert not e.value.not_delivered


def test_error_envelope_with_zero_exit_is_bad_envelope():
    client, _ = fake_client({**BASE, "click": (0, {
        "ok": False, "error": {"code": "STALE_REF"}})})
    with pytest.raises(AgentDesktopError) as e:
        client.click("@s:e1")
    assert e.value.code == "BAD_ENVELOPE"


def test_stale_element_from_prior_substrate_not_clicked():
    # observe via agent-desktop, then substrate falls back on next
    # observe (unexpected screen); old ref must not be delivered.
    state = {"fail": False}

    def windows(argv, stdin):
        if state["fail"]:
            return (1, {"ok": False,
                        "error": {"code": "ACTION_FAILED"}})
        return WINDOWS

    surf, calls = surface({
        "list-windows": windows,
        "snapshot": snap([{"ref_id": "@s:e1", "role": "button",
                           "name": "Send"}]),
        "click": {}, "type": {}})
    obs = surf.observe()
    state["fail"] = True
    assert surf.observe().title == "fallback"
    with pytest.raises(Exception):
        surf.click(obs.elements[0])
    assert all(c[0][1] != "click" for c in calls)
    assert surf._fallback.clicked == []


def test_scroll_bad_amount_is_typed_error():
    client, _ = fake_client({**BASE, "scroll": {}})
    with pytest.raises(AgentDesktopError):
        client.scroll("@s:e1", amount="lots")
    with pytest.raises(AgentDesktopError):
        client.scroll("@s:e1", amount=True)


def test_non_string_fields_not_stringified_into_identity():
    surf, _ = surface({"list-windows": WINDOWS, "snapshot": snap([
        {"ref_id": "@s:e1", "role": "button",
         "name": {"evil": "Send"}, "value": ["x"],
         "text": {"t": 1}}])})
    obs = surf.observe()
    if obs.title != "fallback":
        e = obs.elements[0]
        assert e.name == "" and e.value == "" and e.text == ""
