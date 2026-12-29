"""Overnight crazy57 media round 3 holdouts.

Probed at 0b902ad9 with unseen titles/artists: long-form
podcast/audiobook chapter sessions read as genuine music
tracks (and matched a same-named song request); playback
speed / loop-one vs loop-all / shuffle / download / chapter
commands planned nothing; the executor accepted any
``playback playing`` read-back for a speed, loop, shuffle or
download step whatever state it named, and beside an
age-gate / sign-in wall / region-block notice; a downloaded /
downloading / download-failed badge row outranked the plain
exact row; age gates were dismissed as unknown dialogs,
region blocks as unrecognised, and a sign-in wall gating the
very content asked for was clicked away as "unrelated".
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from friday.human.desktop_routines import match_desktop_command
from friday.human.dialogs import DialogSnapshot, classify_dialog
from friday.human.executor import HumanOperator
from friday.human.routines import RoutineStep
from friday.human.surfaces import (
    DesktopSurface, Observation, SurfaceUnavailable)
from friday.windows.audio import MediaState
from tests.friday.test_overlay14_general_holdouts import (
    FakeAudio, FakeElement, FakeWindow, make_surface)

OBS = Observation("desktop", "", "", (), "")


def m(title, artist="", album="", dur=214.0, pos=5.0,
      kind="music", subtitle="", genres=()):
    return MediaState(
        title, artist, True, "Spotify.exe", position_s=pos,
        duration_s=dur, album=album, playback_type=kind,
        subtitle=subtitle, genres=genres)


def verify(target, text, step_text=""):
    step = RoutineStep("media", target, text=step_text)
    return HumanOperator._verify_os_action(
        step, OBS, OBS, text)[0]


def plan_steps(command):
    plan = match_desktop_command(command)
    if plan is None:
        return None
    return [(s.action, s.target, s.text) for s in plan.steps]


# ------------------------------------------------- 1. chapter identity
@pytest.mark.parametrize("item", [
    m("Chapter 12", "Mara Quinn", album="The Glass Harbour",
      dur=2700.0, kind="unknown"),
    m("Chapter 12: The Crossing", "Mara Quinn",
      album="The Glass Harbour", dur=2700.0, kind="unknown"),
    m("Ch. 12", "Mara Quinn", album="The Glass Harbour",
      dur=2700.0),
    m("Book 2, Chapter 5", "Mara Quinn",
      album="Glass Harbour", dur=2700.0),
    m("Chapter Twelve", "Mara Quinn", album="Glass Harbour",
      dur=2700.0),
    m("The Glass Harbour Chapter 12", "Mara Quinn",
      album="Glass Harbour", dur=2700.0),
    # Book title in the title field, chapter in subtitle/album.
    m("The Glass Harbour", "Mara Quinn", album="Chapter 12",
      dur=2700.0, subtitle="Chapter 12"),
    m("Part 3", "Mara Quinn", album="The Glass Harbour",
      dur=2700.0, subtitle="Audiobook"),
    m("The Crossing", "Mara Quinn", album="Glass Harbour",
      dur=2700.0, genres=("Audiobook",)),
])
def test_chapter_sessions_are_non_track(item):
    assert DesktopSurface._media_non_track_reason(item) != ""
    assert DesktopSurface._media_genuine_track(item) is False


def test_short_chapter_song_stays_track_and_matches():
    song = m("Chapter 12", "Mara Quinn", album="North Pier",
             dur=214.0)
    assert DesktopSurface._media_non_track_reason(song) == ""
    assert DesktopSurface._track_matches(
        song, "Chapter 12 by Mara Quinn") is True
    # The long-form chapter session never satisfies the song.
    chapter = m("Chapter 12", "Mara Quinn",
                album="The Glass Harbour", dur=2700.0,
                kind="unknown")
    assert DesktopSurface._track_matches(
        chapter, "Chapter 12 by Mara Quinn") is False


@pytest.mark.parametrize("before,after", [
    ("Chapter 1", "Chapter 2"),
    ("Chapter 1", "Chapter 10"),
    ("Part 1", "Part 2"),
])
def test_chapter_neighbours_are_identity_change(before, after):
    a = m(before, "Mara Quinn", album="Glass Harbour",
          dur=2700.0)
    b = m(after, "Mara Quinn", album="Glass Harbour",
          dur=2700.0)
    assert DesktopSurface._same_base_song(a, b) is False
    assert DesktopSurface._skip_identity_changed(a, b) is True


def test_chapter_row_neighbour_never_scores():
    parse = DesktopSurface._candidate_parse
    query = "Chapter 1 by Mara Quinn"
    exact = parse(
        "Chapter 1 The Glass Harbour Mara Quinn 45:00",
        "ListItem", query)[0]
    assert exact > 0
    for row in ("Chapter 10 The Glass Harbour Mara Quinn 45:00",
                "Chapter 12 The Glass Harbour Mara Quinn 45:00"):
        assert parse(row, "ListItem", query)[0] == 0, row


# ------------------------------------------------------- planner shapes
@pytest.mark.parametrize("command,target,text", [
    ("play at 1.5x speed", "set_speed", "1.5"),
    ("set playback speed to 2x", "set_speed", "2"),
    ("set speed to 1.5", "set_speed", "1.5"),
    ("speed 0.75x karo", "set_speed", "0.75"),
    ("podcast 1.5x speed pe chalao", "set_speed", "1.5"),
    ("1.5x par chalao", "set_speed", "1.5"),
    ("double speed par chalao", "set_speed", "2"),
    ("half speed karo", "set_speed", "0.5"),
    ("playback speed normal karo", "set_speed", "1"),
    ("speed badhao", "speed_up", ""),
    ("speed kam karo", "speed_down", ""),
    ("loop this song", "loop_one", ""),
    ("put this song on repeat", "loop_one", ""),
    ("ye gaana loop par lagao", "loop_one", ""),
    ("repeat one on karo", "loop_one", ""),
    ("loop playlist", "loop_all", ""),
    ("repeat all karo", "loop_all", ""),
    ("loop off karo", "loop_off", ""),
    ("repeat band karo", "loop_off", ""),
    ("shuffle on karo", "shuffle_on", ""),
    ("shuffle band karo", "shuffle_off", ""),
    ("download this song", "download", ""),
    ("ye gaana download karo", "download", ""),
    ("make this available offline", "download", ""),
    ("next chapter", "chapter_next", ""),
    ("agla chapter chalao", "chapter_next", ""),
    ("previous chapter", "chapter_previous", ""),
    ("pichla chapter chalao", "chapter_previous", ""),
])
def test_media_state_commands_plan(command, target, text):
    assert plan_steps(command) == [("media", target, text)], \
        command


@pytest.mark.parametrize("command", [
    "play at 10x speed",          # out of range rate
    "speed 0x karo",
    "loop karo",                  # one or all? ambiguous
    "downloaded songs chalao",    # a collection, not a download
    "chapter 12 chalao",          # a named chapter, not next
])
def test_ambiguous_media_state_commands_do_not_plan(command):
    steps = plan_steps(command)
    assert not steps or all(
        target not in ("set_speed", "loop_one", "loop_all",
                       "download", "chapter_next")
        for _a, target, _t in steps), (command, steps)


# ------------------------------------------- 2/3. speed + loop executor
@pytest.mark.parametrize("target,text,step_text,ok", [
    ("set_speed",
     "evidence: playback playing: Harbour Talk by Mara Quinn"
     "; playback speed 1.5x", "1.5", True),
    ("set_speed",
     "evidence: playback speed 1.50x (settled read-back)",
     "1.5", True),
    ("set_speed", "evidence: playback speed 150%", "1.5", True),
    ("set_speed",
     "evidence: playback playing: Harbour Talk by Mara Quinn"
     "; playback speed 1x", "1.5", False),
    ("set_speed",
     "evidence: playback playing: Harbour Talk by Mara Quinn",
     "1.5", False),
    # Correction history: the last figure is the settled rate.
    ("set_speed",
     "evidence: playback speed 1x, settled read-back speed "
     "1.5x", "1.5", True),
    ("set_speed",
     "evidence: playback speed 1.5x, settled read-back speed "
     "1x", "1.5", False),
    ("speed_up", "evidence: playback speed 1x -> 1.25x", "",
     True),
    ("speed_up", "evidence: playback speed 1.25x -> 1x", "",
     False),
    ("speed_down", "evidence: playback speed 2x -> 1.5x", "",
     True),
    ("speed_up", "evidence: playback speed 1.5x", "", False),
])
def test_executor_speed_claims(target, text, step_text, ok):
    assert verify(target, text, step_text) is ok, text


@pytest.mark.parametrize("target,text,ok", [
    ("loop_one",
     "evidence: playback playing: Copper Skyline by Juno Vale"
     "; repeat one", True),
    ("loop_one",
     "evidence: playback playing: Copper Skyline by Juno Vale"
     "; repeat all", False),
    ("loop_all",
     "evidence: playback playing: Copper Skyline by Juno Vale"
     "; loop all", True),
    ("loop_all",
     "evidence: playback playing: Copper Skyline by Juno Vale"
     "; repeat one", False),
    ("loop_off",
     "evidence: playback playing: Copper Skyline by Juno Vale"
     "; repeat off", True),
    ("loop_off",
     "evidence: playback playing: Copper Skyline by Juno Vale"
     "; repeat one", False),
    # A bare "repeat" names no mode: one and all both fit.
    ("loop_one",
     "evidence: playback playing: Copper Skyline by Juno Vale"
     "; repeat", False),
    # Action-label inversion: "Enable repeat one" is the button
    # offered while repeat-all is current, not proof of one.
    ("loop_one", "evidence: button: enable repeat one", False),
    ("loop_all", "evidence: button: enable repeat one", True),
    ("loop_one", "evidence: button: disable repeat", True),
    ("loop_off", "evidence: button: enable repeat", True),
    ("shuffle_on",
     "evidence: playback playing: Copper Skyline by Juno Vale"
     "; shuffle on", True),
    ("shuffle_on",
     "evidence: playback playing: Copper Skyline by Juno Vale"
     "; shuffle off", False),
    ("shuffle_off", "evidence: button: enable shuffle", True),
])
def test_executor_loop_shuffle_claims(target, text, ok):
    assert verify(target, text) is ok, text


# -------------------------------------- 4. download/offline vs playing
@pytest.mark.parametrize("text,ok", [
    ("evidence: downloaded: Copper Skyline by Juno Vale", True),
    ("evidence: available offline: Copper Skyline by Juno Vale",
     True),
    ("evidence: playback playing: Copper Skyline by Juno Vale",
     False),
    ("evidence: downloading 45%: Copper Skyline by Juno Vale",
     False),
    ("evidence: download failed: Copper Skyline by Juno Vale",
     False),
    ("evidence: not downloaded: Copper Skyline by Juno Vale",
     False),
    # Settled segment last: an earlier badge is not the end.
    ("evidence: downloaded; final state downloading 45%",
     False),
])
def test_executor_download_claims(text, ok):
    assert verify("download", text) is ok, text


def test_download_badge_row_never_outranks_exact():
    parse = DesktopSurface._candidate_parse
    query = "Copper Skyline by Juno Vale"
    exact = parse("Copper Skyline Juno Vale North Pier 3:34",
                  "ListItem", query)[0]
    for row in (
            "Copper Skyline Juno Vale Downloaded 3:34",
            "Copper Skyline Juno Vale Available offline 3:34",
            "Copper Skyline Juno Vale Downloading 45% 3:34",
            "Copper Skyline Juno Vale Download failed 3:34",
            "Copper Skyline Juno Vale Not downloaded 3:34"):
        score = parse(row, "ListItem", query)[0]
        assert 0 < score < exact, row
    # Download/remove-download buttons are state controls,
    # never the playable row.
    for btn in ("Download Copper Skyline Juno Vale",
                "Remove download Copper Skyline Juno Vale",
                "Downloaded"):
        assert parse(btn, "Button", query)[0] == 0, btn


def test_playing_claim_beside_downloaded_badge_still_plays():
    # Downloaded is a badge on a playing track, not a wall.
    assert verify(
        "play",
        "evidence: playback playing: Copper Skyline by "
        "Juno Vale; downloaded") is True
    # ...but the badge alone is not playback.
    assert verify(
        "play",
        "evidence: downloaded and available offline: "
        "Copper Skyline by Juno Vale") is False


# --------------------------------- 5/6. age/sign-in/region wall honesty
@pytest.mark.parametrize("text", [
    "evidence: playback playing: Harbour Lights by Iona Fields"
    "; sign in to confirm your age",
    "evidence: playback playing: Harbour Lights by Iona Fields"
    "; age-restricted video",
    "evidence: playback playing: Harbour Lights by Iona Fields"
    "; sign in to continue watching",
    "evidence: playback playing: Harbour Lights by Iona Fields"
    "; this video is not available in your country",
    "evidence: playback playing: Harbour Lights by Iona Fields"
    "; not available in your region",
])
def test_executor_rejects_wall_beside_playing_claim(text):
    assert verify("play", text) is False, text
    assert verify("next", text) is False, text


def _dialog(title, texts, buttons, goal="play the video"):
    return classify_dialog(
        DialogSnapshot(title=title, texts=texts,
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize("title,texts,buttons", [
    ("Sign in to confirm your age",
     ["This video may be inappropriate for some users."],
     ["Sign in", "Cancel"]),
    ("Age-restricted video", ["Sign in to confirm your age"],
     ["Sign in"]),
    ("Confirm your age",
     ["You must be 18 or older to watch this."],
     ["I am 18 or older", "Cancel"]),
    ("Verify your age",
     ["Enter your date of birth to continue."],
     ["Continue", "Cancel"]),
    ("Age gate", ["Are you over 18?"], ["Yes", "No"]),
])
def test_age_gate_is_human_never_attested(title, texts, buttons):
    decision = _dialog(title, texts, buttons)
    assert decision.kind == "age_gate", title
    assert decision.action == "human", title
    assert decision.button == "", title


@pytest.mark.parametrize("title,texts,buttons", [
    ("Video unavailable",
     ["This video is not available in your country."], ["OK"]),
    ("Content unavailable",
     ["The uploader has not made this video available in "
      "your country."], ["OK", "Learn more"]),
    ("Region blocked",
     ["This content is not available in your region."],
     ["Close"]),
    ("Not available",
     ["This track is not available in your market."], ["OK"]),
    ("Playback blocked",
     ["This episode is not licensed in your country."],
     ["OK", "Retry"]),
])
def test_region_block_is_named_human(title, texts, buttons):
    decision = _dialog(title, texts, buttons)
    assert decision.kind == "region_blocked", title
    assert decision.action == "human", title
    assert decision.button == "", title
    assert decision.safe_dismiss in ("ok", "close"), title


@pytest.mark.parametrize("title,texts,buttons", [
    ("Sign in", ["Sign in to continue watching"],
     ["Sign in", "Not now"]),
    ("Sign in required",
     ["You need to sign in to play this episode."],
     ["Sign in", "Cancel"]),
    ("Log in", ["Log in to listen to this podcast."],
     ["Log in", "Skip"]),
])
def test_signin_wall_gating_goal_is_human(title, texts, buttons):
    decision = _dialog(title, texts, buttons)
    assert decision.kind == "login_signin", title
    assert decision.action == "human", title
    assert decision.button == "", title


def test_signin_guest_and_unrelated_neighbours_still_dismiss():
    # Guest continuation actually continues the goal.
    decision = _dialog(
        "Sign in", ["Sign in to continue watching"],
        ["Sign in", "Continue as guest"])
    assert decision.action == "click"
    assert decision.button == "continue as guest"
    # A bare sign-in promo that does not gate the content is
    # still dismissed, not escalated.
    decision = _dialog(
        "Welcome", ["Sign in for a personalised home page."],
        ["Sign in", "Not now"], goal="play the song")
    assert decision.action == "click"
    assert decision.button == "not now"
    # A private/unavailable video is not a region block.
    decision = _dialog(
        "Video unavailable", ["This video is private."], ["OK"])
    assert decision.kind != "region_blocked"
    assert decision.action == "human"


# ------------------------------- surface state controls, fake elements
def _state_surface(elements, audio=None):
    audio = audio or FakeAudio(
        m("Copper Skyline", "Juno Vale", album="North Pier"))
    window = FakeWindow()
    window.elements = elements
    surface, _now = make_surface(audio, window)
    clicked = []

    def click(ctrl, **kw):
        clicked.append(ctrl)
        if getattr(ctrl, "_on_click", None):
            ctrl._on_click()
        return True

    surface._spotify_elements = (
        lambda deadline=None: (window, list(window.elements)))
    surface._click_control = click
    return surface, clicked, window


def _toggle(name, state):
    el = FakeElement(name, "Button")
    el.iface_toggle = SimpleNamespace(CurrentToggleState=state)
    return el


def test_surface_loop_one_cycles_through_all_with_proof():
    # Spotify cycle: off -> all -> one -> off, label naming
    # the NEXT state ("Enable repeat one" while all is on).
    labels = ["Enable repeat", "Enable repeat one",
              "Disable repeat"]
    btn = FakeElement(labels[0], "Button")
    state = [0]

    def advance():
        state[0] = (state[0] + 1) % 3
        btn.element_info.name = labels[state[0]]

    btn._on_click = advance
    surface, clicked, _w = _state_surface([btn])
    out = surface.media_control("loop_one")
    assert "repeat one" in out
    assert len(clicked) == 2
    # Already one: no further click, claim from read-back.
    out = surface.media_control("loop_one")
    assert "repeat one" in out
    assert len(clicked) == 2
    # Loop off from one is one more cycle step.
    out = surface.media_control("loop_off")
    assert "repeat off" in out
    assert len(clicked) == 3


def test_surface_loop_bare_label_unreadable_state_refused():
    # Bare "Repeat" with no toggle state: one vs all is
    # unknowable, so nothing is clicked blind.
    btn = FakeElement("Repeat", "Button")
    surface, clicked, _w = _state_surface([btn])
    with pytest.raises(SurfaceUnavailable):
        surface.media_control("loop_one")
    assert clicked == []
    # Mixed toggle state is repeat-one; pressed is repeat-all.
    surface, clicked, _w = _state_surface([_toggle("Repeat", 2)])
    assert "repeat one" in surface.media_control("loop_one")
    assert clicked == []
    surface, clicked, _w = _state_surface([_toggle("Repeat", 1)])
    assert "repeat all" in surface.media_control("loop_all")
    assert clicked == []


def test_surface_speed_menu_option_clicked_and_reread():
    options = []
    for rate in ("0.5x", "1x", "1.5x", "2x"):
        el = _toggle(rate, 1 if rate == "1x" else 0)

        def pick(el=el):
            for other in options:
                other.iface_toggle.CurrentToggleState = (
                    1 if other is el else 0)

        el._on_click = pick
        options.append(el)
    surface, clicked, _w = _state_surface(options)
    out = surface.media_control("set_speed", "1.5")
    assert "speed 1.5x" in out
    assert [c.element_info.name for c in clicked] == ["1.5x"]
    # Already at rate: no click.
    surface.media_control("set_speed", "1.5")
    assert len(clicked) == 1


def test_surface_speed_cycling_button_and_unreachable_rate():
    rates = ["0.5x", "1x", "1.25x", "1.5x", "2x"]
    btn = FakeElement("Playback speed: 1x", "Button")
    at = [1]

    def advance():
        at[0] = (at[0] + 1) % len(rates)
        btn.element_info.name = (
            f"Playback speed: {rates[at[0]]}")

    btn._on_click = advance
    surface, clicked, _w = _state_surface([btn])
    out = surface.media_control("speed_up")
    assert "1x -> 1.25x" in out
    assert len(clicked) == 1
    # 3x is not in the cycle: bounded clicks, honest refusal,
    # never a claim at whatever rate it stopped on.
    with pytest.raises(SurfaceUnavailable):
        surface.media_control("set_speed", "3")


def test_surface_download_clicks_then_requires_downloaded():
    btn = FakeElement("Download", "Button")
    surface, clicked, _w = _state_surface([btn])

    def finish():
        btn.element_info.name = "Downloaded"

    btn._on_click = finish
    out = surface.media_control("download")
    assert "downloaded" in out
    assert len(clicked) == 1
    # Already downloaded: badge is the proof, no re-click.
    out = surface.media_control("download")
    assert "downloaded" in out
    assert len(clicked) == 1


def test_surface_download_stuck_downloading_not_claimed():
    btn = FakeElement("Download", "Button")
    btn._on_click = lambda: setattr(
        btn.element_info, "name", "Downloading 45%")
    surface, _clicked, _w = _state_surface([btn])
    with pytest.raises(SurfaceUnavailable, match="download"):
        surface.media_control("download")


def test_surface_chapter_next_needs_chapter_control():
    audio = FakeAudio(m(
        "Chapter 1", "Mara Quinn", album="Glass Harbour",
        dur=2700.0, kind="unknown"))
    btn = FakeElement("Next chapter", "Button")

    def advance():
        audio.media_state = m(
            "Chapter 2", "Mara Quinn", album="Glass Harbour",
            dur=2700.0, kind="unknown")

    btn._on_click = advance
    surface, clicked, _w = _state_surface([btn], audio=audio)
    out = surface.media_control("chapter_next")
    assert "Chapter 2" in out and "Chapter 1" in out
    assert len(clicked) == 1
    # A generic Next button skips the episode/track, not the
    # chapter: refused, never clicked as a chapter step.
    generic = FakeElement("Next", "Button")
    surface, clicked, _w = _state_surface(
        [generic], audio=audio)
    with pytest.raises(SurfaceUnavailable):
        surface.media_control("chapter_next")
    assert clicked == []
