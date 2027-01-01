"""TinyASR STT adapter (Telegram dkaraush/tinyasr, Apache-2.0).

Adopted 2027-01-01, and since the owner's same-day decision
the only STT engine: no fallback engine is shipped, so a
missing shim/pack is an honest visible failure, never a swap.
Evidence and the comparison that led here live in
docs/tinyasr-20270101.md. Packs are separate per language
family (en-ru-uk,
hi-mr-ur; no single en+hi+mr pack), exactly one language per
recognition, so Hinglish routes to the hi pack (Devanagari
output, English loanwords kept) and pure English to the en pack.

The native library is a Rust staticlib with a C API and no
prebuilt Windows binary, so JARVIS talks to a small persistent
shim executable (native/tinyasr-shim/tinyasr_shim.c, built by
the installer/CI against the pinned upstream commit) over
JSON lines: one request {"lang", "wav"} per utterance, one
response {"text"} or {"error"}. Packs stay loaded in the shim;
a crash/timeout kills it and the next utterance restarts it.
Nothing downloads here; missing shim/packs raise
VoiceDependencyError with the exact fix. Voice stays off/last:
this adapter only runs when the voice pipeline is enabled.
"""
from __future__ import annotations

import gzip
import json
import os
import shutil
import subprocess
import tempfile
import threading
import wave
from pathlib import Path
from typing import Optional

from friday.voice.interfaces import (
    MAX_AUDIO_BYTES, VoiceDependencyError, _audio_bytes,
    clean_transcript, is_silence, redact_bounded, stt_threads)

# Pinned upstream: dkaraush/tinyasr commit 82df8aaa (2027-01-01),
# Apache-2.0 (relicensed from GPL-3.0-or-later 2026-12-29; build
# from GitHub, the crates.io package may still say GPL).
# Pack sha256/size pins live in the onboarding manifest.
TINYASR_PIN = "dkaraush/tinyasr 82df8aaa (Apache-2.0)"
PACKS = {
    "en": "en-ru-uk.tzf",
    "hi": "hi-mr-ur.tzf",
    "mr": "hi-mr-ur.tzf",
}
_PACK_FILES = sorted(set(PACKS.values()))
_MAX_PACK_BYTES = 256 * 1024 * 1024


def tinyasr_language(language: str = "en") -> str:
    """Profile language -> the one TinyASR code to recognize in.

    Hinglish is code-switching and TinyASR takes exactly one
    language: the hi pack hears Hindi grammar with English
    loanwords (Chrome/Yellow/volume kept in VM bench), while
    the en pack mangles Hindi words into English-shaped noise.
    Marathi keeps its own code in the same hi-mr-ur pack."""
    lang = (language if isinstance(language, str) and language
            else "en").strip().lower().replace("_", "-")
    if lang in ("hinglish", "hi-en", "en-hi", "auto"):
        return "hi"
    if lang.startswith("hi") or lang == "hindi":
        return "hi"
    if lang.startswith("mr") or lang == "marathi":
        return "mr"
    return "en"


def legacy_stt_engine_notice(setting="") -> str:
    """Visible refusal for a non-TinyASR engine choice.

    TinyASR is the only engine, so any other saved/env value
    (the old auto/other-engine choices, or corrupt data) must
    never silently swap: callers surface this notice and keep
    STT off until the setting names tinyasr. Empty means no
    choice was recorded, which is fine. The value itself is
    never echoed (it is caller data)."""
    if setting is None or setting == "":
        return ""
    if isinstance(setting, str) \
            and setting.strip().lower() == "tinyasr":
        return ""
    return ("Saved voice.stt_engine choice is no longer "
            "available: TinyASR is the only speech recognition "
            "engine and no fallback will be used. Set "
            "voice.stt_engine to 'tinyasr' to enable speech "
            "recognition.")


def resolve_tinyasr_shim(models_dir) -> Optional[str]:
    """Downloaded/built shim first, then PATH. None if absent."""
    if isinstance(models_dir, (str, Path)):
        models_dir = Path(models_dir)
        for cand in (models_dir / "tinyasr" / "tinyasr-shim.exe",
                     models_dir / "tinyasr" / "tinyasr-shim",
                     models_dir / "tinyasr-shim.exe",
                     models_dir / "tinyasr-shim"):
            if cand.is_file():
                return str(cand)
    return shutil.which("tinyasr-shim") or \
        shutil.which("tinyasr-shim.exe")


def ensure_pack(models_dir, filename: str) -> Optional[Path]:
    """Unpacked pack path, decompressing the consent-downloaded
    .tzf.gz once (atomic rename, size-capped). None if neither
    form is installed; a corrupt .gz is removed so onboarding
    can re-download instead of wedging every utterance."""
    models_dir = Path(models_dir)
    pack = models_dir / filename
    if pack.is_file() and 0 < pack.stat().st_size <= _MAX_PACK_BYTES:
        return pack
    gz = models_dir / (filename + ".gz")
    if not gz.is_file():
        return None
    tmp = models_dir / (filename + ".tmp")
    try:
        total = 0
        with gzip.open(gz, "rb") as src, tmp.open("wb") as dst:
            while True:
                chunk = src.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > _MAX_PACK_BYTES:
                    raise ValueError("pack over size cap")
                dst.write(chunk)
        if total == 0:
            raise ValueError("empty pack")
        os.replace(tmp, pack)
        return pack
    except (OSError, ValueError, EOFError):
        for path in (tmp, gz):
            try:
                path.unlink()
            except OSError:
                pass
        return None


def tinyasr_status(models_dir) -> dict:
    """Installed/missing per piece, for panel/onboarding truth."""
    models_dir = Path(models_dir)
    status = {"shim": "installed" if resolve_tinyasr_shim(models_dir)
              else "missing",
              "vad": "installed"
              if (models_dir / "silero_vad.onnx").is_file()
              else "missing"}
    for filename in _PACK_FILES:
        ok = (models_dir / filename).is_file() or \
            (models_dir / (filename + ".gz")).is_file()
        status[filename] = "installed" if ok else "missing"
    status["ready"] = all(v == "installed" for v in status.values())
    return status


class TinyAsrSTT:
    """Persistent-shim TinyASR transcribe() contract:
    16kHz mono int16 PCM in, cleaned text out,
    silence never reaches the decoder, partials never execute."""

    def __init__(self, models_dir, shim: Optional[str] = None, *,
                 runner=None, threads: Optional[int] = None,
                 timeout: float = 60.0) -> None:
        self.models_dir = Path(models_dir)
        self.shim = shim if isinstance(shim, str) and shim else \
            resolve_tinyasr_shim(self.models_dir)
        self._runner = runner
        self.threads = threads if isinstance(threads, int) \
            and not isinstance(threads, bool) \
            and 1 <= threads <= 16 else stt_threads()
        self.timeout = timeout if isinstance(timeout, (int, float)) \
            and not isinstance(timeout, bool) \
            and 1 <= timeout <= 600 else 60.0
        self._proc = None
        self._lock = threading.Lock()

    def command(self) -> list:
        if not self.shim:
            raise VoiceDependencyError(
                "tinyasr shim not installed; build "
                "native/tinyasr-shim in voice setup")
        cmd = [self.shim, "--vad",
               str(self.models_dir / "silero_vad.onnx"),
               "--threads", str(self.threads)]
        for lang in ("en", "hi"):
            pack = ensure_pack(self.models_dir, PACKS[lang])
            if pack is None:
                raise VoiceDependencyError(
                    f"tinyasr pack {PACKS[lang]} not downloaded; "
                    "run onboarding voice setup")
            cmd += ["--pack", f"{lang}={pack}"]
        return cmd

    def _start(self):
        self._proc = subprocess.Popen(
            self.command(), stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace")
        return self._proc

    def _kill(self):
        proc, self._proc = self._proc, None
        if proc is not None:
            try:
                proc.kill()
            except OSError:
                pass

    def close(self):
        with self._lock:
            self._kill()

    def _request(self, lang: str, wav_path: str) -> str:
        """One JSON-lines round trip; any failure kills the shim
        so a wedged process never poisons the next utterance."""
        proc = self._proc or self._start()
        try:
            proc.stdin.write(json.dumps(
                {"lang": lang, "wav": wav_path}) + "\n")
            proc.stdin.flush()
        except (OSError, ValueError) as exc:
            self._kill()
            raise VoiceDependencyError(
                "tinyasr shim died; transcript unknown") from exc
        box = {}

        def _read():
            try:
                box["line"] = proc.stdout.readline()
            except (OSError, ValueError):
                box["line"] = ""

        reader = threading.Thread(target=_read, daemon=True)
        reader.start()
        reader.join(self.timeout)
        if reader.is_alive():
            self._kill()
            raise VoiceDependencyError(
                "tinyasr timed out; transcript unknown")
        line = box.get("line") or ""
        if not line.strip():
            self._kill()
            raise VoiceDependencyError(
                "tinyasr shim produced no transcript")
        try:
            reply = json.loads(line)
        except ValueError as exc:
            self._kill()
            raise VoiceDependencyError(
                "tinyasr shim returned non-JSON transcript") from exc
        if not isinstance(reply, dict):
            self._kill()
            raise VoiceDependencyError(
                "tinyasr shim returned malformed transcript")
        if reply.get("error"):
            raise VoiceDependencyError(
                "tinyasr failed: "
                + redact_bounded(str(reply["error"])))
        text = reply.get("text")
        if not isinstance(text, str):
            self._kill()
            raise VoiceDependencyError(
                "tinyasr shim returned non-text transcript")
        return text

    def transcribe(self, audio: bytes, *,
                   language: str = "en") -> str:
        if not isinstance(audio, (bytes, bytearray, memoryview)):
            raise VoiceDependencyError("STT audio must be PCM bytes")
        audio = _audio_bytes(audio)
        if len(audio) > MAX_AUDIO_BYTES:
            raise VoiceDependencyError(
                "utterance too long for STT (over 35s); refused, "
                "not truncated into a partial command")
        if is_silence(audio):
            return ""   # never decode silence
        lang = tinyasr_language(language)
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = str(Path(tmp) / "utterance.wav")
            with wave.open(wav_path, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(audio)
            if self._runner is not None:
                out = self._runner(
                    {"lang": lang, "wav": wav_path})
                if not isinstance(out, str):
                    raise VoiceDependencyError(
                        "STT runner returned non-text transcript")
                return clean_transcript(out, audio)
            with self._lock:
                raw = self._request(lang, wav_path)
            return clean_transcript(raw, audio)
