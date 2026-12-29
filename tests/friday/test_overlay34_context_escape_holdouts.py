"""Overlay34 holdouts: context escape survives raising clicks.

Generalised from smoke 20261222-031452: all four repeated
context phases died with "queue jump failed: " (empty-message
UIA click exception) before strong search/home phases could
succeed, and Home grids expose collection cards, not track
rows.  Tracks/cards here appear nowhere in implementation.
"""
from __future__ import annotations

from types import SimpleNamespace

from friday.human.surfaces import DesktopSurface
from friday.windows.app_launch import WindowInfoLite
from friday.windows.audio import MediaState


class FakeAudio:
    def __init__(self, media):
        self.media_state = media
        self.actions = []

    def now_playing(self, prefer_app=""):
        return self.media_state

    def media(self, action, prefer_app=""):
        self.actions.append(action)
        return "evidence: playback"

    def advance(self, seconds):
        if self.media_state.playing:
            self.media_state.position_s += seconds


def ctrl(name, role="Button", rect=(0, 0, 300, 120)):
    return SimpleNamespace(element_info=SimpleNamespace(
        name=name, control_type=role,
        rectangle=SimpleNamespace(
            left=rect[0], top=rect[1],
            right=rect[2], bottom=rect[3])))


def make_surface(audio):
    now = [0.0]

    def sleeper(seconds):
        now[0] += seconds
        audio.advance(seconds)

    return DesktopSurface(
        desktop_factory=lambda: None,
        launcher=lambda target, argument="",
        approved_target=None: "opened",
        window_lister=lambda: [WindowInfoLite(
            42, "MelodyBox", 2, "spotify.exe",
            foreground=True, rect=(0, 0, 1500, 950))],
        audio=audio, sleeper=sleeper, clock=lambda: now[0],
        window_focuser=lambda hwnd: True)


BEFORE = MediaState(
    "Harbour Lights", "The Paper Boats", True, "Spotify.exe",
    position_s=40.0, duration_s=200.0, album="North Pier")


def test_raising_queue_click_still_reaches_strong_phase():
    audio = FakeAudio(BEFORE)
    surface = make_surface(audio)
    surface._ensure_spotify_foreground = (
        lambda deadline=None, force=False: True)
    surface._spotify_elements = (
        lambda deadline=None, cap=0: (None, [ctrl("Queue")]))

    def raising_click(*args, **kwargs):
        raise RuntimeError("")  # empty-message UIA error

    surface._click_control = raising_click
    different = MediaState(
        "Glass Orchard", "The Paper Boats", True,
        "Spotify.exe", position_s=0.4, duration_s=190.0)
    surface._spotify_search_context_jump = (
        lambda audio_, before, deadline: (
            different, "search-artist rows different=1"))
    surface._spotify_home_context_jump = (
        lambda audio_, before, deadline: (None, "home none"))
    media, note = surface._spotify_queue_jump(
        audio, "next", BEFORE, deadline=1000.0, phase=0)
    assert media is different
    assert "queue click failed: RuntimeError" in note


def test_home_collection_card_opens_liked_not_traps():
    audio = FakeAudio(BEFORE)
    surface = make_surface(audio)
    elements = [
        ctrl("Harbour Lights by The Paper Boats 10Hrs"),
        ctrl("Go Premium - upgrade now"),
        ctrl("Liked Songs"),
    ]
    clicked = []
    surface._click_control = (
        lambda c, **kw: clicked.append(
            c.element_info.name) or True)
    surface._spotify_elements = (
        lambda deadline=None, cap=0: (None, [
            ctrl("Play Glass Orchard by The Paper Boats")]))
    different = MediaState(
        "Glass Orchard", "The Paper Boats", True,
        "Spotify.exe", position_s=0.4, duration_s=190.0)
    surface._activate_queue_rows = (
        lambda *a, **kw: (different, "rows verified"))
    media, note = surface._context_rows_jump(
        audio, BEFORE, deadline=1000.0, how="home-context",
        elements=elements)
    assert media is different
    assert clicked == ["Liked Songs"]
    assert "collection 'Liked Songs'" in note


def test_no_safe_collection_card_is_honest():
    audio = FakeAudio(BEFORE)
    surface = make_surface(audio)
    clicked = []
    surface._click_control = (
        lambda c, **kw: clicked.append(
            c.element_info.name) or True)
    media, note = surface._context_rows_jump(
        audio, BEFORE, deadline=1000.0, how="home-context",
        elements=[ctrl("Go Premium"),
                  ctrl("Harbour Lights playlist")])
    assert media is None
    assert clicked == []
    assert "no safe collection card" in note


def test_raising_row_click_tries_next_row():
    audio = FakeAudio(BEFORE)
    surface = make_surface(audio)
    rows = [
        (ctrl("Play First Song by Someone"), "First Song",
         "Someone", 3, False),
        (ctrl("Play Glass Orchard by The Paper Boats"),
         "Glass Orchard", "The Paper Boats", 3, False),
    ]
    calls = []

    def click(c, **kw):
        calls.append(c.element_info.name)
        if len(calls) == 1:
            raise RuntimeError("")
        return True

    surface._click_control = click
    different = MediaState(
        "Glass Orchard", "The Paper Boats", True,
        "Spotify.exe", position_s=0.4, duration_s=190.0)
    surface._verify_skip = (
        lambda audio_, action, before, budget_s=0: (
            "ok", different))
    surface._vision_after_skip = lambda action, media, before=None: True
    media, note = surface._activate_queue_rows(
        audio, BEFORE, rows, "next", deadline=1000.0,
        how="queue")
    assert media is different
    assert len(calls) == 2
