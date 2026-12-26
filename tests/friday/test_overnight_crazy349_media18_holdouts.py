"""Overnight crazy349 media round 18 holdouts.

Probed at 5d3b8479 with unseen title/artist/device:
audio band/chalu/thamva, chalu-thev transport, track
pudhcha/magcha dabav, Devanagari pudhche/magche gaane,
sagli/sarva gaani loop-all, shuffle lavun-thev, repeat
band karun-thev, deed/adich minute seek, minute-only
pe-jao seek-to, suruvatila gheun-ja restart, ek/don/
char chaturthansh volume, thoda-thoda volume, awaz
mute dabav, paune/triple/veg-pat/savkash/jalad speed,
Devanagari gati paune/deed-pat, qhd/8k/video-quality-
best/resolution-varchi quality, odia/assamese subtitle
madhe-tak identity, subtitle band/chalu karun-thev,
queue tak-na/rikami-saaf karun-thev/madhun kadhun-
thev, cast var karun-thev identity, purna-screen
chalu, chhoti-screen kadhun-tak, fullscreen chalu
karun-thev, don-taasane/sleep-lav/timer-nantar/
taas-thev sleep, previous-episode dabav, episode
pudhcha/magcha lav, Devanagari bhaag lav, ad/jahirat
skip karun/dabav and jahirat vagal, play-kar-na/ata
named play (ata swallowed into the identity),
kadachit/bahutek conditional named play (frame word
swallowed into the identity), comma compounds.
Executor: speed/quality/loop/fullscreen option
wording passed as settled state.  Dialogs: paune/
don-pat/teen-pat speed, qhd quality, odia subtitle
picker (unknown), don-taas sleep goals unbound.
Accepted flags, not fought here: muted autoplay,
title-only named-play exact strictness, quantity
veto only if not before, needs_choice not chat-
resumable, ad-skip honesty without evidence.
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
ARTIST = "Leo Vance"
NEXT = "Amber Signal"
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
    # Transport audio/chalu-thev/track-dabav/Devanagari.
    ("audio band kar", [("media", "pause", "")]),
    ("audio chalu kar", [("media", "play", "")]),
    ("audio thamva", [("media", "pause", "")]),
    ("playback chalu thev", [("media", "play", "")]),
    ("gaana chalu thev", [("media", "play", "")]),
    ("track pudhcha dabav", [("media", "next", "")]),
    ("track magcha dabav", [("media", "previous", "")]),
    ("पुढचे गाणे लाव", [("media", "next", "")]),
    ("मागचे गाणे लाव", [("media", "previous", "")]),
    ("पुढचे गाणे चालव", [("media", "next", "")]),
    ("मागचे गाणे चालव", [("media", "previous", "")]),
    ("गाणे चालू ठेव", [("media", "play", "")]),
    # Loop-all identity, shuffle/repeat thev tails.
    ("sagli gaani repeat kar", [("media", "loop_all", "")]),
    ("sarv gaani loop kar", [("media", "loop_all", "")]),
    ("sagli gaani loop lav", [("media", "loop_all", "")]),
    ("sarva gaani repeat lav", [("media", "loop_all", "")]),
    ("shuffle lavun thev", [("media", "shuffle_on", "")]),
    ("repeat band karun thev", [("media", "loop_off", "")]),
    ("loop band karun thev", [("media", "loop_off", "")]),
    # Seek fraction-minute, pe-jao, restart root.
    ("deed minute pudhe", [("media", "seek_forward", "90")]),
    ("deed minute mage", [("media", "seek_back", "90")]),
    ("deed minute mage ja", [("media", "seek_back", "90")]),
    ("adich minute pudhe",
     [("media", "seek_forward", "150")]),
    ("3 minute pe jao", [("media", "seek_to", "180")]),
    ("3 minute pe le jao", [("media", "seek_to", "180")]),
    ("suruvatila gheun ja",
     [("media", "seek_back", "3600"), ("media", "play", "")]),
    # Volume chaturthansh counts, thoda-thoda, mute dabav.
    ("awaz ek chaturthansh kar", [("volume", "set", "25")]),
    ("volume ek chaturthansh thev",
     [("volume", "set", "25")]),
    ("volume don chaturthansh kar",
     [("volume", "set", "50")]),
    ("awaz char chaturthansh kar",
     [("volume", "set", "100")]),
    ("awaz thoda thoda vadva", [("volume", "up", "10")]),
    ("awaz thoda thoda kami kar",
     [("volume", "down", "10")]),
    ("awaz mute dabav", [("volume", "mute", "")]),
    ("volume mute dabav", [("volume", "mute", "")]),
    ("आवाज बंद दबाव", [("volume", "mute", "")]),
    # Speed paune/triple/veg-pat/manner/Devanagari.
    ("speed paune pat kar", [("media", "set_speed", "0.75")]),
    ("speed paune thev", [("media", "set_speed", "0.75")]),
    ("speed triple kar", [("media", "set_speed", "3")]),
    ("speed triple thev", [("media", "set_speed", "3")]),
    ("veg don pat kar", [("media", "set_speed", "2")]),
    ("veg don pat thev", [("media", "set_speed", "2")]),
    ("veg teen pat kar", [("media", "set_speed", "3")]),
    ("speed savkash kar", [("media", "speed_down", "")]),
    ("speed savkash thev", [("media", "speed_down", "")]),
    ("speed jalad kar", [("media", "speed_up", "")]),
    ("speed jalad thev", [("media", "speed_up", "")]),
    ("गती पाऊण ठेव", [("media", "set_speed", "0.75")]),
    ("गती दीड पट कर", [("media", "set_speed", "1.5")]),
    # Quality qhd/8k/best/varchi placements.
    ("qhd kar", [("media", "quality_set", "1440p")]),
    ("qhd madhe tak", [("media", "quality_set", "1440p")]),
    ("quality qhd kar", [("media", "quality_set", "1440p")]),
    ("8k kar", [("media", "quality_set", "4320p")]),
    ("8k madhe tak", [("media", "quality_set", "4320p")]),
    ("video quality best kar",
     [("media", "quality_set", "highest")]),
    ("video quality best thev",
     [("media", "quality_set", "highest")]),
    ("resolution varchi kar",
     [("media", "quality_set", "highest")]),
    ("resolution best kar",
     [("media", "quality_set", "highest")]),
    ("video quality varchi kar",
     [("media", "quality_set", "highest")]),
    # Subtitle odia/assamese identity, band/chalu thev.
    ("subtitles odia madhe tak",
     [("media", "subtitles_language", "odia")]),
    ("subtitles assamese madhe tak",
     [("media", "subtitles_language", "assamese")]),
    ("subtitles band karun thev",
     [("media", "subtitles_off", "")]),
    ("captions band karun thev",
     [("media", "subtitles_off", "")]),
    ("subtitles chalu karun thev",
     [("media", "subtitles_on", "")]),
    ("upashirshake chalu karun thev",
     [("media", "subtitles_on", "")]),
    # Queue tak-na, clear/remove thev tails.
    ("queue madhe tak na", [("media", "queue_add", "")]),
    ("he queue madhe tak na", [("media", "queue_add", "")]),
    ("queue rikami karun thev",
     [("media", "queue_clear", "")]),
    ("queue saaf karun thev", [("media", "queue_clear", "")]),
    ("queue madhun kadhun thev",
     [("media", "queue_remove", "")]),
    # Cast var karun-thev identity stays exact.
    ("bedroom tv var cast karun thev",
     [("media", "cast_to", "bedroom tv")]),
    ("cast bedroom tv var karun thev",
     [("media", "cast_to", "bedroom tv")]),
    ("kitchen speaker var cast karun thev",
     [("media", "cast_to", "kitchen speaker")]),
    # PiP/fullscreen chalu and kadhun tails.
    ("purna screen chalu kar",
     [("media", "fullscreen_on", "")]),
    ("purna screen chalu karun thev",
     [("media", "fullscreen_on", "")]),
    ("chhoti screen kadha", [("media", "pip_off", "")]),
    ("chhoti screen kadhun tak", [("media", "pip_off", "")]),
    ("fullscreen chalu karun thev",
     [("media", "fullscreen_on", "")]),
    # Sleep don-taasane, lav order, timer-nantar, taas thev.
    ("don taasane band kar", [("media", "sleep_timer", "120")]),
    ("sleep timer lav 30 minute",
     [("media", "sleep_timer", "30")]),
    ("timer 20 minute nantar band kar",
     [("media", "sleep_timer", "20")]),
    ("sleep timer don taas thev",
     [("media", "sleep_timer", "120")]),
    ("sleep timer ardha taas thev",
     [("media", "sleep_timer", "30")]),
    ("don taas sleep timer thev",
     [("media", "sleep_timer", "120")]),
    # Episode previous dabav, pudhcha/magcha lav, bhaag.
    ("previous episode dabav",
     [("media", "episode_previous", "")]),
    ("episode pudhcha lav", [("media", "episode_next", "")]),
    ("episode magcha lav",
     [("media", "episode_previous", "")]),
    ("पुढचा भाग लाव", [("media", "episode_next", "")]),
    ("मागचा भाग लाव", [("media", "episode_previous", "")]),
    # Ad/segment skip karun/dabav, jahirat vagal.
    ("ad skip karun tak", [("media", "skip_ad", "")]),
    ("ad skip karun thev", [("media", "skip_ad", "")]),
    ("jahirat skip karun tak", [("media", "skip_ad", "")]),
    ("jahirat skip dabav", [("media", "skip_ad", "")]),
    ("ad skip dabava", [("media", "skip_ad", "")]),
    ("intro skip karun tak",
     [("media", "skip_segment", "intro")]),
    ("जाहिरात वगळ", [("media", "skip_ad", "")]),
    # Named play kar-na and ata is never identity.
    (f"{Q} play kar na", PLAY),
    (f"{Q} ata lav", PLAY),
    (f"ata {Q} lav", PLAY),
    (f"{Q} lav ata", PLAY),
    # Comma compounds plan both exact clauses.
    ("pause kar, volume kami kar",
     [("media", "pause", ""), ("volume", "down", "10")]),
    ("volume kami kar, pause kar",
     [("volume", "down", "10"), ("media", "pause", "")]),
    ("shuffle chalu kar, repeat band kar",
     [("media", "shuffle_on", ""), ("media", "loop_off", "")]),
    # Scoped negation keeps the main clause only.
    ("play kar, pause karu nako", [("media", "play", "")]),
    ("next kar, previous karu nako",
     [("media", "next", "")]),
])
def test_media18_commands_plan(command, steps):
    assert plan_steps(command) == steps, command


@pytest.mark.parametrize("command", [
    # Conditional/desire/reported stay inert; the frame
    # word is never swallowed into a fake identity.
    f"kadachit {Q} lav",
    f"bahutek {Q} lav",
    f"kadachit pause kar",
    f"{Q} lavshil ka",
    f"mala {Q} aikaychay",
    # Ambiguous state/rung stays unplanned.
    "repeat chalu kar",
    "loop chalu kar",
    "quality madhyam kar",
    "quality changli kar",
    "shevatakade ja",
    # Bounds and gated/contradictory tails never plan.
    "awaz 101 kar",
    "volume -10 kar",
    "pause kar, delete kar",
    "pause kar, paise pathav",
    f"{Q} lav, pause kar",
    "pause kar, play kar",
])
def test_inert_media18_commands_do_not_plan(command):
    steps = plan_steps(command)
    assert not steps or all(
        s[0] not in ("media", "volume") for s in steps), \
        (command, steps)


# ------------------------------------------------------------ executor
@pytest.mark.parametrize("target,text,step,ok", [
    # Option wording is an offer, never settled state.
    ("set_speed", "evidence: speed option 1.25x",
     "1.25", False),
    ("set_speed", "evidence: playback speed option 1.25x",
     "1.25", False),
    ("set_speed", "evidence: speed set to 1.25x",
     "1.25", True),
    ("quality_set", "evidence: quality option 720p selected",
     "720p", False),
    ("quality_set", "evidence: quality is 720p",
     "720p", True),
    ("loop_one", "evidence: repeat one option", "", False),
    ("loop_one", "evidence: repeat one is on", "", True),
    ("loop_all", "evidence: repeat all option", "", False),
    ("loop_all", "evidence: repeat all is on", "", True),
    ("shuffle_on", "evidence: shuffle on option", "", False),
    ("fullscreen_on", "evidence: fullscreen option",
     "", False),
    ("fullscreen_on", "evidence: fullscreen is on",
     "", True),
    ("pip_on", "evidence: picture in picture option",
     "", False),
    ("subtitles_language",
     "evidence: subtitles option Odia", "odia", False),
    ("subtitles_language",
     "evidence: Odia subtitles are on", "odia", True),
    ("cast_to", "evidence: cast option Kitchen Speaker",
     "kitchen speaker", False),
    ("cast_to", "evidence: casting to Kitchen Speaker",
     "kitchen speaker", True),
    ("sleep_timer", "evidence: sleep timer option 20 minutes",
     "20", False),
    ("sleep_timer",
     "evidence: sleep timer set for 20 minutes", "20", True),
    ("episode_to", "evidence: episode option S03E05",
     "S03E05", False),
    ("episode_to", "evidence: playing S03E05",
     "S03E05", True),
    # Ad honesty and identity twins stay exact.
    ("skip_ad", "evidence: skip ad in 5 seconds", "", False),
    ("skip_ad", "evidence: skipped ad", "", True),
    ("queue_next", f"evidence: {Q} is up next", Q, True),
    ("queue_next",
     f"evidence: {NEXT} by {ARTIST} is up next", Q, False),
    ("spotify_search_play",
     f"evidence: now playing {TITLE}", Q, False),
    ("play", "evidence: playing muted", "", True),
])
def test_executor_media18_claims(target, text, step, ok):
    assert verify(target, text, step) is ok, text


# ------------------------------------------------------------- dialogs
def _dialog(title, texts, buttons, goal="play the video"):
    return classify_dialog(
        DialogSnapshot(title=title, texts=texts,
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize(
    "title,texts,buttons,goal,kind,action,button", [
        # Paune/don-pat/teen-pat speed goals bind exact.
        ("Speed", ["Playback speed"],
         ["0.75x", "1x"], "speed paune pat kar",
         "speed_picker", "click", "0 75x"),
        ("Speed", ["Playback speed"],
         ["2x", "3x"], "speed don pat kar",
         "speed_picker", "click", "2x"),
        ("Speed", ["Playback speed"],
         ["2x", "3x"], "speed teen pat kar",
         "speed_picker", "click", "3x"),
        ("Speed", ["Playback speed"],
         ["2x", "3x"], "pause kar",
         "speed_picker", "human", ""),
        # Qhd quality goal; pause stays human.
        ("Quality", ["Video quality"],
         ["720p", "1440p"], "qhd kar",
         "quality_picker", "click", "1440p"),
        ("Quality", ["Video quality"],
         ["720p", "1440p"], "pause kar",
         "quality_picker", "human", ""),
        # Odia/assamese subtitle picker identity.
        ("Subtitles", ["Subtitles"],
         ["Odia", "Assamese"], "subtitles odia kar",
         "subtitle_picker", "click", "odia"),
        ("Subtitles", ["Subtitles"],
         ["Odia", "Assamese"], "subtitles assamese kar",
         "subtitle_picker", "click", "assamese"),
        ("Subtitles", ["Subtitles"],
         ["Odia", "Assamese"], "pause kar",
         "subtitle_picker", "human", ""),
        # Don-taas sleep goal.
        ("Sleep", ["Sleep timer"], ["60 min", "120 min"],
         "don taas sleep timer",
         "sleep_timer_picker", "click", "120 min"),
        ("Sleep", ["Sleep timer"], ["60 min", "120 min"],
         "pause kar", "sleep_timer_picker", "human", ""),
        # Cast identity and ad goal stay bound.
        ("Cast", ["Cast to"],
         ["Bedroom TV", "Kitchen Speaker"],
         "cast kar kitchen speaker la",
         "cast_picker", "click", "kitchen speaker"),
        ("Ad", ["Ad playing"], ["Skip ad", "Visit"],
         "jahirat sodun de", "ad_skip", "click", "skip ad"),
    ])
def test_media18_dialogs(title, texts, buttons, goal, kind,
                         action, button):
    decision = _dialog(title, texts, buttons, goal=goal)
    assert decision.kind == kind, title
    assert decision.action == action, title
    assert decision.button == button, title
