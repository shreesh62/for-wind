"""Voice model download-onboarding (slice 7).

One voice path (plan v3): LiveKit hey_jarvis wake, Silero VAD,
whisper.cpp v1.9.6 STT auto-tier by specs (small-q5_1 /
large-v3-turbo-q5_0 quantized pinned-hash tiers; full
large-v3-turbo explicit quality only, 50-58s/utterance on the
Ryzen 7520U CPU), Kokoro-onnx 0.6.1 TTS. Models download once, only with
explicit user consent in onboarding, into the profile/shared Models
folder. Downloads are resumable, disk-space checked, size capped,
and checksum-verified when a verified hash is pinned.

Honesty rule: hashes we could not verify against the upstream
release in this environment are marked hash_verified=False and the
downloader refuses them unless the caller explicitly passes
allow_unverified=True (onboarding shows that warning). No invented
hashes, ever.
"""
from __future__ import annotations

import hashlib
import shutil
import zipfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable, Dict, List, Optional

_CHUNK = 256 * 1024


@dataclass(frozen=True)
class ModelSpec:
    id: str
    role: str                  # wake|vad|stt|tts
    filename: str
    url: str
    licence: str
    approx_bytes: int
    sha256: Optional[str] = None
    hash_verified: bool = False
    pinned: bool = False
    source: str = ""
    note: str = ""
    extract_to: str = ""       # zip archives: subdir under models/
    required_member: str = ""  # file that must exist after extract
    tier: str = ""             # STT tier name (auto-pick by specs)

    def to_dict(self) -> dict:
        return {"id": self.id, "role": self.role,
                "filename": self.filename, "url": self.url,
                "licence": self.licence,
                "approx_bytes": self.approx_bytes,
                "sha256": self.sha256,
                "hash_verified": self.hash_verified,
                "pinned": self.pinned, "source": self.source,
                "note": self.note, "extract_to": self.extract_to,
                "required_member": self.required_member,
                "tier": self.tier}


# Licence check (2026-12-20 research + slice 2): LiveKit WakeWord
# Apache-2.0 (repo LICENSE badge; hey_jarvis.onnx in releases, ~7MB);
# Silero VAD MIT (code+weights); faster-whisper MIT, Whisper weights
# MIT; Kokoro-82M Apache-2.0 code+weights. URLs below are the
# documented upstream locations; release-asset hashes were NOT
# verifiable offline in the build VM, so they stay unverified until
# pinned from a real download on the PC (see docs).
MANIFEST: List[ModelSpec] = [
    ModelSpec(
        id="hey_jarvis", role="wake", filename="hey_jarvis.onnx",
        url="https://github.com/livekit/livekit-wakeword/releases/"
            "latest/download/hey_jarvis.onnx",
        licence="Apache-2.0", approx_bytes=7_000_000,
        source="github.com/livekit/livekit-wakeword",
        note="LiveKit WakeWord 2.1.2 dict API; pin versioned "
             "release + hash after first PC download"),
    ModelSpec(
        id="silero_vad", role="vad", filename="silero_vad.onnx",
        url="https://github.com/snakers4/silero-vad/raw/master/"
            "src/silero_vad/data/silero_vad.onnx",
        licence="MIT", approx_bytes=2_300_000,
        source="github.com/snakers4/silero-vad",
        note="Silero v6.3 ONNX; pin tag/commit + hash after "
             "first PC download"),
    ModelSpec(
        id="whisper_cpp_base_q5_1", role="stt",
        filename="ggml-base-q5_1.bin",
        url="https://huggingface.co/ggerganov/whisper.cpp/resolve/"
            "main/ggml-base-q5_1.bin",
        licence="MIT", approx_bytes=59_707_625,
        sha256="422f1ae452ade6f30a004d7e5c6a43195e4433bc370bf23fac9cc591f01a8898",
        hash_verified=True, pinned=True, tier="base-q5_1",
        source="huggingface.co/ggerganov/whisper.cpp",
        note="fastest CPU tier auto-picked <=8 logical CPUs; "
             "sha256 verified by VM download+hash 2026-12-20"),
    ModelSpec(
        id="whisper_cpp_small_q5_1", role="stt",
        filename="ggml-small-q5_1.bin",
        url="https://huggingface.co/ggerganov/whisper.cpp/resolve/"
            "main/ggml-small-q5_1.bin",
        licence="MIT", approx_bytes=190_085_487,
        sha256="ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb",
        hash_verified=True, pinned=True, tier="small-q5_1",
        source="huggingface.co/ggerganov/whisper.cpp",
        note="fast CPU tier auto-picked <=8 logical CPUs; sha256 "
             "verified by VM download+hash 2026-12-20"),
    ModelSpec(
        id="whisper_cpp_large_v3_turbo_q5_0", role="stt",
        filename="ggml-large-v3-turbo-q5_0.bin",
        url="https://huggingface.co/ggerganov/whisper.cpp/resolve/"
            "main/ggml-large-v3-turbo-q5_0.bin",
        licence="MIT", approx_bytes=574_041_195,
        sha256="394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2",
        hash_verified=True, pinned=True, tier="large-v3-turbo-q5_0",
        source="huggingface.co/ggerganov/whisper.cpp",
        note="balanced quantized tier for bigger CPUs; sha256 "
             "verified by VM download+hash 2026-12-20"),
    ModelSpec(
        id="whisper_cpp_large_v3_turbo", role="stt",
        filename="ggml-large-v3-turbo.bin",
        url="https://huggingface.co/ggerganov/whisper.cpp/resolve/"
            "main/ggml-large-v3-turbo.bin",
        licence="MIT", approx_bytes=1_600_000_000,
        tier="large-v3-turbo",
        source="huggingface.co/ggerganov/whisper.cpp",
        note="full quality, explicit choice only: 50-58s per "
             "utterance on Ryzen 7520U CPU; never auto-downloaded"),
    ModelSpec(
        id="whisper_cpp_binary", role="stt_binary",
        filename="whisper-bin-x64.zip",
        url="https://github.com/ggml-org/whisper.cpp/releases/"
            "download/b5907/whisper-bin-x64.zip",
        licence="MIT", approx_bytes=9_168_428,
        sha256="ecca07b277d943e9b9f4712856a144b857271a6b333104e511e1988e80db582b",
        hash_verified=True, pinned=True,
        source="github.com/ggml-org/whisper.cpp release b5907",
        note="whisper.cpp Windows x64 CPU binary (whisper-cli.exe "
             "+ ggml DLLs); official release asset, sha256 from "
             "GitHub release digest, verified 2026-12-20. "
             "Version tags ship no Windows zip; build tag b5907 "
             "is the pinned binary release.",
        extract_to="whisper.cpp",
        required_member="whisper.cpp/Release/whisper-cli.exe"),
    ModelSpec(
        id="kokoro_82m", role="tts", filename="kokoro-v1.0.onnx",
        url="https://github.com/thewh1teagle/kokoro-onnx/releases/"
            "download/model-files-v1.0/kokoro-v1.0.onnx",
        licence="Apache-2.0", approx_bytes=310_000_000,
        source="github.com/thewh1teagle/kokoro-onnx",
        note="kokoro-onnx 0.6.1 file loader"),
    ModelSpec(
        id="kokoro_voices", role="tts", filename="voices-v1.0.bin",
        url="https://github.com/thewh1teagle/kokoro-onnx/releases/"
            "download/model-files-v1.0/voices-v1.0.bin",
        licence="Apache-2.0", approx_bytes=27_000_000,
        source="github.com/thewh1teagle/kokoro-onnx",
        note="af_heart/hf_alpha normal voices + picker"),
    ModelSpec(
        id="smart_turn_v3_2", role="turn",
        filename="smart-turn-v3.2-cpu.onnx",
        url="https://huggingface.co/pipecat-ai/smart-turn-v3/"
            "resolve/f766f81d3cfdf7737ac64aad813d91bbfd56bf93/"
            "smart-turn-v3.2-cpu.onnx",
        licence="BSD-2-Clause", approx_bytes=8_679_182,
        sha256="2bb026316b14a660486a75b1733cd3fbab8c2fd0314dc9af7be49f8cca967e4f",
        hash_verified=True, pinned=True,
        source="huggingface.co/pipecat-ai/smart-turn-v3 rev f766f81",
        note="OPTIONAL Smart Turn v3.2 end-of-turn (Hindi+Marathi, "
             "8MB int8 CPU); consent download by explicit id only, "
             "never in default set; sha256 verified by VM "
             "download+hash 2026-12-20"),
    # Dropped: Piper (GPL), pvporcupine, edge-tts. Chatterbox
    # demoted. No GPL voice path ships.
]


def default_download_specs(specs=None, language: str = "") -> List[ModelSpec]:
    """Consent download set: everything except non-auto STT tiers.

    Downloading all three STT models wastes ~2.3GB and the full
    model is 50s+/utterance on laptop CPUs; only the spec-picked
    quantized tier ships by default. Other tiers stay available
    by explicit model_id."""
    from friday.voice.interfaces import choose_stt_tier
    tier = choose_stt_tier(specs, language=language)["tier"]
    return [m for m in MANIFEST
            if m.role != "turn"
            and (m.role != "stt" or m.tier == tier)]


def manifest_view(specs=None, language: str = "") -> dict:
    defaults = default_download_specs(specs, language=language)
    return {"models": [m.to_dict() for m in MANIFEST],
            "default_model_ids": [m.id for m in defaults],
            "total_approx_bytes": sum(m.approx_bytes
                                      for m in defaults),
            "unverified_hashes": [m.id for m in MANIFEST
                                  if not m.hash_verified]}


class DownloadError(RuntimeError):
    pass


@dataclass
class DownloadResult:
    status: str     # installed|already_present|needs_consent|
    #                 unverified_hash|disk_full|checksum_failed|
    #                 interrupted|error
    detail: str = ""
    path: str = ""
    bytes_downloaded: int = 0


def _default_opener(url: str, headers: Dict[str, str]):
    req = urllib.request.Request(url, headers=headers)
    resp = urllib.request.urlopen(req, timeout=60)  # noqa: S310 https
    return resp.status, dict(resp.headers), resp


class ModelDownloader:
    """opener(url, headers) -> (status, headers, byte-iterator).
    Injected in tests; production is urllib HTTPS with Range resume.
    """

    def __init__(self, models_dir: Path, *,
                 opener: Callable = _default_opener,
                 free_space: Optional[Callable[[Path], int]] = None,
                 max_bytes: int = 2_000_000_000) -> None:
        self.dir = Path(models_dir)
        self.opener = opener
        self.free_space = free_space or (
            lambda p: shutil.disk_usage(
                p if p.exists() else p.parent).free)
        self.max_bytes = max_bytes

    def installed(self, spec: ModelSpec) -> bool:
        if spec.required_member:
            return (self.dir / spec.required_member).is_file()
        return (self.dir / spec.filename).is_file()

    def _extract_archive(self, spec: ModelSpec,
                         archive: Path) -> DownloadResult:
        """Safely extract a pinned zip into models/<extract_to>.

        Rejects traversal, absolute paths, symlinks and zip bombs;
        extracts to a staging dir and only then swaps it in, so a
        bad archive never leaves a half-installed binary."""
        dest_root = self.dir / spec.extract_to
        staging = self.dir / (spec.extract_to + ".staging")
        try:
            with zipfile.ZipFile(archive) as zf:
                infos = zf.infolist()
                total = sum(i.file_size for i in infos)
                if total > self.max_bytes:
                    return DownloadResult(
                        "error", "archive expands past size cap; "
                        "not extracted")
                for info in infos:
                    name = info.filename.replace("\\", "/")
                    parts = PurePosixPath(name).parts
                    if name.startswith("/") or ".." in parts:
                        return DownloadResult(
                            "error", f"unsafe archive member "
                            f"{info.filename!r}; not extracted")
                    mode = (info.external_attr >> 16) & 0o170000
                    if mode == 0o120000:
                        return DownloadResult(
                            "error", "archive contains a symlink; "
                            "not extracted")
                if staging.exists():
                    shutil.rmtree(staging)
                staging.mkdir(parents=True)
                zf.extractall(staging)
        except (zipfile.BadZipFile, OSError) as exc:
            shutil.rmtree(staging, ignore_errors=True)
            return DownloadResult(
                "error", f"archive extract failed: {exc}")
        required = staging / Path(
            spec.required_member).relative_to(spec.extract_to) \
            if spec.required_member else None
        if required is not None and not required.is_file():
            shutil.rmtree(staging, ignore_errors=True)
            return DownloadResult(
                "error", "archive missing required member "
                f"{spec.required_member}; not installed")
        if dest_root.exists():
            shutil.rmtree(dest_root)
        staging.replace(dest_root)
        return DownloadResult(
            "installed", path=str(self.dir / spec.required_member)
            if spec.required_member else str(dest_root))

    def download(self, spec: ModelSpec, *, consent: bool,
                 allow_unverified: bool = False) -> DownloadResult:
        if not consent:
            return DownloadResult(
                "needs_consent",
                "voice models download only after you tap Download "
                "in onboarding; nothing was fetched")
        rel = PurePosixPath(spec.filename)
        if rel.is_absolute() or ".." in rel.parts:
            return DownloadResult("error", "unsafe model filename")
        if not spec.url.startswith("https://"):
            return DownloadResult("error", "model URL must be https")
        if spec.sha256 and not spec.hash_verified:
            return DownloadResult(
                "unverified_hash",
                "manifest hash is not verified; refusing to trust it")
        if not spec.hash_verified and not allow_unverified:
            return DownloadResult(
                "unverified_hash",
                f"{spec.id}: no verified checksum pinned yet; "
                "onboarding must warn and ask before downloading")
        dest = self.dir / spec.filename
        if self.installed(spec) and dest.is_file() \
                and spec.sha256 and spec.hash_verified:
            if self._sha_file(dest) == spec.sha256:
                return DownloadResult("already_present",
                                      path=str(dest))
        if dest.is_file() and spec.extract_to \
                and not self.installed(spec):
            if spec.sha256 and spec.hash_verified \
                    and self._sha_file(dest) != spec.sha256:
                pass  # corrupt archive on disk: re-download below
            else:
                return self._extract_archive(spec, dest)
        if dest.is_file() and not spec.sha256 \
                and not spec.extract_to:
            return DownloadResult("already_present", path=str(dest))
        # disk-space check before any network
        try:
            free = self.free_space(self.dir)
        except OSError as exc:
            return DownloadResult("error", f"disk check failed: {exc}")
        needed = int(spec.approx_bytes * 1.2) + 50_000_000
        if free < needed:
            return DownloadResult(
                "disk_full",
                f"need ~{needed // 1_000_000}MB free, have "
                f"{free // 1_000_000}MB; free space or pick the "
                "smaller STT tier")
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        existing = part.stat().st_size if part.exists() else 0
        headers = {}
        if existing:
            headers["Range"] = f"bytes={existing}-"
        try:
            status, resp_headers, stream = self.opener(spec.url, headers)
        except OSError as exc:
            return DownloadResult(
                "interrupted",
                f"download interrupted ({exc}); partial file kept "
                "for resume", bytes_downloaded=existing)
        mode = "ab" if (existing and status == 206) else "wb"
        if existing and status == 200:
            existing = 0        # server ignored Range: restart safely
        downloaded = existing
        try:
            with part.open(mode) as fh:
                for chunk in stream:
                    if not chunk:
                        continue
                    downloaded += len(chunk)
                    if downloaded > self.max_bytes:
                        return DownloadResult(
                            "error",
                            "download exceeded size cap; aborted, "
                            "partial kept out of the models folder",
                            bytes_downloaded=downloaded)
                    fh.write(chunk)
        except OSError as exc:
            return DownloadResult(
                "interrupted",
                f"download interrupted ({exc}); resume will "
                "continue from the partial file",
                bytes_downloaded=downloaded)
        if spec.sha256 and spec.hash_verified:
            actual = self._sha_file(part)
            if actual != spec.sha256:
                bad = part.with_name(part.name + ".bad")
                part.replace(bad)
                return DownloadResult(
                    "checksum_failed",
                    "downloaded file does not match the pinned "
                    "checksum; quarantined, not installed. Retry "
                    "the download.",
                    bytes_downloaded=downloaded)
        part.replace(dest)       # atomic install
        if spec.extract_to:
            out = self._extract_archive(spec, dest)
            out.bytes_downloaded = downloaded
            return out
        return DownloadResult("installed", path=str(dest),
                              bytes_downloaded=downloaded)

    @staticmethod
    def _sha_file(path: Path) -> str:
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(_CHUNK), b""):
                h.update(chunk)
        return h.hexdigest()
