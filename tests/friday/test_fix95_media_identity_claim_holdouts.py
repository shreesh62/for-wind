"""Fix95 holdouts: media identity + claim honesty, unseen shapes.

Probed at fix94 base: placeholder ads carrying advertiser
album metadata, episodes reporting a host in the artist
field, slogan ads at ad-length over 60s, prefix/trailing
version labelling, vault/artist-version exact recordings,
resume proof ignoring an identity flip, a paused flag whose
position advances at normal speed, stale remembered paused
sessions overriding current playback, multi-read-back volume
evidence where any figure passes, and executor judging that
rejects benign-qualifier exact read-backs yet accepts a
placeholder next claim.  Identities here are unseen.
"""
from __future__ import annotations

import pytest

import pc_text20_tasks as harness
from friday.human.executor import HumanOperator
from friday.human.routines import RoutineStep
from friday.human.surfaces import (
    DesktopSurface, Observation, SurfaceUnavailable)
from friday.windows.audio import AudioAdapter, MediaState
from tests.friday.test_fix92_placeholder_settled_claim_holdouts import (
    FakeAudio, make_surface, media)


def m(title, artist="", album="", pos=5.0, dur=214.0,
      playing=True, kind="music", subtitle=""):
    return MediaState(
        title, artist, playing, "Spotify.exe",
        position_s=pos, duration_s=dur, album=album,
        playback_type=kind, subtitle=subtitle)


# ---------------------------------------------------------- identity
@pytest.mark.parametrize("item", [
    # Placeholder symbol, advertiser as artist AND album.
    m("—", "MorningCo", album="MorningCo", dur=30.0),
    m("___", "MorningCo", album="MorningCo", dur=30.0),
    # Placeholder symbol, explicit sponsored album metadata.
    m("—", "MorningCo", album="Sponsored", dur=30.0),
    # Slogan advertisement at ad length, no album metadata.
    m("Taste the Morning Difference", "MorningCo", dur=75.0),
    m("Ad - MorningCo", "MorningCo", dur=75.0),
    # Episode reporting its host/show in the artist field.
    m("Copper Meadow by June Alder", "Track Talk Weekly",
      album="Track Talk Weekly", dur=1661.0, kind="unknown",
      pos=300.0),
    m("Ep. 42: Copper Meadow", "Track Talk",
      album="Track Talk Weekly", dur=1661.0, kind="unknown",
      pos=300.0),
    m("Copper Meadow - Track Talk Weekly",
      "Track Talk Weekly", album="Track Talk Weekly",
      dur=1661.0, kind="unknown", pos=300.0),
])
def test_insertion_shapes_are_not_genuine(item):
    assert DesktopSurface._media_insertion_reason(
        item, previous=media("Harbour Lights", "Iona Fields")) != ""
    assert DesktopSurface._media_genuine_track(item) is False


@pytest.mark.parametrize("item", [
    # Symbol-titled short track by a real artist with album.
    m("—", "June Alder", album="Harbour Sessions", dur=30.0),
    # Genuine short track carrying its album.
    m("Copper Meadow", "June Alder", album="Harbour",
      dur=75.0),
    # Long genuine track, split title/artist/album fields.
    m("Copper Meadow", "June Alder", album="Harbour",
      dur=1661.0),
    # Combined title whose embedded artist IS the artist.
    m("Copper Meadow by June Alder", "June Alder",
      album="Harbour", dur=214.0),
    # Sequel / part two is a different song.
    m("Copper Meadow Pt. 2", "June Alder", album="Harbour"),
])
def test_genuine_neighbours_stay_genuine(item):
    assert DesktopSurface._media_genuine_track(item) is True


@pytest.mark.parametrize("title,artist", [
    ("Slowed Copper Meadow", "June Alder"),
    ("Sped Up Copper Meadow", "Tempo Union"),
    ("Nightcore Copper Meadow", "Speed Society"),
    ("Copper Meadow Orchestral", "June Alder"),
    ("Copper Meadow Reprise", "June Alder"),
    ("Copper Meadow Reimagined", "June Alder"),
    ("Copper Meadow Stripped", "June Alder"),
    ("Copper Meadow Bass Boost", "Boost Club"),
    ("Copper Meadow Pitch Shifted", "Shift Club"),
    ("Copper Meadow Live at Wembley Hall", "June Alder"),
    ("Copper Meadow Remix by Someone Else", "June Alder"),
    # Cover upload naming the original in the title field.
    ("Copper Meadow by June Alder", "Someone Else"),
])
def test_version_labelling_is_same_base_song(title, artist):
    before = media("Copper Meadow", "June Alder", pos=90.0)
    after = m(title, artist, album="Harbour")
    assert DesktopSurface._same_base_song(before, after) is True
    assert DesktopSurface._skip_identity_changed(
        before, after) is False


@pytest.mark.parametrize("title,artist", [
    ("Copper Meadow Pt. 2", "June Alder"),
    ("Copper Meadow II", "June Alder"),
    ("Copper Meadow Lights", "June Alder"),
    ("Live Forever Young", "June Alder"),
])
def test_different_songs_are_not_same_base(title, artist):
    before = media("Copper Meadow", "June Alder", pos=90.0)
    if title.startswith("Live"):
        before = media("Forever Young", "June Alder",
                       pos=90.0)
    after = m(title, artist, album="Harbour")
    assert DesktopSurface._same_base_song(before, after) is False
    assert DesktopSurface._skip_identity_changed(
        before, after) is True


# ------------------------------------------------------------- exact
@pytest.mark.parametrize("title", [
    "Copper Meadow (From The Vault)",
    "Copper Meadow (June Alder Version)",
    "Copper Meadow (with June Alder, slowed)",
    "Copper Meadow (feat. Someone, slowed)",
    "Copper Meadow (From the slowed sessions)",
    "Copper Meadow (Radio Version)",
])
def test_exact_rejects_other_recordings(title):
    item = m(title, "June Alder", album="Harbour")
    assert DesktopSurface._track_matches(
        item, "Copper Meadow by June Alder") is False
    assert DesktopSurface._track_candidate_score(
        f"{title} June Alder", "listitem",
        "Copper Meadow by June Alder") == 0


@pytest.mark.parametrize("title", [
    "Copper Meadow",
    "Copper Meadow (Remastered)",
    "Copper Meadow (Original Mix)",
    "Copper Meadow (From the film Harbour Lights)",
])
def test_exact_accepts_same_recording(title):
    item = m(title, "June Alder", album="Harbour")
    assert DesktopSurface._track_matches(
        item, "Copper Meadow by June Alder") is True


# -------------------------------------------------------- integration
def next_landing(landing):
    audio = FakeAudio(media("Copper Meadow", "June Alder",
                            pos=90.0))
    fired = []

    def on_next():
        if not fired:
            fired.append(True)
            audio.media_state = landing
        else:
            audio.media_state = media(
                "Northern Reel", "The Cartographers",
                pos=1.0, dur=198.0)

    audio.on_next = on_next
    surface, _now = make_surface(audio)
    return audio, surface


@pytest.mark.parametrize("landing", [
    m("Copper Meadow by June Alder", "Track Talk Weekly",
      album="Track Talk Weekly", dur=1661.0, kind="unknown",
      pos=300.0),
    m("Taste the Morning Difference", "MorningCo", dur=75.0),
    m("—", "MorningCo", album="MorningCo", dur=30.0),
    m("Slowed Copper Meadow", "June Alder", album="Harbour",
      dur=260.0, pos=2.0),
    m("Copper Meadow Orchestral", "June Alder",
      album="Harbour", dur=240.0, pos=2.0),
])
def test_next_escapes_insertion_and_version_landings(landing):
    audio, surface = next_landing(landing)
    out = surface.media_control("next")
    assert "playback playing: Northern Reel by " \
        "The Cartographers" in out
    assert audio.media_state.title == "Northern Reel"


def test_pause_flag_advancing_position_not_claimed():
    audio = FakeAudio(media("Copper Meadow", "June Alder",
                            pos=40.0))
    # Flag flips to paused but the timeline keeps moving at
    # normal speed: a stale flag, not a paused end state.
    audio.advance = lambda s: setattr(
        audio.media_state, "position_s",
        audio.media_state.position_s + s)
    surface, _now = make_surface(audio)
    with pytest.raises(SurfaceUnavailable, match="pause|paused|position"):
        surface.media_control("pause")


def test_pause_flag_frozen_position_claimed():
    audio = FakeAudio(media("Copper Meadow", "June Alder",
                            pos=40.0))
    surface, _now = make_surface(audio)
    out = surface.media_control("pause")
    assert "playback paused: Copper Meadow by June Alder" in out


def test_resume_proof_rejects_identity_flip_mid_track():
    before = media("Copper Meadow", "June Alder", pos=40.0,
                   playing=False)
    audio = FakeAudio(media("Northern Reel",
                            "The Cartographers", pos=2.0))
    surface, _now = make_surface(audio)
    assert surface._verify_transport(
        audio, "play", before) == ""
    proven, note, _final = surface._final_transport_proof(
        audio, "play", before, expected=before)
    assert proven is False
    assert note == (
        "final read-back is a different identity than the "
        "resume target: Northern Reel by The Cartographers")


def test_resume_proof_accepts_same_track_advancing():
    before = media("Copper Meadow", "June Alder", pos=40.0,
                   playing=False)
    audio = FakeAudio(media("Copper Meadow", "June Alder",
                            pos=41.0))
    surface, _now = make_surface(audio)
    assert surface._verify_transport(audio, "play", before) == (
        "resume verified: playing and advancing past paused "
        "position (40s -> 41s)")
    proven, _note, _final = surface._final_transport_proof(
        audio, "play", before, expected=before)
    assert proven is True


def test_stale_remembered_paused_does_not_hijack_playing():
    audio = FakeAudio(media("Copper Meadow", "June Alder",
                            pos=40.0, playing=True))
    surface, _now = make_surface(audio)
    surface._last_media_state = media(
        "Old Paused Song", "Other Artist", pos=10.0,
        playing=False, source="vlc.exe")
    surface._last_media_at = 0.0
    out = surface.media_control("play")
    assert "playback playing: Copper Meadow by June Alder" in out
    assert audio.media_state.title == "Copper Meadow"


# ------------------------------------------------------------- volume
def test_volume_last_readback_decides_adapter_and_executor():
    class Backend:
        def set_volume(self, level):
            return ("evidence: volume 30% (endpoint "
                    "read-back level 0.300, settled "
                    "read-back 0.550)")

    with pytest.raises(TypeError, match="volume|read-back|settled"):
        AudioAdapter(backend=Backend()).set_volume(0.30)
    obs = Observation("desktop", "", "", (), "")
    ok, _ = HumanOperator._verify_os_action(
        RoutineStep("volume", "0.30"), obs, obs,
        "evidence: volume 30% (endpoint read-back level "
        "0.300, settled read-back 0.550)")
    assert ok is False
    # Correction history ending on target is settled proof.
    ok, _ = HumanOperator._verify_os_action(
        RoutineStep("volume", "0.30"), obs, obs,
        "evidence: volume 30% (endpoint read-back level "
        "0.550, settled read-back 0.300)")
    assert ok is True


# ----------------------------------------------------------- executor
OBS = Observation("desktop", "", "", (), "")


@pytest.mark.parametrize("text", [
    "evidence: playback playing: Copper Meadow "
    "(Remastered) by June Alder",
    "evidence: playback playing: Copper Meadow by "
    "June Alder & Someone Else",
    "evidence: playback playing: Copper Meadow by "
    "June Alder feat. Someone Else",
])
def test_executor_exact_accepts_same_recording(text):
    step = RoutineStep(
        "media", "spotify_search_play",
        text="Copper Meadow by June Alder")
    ok, evidence = HumanOperator._verify_os_action(
        step, OBS, OBS, text)
    assert ok is True, evidence


@pytest.mark.parametrize("text", [
    "evidence: playback playing: Copper Meadow "
    "(From The Vault) by June Alder",
    "evidence: playback playing: Copper Meadow "
    "(Slowed) by June Alder",
    "evidence: playback playing: Copper Meadow by "
    "June Alderton",
    "evidence: playback playing: Copper Meadow by "
    "June Alder by ",
])
def test_executor_exact_rejects_other_recording(text):
    step = RoutineStep(
        "media", "spotify_search_play",
        text="Copper Meadow by June Alder")
    ok, _evidence = HumanOperator._verify_os_action(
        step, OBS, OBS, text)
    assert ok is False


@pytest.mark.parametrize("text", [
    "evidence: playback playing: — by  (skips=1)",
    "evidence: playback playing: Advertisement by "
    "Spotify (skips=1)",
    "evidence: playback playing: Northern Reel by "
    "The Cartographers (skips=1); final playback "
    "playing: — by  (settled read-back)",
])
def test_executor_next_rejects_placeholder_claim(text):
    ok, _evidence = HumanOperator._verify_os_action(
        RoutineStep("media", "next"), OBS, OBS, text)
    assert ok is False


def test_executor_next_accepts_symbol_track():
    ok, _evidence = HumanOperator._verify_os_action(
        RoutineStep("media", "next"), OBS, OBS,
        "evidence: playback playing: — by June Alder "
        "(skips=1)")
    assert ok is True


# ------------------------------------------------------------ harness
def hstate(title, artist, album="Harbour", pos=2.0,
           dur=214.0, **kw):
    base = {"title": title, "artist": artist,
            "playing": True, "paused": False,
            "position_s": pos, "duration_s": dur,
            "album": album, "subtitle": "",
            "playback_type": "music", "source": "Spotify.exe"}
    base.update(kw)
    return base


@pytest.mark.parametrize("after", [
    hstate("Copper Meadow by June Alder",
           "Track Talk Weekly", album="Track Talk Weekly",
           pos=300.0, dur=1661.0, playback_type="unknown"),
    hstate("Taste the Morning Difference", "MorningCo",
           album="", dur=75.0),
    hstate("—", "MorningCo", album="MorningCo", dur=30.0),
    hstate("Slowed Copper Meadow", "June Alder", dur=260.0),
    hstate("Copper Meadow Orchestral", "June Alder",
           dur=240.0),
])
def test_harness_next_rejects_same_shapes(after):
    before = hstate("Copper Meadow", "June Alder", pos=90.0)
    later = dict(after, position_s=after["position_s"] + 3.0)
    check = harness.media_next_check(
        "next", before, after, later)
    assert check.ok is False, check.evidence


def test_harness_next_accepts_genuine_neighbour():
    before = hstate("Copper Meadow", "June Alder", pos=90.0)
    after = hstate("Northern Reel", "The Cartographers",
                   dur=198.0)
    later = dict(after, position_s=5.0)
    assert harness.media_next_check(
        "next", before, after, later).ok is True
