"""Voice components (Dec 2026 pins) + lazy adapters.

Wake: LiveKit WakeWord 2.1.2 `hey_jarvis` (Apache-2.0). The 2.x
API is dict-based: WakeWordModel(models=[...]).predict(frame)
returns {model_name: score}; older float returns are handled.
VAD: Silero VAD v6.3 ONNX directly via onnxruntime (MIT), stateful
h/c tensors, 16kHz 512-sample windows with the 64-sample left
context prepended (576-sample input) the upstream model requires;
feeding 512 alone scored ~0.03 on clear speech on the PC.
STT: whisper.cpp v1.9.6 primary (MIT), subprocess whisper-cli with
language forced from profile; faster-whisper is the fallback.
Model tier auto-picked by specs: full large-v3-turbo took 50-58s
per short utterance on a Ryzen 5 7520U CPU, so CPU-only machines
get quantized tiers (small-q5_1 / large-v3-turbo-q5_0); the full
model is an explicit quality choice, never the CPU default.
Silence/near-silence never reaches STT (energy gate), and known
silence hallucinations are dropped on low-energy audio.
TTS: Kokoro-82M via kokoro-onnx 0.6.1 file loader
(Kokoro(model_path, voices_path)), Apache-2.0.
Dropped: Piper (GPL), pvporcupine, edge-tts, Chatterbox (demoted:
licence/quality review Dec 2026, not a JARVIS voice path).
Adapters import lazily; missing deps/models raise
VoiceDependencyError with the exact fix. Nothing downloads here.
"""
from __future__ import annotations

import math
import os
import shutil
import struct
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Iterable, Optional, Protocol, runtime_checkable

PINS = {
    "livekit-wakeword": "2.1.2",
    "silero-vad": "v6.3 (ONNX, 64-sample context + 512 window)",
    "whisper.cpp": "v1.9.6 (binary build b5907, pinned sha256)",
    "stt_model": "auto tier by specs: base-q5_1 / small-q5_1 / "
                 "large-v3-turbo-q5_0 / large-v3-turbo (GGML)",
    "kokoro-onnx": "0.6.1",
    "sounddevice": ">=0.5",
    "dropped": ["piper (GPL)", "pvporcupine", "edge-tts",
                "chatterbox (demoted)"],
}


class VoiceDependencyError(RuntimeError):
    """Optional voice dependency/model not installed yet."""


# -- STT tiers -------------------------------------------------------
# Ordered fastest -> best quality. approx_bytes from upstream HF
# ggerganov/whisper.cpp; sha256 pinned in onboarding manifest.
STT_TIERS = [
    {"tier": "base-q5_1", "filename": "ggml-base-q5_1.bin",
     "approx_bytes": 59_707_625,
     "note": "fastest CPU tier; small-q5_1 still took 13-15s on "
             "Ryzen 7520U, q5_0/full 45-55s (encoder-bound, "
             "quantization does not speed CPU decode)"},
    {"tier": "small-q5_1", "filename": "ggml-small-q5_1.bin",
     "approx_bytes": 190_085_487,
     "note": "fast CPU tier, conversational latency"},
    {"tier": "large-v3-turbo-q5_0",
     "filename": "ggml-large-v3-turbo-q5_0.bin",
     "approx_bytes": 574_041_195,
     "note": "balanced quantized tier, stronger Hinglish"},
    {"tier": "large-v3-turbo", "filename": "ggml-large-v3-turbo.bin",
     "approx_bytes": 1_624_555_275,
     "note": "full quality; 50-58s/utterance on Ryzen 7520U CPU, "
             "explicit choice or GPU only"},
]
STT_TIER_BY_NAME = {t["tier"]: t for t in STT_TIERS}


def detect_specs() -> dict:
    """Logical CPUs + total RAM (stdlib only, Windows/Linux/macOS)."""
    cpus = os.cpu_count() or 4
    ram_gb = 0.0
    try:
        if hasattr(os, "sysconf") and "SC_PHYS_PAGES" in os.sysconf_names:
            ram_gb = (os.sysconf("SC_PHYS_PAGES")
                      * os.sysconf("SC_PAGE_SIZE")) / 1e9
    except (ValueError, OSError):
        pass
    if not ram_gb and os.name == "nt":
        try:
            import ctypes

            class _Mem(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong),
                            ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong),
                            ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong),
                            ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong),
                            ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual",
                             ctypes.c_ulonglong)]
            mem = _Mem()
            mem.dwLength = ctypes.sizeof(_Mem)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(
                    ctypes.byref(mem)):
                ram_gb = mem.ullTotalPhys / 1e9
        except Exception:
            pass
    return {"cpus": cpus, "ram_gb": round(ram_gb, 1)}


def choose_stt_tier(specs: Optional[dict] = None, *,
                    override: str = "",
                    language: str = "") -> dict:
    """Auto tier by specs; override wins when it names a tier.

    CPU-only reality (PC evidence, Ryzen 7520U 8 logical):
    full 45-58s, large-q5_0 54s, small-q5_1 13-15s per short
    utterance. Quantization shrinks disk, not CPU compute.
    <=8 logical CPUs or <12GB RAM -> base-q5_1 (latency first).
    Bigger CPU + RAM -> small-q5_1. large tiers are never
    auto-picked on CPU; explicit override/GPU path only."""
    if override in STT_TIER_BY_NAME:
        return dict(STT_TIER_BY_NAME[override], reason="override")
    specs = specs or detect_specs()
    cpus = int(specs.get("cpus") or 4)
    ram = float(specs.get("ram_gb") or 0)
    lang = (language or "").lower()
    if lang in ("hinglish", "hi", "hindi", "mr", "marathi") \
            and cpus >= 4 and (not ram or ram >= 8):
        # Base garbles Hindi/Hinglish (PC synthetic + tier notes);
        # small-q5_1 with -ac sizing is ~3-10s but intelligible.
        # Quality wins for the owner's actual language; English
        # profiles keep the latency tier. Override still wins.
        return dict(STT_TIER_BY_NAME["small-q5_1"],
                    reason=f"{lang}: Hinglish quality tier")
    if cpus <= 8 or (ram and ram < 12):
        tier, why = "base-q5_1", f"{cpus} CPUs/{ram}GB: latency tier"
    else:
        tier, why = ("small-q5_1",
                     f"{cpus} CPUs/{ram}GB: balanced tier")
    return dict(STT_TIER_BY_NAME[tier], reason=why)


def stt_threads(specs: Optional[dict] = None) -> int:
    """whisper.cpp threads, PC-benchmarked.

    Ryzen 7520U (8 logical): 8 threads beat 4 by ~20% on every
    tier (base 2.85->2.37s EN, 4.04->3.07s Hinglish) for a short
    utterance burst; clamp 2..8 so JARVIS stays a buddy."""
    cpus = int((specs or detect_specs()).get("cpus") or 4)
    return max(2, min(8, cpus))


# -- audio energy / silence hallucination gate -----------------------
# 16kHz mono int16 PCM. Silence on the PC hallucinated 'you' after
# ~50s of decoding; near-silence must never reach the decoder.
SILENCE_RMS = 120.0        # ~-48.7 dBFS
SILENCE_PEAK = 400
LOW_ENERGY_RMS = 600.0     # hallucination filter applies below this
HALLUCINATIONS = {
    "you", "thank you", "thanks", "thanks for watching",
    "thank you for watching", "please subscribe", "subscribe",
    "bye", "goodbye", "[blank_audio]", "[silence]", "[music]",
    "you you", "the", "a", "i", "oh", "um", "uh", "hmm",
}


def audio_stats(audio: bytes) -> dict:
    n = len(audio) // 2
    if not n:
        return {"samples": 0, "seconds": 0.0, "rms": 0.0, "peak": 0}
    vals = struct.unpack("<%dh" % n, audio[:n * 2])
    peak = max(abs(v) for v in vals)
    rms = math.sqrt(sum(v * v for v in vals) / n)
    return {"samples": n, "seconds": n / 16000.0,
            "rms": rms, "peak": peak}


def is_silence(audio: bytes) -> bool:
    s = audio_stats(audio)
    return (s["seconds"] < 0.25 or s["rms"] < SILENCE_RMS
            or s["peak"] < SILENCE_PEAK)


def clean_transcript(text: str, audio: bytes) -> str:
    """Drop known silence hallucinations on low-energy audio only;
    the same words at real speech energy pass untouched."""
    cleaned = " ".join((text or "").split()).strip()
    if not cleaned:
        return ""
    if audio_stats(audio)["rms"] < LOW_ENERGY_RMS:
        norm = cleaned.lower().strip(" .!?।,")
        if norm in HALLUCINATIONS:
            return ""
    return cleaned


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
    """Silero v6.3 ONNX via onnxruntime, stateful.

    Upstream contract (16kHz): each step feeds 576 samples =
    previous frame's last 64 samples (context) + current 512,
    plus LSTM state [2,1,128] and sr. Feeding 512 alone (the old
    adapter) scored max 0.029 on clear synthetic speech on the PC
    vs 0.027 silence: endpointing could never trigger. Context
    and state carry across frames; reset() clears both."""

    WINDOW = 512
    CONTEXT = 64

    def __init__(self, model_path: Optional[str] = None,
                 threshold: float = 0.5, *, session=None) -> None:
        self.model_path = model_path
        self.threshold = threshold
        self._session = session
        self._state = None
        self._context = None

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
        """Max speech prob over the frame's 512-sample windows.

        Frames may be any length: split into 512 windows, zero-pad
        the tail. Empty frame is silence (0.0), never a crash."""
        import numpy as np
        audio = (np.frombuffer(frame, dtype=np.int16)
                 .astype(np.float32) / 32768.0)
        if audio.size == 0:
            return 0.0
        session = self._load()
        if not hasattr(session, "run"):  # silero_vad pkg callable
            return float(session(audio, 16000).item())
        if self._state is None:
            self._state = np.zeros((2, 1, 128), dtype=np.float32)
        if self._context is None:
            self._context = np.zeros(self.CONTEXT, dtype=np.float32)
        best = 0.0
        for start in range(0, audio.size, self.WINDOW):
            chunk = audio[start:start + self.WINDOW]
            if chunk.size < self.WINDOW:
                chunk = np.pad(chunk, (0, self.WINDOW - chunk.size))
            x = np.concatenate([self._context, chunk])
            inputs = {"input": x.reshape(1, -1),
                      "state": self._state,
                      "sr": np.array(16000, dtype=np.int64)}
            out, self._state = session.run(None, inputs)[:2]
            self._context = chunk[-self.CONTEXT:].copy()
            best = max(best, float(np.asarray(out).reshape(-1)[0]))
        return best

    def is_speech(self, frame: bytes) -> bool:
        return self.probability(frame) >= self.threshold

    def reset(self) -> None:
        self._state = None
        self._context = None


class WhisperCppSTT:
    """whisper.cpp v1.9.6 whisper-cli, auto-tier model.

    Audio arrives as 16kHz mono int16 PCM frames from the loop;
    written to a temp WAV, decoded once (final decode only,
    language forced, partials never execute). Latency tuning:
    greedy decode (beam 1, best-of 1), temperature 0, no-speech
    threshold + suppress non-speech tokens against hallucinations,
    threads sized to physical cores. Silence is gated before the
    decoder ever runs (see is_silence)."""

    LANG = {"en": "en", "hi": "hi", "hinglish": "hi", "mr": "mr"}

    def __init__(self, model_path: Optional[str] = None,
                 binary: str = "whisper-cli", *,
                 runner=None, threads: Optional[int] = None,
                 tier: str = "") -> None:
        self.model_path = model_path
        self.binary = binary
        self._runner = runner
        self.threads = threads if threads else stt_threads()
        self.tier = tier

    @staticmethod
    def audio_ctx(seconds: float) -> int:
        """Encoder context sized to the utterance (50 frames/s).

        Default 1500 = 30s window dominates CPU latency. PC bench:
        base EN 2.69s -> 1.06s at -ac 384, long 7.5s exact at 512,
        too-small 256 truncates/loops on long audio. Formula:
        duration frames + 128 headroom, clamped 384..1500."""
        return max(384, min(1500, int(seconds * 50) + 128))

    def command(self, wav_path: str, language: str,
                seconds: float = 0.0) -> list:
        lang = self.LANG.get((language or "en").lower(), "en")
        return [self.binary, "-m", str(self.model_path),
                "-f", wav_path, "-l", lang,
                "-t", str(self.threads),
                "-ac", str(self.audio_ctx(seconds)),
                "-bs", "1", "-bo", "1", "-tp", "0",
                "--no-speech-thold", "0.6", "--suppress-nst",
                "--no-timestamps",
                "--output-txt", "--output-file", wav_path + ".out"]

    def transcribe(self, audio: bytes, *, language: str = "en") -> str:
        if is_silence(audio):
            return ""   # never decode silence: hallucination + 50s
        if not self.model_path or not Path(self.model_path).is_file():
            raise VoiceDependencyError(
                "whisper.cpp STT model not downloaded; "
                "run onboarding voice setup")
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = str(Path(tmp) / "utterance.wav")
            with wave.open(wav_path, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(audio)
            cmd = self.command(wav_path, language,
                               audio_stats(audio)["seconds"])
            if self._runner is not None:
                out = self._runner(cmd)
                return clean_transcript(str(out), audio)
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
            raw = (txt.read_text(encoding="utf-8")
                   if txt.is_file() else proc.stdout)
            return clean_transcript(raw, audio)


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
        if is_silence(audio):
            return ""
        # Pass float32 samples directly: WAV-container path goes
        # through PyAV decode_audio, whose API breaks across av
        # versions (VM: av 19.1 rejects metadata_errors kwarg).
        import numpy as np
        samples = (np.frombuffer(audio, dtype=np.int16)
                   .astype(np.float32) / 32768.0)
        lang = WhisperCppSTT.LANG.get((language or "en").lower(), "en")
        segments, _info = self._load().transcribe(
            samples, language=lang, vad_filter=True, beam_size=1,
            temperature=0, no_speech_threshold=0.6)
        return clean_transcript(
            " ".join(s.text.strip() for s in segments), audio)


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
                           stt_runner=None, specs=None) -> dict:
    """Wire real components from downloaded model files.

    Missing files/deps are reported per component, never faked;
    pipeline gets only components that can actually load lazily.
    STT file = auto tier for these specs when present, else the
    fastest installed tier (never silently the 50s full model
    when a quantized tier is on disk)."""
    models_dir = Path(models_dir)
    specs = specs or detect_specs()
    override = (os.environ.get("JARVIS_STT_TIER", "")
                or getattr(profile, "stt_tier", "") or "")
    chosen = choose_stt_tier(specs, override=override,
                             language=getattr(profile, "language", ""))
    installed_tiers = [t for t in STT_TIERS
                       if (models_dir / t["filename"]).is_file()]
    active = next((t for t in installed_tiers
                   if t["tier"] == chosen["tier"]),
                  installed_tiers[0] if installed_tiers else chosen)
    files = {
        "wake": models_dir / "hey_jarvis.onnx",
        "vad": models_dir / "silero_vad.onnx",
        "stt": models_dir / active["filename"],
        "tts_model": models_dir / "kokoro-v1.0.onnx",
        "tts_voices": models_dir / "voices-v1.0.bin",
    }
    status = {k: ("installed" if v.is_file() else "missing")
              for k, v in files.items()}
    for t in STT_TIERS:
        status["stt_" + t["tier"]] = (
            "installed" if (models_dir / t["filename"]).is_file()
            else "missing")
    from friday.voice.smart_turn import build_turn_detector
    turn = build_turn_detector(models_dir)
    status["smart_turn"] = "installed" if turn else "missing"
    binary = resolve_whisper_binary(models_dir)
    status["stt_binary"] = "installed" if binary else "missing"
    components = {
        "wake": LiveKitWakeDetector(str(files["wake"]))
        if files["wake"].is_file() else None,
        "vad": SileroVAD(str(files["vad"]))
        if files["vad"].is_file() else None,
        "stt": WhisperCppSTT(str(files["stt"]),
                             binary=binary or "whisper-cli",
                             runner=stt_runner,
                             threads=stt_threads(specs),
                             tier=active["tier"])
        if files["stt"].is_file() and binary else None,
        "tts": KokoroTTS(getattr(profile, "language", "en"),
                         str(files["tts_model"]),
                         str(files["tts_voices"]))
        if files["tts_model"].is_file() else None,
    }
    components["turn"] = turn
    return {"components": components, "files": status,
            "pins": PINS, "stt_binary": binary,
            "stt_tier": active["tier"],
            "stt_tier_wanted": chosen["tier"],
            "stt_tier_reason": chosen.get("reason", ""),
            "stt_threads": stt_threads(specs), "specs": specs,
            "ready": all(v for k, v in components.items() if k != "turn") and bool(binary)}
