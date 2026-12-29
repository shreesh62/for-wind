"""Overnight crazy108 media round 5 holdouts.

Probed at b4e1d09d with unseen titles/devices: queue
remove/clear/move-to-top, playlist remove, audio-track
language, percent seek, fullscreen, quality, skip
intro/recap/credits, watch-later, sleep timer and exact
episode steps planned nothing; a deferral suffix ("play X
by Y later/tomorrow/at 9 pm") and compound tails (volume /
device / timer / like / repeat) were swallowed into the
artist identity and played now; search-and-play accepted
a paused, muted, stalled, unavailable, removed, paywalled
or end-of-playlist read-back; seek position and settled
volume figures were not judged exactly; premium /
unavailable / explicit badge rows outranked the plain
exact row; paywall and removed-content dialogs were
dismissed or unknown.  Every claim needs exact identity
and settled state read-back; opening/clicking, a picker
listing, a countdown or a neighbour is never the end
state, and a deferred play never plays now.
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
TITLE = "Velvet Cartographer"
ARTIST = "Nadia Fern"
NEXT = "Glass Orchard"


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
@pytest.mark.parametrize("command,target,text", [
    ("remove Velvet Cartographer by Nadia Fern from queue",
     "queue_remove", "Velvet Cartographer by Nadia Fern"),
    ("remove this song from queue", "queue_remove", ""),
    ("ye gaana queue se hatao", "queue_remove", ""),
    ("clear queue", "queue_clear", ""),
    ("queue clear karo", "queue_clear", ""),
    ("queue khali karo", "queue_clear", ""),
    ("move Velvet Cartographer by Nadia Fern to top of "
     "queue", "queue_move_top",
     "Velvet Cartographer by Nadia Fern"),
    ("queue me Velvet Cartographer by Nadia Fern ko pehle "
     "lagao", "queue_move_top",
     "Velvet Cartographer by Nadia Fern"),
    ("remove this song from playlist Monsoon Ledger",
     "playlist_remove", "Monsoon Ledger"),
    ("Monsoon Ledger playlist se ye gaana hatao",
     "playlist_remove", "Monsoon Ledger"),
    ("remove Velvet Cartographer by Nadia Fern from "
     "playlist Monsoon Ledger", "playlist_remove",
     "Monsoon Ledger|Velvet Cartographer by Nadia Fern"),
    ("set audio track to Hindi", "audio_track", "Hindi"),
    ("audio track Hindi karo", "audio_track", "Hindi"),
    ("audio language Marathi karo", "audio_track", "Marathi"),
    ("set audio track to Hindi (dubbed)", "audio_track",
     "Hindi (dubbed)"),
    ("original audio karo", "audio_track", "Original"),
    ("seek to 50 percent", "seek_percent", "50"),
    ("seek to 50%", "seek_percent", "50"),
    ("video 75 percent par le jao", "seek_percent", "75"),
    ("skip to halfway", "seek_percent", "50"),
    ("go to middle of song", "seek_percent", "50"),
    ("seek to 0 percent", "seek_percent", "0"),
    ("fullscreen on karo", "fullscreen_on", ""),
    ("full screen karo", "fullscreen_on", ""),
    ("exit fullscreen", "fullscreen_off", ""),
    ("fullscreen band karo", "fullscreen_off", ""),
    ("set quality to 1080p", "quality_set", "1080p"),
    ("quality 720p karo", "quality_set", "720p"),
    ("video quality auto karo", "quality_set", "auto"),
    ("skip intro", "skip_segment", "intro"),
    ("intro skip karo", "skip_segment", "intro"),
    ("skip recap", "skip_segment", "recap"),
    ("skip credits", "skip_segment", "credits"),
    ("add this video to watch later", "watch_later_add", ""),
    ("watch later me add karo", "watch_later_add", ""),
    ("add Velvet Cartographer by Nadia Fern to watch later",
     "watch_later_add", "Velvet Cartographer by Nadia Fern"),
    ("sleep timer 30 minutes lagao", "sleep_timer", "30"),
    ("stop music after 30 minutes", "sleep_timer", "30"),
    ("30 minute baad gaana band karo", "sleep_timer", "30"),
    ("sleep timer off karo", "sleep_timer_off", ""),
    ("cancel sleep timer", "sleep_timer_off", ""),
    ("stop after this song", "sleep_timer", "end_of_track"),
    ("play next episode", "episode_next", ""),
    ("agla episode chalao", "episode_next", ""),
    ("previous episode chalao", "episode_previous", ""),
    ("go to season 2 episode 3", "episode_to", "S02E03"),
    ("season 2 episode 3 chalao", "episode_to", "S02E03"),
    ("S02E03 chalao", "episode_to", "S02E03"),
    ("play Harbour Lights S02E03", "episode_to",
     "S02E03|Harbour Lights"),
])
def test_media5_commands_plan(command, target, text):
    assert plan_steps(command) == [("media", target, text)], \
        command


@pytest.mark.parametrize("command", [
    "remove from queue",            # remove what?
    "move to top of queue",         # move what?
    "remove this song from playlist",   # which playlist?
    "set audio track",              # which language?
    "seek to 150 percent",          # past the end
    "seek to percent",
    "set quality to 9999p",         # not an offered rung
    "quality karo",                 # which quality?
    "intro karo",                   # skip what (segment)?
    "sleep timer lagao",            # how long?
    "sleep timer 0 minutes lagao",
    "episode chalao",               # which episode?
    "go to season 2",               # which episode?
    "Velvet Cartographer chalao",  # bare title: which recording?
])
def test_ambiguous_media5_commands_do_not_plan(command):
    steps = plan_steps(command)
    assert not steps or all(
        s[0] != "media" for s in steps), (command, steps)


# ------------------------------------------- deferral / negation inert
@pytest.mark.parametrize("command", [
    "play Velvet Cartographer by Nadia Fern later",
    "play Velvet Cartographer by Nadia Fern tomorrow",
    "play Velvet Cartographer by Nadia Fern at 9 pm",
    "play Velvet Cartographer by Nadia Fern after dinner",
    "play Velvet Cartographer by Nadia Fern but not now",
    "Velvet Cartographer by Nadia Fern baad me chalao",
    "kal Velvet Cartographer by Nadia Fern chalao",
    "don't play Velvet Cartographer by Nadia Fern",
    "Velvet Cartographer by Nadia Fern abhi mat chalao",
    "play Velvet Cartographer by Nadia Fern twice",
    "pause music and message mom hi",
    "play and pause",
    "pause and play",
    "next and previous",
    "cancel buffering",
])
def test_deferred_negated_contradictory_never_play_now(command):
    steps = plan_steps(command)
    assert not steps or all(
        s[1] not in ("spotify_search_play", "play", "pause",
                     "next", "previous")
        for s in steps), (command, steps)


# ------------------------------------------------------ compound plans
@pytest.mark.parametrize("command,steps", [
    ("play Velvet Cartographer by Nadia Fern and set "
     "volume to 40",
     [("open", "spotify", ""),
      ("media", "spotify_search_play",
       "Velvet Cartographer by Nadia Fern"),
      ("volume", "set", "40")]),
    ("play Velvet Cartographer by Nadia Fern at volume 40",
     [("open", "spotify", ""),
      ("media", "spotify_search_play",
       "Velvet Cartographer by Nadia Fern"),
      ("volume", "set", "40")]),
    ("play Velvet Cartographer by Nadia Fern on Balcony "
     "Speaker",
     [("open", "spotify", ""),
      ("media", "spotify_search_play",
       "Velvet Cartographer by Nadia Fern"),
      ("media", "cast_to", "Balcony Speaker")]),
    ("play Velvet Cartographer by Nadia Fern on repeat",
     [("open", "spotify", ""),
      ("media", "spotify_search_play",
       "Velvet Cartographer by Nadia Fern"),
      ("media", "loop_one", "")]),
    ("play Velvet Cartographer by Nadia Fern and like it",
     [("open", "spotify", ""),
      ("media", "spotify_search_play",
       "Velvet Cartographer by Nadia Fern"),
      ("media", "like", "")]),
    ("play Velvet Cartographer by Nadia Fern and stop "
     "after 30 minutes",
     [("open", "spotify", ""),
      ("media", "spotify_search_play",
       "Velvet Cartographer by Nadia Fern"),
      ("media", "sleep_timer", "30")]),
    ("play music for 30 minutes then stop",
     [("media", "play", ""), ("media", "sleep_timer", "30")]),
])
def test_compound_media_plans_exact_steps(command, steps):
    assert plan_steps(command) == steps, command


# ---------------------------------------------- executor media5 claims
@pytest.mark.parametrize("target,text,step,ok", [
    ("queue_remove",
     f"evidence: removed from queue: {TITLE} by {ARTIST}",
     f"{TITLE} by {ARTIST}", True),
    ("queue_remove",
     f"evidence: removed from queue: {NEXT} by Theo Marlin",
     f"{TITLE} by {ARTIST}", False),
    ("queue_remove",
     f"evidence: queued: {TITLE} by {ARTIST}",
     f"{TITLE} by {ARTIST}", False),
    ("queue_remove",
     "evidence: button: remove from queue", "", False),
    ("queue_clear", "evidence: queue cleared; queue empty",
     "", True),
    ("queue_clear",
     f"evidence: queue: {NEXT} by Theo Marlin", "", False),
    ("queue_move_top",
     f"evidence: queue order: {TITLE} by {ARTIST} | "
     f"{NEXT} by Theo Marlin", f"{TITLE} by {ARTIST}", True),
    ("queue_move_top",
     f"evidence: queue order: {NEXT} by Theo Marlin | "
     f"{TITLE} by {ARTIST}", f"{TITLE} by {ARTIST}", False),
    ("queue_move_top",
     f"evidence: up next: {TITLE} by {ARTIST}",
     f"{TITLE} by {ARTIST}", False),
    ("playlist_remove",
     f"evidence: removed from playlist Monsoon Ledger: "
     f"{TITLE} by {ARTIST}", "Monsoon Ledger", True),
    ("playlist_remove",
     f"evidence: removed from playlist Evening Ledger: "
     f"{TITLE}", "Monsoon Ledger", False),
    ("playlist_remove",
     f"evidence: removed from queue: {TITLE}",
     "Monsoon Ledger", False),
    ("audio_track", "evidence: audio track: Hindi",
     "Hindi", True),
    ("audio_track", "evidence: audio track: Hindi (dubbed)",
     "Hindi", False),
    ("audio_track", "evidence: subtitles: Hindi",
     "Hindi", False),
    ("audio_track",
     "evidence: audio track options: Hindi, English",
     "Hindi", False),
    ("seek_percent",
     "evidence: seek_percent 50%: position 107s of 214s: "
     f"{TITLE} by {ARTIST}", "50", True),
    ("seek_percent",
     "evidence: seek_percent 50%: position 20s of 214s",
     "50", False),
    ("seek_percent",
     "evidence: seek_percent 75%: position 160s of 214s",
     "50", False),
    ("fullscreen_on", "evidence: fullscreen on", "", True),
    ("fullscreen_on", "evidence: fullscreen off", "", False),
    ("fullscreen_off",
     "evidence: button: exit full screen", "", False),
    ("fullscreen_off", "evidence: full screen off", "",
     True),
    ("quality_set", "evidence: quality: 1080p", "1080p",
     True),
    ("quality_set", "evidence: quality: 1080p Premium",
     "1080p", False),
    ("quality_set", "evidence: quality options: 1080p, 720p",
     "1080p", False),
    ("quality_set", "evidence: quality: auto", "auto", True),
    ("skip_segment", "evidence: skipped intro", "intro",
     True),
    ("skip_segment", "evidence: skipped recap", "intro",
     False),
    ("skip_segment", "evidence: button: skip intro",
     "intro", False),
    ("watch_later_add",
     f"evidence: added to watch later: {TITLE} by {ARTIST}",
     f"{TITLE} by {ARTIST}", True),
    ("watch_later_add",
     f"evidence: already in watch later: {TITLE}; "
     "duplicate not added", "", True),
    ("watch_later_add",
     f"evidence: queued: {TITLE}", "", False),
    ("sleep_timer", "evidence: sleep timer: 30 minutes",
     "30", True),
    ("sleep_timer", "evidence: sleep timer: 15 minutes",
     "30", False),
    ("sleep_timer",
     "evidence: playback paused: sleep timer fired", "30",
     False),
    ("sleep_timer", "evidence: sleep timer: end of track",
     "end_of_track", True),
    ("sleep_timer_off", "evidence: sleep timer off", "",
     True),
    ("sleep_timer_off",
     "evidence: sleep timer: 30 minutes", "", False),
    ("episode_next",
     "evidence: episode next: Harbour Lights S01E10 "
     "(was Harbour Lights S01E09)", "", True),
    ("episode_next",
     "evidence: episode next: Harbour Lights S01E10 "
     "(was Harbour Lights S01E10)", "", False),
    ("episode_next",
     "evidence: episode next: Harbour Lights S01E09 "
     "(was Harbour Lights S01E10)", "", False),
    ("episode_previous",
     "evidence: episode previous: Harbour Lights S01E09 "
     "(was Harbour Lights S01E10)", "", True),
    ("episode_to",
     "evidence: episode: S02E03: Harbour Lights Finale",
     "S02E03", True),
    ("episode_to",
     "evidence: episode: S02E30: Harbour Lights Finale",
     "S02E03", False),
    ("episode_to",
     "evidence: episodes: S02E03, S02E04", "S02E03", False),
    ("episode_to",
     "evidence: episode: S02E03: Other Show",
     "S02E03|Harbour Lights", False),
    # Settled segment last.
    ("audio_track",
     "evidence: audio track: Hindi; final state audio "
     "track: English", "Hindi", False),
    ("like",
     f"evidence: liked: {TITLE}; final state not liked",
     "", False),
    ("dislike",
     f"evidence: disliked: {TITLE}; final state not "
     "disliked", "", False),
])
def test_executor_media5_claims(target, text, step, ok):
    assert verify(target, text, step) is ok, text


# --------------------------- playback honesty: walls beside playing
@pytest.mark.parametrize("tail", [
    "muted", "volume 0%", "network stalled",
    "connection lost, reconnecting", "loading...",
    "paused for ad", "ad break", "premium required",
    "only available with premium", "subscribe to watch",
    "rent to watch", "this video is unavailable",
    "video removed by uploader", "playback ended",
    "end of playlist",
])
def test_search_play_rejects_wall_beside_playing(tail):
    text = (f"evidence: playback playing: {TITLE} by "
            f"{ARTIST}; {tail}")
    assert verify("spotify_search_play", text,
                  f"{TITLE} by {ARTIST}") is False, tail
    assert verify("play", text) is False, tail


def test_search_play_paused_is_not_playing():
    text = (f"evidence: playback paused: {TITLE} by "
            f"{ARTIST}")
    assert verify("spotify_search_play", text,
                  f"{TITLE} by {ARTIST}") is False


def test_next_muted_still_next_but_end_of_queue_is_not():
    # Mute is unchanged state for a skip; the end of the
    # queue is the skip failing.
    assert verify(
        "next",
        f"evidence: playback playing: {NEXT} by Theo "
        "Marlin; muted") is True
    assert verify(
        "next",
        f"evidence: playback playing: {TITLE} by {ARTIST}; "
        "end of queue; no next track") is False
    assert verify(
        "previous",
        f"evidence: playback playing: {TITLE} by {ARTIST}; "
        "start of playlist; no previous track") is False


def test_wall_words_in_title_are_identity_not_walls():
    # A song actually called "Premium Required" playing
    # cleanly is playing; only the settled tail is a wall.
    assert verify(
        "spotify_search_play",
        "evidence: playback playing: Premium Required by "
        "Nadia Fern; position advancing",
        "Premium Required by Nadia Fern") is True


# ------------------------------------------- exact seek / volume figures
@pytest.mark.parametrize("target,text,step,ok", [
    ("seek_to",
     "evidence: playback playing: X by Y; position 90s "
     "(seek_to 90s)", "90", True),
    ("seek_to",
     "evidence: playback playing: X by Y; position 900s "
     "(seek_to 90s)", "90", False),
    ("seek_to",
     "evidence: playback playing: X by Y; position 214s "
     "(seek_to 300s, clamped to 214s)", "300", True),
    ("seek_forward",
     "evidence: playback playing: X by Y; position 130s "
     "(seek_forward 30s)", "30", True),
    ("seek_forward",
     "evidence: playback playing: X by Y; position 130s "
     "(seek_forward 10s)", "30", False),
    ("seek_back",
     "evidence: playback playing: X by Y; position 0s "
     "(seek_back 30s, clamped to 0s)", "30", True),
])
def test_executor_seek_figures_exact(target, text, step, ok):
    assert verify(target, text, step) is ok, text


@pytest.mark.parametrize("target,text,step,ok", [
    ("set", "evidence: volume 40%", "40", True),
    ("set", "evidence: read-back volume 40%; volume 70%",
     "40", False),
    ("set", "evidence: volume 70%; read-back volume 40%",
     "40", True),
    ("set", "evidence: volume 40%; muted", "40", False),
    ("set", "evidence: volume 0%; muted", "0", True),
    ("unmute", "evidence: unmuted; volume 40%", "", True),
    ("unmute", "evidence: unmuted; volume 0%", "", False),
    ("mute", "evidence: muted; volume 40%", "", True),
])
def test_executor_volume_settled_exact(target, text, step, ok):
    assert verify(target, text, step,
                  action="volume") is ok, text


def test_seek_to_zero_reaches_backend():
    from friday.windows.real_backends import PycawAudioBackend
    backend = object.__new__(PycawAudioBackend)
    backend._sleep = lambda seconds: None
    backend._media_poll_s = 0
    landed = m(pos=0.0)
    backend._refresh_media = lambda session: landed
    targets = []

    class Session:
        async def try_change_playback_position_async(
                self, delta):
            targets.append(delta.total_seconds())
            return True

    out = backend._media_seek(Session(), "seek_to", "0", m())
    assert targets == [0.0]
    assert "position 0s" in out


# ------------------------------------------------------ candidate rows
def test_badge_rows_never_outrank_exact_round5():
    parse = DesktopSurface._candidate_parse
    query = f"{TITLE} by {ARTIST}"
    exact = parse(f"{TITLE} {ARTIST} North Pier 3:34",
                  "ListItem", query)[0]
    for row in (
            f"{TITLE} {ARTIST} Premium 3:34",
            f"{TITLE} {ARTIST} Unavailable 3:34",
            f"{TITLE} {ARTIST} Explicit 3:34",
            f"{TITLE} {ARTIST} Watch later 3:34",
            f"{TITLE} {ARTIST} Rent 3:34"):
        score = parse(row, "ListItem", query)[0]
        assert 0 < score < exact, row
    for btn in (f"Remove from queue {TITLE} {ARTIST}",
                f"Skip intro {TITLE} {ARTIST}",
                f"Watch later {TITLE} {ARTIST}",
                f"Fullscreen {TITLE} {ARTIST}",
                f"Quality {TITLE} {ARTIST}",
                f"Audio track {TITLE} {ARTIST}"):
        assert parse(btn, "Button", query)[0] == 0, btn


# ------------------------------------------------------------- dialogs
def _dialog(title, texts, buttons, goal="play the video"):
    return classify_dialog(
        DialogSnapshot(title=title, texts=texts,
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize("title,texts,buttons,kind", [
    ("Premium required",
     ["This track is only available with Premium"],
     ["Upgrade", "Cancel"], "paywall"),
    ("Subscribe", ["Subscribe to watch this episode"],
     ["Subscribe", "Not now"], "paywall"),
    ("Rent", ["Rent to watch this movie"],
     ["Rent", "Cancel"], "paywall"),
    ("Video unavailable",
     ["This video has been removed by the uploader"],
     ["OK"], "content_unavailable"),
    ("Video unavailable", ["This video is private"],
     ["OK"], "content_unavailable"),
    ("Playback error",
     ["Network error. Check your connection"],
     ["Retry", "Cancel"], "network_offline"),
])
def test_wall_dialogs_are_named_human(title, texts, buttons,
                                      kind):
    decision = _dialog(title, texts, buttons)
    assert decision.kind == kind, title
    assert decision.action == "human", title
    assert decision.button == "", title


@pytest.mark.parametrize("title,texts,buttons,goal,button", [
    ("Audio track", ["Choose audio language"],
     ["Hindi", "Hindi (dubbed)", "English"],
     "set audio track to Hindi", "hindi"),
    ("Quality", ["Choose quality"],
     ["1080p", "720p", "Auto"],
     "set quality to 1080p", "1080p"),
    ("Sleep timer", ["Stop playback after"],
     ["15 minutes", "30 minutes", "Off"],
     "sleep timer 30 minutes", "30 minutes"),
])
def test_picker_dialogs_click_exact_named_choice(
        title, texts, buttons, goal, button):
    decision = _dialog(title, texts, buttons, goal=goal)
    assert decision.action == "click", title
    assert decision.button == button, title


@pytest.mark.parametrize("title,texts,buttons,goal", [
    ("Audio track", ["Choose audio language"],
     ["Hindi (dubbed)", "English"],
     "set audio track to Hindi"),
    ("Quality", ["Choose quality"],
     ["1080p Premium", "720p"], "set quality to 1080p"),
    ("Sleep timer", ["Stop playback after"],
     ["15 minutes", "Off"], "sleep timer 30 minutes"),
])
def test_picker_dialog_neighbour_is_human(
        title, texts, buttons, goal):
    decision = _dialog(title, texts, buttons, goal=goal)
    assert decision.action == "human", title
    assert decision.button == "", title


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


def _selected(name, selected):
    el = FakeElement(name, "Button", selected=selected)
    el.iface_selection_item = SimpleNamespace(
        CurrentIsSelected=selected)
    return el


def test_surface_queue_remove_clear_move_top_exact():
    status = FakeElement("", "Text")
    btn = FakeElement(
        f"Remove from queue: {TITLE} by {ARTIST}", "Button")
    btn._on_click = lambda: setattr(
        status.element_info, "name",
        f"Removed from queue: {TITLE} by {ARTIST}")
    surface, clicked, _w = _state_surface([btn, status])
    out = surface.media_control(
        "queue_remove", f"{TITLE} by {ARTIST}")
    assert "removed from queue" in out.lower()
    assert len(clicked) == 1
    # Neighbour-only control is never clicked.
    other = FakeElement(
        f"Remove from queue: {NEXT} by Theo Marlin", "Button")
    surface, clicked, _w = _state_surface([other])
    with pytest.raises(SurfaceUnavailable):
        surface.media_control(
            "queue_remove", f"{TITLE} by {ARTIST}")
    assert clicked == []
    # Clear: click, then empty read-back.
    status = FakeElement(
        f"Queue: {NEXT} by Theo Marlin", "Text")
    clear = FakeElement("Clear queue", "Button")
    clear._on_click = lambda: setattr(
        status.element_info, "name",
        "Queue cleared; queue empty")
    surface, clicked, _w = _state_surface([clear, status])
    out = surface.media_control("queue_clear")
    assert "queue empty" in out.lower()
    assert len(clicked) == 1
    # Move to top: order read-back, exact first item.
    status = FakeElement(
        f"Queue order: {NEXT} by Theo Marlin | "
        f"{TITLE} by {ARTIST}", "Text")
    move = FakeElement(
        f"Move to top of queue: {TITLE} by {ARTIST}",
        "Button")
    move._on_click = lambda: setattr(
        status.element_info, "name",
        f"Queue order: {TITLE} by {ARTIST} | "
        f"{NEXT} by Theo Marlin")
    surface, clicked, _w = _state_surface([move, status])
    out = surface.media_control(
        "queue_move_top", f"{TITLE} by {ARTIST}")
    assert out.lower().index(TITLE.lower()) < \
        out.lower().index(NEXT.lower())
    assert len(clicked) == 1


def test_surface_audio_track_and_quality_exact_option():
    options = []
    for lang in ("Hindi", "Hindi (dubbed)", "English"):
        el = _selected(lang, lang == "English")

        def pick(el=el):
            for other in options:
                other.selected = other is el
                other.iface_selection_item.CurrentIsSelected = \
                    other is el

        el._on_click = pick
        options.append(el)
    surface, clicked, _w = _state_surface(options)
    out = surface.media_control("audio_track", "Hindi")
    assert "audio track: Hindi" in out
    assert [c.element_info.name for c in clicked] == ["Hindi"]
    # Quality neighbour (premium rung) never clicked.
    surface, clicked, _w = _state_surface(
        [_selected("1080p Premium", False),
         _selected("720p", True)])
    with pytest.raises(SurfaceUnavailable):
        surface.media_control("quality_set", "1080p")
    assert clicked == []


def test_surface_seek_percent_exact_and_live_refused():
    class SeekAudio(FakeAudio):
        def media(self, action, prefer_app="", text=""):
            self.actions.append((action, text))
            if action == "seek_to":
                self.media_state.position_s = float(text)
            return "evidence: seek"

    audio = SeekAudio(m(pos=5.0, dur=214.0))
    surface, _c, _w = _state_surface([], audio=audio)
    out = surface.media_control("seek_percent", "50")
    assert "seek_percent 50%" in out
    assert "107" in out
    assert audio.actions == [("seek_to", "107")]
    # No duration (live): percent of what? Refuse, no seek.
    audio = SeekAudio(m(pos=5.0, dur=0.0))
    surface, _c, _w = _state_surface([], audio=audio)
    with pytest.raises(SurfaceUnavailable):
        surface.media_control("seek_percent", "50")
    assert audio.actions == []


def test_surface_skip_segment_watch_later_sleep_timer():
    status = FakeElement("", "Text")
    skip = FakeElement("Skip intro", "Button")
    skip._on_click = lambda: setattr(
        status.element_info, "name", "Skipped intro")
    surface, clicked, _w = _state_surface([skip, status])
    out = surface.media_control("skip_segment", "intro")
    assert "skipped intro" in out.lower()
    assert len(clicked) == 1
    # A recap skip is not an intro skip.
    surface, clicked, _w = _state_surface(
        [FakeElement("Skip recap", "Button")])
    with pytest.raises(SurfaceUnavailable):
        surface.media_control("skip_segment", "intro")
    assert clicked == []
    # Watch later duplicate: already saved, not added again.
    surface, clicked, _w = _state_surface([FakeElement(
        f"Already in watch later: {TITLE} by {ARTIST}; "
        "duplicate not added", "Text")])
    out = surface.media_control(
        "watch_later_add", f"{TITLE} by {ARTIST}")
    assert "watch later" in out.lower()
    assert clicked == []
    # Sleep timer exact option; 15 is not 30.
    options = []
    for label in ("15 minutes", "30 minutes", "Off"):
        el = _selected(label, label == "Off")

        def pick(el=el):
            for other in options:
                other.selected = other is el
                other.iface_selection_item.CurrentIsSelected = \
                    other is el

        el._on_click = pick
        options.append(el)
    surface, clicked, _w = _state_surface(options)
    out = surface.media_control("sleep_timer", "30")
    assert "sleep timer: 30 minutes" in out
    assert [c.element_info.name for c in clicked] == [
        "30 minutes"]


def test_surface_episode_next_previous_and_to_exact():
    audio = FakeAudio(m("Harbour Lights S01E09", "Some Show",
                        dur=2700.0))
    btn = FakeElement("Next episode", "Button")
    btn._on_click = lambda: setattr(
        audio, "media_state",
        m("Harbour Lights S01E10", "Some Show", dur=2700.0))
    surface, clicked, _w = _state_surface([btn], audio=audio)
    out = surface.media_control("episode_next")
    assert "S01E10" in out and "S01E09" in out
    assert len(clicked) == 1
    # Generic Next skips the item, never the episode step.
    surface, clicked, _w = _state_surface(
        [FakeElement("Next", "Button")], audio=audio)
    with pytest.raises(SurfaceUnavailable):
        surface.media_control("episode_next")
    assert clicked == []
    # Episode-to exact row; S02E30 is a neighbour.
    rows = []
    for code in ("S02E03", "S02E30"):
        el = FakeElement(f"Harbour Lights {code}", "ListItem")

        def pick(code=code):
            audio.media_state = m(
                f"Harbour Lights {code}", "Some Show",
                dur=2700.0)

        el._on_click = pick
        rows.append(el)
    surface, clicked, _w = _state_surface(rows, audio=audio)
    out = surface.media_control(
        "episode_to", "S02E03|Harbour Lights")
    assert "S02E03" in out
    assert [c.element_info.name for c in clicked] == [
        "Harbour Lights S02E03"]


def test_surface_fullscreen_toggle_readback():
    btn = FakeElement("Fullscreen", "Button")
    btn.iface_toggle = SimpleNamespace(CurrentToggleState=0)
    btn._on_click = lambda: setattr(
        btn.iface_toggle, "CurrentToggleState", 1)
    surface, clicked, _w = _state_surface([btn])
    out = surface.media_control("fullscreen_on")
    assert "fullscreen on" in out
    assert len(clicked) == 1
    surface.media_control("fullscreen_on")
    assert len(clicked) == 1
