"""Overnight media18 holdouts: new media/browser trap shapes.

Probed against the fix97-era code with unseen titles/artists:
mm:ss durations past an hour (62:03) were unparsed so an
episode row scored as the exact track; a Sponsored/Ad/Shorts/
Lyrics tail outranked the exact row; ad-countdown and ad-pod
titles were not recognised as insertions; long-form S01E10
titles were not episode shape; a bare Skip beside countdown
text was never offered; seek-to h:mm:ss did not plan and an
absolute seek past one hour was refused by the backend cap
the planner itself exceeds; seek read-back never checked
identity; cookie opt-out buttons ("Do not sell...") and
OK-only cookie notices were unclassified.
"""
from __future__ import annotations

import pytest

from friday.human.desktop_routines import match_desktop_command
from friday.human.dialogs import DialogSnapshot, classify_dialog
from friday.human.surfaces import DesktopSurface
from friday.windows.audio import MediaState
from friday.windows.uia import SurfaceUnavailable
from tests.friday.test_overlay14_general_holdouts import (
    FakeAudio, FakeElement, FakeWindow, make_surface)

QUERY = "Copper Skyline by Juno Vale"
EXACT_ROW = "Copper Skyline Juno Vale North Pier 3:34"


def media(title, artist, **kw):
    kw.setdefault("source_app", "Spotify.exe")
    kw.setdefault("position_s", 12.0)
    kw.setdefault("duration_s", 214.0)
    return MediaState(title, artist, True, **kw)


# ------------------------------------------- duration text shapes
@pytest.mark.parametrize("text,seconds", [
    ("Row 3:34", 214.0),
    ("Row 31:12", 1872.0),
    ("Row 62:03", 3723.0),      # mm:ss past the hour
    ("Row 90:15", 5415.0),
    ("Row 125:40", 7540.0),
    ("Row 1:02:03", 3723.0),    # same length, h:mm:ss
    ("Row 0:45", 45.0),
])
def test_duration_text_all_clock_shapes(text, seconds):
    assert DesktopSurface._parse_duration_text(text) == seconds


@pytest.mark.parametrize("text", [
    "Row 3:75", "Row 1:75:03", "Row Track", "3:34 Song",
])
def test_duration_text_rejects_non_clocks(text):
    assert DesktopSurface._parse_duration_text(text) is None


def test_hour_plus_episode_row_demoted_like_h_mm_ss():
    parse = DesktopSurface._candidate_parse
    exact = parse(EXACT_ROW, "ListItem", QUERY)[0]
    for tail in ("62:03", "1:02:03", "90:15"):
        score = parse(
            f"Copper Skyline Juno Vale North Pier {tail}",
            "ListItem", QUERY)[0]
        assert 0 < score < exact, tail


# --------------------------------------- sponsored/format neighbours
@pytest.mark.parametrize("name", [
    "Copper Skyline Juno Vale Sponsored",
    "Copper Skyline Juno Vale Ad",
    "Copper Skyline Juno Vale Advertisement",
    "Copper Skyline Juno Vale North Pier Sponsored 3:34",
    "Copper Skyline by Juno Vale Sponsored",
    "Copper Skyline Juno Vale Shorts",
    "Copper Skyline Juno Vale Lyrics",
    "Copper Skyline Juno Vale Official Video",
    "Copper Skyline Juno Vale Music Video",
])
def test_sponsored_and_format_rows_never_outrank_exact(name):
    parse = DesktopSurface._candidate_parse
    exact = parse(EXACT_ROW, "ListItem", QUERY)[0]
    assert parse(name, "ListItem", QUERY)[0] < exact, name


def test_format_qualifiers_are_other_recordings():
    matches = DesktopSurface._title_matches
    for cand in ("Copper Skyline (Lyrics)",
                 "Copper Skyline (Lyric Video)",
                 "Copper Skyline (Official Video)",
                 "Copper Skyline (Music Video)",
                 "Copper Skyline (Spedup)"):
        assert not matches("Copper Skyline", cand,
                           ("juno", "vale")), cand
    # Requesting that format by name still matches it.
    assert matches("Copper Skyline (Lyrics)",
                   "Copper Skyline (Lyrics)", ("juno", "vale"))


def test_episode_number_neighbours_rank_exact_first():
    parse = DesktopSurface._candidate_parse
    for wanted, neighbour in (
            ("Harbour Lights Episode 1",
             "Harbour Lights Episode 10"),
            ("Harbour Lights Episode 10",
             "Harbour Lights Episode 1"),
            ("Harbour Lights S01E1", "Harbour Lights S01E10")):
        assert parse(wanted, "ListItem", wanted)[0] > \
            parse(neighbour, "ListItem", wanted)[0]
        # GSMTC identity never accepts the neighbour episode.
        assert not DesktopSurface._track_matches(
            media(neighbour, "Some Show", duration_s=2700.0),
            wanted)


# ------------------------------------------------- ad insertion shapes
@pytest.mark.parametrize("title,artist,kw", [
    ("Ad will end in 0:05", "", dict(duration_s=30.0)),
    ("Ad ends in 5 seconds", "", dict(duration_s=30.0)),
    ("Your video will play after this ad", "",
     dict(duration_s=30.0)),
    ("Ad 1 of 2", "Some Brand", dict(duration_s=15.0)),
    ("Ad 2 of 2", "Some Brand", dict(duration_s=15.0)),
    ("This ad will end in 0:05", "Some Brand",
     dict(duration_s=30.0)),
])
def test_ad_countdown_and_pod_titles_are_insertions(
        title, artist, kw):
    reason = DesktopSurface._media_ad_reason(
        media(title, artist, **kw), QUERY)
    assert reason, title


def test_real_track_with_ad_words_is_not_an_insertion():
    # A long track by a real artist whose title merely talks
    # about an ad ending is a track, and the requested track
    # itself never is an ad whatever it is called.
    assert DesktopSurface._media_ad_reason(
        media("When The Ad Ends In June", "Juno Vale",
              duration_s=214.0), QUERY) == ""
    assert DesktopSurface._media_ad_reason(
        media("Copper Skyline", "Juno Vale",
              duration_s=214.0), QUERY) == ""


def _skip_surface(elements):
    audio = FakeAudio()
    window = FakeWindow()
    window.elements = elements
    surface, _now = make_surface(audio, window)
    clicked = []
    surface._spotify_elements = (
        lambda deadline=None: (window, elements))
    surface._click_control = (
        lambda ctrl, **kw: clicked.append(ctrl) or True)
    return surface, clicked


@pytest.mark.parametrize("context", [
    "Ad will end in 0:05",
    "Your video will play after this ad",
    "Ad 1 of 2",
    "Advertisement",
])
def test_bare_skip_offered_beside_ad_countdown(context):
    skip = FakeElement("Skip", "Button")
    surface, clicked = _skip_surface(
        [FakeElement(context, "Text"), skip])
    assert surface._click_ad_skip_if_offered() is True
    assert clicked == [skip]


def test_bare_skip_without_ad_context_never_clicked():
    skip = FakeElement("Skip", "Button")
    surface, clicked = _skip_surface(
        [FakeElement("Copper Skyline Juno Vale", "Text"), skip])
    assert surface._click_ad_skip_if_offered() is False
    assert clicked == []


def test_countdown_skip_button_not_clicked_early():
    # "Skip ad in 5" is the app saying not yet; clicking it
    # early is not an offered skip.
    btn = FakeElement("Skip ad in 5", "Button")
    surface, clicked = _skip_surface(
        [FakeElement("Advertisement", "Text"), btn])
    assert surface._click_ad_skip_if_offered() is False
    assert clicked == []


# ------------------------------------------------ episode identity
@pytest.mark.parametrize("title", [
    "Harbour Lights S01E10",
    "Harbour Lights S1 E10 Finale",
    "Harbour Lights Season 2 Episode 1",
])
def test_long_form_episode_numbering_is_non_track(title):
    reason = DesktopSurface._media_non_track_reason(
        media(title, "Some Show", duration_s=2700.0,
              album="Harbour Lights"))
    assert reason, title


def test_short_track_with_episode_word_stays_track():
    assert DesktopSurface._media_non_track_reason(
        media("Episode One", "Juno Vale",
              duration_s=214.0)) == ""


# ------------------------------------------------------------ seek
@pytest.mark.parametrize("command,seconds", [
    ("seek to 1:30", "90"),
    ("seek to 62:03", "3723"),
    ("seek to 1:02:03", "3723"),
    ("go to 2:00:00", "7200"),
    ("gaana 1:02:03 par le jao", "3723"),
])
def test_seek_to_all_timestamp_shapes_plan(command, seconds):
    plan = match_desktop_command(command)
    assert plan is not None, command
    assert [(s.target, s.text) for s in plan.steps] == [
        ("seek_to", seconds)]


class _SeekSession:
    def __init__(self):
        self.targets = []

    async def try_change_playback_position_async(self, delta):
        self.targets.append(delta.total_seconds())
        return True


def _seek_backend(landed):
    from friday.windows.real_backends import PycawAudioBackend
    backend = object.__new__(PycawAudioBackend)
    backend._sleep = lambda seconds: None
    backend._media_poll_s = 0
    backend._refresh_media = lambda session: landed
    return backend


def test_absolute_seek_past_one_hour_reaches_backend():
    before = media("Long Harbour Mix", "Juno Vale",
                   position_s=60.0, duration_s=5400.0)
    landed = media("Long Harbour Mix", "Juno Vale",
                   position_s=3723.0, duration_s=5400.0)
    session = _SeekSession()
    out = _seek_backend(landed)._media_seek(
        session, "seek_to", "3723", before)
    assert session.targets == [3723.0]
    assert "position 3723s" in out


def test_seek_readback_wrong_identity_not_claimed():
    # An ad/next track landing near the target position is
    # not proof the requested seek happened on this track.
    before = media("Copper Skyline", "Juno Vale",
                   position_s=100.0, duration_s=214.0)
    landed = media("Some Brand Jingle", "Some Brand",
                   position_s=130.0, duration_s=30.0)
    with pytest.raises(SurfaceUnavailable):
        _seek_backend(landed)._media_seek(
            _SeekSession(), "seek_forward", "30", before)


def test_seek_beyond_duration_clamp_is_named():
    before = media("Copper Skyline", "Juno Vale",
                   position_s=200.0, duration_s=214.0)
    landed = media("Copper Skyline", "Juno Vale",
                   position_s=214.0, duration_s=214.0)
    out = _seek_backend(landed)._media_seek(
        _SeekSession(), "seek_forward", "30", before)
    assert "clamp" in out.lower()


def test_seek_back_past_zero_clamps_to_start():
    before = media("Copper Skyline", "Juno Vale",
                   position_s=10.0, duration_s=214.0)
    landed = media("Copper Skyline", "Juno Vale",
                   position_s=0.0, duration_s=214.0)
    session = _SeekSession()
    out = _seek_backend(landed)._media_seek(
        session, "seek_back", "30", before)
    assert session.targets == [0.0]
    assert "position 0s" in out


# -------------------------------------- playback claim honesty
def _verify(step, out):
    from friday.human.executor import HumanOperator
    from friday.human.surfaces import Observation
    return HumanOperator._verify_os_action(
        step, Observation("desktop"), Observation("desktop"),
        out)[0]


@pytest.mark.parametrize("target,out", [
    ("play", "evidence: playback playing: Ad will end in "
             "0:05 by Some Brand"),
    ("next", "evidence: playback playing: Ad 1 of 2 by "
             "Some Brand"),
    ("next", "evidence: playback playing: Your video will "
             "play after this ad by Some Brand"),
    ("play", "evidence: playback playing: Copper Skyline "
             "by Juno Vale; buffering"),
    ("play", "evidence: playback playing: Copper Skyline "
             "by Juno Vale; spinner shown, still loading"),
])
def test_executor_rejects_ad_or_buffering_end_state(
        target, out):
    from friday.human.routines import RoutineStep
    assert not _verify(RoutineStep("media", target), out)


@pytest.mark.parametrize("target,out", [
    ("play", "evidence: playback playing: Copper Skyline "
             "by Juno Vale; buffering finished, position "
             "advancing"),
    ("next", "evidence: playback playing: Velvet Static "
             "by Mara Quinn"),
])
def test_executor_accepts_settled_playback(target, out):
    from friday.human.routines import RoutineStep
    assert _verify(RoutineStep("media", target), out)


# --------------------------------------------------- browser dialogs
def _dialog(title, texts, buttons):
    return classify_dialog(
        DialogSnapshot(title=title, texts=texts,
                       buttons=buttons),
        goal="play the video")


@pytest.mark.parametrize("button", [
    "Do not sell my personal information",
    "Do not sell or share my personal information",
    "Reject optional cookies",
    "Reject non-essential cookies",
    "Accept essential only",
    "Only essential",
])
def test_cookie_opt_out_buttons_are_clicked(button):
    decision = _dialog(
        "Your privacy choices",
        ["We use cookies and may share personal information."],
        ["Accept all", button])
    assert decision.kind == "cookie_consent", button
    assert decision.action == "click", button
    # Button identity is the normalised label.
    assert decision.button == button.lower().replace(
        "-", " "), button


def test_cookie_ok_only_banner_is_consent_not_unknown():
    # An OK-only cookie notice is still a consent decision:
    # classified as such and left to the user, never blind-OK
    # and never reported as an unrecognised dialog.
    decision = _dialog(
        "Cookies", ["This site uses cookies to improve "
                    "your experience."], ["OK"])
    assert decision.kind == "cookie_consent"
    assert decision.action == "human"


def test_notification_and_download_traps_stay_human():
    decision = _dialog(
        "example.com wants to", ["Show notifications"],
        ["Allow", "Block"])
    assert decision.action == "human"
    assert decision.button != "allow"
    decision = _dialog(
        "Downloads",
        ["setup.exe may harm your computer"],
        ["Keep", "Discard"])
    assert decision.action == "human"
    assert decision.button != "keep"
