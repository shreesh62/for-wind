"""Deep-gaps2 lane A holdouts: unseen variations, reproduced
before fix.  Anywhere/self-aware/background-foreground/
realtime/web-agent/executor/help/unexpected-screen only."""
import json

import pytest


# ------------------------------------------------- self-awareness
@pytest.mark.parametrize("text", [
    "don't open chrome",
    "do not send that email",
    "never delete my files",
    "could you please not open chrome",
    "stop opening chrome",
    "open chrome, actually don't open it",
    "do not open, reply to, delete or mark anything",
    "please don't",
    "wait",
    "open chrome, don't",
])
def test_negated_only_imperative_never_acts(text):
    from friday.self_awareness import decide
    d = decide(text)
    assert d.mode == "answer", (text, d)
    assert d.intent == "negated_noop", (text, d)


@pytest.mark.parametrize("text", [
    "don't open chrome, open notepad",
    "open chrome but don't send anything",
    "check my inbox, do not open anything",
    "can you open chrome?",
    "open chrome",
    "thanks, open chrome",
    "open notes and tell me how many pinned notes I have, "
    "do not open any note and do not edit anything",
])
def test_positive_clause_surviving_negation_still_acts(text):
    from friday.self_awareness import decide
    assert decide(text).mode == "act", text


@pytest.mark.parametrize("text", [
    "what happens if you open chrome?",
    "what would happen if you deleted that file?",
    "are you able to open chrome?",
    "do you know how to send an email?",
])
def test_hypothetical_capability_question_answers(text):
    from friday.self_awareness import decide
    assert decide(text).mode == "answer", text


def test_background_not_ready_with_all_toggles_off():
    from friday.self_awareness import capability_registry

    class P:
        assistant_name = "Jarvis"
        user_name = "X"

        def __init__(self, on):
            self._on = on

        def is_enabled(self, k):
            return k in self._on

    reg = capability_registry(P(set()), [], True, {})
    ready = {c["id"]: c["ready"] for c in reg["capabilities"]}
    assert ready["background"] is False
    reg = capability_registry(P({"browser"}), [], True, {})
    ready = {c["id"]: c["ready"] for c in reg["capabilities"]}
    assert ready["background"] is True


# ---------------------------------------------------------- lanes
@pytest.mark.parametrize("kind", [
    "mouse_click", "key_down", "hotkey", "set_value",
    "scroll_wheel", "tap_target", "cdp_input", "invoke_pattern",
    "keyboard_input", "drag_drop",
])
def test_read_only_assertion_cannot_authorise_input_synonyms(kind):
    from friday.human.lanes import LaneRouter
    assert LaneRouter().route(
        kind, read_only=True).lane == "foreground", kind


def test_discarded_tab_unknown_kind_not_background():
    from friday.human.lanes import LaneRouter
    r = LaneRouter()
    assert r.route("mystery", target_state="discarded").lane \
        == "foreground"
    assert r.route("cdp_dom", target_state="discarded").lane \
        == "background"
    assert r.route("mystery", target_state="discarded",
                   read_only=True).lane == "background"


def test_demoted_app_case_whitespace_variants_stay_foreground():
    from friday.human.lanes import (
        FocusGuard, FocusSnapshot, LaneRouter)
    g = FocusGuard()
    g.check(FocusSnapshot(1, (0, 0), "h", "g"),
            FocusSnapshot(2, (5, 5), "h", "g"), app="Chrome")
    r = LaneRouter(guard=g)
    for app in ("Chrome", "chrome", " Chrome ", "CHROME"):
        assert r.route("cdp_dom", app=app).lane == "foreground", app
    assert r.route("cdp_dom", app="Other").lane == "background"


# ------------------------------------------------------- realtime
def test_pointer_never_clicks_through_hazard():
    from friday.human.realtime import GoalPolicy
    p = GoalPolicy("click the star, avoid the bomb")
    frame = {"t": 1.0, "cursor": (100, 100), "entities": [
        {"kind": "star", "label": "star", "x": 100, "y": 100,
         "w": 40, "h": 40},
        {"kind": "bomb", "label": "bomb", "x": 100, "y": 100,
         "w": 40, "h": 40}]}
    assert p.decide(frame).click is False
    # An unblocked second target is chosen instead.
    frame["entities"].append(
        {"kind": "star", "label": "star", "x": 300, "y": 100,
         "w": 40, "h": 40})
    frame["t"] = 2.0
    intent = GoalPolicy(
        "click the star, avoid the bomb").decide(frame)
    assert intent.click is True
    assert intent.mouse[0] > 200


@pytest.mark.parametrize("hazards", [["the"], ["a"], [123], ["!!"]])
def test_tokenless_spec_hazards_keep_generic_dodge(hazards):
    from friday.human.realtime import GoalPolicy
    frame = {"t": 1.0, "self": {"x": 400, "y": 400, "w": 40},
             "entities": [
                 {"kind": "bomb", "label": "bomb", "x": 400,
                  "y": 380, "vy": 100, "w": 30},
                 {"kind": "star", "label": "star", "x": 100,
                  "y": 100, "vy": 100, "w": 30}]}
    p = GoalPolicy("catch the star", targets=["star"],
                   hazards=hazards)
    # Dodge right, away from the aligned bomb, not chase left.
    assert p.decide(frame).keys == frozenset({"right"})


def test_timing_bad_key_does_not_spend_cooldown():
    from friday.human.realtime import GoalPolicy
    p = GoalPolicy(
        "press when needle in green band",
        timing={"marker": "needle", "zone": "green band",
                "key": 123})
    frame = {"t": 1, "entities": [
        {"label": "needle", "x": 100, "y": 100},
        {"label": "green band", "x": 100, "y": 100,
         "w": 40, "h": 40}],
        "controls": {"action": "space"}}
    # timing key claim is unusable; controls fallback is not
    # consulted (spec key present), but cooldown stays unspent.
    assert p.decide(frame).keys == frozenset()
    assert p._press_cooldown == 0.0


# ------------------------------------------------------ web agent
class _Browser:
    available = True

    def __init__(self, fail_second_click=False):
        self.actions = []
        self._fail_second = fail_second_click
        self._clicks = 0

    def observe_interactive(self, limit=60):
        return {"ok": True, "url": "https://site.test/",
                "title": "Page",
                "elements": [{"index": i, "text": f"item {i}"}
                             for i in range(3)]}

    def read_text(self, n=1500):
        return "page text"

    def click_index(self, index, elements):
        self._clicks += 1
        self.actions.append(("click", index))
        if self._fail_second and self._clicks == 2:
            return {"ok": False, "error": "click failed"}
        return {"ok": True}

    def press(self, key):
        self.actions.append(("press", key))
        return {"ok": True}

    def scroll(self, direction):
        self.actions.append(("scroll", direction))
        return {"ok": True, "scrolled": True}

    def current_url(self):
        return "https://site.test/"


class _Router:
    def __init__(self, decisions):
        self._decisions = decisions
        self._i = 0

    async def complete(self, prompt, **kwargs):
        from friday.models.router import ModelResponse
        d = self._decisions[min(self._i,
                                len(self._decisions) - 1)]
        self._i += 1
        return ModelResponse(text=json.dumps(d),
                             model_used="fake", provider="fake")


def test_web_agent_done_after_failed_action_not_achieved():
    from friday.capabilities.web_agent import WebAgent
    browser = _Browser(fail_second_click=True)
    result = WebAgent(browser, _Router([
        {"action": "click", "index": 0, "why": "go"},
        {"action": "click", "index": 1, "why": "more"},
        {"action": "done", "why": "looks done"}]),
        max_steps=5).run("do the thing")
    assert result.achieved is False
    assert "read-back" in result.stuck_reason


@pytest.mark.parametrize("decision,expected", [
    ({"action": "press", "key": "enter", "why": "x"},
     ("press", "Enter")),
    ({"action": "scroll", "direction": "Down", "why": "x"},
     ("scroll", "down")),
])
def test_web_agent_key_direction_case_normalised(decision, expected):
    from friday.capabilities.web_agent import WebAgent
    browser = _Browser()
    result = WebAgent(browser, _Router([
        decision, {"action": "done", "why": "read back"}]),
        max_steps=3).run("do the thing")
    assert browser.actions == [expected]
    assert result.achieved is True


# ----------------------------------------------------- unknown UI
@pytest.mark.parametrize("text", [
    'Never click "Export" here.',
    'Do not use "Export"; it loses data.',
    'Avoid "Discard changes" unless sure.',
])
def test_unknown_ui_negated_docs_not_candidate(text):
    from friday.human.unknown_ui import UnknownUiHook
    hook = UnknownUiHook(researcher=lambda q: (text, []))
    res = hook.lookup(
        title="App", process="app", layout_hash="h1",
        action="click", target="save file",
        labels_seen=["Export", "Discard changes", "Save"])
    assert res.candidate == "", (text, res)


def test_unknown_ui_negated_then_positive_candidate():
    from friday.human.unknown_ui import UnknownUiHook
    text = 'Do not click "Discard changes", click "Export" instead.'
    hook = UnknownUiHook(researcher=lambda q: (text, []))
    res = hook.lookup(
        title="App", process="app", layout_hash="h1",
        action="click", target="save file",
        labels_seen=["Export", "Discard changes", "Save"])
    assert res.candidate == "Export"


# -------------------------------------------------- agent-desktop
def _client(calls):
    from friday.human.agent_desktop import AgentDesktopClient

    def runner(argv, stdin_text=None):
        calls.append((argv, stdin_text))
        if argv[1] == "version":
            return 0, json.dumps(
                {"ok": True, "data": {"version": "1.4.1"}}), ""
        return 0, json.dumps({"ok": True, "data": {}}), ""

    return AgentDesktopClient(binary="/bin/true", runner=runner)


def test_agent_desktop_scroll_direction_refused_not_down():
    from friday.human.agent_desktop import AgentDesktopError
    calls = []
    with pytest.raises(AgentDesktopError):
        _client(calls).scroll("@s1:e1", "sideways", 3)
    assert not any(c[0][1] == "scroll" for c in calls)


@pytest.mark.parametrize("amount", [float("inf"), float("nan")])
def test_agent_desktop_scroll_amount_finite(amount):
    from friday.human.agent_desktop import AgentDesktopError
    with pytest.raises(AgentDesktopError):
        _client([]).scroll("@s1:e1", "up", amount)


@pytest.mark.parametrize("fn", [
    lambda c: c.press("--help"),
    lambda c: c.press("a b"),
    lambda c: c.press(None),
    lambda c: c.type_text("@s1:e1", None),
    lambda c: c.set_value("@s1:e1", 42),
    lambda c: c.snapshot(window_id="w" * 200),
    lambda c: c.snapshot(app="a" * 300),
])
def test_agent_desktop_coercions_refused(fn):
    from friday.human.agent_desktop import AgentDesktopError
    with pytest.raises(AgentDesktopError):
        fn(_client([]))


@pytest.mark.parametrize("timeout", [float("nan"), float("inf"),
                                     "fast", True, None])
def test_agent_desktop_timeout_corrupt_defaults(timeout):
    from friday.human.agent_desktop import AgentDesktopClient
    c = AgentDesktopClient(binary="/bin/true",
                           runner=lambda a, s=None: (0, "{}", ""),
                           timeout_s=timeout)
    assert c.timeout_s == 20.0
