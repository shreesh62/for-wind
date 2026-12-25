"""Overlay77 holdouts: search-page exact recovery must not
give up on visible exact rows.

Generalised from overlay76 PC smoke (installer 87 green,
smoke 3 PASS / 1 FAIL): exact-play errored ending on a
search page with exact rows visible unactivated despite
overlay76 recovery.  Flaws: cached scan proving absence,
click-scan overlay hints aborting recovery, composite
split-field label passed to the vision gate, grace deadline
eaten by slow scans, no open-row + page-Play rung.
Songs/artists/geometry here are unseen; no test logic.
"""
from __future__ import annotations

from friday.human.surfaces import DesktopSurface
from friday.windows.app_launch import WindowInfoLite
from friday.windows.audio import MediaState


def media(title, artist, album="North Pier", pos=40.0,
          dur=214.0, playing=True):
    return MediaState(title, artist, playing, "Spotify.exe",
                      position_s=pos, duration_s=dur,
                      album=album)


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
    def __init__(self, name, role="Text", rect=None):
        self.element_info = _Info(name, role, rect or Rect())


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
        return "evidence: playback"

    def advance(self, seconds):
        m = self.media_state
        if m.playing and m.position_s is not None:
            m.position_s += seconds


def make_surface(audio):
    now = [0.0]

    def sleeper(seconds):
        now[0] += seconds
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
    surface._dismiss_spotify_promo = lambda deadline=None: None
    surface._ensure_spotify_foreground = (
        lambda deadline=None, force=False: setattr(
            surface, "_spotify_foreground_state",
            "foreground"))
    surface._spotify_foreground_state = "foreground"
    surface.keys = []
    surface.press_key = lambda key: surface.keys.append(key)
    surface._settled_advancing = (
        lambda audio_, query, media_, deadline=None: media_)
    return surface


QUERY = "Harbor Lights by The Fenwick Trio"
EXACT = lambda: media(  # noqa: E731
    "Harbor Lights", "The Fenwick Trio", pos=1.0, dur=201.0)
PAUSED = lambda: media(  # noqa: E731
    "Salt Meridian", "The Fenwick Trio", pos=90.0,
    dur=240.0, playing=False)
ROW = lambda: FakeElement(  # noqa: E731
    "Harbor Lights The Fenwick Trio North Pier",
    "ListItem", Rect(300, 260, 700, 48))
PLAY = lambda: FakeElement(  # noqa: E731
    "Play Harbor Lights by The Fenwick Trio",
    "Button", Rect(300, 200, 60, 40))
HINTS = lambda: [  # noqa: E731
    FakeElement("Shift+Enter", "Text"),
    FakeElement("Play", "Text"),
    FakeElement("Enter", "Text"),
    FakeElement("Open", "Text")]


def test_cached_absence_then_live_exact_rows_activated():
    # Fresh cached scan from an earlier surface has no exact
    # rows; that must not prove absence on the live page.
    audio = FakeAudio(PAUSED())
    surface = make_surface(audio)
    surface._spotify_last_elements = [
        FakeElement("Salt Meridian", "Text")]
    surface._spotify_last_elements_at = surface._clock()
    surface._spotify_last_scan_truncated = False
    surface._spotify_elements = (
        lambda deadline=None, cap=2000: (None, [PLAY(), ROW()]))
    clicks = []

    def click(ctrl, **kw):
        clicks.append(surface._element_name(ctrl))
        audio.media_state = EXACT()
        return True

    surface._click_control = click
    landed = surface._search_page_exact_recovery(
        audio, QUERY, set())
    assert landed is not None
    assert landed.title == "Harbor Lights"
    assert clicks


def test_overlay_hints_only_in_click_scan_close_and_retry():
    # Presence scan: exact row, no hints.  Click scan: hints
    # appear, no exact Play >= 200, click returns None.
    # Recovery closes overlay verified, rescans, activates.
    audio = FakeAudio(PAUSED())
    surface = make_surface(audio)
    state = {"hints": False, "closed": 0}

    def elements(deadline=None, cap=2000):
        els = [ROW()]
        if state["hints"]:
            els = HINTS() + els
        return None, els

    surface._spotify_elements = elements
    real_click_row = surface._click_track_row
    calls = [0]

    def click_row(query, **kw):
        calls[0] += 1
        if calls[0] == 1:
            state["hints"] = True  # hints only in click scan
        return real_click_row(query, **kw)

    surface._click_track_row = click_row

    def ensure_closed(budget_s=12.0, detect=False):
        state["closed"] += 1
        state["hints"] = False
        surface._spotify_quick_search_open = False
        return True

    surface._ensure_quick_search_closed = ensure_closed
    clicks = []

    def click(ctrl, **kw):
        clicks.append(surface._element_name(ctrl))
        audio.media_state = EXACT()
        return True

    surface._click_control = click
    landed = surface._search_page_exact_recovery(
        audio, QUERY, set())
    assert landed is not None, \
        surface._spotify_search_recovery_note
    assert landed.title == "Harbor Lights"
    assert state["closed"] == 1
    assert clicks


def test_synthesized_candidate_gate_label_is_element_name():
    # Split-field row: title/artist as separate Text in one
    # visual band.  Vision gate must be told the element's
    # own name, not the composite candidate name.
    audio = FakeAudio(PAUSED())
    surface = make_surface(audio)
    elements = [
        FakeElement("Harbor Lights", "Text",
                    Rect(300, 260, 200, 24)),
        FakeElement("The Fenwick Trio", "Text",
                    Rect(300, 286, 200, 20)),
        FakeElement("North Pier", "Text",
                    Rect(700, 260, 160, 24)),
    ]
    surface._spotify_elements = (
        lambda deadline=None, cap=2000: (None, elements))
    seen = {}

    def click(ctrl, **kw):
        seen["label"] = kw.get("expect_label")
        seen["element"] = surface._element_name(ctrl)
        return True

    surface._click_control = click
    clicked = surface._click_track_row(
        QUERY, wait_polls=1, activation="invoke", wide=True)
    assert clicked is not None
    assert seen["label"] == seen["element"]
    assert seen["label"] == "Harbor Lights"
    assert clicked[1] != "Harbor Lights"  # not the composite


def test_activation_started_nothing_open_page_play_rung():
    # Invoke and coordinate double-click both land but start
    # nothing; opening the exact row and clicking the page
    # main Play (not transport) starts exact playback.
    audio = FakeAudio(PAUSED())
    surface = make_surface(audio)
    page_play = FakeElement("Play", "Button",
                            Rect(300, 150, 64, 64))
    transport = FakeElement("Play", "Button",
                            Rect(700, 900, 48, 48))
    elements = [ROW(), page_play, transport]
    surface._spotify_elements = (
        lambda deadline=None, cap=2000: (None, elements))
    clicks = []

    def click(ctrl, **kw):
        name = surface._element_name(ctrl)
        clicks.append((name, kw.get("double", False)))
        if name == "Play" and ctrl is page_play:
            audio.media_state = EXACT()
        return True

    surface._click_control = click
    landed = surface._search_page_exact_recovery(
        audio, QUERY, set())
    assert landed is not None, \
        surface._spotify_search_recovery_note
    assert landed.title == "Harbor Lights"
    assert ("Play", False) in clicks
    assert "Enter" in surface.keys


def test_wrong_version_and_ad_rows_still_refused():
    audio = FakeAudio(PAUSED())
    surface = make_surface(audio)
    elements = [
        FakeElement(
            "Harbor Lights (Live) by The Fenwick Trio",
            "ListItem", Rect(300, 260, 700, 48)),
        FakeElement(
            "Advertisement Harbor Lights by "
            "The Fenwick Trio",
            "ListItem", Rect(300, 320, 700, 48)),
        FakeElement("Harbor Lights", "Text",
                    Rect(300, 380, 300, 30)),
    ]
    surface._spotify_elements = (
        lambda deadline=None, cap=2000: (None, elements))
    clicks = []
    surface._click_control = (
        lambda ctrl, **kw: clicks.append(ctrl) or True)
    assert surface._search_page_exact_recovery(
        audio, QUERY, set()) is None
    assert clicks == []
    assert "no exact rows" in \
        surface._spotify_search_recovery_note


def test_slow_scan_deadline_still_reaches_activation():
    # Presence scan eats 20s of the grace budget; activation
    # and poll must still get their bounded slice.
    audio = FakeAudio(PAUSED())
    surface = make_surface(audio)
    scans = [0]

    def elements(deadline=None, cap=2000):
        scans[0] += 1
        if scans[0] == 1:
            surface._sleep(20.0)  # slow widened scan
        return None, [PLAY(), ROW()]

    surface._spotify_elements = elements
    clicks = []

    def click(ctrl, **kw):
        clicks.append(surface._element_name(ctrl))
        audio.media_state = EXACT()
        return True

    surface._click_control = click
    landed = surface._search_page_exact_recovery(
        audio, QUERY, set())
    assert landed is not None, \
        surface._spotify_search_recovery_note
    assert clicks


def test_click_refusal_then_next_round_recovers():
    # First activation raises (vision-gate/modal refusal
    # class); recovery must not break every mode on it --
    # a fresh round rescans and activates.
    audio = FakeAudio(PAUSED())
    surface = make_surface(audio)
    surface._spotify_elements = (
        lambda deadline=None, cap=2000: (None, [PLAY(), ROW()]))
    attempts = [0]

    def click(ctrl, **kw):
        attempts[0] += 1
        if attempts[0] <= 2:
            return False  # gate refusal both modes
        audio.media_state = EXACT()
        return True

    surface._click_control = click
    landed = surface._search_page_exact_recovery(
        audio, QUERY, set())
    assert landed is not None, \
        surface._spotify_search_recovery_note
    assert attempts[0] >= 3
