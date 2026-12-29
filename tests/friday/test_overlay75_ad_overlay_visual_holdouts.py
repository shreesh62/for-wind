"""Overlay75 holdouts: exact-play under ad, overlay close
that actually closes, final-visual recovery.

Generalised from overlay74 PC smoke (installer 85 green,
smoke 1 PASS / 1 FAIL / 2 UNVERIFIED): T02 exact-play
errored SurfaceUnavailable ending on a paused advertisement
with quick-search still open; T03 next actually changed
track but the leftover overlay failed visual verification;
T01 foreground target exposed 0.4928, just under threshold.
Songs/artists/apps here are unseen; no test-specific logic.
"""
from __future__ import annotations

import pytest

from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.windows.app_launch import WindowInfoLite
from friday.windows.audio import MediaState


def media(title, artist, album="First Pressing", pos=40.0,
          dur=214.0, playing=True, **kw):
    return MediaState(title, artist, playing, "Spotify.exe",
                      position_s=pos, duration_s=dur,
                      album=album, **kw)


class Rect:
    def __init__(self, left=0, top=0, width=300, height=40):
        self.left, self.top = left, top
        self._w, self._h = width, height

    def width(self):
        return self._w

    def height(self):
        return self._h


class _Info:
    def __init__(self, name, role, rect):
        self.name = name
        self.control_type = role
        self.rectangle = rect


class FakeElement:
    def __init__(self, name, role="Text", rect=None):
        self.element_info = _Info(name, role, rect or Rect())


class FakeAudio:
    def __init__(self, state, on_next=None):
        self.media_state = state
        self.on_next = on_next
        self.actions = []

    def now_playing(self, prefer_app=""):
        return self.media_state

    def media(self, action, prefer_app="", text=""):
        self.actions.append(action)
        if action == "play":
            self.media_state.playing = True
        if action == "next" and self.on_next:
            self.on_next()
        return "evidence: playback"

    def advance(self, seconds):
        m = self.media_state
        if m.playing and m.position_s is not None:
            m.position_s += seconds


def make_surface(audio, windows=None, **kw):
    now = [0.0]

    def sleeper(seconds):
        now[0] += seconds
        audio.advance(seconds)

    surface = DesktopSurface(
        desktop_factory=lambda: None,
        launcher=lambda target, argument="",
        approved_target=None: "opened",
        window_lister=lambda: windows or [WindowInfoLite(
            42, "MelodyBox", 2, "spotify.exe",
            foreground=True, rect=(0, 0, 1500, 950))],
        audio=audio, sleeper=sleeper, clock=lambda: now[0],
        window_focuser=lambda hwnd: True, **kw)
    surface._dismiss_spotify_promo = lambda deadline=None: None
    surface._click_ad_skip_if_offered = (
        lambda deadline=None: False)
    surface._ensure_spotify_foreground = (
        lambda deadline=None, force=False: setattr(
            surface, "_spotify_foreground_state",
            "foreground"))
    surface._spotify_foreground_state = "foreground"
    surface.keys = []
    surface.typed = []
    surface.press_key = lambda key: surface.keys.append(key)
    surface.type_text = (
        lambda element, text: surface.typed.append(text))
    return surface


def test_split_hint_elements_prove_overlay_open():
    audio = FakeAudio(media("Cedar Almanac", "June Harbor"))
    surface = make_surface(audio)
    elements = [
        FakeElement("", "Edit", Rect(400, 100, 600, 40)),
        FakeElement("Shift+Enter", "Text"),
        FakeElement("Play", "Text"),
        FakeElement("Enter", "Text"),
        FakeElement("Open", "Text"),
        FakeElement("Navigate", "Text"),
    ]
    assert surface._overlay_hints_present(elements) is True
    # Ordinary page text with only one hint word is not proof.
    assert surface._overlay_hints_present(
        [FakeElement("Play", "Text"),
         FakeElement("Open", "Text")]) is False


def test_close_unknown_flag_open_toggle_late_rung_closes():
    # Scan truncated, hints unseen: Escape rungs fail to
    # verify, then the toggle rung (flag says we opened it)
    # closes it and a complete rescan proves absent.
    audio = FakeAudio(media("Cedar Almanac", "June Harbor"))
    surface = make_surface(audio)
    surface._spotify_quick_search_open = True
    state = {"open": True}

    def elements(deadline=None, cap=2000):
        surface._spotify_last_scan_truncated = state["open"]
        return None, []

    surface._spotify_elements = elements

    def press(key):
        surface.keys.append(key)
        if key == "ctrl+k":
            state["open"] = False

    surface.press_key = press
    assert surface._close_quick_search_overlay() is True
    assert surface.keys == ["Escape", "Escape", "ctrl+k"]
    assert surface._spotify_quick_search_open is False


def test_navigate_ctrl_k_reuses_already_open_overlay():
    audio = FakeAudio(media("Cedar Almanac", "June Harbor"))
    surface = make_surface(audio)
    surface._require_spotify_foreground_for_typing = (
        lambda deadline: None)
    surface._quick_search_already_open = (
        lambda deadline=None: True)
    surface._wait_for_spotify_search_box = (
        lambda timeout_polls=6, deadline=None: None)
    surface._verify_typed_query = (
        lambda box, text, deadline=None: None)
    surface._spotify_navigate_ctrl_k(
        "Cedar Almanac by June Harbor",
        deadline=surface._clock() + 10)
    assert "ctrl+k" not in surface.keys
    assert surface.typed == ["Cedar Almanac by June Harbor"]
    assert surface._spotify_quick_search_open is True


def test_search_play_error_closes_leftover_overlay():
    audio = FakeAudio(media("Cedar Almanac", "June Harbor"))
    surface = make_surface(audio)
    surface._spotify_search_play_inner = (
        lambda audio_, query: (_ for _ in ()).throw(
            SurfaceUnavailable("exact track not verified")))
    calls = []

    def ensure(budget_s=12.0, detect=False):
        calls.append(detect)
        surface._spotify_quick_search_open = False
        return True

    surface._ensure_quick_search_closed = ensure
    surface._spotify_quick_search_open = True
    with pytest.raises(SurfaceUnavailable) as excinfo:
        surface._spotify_search_play(
            audio, "Cedar Almanac by June Harbor")
    assert calls == [False]  # flag-open close, no scan burn
    assert "quick-search overlay closed" in str(excinfo.value)


def test_preexisting_paused_ad_waited_before_exact_play():
    exact = media("Cedar Almanac", "June Harbor",
                  pos=1.0, dur=201.0)
    audio = FakeAudio(media(
        "Advertisement", "Spotify", album="", pos=27.0,
        dur=30.0, playing=False))
    audio.on_next = lambda: setattr(
        audio, "media_state", exact)
    surface = make_surface(audio)
    surface._settled_advancing = (
        lambda audio_, query, media_, deadline=None: media_)
    out = surface._spotify_search_play_inner(
        audio, "Cedar Almanac by June Harbor")
    assert "Cedar Almanac" in out
    # Paused ad resumed so it could finish, then one
    # app-offered/session skip; exact track verified.
    assert audio.actions[:2] == ["play", "next"]


def test_media_next_detects_leftover_overlay_flag_lost():
    before = media("Cedar Almanac", "June Harbor")
    audio = FakeAudio(before)
    surface = make_surface(audio)
    surface._spotify_quick_search_open = False
    calls = []

    def ensure(budget_s=12.0, detect=False):
        calls.append(detect)
        if len(calls) == 1:
            surface._last_overlay_detected = True
        return True

    surface._ensure_quick_search_closed = ensure
    surface._media_skip = (
        lambda audio_, action, before_: (
            "evidence: playback playing: Winter Ledger "
            "by June Harbor"))
    out = surface.media_control("next")
    assert calls == [True] * len(calls) and len(calls) >= 1
    assert "Winter Ledger" in out


def _visual_surface(windows, **kw):
    audio = FakeAudio(media("Cedar Almanac", "June Harbor"))
    return make_surface(audio, windows=windows, **kw)


def test_final_visual_maximize_recovers_half_covered():
    occluder = WindowInfoLite(
        7, "Notes", 3, "notes.exe", foreground=False,
        rect=(500, 0, 1000, 700))
    target = WindowInfoLite(
        9, "Files", 4, "files.exe", foreground=True,
        rect=(0, 0, 1500, 900))
    windows = [occluder, target]

    def maximize(hwnd):
        assert hwnd == 9
        object.__setattr__(target, "rect", (0, 0, 1920, 1080))
        return True

    surface = _visual_surface(
        windows, window_maximizer=maximize)
    ok, note, _info = surface._ensure_final_visual_target(
        [target], "open", label="Files")
    assert ok is True
    assert "exposed=" in note


def test_final_visual_relocate_recovers_half_covered():
    occluder = WindowInfoLite(
        7, "Notes", 3, "notes.exe", foreground=False,
        rect=(500, 0, 500, 800))
    target = WindowInfoLite(
        9, "Files", 4, "files.exe", foreground=True,
        rect=(0, 0, 1000, 800))
    far = WindowInfoLite(
        11, "Other", 5, "other.exe", foreground=False,
        rect=(1600, 0, 300, 800))
    windows = [occluder, target, far]
    moves = []

    def mover(hwnd, x, y, w, h):
        moves.append((hwnd, x, y, w, h))
        object.__setattr__(target, "rect", (x, y, w, h))
        return True

    surface = _visual_surface(
        windows, window_mover=mover,
        window_maximizer=lambda hwnd: False)
    ok, note, _info = surface._ensure_final_visual_target(
        [target], "open", label="Files")
    assert ok is True
    assert moves and moves[0][0] == 9
    assert "exposed=" in note


def test_final_visual_still_honest_when_unrecoverable():
    occluder = WindowInfoLite(
        7, "Notes", 3, "notes.exe", foreground=False,
        rect=(0, 0, 1400, 900))
    target = WindowInfoLite(
        9, "Files", 4, "files.exe", foreground=True,
        rect=(0, 0, 1500, 900))
    surface = _visual_surface(
        [occluder, target],
        window_maximizer=lambda hwnd: False,
        window_mover=lambda *a: False)
    ok, note, _info = surface._ensure_final_visual_target(
        [target], "open", label="Files", max_rounds=2)
    assert ok is False
    assert "NOT verified exposed" in note
