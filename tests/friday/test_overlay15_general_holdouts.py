"""Overlay15 general holdouts (unseen songs/shapes).

Overlay14 smoke failure shape, generalised: the exact result
was highlighted on screen in the quick-search overlay, yet the
routine reported no exact result and no search box, and the
overlay was still open over the results page at the end.  The
fakes here use a real children() tree (deep page subtree,
shallow overlay portal), split-field rows (title/artist/kind
as separate Text elements), an overlay edit named by the typed
query, focus-as-highlight, and an Escape that does not close
the overlay the first time.
"""
from __future__ import annotations

import pytest

from friday.human.surfaces import SurfaceUnavailable
from tests.friday.test_overlay14_general_holdouts import (
    FakeAudio, FakeElement, FakeWindow, Rect, make_surface, plays,
    search_box)


class Node(FakeElement):
    def __init__(self, name, role="", children=None, **kw):
        super().__init__(name, role, **kw)
        self._children = list(children or [])

    def children(self):
        return list(self._children)


class TreeWindow(FakeWindow):
    def __init__(self, roots):
        super().__init__()
        self._roots = roots

    def children(self):
        if self.on_scan:
            self.on_scan()
        return list(self._roots)

    def descendants(self):  # must not be the scan path
        raise AssertionError("descendants() materialised")

    def dismiss_overlay(self):
        # Playing from quick search dismisses the overlay in
        # the real app; settled verification requires it gone.
        def strip(node):
            node._children = [
                c for c in node._children
                if c.element_info.name not in (
                    "Navigate", "Enter Open",
                    "Shift Enter Play")]
            for c in node._children:
                if hasattr(c, "_children"):
                    strip(c)
        for root in self._roots:
            if hasattr(root, "_children"):
                strip(root)


def hint_row(top=180):
    return [
        Node("Navigate", "Text", rect=Rect(320, top, 90, 20)),
        Node("Enter Open", "Text", rect=Rect(560, top, 110, 20)),
        Node("Shift Enter Play", "Text",
             rect=Rect(760, top, 150, 20)),
    ]


def split_row(title, artist, kind, top):
    return [
        Node(title, "Text", rect=Rect(400, top, 300, 22)),
        Node(artist, "Text", rect=Rect(400, top + 26, 240, 20)),
        Node(kind, "Text", rect=Rect(860, top + 12, 70, 24)),
    ]


def overlay_tree(rows, box_name="What do you want to play?"):
    box = Node(box_name, "ComboBox", rect=Rect(300, 110, 700, 44))
    overlay = Node("", "Group",
                   children=[box] + hint_row() +
                   [el for row in rows for el in row])
    return overlay


def deep_page(n_texts=2400):
    # A huge deep page subtree: thousands of texts many levels
    # down, the shape that starved document-order scans.
    level = [Node(f"Page item {i}", "Text",
                  rect=Rect(60, 100 + i % 800, 200, 18))
             for i in range(n_texts)]
    for depth in range(7):
        level = [Node("", "Group", children=level[i:i + 40])
                 for i in range(0, len(level), 40)]
    return Node("", "Group", children=level)


def test_shallow_overlay_portal_not_starved_by_deep_page():
    audio = FakeAudio()
    overlay = overlay_tree([
        split_row("Copper Kettle", "June Harbor", "Track", 230),
        split_row("Copper Kettle", "June Harbor", "Single", 320),
    ])
    window = TreeWindow([deep_page(), overlay])
    def on_key(keys):
        if keys == "+{ENTER}":
            plays(audio, "Copper Kettle", "June Harbor")()
            window.dismiss_overlay()
    window.on_key = on_key
    surface, _now = make_surface(audio, window)
    out = surface.media_control(
        "spotify_search_play", "Copper Kettle by June Harbor")
    assert "Copper Kettle" in out
    assert "+{ENTER}" in window.keys
    assert "{ENTER}" not in window.keys


def test_split_field_playlist_trap_down_to_exact_track():
    audio = FakeAudio()
    rows = [
        split_row("Velvet Static", "The Low Fields", "Playlist", 230),
        split_row("Velvet Static", "The Low Fields", "Track", 320),
    ]
    window = TreeWindow([overlay_tree(rows)])
    focused = [rows[0][0]]
    rows[0][0].has_keyboard_focus = True

    def on_key(keys):
        if keys == "{DOWN}":
            rows[0][0].has_keyboard_focus = False
            rows[1][0].has_keyboard_focus = True
            focused[0] = rows[1][0]
        elif keys == "+{ENTER}":
            if focused[0] is rows[1][0]:
                plays(audio, "Velvet Static", "The Low Fields")()
            else:
                plays(audio, "Someone Else", "Other Band")()
            window.dismiss_overlay()

    window.on_key = on_key
    surface, _now = make_surface(audio, window)
    out = surface.media_control(
        "spotify_search_play", "Velvet Static by The Low Fields")
    assert "Velvet Static" in out
    assert audio.media_state.artist == "The Low Fields"
    assert window.keys.index("{DOWN}") < \
        window.keys.index("+{ENTER}")


def test_overlay_edit_named_by_query_is_the_search_box():
    audio = FakeAudio()
    overlay = overlay_tree(
        [split_row("Amber Relay", "North Parade", "Track", 230)],
        box_name="Amber Relay by North Parade")
    window = TreeWindow([overlay])
    def on_key(keys):
        if keys == "+{ENTER}":
            plays(audio, "Amber Relay", "North Parade")()
            window.dismiss_overlay()
    window.on_key = on_key
    surface, _now = make_surface(audio, window)
    out = surface.media_control(
        "spotify_search_play", "Amber Relay by North Parade")
    assert "Amber Relay" in out


def test_escape_verified_and_retried_until_overlay_closes():
    audio = FakeAudio()
    overlay = overlay_tree(
        [split_row("Paper Comet", "Iris Vale", "Track", 230)])
    page = Node("", "Group", children=[search_box()])
    window = TreeWindow([page, overlay])
    escapes = [0]

    def on_key(keys):
        if keys == "{ESC}":
            escapes[0] += 1
            if escapes[0] >= 2:  # first Escape is swallowed
                window._roots = [page]

    window.on_key = on_key
    surface, _now = make_surface(audio, window)
    surface._spotify_quick_search_open = True
    assert surface._close_quick_search_overlay() is True
    assert escapes[0] == 2
    assert surface._spotify_quick_search_open is False


def test_overlay_that_never_closes_keeps_overlay_semantics():
    audio = FakeAudio()
    overlay = overlay_tree(
        [split_row("Quiet Harbor", "Moss & Pine", "Track", 230)])
    window = TreeWindow([overlay])
    window.on_key = lambda keys: (
        plays(audio, "Quiet Harbor", "Moss & Pine")()
        if keys == "+{ENTER}" else None)
    surface, _now = make_surface(audio, window)
    surface._spotify_quick_search_open = True
    assert surface._close_quick_search_overlay() is False
    assert surface._spotify_quick_search_open is True
    # The still-open overlay remains usable: verified exact
    # highlighted row plays via its advertised shortcut.
    clicked = surface._click_track_row(
        "Quiet Harbor by Moss & Pine", wait_polls=2)
    assert clicked is not None and clicked[0] == "overlay_play"


def test_media_scan_truncation_is_reported_not_silent():
    audio = FakeAudio()
    window = TreeWindow([deep_page(600)])
    surface, _now = make_surface(audio, window)
    rows, truncated = surface._collect_controls_ex(
        window, cap=50, prune_content=False,
        priority_mode="media")
    assert len(rows) == 50
    assert truncated is True


def test_split_field_wrong_artist_never_synthesised():
    audio = FakeAudio()
    overlay = overlay_tree([
        split_row("Golden Hour", "Cover Club", "Track", 230),
        split_row("Golden Hour", "Tribute Band", "Track", 320),
    ])
    window = TreeWindow([overlay])
    surface, _now = make_surface(audio, window)
    with pytest.raises(SurfaceUnavailable):
        surface.media_control(
            "spotify_search_play", "Golden Hour by Real Singer")
    assert "+{ENTER}" not in window.keys
    assert audio.media_state.title == "Earlier Tune"
