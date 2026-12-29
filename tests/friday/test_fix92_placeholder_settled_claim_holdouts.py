"""Fix92 holdouts: settled claim gate for next/resume.

Generalised from the 20261224-223621 PC smoke: next claimed
done (skips=1) while a placeholder advertisement (dash title,
no artist, ad-length, playing, position already well in) was
the actual end state; the real track only surfaced after the
break finished by itself.  The direct placeholder landing was
already rejected (fix89) -- the bypass is an insertion that
replaces a transient genuine successor report after the
advancing proof, plus resume proof branches that read an
identity change onto a placeholder as "queue advanced".
Identities, durations and sources here are unseen.
"""
from __future__ import annotations

import pytest

from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.windows.app_launch import WindowInfoLite
from friday.windows.audio import MediaState
from tests.friday.test_overlay14_general_holdouts import (
    FakeDesktop, FakeWindow)


def media(title, artist, album="First Pressing", pos=40.0,
          dur=214.0, playing=True, source="Spotify.exe",
          kind="music"):
    return MediaState(title, artist, playing, source,
                      position_s=pos, duration_s=dur,
                      album=album, playback_type=kind)


def placeholder(title="—", pos=11.0, dur=27.5, artist="",
                source="Spotify.exe"):
    return media(title, artist, album="", pos=pos, dur=dur,
                 source=source)


class FakeAudio:
    """Timeline-scripted session: ``schedule`` swaps the
    reported state at clock times, modelling an insertion
    identity replacing a transient genuine report after the
    proof samples.  Titles in ``frozen_titles`` report a
    playing flag with a timeline that never moves."""

    def __init__(self, state):
        self.media_state = state
        self.actions = []
        self.on_next = None
        self.on_play = None
        self.clock = lambda: 0.0
        self.schedule = []
        self.frozen_titles = set()

    def now_playing(self, prefer_app=""):
        while self.schedule and \
                self.clock() >= self.schedule[0][0]:
            _at, self.media_state = self.schedule.pop(0)
        return self.media_state

    def media(self, action, prefer_app="", text=""):
        self.actions.append(action)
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
        if m.playing and m.position_s is not None and \
                m.title not in self.frozen_titles:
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


def transient_then(audio, insertion, real, insert_at=1.0,
                   real_at=26.0):
    """First next/play reports a genuine successor; the
    insertion identity then replaces it, and the real track
    starts when the break finishes."""
    fired = []

    def fire():
        if fired:
            return
        fired.append(True)
        audio.media_state = media(
            "Velvet Signal", "The Cartographers", pos=2.0)
        audio.schedule = [(insert_at, insertion)]
        if real is not None:
            audio.schedule.append((real_at, real))

    return fire


# ---------------------------------------------------------------- next
def test_next_transient_genuine_then_placeholder_waited_out():
    audio = FakeAudio(media("Copper Meadow", "June Alder",
                            pos=90.0))
    audio.frozen_titles = {"—"}
    audio.on_next = transient_then(
        audio, placeholder(),
        media("Northern Reel", "The Cartographers", pos=1.0,
              dur=198.0))
    surface, now = make_surface(audio)
    out = surface.media_control("next")
    assert "Northern Reel" in out
    assert "final playback playing: Northern Reel" in out
    assert audio.media_state.title == "Northern Reel"
    assert audio.media_state.playing is True
    # Initial skip plus at most the app-offered skip attempt
    # per insertion episode; the frozen placeholder timeline
    # is waited through its known length, not re-pressed.
    assert audio.actions.count("next") <= 3
    assert now[0] < 60.0


@pytest.mark.parametrize("title,artist,dur", [
    ("–", "", 18.0), ("•", "", 6.0), ("···", "", 45.0),
    ("*", "Spotify", 15.0), ("—", "", 90.0),
    ("Sponsored Message", "", 25.0),
])
def test_next_placeholder_variants_never_claimed(
        title, artist, dur):
    audio = FakeAudio(media("Copper Meadow", "June Alder",
                            pos=90.0))
    audio.frozen_titles = {title}
    audio.on_next = transient_then(
        audio,
        placeholder(title=title, artist=artist,
                    pos=max(1.0, dur - 6.0), dur=dur),
        media("Northern Reel", "The Cartographers", pos=1.0,
              dur=198.0),
        real_at=14.0)
    surface, now = make_surface(audio)
    out = surface.media_control("next")
    assert "final playback playing: Northern Reel" in out
    assert audio.media_state.title == "Northern Reel"
    assert now[0] < 80.0


def test_next_episode_after_transient_context_escape():
    audio = FakeAudio(media("Copper Meadow", "June Alder",
                            pos=90.0))
    episode = media("Copper Meadow by June Alder", "",
                    album="Track Talk Weekly", pos=300.0,
                    dur=1661.0, kind="unknown")
    audio.on_next = transient_then(audio, episode, None)
    surface, now = make_surface(audio)

    def jump(*args, **kwargs):
        audio.media_state = media(
            "Northern Reel", "The Cartographers", pos=1.0,
            dur=198.0)
        return audio.media_state, "context row played"

    surface._spotify_queue_jump = jump
    out = surface.media_control("next")
    assert "Northern Reel" in out
    assert audio.media_state.title == "Northern Reel"


def test_next_placeholder_never_clears_pauses_and_errors():
    audio = FakeAudio(media("Copper Meadow", "June Alder",
                            pos=90.0))
    audio.frozen_titles = {"—"}
    audio.on_next = transient_then(audio, placeholder(), None)
    surface, now = make_surface(audio)
    with pytest.raises(SurfaceUnavailable) as excinfo:
        surface.media_control("next")
    assert "not claiming next track" in str(excinfo.value)
    assert audio.media_state.playing is False
    assert "pause" in audio.actions
    assert now[0] < 300.0  # bounded


def test_next_genuine_track_after_escape_frozen_errors():
    # The break clears onto a genuine track whose timeline
    # never advances: playing flag alone after an escape is
    # not advancing proof.
    audio = FakeAudio(media("Copper Meadow", "June Alder",
                            pos=90.0))
    audio.frozen_titles = {"—", "Northern Reel"}
    audio.on_next = transient_then(
        audio, placeholder(),
        media("Northern Reel", "The Cartographers", pos=5.0,
              dur=198.0),
        real_at=20.0)
    surface, now = make_surface(audio)
    with pytest.raises(SurfaceUnavailable) as excinfo:
        surface.media_control("next")
    assert "frozen" in str(excinfo.value)
    assert now[0] < 120.0


def test_next_genuine_neighbour_claims_without_escape():
    audio = FakeAudio(media("Copper Meadow", "June Alder",
                            pos=90.0))
    audio.on_next = lambda: setattr(
        audio, "media_state",
        media("Northern Reel", "The Cartographers", pos=1.0,
              dur=198.0))
    surface, now = make_surface(audio)
    out = surface.media_control("next")
    assert "Northern Reel" in out
    assert "insertion" not in out
    assert audio.actions.count("next") == 1


def test_next_symbol_track_neighbour_not_escaped():
    audio = FakeAudio(media("Copper Meadow", "June Alder",
                            pos=90.0))
    audio.on_next = lambda: setattr(
        audio, "media_state",
        media("—", "The Alder Society",
              album="Harbour Sessions", pos=3.0, dur=240.0))
    surface, now = make_surface(audio)
    out = surface.media_control("next")
    assert "The Alder Society" in out
    assert audio.actions.count("next") == 1


# -------------------------------------------------------------- resume
def test_resume_transient_genuine_then_placeholder_waited_out():
    paused = media("Copper Meadow", "June Alder", pos=250.0,
                   dur=266.0, playing=False)
    audio = FakeAudio(paused)
    audio.frozen_titles = {"—"}
    audio.on_play = transient_then(
        audio, placeholder(),
        media("Northern Reel", "The Cartographers", pos=1.0,
              dur=198.0),
        real_at=22.0)
    surface, now = make_surface(audio)
    out = surface.media_control("play")
    assert "Northern Reel" in out
    assert audio.media_state.title == "Northern Reel"
    assert audio.media_state.playing is True
    assert now[0] < 80.0


def test_resume_placeholder_never_clears_pauses_and_errors():
    paused = media("Copper Meadow", "June Alder", pos=250.0,
                   dur=266.0, playing=False)
    audio = FakeAudio(paused)
    audio.frozen_titles = {"—"}
    audio.on_play = transient_then(audio, placeholder(), None)
    surface, now = make_surface(audio)
    with pytest.raises(SurfaceUnavailable):
        surface.media_control("play")
    assert audio.media_state.playing is False
    assert "pause" in audio.actions
    assert now[0] < 300.0


def test_verify_transport_placeholder_is_not_resume_proof():
    # Placeholder position ahead of the paused sample used to
    # read as "advancing past paused position".
    before = media("Copper Meadow", "June Alder", pos=10.0,
                   playing=False)
    audio = FakeAudio(placeholder(pos=14.0, dur=30.0))
    surface, _now = make_surface(audio)
    assert surface._verify_transport(audio, "play", before) == ""


def test_final_proof_reject_insertion_same_identity():
    before = media("Copper Meadow", "June Alder", pos=10.0,
                   playing=False)
    audio = FakeAudio(placeholder(pos=14.0, dur=30.0))
    surface, _now = make_surface(audio)
    proven, note, _media = surface._final_transport_proof(
        audio, "play", before, reject_insertion=True)
    assert proven is False
    assert "insertion" in note


def test_resume_podcast_neighbour_not_escaped():
    episode = media("Harbour Talk", "", album="Weekly Show",
                    pos=412.0, dur=1661.0, playing=False,
                    kind="unknown")
    audio = FakeAudio(episode)

    def play():
        audio.media_state = media(
            "Harbour Talk", "", album="Weekly Show",
            pos=413.0, dur=1661.0, kind="unknown")

    audio.on_play = play
    surface, now = make_surface(audio)
    out = surface.media_control("play")
    assert "Harbour Talk" in out
    assert "next" not in audio.actions


def test_next_break_clears_onto_same_song_version_escapes():
    # After the break the queue lands a version of the track
    # the user skipped from: not the next track, however
    # genuine its identity.  A bounded skip past it reaches
    # a real changed track.
    audio = FakeAudio(media("Copper Meadow", "June Alder",
                            pos=90.0))
    audio.frozen_titles = {"—"}
    fired = []

    def on_next():
        if not fired:
            fired.append(True)
            audio.media_state = media(
                "Velvet Signal", "The Cartographers", pos=2.0)
            audio.schedule = [
                (1.0, placeholder()),
                (20.0, media("Copper Meadow (Sped Up)",
                             "June Alder", pos=1.0,
                             dur=180.0))]
        else:
            audio.media_state = media(
                "Northern Reel", "The Cartographers", pos=1.0,
                dur=198.0)

    audio.on_next = on_next
    surface, now = make_surface(audio)
    out = surface.media_control("next")
    assert "Northern Reel" in out
    assert audio.media_state.title == "Northern Reel"
    assert now[0] < 80.0
