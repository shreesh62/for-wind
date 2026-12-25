"""Overlay14 general holdouts.

Generalised failures, unseen songs/apps/rects throughout:
quick-search overlay activation semantics (Enter opens,
Shift+Enter plays the highlighted exact result), a same-named
playlist header that must never score as the track, budget
slices that must leave activation+verification time,
existing-app foreground/z-order attribution, an attributable
pause baseline, and visual evidence whose declared exposed
fraction matches the actual pixels.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

import pc_text20_tasks as harness
from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.windows.app_launch import WindowInfoLite
from friday.windows.audio import MediaState

SCREEN = (0, 0, 1920, 1080)
FULL = [0, 0, 1920, 1040]


# ---------------------------------------------------------------- fakes
class Rect:
    def __init__(self, left=300, top=200, width=240, height=44):
        self.left, self.top = left, top
        self._w, self._h = width, height

    def width(self):
        return self._w

    def height(self):
        return self._h


class FakeInfo:
    def __init__(self, name, role="", rect=None):
        self.name = name
        self.control_type = role
        self.rectangle = rect or Rect()


class FakeElement:
    def __init__(self, name, role="", on_invoke=None,
                 on_click=None, value="", rect=None,
                 selected=False):
        self.element_info = FakeInfo(name, role, rect)
        self._on_invoke = on_invoke
        self._on_click = on_click
        self.value = value
        self.methods = []
        self.selected = selected

    @property
    def iface_value(self):
        # Real UIA Edit/Document shape: the buffer is readable
        # through the Value pattern, mirroring ``value``.
        # Assignable so a test can model a pattern-less element.
        if "_iface_value" in self.__dict__:
            return self.__dict__["_iface_value"]
        return SimpleNamespace(CurrentValue=self.value)

    @iface_value.setter
    def iface_value(self, value):
        self.__dict__["_iface_value"] = value

    def click_input(self):
        self.methods.append("click_input")
        if self._on_click:
            self._on_click()

    def double_click_input(self):
        self.methods.append("double_click_input")
        if self._on_click:
            self._on_click()

    def invoke(self):
        self.methods.append("invoke")
        if self._on_invoke:
            self._on_invoke()
        elif self._on_click:
            self._on_click()

    def select(self):
        self.methods.append("select")
        if self._on_invoke:
            self._on_invoke()


class FakeWindow:
    def __init__(self):
        self.elements = []
        self.keys = []
        self.typed = []
        self.on_key = None
        self.on_scan = None

    def exists(self, timeout=0):
        return True

    def window_text(self):
        return "Spotify Free"

    def set_focus(self):
        pass

    def descendants(self):
        if self.on_scan:
            self.on_scan()
        return list(self.elements)

    def rectangle(self):
        return Rect(0, 0, 1400, 900)

    def type_keys(self, keys, with_spaces=False):
        self.keys.append(keys)
        if self.on_key:
            self.on_key(keys)
        if keys != "{ENTER}" and not keys.startswith("{") \
                and "^" not in keys and "+" not in keys:
            self.typed.append(keys)


class FakeDesktop:
    def __init__(self, window):
        self._window = window

    def window(self, handle=None, title_re=None):
        return self._window

    def active(self):
        return self._window


class FakeAudio:
    def __init__(self, media=None):
        self.media_state = media or MediaState(
            "Earlier Tune", "Earlier Singer", False,
            "Spotify.exe", position_s=94.0, duration_s=240.0)
        self.actions = []

    def now_playing(self, prefer_app=""):
        return self.media_state

    def media(self, action, prefer_app=""):
        self.actions.append(action)
        if action == "play":
            self.media_state.playing = True
        elif action == "pause":
            self.media_state.playing = False
        return "evidence: playback"

    def advance(self, seconds):
        media = self.media_state
        if media.playing and media.position_s is not None:
            media.position_s += seconds


def plays(audio, title, artist):
    def _play():
        audio.media_state = MediaState(
            title, artist, True, "Spotify.exe",
            position_s=0.4, duration_s=210.0)
    return _play


def make_surface(audio, window, budget=18.0):
    now = [0.0]

    def sleeper(seconds):
        now[0] += seconds
        audio.advance(seconds)

    windows = [WindowInfoLite(
        42, "Spotify Free", 2, "spotify.exe",
        foreground=True, rect=(0, 0, 1500, 950))]
    surface = DesktopSurface(
        desktop_factory=lambda: FakeDesktop(window),
        launcher=lambda target, argument="",
        approved_target=None: "opened",
        window_lister=lambda: list(windows),
        audio=audio, sleeper=sleeper, clock=lambda: now[0],
        spotify_budget_s=budget)
    return surface, now


def search_box():
    return FakeElement("What do you want to play?", "ComboBox")


# ------------------------------------------------- candidate identity
def test_collection_header_never_scores_as_track():
    parse = DesktopSurface._candidate_parse
    query = "Glass Meadow by The Ferns"
    # Playlist named after the track, bullet-joined, and its
    # Play control: collections, not the recording.
    assert parse("Glass Meadow\u2022The Ferns", "Text",
                 query)[0] == 0
    assert parse("Play Glass Meadow\u2022The Ferns", "Button",
                 query)[0] == 0
    # Heading role is a page title even spelled as a row.
    assert parse("Glass Meadow The Ferns", "Heading",
                 query)[0] == 0
    # The real rows still score, Track above Single, and a
    # playlist-labelled row is rejected.
    track = parse("Glass Meadow The Ferns Track",
                  "ListItem", query)[0]
    single = parse("Glass Meadow The Ferns Single",
                   "ListItem", query)[0]
    assert track > single > 0
    assert parse("Glass Meadow The Ferns Playlist",
                 "ListItem", query)[0] == 0


# ------------------------------------------------- overlay semantics
def test_overlay_highlighted_exact_plays_via_shift_enter():
    # Paused other track, exact result highlighted first in
    # the quick-search overlay: Shift+Enter plays it, Enter
    # (open) is never sent, no row click is needed.
    audio = FakeAudio()
    window = FakeWindow()
    track = FakeElement("Glass Meadow The Ferns Track",
                        "ListItem", selected=True)
    single = FakeElement("Glass Meadow The Ferns Single",
                         "ListItem")
    window.elements = [search_box(), track, single]

    def on_key(keys):
        if keys == "+{ENTER}":
            plays(audio, "Glass Meadow", "The Ferns")()

    window.on_key = on_key
    surface, _now = make_surface(audio, window)
    out = surface.media_control(
        "spotify_search_play", "Glass Meadow by The Ferns")
    assert "Glass Meadow" in out
    assert "+{ENTER}" in window.keys
    assert "{ENTER}" not in window.keys
    assert track.methods == [] and single.methods == []


def test_overlay_down_navigation_to_exact_track_row():
    # Single release highlighted first, exact Track second:
    # Down moves the highlight, selection is re-verified,
    # then Shift+Enter plays the track -- not the single.
    audio = FakeAudio()
    window = FakeWindow()
    single = FakeElement("Harbor Lights The Quays Single",
                         "ListItem", selected=True)
    track = FakeElement("Harbor Lights The Quays Track",
                        "ListItem")
    window.elements = [search_box(), single, track]
    played = []

    def on_key(keys):
        if keys == "{DOWN}":
            single.selected = False
            track.selected = True
        elif keys == "+{ENTER}":
            if track.selected:
                played.append("track")
                plays(audio, "Harbor Lights", "The Quays")()
            else:
                played.append("single")
                plays(audio, "Harbor Lights", "The Quays")()

    window.on_key = on_key
    surface, _now = make_surface(audio, window)
    out = surface.media_control(
        "spotify_search_play", "Harbor Lights by The Quays")
    assert "Harbor Lights" in out
    assert played == ["track"]
    assert window.keys.index("{DOWN}") < \
        window.keys.index("+{ENTER}")


def test_overlay_playlist_trap_not_played_exact_row_reached():
    # Same-named playlist highlighted first, other rows, exact
    # Track third: navigation reaches the exact row; the
    # playlist is never activated.
    audio = FakeAudio()
    window = FakeWindow()
    playlist = FakeElement(
        "Paper Lanterns\u2022Moss & Pine", "ListItem",
        selected=True,
        on_click=plays(audio, "Someone Else", "Other Band"),
        on_invoke=plays(audio, "Someone Else", "Other Band"))
    cover = FakeElement(
        "Paper Lanterns Cover Club Track", "ListItem")
    track = FakeElement("Paper Lanterns Moss & Pine Track",
                        "ListItem")
    rows = [playlist, cover, track]
    window.elements = [search_box()] + rows

    def on_key(keys):
        if keys == "{DOWN}":
            for i, row in enumerate(rows):
                if row.selected and i + 1 < len(rows):
                    row.selected = False
                    rows[i + 1].selected = True
                    break
        elif keys == "+{ENTER}":
            if track.selected:
                plays(audio, "Paper Lanterns", "Moss & Pine")()
            else:
                plays(audio, "Someone Else", "Other Band")()

    window.on_key = on_key
    surface, _now = make_surface(audio, window)
    out = surface.media_control(
        "spotify_search_play", "Paper Lanterns by Moss & Pine")
    assert "Paper Lanterns" in out
    assert audio.media_state.artist == "Moss & Pine"
    assert playlist.methods == []


def test_overlay_no_candidate_no_blind_keys():
    # Overlay exposes nothing exact: neither Enter (opens) nor
    # Shift+Enter (plays unverified) is sent blind; the
    # routine fails honestly and the paused track is untouched.
    audio = FakeAudio()
    window = FakeWindow()
    window.elements = [search_box()]
    surface, _now = make_surface(audio, window)
    with pytest.raises(SurfaceUnavailable):
        surface.media_control(
            "spotify_search_play",
            "Winter Cartography by Atlas June")
    assert "+{ENTER}" not in window.keys
    assert audio.media_state.title == "Earlier Tune"
    assert audio.media_state.playing is False


def test_slow_scans_still_leave_activation_and_verify_time():
    # Every accessibility scan is slow: the exact candidate
    # surfaces after its strategy slice, but activation and
    # GSMTC verification run on the overall budget.
    audio = FakeAudio()
    window = FakeWindow()
    track = FakeElement("Northern Arcade Pixel Parade Track",
                        "ListItem", selected=True)
    window.elements = [search_box(), track]
    surface, now = make_surface(audio, window, budget=12.0)

    def slow_scan():
        now[0] += 2.0

    window.on_scan = slow_scan

    def on_key(keys):
        if keys == "+{ENTER}":
            plays(audio, "Northern Arcade", "Pixel Parade")()

    window.on_key = on_key
    out = surface.media_control(
        "spotify_search_play",
        "Northern Arcade by Pixel Parade")
    assert "Northern Arcade" in out
    assert now[0] > 12.0 * 0.45  # past the first slice


# ------------------------------------------------- attribution
def _win(exe, z, foreground=False, title="App", hwnd=1):
    return {"title": title, "exe": exe, "hwnd": hwnd,
            "pid": hwnd, "z": z, "foreground": foreground,
            "rect": [0, 0, 800, 600], "class_name": ""}


def test_z_order_raise_attributes_existing_app():
    before = [_win("other.exe", 0, True, hwnd=9),
              _win("paint.exe", 8, hwnd=2)]
    after = [_win("rustyfiles.exe", 0, True, hwnd=3),
             _win("paint.exe", 1, hwnd=2)]
    events = harness.window_transitions(before, after)
    check = harness.delta_window_check(
        "paint_open", before, after, exe="paint.exe",
        events=events)
    assert check.ok is True
    assert "z-order" in check.evidence


def test_z_order_drift_stays_stale():
    before = [_win("paint.exe", 5, hwnd=2)]
    after = [_win("paint.exe", 4, hwnd=2)]
    check = harness.delta_window_check(
        "paint_open", before, after, exe="paint.exe",
        events=harness.window_transitions(before, after))
    assert check.ok is None  # UNVERIFIED, never a false pass


def test_neutral_baseline_never_picks_target_or_shell():
    wins = [
        _win("calculatorapp.exe", 0, True, "Calculator", 1),
        _win("explorer.exe", 1, title="", hwnd=2),
        _win("spotify.exe", 2, title="Music", hwnd=3),
    ]
    wins[1]["class_name"] = "Shell_TrayWnd"
    wins[2]["rect"] = [0, 0, 1200, 800]
    neutral = harness.choose_neutral_window(
        wins, "calculatorapp.exe,mspaint.exe,rustyfiles.exe")
    assert neutral is not None
    assert neutral["exe"] == "spotify.exe"


# ------------------------------------------------- pause baseline
def test_pause_baseline_decision_and_establish():
    assert harness.pause_baseline_decision(
        {"title": "x", "playing": True}) == "ready"
    assert harness.pause_baseline_decision(
        {"title": "x", "playing": False,
         "paused": True}) == "resume_first"
    assert harness.pause_baseline_decision(None) == "unavailable"
    assert harness.pause_baseline_decision(
        {"error": "boom"}) == "unavailable"

    states = iter([
        {"title": "Tune", "playing": False, "paused": True,
         "position_s": 10.0},
        {"title": "Tune", "playing": True, "paused": False,
         "position_s": 10.2},
        {"title": "Tune", "playing": True, "paused": False,
         "position_s": 11.0},
    ])
    state, note = harness.establish_playing_baseline(
        state_fn=lambda: next(states),
        transport_fn=lambda action: action == "play",
        sleep_fn=lambda s: None)
    assert state["playing"] is True
    assert "resumed" in note


def test_pause_baseline_unavailable_stays_unverified():
    state, note = harness.establish_playing_baseline(
        state_fn=lambda: None,
        transport_fn=lambda action: True,
        sleep_fn=lambda s: None)
    assert state is None
    check = harness.media_transition_check(
        "paused", state,
        {"title": "x", "playing": False, "paused": True},
        "paused")
    assert check.ok is None


# ------------------------------------------------- visual truth
def test_target_fraction_subtracts_redaction_over_target():
    # Foreground editor target, but an unknown window above
    # it gets whole-redacted over it: the claimed fraction
    # must match the black pixels, not claim 1.0.
    unknown = {"title": "Mystery", "exe": "mystery.exe",
               "rect": FULL, "hwnd": 5, "pid": 5,
               "class_name": "SomeClass"}
    target = {"title": "note-xyz.txt - Notepad",
              "exe": "notepad.exe", "rect": FULL,
              "hwnd": 6, "pid": 6, "foreground": True,
              "class_name": "", "tabs": ["note-xyz.txt"]}
    plan = harness.redaction_plan(
        [unknown, target], expect_title="note-xyz.txt",
        screen_rect=SCREEN)
    assert plan["withhold"] is False
    assert plan["target_foreground"] is True
    assert plan["target_visible_fraction"] < 0.5


def test_target_fraction_full_when_nothing_covers_it():
    target = {"title": "note-xyz.txt - Notepad",
              "exe": "notepad.exe", "rect": FULL,
              "hwnd": 6, "pid": 6, "foreground": True,
              "class_name": "", "tabs": ["note-xyz.txt"]}
    clutter = {"title": "Chat", "exe": "chat.exe",
               "rect": FULL, "hwnd": 7, "pid": 7,
               "class_name": ""}
    plan = harness.redaction_plan(
        [target, clutter], expect_title="note-xyz.txt",
        screen_rect=SCREEN)
    assert plan["target_visible_fraction"] == 1.0
