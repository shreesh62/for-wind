"""Overlay28 evidence-order holdouts.

Generalised from the overlay27 PC installer run: the same
next-track tests passed on the VM but failed on the real
machine, where the whole-command pointer guard returns a real
``pointer[origin=... final=... attribution=...]`` note (empty
off Windows).  Bundled ahead of the evidence body, that note
pushed the media skip counters past the early-evidence bounds
a harness reads before truncating the answer.  These holdouts
drive the real media path with pointer/desktop/modal
diagnostics longer than the real ones, unseen titles
throughout: vision counters and skip counters must stay
early, and every diagnostic must still be present.
"""
from __future__ import annotations

import pytest

from friday.human.surfaces import SurfaceUnavailable
from friday.windows.audio import MediaState
from tests.friday.test_overlay14_general_holdouts import (
    FakeAudio, FakeWindow, make_surface)

# Longer than any real pointer note (large coordinates plus
# extra fields): ordering must not depend on its length.
POINTER_EVIDENCE = (
    "pointer[origin=2460,1395 final=2460,1395 "
    "attribution=no-move restored=0 samples=48 "
    "trajectory=stationary foreground=unchanged]")
DESKTOP_DIAG = (
    "desktop-awareness[inventory=17 modals=1 dismissed=1 "
    "stale_closed=0 preserved=16 duplicates=0 minimized=3 "
    "closed_windows=0 ledger_corrupt=0 reason=media "
    "signature=stable occlusion=none]")
MODAL_DIAG = (
    "modal-recovery[phase=media-start found=1 dismissed=1 "
    "method=invoke gone=1 host=editor neighbours=preserved "
    "selected_tab=unchanged focus=restored]")


class LongGuard:
    evidence = POINTER_EVIDENCE

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def expect(self, point):
        pass


class VersionQueueAudio(FakeAudio):
    """Same title+artist versions, then a different track."""

    def __init__(self, versions):
        super().__init__(MediaState(
            "Copper Skyline", "The Night Ferries", True,
            "Spotify.exe", position_s=88.0, duration_s=231.0,
            album="First Pressing"))
        self.versions = versions
        self.presses = 0
        self.on_media = None

    def media(self, action, prefer_app=""):
        self.actions.append(action)
        if self.on_media is not None:
            self.on_media()
        if action == "next":
            self.presses += 1
            if self.presses <= self.versions:
                self.media_state = MediaState(
                    "Copper Skyline", "The Night Ferries",
                    True, "Spotify.exe", position_s=1.0,
                    duration_s=231.0,
                    album=f"Reissue {self.presses}")
            else:
                self.media_state = MediaState(
                    "Winter Platform", "Ana Sol", True,
                    "Spotify.exe", position_s=1.0,
                    duration_s=176.0, album="Platform")
        elif action == "play":
            self.media_state.playing = True
        return "evidence: playback"


def surface_with_long_diagnostics(audio):
    surface, _now = make_surface(audio, FakeWindow())
    surface._pointer_guard_factory = lambda **kw: LongGuard()

    def accumulate_diagnostics():
        # Diagnostics gathered during the command, as the
        # desktop-awareness and modal-recovery passes leave
        # them on the surface for the wrapper to report.
        surface._desktop_awareness_diag = DESKTOP_DIAG
        surface._modal_recovery_diag = MODAL_DIAG

    audio.on_media = accumulate_diagnostics
    return surface


@pytest.mark.parametrize("versions", [0, 3, 25])
def test_next_success_counters_early_despite_diagnostics(
        versions):
    audio = VersionQueueAudio(versions)
    surface = surface_with_long_diagnostics(audio)
    out = surface.media_control("next")
    assert "Winter Platform" in out
    assert f"version_skips={versions}" in out
    # Key counters early, however long the diagnostics are.
    assert out.index("vision-counters[") < 30
    assert out.index("skips=") < 130
    assert "version_skips=" in out[:160]
    # Diagnostics kept, after the counters, before the detail.
    assert POINTER_EVIDENCE in out
    assert DESKTOP_DIAG in out
    assert MODAL_DIAG in out
    assert out.index("skips=") < out.index("pointer[")
    assert out.index("pointer[") < out.index("playback playing")
    assert audio.presses == versions + 1


def test_next_error_counters_early_despite_diagnostics():
    audio = VersionQueueAudio(40)
    surface = surface_with_long_diagnostics(audio)
    with pytest.raises(SurfaceUnavailable) as excinfo:
        surface.media_control("next")
    text = str(excinfo.value)
    assert text.index("vision-counters[") == 0
    assert "version_skips=" in text[:160]
    assert "still Copper Skyline" in text
    # Diagnostics kept, after the counters, before the detail.
    assert POINTER_EVIDENCE in text
    assert DESKTOP_DIAG in text
    assert MODAL_DIAG in text
    assert text.index("skips=") < text.index("pointer[")
    assert text.index("pointer[") < text.index(
        "track could not be verified")
    assert audio.presses <= 28
