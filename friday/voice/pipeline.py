"""Voice state machine: streaming cascade, orb-state driven.

Wake -> Silero VAD endpointing -> STT -> brain -> sentence TTS.
This is the CPU-feasible shape of "full duplex" on a Ryzen laptop:
end-to-end speech models (Moshi/PersonaPlex/MiniCPM-o/Nemotron
VoiceChat) need datacentre/consumer GPUs and are English-only;
the cascade keeps Hinglish, local privacy and barge-in.
Endpointing uses VAD probability hysteresis (start >=0.5, end
after ~640ms below 0.35), pre-roll so first syllables survive,
min-speech and max-utterance guards, no-speech timeout, and an
energy gate so silence never reaches STT. Barge-in needs
consecutive speech frames so TTS echo cannot self-interrupt.
Optional turn_detector(audio)->bool (SmartTurn-style, BSD-2) can
veto an endpoint when the speaker sounds mid-sentence.
States: idle -> listening -> thinking -> acting/speaking -> idle.
Inert unless the profile Voice listening toggle is on. Audio
capture/playback are injected callables for unit tests.
"""

from __future__ import annotations

from enum import Enum
from typing import Callable, List, Optional

from friday.profile.model import Profile
from friday.voice.interfaces import is_silence, sentence_chunks

FRAME_MS = 32               # 512 samples @16kHz
START_PROB = 0.5
END_PROB = 0.35
HANGOVER_FRAMES = 20        # ~640ms pause ends the turn
MIN_SPEECH_FRAMES = 8       # ~256ms; shorter = cough/click
MAX_FRAMES = 938            # ~30s hard cap per utterance
NO_SPEECH_FRAMES = 156      # ~5s after wake with no speech -> idle
PREROLL_FRAMES = 10         # ~320ms kept before speech onset
BARGE_FRAMES = 3            # consecutive speech frames to interrupt


class OrbState(str, Enum):
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    ACTING = "acting"
    WAITING = "waiting"      # waiting for human (approval/CAPTCHA/2FA)
    ERROR = "error"
    OFFLINE = "offline"
    BACKGROUND_BUSY = "background_busy"  # working, zero focus theft


class VoicePipeline:
    def __init__(
        self,
        profile: Profile,
        *,
        wake=None,
        vad=None,
        stt=None,
        tts=None,
        on_command: Optional[Callable[[str], Optional[str]]] = None,
        on_command_stream=None,
        play: Optional[Callable[[bytes], None]] = None,
        on_state: Optional[Callable[[OrbState], None]] = None,
        turn_detector: Optional[Callable[[bytes], bool]] = None,
    ) -> None:
        self.profile = profile
        self.wake = wake
        self.vad = vad
        self.stt = stt
        self.tts = tts
        self.on_command = on_command
        self.on_command_stream = on_command_stream
        self.play = play or (lambda _audio: None)
        self.on_state = on_state
        self.turn_detector = turn_detector
        self.state = OrbState.IDLE
        self._buffer: List[bytes] = []
        self._preroll: List[bytes] = []
        self._speech_frames = 0
        self._silence_frames = 0
        self._wait_frames = 0
        self._barge_frames = 0
        self._speaking = False
        self.history: List[OrbState] = [self.state]

    # -- state ---------------------------------------------------------
    def _set(self, state: OrbState) -> None:
        self.state = state
        self.history.append(state)
        if self.on_state:
            self.on_state(state)

    @property
    def enabled(self) -> bool:
        return self.profile.is_enabled("voice_listening")

    def status(self) -> dict:
        return {
            "enabled": self.enabled,
            "state": self.state.value,
            "wake_phrase": self.profile.wake_phrase,
            "language": self.profile.language,
            "components": {
                "wake": type(self.wake).__name__ if self.wake else None,
                "vad": type(self.vad).__name__ if self.vad else None,
                "stt": type(self.stt).__name__ if self.stt else None,
                "tts": type(self.tts).__name__ if self.tts else None,
            },
        }

    # -- input ---------------------------------------------------------
    def _prob(self, frame: bytes) -> float:
        if not self.vad:
            return 0.0
        if hasattr(self.vad, "probability"):
            return float(self.vad.probability(frame))
        return 1.0 if self.vad.is_speech(frame) else 0.0

    def _begin_listening(self, seed: Optional[List[bytes]] = None):
        self._buffer = list(seed or [])
        self._preroll = []
        self._speech_frames = 0
        self._silence_frames = 0
        self._wait_frames = 0
        self._barge_frames = 0
        if self.vad and hasattr(self.vad, "reset"):
            self.vad.reset()
        self._set(OrbState.LISTENING)

    def feed_frame(self, frame: bytes) -> Optional[str]:
        """One audio frame in. Returns transcribed command when an
        utterance completes, else None. No-op when toggle is off."""
        if not self.enabled:
            return None
        if self._speaking:
            # Barge-in: consecutive speech frames interrupt TTS;
            # a single echo/click frame must not.
            if self._prob(frame) >= START_PROB:
                self._barge_frames += 1
                self._preroll = (self._preroll + [frame])[-PREROLL_FRAMES:]
                if self._barge_frames >= BARGE_FRAMES:
                    self._speaking = False
                    seed = self._preroll
                    self._begin_listening(seed)
                    self._speech_frames = BARGE_FRAMES
            else:
                self._barge_frames = 0
                self._preroll = []
            return None
        if self.state == OrbState.IDLE:
            if self.wake and self.wake.detect(frame):
                self._begin_listening()
            return None
        if self.state == OrbState.LISTENING:
            prob = self._prob(frame)
            if not self._speech_frames:
                # Pre-roll: keep recent frames so onset survives.
                self._preroll = (self._preroll + [frame])[-PREROLL_FRAMES:]
                self._wait_frames += 1
                if prob >= START_PROB:
                    self._buffer = list(self._preroll)
                    self._preroll = []
                    self._speech_frames = 1
                    self._silence_frames = 0
                elif self._wait_frames >= NO_SPEECH_FRAMES:
                    self._buffer = []
                    self._preroll = []
                    self._set(OrbState.IDLE)
                return None
            self._buffer.append(frame)
            if prob >= END_PROB:
                self._speech_frames += 1
                self._silence_frames = 0
            else:
                self._silence_frames += 1
            if len(self._buffer) >= MAX_FRAMES:
                return self._finish_utterance()
            if self._silence_frames >= HANGOVER_FRAMES:
                if self._speech_frames < MIN_SPEECH_FRAMES:
                    # Cough/click, not a command: drop, keep waiting
                    # briefly for real speech after wake.
                    self._buffer = []
                    self._speech_frames = 0
                    self._silence_frames = 0
                    self._wait_frames = 0
                    return None
                if self.turn_detector is not None:
                    try:
                        if not self.turn_detector(
                                b"".join(self._buffer)):
                            # Mid-sentence pause: extend once.
                            self._silence_frames = HANGOVER_FRAMES // 2
                            return None
                    except Exception:
                        pass
                return self._finish_utterance()
            return None
        return None

    def _finish_utterance(self) -> Optional[str]:
        audio = b"".join(self._buffer)
        self._buffer = []
        self._speech_frames = 0
        self._silence_frames = 0
        if is_silence(audio):
            self._set(OrbState.IDLE)
            return None
        self._set(OrbState.THINKING)
        try:
            text = self.stt.transcribe(
                audio, language=self.profile.language) if self.stt else ""
        except Exception:
            self._set(OrbState.ERROR)
            return None
        if not text:
            self._set(OrbState.IDLE)
            return None
        if self.on_command_stream is not None:
            try:
                stream = self.on_command_stream(text)
            except Exception:
                stream = None
            if stream is not None:
                if not self.speak_stream(stream):
                    if self.state == OrbState.THINKING:
                        self._set(OrbState.IDLE)
                return text
        reply = self.on_command(text) if self.on_command else None
        if not reply or not self.speak(reply):
            # No reply, or TTS unavailable/interrupted: never wedge
            # in THINKING (PC pipeline proof ended stuck there).
            if self.state == OrbState.THINKING:
                self._set(OrbState.IDLE)
        return text

    # -- output --------------------------------------------------------
    def speak(self, text: str) -> bool:
        """Sentence-chunked TTS. Returns False if interrupted/off."""
        if not self.enabled or not self.tts:
            return False
        self._speaking = True
        self._set(OrbState.ACTING)
        try:
            for chunk in sentence_chunks(text):
                if not self._speaking:  # barged in between sentences
                    return False
                self.play(self.tts.synthesize(chunk))
        except Exception:
            self._speaking = False
            self._set(OrbState.ERROR)
            return False
        self._speaking = False
        self._set(OrbState.IDLE)
        return True

    def speak_stream(self, chunks) -> bool:
        """Token stream -> sentence TTS as sentences complete.
        First audio before the brain finishes; barge-in flag
        checked between sentences and stops consuming."""
        if not self.enabled or not self.tts:
            return False
        from friday.voice.streaming import SentenceStreamer
        self._speaking = True
        self._set(OrbState.ACTING)
        streamer = SentenceStreamer()
        spoke = False
        try:
            for chunk in chunks:
                if not self._speaking:
                    return False
                for sentence in streamer.feed(chunk):
                    if not self._speaking:
                        return False
                    self.play(self.tts.synthesize(sentence))
                    spoke = True
            for tail in streamer.flush():
                if tail and self._speaking:
                    self.play(self.tts.synthesize(tail))
                    spoke = True
        except Exception:
            self._speaking = False
            self._set(OrbState.ERROR)
            return False
        self._speaking = False
        self._set(OrbState.IDLE)
        return spoke

    def set_waiting(self) -> None:
        self._set(OrbState.WAITING)

    def set_offline(self) -> None:
        self._set(OrbState.OFFLINE)
