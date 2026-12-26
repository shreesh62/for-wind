"""Overnight crazy313 media round 16 holdouts.

Probed at 0bf504ca with unseen title/artist/device:
playback rok/band, gaane/sangeet objects, Devanagari
thambva, dabav transport for play/pause/next/previous/
pudhcha/magcha/agla/pichla and karun-tak tails, mute/
full karun-tak, sattavis/panchavan and minute+second
seek, pe-jao seek-to, Devanagari baara/sola seek,
takke volume steps, paune-teen/sava-don speed, speed
normal/samanya, playback-speed vadva/kami, feminine
ardhi, resolution pe-daal, ekdam-kami/sarvat-varchi/
khalchi quality, 4k madhe, auto karun-tak, angrezi
identity (planned as language "angrezi"), marathi-
captions band (planned as language "marathi band"),
subtitle on/off karun-tak, upashirshake, queue shevti-
add / add-karun-tak / rikami-karun-tak / saaf-karun-
taka / next-up / pudhe (fake "pudhe" queue identity),
cast <device> var, pip karun-tak/takun-thev, mini-
player chalu, purna-screen baher, chhoti-screen band,
sleep-timer thev / sava-taasane / band-karun-tak,
pachvya-season episode, pudhcha-episode dabav,
jahirat dabav, intro sodun-de, lav roots vajvaun-tak/
lavun-thev/chalva/vajav-na and aikav/sunao/chalao/
vajav prefixes, playlist add-kar twin, shuffle dabav/
band-thev, ekach-gaana repeat.  Executor: next-track
button and fullscreen button passed, seek amount and
seek-to position mismatches passed, quality changed-
to, ad-was-skipped, mini-player is-open/closed and
English-subtitles-are-on were unproven, bare speed
label passed.  Dialogs: 2.5/paune-teen speed, pannas/
sava-taas sleep, season-pach/pachvya episode, ekdam-
kami/4k quality goals unbound, sava-don clicked the
wrong 1.25x.  Accepted flags, not fought here: muted
autoplay, title-only named-play exact strictness,
multiword device split caveat, fullscreen-kara inert.
"""
from __future__ import annotations

import pytest

from friday.human.desktop_routines import match_desktop_command
from friday.human.dialogs import DialogSnapshot, classify_dialog
from friday.human.executor import HumanOperator
from friday.human.routines import RoutineStep
from friday.human.surfaces import Observation

OBS = Observation("desktop", "", "", (), "")
TITLE = "Paper Lantern"
ARTIST = "Mira Solace"
NEXT = "Silent Meadow"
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
    # Transport playback/objects/Devanagari/dabav/tails.
    ("playback rok do", [("media", "pause", "")]),
    ("playback band kar", [("media", "pause", "")]),
    ("gaane band kar", [("media", "pause", "")]),
    ("sangeet band kar", [("media", "pause", "")]),
    ("sangeet chalu kar", [("media", "play", "")]),
    ("व्हिडिओ थांबवा", [("media", "pause", "")]),
    ("play karun tak", [("media", "play", "")]),
    ("pause karun tak", [("media", "pause", "")]),
    ("next dabav", [("media", "next", "")]),
    ("previous dabav", [("media", "previous", "")]),
    ("pudhcha dabav", [("media", "next", "")]),
    ("magcha dabav", [("media", "previous", "")]),
    ("agla dabao", [("media", "next", "")]),
    ("pichla dabao", [("media", "previous", "")]),
    ("mute karun tak", [("volume", "mute", "")]),
    ("volume full karun tak", [("volume", "set", "100")]),
    # Seek word numbers, minute+second, pe-jao, Devanagari.
    ("sattavis second pudhe",
     [("media", "seek_forward", "27")]),
    ("panchavan second pudhe kar",
     [("media", "seek_forward", "55")]),
    ("1 minute 15 second pudhe",
     [("media", "seek_forward", "75")]),
    ("2:30 pe jao", [("media", "seek_to", "150")]),
    ("2 minute 30 second pe jao",
     [("media", "seek_to", "150")]),
    ("बारा सेकंद पुढे जा",
     [("media", "seek_forward", "12")]),
    ("सोळा सेकंद मागे जा",
     [("media", "seek_back", "16")]),
    # Volume takke steps.
    ("awaz pach takke vadva", [("volume", "up", "5")]),
    ("awaz daha takke kami kar",
     [("volume", "down", "10")]),
    # Speed paune/sava compounds, normal, manner, ardhi.
    ("speed paune teen pat kar",
     [("media", "set_speed", "2.75")]),
    ("speed sava don pat kar",
     [("media", "set_speed", "2.25")]),
    ("speed normal thev", [("media", "set_speed", "1")]),
    ("speed samanya kar", [("media", "set_speed", "1")]),
    ("playback speed vadva", [("media", "speed_up", "")]),
    ("playback speed kami kar",
     [("media", "speed_down", "")]),
    ("गती अर्धी कर", [("media", "set_speed", "0.5")]),
    # Quality resolution/extremes/4k/auto tails.
    ("resolution 720 pe daal",
     [("media", "quality_set", "720p")]),
    ("quality ekdam kami kar",
     [("media", "quality_set", "lowest")]),
    ("quality sarvat varchi thev",
     [("media", "quality_set", "highest")]),
    ("quality khalchi thev",
     [("media", "quality_set", "lowest")]),
    ("4k madhe tak", [("media", "quality_set", "2160p")]),
    ("quality auto karun tak",
     [("media", "quality_set", "auto")]),
    ("sarvat changlya quality madhe chalav",
     [("media", "quality_set", "highest")]),
    # Subtitles angrezi identity, band is off, tails.
    ("angrezi subtitles chalu kar",
     [("media", "subtitles_language", "english")]),
    ("marathi captions band kar",
     [("media", "subtitles_off", "")]),
    ("subtitles marathi band kar",
     [("media", "subtitles_off", "")]),
    ("subtitles off karun tak",
     [("media", "subtitles_off", "")]),
    ("subtitles on karun tak",
     [("media", "subtitles_on", "")]),
    ("upashirshake band kar",
     [("media", "subtitles_off", "")]),
    ("upashirshake dakhav", [("media", "subtitles_on", "")]),
    ("उपशीर्षके दाखव", [("media", "subtitles_on", "")]),
    # Queue position/add/clear/next-up shapes.
    ("queue madhe pudhe tak", [("media", "queue_next", "")]),
    ("queue chya shevti add kar",
     [("media", "queue_add", "")]),
    ("he queue madhe add karun tak",
     [("media", "queue_add", "")]),
    ("queue rikami karun tak",
     [("media", "queue_clear", "")]),
    ("queue saaf karun taka",
     [("media", "queue_clear", "")]),
    ("next up madhe tak", [("media", "queue_next", "")]),
    ("play next madhe tak", [("media", "queue_next", "")]),
    # Cast device-first, PiP/mini/fullscreen tails.
    ("cast living room tv var",
     [("media", "cast_to", "living room tv")]),
    ("pip chalu karun tak", [("media", "pip_on", "")]),
    ("pip madhe takun thev", [("media", "pip_on", "")]),
    ("mini player chalu kar",
     [("media", "miniplayer_on", "")]),
    ("purna screen madhun baher",
     [("media", "fullscreen_off", "")]),
    ("chhoti screen band kar", [("media", "pip_off", "")]),
    # Sleep thev / sava taasane / off tails.
    ("sleep timer pannas minute thev",
     [("media", "sleep_timer", "50")]),
    ("sava taasane band kar",
     [("media", "sleep_timer", "75")]),
    ("sleep timer band karun tak",
     [("media", "sleep_timer_off", "")]),
    ("sleep timer kadhun taka",
     [("media", "sleep_timer_off", "")]),
    # Episode/ad/segment shapes.
    ("pachvya season cha pahila episode lav",
     [("media", "episode_to", "S05E01")]),
    ("season pach episode sahaa lav",
     [("media", "episode_to", "S05E06")]),
    ("pudhcha episode dabav",
     [("media", "episode_next", "")]),
    ("jahirat dabav", [("media", "skip_ad", "")]),
    ("ad skip dabav", [("media", "skip_ad", "")]),
    ("intro sodun de", [("media", "skip_segment", "intro")]),
    # Lav-root variants and prefixes, exact identity.
    (f"{Q} vajvaun tak", PLAY),
    (f"{Q} lavun thev", PLAY),
    (f"{Q} chalva", PLAY),
    (f"{Q} vajav na", PLAY),
    (f"aikav {Q}", PLAY),
    (f"sunao {Q}", PLAY),
    (f"chalao {Q}", PLAY),
    (f"vajav {Q}", PLAY),
    # Named playlist add-kar twin stays exact.
    (f"{Q} Evening Walk 3 madhe add kar",
     [("media", "playlist_add", f"Evening Walk 3|{Q}")]),
    # Shuffle dabav/band-thev, ekach repeat.
    ("shuffle dabav", [("media", "shuffle_on", "")]),
    ("shuffle band thev", [("media", "shuffle_off", "")]),
    ("ekach gaana repeat kar", [("media", "loop_one", "")]),
])
def test_media16_commands_plan(command, steps):
    assert plan_steps(command) == steps, command


@pytest.mark.parametrize("command", [
    # Deferred/reported/desire/conditional stay inert.
    f"ravivari {Q} lav",
    f"sunday ko {Q} bajana",
    f"aaj sandhyakali {Q} lav",
    f"ti mhanali {Q} vajav",
    f"mala {Q} aikavasa vatatay",
    f"jar vel asel tar {Q} lav",
    f"{Q} lavla hota ka",
    # Ambiguous rung/identity stays unplanned.
    "quality thodi kami kar",
    "cast band thev",
    "repeat madhe thev",
    "repeat dabav",
    "loop lav",
    "forward kar",
    "rewind kar",
])
def test_inert_media16_commands_do_not_plan(command):
    steps = plan_steps(command)
    assert not steps or all(
        s[0] not in ("media", "volume") for s in steps), \
        (command, steps)


# ------------------------------------------------------------ executor
@pytest.mark.parametrize("target,text,step,ok", [
    # Button labels never pass as transport/fullscreen.
    ("next", "evidence: next track button", "", False),
    ("next", "evidence: skipped to next track", "", True),
    ("previous", "evidence: previous track button",
     "", False),
    ("fullscreen_on", "evidence: fullscreen button",
     "", False),
    ("fullscreen_on", "evidence: fullscreen is on",
     "", True),
    # Seek amount/position must match exactly.
    ("seek_forward",
     "evidence: seeked forward 10 seconds", "30", False),
    ("seek_forward",
     "evidence: seeked forward 30 seconds", "30", True),
    ("seek_back", "evidence: went back 10 seconds",
     "10", True),
    ("seek_back", "evidence: went back 30 seconds",
     "10", False),
    ("seek_to", "evidence: position 2:35", "150", False),
    ("seek_to", "evidence: position 2:30", "150", True),
    # Quality changed-to identity.
    ("quality_set", "evidence: quality changed to 720p",
     "720p", True),
    ("quality_set", "evidence: quality changed to 480p",
     "720p", False),
    # Ad was-skipped; countdown/button never pass.
    ("skip_ad", "evidence: ad was skipped", "", True),
    ("skip_ad", "evidence: skip ad button", "", False),
    # Mini-player is-open/closed proof; PiP stays its
    # own family (picture-in-picture wording).
    ("miniplayer_on", "evidence: mini player is open",
     "", True),
    ("miniplayer_off", "evidence: mini player closed",
     "", True),
    ("pip_on", "evidence: picture-in-picture is on",
     "", True),
    ("pip_on", "evidence: mini player closed", "", False),
    # Subtitle language are-on identity.
    ("subtitles_language",
     "evidence: English subtitles are on", "english", True),
    ("subtitles_language",
     "evidence: Hindi subtitles are on", "english", False),
    # Queue/cast identity twins stay exact.
    ("queue_add", f"evidence: added to queue: {Q}", Q, True),
    ("queue_add",
     f"evidence: added to queue: {NEXT} by {ARTIST}",
     Q, False),
    ("cast_to", "evidence: casting to Bedroom TV",
     "bedroom tv", True),
    ("cast_to", "evidence: casting to Bedroom TV 2",
     "bedroom tv", False),
    # Sleep cancelled is off, never a set timer.
    ("sleep_timer_off",
     "evidence: sleep timer cancelled", "", True),
    ("sleep_timer", "evidence: sleep timer cancelled",
     "30", False),
    # Bare speed label is an option, not a set speed.
    ("set_speed", "evidence: 2.5x", "2.5", False),
    ("set_speed", "evidence: playback speed 2.5x",
     "2.5", True),
    # Episode words identity; up-next is not playing.
    ("episode_to",
     "evidence: now playing season 5 episode 6",
     "S05E06", True),
    ("episode_to",
     "evidence: up next season 5 episode 6",
     "S05E06", False),
])
def test_executor_media16_claims(target, text, step, ok):
    assert verify(target, text, step) is ok, text


# ------------------------------------------------------------- dialogs
def _dialog(title, texts, buttons, goal="play the video"):
    return classify_dialog(
        DialogSnapshot(title=title, texts=texts,
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize(
    "title,texts,buttons,goal,kind,action,button", [
        # Speed decimal/paune/sava-don goals bind exact;
        # sava-don must not click sava alone (1.25x).
        ("Speed", ["Playback speed"],
         ["0.75x", "1x", "2.5x"], "speed 2.5 kar",
         "speed_picker", "click", "2 5x"),
        ("Speed", ["Playback speed"],
         ["1x", "2.75x"], "speed paune teen pat kar",
         "speed_picker", "click", "2 75x"),
        ("Speed", ["Playback speed"],
         ["1.25x", "2.25x"], "speed sava don pat kar",
         "speed_picker", "click", "2 25x"),
        # Sleep pannas / sava-taas goals.
        ("Sleep", ["Sleep timer"], ["30 min", "50 min"],
         "pannas minute sleep timer",
         "sleep_timer_picker", "click", "50 min"),
        ("Sleep", ["Sleep timer"], ["50 min", "75 min"],
         "sava taas sleep timer",
         "sleep_timer_picker", "click", "75 min"),
        # Season-pach / pachvya episode goals bind up-next;
        # pause never advances.
        ("Next episode", ["Up next S05E06"],
         ["Play", "Cancel"],
         "season pach cha sahava episode lav",
         "autoplay_next", "click", "play"),
        ("Next episode", ["Up next S05E06"],
         ["Play", "Cancel"],
         "pachvya season cha sahava episode lav",
         "autoplay_next", "click", "play"),
        ("Next episode", ["Up next S05E06"],
         ["Play", "Cancel"], "pause kar",
         "autoplay_next", "human", ""),
        # Ekdam-kami / 4k quality goals.
        ("Quality", ["Video quality"],
         ["360p", "720p"], "quality ekdam kami kar",
         "quality_picker", "click", "360p"),
        ("Quality", ["Video quality"],
         ["360p", "2160p"], "4k madhe tak",
         "quality_picker", "click", "2160p"),
        # Jahirat dabav ad goal; pause stays human.
        ("Ad", ["Ad playing"], ["Skip ad", "Visit"],
         "jahirat dabav", "ad_skip", "click", "skip ad"),
        ("Ad", ["Ad playing"], ["Skip ad", "Visit"],
         "pause kar", "ad_skip", "human", ""),
        # Playlist twin picker stays exact.
        ("Playlist", ["Add to playlist"],
         ["Evening Walk", "Evening Walk 3"],
         "Evening Walk madhe add kar",
         "playlist_picker", "click", "evening walk"),
    ])
def test_media16_dialogs(title, texts, buttons, goal, kind,
                         action, button):
    decision = _dialog(title, texts, buttons, goal=goal)
    assert decision.kind == kind, title
    assert decision.action == action, title
    assert decision.button == button, title
