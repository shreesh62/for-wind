"""Urgent PC echo loop 2026-12-20: barge-in must hard-stop TTS,
never listen to still-playing own voice."""
import struct
import threading

from friday.profile.model import Profile
from friday.voice.loop import VoiceLoop
from friday.voice.pipeline import BARGE_FRAMES, COOLDOWN_FRAMES, VoicePipeline
from friday.voice.streaming import InterruptibleSpeaker

FRAME = struct.pack("<512h", *([8000] * 512))


class Wake:
    def __init__(self):
        self.hits = 0

    def detect(self, frame):
        self.hits += 1
        return True


class VAD:
    def probability(self, frame):
        return 1.0

    def reset(self):
        pass


class TTS:
    def __init__(self):
        self.texts = []

    def synthesize(self, text):
        self.texts.append(text)
        return b"\x01\x00" * 1600


def make_pipe():
    prof = Profile(language="hinglish")
    prof.set_enabled("voice_listening", True)
    return VoicePipeline(prof, wake=Wake(), vad=VAD(), tts=TTS(),
                         play=lambda audio: None)


def test_barge_hard_stops_discards_echo_and_cools_down():
    pipe = make_pipe()
    stopped = []
    pipe.speaker_busy = lambda: True
    pipe.on_interrupt = lambda: stopped.append(True)
    for _ in range(BARGE_FRAMES):
        assert pipe.feed_frame(FRAME) is None
    assert stopped == [True]
    assert pipe.state.value == "idle"  # not listening to own TTS
    assert pipe._buffer == [] and pipe._preroll == []
    pipe.speaker_busy = lambda: False
    hits = pipe.wake.hits
    for _ in range(COOLDOWN_FRAMES):
        assert pipe.feed_frame(FRAME) is None
    assert pipe.wake.hits == hits  # no wake needed after barge
    assert pipe.state.value == "listening"


def test_loop_wires_interrupt_to_speaker():
    pipe = make_pipe()
    loop = VoiceLoop(pipe)
    played = []
    loop.speaker._play = lambda audio, stop: played.append(audio)
    assert pipe.on_interrupt is not None
    pipe.speaker_busy = lambda: True
    for _ in range(BARGE_FRAMES):
        pipe.feed_frame(FRAME)
    assert pipe.state.value == "idle"


def test_speaker_queue_hard_cap():
    gate = threading.Event()
    speaker = InterruptibleSpeaker(
        synthesize=lambda x: x,
        play=lambda audio, stop: gate.wait(2))
    accepted = [speaker.say(b"x" * 100) for _ in range(30)]
    # Hard cap bites (some rejected) without refusing
    # everything: <= MAX_PENDING alone would pass at zero.
    assert 0 < sum(accepted) <= InterruptibleSpeaker.MAX_PENDING
    assert not all(accepted)
    speaker.interrupt()
    gate.set()


def test_speak_reply_capped():
    pipe = make_pipe()
    assert pipe.speak(" ".join(f"Sentence {i} here." for i in range(30)))
    # Exactly the first six sentences are synthesized.
    assert pipe.tts.texts == [f"Sentence {i} here."
                              for i in range(6)]
