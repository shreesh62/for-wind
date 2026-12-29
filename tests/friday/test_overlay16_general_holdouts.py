"""Overlay16 general holdouts (unseen songs/documents/shapes).

Two smoke failure shapes, generalised:

T02: the exact result was highlighted in quick search with
the play shortcut advertised, yet the routine failed on a
promo/upsell modal whose dismiss did not close -- candidate
ranking never ran, and whole-window promo detection could
manufacture a modal out of unrelated chrome.  A promo behind
or alongside quick search must not prevent exact candidate
activation; only the safe dismiss is ever clicked, never the
purchase CTA; a modal that owns the keyboard still blocks
the shortcut.

T10: every end-state check passed but visual evidence was
UNVERIFIED -- settled shots withheld on privacy
re-verification with no retake, and the reopened exact
editor foreground yet exposed ~0.002 with a blank crop.
Settled shots bring the exact target forward, escalate to a
topmost hold before capturing a known-blank crop, retake
bounded times under fresh privacy plans, and judge the
exact window that was raised.  Redaction is not weakened:
withheld captures are never saved.
"""
from __future__ import annotations

import pytest

import pc_text20_tasks as harness
from friday.human.surfaces import SurfaceUnavailable
from tests.friday.test_overlay14_general_holdouts import (
    FakeAudio, FakeElement, FakeWindow, Rect, make_surface,
    plays, search_box)
from tests.friday.test_overlay15_general_holdouts import (
    Node, TreeWindow, overlay_tree, split_row)

SCREEN = (0, 0, 1920, 1080)
FULL = [0, 0, 1920, 1040]


def promo_cluster(dismiss_on_click=None, left=1050, top=640):
    """Co-located offer + purchase + safe dismiss."""
    offer = FakeElement(
        "Limited time: Plus plan with ad-free listening",
        "Text", rect=Rect(left, top, 420, 30))
    purchase = FakeElement(
        "Get Plus", "Button", rect=Rect(left, top + 60, 180, 44))
    dismiss = FakeElement(
        "No thanks", "Button", on_click=dismiss_on_click,
        rect=Rect(left + 220, top + 60, 180, 44))
    return [offer, purchase, dismiss], purchase, dismiss


def hint_elements(top=180):
    return [
        FakeElement("Navigate", "Text",
                    rect=Rect(320, top, 90, 20)),
        FakeElement("Enter Open", "Text",
                    rect=Rect(560, top, 110, 20)),
        FakeElement("Shift Enter Play", "Text",
                    rect=Rect(760, top, 150, 20)),
    ]


# ------------------------------------------------------------- T02 shape
def test_stuck_promo_alongside_quick_search_exact_plays():
    audio = FakeAudio()
    window = FakeWindow()
    box = FakeElement("What do you want to play?", "ComboBox",
                      rect=Rect(300, 110, 700, 44))
    exact = FakeElement(
        "Marble Orchard The Wrens Track", "ListItem",
        selected=True, rect=Rect(400, 230, 560, 52))
    cluster, purchase, dismiss = promo_cluster()  # stuck
    window.elements = [box] + hint_elements() + [exact] + cluster
    def on_key(keys):
        if keys == "+{ENTER}":
            plays(audio, "Marble Orchard", "The Wrens")()
            window.elements = [
                e for e in window.elements
                if e.element_info.name not in (
                    "Navigate", "Enter Open",
                    "Shift Enter Play")]
    window.on_key = on_key
    surface, _now = make_surface(audio, window)
    out = surface.media_control(
        "spotify_search_play", "Marble Orchard by The Wrens")
    assert "Marble Orchard" in out
    assert "+{ENTER}" in window.keys
    assert purchase.methods == []
    # Safe dismiss tried once (invoke, then click), not
    # re-clicked on every strategy/poll once known stuck.
    assert dismiss.methods == ["invoke", "click_input"]


def test_split_field_exact_with_stuck_promo_alongside():
    audio = FakeAudio()
    rows = [split_row("Cedar Postcard", "Alma Reyes",
                      "Track", 230)]
    rows[0][0].has_keyboard_focus = True
    overlay = overlay_tree(rows)
    promo = Node("", "Group", children=[
        Node("Special offer: Plus plan, ad-free", "Text",
             rect=Rect(1180, 700, 420, 30)),
        Node("Get Plus", "Button",
             rect=Rect(1180, 750, 180, 44)),
        Node("No thanks", "Button",
             rect=Rect(1400, 750, 180, 44)),
    ])
    window = TreeWindow([overlay, promo])
    def on_key(keys):
        if keys == "+{ENTER}":
            plays(audio, "Cedar Postcard", "Alma Reyes")()
            window.dismiss_overlay()
    window.on_key = on_key
    surface, _now = make_surface(audio, window)
    out = surface.media_control(
        "spotify_search_play", "Cedar Postcard by Alma Reyes")
    assert "Cedar Postcard" in out
    assert "+{ENTER}" in window.keys


def test_phantom_promo_composite_is_not_a_modal():
    # Upsell entry, banner close and a "message" pane in
    # three different corners: no co-located modal exists,
    # so nothing is dismissed and nothing blocks.
    audio = FakeAudio()
    window = FakeWindow()
    window.elements = [
        FakeElement("Explore Premium", "Button",
                    rect=Rect(40, 620, 220, 40)),
        FakeElement("Close sidebar", "Button",
                    rect=Rect(40, 90, 180, 40)),
        FakeElement("Message", "Pane",
                    rect=Rect(40, 200, 260, 300)),
        FakeElement("Close", "Button",
                    rect=Rect(1500, 70, 90, 36)),
        FakeElement("Premium", "Text",
                    rect=Rect(40, 560, 160, 28)),
    ]
    surface, _now = make_surface(audio, window)
    assert surface._promo_dismiss_control(
        window.elements) is None


def test_hidden_promo_is_not_blocking():
    audio = FakeAudio()
    window = FakeWindow()
    cluster, _purchase, _dismiss = promo_cluster()
    for el in cluster:
        el.is_visible = False
    window.elements = cluster
    surface, _now = make_surface(audio, window)
    assert surface._promo_dismiss_control(
        window.elements) is None


def test_dismiss_verified_by_identity_despite_chrome():
    # The real modal closes; unrelated upsell chrome remains
    # in the window.  Verified close keys on the clicked
    # control's identity, so this is a successful dismiss.
    audio = FakeAudio()
    window = FakeWindow()
    cluster, purchase, dismiss = promo_cluster()
    chrome = [
        FakeElement("Explore Premium", "Button",
                    rect=Rect(40, 620, 220, 40)),
        FakeElement("Close sidebar", "Button",
                    rect=Rect(40, 90, 180, 40)),
    ]

    def close_modal():
        window.elements = list(chrome)

    dismiss._on_click = close_modal
    window.elements = cluster + chrome
    surface, _now = make_surface(audio, window)
    assert surface._dismiss_spotify_promo() is True
    assert dismiss.methods == ["invoke"]
    assert purchase.methods == []


def test_promo_owning_keyboard_blocks_shortcut():
    # Exact row present, but the modal's dismiss holds
    # keyboard focus and covers the row: Shift+Enter could
    # land on the modal, so it is never sent.
    audio = FakeAudio()
    window = FakeWindow()
    box = FakeElement("What do you want to play?", "ComboBox",
                      rect=Rect(300, 110, 700, 44))
    exact = FakeElement(
        "Velvet Quarry June Harbor Track", "ListItem",
        rect=Rect(400, 230, 560, 52))
    cluster, purchase, dismiss = promo_cluster(
        left=420, top=210)
    dismiss.has_keyboard_focus = True
    window.elements = [box] + hint_elements() + [exact] + cluster
    surface, _now = make_surface(audio, window)
    surface._spotify_quick_search_open = True
    with pytest.raises(SurfaceUnavailable, match="promo"):
        surface._click_track_row(
            "Velvet Quarry by June Harbor", wait_polls=3)
    assert "+{ENTER}" not in window.keys
    assert purchase.methods == []


def test_exact_play_control_invoked_despite_stuck_promo():
    audio = FakeAudio()
    window = FakeWindow()
    exact = FakeElement(
        "Play Harbor Lantern by The Quays", "Button",
        on_click=plays(audio, "Harbor Lantern", "The Quays"),
        rect=Rect(400, 300, 420, 48))
    cluster, purchase, _dismiss = promo_cluster()
    window.elements = [search_box(), exact] + cluster
    surface, _now = make_surface(audio, window)
    clicked = surface._click_track_row(
        "Harbor Lantern by The Quays", wait_polls=3)
    assert clicked is not None and clicked[0] == "play"
    assert exact.methods == ["invoke"]
    assert purchase.methods == []


def test_wrong_artist_with_stuck_promo_never_plays():
    audio = FakeAudio()
    window = FakeWindow()
    box = FakeElement("What do you want to play?", "ComboBox",
                      rect=Rect(300, 110, 700, 44))
    wrong = FakeElement(
        "Paper Comet Cover Club Track", "ListItem",
        selected=True, rect=Rect(400, 230, 560, 52))
    cluster, purchase, dismiss = promo_cluster()
    window.elements = [box] + hint_elements() + [wrong] + cluster
    surface, _now = make_surface(audio, window)
    surface._spotify_quick_search_open = True
    with pytest.raises(SurfaceUnavailable, match="promo"):
        surface._click_track_row(
            "Paper Comet by Iris Vale", wait_polls=3)
    assert "+{ENTER}" not in window.keys
    assert purchase.methods == []
    assert dismiss.methods == ["invoke", "click_input"]


def test_search_box_widens_on_truncated_scan():
    audio = FakeAudio()
    window = FakeWindow()
    surface, _now = make_surface(audio, window)
    box = search_box()
    caps = []

    def fake_elements(deadline=None, cap=1200):
        caps.append(cap)
        surface._spotify_last_scan_truncated = cap < 2600
        return window, ([] if cap < 2600 else [box])

    surface._spotify_elements = fake_elements
    assert surface._find_search_box() is box
    assert caps == [1200, 2600]


def test_overlay_close_hints_absent_truncated_widens():
    audio = FakeAudio()
    window = FakeWindow()
    surface, _now = make_surface(audio, window)
    surface._spotify_quick_search_open = True
    hints = hint_elements()
    scans = iter([
        ([], True),      # initial: truncated, hints unseen
        (hints, False),  # after Escape: overlay still open
        ([], False),     # after toggle: complete, hints gone
    ])

    def fake_elements(deadline=None, cap=1200):
        elements, truncated = next(scans)
        surface._spotify_last_scan_truncated = truncated
        return window, elements

    surface._spotify_elements = fake_elements
    # Truncated scan is unknown, never read as closed; only
    # the final complete scan verifies the close.  Bounded
    # recovery may use Escape and/or the toggle chord.
    assert surface._close_quick_search_overlay() is True
    assert surface._spotify_quick_search_open is False
    assert "{ESC}" in window.keys


# ------------------------------------------------------------- T10 shape
def win(title, exe, rect, **kw):
    return {"title": title, "exe": exe, "rect": rect, **kw}


def _bare_harness(tmp_path):
    h = harness.Harness.__new__(harness.Harness)
    h.shots = tmp_path / "screenshots"
    h.shots.mkdir(parents=True)
    h.shots_taken = []
    h._exe_cache = {}
    h.logs = []
    h.log = lambda kind, **kw: h.logs.append((kind, kw))
    return h


def _saving_screenshot(calls):
    from PIL import Image

    def fake_screenshot(path, redact_rects=(), verify=None,
                        screen_rect=None):
        calls.append(path)
        if verify is not None and not verify():
            return None  # withheld: nothing saved
        Image.new("RGB", (1920, 1080), (30, 30, 60)).save(path)
        return "digest"

    return fake_screenshot


def test_choose_exact_editor_over_foreground_generic():
    generic = win("Untitled - Notepad", "notepad.exe", FULL,
                  foreground=True, hwnd=11)
    exact = win("field-notes-abc.txt - Notepad",
                "notepad.exe", FULL, hwnd=22)
    chosen = harness.choose_declared_target(
        [generic, exact],
        expect_title="field-notes-abc.txt")
    assert chosen["hwnd"] == 22


def test_plan_judges_exact_hwnd_not_best_declared():
    cover = win("Calculator", "calculatorapp.exe", FULL,
                foreground=True, hwnd=1)
    exact = win("field-notes-abc.txt - Notepad",
                "notepad.exe", FULL, hwnd=22)
    copy = win("field-notes-abc.txt - Notepad",
               "notepad.exe", [0, 0, 800, 600], hwnd=33)
    plan = harness.redaction_plan(
        [copy, cover, exact], screen_rect=SCREEN,
        expect_title="field-notes-abc.txt", target_hwnd=22)
    assert plan["target_visible_fraction"] < 0.5
    plan_best = harness.redaction_plan(
        [copy, cover, exact], screen_rect=SCREEN,
        expect_title="field-notes-abc.txt")
    assert plan_best["target_visible_fraction"] >= 0.5


def test_settled_shot_privacy_reverify_retakes_fresh_plan(
        tmp_path, monkeypatch):
    h = _bare_harness(tmp_path)
    cover = win("Calculator", "calculatorapp.exe",
                [200, 100, 1500, 1000], foreground=True,
                hwnd=77)
    target = win("field-notes-abc.txt - Notepad",
                 "notepad.exe", FULL, hwnd=22)
    private = win("diary.md - Notepad", "notepad.exe",
                  [100, 100, 900, 700], hwnd=99)
    target_fg = dict(target, foreground=True)
    cover_bg = dict(cover, foreground=False)
    enumerations = iter([
        [cover, target],          # choose + bring
        [target_fg, cover_bg],    # plan
        [private, target_fg],     # verify: desktop changed
        [target_fg, cover_bg],    # retake plan
        [target_fg, cover_bg],    # retake verify
    ])
    monkeypatch.setattr(
        harness, "windows",
        lambda *a, **k: next(enumerations))
    monkeypatch.setattr(
        harness, "virtual_screen_rect", lambda: SCREEN)
    brought = []
    monkeypatch.setattr(
        harness, "bring_window_forward",
        lambda hwnd, raise_above_topmost=False:
        brought.append(hwnd) or (True, "foreground"))
    calls = []
    monkeypatch.setattr(
        harness, "screenshot", _saving_screenshot(calls))
    out = h.shot("reopened",
                 expect_title="field-notes-abc.txt",
                 bring_target_forward=True)
    assert out is not None and out.exists()
    assert brought == [22]
    assert len(calls) == 2  # withheld capture + fresh retake
    rec = h.shots_taken[-1]
    assert rec["privacy_retakes"] == 1
    assert rec["target_hwnd"] == 22
    assert rec["target_content_visible"] is True


def test_settled_shot_topmost_hold_before_blank_capture(
        tmp_path, monkeypatch):
    # Exact editor foreground but a topmost private window
    # covers it: plan fraction ~0.  Escalate to a topmost
    # hold and retake before capturing the blank crop; the
    # hold is cleared after capture.
    h = _bare_harness(tmp_path)
    cover = win("diary.md - Notepad", "notepad.exe", FULL,
                hwnd=99)
    target = win("field-notes-abc.txt - Notepad",
                 "notepad.exe", FULL, foreground=True,
                 hwnd=22)
    state = {"wins": [cover, target]}
    monkeypatch.setattr(
        harness, "windows",
        lambda *a, **k: list(state["wins"]))
    monkeypatch.setattr(
        harness, "virtual_screen_rect", lambda: SCREEN)
    raises = []

    def fake_bring(hwnd, raise_above_topmost=False):
        raises.append((hwnd, raise_above_topmost))
        state["wins"] = [target, cover]
        return True, "foreground_topmost_hold"

    monkeypatch.setattr(
        harness, "bring_window_forward", fake_bring)
    cleared = []
    monkeypatch.setattr(
        harness, "clear_window_topmost",
        lambda hwnd: cleared.append(hwnd) or True)
    calls = []
    monkeypatch.setattr(
        harness, "screenshot", _saving_screenshot(calls))
    out = h.shot("reopened",
                 expect_title="field-notes-abc.txt",
                 bring_target_forward=True)
    assert out is not None and out.exists()
    assert raises == [(22, True)]
    assert len(calls) == 1  # no blank capture first
    assert cleared == [22]
    rec = h.shots_taken[-1]
    assert rec["target_visual_retry"] is True
    assert rec["target_visible_fraction"] >= 0.9
    assert rec["target_content_visible"] is True


def test_settled_shot_withheld_never_saved_bounded(
        tmp_path, monkeypatch):
    # Privacy re-verification keeps failing: bounded
    # retakes, no file ever saved, honest withheld record.
    h = _bare_harness(tmp_path)
    target = win("field-notes-abc.txt - Notepad",
                 "notepad.exe", FULL, foreground=True,
                 hwnd=22)
    private = win("diary.md - Notepad", "notepad.exe",
                  [100, 100, 900, 700], hwnd=99)
    state = {"n": 0}

    def fake_windows(*a, **k):
        state["n"] += 1
        # Plan sees the clean desktop; verification always
        # sees a new private window the plan cannot cover.
        return [target] if state["n"] % 2 == 1 \
            else [private, target]

    monkeypatch.setattr(harness, "windows", fake_windows)
    monkeypatch.setattr(
        harness, "virtual_screen_rect", lambda: SCREEN)
    calls = []
    monkeypatch.setattr(
        harness, "screenshot", _saving_screenshot(calls))
    out = h.shot("reopened",
                 expect_title="field-notes-abc.txt",
                 bring_target_forward=True)
    assert out is None
    assert not (h.shots / "reopened.png").exists()
    assert len(calls) == 9  # bounded retakes (overlay32 ladder)
    rec = h.shots_taken[-1]
    assert rec["valid"] is False
    assert "withheld" in rec["reason"]
    check = harness.visual_evidence_check(h.shots_taken)
    assert check.ok is None  # UNVERIFIED, never a pass
