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

import logging
import math
import time
from enum import Enum

log = logging.getLogger("jarvis.voice")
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
BARGE_FRAMES = 6            # ~192ms sustained speech to interrupt
BARGE_PROB = 0.7            # higher bar while speaking (echo guard)
COOLDOWN_FRAMES = 47        # ~1.5s deaf after speaking (echo tail)
MAX_SPOKEN_SENTENCES = 6    # speaker cap per reply
MAX_SPOKEN_CHARS = 600      # total spoken chars per reply (hard)
ECHO_WINDOW_S = 60.0        # echo-transcript guard expiry
POST_SPEECH_WAKE_GUARD_S = 15.0  # ignore wake on own TTS echo tail
SHORT_GARBLE_WINDOW_S = 20.0    # drop 1-2 token garble after speaking
_KEEP_SHORT = {"stop", "ruko", "yes", "no", "haan", "han", "nahi",
               "cancel", "pause", "resume"}
WAKE_CONFIRM_HITS = 2       # hits within window, or one very strong
WAKE_CONFIRM_WINDOW = 6     # frames (~192ms)
WAKE_STRONG_SCORE = 0.85
ONSET_FRAMES = 3            # consecutive VAD speech frames to start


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
        self._cooldown = 0
        self.last_spoken = ""
        self.speaker_busy = None  # callable -> bool, set by loop
        self.on_interrupt = None  # callable -> None, set by loop
        self._pending_listen = False  # barge -> listen after cooldown
        self._turn_vetoed = False     # Smart Turn may extend once only
        self._wake_hits = []          # frame indices of wake hits
        self._frame_index = 0
        self._onset_frames = 0
        self._since_clear_frames = 0
        self._last_spoken_at = None   # monotonic; None = unset/direct
        self._component_error_logged = set()
        self.last_error = ""
        self.history: List[OrbState] = [self.state]

    # -- state ---------------------------------------------------------
    def _set(self, state: OrbState) -> None:
        self.state = state
        self.history.append(state)
        if len(self.history) > 200:  # continuous use must not grow RAM
            del self.history[:-200]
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
            "cooldown_frames": self._cooldown,
            "pending_listen": self._pending_listen,
            "speaking": self._speaking,
            "last_error": self.last_error,
            "components": {
                "wake": type(self.wake).__name__ if self.wake else None,
                "vad": type(self.vad).__name__ if self.vad else None,
                "stt": type(self.stt).__name__ if self.stt else None,
                "tts": type(self.tts).__name__ if self.tts else None,
            },
        }

    def _note_spoken(self, text: str) -> None:
        if text and text.strip():
            self.last_spoken = text.strip()
            self._last_spoken_at = time.monotonic()
        self._cooldown = COOLDOWN_FRAMES

    def reset_transient(self) -> None:
        """Clear cooldown/pending/barge (toggle off, loop stop) so a
        later re-enable cannot suddenly listen to stale state."""
        self._cooldown = 0
        self._pending_listen = False
        self._barge_frames = 0
        self._preroll = []
        self._buffer = []
        self._speech_frames = 0
        self._silence_frames = 0
        self._turn_vetoed = False
        self._wake_hits = []
        self._onset_frames = 0
        self._since_clear_frames = 0
        if self.state in (OrbState.LISTENING, OrbState.ERROR):
            self._set(OrbState.IDLE)

    def is_echo_transcript(self, text: str) -> bool:
        """Own TTS heard by mic -> transcript overlaps last spoken.
        Token containment >0.6 (or wake phrase + overlap) = echo."""
        if self._last_spoken_at is not None and \
                time.monotonic() - self._last_spoken_at > ECHO_WINDOW_S:
            return False  # a repeat minutes later is a real command
        import re as _re
        # Unicode tokens: Devanagari Hindi echo must match too
        # ([a-z0-9] stripped it, so Hindi TTS could retrigger).
        norm = lambda t: set(_re.findall(r"[^\W_]+", (t or "").lower()))
        heard, said = norm(text), norm(self.last_spoken)
        if not heard:
            return False
        # Live PC 2026-12-20: echo tail re-woke JARVIS and STT
        # garbled it to one token ("KJavas"), which bypassed the
        # >=3-overlap rule and ran as a command. Short garble soon
        # after speaking is echo, not intent (stop/yes/no kept).
        age = (time.monotonic() - self._last_spoken_at
               if self._last_spoken_at is not None else None)
        if age is not None and age <= SHORT_GARBLE_WINDOW_S \
                and len(heard) <= 2 and not (heard & _KEEP_SHORT):
            import difflib
            targets = said | norm(self.profile.wake_phrase) | {"jarvis"}
            for tok in heard:
                if tok in targets or any(
                        len(tok) >= 4 and len(t) >= 4 and
                        difflib.SequenceMatcher(None, tok, t).ratio() >= 0.55
                        for t in targets):
                    return True
            if len(heard) == 1:
                return True  # lone garble token right after TTS
        # Live retest 2026-12-20: echo re-woke ~10s after answer
        # ("A Jarvis, Hello", then "Pijavas, waters hello in Hindi").
        # Wake phrase is consumed before STT, so a short transcript
        # containing a Jarvis-like token soon after speaking is the
        # room echoing the wake/answer, not a fresh command. A real
        # follow-up repeats Hey Jarvis after the 15s guard and its
        # command transcript normally has no Jarvis token.
        if age is not None and age <= ECHO_WINDOW_S and len(heard) <= 6:
            import difflib
            if any(len(tok) >= 5 and difflib.SequenceMatcher(
                    None, tok, "jarvis").ratio() >= 0.6 for tok in heard):
                return True
        if not said:
            return False
        overlap = len(heard & said) / max(1, len(heard))
        return overlap >= 0.6 and len(heard & said) >= 3

    # -- input ---------------------------------------------------------
    def _prob(self, frame: bytes) -> float:
        if not self.vad:
            return 0.0
        try:
            if hasattr(self.vad, "probability"):
                prob = float(self.vad.probability(frame))
            else:
                prob = 1.0 if self.vad.is_speech(frame) else 0.0
        except Exception as exc:  # a VAD hiccup must not kill the loop
            self._log_component_error("vad", exc)
            return 0.0
        if not math.isfinite(prob):
            return 0.0
        return max(0.0, min(1.0, prob))

    def _log_component_error(self, name: str, exc: Exception) -> None:
        self.last_error = f"{name}: {type(exc).__name__}: {exc}"
        if name not in self._component_error_logged:
            self._component_error_logged.add(name)
            log.exception("voice %s failed", name)

    def _speaker_busy(self) -> bool:
        if not self.speaker_busy:
            return False
        try:
            return bool(self.speaker_busy())
        except Exception as exc:
            self._log_component_error("speaker_busy", exc)
            return False

    def _begin_listening(self, seed: Optional[List[bytes]] = None):
        self._buffer = list(seed or [])
        self._preroll = []
        self._speech_frames = 0
        self._silence_frames = 0
        self._wait_frames = 0
        self._barge_frames = 0
        self._turn_vetoed = False
        self._onset_frames = 0
        self._since_clear_frames = 0
        if self.vad and hasattr(self.vad, "reset"):
            try:
                self.vad.reset()
            except Exception as exc:
                self._log_component_error("vad_reset", exc)
        self._set(OrbState.LISTENING)

    def feed_frame(self, frame: bytes) -> Optional[str]:
        """One audio frame in. Returns transcribed command when an
        utterance completes, else None. No-op when toggle is off."""
        if not self.enabled:
            if self._pending_listen or self._cooldown or \
                    self.state == OrbState.LISTENING:
                self.reset_transient()
            return None
        self._frame_index += 1
        busy = self._speaking or self._speaker_busy()
        if busy:
            self._cooldown = COOLDOWN_FRAMES
            if self._pending_listen:
                # Already hard-stopped; speaker still draining.
                # Do not re-interrupt every 6 echo frames (spam /
                # stuck-speaker loop) - wait for busy to clear,
                # then cooldown, then pending listen.
                return None
            # Barge-in: sustained loud speech interrupts TTS;
            # speaker echo of own voice must not.
            if self._prob(frame) >= BARGE_PROB:
                self._barge_frames += 1
                self._preroll = (self._preroll + [frame])[-PREROLL_FRAMES:]
                if self._barge_frames >= BARGE_FRAMES:
                    # Hard stop first. Never capture while queued
                    # TTS may still play: that records own voice and
                    # retriggers the brain (PC loop 2026-12-20).
                    # Discard echo preroll, cool down deaf, THEN
                    # auto-listen for the interrupting command
                    # (barge-listening preserved, safely sequenced).
                    self._speaking = False
                    self._barge_frames = 0
                    self._preroll = []
                    self._buffer = []
                    self._cooldown = COOLDOWN_FRAMES
                    log.info("voice barge-in hard stop")
                    if self.on_interrupt is not None:
                        try:
                            self.on_interrupt()
                        except Exception:
                            log.exception("voice interrupt failed")
                    self._pending_listen = True
                    self._set(OrbState.IDLE)
            else:
                self._barge_frames = 0
                self._preroll = []
            return None
        if self._cooldown > 0:
            # Echo tail: deaf briefly after speaking, drop preroll
            # so own voice cannot wake/listen/transcribe itself.
            self._cooldown -= 1
            self._preroll = []
            if self._cooldown == 0 and self._pending_listen:
                self._pending_listen = False
                self._begin_listening()
            return None
        if self.state == OrbState.ERROR:
            # Recoverable: one STT/TTS/brain failure must not deafen
            # JARVIS until restart (feed_frame used to fall through
            # forever in ERROR/THINKING).
            log.info("voice recovering from error state")
            self._set(OrbState.IDLE)
        if self.state == OrbState.IDLE:
            if self._last_spoken_at is not None and \
                    time.monotonic() - self._last_spoken_at \
                    <= POST_SPEECH_WAKE_GUARD_S:
                # Own TTS echo tail in the room must not re-wake.
                # Barge-in pending-listen bypasses this (it enters
                # LISTENING directly); a real follow-up repeats
                # the wake phrase after the guard.
                return None
            woke = False
            try:
                if self.wake is not None:
                    score_fn = getattr(self.wake, "score", None)
                    if callable(score_fn):
                        score = float(score_fn(frame))
                        threshold = float(getattr(
                            self.wake, "threshold", 0.5))
                        hit = score >= threshold
                        strong = score >= WAKE_STRONG_SCORE
                    else:
                        hit = bool(self.wake.detect(frame))
                        strong = False
                    if hit:
                        self._wake_hits = [i for i in self._wake_hits
                            if self._frame_index - i < WAKE_CONFIRM_WINDOW]
                        self._wake_hits.append(self._frame_index)
                        woke = strong or len(self._wake_hits) >= WAKE_CONFIRM_HITS
                        if woke:
                            self._wake_hits = []
            except Exception as exc:
                self._log_component_error("wake", exc)
                woke = False
            if woke:
                log.info("voice wake detected phrase=%s", self.profile.wake_phrase)
                self._begin_listening()
            return None
        if self.state == OrbState.LISTENING:
            prob = self._prob(frame)
            if not self._speech_frames:
                # Pre-roll: keep recent frames so onset survives.
                self._preroll = (self._preroll + [frame])[-PREROLL_FRAMES:]
                self._wait_frames += 1
                if prob >= START_PROB:
                    self._onset_frames += 1
                    if self._onset_frames >= ONSET_FRAMES:
                        self._buffer = list(self._preroll)
                        self._preroll = []
                        self._speech_frames = self._onset_frames
                        self._silence_frames = 0
                        self._onset_frames = 0
                elif prob < END_PROB:
                    self._onset_frames = 0
                if not self._speech_frames and \
                        self._wait_frames >= NO_SPEECH_FRAMES:
                    self._buffer = []
                    self._preroll = []
                    self._onset_frames = 0
                    self._set(OrbState.IDLE)
                return None
            self._buffer.append(frame)
            if prob >= 0.65:
                self._speech_frames += 1
                self._silence_frames = 0
                self._since_clear_frames = 0
            elif prob >= END_PROB:
                self._speech_frames += 1
                self._silence_frames = max(0, self._silence_frames - 1)
                self._since_clear_frames += 1
            else:
                self._silence_frames += 1
                self._since_clear_frames += 1
            if len(self._buffer) >= MAX_FRAMES:
                return self._finish_utterance()
            if self._silence_frames >= HANGOVER_FRAMES or \
                    self._since_clear_frames >= HANGOVER_FRAMES * 2:
                if self._speech_frames < MIN_SPEECH_FRAMES:
                    # Cough/click, not a command: drop, keep waiting
                    # briefly for real speech after wake.
                    self._buffer = []
                    self._speech_frames = 0
                    self._silence_frames = 0
                    # Keep _wait_frames: repeated coughs/noise must
                    # not hold the mic open forever without a wake.
                    self._turn_vetoed = False
                    return None
                if self.turn_detector is not None:
                    try:
                        complete = self.turn_detector(
                            b"".join(self._buffer))
                    except Exception as exc:
                        self._log_component_error("smart_turn", exc)
                        complete = True
                    if not complete and not self._turn_vetoed:
                        # Mid-sentence pause: extend ONCE, recheck,
                        # then finish regardless. (Repeated veto
                        # wedged listening in silence to the 30s cap.)
                        self._turn_vetoed = True
                        self._silence_frames = HANGOVER_FRAMES // 2
                        return None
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
        _t0 = time.monotonic()
        try:
            text = self.stt.transcribe(
                audio, language=self.profile.language) if self.stt else ""
        except Exception as exc:
            self.last_error = f"stt: {type(exc).__name__}: {exc}"
            log.exception("voice stt failed")
            self._set(OrbState.ERROR)
            return None
        log.info("voice stt %.2fs audio=%.2fs chars=%d",
                 time.monotonic() - _t0, len(audio) / 32000.0,
                 len(text or ""))
        if not text:
            log.info("voice transcript empty")
            self._set(OrbState.IDLE)
            return None
        if self.is_echo_transcript(text):
            log.info("voice echo transcript dropped %r", text)
            self._set(OrbState.IDLE)
            return None
        log.info("voice transcript %r", text)
        if self.on_command_stream is not None:
            try:
                stream = self.on_command_stream(text)
            except Exception:
                stream = None
            if stream is not None:
                if self.speak_stream(stream):
                    return text
                # Stream failed/empty/no TTS: never silence.
                # Fall through to sync path for honest answer.
                log.info("voice stream no speech, sync fallback")
                if self.state in (OrbState.ERROR, OrbState.ACTING):
                    self._set(OrbState.THINKING)
        try:
            reply = self.on_command(text) if self.on_command else None
        except Exception as exc:  # brain failure must not kill loop
            self.last_error = f"brain: {type(exc).__name__}: {exc}"
            log.exception("voice on_command failed")
            self._set(OrbState.ERROR)
            return text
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
        chunks = [c for c in sentence_chunks(text) if c.strip()]
        if not chunks:
            return False
        self._speaking = True
        self._set(OrbState.ACTING)
        _t0 = time.monotonic()
        spoken = []
        try:
            spoken_chars = 0
            for chunk in chunks[:MAX_SPOKEN_SENTENCES]:
                if not self._speaking or not self.enabled:
                    self._speaking = False
                    self._note_spoken(" ".join(spoken))
                    if self.state == OrbState.ACTING:
                        self._set(OrbState.IDLE)
                    return False
                room = MAX_SPOKEN_CHARS - spoken_chars
                if room <= 0:
                    break
                if len(chunk) > room:  # hard total cap, word-safe
                    chunk = chunk[:room].rsplit(" ", 1)[0].strip()
                    if not chunk:
                        break
                spoken.append(chunk)
                spoken_chars += len(chunk)
                self._note_spoken(" ".join(spoken))
                self.play(self.tts.synthesize(chunk))
            log.info("voice tts sentences=%d chars=%d %.2fs",
                     len(spoken), spoken_chars, time.monotonic() - _t0)
        except Exception as exc:
            self.last_error = f"tts: {type(exc).__name__}: {exc}"
            log.exception("voice tts failed")
            self._speaking = False
            self._note_spoken(" ".join(spoken))
            self._set(OrbState.ERROR)
            return False
        self._speaking = False
        self._last_spoken_at = time.monotonic()
        self._cooldown = COOLDOWN_FRAMES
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
        _spoken_parts = []
        def _say(sentence: str) -> bool:
            nonlocal spoke
            room = MAX_SPOKEN_CHARS - sum(
                len(p) for p in _spoken_parts)
            if len(_spoken_parts) >= MAX_SPOKEN_SENTENCES or room <= 0:
                return False
            if len(sentence) > room:
                sentence = sentence[:room].rsplit(" ", 1)[0].strip()
                if not sentence:
                    return False
            _spoken_parts.append(sentence)
            # Note incrementally: echo of sentence 1 during a long
            # stream must match, not only after the stream ends.
            self._note_spoken(" ".join(_spoken_parts))
            self.play(self.tts.synthesize(sentence))
            spoke = True
            return len(_spoken_parts) < MAX_SPOKEN_SENTENCES and \
                sum(len(p) for p in _spoken_parts) < MAX_SPOKEN_CHARS

        try:
            for chunk in chunks:
                if not self._speaking or not self.enabled:
                    self._speaking = False
                    self._note_spoken(" ".join(_spoken_parts))
                    if self.state == OrbState.ACTING:
                        self._set(OrbState.IDLE)
                    return False
                capped = False
                for sentence in streamer.feed(chunk):
                    if not self._speaking or not self.enabled:
                        self._speaking = False
                        self._note_spoken(" ".join(_spoken_parts))
                        if self.state == OrbState.ACTING:
                            self._set(OrbState.IDLE)
                        return False
                    if not _say(sentence):
                        capped = True
                        break
                if capped:
                    # Stop consuming: a runaway brain stream must
                    # not be drained forever after the spoken cap.
                    log.info("voice tts stream capped sentences=%d",
                             len(_spoken_parts))
                    break
            else:
                for tail in streamer.flush():
                    if tail and self._speaking and self.enabled:
                        _say(tail)
            self._note_spoken(" ".join(_spoken_parts))
        except Exception as exc:
            self.last_error = f"tts_stream: {type(exc).__name__}: {exc}"
            log.exception("voice tts stream failed")
            self._speaking = False
            self._note_spoken(" ".join(_spoken_parts))
            self._set(OrbState.ERROR)
            return False
        self._speaking = False
        self._last_spoken_at = time.monotonic()
        self._cooldown = COOLDOWN_FRAMES
        self._set(OrbState.IDLE)
        return spoke

    def set_waiting(self) -> None:
        self._set(OrbState.WAITING)

    def set_offline(self) -> None:
        self._set(OrbState.OFFLINE)
