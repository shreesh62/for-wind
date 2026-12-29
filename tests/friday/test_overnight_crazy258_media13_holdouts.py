"""Overnight crazy258 media round 13 holdouts.

Probed at 3e49c427 with unseen titles/devices: zara/thoda
ruko-thamb transport, parat-chalu resume, suruvat-pasun /
start-se restart (an app named "se bajao"), sodun-de skip
for song and jahirat, Devanagari seek units, dedh/sawa
minute seek, timestamp/minute-var seek-to, awaz-tak volume
set, mute kadhun-tak, speed half/don-pat/Devanagari duppat
and veg/gati up-down, sabse-achhi/best quality, bare
720p/4k madhe-var quality, subtitles lavun-de/upashirshake
lav, bol band / Devanagari bol-shabd lyrics, audio
madhe/Devanagari audio language, queue madhe tak with a
pronoun identity ("he"/"agla" fake queue items), named
playlist madhe-add orders, liked/favourite/like orders,
watch-later madhe-add, chautha-season-pahila and barava
episodes, cast var-vajav (a fake song), casting band,
PiP/miniplayer madhe-tak and band, Devanagari sleep
timer/minitaanni and dedh-taas, live/unplugged suffix
identity, download-prefix trailing kar, and title-artist
cha identity.  Aur-compound pause+play fell through to a
fake song, two identities under one verb merged into one
fake song, and reported/deferred identity frames
(mitra mhanala / udya / nantar / thodya velane / shaam ko
+ a named track) became fake songs because lav
canonicalises to lagao, which the inert frames never
listed.  Executor: now-playing without a colon skipped
the remix identity check, bare-evidence buffering/ad
claims passed for named play, pause beside an ad passed
outside the playback form, speed beside loading and
quality beside buffering were settled, and cast/queue/
download/subtitle/audio/episode/PiP/miniplayer settled
shapes (cast-to, connected-colon, suffix queue-add,
playing-next, downloaded-prefix, subtitle-language,
audio-colon, season-episode words, PiP/mini active)
were unproven.  Dialogs: generic autoplay and
rent/buy price buttons blind-cancelled as unknown/promo,
HD prompt ignored a highest-quality goal, quality picker
ignored full-hd/sabse-achhi goals, sleep picker ignored
vis-minute, clear-queue ignored khali, resume ignored
suruvat-pasun, and a bare Skip ad button was unknown.
"""
from __future__ import annotations

import pytest

from friday.human.desktop_routines import match_desktop_command
from friday.human.dialogs import DialogSnapshot, classify_dialog
from friday.human.executor import HumanOperator
from friday.human.routines import RoutineStep
from friday.human.surfaces import Observation

OBS = Observation("desktop", "", "", (), "")
TITLE = "Copper Meadow"
ARTIST = "June Park"
NEXT = "Silent Orchard"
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
    # Transport: zara/thoda ruko-thamb, parat resume.
    ("zara ruko", [("media", "pause", "")]),
    ("ruko zara", [("media", "pause", "")]),
    ("zara thamb", [("media", "pause", "")]),
    ("थोडं थांब", [("media", "pause", "")]),
    ("थोडा रुको", [("media", "pause", "")]),
    ("थांब रे", [("media", "pause", "")]),
    ("parat chalu kar", [("media", "play", "")]),
    ("chalu kar parat", [("media", "play", "")]),
    # Restart from the start, never a fake app/song.
    ("suruvat pasun lav", RESTART),
    ("शुरुआत से लगाओ", RESTART),
    ("start se bajao", RESTART),
    ("start pasun chalav", RESTART),
    # Sodun-de skip: song is next, jahirat/ad is skip_ad.
    ("ye gaana sodun de", [("media", "next", "")]),
    ("हे गाणं सोडून दे", [("media", "next", "")]),
    ("sodun de he gaana", [("media", "next", "")]),
    ("jahirat sodun de", [("media", "skip_ad", "")]),
    ("ad sodun de", [("media", "skip_ad", "")]),
    ("विज्ञापन छोड़ दो", [("media", "skip_ad", "")]),
    ("skip kar do ye wala", [("media", "next", "")]),
    ("he skip kar", [("media", "next", "")]),
    # Seek: Devanagari units, dedh/sawa minute, seek-to.
    ("वीस सेकंद पुढे", [("media", "seek_forward", "20")]),
    ("वीस सेकंद मागे", [("media", "seek_back", "20")]),
    ("एक मिनिट मागे", [("media", "seek_back", "60")]),
    ("दोन मिनिट पुढे", [("media", "seek_forward", "120")]),
    ("dedh minute pudhe", [("media", "seek_forward", "90")]),
    ("sawa minute mage", [("media", "seek_back", "75")]),
    ("1:30 var ja", [("media", "seek_to", "90")]),
    ("2:00 var ja", [("media", "seek_to", "120")]),
    ("don minute var ja", [("media", "seek_to", "120")]),
    ("video don minute var ghe", [("media", "seek_to", "120")]),
    ("teen minute var ja", [("media", "seek_to", "180")]),
    # Volume tak-set and mute removal.
    ("awaz 40 tak kar do", [("volume", "set", "40")]),
    ("volume 40 tak rakho", [("volume", "set", "40")]),
    ("awaz 75 tak badhao", [("volume", "set", "75")]),
    ("mute kadhun tak", [("volume", "unmute", "")]),
    ("unmute kar do awaz", [("volume", "unmute", "")]),
    # Speed half / don-pat / Devanagari / manner.
    ("speed half kar do", [("media", "set_speed", "0.5")]),
    ("0.75x kar do", [("media", "set_speed", "0.75")]),
    ("2x var chalav", [("media", "set_speed", "2")]),
    ("speed don pat kar", [("media", "set_speed", "2")]),
    ("वेग दुप्पट कर", [("media", "set_speed", "2")]),
    ("गति दोगुनी करो", [("media", "set_speed", "2")]),
    ("वेग वाढव", [("media", "speed_up", "")]),
    ("गति घटाओ", [("media", "speed_down", "")]),
    ("speed thodi tez karo", [("media", "speed_up", "")]),
    ("speed thodi slow karo", [("media", "speed_down", "")]),
    # Quality extremes in Hinglish, bare madhe/var.
    ("sabse achhi quality kar do",
     [("media", "quality_set", "highest")]),
    ("sabse kam quality kar do",
     [("media", "quality_set", "lowest")]),
    ("best quality kar do",
     [("media", "quality_set", "highest")]),
    ("highest quality lav",
     [("media", "quality_set", "highest")]),
    ("lowest quality lav",
     [("media", "quality_set", "lowest")]),
    ("720p madhe chalav", [("media", "quality_set", "720p")]),
    ("4k var chalav", [("media", "quality_set", "4k")]),
    ("4k madhe chalav", [("media", "quality_set", "4k")]),
    ("quality auto pe rakho",
     [("media", "quality_set", "auto")]),
    ("data saver quality kar do",
     [("media", "quality_set", "lowest")]),
    # Subtitles / lyrics / audio language orders.
    ("subtitles lavun de", [("media", "subtitles_on", "")]),
    ("उपशीर्षके लाव", [("media", "subtitles_on", "")]),
    ("सबटाइटल लाव", [("media", "subtitles_on", "")]),
    ("bol band kar do", [("media", "lyrics_hide", "")]),
    ("गाण्याचे बोल दाखव", [("media", "lyrics_show", "")]),
    ("बोल लपव", [("media", "lyrics_hide", "")]),
    ("शब्द लपव", [("media", "lyrics_hide", "")]),
    ("audio hindi madhe kar",
     [("media", "audio_track", "hindi")]),
    ("audio marathi madhe kar",
     [("media", "audio_track", "marathi")]),
    ("मराठी ऑडिओ लाव", [("media", "audio_track", "marathi")]),
    ("dubbed marathi audio kar do",
     [("media", "audio_track", "marathi dubbed")]),
    # Queue current item, never a pronoun fake identity.
    ("queue madhe tak", [("media", "queue_add", "")]),
    ("queue madhe he tak", [("media", "queue_add", "")]),
    ("he queue madhe tak", [("media", "queue_add", "")]),
    ("queue madhe pudhcha tak", [("media", "queue_next", "")]),
    ("रांग रिकामी कर", [("media", "queue_clear", "")]),
    # Named playlist / liked / favourite / watch-later.
    ("Road Trip madhe add kar he gaana",
     [("media", "playlist_add", "Road Trip|")]),
    ("he gaana Road Trip madhe tak",
     [("media", "playlist_add", "Road Trip|")]),
    ("Road Trip me add kar do ye gaana",
     [("media", "playlist_add", "Road Trip|")]),
    ("liked madhe tak he gaana", [("media", "like", "")]),
    ("he gaana favourite kar", [("media", "like", "")]),
    ("he video like kar", [("media", "like", "")]),
    ("watch later madhe add kar",
     [("media", "watch_later_add", "")]),
    # Episode ordinal season+episode, barava.
    ("chautha season pahila episode lav",
     [("media", "episode_to", "S04E01")]),
    ("चौथा सीझन पहिला एपिसोड लाव",
     [("media", "episode_to", "S04E01")]),
    ("barava episode lav", [("media", "episode_to", "E12")]),
    # Cast var-vajav, casting band, PiP/mini/fullscreen.
    ("Balcony Speaker var vajav",
     [("media", "cast_to", "Balcony Speaker")]),
    ("casting band kar do", [("media", "cast_stop", "")]),
    ("pip madhe tak", [("media", "pip_on", "")]),
    ("pip madhe chalav", [("media", "pip_on", "")]),
    ("mini player band kar do",
     [("media", "miniplayer_off", "")]),
    ("mini player madhe tak",
     [("media", "miniplayer_on", "")]),
    ("मोठी स्क्रीन कर", [("media", "fullscreen_on", "")]),
    # Sleep Devanagari / dedh-taas / aadha-ghanta.
    ("वीस मिनिट स्लीप टायमर",
     [("media", "sleep_timer", "20")]),
    ("वीस मिनिटांनी बंद कर",
     [("media", "sleep_timer", "20")]),
    ("पंधरा मिनिटांनी बंद कर",
     [("media", "sleep_timer", "15")]),
    ("dedh taas sleep timer",
     [("media", "sleep_timer", "90")]),
    ("aadha ghanta sleep timer",
     [("media", "sleep_timer", "30")]),
    # Version suffix identity, download prefix, cha order.
    (f"play {TITLE} live by {ARTIST}",
     [("open", "spotify", ""),
      ("media", "spotify_search_play",
       f"{TITLE} live version by {ARTIST}")]),
    (f"play {TITLE} unplugged by {ARTIST}",
     [("open", "spotify", ""),
      ("media", "spotify_search_play",
       f"{TITLE} unplugged version by {ARTIST}")]),
    (f"{Q} live lav",
     [("open", "spotify", ""),
      ("media", "spotify_search_play",
       f"{TITLE} live version by {ARTIST}")]),
    (f"download {Q} kar do", [("media", "download", Q)]),
    (f"download {Q} kar", [("media", "download", Q)]),
    (f"{TITLE} {ARTIST} cha lav", PLAY),
    # Aur-compound current-item queue + shuffle.
    ("queue madhe tak aur shuffle on kar",
     [("media", "queue_add", ""),
      ("media", "shuffle_on", "")]),
])
def test_media13_commands_plan(command, steps):
    assert plan_steps(command) == steps, command


@pytest.mark.parametrize("command", [
    # Deferred identity is never a fake song.
    f"udya {Q} lav",
    f"nantar {Q} lav",
    "thodya velane gaana lav",
    "thodi der me gaana bajao",
    "shaam ko gaana bajana",
    "sandhyakali gaana lav",
    # Reported identity, every reporter frame.
    f"mitra mhanala {Q} lav",
    f"mitra mhanala ki {Q} lav",
    f"aai bollya {Q} lav",
    f"usne bola {Q} bajao",
    f"tyane sangitle {Q} lav",
    f"त्याने सांगितलं {Q} लाव",
    # Desire / conditional / hypothetical.
    f"mala {Q} aikaycha ahe",
    f"mujhe {Q} sunna hai",
    "jevha ad sampel tevha play kar",
    "jar buffering zala tar quality kami kar",
    "agar ad aaye to skip kar do",
    "shayad pause kar du",
    "kadachit gaana lavin",
    # Negation / ambiguous / unnamed identity.
    "volume 40 karu nako",
    "subtitles lavu nako",
    "repeat chalu kar",
    "playlist madhe add kar he",
    "speaker var vajav",
    # Contradictory aur-compound and two identities
    # under one verb plan nothing, never a fake song.
    f"pause kar do aur {Q} baja do",
    f"{Q} baja do aur pause kar do",
    f"{Q} aur {NEXT} by {ARTIST} baja do",
    f"play {Q} and {NEXT} by {ARTIST}",
])
def test_inert_media13_commands_do_not_plan(command):
    steps = plan_steps(command)
    assert not steps or all(
        s[0] not in ("media", "volume") for s in steps), \
        (command, steps)


# ------------------------------------------------------------ executor
@pytest.mark.parametrize("target,text,step,ok", [
    # Now-playing without a colon is judged on exact
    # identity: dash-remix and wrong artist never pass.
    ("play", f"evidence: now playing {TITLE} - remix "
     f"by {ARTIST}", Q, False),
    ("play", f"evidence: now playing {Q}", Q, True),
    ("play", f"evidence: now playing {TITLE} by "
     f"Someone Else", Q, False),
    # Bare-evidence buffering/ad/trailer is not named
    # playback, in either step vocabulary.
    ("spotify_search_play", f"evidence: buffering {Q}",
     Q, False),
    ("play", f"evidence: ad playing; {Q}", Q, False),
    ("play", f"evidence: sponsored; playing {Q}", Q, False),
    ("spotify_search_play",
     f"evidence: trailer playing {Q}", Q, False),
    # Pause beside an ad outside the playback form is
    # not a settled pause.
    ("pause", "evidence: paused; ad playing", TITLE, False),
    ("pause", "evidence: paused for ad", "", False),
    ("pause", "evidence: paused", "", True),
    # Speed beside loading, quality beside buffering.
    ("set_speed",
     "evidence: playback speed: 1.5x; loading", "1.5",
     False),
    ("set_speed",
     "evidence: playback speed: 1.5x; loading finished",
     "1.5", True),
    ("quality_set", "evidence: quality: 720p; buffering",
     "720p", False),
    ("quality_set",
     "evidence: quality: 720p; buffering finished",
     "720p", True),
    # Cast settled shapes; available/connecting is not.
    ("cast_to", "evidence: cast to Study TV", "Study TV",
     True),
    ("cast_to", "evidence: connected: Study TV",
     "Study TV", True),
    ("cast_to", "evidence: Study TV available",
     "Study TV", False),
    ("cast_to", "evidence: cast to Balcony Speaker",
     "Study TV", False),
    # Queue suffix / playing-next identity.
    ("queue_add", f"evidence: {Q} added to queue", Q, True),
    ("queue_add",
     f"evidence: {NEXT} by {ARTIST} added to queue",
     Q, False),
    ("queue_next", f"evidence: playing next: {Q}", Q, True),
    ("queue_next",
     f"evidence: playing next: {NEXT} by {ARTIST}",
     Q, False),
    # Download prefix identity.
    ("download", f"evidence: downloaded {Q}", Q, True),
    ("download",
     f"evidence: downloaded {NEXT} by {ARTIST}", Q, False),
    # Subtitle language/on and audio colon shapes.
    ("subtitles_language",
     "evidence: subtitle language Hindi", "hindi", True),
    ("subtitles_language",
     "evidence: subtitle language Marathi", "hindi", False),
    ("subtitles_on", "evidence: subtitles: English", "",
     True),
    ("subtitles_on", "evidence: subtitles: off", "", False),
    ("audio_track", "evidence: audio: Marathi", "marathi",
     True),
    ("audio_track", "evidence: audio: Hindi", "marathi",
     False),
    # Episode season/episode words and spaced code.
    ("episode_to",
     "evidence: now playing Season 2 Episode 3",
     "S02E03", True),
    ("episode_to",
     "evidence: now playing Season 2 Episode 4",
     "S02E03", False),
    ("episode_to", "evidence: now playing S2 E3",
     "S02E03", True),
    ("episode_to",
     "evidence: episode options: Season 2 Episode 3",
     "S02E03", False),
    # PiP / miniplayer active shapes, never cross-proof.
    ("pip_on", "evidence: PiP active", "", True),
    ("pip_on", "evidence: mini player active", "", False),
    ("miniplayer_on", "evidence: mini player active", "",
     True),
    ("miniplayer_off", "evidence: mini player off", "",
     True),
    # Sleep clock / stop-in shapes stay exact.
    ("sleep_timer", "evidence: sleep timer set for "
     "30 minutes", "30", True),
    ("sleep_timer", "evidence: sleep timer set for "
     "15 minutes", "30", False),
])
def test_executor_media13_claims(target, text, step, ok):
    assert verify(target, text, step) is ok, text


# ------------------------------------------------------------- dialogs
def _dialog(title, texts, buttons, goal="play the video"):
    return classify_dialog(
        DialogSnapshot(title=title, texts=texts,
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize(
    "title,texts,buttons,goal,kind,action,button", [
        # Generic autoplay is human unless next was asked.
        ("Autoplay", ["Next video will autoplay"],
         ["Cancel", "Play now"], "play the video",
         "autoplay_next", "human", ""),
        ("Autoplay", ["Autoplay in 5 seconds"],
         ["Play now", "Cancel"], "pause kar do",
         "autoplay_next", "human", ""),
        ("Autoplay", ["Next video will autoplay"],
         ["Cancel", "Play now"], "agla episode chalao",
         "autoplay_next", "click", "play now"),
        # Rent/buy price gates are paywall human lane,
        # even when the goal names renting.
        ("Rent", ["Rent this film"],
         ["Rent Rs 199", "Cancel"], "rent kar do movie",
         "paywall", "human", ""),
        ("Buy", ["Buy for Rs 499"], ["Buy", "Cancel"],
         "play the movie", "paywall", "human", ""),
        ("PIN", ["Parental PIN required"], ["OK", "Cancel"],
         "quality 720 kar do", "pin_entry", "human", ""),
        # HD prompt: highest goal clicks, play goal human.
        ("Data", ["Watch in HD?"],
         ["Watch in HD", "Stay in SD"],
         "quality highest kar do",
         "confirmation", "click", "watch in hd"),
        ("Data", ["Watch in HD?"],
         ["Watch in HD", "Stay in SD"], "play the video",
         "confirmation", "human", ""),
        # Quality picker full-hd / sabse-achhi goals.
        ("Quality", ["Video quality"],
         ["360p", "720p", "1080p"], "full hd kar do",
         "quality_picker", "click", "1080p"),
        ("Quality", ["Video quality"],
         ["360p", "720p", "1080p"],
         "sabse achhi quality kar do",
         "quality_picker", "click", "1080p"),
        ("Quality", ["Video quality"],
         ["360p", "720p", "1080p"], "play the video",
         "quality_picker", "human", ""),
        # Sleep picker word-number goal.
        ("Sleep timer", ["Sleep timer"],
         ["15 min", "20 min", "30 min", "Off"],
         "vis minute sleep timer",
         "sleep_timer_picker", "click", "20 min"),
        # Clear queue khali goal; play goal stays human.
        ("Queue", ["Clear queue?"], ["Clear", "Cancel"],
         "queue khali kar do", "queue_clear", "click",
         "clear"),
        ("Queue", ["Clear queue?"], ["Clear", "Cancel"],
         "play the video", "queue_clear", "human", ""),
        # Resume prompt suruvat-pasun binds restart.
        ("Continue", ["Resume playback?"],
         ["Resume", "Restart"], "suruvat pasun lav",
         "resume_prompt", "click", "restart"),
        ("Continue", ["Resume playback?"],
         ["Resume", "Restart"], "play the video",
         "resume_prompt", "human", ""),
        # Bare Skip button in an ad dialog.
        ("Ad", ["Ad playing"], ["Skip", "Visit site"],
         "jahirat sodun de", "ad_skip", "click", "skip"),
        ("Ad", ["Ad playing"], ["Skip", "Visit site"],
         "play the video", "ad_skip", "human", ""),
        # Neighbours keep their lanes.
        ("Download", ["Download over mobile data?"],
         ["Download", "Cancel"], "download the episode",
         "confirmation", "human", ""),
        ("Profile", ["Who's watching?"],
         ["Shreesh", "Kids"], "play the video",
         "profile_picker", "human", ""),
    ])
def test_media13_dialogs(title, texts, buttons, goal, kind,
                         action, button):
    decision = _dialog(title, texts, buttons, goal=goal)
    assert decision.kind == kind, title
    assert decision.action == action, title
    assert decision.button == button, title
