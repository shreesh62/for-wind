"""crazy61 clipboard/data-transfer holdouts (VM only, fakes).

Base defects probed at 6e3c4c2d:
- "copy this link/address/image ... and paste it in X" typed the
  DESCRIPTION ("this link") into the destination instead of
  copying the referred payload or honestly not planning.
- Paste/cut/clipboard-history key steps verified True on a bare
  "key sent" with zero observable change (empty clipboard paste,
  cut with no selection, Win+V panel never appearing all "done").
- Unicode typing via clipboard transport overwrote a clipboard
  holding text+rich/image formats (non-text check skipped when
  text present), re-copied a secret-bearing original on restore
  (Win+V history retains it), never read back its own copy
  before pasting (user changing clipboard mid-task pastes the
  wrong payload), and restore clobbered a newer user copy.
- Drag source==dest dispatched a zero drag and reported success.
- Clipboard clear/saaf/mita shapes and imperative share shapes
  were ungated; "share this on whatsapp" misrouted to enabling
  the messaging toggle. "clipboard history open karo" planned
  launching a fake app named "clipboard history".
- Verb-final paste-into-app, plain-text paste, undo-the-cut and
  win+v / ctrl+shift+v key presses planned nothing.
"""
from __future__ import annotations

import asyncio
import sys
from unittest.mock import MagicMock

import pytest

import friday.actions.adapters.desktop as desktop_mod
from friday.actions.adapters.desktop import DesktopAdapter
from friday.actions.result import ActionStatus


def _ok(res):
    return res.status == ActionStatus.SUCCESS
from friday.brain.planner import GoalPlanner
from friday.conversation.parser import parse
from friday.human.executor import HumanOperator
from friday.human.lanes import clipboard_hash
from friday.human.perception import Element, Observation
from friday.human.routines import RoutineStep
from friday.perception.priority import ResolvedElement
from friday.perception.types import (
    BoundingBox, PerceptionSource, UIElement)
from friday.secrets_text import contains_secret, redact


def plan(text):
    return GoalPlanner().heuristic_plan(text)


def sig(text):
    p = plan(text)
    assert p is not None and p.steps, text
    return [(s.action, s.target) for s in p.steps
            if s.action != "wait"]


def typed(text):
    p = plan(text)
    if p is None:
        return []
    return [s.text for s in p.steps if s.action == "type"]


def no_typed_description(text):
    # Either an honest no-plan / selection-copy plan, but never
    # typing the referring description as if it were payload.
    for t in typed(text):
        assert t.lower() not in (
            "this link", "that link", "the link", "my address",
            "this address", "the address", "this image",
            "this file", "that text", "ye link",
            "my phone number", "the meeting link",
            "this number", "this email"), (text, t)


# -- (1) referential copy is never typed literally ----------------

@pytest.mark.parametrize("text", [
    "copy this link and paste it in notepad",
    "copy that link and paste it in notepad",
    "copy the meeting link and paste it in whatsapp",
    "copy my address and paste it in notepad",
    "copy this address and paste it in notepad",
    "copy the address and paste it in notepad",
    "copy my phone number and paste it in notepad",
    "copy this number and paste it in notepad",
    "copy this email and paste it in notepad",
    "copy this image and paste it in paint",
    "copy this file and paste it in downloads",
    "copy that text and paste it in notepad",
    "copy ye link and paste it in notepad",
])
def test_referential_copy_not_typed(text):
    no_typed_description(text)


@pytest.mark.parametrize("text,want", [
    ("copy hello world and paste it in notepad", "hello world"),
    ("copy the word hello and paste it in notepad", "hello"),
    ("copy the phrase good morning and paste it in notepad",
     "good morning"),
])
def test_literal_copy_still_typed(text, want):
    assert typed(text) == [want]


@pytest.mark.parametrize("text", [
    "copy the otp and paste it in chrome",
    "copy my password and paste it in chrome",
    "copy the otp", "otp copy karo", "password copy karo",
])
def test_secret_copy_never_planned(text):
    p = plan(text)
    assert p is None or not p.steps, (text, p.steps if p else None)


# -- (2) paste shapes EN/Hinglish/Marathi -------------------------

@pytest.mark.parametrize("text,want", [
    ("notepad me paste karo",
     [("open", "notepad"), ("key", "ctrl+v")]),
    ("whatsapp madhe paste kara",
     [("open", "whatsapp"), ("key", "ctrl+v")]),
    ("notepad madhe paste kar",
     [("open", "notepad"), ("key", "ctrl+v")]),
    ("paste as plain text", [("key", "ctrl+shift+v")]),
    ("paste without formatting", [("key", "ctrl+shift+v")]),
    ("plain text paste karo", [("key", "ctrl+shift+v")]),
    ("undo the cut", [("key", "ctrl+z")]),
    ("cut undo karo", [("key", "ctrl+z")]),
    ("press win+v", [("key", "win+v")]),
    ("win+v dabao", [("key", "win+v")]),
    ("press ctrl+shift+v", [("key", "ctrl+shift+v")]),
    ("clipboard history open karo", [("key", "win+v")]),
    ("clipboard history ughda", [("key", "win+v")]),
    ("clipboard history dikha do", [("key", "win+v")]),
])
def test_paste_history_shapes(text, want):
    assert sig(text) == want


@pytest.mark.parametrize("text", [
    "paste mat karo", "copy mat karo", "do not paste",
    "clipboard history clear mat karo",
])
def test_negated_clipboard_no_plan(text):
    p = plan(text)
    assert p is None or not p.steps, (text, p.steps if p else None)
    r = parse(text)
    assert r.intent != "operator_task" or not r.consequential


# -- (3) parser gating: clear clipboard / share -------------------

@pytest.mark.parametrize("text", [
    "clear clipboard history", "clipboard history clear karo",
    "clipboard clear karo", "clear the clipboard",
    "clipboard saaf karo", "clipboard history mita do",
    "clipboard history saaf kara", "clipboard delete karo",
])
def test_clear_clipboard_consequential(text):
    r = parse(text)
    assert r.intent == "operator_task", (text, r.intent)
    assert r.consequential is True, text


@pytest.mark.parametrize("text", [
    "share this on whatsapp", "share report.pdf on whatsapp",
    "share report.pdf with mom", "share this link",
    "link share karo", "share this", "isko share karo",
    "file share kara", "ye file share karo",
])
def test_share_consequential_not_toggle(text):
    r = parse(text)
    assert r.intent == "operator_task", (text, r.intent, r.slots)
    assert r.consequential is True, text


@pytest.mark.parametrize("text", [
    "share price batao", "market share kya hai",
    "share market batao", "messaging on karo",
])
def test_share_neighbours_not_gated(text):
    r = parse(text)
    assert not (r.intent == "operator_task"
                and r.consequential), (text, r.intent)


def test_press_win_v_operator():
    r = parse("press win+v")
    assert r.intent == "operator_task"
    assert r.consequential is False


# -- (4) executor verify: no change is not paste/cut done ---------

def _obs(text="", title="Notepad"):
    return Observation(
        surface="desktop", title=title, text=text,
        elements=(Element(ref="e1", name="Editor", value=text),))


@pytest.mark.parametrize("key", [
    "ctrl+v", "ctrl+shift+v", "ctrl+x", "win+v"])
def test_transfer_key_no_change_unverified(key):
    ok, why = HumanOperator._verify(
        RoutineStep("key", key), _obs("hello"), _obs("hello"),
        "key sent")
    assert ok is False, (key, why)


@pytest.mark.parametrize("key,before,after", [
    ("ctrl+v", "", "hello world"),
    ("ctrl+shift+v", "", "hello world"),
    ("ctrl+x", "hello world", ""),
    ("win+v", "hello", "hello"),
])
def test_transfer_key_change_verified(key, before, after):
    after_obs = _obs(after)
    if key == "win+v":
        after_obs = Observation(
            surface="desktop", title="Clipboard History",
            text="hello",
            elements=(Element(ref="e1", name="Editor",
                              value="hello"),
                      Element(ref="e2", name="Pinned item")))
    ok, why = HumanOperator._verify(
        RoutineStep("key", key), _obs(before), after_obs,
        "key sent")
    assert ok is True, (key, why)


def test_paste_evidence_readback_verified():
    ok, _why = HumanOperator._verify(
        RoutineStep("key", "ctrl+v"), _obs("hello"), _obs("hello"),
        "evidence: clipboard payload read-back exact in field")
    assert ok is True


def test_copy_preparatory_still_sent():
    ok, _why = HumanOperator._verify(
        RoutineStep("key", "ctrl+c"), _obs("hello"), _obs("hello"),
        "key sent")
    assert ok is True


# -- (5) adapter clipboard transport preservation -----------------

class FakeClipboard:
    def __init__(self, initial="", on_copy=None):
        self.value = initial
        self.copies = []
        self.on_copy = on_copy

    def paste(self):
        return self.value

    def copy(self, text):
        self.copies.append(text)
        self.value = text
        if self.on_copy:
            self.on_copy(self)


@pytest.fixture
def fake_gui(monkeypatch):
    fake = MagicMock(name="pyautogui")
    fake.size.return_value = (1920, 1080)
    fake.position.return_value = (500, 400)
    monkeypatch.setattr(desktop_mod, "pyautogui", fake)
    monkeypatch.setattr(
        desktop_mod, "_clipboard_has_nontext", lambda: False)
    return fake


def _type_unicode(monkeypatch, clip, text="caf\u00e9"):
    monkeypatch.setitem(sys.modules, "pyperclip", clip)
    return asyncio.run(DesktopAdapter().type_text(text))


def test_unicode_transport_restores_user_clipboard(
        fake_gui, monkeypatch):
    clip = FakeClipboard("user text")
    res = _type_unicode(monkeypatch, clip)
    assert _ok(res), res
    assert clip.value == "user text"
    fake_gui.hotkey.assert_called_once_with("ctrl", "v")


def test_unicode_transport_rich_clipboard_refused(
        fake_gui, monkeypatch):
    # Text+image/HTML: restoring plain text would destroy the
    # rich payload, so refuse before overwriting anything.
    monkeypatch.setattr(
        desktop_mod, "_clipboard_has_nontext", lambda: True)
    clip = FakeClipboard("rich text")
    res = _type_unicode(monkeypatch, clip)
    assert not _ok(res)
    assert clip.value == "rich text"
    assert clip.copies == []
    fake_gui.hotkey.assert_not_called()


def test_unicode_transport_secret_original_not_recopied(
        fake_gui, monkeypatch):
    clip = FakeClipboard("otp: 482913")
    res = _type_unicode(monkeypatch, clip)
    assert not _ok(res)
    assert clip.copies == []
    fake_gui.hotkey.assert_not_called()


def test_unicode_transport_midtask_change_aborts_paste(
        fake_gui, monkeypatch):
    # User copies something else between our copy and paste:
    # pasting would insert the user's payload, not our text.
    def hijack(clip):
        if clip.copies == ["caf\u00e9"]:
            clip.value = "user copied this instead"
    clip = FakeClipboard("orig", on_copy=hijack)
    res = _type_unicode(monkeypatch, clip)
    assert not _ok(res)
    fake_gui.hotkey.assert_not_called()
    # User's newer copy is preserved, never clobbered by restore.
    assert clip.value == "user copied this instead"


def test_unicode_transport_huge_original_refused(
        fake_gui, monkeypatch):
    clip = FakeClipboard("x" * 100_001)
    res = _type_unicode(monkeypatch, clip)
    assert not _ok(res)
    assert clip.copies == []


def test_unicode_secret_text_never_rides_clipboard(
        fake_gui, monkeypatch):
    clip = FakeClipboard("orig")
    res = _type_unicode(
        monkeypatch, clip, text="password: caf\u00e9secret1")
    assert not _ok(res)
    assert clip.copies == []


# -- (6) drag identity ---------------------------------------------

def _resolved(text, x, y):
    el = UIElement(
        text=text, control_type="listitem",
        bbox=BoundingBox(x=x, y=y, width=40, height=20),
        automation_id="", confidence=0.9)
    return ResolvedElement(
        text=text, source=PerceptionSource.UIA, priority=80,
        confidence=0.9, clickable=True,
        bbox=(x, y, 40, 20), raw_element=el)


def test_drag_same_element_refused(fake_gui):
    src = _resolved("report.pdf", 100, 100)
    res = asyncio.run(DesktopAdapter().drag(src, src))
    assert not _ok(res)
    fake_gui.drag.assert_not_called()


def test_drag_distinct_elements_dispatches(fake_gui):
    res = asyncio.run(DesktopAdapter().drag(
        _resolved("report.pdf", 100, 100),
        _resolved("Downloads", 300, 200)))
    assert _ok(res)
    # Effect honesty: dispatched is not proven dropped.
    assert "effect not measured" in str(res.metadata)


# -- (7) secret redaction / hash bounds ----------------------------

def test_clipboard_secret_redacted():
    text = "clipboard: otp 482913 and password: hunter2x"
    assert contains_secret(text)
    out = redact(text)
    assert "482913" not in out and "hunter2x" not in out


def test_clipboard_hash_bounds():
    assert clipboard_hash("hello") == clipboard_hash("hello")
    assert clipboard_hash("hello") != clipboard_hash("hellp")
    assert clipboard_hash(None) == ""
    assert clipboard_hash("x" * 2_000_000) == ""
