"""Stream E simulated-PC holdouts (unseen phrasings, general fixes).

Found treating the VM like Shreesh's PC with fixture desktop /
Chrome Profile 1 / media / modal state; no PC control involved.
"""
from friday.conversation.parser import parse
from friday.human.desktop_routines import match_desktop_command as m
from friday.motor.paint import match_paint_command


def test_paint_unknown_subject_never_substring_matches_known():
    # lighthouse/starfish/heartfelt contain known subjects as
    # substrings; drawing the wrong known subject is a false pass.
    assert match_paint_command(
        "Paint kholo aur ek lighthouse banao") is None
    assert match_paint_command(
        "open paint and draw a starfish") is None
    assert match_paint_command(
        "open paint and draw a house").subject == "house"
    assert match_paint_command(
        "draw stars in paint").subject == "star"


def test_paint_hinglish_text_verb():
    cmd = match_paint_command(
        "Paint kholo aur ek star banao, HELLO likho")
    assert cmd.subject == "star" and cmd.text == "HELLO"
    cmd = match_paint_command(
        "open paint and draw a circle, STREAM E likh do")
    assert cmd.subject == "circle" and cmd.text == "STREAM E"


def test_media_next_previous_hinglish_verbs():
    for text, action in (("agla gaana chalao", "next"),
                         ("pichla gaana bajao", "previous"),
                         ("next song play karo", "next")):
        plan = m(text)
        assert plan is not None
        assert [(s.action, s.target) for s in plan.steps] == [
            ("media", action)]
    assert m("agla gaana mat chalao") is None


def test_schedule_imperative_remind_forms_all_languages():
    cases = [
        "Mujhe kal subah yaad dilao ki padhai karni hai",
        "मुझे कल सुबह याद दिलाइए कि पढ़ाई करनी है",
        "मला उद्या सकाळी आठवण करून दे की अभ्यास करायचा आहे",
    ]
    for text in cases:
        p = parse(text)
        assert p.intent == "schedule_create", text
        # Day named, no clock time: ask, never guess a time.
        assert p.slots["when"]["kind"] == "ambiguous", text
        assert "when" in p.needs
        assert "ून" not in p.slots["goal"]  # no mangled fragment


def test_schedule_devanagari_day_with_clock_time():
    p = parse("मला परवा सकाळी ७ वाजता आठवण करून दे")
    assert p.intent == "schedule_create"
    assert p.slots["when"]["kind"] == "once"
