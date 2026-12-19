"""Voice state machine: half-duplex with barge-in, orb-state driven.

States mirror the orb: idle -> listening (wake) -> thinking (STT +
brain) -> acting/speaking -> idle. Speaking can be interrupted:
speech during TTS (barge-in) stops playback and returns to listening.
The pipeline is inert unless the profile Voice listening toggle is on.
Audio capture/playback are injected callables so the whole machine is
unit-testable with fakes and no microphone.
"""

from __future__ import annotations

from enum import Enum
from typing import Callable, List, Optional

from friday.profile.model import Profile
from friday.voice.interfaces import sentence_chunks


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
        play: Optional[Callable[[bytes], None]] = None,
        on_state: Optional[Callable[[OrbState], None]] = None,
    ) -> None:
        self.profile = profile
        self.wake = wake
        self.vad = vad
        self.stt = stt
        self.tts = tts
        self.on_command = on_command
        self.play = play or (lambda _audio: None)
        self.on_state = on_state
        self.state = OrbState.IDLE
        self._buffer: List[bytes] = []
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
    def feed_frame(self, frame: bytes) -> Optional[str]:
        """One audio frame in. Returns transcribed command when an
        utterance completes, else None. No-op when toggle is off."""
        if not self.enabled:
            return None
        if self._speaking:
            # Barge-in: user speech interrupts TTS immediately.
            if self.vad and self.vad.is_speech(frame):
                self._speaking = False
                self._buffer = [frame]
                self._set(OrbState.LISTENING)
            return None
        if self.state == OrbState.IDLE:
            if self.wake and self.wake.detect(frame):
                self._buffer = []
                self._set(OrbState.LISTENING)
            return None
        if self.state == OrbState.LISTENING:
            if self.vad and self.vad.is_speech(frame):
                self._buffer.append(frame)
                return None
            if self._buffer:  # silence after speech: utterance done
                return self._finish_utterance()
            return None
        return None

    def _finish_utterance(self) -> Optional[str]:
        audio = b"".join(self._buffer)
        self._buffer = []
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
        reply = self.on_command(text) if self.on_command else None
        if reply:
            self.speak(reply)
        else:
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

    def set_waiting(self) -> None:
        self._set(OrbState.WAITING)

    def set_offline(self) -> None:
        self._set(OrbState.OFFLINE)
