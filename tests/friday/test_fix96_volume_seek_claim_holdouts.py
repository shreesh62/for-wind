"""Fix96 holdouts: volume/seek claim honesty + media-key identity.

Probed at fix95: adapter and executor accepted opposite-state
volume evidence (mute claimed over "unmuted", unmute over
"still muted", up over "volume down"), executor accepted a
seek_back claim whose read-back says seeked forward, and the
media-key fallback claimed resume over a different mid-track
identity.  Identities/levels here are unseen.
"""
from __future__ import annotations

import pytest

from friday.human.executor import HumanOperator
from friday.human.routines import RoutineStep
from friday.human.surfaces import Observation, SurfaceUnavailable
from friday.windows.audio import AudioAdapter
from tests.friday.test_fix92_placeholder_settled_claim_holdouts import (
    FakeAudio, make_surface, media)


def verify(step, out):
    return HumanOperator._verify_os_action(
        step, Observation("desktop"), Observation("desktop"), out)[0]


class Backend:
    def __init__(self, result):
        self.result = result

    def volume_control(self, action, value=""):
        return self.result


@pytest.mark.parametrize("action,result", [
    ("mute", "evidence: volume unmuted at 40% "
             "(endpoint read-back)"),
    ("unmute", "evidence: volume muted at 40% "
               "(endpoint read-back)"),
    ("up", "volume down; endpoint read-back level 0.100"),
    ("down", "volume up; endpoint read-back level 0.900"),
    ("up", "volume up done"),
    ("mute", "volume mute done"),
])
def test_adapter_rejects_opposite_or_unmeasured_volume(
        action, result):
    with pytest.raises(TypeError):
        AudioAdapter(Backend(result)).volume_control(action, "10")


@pytest.mark.parametrize("action,result", [
    ("mute", "evidence: volume muted at 40% "
             "(endpoint read-back)"),
    ("unmute", "evidence: volume unmuted at 40% "
               "(endpoint read-back)"),
    ("up", "evidence: volume 40% (endpoint read-back "
           "level 0.400, target 0.40, attempts 1)"),
    ("down", "evidence: volume 30% (endpoint read-back "
             "level 0.300, target 0.30, attempts 1)"),
])
def test_adapter_accepts_measured_volume(action, result):
    assert AudioAdapter(Backend(result)).volume_control(
        action, "10") == result


@pytest.mark.parametrize("step,out", [
    (RoutineStep("volume", "mute"),
     "evidence: volume unmuted at 40% (endpoint read-back)"),
    (RoutineStep("volume", "unmute"),
     "evidence: unmute requested; still muted"),
    (RoutineStep("volume", "up", text="10"),
     "volume down; endpoint read-back level 0.100"),
    (RoutineStep("volume", "down", text="10"),
     "volume up; endpoint read-back level 0.900"),
    (RoutineStep("volume", "up", text="10"),
     "volume up 10 done"),
    (RoutineStep("media", "seek_back", text="30"),
     "evidence: playback playing: Copper Meadow by "
     "June Alder; position 120s (seek_forward 30s)"),
    (RoutineStep("media", "seek_forward", text="30"),
     "evidence: playback playing: Copper Meadow by "
     "June Alder; position 20s (seek_back 30s)"),
])
def test_executor_rejects_opposite_claims(step, out):
    assert not verify(step, out)


@pytest.mark.parametrize("step,out", [
    (RoutineStep("volume", "mute"),
     "evidence: volume muted at 40% (endpoint read-back)"),
    (RoutineStep("volume", "unmute"),
     "evidence: volume unmuted at 40% (endpoint read-back)"),
    (RoutineStep("volume", "up", text="10"),
     "evidence: volume 40% (endpoint read-back level 0.400)"),
    (RoutineStep("media", "seek_back", text="30"),
     "evidence: playback playing: Copper Meadow by "
     "June Alder; position 20s (seek_back 30s)"),
    (RoutineStep("media", "seek_to", text="60"),
     "evidence: playback paused: Copper Meadow by "
     "June Alder; position 60s (seek_to 60s)"),
])
def test_executor_accepts_matching_claims(step, out):
    assert verify(step, out)


def test_media_key_resume_rejects_different_identity():
    before = media("Copper Meadow", "June Alder", pos=40.0,
                   playing=False)
    audio = FakeAudio(media("Harbour Lights", "Iona Fields",
                            pos=90.0, playing=True))
    surface, _now = make_surface(audio)
    surface.press_key = lambda key: None
    cause = SurfaceUnavailable("session refused")
    with pytest.raises(SurfaceUnavailable):
        surface._media_key_fallback(
            audio, "play", before, cause, prefer_app="spotify")


def test_media_key_resume_accepts_same_identity():
    before = media("Copper Meadow", "June Alder", pos=40.0,
                   playing=False)
    audio = FakeAudio(media("Copper Meadow", "June Alder",
                            pos=41.0, playing=True))
    surface, _now = make_surface(audio)
    surface.press_key = lambda key: None
    out = surface._media_key_fallback(
        audio, "play", before, SurfaceUnavailable("x"),
        prefer_app="spotify")
    assert "playback playing: Copper Meadow" in out
