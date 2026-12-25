"""Occlusion-scoped redaction holdouts (overlay11 smoke).

The failure: screenshots were over-redacted whole-screen black
(26 whole windows) -- every background window's whole rect was
drawn over the foreground, so the declared target app, the
virtual cursor and the progress card were blacked out and the
visual evidence proved nothing.

General rule under test, with varied apps/rects/z-orders: only
the exposed region of a private/unclassifiable window is
redacted; windows fully covered by opaque windows above them
are not in the shot; unknown/transparent/own overlays never
occlude; the declared target (by title or app identity) and
JARVIS's own cursor/card stay visible; exposed sensitive
windows still redact or withhold fail-closed.
"""
from __future__ import annotations

import pc_text20_tasks as harness

SCREEN = (0, 0, 1920, 1080)
FULL = [0, 0, 1920, 1040]


def win(title, exe, rect, **kw):
    return {"title": title, "exe": exe, "rect": rect, **kw}


def covered(rect, rects):
    return not harness._exposed_rects(tuple(rect), rects)


def test_background_stack_behind_maximised_target_not_black():
    # Declared media target in front, a stack of private /
    # unknown / credential windows behind it: none of their
    # bodies is in the shot, so nothing is blacked out.
    wins = [
        win("Some Track - Some Artist", "spotify.exe", FULL),
        win("Inbox - Gmail", "chrome.exe", FULL),
        win("family-diary.md - Notepad", "notepad.exe", FULL),
        win("Vault", "bitwarden.exe", FULL),
        win("Chats", "telegram.exe", FULL),
        win("Mystery", "brandnewapp.exe", FULL),
        win("Downloads", "rustyfiles.exe", FULL),
    ]
    plan = harness.redaction_plan(
        wins, screen_rect=SCREEN, expect_exe="spotify.exe")
    assert plan["withhold"] is False
    assert plan["rects"] == []
    assert plan["whole_windows"] == 0
    assert plan["occluded_windows"] == 6


def test_partly_covered_private_window_redacts_exposed_strip_only():
    # Private window peeking out from behind the target: only
    # the exposed strip is blacked, the target stays visible.
    target = win("note.txt - Notepad", "notepad.exe",
                 [400, 100, 1600, 900], tabs=["note.txt"])
    private = win("Inbox - Proton Mail", "firefox.exe",
                  [0, 0, 1200, 1080])
    plan = harness.redaction_plan(
        [target, private], expect_title="note.txt",
        screen_rect=SCREEN)
    assert plan["withhold"] is False
    assert plan["rects"] == [(0, 0, 1200, 100),
                             (0, 900, 1200, 1080),
                             (0, 100, 400, 900)]
    # Nothing redacted over the declared document's body.
    assert covered((700, 400, 1300, 700),
                   plan["rects"]) is False
    # The exposed private strip (left of the target) is covered.
    assert covered((0, 200, 400, 800), plan["rects"]) is True
    # And the strip below the target.
    assert covered((500, 900, 1200, 1080),
                   plan["rects"]) is True


def test_private_window_in_front_still_redacted_whole_exposed():
    # Occlusion scoping is not a leak: a private window in
    # front of the target is blacked over its exposed region.
    private = win("WhatsApp", "whatsapp.exe", [100, 100, 900, 700])
    target = win("Track - Artist", "spotify.exe", FULL)
    plan = harness.redaction_plan(
        [private, target], screen_rect=SCREEN,
        expect_exe="spotify.exe")
    assert plan["withhold"] is False
    assert covered((100, 100, 900, 700), plan["rects"])
    # Target area outside the private window stays visible.
    assert not covered((1200, 200, 1800, 600), plan["rects"])


def test_unknown_or_transparent_overlay_never_occludes():
    # A fullscreen unknown/transparent window above a private
    # body cannot be trusted to hide it.
    for overlay in (
            win("Overlay", "mystery-overlay.exe", FULL),
            win("Track - Artist", "spotify.exe", FULL,
                transparent=True),
            win("", "", FULL, class_name="JarvisVirtualCursor")):
        private = win("Inbox - Gmail", "chrome.exe", FULL)
        plan = harness.redaction_plan(
            [overlay, private], screen_rect=SCREEN)
        assert plan["withhold"] is False
        assert covered((200, 200, 800, 600), plan["rects"]), \
            overlay


def test_own_cursor_and_card_protected_from_redaction():
    # Cursor/card above a private window: the private body is
    # redacted around them, their rects stay visible evidence.
    card = {"title": "JARVIS overlay", "exe": "",
            "class_name": "JarvisProgressCard",
            "rect": [1500, 850, 1900, 1030]}
    cursor = {"title": "", "exe": "",
              "class_name": "JarvisVirtualCursor",
              "rect": [600, 400, 660, 460]}
    private = win("Chats", "telegram.exe", FULL)
    plan = harness.redaction_plan(
        [card, cursor, private], screen_rect=SCREEN)
    assert plan["withhold"] is False
    assert not covered((1500, 850, 1900, 1030), plan["rects"])
    assert not covered((600, 400, 660, 460), plan["rects"])
    assert covered((100, 100, 500, 500), plan["rects"])


def test_screen_sized_own_overlay_does_not_unredact():
    # A fullscreen "own" rect is a transparent overlay shape,
    # not a card: protecting it would leak everything beneath.
    overlay = {"title": "JARVIS overlay", "exe": "",
               "class_name": "JarvisProgressCard", "rect": FULL}
    private = win("Vault", "bitwarden.exe", FULL)
    plan = harness.redaction_plan(
        [overlay, private], screen_rect=SCREEN)
    assert covered((200, 200, 800, 600), plan["rects"])


def test_declared_target_by_exe_title_is_content():
    # Media player title is the track (even a private-sounding
    # one); identity declares it.  Another app borrowing the
    # title gets no declaration.
    player = win("Messages From The Stars", "spotify.exe", FULL)
    decision = harness.window_redaction(
        player, screen_rect=SCREEN, expect_exe="spotify.exe")
    assert decision["action"] == "show"
    spoof = win("Messages From The Stars", "telegram.exe", FULL)
    assert harness.window_redaction(
        spoof, screen_rect=SCREEN,
        expect_exe="spotify.exe")["action"] == "whole"
    # Declaring an editor exe never shows an unrelated document.
    doc = win("diary.md - Notepad", "notepad.exe", FULL)
    assert harness.window_redaction(
        doc, screen_rect=SCREEN,
        expect_exe="notepad.exe")["action"] == "whole"
    # Credentials never become declared evidence by exe either.
    vault = win("Vault", "bitwarden.exe", FULL)
    assert harness.window_redaction(
        vault, screen_rect=SCREEN,
        expect_exe="bitwarden.exe")["action"] == "whole"


def test_exposed_unreadable_or_unredactable_still_withholds():
    target = win("Track - Artist", "spotify.exe",
                 [0, 0, 1000, 1080])
    unreadable = win("", "chrome.exe", [900, 0, 1920, 1080],
                     title_unknown=True)
    plan = harness.redaction_plan(
        [target, unreadable], screen_rect=SCREEN,
        expect_exe="spotify.exe")
    assert plan["withhold"] is True
    # The same unreadable window fully behind the target is
    # not in the shot and does not withhold it.
    behind = win("", "chrome.exe", [100, 100, 900, 900],
                 title_unknown=True)
    plan = harness.redaction_plan(
        [win("Track - Artist", "spotify.exe", FULL), behind],
        screen_rect=SCREEN, expect_exe="spotify.exe")
    assert plan["withhold"] is False
    assert plan["rects"] == []
    # Enumeration failure sentinel still withholds outright.
    broken = {"title": "", "exe": "", "rect": None,
              "enumeration_error": True}
    plan = harness.redaction_plan(
        [win("Track - Artist", "spotify.exe", FULL), broken],
        screen_rect=SCREEN, expect_exe="spotify.exe")
    assert plan["withhold"] is True


def test_band_window_behind_target_occluded():
    browser = win("How to tie knots - YouTube", "brave.exe",
                  FULL)
    target = win("Calculator", "calculatorapp.exe", FULL)
    plan = harness.redaction_plan(
        [target, browser], screen_rect=SCREEN)
    assert plan["rects"] == []
    assert plan["band_windows"] == 0
    assert plan["occluded_windows"] == 1


def test_rects_cover_union_of_strips():
    before = [(0, 0, 400, 1080), (400, 0, 1920, 200)]
    assert harness.rects_cover(before, [(0, 0, 1920, 200)])
    assert not harness.rects_cover(before, [(0, 0, 1920, 300)])
    assert harness.rects_cover(before, [])
    assert not harness.rects_cover([None], [])
    assert not harness.rects_cover(before, [None])


def test_many_stacked_windows_evidence_not_blank():
    # The overlay11 shape at scale: 26 background windows, one
    # declared target in front -> no whole-screen blackout.
    wins = [win("Track - Artist", "spotify.exe", FULL)]
    for i in range(26):
        wins.append(win(f"Window {i}", f"app{i}.exe", FULL))
    plan = harness.redaction_plan(
        wins, screen_rect=SCREEN, expect_exe="spotify.exe")
    assert plan["withhold"] is False
    assert plan["rects"] == []
    assert plan["occluded_windows"] == 26
