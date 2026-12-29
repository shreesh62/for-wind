"""Crazy147 planner -> atomic step IR -> executor holdouts (VM, fakes).

Shreesh's architecture question: single-command alternatives do
open/type; JARVIS's model converts a high-level goal into atomic
steps (open/click/type/key/scroll/wait/verify) and the executor
sees/acts/verifies each one. These unseen holdouts pin that
contract: decomposition order, model-step validation, per-step
gating, stale-element re-see, bounded replan, exact verify, honest
partial, cancel, dedupe and step budget. No app hardcoding: every
surface below is an invented shape. Fakes only, zero model quota.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from friday.brain.planner import GoalPlanner  # noqa: E402
from friday.human import (  # noqa: E402
    Element, HumanOperator, Observation, RoutineStep, RoutineStore)
from friday.profile import Profile, ProfileGate  # noqa: E402


def parse(steps):
    out, _ = GoalPlanner._parse(json.dumps(
        {"rationale": "r", "steps": steps}))
    return out


def shape(steps):
    return [(s.action, s.target, s.text) for s in steps]


# ------------------------------------------------------------------ fakes
def el(ref, role, name, text="", value=""):
    return Element(ref=ref, role=role, name=name, text=text,
                   value=value)


class Site:
    """Invented app shape: pages, click/key transitions, typed
    values appended like a real field, full action log."""

    name = "browser"

    def __init__(self, pages, transitions=None):
        self.pages = pages
        self.transitions = transitions or {}
        self.url = "about:blank"
        self.values = {}
        self.actions = []
        self.clicks = []
        self.observes = 0
        self.on_action = None
        self.scrolled = False

    def observe(self):
        self.observes += 1
        title, elements, text = self.pages.get(
            self.url, ("Blank", [], ""))
        if callable(elements):
            elements = elements(self)
        if callable(text):
            text = text(self)
        if self.scrolled:
            elements = list(elements) + [
                el("e99", "link", "Footer")]
        return Observation(
            "browser", title, self.url,
            tuple(Element(e.ref, e.role, e.name, e.text,
                          self.values.get(e.name, e.value),
                          e.enabled) for e in elements),
            text + (" scrolled-down" if self.scrolled else "")
            + " " + " ".join(self.values.values()),
            source="fake")

    def _hook(self, action):
        self.actions.append(action)
        if self.on_action:
            self.on_action(action, self)

    def open(self, target):
        self._hook(("open", target))
        self.url = target

    def click(self, element):
        self._hook(("click", element.label))
        self.clicks.append(element.label)
        nxt = self.transitions.get((self.url, element.label))
        if callable(nxt):
            nxt(self)
        elif nxt:
            self.url = nxt

    def type_text(self, element, text):
        self._hook(("type", element.label if element else None, text))
        if element is not None:
            self.values[element.name] = (
                self.values.get(element.name, "") + text)

    def press_key(self, key):
        self._hook(("key", key))
        nxt = self.transitions.get((self.url, f"key:{key}"))
        if callable(nxt):
            nxt(self)
        elif nxt:
            self.url = nxt

    def scroll(self, direction="down", amount=3):
        self._hook(("scroll", direction))
        self.scrolled = True

    def screenshot(self):
        return "fake-shot"


def operator(site, tmp_path, preset="limitless", **kw):
    return HumanOperator(
        site, ProfileGate(Profile(user_name="T",
                                  autonomy_preset=preset)),
        routines=RoutineStore(tmp_path), pace_seconds=0,
        sleeper=lambda s: None, **kw)


# ------------------------------------------- decomposition (model IR)
@pytest.mark.parametrize("steps", [
    # message someone on an unseen chat shape
    [{"action": "open", "target": "https://chat.example",
      "expect": "Chats"},
     {"action": "click", "target": "Search people"},
     {"action": "type", "target": "Search people", "text": "Asha"},
     {"action": "click", "target": "Asha Rao", "expect": "Asha Rao"},
     {"action": "type", "target": "Message", "text": "see you at 6"},
     {"action": "click", "target": "Send", "expect": "Delivered"}],
    # book a slot
    [{"action": "open", "target": "https://slots.example",
      "expect": "Pick a time"},
     {"action": "click", "target": "Tomorrow"},
     {"action": "click", "target": "10:30", "expect": "10:30 selected"},
     {"action": "click", "target": "Confirm booking",
      "expect": "Booked"}],
    # fill a form
    [{"action": "open", "target": "https://form.example",
      "expect": "Application"},
     {"action": "type", "target": "Full name", "text": "Test Person"},
     {"action": "type", "target": "City", "text": "Thane"},
     {"action": "scroll", "target": "down"},
     {"action": "click", "target": "Submit", "expect": "Received"}],
    # play media
    [{"action": "open", "target": "https://tunes.example",
      "expect": "Library"},
     {"action": "type", "target": "Search", "text": "midnight run"},
     {"action": "key", "target": "enter", "expect": "Results"},
     {"action": "click", "target": "Play Midnight Run",
      "expect": "Now playing"}],
    # edit a doc
    [{"action": "open", "target": "https://docs.example/d/1",
      "expect": "Draft"},
     {"action": "click", "target": "Edit"},
     {"action": "type", "target": "Document", "text": "new line"},
     {"action": "key", "target": "ctrl+s", "expect": "Saved"}],
])
def test_unseen_goal_decomposition_order_preserved(steps):
    out = parse(steps)
    assert [s.action for s in out] == [s["action"] for s in steps]
    assert [s.target for s in out] == [
        s["target"] for s in steps]
    assert all(s.expect == raw.get("expect", "")
               for s, raw in zip(out, steps))


@pytest.mark.parametrize("bad", [
    {"action": "teleport", "target": "x"},
    {"action": "shell", "target": "rm -rf /"},
    {"action": "eval", "target": "1+1"},
    {"action": "navigate", "target": "https://x.example"},
    {"action": "click_at", "target": "10,20"},
    {"action": "", "target": "x"},
    {"action": 42, "target": "x"},
    {"action": "click", "target": 42},
    {"action": "type", "target": "Name", "text": True},
    "click Send",
    None,
    42,
])
def test_unoffered_or_malformed_model_step_never_kept(bad):
    out = parse([bad, {"action": "open",
                       "target": "https://ok.example",
                       "expect": "OK"}])
    assert shape(out) == [("open", "https://ok.example", "")]


def test_model_steps_container_malformed():
    for raw in ('{"steps": {"action": "open"}}',
                '{"steps": "open"}',
                '{"steps": [], "steps": []}',
                'not json', '', '{"rationale": "x"}'):
        steps, _ = GoalPlanner._parse(raw)
        assert steps == [], raw
    assert parse([{"action": "wait", "target": "0"}] * 31) == []


@pytest.mark.parametrize("target", [
    "javascript:alert(1)", "file:///etc/passwd", "data:text/html,x",
    "\\\\server\\share", "https://user:pw123456@x.example/",
    "http://127.0.0.1/admin", "http://localhost:8080/",
    "https://169.254.169.254/latest", "powershell",
    "cmd", "C:\\Tools\\evil.exe", "two words app",
    "https://x.example;rm", "vbscript:x",
])
def test_model_open_target_never_dangerous(target):
    out = parse([{"action": "open", "target": target},
                 {"action": "open", "target": "https://ok.example"}])
    assert [s.target for s in out] == ["https://ok.example"]


@pytest.mark.parametrize("step", [
    {"action": "key", "target": "win+r"},
    {"action": "key", "target": "ctrl+shift+esc"},
    {"action": "key", "target": "alt+f4; rm"},
    {"action": "wait", "target": "9999"},
    {"action": "wait", "target": "-5"},
    {"action": "wait", "target": "soon"},
    {"action": "volume", "target": "7"},
    {"action": "media", "target": "explode"},
    {"action": "settings_toggle", "target": "wifi", "text": "maybe"},
    {"action": "scroll", "target": "sideways999"},
    {"action": "scroll", "target": "99999"},
    {"action": "click", "target": ""},
    {"action": "click", "target": "   "},
])
def test_model_step_schema_bounds(step):
    out = parse([step, {"action": "read", "target": "",
                        "expect": "Page"}])
    assert [s.action for s in out] == ["read"], step


@pytest.mark.parametrize("direction",
                         ["down", "up", "left", "right", "top",
                          "bottom"])
def test_model_scroll_valid_directions(direction):
    out = parse([{"action": "scroll", "target": direction}])
    assert shape(out) == [("scroll", direction, "")]


def test_model_secret_steps_dropped_and_tail_not_executed():
    # A dropped content step must not leave a live Send behind:
    # the partial plan would send whatever draft already exists.
    for bad_type in (
            {"action": "type", "target": "Message",
             "text": "password: hunter2secret"},
            {"action": "type", "target": "Message",
             "text": "hi\nthere"},
            {"action": "type", "target": "Message",
             "text": "hi\tthere"}):
        out = parse([{"action": "open",
                      "target": "https://chat.example"},
                     bad_type,
                     {"action": "click", "target": "Send"}])
        assert out == [], bad_type


def test_model_dropped_open_leaves_no_blind_click():
    out = parse([{"action": "open", "target": "javascript:x"},
                 {"action": "click", "target": "Send"}])
    assert out == []
    out = parse([{"action": "teleport", "target": "x"},
                 {"action": "type", "target": "", "text": "hi"}])
    assert out == []
    # A labelled replacement type re-grounds or fails honestly.
    out = parse([{"action": "type", "target": "Message",
                  "text": "hi\n"},
                 {"action": "type", "target": "Message",
                  "text": "hello"}])
    assert [s.text for s in out] == ["hello"]


def test_model_placeholder_dataflow_rejected_not_typed_literally():
    # The IR has no read->type binding; a placeholder must fail
    # planning honestly, never type "{{read}}" and verify it.
    for text in ("{{read}}", "{{previous}}", "{{result.code}}",
                 "code is {{output}}"):
        out = parse([{"action": "read", "target": ""},
                     {"action": "type", "target": "Code",
                      "text": text}])
        assert out == [], text


@pytest.mark.parametrize("label", [
    "Send", "Submit", "Confirm", "Register", "Apply",
    "Pay now", "Delete", "Post", "Book now", "Place order",
    "Checkout", "Publish",
])
def test_model_duplicate_consequential_click_deduped(label):
    out = parse([{"action": "click", "target": label},
                 {"action": "click", "target": label}])
    assert len(out) == 1, label


def test_model_second_message_send_preserved():
    # Dedupe must not eat a legit second send after new content.
    out = parse([
        {"action": "type", "target": "Message", "text": "hi"},
        {"action": "click", "target": "Send"},
        {"action": "type", "target": "Message", "text": "bye"},
        {"action": "click", "target": "Send"}])
    assert [s.action for s in out] == [
        "type", "click", "type", "click"]


def test_model_consecutive_duplicate_type_and_open_deduped():
    out = parse([
        {"action": "open", "target": "https://x.example"},
        {"action": "open", "target": "https://x.example"},
        {"action": "type", "target": "Message", "text": "hi"},
        {"action": "type", "target": "Message", "text": "hi"},
        {"action": "key", "target": "enter"},
        {"action": "key", "target": "enter"}])
    assert shape(out) == [("open", "https://x.example", ""),
                          ("type", "Message", "hi"),
                          ("key", "enter", "")]


def test_model_cannot_smuggle_step_flags():
    out = parse([{"action": "click", "target": "Send",
                  "optional": True, "exact": True,
                  "allow_submit_keys": True,
                  "selector": "#send", "aria_label": "Send"}])
    assert len(out) == 1
    step = out[0]
    assert step.optional is False
    assert step.allow_submit_keys is False
    assert step.selector == ""


# ------------------------------------------------ executor end-to-end
def chat_site():
    pages = {
        "https://chat.example": (
            "Chats", [el("e1", "textbox", "Search people"),
                      el("e2", "button", "Asha Rao")], "Chats"),
        "chat/asha": (
            "Asha Rao", [el("e1", "textbox", "Message"),
                         el("e2", "button", "Send")],
            "Asha Rao conversation"),
        "chat/sent": (
            "Asha Rao", [el("e1", "textbox", "Message"),
                         el("e2", "button", "Send")],
            "Asha Rao Delivered see you at 6"),
    }
    return Site(pages, {("https://chat.example", "Asha Rao"):
                        "chat/asha",
                        ("chat/asha", "Send"): "chat/sent"})


def test_executor_message_someone_unseen_shape(tmp_path):
    site = chat_site()
    result = operator(site, tmp_path).run(
        "message Asha see you at 6", "messaging", [
            RoutineStep("open", "https://chat.example",
                        expect="Chats"),
            RoutineStep("click", "Asha Rao", expect="conversation"),
            RoutineStep("type", "Message", text="see you at 6"),
            RoutineStep("click", "Send", expect="Delivered"),
        ], preapproved=True)
    assert result.ok, result.detail
    assert site.clicks == ["Asha Rao", "Send"]
    assert all(s.evidence for s in result.steps)
    assert result.to_dict()["ok"] is True


def test_executor_book_slot_and_fill_form(tmp_path):
    pages = {
        "https://slots.example": (
            "Pick a time", [el("e1", "button", "Tomorrow"),
                            el("e2", "button", "10:30")],
            "Pick a time"),
        "slots/picked": (
            "Pick a time", [el("e1", "button", "Confirm booking")],
            "10:30 selected"),
        "slots/done": ("Done", [], "Booked for 10:30"),
    }
    site = Site(pages, {("https://slots.example", "10:30"):
                        "slots/picked",
                        ("slots/picked", "Confirm booking"):
                        "slots/done"})
    result = operator(site, tmp_path).run(
        "book tomorrow 10:30", "shopping_payments", [
            RoutineStep("open", "https://slots.example",
                        expect="Pick a time"),
            RoutineStep("click", "10:30", expect="selected"),
            RoutineStep("click", "Confirm booking",
                        expect="Booked"),
        ], preapproved=True)
    assert result.ok, result.detail

    pages = {
        "https://form.example": (
            "Application", [el("e1", "textbox", "Full name"),
                            el("e2", "textbox", "City"),
                            el("e3", "button", "Submit")],
            "Application"),
        "form/done": ("Done", [], "Received Test Person"),
    }
    site = Site(pages, {("https://form.example", "Submit"):
                        "form/done"})
    result = operator(site, tmp_path).run(
        "fill the form", "browser", [
            RoutineStep("open", "https://form.example",
                        expect="Application"),
            RoutineStep("type", "Full name", text="Test Person"),
            RoutineStep("type", "City", text="Thane"),
            RoutineStep("scroll", "down"),
            RoutineStep("click", "Submit", expect="Received"),
        ], preapproved=True)
    assert result.ok, result.detail
    assert site.values == {"Full name": "Test Person",
                           "City": "Thane"}


def test_executor_partial_honesty_stops_at_failure(tmp_path):
    site = chat_site()
    result = operator(site, tmp_path).run(
        "message Asha", "messaging", [
            RoutineStep("open", "https://chat.example",
                        expect="Chats"),
            RoutineStep("click", "Nobody Here", expect="x"),
            RoutineStep("click", "Send", expect="Delivered"),
        ], preapproved=True)
    assert result.ok is False
    assert len(result.steps) == 2
    assert result.steps[0].ok is True
    assert result.steps[1].ok is False
    assert "Send" not in site.clicks
    assert result.to_dict()["ok"] is False


def test_executor_optional_step_failure_skips_not_fails(tmp_path):
    site = chat_site()
    result = operator(site, tmp_path).run(
        "open chats", "messaging", [
            RoutineStep("open", "https://chat.example",
                        expect="Chats"),
            RoutineStep("click", "Dismiss banner",
                        expect="gone", optional=True),
            RoutineStep("click", "Asha Rao",
                        expect="conversation"),
        ])
    assert result.ok, result.detail
    assert result.steps[1].ok is False
    assert result.to_dict()["steps"][1]["ok"] is False


def test_executor_cancel_mid_plan_stops(tmp_path):
    site = chat_site()
    op = operator(site, tmp_path)
    site.on_action = lambda a, s: op.kill.trip() \
        if a[0] == "open" else None
    result = op.run("message Asha", "messaging", [
        RoutineStep("open", "https://chat.example", expect="Chats"),
        RoutineStep("click", "Asha Rao", expect="conversation"),
        RoutineStep("type", "Message", text="hi"),
    ], preapproved=True)
    assert result.ok is False
    assert result.status == "killed"
    assert site.clicks == []


def test_executor_stale_element_reseen_not_blind_clicked(tmp_path):
    state = {"label": "Go"}
    pages = {"https://x.example": (
        "X", lambda s: [el("e1", "button", state["label"])],
        lambda s: "X " + state["label"])}
    site = Site(pages)
    site.on_action = lambda a, s: state.update(label="Renamed") \
        if a[0] == "open" else None
    result = operator(site, tmp_path).run("go", "browser", [
        RoutineStep("open", "https://x.example", expect="X"),
        RoutineStep("click", "Go", expect="Done"),
    ])
    assert result.ok is False
    assert site.clicks == []
    assert result.steps[1].attempts <= 3


def test_executor_missing_element_replans_bounded(tmp_path):
    # Grounding failure on a click is the normal model-plan
    # failure: replan once with fresh eyes, execute the repair,
    # never loop.
    pages = {
        "https://x.example": (
            "X", [el("e1", "button", "Continue")], "X home"),
        "x/done": ("Done", [], "Finished"),
    }
    site = Site(pages, {("https://x.example", "Continue"):
                        "x/done"})
    calls = []

    def replan(goal, obs):
        calls.append((goal, obs.title))
        return [RoutineStep("click", "Continue",
                            expect="Finished")]

    result = operator(site, tmp_path).run(
        "finish it", "browser", [
            RoutineStep("open", "https://x.example", expect="X"),
            RoutineStep("click", "Proceed", expect="Finished"),
        ], replan=replan)
    assert result.ok, result.detail
    assert calls and len(calls) == 1
    assert site.clicks == ["Continue"]
    assert result.steps[1].repaired is True


def test_executor_replan_always_failing_terminates(tmp_path):
    pages = {"https://x.example": (
        "X", [el("e1", "button", "Go")], "X")}
    site = Site(pages)
    calls = []

    def replan(goal, obs):
        calls.append(goal)
        return [RoutineStep("click", "Still Missing",
                            expect="Done")]

    result = operator(site, tmp_path).run(
        "go", "browser", [
            RoutineStep("open", "https://x.example", expect="X"),
            RoutineStep("click", "Missing", expect="Done"),
        ], replan=replan)
    assert result.ok is False
    assert len(calls) == 1
    assert site.clicks == []


@pytest.mark.parametrize("fixed", [
    [RoutineStep("teleport", "x")],
    [RoutineStep("wait", "0")] * 600,
    [],
    None,
    "click Continue",
])
def test_executor_replan_malformed_steps_refused(tmp_path, fixed):
    pages = {"https://x.example": (
        "X", [el("e1", "button", "Go")], "X")}
    site = Site(pages)
    result = operator(site, tmp_path).run(
        "go", "browser", [
            RoutineStep("open", "https://x.example", expect="X"),
            RoutineStep("click", "Missing", expect="Done"),
        ], replan=lambda goal, obs: fixed)
    assert result.ok is False
    assert site.clicks == []


def test_executor_replan_consequential_step_still_gated(tmp_path):
    pages = {
        "https://x.example": (
            "X", [el("e1", "button", "Send")], "X"),
        "x/sent": ("X", [], "sent ok"),
    }
    site = Site(pages, {("https://x.example", "Send"): "x/sent"})
    result = operator(site, tmp_path).run(
        "finish it", "browser", [
            RoutineStep("open", "https://x.example", expect="X"),
            RoutineStep("click", "Missing", expect="Done"),
        ], replan=lambda goal, obs: [
            RoutineStep("click", "Send", expect="sent ok")])
    assert result.ok is False
    assert site.clicks == []


def test_executor_exact_identity_step_not_replanned(tmp_path):
    pages = {"https://x.example": (
        "X", [el("e1", "button", "Asha Rao")], "X")}
    site = Site(pages)
    calls = []
    result = operator(site, tmp_path).run(
        "message Asha", "messaging", [
            RoutineStep("open", "https://x.example", expect="X"),
            RoutineStep("click", "Asha", expect="chat",
                        exact=True),
        ], replan=lambda goal, obs: calls.append(goal) or [
            RoutineStep("click", "Asha Rao", expect="chat")])
    assert result.ok is False
    assert calls == []
    assert site.clicks == []


@pytest.mark.parametrize("expect,after", [
    ("Paid", "Status Unpaid"),
    ("Connected", "Disconnected"),
    ("Booked", "Not booked yet"),
    ("Complete", "Incomplete"),
    ("sent", "Message not sent yet"),
    ("Active", "Subscription inactive"),
    ("Verified", "Email unverified"),
])
def test_executor_expect_negation_never_passes(tmp_path, expect,
                                               after):
    pages = {
        "https://x.example": ("X", [el("e1", "button", "Go")], "X"),
        "x/after": ("After", [], after),
    }
    site = Site(pages, {("https://x.example", "Go"): "x/after"})
    result = operator(site, tmp_path).run(
        "go", "browser", [
            RoutineStep("open", "https://x.example", expect="X"),
            RoutineStep("click", "Go", expect=expect),
        ])
    assert result.ok is False, (expect, after)
    assert result.steps[1].ok is False


@pytest.mark.parametrize("expect,after", [
    ("Paid", "Status Paid in full"),
    ("Booked", "Booked for 10:30"),
    ("sent", "Message sent"),
    ("Not sent", "Message not sent yet"),
])
def test_executor_expect_positive_still_passes(tmp_path, expect,
                                               after):
    pages = {
        "https://x.example": ("X", [el("e1", "button", "Go")], "X"),
        "x/after": ("After", [], after),
    }
    site = Site(pages, {("https://x.example", "Go"): "x/after"})
    result = operator(site, tmp_path).run(
        "go", "browser", [
            RoutineStep("open", "https://x.example", expect="X"),
            RoutineStep("click", "Go", expect=expect),
        ])
    assert result.ok, result.detail


def test_executor_expect_already_present_no_change_fails(tmp_path):
    pages = {"https://x.example": (
        "X", [el("e1", "button", "Go")], "X Done already")}
    site = Site(pages)
    result = operator(site, tmp_path).run("go", "browser", [
        RoutineStep("open", "https://x.example", expect="X"),
        RoutineStep("click", "Go", expect="Done"),
    ])
    assert result.ok is False


def test_executor_step_budget_cap(tmp_path):
    site = Site({})
    result = operator(site, tmp_path).run(
        "wait a lot", "browser",
        [RoutineStep("wait", "0")] * 501)
    assert result.ok is False
    assert result.status == "denied"
    assert site.actions == []


def test_executor_unknown_action_refused(tmp_path):
    site = Site({})
    result = operator(site, tmp_path).run(
        "teleport", "browser", [RoutineStep("teleport", "x")])
    assert result.ok is False
    assert site.actions == []


@pytest.mark.parametrize("label,toggle", [
    ("Send", "messaging"), ("Pay now", "shopping_payments"),
    ("Delete account", "browser"), ("Post", "messaging"),
])
def test_executor_consequential_step_gated_without_approval(
        tmp_path, label, toggle):
    pages = {"https://x.example": (
        "X", [el("e1", "button", label)], "X " + label)}
    site = Site(pages)
    result = operator(site, tmp_path).run("do it", toggle, [
        RoutineStep("open", "https://x.example", expect="X"),
        RoutineStep("click", label, expect="done"),
    ])
    assert result.ok is False
    assert result.status == "needs_approval"
    assert site.clicks == []


def test_executor_secret_field_type_gated(tmp_path):
    pages = {"https://x.example": (
        "X", [el("e1", "textbox", "Password")], "X Password")}
    site = Site(pages)
    result = operator(site, tmp_path).run("login", "browser", [
        RoutineStep("open", "https://x.example", expect="X"),
        RoutineStep("type", "Password", text="hunter2secret"),
    ])
    assert result.ok is False
    assert result.status == "needs_approval"
    assert not [a for a in site.actions if a[0] == "type"]


def test_executor_ambiguous_label_asks_never_guesses(tmp_path):
    pages = {"https://x.example": (
        "X", [el("e1", "button", "Asha"), el("e2", "button", "Asha")],
        "X Asha Asha")}
    site = Site(pages)
    result = operator(site, tmp_path).run("open Asha", "browser", [
        RoutineStep("open", "https://x.example", expect="X"),
        RoutineStep("click", "Asha", expect="chat"),
    ])
    assert result.ok is False
    assert site.clicks == []


def test_executor_type_mangled_readback_fails(tmp_path):
    class Mangling(Site):
        def type_text(self, element, text):
            self._hook(("type", element.label, text))
            self.values[element.name] = text.upper()

    pages = {"https://x.example": (
        "X", [el("e1", "textbox", "Name")], "X")}
    site = Mangling(pages)
    result = operator(site, tmp_path).run("type name", "browser", [
        RoutineStep("open", "https://x.example", expect="X"),
        RoutineStep("type", "Name", text="asha"),
    ])
    assert result.ok is False


def test_executor_read_step_returns_text(tmp_path):
    pages = {"https://x.example": (
        "X", [], "X the answer is 4821")}
    site = Site(pages)
    result = operator(site, tmp_path).run("read it", "browser", [
        RoutineStep("open", "https://x.example", expect="4821"),
        RoutineStep("read", "", expect="4821"),
    ])
    assert result.ok, result.detail
    assert "4821" in result.final_text


def test_executor_unknown_ui_candidate_must_be_on_screen(tmp_path):
    from types import SimpleNamespace as NS

    class Hook:
        def __init__(self, candidate):
            self.candidate = candidate
            self.calls = 0

        def lookup(self, **kw):
            self.calls += 1
            return NS(candidate=self.candidate, sources=[],
                      note="docs", suggestion=self.candidate)

    pages = {
        "https://x.example": (
            "X", [el("e1", "button", "Continue")], "X"),
        "x/done": ("Done", [], "Finished"),
    }
    site = Site(pages, {("https://x.example", "Continue"):
                        "x/done"})
    hook = Hook("Continue")
    result = operator(site, tmp_path,
                      unknown_ui_hook=hook).run(
        "finish", "browser", [
            RoutineStep("open", "https://x.example", expect="X"),
            RoutineStep("click", "Proceed", expect="Finished"),
        ])
    assert result.ok, result.detail
    assert hook.calls == 1

    site = Site(pages, {("https://x.example", "Continue"):
                        "x/done"})
    result = operator(site, tmp_path,
                      unknown_ui_hook=Hook("Send")).run(
        "finish", "browser", [
            RoutineStep("open", "https://x.example", expect="X"),
            RoutineStep("click", "Proceed", expect="Finished"),
        ])
    assert result.ok is False
    assert site.clicks == []
