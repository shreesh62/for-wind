"""Overnight crazy296 media round 15 holdouts.

Probed at b0143d6a with unseen title/artist/device:
thamav/dabav/pause-madhe/playback/suru transport,
sarakav seek tails, nav/athra word numbers, second
and minute+second seek-to, volume thoda-jast/ghatao/
ardha-purna thev and mute dabav, speed pauhne-don/
paune-do/savva, reset/original manner and veg/gati
Devanagari, quality sarvat thev/madhyam/pe-daal/
auto-thev/uhd, subtitle angrezi/madhe-thev/chalu-
band-thev/closed-captions/lapav-dakhav, queue
shevti/suruvatila add and clear-karun-tak, chauthe-
season/athrava episode, cast chalu, PiP madhe-thev/
chhoti-window, fullscreen thev, sleep madhe-band,
guillemet/parenthesised quoted identity, undislike
karun-tak/parat-kadh, watch-later save-thev, dubbed
audio-thev, premiere reminder, sodlelya-thikanapasun
resume, vajavun/bajavun/chalavun-tak and chalu/suru/
sunva lav roots, Morning Drive playlist twins,
shuffle/repeat/loop thev tails.  Weekday-English
"friday ko ... bajana" became a fake song.  Executor:
advertisement/skipped-the-ad, episode-next/previous
playing, SxxExx-is-playing, quality is-selected,
subtitle set-to/on, turned-off/on captions, queue
will-play-next, mini-player-open, dislike/like
removed, dubbed-audio set-to, resumed-playback,
speed set-to (while a bare 1.75x option passed!),
playback-resumed.  Dialogs: season-cha episode goal
vs up-next identity, sarvat-kami quality goal,
480 pe-daal goal, pauhne-don/reset speed goals,
angrezi subtitle goal, sodlelya resume goal.
"""
from __future__ import annotations

import pytest

from friday.human.desktop_routines import match_desktop_command
from friday.human.dialogs import DialogSnapshot, classify_dialog
from friday.human.executor import HumanOperator
from friday.human.routines import RoutineStep
from friday.human.surfaces import Observation

OBS = Observation("desktop", "", "", (), "")
TITLE = "Crimson Harbor"
ARTIST = "Lila Vance"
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
    # Transport thamav / dabav / pause-madhe / suru.
    ("gaana thamav", [("media", "pause", "")]),
    ("pause dabav", [("media", "pause", "")]),
    ("play dabav", [("media", "play", "")]),
    ("play var dabav", [("media", "play", "")]),
    ("resume var dabav", [("media", "play", "")]),
    ("video pause madhe tak", [("media", "pause", "")]),
    ("gaana pause madhe thev", [("media", "pause", "")]),
    ("playback thambav", [("media", "pause", "")]),
    ("playback chalu kar", [("media", "play", "")]),
    ("video suru kar", [("media", "play", "")]),
    ("gaana suru kara", [("media", "play", "")]),
    ("gaana restart kara",
     [("media", "seek_back", "3600"), ("media", "play", "")]),
    ("skip kar pudhcha gaana", [("media", "next", "")]),
    ("skip to next", [("media", "next", "")]),
    ("magcha gaana parat lav", [("media", "previous", "")]),
    # Seek sarakav tails, nav/athra, seek-to shapes.
    ("tis second pudhe saraka",
     [("media", "seek_forward", "30")]),
    ("pach minute mage sarakav",
     [("media", "seek_back", "300")]),
    ("nav second mage ghe", [("media", "seek_back", "9")]),
    ("athra second mage", [("media", "seek_back", "18")]),
    ("90 second var ja", [("media", "seek_to", "90")]),
    ("teen minute tis second var ja",
     [("media", "seek_to", "210")]),
    ("don minute panchvis second var ja",
     [("media", "seek_to", "145")]),
    ("suruvatipasun dus minute",
     [("media", "seek_to", "600")]),
    # Volume thoda-jast/ghatao, ardha/purna thev, dabav.
    ("awaz thoda jast kar", [("volume", "up", "10")]),
    ("volume thoda ghatao", [("volume", "down", "10")]),
    ("awaz ardha thev", [("volume", "set", "50")]),
    ("awaz purna thev", [("volume", "set", "100")]),
    ("mute dabav", [("volume", "mute", "")]),
    ("unmute dabav", [("volume", "unmute", "")]),
    ("awaz band thev", [("volume", "mute", "")]),
    ("आवाज वाढव थोडा", [("volume", "up", "10")]),
    ("आवाज कमी कर थोडा", [("volume", "down", "10")]),
    # Speed pauhne-don / paune-do / savva / reset.
    ("speed pauhne don pat kar",
     [("media", "set_speed", "1.75")]),
    ("speed paune do guna kar",
     [("media", "set_speed", "1.75")]),
    ("speed savva kar", [("media", "set_speed", "1.25")]),
    ("speed reset kar", [("media", "set_speed", "1")]),
    ("original speed kar", [("media", "set_speed", "1")]),
    ("video fast kar", [("media", "speed_up", "")]),
    ("video slow kar", [("media", "speed_down", "")]),
    ("वेग अर्धा कर", [("media", "set_speed", "0.5")]),
    ("गती वाढव", [("media", "speed_up", "")]),
    # Quality sarvat thev / madhyam / pe-daal / auto.
    ("quality sarvat changli thev",
     [("media", "quality_set", "highest")]),
    ("quality sarvat kami thev",
     [("media", "quality_set", "lowest")]),
    ("सर्वात कमी क्वालिटी कर",
     [("media", "quality_set", "lowest")]),
    ("quality 480 pe daal",
     [("media", "quality_set", "480p")]),
    ("quality auto thev", [("media", "quality_set", "auto")]),
    ("uhd kar do", [("media", "quality_set", "2160p")]),
    # Subtitles angrezi / madhe-thev / thev / cc words.
    ("subtitles angrezi madhe dakhav",
     [("media", "subtitles_language", "english")]),
    ("subtitles marathi madhe thev",
     [("media", "subtitles_language", "marathi")]),
    ("captions hindi madhe thev",
     [("media", "subtitles_language", "hindi")]),
    ("subtitles chalu thev", [("media", "subtitles_on", "")]),
    ("subtitles band thev", [("media", "subtitles_off", "")]),
    ("closed captions on kar",
     [("media", "subtitles_on", "")]),
    ("closed captions band kar",
     [("media", "subtitles_off", "")]),
    ("subtitles lapav", [("media", "subtitles_off", "")]),
    ("subtitles dakhav", [("media", "subtitles_on", "")]),
    ("मराठी सबटाइटल दाखव",
     [("media", "subtitles_language", "marathi")]),
    # Queue position add tails and clear karun-tak.
    ("queue madhe shevti add kar",
     [("media", "queue_add", "")]),
    ("queue chya suruvatila add kar",
     [("media", "queue_next", "")]),
    ("queue clear karun tak", [("media", "queue_clear", "")]),
    ("queue madhun kadhun tak",
     [("media", "queue_remove", "")]),
    # Episode chauthe-season / athrava / don-punha.
    ("chauthe season cha tisra episode lav",
     [("media", "episode_to", "S04E03")]),
    ("athrava episode lav", [("media", "episode_to", "E18")]),
    ("episode athra lav", [("media", "episode_to", "E18")]),
    ("episode don punha lav",
     [("media", "episode_to", "E02")]),
    # Cast/PiP/fullscreen chalu-thev, chhoti window.
    ("pip madhe thev", [("media", "pip_on", "")]),
    ("chhoti window madhe tak", [("media", "pip_on", "")]),
    ("fullscreen chalu thev",
     [("media", "fullscreen_on", "")]),
    ("fullscreen band thev",
     [("media", "fullscreen_off", "")]),
    # Sleep madhe-band shape.
    ("vis minute madhe band kar",
     [("media", "sleep_timer", "20")]),
    # Guillemet/parenthesised identity is exact.
    (f"«{Q}» lav", PLAY),
    (f"({Q}) lav", PLAY),
    # Undislike karun-tak / parat kadh.
    ("undislike karun tak", [("media", "undislike", "")]),
    ("dislike parat kadh", [("media", "undislike", "")]),
    ("like parat kadhun tak", [("media", "unlike", "")]),
    # Watch-later save-thev shapes.
    ("watch later madhe save kar",
     [("media", "watch_later_add", "")]),
    ("watch later var tak",
     [("media", "watch_later_add", "")]),
    ("nantar pahnyasathi thev",
     [("media", "watch_later_add", "")]),
    # Dubbed audio-thev, premiere reminder, resume.
    ("audio marathi dubbed kar",
     [("media", "audio_track", "marathi dubbed")]),
    ("dubbed marathi madhe thev",
     [("media", "audio_track", "marathi dubbed")]),
    ("premiere sathi athvan thev",
     [("media", "premiere_notify", "")]),
    ("premiere reminder lav",
     [("media", "premiere_notify", "")]),
    ("sodlelya thikanapasun chalu kar",
     [("media", "resume_position", "")]),
    ("jithe thamblo tithepasun chalu kar",
     [("media", "resume_position", "")]),
    ("resume kar jithe sodla",
     [("media", "resume_position", "")]),
    # Lav-root variants name the same exact track.
    (f"{Q} vajavun tak", PLAY),
    (f"{Q} bajavun tak", PLAY),
    (f"{Q} chalavun tak", PLAY),
    (f"{Q} chalu kar", PLAY),
    (f"{Q} suru kar", PLAY),
    (f"{Q} sunva", PLAY),
    # Named playlist twins, both orders.
    (f"{Q} Morning Drive madhe tak",
     [("media", "playlist_add", f"Morning Drive|{Q}")]),
    (f"Morning Drive 2 madhe {Q} tak",
     [("media", "playlist_add", f"Morning Drive 2|{Q}")]),
    # Shuffle/repeat/loop thev tails.
    ("shuffle chalu karun tak", [("media", "shuffle_on", "")]),
    ("shuffle madhe thev", [("media", "shuffle_on", "")]),
    ("loop band thev", [("media", "loop_off", "")]),
    ("sarva gaani loop kar", [("media", "loop_all", "")]),
])
def test_media15_commands_plan(command, steps):
    assert plan_steps(command) == steps, command


@pytest.mark.parametrize("command", [
    # Deferred weekday/time frames are never fake songs.
    f"friday ko {Q} bajana",
    f"monday ko {Q} bajana",
    f"udya sakali {Q} lav",
    f"shukravari {Q} lav",
    # Reported / desire / conditional stay inert.
    f"ti mhanali {Q} lav",
    f"aai mhanali pause kar",
    f"mala {Q} aikaycha ahe",
    f"jevha vel milel tevha {Q} lav",
    f"jar mi sangitla tar {Q} lav",
    # Past/future lav roots are not imperatives.
    f"{Q} lavla hota",
    f"{Q} lavnar ahe",
    f"{Q} lavaycha hota",
    # Ambiguous rung / unnamed identity stays unplanned.
    "quality thodi vadva",
    "quality madhyam kar",
    "cast chalu kar",
    "repeat chalu thev",
    "loop chalu thev",
    "shevtcha episode parat lav",
    "tv var pathav he video",
    f"{Q} playlist madhe tak",
    "ek second thamb",
])
def test_inert_media15_commands_do_not_plan(command):
    steps = plan_steps(command)
    assert not steps or all(
        s[0] not in ("media", "volume") for s in steps), \
        (command, steps)


# ------------------------------------------------------------ executor
@pytest.mark.parametrize("target,text,step,ok", [
    # Ad skipped shapes; button/countdown never pass.
    ("skip_ad", "evidence: advertisement skipped", "", True),
    ("skip_ad", "evidence: skipped the ad", "", True),
    ("skip_ad", "evidence: ad skip button", "", False),
    ("skip_ad", "evidence: skipped intro", "", False),
    # Episode next/previous playing; up-next is not.
    ("episode_next",
     "evidence: playing next episode S02E04", "", True),
    ("episode_next", "evidence: up next S02E04", "", False),
    ("episode_previous",
     "evidence: playing previous episode", "", True),
    ("episode_to", "evidence: S04E01 is playing",
     "S04E01", True),
    ("episode_to",
     "evidence: season 4 episode 2 playing",
     "S04E01", False),
    # Quality is-selected; option is not set.
    ("quality_set", "evidence: 720p is selected",
     "720p", True),
    ("quality_set", "evidence: 720p option", "720p", False),
    # Subtitle set-to/on; available is not set.
    ("subtitles_language",
     "evidence: subtitles set to Hindi", "hindi", True),
    ("subtitles_language",
     "evidence: Hindi subtitles on", "hindi", True),
    ("subtitles_language",
     "evidence: Hindi subtitles available", "hindi", False),
    ("subtitles_off",
     "evidence: subtitles turned off", "", True),
    ("subtitles_on", "evidence: captions turned on", "", True),
    # Queue will-play-next identity.
    ("queue_next", "evidence: will play next", "", True),
    ("queue_next", f"evidence: {Q} will play next", Q, True),
    ("queue_next",
     f"evidence: {NEXT} by {ARTIST} will play next",
     Q, False),
    # Mini-player open is PiP proof.
    ("miniplayer_on", "evidence: mini player open", "", True),
    # Like/dislike removal proof.
    ("undislike", "evidence: dislike removed", "", True),
    ("unlike", "evidence: like removed", "", True),
    # Dubbed audio set-to identity.
    ("audio_track",
     "evidence: audio track set to Hindi dubbed",
     "hindi dubbed", True),
    ("audio_track", "evidence: Hindi dubbed audio",
     "hindi dubbed", True),
    ("audio_track", "evidence: Marathi dubbed audio",
     "hindi dubbed", False),
    # Resumed playback proof.
    ("resume_position", "evidence: resumed playback",
     "", True),
    # Shuffle/repeat turned-off proof.
    ("shuffle_off", "evidence: shuffle turned off", "", True),
    ("loop_off", "evidence: repeat is off", "", True),
    # Speed set-to; a bare option never passes.
    ("set_speed", "evidence: speed set to 1.75",
     "1.75", True),
    ("set_speed", "evidence: 1.75x option", "1.75", False),
    ("set_speed", "evidence: 1.75x available",
     "1.75", False),
    # Playback resumed is play proof.
    ("play", "evidence: playback resumed", "", True),
    # Playlist twin identity stays exact.
    ("playlist_add", "evidence: added to Morning Drive",
     "Morning Drive|", True),
    ("playlist_add", "evidence: added to Morning Drive 2",
     "Morning Drive|", False),
    ("playlist_add",
     f"evidence: {NEXT} by {ARTIST} added to "
     f"Morning Drive", f"Morning Drive|{Q}", False),
])
def test_executor_media15_claims(target, text, step, ok):
    assert verify(target, text, step) is ok, text


# ------------------------------------------------------------- dialogs
def _dialog(title, texts, buttons, goal="play the video"):
    return classify_dialog(
        DialogSnapshot(title=title, texts=texts,
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize(
    "title,texts,buttons,goal,kind,action,button", [
        # Season-cha episode goal binds up-next identity;
        # the wrong episode and pause stay human.
        ("Next episode", ["Up next S04E01"],
         ["Play", "Cancel"],
         "season char cha pahila episode lav",
         "autoplay_next", "click", "play"),
        ("Next episode", ["Up next S04E02"],
         ["Play", "Cancel"],
         "season char cha pahila episode lav",
         "autoplay_next", "human", ""),
        ("Next episode", ["Up next S04E01"],
         ["Play", "Cancel"], "pause kar do",
         "autoplay_next", "human", ""),
        # Sarvat-kami / pe-daal quality goals.
        ("Quality", ["Video quality"],
         ["360p", "720p", "1080p"],
         "quality sarvat kami thev",
         "quality_picker", "click", "360p"),
        ("Quality", ["Video quality"],
         ["360p", "480p", "720p"],
         "quality 480 pe daal",
         "quality_picker", "click", "480p"),
        # Pauhne-don / reset speed goals.
        ("Speed", ["Playback speed"],
         ["0.5x", "1x", "1.75x"],
         "speed pauhne don pat kar",
         "speed_picker", "click", "1 75x"),
        ("Speed", ["Playback speed"],
         ["0.5x", "1x", "2x"], "speed reset kar",
         "speed_picker", "click", "1x"),
        # Angrezi subtitle goal names English.
        ("Subtitles", ["Subtitles"],
         ["English", "Hindi", "Marathi"],
         "subtitles angrezi madhe dakhav",
         "subtitle_picker", "click", "english"),
        ("Subtitles", ["Subtitles"],
         ["English", "Hindi", "Marathi"],
         "subtitles marathi madhe thev",
         "subtitle_picker", "click", "marathi"),
        # Sodlelya-thikanapasun resume goal.
        ("Resume", ["Continue watching?"],
         ["Resume", "Start over"],
         "sodlelya thikanapasun chalu kar",
         "resume_prompt", "click", "resume"),
        # Cast twin picker stays exact.
        ("Cast", ["Cast to"],
         ["Living Room TV", "Living Room TV 2"],
         "Living Room TV 2 var cast kar",
         "cast_picker", "click", "living room tv 2"),
        # Ad countdown still waits.
        ("Ad", ["Ad ends in 5"], ["Skip ad", "Visit"],
         "ad skip kar", "ad_skip", "human", ""),
        # Playlist twin picker stays exact.
        ("Playlist", ["Add to playlist"],
         ["Morning Drive", "Morning Drive 2"],
         "Morning Drive madhe tak",
         "playlist_picker", "click", "morning drive"),
    ])
def test_media15_dialogs(title, texts, buttons, goal, kind,
                         action, button):
    decision = _dialog(title, texts, buttons, goal=goal)
    assert decision.kind == kind, title
    assert decision.action == action, title
    assert decision.button == button, title
