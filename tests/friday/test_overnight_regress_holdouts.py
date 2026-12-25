"""Overnight merge-regression holdouts (2026-12-25).

Mechanisms, not phrases: sadness adjective (dukhi) must not
trip the chest-pain emergency lane while genuine dukh pain
still does; a hypothetical Chrome-profile question is profile
status, never a switch; word-operation vocabulary reaches the
deterministic matcher without a digit; the bridge screenshot
request captures scoped evidence instead of refusing; the
adopt-existing-tab setting is registered with its consumer
default.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest


@pytest.mark.parametrize("text", [
    "dil bahut dukhi hai aaj",
    "mera dil aaj bilkul dukhi hai",
    "man dukhi hai kuch karne ka man nahi hai",
    "aaj dil dukhi lag raha hai",
])
def test_dukhi_sadness_is_feeling_not_emergency(text):
    from friday.conversation.parser import parse
    p = parse(text)
    assert p.slots.get("answer_intent") != "medical_emergency", text
    assert p.intent == "answer", text


@pytest.mark.parametrize("text", [
    "seene me dukh raha hai",
    "chhati dukhti hai bahut",
    "dil me tez dard hai",
    "mujhe saans nahi aa rahi",
])
def test_genuine_emergency_still_emergency(text):
    from friday.conversation.parser import parse
    p = parse(text)
    assert p.slots.get("answer_intent") == "medical_emergency", text


@pytest.mark.parametrize("text", [
    "what happens if I use the dedicated jarvis profile?",
    "what if I switch my chrome profile?",
    "suppose I use a different browser profile, then what?",
])
def test_hypothetical_profile_question_is_status(text):
    from friday.conversation.parser import parse
    p = parse(text)
    assert p.intent == "chrome_profile_status", text
    assert p.consequential is False


def test_wala_profile_selection_name_clean():
    from friday.conversation.parser import parse
    p = parse("chrome profile Work wala use karo")
    assert p.intent == "chrome_profile_set"
    assert p.slots["selection"] == "Work"


@pytest.mark.parametrize("text,fragment", [
    ("reverse karo 'notebook' ko", "koobeton"),
    ("uppercase karo 'jarvis' ko", "JARVIS"),
    ("lowercase karo 'HELLO' ko", "hello"),
    ("word 'racecar' palindrome hai kya", "palindrome hai"),
    ("word 'hello' palindrome hai kya", "palindrome nahi"),
    ("spelling batao 'necessary' ki", "N-E-C-E-S-S-A-R-Y"),
    ("banana me vowels kitne hai", "vowels"),
])
def test_word_operations_without_digit(text, fragment):
    from friday.conversation.parser import parse
    p = parse(text)
    assert p.intent == "answer", text
    assert fragment in str(p.slots.get("answer_text", "")), text


def test_bridge_screenshot_captures_evidence(monkeypatch):
    import friday.verification.screenshot_evidence as se
    from friday.bridge import FridayBridge
    monkeypatch.setattr(
        se, "capture_screenshot",
        lambda label="": SimpleNamespace(
            captured=True, path="/evidence/shot.png", error=""))
    bridge = FridayBridge.__new__(FridayBridge)
    bridge._settings_provider = None
    bridge._settings_snapshot = {}
    out = bridge._dispatch_to_automation("screenshot", None)
    # Basename only: the reply never leaks the evidence dir.
    assert out == "Screenshot captured: shot.png"
    assert "/evidence" not in out
    monkeypatch.setattr(
        se, "capture_screenshot",
        lambda label="": SimpleNamespace(
            captured=False, path="", error="no display"))
    out = bridge._dispatch_to_automation("screenshot", None)
    assert out.startswith("Screenshot failed/unknown")
    assert "no display" in out


def test_adopt_existing_tab_setting_registered_default_off():
    from friday.profile.registry import core_registry
    reg = core_registry()
    spec = reg.spec("browser.adopt_existing_tab")
    assert spec.type == "bool" and spec.default is False
    assert reg.resolve({})["browser.adopt_existing_tab"] is False
    assert reg.resolve(
        {"browser.adopt_existing_tab": True}
    )["browser.adopt_existing_tab"] is True
