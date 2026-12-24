"""Overlay30 holdouts: final visual target, pre-existing app
attribution, same-song queue trap, pointer yield.

Generalised from smoke 20261221-233829 (pre-existing app with
no attributable delta and final exposed fraction 0; exact
track playing+advancing yet covered; next pressed through
15 same-song versions; pointer attributed user-moved).
Apps, songs, rects and wordings here appear nowhere in the
implementation.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

import pc_text20_tasks as harness
from friday.human.pointer_layout import PointerCommandGuard
from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.windows.app_launch import LaunchSpec, WindowInfoLite
from friday.windows.audio import MediaState

FRAME = "applicationframehost.exe"


class Rect:
    def __init__(self, left=0, top=0, width=300, height=40):
        self.left, self.top = left, top
        self._w, self._h = width, height

    def width(self):
        return self._w

    def height(self):
        return self._h


class FakeInfo:
    def __init__(self, name, role, rect):
        self.name = name
        self.control_type = role
        self.rectangle = rect


class FakeElement:
    def __init__(self, name, role="Button", on_invoke=None,
                 on_click=None, rect=None):
        self.element_info = FakeInfo(
            name, role, rect or Rect())
        self._on_invoke = on_invoke
        self._on_click = on_click
        self.methods = []

    def invoke(self):
        self.methods.append("invoke")
        if self._on_invoke:
            self._on_invoke()
        elif self._on_click:
            self._on_click()

    def click_input(self):
        self.methods.append("click_input")
        if self._on_click:
            self._on_click()

    def double_click_input(self):
        self.methods.append("double_click_input")
        if self._on_click:
            self._on_click()

    def select(self):
        self.methods.append("select")
        if self._on_invoke:
            self._on_invoke()


class FakeWindow:
    def __init__(self):
        self.elements = []

    def exists(self, timeout=0):
        return True

    def window_text(self):
        return "MelodyBox"

    def set_focus(self):
        pass

    def descendants(self):
        return list(self.elements)

    def rectangle(self):
        return Rect(0, 0, 1400, 900)


class FakeDesktop:
    def __init__(self, window):
        self._window = window

    def window(self, handle=None, title_re=None):
        return self._window

    def active(self):
        return self._window


class FakeAudio:
    def __init__(self, media, on_next=None):
        self.media_state = media
        self.on_next = on_next
        self.actions = []

    def now_playing(self, prefer_app=""):
        return self.media_state

    def media(self, action, prefer_app=""):
        self.actions.append(action)
        if action == "next" and self.on_next:
            self.on_next()
        elif action == "play":
            self.media_state.playing = True
        elif action == "pause":
            self.media_state.playing = False
        return "evidence: playback"

    def advance(self, seconds):
        media = self.media_state
        if media.playing and media.position_s is not None:
            media.position_s += seconds


def make_surface(windows, audio=None, window=None, focuser=None,
                 launcher=None, resolver=None):
    now = [0.0]
    audio = audio or FakeAudio(MediaState(
        "Quiet Harbor", "The Larkspur Trio", True,
        "Spotify.exe", position_s=30.0, duration_s=240.0,
        album="Northbound"))

    def sleeper(seconds):
        now[0] += seconds
        audio.advance(seconds)

    surface = DesktopSurface(
        desktop_factory=lambda: FakeDesktop(window or FakeWindow()),
        launcher=launcher or (
            lambda target, argument="", approved_target=None:
            "opened"),
        window_lister=lambda: list(windows),
        audio=audio, sleeper=sleeper, clock=lambda: now[0],
        window_focuser=focuser, app_resolver=resolver)
    return surface, audio, now


def bring(windows, hwnd):
    """Focuser that foregrounds hwnd and raises it to front."""
    def focuser(target):
        if target != hwnd:
            return False
        chosen = [w for w in windows if w.hwnd == hwnd]
        rest = [w for w in windows if w.hwnd != hwnd]
        windows[:] = [replace(chosen[0], foreground=True)] + [
            replace(w, foreground=False) for w in rest]
        return True
    return focuser


# ------------------------------------------------ final visual / open
def test_preexisting_duplicate_windows_real_one_foregrounded():
    spec = LaunchSpec("Sketchpad", "sketchpad.exe", "exe",
                      ("sketchpad.exe",), ("sketchpad",), "test")
    windows = [
        WindowInfoLite(5, "Browser", 1, "browser.exe",
                       foreground=True, rect=(0, 0, 1600, 1000)),
        WindowInfoLite(6, "Sketchpad", 2, "sketchpad.exe",
                       minimized=True, rect=(0, 0, 200, 200)),
        WindowInfoLite(7, "Sketchpad", 3, "sketchpad.exe",
                       rect=(100, 100, 1000, 800)),
    ]
    launched = []
    surface, _a, _n = make_surface(
        windows, focuser=bring(windows, 7),
        launcher=lambda *a, **k: launched.append(a) or "opened",
        resolver=lambda target: spec)
    out = surface.open("Sketchpad")
    assert launched == []
    assert "brought to foreground" in out
    assert "identity delta: hwnd=7" in out
    assert "preexisting=1 new_window=0 foreground 0->1" in out
    assert "exposed=1.00" in out
    assert windows[0].hwnd == 7 and windows[0].foreground


def test_preexisting_foreground_but_covered_recovered():
    spec = LaunchSpec("Ledger", "ledger.exe", "exe",
                      ("ledger.exe",), ("ledger",), "test")
    windows = [
        WindowInfoLite(5, "Browser", 1, "browser.exe",
                       rect=(0, 0, 1600, 1000)),
        WindowInfoLite(7, "Ledger", 3, "ledger.exe",
                       foreground=True, rect=(100, 100, 1000, 800)),
    ]
    surface, _a, _n = make_surface(
        windows, focuser=bring(windows, 7),
        resolver=lambda target: spec)
    out = surface.open("Ledger")
    assert "already open and foreground" in out
    assert "exposed=1.00" in out


def test_preexisting_covered_unrecoverable_never_faked():
    spec = LaunchSpec("Ledger", "ledger.exe", "exe",
                      ("ledger.exe",), ("ledger",), "test")
    windows = [
        WindowInfoLite(5, "Browser", 1, "browser.exe",
                       foreground=True, rect=(0, 0, 1600, 1000)),
        WindowInfoLite(7, "Ledger", 3, "ledger.exe",
                       rect=(100, 100, 1000, 800)),
    ]
    launched = []
    surface, _a, _n = make_surface(
        windows, focuser=lambda hwnd: False,
        launcher=lambda *a, **k: launched.append(a) or "opened",
        resolver=lambda target: spec)
    out = surface.open("Ledger")
    assert launched == []  # no duplicate to chase foreground
    assert "foreground not verified" in out
    assert "NOT verified exposed" in out
    assert "exposed=0.00" in out


def test_launched_window_identity_delta_and_exposed():
    spec = LaunchSpec("Sketchpad", "sketchpad.exe", "exe",
                      ("sketchpad.exe",), ("sketchpad",), "test")
    windows = [WindowInfoLite(
        5, "Browser", 1, "browser.exe", foreground=True,
        rect=(0, 0, 1600, 1000))]

    def launcher(target, argument="", approved_target=None):
        windows.append(WindowInfoLite(
            9, "Sketchpad", 4, "sketchpad.exe",
            rect=(100, 100, 1000, 800)))
        return "opened"

    surface, _a, _n = make_surface(
        windows, focuser=bring(windows, 9), launcher=launcher,
        resolver=lambda target: spec)
    out = surface.open("Sketchpad")
    assert "new_window=1" in out and "preexisting=0" in out
    assert "exposed=1.00" in out
    assert windows[0].hwnd == 9


def test_exact_track_playing_but_covered_final_foreground():
    # Exact track already playing+advancing behind a browser:
    # done only once the media window is foreground+exposed.
    windows = [
        WindowInfoLite(5, "Browser", 1, "browser.exe",
                       foreground=True, rect=(0, 0, 1600, 1000)),
        WindowInfoLite(42, "Quiet Harbor - The Larkspur Trio",
                       2, "spotify.exe", rect=(0, 0, 1500, 950)),
    ]
    surface, _a, _n = make_surface(
        windows, focuser=bring(windows, 42))
    out = surface.media_control(
        "spotify_search_play",
        "Quiet Harbor by The Larkspur Trio")
    assert "Quiet Harbor" in out
    assert "media window foreground exposed=1.00" in out
    assert windows[0].hwnd == 42


# ------------------------------------------------------- queue trap
def version_audio():
    state = {"album": 0}

    def on_next():
        state["album"] += 1
        audio.media_state = MediaState(
            "Quiet Harbor", "The Larkspur Trio", True,
            "Spotify.exe", position_s=0.4, duration_s=240.0,
            album=f"Reissue {state['album']}")

    audio = FakeAudio(MediaState(
        "Quiet Harbor", "The Larkspur Trio", True,
        "Spotify.exe", position_s=90.0, duration_s=240.0,
        album="Northbound"), on_next=on_next)
    return audio


def spotify_windows():
    return [WindowInfoLite(
        42, "Quiet Harbor - The Larkspur Trio", 2,
        "spotify.exe", foreground=True, rect=(0, 0, 1500, 950))]


def test_next_queue_jump_first_different_track():
    audio = version_audio()
    window = FakeWindow()
    played = []

    def play_different():
        played.append(True)
        audio.media_state = MediaState(
            "Cedar Signal", "Moss & Pine", True,
            "Spotify.exe", position_s=0.4, duration_s=210.0,
            album="Field Notes")

    queue_rows = [
        FakeElement("Next up", "Text", rect=Rect(900, 100)),
        FakeElement(
            "Play Quiet Harbor by The Larkspur Trio", "Button",
            rect=Rect(900, 150)),
        FakeElement(
            "Play Quiet Harbor by The Larkspur Trio", "Button",
            rect=Rect(900, 210)),
        FakeElement(
            "Play Cedar Signal by Moss & Pine", "Button",
            on_invoke=play_different, rect=Rect(900, 270)),
        FakeElement(
            "Play Later Song by Someone Else", "Button",
            rect=Rect(900, 330)),
    ]
    window.elements = [
        FakeElement("Queue", "Button",
                    on_invoke=lambda: setattr(
                        window, "elements", queue_rows),
                    rect=Rect(1200, 850)),
        FakeElement("Next", "Button", rect=Rect(700, 850)),
    ]
    surface, _a, _n = make_surface(
        spotify_windows(), audio=audio, window=window,
        focuser=lambda hwnd: True)
    out = surface.media_control("next")
    assert played == [True]
    assert "Cedar Signal" in out
    assert "queue_jump=1" in out
    assert "version_skips=3" in out
    assert audio.actions.count("next") == 3


def test_next_context_change_when_queue_only_versions():
    audio = version_audio()
    window = FakeWindow()

    def play_different():
        audio.media_state = MediaState(
            "Winter Apiary", "The Larkspur Trio", True,
            "Spotify.exe", position_s=0.4, duration_s=200.0,
            album="Northbound")

    album_rows = [
        FakeElement("Northbound", "Text", rect=Rect(200, 100)),
        FakeElement(
            "Play Quiet Harbor by The Larkspur Trio", "Button",
            rect=Rect(200, 180)),
        FakeElement(
            "Play Winter Apiary by The Larkspur Trio", "Button",
            on_invoke=play_different, rect=Rect(200, 240)),
    ]
    queue_rows = [
        FakeElement("Next up", "Text", rect=Rect(900, 100)),
        FakeElement(
            "Play Quiet Harbor by The Larkspur Trio", "Button",
            rect=Rect(900, 160)),
        FakeElement("Northbound", "Button",
                    on_invoke=lambda: setattr(
                        window, "elements", album_rows),
                    rect=Rect(900, 850)),
    ]
    window.elements = [
        FakeElement("Queue", "Button",
                    on_invoke=lambda: setattr(
                        window, "elements", queue_rows),
                    rect=Rect(1200, 850)),
    ]
    surface, _a, _n = make_surface(
        spotify_windows(), audio=audio, window=window,
        focuser=lambda hwnd: True)
    out = surface.media_control("next")
    assert "Winter Apiary" in out
    assert "queue_jump=1" in out
    assert "context" in out


def test_queue_rows_reject_versions_and_actions():
    surface, _a, _n = make_surface(spotify_windows())
    before = MediaState(
        "Quiet Harbor", "The Larkspur Trio", True,
        "Spotify.exe", album="Northbound")
    elements = [
        FakeElement("Next up", "Text", rect=Rect(0, 0)),
        FakeElement("Add to queue", "Button", rect=Rect(0, 50)),
        FakeElement(
            "Play Quiet Harbor by The Larkspur Trio", "Button",
            rect=Rect(0, 100)),
        FakeElement(
            "Play Quiet Harbor by Another Singer", "Button",
            rect=Rect(0, 150)),
        FakeElement(
            "Play Cedar Signal by Moss & Pine", "Button",
            rect=Rect(0, 200)),
    ]
    rows = surface._queue_track_rows(elements, before)
    # Same base title by another artist is a version trap,
    # never a queue-jump target (overlay36).
    assert [row[1] for row in rows] == ["Cedar Signal"]


def test_ambiguous_queue_row_needs_vision():
    audio = version_audio()
    surface, _a, _n = make_surface(
        spotify_windows(), audio=audio,
        focuser=lambda hwnd: True)
    before = audio.media_state
    clicked = []
    row = FakeElement(
        "Mystery Tune", "ListItem",
        on_click=lambda: clicked.append(True),
        rect=Rect(0, 100))
    media, note = surface._activate_queue_rows(
        audio, before, [(row, "Mystery Tune", "", 1, True)],
        "next", surface._clock() + 30, "queue")
    assert media is None and clicked == []
    assert "tried=0" in note


# ------------------------------------------------------------ pointer
def test_pointer_intermediate_landings_not_user_moved():
    pos = [(100, 100)]
    guard = PointerCommandGuard(
        lambda: pos[-1], lambda p: pos.append(p))
    with guard:
        # JARVIS aims, glides, lands; aims again elsewhere.
        guard.expect((500, 300))
        for point in [(200, 150), (350, 225), (500, 300)]:
            guard.observe(point)
            pos.append(point)
        guard.expect((800, 600))
        for point in [(600, 400), (700, 500), (800, 600)]:
            guard.observe(point)
            pos.append(point)
    assert guard.attribution == "jarvis-returned"
    assert pos[-1] == (100, 100)  # restored to origin
    assert "landings=2" in guard.evidence


def test_pointer_user_glide_yields_and_attributed():
    pos = [(100, 100)]
    guard = PointerCommandGuard(
        lambda: pos[-1], lambda p: pos.append(p))
    with guard:
        guard.expect((500, 300))
        pos.append((500, 300))
        guard.observe((500, 300))
        # Human takes over: gradual glide away from every
        # JARVIS landing/corridor.
        for point in [(520, 420), (560, 560), (620, 720),
                      (700, 880)]:
            guard.observe(point)
            pos.append(point)
        assert guard.user_moved_now() is True
    assert guard.attribution == "user-moved"
    assert pos[-1] == (700, 880)  # never yanked back


def test_click_control_yields_coordinate_click_to_user():
    surface, _a, _n = make_surface(spotify_windows())
    pos = [(100, 100)]
    guard = PointerCommandGuard(
        lambda: pos[-1], lambda p: pos.append(p))
    guard.__enter__()
    try:
        for point in [(160, 220), (240, 360), (340, 520),
                      (460, 700)]:
            guard.observe(point)
            pos.append(point)
        surface._active_pointer_guard = guard
        hits = []
        ctrl = FakeElement(
            "Some Control", "Button",
            on_click=lambda: hits.append("coordinate"),
            rect=Rect(300, 200, 240, 44))
        ctrl.invoke = None
        ctrl.select = None
        assert surface._click_control(ctrl, owner_hwnd=42) \
            is False
        assert hits == []
        assert guard.yielded is True
    finally:
        surface._active_pointer_guard = None
        guard.__exit__(None, None, None)


# ------------------------------------------------------------- harness
def test_harness_declared_target_prefers_visible_sibling():
    wins = [
        {"hwnd": 5, "title": "Browser", "exe": "chrome.exe",
         "rect": [0, 0, 1600, 1000], "foreground": True},
        {"hwnd": 6, "title": "MelodyBox", "exe": "spotify.exe",
         "rect": [0, 0, 1500, 950]},
        {"hwnd": 7, "title": "MelodyBox mini",
         "exe": "spotify.exe", "rect": [1400, 700, 1900, 1000]},
    ]
    chosen = harness.choose_declared_target(
        wins, expect_exe="spotify.exe")
    assert chosen["hwnd"] == 6  # largest eligible first
    # When that exact window stays covered after a topmost
    # raise, the shot excludes it and judges the sibling
    # window of the same declared app instead.
    chosen = harness.choose_declared_target(
        wins, expect_exe="spotify.exe", exclude_hwnds={6})
    assert chosen["hwnd"] == 7
