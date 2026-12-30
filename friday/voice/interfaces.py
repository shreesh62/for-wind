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
import re
import os
import shutil
import struct
import subprocess
import tempfile
import threading
import unicodedata
import wave
from pathlib import Path
from typing import Iterable, Optional, Protocol, runtime_checkable

from friday.verdict import strict_number as _strict_number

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


def _finite_clamp(value, lo: float, hi: float,
                  fallback: float) -> float:
    """Clamp to [lo, hi]; non-finite/non-numeric -> fallback.

    ``max(lo, min(hi, nan))`` is ``hi``: a corrupt NaN volume
    became full volume and NaN speed became maximum speed.
    Bool/str are corrupt settings, never coerced (True != 1.0).
    """
    number = _strict_number(value)
    return max(lo, min(hi, number)) if number is not None else fallback


def _probability(value):
    """Model score in [0,1] or None when unknown/corrupt.

    Out-of-range/non-finite/bool/str scores are not confidence:
    inf clamped to 1.0 fabricated speech/wake from a broken model.
    """
    if not isinstance(value, (int, float)) and \
            hasattr(value, "item"):
        try:
            value = value.item()  # numpy scalar score
        except Exception:
            return None
    number = _strict_number(value)
    if number is None or not 0.0 <= number <= 1.0:
        return None
    return number


def _threshold(value) -> float:
    # 0 would detect silence (score 0 >= 0); 1 could never fire.
    return _finite_clamp(value, 0.05, 0.95, 0.5)


MAX_TRANSCRIPT_CHARS = 2000
MAX_AUDIO_BYTES = 35 * 32000  # 35s of 16kHz int16; pipeline cap 30s
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def redact_bounded(text, limit: int = 300) -> str:
    """Typed callers add the type; secret-redacted + bounded here.

    Fail closed: if the redactor chokes, no raw text escapes.
    """
    if isinstance(limit, bool) or not isinstance(limit, int):
        limit = 300
    limit = max(0, min(10000, limit))
    # Non-text is unknown, not a string to echo: str() on a
    # corrupt object can leak or raise before any bound applies.
    raw = text if isinstance(text, str) else ""
    raw = _CONTROL.sub(" ", raw[:20000])
    # Obfuscation must not hide a secret label: fullwidth /
    # zero-width forms normalise, and markdown emphasis glued
    # to a label ("**password**", "pass**word**") collapses
    # before any label pattern runs.
    raw = unicodedata.normalize("NFKC", raw)
    raw = "".join(ch for ch in raw
                  if unicodedata.category(ch) != "Cf")
    raw = re.sub(
        r"(\*\*|__)(?=[A-Za-z])"
        r"|(?<![`])`(?=[A-Za-z])"
        r"|(?<=[A-Za-z])(\*\*|__)"
        r"|(?<=[A-Za-z])`(?![`])",
        "", raw)
    # Labelled forms the shared redactor misses, scrubbed
    # before it can eat a first digit group and leave the
    # rest: pass phrase/pwd values, grouped SSN, labelled
    # date of birth and home address (spoken text included).
    raw = re.sub(
        r"\b(pass[\s\-]+phrase|passphrase|pass[\s\-]+word|secret[\s_\-]*key|seed[\s_\-]*phrase|pwd|mpin|upin)\b"
        r"(?:\s*(?:is|:|=)\s*\S+|\s+\S{4,})",
        r"\1 [redacted]", raw, flags=re.IGNORECASE)
    raw = re.sub(r"\b(?:\d{4}[- ]){3}\d{4}\b",
                 "[redacted]", raw)
    raw = re.sub(r"\b(seed[\s_\-]*phrase|mnemonic)\b"
                 r"(?:\s*(?:is|:|=)\s*|\s+)[^\n;.]+",
                 r"\1 [redacted]", raw, flags=re.IGNORECASE)
    raw = re.sub(
        r"\b(social\s+security(?:\s+number)?|ssn)\b"
        r"\s*[:\-]?\s*(?:\d[ -]?){8,}\d",
        r"\1 [redacted]", raw, flags=re.IGNORECASE)
    raw = re.sub(
        r"\b(date\s+of\s+birth|d\.?o\.?b\.?|born(?:\s+on)?|"
        r"birth\s*date)\b\s*(?:[:\-]|\bis\b|\bwas\b)?\s*"
        r"(?:\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}"
        r"|\d{4}[/\-.]\d{1,2}[/\-.]\d{1,2}"
        r"|\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|"
        r"oct|nov|dec)[a-z]*\.?\s+\d{4}"
        r"|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)"
        r"[a-z]*\.?\s+\d{1,2},?\s+\d{4})",
        r"\1 [date]", raw, flags=re.IGNORECASE)
    raw = re.sub(
        r"\b((?:home|residential|postal|permanent|current|"
        r"mailing|billing|shipping)?\s*address)\b"
        r"(?:\s*(?:[:\-]|\bis\b)\s*[^\n;.]+"
        r"|\s+\d{1,5}[a-z]?\b[^\n;.]*?\b(?:road|rd|street|st|"
        r"avenue|ave|lane|ln|nagar|chowk|marg|sector|colony|"
        r"society)\b[^\n;.,]*(?:,\s*[^\n;.]+)?)",
        r"\1 [address]", raw, flags=re.IGNORECASE)
    raw = re.sub(
        r"\b(code|pin)\b\s*(?:is|:|=)\s*"
        r"(?:\d[ -]?){3,7}\d\b",
        r"\1 [redacted]", raw, flags=re.IGNORECASE)
    try:
        from friday.secrets_text import redact
        raw = redact(raw)
    except Exception:
        return "[redaction unavailable]"
    return raw[:limit]


def _audio_bytes(audio, cap=None):
    if not isinstance(audio, (bytes, bytearray, memoryview)):
        return b""
    # Slice before copying: a huge buffer must not be duplicated
    # whole just to keep its first cap bytes.
    data = bytes(audio[:cap]) if cap is not None else bytes(audio)
    return data[:len(data) - (len(data) % 2)]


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
    cpus = max(1, min(256, os.cpu_count() or 4))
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
    if not math.isfinite(ram_gb) or ram_gb < 0:
        ram_gb = 0.0
    return {"cpus": cpus, "ram_gb": round(min(ram_gb, 4096.0), 1)}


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
    if isinstance(override, str) and override in STT_TIER_BY_NAME:
        return dict(STT_TIER_BY_NAME[override], reason="override")
    if not isinstance(specs, dict):
        specs = detect_specs()
    cpus_num = _strict_number(specs.get("cpus"))
    cpus = int(cpus_num) if cpus_num is not None else 4
    cpus = max(1, min(256, cpus))
    ram_num = _strict_number(specs.get("ram_gb"))
    ram = max(0.0, min(4096.0, ram_num)) if ram_num is not None else 0.0
    lang = language.lower() if isinstance(language, str) else ""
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
    if not isinstance(specs, dict):
        specs = detect_specs()
    cpus_num = _strict_number(specs.get("cpus"))
    cpus = int(cpus_num) if cpus_num is not None else 4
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
    data = _audio_bytes(audio, cap=MAX_AUDIO_BYTES)
    n = len(data) // 2
    if not n:
        return {"samples": 0, "seconds": 0.0, "rms": 0.0, "peak": 0}
    # Chunked iter_unpack: no whole-utterance tuple copy.
    peak = 0
    squares = 0
    for (v,) in struct.iter_unpack("<h", data):
        if abs(v) > peak:
            peak = abs(v)
        squares += v * v
    return {"samples": n, "seconds": n / 16000.0,
            "rms": math.sqrt(squares / n), "peak": peak}


def is_silence(audio: bytes) -> bool:
    s = audio_stats(audio)
    return (s["seconds"] < 0.25 or s["rms"] < SILENCE_RMS
            or s["peak"] < SILENCE_PEAK)


def clean_transcript(text: str, audio: bytes) -> str:
    """Drop known silence hallucinations on low-energy audio only;
    the same words at real speech energy pass untouched."""
    if not isinstance(text, str):
        return ""
    _norm = unicodedata.normalize("NFKC", text[:20000])
    _norm = "".join(ch for ch in _norm
                    if unicodedata.category(ch) != "Cf")
    cleaned = " ".join(_CONTROL.sub(
        " ", _norm).split()).strip()
    cleaned = cleaned[:MAX_TRANSCRIPT_CHARS].rsplit(" ", 1)[0] \
        if len(cleaned) > MAX_TRANSCRIPT_CHARS else cleaned
    if not cleaned:
        return ""
    # Decoder repetition loop (EN audio forced through hi gave one
    # token ~60x): garbage the brain must never act on.
    _toks = cleaned.lower().strip(" .!?।,").split()
    if len(_toks) >= 8:
        from collections import Counter
        _top, _count = Counter(_toks).most_common(1)[0]
        if _count >= 8 and _count / len(_toks) >= 0.6:
            return ""
    if audio_stats(audio)["rms"] < LOW_ENERGY_RMS:
        norm = cleaned.lower().strip(" .!?।,")
        if norm in HALLUCINATIONS or norm.replace(" ", "") in {
                h.replace(" ", "") for h in HALLUCINATIONS}:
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
        self.model_path = model_path if isinstance(
            model_path, str) else None
        self.threshold = _threshold(threshold)
        self.model_name = model_name if isinstance(model_name, str) and model_name else "hey_jarvis"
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
        # int16 PCM bytes arrive as shape () and raise on PC.
        # Single call: the old bytes-retry masked the real error
        # and doubled latency on every failing frame.
        import numpy as np
        if not isinstance(frame, (bytes, bytearray, memoryview)):
            return 0.0
        frame = bytes(frame[:32768])  # slice before copying
        if len(frame) % 2:
            frame = frame + b"\x00"
        if not frame:
            if self._model is None:
                self._load()  # surface missing-model error clearly
            return 0.0
        audio = (np.frombuffer(frame, dtype=np.int16)
                 .astype(np.float32) / 32768.0)
        result = self._load().predict(audio)
        if isinstance(result, dict):
            # Only our wake model's score counts; another model's
            # 0.99 must never wake JARVIS.
            # A score beside a contradictory verdict (status/
            # ok/approved saying no, failure flag in any form)
            # is failed inference, never a wake.
            _words = ("false", "0", "failed", "failure", "fail",
                      "error", "refused", "denied", "cancelled",
                      "canceled", "killed", "timeout", "timed_out",
                      "aborted", "no", "off", "unknown", "blocked",
                      "unsuccessful", "rejected", "declined",
                      "incomplete", "pending", "unverified",
                      "not_ok", "queued", "running")
            _success = ("true", "yes", "1", "on", "ok", "done",
                        "success", "completed", "verified",
                        "approved", "accepted")

            def _norm_key(key):
                if isinstance(key, (bytes, bytearray)):
                    try:
                        key = bytes(key).decode("ascii")
                    except (UnicodeDecodeError, ValueError):
                        return ""
                if not isinstance(key, str):
                    return ""
                key = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_",
                              key.strip())
                return re.sub(r"[^A-Za-z0-9]+", "_", key) \
                    .strip("_").lower()

            def _no(value):
                if value is True:
                    return False
                if value is False or value is None:
                    return True
                if isinstance(value, (int, float)) and \
                        not isinstance(value, bool):
                    return value != 1
                if isinstance(value, str):
                    return re.sub(r"[\s\-]+", "_",
                                  value.strip().lower()
                                  ).strip("_.!?") not in _success
                return True  # corrupt present verdict

            def _flagged(value):
                if value is None or value is False:
                    return False
                if isinstance(value, (int, float)) and \
                        not isinstance(value, bool):
                    return value != 0
                if isinstance(value, str):
                    return value.strip().lower() not in (
                        "", "false", "no", "off", "0")
                return True

            _bad = False
            for _k, _v in result.items():
                _nk = _norm_key(_k)
                if _nk in ("error", "errors", "exception",
                           "failure", "error_message", "err") \
                        and _v:
                    _bad = True
                elif _nk in ("ok", "success", "verified",
                             "approved", "accepted", "is_ok") \
                        and _no(_v):
                    _bad = True
                elif _nk in ("status", "state", "verdict",
                             "phase", "status_code",
                             "http_status"):
                    if isinstance(_v, (int, float)) and \
                            not isinstance(_v, bool):
                        _bad = _bad or _v <= 0 or _v >= 400
                    elif isinstance(_v, str):
                        _bad = _bad or re.sub(
                            r"[\s\-]+", "_", _v.strip().lower()
                        ).strip("_.!?") in _words
                    elif _v is not None:
                        _bad = True
                elif _nk in ("failed", "refused", "denied",
                             "cancelled", "killed", "timeout",
                             "timed_out", "blocked", "truncated",
                             "incomplete", "pending", "unknown",
                             "unverified", "rejected",
                             "error_occurred", "has_failed") \
                        and _flagged(_v):
                    _bad = True
                elif _nk in ("errno", "error_code", "failures",
                             "failed_count", "error_count") \
                        and _flagged(_v):
                    _bad = True
            if _bad:
                return 0.0  # failed inference is not a wake
            if not isinstance(self.model_name, str) \
                    or not self.model_name:
                return 0.0  # corrupt identity: no model's score
            if self.model_name not in result:
                return 0.0
            value = _probability(result[self.model_name])
        else:
            value = _probability(result)  # legacy float API
        return value if value is not None else 0.0

    def detect(self, frame: bytes) -> bool:
        # Revalidate at use: a mutated 0/negative threshold
        # would wake on silence.
        return self.score(frame) >= _threshold(self.threshold)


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
        self.model_path = model_path if isinstance(
            model_path, str) else None
        self.threshold = _threshold(threshold)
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
        frame = _audio_bytes(frame, cap=131072)  # <=128 windows/frame
        audio = (np.frombuffer(frame, dtype=np.int16)
                 .astype(np.float32) / 32768.0)
        if audio.size == 0:
            return 0.0
        session = self._load()
        if not hasattr(session, "run"):  # silero_vad pkg callable
            raw = session(audio, 16000)
            raw = raw.item() if hasattr(raw, "item") else raw
            value = _probability(raw)
            return value if value is not None else 0.0
        if self._state is None or \
                getattr(self._state, "shape", None) != (2, 1, 128):
            self._state = np.zeros((2, 1, 128), dtype=np.float32)
        if self._context is None or \
                getattr(self._context, "shape", None) != (self.CONTEXT,):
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
            flat = np.asarray(out).reshape(-1)
            if flat.size != 1:
                return 0.0  # corrupt model contract, never speech
            value = _probability(flat[0].item()
                                 if hasattr(flat[0], "item")
                                 else flat[0])
            if value is None:
                return 0.0
            best = max(best, value)
        return best

    def is_speech(self, frame: bytes) -> bool:
        return self.probability(frame) >= _threshold(
            self.threshold)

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

    LANG = {"en": "en", "hi": "hi", "hinglish": "auto", "mr": "mr"}

    @staticmethod
    def stt_language(language: str = "en") -> str:
        """Profile language -> whisper language code. Hinglish is
        code-switching: forcing hi turned English commands into
        Devanagari/repetition loops on the VM roundtrip, forcing
        en mangles Hindi words. "auto" lets whisper pick per
        utterance. Variants (hi-IN, Hindi, en-US) normalise."""
        lang = (language if isinstance(language, str) and language else "en").strip().lower().replace("_", "-")
        if lang in ("hinglish", "hi-en", "en-hi", "auto"):
            return "auto"
        if lang.startswith("hi") or lang == "hindi":
            return "hi"
        if lang.startswith("mr") or lang == "marathi":
            return "mr"
        return "en"

    def __init__(self, model_path: Optional[str] = None,
                 binary: str = "whisper-cli", *,
                 runner=None, threads: Optional[int] = None,
                 tier: str = "") -> None:
        self.model_path = model_path if isinstance(model_path, str) else None
        self.binary = binary if isinstance(binary, str) and binary else "whisper-cli"
        self._runner = runner
        threads_num = _strict_number(threads)
        self.threads = (max(1, min(16, int(threads_num)))
                        if threads_num is not None else stt_threads())
        self.tier = tier if isinstance(tier, str) else ""

    @staticmethod
    def audio_ctx(seconds: float) -> int:
        """Encoder context sized to the utterance (50 frames/s).

        Default 1500 = 30s window dominates CPU latency. PC bench:
        base EN 2.69s -> 1.06s at -ac 384, long 7.5s exact at 512,
        too-small 256 truncates/loops on long audio. Formula:
        duration frames + 128 headroom, clamped 384..1500."""
        secs = _strict_number(seconds)
        if secs is None or secs < 0:
            return 1500  # unknown duration: full context, never crash
        return max(384, min(1500, int(secs * 50) + 128))

    def command(self, wav_path: str, language: str,
                seconds: float = 0.0) -> list:
        lang = self.stt_language(language)
        if not isinstance(self.model_path, str) or \
                not self.model_path:
            raise VoiceDependencyError(
                "whisper model path is not configured")
        return [self.binary, "-m", self.model_path,
                "-f", wav_path, "-l", lang,
                "-t", str(self.threads),
                "-ac", str(self.audio_ctx(seconds)),
                "-bs", "1", "-bo", "1", "-tp", "0",
                "--no-speech-thold", "0.6", "--suppress-nst",
                "--no-timestamps",
                "--output-txt", "--output-file", wav_path + ".out"]

    def transcribe(self, audio: bytes, *, language: str = "en") -> str:
        if not isinstance(audio, (bytes, bytearray, memoryview)):
            raise VoiceDependencyError("STT audio must be PCM bytes")
        audio = _audio_bytes(audio)
        if len(audio) > MAX_AUDIO_BYTES:
            raise VoiceDependencyError(
                "utterance too long for STT (over 35s); refused, "
                "not truncated into a partial command")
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
                if not isinstance(out, str):
                    # str(None) == "None" was a fabricated command.
                    raise VoiceDependencyError(
                        "STT runner returned non-text transcript")
                return clean_transcript(out, audio)
            try:
                proc = subprocess.run(
                    cmd, capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=120)
            except FileNotFoundError as exc:
                raise VoiceDependencyError(
                    f"{self.binary} not found; download the "
                    "whisper.cpp binary in voice setup "
                    "(whisper_cpp_binary, consent download)") from exc
            except subprocess.TimeoutExpired as exc:
                raise VoiceDependencyError(
                    "whisper.cpp timed out; transcript unknown") from exc
            if proc.returncode != 0:
                raise VoiceDependencyError(
                    "whisper.cpp failed: "
                    + redact_bounded(proc.stderr or ""))
            txt = Path(wav_path + ".out.txt")
            if not txt.is_file():
                # stdout is decoder logging, not a transcript.
                raise VoiceDependencyError(
                    "whisper.cpp produced no transcript file")
            with txt.open(encoding="utf-8", errors="replace") as fh:
                raw = fh.read(65536)  # bounded; clean caps further
            return clean_transcript(raw, audio)


# -- TTS voices: atomic voice+language pairing ----------------------
# PC bug (2026-12-20): Hinglish profile fell back to heavy bm_george
# driven with lang="hi", and Kokoro 24kHz PCM was played at 16kHz,
# pitching speech down slow/heavy/garbled. Defaults are now normal
# clear voices, pairing is atomic, output resampled to 16kHz.
VOICE_CATALOG = [
    {"id": "af_heart", "label": "Heart - normal clear (default)",
     "lang": "en-us", "family": "en"},
    {"id": "af_bella", "label": "Bella - clear female",
     "lang": "en-us", "family": "en"},
    {"id": "am_michael", "label": "Michael - normal male",
     "lang": "en-us", "family": "en"},
    {"id": "bf_emma", "label": "Emma - British female",
     "lang": "en-gb", "family": "en"},
    {"id": "bm_george", "label": "George - heavy British male",
     "lang": "en-gb", "family": "en"},
    {"id": "hf_alpha", "label": "Alpha - Hindi clear (default)",
     "lang": "hi", "family": "hi"},
    {"id": "hf_beta", "label": "Beta - Hindi female",
     "lang": "hi", "family": "hi"},
    {"id": "hm_omega", "label": "Omega - Hindi male",
     "lang": "hi", "family": "hi"},
]
VOICE_BY_ID = {v["id"]: v for v in VOICE_CATALOG}
DEFAULT_VOICE = {"en": "af_heart", "hi": "hf_alpha"}
_HINDI_LANGS = {"hi", "hindi", "mr", "marathi", "devanagari"}
_DEVANAGARI = re.compile(r"[\u0900-\u097F]")


def voice_family(language: str = "", text: str = "") -> str:
    """hi only for Hindi/Marathi/Devanagari; Hinglish (roman) is en
    so it gets af_heart/en-us, never a Hindi-lang mismatch."""
    if isinstance(text, str) and text and _DEVANAGARI.search(text):
        return "hi"
    lang = (language.strip().lower().replace("_", "-")
            if isinstance(language, str) else "")
    if lang in _HINDI_LANGS or lang.startswith(("hi-", "mr-")):
        return "hi"
    return "en"


def resolve_voice(language: str = "en", selected: str = "",
                  text: str = "") -> dict:
    """Atomic {id, lang, family}: a selected voice is honoured only
    when its family matches the utterance; mismatched/unknown ids
    fall back to the normal default, never cross-paired."""
    fam = voice_family(language, text)
    chosen = VOICE_BY_ID.get(selected.strip().lower()) \
        if isinstance(selected, str) else None
    if chosen is None or chosen["family"] != fam:
        chosen = VOICE_BY_ID[DEFAULT_VOICE[fam]]
    return dict(chosen)


_ABBREV = [(r"\bpls\b", "please"), (r"\bplz\b", "please"),
           (r"\bthx\b", "thanks"), (r"\bbtw\b", "by the way"),
           (r"\bidk\b", "I do not know"), (r"\bapprox\.(?=\s|$)|\bapprox\b", "approximately"),
           (r"\bvs\.(?=\s|$)|\bvs\b", "versus"), (r"\be\.g\.(?=\s|$)|\be\.g\b", "for example"),
           (r"\bi\.e\.(?=\s|$)|\bi\.e\b", "that is"), (r"\bmr\.(?=\s|$)|\bmr\b", "mister"),
           (r"\bdr\.(?=\s|$)|\bdr\b", "doctor"), (r"\bst\.(?=\s|$)|\bst\b", "saint"),
           (r"\betc\.(?=\s|$)|\betc\b", "et cetera"),
           (r"\bet al\.(?=\s|$)|\bet al\b", "and others"),
           (r"\bviz\.(?=\s|$)|\bviz\b", "namely"),
           (r"\bprof\.(?=\s|$)|\bprof\b", "professor"),
           (r"\bdept\.(?=\s|$)|\bdept\b", "department"),
           (r"\bgovt\.(?=\s|$)|\bgovt\b", "government"),
           (r"\buniv\.(?=\s|$)|\buniv\b", "university"),
           (r"\bassn\.(?=\s|$)|\bassn\b", "association"),
           (r"\bfig\.(?=\s*\d)", "figure"),
           (r"\bno\.(?=\s*\d)", "number"),
           (r"\brd\.(?=\s|,|$)", "road"),
           (r"\bave\.(?=\s|,|$)", "avenue"),
           (r"\bblvd\.(?=\s|,|$)", "boulevard"),
           (r"\binc\.(?=\s|,|$)", "incorporated"),
           (r"\bltd\.(?=\s|,|$)", "limited"),
           (r"\bco\.(?=\s|$)", "company"),
           (r"\bsr\.(?=\s|$)", "senior"), (r"\bjr\.(?=\s|$)", "junior"),
           (r"\bjan\.(?=\s*\d)|\bjan\b(?=\s+\d)", "january"),
           (r"\bfeb\.(?=\s*\d)|\bfeb\b(?=\s+\d)", "february"),
           (r"\bmar\.(?=\s*\d)|\bmar\b(?=\s+\d)", "march"),
           (r"\bapr\.(?=\s*\d)|\bapr\b(?=\s+\d)", "april"),
           (r"\bjun\.(?=\s*\d)|\bjun\b(?=\s+\d)", "june"),
           (r"\bjul\.(?=\s*\d)|\bjul\b(?=\s+\d)", "july"),
           (r"\baug\.(?=\s*\d)|\baug\b(?=\s+\d)", "august"),
           (r"\bsept?\.(?=\s*\d)|\bsept?\b(?=\s+\d)", "september"),
           (r"\boct\.(?=\s*\d)|\boct\b(?=\s+\d)", "october"),
           (r"\bnov\.(?=\s*\d)|\bnov\b(?=\s+\d)", "november"),
           (r"\bdec\.(?=\s*\d)|\bdec\b(?=\s+\d)", "december"),
           # units said as words, attached to a number or spaced
           (r"(?<=\d)\s*kg\b|\bkg\b", " kilograms"),
           (r"(?<=\d)\s*mg\b|\bmg\b", " milligrams"),
           (r"(?<=\d)\s*ml\b|\bml\b", " millilitres"),
           (r"(?<=\d)\s*l\b", " litres"),
           (r"(?<=\d)\s*km\b|\bkm\b", " kilometres"),
           (r"(?<=\d)\s*cm\b|\bcm\b", " centimetres"),
           (r"(?<=\d)\s*mm\b|\bmm\b", " millimetres"),
           (r"(?<=\d)\s*ft\b|\bft\b", " feet"),
           (r"(?<=\d)\s*lbs?\b|\blbs\b", " pounds"),
           (r"(?<=\d)\s*hrs?\b|\bhrs\b", " hours"),
           (r"(?<=\d)\s*mins?\b", " minutes"),
           (r"(?<=\d)\s*secs?\b", " seconds"),
           (r"(?<=\d)\s*tb\b|\btb\b", " terabytes"),
           (r"(?<=\d)\s*pb\b|\bpb\b", " petabytes"),
           (r"(?<=\d)\s*gb\b|\bgb\b", " gigabytes"),
           (r"(?<=\d)\s*mb\b|\bmb\b", " megabytes"),
           (r"(?<=\d)\s*kb\b|\bkb\b", " kilobytes"),
           (r"(?<=\d)\s*ghz\b|\bghz\b", " gigahertz"),
           (r"(?<=\d)\s*mhz\b|\bmhz\b", " megahertz"),
           (r"(?<=\d)\s*kw\b|\bkw\b", " kilowatts"),
           # Single-letter units only after a digit, so the
           # preposition "in" / a bare "m" stays a word.
           (r"(?<=\d)\s*in\b", " inches"),
           (r"(?<=\d)\s*g\b", " grams"),
           (r"(?<=\d)\s*m\b", " metres")]


# Grouped digit runs (card/phone/account shapes) and the
# separator runs between their groups. A separator run is
# canonical when it is exactly one space or one hyphen --
# the forms the shared redactor recognises as a secret and
# renders "[redacted]" -- and non-canonical otherwise (a
# dot/comma/slash/colon/underscore, punctuation padded with
# spaces, repeated punctuation, or multi-whitespace).
_GROUPED_DIGITS = re.compile(
    r"(?<!\d)\d+(?:(?:[ \t]*[.,_:/]{1,2}[ \t]*"
    r"|[\r\n\t]+|[ \t]{2,}|[ ]|-)\d+)+(?!\d)")
# Non-canonical separators first: a findall that matched the
# single spaces inside " . " / "  " would misread one
# separator run as several.
_GROUP_SEP = re.compile(
    r"[ \t]*[.,_:/]{1,2}[ \t]*|[\r\n\t]+|[ \t]{2,}|[ ]|-")


def _spoken_grouped_numbers(text: str) -> str:
    """Non-canonical grouped numbers are spoken "the number".

    The shared redactor now also catches dotted card runs
    (``4111.1111.1111.1111``) and renders them "[redacted]",
    which is right for logs/memory but erases the spoken
    distinction this layer has always made: a canonical
    spaced/hyphenated card is a secret ("redacted"), any
    other grouped long number is simply "the number" --
    never its digits. Rewriting the non-canonical forms
    here, before redaction, restores that semantics without
    weakening redaction anywhere else, and closes the
    separator variants neither layer caught (dot-space from
    markup removal, comma-space, double-space, tab/newline
    grouping, a >19-digit tail the card pattern left
    behind). Shapes that are not grouped numbers keep their
    own spoken forms: dates/times (1-2 digit groups), IPv4
    addresses, thousands amounts, coordinates/decimals
    (short integer part), and canonical forms (left for the
    redactor / digit-run rule downstream).
    """
    def replace(match):
        raw = match.group(0)
        groups = re.findall(r"\d+", raw)
        seps = _GROUP_SEP.findall(raw)
        if len(seps) != len(groups) - 1:
            return raw
        if all(sep in (" ", "-") for sep in seps):
            return raw  # canonical: redactor decides
        total = sum(len(group) for group in groups)
        if total < 10:
            return raw
        # Group shape: interior groups are card/phone sized;
        # a short first group is a country code ("91.98765.
        # 43210") and a short last group a card tail
        # ("4111.1111.1111.1"), each only beside full groups.
        if any(not 3 <= len(group) <= 6
               for group in groups[1:-1]):
            return raw
        if len(groups[0]) > 6 or len(groups[-1]) > 6:
            return raw
        if len(groups[0]) < 3 and not (
                len(groups) >= 3 and total >= 12):
            return raw
        if len(groups[-1]) < 3 and len(groups) < 3:
            return raw
        # IPv4 keeps "the address": four dotted groups of at
        # most three digits, each a real octet.
        if len(groups) == 4 and all(sep == "." for sep in seps) \
                and all(len(group) <= 3 and int(group) <= 255
                        for group in groups):
            return raw
        # Thousands amount is not a grouped secret: comma
        # grouping with three-digit trailing groups is left
        # for the downstream amount/digit-run rules.
        if all(sep.strip() == "," for sep in seps) \
                and len(groups[0]) <= 3 \
                and all(len(group) == 3 for group in groups[1:]):
            return raw
        # One token, not "the number": a preceding secret
        # label ("password: ...") redacts the next token
        # whole, so a two-word placeholder would leave
        # "the" behind and eat the word after it. Unlabelled,
        # the kebab-identifier rule below speaks it as
        # "the number".
        return "the-number"

    return _GROUPED_DIGITS.sub(replace, text)


def verbalize_for_speech(text: str, *, max_chars: int = 600) -> str:
    """Dual-channel rendering: written display text -> spoken form.

    A human never says slash/dash/underscore/markdown. Every TTS
    path must pass through here (KokoroTTS.synthesize does).
    General mechanisms only; exact spelling/code is a deliberate
    mode elsewhere, never a raw symbol dump."""
    if isinstance(max_chars, bool) or \
            not isinstance(max_chars, int):
        max_chars = 600
    elif max_chars == 0:
        return ""
    elif max_chars < 0:
        max_chars = 600  # pinned legacy: corrupt cap defaults
    max_chars = min(max_chars, 10000)
    if not isinstance(text, str):
        return ""
    # Bounded work + secrets never spoken: redact before any
    # rendering (password/api-key/otp values, labelled or not).
    # Devanagari/fullwidth digits are the same numbers:
    # normalise before redaction so a labelled code in those
    # digits still redacts, and dates/times below read them
    # like ASCII digits. Non-canonical grouped numbers become
    # "the number" before the redactor can flatten them to
    # "[redacted]" (see _spoken_grouped_numbers).
    t = text[:20000].translate(
        {**{0x0966 + i: str(i) for i in range(10)},
         **{0xFF10 + i: str(i) for i in range(10)},
         0xFF0E: "."})
    t = redact_bounded(_spoken_grouped_numbers(t), limit=20000)
    t = re.sub(r"```.*?```", " ", t, flags=re.S)
    import html as _html
    t = _html.unescape(t)
    t = re.sub(r"<[^>]{1,200}>", " ", t)  # markup is not spoken
    # Unescaping/markup removal can reassemble a secret the
    # first redaction could not see ("password&#58; x",
    # "pass<b>word</b>: x"): redact the rendered form too.
    # Markup removal also pads grouped numbers with spaces
    # ("4111. 1111 .1111.1111"), so the grouped-number
    # rendering runs again on the reassembled form.
    t = redact_bounded(_spoken_grouped_numbers(t), limit=20000)
    # Dates/times read as dates/times, before digit-run redaction
    # or fraction/kebab rules can shred them. Day-first (India).
    t = re.sub(r"\b(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})"
               r"(?::\d{2})?(?:[+-]\d{2}:?\d{2}|Z)?\b",
               r"\3 \2 \1 at \4 \5", t)
    t = re.sub(r"\b(\d{4})[/.](\d{1,2})[/.](\d{1,2})\b",
               r"\3 \2 \1", t)
    t = re.sub(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\b",
               lambda m: (f"{m.group(1)} {m.group(2)} {m.group(3)}"
                          if int(m.group(1)) <= 31
                          and int(m.group(2)) <= 12
                          else m.group(0)), t)
    t = re.sub(r"\b(\d{1,2}):(\d{2}):(\d{2})\b", r"\1 \2 \3", t)
    t = re.sub(r"\b(\d{1,2}):(\d{2})\s*([aApP])[mM]\b",
               lambda m: f"{m.group(1)} {m.group(2)} "
                         f"{m.group(3).lower()}m", t)
    # Long lists/tables are summarised, not enumerated endlessly:
    # keep the first few entries and say how many more there are.
    _lines = t.splitlines()
    _item = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+\S")
    _row = re.compile(r"^\s*\|.*\|\s*$")
    for _pat, _keep in ((_item, 5), (_row, 6)):
        _idx = [i for i, ln in enumerate(_lines) if _pat.match(ln)
                and not re.match(r"^\s*\|[\s:|-]+\|\s*$", ln)]
        if len(_idx) > _keep + 1:
            _drop = set(_idx[_keep:])
            _lines = [ln for i, ln in enumerate(_lines)
                      if i not in _drop]
            _lines.append(f"and {len(_drop)} more items.")
    t = "\n".join(_lines)
    # Opaque identifiers are not narration.
    t = re.sub(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}"
               r"-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b",
               "the number", t)
    t = re.sub(r"\b[0-9a-fA-F]{32,}\b", "the number", t)
    t = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "the address", t)
    t = re.sub(r"\b(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}\b",
               "the number", t)
    # Card / phone / long digit runs are personal, not narration.
    # Grouped forms (4111 1111..., 4111.1111..., 98765 43210)
    # are the same numbers with separators, never spoken digits.
    t = re.sub(r"\b(?:\d[ .,_:/-]?){9,18}\d\b", "the number", t)
    # Spaced/hyphenated short codes are still codes, not narration.
    t = re.sub(r"\b(?:\d[ -]){3,7}\d\b", "the number", t)
    t = re.sub(r"\+\d{1,3}[ -]\d{4,5}[ -]\d{4,6}\b",
               "the number", t)
    # Parenthesised area-code forms are the same number.
    t = re.sub(r"(?:\+\d{1,3}[ -]?)?\(\d{3,5}\)[ -]?\d{3,5}"
               r"[ -]?\d{4}\b", "the number", t)
    # UNC, home-relative, env-var and relative paths.
    t = re.sub(r"\\\\[^\s]+", "the file", t)
    t = re.sub(r"(?<!\w)~(?:/[\w.\-]+)+", "the file", t)
    t = re.sub(r"%[A-Za-z_][\w]*%(?:\\[\w.\-]+)*", "the file", t)
    t = re.sub(r"\$[A-Z_][A-Z0-9_]*(?:/[\w.\-]+)*", "the file", t)
    t = re.sub(r"(?<!\w)(?:[\w.\-]+/){1,}[\w.\-]+\.[A-Za-z]{1,8}\b",
               "the file", t)
    t = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"(?:https?|ftp|file|ws|wss)://\S+|www\.\S+",
               "the link", t, flags=re.IGNORECASE)
    t = re.sub(r"\b(?:mailto|tel|sms):\S+", "the link", t,
               flags=re.IGNORECASE)
    # Bare domain with a path is still a link, not narration.
    t = re.sub(
        r"\b(?:[\w-]+\.)+(?:com|in|org|net|io|ai|co|dev|app|"
        r"edu|gov|info|me|tv|uk|us)(?:\.[\w-]+)?/\S*",
        "the link", t, flags=re.IGNORECASE)
    t = re.sub(r"\$\{[^}]+\}(?:/\S*)?", "the file", t)
    t = re.sub(r"\$[A-Za-z_]\w*(?:/[\w.\-]+)*", "the file", t)
    t = re.sub(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b", "the email address", t)
    t = re.sub(r"[A-Za-z]:[\\/](?:[^\s]+)", "the file", t)
    t = re.sub(r"(?<!\w)/(?:[\w.-]+/)+[\w.-]*", "the file", t)
    t = re.sub(r"`([^`]*)`", r"\1", t)
    t = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", t)
    t = re.sub(r"(?m)^\s*[-*+]\s+", "", t)
    t = re.sub(r"(?m)^\s*\d+[.)]\s+", "", t)
    t = re.sub(r"[*~]{1,3}([^*~]+)[*~]{1,3}", r"\1", t)
    t = re.sub(r"(?<!\w)_{1,3}([^_]+)_{1,3}(?!\w)", r"\1", t)
    # ISO dates read as dates, not three bare numbers (before
    # kebab-identifier splitting would shred them)
    t = re.sub(r"\b(\d{4})-(\d{2})-(\d{2})\b",
               r"\3 \2 \1", t)
    # identifiers: snake/kebab/camel -> spoken words
    t = re.sub(r"\b\w+(?:[_-]\w+)+\b",
               lambda m: m.group(0).replace("_", " ").replace("-", " "), t)
    t = re.sub(r"\b[a-z]+(?:[A-Z][a-z]+)+\b",
               lambda m: re.sub(r"(?<=[a-z])(?=[A-Z])", " ", m.group(0)).lower(), t)
    t = re.sub(r"\b[A-Z]{2,}(?=[A-Z][a-z])",
               lambda m: m.group(0).lower() + " ", t)
    t = re.sub(r"\b(?:[A-Z][a-z]+){2,}\b",
               lambda m: re.sub(r"(?<=[a-z])(?=[A-Z])", " ",
                                m.group(0)).lower(), t)
    # units a human says as words, never symbol names
    t = re.sub(r"°\s*C\b", " degrees celsius", t)
    t = re.sub(r"°\s*F\b", " degrees fahrenheit", t)
    t = t.replace("°", " degrees ")
    for _u, _w in (("km/h", "kilometres per hour"),
                   ("m/s", "metres per second"),
                   ("kmph", "kilometres per hour"),
                   ("mph", "miles per hour")):
        t = re.sub(rf"\b{_u}\b", _w, t)
    # thousands separators are not spoken (western 4,250 and
    # Indian 1,50,000 / 1,00,00,000 grouping alike)
    t = re.sub(r"\b\d{1,3}(?:,\d{2,3})+\b",
               lambda m: m.group(0).replace(",", ""), t)
    # Indian exact-amount notation "999/-" is just 999,
    # never "999 or" (crazy123).
    t = re.sub(r"(\d)\s*/-", r"\1", t)
    # currency / percent / ranges / fractions / decimals / time
    t = (t.replace("₹", " rupees ").replace("$", " dollars ")
         .replace("€", " euros ").replace("£", " pounds ")
         .replace("¥", " yen "))
    for _code, _word in (("INR", "rupees"), ("USD", "dollars"),
                         ("EUR", "euros"), ("GBP", "pounds"),
                         ("JPY", "yen"), ("AED", "dirhams")):
        t = re.sub(rf"\b{_code}\s*(?=\d)", _word + " ", t)
    t = re.sub(r"\brs\.?\s*(?=\d)", "rupees ", t, flags=re.I)
    # decimals/versions said with "point", never a bare dot
    t = re.sub(r"(?<=\d)\.(?=\d)", " point ", t)
    # operators/symbols as words, before generic symbol stripping
    for _sym, _word in (("±", " plus or minus "), ("≥", " greater than or equal to "),
                        ("≤", " less than or equal to "),
                        ("≠", " not equal to "), ("∞", " infinity "),
                        ("π", " pi "), ("√", " square root of "),
                        (">=", " greater than or equal to "),
                        ("<=", " less than or equal to "),
                        ("!=", " not equal to "), ("==", " equals "),
                        ("&&", " and "), ("||", " or "),
                        ("→", " to "), ("←", " from "),
                        ("½", " 1 out of 2 "), ("¼", " 1 out of 4 "),
                        ("¾", " 3 out of 4 "), ("⅓", " 1 out of 3 "),
                        ("⅔", " 2 out of 3 "), ("⅛", " 1 out of 8 ")):
        t = t.replace(_sym, _word)
    t = re.sub(r"(\d)\s*\^\s*(\d)", r"\1 to the power \2", t)
    t = re.sub(r"(\d)\s*%\s*(?=\d)", r"\1 mod ", t)
    # a leading minus is part of the number, never dropped
    t = re.sub(r"(?<![\w\d])-\s*(\d)", r"minus \1", t)
    t = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"\1 percent", t)
    t = re.sub(r"\b(\d+)\s*/\s*(\d+)\b", r"\1 out of \2", t)
    # vulgar fractions arrive NFKC-decomposed (1⁄2) from redaction
    t = re.sub(r"(\d)\u2044(\d)", r"\1 out of \2", t)
    t = re.sub(r"\b(\d+)\s*[-–—]\s*(\d+)\b", r"\1 to \2", t)
    # Compact durations: "3h 45m" / "2h" / "30s" / "5m 20s" are
    # time, never "3h 45 metres". A bare "5m" stays metres
    # (abbrev table); only an h- or s-anchored m is minutes.
    t = re.sub(r"\b(\d+)h\s*(\d+)m(?:\s*(\d+)s)?\b",
               lambda m: f"{m.group(1)} hours {m.group(2)} minutes"
               + (f" {m.group(3)} seconds" if m.group(3) else ""), t)
    t = re.sub(r"\b(\d+)m\s*(\d+)s\b",
               r"\1 minutes \2 seconds", t)
    t = re.sub(r"\b(\d+)h\b", r"\1 hours", t)
    t = re.sub(r"\b(\d+)s\b", r"\1 seconds", t)
    # Ratios/scores with a single-digit side ("16:9", "4:3")
    # are "16 to 9", never a comma pause; HH:MM stays a time.
    t = re.sub(r"\b(\d{1,3}):(\d)\b", r"\1 to \2", t)
    t = re.sub(r"\b(\d+):(\d{2})\b", r"\1 \2", t)
    # File names are said with "dot" ("notes dot txt"), the
    # way a human names a file; decimals already said "point"
    # and abbreviations (e.g./mr.) are not file extensions.
    t = re.sub(
        r"\b([\w][\w ]*?)\.("
        r"txt|pdf|docx?|xlsx?|pptx?|csv|json|md|png|jpe?g|gif|"
        r"mp3|mp4|wav|zip|exe|py|js|html?|toml|ya?ml)\b",
        r"\1 dot \2", t, flags=re.I)
    # symbols as a human would say them, never their names
    repl = [("&", " and "), ("+", " plus "), ("=", " equals "),
            ("<", " less than "), (">", " greater than "),
            ("@", " at "), ("/", " or "), ("\\", " "),
            ("#", " "), ("|", " "), ("~", " about "),
            ("^", " "), ("*", " "), ("_", " ")]
    for a, b in repl:
        t = t.replace(a, b)
    t = re.sub(r"[-–—]", " ", t)
    t = re.sub(r"[;:]", ",", t)
    t = re.sub(r"[\[\]{}()<>\"'“”‘’]", " ", t)
    # emoji / pictographs / repeated punctuation
    t = re.sub(r"[\U0001F000-\U0001FAFF☀-➿]", " ", t)
    t = re.sub(r"[\u200d\ufe0f\u20e3©®™•◦▪↑↓✓✗★♥]", " ", t)
    t = re.sub(r"([.!?,])\1+", r"\1", t)
    for pat, r in _ABBREV:
        t = re.sub(pat, r, t, flags=re.I)
    # ALL-CAPS words -> normal case (acronyms TTS can handle stay
    # only when short and known-shape; shouting is never spoken)
    t = re.sub(r"\b[A-Z]{4,}\b", lambda m: m.group(0).lower(), t)
    t = " ".join(t.split()).strip(" ,")
    t = re.sub(r"\s+([,.!?])", r"\1", t)
    if len(t) > max_chars:
        # Truncated speech says so and offers the rest; the
        # offer lives inside the cap, never beyond it.
        offer = " Want the rest?" if max_chars >= 80 else ""
        cut = t[:max_chars - len(offer)]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        if end > min(120, max_chars // 2):
            t = cut[:end + 1]
        elif " " in cut:
            t = cut.rsplit(" ", 1)[0].rstrip(" ,") + "."
        else:
            t = cut
        t = (t + offer)[:max_chars]
    return t


def clean_spoken_text(text: str, *, max_chars: int = 600) -> str:
    return verbalize_for_speech(text, max_chars=max_chars)


def normalize_pcm(samples, volume: float = 1.0):
    """Float samples -> int16 PCM, peak-normalised, volume applied,
    never clipping. Silence stays silence."""
    import numpy as np
    try:
        x = np.asarray(samples, dtype=np.float32).reshape(-1)
    except (TypeError, ValueError):
        return b""
    if x.size == 0:
        return b""
    x = x[:16000 * 35]  # bounded synthesis, matches STT cap
    x = np.nan_to_num(x, nan=0.0, posinf=0.0, neginf=0.0)
    peak = float(np.max(np.abs(x))) or 0.0
    if peak >= 0.02:
        x = x * (0.89 / peak)
    # Corrupt type (bool/str) mutes; non-finite keeps legacy
    # fallback. True must never become full volume.
    if isinstance(volume, bool) or not isinstance(
            volume, (int, float)):
        vol = 0.0
    else:
        # Non-finite volume mutes; it never defaults to full.
        vol = _finite_clamp(volume, 0.0, 1.0, 0.0)
    return (np.clip(x * vol, -1.0, 1.0) * 32767).astype(np.int16).tobytes()


def resample_pcm16(audio: bytes, src_rate: int, dst_rate: int = 16000) -> bytes:
    """Anti-aliased resample int16 PCM. Kokoro emits 24kHz; the
    loop, STT and speaker are 16kHz - playing 24k at 16k was the
    heavy slow voice Shreesh heard. Linear interpolation aliased
    >8kHz energy back into band (10kHz tone -> 6kHz at 62% RMS,
    harsh sibilants); FFT resampling removes it while preserving
    pitch and duration."""
    for rate in (src_rate, dst_rate):
        if isinstance(rate, bool) or not isinstance(rate, int) \
                or not 4000 <= rate <= 192000:
            raise ValueError(f"invalid sample rate: {rate!r}")
    if not isinstance(audio, (bytes, bytearray, memoryview)) \
            or not audio:
        return b""
    if src_rate == dst_rate:
        return _audio_bytes(audio, cap=MAX_AUDIO_BYTES * 12)
    import numpy as np
    audio = _audio_bytes(audio, cap=192000 * 2 * 35)
    if not audio:
        return b""
    x = np.frombuffer(audio, dtype=np.int16).astype(np.float64)
    n = max(1, int(round(len(x) * dst_rate / src_rate)))
    if len(x) < 8:
        idx = np.linspace(0, len(x) - 1, n)
        y = np.interp(idx, np.arange(len(x)), x)
        return np.clip(y, -32768, 32767).astype(np.int16).tobytes()
    spectrum = np.fft.rfft(x)
    keep = min(len(spectrum), n // 2 + 1)
    out = np.zeros(n // 2 + 1, dtype=complex)
    out[:keep] = spectrum[:keep]
    if n % 2 == 0 and keep == n // 2 + 1:
        out[-1] = out[-1].real
    y = np.fft.irfft(out, n=n) * (n / len(x))
    return np.clip(y, -32768, 32767).astype(np.int16).tobytes()


class KokoroTTS:
    """kokoro-onnx 0.6.1 file loader: Kokoro(model, voices).
    Normal clear defaults, atomic pairing, 16kHz output."""

    VOICES = dict(DEFAULT_VOICE)
    OUTPUT_RATE = 16000

    def __init__(self, language: str = "en",
                 model_path: Optional[str] = None,
                 voices_path: Optional[str] = None, *,
                 engine=None, voice: str = "",
                 speed: float = 0.95, volume: float = 1.0) -> None:
        self.language = language if isinstance(language, str) and language else "en"
        self.model_path = model_path if isinstance(model_path, str) else None
        self.voices_path = voices_path if isinstance(voices_path, str) else None
        self._engine = engine
        self.voice = voice if isinstance(voice, str) else ""
        self.speed = _finite_clamp(
            speed if _strict_number(speed) else 0.95, 0.5, 2.0, 0.95)
        self.volume = _finite_clamp(volume, 0.0, 1.0, 0.0)
        # One engine, one synthesis at a time: preview and
        # pipeline speech share this object, and concurrent
        # engine.create calls (plus preview settings) must
        # never interleave.
        self._synth_lock = threading.RLock()

    def resolved(self, text: str = "", voice=None) -> dict:
        return resolve_voice(
            self.language,
            self.voice if voice is None else voice, text)

    def settings_view(self) -> dict:
        r = self.resolved()
        selected = self.voice.strip().lower() \
            if isinstance(self.voice, str) else ""
        return {"voice": r["id"], "lang": r["lang"],
                # Only a catalog id is a setting; anything else
                # is corrupt state and is never echoed back.
                "selected": selected if selected in VOICE_BY_ID else "",
                "speed": _finite_clamp(self.speed, 0.5, 2.0, 0.95),
                "volume": _finite_clamp(self.volume, 0.0, 1.0, 0.0),
                "catalog": [dict(v) for v in VOICE_CATALOG]}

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
        with self._synth_lock:
            return self._synthesize_locked(text)

    def synthesize_preview(self, text: str, *, voice: str = "",
                           speed: float = 0.95,
                           volume: float = 1.0):
        """Preview synthesis without mutating live settings.

        The panel preview used to assign voice/speed/volume on
        this shared object, synthesize, then restore: a
        concurrent preview (or pipeline sentence) could read
        the preview's settings, and the restore could clobber
        the other preview's.  Here the requested settings are
        parameters under the same synth lock, so live
        voice/speed/volume are never touched.  Returns
        (audio, resolved)."""
        with self._synth_lock:
            resolved = self.resolved(text, voice=voice)
            audio = self._synthesize_locked(
                text, voice=voice, speed=speed, volume=volume)
            return audio, resolved

    def _synthesize_locked(self, text: str, *, voice=None,
                           speed=None, volume=None) -> bytes:
        spoken = clean_spoken_text(text)
        if not spoken:
            return b""
        r = self.resolved(spoken, voice=voice)
        engine = self._load()
        # Only omit speed when the engine truly lacks it; catching
        # TypeError from create() masked phonemizer bugs and
        # re-synthesized (double latency, wrong error).
        import inspect
        try:
            params = inspect.signature(engine.create).parameters
            accepts_speed = "speed" in params or any(
                p.kind == inspect.Parameter.VAR_KEYWORD
                for p in params.values())
        except (TypeError, ValueError):
            accepts_speed = True
        if accepts_speed:
            # Clamp at use, not only at construction: mutated
            # speed (NaN/huge/string/bool) must never reach the
            # engine raw.
            samples, rate = engine.create(
                spoken, voice=r["id"],
                speed=_finite_clamp(
                    self.speed if speed is None else speed,
                    0.5, 2.0, 0.95),
                lang=r["lang"])
        else:
            samples, rate = engine.create(
                spoken, voice=r["id"], lang=r["lang"])
        # Unknown/corrupt rate: no audio is honest, garbled or
        # 16000x-blown-up audio claiming success is not.
        rate_num = _strict_number(rate)
        if rate_num is None or rate_num != int(rate_num) \
                or not 4000 <= rate_num <= 192000:
            return b""
        rate = int(rate_num)
        pcm = normalize_pcm(
            samples, _finite_clamp(
                self.volume if volume is None else volume,
                0.0, 1.0, 0.0))
        if not pcm:
            return b""
        return resample_pcm16(pcm, rate, self.OUTPUT_RATE)


def sentence_chunks(text: str) -> Iterable[str]:
    import re
    if not isinstance(text, str):
        return []
    text = text[:20000]
    # Protect abbreviations from splitting ("Mr. Sharma" was two
    # TTS chunks); Devanagari danda ends Hindi sentences.
    protected = re.sub(
        r"\b(Mr|Mrs|Ms|Dr|St|vs|approx|e\.g|i\.e)\.\s+",
        lambda m: m.group(0).replace(". ", ".\x00"), text.strip(),
        flags=re.I)
    parts = re.split(r"(?<=[.!?।])\s+", protected)
    return [p.replace("\x00", " ").strip()
            for p in parts if p.strip()][:100]


def resolve_whisper_binary(models_dir) -> Optional[str]:
    """Downloaded whisper-cli first, then PATH. None if absent.

    The binary ships via the consent download manifest
    (whisper_cpp_binary, pinned sha256) into
    models/whisper.cpp/Release/whisper-cli.exe on Windows;
    a system whisper-cli on PATH is the fallback."""
    if not isinstance(models_dir, (str, Path)):
        return shutil.which("whisper-cli") or \
            shutil.which("whisper-cli.exe")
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
    try:
        models_dir = Path(models_dir)
    except (TypeError, ValueError) as exc:
        raise ValueError("models_dir must be a path") from exc
    specs = specs if isinstance(specs, dict) else detect_specs()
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
    _raw_settings = getattr(profile, "settings", {})
    _settings = dict(_raw_settings) if isinstance(
        _raw_settings, dict) else {}

    def _setting_float(key, default, lo, hi):
        # Corrupt persisted setting must not crash autostart or
        # report NaN/inf/unclamped values the TTS would not use.
        return _finite_clamp(_settings.get(key, default),
                             lo, hi, default)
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
        "tts": KokoroTTS(
            getattr(profile, "language", "en"),
            str(files["tts_model"]), str(files["tts_voices"]),
            voice=(_settings.get("voice.voice") if isinstance(_settings.get("voice.voice"), str) else ""),
            speed=_setting_float("voice.speed", 0.95, 0.5, 2.0),
            volume=_setting_float("voice.volume", 1.0, 0.0, 1.0))
        if files["tts_model"].is_file()
        and files["tts_voices"].is_file() else None,
    }
    components["turn"] = turn
    return {"components": components, "files": status,
            "pins": dict(PINS), "stt_binary": binary,
            "stt_tier": active["tier"],
            "stt_tier_wanted": chosen["tier"],
            "stt_tier_reason": chosen.get("reason", ""),
            "stt_threads": stt_threads(specs), "specs": dict(specs),
            "tts_settings": (components["tts"].settings_view()
                             if components.get("tts") else
                             {"voice": resolve_voice(
                                 getattr(profile, "language", "en"),
                                 str(_settings.get("voice.voice", "") or ""))["id"],
                              "selected": (_settings.get("voice.voice").strip().lower() if isinstance(_settings.get("voice.voice"), str) and _settings.get("voice.voice").strip().lower() in VOICE_BY_ID else ""),
                              "speed": _setting_float("voice.speed", 0.95, 0.5, 2.0),
                              "volume": _setting_float("voice.volume", 1.0, 0.0, 1.0),
                              "catalog": [dict(v) for v in VOICE_CATALOG]}),
            "ready": all(v for k, v in components.items() if k != "turn") and bool(binary)}
