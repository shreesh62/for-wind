"""Overlay32 holdouts: editor reopen visual identity/redaction
scope, pointer submit re-baseline attribution, media next
advertisement rejection.

Generalised from smoke 20261222-020504 (T01 pointer moved
outside the guard window beside attribution=no-move; T03 next
landed on an advertisement with a placeholder session title
and changed+playing was accepted; T10 reopened editor crop
redaction-black at exposed ~0.002).  Editors, documents,
apps, advertisers, tracks and pointer timings here appear
nowhere in the implementation.
"""
from __future__ import annotations

import pytest

import pc_text20_tasks as harness
from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.windows.app_launch import WindowInfoLite
from friday.windows.audio import MediaState

SCREEN = (0, 0, 1920, 1080)


def win(title, exe, rect, **kw):
    return {"title": title, "exe": exe, "rect": rect, **kw}


def covered(rect, rects):
    return not harness._exposed_rects(tuple(rect), rects)


# ------------------------------------------------------------- editor visual
def test_neighbour_below_exact_editor_masks_outside_only():
    # Exact editor in front; private/unknown neighbours below
    # it peek out on every side.  Their masking covers their
    # own exposed strips, never the exact editor body.
    editor = win("harbour-notes.md - Typora", "typora.exe",
                 [500, 150, 1500, 900], hwnd=11,
                 foreground=True, tabs=["harbour-notes.md"])
    private = win("Inbox - Proton Mail", "firefox.exe",
                  [0, 0, 1920, 1080], hwnd=12)
    unknown = win("Mystery Panel", "newtool.exe",
                  [300, 80, 1800, 1000], hwnd=13)
    plan = harness.redaction_plan(
        [editor, private, unknown],
        expect_title="harbour-notes.md", screen_rect=SCREEN,
        target_hwnd=11)
    assert plan["withhold"] is False
    assert plan["target_visible_fraction"] >= 0.85
    assert not covered((700, 400, 1300, 700), plan["rects"])
    # Neighbour exposed strips outside the editor are masked.
    assert covered((0, 200, 450, 800), plan["rects"])


def test_neighbour_above_editor_still_masked_over_it():
    # Privacy is not weakened: a private window genuinely
    # above the editor is masked over the editor, and the
    # exposed fraction says so honestly (recovery must bring
    # the editor front, not unmask the neighbour).
    private = win("Chats", "telegram.exe",
                  [400, 100, 1600, 950], hwnd=21)
    editor = win("field-log.txt - Notepad", "notepad.exe",
                 [500, 150, 1500, 900], hwnd=22,
                 tabs=["field-log.txt"])
    plan = harness.redaction_plan(
        [private, editor], expect_title="field-log.txt",
        screen_rect=SCREEN, target_hwnd=22)
    assert plan["target_visible_fraction"] < 0.2
    assert covered((700, 400, 1300, 700), plan["rects"])


def test_exact_editor_identity_beats_borrowed_title_window():
    # A file manager / browser naming the document is not the
    # editor; the smaller background editor window is chosen
    # and identity-verified, the borrowers are not.
    browser = win("harbour-notes.md - Brave", "brave.exe",
                  [0, 0, 1920, 1040], hwnd=31, foreground=True)
    files = win("harbour-notes.md", "rustyfiles.exe",
                [100, 100, 1700, 950], hwnd=32)
    editor = win("harbour-notes.md - Visual Studio Code",
                 "code.exe", [600, 200, 1400, 850], hwnd=33,
                 tabs=["harbour-notes.md"])
    chosen = harness.choose_declared_target(
        [browser, files, editor],
        expect_title="harbour-notes.md")
    assert chosen["hwnd"] == 33
    assert harness.target_identity_verified(
        editor, "harbour-notes.md")
    assert not harness.target_identity_verified(
        browser, "harbour-notes.md")
    assert not harness.target_identity_verified(
        files, "harbour-notes.md")


def test_frame_host_exact_document_identity_and_other_doc_rejected():
    frame = win("quay-list.txt - Notepad",
                "applicationframehost.exe",
                [500, 150, 1500, 900], hwnd=41,
                tabs=["quay-list.txt"])
    assert harness.target_identity_verified(
        frame, "quay-list.txt")
    other = win("private-diary.txt - Notepad", "notepad.exe",
                [500, 150, 1500, 900], hwnd=42,
                tabs=["private-diary.txt"])
    assert not harness.target_identity_verified(
        other, "quay-list.txt")
    # Visual judging: a visible crop of the wrong identity
    # never passes, however non-blank.
    rec = {"name": "final", "valid": True,
           "declared_target": True, "final_state": True,
           "target_content_visible": True,
           "target_identity_verified": False,
           "target_visible_fraction": 0.95,
           "target_crop_nonblank": True}
    assert harness.visual_evidence_check([rec]).ok is None


def test_only_jarvis_owned_occluders_may_minimize():
    editor = win("harbour-notes.md - Typora", "typora.exe",
                 [500, 150, 1500, 900], hwnd=51,
                 foreground=True, tabs=["harbour-notes.md"])
    card = win("JARVIS overlay", "python.exe",
               [450, 100, 1600, 950], hwnd=52,
               class_name="JarvisProgressCard")
    calc = win("Calculator", "calculatorapp.exe",
               [400, 80, 1700, 980], hwnd=53)
    # User app above the editor: preserved, never minimised.
    assert harness.jarvis_owned_occluders(
        [calc, editor], 51) == []
    # JARVIS's own card covering most of the editor: owned.
    owned = harness.jarvis_owned_occluders(
        [card, calc, editor], 51)
    assert [w["hwnd"] for w in owned] == [52]


# ------------------------------------------------------------- pointer
def test_wait_pointer_parked_rebaselines_after_external_glide():
    samples = iter([[100, 100], [300, 260], [520, 430],
                    [640, 520], [641, 520], [640, 521],
                    [640, 520], [641, 521], [640, 520],
                    [640, 521], [641, 520], [640, 520]])
    pos, parked, seen = harness.wait_pointer_parked(
        sample_fn=lambda: next(samples),
        sleep_fn=lambda _s: None, timeout_s=5)
    assert parked is True
    assert harness._pointer_near(pos, [640, 520], 2)
    assert len(seen) >= 5


def test_wait_pointer_parked_still_gliding_reports_unparked():
    state = {"x": 0}

    def sample():
        state["x"] += 90
        return [state["x"], 200]

    pos, parked, _seen = harness.wait_pointer_parked(
        sample_fn=sample, sleep_fn=lambda _s: None,
        timeout_s=0.01)
    assert parked is False
    assert pos is not None


def _pointer_check(answer, start, submit, end, moved=True,
                   parked=True, pre_submit=None):
    res = harness.CmdResult(
        "open apps", http=200, response={"answer": answer},
        real_pointer_moved=moved, pointer_start=start,
        pointer_submit=submit, pointer_end=end,
        pointer_parked=parked, pointer_pre_submit=pre_submit,
        pointer_external_pre_move=bool(
            pre_submit and submit and pre_submit != submit))
    checks = {c.name: c for c in harness.common_checks(
        res, expect_card=False)}
    return checks["real_pointer_not_moved_or_returned"]


def test_external_pre_command_move_rebaselined_passes():
    # Pointer moved during baseline enumeration, parked at
    # submit, JARVIS guard origin/final at the parked point:
    # only the JARVIS window counts, and it did not move.
    check = _pointer_check(
        "pointer[origin=1083,851 final=1083,851 "
        "attribution=no-move landings=0]",
        start=[1083, 851], submit=[1083, 851],
        end=[1083, 851], moved=False, pre_submit=[866, 681])
    assert check.ok is True
    assert "external_pre_move=True" in check.evidence


def test_move_between_submit_and_guard_unverified():
    check = _pointer_check(
        "pointer[origin=900,700 final=900,700 "
        "attribution=no-move landings=0]",
        start=[640, 520], submit=[640, 520], end=[900, 700])
    assert check.ok is None
    assert "outside guard window" in check.evidence


def test_stranded_jarvis_landing_still_fails_after_rebaseline():
    check = _pointer_check(
        "pointer[origin=640,520 final=1100,300 "
        "attribution=jarvis-returned landings=1]",
        start=[640, 520], submit=[640, 520], end=[1100, 300],
        pre_submit=[200, 200])
    assert check.ok is False


def test_unparked_pointer_at_submit_unverified_not_fail():
    check = _pointer_check(
        "pointer[origin=640,520 final=640,520 "
        "attribution=user-moved landings=0]",
        start=[640, 520], submit=[640, 520], end=[980, 760],
        parked=False)
    assert check.ok is None


def test_jarvis_window_move_returned_passes():
    check = _pointer_check(
        "pointer[origin=640,520 final=640,520 "
        "attribution=jarvis-returned landings=2]",
        start=[640, 520], submit=[640, 520], end=[640, 520])
    assert check.ok is True


# ------------------------------------------------------------- media identity
def _state(title, artist, dur=210.0, pos=30.0, playing=True,
           **kw):
    base = {"title": title, "artist": artist,
            "playing": playing, "paused": not playing,
            "position_s": pos, "duration_s": dur,
            "album": "", "subtitle": "",
            "playback_type": "music", "source": "Spotify.exe"}
    base.update(kw)
    return base


def test_harness_next_rejects_placeholder_advertisement():
    before = _state("Copper Skyline", "The Marigolds")
    ad_a = _state("\u2014", "", dur=24.0, pos=3.0)
    ad_b = _state("\u2014", "", dur=24.0, pos=6.0)
    check = harness.media_next_check(
        "next", before, ad_a, ad_b)
    assert check.ok is False
    assert "non-track" in check.evidence


def test_harness_next_rejects_branded_ad_and_episode():
    before = _state("Copper Skyline", "The Marigolds")
    branded = _state("Harbour Homes Advertisement 2 of 4",
                     "Harbour Homes", dur=31.0, pos=8.0)
    assert harness.media_next_check(
        "next", before, branded,
        _state("Harbour Homes Advertisement 2 of 4",
               "Harbour Homes", dur=31.0, pos=11.0)).ok is False
    episode = _state("Copper Skyline by The Marigolds", "",
                     dur=2400.0, pos=90.0, album="Song Stories")
    assert harness.media_next_check(
        "next", before, episode,
        _state("Copper Skyline by The Marigolds", "",
               dur=2400.0, pos=93.0,
               album="Song Stories")).ok is False


def test_harness_next_accepts_real_short_and_symbol_tracks():
    before = _state("Copper Skyline", "The Marigolds")
    # Genuine short interlude: carries its album, unlike an
    # advertisement fragment (short, no album metadata).
    interlude_a = _state("Rain Interlude", "The Marigolds",
                         dur=38.0, pos=2.0,
                         album="First Pressing")
    interlude_b = _state("Rain Interlude", "The Marigolds",
                         dur=38.0, pos=5.0,
                         album="First Pressing")
    assert harness.media_next_check(
        "next", before, interlude_a, interlude_b).ok is True
    symbol_a = _state("\u2014", "Vela Quartet", dur=312.0,
                      pos=10.0)
    symbol_b = _state("\u2014", "Vela Quartet", dur=312.0,
                      pos=13.0)
    assert harness.media_next_check(
        "next", before, symbol_a, symbol_b).ok is True
    # Changed but frozen position is not advancing proof.
    frozen = _state("Glass Orchard", "June Cartographers",
                    pos=40.0)
    assert harness.media_next_check(
        "next", before, frozen,
        _state("Glass Orchard", "June Cartographers",
               pos=40.1)).ok is False
    # Same title+artist version is not the next track.
    version = _state("Copper Skyline", "The Marigolds",
                     pos=1.0, album="Remixes")
    assert harness.media_next_check(
        "next", before, version,
        _state("Copper Skyline", "The Marigolds", pos=4.0,
               album="Remixes")).ok is False


def test_production_ad_reason_placeholder_and_branded():
    reason = DesktopSurface._media_ad_reason
    assert reason(MediaState(
        "\u2014", "", True, "Spotify.exe",
        position_s=3.0, duration_s=24.0))
    assert reason(MediaState(
        "\u2022", "Harbour Homes", True, "Spotify.exe",
        position_s=3.0, duration_s=29.0))
    assert reason(MediaState(
        "Harbour Homes", "Harbour Homes", True,
        "Spotify.exe", position_s=3.0, duration_s=29.0,
        subtitle="Advertisement 2 of 4"))
    # Real tracks are not ads: short interlude, symbol title
    # by a real artist at track length, promo word in a real
    # title by a real artist.
    assert not reason(MediaState(
        "Rain Interlude", "The Marigolds", True,
        "Spotify.exe", position_s=2.0, duration_s=38.0))
    assert not reason(MediaState(
        "\u2014", "Vela Quartet", True, "Spotify.exe",
        position_s=10.0, duration_s=312.0))
    assert not reason(MediaState(
        "Premium Hearts", "The Marigolds", True,
        "Spotify.exe", position_s=10.0, duration_s=205.0))


# ------------------------------------------------------------- production next
class _Rect:
    def __init__(self, left=0, top=0, width=300, height=40):
        self.left, self.top = left, top
        self._w, self._h = width, height

    def width(self):
        return self._w

    def height(self):
        return self._h


class _Window:
    elements = []

    def exists(self, timeout=0):
        return True

    def window_text(self):
        return "MelodyBox"

    def set_focus(self):
        pass

    def descendants(self):
        return []

    def rectangle(self):
        return _Rect(0, 0, 1400, 900)

    def type_keys(self, keys, with_spaces=False):
        pass


class _Desktop:
    def window(self, handle=None, title_re=None):
        return _Window()

    def active(self):
        return _Window()


class _QueueAudio:
    """Session whose next press walks a queue of states."""

    def __init__(self, states):
        self.states = list(states)
        self.media_state = self.states.pop(0)
        self.actions = []

    def now_playing(self, prefer_app=""):
        return self.media_state

    def media(self, action, prefer_app=""):
        self.actions.append(action)
        if action == "next" and self.states:
            self.media_state = self.states.pop(0)
        elif action == "play":
            self.media_state.playing = True
        elif action == "pause":
            self.media_state.playing = False
        return "evidence: playback"

    def advance(self, seconds):
        media = self.media_state
        if media.playing and media.position_s is not None:
            media.position_s += seconds


def _surface(audio):
    now = [0.0]

    def sleeper(seconds):
        now[0] += seconds
        audio.advance(seconds)

    return DesktopSurface(
        desktop_factory=lambda: _Desktop(),
        launcher=lambda target, argument="",
        approved_target=None: "opened",
        window_lister=lambda: [WindowInfoLite(
            42, "MelodyBox", 2, "spotify.exe",
            foreground=True, rect=(0, 0, 1500, 950))],
        audio=audio, sleeper=sleeper, clock=lambda: now[0],
        window_focuser=lambda hwnd: True)


def _track(title, artist, dur=214.0, pos=120.0):
    return MediaState(title, artist, True, "Spotify.exe",
                      position_s=pos, duration_s=dur)


def test_next_through_placeholder_ad_pod_to_real_track():
    audio = _QueueAudio([
        _track("Copper Skyline", "The Marigolds"),
        MediaState("\u2014", "", True, "Spotify.exe",
                   position_s=1.0, duration_s=24.0),
        MediaState("\u2022", "Harbour Homes", True,
                   "Spotify.exe", position_s=1.0,
                   duration_s=29.0),
        _track("Glass Orchard", "June Cartographers",
               pos=1.0),
    ])
    out = _surface(audio).media_control("next")
    assert "Glass Orchard" in out
    assert "after advertisement" in out


def test_next_only_ads_honest_error_never_accepted():
    ads = [MediaState("\u2014", f"Brand {i}", True,
                      "Spotify.exe", position_s=1.0,
                      duration_s=20.0 + i)
           for i in range(8)]
    audio = _QueueAudio(
        [_track("Copper Skyline", "The Marigolds")] + ads)
    with pytest.raises(SurfaceUnavailable) as excinfo:
        _surface(audio).media_control("next")
    text = str(excinfo.value)
    assert "could not be verified" in text
    assert "advertisement" in text.lower()


def test_next_real_track_no_ad_neighbour():
    audio = _QueueAudio([
        _track("Copper Skyline", "The Marigolds"),
        MediaState("Rain Interlude", "The Marigolds", True,
                   "Spotify.exe", position_s=1.0,
                   duration_s=38.0, album="First Pressing"),
    ])
    out = _surface(audio).media_control("next")
    assert "Rain Interlude" in out


def test_wait_pointer_parked_brief_pause_not_parked():
    # 0.24s pause mid-glide then moves again: not parked there.
    samples = iter([[208, 705]] * 3 + [[260, 881]] * 12)
    pos, parked, seen = harness.wait_pointer_parked(
        sample_fn=lambda: next(samples),
        sleep_fn=lambda _s: None, timeout_s=5)
    assert parked is True
    assert harness._pointer_near(pos, [260, 881], 2)
    assert len(seen) > 3
