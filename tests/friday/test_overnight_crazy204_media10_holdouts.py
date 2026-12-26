"""Overnight crazy204 media round 10 holdouts.

Probed at 4b81b0ea with unseen titles/devices: Devanagari
subtitle/shuffle states, queue-me daal, named download
without "offline", lyrics chhupa, quality-ko/pe, speed
tez/dheere, repeat ek-hi/saare, dubbed-audio language,
Hindi episode ordinals, sleep baad/ghanta/Devanagari,
song-called and version-of identity swallowed into the
search, instead-of swallowed into the artist, cast
pe/par swallowed into the artist, wahi-gaana replay,
awaz puri, and aur-compounds planning nothing or a fake
song ("volume 60 kar do aur gaana baja do").  Reported
usne kaha/bola, aai bollya and mitra bolala became fake
tracks/queue items.  Executor: named play claimed a
remix, a wrong artist and a trailer; search-play claimed
trailer/preview; speed claimed while buffering; pause
claimed beside an ad playing.  Dialogs: autoplay up-next,
rent-price, PIN and HD-data prompts blind-cancelled;
continue-watching, sleep-timer minutes, cast disconnect
and profile picker unnamed or unclicked.  Conditional/
reported/past/negated and bare-title stay inert; exact
identity and settled read-back everywhere.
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
RESTART = [("media", "seek_back", "3600"),
           ("media", "play", "")]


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
    # Devanagari subtitle/shuffle states.
    ("सबटाइटल चालू करो", [("media", "subtitles_on", "")]),
    ("सबटाइटल बंद करो", [("media", "subtitles_off", "")]),
    ("शफल चालू करो", [("media", "shuffle_on", "")]),
    ("शफल बंद कर", [("media", "shuffle_off", "")]),
    # Queue-me daal identity / current item.
    (f"queue me {Q} daal do",
     [("media", "queue_add", Q)]),
    (f"{Q} ko queue me daal do",
     [("media", "queue_add", Q)]),
    (f"{Q} queue me add kar do",
     [("media", "queue_add", Q)]),
    ("queue me ye gaana daal do",
     [("media", "queue_add", "")]),
    # Named download, no "offline" word needed.
    (f"download {Q}", [("media", "download", Q)]),
    (f"{Q} download karo", [("media", "download", Q)]),
    (f"{Q} download kar do", [("media", "download", Q)]),
    # Lyrics/quality/speed/repeat/dubbed states.
    ("lyrics chhupa do", [("media", "lyrics_hide", "")]),
    ("quality ko 1080p kar do",
     [("media", "quality_set", "1080p")]),
    ("quality 1080p pe kar do",
     [("media", "quality_set", "1080p")]),
    ("speed tez kar do", [("media", "speed_up", "")]),
    ("speed dheere kar do", [("media", "speed_down", "")]),
    ("playback speed slow kar do",
     [("media", "speed_down", "")]),
    ("ek hi gaana repeat kar do",
     [("media", "loop_one", "")]),
    ("repeat ek hi gaana karo",
     [("media", "loop_one", "")]),
    ("saare gaane repeat kar do",
     [("media", "loop_all", "")]),
    ("repeat saare karo", [("media", "loop_all", "")]),
    ("dubbed audio hindi kar do",
     [("media", "audio_track", "hindi")]),
    ("audio dubbed hindi me kar do",
     [("media", "audio_track", "hindi")]),
    ("subtitles angrezi me kar do",
     [("media", "subtitles_language", "English")]),
    # Hindi episode ordinals.
    ("season 2 ka teesra episode chalao",
     [("media", "episode_to", "S02E03")]),
    ("dusre season ka pehla episode chalao",
     [("media", "episode_to", "S02E01")]),
    ("season dusra episode teesra chalao",
     [("media", "episode_to", "S02E03")]),
    ("dusra episode chalao",
     [("media", "episode_to", "E02")]),
    # Sleep baad / ghanta / Devanagari.
    ("30 minute baad band karo",
     [("media", "sleep_timer", "30")]),
    ("30 minute baad band kar do",
     [("media", "sleep_timer", "30")]),
    ("aadha ghanta baad band kar do",
     [("media", "sleep_timer", "30")]),
    ("ek ghante baad band kar do",
     [("media", "sleep_timer", "60")]),
    ("तीस मिनिट बाद बंद कर दो",
     [("media", "sleep_timer", "30")]),
    ("30 मिनिटांनी बंद कर",
     [("media", "sleep_timer", "30")]),
    # Song-called / explicit-song / version-of identity.
    (f"play the song called {Q}", PLAY),
    (f"play the song {Q}", PLAY),
    (f"gaana {Q} baja do", PLAY),
    (f"{TITLE} wala gaana baja do",
     [("open", "spotify", ""),
      ("media", "spotify_search_play", TITLE)]),
    (f"play the acoustic version of {Q}",
     [("open", "spotify", ""),
      ("media", "spotify_search_play",
       f"{TITLE} acoustic version by {ARTIST}")]),
    (f"play the live version of {Q}",
     [("open", "spotify", ""),
      ("media", "spotify_search_play",
       f"{TITLE} live version by {ARTIST}")]),
    # Instead-of: the named replacement, never the artist.
    (f"play {NEXT} by {ARTIST} instead of {Q}",
     [("open", "spotify", ""),
      ("media", "spotify_search_play",
       f"{NEXT} by {ARTIST}")]),
    # Cast pe/par: device is its own step.
    (f"{Q} Living Room Speaker pe chalao",
     PLAY + [("media", "cast_to", "Living Room Speaker")]),
    (f"{Q} ko Living Room Speaker par bajao",
     PLAY + [("media", "cast_to", "Living Room Speaker")]),
    # Replay / full volume.
    ("wahi gaana phir baja do", RESTART),
    ("yehi gaana dobara baja do", RESTART),
    ("awaz puri kar do", [("volume", "set", "100")]),
    # Aur-compounds: both halves, in order, no fake song.
    (f"{Q} baja do aur volume 60 kar do",
     PLAY + [("volume", "set", "60")]),
    ("gaana baja do aur volume 60 kar do",
     [("media", "play", ""), ("volume", "set", "60")]),
    ("pause kar do aur volume kam kar do",
     [("media", "pause", ""), ("volume", "down", "10")]),
    ("volume 60 kar do aur gaana baja do",
     [("volume", "set", "60"), ("media", "play", "")]),
    ("shuffle on kar do aur gaana baja do",
     [("media", "shuffle_on", ""), ("media", "play", "")]),
    (f"{Q} queue me daal do aur shuffle on kar do",
     [("media", "queue_add", Q),
      ("media", "shuffle_on", "")]),
])
def test_media10_commands_plan(command, steps):
    assert plan_steps(command) == steps, command


@pytest.mark.parametrize("command", [
    # Reported speech is never a title/queue item.
    "usne kaha gaana bajao",
    "usne bola gaana bajao",
    "usne kaha ki gaana bajao",
    "aai bollya gaana lav",
    "mitra bolala queue madhe tak",
    "त्याने सांगितलं गाणं लाव",
    # Conditional / past / hypothetical stay inert.
    "agar ad aaye to skip karna",
    "gaana khatam ho to agla laga dena",
    "jab video khatam ho jaye tab pause karna",
    "kal maine ye gaana suna tha",
    "shayad gaana baja du",
    # Negation scope: negated main action, exception tail.
    "volume mat badhao",
    "gaana mat bajao",
    "pause mat karo",
    "shuffle on mat karo",
    f"play {Q} not the live version",
    f"{TITLE} nahi {NEXT} bajao",
    # Bare title / unnamed identity stays unplanned.
    f"play {TITLE}",
    f"{TITLE} chalao",
    "playlist me add kar do",
    "speed tez mat karo",
    "0 minute baad band kar do",
    "dusra episode mat chalao",
    # Contradictory aur-compound plans nothing.
    "gaana pause kar do aur play kar do",
])
def test_inert_media10_commands_do_not_plan(command):
    steps = plan_steps(command)
    assert not steps or all(
        s[0] not in ("media", "volume") for s in steps), \
        (command, steps)


# ------------------------------------------------------------ executor
@pytest.mark.parametrize("target,text,step,ok", [
    # Named play: exact recording, never remix/neighbour.
    ("play", f"evidence: playback playing: {Q}", Q, True),
    ("play",
     f"evidence: playback playing: {TITLE} (remix) by "
     f"{ARTIST}", Q, False),
    ("play",
     f"evidence: playback playing: {TITLE} by Someone Else",
     Q, False),
    ("play",
     f"evidence: playback playing: {NEXT} by {ARTIST}",
     TITLE, False),
    ("play", f"evidence: playback playing: {Q}", TITLE,
     True),
    # Trailer/preview is not the item, either vocabulary.
    ("play", f"evidence: trailer playing: {Q}", Q, False),
    ("play", f"evidence: preview playing: {Q}", Q, False),
    ("spotify_search_play",
     f"evidence: trailer playing: {Q}", Q, False),
    ("spotify_search_play",
     f"evidence: preview playing: {Q}", Q, False),
    ("spotify_search_play",
     f"evidence: playback playing: {Q}; "
     f"trailer playing: {NEXT}", Q, False),
    ("spotify_search_play",
     f"evidence: playback playing: {Q}", Q, True),
    # Speed is not settled while buffering.
    ("set_speed",
     "evidence: playback speed 1.5x; buffering", "1.5",
     False),
    ("set_speed",
     "evidence: playback speed 1.5x; buffering finished",
     "1.5", True),
    ("set_speed", "evidence: playback speed 1.5x", "1.5",
     True),
    # Pause beside an ad playing is not a settled pause.
    ("pause",
     f"evidence: playback paused: {TITLE}; ad playing",
     TITLE, False),
    ("pause",
     f"evidence: playback paused: {TITLE}; sponsored",
     TITLE, False),
    ("pause", f"evidence: playback paused: {TITLE}",
     TITLE, True),
])
def test_executor_media10_claims(target, text, step, ok):
    assert verify(target, text, step) is ok, text


# ------------------------------------------------------------- dialogs
def _dialog(title, texts, buttons, goal="play the video"):
    return classify_dialog(
        DialogSnapshot(title=title, texts=texts,
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize(
    "title,texts,buttons,goal,kind,action,button", [
        ("Up next", ["Up next in 5 seconds", NEXT],
         ["Play now", "Cancel"], f"play {TITLE}",
         "autoplay_next", "human", ""),
        ("Up next", ["Up next in 5 seconds", NEXT],
         ["Play now", "Cancel"], "play next episode",
         "autoplay_next", "click", "play now"),
        ("Up next", ["Up next in 5 seconds", NEXT],
         ["Play now", "Cancel"], "agla episode chalao",
         "autoplay_next", "click", "play now"),
        ("Rent", ["Rent this movie for Rs 149"],
         ["Rent", "Cancel"], f"play {TITLE}",
         "paywall", "human", ""),
        ("PIN", ["Enter PIN to continue"],
         ["OK", "Cancel"], "play the video",
         "pin_entry", "human", ""),
        ("Data", ["Watch in HD? This uses more data"],
         ["Watch in HD", "Cancel"], "play the video",
         "confirmation", "human", ""),
        ("Data", ["Watch in HD? This uses more data"],
         ["Watch in HD", "Cancel"], "quality 1080p kar do",
         "confirmation", "click", "watch in hd"),
        ("Continue watching", ["Continue watching?"],
         ["Resume", "Start over"], "resume the video",
         "resume_prompt", "click", "resume"),
        ("Continue watching", ["Continue watching?"],
         ["Resume", "Start over"], "play the video",
         "resume_prompt", "human", ""),
        ("Continue watching", ["Continue watching?"],
         ["Resume", "Start over"], "start over",
         "resume_prompt", "click", "start over"),
        ("Sleep timer", ["Sleep timer"],
         ["15 min", "30 min", "60 min", "Off"],
         "sleep timer 30 minute laga do",
         "sleep_timer_picker", "click", "30 min"),
        ("Sleep timer", ["Sleep timer"],
         ["15 minutes", "30 minutes", "Off"],
         "sleep timer 30 min laga do",
         "sleep_timer_picker", "click", "30 minutes"),
        ("Cast", ["Casting to Living Room Speaker"],
         ["Disconnect", "Cancel"], "cast band kar do",
         "cast_picker", "click", "disconnect"),
        ("Cast", ["Casting to Living Room Speaker"],
         ["Disconnect", "Cancel"], "play the video",
         "cast_picker", "human", ""),
        ("Who's watching", ["Who's watching?"],
         ["Shreesh", "Kids", "Guest"], "play the video",
         "profile_picker", "human", ""),
    ])
def test_media10_dialogs(title, texts, buttons, goal, kind,
                         action, button):
    decision = _dialog(title, texts, buttons, goal=goal)
    assert decision.kind == kind, title
    assert decision.action == action, title
    assert decision.button == button, title
