"""Overnight crazy331 media round 17 holdouts.

Probed at 401ade75 with unseen title/artist/device:
playback/gaane/sangeet suru-thamva transport, dabava
press tails for play/pause/next/previous/shuffle and
object-marked pudhcha/magcha gaana dabav, ek/tech
gaana loop-repeat, shuffle/repeat/loop band-dabav,
karun-thev transport tails, decimal-minute and
taas seek, seek-forward English, suruvatipasun/
beginning-pasun restart, vees/pandra word numbers,
ek-takka and vees-takke volume steps, jast/ghatao
thoda tails, mute/unmute karun-thev/tak, pav/
teen-chaturthansh volume fractions, deed/adich/
dhai/pav speed fractions, thoda speed manner, veg
vadva, speed normal/original/reset karun-tak/thev,
fhd/2k/best/worst/varchi quality, quality madhe-tak
and rung madhe-tak/var-tak, bangla/tamizh/angreji
subtitle identity (planned as the alias, never the
canonical language), captions kadha, subtitles
lapva and language madhe-tak, queue takun-thev/
add-karun-thev/kadha/rikami-saaf-clear kara and
pahile identity (planned as queue_add text
"pahile", never queue_next), cast <device> la and
cast-karun-tak device identity (tail swallowed into
the device), cast kadha, pip/mini kadha, fullscreen
karun-tak/madhun-kadha, chhoti screen/window chalu,
sleep vees/pav-taas/deed-taas/nantar-band and
band-kara, episode pudhcha/magcha dabav, ad/jahirat
kadha, sponsor skip/sodun-de, vajava/sunvaun-tak/
chalvaun-tak/aikva-prefix/lav-prefix/play-karun-tak
named play, bracketed identity (brackets kept in
the search identity), playlist add-karun-tak twins
(tail swallowed into the track identity / unplanned).
Executor: playback-started, next-song-is listing
passed as a skip, skipped-ahead amount and
jumped-to position mismatches passed, speed
increased/decreased, highest/auto quality selected,
subtitles changed-to, queue is-up-next identity,
bare removed-from-queue, picture-in-picture opened,
sleep timer turned-off, playing SxxExx and sponsor
segment were unproven.  Dialogs: deed/adich/ardha
speed, hd/2k quality, tamil subtitle picker,
season-don-episode-teen autoplay identity,
suruvatipasun/jithe-sodla resume, clear-queue
button and sponsor-skip goals unbound.  Accepted
flags, not fought here: muted autoplay, title-only
named-play exact strictness, needs_choice not
chat-resumable.
"""
from __future__ import annotations

import pytest

from friday.human.desktop_routines import match_desktop_command
from friday.human.dialogs import DialogSnapshot, classify_dialog
from friday.human.executor import HumanOperator
from friday.human.routines import RoutineStep
from friday.human.surfaces import Observation

OBS = Observation("desktop", "", "", (), "")
TITLE = "Velvet Compass"
ARTIST = "Nina Hart"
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
    # Transport suru/thamva objects, dabava press tails.
    ("playback suru kara", [("media", "play", "")]),
    ("playback thamva", [("media", "pause", "")]),
    ("sangeet suru kar", [("media", "play", "")]),
    ("gaane chalu kara", [("media", "play", "")]),
    ("play dabava", [("media", "play", "")]),
    ("pause dabava", [("media", "pause", "")]),
    ("resume dabava", [("media", "play", "")]),
    ("next dabava", [("media", "next", "")]),
    ("previous dabava", [("media", "previous", "")]),
    ("pudhcha gaana dabav", [("media", "next", "")]),
    ("magcha gaana dabav", [("media", "previous", "")]),
    ("agla gaana dabao", [("media", "next", "")]),
    ("pichla gaana dabao", [("media", "previous", "")]),
    ("shuffle dabava", [("media", "shuffle_on", "")]),
    ("shuffle chalu dabav", [("media", "shuffle_on", "")]),
    ("repeat ek dabav", [("media", "loop_one", "")]),
    ("loop ek dabav", [("media", "loop_one", "")]),
    ("ek gaana loop kar", [("media", "loop_one", "")]),
    ("tech gaana repeat kar", [("media", "loop_one", "")]),
    ("tech gaana loop kar", [("media", "loop_one", "")]),
    ("shuffle band dabav", [("media", "shuffle_off", "")]),
    ("shuffle off dabav", [("media", "shuffle_off", "")]),
    ("repeat band dabav", [("media", "loop_off", "")]),
    ("loop band dabav", [("media", "loop_off", "")]),
    ("play karun thev", [("media", "play", "")]),
    ("pause karun thev", [("media", "pause", "")]),
    ("next karun tak", [("media", "next", "")]),
    ("previous karun tak", [("media", "previous", "")]),
    # Seek decimal-minute, taas, English, restart roots.
    ("1.5 minute pudhe", [("media", "seek_forward", "90")]),
    ("ek taas pudhe", [("media", "seek_forward", "3600")]),
    ("ardha taas pudhe", [("media", "seek_forward", "1800")]),
    ("pav taas mage", [("media", "seek_back", "900")]),
    ("seek 45 seconds forward",
     [("media", "seek_forward", "45")]),
    ("suruvatipasun lav",
     [("media", "seek_back", "3600"), ("media", "play", "")]),
    ("beginning pasun chalav",
     [("media", "seek_back", "3600"), ("media", "play", "")]),
    ("pandra second pudhe", [("media", "seek_forward", "15")]),
    ("vees second mage", [("media", "seek_back", "20")]),
    # Volume word steps, thoda tails, mute tails, fractions.
    ("awaz ek takka vadva", [("volume", "up", "1")]),
    ("awaz vees takke kami kar", [("volume", "down", "20")]),
    ("awaz vees takke vadva", [("volume", "up", "20")]),
    ("awaz jast kar thoda", [("volume", "up", "10")]),
    ("volume ghatao thoda", [("volume", "down", "10")]),
    ("mute karun thev", [("volume", "mute", "")]),
    ("unmute karun tak", [("volume", "unmute", "")]),
    ("awaz band karun tak", [("volume", "mute", "")]),
    ("awaz pav kar", [("volume", "set", "25")]),
    ("awaz teen chaturthansh kar",
     [("volume", "set", "75")]),
    # Speed deed/adich/dhai/pav, manner, reset tails.
    ("speed pav pat kar", [("media", "set_speed", "0.25")]),
    ("speed deed pat kar", [("media", "set_speed", "1.5")]),
    ("speed adich pat kar", [("media", "set_speed", "2.5")]),
    ("speed dhai guna kar", [("media", "set_speed", "2.5")]),
    ("speed thoda vadva", [("media", "speed_up", "")]),
    ("speed thoda kami kar", [("media", "speed_down", "")]),
    ("veg vadva", [("media", "speed_up", "")]),
    ("speed normal karun tak", [("media", "set_speed", "1")]),
    ("speed original thev", [("media", "set_speed", "1")]),
    ("speed reset karun tak", [("media", "set_speed", "1")]),
    ("गती अर्धी ठेव", [("media", "set_speed", "0.5")]),
    # Quality fhd/2k/best/worst/varchi, madhe/var tak.
    ("fhd kar", [("media", "quality_set", "1080p")]),
    ("2k kar", [("media", "quality_set", "1440p")]),
    ("quality best kar", [("media", "quality_set", "highest")]),
    ("quality worst kar", [("media", "quality_set", "lowest")]),
    ("quality varchi kar", [("media", "quality_set", "highest")]),
    ("quality khalchi karun tak",
     [("media", "quality_set", "lowest")]),
    ("quality sarvat changli karun tak",
     [("media", "quality_set", "highest")]),
    ("quality madhe tak 720",
     [("media", "quality_set", "720p")]),
    ("480p madhe tak", [("media", "quality_set", "480p")]),
    ("1080p var tak", [("media", "quality_set", "1080p")]),
    # Subtitle alias identity is canonical, kadha/lapva/tak.
    ("bangla subtitles lav",
     [("media", "subtitles_language", "bengali")]),
    ("tamizh captions chalu kar",
     [("media", "subtitles_language", "tamil")]),
    ("angreji captions lav",
     [("media", "subtitles_language", "english")]),
    ("subtitles bangla madhe thev",
     [("media", "subtitles_language", "bengali")]),
    ("captions kadha", [("media", "subtitles_off", "")]),
    ("subtitles lapva", [("media", "subtitles_off", "")]),
    ("subtitles english madhe tak",
     [("media", "subtitles_language", "english")]),
    ("subtitles hindi madhe tak",
     [("media", "subtitles_language", "hindi")]),
    # Queue thev/kadha/clear kara, pahile is queue-next.
    ("queue madhe takun thev", [("media", "queue_add", "")]),
    ("queue madhe add karun thev",
     [("media", "queue_add", "")]),
    ("queue madhun kadha", [("media", "queue_remove", "")]),
    ("queue rikami kara", [("media", "queue_clear", "")]),
    ("queue saaf kara", [("media", "queue_clear", "")]),
    ("queue clear kara", [("media", "queue_clear", "")]),
    ("queue madhe pahile tak", [("media", "queue_next", "")]),
    ("queue madhe pahila tak", [("media", "queue_next", "")]),
    ("he queue madhe pahile tak",
     [("media", "queue_next", "")]),
    # Cast la / karun-tak identity, cast kadha.
    ("cast kar bedroom tv la",
     [("media", "cast_to", "bedroom tv")]),
    ("living room tv la cast kar",
     [("media", "cast_to", "living room tv")]),
    ("cast karun tak bedroom tv var",
     [("media", "cast_to", "bedroom tv")]),
    ("bedroom tv la cast karun tak",
     [("media", "cast_to", "bedroom tv")]),
    ("cast kadha", [("media", "cast_stop", "")]),
    # PiP/mini kadha, fullscreen tails, chhoti chalu.
    ("pip kadha", [("media", "pip_off", "")]),
    ("mini player kadha", [("media", "miniplayer_off", "")]),
    ("fullscreen karun tak", [("media", "fullscreen_on", "")]),
    ("fullscreen karun thev", [("media", "fullscreen_on", "")]),
    ("fullscreen madhun kadha",
     [("media", "fullscreen_off", "")]),
    ("chhoti screen chalu kar", [("media", "pip_on", "")]),
    ("chhoti window chalu kar", [("media", "pip_on", "")]),
    ("pip chalu karun thev", [("media", "pip_on", "")]),
    # Sleep vees/pandra, pav/deed taasane, nantar, band kara.
    ("sleep timer vees minute thev",
     [("media", "sleep_timer", "20")]),
    ("sleep timer pandra minute thev",
     [("media", "sleep_timer", "15")]),
    ("pav taasane band kar", [("media", "sleep_timer", "15")]),
    ("deed taasane band kar", [("media", "sleep_timer", "90")]),
    ("pandra minute nantar band kar",
     [("media", "sleep_timer", "15")]),
    ("vis minute nantar band kar",
     [("media", "sleep_timer", "20")]),
    ("sleep timer band kara",
     [("media", "sleep_timer_off", "")]),
    # Episode dabav, ad kadha, sponsor segment.
    ("episode pudhcha dabav", [("media", "episode_next", "")]),
    ("episode magcha dabav",
     [("media", "episode_previous", "")]),
    ("ad kadha", [("media", "skip_ad", "")]),
    ("jahirat kadha", [("media", "skip_ad", "")]),
    ("skip ad dabava", [("media", "skip_ad", "")]),
    ("sponsor skip kar", [("media", "skip_segment", "sponsor")]),
    ("sponsor sodun de", [("media", "skip_segment", "sponsor")]),
    # Named-play roots and bracketed identity stay exact.
    (f"{Q} vajava", PLAY),
    (f"{Q} sunvaun tak", PLAY),
    (f"{Q} chalvaun tak", PLAY),
    (f"aikva {Q}", PLAY),
    (f"lav {Q}", PLAY),
    (f"{Q} play karun tak", PLAY),
    (f"[{Q}] lav", PLAY),
    # Playlist add-karun-tak twins stay exact both orders.
    (f"Evening Walk madhe {Q} add karun tak",
     [("media", "playlist_add", f"Evening Walk|{Q}")]),
    (f"{Q} Morning Drive 3 madhe add karun tak",
     [("media", "playlist_add", f"Morning Drive 3|{Q}")]),
    # Scoped negation keeps the main clause only.
    ("pause kar, resume karu nako", [("media", "pause", "")]),
    ("shuffle chalu kar, band karu nako",
     [("media", "shuffle_on", "")]),
])
def test_media17_commands_plan(command, steps):
    assert plan_steps(command) == steps, command


@pytest.mark.parametrize("command", [
    # Deferred/reported/desire/conditional stay inert.
    f"parva {Q} lav",
    f"baba mhanale {Q} lav",
    f"mitra bolala pause kar",
    f"jar vel milala tar pause kar",
    f"{Q} lavla hota ka",
    "pause karu nako",
    "shuffle lavu nako",
    # Ambiguous rung/identity and out-of-bounds stay unplanned.
    "quality thodi changli kar",
    "cast kar",
    "episode lav",
    "awaz 150 takke kar",
    "volume 200 kar",
    # Gated/contradictory compound tails never plan.
    "pause kar ani delete kar",
    "pause kar ani paise pathav",
    f"{Q} lav ani pause kar",
])
def test_inert_media17_commands_do_not_plan(command):
    steps = plan_steps(command)
    assert not steps or all(
        s[0] not in ("media", "volume") for s in steps), \
        (command, steps)


# ------------------------------------------------------------ executor
@pytest.mark.parametrize("target,text,step,ok", [
    # Playback-started is play; a next-song listing is not
    # a skip; muted autoplay stays accepted (flag).
    ("play", "evidence: playback started", "", True),
    ("play", "evidence: playing muted", "", True),
    ("next", f"evidence: next song is {TITLE}", "", False),
    ("next", "evidence: skipped to next track", "", True),
    # Seek amount/position must match exactly.
    ("seek_forward",
     "evidence: skipped ahead 45 seconds", "45", True),
    ("seek_forward",
     "evidence: skipped ahead 30 seconds", "45", False),
    ("seek_to", "evidence: jumped to 1:05", "65", True),
    ("seek_to", "evidence: jumped to 1:10", "65", False),
    # Speed direction wording settles speed_up/down.
    ("speed_up", "evidence: speed increased", "", True),
    ("speed_down", "evidence: speed decreased", "", True),
    ("speed_up", "evidence: speed decreased", "", False),
    # Highest/auto quality selected is the settled rung.
    ("quality_set", "evidence: highest quality selected",
     "highest", True),
    ("quality_set", "evidence: auto quality selected",
     "auto", True),
    ("quality_set", "evidence: highest quality option",
     "highest", False),
    # Subtitle changed-to identity.
    ("subtitles_language",
     "evidence: subtitles changed to Tamil", "tamil", True),
    ("subtitles_language",
     "evidence: subtitles changed to Telugu", "tamil", False),
    # Queue is-up-next identity; bare removal settles.
    ("queue_next", f"evidence: {Q} is up next", Q, True),
    ("queue_next",
     f"evidence: {NEXT} by {ARTIST} is up next", Q, False),
    ("queue_remove", "evidence: removed from queue", "", True),
    # PiP opened; mini-player closed is not PiP proof.
    ("pip_on", "evidence: picture in picture opened", "", True),
    ("pip_off", "evidence: mini player closed", "", False),
    # Sleep timer turned off is off, never a set timer.
    ("sleep_timer_off",
     "evidence: sleep timer turned off", "", True),
    ("sleep_timer", "evidence: sleep timer turned off",
     "20", False),
    # Playing SxxExx identity; up-next is not playing.
    ("episode_to", "evidence: playing S02E03", "S02E03", True),
    ("episode_to", "evidence: playing S02E04", "S02E03", False),
    # Ad honesty: countdown/button never claim skipped.
    ("skip_ad", "evidence: ad skipped", "", True),
    ("skip_ad", "evidence: ad will end in 3 seconds",
     "", False),
    ("skip_segment", "evidence: skipped sponsor segment",
     "sponsor", True),
    ("skip_segment", "evidence: skipped intro segment",
     "sponsor", False),
    # Playlist twin identity stays exact.
    ("playlist_add", f"evidence: {Q} added to Evening Walk",
     f"Evening Walk|{Q}", True),
    ("playlist_add",
     f"evidence: {Q} added to Evening Walk 2",
     f"Evening Walk|{Q}", False),
    # Title-only named play stays exact strict (flag).
    ("spotify_search_play",
     f"evidence: now playing {TITLE}", Q, False),
])
def test_executor_media17_claims(target, text, step, ok):
    assert verify(target, text, step) is ok, text


# ------------------------------------------------------------- dialogs
def _dialog(title, texts, buttons, goal="play the video"):
    return classify_dialog(
        DialogSnapshot(title=title, texts=texts,
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize(
    "title,texts,buttons,goal,kind,action,button", [
        # Deed/adich/ardha speed goals bind exact.
        ("Speed", ["Playback speed"],
         ["1x", "1.5x", "2.5x"], "speed deed pat kar",
         "speed_picker", "click", "1 5x"),
        ("Speed", ["Playback speed"],
         ["1.5x", "2.5x"], "speed adich pat kar",
         "speed_picker", "click", "2 5x"),
        ("Speed", ["Playback speed"],
         ["0.5x", "1x"], "speed ardha pat kar",
         "speed_picker", "click", "0 5x"),
        # Hd/2k quality goals.
        ("Quality", ["Video quality"],
         ["360p", "720p"], "hd kar",
         "quality_picker", "click", "720p"),
        ("Quality", ["Video quality"],
         ["720p", "1440p"], "2k kar",
         "quality_picker", "click", "1440p"),
        # Tamil subtitle picker is an identity choice.
        ("Subtitles", ["Subtitles"],
         ["Tamil", "Telugu"], "subtitles tamil kar",
         "subtitle_picker", "click", "tamil"),
        ("Subtitles", ["Subtitles"],
         ["Tamil", "Telugu"], "pause kar",
         "subtitle_picker", "human", ""),
        # Season-don-episode-teen goal binds up-next;
        # the wrong episode stays human.
        ("Next episode", ["Up next S02E03"],
         ["Play", "Cancel"], "season don episode teen lav",
         "autoplay_next", "click", "play"),
        ("Next episode", ["Up next S02E04"],
         ["Play", "Cancel"], "season don episode teen lav",
         "autoplay_next", "human", ""),
        # Suruvatipasun restart / jithe-sodla resume.
        ("Resume", ["Continue watching?"],
         ["Resume", "Start over"], "suruvatipasun lav",
         "resume_prompt", "click", "start over"),
        ("Resume", ["Continue watching?"],
         ["Resume", "Start over"],
         "jithe sodla tithepasun chalu kar",
         "resume_prompt", "click", "resume"),
        # Clear-queue button bound only by a clear goal.
        ("Queue", ["Clear queue?"],
         ["Clear queue", "Cancel"], "queue rikami kara",
         "queue_clear", "click", "clear queue"),
        ("Queue", ["Clear queue?"],
         ["Clear queue", "Cancel"], "pause kar",
         "queue_clear", "human", ""),
        # Sponsor segment goal; ad goal never clicks it.
        ("Segment", ["Sponsor segment"],
         ["Skip sponsor", "Cancel"], "sponsor skip kar",
         "skip_segment", "click", "skip sponsor"),
        ("Segment", ["Sponsor segment"],
         ["Skip sponsor", "Cancel"], "jahirat kadha",
         "skip_segment", "human", ""),
        # Pav-taas sleep goal.
        ("Sleep", ["Sleep timer"], ["15 min", "30 min"],
         "pav taas sleep timer",
         "sleep_timer_picker", "click", "15 min"),
    ])
def test_media17_dialogs(title, texts, buttons, goal, kind,
                         action, button):
    decision = _dialog(title, texts, buttons, goal=goal)
    assert decision.kind == kind, title
    assert decision.action == action, title
    assert decision.button == button, title
