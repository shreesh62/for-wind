"""Overnight crazy240 media round 12 holdouts.

Probed at f53a6c02 with unseen titles/devices: bare
rok-do/thamb transport, chalu-thev/vajvat-raha keep
playing, he-gaana skip, word-number/second seek,
jahirat/skip-the-ad, mute-awaz order, awaz purna/ardha,
speed dedh/sawa/bare-decimal/slow-motion, quality
highest/lowest/auto and bare-number var-chalav,
subtitles kadhun-tak and language-first chalu, bol /
Devanagari lyrics hide, queue madhe-add identity,
Favourites/liked-songs madhe tak, shuffle/repeat
kadhun-tak and ekach/sarva loop, queue kay ahe,
season-only and cardinal/Devanagari episodes, named
cast var-tak / cast-kar-var, current-item download /
offline save, word-number sleep timers, like kadhun
tak, watch-later kadhun tak, fullscreen madhe-tak /
baher, artist-chi-gaani, album identity, slowed/sped
suffix-prefix versions, Marathi possessive identity
and phir/mag compounds.  Deferred udya/parva and
jevha/jar conditional frames became fake songs.
Executor: now-playing identity skipped the version
check, queue-is-empty / next-in-queue, shuffle
is-on/enabled, repeat-colon-one, speed-colon figure,
quality set-to / playing-in, subtitles are-on/off,
connected/disconnected cast, downloaded suffix,
sleep cancelled, bare fullscreen and watch-later
without a colon.  Dialogs: quality/speed pickers
ignored dedh/720 goals, clear-queue blind-cancelled,
cast stop-casting and jahirat skip never clicked.
"""
from __future__ import annotations

import pytest

from friday.human.desktop_routines import match_desktop_command
from friday.human.dialogs import DialogSnapshot, classify_dialog
from friday.human.executor import HumanOperator
from friday.human.routines import RoutineStep
from friday.human.surfaces import Observation

OBS = Observation("desktop", "", "", (), "")
TITLE = "Velvet Harbor"
ARTIST = "Mira Quinn"
NEXT = "Paper Lanterns"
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
    # Transport paraphrases EN/HI/MR/Devanagari.
    ("rok do", [("media", "pause", "")]),
    ("thamb", [("media", "pause", "")]),
    ("thamba", [("media", "pause", "")]),
    ("थांबा", [("media", "pause", "")]),
    ("chalu thev", [("media", "play", "")]),
    ("vajvat raha", [("media", "play", "")]),
    ("वाजवत रहा", [("media", "play", "")]),
    ("he gaana skip kar", [("media", "next", "")]),
    ("mage wala gaana lav", [("media", "previous", "")]),
    ("das second mage ghe", [("media", "seek_back", "10")]),
    ("10 sec peeche karo", [("media", "seek_back", "10")]),
    ("30 सेकंड पुढे", [("media", "seek_forward", "30")]),
    ("teen minute mage", [("media", "seek_back", "180")]),
    ("paach minute pudhe ja",
     [("media", "seek_forward", "300")]),
    ("अर्धा मिनिट पुढे", [("media", "seek_forward", "30")]),
    ("jahirat skip kar", [("media", "skip_ad", "")]),
    ("skip the ad", [("media", "skip_ad", "")]),
    # Volume order / full / half / ekdum.
    ("mute kar do awaz", [("volume", "mute", "")]),
    ("mute awaz", [("volume", "mute", "")]),
    ("awaz purna kar", [("volume", "set", "100")]),
    ("volume ardha kar do", [("volume", "set", "50")]),
    ("volume ekdum kam kar do", [("volume", "down", "10")]),
    # Speed fractions and manner words.
    ("speed dedh kar do", [("media", "set_speed", "1.5")]),
    ("speed sawa kar do", [("media", "set_speed", "1.25")]),
    ("speed 1.25 kar do", [("media", "set_speed", "1.25")]),
    ("1.5x var thev", [("media", "set_speed", "1.5")]),
    ("slow motion kar do", [("media", "set_speed", "0.5")]),
    ("speed normal kar do", [("media", "set_speed", "1")]),
    # Quality extremes / auto / bare number.
    ("quality highest kar do",
     [("media", "quality_set", "highest")]),
    ("quality lowest kar do",
     [("media", "quality_set", "lowest")]),
    ("auto quality kar do",
     [("media", "quality_set", "auto")]),
    ("1080 var chalav", [("media", "quality_set", "1080p")]),
    ("144p kar do", [("media", "quality_set", "144p")]),
    ("hd madhe chalav", [("media", "quality_set", "720p")]),
    # Subtitles / lyrics / audio language.
    ("subtitles kadhun tak",
     [("media", "subtitles_off", "")]),
    ("marathi subtitles chalu kar",
     [("media", "subtitles_language", "marathi")]),
    ("मराठी उपशीर्षके लाव",
     [("media", "subtitles_language", "marathi")]),
    ("english subtitles chalu kar",
     [("media", "subtitles_language", "english")]),
    ("bol chhupa do", [("media", "lyrics_hide", "")]),
    ("गाण्याचे शब्द लपव", [("media", "lyrics_hide", "")]),
    ("original audio thev",
     [("media", "audio_track", "original")]),
    # Queue / playlist / shuffle / repeat identity.
    ("queue madhe add kar", [("media", "queue_add", "")]),
    ("add he gaana to queue", [("media", "queue_add", "")]),
    ("he gaana queue madhe add kar",
     [("media", "queue_add", "")]),
    ("Favourites madhe tak he gaana",
     [("media", "playlist_add", "Favourites|")]),
    ("liked songs madhe tak", [("media", "like", "")]),
    ("shuffle kadhun tak", [("media", "shuffle_off", "")]),
    ("repeat kadhun tak", [("media", "loop_off", "")]),
    ("ekach gaana loop kar", [("media", "loop_one", "")]),
    ("he gaana loop kar do", [("media", "loop_one", "")]),
    ("sarva gaani repeat kar", [("media", "loop_all", "")]),
    ("queue kay ahe dakhav", [("media", "queue_show", "")]),
    # Episode: season-only starts it, cardinal words.
    ("dusra season lav",
     [("media", "episode_to", "S02E01")]),
    ("season 3 chalao", [("media", "episode_to", "S03E01")]),
    ("episode daha chalao", [("media", "episode_to", "E10")]),
    ("दहावा एपिसोड लाव", [("media", "episode_to", "E10")]),
    # Cast named device / current download / sleep words.
    ("Kitchen Speaker var tak",
     [("media", "cast_to", "Kitchen Speaker")]),
    ("cast kar Bedroom TV var",
     [("media", "cast_to", "Bedroom TV")]),
    ("he video Bedroom TV var chalav",
     [("media", "cast_to", "Bedroom TV")]),
    ("cast kadhun tak", [("media", "cast_stop", "")]),
    ("he gaana download kar do", [("media", "download", "")]),
    ("offline save kar do", [("media", "download", "")]),
    ("pandhra minute sleep timer",
     [("media", "sleep_timer", "15")]),
    ("sleep timer ardha taas",
     [("media", "sleep_timer", "30")]),
    ("don taas sleep timer", [("media", "sleep_timer", "120")]),
    ("45 minute sleep timer lav",
     [("media", "sleep_timer", "45")]),
    ("झोप टायमर बंद कर",
     [("media", "sleep_timer_off", "")]),
    # Like / watch-later removal, fullscreen in/out.
    ("like kadhun tak", [("media", "unlike", "")]),
    ("unlike kar do", [("media", "unlike", "")]),
    ("watch later kadhun tak",
     [("media", "watch_later_remove", "")]),
    ("full screen madhe tak",
     [("media", "fullscreen_on", "")]),
    ("fullscreen madhun baher ye",
     [("media", "fullscreen_off", "")]),
    # Artist songs / album / version / possessive identity.
    (f"{ARTIST} chi gaani lav",
     [("open", "spotify", ""),
      ("media", "spotify_search_play",
       f"songs by {ARTIST}")]),
    (f"{ARTIST} ke gaane bajao",
     [("open", "spotify", ""),
      ("media", "spotify_search_play",
       f"songs by {ARTIST}")]),
    (f"play {TITLE} album",
     [("open", "spotify", ""),
      ("media", "spotify_search_play", f"{TITLE} album")]),
    (f"play {Q} slowed",
     [("open", "spotify", ""),
      ("media", "spotify_search_play",
       f"{TITLE} slowed version by {ARTIST}")]),
    (f"play slowed {Q}",
     [("open", "spotify", ""),
      ("media", "spotify_search_play",
       f"{TITLE} slowed version by {ARTIST}")]),
    (f"{ARTIST} cha {TITLE} lav", PLAY),
    (f"{ARTIST} che {TITLE} vajav", PLAY),
    # Phir/mag compounds: both halves, in order.
    ("pause karo phir volume badhao",
     [("media", "pause", ""), ("volume", "up", "10")]),
    ("volume 60 kar mag gaana baja do",
     [("volume", "set", "60"), ("media", "play", "")]),
    ("subtitles on kar phir quality 720 kar",
     [("media", "subtitles_on", ""),
      ("media", "quality_set", "720p")]),
])
def test_media12_commands_plan(command, steps):
    assert plan_steps(command) == steps, command


@pytest.mark.parametrize("command", [
    # Deferred / conditional / desire is never a fake song.
    "udya gaana lav",
    "parva video chalav",
    "jevha vel milel tevha gaana lav",
    "jar mann zala tar gaana lav",
    "gaana lavaycha ahe",
    "mala gaana aikaycha ahe",
    # Reported speech, every lane.
    "to mhanala volume wadhaw",
    "ti mhanali pause kar",
    "baba mhanale tv band kar",
    # Negation scope.
    "volume wadhawu nako",
    "gaana lavu nako",
    "pause karu nako",
    "queue saaf karu nako",
    # Unnamed identity / invalid numbers plan nothing.
    "playlist madhe tak he gaana",
    "speaker var chalav",
    "tv var lav",
    "repeat on kar do",
    "quality 999p kar do",
    "speed 10x kar do",
    "volume 200 kar do",
    f"play {TITLE}",
])
def test_inert_media12_commands_do_not_plan(command):
    steps = plan_steps(command)
    assert not steps or all(
        s[0] not in ("media", "volume") for s in steps), \
        (command, steps)


# ------------------------------------------------------------ executor
@pytest.mark.parametrize("target,text,step,ok", [
    # Now-playing identity is judged like playback:
    # plain never satisfies a live/slowed ask, and a
    # neighbour artist is not the asked recording.
    ("play", f"evidence: now playing: {Q}",
     f"{TITLE} live version by {ARTIST}", False),
    ("play",
     f"evidence: now playing: {TITLE} (live) by {ARTIST}",
     f"{TITLE} live version by {ARTIST}", True),
    ("play", f"evidence: now playing: {NEXT} by {ARTIST}",
     Q, False),
    ("play", f"evidence: now playing: {Q}", Q, True),
    # Queue settled shapes.
    ("queue_clear", "evidence: queue is empty", "", True),
    ("queue_clear", "evidence: queue: 3 songs", "", False),
    ("queue_next",
     f"evidence: next in queue: {Q}", Q, True),
    ("queue_next",
     f"evidence: next in queue: {NEXT} by {ARTIST}",
     Q, False),
    # Shuffle / repeat state words.
    ("shuffle_on", "evidence: shuffle is on", "", True),
    ("shuffle_on", "evidence: shuffle enabled", "", True),
    ("shuffle_on", "evidence: shuffle is off", "", False),
    ("shuffle_off", "evidence: shuffle disabled", "", True),
    ("loop_one", "evidence: repeat: one", "", True),
    ("loop_all", "evidence: repeat: one", "", False),
    # Speed / quality figures without the x / colon form.
    ("set_speed", "evidence: speed: 1.5", "1.5", True),
    ("set_speed", "evidence: speed: 1.25", "1.5", False),
    ("quality_set", "evidence: quality set to 720p",
     "720p", True),
    ("quality_set", "evidence: playing in 720p",
     "720p", True),
    ("quality_set", "evidence: playing in 360p",
     "720p", False),
    ("quality_set",
     "evidence: quality options: 720p, 1080p",
     "720p", False),
    # Subtitles are-on/off, cast connect/disconnect.
    ("subtitles_on", "evidence: subtitles are on", "",
     True),
    ("subtitles_off", "evidence: subtitles are off", "",
     True),
    ("subtitles_on", "evidence: subtitles are off", "",
     False),
    ("cast_to", "evidence: connected to Bedroom TV",
     "Bedroom TV", True),
    ("cast_to", "evidence: connecting to Bedroom TV",
     "Bedroom TV", False),
    ("cast_stop",
     "evidence: disconnected from Bedroom TV", "", True),
    # Download suffix identity, sleep cancelled.
    ("download", f"evidence: {Q} downloaded", Q, True),
    ("download",
     f"evidence: {NEXT} by {ARTIST} downloaded", Q, False),
    ("sleep_timer_off",
     "evidence: sleep timer cancelled", "", True),
    ("sleep_timer_off",
     "evidence: sleep timer 30 minutes", "", False),
    # Bare fullscreen / watch-later without a colon.
    ("fullscreen_on", "evidence: fullscreen", "", True),
    ("fullscreen_off", "evidence: exited fullscreen", "",
     True),
    ("fullscreen_on", "evidence: exited fullscreen", "",
     False),
    ("watch_later_add", "evidence: added to watch later",
     "", True),
    ("watch_later_add", "evidence: saved to watch later",
     "", True),
])
def test_executor_media12_claims(target, text, step, ok):
    assert verify(target, text, step) is ok, text


# ------------------------------------------------------------- dialogs
def _dialog(title, texts, buttons, goal="play the video"):
    return classify_dialog(
        DialogSnapshot(title=title, texts=texts,
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize(
    "title,texts,buttons,goal,kind,action,button", [
        # Quality picker: bare-number and extreme goals.
        ("Quality", ["Video quality"],
         ["144p", "360p", "720p", "1080p", "Auto"],
         "quality 720 kar do",
         "quality_picker", "click", "720p"),
        ("Quality", ["Video quality"],
         ["144p", "360p", "720p", "1080p", "Auto"],
         "play the video", "quality_picker", "human", ""),
        ("Quality", ["Video quality"],
         ["Lowest", "Auto", "Highest"],
         "quality highest kar do",
         "quality_picker", "click", "highest"),
        # Speed picker: fraction-word goals bind exactly.
        ("Speed", ["Playback speed"],
         ["0.5x", "1x", "1.5x", "2x"],
         "speed dedh kar do",
         "speed_picker", "click", "1 5x"),
        ("Speed", ["Playback speed"],
         ["0.5x", "1x", "1.25x", "1.5x"],
         "speed sawa kar do",
         "speed_picker", "click", "1 25x"),
        ("Speed", ["Playback speed"],
         ["0.5x", "1x", "1.5x", "2x"],
         "play the video", "speed_picker", "human", ""),
        # Clear queue: clicked only when asked, never
        # blind-cancelled for a play goal.
        ("Queue", ["Clear queue?"], ["Clear", "Cancel"],
         "queue saaf kar do", "queue_clear", "click",
         "clear"),
        ("Queue", ["Clear queue?"], ["Clear", "Cancel"],
         "play the video", "queue_clear", "human", ""),
        # Cast picker stop-casting binds a stop goal.
        ("Cast", ["Cast to"],
         ["Bedroom TV", "Living Room Speaker",
          "Stop casting"],
         "cast band kar do", "cast_picker", "click",
         "stop casting"),
        ("Cast", ["Cast to"],
         ["Bedroom TV", "Living Room Speaker",
          "Stop casting"],
         "play the video", "cast_picker", "human", ""),
        # Jahirat skip binds the exact Skip ad button.
        ("Ad", ["Ad"], ["Skip ad", "Visit site"],
         "jahirat skip kar", "ad_skip", "click", "skip ad"),
        # Neighbours keep their lanes.
        ("Download", ["Download over mobile data?"],
         ["Download", "Cancel"], "download the episode",
         "confirmation", "human", ""),
        ("Playlist", ["Add to playlist"],
         ["Favourites", "Watch later", "New playlist"],
         "playlist madhe tak", "playlist_picker",
         "human", ""),
    ])
def test_media12_dialogs(title, texts, buttons, goal, kind,
                         action, button):
    decision = _dialog(title, texts, buttons, goal=goal)
    assert decision.kind == kind, title
    assert decision.action == action, title
    assert decision.button == button, title
