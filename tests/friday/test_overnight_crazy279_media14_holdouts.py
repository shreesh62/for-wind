"""Overnight crazy279 media round 14 holdouts.

Probed at 9998d635 with unseen titles/devices: hold/
dabao/rok-ke/pause-pe transport, seek ne/ghe tails and
pav minute, second-skip and hisse/shuru-se seek-to,
volume pe-rakho and Devanagari panchvis, speed guna/
sava-pat/barabar/jaldi-dheere/veg manner, quality
changli/resolution/pe-daal, subtitle madhe-dakhav and
karun/kadhun-tak tails, queue shevti/suruvatila (a fake
"shevti" queue identity), season-cha episode, cast/PiP/
fullscreen karun-tak and chhoti/purna screen, sleep
panchvis/taasane, curly-quoted identity (a trailing
quote in the artist), pause-karke compound, undislike
and watch-later karun-tak/daal/save-for-later, dubbed
madhe, bare premiere athvan, resume-where-left,
lav-root variants (lava/lagav/vajva/sunav/bajav/
lavun-tak) planning nothing, named-playlist plus named
track in both orders and a digit twin, and shuffle/
repeat/loop karun-tak/thev/madhe.  Deferred kadhi-tari/
ek-divas/weekday/aaj-ratri-shaam frames became fake
songs.  Executor: skipped-ad order, episode-of-season
words, quality HD/selected suffix, bare watch-later
removal, added-to-<playlist> twin identity, stop-in
sleep and download-complete suffix were unproven, while
countdown/available/up-next neighbours stay false.
Dialogs: next-episode Play-next blind-cancelled as
unknown, up-next episode identity ignored, ardha-taas
sleep picker, where-left resume goal, changli quality
goal, download-in-HD prompt and skip-kar ad goal.
"""
from __future__ import annotations

import pytest

from friday.human.desktop_routines import match_desktop_command
from friday.human.dialogs import DialogSnapshot, classify_dialog
from friday.human.executor import HumanOperator
from friday.human.routines import RoutineStep
from friday.human.surfaces import Observation

OBS = Observation("desktop", "", "", (), "")
TITLE = "Amber Falls"
ARTIST = "Nina Hart"
NEXT = "Velvet Static"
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
    # Transport hold / dabao / rok-ke / pause-pe / zara.
    ("hold kar video", [("media", "pause", "")]),
    ("video hold pe rakho", [("media", "pause", "")]),
    ("gaana rok ke rakho", [("media", "pause", "")]),
    ("pause pe daal do", [("media", "pause", "")]),
    ("play dabao", [("media", "play", "")]),
    ("play button dabao", [("media", "play", "")]),
    ("resume dabao", [("media", "play", "")]),
    ("video rok do zara", [("media", "pause", "")]),
    ("gaana thamba zara", [("media", "pause", "")]),
    ("thoda sa ruko na", [("media", "pause", "")]),
    # Seek ne/ghe tails, pav, second-skip, seek-to.
    ("दहा सेकंद पुढे ने", [("media", "seek_forward", "10")]),
    ("पाच मिनिट मागे ने", [("media", "seek_back", "300")]),
    ("vis second pudhe ne",
     [("media", "seek_forward", "20")]),
    ("pach minute mage ghe",
     [("media", "seek_back", "300")]),
    ("pav minute mage", [("media", "seek_back", "15")]),
    ("pav minute pudhe", [("media", "seek_forward", "15")]),
    ("10 second skip kar do",
     [("media", "seek_forward", "10")]),
    ("das second skip karo",
     [("media", "seek_forward", "10")]),
    ("do minute wale hisse pe jao",
     [("media", "seek_to", "120")]),
    ("shuru se dus minute pe jao",
     [("media", "seek_to", "600")]),
    # Volume word levels pe-rakho / Devanagari panchvis.
    ("awaz tees pe rakho", [("volume", "set", "30")]),
    ("आवाज पंचवीस ठेव", [("volume", "set", "25")]),
    ("volume panchvis kar do", [("volume", "set", "25")]),
    ("awaz pachas pe rakho", [("volume", "set", "50")]),
    # Speed guna / sava-pat / barabar / manner / veg.
    ("speed dedh guna kar", [("media", "set_speed", "1.5")]),
    ("speed sava pat kar",
     [("media", "set_speed", "1.25")]),
    ("speed teen guna kar do",
     [("media", "set_speed", "3")]),
    ("1.25 var thev", [("media", "set_speed", "1.25")]),
    ("speed barabar kar do", [("media", "set_speed", "1")]),
    ("गती सामान्य कर", [("media", "set_speed", "1")]),
    ("video jaldi chalao", [("media", "speed_up", "")]),
    ("video dheere chalao", [("media", "speed_down", "")]),
    ("veg kami kar", [("media", "speed_down", "")]),
    ("veg jast kar", [("media", "speed_up", "")]),
    # Quality changli / resolution / pe-daal.
    ("quality ekdam changli kar",
     [("media", "quality_set", "highest")]),
    ("सर्वात चांगली क्वालिटी कर",
     [("media", "quality_set", "highest")]),
    ("resolution 1080 kar do",
     [("media", "quality_set", "1080p")]),
    ("quality 360 pe daal do",
     [("media", "quality_set", "360p")]),
    # Subtitles madhe-dakhav / karun-kadhun tak tails.
    ("subtitles hindi madhe dakhav",
     [("media", "subtitles_language", "hindi")]),
    ("marathi subtitles dakhav",
     [("media", "subtitles_language", "marathi")]),
    ("captions band karun tak",
     [("media", "subtitles_off", "")]),
    ("subtitles kadhun taka",
     [("media", "subtitles_off", "")]),
    # Queue position: shevti end, suruvatila front.
    ("he gaana queue chya shevti tak",
     [("media", "queue_add", "")]),
    ("queue madhe shevti tak",
     [("media", "queue_add", "")]),
    ("he gaana queue chya suruvatila tak",
     [("media", "queue_next", "")]),
    # Episode season-cha, pahila punha, agla auto.
    ("season teen cha dusra episode lav",
     [("media", "episode_to", "S03E02")]),
    ("pahila episode punha lav",
     [("media", "episode_to", "E01")]),
    ("agla episode auto lav",
     [("media", "episode_next", "")]),
    # Cast/PiP/fullscreen tails, chhoti/purna screen.
    ("cast band karun tak", [("media", "cast_stop", "")]),
    ("pip band karun tak", [("media", "pip_off", "")]),
    ("chhoti screen madhe tak", [("media", "pip_on", "")]),
    ("purna screen kar", [("media", "fullscreen_on", "")]),
    ("full screen kadhun tak",
     [("media", "fullscreen_off", "")]),
    # Sleep panchvis / taasane / Devanagari jhop.
    ("panchvis minute sleep timer",
     [("media", "sleep_timer", "25")]),
    ("ardha taasane band kar",
     [("media", "sleep_timer", "30")]),
    ("ek taasane band kar do",
     [("media", "sleep_timer", "60")]),
    ("झोप टायमर तीस मिनिट",
     [("media", "sleep_timer", "30")]),
    # Curly-quoted identity is exact, no quote tail.
    (f"“{Q}” lav", PLAY),
    (f"play “{Q}”", PLAY),
    # Pause-first karke/karun compound holds sibling.
    ("pause karke volume badhao",
     [("media", "pause", ""), ("volume", "up", "10")]),
    ("pause karun volume kami kar",
     [("media", "pause", ""), ("volume", "down", "10")]),
    # Undislike / like removal karun-kadhun tails.
    ("dislike kadhun tak", [("media", "undislike", "")]),
    ("dislike hata do", [("media", "undislike", "")]),
    ("he gaana undislike kar",
     [("media", "undislike", "")]),
    ("like kadhun taka", [("media", "unlike", "")]),
    ("he gaana dislike karun tak",
     [("media", "dislike", "")]),
    # Watch-later removal / daal / save-for-later.
    ("watch later madhun kadhun tak",
     [("media", "watch_later_remove", "")]),
    ("watch later me daal do ye video",
     [("media", "watch_later_add", "")]),
    ("baad me dekhne ke liye save kar",
     [("media", "watch_later_add", "")]),
    ("nantar baghnyasathi save kar",
     [("media", "watch_later_add", "")]),
    # Dubbed madhe, bare premiere, resume-where-left.
    ("hindi dubbed madhe chalav",
     [("media", "audio_track", "hindi dubbed")]),
    ("premiere chi athvan lav",
     [("media", "premiere_notify", "")]),
    ("jithun sodla tithun chalu kar",
     [("media", "resume_position", "")]),
    ("jaha chhoda tha wahi se chalao",
     [("media", "resume_position", "")]),
    ("wahi se resume kar do jaha ruka tha",
     [("media", "resume_position", "")]),
    # Lav-root variants name the same exact track.
    (f"{Q} lavun tak", PLAY),
    (f"{Q} lava", PLAY),
    (f"{Q} lagav", PLAY),
    (f"{Q} vajva", PLAY),
    (f"{Q} sunav", PLAY),
    (f"{Q} bajav", PLAY),
    # Named playlist + named track, both orders, twin.
    (f"{Q} Road Trip madhe tak",
     [("media", "playlist_add", f"Road Trip|{Q}")]),
    (f"Road Trip madhe {Q} tak",
     [("media", "playlist_add", f"Road Trip|{Q}")]),
    (f"Road Trip 2 madhe {Q} tak",
     [("media", "playlist_add", f"Road Trip 2|{Q}")]),
    # Shuffle/repeat/loop karun-tak, thev, madhe.
    ("shuffle band karun tak",
     [("media", "shuffle_off", "")]),
    ("repeat band karun tak", [("media", "loop_off", "")]),
    ("repeat ekda thev", [("media", "loop_one", "")]),
    ("shuffle chalu thev", [("media", "shuffle_on", "")]),
    ("he gaana loop madhe tak", [("media", "loop_one", "")]),
    ("he gaana parat parat lav",
     [("media", "loop_one", "")]),
])
def test_media14_commands_plan(command, steps):
    assert plan_steps(command) == steps, command


@pytest.mark.parametrize("command", [
    # Deferred someday/weekday/time-of-day identity is
    # never a fake song named after the frame.
    f"kadhi tari {Q} lav",
    f"ek divas {Q} lav",
    f"somvari {Q} lav",
    f"monday ko {Q} bajana",
    f"aaj ratri {Q} lav",
    f"aaj shaam {Q} bajao",
    f"kal subah {Q} bajana",
    # Reported / desire / conditional stay inert.
    f"baba mhanale {Q} lav",
    f"dost ne kaha tha {Q} bajao",
    f"mala {Q} aikaychi ichha ahe",
    f"jevha mi yein tevha {Q} lav",
    "ti mhanali pause kar",
    # Past/desire lav roots are not imperatives.
    f"{Q} lavla",
    f"{Q} lavto",
    f"{Q} lavaycha ahe",
    # Ambiguous rung / unnamed identity stays unplanned.
    "quality vadva",
    "quality kami kar",
    "shevtcha episode lav",
    "tv var pathav he video",
    f"{Q} playlist madhe tak",
    "ek second ruko",
])
def test_inert_media14_commands_do_not_plan(command):
    steps = plan_steps(command)
    assert not steps or all(
        s[0] not in ("media", "volume") for s in steps), \
        (command, steps)


# ------------------------------------------------------------ executor
@pytest.mark.parametrize("target,text,step,ok", [
    # Ad skip order; countdown/button/intro never pass.
    ("skip_ad", "evidence: skipped ad", "", True),
    ("skip_ad", "evidence: ad skipped", "", True),
    ("skip_ad", "evidence: skip ad button", "", False),
    ("skip_ad", "evidence: ad will skip in 5 seconds",
     "", False),
    ("skip_ad", "evidence: intro skipped", "", False),
    # Episode-of-season words; up-next is not playing.
    ("episode_to",
     "evidence: playing episode 3 of season 2",
     "S02E03", True),
    ("episode_to",
     "evidence: playing episode 4 of season 2",
     "S02E03", False),
    ("episode_to", "evidence: next episode S02E03",
     "S02E03", False),
    ("episode_to", "evidence: up next: S02E03",
     "S02E03", False),
    # Quality HD/selected suffix; available is not set.
    ("quality_set", "evidence: 720p HD", "720p", True),
    ("quality_set", "evidence: quality 720p selected",
     "720p", True),
    ("quality_set", "evidence: 720p available",
     "720p", False),
    ("quality_set", "evidence: 1080p HD", "720p", False),
    # Bare watch-later removal; named needs identity.
    ("watch_later_remove",
     "evidence: removed from watch later", "", True),
    ("watch_later_remove",
     f"evidence: removed from watch later: {Q}", Q, True),
    ("watch_later_remove",
     f"evidence: removed from watch later: "
     f"{NEXT} by {ARTIST}", Q, False),
    # Playlist twin identity, added-to-<name> shape.
    ("playlist_add", "evidence: added to Road Trip",
     "Road Trip|", True),
    ("playlist_add", "evidence: added to Road Trip 2",
     "Road Trip|", False),
    ("playlist_add", "evidence: added to Road Trip",
     "Road Trip 2|", False),
    ("playlist_add", "evidence: added to Road Trip 2",
     "Road Trip 2|", True),
    # Sleep stop-in shape stays exact.
    ("sleep_timer", "evidence: will stop in 30 minutes",
     "30", True),
    ("sleep_timer", "evidence: will stop in 15 minutes",
     "30", False),
    # Download-complete suffix identity.
    ("download", f"evidence: {Q} download complete",
     Q, True),
    ("download",
     f"evidence: {NEXT} by {ARTIST} download complete",
     Q, False),
    ("download", "evidence: download complete", "", False),
    # Named play wrong-title veto neighbours.
    ("play", f"evidence: playing {TITLE} by Someone Else",
     Q, False),
    ("play", f"evidence: {Q} is playing", Q, True),
    ("spotify_search_play",
     f"evidence: search results for {Q}", Q, False),
])
def test_executor_media14_claims(target, text, step, ok):
    assert verify(target, text, step) is ok, text


# ------------------------------------------------------------- dialogs
def _dialog(title, texts, buttons, goal="play the video"):
    return classify_dialog(
        DialogSnapshot(title=title, texts=texts,
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize(
    "title,texts,buttons,goal,kind,action,button", [
        # Next-episode Play-next binds the next goal;
        # a pause goal never advances or blind-cancels.
        ("Next episode", ["Next episode in 10 seconds"],
         ["Play next", "Cancel"], "pudhcha episode lav",
         "autoplay_next", "click", "play next"),
        ("Next episode", ["Next episode in 10 seconds"],
         ["Play next", "Cancel"], "pause kar do",
         "autoplay_next", "human", ""),
        # Up-next identity: wrong episode goal is human,
        # the named episode clicks, pause stays human.
        ("Next episode", ["Up next S02E04"],
         ["Play", "Cancel"], "episode teen lav",
         "autoplay_next", "human", ""),
        ("Next episode", ["Up next S02E04"],
         ["Play", "Cancel"], "S02E04 lav",
         "autoplay_next", "click", "play"),
        ("Next episode", ["Up next S02E04"],
         ["Play", "Cancel"], "pause kar do",
         "autoplay_next", "human", ""),
        # Ad skip-kar/sodun goals click the exact button;
        # a countdown still waits.
        ("Ad", ["Ad playing"], ["Skip ad", "Visit"],
         "skip kar do ad", "ad_skip", "click", "skip ad"),
        ("Ad", ["Ad playing"], ["Skip ad", "Visit"],
         "ad sodun de", "ad_skip", "click", "skip ad"),
        ("Ad", ["Ad ends in 5"], ["Skip ad", "Visit"],
         "jahirat skip kar", "ad_skip", "human", ""),
        # Sleep picker fraction-taas goals.
        ("Sleep", ["Sleep timer"], ["15 min", "30 min"],
         "ardha taas sleep timer",
         "sleep_timer_picker", "click", "30 min"),
        ("Sleep", ["Sleep timer"],
         ["30 min", "60 min", "90 min"],
         "dedh taas sleep timer",
         "sleep_timer_picker", "click", "90 min"),
        # Resume where-left goals click Resume.
        ("Resume", ["Continue watching?"],
         ["Resume", "Start over"],
         "jithun sodla tithun chalu kar",
         "resume_prompt", "click", "resume"),
        ("Resume", ["Continue watching?"],
         ["Resume", "Start over"],
         "jaha chhoda tha wahi se chalao",
         "resume_prompt", "click", "resume"),
        # Changli quality goal names the top choice.
        ("Quality", ["Video quality"],
         ["360p", "720p", "1080p"],
         "quality ekdam changli kar",
         "quality_picker", "click", "1080p"),
        # Download-in-HD prompt binds download goal only.
        ("Download", ["Download in HD?"],
         ["Download", "Cancel"], "download kar do",
         "download_prompt", "click", "download"),
        ("Download", ["Download in HD?"],
         ["Download", "Cancel"], "play the video",
         "download_prompt", "human", ""),
        # Playlist twin picker stays exact.
        ("Playlist", ["Add to playlist"],
         ["Road Trip", "Road Trip 2"],
         "Road Trip 2 madhe tak",
         "playlist_picker", "click", "road trip 2"),
    ])
def test_media14_dialogs(title, texts, buttons, goal, kind,
                         action, button):
    decision = _dialog(title, texts, buttons, goal=goal)
    assert decision.kind == kind, title
    assert decision.action == action, title
    assert decision.button == button, title
