"""Overnight crazy148 media round 7 holdouts.

Probed at f19fd0ad with unseen titles/devices: a quoted
title kept its stray quote in the search identity;
fullscreen / mute / subtitles compound tails and a cancel
tail were swallowed into the artist; undislike, named
dislike, bare watch-later, quality-first, dubbed audio,
episode-only, SxxExx-show, part-of, queue move up/down,
queue-se-remove, named playlist-add, named premiere /
resume, explicit-song (EN/HI/MR/Devanagari) and Marathi
vajav shapes planned nothing; "make a playlist called X"
created "called X"; watch history opened a fake app.
Executor: a still-watching tail and an episode trailer
trailing the identity passed, while exact sleep-timer
set-for, position-percent, lyrics-showing and named
resume read-backs failed.  Candidate rows: a bare
Download badge outranked the plain row and a Part 2 row
scored for the plain request.  Dialogs: an ad countdown
in the body still clicked Skip ad, and a generic audio
picker was unnamed.  Exact identity and settled
read-back everywhere; neighbours, countdowns, badges
and walls are never the end state.
"""
from __future__ import annotations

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
TITLE = "Cobalt Meadow"
ARTIST = "Priya Solace"
NEXT = "Glass Orchard"
Q = f"{TITLE} by {ARTIST}"
PLAY = [("open", "spotify", ""),
        ("media", "spotify_search_play", Q)]


def m(title=TITLE, artist=ARTIST, pos=5.0, dur=214.0,
      playing=True):
    return MediaState(
        title, artist, playing, "Spotify.exe",
        position_s=pos, duration_s=dur)


def verify(target, text, step_text="", action="media"):
    step = RoutineStep(action, target, text=step_text)
    return HumanOperator._verify_os_action(
        step, OBS, OBS, text)[0]


def plan_steps(command):
    plan = match_desktop_command(command)
    if plan is None:
        return None
    return [(s.action, s.target, s.text) for s in plan.steps]


# ------------------------------------------------------------- planner
@pytest.mark.parametrize("command,steps", [
    (f"play '{TITLE}' by {ARTIST}", PLAY),
    (f'play "{TITLE}" by {ARTIST}', PLAY),
    (f"{TITLE} gaana chalao",
     [("open", "spotify", ""),
      ("media", "spotify_search_play", TITLE)]),
    ("कोबाल्ट मेडो गाना चलाओ",
     [("open", "spotify", ""),
      ("media", "spotify_search_play", "कोबाल्ट मेडो")]),
    ("कोबाल्ट मेडो गाणं लाव",
     [("open", "spotify", ""),
      ("media", "spotify_search_play", "कोबाल्ट मेडो")]),
    (f"{TITLE} vajav",
     [("open", "spotify", ""),
      ("media", "spotify_search_play", TITLE)]),
    (f"play part 2 of {TITLE}",
     [("open", "spotify", ""),
      ("media", "spotify_search_play", f"{TITLE} part 2")]),
    (f"play episode 4 of {TITLE}",
     [("media", "episode_to", f"E04|{TITLE}")]),
    (f"play {TITLE} episode 4",
     [("media", "episode_to", f"E04|{TITLE}")]),
    (f"play S01E04 {TITLE}",
     [("media", "episode_to", f"S01E04|{TITLE}")]),
    (f"{TITLE} S01E04 chalao",
     [("media", "episode_to", f"S01E04|{TITLE}")]),
    (f"move {Q} up in queue",
     [("media", "queue_move_up", Q)]),
    (f"move {Q} down in queue",
     [("media", "queue_move_down", Q)]),
    (f"queue se {TITLE} hatao",
     [("media", "queue_remove", TITLE)]),
    ("make a playlist called Rainy Desk",
     [("media", "playlist_create", "Rainy Desk")]),
    (f"add {Q} to playlist Rainy Desk",
     [("media", "playlist_add", f"Rainy Desk|{Q}")]),
    ("undislike this song", [("media", "undislike", "")]),
    ("remove dislike from this song",
     [("media", "undislike", "")]),
    (f"dislike {Q}", [("media", "dislike", Q)]),
    ("add to watch later",
     [("media", "watch_later_add", "")]),
    ("remove from watch later",
     [("media", "watch_later_remove", "")]),
    ("720p quality lagao",
     [("media", "quality_set", "720p")]),
    ("set audio to Hindi dubbed",
     [("media", "audio_track", "Hindi dubbed")]),
    (f"notify me when {TITLE} premieres",
     [("media", "premiere_notify", TITLE)]),
    (f"set reminder for {TITLE} premiere",
     [("media", "premiere_notify", TITLE)]),
    (f"premiere reminder lagao {TITLE} ke liye",
     [("media", "premiere_notify", TITLE)]),
    (f"resume {TITLE} where I left off",
     [("media", "resume_position", TITLE)]),
    (f"continue watching {TITLE}",
     [("media", "resume_position", TITLE)]),
    # Compound play + fullscreen / mute / subtitles.
    (f"play {Q} in fullscreen",
     PLAY + [("media", "fullscreen_on", "")]),
    (f"play {Q} fullscreen me",
     PLAY + [("media", "fullscreen_on", "")]),
    (f"play {Q} and fullscreen karo",
     PLAY + [("media", "fullscreen_on", "")]),
    (f"play {Q} and mute karo",
     PLAY + [("volume", "mute", "")]),
    (f"play {Q} with subtitles",
     PLAY + [("media", "subtitles_on", "")]),
    (f"play {Q} and subtitles on karo",
     PLAY + [("media", "subtitles_on", "")]),
    # Already-canonical state shapes stay exact (pins).
    ("sleep timer 1.5 hours lagao",
     [("media", "sleep_timer", "90")]),
    ("Marathi subtitles lagao",
     [("media", "subtitles_language", "Marathi")]),
    ("set quality to auto",
     [("media", "quality_set", "auto")]),
    ("repeat one", [("media", "loop_one", "")]),
    ("repeat all", [("media", "loop_all", "")]),
    ("shuffle band karo", [("media", "shuffle_off", "")]),
    ("seek to 75%", [("media", "seek_percent", "75")]),
    ("cast to Bedroom TV",
     [("media", "cast_to", "Bedroom TV")]),
    ("switch to Bluetooth speaker",
     [("media", "audio_output", "Bluetooth speaker")]),
])
def test_media7_commands_plan(command, steps):
    assert plan_steps(command) == steps, command


@pytest.mark.parametrize("command", [
    f"play {Q} and cancel",
    f"play {Q} tomorrow",
    f"if it rains play {Q}",
    f"mom said play {Q}",
    f"don't play {Q}",
    f"cancel playing {Q}",
    f"{TITLE} chalao",          # bare title: which recording?
    "show watch history",
    "clear watch history",
    "delete playlist Rainy Desk",
    "rename playlist Rainy Desk to Sunny Desk",
    "download this video",
    "go live",
    "play episode 0 of Cobalt Meadow",
    "move Cobalt Meadow up in queue later",
])
def test_inert_media7_commands_do_not_plan(command):
    steps = plan_steps(command)
    assert not steps or all(
        s[0] != "media" for s in steps), (command, steps)


# ------------------------------------------------------------ executor
@pytest.mark.parametrize("target,text,step,ok", [
    ("play", f"evidence: playback playing: {Q}; "
     "still watching?", "", False),
    ("play", f"evidence: playback playing: {Q}; "
     "are you still there", "", False),
    ("spotify_search_play",
     f"evidence: playback playing: {Q}; still watching?",
     Q, False),
    ("episode_to",
     f"evidence: episode: S01E04 {TITLE} trailer",
     f"S01E04|{TITLE}", False),
    ("episode_to",
     f"evidence: episode: S01E04 {TITLE} teaser",
     f"S01E04|{TITLE}", False),
    ("episode_to", f"evidence: episode: S01E04 {TITLE}; "
     "playing", f"E04|{TITLE}", True),
    ("episode_to", f"evidence: episode: E04: {TITLE}",
     f"E04|{TITLE}", True),
    ("episode_to", f"evidence: episode: S01E05 {TITLE}",
     f"E04|{TITLE}", False),
    ("episode_to", f"evidence: episode: S02E04 {TITLE}",
     f"S01E04|{TITLE}", False),
    ("undislike", f"evidence: not disliked: {TITLE}",
     "", True),
    ("undislike", f"evidence: undisliked: {TITLE}",
     "", True),
    ("undislike", f"evidence: disliked: {TITLE}", "", False),
    ("undislike",
     f"evidence: not disliked: {TITLE}; final state "
     "disliked", "", False),
    ("dislike", f"evidence: disliked: {Q}", Q, True),
    ("dislike", f"evidence: disliked: {NEXT} by Theo "
     "Marlin", Q, False),
    ("queue_move_up",
     f"evidence: moved up in queue: {Q}", Q, True),
    ("queue_move_up",
     f"evidence: moved down in queue: {Q}", Q, False),
    ("queue_move_down",
     f"evidence: moved down in queue: {Q}; already at "
     "bottom", Q, False),
    ("queue_move_up",
     f"evidence: queue order: {Q} | {NEXT} by Theo "
     "Marlin", Q, False),
    ("playlist_add",
     f"evidence: added to playlist Rainy Desk: {Q}",
     f"Rainy Desk|{Q}", True),
    ("playlist_add",
     f"evidence: added to playlist Rainy Desk: {NEXT} "
     "by Theo Marlin", f"Rainy Desk|{Q}", False),
    ("playlist_add",
     f"evidence: added to playlist Sunny Desk: {Q}",
     f"Rainy Desk|{Q}", False),
    ("premiere_notify",
     f"evidence: reminder set for {TITLE} premiere",
     TITLE, True),
    ("premiere_notify",
     f"evidence: reminder set for {NEXT} premiere",
     TITLE, False),
    ("resume_position",
     f"evidence: resumed at 12:30: {TITLE}", TITLE, True),
    ("resume_position",
     f"evidence: resumed {TITLE} at 12:30; playing",
     TITLE, True),
    ("resume_position",
     f"evidence: resumed at 12:30: {NEXT}", TITLE, False),
    ("resume_position",
     f"evidence: resumed at 0:00: {TITLE}", TITLE, False),
    ("sleep_timer",
     "evidence: sleep timer set for 45 minutes", "45",
     True),
    ("sleep_timer",
     "evidence: sleep timer set for 60 minutes", "45",
     False),
    ("seek_percent", "evidence: position 75%", "75", True),
    ("seek_percent", "evidence: position 50%", "75",
     False),
    ("lyrics_show", "evidence: lyrics showing", "", True),
    ("lyrics_hide", "evidence: lyrics showing", "", False),
    ("audio_track", "evidence: audio track: Hindi dubbed",
     "Hindi dubbed", True),
    ("audio_track", "evidence: audio track: Hindi dubbed",
     "Hindi", False),
    ("quality_set", "evidence: quality: 720p60", "720p",
     False),
    ("subtitles_language",
     "evidence: subtitles: Marathi (auto-generated)",
     "Marathi", False),
    ("cast_to", "evidence: casting to Bedroom TV 2",
     "Bedroom TV", False),
    ("skip_ad", "evidence: skip ad in 3 seconds", "",
     False),
    ("download", f"evidence: download badge: {TITLE}",
     "", False),
    # A download badge beside playing is state, not a wall.
    ("spotify_search_play",
     f"evidence: playback playing: {Q}; download badge",
     Q, True),
    ("spotify_search_play",
     f"evidence: playback playing: {TITLE} Part 2 by "
     f"{ARTIST}", Q, False),
    ("spotify_search_play",
     f"evidence: playback playing: Sponsored: {Q}", Q,
     False),
])
def test_executor_media7_claims(target, text, step, ok):
    assert verify(target, text, step) is ok, text


# ------------------------------------------------------- candidate rows
def test_download_and_part_rows_never_outrank_plain():
    parse = DesktopSurface._candidate_parse
    plain = parse(f"{TITLE} {ARTIST} 3:34", "ListItem", Q)[0]
    assert plain > 0
    assert parse(f"{TITLE} {ARTIST} Download",
                 "ListItem", Q)[0] < plain
    assert parse(f"{TITLE} Part 2 {ARTIST} 3:34",
                 "ListItem", Q)[0] == 0
    assert parse(f"{TITLE} (Part 2) {ARTIST} 3:34",
                 "ListItem", Q)[0] == 0
    # Requested part is the exact identity and wins.
    part_q = f"{TITLE} part 2 by {ARTIST}"
    assert parse(f"{TITLE} Part 2 {ARTIST} 3:34",
                 "ListItem", part_q)[0] > parse(
                     f"{TITLE} {ARTIST} 3:34",
                     "ListItem", part_q)[0]
    # Requested live/remix still outrank plain (pin).
    for version in ("Live", "Remix", "Cover"):
        vq = f"{TITLE} {version.lower()} by {ARTIST}"
        assert parse(f"{TITLE} ({version}) {ARTIST}",
                     "ListItem", vq)[0] > parse(
                         f"{TITLE} {ARTIST}", "ListItem",
                         vq)[0], version


# ------------------------------------------------------------- dialogs
def _dialog(title, texts, buttons, goal="play the video"):
    return classify_dialog(
        DialogSnapshot(title=title, texts=texts,
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize("title,texts,buttons,goal,kind,action,button", [
    ("Ad", ["Skip ad in 5 seconds"], ["Skip ad"],
     "skip ad", "ad_skip", "human", ""),
    ("Ad", ["Ad playing"], ["Skip ad"], "skip ad",
     "ad_skip", "click", "skip ad"),
    ("Audio", ["Choose audio"], ["Hindi", "English"],
     "set audio to Hindi", "audio_track_picker", "click",
     "hindi"),
    ("Audio", ["Choose audio"], ["Hindi", "English"],
     "play the video", "audio_track_picker", "human", ""),
    ("Quality", ["Choose quality"], ["720p", "720p60"],
     "set quality to 720p", "quality_picker", "click",
     "720p"),
    ("Age restricted", ["Sign in to confirm your age"],
     ["Sign in", "Cancel"], "play the video", "age_gate",
     "human", ""),
    ("Region", ["Not available in your region"], ["OK"],
     "play the video", "region_blocked", "human", ""),
    ("Premiere", ["Premieres in 2 hours"],
     ["Notify me", "Cancel"], "play the video", "premiere",
     "human", ""),
    ("Still watching?", ["Are you still watching?"],
     ["Continue watching"], "play the video",
     "confirmation", "human", ""),
])
def test_media7_dialogs(title, texts, buttons, goal, kind,
                        action, button):
    decision = _dialog(title, texts, buttons, goal=goal)
    assert decision.kind == kind, title
    assert decision.action == action, title
    assert decision.button == button, title


# ------------------------------------------- surface, fake elements
def _state_surface(elements, audio=None):
    audio = audio or FakeAudio(m())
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


def test_surface_undislike_exact_and_settled():
    btn = FakeElement("Undislike", "Button")
    btn._on_click = lambda: setattr(
        btn.element_info, "name", "Dislike")
    surface, clicked, _w = _state_surface([btn])
    out = surface.media_control("undislike")
    assert "not disliked" in out.lower()
    assert len(clicked) == 1
    # Already not disliked: Dislike offered, clicks nothing.
    surface, clicked, _w = _state_surface(
        [FakeElement("Dislike", "Button")])
    out = surface.media_control("undislike")
    assert "not disliked" in out.lower()
    assert clicked == []


def test_surface_queue_move_up_exact_only():
    status = FakeElement("", "Text")
    btn = FakeElement(f"Move up in queue: {Q}", "Button")
    btn._on_click = lambda: setattr(
        status.element_info, "name",
        f"Moved up in queue: {Q}")
    surface, clicked, _w = _state_surface([btn, status])
    out = surface.media_control("queue_move_up", Q)
    assert "moved up" in out.lower()
    assert len(clicked) == 1
    # Neighbour move control never clicked.
    surface, clicked, _w = _state_surface(
        [FakeElement(f"Move up in queue: {NEXT} by Theo "
                     "Marlin", "Button")])
    with pytest.raises(SurfaceUnavailable):
        surface.media_control("queue_move_up", Q)
    assert clicked == []


def test_surface_named_playlist_add_neighbour_refused():
    # Current item is Cobalt Meadow; adding a named
    # neighbour to the playlist must not add the current.
    surface, clicked, _w = _state_surface(
        [FakeElement("Rainy Desk", "ListItem")])
    with pytest.raises(SurfaceUnavailable):
        surface.media_control(
            "playlist_add",
            f"Rainy Desk|{NEXT} by Theo Marlin")
    assert clicked == []


def test_surface_named_premiere_neighbour_not_claimed():
    surface, clicked, _w = _state_surface(
        [FakeElement(f"Reminder set for {NEXT} premiere",
                     "Text")])
    with pytest.raises(SurfaceUnavailable):
        surface.media_control("premiere_notify", TITLE)
    assert clicked == []
    surface, clicked, _w = _state_surface(
        [FakeElement(f"Reminder set for {TITLE} premiere",
                     "Text")])
    out = surface.media_control("premiere_notify", TITLE)
    assert TITLE in out
    assert clicked == []


def test_surface_episode_only_row_exact():
    audio = FakeAudio(m(title=f"{TITLE} S01E03",
                        artist=""))
    row = FakeElement(f"{TITLE} Episode 4", "ListItem")
    row._on_click = lambda: setattr(
        audio, "media_state",
        m(title=f"{TITLE} S01E04", artist=""))
    surface, clicked, _w = _state_surface([row], audio)
    out = surface.media_control(
        "episode_to", f"E04|{TITLE}")
    assert "E04" in out
    assert len(clicked) == 1
