"""Overnight crazy186 media round 9 holdouts.

Probed at 5002f47b with unseen titles/devices: Marathi
thambav/thev/takke + Devanagari digits, queue/playlist/
library madhe tak, shuffle lav, lyrics lapav, captions
chalu misread as a language, subtitle X lav, sleep
nantar/taas/kadh, speed ardhi, seek pudhe/mage, mute
kadh, named pause/episode-next identity, Hindi ordinals,
play-on-device var chalav, premiere athvan, and reported
ti mhanali planning a fake title. Executor: premiere
waiting-room, pause neighbour, download storage-full,
unlike read-back, buffering/region/age/login/premium
walls beside playing. Dialogs: premiere starts-in, live
now/ended, buffering percent, queue/playlist/subtitle/
lyrics/repeat/shuffle pickers blind-cancelled or unknown.
Conditional/reported/past/negated-other stay inert;
exact identity and settled read-back everywhere.
"""
from __future__ import annotations

import pytest

from friday.human.desktop_routines import match_desktop_command
from friday.human.dialogs import DialogSnapshot, classify_dialog
from friday.human.executor import HumanOperator
from friday.human.routines import RoutineStep
from friday.human.surfaces import Observation

OBS = Observation("desktop", "", "", (), "")
TITLE = "Cobalt Meadow"
ARTIST = "Priya Solace"
NEXT = "Glass Orchard"
Q = f"{TITLE} by {ARTIST}"
PLAY = [("open", "spotify", ""),
        ("media", "spotify_search_play", Q)]


def plan_steps(command):
    plan = match_desktop_command(command)
    if plan is None:
        return None
    return [(s.action, s.target, s.text) for s in plan.steps]


def verify(target, text, step_text=""):
    step = RoutineStep("media", target, text=step_text)
    return HumanOperator._verify_os_action(
        step, OBS, OBS, text)[0]


# ------------------------------------------------------------- planner
@pytest.mark.parametrize("command,steps", [
    # Marathi transport / volume thev / Devanagari digits.
    ("gaana thambav", [("media", "pause", "")]),
    ("video thambav", [("media", "pause", "")]),
    ("gaana thambva", [("media", "pause", "")]),
    ("awaz 75 takke thev", [("volume", "set", "75")]),
    ("आवाज ४० टक्के कर", [("volume", "set", "40")]),
    ("mute kadh", [("volume", "unmute", "")]),
    # Queue / playlist / library madhe tak identity.
    (f"queue madhe {Q} tak",
     [("media", "queue_add", Q)]),
    (f"{Q} queue madhe tak",
     [("media", "queue_add", Q)]),
    ("queue madhe he gaana tak",
     [("media", "queue_add", "")]),
    ("he gaana Morning Mix playlist madhe tak",
     [("media", "playlist_add", "Morning Mix|")]),
    ("Morning Mix playlist madhe he gaana tak",
     [("media", "playlist_add", "Morning Mix|")]),
    ("he gaana save kar", [("media", "save_library", "")]),
    ("library madhe he gaana tak",
     [("media", "save_library", "")]),
    ("like kadh he gaana", [("media", "unlike", "")]),
    ("dislike kadh he gaana",
     [("media", "undislike", "")]),
    # Shuffle/lyrics/captions/subtitle states.
    ("shuffle lav", [("media", "shuffle_on", "")]),
    ("lyrics lapav", [("media", "lyrics_hide", "")]),
    ("captions chalu kar", [("media", "subtitles_on", "")]),
    ("subtitles chalu kar",
     [("media", "subtitles_on", "")]),
    ("subtitle Marathi lav",
     [("media", "subtitles_language", "Marathi")]),
    ("captions Hindi lav",
     [("media", "subtitles_language", "Hindi")]),
    # Sleep nantar / taas / kadh.
    ("45 minute nantar band kar",
     [("media", "sleep_timer", "45")]),
    ("45 minute nantar gaana band kar",
     [("media", "sleep_timer", "45")]),
    ("ek taas madhe band kar",
     [("media", "sleep_timer", "60")]),
    ("don taas madhe band kar",
     [("media", "sleep_timer", "120")]),
    ("sleep timer kadh",
     [("media", "sleep_timer_off", "")]),
    # Speed / seek pudhe-mage.
    ("speed ardhi kar", [("media", "set_speed", "0.5")]),
    ("30 second pudhe ja",
     [("media", "seek_forward", "30")]),
    ("30 second mage ja", [("media", "seek_back", "30")]),
    ("2 minute pudhe ja",
     [("media", "seek_forward", "120")]),
    ("pudhe 30 second ja",
     [("media", "seek_forward", "30")]),
    # Named pause / episode-next identity.
    (f"{TITLE} pause kar",
     [("media", "pause", TITLE)]),
    (f"pause {TITLE}", [("media", "pause", TITLE)]),
    (f"{TITLE} cha pudhcha episode lav",
     [("media", "episode_next", TITLE)]),
    ("season teen episode paach chalav",
     [("media", "episode_to", "S03E05")]),
    ("season ek episode don lav",
     [("media", "episode_to", "S01E02")]),
    # Play-on-device / cast-stop / premiere athvan.
    (f"{Q} Bedroom TV var chalav",
     PLAY + [("media", "cast_to", "Bedroom TV")]),
    ("Bedroom TV var cast band kar",
     [("media", "cast_stop", "")]),
    (f"{TITLE} premiere chi athvan kar",
     [("media", "premiere_notify", TITLE)]),
    (f"premiere chi athvan kar {TITLE}",
     [("media", "premiere_notify", TITLE)]),
])
def test_media9_commands_plan(command, steps):
    assert plan_steps(command) == steps, command


@pytest.mark.parametrize("command", [
    # Conditional: no deterministic now-action.
    "jar ad aala tar skip kar",
    "ad aala ki skip kar",
    "gaana sampalyavar pudhcha lav",
    "video sampala tar pause kar",
    "premiere suru zala ki chalav",
    # Reported / past / thinking: inert, never a title.
    "ti mhanali gaana lav",
    "aai mhanali gaana band kar",
    "tyane sangitla video chalav",
    "mitra mhanala queue madhe tak",
    "mi kal he gaana aikla",
    "mala vatata shuffle lavava",
    # Negated-other unnamed / exception identity.
    "he gaana nako te lav",
    f"{TITLE} nako {NEXT} lav",
    f"play {NEXT} not {Q}",
    "ad skip nako kar",
    # Ambiguous state / unnamed identity / questions.
    "repeat lav",
    "queue madhe kay ahe",
    "live stream chi athvan lav",
    "download kadh",
    f"download kadh {TITLE}",
    "awaz 150 takke thev",
    "0 minute nantar band kar",
    "0 second pudhe ja",
    "speed 9x kar",
    "tv var cast band kar",
])
def test_inert_media9_commands_do_not_plan(command):
    steps = plan_steps(command)
    assert not steps or all(
        s[0] not in ("media", "volume") for s in steps), \
        (command, steps)


# ------------------------------------------------------------ executor
@pytest.mark.parametrize("target,text,step,ok", [
    # Walls beside / instead of playing.
    ("play", f"evidence: playback playing: {Q}; "
     "premiere waiting room", "", False),
    ("play", f"evidence: playback playing: {Q}; "
     "buffering 25%", "", False),
    ("play", f"evidence: playback playing: {Q}; "
     "not available in your country", "", False),
    ("play", f"evidence: playback playing: {Q}; "
     "confirm your age to watch", "", False),
    ("play", f"evidence: playback playing: {Q}; "
     "sign in to watch this video", "", False),
    ("play", f"evidence: playback playing: {Q}; "
     "premium required", "", False),
    ("play", f"evidence: playback playing: {Q}; "
     "live now", "", True),
    # Pause identity: neighbour never claims.
    ("pause", f"evidence: playback paused: {TITLE}",
     TITLE, True),
    ("pause", f"evidence: playback paused: {NEXT}",
     TITLE, False),
    ("pause", "evidence: playback paused", TITLE, False),
    ("pause", "evidence: playback paused", "", True),
    # Next / episode: up-next and bare SxxExx prove nothing.
    ("next", f"evidence: up next: {NEXT}", "", False),
    ("episode_next", "evidence: episode: S02E04", "",
     False),
    ("episode_next",
     f"evidence: next episode playing: {TITLE}",
     TITLE, True),
    ("episode_next",
     f"evidence: next episode playing: {NEXT}",
     TITLE, False),
    # Queue/playlist exact identity.
    ("queue_add", f"evidence: added to queue: {Q}", Q,
     True),
    ("queue_add",
     f"evidence: added to queue: {TITLE} (live) by "
     f"{ARTIST}", Q, False),
    ("playlist_add",
     f"evidence: added to playlist Morning Mix: {TITLE}",
     f"Morning Mix|{TITLE}", True),
    ("playlist_add",
     f"evidence: added to playlist Morning Mix 2: {TITLE}",
     f"Morning Mix|{TITLE}", False),
    # Repeat/shuffle settled states.
    ("loop_off", "evidence: repeat off", "", True),
    ("loop_off",
     "evidence: repeat one off; repeat all on", "",
     False),
    ("shuffle_on",
     "evidence: shuffle on; repeat one on", "", True),
    # Cast/download identity and failure tails.
    ("cast_to", "evidence: casting to Bedroom TV; "
     "playback paused", "Bedroom TV", True),
    ("cast_to", "evidence: cast device selected: "
     "Bedroom TV", "Bedroom TV", False),
    ("download",
     f"evidence: downloaded for offline: {Q}; "
     "storage full", Q, False),
    ("download",
     f"evidence: downloaded for offline: {Q}", Q, True),
    # Speed/sleep exact values.
    ("set_speed", "evidence: playback speed 0.5x", "0.5",
     True),
    ("set_speed", "evidence: playback speed 0.50x",
     "0.5", True),
    ("set_speed", "evidence: speed 5x", "0.5", False),
    ("sleep_timer",
     "evidence: sleep timer set for 60 minutes", "60",
     True),
    ("sleep_timer",
     "evidence: sleep timer set for 6 minutes", "60",
     False),
    # Lyrics/subtitles/like/save settled states.
    ("lyrics_hide", "evidence: lyrics hidden", "", True),
    ("lyrics_hide", "evidence: lyrics showing", "",
     False),
    ("subtitles_on", "evidence: subtitles on: Hindi",
     "", True),
    ("unlike",
     f"evidence: removed from liked songs: {TITLE}",
     "", True),
    ("unlike", f"evidence: liked: {TITLE}", "", False),
    ("undislike",
     f"evidence: removed from disliked: {TITLE}", "",
     True),
    ("save_library",
     f"evidence: saved to library: {TITLE}", "", True),
])
def test_executor_media9_claims(target, text, step, ok):
    assert verify(target, text, step) is ok, text


# ------------------------------------------------------------- dialogs
def _dialog(title, texts, buttons, goal="play the video"):
    return classify_dialog(
        DialogSnapshot(title=title, texts=texts,
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize(
    "title,texts,buttons,goal,kind,action,button", [
        ("Premiere", ["Premiere starts in 2 hours"],
         ["Notify me", "Cancel"], f"play {TITLE}",
         "premiere", "human", ""),
        ("Premiere", ["Premiere starts in 2 hours"],
         ["Notify me", "Cancel"],
         "notify me for the premiere",
         "premiere", "click", "notify me"),
        ("Premiere", ["Premiere waiting room"],
         ["Notify me"], "play the video",
         "premiere", "human", ""),
        ("Live", ["Live now - 1.2K watching"],
         ["Watch live", "Cancel"], "play the video",
         "live_stream", "click", "watch live"),
        ("Live", ["Live now - 1.2K watching"],
         ["Watch live", "Cancel"], "pause the video",
         "live_stream", "human", ""),
        ("Live", ["Stream ended"],
         ["Watch replay", "Cancel"], "play the video",
         "live_ended", "human", ""),
        ("Live", ["Stream ended"],
         ["Watch replay", "Cancel"],
         "watch the replay",
         "live_ended", "click", "watch replay"),
        ("Buffering", ["Buffering... 25%"], ["Cancel"],
         "play the video", "loading", "ignore", ""),
        ("Buffering", ["Buffering"], ["Cancel"],
         "play the video", "loading", "ignore", ""),
        ("Ad", ["Ad 1 of 2 - Skip in 5"], ["Skip ad"],
         "skip ad", "ad_skip", "human", ""),
        ("Queue", ["Add to queue?"], ["Add", "Cancel"],
         f"add {TITLE} to queue",
         "queue_prompt", "click", "add"),
        ("Queue", ["Add to queue?"], ["Add", "Cancel"],
         "play the video", "queue_prompt", "human", ""),
        ("Playlist", ["Save to playlist"],
         ["Morning Mix", "Evening Mix"],
         "save to Morning Mix playlist",
         "playlist_picker", "click", "morning mix"),
        ("Playlist", ["Save to playlist"],
         ["Morning Mix", "Morning Mix 2"],
         "save to Morning Mix playlist",
         "playlist_picker", "click", "morning mix"),
        ("Playlist", ["Save to playlist"],
         ["Morning Mix", "Evening Mix"],
         "save to playlist",
         "playlist_picker", "human", ""),
        ("Subtitles", ["Subtitles"],
         ["English", "Hindi", "Off"],
         "subtitles Hindi me karo",
         "subtitle_picker", "click", "hindi"),
        ("Subtitles", ["Subtitles"],
         ["English", "Hindi", "Off"],
         "subtitles band karo",
         "subtitle_picker", "click", "off"),
        ("Lyrics", ["Lyrics language"],
         ["Hindi", "English"], "lyrics Hindi me dikhao",
         "lyrics_picker", "click", "hindi"),
        ("Lyrics", ["Lyrics language"],
         ["Hindi", "English"], "show lyrics",
         "lyrics_picker", "human", ""),
        ("Repeat", ["Repeat"], ["Off", "All", "One"],
         "repeat ekda", "repeat_picker", "click", "one"),
        ("Repeat", ["Repeat"], ["Off", "All", "One"],
         "repeat sagla", "repeat_picker", "click", "all"),
        ("Repeat", ["Repeat"], ["Off", "All", "One"],
         "repeat band karo",
         "repeat_picker", "click", "off"),
        ("Repeat", ["Repeat"], ["Off", "All", "One"],
         "repeat lav", "repeat_picker", "human", ""),
        ("Shuffle", ["Shuffle"], ["On", "Off"],
         "shuffle chalu kar",
         "shuffle_picker", "click", "on"),
        ("Shuffle", ["Shuffle"], ["On", "Off"],
         "shuffle band kar",
         "shuffle_picker", "click", "off"),
        ("Cast", ["Choose a device"],
         ["Bedroom TV", "Bedroom TV 2"],
         "cast to Bedroom TV",
         "cast_picker", "click", "bedroom tv"),
    ])
def test_media9_dialogs(title, texts, buttons, goal, kind,
                        action, button):
    decision = _dialog(title, texts, buttons, goal=goal)
    assert decision.kind == kind, title
    assert decision.action == action, title
    assert decision.button == button, title
