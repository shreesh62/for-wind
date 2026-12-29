"""Fix91 holdouts: episode-detail exact play, transport
attempt aggregation, next-escape search/highlight.

Generalised from the fix90 PC smoke with unseen
titles/artists/shows: exact play ended on a podcast episode
detail page (search box back at its empty placeholder) and
search-page recovery could not re-enter search; pause and
resume actually reached paused-frozen / playing-advancing
but errored because earlier attempt diagnostics were
re-read as the final state; next escape died on a wrong
quick-search highlight and search text that did not land.
"""
from __future__ import annotations

import pytest

from friday.human.executor import HumanOperator
from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.windows.app_launch import WindowInfoLite
from friday.windows.audio import MediaState

QUERY = "Amber Static by The Vale Singers"
SHOW = "Track Talk Weekly"


def media(title, artist, playing=True, pos=40.0, dur=214.0,
          album="Field Notes", kind="music"):
    return MediaState(
        title, artist, playing, "Spotify.exe",
        position_s=pos, duration_s=dur, album=album,
        playback_type=kind)


def episode(playing=False, pos=412.0):
    return media(
        "Amber Static by The Vale Singers", "",
        playing=playing, pos=pos, dur=1661.0, album=SHOW,
        kind="unknown")


class Rect:
    def __init__(self, left=0, top=0, width=300, height=40):
        self.left, self.top = left, top
        self._w, self._h = width, height

    def width(self):
        return self._w

    def height(self):
        return self._h


class _Info:
    def __init__(self, name, role, rect):
        self.name = name
        self.control_type = role
        self.rectangle = rect


class FakeElement:
    def __init__(self, name, role="Text", rect=None,
                 selected=False, value=""):
        self.element_info = _Info(name, role, rect or Rect())
        self.is_selected = selected
        self.value = value
        self.methods = []

    def invoke(self):
        self.methods.append("invoke")

    def click_input(self):
        self.methods.append("click_input")

    def double_click_input(self):
        self.methods.append("double_click_input")

    def select(self):
        self.methods.append("select")


class FakeAudio:
    def __init__(self, state):
        self.media_state = state
        self.actions = []

    def now_playing(self, prefer_app=""):
        return self.media_state

    def media(self, action, prefer_app="", text=""):
        self.actions.append(action)
        if action == "play":
            self.media_state.playing = True
        elif action == "pause":
            self.media_state.playing = False
        return "evidence: playback"

    def advance(self, seconds):
        state = self.media_state
        if state.playing and state.position_s is not None:
            state.position_s += seconds


def make_surface(audio, advance=True):
    now = [0.0]

    def sleeper(seconds):
        now[0] += seconds
        if advance:
            audio.advance(seconds)

    surface = DesktopSurface(
        desktop_factory=lambda: None,
        launcher=lambda target, argument="",
        approved_target=None: "opened",
        window_lister=lambda: [WindowInfoLite(
            42, "MelodyBox", 2, "spotify.exe",
            foreground=True, rect=(0, 0, 1500, 950))],
        audio=audio, sleeper=sleeper, clock=lambda: now[0],
        window_focuser=lambda hwnd: True)
    surface._dismiss_spotify_promo = \
        lambda deadline=None, elements=None: None
    surface._ensure_spotify_foreground = (
        lambda deadline=None, force=False: setattr(
            surface, "_spotify_foreground_state",
            "foreground") or "foreground")
    surface._focus_spotify_window = lambda: setattr(
        surface, "_spotify_foreground_state", "foreground")
    surface._spotify_foreground_state = "foreground"
    surface._vision_trigger_ambiguity = lambda **kw: None
    surface._vision_after_skip = lambda *a, **kw: True
    surface._spotify_rect_tuple = lambda: (0, 0, 1500, 950)
    surface.keys = []
    surface.typed = []
    surface.press_key = lambda key: surface.keys.append(key)
    surface.type_text = (
        lambda element, text: surface.typed.append(text))
    surface.closed = []
    surface._close_quick_search_overlay = (
        lambda deadline=None: surface.closed.append(True)
        or True)
    surface._settled_advancing = (
        lambda audio_, query, media_, deadline=None: media_)
    surface.desktop_awareness_pass = lambda **kw: None
    surface._ensure_quick_search_closed = (
        lambda budget_s=12.0, detect=False: True)
    surface._foreground_media_final = (
        lambda media_, action: "")
    surface._vision_after_transport = (
        lambda *a, **kw: None)
    return surface


# ------------------------------------------------------- executor
class _Step:
    def __init__(self, action, target, text="", expect=""):
        self.action = action
        self.target = target
        self.text = text
        self.expect = expect


class _Obs:
    title = ""
    elements = []


def verify(target, text, query=""):
    return HumanOperator._verify_os_action(
        _Step("media", target, text=query), _Obs(), _Obs(),
        text)[0]


def test_executor_attempt_history_is_not_final_state():
    # Verified pause/resume beside earlier opposite-state
    # diagnostics: success.  The same wording in the main
    # segment, or a claim only inside the bracket: failure.
    assert verify(
        "pause",
        "evidence: playback paused: Amber Static by "
        "The Vale Singers (verified read-back; paused and "
        "position frozen in final read-back (412s)) "
        "[attempts: session pause sent still playing; "
        "app control still playing; retry "
        "SurfaceUnavailable: playback playing; "
        "error: failed]") is True
    assert verify(
        "play",
        "evidence: playback playing: Amber Static by "
        "The Vale Singers (media key, GSMTC verified) "
        "(playing and advancing in final read-back "
        "(412s -> 418s)) [attempts: media session: "
        "read-back still paused; app transport button: "
        "playback paused; error: unverified]") is True
    assert verify(
        "next",
        "evidence: skips=5 version_skips=5 queue_jump=1 | "
        "playback playing: Winter Cartography by "
        "Mina Solace (next verified: identity changed and "
        "advancing) [attempts: quick-context: highlight "
        "not on chosen row; search-context navigate "
        "failed: search text did not land]") is True
    assert verify(
        "pause",
        "evidence: playback paused: Amber Static by "
        "The Vale Singers; error: failed "
        "[attempts: session pause sent]") is False
    assert verify(
        "pause",
        "evidence: [attempts: playback paused: "
        "Amber Static]") is False
    assert verify(
        "pause",
        "evidence: playback playing: Amber Static by "
        "The Vale Singers [attempts: pause sent]") is False
    # Failure wording after the bracket is main-segment
    # evidence again, nested brackets included.
    assert verify(
        "pause",
        "evidence: playback paused: Amber Static by "
        "The Vale Singers [attempts: retry [inner] "
        "still playing]; error: failed") is False


def test_executor_frozen_semantics_not_loosened():
    # Frozen playing is not resume proof; advancing paused
    # is not pause proof, attempts bracket or not.
    assert verify(
        "play",
        "evidence: playback playing: Amber Static by "
        "The Vale Singers (playing flag verified; "
        "position did not advance in bounded samples) "
        "[attempts: media session: still paused]") is False
    assert verify(
        "next",
        "evidence: playback playing: Winter Cartography "
        "by Mina Solace (position frozen at 12s)") is False
    assert verify(
        "pause",
        "evidence: playback paused: Amber Static by "
        "The Vale Singers (position advancing "
        "(412s -> 418s))") is False
    # Confirming shapes still pass.
    assert verify(
        "pause",
        "evidence: playback paused: Amber Static by "
        "The Vale Singers (paused and position frozen "
        "in final read-back (412s))") is True
    assert verify(
        "play",
        "evidence: playback playing: Amber Static by "
        "The Vale Singers (playing and advancing in "
        "final read-back (412s -> 418s))") is True


# ------------------------------------------------- pause / resume
def test_pause_final_frozen_wins_over_attempt_failures():
    state = episode(playing=True)
    audio = FakeAudio(state)
    surface = make_surface(audio)
    calls = [0]

    def session_pause(action, prefer_app="", text=""):
        audio.actions.append(action)
        calls[0] += 1
        if calls[0] == 1:
            return "evidence: playback playing"
        raise SurfaceUnavailable(
            "playback playing: session pause refused")

    audio.media = session_pause
    surface._click_pause_control = lambda media_: True

    def toggle(key):
        surface.keys.append(key)
        state.playing = False

    surface.press_key = toggle
    out = surface.media_control("pause")
    assert "playback paused" in out
    assert "position frozen" in out
    assert "remained playing then" in out  # diagnostics
    assert state.playing is False
    assert verify("pause", out) is True


def test_resume_final_advancing_wins_over_attempt_failures():
    state = media("Amber Static", "The Vale Singers",
                  playing=False, pos=412.0, dur=900.0)
    audio = FakeAudio(state)
    surface = make_surface(audio)
    calls = [0]

    def session_play(action, prefer_app="", text=""):
        audio.actions.append(action)
        calls[0] += 1
        if calls[0] == 1:
            return "evidence: playback paused"
        raise SurfaceUnavailable(
            "playback paused: session play refused")

    audio.media = session_play
    surface._click_transport_button = lambda action: True

    def toggle(key):
        surface.keys.append(key)
        state.playing = True

    surface.press_key = toggle
    out = surface.media_control("play")
    assert "playback playing: Amber Static" in out
    assert "advancing" in out
    assert state.playing is True
    assert state.position_s > 412.0
    assert verify("play", out) is True


def test_resume_frozen_playing_is_honest_error():
    state = media("Amber Static", "The Vale Singers",
                  playing=False, pos=412.0, dur=900.0)
    audio = FakeAudio(state)
    # Timeline never advances although the flag flips.
    surface = make_surface(audio, advance=False)
    with pytest.raises(SurfaceUnavailable) as excinfo:
        surface.media_control("play")
    assert "frozen" in str(excinfo.value)


def test_pause_advancing_paused_flag_is_honest_error():
    state = media("Amber Static", "The Vale Singers",
                  playing=True, pos=412.0, dur=900.0)
    audio = FakeAudio(state)
    surface = make_surface(audio)
    reads = [0]
    real_now = audio.now_playing

    def creeping_now(prefer_app=""):
        reads[0] += 1
        if not state.playing:
            state.position_s += 3.0  # paused flag, moving
        return real_now(prefer_app)

    audio.now_playing = creeping_now
    with pytest.raises(SurfaceUnavailable) as excinfo:
        surface.media_control("pause")
    assert "advancing" in str(excinfo.value)


# ------------------------------------------- exact play / detail
def detail_elements(box):
    return [
        box,
        FakeElement("Podcast Episode", "Text",
                    Rect(300, 140, 220, 24)),
        FakeElement(QUERY, "Heading", Rect(300, 180, 700, 44)),
        FakeElement(SHOW, "Text", Rect(300, 230, 300, 24)),
        FakeElement("Play", "Button", Rect(300, 290, 72, 72)),
    ]


def search_elements(box, with_play=True):
    elements = [
        box,
        FakeElement(
            f"Amber Static by The Vale Singers {SHOW} 27:41",
            "ListItem", Rect(300, 200, 700, 48)),
        FakeElement(
            "Amber Static The Vale Singers Field Notes 3:34",
            "ListItem", Rect(300, 260, 700, 48)),
    ]
    if with_play:
        elements.append(FakeElement(
            "Play Amber Static by The Vale Singers",
            "Button", Rect(300, 150, 60, 40)))
    return elements


def detail_surface(audio, searches):
    """Surface whose live elements follow a state machine:
    detail page -> typed search -> results (per search)."""
    surface = make_surface(audio)
    box = FakeElement(
        "What do you want to play?", "ComboBox",
        Rect(300, 60, 600, 40), value="")
    state = {"elements": detail_elements(box),
             "searches": 0, "focused": False}
    surface._spotify_elements = (
        lambda deadline=None, cap=2000:
        (None, list(state["elements"])))
    surface._ensure_quick_search_closed = (
        lambda budget_s=12.0, detect=False: True)
    clicks = []

    def click(ctrl, **kw):
        name = surface._element_name(ctrl)
        clicks.append(name)
        if ctrl is box:
            state["focused"] = True
        elif name == "Play Amber Static by The Vale Singers":
            audio.media_state = media(
                "Amber Static", "The Vale Singers", pos=1.0)
        elif name == "Play":
            # Detail-page Play: would resume the episode.
            audio.media_state = episode(playing=True)
        elif "Field Notes" in name:
            # Row activation merely opens the detail page.
            state["elements"] = detail_elements(box)
            box.value = ""
        return True

    surface._click_control = click

    def type_text(element, text):
        surface.typed.append(text)
        if state["focused"]:
            box.value = text

    surface.type_text = type_text

    def press(key):
        surface.keys.append(key)
        if key == "Enter" and box.value == QUERY:
            state["searches"] += 1
            state["elements"] = searches(
                box, state["searches"])

    surface.press_key = press
    return surface, box, state, clicks


def test_recovery_reenters_search_from_episode_detail():
    audio = FakeAudio(episode())
    surface, box, state, clicks = detail_surface(
        audio, lambda b, n: search_elements(b))
    landed = surface._search_page_exact_recovery(
        audio, QUERY, set())
    assert landed is not None, \
        surface._spotify_search_recovery_note
    assert (landed.title, landed.artist) == (
        "Amber Static", "The Vale Singers")
    assert surface.typed == [QUERY]  # focused, read back
    assert box.value == QUERY
    assert "Play" not in clicks  # episode Play never pressed
    assert state["searches"] == 1


def test_activation_opening_detail_reenters_search():
    # First search surface: exact row only, activating it
    # opens the episode detail and starts nothing.  Recovery
    # must detect that, re-enter search, and use the exact
    # Play control the fresh search exposes.
    audio = FakeAudio(media(
        "Earlier Tune", "Earlier Singer", playing=False))
    surface, box, state, clicks = detail_surface(
        audio,
        lambda b, n: search_elements(b, with_play=True))
    state["elements"] = search_elements(box, with_play=False)
    box.value = QUERY
    landed = surface._search_page_exact_recovery(
        audio, QUERY, set())
    assert landed is not None, \
        surface._spotify_search_recovery_note
    assert landed.artist == "The Vale Singers"
    assert state["searches"] == 1  # one re-entry
    assert "Play" not in clicks
    assert clicks[-1] == \
        "Play Amber Static by The Vale Singers"


def test_detail_page_play_never_resumes_episode():
    audio = FakeAudio(episode())
    surface, box, _state, clicks = detail_surface(
        audio, lambda b, n: search_elements(b))
    assert surface._click_main_play_button(
        query=QUERY) is False
    assert clicks == []
    # Exact track row still outranks the episode row.
    parse = DesktopSurface._candidate_parse
    exact = parse(
        "Amber Static The Vale Singers Field Notes 3:34",
        "ListItem", QUERY)[0]
    ep = parse(
        f"Amber Static by The Vale Singers {SHOW} 27:41",
        "ListItem", QUERY)[0]
    assert exact >= 140 > ep


# ------------------------------------------------------ next escape
def overlay_elements(box, rows, selected=0):
    elements = [
        box,
        FakeElement("Shift+Enter Play", "Text",
                    Rect(400, 148, 220, 20)),
    ]
    for i, (title, subtitle) in enumerate(rows):
        y = 200 + i * 80
        elements.append(FakeElement(
            title, "Text", Rect(420, y, 320, 24),
            selected=(i == selected)))
        elements.append(FakeElement(
            subtitle, "Text", Rect(420, y + 26, 320, 20)))
    return elements


def test_quick_highlight_mismatch_corrected_not_fatal():
    before = media("Copper Meadow", "The Vale Singers",
                   pos=90.0, dur=240.0)
    audio = FakeAudio(before)
    surface = make_surface(audio)
    box = FakeElement("", "Edit", Rect(400, 100, 600, 40))
    rows = [
        ("Copper Meadow", "Song • The Vale Singers"),
        ("Amber Static", "Song • The Vale Singers"),
        ("Winter Cartography", "Song • The Vale Singers"),
    ]
    # Highlight starts on the wrong (second) row although
    # the chosen different track is also second: the first
    # Down overshoots to third, correction comes back Up.
    state = {"selected": 1}
    elements = overlay_elements(box, rows, selected=1)
    surface._spotify_elements = (
        lambda deadline=None, cap=2000: (None, elements))
    surface._click_control = lambda ctrl, **kw: True

    def type_text(element, text):
        surface.typed.append(text)
        box.value = text

    surface.type_text = type_text
    titles = [r[0] for r in rows]

    def press(key):
        surface.keys.append(key)
        if key in ("Down", "Up"):
            state["selected"] += 1 if key == "Down" else -1
            state["selected"] = max(
                0, min(len(rows) - 1, state["selected"]))
            for el in elements:
                el.is_selected = (
                    el.element_info.name
                    == titles[state["selected"]])
        elif key == "shift+enter":
            audio.media_state = media(
                titles[state["selected"]],
                "The Vale Singers", pos=1.0)

    surface.press_key = press
    landed, note = surface._spotify_quick_search_context_jump(
        audio, before, surface._clock() + 45.0)
    assert landed is not None, note
    assert landed.title == "Amber Static"
    assert surface.keys.count("Down") == 1
    assert surface.keys.count("Up") == 1
    assert "shift+enter" in surface.keys
    assert surface.typed == ["The Vale Singers"]


def test_quick_typing_wrong_refocuses_and_lands():
    before = media("Copper Meadow", "The Vale Singers",
                   pos=90.0, dur=240.0)
    audio = FakeAudio(before)
    surface = make_surface(audio)
    box = FakeElement(
        "", "Edit", Rect(400, 100, 600, 40),
        value="leftover earlier query")
    rows = [
        ("Copper Meadow", "Song • The Vale Singers"),
        ("Amber Static", "Song • The Vale Singers"),
    ]
    elements = overlay_elements(box, rows, selected=0)
    surface._spotify_elements = (
        lambda deadline=None, cap=2000: (None, elements))
    clicks = [0]

    def click(ctrl, **kw):
        clicks[0] += 1
        return True

    surface._click_control = click
    types = [0]

    def type_text(element, text):
        surface.typed.append(text)
        types[0] += 1
        if types[0] > 1:  # first typing went elsewhere
            box.value = text

    surface.type_text = type_text

    def press(key):
        surface.keys.append(key)
        if key == "Down":
            for el in elements:
                el.is_selected = (
                    el.element_info.name == "Amber Static")
        elif key == "shift+enter":
            audio.media_state = media(
                "Amber Static", "The Vale Singers", pos=1.0)

    surface.press_key = press
    landed, note = surface._spotify_quick_search_context_jump(
        audio, before, surface._clock() + 45.0)
    assert landed is not None, note
    assert landed.title == "Amber Static"
    assert surface.typed == [
        "The Vale Singers", "The Vale Singers"]
    assert box.value == "The Vale Singers"


def test_search_context_typing_failure_uses_alternate_route():
    before = media("Copper Meadow", "The Vale Singers",
                   pos=90.0, dur=240.0)
    audio = FakeAudio(before)
    surface = make_surface(audio)
    state = {"elements": []}
    surface._spotify_elements = (
        lambda deadline=None, cap=2000:
        (None, list(state["elements"])))

    def bad_search_box(query, deadline=None):
        raise SurfaceUnavailable(
            "search text did not land in the Spotify "
            "search box (box shows '')")

    surface._spotify_navigate_search_box = bad_search_box

    def uri_search(query, deadline=None):
        state["elements"] = [FakeElement(
            "Play Amber Static by The Vale Singers",
            "Button", Rect(300, 200, 500, 44))]

    surface._spotify_navigate_search_uri = uri_search

    def click(ctrl, **kw):
        if "Amber Static" in surface._element_name(ctrl):
            audio.media_state = media(
                "Amber Static", "The Vale Singers", pos=1.0)
        return True

    surface._click_control = click
    landed, note = surface._spotify_search_context_jump(
        audio, before, surface._clock() + 60.0)
    assert landed is not None, note
    assert landed.title == "Amber Static"
    assert "re-search landed via search_uri" in note


def test_queue_rows_stale_after_detail_open_rescanned():
    before = media("Copper Meadow", "The Vale Singers",
                   pos=90.0, dur=240.0)
    audio = FakeAudio(before)
    surface = make_surface(audio)
    alpha = FakeElement(
        "Play Alpha Song by Someone Else", "Button",
        Rect(300, 200, 500, 44))
    beta = FakeElement(
        "Play Beta Song by Someone Else", "Button",
        Rect(300, 260, 500, 44))
    gamma = FakeElement(
        "Play Gamma Song by Someone Else", "Button",
        Rect(300, 320, 500, 44))
    detail = [
        FakeElement("Podcast Episode", "Text",
                    Rect(300, 140, 220, 24)),
        FakeElement("Play", "Button", Rect(300, 180, 72, 72)),
        gamma,
    ]
    state = {"elements": [alpha, beta]}
    surface._spotify_elements = (
        lambda deadline=None, cap=2000:
        (None, list(state["elements"])))
    clicks = []

    def click(ctrl, **kw):
        name = surface._element_name(ctrl)
        clicks.append(name)
        if ctrl is alpha:
            state["elements"] = detail  # opened detail page
        elif ctrl is gamma:
            audio.media_state = media(
                "Gamma Song", "Someone Else", pos=1.0)
        return True

    surface._click_control = click
    rows = [
        (alpha, "Alpha Song", "Someone Else", 3, False),
        (beta, "Beta Song", "Someone Else", 3, False),
    ]
    landed, note = surface._activate_queue_rows(
        audio, before, rows, "next",
        surface._clock() + 45.0, "queue")
    assert landed is not None, note
    assert landed.title == "Gamma Song"
    # Stale Beta row and the detail page Play never clicked.
    assert clicks == [
        "Play Alpha Song by Someone Else",
        "Play Gamma Song by Someone Else"]
