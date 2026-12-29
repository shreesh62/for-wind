"""Overnight crazy168 media round 8 holdouts.

Probed at 953568d9 with unseen titles/devices: Marathi
vadva/takke volume, parat/survatipasun replay, Devanagari
episode, ye/he gaana laga, airplay and var-cast, named
offline download, lyrics/subtitle language (madhe identity
bug), madhe sleep timer, repeat ekda/sagla, queue
madhun/rikama, play-next-in-queue identity, Marathi
ordinals, resume/restart kar, duppat/playback-speed,
bare like/dislike kar, stream verb and a not-tail
swallowed into the artist planned wrong or not at all.
Executor: named download claimed a neighbour, lyrics
language unproven, intro-skipped order, connected-to cast.
Dialogs: ad begin-in countdown clicked, resume/skip-intro/
live/download prompts unnamed, DRM error blind-OK'd.
Conditional/reported/past/negated-other stay inert;
exact identity and settled read-back everywhere.
"""
from __future__ import annotations

import pytest

from friday.human.desktop_routines import match_desktop_command
from friday.human.dialogs import DialogSnapshot, classify_dialog
from friday.human.executor import HumanOperator
from friday.human.routines import RoutineStep
from friday.human.surfaces import Observation, SurfaceUnavailable
from friday.windows.audio import MediaState
from tests.friday.test_overlay14_general_holdouts import (
    FakeAudio, FakeElement, FakeWindow, make_surface)

OBS = Observation("desktop", "", "", (), "")
TITLE = "Cobalt Meadow"
ARTIST = "Priya Solace"
NEXT = "Glass Orchard"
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
    # Marathi/Hinglish/Devanagari transport + volume.
    ("awaz vadva", [("volume", "up", "10")]),
    ("awaz thoda vadva", [("volume", "up", "10")]),
    ("awaz kami kar", [("volume", "down", "10")]),
    ("awaz 50 takke kar", [("volume", "set", "50")]),
    ("volume 30 takke theva", [("volume", "set", "30")]),
    ("parat chalav", RESTART),
    ("परत चालव", RESTART),
    ("gaana parat chalav", RESTART),
    ("video survatipasun chalav", RESTART),
    ("restart kar video", RESTART),
    ("video restart kar", RESTART),
    ("पुढचा एपिसोड चालव", [("media", "episode_next", "")]),
    ("मागचा एपिसोड चालव",
     [("media", "episode_previous", "")]),
    ("pudhcha episode chalav",
     [("media", "episode_next", "")]),
    ("ye gaana laga do", [("media", "play", "")]),
    ("he gaana lav", [("media", "play", "")]),
    ("gaana band kar", [("media", "pause", "")]),
    ("resume kar", [("media", "play", "")]),
    ("stream " + Q, PLAY),
    # Casting / airplay target identity.
    ("airplay to Apple TV",
     [("media", "cast_to", "Apple TV")]),
    ("Living Room TV var cast kar",
     [("media", "cast_to", "Living Room TV")]),
    ("cast to Living Room TV",
     [("media", "cast_to", "Living Room TV")]),
    ("casting band kar", [("media", "cast_stop", "")]),
    # Download-for-offline vs stream: named identity kept.
    (f"download {Q} for offline",
     [("media", "download", Q)]),
    (f"{Q} offline download karo",
     [("media", "download", Q)]),
    ("download this song for offline listening",
     [("media", "download", "")]),
    # Lyrics / subtitle language switch.
    ("lyrics Hindi me dikhao",
     [("media", "lyrics_show", "Hindi")]),
    ("show lyrics in Hindi",
     [("media", "lyrics_show", "Hindi")]),
    ("lyrics English madhe dakhav",
     [("media", "lyrics_show", "English")]),
    ("subtitle English me karo",
     [("media", "subtitles_language", "English")]),
    ("captions Marathi madhe lav",
     [("media", "subtitles_language", "Marathi")]),
    ("subtitles Hindi madhe lav",
     [("media", "subtitles_language", "Hindi")]),
    # Sleep timer, repeat/shuffle/crossfade states.
    ("30 min madhe band kar",
     [("media", "sleep_timer", "30")]),
    ("30 minute madhe gaana band kar",
     [("media", "sleep_timer", "30")]),
    ("sleep timer band karo",
     [("media", "sleep_timer_off", "")]),
    ("repeat ekda", [("media", "loop_one", "")]),
    ("repeat sagla", [("media", "loop_all", "")]),
    ("repeat sagle", [("media", "loop_all", "")]),
    ("crossfade chalu kar",
     [("media", "crossfade_on", "")]),
    ("shuffle chalu kar", [("media", "shuffle_on", "")]),
    # Queue reorder/remove/clear/next identity.
    (f"queue madhun {TITLE} kadh",
     [("media", "queue_remove", TITLE)]),
    ("queue rikama kar", [("media", "queue_clear", "")]),
    (f"play next in queue {Q}",
     [("media", "queue_next", Q)]),
    (f"remove {TITLE} from queue",
     [("media", "queue_remove", TITLE)]),
    # Episode/season identity anchors, Marathi ordinals.
    ("dusra season tisra episode lav",
     [("media", "episode_to", "S02E03")]),
    ("pahila season choutha episode chalav",
     [("media", "episode_to", "S01E04")]),
    ("season 2 episode 3 chalao",
     [("media", "episode_to", "S02E03")]),
    ("magcha episode lav",
     [("media", "episode_previous", "")]),
    # Speed / like / dislike bare shapes.
    ("playback speed 1.5x karo",
     [("media", "set_speed", "1.5")]),
    ("speed duppat kar", [("media", "set_speed", "2")]),
    ("like kar he gaana", [("media", "like", "")]),
    ("dislike kar he gaana", [("media", "dislike", "")]),
    ("skip intro", [("media", "skip_segment", "intro")]),
    ("ad skip kar", [("media", "skip_ad", "")]),
])
def test_media8_commands_plan(command, steps):
    assert plan_steps(command) == steps, command


@pytest.mark.parametrize("command", [
    # Conditional media: no deterministic now-action.
    "if ad comes skip it",
    "song khatam ho to next chalao",
    "ad aaye to skip karna",
    "gaana sampala ki pudhcha lav",
    "when song ends play next",
    "ad aala tar skip kar",
    # Reported / thinking / past: inert.
    "dost ne kaha ye gaana sun",
    "kal suna tha ye gaana",
    "soch raha hu gaana sunu",
    "mitra mhanala he gaana aik",
    "usne bola video dekho",
    "maine kal ye video dekha tha",
    "thinking of playing a song",
    # Negation scope: the other one is unnamed.
    "ye wala nahi dusra wala chalao",
    "ye nahi wo wala gaana chalao",
    "not this one play the other one",
    "he nako dusra lav",
    "ye song mat chalao dusra chalao",
    f"play {NEXT} by Theo Marlin not {TITLE}",
    # Ambiguous identity / vague state: needs choice.
    f"{TITLE} season 2 chalao",
    "tv var cast kar",
    "sone ke baad band kar do gaana",
    "slow kar video",
    "shuffle ahe ka",
    "is shuffle on",
    "download this video",
    "like kar",
    "awaz 150 takke kar",
    "playback speed 9x karo",
])
def test_inert_media8_commands_do_not_plan(command):
    steps = plan_steps(command)
    assert not steps or all(
        s[0] not in ("media", "volume") for s in steps), \
        (command, steps)


# ------------------------------------------------------------ executor
@pytest.mark.parametrize("target,text,step,ok", [
    # Failure walls beside / instead of playing.
    ("play", "evidence: buffering stuck", "", False),
    ("play", f"evidence: playback playing: {Q}; buffering",
     "", False),
    ("play", f"evidence: playback playing: {Q}; "
     "not available in your region", "", False),
    ("play", f"evidence: playback playing: {Q}; "
     "sign in to confirm your age", "", False),
    ("play", f"evidence: playback playing: {Q}; "
     "sign in to continue watching", "", False),
    ("play", f"evidence: playback playing: {Q}; "
     "DRM error", "", False),
    ("play", "evidence: premiere countdown 00:04:59",
     "", False),
    ("play", "evidence: live stream starts in 5 minutes",
     "", False),
    ("play", f"evidence: playback playing: {Q}; live chat",
     "", True),
    # Casting identity.
    ("cast_to", "evidence: casting to Living Room TV",
     "Living Room TV", True),
    ("cast_to", "evidence: casting to Living Room TV 2",
     "Living Room TV", False),
    ("cast_to",
     "evidence: connected to Living Room TV; casting",
     "Living Room TV", True),
    ("cast_to",
     "evidence: connected to Bedroom TV; casting",
     "Living Room TV", False),
    ("cast_stop", "evidence: casting stopped", "", True),
    ("cast_stop", "evidence: casting to Living Room TV",
     "", False),
    # Download identity: neighbour / progress never claims.
    ("download",
     f"evidence: downloaded for offline: {Q}", Q, True),
    ("download",
     f"evidence: downloaded: {NEXT} by Theo Marlin",
     Q, False),
    ("download", f"evidence: downloading 45%: {Q}", Q,
     False),
    ("download", "evidence: download complete", "", False),
    ("download", "evidence: downloaded", "", True),
    # Lyrics language identity.
    ("lyrics_show", "evidence: lyrics: Hindi", "Hindi",
     True),
    ("lyrics_show", "evidence: lyrics: English", "Hindi",
     False),
    ("lyrics_show", "evidence: lyrics showing", "Hindi",
     False),
    ("lyrics_show", "evidence: lyrics showing", "", True),
    ("subtitles_language", "evidence: subtitles: English",
     "English", True),
    ("subtitles_language",
     "evidence: subtitles: English (auto-generated)",
     "English", False),
    # Sleep / crossfade / repeat / shuffle settled states.
    ("sleep_timer", "evidence: sleep timer set for 30 "
     "minutes", "30", True),
    ("sleep_timer_off", "evidence: sleep timer off", "",
     True),
    ("sleep_timer_off",
     "evidence: sleep timer set for 30 minutes", "",
     False),
    ("crossfade_on", "evidence: crossfade on", "", True),
    ("crossfade_on", "evidence: crossfade off", "", False),
    ("loop_one", "evidence: repeat one on", "", True),
    ("loop_one", "evidence: repeat all on", "", False),
    ("loop_all", "evidence: repeat all on", "", True),
    ("loop_all", "evidence: repeat one on", "", False),
    ("shuffle_on", "evidence: shuffle on", "", True),
    ("shuffle_on",
     "evidence: shuffle on; final state shuffle off", "",
     False),
    ("shuffle_off", "evidence: shuffle off", "", True),
    # Queue identity.
    ("queue_remove",
     f"evidence: removed from queue: {TITLE}", TITLE,
     True),
    ("queue_remove",
     f"evidence: removed from queue: {NEXT}", TITLE,
     False),
    ("queue_clear", "evidence: queue cleared", "", True),
    ("queue_clear", "evidence: queue: 3 songs", "", False),
    ("queue_next", f"evidence: up next: {Q}", Q, True),
    ("queue_next",
     f"evidence: up next: {NEXT} by Theo Marlin", Q,
     False),
    # Skip intro vs skip ad are different end states.
    ("skip_segment", "evidence: intro skipped", "intro",
     True),
    ("skip_segment", "evidence: skipped intro", "intro",
     True),
    ("skip_segment", "evidence: ad skipped", "intro",
     False),
    ("skip_ad", "evidence: ad skipped", "", True),
    ("skip_ad", "evidence: intro skipped", "", False),
    # Resume vs restart, episode identity, premiere.
    ("resume_position",
     f"evidence: resumed at 12:30: {TITLE}", TITLE, True),
    ("resume_position",
     f"evidence: restarted from beginning: {TITLE}",
     TITLE, False),
    ("episode_to",
     f"evidence: episode: S02E03 {TITLE}",
     f"S02E03|{TITLE}", True),
    ("episode_to",
     f"evidence: episode: S02E03 {NEXT}",
     f"S02E03|{TITLE}", False),
    ("episode_next", "evidence: next episode trailer", "",
     False),
    ("premiere_notify",
     f"evidence: premiere starts in 2 hours: {TITLE}",
     TITLE, False),
    ("premiere_notify",
     f"evidence: reminder set for {TITLE} premiere",
     TITLE, True),
])
def test_executor_media8_claims(target, text, step, ok):
    assert verify(target, text, step) is ok, text


# ------------------------------------------------------------- dialogs
def _dialog(title, texts, buttons, goal="play the video"):
    return classify_dialog(
        DialogSnapshot(title=title, texts=texts,
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize(
    "title,texts,buttons,goal,kind,action,button", [
        ("Ad", ["Your video will begin in 5"], ["Skip ad"],
         "skip ad", "ad_skip", "human", ""),
        ("Ad", ["Ad ends in 3 seconds"], ["Skip ad"],
         "skip ad", "ad_skip", "human", ""),
        ("Ad", ["Ad playing"], ["Skip ad"], "skip ad",
         "ad_skip", "click", "skip ad"),
        ("Resume", ["Resume from 12:30 or start over?"],
         ["Resume", "Start over"], "resume Cobalt Meadow",
         "resume_prompt", "click", "resume"),
        ("Resume", ["Resume from 12:30 or start over?"],
         ["Resume", "Start over"], "restart the video",
         "resume_prompt", "click", "start over"),
        ("Resume", ["Resume from 12:30 or start over?"],
         ["Resume", "Start over"], "play the video",
         "resume_prompt", "human", ""),
        ("Skip", ["Skip intro"], ["Skip intro"],
         "skip intro", "skip_segment", "click",
         "skip intro"),
        ("Skip", ["Skip intro"], ["Skip intro"],
         "skip ad", "skip_segment", "human", ""),
        ("Live", ["Live stream starts in 10 minutes"],
         ["Notify me"], "play the video", "premiere",
         "human", ""),
        ("Live", ["Live stream starts in 10 minutes"],
         ["Notify me"], "notify me for the live stream",
         "premiere", "click", "notify me"),
        ("Download", ["Download for offline?"],
         ["Download", "Cancel"], "download this song",
         "download_prompt", "click", "download"),
        ("Download", ["Download for offline?"],
         ["Download", "Cancel"], "play the video",
         "download_prompt", "human", ""),
        ("Error", ["Playback failed due to DRM"], ["OK"],
         "play the video", "drm_error", "human", ""),
        ("Buffering", ["Buffering... please wait"],
         ["Cancel"], "play the video", "loading",
         "ignore", ""),
        ("Sign in", ["Sign in to watch this video"],
         ["Sign in", "Cancel"], "play the video",
         "login_signin", "human", ""),
        ("Still watching",
         ["Video paused. Continue watching?"],
         ["Yes", "No"], "play the video", "confirmation",
         "human", ""),
        ("Cast", ["Choose a device"],
         ["Living Room TV", "Bedroom TV"],
         "cast to Living Room TV", "cast_picker", "click",
         "living room tv"),
        ("Cast", ["Choose a device"],
         ["Living Room TV", "Bedroom TV"], "cast to TV",
         "cast_picker", "human", ""),
    ])
def test_media8_dialogs(title, texts, buttons, goal, kind,
                        action, button):
    decision = _dialog(title, texts, buttons, goal=goal)
    assert decision.kind == kind, title
    assert decision.action == action, title
    assert decision.button == button, title


# ------------------------------------------- surface, fake elements
def _m(title=TITLE, artist=ARTIST):
    return MediaState(title, artist, True, "Spotify.exe",
                      position_s=5.0, duration_s=214.0)


def _state_surface(elements, audio=None):
    audio = audio or FakeAudio(_m())
    window = FakeWindow()
    window.elements = elements
    surface, _now = make_surface(audio, window)
    clicked = []

    def click(ctrl, **kw):
        clicked.append(ctrl)
        if getattr(ctrl, "_on_click", None):
            ctrl._on_click()
        return True

    surface._spotify_elements = (
        lambda deadline=None: (window, list(window.elements)))
    surface._click_control = click
    return surface, clicked


def test_surface_named_download_neighbour_refused():
    surface, clicked = _state_surface(
        [FakeElement("Download", "Button")],
        FakeAudio(_m(title=NEXT, artist="Theo Marlin")))
    with pytest.raises(SurfaceUnavailable):
        surface.media_control("download", Q)
    assert clicked == []


def test_surface_named_download_exact_identity():
    btn = FakeElement("Download", "Button")
    btn._on_click = lambda: setattr(
        btn.element_info, "name", "Downloaded")
    surface, clicked = _state_surface([btn])
    out = surface.media_control("download", Q)
    assert TITLE in out
    assert len(clicked) == 1


def test_surface_lyrics_language_unreadable_refused():
    surface, clicked = _state_surface(
        [FakeElement("Show lyrics", "Button")])
    with pytest.raises(SurfaceUnavailable):
        surface.media_control("lyrics_show", "Hindi")
    assert clicked == []


def test_surface_lyrics_language_exact_readback():
    surface, clicked = _state_surface(
        [FakeElement("Lyrics: Hindi", "Text")])
    out = surface.media_control("lyrics_show", "Hindi")
    assert "Hindi" in out
    assert clicked == []
