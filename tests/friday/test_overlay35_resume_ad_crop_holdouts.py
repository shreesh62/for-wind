"""Overlay35 holdouts: resume end-of-track wrap/transition,
advertiser-identity next rejection, stale target-crop
freshness.

Generalised from smoke 20261222-033347 (resume check read a
wrap as not-advancing; next landed on a brand named in both
title and artist with no album and the previous track's
duration and was accepted; two tasks' target crops were
byte-identical paused frames beside playing claims).
Tracks, advertisers, apps and timings here appear nowhere
in the implementation.
"""
from __future__ import annotations

import pytest

import pc_text20_tasks as harness
from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.verification.screenshot_evidence import (
    capture_screenshot, is_stale_duplicate)
from friday.windows.app_launch import WindowInfoLite
from friday.windows.audio import MediaState

SCREEN = (0, 0, 1920, 1080)
FULL = [0, 0, 1920, 1040]


def state(title, artist, dur=214.0, pos=30.0, playing=True,
          **kw):
    base = {"title": title, "artist": artist,
            "playing": playing, "paused": not playing,
            "position_s": pos, "duration_s": dur,
            "album": "", "subtitle": "",
            "playback_type": "music", "source": "Spotify.exe"}
    base.update(kw)
    return base


def paused_before(pos=186.0, dur=214.0):
    return state("Velvet Cartographer", "Iona Fields",
                 dur=dur, pos=pos, playing=False,
                 album="Maps for Rain")


# ------------------------------------------------------------- resume
def test_resume_wrap_to_successor_advancing_passes():
    before = paused_before()
    samples = [
        (0.0, state("Velvet Cartographer", "Iona Fields",
                    pos=209.0, album="Maps for Rain")),
        (0.5, state("Velvet Cartographer", "Iona Fields",
                    pos=213.4, album="Maps for Rain")),
        (1.0, state("Cinder Parade", "The Low Hours",
                    dur=187.0, pos=0.4, album="Ember Days")),
        (1.5, state("Cinder Parade", "The Low Hours",
                    dur=187.0, pos=1.1, album="Ember Days")),
    ]
    check = harness.media_resume_check("resume", before,
                                       samples)
    assert check.ok is True
    assert "Cinder Parade" in check.evidence


def test_resume_same_track_advancing_and_restart_pass():
    before = paused_before(pos=60.0)
    advancing = [(0.0, state("Velvet Cartographer",
                             "Iona Fields", pos=61.2,
                             album="Maps for Rain"))]
    assert harness.media_resume_check(
        "resume", before, advancing).ok is True
    # Loop restart: position wraps near zero and advances.
    before_end = paused_before(pos=210.0)
    wrapped = [
        (0.0, state("Velvet Cartographer", "Iona Fields",
                    pos=0.3, album="Maps for Rain")),
        (0.5, state("Velvet Cartographer", "Iona Fields",
                    pos=1.0, album="Maps for Rain")),
    ]
    assert harness.media_resume_check(
        "resume", before_end, wrapped).ok is True


def test_resume_still_paused_and_frozen_fail():
    before = paused_before(pos=60.0)
    paused = [(0.0, paused_before(pos=60.0)),
              (1.0, paused_before(pos=60.0))]
    assert harness.media_resume_check(
        "resume", before, paused).ok is False
    frozen = [(0.0, state("Velvet Cartographer",
                          "Iona Fields", pos=60.0,
                          album="Maps for Rain")),
              (1.5, state("Velvet Cartographer",
                          "Iona Fields", pos=60.1,
                          album="Maps for Rain")),
              (3.0, state("Velvet Cartographer",
                          "Iona Fields", pos=60.1,
                          album="Maps for Rain"))]
    check = harness.media_resume_check("resume", before,
                                       frozen)
    assert check.ok is False
    assert "frozen" in check.evidence


def test_resume_already_playing_unattributable():
    before = state("Velvet Cartographer", "Iona Fields",
                   pos=60.0, album="Maps for Rain")
    samples = [(0.0, state("Velvet Cartographer",
                           "Iona Fields", pos=63.0,
                           album="Maps for Rain"))]
    assert harness.media_resume_check(
        "resume", before, samples).ok is None


def test_resume_advertiser_transition_fails():
    before = paused_before(pos=210.0)
    samples = [
        (0.0, state("Northbeam Motors", "Northbeam Motors",
                    dur=214.0, pos=2.0)),
        (0.5, state("Northbeam Motors", "Northbeam Motors",
                    dur=214.0, pos=3.0)),
    ]
    check = harness.media_resume_check("resume", before,
                                       samples)
    assert check.ok is False
    assert "advertisement" in check.evidence


def test_resume_single_thin_sample_unverified():
    before = paused_before(pos=60.0)
    samples = [(0.0, state("Velvet Cartographer",
                           "Iona Fields", pos=60.1,
                           album="Maps for Rain"))]
    assert harness.media_resume_check(
        "resume", before, samples).ok is None
    assert harness.media_resume_check(
        "resume", before, []).ok is None
    assert harness.media_resume_check(
        "resume", None, samples).ok is None


def test_transport_identity_elapsed_end_of_track():
    before = MediaState(
        "Velvet Cartographer", "Iona Fields", False,
        "Spotify.exe", position_s=170.0, duration_s=214.0,
        album="Maps for Rain")
    successor = MediaState(
        "Cinder Parade", "The Low Hours", True,
        "Spotify.exe", position_s=1.0, duration_s=187.0,
        album="Ember Days")
    ok = DesktopSurface._transport_identity_ok
    # 44s left at sampling: a prompt check cannot claim the
    # successor, a slow verification ladder legitimately can.
    assert not ok(before, successor, "play", elapsed_s=2.0)
    assert ok(before, successor, "play", elapsed_s=40.0)
    # Advertiser landing is never the successor, however long.
    ad = MediaState("Northbeam Motors", "Northbeam Motors",
                    True, "Spotify.exe", position_s=2.0,
                    duration_s=214.0)
    assert not ok(before, ad, "play", elapsed_s=90.0)
    # Mid-track different identity stays rejected promptly.
    mid = MediaState("Velvet Cartographer", "Iona Fields",
                     False, "Spotify.exe", position_s=30.0,
                     duration_s=214.0, album="Maps for Rain")
    assert not ok(mid, successor, "play", elapsed_s=5.0)


# ------------------------------------------------- advertiser identity
def test_harness_next_rejects_advertiser_identity():
    before = state("Velvet Cartographer", "Iona Fields",
                   dur=214.0, pos=200.0,
                   album="Maps for Rain")
    ad_a = state("Northbeam Motors", "Northbeam Motors",
                 dur=214.0, pos=3.0)
    ad_b = state("Northbeam Motors", "Northbeam Motors",
                 dur=214.0, pos=6.0)
    check = harness.media_next_check("next", before,
                                     ad_a, ad_b)
    assert check.ok is False
    assert "advertiser" in check.evidence
    # Ad-length advertiser shape is rejected without a
    # previous-duration match too.
    short_ad = state("Northbeam Motors", "Northbeam Motors",
                     dur=28.0, pos=3.0)
    assert harness.media_identity_reject_reason(short_ad)


def test_harness_next_accepts_self_titled_real_track():
    before = state("Velvet Cartographer", "Iona Fields",
                   dur=214.0, album="Maps for Rain")
    # Self-titled track with album metadata, even at the
    # previous duration, is a real track.
    a = state("Harbourline", "Harbourline", dur=214.0,
              pos=2.0, album="Harbourline")
    b = state("Harbourline", "Harbourline", dur=214.0,
              pos=5.0, album="Harbourline")
    assert harness.media_next_check(
        "next", before, a, b).ok is True
    # No album metadata but its own (different, track-length)
    # duration: not enough to call it an advertisement.
    c = state("Harbourline", "Harbourline", dur=176.0,
              pos=2.0)
    d = state("Harbourline", "Harbourline", dur=176.0,
              pos=5.0)
    assert harness.media_next_check(
        "next", before, c, d).ok is True


def test_production_ad_reason_advertiser_identity():
    reason = DesktopSurface._media_ad_reason
    previous = MediaState(
        "Velvet Cartographer", "Iona Fields", True,
        "Spotify.exe", position_s=200.0, duration_s=214.0,
        album="Maps for Rain")
    ad = MediaState("Northbeam Motors", "Northbeam Motors",
                    True, "Spotify.exe", position_s=3.0,
                    duration_s=214.0)
    assert "advertiser" in reason(ad, previous=previous)
    assert reason(MediaState(
        "Northbeam Motors", "Northbeam Motors", True,
        "Spotify.exe", position_s=3.0, duration_s=25.0))
    # Real self-titled / own-duration tracks are not ads.
    assert not reason(MediaState(
        "Harbourline", "Harbourline", True, "Spotify.exe",
        position_s=3.0, duration_s=214.0,
        album="Harbourline"), previous=previous)
    assert not reason(MediaState(
        "Harbourline", "Harbourline", True, "Spotify.exe",
        position_s=3.0, duration_s=176.0),
        previous=previous)


# ------------------------------------------------- production skip
class FakeAudio:
    def __init__(self, media, on_next=None):
        self.media_state = media
        self.on_next = on_next
        self.actions = []

    def now_playing(self, prefer_app=""):
        return self.media_state

    def media(self, action, prefer_app=""):
        self.actions.append((action, prefer_app))
        if action == "next" and self.on_next:
            self.on_next()
        elif action == "play":
            self.media_state.playing = True
        elif action == "pause":
            self.media_state.playing = False
        return "evidence: playback"

    def advance(self, seconds):
        media = self.media_state
        if media.playing and media.position_s is not None:
            media.position_s += seconds


class FakeWindow:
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
        class Rect:
            left, top = 0, 0

            def width(self):
                return 1400

            def height(self):
                return 900
        return Rect()

    def type_keys(self, keys, with_spaces=False):
        pass


class FakeDesktop:
    def __init__(self, window):
        self._window = window

    def window(self, handle=None, title_re=None):
        return self._window

    def active(self):
        return self._window


def make_surface(audio):
    now = [0.0]
    window = FakeWindow()

    def sleeper(seconds):
        now[0] += seconds
        audio.advance(seconds)

    surface = DesktopSurface(
        desktop_factory=lambda: FakeDesktop(window),
        launcher=lambda target, argument="",
        approved_target=None: "opened",
        window_lister=lambda: [WindowInfoLite(
            42, "Velvet Cartographer - Iona Fields", 2,
            "spotify.exe", foreground=True,
            rect=(0, 0, 1500, 950))],
        audio=audio, sleeper=sleeper, clock=lambda: now[0],
        window_focuser=lambda hwnd: True)
    return surface


def playing_before():
    return MediaState(
        "Velvet Cartographer", "Iona Fields", True,
        "Spotify.exe", position_s=200.0, duration_s=214.0,
        album="Maps for Rain")


def test_verify_skip_advertiser_landing_is_ad_not_ok():
    audio = FakeAudio(MediaState(
        "Northbeam Motors", "Northbeam Motors", True,
        "Spotify.exe", position_s=3.0, duration_s=214.0))
    surface = make_surface(audio)
    status, media = surface._verify_skip(
        audio, "next", playing_before(), budget_s=2.0)
    assert status == "ad"
    assert media.title == "Northbeam Motors"


def test_next_escapes_advertiser_to_real_track():
    # First press lands on the advertiser insertion; the
    # bounded ad handling must move past it and only claim
    # the real changed track.
    landings = [
        MediaState("Northbeam Motors", "Northbeam Motors",
                   True, "Spotify.exe", position_s=3.0,
                   duration_s=214.0),
        MediaState("Cinder Parade", "The Low Hours", True,
                   "Spotify.exe", position_s=1.0,
                   duration_s=187.0, album="Ember Days"),
    ]
    audio = FakeAudio(playing_before())

    def on_next():
        if landings:
            audio.media_state = landings.pop(0)

    audio.on_next = on_next
    surface = make_surface(audio)
    surface.press_key = lambda key: on_next() or "key sent"
    out = surface.media_control("next")
    assert "Cinder Parade" in out
    assert "Northbeam" not in out.split("| playback")[1]


def test_next_only_advertiser_never_claims_success():
    audio = FakeAudio(playing_before())

    def on_next():
        audio.media_state = MediaState(
            "Northbeam Motors", "Northbeam Motors", True,
            "Spotify.exe", position_s=3.0,
            duration_s=214.0)

    audio.on_next = on_next
    surface = make_surface(audio)
    surface.press_key = lambda key: on_next() or "key sent"
    # Waiting out the insertion is bounded and, in this
    # fake, the advertiser never leaves: honest error.
    surface._wait_out_ad = lambda *a, **k: None
    with pytest.raises(SurfaceUnavailable):
        surface.media_control("next")


# ------------------------------------------------------- crop freshness
def test_stale_crop_duplicate_scoping():
    records = [{"name": "T02-spotify-playing",
                "target_crop_sha256": "abc123"}]
    dup = harness.stale_crop_duplicate(
        records, "T03-spotify-controls", "abc123")
    assert dup is not None
    assert dup["name"] == "T02-spotify-playing"
    # Same task frame pair: legitimate identical frames.
    assert harness.stale_crop_duplicate(
        records, "T02-spotify-playing-b", "abc123") is None
    # Different content / no hash: not stale by this rule.
    assert harness.stale_crop_duplicate(
        records, "T03-spotify-controls", "def456") is None
    assert harness.stale_crop_duplicate(
        records, "T03-spotify-controls", "") is None


def test_visual_check_stale_or_mismatch_final_unverified():
    base = {"name": "T03-spotify-controls", "valid": True,
            "declared_target": True, "final_state": True,
            "target_content_visible": True,
            "target_identity_verified": True,
            "target_visible_fraction": 1.0,
            "target_crop_nonblank": True,
            "target_crop_path": "x-target.png",
            "reason": "ok"}
    assert harness.visual_evidence_check([base]).ok is True
    stale = dict(base, stale_crop=True,
                 stale_crop_duplicate_of="T02-spotify-playing")
    check = harness.visual_evidence_check([stale])
    assert check.ok is None
    assert "stale_crop=True" in check.evidence
    mismatch = dict(base, media_state_mismatch=True)
    assert harness.visual_evidence_check(
        [mismatch]).ok is None


def _bare_harness(tmp_path):
    h = harness.Harness.__new__(harness.Harness)
    h.shots = tmp_path / "screenshots"
    h.shots.mkdir(parents=True)
    h.shots_taken = []
    h._exe_cache = {}
    h.logs = []
    h.log = lambda kind, **kw: h.logs.append((kind, kw))
    return h


def _shot_setup(h, monkeypatch, colours, media=None):
    from PIL import Image
    target = {"title": "Track - Singer", "exe": "spotify.exe",
              "rect": FULL, "foreground": True, "hwnd": 42}
    monkeypatch.setattr(harness, "windows",
                        lambda *a, **k: [dict(target)])
    monkeypatch.setattr(harness, "virtual_screen_rect",
                        lambda: SCREEN)
    monkeypatch.setattr(
        harness, "bring_window_forward",
        lambda hwnd, raise_above_topmost=False:
        (True, "foreground_topmost_hold"
         if raise_above_topmost else "foreground"))
    monkeypatch.setattr(harness, "clear_window_topmost",
                        lambda hwnd: None)
    monkeypatch.setattr(harness.time, "sleep",
                        lambda seconds: None)
    grabs = {"count": 0}

    def fake_screenshot(path, redact_rects=(), verify=None,
                        screen_rect=None):
        # Capture-time re-verification is mandatory:
        # a shot without a verify callback is unverified.
        assert verify is not None and verify()
        colour = colours[min(grabs["count"],
                             len(colours) - 1)]
        grabs["count"] += 1
        img = Image.new("RGB", (1920, 1080), colour)
        from PIL import ImageDraw
        draw = ImageDraw.Draw(img)
        for x in range(0, 1920, 160):
            draw.rectangle([x, 0, x + 80, 1080],
                           fill=(200, 200, 210))
        for y in range(0, 1080, 160):
            draw.rectangle([0, y, 1920, y + 40],
                           fill=(90, 90, 110))
        img.save(path)
        return harness.file_sha256(path)

    monkeypatch.setattr(harness, "screenshot",
                        fake_screenshot)
    if media is not None:
        monkeypatch.setattr(harness, "gsmtc_state",
                            lambda prefer="spotify": media)
    return grabs


def test_shot_identical_crop_earlier_task_retakes_then_unverified(
        tmp_path, monkeypatch):
    h = _bare_harness(tmp_path)
    grabs = _shot_setup(h, monkeypatch, [(30, 30, 60)])
    first = h.shot("T02-spotify-playing",
                   expect_exe="spotify.exe",
                   bring_target_forward=True)
    assert first is not None
    assert h.shots_taken[-1]["target_content_visible"] is True
    assert h.shots_taken[-1]["target_crop_sha256"]
    assert h.shots_taken[-1]["captured_at"] > 0
    before_grabs = grabs["count"]
    second = h.shot("T03-spotify-controls",
                    expect_exe="spotify.exe",
                    bring_target_forward=True)
    assert second is not None
    # Retook bounded times trying for a fresh frame...
    assert grabs["count"] - before_grabs >= 2
    rec = h.shots_taken[-1]
    # ...and the still-identical crop is stale/unverified,
    # never passed on exposed fraction.
    assert rec["stale_crop"] is True
    assert rec["stale_crop_duplicate_of"] == \
        "T02-spotify-playing"
    assert rec["target_content_visible"] is False
    assert harness.visual_evidence_check(
        [rec]).ok is None


def test_shot_stale_crop_repaint_retake_recovers(
        tmp_path, monkeypatch):
    h = _bare_harness(tmp_path)
    _shot_setup(h, monkeypatch,
                [(30, 30, 60), (30, 30, 60), (60, 30, 30)])
    h.shot("T02-spotify-playing", expect_exe="spotify.exe",
           bring_target_forward=True)
    h.shot("T03-spotify-controls", expect_exe="spotify.exe",
           bring_target_forward=True)
    rec = h.shots_taken[-1]
    assert rec["stale_crop"] is False
    assert rec["target_content_visible"] is True


def test_shot_media_state_mismatch_unverified(
        tmp_path, monkeypatch):
    h = _bare_harness(tmp_path)
    media = state("Velvet Cartographer", "Iona Fields",
                  pos=60.0, playing=False)
    _shot_setup(h, monkeypatch, [(30, 30, 60)], media=media)
    h.shot("T02-spotify-playing", expect_exe="spotify.exe",
           bring_target_forward=True,
           expect_media_playing=True)
    rec = h.shots_taken[-1]
    assert rec["media_playing_at_capture"] is False
    assert rec["media_state_mismatch"] is True
    assert rec["target_content_visible"] is False
    assert harness.visual_evidence_check([rec]).ok is None


def test_screenshot_evidence_stale_duplicate(
        tmp_path, monkeypatch):
    monkeypatch.setenv("FRIDAY_EVIDENCE_DIR", str(tmp_path))

    class _FakeShot:
        def save(self, path):
            with open(path, "wb") as f:
                f.write(b"\x89PNG\r\n\x1a\n" + b"7" * 300)

    class _FakeCapture:
        def grab(self):
            return _FakeShot()

    first = capture_screenshot(label="one",
                               screen_capture=_FakeCapture())
    assert first.is_real is True
    assert first.sha256
    assert first.captured_at > 0
    second = capture_screenshot(
        label="two", screen_capture=_FakeCapture(),
        previous_digests=[first])
    assert second.stale_duplicate is True
    assert second.is_real is False
    assert is_stale_duplicate(first.sha256, [first.sha256])
    assert not is_stale_duplicate("", [first.sha256])
    assert not is_stale_duplicate(first.sha256, [])
