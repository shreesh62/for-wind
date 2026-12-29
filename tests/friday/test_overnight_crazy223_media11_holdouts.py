"""Overnight crazy223 media round 11 holdouts.

Probed at 2785e845 with unseen titles/devices: ruk-ja /
thambav / band-kar-gaana transport, punha restart,
peeche-wala baja-do became a fake song, spaced S2 E3 /
English-word / Marathi-ordinal episodes unplanned,
queue saaf/rikami/empty and play-next / pudhe-lav queue
identity swallowed into search, awaz jor/halki, speed
dugni/aadhi/normal-first, bare-number quality and
480p-var-thev, Devanagari upashirshake, lyrics dakhva /
bol dikhao, audio/dubbing language, cast var-chalav on a
named device, sleep kadhun-tak / taasane, minute seek,
shuruaat restart, watch-later madhe-tak, mini-player /
picture-in-picture, featuring and remix-of
identity, aikav/sunao play verbs and ani-compounds.
Deferred baad-me and conditional agar-mann became fake
songs; reported volume/queue/pause frames must stay
inert.  Executor: acoustic-version identity, named
download-complete and space-form state read-backs.
Dialogs: cast device picker, repeat picker, lyrics
show/hide and next-episode countdown blind-cancelled.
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
    # Transport paraphrases EN/HI/MR/Devanagari.
    ("ruk ja", [("media", "pause", "")]),
    ("thoda ruk jao", [("media", "pause", "")]),
    ("थांबव", [("media", "pause", "")]),
    ("band kar gaana", [("media", "pause", "")]),
    ("video punha chalu kar", [("media", "play", "")]),
    ("punha lav", RESTART),
    ("chaloo karo", [("media", "play", "")]),
    ("peeche wala gaana baja do", [("media", "previous", "")]),
    ("agla gaana baja do", [("media", "next", "")]),
    # Episode identity: spaced, word-number, ordinals.
    ("S2 E3 chalao", [("media", "episode_to", "S02E03")]),
    ("season two episode three chalao",
     [("media", "episode_to", "S02E03")]),
    ("dusra season teesra episode chalao",
     [("media", "episode_to", "S02E03")]),
    ("episode 5 chalao", [("media", "episode_to", "E05")]),
    ("ep 5 chalao", [("media", "episode_to", "E05")]),
    ("pachva episode lav", [("media", "episode_to", "E05")]),
    ("पाचवा एपिसोड लाव", [("media", "episode_to", "E05")]),
    # Queue clear / next identity, never a search.
    ("queue saaf kar do", [("media", "queue_clear", "")]),
    ("queue rikami kar", [("media", "queue_clear", "")]),
    ("queue empty karo", [("media", "queue_clear", "")]),
    (f"play next {Q}", [("media", "queue_next", Q)]),
    (f"{Q} pudhe lav", [("media", "queue_next", Q)]),
    (f"queue madhe pudhe tak {Q}",
     [("media", "queue_next", Q)]),
    ("queue se hata do", [("media", "queue_remove", "")]),
    # Volume / speed / quality paraphrases.
    ("awaz jor se kar do", [("volume", "up", "10")]),
    ("awaz halki kar do", [("volume", "down", "10")]),
    ("speed dugni kar do", [("media", "set_speed", "2")]),
    ("speed aadhi kar do", [("media", "set_speed", "0.5")]),
    ("normal speed kar do", [("media", "set_speed", "1")]),
    ("quality 720 kar do",
     [("media", "quality_set", "720p")]),
    ("480p var thev", [("media", "quality_set", "480p")]),
    # Subtitles / lyrics / audio language.
    ("उपशीर्षके चालू कर", [("media", "subtitles_on", "")]),
    ("lyrics dakhva", [("media", "lyrics_show", "")]),
    ("गाण्याचे शब्द दाखव", [("media", "lyrics_show", "")]),
    ("bol dikhao", [("media", "lyrics_show", "")]),
    ("audio marathi kar do",
     [("media", "audio_track", "marathi")]),
    ("dubbing hindi kar do",
     [("media", "audio_track", "hindi")]),
    # Cast / sleep / seek / watch-later / miniplayer.
    ("Bedroom TV var chalav",
     [("media", "cast_to", "Bedroom TV")]),
    ("sleep timer kadhun tak",
     [("media", "sleep_timer_off", "")]),
    ("1 taasane band kar", [("media", "sleep_timer", "60")]),
    ("1 minute pudhe", [("media", "seek_forward", "60")]),
    ("aadha minute mage", [("media", "seek_back", "30")]),
    ("suruvatila ja", RESTART),
    ("shuruaat se chalao", RESTART),
    ("watch later madhe tak",
     [("media", "watch_later_add", "")]),
    ("watch later me daal do",
     [("media", "watch_later_add", "")]),
    ("mini player kar do", [("media", "miniplayer_on", "")]),
    ("picture in picture kar do", [("media", "pip_on", "")]),
    ("he gaana like kar do", [("media", "like", "")]),
    # Featuring / remix-of / aikav / sunao identity.
    (f"play {TITLE} featuring {ARTIST}",
     [("open", "spotify", ""),
      ("media", "spotify_search_play",
       f"{TITLE} featuring {ARTIST}")]),
    (f"play {TITLE} feat {ARTIST}",
     [("open", "spotify", ""),
      ("media", "spotify_search_play",
       f"{TITLE} featuring {ARTIST}")]),
    (f"play the remix of {Q}",
     [("open", "spotify", ""),
      ("media", "spotify_search_play",
       f"{TITLE} remix version by {ARTIST}")]),
    (f"{Q} aikav", PLAY),
    (f"{Q} sunao", PLAY),
    # Ani-compounds: both halves, in order.
    ("volume 60 kar do ani gaana baja do",
     [("volume", "set", "60"), ("media", "play", "")]),
    ("pause kar do ani volume kam kar do",
     [("media", "pause", ""), ("volume", "down", "10")]),
    (f"shuffle on kar do ani {Q} baja do",
     [("media", "shuffle_on", "")] + PLAY),
])
def test_media11_commands_plan(command, steps):
    assert plan_steps(command) == steps, command


@pytest.mark.parametrize("command", [
    # Deferred / conditional / desire is never a fake song.
    "baad me gaana bajao",
    "agar mann kare to gaana bajao",
    "kal gaana bajana",
    "mujhe gaana sunna hai",
    "thodi der baad pause karo",
    # Reported speech, every lane.
    "usne kaha volume badhao",
    "aai mhanali awaz kami kar",
    "mitra mhanala queue madhe tak",
    "tyane sangitla pause kar",
    # Negation scope.
    "volume badhao mat",
    "pause nako karu",
    "gaana nako lavu",
    "speed dugni mat karo",
    "queue saaf mat karo",
    "lyrics dakhva nako",
    # Invalid identity numbers plan nothing.
    "episode 0 chalao",
    "season 0 episode 3 chalao",
    f"play {TITLE}",
    "play next",
    "like kar do",
    "dislike kar do",
])
def test_inert_media11_commands_do_not_plan(command):
    steps = plan_steps(command)
    assert not steps or all(
        s[0] not in ("media", "volume") for s in steps), \
        (command, steps)


# ------------------------------------------------------------ executor
@pytest.mark.parametrize("target,text,step,ok", [
    # Version identity: asked version matches its badge,
    # plain/remix neighbours never satisfy each other.
    ("play",
     f"evidence: playback playing: {TITLE} (acoustic) "
     f"by {ARTIST}",
     f"{TITLE} acoustic version by {ARTIST}", True),
    ("play",
     f"evidence: playback playing: {Q}",
     f"{TITLE} remix version by {ARTIST}", False),
    ("play",
     f"evidence: playback playing: {TITLE} (remix) "
     f"by {ARTIST}",
     f"{TITLE} remix version by {ARTIST}", True),
    # Named download: complete is settled, in-progress
    # and a neighbour's completion are not.
    ("download", f"evidence: download complete: {Q}", Q,
     True),
    ("download", f"evidence: downloading: {Q} 45%", Q,
     False),
    ("download",
     f"evidence: download complete: {NEXT} by {ARTIST}",
     Q, False),
    # Space-form state read-backs are the same settled
    # state as the colon form; wrong values stay false.
    ("quality_set", "evidence: quality 1080p", "1080p",
     True),
    ("quality_set", "evidence: quality 720p", "1080p",
     False),
    ("quality_set",
     "evidence: quality options: 1080p, 720p", "1080p",
     False),
    ("sleep_timer", "evidence: sleep timer 30 min", "30",
     True),
    ("sleep_timer", "evidence: sleep timer 15 min", "30",
     False),
    ("subtitles_language", "evidence: subtitles English",
     "English", True),
    ("subtitles_language", "evidence: subtitles Hindi",
     "English", False),
    ("audio_track", "evidence: audio Hindi (dubbed)",
     "hindi dubbed", True),
    ("audio_track", "evidence: audio Hindi (dubbed)",
     "hindi", False),
    ("audio_track", "evidence: audio track Hindi",
     "marathi", False),
    ("episode_to", "evidence: now playing S02E03",
     "S02E03", True),
    ("episode_to", "evidence: now playing S02E04",
     "S02E03", False),
])
def test_executor_media11_claims(target, text, step, ok):
    assert verify(target, text, step) is ok, text


# ------------------------------------------------------------- dialogs
def _dialog(title, texts, buttons, goal="play the video"):
    return classify_dialog(
        DialogSnapshot(title=title, texts=texts,
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize(
    "title,texts,buttons,goal,kind,action,button", [
        # Cast picker: named device clicked, unnamed human.
        ("Cast", ["Cast to"],
         ["Living Room Speaker", "Bedroom TV"],
         "cast to Bedroom TV",
         "cast_picker", "click", "bedroom tv"),
        ("Cast", ["Cast to"],
         ["Living Room Speaker", "Bedroom TV"],
         "play the video", "cast_picker", "human", ""),
        ("Cast", ["Cast to"],
         ["Living Room Speaker", "Bedroom TV"],
         "Bedroom TV var chalav",
         "cast_picker", "click", "bedroom tv"),
        # Repeat picker: ek-hi / saare / band bind exactly.
        ("Repeat", ["Repeat"], ["Off", "One", "All"],
         "ek hi gaana repeat kar do",
         "repeat_picker", "click", "one"),
        ("Repeat", ["Repeat"], ["Off", "One", "All"],
         "saare gaane repeat kar do",
         "repeat_picker", "click", "all"),
        ("Repeat", ["Repeat"], ["Off", "One", "All"],
         "repeat band kar do",
         "repeat_picker", "click", "off"),
        ("Repeat", ["Repeat"], ["Off", "One", "All"],
         "play the video", "repeat_picker", "human", ""),
        # Lyrics show/hide binds its own button.
        ("Lyrics", ["Show lyrics?"], ["Show", "Hide"],
         "lyrics dakhva", "lyrics_picker", "click", "show"),
        ("Lyrics", ["Show lyrics?"], ["Show", "Hide"],
         "lyrics chhupa do",
         "lyrics_picker", "click", "hide"),
        ("Lyrics", ["Show lyrics?"], ["Show", "Hide"],
         "play the video", "lyrics_picker", "human", ""),
        # Next-episode countdown: never blind-cancelled;
        # only a next-episode goal plays it now.
        ("Episode", ["Next episode in 10 seconds"],
         ["Play now", "Cancel"], "play the video",
         "autoplay_next", "human", ""),
        ("Episode", ["Next episode in 10 seconds"],
         ["Play now", "Cancel"], "next episode chalao",
         "autoplay_next", "click", "play now"),
        ("Episode", ["Next episode in 10 seconds"],
         ["Play now", "Cancel"], "pudhcha episode lav",
         "autoplay_next", "click", "play now"),
        # Neighbours keep their lanes.
        ("Download", ["Download over mobile data?"],
         ["Download", "Cancel"], "download the episode",
         "confirmation", "human", ""),
        ("Ad", ["Ad ends in 5 seconds"], ["Skip ad"],
         "skip ad", "ad_skip", "human", ""),
    ])
def test_media11_dialogs(title, texts, buttons, goal, kind,
                         action, button):
    decision = _dialog(title, texts, buttons, goal=goal)
    assert decision.kind == kind, title
    assert decision.action == action, title
    assert decision.button == button, title
