"""Voice components (Dec 2026 pins) + lazy adapters.

Wake: LiveKit WakeWord 2.1.2 `hey_jarvis` (Apache-2.0). The 2.x
API is dict-based: WakeWordModel(models=[...]).predict(frame)
returns {model_name: score}; older float returns are handled.
VAD: Silero VAD v6.3 ONNX directly via onnxruntime (MIT), stateful
h/c tensors, 16kHz 512-sample windows.
STT: whisper.cpp v1.9.6 primary, large-v3-turbo GGML (MIT),
subprocess whisper-cli with language forced from profile;
faster-whisper is the fallback adapter.
TTS: Kokoro-82M via kokoro-onnx 0.6.1 file loader
(Kokoro(model_path, voices_path)), Apache-2.0.
Dropped: Piper (GPL), pvporcupine, edge-tts, Chatterbox (demoted:
licence/quality review Dec 2026, not a JARVIS voice path).
Adapters import lazily; missing deps/models raise
VoiceDependencyError with the exact fix. Nothing downloads here.
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Iterable, Optional, Protocol, runtime_checkable

PINS = {
    "livekit-wakeword": "2.1.2",
    "silero-vad": "v6.3 (ONNX)",
    "whisper.cpp": "v1.9.6 (binary build b5907, pinned sha256)",
    "stt_model": "large-v3-turbo (GGML)",
    "kokoro-onnx": "0.6.1",
    "sounddevice": ">=0.5",
    "dropped": ["piper (GPL)", "pvporcupine", "edge-tts",
                "chatterbox (demoted)"],
}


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
            f"{import_name} not installed. Install the free voice "
            f"extra: pip install {pip_hint}") from exc
    import importlib
    return importlib.import_module(import_name)


class LiveKitWakeDetector:
    """LiveKit WakeWord 2.1.2 dict API.

    model: injectable WakeWordModel-like object (tests).
    predict(frame) -> {"hey_jarvis": score} in 2.x."""

    def __init__(self, model_path: Optional[str] = None,
                 threshold: float = 0.5, *, model=None,
                 model_name: str = "hey_jarvis") -> None:
        self.model_path = model_path
        self.threshold = threshold
        self.model_name = model_name
        self._model = model

    def _load(self):
        if self._model is None:
            if not self.model_path or not Path(self.model_path).is_file():
                raise VoiceDependencyError(
                    "wake model not downloaded yet; run onboarding "
                    "voice setup (hey_jarvis.onnx)")
            mod = _lazy("livekit.wakeword",
                        "livekit-wakeword==2.1.2")
            cls = getattr(mod, "WakeWordModel", None) or \
                getattr(mod, "Model", None)
            if cls is None:
                raise VoiceDependencyError(
                    "livekit-wakeword 2.1.2 WakeWordModel not found; "
                    "check installed version")
            self._model = cls(models=[self.model_path])
        return self._model

    def score(self, frame: bytes) -> float:
        # LiveKit 2.x predict() expects mono float32 samples; raw
        # int16 PCM bytes arrive as shape () and raise
        # "expected mono audio (one channel), got shape ()" on PC.
        try:
            import numpy as np
            audio = (np.frombuffer(frame, dtype=np.int16)
                     .astype(np.float32) / 32768.0)
            result = self._load().predict(audio)
        except Exception:
            result = self._load().predict(frame)
        if isinstance(result, dict):
            if self.model_name in result:
                return float(result[self.model_name])
            return max((float(v) for v in result.values()),
                       default=0.0)
        return float(result)  # legacy float API

    def detect(self, frame: bytes) -> bool:
        return self.score(frame) >= self.threshold


class SileroVAD:
    """Silero v6.3 ONNX via onnxruntime, stateful."""

    def __init__(self, model_path: Optional[str] = None,
                 threshold: float = 0.5, *, session=None) -> None:
        self.model_path = model_path
        self.threshold = threshold
        self._session = session
        self._state = None

    def _load(self):
        if self._session is None:
            if self.model_path and Path(self.model_path).is_file():
                ort = _lazy("onnxruntime", "onnxruntime")
                self._session = ort.InferenceSession(
                    self.model_path,
                    providers=["CPUExecutionProvider"])
            else:
                mod = _lazy("silero_vad", "silero-vad")
                self._session = mod.load_silero_vad(onnx=True)
        return self._session

    def probability(self, frame: bytes) -> float:
        import numpy as np
        audio = (np.frombuffer(frame, dtype=np.int16)
                 .astype(np.float32) / 32768.0)
        session = self._load()
        if hasattr(session, "run"):  # raw ONNX session (v6.3)
            if self._state is None:
                self._state = np.zeros((2, 1, 128), dtype=np.float32)
            inputs = {"input": audio.reshape(1, -1),
                      "state": self._state,
                      "sr": np.array(16000, dtype=np.int64)}
            out, self._state = session.run(None, inputs)[:2]
            return float(np.asarray(out).reshape(-1)[0])
        return float(session(audio, 16000).item())

    def is_speech(self, frame: bytes) -> bool:
        return self.probability(frame) >= self.threshold

    def reset(self) -> None:
        self._state = None


class WhisperCppSTT:
    """whisper.cpp v1.9.6 whisper-cli, large-v3-turbo primary.

    Audio arrives as 16kHz mono int16 PCM frames from the loop;
    written to a temp WAV, decoded once (final decode only,
    language forced, partials never execute)."""

    def __init__(self, model_path: Optional[str] = None,
                 binary: str = "whisper-cli", *,
                 runner=None, threads: int = 4) -> None:
        self.model_path = model_path
        self.binary = binary
        self._runner = runner
        self.threads = threads

    def command(self, wav_path: str, language: str) -> list:
        return [self.binary, "-m", str(self.model_path),
                "-f", wav_path, "-l", language or "en",
                "-t", str(self.threads), "--no-timestamps",
                "--output-txt", "--output-file", wav_path + ".out"]

    def transcribe(self, audio: bytes, *, language: str = "en") -> str:
        if not self.model_path or not Path(self.model_path).is_file():
            raise VoiceDependencyError(
                "whisper.cpp large-v3-turbo model not downloaded; "
                "run onboarding voice setup")
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = str(Path(tmp) / "utterance.wav")
            with wave.open(wav_path, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(audio)
            cmd = self.command(wav_path, language)
            if self._runner is not None:
                out = self._runner(cmd)
                return str(out).strip()
            try:
                proc = subprocess.run(cmd, capture_output=True,
                                      text=True, timeout=120)
            except FileNotFoundError as exc:
                raise VoiceDependencyError(
                    f"{self.binary} not found; download the "
                    "whisper.cpp binary in voice setup "
                    "(whisper_cpp_binary, consent download)") from exc
            if proc.returncode != 0:
                raise VoiceDependencyError(
                    f"whisper.cpp failed: {proc.stderr[:300]}")
            txt = Path(wav_path + ".out.txt")
            if txt.is_file():
                return txt.read_text(encoding="utf-8").strip()
            return proc.stdout.strip()


class FasterWhisperSTT:
    """Fallback STT adapter (MIT). whisper.cpp is primary."""

    def __init__(self, model_size: str = "small", device: str = "cpu",
                 compute_type: str = "int8", *, model=None) -> None:
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self._model = model

    def _load(self):
        if self._model is None:
            mod = _lazy("faster_whisper", "faster-whisper")
            self._model = mod.WhisperModel(
                self.model_size, device=self.device,
                compute_type=self.compute_type)
        return self._model

    def transcribe(self, audio: bytes, *, language: str = "en") -> str:
        import io
        # Raw PCM frames -> WAV container faster-whisper accepts.
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(audio)
        buf.seek(0)
        segments, _info = self._load().transcribe(
            buf, language=language or "en", vad_filter=True)
        return " ".join(s.text.strip() for s in segments).strip()


class KokoroTTS:
    """kokoro-onnx 0.6.1 file loader: Kokoro(model, voices)."""

    VOICES = {"en": "bm_george", "hi": "hm_omega"}

    def __init__(self, language: str = "en",
                 model_path: Optional[str] = None,
                 voices_path: Optional[str] = None, *,
                 engine=None) -> None:
        self.language = language
        self.model_path = model_path
        self.voices_path = voices_path
        self._engine = engine

    def _load(self):
        if self._engine is None:
            if not self.model_path or \
                    not Path(self.model_path).is_file():
                raise VoiceDependencyError(
                    "Kokoro model not downloaded; run onboarding "
                    "voice setup (kokoro-v1.0.onnx + voices)")
            mod = _lazy("kokoro_onnx", "kokoro-onnx==0.6.1")
            self._engine = mod.Kokoro(self.model_path,
                                      self.voices_path)
        return self._engine

    def synthesize(self, text: str) -> bytes:
        voice = self.VOICES.get(self.language, self.VOICES["en"])
        samples, _rate = self._load().create(
            text, voice=voice, lang="en-gb"
            if self.language == "en" else "hi")
        try:
            import numpy as np
            pcm = (np.asarray(samples, dtype=np.float32) * 32767)
            return pcm.astype(np.int16).tobytes()
        except Exception:
            return samples.tobytes()


def sentence_chunks(text: str) -> Iterable[str]:
    import re
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    return [p for p in parts if p]



def resolve_whisper_binary(models_dir) -> Optional[str]:
    """Downloaded whisper-cli first, then PATH. None if absent.

    The binary ships via the consent download manifest
    (whisper_cpp_binary, pinned sha256) into
    models/whisper.cpp/Release/whisper-cli.exe on Windows;
    a system whisper-cli on PATH is the fallback."""
    models_dir = Path(models_dir)
    for cand in (models_dir / "whisper.cpp" / "Release" / "whisper-cli.exe",
                 models_dir / "whisper.cpp" / "Release" / "whisper-cli",
                 models_dir / "Release" / "whisper-cli.exe",
                 models_dir / "whisper-cli.exe",
                 models_dir / "whisper-cli"):
        if cand.is_file():
            return str(cand)
    return shutil.which("whisper-cli") or shutil.which("whisper-cli.exe")

def build_voice_components(profile, models_dir, *,
                           stt_runner=None) -> dict:
    """Wire real components from downloaded model files.

    Missing files/deps are reported per component, never faked;
    pipeline gets only components that can actually load lazily."""
    models_dir = Path(models_dir)
    files = {
        "wake": models_dir / "hey_jarvis.onnx",
        "vad": models_dir / "silero_vad.onnx",
        "stt": models_dir / "ggml-large-v3-turbo.bin",
        "tts_model": models_dir / "kokoro-v1.0.onnx",
        "tts_voices": models_dir / "voices-v1.0.bin",
    }
    status = {k: ("installed" if v.is_file() else "missing")
              for k, v in files.items()}
    binary = resolve_whisper_binary(models_dir)
    status["stt_binary"] = "installed" if binary else "missing"
    components = {
        "wake": LiveKitWakeDetector(str(files["wake"]))
        if files["wake"].is_file() else None,
        "vad": SileroVAD(str(files["vad"]))
        if files["vad"].is_file() else None,
        "stt": WhisperCppSTT(str(files["stt"]),
                             binary=binary or "whisper-cli",
                             runner=stt_runner)
        if files["stt"].is_file() and binary else None,
        "tts": KokoroTTS(getattr(profile, "language", "en"),
                         str(files["tts_model"]),
                         str(files["tts_voices"]))
        if files["tts_model"].is_file() else None,
    }
    return {"components": components, "files": status,
            "pins": PINS, "stt_binary": binary,
            "ready": all(components.values()) and bool(binary)}
