"""Overlay33 holdouts: repeated context phases for next,
foreground exact editor vs stale enumeration order.

Generalised from smoke 20261222-024453 (next exhausted 26
same-song versions after one context escape; reopened editor
foreground/topmost-held yet crop redaction-black at exposed
0.0024 from a neighbour enumerated above it).  Editors,
documents, tracks and rects here appear nowhere in the
implementation.
"""
from __future__ import annotations

import pc_text20_tasks as harness
from friday.human.surfaces import DesktopSurface
from friday.windows.app_launch import WindowInfoLite
from friday.windows.audio import MediaState

SCREEN = (0, 0, 1920, 1080)


def win(title, exe, rect, **kw):
    return {"title": title, "exe": exe, "rect": rect, **kw}


def covered(rect, rects):
    return not harness._exposed_rects(tuple(rect), rects)


# ------------------------------------------------------------- editor visual
def test_foreground_editor_stale_order_neighbour_scoped():
    # Neighbour enumerated ABOVE the exact editor, but the
    # editor is foreground and the neighbour is not topmost:
    # physically the neighbour cannot cover it, so masking
    # scopes outside the editor and the fraction is honest.
    neighbour = win("Inbox - Proton Mail", "firefox.exe",
                    [0, 0, 1920, 1080], hwnd=71)
    editor = win("tide-table.md - Typora", "typora.exe",
                 [500, 150, 1500, 900], hwnd=72,
                 foreground=True, topmost=True,
                 tabs=["tide-table.md"])
    plan = harness.redaction_plan(
        [neighbour, editor], expect_title="tide-table.md",
        screen_rect=SCREEN, target_hwnd=72)
    assert plan["withhold"] is False
    assert plan["target_visible_fraction"] >= 0.85
    assert not covered((700, 400, 1300, 700), plan["rects"])
    # Neighbour exposed strips outside the editor still masked.
    assert covered((0, 200, 450, 800), plan["rects"])


def test_topmost_neighbour_over_foreground_editor_masked():
    # Privacy not weakened: a topmost neighbour really can
    # sit over a foreground editor; it keeps full masking
    # and the fraction says covered (recovery raises the
    # editor above topmost, never unmasks the neighbour).
    neighbour = win("Chats", "telegram.exe",
                    [400, 100, 1600, 950], hwnd=81,
                    topmost=True)
    editor = win("tide-table.md - Typora", "typora.exe",
                 [500, 150, 1500, 900], hwnd=82,
                 foreground=True, tabs=["tide-table.md"])
    plan = harness.redaction_plan(
        [neighbour, editor], expect_title="tide-table.md",
        screen_rect=SCREEN, target_hwnd=82)
    assert plan["target_visible_fraction"] < 0.2
    assert covered((700, 400, 1300, 700), plan["rects"])


def test_background_editor_neighbour_above_still_masked():
    # Editor not foreground: enumeration order stands, a
    # neighbour above it masks over it as before.
    neighbour = win("Inbox - Proton Mail", "firefox.exe",
                    [0, 0, 1920, 1080], hwnd=91)
    editor = win("tide-table.md - Typora", "typora.exe",
                 [500, 150, 1500, 900], hwnd=92,
                 tabs=["tide-table.md"])
    plan = harness.redaction_plan(
        [neighbour, editor], expect_title="tide-table.md",
        screen_rect=SCREEN, target_hwnd=92)
    assert plan["target_visible_fraction"] < 0.2
    assert covered((700, 400, 1300, 700), plan["rects"])


# ------------------------------------------------------------- media next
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
        return "evidence: playback"

    def advance(self, seconds):
        media = self.media_state
        if media.playing and media.position_s is not None:
            media.position_s += seconds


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
    return surface


def version_audio():
    state = {"album": 0}

    def on_next():
        state["album"] += 1
        audio.media_state = MediaState(
            "Copper Skyline", "The Marigolds", True,
            "Spotify.exe", position_s=0.4, duration_s=210.0,
            album=f"Reissue {state['album']}")

    audio = FakeAudio(MediaState(
        "Copper Skyline", "The Marigolds", True,
        "Spotify.exe", position_s=90.0, duration_s=210.0,
        album="First Pressing"), on_next=on_next)
    return audio


def test_next_repeated_context_phases_escape_eventually():
    # First two context escapes find only versions; the
    # third, at a later version threshold, lands a genuinely
    # different track.  One-shot escape + blind skipping to
    # the cap was the failure.
    audio = version_audio()
    surface = make_surface(audio)
    phases = []

    def fake_jump(audio_, action, before, deadline, phase=0):
        phases.append(phase)
        if phase < 2:
            return None, f"phase {phase} only versions"
        media = MediaState(
            "Winter Apiary", "The Marigolds", True,
            "Spotify.exe", position_s=0.4, duration_s=200.0,
            album="First Pressing")
        audio_.media_state = media
        return media, "context rows different=1"

    surface._spotify_queue_jump = fake_jump
    out = surface.media_control("next")
    assert "Winter Apiary" in out
    assert phases == [0, 1, 2]
    assert "context phase 3" in out
    # Escaped well before the 25-version cap.
    assert [a for a, _p in audio.actions].count("next") <= 12


def test_next_context_phases_bounded_honest_error():
    # Every phase finds only versions: bounded escapes, then
    # an honest error -- never a version claimed as next.
    audio = version_audio()
    surface = make_surface(audio)
    phases = []

    def fake_jump(audio_, action, before, deadline, phase=0):
        phases.append(phase)
        return None, "only versions"

    surface._spotify_queue_jump = fake_jump
    try:
        surface.media_control("next")
        raise AssertionError("expected honest error")
    except Exception as exc:
        assert "could not be verified" in str(exc)
    assert phases == [0, 1, 2, 3]
