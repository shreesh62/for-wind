"""Overlay80 holdouts: episode traps in exact media play.

Generalised from overlay79 full run: exact play landed a
combined-title / empty-artist / long-form episode (show in
the album field) instead of the track, and resume/next then
stuck on that episode.  The episode row outranked the real
track row (artist prefix match swallowed the show tail),
the candidate was kept eligible forever as "background
content", and resume accepted an episode successor.
Songs/artists/shows here are unseen; no test logic.
"""
from __future__ import annotations

import pytest

from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.windows.audio import MediaState
from tests.friday.test_overlay14_general_holdouts import (
    FakeAudio, FakeElement, FakeWindow, Rect, make_surface,
    plays, search_box)

QUERY = "Copper Skyline by Juno Vale"
SHOW = "Track Talk Weekly"


def media(title, artist, **kw):
    kw.setdefault("source_app", "Spotify.exe")
    kw.setdefault("position_s", 12.0)
    kw.setdefault("duration_s", 214.0)
    return MediaState(title, artist, True, **kw)


def episode(title="Copper Skyline by Juno Vale"):
    return media(title, "", album=SHOW, duration_s=1872.0)


# ------------------------------------------------------- candidates
def test_episode_row_never_outranks_exact_track_row():
    parse = DesktopSurface._candidate_parse
    exact_row = parse(
        "Copper Skyline Juno Vale North Pier 3:34",
        "ListItem", QUERY)[0]
    exact_play = parse(
        "Play Copper Skyline by Juno Vale", "Button",
        QUERY)[0]
    assert exact_row == 146
    assert exact_play == 265
    # Show tail after the artist, with/without long-form
    # duration: demoted below exact rank, fallback only.
    for name in (
            f"Copper Skyline by Juno Vale {SHOW}",
            f"Copper Skyline by Juno Vale {SHOW} 31:12",
            f"Copper Skyline Juno Vale {SHOW} 31:12",
            "Copper Skyline Juno Vale North Pier 31:12"):
        score = parse(name, "ListItem", QUERY)[0]
        assert 0 < score < 140, name
        assert score < exact_row, name
    # Episode/podcast kind label: not a track row at all.
    for name in (
            "Copper Skyline by Juno Vale Episode",
            f"Copper Skyline Juno Vale {SHOW} Episode 31:12",
            f"Copper Skyline Juno Vale {SHOW} Podcast 31:12"):
        assert parse(name, "ListItem", QUERY)[0] == 0, name
    # Separator-introduced co-credits stay exact.
    assert parse("Play Copper Skyline by Juno Vale, Mara Quinn",
                 "Button", QUERY)[0] >= 200
    assert parse("Copper Skyline by Juno Vale feat Mara Quinn",
                 "ListItem", QUERY)[0] >= 200
    assert parse("Copper Skyline Juno Vale Track",
                 "ListItem", QUERY)[0] > exact_row


def test_identity_separate_artist_and_plausible_kind():
    # Combined title + empty artist + show album + long-form.
    assert not DesktopSurface._track_matches(episode(), QUERY)
    # Empty artist alone never proves the requested artist.
    assert not DesktopSurface._track_matches(
        media("Copper Skyline", "", album="North Pier"), QUERY)
    # Combined title even with an artist field is not split
    # title+artist identity.
    assert not DesktopSurface._track_matches(
        media("Copper Skyline by Juno Vale", "Juno Vale"),
        QUERY)
    # Split-field exact identity, including a legitimately
    # long track, still proves.
    assert DesktopSurface._track_matches(
        media("Copper Skyline", "Juno Vale",
              album="North Pier"), QUERY)
    assert DesktopSurface._track_matches(
        media("Copper Skyline", "Juno Vale",
              album="North Pier", duration_s=1872.0), QUERY)


# ------------------------------------------------- exact play recovery
def test_click_track_row_chooses_exact_over_episode_row():
    audio = FakeAudio()
    window = FakeWindow()
    ep_row = FakeElement(
        f"Copper Skyline by Juno Vale {SHOW} 31:12",
        "ListItem", on_click=lambda: setattr(
            audio, "media_state", episode()),
        rect=Rect(300, 200, 700, 48))
    exact_row = FakeElement(
        "Copper Skyline Juno Vale North Pier 3:34",
        "ListItem",
        on_click=plays(audio, "Copper Skyline", "Juno Vale"),
        rect=Rect(300, 260, 700, 48))
    window.elements = [search_box(), ep_row, exact_row]
    surface, _now = make_surface(audio, window)
    clicked = surface._click_track_row(QUERY, wait_polls=2)
    assert clicked is not None
    assert "North Pier" in clicked[1]
    assert ep_row.methods == []
    assert audio.media_state.artist == "Juno Vale"


def test_second_non_track_landing_excludes_candidate():
    # A candidate that lands the same episode twice is the
    # episode row itself: pause it, exclude it everywhere,
    # choose another exact row on the same surface.
    audio = FakeAudio()
    window = FakeWindow()
    window.elements = [search_box()]
    surface, _now = make_surface(audio, window)
    for name in ("_spotify_navigate_ctrl_k",
                 "_spotify_navigate_search_box",
                 "_spotify_navigate_search_flat",
                 "_spotify_navigate_search_uri"):
        setattr(surface, name,
                lambda query, deadline=None: None)
    surface._ensure_quick_search_closed = (
        lambda detect=False: True)
    surface._focus_spotify_window = lambda: setattr(
        surface, "_spotify_foreground_state", "foreground")
    surface._spotify_foreground_state = "foreground"
    ep_name = f"Copper Skyline by Juno Vale {SHOW} 31:12"
    exact_name = "Copper Skyline Juno Vale North Pier 3:34"
    calls = []

    def click_row(query, exclude=(), deadline=None,
                  activation="auto", **kw):
        calls.append(set(exclude))
        if len(calls) <= 2:
            audio.media_state = episode()
            return "row", ep_name
        assert " ".join(
            surface._norm_words(ep_name)) in exclude
        plays(audio, "Copper Skyline", "Juno Vale")()
        return "row", exact_name

    surface._click_track_row = click_row
    out = surface.media_control("spotify_search_play", QUERY)
    assert "playback playing: Copper Skyline by Juno Vale" \
        in out
    assert len(calls) == 3
    assert "pause" in audio.actions  # wrong episode paused
    assert audio.media_state.artist == "Juno Vale"
    assert audio.media_state.playing is True


def test_direct_activation_pauses_episode_then_next_row():
    audio = FakeAudio()
    window = FakeWindow()
    play_ctrl = FakeElement(
        "Play Copper Skyline by Juno Vale", "Button",
        on_click=lambda: setattr(
            audio, "media_state", episode()),
        rect=Rect(300, 200, 60, 40))
    exact_row = FakeElement(
        "Copper Skyline Juno Vale North Pier 3:34",
        "ListItem",
        on_click=plays(audio, "Copper Skyline", "Juno Vale"),
        rect=Rect(300, 260, 700, 48))
    window.elements = [play_ctrl, exact_row]
    surface, _now = make_surface(audio, window)
    surface._spotify_foreground_state = "foreground"
    landed = surface._direct_exact_activation(
        audio, QUERY, window.elements, set(),
        surface._clock() + 30.0, [])
    assert landed is not None
    assert landed.artist == "Juno Vale"
    assert "pause" in audio.actions


# ------------------------------------------------------------ resume
class TransportAudio(FakeAudio):
    def __init__(self, state, on_play=None, on_next=None):
        super().__init__(state)
        self.on_play = on_play
        self.on_next = on_next

    def media(self, action, prefer_app="", text=""):
        self.actions.append(action)
        if action == "play" and self.on_play:
            self.on_play()
        elif action == "next" and self.on_next:
            self.on_next()
        elif action == "play":
            self.media_state.playing = True
        elif action == "pause":
            self.media_state.playing = False
        return "evidence: playback"


def test_resume_episode_successor_escapes_to_track():
    paused = MediaState(
        "Copper Skyline", "Juno Vale", False, "Spotify.exe",
        position_s=205.0, duration_s=214.0, album="North Pier")
    audio = TransportAudio(paused)
    audio.on_play = lambda: setattr(
        audio, "media_state", episode())
    audio.on_next = plays(audio, "Velvet Static", "Mara Quinn")
    window = FakeWindow()
    surface, _now = make_surface(audio, window)
    out = surface.media_control("play")
    assert "Velvet Static by Mara Quinn" in out
    assert "escaped non-track" in out
    assert "next" in audio.actions
    assert audio.media_state.playing is True


def test_resume_episode_escape_exhausted_pauses_and_errors():
    paused = MediaState(
        "Copper Skyline", "Juno Vale", False, "Spotify.exe",
        position_s=205.0, duration_s=214.0, album="North Pier")
    audio = TransportAudio(paused)
    count = [0]

    def to_episode():
        count[0] += 1
        audio.media_state = episode(
            f"Episode {count[0]} by Juno Vale")

    audio.on_play = to_episode
    audio.on_next = to_episode
    window = FakeWindow()
    surface, _now = make_surface(audio, window)
    with pytest.raises(SurfaceUnavailable):
        surface.media_control("play")
    # Bounded escape, wrong episode not left playing.
    assert audio.actions.count("next") == 3
    assert audio.media_state.playing is False


def test_resume_podcast_target_is_not_escaped():
    # The user was hearing the episode itself: resume means
    # that episode, never skip past it.
    paused_ep = episode()
    paused_ep.playing = False
    paused_ep.position_s = 300.0
    audio = TransportAudio(paused_ep)
    window = FakeWindow()
    surface, _now = make_surface(audio, window)
    out = surface.media_control("play")
    assert "Copper Skyline by Juno Vale" in out
    assert "next" not in audio.actions
    assert audio.media_state.playing is True


# -------------------------------------------------------------- next
def test_next_repeated_episode_landings_context_escape():
    audio = TransportAudio(
        media("Copper Skyline", "Juno Vale",
              album="North Pier"))
    count = [0]

    def to_episode():
        count[0] += 1
        audio.media_state = episode(
            f"Episode {count[0]} by Juno Vale")

    audio.on_next = to_episode
    window = FakeWindow()
    surface, _now = make_surface(audio, window)
    jumped = media("Velvet Static", "Mara Quinn",
                   album="Glasshouse", position_s=2.0)

    def queue_jump(audio_, action, before, deadline,
                   phase=0):
        audio.media_state = jumped
        return jumped, "queue row Velvet Static"

    surface._spotify_queue_jump = queue_jump
    out = surface.media_control("next")
    assert "Velvet Static by Mara Quinn" in out
    assert "queue_jump=1" in out
    assert audio.media_state.playing is True


def test_next_from_episode_with_genuine_anchor_escapes():
    audio = TransportAudio(
        media("Copper Skyline", "Juno Vale",
              album="North Pier"))
    window = FakeWindow()
    surface, _now = make_surface(audio, window)
    surface._safe_now_playing(audio)  # genuine anchor
    audio.media_state = episode()
    audio.on_next = plays(audio, "Velvet Static", "Mara Quinn")
    out = surface.media_control("next")
    assert "Velvet Static by Mara Quinn" in out
    assert audio.media_state.artist == "Mara Quinn"
