"""Overlay89 holdouts: placeholder-ad escape on next/resume.

Generalised from fix86/87 PC smoke: T02 exact track playing,
T03 pause/resume ok, then next landed a placeholder
advertisement (title='—', artist='', duration=20, playing)
and the escape failed.  Placeholder identities, durations,
songs and sources here are unseen; no test logic in the
implementation.
"""
from __future__ import annotations

import pytest

from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.windows.app_launch import WindowInfoLite
from friday.windows.audio import MediaState
from tests.friday.test_overlay14_general_holdouts import (
    FakeDesktop, FakeWindow)


def media(title, artist, album="First Pressing", pos=40.0,
          dur=214.0, playing=True, source="Spotify.exe"):
    return MediaState(title, artist, playing, source,
                      position_s=pos, duration_s=dur,
                      album=album)


def placeholder(title="•", pos=0.0, dur=20.0, playing=True,
                source="Spotify.exe", artist=""):
    return media(title, artist, album="", pos=pos, dur=dur,
                 playing=playing, source=source)


class FakeAudio:
    """Queue-driven session.  ``frozen`` identities report a
    playing flag but a timeline that never moves, as a
    placeholder insertion's GSMTC timeline can; ``clears_at``
    maps a placeholder title to the clock time its genuine
    successor starts."""

    def __init__(self, state):
        self.media_state = state
        self.actions = []
        self.prefer_apps = []
        self.on_next = None
        self.on_play = None
        self.clock = lambda: 0.0
        self.clears_at = {}
        self.successor = None

    def now_playing(self, prefer_app=""):
        self.prefer_apps.append(prefer_app)
        m = self.media_state
        clear = self.clears_at.get(m.title)
        if clear is not None and self.clock() >= clear \
                and self.successor is not None:
            self.media_state = self.successor
            return self.media_state
        return m

    def media(self, action, prefer_app="", text=""):
        self.actions.append(action)
        self.prefer_apps.append(prefer_app)
        if action == "next" and self.on_next:
            self.on_next()
        elif action == "play" and self.on_play:
            self.on_play()
        elif action == "play":
            self.media_state.playing = True
        elif action == "pause":
            self.media_state.playing = False
        return "evidence: playback"

    def advance(self, seconds):
        m = self.media_state
        # Placeholder timelines stay frozen while playing;
        # genuine tracks advance normally.
        if m.playing and m.position_s is not None \
                and DesktopSurface._norm_words(m.title):
            m.position_s += seconds


def make_surface(audio):
    now = [0.0]
    audio.clock = lambda: now[0]

    def sleeper(seconds):
        now[0] += seconds
        audio.advance(seconds)

    window = FakeWindow()
    surface = DesktopSurface(
        desktop_factory=lambda: FakeDesktop(window),
        launcher=lambda target, argument="",
        approved_target=None: "opened",
        window_lister=lambda: [WindowInfoLite(
            42, "MelodyBox", 2, "spotify.exe",
            foreground=True, rect=(0, 0, 1500, 950))],
        audio=audio, sleeper=sleeper, clock=lambda: now[0],
        window_focuser=lambda hwnd: True)
    surface._dismiss_spotify_promo = lambda deadline=None: None
    surface._click_ad_skip_if_offered = (
        lambda deadline=None: False)
    surface._spotify_queue_jump = (
        lambda *a, **kw: (None, "no context row"))
    return surface, now


# ------------------------------------------------------ classification
@pytest.mark.parametrize("title,artist,dur", [
    ("—", "", 20.0), ("–", "", 6.0), ("•", "", 45.0),
    ("···", "", 90.0), ("*", "Spotify", 15.0),
    ("—", "", None), ("–", "", 150.0),
])
def test_placeholder_identities_are_ads(title, artist, dur):
    m = placeholder(title=title, artist=artist, dur=dur)
    assert DesktopSurface._media_ad_reason(m) != ""
    assert DesktopSurface._media_insertion_like(m) is True
    assert DesktopSurface._media_genuine_track(m) is False


def test_symbol_track_neighbours_stay_genuine():
    # Long symbol-titled track by a real artist.
    long_track = media("—", "The Alder Society",
                       album="Harbour Sessions", dur=240.0)
    assert DesktopSurface._media_ad_reason(long_track) == ""
    assert DesktopSurface._media_genuine_track(
        long_track) is True
    # Short symbol interlude carrying its album metadata.
    interlude = media("•", "June Cartographer",
                      album="Glasshouse", dur=18.0)
    assert DesktopSurface._media_ad_reason(interlude) == ""
    assert DesktopSurface._media_genuine_track(
        interlude) is True


# ---------------------------------------------------------------- next
def test_next_placeholder_frozen_timeline_waited_out():
    # The smoke shape, unseen identity: next lands a 20s
    # placeholder whose GSMTC position never moves; the
    # offered skip is refused (next does nothing), the ad
    # plays out and a genuine track follows.
    audio = FakeAudio(media("Paper Lanterns",
                            "The Alder Society", pos=90.0))
    audio.on_next = lambda: setattr(
        audio, "media_state", placeholder(dur=20.0))
    audio.successor = media("Harbour Lights",
                            "June Cartographer", pos=1.0,
                            dur=200.0)
    surface, now = make_surface(audio)
    audio.clears_at = {"•": 20.0}
    out = surface.media_control("next")
    assert "Harbour Lights" in out
    assert audio.media_state.title == "Harbour Lights"
    assert audio.media_state.playing is True
    # One ad, one offered skip: a frozen timeline while the
    # ad is playing is waited through its known length, not
    # recounted as a new episode every few seconds.
    assert audio.actions.count("next") <= 2
    assert now[0] < 35.0


def test_next_placeholder_other_source_escapes():
    # Same landing on a differently-named player session:
    # escape aims at that session, not a hard-coded app.
    source = "MelodyBox.exe"
    audio = FakeAudio(media("Paper Lanterns",
                            "The Alder Society", pos=90.0,
                            source=source))
    audio.on_next = lambda: setattr(
        audio, "media_state",
        placeholder(title="–", dur=12.0, source=source))
    audio.successor = media("Harbour Lights",
                            "June Cartographer", pos=1.0,
                            dur=200.0, source=source)
    surface, now = make_surface(audio)
    audio.clears_at = {"–": 12.0}
    out = surface.media_control("next")
    assert "Harbour Lights" in out
    assert audio.media_state.playing is True


def test_next_placeholder_never_clears_pauses_and_errors():
    audio = FakeAudio(media("Paper Lanterns",
                            "The Alder Society", pos=90.0))
    audio.on_next = lambda: setattr(
        audio, "media_state",
        placeholder(title="···", dur=15.0))
    surface, now = make_surface(audio)
    with pytest.raises(SurfaceUnavailable) as excinfo:
        surface.media_control("next")
    assert ("next track could not be verified: still "
            "··· by  (paused)") in str(excinfo.value)
    # Honest error, and the ad is not left playing.
    assert audio.media_state.playing is False
    assert audio.actions == ["next"] * 4 + ["pause"]
    assert now[0] == pytest.approx(51.3)


# -------------------------------------------------------------- resume
def test_resume_placeholder_successor_waited_out():
    # Resume at end-of-track: queue advances onto a
    # placeholder ad (next refused during it), then the
    # genuine successor starts.
    paused = media("Paper Lanterns", "The Alder Society",
                   pos=260.0, dur=266.0, playing=False)
    audio = FakeAudio(paused)
    audio.on_play = lambda: setattr(
        audio, "media_state", placeholder(dur=18.0))
    audio.on_next = lambda: None  # refused during the ad
    audio.successor = media("Harbour Lights",
                            "June Cartographer", pos=1.0,
                            dur=200.0)
    surface, now = make_surface(audio)
    audio.clears_at = {"•": 18.0}
    out = surface.media_control("play")
    assert "Harbour Lights" in out
    assert audio.media_state.playing is True


def test_resume_placeholder_never_clears_pauses_and_errors():
    paused = media("Paper Lanterns", "The Alder Society",
                   pos=260.0, dur=266.0, playing=False)
    audio = FakeAudio(paused)
    audio.on_play = lambda: setattr(
        audio, "media_state",
        placeholder(title="–", dur=15.0))
    audio.on_next = lambda: None
    surface, now = make_surface(audio)
    with pytest.raises(SurfaceUnavailable):
        surface.media_control("play")
    assert audio.media_state.playing is False
    assert audio.actions == (["play"] + ["next"] * 3
                             + ["pause", "play", "pause"])
    assert now[0] == pytest.approx(54.3)


def test_resume_genuine_successor_not_escaped():
    # Neighbour: resume wrapping to a genuine successor is
    # success, never skipped past.
    paused = media("Paper Lanterns", "The Alder Society",
                   pos=260.0, dur=266.0, playing=False)
    audio = FakeAudio(paused)
    audio.on_play = lambda: setattr(
        audio, "media_state",
        media("Harbour Lights", "June Cartographer",
              pos=1.0, dur=200.0))
    surface, now = make_surface(audio)
    out = surface.media_control("play")
    assert "Harbour Lights" in out
    assert "next" not in audio.actions
