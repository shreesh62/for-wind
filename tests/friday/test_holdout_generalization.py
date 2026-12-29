"""Holdout generalization: unseen phrasings/apps/songs/subjects.
Production logic must be general mechanisms, not test-shaped."""
from friday.human.desktop_routines import match_desktop_command as m
from friday.motor.drawing import drawing_plan
from friday.motor.paint import match_paint_command

def steps(t):
    p = m(t)
    return [(s.action, s.target) for s in p.steps] if p else None

def test_hinglish_media_unseen():
    assert steps("spotify pe kesariya chalao")[1][0] == "media"
    assert steps("tum hi ho bajao spotify pe")[1][0] == "media"
    assert steps("gaana pause karo") == [("media", "pause")]
    assert steps("agla gaana") == [("media", "next")]
    assert steps("volume 45 percent kar do") == [("volume", "set")]
    assert steps("awaaz kam karo") == [("volume", "down")]

def test_multi_open_unseen():
    assert steps("open notepad and calculator") == [
        ("open", "notepad"), ("open", "calculator")]
    assert steps("calculator aur paint kholo") == [
        ("open", "calculator"), ("open", "paint")]
    assert steps("open vlc") == [("open", "vlc")]

def test_negation_never_acts():
    assert m("do not open spotify") is None
    assert m("calculator mat kholo") is None

def test_unseen_drawing_subjects():
    for subj in ("star", "heart", "circle", "triangle"):
        plan = drawing_plan(subj)
        assert plan.steps
    cmd = match_paint_command(
        "Paint kholo aur ek star banao, HELLO likho")
    assert cmd is not None and cmd.subject == "star"
