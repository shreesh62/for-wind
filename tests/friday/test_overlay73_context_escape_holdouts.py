"""Overlay73 holdouts: media-next context escape mechanics.

Generalised from overlay72 PC smoke: installer green, smoke
3 PASS / 1 FAIL, next exhausted 26 same-song version skips
with queue_jump=4 and only an album change.  The escape
phases ran but could not leave the version queue.  These
holdouts pin the general mechanisms: quick-search overlay
different-track activation, context-play memory across
phases, Enter-after-row-select, strong-phase rotation with
a reserved deadline tail, collection escape once, and
escape diagnostics at the front of the honest error.
Songs, artists and albums here are unseen.
"""
from __future__ import annotations

import pytest

from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.windows.app_launch import WindowInfoLite
from friday.windows.audio import MediaState


def media(title, artist, album="First Pressing", pos=40.0,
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
    def __init__(self, name, role="Text", rect=None,
                 selected=False):
        self.element_info = _Info(name, role, rect or Rect())
        self.is_selected = selected


class FakeAudio:
    def __init__(self, media_state, on_next=None):
        self.media_state = media_state
        self.on_next = on_next
        self.actions = []

    def now_playing(self, prefer_app=""):
        return self.media_state

    def media(self, action, prefer_app=""):
        self.actions.append(action)
        if action == "next" and self.on_next:
            self.on_next()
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
    surface._test_now = now
    surface._dismiss_spotify_promo = lambda deadline=None: None
    surface._click_ad_skip_if_offered = (
        lambda deadline=None: False)
    surface._ensure_spotify_foreground = (
        lambda deadline=None, force=False: setattr(
            surface, "_spotify_foreground_state",
            "foreground"))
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
    return surface


def overlay_elements(rows, selected_title=None):
    """Quick-search overlay: query box, key hints, then
    split-field result bands (title over kind/artist)."""
    elements = [
        FakeElement("", "Edit", Rect(400, 100, 600, 40)),
        FakeElement("Shift+Enter Play", "Text",
                    Rect(400, 148, 200, 20)),
    ]
    for i, (title, subtitle) in enumerate(rows):
        y = 200 + i * 80
        elements.append(FakeElement(
            title, "Text", Rect(420, y, 320, 24),
            selected=(title == selected_title)))
        elements.append(FakeElement(
            subtitle, "Text", Rect(420, y + 26, 320, 20)))
    return elements


BEFORE = lambda: media(  # noqa: E731
    "Copper Meadow", "The Vale Singers",
    album="Field Notes", pos=90.0, dur=240.0)


def test_quick_band_identity_variants():
    surface = make_surface(FakeAudio(BEFORE()))
    band = {"items": [
        (None, "Amber Static", "text", (420, 200, 740, 224)),
        (None, "Song • The Vale Singers", "text",
         (420, 226, 740, 246))]}
    assert surface._quick_band_identity(band) == (
        "Amber Static", "the vale singers", "track")
    band["items"][1] = (
        None, "Playlist • Evening Mix", "text",
        (420, 226, 740, 246))
    title, _artist, kind = surface._quick_band_identity(band)
    assert (title, kind) == ("Amber Static", "playlist")
    band["items"][1] = (
        None, "The Vale Singers", "text",
        (420, 226, 740, 246))
    assert surface._quick_band_identity(band) == (
        "Amber Static", "The Vale Singers", "")


def test_quick_search_escape_plays_different_track():
    # Same-base version first, a playlist second, a
    # genuinely different track third: Down twice onto it,
    # Shift+Enter, verified different identity.
    audio = FakeAudio(BEFORE())
    surface = make_surface(audio)
    elements = overlay_elements([
        ("Copper Meadow", "Song • The Vale Singers"),
        ("Evening Mix", "Playlist • The Vale Singers"),
        ("Amber Static", "Song • The Vale Singers")])
    surface._spotify_elements = (
        lambda deadline=None, cap=2000: (None, elements))

    def press(key):
        surface.keys.append(key)
        if key == "shift+enter":
            audio.media_state = media(
                "Amber Static", "The Vale Singers",
                album="Field Notes", pos=1.0, dur=210.0)

    surface.press_key = press
    landed, note = surface._spotify_quick_search_context_jump(
        audio, BEFORE(), surface._clock() + 45.0)
    assert landed is not None
    assert landed.title == "Amber Static"
    assert surface.typed == ["The Vale Singers"]
    assert surface.keys.count("Down") == 2
    assert "shift+enter" in surface.keys
    assert surface.closed  # overlay closed after success
    assert "quick-context" in note


def test_quick_search_highlight_mismatch_refuses():
    # Selection state names a different row than the chosen
    # band: never play whatever happens to be highlighted.
    audio = FakeAudio(BEFORE())
    surface = make_surface(audio)
    elements = overlay_elements([
        ("Copper Meadow", "Song • The Vale Singers"),
        ("Amber Static", "Song • The Vale Singers")],
        selected_title="Copper Meadow")
    surface._spotify_elements = (
        lambda deadline=None, cap=2000: (None, elements))
    landed, note = surface._spotify_quick_search_context_jump(
        audio, BEFORE(), surface._clock() + 45.0)
    assert landed is None
    assert "highlight not on chosen" in note
    assert "shift+enter" not in surface.keys
    assert surface.closed


def test_quick_search_anchors_exhausted():
    audio = FakeAudio(BEFORE())
    surface = make_surface(audio)
    surface._spotify_elements = (
        lambda deadline=None, cap=2000: (None, []))
    landed, note = surface._spotify_quick_search_context_jump(
        audio, BEFORE(), surface._clock() + 45.0)
    assert landed is None  # no bands: honest failure
    landed, note = surface._spotify_quick_search_context_jump(
        audio, BEFORE(), surface._clock() + 45.0)
    assert landed is None
    assert "anchors exhausted" in note


def test_context_play_memory_across_phases():
    # A page Play clicked in an earlier phase changed the
    # context; its button now reads Pause so this phase
    # finds no Play.  Next must still press in the new
    # context instead of abandoning the escape.
    audio = FakeAudio(BEFORE())
    audio.on_next = lambda: setattr(
        audio, "media_state",
        media("Amber Static", "The Vale Singers",
              pos=1.0, dur=210.0))
    surface = make_surface(audio)
    surface._escape_state()["play_clicked"] = 1

    def no_play(*a, **kw):
        surface._last_play_followup_clicked = False
        return None

    surface._play_button_followup = no_play
    landed, note = surface._context_play_then_next(
        audio, BEFORE(), surface._clock() + 45.0, "artist")
    assert landed is not None
    assert landed.title == "Amber Static"
    assert audio.actions == ["next"]


def test_context_play_never_clicked_refuses_blind_next():
    audio = FakeAudio(BEFORE())
    surface = make_surface(audio)

    def no_play(*a, **kw):
        surface._last_play_followup_clicked = False
        return None

    surface._play_button_followup = no_play
    landed, note = surface._context_play_then_next(
        audio, BEFORE(), surface._clock() + 45.0, "artist")
    assert landed is None
    assert "no page play" in note
    assert audio.actions == []


def test_row_select_then_enter_plays():
    # Double-click merely selects the split-field row;
    # Enter on the selected row is the human activation.
    audio = FakeAudio(BEFORE())
    surface = make_surface(audio)
    surface._click_control = lambda *a, **kw: True

    def press(key):
        surface.keys.append(key)
        if key == "Enter":
            audio.media_state = media(
                "Amber Static", "The Vale Singers",
                pos=1.0, dur=210.0)

    surface.press_key = press
    row = (FakeElement("Amber Static"), "Amber Static",
           "The Vale Singers", 2, True)
    landed, note = surface._activate_queue_rows(
        audio, BEFORE(), [row], "next",
        surface._clock() + 45.0, "queue")
    assert landed is not None
    assert landed.title == "Amber Static"
    assert "Enter" in surface.keys
    assert "selected then Enter" in note


def test_strong_phase_rotation_and_deadline_reserve():
    # Queue surface gets only the early slice; the strong
    # escapes keep a reserved tail and rotate by phase so
    # no single surface starves the others every phase.
    audio = FakeAudio(BEFORE())
    surface = make_surface(audio)
    elements = [FakeElement("Next up", "Text",
                            Rect(100, 100, 200, 30))]
    surface._spotify_elements = (
        lambda deadline=None, cap=2000: (None, elements))
    seen = {}

    def rows_jump(audio_, before, deadline, how,
                  elements=None):
        seen["early_deadline"] = deadline
        return None, "queue rows none"

    surface._context_rows_jump = rows_jump
    order = []
    for name in ("quick", "search", "home", "collection"):
        def phase_fn(audio_, before, deadline, _n=name):
            order.append(_n)
            return None, f"{_n} none"
        setattr(surface, {
            "quick": "_spotify_quick_search_context_jump",
            "search": "_spotify_search_context_jump",
            "home": "_spotify_home_context_jump",
            "collection":
                "_spotify_collection_context_jump"}[name],
            phase_fn)
    deadline = surface._clock() + 45.0
    landed, _note = surface._spotify_queue_jump(
        audio, "next", BEFORE(), deadline, phase=1)
    assert landed is None
    assert seen["early_deadline"] <= deadline - 18.0
    assert order == ["search", "home", "collection",
                     "quick"]


def test_collection_escape_once_only():
    audio = FakeAudio(BEFORE())
    surface = make_surface(audio)
    launched = []
    surface._launch = lambda target, **kw: (
        launched.append(target) or "opened")
    surface._context_rows_jump = (
        lambda *a, **kw: (None, "collection rows none"))
    landed, _note = surface._spotify_collection_context_jump(
        audio, BEFORE(), surface._clock() + 45.0)
    assert landed is None
    assert launched == ["spotify:collection:tracks"]
    landed, note = surface._spotify_collection_context_jump(
        audio, BEFORE(), surface._clock() + 45.0)
    assert landed is None
    assert "already tried" in note
    assert launched == ["spotify:collection:tracks"]


def test_escape_diagnostics_front_of_honest_error():
    # Version queue exhausts; the error must carry the
    # escape notes right after the counters, before panel
    # truncation can hide why the escape failed.
    queue = [media("Copper Meadow", "The Vale Singers",
                   album=f"Reissue {i}", pos=1.0, dur=240.0)
             for i in range(40)]
    audio = FakeAudio(BEFORE())
    audio.on_next = lambda: setattr(
        audio, "media_state",
        queue.pop(0) if queue else audio.media_state)
    surface = make_surface(audio)
    surface._spotify_queue_jump = lambda *a, **kw: (
        None, "quick-context 'The Vale Singers': no "
              "different track band in 3 bands; "
              "collection-context: already tried")
    with pytest.raises(SurfaceUnavailable) as excinfo:
        surface.media_control("next")
    message = str(excinfo.value)
    assert "queue_jump=4" in message
    head = message[:900]
    assert "escape:" in head
    assert "quick-context" in head
    assert message.index("escape:") < message.index(
        "attempts:")


def test_composite_page_play_label_reaches_gate_exactly():
    # The vision gate requires expect_label == candidate
    # label exactly; a composite "Play <title> by <artist>"
    # page Play must not be presented to the gate as bare
    # "play" (deterministic refusal of the hinge click).
    audio = FakeAudio(BEFORE())
    surface = make_surface(audio)
    play = FakeElement(
        "Play Amber Static by The Vale Singers", "Button",
        Rect(420, 200, 90, 90))
    surface._spotify_elements = (
        lambda deadline=None, cap=2000: (None, [play]))
    seen = {}

    def click(ctrl, **kw):
        seen.update(kw)
        audio.media_state = media(
            "Amber Static", "The Vale Singers",
            pos=1.0, dur=210.0)
        return True

    surface._click_control = click
    landed = surface._play_button_followup(
        audio, BEFORE(), "next", surface._clock() + 45.0,
        "Amber Static", "The Vale Singers")
    assert landed is not None
    assert seen["expect_label"] == (
        "Play Amber Static by The Vale Singers")
    assert surface._escape_state()["play_clicked"] == 1


def test_gate_refused_row_not_burned():
    # A row whose click is refused before delivery stays
    # retryable in a later phase instead of being marked
    # tried forever.
    audio = FakeAudio(BEFORE())
    surface = make_surface(audio)
    surface._click_control = lambda *a, **kw: False
    row = (FakeElement("Amber Static"), "Amber Static",
           "The Vale Singers", 2, True)
    landed, _note = surface._activate_queue_rows(
        audio, BEFORE(), [row], "next",
        surface._clock() + 45.0, "queue")
    assert landed is None
    assert surface._escape_state()["rows"] == set()


def test_vision_budget_soft_proceed_with_after_proof():
    # Budget spent on earlier ambiguity: soft uncertainty
    # with declared after-state proof proceeds (the proof
    # is the guard); without after-proof it still refuses.
    import io
    import json

    from PIL import Image, ImageDraw

    from friday.human.vision_loop import (
        Candidate, Expectation, VisionClosedLoop)

    def frame():
        img = Image.new("RGB", (640, 360), (245, 245, 245))
        draw = ImageDraw.Draw(img)
        draw.rectangle([40, 60, 600, 120],
                       outline=(20, 20, 20), width=3)
        draw.text((60, 80), "Amber Static", fill=(20, 20, 20))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    calls = []

    def vision(prompt, path):
        calls.append(path)
        return json.dumps({
            "match": True,
            "observed_label": "Play Amber Static",
            "observed_kind": "track", "modal_present": False,
            "occluded": False, "confidence": 0.9,
            "note": "synthetic"})

    vl = VisionClosedLoop(
        capture=lambda region: frame(), ocr=None,
        vision=vision, max_vision_calls=1)
    vl.begin_action()
    win, row = (0, 0, 1400, 900), (300, 200, 600, 48)

    def expect(label, after_proof):
        return Expectation(
            action="click", label=label, kind="button",
            consequential=True, window_rect=win,
            target_bounds=row, after_proof=after_proof)

    def cand(label):
        return Candidate(label=label, kind="button",
                         bounds=row, highlighted=False)

    args = dict(foreground=True, truncated=True)
    assert vl.verify_before(
        expect("Play Amber Static", True),
        [cand("Play Amber Static")], **args).ok
    assert len(calls) == 1  # budget now spent
    soft = vl.verify_before(
        expect("Open queue", True), [cand("Open queue")],
        **args)
    assert soft.ok and soft.soft_proceed
    hard = vl.verify_before(
        expect("Show queue", False), [cand("Show queue")],
        **args)
    assert not hard.ok and "budget" in hard.reason
