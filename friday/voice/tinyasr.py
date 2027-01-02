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
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import threading
import wave
import zlib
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


def _usable_file(path) -> bool:
    """Regular non-empty file. A zero-byte model/shim/pack
    is a truncated write or placeholder, never installed:
    status used to call it ready and voice autostart then
    opened the mic against an engine that could not load
    (prod22-a)."""
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def _usable_shim(path) -> bool:
    if not _usable_file(path):
        return False
    # POSIX: a non-executable shim cannot start, so it is
    # missing, not installed. Windows has no exec bit.
    return os.name == "nt" or os.access(path, os.X_OK)


def resolve_tinyasr_shim(models_dir) -> Optional[str]:
    """Downloaded/built shim first, then PATH. None if absent
    or unusable (empty / non-executable / wrong type)."""
    if isinstance(models_dir, (str, Path)):
        models_dir = Path(models_dir)
        for cand in (models_dir / "tinyasr" / "tinyasr-shim.exe",
                     models_dir / "tinyasr" / "tinyasr-shim",
                     models_dir / "tinyasr-shim.exe",
                     models_dir / "tinyasr-shim"):
            if _usable_shim(cand):
                return str(cand)
    for name in ("tinyasr-shim", "tinyasr-shim.exe"):
        found = shutil.which(name)
        if found and _usable_shim(Path(found)):
            return found
    return None


def _pack_pins() -> dict:
    """{gz filename: (exact_bytes, sha256)} from the pinned
    onboarding manifest; {} if it cannot be read (the gzip
    CRC and size cap still apply)."""
    try:
        from friday.onboarding.models import MANIFEST
        return {spec.filename: (spec.exact_bytes, spec.sha256)
                for spec in MANIFEST
                if spec.role == "stt_pack"
                and spec.exact_bytes and spec.sha256}
    except (ImportError, AttributeError, TypeError,
            ValueError):
        return {}


def _sha256_file(path) -> Optional[str]:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as fh:
            while True:
                chunk = fh.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
    except OSError:
        return None
    return digest.hexdigest()


def _valid_unpacked(pack) -> bool:
    try:
        return pack.is_file() \
            and 0 < pack.stat().st_size <= _MAX_PACK_BYTES
    except OSError:
        return False


def _unlink_quiet(path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def _discard_corrupt_gz(gz, pack) -> None:
    """Remove a gz proven corrupt/wrong, and quarantine any
    unpacked pack beside it: that unpacked copy may have
    been extracted from the corrupt gz, so serving it on
    the next call would silently undo the refusal. The
    unpacked bytes are preserved aside, never deleted."""
    _unlink_quiet(gz)
    if pack.is_file():
        try:
            from friday.atomic_io import quarantine_move
            quarantine_move(pack)
        except (OSError, ValueError):
            # Refusal stands either way; the unpacked copy
            # is re-judged against the next downloaded .gz.
            return


def ensure_pack(models_dir, filename: str) -> Optional[Path]:
    """Unpacked pack path, decompressing the consent-downloaded
    .tzf.gz (atomic rename, size-capped). None if neither form
    is usable.

    The .gz, when present, is the source of truth (prod22-a):
    a corrupt/swapped unpacked pack beside a good .gz used
    to shadow it forever, and a wrong-hash or swapped-pack
    .gz decoded silently in the wrong language. A .gz whose
    size matches its manifest pin must match the pinned
    sha256; a .gz whose size matches a *different* pack's
    pin is that pack misplaced; either failure removes the
    .gz (onboarding re-downloads) and quarantines the
    unpacked copy. A destination-side failure (pack path is
    a folder, read-only models dir) never deletes the good
    .gz -- it used to, destroying the only copy; neither
    does a .gz that merely cannot be read right now (AV
    lock, run71), which is unproven, not proven corrupt."""
    models_dir = Path(models_dir)
    pack = models_dir / filename
    gz = models_dir / (filename + ".gz")
    if not gz.is_file():
        # No usable .gz (absent, or a folder/FIFO restored
        # over it): an unpacked pack still serves.
        return pack if _valid_unpacked(pack) else None
    pins = _pack_pins()
    own_pin = pins.get(filename + ".gz")
    try:
        gz_size = gz.stat().st_size
    except OSError:
        return pack if _valid_unpacked(pack) else None
    if own_pin and gz_size == own_pin[0]:
        digest = _sha256_file(gz)
        if digest is None:
            # Unreadable is not proven corrupt: keep the
            # .gz for the next attempt, serve only an
            # already-unpacked pack meanwhile.
            return pack if _valid_unpacked(pack) else None
        if digest != own_pin[1].lower():
            _discard_corrupt_gz(gz, pack)
            return None
    elif any(size == gz_size for name, (size, _sha)
             in pins.items() if name != filename + ".gz"):
        _discard_corrupt_gz(gz, pack)
        return None
    # Decompress to a unique temp: a fixed .tmp name made
    # concurrent ensures (panel + daemon) replace each
    # other's half-written pack, and a folder restored over
    # the .tmp name deleted the good .gz as "corrupt".
    try:
        fd, tmp_name = tempfile.mkstemp(
            dir=models_dir, prefix=filename + ".",
            suffix=".tmp")
    except OSError:
        return pack if _valid_unpacked(pack) else None
    tmp = Path(tmp_name)
    try:
        total = 0
        try:
            with os.fdopen(fd, "wb") as dst, \
                    gzip.open(gz, "rb") as src:
                while True:
                    chunk = src.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > _MAX_PACK_BYTES:
                        raise ValueError("pack over size cap")
                    dst.write(chunk)
        except (ValueError, EOFError, zlib.error,
                gzip.BadGzipFile):
            # Proven corrupt (bad magic/CRC, truncated,
            # over cap): remove so onboarding re-downloads.
            _discard_corrupt_gz(gz, pack)
            return None
        except OSError:
            # Read/write failure mid-decompress: the .gz is
            # not proven corrupt (disk full, permission), so
            # it stays for the next attempt.
            return pack if _valid_unpacked(pack) else None
        if total == 0:
            _discard_corrupt_gz(gz, pack)
            return None
        if _valid_unpacked(pack) \
                and _sha256_file(pack) == _sha256_file(tmp):
            return pack  # already the verified pack
        try:
            os.replace(tmp, pack)
        except OSError:
            # Verified pack cannot land (folder in the way,
            # read-only dir): keep the .gz, refuse visibly
            # rather than serve the differing unpacked copy.
            return None
        return pack
    finally:
        _unlink_quiet(tmp)


def _pack_installed(models_dir, filename: str,
                    pins: dict) -> bool:
    pack = models_dir / filename
    gz = models_dir / (filename + ".gz")
    # A folder/FIFO over the pack path blocks the verified
    # .gz from landing; that is missing, not installed.
    if os.path.lexists(pack) and not pack.is_file():
        return False
    if gz.is_file():
        # The .gz is the source of truth (ensure_pack): a
        # non-gzip .gz beside a valid unpacked pack is not
        # "installed", because ensure_pack will discard/
        # quarantine both at start (run71).
        try:
            if gz.stat().st_size in {
                    size for name, (size, _sha)
                    in pins.items()
                    if name != filename + ".gz"}:
                return False  # the other pack, misplaced
            with gz.open("rb") as fh:
                if fh.read(2) != b"\x1f\x8b":  # gzip magic
                    return False
        except OSError:
            return _valid_unpacked(pack)
        return True
    return _valid_unpacked(pack)


def tinyasr_status(models_dir) -> dict:
    """Installed/missing per piece, for panel/onboarding truth.
    Cheap checks only (non-empty, gzip magic, misplaced-pack
    size); ensure_pack proves the pinned hash at start."""
    models_dir = Path(models_dir)
    pins = _pack_pins()
    status = {"shim": "installed" if resolve_tinyasr_shim(models_dir)
              else "missing",
              "vad": "installed"
              if _usable_file(models_dir / "silero_vad.onnx")
              else "missing"}
    for filename in _PACK_FILES:
        status[filename] = "installed" \
            if _pack_installed(models_dir, filename, pins) \
            else "missing"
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
        self._stderr_tail: list = []
        self._lock = threading.Lock()

    def command(self) -> list:
        if not self.shim:
            raise VoiceDependencyError(
                "tinyasr shim not installed; build "
                "native/tinyasr-shim in voice setup")
        if not _usable_file(
                self.models_dir / "silero_vad.onnx"):
            raise VoiceDependencyError(
                "tinyasr VAD silero_vad.onnx not downloaded; "
                "run onboarding voice setup")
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
        try:
            self._proc = subprocess.Popen(
                self.command(), stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace")
        except VoiceDependencyError:
            raise
        except (OSError, ValueError) as exc:
            # Shim deleted / made non-executable / wrong
            # architecture after resolve: a visible voice
            # dependency failure, never a raw PermissionError
            # escaping transcribe() (prod22-a).
            self._proc = None
            raise VoiceDependencyError(
                "tinyasr shim could not start "
                f"({type(exc).__name__}); rebuild "
                "native/tinyasr-shim in voice setup") from exc
        # Drain stderr continuously (run71): it was a PIPE
        # nobody read, so a shim logging past the pipe
        # buffer blocked mid-write and every request timed
        # out behind a healthy process. Keep only a bounded
        # tail for diagnostics; the drainer is a daemon and
        # ends at EOF when the shim dies.
        self._stderr_tail = []
        tail = self._stderr_tail

        def _drain(stream=self._proc.stderr):
            try:
                while True:
                    chunk = stream.read(4096)
                    if not chunk:
                        return
                    tail.append(chunk)
                    del tail[:-8]  # bounded ~32k chars
            except (OSError, ValueError):
                return

        threading.Thread(
            target=_drain, daemon=True,
            name="jarvis-tinyasr-stderr").start()
        return self._proc

    def _kill(self):
        proc, self._proc = self._proc, None
        if proc is not None:
            try:
                proc.kill()
            except OSError:
                pass
            # Reap it (run71): kill without wait left a
            # zombie/handle per wedged shim, accumulating
            # across a long-running voice session. Bounded:
            # a process that will not die must not hang the
            # caller holding the transcribe lock.
            wait = getattr(proc, "wait", None)
            if callable(wait):
                try:
                    wait(timeout=2.0)
                except Exception:  # noqa: BLE001 - bounded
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
        # Slice before copying (run71): the whole buffer was
        # duplicated just to measure it against the cap.
        audio = _audio_bytes(audio, cap=MAX_AUDIO_BYTES + 2)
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
