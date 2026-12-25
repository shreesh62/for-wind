"""Overlay17 general holdouts (unseen songs/shows/documents).

Smoke shapes generalised: a podcast episode about the
requested song playing under a still-open quick-search
overlay with the exact Track row highlighted was claimed as
the exact track (combined title field, empty artist, show
in the album field, long-form duration); next-track
unchanged/paused was claimed done; and final visual
evidence passed on an earlier before-close shot while the
reopened target crop was completely black.  Identity,
settled-surface, skip and final-shot judging must all
refuse those shapes for any song/show/document.
"""
from __future__ import annotations

import pytest

import pc_text20_tasks as harness
from friday.human.executor import HumanOperator
from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.windows.audio import MediaState
from tests.friday.test_overlay14_general_holdouts import (
    FakeAudio, FakeElement, FakeWindow, Rect, make_surface,
    plays)
from tests.friday.test_overlay16_general_holdouts import (
    hint_elements)

QUERY = "Marble Orchard by The Wrens"


def media(title, artist, **kw):
    kw.setdefault("source_app", "Spotify.exe")
    kw.setdefault("position_s", 12.0)
    kw.setdefault("duration_s", 214.0)
    return MediaState(title, artist, True, **kw)


# ------------------------------------------------------- identity
def test_combined_title_episode_is_not_exact_track():
    episode = media(
        "Marble Orchard by The Wrens", "",
        album="Song Stories Weekly", duration_s=1661.0)
    reason = DesktopSurface._track_identity_reason(
        episode, QUERY)
    assert "combined title" in reason
    assert not DesktopSurface._track_matches(episode, QUERY)


def test_same_title_different_artist_or_show_rejected():
    wrong = media("Marble Orchard", "Cover Club",
                  album="Song Stories Weekly")
    assert "wrong artist/show" in \
        DesktopSurface._track_identity_reason(wrong, QUERY)
    show = media("Marble Orchard", "The Wrens",
                 album="Song Stories Weekly",
                 playback_type="video")
    assert "not" in DesktopSurface._track_identity_reason(
        show, QUERY)
    podcast = media("Marble Orchard", "The Wrens",
                    genres=("Podcast",))
    assert "podcast" in DesktopSurface._track_identity_reason(
        podcast, QUERY)


def test_split_field_exact_and_legit_long_track_accepted():
    exact = media("Marble Orchard", "The Wrens",
                  album="Orchard Songs", playback_type="music")
    assert DesktopSurface._track_matches(exact, QUERY)
    long_track = media("Marble Orchard", "The Wrens",
                       album="Orchard Songs",
                       duration_s=1500.0)
    # Duration alone never rejects proven split-field identity.
    assert DesktopSurface._track_matches(long_track, QUERY)


def test_duration_mismatch_against_candidate_rejected():
    episode = media("Marble Orchard", "The Wrens",
                    album="Song Stories Weekly",
                    duration_s=1661.0)
    reason = DesktopSurface._track_identity_reason(
        episode, QUERY, expected_duration_s=214.0)
    assert "duration mismatch" in reason
    assert DesktopSurface._track_matches(
        media("Marble Orchard", "The Wrens", duration_s=220.0),
        QUERY, expected_duration_s=214.0)
    assert DesktopSurface._parse_duration_text(
        "Marble Orchard The Wrens Orchard Songs 3:34") == 214.0
    assert DesktopSurface._parse_duration_text(
        "Marble Orchard The Wrens Track") is None


# ------------------------------------------------- overlay recovery
def _overlay_window(audio, on_shift_enter):
    window = FakeWindow()
    box = FakeElement("What do you want to play?", "ComboBox",
                      rect=Rect(300, 110, 700, 44))
    exact = FakeElement(
        "Marble Orchard The Wrens Track", "ListItem",
        selected=True, rect=Rect(400, 230, 560, 52))
    window.elements = [box] + hint_elements() + [exact]

    def dismiss_hints():
        window.elements = [
            e for e in window.elements
            if e.element_info.name not in (
                "Navigate", "Enter Open", "Shift Enter Play")]

    def on_key(keys):
        if keys == "+{ENTER}":
            on_shift_enter(dismiss_hints)
        elif keys == "{ESC}":
            dismiss_hints()

    window.on_key = on_key
    return window


def test_background_episode_recovers_to_exact_track():
    # First activation starts a background episode while the
    # overlay stays open with the exact row highlighted: the
    # candidate is not excluded, the episode is paused, the
    # verified highlight is re-activated, overlay closes.
    audio = FakeAudio()
    presses = [0]

    def on_shift_enter(dismiss_hints):
        presses[0] += 1
        if presses[0] == 1:
            audio.media_state = media(
                "Marble Orchard by The Wrens", "",
                album="Song Stories Weekly",
                duration_s=1661.0)
        else:
            plays(audio, "Marble Orchard", "The Wrens")()
            dismiss_hints()

    window = _overlay_window(audio, on_shift_enter)
    surface, _now = make_surface(audio, window)
    out = surface.media_control("spotify_search_play", QUERY)
    assert "playback playing: Marble Orchard by The Wrens" in out
    assert presses[0] == 2
    assert "pause" in audio.actions  # wrong episode paused
    assert audio.media_state.artist == "The Wrens"


def test_overlay_remaining_after_play_is_closed_before_done():
    audio = FakeAudio()

    def on_shift_enter(dismiss_hints):
        plays(audio, "Marble Orchard", "The Wrens")()
        # Overlay stays open; Escape (fake) dismisses it.

    window = _overlay_window(audio, on_shift_enter)
    surface, _now = make_surface(audio, window)
    out = surface.media_control("spotify_search_play", QUERY)
    assert "Marble Orchard" in out
    assert "{ESC}" in window.keys


def test_overlay_never_closing_exact_playing_claims_done():
    # Superseded by PC smoke T02 (overlay18): exact track
    # verified playing under a leftover overlay is done with
    # an explicit note after bounded close recovery, not an
    # error over correct playback.
    audio = FakeAudio()
    window = FakeWindow()
    box = FakeElement("What do you want to play?", "ComboBox",
                      rect=Rect(300, 110, 700, 44))
    exact = FakeElement(
        "Marble Orchard The Wrens Track", "ListItem",
        selected=True, rect=Rect(400, 230, 560, 52))
    window.elements = [box] + hint_elements() + [exact]
    window.on_key = lambda keys: (
        plays(audio, "Marble Orchard", "The Wrens")()
        if keys == "+{ENTER}" else None)
    surface, _now = make_surface(audio, window, budget=12.0)
    out = surface.media_control("spotify_search_play", QUERY)
    assert "Marble Orchard" in out
    assert "overlay" in out


def test_background_row_never_activated_while_overlay_open():
    audio = FakeAudio()
    window = FakeWindow()
    box = FakeElement("What do you want to play?", "ComboBox",
                      rect=Rect(300, 110, 700, 44))
    playlist = FakeElement(
        "Marble Orchard The Wrens Playlist", "ListItem",
        rect=Rect(400, 230, 560, 52))
    exact = FakeElement(
        "Marble Orchard The Wrens Track", "ListItem",
        rect=Rect(400, 300, 560, 52))
    background = FakeElement(
        "Marble Orchard", "ListItem",
        on_click=plays(audio, "Marble Orchard by The Wrens", ""),
        rect=Rect(400, 700, 560, 52))
    window.elements = [box] + hint_elements() + [
        playlist, exact, background]
    surface, _now = make_surface(audio, window)
    surface._spotify_quick_search_open = True
    clicked = surface._click_track_row(QUERY, wait_polls=2)
    # Exact row is reachable by Down-navigation from the
    # first overlay row, so Shift+Enter is the activation;
    # the background row is never clicked either way.
    assert background.methods == []
    assert clicked is None or clicked[0] == "overlay_play"


# ------------------------------------------------------------ next
class SkipAudio(FakeAudio):
    def __init__(self, media_state, on_next=None):
        super().__init__(media_state)
        self.on_next = on_next

    def media(self, action, prefer_app=""):
        self.actions.append(action)
        if action == "next" and self.on_next:
            self.on_next()
        elif action == "play":
            self.media_state.playing = True
        elif action == "pause":
            self.media_state.playing = False
        return "evidence: playback"


def _skip_surface(audio, elements=()):
    window = FakeWindow()
    window.elements = list(elements)
    surface, _now = make_surface(audio, window)
    return surface, window


def test_next_unchanged_session_recovers_via_transport_ui():
    audio = SkipAudio(media("First Tune", "Singer One"))
    nxt = FakeElement(
        "Next", "Button",
        on_click=plays(audio, "Second Tune", "Singer Two"),
        rect=Rect(700, 850, 60, 44))
    surface, _window = _skip_surface(audio, [nxt])
    out = surface.media_control("next")
    assert "Second Tune by Singer Two" in out
    assert "identity changed and advancing" in out


def test_next_unchanged_everywhere_is_honest_failure():
    audio = SkipAudio(media("First Tune", "Singer One"))
    surface, window = _skip_surface(audio)
    with pytest.raises(SurfaceUnavailable,
                       match="could not be verified"):
        surface.media_control("next")
    assert "{MEDIA_NEXT}" in window.keys


def test_next_changed_but_paused_resumes_and_advances():
    def to_paused():
        audio.media_state = MediaState(
            "Second Tune", "Singer Two", False, "Spotify.exe",
            position_s=3.0, duration_s=200.0)

    audio = SkipAudio(media("First Tune", "Singer One"),
                      on_next=to_paused)
    surface, _window = _skip_surface(audio)
    out = surface.media_control("next")
    assert "Second Tune" in out
    assert audio.media_state.playing is True


def test_next_paused_same_track_is_not_done():
    audio = SkipAudio(MediaState(
        "First Tune", "Singer One", False, "Spotify.exe",
        position_s=30.0, duration_s=200.0))
    surface, _window = _skip_surface(audio)
    with pytest.raises(SurfaceUnavailable,
                       match="could not be verified"):
        surface.media_control("next")


def test_next_episode_transition_skips_past_to_track():
    def to_episode():
        audio.media_state = media(
            "First Tune by Singer One", "",
            album="Song Stories Weekly", duration_s=1500.0)

    audio = SkipAudio(media("First Tune", "Singer One"),
                      on_next=to_episode)
    nxt = FakeElement(
        "Next", "Button",
        on_click=plays(audio, "Second Tune", "Singer Two"),
        rect=Rect(700, 850, 60, 44))
    surface, _window = _skip_surface(audio, [nxt])
    out = surface.media_control("next")
    assert "Second Tune by Singer Two" in out


def test_next_ad_transition_uses_offered_skip():
    def to_ad():
        audio.media_state = MediaState(
            "Listen to music, ad-free.", "Spotify", True,
            "Spotify.exe", position_s=2.0, duration_s=30.0)

    audio = SkipAudio(media("First Tune", "Singer One"),
                      on_next=to_ad)
    skip_ad = FakeElement(
        "Skip ad", "Button",
        on_click=plays(audio, "Second Tune", "Singer Two"),
        rect=Rect(700, 850, 90, 44))
    surface, _window = _skip_surface(audio, [skip_ad])
    out = surface.media_control("next")
    assert "Second Tune by Singer Two" in out
    assert skip_ad.methods  # app-offered control used


# --------------------------------------------------------- executor
class _Step:
    def __init__(self, action, target, text="", expect=""):
        self.action = action
        self.target = target
        self.text = text
        self.expect = expect


class _Obs:
    title = ""
    elements = []


def test_executor_rejects_combined_episode_evidence():
    step = _Step("media", "spotify_search_play",
                 text=QUERY, expect="Marble Orchard")
    ok, _why = HumanOperator._verify_os_action(
        step, _Obs(), _Obs(),
        "evidence: playback playing: "
        "Marble Orchard by The Wrens by ")
    assert ok is False
    ok, _why = HumanOperator._verify_os_action(
        step, _Obs(), _Obs(),
        "evidence: playback playing: "
        "Marble Orchard by The Wrens")
    assert ok is True


def test_executor_rejects_unchanged_or_paused_next():
    step = _Step("media", "next")
    for text in (
            "evidence: playback paused: First Tune by "
            "Singer One (next accepted; track unchanged)",
            "evidence: playback playing: First Tune by "
            "Singer One (track unchanged in read-back)"):
        ok, _why = HumanOperator._verify_os_action(
            step, _Obs(), _Obs(), text)
        assert ok is False
    ok, _why = HumanOperator._verify_os_action(
        step, _Obs(), _Obs(),
        "evidence: playback playing: Second Tune by "
        "Singer Two (next verified: identity changed and "
        "advancing)")
    assert ok is True


# ---------------------------------------------------- final visual
def _record(name, **kw):
    rec = {"name": name, "valid": True, "blank": False,
           "declared_target": True,
           "target_content_visible": True,
           "target_visible_fraction": 0.95,
           "target_crop_nonblank": True,
           "target_foreground": True,
           "target_crop_path": f"{name}-target.png"}
    rec.update(kw)
    return rec


def test_black_final_crop_not_passed_by_earlier_good_shot():
    records = [
        _record("before-close"),
        _record("reopened", final_state=True,
                target_content_visible=False,
                target_visible_fraction=0.0,
                target_crop_nonblank=False),
    ]
    check = harness.visual_evidence_check(records)
    assert check.ok is None
    assert "cannot substitute" in check.evidence
    assert "reopened" in check.evidence


def test_good_final_shot_passes():
    records = [
        _record("before-close",
                target_content_visible=False,
                target_crop_nonblank=False),
        _record("reopened", final_state=True),
    ]
    check = harness.visual_evidence_check(records)
    assert check.ok is True
    assert "reopened" in check.evidence


def test_privacy_withheld_final_not_passed_by_earlier():
    records = [
        _record("before-close"),
        {"name": "reopened", "valid": False, "blank": None,
         "declared_target": True, "final_state": True,
         "reason": "screenshot withheld: privacy could not "
                   "be established"},
    ]
    check = harness.visual_evidence_check(records)
    assert check.ok is None
    assert "cannot substitute" in check.evidence


def test_last_declared_is_final_without_explicit_mark():
    records = [
        _record("early"),
        _record("late", target_content_visible=False,
                target_crop_nonblank=False),
    ]
    check = harness.visual_evidence_check(records)
    assert check.ok is None
    assert "late" in check.evidence


def test_harness_media_delta_rejects_episode_shape():
    before = {"title": "Earlier", "artist": "Someone",
              "playing": False, "paused": True,
              "position_s": 10.0, "source": "spotify"}
    episode = {"title": "Marble Orchard by The Wrens",
               "artist": "", "album": "Song Stories Weekly",
               "playing": True, "paused": False,
               "position_s": 20.0, "duration_s": 1661.0,
               "source": "spotify"}
    check = harness.media_playing_delta_check(
        "playing", before, episode,
        "marble orchard", "the wrens")
    assert check.ok is False
    exact_long = {"title": "Marble Orchard",
                  "artist": "The Wrens",
                  "album": "Orchard Songs",
                  "playing": True, "paused": False,
                  "position_s": 20.0, "duration_s": 1500.0,
                  "source": "spotify"}
    check = harness.media_playing_delta_check(
        "playing", before, exact_long,
        "marble orchard", "the wrens")
    assert check.ok is True
