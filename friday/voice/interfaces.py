"""Voice component interfaces + lazy adapters (winners from research).

Wake: LiveKit WakeWord `hey_jarvis` (Apache-2.0, ~7 MB, ready-made).
VAD: Silero VAD ONNX (MIT, ~2 MB).
STT: faster-whisper final decode, language forced from profile
     (never auto-detect per command; partials never execute).
TTS: Kokoro-82M (Apache-2.0 code+weights), Piper instant-ack fallback.

Adapters import their libraries lazily on first use and raise a clear
VoiceDependencyError with install guidance if absent. Nothing here
downloads models at import time or in tests.
"""

from __future__ import annotations

from typing import Iterable, Optional, Protocol, runtime_checkable


class VoiceDependencyError(RuntimeError):
    """Optional voice dependency/model not installed yet."""


@runtime_checkable
class WakeDetector(Protocol):
    def detect(self, frame: bytes) -> bool: ...


@runtime_checkable
class VoiceActivityDetector(Protocol):
    def is_speech(self, frame: bytes) -> bool: ...


@runtime_checkable
class SpeechToText(Protocol):
    def transcribe(self, audio: bytes, *, language: str = "en") -> str: ...


@runtime_checkable
class TextToSpeech(Protocol):
    def synthesize(self, text: str) -> bytes: ...


def _lazy(import_name: str, pip_hint: str):
    try:
        __import__(import_name)
    except ImportError as exc:
        raise VoiceDependencyError(
            f"{import_name} not installed. Install the free voice extra: "
            f"pip install {pip_hint}") from exc
    import importlib
    return importlib.import_module(import_name)


class LiveKitWakeDetector:
    """'Hey Jarvis' wake word. Model file is profile data, not code."""

    def __init__(self, model_path: Optional[str] = None,
                 threshold: float = 0.5) -> None:
        self.model_path = model_path
        self.threshold = threshold
        self._model = None

    def _load(self):
        if self._model is None:
            # TODO(slice3): wire livekit-wakeword ONNX session here once
            # the model download step lands in onboarding. Interface and
            # state machine are final; only this loader is pending.
            _lazy("livekit.wakeword", "livekit-wakeword")
            raise VoiceDependencyError(
                "wake model not downloaded yet; run onboarding voice setup")
        return self._model

    def detect(self, frame: bytes) -> bool:
        return bool(self._load().predict(frame) >= self.threshold)


class SileroVAD:
    def __init__(self, threshold: float = 0.5) -> None:
        self.threshold = threshold
        self._model = None

    def _load(self):
        if self._model is None:
            mod = _lazy("silero_vad", "silero-vad")
            self._model = mod.load_silero_vad(onnx=True)
        return self._model

    def is_speech(self, frame: bytes) -> bool:
        model = self._load()
        import numpy as np  # silero dependency, present if silero is
        audio = np.frombuffer(frame, dtype=np.int16).astype(np.float32) / 32768.0
        return float(model(audio, 16000).item()) >= self.threshold


class FasterWhisperSTT:
    """Final decode only. Model size chosen by hardware tier in profile."""

    def __init__(self, model_size: str = "small", device: str = "cpu",
                 compute_type: str = "int8") -> None:
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self._model = None

    def _load(self):
        if self._model is None:
            mod = _lazy("faster_whisper", "faster-whisper")
            self._model = mod.WhisperModel(
                self.model_size, device=self.device,
                compute_type=self.compute_type)
        return self._model

    def transcribe(self, audio: bytes, *, language: str = "en") -> str:
        import io
        segments, _info = self._load().transcribe(
            io.BytesIO(audio), language=language or "en", vad_filter=True)
        return " ".join(s.text.strip() for s in segments).strip()


class KokoroTTS:
    """One voice: bm_george (en) / hm_omega (hi). Sentence-chunked by
    the pipeline for fast first audio."""

    VOICES = {"en": "bm_george", "hi": "hm_omega"}

    def __init__(self, language: str = "en") -> None:
        self.language = language
        self._engine = None

    def _load(self):
        if self._engine is None:
            mod = _lazy("kokoro_onnx", "kokoro-onnx")
            self._engine = mod.Kokoro.from_pretrained(
                "hexgrad/Kokoro-82M")
        return self._engine

    def synthesize(self, text: str) -> bytes:
        voice = self.VOICES.get(self.language, self.VOICES["en"])
        samples, _rate = self._load().create(text, voice=voice)
        return samples.tobytes()


class PiperTTS:
    """Instant acknowledgement fallback (~100 ms)."""

    def __init__(self, voice_path: Optional[str] = None) -> None:
        self.voice_path = voice_path
        self._voice = None

    def _load(self):
        if self._voice is None:
            mod = _lazy("piper", "piper-tts")
            if not self.voice_path:
                raise VoiceDependencyError(
                    "Piper voice not downloaded yet; run onboarding")
            self._voice = mod.PiperVoice.load(self.voice_path)
        return self._voice

    def synthesize(self, text: str) -> bytes:
        return b"".join(self._load().synthesize_stream_raw(text))


def sentence_chunks(text: str) -> Iterable[str]:
    """Split for streaming TTS: speak sentence 1 while rendering 2."""
    import re
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    return [p for p in parts if p]
