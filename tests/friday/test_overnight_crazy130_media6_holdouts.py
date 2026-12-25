"""Overnight crazy130 media round 6 holdouts.

Probed at 49605bc3 with unseen titles/devices: skip-ad,
playlist play, shuffle-queue, queue move-to-bottom,
Hinglish named queue-add, named like/unlike, watch-later
remove, language-first subtitle/audio shapes, hour sleep
timers, show-first episode shapes, chapter play,
play-from-timestamp, cast disconnect and device switch
planned nothing; compound tails (shuffle / loop / speed /
queue-add / after-this-song / open-app) and exception,
deferral, count and messaging tails were swallowed into
the artist identity and played now; settled-tail walls
(sponsored, ad playing, members-only, private, copyright,
region-locked, playback error ...) and removal/cancel
tails beside state claims still passed; a sponsored
identity counted as a track; mute/unmute judged any
mention, not the settled last; a requested live/remix
row tied with the plain row; members-only/rent/mature/
mobile-data dialogs were dismissed, and speed/cast
pickers never clicked the exact
named choice.  Every claim needs exact identity and
settled state read-back; a countdown, a neighbour, a
picker listing or a removal tail is never the end state.
"""
from __future__ import annotations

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
Q = f"{TITLE} by {ARTIST}"


def m(title=TITLE, artist=ARTIST, pos=5.0, dur=214.0,
      playing=True):
    return MediaState(
        title, artist, playing, "Spotify.exe",
        position_s=pos, duration_s=dur)


def verify(target, text, step_text="", action="media"):
    step = RoutineStep(action, target, text=step_text)
    return HumanOperator._verify_os_action(
        step, OBS, OBS, text)[0]


def plan_steps(command):
    plan = match_desktop_command(command)
    if plan is None:
        return None
    return [(s.action, s.target, s.text) for s in plan.steps]


# ------------------------------------------------------------- planner
@pytest.mark.parametrize("command,target,text", [
    ("skip ad", "skip_ad", ""),
    ("skip this ad", "skip_ad", ""),
    ("skip ads", "skip_ad", ""),
    ("ad skip karo", "skip_ad", ""),
    ("ye ad skip karo", "skip_ad", ""),
    ("play playlist Monsoon Ledger", "playlist_play",
     "Monsoon Ledger"),
    ("Monsoon Ledger playlist chalao", "playlist_play",
     "Monsoon Ledger"),
    ("shuffle queue", "shuffle_on", ""),
    ("queue shuffle karo", "shuffle_on", ""),
    ("move Velvet Cartographer by Nadia Fern to bottom "
     "of queue", "queue_move_bottom", Q),
    ("queue me Velvet Cartographer by Nadia Fern add karo",
     "queue_add", Q),
    ("Velvet Cartographer by Nadia Fern ko queue me daalo",
     "queue_add", Q),
    ("like Velvet Cartographer by Nadia Fern", "like", Q),
    ("add Velvet Cartographer by Nadia Fern to liked songs",
     "like", Q),
    ("unlike this song", "unlike", ""),
    ("remove like from this song", "unlike", ""),
    ("remove this video from watch later",
     "watch_later_remove", ""),
    ("watch later se hatao", "watch_later_remove", ""),
    ("Hindi subtitles lagao", "subtitles_language", "Hindi"),
    ("captions English karo", "subtitles_language",
     "English"),
    ("Hindi audio lagao", "audio_track", "Hindi"),
    ("sleep timer 1 hour lagao", "sleep_timer", "60"),
    ("1 ghante baad gaana band karo", "sleep_timer", "60"),
    ("play season 2 episode 3 of Harbour Lights",
     "episode_to", "S02E03|Harbour Lights"),
    ("Harbour Lights season 2 episode 3 chalao",
     "episode_to", "S02E03|Harbour Lights"),
    ("play episode 3 of season 2", "episode_to", "S02E03"),
    ("chapter 3 chalao", "chapter_to", "3"),
    ("play chapter 3", "chapter_to", "3"),
    ("disconnect cast", "cast_stop", ""),
    ("switch to headphones", "audio_output", "headphones"),
    ("headphones par sunao", "audio_output", "headphones"),
    ("add to playlist Monsoon Ledger", "playlist_add",
     "Monsoon Ledger"),
    ("save to Monsoon Ledger playlist", "playlist_add",
     "Monsoon Ledger"),
    # Devanagari / Marathi shapes already canonicalised
    # upstream; pinned so they never regress to a search.
    ("गाना बंद करो", "pause", ""),
    ("अगला गाना चलाओ", "next", ""),
    ("गाणं थांबव", "pause", ""),
    ("पुढचं गाणं लाव", "next", ""),
    ("pudhcha gaana lav", "next", ""),
])
def test_media6_commands_plan(command, target, text):
    assert plan_steps(command) == [("media", target, text)], \
        command


@pytest.mark.parametrize("command,steps", [
    ("play Velvet Cartographer by Nadia Fern on shuffle",
     [("open", "spotify", ""),
      ("media", "spotify_search_play", Q),
      ("media", "shuffle_on", "")]),
    ("play Velvet Cartographer by Nadia Fern shuffled",
     [("open", "spotify", ""),
      ("media", "spotify_search_play", Q),
      ("media", "shuffle_on", "")]),
    ("play Velvet Cartographer by Nadia Fern on loop",
     [("open", "spotify", ""),
      ("media", "spotify_search_play", Q),
      ("media", "loop_one", "")]),
    ("play Velvet Cartographer by Nadia Fern at 1.5x speed",
     [("open", "spotify", ""),
      ("media", "spotify_search_play", Q),
      ("media", "set_speed", "1.5")]),
    ("play Velvet Cartographer by Nadia Fern and add it "
     "to queue",
     [("open", "spotify", ""),
      ("media", "spotify_search_play", Q),
      ("media", "queue_add", Q)]),
    ("play Velvet Cartographer by Nadia Fern after this "
     "song",
     [("open", "spotify", ""),
      ("media", "queue_next", Q)]),
    ("play Velvet Cartographer by Nadia Fern and open "
     "chrome",
     [("open", "spotify", ""),
      ("media", "spotify_search_play", Q),
      ("open", "chrome", "")]),
    ("shuffle play playlist Monsoon Ledger",
     [("media", "playlist_play", "Monsoon Ledger"),
      ("media", "shuffle_on", "")]),
    ("play Monsoon Ledger playlist shuffled",
     [("media", "playlist_play", "Monsoon Ledger"),
      ("media", "shuffle_on", "")]),
    ("play from 1:30",
     [("media", "seek_to", "90"), ("media", "play", "")]),
    ("resume from 12:30",
     [("media", "seek_to", "750"), ("media", "play", "")]),
    ("restart episode",
     [("media", "seek_to", "0"), ("media", "play", "")]),
    ("आवाज़ बढ़ाओ", [("volume", "up", "10")]),
])
def test_compound_media6_plans_exact_steps(command, steps):
    assert plan_steps(command) == steps, command


@pytest.mark.parametrize("command", [
    # Exception / exclusion tails name what NOT to play;
    # no step can express that, so honest no-plan beats
    # swallowing them into the artist identity.
    "play Velvet Cartographer by Nadia Fern but not the "
    "live version",
    "play Velvet Cartographer by Nadia Fern, not the remix",
    "play Velvet Cartographer by Nadia Fern except the "
    "intro",
    # Deferral / count / manner tails are not identity.
    "play Velvet Cartographer by Nadia Fern in 10 minutes",
    "play Velvet Cartographer by Nadia Fern twice in a row",
    "play Velvet Cartographer by Nadia Fern quietly",
    # Compound messaging is a gated send, never a title.
    "play Velvet Cartographer by Nadia Fern and message "
    "mom hi",
    "play Velvet Cartographer by Nadia Fern and send hi "
    "to mom",
    # Ambiguous / destructive / broadcast shapes.
    "delete playlist Monsoon Ledger",
    "remove playlist Monsoon Ledger",
    "go live",
    "go to chapter Bridge",
    "restart chapter",
    "play playlist",
    "skip ad in 5 seconds",
    "switch to chrome",
    "sleep timer 0 hours lagao",
    "play season 2 episode 3 of",
])
def test_inert_media6_commands_do_not_plan(command):
    steps = plan_steps(command)
    assert not steps or all(
        s[0] != "media" for s in steps), (command, steps)


# ---------------------------------------------- executor media6 claims
@pytest.mark.parametrize("target,text,step,ok", [
    ("skip_ad", "evidence: ad skipped; content playing: "
     f"{TITLE} by {ARTIST}", "", True),
    ("skip_ad", "evidence: ad playing; skip ad in 5 "
     "seconds", "", False),
    ("skip_ad", "evidence: button: skip ad", "", False),
    ("skip_ad", "evidence: ad skipped; final state ad "
     "playing", "", False),
    ("playlist_play",
     "evidence: playlist playing: Monsoon Ledger",
     "Monsoon Ledger", True),
    ("playlist_play",
     "evidence: playlist playing: Evening Ledger",
     "Monsoon Ledger", False),
    ("playlist_play",
     "evidence: playlist: Monsoon Ledger; playback paused",
     "Monsoon Ledger", False),
    ("queue_move_bottom",
     f"evidence: queue order: {NEXT} by Theo Marlin | "
     f"{TITLE} by {ARTIST}", Q, True),
    ("queue_move_bottom",
     f"evidence: queue order: {TITLE} by {ARTIST} | "
     f"{NEXT} by Theo Marlin", Q, False),
    ("watch_later_remove",
     f"evidence: removed from watch later: {TITLE} by "
     f"{ARTIST}", Q, True),
    ("watch_later_remove",
     f"evidence: added to watch later: {TITLE}", "", False),
    ("unlike", f"evidence: unliked: {TITLE}; not liked",
     "", True),
    ("unlike", f"evidence: liked: {TITLE}", "", False),
    ("like", f"evidence: liked: {TITLE} by {ARTIST}", Q,
     True),
    ("like", f"evidence: liked: {NEXT} by Theo Marlin", Q,
     False),
    # Settled removal/cancel tails veto the earlier claim.
    ("queue_add",
     f"evidence: queued: {TITLE} by {ARTIST}; queue full, "
     "not added", Q, False),
    ("cast_to",
     "evidence: casting to Living Room TV; final state "
     "not casting", "Living Room TV", False),
    ("playlist_add",
     "evidence: added to playlist Monsoon Ledger: X; "
     "removed from playlist Monsoon Ledger",
     "Monsoon Ledger", False),
    ("watch_later_add",
     f"evidence: added to watch later: {TITLE}; removed "
     "from watch later", "", False),
    ("premiere_notify",
     "evidence: reminder set; reminder cancelled", "",
     False),
    ("live_edge",
     "evidence: at live edge; 30 seconds behind live", "",
     False),
    ("episode_to",
     "evidence: episode: S02E03: Harbour Lights; trailer",
     "S02E03|Harbour Lights", False),
])
def test_executor_media6_claims(target, text, step, ok):
    assert verify(target, text, step) is ok, text


def test_download_removed_tail_vetoes():
    assert verify(
        "download",
        "evidence: downloaded; download removed") is False


# --------------------------- playback honesty: settled-tail walls
@pytest.mark.parametrize("tail", [
    "sponsored", "ad playing", "skip ad in 5 seconds",
    "sign in to watch", "members only",
    "age verification required", "private video",
    "copyright blocked", "this content is not available",
    "stream offline", "live stream ended",
    "playback error", "drm protected", "license expired",
    "region locked", "geo blocked", "network error",
])
def test_search_play_rejects_wall_tail_round6(tail):
    text = (f"evidence: playback playing: {TITLE} by "
            f"{ARTIST}; {tail}")
    assert verify("spotify_search_play", text, Q) is False, \
        tail
    assert verify("play", text) is False, tail


def test_sponsored_identity_is_never_a_track():
    for target in ("play", "next", "previous"):
        assert verify(
            target,
            "evidence: playback playing: Sponsored by "
            "Some Brand") is False, target
        assert verify(
            target,
            "evidence: playback playing: Promo by "
            "Some Brand") is False, target


def test_wall_words_in_title_are_identity_round6():
    assert verify(
        "spotify_search_play",
        "evidence: playback playing: Members Only by "
        "Nadia Fern; position advancing",
        "Members Only by Nadia Fern") is True


@pytest.mark.parametrize("target,text,step,ok", [
    ("mute", "evidence: muted; final state unmuted", "",
     False),
    ("mute", "evidence: unmuted; final state muted", "",
     True),
    ("unmute", "evidence: unmuted; volume 40%; final "
     "state muted", "", False),
    ("unmute", "evidence: muted; final state unmuted; "
     "volume 40%", "", True),
])
def test_executor_mute_settled_last(target, text, step, ok):
    assert verify(target, text, step,
                  action="volume") is ok, text


# ------------------------------------------------------ candidate rows
def test_requested_version_row_outranks_plain():
    parse = DesktopSurface._candidate_parse
    for query, exact_row, plain_row in (
            (f"{TITLE} live by {ARTIST}",
             f"{TITLE} (Live) {ARTIST} 4:10",
             f"{TITLE} {ARTIST} 3:34"),
            (f"{TITLE} remix by {ARTIST}",
             f"{TITLE} (Remix) {ARTIST} 3:34",
             f"{TITLE} {ARTIST} 3:34")):
        exact = parse(exact_row, "ListItem", query)[0]
        plain = parse(plain_row, "ListItem", query)[0]
        assert exact > plain > 0, (query, exact, plain)
    # Plain request: sponsored/ad rows stay rejected and
    # state-control buttons never score as the track.
    assert parse(f"{TITLE} {ARTIST} Sponsored 3:34",
                 "ListItem", Q)[0] == 0
    assert parse(f"Skip ad {TITLE} {ARTIST}",
                 "Button", Q)[0] == 0


# ------------------------------------------------------------- dialogs
def _dialog(title, texts, buttons, goal="play the video"):
    return classify_dialog(
        DialogSnapshot(title=title, texts=texts,
                       buttons=buttons), goal=goal)


@pytest.mark.parametrize("title,texts,buttons,kind", [
    ("Members only", ["Join this channel to watch"],
     ["Join", "Cancel"], "paywall"),
    ("Rent", ["Rent for Rs 149"], ["Rent", "Cancel"],
     "paywall"),
    ("Mature content",
     ["This content may be inappropriate for some users"],
     ["I understand and wish to proceed", "Cancel"],
     "age_gate"),
    ("Download", ["Download over mobile data?"],
     ["Download", "Cancel"], "confirmation"),
])
def test_wall_dialogs_are_named_human_round6(
        title, texts, buttons, kind):
    decision = _dialog(title, texts, buttons)
    assert decision.kind == kind, title
    assert decision.action == "human", title
    assert decision.button == "", title


@pytest.mark.parametrize("title,texts,buttons,goal,button", [
    ("Ad", ["Ad 1 of 2"], ["Skip ad"], "skip ad",
     "skip ad"),
    ("Playback speed", ["Choose speed"],
     ["1.25x", "1.5x", "2x"], "set speed to 1.5x",
     "1 5x"),  # normalised button label
    ("Cast", ["Choose device"],
     ["Living Room TV", "Living Room TV 2"],
     "cast to Living Room TV", "living room tv"),
])
def test_exact_choice_dialogs_click_named(
        title, texts, buttons, goal, button):
    decision = _dialog(title, texts, buttons, goal=goal)
    assert decision.action == "click", title
    assert decision.button == button, title


@pytest.mark.parametrize("title,texts,buttons,goal", [
    # Still-watching stays human (crazy122 gate).
    ("Still watching?", ["Are you still watching?"],
     ["Continue watching", "No"], "play the video"),
    ("Are you still there?",
     ["Video paused. Continue watching?"],
     ["Yes", "No"], "resume the video"),
    ("Playback speed", ["Choose speed"],
     ["1.25x", "2x"], "set speed to 1.5x"),
    ("Cast", ["Choose device"], ["Living Room TV 2"],
     "cast to Living Room TV"),
    ("Ad", ["Skip ad in 5 seconds"], ["Skip ad in 5"],
     "skip ad"),
])
def test_neighbour_choice_dialog_is_human(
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


def test_surface_skip_ad_exact_and_countdown_never():
    status = FakeElement("Ad playing", "Text")
    btn = FakeElement("Skip ad", "Button")
    btn._on_click = lambda: setattr(
        status.element_info, "name",
        f"Ad skipped; content playing: {TITLE} by {ARTIST}")
    surface, clicked, _w = _state_surface([btn, status])
    out = surface.media_control("skip_ad")
    assert "ad skipped" in out.lower()
    assert len(clicked) == 1
    # Countdown control is not yet skippable: never clicked.
    surface, clicked, _w = _state_surface(
        [FakeElement("Skip ad in 5", "Button")])
    with pytest.raises(SurfaceUnavailable):
        surface.media_control("skip_ad")
    assert clicked == []


def test_surface_playlist_play_and_queue_move_bottom():
    status = FakeElement("", "Text")
    row = FakeElement("Play playlist Monsoon Ledger",
                      "Button")
    row._on_click = lambda: setattr(
        status.element_info, "name",
        "Playlist playing: Monsoon Ledger")
    surface, clicked, _w = _state_surface([row, status])
    out = surface.media_control(
        "playlist_play", "Monsoon Ledger")
    assert "Monsoon Ledger" in out
    assert len(clicked) == 1
    # Neighbour playlist never clicked.
    surface, clicked, _w = _state_surface(
        [FakeElement("Play playlist Evening Ledger",
                     "Button")])
    with pytest.raises(SurfaceUnavailable):
        surface.media_control("playlist_play",
                              "Monsoon Ledger")
    assert clicked == []
    # Move to bottom: order read-back, exact last item.
    status = FakeElement(
        f"Queue order: {TITLE} by {ARTIST} | "
        f"{NEXT} by Theo Marlin", "Text")
    move = FakeElement(
        f"Move to bottom of queue: {TITLE} by {ARTIST}",
        "Button")
    move._on_click = lambda: setattr(
        status.element_info, "name",
        f"Queue order: {NEXT} by Theo Marlin | "
        f"{TITLE} by {ARTIST}")
    surface, clicked, _w = _state_surface([move, status])
    out = surface.media_control("queue_move_bottom", Q)
    assert out.lower().index(NEXT.lower()) < \
        out.lower().index(TITLE.lower())
    assert len(clicked) == 1


def test_surface_watch_later_remove_and_unlike():
    status = FakeElement("", "Text")
    btn = FakeElement(
        f"Remove from watch later: {TITLE} by {ARTIST}",
        "Button")
    btn._on_click = lambda: setattr(
        status.element_info, "name",
        f"Removed from watch later: {TITLE} by {ARTIST}")
    surface, clicked, _w = _state_surface([btn, status])
    out = surface.media_control("watch_later_remove", Q)
    assert "watch later" in out.lower()
    assert len(clicked) == 1
    # Unlike: inverse offer after click is the read-back;
    # already-unliked (Like offered) clicks nothing.
    like_btn = FakeElement("Unlike", "Button")
    like_btn._on_click = lambda: setattr(
        like_btn.element_info, "name", "Like")
    surface, clicked, _w = _state_surface([like_btn])
    out = surface.media_control("unlike")
    assert "unliked" in out.lower() or \
        "not liked" in out.lower()
    assert len(clicked) == 1
    surface, clicked, _w = _state_surface(
        [FakeElement("Like", "Button")])
    out = surface.media_control("unlike")
    assert "not liked" in out.lower() or \
        "unliked" in out.lower()
    assert clicked == []
