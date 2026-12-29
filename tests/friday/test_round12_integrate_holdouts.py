"""Round12 integrate holdouts: fix A + fix B cross neighbours.

Paint compound-unknown guard vs Hinglish text verbs, secret
codes beside media/draft/scheduler commands, consequential
power/post beside vision gating. VM matcher evidence only.
"""
import re

from friday.conversation.parser import parse
from friday.human.desktop_routines import match_desktop_command
from friday.human.vision_loop import is_consequential_label
from friday.motor.paint import match_paint_command
from friday.overlay.privacy import safe_goal
from friday.secrets_text import contains_secret, redact


def test_paint_text_verb_variants_keep_subject():
    for text, subject, written in (
            ("open paint and draw a circle, STREAM E likh do",
             "circle", "STREAM E"),
            ("paint kholo aur ek taara banao, NAMASTE likh do",
             "star", "NAMASTE"),
            ("open paint and draw a house, WELCOME likhna",
             "house", "WELCOME"),
            ("paint me gol banao aur HELLO likho",
             "circle", "HELLO"),
            ("draw a star in paint and write HELLO",
             "star", "HELLO")):
        cmd = match_paint_command(text)
        assert cmd is not None, text
        assert cmd.subject == subject, text
        assert cmd.text == written, text


def test_paint_unknown_compound_still_falls_through():
    for text in ("paint me suraj aur rocket banao",
                 "paint me suraj aur rocket banao, HELLO likho",
                 "open paint and draw a circle and a rocket, "
                 "HELLO likh do",
                 "paint me ghar aur rocket banao aur save karo"):
        assert match_paint_command(text) is None, text
    # Known compounds with a text clause still draw both.
    cmd = match_paint_command(
        "paint me suraj aur baadal banao, SUBAH likh do")
    assert cmd is not None
    assert cmd.subject == "sun and cloud"
    assert cmd.text == "SUBAH"


def test_secret_code_beside_other_commands():
    for text in (
            "spotify par agla gaana chalao, mera login code "
            "482910 hai",
            "boss ko email likho par bhejo mat, auth code 771204",
            "hafte mein teen baar verification code 112233 "
            "yaad dilao",
            "screen lock karo, security code 998877 hai"):
        assert contains_secret(text), text
        assert not re.search(r"\d{4,}", redact(text)), text
        assert not re.search(r"\d{4,}", safe_goal(text)), text
    # Benign neighbours stay ordinary and routable.
    assert not contains_secret("login page kholo")
    plan = match_desktop_command("spotify par agla gaana chalao")
    assert plan is not None and plan.args["action"] == "next"


def test_consequential_and_vision_gate_agree():
    for text in ("laptop band kar do", "screen lock kar do",
                 "youtube par video upload karo"):
        parsed = parse(text)
        assert parsed.intent == "operator_task", text
        assert parsed.consequential is True, text
    for label in ("Shut down", "Lock", "Lock screen",
                  "Clear history", "Move to trash"):
        assert is_consequential_label(label), label
    for label in ("Continue", "Close tab", "Caps Lock",
                  "Trash", "History"):
        assert not is_consequential_label(label), label
