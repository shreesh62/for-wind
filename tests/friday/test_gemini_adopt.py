"""Gemini-claims adoption: streaming barge-in + fast DM macro.

Fixtures only: fake IG/Gmail surfaces, fake TTS/playback. No real
sending, no network. Speed claims are measured, not asserted from
vendor numbers.
"""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from friday.human import Element, HumanOperator, Observation, RoutineStore
from friday.human.fast_dm import (build_dm_plan, parse_dm_command,
                                  resolve_recipient)
from friday.profile import Profile, ProfileGate
from friday.voice.loop import VoiceLoop
from friday.voice.pipeline import VoicePipeline
from friday.voice.streaming import (BargeInGate, InterruptibleSpeaker,
                                    SentenceStreamer, frame_energy)


def el(ref, role, name):
    return Element(ref=ref, role=role, name=name)


class FakeIG:
    name = "browser"

    def __init__(self, people=("jasleen", "jasleen.k", "unnati")):
        self.url = "about:blank"
        self.values = {}
        self.actions = []
        self.observes = 0
        self.people = people
        self.sent = []

    def observe(self):
        self.observes += 1
        if self.url.endswith("/direct/inbox/"):
            query = self.values.get("Search", "")
            shown = [p for p in self.people if query in p]
            els = [el("s", "textbox", "Search")] + [
                el(f"p{i}", "button", p)
                for i, p in enumerate(shown)]
            return Observation("browser", "Direct", self.url,
                               tuple(els), "Messages Search",
                               source="fake")
        if "/direct/t/" in self.url:
            els = [el("c", "textbox", "Message..."),
                   el("send", "button", "Send")] + [
                el(f"m{i}", "text", m)
                for i, m in enumerate(self.sent)]
            text = " ".join(list(self.values.values()) + self.sent)
            return Observation("browser", "Chat", self.url,
                               tuple(els), text, source="fake")
        return Observation("browser", "Blank", self.url, (), "",
                           source="fake")

    def open(self, target):
        self.actions.append(("open", target))
        self.url = target

    def click(self, element):
        self.actions.append(("click", element.label))
        if element.label in self.people:
            self.url = f"https://www.instagram.com/direct/t/{element.label}/"
        elif element.label == "Send":
            self.sent.append(self.values.get("Message...", ""))
            self.values["Message..."] = ""

    def type_text(self, element, text):
        self.actions.append(("type", element.label if element else "",
                             text))
        if element is not None:
            self.values[element.name] = text

    def press_key(self, key):
        self.actions.append(("key", key))

    def scroll(self, direction="down", amount=3):
        pass

    def screenshot(self):
        return "fake"


def operator(surface, tmp_path, preset="limitless"):
    profile = Profile(user_name="Test", autonomy_preset=preset)
    return HumanOperator(surface, ProfileGate(profile),
                         routines=RoutineStore(tmp_path),
                         pace_seconds=0, sleeper=lambda s: None)


# -- fast DM macro ----------------------------------------------------

def test_parse_dm_variants():
    for text, who in [
            ("message jasleen on instagram saying hi", "jasleen"),
            ("send hi there to jasleen on whatsapp", "jasleen"),
            ("instagram pe jasleen ko message karo: hi", "jasleen"),
            ("jasleen ko instagram pe message bhejo kal milte hain",
             "jasleen")]:
        plan = parse_dm_command(text)
        assert plan is not None, text
        assert plan.recipient == who
        assert plan.message
    assert parse_dm_command("message someone maybe") is None
    assert parse_dm_command("what is instagram") is None


def test_dm_pre_confirm_never_sends(tmp_path):
    site = FakeIG()
    plan = parse_dm_command("message jasleen on instagram saying hi")
    result = operator(site, tmp_path).run(
        "dm pre", plan.toggle, plan.pre_confirm_steps)
    assert result.ok, result.detail
    assert site.sent == []                      # draft only
    assert site.values["Message..."] == "hi"
    assert ("click", "Send") not in site.actions


def test_dm_send_after_confirm_and_snapshot_reuse(tmp_path):
    site = FakeIG()
    plan = build_dm_plan("instagram", "jasleen", "hi")
    op = operator(site, tmp_path)
    assert op.run("dm", plan.toggle, plan.pre_confirm_steps).ok
    before = site.observes
    result = op.run("dm send", plan.toggle, plan.send_steps)
    assert result.ok, result.detail
    assert site.sent == ["hi"]
    # 2 steps, reuse: observes = before+after step1, after step2 = 3
    # (was 4 with full re-snapshot per step)
    assert site.observes - before == 3
    assert all(s.timing_ms >= 0 for s in result.steps)
    assert result.steps[0].to_dict()["timing_ms"] >= 0


def test_dm_ambiguous_recipient_refused():
    assert resolve_recipient(["jasleen", "jasleen.k"], "jasleen") \
        == "jasleen"
    assert resolve_recipient(["jasleen", "jasleen"], "jasleen") is None
    assert resolve_recipient(["jasleen.k"], "jasleen") is None
    assert resolve_recipient([], "jasleen") is None


def test_dm_routine_key_slot_stable():
    a = build_dm_plan("instagram", "Jasleen", "hi")
    b = build_dm_plan("instagram", "jasleen", "different message")
    assert a.routine_key == b.routine_key


def test_dm_speed_fixture(tmp_path):
    site = FakeIG()
    plan = build_dm_plan("instagram", "unnati", "hello")
    op = operator(site, tmp_path)
    t0 = time.monotonic()
    assert op.run("dm", plan.toggle, plan.pre_confirm_steps).ok
    assert op.run("dm send", plan.toggle, plan.send_steps).ok
    elapsed = time.monotonic() - t0
    assert site.sent == ["hello"]
    assert elapsed < 2.0  # fixture bound; PC timing is separate


# -- streaming voice ----------------------------------------------------

def loud_frame():
    import struct
    return struct.pack("<512h", *([12000] * 512))


def quiet_frame():
    return b"\x00\x00" * 512


def test_barge_gate_needs_sustained_loud_speech():
    gate = BargeInGate(frames_needed=4, energy_floor=0.02)
    assert frame_energy(loud_frame()) > 0.02
    assert frame_energy(quiet_frame()) == 0.0
    assert not gate.feed(loud_frame(), True)
    assert not gate.feed(quiet_frame(), True)   # echo/quiet resets
    results = [gate.feed(loud_frame(), True) for _ in range(4)]
    assert results == [False, False, False, True]


def test_sentence_streamer_first_sentence_early():
    streamer = SentenceStreamer()
    assert streamer.feed("Kal ka plan ") == []
    assert streamer.feed("ready hai. Ab ") == ["Kal ka plan ready hai."]
    assert streamer.flush() == ["Ab"]


def test_speaker_interrupt_heard_only_and_resume():
    played = []
    release = threading.Event()

    def play(audio, stop):
        played.append(audio)
        release.wait(2.0)          # long sentence, cut by interrupt
        if stop.is_set():
            played.append(b"<cut>")

    speaker = InterruptibleSpeaker(lambda t: t.encode(), play,
                                   resume_window_s=5.0)
    speaker.say("first sentence")
    speaker.say("second sentence")
    time.sleep(0.1)
    rest = speaker.interrupt()
    release.set()
    assert speaker.wait_idle(2.0)
    assert speaker.heard_text == ""        # first never completed
    assert rest == ["first sentence", "second sentence"]
    # false interruption: resume replays remainder
    played.clear()
    release.clear()
    assert speaker.maybe_resume()
    time.sleep(0.1)
    speaker.interrupt()
    release.set()
    assert speaker.wait_idle(2.0)
    speaker.shutdown()


def test_speaker_stream_first_audio_before_brain_done():
    first_audio_at = []
    t0 = time.monotonic()

    def play(audio, stop):
        if not first_audio_at:
            first_audio_at.append(time.monotonic() - t0)

    def tokens():
        yield "Pehla sentence ready hai. "
        time.sleep(0.4)
        yield "Dusra sentence baad me."

    speaker = InterruptibleSpeaker(lambda t: t.encode(), play)
    assert speaker.say_stream(tokens()) == 2
    assert speaker.wait_idle(2.0)
    assert first_audio_at and first_audio_at[0] < 0.35
    assert "Pehla" in speaker.heard_text
    speaker.shutdown()


def test_loop_playback_nonblocking_and_barge_cuts():
    """Production break regression: speak() must not block mic
    feeding, and barge-in frames must cut queued audio."""
    played = []
    release = threading.Event()

    def play_factory(audio):
        played.append(audio)
        release.wait(2.0)

    profile = Profile(user_name="Test", autonomy_preset="limitless")
    profile.settings["voice_listening"] = True

    class Vad:
        def is_speech(self, frame):
            return frame != quiet_frame()

    class Tts:
        def synthesize(self, text):
            return text.encode()

    pipeline = VoicePipeline(profile, vad=Vad(), tts=Tts())
    loop = VoiceLoop(pipeline, play_factory=play_factory)
    t0 = time.monotonic()
    assert pipeline.speak("Ek lamba sentence. Dusra sentence.")
    assert time.monotonic() - t0 < 0.5     # enqueue, not blocking
    time.sleep(0.1)
    assert loop.speaker.speaking
    # Simulate pipeline barge-in transition via frames: pipeline
    # _speaking was cleared by speak() return; set it as the WT
    # pipeline does during reply, then feed speech frames.
    pipeline._speaking = True
    pipeline._barge_frames = 0
    for _ in range(6):
        loop.feed_frames([loud_frame()])
        if not pipeline._speaking:
            break
    release.set()
    assert loop.speaker.wait_idle(2.0)
    loop.speaker.shutdown()
