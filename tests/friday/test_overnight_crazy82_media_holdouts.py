"""Overnight crazy82 media round 4 holdouts.

Probed at 3347e965 with unseen titles/devices: queue,
autoplay, crossfade/gapless, lyrics/karaoke, subtitles,
audio-output, cast, miniplayer/PiP, like/dislike/save,
playlist create/add, resume-position, live-edge, premiere
notify and exact-chapter commands planned nothing (or
opened an app called "queue"/"lyrics"); the executor
accepted a premiere countdown and a seek-disabled live
stream as playing/seek proof; liked/library badge rows
outranked the plain exact row; premiere and duplicate-
playlist dialogs were dismissed/guessed.  Every claim
below needs exact title/state/device/language read-back;
a bare button label, a picker listing, a countdown or a
neighbour identity is never the end state.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from friday.human.desktop_routines import match_desktop_command
from friday.human.dialogs import DialogSnapshot, classify_dialog
from friday.human.executor import HumanOperator
from friday.human.routines import RoutineStep
from friday.human.surfaces import (
    DesktopSurface, Observation, SurfaceUnavailable)
from friday.windows.audio import MediaState
from tests.friday.test_overlay14_general_holdouts import (
    FakeAudio, FakeElement, FakeWindow, make_surface)

OBS = Observation("desktop", "", "", (), "")
TITLE = "Velvet Cartographer"
ARTIST = "Nadia Fern"
NEXT = "Glass Orchard"
NEXT_ARTIST = "Theo Marlin"


def m(title=TITLE, artist=ARTIST, pos=5.0, dur=214.0,
      playing=True):
    return MediaState(
        title, artist, playing, "Spotify.exe",
        position_s=pos, duration_s=dur)


def verify(target, text, step_text=""):
    step = RoutineStep("media", target, text=step_text)
    return HumanOperator._verify_os_action(
        step, OBS, OBS, text)[0]


def plan_steps(command):
    plan = match_desktop_command(command)
    if plan is None:
        return None
    return [(s.action, s.target, s.text) for s in plan.steps]


# ------------------------------------------------------------- planner
@pytest.mark.parametrize("command,target,text", [
    ("add Velvet Cartographer by Nadia Fern to queue",
     "queue_add", "Velvet Cartographer by Nadia Fern"),
    ("add this song to queue", "queue_add", ""),
    ("queue this song", "queue_add", ""),
    ("ye gaana queue me add karo", "queue_add", ""),
    ("play Velvet Cartographer by Nadia Fern next",
     "queue_next", "Velvet Cartographer by Nadia Fern"),
    ("play this song next", "queue_next", ""),
    ("what is up next", "up_next", ""),
    ("up next kya hai", "up_next", ""),
    ("show queue", "queue_show", ""),
    ("queue dikhao", "queue_show", ""),
    ("turn autoplay off", "autoplay_off", ""),
    ("autoplay band karo", "autoplay_off", ""),
    ("autoplay on karo", "autoplay_on", ""),
    ("turn crossfade on", "crossfade_on", ""),
    ("crossfade 6 seconds karo", "crossfade_on", "6"),
    ("crossfade off karo", "crossfade_off", ""),
    ("gapless playback on karo", "gapless_on", ""),
    ("turn gapless off", "gapless_off", ""),
    ("show lyrics", "lyrics_show", ""),
    ("lyrics dikhao", "lyrics_show", ""),
    ("hide lyrics", "lyrics_hide", ""),
    ("lyrics band karo", "lyrics_hide", ""),
    ("karaoke mode on karo", "karaoke_on", ""),
    ("turn karaoke off", "karaoke_off", ""),
    ("turn subtitles on", "subtitles_on", ""),
    ("captions on karo", "subtitles_on", ""),
    ("subtitles off karo", "subtitles_off", ""),
    ("set subtitles to Hindi", "subtitles_language", "Hindi"),
    ("subtitles Hindi me karo", "subtitles_language", "Hindi"),
    ("set captions to English (auto-generated)",
     "subtitles_language", "English (auto-generated)"),
    ("switch audio output to Studio Headphones",
     "audio_output", "Studio Headphones"),
    ("audio output Balcony Speaker par karo",
     "audio_output", "Balcony Speaker"),
    ("cast to Balcony Speaker", "cast_to", "Balcony Speaker"),
    ("Balcony Speaker par cast karo",
     "cast_to", "Balcony Speaker"),
    ("stop casting", "cast_stop", ""),
    ("cast band karo", "cast_stop", ""),
    ("miniplayer on karo", "miniplayer_on", ""),
    ("close miniplayer", "miniplayer_off", ""),
    ("picture in picture on karo", "pip_on", ""),
    ("turn picture-in-picture off", "pip_off", ""),
    ("like this song", "like", ""),
    ("ye gaana like karo", "like", ""),
    ("dislike this song", "dislike", ""),
    ("save this song to library", "save_library", ""),
    ("ye gaana library me save karo", "save_library", ""),
    ("add this song to playlist Monsoon Ledger",
     "playlist_add", "Monsoon Ledger"),
    ("Monsoon Ledger playlist me ye gaana add karo",
     "playlist_add", "Monsoon Ledger"),
    ("create playlist Monsoon Ledger",
     "playlist_create", "Monsoon Ledger"),
    ("Monsoon Ledger naam ki playlist banao",
     "playlist_create", "Monsoon Ledger"),
    ("resume where I left off", "resume_position", ""),
    ("jahan chhoda tha wahan se resume karo",
     "resume_position", ""),
    ("go to chapter 12", "chapter_to", "12"),
    ("chapter 12 par jao", "chapter_to", "12"),
    ("jump to live", "live_edge", ""),
    ("live edge par jao", "live_edge", ""),
    ("notify me for the premiere", "premiere_notify", ""),
    ("premiere ka reminder lagao", "premiere_notify", ""),
])
def test_media4_commands_plan(command, target, text):
    assert plan_steps(command) == [("media", target, text)], \
        command


@pytest.mark.parametrize("command", [
    "cast karo",                    # which device?
    "subtitles karo",               # on/off/language?
    "playlist banao",               # unnamed playlist
    "add this song to playlist",    # which playlist?
    "like karo",                    # like what?
    "chapter par jao",              # which chapter?
    "go to chapter 0",
    "crossfade 60 seconds karo",    # out of offered range
    "audio output change karo",     # which device?
    "queue",                        # a noun, not a command
    "lyrics",                       # ditto
])
def test_ambiguous_media4_commands_do_not_plan(command):
    steps = plan_steps(command)
    assert not steps or all(
        s[0] != "media" for s in steps), (command, steps)


# ---------------------------------------------- executor toggle claims
@pytest.mark.parametrize("target,text,ok", [
    ("autoplay_off", "evidence: autoplay off", True),
    ("autoplay_off", "evidence: button: enable autoplay",
     True),
    ("autoplay_off",
     "evidence: playback playing: Velvet Cartographer by "
     "Nadia Fern; autoplay on", False),
    ("autoplay_off", "evidence: autoplay", False),
    ("autoplay_on", "evidence: autoplay on", True),
    # A countdown is autoplay about to fire, not the next
    # episode already playing.
    ("autoplay_on",
     "evidence: autoplay: next episode in 5 seconds", True),
    ("crossfade_on", "evidence: crossfade on", True),
    ("crossfade_on", "evidence: gapless on", False),
    ("gapless_on", "evidence: gapless playback on", True),
    ("gapless_on", "evidence: crossfade 6 seconds", False),
    ("gapless_off", "evidence: button: enable gapless", True),
    ("lyrics_show", "evidence: lyrics shown", True),
    ("lyrics_show", "evidence: karaoke on", False),
    ("lyrics_hide", "evidence: lyrics hidden", True),
    ("lyrics_hide", "evidence: lyrics shown", False),
    ("karaoke_on", "evidence: karaoke mode on", True),
    ("karaoke_on", "evidence: lyrics shown", False),
    ("miniplayer_on", "evidence: miniplayer open", True),
    ("miniplayer_on",
     "evidence: picture-in-picture on", False),
    ("pip_on", "evidence: picture-in-picture on", True),
    ("pip_off", "evidence: picture-in-picture off", True),
    ("pip_off", "evidence: miniplayer closed", False),
    ("subtitles_on", "evidence: subtitles on: Hindi", True),
    ("subtitles_on", "evidence: subtitles off", False),
    ("subtitles_on", "evidence: button: subtitles", False),
    ("subtitles_off", "evidence: captions off", True),
    # Settled segment last.
    ("autoplay_off",
     "evidence: autoplay off; final state autoplay on",
     False),
])
def test_executor_toggle_claims(target, text, ok):
    assert verify(target, text) is ok, text


@pytest.mark.parametrize("text,step,ok", [
    ("evidence: crossfade 6 seconds", "6", True),
    ("evidence: crossfade on: 6s", "6", True),
    ("evidence: crossfade 3 seconds", "6", False),
    ("evidence: crossfade on", "6", False),
])
def test_executor_crossfade_seconds_exact(text, step, ok):
    assert verify("crossfade_on", text, step) is ok, text


# ----------------------------------- executor identity-bearing claims
@pytest.mark.parametrize("target,text,step,ok", [
    ("queue_add",
     f"evidence: queued: {TITLE} by {ARTIST}",
     f"{TITLE} by {ARTIST}", True),
    ("queue_add",
     f"evidence: added to queue: {NEXT} by {NEXT_ARTIST}",
     f"{TITLE} by {ARTIST}", False),
    ("queue_add",
     f"evidence: playback playing: {TITLE} by {ARTIST}",
     f"{TITLE} by {ARTIST}", False),
    ("queue_add", "evidence: button: add to queue", "", False),
    ("queue_next",
     f"evidence: up next: {TITLE} by {ARTIST}",
     f"{TITLE} by {ARTIST}", True),
    # Queued somewhere is not queued next.
    ("queue_next",
     f"evidence: queued: {TITLE} by {ARTIST}",
     f"{TITLE} by {ARTIST}", False),
    ("up_next",
     f"evidence: up next: {NEXT} by {NEXT_ARTIST}", "", True),
    ("up_next",
     f"evidence: now playing: {TITLE} by {ARTIST}", "",
     False),
    ("up_next", "evidence: queue", "", False),
    ("queue_show",
     f"evidence: queue: {NEXT} by {NEXT_ARTIST}; "
     "Glass Orchard 2 by Theo Marlin", "", True),
    ("queue_show", "evidence: queue empty", "", True),
    ("queue_show",
     f"evidence: now playing: {TITLE} by {ARTIST}", "",
     False),
    ("subtitles_language",
     "evidence: subtitles: Hindi", "Hindi", True),
    ("subtitles_language",
     "evidence: subtitles: English", "Hindi", False),
    ("subtitles_language",
     "evidence: subtitles: Hindi (auto-generated)",
     "Hindi", False),
    ("subtitles_language",
     "evidence: subtitles: English (auto-generated)",
     "English (auto-generated)", True),
    ("subtitles_language",
     "evidence: subtitles off", "Hindi", False),
    ("subtitles_language",
     "evidence: subtitle options: Hindi, English",
     "Hindi", False),
    ("audio_output",
     "evidence: audio output: Studio Headphones",
     "Studio Headphones", True),
    ("audio_output",
     "evidence: audio output: Studio Headphones 2",
     "Studio Headphones", False),
    ("audio_output",
     "evidence: output devices: Studio Headphones, "
     "Balcony Speaker", "Studio Headphones", False),
    ("cast_to",
     "evidence: casting to Balcony Speaker",
     "Balcony Speaker", True),
    ("cast_to",
     "evidence: casting to Balcony Speaker 2",
     "Balcony Speaker", False),
    ("cast_to",
     "evidence: connecting to Balcony Speaker",
     "Balcony Speaker", False),
    ("cast_to",
     "evidence: cast devices: Balcony Speaker",
     "Balcony Speaker", False),
    ("cast_stop", "evidence: casting stopped", "", True),
    ("cast_stop", "evidence: not casting", "", True),
    ("cast_stop",
     "evidence: casting to Balcony Speaker", "", False),
    ("like", f"evidence: liked: {TITLE} by {ARTIST}", "",
     True),
    ("like", "evidence: button: unlike", "", True),
    ("like", "evidence: button: like", "", False),
    ("like", f"evidence: disliked: {TITLE}", "", False),
    ("dislike", f"evidence: disliked: {TITLE}", "", True),
    ("dislike", f"evidence: liked: {TITLE}", "", False),
    ("save_library",
     f"evidence: saved to library: {TITLE} by {ARTIST}",
     "", True),
    ("save_library", "evidence: button: remove from library",
     "", True),
    ("save_library",
     f"evidence: liked: {TITLE}; downloaded", "", False),
    ("playlist_create",
     "evidence: playlist created: Monsoon Ledger",
     "Monsoon Ledger", True),
    ("playlist_create",
     "evidence: playlist already exists: Monsoon Ledger",
     "Monsoon Ledger", False),
    ("playlist_create",
     "evidence: playlist created: Monsoon Ledger 2",
     "Monsoon Ledger", False),
    ("playlist_add",
     f"evidence: added to playlist Monsoon Ledger: "
     f"{TITLE} by {ARTIST}", "Monsoon Ledger", True),
    # Duplicate: already there and NOT added again is the
    # end state; a prompt asking is not.
    ("playlist_add",
     "evidence: already in playlist Monsoon Ledger; "
     "duplicate not added", "Monsoon Ledger", True),
    ("playlist_add",
     "evidence: already in playlist Monsoon Ledger. "
     "Add it again?", "Monsoon Ledger", False),
    ("playlist_add",
     f"evidence: added to playlist Evening Ledger: {TITLE}",
     "Monsoon Ledger", False),
    ("playlist_add",
     f"evidence: added to queue: {TITLE}",
     "Monsoon Ledger", False),
    ("resume_position",
     f"evidence: resumed at 12:34: {TITLE} by {ARTIST}",
     "", True),
    ("resume_position",
     f"evidence: playback playing: {TITLE} by {ARTIST}; "
     "position 0:00", "", False),
    ("resume_position",
     f"evidence: restarted from beginning: {TITLE}", "",
     False),
    ("chapter_to",
     "evidence: chapter 12: The Crossing", "12", True),
    ("chapter_to",
     "evidence: chapter 120: The Crossing", "12", False),
    ("chapter_to",
     "evidence: chapters: 1, 2, 12, 13", "12", False),
    ("live_edge", "evidence: at live edge; LIVE", "", True),
    ("live_edge",
     "evidence: behind live by 2:30; LIVE", "", False),
    ("premiere_notify",
     "evidence: reminder set for premiere", "", True),
    ("premiere_notify",
     "evidence: button: notify me", "", False),
    # Settled segment last, identity lanes too.
    ("like",
     f"evidence: liked: {TITLE}; final state disliked: "
     f"{TITLE}", "", False),
    ("cast_to",
     "evidence: casting to Balcony Speaker; final state "
     "casting to Balcony Speaker 2", "Balcony Speaker",
     False),
    ("queue_add",
     f"evidence: queued: {TITLE} by {ARTIST}; final state "
     f"queued: {NEXT} by {NEXT_ARTIST}",
     f"{TITLE} by {ARTIST}", False),
])
def test_executor_identity_claims(target, text, step, ok):
    assert verify(target, text, step) is ok, text


# --------------------------- premiere / live / autoplay-countdown walls
@pytest.mark.parametrize("target,text,step", [
    ("play",
     "evidence: playback playing: Harbour Premiere by "
     "Iona Fields; premieres in 2 days; notify me", ""),
    ("next",
     "evidence: playback playing: Harbour Premiere by "
     "Iona Fields; premiere countdown 02:00", ""),
    ("play",
     "evidence: playback playing: Harbour Live by Iona "
     "Fields; stream starts in 2 hours", ""),
    ("seek_to",
     "evidence: playback playing: Harbour Live by Iona "
     "Fields; seek_to position 12:00; live stream, "
     "seeking disabled", "720"),
    ("seek_forward",
     "evidence: playback playing: Harbour Live by Iona "
     "Fields; seek_forward position 12:30; seek disabled "
     "on live", "30"),
    ("next",
     "evidence: playback playing: Velvet Cartographer by "
     "Nadia Fern; autoplay: next episode in 5 seconds", ""),
])
def test_executor_rejects_countdown_and_live_seek(
        target, text, step):
    assert verify(target, text, step) is False, text


def test_live_playing_and_vod_seek_still_claim():
    # A genuinely live stream playing is playing; only
    # seeking it / a scheduled start is dishonest.
    assert verify(
        "play",
        "evidence: playback playing: Harbour Live by Iona "
        "Fields; LIVE") is True
    assert verify(
        "seek_to",
        "evidence: playback playing: Harbour Film by Iona "
        "Fields; seek_to position 12:00", "720") is True


# ------------------------------------------------------ candidate rows
def test_badge_rows_never_outrank_exact_and_actions_zero():
    parse = DesktopSurface._candidate_parse
    query = f"{TITLE} by {ARTIST}"
    exact = parse(f"{TITLE} {ARTIST} North Pier 3:34",
                  "ListItem", query)[0]
    for row in (
            f"{TITLE} {ARTIST} Liked 3:34",
            f"{TITLE} {ARTIST} In your library 3:34",
            f"{TITLE} {ARTIST} Saved to library 3:34",
            f"{TITLE} {ARTIST} Hindi subtitles 3:34",
            f"{TITLE} {ARTIST} LIVE 3:34"):
        score = parse(row, "ListItem", query)[0]
        assert 0 < score < exact, row
    for btn in (f"Like {TITLE} {ARTIST}",
                f"Unlike {TITLE} {ARTIST}",
                f"Dislike {TITLE} {ARTIST}",
                f"Save to library {TITLE} {ARTIST}",
                f"Remove from library {TITLE} {ARTIST}",
                f"Add to playlist {TITLE} {ARTIST}",
                f"Cast {TITLE} {ARTIST}",
                f"Subtitles {TITLE} {ARTIST}"):
        assert parse(btn, "Button", query)[0] == 0, btn


# ------------------------------------------------------------- dialogs
def _dialog(title, texts, buttons, goal="play the video"):
    return classify_dialog(
        DialogSnapshot(title=title, texts=texts,
                       buttons=buttons), goal=goal)


def test_premiere_dialog_is_human_unless_notify_asked():
    decision = _dialog(
        "Premiere", ["Premieres in 2 days"],
        ["Notify me", "Cancel"])
    assert decision.kind == "premiere"
    assert decision.action == "human"
    assert decision.button == ""
    decision = _dialog(
        "Premiere", ["Premieres in 2 days"],
        ["Notify me", "Cancel"],
        goal="notify me for the premiere")
    assert decision.action == "click"
    assert decision.button == "notify me"


def test_duplicate_playlist_dialog_never_adds_again():
    decision = _dialog(
        "Already in playlist",
        ["This song is already in Monsoon Ledger. "
         "Add it again?"],
        ["Add anyway", "Don't add"],
        goal="add this song to playlist Monsoon Ledger")
    assert decision.kind == "duplicate_playlist"
    assert decision.action == "click"
    assert decision.button == "don't add"
    # Only an explicit duplicate request clicks Add anyway.
    decision = _dialog(
        "Already in playlist",
        ["This song is already in Monsoon Ledger. "
         "Add it again?"],
        ["Add anyway", "Don't add"],
        goal="add it again anyway, duplicate is fine")
    assert decision.button == "add anyway"


@pytest.mark.parametrize("title,texts,buttons,goal,button", [
    ("Cast", ["Choose a device"],
     ["Balcony Speaker", "Balcony Speaker 2", "Cancel"],
     "cast to Balcony Speaker", "balcony speaker"),
    ("Subtitles", ["Choose subtitle language"],
     ["Hindi", "English", "Off"],
     "set subtitles to Hindi", "hindi"),
    ("Audio output", ["Choose output device"],
     ["Studio Headphones", "Balcony Speaker"],
     "switch audio output to Studio Headphones",
     "studio headphones"),
])
def test_picker_dialog_clicks_exact_named_choice(
        title, texts, buttons, goal, button):
    decision = _dialog(title, texts, buttons, goal=goal)
    assert decision.action == "click", title
    assert decision.button == button, title


@pytest.mark.parametrize("title,texts,buttons,goal", [
    ("Cast", ["Choose a device"],
     ["Balcony Speaker", "Balcony Speaker 2", "Cancel"],
     "cast karo"),
    ("Subtitles", ["Choose subtitle language"],
     ["Hindi", "English", "Off"], "subtitles karo"),
    ("Cast", ["Choose a device"],
     ["Balcony Speaker 2", "Cancel"],
     "cast to Balcony Speaker"),
])
def test_picker_dialog_unnamed_or_neighbour_is_human(
        title, texts, buttons, goal):
    decision = _dialog(title, texts, buttons, goal=goal)
    assert decision.action == "human", title
    assert decision.button == "", title


# ------------------------------------------- surface, fake elements
def _state_surface(elements, audio=None):
    audio = audio or FakeAudio(m())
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
    return surface, clicked, window


def _toggle(name, state):
    el = FakeElement(name, "Button")
    el.iface_toggle = SimpleNamespace(CurrentToggleState=state)
    return el


def _selected(name, selected):
    el = FakeElement(name, "Button", selected=selected)
    el.iface_selection_item = SimpleNamespace(
        CurrentIsSelected=selected)
    return el


def test_surface_toggle_clicks_once_and_rereads():
    btn = _toggle("Autoplay", 1)
    btn._on_click = lambda: setattr(
        btn.iface_toggle, "CurrentToggleState", 0)
    surface, clicked, _w = _state_surface([btn])
    out = surface.media_control("autoplay_off")
    assert "autoplay off" in out
    assert len(clicked) == 1
    # Already off: no re-click.
    surface.media_control("autoplay_off")
    assert len(clicked) == 1


def test_surface_bare_toggle_label_unreadable_refused():
    for action, label in (
            ("subtitles_on", "Subtitles"),
            ("lyrics_show", "Lyrics"),
            ("miniplayer_on", "Miniplayer"),
            ("karaoke_on", "Karaoke")):
        btn = FakeElement(label, "Button")
        surface, clicked, _w = _state_surface([btn])
        with pytest.raises(SurfaceUnavailable):
            surface.media_control(action)
        assert clicked == [], action


def test_surface_like_save_already_done_never_reclicked():
    # Unlike offered = already liked; clicking it would
    # unlike.  Same inversion for remove-from-library.
    surface, clicked, _w = _state_surface(
        [FakeElement("Unlike", "Button")])
    out = surface.media_control("like")
    assert "liked" in out and TITLE in out
    assert clicked == []
    surface, clicked, _w = _state_surface(
        [FakeElement("Remove from library", "Button")])
    out = surface.media_control("save_library")
    assert "saved to library" in out
    assert clicked == []
    # Bare Like is the action offered: click, then require
    # the inverted read-back.
    btn = FakeElement("Like", "Button")
    btn._on_click = lambda: setattr(
        btn.element_info, "name", "Unlike")
    surface, clicked, _w = _state_surface([btn])
    out = surface.media_control("like")
    assert "liked" in out
    assert len(clicked) == 1
    # Click that changes nothing is not a claim.
    stuck = FakeElement("Dislike", "Button")
    surface, _c, _w = _state_surface([stuck])
    with pytest.raises(SurfaceUnavailable):
        surface.media_control("dislike")


def test_surface_subtitle_language_exact_option():
    options = []
    for lang in ("Hindi", "Hindi (auto-generated)", "English",
                 "Off"):
        el = _selected(lang, lang == "English")

        def pick(el=el):
            for other in options:
                other.selected = other is el
                other.iface_selection_item.CurrentIsSelected = \
                    other is el

        el._on_click = pick
        options.append(el)
    surface, clicked, _w = _state_surface(options)
    out = surface.media_control("subtitles_language", "Hindi")
    assert "subtitles: Hindi" in out
    assert [c.element_info.name for c in clicked] == ["Hindi"]


def test_surface_cast_exact_device_and_stop():
    devices = []
    status = FakeElement("Cast", "Button")
    for name in ("Balcony Speaker", "Balcony Speaker 2"):
        el = _selected(name, False)

        def pick(el=el):
            el.selected = True
            el.iface_selection_item.CurrentIsSelected = True
            status.element_info.name = (
                f"Casting to {el.element_info.name}")

        el._on_click = pick
        devices.append(el)
    surface, clicked, _w = _state_surface(devices + [status])
    out = surface.media_control("cast_to", "Balcony Speaker")
    assert "casting to Balcony Speaker" in out
    assert "Speaker 2" not in out
    assert [c.element_info.name for c in clicked] == [
        "Balcony Speaker"]
    # Stop: only the stop control, then not-casting proof.
    stop = FakeElement("Stop casting", "Button")

    def halt():
        status.element_info.name = "Not casting"

    stop._on_click = halt
    surface, clicked, _w = _state_surface([status, stop])
    out = surface.media_control("cast_stop")
    assert "casting stopped" in out
    assert [c.element_info.name for c in clicked] == [
        "Stop casting"]


def test_surface_audio_output_neighbour_never_clicked():
    options = [_selected("Studio Headphones 2", True),
               _selected("Balcony Speaker", False)]
    surface, clicked, _w = _state_surface(options)
    with pytest.raises(SurfaceUnavailable):
        surface.media_control(
            "audio_output", "Studio Headphones")
    assert clicked == []


def test_surface_queue_add_exact_and_up_next_readback():
    toast = FakeElement("", "Text")
    btn = FakeElement(
        f"Add to queue: {TITLE} by {ARTIST}", "Button")
    btn._on_click = lambda: setattr(
        toast.element_info, "name",
        f"Queued: {TITLE} by {ARTIST}")
    surface, clicked, _w = _state_surface([btn, toast])
    out = surface.media_control(
        "queue_add", f"{TITLE} by {ARTIST}")
    assert f"queued: {TITLE} by {ARTIST}" in out
    assert len(clicked) == 1
    # Up-next is read from the queue surface, never from
    # the now-playing row beside it.
    rows = [FakeElement(f"Now playing: {TITLE} by {ARTIST}",
                        "Text"),
            FakeElement(f"Up next: {NEXT} by {NEXT_ARTIST}",
                        "Text")]
    surface, clicked, _w = _state_surface(rows)
    out = surface.media_control("up_next")
    assert f"up next: {NEXT} by {NEXT_ARTIST}" in out
    assert clicked == []
    surface, _c, _w = _state_surface(rows[:1])
    with pytest.raises(SurfaceUnavailable):
        surface.media_control("up_next")


def test_surface_playlist_add_duplicate_not_added_again():
    status = FakeElement("", "Text")
    option = FakeElement("Monsoon Ledger", "Button")
    dont = FakeElement("Don't add", "Button")
    anyway = FakeElement("Add anyway", "Button")

    def choose():
        status.element_info.name = (
            "Already in playlist Monsoon Ledger. "
            "Add it again?")

    option._on_click = choose
    dont._on_click = lambda: setattr(
        status.element_info, "name",
        "Already in playlist Monsoon Ledger; "
        "duplicate not added")
    surface, clicked, window = _state_surface(
        [option, status])
    # Dialog buttons appear after the playlist is chosen.
    orig_click = surface._click_control

    def click(ctrl, **kw):
        result = orig_click(ctrl, **kw)
        if ctrl is option:
            window.elements = [option, status, dont, anyway]
        return result

    surface._click_control = click
    out = surface.media_control(
        "playlist_add", "Monsoon Ledger")
    assert "already in playlist Monsoon Ledger" in out
    assert "duplicate not added" in out
    assert [c.element_info.name for c in clicked] == [
        "Monsoon Ledger", "Don't add"]


def test_surface_playlist_create_exact_and_duplicate_refused():
    name_box = FakeElement("Playlist name", "Edit")
    create = FakeElement("Create playlist", "Button")
    confirm = FakeElement("Create", "Button")
    created = FakeElement("", "Text")
    confirm._on_click = lambda: setattr(
        created.element_info, "name",
        f"Playlist created: {name_box.value}")
    surface, clicked, _w = _state_surface(
        [create, name_box, confirm, created])
    out = surface.media_control(
        "playlist_create", "Monsoon Ledger")
    assert "playlist created: Monsoon Ledger" in out
    assert name_box.value == "Monsoon Ledger"
    # An existing exact playlist is a duplicate, not a
    # creation claim, and nothing is clicked.
    surface, clicked, _w = _state_surface(
        [FakeElement("Monsoon Ledger", "ListItem"), create])
    with pytest.raises(SurfaceUnavailable):
        surface.media_control(
            "playlist_create", "Monsoon Ledger")
    assert clicked == []


def test_surface_chapter_to_exact_number():
    audio = FakeAudio(m("Chapter 1", ARTIST, dur=2700.0))
    rows = []
    for n in (1, 12, 120):
        el = FakeElement(f"Chapter {n}: Part {n}", "ListItem")

        def pick(n=n):
            audio.media_state = m(
                f"Chapter {n}: Part {n}", ARTIST, dur=2700.0)

        el._on_click = pick
        rows.append(el)
    surface, clicked, _w = _state_surface(rows, audio=audio)
    out = surface.media_control("chapter_to", "12")
    assert "chapter 12" in out.lower()
    assert [c.element_info.name for c in clicked] == [
        "Chapter 12: Part 12"]


def test_surface_resume_position_exactness():
    audio = FakeAudio(m(pos=754.0, playing=False))
    surface, _c, _w = _state_surface([], audio=audio)
    out = surface.media_control("resume_position")
    assert "resumed at 12:34" in out
    assert TITLE in out
    # Restarted at zero is not a resume.
    audio = FakeAudio(m(pos=0.0, playing=False))
    surface, _c, _w = _state_surface([], audio=audio)
    with pytest.raises(SurfaceUnavailable):
        surface.media_control("resume_position")


def test_surface_live_edge_and_premiere_notify():
    status = FakeElement("Behind live by 2:30", "Text")
    jump = FakeElement("Jump to live", "Button")
    jump._on_click = lambda: setattr(
        status.element_info, "name", "At live edge; LIVE")
    surface, clicked, _w = _state_surface([status, jump])
    out = surface.media_control("live_edge")
    assert "live edge" in out
    assert len(clicked) == 1
    # Seek-disabled live with no live-edge control: refuse.
    surface, clicked, _w = _state_surface(
        [FakeElement("Seek disabled on live", "Text")])
    with pytest.raises(SurfaceUnavailable):
        surface.media_control("live_edge")
    assert clicked == []
    notify = FakeElement("Notify me", "Button")
    note = FakeElement("Premieres in 2 days", "Text")
    notify._on_click = lambda: setattr(
        note.element_info, "name", "Reminder set for premiere")
    surface, clicked, _w = _state_surface([note, notify])
    out = surface.media_control("premiere_notify")
    assert "reminder set" in out
    assert len(clicked) == 1
